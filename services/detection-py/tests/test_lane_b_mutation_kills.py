"""Lane B mutation survivors (GitHub run 48277609241, lane head c5c08c0): tests that kill them (Dec 9 2026).

Survivor list: docs/rr/mutation-lane-b.md (commit 548613b), MUT-B-01..29. Tests only; no production code changes.

- The fold (``rr_fix.state``) is driven by REPLAYED fake ledgers: lists of ``GET /ledger/entries``-shaped entries
  folded with ``parse_entry`` + ``apply_event`` in seq order, exactly as every process and restart folds them. Plan
  ids, finding ids and keys are synthetic: the fold judges ledger facts only, never plan content.
- The service (``rr_fix.service``) is driven through the real routes over test_rr_fix_revenant's ledger-rust-contract
  fake (``World``). Fakes only: no network, example.com data.

Equivalent mutants (argued, no test can kill them) are listed at the end of this module.
"""

from __future__ import annotations

import dataclasses
import hashlib

import pytest
from test_rr_fix_revenant import APPROVAL, DEAD, World, _code, _fixed
from test_rr_fix_revenant import A as OPT_A
from test_rr_fix_revenant import B as OPT_B

from rr_fix import service as SVC
from rr_fix import state as S

AT = "2026-10-24T12:00:00Z"
LINK_1003 = {"id": "gid://shopify/MenuItem/4999", "title": "Mugs", "type": "PRODUCT",
             "resourceId": "gid://shopify/Product/1003", "items": []}


def _hex(tag: str, n: int) -> str:
    return hashlib.sha256(tag.encode()).hexdigest()[:n]


def pid(tag: str) -> str:
    return "rrfp1-" + _hex("plan:" + tag, 40)


def fid(tag: str) -> str:
    return "rrf1-" + _hex("finding:" + tag, 40)


def key(tag: str) -> str:
    return _hex("key:" + tag, 32)


class Replay:
    """A fake rr_fix ledger for one client: entries appended in seq order, folded like any fresh process does."""

    def __init__(self, client: str = "acme") -> None:
        self.client = client
        self.entries: list[dict] = []

    def _put(self, event_id: str, event_type: str, summary: str) -> str:
        self.entries.append({"kind": "event", "seq": len(self.entries), "department": "rr_fix",
                             "event_id": event_id, "event_type": event_type, "actor": "detection_py",
                             "subject_id": self.client, "summary": summary,
                             "payload_sha256": hashlib.sha256(event_id.encode()).hexdigest(), "recorded_at": AT})
        return event_id

    def created(self, plan: str, finding: str, *, option: str = "set_status_unlisted", parent: str | None = None,
                ikey: str | None = None) -> str:
        kind = "fix" if parent is None else "undo"
        o = option if parent is None else "-"
        summary = f"rrx2 created k={kind} f={finding} o={o} par={parent or '-'} ik={ikey or key('ik' + plan)}"
        return self._put(f"rrx.{plan}.created", S.EV_CREATED if parent is None else S.EV_UNDO, summary)

    def approved(self, plan: str, n: int = 1) -> str:
        return self._put(f"rrx.{plan}.approved.{n}", S.EV_APPROVED, f"rrx2 approved n={n} by=op-andre at={AT}")

    def voided(self, plan: str, n: int, by: str) -> str:
        return self._put(f"rrx.{plan}.voided.{n}", S.EV_VOIDED, f"rrx2 voided n={n} by={by}")

    def reselected(self, plan: str, n: int) -> str:
        return self._put(f"rrx.{plan}.reselected.{n}", S.EV_RESELECTED, f"rrx2 reselected n={n}")

    def applied(self, plan: str, keys: list[str], by: str = "op-damon", *, n: int = 1, ap: int = 1) -> str:
        return self._put(f"rrx.{plan}.applied.{n}", S.EV_APPLIED,
                         f"rrx2 applied n={n} ap={ap} by={by} at={AT} sk={','.join(keys)}")

    def fold(self) -> S.Client:
        st = S.Client()
        for raw in self.entries:
            S.apply_event(st, S.parse_entry(raw))
        _invariants(st)
        return st


