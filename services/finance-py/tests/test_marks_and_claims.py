"""Red team wave 2, K3: a verified event is a claim. Only an answer whose first question came after it and that satisfies
it ends it; while it stands there is no yes; it ends by itself or reaches Andre. Stripe's answers must also agree with
themselves and with the payment that was booked."""

from __future__ import annotations

import threading

import httpx
import pytest

from helpers import ANDRE_TOKEN, rid
from stripe_sim import SimStripe
from test_audit_desk_requests import issued, pay_page
from test_audit_desk_status import completed, dispute_event, paid, status
from test_money_ways_out import settle
from test_redteam_round2 import CENTS, bend, charge, durable, is_not_ok, is_ok, page, refund_said, signed
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys, paid_rr, send  # noqa: F401  (keys: a fixture)


def job(hr):
    return hr.ok(hr.post("/fin/v1/jobs/stripe-sessions/run", {"request_id": rid()}, caller="scheduler"))["summary"]


def mark_breaks(hr, state="open"):
    return [b for b in hr.svc.db["breaks"].values() if b["leg"] == "stripe_event_unread" and b["status"] == state]


def end(hr, b, **over):
    return hr.post(f"/fin/v1/breaks/{b['break_id']}/resolution", {
        "request_id": rid(), "explanation_code": "unknown", "reason": "looked at it in the Dashboard: nothing moved", **over},
        andre=ANDRE_TOKEN)


# ------------------------------------------------------------------------------- news while Stripe is being asked (P4)

def news_during(hr, iid, nth, happens):
    """``happens()`` takes place at Stripe right after the answer to the nth question of the status, and its event is
    verified before the next one. Returns the status and the event's own answer."""
    real, n, got = SimStripe.handle, [0], []

    def handle(request):
        answer = real(hr.sim, request)
        n[0] += 1
        if n[0] == nth:
            deliver = happens()
            t = threading.Thread(target=lambda: got.append(deliver().status_code))
            before = len(hr.svc._marks())
            t.start()
            while len(hr.svc._marks()) == before:
                pass
            got.append(t)
        return answer
    hr.svc.ports.stripe_in._transport = httpx.MockTransport(handle)
    s = status(hr, iid)
    if n[0] >= nth:
        next(x for x in got if isinstance(x, threading.Thread)).join(30)
    bend(hr, None, None)
    return s, n[0], [x for x in got if isinstance(x, int)]


@pytest.mark.parametrize("nth", [1, 2, 3])
@pytest.mark.parametrize("what", ["refund", "dispute", "debit"])
def test_an_event_verified_during_the_status_is_never_a_yes(st, what, nth):  # noqa: F811
    iid, _, pi = paid(st, "us_bank_account" if what == "debit" else "card")

    def happens():
        if what == "refund":
            st.sim.refund(pi)
            return signed(st, "charge.refunded", refund_said(st, pi))
        if what == "debit":
            st.sim.fail_after_success(pi)
            return signed(st, "charge.failed", refund_said(st, pi))
        return signed(st, "charge.dispute.created", {"id": st.sim.dispute(pi), "object": "dispute", "payment_intent": pi,
                                                     "amount": CENTS})
    s, asked, codes = news_during(st, iid, nth, happens)
    assert asked >= 3 and s["deliver_ok"] is False, s
    assert codes == [200]
    is_not_ok(st, iid, "disputed" if what == "dispute" else "gone")
    assert not st.svc._marks()


@pytest.mark.parametrize("nth", [1, 2, 3])
def test_an_event_that_claims_nothing_is_not_ended_by_an_answer_from_before_it(st, nth):  # noqa: F811
    """Only its number says that it is newer than what the status has read."""
    iid, _, pi = paid(st)

    def happens():
        return signed(st, "refund.created", {"id": st.sim.refund(pi), "object": "refund", "payment_intent": pi})
    s, asked, codes = news_during(st, iid, nth, happens)
    assert asked >= 3 and s["deliver_ok"] is False and codes == [200], s
    is_not_ok(st, iid, "gone")


