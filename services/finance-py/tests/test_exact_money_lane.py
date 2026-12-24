"""Exact money at the Stripe boundary (money lane, Dec 11 2026; docs/money/exact-money-inventory.md).

`to_cents` turns a canonical money string into the integer cents Stripe is sent. It used to compute
`int(Decimal(amount) * 100)` under the caller's ambient Decimal context, so a lowered precision silently changed
the amount charged (prec 5: "123456.78" -> 12346000). Fake data only; the Stripe API is simulated.
"""

from __future__ import annotations

import decimal
import json
import random
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest

from stripe_incoming import from_cents, to_cents
from test_stripe_adapter import T, adapter

SEED = 20261211
VECTORS = json.loads((Path(__file__).resolve().parents[3] / "fixtures" / "money_vectors.json")
                     .read_text(encoding="utf-8"))


@contextmanager
def hostile_decimal_context():
    with decimal.localcontext() as ctx:
        ctx.prec = 5
        ctx.rounding = decimal.ROUND_FLOOR
        ctx.traps[decimal.FloatOperation] = True
        yield ctx


def _canonical(n: int) -> str:
    return f"{n // 100}.{n % 100:02d}"


def test_property_to_cents_round_trips_and_ignores_the_ambient_context():
    rng = random.Random(SEED)
    cases = [0, 1, 99, 100, 99999999999999999] + [rng.randint(0, 10 ** rng.randint(1, 17) - 1) for _ in range(20_000)]
    cases = [min(n, 99999999999999999) for n in cases]
    for n in cases:
        s = _canonical(n)
        assert to_cents(s) == n == int(Decimal(s).scaleb(2))
        assert from_cents(to_cents(s)) == s
    with hostile_decimal_context():
        for n in cases:
            assert to_cents(_canonical(n)) == n


def test_to_cents_agrees_with_the_shared_money_vectors():
    for v in VECTORS["string_vectors"]:
        s = v["input"]
        if v["money"] == "accept":
            assert to_cents(s) == int(Decimal(s).scaleb(2)), s
        else:
            with pytest.raises(ValueError):
                to_cents(s)


@pytest.mark.parametrize("bad", ["0.005", "1.005", "-15.00", "1000000000000000.00", "١.00", "１.00", " 1.00",
                                 "1.00\n", 1.0, Decimal("1.00")])
def test_to_cents_never_rounds_and_refuses_anything_else(bad):
    with pytest.raises(ValueError):
        to_cents(bad)


def test_negative_refunds_and_zero_from_cents():
    assert from_cents(-1) == "-0.01" and from_cents(-1500) == "-15.00" and from_cents(0) == "0.00"
    assert to_cents("0.00") == 0


def test_end_to_end_checkout_charges_the_exact_amount_under_a_hostile_context():
    """From the real port (StripeIncoming.create_checkout) to the form body sent to (simulated) Stripe."""
    ad, sim = adapter()
    with hostile_decimal_context():
        ans = ad.create_checkout("fin-inv-ABC", "123456.78", ("card",), "fin-chk-9", T + 3600, "Invoice X")
    assert ans.outcome == "created"
    form = sim.requests[0]["form"]
    assert form["line_items[0][price_data][unit_amount]"] == "12345678"      # not 12346000
    assert form["line_items[0][price_data][currency]"] == "usd"
