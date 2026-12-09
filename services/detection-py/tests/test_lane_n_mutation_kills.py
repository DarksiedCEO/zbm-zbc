"""Lane N mutation kills (eng-leak-30, Dec 9 2026): tests for the survivors of mutation run 48290467788 at lane head
e84fbb3 (docs/rr/mutation-lane-n.md, MUT-N-01..33). Tests only: no production code changes.

Every expected figure is worked out by hand from docs/rr/shipping-and-fee-leaks.md, not from the code. The pipeline
tests drive the real entrypoints (POST /stores/sync with a fake Shopify -> POST /stores/snapshot -> POST
/agents/shipping-fee-leaks/detect -> rr_report) through the fixtures of tests/test_lane_n_e2e.py. The edge tests call
``agents.shipping_fee_leaks.detect``, ``store_connector.shipping_fee.translate_shipping_fee`` and the schema directly.
Fake data only: no real store, order, customer or rate.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import rr_report
from agents.shipping_fee_leaks import detect
from store_connector import shopify_models as m
from store_connector.shipping_fee import translate_shipping_fee
from test_lane_n_e2e import RULES, by_entity, gamed, lines, node, scan
from test_lane_n_e2e import client as client  # noqa: F401  (pytest fixture, re-exported for this module)
from test_lane_n_e2e import make_store as make_store  # noqa: F401  (pytest fixture, re-exported for this module)
from zbm_schema.money import MAX_MONEY
from zbm_schema.shipping_fee import (
    MAX_FLOORS,
    MAX_RULE_COUNT,
    MAX_SHIPPING_LINES,
    OrderFinancialStatus,
    RateFloor,
    ReferenceRate,
    ShipFeeOrderRecord,
    ShippingCharge,
    ShippingFeeRules,
)

DAY = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)
CLIENT = "acme"
NO_STANDARD_RATE: dict[str, Any] = {k: v for k, v in RULES.items() if k != "standard_shipping_usd"}


def _d(text: str) -> Decimal:
    return Decimal(text)


def record(n: int = 1, **kw: Any) -> ShipFeeOrderRecord:
    """A valid PAID USD record (20.00 of items, no shipping line) with ``kw`` overriding any field."""
    data: dict[str, Any] = {
        "order_id": f"shopify-order-{5000 + n}", "placed_at": DAY, "financial_status": OrderFinancialStatus.PAID,
        "cancelled": False, "edited": False, "refunded_usd": "0.00", "lines_complete": True,
        "item_value_usd": "20.00", "line_discounts_usd": "0.00", "kept_item_value_usd": "20.00",
        "units_ordered": 1, "units_kept": 1, "shipping_complete": True, "shipping_lines": [],
        "presentment_currency": "USD", "total_shop_usd": "20.00", "total_presentment": "20.00",
    }
    data.update(kw)
    return ShipFeeOrderRecord.model_validate(data)


def gamed_record(n: int, *, ship: list[ShippingCharge], total: str = "55.00") -> ShipFeeOrderRecord:
    """SF-2 candidate under a 50.00 threshold: 2 x 27.50 at checkout, one unit refunded (kept items 27.50)."""
    return record(n, financial_status=OrderFinancialStatus.PARTIALLY_REFUNDED, refunded_usd="27.50",
                  item_value_usd="55.00", kept_item_value_usd="27.50", units_ordered=2, units_kept=1,
                  shipping_lines=ship, total_shop_usd=total, total_presentment=total)


def gbp_record(n: int, *, presentment: str, shop_total: str) -> ShipFeeOrderRecord:
    return record(n, presentment_currency="GBP", total_presentment=presentment, total_shop_usd=shop_total,
                  item_value_usd=shop_total, kept_item_value_usd=shop_total)


def _parse(raw: dict[str, Any]) -> m.OrderNodeShipFee:
    """A fake node as the connector parses Shopify's JSON answer."""
    return m.OrderNodeShipFee.model_validate_json(json.dumps(raw))


GBP_RATE = [{"currency": "GBP", "date": "2026-10-20", "usd_per_unit": "1.2500"}]


# ---- MUT-N-01 / MUT-N-02 (agents:298): the rule WITH a figure leads ----------------------------------------------

