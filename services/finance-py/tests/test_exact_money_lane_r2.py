"""Exact money at the Stripe boundary, round 2 (money lane, Dec 11 2026; red team money-a24ca9d). Rules first.

Rules pinned here:
  R1 charged = invoiced: every checkout Finance creates charges exactly the invoice's cents: ONE line item, quantity
     pinned to 1, unit_amount = the invoice cents, and Stripe's own amount_total must equal them (C7, M059/M060).
  R2 the simulator computes amount_total as Stripe does: sum(quantity x unit_amount) over the line items, so a
     wrong quantity can no longer pass the finance suite unseen.
  R3 a zero-cent checkout is refused before Stripe is called.
  R4 Stripe's amount_total must be a real JSON integer: `true` (== 1) and 12345678.0 are refused (C1).
Fake data only; the Stripe API is simulated.
"""

from __future__ import annotations

import random
from urllib.parse import parse_qsl, urlencode

import httpx
import pytest

from stripe_incoming import form_pairs, to_cents
from stripe_sim import SimStripe
from test_stripe_adapter import T, adapter

SEED = 20261211


def _amount(rng: random.Random) -> str:
    cents = rng.randint(1, 10 ** rng.randint(1, 17) - 1)
    return f"{cents // 100}.{cents % 100:02d}"


def test_property_every_checkout_charges_exactly_the_invoice_cents():
    rng = random.Random(SEED)
    amounts = ["0.01", "1.00", "999999999999999.99"] + [_amount(rng) for _ in range(300)]
    for i, amount in enumerate(amounts):
        ad, sim = adapter()
        ans = ad.create_checkout(f"fin-inv-{i}", amount, ("card",), f"fin-chk-{i}", T + 3600, "Invoice X")
        assert ans.outcome == "created", amount
        form = sim.requests[-1]["form"]
        items = {k for k in form if k.startswith("line_items[")}
        assert {k.split("]")[0] for k in items} == {"line_items[0"}                   # exactly one line item
        assert form["line_items[0][quantity]"] == "1"                                  # quantity pinned to 1
        assert int(form["line_items[0][price_data][unit_amount]"]) == to_cents(amount)
        assert sim.sessions[ans.session_id]["amount_total"] == to_cents(amount)        # charged == invoiced


@pytest.mark.parametrize("quantity", ["2", "0", "3"])
def test_a_checkout_whose_quantity_is_not_one_is_refused(quantity, monkeypatch):
    """Planted bug (the M059/M060 mutants): Finance sends quantity != 1. The simulated Stripe charges
    quantity x unit_amount, so its amount_total no longer equals the invoice and the session is refused."""
    import stripe_incoming

    real = stripe_incoming.form_pairs

    def planted(doc, prefix=""):
        if not prefix and "line_items" in doc:
            doc = {**doc, "line_items": [{**doc["line_items"][0], "quantity": int(quantity)}]}
        return real(doc, prefix)

    monkeypatch.setattr(stripe_incoming, "form_pairs", planted)
    ad, sim = adapter()
    ans = ad.create_checkout("fin-inv-Q", "100.00", ("card",), "fin-chk-q", T + 3600, "Invoice X")
    assert ans.outcome == "rejected"


def _session_form(items: list) -> dict:
    body = urlencode(form_pairs({"mode": "payment", "client_reference_id": "inv", "expires_at": T + 3600,
                                 "line_items": items}))
    return httpx.Request("POST", "https://api.stripe.com/v1/checkout/sessions", content=body.encode(),
                         headers={"idempotency-key": "k"})


@pytest.mark.parametrize("items,total", [
    ([{"quantity": 1, "price_data": {"currency": "usd", "unit_amount": 1234}}], 1234),
    ([{"quantity": 3, "price_data": {"currency": "usd", "unit_amount": 1234}}], 3702),
    ([{"quantity": 0, "price_data": {"currency": "usd", "unit_amount": 1234}}], 0),
    ([{"quantity": 2, "price_data": {"currency": "usd", "unit_amount": 500}},
      {"quantity": 1, "price_data": {"currency": "usd", "unit_amount": 7}}], 1007),
])
def test_the_simulator_computes_amount_total_as_stripe_does(items, total):
    sim = SimStripe(clock=None)
    req = _session_form(items)
    form = dict(parse_qsl(req.content.decode()))
    resp = sim._create_session(req, form)
    assert resp.status_code == 200 and resp.json()["amount_total"] == total


def test_the_simulator_refuses_a_line_item_without_a_quantity():
    sim = SimStripe(clock=None)
    req = _session_form([{"price_data": {"currency": "usd", "unit_amount": 1234}}])
    form = dict(parse_qsl(req.content.decode()))
    assert sim._create_session(req, form).status_code == 400


@pytest.mark.parametrize("amount", ["0.00"])
def test_a_zero_cent_checkout_is_refused_without_calling_stripe(amount):
    ad, sim = adapter()
    ans = ad.create_checkout("fin-inv-Z", amount, ("card",), "fin-chk-z", T + 3600, "Invoice X")
    assert ans.outcome == "rejected" and ans.reason == "bad amount"
    assert sim.requests == []


def _answer(amount_total):
    def h(req):
        return httpx.Response(200, json={
            "id": "cs_test_abc", "object": "checkout.session", "url": "https://checkout.example/x",
            "expires_at": T + 3600, "livemode": False, "amount_total": amount_total,
            "client_reference_id": "fin-inv-ABC", "currency": "usd", "adaptive_pricing": {"enabled": False}})
    return h


@pytest.mark.parametrize("amount,cents,answered,outcome", [
    ("0.01", 1, 1, "created"),
    ("0.01", 1, True, "rejected"),                 # JSON true == 1 in Python: refused
    ("1.00", 100, 100.0, "rejected"),              # a float of the same value: refused
    ("123456.78", 12345678, 12345678.0, "rejected"),
    ("123456.78", 12345678, "12345678", "rejected"),
    ("123456.78", 12345678, 12345678, "created"),
])
def test_stripes_amount_total_must_be_a_real_integer(amount, cents, answered, outcome):
    ad, _ = adapter(handler=_answer(answered))
    ans = ad.create_checkout("fin-inv-ABC", amount, ("card",), "fin-chk-1", T + 3600, "Invoice X")
    assert ans.outcome == outcome
