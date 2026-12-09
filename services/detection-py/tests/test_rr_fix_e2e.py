"""Lane B (fixer) end to end through the real routes: a connected fake store is synced (/stores/sync, Lane A's
catalog read), its broken-store-flow findings come from the real detect route, and every fixer route is driven over
HTTP: finding id -> plan -> choice -> approval -> applied by a person -> undo plan -> undo approval -> undo applied.
Fakes only (FakeShopify over httpx.MockTransport, an in-memory ledger that enforces the ledger's event contract).
"""

from __future__ import annotations

import copy
import json
import os
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import api
import rr_fix
from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn,
                          load_catalog_fixture, order, write_connections, write_secret)
from agents import broken_store_flows as bsf
from conftest import TEST_SERVICE_TOKEN
from rr_fix.gate import HEADER, ApprovalGate
from rr_fix.service import FixPlanService
from store_connector.ledger import _check
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
APPROVAL = "approval-TESTONLY-not-a-secret"
BOTH = {**AUTH, HEADER: APPROVAL}
STORE_TEXT = ("Old Mug", "Summer Hat", "Limited Drop", "Winter Sale", "Clearance", "old-mug", "summer-hat")


class ContractLedger(MemoryLedger):
    """MemoryLedger that also enforces HttpLedger's event contract (ids, names, printable summary)."""

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        _check(event_id, event_type, subject_id, summary)
        super().record(event_id, event_type, subject_id, payload, summary)


class World:
    """One fake store, its StoreService and a FixPlanService wired into api.py the way production wires them."""

    def __init__(self, tmp_path, monkeypatch, fixture: str = "planted", ledger_fails: tuple = ()):
        self.fx = load_catalog_fixture(fixture)
        self.fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES,
                                catalogs={"acme-store": {k: self.fx[k] for k in ("products", "collections", "menus")}})
        c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN))
        c["catalog_reads"] = True
        self.now = NOW
        self.store = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                                  transport=self.fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                                  now=lambda: self.now, compliance=AllowCompliance(), catalog_reads_enabled=True)
        self.ledger = ContractLedger(fail_types=ledger_fails)
        self.fixer = FixPlanService(store=api._HeldSnapshots(), ledger=self.ledger,
                                    gate=ApprovalGate.build(APPROVAL, TEST_SERVICE_TOKEN), now=lambda: self.now)
        monkeypatch.setattr(api, "STORE", self.store)
        monkeypatch.setattr(api, "FIXER", self.fixer)
        self.http = TestClient(api.app)

    def sync(self) -> dict:
        r = self.http.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
        assert r.status_code == 200, r.text
        return r.json()

    def findings(self) -> dict[str, dict]:
        snap = self.http.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
        r = self.http.post("/agents/broken-store-flows/detect", json={"client_id": "acme", "catalog": snap["catalog"]},
                           headers=AUTH)
        assert r.status_code == 200, r.text
        return {f["entity_id"]: f for f in r.json()["findings"]}

    def product(self, legacy_id: str) -> dict:
        return next(p for p in self.fake.catalogs["acme-store"]["products"] if p["legacyResourceId"] == legacy_id)

    def plan(self, finding_id: str, choices: dict | None = None, expect: int = 201):
        body = {"client_id": "acme", "finding_id": finding_id, **({"choices": choices} if choices else {})}
        r = self.http.post("/revenue-recovery/fix-plans", json=body, headers=AUTH)
        assert r.status_code == expect, r.text
        return r.json()

    def approve(self, plan: dict, expect: int = 201, approver: str = "op-andre", headers=None):
        r = self.http.post("/revenue-recovery/fix-plans/approve",
                           json={"client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
                                 "approver": approver}, headers=BOTH if headers is None else headers)
        assert r.status_code == expect, r.text
        return r.json()

    def applied(self, plan: dict, expect: int = 201, at=None, keys=None, by: str = "op-damon"):
        steps = keys if keys is not None else [s["idempotency_key"] for s in plan["steps"]]
        r = self.http.post("/revenue-recovery/fix-plans/applied",
                           json={"client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
                                 "step_keys": steps, "applied_by": by,
                                 "applied_at": (at or self.now).isoformat()}, headers=BOTH)
        assert r.status_code == expect, r.text
        return r.json()


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.sync()
    return w