def test_sf2_without_a_figure_never_hides_the_sf1_figure_on_the_same_order(client: TestClient, make_store) -> None:
    """Three orders sit just over the 50.00 threshold with free shipping and are refunded under it (SF-2 pattern),
    on the floor-listed rate "std" priced 0.00 (SF-1: floor 6.50). No standard rate is set, so SF-2 has no figure.
    The spec's one-finding-per-order rule must not lose money: SF-1's $6.50 leads (ESTIMATED), SF-2 is named in the
    text without a figure. Hand figures: floor 6.50 - 0.00 = 6.50 per order; money kept 55.00 - 27.50 = 27.50, so
    no cap; three orders, est. $19.50."""
    make_store([gamed(n, ship=("std", "0.00", "0.00")) for n in (1, 2, 3)], rules=NO_STANDARD_RATE)
    s = scan(client)
    got = by_entity(s["findings"])
    assert set(got) == {"shopify-order-5001", "shopify-order-5002", "shopify-order-5003"}
    for f in got.values():
        assert f["methodology_id"] == "ship_below_floor", f
        assert f["evidence_class"] == "ESTIMATED"
        assert f["recoverable_value"] is not None and f["recoverable_value"]["amount_usd"] == "6.50"
        assert "also matched the free-shipping-threshold rule" in f["cause_description"]
    rep = rr_report.build_report(s)
    row = next(a for a in rep["agents"] if a["agent_id"] == "shipping-fee-leaks-v1")
    assert row["estimated_usd_in_window"] == "19.50"
    assert rep["evidence_counts"]["UNKNOWN"] == 0 and rep["evidence_counts"]["ESTIMATED"] == 3


def test_sf2_without_a_figure_still_leads_when_no_other_rule_has_one() -> None:
    """The fallback of the same sentence: no rule with a figure -> the first that matched (SF-2, UNKNOWN)."""
    rules = ShippingFeeRules.model_validate({"free_shipping_threshold_usd": "50.00"})
    recs = [gamed_record(n, ship=[ShippingCharge(code="free", original_usd=_d("0.00"), charged_usd=_d("0.00"))])
            for n in (1, 2, 3)]
    out = detect(recs, client_id=CLIENT, rules=rules)
    assert [(f.methodology_id, f.evidence_class.value, f.recoverable_value) for f in out] == [
        ("free_ship_threshold", "UNKNOWN", None)] * 3


# ---- MUT-N-13 (connector:129): a duplicate in the middle of a read ------------------------------------------------

def test_duplicate_order_in_the_middle_of_a_read_does_not_drop_later_orders(client: TestClient, make_store) -> None:
    """Order 5001 is read twice in a row, then 5002 and 5003 follow. The second copy is left out and counted; every
    later order is still read and scored (5002: 6.50 - 0.00 = 6.50; 5003: 15.00 - 9.99 = 5.01)."""
    first = node(1, ship=[("std", "6.50", "6.50")])
    make_store([first, dict(first), node(2, ship=[("std", "0.00", "0.00")]), node(3, ship=[("exp", "9.99", "9.99")])])
    s = scan(client)
    ids = [r["order_id"] for r in s["_snapshot"]["shipping_fee"]]
    assert sorted(ids) == ["shopify-order-5001", "shopify-order-5002", "shopify-order-5003"]
    counts = s["_snapshot"]["coverage"]["shipping_fee"]
    assert counts["left_out"] == {"duplicate_in_read": 1}
    assert counts["orders_checked"] == 3
    got = by_entity(s["findings"])
    assert {k: v["recoverable_value"]["amount_usd"] for k, v in got.items()} == {
        "shopify-order-5002": "6.50", "shopify-order-5003": "5.01"}


def test_translation_keeps_every_order_after_a_mid_read_duplicate() -> None:
    nodes = [_parse(n) for n in
             (node(1), node(1), node(2), node(3), node(2), node(4))]
    records, counts = translate_shipping_fee(nodes)
    assert [r.order_id for r in records] == [f"shopify-order-500{i}" for i in (1, 2, 3, 4)]
    assert counts["left_out"] == {"duplicate_in_read": 2}


# ---- MUT-N-09..12 (connector:62, 63, 142): line items past one page ------------------------------------------------

