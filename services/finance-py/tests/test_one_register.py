"""Red team wave 2, K2: one movement of money has one identity (Stripe's transaction, the bank's reference), and it is booked
once whoever reports it first: webhook, status, bank feed, return, Andre's settle. The second reporter adds what is missing."""

from __future__ import annotations

import hashlib
from decimal import Decimal

import pytest

from helpers import ANDRE_TOKEN, rid
from test_audit_desk_requests import issued, pay_page
from test_audit_desk_status import completed, dispute_event, paid, status
from test_marks_and_claims import job
from test_money_ways_out import correct, settle
from test_redteam_round2 import PRICE, bend, books_equal_stripe, charge, is_not_ok, is_ok, page, refund_said, refunded_event
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys, send  # noqa: F401  (keys: a fixture)
from test_whose_payment import two


def ref(n):
    return hashlib.sha256(f"bank reference {n}".encode()).hexdigest()


def feed(hr, n, amount=PRICE, token=None, entity="zbm", account="1010"):
    line = {"txn_ref_sha256": ref(n), "entity": entity, "account": account, "direction": "credit", "amount": amount,
            "value_date": "2026-10-02", **({"reference_token": token} if token else {})}
    return hr.ok(hr.post("/fin/v1/bank/events", {"request_id": rid(), "lines": [line]}, caller="bank_feed"))["results"][0]


def bank_back(hr, rct, n, code=200, caller="bank_feed"):
    return hr.ok(hr.post(f"/fin/v1/receipts/{rct}/return", {
        "request_id": rid(), "return_ref_sha256": ref(n), "return_code": "R10", "value_date": "2026-10-05"}, caller=caller), code)


def bank(hr):
    return hr.svc.bal("1010", entity="zbm")


def breaks(hr, leg, state="open"):
    return [b for b in hr.svc.db["breaks"].values() if b["leg"] == leg and b["status"] == state]


def rcts(hr):
    return [r["receipt_id"] for r in hr.svc.db["receipts"].values()]


# ------------------------------------------------------------------------------- the bank feed and Andre's hand (P5, P8)

def test_p5_a_line_the_feed_brings_late_is_not_booked_again(st):  # noqa: F811
    iid = issued(st)
    rct = feed(st, 1, token=iid)["receipt_id"]
    st.ok(settle(st, rct, "out", PRICE, bank=ref(2)), 201)
    st.ok(settle(st, rct, "in", PRICE, bank=ref(3)), 201)                       # he pays again; Andre is first
    assert is_ok(st, iid)["by_hand"] is True and len(breaks(st, "hand_money_in")) == 1
    st.ok(settle(st, rct, "out", PRICE, bank=ref(4)), 201)
    n = len(st.svc.entries)
    r = feed(st, 3, token=iid)
    assert (r["status"], r["receipt_id"]) == ("already_booked", rct)
    assert len(st.svc.entries) == n and bank(st) == 0 and not breaks(st, "hand_money_in")
    is_not_ok(st, iid, "gone")


def test_the_feed_confirms_what_andre_booked(st):  # noqa: F811
    iid = issued(st)
    rct = feed(st, 1, token=iid)["receipt_id"]
    st.ok(settle(st, rct, "out", "100.00", bank=ref(2)), 201)
    st.ok(settle(st, rct, "in", "100.00", bank=ref(3)), 201)
    assert is_ok(st, iid)["by_hand"] is True
    for _ in range(2):
        assert feed(st, 3, "100.00", iid)["status"] == "already_booked"
    assert is_ok(st, iid)["by_hand"] is False and bank(st) == Decimal(PRICE)


@pytest.mark.parametrize("over", [{"amount": "99.99"}, {"entity": "zbc"}, {"account": "1010", "amount": "100.01"}])
def test_one_reference_with_another_story_books_nothing_and_reaches_andre(st, over):  # noqa: F811
    iid = issued(st)
    rct = feed(st, 1, token=iid)["receipt_id"]
    st.ok(settle(st, rct, "out", "100.00", bank=ref(2)), 201)
    st.ok(settle(st, rct, "in", "100.00", bank=ref(3)), 201)
    n = len(st.svc.entries)
    for _ in range(2):
        assert feed(st, 3, **{"amount": "100.00", **over})["status"] == "mismatch"
    assert len(st.svc.entries) == n and len(breaks(st, "movement_mismatch")) == 1


