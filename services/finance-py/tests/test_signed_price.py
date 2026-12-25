"""Andre, 2026-12-25: no single invoice is higher than the price its client signed, whichever department bills. Legal names the
price. Where it can name none nothing is guessed and nothing is blocked for it: the invoice says what is missing."""

from __future__ import annotations

import httpx
import pytest

from clients import HttpLegal
from helpers import ANDRE_TOKEN, rid
from ports import SowPrice
from service import sha
from test_audit_desk_requests import ACC, GOOD, REF, body, draft, http_legal
from test_media_billing import buy_body, create
from test_one_order import approve, legal
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys  # noqa: F401  (a fixture)

SOW = {**REF, "doc_id": "sow"}
MSA = {**REF, "doc_id": "client_msa"}
RECURRING = {"consent_artifact_ref": "consent-1", "cancel_medium": "same_medium_and_online", "annual_reminder_due": "2027-06-01",
             "price_change_notice_days": 30, "trial_days": 0, "trial_reminder_days": 0}
KINDS = {"service": "creative_services", "retainer": "retainer_fee", "subscription": "subscription_fee"}


def bill(hr, amount, kind="service", ref=SOW, who="onboarding", codes=None):
    codes = codes or [KINDS[kind]]
    b = {"request_id": rid(), "entity": "zbm", "client_id": "acme-1", "kind": kind, "payment_methods": ["ach"], "legal_ref": ref,
         "lines": [{"line_code": c, "quantity": 1, "unit_price": amount} for c in codes]}
    if kind != "service":
        b["recurring"] = RECURRING
    return hr.post("/fin/v1/invoices", b, caller=who)


def refused(r, price, *more):
    assert r.status_code == 409 and "AMOUNT_OUT_OF_RANGE" in r.text and f"signed {price}" in r.text, r.text
    assert "a new SOW with the new price" in r.text and all(x in r.text for x in more)
    return True


@pytest.mark.parametrize("who", ["onboarding", "scheduler"])
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("ref", [SOW, REF], ids=["sow", "sow_revenue_recovery"])
def test_every_kind_and_caller_up_to_the_signed_price_and_no_cent_beyond(st, who, kind, ref):  # noqa: F811
    legal(st, price="1000.00")
    assert refused(bill(st, "1000.01", kind, ref, who), "1000.00", "1000.01")
    assert not st.svc.db["invoices"]
    inv = st.ok(bill(st, "1000.00", kind, ref, who), 201)["invoice"]
    assert inv["price_check"] == {"signed_price": "1000.00", "missing": None}
    if kind == "service":
        st.ok(approve(st, inv))


def test_the_lines_of_one_invoice_count_together(st):  # noqa: F811
    legal(st, price="1000.00")
    assert refused(bill(st, "600.00", codes=["creative_services", "strategy_services"]), "1000.00", "1200.00")


def test_the_audit_desk_keeps_its_exact_price_and_says_it(st):  # noqa: F811
    legal(st)
    asked = len(getattr(st.f["legal"], "price_asked", []))
    inv = draft(st, body())["invoice"]
    assert inv["price_check"] == {"signed_price": "750.00", "missing": None} and len(st.f["legal"].price_asked) == asked + 1
    st.ok(approve(st, inv))


def test_a_media_buy_is_held_against_the_sow_it_names(st):  # noqa: F811
    legal(st, price="1000.00")
    r = st.post("/fin/v1/media-buys", buy_body(legal_ref=SOW), andre=ANDRE_TOKEN)
    assert refused(r, "1000.00") and not st.svc.db["media_buys"] and not st.svc.db["invoices"]
    legal(st, price="900000.00")
    out = st.ok(st.post("/fin/v1/media-buys", buy_body(legal_ref=SOW), andre=ANDRE_TOKEN), 201)
    assert out["invoice"]["price_check"]["signed_price"] == "900000.00"


# ------------------------------------------------------------------------------- the approval

def old_draft(hr, inv):
    """As drafts were written before this rule: no word about the price."""
    hr.svc.db["invoices"][inv["invoice_id"]] = {k: v for k, v in hr.svc.db["invoices"][inv["invoice_id"]].items() if k != "price_check"}


@pytest.mark.parametrize("kind", KINDS)
def test_a_draft_from_before_this_rule_meets_it_at_the_approval(st, kind):  # noqa: F811
    legal(st, price="5000.00")
    st.verify_counsel("FIN-CQ-10")                                              # monthly invoices need that row too
    inv = st.ok(bill(st, "1000.01", kind), 201)["invoice"]
    old_draft(st, inv)
    legal(st, price="1000.00")
    n = len(st.svc.entries)
    assert refused(approve(st, inv), "1000.00", "1000.01")
    assert st.svc.db["invoices"][inv["invoice_id"]]["status"] == "draft" and len(st.svc.entries) == n


