"""P47: an order that is over takes no money any more. ``stripe-checkout/close`` closes the pages of one invoice at Stripe and
says what Stripe says of them now: it never voids, refunds, or answers from what was asked."""

from __future__ import annotations

import httpx
import pytest

from helpers import ANDRE_TOKEN, rid
from ports import SowPrice
from stripe_sim import SimStripe
from test_audit_desk_requests import ACC, issued, pay_page
from test_audit_desk_status import completed, paid, status
from test_one_register import feed
from test_redteam_round2 import PRICE, bend, durable, is_ok, page
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys  # noqa: F401  (a fixture)
from test_whose_payment import two


def close(hr, iid, request_id=None, caller="audit_desk"):
    return hr.post(f"/fin/v1/invoices/{iid}/stripe-checkout/close", {"request_id": request_id or rid()}, caller=caller)


def closed(hr, iid, request_id=None):
    r = hr.ok(close(hr, iid, request_id))
    assert set(r) == {"request_id", "invoice_id", "pages"} and r["invoice_id"] == iid
    return r["pages"]


def states(hr):
    return sorted(s["status"] for s in hr.sim.sessions.values())


def test_the_open_page_is_closed_at_stripe_and_nothing_else_happens(st):  # noqa: F811
    iid, entries = issued(st), len(st.svc.entries)
    assert closed(st, iid) == "closed"                                          # there was none
    pay_page(st, iid)
    asked = rid()
    assert closed(st, iid, asked) == "closed" and states(st) == ["expired"]
    assert status(st, iid)["page"] == "ended" and st.svc.db["invoices"][iid]["status"] == "issued"
    pay_page(st, iid)
    assert closed(st, iid, asked) == "closed" and states(st) == ["expired", "expired"]      # the same id: what is open now
    assert len(st.svc.entries) == entries


def test_only_the_pages_of_this_invoice(st):  # noqa: F811
    a, b, _, cb = two(st)
    assert closed(st, a) == "closed"
    assert st.sim.sessions[cb["session_id"]]["status"] == "open" and status(st, b)["page"] == "open"
    asked = rid()
    closed(st, a, asked)
    assert close(st, b, asked).status_code == 409                               # one id never means two invoices


def test_only_the_desk_and_only_its_own_invoice(st):  # noqa: F811
    iid = issued(st)
    for who in ("onboarding", "scheduler", "seo_02", "rail_gateway"):
        assert close(st, iid, caller=who).status_code == 403
    st.svc.db["invoices"][iid]["drafted_by"] = "onboarding"
    assert close(st, iid).status_code == close(st, "no-such-invoice").status_code == 404


@pytest.mark.parametrize("how", ["event came", "event lost"])
def test_he_had_paid(st, how):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    if how == "event came":
        completed(st, cs)
    assert closed(st, iid) == "paid"
    is_ok(st, iid)


def test_a_bank_debit_is_on_its_way_then_arrives_or_fails(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    for _ in range(2):
        assert closed(st, iid) == "being_paid"
    st.sim.pis[pi]["status"] = "requires_payment_method"
    st.sim.charges[st.sim.pis[pi]["latest_charge"]]["status"] = "failed"
    assert closed(st, iid) == "closed"
    st.sim.succeed(pi)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    assert closed(st, iid) == "being_paid"
    st.sim.succeed(pi)
    assert closed(st, iid) == "paid"


@pytest.mark.parametrize("answer", ["500", "404", "still open", "another page", "cut"])
def test_not_sure_is_503_and_never_closed(st, answer):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    odd = {"500": lambda d: (500, {}), "404": lambda d: (404, {}), "still open": lambda d: (200, {**d, "status": "open"}),
           "another page": lambda d: (200, {**d, "id": "cs_other"}), "cut": lambda d: (200, {})}[answer]
    asked = rid()
    bend(st, "/v1/checkout/sessions/", odd)
    assert close(st, iid, asked).status_code == 503
    bend(st, None, None)
    assert closed(st, iid, asked) == "closed" and st.sim.sessions[cs["session_id"]]["status"] == "expired"


def test_a_page_that_ended_by_itself_is_read_not_assumed(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    st.clock.advance(hours=30)
    assert closed(st, iid) == "being_paid"


def test_a_page_whose_making_was_never_answered(st):  # noqa: F811
    iid = issued(st)

    def lost(request):
        r = SimStripe.handle(st.sim, request)
        return httpx.Response(500, json={}) if request.method == "POST" else r
    st.svc.ports.stripe_in._transport = httpx.MockTransport(lost)
    assert page(st, iid).status_code == 409 and states(st) == ["open"]
    assert close(st, iid).status_code == 503                                    # not known: not "closed"
    bend(st, None, None)
    assert closed(st, iid) == "closed" and states(st) == ["expired"]


@pytest.mark.parametrize("gone", ["allow", "compliance down", "sow", "legal down"])
def test_it_needs_neither_an_allow_nor_a_sow_in_force(st, gone):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    if gone == "allow":
        st.f["compliance"].activations = {"acme-1": {"allowed": False, "reasons": ["hold open"]}}
    elif gone == "compliance down":
        st.f["compliance"].activation_available = False
    elif gone == "sow":
        st.f["legal"].sow_prices[ACC] = SowPrice(True, True, False, PRICE)
    else:
        st.f["legal"].available = False
    assert closed(st, iid) == "closed" and states(st) == ["expired"]


def test_a_wire_paid_it_and_the_page_is_still_closed(st):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    feed(st, 1, token=iid)
    assert closed(st, iid) == "closed" and states(st) == ["expired"]            # nobody paid on a page
    is_ok(st, iid)


def test_a_refused_clients_payment_the_closing_finds_is_booked_and_held(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    st.f["compliance"].activations = {"acme-1": {"allowed": False, "reasons": ["hold open: sanctions_match"]}}
    assert closed(st, iid) == "paid"
    s = status(st, iid)
    assert (s["here"], s["held"], s["deliver_ok"]) == (PRICE, True, False)


def test_after_a_restart_the_same_id_goes_on(tmp_path, keys):  # noqa: F811
    hr = durable(tmp_path, keys)
    iid, asked = issued(hr), rid()
    pay_page(hr, iid)
    hr.sim.fail_next = [500] * 3
    assert close(hr, iid, asked).status_code == 503
    hr.sim.fail_next = []
    hr.svc.close()
    again = durable(tmp_path, keys, hr)
    assert closed(again, iid, asked) == "closed" and states(again) == ["expired"]
    again.svc.close()


def test_paid_and_given_back_long_ago_and_a_new_page_closed_now(st):  # noqa: F811
    """``paid`` says that somebody paid on a page of it, once. What is here now, only ``audit-status`` says."""
    iid, _, pi = paid(st)
    st.sim.refund(pi)
    status(st, iid)
    st.ok(page(st, iid, andre=ANDRE_TOKEN))
    assert closed(st, iid) == "paid" and states(st) == ["complete", "expired"]
    assert status(st, iid)["state"] == "gone"
