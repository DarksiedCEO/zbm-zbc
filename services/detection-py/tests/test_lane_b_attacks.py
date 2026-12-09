"""Lane B tester (eng-fix-2), spec item 2: attacks on the fix-plan routes, from the spec.

Every attack goes through the real HTTP app. A refused attack must be a 4xx/503 with a closed reason code, change
nothing (no new approval, no applied record, no extra ledger event), and never be a 500.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
from datetime import timedelta

import pytest

import api
from test_lane_b_world import (synced_world, APPROVAL_HEADER, APPROVAL_TOKEN, AUTH, SHOPS, LBWorld, NetworkTripwire,
                               change_keys, planted_catalog)

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
FIX_PKG = SRC / "rr_fix"


@pytest.fixture
def lbworld(tmp_path, monkeypatch) -> LBWorld:
    """Both tenants synced from Lane A's planted catalog."""
    return synced_world(tmp_path, monkeypatch)


def _ready(w: LBWorld, entity: str = "shopify-menu-item-4005", option: str = "set_status_active",
           client: str = "acme") -> dict:
    finding = w.findings(client)[entity]
    r = w.plan(finding["finding_id"], {"s1": option}, client=client)
    assert r.status_code == 201, r.text
    return r.json()["plan"]


def _code(r) -> str:
    return r.json()["detail"]["code"]


def _ledger_types(w: LBWorld) -> list[str]:
    return [e["event_type"] for e in w.ledger.events]


# ---- stale or tampered hash --------------------------------------------------------------------------------------

@pytest.mark.parametrize("mutate", [
    lambda h: ("0" if h[0] != "0" else "1") + h[1:],          # one nibble flipped
    lambda h: h[::-1],                                         # reversed
    lambda h: "f" * 64,
])
def test_approve_with_a_tampered_hash_is_refused_and_records_nothing(lbworld, mutate):
    plan = _ready(lbworld)
    before = _ledger_types(lbworld)
    r = lbworld.approve(plan, sha=mutate(plan["plan_sha256"]))
    assert r.status_code == 409 and _code(r) == "PLAN_HASH_MISMATCH"
    assert _ledger_types(lbworld) == before
    assert lbworld.get(plan["plan_id"]).json()["approval"] is None


def test_approve_with_another_plans_hash_is_refused(lbworld):
    a = _ready(lbworld, option="set_status_active")
    b = _ready(lbworld, "shopify-product-1002", "allow_backorder")
    r = lbworld.approve(a, sha=b["plan_sha256"])
    assert r.status_code == 409 and _code(r) == "PLAN_HASH_MISMATCH"


def test_approve_a_stale_plan_after_the_store_changed_is_refused(lbworld):
    plan = _ready(lbworld)
    # someone changes the product by hand before approval: the plan's current_value is no longer true
    node = next(p for p in lbworld.fake.catalogs[SHOPS["acme"]]["products"] if p["legacyResourceId"] == "1003")
    node["status"] = "ARCHIVED"
    lbworld.sync()
    r = lbworld.approve(plan)
    assert r.status_code == 409 and _code(r) in ("PLAN_STALE", "FINDING_GONE")
    assert lbworld.get(plan["plan_id"]).json()["approval"] is None


# ---- approve twice -----------------------------------------------------------------------------------------------

def test_approve_twice_same_approver_is_a_replay_with_one_record(lbworld):
    plan = _ready(lbworld)
    first = lbworld.approve(plan)
    second = lbworld.approve(plan)
    assert first.status_code == 201 and second.status_code == 200
    assert second.headers.get("Idempotent-Replay") == "true"
    assert first.json()["approval"] == second.json()["approval"]
    assert _ledger_types(lbworld).count("rr_fix_plan_approved") == 1


def test_approve_twice_other_approver_is_refused(lbworld):
    plan = _ready(lbworld)
    assert lbworld.approve(plan, approver="op-a").status_code == 201
    r = lbworld.approve(plan, approver="op-b")
    assert r.status_code == 409 and _code(r) == "APPROVAL_CONFLICT"
    assert lbworld.get(plan["plan_id"]).json()["approval"]["approver"] == "op-a"


# ---- wrong principal / unauthenticated ---------------------------------------------------------------------------