def _invariants(st: S.Client) -> None:
    """What the fold must never produce, whatever the order (also the basis of the MUT-B-28/29 equivalence): a held
    step key belongs to an applied, not-undone plan, and a finding's current plan is a known fix plan."""
    for k, (_, owner) in st.steps.items():
        e = st.plans[owner]
        assert e.applied is not None and not e.undone and k in e.applied.step_keys
    for finding, plan in st.current_fix.items():
        assert st.plans[plan].kind == "fix" and st.plans[plan].finding_id == finding


def _inert(st: S.Client) -> dict[str, str]:
    return {eid: i.reason for eid, i in st.inert.items()}


# ---- parse: the 280-char summary bound and the format refusal (MUT-B-01, 02, 03, 04) ----------------------------

def _applied_summary(by_len: int) -> str:
    keys = ",".join(key(str(i)) for i in range(6))
    return f"rrx2 applied n=1 ap=1 by={'o' * by_len} at={AT} sk={keys}"


def test_a_summary_of_exactly_280_chars_is_read() -> None:
    summary = _applied_summary(30)
    assert len(summary) == S.SUMMARY_MAX == 280
    ev = S.parse(f"rrx.{pid('a')}.applied.1", S.EV_APPLIED, "acme", summary, "a" * 64, AT)
    assert ev.step == "applied" and ev.fields[2] == "o" * 30 and len(ev.fields[4].split(",")) == 6


def test_a_summary_of_281_chars_is_refused_even_when_its_format_matches() -> None:
    summary = _applied_summary(31)
    assert len(summary) == 281 and S._SUMMARIES["applied"].fullmatch(summary)       # only the length is wrong
    with pytest.raises(S.LedgerStateError, match="not in a format this build reads"):
        S.parse(f"rrx.{pid('a')}.applied.1", S.EV_APPLIED, "acme", summary, "a" * 64, AT)


@pytest.mark.parametrize("sha", ["A" * 64, "a" * 63, "a" * 65, "", "g" * 64])
def test_a_bad_payload_sha_is_refused_as_a_format_error(sha: str) -> None:
    with pytest.raises(S.LedgerStateError, match="not in a format this build reads"):
        S.parse(f"rrx.{pid('a')}.approved.1", S.EV_APPROVED, "acme", f"rrx2 approved n=1 by=op-a at={AT}", sha, AT)


@pytest.mark.parametrize("event_id", ["", "rrx.nope.created", f"rrx.{pid('a')}.approved.0", f"rrx.{pid('a')}.gone"])
def test_a_bad_event_id_is_a_ledger_state_error_never_another_exception(event_id: str) -> None:
    with pytest.raises(S.LedgerStateError):
        S.parse(event_id, S.EV_APPROVED, "acme", f"rrx2 approved n=1 by=op-a at={AT}", "a" * 64, AT)


def test_a_parsed_event_is_immutable() -> None:
    led = Replay()
    led.approved(pid("a"))
    ev = S.parse_entry(led.entries[0])
    with pytest.raises(dataclasses.FrozenInstanceError):
        ev.summary = "rrx2 approved n=1 by=someone-else at=" + AT             # type: ignore[misc]


# ---- the fold's rejection paths, by replayed ledgers (MUT-B-05..16) ---------------------------------------------

