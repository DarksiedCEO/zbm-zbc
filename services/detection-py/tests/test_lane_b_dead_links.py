"""Lane B tester (eng-fix-2), spec item 3 and realistic stores.

A dead navigation link to a deleted product (or collection) has no safe automatic change: the plan must be a
"human decision needed" step, never a guessed target. Checked on Lane A's planted store, on a store built to tempt a
guess (a live product with the link's own title and handle), and on Lane D's generated fake stores (several seeds),
where every finding must also get a plan and every automatable option must undo exactly in the dict model.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from test_lane_b_world import (synced_world, LBWorld, canonical, model_apply, planted_catalog,
                               sandbox_catalog, snapshot_states)

SERVICE = Path(__file__).resolve().parents[1]
_ID = re.compile(r"shopify-(product|collection|variant)-[0-9]+")


@pytest.fixture
def lbworld(tmp_path, monkeypatch) -> LBWorld:
    """Both tenants synced from Lane A's planted catalog."""
    return synced_world(tmp_path, monkeypatch)


def _all_ids(obj) -> set[str]:
    return set(m.group(0) for m in _ID.finditer(json.dumps(obj)))


def _assert_decision_only(w: LBWorld, finding: dict, dead_target: str) -> dict:
    r = w.plan(finding["finding_id"])
    assert r.status_code in (200, 201), r.text          # 200: a replay of the same decision plan
    plan = r.json()["plan"]
    assert r.json()["state"] == "draft" and plan["approvable"] is False
    assert all(s["kind"] == "decision" for s in plan["steps"]), plan["steps"]
    assert not any(s.get("changes") for s in plan["steps"])
    options = [o for s in plan["steps"] for o in s["options"]]
    assert options and not any(o["automatable"] for o in options), options
    # no id of any other product/collection/variant anywhere in the plan: nothing guessed as a new target
    assert _all_ids(plan) <= {dead_target}, _all_ids(plan) - {dead_target}
    for s in plan["steps"]:
        for o in s["options"]:
            c = w.plan(finding["finding_id"], {s["step_id"]: o["option_id"]})
            assert c.status_code == 422 and c.json()["detail"]["code"] == "CHOICE_NOT_AUTOMATABLE", c.text
    a = w.approve(plan)
    assert a.status_code == 409 and a.json()["detail"]["code"] == "PLAN_NOT_APPROVABLE"
    return plan


def test_dead_link_to_deleted_product_is_a_human_decision_never_a_guess(lbworld):
    plan = _assert_decision_only(lbworld, lbworld.findings()["shopify-menu-item-4006"], "shopify-product-9999")
    assert plan["case"] == "dead_link_missing_product"
    assert "repoint_link" in {o["option_id"] for s in plan["steps"] for o in s["options"]}
    repoint = next(o for s in plan["steps"] for o in s["options"] if o["option_id"] == "repoint_link")
    assert repoint.get("needs_input")


def test_dead_link_to_deleted_collection_is_a_human_decision_never_a_guess(lbworld):
    plan = _assert_decision_only(lbworld, lbworld.findings()["shopify-menu-item-4008"], "shopify-collection-9998")
    assert plan["case"] == "dead_link_missing_collection"


def test_a_lookalike_live_product_is_never_proposed_as_the_new_target(tmp_path, monkeypatch):
    """The link "Old Mug" points at deleted product 9999 while a live product with that handle exists."""
    cat = planted_catalog()
    for p in cat["products"]:
        if p["legacyResourceId"] == "1008":
            p["handle"] = "limited-drop"                 # the dead link 4006 is titled "Limited Drop"
    w = LBWorld(tmp_path, monkeypatch, catalogs={"acme": cat, "beta": planted_catalog()})
    w.sync()
    plan = _assert_decision_only(w, w.findings()["shopify-menu-item-4006"], "shopify-product-9999")
    assert "limited-drop" not in json.dumps(plan["steps"])


def _generate(tmp: Path, seed: int) -> dict:
    out = tmp / f"store-{seed}"
    r = subprocess.run([sys.executable, str(SERVICE / "devtools" / "sandbox_store.py"), "generate", "--seed",
                        str(seed), "--out", str(out)], capture_output=True, text=True, timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    return json.loads((out / "store.json").read_text())


@pytest.mark.parametrize("seed", [1, 7, 42, 2026])
def test_generated_stores_every_finding_plans_and_every_option_undoes_exactly(tmp_path, monkeypatch, seed):
    store = _generate(tmp_path, seed)
    w = LBWorld(tmp_path, monkeypatch, catalogs={"acme": sandbox_catalog(store), "beta": planted_catalog()})
    w.sync()
    findings = w.findings()
    assert findings, "Lane D plants leaks: the detector should find some"
    product_ids = {f"shopify-product-{p['legacyResourceId']}" for p in store["products"]}
    collection_ids = {f"shopify-collection-{c['legacyResourceId']}" for c in store["collections"]}
    cases: set[str] = set()
    for f in findings.values():
        r = w.plan(f["finding_id"])
        assert r.status_code == 201, (f["entity_id"], r.text)
        decision = r.json()["plan"]
        cases.add(decision["case"])
        assert decision["executes"] is False and decision["requires_human_approval"] is True
        if decision["case"] in ("dead_link_missing_product", "dead_link_missing_collection"):
            target = next(o for o in decision["snapshot"]["objects"]
                          if o["object_id"] == f["entity_id"])["state"]["target_id"]
            assert target not in product_ids | collection_ids
            _assert_decision_only(w, f, target)
            continue
        for s in decision["steps"]:
            for o in s.get("options", []):
                if not o["automatable"]:
                    continue
                c = w.plan(f["finding_id"], {s["step_id"]: o["option_id"]})
                assert c.status_code == 201, c.text
                fix = c.json()["plan"]
                base = snapshot_states(fix)
                after = model_apply(base, fix)
                assert canonical(after) != canonical(base)
                # the undo plan is only built from an applied fix; build the reverse here from the same data and
                # check the server's undo once the fix is approved and applied
                assert w.approve(fix).status_code == 201
                w.human_apply(fix)
                w.sync()
                assert w.applied(fix).status_code == 201
                undo = w.undo(fix).json()["plan"]
                assert canonical(model_apply(after, undo)) == canonical(base)
                # put the store back by the undo, so the next option starts from the original store
                assert w.approve(undo).status_code == 201
                w.human_apply(undo)
                w.sync()
                assert w.applied(undo).status_code == 201
    assert cases, cases
