"""A media buy is cancelled only when the client has no page any more on which it can be paid, and nothing of a payment made there is here or can come
(red team runner46, R46-REV-1: a cancel during a bank debit let the same work be charged twice). Real adapter, simulated Stripe, real books."""

import threading

import pytest

from helpers import ANDRE_TOKEN, rid
from ports import StripePayment, StripeSession
from test_media_billing import buy_body
from test_stripe_incoming import checkout, issue, keys, make, sent  # noqa: F401  (keys: a fixture)


@pytest.fixture
def st(keys):  # noqa: F811
    return make(keys)


def a_buy(hr):
    """-> (buy, invoice), and the client has a page."""
    got = hr.ok(hr.post("/fin/v1/media-buys", buy_body(), andre=ANDRE_TOKEN), 201)
    issue(hr, got["invoice"])
    return got["media_buy"]["buy_id"], got["invoice"]["invoice_id"]


def page(hr, invoice):
    return hr.ok(checkout(hr, invoice))["checkout"]["session_id"]


def cancel(hr, buy, request=None):
    return hr.post(f"/fin/v1/media-buys/{buy}/cancel", {"request_id": request or rid()}, andre=ANDRE_TOKEN)


def stands(hr, buy, invoice):
    return hr.svc.db["media_buys"][buy]["status"], hr.svc.db["invoices"][invoice]["status"]


def refused(hr, buy, invoice, words, code=409):
    """Nothing is cancelled, and nothing is posted."""
    entries = len(hr.svc.entries)
    r = cancel(hr, buy)
    assert r.status_code == code and words in r.text and "Nothing was cancelled" in r.text, r.text
    assert (stands(hr, buy, invoice), len(hr.svc.entries)) == (("awaiting_payment", "issued"), entries)


def cancelled(hr, buy, invoice, request=None):
    out = hr.ok(cancel(hr, buy, request))
    assert stands(hr, buy, invoice) == ("cancelled", "void")
    return out


def tells(hr, session, typ="checkout.session.completed"):
    sent(hr, typ, {"id": session, "object": "checkout.session"})


def test_a_page_that_is_open_and_then_ends(st):
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    refused(st, buy, invoice, "can still pay this buy, on a page that is open until " + st.svc.db["stripe_sessions"][s]["expires_at"])
    st.sim.sessions[s]["status"] = "expired"  # and no event of it ever arrives: Stripe itself is asked
    cancelled(st, buy, invoice)
    assert st.svc.db["stripe_sessions"][s]["status"] == "expired"


@pytest.mark.parametrize("heard", [True, False])
def test_a_debit_under_way_that_bounces(st, heard):
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    pi = st.sim.pay(s, settle=False)
    if heard:
        tells(st, s)
    refused(st, buy, invoice, "under way at Stripe")
    st.sim.pis[pi]["status"] = "requires_payment_method"
    st.sim.charges[st.sim.pis[pi]["latest_charge"]]["status"] = "failed"
    cancelled(st, buy, invoice)
    assert st.svc.db["stripe_sessions"][s]["status"] == "payment_failed"


def test_a_debit_that_has_arrived(st):
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    pi = st.sim.pay(s)
    refused(st, buy, invoice, "give all of it back there")  # Finance has not heard it
    tells(st, s)
    r = cancel(st, buy)
    assert r.status_code == 409 and "media buy is prepaid" in r.text
    # given back in full: first at Stripe alone, then in the books too
    st.sim.refund(pi, 100)
    sent(st, "charge.refunded", {"id": st.sim.pis[pi]["latest_charge"], "object": "charge", "payment_intent": pi})
    assert cancel(st, buy).status_code == 409
    st.sim.refund(pi)
    assert cancel(st, buy).status_code == 409
    sent(st, "charge.refunded", {"id": st.sim.pis[pi]["latest_charge"], "object": "charge", "payment_intent": pi})
    cancelled(st, buy, invoice)


def test_paid_and_disputed_and_finance_has_heard_neither(st):
    """Whoever gives back what the client's bank is taking back loses it twice: he is sent to look first."""
    buy, invoice = a_buy(st)
    st.sim.dispute(st.sim.pay(page(st, invoice)))
    text = cancel(st, buy).json()["detail"]
    refused(st, buy, invoice, "if it is disputed, give nothing back and wait until the dispute has ended")
    assert text.index("if it is disputed, give nothing back") < text.index("give all of it back")


def test_a_part_given_back_is_not_enough(st):
    buy, invoice = a_buy(st)
    st.sim.refund(st.sim.pay(page(st, invoice)), 100)
    refused(st, buy, invoice, "give all of it back there")


def test_given_back_before_finance_has_heard_of_either(st):
    buy, invoice = a_buy(st)
    pi = st.sim.pay(page(st, invoice))
    st.sim.refund(pi)
    refused(st, buy, invoice, "Finance has not booked that yet")


