"""Guards that a changed line could remove without any test noticing (red team wave 2, Mutagen on ddc1657d): one story for each,
on today's code. A guard that is a condition of ``deliver_ok`` or ``settled`` has its test in test_conditions.py."""

from __future__ import annotations

import threading

import pytest

import svc_money
from clock import parse_iso
from helpers import ANDRE_TOKEN
from test_audit_desk_requests import GOOD, body, http_legal, issued, pay_page
from test_audit_desk_status import dispute_event, paid, status
from test_marks_and_claims import job
from test_media_billing import prepaid
from test_money_ways_out import BANK, receipt, settle, wired
from test_redteam_round2 import PRICE, bank_return, bend, is_not_ok, is_ok, owed, page, refund_said, signed
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys, send  # noqa: F401  (keys: a fixture)

REFUSED = {"acme-1": {"allowed": False, "jurisdiction": "US-CA", "reasons": ["outside"], "sanctions": True}}


def bal(hr, account):
    return str(hr.svc.bal(account, entity="zbm"))


def ask(hr, iid):
    return hr.post(f"/fin/v1/invoices/{iid}/audit-status", {}, caller="audit_desk")


# ------------------------------------------------------------------------------- the ten, worst first

def test_1_a_sow_that_legal_says_is_over_is_not_drafted_through_the_real_client(st):  # noqa: F811
    for in_force, code in ((False, 409), (True, 201)):
        st.svc.ports.legal.sow_price = http_legal({**GOOD, "sows": [{**GOOD["sows"][0], "in_force": in_force}]}).sow_price
        assert st.post("/fin/v1/invoices", body(), caller="audit_desk").status_code == code


def test_2_no_second_page_while_a_bounced_refund_is_known_and_not_read(st):  # noqa: F811
    iid, _, pi = paid(st)
    re_ = st.sim.refund(pi)
    st.ok(send(st, "charge.refunded", refund_said(st, pi)))
    st.sim.bounce(re_)
    st.sim.fail_next = [500] * 9
    assert send(st, "charge.refund.updated", {"id": re_, "object": "refund", "payment_intent": pi}).status_code == 503
    st.sim.fail_next = []
    assert page(st, iid, andre=ANDRE_TOKEN).status_code == 409 and len(st.sim.sessions) == 1


def test_3_the_job_closes_a_page_once_part_of_the_money_came_by_wire(st):  # noqa: F811
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    job(st)
    assert st.sim.sessions[sid]["status"] == "open"
    st.receive("zbm", "1010", "300.00", iid)
    job(st)
    assert st.sim.sessions[sid]["status"] == "expired"


