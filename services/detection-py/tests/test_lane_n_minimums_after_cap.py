"""Lane N, AEGIS data round 2 fix (eng-leak-10): a rule's minimums are checked on the figure it reports.

SF-4 used to check ``fx_min_loss_usd`` and ``fx_min_loss_bps`` on the UNCAPPED conversion loss and then cap the figure
at the money the order kept, so an order that kept $0.50 reported $0.50 under a $1.00 minimum. Now the cap comes first
and both minimums apply to the capped figure (SN-2: a figure MORE THAN both). SF-1 and SF-2 have no figure minimum
beyond "above zero", which the cap keeps (an order that kept nothing is never scored). Fake data only.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from agents import shipping_fee_leaks as sf
from test_lane_n_e2e import client, lines, make_store, node, scan  # noqa: F401  (fixtures)
from zbm_schema.shipping_fee import ShipFeeOrderRecord, ShippingFeeRules

DAY = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)
CAD = {"currency": "CAD", "date": "2026-10-20", "usd_per_unit": "0.7300"}
EUR = {"currency": "EUR", "date": "2026-10-20", "usd_per_unit": "1.0800"}


def rules(min_usd: str = "1.00", bps: int = 200) -> ShippingFeeRules:
    return ShippingFeeRules.model_validate({"fx_reference_rates": [CAD, EUR], "fx_min_loss_usd": min_usd,
                                            "fx_min_loss_bps": bps})


def fx_record(n: int, *, refunded: str, currency: str = "CAD", presentment: str = "200.00",
              total: str = "140.00") -> ShipFeeOrderRecord:
    """CAD 200.00 x 0.73 = 146.00 at the reference; Shopify recorded 140.00: 6.00 below it before any refund."""
    status = "paid" if Decimal(refunded) == 0 else "partially_refunded"
    return ShipFeeOrderRecord.model_validate({
        "order_id": f"shopify-order-{n}", "placed_at": DAY, "financial_status": status, "cancelled": False,
        "edited": False, "refunded_usd": Decimal(refunded), "lines_complete": True,
        "item_value_usd": Decimal(total), "line_discounts_usd": Decimal("0.00"), "kept_item_value_usd": Decimal(total),
        "units_ordered": 2, "units_kept": 1 if status != "paid" else 2, "shipping_complete": True,
        "shipping_lines": [], "presentment_currency": currency, "total_shop_usd": Decimal(total),
        "total_presentment": presentment})


def fx_figures(records: list[ShipFeeOrderRecord], r: ShippingFeeRules) -> dict[str, str]:
    return {f.entity_id: format(f.recoverable_value.amount_usd, "f")
            for f in sf.detect(records, client_id="acme-fake", rules=r)
            if f.methodology_id == sf.METHOD_FX and f.recoverable_value is not None}


# ---- the dollar minimum, isolated (share minimum set to 1 bp: 146.00 x 0.0001 = 0.0146) ----------------------------

def test_kept_fifty_cents_under_a_one_dollar_minimum_gives_no_finding():
    # the AEGIS probe's order (fx_kept_50c): uncapped loss 6.00, kept 0.50; before the fix this reported $0.50
    assert fx_figures([fx_record(1, refunded="139.50")], rules(bps=1)) == {}


@pytest.mark.parametrize(("refunded", "expected"), [
    ("139.00", {}),                                     # kept 1.00: exactly at the minimum is not more than it
    ("138.99", {"shopify-order-2": "1.01"}),            # kept 1.01: one cent above the minimum fires, capped
    ("0.00", {"shopify-order-2": "6.00"}),              # control: nothing refunded, uncapped 6.00
])
def test_dollar_minimum_boundary_on_the_capped_figure(refunded: str, expected: dict[str, str]):
    assert fx_figures([fx_record(2, refunded=refunded)], rules(bps=1)) == expected


def test_capped_figure_states_the_cap_and_the_uncapped_loss():
    (f,) = sf.detect([fx_record(3, refunded="138.99")], client_id="acme-fake", rules=rules(bps=1))
    assert "Capped at $1.01" in f.cause_description and "the uncapped figure was $6.00" in f.cause_description
    assert f.evidence_class.value == "ESTIMATED"


# ---- the share minimum, isolated (dollar minimum 0.01): 2% of the 146.00 reference is 2.92 -------------------------

@pytest.mark.parametrize(("refunded", "expected"), [
    ("137.08", {}),                                     # kept 2.92: exactly 2% of the reference is not more than it
    ("137.07", {"shopify-order-4": "2.93"}),            # kept 2.93: above 2% fires, capped
])
def test_share_minimum_boundary_on_the_capped_figure(refunded: str, expected: dict[str, str]):
    assert fx_figures([fx_record(4, refunded=refunded)], rules(min_usd="0.01", bps=200)) == expected


def test_eur_order_that_kept_one_cent_gives_no_finding_under_default_rules():
    # the AEGIS probe's EUR case: EUR 100.00 x 1.08 = 108.00, recorded 100.00; kept 0.01 reported $0.01 before the fix
    rec = fx_record(5, refunded="99.99", currency="EUR", presentment="100.00", total="100.00")
    assert fx_figures([rec], rules()) == {}
    assert fx_figures([fx_record(6, refunded="0.00", currency="EUR", presentment="100.00", total="100.00")],
                      rules()) == {"shopify-order-6": "8.00"}


# ---- end to end through the real app: sync -> snapshot -> detect -------------------------------------------------

def test_end_to_end_kept_fifty_cents_under_the_minimum_gives_no_finding(client, make_store):  # noqa: F811
    make_store([
        node(i, items=lines((2, "70.00", kept)), ship=[], status=status, refunded=refunded,
             presentment=("CAD", "200.00"), shop_total="140.00")
        for i, kept, status, refunded in ((1, 1, "PARTIALLY_REFUNDED", "139.50"),   # kept 0.50: no finding
                                          (2, 1, "PARTIALLY_REFUNDED", "138.99"),   # kept 1.01: 1.01 x 10000
                                          (3, 2, "PAID", "0.00"))                    # control 6.00
    ], rules={"fx_reference_rates": [CAD], "fx_min_loss_usd": "1.00", "fx_min_loss_bps": 1})
    s = scan(client)
    assert {f["entity_id"]: f["recoverable_value"]["amount_usd"] for f in s["findings"]} == {
        "shopify-order-5002": "1.01", "shopify-order-5003": "6.00"}


# ---- the invariant over many records: every reported figure clears its rule's minimums -----------------------------

SWEEP_RULES = ShippingFeeRules.model_validate({
    "paid_rate_floors": [{"code": "std", "floor_usd": "9.00"}], "free_shipping_threshold_usd": "50.00",
    "threshold_min_orders": 1, "standard_shipping_usd": "8.00",
    "fx_reference_rates": [{"currency": "GBP", "date": "2026-10-20", "usd_per_unit": "1.2500"}],
    "fx_min_loss_usd": "1.00", "fx_min_loss_bps": 200})


def _sweep_record(rng: random.Random, n: int) -> ShipFeeOrderRecord:
    cents = rng.randint(1, 12_000)
    total = Decimal(cents) / 100
    refunded = Decimal(rng.choice([0, rng.randint(0, cents), cents - rng.randint(0, min(cents, 400))])) / 100
    cur = rng.choice(["USD", "GBP"])
    presentment = str(total) if cur == "USD" else str((total / Decimal("1.2") + rng.randint(0, 900) / Decimal(100))
                                                      .quantize(Decimal("0.01")))
    ship_orig = Decimal(rng.randint(0, 1200)) / 100
    return ShipFeeOrderRecord.model_validate({
        "order_id": f"shopify-order-{n}", "placed_at": DAY,
        "financial_status": rng.choice(("paid", "partially_refunded")), "cancelled": False, "edited": False,
        "refunded_usd": refunded, "lines_complete": True, "item_value_usd": Decimal("55.00"),
        "line_discounts_usd": Decimal("0.00"), "kept_item_value_usd": Decimal("27.50"), "units_ordered": 2,
        "units_kept": 1, "shipping_complete": True,
        "shipping_lines": [{"code": rng.choice(["std", "free"]), "original_usd": ship_orig,
                            "charged_usd": rng.choice([Decimal("0.00"), ship_orig])}],
        "presentment_currency": cur, "total_shop_usd": total, "total_presentment": presentment})


@pytest.mark.parametrize("seed", [11, 12, 13])
def test_every_reported_figure_clears_its_rules_minimums(seed: int):
    rng = random.Random(seed)
    records = [_sweep_record(rng, i) for i in range(500)]
    by = {r.order_id: r for r in records}
    findings = sf.detect(records, client_id="acme-fake", rules=SWEEP_RULES)
    fx_capped = 0
    for f in findings:
        if f.recoverable_value is None:
            continue
        amount, r = f.recoverable_value.amount_usd, by[f.entity_id]
        assert amount > 0, f.entity_id                                      # SF-1 / SF-2 / SF-4: above zero
        assert amount <= max(Decimal("0.00"), r.total_shop_usd - r.refunded_usd), f.entity_id
        if f.methodology_id == sf.METHOD_FX:
            expected = (Decimal(r.total_presentment) * Decimal("1.2500")).quantize(Decimal("0.01"))
            assert amount > SWEEP_RULES.fx_min_loss_usd, (f.entity_id, amount)
            assert amount * 10_000 > expected * SWEEP_RULES.fx_min_loss_bps, (f.entity_id, amount, expected)
            fx_capped += "Capped at" in f.cause_description
    assert fx_capped, "the sweep must exercise a capped SF-4 figure"
