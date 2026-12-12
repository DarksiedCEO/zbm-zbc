"""Lane B fix round 6 (Dec 11 2026, AEGIS red team on 26e77d7): the rules, written before the fixes (falcon doctrine).

Each rule names its bug class (falcon C1-C8) and the red-team break it closes:

- R1 (C2, rt-gremlin g1): ``applied_at`` anywhere in pydantic's AwareDatetime range, at any offset, answers a coded 4xx,
  never a 500, and writes no ledger event.
- R2 (C2, rt-blackout b1): every fixer route maps every store-connector error (StoreError, every reason code) to the
  connector's own coded answer, never a 500. A GET after a restart rebuilds the plan from the held snapshot, so it is
  one of those routes.
- R3 (C3, rt-blackout b2): every ledger call has ONE overall deadline across its tries (connect, send, headers, body):
  a ledger that drips its answer is cut at the deadline, not held per byte; and no client waits on the service-wide
  ledger lock while another client's ledger read is on the network.
- R4 (C5, rt-counterfeit c1): an undone plan gets no success answer to create, approve or applied (409 PLAN_UNDONE),
  writes no event, and its GET carries no ``recheck_fix`` (nothing applied stands to be re-checked). Checked on the
  red team's sequence, after a restart, and over seeded random action sequences (state accumulates).
- R6 (C7, info): the re-check lines are complete (never cut) at the schema's longest ids, so the 500-character bound
  is a check that can fail.

Fakes only: FakeShopify over httpx.MockTransport, the ledger-rust-contract fake, local 127.0.0.1 fault servers.
"""

from __future__ import annotations

import copy
import random
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_lane_b_mutation_kills import _invariants
from test_rr_fix_revenant import AUTH, BOTH, DEAD, NOW, World, _code, _fixed
from test_rr_fix_revenant import A as OPT_A
from test_rr_fix_revenant import B as OPT_B

import api
from agents import broken_store_flows as bsf
from rr_fix import plan as P
from rr_fix import state as S
from rr_fix.gate import ApprovalGate
from rr_fix.service import FixPlanService
from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerNotRecorded, LedgerUnreadable
from store_connector.reasons import REASONS as STORE_REASONS
from store_connector.reasons import StoreError
from zbm_schema.catalog import CatalogMenuItem, CatalogProduct, CatalogVariant, StoreCatalog

DOC = Path(__file__).resolve().parents[3] / "docs" / "rr" / "wiring-lane-b.md"


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.set_catalog(w.pre)
    w.http = TestClient(api.app, raise_server_exceptions=False)     # a 500 is observed as the status a server sends
    return w


def _raw_applied(world: World, plan: dict, at: str):
    return world.http.post("/revenue-recovery/fix-plans/applied", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
        "step_keys": [s["idempotency_key"] for s in plan["steps"] if s["kind"] == "change"],
        "applied_by": "op-damon", "applied_at": at})


def _applied_events(world: World) -> list[str]:
    return [e["event_id"] for e in world.ledger.entries if ".applied." in e["event_id"]]


# ---- R1 (C2): applied_at at the edge of datetime's range -----------------------------------------------------------

@pytest.mark.parametrize("at", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00",
                                "0001-01-01T00:00:00+00:01", "9999-12-31T23:59:59-00:01",
                                "0001-01-01T00:30:00+23:59", "9999-12-31T23:00:00-23:59"])
def test_r1_applied_at_whose_utc_form_leaves_datetimes_range_is_422_never_500(world, at):
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    assert world.approve(a).status_code == 201
    r = _raw_applied(world, a, at)
    assert r.status_code == 422, r.text
    assert "Internal" not in r.text and at not in r.text                  # coded, and the input is never echoed
    assert _applied_events(world) == [] and world.get(a["plan_id"]).json()["state"] == "approved"
    ok = world.applied(a)                                                  # the plan is still usable
    assert ok.status_code == 201 and ok.json()["state"] == "applied"