def test_legal_silent_a_draft_waits_and_the_approval_needs_the_price_or_the_one_read_before(st):  # noqa: F811
    legal(st, price="1000.00")
    known = st.ok(bill(st, "900.00"), 201)["invoice"]
    st.f["legal"].sow_prices[ACC] = SowPrice(False)
    blind = st.ok(bill(st, "2000.00"), 201)["invoice"]
    assert blind["price_check"]["signed_price"] is None and "asked again at the approval" in blind["price_check"]["missing"]
    r = approve(st, blind)
    assert r.status_code == 409 and "legal_37" in r.text
    st.ok(approve(st, known))                                                   # the signed text is fixed by its hash
    legal(st, price="1000.00")
    assert approve(st, blind).status_code == 409


def test_two_approvals_of_one_order_and_the_single_price_together(st):  # noqa: F811
    legal(st, price="1000.00")
    a, b = (st.ok(bill(st, x), 201)["invoice"] for x in ("600.00", "500.00"))
    st.ok(approve(st, a))
    r = approve(st, b)
    assert r.status_code == 409 and "already has an invoice" in r.text and "together" in r.text


# ------------------------------------------------------------------------------- no price Legal can name: said, not guessed, not blocked

@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("answer, said", [
    (SowPrice(True, True, True, None), "can read no price in sow 1.1"),
    (SowPrice(True), "shows Finance no accepted sow 1.1"),
    (SowPrice(False, unreadable=True), "nothing in its answer says")])
def test_a_sow_without_a_price_bills_as_before_and_says_what_is_missing(st, kind, answer, said):  # noqa: F811
    st.f["legal"].sow_prices = {ACC: answer}
    inv = st.ok(bill(st, "5000.00", kind), 201)["invoice"]
    assert inv["price_check"]["signed_price"] is None and said in inv["price_check"]["missing"]
    assert "price_check" in st.ok(st.get(f"/fin/v1/invoices/{inv['invoice_id']}", andre=ANDRE_TOKEN))
    if kind == "service":
        out = st.ok(approve(st, inv))["invoice"]
        assert out["status"] == "issued" and said in out["price_check"]["missing"]


@pytest.mark.parametrize("kind", ["retainer", "subscription"])
def test_an_agreement_that_is_no_sow_has_no_price_and_legal_is_not_asked(st, kind):  # noqa: F811
    legal(st, price="1.00")
    st.f["legal"].price_asked = []
    inv = st.ok(bill(st, "5000.00", kind, MSA), 201)["invoice"]
    assert "client_msa is no SOW" in inv["price_check"]["missing"] and st.f["legal"].price_asked == []


def test_a_media_buy_under_an_insertion_order_bills_as_before(st):  # noqa: F811
    legal(st, price="1.00")
    out = create(st)
    assert "is no SOW" in out["invoice"]["price_check"]["missing"]


def test_what_was_checked_is_no_part_of_the_content_andre_approves(st):  # noqa: F811
    legal(st, price="1000.00")
    b = {"request_id": "one-id", "entity": "zbm", "client_id": "acme-1", "kind": "service", "payment_methods": ["ach"],
         "legal_ref": SOW, "lines": [{"line_code": "creative_services", "quantity": 1, "unit_price": "10.00"}]}
    inv = st.ok(st.post("/fin/v1/invoices", b, caller="onboarding"), 201)["invoice"]
    assert inv["content_sha256"] == sha({k: v for k, v in inv.items() if k not in (
        "status", "tax_treatment", "price_check", "content_sha256")})
    st.f["legal"].sow_prices[ACC] = SowPrice(True, True, True, None, "AJ-1")
    out = st.ok(approve(st, inv))["invoice"]
    assert out["content_sha256"] == inv["content_sha256"] and out["price_check"]["signed_price"] is None


@pytest.mark.parametrize("answer, unreadable", [((200, {"rules_pinned": True}), True), ((200, {**GOOD, "sows": [{}]}), True),
                                                ((503, {}), False), ((403, {}), False), ((404, {}), True), ((200, {**GOOD, "client_id": "else"}), False)])
def test_the_client_tells_an_answer_without_a_price_from_silence(answer, unreadable):
    code, doc = answer
    port = HttpLegal("http://legal.internal", "a" * 64, "b" * 64, transport=httpx.MockTransport(lambda r: httpx.Response(code, json=doc)))
    a = port.sow_price("acme-1", *REF.values())
    assert (a.available, a.unreadable) == (False, unreadable)
    assert http_legal(GOOD).sow_price("acme-1", *REF.values()).unreadable is False