def _code(r) -> str:
    return r.json()["detail"]["code"]


# ---- the whole chain, from the real entrypoints ----------------------------------------------------------------

def test_finding_to_plan_to_approval_to_human_apply_to_undo_end_to_end(world):
    finding = world.findings()["shopify-menu-item-4005"]          # BSF-1: the menu links to DRAFT product 1003
    requests_before = len(world.fake.requests)

    decision = world.plan(finding["finding_id"])
    plan = decision["plan"]
    assert decision["state"] == "draft" and plan["case"] == "dead_link_inactive_product"
    assert plan["executes"] is False and plan["requires_human_approval"] is True and plan["live_enabled"] is False
    assert [s["kind"] for s in plan["steps"]] == ["decision"]
    options = {o["option_id"]: o for o in plan["steps"][0]["options"]}
    assert set(options) == {"set_status_active", "set_status_unlisted", "remove_link", "repoint_link"}
    assert not options["remove_link"]["automatable"] and options["repoint_link"]["needs_input"]
    assert {o["object_id"] for o in plan["snapshot"]["objects"]} == {"shopify-menu-item-4005", "shopify-product-1003"}
    world.approve(plan, expect=409)                                  # an open decision is never approvable

    chosen = world.plan(finding["finding_id"], {"s1": "set_status_active"})
    plan = chosen["plan"]
    assert chosen["state"] == "ready" and plan["approvable"] and plan["plan_id"] != decision["plan"]["plan_id"]
    (step,) = plan["steps"]
    assert step["kind"] == "change" and step["chosen_option"] == "set_status_active"
    assert [(c["object_id"], c["field"], c["current_value"], c["proposed_value"]) for c in step["changes"]] == [
        ("shopify-product-1003", "status", "DRAFT", "ACTIVE"),
        ("shopify-product-1003", "online_store_published", False, True)]
    assert step["changes"][0]["operation"] == {"name": "productUpdate", "verified": False,
                                               "source": "unverified: needs a docs check"}
    publish = step["changes"][1]["operation"]
    assert publish["name"] == "publishablePublish" and publish["verified"] is True
    assert world.http.get(f"/revenue-recovery/fix-plans/{decision['plan']['plan_id']}?client_id=acme",
                          headers=AUTH).json()["state"] == "superseded"

    approved = world.approve(plan)
    assert approved["state"] == "approved" and approved["approval"]["plan_sha256"] == plan["plan_sha256"]
    assert approved["approval"]["approver"] == "op-andre"
    assert approved["approval"]["approved_at"] == "2026-10-24T12:00:00Z"

    world.now = NOW + timedelta(minutes=30)
    done = world.applied(plan)
    assert done["state"] == "applied"
    assert len(world.fake.requests) == requests_before              # plan, choose, approve, applied: no store call
    fix = done["recheck_fix"]                                        # Lane C's FixRecord shape
    assert set(fix) == {"fix_id", "finding_id", "mode", "plan_steps", "applied_by_human", "applied_by", "applied_at"}
    assert fix["fix_id"] == plan["plan_id"] and fix["finding_id"] == finding["finding_id"]
    assert fix["mode"] == "dry_run" and fix["applied_by_human"] is True and fix["applied_by"] == "op-damon"
    assert len(fix["plan_steps"]) == 2 and all(len(s) <= 500 for s in fix["plan_steps"])
    assert '"DRAFT" -> "ACTIVE"' in fix["plan_steps"][0]

    undo = world.http.post("/revenue-recovery/fix-plans/undo", json={"client_id": "acme", "plan_id": plan["plan_id"]},
                           headers=AUTH)
    assert undo.status_code == 201, undo.text
    uplan = undo.json()["plan"]
    assert uplan["kind"] == "undo" and uplan["parent_plan_id"] == plan["plan_id"] and uplan["executes"] is False
    assert [(c["field"], c["current_value"], c["proposed_value"], c["operation"]["name"])
            for c in uplan["steps"][0]["changes"]] == [
        ("online_store_published", True, False, "publishableUnpublish"), ("status", "ACTIVE", "DRAFT", "productUpdate")]
    # the store has not been re-read since the person applied the fix: the undo is not approvable against it yet
    assert _code(world.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
        "client_id": "acme", "plan_id": uplan["plan_id"], "plan_sha256": uplan["plan_sha256"],
        "approver": "op-andre"})) == "PLAN_STALE"
    p = world.product("1003")                                         # what the person did in the admin
    p["status"], p["onlineStoreUrl"] = "ACTIVE", "https://example.com/products/old-mug"
    world.sync()
    assert "shopify-menu-item-4005" not in world.findings()          # the leak is gone on the new snapshot
    world.approve(uplan)
    world.now = NOW + timedelta(hours=1)
    world.applied(uplan)
    fwd = world.http.get(f"/revenue-recovery/fix-plans/{plan['plan_id']}?client_id=acme", headers=AUTH).json()
    assert fwd["state"] == "undone"

    events = [e["event_type"] for e in world.ledger.events]
    assert events == ["rr_fix_plan_created", "rr_fix_plan_created", "rr_fix_plan_approved",
                      "rr_fix_plan_applied_by_human", "rr_fix_undo_planned", "rr_fix_plan_approved",
                      "rr_fix_plan_applied_by_human"]
    assert rr_fix.LIVE_ENABLED is False


