"""
One account of an invoice's money (red team round 2, M1 to M19). ``money_now`` computes it from the journal; this mixin
gives it the entries, checks it against the other records and against Stripe itself, and is the only place that says
whether an invoice is paid, whether a payment page may exist, and whether there is anything still unread.
"""

from __future__ import annotations

import json
import time
from contextlib import nullcontext
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import money as M
import stripe_facts as F
from clock import iso, parse_iso
from errors import Conflict, FinError, Invalid, NotFound, Unavailable
from intelligences import i01_journal as J
from money_now import ALLOCATION, CASH, FEE_KEYS, LOSS, MoneyNow, compute, line_sum
from ports import StripeDispute, StripeDisputes, StripePayment, StripeRefunds, StripeSession
from service import Gather, Op, PostingRefused, QuietGather, derived_id, rid

ACTOR = "intel_02_receivables"
MEDIA = "media_prepayment"
LIVE_BUDGET_S = 8                                  # all of Stripe's answers for one status read
LIVE_WAIT_S = 5                                    # ... and how long it waits for the Stripe turn
UNREAD, SEEN = "unread", "seen"                    # ``stripe_events``: not finished; read by somebody, not yet handled
MARK_LEG = "stripe_event_unread"
MARK_AGE = timedelta(hours=1)                      # then Andre hears of it
MAX_JOB_MARKS, MARK_JOB_S = 25, 20                 # one run of the job
DISPUTE_WON = ("won", "warning_closed", "prevented")


def dispute_state(d: dict) -> str:
    """``open`` | ``won`` | ``lost`` of one ``stripe_disputes`` record. Only a dispute Stripe has decided, that Finance
    read back and booked, and whose money is no longer withheld is closed; every state not known here is open."""
    if d.get("unread"):
        return "open"
    if d.get("unbooked"):
        back = d["status"] in DISPUTE_WON and M.D(d["unbooked_net"]) == 0 and M.D(d["held"]) == 0
        return "won" if back else "open"
    if not d.get("finalized") or M.D(d["held"]) != 0:
        return "open"
    if d["status"] == "lost":                        # over only when the money is seen to be gone (P22)
        return "lost" if d.get("posted_txns") else "open"
    return "won" if d["status"] in DISPUTE_WON else "open"


