"""Lane B AEGIS Revenant fix round 2 (Dec 9 2026): ledger order is the only truth; undo re-checks the whole store.

Through the real routes, in one process, over the ledger-rust-contract fake of test_rr_fix_revenant.py. A second
FixPlanService on the same ledger and store is another process (its own cursor, lock and state); the fake's
``before_record`` hook runs it while the first one's write is in flight, so the events land in a chosen order
(the real two-process versions are in test_rr_fix_races.py). Fakes only.

- F1-F3: an event invalid at its ledger position is inert: the writer answers 409 with the fold's reason and the
  event (``ledger_event``), the plan view lists it (``inert_events``), it never makes the client 503.
- I: an undo that would create a finding the store does not have now is UNDO_WOULD_BREAK at approval and at applied.
- K1: an rr_fix entry this build cannot read blocks only the client it names.
"""

from __future__ import annotations

import copy

import pytest

import api
from conftest import TEST_SERVICE_TOKEN
from rr_fix import state as S
from rr_fix.gate import ApprovalGate
from rr_fix.service import FixPlanService
from test_rr_fix_revenant import APPROVAL, DEAD, World, _code, _fixed
from test_rr_fix_revenant import A as OPT_A
from test_rr_fix_revenant import B as OPT_B

LINK_1003 = {"id": "gid://shopify/MenuItem/4999", "title": "Mugs", "type": "PRODUCT",
             "resourceId": "gid://shopify/Product/1003", "items": []}


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.set_catalog(w.pre)
    return w


def _other(world: World) -> FixPlanService:
    """Another process: a new service on the same ledger and store, alive at the same time."""
    return FixPlanService(store=api._HeldSnapshots(), ledger=world.ledger,
                          gate=ApprovalGate.build(APPROVAL, TEST_SERVICE_TOKEN), now=lambda: world.now)


def _keys(plan: dict) -> list[str]:
    return [s["idempotency_key"] for s in plan["steps"] if s["kind"] == "change"]


def _fold(world: World) -> S.Client:
    """The client's state folded from the ledger alone (what any fresh process builds)."""
    st = S.Client()
    for raw in world.ledger.read_events(None, 10_000):
        S.apply_event(st, S.parse_entry(raw))
    return st


def _summary(st: S.Client) -> dict:
    return {pid: (S.state_of(st, e), e.approval_void, [i.reason for i in e.inert]) for pid, e in st.plans.items()}


# ---- F1-F3: ledger order decides ---------------------------------------------------------------------------------