def test_a_dispute_that_was_lost(st):
    """The buy waits for its payment again, and the money is gone for good: there is a way to cancel."""
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    pi = st.sim.pay(s)
    tells(st, s)
    du = st.sim.dispute(pi)
    sent(st, "charge.dispute.created", {"id": du, "object": "dispute"})
    assert cancel(st, buy).status_code == 409
    st.sim.close_dispute(du, won=False)
    sent(st, "charge.dispute.closed", {"id": du, "object": "dispute"})
    assert stands(st, buy, invoice) == ("awaiting_payment", "issued")
    cancelled(st, buy, invoice)


def test_two_pages_the_first_bounced_and_the_second_is_open(st):
    buy, invoice = a_buy(st)
    first = page(st, invoice)
    pi = st.sim.pay(first, settle=False)
    tells(st, first)
    st.sim.pis[pi]["status"] = "requires_payment_method"
    second = page(st, invoice)
    assert first != second
    refused(st, buy, invoice, "can still pay this buy")
    st.sim.sessions[second]["status"] = "expired"
    cancelled(st, buy, invoice)


@pytest.mark.parametrize("what", ["session", "payment"])
def test_stripe_gives_no_answer(st, what, monkeypatch):
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    pi = st.sim.pay(s, settle=False)
    st.sim.pis[pi]["status"] = "requires_payment_method"
    port = st.svc.ports.stripe_in
    form = {"session": StripeSession, "payment": StripePayment}[what]
    for answer in (form(False), form(True, found=False)):
        with monkeypatch.context() as m:
            m.setattr(port, what, lambda *_: answer)
            refused(st, buy, invoice, "Stripe did not say", 503)
    cancelled(st, buy, invoice)


def test_a_bank_line_arrives_while_stripe_is_asked(st, monkeypatch):
    """Everything is read again under the lock before anything is written."""
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    st.sim.sessions[s]["status"] = "expired"
    port = st.svc.ports.stripe_in
    real = port.session

    def paid_meanwhile(sid):
        st.svc.db["media_buys"][buy] = {**st.svc.db["media_buys"][buy], "status": "prepaid"}
        return real(sid)
    monkeypatch.setattr(port, "session", paid_meanwhile)
    r = cancel(st, buy)
    assert r.status_code == 409 and "media buy is prepaid" in r.text
    assert st.svc.db["invoices"][invoice]["status"] == "issued"


def test_a_page_changes_while_stripe_is_asked(st, monkeypatch):
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    st.sim.sessions[s]["status"] = "expired"
    port = st.svc.ports.stripe_in
    real = port.session

    def changed(sid):
        st.svc.db["stripe_sessions"][s] = {**st.svc.db["stripe_sessions"][s], "status": "complete"}
        return real(sid)
    with monkeypatch.context() as m:
        m.setattr(port, "session", changed)
        r = cancel(st, buy)
    assert r.status_code == 409 and "changed meanwhile; nothing was cancelled" in r.text
    cancelled(st, buy, invoice)


def test_a_page_that_finance_has_noted_as_ended_is_not_asked_for(st, monkeypatch):
    for ended in ("expired", "payment_failed"):
        buy, invoice = a_buy(st)
        s = page(st, invoice)
        st.svc.db["stripe_sessions"][s] = {**st.svc.db["stripe_sessions"][s], "status": ended}
        with monkeypatch.context() as m:
            m.setattr(st.svc.ports.stripe_in, "session", lambda *_: StripeSession(False))
            cancelled(st, buy, invoice)


def test_stripe_is_not_asked_under_the_lock_and_no_page_is_made_meanwhile(st, monkeypatch):
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    st.sim.sessions[s]["status"] = "expired"
    port, seen = st.svc.ports.stripe_in, []
    real = port.session

    def asked(sid):
        def other():
            seen.append((st.svc.lock.acquire(timeout=5), st.svc._stripe_lock().acquire(blocking=False)))
            st.svc.lock.release()
        t = threading.Thread(target=other)
        t.start()
        t.join()
        return real(sid)
    monkeypatch.setattr(port, "session", asked)
    cancelled(st, buy, invoice)
    assert seen == [(True, False)]


def test_the_answer_was_lost_and_the_same_command_again(st):
    buy, invoice = a_buy(st)
    s = page(st, invoice)
    request = rid()
    assert cancel(st, buy, request).status_code == 409  # refused: the same number may be used again
    st.sim.sessions[s]["status"] = "expired"
    first = cancelled(st, buy, invoice, request)
    entries = len(st.svc.entries)
    st.sim.sessions[s]["status"] = "open"  # not asked any more
    assert st.ok(cancel(st, buy, request)) == first
    assert len(st.svc.entries) == entries
