"""Deterministic edges of the rr_recheck flight bounds (rt-blackout int7 R1/R3, Q-SF4-2) on the service's fake clock
(``RecheckService.monotonic``): a page started with exactly the last page's time left, a leader at its deadline to the
tick, a waiter with exactly one page read left, what counts as one page read, and which flight failures are retried.
No real waits."""

from __future__ import annotations

import threading

import pytest

import rr_recheck
from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerUnreadable
from test_sweepfix_c3_recheck_sync import CursorOnlyIndex

PAGE = rr_recheck.READ_PAGE


class Clock:
    def __init__(self) -> None:
        self.t = 50.0

    def __call__(self) -> float:
        return self.t


class Stepping:
    """``total`` entries; every read advances the fake clock by ``step`` and records the budget it was given."""

    def __init__(self, clock, total, step, deadline_s=10.0):
        self.clock, self.total, self.step, self.deadline_s, self.budgets = clock, total, step, deadline_s, []

    def read_events(self, after, limit, budget=None):
        self.budgets.append(budget)
        self.clock.t += self.step
        start = 0 if after is None else after + 1
        return [{"seq": s} for s in range(start, min(self.total, start + limit))]


def _svc(led, clock, d=1.0):
    svc = rr_recheck.RecheckService(ledger=led, sync_deadline_s=d, monotonic=clock)
    svc._index = CursorOnlyIndex()
    return svc


def _err(fn):
    with pytest.raises(rr_recheck.RecheckError) as e:
        fn()
    return e.value


def test_a_page_starts_with_exactly_the_last_pages_time_left_and_not_with_less():
    clock = Clock()
    led = Stepping(clock, 100 * PAGE, 0.25)
    svc = _svc(led, clock)
    e = _err(svc._sync)
    assert (e.http_status, e.reason) == (503, "LEDGER_UNAVAILABLE") and "progress is kept" in e.message
    assert led.budgets == [1.0, 0.75, 0.5, 0.25]
    assert svc._index.cursor == 4 * PAGE - 1


def test_a_leader_at_its_deadline_to_the_tick_reads_nothing():
    clock = Clock()
    led = Stepping(clock, 3, 0.0)
    svc = _svc(led, clock)
    e = _err(lambda: svc._read_to_end(led.read_events, rr_recheck._TAILS[1], clock.t))
    assert e.reason == "LEDGER_UNAVAILABLE" and led.budgets == []


def test_a_reader_without_budgets_is_never_estimated():
    clock = Clock()

    class Plain:
        reads = 0

        def read_events(self, after, limit):
            Plain.reads += 1
            clock.t += 0.4
            start = 0 if after is None else after + 1
            return [{"seq": s} for s in range(start, min(2 * PAGE + 3, start + limit))]
    svc = _svc(Plain(), clock)
    svc._sync()                                        # pages start with 1.0, 0.6 and 0.2 s left
    assert Plain.reads == 3 and svc._index.cursor == 2 * PAGE + 2


class FailFirst:
    """The first read waits for ``gate``, moves the fake clock to ``at`` and fails with ``error``; later reads
    return a short page."""

    def __init__(self, clock, at, error, deadline_s):
        self.clock, self.at, self.error, self.deadline_s = clock, at, error, deadline_s
        self.gate, self.reads, self.lock = threading.Event(), 0, threading.Lock()

    def read_events(self, after, limit, budget=None):
        with self.lock:
            self.reads += 1
            n = self.reads
        if n == 1:
            assert self.gate.wait(5)
            self.clock.t = self.at
            raise self.error
        return [{"seq": 0}]


def _leader_and_waiter(svc, led):
    joined = threading.Event()
    orig = svc._await_flight
    svc._await_flight = lambda fl, timeout: (joined.set(), orig(fl, timeout))[1]
    got = {}

    def run(name):
        try:
            svc._sync()
            got[name] = "ok"
        except rr_recheck.RecheckError as e:
            got[name] = e.reason
    lt = threading.Thread(target=run, args=("leader",), daemon=True)
    lt.start()
    while led.reads == 0:
        threading.Event().wait(0.005)
    wt = threading.Thread(target=run, args=("waiter",), daemon=True)
    wt.start()
    assert joined.wait(5)
    led.gate.set()
    lt.join(5)
    wt.join(5)
    return got


