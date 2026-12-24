"""Exact money in the OOH sell-price rule (money lane, Dec 11 2026; docs/money/exact-money-inventory.md).

policy.apply_markup / policy.fmt run under an explicit money context (precision 50, ROUND_HALF_UP), never the
caller's ambient Decimal context. Fake data only.
"""

from __future__ import annotations

import decimal
import random
from contextlib import contextmanager
from decimal import Decimal

import policy as P


@contextmanager
def hostile_decimal_context():
    with decimal.localcontext() as ctx:
        ctx.prec = 5
        ctx.rounding = decimal.ROUND_FLOOR
        ctx.traps[decimal.FloatOperation] = True
        yield ctx


def test_markup_rounds_half_up_to_the_cent():
    assert P.apply_markup(Decimal("0.15"), Decimal("10")) == Decimal("0.17")     # 0.165: banker's would give 0.16
    assert P.apply_markup(Decimal("100.00"), Decimal("15")) == Decimal("115.00")
    assert P.apply_markup(Decimal("0.01"), Decimal("0")) == Decimal("0.01")
    assert P.fmt(Decimal("0.005")) == "0.01" and P.fmt(Decimal("0.004")) == "0.00"


def test_large_markup_is_exact_and_ignores_the_ambient_context():
    big = Decimal("999999999999.99")
    expected = P.apply_markup(big, Decimal("15"))
    assert expected == Decimal("1149999999999.99")                               # 1149999999999.9885 half-up
    with hostile_decimal_context():
        assert P.apply_markup(big, Decimal("15")) == expected
        assert P.fmt(Decimal("123456789.125")) == "123456789.13"


def test_property_markup_matches_exact_rational_arithmetic():
    from fractions import Fraction
    rng = random.Random(20261211)
    for _ in range(5_000):
        cents = rng.randint(1, 10 ** rng.randint(1, 15))
        pct = Decimal(rng.randint(0, 10_000)) / 100                              # 0.00 .. 100.00 percent
        exact = Fraction(cents, 100) * (1 + Fraction(str(pct)) / 100)
        scaled = exact * 100
        whole, rem = divmod(scaled.numerator, scaled.denominator)
        want = whole + (1 if 2 * rem >= scaled.denominator else 0)               # half-up on a positive value
        with hostile_decimal_context():
            got = P.apply_markup(Decimal(cents).scaleb(-2, context=P.MONEY_CONTEXT), pct)
        assert got == Decimal(want).scaleb(-2, context=P.MONEY_CONTEXT)
