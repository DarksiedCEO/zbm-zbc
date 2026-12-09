"""Lane N, AEGIS data round 1 fix (eng-leak-10): no shipping-fee figure exceeds the money that actually moved.

Andre's rule: a dollar figure must never exceed money that actually moved; lower the class when in doubt. One rule
for SF-1, SF-2 and SF-4: money kept = max(0, shop total - refunded); an order that kept nothing gives no finding;
every figure is capped at the money kept; a capped figure is never OBSERVED; PARTIALLY_PAID orders are not scored and
are counted as not checked (the amount received is not read). End to end through the real app:
POST /stores/sync -> POST /stores/snapshot -> POST /agents/shipping-fee-leaks/detect -> rr_report. Fake data only;
the cases are the AEGIS probes' (sf_refund_probe.py, sf_class_overlap_probe.py), figures worked out by hand.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone
from decimal import Decimal

import pytest

import rr_report
from agents import shipping_fee_leaks as sf
from test_lane_n_e2e import FREESHIP, client, lines, make_store, node, scan  # noqa: F401  (fixtures)
from zbm_schema.shipping_fee import ShipFeeOrderRecord, ShippingFeeRules

FLOOR = {"code": "standard-ground", "floor_usd": "7.99"}
CAD = {"currency": "CAD", "date": "2026-10-20", "usd_per_unit": "0.7300"}
RULES = {"paid_rate_floors": [FLOOR], "fx_reference_rates": [CAD], "fx_min_loss_usd": "1.00", "fx_min_loss_bps": 200}


def fx(n: int, *, kept_units: int, status: str, refunded: str) -> dict:
    """CAD 200.00 x 0.73 = 146.00 at the reference; Shopify recorded 140.00: 6.00 below it before any refund."""
    return node(n, items=lines((2, "70.00", kept_units)), ship=[], status=status, refunded=refunded,
                presentment=("CAD", "200.00"), shop_total="140.00")


def floor(n: int, *, kept_units: int, status: str, refunded: str) -> dict:
    """A listed paid rate priced 0.00 against a 7.99 floor on a 40.00 order."""
    return node(n, items=lines((1, "40.00", kept_units)), ship=[("standard-ground", "0.00", "0.00")], status=status,
                refunded=refunded, shop_total="40.00")


def figures(s: dict) -> dict:
    return {f["entity_id"]: (f["methodology_id"], f["evidence_class"],
                             f["recoverable_value"]["amount_usd"] if f["recoverable_value"] else None)
            for f in s["findings"]}


# ---- sf_refund_probe: SF-4 and SF-1 on refunded orders -------------------------------------------------------------

def test_refunded_orders_never_give_a_figure_above_the_money_kept(client, make_store):  # noqa: F811
    make_store([
        fx(1, kept_units=0, status="REFUNDED", refunded="140.00"),                 # kept 0.00: no finding
        # kept 2.00: 6.00 capped to 2.00, which is under 2% of the 146.00 reference (2.92): no finding (cap first,
        # then the minimums; AEGIS data round 2, SF-4)
        fx(2, kept_units=1, status="PARTIALLY_REFUNDED", refunded="138.00"),
        floor(3, kept_units=0, status="REFUNDED", refunded="40.00"),               # kept 0.00: no finding
        floor(4, kept_units=1, status="PARTIALLY_REFUNDED", refunded="36.00"),     # kept 4.00: 7.99 capped to 4.00
        fx(5, kept_units=2, status="PAID", refunded="0.00"),                       # control: 6.00 unchanged
        floor(6, kept_units=1, status="PAID", refunded="0.00"),                    # control: 7.99 unchanged
        fx(7, kept_units=1, status="PARTIALLY_REFUNDED", refunded="136.00"),       # kept 4.00: 6.00 capped to 4.00
    ], rules=RULES)
    s = scan(client)
    assert figures(s) == {
        "shopify-order-5004": ("ship_below_floor", "ESTIMATED", "4.00"),
        "shopify-order-5005": ("fx_below_reference", "ESTIMATED", "6.00"),
        "shopify-order-5006": ("ship_below_floor", "ESTIMATED", "7.99"),
        "shopify-order-5007": ("fx_below_reference", "ESTIMATED", "4.00"),
    }
    by = {f["entity_id"]: f["cause_description"] for f in s["findings"]}
    assert "Capped at $4.00" in by["shopify-order-5007"] and "$136.00 refunded" in by["shopify-order-5007"]
    assert "Capped at $4.00" in by["shopify-order-5004"] and "Est. $7.99 below the floor" in by["shopify-order-5004"]
    assert "Capped" not in by["shopify-order-5005"] and "Capped" not in by["shopify-order-5006"]
    rep = rr_report.build_report(s)
    row = next(a for a in rep["agents"] if a["agent_id"] == sf.AGENT_ID)
    assert row["estimated_usd_in_window"] == "21.99"        # 4.00 + 6.00 + 7.99 + 4.00
    assert row["observed_usd_in_window"] is None


# ---- sf_class_overlap_probe (a): SF-2 on orders refunded in full; the OBSERVED cap ----------------------------------

SF2_RULES = {"free_shipping_threshold_usd": "75.00", "threshold_min_orders": 3}


def test_sf2_needs_money_kept_orders_refunded_in_full_give_nothing(client, make_store):  # noqa: F811
    make_store([node(i, items=lines((2, "40.00", 1)), ship=[("standard-ground", "7.99", "0.00")], codes=[FREESHIP],
                     status="REFUNDED", refunded="80.00", shop_total="80.00") for i in (1, 2, 3)], rules=SF2_RULES)
    assert scan(client)["findings"] == []


def test_sf2_observed_figure_capped_by_money_kept_drops_to_estimated(client, make_store):  # noqa: F811
    # 2 x 40.00 = 80.00 in [75.00, 85.00), shipping 7.99 waived by a code; 75.00 refunded on one order (kept 5.00)
    make_store([node(i, items=lines((2, "40.00", 1)), ship=[("standard-ground", "7.99", "0.00")], codes=[FREESHIP],
                     status="PARTIALLY_REFUNDED", refunded=refunded, shop_total="80.00")
                for i, refunded in ((1, "40.00"), (2, "40.00"), (3, "75.00"))], rules=SF2_RULES)
    s = scan(client)
    assert figures(s) == {
        "shopify-order-5001": ("free_ship_threshold", "OBSERVED", "7.99"),
        "shopify-order-5002": ("free_ship_threshold", "OBSERVED", "7.99"),
        "shopify-order-5003": ("free_ship_threshold", "ESTIMATED", "5.00"),
    }
    capped = next(f for f in s["findings"] if f["entity_id"] == "shopify-order-5003")
    assert capped["recoverable_value"]["classification"] != "observed"
    assert "Capped at $5.00" in capped["cause_description"]
    rep = rr_report.build_report(s)
    assert {r["entity_id"] for r in rep["findings"] if r["quotable"]} == {"shopify-order-5001", "shopify-order-5002"}


# ---- sf_class_overlap_probe (d): PARTIALLY_PAID ----------------------------------------------------------------------

def test_partially_paid_is_not_scored_and_is_reported_as_not_checked(client, make_store):  # noqa: F811
    make_store([floor(1, kept_units=1, status="PARTIALLY_PAID", refunded="0.00"),
                fx(2, kept_units=2, status="PARTIALLY_PAID", refunded="0.00"),
                floor(3, kept_units=1, status="PAID", refunded="0.00")], rules=RULES)
    s = scan(client)
    assert figures(s) == {"shopify-order-5003": ("ship_below_floor", "ESTIMATED", "7.99")}
    counts = s["_snapshot"]["coverage"]["shipping_fee"]
    assert counts["not_checked"] == {"partially_paid_amount_received_not_read": 2}
    assert counts["orders_checked"] == 3        # read and kept in the snapshot; the rules do not score two of them
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "Not checked: 2 partly paid orders" in md


def test_not_checked_is_empty_when_nothing_was_partly_paid(client, make_store):  # noqa: F811
    make_store([floor(1, kept_units=1, status="PAID", refunded="0.00")], rules=RULES)
    s = scan(client)
    assert s["_snapshot"]["coverage"]["shipping_fee"]["not_checked"] == {}
    assert "Not checked:" not in rr_report.render_markdown(rr_report.build_report(s))


# ---- the rule itself, over many records (deterministic sweep, fixed seed) --------------------------------------------

SWEEP_RULES = ShippingFeeRules.model_validate({
    "paid_rate_floors": [{"code": "std", "floor_usd": "9.00"}], "free_shipping_threshold_usd": "50.00",
    "threshold_min_orders": 1, "standard_shipping_usd": "8.00",
    "fx_reference_rates": [{"currency": "GBP", "date": "2026-10-20", "usd_per_unit": "1.2500"}]})
STATUSES = ("paid", "partially_paid", "partially_refunded", "refunded")


def _sweep_record(rng: random.Random, n: int) -> ShipFeeOrderRecord:
    cents = rng.randint(1, 12_000)
    total = Decimal(cents) / 100
    refunded = Decimal(rng.choice([0, rng.randint(0, cents), cents, cents])) / 100
    cur = rng.choice(["USD", "GBP"])
    presentment = str(total) if cur == "USD" else str((total / Decimal("1.2") + rng.randint(0, 900) / Decimal(100))
                                                      .quantize(Decimal("0.01")))
    ship_orig = Decimal(rng.randint(0, 1200)) / 100
    return ShipFeeOrderRecord.model_validate({
        "order_id": f"shopify-order-{n}", "placed_at": datetime(2026, 10, 20, 12, tzinfo=timezone.utc),
        "financial_status": rng.choice(STATUSES), "cancelled": False, "edited": False, "refunded_usd": refunded,
        "lines_complete": True, "item_value_usd": Decimal("55.00"), "line_discounts_usd": Decimal("0.00"),
        "kept_item_value_usd": Decimal("27.50"), "units_ordered": 2, "units_kept": 1, "shipping_complete": True,
        "shipping_lines": [{"code": rng.choice(["std", "free"]), "original_usd": ship_orig,
                            "charged_usd": rng.choice([Decimal("0.00"), ship_orig])}],
        "presentment_currency": cur, "total_shop_usd": total, "total_presentment": presentment})


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_every_figure_is_at_most_the_money_kept_and_capped_figures_are_not_observed(seed):
    rng = random.Random(seed)
    records = [_sweep_record(rng, i) for i in range(400)]
    by = {r.order_id: r for r in records}
    findings = sf.detect(records, client_id="acme-fake", rules=SWEEP_RULES)
    assert findings, "the sweep must exercise the rules"
    for f in findings:
        r = by[f.entity_id]
        kept = max(Decimal("0.00"), r.total_shop_usd - r.refunded_usd)
        assert kept > 0 and r.financial_status.value != "partially_paid", f.entity_id
        if f.recoverable_value is not None:
            assert f.recoverable_value.amount_usd <= kept, (f.entity_id, f.recoverable_value.amount_usd, kept)
            if "Capped at" in f.cause_description:
                assert f.evidence_class.value != "OBSERVED", f.entity_id
        if f.methodology_id == sf.METHOD_THRESHOLD:
            assert 0 < r.refunded_usd < r.total_shop_usd, f.entity_id
    again = sf.detect(records, client_id="acme-fake", rules=SWEEP_RULES)                 # deterministic
    assert [(f.finding_id, f.recoverable_value, f.evidence_class, f.cause_description) for f in again] == [
        (f.finding_id, f.recoverable_value, f.evidence_class, f.cause_description) for f in findings]
