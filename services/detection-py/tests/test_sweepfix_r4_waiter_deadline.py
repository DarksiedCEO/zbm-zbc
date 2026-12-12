"""Falcon sweep fixes, round 4 (Dec 11 2026): red-team gap pass on e1e63de, finding M1 (LOCAL, class C7).

M1: mutant R15 (rr_recheck ``_sync``: a waiter's wait gets the full ``sync_deadline_s`` instead of the time left on
its own deadline) survived every test, because no test had a waiter join late or join a second flight. Rule (C3): a
sync that waits on another call's flight never waits past its OWN deadline, set when the sync began:
- a waiter whose deadline has already passed refuses at once (503, progress kept), whatever the flight does;
- a waiter that moves on to a second flight is given only the time left, so its total wait never exceeds its budget.

Fake clock (``RecheckService.monotonic``) and in-memory fakes only; no real waits on the passing path."""

from __future__ import annotations

import threading
import time

import pytest

import rr_recheck
from test_sweepfix_c3_recheck_sync import CursorOnlyIndex

D = 1.0                       # sync_deadline_s in every test here


class Gated:
    """A ledger whose n-th read blocks until ``gates[n]`` is set (reads past the gate list return at once). Each
    read returns one short page holding the next seq, so every read is a flight's final read."""

    def __init__(self, n_gates):
        self.gates = [threading.Event() for _ in range(n_gates)]
        self.entered = [threading.Event() for _ in range(n_gates)]
        self.reads, self.lock = 0, threading.Lock()

    def read_events(self, after, limit):
        with self.lock:
            n = self.reads
            self.reads += 1
        if n < len(self.gates):
            self.entered[n].set()
            assert self.gates[n].wait(10), "test gate never opened"
        start = 0 if after is None else after + 1
        return [{"seq": start}]

    def record(self, *a, **k):
        raise AssertionError("no writes")


def _service(led, clock):
    svc = rr_recheck.RecheckService(ledger=led, sync_deadline_s=D, monotonic=lambda: clock[0])
    svc._index = CursorOnlyIndex()
    return svc


def _spy_waits(svc, clock, on_call):
    """Record (fake now, timeout) for every wait a waiter makes; ``on_call(i, flight, timeout)`` drives the test."""
    seen = []
    orig = svc._await_flight

    def spy(flight, timeout):
        seen.append((clock[0], timeout))
        return on_call(len(seen) - 1, flight, timeout, orig)

    svc._await_flight = spy
    return seen


def _sync_result(svc):
    t0 = time.monotonic()
    try:
        svc._sync()
        res = "ok"
    except rr_recheck.RecheckError as e:
        res = (e.http_status, e.reason, e.message)
    return res, time.monotonic() - t0


def test_a_waiter_whose_deadline_has_passed_refuses_at_once():
    clock = [1000.0]
    led = Gated(1)
    svc = _service(led, clock)
    leader = threading.Thread(target=svc._sync, daemon=True)
    leader.start()
    assert led.entered[0].wait(5)               # the leader's flight is running (its read is stuck)
    calls = [0]

    def waiter_clock():                         # the waiter's own deadline (1000 + D) passes before it waits
        calls[0] += 1
        return 1000.0 if calls[0] == 1 else 1000.0 + 2 * D

    svc.monotonic = waiter_clock
    seen = _spy_waits(svc, clock, lambda i, fl, timeout, orig: orig(fl, timeout))
    res, took = _sync_result(svc)
    led.gates[0].set()
    leader.join(5)
    assert res[:2] == (503, "LEDGER_UNAVAILABLE") and "progress is kept" in res[2]
    assert len(seen) == 1 and seen[0][1] <= 0, f"a waiter past its deadline was given {seen[0][1]} s to wait"
    assert took < 0.5 * D, f"a waiter past its deadline blocked {took:.2f} s"


