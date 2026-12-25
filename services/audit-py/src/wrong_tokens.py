"""A limit on wrong tokens. After ``MOST`` of them from one address within ``WINDOW_S`` that address is refused for the
rest of the window without its token being looked at, so a guess that would have been right is refused too.

Counted for each address by itself: somebody who guesses from another machine cannot lock Andre out. In memory only, for
at most ``ADDRESSES`` of them, the one that was quiet longest forgotten first; a restart forgets all."""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

MOST, WINDOW_S, ADDRESSES = 10, 15 * 60.0, 1000


class WrongTokens:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._seen: OrderedDict[str, tuple[float, int]] = OrderedDict()  # address -> (the first wrong one, how many)
        self._lock = threading.Lock()

    def wait(self, address: str) -> int:
        """Whole seconds this address still has to wait; 0: its token may be looked at."""
        with self._lock:
            since, n = self._seen.get(address, (0.0, 0))
            left = since + WINDOW_S - self._clock()
            return math.ceil(left) if n >= MOST and left > 0 else 0

    def wrong(self, address: str) -> bool:
        """Count one more. True: from now on this address has to wait."""
        now = self._clock()
        with self._lock:
            since, n = self._seen.pop(address, (now, 0))
            if now - since >= WINDOW_S:
                since, n = now, 0
            self._seen[address] = (since, n + 1)
            if len(self._seen) > ADDRESSES:
                self._seen.popitem(last=False)
            return n + 1 == MOST
