"""Lane H spec tests, round 2 (tester eng-integration-2): the human-applied dry-run fix record taken from Lane B's
real fix-plan routes instead of written by hand, on a Lane D fake store.

/stores/sync -> /agents/broken-store-flows/detect -> POST /revenue-recovery/fix-plans (decision, then a choice) ->
/fix-plans/approve -> a person changes the store (the tester's edit of store.json) -> /fix-plans/applied ->
recheck_fix -> a later /stores/sync -> POST /revenue-recovery/recheck -> rr_report. Fake data only.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api
import rr_recheck
import rr_report
from _store_fakes import MemoryLedger
from conftest import TEST_SERVICE_TOKEN
from rr_fix.gate import HEADER, ApprovalGate
from rr_fix.service import FixPlanService
from test_lane_h_e2e import (AUTH, CLASSES, _leak_and_finding, detect, post_recheck, read_store, recheck_body,
                             scan_result)
from test_lane_h_fakestore import SEEDS, T_AFTER, T_APPLIED, T_BEFORE, connect, generate, load, repaired

APPROVAL = "approval-TESTONLY-lane-h-not-a-secret"
BOTH = {**AUTH, HEADER: APPROVAL}


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """A Lane D store connected to the app, a re-check service and a fix-plan service on memory ledgers."""
    store, manifest = load(generate(tmp_path / "store", SEEDS[3]))
    cs = connect(tmp_path, store)
    recheck_ledger, fix_ledger = MemoryLedger(), MemoryLedger()
    monkeypatch.setattr(api, "STORE", cs.service)
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=recheck_ledger))
    monkeypatch.setattr(api, "FIXER", FixPlanService(store=api._HeldSnapshots(), ledger=fix_ledger,
                                                     gate=ApprovalGate.build(APPROVAL, TEST_SERVICE_TOKEN),
                                                     now=lambda: cs.clock["now"]))
    return {"store": store, "manifest": manifest, "cs": cs, "http": TestClient(api.app),
            "recheck_ledger": recheck_ledger, "fix_ledger": fix_ledger, "mp": monkeypatch}


def _post(http, path: str, body: dict, headers: dict, expect: int) -> dict:
    r = http.post(path, json=body, headers=headers)
    assert r.status_code == expect, r.text
    return r.json()


def _applied_fix(w: dict, finding: dict, option: str) -> dict:
    """Plan -> choose ``option`` -> approve -> recorded applied by a person at T_APPLIED. Returns recheck_fix."""
    http, cid = w["http"], w["cs"].client_id
    draft = _post(http, "/revenue-recovery/fix-plans", {"client_id": cid, "finding_id": finding["finding_id"]},
                  AUTH, 201)["plan"]
    options = {o["option_id"]: o for o in draft["steps"][0]["options"]}
    assert options[option]["automatable"] is True
    plan = _post(http, "/revenue-recovery/fix-plans",
                 {"client_id": cid, "finding_id": finding["finding_id"], "choices": {"s1": option}}, AUTH, 201)["plan"]
    assert plan["executes"] is False and plan["requires_human_approval"] is True
    _post(http, "/revenue-recovery/fix-plans/approve",
          {"client_id": cid, "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "approver": "op-andre"},
          BOTH, 201)
    w["cs"].clock["now"] = T_APPLIED
    done = _post(http, "/revenue-recovery/fix-plans/applied",
                 {"client_id": cid, "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
                  "step_keys": [s["idempotency_key"] for s in plan["steps"]], "applied_by": "op-0002",
                  "applied_at": T_APPLIED.isoformat()}, BOTH, 201)
    fix = done["recheck_fix"]
    assert fix["finding_id"] == finding["finding_id"] and fix["mode"] == "dry_run"
    assert fix["applied_by_human"] is True
    return fix


def _scan(w: dict) -> tuple[dict, list[dict]]:
    before = read_store(w["http"], w["mp"], w["cs"], w["store"], T_BEFORE)
    return before, detect(w["http"], w["cs"].client_id, before)


def test_a_fix_plan_applied_by_a_person_rechecks_fixed_and_is_reported(world):
    w = world
    before, findings = _scan(w)
    leak, finding = _leak_and_finding(w["manifest"], findings, "menu_item_to_draft_product")
    fix = _applied_fix(w, finding, "set_status_active")
    # the person did what the plan says in the store's admin; the store is read again later
    after = read_store(w["http"], w["mp"], w["cs"], repaired(w["store"], leak), T_AFTER)
    r = post_recheck(w["http"], recheck_body(finding, fix, after))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "fixed", out
    assert out["fix_id"] == fix["fix_id"]
    rep = rr_report.build_report(scan_result(w["cs"].client_id, before, findings), [out])
    (row,) = rep["rechecks"]
    assert row["status"] == "fixed" and [e["evidence_class"] for e in row["recovered"]] == list(CLASSES)
    assert len(w["recheck_ledger"].events) == 1
    assert w["fix_ledger"].events, "the fix plan's own audit trail is on the ledger"


def test_a_fix_recorded_applied_but_not_made_rechecks_not_fixed(world):
    w = world
    _, findings = _scan(w)
    _, finding = _leak_and_finding(w["manifest"], findings, "all_variants_sold_out")
    fix = _applied_fix(w, finding, "allow_backorder")
    after = read_store(w["http"], w["mp"], w["cs"], w["store"], T_AFTER)     # nothing was changed
    out = post_recheck(w["http"], recheck_body(finding, fix, after)).json()
    assert out["status"] == "not_fixed", out


def test_a_fix_plans_record_cannot_be_used_for_another_finding(world):
    w = world
    _, findings = _scan(w)
    leak, finding = _leak_and_finding(w["manifest"], findings, "menu_item_to_draft_product")
    _, other = _leak_and_finding(w["manifest"], findings, "all_variants_sold_out")
    fix = _applied_fix(w, finding, "set_status_active")
    after = read_store(w["http"], w["mp"], w["cs"], repaired(w["store"], leak), T_AFTER)
    r = post_recheck(w["http"], recheck_body(other, fix, after))
    assert r.status_code == 422, r.text
    assert w["recheck_ledger"].events == []
