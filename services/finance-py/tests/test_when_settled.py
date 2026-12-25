"""Red team wave 2, K4: ``settled`` follows from the kind of each movement and the day it happened, never from who booked it or
when Finance heard of it. And a dispute Andre lost is not over while the money it was about is still here."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from helpers import ANDRE_TOKEN, rid
from test_audit_desk_requests import issued, pay_page
from test_audit_desk_status import completed, dispute_event, paid, status
from test_money_ways_out import settle
from test_one_register import by_event, feed, rcts, ref
from test_redteam_round2 import PRICE, bend, charge, is_not_ok, is_ok, page
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys  # noqa: F401  (a fixture)


def today(hr, plus=0):
    return (hr.clock.now() + timedelta(days=plus)).date()


def after(hr, iid):
    return date.fromisoformat(status(hr, iid)["settled_after"])


def wired(hr, on):
    line = {"txn_ref_sha256": ref(1), "entity": "zbm", "account": "1010", "direction": "credit", "amount": PRICE,
            "value_date": on.isoformat(), "reference_token": issued(hr)}
    r = hr.ok(hr.post("/fin/v1/bank/events", {"request_id": rid(), "lines": [line]}, caller="bank_feed"))["results"][0]
    return line["reference_token"], r["receipt_id"]


# ------------------------------------------------------------------------------- the kind and the day (P3)

def test_p3_a_transfer_booked_by_hand_waits_as_long_as_one_from_the_feed(st):  # noqa: F811
    iid, rct = wired(st, today(st))
    st.clock.advance(days=80)
    st.ok(settle(st, rct, "out", PRICE, bank=ref(2)), 201)
    st.clock.advance(days=10)
    st.ok(settle(st, rct, "in", PRICE, bank=ref(3), on=today(st, -3).isoformat()), 201)
    assert after(st, iid) == today(st, 70 - 3)                                  # from the day the bank says
    st.clock.advance(days=67)
    assert is_ok(st, iid)["settled"] is False
    st.clock.advance(days=1)
    assert is_ok(st, iid)["settled"] is True


@pytest.mark.parametrize("on,code", [(-1, 422), (0, 201), (5, 201), (6, 422)])
def test_the_day_of_a_movement_by_hand_is_between_the_payment_and_today(st, on, code):  # noqa: F811
    iid, rct = wired(st, today(st))
    first = today(st)
    st.clock.advance(days=5)
    assert settle(st, rct, "out", "1.00", bank=ref(2), on=(first + timedelta(days=on)).isoformat()).status_code == code


@pytest.mark.parametrize("who", ["event", "hand", "status"])
@pytest.mark.parametrize("what,n", [("refund", 40), ("failure", 70), ("dispute", 180)])
def test_who_says_it_and_when_does_not_move_the_day(st, what, n, who):  # noqa: F811
    iid, _, pi = paid(st, "us_bank_account")
    st.clock.advance(days=60)
    happened, du = today(st), None
    if what == "refund":
        txn = st.sim.refunds[st.sim.refund(pi)]["_out"]["id"]
    elif what == "failure":
        st.sim.fail_after_success(pi)
        txn = charge(st, pi)["failure_balance_transaction"]
    else:
        du = st.sim.dispute(pi)
        txn = st.sim.disputes[du]["_txns"][0]
    st.clock.advance(days=9)                                                    # heard of it nine days later
    if who == "event":
        st.ok(by_event(st, what, pi, du))
    elif who == "hand":
        st.ok(settle(st, rcts(st)[0], "out", PRICE, txn=txn), 201)
    assert after(st, iid) == happened + timedelta(days=n)


def test_p3_a_lost_dispute_waits_from_its_end_whoever_booked_its_beginning(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.clock.advance(days=400)
    du = st.sim.dispute(pi)
    st.ok(settle(st, rcts(st)[0], "out", PRICE, txn=st.sim.disputes[du]["_txns"][0]), 201)
    st.clock.advance(days=80)
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    end = today(st)
    assert after(st, iid) == end + timedelta(days=180)
    st.clock.advance(days=3)
    st.ok(dispute_event(st, "closed", du, pi))                                  # heard once more: the same day
    assert after(st, iid) == end + timedelta(days=180)
    st.clock.advance(days=175)
    assert status(st, iid)["settled"] is False
    st.clock.advance(days=3)
    assert status(st, iid)["settled"] is True
    st.sim.close_dispute(du, won=True)                                          # overturned after all: it starts again
    assert status(st, iid)["settled"] is False and after(st, iid) == today(st, 180)


def test_without_a_day_from_stripe_the_booking_counts(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    st.clock.advance(days=2)

    def no_day(d):
        c = d["latest_charge"]
        return 200, {**d, "latest_charge": {**c, "balance_transaction": {**c["balance_transaction"], "created": None}}}
    bend(st, "/v1/payment_intents/", no_day)
    completed(st, cs)
    bend(st, None, None)
    assert after(st, iid) == today(st, 540)


def test_p46_a_page_request_that_was_never_answered_ends_with_the_page_it_asked_for(st):  # noqa: F811
    iid = issued(st)
    st.sim.fail_next = [500]
    assert page(st, iid).status_code == 409
    feed(st, 1, token=iid)
    st.clock.advance(hours=1)
    st.clock.advance(days=100)
    s = is_ok(st, iid)
    assert s["settled"] is True and st.svc.db["invoices"][iid].get("page_try")


# ------------------------------------------------------------------------------- a dispute lost by hand (P10)

def hand_dispute(hr, iid, amount="100.00"):
    return hr.ok(hr.post("/fin/v1/disputes", {"request_id": rid(), "kind": "invoice_dispute", "invoice_id": iid, "amount": amount},
                         andre=ANDRE_TOKEN), 201)["dispute"]["dispute_id"]


def ends(hr, did, outcome, code=200, **more):
    return hr.ok(hr.post(f"/fin/v1/disputes/{did}/outcome", {"request_id": rid(), "outcome": outcome, **more},
                         andre=ANDRE_TOKEN), code)


@pytest.mark.parametrize("outcome", ["won", "withdrawn"])
def test_a_dispute_that_came_to_nothing_is_over(st, outcome):  # noqa: F811
    iid, _ = wired(st, today(st))
    did = hand_dispute(st, iid)
    is_not_ok(st, iid, "disputed")
    ends(st, did, outcome)
    assert is_ok(st, iid)["past_dispute"] == "won"


def test_p10_lost_is_open_until_that_much_went_back(st):  # noqa: F811
    iid, rct = wired(st, today(st))
    st.ok(settle(st, rct, "out", "100.00", bank=ref(2)), 201)                   # before the dispute: not for it
    st.ok(settle(st, rct, "in", "100.00", bank=ref(3)), 201)
    st.clock.advance(minutes=5)
    did = hand_dispute(st, iid)
    ends(st, did, "lost")
    s = is_not_ok(st, iid, "disputed")
    assert s["dispute"] == "open" and "DISPUTE_OPEN" in s["why"]
    st.clock.advance(days=900)
    assert is_not_ok(st, iid)["settled"] is False
    st.ok(settle(st, rct, "out", "99.99", bank=ref(4)), 201)
    is_not_ok(st, iid, "disputed")
    st.ok(settle(st, rct, "out", "0.01", bank=ref(5)), 201)
    s = is_not_ok(st, iid, "part")
    assert s["dispute"] == "none" and s["past_dispute"] == "lost"


def test_p10_what_left_before_the_dispute_does_not_count_for_it(st):  # noqa: F811
    iid, rct = wired(st, today(st))
    st.ok(settle(st, rct, "out", "30.00", bank=ref(2)), 201)
    st.clock.advance(minutes=5)
    ends(st, hand_dispute(st, iid, "70.00"), "lost")
    st.ok(settle(st, rct, "out", "40.00", bank=ref(3)), 201)                    # 70 in all, but only 40 since
    is_not_ok(st, iid, "disputed")
    st.ok(settle(st, rct, "out", "30.00", bank=ref(4)), 201)
    assert is_not_ok(st, iid)["dispute"] == "none"


def test_p10_one_return_does_not_pay_two_lost_disputes(st):  # noqa: F811
    iid, rct = wired(st, today(st))
    for did in (hand_dispute(st, iid), hand_dispute(st, iid)):
        ends(st, did, "lost")
    st.ok(settle(st, rct, "out", "100.00", bank=ref(2)), 201)
    is_not_ok(st, iid, "disputed")
    st.ok(settle(st, rct, "out", "100.00", bank=ref(3)), 201)
    is_not_ok(st, iid, "part")


def test_p10_andre_ends_it_with_a_reason(st):  # noqa: F811
    iid, _ = wired(st, today(st))
    did = hand_dispute(st, iid)
    ends(st, did, "settled", 409, reason="agreed with him in writing")          # not lost yet
    ends(st, did, "lost")
    for bad in ({}, {"reason": "ok"}, {"reason": " " * 30}):
        ends(st, did, "settled", 422, **bad)
    is_not_ok(st, iid, "disputed")
    ends(st, did, "settled", reason="agreed with him in writing: he keeps the report, no money back")
    assert is_ok(st, iid)["past_dispute"] == "lost"
    ends(st, did, "settled", 409, reason="agreed with him in writing")
    ends(st, did, "won", 409)
