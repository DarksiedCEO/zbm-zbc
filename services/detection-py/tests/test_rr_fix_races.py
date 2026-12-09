"""Lane B fixer: two LIVE app processes on one ledger (AEGIS Revenant fix round 2, Dec 9 2026; probes F1-F3).

ledger-rust has no conditional append, so two processes can each check the state and then write, and their events
land in either order. These tests make one ordering happen deterministically: each process (tests/_rr_fix_child.py,
``api`` with FIXER from the environment: HttpLedger over loopback, its own cursor and lock) waits for a go file, and
the ledger stand-in (Lane C's tests/_ledger_standin.py, unchanged, subclassed here) holds ONE write until released.
Every event on the ledger is written by the fixer's own code. A fresh process then reads the ledger back: the ledger
order decides, every process agrees, and the person is never told "applied" for a record the ledger holds as inert.
Fake data only; binds 127.0.0.1 only."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

import pytest

from _ledger_standin import StandinLedger
from _store_fakes import load_catalog_fixture, write_secret
from conftest import TEST_SERVICE_TOKEN

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APPROVAL = "approval-TESTONLY-races-token-0001"
DEAD = "shopify-menu-item-4005"                       # BSF-1: the menu links to DRAFT product 1003
A, B = {"s1": "set_status_unlisted"}, {"s1": "set_status_active"}


class HoldingLedger(StandinLedger):
    """The stand-in, plus: the next write whose event id ends in a held suffix waits until released (a slow
    network on that one write). The write is then stored exactly as the stand-in stores it."""

    def __init__(self) -> None:
        super().__init__()
        self.holds: dict[str, tuple[threading.Event, threading.Event]] = {}

    def hold(self, suffix: str) -> tuple[threading.Event, threading.Event]:
        """Hold the next write of an event id ending in ``suffix``: (arrived, release)."""
        arrived, release = threading.Event(), threading.Event()
        self.holds[suffix] = (arrived, release)
        return arrived, release

    def append(self, body: dict) -> int:
        for suffix in list(self.holds):
            if body["event_id"].endswith(suffix):
                held = self.holds.pop(suffix, None)
                if held is not None:
                    held[0].set()
                    held[1].wait(60)
        return super().append(body)


@pytest.fixture()
def led():
    s = HoldingLedger()
    yield s
    s.stop()


@pytest.fixture()
def pre() -> dict:
    fx = load_catalog_fixture("planted")
    return {k: fx[k] for k in ("products", "collections", "menus")}


def _env(led: StandinLedger, tmp_path) -> dict:
    approval_file = str(tmp_path / "approval.token")
    if not os.path.exists(approval_file):
        write_secret(tmp_path, "approval.token", APPROVAL)
    env = {k: v for k, v in os.environ.items()
           if k not in ("DATABASE_URL", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY")}
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(ROOT, "src"), HERE]), ZBM_SERVICE_TOKEN=TEST_SERVICE_TOKEN,
               DETECTION_LEDGER_URL=led.url, DETECTION_LEDGER_TOKEN_FILE=led.token_file, NO_PROXY="*",
               RR_FIX_APPROVAL_TOKEN_FILE=approval_file, RR_FIX_TEST_APPROVAL=APPROVAL)
    return env


def start(led, tmp_path, catalog: dict, ops: list, plans: dict | None = None) -> subprocess.Popen:
    """One detection-py process running ``ops``, left running."""
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "_rr_fix_child.py")], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_env(led, tmp_path), cwd=ROOT)
    p.stdin.write(json.dumps({"catalog": catalog, "plans": plans or {}, "ops": ops}))
    p.stdin.close()
    return p


def finish(p: subprocess.Popen) -> dict:
    """The process's answer: {"results": [[status, code/state, replay]], "plans": {...}}."""
    out, err = p.communicate(timeout=120)
    assert p.returncode == 0, err[-3000:]
    return json.loads(out.strip().splitlines()[-1])


