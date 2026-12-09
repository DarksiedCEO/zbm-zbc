"""Lane B tester (eng-fix-2), spec item 1: end to end through the real HTTP app.

finding (real detect route) -> plan -> approval -> applied by a person -> undo plan -> undo approved and applied,
for every automatable option the planted store offers. After the undo the fake store must be byte-identical to the
store before the fix, the dict model of (snapshot + fix + undo) must equal the snapshot, and the finding must come
back with the same id. The audit trail must hold created / approved / applied-by-human / undo planned, append-only.
"""

from __future__ import annotations

import copy

import pytest

from test_lane_b_world import (synced_world, SHOPS, LBWorld, canonical, model_apply,
                               snapshot_states)


@pytest.fixture
def lbworld(tmp_path, monkeypatch) -> LBWorld:
    """Both tenants synced from Lane A's planted catalog."""
    return synced_world(tmp_path, monkeypatch)


def _audit_events(w: LBWorld, *plan_ids: str) -> list[dict]:
    entries: list[dict] = []
    for pid in plan_ids:
        r = w.get(pid)
        assert r.status_code == 200, r.text
        entries.extend(r.json()["audit"])
    return entries


def _automatable(plan: dict) -> list[tuple[str, str]]:
    return [(s["step_id"], o["option_id"]) for s in plan["steps"] if s["kind"] == "decision"
            for o in s["options"] if o["automatable"]]


def _run_full_chain(w: LBWorld, finding_id: str, choice: dict) -> None:
    before_store = copy.deepcopy(w.fake.catalogs[SHOPS["acme"]])
    r = w.plan(finding_id, choice)
    assert r.status_code == 201, r.text
    fix = r.json()["plan"]
    assert fix["executes"] is False and fix["requires_human_approval"] is True and fix["approvable"] is True
    assert fix["kind"] == "fix"
    assert all(o["state"] for o in fix["snapshot"]["objects"])

    a = w.approve(fix)
    assert a.status_code == 201, a.text
    approval = a.json()["approval"]
    assert approval["plan_sha256"] == fix["plan_sha256"] and approval["approver"] == "op-reviewer-1"
    assert approval["approved_at"]

    requests_before = len(w.fake.requests)
    w.human_apply(fix)
    assert len(w.fake.requests) == requests_before          # applying is the person's; ZBM made no call
    w.sync()
    ap = w.applied(fix)
    assert ap.status_code == 201, ap.text
    assert ap.json()["recheck_fix"]["applied_by_human"] is True

    u = w.undo(fix)
    assert u.status_code == 201, u.text
    undo = u.json()["plan"]
    assert undo["kind"] == "undo" and undo["executes"] is False and undo["requires_human_approval"] is True
    assert u.json()["state"] != "approved" and u.json()["approval"] is None   # undo is approval-gated too

    # the dict model: snapshot -> fix -> undo is the identity on every object the fix touched
    base = snapshot_states(fix)
    assert canonical(model_apply(model_apply(base, fix), undo)) == canonical(base)

    assert w.applied(undo).status_code in (409, 422)         # not approved yet: refused
    assert w.approve(undo).status_code == 201
    w.human_apply(undo)
    w.sync()
    assert w.applied(undo).status_code == 201
    assert canonical(w.fake.catalogs[SHOPS["acme"]]) == canonical(before_store)
    assert w.get(fix["plan_id"]).json()["state"] == "undone"
    assert finding_id in {f["finding_id"] for f in w.findings().values()}

    events = [e["event"] for e in _audit_events(w, fix["plan_id"], undo["plan_id"])]
    for needed in ("rr_fix_plan_created", "rr_fix_plan_approved", "rr_fix_plan_applied_by_human",
                   "rr_fix_undo_planned"):
        assert needed in events, (needed, events)


def test_full_chain_dead_link_to_draft_product_with_exact_undo(lbworld):
    finding = lbworld.findings()["shopify-menu-item-4005"]
    r = lbworld.plan(finding["finding_id"])
    assert r.status_code == 201, r.text
    decision = r.json()["plan"]
    assert r.json()["state"] == "draft" and decision["approvable"] is False
    assert [s["kind"] for s in decision["steps"]] == ["decision"]
    assert lbworld.approve(decision).status_code == 409               # an open decision is never approvable
    _run_full_chain(lbworld, finding["finding_id"], {"s1": "set_status_active"})


