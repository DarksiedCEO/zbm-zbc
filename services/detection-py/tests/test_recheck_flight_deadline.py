"""rt-blackout on integration-7 7022743, findings R1/R3 and Q-SF4-2 (rr_recheck single-flight read): the rules,
written before the fix (falcon).

- R1/R3 (C3): the flight's leader keeps its OWN deadline: it checks the clock before it starts a page and gives the
  page only what is left (``budget`` on a ledger client that takes one, as HttpLedger does), so a leader never answers
  past ``sync_deadline_s`` (it overran by about one page, 2 s in so_backlog).
- Q-SF4-2: a waiter refused only because the flight it shared failed retries ONCE, as the leader of or a sharer in a
  NEW flight (the existing single-flight), and only when its own time left is at least one page read (the ledger
  client's overall call deadline, ``deadline_s``). Never two live flights; the leader never retries; a waiter with
  less time left gets the shared failure with its own tail.

Fakes only."""

from __future__ import annotations

import random
import threading
import time

import rr_recheck
from store_connector.ledger import LedgerUnreadable
from test_sweepfix_c3_recheck_sync import CursorOnlyIndex

PAGE = rr_recheck.READ_PAGE


class Paged:
    """``total`` entries (seq 0..total-1); every read takes ``pause`` s, cut short by a budget (then it fails, as
    HttpLedger's watchdog does). ``fail`` (a list of bools, consumed per read) makes a read fail at once."""

    accepts_budget = True

    def __init__(self, total, pause=0.0, deadline_s=10.0, fail=()):
        self.total, self.pause, self.deadline_s = total, pause, deadline_s
        self.fail, self.reads, self.budgets, self.lock = list(fail), 0, [], threading.Lock()

    def read_events(self, after, limit, budget=None):
        with self.lock:
            self.reads += 1
            self.budgets.append(budget)
            bad = self.fail.pop(0) if self.fail else False
        if bad:
            raise LedgerUnreadable("down")
        if budget is not None and budget < self.pause:
            time.sleep(max(0.0, budget))
            raise LedgerUnreadable("cut at the caller's deadline")
        time.sleep(self.pause)
        start = 0 if after is None else after + 1
        return [{"seq": s} for s in range(start, min(self.total, start + limit))]

    def record(self, *a, **k):
        raise AssertionError("no writes")


def _svc(led, d):
    svc = rr_recheck.RecheckService(ledger=led, sync_deadline_s=d)
    svc._index = CursorOnlyIndex()
    return svc


def _sync(svc, after_write=False):
    t0 = time.monotonic()
    try:
        svc._sync(after_write=after_write)
        res = "ok"
    except rr_recheck.RecheckError as e:
        res = (e.http_status, e.reason, e.message)
    return res, time.monotonic() - t0


# ---- R1/R3: the leader keeps its own deadline -----------------------------------------------------------------

def test_r1_a_multi_page_leader_never_answers_past_its_own_deadline():
    led = Paged(10 * PAGE, pause=0.45)               # pages start at 0, 0.45, 0.9: the third would end at 1.35
    svc = _svc(led, 1.0)
    res, took = _sync(svc)
    assert res[:2] == (503, "LEDGER_UNAVAILABLE"), res
    assert took <= 1.0 + 0.15, f"the leader answered {took:.2f} s after it began (deadline 1.0 s)"
    assert svc._index.cursor == 2 * PAGE - 1          # the two whole pages are kept
    assert svc._flight is None


def test_r1_every_page_gets_only_the_time_left():
    led = Paged(10 * PAGE, pause=0.05)
    svc = _svc(led, 0.4)
    _sync(svc)
    got = [b for b in led.budgets]
    assert all(b is not None for b in got), got
    assert all(0 < b <= 0.4 for b in got) and got == sorted(got, reverse=True), got


def test_r1_a_ledger_client_without_budgets_is_still_read_unchanged():
    class Plain:
        def __init__(self):
            self.reads = 0

        def read_events(self, after, limit):
            self.reads += 1
            start = 0 if after is None else after + 1
            return [{"seq": s} for s in range(start, min(3, start + limit))]
    led = Plain()
    svc = _svc(led, 1.0)
    assert _sync(svc)[0] == "ok" and svc._index.cursor == 2 and led.reads == 1


# ---- Q-SF4-2: one retry for a waiter with time left ------------------------------------------------------------

def _leader_then_waiter(svc, led_gate, after_write=False):
    """Start a leader whose first read waits for ``led_gate``; then a waiter that joins its flight."""
    joined = threading.Event()
    orig = svc._await_flight

    def watched(fl, timeout):
        joined.set()
        return orig(fl, timeout)
    svc._await_flight = watched
    got = {}
    lt = threading.Thread(target=lambda: got.__setitem__("leader", _sync(svc)[0]), daemon=True)
    lt.start()
    time.sleep(0.05)
    wt = threading.Thread(target=lambda: got.__setitem__("waiter", _sync(svc, after_write)[0]), daemon=True)
    wt.start()
    assert joined.wait(5)
    led_gate.set()
    lt.join(5)
    wt.join(5)
    return got


