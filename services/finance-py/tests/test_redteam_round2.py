"""The red team's breaks of 756734b0 (nemesis, revenant, blackout, gremlin, splitsecond), each as a test: M1 to M23 of
round 2. One idea behind all of them: what is here is computed from the movements of money, a verified event is never
forgotten or used up unread, and ``deliver_ok`` is asked at Stripe at that moment."""

from __future__ import annotations

import json
import os
import signal
import threading
from decimal import Decimal

import httpx
import pytest

from fakes import FakeLedgerClient
from helpers import ANDRE_TOKEN, Harness, rid
from ports import SowPrice
from stripe_sim import SimStripe
from test_audit_desk_requests import ACC, REF, body, draft, issued, pay_page, posts
from test_audit_desk_status import completed, dispute_event, refunded_event, status
from test_media_billing import issue
from test_stripe_incoming import CANCEL, SUCCESS, keys, make, send  # noqa: F401  (keys: a fixture)

PRICE, CENTS = "750.00", 75000


@pytest.fixture
def st(keys):  # noqa: F811
    hr = make(keys, FIN_CARD_PREPAYMENTS="1")
    hr.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, PRICE)}
    return hr


def page(hr, iid, caller="audit_desk", andre=None, request_id=None):
    return hr.post(f"/fin/v1/invoices/{iid}/stripe-checkout", {"request_id": request_id or rid()},
                   caller=None if andre else caller, andre=andre)


def andre_page(hr, iid):
    return hr.ok(page(hr, iid, andre=ANDRE_TOKEN))["checkout"]


def pay(hr, cs, method="card"):
    pi = hr.sim.pay(cs["session_id"], method=method)
    completed(hr, cs)
    return pi


def paid(hr, method="card"):
    iid = issued(hr)
    cs = pay_page(hr, iid)["checkout"]
    pi = pay(hr, cs, method)
    assert status(hr, iid)["deliver_ok"] is True
    return iid, cs, pi


def charge(hr, pi):
    return hr.sim.charges[hr.sim.pis[pi]["latest_charge"]]


def bend(hr, path, change):
    """Stripe's own answer for ``path``, damaged on its way; ``None`` as ``path`` heals it."""
    real = SimStripe.handle

    def handle(request):
        r = real(hr.sim, request)
        if path and path in request.url.path:
            code, doc = change(json.loads(r.content))
            return httpx.Response(code, json=doc)
        return r
    hr.svc.ports.stripe_in._transport = httpx.MockTransport(handle)


def signed(hr, typ, obj):
    raw, _ = hr.sim.event(typ, obj)

    def deliver():
        return hr.post("/fin/v1/stripe/events", {"request_id": rid(), "payload": raw, "signature": hr.sim.sign(raw)},
                       caller="rail_gateway")
    return deliver


def refund_said(hr, pi):
    ch = charge(hr, pi)
    return {"id": ch["id"], "object": "charge", "payment_intent": pi, "amount": ch["amount"],
            "amount_refunded": CENTS if type(ch["amount_refunded"]) is not int else ch["amount_refunded"]}


def books_equal_stripe(hr):
    assert hr.svc.bal("1060", entity="zbm") == Decimal(hr.sim.balance_cents()) / 100


def owed(hr, client="acme-1"):
    return hr.svc.bal("1100", f"client:{client}", entity="zbm")


def is_ok(hr, iid):
    s = status(hr, iid)
    assert (s["status"], s["state"], s["here"], s["dispute"], s["unclear"]) == ("paid", "here", PRICE, "none", []), s
    assert s["deliver_ok"] is True and s["why"] == []
    return s


def is_not_ok(hr, iid, *states):
    s = status(hr, iid)
    assert s["deliver_ok"] is False and s["why"] and (not states or s["state"] in states), s
    return s


# --------------------------------------------------------------------------------------------- M1, M3, M6: courses