def test_r1_the_service_itself_refuses_an_out_of_range_applied_at_with_a_code(world):
    """The route's model is not the only door: a direct caller of the service gets a FixError, never OverflowError."""
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    world.approve(a)
    edge = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=14)))
    from rr_fix.errors import FixError
    with pytest.raises(FixError) as e:
        world.fixer.record_applied("acme", a["plan_id"], a["plan_sha256"],
                                   [s["idempotency_key"] for s in P.change_steps(a)], "op-damon", edge,
                                   "approval-TESTONLY-not-a-secret")
    assert e.value.http_status == 422 and e.value.code == "APPLIED_AT_OUT_OF_RANGE"
    assert _applied_events(world) == []


def test_r1_seeded_random_applied_at_values_are_always_coded_and_never_recorded(world):
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    world.approve(a)
    rnd = random.Random(20261211)
    seen = set()
    for _ in range(60):
        edge = rnd.random() < 0.5                       # half the walk sits on the range's two ends
        year = rnd.choice([1, 9999]) if edge else rnd.choice([2, 99, 1970, 2025, 2027, 5000, 9998])
        day = ("01-01" if year == 1 else "12-31") if edge else rnd.choice(["01-01", "12-31", "06-15"])
        offset = rnd.choice([0, 1, -1, 59, -59, 14 * 60, -14 * 60, 23 * 60 + 59, -(23 * 60 + 59)])
        sign = "+" if offset >= 0 else "-"
        at = (f"{year:04d}-{day}T{rnd.choice(['00:00:00', '23:59:59', '12:00:00'])}"
              f"{sign}{abs(offset) // 60:02d}:{abs(offset) % 60:02d}")
        r = _raw_applied(world, a, at)
        assert r.status_code == 422, (at, r.status_code, r.text)
        seen.add(r.json()["detail"]["code"] if isinstance(r.json()["detail"], dict) else "validation")
    assert _applied_events(world) == []
    assert {"APPLIED_BEFORE_APPROVAL", "APPLIED_AT_IN_FUTURE", "validation"} <= seen    # and the out-of-range class


# ---- R2 (C2): store errors on every fixer route ---------------------------------------------------------------------

class _BrokenStore:
    def __init__(self, code: str) -> None:
        self.code = code

    def snapshot(self, client_id: str) -> bytes:
        raise StoreError(self.code)

    def sync(self, client_id: str) -> dict:
        raise StoreError(self.code)

    def status(self, client_id: str) -> dict:
        return {}


@pytest.mark.parametrize("code", sorted(STORE_REASONS))
def test_r2_every_fixer_route_answers_the_store_connectors_own_code_after_a_restart(world, monkeypatch, code):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    world.restart()                                          # nothing in memory: every route must read the snapshot
    monkeypatch.setattr(api, "STORE", _BrokenStore(code))
    want, body = StoreError(code).http_status, {"detail": StoreError(code).detail()}
    answers = {
        "create": world.plan(fid, OPT_B),
        "approve": world.approve(a),
        "applied": world.applied(a),
        "undo": world.undo(a),
        "get": world.get(a["plan_id"]),
    }
    for route, r in answers.items():
        assert r.status_code == want and r.json() == body, (route, r.status_code, r.text)
    assert len(world.ledger.entries) == 1                    # only the plan's created event: nothing was written


def test_r2_get_after_restart_before_the_store_synced_is_409_not_synced_like_approve(world, monkeypatch):
    """The red team's exact sequence (b1): restart, the store connector has no snapshot yet."""
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    world.restart()
    monkeypatch.setattr(api, "STORE", _BrokenStore("NOT_SYNCED"))
    g, ap = world.get(a["plan_id"]), world.approve(a)
    want = (409, {"detail": StoreError("NOT_SYNCED").detail()})
    assert (g.status_code, g.json()) == (ap.status_code, ap.json()) == want


# ---- R3 (C3): one overall deadline per ledger call, and no global lock across the network ------------------------

class _Faulty(BaseHTTPRequestHandler):
    """A local ledger fault server. Every wait ends when the fixture stops (``stop``), so no handler thread outlives
    the test (a handler still writing at interpreter shutdown aborts the process: census run 48881285654 shard 7)."""

    protocol_version = "HTTP/1.1"
    mode = "ok"
    gap = 0.3
    stop: threading.Event

    def log_message(self, *a):
        pass

    def _drip(self, data: bytes) -> None:
        try:
            for b in data:
                if self.stop.is_set():
                    return
                self.wfile.write(bytes([b]))
                self.wfile.flush()
                self.stop.wait(self.gap)
        except OSError:
            pass

    def _answer(self, code: int, body: bytes) -> None:
        if self.mode == "drip_headers":
            head = f"HTTP/1.1 {code} OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
            return self._drip(head.encode() + body)
        if self.mode == "hang" and self.stop.wait(5):
            return
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.flush()
        if self.mode == "drip_body":
            return self._drip(body)
        self.wfile.write(body)

    def do_GET(self):
        self._answer(200, b"[" + b" " * 40 + b"]")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self._answer(201, b"{" + b" " * 40 + b"}")