def test_two_wires_of_one_amount_on_one_day_stay_two(st):  # noqa: F811
    iid = issued(st)
    a, b = feed(st, 1, token=iid), feed(st, 2, token=iid)
    assert (a["status"], b["status"]) == ("matched", "unapplied") and bank(st) == 2 * Decimal(PRICE)
    assert feed(st, 1, token=iid)["status"] == feed(st, 2, token=iid)["status"] == "duplicate"
    is_not_ok(st, iid, "extra")
    st.ok(settle(st, b["receipt_id"], "out", PRICE, bank=ref(3)), 201)
    is_ok(st, iid)
    iid2, rct = iid, a["receipt_id"]                                            # and by hand: the same amount twice
    for n in (4, 6):
        st.ok(settle(st, rct, "out", "10.00", bank=ref(n)), 201)
    assert is_not_ok(st, iid2, "part")["here"] == "730.00"
    for n in (5, 7):
        st.ok(settle(st, rct, "in", "10.00", bank=ref(n)), 201)
    is_ok(st, iid2)


def over_recovered(hr, amount=30000):
    iid, _, pi = paid(hr)
    hr.sim.refund(pi, amount)
    refunded_event(hr, pi)
    du = hr.sim.dispute(pi)
    hr.ok(dispute_event(hr, "created", du, pi))
    hr.sim.close_dispute(du, won=False)
    hr.ok(dispute_event(hr, "closed", du, pi))
    assert is_not_ok(hr, iid, "unclear")["here"] == f"-{amount // 100}.00"
    return iid, rcts(hr)[0]