@pytest.mark.parametrize("headers,status", [
    ({}, 401),                                                          # nothing
    ({APPROVAL_HEADER: APPROVAL_TOKEN}, 401),                           # approval token but no service auth
    ({"Authorization": f"Bearer {APPROVAL_TOKEN}", APPROVAL_HEADER: APPROVAL_TOKEN}, 401),  # token swap
    (AUTH, 401),                                                        # service auth, no approval token
    ({**AUTH, APPROVAL_HEADER: "wrong-token"}, 403),
    ({**AUTH, APPROVAL_HEADER: AUTH["Authorization"].removeprefix("Bearer ")}, 403),  # the service token
    ({**AUTH, APPROVAL_HEADER: APPROVAL_TOKEN + " "}, 403),
    ({**AUTH, APPROVAL_HEADER: APPROVAL_TOKEN[:-1]}, 403),
    ({**AUTH, APPROVAL_HEADER: ""}, 401),
])
def test_approve_and_applied_refuse_the_wrong_principal(lbworld, headers, status):
    plan = _ready(lbworld)
    r = lbworld.approve(plan, headers=headers)
    assert r.status_code == status, r.text
    assert lbworld.get(plan["plan_id"]).json()["approval"] is None
    assert lbworld.approve(plan).status_code == 201
    r = lbworld.applied(plan, headers=headers)
    assert r.status_code == status, r.text
    assert lbworld.get(plan["plan_id"]).json()["applied"] is None


def test_non_ascii_approval_token_is_a_403_not_a_500(lbworld):
    plan = _ready(lbworld)
    raw = lbworld.http.post("/revenue-recovery/fix-plans/approve",
                            content=json.dumps({"client_id": "acme", "plan_id": plan["plan_id"],
                                                "plan_sha256": plan["plan_sha256"], "approver": "op-x"}).encode(),
                            headers={**AUTH, "content-type": "application/json",
                                     APPROVAL_HEADER: "tokén".encode("latin-1")})
    assert raw.status_code in (401, 403), raw.text


def test_unconfigured_approval_gate_denies_by_default(tmp_path, monkeypatch):
    w = LBWorld(tmp_path, monkeypatch, approval_token=None)
    w.sync()
    plan = _ready(w)
    r = w.approve(plan)
    assert r.status_code == 503 and _code(r) == "APPROVAL_NOT_CONFIGURED"


def test_approval_token_equal_to_the_service_token_is_never_accepted(tmp_path, monkeypatch):
    """Whoever holds API access must not be able to approve: an approval secret equal to the service token is
    treated as not configured (added after hand mutant M4 survived)."""
    service = AUTH["Authorization"].removeprefix("Bearer ")
    w = LBWorld(tmp_path, monkeypatch, approval_token=service)
    w.sync()
    plan = _ready(w)
    r = w.approve(plan, headers={**AUTH, APPROVAL_HEADER: service})
    assert r.status_code == 503 and _code(r) == "APPROVAL_NOT_CONFIGURED"
    assert w.get(plan["plan_id"]).json()["approval"] is None


@pytest.mark.parametrize("route", ["", "/approve", "/applied", "/undo"])
def test_every_fix_route_needs_service_auth(lbworld, route):
    r = lbworld.http.post(f"/revenue-recovery/fix-plans{route}", json={"client_id": "acme"})
    assert r.status_code == 401
    r = lbworld.http.get("/revenue-recovery/fix-plans/rrfp1-" + "0" * 40, params={"client_id": "acme"})
    assert r.status_code == 401


# ---- edit or reorder after approval ------------------------------------------------------------------------------

def test_new_choice_after_approval_voids_the_approval(lbworld):
    finding = lbworld.findings()["shopify-menu-item-4005"]
    a = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"}).json()["plan"]
    assert lbworld.approve(a).status_code == 201
    b = lbworld.plan(finding["finding_id"], {"s1": "set_status_unlisted"}).json()["plan"]
    assert b["plan_id"] != a["plan_id"]
    r = lbworld.applied(a)
    assert r.status_code == 409 and _code(r) == "APPROVAL_VOID"
    assert lbworld.get(b["plan_id"]).json()["approval"] is None       # the new plan is not approved by inheritance
    assert lbworld.applied(b).status_code in (409, 422)
    assert "rr_fix_approval_voided" in _ledger_types(lbworld)


