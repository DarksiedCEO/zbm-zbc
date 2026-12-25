"""Red team wave 2, K7: whose payment it is. The page it was made on decides; its metadata only checks. Two invoices of two
clients, every mix of page and metadata, events in both orders, one of them lost: never a yes or a page from the other's
money, never a second payment. And a receipt counts only within its own company."""

from __future__ import annotations

from itertools import permutations

import pytest

from helpers import ANDRE_TOKEN
from ports import SowPrice
from test_audit_desk_requests import REF, body, draft, issued, pay_page
from test_audit_desk_status import completed, status
from test_marks_and_claims import job
from test_media_billing import issue
from test_redteam_round2 import PRICE, andre_page, bend, is_not_ok, is_ok, page, refunded_event
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import checkout, keys, rr_invoice, send, sent  # noqa: F401  (keys: a fixture)

ACC2 = "lg-acc-" + "2" * 26


def two(hr):
    hr.f["legal"].sow_prices[ACC2] = SowPrice(True, True, True, PRICE)
    a = issued(hr)
    b = issue(hr, draft(hr, body(client_id="globex-2", legal_ref={**REF, "acceptance_id": ACC2}))["invoice"])["invoice_id"]
    return a, b, pay_page(hr, a)["checkout"], pay_page(hr, b)["checkout"]


def tell(hr, what, cs, pi):
    if what == "page":
        return completed(hr, cs)
    return hr.ok(send(hr, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}))


NAMES = {"right": lambda a, b: a, "the other": lambda a, b: b, "nobody": lambda a, b: None, "unknown": lambda a, b: "fin-inv-nope"}
HEARD = [*permutations(("page", "payment")), ("page",), ("payment",), ()]


@pytest.mark.parametrize("heard", HEARD, ids=["+".join(h) or "nothing" for h in HEARD])
@pytest.mark.parametrize("names", NAMES)
def test_only_the_page_says_whose_payment_it_is(st, names, heard):  # noqa: F811
    a, b, ca, _ = two(st)
    named = NAMES[names](a, b)
    pi = st.sim.pay(ca["session_id"], method="card", metadata={"invoice_id": named, "entity": "zbm"} if named else {})
    for what in heard:
        tell(st, what, ca, pi)
    if not heard:
        st.clock.advance(hours=25)
    for _ in range(2):
        sa, sb = status(st, a), status(st, b)
        assert sb["deliver_ok"] is False and sb["here"] == "0.00", sb
        assert sa["state"] != "none" and sa["money_seen"] is True, sa
        assert sa["deliver_ok"] is (names != "the other"), sa
    assert page(st, a).status_code == 409 and page(st, a, andre=ANDRE_TOKEN).status_code == 409
    if names == "the other":
        assert sa["why"] == ["PAYMENT_NAMES_TWO_INVOICES"]
        assert "PAYMENT_NAMES_TWO_INVOICES" in status(st, b)["why"]
        assert page(st, b).status_code == 409                                   # nobody is asked for money meanwhile
        st.sim.refund(pi)
        refunded_event(st, pi)
        is_not_ok(st, a, "gone")
        is_not_ok(st, b, "none")
        cs = pay_page(st, b)["checkout"]
        st.sim.pay(cs["session_id"], method="card")
        completed(st, cs)
        is_ok(st, b)
        cs = andre_page(st, a)
        st.sim.pay(cs["session_id"], method="card")
        completed(st, cs)
        is_ok(st, a)


def test_no_word_from_stripe_about_the_page_books_nothing(st):  # noqa: F811
    a, b, ca, _ = two(st)
    pi = st.sim.pay(ca["session_id"], method="card", metadata={"invoice_id": b, "entity": "zbm"})
    for odd in (lambda d: (403, {"error": {}}), lambda d: (500, {}), lambda d: (200, {**d, "has_more": True}),
                lambda d: (200, {**d, "data": d["data"] * 2})):
        bend(st, "/v1/checkout/sessions", odd)
        assert send(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}).status_code == 503
        assert not st.svc.db["receipts"]
    bend(st, None, None)
    st.ok(send(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}))
    assert is_not_ok(st, a, "unclear")["money_seen"] is True


def test_p34_the_page_names_the_client_compliance_is_asked_about(st):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card", metadata={})
    st.f["compliance"].activations = {"acme-1": {"allowed": False, "reasons": ["hold open: sanctions_match"], "sanctions": True}}
    completed(st, cs)
    s = is_not_ok(st, iid, "here")
    assert s["held"] is True and s["why"] == ["HELD_BY_COMPLIANCE"]


def elsewhere(hr, cs):
    """A payment made with our metadata, but on no page."""
    pi = hr.sim.pay(cs["session_id"], method="card")
    hr.sim.sessions[cs["session_id"]].update(status="open", payment_intent=None)
    return hr.ok(send(hr, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"}))["status"]


def test_a_payment_without_a_page_of_ours_never_counts_for_the_desk(st):  # noqa: F811
    iid = issued(st)
    assert elsewhere(st, pay_page(st, iid)["checkout"]) == "unapplied"
    assert is_not_ok(st, iid, "extra")["unapplied"] == PRICE


def test_a_payment_without_a_page_of_ours_stays_as_before_for_other_callers(st):  # noqa: F811
    inv = rr_invoice(st, "1200.00")
    assert elsewhere(st, st.ok(checkout(st, inv["invoice_id"]))["checkout"]) == "matched"
    assert st.svc.db["invoices"][inv["invoice_id"]]["status"] == "paid"


def test_a_payment_booked_on_the_other_invoice_before_this_rule_reads_unclear_on_both(st):  # noqa: F811
    a, b, ca, _ = two(st)
    st.sim.pay(ca["session_id"], method="card")
    completed(st, ca)
    rc = next(iter(st.svc.db["receipts"].values()))
    st.svc.db["receipts"][rc["receipt_id"]] = {**rc, "invoice_id": b, "stripe": {**rc["stripe"], "names_invoice_id": b}}   # old rule
    st.svc.db["invoices"][a]["status"], st.svc.db["invoices"][b]["status"] = "issued", "paid"
    for iid in (a, b):
        s = is_not_ok(st, iid, "unclear")
        assert "PAYMENT_NAMES_TWO_INVOICES" in s["why"] and s["money_seen"] is True
        assert page(st, iid, andre=ANDRE_TOKEN).status_code == 409


@pytest.mark.parametrize("account", ["1010", "1020"])
@pytest.mark.parametrize("amount", ["5.00", PRICE])
def test_p36_the_other_companys_money_neither_counts_nor_disturbs(st, account, amount):  # noqa: F811
    iid = issued(st)
    st.receive("zbc", account, amount, iid)
    assert is_not_ok(st, iid, "none")["money_seen"] is False
    cs = pay_page(st, iid)["checkout"]
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    is_ok(st, iid)
    st.receive("zbc", account, amount, iid)
    is_ok(st, iid)
    job(st)
    is_ok(st, iid)