def lifetime(led, tmp_path, catalog: dict, ops: list, plans: dict | None = None) -> dict:
    """One whole process lifetime."""
    return finish(start(led, tmp_path, catalog, ops, plans))


def wait_for(path) -> None:
    deadline = time.monotonic() + 60
    while not os.path.exists(path):
        assert time.monotonic() < deadline, f"no process reached {path}"
        time.sleep(0.01)


def gate(tmp_path, name: str) -> tuple[list, str, str]:
    """Ops that make a process say it is ready and wait for go; (ops, ready file, go file)."""
    ready, go = str(tmp_path / f"{name}.ready"), str(tmp_path / f"{name}.go")
    return [{"op": "touch", "path": ready}, {"op": "wait", "path": go}], ready, go


def go(path: str) -> None:
    open(path, "x", encoding="ascii").close()


def order(led: StandinLedger, plans: dict) -> list[str]:
    """The rr_fix ledger order as '<step>(<label>)'."""
    names = {p["plan_id"]: label for label, p in plans.items()}
    out = []
    for e in led.events():
        pid, step = e["event_id"].split(".", 2)[1:]
        out.append(f"{step}({names.get(pid, '?')})")
    return out


def test_f1_an_applied_record_landing_after_another_process_superseded_and_applied_is_inert(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A},
                                        {"op": "approve", "plan": "a"}])
    g1, r1, go1 = gate(tmp_path, "p1")
    g2, r2, go2 = gate(tmp_path, "p2")
    p1 = start(led, tmp_path, pre, g1 + [{"op": "applied", "plan": "a"}, {"op": "get", "plan": "a"}], one["plans"])
    p2 = start(led, tmp_path, pre, g2 + [{"op": "plan", "as": "b", "entity": DEAD, "choices": B},
                                         {"op": "approve", "plan": "b"}, {"op": "applied", "plan": "b"}])
    wait_for(r1)
    wait_for(r2)
    arrived, release = led.hold(f"{one['plans']['a']['plan_id']}.applied.1")
    go(go1)
    assert arrived.wait(60), "P1's applied write never arrived"
    go(go2)
    two = finish(p2)                                            # P2 voided A, created, approved and applied B
    release.set()
    first = finish(p1)                                          # then P1's applied record for A lands
    plans = {**one["plans"], **two["plans"]}
    assert order(led, plans) == ["created(a)", "approved.1(a)", "voided.1(a)", "created(b)", "approved.1(b)",
                                 "applied.1(b)", "applied.1(a)"]
    assert [r[:2] for r in two["results"]] == [[201, "ready"], [201, "approved"], [201, "applied"]]
    assert [r[:2] for r in first["results"]] == [[409, "APPROVAL_VOID"], [200, "superseded"]]
    for _ in range(2):                                          # every fresh process agrees, and none is stuck
        fresh = lifetime(led, tmp_path, pre, [{"op": "get", "plan": "a"}, {"op": "get", "plan": "b"},
                                              {"op": "plan", "as": "a2", "entity": DEAD, "choices": A}], plans)
        assert [r[:2] for r in fresh["results"]] == [[200, "superseded"], [200, "applied"],
                                                     [409, "FINDING_HAS_APPLIED_PLAN"]]


def test_f2_a_void_landing_after_the_applied_record_is_inert_and_the_guard_holds(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A},
                                        {"op": "approve", "plan": "a"}])
    g1, r1, go1 = gate(tmp_path, "p1")
    g2, r2, go2 = gate(tmp_path, "p2")
    p1 = start(led, tmp_path, pre, g1 + [{"op": "applied", "plan": "a"}], one["plans"])
    p2 = start(led, tmp_path, pre, g2 + [{"op": "plan", "as": "b", "entity": DEAD, "choices": B}])
    wait_for(r1)
    wait_for(r2)
    arrived, release = led.hold(f"{one['plans']['a']['plan_id']}.voided.1")
    go(go2)
    assert arrived.wait(60), "P2's void never arrived"
    go(go1)
    first = finish(p1)                                          # A applied lands first
    release.set()
    two = finish(p2)                                            # then P2's void of A's approval
    assert [r[:2] for r in first["results"]] == [[201, "applied"]]
    assert [r[:2] for r in two["results"]] == [[409, "FINDING_HAS_APPLIED_PLAN"]]
    assert order(led, one["plans"]) == ["created(a)", "approved.1(a)", "applied.1(a)", "voided.1(a)"]
    for _ in range(2):
        fresh = lifetime(led, tmp_path, pre, [{"op": "get", "plan": "a"},
                                              {"op": "plan", "as": "b", "entity": DEAD, "choices": B}], one["plans"])
        assert [r[:2] for r in fresh["results"]] == [[200, "applied"], [409, "FINDING_HAS_APPLIED_PLAN"]]
    assert len(led.events("rr_fix_plan_applied_by_human")) == 1