@pytest.mark.parametrize("way", ["card", "bank"])
def test_m1_paid_again_after_a_lost_chargeback_is_paid(st, way):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    is_not_ok(st, iid, "gone")
    if way == "card":
        pay(st, andre_page(st, iid))
    else:
        st.receive("zbm", "1010", PRICE, iid)
    s = is_ok(st, iid)
    assert s["charged_back"] == PRICE and s["past_dispute"] == "lost" and owed(st) == 0
    books_equal_stripe(st)


def test_m3_a_refund_that_bounced_and_was_made_again_is_posted_again(st):
    iid, _, p1 = paid(st, "us_bank_account")
    re_ = st.sim.refund(p1)
    refunded_event(st, p1)
    pay(st, andre_page(st, iid))
    is_ok(st, iid)
    st.sim.bounce(re_)
    st.ok(send(st, "refund.failed", {"id": re_, "object": "refund", "payment_intent": p1}))
    assert is_not_ok(st, iid, "extra")["here"] == "1500.00"
    st.sim.refund(p1)
    refunded_event(st, p1)
    is_ok(st, iid)
    books_equal_stripe(st)
    assert owed(st) == 0
    for who in ("onboarding", "audit_desk"):
        assert page(st, iid, who).status_code == 409


def test_m6_a_lost_dispute_that_is_overturned_brings_the_price_back(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du, pi))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du, pi))
    assert owed(st) == Decimal(PRICE)
    st.sim.close_dispute(du, won=True)
    assert st.ok(dispute_event(st, "funds_reinstated", du, pi))["status"] == "dispute_won"
    s = is_ok(st, iid)
    assert s["charged_back"] == "0.00" and s["past_dispute"] == "won" and owed(st) == 0
    assert page(st, iid, "onboarding").status_code == 409
    books_equal_stripe(st)
    # ... and lost once more
    st.sim.disputes[du]["_txns"].append(st.sim._txn(-CENTS, 0, du, "adjustment"))
    st.sim.disputes[du]["status"] = "lost"
    st.ok(dispute_event(st, "closed", du, pi))
    is_not_ok(st, iid, "gone")
    books_equal_stripe(st)


# --------------------------------------------------------------------------------------------- M2: the bank

def bank_return(hr, rct, who):
    return hr.post(f"/fin/v1/receipts/{rct}/return", {"request_id": rid(), "return_ref_sha256": "a" * 64,
                                                      "return_code": "R10", "value_date": "2026-10-05"}, **who)


@pytest.mark.parametrize("who", [{"caller": "bank_feed"}, {"andre": ANDRE_TOKEN}])
def test_m2_a_bank_return_of_a_service_payment_is_booked_and_seen(st, who):
    iid = issued(st)
    st.receive("zbm", "1010", PRICE, iid)
    is_ok(st, iid)
    rct = next(iter(st.svc.db["receipts"]))
    st.ok(bank_return(st, rct, who))
    s = is_not_ok(st, iid, "gone")
    assert s["status"] == "issued" and s["failed_after_success"] == PRICE and owed(st) == Decimal(PRICE)
    assert st.svc.bal("1010", entity="zbm") == 0 and bank_return(st, rct, who).status_code == 409
    st.receive("zbm", "1010", PRICE, iid)                                       # the way out: he pays again
    is_ok(st, iid)


def test_m2_a_bank_return_of_money_that_was_not_applied(st):
    iid = issued(st)
    st.receive("zbm", "1010", "700.00", iid)
    assert is_not_ok(st, iid, "extra")["unapplied"] == "700.00"
    st.ok(bank_return(st, next(iter(st.svc.db["receipts"])), {"andre": ANDRE_TOKEN}))
    is_not_ok(st, iid, "gone")
    assert st.svc.bal("2070", entity="zbm") == 0


# --------------------------------------------------------------------------------------------- M4, M18: pages

