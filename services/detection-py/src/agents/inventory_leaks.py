"""Agent: inventory leaks (Lane S, docs/rr/inventory-leaks.md). Detect-only, read-only.

Single job: find where a store's stock set-up loses or risks sales. Three rules, all deterministic (no model, no clock,
no randomness), all evidence UNKNOWN with no dollar figure:

  - INV-1 ``inv_out_of_stock_linked``: a variant on sale online is out of stock (available <= 0), cannot be bought now,
    and was still sold in the read window or its product is in a collection (lost-sale exposure).
  - INV-2 ``inv_oversold``: available stock is below zero while the variant's policy is not "continue selling when out
    of stock" (DENY, or a value this version does not know): orders took units the store did not have. The finding
    names the window's orders that included the variant (newest first, at most ten) and counts them.
  - INV-3 ``inv_continue_no_incoming``: inventory is tracked, the policy is "continue selling when out of stock", and no
    stock is on the way to any location.

A variant several rules name is one finding (one finding per entity). Money rule: no figure on any rule. A stock count
is not money, and this read holds no money that moved because a variant was out of stock or oversold; a lost sale
never happened, and an oversold order's money moves only if it is refunded or cancelled, which the refund and
chargeback checks count from the orders themselves. So the figure would exceed the money that actually moved: none is
given (docs/rr/inventory-leaks.md "Money rule"). Fixes are advice a person applies in Shopify (ADR 0020: read-only).
"""

from __future__ import annotations

from zbm_schema import (
    CauseCertainty,
    EntityType,
    EvidenceClass,
    Finding,
    LeakCategory,
    new_finding,
)
from zbm_schema.inventory import INV1, INV2, INV3, InventoryVariantRecord, Policy, inventory_rules

AGENT_ID = "inventory-leaks-v1"
CUSTOMER_NOT_COLLECTED = "not-collected"
INV12, INV13 = "inv_oversold_and_out", "inv_out_and_continue"
METHODOLOGY_IDS = (INV1, INV2, INV3, INV12, INV13)
_COMBINED = {(INV1, INV2): INV12, (INV1, INV3): INV13}

_NO_FIGURE = ("No dollar figure: a stock count is not money, and no money that moved because of this is in the read.")
METHODOLOGY = {
    INV1: ("Variant with tracked stock of an ACTIVE product published to the Online Store, with available stock at or "
           "below zero and not available to buy, that orders of the read window included or whose product is in a "
           "collection. Menu links are not read. " + _NO_FIGURE),
    INV2: ("Variant with tracked stock whose available stock is below zero while its policy is not \"continue selling "
           "when out of stock\" (deny, or a value not known). Names the read window's orders that included it, newest "
           "first. " + _NO_FIGURE),
    INV3: ("Variant with tracked stock of an ACTIVE product published to the Online Store whose policy is \"continue "
           "selling when out of stock\" and with no units on the way to any of its locations. " + _NO_FIGURE),
    INV12: ("INV-1 and INV-2 on one variant: out of stock, not buyable, still sold or in a collection, and stock below "
            "zero with selling past zero not allowed. " + _NO_FIGURE),
    INV13: ("INV-1 and INV-3 on one variant: out of stock and not buyable, still sold or in a collection, with a "
            "policy of selling past zero and nothing on the way. " + _NO_FIGURE),
}


def _units(n: int) -> str:
    return "1 unit" if n == 1 else f"{n} units"


def _orders(n: int) -> str:
    return "1 order" if n == 1 else f"{n} orders"


def _sold(record: InventoryVariantRecord, *, name: bool) -> str:
    """The window's sales of the variant, once per finding; ``name``: also the order ids (INV-2)."""
    if not record.orders_in_window:
        return "No order of the read window included it."
    text = f"{_orders(record.orders_in_window)} of the read window included it ({_units(record.units_in_window)})"
    if not (name and record.order_ids):
        return text + "."
    rest = record.orders_in_window - len(record.order_ids)
    more = f" and {rest} more" if rest else ""
    return f"{text}, newest first: {', '.join(record.order_ids)}{more}."


def _cause(record: InventoryVariantRecord, fired: tuple[str, ...]) -> str:
    """At most CAUSE_DESCRIPTION_MAX_CHARS for any legal record (tests/test_inventory_leaks.py pins the worst case)."""
    where = "on sale online" if record.on_sale_online else "not on sale online"
    parts = [f"Variant {record.variant_id} of {record.product_id} ({where}) has tracked stock; available stock "
             + (f"{record.available}." if record.available is not None else "not given.")]
    if INV1 in fired:
        linked = " Its product is in a collection." if record.in_collection else ""
        parts.append(f"It cannot be bought now, so shoppers who want it cannot buy it until it is restocked.{linked}")
    if INV2 in fired:
        short = -record.available if record.available is not None else 0
        policy = "denies selling past zero" if record.policy is Policy.DENY else "is not a value this check knows"
        parts.append(f"{_units(short)} more were sold than the store had while its policy {policy}; the read does not "
                     "show which orders took them.")
    if INV3 in fired:
        parts.append("It keeps selling when out of stock with no units on the way to any location, so orders past "
                     "zero cannot ship until stock is ordered.")
    parts.append(_sold(record, name=INV2 in fired))
    parts.append(_NO_FIGURE)
    return " ".join(parts)


def detect(records: list[InventoryVariantRecord], *, client_id: str) -> list[Finding]:
    """One UNKNOWN finding per variant that INV-1, INV-2 or INV-3 names, in input order."""
    findings: list[Finding] = []
    for record in records:
        fired = inventory_rules(record)
        if not fired:
            continue
        methodology_id = fired[0] if len(fired) == 1 else _COMBINED[fired]
        findings.append(new_finding(
            client_id=client_id, agent_id=AGENT_ID, entity_type=EntityType.PRODUCT_VARIANT,
            entity_id=record.variant_id, leak_category=LeakCategory.INVENTORY_LEAK,
            customer_id=CUSTOMER_NOT_COLLECTED, cause_certainty=CauseCertainty.NAMED,
            cause_description=_cause(record, fired), recoverable_value=None,
            evidence_class=EvidenceClass.UNKNOWN, methodology_id=methodology_id,
            methodology=METHODOLOGY[methodology_id]))
    return findings
