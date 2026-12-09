"""Stock and selling-policy records for the inventory-leaks check (Lane S).

Built only when the inventory switch is on (environment ``RR_STORE_INVENTORY_CHECKS_ENABLED=1`` AND the connection's
``"inventory_reads": true``), from the orders read with ``ORDERS_QUERY_INVENTORY`` and the variants read with
``INVENTORY_VARIANTS_QUERY``. docs/rr/inventory-leaks.md is the spec.

The snapshot carries only the records a rule selects (``zbm_schema.inventory.inventory_rules``, the function the agent
itself applies), so one request carries them; the counts say how many were looked at. Honesty rules (AEGIS lessons
from Lanes A, I, J, L, N, O and R, Dec 8-9 2026):
  - a failed variant read makes every inventory check NOT COVERED and keeps nothing from it; a read cut short (a cap or
    the cost budget) is NOT COVERED too; a complete read in which no variant with tracked stock could be judged is NOT
    COVERED, never a clean "yes" (MRG-T1);
  - one odd variant or line costs only itself: it is counted under a key of ``INVENTORY_GAP_SPECS`` and disclosed; its
    value is never kept or echoed (CB-T2, MRG-T2);
  - ids are refused when not canonical, never rewritten (MRG-T4);
  - nothing here is money: no record carries a price or an amount.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from zbm_schema.inventory import (
    INVENTORY_GAP_SPECS,
    MAX_INVENTORY_RECORDS,
    MAX_ORDERS_NAMED,
    ORDER_PREFIX,
    PRODUCT_PREFIX,
    VARIANT_PREFIX,
    InventoryVariantRecord,
    Policy,
    canonical_numeric_id,
    check_inventory_counts,
    inventory_rules,
)

from .shopify_client import InventoryVariantsRead

AGENT_ID = "inventory-leaks-v1"
_POLICIES = {"DENY": Policy.DENY, "CONTINUE": Policy.CONTINUE}
# The read statistics every complete read reports, zero or not (gaps are reported only when non-zero).
_ALWAYS = ("variants_read", "variants_offered_online", "variants_tracked", "variants_untracked", "variants_judged",
           "variant_records", "orders_read", "orders_out_of_scope", "lines_read", "lines_no_variant")
LIMIT_NOTE = "menu links are not read (only whether the product is in a collection)"


@dataclass
class _Sales:
    """The window's sales of one variant: (created, order id digits) per order, and the units on its lines."""
    orders: dict[str, datetime] = field(default_factory=dict)
    units: int = 0


def _offered_online(product: Any) -> bool:
    """ACTIVE and published to the Online Store (a non-blank ``onlineStoreUrl``). Any other status, including one
    this version does not know, is not on sale online. The URL itself is never kept."""
    url = product.onlineStoreUrl
    return product.status == "ACTIVE" and url is not None and url.strip() != "" and url.isprintable()


def coverage_entry(counts: dict) -> dict:
    """The agent's row in the coverage note. A failed or truncated variant read, or a complete read in which no
    variant with tracked stock could be judged, is NOT COVERED; otherwise covered, and any gap is named under
    "Not checked" in the report (built from the same counts)."""
    if counts.get("read_failed"):
        return {"covered": False,
                "why": f"the variant and stock read could not be completed ({counts['read_failed']}); no inventory "
                       "check ran, so no finding does not mean no leak"}
    if counts.get("variants_truncated_by"):
        return {"covered": False,
                "why": f"the variant list was cut short ({counts['variants_truncated_by']}): stock of variants not "
                       "read was not checked, so no finding does not mean no leak"}
    if not counts.get("variants_judged"):
        return {"covered": False,
                "why": f"no variant with tracked stock could be judged ({counts.get('variants_read', 0)} variants "
                       f"read, {counts.get('variants_untracked', 0)} without tracked stock); no finding does not "
                       "mean no leak"}
    why = ("variants with tracked stock, their selling policy and stock on the way, and the window's orders: "
           f"out-of-stock variants still sold or in a collection, stock sold below zero, selling past zero with no "
           f"stock on the way; {LIMIT_NOTE}")
    if any(counts.get(k) for k in INVENTORY_GAP_SPECS):
        why += "; some items could not be checked (listed under Not checked)"
    return {"covered": True, "why": why}


def build_inventory(orders: list, read: InventoryVariantsRead,
                    orders_truncated_by: str | None) -> tuple[dict, dict]:
    """({"variants": [...]} as JSON-ready dicts, counts). Rule-selected records only."""
    if read.failed:
        out_counts: dict = {"read_failed": read.failed}
        check_inventory_counts(out_counts)
        return {"variants": []}, out_counts
    counts: Counter = Counter()
    sales = _sales(orders, counts)
    records = _variants(read.variants, sales, counts)
    counts["variant_records"] = len(records)
    out_counts = {k: v for k, v in counts.items() if v}
    out_counts.update({k: counts.get(k, 0) for k in _ALWAYS})
    out_counts["variants_truncated_by"] = read.truncated_by
    out_counts["orders_truncated_by"] = orders_truncated_by
    out_counts = dict(sorted(out_counts.items()))
    check_inventory_counts(out_counts)
    return {"variants": [r.model_dump(mode="json") for r in records]}, out_counts


