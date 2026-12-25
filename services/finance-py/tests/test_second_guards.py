"""The lower half of Mutagen's list (red team wave 2): guards whose loss no test noticed and whose effect nobody had shown. Each has
its own small story, or, where another guard stands before it, is asked directly. In the order money, marks, pages, Andre's hand."""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest

from clock import parse_iso
from helpers import ANDRE_TOKEN, rid
from money_now import MoneyNow, compute
from ports import StripeCheckout
from svc_money import dispute_state
from test_audit_desk_replace import replace
from test_audit_desk_requests import body, draft, issued, pay_page
from test_audit_desk_status import completed, dispute_event, paid, refunded_event, status
from test_marks_and_claims import job
from test_media_billing import issue
from test_money_ways_out import BANK, correct, open_breaks, receipt, settle, wired
from test_redteam_round2 import PRICE, andre_page, bank_return, bend, charge, is_not_ok, is_ok, page, refund_said, signed
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys, send  # noqa: F401  (keys: a fixture)

D = Decimal
P = D(PRICE)
ALLOW = {"acme-1": {"allowed": True, "jurisdiction": "US-CA", "reasons": []}}
REFUSE = {"acme-1": {"allowed": False, "jurisdiction": "US-CA", "reasons": ["outside"], "sanctions": False}}


# ------------------------------------------------------------------------------- the sum (money_now)

def entry(memo, kind, key, **lines):
    """``a1060=750`` is a debit of 750 on 1060, a negative figure a credit."""
    return {"memo_code": memo, "source": {"kind": kind, "id": "x"}, "idempotency_key": key, "lines": [
        {"account": a[1:], "debit": f"{max(v, 0):.2f}", "credit": f"{max(-v, 0):.2f}"} for a, v in lines.items()]}


ISSUED = entry("F11", "invoice", "F11|i", a1100=750, a4110=-750)
CAME = entry("F13", "receipt", "F13|p", a1060=750, a1100=-750)
WITHDRAWN = entry("F7", "stripe_dispute", "F7|t", a1300=750, a1060=-750)


def summed(*entries, counts=True, issued=True, own=(ISSUED,)):
    return compute(P, issued, own, [(entries, P, counts)])


def test_money_that_is_only_withheld_is_neither_the_price_nor_nothing_nor_forgotten_as_extra():
    assert not MoneyNow(P, here=P, came_in=P, billed=P, withheld=D(1)).price_is_here
    assert not MoneyNow(P, withheld=D(1)).nothing and MoneyNow(P).nothing
    assert MoneyNow(P, here=P, withheld_applied=D(1)).extra == 1


def test_what_the_bank_took_back_and_what_a_dispute_withholds_have_names_of_their_own():
    m = summed(CAME, entry("F13x", "receipt", "F13x|t", a1100=750, a1060=-750))
    assert (m.failed, m.charged_back, m.here, m.off, m.problems) == (P, 0, 0, {}, [])
    m = summed(CAME, WITHDRAWN)
    assert (m.failed, m.charged_back, m.withheld, m.withheld_applied) == (0, 0, P, P)
    m = summed(CAME, WITHDRAWN, entry("F7l", "stripe_dispute", "F7l|d", a1100=750, a1300=-750))
    assert (m.charged_back, m.withheld, m.off) == (P, 0, {})


def test_money_that_does_not_count_stays_unapplied_in_the_books_also_while_it_is_withheld():
    loose = entry("F13", "receipt", "F13u|p", a1060=750, a2070=-750)
    assert summed(loose, counts=False).off == {} and summed(loose, WITHDRAWN, counts=False).off == {}
    assert summed(CAME, counts=False).off == {"1100": P, "2070": -P}            # it stands where it does not belong


def test_books_that_cannot_be_are_a_problem():
    more_back = entry("F7a", "stripe_dispute", "F7a|t", a1060=100, a1300=-100)
    out = entry("F7r", "stripe_refund", "F7r|t", a1100=100, a1060=-100)
    m = summed(CAME, out, more_back)                                            # never withheld, yet given back
    assert m.here == P and m.problems == ["BOOKS_DISAGREE"]
    assert summed(CAME, own=()).problems == ["INVOICE_NOT_IN_THE_BOOKS"] and summed(own=(), issued=False).problems == []