def test_audit_trail_is_hash_chained_and_holds_no_store_text(world):
    f = world.findings()["shopify-menu-item-4005"]
    plan = world.plan(f["finding_id"], {"s1": "set_status_unlisted"})["plan"]
    world.approve(plan)
    view = world.applied(plan)
    audit = view["audit"]
    assert [a["event"] for a in audit] == ["rr_fix_plan_created", "rr_fix_plan_approved",
                                           "rr_fix_plan_applied_by_human"]
    assert audit[0]["prev_sha256"] is None
    for prev, cur in zip(audit, audit[1:]):
        assert cur["prev_sha256"] == prev["entry_sha256"]
    blob = json.dumps(world.ledger.events) + json.dumps(audit)
    assert not any(t in blob for t in STORE_TEXT)
    assert APPROVAL not in blob and TOKEN not in blob


# ---- every finding kind gets a plan; only determined, reversible options are automatable ------------------------

def test_every_planted_finding_gets_a_plan_with_its_case(world):
    cases = {}
    for entity, f in world.findings().items():
        plan = world.plan(f["finding_id"])["plan"]
        auto = sorted(o["option_id"] for o in plan["steps"][0]["options"] if o["automatable"])
        cases[entity] = (plan["case"], auto)
    assert cases == {
        "shopify-menu-item-4004": ("empty_collection_link", []),
        "shopify-menu-item-4005": ("dead_link_inactive_product", ["set_status_active", "set_status_unlisted"]),
        "shopify-menu-item-4006": ("dead_link_missing_product", []),
        "shopify-menu-item-4008": ("dead_link_missing_collection", []),
        # linked from menu item 4003: unpublishing it would create a dead link, so that option is not offered
        "shopify-product-1002": ("unbuyable_product", ["allow_backorder"]),
        "shopify-variant-2005": ("zero_price_variant", []),
    }


@pytest.mark.parametrize("entity,option", [("shopify-variant-2005", "set_price"),
                                           ("shopify-menu-item-4006", "remove_link"),
                                           ("shopify-menu-item-4004", "add_products")])
def test_a_manual_option_is_never_a_plan_change(world, entity, option):
    f = world.findings()[entity]
    r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": "acme", "finding_id": f["finding_id"], "choices": {"s1": option}})
    assert r.status_code == 422 and _code(r) == "CHOICE_NOT_AUTOMATABLE"


def test_unknown_step_or_option_is_refused(world):
    f = world.findings()["shopify-menu-item-4005"]
    for choices, code in (({"s2": "set_status_active"}, "CHOICE_UNKNOWN_STEP"), ({"s1": "delete_store"},
                                                                                "CHOICE_UNKNOWN_OPTION")):
        r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                            json={"client_id": "acme", "finding_id": f["finding_id"], "choices": choices})
        assert r.status_code == 422 and _code(r) == code


def test_unbuyable_product_backorder_plan_changes_every_variant(world):
    f = world.findings()["shopify-product-1002"]
    plan = world.plan(f["finding_id"], {"s1": "allow_backorder"})["plan"]
    changes = plan["steps"][0]["changes"]
    assert [(c["object_id"], c["current_value"], c["proposed_value"]) for c in changes] == [
        ("shopify-variant-2003", "DENY", "CONTINUE"), ("shopify-variant-2004", "DENY", "CONTINUE")]
    assert {o["object_id"] for o in plan["snapshot"]["objects"]} == {"shopify-product-1002", "shopify-menu-item-4003"}


