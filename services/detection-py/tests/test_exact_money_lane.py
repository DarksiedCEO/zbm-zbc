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
from contextlib import contextmanager
from decimal import Decimal

import pytest

import rr_report
from _store_fakes import FakeShopify, code_app, money, order
from agents import discount_misuse
from store_connector import shopify_models as m
from store_connector import translate as translate_mod
from store_connector.translate import translate
from test_store_api_report import AUTH, client, simulate_scan, store  # noqa: F401  (fixtures)
from test_store_connector import _service
from zbm_schema import Order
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

@pytest.mark.parametrize("fn", [to_cents, from_cents, sum_money, parse_decimal_amount, translate_mod._usd,
                                rr_report._money, rr_report._sum, rr_report._annualized])
def test_no_float_in_the_source_of_the_exact_helpers(fn):
    tree = ast.parse(inspect.getsource(fn).lstrip())
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    consts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)]
    assert "float" not in names
    assert not any(type(c) is float for c in consts)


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
            "non_live_data_source": False, "store_coverage": cov, "store_snapshot_id": "snap-x", "findings": [f],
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
