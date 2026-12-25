"""
The audit desk's reads and requests (caller ``audit_desk``: the audit job).

The job never approves, voids, refunds or signs. Here it reads one answer about its OWN invoice, taken at one moment:
what was taken back, whether a dispute is open and whether Compliance holds the money, besides the invoice's status.
The status alone is not enough: a fully refunded or charged-back invoice reads ``issued`` again (the client owes it
again), and an open dispute leaves it ``paid``.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta

import money as M
import reasons as R
from clock import iso, parse_iso
from errors import Conflict, NotFound, Unavailable
from intelligences import i02_receivables as I2
from money_now import CASH, line_sum
from ports import SowPrice, StripeSession
from service import Gather, InvalidReasons, Op, QuietGather, Refused, rid, sha

AUDIT_DESK = "audit_desk"
ACTOR = "intel_02_receivables"
# the one line of an audit invoice, by the SOW it is for
SOW_LINES = {"sow_revenue_recovery": "revenue_recovery_services", "sow_seo_audit": "seo_audit_services"}
DUE_DAYS = 15
# How long after a payment, in days, its money can still move without us (read 2026-12-24):
#   card: disputes come "usually within 120 days", the networks allow up to 540 from the payment
#     (docs.stripe.com/disputes/how-disputes-work, stripe.com/resources/more/chargeback-time-limits-in-the-uk)
#   bank debit: 60 calendar days on a personal account, 2 business days on a business one
#     (docs.stripe.com/payments/ach-direct-debit); a transfer into our bank gets the same 60 (nacha.org).
#     10 more for settlement and holidays: our own margin. Late returns outside these days exist and are not covered
#   a refund can fail up to 30 days from its post date (docs.stripe.com/refunds), plus our margin of 10
#   a lost dispute can be reversed at any time ("weeks or months", no limit given): 180 is our own choice
CARD_DAYS, BANK_DAYS, REFUND_DAYS, DISPUTE_DAYS = 540, 70, 40, 180

# Every condition of a yes, and of "nothing can move any more", by name: all must hold. Each has its own test
# (tests/test_conditions.py); a condition without one fails there. ``v``: ``_desk_view`` plus ``asked``.
_ASKED = {"stripe_agrees": lambda v: v["asked"] in ("ok", "not_needed"), "no_dispute": lambda v: v["dispute"] != "open",
          "not_held": lambda v: not v["held"], "no_unread_event": lambda v: not v["marked"],
          "no_refund_pending": lambda v: not v["pending"], "nothing_unclear": lambda v: not v["causes"]}
DELIVER = {**_ASKED, "invoice_paid": lambda v: v["inv"]["status"] == "paid", "price_is_here": lambda v: v["m"].price_is_here}
SETTLED = {**_ASKED, "no_page": lambda v: v["page"] in ("none", "ended"),
           "no_page_request_unanswered": lambda v: not v["trying"], "nothing_extra": lambda v: v["m"].extra <= 0}


def _version(ref: dict) -> str:
    return ref["version"] if isinstance(ref["version"], str) else f"{ref['version']}.0"


class AuditDeskMixin:

    def _desk_invoice(self, invoice_id: str) -> dict:
        """The job sees only the invoices it drafted; any other one is "not there"."""
        inv = self.db["invoices"].get(invoice_id)
        if inv is None or inv.get("drafted_by") != AUDIT_DESK:
            raise NotFound("no such invoice")
        return inv

    # --- the draft: one line, for a SOW this client accepted, at that SOW's price ------------------------------

    @staticmethod
    def _desk_shape(body: dict) -> list[dict]:
        lines, ref = body["lines"], body["legal_ref"]
        ok = (body["entity"] == "zbm" and body["kind"] == "service" and len(lines) == 1
              and lines[0]["line_code"] == SOW_LINES.get(ref["doc_id"]) and lines[0]["quantity"] == 1
              and set(body["payment_methods"]) <= {"card", "ach"} and body["due_days"] == DUE_DAYS
              and not lines[0].get("description")
              and not any(body.get(k) for k in ("campaign_id", "recurring", "notes", "template_vars")))
        return [] if ok else [R.item("JOURNAL_INVALID", "the audit desk drafts one ZBM service invoice: one line of "
                                     f"the SOW's own kind, quantity 1, card or ACH, due in {DUE_DAYS} days, no text")]

    def _one_bill_per_order(self, invoice_id: str, drafted_by: str, client_id: str, ref: dict,
                            sow_number: str | None) -> None:
        """M5, M13: an order is billed once. The same order is the same client with the same SOW document and version (a
        second link for it is a second acceptance, not a second order), or the same order number (a corrected fill). The
        rule holds whenever one of the two invoices is the audit desk's; a void invoice bills nothing. Under the lock."""
        def same(x: dict) -> bool:
            a, b = x["legal_ref"], ref
            return a["acceptance_id"] == b["acceptance_id"] or (a["doc_id"], _version(a)) == (b["doc_id"], _version(b)) \
                or bool(sow_number) and x.get("sow_number") == sow_number
        if any(x["invoice_id"] != invoice_id and x["entity"] == "zbm" and x["status"] != "void"
               and x["client_id"] == client_id and AUDIT_DESK in (x.get("drafted_by"), drafted_by) and same(x)
               for x in self.db["invoices"].values()):
            raise Conflict("this accepted SOW already has an invoice")

    def _desk_known_draft(self, request_id: str, body: dict, sow_number: str | None = None) -> dict | None:
        """The invoice this request already made, at any time after (the job may ask again hours after a crash). Under
        the lock."""
        inv = self.db["invoices"].get(rid("inv", AUDIT_DESK, request_id))
        ref = dict(body["legal_ref"])
        if inv is not None:
            same = (inv["client_id"], inv["legal_ref"], inv["payment_methods"], inv["total"],
                    [ln["line_code"] for ln in inv["lines"]]) == \
                (body["client_id"], ref, sorted(set(body["payment_methods"])), M.fmt(I2.lines_total(body["lines"])),
                 [ln["line_code"] for ln in body["lines"]])
            if not same:
                raise Conflict("request_id already used with a different body")
            return {"invoice": self.get_invoice(inv["invoice_id"], full=False), "ledger_event_ids": [],
                    "request_id": request_id}
        self._one_bill_per_order(rid("inv", AUDIT_DESK, request_id), AUDIT_DESK, body["client_id"], ref, sow_number)
        return None

    @contextmanager
    def _desk_drafting(self, request_id: str):
        """While a draft of the desk is being worked on nobody is told that there is none."""
        busy = self.__dict__.setdefault("_desk_busy", {})
        with self.lock:
            busy[request_id] = busy.get(request_id, 0) + 1
        try:
            yield
        finally:
            with self.lock:
                busy[request_id] -= 1
                if not busy[request_id]:
                    del busy[request_id]

    def desk_draft_lookup(self, request_id: str) -> dict:
        """Is there an invoice for this request id of the desk? A pure read, under the lock that drafts."""
        with self.lock:
            if self.closed:
                raise Unavailable("Finance is stopping; ask again")
            inv = self.db["invoices"].get(rid("inv", AUDIT_DESK, request_id))
            if inv is not None:
                return {"request_id": request_id, "found": True, "invoice_id": inv["invoice_id"],
                        "content_sha256": inv["content_sha256"]}
            if self.__dict__.get("_desk_busy", {}).get(request_id):
                raise Unavailable("this draft is being worked on now; ask again")
            return {"request_id": request_id, "found": False}

    def _desk_draft_check(self, request_id: str, body: dict) -> tuple[dict | None, str | None]:
        """(the invoice this request already made, or None; the order number Legal has for the SOW)."""
        problems = self._desk_shape(body)
        if problems:
            raise InvalidReasons("invoice draft refused", problems)
        with self.lock:
            known = self._desk_known_draft(request_id, body)
            if known is not None:
                return known, None
            self.require_rules()
        g = Gather(self, f"desk-draft|{request_id}|{iso(self._now())}", ACTOR, body["client_id"])
        ans = self._ask_sow(g, body["client_id"], body["legal_ref"])
        if not ans.available:
            raise Unavailable("Legal (37) cannot say what this client accepted; nothing was drafted",
                              ledger_event_ids=g.events)
        why = None
        if not ans.accepted:
            why = R.item("LEGAL_NOT_CURRENT", "this client has not accepted this SOW")
        elif not ans.in_force:
            why = R.item("LEGAL_NOT_CURRENT", "the accepted SOW is no longer in force")
        elif ans.price is None:
            why = R.item("LEGAL_NOT_CURRENT", "the accepted SOW has no price Legal can read")
        elif M.D(ans.price) != I2.lines_total(body["lines"]):
            why = R.item("AMOUNT_OUT_OF_RANGE", f"the accepted SOW says {ans.price}, not "
                                                f"{M.fmt(I2.lines_total(body['lines']))}")
        if why:
            raise Refused("invoice draft refused", [why], ledger_event_ids=g.events)
        return None, ans.sow_number

    def _ask_sow(self, g: Gather, client_id: str, ref: dict) -> SowPrice:
        legal, args = self.ports.legal, (client_id, ref["doc_id"], _version(ref), ref["doc_sha256"], ref["acceptance_id"])
        return g.call("legal_37", "sow_price", args, lambda: legal.sow_price(*args), SowPrice(False))

    # --- the payment page -----------------------------------------------------------------------------------------

    def _desk_checkout_key(self, request_id: str, invoice_id: str, route: str = "stripe-checkout") -> tuple[tuple, str]:
        """Only for its own invoice; the same request id never means another invoice. No age limit: Finance keeps one
        live page per invoice, so asking again is always safe."""
        key, h = (AUDIT_DESK, request_id), sha({"route": f"{route}/{invoice_id}", "body": invoice_id})
        with self.lock:
            self._desk_invoice(invoice_id)
            ent = self.idem.get(key)
            if ent is None:                          # bound to this invoice before anything else is asked (M15, M19)
                op = Op(self, f"desk-page|{request_id}", ACTOR, invoice_id)
                self._idem_add(op, key, h, {"invoice_id": invoice_id})
                self._commit(op)
            elif ent["h"] != h:
                raise Conflict("request_id already used with a different body")
        return key, h

    def _desk_sow_still_stands(self, request_id: str, invoice_id: str) -> None:
        """M8: no payment page once the SOW is no longer in force at Legal; pages still open are closed at this request.
        A client who has paid is not touched: he accepted while it was in force."""
        with self.lock:
            inv = dict(self._desk_invoice(invoice_id))
        g = Gather(self, f"desk-sow|{request_id}|{iso(self._now())}", ACTOR, invoice_id)
        ans = self._ask_sow(g, inv["client_id"], inv["legal_ref"])
        if not ans.available:
            raise Unavailable("Legal (37) cannot say whether the SOW is still in force; no page was made",
                              ledger_event_ids=g.events)
        if ans.accepted and ans.in_force:
            return
        with self._stripe_turn("checkout: close the pages of a SOW not in force"):
            with self.lock:
                pages = [s["session_id"] for s in self._invoice_pages(invoice_id) if s["status"] == "open"]
            self._close_pages(g, f"desk-sow|{invoice_id}", invoice_id, pages)
        raise Refused("no payment page for this invoice", [R.item("LEGAL_NOT_CURRENT", "the accepted SOW is no longer in "
                                                                                       "force")], ledger_event_ids=g.events)

    def _desk_payable(self, invoice_id: str) -> None:
        """The page rule for every caller is ``_page_refusal``. The audit desk never asks the client to pay twice, also
        not after everything went back: once money was seen, only Andre decides what happens next. Under the lock."""
        if self._money_now(self._desk_invoice(invoice_id)).seen:
            raise Conflict("money was already seen on this invoice; no new payment page")

    # --- the status ------------------------------------------------------------------------------------------------

    def _page_state(self, s: dict) -> str | None:
        """``open`` | ``being_paid`` | ``ended``, or None when only Stripe can say."""
        pi = s.get("payment_intent")
        if s["status"] in ("expired", "payment_failed") or self._booked(pi):
            return "ended"
        if s["status"] == "complete":
            return "being_paid" if pi else None
        # open, or invoice_paid (the invoice was paid and this page is not confirmed closed yet)
        return "open" if parse_iso(s["expires_at"]) > self._now() else None

    def _refresh_pages(self, invoice_id: str) -> None:
        """A page past its end, or complete without a payment id, on which no word from Stripe was booked: read it
        back. No usable answer = 503 (never "no page": a client may have paid on it)."""
        with self.lock:
            if not any(self._page_state(s) is None for s in self._invoice_pages(invoice_id)):
                return
        port = self.ports.stripe_in
        with self._stripe_turn("audit status"):
            with self.lock:
                todo = [s["session_id"] for s in self._invoice_pages(invoice_id) if self._page_state(s) is None]
            g = QuietGather(self, f"audit-status|{invoice_id}|{iso(self._now())}", ACTOR, invoice_id)
            for sid in todo:
                a = g.call("stripe", "session", (sid,), lambda sid=sid: port.session(sid), StripeSession(False))
                if a.available and a.found and a.status == "open":      # its time here is over: nobody pays on it any more
                    a = self._expire_page(g, sid)
                if not (a.available and a.found and a.session_id == sid and a.status in ("complete", "expired")
                        and a.livemode == self.cfg.stripe_livemode and (a.status == "expired" or a.payment_intent)):
                    raise Unavailable("Stripe has not said how a payment page of this invoice ended; ask again")
                with self.lock:
                    op = Op(self, f"audit-status|{sid}", ACTOR, invoice_id, g)
                    op.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": a.status,
                                                    "payment_intent": a.payment_intent})
                    self._commit(op)

    def _desk_view(self, invoice_id: str) -> dict:
        """Everything Finance's own records say, from one moment. Under the lock."""
        inv = self._desk_invoice(invoice_id)
        applied, unapplied = self._invoice_receipts(invoice_id)
        receipts = applied + unapplied
        m = self._money_now(inv)
        pages = {self._page_state(s) for s in self._invoice_pages(invoice_id)}
        if None in pages:
            raise Unavailable("a payment page of this invoice ended while it was read; ask again")
        page = next((x for x in ("being_paid", "open", "ended") if x in pages), "none")
        dispute = self._invoice_dispute(invoice_id, receipts)
        causes = list(m.problems)
        twice = self._named_twice(invoice_id)
        if twice:
            causes.append("PAYMENT_NAMES_TWO_INVOICES")
        if inv["status"] in ("issued", "paid") and not inv.get("held_compliance") \
                and (inv["status"] == "paid") != (m.counted > 0):
            causes.append("STATUS_DISAGREES")
        if m.off and inv["status"] in ("issued", "paid"):
            causes.append("OLD_LOSS_CORRECTED_BY_HAND" if self._corrected_by_hand(inv, m) else "BOOKS_DISAGREE")
        if any((rc.get("stripe") or {}).get("refund_unmatched") for rc in receipts):
            causes.append("OLD_REFUNDS_NOT_IDENTIFIED")
        pending = any((rc.get("stripe") or {}).get("refund_pending") for rc in receipts)
        # a page whose making was never answered can be paid only until the end that was asked for it (P46)
        t = inv.get("page_try")
        trying = bool(t) and t["expires"] > int(self._now().timestamp())
        return {"trying": trying, "inv": inv, "m": m, "seen": m.seen or twice, "page": page, "dispute": dispute, "causes": causes, "pending": pending,
                "marked": self._invoice_marked(invoice_id, receipts),
                # beside money already here, an open page is asked too: he may have paid again on it
                "stripe": any(rc.get("stripe") for rc in receipts) or page == "being_paid" or page == "open" and m.seen
                or self._invoice_marked(invoice_id, receipts, nameless=False),
                # held, never why (AEGIS r6): the reason and the ground are Andre's
                "held": bool(inv.get("held_compliance") or any(rc.get("held_compliance") for rc in receipts))}

    @staticmethod
    def _days_open(e: dict, rc: dict) -> int | None:
        """For how many days the movement of this entry can still be undone without anybody here acting: by what kind of money it
        is, never by who booked it (P3). None: no money moved."""
        kind = (e.get("source") or {}).get("kind") or ""
        if "dispute" in kind:
            return DISPUTE_DAYS
        if line_sum(e, CASH) == 0:
            return None
        if line_sum(e, ("1010",)) != 0 or e["memo_code"] == "F13x" or kind == "hand_failure":
            return BANK_DAYS                         # a transfer or a bank debit, in or out
        if e["memo_code"] in ("F7r", "FH"):
            return REFUND_DAYS
        return BANK_DAYS if rc.get("method") == "stripe_ach" else CARD_DAYS

    def _settled_after(self, invoice_id: str) -> date | None:
        """The last day on which money of this invoice can still move without anybody here acting, by the days above. From
        the day each movement happened at Stripe or the bank; where nobody said it, from its booking, which is never earlier. A
        dispute counts from the day Finance read that it is over, too. Nothing ever seen: a transfer for the invoice can
        still come; the days of a bank payment after it was drafted, issued, or its last page ended (our own choice)."""
        days = []
        for rc in sum(self._invoice_receipts(invoice_id), []):
            for e in self._payment_entries(rc):
                more, on = self._days_open(e, rc), None if e.get("reverses_entry_id") else (e.get("source") or {}).get("on")
                if more is not None:
                    days.append((date.fromisoformat(on) if on else parse_iso(e["posted_at"]).date()) + timedelta(days=more))
            pi = (rc.get("stripe") or {}).get("payment_intent")
            days += [date.fromisoformat(d["closed_on"]) + timedelta(days=DISPUTE_DAYS) for d in
                     self.db["stripe_disputes"].values() if pi and d.get("payment_intent") == pi and d.get("closed_on")]
        if not days and self.db["invoices"][invoice_id]["status"] != "void":
            inv = self.db["invoices"][invoice_id]
            asked = [inv["drafted_at"], inv.get("issued_at"), *(s["expires_at"] for s in self._invoice_pages(invoice_id))]
            days = [parse_iso(max(x for x in asked if x)).date() + timedelta(days=BANK_DAYS)]
        return max(days, default=None)

    def _settled(self, v: dict, after: date | None) -> bool:
        """A void invoice on which nothing was ever paid is settled at once."""
        return all(holds(v) for holds in SETTLED.values()) and (after is None or self._today_la() > after)

    @staticmethod
    def _desk_state(v: dict) -> str:
        m = v["m"]
        if v["causes"] or v["marked"] and m.seen:
            return "unclear"
        if v["dispute"] == "open":
            return "disputed"
        if not m.seen:
            return "on_its_way" if v["page"] == "being_paid" else "none"
        if m.nothing:
            return "gone"
        if m.extra > 0:
            return "extra"
        return "here" if m.price_is_here else "part"

    def audit_status(self, invoice_id: str) -> dict:
        """The one answer the audit job acts on. ``deliver_ok`` is true only if exactly the price is here now, nothing is
        open, held, pending, unread or unclear, AND Stripe, asked at this moment for every payment of the invoice, says
        the same as the journal. Every loss of an event ends here."""
        with self.lock:
            self._desk_invoice(invoice_id)
        self._refresh_pages(invoice_id)
        with self.lock:
            v = self._desk_view(invoice_id)
        asked, since = "not_needed", None
        if v["stripe"] or v["causes"]:
            asked, since = self._ask_stripe(invoice_id) if v["stripe"] else (asked, since)
            with self.lock:
                if {"STATUS_DISAGREES", "BOOKS_DISAGREE"} & set(v["causes"]) and asked in ("ok", "not_needed"):
                    op = Op(self, f"restate|{invoice_id}|{iso(self._now())}", ACTOR, invoice_id)
                    self._restate(op, invoice_id)
                    self._commit(op)
                v = self._desk_view(invoice_id)
        said = ["STRIPE_DISAGREES"] if asked == "disagrees" else []
        if asked == "failed" and getattr(self.ports.stripe_in, "refused", ()):
            self._key_break()
        # P40: the price is here and another payment of his is on its way: the yes stands, Andre must stop or refund that one
        beside = ["SECOND_PAYMENT_ON_ITS_WAY"] * (v["page"] == "being_paid" and v["m"].price_is_here)
        self._unclear_breaks(v["inv"], v["causes"] + said + beside, self._waiting(v, asked), asked in ("ok", "not_needed"))
        with self.lock:
            # the answer, whole, from this moment: news that came while Stripe was asked is seen here (P4)
            v = self._desk_view(invoice_id)
            v["causes"] += said
            return {**self._desk_answer({**v, "asked": asked}, asked), "asked_at": iso(self._now()),
                    "stripe_unchanged_since": since}

    @staticmethod
    def _waiting(v: dict, asked: str) -> list[str]:
        """What usually ends by itself; if it lasts a day Andre gets a break (P39)."""
        return ["STRIPE_NOT_READABLE"] * (asked in ("failed", "busy")) + ["REFUND_PENDING"] * bool(v["pending"])

    def _desk_why(self, v: dict, asked: str, state: str) -> list[str]:
        """Every reason for a no, in words Andre can act on; empty only beside a yes."""
        said = {"none": "NOT_PAID", "on_its_way": "PAYMENT_ON_ITS_WAY", "part": "PART_IS_MISSING", "extra": "MORE_THAN_THE_PRICE",
                "gone": "MONEY_WENT_BACK"}
        out = [*v["causes"], *self._waiting(v, asked)]
        out += ["EVENT_NOT_CONFIRMED"] * v["marked"] + ["DISPUTE_OPEN"] * (v["dispute"] == "open")
        out += ["HELD_BY_COMPLIANCE"] * v["held"]
        out += [said[s] for s in (state,) if s in said]
        return sorted(set(out)) or ["NOT_PAID"]

    def _desk_answer(self, v: dict, asked: str) -> dict:
        inv, m, state = v["inv"], v["m"], self._desk_state(v)
        if asked in ("failed", "busy") and state in ("here", "extra", "part"):
            state = "unclear"
        after, yes = self._settled_after(inv["invoice_id"]), all(holds(v) for holds in DELIVER.values())
        return {"settled": self._settled(v, after), "settled_after": after.isoformat() if after else None,
                "invoice_id": inv["invoice_id"], "client_id": inv["client_id"], "entity": inv["entity"],
                "kind": inv["kind"], "status": inv["status"], "total": inv["total"], "currency": inv["currency"],
                "content_sha256": inv["content_sha256"], "legal_ref": dict(inv["legal_ref"]),
                "deliver_ok": yes, "why": [] if yes else self._desk_why(v, asked, state), "state": state,
                "unclear": sorted(set(v["causes"])), "stripe": asked, "here": M.sfmt(m.here + m.unapplied),
                "money_seen": v["seen"], "unapplied": M.sfmt(m.unapplied + max(M.ZERO, m.counted - m.total)), "refunded": M.sfmt(m.refunded),
                "charged_back": M.sfmt(m.charged_back), "failed_after_success": M.sfmt(m.failed), "by_hand": m.by_hand,
                "dispute": "open" if v["dispute"] == "open" else "none",
                "past_dispute": v["dispute"] if v["dispute"] in ("won", "lost") else "none",
                "held": v["held"], "page": v["page"],
                # beside a yes: the price is here, and another payment of his for it is running. Andre has a break (P40)
                "second_payment_on_its_way": v["page"] == "being_paid" and m.seen}
