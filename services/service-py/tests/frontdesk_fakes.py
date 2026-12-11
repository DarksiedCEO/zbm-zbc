"""Fake SMS providers for the front desk's send contract (docs/rr/contracts/frontdesk-send.md). Fake data only: no
network, nothing leaves the process. A provider object stands for the outside system, so a test keeps the same object
across a simulated crash and restart of the front desk (what the provider accepted survives the restart).

Hook points (``hooks[name] = callable``, each run once, in the provider's own thread of control):
  S2  the adapter has the message and has not yet read the fence (``send_once``); for ``send`` (no fence inside the
      sender) the entry to ``send``, which is after the front desk's own last fence read
  S3  the fence said True (``send_once``) / the message is about to be accepted (``send``)
  S4  the provider has accepted the message (a delivery) and has not yet answered
A hook may raise (a simulated crash) or block (a stalled provider); it runs outside the provider's own lock."""

from __future__ import annotations

import threading
from typing import Callable, Optional


class SimulatedCrash(BaseException):
    """The process dies here: a BaseException, so no ``except Exception`` in the code under test swallows it."""


class _Hooks:
    def __init__(self) -> None:
        self.hooks: dict[str, Callable[[], None]] = {}

    def hook(self, name: str) -> None:
        f = self.hooks.pop(name, None)
        if f is not None:
            f()


class DedupingProvider(_Hooks):
    """Honours the adapter contract (section 7): ``send_once`` reads the fence as its last step before accepting and
    deduplicates accepted messages on ``idempotency_key``. Its legacy ``send`` keys on ``message_id`` and reads no
    fence (what a provider without the new method would do), so code that never calls ``send_once`` is still
    measured."""

    wired = True

    def __init__(self, answer: str = "sent") -> None:
        super().__init__()
        self.answer = answer
        self._lock = threading.Lock()
        self.accepted: dict[str, str] = {}             # idempotency key -> message_id of the one delivery
        self.deliveries: list = []                     # every message accepted for the person
        self.submits: list[tuple[str, str]] = []       # (message_id, key) for every call that reached the provider
        self.fence_answers: list[bool] = []

    def _accept(self, key: str, msg) -> bool:
        with self._lock:
            self.submits.append((msg.message_id, key))
            if key in self.accepted:
                return False
            self.accepted[key] = msg.message_id
            self.deliveries.append(msg)
            return True

    def send_once(self, msg, idempotency_key: str, fence: Callable[[], bool]) -> str:
        self.hook("S2")
        ok = fence()
        self.fence_answers.append(ok)
        if not ok:
            return "fenced"
        self.hook("S3")
        if self.answer != "sent":
            return self.answer
        if self._accept(idempotency_key, msg):
            self.hook("S4")
        return "sent"

    def send(self, msg) -> str:
        self.hook("S2")
        self.hook("S3")
        if self.answer != "sent":
            return self.answer
        if self._accept(msg.message_id, msg):
            self.hook("S4")
        return "sent"


class PlainProvider(_Hooks):
    """A sender with only ``send(msg)``: no fence, no deduplication (every call is a delivery)."""

    wired = True

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self.deliveries: list = []

    def send(self, msg) -> str:
        self.hook("S2")
        self.hook("S3")
        with self._lock:
            self.deliveries.append(msg)
        self.hook("S4")
        return "sent"


class StalledProvider(DedupingProvider):
    """``send_once`` stalls after the fence until ``release`` is set (or forever, for a deadline test)."""

    def __init__(self) -> None:
        super().__init__()
        self.stalled, self.release = threading.Event(), threading.Event()
        self.hooks["S3"] = self._stall

    def _stall(self) -> None:
        self.stalled.set()
        self.release.wait(30)
        self.hooks["S3"] = self._stall               # every later send stalls too


def wait_until(pred: Callable[[], bool], timeout: float = 10.0, what: Optional[str] = None) -> None:
    """Wait for a condition another thread makes true (a deterministic condition, not a sleep-ordered race): yields
    in 1 ms steps, fails after ``timeout``."""
    ev = threading.Event()
    for _ in range(int(timeout * 1000)):
        if pred():
            return
        ev.wait(0.001)
    raise AssertionError(f"condition never held: {what or pred}")
