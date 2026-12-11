"""Exact money, round 2 (money lane, Dec 11 2026; red team money-a24ca9d). Rules first (Falcon doctrine).

Rules pinned here:
  R1 conservation: every order read is analysed, or excluded under exactly one disclosed reason; nothing is lost
     (kills every `continue`->`break` and counter mutant in translate as a class).
  R2 per-order failure: one corrupt order never fails the whole store read (gremlin C2, p40).
  R3 the code rules: zero-value codes (percent or fixed) and non-USD codes are excluded with their reason; codes
     worth one cent or one dollar are kept; SKUs outside 1..64 printable characters are blanked, never kept.
  R4 bounded work: to_cents refuses or answers at once whatever the Decimal's exponent (siphon, p51).
  R5 exact rates: a JSON rate a binary double cannot hold exactly is refused, never silently cut (MQ-1, p34).
  R6 no float on the exact path: the source check catches float, true division and float-returning modules.
Fake data only.
"""

from __future__ import annotations

import ast
import inspect
import json
import random
import subprocess
import sys
import textwrap
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

import rr_report
from _store_fakes import FakeShopify, allocation, code_app, money, order
from store_connector import shopify_models as m
from store_connector import translate as translate_mod
from store_connector.translate import translate
from test_store_api_report import AUTH, client  # noqa: F401  (fixture)
from test_store_connector import _service
from zbm_schema import AffiliateAttribution, DiscountApplication, Order
from zbm_schema import money as zm
from zbm_schema.money import MoneyRangeError, to_cents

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
           "1E-330", "33.3333333333333333333"]
EXACT = ["12.5", "33.333333333333336", "15", "0.01", "99.99", "1e-05", "1E-5", "100", "0", "0.0", "1.5e1"]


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