def test_stored_plan_edited_in_place_after_approval_is_never_recorded_applied(lbworld):
    plan = _ready(lbworld)
    assert lbworld.approve(plan).status_code == 201
    entry = lbworld.fixer._clients["acme"].plans[plan["plan_id"]]
    entry.plan["steps"][0]["changes"][0]["proposed_value"] = "ARCHIVED"     # someone edits the stored plan
    r = lbworld.applied(plan)
    assert r.status_code == 409 and _code(r) in ("PLAN_HASH_MISMATCH", "APPROVAL_VOID")
    assert lbworld.get(plan["plan_id"]).json()["applied"] is None


def test_stored_plan_steps_reordered_after_approval_is_never_recorded_applied(lbworld):
    finding = lbworld.findings()["shopify-menu-item-4005"]
    plan = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"}).json()["plan"]
    assert len(plan["steps"][0]["changes"]) >= 2
    assert lbworld.approve(plan).status_code == 201
    entry = lbworld.fixer._clients["acme"].plans[plan["plan_id"]]
    entry.plan["steps"][0]["changes"].reverse()
    r = lbworld.applied(plan)
    assert r.status_code == 409, r.text


@pytest.mark.parametrize("keys", [
    lambda k: [],
    lambda k: k + k,
    lambda k: k + ["0" * 32],
    lambda k: ["0" * 32],
    lambda k: [x.upper() for x in k],
])
def test_applied_with_other_step_keys_is_refused(lbworld, keys):
    plan = _ready(lbworld)
    assert lbworld.approve(plan).status_code == 201
    r = lbworld.applied(plan, keys=keys(change_keys(plan)))
    assert r.status_code == 422, r.text
    assert lbworld.get(plan["plan_id"]).json()["applied"] is None


def test_applied_before_approval_time_or_in_future_is_refused(lbworld):
    plan = _ready(lbworld)
    assert lbworld.approve(plan).status_code == 201
    assert _code(lbworld.applied(plan, at=lbworld.now - timedelta(hours=1))) == "APPLIED_BEFORE_APPROVAL"
    assert _code(lbworld.applied(plan, at=lbworld.now + timedelta(days=1))) == "APPLIED_AT_IN_FUTURE"


# ---- replay an old approval --------------------------------------------------------------------------------------

def test_fix_approval_does_not_approve_its_undo(lbworld):
    plan = _ready(lbworld)
    assert lbworld.approve(plan).status_code == 201
    lbworld.human_apply(plan)
    lbworld.sync()
    assert lbworld.applied(plan).status_code == 201
    undo = lbworld.undo(plan).json()["plan"]
    r = lbworld.applied(undo)
    assert r.status_code in (409, 422) and lbworld.get(undo["plan_id"]).json()["applied"] is None
    r = lbworld.applied(undo, sha=plan["plan_sha256"])                    # the fix's approved hash on the undo
    assert r.status_code == 409


def test_undone_fix_cannot_be_approved_or_applied_again(lbworld):
    plan = _ready(lbworld)
    assert lbworld.approve(plan).status_code == 201
    lbworld.human_apply(plan)
    lbworld.sync()
    assert lbworld.applied(plan).status_code == 201
    undo = lbworld.undo(plan).json()["plan"]
    assert lbworld.approve(undo).status_code == 201
    lbworld.human_apply(undo)
    lbworld.sync()
    assert lbworld.applied(undo).status_code == 201
    # replay of the old approval and the old applied record: the plan is undone, nothing new is recorded
    before = _ledger_types(lbworld)
    lbworld.approve(plan, approver="op-other")
    r = lbworld.applied(plan, by="op-other")
    assert r.status_code >= 400
    assert _ledger_types(lbworld) == before
    assert lbworld.get(plan["plan_id"]).json()["state"] == "undone"


def test_undo_of_an_unapplied_plan_and_undo_of_an_undo_are_refused(lbworld):
    plan = _ready(lbworld)
    assert lbworld.undo(plan).status_code == 409
    assert lbworld.approve(plan).status_code == 201
    assert lbworld.undo(plan).status_code == 409
    lbworld.human_apply(plan)
    lbworld.sync()
    assert lbworld.applied(plan).status_code == 201
    u1 = lbworld.undo(plan)
    u2 = lbworld.undo(plan)
    assert u1.status_code == 201 and u2.status_code == 200 and u1.json()["plan"] == u2.json()["plan"]
    assert lbworld.undo(u1.json()["plan"]).status_code in (409, 422)


