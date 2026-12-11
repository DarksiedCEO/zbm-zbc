"""Lane B AEGIS Revenant fix round 1 (Dec 9 2026): regression tests for the replay findings on f183714.

Through the real routes, in one process, over a ledger fake with ledger-rust's event contract (201 new / 200 the
same content / 409 the same event id with other content, as ``HttpLedger`` raises them) and its read
(``read_events``, GET /ledger/entries). A "restart" here is a NEW FixPlanService on the same ledger (the real
process-restart tests are in test_rr_fix_restart.py). Fakes only: FakeShopify over httpx.MockTransport.

- A (High): an option whose precondition no longer holds is PLAN_STALE at approval and at applied.
- B (High): the applied guard, current plan, step keys and approval counts come back from the ledger after a restart.
- C: a lost ledger answer is read back; a refused new plan after a void says so; a re-sync never blocks a retry.
- E: approve replays and applied re-check the held snapshot (PLAN_STALE when the store moved elsewhere).
"""

from __future__ import annotations

import copy
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn,
                          load_catalog_fixture, order, write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from rr_fix.gate import HEADER, ApprovalGate
from rr_fix.service import FixPlanService
from store_connector.ledger import LedgerConflict, LedgerNotRecorded, LedgerUnreadable, _check, payload_sha256
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
APPROVAL = "approval-TESTONLY-not-a-secret"
BOTH = {**AUTH, HEADER: APPROVAL}
DEAD = "shopify-menu-item-4005"                         # BSF-1: the menu links to DRAFT product 1003
A, B = {"s1": "set_status_unlisted"}, {"s1": "set_status_active"}
LINK = {"id": "gid://shopify/MenuItem/4999", "title": "Big Sizes", "type": "PRODUCT",
        "resourceId": "gid://shopify/Product/1007", "items": []}


class ContractLedger:
    """ledger-rust's event contract and read, as HttpLedger presents them. ``lose[suffix] = n``: the next n writes of
    an event id ending in ``suffix`` are recorded and their answer lost; ``before_record`` runs first (a racing
    process); ``unreadable`` makes every read fail."""

    def __init__(self) -> None:
        self.entries: list[dict] = []
        self.calls: list[tuple[str, int]] = []
        self.lose: dict[str, int] = {}
        self.unreadable = False
        self.before_record = None

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        _check(event_id, event_type, subject_id, summary)
        if self.before_record is not None:
            hook, self.before_record = self.before_record, None
            hook(event_id)
        self.put(event_id, event_type, subject_id, payload_sha256(payload), summary)

    def put(self, event_id, event_type, subject_id, payload_sha, summary) -> None:
        body = {"event_id": event_id, "department": "rr_fix", "event_type": event_type, "actor": "detection_py",
                "subject_id": subject_id, "payload_sha256": payload_sha, "summary": summary}
        have = next((e for e in self.entries if e["event_id"] == event_id), None)
        if have is None:
            self.entries.append({"kind": "event", "seq": len(self.entries), **body,
                                 "recorded_at": "2026-10-24T12:00:00Z"})
            code = 201
        else:
            code = 200 if all(have[k] == v for k, v in body.items()) else 409
        self.calls.append((event_id.split(".", 2)[-1], code))
        for suffix, n in self.lose.items():
            if event_id.endswith(suffix) and n > 0 and code < 300:
                self.lose[suffix] = n - 1
                raise LedgerNotRecorded("the answer was lost")
        if code == 409:
            raise LedgerConflict("other content")

    def read_events(self, after_seq, limit: int) -> list:
        if self.unreadable:
            raise LedgerUnreadable("down")
        start = 0 if after_seq is None else after_seq + 1
        return [dict(e) for e in self.entries[start:start + limit]]

    def types(self) -> list[str]:
        return [e["event_type"] for e in self.entries]


