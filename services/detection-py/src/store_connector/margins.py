"""Variant price and cost records, and below-cost order lines, for the margin-leaks check (Lane R).

Built only when the margin switch is on (environment ``RR_STORE_MARGIN_CHECKS_ENABLED=1`` AND the connection's
``"margin_reads": true``), from the orders read with ``ORDERS_QUERY_MARGINS`` and the variants read with
``MARGIN_VARIANTS_QUERY``. docs/rr/margin-leaks.md is the spec.

The snapshot carries only the records a rule selects (``zbm_schema.margins.variant_rules`` and
``line_shortfall``, the functions the agent itself applies), so one request carries them; the
counts say how many were looked at. Honesty rules (AEGIS lessons from Lanes A, I, J, L and N, Dec 8-9 2026):
  - a failed variant read makes every margin check NOT COVERED and keeps nothing from it; a read cut short (a cap or
    the cost budget) is NOT COVERED too and keeps no record either (AEGIS Lane R round 1: a NOT COVERED row never
    carries a figure), and so is an orders answer whose lines came back without the variant key (MRG-T2);
  - the check is covered only when a rule actually judged something: nothing judged is NOT COVERED, and a rule that
    had items but judged none makes the row "partly" (MRG-T1);
  - every item no rule could judge is counted under a key of ``zbm_schema.margins.MARGIN_GAP_SPECS`` and disclosed;
  - an order the store did not keep in full (refund, edit, partial refund) is left out and counted, never valued;
  - order-level discounts are never attributed to a line: only allocations of line-level discount applications are
    subtracted, and every line of an order where any line carried an order-level discount is marked so the order's
    figure reads as a floor (MRG-T3);
  - order ids are the order agents' own (translate(): the legacyResourceId as read), never rewritten (MRG-T4).
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from pydantic import ValidationError

from zbm_schema.margins import (
    MARGIN_CHECKS,
    MARGIN_GAP_SPECS,
    MAX_LINE_RECORDS,
    MAX_VARIANT_RECORDS,
    ORDER_PREFIX,
    PRODUCT_PREFIX,
    VARIANT_PREFIX,
    OrderLineCostRecord,
    VariantPriceRecord,
    canonical_numeric_id,
    check_margin_counts,
    line_shortfall,
    variant_rules,
)
from zbm_schema.money import MAX_MONEY

from . import shopify_models as m
from .shopify_client import MarginVariantsRead

AGENT_ID = "margin-leaks-v1"
_MONEY_TEXT = re.compile(r"^[0-9]{1,15}(\.[0-9]{1,2})?$")
_LINE_SELECTIONS = frozenset({"ENTITLED", "EXPLICIT"})
# Orders not PAID in full (AUTHORIZED, EXPIRED, PARTIALLY_PAID, PENDING, REFUNDED, VOIDED), test and cancelled orders
# are out of scope by definition (a read statistic, not a gap): the store did not keep the money for the items.

_COST_OK, _COST_MISSING, _COST_UNUSABLE = "ok", "missing", "unusable"
# The read statistic that says how many items each rule judged (MARGIN_CHECKS keys).
_JUDGED_BY = {"margin_below_cost": "variants_checked_against_cost", "margin_compare_at": "variants_checked",
              "margin_line_below_cost": "lines_checked"}
VARIANT_KEY_MISSING = "variant_key_missing"
_NO_LEAK = "so no finding does not mean no leak"


def _usd_text(amount: str) -> Decimal | None:
    """Exact cents from a decimal string, or None (negative, more than two decimals, or out of range)."""
    if not _MONEY_TEXT.match(amount):
        return None
    value = Decimal(amount)
    return value.quantize(Decimal("0.01")) if value <= MAX_MONEY else None


def _usd(money) -> Decimal | None:
    """Exact cents from a MoneyV2 in US dollars, or None."""
    return _usd_text(money.amount) if money.currencyCode == "USD" else None


def _cost(node) -> tuple[Decimal | None, str]:
    unit_cost = node.inventoryItem.unitCost
    if unit_cost is None:
        return None, _COST_MISSING
    value = _usd(unit_cost)
    return (value, _COST_OK) if value is not None else (None, _COST_UNUSABLE)


def _offered_online(node) -> bool:
    """ACTIVE and published to the Online Store (a non-blank ``onlineStoreUrl``). Any other status, including one
    this version does not know, is not on sale online."""
    url = node.product.onlineStoreUrl
    return node.product.status == "ACTIVE" and url is not None and url.strip() != "" and url.isprintable()


def coverage_entry(counts: dict) -> dict:
    """The agent's row in the coverage note.

    NOT COVERED (no record is carried, so the row never shows a figure): a failed or truncated variant read, an
    orders answer without the line variant key, or a complete read in which no rule judged anything. Partly (covered,
    ``"partly": True``): some rule judged items while another, which had items, judged none (e.g. no unit cost
    recorded: MR-1 and MR-3 judged nothing, MR-2 judged the prices). Covered otherwise, and any gap is named under
    "Not checked" in the report (built from the same counts)."""
    if counts.get("read_failed"):
        return {"covered": False, "why": f"the variant and cost read could not be completed ({counts['read_failed']}); "
                                         f"no margin check ran, {_NO_LEAK}"}
    if counts.get("orders_read_without_variant"):
        return {"covered": False, "why": "the orders were answered without each line's product variant (the query "
                                         "that went out lacked the selection); no margin check ran, " + _NO_LEAK}
    if counts.get("variants_truncated_by"):
        return {"covered": False,
                "why": f"the variant list was cut short ({counts['variants_truncated_by']}): no margin check ran on "
                       f"the partial read, {_NO_LEAK}"}
    judged = [c for c, stat in _JUDGED_BY.items() if counts.get(stat)]
    if not judged:
        return {"covered": False, "why": "no margin rule could judge anything in this read (no variant on sale online "
                                         "with a readable price and no order line checked; see Not checked), "
                                         + _NO_LEAK}
    skipped = {c for gap_key, gap in MARGIN_GAP_SPECS.items() if counts.get(gap_key) for c in gap.skips}
    unjudged = [c for c in _JUDGED_BY if c not in judged and c in skipped]
    if unjudged:
        def phrase(cs: list[str]) -> str:
            return " or ".join(f"{MARGIN_CHECKS[c][1]} ({MARGIN_CHECKS[c][0]})" for c in cs)
        return {"covered": True, "partly": True,
                "why": f"nothing could be checked for {phrase(unjudged)} (see Not checked), {_NO_LEAK} there; "
                       f"checked for {phrase(judged)}"}
    why = ("variants on sale online with their prices and recorded unit costs, and order lines the store kept in "
           "full: prices below cost, compare-at prices below the price, sales below cost")
    if any(counts.get(k) for k in MARGIN_GAP_SPECS):
        why += "; some items could not be checked (listed under Not checked)"
    return {"covered": True, "why": why}


def build_margins(orders: list, read: MarginVariantsRead) -> tuple[dict, dict]:
    """({"variants": [...], "order_lines": [...]} as JSON-ready dicts, counts). Rule-selected records only."""
    counts: Counter = Counter()
    empty: dict = {"variants": [], "order_lines": []}
    if read.failed:
        out_counts = {"read_failed": read.failed}
        check_margin_counts(out_counts)
        return empty, out_counts
    if any(not isinstance(node, m.OrderNodeMargins) for node in orders):
        # MRG-T2: a page came back in today's ORDERS_QUERY form (no line carries ``variant``): a line's variant is
        # unknown, not absent, so no line can be judged; nothing is kept (the orders still serve the order checks).
        out_counts = {"orders_read_without_variant": VARIANT_KEY_MISSING}
        check_margin_counts(out_counts)
        return empty, out_counts
    if read.truncated_by:
        # Review (truncated read): the spec marks it NOT COVERED, so no record is kept and the row carries no figure
        # (a figure under a NOT COVERED row contradicts the report's "found nothing because it could not look").
        out_counts = {"variants_truncated_by": read.truncated_by, "variants_read": len(read.variants)}
        check_margin_counts(out_counts)
        return empty, out_counts
    costs, variant_records = _variants(read.variants, counts)
    line_records = _order_lines(orders, costs, counts)
    counts["variant_records"] = len(variant_records)
    counts["line_records"] = len(line_records)
    out_counts: dict = {k: v for k, v in sorted(counts.items()) if v}
    out_counts.update({k: counts.get(k, 0) for k in ("variants_read", "variants_offered_online", "variants_with_cost",
                                                      "variants_checked", "variants_checked_against_cost",
                                                      "orders_read", "orders_checked", "lines_checked",
                                                      "variant_records", "line_records")})
    out_counts["variants_truncated_by"] = None
    out_counts = dict(sorted(out_counts.items()))
    check_margin_counts(out_counts)
    return {"variants": [r.model_dump(mode="json") for r in variant_records],
            "order_lines": [r.model_dump(mode="json") for r in line_records]}, out_counts


def _variants(nodes: list, counts: Counter) -> tuple[dict, list[VariantPriceRecord]]:
    """({variant id: (unit cost or None, cost state)} for every variant read, the rule-selected records)."""
    costs: dict = {}
    selected: list[VariantPriceRecord] = []
    for node in nodes:
        counts["variants_read"] += 1
        vid, pid = canonical_numeric_id(node.legacyResourceId), canonical_numeric_id(node.product.legacyResourceId)
        if vid is None or pid is None:
            counts["variants_bad_record"] += 1
            continue
        variant_id = VARIANT_PREFIX + vid
        if variant_id in costs:
            continue                                   # the same variant on two pages: its first copy stands
        cost, state = _cost(node)
        costs[variant_id] = (cost, state)
        counts["variants_with_cost"] += state == _COST_OK
        if not _offered_online(node):
            continue
        counts["variants_offered_online"] += 1
        record = _variant_record(node, variant_id, PRODUCT_PREFIX + pid, cost)
        if record is None:
            counts["variants_bad_record"] += 1
            continue
        counts["variants_checked"] += 1
        counts["variants_checked_against_cost"] += state == _COST_OK
        counts["variants_cost_missing"] += state == _COST_MISSING
        counts["variants_cost_unusable"] += state == _COST_UNUSABLE
        if not variant_rules(record):
            continue
        if len(selected) < MAX_VARIANT_RECORDS:
            selected.append(record)
        else:
            counts["variant_records_over_cap"] += 1
    return costs, selected


def _variant_record(node, variant_id: str, product_id: str, cost: Decimal | None) -> VariantPriceRecord | None:
    price = _usd_text(node.price)
    compare = _usd_text(node.compareAtPrice) if node.compareAtPrice is not None else None
    if price is None or (node.compareAtPrice is not None and compare is None):
        return None
    try:
        return VariantPriceRecord(variant_id=variant_id, product_id=product_id,
                                  available_for_sale=node.availableForSale, price_usd=price,
                                  compare_at_price_usd=compare, unit_cost_usd=cost)
    except (ValidationError, ValueError):
        return None


def _order_skip_reason(node) -> str | None:
    """Why an order is not checked (a ``MARGIN_GAP_SPECS`` key, or "orders_out_of_scope"), or None."""
    if node.test or node.cancelledAt is not None:
        return "orders_out_of_scope"
    if node.currencyCode != "USD":
        return "orders_money_unusable"
    if node.displayFinancialStatus == "PARTIALLY_REFUNDED":
        return "orders_partially_refunded"
    if node.displayFinancialStatus is None:
        return "orders_status_unknown"
    if node.displayFinancialStatus != "PAID":
        return "orders_out_of_scope"
    refunded = _usd(node.totalRefundedSet.shopMoney)
    if refunded is None:
        return "orders_money_unusable"
    if refunded > 0:
        return "orders_refund_recorded"
    if node.lineItems.pageInfo.hasNextPage or node.discountApplications.pageInfo.hasNextPage:
        return "orders_lines_over_cap"
    if node.edited:
        return "orders_edited"
    money = [li.originalUnitPriceSet.shopMoney for li in node.lineItems.nodes]
    money += [al.allocatedAmountSet.shopMoney for li in node.lineItems.nodes for al in li.discountAllocations]
    if any(_usd(x) is None for x in money):
        return "orders_money_unusable"
    return None


def _order_lines(orders: list, costs: dict, counts: Counter) -> list[OrderLineCostRecord]:
    """The below-cost line records of the orders the store kept in full, whole orders only up to the cap."""
    selected: list[OrderLineCostRecord] = []
    seen: set[str] = set()
    full = False
    for node in orders:
        oid = node.legacyResourceId                    # translate()'s id, as read (MRG-T4): never rewritten
        if oid in seen:
            continue                                   # the same order twice in the read: its first copy stands
        seen.add(oid)
        counts["orders_read"] += 1
        reason = _order_skip_reason(node)
        if reason:
            counts[reason] += 1
            continue
        counts["orders_checked"] += 1
        below = _below_cost_lines(node, ORDER_PREFIX + oid, costs, counts)
        if full or len(selected) + len(below) > MAX_LINE_RECORDS:
            full = full or bool(below)
            counts["line_records_over_cap"] += len(below)
            continue
        selected.extend(below)
    return selected


def _line_discount(li, apps: dict) -> tuple[Decimal | None, bool]:
    """(the sum of the line's allocations from line-level discount applications, whether an order-level discount
    also gave this line something); (None, _) when an allocation names no single application of the order or a
    shipping one."""
    total, order_level = Decimal("0.00"), False
    for al in li.discountAllocations:
        app = apps.get(al.discountApplication.index)
        if app is None or app.targetType != "LINE_ITEM":
            return None, order_level
        if app.targetSelection in _LINE_SELECTIONS:
            total += _usd(al.allocatedAmountSet.shopMoney)
        else:
            order_level = True
    return total, order_level


def _below_cost_lines(node, order_id: str, costs: dict, counts: Counter) -> list[OrderLineCostRecord]:
    indexes = [app.index for app in node.discountApplications.nodes]
    apps = {app.index: app for app in node.discountApplications.nodes} if len(set(indexes)) == len(indexes) else {}
    # MRG-T3: an order-level allocation on ANY line of the order leaves the order's figure a floor.
    on_order = any(_order_level(al, apps) for li in node.lineItems.nodes for al in li.discountAllocations)
    out: list[OrderLineCostRecord] = []
    for position, li in enumerate(node.lineItems.nodes):
        if li.quantity == 0:
            continue                                   # no unit was ever on the line: nothing was sold
        if li.currentQuantity != li.quantity:
            counts["lines_units_removed"] += 1
            continue
        got = _line_record(li, position, order_id, costs, apps, counts, on_order)
        if got is None:
            continue
        record, line_order_level = got
        counts["lines_checked"] += 1
        counts["lines_with_order_discount_not_counted"] += line_order_level
        if line_shortfall(record) > 0:
            out.append(record)
    return out


def _order_level(al, apps: dict) -> bool:
    """Whether an allocation comes from an order-level (``targetSelection`` ALL) line-item discount application."""
    app = apps.get(al.discountApplication.index)
    return app is not None and app.targetType == "LINE_ITEM" and app.targetSelection not in _LINE_SELECTIONS


def _line_record(li, position: int, order_id: str, costs: dict, apps: dict, counts: Counter,
                 order_level_on_order: bool) -> tuple[OrderLineCostRecord, bool] | None:
    """(the line's record, whether this line itself carried an order-level allocation), or None with the reason
    counted. The record is marked whenever the ORDER carried one (MRG-T3)."""
    vid = canonical_numeric_id(li.variant.legacyResourceId) if li.variant is not None else None
    if vid is None:
        counts["lines_no_variant"] += 1
        return None
    variant_id = VARIANT_PREFIX + vid
    if variant_id not in costs:
        counts["lines_variant_not_read"] += 1
        return None
    cost, state = costs[variant_id]
    if state != _COST_OK:
        counts["lines_cost_missing" if state == _COST_MISSING else "lines_cost_unusable"] += 1
        return None
    discount, order_level = _line_discount(li, apps)
    price = _usd(li.originalUnitPriceSet.shopMoney)
    if discount is None or discount > price * li.quantity:
        counts["lines_discount_unreadable"] += 1
        return None
    try:
        return OrderLineCostRecord(order_id=order_id, line_position=position, variant_id=variant_id,
                                   units=li.quantity, unit_price_usd=price, line_discount_usd=discount,
                                   unit_cost_usd=cost,
                                   order_discount_not_counted=order_level or order_level_on_order), order_level
    except (ValidationError, ValueError):
        counts["lines_bad_record"] += 1               # more units or larger totals than the record holds
        return None


def ledger_counts(counts: dict) -> dict:
    """The counts for the ledger's completion record: numbers and reason codes only (no store text)."""
    return dict(counts)
