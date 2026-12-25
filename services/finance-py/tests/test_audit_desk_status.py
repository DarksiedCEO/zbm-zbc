"""The audit desk's status of its own invoice (rr-audit-path, INTERFACES C1.3): an open dispute is visible from the
first word of it, what was taken back is readable although the invoice reads ``issued`` again, and a payment page is
never called "none" when nobody knows how it ended. Driven through signed Stripe events and the real adapter."""

from __future__ import annotations

import re

import pytest
from fastapi.routing import APIRoute

from helpers import ANDRE_TOKEN, Harness, rid
from test_media_billing import SERVICE_LEGAL, issue
from test_stripe_incoming import checkout, keys, make, send, sent  # noqa: F401  (keys: a fixture)

PRICE = "750.00"
FIELDS = {"invoice_id", "client_id", "entity", "kind", "status", "total", "currency", "content_sha256", "legal_ref",
          "deliver_ok", "state", "unclear", "stripe", "here", "money_seen", "unapplied", "refunded", "charged_back",
          "failed_after_success", "by_hand", "dispute", "past_dispute", "held", "page", "settled", "settled_after", "why", "second_payment_on_its_way",
          "asked_at", "stripe_unchanged_since"}


@pytest.fixture
def st(keys):  # noqa: F811
    return make(keys, FIN_CARD_PREPAYMENTS="1")


def desk_draft(hr, price=PRICE, client="acme-1"):
    body = {"entity": "zbm", "client_id": client, "kind": "service",
            "lines": [{"line_code": "revenue_recovery_services", "quantity": 1, "unit_price": price}],
            "payment_methods": ["card", "ach"], "due_days": 15, "legal_ref": SERVICE_LEGAL}
    r = hr.post("/fin/v1/invoices", {"request_id": rid(), **body}, caller="onboarding")
    inv = hr.ok(r, 201)["invoice"]
    hr.svc.db["invoices"][inv["invoice_id"]]["drafted_by"] = "audit_desk"      # the desk's own draft: step 3
    return inv


def status(hr, iid, code=200):
    return hr.ok(hr.post(f"/fin/v1/invoices/{iid}/audit-status", {}, caller="audit_desk"), code)


def view(hr, iid, *names):
    """The named fields; ``dispute`` here is the open one or else the past one."""
    s = status(hr, iid)
    assert s["deliver_ok"] == (s["why"] == []), s
    s = {**s, "dispute": s["dispute"] if s["dispute"] == "open" else s["past_dispute"]}
    assert not s["deliver_ok"] or (s["status"], s["state"], s["here"], s["unapplied"]) == ("paid", "here", s["total"], "0.00")
    return tuple(s[n] for n in names)


def page(hr, inv):
    return hr.ok(checkout(hr, inv["invoice_id"]))["checkout"]


def completed(hr, cs):
    return sent(hr, "checkout.session.completed", {"id": cs["session_id"], "object": "checkout.session"})


def paid(hr, method="card"):
    inv = issue(hr, desk_draft(hr))
    cs = page(hr, inv)
    pi = hr.sim.pay(cs["session_id"], method=method)
    completed(hr, cs)
    return inv["invoice_id"], cs, pi


def dispute_event(hr, typ, du, pi=None):
    return send(hr, f"charge.dispute.{typ}", {"id": du, "object": "dispute", "payment_intent": pi})


def refunded_event(hr, pi):
    return sent(hr, "charge.refunded", {"id": hr.sim.pis[pi]["latest_charge"], "object": "charge",
                                        "payment_intent": pi})


# --------------------------------------------------------------------------------------------- the plain life

