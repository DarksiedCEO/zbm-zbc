"""P44: every condition of ``deliver_ok`` and ``settled`` has its own case here, in which only that condition fails. A
condition added without one, or taken away, fails ``test_every_condition_has_its_case``. P43: a key that may not read."""

from __future__ import annotations

import threading
from datetime import date
from decimal import Decimal

import httpx
import pytest

from money_now import MoneyNow
from svc_audit_desk import DELIVER, SETTLED
from stripe_incoming import READS
from stripe_sim import SimStripe
from test_audit_desk_requests import issued, pay_page
from test_audit_desk_status import paid
from test_marks_and_claims import job
from test_redteam_round2 import bend, is_not_ok, is_ok
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys  # noqa: F401  (a fixture)

PRICE = Decimal("750.00")


def money(**over):
    return MoneyNow(PRICE, **{"here": PRICE, "came_in": PRICE, "billed": PRICE, **over})


def good():
    return {"inv": {"status": "paid"}, "m": money(), "page": "ended", "dispute": "none", "causes": [], "pending": False,
            "marked": False, "held": False, "asked": "ok", "seen": True}


SHARED = {"stripe_agrees": [{"asked": x} for x in ("busy", "failed", "disagrees")], "no_dispute": [{"dispute": "open"}],
          "not_held": [{"held": True}], "no_unread_event": [{"marked": True}], "no_refund_pending": [{"pending": True}],
          "nothing_unclear": [{"causes": ["ANY"]}]}
NO_YES = {**SHARED, "invoice_paid": [{"inv": {"status": x}} for x in ("draft", "issued", "void")],
          "price_is_here": [{"m": money(here=PRICE - 1)}, {"m": money(here=PRICE + 1)}, {"m": money(unapplied=Decimal(1))},
                            {"m": money(here=Decimal(0), withheld=PRICE)}, {"m": money(billed=Decimal(0))}]}
NOT_SETTLED = {**SHARED, "no_page": [{"page": "open"}, {"page": "being_paid"}],
               "no_page_request_unanswered": [{"inv": {"status": "paid", "page_try": {"key": "k"}}}],
               "nothing_extra": [{"m": money(here=PRICE + 1)}, {"m": money(unapplied=Decimal(1))}]}


def test_every_condition_has_its_case():
    assert set(NO_YES) == set(DELIVER) and set(NOT_SETTLED) == set(SETTLED)


@pytest.mark.parametrize("table,cases", [(DELIVER, NO_YES), (SETTLED, NOT_SETTLED)], ids=["deliver_ok", "settled"])
def test_each_condition_alone_makes_the_no(table, cases):
    assert all(c(good()) for c in table.values()) and table["stripe_agrees"]({**good(), "asked": "not_needed"})
    for name, bad in cases.items():
        for change in bad:
            v = {**good(), **change}
            assert [n for n, c in table.items() if not c(v)] == [name], (name, change)


def test_the_answer_is_built_from_these_conditions(st):  # noqa: F811
    svc = st.svc
    base = {**good(), "inv": {**svc.db["invoices"][paid(st)[0]]}}
    after = date(2026, 1, 1)
    assert svc._desk_answer(base, "ok")["deliver_ok"] is True and svc._settled(base, after) is True
    for cases, ask in ((NO_YES, lambda v: svc._desk_answer(v, v["asked"])["deliver_ok"]),
                       (NOT_SETTLED, lambda v: svc._settled(v, after))):
        for name, bad in cases.items():
            for change in bad:
                v = {**base, **change, "inv": {**base["inv"], **change.get("inv", {})}}
                assert ask(v) is False, name
    assert svc._settled(base, svc._today_la()) is False


# ------------------------------------------------------------------------------- the live question looks at mode and id

def test_a_payment_from_the_other_mode_is_no_answer(st):  # noqa: F811
    iid, _, _ = paid(st)
    bend(st, "/v1/payment_intents/", lambda d: (200, {**d, "livemode": True}))
    assert is_not_ok(st, iid, "unclear")["stripe"] == "failed"
    bend(st, None, None)
    is_ok(st, iid)


@pytest.mark.parametrize("change", [{"livemode": True}, {"id": "cs_other"}, {"status": "odd"}, {"status": "complete"}])
def test_an_open_page_beside_the_price_is_asked_and_only_a_right_answer_counts(st, change):  # noqa: F811
    iid = issued(st)
    pay_page(st, iid)
    st.receive("zbm", "1010", "750.00", iid)
    bend(st, "/v1/checkout/sessions/", lambda d: (200, {**d, **change}))
    assert is_not_ok(st, iid, "unclear")["why"] == ["STRIPE_NOT_READABLE"]
    bend(st, None, None)
    is_ok(st, iid)


# ------------------------------------------------------------------------------- P43: a key that may not read

def refuse(hr, path, code=403):
    def handle(request):
        if path and request.method == "GET" and request.url.path.startswith(path):
            return httpx.Response(code, json={"error": {"type": "invalid_request_error"}})
        return SimStripe.handle(hr.sim, request)
    hr.svc.ports.stripe_in._transport = httpx.MockTransport(handle)


def key_breaks(hr, state="open"):
    return [b for b in hr.svc.db["breaks"].values() if b["leg"] == "stripe_key_refused" and b["status"] == state]


@pytest.mark.parametrize("code", [401, 403])
@pytest.mark.parametrize("right", READS)
def test_p43_the_check_names_every_right_that_is_missing(st, right, code):  # noqa: F811
    st.svc.check_stripe_key()
    assert not key_breaks(st) and "key_refused" not in st.ok(st.get("/health", caller=None))["stripe_incoming"]
    refuse(st, READS[right], code)
    st.svc.check_stripe_key()
    b, = key_breaks(st)
    assert b["refused"] == [right] and right in b["note"]
    assert st.ok(st.get("/health", caller=None))["stripe_incoming"]["key_refused"] == [right]
    refuse(st, None)
    job(st)
    assert not key_breaks(st) and "key_refused" not in st.ok(st.get("/health", caller=None))["stripe_incoming"]


def test_p43_a_paid_client_who_waits_for_the_key_is_heard_of_at_once(st):  # noqa: F811
    iid, _, _ = paid(st)
    refuse(st, "/v1/refunds")
    assert is_not_ok(st, iid, "unclear")["why"] == ["STRIPE_NOT_READABLE"]
    assert len(key_breaks(st)) == 1 and key_breaks(st)[0]["refused"] == ["Refunds"]
    lines = len(st.svc.log)
    is_not_ok(st, iid)
    assert len(st.svc.log) == lines
    refuse(st, None)
    is_ok(st, iid)
    job(st)
    assert not key_breaks(st)


def test_p43_a_check_that_could_not_ask_says_nothing(st):  # noqa: F811
    st.sim.fail_next = [500] * 6
    st.svc.check_stripe_key()
    assert not key_breaks(st)
    refuse(st, "/v1/refunds")
    st.svc.check_stripe_key()
    refuse(st, None)
    st.sim.fail_next = [500] * 6
    st.svc.check_stripe_key()
    assert len(key_breaks(st)) == 1


def test_p43_the_start_asks_beside_serving(monkeypatch):
    import api
    import serve
    asked = []
    monkeypatch.setattr(api.app.state.service, "check_stripe_key", lambda: asked.append("key") or 1 / 0)
    monkeypatch.setattr(serve, "run", lambda *_a, **_k: asked.append("serving"))
    api.main()
    for t in threading.enumerate():
        if t.name == "stripe-key-check":
            t.join(5)
    assert sorted(asked) == ["key", "serving"]