def test_m4_no_caller_gets_a_page_beside_money_or_an_open_dispute(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.svc.cfg.card_prepayments = False
    pay(st, cs)
    for who in ({"caller": "audit_desk"}, {"caller": "onboarding"}, {"andre": ANDRE_TOKEN}):
        assert page(st, iid, **who).status_code == 409, who
    assert posts(st) == 1


@pytest.mark.parametrize("who", ["audit_desk", "onboarding"])
@pytest.mark.parametrize("what", ["part_money", "hand_dispute", "full_wire"])
def test_m18_a_page_is_looked_at_again_before_it_is_handed_out(st, what, who):
    iid = issued(st)
    act = {"part_money": lambda: st.receive("zbm", "1010", "749.99", iid),
           "full_wire": lambda: st.receive("zbm", "1010", PRICE, iid),
           "hand_dispute": lambda: st.ok(st.post("/fin/v1/disputes", {
               "request_id": rid(), "kind": "invoice_dispute", "invoice_id": iid, "amount": "10.00"},
               andre=ANDRE_TOKEN), 201)}[what]
    real, asked = st.svc.ports.compliance.client_activation, []

    def slow(*a, **k):
        asked.append(1)
        if len(asked) == 2:                                                     # after the page was made
            act()
        return real(*a, **k)
    st.svc.ports.compliance.client_activation = slow
    assert page(st, iid, who).status_code == 409
    assert [s["status"] for s in st.sim.sessions.values()] == ["expired"]       # closed at Stripe before the answer
    assert all(s["status"] != "open" for s in st.svc.db["stripe_sessions"].values())


def test_m16_a_lost_answer_never_leaves_a_second_page(st):
    iid = issued(st)
    real, cut = SimStripe.handle, []

    def handle(request):
        r = real(st.sim, request)
        if request.url.path == "/v1/checkout/sessions" and not cut:
            cut.append(1)
            raise httpx.ReadError("cut")
        return r
    st.svc.ports.stripe_in._transport = httpx.MockTransport(handle)
    assert page(st, iid).status_code == 409
    inv = st.svc.db["invoices"][iid]
    assert st.post(f"/fin/v1/invoices/{iid}/void", {"request_id": rid(), "content_sha256": inv["content_sha256"],
                                                    "reason": "client_cancelled"}, andre=ANDRE_TOKEN).status_code == 409
    st.clock.advance(hours=1)
    got = st.ok(page(st, iid))["checkout"]
    assert list(st.sim.sessions) == [got["session_id"]] == list(st.svc.db["stripe_sessions"])
    assert "page_try" not in st.svc.db["invoices"][iid]


def test_m16_a_page_request_never_answered_is_given_up_when_its_page_would_be_over(st):
    iid = issued(st)
    st.sim.fail_next = [500]
    assert page(st, iid).status_code == 409
    st.sim.fail_next = [500]
    assert page(st, iid).status_code == 409 and posts(st) == 2
    keys_sent = {r["headers"]["idempotency-key"] for r in st.sim.requests if r["path"] == "/v1/checkout/sessions"}
    assert len(keys_sent) == 1
    st.clock.advance(hours=24)
    st.ok(page(st, iid))


def test_m15_m19_one_page_request_id_never_serves_two_invoices(st):
    acc = "lg-acc-" + "2" * 26
    st.f["legal"].sow_prices[acc] = SowPrice(True, True, True, PRICE)
    x = issued(st)
    y = issue(st, draft(st, body(legal_ref={**REF, "version": "1.2", "acceptance_id": acc}))["invoice"])["invoice_id"]
    real, inner = st.svc.ports.compliance.client_activation, []

    def between(*a, **k):
        if not inner:
            inner.append(0)
            inner[0] = page(st, y, request_id="job-7").status_code              # while the first request is at Compliance
        return real(*a, **k)
    st.svc.ports.compliance.client_activation = between
    first = page(st, x, request_id="job-7").status_code
    assert sorted([first, inner[0]]) == [200, 409]
    st.clock.advance(hours=1)
    assert page(st, y, request_id="job-7").status_code == 409


# --------------------------------------------------------------------------------------------- M5, M13, M8: orders

def test_m5_m13_an_order_is_billed_once_whoever_drafts_and_by_whichever_link(st):
    second = "lg-acc-" + "2" * 26
    st.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, PRICE, "AJ-1"),
                                second: SowPrice(True, True, True, PRICE, "AJ-1")}
    issue(st, draft(st, body())["invoice"])
    draft(st, body(legal_ref={**REF, "acceptance_id": second}), 409)            # a second link for the same SOW
    draft(st, body(legal_ref={**REF, "version": "1.2", "acceptance_id": second}), 409)      # a corrected fill, same order
    assert st.post("/fin/v1/invoices", body(), caller="onboarding").status_code == 409
    st.f["legal"].sow_prices[second] = SowPrice(True, True, True, PRICE, "AJ-2")
    draft(st, body(legal_ref={**REF, "version": "1.2", "acceptance_id": second}))           # a truly new order