class World:
    """One fake store, its StoreService, and a FixPlanService on a ContractLedger, wired into api.py."""

    def __init__(self, tmp_path, monkeypatch, catalog: dict | None = None) -> None:
        fx = load_catalog_fixture("planted")
        self.pre = catalog or {k: fx[k] for k in ("products", "collections", "menus")}
        self.fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES,
                                catalogs={"acme-store": copy.deepcopy(self.pre)})
        c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN))
        c["catalog_reads"] = True
        self.now = NOW
        self.store = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                                  transport=self.fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                                  now=lambda: self.now, compliance=AllowCompliance(), catalog_reads_enabled=True)
        self.ledger = ContractLedger()
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(api, "STORE", self.store)
        self.restart()
        self.http = TestClient(api.app)

    def restart(self) -> None:
        """A new fixer on the same ledger and store: nothing in memory survives."""
        self.fixer = FixPlanService(store=api._HeldSnapshots(), ledger=self.ledger,
                                    gate=ApprovalGate.build(APPROVAL, TEST_SERVICE_TOKEN), now=lambda: self.now)
        self.monkeypatch.setattr(api, "FIXER", self.fixer)

    def set_catalog(self, catalog: dict) -> None:
        self.fake.catalogs["acme-store"] = copy.deepcopy(catalog)
        r = self.http.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
        assert r.status_code == 200, r.text

    def finding(self, entity: str) -> str:
        snap = self.http.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
        r = self.http.post("/agents/broken-store-flows/detect", json={"client_id": "acme", "catalog": snap["catalog"]},
                           headers=AUTH)
        return next(f["finding_id"] for f in r.json()["findings"] if f["entity_id"] == entity)

    def plan(self, fid: str, choices: dict | None = None):
        body = {"client_id": "acme", "finding_id": fid, **({"choices": choices} if choices else {})}
        return self.http.post("/revenue-recovery/fix-plans", headers=AUTH, json=body)

    def approve(self, plan: dict, approver: str = "op-andre"):
        return self.http.post("/revenue-recovery/fix-plans/approve", headers=BOTH, json={
            "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"], "approver": approver})

    def applied(self, plan: dict, by: str = "op-damon", at=None):
        return self.http.post("/revenue-recovery/fix-plans/applied", headers=BOTH, json={
            "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
            "step_keys": [s["idempotency_key"] for s in plan["steps"] if s["kind"] == "change"],
            "applied_by": by, "applied_at": (at or self.now).isoformat()})

    def undo(self, plan: dict):
        return self.http.post("/revenue-recovery/fix-plans/undo", headers=AUTH,
                              json={"client_id": "acme", "plan_id": plan["plan_id"]})

    def get(self, plan_id: str):
        return self.http.get(f"/revenue-recovery/fix-plans/{plan_id}?client_id=acme", headers=AUTH)


def _code(r) -> str | None:
    d = r.json().get("detail")
    return d.get("code") if isinstance(d, dict) else None


def _product(cat: dict, legacy: str) -> dict:
    return next(p for p in cat["products"] if p["legacyResourceId"] == legacy)


def _fixed(pre: dict, status: str) -> dict:
    c = copy.deepcopy(pre)
    p = _product(c, "1003")
    p["status"], p["onlineStoreUrl"] = status, "https://example.com/products/old-mug"
    return c


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.set_catalog(w.pre)
    return w


@pytest.fixture
def unbuyable(tmp_path, monkeypatch):
    """Product 1007: every variant read, sold out with continue-selling off, no menu link: unpublishing is offered."""
    fx = load_catalog_fixture("planted")
    cat = {k: fx[k] for k in ("products", "collections", "menus")}
    _product(cat, "1007")["variants"]["pageInfo"]["hasNextPage"] = False
    w = World(tmp_path, monkeypatch, cat)
    w.set_catalog(cat)
    linked = copy.deepcopy(cat)
    linked["menus"][0]["items"].append(LINK)
    return w, linked


# ---- A: the approved option's precondition is re-checked on the live snapshot -----------------------------------

def test_a_unpublish_option_offered_without_links_is_stale_at_approval_once_a_link_exists(unbuyable):
    w, linked = unbuyable
    fid = w.finding("shopify-product-1007")
    r = w.plan(fid, {"s1": "unpublish_product"})
    assert r.status_code == 201, r.text
    plan = r.json()["plan"]
    w.set_catalog(linked)                                # a navigation link now targets the product
    assert w.finding("shopify-product-1007") == fid      # the same finding id: the old hash check passed this
    r = w.approve(plan)
    assert r.status_code == 409 and _code(r) == "PLAN_STALE"
    assert "rr_fix_plan_approved" not in w.ledger.types()
    assert _code(w.plan(fid, {"s1": "unpublish_product"})) == "CHOICE_UNKNOWN_OPTION"   # the live store agrees


def test_a_link_added_after_approval_makes_applied_and_the_approval_replay_stale(unbuyable):
    w, linked = unbuyable
    plan = w.plan(w.finding("shopify-product-1007"), {"s1": "unpublish_product"}).json()["plan"]
    assert w.approve(plan).status_code == 201
    w.set_catalog(linked)
    r = w.approve(plan)                                  # a replay is not a fresh "yes" for a stale plan
    assert r.status_code == 409 and _code(r) == "PLAN_STALE"
    r = w.applied(plan)
    assert r.status_code == 409 and _code(r) == "PLAN_STALE"
    assert "rr_fix_plan_applied_by_human" not in w.ledger.types()


# ---- E: applied re-checks the held snapshot against the approved plan ---------------------------------------------