def test_a_waiter_with_exactly_one_page_read_left_retries():
    clock = Clock()
    led = FailFirst(clock, clock.t + 3.0, LedgerUnreadable("down"), deadline_s=2.0)
    svc = _svc(led, clock, d=5.0)                      # the waiter has 5 - 3 = 2 s left: exactly one page read
    got = _leader_and_waiter(svc, led)
    assert got == {"leader": "LEDGER_UNAVAILABLE", "waiter": "ok"} and led.reads == 2


def test_a_waiter_with_just_under_one_page_read_left_does_not_retry():
    clock = Clock()
    led = FailFirst(clock, clock.t + 3.25, LedgerUnreadable("down"), deadline_s=2.0)
    svc = _svc(led, clock, d=5.0)
    got = _leader_and_waiter(svc, led)
    assert got == {"leader": "LEDGER_UNAVAILABLE", "waiter": "LEDGER_UNAVAILABLE"} and led.reads == 1


def test_a_flight_that_failed_on_an_unreadable_entry_is_not_retried():
    clock = Clock()

    class Bad(FailFirst):
        def read_events(self, after, limit, budget=None):
            with self.lock:
                self.reads += 1
                n = self.reads
            if n == 1:
                assert self.gate.wait(5)
                return [{"seq": "not-a-seq"}]
            return [{"seq": 0}]
    led = Bad(clock, 0, None, deadline_s=0.5)
    svc = rr_recheck.RecheckService(ledger=led, sync_deadline_s=5.0, monotonic=clock)   # the real index
    got = _leader_and_waiter(svc, led)
    assert got == {"leader": "LEDGER_STATE_UNREADABLE", "waiter": "LEDGER_STATE_UNREADABLE"} and led.reads == 1


DEF = rr_recheck.PAGE_READ_S


@pytest.mark.parametrize("stated,want", [(0.5, 0.5), (3, 3), (0, DEF), (-1.0, DEF), (True, DEF), ("2", DEF),
                                         (None, DEF)])
def test_one_page_read_is_the_ledger_clients_stated_deadline_or_the_default(stated, want):
    led = type("L", (), {"read_events": staticmethod(lambda a, b: []), "deadline_s": stated})()
    assert rr_recheck.RecheckService(ledger=led)._page_read_s() == want


def test_the_default_page_read_is_the_http_ledgers_default_deadline():
    assert rr_recheck.PAGE_READ_S == 10.0 == HttpLedger("http://127.0.0.1:9", Secret("t")).deadline_s
    led = type("L", (), {"read_events": staticmethod(lambda a, b: [])})()
    assert rr_recheck.RecheckService(ledger=led)._page_read_s() == 10.0


def test_a_waiter_that_retried_into_another_callers_flight_does_not_retry_again():
    """W shares flight 1 (fails), retries by JOINING flight 2 that Y leads (fails too): W answers the failure; it
    never starts a third flight (at most one retry, whether it leads or shares the new flight)."""
    gates = [threading.Event(), threading.Event()]
    entered = [threading.Event(), threading.Event()]
    lk = threading.Lock()
    n = [0]

    class Led:
        deadline_s = 0.2

        def read_events(self, after, limit, budget=None):
            with lk:
                i = n[0]
                n[0] += 1
            if i < 2:
                entered[i].set()
                assert gates[i].wait(5)
                raise LedgerUnreadable("down")
            return [{"seq": 0}]

    svc = rr_recheck.RecheckService(ledger=Led(), sync_deadline_s=5.0)
    svc._index = CursorOnlyIndex()
    orig = svc._await_flight
    calls, got = [0], {}

    def run(name):
        try:
            svc._sync()
            got[name] = "ok"
        except rr_recheck.RecheckError as e:
            got[name] = e.reason

    def spy(fl, timeout):
        if threading.current_thread().name != "W":
            return orig(fl, timeout)
        calls[0] += 1
        res = orig(fl, timeout)
        if calls[0] == 1:                               # flight 1 ended: Y leads flight 2 before W looks again
            threading.Thread(target=run, args=("Y",), name="Y", daemon=True).start()
            assert entered[1].wait(5)
        return res
    svc._await_flight = spy
    lt = threading.Thread(target=run, args=("L",), name="L", daemon=True)
    lt.start()
    assert entered[0].wait(5)
    wt = threading.Thread(target=run, args=("W",), name="W", daemon=True)
    wt.start()
    while calls[0] == 0:
        threading.Event().wait(0.005)
    gates[0].set()
    while calls[0] < 2:
        threading.Event().wait(0.005)
    gates[1].set()
    wt.join(5)
    lt.join(5)
    assert got.get("W") == "LEDGER_UNAVAILABLE" and n[0] == 2, (got, n)