def test_the_plain_life_from_draft_to_paid(st):
    inv = desk_draft(st)
    iid = inv["invoice_id"]
    s = status(st, iid)
    assert set(s) == FIELDS and s["status"] == "draft" and s["page"] == "none" and s["dispute"] == "none"
    assert s["money_seen"] is False and s["deliver_ok"] is False and s["state"] == "none"
    assert s["total"] == PRICE and s["content_sha256"] == inv["content_sha256"] and s["legal_ref"] == inv["legal_ref"]
    issue(st, inv)
    cs = page(st, inv)
    assert view(st, iid, "status", "page", "money_seen") == ("issued", "open", False)
    pi = st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    completed(st, cs)
    assert view(st, iid, "status", "page", "money_seen") == ("issued", "being_paid", False)
    st.sim.succeed(pi)
    sent(st, "checkout.session.async_payment_succeeded", {"id": cs["session_id"], "object": "checkout.session"})
    assert view(st, iid, "status", "page", "money_seen", "deliver_ok", "state", "dispute", "held") == \
        ("paid", "ended", True, True, "here", "none", False)


# --------------------------------------------------------------------------------------------- disputes

@pytest.mark.parametrize("state", ["needs_response", "under_review", "warning_needs_response", "warning_under_review",
                                   "a_state_stripe_adds_later"])
def test_an_open_dispute_is_open_while_the_invoice_still_reads_paid(st, state):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=100)
    st.sim.disputes[du]["status"] = state
    if state.startswith("warning"):
        st.sim.disputes[du]["_txns"].clear()                                   # an inquiry withdraws nothing
    r = dispute_event(st, "created", du, pi)
    # a state Finance does not know is not booked (its strict answer check), but the dispute is known all the same
    assert r.status_code == (503 if state.startswith("a_state") else 200)
    assert view(st, iid, "status", "dispute", "state") == \
        ("paid", "open", "unclear" if state.startswith("a_state") else "disputed")


def test_won_stays_open_until_the_money_is_back(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du))
    st.sim.disputes[du]["status"] = "won"                                       # decided, funds not reinstated yet
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute") == ("open",)
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "funds_reinstated", du))
    assert view(st, iid, "status", "dispute", "state") == ("paid", "won", "here")


def test_lost_reads_issued_again_and_everything_was_taken_back(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.ok(dispute_event(st, "created", du))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "status", "dispute", "state", "charged_back", "money_seen", "deliver_ok") == \
        ("issued", "lost", "gone", PRICE, True, False)


def test_partly_lost_is_part(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=20000)
    st.ok(dispute_event(st, "created", du))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "status", "dispute", "state", "charged_back") == ("paid", "lost", "part", "200.00")


def test_with_several_disputes_open_wins_then_lost(st):
    iid, _, pi = paid(st)
    a, b = (st.sim.dispute(pi, amount=n) for n in (1000, 2000))
    for du, won in ((a, True), (b, False)):
        st.sim.close_dispute(du, won=won)
        st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute") == ("lost",)
    st.ok(dispute_event(st, "created", st.sim.dispute(pi, amount=3000)))
    assert view(st, iid, "dispute") == ("open",)


def test_a_dispute_too_large_to_book_is_still_open(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=75001)
    assert st.ok(dispute_event(st, "created", du))["status"] == "dispute_anomaly_break"
    assert view(st, iid, "status", "dispute") == ("paid", "open")
    st.sim.close_dispute(du, won=False)                                         # lost, and Finance booked nothing
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute") == ("open",)


def test_a_dispute_too_large_that_is_won_and_given_back_is_won(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=75001)
    st.ok(dispute_event(st, "created", du))
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute", "state") == ("won", "here")


def test_a_dispute_too_large_that_is_won_but_not_given_back_is_open(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=75001)
    st.sim.disputes[du]["status"] = "won"
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute") == ("open",)


