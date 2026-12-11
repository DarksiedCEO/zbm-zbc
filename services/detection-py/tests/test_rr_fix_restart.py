"""Lane B fixer: guards across REAL process restarts (AEGIS Revenant fix round 1, Dec 9 2026; probe b and c1).

Each ``lifetime`` is a separate Python process (tests/_rr_fix_child.py) that imports ``api`` with FIXER built from the
environment: the real HttpLedger over loopback to a stand-in that follows ledger-rust's event and entries contract
(tests/_ledger_standin.py, Lane C's, unchanged), the ApprovalGate from RR_FIX_APPROVAL_TOKEN_FILE, the real clock.
Only the store is a fake (FakeShopify, no socket). Fake data only; binds 127.0.0.1 only."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys

import pytest

from _ledger_standin import StandinLedger
from _store_fakes import load_catalog_fixture, write_secret
from conftest import TEST_SERVICE_TOKEN

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APPROVAL = "approval-TESTONLY-restart-token-01"
DEAD = "shopify-menu-item-4005"                       # BSF-1: the menu links to DRAFT product 1003
A, B = {"s1": "set_status_unlisted"}, {"s1": "set_status_active"}


@pytest.fixture()
def led():
    s = StandinLedger()
    yield s
    s.stop()


@pytest.fixture()
def pre() -> dict:
    fx = load_catalog_fixture("planted")
    return {k: fx[k] for k in ("products", "collections", "menus")}


def _fixed(pre: dict, status: str) -> dict:
    c = copy.deepcopy(pre)
    p = next(x for x in c["products"] if x["legacyResourceId"] == "1003")
    p["status"], p["onlineStoreUrl"] = status, "https://example.com/products/old-mug"
    return c


def lifetime(led: StandinLedger, tmp_path, catalog: dict, ops: list, plans: dict | None = None) -> dict:
    """One detection-py process running ``ops``; {"results": [[status, code/state, replay]], "plans": {...}}."""
    approval_file = str(tmp_path / "approval.token")
    if not os.path.exists(approval_file):
        write_secret(tmp_path, "approval.token", APPROVAL)
    env = {k: v for k, v in os.environ.items()
           if k not in ("DATABASE_URL", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY")}
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(ROOT, "src"), HERE]), ZBM_SERVICE_TOKEN=TEST_SERVICE_TOKEN,
               DETECTION_LEDGER_URL=led.url, DETECTION_LEDGER_TOKEN_FILE=led.token_file, NO_PROXY="*",
               RR_FIX_APPROVAL_TOKEN_FILE=approval_file, RR_FIX_TEST_APPROVAL=APPROVAL)
    job = {"catalog": catalog, "plans": plans or {}, "ops": ops}
    p = subprocess.run([sys.executable, os.path.join(HERE, "_rr_fix_child.py")], input=json.dumps(job),
                       capture_output=True, text=True, env=env, cwd=ROOT, timeout=120)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


def _codes(led: StandinLedger) -> list[int]:
    return [c["code"] for c in led.calls]


def test_the_applied_guard_survives_a_process_restart(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [
        {"op": "plan", "as": "a", "entity": DEAD, "choices": A},
        {"op": "plan", "as": "b", "entity": DEAD, "choices": B},
        {"op": "approve", "plan": "b"}, {"op": "applied", "plan": "b"},
        {"op": "plan", "as": "a2", "entity": DEAD, "choices": A}])
    assert one["results"][-1][:2] == [409, "FINDING_HAS_APPLIED_PLAN"]
    two = lifetime(led, tmp_path, pre, [
        {"op": "plan", "as": "a", "entity": DEAD, "choices": A},
        {"op": "approve", "plan": "a"}, {"op": "applied", "plan": "a"}, {"op": "get", "plan": "b"}], one["plans"])
    assert two["results"][0][:2] == [409, "FINDING_HAS_APPLIED_PLAN"]
    assert two["results"][1][0] == 409 and two["results"][2][0] == 409       # A was never re-planned or approved
    assert two["results"][3][:2] == [200, "applied"]
    assert len(led.events("rr_fix_plan_applied_by_human")) == 1


def test_a_voided_approval_and_the_approval_count_survive_a_process_restart(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [
        {"op": "plan", "as": "a", "entity": DEAD, "choices": A}, {"op": "approve", "plan": "a"},
        {"op": "plan", "as": "b", "entity": DEAD, "choices": B}, {"op": "applied", "plan": "a"}])
    assert one["results"][-1][:2] == [409, "APPROVAL_VOID"]
    two = lifetime(led, tmp_path, pre, [
        {"op": "plan", "as": "b", "entity": DEAD, "choices": B}, {"op": "applied", "plan": "a"},
        {"op": "plan", "as": "a", "entity": DEAD, "choices": A},
        {"op": "approve", "plan": "a"}, {"op": "applied", "plan": "a"}], one["plans"])
    assert [r[:3] for r in two["results"]] == [[200, "ready", "true"], [409, "APPROVAL_VOID", None],
                                              [201, "ready", "false"], [201, "approved", "false"],
                                              [201, "applied", "false"]]
    assert 409 not in _codes(led) and 500 not in _codes(led)                 # no event id was reused
    approved = [e["event_id"].rsplit(".", 2)[-2:] for e in led.events("rr_fix_plan_approved")]
    assert approved == [["approved", "1"], ["approved", "2"]]


def test_an_undone_fix_stays_undone_after_a_process_restart(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [
        {"op": "plan", "as": "a", "entity": DEAD, "choices": A}, {"op": "approve", "plan": "a"},
        {"op": "applied", "plan": "a"}, {"op": "catalog", "catalog": _fixed(pre, "UNLISTED")},
        {"op": "undo", "plan": "a", "as": "u"}, {"op": "approve", "plan": "u"}, {"op": "applied", "plan": "u"},
        {"op": "catalog", "catalog": pre}, {"op": "get", "plan": "a"}])
    assert one["results"][-1][:2] == [200, "undone"]
    two = lifetime(led, tmp_path, pre, [
        {"op": "get", "plan": "a"}, {"op": "plan", "as": "a", "entity": DEAD, "choices": A},
        {"op": "approve", "plan": "a", "approver": "op-other"}, {"op": "applied", "plan": "a", "by": "op-x"}],
        one["plans"])
    assert [r[:2] for r in two["results"]] == [[200, "undone"], [409, "PLAN_UNDONE"], [409, "PLAN_UNDONE"],
                                              [409, "PLAN_UNDONE"]]     # fix round 6: an undone plan is final
    assert len(led.events("rr_fix_plan_applied_by_human")) == 2


def test_a_lost_answer_on_approve_is_read_back_across_a_restart(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A}])
    led.faults = 2                       # both HttpLedger tries: the event is recorded, each answer is a 500
    two = lifetime(led, tmp_path, pre, [{"op": "approve", "plan": "a"}], one["plans"])
    assert two["results"][0][:2] == [201, "approved"]
    three = lifetime(led, tmp_path, pre, [
        {"op": "approve", "plan": "a", "approver": "op-other"}, {"op": "approve", "plan": "a"},
        {"op": "applied", "plan": "a"}], one["plans"])
    assert [r[:3] for r in three["results"]] == [[409, "APPROVAL_CONFLICT", None], [200, "approved", "true"],
                                                [201, "applied", "false"]]
    assert len(led.events("rr_fix_plan_approved")) == 1