def test_news_that_comes_after_the_last_question_is_seen_by_the_answer(st, monkeypatch):  # noqa: F811
    iid, _, pi = paid(st)
    real = st.svc._unclear_breaks

    def late(*a):
        st.sim.refund(pi)
        st.sim.fail_next = [500]
        assert send(st, "charge.refunded", refund_said(st, pi)).status_code == 503
        return real(*a)
    monkeypatch.setattr(st.svc, "_unclear_breaks", late)
    s = status(st, iid)
    assert s["deliver_ok"] is False and s["why"] == ["EVENT_NOT_CONFIRMED"], s


@pytest.mark.parametrize("nth", [1, 2, 3, 4])
def test_a_closed_inquiry_that_becomes_a_dispute_during_the_status(st, nth):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, fee=0)
    st.sim.disputes[du].update(status="warning_closed")
    for t in st.sim.disputes[du]["_txns"]:
        st.sim.txns.pop(t)
    st.sim.disputes[du]["_txns"] = []
    st.ok(dispute_event(st, "closed", du, pi))
    is_ok(st, iid)

    def happens():
        st.sim.disputes[du].update(status="needs_response", _txns=[st.sim._txn(-CENTS, 1500, du, "adjustment")])
        return signed(st, "charge.dispute.funds_withdrawn", {"id": du, "object": "dispute", "payment_intent": pi,
                                                             "amount": CENTS})
    s, asked, codes = news_during(st, iid, nth, happens)
    assert asked >= 4 and s["deliver_ok"] is False and codes == [200], s
    is_not_ok(st, iid, "disputed")


def test_the_mark_survives_a_restart_and_an_answer_from_before_it_does_not_end_it(tmp_path, keys):  # noqa: F811
    hr = durable(tmp_path, keys)
    iid = issued(hr)
    cs = pay_page(hr, iid)["checkout"]
    pi = hr.sim.pay(cs["session_id"], method="card")
    completed(hr, cs)
    hr.sim.refund(pi, 100)
    hr.sim.fail_next = [500]
    assert send(hr, "charge.refunded", refund_said(hr, pi)).status_code == 503
    hr.svc.close()
    again = durable(tmp_path, keys, hr)
    assert [v["claim"] for v in again.svc._marks().values()] == [{"refunded": 100}]
    bend(again, "/v1/", lambda d: (500, {}))
    is_not_ok(again, iid, "unclear")
    bend(again, None, None)
    assert is_not_ok(again, iid, "part")["refunded"] == "1.00"
    assert not again.svc._marks()
    again.svc.close()
    third = durable(tmp_path, keys, again)
    assert not third.svc._marks()
    third.svc.close()


# ------------------------------------------------------------------------------- the claim that is not satisfied

def stale(hr, pi):
    """Stripe's reads of this payment stay as they were before the refund."""
    ch = charge(hr, pi)
    said = {"id": ch["id"], "object": "charge", "payment_intent": pi, "amount_refunded": CENTS}
    return signed(hr, "charge.refunded", said)


def test_a_claim_stripe_never_confirms_stays_a_no_and_reaches_andre(st):  # noqa: F811
    iid, _, pi = paid(st)
    deliver = stale(st, pi)
    assert deliver().status_code == 503
    for _ in range(3):
        assert is_not_ok(st, iid, "unclear")["stripe"] == "ok"                  # a good answer, but not the event's word
    job(st)
    assert not mark_breaks(st)                                                  # Stripe has an hour
    st.clock.advance(minutes=61)
    job(st)
    job(st)
    b, = mark_breaks(st)
    assert "charge.refunded" in b["note"] and str(CENTS) in b["note"] and "refunded 0.00" in b["note"] and b["event_id"] in b["note"]
    is_not_ok(st, iid, "unclear")
    shown = next(x for x in st.ok(st.get("/fin/v1/breaks"))["breaks"] if x["break_id"] == b["break_id"])
    assert "note" not in shown and "event_id" not in shown                      # what Stripe said is Andre's to read
    for bad in ({"reason": None}, {"reason": "ok"}, {"reason": " " * 20}, {"explanation_code": "rail_return"},
                {"entry_id": "je-1"}):
        assert end(st, b, **bad).status_code == 422, bad
    is_not_ok(st, iid)
    st.ok(end(st, b))
    is_ok(st, iid)
    assert st.ok(deliver())["status"] == "duplicate"                            # Stripe sends it once more
    is_ok(st, iid)
    assert b["break_id"] in {x["break_id"] for x in mark_breaks(st, "resolved")}