def test_order_with_line_items_past_one_page_is_kept_marked_incomplete_and_counted(client: TestClient,
                                                                                   make_store) -> None:
    """Spec: an order with more line items than one page holds is kept with that part marked incomplete (and
    empty). 5001 and 5002 have lineItems.pageInfo.hasNextPage true; 5001's shipping is complete and on "std"
    priced 0.00, so SF-1 (which reads no line item) still prices it: 6.50. 5003-5005 are gamed orders whose lines are
    incomplete for 5005, so only two SF-2 candidates remain: under the three-order gate, no SF-2 finding."""
    nodes = [
        node(1, ship=[("std", "0.00", "0.00")], more_lines=True),
        node(2, ship=[("std", "6.50", "6.50")], more_lines=True),
        node(6, ship=[("std", "6.50", "6.50")]),
        gamed(3, ship=("free", "0.00", "0.00")),
        gamed(4, ship=("free", "0.00", "0.00")),
        {**gamed(5, ship=("free", "0.00", "0.00")),
         "lineItems": {**gamed(5, ship=("free", "0.00", "0.00"))["lineItems"], "pageInfo": {"hasNextPage": True}}},
    ]
    make_store(nodes)
    s = scan(client)
    counts = s["_snapshot"]["coverage"]["shipping_fee"]
    assert counts["orders_lines_incomplete"] == 3
    assert counts["orders_checked"] == 6 and counts["left_out"] == {}
    recs = {r["order_id"]: r for r in s["_snapshot"]["shipping_fee"]}
    for oid in ("shopify-order-5001", "shopify-order-5002", "shopify-order-5005"):
        r = recs[oid]
        assert r["lines_complete"] is False
        assert (r["item_value_usd"], r["line_discounts_usd"], r["kept_item_value_usd"]) == ("0.00", "0.00", "0.00")
        assert (r["units_ordered"], r["units_kept"]) == (0, 0)
    assert recs["shopify-order-5006"]["lines_complete"] is True
    got = by_entity(s["findings"])
    assert {k: (v["methodology_id"], v["recoverable_value"]["amount_usd"]) for k, v in got.items()} == {
        "shopify-order-5001": ("ship_below_floor", "6.50")}


def test_translation_counts_one_lines_incomplete_order_once() -> None:
    nodes = [_parse(n) for n in (node(1, more_lines=True), node(2))]
    records, counts = translate_shipping_fee(nodes)
    assert counts["orders_lines_incomplete"] == 1 and counts["left_out"] == {}
    assert [r.lines_complete for r in records] == [False, True]
    assert (records[0].units_ordered, records[0].units_kept, records[0].item_value_usd) == (0, 0, _d("0.00"))


# ---- MUT-N-14 / MUT-N-15 (connector:74, 93): money edges and the shop currency -----------------------------------

def test_line_totals_of_exactly_max_money_are_read_and_one_cent_more_is_left_out() -> None:
    top = str(MAX_MONEY)
    at = node(1, items=lines((1, top, 1)), ship=[], shop_total=top)
    over = node(2, items=lines((1, top, 1), (1, "0.01", 1)), ship=[], shop_total=top)
    records, counts = translate_shipping_fee([_parse(n) for n in (at, over)])
    assert [r.order_id for r in records] == ["shopify-order-5001"]
    assert records[0].item_value_usd == MAX_MONEY and records[0].kept_item_value_usd == MAX_MONEY
    assert counts["left_out"] == {"money_out_of_range": 1}


def test_order_whose_shop_currency_is_not_usd_is_left_out_even_with_usd_money_fields() -> None:
    """Spec: money the connector cannot read exactly (not USD in the shop currency) is left out and counted. The
    order's own ``currencyCode`` is the shop currency; amounts labelled USD do not make a CAD shop's order USD."""
    raw = node(1, ship=[("std", "0.00", "0.00")])
    raw["currencyCode"] = "CAD"
    records, counts = translate_shipping_fee([_parse(raw)])
    assert records == [] and counts["left_out"] == {"money_format_or_currency": 1}


# ---- MUT-N-03 / MUT-N-04 (agents:203, 245): figures at exactly MAX_MONEY ------------------------------------------

def test_sf2_waived_shipping_of_exactly_max_money_is_read_off_the_order_then_capped() -> None:
    """Waived pre-discount shipping of exactly MAX_MONEY is in the money range: the figure is the waived shipping,
    capped at the money kept (100.00 - 27.50 = 72.50), so ESTIMATED; never the no-figure branch."""
    rules = ShippingFeeRules.model_validate({"free_shipping_threshold_usd": "50.00", "threshold_min_orders": 1})
    rec = gamed_record(1, ship=[ShippingCharge(code="std", original_usd=MAX_MONEY, charged_usd=_d("0.00"))],
                       total="100.00")
    (f,) = detect([rec], client_id=CLIENT, rules=rules)
    assert f.methodology_id == "free_ship_threshold" and f.evidence_class.value == "ESTIMATED"
    assert f.recoverable_value is not None and f.recoverable_value.amount_usd == _d("72.50")
    assert "Capped at $72.50" in f.cause_description


