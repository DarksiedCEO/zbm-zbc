"""P48: a signed refund event, answers of Stripe that do not show the refund yet, and a status asked in between: never a yes,
until Stripe shows it (then the refund is booked) or Andre ends it. Whatever words the event uses for the refund."""

from __future__ import annotations

import pytest

from test_audit_desk_status import paid, status
from test_marks_and_claims import job
from test_redteam_round2 import bend, charge, is_not_ok, is_ok, refund_said, signed
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys  # noqa: F401  (a fixture)


def lag(d):
    """What Stripe answered before the refund."""
    if d.get("object") == "list":
        return 200, {**d, "data": []}
    if d.get("object") == "payment_intent":
        return 200, {**d, "latest_charge": {**d["latest_charge"], "amount_refunded": 0, "refunded": False}}
    return 200, d


def refund_object(st, pi, re_, **more):  # noqa: F811
    return {"id": re_, "object": "refund", "payment_intent": pi, "charge": charge(st, pi)["id"], "amount": 75000, **more}


SAID = {
    "charge.refunded": lambda st, pi, re_: refund_said(st, pi),
    "refund.created, with its transaction": lambda st, pi, re_: refund_object(
        st, pi, re_, balance_transaction=st.sim.refunds[re_]["_out"]["id"]),
    "refund.created, no transaction yet": lambda st, pi, re_: refund_object(st, pi, re_, status="pending", balance_transaction=None),
    "charge.refund.updated, only its id": lambda st, pi, re_: {"id": re_, "object": "refund", "payment_intent": pi},
}


@pytest.mark.parametrize("said", SAID)
def test_p48_a_status_between_the_event_and_stripes_own_answer_is_no_yes(st, said):  # noqa: F811
    iid, _, pi = paid(st)
    re_ = st.sim.refund(pi)
    deliver = signed(st, said.split(",")[0], SAID[said](st, pi, re_))
    bend(st, "/v1/", lag)
    assert deliver().status_code == 503
    for _ in range(3):
        s = is_not_ok(st, iid, "unclear")
        assert "EVENT_NOT_CONFIRMED" in s["why"]
        job(st)
        st.clock.advance(minutes=30)
    assert [b for b in st.svc.db["breaks"].values() if b["leg"] == "stripe_event_unread" and b["status"] == "open"]
    bend(st, None, None)
    s = is_not_ok(st, iid, "gone")
    assert "EVENT_NOT_CONFIRMED" not in s["why"]
    assert not [b for b in st.svc.db["breaks"].values() if b["leg"] == "stripe_event_unread" and b["status"] == "open"]


def test_p48_an_earlier_refund_in_the_list_is_not_the_one_the_event_names(st):  # noqa: F811
    """Two refunds; Stripe lists the first, which failed since, and not yet the second: the price seems to be here."""
    iid, _, pi = paid(st)
    first = st.sim.refund(pi)
    st.ok(signed(st, "charge.refunded", refund_said(st, pi))())
    st.sim.bounce(first)
    st.ok(signed(st, "refund.failed", refund_object(st, pi, first, status="failed"))())
    is_ok(st, iid)
    second = st.sim.refund(pi)
    deliver = signed(st, "refund.created", refund_object(st, pi, second, status="pending"))
    bend(st, "/v1/", lambda d: (200, {**d, "data": [x for x in d["data"] if x["id"] != second]}) if d.get("object") == "list" else (
        200, {**d, "latest_charge": {**d["latest_charge"], "amount_refunded": 0}} if d.get("object") == "payment_intent" else d))
    assert deliver().status_code == 503
    is_not_ok(st, iid, "unclear")
    bend(st, None, None)
    st.ok(deliver())
    is_not_ok(st, iid, "gone")


def test_p48_the_mark_outlives_a_restart_and_stripes_retry_ends_it(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.sim.refund(pi)
    deliver = signed(st, "charge.refunded", refund_said(st, pi))
    bend(st, "/v1/", lag)
    assert deliver().status_code == 503
    status(st, iid)
    st.svc.__dict__.pop("_stripe_marks")                                        # as after a start: only what the log holds
    is_not_ok(st, iid, "unclear")
    bend(st, None, None)
    st.ok(deliver())
    is_not_ok(st, iid, "gone")


@pytest.mark.parametrize("typ, more", [("refund.failed", {}), ("refund.updated", {"status": "canceled"})])
def test_p48_a_refund_that_came_to_nothing_and_is_not_listed_blocks_nobody(st, typ, more):  # noqa: F811
    iid, _, pi = paid(st)
    st.ok(signed(st, typ, {"id": "re_never_listed", "object": "refund", "payment_intent": pi, **more})())
    is_ok(st, iid)