def test_unpublished_active_product_gets_a_verified_publish_option(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.product("1001")["onlineStoreUrl"] = None                       # ACTIVE, linked from no menu: make one link it
    w.fake.catalogs["acme-store"]["menus"][0]["items"][2]["resourceId"] = "gid://shopify/Product/1001"
    w.sync()
    f = w.findings()["shopify-menu-item-4006"]
    plan = w.plan(f["finding_id"], {"s1": "publish_product"})["plan"]
    assert plan["case"] == "dead_link_unpublished_product"
    (c,) = plan["steps"][0]["changes"]
    assert (c["field"], c["current_value"], c["proposed_value"], c["operation"]["name"], c["operation"]["verified"]) \
        == ("online_store_published", False, True, "publishablePublish", True)


# ---- the approval gate: deny by default ---------------------------------------------------------------------------

def test_approval_and_applied_need_the_separate_approval_token(world):
    plan = world.plan(world.findings()["shopify-menu-item-4005"]["finding_id"], {"s1": "set_status_active"})["plan"]
    body = {"client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "approver": "op-a"}
    url = "/revenue-recovery/fix-plans/approve"
    assert world.http.post(url, json=body).status_code == 401                           # no service token
    assert _code(world.http.post(url, json=body, headers=AUTH)) == "APPROVAL_TOKEN_REQUIRED"
    assert _code(world.http.post(url, json=body, headers={**AUTH, HEADER: "wrong-token-123"})) == \
        "APPROVAL_TOKEN_INVALID"
    non_ascii = "caf\u00e9-token".encode("latin-1")                # sent as raw header bytes
    assert _code(world.http.post(url, json=body, headers={**AUTH, HEADER: non_ascii})) == "APPROVAL_TOKEN_INVALID"
    assert _code(world.http.post(url, json=body, headers={**AUTH, HEADER: TEST_SERVICE_TOKEN})) == \
        "APPROVAL_TOKEN_INVALID"
    applied = {"client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
               "step_keys": [plan["steps"][0]["idempotency_key"]], "applied_by": "op-a",
               "applied_at": NOW.isoformat()}
    assert _code(world.http.post("/revenue-recovery/fix-plans/applied", json=applied, headers=AUTH)) == \
        "APPROVAL_TOKEN_REQUIRED"
    assert world.http.get(f"/revenue-recovery/fix-plans/{plan['plan_id']}?client_id=acme",
                          headers=AUTH).json()["state"] == "ready"


def test_unconfigured_or_service_equal_approval_token_refuses_every_approval(world, tmp_path, monkeypatch):
    plan = world.plan(world.findings()["shopify-menu-item-4005"]["finding_id"], {"s1": "set_status_active"})["plan"]
    assert not ApprovalGate.build(TEST_SERVICE_TOKEN, TEST_SERVICE_TOKEN).configured
    assert not ApprovalGate.from_env({}, TEST_SERVICE_TOKEN).configured
    assert not ApprovalGate.from_env({"RR_FIX_APPROVAL_TOKEN_FILE": "relative/path"}, TEST_SERVICE_TOKEN).configured
    loose = write_secret(tmp_path, "loose.token", APPROVAL, mode=0o644)
    assert not ApprovalGate.from_env({"RR_FIX_APPROVAL_TOKEN_FILE": loose}, TEST_SERVICE_TOKEN).configured
    good = write_secret(tmp_path, "approval.token", APPROVAL)
    assert ApprovalGate.from_env({"RR_FIX_APPROVAL_TOKEN_FILE": good}, TEST_SERVICE_TOKEN).configured
    assert "TESTONLY" not in repr(ApprovalGate.build(APPROVAL, None))
    monkeypatch.setattr(world.fixer, "_gate", ApprovalGate(None))
    r = world.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "approver": "op-a"})
    assert r.status_code == 503 and _code(r) == "APPROVAL_NOT_CONFIGURED"