def test_sf4_reference_amount_of_exactly_max_money_is_in_range() -> None:
    """GBP 999,999,999,999,999.99 at 1.0 USD per unit is exactly MAX_MONEY: in range. Shop total 500e12, nothing
    refunded: loss 499,999,999,999,999.99, under the money kept, about 50% (> 2%): one ESTIMATED finding."""
    rules = ShippingFeeRules.model_validate(
        {"fx_reference_rates": [{"currency": "GBP", "date": "2026-10-20", "usd_per_unit": "1.0"}]})
    rec = gbp_record(1, presentment=str(MAX_MONEY), shop_total="500000000000000.00")
    (f,) = detect([rec], client_id=CLIENT, rules=rules)
    assert f.methodology_id == "fx_below_reference"
    assert f.recoverable_value is not None and f.recoverable_value.amount_usd == _d("499999999999999.99")


# ---- MUT-N-20..22 (schema:143, 148): defaults, pinned by behaviour ------------------------------------------------

def test_default_threshold_pattern_gate_is_three_orders() -> None:
    rules = ShippingFeeRules.model_validate({"free_shipping_threshold_usd": "50.00", "standard_shipping_usd": "5.95"})
    assert rules.threshold_min_orders == 3
    ship = [ShippingCharge(code="free", original_usd=_d("0.00"), charged_usd=_d("0.00"))]
    two = [gamed_record(n, ship=ship) for n in (1, 2)]
    assert detect(two, client_id=CLIENT, rules=rules) == []
    three = two + [gamed_record(3, ship=ship)]
    out = detect(three, client_id=CLIENT, rules=rules)
    assert [(f.methodology_id, f.recoverable_value.amount_usd if f.recoverable_value else None) for f in out] == [
        ("free_ship_threshold", _d("5.95"))] * 3


@pytest.mark.parametrize(("shop_total", "figure"), [
    ("9800.00", None),          # GBP 8000.00 x 1.25 = 10000.00; loss 200.00 = exactly 200 bps: not MORE than it
    ("9799.99", "200.01"),      # loss 200.01 = 200.01 bps: more than 200
])
def test_default_fx_share_minimum_is_200_bps(shop_total: str, figure: str | None) -> None:
    rules = ShippingFeeRules.model_validate({"fx_reference_rates": GBP_RATE})
    assert rules.fx_min_loss_bps == 200 and rules.fx_min_loss_usd == _d("1.00")
    out = detect([gbp_record(1, presentment="8000.00", shop_total=shop_total)], client_id=CLIENT, rules=rules)
    got = [f.recoverable_value.amount_usd for f in out if f.recoverable_value]
    assert got == ([] if figure is None else [_d(figure)])


# ---- MUT-N-17 / MUT-N-18 / MUT-N-23 / MUT-N-24 (schema:77, 78, 90, 95): record consistency ------------------------

@pytest.mark.parametrize("field", ["item_value_usd", "line_discounts_usd", "kept_item_value_usd",
                                   "units_ordered", "units_kept"])
def test_lines_incomplete_record_with_any_non_zero_line_total_is_refused(field: str) -> None:
    zeros: dict[str, Any] = {"item_value_usd": "0.00", "line_discounts_usd": "0.00", "kept_item_value_usd": "0.00",
                             "units_ordered": 0, "units_kept": 0}
    record(lines_complete=False, **zeros)                                   # all zero: accepted
    bad = {**zeros, field: 1 if field.startswith("units") else "1.00"}
    if field == "units_kept":
        bad["units_ordered"] = 1                                            # isolate the lines_complete check
    if field in ("line_discounts_usd", "kept_item_value_usd"):
        bad["item_value_usd"] = "1.00"
    with pytest.raises(ValidationError, match="line totals must be zero when lines_complete is false"):
        record(lines_complete=False, **bad)


@pytest.mark.parametrize(("kept", "discounts"), [("20.01", "0.00"), ("20.00", "20.01")])
def test_kept_value_or_line_discounts_alone_above_the_item_value_is_refused(kept: str, discounts: str) -> None:
    record(kept_item_value_usd="20.00", line_discounts_usd="20.00")         # both at the item value: accepted
    with pytest.raises(ValidationError, match="kept value and line discounts cannot exceed the item value"):
        record(kept_item_value_usd=kept, line_discounts_usd=discounts)


@pytest.mark.parametrize("field", ["units_ordered", "units_kept"])
def test_negative_unit_count_is_refused_by_the_field_bound(field: str) -> None:
    zeros: dict[str, Any] = {"units_ordered": 0, "units_kept": 0, "lines_complete": True}
    with pytest.raises(ValidationError) as e:
        record(**{**zeros, field: -1})
    errs = e.value.errors()
    assert [(x["loc"], x["type"]) for x in errs] == [((field,), "greater_than_equal")], errs