def test_m13_the_desk_sees_onboardings_invoice(st):
    issue(st, st.ok(st.post("/fin/v1/invoices", body(), caller="onboarding"), 201)["invoice"])
    draft(st, body(), 409)
    assert st.post("/fin/v1/invoices", body(), caller="onboarding").status_code == 409      # nor twice by himself


def test_m5_the_order_is_checked_again_when_andre_approves(st):
    inv = draft(st, body())["invoice"]
    other = {**st.svc.db["invoices"][inv["invoice_id"]], "invoice_id": "fin-inv-old", "drafted_by": "onboarding",
             "status": "issued"}
    st.svc.db["invoices"]["fin-inv-old"] = other                                # written before this rule existed
    r = st.post(f"/fin/v1/invoices/{inv['invoice_id']}/decision",
                {"request_id": rid(), "content_sha256": inv["content_sha256"], "decision": "approve"}, andre=ANDRE_TOKEN)
    assert r.status_code == 409 and "already has an invoice" in r.text


def test_m8_no_page_once_the_sow_is_not_in_force_and_the_open_one_is_closed(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.f["legal"].available = False
    assert page(st, iid).status_code == 503 and st.sim.sessions[cs["session_id"]]["status"] == "open"
    st.f["legal"].available = True
    st.f["legal"].sow_prices[ACC] = SowPrice(True, True, False, PRICE)
    assert page(st, iid).status_code == 409 and st.sim.sessions[cs["session_id"]]["status"] == "expired"
    assert page(st, iid, "onboarding").status_code == 200                       # an old debt may still be collected


def test_m8_a_paid_job_goes_on_when_the_sow_ends(st):
    iid, _, _ = paid(st)
    st.f["legal"].sow_prices[ACC] = SowPrice(True, True, False, PRICE)
    is_ok(st, iid)


# --------------------------------------------------------------------------------------------- M10, M20: disputes

def gone(_doc):
    return 404, {"error": {"code": "resource_missing"}}


BAD_DISPUTE = {
    "404": gone, "500": lambda d: (500, {}), "other mode": lambda d: (200, {**d, "livemode": True}),
    "another payment": lambda d: (200, {**d, "payment_intent": "pi_9999sim"}),
    "smaller": lambda d: (200, {**d, "amount": 1}),
    "won, no way back": lambda d: (200, {**d, "status": "won", "balance_transactions": []}),
    "won, field missing": lambda d: (200, {**{k: v for k, v in d.items() if k != "balance_transactions"}, "status": "won"})}


@pytest.mark.parametrize("name", BAD_DISPUTE)
def test_m10_m20_m22_a_dispute_event_is_never_used_up_by_an_odd_answer(st, name):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    deliver = signed(st, "charge.dispute.created", {"id": du, "object": "dispute", "payment_intent": pi, "amount": CENTS})
    bend(st, "/v1/disputes/", BAD_DISPUTE[name])
    assert deliver().status_code in (422, 503)
    s = is_not_ok(st, iid, "disputed", "unclear")
    assert s["dispute"] == "open"
    bend(st, None, None)
    assert st.ok(deliver())["status"] == "dispute_needs_response"               # the same event, not a duplicate
    is_not_ok(st, iid, "disputed")
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "closed", du, pi))
    is_ok(st, iid)