def test_e_applied_after_the_store_moved_elsewhere_is_stale(world):
    plan = world.plan(world.finding(DEAD), A).json()["plan"]
    assert world.approve(plan).status_code == 201
    world.set_catalog(_fixed(world.pre, "ARCHIVED"))     # the merchant archived and published it instead
    r = world.approve(plan)
    assert r.status_code == 409 and _code(r) == "PLAN_STALE"
    r = world.applied(plan)
    assert r.status_code == 409 and _code(r) == "PLAN_STALE" and "recheck_fix" not in r.json()
    assert world.ledger.types() == ["rr_fix_plan_created", "rr_fix_plan_approved"]


def test_applied_is_accepted_when_the_held_snapshot_already_shows_the_change(world):
    plan = world.plan(world.finding(DEAD), A).json()["plan"]
    assert world.approve(plan).status_code == 201
    world.set_catalog(_fixed(world.pre, "UNLISTED"))     # the person applied it and the store was synced
    world.now = NOW + timedelta(minutes=5)
    r = world.applied(plan)
    assert r.status_code == 201, r.text
    assert r.json()["state"] == "applied" and r.json()["recheck_fix"]["fix_id"] == plan["plan_id"]


def test_a_variant_price_change_outside_the_changed_fields_is_stale_at_approval(world):
    plan = world.plan(world.finding(DEAD), A).json()["plan"]
    moved = copy.deepcopy(world.pre)
    _product(moved, "1003")["variants"]["nodes"][0]["price"] = "99.00"
    world.set_catalog(moved)
    assert _code(world.approve(plan)) == "PLAN_STALE"


# ---- B: the guards survive a restart (a new service on the same ledger) ---------------------------------------

def test_b_applied_guard_survives_a_restart(world):
    fid = world.finding(DEAD)
    world.plan(fid, A)
    b = world.plan(fid, B).json()["plan"]
    assert world.approve(b).status_code == 201 and world.applied(b).status_code == 201
    assert _code(world.plan(fid, A)) == "FINDING_HAS_APPLIED_PLAN"
    world.restart()
    r = world.plan(fid, A)
    assert r.status_code == 409 and _code(r) == "FINDING_HAS_APPLIED_PLAN"
    assert world.get(b["plan_id"]).json()["state"] == "applied"
    assert sum(t == "rr_fix_plan_applied_by_human" for t in world.ledger.types()) == 1


def test_b_a_voided_approval_and_its_count_survive_a_restart(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, A).json()["plan"]
    first = world.approve(a).json()["approval"]
    b = world.plan(fid, B)
    assert b.status_code == 201
    world.restart()
    r = world.plan(fid, B)
    assert r.status_code == 200 and r.headers["Idempotent-Replay"] == "true"     # B is still current, not re-made
    assert _code(world.applied(a)) == "APPROVAL_VOID"
    again = world.plan(fid, A)                                                   # going back to A: a fresh approval
    assert again.status_code == 201 and again.json()["state"] == "ready"
    view = world.approve(a)
    assert view.status_code == 201 and view.json()["approval"]["seq"] == 2
    assert view.json()["voided_approvals"] == [first]
    assert all(code < 300 for _, code in world.ledger.calls)                    # no event id collides (no 409)


def test_b_an_undone_fix_stays_undone_after_a_restart(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, A).json()["plan"]
    world.approve(a)
    world.applied(a)
    world.set_catalog(_fixed(world.pre, "UNLISTED"))
    u = world.undo(a).json()["plan"]
    world.now = NOW + timedelta(minutes=1)
    assert world.approve(u).status_code == 201 and world.applied(u).status_code == 201
    world.set_catalog(world.pre)
    world.restart()
    got = world.get(a["plan_id"])
    assert got.status_code == 200 and got.json()["state"] == "undone" and got.json()["plan"] == a
    r = world.plan(fid, A)                      # fix round 6: an undone plan is final, never a replayed success
    assert r.status_code == 409 and _code(r) == "PLAN_UNDONE"
    assert _code(world.approve(a, approver="op-other")) == "PLAN_UNDONE"
    assert world.undo(a).status_code == 200                                     # the undo plan, rebuilt
    assert sum(t == "rr_fix_plan_applied_by_human" for t in world.ledger.types()) == 2


def test_b_step_keys_applied_under_one_plan_survive_a_restart(world):
    two = copy.deepcopy(world.pre)
    two["menus"][0]["items"].append({"id": "gid://shopify/MenuItem/4998", "title": "Mug again", "type": "PRODUCT",
                                     "resourceId": "gid://shopify/Product/1003", "items": []})
    world.set_catalog(two)
    a = world.plan(world.finding(DEAD), A).json()["plan"]
    x = world.plan(world.finding("shopify-menu-item-4998"), A).json()["plan"]
    world.approve(a)
    world.applied(a)
    world.restart()
    assert _code(world.approve(x)) == "STEP_ALREADY_APPLIED"


