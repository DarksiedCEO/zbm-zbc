"""F2 and F5 of round 2: ``settle`` is Andre's one act and never an unseen reason for a yes; and for each cause of an
unclear or stuck state, the way out ends clean, with the real routes."""

from __future__ import annotations

from decimal import Decimal

import pytest

from helpers import ANDRE_TOKEN, rid
from test_audit_desk_requests import issued, pay_page
from test_audit_desk_status import dispute_event, refunded_event, status
from test_redteam_round2 import (CENTS, PRICE, andre_page, bank_return, bend, books_equal_stripe, is_not_ok, is_ok, owed,
                                 page, paid, pay, st)  # noqa: F401  (st: a fixture)
from test_stripe_incoming import keys, send  # noqa: F401  (keys: a fixture)

BANK = "b" * 64


def settle(hr, rct, direction, amount, txn=None, bank=None, who=None, request_id=None, on=None):
    return hr.post(f"/fin/v1/receipts/{rct}/movements", {
        "request_id": request_id or rid(), "direction": direction, "amount": amount, "stripe_txn": txn,
        "bank_ref_sha256": bank, "evidence_sha256": "e" * 64, **({"value_date": on} if on else {})}, **(who or {"andre": ANDRE_TOKEN}))


def correct(hr, entry_id):
    return hr.ok(hr.post("/fin/v1/journal/zbm/corrections", {
        "request_id": rid(), "effective_date": hr.svc._today_la().isoformat(), "reverses_entry_id": entry_id},
        andre=ANDRE_TOKEN), 201)["entry"]


def receipt(hr, i=0):
    return list(hr.svc.db["receipts"].values())[i]


def wired(hr, amount=PRICE):
    iid = issued(hr)
    hr.receive("zbm", "1010", amount, iid)
    return iid, receipt(hr)["receipt_id"]


def open_breaks(hr, leg):
    return [b for b in hr.svc.db["breaks"].values() if b["leg"] == leg and b["status"] == "open"]


# --------------------------------------------------------------------------------------------- Andre's own correction

def test_a_payment_entry_andre_reverses_is_no_longer_here(st):
    iid, _ = wired(st)
    is_ok(st, iid)
    back = correct(st, receipt(st)["entry_id"])
    s = is_not_ok(st, iid, "none")                                               # it never came
    assert s["status"] == "issued" and s["money_seen"] is False and s["here"] == "0.00"
    correct(st, back["entry_id"])                                                # the reversal was the mistake
    is_ok(st, iid)


def test_a_reversed_stripe_entry_never_agrees_with_stripe(st):
    iid, _, pi = paid(st)
    st.sim.refund(pi)
    refunded_event(st, pi)
    out = next(e for e in st.svc.entries if e["memo_code"] == "F7r")
    back = correct(st, out["entry_id"])
    assert is_not_ok(st, iid, "unclear")["unclear"] == ["STRIPE_DISAGREES"]
    correct(st, back["entry_id"])
    is_not_ok(st, iid, "gone")
    assert not open_breaks(st, "invoice_unclear")
    pay(st, andre_page(st, iid))
    is_ok(st, iid)


def test_books_that_disagree_are_clean_again_once_the_wrong_correction_is_reversed(st):
    iid, rct = wired(st)
    out = st.ok(settle(st, rct, "out", "100.00", bank=BANK), 201)["entry_id"]
    correct(st, out)
    is_ok(st, iid)
    twice = correct(st, out)                                                     # the same entry reversed twice
    s = is_not_ok(st, iid, "unclear")
    assert s["unclear"] == ["BOOKS_DISAGREE"] and page(st, iid, "onboarding").status_code == 409
    assert [b["cause"] for b in open_breaks(st, "invoice_unclear")] == ["BOOKS_DISAGREE"]
    correct(st, twice["entry_id"])
    is_ok(st, iid)
    assert not open_breaks(st, "invoice_unclear")


def test_a_status_from_before_that_disagrees_is_put_right_by_the_next_read(st):
    iid, _ = wired(st)
    st.svc.db["invoices"][iid] = {**st.svc.db["invoices"][iid], "status": "issued", "paid_at": None}
    is_ok(st, iid)


# --------------------------------------------------------------------------------------------- settle: what it refuses

def test_settle_is_andres_alone(st):
    iid, rct = wired(st)
    for who in ("audit_desk", "onboarding", "bank_feed", "rail_gateway", "scheduler"):
        assert settle(st, rct, "out", "1.00", bank=BANK, who={"caller": who}).status_code in (401, 403), who
    is_ok(st, iid)