def test_news_of_a_closed_dispute_that_cannot_be_read_opens_it_again(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute") == ("won",)
    st.sim.fail_next = [500, 500]                                               # the event's read and the status's own
    assert dispute_event(st, "updated", du).status_code == 503
    assert view(st, iid, "dispute") == ("open",)
    st.ok(dispute_event(st, "updated", du))
    assert view(st, iid, "dispute") == ("won",)


def test_a_dispute_finance_refuses_to_book_is_open(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi, amount=1000)
    st.sim.disputes[du]["_txns"].append(st.sim._txn(1001, 0, du, "adjustment"))  # more given back than was taken
    assert dispute_event(st, "created", du).status_code == 422
    assert view(st, iid, "dispute") == ("open",)


@pytest.mark.parametrize("fail", [500, 429])
def test_a_dispute_stripe_reports_but_cannot_show_is_open_at_once_and_settles_with_the_redelivery(st, fail):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    st.sim.fail_next = [fail]
    assert dispute_event(st, "created", du, pi).status_code == 503
    assert view(st, iid, "status", "dispute") == ("paid", "open")
    st.sim.fail_next = [fail]
    assert dispute_event(st, "created", du, pi).status_code == 503
    st.sim.close_dispute(du, won=True)
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute") == ("won",)
    assert st.svc.db["stripe_disputes"][du]["finalized"] is True


def test_a_dispute_seen_before_its_payment_counts_for_the_invoice(st):
    inv = issue(st, desk_draft(st))
    cs = page(st, inv)
    pi = st.sim.pay(cs["session_id"], method="card")
    du = st.sim.dispute(pi)
    st.sim.fail_next = [500]
    assert dispute_event(st, "created", du, pi).status_code == 503              # neither is known yet
    completed(st, cs)
    assert view(st, inv["invoice_id"], "status", "dispute") == ("paid", "open")


def test_a_dispute_closed_as_an_inquiry_and_then_escalated_is_open_again(st):
    iid, _, pi = paid(st)
    du = st.sim.dispute(pi)
    txn = st.sim.disputes[du]["_txns"].pop()
    st.sim.disputes[du]["status"] = "warning_closed"
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute") == ("won",)
    st.sim.disputes[du].update(status="needs_response", _txns=[txn])
    st.ok(dispute_event(st, "updated", du))
    assert view(st, iid, "dispute") == ("open",)
    st.sim.disputes[du]["status"] = "lost"
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "dispute") == ("lost",)


def test_a_dispute_andre_opened_by_hand_counts(st):
    iid, _, _ = paid(st)
    d = st.ok(st.post("/fin/v1/disputes", {"request_id": rid(), "kind": "invoice_dispute", "invoice_id": iid,
                                           "amount": "10.00"}, andre=ANDRE_TOKEN), 201)["dispute"]
    assert view(st, iid, "dispute") == ("open",)
    st.ok(st.post(f"/fin/v1/disputes/{d['dispute_id']}/outcome", {"request_id": rid(), "outcome": "withdrawn"},
                  andre=ANDRE_TOKEN))
    assert view(st, iid, "dispute") == ("won",)


def test_a_dispute_on_another_clients_payment_never_shows_here(st):
    iid, _, _ = paid(st)
    other = issue(st, desk_draft(st, client="globex-2"))
    cs = page(st, other)
    pi2 = st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    st.ok(dispute_event(st, "created", st.sim.dispute(pi2)))
    assert view(st, iid, "dispute") == ("none",) and view(st, other["invoice_id"], "dispute") == ("open",)


# --------------------------------------------------------------------------------------------- money taken back

def test_a_full_refund_reads_issued_and_full(st):
    iid, _, pi = paid(st)
    st.sim.refund(pi, 25000)
    refunded_event(st, pi)
    assert view(st, iid, "status", "state", "refunded") == ("paid", "part", "250.00")
    st.sim.refund(pi)
    refunded_event(st, pi)
    assert view(st, iid, "status", "state", "refunded", "money_seen", "deliver_ok") == \
        ("issued", "gone", PRICE, True, False)


def test_a_refund_and_a_lost_dispute_together_are_full(st):
    iid, _, pi = paid(st)
    st.sim.refund(pi, 30000)
    refunded_event(st, pi)
    du = st.sim.dispute(pi, amount=45000)
    st.ok(dispute_event(st, "created", du))
    st.sim.close_dispute(du, won=False)
    st.ok(dispute_event(st, "closed", du))
    assert view(st, iid, "state", "refunded", "charged_back") == ("gone", "300.00", "450.00")


def test_a_bank_payment_that_fails_after_success_is_taken_back_although_nothing_was_refunded(st):
    iid, _, pi = paid(st, method="us_bank_account")
    st.sim.fail_after_success(pi)
    sent(st, "charge.failed", {"id": st.sim.pis[pi]["latest_charge"], "object": "charge", "payment_intent": pi})
    assert view(st, iid, "status", "money_seen", "state", "refunded", "failed_after_success") == \
        ("issued", True, "gone", "0.00", PRICE)