@pytest.fixture
def faulty():
    stop = threading.Event()
    handler = type("H", (_Faulty,), {"stop": stop})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads, srv.block_on_close = False, True          # server_close joins every handler thread
    srv.handle_error = lambda request, client_address: None       # a client that hung up is expected here
    loop = threading.Thread(target=srv.serve_forever)
    loop.start()
    yield handler, f"http://127.0.0.1:{srv.server_address[1]}"
    stop.set()
    srv.shutdown()
    srv.server_close()
    loop.join(5)


@pytest.mark.parametrize("mode", ["drip_body", "drip_headers", "hang"])
def test_r3_a_ledger_read_is_cut_at_its_overall_deadline_whatever_the_server_does(faulty, mode):
    handler, url = faulty
    handler.mode = mode
    led = HttpLedger(url, Secret("t"), timeout=0.8, deadline=1.0, department="rr_fix")
    t = time.monotonic()
    with pytest.raises(LedgerUnreadable):
        led.read_events(None, 10)
    assert time.monotonic() - t < 2.0                          # the drip alone would take 42 x 0.3 s = 12.6 s


@pytest.mark.parametrize("mode", ["drip_body", "drip_headers", "hang"])
def test_r3_a_ledger_write_is_cut_at_its_overall_deadline_whatever_the_server_does(faulty, mode):
    handler, url = faulty
    handler.mode = mode
    led = HttpLedger(url, Secret("t"), timeout=0.8, deadline=1.0, department="rr_fix")
    t = time.monotonic()
    with pytest.raises(LedgerNotRecorded):
        led.record("rrx.e1", "rr_fix_plan_created", "acme", {"a": 1}, "rrx2 summary")
    assert time.monotonic() - t < 2.0


def test_r3_a_healthy_ledger_still_answers_within_the_deadline(faulty):
    handler, url = faulty
    handler.mode = "ok"
    led = HttpLedger(url, Secret("t"), timeout=0.8, deadline=1.0, department="rr_fix")
    assert led.read_events(None, 10) == []
    led.record("rrx.e1", "rr_fix_plan_created", "acme", {"a": 1}, "rrx2 summary")


def test_r3_the_default_ledger_deadline_bounds_a_call_at_ten_seconds():
    """api.py builds HttpLedger with defaults: per-operation timeout 5 s, and now ONE deadline of 10 s per call (the
    old bound of a silent hang: two tries of 5 s), so a drip can no longer hold a request for 60 s."""
    led = HttpLedger("http://127.0.0.1:9", Secret("t"))
    assert (led._timeout, led._deadline) == (5.0, 10.0)


def test_r3_a_dripping_ledger_answers_the_fixer_route_503_within_the_deadline(world, faulty):
    handler, url = faulty
    fid = world.finding(DEAD)
    world.ledger = HttpLedger(url, Secret("t"), timeout=0.8, deadline=1.0, department="rr_fix")
    world.restart()
    handler.mode = "drip_body"
    t = time.monotonic()
    r = world.plan(fid, OPT_A)
    assert r.status_code == 503 and _code(r) == "LEDGER_UNAVAILABLE"
    assert time.monotonic() - t < 2.5