# ---- C: lost answers, refused writes, re-syncs ------------------------------------------------------------------

def test_c_a_lost_answer_on_approve_is_read_back_and_never_blocks_the_plan(world):
    a = world.plan(world.finding(DEAD), A).json()["plan"]
    world.ledger.lose[f"{a['plan_id']}.approved.1"] = 1
    first = world.approve(a)
    assert first.status_code == 201 and first.json()["state"] == "approved"     # recorded: the read-back says so
    world.now = NOW + timedelta(seconds=2)
    assert _code(world.approve(a, approver="op-other")) == "APPROVAL_CONFLICT"
    again = world.approve(a)
    assert again.status_code == 200 and again.json()["approval"] == first.json()["approval"]
    assert world.applied(a).status_code == 201


def test_c_a_racing_approval_under_the_same_event_id_is_answered_from_the_ledger(world):
    a = world.plan(world.finding(DEAD), A).json()["plan"]
    other = world.ledger

    def race(event_id: str) -> None:                     # another process records approved.1 first, other approver
        from rr_fix import state as S
        rec = S.approval_record(a, "op-other", "2026-10-24T11:59:59Z", 1)
        other.put(event_id, "rr_fix_plan_approved", "acme", payload_sha256(rec),
                  "rrx2 approved n=1 by=op-other at=2026-10-24T11:59:59Z")

    world.ledger.before_record = race
    r = world.approve(a)
    assert r.status_code == 409 and _code(r) == "APPROVAL_CONFLICT"             # never a 503 loop
    view = world.get(a["plan_id"]).json()
    assert view["state"] == "approved" and view["approval"]["approver"] == "op-other"


def test_c_a_refused_new_plan_after_a_void_says_so_and_a_retry_works(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, A).json()["plan"]
    world.approve(a)
    real = world.ledger.put

    def refuse_created(event_id, *args):
        if event_id.endswith(".created"):
            raise LedgerNotRecorded("down")
        real(event_id, *args)

    world.ledger.put = refuse_created
    r = world.plan(fid, B)
    assert r.status_code == 503 and _code(r) == "PLAN_NOT_STORED_APPROVAL_VOIDED"
    assert "nothing was stored" not in r.json()["detail"]["message"]
    view = world.get(a["plan_id"]).json()
    assert view["state"] == "ready" and view["approval_void"] is True             # A is current, needs approval
    assert _code(world.applied(a)) == "APPROVAL_VOID"
    world.ledger.put = real
    assert world.plan(fid, B).status_code == 201


def test_c_a_created_event_whose_answer_was_lost_survives_a_resync_and_a_retry(world):
    fid = world.finding(DEAD)
    world.ledger.lose[".created"] = 1
    first = world.plan(fid, A)
    assert first.status_code == 201
    moved = copy.deepcopy(world.pre)
    _product(moved, "1001")["handle"] = "renamed-elsewhere"                      # a new snapshot id
    world.set_catalog(moved)
    world.restart()
    again = world.plan(fid, A)
    assert again.status_code == 200 and again.json()["plan"] == first.json()["plan"]
    assert world.ledger.types() == ["rr_fix_plan_created"]


# ---- fail closed ----------------------------------------------------------------------------------------------

def test_an_unreadable_ledger_changes_nothing(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, A).json()["plan"]
    world.ledger.unreadable = True
    for r in (world.plan(fid, B), world.approve(a), world.get(a["plan_id"])):
        assert r.status_code == 503 and _code(r) == "LEDGER_UNAVAILABLE"
    assert world.ledger.types() == ["rr_fix_plan_created"]


def test_an_rr_fix_event_this_build_cannot_read_fails_closed(world):
    fid = world.finding(DEAD)
    world.ledger.put("rrx.rrfp1-" + "0" * 40 + ".created", "rr_fix_plan_created", "acme", "0" * 64,
                     "rrx1 fix planned client=acme")
    world.restart()
    r = world.plan(fid, A)
    assert r.status_code == 503 and _code(r) == "LEDGER_STATE_INVALID"


def test_a_ledger_payload_hash_that_does_not_match_the_rebuilt_plan_fails_closed(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, A).json()["plan"]
    world.approve(a)
    world.ledger.entries[1]["payload_sha256"] = "f" * 64                         # an approval the plan never had
    world.restart()
    r = world.get(a["plan_id"])
    assert r.status_code == 503 and _code(r) == "LEDGER_STATE_INVALID"


def test_unknown_clients_still_leave_no_state_after_a_restart(world):
    world.plan(world.finding(DEAD), A)
    world.restart()
    for i in range(5):
        world.http.get(f"/revenue-recovery/fix-plans/rrfp1-{'0' * 40}?client_id=ghost-{i}", headers=AUTH)
    assert set(world.fixer._clients) == set()