def test_m20_a_dispute_whose_answer_names_no_payment_belongs_to_the_events_payment(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    bend(st, f"/v1/disputes/{du}", lambda d: (200, {**d, "payment_intent": None}))
    st.ok(dispute_event(st, "created", du, pi))
    assert st.svc.db["stripe_disputes"][du]["payment_intent"] == pi
    is_not_ok(st, iid, "disputed")


# --------------------------------------------------------------------------------------------- M11, M17: forgotten

def test_m11_a_dispute_before_its_payment_can_be_booked_is_remembered(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="card")
    txn, charge(st, pi)["balance_transaction"] = charge(st, pi)["balance_transaction"], None
    du = st.sim.dispute(pi)
    assert dispute_event(st, "created", du, pi).status_code == 503
    charge(st, pi)["balance_transaction"] = txn
    completed(st, cs)
    is_not_ok(st, iid, "disputed", "unclear")


@pytest.mark.parametrize("what", ["dispute", "refund", "debit"])
def test_m11_m12_a_ledger_that_is_down_hides_nothing(st, what):
    iid, _, pi = paid(st, "us_bank_account" if what == "debit" else "card")
    st.ledger.fail_all = True
    if what == "dispute":
        assert dispute_event(st, "created", st.sim.dispute(pi), pi).status_code == 503
    elif what == "refund":
        st.sim.refund(pi)
        assert send(st, "charge.refunded", refund_said(st, pi)).status_code == 503
    else:
        st.sim.fail_after_success(pi)
        assert send(st, "charge.failed", refund_said(st, pi)).status_code == 503
    status(st, iid, 503)                                                        # nothing can be asked: no answer, no yes
    st.ledger.fail_all = False
    is_not_ok(st, iid)


def test_m11_the_ledger_dies_between_the_payment_and_its_dispute(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="card")
    du = st.sim.dispute(pi)
    st.ledger.fail_on_type = "dispute_opened"
    assert dispute_event(st, "created", du, pi).status_code == 503
    st.ledger.fail_on_type = None
    is_not_ok(st, iid, "disputed", "unclear")


def test_m11_killed_between_the_payment_and_its_dispute(tmp_path, keys):  # noqa: F811
    hr = durable(tmp_path, keys)
    iid = issued(hr)
    cs = pay_page(hr, iid)["checkout"]
    pi = hr.sim.pay(cs["session_id"], method="card")
    du = hr.sim.dispute(pi)
    dump = tmp_path / "ledger.json"
    child = os.fork()
    if child == 0:                                                              # pragma: no cover - it is killed
        try:
            record, append = hr.ledger.record_event, hr.svc.log.append_prepared

            def rec(*a, **k):
                out = record(*a, **k)
                dump.write_text(json.dumps(hr.ledger.events))
                return out

            def app(r, line):
                out = append(r, line)
                if any(k == "put" and x["coll"] == "receipts" for k, x in r["data"]["ops"]):
                    os.kill(os.getpid(), signal.SIGKILL)
                return out
            hr.ledger.record_event, hr.svc.log.append_prepared = rec, app
            dispute_event(hr, "created", du, pi)
        finally:
            os._exit(3)
    assert os.WTERMSIG(os.waitpid(child, 0)[1]) == signal.SIGKILL
    events = json.loads(dump.read_text())
    ledger = FakeLedgerClient(events=events)
    ledger.by_id = {e["event_id"]: e for e in events}
    hr.ledger = ledger
    again = durable(tmp_path, keys, hr)
    assert dispute_mark(again, du) and du not in again.svc.db["stripe_disputes"]
    is_not_ok(again, iid, "disputed", "unclear")
    again.svc.close()


def dispute_mark(hr, du):
    return [v for v in hr.svc._marks().values() if v["object_id"] == du]


def durable(tmp_path, keys, old=None):  # noqa: F811
    from clock import FixedClock
    from helpers import NOW
    from stripe_incoming import StripeIncoming
    from stripe_sim import TEST_KEY, TEST_WHSEC
    clock = old.clock if old else FixedClock(NOW)
    sim = old.sim if old else SimStripe(clock)
    port = StripeIncoming(TEST_KEY, TEST_WHSEC, False, SUCCESS, CANCEL, transport=sim.transport(), clock=clock)
    hr = Harness(env={**keys, "FIN_CARD_PREPAYMENTS": "1"}, clock=clock, stripe_in=port, data_dir=str(tmp_path / "fin"),
                 ledger=old.ledger if old else None, fakes=old.f if old else None)
    hr.sim = sim
    hr.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, PRICE)}
    return hr if old else hr.ready()


