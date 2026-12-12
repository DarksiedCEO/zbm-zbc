"""rt-blackout on integration-7 7022743, findings H1, R2 and R4 (rr_fix): the rules, written before the fix (falcon).

- H1 (C3): every rr_fix request has ONE overall deadline (``REQUEST_DEADLINE_S``, 10 s in production) that covers
  waiting for the client's lock AND every ledger call it makes (catch-up, record, read-back). A request that cannot
  get the client's lock within what is left is refused at once with 503 FIX_BUSY. Same-client callers on a stalled
  ledger each answer within ONE deadline (plus scheduling slack), never N x 10 s; a record then read-back chain
  shares the one deadline (never 10 s + 10 s).
- R2 (C3): the catch-up read stops at a page cap (``MAX_CATCHUP_PAGES``) and at the request's deadline. Past either
  it refuses with a code (503 LEDGER_READ_INCOMPLETE / LEDGER_UNAVAILABLE), never a truncated answer; what it read is
  kept, so the next request continues from there.
- R4 (C5): "a dripping ledger is 503 at 10 s" (wiring-lane-b.md) holds for a whole fixer request through the route.
- Concurrency (the catch-up is read off the client's lock): under concurrent same-client actions on a slow, flapping
  ledger, at most one approval and one applied record are accepted per plan, every answer is a success or a coded
  refusal inside the deadline, and a fresh process folding the ledger agrees with the live one.
- ``HttpLedger`` calls accept a ``budget`` (seconds) that can only shorten the call's own overall deadline.

The deadline is scaled down (``D``) through the module constant; fakes and loopback only."""

from __future__ import annotations

import random
import socket
import threading
import time

import pytest
from test_rr_fix_revenant import APPROVAL, DEAD, World
from test_rr_fix_revenant import A as OPT_A

from rr_fix import service as fix_service
from rr_fix import state as S
from rr_fix.errors import FixError
from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerNotRecorded, LedgerUnreadable

D = 0.6                     # the scaled request deadline (production: 10 s)
SLACK = 0.45                # scheduling slack on a shared 2-core box


def _budgeted(own: float, budget) -> float:
    """How long a call with its own overall deadline ``own`` may run when the caller gives ``budget``."""
    return own if budget is None else max(0.0, min(own, budget))


class Hole:
    """A black-holed ledger with HttpLedger's shape: every call stalls for its overall deadline (``own``, cut short
    by a ``budget``), then fails."""

    accepts_budget = True

    def __init__(self, own: float = D) -> None:
        self.own, self.reads, self.lock = own, 0, threading.Lock()

    def read_events(self, after, limit, budget=None):
        with self.lock:
            self.reads += 1
        time.sleep(_budgeted(self.own, budget))
        raise LedgerUnreadable("black hole")

    def record(self, event_id, event_type, subject_id, payload, summary, budget=None):
        time.sleep(_budgeted(self.own, budget))
        raise LedgerNotRecorded("black hole")


class Backlog:
    """``total`` well-formed rr_fix entries of another client (pending markers for that client only), each page
    taking ``pause`` seconds (cut short by a budget: then the read fails, as HttpLedger's watchdog does)."""

    accepts_budget = True

    def __init__(self, total: int, pause: float = 0.0) -> None:
        self.total, self.pause, self.reads, self.lock = total, pause, 0, threading.Lock()

    def read_events(self, after, limit, budget=None):
        with self.lock:
            self.reads += 1
        if budget is not None and budget < self.pause:
            time.sleep(max(0.0, budget))
            raise LedgerUnreadable("cut at the caller's deadline")
        time.sleep(self.pause)
        start = 0 if after is None else after + 1
        return [{"kind": "event", "department": "rr_fix", "subject_id": "client-other", "seq": s}
                for s in range(start, min(self.total, start + limit))]

    def record(self, *a, **k):
        raise AssertionError("no writes here")


class Slowed:
    """Delegates to a ContractLedger; every call first takes ``delay`` (a random one when ``rnd`` is set); a call
    whose budget is shorter than its delay waits out the budget and fails without reaching the inner ledger."""

    accepts_budget = True

    def __init__(self, inner, delay: float, rnd: random.Random | None = None, stall_p: float = 0.0) -> None:
        self.inner, self.delay, self.rnd, self.stall_p = inner, delay, rnd, stall_p
        self.lock = threading.Lock()

    def _wait(self, budget) -> bool:
        with self.lock:
            d = self.delay if self.rnd is None else self.rnd.uniform(0, self.delay)
            if self.rnd is not None and self.rnd.random() < self.stall_p:
                d = 10 * D                                   # a stalled connection: only the budget ends it
        if budget is not None and budget < d:
            time.sleep(max(0.0, budget))
            return False
        time.sleep(d)
        return True

    def read_events(self, after, limit, budget=None):
        if not self._wait(budget):
            raise LedgerUnreadable("cut")
        return self.inner.read_events(after, limit)

    def record(self, event_id, event_type, subject_id, payload, summary, budget=None):
        if not self._wait(budget):
            raise LedgerNotRecorded("cut")
        self.inner.record(event_id, event_type, subject_id, payload, summary)


