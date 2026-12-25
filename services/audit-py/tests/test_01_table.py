"""Acceptance test 1: every pair of state and event has a written answer, the moves are exactly those of the design,
and every state reaches an end. The expected moves are written out here from DESIGN-audit-job.md section 1, not taken
from the code."""

import collections

import pytest

import states as s

NEXT = [
    "TAKEN",
    "CONTRACT",
    "CLEARANCE",
    "ACCESS",
    "INVOICE",
    "PAYMENT",
    "AUDIT",
    "DOCUMENT",
    "RELEASE",
    "DELIVERY",
    "DELIVERED",
]
MOVES = (
    set(zip(NEXT, NEXT[1:]))
    | {("RELEASE", "AUDIT")}
    | {(x, "CLOSING") for x in NEXT[:6]}
    | {(x, "REFUND_DUE") for x in NEXT[5:10]}
    | {(x, "CHARGED_BACK") for x in [*NEXT[5:10], "REFUND_DUE"]}
    | {
        ("CLOSING", "CLOSED_UNPAID"),
        ("CLOSING", "REFUND_DUE"),
        ("CLOSING", "CLOSED_BY_ANDRE"),  # condition G4: his way out when nobody ever answers
        ("REFUND_DUE", "REFUNDED"),
        ("REFUND_DUE", "CLOSED_BY_ANDRE"),
        ("DELIVERED", "DONE"),
        ("DELIVERED", "DELIVERY"),  # Andre corrects an address after the report was sent
    }
)
ENDS = {"DONE", "CLOSED_UNPAID", "REFUNDED", "CHARGED_BACK", "CLOSED_BY_ANDRE"}


def test_thirteen_states_and_five_ends():
    assert (len(s.STATES), len(set(s.STATES)), set(s.ENDS)) == (13, 13, ENDS)
    assert set(s.STATES) == {*NEXT, "CLOSING", "REFUND_DUE"}


@pytest.mark.parametrize("state", s.STATES)
def test_every_pair_has_an_answer(state):
    assert set(s.TABLE[state]) == set(s.EVENTS)
    assert all(isinstance(s.outcome(state, e), (s.Move, s.Hold, s.Stay, s.Refuse)) for e in s.EVENTS)


def test_a_pair_that_is_not_there_raises():
    for state, event in (("DONE", "yes"), ("AUDIT", "nonsense"), ("nowhere", "yes")):
        with pytest.raises(s.NoSuchPair):
            s.outcome(state, event)


def test_the_moves_are_the_designs():
    assert s.allowed_moves() == MOVES
    assert not {a for a, _ in MOVES} & ENDS


def test_every_state_reaches_an_end_and_every_state_is_reached():
    to = collections.defaultdict(set)
    for a, b in MOVES:
        to[a].add(b)
    for state in s.STATES:
        seen, todo = set(), [state]
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x)
                todo.extend(to[x])
        assert seen & ENDS, state
    assert {b for _, b in MOVES} >= (set(s.STATES) - {"TAKEN"}) | ENDS


def test_what_must_never_be():
    """No audit without money; nothing sent on a no; money taken never ends as unpaid; no refund is suggested when
    Compliance says no."""
    for state in s.STATES:
        for bad in ("not_allowed", "dispute_open", "money_held", "part_back", "killed", "silent_a_day"):
            o = s.outcome(state, bad)
            assert not isinstance(o, s.Move) or (state, o.to) == ("CLOSING", "REFUND_DUE"), (state, bad)
    for state in ("AUDIT", "DOCUMENT", "RELEASE", "DELIVERY", "REFUND_DUE"):
        assert not any(isinstance(o, s.Move) and o.to in ("CLOSING", "CLOSED_UNPAID") for o in s.TABLE[state].values())
    assert s.outcome("REFUND_DUE", "not_allowed") == s.Stay("Compliance says no: no refund is suggested", alert=True)
    assert [st for st in s.STATES if isinstance(s.outcome(st, "reject"), s.Move)] == ["RELEASE"]