def test_a_fix_plan_created_on_a_locked_finding_is_inert_and_never_current() -> None:
    a, b, f = pid("a"), pid("b"), fid("f")
    led = Replay()
    led.created(a, f)
    led.approved(a)
    led.applied(a, [key("a1")])
    late = led.created(b, f, option="set_status_active")
    st = led.fold()
    assert _inert(st) == {late: "FINDING_HAS_APPLIED_PLAN"}
    assert st.current_fix[f] == a and S.state_of(st, st.plans[a]) == "applied"
    assert b in st.plans and S.state_of(st, st.plans[b]) == "superseded"
    assert [i.reason for i in st.plans[b].inert] == ["FINDING_HAS_APPLIED_PLAN"]
    assert st.audit[-1]["inert_reason"] == "FINDING_HAS_APPLIED_PLAN"


def test_a_reselect_of_a_superseded_plan_while_its_finding_is_locked_is_inert() -> None:
    a, b, f = pid("a"), pid("b"), fid("f")
    led = Replay()
    led.created(b, f, option="set_status_active")
    led.created(a, f)                                       # b superseded
    led.approved(a)
    led.applied(a, [key("a1")])
    late = led.reselected(b, 1)
    st = led.fold()
    assert _inert(st) == {late: "FINDING_HAS_APPLIED_PLAN"}
    assert st.current_fix[f] == a
    assert S.state_of(st, st.plans[b]) == "superseded" and st.plans[b].reselections == {}
    assert st.plans[b].next_n("reselected") == 2            # the inert event's id is never reused


def test_after_an_undo_the_finding_unlocks_and_a_reselect_takes_effect() -> None:
    a, b, u, f = pid("a"), pid("b"), pid("u"), fid("f")
    led = Replay()
    led.created(b, f, option="set_status_active")
    led.created(a, f)
    led.approved(a)
    led.applied(a, [key("a1")])
    led.created(u, f, parent=a)
    led.approved(u)
    led.applied(u, [key("u1")])
    led.reselected(b, 1)
    st = led.fold()
    assert _inert(st) == {} and st.current_fix[f] == b and S.state_of(st, st.plans[a]) == "undone"


def test_an_undo_plan_for_an_unknown_parent_is_inert_plan_not_found() -> None:
    led = Replay()
    late = led.created(pid("u"), fid("f"), parent=pid("never-created"))
    st = led.fold()
    assert _inert(st) == {late: "PLAN_NOT_FOUND"} and st.plans == {}
    assert st.audit[-1]["inert_reason"] == "PLAN_NOT_FOUND"


def test_an_approval_with_an_n_at_or_below_the_last_one_is_inert_plan_state() -> None:
    a = pid("a")
    led = Replay()
    led.created(a, fid("f"))
    led.approved(a, 2)
    late = led.approved(a, 1)                               # out of order on the ledger
    st = led.fold()
    assert _inert(st) == {late: "PLAN_STATE"}
    assert [x.n for x in st.plans[a].approvals] == [2] and st.plans[a].next_n("approved") == 3


def test_a_void_of_an_unknown_plan_is_inert_plan_not_found() -> None:
    led = Replay()
    late = led.voided(pid("ghost"), 1, pid("b"))
    st = led.fold()
    assert _inert(st) == {late: "PLAN_NOT_FOUND"}
    assert st.audit[-1]["inert_reason"] == "PLAN_NOT_FOUND"


def test_an_applied_event_for_an_unknown_plan_is_inert_plan_not_found() -> None:
    led = Replay()
    late = led.applied(pid("ghost"), [key("g1")])
    st = led.fold()
    assert _inert(st) == {late: "PLAN_NOT_FOUND"} and st.steps == {}


def test_an_applied_event_whose_step_key_another_applied_plan_holds_is_inert() -> None:
    a, c = pid("a"), pid("c")
    shared = key("shared")
    led = Replay()
    led.created(a, fid("f1"))
    led.created(c, fid("f2"))
    led.approved(a)
    led.approved(c)
    led.applied(a, [shared])
    late = led.applied(c, [key("c-own"), shared])
    st = led.fold()
    assert _inert(st) == {late: "STEP_ALREADY_APPLIED"}
    assert st.plans[c].applied is None and S.state_of(st, st.plans[c]) == "approved"
    assert st.steps[shared][1] == a and key("c-own") not in st.steps