def test_f3_an_approval_landing_after_a_supersede_is_inert_and_never_revives(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A}])
    g1, r1, go1 = gate(tmp_path, "p1")
    g2, r2, go2 = gate(tmp_path, "p2")
    p1 = start(led, tmp_path, pre, g1 + [{"op": "approve", "plan": "a"}], one["plans"])
    p2 = start(led, tmp_path, pre, g2 + [{"op": "plan", "as": "b", "entity": DEAD, "choices": B}])
    wait_for(r1)
    wait_for(r2)
    arrived, release = led.hold(f"{one['plans']['a']['plan_id']}.approved.1")
    go(go1)
    assert arrived.wait(60), "P1's approval never arrived"
    go(go2)
    two = finish(p2)
    release.set()
    first = finish(p1)
    plans = {**one["plans"], **two["plans"]}
    assert order(led, plans) == ["created(a)", "created(b)", "approved.1(a)"]
    assert [r[:2] for r in first["results"]] == [[409, "PLAN_STATE"]]       # never told "approved"
    fresh = lifetime(led, tmp_path, pre, [{"op": "get", "plan": "a"},
                                          {"op": "plan", "as": "a", "entity": DEAD, "choices": A},
                                          {"op": "applied", "plan": "a"}, {"op": "approve", "plan": "a"},
                                          {"op": "applied", "plan": "a"}], plans)
    assert [r[:2] for r in fresh["results"]] == [[200, "superseded"], [201, "ready"], [409, "PLAN_STATE"],
                                                 [201, "approved"], [201, "applied"]]
    approved = [e["event_id"].rsplit(".", 2)[-2:] for e in led.events("rr_fix_plan_approved")]
    assert approved == [["approved", "1"], ["approved", "2"]]                # a new approval, a new event id
    assert 409 not in [c["code"] for c in led.calls]


def test_an_approval_that_landed_before_a_racing_supersede_ends_with_it(led, tmp_path, pre):
    """P2 saw A unapproved (so wrote no void), P1's approval of A landed, then P2's new plan B: A's approval ends."""
    one = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A}])
    g1, r1, go1 = gate(tmp_path, "p1")
    g2, r2, go2 = gate(tmp_path, "p2")
    p1 = start(led, tmp_path, pre, g1 + [{"op": "approve", "plan": "a"}], one["plans"])
    p2 = start(led, tmp_path, pre, g2 + [{"op": "plan", "as": "b", "entity": DEAD, "choices": B}])
    wait_for(r1)
    wait_for(r2)
    arrived, release = led.hold(".created")
    go(go2)
    assert arrived.wait(60), "P2's created write never arrived"
    go(go1)
    first = finish(p1)
    release.set()
    two = finish(p2)
    plans = {**one["plans"], **two["plans"]}
    assert order(led, plans) == ["created(a)", "approved.1(a)", "created(b)"]
    assert [r[:2] for r in first["results"]] == [[201, "approved"]]
    assert [r[:2] for r in two["results"]] == [[201, "ready"]]
    fresh = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A},
                                          {"op": "applied", "plan": "a"}], plans)
    assert [r[:2] for r in fresh["results"]] == [[201, "ready"], [409, "APPROVAL_VOID"]]