def test_a_second_payment_is_seen_and_giving_it_back_leaves_the_price_whole(st):
    iid, cs, _ = paid(st)
    pi2 = st.sim.pay(cs["session_id"], method="card", force=True)
    sent(st, "payment_intent.succeeded", {"id": pi2, "object": "payment_intent"})
    assert view(st, iid, "state", "unapplied") == ("extra", PRICE)
    st.sim.refund(pi2)
    refunded_event(st, pi2)
    assert view(st, iid, "status", "state", "unapplied", "refunded") == ("paid", "here", "0.00", PRICE)


def test_the_first_payment_refunded_while_a_second_is_still_here_is_never_full(st):
    iid, cs, pi = paid(st)
    pi2 = st.sim.pay(cs["session_id"], method="card", force=True)
    sent(st, "payment_intent.succeeded", {"id": pi2, "object": "payment_intent"})
    st.sim.refund(pi)
    refunded_event(st, pi)
    assert view(st, iid, "state", "unapplied") == ("extra", PRICE)


def test_money_that_could_not_be_applied_is_still_money_seen(st):
    inv = issue(st, desk_draft(st))
    cs = page(st, inv)
    st.svc.cfg.card_prepayments = False                                         # cards turned off since
    st.sim.pay(cs["session_id"], method="card")
    completed(st, cs)
    assert view(st, inv["invoice_id"], "status", "money_seen", "deliver_ok", "unapplied") == \
        ("issued", True, False, PRICE)


@pytest.mark.parametrize("way", ["card", "us_bank_account", "bank"])
@pytest.mark.parametrize("amounts", [["749.99"], ["750.01"], ["375.00", "375.00"], ["1500.00"], ["0.01"]])
def test_a_part_or_too_much_is_never_applied_so_only_the_exact_price_is_delivered_on(st, way, amounts):
    """Only one payment of exactly the total is ever applied: by
    Stripe, by a bank line, and by Andre's hand (never for a service invoice)."""
    inv = issue(st, desk_draft(st))
    iid = inv["invoice_id"]
    cs = page(st, inv)
    for a in amounts:
        if way == "bank":
            st.receive("zbm", "1010", a, iid)
        else:
            pi = st.sim.pay(cs["session_id"], method=way, amount=int(a.replace(".", "")), force=True)
            sent(st, "payment_intent.succeeded", {"id": pi, "object": "payment_intent"})
    total = f"{sum(int(a.replace('.', '')) for a in amounts) / 100:.2f}"
    want = ("issued", True, False, total, "extra")
    assert view(st, iid, "status", "money_seen", "deliver_ok", "unapplied", "state") == want
    for rct in list(st.svc.db["receipts"]):
        assert st.post(f"/fin/v1/receipts/{rct}/apply", {"request_id": rid(), "invoice_id": iid},
                       andre=ANDRE_TOKEN).status_code in (409, 422)
    assert view(st, iid, "status", "money_seen", "deliver_ok", "unapplied", "state") == want
    st.receive("zbm", "1010", PRICE, iid)                                       # the exact price, and only that
    assert view(st, iid, "status", "deliver_ok", "unapplied") == ("paid", False, total)


def test_a_compliance_hold_shows_without_a_reason(st):
    inv = issue(st, desk_draft(st))
    cs = page(st, inv)
    st.sim.pay(cs["session_id"], method="card")
    st.cmp.activation_available = False
    completed(st, cs)
    s = status(st, inv["invoice_id"])
    assert s["status"] == "paid" and s["held"] is True and set(s) == FIELDS


# --------------------------------------------------------------------------------------------- the payment page

def test_a_page_past_its_end_without_word_is_read_back(st):
    inv = issue(st, desk_draft(st))
    cs = page(st, inv)
    st.clock.advance(hours=25)
    st.sim.fail_next = [500]
    status(st, inv["invoice_id"], 503)                                          # nobody knows: never "none"
    assert st.sim.sessions[cs["session_id"]]["status"] == "open"                # Stripe still says open: it is closed there
    assert view(st, inv["invoice_id"], "page", "money_seen") == ("ended", False)


