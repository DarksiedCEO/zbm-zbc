"""
Is our own payment setup right? Asked before a client gets an invoice (caller ``audit_desk``), so that a wrong setting
is found by us and not by somebody who has just paid.

Finance cannot judge the two addresses it gives to Stripe (it does not know the portal), so it states them and the desk,
which does, compares. What Finance can judge is whether Stripe's signed events reach it. ``events``:

- ``refused``  a page is over for some minutes, Stripe's word about it never came, and the last deliveries were not signed with our
               secret: FIN_STRIPE_WEBHOOK_SECRET is not that endpoint's. Bad signatures alone prove nothing: anybody can
               send them, and a stranger must not be able to stop our sales. Stripe repeats a refused delivery for days,
               so a restart forgets this only until the next one.
- ``silent``   a payment page ended more than GRACE ago and since it was made nothing came at all: no endpoint is
               registered, its address is wrong, or the gateway lets nothing through. A page ends when it is paid,
               closed or 23 h old, and Stripe sends an event for each, so no end without an event is ordinary.
- ``never``    no event yet, and none is due: normal before the first page. Nothing is proven.
- ``ok``       the last thing that came was a signed event, and none is missing.
"""

from __future__ import annotations

from datetime import timedelta

from clock import iso, parse_iso
from service import Op, derived_id, rid

GRACE = timedelta(hours=1)          # Stripe sends an event at once; its first repeats come within the hour
ACTOR = "intel_02_receivables"
LEG = "stripe_events_missing"
SAYS = {"refused": "Stripe's events come, but none is signed with our secret: FIN_STRIPE_WEBHOOK_SECRET is not that of "
                   "the endpoint at Stripe",
        "silent": "a payment page ended and Stripe's event about it never came: the webhook endpoint at Stripe is "
                  "missing or has another address, or the gateway lets nothing through"}
JUST_OVER = timedelta(minutes=5)    # Stripe's event is on its way: bad signatures from a stranger say nothing then
REFUSED_MANY = 2                    # one can be a delivery that was too old; two in a row are a wrong secret


class MoneySetupMixin:

    def _signature_seen(self, good: bool) -> None:
        """Every delivery that came through the gateway, by the outcome of its signature. In memory only."""
        with self.lock:
            self._bad_signatures = 0 if good else self.__dict__.get("_bad_signatures", 0) + 1
            if good:
                self._event_heard_at = iso(self._now())

    def _last_event_at(self) -> str | None:
        """When a signed event last came: in this run, or as the log has it. Under the lock."""
        kept = [v["at"] for v in self.db["stripe_events"].values() if v.get("at")]
        return max([*kept, *filter(None, [self.__dict__.get("_event_heard_at")])], key=parse_iso, default=None)

    def _page_without_event(self, last: str | None, grace: timedelta, *, by_record: bool = False) -> bool:
        """A page made after the last event that came, whose end is ``grace`` old. ``by_record``: one that its record calls
        over counts too; if that names no time, from when it was first seen here (in memory). Under the lock."""
        now, seen = self._now(), self.__dict__.setdefault("_pages_seen_over", {})
        for s in self.db["stripe_sessions"].values():
            if last is not None and parse_iso(last) >= parse_iso(s["created_at"]):
                continue
            ends = [parse_iso(s[k]) for k in ("expires_at", "expired_at") if s.get(k)]
            if by_record and s["status"] != "open":
                ends.append(seen.setdefault(s["session_id"], now))
            if ends and min(ends) + grace < now:
                return True
        return False

    def stripe_events_word(self) -> tuple[str, str | None]:
        with self.lock:
            last = self._last_event_at()
            if self.__dict__.get("_bad_signatures", 0) >= REFUSED_MANY and self._page_without_event(last, JUST_OVER, by_record=True):
                return "refused", last
            if self._page_without_event(last, GRACE):
                return "silent", last
            return ("ok" if last is not None else "never"), last

    def check_stripe_events(self) -> None:
        """Once an hour, whatever the desk does: a break tells Andre when Stripe's events do not reach us, and ends by
        itself when one came."""
        if not self.cfg.stripe_incoming:
            return
        with self.lock:
            word, _ = self.stripe_events_word()
            bid = rid("brk", LEG)
            b, now = self.db["breaks"].get(bid), iso(self._now())
            is_open = b is not None and b["status"] == "open"
            op = Op(self, f"stripe-events|{now}", ACTOR, "stripe-events")
            if word in SAYS and not (is_open and b["word"] == word):
                op.put("breaks", bid, {
                    "break_id": bid, "leg": LEG, "subject": "zbm:stripe:events", "difference": "0.00", "opened_at": now,
                    "opened_on": self._today_la().isoformat(), "owner": "andre", "explanation_code": "unknown",
                    "status": "open", "receipt_id": None, "resolution": None, "word": word, "note": SAYS[word]
                    + ". Until then a payment is only seen when its page is asked about, and no new client gets an "
                      "invoice for an audit (README, Stripe settings)"})
                op.record(derived_id("brk", bid, word, now), "break_opened", "intel_07_reconciliation", bid,
                          {"break_id": bid, "leg": LEG}, "Break opened: Stripe's events do not reach us")
            elif word == "ok" and is_open:
                op.put("breaks", bid, {**b, "status": "resolved", "resolution": {
                    "basis": "a signed event of Stripe came", "at": now}})
            self._commit(op)

    def money_setup(self) -> dict:
        """No secret, no client, no amount."""
        on = self.cfg.stripe_incoming
        word, last = self.stripe_events_word() if on else (None, None)
        return {"stripe_incoming": on, "livemode": self.cfg.stripe_livemode, "events": word, "events_last_at": last,
                "success_url": self.cfg.stripe_success_url, "cancel_url": self.cfg.stripe_cancel_url,
                "asked_at": iso(self._now())}
