"""Lane B's three wishes: is there an invoice for this request id; close this page and give a new one; ``settled``."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from helpers import ANDRE_TOKEN, rid
from test_audit_desk_requests import body, issued, pay_page
from test_audit_desk_status import completed, refunded_event, status
from test_money_ways_out import BANK, receipt, settle
from test_redteam_round2 import PRICE, andre_page, bank_return, books_equal_stripe, is_ok, page, paid, pay, st  # noqa: F401
from test_stripe_incoming import keys  # noqa: F401  (a fixture)


def replace(hr, iid, request_id=None, who="audit_desk", **more):
    return hr.post(f"/fin/v1/invoices/{iid}/stripe-checkout/replace",
                   {"request_id": request_id or rid(), "reason": "WRONG_ADDRESS", **more}, caller=who)


def lookup(hr, request_id, who="audit_desk"):
    return hr.get(f"/fin/v1/audit-desk/drafts/{request_id}", caller=who)


def open_at_stripe(hr):
    return [s["id"] for s in hr.sim.sessions.values() if s["status"] == "open"]


# --------------------------------------------------------------------------------------------- the draft lookup

def test_a_lost_answer_to_a_draft_is_found_and_nothing_is_made_by_asking(st):
    asked = rid()
    assert st.ok(lookup(st, asked)) == {"request_id": asked, "found": False}
    inv = st.ok(st.post("/fin/v1/invoices", {**body(), "request_id": asked}, caller="audit_desk"), 201)["invoice"]
    n = len(st.ledger.events)
    assert st.ok(lookup(st, asked)) == {"request_id": asked, "found": True, "invoice_id": inv["invoice_id"],
                                        "content_sha256": inv["content_sha256"]}
    assert len(st.svc.db["invoices"]) == 1 and len(st.ledger.events) == n


def test_the_lookup_never_says_no_while_the_draft_is_being_worked_on(st):
    asked, real = rid(), st.f["legal"].sow_price
    inside, go, out = threading.Event(), threading.Event(), []

    def slow(*a, **k):
        inside.set()
        assert go.wait(20)
        return real(*a, **k)
    st.f["legal"].sow_price = slow
    t = threading.Thread(target=lambda: out.append(st.post("/fin/v1/invoices", {**body(), "request_id": asked},
                                                           caller="audit_desk").status_code))
    t.start()
    assert inside.wait(20)
    assert lookup(st, asked).status_code == 503 and lookup(st, rid()).json()["found"] is False
    go.set()
    t.join(20)
    assert out == [201] and lookup(st, asked).json()["found"] is True


def test_a_refused_draft_is_said_not_to_exist(st):
    asked = rid()
    st.f["legal"].sow_prices = {}
    assert st.post("/fin/v1/invoices", {**body(), "request_id": asked}, caller="audit_desk").status_code in (409, 503)
    assert lookup(st, asked).json() == {"request_id": asked, "found": False}


# --------------------------------------------------------------------------------------------- replace a page

def test_the_old_page_is_closed_at_stripe_and_the_same_request_gives_the_same_new_page(st):
    iid = issued(st)
    old = pay_page(st, iid)["checkout"]["session_id"]
    asked = rid()
    r = st.ok(replace(st, iid, asked))
    new = r["checkout"]["session_id"]
    assert new != old and r["replaced"] == [old] and st.sim.sessions[old]["status"] == "expired"
    assert st.ok(replace(st, iid, asked))["checkout"]["session_id"] == new and open_at_stripe(st) == [new]
    assert st.ok(replace(st, iid))["checkout"]["session_id"] not in (old, new) and len(open_at_stripe(st)) == 1
    other = pay_page(st, iid)["checkout"]                                              # an old request still closes nothing
    assert st.ok(replace(st, iid, asked))["checkout"]["session_id"] == other["session_id"]
    pay(st, other)
    is_ok(st, iid)


def test_p29_replacements_do_not_pile_up_in_the_invoice_and_old_records_are_still_read(st):
    iid = issued(st)
    first = pay_page(st, iid)["checkout"]["session_id"]
    before = len(str(st.svc.db["invoices"][iid]))
    for _ in range(4):
        st.ok(replace(st, iid))
    assert abs(len(str(st.svc.db["invoices"][iid])) - before) < 40 and "page_replaced" not in st.svc.db["invoices"][iid]
    now, = open_at_stripe(st)
    asked = rid()                                                               # as a request was written down before
    st.svc.db["invoices"][iid]["page_replaced"] = {asked: [first]}
    r = st.ok(replace(st, iid, asked))
    assert r["replaced"] == [first] and r["checkout"]["session_id"] == now and open_at_stripe(st) == [now]


def test_a_new_page_whose_answer_was_lost_is_given_back_not_closed(st):
    iid = issued(st)
    old, asked = pay_page(st, iid)["checkout"]["session_id"], rid()
    real, port = st.svc.ports.stripe_in.create_checkout, st.svc.ports.stripe_in

    def lose(*a, **k):
        real(*a, **k)
        from ports import StripeCheckout
        return StripeCheckout("transport_error", reason="the answer was lost")
    port.create_checkout = lose
    assert replace(st, iid, asked).status_code == 409
    port.create_checkout = real
    made, = open_at_stripe(st)
    assert made != old and st.ok(replace(st, iid, asked))["checkout"]["session_id"] == made
    assert open_at_stripe(st) == [made]


def test_no_new_page_while_nobody_knows_that_the_old_one_is_closed(st):
    iid = issued(st)
    old, asked = pay_page(st, iid)["checkout"]["session_id"], rid()
    st.sim.fail_next = [500] * 9
    assert replace(st, iid, asked).status_code == 503 and open_at_stripe(st) == [old]
    st.sim.fail_next = []
    new = st.ok(replace(st, iid, asked))["checkout"]["session_id"]
    assert open_at_stripe(st) == [new] and new != old


@pytest.mark.parametrize("method", ["card", "us_bank_account"])
def test_no_new_page_once_he_paid_or_is_paying(st, method):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method=method, settle=method == "card")               # Finance was not told
    asked = rid()
    assert replace(st, iid, asked).status_code == 409 and replace(st, iid, asked).status_code == 409
    assert not open_at_stripe(st)
    s = status(st, iid)
    assert (s["state"], s["deliver_ok"]) == (("here", True) if method == "card" else ("on_its_way", False)), s


def test_replace_after_money_was_seen_is_refused(st):
    iid, _, pi = paid(st)
    st.sim.refund(pi)
    refunded_event(st, pi)
    assert replace(st, iid).status_code == 409 and not open_at_stripe(st)


def test_no_new_page_for_a_client_compliance_refuses_and_the_old_one_is_closed(st):
    iid = issued(st)
    pay_page(st, iid)
    st.f["compliance"].activations = {"acme-1": {"allowed": False, "jurisdiction": "US-CA", "reasons": ["outside"],
                                                 "sanctions": False}}
    assert replace(st, iid).status_code == 409 and not open_at_stripe(st)
    st.f["compliance"].activation_available = False
    assert replace(st, iid).status_code == 409 and not open_at_stripe(st)


def test_replace_is_the_audit_desks_for_its_own_invoice_and_one_id_is_one_request(st):
    iid, asked = issued(st), rid()
    st.ok(replace(st, iid, asked))
    assert page(st, iid, request_id=asked).status_code == 409                          # the same id for another request
    assert replace(st, "fin-inv-" + "0" * 26).status_code == 404
    assert replace(st, iid, reason="BECAUSE").status_code == 422
    for who in ("onboarding", "scheduler", "rail_gateway", "seo_02"):
        assert replace(st, iid, who=who).status_code == 403 and lookup(st, asked, who=who).status_code == 403


# --------------------------------------------------------------------------------------------- settled

def days(hr, n):
    hr.clock.advance(days=n)


def settled(hr, iid):
    s = status(hr, iid)
    return s["settled"], s["settled_after"]


def day(hr, n):
    return (hr.clock.now() + timedelta(days=n)).date().isoformat()


def test_an_invoice_nobody_paid_is_settled_once_a_transfer_for_it_can_no_longer_be_expected(st):
    iid = issued(st)
    assert settled(st, iid) == (False, day(st, 70))                                   # by transfer he could still pay it
    days(st, 3)
    end = pay_page(st, iid)["checkout"]["expires_at"]
    assert settled(st, iid) == (False, day(st, 71)) and end[:10] == day(st, 1)        # 70 days after the page's end
    days(st, 72)
    st.sim.fail_next = [500]
    assert status(st, iid, code=503)                                                  # the page's end is not known
    assert settled(st, iid)[0] is True


def test_a_void_invoice_nothing_was_paid_on_is_settled_at_once(st):
    iid = issued(st)
    inv = st.svc.db["invoices"][iid]
    st.ok(st.post(f"/fin/v1/invoices/{iid}/void", {"request_id": rid(), "content_sha256": inv["content_sha256"],
                                                   "reason": "client_cancelled"}, andre=ANDRE_TOKEN))
    assert settled(st, iid) == (True, None)


@pytest.mark.parametrize("method,n", [("card", 540), ("us_bank_account", 70)])
def test_paid_is_settled_after_the_days_of_its_way_of_paying(st, method, n):
    iid, _, pi = paid(st, method)
    last = day(st, n)
    assert settled(st, iid) == (False, last)
    days(st, n)
    assert settled(st, iid) == (False, last)
    days(st, 1)
    assert settled(st, iid) == (True, last)
    st.sim.fail_next = [500] * 9
    assert settled(st, iid) == (False, last)                                          # Stripe does not answer: not a yes
    st.sim.fail_next = []
    du = st.sim.dispute(pi)                                                           # later than anybody allows
    assert settled(st, iid)[0] is False
    st.sim.close_dispute(du, won=False)
    assert settled(st, iid) == (False, day(st, 180))


def test_bank_money_and_what_went_back_move_the_day(st):
    iid = issued(st)
    st.receive("zbm", "1010", PRICE, iid)
    assert settled(st, iid) == (False, day(st, 70))
    days(st, 60)
    st.ok(settle(st, receipt(st)["receipt_id"], "out", PRICE, bank=BANK), 201)
    assert settled(st, iid) == (False, day(st, 70))                                   # by hand or not: it is a transfer
    days(st, 71)
    assert settled(st, iid)[0] is True                                                # all of it back, and quiet


def test_money_owed_back_or_an_open_dispute_is_never_settled(st):
    iid = issued(st)
    st.receive("zbm", "1010", "700.00", iid)
    days(st, 2000)
    assert settled(st, iid)[0] is False
    st.ok(settle(st, receipt(st)["receipt_id"], "out", "700.00", bank=BANK), 201)
    days(st, 71)
    assert settled(st, iid)[0] is True


def test_a_second_report_of_a_bank_return_says_that_it_is_returned_already(st):
    iid = issued(st)
    st.receive("zbm", "1010", PRICE, iid)
    rct = receipt(st)["receipt_id"]
    st.ok(bank_return(st, rct, {"andre": ANDRE_TOKEN}))
    r = bank_return(st, rct, {"andre": ANDRE_TOKEN})
    assert r.status_code == 409 and "already booked as returned" in r.text


def test_a_bank_debit_still_on_its_way_is_never_settled(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    completed(st, cs)
    days(st, 300)
    assert settled(st, iid)[0] is False