def test_a_claim_stripe_confirms_late_closes_its_break_by_itself(st):  # noqa: F811
    iid, _, pi = paid(st)
    assert stale(st, pi)().status_code == 503
    st.clock.advance(hours=2)
    job(st)
    assert len(mark_breaks(st)) == 1
    st.sim.refund(pi)
    job(st)
    assert not mark_breaks(st) and not st.svc._marks()
    is_not_ok(st, iid, "gone")


def test_andres_end_survives_a_restart(tmp_path, keys):  # noqa: F811
    hr = durable(tmp_path, keys)
    iid = issued(hr)
    cs = pay_page(hr, iid)["checkout"]
    pi = hr.sim.pay(cs["session_id"], method="card")
    completed(hr, cs)
    assert stale(hr, pi)().status_code == 503
    hr.clock.advance(hours=2)
    job(hr)
    hr.ok(end(hr, mark_breaks(hr)[0]))
    hr.svc.close()
    again = durable(tmp_path, keys, hr)
    is_ok(again, iid)
    again.svc.close()


def test_an_event_that_names_no_payment_blocks_every_yes_until_it_is_read(st):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.sim.fail_next = [500]
    assert send(st, "charge.dispute.created", {"id": "du_nobody", "object": "dispute"}).status_code == 503
    st.sim.disputes.pop(du)
    charge(st, pi)["disputed"] = False
    st.sim.txns = {k: v for k, v in st.sim.txns.items() if v["source"] != du}
    is_not_ok(st, iid)
    st.clock.advance(hours=2)
    job(st)
    b, = mark_breaks(st)
    is_not_ok(st, iid)
    st.ok(end(st, b))
    is_ok(st, iid)