class _HeldLedger:
    """The ContractLedger's entries, read through a gate: the FIRST read waits until released (a slow ledger)."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.inside = threading.Event()
        self.release = threading.Event()
        self.hold_next = True
        self._lock = threading.Lock()

    def record(self, *a) -> None:
        self.inner.record(*a)

    def read_events(self, after_seq, limit: int) -> list:
        page = self.inner.read_events(after_seq, limit)
        with self._lock:
            hold, self.hold_next = self.hold_next, False
        if hold:
            self.inside.set()
            assert self.release.wait(10)
        return page


def test_r3_no_client_waits_on_the_global_ledger_lock_while_another_clients_read_is_on_the_network(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    held = _HeldLedger(world.ledger)
    fixer = FixPlanService(store=api._HeldSnapshots(), ledger=held,
                           gate=ApprovalGate.build("approval-TESTONLY-not-a-secret", "x" * 40), now=lambda: world.now)
    out: dict = {}

    def slow():                                    # client "acme": its catch-up read is stuck on the network
        out["slow"] = fixer.get("acme", a["plan_id"])["state"]

    def other():                                   # another client, nothing to do with "acme"
        try:
            fixer.get("beta", a["plan_id"])
        except Exception as e:  # noqa: BLE001 - the code is what is checked
            out["other"] = getattr(e, "code", repr(e))

    t1 = threading.Thread(target=slow)
    t1.start()
    assert held.inside.wait(5)
    t2 = threading.Thread(target=other)
    t2.start()
    t2.join(3)
    done = not t2.is_alive()
    held.release.set()
    t1.join(10)
    t2.join(10)
    assert done, "the other client waited for acme's ledger read"
    assert out == {"slow": "ready", "other": "PLAN_NOT_FOUND"}


class _StalePageLedger:
    """The first read computes its page, then waits: meanwhile new events land and another thread catches up. The
    stale page (a prefix of what the other thread took) arrives last."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.inside = threading.Event()
        self.release = threading.Event()
        self.n = 0
        self._lock = threading.Lock()

    def record(self, *a) -> None:
        self.inner.record(*a)

    def read_events(self, after_seq, limit: int) -> list:
        page = self.inner.read_events(after_seq, limit)
        with self._lock:
            self.n += 1
            first = self.n == 1
        if first:
            self.inside.set()
            assert self.release.wait(10)
        return page


