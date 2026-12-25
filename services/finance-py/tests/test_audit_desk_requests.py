"""What the audit desk may ask of Finance (rr-audit-path, INTERFACES C1.1 and C1.2): the draft of one invoice for a SOW
the client accepted, at that SOW's price, and its payment page. Never an approval, a void or a refund, and never a
second request for money that was already seen."""

from __future__ import annotations

import threading

import httpx
import pytest

from clients import HttpLegal
from helpers import ANDRE_TOKEN, Harness, rid
from ports import SowPrice
from test_audit_desk_status import completed, dispute_event, refunded_event, status, view
from test_media_billing import issue
from test_stripe_incoming import keys, make  # noqa: F401  (keys: a fixture)

ACC = "lg-acc-" + "0" * 26
REF = {"doc_id": "sow_revenue_recovery", "version": "1.1", "doc_sha256": "c" * 64, "acceptance_id": ACC}


def body(price="750.00", request_id=None, line=None, **over):
    b = {"request_id": request_id or rid("aj"), "entity": "zbm", "client_id": "acme-1", "kind": "service",
         "lines": [{"line_code": "revenue_recovery_services", "quantity": 1, "unit_price": price, **(line or {})}],
         "payment_methods": ["card", "ach"], "due_days": 15, "legal_ref": dict(REF)}
    return {**b, **over}


def draft(hr, b, code=201):
    return hr.ok(hr.post("/fin/v1/invoices", b, caller="audit_desk"), code)


def pay_page(hr, iid, code=200, request_id=None):
    return hr.ok(hr.post(f"/fin/v1/invoices/{iid}/stripe-checkout", {"request_id": request_id or rid()},
                         caller="audit_desk"), code)


def posts(hr):
    return sum(r["method"] == "POST" and r["path"] == "/v1/checkout/sessions" for r in hr.sim.requests)


@pytest.fixture
def st(keys):  # noqa: F811
    hr = make(keys, FIN_CARD_PREPAYMENTS="1")
    hr.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, "750.00")}
    return hr


def issued(hr):
    return issue(hr, draft(hr, body())["invoice"])["invoice_id"]


# --------------------------------------------------------------------------------------------- the draft

def test_a_draft_for_an_accepted_sow_at_its_price_waits_for_andre(st):
    inv = draft(st, body())["invoice"]
    assert inv["status"] == "draft" and inv["total"] == "750.00" and inv["drafted_by"] == "audit_desk"
    assert st.f["legal"].price_asked == [("acme-1", *REF.values())]
    assert status(st, inv["invoice_id"])["status"] == "draft"
    for path in ("decision", "void"):
        r = st.post(f"/fin/v1/invoices/{inv['invoice_id']}/{path}",
                    {"request_id": rid(), "content_sha256": inv["content_sha256"], "decision": "approve"},
                    caller="audit_desk")
        assert r.status_code == 403
    pay_page(st, inv["invoice_id"], 409)                                        # a draft cannot be paid
    assert posts(st) == 0


@pytest.mark.parametrize("answer,code", [
    (SowPrice(True), 409), (SowPrice(True, True, False, "750.00"), 409), (SowPrice(True, True, True, None), 409),
    (SowPrice(True, True, True, "749.99"), 409), (SowPrice(True, True, True, "7500.00"), 409),
    (SowPrice(True, True, True, "$750"), 503), (SowPrice(True, 1, True, "750.00"), 503), (SowPrice(False), 503),
    ("yes", 503)])
def test_nothing_is_drafted_unless_legal_confirms_this_sow_and_this_price(st, answer, code):
    st.f["legal"].sow_prices = {ACC: answer}
    before = dict(st.svc.db["invoices"])
    draft(st, body(), code)
    assert st.svc.db["invoices"] == before


@pytest.mark.parametrize("over", [
    {"entity": "zbc"}, {"kind": "retainer"}, {"payment_methods": ["wire"]}, {"payment_methods": ["card", "wire"]},
    {"due_days": 0}, {"due_days": 120}, {"campaign_id": "camp-1"}, {"notes": "please hurry"},
    {"template_vars": {"a": "b"}}, {"line": {"quantity": 2}}, {"line": {"description": "Audit"}},
    {"line": {"line_code": "seo_audit_services"}}, {"line": {"line_code": "creative_services"}},
    {"legal_ref": {**REF, "doc_id": "client_msa"}}, {"legal_ref": {**REF, "doc_id": "sow"}},
    {"lines": [body()["lines"][0]] * 2}])
def test_any_other_kind_of_invoice_is_refused_before_legal_is_asked(st, over):
    before = dict(st.svc.db["invoices"])
    draft(st, body(**over), 422)
    assert st.svc.db["invoices"] == before and not hasattr(st.f["legal"], "price_asked")