def _every_automatable_choice() -> list[tuple[str, str, str]]:
    """(entity, step, option) for every automatable option of every planted finding, read through the routes."""
    import tempfile
    from pathlib import Path

    out = []
    mp = pytest.MonkeyPatch()
    try:
        w = LBWorld(Path(tempfile.mkdtemp()), mp)
        w.sync()
        for entity, f in w.findings().items():
            plan = w.plan(f["finding_id"]).json()["plan"]
            out.extend((entity, step, opt) for step, opt in _automatable(plan))
    finally:
        mp.undo()
    return out


_CHOICES = _every_automatable_choice()


def test_planted_store_offers_automatable_options_at_all():
    assert len(_CHOICES) >= 3, _CHOICES


@pytest.mark.parametrize("entity,step,option", _CHOICES)
def test_every_automatable_option_round_trips_through_undo(lbworld, entity, step, option):
    finding = lbworld.findings()[entity]
    _run_full_chain(lbworld, finding["finding_id"], {step: option})


def test_audit_trail_is_append_only_and_hash_chained(lbworld):
    finding = lbworld.findings()["shopify-menu-item-4005"]
    fix = lbworld.plan(finding["finding_id"], {"s1": "set_status_unlisted"}).json()["plan"]
    seen: list[list[dict]] = []
    seen.append(lbworld.get(fix["plan_id"]).json()["audit"])
    assert lbworld.approve(fix).status_code == 201
    seen.append(lbworld.get(fix["plan_id"]).json()["audit"])
    lbworld.human_apply(fix)
    lbworld.sync()
    assert lbworld.applied(fix).status_code == 201
    seen.append(lbworld.get(fix["plan_id"]).json()["audit"])
    undo = lbworld.undo(fix).json()["plan"]
    seen.append(lbworld.get(fix["plan_id"]).json()["audit"] + lbworld.get(undo["plan_id"]).json()["audit"])
    for earlier, later in zip(seen, seen[1:]):
        assert len(later) >= len(earlier)
        assert later[:len(earlier)] == earlier                   # nothing rewritten, only appended
    chain = seen[-2]
    assert [e["seq"] for e in chain] == sorted(e["seq"] for e in chain)
    for prev, cur in zip(chain, chain[1:]):
        assert cur["prev_sha256"] == prev["entry_sha256"]
    # the ledger saw one event per state change, under deterministic ids
    types = [e["event_type"] for e in lbworld.ledger.events]
    assert types.count("rr_fix_plan_approved") == 1
    assert types.count("rr_fix_plan_applied_by_human") == 1 and types.count("rr_fix_undo_planned") == 1


def test_applied_answers_a_recheck_record_for_lane_c(lbworld):
    finding = lbworld.findings()["shopify-product-1002"]
    plan = lbworld.plan(finding["finding_id"]).json()["plan"]
    auto = _automatable(plan)
    assert auto, "an all-DENY sold-out product should offer allow_backorder"
    fix = lbworld.plan(finding["finding_id"], {auto[0][0]: auto[0][1]}).json()["plan"]
    assert lbworld.approve(fix).status_code == 201
    lbworld.human_apply(fix)
    lbworld.sync()
    rec = lbworld.applied(fix).json()["recheck_fix"]
    assert rec["fix_id"] == fix["plan_id"] and rec["finding_id"] == finding["finding_id"]
    assert rec["mode"] == "dry_run" and rec["applied_by"] == "op-admin-2"


def test_full_chain_publish_product_for_a_link_to_an_unpublished_product(tmp_path, monkeypatch):
    from test_lane_b_world import planted_catalog
    cat = planted_catalog()
    socks = next(p for p in cat["products"] if p["legacyResourceId"] == "1008")
    socks["onlineStoreUrl"] = None                       # ACTIVE but not on the Online Store; menu item 4014 links it
    w = LBWorld(tmp_path, monkeypatch, catalogs={"acme": cat, "beta": planted_catalog()})
    w.sync()
    finding = w.findings()["shopify-menu-item-4014"]
    decision = w.plan(finding["finding_id"]).json()["plan"]
    assert decision["case"] == "dead_link_unpublished_product"
    assert ("s1", "publish_product") in _automatable(decision)
    _run_full_chain(w, finding["finding_id"], {"s1": "publish_product"})


def test_zero_price_variant_never_gets_a_proposed_price(lbworld):
    finding = lbworld.findings()["shopify-variant-2005"]
    plan = lbworld.plan(finding["finding_id"]).json()["plan"]
    assert plan["case"] == "zero_price_variant" and plan["approvable"] is False
    assert not _automatable(plan)
    for s in plan["steps"]:
        for o in s["options"]:
            assert not o.get("changes"), o
    assert "proposed_value" not in canonical(plan)