def test_settle_never_books_an_identity_twice(st):
    iid, rct = wired(st)
    own = receipt(st)["bank_txn_ref_sha256"]
    assert settle(st, rct, "out", "10.00", bank=own).status_code == 409
    asked = rid()
    first = st.ok(settle(st, rct, "out", "10.00", bank=BANK, request_id=asked), 201)
    assert st.ok(settle(st, rct, "out", "10.00", bank=BANK, request_id=asked), 201) == first
    n = len(st.svc.entries)
    again = st.ok(settle(st, rct, "out", "10.00", bank=BANK))                   # said once more: that is the answer
    assert again["already_booked"] is True and again["entry_id"] == first["entry_id"] and first["already_booked"] is False
    assert settle(st, rct, "in", "10.00", bank=BANK).status_code == 409
    assert settle(st, rct, "out", "10.01", bank=BANK).status_code == 409 and len(st.svc.entries) == n
    assert is_not_ok(st, iid, "part")["here"] == "740.00"


def test_settle_books_no_more_than_the_bank_payment_was(st):
    iid, rct = wired(st)
    assert settle(st, rct, "out", "750.01", bank=BANK).status_code == 422
    assert settle(st, rct, "in", "0.01", bank=BANK).status_code == 422
    assert settle(st, rct, "out", "1.00").status_code == 422                    # no identity
    assert settle(st, rct, "out", "1.00", txn="txn_1sim").status_code == 422    # not a Stripe payment
    assert settle(st, rct, "out", "1.00", txn="txn_1sim", bank=BANK).status_code == 422
    is_ok(st, iid)


def test_money_in_by_hand_is_shown_and_opens_a_break(st):
    iid, rct = wired(st)
    st.ok(settle(st, rct, "out", "100.00", bank=BANK), 201)
    assert is_not_ok(st, iid, "part")["by_hand"] is False and not open_breaks(st, "hand_money_in")
    st.ok(settle(st, rct, "in", "100.00", bank="c" * 64), 201)
    assert is_ok(st, iid)["by_hand"] is True
    assert [b["difference"] for b in open_breaks(st, "hand_money_in")] == ["100.00"]


def test_settle_of_a_stripe_payment_asks_stripe_at_that_moment(st):
    iid, _, pi = paid(st)
    rct, n = receipt(st)["receipt_id"], len(st.svc.entries)
    txn = st.sim.refunds[st.sim.refund(pi, 10000)]["_out"]["id"]                 # its event never came
    assert settle(st, rct, "out", "100.00", txn="txn_9999sim").status_code == 409     # Stripe shows no such one
    assert settle(st, rct, "out", "100.01", txn=txn).status_code == 409               # another amount
    assert settle(st, rct, "in", "100.00", txn=txn).status_code == 409                # another direction
    assert settle(st, rct, "in", "100.00", bank=BANK).status_code == 422              # no way round Stripe
    assert settle(st, rct, "out", "100.00", bank=BANK).status_code == 422
    st.sim.fail_next = [500] * 9
    assert settle(st, rct, "out", "100.00", txn=txn).status_code == 503               # no answer: nothing booked
    st.sim.fail_next = []
    assert len(st.svc.entries) == n
    st.ok(settle(st, rct, "out", "100.00", txn=txn), 201)
    refunded_event(st, pi)                                                            # the event after all: not twice
    s = is_not_ok(st, iid, "part")
    assert s["here"] == "650.00" and settle(st, rct, "out", "100.00", txn=txn).status_code == 200
    assert s["refunded"] == "100.00" and s["failed_after_success"] == "0.00"          # P42: called what it is
    books_equal_stripe(st)


# --------------------------------------------------------------------------------------------- F5: ends clean

def test_out_of_extra_bank_money_is_paid_back_and_settled(st):
    iid, rct = wired(st, "700.00")
    assert is_not_ok(st, iid, "extra")["unapplied"] == "700.00"
    st.ok(settle(st, rct, "out", "700.00", bank=BANK), 201)
    is_not_ok(st, iid, "gone")
    assert st.svc.bal("2070", entity="zbm") == 0
    st.receive("zbm", "1010", PRICE, iid)
    is_ok(st, iid)