def test_approval_binds_the_exact_hash_and_one_approver(world):
    plan = world.plan(world.findings()["shopify-menu-item-4005"]["finding_id"], {"s1": "set_status_active"})["plan"]
    r = world.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": "0" * 64, "approver": "op-a"})
    assert r.status_code == 409 and _code(r) == "PLAN_HASH_MISMATCH"
    world.approve(plan, approver="op-a")
    again = world.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "approver": "op-a"})
    assert again.status_code == 200 and again.headers["Idempotent-Replay"] == "true"
    assert _code(world.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
        "approver": "op-b"})) == "APPROVAL_CONFLICT"


def test_a_store_change_before_approval_makes_the_plan_stale(world):
    plan = world.plan(world.findings()["shopify-product-1002"]["finding_id"], {"s1": "allow_backorder"})["plan"]
    v = world.product("1002")["variants"]["nodes"][0]
    v["inventoryPolicy"] = "CONTINUE"                                # someone changed one variant in the admin
    world.sync()
    r = world.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "approver": "op-a"})
    assert r.status_code == 409 and _code(r) in ("PLAN_STALE", "FINDING_GONE")


def test_a_fixed_store_before_approval_is_finding_gone(world):
    plan = world.plan(world.findings()["shopify-menu-item-4005"]["finding_id"], {"s1": "set_status_active"})["plan"]
    p = world.product("1003")
    p["status"], p["onlineStoreUrl"] = "ACTIVE", "https://example.com/products/old-mug"
    world.sync()
    r = world.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "approver": "op-a"})
    assert _code(r) == "FINDING_GONE"


def test_a_newer_plan_voids_the_earlier_approval(world):
    fid = world.findings()["shopify-menu-item-4005"]["finding_id"]
    a = world.plan(fid, {"s1": "set_status_active"})["plan"]
    world.approve(a)
    b = world.plan(fid, {"s1": "set_status_unlisted"})
    old = world.http.get(f"/revenue-recovery/fix-plans/{a['plan_id']}?client_id=acme", headers=AUTH).json()
    assert old["state"] == "superseded" and old["approval_void"] is True
    assert "rr_fix_approval_voided" in [e["event_type"] for e in world.ledger.events]
    r = world.http.post("/revenue-recovery/fix-plans/applied", headers=BOTH, json={
        "client_id": "acme", "plan_id": a["plan_id"], "plan_sha256": a["plan_sha256"],
        "step_keys": [a["steps"][0]["idempotency_key"]], "applied_by": "op-a", "applied_at": NOW.isoformat()})
    assert r.status_code == 409 and _code(r) == "APPROVAL_VOID"
    assert b["state"] == "ready"


def test_applied_checks_steps_time_and_order(world):
    plan = world.plan(world.findings()["shopify-menu-item-4005"]["finding_id"], {"s1": "set_status_active"})["plan"]
    r = world.http.post("/revenue-recovery/fix-plans/applied", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
        "step_keys": [plan["steps"][0]["idempotency_key"]], "applied_by": "op-a", "applied_at": NOW.isoformat()})
    assert _code(r) == "PLAN_STATE"                                  # not approved yet
    world.approve(plan)
    world.applied(plan, expect=422, keys=["a" * 32])
    world.applied(plan, expect=422, at=NOW - timedelta(minutes=5))   # before the approval
    world.applied(plan, expect=422, at=NOW + timedelta(minutes=5))   # in the future
    world.applied(plan)


# ---- idempotency ------------------------------------------------------------------------------------------------

def test_replays_are_idempotent_and_a_different_body_under_one_key_is_refused(world):
    fid = world.findings()["shopify-menu-item-4005"]["finding_id"]
    first = world.plan(fid, {"s1": "set_status_active"})
    world.sync()                                                     # a new snapshot id, the same store content
    again = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                            json={"client_id": "acme", "finding_id": fid, "choices": {"s1": "set_status_active"}})
    assert again.status_code == 200 and again.headers["Idempotent-Replay"] == "true"
    assert again.json()["plan"] == first["plan"]
    plan = first["plan"]
    world.approve(plan)
    world.applied(plan)
    replay = world.http.post("/revenue-recovery/fix-plans/applied", headers=BOTH, json={
        "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
        "step_keys": [plan["steps"][0]["idempotency_key"]], "applied_by": "op-damon", "applied_at": NOW.isoformat()})
    assert replay.status_code == 200 and replay.headers["Idempotent-Replay"] == "true"
    other = world.applied(plan, expect=409, by="op-someone-else")
    assert other["detail"]["code"] == "STEP_KEY_CONFLICT"
    assert sum(e["event_type"] == "rr_fix_plan_applied_by_human" for e in world.ledger.events) == 1
    # a finding whose plan is applied and not undone takes no new plan
    r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": "acme", "finding_id": fid, "choices": {"s1": "set_status_unlisted"}})
    assert _code(r) == "FINDING_HAS_APPLIED_PLAN"


