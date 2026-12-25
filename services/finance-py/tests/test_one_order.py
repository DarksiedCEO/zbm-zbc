"""Red team wave 2, K5: one order is billed once, whoever drafts it, by whichever link, in whatever spelling; instalments and
other work under the same SOW are free up to its price. Legal says what the order is; silence is not "none"."""

from __future__ import annotations

from decimal import Decimal

import pytest

from helpers import ANDRE_TOKEN, rid
from ports import SowPrice
from svc_orders import order_number
from test_audit_desk_requests import ACC, REF, body, draft, issued, pay_page
from test_audit_desk_status import completed
from test_media_billing import issue
from test_redteam_round2 import PRICE, is_not_ok, is_ok, page
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys  # noqa: F401  (a fixture)

ACC2 = "lg-acc-" + "2" * 26
FILL2 = {**REF, "version": "1.2", "acceptance_id": ACC2, "doc_sha256": "d" * 64}


def legal(hr, a="AJ-1", b="AJ-1", price=PRICE, price2=None):
    hr.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, price, a), ACC2: SowPrice(True, True, True, price2 or price, b)}


def bill(hr, who, amount=PRICE, ref=REF, code="revenue_recovery_services", want=201):
    b = body(legal_ref=ref)
    b["lines"][0].update(unit_price=amount, line_code=code)
    if code == "creative_services":
        b["payment_methods"] = ["ach"]
    return hr.ok(hr.post("/fin/v1/invoices", b, caller=who), want).get("invoice")


def approve(hr, inv):
    return hr.post(f"/fin/v1/invoices/{inv['invoice_id']}/decision", {
        "request_id": rid(), "content_sha256": inv["content_sha256"], "decision": "approve"}, andre=ANDRE_TOKEN)


# ------------------------------------------------------------------------------- P2, P26

@pytest.mark.parametrize("second", [REF, FILL2, {**REF, "acceptance_id": ACC2}], ids=["same", "corrected", "second link"])
@pytest.mark.parametrize("whos", [("audit_desk", "onboarding"), ("onboarding", "audit_desk"), ("onboarding", "scheduler"),
                                  ("audit_desk", "audit_desk")], ids="-".join)
def test_p2_one_order_is_billed_once_whoever_comes_first(st, whos, second):  # noqa: F811
    legal(st)
    first = bill(st, whos[0])
    assert first["sow_number"] == "AJ-1"                                        # on every invoice whose SOW has one
    bill(st, whos[1], ref=second, want=409)
    st.ok(approve(st, first))
    bill(st, whos[1], ref=second, want=409)


def test_a_void_invoice_bills_nothing_and_another_order_is_another_order(st):  # noqa: F811
    legal(st, b="AJ-2")
    inv = bill(st, "audit_desk")
    bill(st, "audit_desk", ref=FILL2)
    st.ok(st.post(f"/fin/v1/invoices/{inv['invoice_id']}/decision", {
        "request_id": rid(), "content_sha256": inv["content_sha256"], "decision": "reject"}, andre=ANDRE_TOKEN))
    bill(st, "audit_desk")


SAME = ["AJ-1 ", " aj-1", "ＡＪ－１", "AJ\u200b-1", "\u2066AJ-1\u2069", "AJ-1\ufe0f", "A\u00adJ-1"]


@pytest.mark.parametrize("spelling", SAME)
def test_p26_one_number_in_another_spelling_is_one_order(st, spelling):  # noqa: F811
    legal(st, b=spelling)
    bill(st, "audit_desk")
    bill(st, "audit_desk", ref=FILL2, want=409)


def test_p26_what_is_one_number_and_what_is_not():
    assert order_number("SOW\u00a0  \u00e9") == order_number("sow e\u0301") == order_number("SOW \u00c9\n")
    assert len({order_number(x) for x in ("AJ-1", "AJ-11", "AJ 1", "AJ-l", "AJ-1a")}) == 5
    assert [order_number(x) for x in (None, "", " ", "\u200b", 7)] == [None] * 5


def test_one_document_accepted_on_two_links_without_a_number_is_one_order(st):  # noqa: F811
    legal(st, a=None, b=None)
    bill(st, "audit_desk")
    bill(st, "onboarding", ref={**REF, "acceptance_id": ACC2}, want=409)        # no number, another acceptance: the version decides


def test_two_numbers_nobody_can_see_are_no_number(st):  # noqa: F811
    legal(st, a="\u200b", b="\u200b")
    bill(st, "audit_desk")
    bill(st, "audit_desk", ref=FILL2)                                           # another version, no number: another order
    bill(st, "audit_desk", ref={**REF, "acceptance_id": ACC2}, want=409)        # the same version


# ------------------------------------------------------------------------------- P15: instalments, other work