# ---- same idempotency key, different body ------------------------------------------------------------------------

def test_applied_same_plan_different_body_is_refused(lbworld):
    plan = _ready(lbworld)
    assert lbworld.approve(plan).status_code == 201
    assert lbworld.applied(plan, by="op-a").status_code == 201
    replay = lbworld.applied(plan, by="op-a")
    assert replay.status_code == 200 and replay.headers.get("Idempotent-Replay") == "true"
    r = lbworld.applied(plan, by="op-b")
    assert r.status_code == 409 and _code(r) == "STEP_KEY_CONFLICT"
    r = lbworld.applied(plan, by="op-a", at=lbworld.now - timedelta(seconds=0) + timedelta(seconds=30))
    assert r.status_code == 409 and _code(r) == "STEP_KEY_CONFLICT"
    assert _ledger_types(lbworld).count("rr_fix_plan_applied_by_human") == 1


def test_plan_request_replay_returns_the_same_plan(lbworld):
    finding = lbworld.findings()["shopify-menu-item-4005"]
    a = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"})
    b = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"})
    assert a.status_code == 201 and b.status_code == 200
    assert a.json()["plan"] == b.json()["plan"]
    assert _ledger_types(lbworld).count("rr_fix_plan_created") == 1


def test_one_store_change_carried_by_two_plans_is_recorded_applied_once(lbworld):
    """set_status_active is also a step of... (any two plans sharing a step key): the second is refused."""
    finding = lbworld.findings()["shopify-menu-item-4005"]
    a = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"}).json()["plan"]
    keys_a = set(change_keys(a))
    assert lbworld.approve(a).status_code == 201
    lbworld.human_apply(a)
    lbworld.sync()
    assert lbworld.applied(a).status_code == 201
    # a fresh plan for the same finding now: the finding is gone after the fix, so no second plan can carry the keys
    r = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"})
    assert r.status_code in (200, 404, 409), r.text
    if r.status_code == 200:
        assert set(change_keys(r.json()["plan"])) == keys_a and r.json()["plan"]["plan_id"] == a["plan_id"]


# ---- another tenant ----------------------------------------------------------------------------------------------

def test_another_tenants_finding_cannot_be_planned(lbworld):
    acme_finding = lbworld.findings("acme")["shopify-menu-item-4005"]
    r = lbworld.plan(acme_finding["finding_id"], client="beta")
    assert r.status_code == 404, r.text


def test_another_tenants_plan_cannot_be_read_approved_applied_or_undone(lbworld):
    plan = _ready(lbworld, client="acme")
    assert lbworld.get(plan["plan_id"], client="beta").status_code == 404
    r = lbworld.approve(plan, client="beta")
    assert r.status_code == 404 and _code(r) == "PLAN_NOT_FOUND"
    assert lbworld.approve(plan).status_code == 201
    assert lbworld.applied(plan, client="beta").status_code == 404
    assert lbworld.undo(plan, client="beta").status_code == 404
    assert lbworld.get(plan["plan_id"]).json()["applied"] is None


def test_unknown_client_reads_do_not_grow_server_state(lbworld):
    """A GET or refused POST for a client id that has no store must not leave per-client state behind."""
    before = len(lbworld.fixer._clients)
    for i in range(200):
        lbworld.get("rrfp1-" + "0" * 40, client=f"ghost-{i}")
        lbworld.approve({"plan_id": "rrfp1-" + "1" * 40, "plan_sha256": "2" * 64}, client=f"ghost2-{i}")
        lbworld.plan("rrf1-" + "0" * 40, client=f"ghost3-{i}")
        lbworld.undo({"plan_id": "rrfp1-" + "1" * 40}, client=f"ghost4-{i}")
    assert len(lbworld.fixer._clients) == before


# ---- hostile values ----------------------------------------------------------------------------------------------

