"""Deterministic edges of the rr_fix per-request deadline (rt-blackout int7 H1/R2), on a fake clock: the boundaries the
timing tests in test_rrfix_lock_deadline.py cannot hit exactly (a deadline reached to the exact tick, a page that
took exactly the time left), the deadline setting's validation and the pinned constants. ``fix_service.time`` is
replaced by a fake whose ``monotonic`` the fake ledger advances; no real waits."""

from __future__ import annotations

import threading

import pytest

import rr_recheck
from rr_fix import service as fix_service
from rr_fix import state as S
from rr_fix.errors import FixError
from store_connector.ledger import LedgerNotRecorded


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def monotonic(self) -> float:
        return self.t


class Paging:
    """``total`` other-client entries; every read advances the fake clock by ``step`` and records its budget."""

    def __init__(self, clock: Clock, total: int, step: float) -> None:
        self.clock, self.total, self.step, self.budgets, self.records = clock, total, step, [], []

    def read_events(self, after, limit, budget=None):
        self.budgets.append(budget)
        self.clock.t += self.step
        start = 0 if after is None else after + 1
        return [{"kind": "event", "department": "rr_fix", "subject_id": "client-other", "seq": s}
                for s in range(start, min(self.total, start + limit))]

    def record(self, *a, budget=None):
        self.records.append(budget)
        raise LedgerNotRecorded("not here")


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(fix_service, "time", c)
    monkeypatch.setattr(fix_service, "READ_PAGE", 5)
    return c


def _svc(led, deadline=1.0):
    svc = fix_service.FixPlanService(store=None, ledger=led, gate=None, deadline_s=deadline)
    svc._clients["acme"] = S.Client()
    return svc


def test_pages_run_until_the_time_left_is_less_than_the_last_page_took(clock):
    led = Paging(clock, 100, 0.25)                    # exact binary steps: pages end at .25 .5 .75 1.0
    svc = _svc(led)
    with pytest.raises(FixError) as e:
        svc.get("acme", "p")
    assert e.value.code == "LEDGER_READ_INCOMPLETE"
    assert led.budgets == [1.0, 0.75, 0.5, 0.25]      # the 4th page starts with exactly the last page's time left
    assert svc._cursor == 19


def test_a_request_at_its_deadline_to_the_tick_reads_nothing_and_writes_nothing(clock):
    led = Paging(clock, 3, 0.0)
    svc = _svc(led)
    with svc._request():
        clock.t += 1.0                                # exactly the deadline: 0 s left
        with pytest.raises(FixError) as e:
            svc._catch_up()
        assert e.value.code == "LEDGER_READ_INCOMPLETE" and led.budgets == []
        st = svc._clients["acme"]
        with pytest.raises(FixError) as w:
            svc._write(st, "acme", "rrfp1-" + "a" * 40, "reselected", 1, "rrx2 reselected n=1", {})
        assert w.value.code == "LEDGER_UNAVAILABLE" and led.records == []


def test_a_write_gets_only_the_time_left(clock):
    led = Paging(clock, 0, 0.0)
    svc = _svc(led)
    st = svc._clients["acme"]
    with svc._request():
        clock.t += 0.75
        with pytest.raises(FixError):
            svc._write(st, "acme", "rrfp1-" + "a" * 40, "reselected", 1, "rrx2 reselected n=1", {})
    assert led.records == [0.25]


def test_the_lock_is_waited_for_only_the_time_left_and_never_without_a_bound(clock):
    led = Paging(clock, 0, 0.0)
    svc = _svc(led)
    seen = []

    class Lock:
        def acquire(self, blocking=True, timeout=-1):
            seen.append(timeout)
            return False

        def release(self):
            raise AssertionError("never acquired")
    svc._clients["acme"].lock = Lock()
    with pytest.raises(FixError) as e:
        svc.get("acme", "p")
    assert e.value.code == "FIX_BUSY" and seen == [1.0]