def test_instalments_go_up_to_the_price_and_no_cent_beyond(st):  # noqa: F811
    legal(st, price="1000.00")
    a, b = bill(st, "onboarding", "600.00"), bill(st, "onboarding", "400.00", ref=FILL2)
    bill(st, "onboarding", "0.01", want=409)
    for inv in (a, b):
        st.ok(approve(st, inv))


def test_p15_other_work_under_the_same_sow_is_free(st):  # noqa: F811
    legal(st)
    bill(st, "audit_desk")
    bill(st, "onboarding", code="creative_services")
    bill(st, "onboarding", code="creative_services", want=409)


def test_an_invoice_of_the_desk_is_the_whole_price_or_nothing(st):  # noqa: F811
    legal(st, price="1000.00")
    bill(st, "audit_desk", "500.00", want=409)                                  # no instalment: no yes on a part
    bill(st, "onboarding", "1.00")
    bill(st, "audit_desk", "1000.00", want=409)                                 # and nothing beside it
    bill(st, "onboarding", "1.00")


def test_the_desks_invoice_stands_alone_even_when_legal_names_a_higher_price_later(st):  # noqa: F811
    legal(st, price="1000.00")
    bill(st, "audit_desk", "1000.00")
    legal(st, price="5000.00")
    bill(st, "onboarding", "1.00", ref={**REF, "acceptance_id": ACC2}, want=409)


def test_a_sow_without_a_readable_price_is_billed_by_one_invoice(st):  # noqa: F811
    st.f["legal"].sow_prices = {ACC: SowPrice(True, True, True, None, "AJ-1")}
    bill(st, "onboarding", "10.00")
    bill(st, "onboarding", "10.00", want=409)


# ------------------------------------------------------------------------------- P35: silence, and the approval

def test_p35_legal_silent_the_desk_gets_no_draft_and_others_no_approval(st):  # noqa: F811
    legal(st)
    st.ok(approve(st, bill(st, "onboarding", ref=REF)))
    st.f["legal"].available = False
    bill(st, "audit_desk", ref=FILL2, want=503)
    inv = bill(st, "onboarding", ref=FILL2)                                     # a draft bills nobody yet
    assert "sow_number" not in inv
    r = approve(st, inv)
    assert r.status_code == 409 and "legal_37" in r.text
    st.f["legal"].available = True
    r = approve(st, inv)
    assert r.status_code == 409 and "already has an invoice" in r.text


def test_an_invoice_that_came_between_legals_answer_and_the_lock_is_asked_about(st, monkeypatch):  # noqa: F811
    legal(st)
    real = st.svc._ask_orders

    def late(*a, **k):
        out = real(*a, **k)
        monkeypatch.setattr(st.svc, "_ask_orders", real)
        bill(st, "onboarding", ref=REF)
        return out
    monkeypatch.setattr(st.svc, "_ask_orders", late)
    bill(st, "audit_desk", ref=FILL2, want=503)
    bill(st, "audit_desk", ref=FILL2, want=409)


def test_an_old_invoice_without_a_number_is_asked_about(st):  # noqa: F811
    legal(st)
    inv = bill(st, "onboarding")
    st.svc.db["invoices"][inv["invoice_id"]].pop("sow_number")
    bill(st, "audit_desk", ref=FILL2, want=409)


def test_both_were_drafted_before_this_rule_only_one_is_approved(st):  # noqa: F811
    legal(st, b="AJ-2")
    a, b = bill(st, "audit_desk"), bill(st, "onboarding", ref=FILL2)
    legal(st)
    assert sorted(approve(st, x).status_code for x in (a, b)) == [409, 409]     # Andre rejects one first
    st.ok(st.post(f"/fin/v1/invoices/{b['invoice_id']}/decision", {
        "request_id": rid(), "content_sha256": b["content_sha256"], "decision": "reject"}, andre=ANDRE_TOKEN))
    st.ok(approve(st, a))


# ------------------------------------------------------------------------------- P38

def test_p38_the_sow_ends_while_the_page_is_made(st):  # noqa: F811
    iid = issued(st)
    real = st.svc._checkout_recheck

    def ends(*a):
        st.f["legal"].sow_prices[ACC] = SowPrice(True, True, False, PRICE)
        return real(*a)
    st.svc._checkout_recheck = ends
    assert page(st, iid).status_code == 409
    assert [s["status"] for s in st.sim.sessions.values()] == ["expired"]


def test_the_desks_yes_is_the_whole_price_of_the_sow(st):  # noqa: F811
    legal(st)
    iid = issue(st, draft(st, body())["invoice"])["invoice_id"]
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    assert Decimal(is_ok(st, iid)["total"]) == Decimal(PRICE)
    st.receive("zbm", "1010", "1.00", iid)
    is_not_ok(st, iid, "extra")