@pytest.mark.parametrize("what", ["dispute", "refund"])
def test_m17_an_event_that_waits_or_is_being_read_is_already_seen(st, what, monkeypatch):
    import svc_money
    import svc_stripe
    monkeypatch.setattr(svc_stripe, "STRIPE_WAIT_S", 1)
    monkeypatch.setattr(svc_money, "LIVE_WAIT_S", 0.2)
    iid, _, pi = paid(st)
    if what == "dispute":
        deliver = signed(st, "charge.dispute.created", {"id": st.sim.dispute(pi), "object": "dispute", "payment_intent": pi})
    else:
        st.sim.refund(pi)
        deliver = signed(st, "charge.refunded", refund_said(st, pi))
    with st.svc._stripe_turn("somebody else's work"):
        got = []
        t = threading.Thread(target=lambda: got.append(deliver().status_code))
        t.start()
        while not st.svc._marks():
            pass
        s = is_not_ok(st, iid)                                                  # while it waits
        assert what != "dispute" or s["dispute"] == "open"
        t.join()
        assert got == [503]
        is_not_ok(st, iid)                                                      # and after it gave up
    is_not_ok(st, iid)
    st.ok(deliver())
    is_not_ok(st, iid, "disputed" if what == "dispute" else "gone")


# --------------------------------------------------------------------------------------------- M12, M21, M22: refunds

def on_charge(change):
    return lambda d: (200, {**d, "latest_charge": change(d["latest_charge"])})


BAD_REFUND = {
    "404": gone, "500": lambda d: (500, {}), "429": lambda d: (429, {}),
    "missing": on_charge(lambda c: {k: v for k, v in c.items() if k != "amount_refunded"}),
    "null": on_charge(lambda c: {**c, "amount_refunded": None}), "text": on_charge(lambda c: {**c, "amount_refunded": "75000"}),
    "float": on_charge(lambda c: {**c, "amount_refunded": 75000.0}), "minus": on_charge(lambda c: {**c, "amount_refunded": -1}),
    "one cent too much": on_charge(lambda c: {**c, "amount_refunded": 75001}),
    "not expanded": on_charge(lambda c: c["id"]),
    "no charge": on_charge(lambda c: None)}


@pytest.mark.parametrize("name", BAD_REFUND)
def test_m12_m21_m22_a_refund_event_is_never_used_up_by_an_odd_answer(st, name):
    iid, _, pi = paid(st)
    st.sim.refund(pi)
    deliver = signed(st, "charge.refunded", refund_said(st, pi))
    bend(st, "/v1/payment_intents/", BAD_REFUND[name])
    assert deliver().status_code in (422, 503)
    is_not_ok(st, iid, "unclear")
    bend(st, None, None)
    assert st.ok(deliver())["status"] == "refund_booked"
    is_not_ok(st, iid, "gone")
    books_equal_stripe(st)