def test_out_of_paid_twice_one_of_them_is_refunded(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.receive("zbm", "1010", PRICE, iid)
    pi = st.sim.pay(cs["session_id"], method="card", force=True)
    st.sim.sessions[cs["session_id"]]["status"] = "complete"
    from test_audit_desk_status import completed
    completed(st, cs)
    is_not_ok(st, iid, "extra")
    st.sim.refund(pi)
    refunded_event(st, pi)
    is_ok(st, iid)


def test_out_of_part_the_rest_is_given_back_and_he_pays_again(st):
    iid, _, pi = paid(st)
    st.sim.refund(pi, 10000)
    refunded_event(st, pi)
    is_not_ok(st, iid, "part")
    assert page(st, iid, andre=ANDRE_TOKEN).status_code == 409
    st.sim.refund(pi)
    refunded_event(st, pi)
    is_not_ok(st, iid, "gone")
    pay(st, andre_page(st, iid))
    is_ok(st, iid)
    books_equal_stripe(st)


def lost(hr, pi, amount=None):
    du = hr.sim.dispute(pi, amount=amount)
    hr.ok(dispute_event(hr, "created", du, pi))
    hr.sim.close_dispute(du, won=False)
    hr.ok(dispute_event(hr, "closed", du, pi))
    return du


def test_out_of_a_dispute_too_large_to_book_andre_settles_and_the_client_pays_the_rest_back(st):
    iid, _, pi = paid(st)
    du = lost(st, pi, CENTS + 5000)
    is_not_ok(st, iid, "disputed", "unclear")
    rct, txn = receipt(st)["receipt_id"], st.sim.disputes[du]["_txns"][0]
    st.ok(settle(st, rct, "out", "800.00", txn=txn), 201)
    s = is_not_ok(st, iid, "unclear")
    assert s["unclear"] == ["MORE_WENT_BACK_THAN_CAME"] and s["here"] == "-50.00" and s["dispute"] == "none", s
    assert settle(st, rct, "in", "50.01", bank=BANK).status_code == 422               # never above nothing
    st.ok(settle(st, rct, "in", "50.00", bank=BANK), 201)
    is_not_ok(st, iid, "gone")
    pay(st, andre_page(st, iid))
    assert is_ok(st, iid)["past_dispute"] == "lost"
    assert owed(st) == 0


def test_out_of_a_refund_and_a_chargeback_on_top(st):
    iid, _, pi = paid(st)
    st.sim.refund(pi, 30000)
    refunded_event(st, pi)
    lost(st, pi)
    s = is_not_ok(st, iid, "unclear")
    assert s["unclear"] == ["MORE_WENT_BACK_THAN_CAME"] and s["here"] == "-300.00"
    st.ok(settle(st, receipt(st)["receipt_id"], "in", "300.00", bank=BANK), 201)
    is_not_ok(st, iid, "gone")
    pay(st, andre_page(st, iid))
    is_ok(st, iid)


def test_out_of_an_old_refund_that_cannot_be_matched(st):
    iid, _, pi = paid(st)
    first, second = st.sim.refund(pi, 6000), st.sim.refund(pi, 4000)
    keep = {first: st.sim.refunds.pop(first)}                                          # only the second one was seen
    ch = st.sim.charges[st.sim.pis[pi]["latest_charge"]]
    ch["amount_refunded"] = 4000
    refunded_event(st, pi)
    ch["amount_refunded"] = 10000
    st.sim.refunds = {**keep, second: st.sim.refunds[second]}
    rc = receipt(st)                                                                   # a record from before this change
    st.svc.db["receipts"][rc["receipt_id"]] = {**rc, "stripe": {
        k: v for k, v in rc["stripe"].items() if k not in ("refund_txns", "refund_pending")}}
    status(st, iid)
    assert is_not_ok(st, iid, "unclear")["unclear"] == ["OLD_REFUNDS_NOT_IDENTIFIED", "STRIPE_DISAGREES"]
    st.ok(settle(st, rc["receipt_id"], "out", "60.00", txn=keep[first]["_out"]["id"]), 201)
    s = is_not_ok(st, iid, "part")
    assert s["here"] == "650.00" and s["unclear"] == []
    books_equal_stripe(st)
    assert not open_breaks(st, "invoice_unclear")


def test_out_of_a_won_dispute_whose_money_stripe_does_not_show_yet(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.disputes[du]["status"] = "won"
    dispute_event(st, "closed", du, pi)
    is_not_ok(st, iid)
    st.sim.close_dispute(du, won=True)                                                 # no event for it
    is_ok(st, iid)
    books_equal_stripe(st)


@pytest.mark.parametrize("how", ["bank_return", "paid_back_by_hand"])
def test_out_of_a_held_bank_payment_that_went_back(st, how):
    iid = issued(st)
    allowed = {"allowed": True, "jurisdiction": "US-CA", "reasons": []}
    st.f["compliance"].activations = {"acme-1": {"allowed": False, "jurisdiction": "US-CA", "reasons": ["outside"],
                                                 "sanctions": False}}
    st.receive("zbm", "1010", PRICE, iid)
    s = is_not_ok(st, iid)
    assert s["held"] is True and s["here"] == PRICE
    rct = receipt(st)["receipt_id"]

    def release(eid):
        on = f"invoices/{iid}" if st.svc.db["invoices"][iid].get("held_compliance") else f"receipts/{rct}"
        return st.post(f"/fin/v1/{on}/compliance-hold/release", {"request_id": rid(), "basis": "refund",
                                                                 "entry_id": eid}, andre=ANDRE_TOKEN)
    if how == "bank_return":
        eid = st.ok(bank_return(st, rct, {"andre": ANDRE_TOKEN}))["entry_id"]
    else:
        part = st.ok(settle(st, rct, "out", "700.00", bank=BANK), 201)["entry_id"]
        assert release(part).status_code == 409                                        # not all of it is back
        eid = st.ok(settle(st, rct, "out", "50.00", bank="c" * 64), 201)["entry_id"]
    st.f["compliance"].activations = {"acme-1": allowed}
    assert release(receipt(st)["entry_id"]).status_code == 409                         # the payment itself is no way back
    st.ok(release(eid))
    s = is_not_ok(st, iid, "gone")
    assert s["held"] is False and s["status"] == "issued"
    pay(st, andre_page(st, iid))
    is_ok(st, iid)


# --------------------------------------------------------------------------------------------- found by the walk

@pytest.mark.parametrize("told", ["never", "not_found"])
def test_a_second_payment_nobody_told_finance_of_is_never_a_yes(st, told):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="card")                                   # its event is lost, or ...
    if told == "not_found":                                                            # ... Stripe does not find its own page
        st.sim.fail_next = [404]
        assert send(st, "checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"}
                    ).status_code == 503
        st.sim.fail_next = []
    st.receive("zbm", "1010", PRICE, iid)
    s = is_not_ok(st, iid, "extra")
    assert s["here"] == "1500.00" and s["page"] == "ended"
    st.sim.refund(pi)                                                                  # not told of it either
    is_ok(st, iid)
    books_equal_stripe(st)