def test_a_second_undo_applied_after_the_parent_was_undone_is_inert_plan_state() -> None:
    a, u1, u2, f = pid("a"), pid("u1"), pid("u2"), fid("f")
    led = Replay()
    led.created(a, f)
    led.approved(a)
    led.applied(a, [key("a1")])
    led.created(u1, f, parent=a)
    led.created(u2, f, parent=a, ikey=key("other-undo-key"))
    led.approved(u1)
    led.approved(u2)
    led.applied(u1, [key("u1")])
    late = led.applied(u2, [key("u2")])
    st = led.fold()
    assert _inert(st) == {late: "PLAN_STATE"}
    assert st.plans[a].undone and st.plans[u2].applied is None and key("u2") not in st.steps


def test_the_same_event_folded_twice_is_a_no_op_and_other_content_under_its_id_is_refused() -> None:
    a = pid("a")
    led = Replay()
    led.created(a, fid("f"))
    led.approved(a)
    st = led.fold()
    audit = len(st.audit)
    again = S.parse_entry(dict(led.entries[1], seq=7))
    assert S.apply_event(st, again) is False and len(st.audit) == audit       # identical content: a re-read
    other = S.parse_entry(dict(led.entries[1], seq=8, summary=f"rrx2 approved n=1 by=op-other at={AT}"))
    with pytest.raises(S.LedgerStateError, match="other content"):
        S.apply_event(st, other)
    other_sha = S.parse_entry(dict(led.entries[1], seq=9, payload_sha256="b" * 64))
    with pytest.raises(S.LedgerStateError, match="other content"):
        S.apply_event(st, other_sha)


# ---- the service, through the real routes (MUT-B-17, 18, 22, 23, 26, 27) ----------------------------------------

@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    w = World(tmp_path, monkeypatch)
    w.set_catalog(w.pre)
    return w


def _pad(st: S.Client, n: int) -> None:
    """Put ``n`` placeholder plans in the client's state (the cap counts plans, not their content)."""
    for i in range(len(st.plans), n):
        p = f"pad-{i}"
        st.plans[p] = S.Entry(p, "fix", fid(p), None, None, key(p), "0" * 64)


def test_the_default_per_client_cap_is_ten_thousand_plans(world: World) -> None:
    f = world.finding(DEAD)
    _pad(world.fixer._client("acme"), SVC.MAX_PLANS_PER_CLIENT - 1)
    assert world.plan(f, OPT_A).status_code == 201                              # the 10,000th plan fits
    r = world.plan(f, OPT_B)
    assert r.status_code == 503 and _code(r) == "FIX_STORE_FULL"
    assert SVC.MAX_PLANS_PER_CLIENT == 10_000


def test_the_default_process_cap_is_fifty_thousand_plans(world: World) -> None:
    f = world.finding(DEAD)
    world.fixer._total = SVC.MAX_PLANS - 1
    assert world.plan(f, OPT_A).status_code == 201                              # the 50,000th plan fits
    r = world.plan(f, OPT_B)
    assert r.status_code == 503 and _code(r) == "FIX_STORE_FULL"
    assert SVC.MAX_PLANS == 50_000


def test_the_service_repr_names_its_gate_and_never_the_approval_token(world: World) -> None:
    text = repr(world.fixer)
    assert text == "FixPlanService(gate=ApprovalGate(configured=True))"
    assert APPROVAL not in text