def test_r3_a_stale_page_read_off_the_lock_is_never_folded_twice(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    led = _StalePageLedger(world.ledger)
    world.ledger = led
    world.restart()
    out: dict = {}
    t1 = threading.Thread(target=lambda: out.setdefault("stale", world.fixer.get("acme", a["plan_id"])["state"]))
    t1.start()
    assert led.inside.wait(5)
    other = FixPlanService(store=api._HeldSnapshots(), ledger=led.inner,
                           gate=ApprovalGate.build("approval-TESTONLY-not-a-secret", "x" * 40), now=lambda: world.now)
    other.approve("acme", a["plan_id"], a["plan_sha256"], "op-andre", "approval-TESTONLY-not-a-secret")
    world.fixer._catch_up()                        # this process takes created + approved.1 while t1's page waits
    led.release.set()
    t1.join(10)
    assert out == {"stale": "approved"}
    st = world.fixer._clients["acme"]
    assert [e.event_id.split(".", 2)[-1] for e in st.seen.values()] == ["created", "approved.1"]
    assert world.get(a["plan_id"]).json()["state"] == "approved"


def test_r3_a_ledger_page_out_of_seq_order_still_fails_closed(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    world.approve(a)
    world.ledger.entries.reverse()                 # the ledger answers its entries out of seq order
    world.restart()
    r = world.get(a["plan_id"])
    assert r.status_code == 503 and _code(r) == "LEDGER_STATE_INVALID"


# ---- R4 (C5): an undone plan gets no success answer -----------------------------------------------------------------

def _undone(world: World) -> tuple[str, dict, dict]:
    """The red team's c1 sequence: A applied, undone (undo approved and applied), the store back at A's pre-change
    values and A's finding back."""
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    assert world.approve(a).status_code == 201 and world.applied(a).status_code == 201
    world.set_catalog(_fixed(world.pre, "UNLISTED"))
    u = world.undo(a).json()["plan"]
    world.now = NOW + timedelta(minutes=1)
    assert world.approve(u).status_code == 201 and world.applied(u).status_code == 201
    world.set_catalog(world.pre)
    return fid, a, u


def _check_undone_answers(world: World, fid: str, a: dict, u: dict) -> None:
    before = len(world.ledger.entries)
    answers = {
        "approve same approver": world.approve(a),
        "approve another approver": world.approve(a, approver="op-other"),
        "applied replay of the original body": world.applied(a, at=NOW),
        "applied new body": world.applied(a, by="op-x"),
        "create the same request": world.plan(fid, OPT_A),
    }
    for what, r in answers.items():
        assert r.status_code == 409 and _code(r) == "PLAN_UNDONE", (what, r.status_code, r.text)
        assert r.headers.get("Idempotent-Replay") is None
    assert len(world.ledger.entries) == before                     # refusals write nothing
    g = world.get(a["plan_id"])
    assert g.status_code == 200 and g.json()["state"] == "undone"
    assert "recheck_fix" not in g.json()                            # nothing applied stands to be re-checked
    assert g.json()["applied"]["applied_by"] == "op-damon"          # the history is still shown
    replay = world.undo(a)                                          # the undo request replays the undo plan
    assert replay.status_code == 200 and replay.json()["plan"]["plan_id"] == u["plan_id"]
    assert replay.json()["state"] == "applied"


def test_r4_an_undone_plan_gets_no_success_answer_and_writes_nothing(world):
    fid, a, u = _undone(world)
    _check_undone_answers(world, fid, a, u)


def test_r4_an_undone_plan_gets_no_success_answer_after_a_restart(world):
    fid, a, u = _undone(world)
    world.restart()
    _check_undone_answers(world, fid, a, u)


def test_r4_another_automatable_option_for_the_finding_is_still_plannable_after_an_undo(world):
    fid, a, _ = _undone(world)
    b = world.plan(fid, OPT_B)
    assert b.status_code == 201 and b.json()["state"] == "ready"
    assert world.get(a["plan_id"]).json()["state"] == "undone"     # undone outranks superseded


def test_r4_the_wiring_doc_states_the_undone_behaviour_the_code_has():
    text = DOC.read_text(encoding="utf-8")
    assert "which cannot be approved again" not in text            # the old claim: the route answered success
    assert "PLAN_UNDONE" in text and "Re-applying a fix after its undo" in text


def _sync(world: World, catalog: dict) -> None:
    """Sync the fake store; when its daily sync budget is used up, sync the next day."""
    world.fake.catalogs["acme-store"] = copy.deepcopy(catalog)
    r = world.http.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    if r.status_code == 429:
        world.now += timedelta(days=1)
        r = world.http.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text


def _walk(world: World, rnd: random.Random, steps: int) -> dict:
    """Seeded actions on one finding: mostly a plan's natural next step (approve, applied, undo, the store following
    what a person applied), mixed with noise (another approver, replays, stray syncs, restarts, the clock). Every
    answer is checked against the rules; the fold's invariants hold after every step."""
    fid = world.finding(DEAD)
    fixed = {"set_status_unlisted": _fixed(world.pre, "UNLISTED"), "set_status_active": _fixed(world.pre, "ACTIVE")}
    plans: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for _ in range(steps):
        act = rnd.choice(["next"] * 12 + ["plan", "approve", "applied", "undo", "get", "store", "restart", "clock"])
        p = rnd.choice(list(plans.values())) if plans else None
        if p is not None and act == "next":
            g = world.get(p["plan_id"])
            state = g.json().get("state") if g.status_code == 200 else None
            nxt = {"ready": "approve", "approved": "applied", "applied": "undo" if p["kind"] == "fix" else "plan",
                   "undone": rnd.choice(["approve", "applied", "plan"])}
            act = nxt.get(state, "store" if state is None else "plan")
        elif p is None:
            act = "plan"
        r = None
        if act == "plan":
            r = world.plan(fid, rnd.choice([OPT_A, OPT_B]))
            if r.status_code < 300:
                plans[r.json()["plan"]["plan_id"]] = r.json()["plan"]
        elif act == "approve":
            r = world.approve(p, approver=rnd.choice(["op-andre", "op-andre", "op-y"]))
        elif act == "applied":
            r = world.applied(p, by=rnd.choice(["op-damon", "op-damon", "op-z"]))
            if r.status_code < 300 and rnd.random() < 0.8:          # the person's change reaches the held snapshot
                _sync(world, fixed[p["choices"]["s1"]] if p["kind"] == "fix" else world.pre)
        elif act == "undo":
            r = world.undo(p)
            if r.status_code < 300:
                plans[r.json()["plan"]["plan_id"]] = r.json()["plan"]
        elif act == "get":
            r = world.get(p["plan_id"])
            if r.status_code == 200 and r.json()["state"] == "undone":
                assert "recheck_fix" not in r.json()
        elif act == "store":
            _sync(world, rnd.choice([world.pre, *fixed.values()]))
        elif act == "restart":
            world.restart()
        else:
            world.now += timedelta(minutes=1)
        if r is not None:
            assert r.status_code < 500, (act, r.status_code, r.text)
            if act in ("plan", "approve", "applied") and r.status_code < 300:
                assert r.json()["state"] != "undone", (act, r.json()["state"])
            if act == "applied" and r.status_code < 300:
                assert r.json()["state"] == "applied" and "recheck_fix" in r.json()
            ok = r.status_code < 300
            key = f"{act}:{r.status_code}:{r.json().get('state') if ok else _code(r)}"
            counts[key] = counts.get(key, 0) + 1
        st = S.Client()
        for raw in world.ledger.read_events(None, 10_000):
            S.apply_event(st, S.parse_entry(raw))
        _invariants(st)
    return counts


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_r4_seeded_random_action_sequences_never_answer_success_for_an_undone_plan(world, seed):
    counts = _walk(world, random.Random(seed), 90)
    assert any(k.startswith("applied:201") for k in counts), counts      # the walk reached applied plans
    assert any(k.endswith(":PLAN_UNDONE") or k.endswith(":undone") for k in counts), counts   # and undone ones


# ---- R6 (C7): re-check lines are complete at the schema's longest ids ----------------------------------------------

def _longest_catalog(nvar: int) -> StoreCatalog:
    pid, iid = "shopify-product-" + "9" * 20, "shopify-menu-item-" + "8" * 20
    def variants(base: int) -> list[CatalogVariant]:
        return [CatalogVariant(variant_id=f"shopify-variant-{base + i}", available_for_sale=False, price_usd="10.00",
                               inventory_policy="DENY") for i in range(nvar)]
    vs = variants(10**19)
    return StoreCatalog(products_complete=True, collections_complete=True, menus_complete=True, collections=[],
                        products=[CatalogProduct(product_id=pid, handle="h" * 128, status="DRAFT",
                                                 online_store_published=False, variants_complete=True, variants=vs),
                                  CatalogProduct(product_id="shopify-product-" + "7" * 20, handle="x", status="ACTIVE",
                                                 online_store_published=True, variants_complete=True,
                                                 variants=variants(10**19 + 100))],
                        menu_items=[CatalogMenuItem(menu_item_id=iid, menu_handle="m" * 128, title="T" * 64,
                                                    type="PRODUCT", depth=1, target_id=pid)])


def test_r6_every_recheck_line_is_complete_and_within_lane_cs_bound_at_the_longest_ids():
    cat = _longest_catalog(50)
    seen = 0
    for f in bsf.detect([cat], client_id="c" * 64):
        decision = P.build_fix_plan(f, cat, {})
        for option in decision["steps"][0]["options"]:
            if not option["automatable"]:
                continue
            plan = P.build_fix_plan(f, cat, {"s1": option["option_id"]})
            for p in (plan, P.build_undo_plan(plan)):
                for line, step in zip(P.human_steps(p), P.change_steps(p) * 2):
                    assert line.endswith(")") and step["idempotency_key"] in line      # never cut
                    assert len(line) <= P.RECHECK_MAX_PLAN_STEP_CHARS
            seen += 1
    assert seen >= 3


def test_r6_a_line_longer_than_the_bound_would_be_cut_so_the_completeness_check_can_fail(monkeypatch):
    monkeypatch.setattr(P, "RECHECK_MAX_PLAN_STEP_CHARS", 60)
    cat = _longest_catalog(2)
    f = next(x for x in bsf.detect([cat], client_id="acme") if x.methodology_id == bsf.M_DEAD_LINK)
    (line, *_) = P.human_steps(P.build_fix_plan(f, cat, {"s1": "set_status_active"}))
    assert len(line) == 60 and not line.endswith(")")


def test_r3_control_a_refused_connection_is_answered_quickly():
    """Control for R3: a refused connection is not slowed by the deadline machinery."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    led = HttpLedger(f"http://127.0.0.1:{port}", Secret("t"), timeout=0.8, deadline=1.0)
    t = time.monotonic()
    with pytest.raises(LedgerUnreadable):
        led.read_events(None, 10)
    assert time.monotonic() - t < 1.5


# ---- C7: the round-6 changed lines that survived the remote census (run 48875767556), killed by behaviour --------

def test_r3_a_page_that_repeats_the_last_seq_it_read_fails_closed(world):
    """service.py ``seq <= after`` (census survivor ``<``): a page that repeats an entry's seq is out of order."""
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    world.approve(a)
    inner = world.ledger.read_events
    world.ledger.read_events = lambda after, limit: (lambda page: page + page[-1:])(inner(after, limit))
    world.restart()
    r = world.get(a["plan_id"])
    assert r.status_code == 503 and _code(r) == "LEDGER_STATE_INVALID"


def test_r3_a_ledger_longer_than_one_page_is_read_to_its_end(world, monkeypatch):
    """service.py ``len(page) < READ_PAGE`` (census survivor ``<=``): a full page is not the end."""
    from rr_fix import service as SVC
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    world.approve(a)
    world.applied(a)                                   # three events: created, approved.1, applied.1
    monkeypatch.setattr(SVC, "READ_PAGE", 1)          # every page is full until the end
    world.restart()
    r = world.get(a["plan_id"])
    assert r.status_code == 200 and r.json()["state"] == "applied"


def test_r3_an_applied_claim_whose_step_key_another_plan_holds_is_refused_before_anything_is_written(world):
    """service.py ``raise FixError("STEP_ALREADY_APPLIED")`` in _record_applied (census survivor raise-remove): refused
    up front, never written and left to fold inert."""
    two = copy.deepcopy(world.pre)
    two["menus"][0]["items"].append({"id": "gid://shopify/MenuItem/4998", "title": "Mug again", "type": "PRODUCT",
                                     "resourceId": "gid://shopify/Product/1003", "items": []})
    world.set_catalog(two)
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    x = world.plan(world.finding("shopify-menu-item-4998"), OPT_A).json()["plan"]
    assert P.change_steps(a)[0]["idempotency_key"] == P.change_steps(x)[0]["idempotency_key"]    # one store change
    assert world.approve(a).status_code == 201 and world.approve(x).status_code == 201
    assert world.applied(a).status_code == 201
    before = len(world.ledger.entries)
    r = world.applied(x)
    assert r.status_code == 409 and _code(r) == "STEP_ALREADY_APPLIED"
    assert "ledger_event" not in r.json()["detail"] and len(world.ledger.entries) == before


# ---- C7: ledger.py changed lines that survived the combined census (run 48884247213), killed by behaviour ---------

@pytest.mark.parametrize("deadline", [0, -1, -0.5])
def test_r3_a_ledger_deadline_must_be_positive(deadline):
    with pytest.raises(ValueError):
        HttpLedger("http://127.0.0.1:9", Secret("t"), deadline=deadline)
    assert HttpLedger("http://127.0.0.1:9", Secret("t"), deadline=0.001)._deadline == 0.001


class _Status(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    code = 201
    hits: list

    def log_message(self, *a):
        pass

    def _answer(self, body: bytes) -> None:
        self.hits.append(self.command)
        self.send_response(self.code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self._answer(b"{}")

    def do_GET(self):
        self._answer(b"[]")


@pytest.fixture
def status_server():
    handler = type("S", (_Status,), {"hits": []})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads, srv.block_on_close = False, True
    loop = threading.Thread(target=srv.serve_forever)
    loop.start()
    yield handler, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    loop.join(5)


@pytest.mark.parametrize("code,outcome,tries", [
    (200, None, 1), (201, None, 1),                              # recorded (200: the same event again)
    (409, "conflict", 1),                                        # the id holds other content: never retried
    (400, "not_recorded", 1), (499, "not_recorded", 1),          # a client error is final
    (500, "not_recorded", 2), (503, "not_recorded", 2)])         # a server error is tried once more
def test_r3_a_ledger_write_answers_each_status_as_the_contract_says(status_server, code, outcome, tries):
    from store_connector.ledger import LedgerConflict
    handler, url = status_server
    handler.code = code
    led = HttpLedger(url, Secret("t"), timeout=1.0, deadline=2.0, department="rr_fix")
    if outcome is None:
        led.record("rrx.e1", "rr_fix_plan_created", "acme", {"a": 1}, "rrx2 summary")
    else:
        with pytest.raises(LedgerConflict if outcome == "conflict" else LedgerNotRecorded) as e:
            led.record("rrx.e1", "rr_fix_plan_created", "acme", {"a": 1}, "rrx2 summary")
        assert outcome == "conflict" or not isinstance(e.value, LedgerConflict)
    assert handler.hits == ["POST"] * tries


def test_r3_the_ledger_client_ignores_proxy_settings_in_the_environment(status_server, monkeypatch):
    """trust_env=False: a proxy in the environment never carries ledger traffic (or its token)."""
    handler, url = status_server
    handler.code = 200                                 # a read needs 200; a write takes 200 (the same event) too
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(k, "http://127.0.0.1:9")
    for k in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(k, raising=False)
    led = HttpLedger(url, Secret("t"), timeout=1.0, deadline=2.0, department="rr_fix")
    assert led.read_events(None, 10) == []
    led.record("rrx.e1", "rr_fix_plan_created", "acme", {"a": 1}, "rrx2 summary")
    assert handler.hits == ["GET", "POST"]


class _Sock:
    def __init__(self) -> None:
        self.shut = 0

    def shutdown(self, how) -> None:
        self.shut += 1


class _Stream:
    def __init__(self, sock) -> None:
        self.sock = sock

    def get_extra_info(self, name):
        return self.sock if name == "socket" else None


def test_r3_the_watchdog_shuts_every_tracked_socket_at_its_deadline_and_any_socket_tracked_after_it():
    from store_connector.ledger import _Watchdog
    w = _Watchdog(60)
    early, late = _Sock(), _Sock()
    w.trace("connection.connect_tcp.complete", {"return_value": _Stream(early)})
    w.trace("connection.connect_tcp.started", {"return_value": _Stream(_Sock())})     # not a connection: ignored
    w.trace("connection.connect_tcp.complete", {"return_value": None})
    w.trace("connection.connect_tcp.complete", {"return_value": _Stream(None)})
    assert early.shut == 0 and not w.expired.is_set()
    w.expire()
    assert w.expired.is_set() and early.shut == 1
    w.track(late)                                      # a connect that completed after the deadline
    assert late.shut == 1


def test_r3_the_watchdog_fires_on_its_own_unless_cancelled_and_never_holds_the_process():
    from store_connector.ledger import _Watchdog
    fired, quiet = _Watchdog(0.05), _Watchdog(0.05)
    assert fired._timer.daemon and quiet._timer.daemon
    s = _Sock()
    fired.track(s)
    fired.start()
    quiet.start()
    quiet.cancel()
    assert fired.expired.wait(2) and s.shut == 1
    time.sleep(0.2)
    assert not quiet.expired.is_set()


def test_r3_a_body_still_arriving_at_the_deadline_is_cut_even_without_a_socket():
    """The per-chunk clock check (a transport with no socket for the watchdog to shut, e.g. an in-process one)."""
    import httpx

    def slow():
        for _ in range(20):
            time.sleep(0.15)
            yield b" "
        yield b"[]"

    led = HttpLedger("http://ledger.example.com", Secret("t"), timeout=5.0, deadline=0.6, department="rr_fix",
                     transport=httpx.MockTransport(lambda request: httpx.Response(200, content=slow())))
    t = time.monotonic()
    with pytest.raises(LedgerUnreadable):
        led.read_events(None, 10)
    assert time.monotonic() - t < 1.5


def test_r3_a_finished_ledger_call_leaves_no_watchdog_running(status_server):
    """Each try cancels its watchdog: a finished call leaves no timer behind (one per call would pile up)."""
    handler, url = status_server
    handler.code = 200
    before = {t.ident for t in threading.enumerate() if isinstance(t, threading.Timer)}
    led = HttpLedger(url, Secret("t"), timeout=1.0, deadline=30.0, department="rr_fix")
    assert led.read_events(None, 10) == []
    led.record("rrx.e1", "rr_fix_plan_created", "acme", {"a": 1}, "rrx2 summary")
    end = time.monotonic() + 2
    while time.monotonic() < end:
        left = [t for t in threading.enumerate() if isinstance(t, threading.Timer) and t.ident not in before]
        if not left:
            break
        time.sleep(0.05)
    assert left == []