@pytest.fixture
def scaled(monkeypatch):
    monkeypatch.setattr(fix_service, "REQUEST_DEADLINE_S", D, raising=False)


def _fixer(ledger) -> fix_service.FixPlanService:
    svc = fix_service.FixPlanService(store=None, ledger=ledger, gate=None)
    svc._clients["acme"] = S.Client()
    svc._clients["beta"] = S.Client()
    return svc


def _timed(fn):
    t0 = time.monotonic()
    try:
        res = ("ok", fn())
    except FixError as e:
        res = (e.code, e.http_status)
    return res, time.monotonic() - t0


def _concurrently(calls, offsets):
    out, ths = {}, []
    t0 = time.monotonic()

    def run(i, fn, off):
        time.sleep(max(0.0, t0 + off - time.monotonic()))
        out[i] = _timed(fn)
    for i, (fn, off) in enumerate(zip(calls, offsets)):
        ths.append(threading.Thread(target=run, args=(i, fn, off), daemon=True))
    for t in ths:
        t.start()
    for t in ths:
        t.join(20 * D)
    return [out.get(i) for i in range(len(calls))]


# ---- H1: one overall deadline per request, lock wait included -------------------------------------------------

def test_h1_same_client_callers_on_a_black_holed_ledger_each_answer_within_one_deadline(scaled):
    svc = _fixer(Hole())
    got = _concurrently([lambda: svc.get("acme", "plan-x")] * 5, [0, 0.02, 0.04, 0.06, 0.08])
    assert all(r is not None for r in got), "a caller never answered"
    for (res, took) in got:
        assert res[1] == 503 and res[0] in ("LEDGER_UNAVAILABLE", "FIX_BUSY"), res
        assert took <= D + SLACK, f"a same-client caller waited {took:.2f} s (deadline {D} s): {got}"


def test_h1_a_request_that_cannot_get_the_clients_lock_in_time_is_refused_fix_busy(scaled):
    svc = _fixer(Backlog(0))
    st = svc._clients["acme"]
    assert st.lock.acquire(timeout=1)                # another request holds the client (e.g. mid-write)
    try:
        got = _concurrently([lambda: svc.get("acme", "plan-x")], [0])
    finally:
        st.lock.release()
    (res, took), = got
    assert res == ("FIX_BUSY", 503), res
    assert D - 0.05 <= took <= D + SLACK, took
    assert FixError("FIX_BUSY").detail()["code"] == "FIX_BUSY"


def test_h1_another_client_is_never_held_by_a_busy_client(scaled):
    svc = _fixer(Backlog(0))
    assert svc._clients["acme"].lock.acquire(timeout=1)
    try:
        (res, took), = _concurrently([lambda: svc.get("beta", "plan-x")], [0])
    finally:
        svc._clients["acme"].lock.release()
    assert res == ("PLAN_NOT_FOUND", 404) and took < D / 2, (res, took)


def test_h1_a_record_then_read_back_chain_shares_one_deadline_through_the_route(scaled, tmp_path, monkeypatch):
    """R4 too: a fixer request on a ledger that answers slowly (each call 0.7 x the deadline) is 503 at the deadline
    through the route, never deadline x 3 (catch-up, record, read-back)."""
    world = World(tmp_path, monkeypatch)
    world.set_catalog(world.pre)
    fid = world.finding(DEAD)
    inner = world.ledger
    world.ledger = Slowed(inner, 0.7 * D)
    world.restart()
    t0 = time.monotonic()
    r = world.plan(fid, OPT_A)
    took = time.monotonic() - t0
    assert r.status_code == 503 and r.json()["detail"]["code"] in (
        "LEDGER_UNAVAILABLE", "LEDGER_READ_INCOMPLETE", "FIX_BUSY"), r.text
    assert took <= D + SLACK, f"one request held {took:.2f} s (deadline {D} s)"
    world.ledger = inner                            # the ledger recovers: the same request works, nothing is stuck
    world.restart()
    r2 = world.plan(fid, OPT_A)
    assert r2.status_code in (200, 201), r2.text