def test_one_store_change_carried_by_two_plans_is_applied_once(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    menu = w.fake.catalogs["acme-store"]["menus"][0]["items"]
    menu[3]["resourceId"] = "gid://shopify/Product/1003"             # a second link (4007) to DRAFT product 1003
    w.sync()
    found = w.findings()
    a = w.plan(found["shopify-menu-item-4005"]["finding_id"], {"s1": "set_status_active"})["plan"]
    b = w.plan(found["shopify-menu-item-4007"]["finding_id"], {"s1": "set_status_active"})["plan"]
    assert a["steps"][0]["idempotency_key"] == b["steps"][0]["idempotency_key"]   # the same mutation, one key
    w.approve(a)
    w.approve(b)
    w.applied(a)
    assert w.applied(b, expect=409)["detail"]["code"] == "STEP_ALREADY_APPLIED"


def test_plan_ids_are_deterministic_across_services(tmp_path, monkeypatch):
    ids = []
    for n in range(2):
        d = tmp_path / str(n)
        d.mkdir()
        w = World(d, monkeypatch)
        w.sync()
        ids.append(w.plan(w.findings()["shopify-product-1002"]["finding_id"], {"s1": "allow_backorder"})["plan"])
    assert ids[0] == ids[1]


# ---- fail closed ----------------------------------------------------------------------------------------------

def test_ledger_down_stores_nothing(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, ledger_fails=("rr_fix_plan_created",))
    w.sync()
    f = w.findings()["shopify-menu-item-4005"]
    r = w.http.post("/revenue-recovery/fix-plans", json={"client_id": "acme", "finding_id": f["finding_id"]},
                    headers=AUTH)
    assert r.status_code == 503 and _code(r) == "LEDGER_UNAVAILABLE"
    assert w.fixer._total == 0 and not w.fixer._clients["acme"].plans


def test_ledger_down_at_approval_leaves_the_plan_unapproved(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, ledger_fails=("rr_fix_plan_approved",))
    w.sync()
    plan = w.plan(w.findings()["shopify-menu-item-4005"]["finding_id"], {"s1": "set_status_active"})["plan"]
    assert w.approve(plan, expect=503)["detail"]["code"] == "LEDGER_UNAVAILABLE"
    view = w.http.get(f"/revenue-recovery/fix-plans/{plan['plan_id']}?client_id=acme", headers=AUTH).json()
    assert view["state"] == "ready" and view["approval"] is None


def test_unknown_finding_other_tenant_and_missing_catalog(world, tmp_path, monkeypatch):
    r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": "acme", "finding_id": "rrf1-" + "0" * 40})
    assert r.status_code == 404 and _code(r) == "FINDING_NOT_IN_SNAPSHOT"
    r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": "other", "finding_id": "rrf1-" + "0" * 40})
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "NOT_CONNECTED"     # the connector's own refusal
    plan = world.plan(world.findings()["shopify-menu-item-4005"]["finding_id"])["plan"]
    assert world.http.get(f"/revenue-recovery/fix-plans/{plan['plan_id']}?client_id=other",
                          headers=AUTH).status_code == 404
    assert world.http.get(f"/revenue-recovery/fix-plans/{plan['plan_id']}?client_id=bad%20id",
                          headers=AUTH).status_code == 422
    monkeypatch.setattr(world.store, "_catalog_enabled", False)    # catalog reads off: the order scope only
    world.fake.scopes = ["read_orders"]
    world.sync()
    r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": "acme", "finding_id": "rrf1-" + "0" * 40})
    assert r.status_code == 409 and _code(r) == "SNAPSHOT_HAS_NO_CATALOG"


def test_request_bodies_are_strict(world):
    r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": "acme", "finding_id": "rrf1-" + "0" * 40, "execute": True})
    assert r.status_code == 422
    r = world.http.post("/revenue-recovery/fix-plans/applied", headers=BOTH, json={
        "client_id": "acme", "plan_id": "rrfp1-" + "0" * 40, "plan_sha256": "0" * 64, "step_keys": [],
        "applied_by": "someone@example.com", "applied_at": "2026-10-24T12:00:00"})
    assert r.status_code == 422
    locs = {tuple(e["loc"]) for e in r.json()["detail"]}
    assert ("body", "step_keys") in locs and ("body", "applied_by") in locs and ("body", "applied_at") in locs
    assert world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                           content=b"x" * (api.DEFAULT_BODY_BYTES + 1)).status_code == 413