def test_4_a_charge_that_says_disputed_beside_an_empty_list_is_no_yes(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.sim.dispute(pi)
    bend(st, "/v1/disputes", lambda d: (200, {**d, "data": []}))
    assert is_not_ok(st, iid, "unclear")["stripe"] == "disagrees"


@pytest.mark.parametrize("path, code", [("/v1/payment_intents/", 200), ("/v1/checkout/sessions/", 503)])
def test_5_an_answer_of_the_other_mode_is_no_answer_for_the_status(st, path, code):  # noqa: F811
    iid = issued(st)
    st.sim.pay(pay_page(st, iid)["checkout"]["session_id"], method="card")
    st.clock.advance(hours=25)                                                  # nobody told Finance how the page ended
    bend(st, path, lambda d: (200, {**d, "livemode": not d["livemode"]}))
    r = ask(st, iid)
    assert r.status_code == code and r.json().get("deliver_ok") is not True and bal(st, "1060") == "0.00"
    bend(st, None, None)
    is_ok(st, iid)


def test_6_a_wire_paid_back_in_part_is_not_returned_whole(st):  # noqa: F811
    _, rct = wired(st)
    st.ok(settle(st, rct, "out", "100.00", bank=BANK), 201)
    r = bank_return(st, rct, {"andre": ANDRE_TOKEN})
    assert getattr(r, "status_code", r) == 409 and bal(st, "1010") == "650.00"


def test_9_a_held_second_payment_that_was_given_back_holds_until_its_hold_is_released(st):  # noqa: F811
    iid, _ = wired(st)
    st.f["compliance"].activations = REFUSED
    st.receive("zbm", "1010", PRICE, iid)
    st.ok(settle(st, receipt(st, 1)["receipt_id"], "out", PRICE, bank=BANK), 201)
    s = is_not_ok(st, iid)
    assert s["held"] is True and "HELD_BY_COMPLIANCE" in s["why"]


def test_10_a_refund_that_left_the_balance_and_is_pending_is_no_yes_and_never_settled(st):  # noqa: F811
    iid, _, pi = paid(st)
    second = st.sim.pay(next(iter(st.sim.sessions)), method="card", force=True)
    st.ok(send(st, "payment_intent.succeeded", {"id": second, "object": "payment_intent"}))
    st.sim.refund(second)
    bend(st, "/v1/refunds", lambda d: (200, {**d, "data": [{**r, "status": "pending"} for r in d["data"]]}))
    st.ok(send(st, "charge.refunded", refund_said(st, second)))
    assert "REFUND_PENDING" in is_not_ok(st, iid)["why"]
    st.clock.advance(days=600)
    assert is_not_ok(st, iid)["settled"] is False


# ------------------------------------------------------------------------------- the review list

def test_a_lost_dispute_that_names_no_payment_any_more_is_still_the_clients_debt(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=False)
    bend(st, f"/v1/disputes/{du}", lambda d: (200, {**d, "payment_intent": None}))
    st.ok(dispute_event(st, "closed", du, None))
    assert str(owed(st)) == PRICE and bal(st, "5030") == "15.00"                # the fee alone is ours


def test_a_refund_that_bounces_beside_a_part_lost_dispute_is_booked_back(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=20000)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    re_ = st.sim.refund(pi, 55000)
    st.ok(send(st, "charge.refunded", refund_said(st, pi)))
    st.sim.bounce(re_)
    st.ok(send(st, "charge.refund.updated", {"id": re_, "object": "refund", "payment_intent": pi}))
    assert bal(st, "1060") == f"{st.sim.balance_cents() / 100:.2f}" and is_not_ok(st, iid)["here"] == "550.00"


def test_andres_movement_act_is_not_for_media_prepayments(st):  # noqa: F811
    prepaid(st)
    before = bal(st, "1010")
    assert settle(st, receipt(st)["receipt_id"], "out", "100.00", bank=BANK).status_code == 409 and bal(st, "1010") == before


@pytest.mark.parametrize("word", ["prevented", "warning_closed"])
def test_a_dispute_closed_without_any_money_moving_is_over(st, word):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.sim.disputes[du]["_txns"].clear()
    st.sim.disputes[du]["status"] = word
    st.ok(dispute_event(st, "closed", du, pi))
    assert is_ok(st, iid)["dispute"] == "none"


def test_a_completed_page_whose_payment_nobody_names_is_never_settled(st):  # noqa: F811
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    st.svc.db["stripe_sessions"][sid] = {**st.svc.db["stripe_sessions"][sid], "status": "complete", "payment_intent": None}
    st.sim.sessions[sid].update(status="complete")
    st.clock.advance(days=80)
    assert ask(st, iid).status_code == 503


def test_nothing_is_settled_while_stripe_was_not_asked(st, monkeypatch):  # noqa: F811
    iid, _, _ = paid(st)
    st.clock.advance(days=541)
    monkeypatch.setattr(svc_money, "LIVE_WAIT_S", 0.01)
    held, done = threading.Event(), threading.Event()

    def hold():
        with st.svc._stripe_lock():
            held.set()
            done.wait(60)
    t = threading.Thread(target=hold)
    t.start()
    held.wait(60)
    try:
        s = is_not_ok(st, iid)
    finally:
        done.set()
        t.join()
    assert (s["stripe"], s["settled"]) == ("busy", False) and is_ok(st, iid)["settled"] is True


def test_the_dispute_fee_stripe_gives_back_is_not_the_clients_money(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=True, fee_back=1500)
    st.ok(dispute_event(st, "closed", du, pi))
    assert is_ok(st, iid)["here"] == PRICE


def test_a_withdrawal_andre_books_for_a_dispute_reads_charged_back_not_failed(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=80000)                                       # more than was paid: nobody books it by itself
    st.ok(dispute_event(st, "created", du, pi))
    st.ok(settle(st, receipt(st)["receipt_id"], "out", "800.00", txn=st.sim.disputes[du]["_txns"][0]), 201)
    s = status(st, iid)
    assert (s["charged_back"], s["failed_after_success"]) == ("800.00", "0.00")


def test_a_page_with_ten_minutes_left_is_not_handed_out_again(st):  # noqa: F811
    iid = issued(st)
    a = pay_page(st, iid)["checkout"]
    st.clock.advance(seconds=(parse_iso(a["expires_at"]) - st.clock.now()).total_seconds() - 600)
    assert st.ok(page(st, iid))["checkout"]["session_id"] != a["session_id"]


def test_not_there_is_no_answer_about_a_payment_whose_page_is_ours(st):  # noqa: F811
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    pi = st.sim.pay(sid, method="us_bank_account", settle=False)
    st.ok(send(st, "checkout.session.completed", {"id": sid, "object": "checkout.session"}))
    st.sim.succeed(pi)
    bend(st, "/v1/payment_intents/", lambda d: (404, {"error": {"code": "resource_missing"}}))
    assert send(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}).status_code == 503


def test_what_a_page_request_left_open_is_shown_to_andre_only(st):  # noqa: F811
    iid = issued(st)
    st.sim.fail_next = [500] * 3
    page(st, iid)
    st.sim.fail_next = []
    assert "page_try" in st.svc.db["invoices"][iid]
    assert "page_try" not in st.ok(st.get(f"/fin/v1/invoices/{iid}", caller="onboarding"))


def test_an_old_dispute_event_sent_once_more_opens_nothing(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    first = signed(st, "charge.dispute.created", {"id": du, "object": "dispute", "payment_intent": pi, "amount": 75000})
    st.ok(first())
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "closed", du, pi))
    assert first().json()["status"] == "duplicate" and not st.svc._marks()
    is_ok(st, iid)