class GatedFirst(Paged):
    """Paged; the first read waits for ``gate`` (the waiter has joined), then fails."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.gate = threading.Event()

    def read_events(self, after, limit, budget=None):
        with self.lock:
            first = self.reads == 0
        if first:
            assert self.gate.wait(5)
            with self.lock:
                self.reads += 1
            raise LedgerUnreadable("the leader's connection broke")
        return super().read_events(after, limit, budget)


def test_qsf42_a_waiter_with_a_page_read_left_retries_once_in_a_new_flight_and_succeeds():
    led = GatedFirst(3, deadline_s=0.5)
    svc = _svc(led, 5.0)
    got = _leader_then_waiter(svc, led.gate)
    assert got["leader"][:2] == (503, "LEDGER_UNAVAILABLE"), got     # the leader never retries
    assert got["waiter"] == "ok", got
    assert led.reads == 2 and svc._index.cursor == 2 and svc._flight is None


def test_qsf42_a_waiter_with_less_than_a_page_read_left_shares_the_failure_with_its_own_tail():
    led = GatedFirst(3, deadline_s=10.0)              # one page read may take 10 s; the waiter has 5 s at most
    svc = _svc(led, 5.0)
    got = _leader_then_waiter(svc, led.gate, after_write=True)
    assert got["waiter"][:2] == (503, "LEDGER_UNAVAILABLE") and "may be recorded" in got["waiter"][2], got
    assert "nothing was stored" in got["leader"][2]
    assert led.reads == 1, "a waiter without a page read's time left retried"


def test_qsf42_at_most_one_retry():
    led = GatedFirst(3, deadline_s=0.2, fail=[True, True, True])   # after the gated first read, every read fails
    svc = _svc(led, 5.0)
    got = _leader_then_waiter(svc, led.gate)
    assert got["waiter"][:2] == (503, "LEDGER_UNAVAILABLE"), got
    assert led.reads == 2, f"{led.reads} reads: a waiter retried more than once"


def test_qsf42_retries_never_make_two_live_flights_and_every_ok_is_caught_up():
    """40 threads on a growing, flapping ledger; an instrumented _read_to_end counts leaders at once."""
    rnd = random.Random(7)
    lk = threading.Lock()
    state = {"in": 0, "max": 0, "total": 5}

    class Flappy:
        accepts_budget = True
        deadline_s = 0.01

        def read_events(self, after, limit, budget=None):
            with lk:
                bad = rnd.random() < 0.4
                total = state["total"]
                pause = rnd.uniform(0, 0.004)
            time.sleep(pause)
            if bad:
                raise LedgerUnreadable("flap")
            start = 0 if after is None else after + 1
            return [{"seq": s} for s in range(start, min(total, start + limit))]

    svc = _svc(Flappy(), 0.3)
    orig = svc._read_to_end

    def rte(read, tail, end):
        with lk:
            state["in"] += 1
            state["max"] = max(state["max"], state["in"])
        try:
            return orig(read, tail, end)
        finally:
            with lk:
                state["in"] -= 1
    svc._read_to_end = rte
    stale, outcomes = [], []

    def worker():
        for _ in range(25):
            with lk:
                state["total"] += 1
                need = state["total"] - 1
            res, _ = _sync(svc)
            outcomes.append(res if res == "ok" else res[1])
            if res == "ok" and svc._index.cursor < need:
                stale.append((need, svc._index.cursor))
    ths = [threading.Thread(target=worker, daemon=True) for _ in range(40)]
    for t in ths:
        t.start()
    for t in ths:
        t.join(60)
    assert state["max"] == 1, "two flights were live at once"
    assert stale == [] and svc._flight is None
    assert set(outcomes) <= {"ok", "LEDGER_UNAVAILABLE"} and "ok" in outcomes


def test_r3_a_page_is_not_started_when_less_time_is_left_than_the_last_page_took():
    """A page cut at the deadline is wasted ledger work and wasted progress: once a page of this flight took t, the
    leader starts the next one only with at least t left (it refuses earlier instead, progress kept)."""
    led = Paged(10 * PAGE, pause=0.3)                 # pages end at 0.3, 0.6, 0.9; 0.1 s would be left for a 4th
    svc = _svc(led, 1.0)
    res, took = _sync(svc)
    assert res[:2] == (503, "LEDGER_UNAVAILABLE") and "progress is kept" in res[2], res
    assert led.reads == 3, f"{led.reads} reads: a page was started that could not finish in the time left"
    assert svc._index.cursor == 3 * PAGE - 1 and took < 1.0
