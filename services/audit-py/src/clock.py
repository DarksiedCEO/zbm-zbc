"""Time is used only while two sources agree (ADR 0056, round 2).

``SystemClock`` reads the wall clock and a clock that only counts forward, also while the machine sleeps
(CLOCK_BOOTTIME where there is one). ``Timekeeper`` compares the wall clock with the time in the ledger's last fresh
answer plus what the counting clock measured since. Within ``TOLERANCE`` the time is sure. Otherwise there is no time:
``now`` raises, and whatever needs a time waits. Nothing here remembers a greatest time.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol

TOLERANCE = timedelta(minutes=5)
SLOW_ANSWER = 60.0  # seconds: an answer that took longer does not say what time it is now


class ClockUnsure(Exception):
    """The wall clock and the ledger do not agree, or the ledger was not heard since the start."""


class Clock(Protocol):
    def now(self) -> datetime: ...

    def counted(self) -> float:
        """Seconds that only count forward, from any start."""
        ...


class SystemClock:
    _BOOT = getattr(time, "CLOCK_BOOTTIME", None)

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def counted(self) -> float:
        return time.monotonic() if self._BOOT is None else time.clock_gettime(self._BOOT)


@dataclass
class FixedClock:
    """For tests. ``advance``: time passes. Setting ``at``: the wall clock jumps and no time passes. ``sleep``: time
    passes and the counting clock misses it (a pause it cannot see)."""

    at: datetime
    passed: float = 0.0  # what the counting clock saw
    true: datetime = field(default=None)  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.true = self.true or self.at

    def now(self) -> datetime:
        return self.at

    def counted(self) -> float:
        return self.passed

    def advance(self, **kw) -> None:
        step = timedelta(**kw)
        self.at, self.true, self.passed = self.at + step, self.true + step, self.passed + step.total_seconds()

    def sleep(self, **kw) -> None:
        step = timedelta(**kw)
        self.at, self.true = self.at + step, self.true + step


class Timekeeper:
    def __init__(self, clock: Clock):
        self._clock = clock
        self._heard: tuple[datetime, float] | None = None

    def counted(self) -> float:
        return self._clock.counted()

    def heard(self, recorded_at: datetime, asked: float) -> None:
        """The ledger wrote a NEW record at ``recorded_at``; ``asked`` is ``counted()`` from before the question."""
        now = self._clock.counted()
        if now - asked <= SLOW_ANSWER:
            self._heard = (recorded_at, now)

    @property
    def sure(self) -> bool:
        if self._heard is None:
            return False
        said, then = self._heard
        expected = said + timedelta(seconds=self._clock.counted() - then)
        return abs(self._clock.now() - expected) <= TOLERANCE

    def now(self) -> datetime:
        t = self._clock.now()
        if not self.sure:
            raise ClockUnsure()
        return t

    def stamp(self) -> str | None:
        """For a record: the time, or None when it is not sure. Order comes from the record's number."""
        try:
            return iso(self.now())
        except ClockUnsure:
            return None


def iso(dt: datetime) -> str:
    """RFC 3339, UTC, second precision (what every record carries)."""
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    """Parse an RFC 3339 timestamp that carries an offset; naive -> ValueError."""
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("timestamp must be an RFC 3339 string")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timestamp must carry a UTC offset")
    return dt.astimezone(timezone.utc)
