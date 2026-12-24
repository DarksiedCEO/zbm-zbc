"""Exact money (money lane, Dec 11 2026; docs/money/exact-money-inventory.md).

Property tests (seeded, stdlib only: no new dependency), boundary values, "no float on the path" checks and
end-to-end runs from the real entrypoints (StoreService.sync and the HTTP routes -> rr_report). Fake data only.
"""

from __future__ import annotations

import ast
import decimal
import inspect
import json
import random
import subprocess
import sys
import textwrap
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

import rr_report
from _store_fakes import FakeShopify, allocation, code_app, money, order
from agents import discount_misuse
from store_connector import shopify_models as m
from store_connector import translate as translate_mod
from store_connector.translate import translate
from test_store_api_report import AUTH, client, simulate_scan, store  # noqa: F401  (fixtures)
from test_store_connector import _service
from zbm_schema import AffiliateAttribution, DiscountApplication, Order
from zbm_schema import money as zm
from zbm_schema.money import (MAX_CENTS, MAX_MONEY, CurrencyError, MoneyRangeError, format_money, from_cents,
                              parse_decimal_amount, sum_money, to_cents, to_money)

SEED = 20261211
N = 20_000


def _random_cents(rng: random.Random) -> int:
    """Cents spread over every magnitude (uniform digit count), signed, plus the edges."""
    pick = rng.random()
    if pick < 0.05:
        return rng.choice([0, 1, -1, 99, 100, -100, MAX_CENTS, -MAX_CENTS, MAX_CENTS - 1])
    digits = rng.randint(1, 17)
    n = rng.randint(0, 10 ** digits - 1)
    return min(n, MAX_CENTS) * rng.choice((1, -1))


@contextmanager
def hostile_decimal_context():
    """The ambient context a careless caller could leave behind: 5 digits, rounding toward floor, and any mixing
    of Decimal with float trapped. Exact money code must not notice it."""
    with decimal.localcontext() as ctx:
        ctx.prec = 5
        ctx.rounding = decimal.ROUND_FLOOR
        ctx.traps[decimal.FloatOperation] = True
        ctx.traps[decimal.Inexact] = False
        yield ctx


# ---- properties ------------------------------------------------------------------------------------------------