def test_a_page_paid_in_its_last_minute_is_being_paid(st):
    inv = issue(st, desk_draft(st))
    cs = page(st, inv)
    st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    st.clock.advance(hours=25)
    assert view(st, inv["invoice_id"], "page") == ("being_paid",)


def test_a_failed_bank_payment_ends_the_page(st):
    inv = issue(st, desk_draft(st))
    cs = page(st, inv)
    pi = st.sim.pay(cs["session_id"], method="us_bank_account", settle=False)
    completed(st, cs)
    st.sim.pis[pi]["status"] = "requires_payment_method"
    st.sim.charges[st.sim.pis[pi]["latest_charge"]]["status"] = "failed"
    sent(st, "checkout.session.async_payment_failed", {"id": cs["session_id"], "object": "checkout.session"})
    assert view(st, inv["invoice_id"], "status", "page", "money_seen") == ("issued", "ended", False)
    assert page(st, inv)["session_id"] != cs["session_id"]


def test_a_declined_card_leaves_the_open_page_open(st):
    inv = issue(st, desk_draft(st))
    cs = page(st, inv)
    pi = st.sim.pay(cs["session_id"], method="card", settle=False)
    st.sim.sessions[cs["session_id"]]["status"] = "open"
    st.sim.pis[pi]["status"] = "requires_payment_method"
    sent(st, "payment_intent.payment_failed", {"id": pi, "object": "payment_intent"})
    assert view(st, inv["invoice_id"], "page") == ("open",)


# --------------------------------------------------------------------------------------------- who may ask, restart

def test_only_the_desk_and_only_its_own_invoices(st):
    iid, _, _ = paid(st)
    for who in ("onboarding", "seo_02", "scheduler", "finance", "rail_gateway"):
        assert st.post(f"/fin/v1/invoices/{iid}/audit-status", {}, caller=who).status_code == 403, who
    assert st.client.post(f"/fin/v1/invoices/{iid}/audit-status", json={},
                          headers=st.headers(andre=ANDRE_TOKEN)).status_code == 403
    st.svc.db["invoices"][iid]["drafted_by"] = "onboarding"
    status(st, iid, 404)
    status(st, "no-such-invoice", 404)


def test_the_old_get_answers_405_and_no_data_to_anybody(st):
    iid, _, _ = paid(st)
    before = len(st.svc.entries), len(st.sim.requests)
    for who in ("audit_desk", "onboarding", "scheduler", None):
        for path in (f"/fin/v1/invoices/{iid}/audit-status", "/fin/v1/invoices/no-such-invoice/audit-status"):
            r = st.client.get(path, headers=st.headers(who))
            assert r.status_code == 405 and r.json() == {"detail": "Method Not Allowed"}, (who, path, r.text)
            assert r.headers["allow"] == "POST"
    # the other narrow callers, and any other spelling, keep the allowlist's 403
    assert st.get(f"/fin/v1/invoices/{iid}/audit-status", caller="seo_02").status_code == 403
    for tail in ("audit-status%3F", "audit%2Dstatus", "audit-status/x"):
        assert st.get(f"/fin/v1/invoices/{iid}/{tail}", caller="audit_desk").status_code == 403, tail
    assert (len(st.svc.entries), len(st.sim.requests)) == before


@pytest.mark.parametrize("sent_body", [b"", b"null", b"[]", b'""', b'{"request_id": "aj-1"}', b'{"deliver_ok": true}'])
def test_the_ask_carries_an_empty_object_and_nothing_else(st, sent_body):
    iid, _, _ = paid(st)
    before = len(st.sim.requests)
    r = st.client.post(f"/fin/v1/invoices/{iid}/audit-status", content=sent_body,
                       headers={**st.headers("audit_desk"), "Content-Type": "application/json"})
    assert r.status_code == 422 and len(st.sim.requests) == before, r.text