# ---- MUT-N-19 (schema:157) and the sibling floor check --------------------------------------------------------------

def test_two_reference_rates_for_one_currency_and_date_are_refused() -> None:
    one = {"currency": "GBP", "date": "2026-10-20", "usd_per_unit": "1.2500"}
    ShippingFeeRules.model_validate({"fx_reference_rates": [one, {**one, "date": "2026-10-21"},
                                                            {**one, "currency": "EUR"}]})
    with pytest.raises(ValidationError, match="a currency has two reference rates on one date"):
        ShippingFeeRules.model_validate({"fx_reference_rates": [one, {**one, "usd_per_unit": "1.3000"}]})


def test_two_floors_for_one_rate_code_are_refused() -> None:
    with pytest.raises(ValidationError, match="a rate code has two floors"):
        ShippingFeeRules.model_validate({"paid_rate_floors": [{"code": "std", "floor_usd": "6.50"},
                                                              {"code": "std", "floor_usd": "7.00"}]})


# ---- MUT-N-25..29 (schema:20, 23, 25, 110): bounds at their edge --------------------------------------------------

def test_one_character_rate_code_is_a_valid_floor_and_empty_is_not() -> None:
    assert RateFloor.model_validate({"code": "x", "floor_usd": "1.00"}).code == "x"
    with pytest.raises(ValidationError):
        RateFloor.model_validate({"code": "", "floor_usd": "1.00"})


def test_shipping_lines_bound_is_the_connectors_page_size() -> None:
    assert MAX_SHIPPING_LINES == m.SHIPPING_LINES_PER_ORDER == 5
    line = ShippingCharge(code="std", original_usd=_d("1.00"), charged_usd=_d("1.00"))
    assert len(record(shipping_lines=[line] * 5).shipping_lines) == 5
    with pytest.raises(ValidationError):
        record(shipping_lines=[line] * 6)


def test_fifty_floors_are_accepted_and_fifty_one_are_not() -> None:
    assert MAX_FLOORS == 50
    floors = [{"code": f"r{i}", "floor_usd": "1.00"} for i in range(51)]
    assert len(ShippingFeeRules.model_validate({"paid_rate_floors": floors[:50]}).paid_rate_floors) == 50
    with pytest.raises(ValidationError):
        ShippingFeeRules.model_validate({"paid_rate_floors": floors})


def test_threshold_min_orders_upper_bound_is_one_million() -> None:
    assert MAX_RULE_COUNT == 1_000_000
    assert ShippingFeeRules.model_validate({"threshold_min_orders": 1_000_000}).threshold_min_orders == 1_000_000
    with pytest.raises(ValidationError):
        ShippingFeeRules.model_validate({"threshold_min_orders": 1_000_001})


# ---- MUT-N-30 (schema:51): records and rules are immutable ----------------------------------------------------------

def test_records_and_rules_are_frozen() -> None:
    rec = record()
    with pytest.raises(ValidationError):
        rec.refunded_usd = _d("5.00")  # type: ignore[misc]
    rules = ShippingFeeRules()
    with pytest.raises(ValidationError):
        rules.fx_min_loss_bps = 1  # type: ignore[misc]
    line = ShippingCharge(code="a", original_usd=_d("1.00"), charged_usd=_d("1.00"))
    with pytest.raises(ValidationError):
        line.charged_usd = _d("0.00")  # type: ignore[misc]
    assert hash(line) == hash(ShippingCharge(code="a", original_usd=_d("1.00"), charged_usd=_d("1.00")))
    assert hash(RateFloor(code="a", floor_usd=_d("1.00"))) == hash(RateFloor(code="a", floor_usd=_d("1.00")))


# ---- MUT-N-31..33 (schema:82, 118, 119): request sizing is tight to each pattern ----------------------------------

def test_advertised_lengths_equal_the_longest_value_each_pattern_admits() -> None:
    """request_limits sizes the detect body from these max lengths; each is the pattern's own maximum (3 for a
    currency, 10 for a date, 6 + 1 + 10 = 17 for a rate), so the size is not over-stated."""
    rec_props = ShipFeeOrderRecord.model_json_schema()["properties"]
    assert rec_props["presentment_currency"]["maxLength"] == 3
    rate_props = ReferenceRate.model_json_schema()["properties"]
    assert rate_props["date"]["maxLength"] == 10 and rate_props["usd_per_unit"]["maxLength"] == 17
    assert ReferenceRate.model_validate({"currency": "GBP", "date": "2026-10-20",
                                         "usd_per_unit": "999999.9999999999"}).usd_per_unit == "999999.9999999999"