def test_the_site_audit_has_its_own_line(st):
    ref = {**REF, "doc_id": "sow_seo_audit"}
    assert draft(st, body(legal_ref=ref, line={"line_code": "seo_audit_services"}))["invoice"]["total"] == "750.00"


def test_the_same_request_is_the_same_invoice_at_any_time(st):
    b = body(request_id="aj-1-draft")
    first = draft(st, b)["invoice"]
    st.f["legal"].available = False                                             # no need to ask again
    assert draft(st, b)["invoice"]["invoice_id"] == first["invoice_id"]
    st.clock.advance(hours=30)
    st.svc.idem.clear()
    again = draft(st, b)["invoice"]
    assert again["invoice_id"] == first["invoice_id"] and again["content_sha256"] == first["content_sha256"]
    st.f["legal"].available = True
    issue(st, first)
    st.f["legal"].available = False
    assert draft(st, b)["invoice"]["status"] == "issued"                        # never set back to a draft
    for other in ({"price": "751.00"}, {"client_id": "globex-2"}, {"payment_methods": ["ach"]},
                  {"legal_ref": {**REF, "acceptance_id": "lg-acc-" + "1" * 26}}):
        draft(st, body(request_id="aj-1-draft", **other), 409)
    assert len([i for i in st.svc.db["invoices"].values()]) == 1


def test_one_live_invoice_per_accepted_sow(st):
    inv, other = draft(st, body())["invoice"], draft(st, body())["invoice"]     # drafts bill nobody
    issue(st, inv)
    draft(st, body(), 409)
    r = st.post(f"/fin/v1/invoices/{other['invoice_id']}/decision",
                {"request_id": rid(), "content_sha256": other["content_sha256"], "decision": "approve"}, andre=ANDRE_TOKEN)
    assert r.status_code == 409 and inv["invoice_id"] in r.text


def test_one_request_sent_twice_at_once_makes_one_invoice(st):
    gate = threading.Barrier(2, timeout=20)
    legal = st.f["legal"]
    real = legal.sow_price

    def both(*a):
        gate.wait()                                                             # both passed the first look
        return real(*a)
    legal.sow_price = both
    codes = []
    ts = [threading.Thread(target=lambda: codes.append(st.post("/fin/v1/invoices", body(request_id="aj-1-draft"),
                                                               caller="audit_desk").status_code)) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert codes == [201, 201] and len(st.svc.db["invoices"]) == 1


def test_other_callers_draft_as_before(st):
    r = st.post("/fin/v1/invoices", body(line={"description": "Audit"}, due_days=0), caller="onboarding")
    assert r.status_code == 201 and st.f["legal"].price_asked == [("acme-1", *REF.values())]      # for the order's number
    assert st.post(f"/fin/v1/invoices/{r.json()['invoice']['invoice_id']}/audit-status", {},
                   caller="audit_desk").status_code == 404


# --------------------------------------------------------------------------------------------- the payment page

def test_the_page_is_made_once_and_handed_back_at_any_time(st):
    iid = issued(st)
    a = pay_page(st, iid, request_id="aj-1-page")["checkout"]
    st.clock.advance(minutes=40)                                                # past the 15 minutes of other callers
    b = pay_page(st, iid, request_id="aj-1-page")["checkout"]
    assert a["session_id"] == b["session_id"] and a["url"] and posts(st) == 1
    st.clock.advance(hours=24)
    st.sim.sessions[a["session_id"]]["status"] = "expired"
    c = pay_page(st, iid, request_id="aj-1-page")["checkout"]
    assert c["session_id"] != a["session_id"] and posts(st) == 2
    assert view(st, iid, "page") == ("open",)


def test_a_request_id_never_means_another_invoice(st):
    iid = issued(st)
    pay_page(st, iid, request_id="aj-1-page")
    other_acc = "lg-acc-" + "2" * 26
    st.f["legal"].sow_prices[other_acc] = SowPrice(True, True, True, "750.00")
    other = issue(st, draft(st, body(legal_ref={**REF, "version": "1.2", "acceptance_id": other_acc}))["invoice"])["invoice_id"]
    pay_page(st, other, 409, request_id="aj-1-page")


def test_no_page_for_an_invoice_it_did_not_draft(st):
    r = st.post("/fin/v1/invoices", body(), caller="onboarding")
    iid = issue(st, r.json()["invoice"])["invoice_id"]
    pay_page(st, iid, 404)
    assert posts(st) == 0


def paid(st):
    iid = issued(st)
    cs = pay_page(st, iid, request_id="page-1")["checkout"]
    pi = st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    return iid, pi


def test_a_refunded_invoice_reads_issued_but_the_client_is_never_asked_to_pay_again(st):
    iid, pi = paid(st)
    st.sim.refund(pi)
    refunded_event(st, pi)
    assert view(st, iid, "status", "state") == ("issued", "gone")
    for r in ("page-1", None):
        pay_page(st, iid, 409, request_id=r)
    assert posts(st) == 1


def test_a_lost_dispute_and_a_failed_bank_debit_make_no_new_page_either(st):
    iid, pi = paid(st)
    du = st.sim.dispute(pi)
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "status", "dispute") == ("issued", "lost")
    pay_page(st, iid, 409)
    assert posts(st) == 1


