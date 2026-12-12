"""Lane B AEGIS Revenant round 3 (Dec 9 2026, fix round 5): an applied claim binds the approval it was made under.

R3-N1: P1 records plan A applied under approval #1 while P2 supersedes A (void #1), re-selects A and approves it
again (#2); P1's applied event lands last. Before: the fold asked only "is A approved here" and accepted it, the
payload bound #1, ``verify`` rebuilt it from #2, and every action on A was 503 LEDGER_STATE_INVALID for good. Now the
applied event names its approval (``ap``) and the fold accepts it only when that is the LIVE approval at its ledger
position; otherwise it is inert APPROVAL_VOID: the writer answers 409, the plan stays usable, and the person can
record it applied again under #2.

R3-N2: applied event ids had no number, so an inert applied event held ``rrx.<plan>.applied`` and every later claim
was refused by the ledger (409 same id, other content) and answered 503 forever. Now applied ids are numbered like
approvals (``.applied.<n>``, after every one on the ledger, inert ones included).

Through the real routes: in one process over test_rr_fix_revenant's ledger-rust-contract fake (a second
FixPlanService is the other process), and as real separate processes over the ledger stand-in (test_rr_fix_races).
The ledger read-back rule is unchanged: every answer comes from the fold after reading the writer's own event back.
Fake data only (example.com).
"""

from __future__ import annotations

import pytest
from test_lane_b_mutation_kills import Replay, fid, key, pid
from test_rr_fix_ledger_order import _fold, _other, world  # noqa: F401  (pytest fixture)
from test_rr_fix_races import A, B, finish, gate, go, led, lifetime, order, pre, start, wait_for  # noqa: F401
from test_rr_fix_revenant import APPROVAL, DEAD, World, _code
from test_rr_fix_revenant import A as OPT_A
from test_rr_fix_revenant import B as OPT_B

from rr_fix import state as S


def _applied_ids(world: World, plan_id: str) -> list[str]:
    return [e["event_id"].split(".", 2)[-1] for e in world.ledger.read_events(None, 10_000)
            if e["event_id"].startswith(f"rrx.{plan_id}.applied")]


def _race_reapprove(world: World, fid_: str, a: dict) -> None:
    """While A's applied write is in flight: another process supersedes A (voids #1), re-selects A, approves it
    again (#2)."""
    other = _other(world)

    def race(event_id: str) -> None:
        assert event_id.startswith(f"rrx.{a['plan_id']}.applied")
        other.create_plan("acme", fid_, OPT_B)
        assert other.create_plan("acme", fid_, OPT_A)[0]["state"] == "ready"
        assert other.approve("acme", a["plan_id"], a["plan_sha256"], "op-y", APPROVAL)[0]["state"] == "approved"

    world.ledger.before_record = race


# ---- R3-N1, one process plus a racing service ---------------------------------------------------------------------

def test_n1_an_applied_claim_under_a_voided_approval_landing_after_reapproval_is_inert_never_503(world):
    fid_ = world.finding(DEAD)
    a = world.plan(fid_, OPT_A).json()["plan"]
    assert world.approve(a).status_code == 201
    _race_reapprove(world, fid_, a)
    r = world.applied(a)
    assert r.status_code == 409 and _code(r) == "APPROVAL_VOID"
    ev = r.json()["detail"]["ledger_event"]
    assert ev["ledger_event_id"] == f"rrx.{a['plan_id']}.applied.1" and ev["effect"] == "none"
    st = _fold(world)
    e = st.plans[a["plan_id"]]
    assert e.applied is None and S.state_of(st, e) == "approved" and e.live_approval.n == 2
    assert {i.split(".", 2)[-1]: x.reason for i, x in st.inert.items()} == {"applied.1": "APPROVAL_VOID"}
    for _ in range(2):                                   # this process, then a fresh one: usable, never 503
        v = world.get(a["plan_id"])
        assert v.status_code == 200 and v.json()["state"] == "approved"
        assert v.json()["approval"]["approver"] == "op-y" and v.json()["applied"] is None
        assert [i["reason"] for i in v.json()["inert_events"]] == ["APPROVAL_VOID"]
        world.restart()
    b = world.plan(fid_, OPT_B)                          # the AEGIS repro's fresh phase: B may supersede A again
    assert b.status_code == 201 and b.json()["state"] == "ready"
    assert world.get(a["plan_id"]).json()["state"] == "superseded"
    assert _code(world.undo(a)) == "PLAN_STATE"