def test_the_same_ask_again_is_a_new_question(st):
    """No event tells Finance of the refund: only asking Stripe again can turn the yes into a no."""
    iid, _, pi = paid(st)
    assert status(st, iid)["deliver_ok"] is True
    st.sim.refund(pi)
    entries = len(st.svc.entries)
    assert view(st, iid, "deliver_ok", "state", "refunded") == (False, "gone", PRICE)
    booked = len(st.svc.entries)
    assert booked == entries + 1
    status(st, iid)
    assert len(st.svc.entries) == booked, "the same movement twice"


def test_a_refused_clients_payment_the_status_itself_finds_is_booked_and_held(st):
    """Stripe's events never came; the page is over, so the status reads it, and Compliance is asked first."""
    inv = issue(st, desk_draft(st))
    iid, cs = inv["invoice_id"], page(st, inv)
    st.sim.pay(cs["session_id"], method="card")
    st.f["compliance"].activations = {"acme-1": {"allowed": False, "reasons": ["hold open: sanctions_match"]}}
    st.clock.advance(hours=25)
    s = status(st, iid)
    assert (s["money_seen"], s["here"], s["held"], s["deliver_ok"]) == (True, PRICE, True, False)
    assert st.svc.db["invoices"][iid]["held_compliance"]["reason"].startswith("no current Compliance activation")
    assert not [c for c in st.svc.db["client_receipts"].values() if c["invoice_id"] == iid]


def test_everything_survives_a_restart(tmp_path, keys):  # noqa: F811
    from stripe_incoming import StripeIncoming
    from stripe_sim import TEST_KEY, TEST_WHSEC, SimStripe
    from clock import FixedClock
    from helpers import NOW
    from test_stripe_incoming import CANCEL, SUCCESS
    clock = FixedClock(NOW)
    sim = SimStripe(clock)
    env = {**keys, "FIN_CARD_PREPAYMENTS": "1"}

    def build(old=None):
        port = StripeIncoming(TEST_KEY, TEST_WHSEC, False, SUCCESS, CANCEL, transport=sim.transport(), clock=clock)
        h = Harness(env=env, clock=clock, stripe_in=port, data_dir=str(tmp_path / "fin"),
                    ledger=old.ledger if old else None, fakes=old.f if old else None)
        h.sim = sim
        return h
    a = build().ready()
    iid, _, pi = paid(a)
    du, big = sim.dispute(pi), sim.dispute(pi, amount=75001)
    sim.fail_next = [500]
    assert dispute_event(a, "created", du, pi).status_code == 503
    a.ok(dispute_event(a, "created", big))
    marks = dict(a.svc.db["stripe_disputes"])
    b = build(a)
    assert b.svc.db["stripe_disputes"] == marks and marks[big]["unbooked"]
    assert [v["object_id"] for v in b.svc._marks().values()] == [du]            # the event nobody could read yet
    b.svc.db["invoices"][iid]["drafted_by"] = "audit_desk"
    assert view(b, iid, "status", "dispute") == ("paid", "open")
    b.svc.close()


ROUTES = {("POST", "/fin/v1/invoices/{invoice_id}/audit-status"), ("POST", "/fin/v1/invoices"),
          ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout"),
          ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout/replace"),
          ("POST", "/fin/v1/invoices/{invoice_id}/stripe-checkout/close"), ("GET", "/fin/v1/audit-desk/drafts/{request_id}"),
          ("GET", "/fin/v1/audit-desk/money-setup")}


def test_audit_desk_reaches_its_own_routes_and_nothing_else():
    h = Harness().ready()
    seen = reached = 0
    for r in h.app.routes:
        if not isinstance(r, APIRoute):
            continue
        for method in sorted(r.methods - {"HEAD", "OPTIONS"}):
            for andre in (None, ANDRE_TOKEN):
                a = h.client.request(method, re.sub(r"\{[^}]+\}", "x-1", r.path),
                                     headers=h.headers(caller="audit_desk", andre=andre),
                                     json={"request_id": rid()} if method in ("POST", "PUT") else None)
                seen += 1
                if (method, r.path) in ROUTES:
                    assert a.status_code != 403, (method, r.path)
                    reached += 1
                elif r.path != "/health":
                    assert a.status_code == 403, (method, r.path, a.status_code)
    assert seen > 120 and reached == 2 * len(ROUTES)