@pytest.mark.parametrize("d, word", [
    ({"unbooked": True, "status": "won", "unbooked_net": "0.00", "held": "0.00"}, "won"),
    ({"unbooked": True, "status": "won", "unbooked_net": "0.00", "held": "1.00"}, "open"),
    ({"finalized": True, "status": "won", "held": "0.00"}, "won"),
    ({"finalized": True, "status": "won", "held": "1.00"}, "open"),
    ({"finalized": True, "status": "lost", "held": "1.00", "posted_txns": ["t"]}, "open"),
    ({"finalized": True, "status": "a_word_of_tomorrow", "held": "0.00"}, "open")])
def test_a_dispute_is_over_only_with_nothing_withheld_and_a_word_we_know(d, word):
    assert dispute_state(d) == word


# ------------------------------------------------------------------------------- disputes and refunds at Stripe

@pytest.mark.parametrize("how", ["its amount", "what was withdrawn"])
def test_a_dispute_above_the_payment_is_not_booked_by_either_measure(st, how):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=80000 if how == "its amount" else None)
    if how == "its amount":
        st.sim.disputes[du]["_txns"].clear()                                    # nothing withdrawn yet
    else:
        st.sim.disputes[du]["_txns"].append(st.sim._txn(-75000, 0, du, "adjustment"))
    st.ok(dispute_event(st, "created", du, pi))
    assert open_breaks(st, "stripe_dispute_anomaly") and st.svc.bal("1300", entity="zbm") == 0
    assert is_not_ok(st, iid)["dispute"] == "open"


def test_andres_hand_on_a_dispute_too_large_covers_only_what_he_booked(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=80000)
    st.ok(dispute_event(st, "created", du, pi))
    st.ok(settle(st, receipt(st)["receipt_id"], "out", "800.00", txn=st.sim.disputes[du]["_txns"][0]), 201)
    assert not st.svc.db["stripe_disputes"][du]["unbooked"]                     # all of it is in the books now
    st.sim.disputes[du]["_txns"].append(st.sim._txn(-10000, 0, du, "adjustment"))
    n = len(st.svc.entries)
    st.ok(dispute_event(st, "updated", du, pi))
    assert st.svc.db["stripe_disputes"][du]["unbooked"] is True and len(st.svc.entries) == n
    is_not_ok(st, iid)


def test_a_closed_dispute_that_stripe_opens_again_is_open(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.sim.disputes[du]["_txns"].clear()
    st.sim.disputes[du]["status"] = "warning_closed"
    st.ok(dispute_event(st, "closed", du, pi))
    is_ok(st, iid)
    st.sim.disputes[du]["status"] = "needs_response"                            # and still no money withheld
    st.ok(dispute_event(st, "updated", du, pi))
    d = st.svc.db["stripe_disputes"][du]
    assert (d["finalized"], d["final_status"]) == (False, None) and is_not_ok(st, iid)["dispute"] == "open"


def test_a_loss_that_is_overturned_is_no_longer_charged_back_on_the_payment(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    assert receipt(st)["stripe"]["charged_back"] == PRICE
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "funds_reinstated", du, pi))
    assert receipt(st)["stripe"]["charged_back"] == "0.00"
    is_ok(st, iid)


def test_what_an_old_receipt_does_not_say_about_a_chargeback_the_journal_does(st):  # noqa: F811
    _, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=20000)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    rc = receipt(st)
    old = {**rc, "stripe": {k: v for k, v in rc["stripe"].items() if k != "charged_back"}}
    assert st.svc._charged_back_total(old) == st.svc._charged_back_total(rc) == 200


@pytest.mark.parametrize("answers", [{"livemode": True}, {"payment_intent": "pi_of_somebody"}])
def test_a_dispute_answer_of_the_other_mode_or_another_payment_is_no_answer(st, answers):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "closed", du, pi))
    is_ok(st, iid)
    bend(st, f"/v1/disputes/{du}", lambda d: (200, {**d, **answers}))
    assert is_not_ok(st, iid)["stripe"] == "failed"
    bend(st, None, None)
    is_ok(st, iid)