def test_n1_after_the_inert_claim_the_plan_is_recorded_applied_under_the_live_approval(world):
    fid_ = world.finding(DEAD)
    a = world.plan(fid_, OPT_A).json()["plan"]
    assert world.approve(a).status_code == 201
    _race_reapprove(world, fid_, a)
    assert _code(world.applied(a)) == "APPROVAL_VOID"
    r = world.applied(a)
    assert r.status_code == 201 and r.json()["state"] == "applied"
    view = r.json()
    assert view["applied"]["approval_id"] == view["approval"]["approval_id"]      # bound to approval #2
    assert view["approval"]["seq"] == 2 and "recheck_fix" in view
    assert _applied_ids(world, a["plan_id"]) == ["applied.1", "applied.2"]
    world.restart()
    again = world.get(a["plan_id"])
    assert again.status_code == 200 and again.json()["state"] == "applied"
    assert again.json()["applied"] == view["applied"]


# ---- R3-N2, one process plus a racing service ---------------------------------------------------------------------

def test_n2_an_inert_applied_event_never_holds_the_id_a_later_valid_claim_needs(world):
    fid_ = world.finding(DEAD)
    a = world.plan(fid_, OPT_A).json()["plan"]
    assert world.approve(a).status_code == 201
    other = _other(world)
    world.ledger.before_record = lambda event_id: other.create_plan("acme", fid_, OPT_B)   # voids #1 first
    assert _code(world.applied(a)) == "APPROVAL_VOID"
    assert world.plan(fid_, OPT_A).status_code == 201                # re-selected
    assert world.approve(a, "op-y").status_code == 201               # approval #2
    first = world.applied(a, by="op-zed")
    assert first.status_code == 201 and first.json()["state"] == "applied"
    replay = world.applied(a, by="op-zed")
    assert replay.status_code == 200 and replay.headers.get("Idempotent-Replay") == "true"
    assert _applied_ids(world, a["plan_id"]) == ["applied.1", "applied.2"]
    world.restart()
    v = world.get(a["plan_id"]).json()
    assert v["state"] == "applied" and [i["reason"] for i in v["inert_events"]] == ["APPROVAL_VOID"]


# ---- the same two cases as real separate processes (the AEGIS repros' shape) --------------------------------------

def _two(led, tmp_path, pre, p1_ops: list, p2_ops: list, plans: dict, held: str) -> tuple[dict, dict]:
    """P1 runs ``p1_ops`` with its write ending in ``held`` held; P2 runs ``p2_ops`` meanwhile; then it lands."""
    g1, r1, go1 = gate(tmp_path, "p1")
    g2, r2, go2 = gate(tmp_path, "p2")
    p1 = start(led, tmp_path, pre, g1 + p1_ops, plans)
    p2 = start(led, tmp_path, pre, g2 + p2_ops, plans)
    wait_for(r1)
    wait_for(r2)
    arrived, release = led.hold(held)
    go(go1)
    assert arrived.wait(60), "P1's held write never arrived"
    go(go2)
    two = finish(p2)
    release.set()
    return finish(p1), two


def test_n1_two_processes_applied_lands_after_void_and_reapproval(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A},
                                        {"op": "approve", "plan": "a"}])
    first, two = _two(led, tmp_path, pre, [{"op": "applied", "plan": "a"}],
                      [{"op": "plan", "as": "b", "entity": DEAD, "choices": B},
                       {"op": "plan", "as": "a", "entity": DEAD, "choices": A},
                       {"op": "approve", "plan": "a", "approver": "op-y"}],
                      one["plans"], f"{one['plans']['a']['plan_id']}.applied.1")
    plans = {**one["plans"], **two["plans"]}
    assert [r[:2] for r in two["results"]] == [[201, "ready"], [201, "ready"], [201, "approved"]]
    assert [r[:2] for r in first["results"]] == [[409, "APPROVAL_VOID"]]
    assert order(led, plans) == ["created(a)", "approved.1(a)", "voided.1(a)", "created(b)", "reselected.1(a)",
                                 "approved.2(a)", "applied.1(a)"]
    fresh = lifetime(led, tmp_path, pre, [{"op": "get", "plan": "a"}, {"op": "applied", "plan": "a"},
                                          {"op": "get", "plan": "a"}], plans)
    assert [r[:2] for r in fresh["results"]] == [[200, "approved"], [201, "applied"], [200, "applied"]]
    again = lifetime(led, tmp_path, pre, [{"op": "get", "plan": "a"},
                                          {"op": "plan", "as": "b2", "entity": DEAD, "choices": B}], plans)
    assert [r[:2] for r in again["results"]] == [[200, "applied"], [409, "FINDING_HAS_APPLIED_PLAN"]]