_HOSTILE_TITLES = [
    "x" * (10 * 1024 * 1024),                                       # 10 MB
    "‮evil‬​\u0000퟿" * 20,                      # bidi override, zero width, NUL
    "</script><img src=x onerror=alert(1)>{{7*7}}${7*7}",
    "\U0001F600" * 5000,
    "\U0001F600\u0301" * 32,                                       # 64 chars of emoji + combining marks
]


@pytest.mark.parametrize("title", _HOSTILE_TITLES, ids=["10mb", "bidi-nul", "markup", "emoji", "emoji-64"])
def test_hostile_store_text_never_breaks_or_bloats_a_plan(tmp_path, monkeypatch, title):
    cat = planted_catalog()
    for menu in cat["menus"]:
        stack = list(menu["items"])
        while stack:
            it = stack.pop()
            if it["id"].endswith("/4005"):
                it["title"] = title
            stack.extend(it.get("items", []))
    w = LBWorld(tmp_path, monkeypatch, catalogs={"acme": cat, "beta": planted_catalog()})
    r = w.http.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    if r.status_code != 200:
        # the connector refuses an oversized store answer; the fixer then has no snapshot to plan from
        assert r.status_code == 502 and r.json()["detail"]["reason"] == "STORE_RESPONSE_INVALID", r.text
        p = w.plan("rrf1-" + "0" * 40)
        assert 400 <= p.status_code < 500, p.text
        return
    finding = w.findings()["shopify-menu-item-4005"]
    plan_r = w.plan(finding["finding_id"], {"s1": "set_status_active"})
    assert plan_r.status_code == 201, plan_r.text
    assert len(plan_r.content) < 64 * 1024
    plan = plan_r.json()["plan"]
    assert w.approve(plan).status_code == 201
    for entry in w.get(plan["plan_id"]).json()["audit"]:
        assert title[:16] not in json.dumps(entry)
    for e in w.ledger.events:
        assert title[:16] not in json.dumps(e, ensure_ascii=False)


def test_deeply_nested_menu_is_refused_or_bounded(tmp_path, monkeypatch):
    cat = planted_catalog()
    leaf = {"id": "gid://shopify/MenuItem/7000", "title": "deep", "type": "PRODUCT",
            "resourceId": "gid://shopify/Product/9999", "items": []}
    for n in range(1, 2000):
        leaf = {"id": f"gid://shopify/MenuItem/{7000 + n}", "title": "d", "type": "HTTP", "resourceId": None,
                "items": [leaf]}
    cat["menus"][0]["items"].append(leaf)
    w = LBWorld(tmp_path, monkeypatch, catalogs={"acme": cat, "beta": planted_catalog()})
    r = w.http.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code != 500, r.text
    if r.status_code == 200:
        for f in w.findings().values():
            p = w.plan(f["finding_id"])
            assert p.status_code == 201 and len(p.content) < 64 * 1024


@pytest.mark.parametrize("body", [
    {"client_id": "acme", "finding_id": "x" * (10 * 1024 * 1024)},
    {"client_id": "acme", "finding_id": "rrf1-" + "0" * 40, "choices": {f"s{i}": "a" for i in range(1, 100)}},
    {"client_id": "acme", "finding_id": "rrf1-" + "0" * 40, "choices": {"s1": ["publish_product"]}},
    {"client_id": "acme", "finding_id": "rrf1-" + "0" * 40, "extra": 1},
    {"client_id": "‮acme", "finding_id": "rrf1-" + "0" * 40},
])
def test_hostile_plan_bodies_are_refused_cleanly(lbworld, body):
    r = lbworld.post("", body)
    assert 400 <= r.status_code < 500 and r.status_code != 404, r.text


def test_deeply_nested_json_body_is_refused_cleanly(lbworld):
    nested = "[" * 100_000 + "]" * 100_000
    raw = '{"client_id":"acme","finding_id":"rrf1-' + "0" * 40 + '","choices":' + nested + "}"
    r = lbworld.http.post("/revenue-recovery/fix-plans", content=raw.encode(),
                          headers={**AUTH, "content-type": "application/json"})
    assert 400 <= r.status_code < 500, r.status_code


# ---- a plan never reaches outside its finding's objects ----------------------------------------------------------