def _sales(orders: list, counts: Counter) -> dict[str, _Sales]:
    """Variant id -> the window's sales of it, from orders that are not test and not cancelled."""
    by_variant: dict[str, _Sales] = {}
    seen: set[str] = set()
    for node in orders:
        oid = canonical_numeric_id(node.legacyResourceId)
        if oid is None:
            counts["orders_id_unusable"] += 1
            continue
        if oid in seen:
            continue                                   # the same order twice in the read: its first copy stands
        seen.add(oid)
        counts["orders_read"] += 1
        if node.test or node.cancelledAt is not None:
            counts["orders_out_of_scope"] += 1
            continue
        if node.lineItems.pageInfo.hasNextPage:
            counts["orders_lines_over_cap"] += 1       # the lines read still count; the rest were not read
        for li in node.lineItems.nodes:
            counts["lines_read"] += 1
            vid = _line_variant(li, counts)
            if vid is None or li.quantity == 0:
                continue
            s = by_variant.setdefault(VARIANT_PREFIX + vid, _Sales())
            s.orders.setdefault(oid, node.createdAt)
            s.units += li.quantity
    return by_variant


def _line_variant(li: Any, counts: Counter) -> str | None:
    """The line's variant id digits, or None with the reason counted."""
    seen = li.variant
    if seen.state == "none":
        counts["lines_no_variant"] += 1
        return None
    vid = canonical_numeric_id(seen.legacy_id) if seen.state == "id" else None
    if vid is None:
        counts["lines_variant_unreadable"] += 1
    return vid


def _incoming(item: Any) -> int | None:
    """Units on the way to every location read, or None when not every location was read or one level's answer is
    not exactly one non-negative quantity (the query asks each level for the "incoming" quantity only)."""
    if item.inventoryLevels.pageInfo.hasNextPage:
        return None
    total = 0
    for level in item.inventoryLevels.nodes:
        if len(level.quantities) != 1 or level.quantities[0].quantity < 0:
            return None
        total += level.quantities[0].quantity
    return total


def _named(sales: _Sales) -> list[str]:
    """At most MAX_ORDERS_NAMED order ids, newest first (ties: the larger id first)."""
    newest = sorted(sales.orders.items(), key=lambda kv: (kv[1], int(kv[0])), reverse=True)
    return [ORDER_PREFIX + oid for oid, _ in newest[:MAX_ORDERS_NAMED]]


def _variants(entries: list, sales: dict[str, _Sales], counts: Counter) -> list[InventoryVariantRecord]:
    selected: list[InventoryVariantRecord] = []
    seen: set[str] = set()
    for entry in entries:
        counts["variants_read"] += 1
        node = entry.node
        vid = canonical_numeric_id(node.legacyResourceId) if node is not None else None
        pid = canonical_numeric_id(node.product.legacyResourceId) if node is not None else None
        if node is None or vid is None or pid is None:
            counts["variants_bad_record"] += 1
            continue
        variant_id = VARIANT_PREFIX + vid
        if variant_id in seen:
            continue                                   # the same variant on two pages: its first copy stands
        seen.add(variant_id)
        record = _record(node, variant_id, PRODUCT_PREFIX + pid, sales.get(variant_id), counts)
        if record is None or not inventory_rules(record):
            continue
        if len(selected) < MAX_INVENTORY_RECORDS:
            selected.append(record)
        else:
            counts["variant_records_over_cap"] += 1
    return selected


def _record(node: Any, variant_id: str, product_id: str, sold: _Sales | None,
            counts: Counter) -> InventoryVariantRecord | None:
    """The variant's record, or None (untracked, or not buildable: counted)."""
    online = _offered_online(node.product)
    counts["variants_offered_online"] += online
    if not node.inventoryItem.tracked:
        counts["variants_untracked"] += 1             # Shopify keeps no stock count for it: nothing to judge
        return None
    counts["variants_tracked"] += 1
    policy = _POLICIES.get(node.inventoryPolicy, Policy.UNKNOWN)
    counts["variants_policy_unknown"] += policy is Policy.UNKNOWN
    counts["variants_quantity_missing"] += node.inventoryQuantity is None
    incoming = _incoming(node.inventoryItem)
    counts["variants_incoming_unread"] += online and policy is Policy.CONTINUE and incoming is None
    sold = sold or _Sales()
    try:
        record = InventoryVariantRecord(
            variant_id=variant_id, product_id=product_id, on_sale_online=online,
            available_for_sale=node.availableForSale, policy=policy, available=node.inventoryQuantity,
            incoming=incoming, in_collection=bool(node.product.collections.nodes),
            orders_in_window=len(sold.orders), units_in_window=sold.units, order_ids=_named(sold))
    except (ValidationError, ValueError):
        counts["variants_bad_record"] += 1
        return None
    counts["variants_judged"] += 1
    return record


def ledger_counts(counts: dict) -> dict:
    """The counts for the ledger's completion record: numbers and reason codes only (no store text)."""
    return dict(counts)


__all__ = ["AGENT_ID", "LIMIT_NOTE", "build_inventory", "coverage_entry", "ledger_counts"]
