"""
Is our own payment setup right? Asked before a client gets an invoice (caller ``audit_desk``), so that a wrong setting
is found by us and not by somebody who has just paid.

Finance cannot judge the two addresses it gives to Stripe (it does not know the portal), so it states them and the desk,
which does, compares. What Finance can judge is whether Stripe's signed events reach it. ``events``:

- ``refused``  a page is over, Stripe's word about it never came, and the last deliveries were not signed with our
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

GRACE = timedelta(hours=1)          # Stripe sends an event at once; its first repeats come within the hour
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

    def _page_without_event(self, last: str | None, grace: timedelta | None) -> bool:
        """A page made after the last event that came, whose end is ``grace`` old; None: that is over, by its own record
        or by the clock. Under the lock."""
        now = self._now()
        for s in self.db["stripe_sessions"].values():
            if last is not None and parse_iso(last) >= parse_iso(s["created_at"]):
                continue
            ends = [parse_iso(s[k]) for k in ("expires_at", "expired_at") if s.get(k)]
            if (grace is None and s["status"] != "open") or (ends and min(ends) + (grace or timedelta(0)) < now):
                return True
        return False

    def stripe_events_word(self) -> tuple[str, str | None]:
        with self.lock:
            last = self._last_event_at()
            if self.__dict__.get("_bad_signatures", 0) >= REFUSED_MANY and self._page_without_event(last, None):
                return "refused", last
            if self._page_without_event(last, GRACE):
                return "silent", last
            return ("ok" if last is not None else "never"), last

    def money_setup(self) -> dict:
        """No secret, no client, no amount."""
        on = self.cfg.stripe_incoming
        word, last = self.stripe_events_word() if on else (None, None)
        return {"stripe_incoming": on, "livemode": self.cfg.stripe_livemode, "events": word, "events_last_at": last,
                "success_url": self.cfg.stripe_success_url, "cancel_url": self.cfg.stripe_cancel_url,
                "asked_at": iso(self._now())}