def test_property_cents_round_trip_through_decimal_wire_and_platform_text():
    rng = random.Random(SEED)
    for _ in range(N):
        n = _random_cents(rng)
        d = from_cents(n)
        assert to_cents(d) == n
        assert d.as_tuple().exponent == -2 and not (d.is_zero() and d.is_signed())
        if n >= 0:
            wire = format_money(d)
            assert wire == f"{n // 100}.{n % 100:02d}"
            assert to_money(wire) == d and to_cents(to_money(wire)) == n
            assert parse_decimal_amount(wire, "USD") == d
            # Shopify writes "10" and "10.5" for 10.00 and 10.50; both read to the same cents.
            short = wire.rstrip("0").rstrip(".") if n % 100 else str(n // 100)
            assert parse_decimal_amount(short, "USD") == d


def test_property_sums_never_drift_and_match_integer_arithmetic():
    rng = random.Random(SEED + 1)
    float_drifted = False
    for _ in range(2_000):
        k = rng.randint(1, 60)
        cents = [rng.randint(-10 ** rng.randint(1, 9), 10 ** rng.randint(1, 9)) for _ in range(k)]
        values = [from_cents(c) for c in cents]
        total = sum_money(values)
        assert to_cents(total) == sum(cents)
        assert sum_money(reversed(values)) == total                     # order never matters
        assert sum_money(values + [-v for v in values]) == Decimal("0.00")
        acc = 0.0
        for v in values:                                  # naive float accumulation (sum() compensates on 3.12+)
            acc += float(v)
        if acc != float(total):
            float_drifted = True
    # Sanity: the same sums in binary float DO drift, so the property above is not vacuous.
    assert float_drifted
    acc = 0.0
    for _ in range(10):
        acc += 0.1
    assert sum_money([Decimal("0.10")] * 10) == Decimal("1.00") and acc != 1.0


def test_property_results_do_not_depend_on_the_ambient_context():
    rng = random.Random(SEED + 2)
    cases = [_random_cents(rng) for _ in range(3_000)]
    expected = [(from_cents(n), sum_money([from_cents(n), from_cents(-(n // 3))])) for n in cases]
    with hostile_decimal_context():
        for n, (d, s) in zip(cases, expected):
            assert from_cents(n) == d and to_cents(d) == n
            assert sum_money([from_cents(n), from_cents(-(n // 3))]) == s
            if n >= 0:
                assert parse_decimal_amount(format_money(d), "USD") == d


# ---- no float on the path ----------------------------------------------------------------------------------------

def test_float_inputs_are_refused_by_the_exact_helpers():
    for bad in (1.5, 0.1, float("nan")):
        with pytest.raises(ValueError):
            to_cents(bad)
        with pytest.raises(ValueError):
            from_cents(bad)
        with pytest.raises(ValueError):
            parse_decimal_amount(bad, "USD")
    for bad in (True, None, "100"):
        with pytest.raises(ValueError):
            from_cents(bad)


# ---- boundaries ---------------------------------------------------------------------------------------------------

def test_half_cent_rounds_half_up_when_computed_and_is_refused_when_parsed():
    # The repo rule (ADR 0003): computed values round HALF_UP. These cases tell it from banker's rounding.
    assert to_money(Decimal("0.005")) == Decimal("0.01")
    assert to_money(Decimal("0.004")) == Decimal("0.00")
    assert to_money(Decimal("0.015")) == Decimal("0.02")
    assert to_money(Decimal("0.025")) == Decimal("0.03")          # half-even would give 0.02
    assert to_money(Decimal("2.675")) == Decimal("2.68")
    # A platform amount is never rounded: more than two decimals is refused.
    for text in ("0.005", "1.005", "0.000", "10.500"):
        with pytest.raises(ValueError):
            parse_decimal_amount(text, "USD")
    # to_cents never rounds either.
    with pytest.raises(ValueError):
        to_cents(Decimal("0.005"))
    assert to_cents(Decimal("1.0000")) == 100 and to_cents(Decimal("1E+2")) == 10000


def test_large_totals_at_and_past_the_bound():
    assert parse_decimal_amount("999999999999999.99", "USD") == MAX_MONEY
    assert to_cents(MAX_MONEY) == MAX_CENTS and from_cents(MAX_CENTS) == MAX_MONEY
    assert sum_money([MAX_MONEY, Decimal("-0.01"), Decimal("0.01")]) == MAX_MONEY
    with pytest.raises(MoneyRangeError):
        sum_money([MAX_MONEY, Decimal("0.01")])
    with pytest.raises(MoneyRangeError):
        from_cents(MAX_CENTS + 1)
    with pytest.raises(MoneyRangeError):
        to_cents(Decimal("1000000000000000.00"))
    with pytest.raises(ValueError):
        parse_decimal_amount("1000000000000000", "USD")              # 16 integer digits


def test_negative_refunds_are_exact_and_zero_is_never_signed():
    assert to_cents(Decimal("-0.01")) == -1 and from_cents(-1) == Decimal("-0.01")
    assert sum_money([Decimal("100.00"), Decimal("-25.50"), Decimal("-74.50")]) == Decimal("0.00")
    z = sum_money([Decimal("-0.01"), Decimal("0.01")])
    assert str(z) == "0.00" and not z.is_signed()
    assert sum_money([Decimal("49.99"), Decimal("-50.00")]) == Decimal("-0.01")
    # A platform "-0.00" is zero (unsigned); any other negative amount is refused.
    for text in ("-0", "-0.0", "-0.00"):
        d = parse_decimal_amount(text, "USD")
        assert d == 0 and str(d) == "0.00" and not d.is_signed()
    for text in ("-0.01", "-1", "-10.00"):
        with pytest.raises(ValueError):
            parse_decimal_amount(text, "USD")


@pytest.mark.parametrize("currency", ["EUR", "CAD", "usd", "US", "", None, 840])
def test_multi_currency_is_refused(currency):
    with pytest.raises(CurrencyError):
        parse_decimal_amount("10.00", currency)
    assert translate_mod._usd(m.MoneyV2(amount="10.00", currencyCode="EUR")) is None


@pytest.mark.parametrize("text", [" 1.00", "1.00 ", "1.00\n", "1e2", "1E2", "1_000.00", "1,000.00", "+1.00", "1.",
                                  ".5", "", "0x10", "NaN", "Infinity", "١.٠٠", "１.00", "1.0.0"])
def test_malformed_platform_text_is_refused(text):
    with pytest.raises(ValueError):
        parse_decimal_amount(text, "USD")


def test_non_finite_and_non_cent_values_are_refused_as_value_errors():
    for bad in (Decimal("NaN"), Decimal("-NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(ValueError):                   # never decimal.InvalidOperation (an ArithmeticError)
            to_cents(bad)
    with pytest.raises(ValueError, match="finite"):       # not "must not be negative": the right reason
        to_money(Decimal("-Infinity"))
    with pytest.raises(ValueError, match="finite"):
        to_money(Decimal("-NaN"))
    for bad, why in ((Decimal("0.001"), "whole number of cents"), (Decimal("12.3456"), "whole number of cents")):
        with pytest.raises(ValueError, match=why):
            to_cents(bad)
    assert to_cents(Decimal("12.30")) == 1230 and to_cents(Decimal("12.3")) == 1230 and to_cents(Decimal("12")) == 1200
    assert to_cents(Decimal("0E-10")) == 0 and to_cents(Decimal("1.2300000000")) == 123


def test_padded_negative_zero_at_the_length_limit_reads_as_zero_and_huge_text_is_refused_fast():
    assert parse_decimal_amount("-000000000000000.00", "USD") == Decimal("0.00")      # 19 characters
    assert parse_decimal_amount("999999999999999.99", "USD") == MAX_MONEY
    with pytest.raises(ValueError):
        parse_decimal_amount("1" * 5_000_000, "USD")
    with pytest.raises(ValueError):
        parse_decimal_amount("0.00" + " " * 5_000_000, "USD")


def test_error_messages_never_echo_a_huge_or_hostile_value():
    """Hostile input (rt-gremlin): a rejected value is described, never repr()'d in full, in every error."""
    p = zm._preview
    assert p("A" * 40) == repr("A" * 32) + "..." and p("A" * 32) == repr("A" * 32)
    assert p(10 ** 19) == repr(10 ** 19) and p(-(10 ** 19)) == repr(-(10 ** 19))
    assert p(10 ** 20) == "a very large integer" and p(-(10 ** 20)) == "a very large integer"
    assert p(1.5) == "1.5" and p(9.9e19) == repr(9.9e19)
    assert p(1e20) == "a float" and p(float("nan")) == "a float" and p(float("inf")) == "a float"
    assert p(Decimal("1.005")) == "Decimal('1.005')" and p(Decimal("9E+19")) == "Decimal('9E+19')"
    assert p(Decimal("1E+20")) == "a Decimal" and p(Decimal("NaN")) == "a Decimal"
    assert p(None) == "a NoneType" and p([1]) == "a list"
    with pytest.raises(ValueError) as e:
        to_money("9" * 100_000)
    assert len(str(e.value)) < 300


def test_shopify_short_forms_read_exactly():
    assert parse_decimal_amount("10", "USD") == Decimal("10.00")
    assert parse_decimal_amount("10.5", "USD") == Decimal("10.50")
    assert parse_decimal_amount("0.1", "USD") == Decimal("0.10")
    assert parse_decimal_amount("007.10", "USD") == Decimal("7.10")   # Shopify never pads, but it is still exact


# ---- the report boundary (scan file -> client report) --------------------------------------------------------------

def _scan(amount) -> dict:
    cov = {"shop": "acme-store", "api_version": "2026-10", "taken_at": "2026-10-24T12:00:00+00:00",
           "window": {"lookback_days": 30, "truncated_by": None, "oldest_order_read": "2026-09-24T12:00:00+00:00",
                      "newest_order_read": "2026-10-24T12:00:00+00:00"},
           "counts": {}, "customer_data": "none", "agents": {"discount-misuse-v1": {"covered": True, "why": "x"}}}
    f = {"client_id": "acme", "entity_id": "shopify-order-1", "finding_id": "f1", "agent_id": "discount-misuse-v1",
         "cause_description": "2 discount codes stacked on one order (SAVE10, TAKE5)", "methodology": "m",
         "evidence_class": "OBSERVED",
         "recoverable_value": {"amount_usd": amount, "classification": "observed", "confidence": "high"}}
    return {"scan_id": "s", "client_id": "acme", "as_of": "2026-10-24T12:00:00Z", "data_source": "shopify:snap-x",
            "non_live_data_source": False, "agents_run": ["discount-misuse-v1"],     # integration-7 input contract (Q-SF1-1)
            "store_coverage": cov, "store_snapshot_id": "snap-x", "findings": [f],
            "ledger_verify": {"valid": True}}


@pytest.mark.parametrize("amount", ["-5.00", "1E+3", "1_000.00", " 12.30", "12.3", "12.345", "NaN", "Infinity",
                                    "-0.00", "1000000000000000.00", 12.3, 12, None, ["12.30"]])
def test_report_refuses_non_canonical_money_with_its_own_error(amount):
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(_scan(amount))


def test_report_figures_are_exact_and_ignore_the_ambient_context():
    normal = rr_report.build_report(_scan("12345678.63"))
    with hostile_decimal_context():
        hostile = rr_report.build_report(_scan("12345678.63"))
        md = rr_report.render_markdown(hostile)
    assert hostile == normal
    assert normal["agents"][0]["observed_usd_in_window"] == "12345678.63"
    # 12345678.63 x 365 / 30 = 150205756.665 exactly: half-up gives .67 (banker's rounding would give .66).
    assert normal["projections"][0]["amount_usd"] == "150205756.67"
    assert "$12,345,678.63" in md


# ---- end to end: Shopify text -> connector -> snapshot -> agent -> report ------------------------------------------

def _odd_text_orders() -> list:
    """Amounts written the way Shopify writes them ("33.3", "0.1", "5") and sums binary float gets wrong."""
    dimes = [{"sku": f"D{i}", "quantity": 1, "originalUnitPriceSet": money("0.1")} for i in range(10)]
    return [
        order(1, lines=[{"sku": "A", "quantity": 3, "originalUnitPriceSet": money("33.3")}],
              codes=[code_app("SAVE10", pct=10.0), code_app("TAKE5", amount="5")]),
        order(2, lines=dimes + [{"sku": "B", "quantity": 1, "originalUnitPriceSet": money("99")}],
              codes=[code_app("SAVE10", pct=10.0), code_app("TAKE5", amount="5")]),
        order(3, lines=[{"sku": "C", "quantity": 1, "originalUnitPriceSet": money("10.00", "EUR")}]),
        order(4, lines=[{"sku": "Z", "quantity": 1, "originalUnitPriceSet": money("-0.00")},
                        {"sku": "E", "quantity": 1, "originalUnitPriceSet": money("20")},
                        {"sku": "F", "quantity": 1, "originalUnitPriceSet": money("12345.6")}]),
    ]


def _pipeline(tmp_path):
    tmp_path.mkdir()
    fake = FakeShopify(orders=_odd_text_orders())
    svc = _service(tmp_path, fake)
    out = svc.sync("acme")
    body = json.loads(svc.snapshot("acme"))
    orders = [Order.model_validate(o) for o in body["orders"]]
    findings = discount_misuse.detect(orders, client_id="acme")
    return out, body, findings


def test_end_to_end_store_sync_is_exact_and_identical_under_a_hostile_context(tmp_path):
    out, body, findings = _pipeline(tmp_path / "a")
    with hostile_decimal_context():
        out_h, body_h, findings_h = _pipeline(tmp_path / "b")
    assert out["orders_read"] == 4 and out["orders_analysed"] == 3
    assert body["coverage"]["counts"]["orders_excluded"] == {"money_format_or_currency": 1}
    prices = {li["sku"]: li["unit_price_usd"] for o in body["orders"] for li in o["line_items"]}
    assert prices["A"] == "33.30" and prices["D0"] == "0.10" and prices["B"] == "99.00" and prices["E"] == "20.00"
    assert prices["F"] == "12345.60"                      # 7 significant digits: more than the hostile precision
    assert "Z" not in prices                              # "-0.00" read as a zero-value line, dropped as before
    # Order 1: 3 x 33.30 = 99.90; SAVE10 = 9.99, TAKE5 = 5.00; stack 14.99, best single code 9.99 -> 5.00 beyond it.
    # Order 2: 10 x 0.10 + 99.00 = 100.00 exactly (float: 99.99999999999999 + ...); same arithmetic -> 5.00.
    amounts = sorted(f.recoverable_value.amount_usd for f in findings)
    assert amounts == [Decimal("5.00"), Decimal("5.00")]
    subtotals = sorted(Order.model_validate(o).subtotal_usd for o in body["orders"])
    assert subtotals == [Decimal("99.90"), Decimal("100.00"), Decimal("12365.60")]
    # Same bytes and same findings whatever context the caller left behind.
    for k in ("orders", "coverage"):
        assert body_h[k] == body[k]
    def dump(fs):                                         # detected_at is the wall clock, not money
        return [f.model_dump(mode="json", exclude={"detected_at"}) for f in fs]
    assert dump(findings_h) == dump(findings)


def test_end_to_end_http_routes_to_client_report(client, store):  # noqa: F811  (fixtures)
    nodes = _odd_text_orders()
    for i, n in enumerate(nodes):
        n["createdAt"] = f"2026-09-{i + 1:02d}T10:00:00Z"
    store.fake.shops["acme-store"] = nodes
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = simulate_scan(client, "acme")
    figures = sorted(f["recoverable_value"]["amount_usd"] for f in scan["findings"] if f["recoverable_value"])
    assert figures == ["5.00", "5.00"]                    # strings on the wire, never JSON numbers
    rep = rr_report.build_report(scan)
    disc = next(a for a in rep["agents"] if a["agent_id"] == "discount-misuse-v1")
    assert disc["estimated_usd_in_window"] == "10.00"
    md = rr_report.render_markdown(rep)
    assert "est. $5.00" in md


def test_translate_refuses_a_non_usd_amount_inside_a_usd_order():
    node = order(9, lines=[{"sku": "A", "quantity": 1, "originalUnitPriceSet": money("10.00")},
                           {"sku": "B", "quantity": 1, "originalUnitPriceSet": money("10.00", "CAD")}])
    orders, counts = translate([m.OrderNode.model_validate_json(json.dumps(node))])
    assert orders == [] and counts["orders_excluded"] == {"money_format_or_currency": 1}


def test_module_keeps_one_rounding_rule():
    assert zm.MONEY_CONTEXT.rounding == decimal.ROUND_HALF_UP and zm.CURRENCY == "USD"


# =====================================================================================================================
# Round 2 (red team money-a24ca9d). Rules first (Falcon doctrine); these were committed on their own in 5670e4c.
# Exact money, round 2 (money lane, Dec 11 2026; red team money-a24ca9d). Rules first (Falcon doctrine).
#
# Rules pinned here:
#   R1 conservation: every order read is analysed, or excluded under exactly one disclosed reason; nothing is lost
#      (kills every `continue`->`break` and counter mutant in translate as a class).
#   R2 per-order failure: one corrupt order never fails the whole store read (gremlin C2, p40).
#   R3 the code rules: zero-value codes (percent or fixed) and non-USD codes are excluded with their reason; codes
#      worth one cent or one dollar are kept; SKUs outside 1..64 printable characters are blanked, never kept.
#   R4 bounded work: to_cents refuses or answers at once whatever the Decimal's exponent (siphon, p51).
#   R5 exact rates: a JSON rate a binary double cannot hold exactly is refused, never silently cut (MQ-1, p34).
#   R6 no float on the exact path: the source check catches float, true division and float-returning modules.
# Fake data only.
# =====================================================================================================================

SRC = Path(__file__).resolve().parents[1] / "src"
BIG = "600000000000000.00"            # 15 integer digits: inside the MoneyV2 pattern and the money bound


def _t(nodes: list):
    return translate([m.OrderNode.model_validate_json(json.dumps(n)) for n in nodes])


def _good(n: int) -> dict:
    return order(n, codes=[code_app("SAVE10", pct=10.0), code_app("TAKE5", amount="5.00")])


def _cad_code(code: str = "CAD5") -> dict:
    app = code_app(code, amount="5.00")
    app["value"]["currencyCode"] = "CAD"
    return app


# ---- R3: each code / SKU rule, with its reason ----------------------------------------------------------------------

def test_zero_percent_code_is_excluded_with_its_reason():
    orders, counts = _t([order(1, codes=[code_app("ZERO", pct=0.0)])])
    assert orders == [] and counts["orders_excluded"] == {"zero_value_code": 1}


def test_zero_percent_code_next_to_a_good_code_still_excludes_the_order():
    orders, counts = _t([order(1, codes=[code_app("SAVE10", pct=10.0), code_app("ZERO", pct=0.0)])])
    assert orders == [] and counts["orders_excluded"] == {"zero_value_code": 1}


def test_non_usd_fixed_code_is_excluded_with_its_reason_and_never_crashes_the_read():
    orders, counts = _t([order(1, codes=[_cad_code()]), _good(2)])
    assert [o.order_id for o in orders] == ["shopify-order-5002"]
    assert counts["orders_excluded"] == {"money_format_or_currency": 1}


@pytest.mark.parametrize("amount", ["0.00", "0", "-0.00"])
def test_zero_fixed_code_is_excluded_with_its_reason(amount):
    orders, counts = _t([order(1, codes=[code_app("NIL", amount=amount)])])
    assert orders == [] and counts["orders_excluded"] == {"zero_value_code": 1}


@pytest.mark.parametrize("amount,cents", [("0.01", 1), ("1.00", 100), ("1", 100), ("1.01", 101)])
def test_codes_worth_a_cent_or_a_dollar_are_kept_exactly(amount, cents):
    orders, counts = _t([order(1, codes=[code_app("SMALL", amount=amount)])])
    assert counts["orders_excluded"] == {} and len(orders) == 1
    (d,) = orders[0].discounts
    assert to_cents(d.amount_off_usd) == cents and to_cents(d.recorded_usd) == cents


@pytest.mark.parametrize("pct", [0.01, 1.0, 100.0])
def test_small_and_full_percent_codes_are_kept(pct):
    orders, counts = _t([order(1, codes=[code_app("P", pct=pct)])])
    assert counts["orders_excluded"] == {} and orders[0].discounts[0].percent_off == pct


@pytest.mark.parametrize("sku,kept", [
    ("A" * 64, "A" * 64),           # the limit itself is kept
    ("A" * 65, ""),                 # one over is blanked, never truncated or kept
    ("A" * 1024, ""),
    ("BAD\nSKU", ""),               # not printable
    ("\x00", ""),
    ("", ""),
    (None, ""),
    ("SKU-1", "SKU-1"),
])
def test_sku_is_kept_only_when_it_is_1_to_64_printable_characters(sku, kept):
    node = order(1, lines=[{"sku": sku, "quantity": 1, "originalUnitPriceSet": money("10.00")}])
    orders, counts = _t([node])
    assert counts["orders_excluded"] == {} and [li.sku for li in orders[0].line_items] == [kept]


def test_discount_applications_over_cap_is_counted_once_and_later_orders_are_still_read():
    capped = _good(1)
    capped["discountApplications"]["pageInfo"]["hasNextPage"] = True
    orders, counts = _t([capped, _good(2), _good(3)])
    assert counts["orders_excluded"] == {"discount_applications_over_cap": 1}
    assert [o.order_id for o in orders] == ["shopify-order-5002", "shopify-order-5003"]


def test_running_per_code_sum_past_the_bound_is_excluded_as_a_money_format_error():
    hostile = order(1, codes=[code_app("A", amount="5.00")],
                    lines=[{"sku": "H", "quantity": 1, "originalUnitPriceSet": money("10.00")}],
                    allocations=[[allocation(0, BIG), allocation(0, BIG)]], total_discounts="999999999999999.99")
    orders, counts = _t([hostile, _good(2)])
    assert counts["orders_excluded"] == {"money_format_or_currency": 1} and len(orders) == 1


# ---- R2: one corrupt order never fails the whole read (gremlin C2; probe p40) --------------------------------------

def _p40_nodes() -> tuple[list, list]:
    hostile = order(99, codes=[code_app("A", amount="5.00"), code_app("B", amount="5.00")],
                    lines=[{"sku": "H", "quantity": 1, "originalUnitPriceSet": money("10.00")}],
                    allocations=[[allocation(0, BIG), allocation(1, BIG)]], total_discounts="999999999999999.99")
    good = [_good(i) for i in (1, 2, 3)]
    return good, good + [hostile]


def test_allocations_summing_past_the_bound_exclude_only_that_order():
    good, nodes = _p40_nodes()
    orders, counts = _t(nodes)
    assert len(orders) == len(good)
    assert counts["orders_excluded"] == {"discount_total_mismatch": 1}


def test_allocations_summing_past_the_bound_do_not_fail_the_store_sync(tmp_path):
    good, nodes = _p40_nodes()
    svc = _service(tmp_path, FakeShopify(orders=nodes))
    out = svc.sync("acme")
    assert out["orders_read"] == 4 and out["orders_analysed"] == 3
    body = json.loads(svc.snapshot("acme"))
    assert body["coverage"]["counts"]["orders_excluded"] == {"discount_total_mismatch": 1}


def test_an_unexpected_schema_refusal_excludes_one_order_and_says_why(monkeypatch):
    real = translate_mod._discount

    def planted(app):          # a planted failure deep inside one order's translation
        if app.code == "BOOM":
            raise ValueError("planted")
        return real(app)

    monkeypatch.setattr(translate_mod, "_discount", planted)
    orders, counts = _t([_good(1), order(2, codes=[code_app("BOOM", amount="5.00")]), _good(3)])
    assert [o.order_id for o in orders] == ["shopify-order-5001", "shopify-order-5003"]
    assert counts["orders_excluded"] == {"schema_refused": 1}


@pytest.mark.parametrize("line", [
    {"sku": "Z", "quantity": 0, "originalUnitPriceSet": money("10.00")},      # zero quantity
    {"sku": "Z", "quantity": 3, "originalUnitPriceSet": money("0.00")},       # zero price
])
def test_a_zero_value_line_is_dropped_and_counted_and_the_order_is_still_analysed(line):
    node = order(1, lines=[line, {"sku": "A", "quantity": 1, "originalUnitPriceSet": money("10.00")}])
    orders, counts = _t([node])
    assert counts["orders_excluded"] == {} and counts["line_items_dropped_zero_value"] == 1
    assert [li.sku for li in orders[0].line_items] == ["A"]


def test_translated_orders_are_never_marked_as_already_recovered():
    orders, _ = _t([_good(1), order(2)])
    assert [o.recovery_attempted for o in orders] == [False, False]
    assert {o.customer_id for o in orders} == {translate_mod.CUSTOMER_NOT_COLLECTED}


def test_an_order_the_schema_refuses_is_excluded_and_its_zero_value_lines_still_count():
    """Order() refuses a subtotal past the money bound: that order is schema_refused (as on a24ca9d), the zero-value
    line read before it is still counted, and the next order is analysed."""
    huge = order(1, lines=[{"sku": "Z", "quantity": 1, "originalUnitPriceSet": money("0.00")},
                           {"sku": "H", "quantity": 2, "originalUnitPriceSet": money("999999999999999.99")}])
    orders, counts = _t([huge, _good(2)])
    assert counts["orders_excluded"] == {"schema_refused": 1} and counts["line_items_dropped_zero_value"] == 1
    assert [o.order_id for o in orders] == ["shopify-order-5002"]


# ---- R1: conservation over long random sequences -------------------------------------------------------------------

def _kind(kind: str, n: int) -> tuple[dict, str | None]:
    """(a node of this kind, the one reason it must be excluded under, or None if it must be analysed)."""
    if kind == "good":
        return _good(n), None
    if kind == "plain":
        return order(n), None
    if kind == "cent_code":
        return order(n, codes=[code_app("C", amount="0.01")]), None
    if kind == "dollar_code":
        return order(n, codes=[code_app("D", amount="1.00")]), None
    if kind == "long_sku":
        return order(n, lines=[{"sku": "S" * 65, "quantity": 1, "originalUnitPriceSet": money("3.00")}]), None
    if kind == "test":
        return order(n, test=True), "test_order"
    if kind == "cancelled":
        return order(n, cancelled=True), "cancelled"
    if kind == "partially_refunded":
        return order(n, status="PARTIALLY_REFUNDED"), "partially_refunded"
    if kind == "pending":
        return order(n, status="PENDING"), "financial_status_pending"
    if kind == "refund":
        return order(n, refunded="1.00"), "refund_recorded"
    if kind == "lines_cap":
        return order(n, more_lines=True), "line_items_over_cap"
    if kind == "apps_cap":
        node = _good(n)
        node["discountApplications"]["pageInfo"]["hasNextPage"] = True
        return node, "discount_applications_over_cap"
    if kind == "edited":
        return order(n, edited=True), "order_edited"
    if kind == "zero_pct":
        return order(n, codes=[code_app("Z", pct=0.0)]), "zero_value_code"
    if kind == "zero_fixed":
        return order(n, codes=[code_app("Z", amount="0.00")]), "zero_value_code"
    if kind == "cad_code":
        return order(n, codes=[_cad_code()]), "money_format_or_currency"
    if kind == "bound_sum":
        return order(n, codes=[code_app("A", amount="5.00"), code_app("B", amount="5.00")],
                     lines=[{"sku": "H", "quantity": 1, "originalUnitPriceSet": money("10.00")}],
                     allocations=[[allocation(0, BIG), allocation(1, BIG)]],
                     total_discounts="999999999999999.99"), "discount_total_mismatch"
    raise AssertionError(kind)


KINDS = ["good", "plain", "cent_code", "dollar_code", "long_sku", "test", "cancelled", "partially_refunded",
         "pending", "refund", "lines_cap", "apps_cap", "edited", "zero_pct", "zero_fixed", "cad_code", "bound_sum"]


def test_property_every_order_read_is_analysed_or_excluded_under_exactly_one_reason():
    rng = random.Random(20261211)
    for _ in range(40):
        nodes, want_excluded, want_analysed = [], {}, []
        for n in range(1, rng.randint(1, 60) + 1):
            node, reason = _kind(rng.choice(KINDS), n)
            nodes.append(node)
            if reason is None:
                want_analysed.append(f"shopify-order-{node['legacyResourceId']}")
            else:
                want_excluded[reason] = want_excluded.get(reason, 0) + 1
        dup = rng.choice(nodes)               # one node delivered twice
        nodes.append(dup)
        want_excluded["duplicate_in_read"] = 1
        orders, counts = _t(nodes)
        assert [o.order_id for o in orders] == want_analysed
        assert counts["orders_excluded"] == dict(sorted(want_excluded.items()))
        assert counts["orders_read"] == len(nodes) == counts["orders_analysed"] + sum(
            counts["orders_excluded"].values())


# ---- R4: bounded work in to_cents (siphon; probe p51) --------------------------------------------------------------

@pytest.mark.parametrize("literal,expect", [
    ("0E-100000000", 0), ("0E+100000000", 0), ("-0E-999999999", 0),
    ("1E-100000000", "cents"), ("1E+100000000", "range"), ("9E-999999999", "cents"), ("1E+999999999", "range"),
    ("LONG:E-200000", 100), ("LONG:E-200003", "cents"),
], ids=lambda v: str(v)[:24])
def test_to_cents_answers_at_once_whatever_the_exponent(literal, expect):
    """Each case runs in a child with a 10 s cap; the old code needed >15 s for 0E-100000000."""
    code = textwrap.dedent("""
        import sys, time
        from decimal import Decimal
        from zbm_schema.money import to_cents, MoneyRangeError
        v = Decimal(sys.stdin.read())
        t = time.monotonic()
        try:
            out = str(to_cents(v))
        except MoneyRangeError:
            out = "range"
        except ValueError as e:
            out = "cents" if "whole number of cents" in str(e) else "other:" + str(e)[:60]
        print(out, time.monotonic() - t)
    """)
    if literal.startswith("LONG:"):                       # a 200,001-digit coefficient
        literal = "1" + "0" * 200_000 + literal[5:]
    r = subprocess.run([sys.executable, "-B", "-c", code], input=literal, capture_output=True, text=True, timeout=10,
                       env={"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr[-400:]
    out, seconds = r.stdout.split()
    assert out == str(expect)
    assert float(seconds) < 1.0


def test_to_cents_values_unchanged_for_ordinary_amounts():
    for text, cents in (("12.30", 1230), ("12.3", 1230), ("12", 1200), ("1E+2", 10000), ("1.0000", 100),
                        ("0E-10", 0), ("-0.01", -1), ("999999999999999.99", zm.MAX_CENTS), ("0.10", 10)):
        assert to_cents(Decimal(text)) == cents
    with pytest.raises(MoneyRangeError):
        to_cents(Decimal("1000000000000000"))
    with pytest.raises(ValueError, match="whole number of cents"):
        to_cents(Decimal("0.001"))


# ---- R5: exact rates on the wire (MQ-1; probe p34_mq1) -------------------------------------------------------------

INEXACT = ["49.9999999999999999", "0.1000000000000000055511151231257827", "12.50000000000000001", "1e-400",
           "1E-330", "33.3333333333333333333",
           "9.845756703740103", "874880355.8557902"]   # 16 digits: the fewest a cut can need (DBL_DIG = 15)
EXACT = ["12.5", "33.333333333333336", "15", "0.01", "99.99", "1e-05", "1E-5", "100", "0", "0.0", "1.5e1",
         "1e-20", "1.2345678901234568e-10", "9.84575670374010"]


@pytest.mark.parametrize("text", INEXACT)
def test_a_rate_a_double_cannot_hold_is_refused_not_cut(text):
    with pytest.raises(ValidationError):
        DiscountApplication.model_validate_json('{"code": "X", "percent_off": %s}' % text)
    with pytest.raises(ValidationError):
        AffiliateAttribution.model_validate_json(
            '{"affiliate_id": "a1", "commission_rate_percent": %s, "click_timestamp": "2026-10-01T00:00:00Z", '
            '"order_timestamp": "2026-10-01T01:00:00Z", "attribution_window_hours": 24}' % text)


@pytest.mark.parametrize("text", EXACT)
def test_every_rate_a_double_can_hold_is_kept_exactly(text):
    d = DiscountApplication.model_validate_json('{"code": "X", "percent_off": %s}' % text)
    assert Decimal(str(d.percent_off)) == Decimal(text)


def _order_json(pct_text: str) -> str:
    return ('{"order_id": "o1", "customer_id": "c1", "placed_at": "2026-10-01T00:00:00Z", "status": "paid", '
            '"line_items": [{"sku": "A", "unit_price_usd": "0.05", "quantity": 1}], '
            '"discounts": [{"code": "HALF", "percent_off": %s}], "source_platform": "shopify"}' % pct_text)


def test_a_nested_inexact_rate_is_refused_by_the_order_and_by_the_http_api(client):  # noqa: F811
    with pytest.raises(ValidationError):
        Order.model_validate_json(_order_json("49.9999999999999999"))
    assert Order.model_validate_json(_order_json("50")).discounts[0].percent_off == 50.0
    bad = '{"client_id": "acme", "orders": [%s]}' % _order_json("49.9999999999999999")
    r = client.post("/agents/discount-misuse/detect", content=bad,
                    headers={**AUTH, "Content-Type": "application/json"})
    assert r.status_code == 422
    assert "49.99" not in r.text                        # the 422 never echoes the input
    ok = '{"client_id": "acme", "orders": [%s]}' % _order_json("50")
    assert client.post("/agents/discount-misuse/detect", content=ok,
                       headers={**AUTH, "Content-Type": "application/json"}).status_code == 200


def test_inexact_number_check_is_not_fooled_by_strings_and_ignores_non_json():
    zm.refuse_inexact_json_numbers('{"code": "49.9999999999999999", "id": "123e4567-e89b"}')   # strings: fine
    zm.refuse_inexact_json_numbers(b'{"x": 12.5, "y": [1, 2.25, -0.0]}')
    zm.refuse_inexact_json_numbers(b"not json 49.9999999999999999")   # not JSON: the model gives its own error
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers(b'{"a": {"b": [1, 49.9999999999999999]}}')
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers('[1e400]')       # overflows a double to infinity
    with pytest.raises(zm.InexactNumberError):
        zm.refuse_inexact_json_numbers('[-1e-400]')     # underflows to zero


@pytest.mark.parametrize("raw", ['{"x": 12.5, "y": "abc", "n": [1, 2, 3]}', b'{"x": 12.5, "n": [1, 2.25]}',
                                 bytearray(b'{"x": 0.1}'), None, {"x": 1}, 12.5])
def test_a_body_without_a_suspect_number_is_never_parsed_twice(raw, monkeypatch):
    """The prefilter is the fast path for large bodies (up to 40 MiB): nothing suspect -> no second JSON parse."""
    def parse_again(*a, **k):
        raise AssertionError("parsed a body that holds no suspect number")
    monkeypatch.setattr(zm.json, "loads", parse_again)
    zm.refuse_inexact_json_numbers(raw)


def test_mq1_probe_figure_cannot_be_produced():
    """p34_mq1: 49.9999999999999999% of $0.05 used to give $0.03 (exact: $0.02); the rate is now refused."""
    with pytest.raises(ValidationError):
        DiscountApplication.model_validate_json('{"code": "HALF", "percent_off": 49.9999999999999999}')
    assert zm.percent_of(Decimal("0.05"), Decimal("49.9999999999999999")) == Decimal("0.02")


# ---- R6: no float on the exact path (widened, counterfeit note) ---------------------------------------------------

FLOAT_MODULES = {"math", "statistics", "numpy", "np", "random", "time"}


def _is_money_context(e: ast.expr) -> bool:
    """`money_context()` or `localcontext(MONEY_CONTEXT)` (any module prefix)."""
    if not isinstance(e, ast.Call):
        return False
    name = e.func.attr if isinstance(e.func, ast.Attribute) else getattr(e.func, "id", "")
    if name == "money_context":
        return True
    return name == "localcontext" and len(e.args) == 1 and (
        getattr(e.args[0], "id", None) == "MONEY_CONTEXT" or getattr(e.args[0], "attr", None) == "MONEY_CONTEXT")


def float_sources(source: str) -> list[str]:
    """Every way the given source could make a binary float: the name `float`, a float literal, true division,
    a float-returning dunder, a call into a float-returning module, or json parsing without a parse_float hook."""
    tree = ast.parse(textwrap.dedent(source))
    found = []
    in_money_context = set()           # Decimal division under the explicit money context is exact by design
    for w in ast.walk(tree):
        if isinstance(w, ast.With) and any(_is_money_context(i.context_expr) for i in w.items):
            in_money_context |= {id(x) for stmt in w.body for x in ast.walk(stmt)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id == "float":
            found.append("name float")
        elif isinstance(n, ast.Constant) and type(n.value) is float:
            found.append("float literal")
        elif isinstance(n, (ast.BinOp, ast.AugAssign)) and isinstance(n.op, ast.Div) and id(n) not in in_money_context:
            found.append("true division")
        elif isinstance(n, ast.Attribute) and n.attr in ("__float__", "__truediv__", "__rtruediv__"):
            found.append(n.attr)
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in FLOAT_MODULES:
            found.append(f"{n.value.id}.{n.attr}")
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
            found += [f"import {x}" for x in mods if x.split(".")[0] in FLOAT_MODULES]
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("loads", "load") \
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "json" \
                and not any(k.arg == "parse_float" for k in n.keywords):
            found.append("json.loads without parse_float")
    return found


@pytest.mark.parametrize("planted", [
    "def f(x):\n    return float(x)\n",
    "def f(x):\n    return x * 0.5\n",
    "def f(x):\n    return x / 100\n",
    "def f(x):\n    x /= 3\n    return x\n",
    "def f(x):\n    return x.__float__()\n",
    "def f(x):\n    return math.floor(x)\n",
    "def f(x):\n    import statistics\n    return statistics.mean(x)\n",
    "def f(s):\n    return json.loads(s)\n",
])
def test_the_float_check_fails_on_each_planted_float_source(planted):
    assert float_sources(planted), planted


def test_the_float_check_allows_decimal_division_only_under_the_money_context():
    assert float_sources("def f(t):\n    with money_context():\n        return t * 365 / 30\n") == []
    assert float_sources("def f(t):\n    with localcontext(MONEY_CONTEXT):\n        return t / 3\n") == []
    assert float_sources("def f(t):\n    with localcontext():\n        return t / 3\n") == ["true division"]
    assert float_sources("def f(t):\n    with money_context():\n        pass\n    return t / 3\n") == [
        "true division"]


def test_the_float_check_passes_integer_and_decimal_code():
    assert float_sources("def f(a, b):\n    q, r = divmod(a * 100, b)\n    return q // 3 + r\n") == []
    assert float_sources("def f(s):\n    return json.loads(s, parse_float=Decimal)\n") == []


@pytest.mark.parametrize("fn", [zm.to_cents, zm.from_cents, zm.sum_money, zm.parse_decimal_amount, translate_mod._usd,
                                translate_mod._recorded_by_index, rr_report._money, rr_report._sum,
                                rr_report._annualized])
def test_no_float_source_in_the_exact_helpers(fn):
    assert float_sources(inspect.getsource(fn)) == []
