"""
One account of an invoice's money (red team round 2, M1 to M19). ``money_now`` computes it from the journal; this mixin
gives it the entries, checks it against the other records and against Stripe itself, and is the only place that says
whether an invoice is paid, whether a payment page may exist, and whether there is anything still unread.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from decimal import Decimal

import money as M
from clock import iso
from errors import Conflict, Invalid, NotFound, Unavailable
from intelligences import i01_journal as J
from money_now import CASH, FEE_KEYS, MoneyNow, compute, line_sum
from ports import StripeDispute, StripeDisputes, StripePayment, StripeRefunds, StripeSession
from service import Gather, Op, PostingRefused, derived_id, rid

ACTOR = "intel_02_receivables"
MEDIA = "media_prepayment"
LIVE_BUDGET_S = 8                                  # all of Stripe's answers for one status read
LIVE_WAIT_S = 5                                    # ... and how long it waits for the Stripe turn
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
    if d["status"] == "lost":
        return "lost"
    return "won" if d["status"] in DISPUTE_WON else "open"


class MoneyMixin:

    # --- which money belongs to an invoice ---------------------------------------------------------------------------

    def _all(self, coll: str, op: Op | None = None) -> list[dict]:
        if op is None or coll not in op.staged:
            return list(self.db[coll].values())
        return list({**self.db[coll], **op.staged[coll]}.values())

    def _invoice_pages(self, invoice_id: str, op: Op | None = None) -> list[dict]:
        return [s for s in self._all("stripe_sessions", op) if s["invoice_id"] == invoice_id]

    def _invoice_receipts(self, invoice_id: str, op: Op | None = None) -> tuple[list[dict], list[dict]]:
        """(payments applied to this invoice, payments that name it but are not applied). The page a payment was made on
        decides whose it is; the payment's own metadata counts only when no page of Finance's is known for it."""
        page_of = {s["payment_intent"]: s["invoice_id"] for s in self._all("stripe_sessions", op) if s.get("payment_intent")}
        applied, unapplied = [], []
        for rc in self._all("receipts", op):
            st = rc.get("stripe") or {}
            if rc.get("invoice_id") == invoice_id:
                applied.append(rc)
            elif rc.get("invoice_id") is None and invoice_id in (
                    page_of.get(st.get("payment_intent"), st.get("names_invoice_id")), rc.get("reference_token"),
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

    def _payment_entries(self, rc: dict, op: Op | None = None) -> list[dict]:
        by, pi = self._entries_by_source(), (rc.get("stripe") or {}).get("payment_intent")
        ids = {rc["receipt_id"]} | {d["dispute_id"] for d in self._all("stripe_disputes", op)
                                    if pi and d.get("payment_intent") == pi}
        return [e for i in ids for e in by.get(i, ())] + \
            [e for e in map(self._as_booked, op.staged_entries if op else ())
             if (e.get("source") or {}).get("id") in ids]

    def _money_now(self, inv: dict, op: Op | None = None) -> MoneyNow:
        applied, unapplied = self._invoice_receipts(inv["invoice_id"], op)
        return compute(M.D(inv["total"]), inv["status"] in ("issued", "paid", "returned"),
                       [(self._payment_entries(rc, op), M.D(rc["amount"])) for rc in applied],
                       [(self._payment_entries(rc, op), M.D(rc["amount"])) for rc in unapplied])

    def _restate(self, op: Op, invoice_id: str | None) -> None:
        """The one place that says ``paid`` or ``issued`` after money moved on a ZBM service, retainer or subscription
        invoice: paid while any of the price is here or only withheld, whichever payment it came from."""
        inv = op.get("invoices", invoice_id) if invoice_id else None
        if inv is None or inv["entity"] != "zbm" or inv["kind"] == MEDIA or inv["status"] not in ("issued", "paid"):
            return
        m = self._money_now(inv, op)
        if m.here + m.withheld_applied > 0:
            if inv["status"] == "issued":
                op.put("invoices", invoice_id, {**inv, "status": "paid", "paid_at": iso(self._now())})
        elif inv["status"] == "paid" and not inv.get("held_compliance"):
            # AEGIS r10 RTM-05: a held invoice is never silently re-opened; Andre's release does it
            op.put("invoices", invoice_id, {**inv, "status": "issued", "paid_at": None})

    # --- what is still unread ----------------------------------------------------------------------------------------

    def _marks(self) -> dict:
        """Verified events whose work is not finished, from the moment the signature was checked. In memory, so that a
        ledger that is down cannot hide one; those that can take money back are written to the log as well."""
        return self.__dict__.setdefault("_stripe_marks", {})

    def _mark(self, ev: dict, kind: str | None) -> None:
        if kind not in ("session", "payment", "charge", "dispute"):
            return
        pi = ev["object_id"] if kind == "payment" else ev["payment_intent"]
        with self.lock:
            if ev["event_id"] in self.db["stripe_events"]:
                return
            self._marks()[ev["event_id"]] = {"kind": kind, "object_id": ev["object_id"], "payment_intent": pi}
            op = Op(self, f"sev|{ev['event_id']}|unread", ACTOR, ev["event_id"])
            if kind == "dispute":
                rec = self.db["stripe_disputes"].get(ev["object_id"]) or self._new_dispute(ev["object_id"], None)
                pi = rec.get("payment_intent") or pi
                if not rec.get("unread") or rec.get("payment_intent") != pi:
                    op.put("stripe_disputes", ev["object_id"], {**rec, "payment_intent": pi, "unread": True})
            elif kind == "charge":
                self._mark_receipt(op, pi, ev["object_id"], ev["event_id"])
            try:
                self._commit(op)
            except Unavailable:
                pass                                # the mark in memory stands; the event itself will answer 503

    def _mark_receipt(self, op: Op, pi: str | None, charge: str | None, why: str) -> None:
        for rc in self.db["receipts"].values():
            st = rc.get("stripe") or {}
            if st and (st.get("payment_intent") == pi or pi is None and st.get("charge") == charge) and not rc.get("unread"):
                op.put("receipts", rc["receipt_id"], {**rc, "unread": why})

    def _unmark(self, event_id: str | None = None, pi: str | None = None) -> None:
        with self.lock:
            marks = self._marks()
            pages = {s["session_id"] for s in self.db["stripe_sessions"].values() if pi and s.get("payment_intent") == pi}
            for k in [k for k, v in marks.items() if k == event_id or (pi and v["payment_intent"] == pi)
                      or v["object_id"] in pages]:
                del marks[k]

    @staticmethod
    def _payment_was_read(op: Op, pi: str | None) -> None:
        """Stripe's answers about this payment are read and booked in this operation: nothing older is unread."""
        rct = rid("rct", "stripe", pi) if pi else None
        rc = op.get("receipts", rct) if rct else None
        if rc is not None and rc.get("unread"):
            op.put("receipts", rct, {k: v for k, v in rc.items() if k != "unread"})

    def _invoice_marked(self, invoice_id: str, receipts: list[dict]) -> bool:
        pages = self._invoice_pages(invoice_id)
        pis = {(rc.get("stripe") or {}).get("payment_intent") for rc in receipts} | {s.get("payment_intent") for s in pages}
        ids = {(rc.get("stripe") or {}).get("charge") for rc in receipts} | {s["session_id"] for s in pages}
        pis.discard(None)
        ids.discard(None)
        return any(rc.get("unread") for rc in receipts) or any(
            v["payment_intent"] in pis or v["object_id"] in ids for v in list(self._marks().values()))

    def _invoice_dispute(self, invoice_id: str, receipts: list[dict]) -> str:
        """``open``, else the worst past one: ``lost`` | ``won`` | ``none``."""
        pis = {(rc.get("stripe") or {}).get("payment_intent") for rc in receipts}
        pis |= {s.get("payment_intent") for s in self._invoice_pages(invoice_id)}
        pis.discard(None)
        states = {dispute_state(d) for d in self.db["stripe_disputes"].values() if d.get("payment_intent") in pis}
        if any(v["kind"] == "dispute" and v["payment_intent"] in pis for v in list(self._marks().values())):
            states.add("open")
        for d in self.db["disputes"].values():       # disputes Andre opened by hand on the invoice
            if d["invoice_id"] == invoice_id:
                states.add(d["status"] if d["status"] in ("open", "lost") else "won")
        return next((s for s in ("open", "lost", "won") if s in states), "none")

    DISPUTED = "a dispute is open on this invoice"

    # --- the page rule, for every caller -----------------------------------------------------------------------------

    def _page_refusal(self, invoice_id: str) -> str | None:
        """Why no client may be handed a payment page for this invoice now, or None. Under the lock."""
        inv = self.db["invoices"][invoice_id]
        if inv["status"] != "issued":
            return f"only an issued invoice can be paid; this one is {inv['status']}"
        applied, unapplied = self._invoice_receipts(invoice_id)
        m = self._money_now(inv)
        if self._invoice_dispute(invoice_id, applied + unapplied) == "open":
            return self.DISPUTED
        if not m.nothing:
            return "money for this invoice is already here; give it back or apply it first"
        if m.seen and self._invoice_marked(invoice_id, applied + unapplied):
            return "Stripe reported a change on this invoice's payment that is not read yet"
        if inv["kind"] != MEDIA and m.problems:
            return "Finance's records about this invoice's money disagree; Andre settles it first"
        return None

    # --- Stripe, asked now -------------------------------------------------------------------------------------------

    def _ask_stripe(self, invoice_id: str) -> str:
        """Every Stripe payment of this invoice, read and booked now: payment, refunds, disputes; and every page that
        may still be open, for a payment nobody told Finance of. ``ok`` only if all of it was read in time, booked, and
        equals the journal; ``busy`` | ``failed`` | ``disagrees`` otherwise."""
        port = self.ports.stripe_in
        lk = self._stripe_lock()
        if not lk.acquire(timeout=LIVE_WAIT_S):
            return "busy"
        try:
            with self.lock:
                applied, unapplied = self._invoice_receipts(invoice_id)
                pis = sorted({(rc.get("stripe") or {}).get("payment_intent") for rc in applied + unapplied} - {None}
                             | {s.get("payment_intent") for s in self._invoice_pages(invoice_id)} - {None})
                pages = [s["session_id"] for s in self._invoice_pages(invoice_id) if self._page_state(s) == "open"]
                now = iso(self._now())
                self.__dict__["_ask_n"] = self.__dict__.get("_ask_n", 0) + 1
                g = Gather(self, f"ask|{invoice_id}|{now}|{self._ask_n}", ACTOR, invoice_id)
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
                            self._commit(op)
                        pis += [a.payment_intent] if a.payment_intent and a.payment_intent not in pis else []
                for pi in pis:
                    said = self._ask_payment(g, port, pi)
                    if said != "ok":
                        with self.lock:
                            op = Op(self, f"ask|{invoice_id}|{pi}|unread", ACTOR, invoice_id)
                            self._mark_receipt(op, pi, None, "not readable when asked")
                            self._commit(op)
                        worst = said
            return worst
        finally:
            lk.release()

    def _ask_payment(self, g: Gather, port, pi: str) -> str:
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
            if p.disputed and not disputes:
                return "disagrees"
        check = self._payment_activation(g, p)
        with self.lock:
            op = Op(self, f"{g.op_id}|{pi}", ACTOR, g.subject, g)
            op.compliance_check, op.refunds = check, refunds
            try:
                self._stripe_payment(op, p)
                for d in disputes:
                    if d.status == "won" and not d.txns:
                        return "disagrees"           # won, and no word of the money's way back
                    self._stripe_dispute(op, d)
            except (Invalid, PostingRefused, Unavailable):
                return "failed"
            self._payment_was_read(op, pi)
            rc = op.get("receipts", rid("rct", "stripe", pi))
            if rc is not None:
                booked = M.total(line_sum(e, ("1060",)) for e in self._payment_entries(rc, op)
                                 if not str(e["idempotency_key"]).startswith(FEE_KEYS))
                stripe = M.D(p.gross) + (M.D(p.failure_amount) if p.failure_amount else M.ZERO)
                stripe += M.total(M.D(x) for r in refunds.items for x in (r["txn_amount"], r["failure_amount"]) if x)
                stripe += M.total(M.D(t["amount"]) for d in disputes for t in d.txns)
                if booked != stripe:
                    self._commit(op)
                    return "disagrees"
            self._commit(op)
        self._unmark(pi=pi)
        return "ok"

    def _unclear_breaks(self, inv: dict, causes: list[str]) -> None:
        """One break per invoice and cause for Andre; closed again by itself once that cause is gone."""
        with self.lock:
            op = Op(self, f"unclear|{inv['invoice_id']}|{'|'.join(causes)}", ACTOR, inv["invoice_id"])
            for b in self.db["breaks"].values():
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
        e = self._post(op, "zbm", [debit, J.cr("1010", amt)], "F11x", {"kind": "receipt_return", "id": rct},
                       f"F11x|{rct}|{body['return_ref_sha256']}", actor=ACTOR, fact=True)
        op.put("receipts", rct, {**rc, "status": "returned", "returned": {
            "return_code": body["return_code"], "value_date": str(body["value_date"]),
            "return_ref_sha256": body["return_ref_sha256"], "entry_id": e["entry_id"], "at": iso(self._now())}})
        self._withdraw_client_receipt(op, rct)
        held = (inv or {}).get("held_compliance") or rc.get("held_compliance")
        if held and owner is not None:
            self._held_refund_mark(op, owner, held, rct, amt, amt, notes=self.HELD_RETURN_NOTE,
                                   how="returned by the bank")
        self._restate(op, inv["invoice_id"] if inv else None)
        op.record(derived_id("rctx", rct), "deposit_returned", ACTOR, rct,
                  {"receipt_id": rct, "amount": M.fmt(amt), "entity": "zbm", "entry_id": e["entry_id"],
                   "return_code": body["return_code"]}, f"Client payment returned by the bank: {M.fmt(amt)}")
        return {"receipt_id": rct, "entry_id": e["entry_id"], "amount": M.fmt(amt)}

    @staticmethod
    def _gave_back(e: dict) -> bool:
        """An entry of money that went back to the client: what releases a hold on it (``basis: refund``)."""
        flow = (e.get("memo_code"), (e.get("source") or {}).get("kind"))
        return flow in (("F7r", "stripe_refund"), ("F11x", "receipt_return")) or \
            flow == ("FH", "hand") and line_sum(e, CASH) < 0

    def _no_longer_here(self, rc: dict) -> Decimal:
        """How much of a payment is gone again, by the journal."""
        return M.D(rc["amount"]) - M.total(line_sum(e, CASH) for e in self._payment_entries(rc)
                                           if not str(e["idempotency_key"]).startswith(FEE_KEYS))

    def _known_movement(self, ref: str) -> bool:
        if any(ref in str(e["idempotency_key"]).split("|") for e in self.entries):
            return True
        return any(rc.get("bank_txn_ref_sha256") == ref for rc in self.db["receipts"].values())

    def settle_movement(self, request_id: str, receipt_id: str, body: dict) -> dict:
        """Andre only: one movement Finance is missing. A Stripe payment's movement must be one Stripe itself shows, asked
        now, with this amount; a bank movement carries the hash of the bank's reference. Never an identity that is
        already in the books. Money IN that only this entry says is shown as ``by_hand`` and opens a break. If more
        went back than a Stripe payment brought, the client's bank payment of the difference is booked on it: up to
        nothing and never above, so it can never be a reason for a yes."""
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
            pi = (rc.get("stripe") or {}).get("payment_intent")
            if bool(body["stripe_txn"]) == bool(body["bank_ref_sha256"]) or (body["stripe_txn"] and not pi):
                raise Invalid("a Stripe payment's movement names stripe_txn, a bank movement bank_ref_sha256")
            ref, by_bank = body["stripe_txn"] or body["bank_ref_sha256"], not body["stripe_txn"]
        with self._stripe_turn("a movement booked by hand") if pi else nullcontext():
            did = None
            if not by_bank:
                g = Gather(self, f"settle|{request_id}|{iso(self._now())}", ACTOR, receipt_id)
                seen = self._stripe_movements(g, pi)
                if seen is None:
                    raise Unavailable("Stripe cannot show this payment's movements now; nothing was booked")
                if ref not in seen or seen[ref][0] != sign:
                    raise Conflict("Stripe shows no such movement of this payment with this amount")
                did = seen[ref][1]
            with self.lock:
                rc = self.db["receipts"][receipt_id]
                if self._known_movement(ref):
                    raise Conflict("this movement is already in the books")
                cash = M.total(line_sum(e, CASH) for e in self._payment_entries(rc)
                               if not str(e["idempotency_key"]).startswith(FEE_KEYS))
                if pi and by_bank and not (sign > 0 and cash + sign <= 0):
                    raise Invalid("a bank movement on a Stripe payment only gives back what was taken beyond it")
                if not pi and not M.ZERO <= cash + sign <= M.D(rc["amount"]):
                    raise Invalid("more than this payment ever brought, or more than is left of it")
                op = Op(self, f"settle|{request_id}", "andre", receipt_id)
                acct, amt = "1010" if by_bank else "1060", abs(sign)
                other = ("1100", amt, f"client:{inv['client_id']}") if inv else ("2070", amt)
                lines = [J.dr(acct, amt), J.cr(*other)] if sign > 0 else [J.dr(*other), J.cr(acct, amt)]
                e = self._post(op, "zbm", lines, "FH", {"kind": "hand_dispute" if did else "hand", "id": did or receipt_id},
                               f"FH|{ref}", approval_ref=request_id, actor="andre", fact=True)
                if did:
                    d = self.db["stripe_disputes"].get(did) or self._new_dispute(did, pi)
                    op.put("stripe_disputes", did, {**d, "posted_txns": [*d["posted_txns"], ref], "by_hand": True})
                held = (inv or {}).get("held_compliance") or rc.get("held_compliance")
                owner = inv or self.db["invoices"].get((held or {}).get("attributed_invoice_id") or "")
                if held and owner is not None and sign < 0:
                    self._held_refund_mark(op, owner, held, receipt_id, amt, amt, notes=self.HELD_RETURN_NOTE,
                                           how="booked by hand")
                if sign > 0:
                    bid = rid("brk", "hand_money_in", ref)
                    op.put("breaks", bid, {
                        "break_id": bid, "leg": "hand_money_in", "subject": f"zbm:{acct}:{receipt_id}"[:160],
                        "difference": M.fmt(amt), "opened_at": iso(self._now()), "opened_on": self._today_la().isoformat(),
                        "owner": "andre", "explanation_code": "unknown", "status": "open", "receipt_id": receipt_id,
                        "resolution": None, "note": "money IN that was booked by hand: check it against the statement"})
                self._restate(op, rc.get("invoice_id"))
                op.record(derived_id("hand", ref), "movement_booked_by_hand", "andre", receipt_id,
                          {"receipt_id": receipt_id, "direction": body["direction"], "amount": M.fmt(amt), "ref": ref,
                           "evidence_sha256": body["evidence_sha256"], "entry_id": e["entry_id"]},
                          f"Andre booked a movement by hand: {body['direction']} {M.fmt(amt)}")
                resp = self._idem_add(op, key, h, {"receipt_id": receipt_id, "entry_id": e["entry_id"],
                                                   "ledger_event_ids": op.events, "request_id": request_id})
                self._commit(op)
            if pi:
                self._ask_payment(Gather(self, f"settle|{request_id}|{iso(self._now())}|after", ACTOR, receipt_id),
                                  self.ports.stripe_in, pi)
        return resp

    def _stripe_movements(self, g: Gather, pi: str) -> dict | None:
        """{balance transaction id: (signed amount, dispute id or None)} of everything after the payment itself."""
        port = self.ports.stripe_in
        refunds = g.call("stripe", "refunds", (pi,), lambda: port.refunds(pi), StripeRefunds(False))
        ids = g.call("stripe", "disputes", (pi,), lambda: port.disputes(pi), StripeDisputes(False))
        if not (refunds.available and ids.available):
            return None
        out = {r[a]: (M.D(r[b]), None) for r in refunds.items
               for a, b in (("txn_id", "txn_amount"), ("failure_txn_id", "failure_amount")) if r[a]}
        for did in ids.ids:
            d = g.call("stripe", "dispute", (did,), lambda did=did: port.dispute(did), StripeDispute(False))
            if not (d.available and d.found):
                return None
            out.update({t["txn_id"]: (M.D(t["amount"]), did) for t in d.txns})
        return out