@pytest.mark.parametrize("sum_", [0, 100])
def test_p45_the_refunds_themselves_count_not_the_sum_the_charge_shows(st, sum_):
    """The charge's sum lags or was lowered: the refund is in the list with its transaction, so it is booked."""
    iid, _, pi = paid(st)
    st.sim.refund(pi)
    deliver = signed(st, "charge.refunded", refund_said(st, pi))
    bend(st, "/v1/payment_intents/", on_charge(lambda c: {**c, "amount_refunded": sum_}))
    assert st.ok(deliver())["status"] == "refund_booked"
    is_not_ok(st, iid, "gone")
    books_equal_stripe(st)


@pytest.mark.parametrize("path,change", [("/v1/refunds", gone), ("/v1/refunds", lambda d: (403, {"error": {}})),
                                         ("/v1/refunds", lambda d: (200, {**d, "has_more": True})),
                                         ("/v1/refunds", lambda d: (200, {**d, "data": []})),
                                         ("/v1/disputes", lambda d: (403, {"error": {}}))])
def test_f4_a_key_that_may_not_read_refunds_or_disputes_never_reads_clean(st, path, change):
    iid, _, pi = paid(st)
    st.sim.refund(pi, 100)
    bend(st, path, change)
    s = is_not_ok(st, iid, "unclear")
    assert s["stripe"] in ("failed", "disagrees")
    bend(st, None, None)
    assert is_not_ok(st, iid, "part")["refunded"] == "1.00"


def test_f4_a_pending_refund_is_not_ok_and_a_cancelled_one_is_no_movement(st):
    iid, _, pi = paid(st, "us_bank_account")
    ch, re_ = charge(st, pi), st.sim.refund(pi, 100)
    out, st.sim.refunds[re_]["_out"] = st.sim.refunds[re_]["_out"], None
    st.sim.refunds[re_]["status"] = "pending"
    ch["amount_refunded"] = 0                                                   # (the simulator adds none of its own)
    is_not_ok(st, iid)
    st.sim.refunds[re_]["status"] = "canceled"
    st.sim.txns.pop(out["id"])
    is_ok(st, iid)
    books_equal_stripe(st)


# --------------------------------------------------------------------------------------------- F1: nothing was heard

@pytest.mark.parametrize("what", ["refund", "part", "dispute", "debit"])
def test_f1_an_event_that_never_came_is_found_when_the_status_is_asked(st, what):
    iid, _, pi = paid(st, "us_bank_account" if what == "debit" else "card")
    {"refund": lambda: st.sim.refund(pi), "part": lambda: st.sim.refund(pi, 1), "dispute": lambda: st.sim.dispute(pi),
     "debit": lambda: st.sim.fail_after_success(pi)}[what]()
    is_not_ok(st, iid, {"refund": "gone", "part": "part", "dispute": "disputed", "debit": "gone"}[what])
    books_equal_stripe(st)


@pytest.mark.parametrize("code", [404, 429, 500])
def test_f1_no_answer_now_is_not_ok_now(st, code):
    iid, _, _ = paid(st)
    for n in range(3):                                                          # payment, refunds, disputes
        real, left = SimStripe.handle, [n]

        def handle(request, left=left):
            left[0] -= 1
            return httpx.Response(code, json={"error": {}}) if left[0] == -1 else real(st.sim, request)
        st.svc.ports.stripe_in._transport = httpx.MockTransport(handle)
        is_not_ok(st, iid, "unclear")
        bend(st, None, None)
        is_ok(st, iid)


def test_f1_stripe_that_hangs_costs_a_bounded_time(st, monkeypatch):
    import time

    import svc_money
    monkeypatch.setattr(svc_money, "LIVE_BUDGET_S", 1)
    iid, _, _ = paid(st)
    free = threading.Event()

    def handle(request):
        free.wait(20)
        return SimStripe.handle(st.sim, request)
    st.svc.ports.stripe_in._transport = httpx.MockTransport(handle)
    t0 = time.monotonic()
    is_not_ok(st, iid, "unclear")
    assert time.monotonic() - t0 < 10
    free.set()