def test_a_refund_above_the_payment_is_not_booked(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.sim.keeps_refunded = True                                                # (a charge that says so itself is no answer already)
    st.sim._new_refund(pi, 80000)
    charge(st, pi)["amount_refunded"] = 75000
    n = len(st.svc.entries)
    assert is_not_ok(st, iid)["stripe"] == "failed" and len(st.svc.entries) == n


def test_a_refund_that_succeeded_without_a_transaction_is_not_read_yet(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.sim.refund(pi)
    bend(st, "/v1/refunds", lambda d: (200, {**d, "data": [{**r, "balance_transaction": None} for r in d["data"]]}))
    assert is_not_ok(st, iid)["stripe"] == "failed"
    bend(st, None, None)
    is_not_ok(st, iid, "gone")


def test_an_event_about_something_else_books_a_refund_nobody_told_us_of(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.sim.refund(pi, 10000)
    st.ok(send(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}))
    assert receipt(st)["stripe"]["refunded"] == "100.00"


def test_an_event_about_something_else_ends_a_pending_refund_too(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.sim.refund(pi, 10000)
    bend(st, "/v1/refunds", lambda d: (200, {**d, "data": [{**r, "status": "pending"} for r in d["data"]]}))
    st.ok(send(st, "charge.refunded", refund_said(st, pi)))
    assert receipt(st)["stripe"]["refund_pending"] is True
    bend(st, None, None)
    st.ok(send(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}))
    assert receipt(st)["stripe"]["refund_pending"] is False


def test_a_late_event_about_a_refund_that_bounced_since_is_answered(st):  # noqa: F811
    """The charge no longer says it was refunded; the list of refunds still does."""
    iid, _, pi = paid(st)
    re_ = st.sim.refund(pi)
    late = signed(st, "charge.updated", refund_said(st, pi))
    refunded_event(st, pi)
    st.sim.bounce(re_)
    is_ok(st, iid)
    assert charge(st, pi)["amount_refunded"] == 0
    st.ok(late())
    is_ok(st, iid)


def test_refunds_that_were_not_read_or_fit_two_ways_are_never_guessed(st, monkeypatch):  # noqa: F811
    _, _, pi = paid(st)
    svc, port = st.svc, st.svc.ports.stripe_in
    rc = receipt(st)
    from errors import Unavailable
    from service import Op
    first, _ = st.sim.refund(pi, 10000), None
    st.sim.bounce(first)
    st.sim.refund(pi, 5000)
    p, refunds = port.payment(pi), port.refunds(pi)
    with pytest.raises(Unavailable):                                            # a sum that changed, and no list beside it
        svc._stripe_refund(Op(svc, "t", "x", "y"), rc["receipt_id"], p)
    old = {**rc, "stripe": {k: v for k, v in rc["stripe"].items() if k not in ("refund_txns", "refund_pending")}}
    monkeypatch.setattr(svc, "_refunds_booked", lambda rct: ([1, 1, 1, 1], D(0)))       # -100 +100: nothing, or both?
    assert svc._refund_moves(rc["receipt_id"], old, refunds, D("50.00")) == ([], False, False)


# ------------------------------------------------------------------------------- marks

def mark(hr, kind, object_id, pi=None, typ="charge.updated", claim=None):
    hr.svc._mark({"event_id": rid("evt"), "type": typ, "object_id": object_id, "payment_intent": pi, "claim": claim or {}}, kind)


def test_a_mark_is_about_whom_it_names_by_payment_page_or_charge(st):  # noqa: F811
    iid, cs, pi = paid(st)
    svc, rcs = st.svc, [receipt(st)]
    for kind, object_id, of in (("payment", pi, None), ("session", cs["session_id"], None), ("charge", charge(st, pi)["id"], None),
                                ("charge", "ch_elsewhere", pi)):
        mark(st, kind, object_id, of)
        assert svc._invoice_marked(iid, rcs, nameless=False), kind
        svc._stripe_marks.clear()
    mark(st, "charge", "ch_nobody")
    assert svc._invoice_marked(iid, rcs) and not svc._invoice_marked(iid, rcs, nameless=False)
    svc._stripe_marks.clear()
    mark(st, "payment", "pi_of_somebody")                                       # it has a name, and that is not this one
    assert not svc._invoice_marked(iid, rcs)


def test_a_dispute_on_a_payment_known_only_by_its_page_is_open(st):  # noqa: F811
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    st.svc.db["stripe_sessions"][sid] = {**st.svc.db["stripe_sessions"][sid], "status": "complete", "payment_intent": "pi_x"}
    st.svc.db["stripe_disputes"]["du_x"] = st.svc._new_dispute("du_x", "pi_x")
    assert st.svc._invoice_dispute(iid, []) == "open"


def test_a_dispute_event_that_is_not_read_yet_is_an_open_dispute(st):  # noqa: F811
    iid, _, pi = paid(st)
    mark(st, "dispute", "du_new", pi, "charge.dispute.created")
    assert st.svc._invoice_dispute(iid, [receipt(st)]) == "open" and not st.svc.db["stripe_disputes"]
    assert st.svc._desk_view(iid)["dispute"] == "open"


@pytest.mark.parametrize("kind", ["session", "payment"])
def test_a_page_or_payment_event_being_worked_on_is_a_no(st, kind):  # noqa: F811
    iid, cs, pi = paid(st)
    mark(st, kind, cs["session_id"] if kind == "session" else pi)
    assert st.svc._desk_view(iid)["marked"] is True


def test_an_unread_note_of_an_old_record_allows_no_page_until_stripe_is_read(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.sim.refund(pi)
    refunded_event(st, pi)
    rc = receipt(st)
    st.svc.db["receipts"][rc["receipt_id"]] = {**rc, "unread": "written before marks had numbers"}
    assert page(st, iid, andre=ANDRE_TOKEN).status_code == 409
    is_not_ok(st, iid, "gone")
    andre_page(st, iid)


def test_a_good_answer_to_one_event_ends_the_older_marks_it_satisfies(st):  # noqa: F811
    _, _, pi = paid(st)
    st.sim.refund(pi)
    first = signed(st, "charge.refunded", refund_said(st, pi))
    bend(st, "/v1/payment_intents/", lambda d: (500, {}))
    assert first().status_code == 503 and st.svc._marks()
    bend(st, None, None)
    st.ok(send(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}))
    assert not st.svc._marks()


# ------------------------------------------------------------------------------- payment pages

def test_the_last_look_hands_out_no_page_that_ended_meanwhile(st, monkeypatch):  # noqa: F811
    iid = issued(st)
    real = st.svc._checkout_recheck

    def ends(principal, request_id, invoice_id, resp):
        real(principal, request_id, invoice_id, resp)
        sid = resp["checkout"]["session_id"]
        st.svc.db["stripe_sessions"][sid] = {**st.svc.db["stripe_sessions"][sid], "status": "expired"}
    monkeypatch.setattr(st.svc, "_checkout_recheck", ends)
    assert page(st, iid).status_code == 409


def test_a_replacement_first_finds_the_page_whose_making_was_never_answered(st):  # noqa: F811
    iid = issued(st)
    port = st.svc.ports.stripe_in
    real = port.create_checkout

    def lose(*a, **k):
        real(*a, **k)
        return StripeCheckout("transport_error", reason="the answer was lost")
    port.create_checkout = lose
    assert page(st, iid).status_code == 409
    port.create_checkout = real
    lost, = st.sim.sessions
    r = st.ok(replace(st, iid))
    assert r["replaced"] == [lost] and st.sim.sessions[lost]["status"] == "expired" and r["checkout"]["session_id"] != lost


def test_an_open_page_for_another_sum_is_closed_and_not_handed_out(st):  # noqa: F811
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    st.svc.db["stripe_sessions"][sid] = {**st.svc.db["stripe_sessions"][sid], "total": "700.00"}
    new = st.ok(page(st, iid))["checkout"]
    assert new["session_id"] != sid and new["total"] == PRICE and st.sim.sessions[sid]["status"] == "expired"


def test_a_page_whose_payment_is_booked_and_refunded_does_not_stand_in_the_way(st):  # noqa: F811
    iid, cs, pi = paid(st)
    st.sim.refund(pi)
    refunded_event(st, pi)
    rec = st.svc.db["stripe_sessions"][cs["session_id"]]
    st.svc.db["stripe_sessions"][cs["session_id"]] = {**rec, "status": "complete", "payment_intent": None}   # only Stripe knows
    assert andre_page(st, iid)["session_id"] != cs["session_id"]


def test_a_completed_page_whose_payment_cannot_be_read_is_not_called_paid(st):  # noqa: F811
    iid = issued(st)
    st.sim.pay(pay_page(st, iid)["checkout"]["session_id"], method="card")
    bend(st, "/v1/payment_intents/", lambda d: (500, {}))
    r = page(st, iid)
    assert r.status_code == 409 and "could not say" in r.json()["detail"]


def test_the_payment_of_a_completed_page_is_kept(st):  # noqa: F811
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    pi = st.sim.pay(sid, method="us_bank_account", settle=False)
    assert page(st, iid).status_code == 409
    assert st.svc.db["stripe_sessions"][sid]["payment_intent"] == pi and status(st, iid)["page"] == "being_paid"


def test_a_page_he_completed_beside_the_one_that_was_booked_keeps_its_payment(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    other = "cs_test_9999abc"
    st.sim.sessions[other] = {**st.sim.sessions[cs["session_id"]], "id": other}
    st.svc.db["stripe_sessions"][other] = {**st.svc.db["stripe_sessions"][cs["session_id"]], "session_id": other}
    second = st.sim.pay(other, method="us_bank_account", settle=False)
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    assert st.svc.db["stripe_sessions"][other]["payment_intent"] == second


def test_a_page_the_job_finds_completed_keeps_its_payment(st):  # noqa: F811
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    pi = st.sim.pay(sid, method="us_bank_account", settle=False)
    st.receive("zbm", "1010", "300.00", iid)                                    # so the job wants the page closed
    job(st)
    rec = st.svc.db["stripe_sessions"][sid]
    assert (rec["status"], rec["payment_intent"]) == ("complete", pi)


def test_a_page_request_stripe_refused_leaves_nothing_open_and_one_past_its_end_is_forgotten(st):  # noqa: F811
    iid = issued(st)
    st.sim.fail_next = [400]
    assert page(st, iid).status_code == 409 and "page_try" not in st.svc.db["invoices"][iid]
    st.sim.fail_next = [500] * 3
    page(st, iid)
    st.sim.fail_next = []
    assert "page_try" in st.svc.db["invoices"][iid] and not st.sim.sessions
    st.clock.advance(hours=30)
    cs = st.ok(page(st, iid))["checkout"]
    assert list(st.sim.sessions) == [cs["session_id"]] and parse_iso(cs["expires_at"]) > st.clock.now()


def test_a_page_answer_with_another_id_or_without_the_payment_changes_no_record(st):  # noqa: F811
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    st.clock.advance(hours=25)
    before = dict(st.svc.db["stripe_sessions"][sid])
    for change in ({"id": "cs_test_other", "status": "expired"}, {"status": "complete", "payment_intent": None}):
        bend(st, "/v1/checkout/sessions/", lambda d: (200, {**d, **change}))
        assert st.post(f"/fin/v1/invoices/{iid}/audit-status", {}, caller="audit_desk").status_code == 503
        assert st.svc.db["stripe_sessions"][sid] == before


def test_an_answer_about_another_page_is_no_answer(st):  # noqa: F811
    """The adapter compares the id already; asked here without it."""
    iid = issued(st)
    pay_page(st, iid)
    st.clock.advance(hours=25)
    port = st.svc.ports.stripe_in
    real = port.session
    port.session = lambda sid: dataclasses.replace(real(sid), session_id="cs_test_other", status="expired")
    assert st.post(f"/fin/v1/invoices/{iid}/audit-status", {}, caller="audit_desk").status_code == 503


def test_a_page_only_stripe_can_judge_is_never_shown_as_none(st):  # noqa: F811
    from errors import Unavailable
    iid = issued(st)
    pay_page(st, iid)
    st.clock.advance(hours=25)
    with pytest.raises(Unavailable):
        st.svc._desk_view(iid)


def test_no_page_for_an_invoice_that_is_not_in_the_books(st):  # noqa: F811
    iid = issued(st)
    correct(st, next(e for e in st.svc.entries if e["memo_code"] == "F11")["entry_id"])
    assert st.svc._page_refusal(iid) and page(st, iid, andre=ANDRE_TOKEN).status_code == 409


def test_no_draft_is_called_missing_while_finance_stops(st, monkeypatch):  # noqa: F811
    draft(st, body())
    with monkeypatch.context() as m:
        m.setattr(type(st.svc), "closed", property(lambda _: True))
        from errors import Unavailable
        with pytest.raises(Unavailable):
            st.svc.desk_draft_lookup("never-asked")


# ------------------------------------------------------------------------------- when nothing can move any more

def test_a_payment_of_a_kind_we_do_not_know_waits_as_long_as_a_card(st):  # noqa: F811
    e = entry("F13", "receipt", "F13|p", a1060=750, a1100=-750)
    assert [st.svc._days_open(e, {"method": m}) for m in ("stripe_ach", "stripe_card", "stripe_other")] == [70, 540, 540]


def test_nothing_ever_paid_waits_from_the_last_of_draft_and_approval(st):  # noqa: F811
    inv = draft(st, body())["invoice"]
    drafted = st.clock.now().date()
    assert (st.svc._settled_after(inv["invoice_id"]) - drafted).days == 70
    st.clock.advance(days=10)
    issue(st, inv)
    assert (st.svc._settled_after(inv["invoice_id"]) - drafted).days == 80


def test_the_longest_wait_of_all_movements_counts(st):  # noqa: F811
    iid, _, pi = paid(st)
    alone = st.svc._settled_after(iid)
    st.sim.refund(pi, 10000)
    refunded_event(st, pi)
    assert st.svc._settled_after(iid) == alone and (alone - st.clock.now().date()).days >= 539


# ------------------------------------------------------------------------------- Andre's hand, holds, corrections

@pytest.mark.parametrize("entity, status_", [("zbc", "matched"), ("zbm", "stripe_payout")])
def test_settle_refuses_what_is_no_clients_payment_to_zbm(st, entity, status_):  # noqa: F811
    _, rct = wired(st)
    st.svc.db["receipts"][rct] = {**receipt(st), "entity": entity, "status": status_}
    n = len(st.svc.entries)
    assert settle(st, rct, "out", "1.00", bank=BANK).status_code == 409 and len(st.svc.entries) == n


def test_the_invoice_follows_andres_entry_and_his_correction_at_once(st):  # noqa: F811
    iid, rct = wired(st)

    def now():
        return st.svc.db["invoices"][iid]["status"]
    out = st.ok(settle(st, rct, "out", PRICE, bank=BANK), 201)["entry_id"]
    assert now() == "issued"
    correct(st, out)
    assert now() == "paid"
    correct(st, receipt(st)["entry_id"])
    assert now() == "issued"


def test_the_invoice_follows_a_corrected_loss_at_once(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    assert st.svc.db["invoices"][iid]["status"] == "issued"
    for memo in ("F7l", "F7"):
        correct(st, next(e for e in st.svc.entries if e["memo_code"] == memo and e["idempotency_key"][:4] != "F7f|")["entry_id"])
    assert st.svc.db["invoices"][iid]["status"] == "paid"


def test_settle_looks_at_stripe_once_more_and_books_what_else_was_missing(st):  # noqa: F811
    _, _, pi = paid(st)
    a, b = (st.sim.refunds[st.sim.refund(pi, n)]["_out"]["id"] for n in (10000, 20000))
    st.ok(settle(st, receipt(st)["receipt_id"], "out", "100.00", txn=a), 201)
    assert st.svc._movement(b) is not None and str(st.svc.bal("1060", entity="zbm")) == f"{st.sim.balance_cents() / 100:.2f}"


@pytest.mark.parametrize("how", ["bank", "hand"])
def test_held_money_that_leaves_is_said_loudly_and_its_release_opens_the_invoice(st, how):  # noqa: F811
    iid = issued(st)
    st.f["compliance"].activations = REFUSE
    st.receive("zbm", "1010", PRICE, iid)
    rct = receipt(st)["receipt_id"]
    hold = st.svc.db["invoices"][iid]["held_compliance"]
    n = len(st.ledger.events)
    back = st.ok(bank_return(st, rct, {"andre": ANDRE_TOKEN}))["entry_id"] if how == "bank" else \
        st.ok(settle(st, rct, "out", PRICE, bank=BANK), 201)["entry_id"]
    assert st.svc.db["breaks"][hold["break_id"]]["severity"] == "high"
    assert "compliance_hold_refunded" in [e["event_type"] for e in st.ledger.events[n:]]
    st.f["compliance"].activations = ALLOW
    st.ok(st.post(f"/fin/v1/invoices/{iid}/compliance-hold/release", {"request_id": rid(), "basis": "refund", "entry_id": back},
                  andre=ANDRE_TOKEN))
    assert st.svc.db["invoices"][iid]["status"] == "issued"


def test_only_an_entry_by_which_this_money_left_us_releases_its_hold(st):  # noqa: F811
    _, rct = wired(st)
    out = st.ok(settle(st, rct, "out", "10.00", bank=BANK), 201)["entry_id"]
    back = st.ok(settle(st, rct, "in", "10.00", bank="c" * 64), 201)["entry_id"]
    st.receive("zbm", "1010", "5.00")
    other = receipt(st, 1)["receipt_id"]
    theirs = st.ok(settle(st, other, "out", "5.00", bank="d" * 64), 201)["entry_id"]
    for basis in ("refund", "ofac_rejected_return"):
        said = [st.svc._gave_back(st.svc.entries_by_id[x], receipt(st), basis) for x in (out, back, theirs)]
        assert said == [True, False, False]


def test_held_unapplied_money_is_not_released_by_the_way_out_of_another_payment(st):  # noqa: F811
    iid = issued(st)
    st.f["compliance"].activations = REFUSE
    st.receive("zbm", "1010", "700.00", iid)
    st.receive("zbm", "1010", "700.00", iid)
    mine, theirs = (receipt(st, n)["receipt_id"] for n in (0, 1))
    out = {r: st.ok(settle(st, r, "out", "700.00", bank=b * 64), 201)["entry_id"] for r, b in ((mine, "c"), (theirs, "d"))}
    st.f["compliance"].activations = ALLOW

    def release(eid):
        return st.post(f"/fin/v1/receipts/{mine}/compliance-hold/release", {"request_id": rid(), "basis": "refund", "entry_id": eid},
                       andre=ANDRE_TOKEN).status_code
    assert (release(out[theirs]), release(out[mine])) == (409, 200)


def test_a_held_invoice_is_not_released_by_the_way_out_of_another_payment(st):  # noqa: F811
    iid = issued(st)
    st.f["compliance"].activations = REFUSE
    st.receive("zbm", "1010", PRICE, iid)
    st.receive("zbm", "1010", PRICE)
    out = [st.ok(settle(st, receipt(st, n)["receipt_id"], "out", PRICE, bank=b * 64), 201)["entry_id"] for n, b in ((0, "c"), (1, "d"))]
    st.f["compliance"].activations = ALLOW

    def release(eid):
        return st.post(f"/fin/v1/invoices/{iid}/compliance-hold/release", {"request_id": rid(), "basis": "refund", "entry_id": eid},
                       andre=ANDRE_TOKEN).status_code
    assert (release(out[1]), release(out[0])) == (409, 200)


def test_money_released_by_an_allow_pays_its_invoice_at_once(st):  # noqa: F811
    iid = issued(st)
    st.f["compliance"].activations = REFUSE
    st.receive("zbm", "1010", PRICE, iid)
    hold = st.svc.db["invoices"][iid]["held_compliance"]
    st.f["compliance"].activations = ALLOW
    st.ok(st.post(f"/fin/v1/invoices/{iid}/compliance-hold/release", {"request_id": rid(), "basis": "compliance_allow"},
                  andre=ANDRE_TOKEN))
    assert hold and st.svc.db["invoices"][iid]["status"] == "paid"
    is_ok(st, iid)


def test_unapplied_money_released_by_an_allow_pays_its_invoice_at_once(st):  # noqa: F811
    inv = draft(st, body())["invoice"]
    st.f["compliance"].activations = REFUSE
    st.receive("zbm", "1010", PRICE, inv["invoice_id"])                         # before the approval
    rc = receipt(st)
    st.f["compliance"].activations = ALLOW
    issue(st, inv)
    assert rc["held_compliance"] and st.svc.db["invoices"][inv["invoice_id"]]["status"] == "issued"
    st.ok(st.post(f"/fin/v1/receipts/{rc['receipt_id']}/compliance-hold/release", {
        "request_id": rid(), "basis": "compliance_allow"}, andre=ANDRE_TOKEN))
    assert st.svc.db["invoices"][inv["invoice_id"]]["status"] == "paid"
    is_ok(st, inv["invoice_id"])


def test_held_money_is_found_by_the_invoice_its_hold_names(st):  # noqa: F811
    iid = issued(st)
    st.f["compliance"].activations = REFUSE
    st.receive("zbm", "1010", "700.00", iid)
    rc = receipt(st)
    assert rc["held_compliance"]["attributed_invoice_id"] == iid
    st.svc.db["receipts"][rc["receipt_id"]] = {**rc, "reference_token": None}
    assert is_not_ok(st, iid)["held"] is True