class MoneyMixin:

    # --- which money belongs to an invoice ---------------------------------------------------------------------------

    def _about(self, coll: str, asked: list, op: Op | None = None) -> list[dict]:
        """The records about these invoices, payments, charges ...: ``[("invoice", id), ...]``. Never a walk through all (P31)."""
        return self.db[coll].about(asked, op.staged.get(coll) if op else None)

    def _invoice_pages(self, invoice_id: str, op: Op | None = None) -> list[dict]:
        return self._about("stripe_sessions", [("invoice", invoice_id)], op)

    def _page_of(self, pi: str | None, op: Op | None = None, unknown: str | None = None) -> str | None:
        """The invoice whose page this payment was made on; ``unknown`` if no page of ours is known for it."""
        pages = self._about("stripe_sessions", [("payment", pi)], op)
        return pages[-1].get("invoice_id") if pages else unknown

    def _receipts_near(self, invoice_id: str, op: Op | None = None) -> list[dict]:
        """Every payment that can have to do with this invoice: it names it anywhere, or was made on a page of it."""
        return self._about("receipts", [("invoice", invoice_id), *(
            ("payment", s.get("payment_intent")) for s in self._invoice_pages(invoice_id, op))], op)

    def _named_twice(self, invoice_id: str) -> bool:
        """Is there money here that two of our invoices could claim, this one among them: by the page it was paid on, by where
        it was booked, or by its metadata? Then nobody gets a yes or a page from it until Andre refunded or settled it."""
        for rc in self._receipts_near(invoice_id):
            st = rc.get("stripe") or {}
            if not st or rc.get("settled_for") or rc["status"] in ("refunded", "returned", "charged_back"):
                continue
            mine = {self._page_of(st.get("payment_intent")), rc.get("invoice_id"), st.get("names_invoice_id")}
            if invoice_id in mine and len([i for i in mine if i in self.db["invoices"]]) > 1:
                return True
        return False

    def _invoice_receipts(self, invoice_id: str, op: Op | None = None) -> tuple[list[dict], list[dict]]:
        """(payments applied to this invoice, payments that name it but are not applied). The page a payment was made on
        decides whose it is; the payment's own metadata counts only when no page of Finance's is known for it."""
        entity = (self.db["invoices"].get(invoice_id) or {}).get("entity")
        applied, unapplied = [], []
        for rc in self._receipts_near(invoice_id, op):
            if rc.get("belongs_to"):                 # a bank line Andre gave to another payment: counted there
                continue
            if rc["entity"] != entity:               # the other company's money: whatever its memo says, not ours (P36)
                continue
            st = rc.get("stripe") or {}
            if rc.get("invoice_id") == invoice_id:
                applied.append(rc)
            elif rc.get("invoice_id") is None and invoice_id in (
                    self._page_of(st.get("payment_intent"), op, st.get("names_invoice_id")), rc.get("reference_token"),
                    (rc.get("held_compliance") or {}).get("attributed_invoice_id")):
                unapplied.append(rc)
        return applied, unapplied

    def _as_booked(self, e: dict) -> dict:
        """An exact reversal Andre posted belongs to what it reverses, however often it is reversed again."""
        first = e
        while first.get("reverses_entry_id") in self.entries_by_id:
            first = self.entries_by_id[first["reverses_entry_id"]]
        return e if first is e else {**e, **{k: first.get(k) for k in ("memo_code", "source", "idempotency_key")}}

    def _entries_by_source(self) -> dict:
        """The journal by what each entry is about (kept up to date; the journal is append-only)."""
        ix = self.__dict__.setdefault("_source_ix", {"n": 0, "by": {}})
        if ix["n"] > len(self.entries):
            ix.update(n=0, by={})
        for e in map(self._as_booked, self.entries[ix["n"]:]):
            ix["by"].setdefault((e.get("source") or {}).get("id"), []).append(e)
        ix["n"] = len(self.entries)
        return ix["by"]

    def _payment_ids(self, rc: dict, op: Op | None = None) -> set:
        """What the entries of a payment are about: its receipt, bank lines given to it, disputes on it."""
        pi = (rc.get("stripe") or {}).get("payment_intent")
        ids = {rc["receipt_id"]} | {x["receipt_id"] for x in self._about("receipts", [("belongs_to", rc["receipt_id"])], op)}
        return ids | {d["dispute_id"] for d in self._about("stripe_disputes", [("payment", pi)], op)}

    def _payment_entries(self, rc: dict, op: Op | None = None) -> list[dict]:
        by, ids = self._entries_by_source(), self._payment_ids(rc, op)
        return [e for i in ids for e in by.get(i, ())] + \
            [e for e in map(self._as_booked, op.staged_entries if op else ())
             if (e.get("source") or {}).get("id") in ids]

    def _counts(self, rc: dict, inv: dict, op: Op | None = None) -> bool:
        """Does this payment count towards the invoice's price? From facts of the payment alone: it is this invoice's, it is
        exactly the price, and it came in a way the invoice allows. That something else had paid already, or that the invoice
        was not issued yet, does not matter (K1). Held money counts for nothing until its hold is released."""
        if rc.get("invoice_id") == inv["invoice_id"]:
            return True
        if rc.get("held_compliance") or rc.get("invoice_id") or M.D(rc["amount"]) != M.D(inv["total"]):
            return False
        st = rc.get("stripe")
        if not st:
            return rc.get("reference_token") == inv["invoice_id"] and rc.get("into_account") == "1010"
        page = self._page_of(st.get("payment_intent"), op)
        return page == inv["invoice_id"] and bool(st.get("allowed")) and not self._named_twice(page)

    def _money_now(self, inv: dict, op: Op | None = None) -> MoneyNow:
        iid = inv["invoice_id"]
        applied, unapplied = self._invoice_receipts(iid, op)
        payments = [(rc, self._payment_entries(rc, op)) for rc in applied + unapplied]
        own = [*self._entries_by_source().get(iid, ()), *(e for e in map(self._as_booked, op.staged_entries if op else ())
                                                         if (e.get("source") or {}).get("id") == iid)]
        # (a ZBC deposit is no receivable: its invoice has no entry of its own)
        out = compute(M.D(inv["total"]), inv["entity"] == "zbm" and inv["status"] in ("issued", "paid", "returned"), own,
                      [(entries, M.D(rc["amount"]), self._counts(rc, inv, op)) for rc, entries in payments])
        # money in that nobody but Andre says: neither Stripe, asked when he booked it, nor the bank feed since
        out.by_hand = any(e["memo_code"] == "FH" and line_sum(e, ("1010",)) > 0
                          and str(e["idempotency_key"]).split("|")[-1] not in (rc.get("feed_confirmed") or ())
                          for rc, entries in payments for e in entries)
        return out

    def _restate_payment(self, op: Op, rct: str) -> None:
        """After a movement: every invoice this payment is applied to or names."""
        rc = op.get("receipts", rct) or {}
        st = rc.get("stripe") or {}
        for iid in sorted({rc.get("invoice_id"), rc.get("reference_token"), st.get("names_invoice_id"),
                           self._page_of(st.get("payment_intent"), op)} - {None}):
            self._restate(op, iid)

    def _restate(self, op: Op, invoice_id: str | None) -> None:
        """The one place that says, after money moved on a ZBM service, retainer or subscription invoice, whether it is paid
        and where its money stands in the books: both from the sum of its payments, whichever came first."""
        inv = op.get("invoices", invoice_id) if invoice_id else None
        if inv is None or inv["entity"] != "zbm" or inv["kind"] == MEDIA or inv["status"] not in ("issued", "paid"):
            return
        m = self._money_now(inv, op)
        if m.off and not self._corrected_by_hand(inv, m, op):
            n = sum(e["memo_code"] == ALLOCATION for e in self._entries_by_source().get(invoice_id, ())) + \
                sum(e["memo_code"] == ALLOCATION and e["source"]["id"] == invoice_id for e in op.staged_entries)
            last = next((e["memo_code"] for e in reversed(op.staged_entries) if e["memo_code"] != ALLOCATION), None)
            why = f"after {last}" if last else "an older record"
            lines = [(J.dr if x > 0 else J.cr)(a, abs(x), f"client:{inv['client_id']}" if a == "1100" else None)
                     for a, x in sorted(m.off.items())]
            try:
                self._post(op, "zbm", lines, ALLOCATION, {"kind": "allocation", "id": invoice_id, "why": why},
                           f"F14|{invoice_id}|{n + 1}", actor=ACTOR, fact=True)
            except PostingRefused:
                pass                                 # a locked period: the status says BOOKS_DISAGREE until it can be posted
        if m.counted > 0:
            if inv["status"] == "issued":
                inv = op.put("invoices", invoice_id, {**inv, "status": "paid", "paid_at": iso(self._now())})
            if m.counted <= m.total:
                self._now_applied(op, inv)
        elif inv["status"] == "paid" and not inv.get("held_compliance"):
            # AEGIS r10 RTM-05: a held invoice is never silently re-opened; Andre's release does it
            op.put("invoices", invoice_id, {**inv, "status": "issued", "paid_at": None})

    def _now_applied(self, op: Op, inv: dict) -> None:
        """A payment that counted beside another one is the invoice's payment now that the other is gone: its record and its
        break say so."""
        for rc in self._invoice_receipts(inv["invoice_id"], op)[1]:
            if rc["status"] != "unapplied" or not self._counts(rc, inv, op):
                continue
            op.put("receipts", rc["receipt_id"], {**rc, "status": "matched", "invoice_id": inv["invoice_id"]})
            b = op.get("breaks", rid("brk", "unapplied", rc["receipt_id"]))
            if b is not None and b["status"] == "open":
                op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolution": {
                    "basis": "the payment pays its invoice now", "at": iso(self._now())}})

    def _corrected_by_hand(self, inv: dict, m: MoneyNow, op: Op | None = None) -> bool:
        """An old loss stands on 5030 and Andre has since moved money between 5030 and this client's 1100 by free lines: Finance
        cannot know whether he meant this loss. It posts nothing; reversing his correction is the way out."""
        if LOSS not in m.off:
            return False
        return any(e["entity"] == "zbm" and e["memo_code"] == "correction" and not e.get("reverses_entry_id")
                   and e["entry_id"] not in self._undone() and any(ln["account"] == LOSS or ln["account"] == "1100" and
                                                                  ln["subledger"] == f"client:{inv['client_id']}"
                                                                  for ln in e["lines"]) for e in self.entries)

    def _undone(self) -> set:
        """Entries that a reversal of Andre's took out of the books and no later one put back."""
        out: set = set()
        for e in self.entries:
            what = e.get("reverses_entry_id")
            if what:
                out.add(what)
                out.discard((self.entries_by_id.get(what) or {}).get("reverses_entry_id"))
        return out

    # --- what is still unread ----------------------------------------------------------------------------------------

    # A verified event is a claim (``stripe_facts``). It is written down with a number before anything is asked, in memory
    # and, when it can take money back, in the log. It ends only by an answer whose first question came after it and that
    # satisfies the claim, by its own handling, or by Andre (``resolve_break``). While it stands there is no yes.

    def _marks(self) -> dict:
        marks = self.__dict__.get("_stripe_marks")
        if marks is None:                            # after a start: what the log still holds, older than any question
            marks = self._stripe_marks = {k: dict(v["mark"]) for k, v in self.db["stripe_events"].items()
                                          if v["status"] == UNREAD}
        return marks

    def _mark_number(self) -> int:
        """Every mark there is now has this number or a lower one. Under the lock."""
        self._marks()
        return self.__dict__.setdefault("_mark_n", 0)

    def _event_done(self, event_id: str) -> bool:
        return (self.db["stripe_events"].get(event_id) or {}).get("status", UNREAD) not in (UNREAD, SEEN)

    def _mark(self, ev: dict, kind: str | None) -> None:
        if kind not in ("session", "payment", "charge", "dispute"):
            return
        eid, claim = ev["event_id"], ev["claim"]
        with self.lock:
            if self._event_done(eid) or eid in self._marks():
                return
            self._mark_n = self._mark_number() + 1
            mark = {"kind": kind, "type": ev["type"], "object_id": ev["object_id"], "claim": claim,
                    "payment_intent": ev["object_id"] if kind == "payment" else ev["payment_intent"], "at": iso(self._now())}
            self._marks()[eid] = {**mark, "n": self._mark_n}
            if kind not in ("charge", "dispute") and not claim:
                return
            op = Op(self, f"sev|{eid}|unread", ACTOR, eid)
            op.put("stripe_events", eid, {"event_id": eid, "type": ev["type"], "object_id": ev["object_id"],
                                          "status": UNREAD, "at": mark["at"], "mark": {**mark, "n": 0}})
            try:
                self._commit(op)
            except Unavailable:
                pass                                # the mark in memory stands; the event itself will answer 503

    def _mark_pi(self, v: dict) -> str | None:
        """The payment a mark is about: named by the event, or known here for its dispute or charge."""
        if v["payment_intent"]:
            return v["payment_intent"]
        if v["kind"] == "dispute":
            return (self.db["stripe_disputes"].get(v["object_id"]) or {}).get("payment_intent")
        return next((st["payment_intent"] for st in (rc["stripe"] for rc in self._about("receipts", [("charge", v["object_id"])]))), None)

    def _marks_met(self, op: Op, asked_at: int, p: StripePayment, refunds: StripeRefunds | None, disputes: dict) -> list:
        """The marks this answer ends. ``asked_at``: ``_mark_number()`` before its first question. Under the lock."""
        pi = p.payment_intent
        pages = {s["session_id"] for s in self._about("stripe_sessions", [("payment", pi)], op)}
        out = []
        for eid, v in self._marks().items():
            if v["n"] > asked_at or not (v["object_id"] in pages or self._mark_pi(v) == pi):
                continue
            if F.claim_met(v["claim"], p, refunds, disputes):
                out.append(eid)
            else:
                v["said"] = F.words(p, refunds, disputes)
        rct = rid("rct", "stripe", pi)
        if (op.get("receipts", rct) or {}).get("unread"):        # written before marks had numbers
            op.put("receipts", rct, {k: v for k, v in op.get("receipts", rct).items() if k != "unread"})
        return out

    def _end_marks(self, op: Op, ids: list, how: str, own: str | None = None) -> None:
        """In the commit that books what was read. Afterwards ``_drop_marks``. ``own``: the event being handled now."""
        for eid in ids:
            rec = op.get("stripe_events", eid)
            if rec is not None and rec["status"] == UNREAD and eid != own:
                op.put("stripe_events", eid, {**{k: v for k, v in rec.items() if k != "mark"}, "status": SEEN, "how": how})
            b = op.get("breaks", rid("brk", MARK_LEG, eid))
            if b is not None and b["status"] == "open":
                op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolution": {
                    "basis": "Stripe's answer agrees with the event now", "at": iso(self._now())}})

    def _drop_marks(self, ids: list) -> None:
        with self.lock:
            for eid in ids:
                self._marks().pop(eid, None)

    def _invoice_marked(self, invoice_id: str, receipts: list[dict], nameless: bool = True) -> bool:
        """``nameless``: an event that names no payment Finance can find may be about this one."""
        pages = self._invoice_pages(invoice_id)
        pis = {(rc.get("stripe") or {}).get("payment_intent") for rc in receipts} | {s.get("payment_intent") for s in pages}
        ids = {s["session_id"] for s in pages}
        pis.discard(None)
        return any(rc.get("unread") for rc in receipts) or any(
            v["object_id"] in ids or self._mark_pi(v) in pis or nameless and v["kind"] in ("charge", "dispute")
            and self._mark_pi(v) is None for v in self._marks().values())

    def check_stripe_key(self) -> None:
        """At the start of the process and once an hour: may our key read all that a yes needs?"""
        if not self.cfg.stripe_incoming:
            return
        port = self.ports.stripe_in
        with getattr(port, "within", lambda _s: nullcontext())(LIVE_BUDGET_S):
            known = getattr(port, "rights", lambda: False)()
        self._key_break(known)

    def _count_quiet_reads(self) -> None:
        """Once for each day that is over: how often Stripe was asked, so that silence on the ledger is not taken for a question
        that was never put."""
        with self.lock:
            today, days = self._today_la().isoformat(), self.quiet_reads.days
            for day in sorted(d for d in days if d < today):
                by = days[day]
                self._record(derived_id("xrd", day), "stripe_reads_counted", ACTOR, "stripe-reads", {
                    "day": day, "subjects": len(by), "asked": sum(n for n, _ in by.values()),
                    "no_answer": sum(n for _, n in by.values()),
                    "by_subject": [[k, *by[k]] for k in sorted(by, key=lambda k: (-by[k][0], k))[:50]]},
                    f"Stripe was asked {sum(n for n, _ in by.values())} times on {day}")
                del days[day]

    def _key_break(self, known: bool = False) -> None:
        """A read Stripe refuses to our key is a wrong setting: every paid client waits. Andre hears of it at once (P43).
        ``known``: every kind was asked just now, so none refused closes the break."""
        refused = sorted(getattr(self.ports.stripe_in, "refused", ()))
        with self.lock:
            bid = rid("brk", "stripe_key_refused")
            b = self.db["breaks"].get(bid)
            op = Op(self, f"stripe-key|{iso(self._now())}", ACTOR, "stripe-key")
            if refused and (b is None or b["status"] != "open" or b["refused"] != refused):
                op.put("breaks", bid, {
                    "break_id": bid, "leg": "stripe_key_refused", "subject": "zbm:stripe:key", "difference": "0.00",
                    "opened_at": iso(self._now()), "opened_on": self._today_la().isoformat(), "owner": "andre",
                    "explanation_code": "unknown", "status": "open", "receipt_id": None, "resolution": None,
                    "refused": refused, "note": "Stripe refuses our key these reads: " + ", ".join(refused)
                    + ". No paid client gets a yes until the key may read them (README, Stripe settings)"})
                op.record(derived_id("brk", bid, *refused), "break_opened", "intel_07_reconciliation", bid,
                          {"break_id": bid, "leg": "stripe_key_refused"}, "Break opened: Stripe refuses our key a read")
            elif not refused and known and b is not None and b["status"] == "open":
                op.put("breaks", bid, {**b, "status": "resolved", "resolution": {
                    "basis": "Stripe answers every kind of read again", "at": iso(self._now())}})
            self._commit(op)

    def _job_marks(self, prefix: str) -> None:
        """Hourly: every event that is still unread is asked for again (bounded, oldest first, in turns); one that is an hour
        old and still not confirmed becomes a break for Andre with both words. The mark stays, and so does the no, until
        Stripe agrees or Andre ends it with a reason (``resolve_break``)."""
        port, end = self.ports.stripe_in, time.monotonic() + MARK_JOB_S
        with self.lock:
            marks = self._marks()
            ids = sorted(marks, key=lambda k: (marks[k].get("tried", 0), marks[k]["n"], k))[:MAX_JOB_MARKS]
            for k in ids:
                marks[k]["tried"] = marks[k].get("tried", 0) + 1
        for eid in ids:
            if time.monotonic() > end:
                break
            with self.lock:
                v = self._marks().get(eid)
                pi = self._mark_pi(v) if v else None
            if v is None:
                continue
            with self._stripe_turn("an unread event"), getattr(port, "within", lambda _s: nullcontext())(LIVE_BUDGET_S):
                self._ask_mark(QuietGather(self, f"{prefix}|mark|{eid}", ACTOR, eid), port, eid, v, pi)
        with self.lock:
            op = Op(self, f"{prefix}|marks", ACTOR, "stripe-events")
            for eid, v in self._marks().items():
                bid = rid("brk", MARK_LEG, eid)
                if op.get("breaks", bid) is not None or self._now() - parse_iso(v["at"]) < MARK_AGE:
                    continue
                op.put("breaks", bid, {
                    "break_id": bid, "leg": MARK_LEG, "subject": "zbm:stripe:event", "difference": "0.00",
                    "opened_at": iso(self._now()), "opened_on": self._today_la().isoformat(), "owner": "andre",
                    "explanation_code": "unknown", "status": "open", "receipt_id": None, "resolution": None,
                    "event_id": eid, "note": f"Stripe's event {eid} ({v['type']}) says {json.dumps(v['claim'], sort_keys=True)}; "
                    f"Stripe's answer: {v.get('said', 'none')}. Until it ends no invoice it may be about is a yes"[:400]})
                op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                          {"break_id": bid, "leg": MARK_LEG, "event_id": eid}, "Break opened: a Stripe event is not confirmed")
            self._commit(op)

    def _ask_mark(self, g: Gather, port, eid: str, v: dict, pi: str | None) -> None:
        with self.lock:
            asked_at = self._mark_number()
        if v["kind"] == "session":
            a = g.call("stripe", "session", (v["object_id"],), lambda: port.session(v["object_id"]), StripeSession(False))
            pi = a.payment_intent
            with self.lock:
                rec = self.db["stripe_sessions"].get(v["object_id"])
                if a.available and (rec is None or a.found and a.status in ("expired", "complete")
                                    and a.livemode == self.cfg.stripe_livemode):
                    op = Op(self, f"{g.op_id}|page", ACTOR, eid, g)
                    if rec is not None and rec["status"] == "open":
                        op.put("stripe_sessions", rec["session_id"], {**rec, "status": a.status, "payment_intent": pi})
                    if not pi:                       # a page nobody paid on, or none of ours
                        self._end_marks(op, [eid], "read_by_job")
                    self._commit(op)
                    if not pi:
                        self._drop_marks([eid])
                elif a.available:
                    v["said"] = f"page {a.status}"
        elif pi is None and v["kind"] == "dispute":
            d = g.call("stripe", "dispute", (v["object_id"],), lambda: port.dispute(v["object_id"]), StripeDispute(False))
            pi = d.payment_intent
        if pi:
            self._ask_payment(g, port, pi, asked_at)

    def _invoice_dispute(self, invoice_id: str, receipts: list[dict]) -> str:
        """``open``, else the worst past one: ``lost`` | ``won`` | ``none``."""
        pis = {(rc.get("stripe") or {}).get("payment_intent") for rc in receipts}
        pis |= {s.get("payment_intent") for s in self._invoice_pages(invoice_id)}
        pis.discard(None)
        states = {dispute_state(d) for d in self._about("stripe_disputes", [("payment", x) for x in pis])}
        if any(v["kind"] == "dispute" and self._mark_pi(v) in pis for v in self._marks().values()):
            states.add("open")
        by_hand = self._about("disputes", [("invoice", invoice_id)])                        # opened by Andre
        lost = [d for d in by_hand if d["status"] == "lost"]
        states |= {d["status"] if d["status"] == "open" else "lost" if d["status"] in ("lost", "settled") else "won"
                   for d in by_hand}
        if lost and self._went_back_since(min(d["opened_at"] for d in lost), receipts) < M.total(M.D(d["amount"]) for d in lost):
            states.add("open")                       # lost: the money is owed back, and is still here (P10)
        return next((s for s in ("open", "lost", "won") if s in states), "none")

    def _went_back_since(self, at: str, receipts: list[dict]) -> Decimal:
        """What left us again, net, for these payments since then."""
        return -M.total(line_sum(e, CASH) for rc in receipts for e in self._payment_entries(rc)
                        if e["posted_at"] >= at and e["memo_code"] not in ("F13", "F11a", "F1")
                        and not str(e["idempotency_key"]).startswith(FEE_KEYS))

    DISPUTED = "a dispute is open on this invoice"

    # --- the page rule, for every caller -----------------------------------------------------------------------------

    def _page_refusal(self, invoice_id: str) -> str | None:
        """Why no client may be handed a payment page for this invoice now, or None. Under the lock."""
        inv = self.db["invoices"][invoice_id]
        if inv["status"] != "issued":
            return f"only an issued invoice can be paid; this one is {inv['status']}"
        applied, unapplied = self._invoice_receipts(invoice_id)
        m = self._money_now(inv)
        if self._named_twice(invoice_id):
            return "a payment names this invoice and another one; Andre refunds it or settles whose it is first"
        if self._invoice_dispute(invoice_id, applied + unapplied) == "open":
            return self.DISPUTED
        if not m.nothing:
            return "money for this invoice is already here; give it back or apply it first"
        if m.seen and self._invoice_marked(invoice_id, applied + unapplied, nameless=False):
            return "Stripe reported a change on this invoice's payment that is not read yet"
        if inv["kind"] != MEDIA and m.problems:
            return "Finance's records about this invoice's money disagree; Andre settles it first"
        return None

    # --- Stripe, asked now -------------------------------------------------------------------------------------------

    def _ask_stripe(self, invoice_id: str) -> tuple[str, str | None]:
        """Every Stripe payment of this invoice, read and booked now: payment, refunds, disputes; and every page that
        may still be open, for a payment nobody told Finance of. ``ok`` only if all of it was read in time, booked, and
        equals the journal; ``busy`` | ``failed`` | ``disagrees`` otherwise. And since when Stripe has said exactly this; None if
        any of it was no answer."""
        port = self.ports.stripe_in
        lk = self._stripe_lock()
        if not lk.acquire(timeout=LIVE_WAIT_S):
            return "busy", None
        try:
            with self.lock:
                applied, unapplied = self._invoice_receipts(invoice_id)
                pis = sorted({(rc.get("stripe") or {}).get("payment_intent") for rc in applied + unapplied} - {None}
                             | {s.get("payment_intent") for s in self._invoice_pages(invoice_id)} - {None})
                # a debit that failed before any money came is over (N6): only an event that names it opens it again (P27)
                over = {s["payment_intent"] for s in self._invoice_pages(invoice_id) if s["status"] == "payment_failed"}
                pis = [x for x in pis if x not in over or self._booked(x) or any(
                    self._mark_pi(v) == x for v in self._marks().values())]
                marked = {v["object_id"] for v in self._marks().values()}
                pages = [s["session_id"] for s in self._invoice_pages(invoice_id)
                         if self._page_state(s) == "open" or s["session_id"] in marked and not s.get("payment_intent")]
                asked_at = self._mark_number()
                now = iso(self._now())
                self.__dict__["_ask_n"] = self.__dict__.get("_ask_n", 0) + 1
                g = QuietGather(self, f"ask|{invoice_id}|{now}|{self._ask_n}", ACTOR, invoice_id)
            worst = "ok"
            with getattr(port, "within", lambda _s: nullcontext())(LIVE_BUDGET_S):
                for sid in pages:
                    a = g.call("stripe", "session", (sid,), lambda sid=sid: port.session(sid), StripeSession(False))
                    if not (a.available and a.found and a.session_id == sid and a.livemode == self.cfg.stripe_livemode
                            and a.status in ("open", "complete", "expired") and (a.status != "complete" or a.payment_intent)):
                        worst = "failed"
                    elif a.status != "open":
                        with self.lock:
                            op = Op(self, f"{g.op_id}|{sid}", ACTOR, invoice_id, g)
                            op.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": a.status,
                                                            "payment_intent": a.payment_intent})
                            ended = [k for k, v in self._marks().items() if v["object_id"] == sid and v["n"] <= asked_at
                                    and a.status == "expired"]
                            self._end_marks(op, ended, "read_by_status")
                            self._commit(op)
                            self._drop_marks(ended)
                        pis += [a.payment_intent] if a.payment_intent and a.payment_intent not in pis else []
                for pi in pis:
                    said = self._ask_payment(g, port, pi, asked_at)
                    worst = said if said != "ok" else worst
            return worst, None if g.failed or worst == "failed" else g.since
        finally:
            lk.release()

    def _commit_news(self, op: Op) -> None:
        """An answer that says only what is written already writes nothing (P28)."""
        if op.named or any(k != "put" for k, _ in op.ops) or any(
                rec != self.db[coll].get(key) for coll, recs in op.staged.items() for key, rec in recs.items()):
            self._commit(op)

    def _ask_payment(self, g: Gather, port, pi: str, asked_at: int | None = None) -> str:
        if asked_at is None:
            with self.lock:
                asked_at = self._mark_number()
        p = g.call("stripe", "payment", (pi,), lambda: port.payment(pi), StripePayment(False))
        if not (p.available and p.found and p.livemode == self.cfg.stripe_livemode):
            return "failed"
        refunds, ids, disputes = None, None, []
        if p.charge_status in ("succeeded", "failed"):
            refunds = g.call("stripe", "refunds", (pi,), lambda: port.refunds(pi), StripeRefunds(False))
            ids = g.call("stripe", "disputes", (pi,), lambda: port.disputes(pi), StripeDisputes(False))
            if not (refunds.available and ids.available):
                return "failed"
            for did in ids.ids:
                d = g.call("stripe", "dispute", (did,), lambda did=did: port.dispute(did), StripeDispute(False))
                if not (d.available and d.found and d.livemode == self.cfg.stripe_livemode
                        and d.payment_intent in (None, pi)):
                    return "failed"
                disputes.append(replace(d, payment_intent=pi))
            if p.disputed and not disputes or any(map(F.dispute_problem, disputes)):
                return "disagrees"
        with self.lock:
            if F.problem(p, refunds, self.db["receipts"].get(rid("rct", "stripe", pi))):
                return "disagrees"
        try:
            p, belongs = self._belongs_to(g, p)
        except Unavailable:
            return "failed"
        check = self._payment_activation(g, p)
        with self.lock:
            op = Op(self, f"{g.op_id}|{pi}", ACTOR, g.subject, g)
            op.compliance_check, op.refunds, op.belongs = check, refunds, belongs
            try:
                self._stripe_payment(op, p)
                for d in disputes:
                    self._stripe_dispute(op, d)
            except (Invalid, PostingRefused, Unavailable, M.MoneyError):
                return "failed"
            met = self._marks_met(op, asked_at, p, refunds, {d.dispute_id: d for d in disputes})
            self._end_marks(op, met, "read_at_stripe")
            rc = op.get("receipts", rid("rct", "stripe", pi))
            if rc is not None:
                booked = M.total(line_sum(e, ("1060",)) for e in self._payment_entries(rc, op)
                                 if not str(e["idempotency_key"]).startswith(FEE_KEYS))
                stripe = M.D(p.gross) + (M.D(p.failure_amount) if p.failure_amount else M.ZERO)
                stripe += M.total(M.D(x) for r in refunds.items for x in (r["txn_amount"], r["failure_amount"]) if x)
                stripe += M.total(M.D(t["amount"]) for d in disputes for t in d.txns)
                # one by one, each under its own identity, and nothing beside them
                pairs = [(self._movement(ref, op) or {"receipt_id": None, "amount": None}, x[0])
                         for ref, x in self._moves_of(p, refunds, [
                             # one Finance refused to book (larger than its payment) and that gave everything back is no
                             # movement of the client's money; while it withholds anything it stays a disagreement
                             d for d in disputes if not (op.get("stripe_disputes", d.dispute_id) or {}).get("unbooked")
                             or M.total(M.D(t["amount"]) for t in d.txns) != 0]).items()]
                if booked != stripe or any(m["receipt_id"] != rc["receipt_id"] or m["amount"] not in (None, amount)
                                           for m, amount in pairs):
                    self._commit_news(op)
                    self._drop_marks(met)
                    return "disagrees"
            self._commit_news(op)
            self._drop_marks(met)
        return "ok"

    def _unclear_breaks(self, inv: dict, causes: list[str], waiting: list[str], answered: bool) -> None:
        """One break per invoice and cause for Andre. ``waiting``: causes that usually end by themselves: a break after a
        day. Closed again by itself once the cause is gone, but only by an answer, never by silence (P30)."""
        with self.lock:
            inv = self.db["invoices"][inv["invoice_id"]]
            op = Op(self, f"unclear|{inv['invoice_id']}|{'|'.join(causes)}", ACTOR, inv["invoice_id"])
            was = inv.get("no_since") or {}
            since = {c: was.get(c) or iso(self._now()) for c in waiting}
            if since != was:
                op.put("invoices", inv["invoice_id"], {**inv, "no_since": since})
            causes = causes + [c for c, at in since.items() if self._now() - parse_iso(at) >= timedelta(days=1)]
            for b in self.db["breaks"].values() if answered else ():
                if b.get("leg") == "invoice_unclear" and b["status"] == "open" and b.get("cause") not in causes \
                        and b["subject"] == f"zbm:invoice:{inv['invoice_id']}"[:160]:
                    op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolution": {
                        "basis": "the records agree again", "at": iso(self._now())}})
            for cause in causes:
                bid = rid("brk", "invoice_unclear", inv["invoice_id"], cause)
                if (op.get("breaks", bid) or {}).get("status") == "open":
                    continue
                op.put("breaks", bid, {
                    "break_id": bid, "leg": "invoice_unclear", "subject": f"zbm:invoice:{inv['invoice_id']}"[:160],
                    "difference": inv["total"], "opened_at": iso(self._now()), "opened_on": self._today_la().isoformat(),
                    "owner": "andre", "explanation_code": "unknown", "status": "open", "receipt_id": None,
                    "resolution": None, "cause": cause, "note": f"what is here for this invoice is not certain: {cause}"[:200]})
                op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                          {"break_id": bid, "leg": "invoice_unclear", "cause": cause},
                          f"Break opened: an invoice's money is unclear ({cause})")
            self._commit(op)

    # --- the bank, and Andre's own hand ------------------------------------------------------------------------------

    def _bank_took_back(self, op: Op, rc: dict, inv: dict | None, body: dict) -> dict:
        """F11x (M2): the bank returned a ZBM payment that is not media: Dr 1100 A/R[client] (Dr 2070 if it was not
        applied) / Cr 1010. The whole receipt; the client owes the invoice again."""
        rct, amt = rc["receipt_id"], M.D(rc["amount"])
        owner = inv or self.db["invoices"].get(rc.get("reference_token") or "")
        cash = M.total(line_sum(e, CASH) for e in self._payment_entries(rc))
        if cash != amt:
            raise Conflict("part of this payment already went back: book the rest as its own movement")
        debit = J.dr("1100", amt, f"client:{inv['client_id']}") if inv else J.dr("2070", amt)
        e = self._post(op, "zbm", [debit, J.cr("1010", amt)], "F11x",
                       {"kind": "receipt_return", "id": rct, "on": str(body["value_date"])},
                       f"F11x|{rct}|{body['return_ref_sha256']}", actor=ACTOR, fact=True)
        op.put("receipts", rct, {**rc, "status": "returned", "returned": {
            "return_code": body["return_code"], "value_date": str(body["value_date"]),
            "return_ref_sha256": body["return_ref_sha256"], "entry_id": e["entry_id"], "at": iso(self._now())}})
        self._withdraw_client_receipt(op, rct)
        held = (inv or {}).get("held_compliance") or rc.get("held_compliance")
        if held and owner is not None:
            self._held_refund_mark(op, owner, held, rct, amt, amt, notes=self.HELD_RETURN_NOTE,
                                   how="returned by the bank")
        self._restate_payment(op, rct)
        op.record(derived_id("rctx", rct), "deposit_returned", ACTOR, rct,
                  {"receipt_id": rct, "amount": M.fmt(amt), "entity": "zbm", "entry_id": e["entry_id"],
                   "return_code": body["return_code"]}, f"Client payment returned by the bank: {M.fmt(amt)}")
        return {"receipt_id": rct, "entry_id": e["entry_id"], "amount": M.fmt(amt)}

    def _gave_back(self, e: dict | None, rc: dict, basis: str) -> bool:
        """An entry by which this held payment's money left us: what releases a hold on it. For ``refund`` whatever took it: a
        refund, a bank return, a lost chargeback, a failed debit, Andre's own entry (P12): money that is gone holds nothing.
        The exit of a REJECTED payment (OFAC) stays what it was: given back by a refund, a return or by hand."""
        if e is None or (e.get("source") or {}).get("id") not in self._payment_ids(rc):
            return False
        memo, kind = e["memo_code"], (e.get("source") or {}).get("kind")
        if (memo, kind) in (("F7r", "stripe_refund"), ("F11x", "receipt_return")) or \
                memo == "FH" and kind != "hand_dispute" and line_sum(e, CASH) < 0:
            return True
        return basis == "refund" and (memo in ("F7l", "F13x") or memo == "FH" and line_sum(e, CASH) < 0)

    def _gone_of(self, rc: dict) -> Decimal:
        """How much of a held payment is gone for good: neither here nor only withheld."""
        held = M.total(line_sum(e, ("1300",)) for e in self._payment_entries(rc))
        return max(M.D((rc.get("stripe") or {}).get("refunded") or "0.00"), self._no_longer_here(rc) - held)

    def _no_longer_here(self, rc: dict) -> Decimal:
        """How much of a payment is gone again, by the journal."""
        return M.D(rc["amount"]) - M.total(line_sum(e, CASH) for e in self._payment_entries(rc)
                                           if not str(e["idempotency_key"]).startswith(FEE_KEYS))

    # --- the register: one movement, one identity (K2) -----------------------------------------------------------------

    def _by_ref(self) -> dict:
        """The journal by every identity its keys carry (kept up to date; the journal is append-only)."""
        ix = self.__dict__.setdefault("_ref_ix", {"n": 0, "by": {}})
        if ix["n"] > len(self.entries):
            ix.update(n=0, by={})
        for e in self.entries[ix["n"]:]:
            for part in str(e["idempotency_key"]).split("|")[1:]:
                ix["by"].setdefault(part, []).append(e)
        ix["n"] = len(self.entries)
        return ix["by"]

    def _movement(self, ref: str, op: Op | None = None) -> dict | None:
        """The movement booked under this identity of Stripe's (balance transaction) or the bank's (hash of its reference),
        whoever reported it: {receipt_id, amount (signed, the client's money; None: an old entry that holds only a sum), fee,
        entry_id}, or None. The only place that says whether money is known. Under the lock."""
        mine = [*self._by_ref().get(ref, ()), *(e for e in (op.staged_entries if op else ())
                                               if ref in str(e["idempotency_key"]).split("|")[1:])]
        money = [e for e in mine if not str(e["idempotency_key"]).startswith(FEE_KEYS) and line_sum(e, CASH) != 0]
        fee = len(mine) > len([e for e in mine if not str(e["idempotency_key"]).startswith(FEE_KEYS)])
        if money:
            about = money[0]["source"]["id"]
            d = self._all_by_id("stripe_disputes", op).get(about)
            if d is not None:
                about = d.get("receipt_id") or rid("rct", "stripe", d["payment_intent"])
            return {"receipt_id": about, "amount": M.total(line_sum(e, CASH) for e in money), "fee": fee,
                    "entry_id": money[0]["entry_id"]}
        for rc in self._about("receipts", [("ref", ref)], op):
            st, back = rc.get("stripe") or {}, rc.get("returned") or rc.get("return") or {}
            for known, amount in ((rc.get("bank_txn_ref_sha256"), M.D(rc["amount"])), (st.get("balance_txn"), M.D(rc["amount"])),
                                  (back.get("failure_txn"), None), (back.get("return_ref_sha256"), -M.D(rc["amount"]))):
                if known == ref:
                    return {"receipt_id": rc["receipt_id"], "amount": amount, "fee": True, "entry_id": rc.get("entry_id")}
            if ref in (st.get("refund_txns") or ()):          # booked by the running total, before refunds were read one by one
                return {"receipt_id": rc["receipt_id"], "amount": None, "fee": True, "entry_id": None}
        return None

    def _all_by_id(self, coll: str, op: Op | None) -> dict:
        return self.db[coll] if op is None or coll not in op.staged else {**self.db[coll], **op.staged[coll]}

    def _mismatch_break(self, op: Op, ref: str, rct: str | None, amount: Decimal, note: str) -> None:
        """One identity, two different stories: nothing is booked, Andre looks at the statement."""
        bid = rid("brk", "movement_mismatch", ref, M.sfmt(amount))
        if op.get("breaks", bid) is None:
            op.put("breaks", bid, {
                "break_id": bid, "leg": "movement_mismatch", "subject": f"zbm:movement:{rct or 'unknown'}"[:160],
                "difference": M.fmt(abs(amount)), "opened_at": iso(self._now()), "opened_on": self._today_la().isoformat(),
                "owner": "andre", "explanation_code": "unknown", "status": "open", "receipt_id": rct, "resolution": None,
                "note": note[:200]})
            op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                      {"break_id": bid, "leg": "movement_mismatch"}, "Break opened: one bank reference with two amounts")

    def _feed_confirms(self, op: Op, ln: dict) -> dict | None:
        """The bank feed brings a line that is in the books already, because Andre was first: the line confirms his entry and
        books nothing (P5). None: the line is new. Two wires of one amount on one day have two references and stay two."""
        ref, amt = ln["txn_ref_sha256"], M.D(ln["amount"])
        m = self._movement(ref, op)
        if m is None:
            return None
        rc = op.get("receipts", m["receipt_id"]) or {}
        if m["amount"] != amt or rc.get("entity") != ln["entity"] or ln["account"] != "1010" and rc.get("into_account") != ln["account"]:
            self._mismatch_break(op, ref, m["receipt_id"], amt, f"the bank feed says {M.fmt(amt)} came in under a reference that "
                                 f"is booked as {M.sfmt(m['amount'] or M.ZERO)}: nothing was booked")
            return {"receipt_id": m["receipt_id"], "status": "mismatch"}
        if rc.get("bank_txn_ref_sha256") == ref:
            return {"receipt_id": m["receipt_id"], "status": "duplicate"}
        if ref not in (rc.get("feed_confirmed") or ()):
            op.put("receipts", rc["receipt_id"], {**rc, "feed_confirmed": [*(rc.get("feed_confirmed") or ()), ref]})
            b = op.get("breaks", rid("brk", "hand_money_in", ref))
            if b is not None and b["status"] == "open":
                op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolution": {
                    "basis": "the bank feed brought the same line", "at": iso(self._now())}})
        return {"receipt_id": m["receipt_id"], "status": "already_booked", "entry_id": m["entry_id"]}

    def _fee_beside(self, op: Op, ref: str, what: str, fee: Decimal, src: dict) -> None:
        """Stripe's fee on a movement, as its own part under the same identity: whoever booked the money, it is not lost (P7)."""
        if fee == 0:
            return
        account, memo, key = {"dispute": ("5030", "F7" if fee > 0 else "F7a", f"{'F7f' if fee > 0 else 'F7af'}|{ref}"),
                              "failure": ("5020", "F13x", f"F13xf|{ref}")}[what]
        lines = [J.dr(account, fee), J.cr("1060", fee)] if fee > 0 else [J.dr("1060", -fee), J.cr(account, -fee)]
        self._post(op, "zbm", lines, memo, src, key, actor=ACTOR, fact=True)

    def settle_movement(self, request_id: str, receipt_id: str, body: dict) -> dict:
        """Andre only: one movement Finance is missing. A Stripe payment's movement must be one Stripe itself shows, asked
        now, with this amount; a bank movement carries the hash of the bank's reference. If that identity is in the books:
        for this payment with this amount, that is the answer (``already_booked``); a line the bank feed brought that counts
        for no invoice is given to this payment; anything else is refused. Money IN that only this entry says is shown as
        ``by_hand`` and opens a break until the feed confirms it. If more went back than a Stripe payment brought, the
        client's bank payment of the difference is booked on it: up to nothing and never above, so it can never be a reason
        for a yes. Compliance is asked about the client of every movement in."""
        sign = M.D(body["amount"]) if body["direction"] == "in" else -M.D(body["amount"])
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"receipt-movement/{receipt_id}",
                                     {k: str(v) for k, v in body.items()})
            if ent:
                return ent["response"]
            self.require_rules()
            rc = self.db["receipts"].get(receipt_id)
            if rc is None:
                raise NotFound("no such receipt")
            inv = self.db["invoices"].get(rc.get("invoice_id") or "")
            if rc["entity"] != "zbm" or rc["status"] == "stripe_payout" or (inv is not None and inv["kind"] == MEDIA):
                raise Conflict("only a movement of a ZBM service, retainer or subscription payment is booked here")
            if rc.get("belongs_to"):
                raise Conflict("this bank line was given to another payment; name that one")
            pi = (rc.get("stripe") or {}).get("payment_intent")
            if bool(body["stripe_txn"]) == bool(body["bank_ref_sha256"]) or (body["stripe_txn"] and not pi):
                raise Invalid("a Stripe payment's movement names stripe_txn, a bank movement bank_ref_sha256")
            ref, by_bank = body["stripe_txn"] or body["bank_ref_sha256"], not body["stripe_txn"]
            owner = inv or self.db["invoices"].get(self._page_of(pi) or (rc.get("stripe") or {}).get("names_invoice_id")
                                                   or rc.get("reference_token") or "")
        check = self._client_check(Gather(self, f"settle|{request_id}|compliance", ACTOR, receipt_id),
                                   owner["client_id"]) if owner is not None and sign > 0 else None
        with self._stripe_turn("a movement booked by hand") if pi else nullcontext():
            what, did, fee, on = "bank", None, M.ZERO, body.get("value_date")
            if not by_bank:
                g = Gather(self, f"settle|{request_id}|{iso(self._now())}", ACTOR, receipt_id)
                seen = self._stripe_movements(g, pi)
                if seen is None:
                    raise Unavailable("Stripe cannot show this payment's movements now; nothing was booked")
                if ref not in seen or seen[ref][0] != sign:
                    raise Conflict("Stripe shows no such movement of this payment with this amount")
                _, what, did, fee, on = seen[ref]
            with self.lock:
                rc = self.db["receipts"][receipt_id]
                op = Op(self, f"settle|{request_id}", "andre", receipt_id)
                known = self._movement(ref)
                src = self._dated({"kind": "hand_dispute" if did else f"hand_{what}", "id": did or receipt_id}, on and str(on))
                if known is not None:
                    e_id = self._settle_known(op, request_id, rc, inv, owner, known, ref, sign, check)
                else:
                    e_id = self._settle_new(op, request_id, rc, inv, ref, sign, by_bank, pi, src, check, body)
                if not by_bank and what in ("dispute", "failure"):
                    self._fee_beside(op, ref, what, fee, src)
                if did:
                    d = self.db["stripe_disputes"].get(did) or self._new_dispute(did, pi)
                    if ref not in d["posted_txns"]:
                        op.put("stripe_disputes", did, {**d, "posted_txns": [*d["posted_txns"], ref], "by_hand": True})
                resp = {"receipt_id": receipt_id, "entry_id": e_id, "already_booked": known is not None,
                        "ledger_event_ids": op.events, "request_id": request_id}
                resp = self._idem_add(op, key, h, resp)
                self._commit(op)
            if pi:                                   # the movement is booked: whatever this look says, the answer stands
                try:
                    self._ask_payment(Gather(self, f"settle|{request_id}|{iso(self._now())}|after", ACTOR, receipt_id),
                                      self.ports.stripe_in, pi)
                except (FinError, M.MoneyError):
                    pass                             # the next status asks again
        return resp

    def _settle_new(self, op: Op, request_id: str, rc: dict, inv: dict | None, ref: str, sign: Decimal, by_bank: bool,
                    pi: str | None, src: dict, check: tuple | None, body: dict) -> str:
        receipt_id = rc["receipt_id"]
        cash = M.total(line_sum(e, CASH) for e in self._payment_entries(rc)
                       if not str(e["idempotency_key"]).startswith(FEE_KEYS))
        if pi and by_bank and not (sign > 0 and cash + sign <= 0):
            raise Invalid("a bank movement on a Stripe payment only gives back what was taken beyond it")
        if not pi and not M.ZERO <= cash + sign <= M.D(rc["amount"]):
            raise Invalid("more than this payment ever brought, or more than is left of it")
        if by_bank and body.get("value_date") and not date.fromisoformat(rc["value_date"]) <= body["value_date"] \
                <= self._now().date():
            raise Invalid("value_date is before this payment came or in the future; take it from the statement")
        acct, amt = "1010" if by_bank else "1060", abs(sign)
        other = ("1100", amt, f"client:{inv['client_id']}") if inv else ("2070", amt)
        lines = [J.dr(acct, amt), J.cr(*other)] if sign > 0 else [J.dr(*other), J.cr(acct, amt)]
        e = self._post(op, "zbm", lines, "FH", src, f"FH|{ref}", approval_ref=request_id, actor="andre", fact=True)
        held = (inv or {}).get("held_compliance") or rc.get("held_compliance")
        owner = inv or self.db["invoices"].get((held or {}).get("attributed_invoice_id") or "")
        if held and owner is not None and sign < 0:
            self._held_refund_mark(op, owner, held, receipt_id, amt, amt, notes=self.HELD_RETURN_NOTE, how="booked by hand")
        if sign > 0 and by_bank:
            bid = rid("brk", "hand_money_in", ref)
            op.put("breaks", bid, {
                "break_id": bid, "leg": "hand_money_in", "subject": f"zbm:{acct}:{receipt_id}"[:160],
                "difference": M.fmt(amt), "opened_at": iso(self._now()), "opened_on": self._today_la().isoformat(),
                "owner": "andre", "explanation_code": "unknown", "status": "open", "receipt_id": receipt_id,
                "resolution": None, "note": "money IN that was booked by hand: check it against the statement"})
        self._restate_payment(op, receipt_id)
        if sign > 0 and check and inv is not None and not held:
            kind, why, ground = check
            self._open_compliance_hold(op, inv["invoice_id"], kind, why, receipt_id, M.fmt(amt), e["entry_id"],
                                       "booked by hand", self._today_la().isoformat(), sanctions=ground)
        op.record(derived_id("hand", ref), "movement_booked_by_hand", "andre", receipt_id,
                  {"receipt_id": receipt_id, "direction": body["direction"], "amount": M.fmt(amt), "ref": ref,
                   "evidence_sha256": body["evidence_sha256"], "entry_id": e["entry_id"]},
                  f"Andre booked a movement by hand: {body['direction']} {M.fmt(amt)}")
        return e["entry_id"]

    def _settle_known(self, op: Op, request_id: str, rc: dict, inv: dict | None, owner: dict | None, known: dict, ref: str,
                      sign: Decimal, check: tuple | None) -> str | None:
        """The identity is in the books. Three honest cases, and a refusal for the rest. No cash moves here."""
        line = self.db["receipts"].get(known["receipt_id"]) or {}
        amt = abs(sign)
        whose = line is rc and line["status"] == "unapplied" and line.get("stripe") and self._page_of(
            line["stripe"].get("payment_intent"))
        loose = line is not rc and line.get("status") == "unapplied" and line.get("bank_txn_ref_sha256") == ref \
            and line["entity"] == "zbm" and self._no_longer_here(line) == 0
        if known["amount"] not in (None, sign) or not (line is rc or loose):
            if line.get("status") == "unapplied" and line.get("bank_txn_ref_sha256") == ref and self._no_longer_here(line) != 0:
                raise Conflict("the entry of this bank line was reversed by a correction; reverse that correction first, then "
                               "settle it again")
            raise Conflict("this movement is already in the books, for another payment or another amount; nothing was booked")
        if not loose and not (whose and self._named_twice(whose) and owner is not None and owner["status"] == "issued"
                              and owner["kind"] != MEDIA and M.D(owner["total"]) == amt):
            return known["entry_id"]                  # the same movement, heard of twice
        if line.get("held_compliance") or check:
            raise Conflict("Compliance does not allow this client's money to be applied now")
        target = inv if loose else owner
        if loose:                                     # the client's bank payment of a difference (P8): it belongs to this payment
            cash = M.D(rc["amount"]) - self._no_longer_here(rc)
            if cash + sign > (M.ZERO if rc.get("stripe") else M.D(rc["amount"])):
                raise Invalid("more than was taken beyond this payment, or more than it ever brought")
        e = None
        if target is not None:
            e = self._post(op, "zbm", [J.dr("2070", amt), J.cr("1100", amt, f"client:{target['client_id']}")], "FH",
                           {"kind": "hand_applied", "id": rc["receipt_id"]}, f"FH|applied|{ref}", approval_ref=request_id,
                           actor="andre")
        if loose:
            op.put("receipts", line["receipt_id"], {**line, "status": "settled", "belongs_to": rc["receipt_id"]})
        else:                                         # page and metadata named two invoices: Andre says it is the page's (K7)
            op.put("receipts", rc["receipt_id"], {**rc, "status": "matched", "invoice_id": owner["invoice_id"],
                                                  "settled_for": owner["invoice_id"]})
        b = op.get("breaks", rid("brk", "unapplied", line["receipt_id"]))
        if b is not None and b["status"] == "open":
            op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolution": {
                "basis": "Andre settled it onto a payment", "approved_by": "andre", "at": iso(self._now())}})
        self._restate_payment(op, rc["receipt_id"])
        op.record(derived_id("handa", ref), "movement_applied_by_hand", "andre", rc["receipt_id"],
                  {"receipt_id": rc["receipt_id"], "line_receipt_id": line["receipt_id"], "amount": M.fmt(amt)},
                  f"Andre settled a known movement onto a payment: {M.fmt(amt)}")
        return e["entry_id"] if e else known["entry_id"]

    def _stripe_movements(self, g: Gather, pi: str) -> dict | None:
        """{balance transaction id: (signed amount, what it is, dispute id or None, Stripe's fee, its day)}: all that moved for a payment."""
        port = self.ports.stripe_in
        p = g.call("stripe", "payment", (pi,), lambda: port.payment(pi), StripePayment(False))
        refunds = g.call("stripe", "refunds", (pi,), lambda: port.refunds(pi), StripeRefunds(False))
        ids = g.call("stripe", "disputes", (pi,), lambda: port.disputes(pi), StripeDisputes(False))
        if not (refunds.available and ids.available):
            return None
        disputes = []
        for did in ids.ids:
            d = g.call("stripe", "dispute", (did,), lambda did=did: port.dispute(did), StripeDispute(False))
            if not (d.available and d.found):
                return None
            disputes.append(d)
        return self._moves_of(p, refunds, disputes)

    @staticmethod
    def _moves_of(p: StripePayment, refunds: StripeRefunds, disputes: list) -> dict:
        out = {p.balance_txn: (M.D(p.gross), "payment", None, M.ZERO, p.on)} if p.found and p.balance_txn else {}
        if p.found and p.failure_txn:
            out[p.failure_txn] = (M.D(p.failure_amount), "failure", None, M.D(p.failure_fee or "0.00"), p.failure_on)
        for r in refunds.items:
            for ref, amount, on in ((r["txn_id"], r["txn_amount"], r.get("txn_on")),
                                    (r["failure_txn_id"], r["failure_amount"], r.get("failure_on"))):
                if ref:
                    out[ref] = (M.D(amount), "refund", None, M.ZERO, on)
        for d in disputes:
            out.update({t["txn_id"]: (M.D(t["amount"]), "dispute", d.dispute_id, M.D(t["fee"]), t.get("on"))
                        for t in d.txns})
        return out