# --------------------------------------------------------------------------------------------- M14, M23

def test_m14_a_payment_whose_event_was_lost_is_booked_by_the_next_look(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    st.clock.advance(hours=25)
    is_ok(st, iid)


def test_m14_andre_gets_out_too(st):
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="card")
    ch, st.sim.pis[pi]["latest_charge"] = st.sim.pis[pi]["latest_charge"], None
    deliver = signed(st, "checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"})
    assert deliver().status_code == 503                                         # a payment without its charge: not used up
    st.sim.pis[pi]["latest_charge"] = ch
    assert page(st, iid, andre=ANDRE_TOKEN).status_code == 409                  # his request finds the payment
    assert st.svc.db["invoices"][iid]["status"] == "paid"
    is_ok(st, iid)


def test_m23_a_payment_belongs_to_the_invoice_of_its_page(st):
    acc = "lg-acc-" + "2" * 26
    st.f["legal"].sow_prices[acc] = SowPrice(True, True, True, PRICE)
    a = issued(st)
    b = issue(st, draft(st, body(client_id="globex-2", legal_ref={**REF, "acceptance_id": acc}))["invoice"])["invoice_id"]
    pay_page(st, a)
    cb = pay_page(st, b)["checkout"]
    pi = st.sim.pay(cb["session_id"], method="card", metadata={"invoice_id": a, "entity": "zbm"})
    completed(st, cb)
    assert is_not_ok(st, a, "unclear")["here"] == "0.00"                        # it names him: nobody takes it for a "none"
    assert page(st, a, "onboarding").status_code == 409
    s = is_not_ok(st, b, "unclear")
    assert s["unclear"] == ["PAYMENT_NAMES_TWO_INVOICES"] and s["unapplied"] == PRICE
    assert page(st, b, "onboarding").status_code == 409
    st.sim.refund(pi)                                                           # the way out
    refunded_event(st, pi)
    is_not_ok(st, b, "gone")
    pay(st, andre_page(st, b))
    is_ok(st, b)


def test_an_unknown_checkout_paid_without_a_charge_opens_its_break_once_and_again_after_it_was_resolved(st):
    sid, pi = "cs_test_unknown1", "pi_unknown1"
    st.sim.sessions[sid] = {"id": sid, "object": "checkout.session", "status": "complete", "payment_intent": pi,
                            "livemode": False}
    st.sim.pis[pi] = {"id": pi, "object": "payment_intent", "status": "succeeded", "amount_received": CENTS,
                      "currency": "usd", "metadata": {}, "livemode": False, "latest_charge": None}

    def said():
        r = st.ok(send(st, "checkout.session.completed", {"id": sid, "object": "checkout.session"}))
        assert r["status"] == "unknown_session_break"
        return [b for b in st.svc.db["breaks"].values() if b["leg"] == "stripe_unknown_session"]

    def resolve(b):
        st.ok(st.post(f"/fin/v1/breaks/{b['break_id']}/resolution", {
            "request_id": rid(), "explanation_code": "unknown", "evidence": [{"ref": "review", "sha256": "a" * 64}]},
            andre=ANDRE_TOKEN))
    st.sim.pis[pi]["status"] = "processing"
    b, = said()
    resolve(b)
    st.sim.pis[pi]["status"] = "succeeded"                                      # paid now, and still without its charge
    for _ in range(2):
        b, = said()
        assert b["status"] == "open" and b["payment_state"] == "succeeded"
    opened = [e for e in st.ledger.events if e["event_type"] == "break_opened" and e["payload"].get("break_id") == b["break_id"]]
    assert len(opened) == 2 and not st.svc.db["receipts"]                       # once for each state, not for each event