def test_the_plan_store_is_capped_per_client(world, monkeypatch):
    monkeypatch.setattr(world.fixer, "_max_client", 1)
    found = world.findings()
    world.plan(found["shopify-menu-item-4005"]["finding_id"])
    r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": "acme", "finding_id": found["shopify-product-1002"]["finding_id"]})
    assert r.status_code == 503 and _code(r) == "FIX_STORE_FULL"


def test_fixer_module_has_no_network_or_write_client():
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "rr_fix")
    text = "".join(open(os.path.join(src, n)).read() for n in sorted(os.listdir(src)) if n.endswith(".py"))
    for banned in ("httpx", "requests", "urllib", "socket", "ShopifySession", "subprocess"):
        assert banned not in text, banned
    assert bsf.AGENT_ID == "broken-store-flows-v1"
    assert copy.deepcopy(rr_fix.LIVE_ENABLED) is False


@pytest.mark.parametrize("held", [b"not json", b"[]", b'{"client_id": "acme", "catalog": {"products": 1}}',
                                  b'{"client_id": "someone-else", "catalog": {}}'])
def test_a_malformed_or_foreign_held_snapshot_is_refused_not_a_500(world, monkeypatch, held):
    monkeypatch.setattr(world.store, "snapshot", lambda client_id: held)
    r = world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": "acme", "finding_id": "rrf1-" + "0" * 40})
    assert r.status_code == 409 and _code(r) == "SNAPSHOT_HAS_NO_CATALOG"


def test_unknown_client_ids_leave_no_state(world):
    for i in range(50):
        world.http.get(f"/revenue-recovery/fix-plans/rrfp1-{'0' * 40}?client_id=ghost-{i}", headers=AUTH)
        world.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
            "client_id": f"ghost-{i}", "plan_id": "rrfp1-" + "1" * 40, "plan_sha256": "2" * 64, "approver": "op-a"})
        world.http.post("/revenue-recovery/fix-plans/undo", headers=AUTH,
                        json={"client_id": f"ghost-{i}", "plan_id": "rrfp1-" + "1" * 40})
        world.http.post("/revenue-recovery/fix-plans", headers=AUTH,
                        json={"client_id": f"ghost-{i}", "finding_id": "rrf1-" + "0" * 40})
    assert set(world.fixer._clients) <= {"acme"}


def test_going_back_to_an_earlier_choice_revives_it_for_a_fresh_approval(world):
    fid = world.findings()["shopify-menu-item-4005"]["finding_id"]
    a = world.plan(fid, {"s1": "set_status_active"})["plan"]
    first = world.approve(a)["approval"]
    b = world.plan(fid, {"s1": "set_status_unlisted"})["plan"]
    again = world.plan(fid, {"s1": "set_status_active"})                # the reviewer goes back to A
    assert again["plan"] == a and again["state"] == "ready" and again["approval_void"] is True
    assert world.approve(b, expect=409)["detail"]["code"] == "PLAN_STATE"   # B is superseded now
    view = world.approve(a)                                            # the same approver, the same second
    assert view["state"] == "approved" and view["approval_void"] is False
    assert view["voided_approvals"] == [first] and view["approval"]["seq"] == 2
    assert view["approval"]["approval_id"] != first["approval_id"]     # a new record, never the voided one's id
    ids = [e["event_id"] for e in world.ledger.events]
    assert len(ids) == len(set(ids))                                   # no ledger event id is reused
    assert [e["event_type"] for e in world.ledger.events if a["plan_id"] in e["event_id"]] == [
        "rr_fix_plan_created", "rr_fix_plan_approved", "rr_fix_approval_voided", "rr_fix_plan_reselected",
        "rr_fix_plan_approved"]
    world.applied(a)
