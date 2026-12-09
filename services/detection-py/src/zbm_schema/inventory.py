"""Stock and inventory-policy records, minimised (docs/rr/inventory-leaks.md "Inputs").

The platform-agnostic shape the inventory-leaks agent reads (Lane S). The Shopify connector fills it
(store_connector/inventory.py) only when the inventory switch is on; nothing here is Shopify-specific beyond the id
prefixes. No customer data exists in these records: a record holds one variant's stock count, its selling policy,
whether stock is on the way, whether its product is in a collection, and how many orders of the read window included
it (with at most ``MAX_ORDERS_NAMED`` of their ids).

Every list and string is bounded so the detect route's body limit can be computed (request_limits.py). Types are
strict (a bool is a JSON boolean, an int a JSON integer).

No rule in this lane carries a dollar figure (docs/rr/inventory-leaks.md "Money rule"): a stock count is not money,
and the read holds no money that moved because a variant was out of stock or oversold.

What the read could not check is counted, never silently dropped: ``INVENTORY_GAP_SPECS`` is the one list of gap
counters. The connector's coverage reason and the client report's "Not checked" line are both built from it, and
``check_inventory_counts`` refuses a counts dict with a key that is neither a gap nor a read statistic, or a value of
the wrong kind (fail closed).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .limits import Id

# One request to the detect route carries every record of one snapshot.
MAX_INVENTORY_RECORDS = 1000
# Order ids named on one record (the newest first); the record's counts say how many there were in all.
MAX_ORDERS_NAMED = 10
# Bounds of the counts a record holds. Shopify's inventory quantities are Ints; the bounds keep the body limit
# computable and are far above any real store's stock.
MAX_STOCK = 10**9
MAX_ORDERS_IN_WINDOW = 10**6
MAX_UNITS_IN_WINDOW = 10**15

VARIANT_PREFIX = "shopify-variant-"
PRODUCT_PREFIX = "shopify-product-"
ORDER_PREFIX = "shopify-order-"
VARIANT_ID_PATTERN = r"^shopify-variant-[1-9][0-9]{0,19}$"
PRODUCT_ID_PATTERN = r"^shopify-product-[1-9][0-9]{0,19}$"
ORDER_ID_PATTERN = r"^shopify-order-[1-9][0-9]{0,19}$"
MAX_NUMERIC_ID_DIGITS = 20



class Policy(str, Enum):
    """The variant's selling policy when out of stock: DENY (stop selling), CONTINUE (keep selling), or UNKNOWN (a
    value this version does not know; never read as either)."""

    DENY = "DENY"
    CONTINUE = "CONTINUE"
    UNKNOWN = "UNKNOWN"


def canonical_numeric_id(raw: object) -> str | None:
    """Shopify's decimal id digits, or None when ``raw`` is not 1-20 ASCII digits naming a positive number without a
    leading zero. A non-canonical id is refused (counted by the caller), never rewritten: the same id must name the
    same entity in every lane (Lane R AEGIS finding MRG-T4)."""
    if not isinstance(raw, str) or not (1 <= len(raw) <= MAX_NUMERIC_ID_DIGITS and raw.isascii() and raw.isdigit()):
        return None
    return raw if raw[0] != "0" else None


def _id(prefix: str, pattern: str) -> Any:
    """An Id with its own prefix pattern and its exact longest length (prefix + 20 digits)."""
    return Annotated[Id, StringConstraints(max_length=len(prefix) + MAX_NUMERIC_ID_DIGITS, pattern=pattern)]


VariantId = _id(VARIANT_PREFIX, VARIANT_ID_PATTERN)
ProductId = _id(PRODUCT_PREFIX, PRODUCT_ID_PATTERN)
OrderId = _id(ORDER_PREFIX, ORDER_ID_PATTERN)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class InventoryVariantRecord(_Strict):
    """One variant whose inventory Shopify tracks, as the read found it.

    ``available``: the variant's sellable quantity (None: not given). ``incoming``: units on the way to every location
    the variant is stocked at (None: not read in full). ``orders_in_window`` / ``units_in_window``: orders of the read
    window (not test, not cancelled) with a line for this variant, and the units on those lines. ``order_ids``: at most
    ``MAX_ORDERS_NAMED`` of those orders, newest first, no repeats."""

    variant_id: VariantId
    product_id: ProductId
    on_sale_online: bool
    available_for_sale: bool
    policy: Policy
    available: int | None = Field(default=None, ge=-MAX_STOCK, le=MAX_STOCK)
    incoming: int | None = Field(default=None, ge=0, le=MAX_STOCK)
    in_collection: bool
    orders_in_window: int = Field(ge=0, le=MAX_ORDERS_IN_WINDOW)
    units_in_window: int = Field(ge=0, le=MAX_UNITS_IN_WINDOW)
    order_ids: list[OrderId] = Field(max_length=MAX_ORDERS_NAMED)

    @model_validator(mode="after")
    def _consistent(self) -> "InventoryVariantRecord":
        """Order ids name distinct orders, never more than the count, and a count of orders has units."""
        if len(set(self.order_ids)) != len(self.order_ids):
            raise ValueError("an order id is named twice on one inventory record")
        if len(self.order_ids) > self.orders_in_window:
            raise ValueError("more order ids named than orders counted")
        if self.orders_in_window and not self.units_in_window:
            raise ValueError("orders counted with no units")
        return self


class InventoryInput(_Strict):
    """Everything the inventory check reads from one snapshot: the variant records an inventory rule selects."""

    variants: list[InventoryVariantRecord] = Field(max_length=MAX_INVENTORY_RECORDS)

    @model_validator(mode="after")
    def _unique(self) -> "InventoryInput":
        """Two records under one id would make a finding ambiguous: refused, never resolved to either."""
        if len({v.variant_id for v in self.variants}) != len(self.variants):
            raise ValueError("a variant id appears twice in the inventory records")
        return self


INV1, INV2, INV3 = "inv_out_of_stock_linked", "inv_oversold", "inv_continue_no_incoming"


def inventory_rules(record: InventoryVariantRecord) -> tuple[str, ...]:
    """The rules ``record`` meets, in rule order (docs/rr/inventory-leaks.md "The rules"). The connector selects
    records and the agent judges them with this one function.

    - INV-1: on sale online, available <= 0, cannot be bought now, and still sold in the window or in a collection.
    - INV-2: available < 0 and the policy is not "continue selling when out of stock" (DENY or not known).
    - INV-3: on sale online, the policy is "continue selling when out of stock", and no stock is on the way."""
    fired = []
    out = record.available is not None and record.available <= 0
    if (record.on_sale_online and out and not record.available_for_sale
            and (record.orders_in_window > 0 or record.in_collection)):
        fired.append(INV1)
    if record.available is not None and record.available < 0 and record.policy is not Policy.CONTINUE:
        fired.append(INV2)
    if record.on_sale_online and record.policy is Policy.CONTINUE and record.incoming == 0:
        fired.append(INV3)
    return tuple(fired)


# ---- read statistics and gaps (the one list) --------------------------------------------------------------------

# The checks a gap can disable, keyed by methodology id. Each phrase completes "not checked for ...".
INVENTORY_CHECKS: dict[str, tuple[str, str]] = {
    INV1: ("INV-1", "an out-of-stock variant still sold or linked from a collection"),
    INV2: ("INV-2", "stock sold below zero"),
    INV3: ("INV-3", "selling past zero with no stock on the way"),
}
_ALL_CHECKS = (INV1, INV2, INV3)
_ORDER_CHECKS = (INV1, INV2)


@dataclass(frozen=True)
class InventoryGap:
    """One gap counter: the kind of value it holds (``count``: an int >= 0; ``reason``: None or a code naming why a
    list was cut short), what was missed (``{n}`` is a count's value) and the checks it disables. The client sentence
    is built from ``skips``, so it cannot name fewer checks than the gap skips."""

    kind: str
    what: str
    skips: tuple[str, ...]

    def sentence(self, n: int) -> str:
        """The "Not checked" sentence for ``n`` (> 0) of this gap."""
        checks = " or ".join(f"{INVENTORY_CHECKS[c][1]} ({INVENTORY_CHECKS[c][0]})" for c in self.skips)
        who = "they were" if self.kind == "count" else "some were"
        return f"{self.what.format(n=n)}, so {who} not checked for {checks}"


INVENTORY_GAP_SPECS: dict[str, InventoryGap] = {
    "read_failed": InventoryGap("reason", "the variant and stock read stopped before it finished", _ALL_CHECKS),
    "variants_truncated_by": InventoryGap("reason", "the variant list was not read to its end", _ALL_CHECKS),
    "variants_bad_record": InventoryGap("count", "{n} variants came back in a form we could not read", _ALL_CHECKS),
    "variants_quantity_missing": InventoryGap("count", "{n} variants with tracked stock came back with no stock count",
                                              _ORDER_CHECKS),
    "variants_policy_unknown": InventoryGap("count", "{n} variants came back with a selling policy this version does "
                                                     "not know", (INV3,)),
    "variants_incoming_unread": InventoryGap("count", "{n} variants on sale online that keep selling past zero are "
                                                      "stocked at more locations than one read holds, or their stock "
                                                      "on the way could not be read", (INV3,)),
    "variant_records_over_cap": InventoryGap("count", "{n} more variants matched a check than one request carries",
                                             _ALL_CHECKS),
    "orders_truncated_by": InventoryGap("reason", "the orders read stopped before the start of the window",
                                        _ORDER_CHECKS),
    "orders_id_unusable": InventoryGap("count", "{n} orders came back with an id that is not a canonical Shopify id",
                                       _ORDER_CHECKS),
    "orders_lines_over_cap": InventoryGap("count", "{n} orders had more lines than one page holds",
                                          _ORDER_CHECKS),
    "lines_variant_unreadable": InventoryGap("count", "{n} order lines came back with a variant we could not read",
                                             _ORDER_CHECKS),
}

# Counts that describe what was read and limit no check.
INVENTORY_READ_STATS = frozenset({
    "variants_read", "variants_offered_online", "variants_tracked", "variants_untracked", "variants_judged",
    "variant_records", "orders_read", "orders_out_of_scope", "lines_read", "lines_no_variant",
})
UNRECOGNISED_GAP = "{n} other read gaps were reported that this version does not recognise; treat them as not checked"


class InventoryCountsError(ValueError):
    """A counts value of the wrong kind: the read's gaps cannot be stated, so the counts are refused rather than read
    as "no gap" (fail closed)."""


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _gap_size(key: str, value: Any) -> int:
    """How many of a gap ``value`` reports (0: none). A value of the wrong kind raises InventoryCountsError. An unknown
    key may hold a count or a reason and is disclosed when non-zero."""
    gap = INVENTORY_GAP_SPECS.get(key)
    kinds = (gap.kind,) if gap is not None else ("count", "reason")
    if "count" in kinds and _is_count(value):
        return value
    if "reason" in kinds and (value is None or value == 0) and not isinstance(value, bool):
        return 0
    if "reason" in kinds and isinstance(value, str) and value.strip() and value.isprintable():
        return 1
    raise InventoryCountsError(f"inventory counts value of the wrong kind for {key!r}")


def inventory_gaps(counts: Mapping[str, Any] | None) -> list[str]:
    """The "Not checked" sentences for an inventory read's counts, in ``INVENTORY_GAP_SPECS`` order. A non-zero key that
    is neither a gap nor a read statistic is disclosed as an unrecognised gap, never ignored. Raises
    InventoryCountsError for a value of the wrong kind, including a read statistic that is not a count."""
    if not counts:
        return []
    bad = sorted(k for k in INVENTORY_READ_STATS if k in counts and not _is_count(counts[k]))
    if bad:
        raise InventoryCountsError(f"inventory read statistics that are not counts: {bad}")
    out = [gap.sentence(n) for key, gap in INVENTORY_GAP_SPECS.items() if (n := _gap_size(key, counts.get(key, 0)))]
    unknown = sum(1 for k, v in counts.items()
                  if k not in INVENTORY_GAP_SPECS and k not in INVENTORY_READ_STATS and _gap_size(k, v))
    if unknown:
        out.append(UNRECOGNISED_GAP.format(n=unknown))
    return out


def check_inventory_counts(counts: Mapping[str, Any]) -> None:
    """Raise when a counts key is neither a read statistic nor a gap (a new counter must be classified, and so
    disclosed, before the connector can emit it), or when a value is of the wrong kind."""
    unknown = sorted(set(counts) - INVENTORY_READ_STATS - set(INVENTORY_GAP_SPECS))
    if unknown:
        raise RuntimeError(f"inventory counts not classified as gap or read statistic: {unknown}")
    inventory_gaps(counts)
