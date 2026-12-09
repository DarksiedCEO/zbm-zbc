"""Agent: margin leaks (Lane R, docs/rr/margin-leaks.md).

Single job: find where a store sells, or offers to sell, below the unit cost the merchant recorded in Shopify, and
where a variant's compare-at ("was") price is below its price. Three rules, all deterministic (no model, no clock,
no randomness):

  - MR-1 ``margin_below_cost`` (entity ``product_variant``): a variant on sale online is priced below its recorded
    unit cost. Evidence UNKNOWN, no dollar figure: a price is not a sale; the money is counted only where a sale
    happened (MR-3).
  - MR-2 ``margin_compare_at`` (entity ``product_variant``): the compare-at price is below the price, so a "sale" is
    a price rise. Evidence UNKNOWN, no dollar figure: it is a display and data fault, no money moved because of it.
    A variant MR-1 and MR-2 both name is one finding (``margin_cost_and_compare``).
  - MR-3 ``margin_line_below_cost`` (entity ``order``): order lines the store kept in full were paid for, after the
    line's own discounts, less than the recorded unit cost of their units. Evidence ESTIMATED (labels
    attributed/low): figure = for each such line, recorded cost x units minus what was paid for the units after the
    line's discounts, capped at the recorded cost of the units and never netted against another line; the order's
    figure is the sum over its lines. Order-level discounts are never attributed to a line (the figure is then a
    floor and says so). Never projected to a year (rr_report).

Honesty rules (AEGIS lessons of Dec 8-9 2026): no figure above money that moved (the cap; refunded, edited and unpaid
orders are not in the input); no double count (one finding per entity; a finding on an order another check also
names is marked "do not add" by the correlation step, not summed); no claim the data does not show (the cost is the
merchant's recorded value now, said next to every figure); every gap is counted by the connector and disclosed.
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal

from zbm_schema import (
    CauseCertainty,
    DecisionConfidence,
    EntityType,
    EvidenceClass,
    Finding,
    LabeledValue,
    LeakCategory,
    ValueClassification,
    format_money,
    money_context,
    new_finding,
)
from zbm_schema.margins import OrderLineCostRecord, VariantPriceRecord, line_shortfall, variant_rules

AGENT_ID = "margin-leaks-v1"
CUSTOMER_NOT_COLLECTED = "not-collected"
MR1, MR2, MR_BOTH, MR3 = "margin_below_cost", "margin_compare_at", "margin_cost_and_compare", "margin_line_below_cost"
METHODOLOGY_IDS = (MR1, MR2, MR_BOTH, MR3)
MAX_LINES_NAMED = 3

ASSUMPTION = ("Estimate: the unit cost is the value recorded in Shopify when the store was read (entered by the "
              "merchant), taken as the cost when the order was placed.")
METHODOLOGY = {
    MR1: ("Variant of an ACTIVE product published to the Online Store whose price is below the unit cost recorded "
          "on its inventory item. No dollar figure: a price is not a sale; sales below cost are counted by MR-3."),
    MR2: ("Variant of an ACTIVE product published to the Online Store whose compare-at price is below its price. "
          "No dollar figure: a display and data fault; no money moved because of it."),
    MR_BOTH: ("Variant of an ACTIVE product published to the Online Store whose price is below its recorded unit "
              "cost and whose compare-at price is below its price. No dollar figure (MR-1 and MR-2)."),
    MR3: ("For each line of a paid order with no refund and no edit, every unit still on it: recorded unit cost x "
          "units, minus the line's price x units less the discounts recorded on the line by line-level discount "
          "applications; never below zero, never above the recorded cost of the units, never netted across lines. "
          "Order-level discounts are not attributed to lines (the figure is then a floor). Exact cents. ESTIMATED: "
          "the recorded cost is assumed to be the cost when the order was placed."),
}


def _percent_below(price: Decimal, cost: Decimal) -> str:
    """How far below the cost the price is, as whole percent rounded down (never a dollar figure: the finding has
    none, and the Hallucination check refuses dollar text on a finding without a figure)."""
    with money_context():
        pct = ((cost - price) * 100 / cost).to_integral_value(rounding=ROUND_FLOOR)
    return "less than 1%" if pct < 1 else f"at least {pct}%"


def _variant_cause(record: VariantPriceRecord, fired: tuple[str, ...]) -> str:
    sale = "on sale online" + ("" if record.available_for_sale else " (not available to buy right now)")
    parts = [f"Variant {record.variant_id} of {record.product_id} is {sale}."]
    if MR1 in fired:
        parts.append(f"Its price is {_percent_below(record.price_usd, record.unit_cost_usd)} below the unit cost "
                     "recorded for it in Shopify: every unit sold at this price, before any discount, is sold below "
                     "that recorded cost.")
    if MR2 in fired:
        parts.append("Its compare-at (\"was\") price is lower than its price: anywhere the compare-at price is shown, "
                     "the \"sale\" is a higher price than the \"was\" price. The two may have been entered the wrong "
                     "way round.")
    parts.append("No dollar figure: this is the price set-up; any money lost is counted on the orders that sold it.")
    return " ".join(parts)


def detect_variants(records: list[VariantPriceRecord], *, client_id: str) -> list[Finding]:
    """One UNKNOWN finding per variant that MR-1 or MR-2 names (both: one finding), in input order."""
    findings: list[Finding] = []
    for record in records:
        fired = variant_rules(record)
        if not fired:
            continue
        methodology_id = MR_BOTH if len(fired) == 2 else fired[0]
        findings.append(new_finding(
            client_id=client_id, agent_id=AGENT_ID, entity_type=EntityType.PRODUCT_VARIANT,
            entity_id=record.variant_id, leak_category=LeakCategory.MARGIN_LEAK,
            customer_id=CUSTOMER_NOT_COLLECTED, cause_certainty=CauseCertainty.NAMED,
            cause_description=_variant_cause(record, fired), recoverable_value=None,
            evidence_class=EvidenceClass.UNKNOWN, methodology_id=methodology_id,
            methodology=METHODOLOGY[methodology_id]))
    return findings


def _line_text(record: OrderLineCostRecord, short: Decimal) -> str:
    with money_context():
        paid = record.unit_price_usd * record.units - record.line_discount_usd
        cost = record.unit_cost_usd * record.units
    units = "1 unit" if record.units == 1 else f"{record.units} units"
    return (f"{units} of {record.variant_id} paid ${format_money(paid)} after the line's own discounts against a "
            f"recorded cost of ${format_money(cost)} (${format_money(short)} below cost)")


def _order_cause(lines: list[tuple[OrderLineCostRecord, Decimal]], total: Decimal) -> str:
    named = [_line_text(r, s) for r, s in lines[:MAX_LINES_NAMED]]
    rest = len(lines) - len(named)
    if rest:
        with money_context():
            rest_short = sum((s for _, s in lines[MAX_LINES_NAMED:]), Decimal("0.00"))
        named.append(f"{rest} more lines (${format_money(rest_short)} below cost)")
    floor = ""
    if any(r.order_discount_not_counted for r, _ in lines):
        floor = (" An order-level discount also applied to this order and is not counted here, so the figure is a "
                 "floor.")
    return (f"Sold below the recorded unit cost: {'; '.join(named)}. Est. ${format_money(total)} below cost on this "
            f"order, line by line.{floor} {ASSUMPTION}")


def detect_order_lines(records: list[OrderLineCostRecord], *, client_id: str) -> list[Finding]:
    """One ESTIMATED finding per order with at least one line below its recorded cost, in order of first appearance.
    The figure is the sum of each line's capped shortfall (``zbm_schema.margins.line_shortfall``)."""
    by_order: dict[str, list[tuple[OrderLineCostRecord, Decimal]]] = {}
    for record in sorted(records, key=lambda r: r.line_position):
        short = line_shortfall(record)
        if short > 0:
            by_order.setdefault(record.order_id, []).append((record, short))
    order_ids = list(dict.fromkeys(r.order_id for r in records))
    findings: list[Finding] = []
    for order_id in order_ids:
        lines = by_order.get(order_id)
        if not lines:
            continue
        with money_context():
            total = sum((s for _, s in lines), Decimal("0.00"))
        findings.append(new_finding(
            client_id=client_id, agent_id=AGENT_ID, entity_type=EntityType.ORDER, entity_id=order_id,
            leak_category=LeakCategory.MARGIN_LEAK, customer_id=CUSTOMER_NOT_COLLECTED,
            cause_certainty=CauseCertainty.NAMED, cause_description=_order_cause(lines, total),
            recoverable_value=LabeledValue(amount_usd=total, classification=ValueClassification.ATTRIBUTED,
                                           confidence=DecisionConfidence.LOW),
            evidence_class=EvidenceClass.ESTIMATED, methodology_id=MR3, methodology=METHODOLOGY[MR3]))
    return findings