@pytest.mark.parametrize("first", ["feed", "hand"])
@pytest.mark.parametrize("named", [True, False])
def test_p8_the_client_pays_the_difference_back_in_either_order(st, first, named):  # noqa: F811
    iid, rct = over_recovered(st)
    for who in (first, "hand" if first == "feed" else "feed"):
        if who == "feed":
            feed(st, 1, "300.00", iid if named else None)
        else:
            st.ok(settle(st, rct, "in", "300.00", bank=ref(1)), 200 if first == "feed" else 201)
    assert bank(st) == 300 and st.svc.bal("2070", entity="zbm") == 0
    is_not_ok(st, iid, "gone")
    assert not breaks(st, "unapplied_cash") and not breaks(st, "hand_money_in")
    cs = st.ok(page(st, iid, andre=ANDRE_TOKEN))["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    is_ok(st, iid)
    assert settle(st, rct, "in", "300.00", bank=ref(1)).status_code in (200, 409) and bank(st) == 300


def test_a_line_of_the_feed_is_given_only_where_it_fits(st):  # noqa: F811
    iid, rct = over_recovered(st)
    other = feed(st, 1, "300.01")["receipt_id"]
    assert settle(st, rct, "in", "300.01", bank=ref(1)).status_code == 422      # more than was taken beyond the payment
    assert settle(st, rct, "in", "300.00", bank=ref(1)).status_code == 409      # another amount
    a, b, *_ = two_more(st)
    wire = feed(st, 2, token=b)["receipt_id"]
    assert settle(st, rct, "in", PRICE, bank=ref(2)).status_code == 409         # it pays another invoice
    assert {st.svc.db["receipts"][x]["status"] for x in (other, wire)} == {"unapplied", "matched"} and a


def two_more(hr):
    from test_audit_desk_requests import REF, body, draft
    from test_media_billing import issue
    from ports import SowPrice
    out = []
    for n, client in ((3, "globex-2"), (4, "initech-3")):
        acc = "lg-acc-" + str(n) * 26
        hr.f["legal"].sow_prices[acc] = SowPrice(True, True, True, PRICE)
        out.append(issue(hr, draft(hr, body(client_id=client, legal_ref={**REF, "acceptance_id": acc}))["invoice"])["invoice_id"])
    return out


@pytest.mark.parametrize("refused", ["line held", "refused now"])
def test_money_compliance_does_not_allow_is_not_given_to_a_payment(st, refused):  # noqa: F811
    iid, rct = over_recovered(st)
    no = {"acme-1": {"allowed": False, "reasons": ["hold open"]}}
    if refused == "line held":
        st.f["compliance"].activations = no
    feed(st, 1, "300.00", iid)
    st.f["compliance"].activations = no if refused == "refused now" else {}
    assert settle(st, rct, "in", "300.00", bank=ref(1)).status_code == 409
    assert is_not_ok(st, iid)["here"] == "0.00"


def test_money_in_by_hand_from_a_client_compliance_refuses_is_held(st):  # noqa: F811
    iid = issued(st)
    rct = feed(st, 1, token=iid)["receipt_id"]
    st.ok(settle(st, rct, "out", PRICE, bank=ref(2)), 201)
    st.f["compliance"].activations = {"acme-1": {"allowed": False, "reasons": ["hold open"]}}
    st.ok(settle(st, rct, "in", PRICE, bank=ref(3)), 201)
    assert is_not_ok(st, iid, "here")["why"] == ["HELD_BY_COMPLIANCE"]


# ------------------------------------------------------------------------------- returns (P21)

def test_p21_one_bank_return_belongs_to_one_payment(st):  # noqa: F811
    a, b = two_more(st)
    ra, rb = feed(st, 1, token=a)["receipt_id"], feed(st, 2, token=b)["receipt_id"]
    st.ok(settle(st, ra, "out", PRICE, bank=ref(3)), 201)
    bank_back(st, rb, 3, 409)
    assert settle(st, rb, "out", PRICE, bank=ref(3)).status_code == 409
    assert bank_back(st, ra, 3)["already_booked"] is True
    assert bank(st) == Decimal(PRICE)
    is_not_ok(st, a, "gone")
    is_ok(st, b)


def test_a_return_first_and_the_hand_second(st):  # noqa: F811
    iid = issued(st)
    rct = feed(st, 1, token=iid)["receipt_id"]
    bank_back(st, rct, 2)
    assert st.ok(settle(st, rct, "out", PRICE, bank=ref(2)))["already_booked"] is True
    bank_back(st, rct, 2, 409)                                                  # as before: it is returned already
    assert bank(st) == 0


def test_a_part_that_went_back_is_not_the_whole_return(st):  # noqa: F811
    iid = issued(st)
    rct = feed(st, 1, token=iid)["receipt_id"]
    st.ok(settle(st, rct, "out", "10.00", bank=ref(2)), 201)
    bank_back(st, rct, 2, 409)
    assert bank(st) == Decimal("740.00")


# ------------------------------------------------------------------------------- Stripe's movements: every reporter first

def by_event(hr, what, pi, du):
    if what == "refund":
        return send(hr, "charge.refunded", refund_said(hr, pi))
    if what == "failure":
        return send(hr, "charge.failed", {"id": charge(hr, pi)["id"], "object": "charge", "payment_intent": pi})
    return dispute_event(hr, "created", du, pi)


@pytest.mark.parametrize("second", ["event", "status", "hand", "job"])
@pytest.mark.parametrize("first", ["event", "status", "hand"])
@pytest.mark.parametrize("what", ["refund", "dispute", "failure"])
def test_one_movement_three_reporters_every_order(st, what, first, second):  # noqa: F811
    iid, _, pi = paid(st, "us_bank_account" if what == "failure" else "card")
    rct, du = rcts(st)[0], None
    if what == "refund":
        txn = st.sim.refunds[st.sim.refund(pi)]["_out"]["id"]
    elif what == "dispute":
        du = st.sim.dispute(pi)                                                 # with Stripe's fee of 15.00
        txn = st.sim.disputes[du]["_txns"][0]
    else:
        st.sim.fail_after_success(pi, fee_back=100)
        txn = charge(st, pi)["failure_balance_transaction"]
    for n, who in enumerate((first, second)):
        if who == "event":
            assert by_event(st, what, pi, du).status_code == 200
        elif who == "status":
            is_not_ok(st, iid)
        elif who == "job":
            job(st)
        else:
            assert settle(st, rct, "out", PRICE, txn=txn).status_code == (200 if n else 201)
    books_equal_stripe(st)                                                      # the fee too (P7)
    assert is_not_ok(st, iid, "disputed" if what == "dispute" else "gone")["here"] == "0.00"
    m = st.svc._movement(txn)
    assert m["receipt_id"] == rct and m["amount"] == -Decimal(PRICE)
    kinds = [e for e in st.svc.entries if txn in e["idempotency_key"]]
    assert len(kinds) == (1 if what == "refund" else 2)                         # the money, and its fee


@pytest.mark.parametrize("who", ["event", "status", "hand"])
def test_p14_a_debit_that_was_disputed_and_then_fails_is_booked_by_whoever_hears_it(st, who):  # noqa: F811
    iid, _, pi = paid(st, "us_bank_account")
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    st.sim.fail_after_success(pi)
    if who == "event":
        st.ok(by_event(st, "failure", pi, du))
    elif who == "hand":
        st.ok(settle(st, rcts(st)[0], "out", PRICE, txn=charge(st, pi)["failure_balance_transaction"]), 201)
    assert is_not_ok(st, iid, "unclear")["here"] == "-750.00"
    books_equal_stripe(st)


def test_p20_an_old_refund_booked_by_its_running_total_is_known(st):  # noqa: F811
    iid, _, pi = paid(st)
    txn = st.sim.refunds[st.sim.refund(pi)]["_out"]["id"]
    refunded_event(st, pi)
    e = next(e for e in st.svc.entries if e["memo_code"] == "F7r")
    e["idempotency_key"] = f"F7r|{pi}|750.00"                                   # as it was written before
    st.svc.__dict__.pop("_ref_ix")
    r = st.ok(settle(st, rcts(st)[0], "out", PRICE, txn=txn))
    assert r["already_booked"] is True and is_not_ok(st, iid, "gone")["here"] == "0.00"
    books_equal_stripe(st)


# ------------------------------------------------------------------------------- P32: no identity, no movement

def test_p32_failed_without_a_transaction_moves_nothing(st):  # noqa: F811
    iid, _, pi = paid(st, "us_bank_account")
    n = len(st.svc.entries)
    st.sim.pis[pi]["status"] = "requires_payment_method"
    charge(st, pi)["status"] = "failed"
    assert by_event(st, "failure", pi, None).status_code == 503
    assert is_not_ok(st, iid, "unclear")["here"] == PRICE and len(st.svc.entries) == n
    charge(st, pi)["status"] = "succeeded"
    st.sim.fail_after_success(pi)
    st.ok(by_event(st, "failure", pi, None))
    is_not_ok(st, iid, "gone")
    books_equal_stripe(st)


# ------------------------------------------------------------------------------- P45, P46: what the simulator now can do

@pytest.mark.parametrize("keeps", [True, False])
def test_p45_a_refund_that_bounces_whatever_the_charge_says_then(st, keeps):  # noqa: F811
    iid, _, pi = paid(st)
    st.sim.keeps_refunded = keeps
    re_ = st.sim.refund(pi)
    refunded_event(st, pi)
    is_not_ok(st, iid, "gone")
    st.sim.bounce(re_)
    assert charge(st, pi)["amount_refunded"] == (75000 if keeps else 0)
    st.ok(send(st, "refund.failed", {"id": re_, "object": "refund", "payment_intent": pi}))
    is_ok(st, iid)
    books_equal_stripe(st)
    st.sim.refund(pi, 100) if not keeps else None
    assert status(st, iid)["deliver_ok"] is keeps


@pytest.mark.parametrize("ends", ["succeeded", "bounced"])
def test_p46_a_refund_on_its_way_that_already_has_its_transaction(st, ends):  # noqa: F811
    iid, _, pi = paid(st, "us_bank_account")
    re_ = st.sim.refund(pi, 100)
    st.sim.refunds[re_]["status"] = "pending"
    st.ok(send(st, "refund.created", {"id": re_, "object": "refund", "payment_intent": pi}))
    s = is_not_ok(st, iid, "part")
    assert "REFUND_PENDING" in s["why"] and s["here"] == "749.00"
    st.sim.refunds[re_]["status"] = "succeeded"
    if ends == "bounced":
        st.sim.bounce(re_)
        is_ok(st, iid)
    else:
        assert is_not_ok(st, iid, "part")["why"] == ["PART_IS_MISSING"]
    books_equal_stripe(st)


def test_the_books_and_stripe_are_compared_one_by_one(st):  # noqa: F811
    """Two refunds whose sum fits, each with another amount than the one booked: not the same movements."""
    iid, _, pi = paid(st)
    for cents in (100, 300):
        st.sim.refund(pi, cents)
        refunded_event(st, pi)
    assert is_not_ok(st, iid, "part")["stripe"] == "ok"

    def swap(d):
        rows = [dict(r) for r in d["data"]]
        rows[0]["amount"], rows[1]["amount"] = rows[1]["amount"], rows[0]["amount"]
        for r in rows:
            r["balance_transaction"] = {**r["balance_transaction"], "amount": -r["amount"]}
        return 200, {**d, "data": rows}
    bend(st, "/v1/refunds", swap)
    assert is_not_ok(st, iid)["stripe"] == "disagrees"


# ------------------------------------------------------------------------------- K7: Andre says whose it is

def test_andre_settles_a_payment_that_names_two_invoices_for_the_pages_one(st):  # noqa: F811
    a, b, ca, _ = two(st)
    pi = st.sim.pay(ca["session_id"], method="card", metadata={"invoice_id": b, "entity": "zbm"})
    completed(st, ca)
    is_not_ok(st, a, "unclear")
    txn, rct = charge(st, pi)["balance_transaction"], rcts(st)[0]
    assert settle(st, rct, "in", "749.99", txn=txn).status_code == 409
    st.ok(settle(st, rct, "in", PRICE, txn=txn))
    is_ok(st, a)
    assert is_not_ok(st, b, "none")["money_seen"] is False
    st.ok(page(st, b))
    st.ok(settle(st, rct, "in", PRICE, txn=txn))                                # once more changes nothing
    books_equal_stripe(st)
    assert st.svc.bal("2070", entity="zbm") == 0
    st.sim.refund(pi)
    refunded_event(st, pi)
    is_not_ok(st, a, "gone")


def test_an_entry_andre_reversed_stays_known(st):  # noqa: F811
    iid = issued(st)
    rct = feed(st, 1, token=iid)["receipt_id"]
    e = st.ok(settle(st, rct, "out", "10.00", bank=ref(2)), 201)["entry_id"]
    correct(st, e)
    is_ok(st, iid)
    n = len(st.svc.entries)
    assert settle(st, rct, "out", "10.00", bank=ref(2)).status_code in (200, 409) and len(st.svc.entries) == n


@pytest.mark.parametrize("ends", ["won", "lost then won"])
def test_a_withdrawal_booked_by_hand_and_the_money_that_comes_back(st, ends):  # noqa: F811
    """Andre was first with the withdrawal; what Stripe says afterwards is booked beside it, not refused for ever."""
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(settle(st, rcts(st)[0], "out", PRICE, txn=st.sim.disputes[du]["_txns"][0]), 201)
    if ends != "won":
        st.sim.close_dispute(du, won=False)
        st.ok(dispute_event(st, "closed", du, pi))
        is_not_ok(st, iid, "gone")
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "funds_reinstated", du, pi))
    is_ok(st, iid)
    books_equal_stripe(st)
    assert st.svc.bal("1300", entity="zbm") == 0 == st.svc.bal("1100", "client:acme-1", entity="zbm")