def test_an_undo_that_would_break_a_new_link_is_refused_at_applied_before_it_is_in_place(world: World) -> None:
    a = world.plan(world.finding(DEAD), OPT_A).json()["plan"]
    world.approve(a)
    assert world.applied(a).status_code == 201
    world.set_catalog(_fixed(world.pre, "UNLISTED"))                            # the fix, synced
    u = world.undo(a).json()["plan"]
    assert world.approve(u).status_code == 201                                  # nothing links to 1003 yet
    linked = _fixed(world.pre, "UNLISTED")
    linked["menus"][0]["items"].append(LINK_1003)                               # a link came; the undo is not done
    world.set_catalog(linked)
    r = world.applied(u)
    assert r.status_code == 409 and _code(r) == "UNDO_WOULD_BREAK"
    assert [x["entity_id"] for x in r.json()["detail"]["would_break"]] == ["shopify-menu-item-4999"]
    assert world.ledger.types().count("rr_fix_plan_applied_by_human") == 1


def test_approving_a_superseded_plan_is_refused_before_anything_is_written(world: World) -> None:
    f = world.finding(DEAD)
    a = world.plan(f, OPT_A).json()["plan"]
    assert world.plan(f, OPT_B).status_code == 201                              # a is superseded
    before = list(world.ledger.entries)
    r = world.approve(a)
    assert r.status_code == 409 and _code(r) == "PLAN_STATE"
    assert "ledger_event" not in r.json()["detail"]                             # refused up front, not folded inert
    assert world.ledger.entries == before
    assert world.get(a["plan_id"]).json()["inert_events"] == []


def test_a_finding_locked_on_the_ledger_refuses_a_new_plan_after_a_restart(world: World) -> None:
    """A created event for the locked finding lands from another writer: the fold keeps the applied plan current."""
    f = world.finding(DEAD)
    a = world.plan(f, OPT_A).json()["plan"]
    world.approve(a)
    assert world.applied(a).status_code == 201
    stray = pid("stray")
    world.ledger.put(f"rrx.{stray}.created", S.EV_CREATED, "acme", "c" * 64,
                     f"rrx2 created k=fix f={f} o=set_status_active par=- ik={key('stray')}")
    world.restart()
    assert world.get(a["plan_id"]).json()["state"] == "applied"
    r = world.plan(f, OPT_B)
    assert r.status_code == 409 and _code(r) == "FINDING_HAS_APPLIED_PLAN"
    st = world.fixer._clients["acme"]
    assert st.current_fix[f] == a["plan_id"]
    assert {i.reason for i in st.inert.values()} == {"FINDING_HAS_APPLIED_PLAN"}


# ---- equivalent mutants (no test can tell them apart) ------------------------------------------------------------
#
# MUT-B-19 / 20 service.py:75 READ_PAGE 1000 -> 999 / 1001: _catch_up reads until a page is shorter than READ_PAGE.
#   Both values are inside HttpLedger's and ledger-rust's 1..10000; a ledger returns min(limit, remaining) entries in
#   seq order, so every page size reads the same entries in the same order. Only the number of reads changes.
# MUT-B-21 service.py:97 replace(microsecond=0 -> 1): the strftime format has no fractional seconds; same text.
# MUT-B-24 service.py:201 attempts (1, 2) -> (1, 3): a _Moved on the second pass is not attempt 2, so the loop ends and
#   line 211 raises the same FixError("LEDGER_STATE_INVALID"); the API answer is identical.
# MUT-B-25 service.py:210 raise removed: the same, line 211 raises the same code after the loop.
# MUT-B-28 service.py:491 prior[1] -> prior[0] and MUT-B-29 service.py:494 STEP_KEY_CONFLICT removed: the branch
#   "prior[1] == plan_id" is unreachable. Line 482 answers first for an applied plan (replay or STEP_KEY_CONFLICT at
#   486), and the fold only holds a step key for an applied, not-undone plan (``_invariants``, asserted on every
#   replayed ledger above): an undo pops the parent's keys, an inert applied event holds none. So with
#   ``e.applied is None`` every held prior belongs to another plan: prior[0] (a body sha) and prior[1] (another plan
#   id) both differ from plan_id, and both versions raise STEP_ALREADY_APPLIED; line 494 is never reached.
