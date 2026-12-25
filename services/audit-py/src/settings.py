"""What Andre may set. The limits keep a slip of the hand from deleting early or keeping for ever."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class Settings:
    link_days: int = 30  # the report link, from the moment it goes live (Andre, Dec 24 2026)
    keep_days: int = 90  # after the delivery, or after another end: the client's address, the full result (Andre, too)
    last_days: int = 180  # after the last money movement: then the report goes too, whatever Finance says
    warn_days: int = 14  # before that last day Andre is told

    def __post_init__(self) -> None:
        for name, low, high in (
            ("link_days", 1, 90),
            ("keep_days", 1, 90),
            ("last_days", 90, 730),
            ("warn_days", 1, 60),
        ):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{name} must be a whole number from {low} to {high}")

        if self.link_days > self.keep_days:
            raise ValueError("link_days must not be longer than keep_days: the link shows a kept file")

    @property
    def link(self) -> timedelta:
        return timedelta(days=self.link_days)

    @property
    def keep(self) -> timedelta:
        return timedelta(days=self.keep_days)

    @property
    def last(self) -> timedelta:
        return timedelta(days=self.last_days)

    @property
    def warn(self) -> timedelta:
        return timedelta(days=self.last_days - self.warn_days)