def _allowed_objects(finding: dict, plan: dict) -> set[str]:
    snap_ids = {o["object_id"] for o in plan["snapshot"]["objects"]}
    allowed = {finding["entity_id"]}
    if finding["entity_type"] == "menu_item":
        menu = next(o for o in plan["snapshot"]["objects"] if o["object_id"] == finding["entity_id"])
        if menu["state"].get("target_id"):
            allowed.add(menu["state"]["target_id"])
    allowed |= {o["object_id"] for o in plan["snapshot"]["objects"] if o["object_type"] == "product"
                and o["object_id"] in allowed}
    for o in plan["snapshot"]["objects"]:
        if o["object_type"] == "product" and o["object_id"] in allowed:
            allowed |= {v["variant_id"] for v in o["state"].get("variants", [])}
    return allowed & (snap_ids | {v for v in allowed if v.startswith("shopify-variant-")})


_ALLOWED_FIELDS = {("product", "status"), ("product", "online_store_published"),
                   ("product_variant", "inventory_policy")}


def test_no_plan_sets_a_field_outside_its_findings_objects(lbworld):
    for finding in lbworld.findings().values():
        decision = lbworld.plan(finding["finding_id"]).json()["plan"]
        plans = [decision]
        for step in decision["steps"]:
            for opt in step.get("options", []):
                r = lbworld.plan(finding["finding_id"], {step["step_id"]: opt["option_id"]})
                if opt["automatable"]:
                    assert r.status_code == 201, r.text
                    plans.append(r.json()["plan"])
                else:
                    assert r.status_code == 422 and _code(r) == "CHOICE_NOT_AUTOMATABLE"
        for plan in plans:
            allowed = _allowed_objects(finding, plan)
            for step in plan["steps"]:
                for ch in step.get("changes", []):
                    assert ch["object_id"] in allowed, (finding["entity_id"], ch)
                    assert (ch["object_type"], ch["field"]) in _ALLOWED_FIELDS, ch
                    assert ch["current_value"] != ch["proposed_value"], ch


@pytest.mark.parametrize("choices", [
    {"s2": "set_status_active"},
    {"s1": "publish_product_and_delete_everything"},
    {"s1": "allow_backorder"},                       # an option of another case
    {"s1": "set_status_active", "s2": "set_status_unlisted"},
])
def test_choices_outside_the_plans_options_are_refused(lbworld, choices):
    finding = lbworld.findings()["shopify-menu-item-4005"]
    r = lbworld.plan(finding["finding_id"], choices)
    assert r.status_code == 422 and _code(r).startswith("CHOICE_"), r.text


# ---- no network, no Shopify write --------------------------------------------------------------------------------

def test_whole_fix_chain_makes_no_network_call(lbworld, monkeypatch):
    trip = NetworkTripwire()
    trip.install(monkeypatch)
    shopify_before = len(lbworld.fake.requests)
    plan = _ready(lbworld)
    assert lbworld.approve(plan).status_code == 201
    lbworld.human_apply(plan)
    lbworld.fixer._store.snapshot("acme")                      # the held snapshot, no call
    shopify_mid = len(lbworld.fake.requests)
    assert shopify_mid == shopify_before                       # plan + approve made no store call at all
    lbworld.sync()                                             # (the connector's read; not a Lane B path)
    after_sync = len(lbworld.fake.requests)
    assert lbworld.applied(plan).status_code == 201
    undo = lbworld.undo(plan).json()["plan"]
    lbworld.get(undo["plan_id"])
    assert len(lbworld.fake.requests) == after_sync
    assert trip.attempts == []
    for body in lbworld.fake.graphql_bodies:
        assert not re.search(r"^\s*mutation\b", body["query"]), body["query"][:80]


_NET_MODULES = {"socket", "http", "httpx", "requests", "urllib", "urllib3", "aiohttp", "ssl", "asyncio",
                "subprocess", "ftplib", "smtplib"}


def test_fixer_package_imports_no_network_or_process_module():
    for path in FIX_PKG.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for n in names:
                assert n.split(".")[0] not in _NET_MODULES, (path.name, n)


