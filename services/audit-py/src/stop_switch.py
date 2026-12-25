"""The emergency switch: the file ``STOP`` in the data folder. Empty: every order stops. Otherwise it names orders, by
their number (AJ-...) or id, one or more in a line; case, marks and commas do not matter.

It must never fail in silence. A file that cannot be read, or that holds one word which is no order this desk has, stops
every order, and Andre and ``health`` say so: whoever wrote it wanted something to stop, and nobody knows what."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path

STOP_FILE = "STOP"
THIS, ALL, UNREADABLE = "THIS_ORDER", "EVERY_ORDER", "STOP_FILE_NOT_UNDERSTOOD"
_BETWEEN = re.compile(r"[\s,;]+")
MOST = 64 * 1024


class StopSwitch:
    def __init__(self, folder: str, orders: Callable[[], Iterable[str]] = tuple):
        """``orders``: the ids of every order this desk has."""
        self._path, self.orders = Path(folder, STOP_FILE), orders

    def __call__(self, job: str) -> bool:
        return self.holds(job) is not None

    def holds(self, job: str) -> str | None:
        """Why this order stands still: ``THIS_ORDER``, ``EVERY_ORDER``, ``STOP_FILE_NOT_UNDERSTOOD``; None: it does not."""
        named = self._named()
        if named is None:
            return None
        if isinstance(named, str):
            return named
        return THIS if job in named else None

    def trouble(self) -> str | None:
        return UNREADABLE if self._named() == UNREADABLE else None

    def _named(self) -> set[str] | str | None:
        try:
            with self._path.open("rb") as f:
                raw = f.read(MOST + 1)
            text = raw.decode("utf-8-sig")
        except FileNotFoundError:
            return UNREADABLE if self._path.is_symlink() else None
        except (OSError, ValueError):
            return UNREADABLE
        if len(raw) > MOST:
            return UNREADABLE
        words = [w for w in map(_plain, _BETWEEN.split(text)) if w]
        if not words:
            return ALL
        known = {name: job for job in self.orders() for name in (_plain(job), _plain(job)[:14])}
        if any(w not in known for w in words):
            return UNREADABLE
        return {known[w] for w in words}


def _plain(word: str) -> str:
    """An order's number is AJ- and the first twelve signs of its id."""
    return "".join(c for c in word.lower() if c.isalnum())


__all__ = ["ALL", "STOP_FILE", "THIS", "UNREADABLE", "StopSwitch"]