@pytest.mark.parametrize("spent", [0.1, 0.4, 0.6, 0.9, 1.0, 1.5])
def test_a_waiter_moving_to_a_second_flight_never_exceeds_its_own_budget(spent):
    """W joins flight F1 (whose final read was issued before W began, so F1 cannot answer W). While W waits, ``spent``
    x D of W's budget passes, F1 ends and a third call leads flight F2. W must wait on F2 for at most what is left."""
    clock = [1000.0]
    led = Gated(2)
    svc = _service(led, clock)
    a = threading.Thread(target=svc._sync, daemon=True)          # leads F1
    a.start()
    assert led.entered[0].wait(5)
    b_box = []

    def drive(i, flight, timeout, orig):
        if i == 0:                                               # W is waiting on F1
            clock[0] = 1000.0 + spent * D                        # W's budget is spent while it waits ...
            led.gates[0].set()                                   # ... F1 ends ...
            assert flight.done.wait(5)
            b = threading.Thread(target=svc._sync, daemon=True)  # ... and B leads F2 before W looks again
            b_box.append(b)
            b.start()
            assert led.entered[1].wait(5)
            return True
        if timeout > 0:                                          # W is waiting on F2 with `timeout` left
            led.gates[1].set()
            return orig(flight, timeout)
        got = orig(flight, timeout)                              # no time left: the wait must not block
        led.gates[1].set()
        return got

    seen = _spy_waits(svc, clock, drive)
    res, took = _sync_result(svc)
    for t in [a] + b_box:
        t.join(5)
    left = max(0.0, (1.0 - spent) * D)
    assert len(seen) == 2, f"W waited {len(seen)} times (expected F1 then F2)"
    (t1, w1), (t2, w2) = seen
    assert w1 <= D + 1e-9
    assert w2 <= left + 1e-9, f"W, with {left} s left, was given {w2} s on its second flight"
    # the second wait ends by W's deadline (or at once, when W already overran it while waiting on F1)
    assert t2 + max(w2, 0.0) <= max(1000.0 + D, t2) + 1e-9, "W's total wait exceeds its own deadline"
    if spent >= 1.0:
        assert res[:2] == (503, "LEDGER_UNAVAILABLE"), f"W past its deadline was answered: {res}"
    else:
        assert res == "ok" and svc._index.cursor == 1
    assert took < 2.0, f"W blocked {took:.2f} s of real time"


def test_b1_a_waiter_behind_a_slow_leader_read_is_refused_at_its_deadline_without_a_second_read():
    """B1: a leader's read that runs past a later-arriving waiter's deadline keeps its flight open (the leader's page
    is bounded by the leader's OWN deadline: each page gets only what is left of it, rt-blackout int7 R1/R3; a fake
    ledger whose read takes no ``budget`` is not cut, as here). A waiter is refused 503 at its own deadline, and it does
    not start a second read beside the running one (two flights would apply pages to one index out of order)."""
    clock = [1000.0]
    led = Gated(1)
    svc = _service(led, clock)
    leader_out = []
    leader = threading.Thread(target=lambda: leader_out.append(_sync_result(svc)[0]), daemon=True)
    leader.start()
    assert led.entered[0].wait(5)
    calls = [0]

    def waiter_clock():                         # 0.05 s of the waiter's budget is left when it waits
        calls[0] += 1
        return 1000.0 if calls[0] == 1 else 1000.0 + D - 0.05

    svc.monotonic = waiter_clock
    seen = _spy_waits(svc, clock, lambda i, fl, timeout, orig: orig(fl, timeout))
    res, took = _sync_result(svc)
    reads_at_refusal = led.reads
    led.gates[0].set()
    leader.join(5)
    assert res[:2] == (503, "LEDGER_UNAVAILABLE") and "progress is kept" in res[2]
    assert len(seen) == 1 and 0 < seen[0][1] <= 0.05 + 1e-9 and took < 0.5 * D
    assert reads_at_refusal == 1, "a waiter started a second ledger read beside a running flight"
    assert leader_out == ["ok"] and svc._index.cursor == 0 and svc._flight is None
