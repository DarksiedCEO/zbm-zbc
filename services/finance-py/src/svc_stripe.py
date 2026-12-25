"""
Stripe incoming: ZBM client payments through ZBM's own Stripe account (founder M6/M9/M10/M11; ADR 0009 amendment
"Stripe incoming", Oct 5 2026).

What it does:
- ``POST /fin/v1/invoices/{id}/stripe-checkout`` makes a Stripe-hosted Checkout page for an ISSUED ZBM invoice.
  ACH (``us_bank_account``) is offered whenever the invoice allows ACH; a card only when the invoice allows card AND
  the card policy passes now (Revenue Recovery only, at most FIN_CARD_MAX_INVOICE, FIN_CARD_PREPAYMENTS=1; FIN-31).
  ZBC never gets a Stripe checkout: client deposits sitting in a Stripe balance is the custody question FIN-CQ-02,
  and ZBC has its own EIN and bank account (it would need its own Stripe account).
- ``POST /fin/v1/stripe/events`` takes a Stripe webhook, forwarded by the gateway (caller ``rail_gateway``) with the
  RAW body and the ``Stripe-Signature`` header. The signature is checked, then the event is used ONLY as a signal:
  the object it names is read back from Stripe and that answer is what gets booked. Events are deduplicated by id;
  order does not matter (every apply step is idempotent and keyed by the Stripe object).

Flows (ZBM only):

  F13   payment succeeded     Dr 1060 Stripe balance               Cr 1100 A/R[client]   (or Cr 2070 unapplied + break)
  F13f  Stripe's fee          Dr 5020 Processing fees              Cr 1060
  F13x  failed after success  Dr 1100 A/R[client] (or 2070)        Cr 1060   (+ the fee change, if any)
  F7    dispute withdrawn     Dr 1300 Disputed funds               Cr 1060   (+ Dr 5030 / Cr 1060 for the fee)
  F7a   dispute reinstated    Dr 1060                              Cr 1300   (+ any fee given back)
  F7l   dispute lost          Dr 1100 A/R[client] (2070 / 5030)    Cr 1300   the client owes the invoice again
  F7r   refunded at Stripe    Dr 1100 A/R[client] (2070 / 5030)    Cr 1060   (sweep X-6: a Dashboard refund; break for Andre)
  F13p  payout paid           Dr 1010 Cash - Operating             Cr 1060
  F13q  payout failed         Dr 1060                              Cr 1010

The money date for the media hold (founder M3/M11) is the day Finance first sees the payment succeeded, never
earlier than Stripe's: a late webhook only makes the hold longer.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

import money as M
import reasons as R
import stripe_facts as F
from clock import iso
from money_now import line_sum
from errors import Conflict, Invalid, NotFound, Unavailable
from intelligences import i01_journal as J
from intelligences import i02_receivables as I2
from ledger import derived_id
from ports import StripeCheckout, StripeDispute, StripePayment, StripePayout, StripeRefunds, StripeSession
from service import Gather, InvalidReasons, Op, PostingRefused, Refused, rid

ACTOR = I2.ACTOR
STRIPE_DEP = "DEPENDENCY_UNAVAILABLE:stripe"
CHECKOUT_TTL = timedelta(hours=23)                # Stripe allows 30 min .. 24 h; an hour of margin for clock skew
MIN_CHARGE = Decimal("0.50")                      # Stripe's USD minimum
MAX_CHARGE = Decimal("999999.99")                 # eight digits of cents
MAX_PAYLOAD = 256 * 1024
STRIPE_WAIT_S = 30                                # longest a Stripe request waits for its turn before a 503 (AEGIS N3)
MAX_CLOSE_SWEEP_ORDER = (1 << 63) - 1             # bounded durable scheduling ordinal, never a success marker
MAX_JOB_CLOSES = 25                               # pages one job run closes (bounds how long it holds the turn)
JUDGED_AT_ONCE = 20                                # open pages the job judges under one hold of the service lock (P31)
# AEGIS r2 N-4: bounds for the activation sweep. A refused checkout closes at most this many of the client's pages in
# one request (the rest: the next request or the hourly job); a job run reads Compliance for at most this many clients
# (rotating, so every client with an open page is reached), outside the Stripe turn.
MAX_REQUEST_CLOSES = 25
MAX_JOB_ACTIVATION_CHECKS = 25
_SID = re.compile(r"[a-z]{2,8}_[A-Za-z0-9_]{1,120}")
# AEGIS r5-r7: how a sanctions hold leaves (31 CFR 501.603 / 501.604 / 501.806; OFAC FAQ 1196)
OFAC_BASES = ("ofac_authorization", "ofac_rejected_return")
BLOCKED_EXIT_KINDS = ("license", "unblocking_report", "compliance_release", "delisting")
def merge_ground(*grounds) -> Optional[str]:
    """AEGIS r8: the sanctions ground of a hold is sticky and "match" wins; a bare True (sanctions, ground unknown) is
    "match", the strictest."""
    gs = {("match" if g is True else g) for g in grounds if g}
    return "match" if "match" in gs or (gs and not gs <= {"place"}) else ("place" if gs else None)


def hold_ground(hold: dict) -> Optional[str]:
    """The stored ground of a hold; a sanctions hold recorded without one (before AEGIS r8) counts as "match"."""
    g = (hold or {}).get("sanctions_ground")
    if g in ("match", "place"):
        return g
    return "match" if (hold or {}).get("sanctions") else None


def act_ground(act) -> Optional[str]:
    return merge_ground(act.ground if act.ground in ("match", "place") else True) if act.sanctions else None


METHOD_LABEL = {"card": "card (Stripe)", "us_bank_account": "ACH bank debit (Stripe)"}
DONE_DISPUTE = F.DONE_DISPUTE


def parse_event(payload: str) -> dict:
    """The few fields Finance reads from a VERIFIED event: its id, type, mode and the id of the object it names.
    Nothing else of the body is kept or logged (it can carry names, emails and bank details)."""
    try:
        ev = json.loads(payload)
    except ValueError:
        raise Invalid("Stripe event body is not JSON") from None
    if not isinstance(ev, dict):
        raise Invalid("Stripe event body is not an object")
    obj = (ev.get("data") or {}).get("object") if isinstance(ev.get("data"), dict) else None
    eid, typ, live = ev.get("id"), ev.get("type"), ev.get("livemode")
    if not (isinstance(eid, str) and _SID.fullmatch(eid) and eid.startswith("evt_") and isinstance(typ, str)
            and re.fullmatch(r"[a-z_.]{3,80}", typ) and isinstance(live, bool) and isinstance(obj, dict)
            and isinstance(obj.get("id"), str) and _SID.fullmatch(obj["id"])):
        raise Invalid("Stripe event is missing its id, type, livemode or object id")
    pi = obj.get("payment_intent")
    pi = pi.get("id") if isinstance(pi, dict) else pi
    charge = obj["id"] if typ.startswith("charge.") and obj["id"].startswith("ch_") else obj.get("charge")
    charge = charge.get("id") if isinstance(charge, dict) else charge
    return {"event_id": eid, "type": typ, "livemode": live, "object_id": obj["id"],
            "charge": charge if isinstance(charge, str) and _SID.fullmatch(charge) else None,
            "payment_intent": pi if isinstance(pi, str) and _SID.fullmatch(pi) else None,
            "claim": F.claim_of(typ, obj)}


def _page_pi(a: StripeSession) -> dict:
    """The payment a closed page was paid with, when Stripe named one (kept, never cleared)."""
    return {"payment_intent": a.payment_intent} if a.payment_intent else {}


def event_kind(typ: str) -> Optional[str]:
    if typ.startswith("checkout.session."):
        return "session"
    if typ.startswith("payment_intent."):
        return "payment"
    if typ.startswith("charge.dispute."):
        return "dispute"
    if typ.startswith("charge."):
        return "charge"
    if typ.startswith("refund."):
        return "charge"             # RTM-02: refund.created / .updated / .failed: read the charge back by its payment
    if typ.startswith("payout."):
        return "payout"
    return None


class StripeMixin:

    # ================================================================== checkout

    def _stripe_methods(self, inv: dict) -> tuple[tuple, list[dict]]:
        """The Stripe payment method types this invoice may be paid with now, or the reasons it cannot."""
        if inv["entity"] != "zbm":
            return (), [R.item("ENTITY_MIX", "ZBC client deposits never go through Stripe until counsel answers the "
                                             "custody question FIN-CQ-02 (ZBC also needs its own Stripe account)",
                               obligation_id="FIN-CQ-02")]
        total = M.D(inv["total"])
        if total < MIN_CHARGE or total > MAX_CHARGE:
            return (), [R.item("STRIPE_NOT_ALLOWED", f"Stripe takes 0.50 to 999999.99 per payment; this invoice is "
                                                     f"{inv['total']}")]
        methods = []
        if "ach" in inv["payment_methods"]:
            methods.append("us_bank_account")
        if "card" in inv["payment_methods"] and not I2.card_problems(
                [l["line_code"] for l in inv["lines"]], total, self.cfg.card_prepayments, self.cfg.card_max_invoice):
            methods.append("card")
        if not methods:
            return (), [R.item("STRIPE_NOT_ALLOWED", "this invoice allows neither ACH nor (under FIN-31) a card; pay it "
                                                     "by wire to the operating account")]
        return tuple(methods), []

    def _stripe_lock(self):
        """Every Stripe read-back and the booking that follows it run one at a time (AEGIS H1): an answer read from
        Stripe is applied before any other Stripe answer is read, so a stale answer can never overwrite a newer one.
        Webhook volume is small; the main service lock is NOT held while Stripe is being called."""
        lk = self.__dict__.get("_stripe_serial")
        if lk is None:
            lk = self.__dict__.setdefault("_stripe_serial", threading.Lock())
        return lk

    @contextmanager
    def _stripe_turn(self, what: str):
        """Take the Stripe turn, waiting at most STRIPE_WAIT_S (AEGIS N3): when Stripe is slow, requests answer 503
        (Stripe redelivers webhooks; a caller retries) instead of piling up on the shared worker pool."""
        lk = self._stripe_lock()
        if not lk.acquire(timeout=STRIPE_WAIT_S):
            raise Unavailable(f"Stripe work is busy ({what}); nothing was done, try again")
        try:
            yield
        finally:
            lk.release()

    def _booked(self, payment_intent: Optional[str]) -> bool:
        return bool(payment_intent) and rid("rct", "stripe", payment_intent) in self.db["receipts"]

    def _expire_page(self, g: Gather, session_id: str) -> StripeSession:
        port = self.ports.stripe_in
        return g.call("stripe", "expire_session", (session_id,), lambda: port.expire_session(session_id),
                      StripeSession(False))

    def _close_pages(self, g: Gather, op_id: str, subject: str, session_ids: list) -> dict:
        """Close these pages at Stripe and write down what Stripe says each one IS now: {id: ``expired`` | ``complete``, or None
        when Stripe did not say}. In the Stripe turn. The one way a page is closed because it may not be paid any more."""
        said = {sid: self._expire_page(g, sid) for sid in session_ids}
        out = {sid: a.status if a.available and a.found and a.status in ("expired", "complete") else None
               for sid, a in said.items()}
        with self.lock:
            op = Op(self, op_id, ACTOR, subject, g)
            for sid, status in out.items():
                if status:
                    op.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": status, **_page_pi(said[sid]),
                                                    "expired_at": iso(self._now())})
            self._commit(op)
        return out

    def close_pages(self, request_id: str, invoice_id: str) -> dict:
        """The order is over: nobody may pay on this invoice's pages any more (P47). Closes only: no void, no refund, no new
        page. The answer is what Stripe says now, also for an id asked before. No ALLOW and no SOW in force is needed: it is
        asked because one of them is gone."""
        self._desk_checkout_key(request_id, invoice_id, "stripe-checkout-close")
        with self._stripe_turn("checkout: close an invoice's pages"):
            try:
                self._settle_page_try("audit_desk", request_id, invoice_id)       # a page whose making was never answered
            except Refused as exc:
                raise Unavailable("Stripe has not said whether a page was made; ask again") from exc
            with self.lock:
                self._desk_invoice(invoice_id)
                todo = [s["session_id"] for s in self._invoice_pages(invoice_id) if s["status"] in ("open", "invoice_paid")]
            g = Gather(self, f"desk-close|{request_id}|{iso(self._now())}", ACTOR, invoice_id)
            if None in self._close_pages(g, f"desk-close|{request_id}", invoice_id, todo).values():
                raise Unavailable("Stripe did not say that every page is closed; ask again", ledger_event_ids=g.events)
            with self.lock:
                done = [dict(s) for s in self._invoice_pages(invoice_id) if s["status"] == "complete"]
            for s in done:                            # he is done with it: did his payment arrive?
                pi = s.get("payment_intent")
                if not pi or not self._booked(pi) and self._ask_payment(g, self.ports.stripe_in, pi) != "ok":
                    raise Unavailable("Stripe has not said how a page he completed ended; ask again",
                                      ledger_event_ids=g.events)
            with self.lock:
                left = {self._page_state(s) for s in self._invoice_pages(invoice_id)}
                paid = any(self._booked(s.get("payment_intent")) for s in self._invoice_pages(invoice_id))
        if left & {None, "open"}:
            raise Unavailable("a page of this invoice is still open; ask again", ledger_event_ids=g.events)
        return {"request_id": request_id, "invoice_id": invoice_id,
                "pages": "being_paid" if "being_paid" in left else "paid" if paid else "closed"}

    def _close_client_pages(self, g: Gather, op_id: str, client_id: str) -> tuple[list[str], int]:
        """AEGIS F-5: Compliance answered REFUSE for this client, so no page of theirs may stay payable: every open
        page of every invoice of the client is expired at Stripe and recorded expired here. A page Stripe does not
        confirm closed is left as it is (and reported); a page already paid on stays for the webhook to book."""
        with self.lock:
            invs = {i for i, inv in self.db["invoices"].items() if inv.get("client_id") == client_id}
            open_ = sorted((dict(s) for s in self.db["stripe_sessions"].values()
                            if s["invoice_id"] in invs and s["status"] == "open"), key=lambda x: x["session_id"])
        closed, not_closed = [], []
        not_attempted = len(open_[MAX_REQUEST_CLOSES:])    # over the cap: left for the job (AEGIS r2 N-4, r3 N-13)
        for s in open_[:MAX_REQUEST_CLOSES]:
            a = self._expire_page(g, s["session_id"])
            (closed if a.available and a.found and a.status == "expired" else not_closed).append(s["session_id"])
        if closed:
            with self.lock:
                op = Op(self, op_id, ACTOR, client_id, g)
                for sid in closed:
                    op.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": "expired",
                                                    "expired_at": iso(self._now())})
                self._commit(op)
        return not_closed, not_attempted

    def _checkout_gate(self, principal: str, request_id: str, invoice_id: str) -> None:
        """ADR 0024 + AEGIS F-5: a client is paid from only while Compliance's activation is a current ALLOW. Checked
        on EVERY request, before the idempotent replay and before an open page is handed back. On a REFUSE the
        client's open pages are closed; on an outage (unknown) nothing is closed, but no page is handed back.
        Compliance is read outside the Stripe turn; the turn is taken only to close pages (AEGIS r2 N-4)."""
        with self.lock:
            inv0 = self.db["invoices"].get(invoice_id)
        if inv0 is None:
            return
        if inv0.get("held_compliance"):
            # AEGIS r6 N3: no new page on an invoice that carries a Compliance hold (release it first)
            raise Refused("no Stripe checkout for this invoice", [R.item(
                "COMPLIANCE_NOT_ACTIVATED", "a payment on this invoice is held by Compliance; no new payment is taken "
                                            "until that hold is released")])
        ga = Gather(self, f"chk-act|{principal}|{request_id}|{iso(self._now())}", ACTOR, invoice_id)
        act = self._activation(ga, inv0["client_id"])
        act_reasons = self._activation_reasons(act, full=principal == "andre")
        if not act_reasons:
            return
        if act.available:
            with self._stripe_turn("checkout: close a refused client's pages"):
                not_closed, skipped = self._close_client_pages(
                    ga, f"chk-close|{principal}|{request_id}|{iso(self._now())}", inv0["client_id"])
            if not_closed:
                act_reasons = [*act_reasons, R.item(STRIPE_DEP, f"Stripe did not confirm {len(not_closed)} open "
                                                                "page(s) of this client closed; retry")]
            if skipped:
                act_reasons = [*act_reasons, R.item(STRIPE_DEP, f"{skipped} open page(s) of this client not attempted "
                                                                f"(cap of {MAX_REQUEST_CLOSES} per request); the next "
                                                                "request or the hourly job closes them")]
        raise Refused("no Stripe checkout for this invoice", act_reasons, ledger_event_ids=ga.events)

    def stripe_checkout(self, principal: str, request_id: str, invoice_id: str) -> dict:
        if principal == "audit_desk":
            key, h = self._desk_checkout_key(request_id, invoice_id)
            ent = None                               # never an old answer: the page open now, or a new one
        else:
            key, h, ent = self._idem(principal, request_id, f"stripe-checkout/{invoice_id}", invoice_id)
        return self._checkout_page(principal, request_id, invoice_id, key, h, ent)

    def _checkout_page(self, principal: str, request_id: str, invoice_id: str, key: tuple, h: str,
                       ent: Optional[dict]) -> dict:
        self._checkout_gate(principal, request_id, invoice_id)
        if principal == "audit_desk":
            self._desk_sow_still_stands(request_id, invoice_id)
        resp = ent["response"] if ent else self._stripe_checkout_make(principal, request_id, invoice_id, key, h)
        if not ent:
            self._checkout_recheck(principal, request_id, invoice_id, resp)
            if principal == "audit_desk":            # Legal once more too, after the page is made (P38)
                self._desk_sow_still_stands(request_id, invoice_id)
        self._checkout_last_look(principal, request_id, invoice_id, resp)
        return resp

    def replace_page(self, request_id: str, invoice_id: str) -> dict:
        """The page's link went to a wrong address: the pages open when this was first asked are closed at Stripe, before
        anything else is asked; only then a new one, under every rule of ``stripe-checkout``. Asked again with the same
        id it closes no page made since, and gives the page open now."""
        key, h = self._desk_checkout_key(request_id, invoice_id, "stripe-checkout-replace")
        with self._stripe_turn("checkout: replace a page"):
            self._settle_page_try("audit_desk", request_id, invoice_id)       # a page whose making was never answered
            with self.lock:
                inv = self._desk_invoice(invoice_id)
                # one small record per request, never a list growing in the invoice (P29); older records have it there
                rec, was = self.db["job_runs"].get(f"replace|{request_id}"), inv.get("page_replaced") or {}
                old = rec["pages"] if rec else was.get(request_id)
                if old is None:
                    op = Op(self, f"desk-replace|{request_id}", ACTOR, invoice_id)
                    old = sorted(s["session_id"] for s in self._invoice_pages(invoice_id) if self._page_state(s) == "open")
                    op.put("job_runs", f"replace|{request_id}", {"kind": "page_replace", "invoice_id": invoice_id, "pages": old,
                                                                 "at": iso(self._now())})
                    self._commit(op)
                todo = [i for i in old if self._page_state(self.db["stripe_sessions"][i]) == "open"]
            g = Gather(self, f"desk-replace|{request_id}|{iso(self._now())}", ACTOR, invoice_id)
            for sid in todo:                          # (one he paid on is settled, and refused, by the page rules below)
                if not self._close_pages(g, f"desk-replace|{request_id}|{sid}", invoice_id, [sid])[sid]:
                    raise Unavailable("Stripe did not say that the old page is closed; no new page, ask again",
                                      ledger_event_ids=g.events)
        return {**self._checkout_page("audit_desk", request_id, invoice_id, key, h, None), "replaced": old}

    def _checkout_last_look(self, principal: str, request_id: str, invoice_id: str, resp: dict) -> None:
        """M18: the money rule once more after the last outside call, right before the page is handed out: money by wire, a
        dispute, another caller. A page that may no longer exist is closed at Stripe first; the hourly job retries."""
        sid = (resp.get("checkout") or {}).get("session_id")
        with self.lock:
            why = self._page_refusal(invoice_id)
            rec = self.db["stripe_sessions"].get(sid) or {}
            if why is None and rec.get("status") == "open":
                return
        if rec.get("status") == "open":
            g = Gather(self, f"chk-last|{principal}|{request_id}|{iso(self._now())}", ACTOR, invoice_id)
            with self._stripe_turn("checkout: close a page that may not be paid"):
                self._close_pages(g, f"chk-last|{sid}", invoice_id, [sid])
        raise self._no_page(why or "this payment page is over; ask for a new one")

    def _no_page(self, why: str) -> Exception:
        return Refused(why, [R.item("DISPUTE_OPEN", why)]) if why == self.DISPUTED else Conflict(why)

    def _checkout_recheck(self, principal: str, request_id: str, invoice_id: str, resp: dict) -> None:
        """AEGIS r3 N-9: Compliance is read again AFTER the page is made or handed back (the gate's read and the
        page's creation are two Stripe turns apart, up to tens of seconds). Anything but a current ALLOW, an outage
        included, expires that page at once and refuses; the page is recorded expired only when Stripe confirms."""
        page = (resp or {}).get("checkout") or {}
        sid = page.get("session_id")
        if not sid or page.get("status") != "open":
            return
        with self.lock:
            inv = self.db["invoices"].get(invoice_id)
        if inv is None:
            return
        g = Gather(self, f"chk-recheck|{principal}|{request_id}|{iso(self._now())}", ACTOR, invoice_id)
        reasons = self._activation_reasons(self._activation(g, inv["client_id"]), full=principal == "andre")
        if not reasons:
            return
        with self._stripe_turn("checkout: close the page just made"):
            a = self._expire_page(g, sid)
            if a.available and a.found and a.status == "expired":
                with self.lock:
                    op = Op(self, f"chk-recheck|{principal}|{request_id}", ACTOR, invoice_id, g)
                    op.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": "expired",
                                                    "expired_at": iso(self._now())})
                    self._commit(op)
            else:
                reasons = [*reasons, R.item(STRIPE_DEP, "Stripe did not confirm the page just made is closed; the "
                                                        "hourly job retries")]
        raise Refused("no Stripe checkout for this invoice", reasons, ledger_event_ids=g.events)

    def _stripe_checkout_make(self, principal: str, request_id: str, invoice_id: str, key: tuple, h: str) -> dict:
        self.require_rules()
        with self._stripe_turn("checkout"):
            self._settle_page_try(principal, request_id, invoice_id)
            now = self._now()
            with self.lock:
                inv = self.db["invoices"].get(invoice_id)
                if inv is None:
                    raise NotFound("no such invoice")
                why = self._page_refusal(invoice_id)
                if why:
                    raise self._no_page(why)
                if principal == "audit_desk":
                    self._desk_payable(invoice_id)
                methods, reasons = self._stripe_methods(inv)
                if reasons:
                    raise Refused("no Stripe checkout for this invoice", reasons)
                if not self.cfg.stripe_incoming:
                    raise Refused("Stripe is not wired", [R.item(STRIPE_DEP, "FIN_STRIPE_INCOMING is not set: no "
                                                                             "Stripe account is connected")])
                mine = [dict(s) for s in self._invoice_pages(invoice_id)]
                live = next((s for s in mine if s["status"] == "open" and s["methods"] == list(methods)
                             and s["total"] == inv["total"] and s["expires_at"] > iso(now + timedelta(minutes=30))), None)
                # a completed page whose payment is not booked yet (a bank debit on its way) counts too: a second page
                # beside it could take the money twice
                stale = [s for s in mine if s["status"] == "open"
                         or (s["status"] == "complete" and not self._booked(s.get("payment_intent")))]
                attempt = len(mine)
                total = inv["total"]
            g = Gather(self, f"chk|{principal}|{request_id}", ACTOR, invoice_id)
            port = self.ports.stripe_in
            if live is not None:                     # one live page per invoice: hand back the open one
                a = g.call("stripe", "session", (live["session_id"],), lambda: port.session(live["session_id"]),
                           StripeSession(False))
                if not (a.available and a.found and a.status in ("complete", "expired")):
                    return {"checkout": live, "reused": True, "ledger_event_ids": [], "request_id": request_id}
                # M14: the client is already done with it and the event never came: settled below like any stale page
            # AEGIS M2: a page whose methods or amount are no longer right is closed at Stripe BEFORE a new one is
            # made, so a client can never pay on an outdated page (a card the rule no longer allows, a second payment)
            closed: list = []
            dead: list = []

            def keep_closed() -> None:
                # AEGIS N4: pages already closed at Stripe are recorded even when this request then refuses
                if closed or dead:
                    with self.lock:
                        op0 = Op(self, f"chk|{principal}|{request_id}|closed", ACTOR, invoice_id, g)
                        for sid in closed:
                            op0.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": "expired",
                                                             "expired_at": iso(self._now())})
                        for sid in dead:
                            op0.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid],
                                                             "status": "payment_failed"})
                        self._commit(op0)
                    closed.clear()
                    dead.clear()

            for s in stale:
                a = self._expire_page(g, s["session_id"])
                if not (a.available and a.found and a.status in ("expired", "complete")):
                    keep_closed()
                    raise Refused("an earlier Stripe page for this invoice could not be closed; no new page is made",
                                  [R.item(STRIPE_DEP, "Stripe did not confirm the earlier page is closed")],
                                  ledger_event_ids=g.events)
                if a.status == "complete" and s["status"] == "complete" and self._booked(a.payment_intent):
                    continue                         # its payment is in the books (and was given back since)
                if a.status == "complete":
                    # AEGIS N6: a page that was paid on, but whose payment then failed, no longer blocks a new page
                    p = g.call("stripe", "payment", (a.payment_intent,), lambda pi=a.payment_intent:
                               port.payment(pi), StripePayment(False)) if a.payment_intent else StripePayment(False)
                    if p.available and p.found and p.status in ("requires_payment_method", "canceled"):
                        dead.append(s["session_id"])
                        continue
                    keep_closed()
                    if not p.available:
                        raise Refused("Stripe could not say whether the earlier page was paid", [R.item(
                            STRIPE_DEP, "the earlier page is complete and its payment could not be read")],
                            ledger_event_ids=g.events)
                    with self.lock:
                        op0 = Op(self, f"chk|{principal}|{request_id}|used", ACTOR, invoice_id, g)
                        op0.put("stripe_sessions", s["session_id"], {**self.db["stripe_sessions"][s["session_id"]],
                                                                     "status": "complete", **_page_pi(a)})
                        self._commit(op0)
                    if p.found and p.status == "succeeded":
                        # M14: its event never came or was not usable: the payment is booked now
                        self._ask_payment(Gather(self, f"chk-paid|{principal}|{request_id}|{iso(self._now())}", ACTOR,
                                                 invoice_id), port, a.payment_intent)
                    raise Conflict("the client already paid on an earlier Stripe page; Finance books it when Stripe "
                                   "confirms the payment")
                closed.append(s["session_id"])
            # AEGIS M1: every parameter sent is fixed by the key. M16: the whole request is written down before it is
            # sent; after a lost answer exactly this one is sent again, at any hour, and gives the same page
            expires = int((now + CHECKOUT_TTL).timestamp()) // 3600 * 3600
            label = f"Z Best Media invoice {invoice_id}"
            idem_key = rid("chk", invoice_id, attempt, total, list(methods), expires, self.cfg.stripe_success_url,
                           self.cfg.stripe_cancel_url, label)
            with self.lock:
                op = Op(self, f"chk|{principal}|{request_id}|try", ACTOR, invoice_id, g)
                op.put("invoices", invoice_id, {**self.db["invoices"][invoice_id], "page_try": {
                    "key": idem_key, "expires": expires, "methods": list(methods), "total": total, "label": label}})
                self._commit(op)
            ans = g.call("stripe", "create_checkout", (invoice_id, total, list(methods), idem_key),
                         lambda: port.create_checkout(invoice_id, total, methods, idem_key, expires, label),
                         StripeCheckout("unavailable"))
            with self.lock:
                op = Op(self, f"chk|{principal}|{request_id}", ACTOR, invoice_id, g)
                for sid in closed:
                    op.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": "expired",
                                                    "expired_at": iso(self._now())})
                for sid in dead:
                    op.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": "payment_failed"})
                if ans.outcome in ("created", "rejected"):
                    op.put("invoices", invoice_id, {k: v for k, v in self.db["invoices"][invoice_id].items()
                                                    if k != "page_try"})
                if ans.outcome != "created":
                    self._commit(op)
                    raise Refused("Stripe did not make the checkout page", [R.item(
                        STRIPE_DEP, f"Stripe answered {ans.outcome}: {ans.reason}"[:200])],
                        ledger_event_ids=g.events)
                existing = self.db["stripe_sessions"].get(ans.session_id)
                if existing is not None:             # Stripe replayed the same idempotency key
                    self._commit(op)
                    return {"checkout": dict(existing), "reused": True, "ledger_event_ids": g.events,
                            "request_id": request_id}
                rec = {"session_id": ans.session_id, "invoice_id": invoice_id, "url": ans.url,
                       "expires_at": ans.expires_at, "methods": list(methods), "total": total, "status": "open",
                       "created_by": principal, "created_at": iso(now)}
                op.put("stripe_sessions", ans.session_id, rec)
                op.record(derived_id("chk", ans.session_id), "stripe_checkout_created", ACTOR, invoice_id,
                          {"invoice_id": invoice_id, "session_id": ans.session_id, "total": total,
                           "methods": list(methods), "closed": closed}, f"Stripe checkout made for an invoice ({total})")
                resp = self._idem_add(op, key, h, {"checkout": rec, "reused": False, "closed": closed,
                                                   "ledger_event_ids": op.events, "request_id": request_id})
                self._commit(op)
                return resp

    def _settle_page_try(self, principal: str, request_id: str, invoice_id: str) -> None:
        """An earlier request for a page whose answer was lost: send the same request again and record the page it made. Until
        that is known (or the page is past its end) no other page is made. In the Stripe turn."""
        with self.lock:
            t = (self.db["invoices"].get(invoice_id) or {}).get("page_try")
            if not t:
                return
            over = t["expires"] <= int(self._now().timestamp())
        ans, port = None, self.ports.stripe_in
        g = Gather(self, f"chk-again|{principal}|{request_id}|{iso(self._now())}", ACTOR, invoice_id)
        if not over:
            ans = g.call("stripe", "create_checkout", (invoice_id, t["total"], t["methods"], t["key"]),
                         lambda: port.create_checkout(invoice_id, t["total"], tuple(t["methods"]), t["key"], t["expires"],
                                                      t["label"]), StripeCheckout("unavailable"))
            if ans.outcome != "created":
                raise Refused("Stripe has not said whether an earlier page for this invoice was made", [R.item(
                    STRIPE_DEP, f"Stripe answered {ans.outcome}: {ans.reason}"[:200])], ledger_event_ids=g.events)
        with self.lock:
            op = Op(self, f"chk-again|{principal}|{request_id}", ACTOR, invoice_id, g)
            op.put("invoices", invoice_id, {k: v for k, v in self.db["invoices"][invoice_id].items() if k != "page_try"})
            if ans is not None and ans.session_id not in self.db["stripe_sessions"]:
                op.put("stripe_sessions", ans.session_id, {
                    "session_id": ans.session_id, "invoice_id": invoice_id, "url": ans.url, "expires_at": ans.expires_at,
                    "methods": t["methods"], "total": t["total"], "status": "open", "created_by": principal,
                    "created_at": iso(self._now())})
                op.record(derived_id("chk", ans.session_id), "stripe_checkout_created", ACTOR, invoice_id,
                          {"invoice_id": invoice_id, "session_id": ans.session_id, "total": t["total"],
                           "methods": t["methods"], "closed": []},
                          f"Stripe checkout made for an invoice ({t['total']}), answer lost once")
            self._commit(op)

    def job_stripe_sessions(self, prefix: str) -> dict:
        """Scheduler, hourly (it may run any number of times a day, AEGIS N2): close every open Stripe page that should
        no longer take money -- its invoice is no longer issued, its amount changed, or it offers a method the invoice
        may no longer be paid with (a card after FIN_CARD_PREPAYMENTS was turned off). At most MAX_JOB_CLOSES pages a
        run; a page that cannot be closed stays eligible for a later fair sweep. A card payment that still lands on such a
        page is re-checked when it arrives (unapplied + a break, never applied).

        AEGIS F-5: also every open page of a client whose Compliance activation is now REFUSE (an OFAC hit, a service
        area change, a lapsed screening...). Compliance is asked once per client with an open page; an outage
        (unknown) closes nothing and is counted ``activation_unknown`` (the checkout itself refuses meanwhile).

        AEGIS r10: the hold part runs whether or not Stripe incoming is on (bank-path holds, R10-6); clients with a
        funded campaign are asked too and Andre is pushed when one is no longer allowed (R10-1); every refused hold,
        a sanctions match included, is re-read, and each one re-read with an answer writes the same records whether
        its ground changed or not, so nothing a non-Andre reader sees tells an upgrade apart (R10-2):
        ``holds_changed`` counts the holds whose record the run re-wrote (converted, or a refused hold re-read)."""
        # AEGIS r2 N-4: Compliance is read OUTSIDE the Stripe turn, for at most MAX_JOB_ACTIVATION_CHECKS clients per
        # run, rotating through the clients with an open page (a cursor after the last one checked)
        with self.lock:
            open_by_client: dict[str, list[dict]] = {}
            for s in self.db["stripe_sessions"].values():
                if s["status"] == "open":
                    cid = (self.db["invoices"].get(s["invoice_id"]) or {}).get("client_id")
                    if cid:
                        open_by_client.setdefault(cid, []).append(dict(s))
            # AEGIS r4 R4-1: clients with a payment held because Compliance was unreachable are re-asked too
            unverified: dict[str, list[str]] = {}
            refused_holds: dict[str, list[str]] = {}       # AEGIS r6 N2: re-read for a sanctions upgrade
            for i, inv in self.db["invoices"].items():
                hk = (inv.get("held_compliance") or {}).get("kind")
                if hk == "unverified":
                    unverified.setdefault(inv["client_id"], []).append(i)
                elif hk == "refused":                  # AEGIS r10 R10-2: a match hold too (the same summary)
                    refused_holds.setdefault(inv["client_id"], []).append(i)
            # AEGIS r12 R12-2: every client whose money ZBC holds (balances and holds, not campaign status)
            funded = self._money_clients()
            # AEGIS r11 R11-4: clients with an open founder alert (closed once allowed again or no longer funded)
            alerted = {b["subject"].split(":", 1)[1] for b in self.db["breaks"].values()
                       if b.get("kind") == "founder_alert" and b["status"] == "open"}
            # AEGIS r11 R11-2: held unapplied money is re-read like a held invoice
            rcpt_holds: dict[str, list[str]] = {}
            for r_id, rc in self.db["receipts"].items():
                hc = rc.get("held_compliance") or {}
                if hc.get("client_id"):
                    rcpt_holds.setdefault(hc["client_id"], []).append(r_id)
        clients = sorted(set(open_by_client) | set(unverified) | set(refused_holds) | funded | alerted | set(rcpt_holds))
        cursor = getattr(self, "_activation_sweep_cursor", "")
        clients = ([c for c in clients if c > cursor] + [c for c in clients if c <= cursor])[:MAX_JOB_ACTIVATION_CHECKS]
        ga = Gather(self, f"{prefix}|activation", ACTOR, "stripe-sessions")
        refused_ids: set[str] = set()
        refused_clients = unknown = 0
        settle: list[tuple[str, str, str, str, bool]] = []    # (invoice, client, "release" | "convert", why, sanctions)
        acts: dict = {}
        for cid in clients:
            act = acts[cid] = self._activation(ga, cid)
            if not act.available:
                unknown += 1
            elif not act.allowed:
                refused_clients += 1
                refused_ids.update(s["session_id"] for s in open_by_client.get(cid, []))
                why = self._activation_reasons(act, full=True)[0]["message"]
                settle += [(i, cid, "convert", why, act_ground(act)) for i in unverified.get(cid, [])]
                # R10-2: every refused hold is re-read; "upgrade" re-writes it (with the new ground when there is one)
                settle += [(i, cid, "upgrade", why, act_ground(act)) for i in refused_holds.get(cid, [])]
            else:
                settle += [(i, cid, "release", "", False) for i in unverified.get(cid, [])]
        released = converted = upgraded = 0
        for iid, cid, what, why, sanctions in settle:
            g_h = Gather(self, f"{prefix}|hold|{iid}", ACTOR, iid)
            ruling = None
            if what == "release":
                # AEGIS r5 R5-3: Compliance is read again for THIS hold immediately before it is released
                act = self._activation(g_h, cid)
                if not act.available:
                    continue
                if not act.allowed:
                    what, why, sanctions = "convert", self._activation_reasons(act, full=True)[0]["message"], \
                        act_ground(act)
                ruling = act.ruling_id
            with self.lock:
                hold = (self.db["invoices"].get(iid) or {}).get("held_compliance") or {}
                if what == "upgrade":
                    if hold.get("kind") != "refused":
                        continue
                    op_h = Op(self, f"{prefix}|hold|{iid}", ACTOR, iid, g_h)
                    if merge_ground(hold_ground(hold), sanctions) == hold_ground(hold):
                        self._recheck_hold(op_h, iid, ACTOR)        # R10-2: the same records as an upgrade writes
                    else:
                        self._upgrade_to_sanctions(op_h, iid, why, ACTOR, sanctions)
                    upgraded += 1
                    self._commit(op_h)
                    continue
                if hold.get("kind") != "unverified":
                    continue        # released or changed meanwhile (Andre, another run): nothing to do (R5-4)
                if what == "release" and hold.get("sanctions"):
                    continue        # AEGIS r6 N3: a sanctions marker is released only with an OFAC document
                op_h = Op(self, f"{prefix}|hold|{iid}", ACTOR, iid, g_h)
                if what == "release":
                    self._release_compliance_hold(op_h, iid, "compliance_allow", {"ruling_id": ruling}, ACTOR)
                    released += 1
                else:
                    self._release_compliance_hold(op_h, iid, "converted_to_refused", {}, ACTOR)
                    self._open_compliance_hold(op_h, iid, "refused", why, hold["receipt_id"], hold["amount"],
                                               hold["payment_entry_id"], hold["method_label"], hold["value_date"],
                                               sanctions=merge_ground(sanctions, hold_ground(hold)))
                    converted += 1
                self._commit(op_h)
        r_released, r_changed = self._job_receipt_holds(prefix, rcpt_holds, acts)
        released += r_released
        upgraded += r_changed
        self._job_founder_alerts(prefix, funded, alerted, acts)
        if clients:
            self._activation_sweep_cursor = clients[-1]
        if not self.cfg.stripe_incoming:               # AEGIS r10 R10-6: no Stripe pages to close, holds done above
            return {"closed": 0, "failed": 0, "checked": 0, "refused_clients": refused_clients,
                    "activation_unknown": unknown, "activation_checked": len(clients), "holds_released": released,
                    "holds_changed": converted + upgraded}
        self._job_marks(prefix)
        done = self._job_close_pages(prefix, refused_ids)
        self.check_stripe_key()
        self._count_quiet_reads()
        self.check_stripe_events()
        return {**done, "refused_clients": refused_clients, "activation_unknown": unknown,
                "activation_checked": len(clients), "holds_released": released, "holds_changed": converted + upgraded}

    def _page_is_over(self, session_id: str, refused_ids: set) -> bool:
        """Must this page be closed: its invoice is not open any more, or not for this sum, these methods, this client, or
        money or a dispute stands against it. Under the lock."""
        s = self.db["stripe_sessions"][session_id]
        inv = self.db["invoices"].get(s["invoice_id"]) or {}
        methods = self._stripe_methods(inv)[0] if inv.get("status") == "issued" else ()
        return inv.get("status") != "issued" or inv.get("total") != s["total"] or any(m not in methods for m in s["methods"]) \
            or session_id in refused_ids or bool(self._page_refusal(s["invoice_id"]))

    def _job_close_pages(self, prefix: str, refused_ids: set) -> dict:
        with self._stripe_turn("stripe-sessions job"):
            # P31: what a page may still do is judged for a few pages at a time, never for all under one hold of the lock
            with self.lock:
                live, last_order = [], 0
                for s in self.db["stripe_sessions"].values():
                    order = s.get("close_sweep_order", 0)
                    if type(order) is not int or not 0 <= order <= MAX_CLOSE_SWEEP_ORDER:
                        raise Unavailable("Stripe close scheduling state is invalid")
                    last_order = max(last_order, order)
                    if s["status"] in ("open", "invoice_paid"):
                        live.append(s["session_id"])
            due = []
            for n in range(0, len(live), JUDGED_AT_ONCE):
                with self.lock:
                    due += [sid for sid in live[n:n + JUDGED_AT_ONCE] if self._page_is_over(sid, refused_ids)]
            with self.lock:
                todo = [dict(self.db["stripe_sessions"][sid]) for sid in due]
                todo = [s for s in todo if s["status"] in ("open", "invoice_paid")]       # (none was closed meanwhile)
                todo = sorted(todo, key=lambda s: (s.get("close_sweep_order", 0), s["created_at"],
                                                   s["session_id"]))[:MAX_JOB_CLOSES]
                if last_order > MAX_CLOSE_SWEEP_ORDER - len(todo):
                    raise Unavailable("Stripe close scheduling ordinal is exhausted")
                # Reserve before contacting Stripe. A failed/ambiguous call (or crash after reservation) must not
                # monopolize the next sweep. This is scheduling history, not a claim that a call or expiry happened.
                # Existing generic put replay preserves it; no new collection or financial posting is introduced.
                reserve = Op(self, f"{prefix}|stripe-reserve", ACTOR, "stripe-sessions")
                for offset, s in enumerate(todo, 1):
                    reserve.put("stripe_sessions", s["session_id"], {**s, "close_sweep_order": last_order + offset})
                self._commit(reserve)
            g = Gather(self, f"{prefix}|stripe", ACTOR, "stripe-sessions")
            said = self._close_pages(g, f"{prefix}|stripe", "stripe-sessions", [s["session_id"] for s in todo])
            closed = sum(status is not None for status in said.values())
            return {"closed": closed, "failed": len(todo) - closed, "checked": len(todo)}

    # ================================================================== webhook events

    def stripe_event(self, principal: str, request_id: str, payload: str, signature: str) -> dict:
        if not self.cfg.stripe_incoming:
            raise Refused("Stripe is not wired", [R.item(STRIPE_DEP, "FIN_STRIPE_INCOMING is not set")])
        if len(payload.encode("utf-8")) > MAX_PAYLOAD:
            raise Invalid("Stripe event body too large")
        self.require_rules()
        port = self.ports.stripe_in
        # AEGIS L7: the signature is checked locally, before anything is written to the ledger (a junk call from the
        # gateway leaves no trace but its 409)
        try:
            ok = port.verify_event(payload, signature, int(self._now().timestamp())) is True
        except Exception:  # noqa: BLE001 - an adapter that raises has not verified anything
            ok = False
        self._signature_seen(ok)
        if not ok:
            raise Refused("Stripe event signature not verified", [R.item(
                STRIPE_DEP, "the Stripe-Signature did not verify (wrong secret, stale or altered body)")])
        ev = parse_event(payload)
        if ev["payment_intent"] is None and ev["charge"]:       # it names only our charge: that is a payment we know
            with self.lock:
                ev["payment_intent"] = next((rc["stripe"]["payment_intent"] for rc in
                                             self._about("receipts", [("charge", ev["charge"])])), None)
        kind = event_kind(ev["type"]) if ev["livemode"] == self.cfg.stripe_livemode else None
        # before waiting for anything: from here on a status read knows that something is on its way (M11, M12, M17)
        self._mark(ev, kind)
        with self._stripe_turn("webhook"):
            out = self._stripe_event_serial(principal, request_id, ev)
        self._drop_marks([ev["event_id"]])
        return out

    def _stripe_event_serial(self, principal: str, request_id: str, ev: dict) -> dict:
        port = self.ports.stripe_in
        with self.lock:
            if self._event_done(ev["event_id"]):
                return {"event_id": ev["event_id"], "status": "duplicate", "ledger_event_ids": []}
            asked_at = self._mark_number()
        g = Gather(self, f"sev|{principal}|{request_id}", ACTOR, ev["event_id"])
        kind = event_kind(ev["type"]) if ev["livemode"] == self.cfg.stripe_livemode else None

        def read_payment(pi: str) -> StripePayment:
            return g.call("stripe", "payment", (pi,), lambda: port.payment(pi), StripePayment(False))

        truth: dict = {}
        if kind == "session":
            truth["session"] = s = g.call("stripe", "session", (ev["object_id"],),
                                          lambda: port.session(ev["object_id"]), StripeSession(False))
            if s.available and not s.found and ev["object_id"] in self.db["stripe_sessions"]:
                truth["session"] = StripeSession(False)      # a page Finance made: "not there" is no answer
            if s.available and s.found and s.payment_intent:
                truth["payment"] = read_payment(s.payment_intent)
        elif kind == "payment" or (kind == "charge" and ev["payment_intent"]):
            truth["payment"] = read_payment(ev["object_id"] if kind == "payment" else ev["payment_intent"])
        elif kind == "dispute":
            truth["dispute"] = d = g.call("stripe", "dispute", (ev["object_id"],),
                                          lambda: port.dispute(ev["object_id"]), StripeDispute(False))
            # AEGIS H2: a dispute is never applied before its payment is booked -- the payment is read and booked
            # first, in the same step, so the media buy is flagged whatever order Stripe's events arrive in
            if d.available and not d.found:
                truth["dispute"] = StripeDispute(False)      # Stripe itself reported it: "not there" is no answer (M10)
            elif d.available and not d.payment_intent:
                # Stripe's answer names no payment: the verified event, or what is already known, does
                with self.lock:
                    known = (self.db["stripe_disputes"].get(ev["object_id"]) or {}).get("payment_intent")
                truth["dispute"] = d = replace(d, payment_intent=ev["payment_intent"] or known)
            elif d.available and ev["payment_intent"] not in (None, d.payment_intent):
                truth["dispute"] = d = StripeDispute(False)  # another payment than the signed event names (M20)
            if d.available and d.found and not F.claim_met(ev["claim"], None, None, {ev["object_id"]: d}):
                # less than the signed event says, or decided without any movement (M22): no usable answer
                truth["dispute"] = d = StripeDispute(False)
            if d.available and d.found and d.payment_intent:
                with self.lock:
                    booked = rid("rct", "stripe", d.payment_intent) in self.db["receipts"]
                if not booked:
                    truth["payment"] = read_payment(d.payment_intent)
        elif kind == "payout":
            truth["payout"] = g.call("stripe", "payout", (ev["object_id"],),
                                     lambda: port.payout(ev["object_id"]), StripePayout(False))
        p = truth.get("payment")
        if kind in ("charge", "payment") and p is not None and p.available and not p.found and self._known_payment(
                ev["object_id"] if kind == "payment" else ev["payment_intent"]):
            truth["payment"] = p = StripePayment(False)      # a payment Finance knows is never "not there"
        if p is not None and p.available and p.found and self._refunds_wanted(p, ev["type"], ev["claim"]):
            truth["refunds"] = g.call("stripe", "refunds", (p.payment_intent,),
                                      lambda: port.refunds(p.payment_intent), StripeRefunds(False))
        if p is not None and p.available and p.found:
            with self.lock:
                booked_rc = self.db["receipts"].get(rid("rct", "stripe", p.payment_intent))
            if kind != "dispute" and not F.claim_met(ev["claim"], p, truth.get("refunds"), {}) \
                    or F.problem(p, truth.get("refunds"), booked_rc):
                truth["payment"] = p = StripePayment(False)   # not what the signed event says (M21, P9), or not possible
        if any(not a.available for a in truth.values()):
            # nothing is recorded as handled: the gateway answers Stripe non-2xx and Stripe sends the event again
            raise Unavailable("Stripe could not be read back; the event will be retried", ledger_event_ids=g.events)
        if any(a.found and a.livemode != self.cfg.stripe_livemode for k, a in truth.items() if k != "refunds"):
            raise Invalid("Stripe answered from the other mode (test vs live)")
        belongs = None
        if p is not None and p.found:
            truth["payment"], belongs = self._belongs_to(g, p, truth.get("session"))
        check = self._payment_activation(g, truth.get("payment"))
        with self.lock:
            if self._event_done(ev["event_id"]):
                return {"event_id": ev["event_id"], "status": "duplicate", "ledger_event_ids": g.events}
            to_close: list = []
            if kind == "dispute" and "payment" in truth:
                # AEGIS N1: the payment is booked and COMMITTED on its own first; a dispute step that then refuses can
                # never leave the payment's ledger events without their local record
                op_p = Op(self, f"sev|{ev['event_id']}|payment", ACTOR, ev["event_id"], g)
                op_p.compliance_check, op_p.refunds, op_p.belongs = check, truth.get("refunds"), belongs
                try:
                    self._stripe_payment(op_p, truth["payment"])
                except PostingRefused as exc:
                    raise InvalidReasons("the Stripe event could not be posted", exc.reasons) from None
                to_close += [sid for sid, rec in op_p.staged.get("stripe_sessions", {}).items()
                             if rec["status"] == "invoice_paid"]
                self._commit(op_p)
            op = Op(self, f"sev|{ev['event_id']}", ACTOR, ev["event_id"], g)
            op.compliance_check, op.refunds, op.belongs = check, truth.get("refunds"), belongs
            try:
                if ev["livemode"] != self.cfg.stripe_livemode:
                    status = "ignored_other_mode"
                elif kind is None:
                    status = "ignored_type"
                elif kind == "session":
                    session = truth["session"]
                    if session.found and session.session_id != ev["object_id"]:
                        raise Invalid("Stripe session identity does not match the requested object")
                    status = self._stripe_session(op, session, truth.get("payment"))
                elif kind == "dispute":
                    status = self._stripe_dispute(op, truth["dispute"])
                elif "payment" in truth:
                    status = self._stripe_payment(op, truth["payment"])
                elif kind == "payout":
                    status = self._stripe_payout(op, truth["payout"])
                else:
                    status = "ignored_no_payment"
            except PostingRefused as exc:
                if kind == "dispute":
                    self._stripe_dispute_refused(ev, truth["dispute"])
                raise InvalidReasons("the Stripe event could not be posted", exc.reasons) from None
            except Invalid:
                if kind == "dispute":
                    self._stripe_dispute_refused(ev, truth["dispute"])
                raise
            met = [ev["event_id"]]
            if "payment" in truth and truth["payment"].found:
                met += self._marks_met(op, asked_at, truth["payment"], truth.get("refunds"), {})
            self._end_marks(op, met, "read_with_another_event", ev["event_id"])
            op.put("stripe_events", ev["event_id"], {"event_id": ev["event_id"], "type": ev["type"],
                                                    "object_id": ev["object_id"], "status": status,
                                                    "at": iso(self._now())})
            op.record(derived_id("sev", ev["event_id"]), "stripe_event_applied", ACTOR, ev["event_id"],
                      {"event_id": ev["event_id"], "type": ev["type"], "object_id": ev["object_id"],
                       "status": status}, f"Stripe event {ev['type']}: {status}"[:200])
            to_close += [sid for sid, rec in op.staged.get("stripe_sessions", {}).items()
                         if rec["status"] == "invoice_paid"]
            resp = {"event_id": ev["event_id"], "status": status, "ledger_event_ids": op.events}
            self._commit(op)
            self._drop_marks(met)
        if to_close:
            # the invoice is paid: its other open pages are closed at Stripe now (the daily job retries a failure)
            g2 = Gather(self, f"sev|{ev['event_id']}|close", ACTOR, ev["event_id"])
            res = {sid: self._expire_page(g2, sid) for sid in to_close}
            with self.lock:
                op2 = Op(self, f"sev|{ev['event_id']}|close", ACTOR, ev["event_id"], g2)
                for sid, a in res.items():
                    if a.available and a.found and a.status in ("expired", "complete"):
                        op2.put("stripe_sessions", sid, {**self.db["stripe_sessions"][sid], "status": a.status,
                                                         **_page_pi(a),
                                                         "expired_at": iso(self._now())})
                self._commit(op2)
        return resp

    def _stripe_dispute_refused(self, ev: dict, d: StripeDispute) -> None:
        """AEGIS R1: Finance could not book a dispute Stripe reports (anomalous data, a refused posting). Fail closed
        while it is refused: the media buy behind the payment is blocked from vendor payments, the client receipt is
        held back, and a break tells Andre. Committed on its own (the caller re-raises; Stripe redelivers)."""
        rct = rid("rct", "stripe", d.payment_intent) if d.payment_intent else None
        rc = self.db["receipts"].get(rct) if rct else None
        inv = self.db["invoices"].get(rc["invoice_id"]) if rc and rc.get("invoice_id") else None
        op = Op(self, f"sev|{ev['event_id']}|refused", ACTOR, ev["event_id"])
        if inv is not None and inv["kind"] == I2.MEDIA_KIND:
            buy = self.db["media_buys"].get(inv["media_buy_id"])
            if buy is not None and not buy.get("payment_disputed"):
                op.put("media_buys", buy["buy_id"], {**buy, "payment_disputed": True})
        if rc is not None:
            self._withdraw_client_receipt(op, rct)
        self._dispute_unbooked(op, self.db["stripe_disputes"].get(d.dispute_id) or self._new_dispute(
            d.dispute_id, d.payment_intent), d, rct if rc else None)
        bid = rid("brk", "stripe_dispute_refused", d.dispute_id)
        if bid not in self.db["breaks"]:
            op.put("breaks", bid, {"break_id": bid, "leg": "stripe_dispute", "subject": f"zbm:dispute:{d.dispute_id}",
                                   "difference": d.amount, "opened_at": iso(self._now()),
                                   "opened_on": self._today_la().isoformat(), "owner": "andre",
                                   "explanation_code": "unknown", "status": "open", "receipt_id": rct,
                                   "resolution": None})
            op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                      {"break_id": bid, "leg": "stripe_dispute", "difference": d.amount},
                      f"Break opened: a Stripe dispute ({d.amount}) Finance could not book")
        self._commit(op)

    def _new_dispute(self, dispute_id: str, payment_intent: Optional[str]) -> dict:
        return {"dispute_id": dispute_id, "payment_intent": payment_intent, "posted_txns": [], "held": "0.00",
                "status": None, "flagged": False, "finalized": False, "opened_at": iso(self._now())}

    def _known_payment(self, pi: Optional[str]) -> bool:
        with self.lock:
            return self._booked(pi) or bool(self._about("stripe_sessions", [("payment", pi)]))

    def _refunds_wanted(self, p: StripePayment, typ: str, claim: dict) -> bool:
        """Refunds are read one by one whenever there is one, was one, or the event is about one."""
        with self.lock:
            st = (self.db["receipts"].get(rid("rct", "stripe", p.payment_intent)) or {}).get("stripe") or {}
        return p.charge_status in ("succeeded", "failed") and (
            M.D(p.amount_refunded or "0.00") != M.D(st.get("refunded") or "0.00") or bool(st.get("refund_pending"))
            or "refunded" in claim or typ.startswith("refund.") or typ in ("charge.refunded", "charge.refund.updated"))

    @staticmethod
    def _dispute_unbooked(op: Op, rec: dict, d: StripeDispute, rct: Optional[str]) -> None:
        """A dispute Finance read but did not book (a break tells Andre): it stays visible as open until Stripe says it
        is won and nothing is withheld."""
        op.put("stripe_disputes", d.dispute_id, {
            **rec, "payment_intent": d.payment_intent or rec.get("payment_intent"), "status": d.status,
            "amount": d.amount, "receipt_id": rct, "unread": False, "unbooked": True,
            "unbooked_net": M.sfmt(M.total(M.D(t["amount"]) for t in d.txns))})

    # --- sessions ------------------------------------------------------------------------------------------------------

    def _stripe_session(self, op: Op, s: StripeSession, p: Optional[StripePayment]) -> str:
        rec = op.get("stripe_sessions", s.session_id) if s.found else None
        if rec is None:
            if s.found and p is not None and p.found:
                return self._unknown_checkout(op, s, p)
            return "unknown_session"
        if rec["status"] == "complete" and s.status != "complete":
            raise Unavailable("Stripe says that a page the client is done with is not; retried later")
        if s.status in ("complete", "expired") and (rec["status"] != s.status
                                                    or s.payment_intent and not rec.get("payment_intent")):
            op.put("stripe_sessions", rec["session_id"], {**rec, "status": s.status, "payment_intent": s.payment_intent})
        if p is not None and p.found:
            return self._stripe_payment(op, p)
        return f"session_{s.status}"

    def _unknown_checkout(self, op: Op, s: StripeSession, p: StripePayment) -> str:
        """Record an anomaly, never infer attribution or move money (ADR 0030)."""
        if not (isinstance(s.session_id, str) and s.session_id.startswith("cs_")
                and _SID.fullmatch(s.session_id) and isinstance(s.payment_intent, str)
                and s.payment_intent.startswith("pi_") and _SID.fullmatch(s.payment_intent)
                and p.payment_intent == s.payment_intent and s.status in ("open", "complete", "expired")):
            raise Invalid("Stripe checkout payment identity or state is inconsistent")
        if p.status not in ("processing", "succeeded"):
            return "unknown_session"
        session_ref = hashlib.sha256(("checkout-session:" + s.session_id).encode()).hexdigest()
        payment_ref = hashlib.sha256(("checkout-payment:" + p.payment_intent).encode()).hexdigest()
        bid = rid("brk", "stripe_unknown_session", session_ref)
        prior = op.get("breaks", bid)
        if prior is not None:
            if prior["payment_ref"] != payment_ref:
                raise Invalid("Stripe checkout payment identity changed; operator review required")
            if prior["payment_state"] == "succeeded" or p.status == "processing":
                return "unknown_session_break"
        # Only processing -> succeeded advances. No amount is assessed: a provider's amount may be
        # foreign currency, incomplete or subsequently refunded. Zero is not a reconciled balance.
        record = {**(prior or {}), "break_id": bid, "leg": "stripe_unknown_session", "subject": "stripe:checkout",
                  "difference": "0.00", "amount_unassessed": True,
                  "opened_at": (prior or {}).get("opened_at", iso(self._now())),
                  "opened_on": (prior or {}).get("opened_on", self._today_la().isoformat()),
                  "owner": "andre", "severity": "high", "explanation_code": "unknown", "status": "open",
                  "receipt_id": None, "session_ref": session_ref, "payment_ref": payment_ref,
                  "payment_state": p.status, "resolution": None, "clears_by": None,
                  "note": "Unknown Checkout payment requires external operator review; amount unassessed; no money booked."}
        if prior and prior.get("resolution"):
            record["prior_resolution"] = prior["resolution"]
        op.put("breaks", bid, record)
        op.record(derived_id("brk", bid, p.status), "break_opened", "intel_07_reconciliation", bid,
                  {"break_id": bid, "leg": "stripe_unknown_session", "payment_state": p.status,
                   "session_ref": session_ref, "payment_ref": payment_ref, "amount_unassessed": True},
                  "Unknown Checkout payment requires operator review; no money booked")
        return "unknown_session_break"

    # --- payments --------------------------------------------------------------------------------------------------

    def _stripe_invoice_ok(self, op: Op, inv: Optional[dict], p: StripePayment, gross: Decimal) -> bool:
        if inv is None or inv["entity"] != "zbm" or inv["status"] != "issued" or M.D(inv["total"]) != gross:
            return False
        if not self._invoice_pages(inv["invoice_id"]):
            return False                                 # Finance never made a checkout for it: not Finance's payment
        if p.method == "us_bank_account":
            return "ach" in inv["payment_methods"]
        if p.method == "card":
            return "card" in inv["payment_methods"] and not I2.card_problems(
                [l["line_code"] for l in inv["lines"]], gross, self.cfg.card_prepayments, self.cfg.card_max_invoice)
        return False

    def _unapplied_break(self, op: Op, rct: str, amount: Decimal, why: str, key: Optional[str] = None) -> None:
        bid = rid("brk", "unapplied", key or rct)
        op.put("breaks", bid, {"break_id": bid, "leg": "unapplied_cash", "subject": "zbm:1060",
                               "difference": M.fmt(amount), "opened_at": iso(self._now()),
                               "opened_on": self._today_la().isoformat(), "owner": "andre",
                               "explanation_code": "misapplied_receipt", "status": "open", "receipt_id": rct,
                               "resolution": None, "note": why[:200]})
        op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                  {"break_id": bid, "leg": "unapplied_cash", "difference": M.fmt(amount)},
                  f"Break opened: Stripe payment {M.fmt(amount)} not applied ({why})"[:200])

    def _belongs_to(self, g: Gather, p: StripePayment, said: Optional[StripeSession] = None) -> tuple:
        """Whose payment it is (K7): the page it was made on decides, never the payment's own metadata. (``p`` with the
        page's invoice, what is known). A page not linked yet is asked for at Stripe; no answer: 503, nothing is booked. A
        payment Stripe knows no page of ours for stays with the invoice its metadata names, as before the audit desk; for
        an invoice of the desk, whose clients pay on our pages only, it counts for nobody."""
        pi = p.payment_intent
        with self.lock:
            if self._booked(pi):
                return p, None
            page = next(iter(self._about("stripe_sessions", [("payment", pi)])), None)
            if page is None and said is not None and said.found and said.payment_intent == pi:
                page = self.db["stripe_sessions"].get(said.session_id)
        if page is None and p.balance_txn is not None:             # money came, whatever became of it since
            port = self.ports.stripe_in
            a = g.call("stripe", "page_of", (pi,), lambda: port.page_of(pi), StripeSession(False))
            if not a.available or a.found and (a.payment_intent != pi or a.livemode != self.cfg.stripe_livemode):
                raise Unavailable("Stripe cannot say on which page this payment was made; retried later",
                                  ledger_event_ids=g.events)
            with self.lock:
                page = self.db["stripe_sessions"].get(a.session_id) if a.found else None
        with self.lock:
            named = self.db["invoices"].get(p.invoice_id or "") or {}
        if page is not None and page.get("invoice_id"):
            return replace(p, invoice_id=page["invoice_id"]), {"page": page["session_id"], "names": p.invoice_id,
                                                               "nobodys": False}
        return p, {"page": None, "names": p.invoice_id, "nobodys": named.get("drafted_by") == "audit_desk"}

    def _payment_activation(self, g: Gather, p: Optional[StripePayment]) -> Optional[tuple]:
        """AEGIS r3 N-9: before a client's Stripe payment is booked, Compliance is asked (outside the lock) whether the
        client is still activated. None when there is nothing to book or the client is ALLOW; otherwise
        ("refused" | "unverified", reason)."""
        if p is None or not p.found or not p.invoice_id or not p.payment_intent or p.balance_txn is None:
            return None                              # (no money has come yet: there is nothing to book or to hold)
        with self.lock:
            inv = self.db["invoices"].get(p.invoice_id)
            booked = rid("rct", "stripe", p.payment_intent) in self.db["receipts"]
        if inv is None or booked:
            return None
        return self._client_check(g, inv["client_id"])

    def _client_check(self, g: Gather, client_id: str) -> Optional[tuple]:
        """Compliance's CURRENT answer for a client, as a hold: None on a current ALLOW; otherwise
        ("refused" | "unverified", reason, sanctions ground or None). Read outside the lock. Every path that books a
        client's money uses it: Stripe, bank statement lines, Andre's application of a receipt (RTM-01)."""
        act = self._activation(g, client_id)
        if not act.available:
            return ("unverified", "Compliance (38) could not confirm the client's activation when the payment was booked",
                    False)
        if not act.allowed:
            return ("refused", self._activation_reasons(act, full=True)[0]["message"], act_ground(act))
        return None

    HOLD_NOTE = {"refused": ("compliance_hold", "payment from a client Compliance refuses: refund it at Stripe, then "
                                                "release the hold with the refund's journal entry"),
                 "sanctions": ("compliance_hold", "payment from a client refused on SANCTIONS grounds: do not refund or "
                                                  "move it; report to OFAC within 10 business days (31 CFR 501.603)"),
                 "unverified": ("compliance_unverified", "payment booked while Compliance was unreachable: held until "
                                                         "the hourly job (or Andre) gets a current answer")}

    def _open_compliance_hold(self, op: Op, invoice_id: str, kind: str, why: str, rct: str, amount: str,
                              payment_entry_id: str, method_label: str, value_date: str, *,
                              sanctions: bool = False) -> dict:
        prev = (op.get("invoices", invoice_id) or {}).get("held_compliance")
        if prev:
            # AEGIS r5 R5-2: a second held payment on the same invoice: the first hold goes to history and its break
            # is closed as superseded (the new hold, and its break, keep the invoice held). AEGIS r6 N3: a sanctions
            # marker is sticky: the new hold inherits it, so its (open) break is the OFAC one
            sanctions = merge_ground(sanctions, hold_ground(prev))
            self._release_compliance_hold(op, invoice_id, "superseded_by_new_hold", {"new_receipt_id": rct}, ACTOR)
        ground = merge_ground(sanctions)
        leg, note = self.HOLD_NOTE["sanctions" if ground else kind]
        cur = op.get("invoices", invoice_id)
        bid = self._compliance_break(op, leg, cur, rct, amount, note)
        hold = {"kind": kind, "sanctions": bool(ground), "sanctions_ground": ground, "reason": why[:200], "break_id": bid,
                "since": iso(self._now()), "receipt_id": rct, "amount": amount, "payment_entry_id": payment_entry_id,
                "method_label": method_label, "value_date": value_date}
        op.put("invoices", invoice_id, {**cur, "held_compliance": hold})
        op.record(derived_id("hold", invoice_id, kind, rct), "compliance_hold_opened", ACTOR, invoice_id,
                  {"invoice_id": invoice_id, "kind": kind, "receipt_id": rct, "amount": amount, "break_id": bid},
                  f"Payment held ({kind}): {amount}")
        return hold

    def _hold_unapplied(self, op: Op, rct: str, inv: dict, check: tuple, amount: str, value_date: str,
                        method_label: str) -> str:
        """AEGIS r10 R10-4: unapplied money that names a client (Stripe metadata, a bank reference token) whose
        Compliance answer is not a current ALLOW is HELD like a matched payment: the receipt carries the hold (its
        sanctions ground included), a Compliance break says what to do (OFAC note on a sanctions ground, Andre-only),
        and a refund or return of it is an OFAC-held refund for Andre, never a routine one. The unapplied-cash break
        stays for reconciliation; only Andre applies it (``apply_receipt`` asks Compliance again)."""
        kind, why, ground = check
        ground = merge_ground(ground)
        leg, note = self.HOLD_NOTE["sanctions" if ground else kind]
        bid = self._compliance_break(op, leg, inv, rct, amount, note)
        rc = op.get("receipts", rct)
        hold = {"kind": kind, "sanctions": bool(ground), "sanctions_ground": ground, "reason": why[:200],
                "break_id": bid, "since": iso(self._now()), "receipt_id": rct, "amount": amount,
                "client_id": inv["client_id"], "attributed_invoice_id": inv["invoice_id"],
                "method_label": method_label, "value_date": value_date}
        op.put("receipts", rct, {**rc, "held_compliance": hold})
        op.record(derived_id("hold", "unapplied", rct, kind), "compliance_hold_opened", ACTOR, inv["invoice_id"],
                  {"invoice_id": inv["invoice_id"], "kind": kind, "receipt_id": rct, "amount": amount, "break_id": bid},
                  f"Unapplied payment held ({kind}): {amount}")
        return f"unapplied_held_{'compliance' if kind == 'refused' else 'unverified'}"

    FUNDED_ALERT_NOTE = {
        False: "ZBC holds money of a client Compliance no longer allows (a deposit, a refund or unapplied money): none "
               "of it is accrued, paid or returned until the client is allowed again",
        True: "ZBC holds money of a client refused on SANCTIONS grounds: it is blocked property; do NOT return or move "
              "it; report to OFAC (runbook step G)"}

    def _client_holds_money(self, client_id: str) -> bool:
        """AEGIS r12 R12-2 (under the lock): ZBC holds money of this client: an unspent deposit (2010 on any of its
        campaigns), a refund owed (2050), an open refund, held unapplied money or a held payment."""
        camps = [c for c, p in self.db["profiles"].items() if p.get("client_id") == client_id]
        if any(self.bal("2010", f"campaign:{c}") != 0 for c in camps) or self.bal("2050", f"client:{client_id}") != 0:
            return True
        if any(r.get("client_id") == client_id and r["status"] in ("proposed", "approved", "payment_not_moved")
               for r in self.db["refunds"].values()):
            return True
        return bool(self._local_holds(client_id))

    def _money_clients(self) -> set:
        """R12-2: every client whose money ZBC holds now (derived from balances and holds, never campaign status)."""
        cands = {p["client_id"] for p in self.db["profiles"].values() if p.get("client_id")}
        cands |= {r["client_id"] for r in self.db["refunds"].values() if r.get("client_id")}
        cands |= {(r.get("held_compliance") or {}).get("client_id") for r in self.db["receipts"].values()} - {None}
        cands |= {i["client_id"] for i in self.db["invoices"].values() if i.get("held_compliance")}
        return {c for c in cands if self._client_holds_money(c)}

    def _open_alert(self, client_id: str, op: Optional[Op] = None) -> Optional[dict]:
        get = (lambda k: op.get("breaks", k)) if op else (lambda k: self.db["breaks"].get(k))
        for k, b in list(self.db["breaks"].items()):
            if b.get("kind") == "founder_alert" and b.get("subject") == f"client:{client_id}":
                cur = get(k)
                if cur is not None and cur["status"] == "open":
                    return cur
        return None

    def _last_alert(self, client_id: str, op: Op) -> Optional[dict]:
        """The client's most recently opened founder alert, whatever its status (AEGIS r13 R13-6)."""
        mine = [op.get("breaks", k) for k, b in list(self.db["breaks"].items())
                if b.get("kind") == "founder_alert" and b.get("subject") == f"client:{client_id}"]
        mine = [b for b in mine if b is not None]
        return max(mine, key=lambda b: b["opened_at"]) if mine else None

    def _job_founder_alerts(self, prefix: str, holding: set, alerted: set, acts: dict) -> None:
        """AEGIS r11 R11-4, r12 R12-1/R12-2: a DURABLE founder alert, recorded with the job's state change: an open
        high-severity ``compliance_hold`` break (kind ``founder_alert``, category ``compliance_hold``, subject
        ``client:<id>``) for every client whose money ZBC holds (``_client_holds_money``) and whom Compliance does not
        allow now. The founder-alert dispatcher of ADR 0027 reads open Compliance-leg breaks and emails Andre; delivery
        is its record. While open, an alert is re-written on EVERY run whatever its ground (one log line each), so a
        sanctions upgrade writes exactly what a plain refusal writes; its id is random (not derivable from the
        client) and non-Andre readers see no client, no note, no severity. It closes on a current ALLOW or once ZBC
        holds none of the client's money; an unanswered client changes nothing (its note is never overwritten)."""
        import secrets
        with self.lock:
            op = Op(self, f"{prefix}|founder-alerts", ACTOR, "founder-alerts")
            for cid in sorted(holding | alerted):
                act = acts.get(cid)
                if act is None or not act.available:
                    continue
                b = self._open_alert(cid, op)
                needs = (not act.allowed) and self._client_holds_money(cid)
                if needs:
                    note = self.FUNDED_ALERT_NOTE[bool(act.sanctions)]
                    if b is None:
                        # AEGIS r13 R13-6: a client's alert that cleared and comes back re-opens the SAME record (the
                        # ADR 0027 dispatcher alerts a condition again "after it cleared and came back"), so flips do
                        # not pile up records; the first opening's id stays random (R13-1)
                        old = self._last_alert(cid, op)
                        bid = old["break_id"] if old else rid("brk", "founder_alert", secrets.token_hex(16))
                        op.put("breaks", bid, {"break_id": bid, "leg": "compliance_hold", "kind": "founder_alert",
                                               "category": "compliance_hold", "severity": "high",
                                               "subject": f"client:{cid}", "difference": "0.00",
                                               "opened_at": iso(self._now()), "opened_on": self._today_la().isoformat(),
                                               "owner": "andre", "explanation_code": "unknown", "status": "open",
                                               "resolution": None, "note": note, "checked_at": iso(self._now())})
                        op.record(derived_id("brk", bid, *((prefix, "reopened") if old else ())), "break_opened",
                                  "intel_07_reconciliation", bid,
                                  {"break_id": bid, "leg": "compliance_hold", "difference": "0.00"},
                                  "Break opened: founder alert (client money held for a client Compliance refuses)")
                    else:
                        op.put("breaks", b["break_id"], {**b, "note": note, "checked_at": iso(self._now())})
                elif b is not None:
                    op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolved_at": iso(self._now()),
                                                     "resolution": {"basis": "compliance_allow" if act.allowed
                                                                    else "no_client_money_held"}})
            if op.ops:
                self._commit(op)

    def _job_receipt_holds(self, prefix: str, rcpt_holds: dict, acts: dict) -> tuple[int, int]:
        """AEGIS r11 R11-2: held unapplied money is re-read like a held invoice: an unverified hold is released on a
        current ALLOW (read again for it) or converted on a refusal; a refused hold is re-written (its ground merged,
        match wins) exactly as an invoice hold is (R10-2). Returns (released, changed)."""
        released = changed = 0
        for cid in sorted(rcpt_holds):
            act = acts.get(cid)
            if act is None or not act.available:
                continue
            for r_id in rcpt_holds[cid]:
                g_h = Gather(self, f"{prefix}|rhold|{r_id}", ACTOR, r_id)
                if act.allowed:
                    act2 = self._activation(g_h, cid)        # R5-3: read again right before a release
                    if not act2.available:
                        continue
                    a = act2
                else:
                    a = act
                with self.lock:
                    hold = (self.db["receipts"].get(r_id) or {}).get("held_compliance") or {}
                    if not hold:
                        continue
                    op_h = Op(self, f"{prefix}|rhold|{r_id}", ACTOR, r_id, g_h)
                    why = self._activation_reasons(a, full=True)[0]["message"] if not a.allowed else ""
                    if a.allowed:
                        if hold["kind"] != "unverified" or hold.get("sanctions"):
                            continue                  # refused / sanctions holds leave only by Andre's release
                        self._release_receipt_hold(op_h, r_id, "compliance_allow", {"ruling_id": a.ruling_id}, ACTOR)
                        self._restate_payment(op_h, r_id)       # free again: if it is exactly the price, it counts now
                        released += 1
                    elif hold["kind"] == "unverified":
                        self._release_receipt_hold(op_h, r_id, "converted_to_refused", {}, ACTOR)
                        self._hold_unapplied(op_h, r_id, {"invoice_id": hold["attributed_invoice_id"],
                                                          "client_id": cid},
                                             ("refused", why, merge_ground(act_ground(a), hold_ground(hold))),
                                             hold["amount"], hold["value_date"], hold["method_label"])
                        changed += 1
                    else:
                        self._rewrite_receipt_hold(op_h, r_id, why, act_ground(a))
                        changed += 1
                    self._commit(op_h)
        return released, changed

    def _rewrite_receipt_hold(self, op: Op, r_id: str, why: str, ground) -> None:
        """R11-2 / R10-2: a refused receipt hold re-read: the receipt, its break and one hold event, ground merged."""
        rc = op.get("receipts", r_id)
        hold = rc["held_compliance"]
        new_ground = merge_ground(ground, hold_ground(hold))
        upgrade = new_ground != hold_ground(hold)
        nh = {**hold, "rechecked_at": iso(self._now())}
        if upgrade:
            nh.update(sanctions=True, sanctions_ground=new_ground,
                      sanctions_since=hold.get("sanctions_since") or iso(self._now()))
        op.put("receipts", r_id, {**rc, "held_compliance": nh})
        b = op.get("breaks", hold["break_id"])
        if b is not None:
            op.put("breaks", b["break_id"], {**b, "note": self.HOLD_NOTE["sanctions"][1][:200]} if upgrade else {**b})
        op.record(derived_id("hold", "recheck", hold["attributed_invoice_id"], r_id, op.op_id),
                  "compliance_hold_sanctions" if upgrade else "compliance_hold_rechecked", ACTOR,
                  hold["attributed_invoice_id"], {"invoice_id": hold["attributed_invoice_id"], "receipt_id": r_id,
                                                  "break_id": hold["break_id"], "ground": new_ground},
                  f"Held unapplied money re-read{': now sanctions-grounded' if upgrade else ''}"[:200])

    def _release_receipt_hold(self, op: Op, r_id: str, basis: str, detail: dict, actor: str) -> None:
        """R11-2: clear an unapplied receipt's hold: its break resolved with the basis, the hold kept in history."""
        rc = op.get("receipts", r_id)
        hold = rc["held_compliance"]
        b = op.get("breaks", hold["break_id"])
        if b is not None and b["status"] != "resolved":
            op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolution": {"basis": basis, **detail},
                                             "resolved_at": iso(self._now())})
        hist = list(rc.get("held_compliance_history") or []) + [{**hold, "released_at": iso(self._now()),
                                                                 "basis": basis, **detail}]
        op.put("receipts", r_id, {**{k: v for k, v in rc.items() if k != "held_compliance"},
                                  "held_compliance_history": hist})
        op.record(derived_id("hold", "release", hold["attributed_invoice_id"], r_id, hold["kind"]),
                  "compliance_hold_released", actor, hold["attributed_invoice_id"],
                  {"invoice_id": hold["attributed_invoice_id"], "kind": hold["kind"], "basis": basis, **detail},
                  f"Unapplied money hold released ({basis})")

    def receipt_hold_release(self, request_id: str, receipt_id: str, body: dict) -> dict:
        """AEGIS r11 R11-2 (Andre only): release the hold on held UNAPPLIED money, on the same grounds and with the
        same OFAC document kinds as an invoice hold (``compliance_hold_release``):
        - ``compliance_allow`` (not a sanctions hold): Compliance answers a current ALLOW for the source client now;
        - ``refund`` (not a sanctions hold): the money was refunded at Stripe in full (an F7r of this receipt);
        - ``ofac_authorization`` (a sanctions hold): a license, an unblocking report, a Compliance Release or a
          delisting notice, hashed;
        - ``ofac_rejected_return`` (a sanctions hold on a sanctioned PLACE only, with OFAC's written guidance): the money
          was refunded to the sender in full and the 501.604 rejected-transaction report is hashed.
        After a release the money is plain unapplied cash again (``apply_receipt`` asks Compliance again)."""
        basis = body["basis"]
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"receipt-hold/{receipt_id}",
                                     {"basis": basis, "entry_id": body.get("entry_id"),
                                      "ofac_authorization_sha256": body.get("ofac_authorization_sha256"),
                                      "ofac_document_kind": body.get("ofac_document_kind"),
                                      "ofac_guidance_sha256": body.get("ofac_guidance_sha256")})
            if ent:
                return ent["response"]
            rc = self.db["receipts"].get(receipt_id)
            if rc is None:
                raise NotFound("no such receipt")
            hold = rc.get("held_compliance")
            if not hold:
                raise Conflict("this money has no Compliance hold")
            self._release_ground_ok(hold, basis, body)
            client = hold["client_id"]
        g = Gather(self, f"rholdrel|{request_id}", "andre", receipt_id)
        detail: dict = {}
        if basis in ("compliance_allow", "refund", "ofac_rejected_return"):
            act = self._activation(g, client)
            if not act.available:
                raise Refused("the hold stays: Compliance (38) cannot confirm the client's answer now",
                              self._activation_reasons(act, full=True), ledger_event_ids=g.events)
            if (basis != "ofac_rejected_return" and act.sanctions) or act_ground(act) == "match":
                with self.lock:
                    if (self.db["receipts"][receipt_id].get("held_compliance") or {}).get("kind") == "refused":
                        op_u = Op(self, f"rholdrel|{request_id}|upgrade", "andre", receipt_id, g)
                        self._rewrite_receipt_hold(op_u, receipt_id, act.reasons[0] if act.reasons else "",
                                                   act_ground(act))
                        self._commit(op_u)
                raise Conflict("Compliance now says this refusal rests on SANCTIONS: the money stays blocked and is "
                               "reported to OFAC (runbook step G)")
            if basis == "compliance_allow":
                reasons = self._activation_reasons(act, full=True)
                if reasons:
                    raise Refused("the hold stays: Compliance does not currently ALLOW this client", reasons,
                                  ledger_event_ids=g.events)
                detail = {"ruling_id": act.ruling_id}
        with self.lock:
            rc = self.db["receipts"][receipt_id]
            hold = rc.get("held_compliance")
            if not hold:
                raise Conflict("this money has no Compliance hold")
            self._release_ground_ok(hold, basis, body)
            if basis == "ofac_authorization":
                detail = {"ofac_authorization_sha256": body["ofac_authorization_sha256"],
                          "ofac_document_kind": body["ofac_document_kind"]}
            if basis in ("refund", "ofac_rejected_return"):
                eid = body.get("entry_id")
                e = self.entries_by_id.get(eid or "")
                if not self._gave_back(e, rc, basis):
                    raise Conflict("this release names a Stripe refund (F7r), a bank return (F11x) or Andre's own entry "
                                   "of money paid back (FH) of this money (entry_id)")
                refunded = self._gone_of(rc)
                if refunded < M.D(hold["amount"]):
                    raise Conflict(f"refunds booked ({M.fmt(refunded)}) do not cover the held amount ({hold['amount']})")
                detail = {"entry_id": eid, "refunded": M.fmt(refunded)}
                if basis == "ofac_rejected_return":
                    detail.update(returned_to_sender=True, ofac_authorization_sha256=body["ofac_authorization_sha256"],
                                  ofac_document_kind=body["ofac_document_kind"],
                                  ofac_guidance_sha256=body["ofac_guidance_sha256"])
            op = Op(self, f"rholdrel|{request_id}", "andre", receipt_id, g)
            self._release_receipt_hold(op, receipt_id, basis, detail, "andre")
            if basis == "compliance_allow":
                self._restate_payment(op, receipt_id)
            resp = self._idem_add(op, key, h, {"receipt_id": receipt_id, "released": True, "basis": basis, **detail,
                                               "ledger_event_ids": op.events})
            self._commit(op)
            return resp

    def _recheck_hold(self, op: Op, invoice_id: str, actor: str) -> None:
        """AEGIS r10 R10-2: a refused hold the job re-read without a ground change writes what an upgrade writes (its
        invoice, its break and one hold event), so no reader but Andre tells an upgrade from a re-read."""
        cur = op.get("invoices", invoice_id)
        hold = cur["held_compliance"]
        op.put("invoices", invoice_id, {**cur, "held_compliance": {**hold, "rechecked_at": iso(self._now())}})
        b = op.get("breaks", hold["break_id"])
        if b is not None:
            op.put("breaks", b["break_id"], {**b})
        op.record(derived_id("hold", "recheck", invoice_id, hold["receipt_id"], op.op_id),
                  "compliance_hold_rechecked", actor, invoice_id,
                  {"invoice_id": invoice_id, "receipt_id": hold["receipt_id"], "break_id": hold["break_id"],
                   "ground": hold_ground(hold) or None}, "Held payment re-read: unchanged")

    def _upgrade_to_sanctions(self, op: Op, invoice_id: str, why: str, actor: str, ground=True) -> None:
        """AEGIS r6 N2, r8: Compliance now says the refusal rests on sanctions: the hold is marked (never unmarked),
        its ground merged (match wins, never back to place) and its open break carries the OFAC note."""
        cur = op.get("invoices", invoice_id)
        hold = cur["held_compliance"]
        new_ground = merge_ground(ground, hold_ground(hold))
        if hold.get("sanctions") and new_ground == hold.get("sanctions_ground"):
            return
        op.put("invoices", invoice_id, {**cur, "held_compliance": {
            **hold, "sanctions": True, "sanctions_ground": new_ground, "rechecked_at": iso(self._now()),
            "sanctions_since": hold.get("sanctions_since") or iso(self._now())}})
        b = op.get("breaks", hold["break_id"])
        if b is not None:
            op.put("breaks", b["break_id"], {**b, "note": self.HOLD_NOTE["sanctions"][1][:200]})
        # AEGIS r9 R9-2: every hold event shares one prefix and shape (the id is visible to every audit reader; the
        # type is not), so no id tells a sanctions upgrade apart from any other hold event
        op.record(derived_id("hold", "upgrade", invoice_id, hold["receipt_id"], new_ground), "compliance_hold_sanctions",
                  actor, invoice_id, {"invoice_id": invoice_id, "receipt_id": hold["receipt_id"], "break_id": hold["break_id"],
                               "ground": new_ground},
                  f"Held payment is now sanctions-grounded: {why}"[:200])

    def _release_compliance_hold(self, op: Op, invoice_id: str, basis: str, detail: dict, actor: str) -> None:
        """Clear the hold: its break is resolved with the basis, the hold is kept in history, and on a Compliance ALLOW
        the client receipt that was held back is prepared now (a refund issues none)."""
        cur = op.get("invoices", invoice_id)
        hold = cur["held_compliance"]
        if basis == "compliance_allow" and cur.get("kind") == "campaign_deposit" \
                and (op.get("receipts", hold["receipt_id"]) or {}).get("status") == "matched":
            # RTM-01: a held campaign deposit funds its campaign only when the hold is released on a current ALLOW;
            # AEGIS r10 R10-5: and only while its money is still there (not after the bank returned it)
            prof = op.get("profiles", cur.get("campaign_id") or "")
            if prof and prof["status"] == "approved":
                op.put("profiles", cur["campaign_id"], {**prof, "status": "funded"})
        b = op.get("breaks", hold["break_id"])
        if b is not None and b["status"] != "resolved":
            op.put("breaks", b["break_id"], {**b, "status": "resolved", "resolution": {"basis": basis, **detail},
                                             "resolved_at": iso(self._now())})
        hist = list(cur.get("held_compliance_history") or []) + [{**hold, "released_at": iso(self._now()),
                                                                  "basis": basis, **detail}]
        new = {k: v for k, v in cur.items() if k != "held_compliance"}
        if basis == "refund" and new.get("status") == "paid" and \
                M.D(new.get("refunded") or "0.00") >= M.D(new.get("total") or "0.00") > 0:
            # AEGIS r10 RTM-05: a held invoice refunded at Stripe stayed paid-held; Andre's release re-opens it
            new.update(status="issued", paid_at=None)
        op.put("invoices", invoice_id, {**new, "held_compliance_history": hist})
        self._restate(op, invoice_id)
        rc = op.get("receipts", hold["receipt_id"]) or {}
        if basis == "compliance_allow" and rc.get("status") == "matched" \
                and M.D((rc.get("stripe") or {}).get("refunded") or "0.00") == 0:
            # AEGIS r5 R5-1: a receipt only for money that is still the client's payment (none after any refund)
            self._client_receipt(op, hold["receipt_id"], new, hold["amount"], hold["value_date"], hold["method_label"])
        op.record(derived_id("hold", "release", invoice_id, hold["receipt_id"], hold["kind"]), "compliance_hold_released",
                  actor, invoice_id, {"invoice_id": invoice_id, "kind": hold["kind"], "basis": basis, **detail},
                  f"Payment hold released ({basis})")

    @staticmethod
    def _release_ground_ok(hold: dict, basis: str, body: dict) -> None:
        """AEGIS r5 C1: a hold grounded in sanctions is never refunded or released on an ALLOW: OFAC's blocking rules
        apply (report within 10 business days, 31 CFR 501.603 / 501.604), and only Andre's release recording the OFAC
        authorization or reference clears it. That ground is for sanctions holds only."""
        kind = body.get("ofac_document_kind")
        if hold.get("sanctions"):
            if basis not in OFAC_BASES:
                raise Conflict("this payment is held on SANCTIONS grounds: it is not refunded or released on an ALLOW; "
                               "it is reported to OFAC and released only with an OFAC document (basis "
                               "ofac_authorization, or ofac_rejected_return for a rejected payment returned to the "
                               "sender)")
            if not body.get("ofac_authorization_sha256") or not kind:
                raise Conflict("an OFAC release names the SHA-256 of the OFAC document (ofac_authorization_sha256) and "
                               "its kind (ofac_document_kind)")
            if basis == "ofac_authorization" and kind not in BLOCKED_EXIT_KINDS:
                raise Conflict("ofac_authorization takes a license, an unblocking report, a Compliance Release or a "
                               "delisting; a rejected-transaction report goes with ofac_rejected_return")
            if basis == "ofac_rejected_return":
                # AEGIS r8: the default for every sanctions hold is BLOCKED. A return is possible only when the ground
                # is a sanctioned place (never an OFAC list match) AND OFAC has said in writing to reject the funds
                if hold_ground(hold) != "place":
                    raise Conflict("this payment rests on an OFAC list match: it stays blocked; a rejected return is "
                                   "never allowed for a match (license, unblocking report, Compliance Release or "
                                   "delisting only)")
                if kind != "rejected_transaction_report":
                    raise Conflict("ofac_rejected_return takes the filed 501.604 rejected-transaction report "
                                   "(ofac_document_kind rejected_transaction_report)")
                if not body.get("ofac_guidance_sha256"):
                    raise Conflict("a rejected return needs OFAC's written guidance that the funds be rejected "
                                   "(ofac_guidance_sha256, document kind ofac_guidance); without it the payment "
                                   "stays blocked")
        elif basis in OFAC_BASES:
            raise Conflict(f"{basis} releases a sanctions hold only; this hold is not grounded in sanctions")

    def compliance_hold_status(self, invoice_id: str) -> dict:
        """AEGIS r9 R9-3 (Andre's token only): a hold's stored ground next to Compliance's answer NOW, read immediately
        before Andre refunds a rejected payment at Stripe (runbook step G). Read-only: the release, the hourly job and
        every outflow record an upgrade; this read only reports the ground the next of them would apply."""
        with self.lock:
            inv = self.db["invoices"].get(invoice_id)
            if inv is None:
                raise NotFound("no such invoice")
            hold = inv.get("held_compliance")
            client = inv["client_id"]
        out: dict = {"invoice_id": invoice_id, "held": bool(hold)}
        if not hold:
            out["rejected_return_possible"] = False
            return out
        stored = hold_ground(hold)
        act = self._activation(Gather(self, f"holdstatus|{invoice_id}|{iso(self._now())}", "andre", invoice_id),
                               client)
        if not act.available:
            now: dict = {"available": False}
            ground_now = stored
        else:
            live = act_ground(act)
            now = {"available": True, "allowed": bool(act.allowed), "sanctions_ground": live}
            ground_now = merge_ground(stored, live)
        out.update(kind=hold.get("kind"), sanctions_ground=stored, compliance_now=now, ground_now=ground_now,
                   rejected_return_possible=bool(now["available"] and ground_now == "place"))
        return out

    def compliance_hold_release(self, request_id: str, invoice_id: str, body: dict) -> dict:
        """AEGIS r4 R4-2: Andre releases a held payment, on one of two grounds only.
        - ``refund``: ``entry_id`` names an F7r refund entry of THIS payment's receipt, posted after the payment entry
          in the journal (journal order, never timestamps), and the refunds booked on the receipt cover the held
          amount. The client gets no receipt.
        - ``compliance_allow``: Compliance (38) answers a current ALLOW for the client now (read before the lock). The
          held-back client receipt is prepared (unless anything was refunded).
        - ``ofac_authorization``: a sanctions hold only, with the SHA-256 and kind of the OFAC document: a license, an
          unblocking report (FAQ 1196), a Compliance Release (501.806) or a delisting notice (AEGIS r5 C1, r6, r7).
        - ``ofac_rejected_return``: a sanctions hold whose payment was REJECTED, not blocked: it was returned to the
          sender (a refund proven as for ``refund``) and the 501.604 rejected-transaction report is hashed (AEGIS r7)."""
        basis = body["basis"]
        with self.lock:
            key, h, ent = self._idem("andre", request_id, f"compliance-hold/{invoice_id}",
                                     {"basis": basis, "entry_id": body.get("entry_id"),
                                      "ofac_authorization_sha256": body.get("ofac_authorization_sha256"),
                                      "ofac_document_kind": body.get("ofac_document_kind"),
                                      "ofac_guidance_sha256": body.get("ofac_guidance_sha256")})
            if ent:
                return ent["response"]
            inv = self.db["invoices"].get(invoice_id)
            if inv is None:
                raise NotFound("no such invoice")
            if not inv.get("held_compliance"):
                raise Conflict("this invoice has no Compliance hold")
            self._release_ground_ok(inv["held_compliance"], basis, body)
            client = inv["client_id"]
        g = Gather(self, f"holdrel|{request_id}", "andre", invoice_id)
        detail: dict = {}
        if basis == "ofac_rejected_return":
            # AEGIS r9 R9-3: the rejected exit asks Compliance at this moment too: a refusal that now rests on a
            # sanctions MATCH upgrades the hold (match wins) and is refused; no answer is refused (fail closed)
            act = self._activation(g, client)
            if not act.available:
                raise Refused("the hold stays: Compliance (38) cannot confirm the ground is still a place",
                              self._activation_reasons(act, full=True), ledger_event_ids=g.events)
            if act_ground(act) == "match":
                with self.lock:
                    if (self.db["invoices"][invoice_id].get("held_compliance") or {}).get("kind"):
                        op_u = Op(self, f"holdrel|{request_id}|match", "andre", invoice_id, g)
                        self._upgrade_to_sanctions(op_u, invoice_id, act.reasons[0] if act.reasons else "", "andre",
                                                   "match")
                        self._commit(op_u)
                raise Conflict("Compliance now says this refusal rests on a sanctions MATCH: the funds are blocked, "
                               "not rejected (the hold is now a match)")
        if basis == "refund":
            # AEGIS r6 N2: a refund release asks Compliance first: if the refusal now rests on sanctions, the hold is
            # upgraded and the release refused; if Compliance cannot answer, refused (fail closed)
            act = self._activation(g, client)
            if not act.available:
                raise Refused("the hold stays: Compliance (38) cannot confirm the refusal is not sanctions-grounded",
                              self._activation_reasons(act, full=True), ledger_event_ids=g.events)
            if act.sanctions:
                with self.lock:
                    if (self.db["invoices"][invoice_id].get("held_compliance") or {}).get("kind"):
                        op_u = Op(self, f"holdrel|{request_id}|sanctions", "andre", invoice_id, g)
                        self._upgrade_to_sanctions(op_u, invoice_id, act.reasons[0] if act.reasons else "", "andre",
                                                   act_ground(act))
                        self._commit(op_u)
                raise Conflict("Compliance now says this refusal rests on SANCTIONS: the payment is not refunded; it "
                               "is reported to OFAC (the hold is now a sanctions hold)")
        if basis == "compliance_allow":
            act = self._activation(g, client)
            reasons = self._activation_reasons(act, full=True)
            if reasons:
                raise Refused("the hold stays: Compliance does not currently ALLOW this client", reasons,
                              ledger_event_ids=g.events)
            detail = {"ruling_id": act.ruling_id}
        with self.lock:
            inv = self.db["invoices"][invoice_id]
            hold = inv.get("held_compliance")
            if not hold:
                raise Conflict("this invoice has no Compliance hold")
            self._release_ground_ok(hold, basis, body)
            if basis == "ofac_authorization":
                detail = {"ofac_authorization_sha256": body["ofac_authorization_sha256"],
                          "ofac_document_kind": body["ofac_document_kind"]}
            if basis in ("refund", "ofac_rejected_return"):
                # AEGIS r7: a rejected payment returned to the sender is proven like a refund (an F7r of THIS payment,
                # after it, covering it), plus the hash of the filed 501.604 report
                eid = body.get("entry_id")
                if not eid:
                    raise Conflict("this release names the refund's journal entry (entry_id): refund the payment to "
                                   "the sender at Stripe first")
                order = {e["entry_id"]: i for i, e in enumerate(self.entries)}
                e = self.entries_by_id.get(eid)
                rc = self.db["receipts"].get(hold["receipt_id"]) or {}
                if not rc or not self._gave_back(e, rc, basis):
                    raise Conflict("entry_id is not a Stripe refund (F7r), a bank return (F11x) or Andre's own entry of "
                                   "money paid back (FH) of this held payment")
                if order.get(eid, -1) <= order.get(hold["payment_entry_id"], 10 ** 12):
                    raise Conflict("the refund entry is not after the payment entry in the journal")
                refunded = self._gone_of(rc)
                if refunded < M.D(hold["amount"]):
                    raise Conflict(f"refunds booked ({M.fmt(refunded)}) do not cover the held amount ({hold['amount']})")
                detail = {"entry_id": eid, "refunded": M.fmt(refunded)}
                if basis == "ofac_rejected_return":
                    detail.update(returned_to_sender=True, ofac_authorization_sha256=body["ofac_authorization_sha256"],
                                  ofac_document_kind=body["ofac_document_kind"],
                                  ofac_guidance_sha256=body["ofac_guidance_sha256"],
                                  documents=[{"kind": "rejected_transaction_report",
                                              "sha256": body["ofac_authorization_sha256"]},
                                             {"kind": "ofac_guidance", "sha256": body["ofac_guidance_sha256"]}])
            op = Op(self, f"holdrel|{request_id}", "andre", invoice_id, g)
            self._release_compliance_hold(op, invoice_id, basis, detail, "andre")
            resp = self._idem_add(op, key, h, {"invoice_id": invoice_id, "released": True, "basis": basis, **detail,
                                               "ledger_event_ids": op.events})
            self._commit(op)
            return resp

    def _compliance_break(self, op: Op, leg: str, inv: dict, rct: str, amount: str, note: str) -> str:
        bid = rid("brk", leg, rct)
        if bid not in self.db["breaks"]:
            op.put("breaks", bid, {"break_id": bid, "leg": leg, "subject": f"zbm:invoice:{inv['invoice_id']}",
                                   "difference": amount, "opened_at": iso(self._now()),
                                   "opened_on": self._today_la().isoformat(), "owner": "andre",
                                   "explanation_code": "unknown", "status": "open", "receipt_id": rct,
                                   "resolution": None, "note": note[:200]})
            op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                      {"break_id": bid, "leg": leg, "difference": amount}, f"Break opened: {note}"[:200])
        return bid

    def _stripe_payment(self, op: Op, p: StripePayment) -> str:
        if not p.found:
            return "unknown_payment"
        if p.status == "succeeded" and not p.charge:
            raise Unavailable("Stripe shows a succeeded payment without its charge; retried later")
        rct = rid("rct", "stripe", p.payment_intent)
        rc = op.get("receipts", rct)
        if p.charge_status == "failed" and rc is not None:
            said = self._stripe_payment_failed(op, rc, p)
            return self._stripe_refund(op, rct, p) or said       # one that was refunded too, in whichever order we hear it
        # it came in and was taken back before Finance heard of either: both happened, both are booked (K1)
        came_and_went = p.charge_status == "failed" and p.balance_txn is not None and p.failure_txn is not None
        if (p.status != "succeeded" or p.charge_status != "succeeded") and not came_and_went:
            if p.status in ("requires_payment_method", "canceled") and rc is None:
                # AEGIS N6: a completed page whose payment failed (a bank debit) is over: nobody can pay on it again
                for sid in list(self.db["stripe_sessions"]):
                    page = op.get("stripe_sessions", sid)
                    if page["status"] == "complete" and page.get("payment_intent") == p.payment_intent:
                        op.put("stripe_sessions", sid, {**page, "status": "payment_failed"})
            return f"payment_{p.status}"
        if rc is not None:
            # sweep X-6: a refund made at Stripe (``charge.refunded``) is booked from the charge's amount_refunded
            return self._stripe_refund(op, rct, p) or "payment_already_booked"
        if p.currency is not None and p.currency != "usd":
            # RTM-03: presented in another currency (Adaptive Pricing is pinned off, so this should not happen): never
            # applied to the invoice and never a retry loop: booked as unapplied cash when Stripe's balance
            # transaction is readable, a break for Andre either way
            return self._stripe_currency_mismatch(op, rct, p)
        if p.balance_txn is None or p.gross is None or p.fee is None:
            # succeeded but Stripe has not exposed its balance transaction yet: let Stripe send the event again
            raise Unavailable("the payment's Stripe balance transaction is not readable yet; retried later")
        gross, fee = M.D(p.gross), M.D(p.fee)
        if gross <= 0:
            raise Invalid("Stripe reported a payment of zero or less")
        inv = op.get("invoices", p.invoice_id) if p.invoice_id else None
        belongs = getattr(op, "belongs", None) or {"page": None, "names": p.invoice_id, "nobodys": False}
        page = op.get("stripe_sessions", belongs["page"]) if belongs["page"] else None
        if page is not None and not page.get("payment_intent"):       # his page's own event was late or lost
            op.put("stripe_sessions", page["session_id"], {**page, "status": "complete", "payment_intent": p.payment_intent})
        # the metadata only checks: another invoice of ours named there means that somebody has to look (K7)
        conflict = page is not None and belongs["names"] not in (None, page["invoice_id"]) \
            and belongs["names"] in self.db["invoices"]
        ok = not conflict and not belongs["nobodys"] and gross == M.D(p.amount_received) and self._stripe_invoice_ok(op, inv, p, gross)
        src = self._dated({"kind": "receipt", "id": rct}, p.on)
        value_date = self._today_la().isoformat()
        if ok:
            e = self._post(op, "zbm", [J.dr("1060", gross), J.cr("1100", gross, f"client:{inv['client_id']}")],
                           "F13", src, f"F13|{p.payment_intent}", actor=ACTOR)
            op.put("invoices", inv["invoice_id"], {**inv, "status": "paid", "paid_at": iso(self._now())})
            if inv["kind"] == I2.MEDIA_KIND:
                self._media_prepaid(op, inv, rct, value_date, M.fmt(gross))
                if any(M.D(d["held"]) > 0 for d in self._about("stripe_disputes", [("payment", p.payment_intent)])):
                    buy = op.get("media_buys", inv["media_buy_id"])
                    if buy is not None:
                        op.put("media_buys", buy["buy_id"], {**buy, "payment_disputed": True})
            status = "matched"
        else:
            e = self._post(op, "zbm", [J.dr("1060", gross), J.cr("2070", gross)], "F13", src,
                           f"F13u|{p.payment_intent}", actor=ACTOR)
            self._unapplied_break(op, rct, gross, "no issued invoice of that amount and method was paid through a "
                                                  "Finance checkout")
            status = "unapplied"
        fee_entry = None
        if fee > 0:
            fee_entry = self._post(op, "zbm", [J.dr("5020", fee), J.cr("1060", fee)], "F13f", src,
                                   f"F13f|{p.payment_intent}", actor=ACTOR)
        elif fee < 0:
            fee_entry = self._post(op, "zbm", [J.dr("1060", -fee), J.cr("5020", -fee)], "F13f", src,
                                   f"F13f|{p.payment_intent}", actor=ACTOR)
        method = "stripe_card" if p.method == "card" else "stripe_ach" if p.method == "us_bank_account" \
            else "stripe_other"
        op.put("receipts", rct, {"receipt_id": rct, "invoice_id": inv["invoice_id"] if ok else None, "entity": "zbm",
                                 "amount": M.fmt(gross), "method": method, "bank_txn_ref_sha256": None,
                                 "into_account": "1060", "value_date": value_date, "matched_at": iso(self._now()),
                                 "status": status, "entry_id": e["entry_id"],
                                 "stripe": {"payment_intent": p.payment_intent, "charge": p.charge,
                                            "balance_txn": p.balance_txn, "fee": M.sfmt(fee),
                                            "names_invoice_id": belongs["names"],
                                            # exactly the price and in a way the invoice allows: a fact, whoever paid first
                                            "allowed": not conflict and not belongs["nobodys"] and
                                            gross == M.D(p.amount_received) and self._stripe_invoice_ok(op, inv and {
                                                **inv, "status": "issued"}, p, gross),
                                            "fee_entry_id": fee_entry["entry_id"] if fee_entry else None}})
        op.record(derived_id("rct", rct), "receipt_matched" if ok else "receipt_unapplied", ACTOR, rct,
                  {"receipt_id": rct, "entity": "zbm", "account": "1060", "amount": M.fmt(gross),
                   "invoice_id": inv["invoice_id"] if ok else None, "fee": M.sfmt(fee)},
                  f"Stripe payment {status}: {M.fmt(gross)} (fee {M.sfmt(fee)})")
        if not ok and inv is not None and getattr(op, "compliance_check", None):
            # AEGIS r10 R10-4: unapplied money that names a client Compliance does not ALLOW is held, never plain cash
            status = self._hold_unapplied(op, rct, inv, op.compliance_check, M.fmt(gross), value_date,
                                          METHOD_LABEL.get(p.method, "Stripe"))
        if ok:
            for s in self._invoice_pages(inv["invoice_id"]):
                if s["status"] == "open":
                    op.put("stripe_sessions", s["session_id"], {**op.get("stripe_sessions", s["session_id"]),
                                                                "status": "invoice_paid"})
            check = getattr(op, "compliance_check", None)
            if check:
                # AEGIS r3 N-9, r4 R4-1: the money is booked as received (truthfully), but nothing follows from it
                # while Compliance does not currently ALLOW the client (refused) or could not say (unverified): the
                # invoice is held, no client receipt goes out, a media buy's vendor is not paid, the invoice status
                # SEO reads says held. Released only by compliance_hold_release (a refund, or a fresh ALLOW).
                kind, why, sanctions = check
                self._open_compliance_hold(op, inv["invoice_id"], kind, why, rct, M.fmt(gross), e["entry_id"],
                                           METHOD_LABEL.get(p.method, "Stripe"), value_date, sanctions=sanctions)
                status = f"matched_held_{'compliance' if kind == 'refused' else 'unverified'}"
            else:
                self._client_receipt(op, rct, inv, M.fmt(gross), value_date, METHOD_LABEL.get(p.method, "Stripe"))
        self._restate_payment(op, rct)
        if came_and_went:
            status = self._stripe_payment_failed(op, op.get("receipts", rct), p)
        return self._stripe_refund(op, rct, p) or status

    def _stripe_currency_mismatch(self, op: Op, rct: str, p: StripePayment) -> str:
        bid = rid("brk", "stripe_currency_mismatch", p.payment_intent)
        note = f"Stripe payment {p.payment_intent} is in {str(p.currency)[:8]}, not USD: not applied to any invoice"
        status = "currency_mismatch_break"
        if p.balance_txn is not None and p.gross is not None and p.fee is not None and M.D(p.gross) > 0:
            gross, fee = M.D(p.gross), M.D(p.fee)
            src = self._dated({"kind": "receipt", "id": rct}, p.on)
            e = self._post(op, "zbm", [J.dr("1060", gross), J.cr("2070", gross)], "F13", src,
                           f"F13u|{p.payment_intent}", actor=ACTOR)
            if fee > 0:
                self._post(op, "zbm", [J.dr("5020", fee), J.cr("1060", fee)], "F13f", src, f"F13f|{p.payment_intent}",
                           actor=ACTOR)
            op.put("receipts", rct, {"receipt_id": rct, "invoice_id": None, "entity": "zbm", "amount": M.fmt(gross),
                                     "method": "stripe_other", "bank_txn_ref_sha256": None, "into_account": "1060",
                                     "value_date": self._today_la().isoformat(), "matched_at": iso(self._now()),
                                     "status": "unapplied", "entry_id": e["entry_id"],
                                     "stripe": {"payment_intent": p.payment_intent, "charge": p.charge,
                                                "balance_txn": p.balance_txn, "fee": M.sfmt(fee),
                                            "names_invoice_id": p.invoice_id,
                                                "currency": p.currency}})
            note += f"; booked as unapplied cash ({M.fmt(gross)} USD settled)"
            status = "unapplied_currency_mismatch"
            inv = op.get("invoices", p.invoice_id) if p.invoice_id else None
            if inv is not None and getattr(op, "compliance_check", None):         # AEGIS r10 R10-4
                status = self._hold_unapplied(op, rct, inv, op.compliance_check, M.fmt(gross),
                                              self._today_la().isoformat(), "Stripe")
        else:
            note += "; its USD settlement is not readable: nothing booked, book it by hand"
        if op.get("breaks", bid) is None:
            op.put("breaks", bid, {"break_id": bid, "leg": "stripe_currency_mismatch", "subject": "zbm:1060",
                                   "difference": p.amount_received or "0.00", "opened_at": iso(self._now()),
                                   "opened_on": self._today_la().isoformat(), "owner": "andre",
                                   "explanation_code": "unknown", "status": "open", "receipt_id": rct,
                                   "resolution": None, "note": note[:200]})
            op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                      {"break_id": bid, "leg": "stripe_currency_mismatch"}, f"Break opened: {note}"[:200])
        return status

    def _refunds_booked(self, rct: str) -> tuple[list, Decimal]:
        """(the journal's refund entries of a payment, what they moved on the Stripe balance)"""
        old = [e for e in self._entries_by_source().get(rct, ()) if e["memo_code"] == "F7r"
               or e["memo_code"] == "FH" and e["source"]["kind"] in ("hand", "hand_refund")]
        return old, M.total(M.D(ln["debit"]) - M.D(ln["credit"]) for e in old for ln in e["lines"]
                            if ln["account"] == "1060")

    def _refund_moves(self, rct: str, rc: dict, refunds: StripeRefunds, total: Decimal) -> tuple[list, bool, bool]:
        """(movements not posted yet as (transaction id, signed amount), whether a refund is still pending, whether what
        was posted before refunds were read one by one can be matched). Each refund is up to two movements: the money
        that left and, when it failed, the money that came back; each under its own Stripe transaction (M3)."""
        moves, pending = [], False
        for r in refunds.items:
            waiting = r["status"] in ("pending", "requires_action")
            if r["txn_id"] is None:
                if waiting:
                    pending = True
                elif r["status"] == "succeeded":
                    raise Unavailable("a refund's Stripe balance transaction is not readable yet; retried later")
                continue                              # canceled, or failed before any money moved: no movement
            moves.append((r["txn_id"], M.D(r["txn_amount"])))
            if r["failure_txn_id"] is not None:
                moves.append((r["failure_txn_id"], M.D(r["failure_amount"])))
            elif waiting or r["status"] in ("failed", "canceled"):
                pending = True                        # its money is out, or not back yet
        # P45: whether Stripe lowers the charge's sum again when a refund fails is not relied on: the refunds themselves,
        # one by one, are what happened; they must only explain the sum
        if M.total(M.D(r["amount"]) for r in refunds.items) < total:
            raise Unavailable("Stripe's refunds and the charge's refunded total do not agree yet; retried later")
        st = rc.get("stripe") or {}
        if "refund_txns" in st:
            known = set(st["refund_txns"])
        else:
            # before this change a refund was posted by its running total: find the oldest movements it covers
            old, booked = self._refunds_booked(rct)
            fits = [n for n in range(len(moves) + 1) if M.total(a for _, a in moves[:n]) == booked]
            if len(moves) in fits or len(old) in fits:
                fits = [len(moves) if len(moves) in fits else len(old)]
            if len(fits) != 1:
                return [], pending, False
            known = {t for t, _ in moves[:fits[0]]}
        known |= {t for t, _ in moves if self._movement(t)}          # also one Andre booked by hand (FH)
        return [(t, a) for t, a in moves if t not in known], pending, True

    def _stripe_refund(self, op: Op, rct: str, p: StripePayment) -> Optional[str]:
        """Sweep X-6: money refunded at Stripe (the Dashboard, or any refund Finance did not make) left the Stripe
        balance. Every movement of every refund is posted once (F7r, keyed by its own Stripe transaction)."""
        rc = op.get("receipts", rct)
        if p.amount_refunded is None or rc is None:
            return None
        total, refunds, st = M.D(p.amount_refunded), getattr(op, "refunds", None), rc.get("stripe") or {}
        if refunds is None:
            if total == M.D(st.get("refunded") or "0.00"):
                return None
            raise Unavailable("the payment's refunds were not read; retried later")
        moves, pending, matched = self._refund_moves(rct, rc, refunds, total)
        out_now = -M.total(M.D(x) for r in refunds.items for x in (r["txn_amount"], r["failure_amount"]) if x)
        if not matched:
            op.put("receipts", rct, {**rc, "stripe": {**st, "refund_unmatched": True}})
            return "refund_unmatched"
        if "refund_txns" not in st and moves:
            # an old record's running total can say more than was ever posted: the journal is what counts
            op.put("receipts", rct, {**rc, "stripe": {**st, "refunded": M.fmt(-self._refunds_booked(rct)[1])}})
        said = None
        for txn, amount in moves:
            rc = op.get("receipts", rct)
            done = M.D((rc.get("stripe") or {}).get("refunded") or "0.00")
            said = self._refund_out(op, rct, p, done - amount, txn) if amount < 0 else \
                self._refund_back(op, rct, rc, p, done - amount, done, txn)
        rc = op.get("receipts", rct)
        st = dict(rc.get("stripe") or {})
        posted = {t for t, _ in moves} if said != "refund_reversal_break" else {t for t, a in moves if a < 0}
        txns = sorted({x for r in refunds.items for x in (r["txn_id"], r["failure_txn_id"]) if x} -
                      ({t for t, _ in moves} - posted))
        if txns or pending or st.get("refund_pending"):
            new = {k: v for k, v in st.items() if k != "refund_unmatched"}
            new.update(refund_txns=txns, refund_pending=pending)
            if said != "refund_reversal_break":
                new["refunded"] = M.fmt(out_now)
            if new != st:
                op.put("receipts", rct, {**rc, "stripe": new})
        self._restate_payment(op, rct)
        return said

    def _refund_out(self, op: Op, rct: str, p: StripePayment, total: Decimal, txn: str) -> str:
        """One refund's money left the Stripe balance; ``total`` is what is refunded on the payment after it. Like a lost
        dispute the client owes it again until Andre settles it (a break tells him). Any refund on a media prepayment
        blocks vendor payments on that buy."""
        rc = op.get("receipts", rct)
        done = M.D((rc.get("stripe") or {}).get("refunded") or "0.00")
        if total > M.D(rc["amount"]):
            raise Invalid("Stripe reported a refund above the payment")
        if rc["status"] not in ("matched", "partially_refunded", "unapplied", "refunded", "charged_back", "returned"):
            raise Invalid(f"Stripe reported a refund on a payment Finance holds as {rc['status']}")
        delta = M.q(total - done)
        inv = op.get("invoices", rc["invoice_id"]) if rc.get("invoice_id") else None
        full = total == M.D(rc["amount"])
        # AEGIS 5a56a3a L2: every receipt state ends in a booked, correct status (the money left the Stripe balance
        # whatever Finance thought of the payment; a refusal here would leave 1060 overstated for good):
        #   matched / partially_refunded -> Dr 1100 A/R[client]; ``partially_refunded`` or, in full, ``refunded``
        #   unapplied                    -> Dr 2070; stays ``unapplied`` while unapplied cash remains, ``refunded``
        #                                   once it is all refunded
        #   charged_back / returned      -> the payment was already taken back (F7l, F13x): a refund on top is the
        #                                   client's over-recovery, Dr 1100 A/R[client]; the status stays, the
        #                                   break names it for Andre
        # (K1: the account follows from whose payment it is, not from the status; ``_restate`` settles the sum)
        prior = rc["status"]
        reversed_before = prior in ("charged_back", "returned")
        matched = prior in ("matched", "partially_refunded", "refunded") and inv is not None
        debit = J.dr("1100", delta, f"client:{inv['client_id']}") if inv is not None else J.dr("2070", delta)
        e = self._post(op, "zbm", [debit, J.cr("1060", delta)], "F7r", self._dated(
            {"kind": "stripe_refund", "id": rct}, self._refund_day(op, txn)),
                       f"F7r|{txn}", actor=ACTOR, fact=True)
        st = dict(rc.get("stripe") or {})
        st.update(refunded=M.fmt(total), refund_entry_ids=list(st.get("refund_entry_ids") or []) + [e["entry_id"]])
        # AEGIS f751017 L-N1, the other order: a partly lost dispute first, then a refund of the rest
        charged = self._charged_back_total(rc) if matched else M.ZERO
        self._over_recovery_break(op, rct, rc, total, self._charged_back_total(rc))
        net_reversed = matched and charged > 0 and total + charged == M.D(rc["amount"])
        if reversed_before:
            status = prior
        elif net_reversed:
            status = "charged_back"
        elif full:
            status = "refunded"
        else:
            status = "partially_refunded" if matched else "unapplied"
        op.put("receipts", rct, {**rc, "stripe": st, "status": status})
        if matched and prior != "refunded":
            # the client receipt states the full amount paid: no longer true after any refund (never sent; one
            # already sent is marked withdrawn_after_send)
            self._withdraw_client_receipt(op, rct)
        held = ((inv or {}).get("held_compliance") if inv is not None else None) or rc.get("held_compliance")
        if held:
            # RTM-05 / AEGIS r9 R9-2: a refund of a HELD payment marks the hold's own break for Andre (loud and OFAC-
            # relevant on a sanctions ground: blocked property just left the Stripe balance). The hold stays either
            # way, and the booking below is the same for every hold, so nothing a non-Andre reader sees differs
            self._held_refund_mark(op, inv or {"invoice_id": held.get("attributed_invoice_id")}, held, rct, delta,
                                   total)
        if matched and inv["status"] == "paid":
            if (full or net_reversed) and inv.get("held_compliance"):
                # AEGIS r10 RTM-05: a held invoice is never silently re-opened by a refund: it stays paid-held (the
                # hold's break and Andre's push say what happened); Andre's release on the refund re-opens it
                op.put("invoices", inv["invoice_id"], {**inv, "refunded": M.fmt(total)})
                if inv["kind"] == I2.MEDIA_KIND:
                    self._media_unpaid(op, inv, rct, "the client was refunded at Stripe", break_key=f"refund:{rct}")
            elif (full or net_reversed) and inv["kind"] == I2.MEDIA_KIND:      # any other invoice: ``_restate``
                op.put("invoices", inv["invoice_id"], {**inv, "status": "issued", "paid_at": None,
                                                       "refunded": M.fmt(total)})
                if inv["kind"] == I2.MEDIA_KIND:
                    self._media_unpaid(op, inv, rct, "the client was refunded at Stripe", break_key=f"refund:{rct}")
            else:
                op.put("invoices", inv["invoice_id"], {**inv, "refunded": M.fmt(total)})
        elif reversed_before and inv is not None:
            op.put("invoices", inv["invoice_id"], {**inv, "refunded": M.fmt(total)})
        if inv is not None and inv["kind"] == I2.MEDIA_KIND:
            buy = op.get("media_buys", inv["media_buy_id"])
            if buy is not None:
                op.put("media_buys", buy["buy_id"], {**buy, "payment_refunded": True})
        bid = rid("brk", "stripe_refund", rct, M.fmt(total))
        if op.get("breaks", bid) is not None:
            bid = rid("brk", "stripe_refund", rct, txn)      # the same total once more, after a refund that failed
        if op.get("breaks", bid) is None:
            extra = {}
            if held:
                # AEGIS r10 RTM-08c: the refund's own break says it too (Andre's token only: non-Andre views drop a
                # stripe_refund break's note and severity)
                g = hold_ground(held)
                extra = {"note": self.HELD_REFUND_NOTE[g or False][:200], "severity": "high" if g else "normal"}
            op.put("breaks", bid, {"break_id": bid, "leg": "stripe_refund", "subject": f"zbm:1060:{rct}"[:160],
                                   "difference": M.fmt(delta), "opened_at": iso(self._now()),
                                   "opened_on": self._today_la().isoformat(), "owner": "andre",
                                   "explanation_code": "unknown", "status": "open", "receipt_id": rct,
                                   "resolution": None, **extra})
            op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                      {"break_id": bid, "leg": "stripe_refund", "difference": M.fmt(delta)},
                      f"Break opened: {M.fmt(delta)} refunded at Stripe outside Finance")
        op.record(derived_id("rfds", rct, M.fmt(total)), "stripe_refund_booked", ACTOR, rct,
                  {"receipt_id": rct, "amount": M.fmt(delta), "refunded_total": M.fmt(total), "entry_id": e["entry_id"],
                   "invoice_id": inv["invoice_id"] if inv else None},
                  f"Stripe refund booked: {M.fmt(delta)} (total refunded {M.fmt(total)})")
        return "refund_booked_held" if held else "refund_booked"   # neutral: the same for every kind of hold

    HELD_REFUND_NOTE = {
        False: "the held payment was refunded at Stripe: release the hold with basis refund and the refund's entry",
        "place": "OFAC-HELD REFUND: a payment held on SANCTIONS grounds was refunded at Stripe (blocked property left "
                 "the account): Andre reports it to OFAC (rejected-transaction path, runbook step G), tells Stripe",
        "match": "OFAC-HELD REFUND: a payment held on SANCTIONS grounds was refunded at Stripe (blocked property left "
                 "the account): Andre reports it to OFAC (rejected-transaction path, runbook step G), tells Stripe"}
    # AEGIS r10 RTM-05: the bank path (an ACH return of a held deposit) and a refund that later failed at Stripe
    HELD_RETURN_NOTE = {
        False: "the held payment was returned by the bank: the hold stays until Andre releases it",
        "place": "OFAC-HELD RETURN: a payment held on SANCTIONS grounds was returned by the bank (blocked property "
                 "left the account): Andre reports it to OFAC (rejected-transaction path, runbook step G)",
        "match": "OFAC-HELD RETURN: a payment held on SANCTIONS grounds was returned by the bank (blocked property "
                 "left the account): Andre reports it to OFAC (rejected-transaction path, runbook step G)"}
    HELD_REVERSED_NOTE = {
        False: "the refund of the held payment failed at Stripe: the money is back in the Stripe balance; the hold "
               "stays",
        "place": "OFAC-RELEVANT: the refund of a payment held on SANCTIONS grounds failed at Stripe: the money is back "
                 "in the Stripe balance and blocked again; say so in the OFAC report (runbook step G)",
        "match": "OFAC-RELEVANT: the refund of a payment held on SANCTIONS grounds failed at Stripe: the money is back "
                 "in the Stripe balance and blocked again; say so in the OFAC report (runbook step G)"}

    def _held_refund_mark(self, op: Op, inv: dict, held: dict, rct: str, delta: Decimal, total: Decimal,
                          notes: Optional[dict] = None, how: str = "refunded at Stripe") -> None:
        ground = hold_ground(held)
        notes = notes or self.HELD_REFUND_NOTE
        b = op.get("breaks", held.get("break_id") or "")
        if b is not None:
            # AEGIS r11 R11-4: the durable founder alert is this open, high-severity Compliance break (the ADR 0027
            # dispatcher reads it); no in-process push is relied on
            op.put("breaks", b["break_id"], {**b, "severity": "high", "note": notes[ground or False][:200]})
        op.record(derived_id("hold", "refund", inv["invoice_id"], rct, M.fmt(total)),
                  "compliance_hold_sanctions_refunded" if ground else "compliance_hold_refunded", ACTOR,
                  inv["invoice_id"], {"invoice_id": inv["invoice_id"], "kind": held.get("kind"), "receipt_id": rct,
                                      "amount": M.fmt(delta), "break_id": held.get("break_id")},
                  "A held payment was refunded at Stripe")

    def _refund_back(self, op: Op, rct: str, rc: dict, p: StripePayment, total: Decimal, done: Decimal,
                     txn: str) -> str:
        """RTM-02: a refund failed (an ACH refund returned) and its money is back in the Stripe balance. It is booked back
        under its own transaction (F7r, Dr 1060 against the account the refund debited), the receipt and invoice return
        to their state for that total, and a break tells Andre."""
        delta = M.q(done - total)
        inv = op.get("invoices", rc["invoice_id"]) if rc.get("invoice_id") else None
        prior = rc["status"]
        bid = rid("brk", "stripe_refund_reversed", rct, M.fmt(total))
        if op.get("breaks", bid) is not None and not (inv is not None and inv["kind"] == I2.MEDIA_KIND):
            bid = rid("brk", "stripe_refund_reversed", rct, txn)
        note = f"a refund of {M.fmt(delta)} failed at Stripe: the money is back in the Stripe balance"
        simple = prior in ("refunded", "partially_refunded", "unapplied", "charged_back", "returned") and total >= 0 \
            and not (inv is not None and inv["kind"] == I2.MEDIA_KIND)
        if simple:
            credit = J.cr("1100", delta, f"client:{inv['client_id']}") if inv is not None else J.cr("2070", delta)
            e = self._post(op, "zbm", [J.dr("1060", delta), credit], "F7r",
                           self._dated({"kind": "stripe_refund_reversal", "id": rct}, self._refund_day(op, txn)), f"F7r|{txn}",
                           actor=ACTOR, fact=True)
            st = dict(rc.get("stripe") or {})
            st.update(refunded=M.fmt(total),
                      refund_reversal_entry_ids=list(st.get("refund_reversal_entry_ids") or []) + [e["entry_id"]])
            if inv is None:
                status = "unapplied"
            elif prior in ("charged_back", "returned"):
                status = prior
            else:
                status = "matched" if total == 0 else "partially_refunded"
            op.put("receipts", rct, {**rc, "stripe": st, "status": status})
            if inv is not None:
                op.put("invoices", inv["invoice_id"], {**inv, "refunded": M.fmt(total)})
            hold = ((inv or {}).get("held_compliance") if inv is not None else None) or rc.get("held_compliance")
            hb = op.get("breaks", (hold or {}).get("break_id") or "")
            if hb is not None:
                # AEGIS r10 RTM-05: the money is back, so the hold's note no longer says it left the account
                op.put("breaks", hb["break_id"], {**hb, "note": self.HELD_REVERSED_NOTE[hold_ground(hold) or False]})
            outcome = "refund_reversed"
        else:
            note = f"{note}; Finance could not book it back by itself (receipt {prior}): book it by hand"
            outcome = "refund_reversal_break"
        if op.get("breaks", bid) is None:
            op.put("breaks", bid, {"break_id": bid, "leg": "stripe_refund_reversed", "subject": f"zbm:1060:{rct}"[:160],
                                   "difference": M.fmt(delta), "opened_at": iso(self._now()),
                                   "opened_on": self._today_la().isoformat(), "owner": "andre",
                                   "explanation_code": "unknown", "status": "open", "receipt_id": rct,
                                   "resolution": None, "note": note[:200]})
            op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                      {"break_id": bid, "leg": "stripe_refund_reversed", "difference": M.fmt(delta)},
                      f"Break opened: {note}"[:200])
        return outcome

    def _charged_back_total(self, rc: dict) -> Decimal:
        """What lost disputes took back on THIS payment (M1: never another payment's figure from the invoice). Receipts
        before c0869c4 do not carry it: then the journal's lost disputes of this payment do."""
        v = (rc.get("stripe") or {}).get("charged_back")
        if v is not None:
            return M.D(v)
        return M.total(M.D(ln["debit"]) for e in self._payment_entries(rc) if e["memo_code"] == "F7l"
                       for ln in e["lines"])

    def _over_recovery_break(self, op: Op, rct: str, rc: dict, refunded: Decimal, charged: Decimal) -> None:
        """AEGIS c0869c4 L-N2: refunds plus lost chargebacks above the payment -- the client got more back than it
        paid. Booked as Stripe reports it (the money left the balance), and a break tells Andre (once per total)."""
        over = M.q(refunded + charged - M.D(rc["amount"]))
        if over <= 0:
            return
        bid = rid("brk", "over_recovery", rct, M.fmt(refunded), M.fmt(charged))
        if op.get("breaks", bid) is not None:
            return
        op.put("breaks", bid, {"break_id": bid, "leg": "stripe_over_recovery", "subject": f"zbm:1060:{rct}"[:160],
                               "difference": M.fmt(over), "opened_at": iso(self._now()),
                               "opened_on": self._today_la().isoformat(), "owner": "andre",
                               "explanation_code": "unknown", "status": "open", "receipt_id": rct,
                               "resolution": None, "refunded": M.fmt(refunded), "charged_back": M.fmt(charged)})
        op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                  {"break_id": bid, "leg": "stripe_over_recovery", "difference": M.fmt(over)},
                  f"Break opened: refunded plus charged back exceeds the payment by {M.fmt(over)}")

    @staticmethod
    def _dated(src: dict, on: Optional[str]) -> dict:
        """The source of an entry with the day its movement happened, when that is known."""
        return {**src, "on": on} if on else {k: v for k, v in src.items() if k != "on"}

    @staticmethod
    def _refund_day(op: Op, txn: str) -> Optional[str]:
        items = getattr(op, "refunds", None).items if getattr(op, "refunds", None) else ()
        return next((r.get("txn_on") if r["txn_id"] == txn else r.get("failure_on") for r in items
                     if txn in (r["txn_id"], r["failure_txn_id"])), None)

    def _entry_of(self, op: Op, key: str) -> Optional[dict]:
        return self._find_entry(op, "zbm", key)

    def _stripe_payment_failed(self, op: Op, rc: dict, p: StripePayment) -> str:
        """A payment Finance booked as succeeded failed afterwards (an ACH debit can): the money left the Stripe
        balance; the client owes the invoice again."""
        ref, src = p.failure_txn, self._dated({"kind": "receipt_return", "id": rc["receipt_id"]}, p.failure_on)
        ff = M.D(p.failure_fee) if p.failure_fee is not None else M.ZERO
        if ref is None or p.failure_amount is None:
            # P32: no movement without its own identity: "failed" alone does not say that money went back
            if rc["status"] == "returned":
                return "payment_failure_already_booked"
            raise Unavailable("Stripe shows no transaction for this failure yet; retried later")
        if self._movement(ref, op) is not None:       # booked, by whomever; the fee may be missing (Andre was first)
            if self._entry_of(op, f"FH|{ref}"):
                self._fee_beside(op, ref, "failure", ff, src)
            return "payment_failure_already_booked"
        amt = -M.D(p.failure_amount)
        if amt <= 0:
            raise Invalid("Stripe reported a payment failure that took no money back")
        inv = op.get("invoices", rc["invoice_id"]) if rc.get("invoice_id") else None
        live = rc["status"] in ("matched", "partially_refunded")      # AEGIS 5a56a3a L2: still the client's payment
        # whose it is decides the account, not what was taken back before (P1); ``_restate`` puts the sum right
        debit = J.dr("1100", amt, f"client:{inv['client_id']}") if inv else J.dr("2070", amt)
        e = self._post(op, "zbm", [debit, J.cr("1060", amt)], "F13x", src, f"F13x|{ref}", actor=ACTOR, fact=True)
        self._fee_beside(op, ref, "failure", ff, src)
        op.put("receipts", rc["receipt_id"], {**rc, "status": "returned", "returned": {
            "cause": "stripe_payment_failed", "failure_txn": p.failure_txn, "entry_id": e["entry_id"],
            "at": iso(self._now())}})
        exposed = M.ZERO
        if inv and live and inv["status"] == "paid":
            if inv["kind"] == I2.MEDIA_KIND:
                op.put("invoices", inv["invoice_id"], {**inv, "status": "issued", "paid_at": None})
            self._withdraw_client_receipt(op, rc["receipt_id"])
            if inv["kind"] == I2.MEDIA_KIND:
                exposed = self._media_unpaid(op, inv, rc["receipt_id"], "whose Stripe payment failed")
        self._restate_payment(op, rc["receipt_id"])
        op.record(derived_id("rctx", rc["receipt_id"]), "deposit_returned", ACTOR, rc["receipt_id"],
                  {"receipt_id": rc["receipt_id"], "amount": M.fmt(amt), "entity": "zbm", "entry_id": e["entry_id"],
                   "vendor_exposure": M.fmt(exposed)}, f"Stripe payment failed after success: {M.fmt(amt)}")
        return "payment_failed_after_success"

    # --- disputes --------------------------------------------------------------------------------------------------

    def _stripe_dispute(self, op: Op, d: StripeDispute) -> str:
        if not d.found:
            return "unknown_dispute"
        did = d.dispute_id
        rec = op.get("stripe_disputes", did) or self._new_dispute(did, d.payment_intent)
        rct = rid("rct", "stripe", d.payment_intent) if d.payment_intent else None
        rc = op.get("receipts", rct) if rct else None
        inv = op.get("invoices", rc["invoice_id"]) if rc and rc.get("invoice_id") else None
        matched = rc is not None and rc["status"] in ("matched", "partially_refunded") and inv is not None
        src = {"kind": "stripe_dispute", "id": did}
        held = M.D(rec["held"])
        posted = list(rec["posted_txns"])
        new = [t for t in d.txns if t["txn_id"] not in posted]
        withdrawn = held + M.total(-M.D(t["amount"]) for t in new if M.D(t["amount"]) < 0)
        if rc is not None and (M.D(d.amount or "0.00") > M.D(rc["amount"]) or withdrawn > M.D(rc["amount"])) \
                and not (rec.get("by_hand") and not new):       # ... unless Andre booked every movement of it by hand
            # RTM-08: a dispute larger than the payment it disputes: never booked silently; a break for Andre
            bid = rid("brk", "stripe_dispute_anomaly", did)
            if op.get("breaks", bid) is None:
                op.put("breaks", bid, {"break_id": bid, "leg": "stripe_dispute_anomaly", "subject": f"zbm:1300:{did}",
                                       "difference": d.amount or "0.00", "opened_at": iso(self._now()),
                                       "opened_on": self._today_la().isoformat(), "owner": "andre",
                                       "explanation_code": "unknown", "status": "open", "receipt_id": rct,
                                       "resolution": None,
                                       "note": (f"dispute {did} of {d.amount} is larger than the payment "
                                                f"({rc['amount']}): not booked; check it in the Dashboard")[:200]})
                op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                          {"break_id": bid, "leg": "stripe_dispute_anomaly", "difference": d.amount or "0.00"},
                          "Break opened: a dispute larger than its payment")
            if inv is not None and inv["kind"] == I2.MEDIA_KIND:
                buy = op.get("media_buys", inv["media_buy_id"])
                if buy is not None and not buy.get("payment_disputed"):
                    op.put("media_buys", buy["buy_id"], {**buy, "payment_disputed": True})
            self._dispute_unbooked(op, rec, d, rct)
            return "dispute_anomaly_break"
        # a loss that is overturned gives back money that was already booked as gone (M6): what the journal says is gone for this
        # dispute, whoever booked it: our loss entries, or the withdrawal Andre booked by hand before Stripe's event came
        about = self._entries_by_source().get(did, [])
        loss = next((e for e in reversed(about) if e["memo_code"] == "F7l"), None)
        lost = M.total(-line_sum(e, ("1300",)) for e in about if e["memo_code"] in ("F7l", "F7o")) - \
            M.total(line_sum(e, ("1060",)) for e in about if e["memo_code"] == "FH")
        if held + lost - M.total(M.D(t["amount"]) for t in new) < 0:
            raise Invalid("Stripe reinstated more for this dispute than it withdrew")
        for t in new:
            if t["txn_id"] in posted:
                continue
            amt, fee, src = M.D(t["amount"]), M.D(t["fee"]), self._dated(src, t.get("on"))
            if amt < 0:
                self._post(op, "zbm", [J.dr("1300", -amt), J.cr("1060", -amt)], "F7", src, f"F7|{t['txn_id']}",
                           actor=ACTOR, fact=True)
                held -= amt
            elif amt > 0:
                self._post(op, "zbm", [J.dr("1060", amt), J.cr("1300", amt)], "F7a", src, f"F7a|{t['txn_id']}",
                           actor=ACTOR, fact=True)
                held -= amt
                if held < 0:
                    back, held, lost = -held, M.ZERO, M.q(lost + held)
                    self._post(op, "zbm", [J.dr("1300", back), J.cr(
                        "1100", back, f"client:{inv['client_id']}") if inv is not None else J.cr("2070", back)], "F7o",
                               src, f"F7o|{t['txn_id']}", actor=ACTOR, fact=True)
                    if rc is not None:
                        st_o = dict(rc.get("stripe") or {})
                        st_o["charged_back"] = M.fmt(max(M.ZERO, self._charged_back_total(rc) - back))
                        some = M.D(st_o.get("refunded") or "0.00") > 0
                        rc = {**rc, "stripe": st_o, "status": rc["status"] if rc["status"] != "charged_back"
                              else "partially_refunded" if some else "matched"}
                        op.put("receipts", rct, rc)
            if fee > 0:
                self._post(op, "zbm", [J.dr("5030", fee), J.cr("1060", fee)], "F7", src, f"F7f|{t['txn_id']}",
                           actor=ACTOR, fact=True)
            elif fee < 0:
                self._post(op, "zbm", [J.dr("1060", -fee), J.cr("5030", -fee)], "F7a", src, f"F7af|{t['txn_id']}",
                           actor=ACTOR, fact=True)
            posted.append(t["txn_id"])
        for t in d.txns:                              # Andre booked the money first: its fee is a part of its own (P7)
            if self._entry_of(op, f"FH|{t['txn_id']}"):
                self._fee_beside(op, t["txn_id"], "dispute", M.D(t["fee"]), src)
        first_seen = not rec.get("recorded")
        src = self._dated(src, None)
        final = rec.get("final_status") or (rec["status"] if rec["finalized"] else None)
        if d.status not in DONE_DISPUTE:
            rec, final = {**rec, "finalized": False, "final_status": None}, None      # an inquiry that became a dispute
        rec = {**rec, "posted_txns": posted, "held": M.fmt(held), "lost": M.fmt(lost), "status": d.status,
               "amount": d.amount,
               "payment_intent": d.payment_intent or rec.get("payment_intent"),
               "receipt_id": rct if rc else None, "unread": False, "unbooked": False}
        if held > 0 and not rec["flagged"] and matched:
            rec["flagged"] = True
            if inv["kind"] == I2.MEDIA_KIND:
                buy = op.get("media_buys", inv["media_buy_id"])
                if buy is not None:
                    op.put("media_buys", buy["buy_id"], {**buy, "payment_disputed": True})
                    if M.D(buy["vendor_paid"]) > 0:
                        bid = rid("brk", "media_exposure", buy["buy_id"], did)
                        op.put("breaks", bid, {"break_id": bid, "leg": "media_exposure",
                                               "subject": f"zbm:buy:{buy['buy_id']}", "difference": buy["vendor_paid"],
                                               "opened_at": iso(self._now()), "opened_on": self._today_la().isoformat(),
                                               "owner": "andre", "explanation_code": "unknown", "status": "open",
                                               "receipt_id": rct, "resolution": None})
                        op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                                  {"break_id": bid, "leg": "media_exposure", "difference": buy["vendor_paid"]},
                                  f"Break opened: vendor paid {buy['vendor_paid']} from a prepayment now disputed")
        status = f"dispute_{d.status}"
        # AEGIS L1: "won" (or a closed inquiry) is final only once Stripe has given the money back (held 0); a loss is
        # final at once
        closing = d.status in DONE_DISPUTE and d.status != final and (d.status == "lost" or held == 0) \
            or d.status == "lost" and held > 0        # lost, and money is still withheld: the loss is booked, whenever seen (P23)
        # the day Finance first read that it is over: Stripe names none (K4)
        rec["closed_on"] = None if d.status not in DONE_DISPUTE else \
            rec["closed_on"] if rec.get("closed_on") and rec.get("closed_as") == d.status else self._now().date().isoformat()
        rec["closed_as"] = d.status if rec["closed_on"] else None
        if closing:
            rec.update(finalized=True, final_status=d.status)
            if d.status == "lost" and held > 0:
                if inv is not None:
                    line = J.dr("1100", held, f"client:{inv['client_id']}")
                elif rc is not None:
                    line = J.dr("2070", held)
                else:
                    line = J.dr("5030", held)            # a payment Finance never booked: a loss Andre explains
                self._post(op, "zbm", [line, J.cr("1300", held)], "F7l", src,
                           f"F7l|{did}|{posted[-1]}" if loss else f"F7l|{did}", actor=ACTOR, fact=True)
                rec.update(held="0.00", lost=M.fmt(lost + held))
                if rc is not None:
                    prior_cb = M.D((rc.get("stripe") or {}).get("charged_back") or "0.00")
                    st_rc = {**(rc.get("stripe") or {}), "charged_back": M.fmt(prior_cb + held)}
                    rc = {**rc, "stripe": st_rc}
                    op.put("receipts", rct, rc)
                    self._over_recovery_break(op, rct, rc, M.D(st_rc.get("refunded") or "0.00"), prior_cb + held)
                if matched:
                    # AEGIS f751017 L-N1: a charge whose refunds and chargeback together take back the whole payment
                    # is fully reversed, whatever the order (e.g. 300 refunded, then a 700 dispute lost)
                    refunded = M.D((rc.get("stripe") or {}).get("refunded") or "0.00")
                    if held == M.D(inv["total"]) or (refunded > 0 and held + refunded == M.D(rc["amount"])):
                        op.put("invoices", inv["invoice_id"], {
                            **inv, "charged_back": M.fmt(held),
                            **({"status": "issued", "paid_at": None} if inv["kind"] == I2.MEDIA_KIND else {})})
                        op.put("receipts", rct, {**rc, "status": "charged_back"})
                        self._withdraw_client_receipt(op, rct)
                        if inv["kind"] == I2.MEDIA_KIND:
                            self._media_unpaid(op, inv, rct, "the client took back through a Stripe dispute",
                                               break_key=did)
                    else:
                        op.put("invoices", inv["invoice_id"], {**inv, "charged_back": M.fmt(held)})
                        bid = rid("brk", "dispute_receivable", did)
                        op.put("breaks", bid, {"break_id": bid, "leg": "dispute_receivable",
                                               "subject": f"zbm:1100:client:{inv['client_id']}"[:160],
                                               "difference": M.fmt(held), "opened_at": iso(self._now()),
                                               "opened_on": self._today_la().isoformat(), "owner": "andre",
                                               "explanation_code": "partial_chargeback", "status": "open",
                                               "receipt_id": rct, "resolution": None})
                        op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                                  {"break_id": bid, "leg": "dispute_receivable", "difference": M.fmt(held)},
                                  f"Break opened: client owes {M.fmt(held)} after a partly lost Stripe dispute")
            elif matched and inv["kind"] == I2.MEDIA_KIND and held == 0:
                buy = op.get("media_buys", inv["media_buy_id"])
                if buy is not None and buy.get("payment_disputed"):
                    op.put("media_buys", buy["buy_id"], {**buy, "payment_disputed": False})
        op.put("stripe_disputes", did, {**rec, "recorded": True})
        if rc is not None:
            self._restate_payment(op, rct)
        if first_seen:
            op.record(derived_id("sdsp", did), "dispute_opened", ACTOR, did,
                      {"dispute_id": did, "invoice_id": inv["invoice_id"] if inv else None, "amount": d.amount,
                       "kind": "stripe_dispute"}, f"Stripe dispute on a client payment ({d.amount})")
        if closing:
            op.record(derived_id("sdspc", did), "dispute_closed", ACTOR, did, {"dispute_id": did, "outcome": d.status},
                      f"Stripe dispute closed: {d.status}")
        return status

    # --- payouts ---------------------------------------------------------------------------------------------------

    def _stripe_payout(self, op: Op, po: StripePayout) -> str:
        if not po.found:
            return "unknown_payout"
        rec = op.get("stripe_payouts", po.payout_id) or {"payout_id": po.payout_id, "posted": False,
                                                         "reversed": False, "bank_receipt_id": None,
                                                         "first_seen_on": self._today_la().isoformat()}
        amt = M.D(po.amount)
        src = {"kind": "stripe_payout", "id": po.payout_id}
        if rec.get("amount") not in (None, po.amount):
            raise Invalid("Stripe reported a different amount for a payout already recorded")
        if po.status == "paid" and not rec["posted"]:
            banked, suggested = self._unapplied_payout_receipt(op, po.payout_id, amt, rec)
            if banked is not None:
                # AEGIS (launch hardening) H2: the bank showed this payout before Stripe said so and it was booked as
                # unapplied cash; it is reclassified (Dr 2070 / Cr 1060), never posted to 1010 a second time
                e = self._post(op, "zbm", [J.dr("2070", amt), J.cr("1060", amt)], "F13p", src,
                               f"F13p|{po.payout_id}", actor=ACTOR, fact=True)
                op.put("receipts", banked["receipt_id"], {**banked, "status": "stripe_payout",
                                                          "stripe_payout_id": po.payout_id,
                                                          "reclassified_entry_id": e["entry_id"]})
                bid = rid("brk", "unapplied", banked["receipt_id"])
                brk = op.get("breaks", bid)
                if brk is not None and brk["status"] in ("open", "explained"):         # AEGIS N4: explained too
                    op.put("breaks", bid, {**brk, "status": "resolved", "resolution": {
                        "entry_id": e["entry_id"], "approved_by": "auto_exact_payout_id", "at": iso(self._now()),
                        "why": f"the bank line carried Stripe payout id {po.payout_id}"}})
                rec = {**rec, "posted": True, "bank_receipt_id": banked["receipt_id"]}
            else:
                self._post(op, "zbm", [J.dr("1010", amt), J.cr("1060", amt)], "F13p", src, f"F13p|{po.payout_id}",
                           actor=ACTOR, fact=True)
                rec = {**rec, "posted": True}
                if suggested is not None:
                    # AEGIS N2: an amount match is a suggestion for Andre, never an automatic relabel. Until he acts,
                    # reconciliation L2 shows 1010 above the bank by this amount (the payout and the unapplied credit
                    # are the same money); he exact-reverses the unapplied receipt's entry if the suggestion is right.
                    sbid = rid("brk", "unapplied", suggested["receipt_id"])
                    sbrk = op.get("breaks", sbid)
                    if sbrk is not None and sbrk["status"] in ("open", "explained"):
                        op.put("breaks", sbid, {**sbrk, "suggested_stripe_payout_id": po.payout_id,
                                                "note": f"may be Stripe payout {po.payout_id} (same amount, no "
                                                        "reference): if so, reverse this receipt's entry"[:200]})
        elif po.status == "failed" and rec["posted"] and not rec["reversed"]:
            self._post(op, "zbm", [J.dr("1060", amt), J.cr("1010", amt)], "F13q", src, f"F13q|{po.payout_id}",
                       actor=ACTOR, fact=True)
            rec = {**rec, "reversed": True}
            if rec.get("bank_receipt_id"):
                # AEGIS L1: the bank showed this money arriving; Stripe now says the payout failed -- Andre checks
                bid = rid("brk", "stripe_payout_failed", po.payout_id)
                if op.get("breaks", bid) is None:
                    op.put("breaks", bid, {"break_id": bid, "leg": "stripe_payout",
                                           "subject": f"zbm:1010:{po.payout_id}", "difference": po.amount, "opened_at": iso(self._now()),
                                           "opened_on": self._today_la().isoformat(), "owner": "andre",
                                           "explanation_code": "unknown", "status": "open",
                                           "receipt_id": rec["bank_receipt_id"], "resolution": None})
                    op.record(derived_id("brk", bid), "break_opened", "intel_07_reconciliation", bid,
                              {"break_id": bid, "leg": "stripe_payout", "difference": po.amount},
                              f"Break opened: Stripe payout {po.amount} failed after the bank showed it arriving")
        rec = {**rec, "status": po.status, "amount": po.amount, "seen_at": iso(self._now())}
        op.put("stripe_payouts", po.payout_id, rec)
        return f"payout_{po.status}"

    def _unapplied_payout_receipt(self, op: Op, payout_id: str, amt: Decimal,
                                  rec: dict) -> tuple[Optional[dict], Optional[dict]]:
        """(exact, suggested) unapplied ZBM operating-account receipts for this payout. Only a receipt still live --
        its unapplied break open or explained and its entry not reversed by Andre (AEGIS N1) -- counts.
        ``exact``: the bank line carried this payout's id; it is reclassified automatically. ``suggested``: no
        reference, same amount, dated from 10 days before to 2 days after the payout was first seen; only flagged."""
        seen = date.fromisoformat(rec["first_seen_on"]) if rec.get("first_seen_on") else None
        reversed_ids = {e.get("reverses_entry_id") for e in self.entries_by_id.values() if e.get("reverses_entry_id")}
        exact, near = [], []
        for r in self.db["receipts"].values():
            r = op.get("receipts", r["receipt_id"])
            if r["status"] != "unapplied" or r["entity"] != "zbm" or r.get("into_account") != "1010" \
                    or M.D(r["amount"]) != amt or r.get("entry_id") in reversed_ids:
                continue
            brk = op.get("breaks", rid("brk", "unapplied", r["receipt_id"]))
            if brk is None or brk["status"] not in ("open", "explained"):
                continue
            token = r.get("reference_token")
            if token:
                if token == payout_id:
                    exact.append(r)
            elif seen is not None and seen - timedelta(days=10) <= date.fromisoformat(r["value_date"]) \
                    <= seen + timedelta(days=2):
                near.append(r)
        first = (lambda xs: min(xs, key=lambda r: (r["value_date"], r["receipt_id"])) if xs else None)
        return first(exact), first(near)

    def _bank_stripe_payout(self, op: Op, ln: dict, amt: Decimal, rct: str) -> Optional[dict]:
        """A ZBM operating-account credit that IS a Stripe payout (launch hardening): matched to the payout instead of
        being booked again as unapplied cash. Exact when the bank line carries the payout id as its reference;
        otherwise the oldest unmatched payout of exactly that amount first seen from 2 days before to 10 days before
        the line's value date. If the payout's paid event has not arrived yet, the bank is the proof: F13p posts now
        (the same idempotency key the event uses, so it never posts twice)."""
        token = ln.get("reference_token") or ""
        vd = ln["value_date"] if isinstance(ln["value_date"], date) else date.fromisoformat(str(ln["value_date"]))
        cands = []
        for p in self.db["stripe_payouts"].values():
            p = op.get("stripe_payouts", p["payout_id"])
            if p.get("bank_receipt_id") or p["status"] in ("failed", "canceled") or M.D(p["amount"]) != amt:
                continue
            if token:
                # AEGIS M2: a line carrying any reference is matched to a payout only by that payout's own id
                if p["payout_id"] == token:
                    cands.append(p)
                continue
            if not p.get("first_seen_on"):
                continue                                 # AEGIS M1: no first-seen date, no matching by amount
            seen = date.fromisoformat(p["first_seen_on"])
            if seen - timedelta(days=2) <= vd <= seen + timedelta(days=10):
                cands.append(p)
        if not cands:
            return None
        p = min(cands, key=lambda x: (x.get("first_seen_on") or "", x["payout_id"]))
        src = {"kind": "stripe_payout", "id": p["payout_id"]}
        e = self._post(op, "zbm", [J.dr("1010", amt), J.cr("1060", amt)], "F13p", src, f"F13p|{p['payout_id']}",
                       actor=ACTOR, fact=True)
        op.put("stripe_payouts", p["payout_id"], {**p, "posted": True, "bank_receipt_id": rct})
        op.record(derived_id("spb", p["payout_id"]), "stripe_payout_banked", ACTOR, p["payout_id"],
                  {"payout_id": p["payout_id"], "receipt_id": rct, "amount": M.fmt(amt), "entry_id": e["entry_id"]},
                  f"Stripe payout {M.fmt(amt)} reached the operating account")
        return {"payout_id": p["payout_id"], "entry_id": e["entry_id"]}

    def _stripe_in_transit(self) -> Decimal:
        """Payouts that already left the Stripe balance but have not reached the bank (not yet posted)."""
        return M.total(M.D(p["amount"]) for p in self.db["stripe_payouts"].values()
                       if not p["posted"] and p["status"] in ("pending", "in_transit"))

    def get_stripe_checkout(self, invoice_id: str) -> dict:
        with self.lock:
            if invoice_id not in self.db["invoices"]:
                raise NotFound("no such invoice")
            return {"invoice_id": invoice_id,
                    "sessions": sorted((dict(s) for s in self.db["stripe_sessions"].values()
                                        if s["invoice_id"] == invoice_id), key=lambda s: s["created_at"])}