def test_a_page_that_cannot_be_read_beside_the_price_is_not_a_yes(st):
    iid = issued(st)
    pay_page(st, iid)
    st.receive("zbm", "1010", PRICE, iid)
    for s in st.svc.db["stripe_sessions"].values():                                    # it could not be closed then
        st.svc.db["stripe_sessions"][s["session_id"]] = {**s, "status": "invoice_paid"}
    st.sim.fail_next = [500] * 9
    assert is_not_ok(st, iid, "unclear")["stripe"] == "failed"
    st.sim.fail_next = []
    is_ok(st, iid)


def test_a_dispute_on_money_that_was_not_applied_leaves_the_invoice_alone(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.svc.cfg.card_prepayments = False                                                # so the card payment is not applied
    pi = pay(st, cs)
    is_not_ok(st, iid, "extra")
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    s = is_not_ok(st, iid, "disputed")
    assert s["unclear"] == [] and s["status"] == "issued"


def test_a_second_refund_booked_by_hand_is_not_posted_again_by_its_event(st):
    iid, _, pi = paid(st)
    st.sim.refund(pi, 10000)
    refunded_event(st, pi)
    txn = st.sim.refunds[st.sim.refund(pi, 5000)]["_out"]["id"]
    st.ok(settle(st, receipt(st)["receipt_id"], "out", "50.00", txn=txn), 201)
    refunded_event(st, pi)
    s = is_not_ok(st, iid, "part")
    assert s["here"] == "600.00" and s["refunded"] == "150.00", s               # his own hand's counts too (P42)
    books_equal_stripe(st)


def test_a_hold_on_money_not_applied_is_released_only_by_the_entry_that_gave_it_back(st):
    iid = issued(st)
    refuse = {"acme-1": {"allowed": False, "jurisdiction": "US-CA", "reasons": ["outside"], "sanctions": False}}
    st.f["compliance"].activations = refuse
    st.receive("zbm", "1010", "700.00", iid)
    rc = receipt(st)
    assert rc["status"] == "unapplied" and rc["held_compliance"]
    back = st.ok(settle(st, rc["receipt_id"], "out", "700.00", bank=BANK), 201)["entry_id"]
    st.f["compliance"].activations = {}

    def release(eid):
        return st.post(f"/fin/v1/receipts/{rc['receipt_id']}/compliance-hold/release", {
            "request_id": rid(), "basis": "refund", "entry_id": eid}, andre=ANDRE_TOKEN)
    assert release(rc["entry_id"]).status_code == 409
    st.ok(release(back))
    assert is_not_ok(st, iid, "gone")["held"] is False
