"""The thread that does the work, round after round, and how it comes to rest for the nightly backup.

It has the names of Compliance's scheduler, which the owner of the backup knows: ``pause_and_drain``,
``resume``, ``backup_state``, ``stop``, ``alive`` and ``_thread``. At rest no new look begins; the one that runs comes
to its end. ``cut`` is set meanwhile: a question to detection, the orchestrator or the mail provider is waited for no
longer and counts as no answer, as when a line breaks. What was begun is in the log and is taken up later.

A client's press of the payment button is work as well (``enter``, ``leave``): at rest none begins, and the rest is
not complete before the last one has ended."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable

from errors import AuditError, BrokenLog

log = logging.getLogger("audit.rounds")


SURE_TO_BE_HEARD_S = 60.0  # after a start or a rest: by then the way in from outside is open again


class Rounds:
    def __init__(
        self,
        tick: Callable[[], object],
        every_s: float,
        cut: threading.Event,
        *,
        resting: bool = False,
        beside: Iterable[Callable[[], object]] = (),
    ):
        """``beside``: work that goes on at the same time, each in a thread of its own, and rests and ends with this."""
        self._every_s, self._cut = every_s, cut
        self._change = threading.Condition()
        self._resting, self._running, self._ending = resting, 0, False
        self._since: float | None = None  # when the work began, or began again
        self.broken: str | None = None  # why it gave up
        self._thread = threading.Thread(target=self._work, args=(tick,), name="worker", daemon=True)
        self._beside = [threading.Thread(target=self._work, args=(t,), name="worker-beside", daemon=True) for t in beside]
        if resting:
            cut.set()

    # ---- the work
    def _work(self, tick: Callable[[], object]) -> None:
        while True:
            with self._change:
                while self._resting and not self._ending:
                    self._change.wait()
                if self._ending:
                    return
                self._running += 1
            try:
                tick()
            except BrokenLog as e:
                self.broken = e.reason
                log.error("the worker has stopped: %s", e.reason)
                return
            except AuditError as e:
                log.warning("a round ended early: %s", e.reason)
            except Exception as e:  # noqa: BLE001 - only the type: the text may hold private words
                log.error("a round failed: %s", type(e).__name__)
            finally:
                with self._change:
                    self._running -= 1
                    self._change.notify_all()
            with self._change:
                if not self._ending and not self._resting:
                    self._change.wait(self._every_s)

    def leaves(self) -> bool:
        """Asked by the worker between two looks."""
        return self._resting or self._ending

    # ---- the presses
    def enter(self) -> bool:
        with self._change:
            if self._resting or self._ending:
                return False
            self._running += 1
            return True

    def leave(self) -> None:
        with self._change:
            self._running -= 1
            self._change.notify_all()

    def heard(self) -> bool:
        """Can a question from outside reach this desk now, as far as it knows? Around a start and a backup the way in is
        closed for a moment. That is no fault of anybody's setting."""
        since = self._since
        return not self.leaves() and since is not None and time.monotonic() - since > SURE_TO_BE_HEARD_S

    # ---- rest
    def start(self) -> None:
        self._since = time.monotonic()
        for t in (self._thread, *self._beside):
            t.start()

    @property
    def resting(self) -> bool:
        return self._resting

    def pause_and_drain(self, timeout: float) -> bool:
        """True: nothing runs, and nothing begins before ``resume``. False: a look still runs; it stays at rest."""
        end = time.monotonic() + timeout
        with self._change:
            self._resting = True
            self._cut.set()
            self._change.notify_all()
            while self._running:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._change.wait(left)
            return True

    def resume(self) -> None:
        with self._change:
            if self._running or self._ending:
                raise RuntimeError("a look still runs, or the worker has ended")
            self._cut.clear()
            self._resting, self._since = False, time.monotonic()
            self._change.notify_all()

    def backup_state(self) -> dict:
        with self._change:
            alive = self.alive()
            return {
                "pause_requested": self._resting,
                "inflight_ticks": self._running,
                "thread_alive": alive,
                "ready_for_backup": alive and self._resting and not self._running,
            }

    # ---- the end
    def stop(self) -> None:
        with self._change:
            self._ending = True
            self._cut.set()
            self._change.notify_all()

    def ended(self, timeout: float) -> bool:
        """After ``stop``: the worker and every press have come to their end."""
        end = time.monotonic() + timeout
        with self._change:
            while self._running and (left := end - time.monotonic()) > 0:
                self._change.wait(left)
            running = self._running
        for t in (self._thread, *self._beside):
            if t.ident is not None:
                t.join(max(0.0, end - time.monotonic()))
        return not running and not any(t.is_alive() for t in (self._thread, *self._beside))

    def alive(self) -> bool:
        return self._thread.is_alive() and all(t.is_alive() for t in self._beside if t.ident is not None)