def test_fixer_package_carries_no_write_scope_and_no_graphql_mutation_text():
    for path in FIX_PKG.rglob("*.py"):
        text = path.read_text()
        assert not re.search(r"\bwrite_[a-z_]+", text), path.name
        assert not re.search(r"\bmutation(\s*\{|\s*\(|\s+[A-Za-z_]\w*\s*[({])", text), path.name
        assert "X-Shopify-Access-Token" not in text and "myshopify.com" not in text, path.name
    assert getattr(__import__("rr_fix"), "LIVE_ENABLED") is False


def test_no_source_file_requests_a_shopify_write_scope():
    for path in SRC.rglob("*.py"):
        for m in re.finditer(r"[\"'](write_[a-z_]+)[\"']", path.read_text()):
            raise AssertionError(f"{path.relative_to(SRC)} names a write scope literal {m.group(1)!r}")


def test_store_granted_a_write_scope_is_refused_so_nothing_can_be_planned(tmp_path, monkeypatch):
    w = LBWorld(tmp_path, monkeypatch)
    w.fake.scopes.append("write_products")
    r = w.http.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code != 200
    r = w.plan("rrf1-" + "0" * 40)
    assert r.status_code >= 400 and r.status_code != 500


def test_service_wiring_in_api_is_the_held_snapshot_source():
    assert isinstance(api.FIXER._store, api._HeldSnapshots)


def test_going_back_to_a_superseded_choice_gives_an_approvable_plan_and_voids_the_other(lbworld):
    """A -> B -> A again: the reviewer must be able to approve A (afresh), and B must then be dead. Today the third
    request replays A as 'superseded' with a void approval: option A can never be approved for this finding until
    the store itself changes (finding F-B2)."""
    finding = lbworld.findings()["shopify-menu-item-4005"]
    a = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"}).json()["plan"]
    assert lbworld.approve(a).status_code == 201
    b = lbworld.plan(finding["finding_id"], {"s1": "set_status_unlisted"}).json()["plan"]
    again = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"})
    assert again.status_code in (200, 201)
    assert again.json()["state"] == "ready", again.json()["state"]
    a2 = again.json()["plan"]
    assert lbworld.approve(a2).status_code in (200, 201)
    assert lbworld.approve(b).status_code == 409                 # B was superseded by the return to A


def test_a_fresh_approval_after_reselection_is_a_new_approval_record(lbworld):
    """A voided approval and the fresh approval that follows must not share an approval id: otherwise a replayed
    old (voided) approval record is indistinguishable from the new one (finding F-B3)."""
    finding = lbworld.findings()["shopify-menu-item-4005"]
    a = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"}).json()["plan"]
    old = lbworld.approve(a, approver="op-a").json()["approval"]
    lbworld.plan(finding["finding_id"], {"s1": "set_status_unlisted"})
    assert lbworld.plan(finding["finding_id"], {"s1": "set_status_active"}).json()["state"] == "ready"
    r = lbworld.approve(a, approver="op-a")
    assert r.status_code == 201, r.text
    new = r.json()["approval"]
    assert new["approval_id"] != old["approval_id"]
    ap = lbworld.applied(a)
    assert ap.status_code == 201 and ap.json()["applied"]["approval_id"] == new["approval_id"]


def test_reselection_never_reaches_past_an_applied_plan_and_works_again_after_its_undo(lbworld):
    finding = lbworld.findings()["shopify-menu-item-4005"]
    a = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"}).json()["plan"]
    b = lbworld.plan(finding["finding_id"], {"s1": "set_status_unlisted"}).json()["plan"]
    assert lbworld.approve(b).status_code == 201
    lbworld.human_apply(b)
    assert lbworld.applied(b).status_code == 201
    r = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"})
    assert r.status_code == 409 and _code(r) == "FINDING_HAS_APPLIED_PLAN"
    assert lbworld.get(b["plan_id"]).json()["state"] == "applied"
    assert lbworld.approve(a).status_code == 409
    lbworld.sync()
    undo = lbworld.undo(b).json()["plan"]
    assert lbworld.approve(undo).status_code == 201
    lbworld.human_apply(undo)
    lbworld.sync()
    assert lbworld.applied(undo).status_code == 201
    r = lbworld.plan(finding["finding_id"], {"s1": "set_status_active"})
    assert r.status_code in (200, 201) and r.json()["state"] == "ready"
    assert lbworld.approve(r.json()["plan"]).status_code == 201