def test_h1_a_request_with_no_time_left_writes_nothing(scaled, tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    world.set_catalog(world.pre)
    fid = world.finding(DEAD)
    inner = world.ledger
    world.ledger = Slowed(inner, 1.2 * D)           # the catch-up alone uses the whole deadline
    world.restart()
    before = len(inner.entries)
    r = world.plan(fid, OPT_A)
    assert r.status_code == 503, r.text
    assert len(inner.entries) == before, "a request past its deadline still wrote to the ledger"


# ---- R2: page cap and deadline on the catch-up read; never truncation ----------------------------------------

def test_r2_the_catch_up_stops_at_the_page_cap_with_a_code_and_keeps_its_progress(scaled, monkeypatch):
    monkeypatch.setattr(fix_service, "READ_PAGE", 5)
    monkeypatch.setattr(fix_service, "MAX_CATCHUP_PAGES", 3, raising=False)
    led = Backlog(40)                                 # 8 full pages + the empty end page
    svc = _fixer(led)
    with pytest.raises(FixError) as e:
        svc.get("acme", "plan-x")
    assert (e.value.code, e.value.http_status) == ("LEDGER_READ_INCOMPLETE", 503)
    assert led.reads == 3 and svc._cursor == 14       # progress kept: the next request continues from here
    codes = []
    for _ in range(4):
        try:
            svc.get("acme", "plan-x")
        except FixError as x:
            codes.append(x.code)
    assert codes == ["LEDGER_READ_INCOMPLETE", "PLAN_NOT_FOUND", "PLAN_NOT_FOUND", "PLAN_NOT_FOUND"], codes
    assert svc._cursor == 39


def test_r2_a_slow_backlog_is_bounded_by_the_request_deadline(scaled, monkeypatch):
    monkeypatch.setattr(fix_service, "READ_PAGE", 5)
    led = Backlog(50, pause=0.3 * D)                  # 10 full pages, each 0.3 x the deadline
    svc = _fixer(led)
    (res, took), = _concurrently([lambda: svc.get("acme", "plan-x")], [0])
    assert res[1] == 503 and res[0] in ("LEDGER_UNAVAILABLE", "LEDGER_READ_INCOMPLETE"), res
    assert took <= D + SLACK, f"the catch-up held one request {took:.2f} s (deadline {D} s)"
    assert led.reads <= 5


def test_r2_two_clients_and_a_second_same_client_call_on_a_slow_backlog_all_answer_in_time(scaled, monkeypatch):
    """so_rrfix_backlog, scaled: acme and beta at 0, acme again a little later; nobody waits past one deadline."""
    monkeypatch.setattr(fix_service, "READ_PAGE", 5)
    svc = _fixer(Backlog(50, pause=0.3 * D))
    got = _concurrently([lambda: svc.get("acme", "p"), lambda: svc.get("beta", "p"), lambda: svc.get("acme", "p")],
                        [0, 0.01, 0.1])
    for res, took in got:
        assert res[1] == 503 and took <= D + SLACK, got


# ---- concurrency: the catch-up is off the client's lock; the fold still decides ------------------------------

def _approve(world, plan, who):
    return lambda: world.fixer.approve("acme", plan["plan_id"], plan["plan_sha256"], who, APPROVAL)


def _applied(world, plan, who):
    keys = [s["idempotency_key"] for s in plan["steps"] if s["kind"] == "change"]
    return lambda: world.fixer.record_applied("acme", plan["plan_id"], plan["plan_sha256"], keys, who, world.now,
                                              APPROVAL)


@pytest.mark.parametrize("seed", range(6))
def test_concurrent_same_client_actions_on_a_flapping_ledger_accept_one_approval_and_one_applied(
        scaled, tmp_path, monkeypatch, seed):
    world = World(tmp_path, monkeypatch)
    world.set_catalog(world.pre)
    fid = world.finding(DEAD)
    plan = world.plan(fid, OPT_A).json()["plan"]
    inner = world.ledger
    rnd = random.Random(seed)
    world.ledger = Slowed(inner, 0.15 * D, rnd=rnd, stall_p=0.15)
    world.restart()                                   # a fresh process on the slow ledger
    calls = []
    for i in range(12):
        kind = rnd.choice(["approve", "approve", "applied", "get"])
        if kind == "approve":
            calls.append(_approve(world, plan, f"op-{i % 3}"))
        elif kind == "applied":
            calls.append(_applied(world, plan, f"op-d{i % 2}"))
        else:
            calls.append(lambda: world.fixer.get("acme", plan["plan_id"]))
    got = _concurrently(calls, [rnd.uniform(0, 0.3) for _ in calls])
    for res, took in got:
        assert took <= D + SLACK, f"an action took {took:.2f} s: {got}"
        assert res[0] == "ok" or isinstance(res[1], int) and 400 <= res[1] <= 503, res
    ev = [e for e in inner.entries if e["subject_id"] == "acme"]
    live = fix_service.FixPlanService(store=world.fixer._store, ledger=inner, gate=world.fixer._gate,
                                      now=lambda: world.now)
    view = live.get("acme", plan["plan_id"])           # a fresh process folds the whole ledger
    st = live._clients["acme"]
    e = st.plans[plan["plan_id"]]
    approvers = {a.approver for a in e.approvals}
    assert len(e.approvals) <= 1 and len(approvers) <= 1, "two approvals accepted for one plan"
    assert view["state"] in ("ready", "approved", "applied")
    assert (view["applied"] is not None) == (view["state"] == "applied")
    applied_events = [x for x in ev if x["event_type"] == S.EV_APPLIED]
    assert len([x for x in applied_events if x["event_id"] not in st.inert]) <= 1, "two applied records accepted"
    world.ledger = inner                              # the live process, on a healthy ledger, agrees with the fold
    world.fixer._ledger = inner
    again = world.fixer.get("acme", plan["plan_id"])
    assert again["state"] == view["state"] and again["approval"] == view["approval"]
    assert again["applied"] == view["applied"]


# ---- HttpLedger: a budget only shortens the call's own deadline ------------------------------------------------

class _BlackHole:
    """A loopback server that accepts and never answers (closed at the end of the test)."""

    def __init__(self) -> None:
        self.ls = socket.socket()
        self.ls.bind(("127.0.0.1", 0))
        self.ls.listen(16)
        self.url = f"http://127.0.0.1:{self.ls.getsockname()[1]}"

    def close(self) -> None:
        self.ls.close()


@pytest.fixture
def hole():
    h = _BlackHole()
    yield h
    h.close()


def test_http_ledger_budget_cuts_a_read_and_a_record_short(hole, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "*")
    led = HttpLedger(hole.url, Secret("t"), timeout=5.0, department="rr_fix")
    assert led.accepts_budget is True and led.deadline_s == 10.0
    t0 = time.monotonic()
    with pytest.raises(LedgerUnreadable):
        led.read_events(None, 10, budget=0.3)
    assert time.monotonic() - t0 < 1.5
    t0 = time.monotonic()
    with pytest.raises(LedgerNotRecorded):
        led.record("rrx2.e.1", "rr_fix_plan_created", "acme", {}, "s", budget=0.3)
    assert time.monotonic() - t0 < 1.5


def test_http_ledger_no_budget_left_fails_without_connecting(monkeypatch):
    seen = []

    class T:
        def handle_request(self, request):
            seen.append(request)
            raise AssertionError("connected")

        def close(self):
            pass
    led = HttpLedger("http://127.0.0.1:9", Secret("t"), transport=T(), department="rr_fix")
    for b in (0, 0.0, -1.0):
        with pytest.raises(LedgerUnreadable):
            led.read_events(None, 10, budget=b)
        with pytest.raises(LedgerNotRecorded):
            led.record("rrx2.e.1", "rr_fix_plan_created", "acme", {}, "s", budget=b)
    assert seen == []


@pytest.mark.parametrize("bad", [True, False, "1", float("nan"), float("inf"), None.__class__])
def test_http_ledger_refuses_a_budget_that_is_not_a_finite_number(bad):
    led = HttpLedger("http://127.0.0.1:9", Secret("t"), department="rr_fix")
    with pytest.raises(ValueError):
        led.read_events(None, 10, budget=bad)
    with pytest.raises(ValueError):
        led.record("rrx2.e.1", "rr_fix_plan_created", "acme", {}, "s", budget=bad)


def test_r2_a_page_is_not_started_when_less_time_is_left_than_the_last_page_took(scaled, monkeypatch):
    monkeypatch.setattr(fix_service, "READ_PAGE", 5)
    led = Backlog(50, pause=0.3 * D)                  # pages end at 0.3D, 0.6D, 0.9D: 0.1D left for a 4th
    svc = _fixer(led)
    with pytest.raises(FixError) as e:
        svc.get("acme", "plan-x")
    assert e.value.code == "LEDGER_READ_INCOMPLETE"
    assert led.reads == 3 and svc._cursor == 14, (led.reads, svc._cursor)