def test_the_lock_wait_past_the_deadline_is_zero_not_forever(clock):
    led = Paging(clock, 0, 0.0)
    svc = _svc(led)
    seen = []

    class Lock:
        def acquire(self, blocking=True, timeout=-1):
            seen.append(timeout)
            return False
    svc._clients["acme"].lock = Lock()
    orig = svc._catch_up

    def late_catch_up():
        orig()
        clock.t += 3.0                                # the catch-up ran past the deadline
    svc._catch_up = late_catch_up
    with pytest.raises(FixError) as e:
        svc.get("acme", "p")
    assert e.value.code == "FIX_BUSY" and seen == [0.0]


def test_the_lock_is_released_after_the_action_and_after_a_refusal(clock):
    led = Paging(clock, 0, 0.0)
    svc = _svc(led)
    st = svc._clients["acme"]
    with pytest.raises(FixError):
        svc.get("acme", "p")                         # PLAN_NOT_FOUND inside the lock
    assert st.lock.acquire(blocking=False)
    st.lock.release()


def test_nested_calls_share_the_outer_deadline_and_the_deadline_ends_with_the_request(clock):
    svc = _svc(Paging(clock, 0, 0.0))
    with svc._request():
        clock.t += 0.6
        with svc._request():
            assert svc._left() == pytest.approx(0.4)
        assert svc._left() == pytest.approx(0.4)
    assert svc._req.end is None
    with svc._request():
        assert svc._left() == pytest.approx(1.0)      # a new request: a new deadline


def test_each_thread_has_its_own_request_deadline(clock):
    svc = _svc(Paging(clock, 0, 0.0))
    got = []
    with svc._request():
        clock.t += 0.5
        th = threading.Thread(target=lambda: got.append(getattr(svc._req, "end", None)))
        th.start()
        th.join(5)
    assert got == [None]


@pytest.mark.parametrize("bad", [0, 0.0, -1, float("nan"), float("inf"), True, "10"])
def test_the_deadline_setting_must_be_a_finite_number_above_zero(bad):
    with pytest.raises(ValueError):
        fix_service.FixPlanService(store=None, ledger=None, gate=None, deadline_s=bad)


def test_the_default_deadline_and_page_cap_are_the_documented_ones():
    svc = fix_service.FixPlanService(store=None, ledger=None, gate=None)
    assert svc._deadline_s == fix_service.REQUEST_DEADLINE_S == 10.0
    assert fix_service.MAX_CATCHUP_PAGES == 120 == rr_recheck.MAX_SYNC_PAGES
    assert type(fix_service.FixPlanService(store=None, ledger=None, gate=None, deadline_s=3)._deadline_s) is float


def test_a_ledger_without_budgets_is_read_and_its_pages_are_never_estimated(clock):
    class Plain:
        def __init__(self):
            self.reads = 0

        def read_events(self, after, limit):
            self.reads += 1
            clock.t += 0.4                            # long pages; without budgets the estimate is not used
            start = 0 if after is None else after + 1
            return [{"kind": "event", "department": "rr_fix", "subject_id": "client-other", "seq": s}
                    for s in range(start, min(12, start + limit))]
    led = Plain()
    svc = _svc(led)
    with pytest.raises(FixError) as e:
        svc.get("acme", "p")
    assert e.value.code == "PLAN_NOT_FOUND" and led.reads == 3     # 0.4 + 0.4 + 0.4 s, the last starting at 0.2 left


def test_a_client_marked_broken_while_a_request_waits_for_its_lock_is_refused(monkeypatch):
    """The catch-up runs before the lock, so the broken check is made again once the lock is held: another request may
    have found an unreadable entry for this client meanwhile (it marks the client broken, then releases the lock)."""
    led = Paging(Clock(), 0, 0.0)
    svc = fix_service.FixPlanService(store=None, ledger=led, gate=None, deadline_s=5.0)
    st = svc._clients["acme"] = S.Client()
    assert st.lock.acquire(timeout=1)
    out = []
    waiting = threading.Event()
    orig = st.lock

    class Spy:
        def acquire(self, blocking=True, timeout=-1):
            waiting.set()
            return orig.acquire(blocking, timeout)

        def release(self):
            orig.release()
    st.lock = Spy()

    def run():
        try:
            svc.get("acme", "p")
            out.append("ok")
        except FixError as e:
            out.append(e.code)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    assert waiting.wait(5)
    st.broken = True
    orig.release()
    th.join(5)
    assert out == ["LEDGER_STATE_INVALID"]