def test_n2_two_processes_inert_applied_then_a_new_claim_under_a_new_approval(led, tmp_path, pre):
    one = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A},
                                        {"op": "approve", "plan": "a"}])
    first, two = _two(led, tmp_path, pre, [{"op": "applied", "plan": "a"}],
                      [{"op": "plan", "as": "b", "entity": DEAD, "choices": B}],
                      one["plans"], f"{one['plans']['a']['plan_id']}.applied.1")
    assert [r[:2] for r in first["results"]] == [[409, "APPROVAL_VOID"]]
    plans = {**one["plans"], **two["plans"]}
    fresh = lifetime(led, tmp_path, pre, [{"op": "plan", "as": "a", "entity": DEAD, "choices": A},
                                          {"op": "approve", "plan": "a", "approver": "op-y"},
                                          {"op": "applied", "plan": "a", "by": "op-zed"},
                                          {"op": "get", "plan": "a"}], plans)
    assert [r[:2] for r in fresh["results"]] == [[201, "ready"], [201, "approved"], [201, "applied"],
                                                 [200, "applied"]]
    assert order(led, plans)[-3:] == ["reselected.1(a)", "approved.2(a)", "applied.2(a)"]


# ---- the fold, by replayed ledgers --------------------------------------------------------------------------------

def test_fold_an_applied_naming_an_approval_that_is_not_the_live_one_is_inert_approval_void() -> None:
    a, b, f = pid("a"), pid("b"), fid("f")
    led = Replay()
    led.created(a, f)
    led.approved(a, 1)
    led.voided(a, 1, b)
    led.created(b, f, option="set_status_active")
    led.reselected(a, 1)
    led.approved(a, 2)
    late = led.applied(a, [key("a1")], n=1, ap=1)
    st = led.fold()
    assert {k: v.reason for k, v in st.inert.items()} == {late: "APPROVAL_VOID"}
    assert st.plans[a].applied is None and S.state_of(st, st.plans[a]) == "approved" and st.steps == {}
    assert st.plans[a].next_n("applied") == 2
    led.applied(a, [key("a1")], n=2, ap=2)
    st = led.fold()
    assert S.state_of(st, st.plans[a]) == "applied" and st.plans[a].applied.approval_n == 2


def test_fold_an_applied_n_at_or_below_the_last_one_is_inert_plan_state() -> None:
    a = pid("a")
    led = Replay()
    led.created(a, fid("f"))
    led.approved(a, 1)
    led.applied(a, [key("x")], n=2, ap=9)                # inert (no approval 9), but its n is taken
    late = led.applied(a, [key("a1")], n=1, ap=1)
    st = led.fold()
    assert [x.reason for x in st.plans[a].inert] == ["APPROVAL_VOID", "PLAN_STATE"]
    assert st.inert[late].reason == "PLAN_STATE" and st.plans[a].next_n("applied") == 3


@pytest.mark.parametrize("event_id,summary", [
    ("rrx.{p}.applied", "rrx2 applied n=1 ap=1 by=op-d at={at} sk={k}"),            # the pre-round-5 unnumbered id
    ("rrx.{p}.applied.1", "rrx2 applied by=op-d at={at} sk={k}"),                    # the pre-round-5 summary
    ("rrx.{p}.applied.2", "rrx2 applied n=1 ap=1 by=op-d at={at} sk={k}"),           # id and summary disagree
])
def test_an_applied_event_without_its_number_or_approval_is_unreadable(event_id: str, summary: str) -> None:
    at = "2026-10-24T12:00:00Z"
    with pytest.raises(S.LedgerStateError):
        S.parse(event_id.format(p=pid("a")), S.EV_APPLIED, "acme", summary.format(at=at, k=key("a1")), "a" * 64, at)
