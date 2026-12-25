"""ADR 0061 (draft): Andre voids an invoice that had a payment page only when Stripe itself says that every page is expired and
that nobody ever tried to pay. Without ``close_pages`` nothing changes (test_invoice_void.py)."""

from __future__ import annotations

import pytest

from helpers import ANDRE_TOKEN, rid
from test_audit_desk_requests import issued, pay_page
from test_audit_desk_status import completed, status
from test_one_order import FILL2, bill, legal
from test_one_register import feed
from test_redteam_round2 import PRICE, bend, is_ok, page
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys, send  # noqa: F401  (keys: a fixture)


def void(hr, iid, close_pages=True, caller=None, **over):
    inv = hr.svc.db["invoices"][iid]
    return hr.post(f"/fin/v1/invoices/{iid}/void", {
        "request_id": rid(), "content_sha256": inv["content_sha256"], "reason": "issued_in_error", "close_pages": close_pages,
        **over}, **({"caller": caller} if caller else {"andre": ANDRE_TOKEN}))


def untouched(hr, iid, code, r):
    assert r.status_code == code, r.text
    assert hr.svc.db["invoices"][iid]["status"] != "void" and "F11v" not in [e["memo_code"] for e in hr.svc.entries]


def test_closed_read_back_and_voided(st):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    untouched(st, iid, 409, void(st, iid, close_pages=False))                   # ADR 0034, as it was
    assert [s["status"] for s in st.sim.sessions.values()] == ["open"]
    out = st.ok(void(st, iid))["invoice"]
    assert out["status"] == "void" and [s["status"] for s in st.sim.sessions.values()] == ["expired"]
    assert st.svc.bal("1100", "client:acme-1", entity="zbm") == 0 == st.svc.bal("4110", entity="zbm")
    assert void(st, iid).status_code == 409 and page(st, iid, andre=ANDRE_TOKEN).status_code == 409
    assert status(st, iid)["settled"] is True


def test_p13_a_corrected_sow_is_billed_after_it(st):  # noqa: F811
    legal(st)
    iid = issued(st)
    pay_page(st, iid)
    legal(st, price2="650.00")
    bill(st, "audit_desk", "650.00", ref=FILL2, want=409)
    st.ok(void(st, iid))
    assert bill(st, "audit_desk", "650.00", ref=FILL2)["sow_number"] == "AJ-1"


@pytest.mark.parametrize("caller", ["audit_desk", "onboarding", "scheduler"])
def test_andre_alone(st, caller):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    untouched(st, iid, 403, void(st, iid, caller=caller))


@pytest.mark.parametrize("what", ["paid, not heard", "debit on its way", "debit failed", "expired, but tried"])
def test_paid_or_tried_is_never_voided(st, what):  # noqa: F811
    iid = issued(st)
    cs = pay_page(st, iid)["checkout"]
    s = st.sim.sessions[cs["session_id"]]
    if what == "expired, but tried":
        s.update(status="expired", payment_intent="pi_tried")
    else:
        pi = st.sim.pay(cs["session_id"], method="card" if what.startswith("paid") else "us_bank_account",
                        settle=what.startswith("paid"))
        if what == "debit failed":
            st.sim.pis[pi]["status"] = "requires_payment_method"
            st.sim.charges[st.sim.pis[pi]["latest_charge"]]["status"] = "failed"
            completed(st, cs)
    untouched(st, iid, 409, void(st, iid))


@pytest.mark.parametrize("what", ["wire", "refunded wire", "hand dispute", "unread event", "correction"])
def test_whatever_else_happened_refuses(st, what):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    if "wire" in what:
        rct = feed(st, 1, "1.00" if what == "wire" else PRICE, iid)["receipt_id"]
        if what != "wire":
            from test_money_ways_out import settle
            from test_one_register import ref
            st.ok(settle(st, rct, "out", PRICE, bank=ref(2)), 201)
    elif what == "hand dispute":
        st.ok(st.post("/fin/v1/disputes", {"request_id": rid(), "kind": "invoice_dispute", "invoice_id": iid, "amount": "10.00"},
                      andre=ANDRE_TOKEN), 201)
    elif what == "unread event":
        st.sim.fail_next = [500]
        assert send(st, "charge.dispute.created", {"id": "du_nobody", "object": "dispute"}).status_code == 503
    else:
        lines = [{"account": "4110", "debit": "1.00", "credit": "0.00"}, {"account": "3000", "debit": "0.00", "credit": "1.00"}]
        st.ok(st.post("/fin/v1/journal/zbm/corrections", {
            "request_id": rid(), "effective_date": st.svc._today_la().isoformat(), "lines": lines}, andre=ANDRE_TOKEN), 201)
    untouched(st, iid, 409, void(st, iid))


@pytest.mark.parametrize("answer", [lambda d: (500, {}), lambda d: (404, {}), lambda d: (200, {**d, "status": "open"}),
                                    lambda d: (200, {**d, "livemode": True}), lambda d: (200, {**d, "id": "cs_other"})])
def test_not_sure_is_503(st, answer):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    bend(st, "/v1/checkout/sessions/", answer)
    untouched(st, iid, 503, void(st, iid))
    bend(st, None, None)
    st.ok(void(st, iid))


def test_every_page_is_read_back_whatever_our_record_says(st):  # noqa: F811
    iid = issued(st)
    first = pay_page(st, iid)["checkout"]["session_id"]
    st.clock.advance(hours=25)
    st.sim.sessions[first]["status"] = "expired"
    pay_page(st, iid)
    assert len(st.sim.sessions) == 2
    st.svc.db["stripe_sessions"][first]["status"] = "expired"
    st.sim.sessions[first].update(status="complete", payment_intent="pi_9")     # Stripe knows better
    untouched(st, iid, 409, void(st, iid))


def test_a_page_request_never_answered(st):  # noqa: F811
    iid = issued(st)
    st.sim.fail_next = [500]
    assert page(st, iid).status_code == 409
    st.sim.fail_next = [500]
    untouched(st, iid, 503, void(st, iid))
    st.ok(void(st, iid))
    assert {s["status"] for s in st.sim.sessions.values()} == {"expired"}


def test_money_that_comes_between_the_proof_and_the_commit(st, monkeypatch):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    real = st.svc._prove_pages_expired

    def late(*a):
        out = real(*a)
        feed(st, 1, token=iid)
        return out
    monkeypatch.setattr(st.svc, "_prove_pages_expired", late)
    untouched(st, iid, 409, void(st, iid))
    is_ok(st, iid)
