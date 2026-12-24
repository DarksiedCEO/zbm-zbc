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
from errors import NotFound, Unavailable
from ports import StripePayment, StripeSession
from service import Gather, Op, rid

AUDIT_DESK = "audit_desk"
ACTOR = "intel_02_receivables"
# Stripe's final dispute states; every other state, known or new, counts as open (fail closed)
DISPUTE_WON = ("won", "warning_closed", "prevented")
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