def test_f1_applied_after_a_racing_supersede_and_apply_is_inert_and_answered_409(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    assert world.approve(a).status_code == 201
    other, seen = _other(world), {}

    def race(event_id: str) -> None:
        assert event_id.endswith(a["plan_id"] + ".applied.1")
        b = other.create_plan("acme", fid, OPT_B)[0]["plan"]
        other.approve("acme", b["plan_id"], b["plan_sha256"], "op-other", APPROVAL)
        seen["b"] = other.record_applied("acme", b["plan_id"], b["plan_sha256"], _keys(b), "op-other", world.now,
                                         APPROVAL)[0]

    world.ledger.before_record = race
    r = world.applied(a)
    assert r.status_code == 409 and _code(r) == "APPROVAL_VOID"
    ev = r.json()["detail"]["ledger_event"]
    assert ev["ledger_event_id"] == f"rrx.{a['plan_id']}.applied.1" and ev["reason"] == "APPROVAL_VOID"
    assert ev["effect"] == "none" and isinstance(ev["seq"], int)
    assert "recheck_fix" not in r.json()
    b = seen["b"]["plan"]
    world.restart()
    va, vb = world.get(a["plan_id"]).json(), world.get(b["plan_id"]).json()
    assert va["state"] == "superseded" and va["applied"] is None
    assert [i["reason"] for i in va["inert_events"]] == ["APPROVAL_VOID"]
    assert va["audit"][-1]["inert_reason"] == "APPROVAL_VOID"
    assert vb["state"] == "applied" and vb["inert_events"] == []
    assert _code(world.plan(fid, OPT_A)) == "FINDING_HAS_APPLIED_PLAN"
    assert other.get("acme", a["plan_id"])["state"] == "superseded"           # the other process agrees
    assert _summary(_fold(world)) == _summary(_fold(world)) == _summary(other._clients["acme"])


def test_f2_a_void_after_the_applied_record_is_inert_and_the_applied_guard_holds(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    world.approve(a)
    other = _other(world)

    def race(event_id: str) -> None:
        assert event_id.endswith(a["plan_id"] + ".voided.1")
        other.record_applied("acme", a["plan_id"], a["plan_sha256"], _keys(a), "op-other", world.now, APPROVAL)

    world.ledger.before_record = race
    r = world.plan(fid, OPT_B)
    assert r.status_code == 409 and _code(r) == "FINDING_HAS_APPLIED_PLAN"
    assert r.json()["detail"]["ledger_event"]["ledger_event_id"] == f"rrx.{a['plan_id']}.voided.1"
    assert world.ledger.types() == ["rr_fix_plan_created", "rr_fix_plan_approved", "rr_fix_plan_applied_by_human",
                                    "rr_fix_approval_voided"]                  # no plan B was created
    world.restart()
    va = world.get(a["plan_id"]).json()
    assert va["state"] == "applied" and va["approval_void"] is False
    assert _code(world.plan(fid, OPT_B)) == "FINDING_HAS_APPLIED_PLAN"


def test_f3_an_approval_after_a_racing_supersede_is_inert_and_a_reselect_does_not_revive_it(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    other = _other(world)
    world.ledger.before_record = lambda event_id: other.create_plan("acme", fid, OPT_B)
    r = world.approve(a)
    assert r.status_code == 409 and _code(r) == "PLAN_STATE"
    world.restart()
    assert world.get(a["plan_id"]).json()["approval"] is None
    again = world.plan(fid, OPT_A)
    assert again.status_code == 201 and again.json()["state"] == "ready"
    assert _code(world.applied(a)) == "PLAN_STATE"
    assert world.approve(a).status_code == 201                                  # approved.2: no id reuse
    assert world.applied(a).status_code == 201


def test_an_approval_that_lands_before_a_racing_supersede_ends_and_never_revives(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    other = _other(world)
    other.get("acme", a["plan_id"])                                             # caught up: A ready, no void needed
    world.ledger.before_record = lambda event_id: world.approve(a)
    b = other.create_plan("acme", fid, OPT_B)[0]["plan"]
    assert world.ledger.types() == ["rr_fix_plan_created", "rr_fix_plan_approved", "rr_fix_plan_created"]
    va = world.get(a["plan_id"]).json()
    assert va["state"] == "superseded" and va["approval_void"] is True
    assert world.plan(fid, OPT_A).json()["state"] == "ready"                     # re-selected: needs a new approval
    assert _code(world.applied(a)) == "APPROVAL_VOID"
    assert other.get("acme", b["plan_id"])["state"] == "superseded"


def test_inert_events_never_make_the_client_503_and_every_fold_agrees(world):
    fid = world.finding(DEAD)
    a = world.plan(fid, OPT_A).json()["plan"]
    world.approve(a)
    other = _other(world)
    world.ledger.before_record = lambda event_id: other.record_applied(
        "acme", a["plan_id"], a["plan_sha256"], _keys(a), "op-other", world.now, APPROVAL)
    world.plan(fid, OPT_B)
    for want in (201, 200, 200):                                                # new, then replays
        world.restart()
        assert world.get(a["plan_id"]).status_code == 200
        assert world.plan(world.finding("shopify-menu-item-4006"), {}).status_code == want


# ---- I: an undo re-runs the whole detector on the live held snapshot ---------------------------------------------

def _applied_fix(world: World) -> dict:
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    world.approve(a)
    assert world.applied(a).status_code == 201
    return a


def test_i_undo_that_would_kill_a_link_added_after_the_fix_is_refused_at_approval(world):
    a = _applied_fix(world)
    linked = _fixed(world.pre, "UNLISTED")
    linked["menus"][0]["items"].append(LINK_1003)
    world.set_catalog(linked)
    u = world.undo(a).json()["plan"]
    r = world.approve(u)
    assert r.status_code == 409 and _code(r) == "UNDO_WOULD_BREAK"
    assert r.json()["detail"]["would_break"] == [{"finding_kind": "bsf_dead_menu_link",
                                                  "entity_id": "shopify-menu-item-4999"}]
    assert "rr_fix_plan_approved" not in world.ledger.types()[3:]
    assert _code(world.applied(u)) == "PLAN_STATE"


def test_i_undo_already_done_in_the_store_is_refused_at_applied_when_it_broke_a_new_link(world):
    a = _applied_fix(world)
    world.set_catalog(_fixed(world.pre, "UNLISTED"))
    u = world.undo(a).json()["plan"]
    assert world.approve(u).status_code == 201                                   # nothing else links to 1003 yet
    undone = copy.deepcopy(world.pre)
    undone["menus"][0]["items"].append(LINK_1003)                               # the link came, then the undo
    world.set_catalog(undone)
    r = world.applied(u)
    assert r.status_code == 409 and _code(r) == "UNDO_WOULD_BREAK"
    assert [x["entity_id"] for x in r.json()["detail"]["would_break"]] == ["shopify-menu-item-4999"]


def test_i_undo_that_only_brings_back_its_own_finding_is_still_allowed(world):
    a = _applied_fix(world)
    world.set_catalog(_fixed(world.pre, "UNLISTED"))
    u = world.undo(a).json()["plan"]
    assert world.approve(u).status_code == 201
    world.set_catalog(world.pre)
    assert world.applied(u).status_code == 201
    assert world.get(a["plan_id"]).json()["state"] == "undone"


# ---- K1: an unreadable entry blocks only the client it names -----------------------------------------------------

def test_k1_an_unreadable_entry_of_another_client_does_not_block_this_one(world):
    world.ledger.put("rrx.rrfp1-" + "0" * 40 + ".created", "rr_fix_plan_created", "other-client", "0" * 64,
                     "rrx3 created k=fix future-format")
    world.restart()
    assert world.plan(world.finding(DEAD), OPT_A).status_code == 201
    other = _other(world)
    other._existing("other-client")
    with pytest.raises(Exception) as e:
        other._locked(other._clients["other-client"], "other-client", lambda: None)
    assert getattr(e.value, "code", None) == "LEDGER_STATE_INVALID"


def test_k1_an_unreadable_entry_that_names_no_client_still_fails_closed_for_everyone(world):
    world.ledger.put("rrx.rrfp1-" + "0" * 40 + ".created", "rr_fix_plan_created", "not a client id!", "0" * 64,
                     "rrx3 created k=fix future-format")
    world.restart()
    r = world.plan(world.finding(DEAD), OPT_A)
    assert r.status_code == 503 and _code(r) == "LEDGER_STATE_INVALID"