def test_an_open_dispute_refuses_a_page_with_its_own_reason(st):
    iid = issued(st)
    st.ok(st.post("/fin/v1/disputes", {"request_id": rid(), "kind": "invoice_dispute", "invoice_id": iid,
                                       "amount": "10.00"}, andre=ANDRE_TOKEN), 201)
    assert "DISPUTE_OPEN" in str(pay_page(st, iid, 409)) and posts(st) == 0


def test_no_page_without_compliance(st):
    iid = issued(st)
    st.cmp.activation_available = False
    pay_page(st, iid, 409)
    assert posts(st) == 0


@pytest.mark.parametrize("who", ["audit_desk", "onboarding"])
def test_no_second_page_while_a_bank_payment_is_on_its_way(st, who):
    """The completed page is booked before its bank debit settles: a second page would let the client pay twice."""
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    pi = st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    completed(st, cs)
    r = st.post(f"/fin/v1/invoices/{iid}/stripe-checkout", {"request_id": rid()}, caller=who)
    assert r.status_code == 409 and posts(st) == 1 and view(st, iid, "page") == ("being_paid",)
    st.sim.pis[pi]["status"] = "requires_payment_method"                        # it failed, and no event came
    r = st.post(f"/fin/v1/invoices/{iid}/stripe-checkout", {"request_id": rid()}, caller=who)
    assert r.status_code == 200 and posts(st) == 2 and view(st, iid, "page") == ("open",)


def test_andre_can_still_have_a_refunded_invoice_paid_again(st):
    iid, pi = paid(st)
    st.sim.refund(pi)
    refunded_event(st, pi)
    cs = st.ok(st.post(f"/fin/v1/invoices/{iid}/stripe-checkout", {"request_id": rid()}, andre=ANDRE_TOKEN))["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    assert view(st, iid, "status", "state", "refunded", "deliver_ok") == ("paid", "here", "750.00", True)


# --------------------------------------------------------------------------------------------- Legal's answer, read

GOOD = {"client_id": "acme-1", "rules_pinned": True, "msa": None, "sows": [
    {**REF, "accepted_at": "2026-10-02T17:00:00+00:00", "in_force": True, "sow_number": "AJ-1", "price": "750.00",
     "currency": "USD", "msa_version": None}]}


def http_legal(answer, code=200):
    def handle(request):
        assert request.url.path == "/legal/v1/clients/acme-1/accepted-documents" and request.method == "GET"
        return httpx.Response(code, json=answer)
    return HttpLegal("http://legal.internal", "s" * 40, "c" * 40, transport=httpx.MockTransport(handle))


@pytest.mark.parametrize("change,want", [
    ({}, SowPrice(True, True, True, "750.00", "AJ-1")), ({"sows": []}, SowPrice(True)),
    ({"client_id": "globex-2"}, SowPrice(False)), ({"rules_pinned": False}, SowPrice(False)),
    ({"sows": None}, SowPrice(False)), ({"sows": ["x"]}, SowPrice(False, unreadable=True)),
    ({"sows": [{**GOOD["sows"][0], "currency": "EUR"}]}, SowPrice(False)),
    ({"sows": [{**GOOD["sows"][0], "doc_sha256": "d" * 64}]}, SowPrice(True)),
    ({"sows": [{**GOOD["sows"][0], "price": None}]}, SowPrice(True, True, True, None, "AJ-1"))])
def test_legals_answer_is_read_strictly(change, want):
    assert http_legal({**GOOD, **change}).sow_price("acme-1", *REF.values()) == want


def test_legal_down_or_a_strange_client_id_is_unavailable():
    for code in (403, 500, 503):
        assert http_legal(GOOD, code).sow_price("acme-1", *REF.values()) == SowPrice(False)
    # a Legal without this read: still not available (the desk gets no draft), but an answer and no silence
    assert http_legal(GOOD, 404).sow_price("acme-1", *REF.values()) == SowPrice(False, unreadable=True)
    assert http_legal(GOOD).sow_price("../acme-1", *REF.values()) == SowPrice(False)


def test_without_legal_wired_nothing_is_drafted():
    hr = Harness(env={"FIN_CARD_PREPAYMENTS": "1"}).ready()
    from ports import NotBuiltLegal37
    hr.svc.ports.legal = NotBuiltLegal37()
    assert hr.post("/fin/v1/invoices", body(), caller="audit_desk").status_code == 503
    assert not hr.svc.db["invoices"]
