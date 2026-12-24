"""
The audit desk's reads and requests (caller ``audit_desk``: the audit job, ADR draft in rr-audit-path DESIGN section 5).

The job never approves, voids, refunds or signs. Here it reads one answer about its OWN invoice, taken at one moment:
what was taken back, whether a dispute is open and whether Compliance holds the money, besides the invoice's status.
The status alone is not enough: a fully refunded or charged-back invoice reads ``issued`` again (the client owes it
again), and an open dispute leaves it ``paid``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

import money as M
from clock import iso, parse_iso
import reasons as R
from errors import Conflict, NotFound, Unavailable
from intelligences import i02_receivables as I2
from ports import SowPrice, StripePayment, StripeSession
from service import Gather, InvalidReasons, Op, Refused, rid, sha

AUDIT_DESK = "audit_desk"
ACTOR = "intel_02_receivables"
# Stripe's final dispute states; every other state, known or new, counts as open (fail closed)
DISPUTE_WON = ("won", "warning_closed", "prevented")
# the one line of an audit invoice, by the SOW it is for
SOW_LINES = {"sow_revenue_recovery": "revenue_recovery_services", "sow_seo_audit": "seo_audit_services"}
DUE_DAYS = 15
PAYMENT_DEAD = ("requires_payment_method", "canceled")      # AEGIS N6: a completed page whose payment then failed


def dispute_state(d: dict) -> str:
    """``open`` | ``won`` | ``lost`` of one ``stripe_disputes`` record. Only a dispute Stripe has decided, that Finance
    read back and booked, and whose money is no longer withheld is closed."""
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


class AuditDeskMixin:

    def _desk_invoice(self, invoice_id: str) -> dict:
        """The job sees only the invoices it drafted; any other one is "not there"."""
        inv = self.db["invoices"].get(invoice_id)
        if inv is None or inv.get("drafted_by") != AUDIT_DESK:
            raise NotFound("no such invoice")
        return inv

    def _invoice_pages(self, invoice_id: str) -> list[dict]:
        return [s for s in self.db["stripe_sessions"].values() if s["invoice_id"] == invoice_id]

    def _invoice_receipts(self, invoice_id: str) -> tuple[list[dict], list[dict]]:
        """(payments applied to this invoice, payments that name it but could not be applied: a second payment, a
        method no longer allowed, ...)."""
        pages = {s["payment_intent"] for s in self._invoice_pages(invoice_id) if s.get("payment_intent")}
        applied, unapplied = [], []
        for rc in self.db["receipts"].values():
            st = rc.get("stripe") or {}
            if rc.get("invoice_id") == invoice_id:
                applied.append(rc)
            elif rc.get("invoice_id") is None and (
                    st.get("names_invoice_id") == invoice_id or st.get("payment_intent") in pages
                    or rc.get("reference_token") == invoice_id
                    or (rc.get("held_compliance") or {}).get("attributed_invoice_id") == invoice_id):
                unapplied.append(rc)
        return applied, unapplied

    def _invoice_dispute(self, invoice_id: str, receipts: list[dict]) -> str:
        pis = {(rc.get("stripe") or {}).get("payment_intent") for rc in receipts}
        pis |= {s.get("payment_intent") for s in self._invoice_pages(invoice_id)}
        pis.discard(None)
        states = {dispute_state(d) for d in self.db["stripe_disputes"].values() if d.get("payment_intent") in pis}
        # disputes Andre opened by hand on the invoice (won | lost | withdrawn ...)
        for d in self.db["disputes"].values():
            if d["invoice_id"] == invoice_id:
                states.add(d["status"] if d["status"] in ("open", "lost") else "won")
        return next((s for s in ("open", "lost", "won") if s in states), "none")

    def _invoice_money(self, inv: dict, applied: list[dict], unapplied: list[dict]) -> dict:
        refunded = charged = failed = M.ZERO
        kept = {"applied": M.ZERO, "unapplied": M.ZERO}
        for name, group in (("applied", applied), ("unapplied", unapplied)):
            for rc in group:
                amount = M.D(rc["amount"])
                r = M.D((rc.get("stripe") or {}).get("refunded") or "0.00")
                c = self._charged_back_total(rc, inv if name == "applied" else None)
                f = max(M.ZERO, amount - r - c) if rc["status"] == "returned" else M.ZERO
                refunded, charged, failed = refunded + r, charged + c, failed + f
                kept[name] += max(M.ZERO, amount - r - c - f)
        if refunded + charged + failed <= 0:
            taken = "none"
        elif kept["applied"] + kept["unapplied"] <= 0:
            taken = "full"
        else:
            # paid again after a refund, or a duplicate given back: the whole price is still here
            taken = "none" if kept["applied"] >= M.D(inv["total"]) else "part"
        return {"money_seen": bool(applied or unapplied), "paid_in_full": bool(applied),
                "refunded": M.fmt(M.q(refunded)), "charged_back": M.fmt(M.q(charged)),
                "failed_after_success": M.fmt(M.q(failed)), "unapplied": M.fmt(M.q(kept["unapplied"])),
                "taken_back": taken}

    # --- the draft: one line, for a SOW this client accepted, at that SOW's price ----------------------------------

    @staticmethod
    def _desk_shape(body: dict) -> list[dict]:
        lines, ref = body["lines"], body["legal_ref"]
        ok = (body["entity"] == "zbm" and body["kind"] == "service" and len(lines) == 1
              and lines[0]["line_code"] == SOW_LINES.get(ref["doc_id"]) and lines[0]["quantity"] == 1
              and set(body["payment_methods"]) <= {"card", "ach"} and body["due_days"] == DUE_DAYS
              and not lines[0].get("description")
              and not any(body.get(k) for k in ("campaign_id", "recurring", "notes", "template_vars")))
        return [] if ok else [R.item("JOURNAL_INVALID", "the audit desk drafts one ZBM service invoice: one line of the "
                                     f"SOW's own kind, quantity 1, card or ACH, due in {DUE_DAYS} days, no free text")]

    def _desk_known_draft(self, request_id: str, body: dict) -> Optional[dict]:
        """The invoice this request already made, at any time after (the job may ask again hours after a crash). Under
        the lock. One live invoice per accepted SOW: another request for the same acceptance is refused."""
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
        if any(x.get("drafted_by") == AUDIT_DESK and x["status"] != "void"
               and x["legal_ref"]["acceptance_id"] == ref["acceptance_id"] for x in self.db["invoices"].values()):
            raise Conflict("this accepted SOW already has an invoice")
        return None

    def _desk_draft_check(self, request_id: str, body: dict) -> Optional[dict]:
        problems = self._desk_shape(body)
        if problems:
            raise InvalidReasons("invoice draft refused", problems)
        with self.lock:
            known = self._desk_known_draft(request_id, body)
            if known is not None:
                return known
            self.require_rules()
        ref, legal = body["legal_ref"], self.ports.legal
        ver = ref["version"] if isinstance(ref["version"], str) else f"{ref['version']}.0"
        args = (body["client_id"], ref["doc_id"], ver, ref["doc_sha256"], ref["acceptance_id"])
        g = Gather(self, f"desk-draft|{request_id}|{iso(self._now())}", ACTOR, body["client_id"])
        ans = g.call("legal_37", "sow_price", args, lambda: legal.sow_price(*args), SowPrice(False))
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
        return None

    # --- the payment page -----------------------------------------------------------------------------------------

    def _desk_checkout_key(self, request_id: str, invoice_id: str) -> tuple[tuple, str]:
        """Only for its own invoice; the same request id never means another invoice. No age limit: Finance keeps one
        live page per invoice, so asking again is always safe."""
        key, h = (AUDIT_DESK, request_id), sha({"route": f"stripe-checkout/{invoice_id}", "body": invoice_id})
        with self.lock:
            self._desk_invoice(invoice_id)
            ent = self.idem.get(key)
        if ent is not None and ent["h"] != h:
            raise Conflict("request_id already used with a different body")
        return key, h

    def _desk_payable(self, invoice_id: str) -> None:
        """A refunded or charged-back invoice reads ``issued`` again. The audit desk never asks the client to pay twice:
        once money was seen, or while a dispute is open, only Andre decides what happens next. Under the lock."""
        applied, unapplied = self._invoice_receipts(invoice_id)
        if self._invoice_dispute(invoice_id, applied + unapplied) == "open":
            raise Refused("no payment page for this invoice", [R.item("DISPUTE_OPEN", "a dispute is open on it")])
        if applied or unapplied:
            raise Conflict("money was already seen on this invoice; no new payment page")

    def _page_state(self, s: dict) -> Optional[str]:
        """``open`` | ``being_paid`` | ``ended``, or None when only Stripe can say."""
        pi = s.get("payment_intent")
        if s["status"] in ("expired", "payment_failed") or (pi and rid("rct", "stripe", pi) in self.db["receipts"]):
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
            g = Gather(self, f"audit-status|{invoice_id}|{iso(self._now())}", ACTOR, invoice_id)
            for sid in todo:
                a = g.call("stripe", "session", (sid,), lambda sid=sid: port.session(sid), StripeSession(False))
                if not (a.available and a.found and a.session_id == sid and a.status in ("complete", "expired")
                        and a.livemode == self.cfg.stripe_livemode and (a.status == "expired" or a.payment_intent)):
                    raise Unavailable("Stripe has not said how a payment page of this invoice ended; ask again")
                status = a.status
                if status == "complete":
                    p = g.call("stripe", "payment", (a.payment_intent,),
                               lambda pi=a.payment_intent: port.payment(pi), StripePayment(False))
                    if p.available and p.found and p.status in PAYMENT_DEAD and p.charge_status != "succeeded":
                        status = "payment_failed"
                with self.lock:
                    op = Op(self, f"audit-status|{sid}", ACTOR, invoice_id, g)
                    op.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": status,
                                                    "payment_intent": a.payment_intent})
                    self._commit(op)

    def audit_status(self, invoice_id: str) -> dict:
        with self.lock:
            self._desk_invoice(invoice_id)
        self._refresh_pages(invoice_id)
        with self.lock:                              # every field below is from this one moment
            inv = self._desk_invoice(invoice_id)
            applied, unapplied = self._invoice_receipts(invoice_id)
            pages = {self._page_state(s) for s in self._invoice_pages(invoice_id)}
            if None in pages:
                raise Unavailable("a payment page of this invoice ended while it was read; ask again")
            return {"invoice_id": inv["invoice_id"], "client_id": inv["client_id"], "entity": inv["entity"],
                    "kind": inv["kind"], "status": inv["status"], "total": inv["total"], "currency": inv["currency"],
                    "content_sha256": inv["content_sha256"], "legal_ref": dict(inv["legal_ref"]),
                    **self._invoice_money(inv, applied, unapplied),
                    "dispute": self._invoice_dispute(invoice_id, applied + unapplied),
                    # held, never why (AEGIS r6): the reason and the ground are Andre's
                    "held": bool(inv.get("held_compliance") or any(rc.get("held_compliance")
                                                                   for rc in applied + unapplied)),
                    "page": next((x for x in ("being_paid", "open", "ended") if x in pages), "none")}