def test_a_page_event_that_was_not_read_is_read_by_the_status(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.sessions[cs["session_id"]]["status"] = "expired"
    st.sim.fail_next = [500]
    assert send(st, "checkout.session.expired", {"id": cs["session_id"], "object": "checkout.session"}).status_code == 503
    status(st, iid)
    assert not st.svc._marks()
    st.receive("zbm", "1010", "750.00", iid)
    is_ok(st, iid)


def test_the_job_reads_a_page_event_too_and_a_page_that_is_not_ours(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    st.sim.fail_next = [500, 500]
    for sid in (cs["session_id"], "cs_not_ours"):
        assert send(st, "checkout.session.completed", {"id": sid, "object": "checkout.session"}).status_code == 503
    job(st)
    assert not st.svc._marks() and st.svc.db["invoices"][iid]["status"] == "paid"


# ------------------------------------------------------------------------------- P9: a debit that failed

def test_p9_a_failure_event_is_not_used_up_by_an_older_answer(st):  # noqa: F811
    inv, _, pi, _ = paid_rr(st)
    deliver = signed(st, "charge.failed", {"id": charge(st, pi)["id"], "object": "charge", "payment_intent": pi})
    assert deliver().status_code == 503 and st.svc.db["invoices"][inv["invoice_id"]]["status"] == "paid"
    st.sim.fail_after_success(pi)
    job(st)                                                                     # nobody asks about an ordinary invoice
    assert st.svc.db["invoices"][inv["invoice_id"]]["status"] == "issued" and not st.svc._marks()
    st.ok(deliver())


def test_p9_an_earlier_try_that_failed_claims_nothing(st):  # noqa: F811
    iid, _, pi = paid(st)
    st.ok(send(st, "charge.failed", {"id": "ch_earlier", "object": "charge", "payment_intent": pi}))
    st.ok(send(st, "payment_intent.payment_failed", {"id": pi, "object": "payment_intent", "latest_charge": "ch_earlier"}))
    is_ok(st, iid)


# ------------------------------------------------------------------------------- answers that cannot be true

def on_charge(**change):
    return lambda d: (200, {**d, "latest_charge": {**d["latest_charge"], **change}})


ODD = {"other money": lambda d: (200, {**d, "amount_received": 0, "currency": "eur"}),
       "received nothing": lambda d: (200, {**d, "amount_received": 0}),
       "another payment's charge": on_charge(payment_intent="pi_other"), "another charge": on_charge(id="ch_other"),
       "a charge on its way": on_charge(status="pending"), "a state nobody knows": on_charge(status="odd"),
       "canceled": lambda d: (200, {**d, "status": "canceled", "latest_charge": None})}


@pytest.mark.parametrize("name", ODD)
def test_an_answer_that_cannot_be_true_is_neither_a_yes_nor_a_crash(st, name):  # noqa: F811
    iid, _, pi = paid(st)
    entries = len(st.svc.entries)
    bend(st, "/v1/payment_intents/", ODD[name])
    assert is_not_ok(st, iid, "unclear")["stripe"] in ("failed", "disagrees")
    assert send(st, "charge.refunded", refund_said(st, pi)).status_code == 503
    assert len(st.svc.entries) == entries
    bend(st, None, None)
    is_ok(st, iid)


@pytest.mark.parametrize("moved", [0, 100, -1])
def test_a_refund_that_moved_another_amount_is_not_an_answer(st, moved):  # noqa: F811
    iid, _, pi = paid(st)
    row = {"id": "re_1", "object": "refund", "amount": CENTS, "currency": "usd", "status": "succeeded", "payment_intent": pi,
           "balance_transaction": {"id": "txn_r1", "amount": moved, "currency": "usd"}, "failure_balance_transaction": None}
    bend(st, "/v1/refunds", lambda d: (200, {**d, "data": [row]}))
    assert is_not_ok(st, iid, "unclear")["stripe"] == "disagrees"


@pytest.mark.parametrize("outcome", ["lost", "won"])
def test_a_decided_dispute_without_any_movement_is_not_an_answer(st, outcome):  # noqa: F811
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.sim.close_dispute(du, won=outcome == "won")
    bend(st, "/v1/disputes", lambda d: (200, {**d, "data": [{**x, "balance_transactions": []} for x in d["data"]]}
                                        if "data" in d else {**d, "balance_transactions": []}))
    assert dispute_event(st, "closed", du, pi).status_code == 503
    is_not_ok(st, iid)
    bend(st, None, None)
    if outcome == "won":
        is_ok(st, iid)
    else:
        assert is_not_ok(st, iid, "gone")["charged_back"] == "750.00"


def test_a_page_the_client_is_done_with_stays_done(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    completed(st, cs)
    bend(st, "/v1/checkout/sessions/", lambda d: (200, {**d, "status": "expired", "payment_intent": None}))
    assert send(st, "checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"}).status_code == 503
    bend(st, None, None)
    assert is_not_ok(st, iid, "on_its_way")["page"] == "being_paid"
    assert page(st, iid, "audit_desk").status_code == 409
    st.sim.succeed(pi)
    is_ok(st, iid)


def test_a_page_never_lives_longer_here_than_it_was_asked_for(st):  # noqa: F811
    bend(st, "/v1/checkout/sessions", lambda d: (200, {**d, "expires_at": 253402300799}))
    iid = issued(st)
    pay_page(st, iid)
    bend(st, None, None)
    assert status(st, iid)["page"] == "open"
    st.clock.advance(hours=25)
    assert status(st, iid)["page"] == "ended"                                   # and it is closed at Stripe then
    assert {s["status"] for s in st.sim.sessions.values()} == {"expired"}


def test_settle_that_booked_answers_so_whatever_the_second_look_says(st):  # noqa: F811
    iid, _, pi = paid(st)
    re_ = st.sim.refund(pi, 100)
    rct = next(iter(st.svc.db["receipts"]))
    txn = st.sim.refunds[re_]["_out"]["id"]
    bend(st, "/v1/payment_intents/", ODD["canceled"])
    assert settle(st, rct, "out", "1.00", txn=txn).status_code == 201
    is_not_ok(st, iid, "unclear")
    bend(st, None, None)
    assert is_not_ok(st, iid, "part")["here"] == "749.00"


def test_settle_answers_that_it_booked_when_the_ledger_dies_right_after(st, monkeypatch):  # noqa: F811
    from errors import Unavailable
    _, _, pi = paid(st)
    txn = st.sim.refunds[st.sim.refund(pi, 100)]["_out"]["id"]

    def dead(*_a, **_k):
        raise Unavailable("the ledger is down")
    monkeypatch.setattr(st.svc, "_ask_payment", dead)
    assert settle(st, next(iter(st.svc.db["receipts"])), "out", "1.00", txn=txn).status_code == 201


# ------------------------------------------------------------------------------- P27, P28, P30, P33, P39

def failed_tries(hr, iid, n):
    for _ in range(n):
        cs = pay_page(hr, iid)["checkout"]
        pi = hr.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
        completed(hr, cs)
        hr.sim.pis[pi]["status"] = "requires_payment_method"
        charge(hr, pi)["status"] = "failed"
        hr.ok(send(hr, "checkout.session.async_payment_failed", {"id": cs["session_id"], "object": "checkout.session"}))
    return pi


def test_p27_debits_that_failed_for_good_are_not_asked_again(st):  # noqa: F811
    iid = issued(st)
    pi = failed_tries(st, iid, 4)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    n = len(st.sim.requests)
    is_ok(st, iid)
    assert len(st.sim.requests) - n == 3                                        # the one payment, its refunds, its disputes
    st.sim.fail_next = [500]
    assert send(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}).status_code == 503
    n = len(st.sim.requests)
    status(st, iid)
    assert any(pi in r["path"] for r in st.sim.requests[n:])                    # an event names it: asked again


@pytest.mark.parametrize("end", ["paid", "open", "lost", "won", "refunded"])
def test_p28_a_question_that_learns_nothing_writes_nothing(st, end):  # noqa: F811
    iid, _, pi = paid(st)
    if end == "refunded":
        st.sim.refund(pi, 100)
    elif end != "paid":
        du = st.sim.dispute(pi)
        st.ok(dispute_event(st, "created", du, pi))
        if end != "open":
            st.sim.close_dispute(du, won=end == "won")
    def ask():
        return {k: v for k, v in status(st, iid).items() if k != "asked_at"}
    first = ask()
    lines, events = len(st.svc.log), len(st.ledger.events)
    assert [ask() for _ in range(3)] == [first] * 3 and len(st.svc.log) == lines and len(st.ledger.events) == events


def unclear(hr, cause, state="open"):
    return [b for b in hr.svc.db["breaks"].values()
            if b["leg"] == "invoice_unclear" and b["cause"] == cause and b["status"] == state]


def test_p30_silence_never_closes_a_break(st):  # noqa: F811
    iid, _, pi = paid(st)
    charge(st, pi)["disputed"] = True                                           # ... and Stripe lists no dispute
    assert is_not_ok(st, iid)["why"] == ["STRIPE_DISAGREES"] and len(unclear(st, "STRIPE_DISAGREES")) == 1
    st.sim.fail_next = [500]
    assert is_not_ok(st, iid, "unclear")["why"] == ["STRIPE_NOT_READABLE"]
    assert len(unclear(st, "STRIPE_DISAGREES")) == 1
    charge(st, pi)["disputed"] = False
    is_ok(st, iid)
    assert not unclear(st, "STRIPE_DISAGREES")


def test_p39_a_no_that_lasts_a_day_is_a_break(st):  # noqa: F811
    iid, _, pi = paid(st, "us_bank_account")
    bend(st, "/v1/", lambda d: (500, {}))
    for hours in (0, 12, 11):
        st.clock.advance(hours=hours)
        assert is_not_ok(st, iid, "unclear")["why"] == ["STRIPE_NOT_READABLE"]
    assert not unclear(st, "STRIPE_NOT_READABLE")
    st.clock.advance(hours=1)
    is_not_ok(st, iid)
    assert len(unclear(st, "STRIPE_NOT_READABLE")) == 1
    bend(st, None, None)
    is_ok(st, iid)
    assert not unclear(st, "STRIPE_NOT_READABLE")
    assert "no_since" not in st.ok(st.get(f"/fin/v1/invoices/{iid}", caller="onboarding"))


def test_p39_a_pending_refund_says_so(st):  # noqa: F811
    iid, _, pi = paid(st, "us_bank_account")
    re_ = st.sim.refund(pi)
    st.sim.refunds[re_].update(status="pending", _out=None)
    charge(st, pi)["amount_refunded"] = 0
    assert is_not_ok(st, iid, "here")["why"] == ["REFUND_PENDING"]
    st.clock.advance(hours=25)
    is_not_ok(st, iid)
    assert len(unclear(st, "REFUND_PENDING")) == 1


@pytest.mark.parametrize("cut", ["half", "empty", "no id", "no address"])
def test_p33_a_page_answer_nobody_can_read_is_not_a_refusal(st, cut):  # noqa: F811
    iid = issued(st)
    real = SimStripe.handle

    def handle(request):
        r = real(st.sim, request)
        if request.method == "POST":
            doc = r.json()
            body = {"half": r.content[:80], "empty": b""}.get(cut)
            return httpx.Response(200, content=body) if body is not None else httpx.Response(
                200, json={k: v for k, v in doc.items() if k != {"no id": "id", "no address": "url"}[cut]})
        return r
    st.svc.ports.stripe_in._transport = httpx.MockTransport(handle)
    assert page(st, iid).status_code == 409 and len(st.sim.sessions) == 1
    inv = st.svc.db["invoices"][iid]
    assert st.post(f"/fin/v1/invoices/{iid}/void", {"request_id": rid(), "content_sha256": inv["content_sha256"],
                                                    "reason": "client_cancelled"}, andre=ANDRE_TOKEN).status_code == 409
    bend(st, None, None)
    st.ok(page(st, iid))
    assert len(st.sim.sessions) == 1                                            # the page that was made, not a second one


@pytest.mark.parametrize("typ", ["charge.refunded", "refund.created", "charge.failed"])
def test_an_event_that_names_only_our_charge_is_about_its_payment(st, typ):  # noqa: F811
    """It was taken for an event about nobody and used up."""
    inv, _, pi, _ = paid_rr(st)
    ch = charge(st, pi)["id"]
    if typ == "charge.failed":
        st.sim.fail_after_success(pi)
        obj = {"id": ch, "object": "charge"}
    else:
        re_ = st.sim.refund(pi)
        obj = {"id": ch, "object": "charge", "amount_refunded": 120000} if typ == "charge.refunded" else \
            {"id": re_, "object": "refund", "charge": ch}
    st.ok(send(st, typ, obj))
    assert st.svc.db["invoices"][inv["invoice_id"]]["status"] == "issued"
    st.ok(send(st, typ.replace("charge.failed", "charge.refunded"), {"id": "ch_nobody", "object": "charge"}))
