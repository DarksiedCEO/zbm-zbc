"""When nothing can be written down, Andre hears that without a record (ADR 0056, point 20).

Every other mail to him is a record first, so a ledger that does not answer used to silence the very mail about it. For
this one cause a mail goes out alone, once, after an hour. Its key is made of the last record there is, which stays the
same as long as nothing can be written: a new process repeats the same mail under the same key, and the provider knows
that for a day. When records land again, one of them says that it was so and for how long, and Andre hears that too."""

from __future__ import annotations

from ports import Mail, No, Silent

AFTER = 3600.0
RETRY = (60.0, 300.0, 900.0, 3600.0)
OVER = {"LEDGER_SILENT": "LEDGER_IS_BACK", "LOG_NOT_WRITABLE": "DISK_IS_BACK"}
CAUSES = (*OVER, "CLOCK_UNSURE")  # the last one is a record as well, and is told again by it


class WithoutLedger:
    def __init__(self, mail: Mail, to: str | None):
        self.mail, self.to = mail, to
        self.why: str | None = None
        self._since = self._next = 0.0
        self._told, self._misses = False, 0

    def tick(self, why: str | None, now: float, last_record: str) -> dict | None:
        """``why``: what keeps records from landing now, or None. Gives the record that is due when it is over."""
        if why not in CAUSES:
            over = None
            if self._told and self.why in OVER and why is None:
                over = {"code": OVER[self.why], "hours": round((now - self._since) / 3600, 1)}
            return over
        if why != self.why:
            self.why, self._since, self._next, self._told, self._misses = why, now, 0.0, False, 0
        if self.to is None or self._told or now - self._since < AFTER or now < self._next:
            return None
        body = {"to": self.to, "kind": "for_andre", **self.mail.compose("for_andre", {"items": [[None, why, None]]})}
        try:
            self.mail.send(f"andre:{last_record}:{why.lower().replace('_', '-')}", body)
        except Silent:
            self._next = now + RETRY[min(self._misses, len(RETRY) - 1)]
            self._misses += 1
        except No as no:
            if no.code == "KEY_USED":
                self._told = True
            else:
                self._next = now + AFTER * 6
        else:
            self._told = True
        return None

    def is_over(self) -> None:
        """The record was written, or none was due."""
        self.why, self._told = None, False
