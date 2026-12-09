"""Pricing and margin records, minimised (docs/rr/margin-leaks.md "Inputs").

The platform-agnostic shape the margin-leaks agent reads. The Shopify connector fills it (store_connector/margins.py)
only when the margin switch is on; nothing here is Shopify-specific beyond the id prefixes. No customer data exists in
these records: a variant record holds prices and the merchant's recorded unit cost, a line record holds one order
line's units, prices and the recorded cost of its variant.

Every list and string is bounded so the detect route's body limit can be computed (request_limits.py). Types are
strict (a bool is a JSON boolean, an int a JSON integer), and money is a two-decimal JSON string.

What the read could not check is counted, never silently dropped: ``MARGIN_GAP_SPECS`` is the one list of gap
counters. The connector's coverage reason and the client report's "Not checked" line are both built from it, and
``check_margin_counts`` refuses a counts dict with a key that is neither a gap nor a read statistic, or a value of
the wrong kind (fail closed).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .limits import MAX_LINE_ITEMS_PER_ORDER, Id
from .money import MAX_MONEY, Money, money_context

# One request to the detect route carries every record of one snapshot, so each list is at most the batch cap.
MAX_VARIANT_RECORDS = 1000
MAX_LINE_RECORDS = 1000
# Units on one order line. Shopify's LineItem.quantity is an Int; the bound keeps units x price inside MAX_MONEY
# checks cheap and the body limit computable.
MAX_LINE_UNITS = 1_000_000

VARIANT_ID_PATTERN = r"^shopify-variant-[1-9][0-9]{0,19}$"
PRODUCT_ID_PATTERN = r"^shopify-product-[1-9][0-9]{0,19}$"
# Order ids are the order agents' own form (translate(): "shopify-order-" + legacyResourceId as read, no leading-zero
# stripping), so one order is one correlation entity across checks (AEGIS MRG-T4). Variant and product ids stay
# canonical (Lane A's form).
ORDER_ID_PATTERN = r"^shopify-order-[0-9]{1,20}$"
VARIANT_PREFIX = "shopify-variant-"
PRODUCT_PREFIX = "shopify-product-"
ORDER_PREFIX = "shopify-order-"
MAX_NUMERIC_ID_DIGITS = 20


def canonical_numeric_id(raw: str) -> str | None:
    """Shopify's decimal id digits without leading zeros, or None when ``raw`` is not 1-20 ASCII digits naming a
    positive number (Shopify ids are never zero). The same rule as Lane A's catalog ids, so a variant both lanes name
    has one id."""
    if not (1 <= len(raw) <= MAX_NUMERIC_ID_DIGITS and raw.isascii() and raw.isdigit()):
        return None
    return raw.lstrip("0") or None


def _id(prefix: str, pattern: str):
    """An Id with its own prefix pattern and its exact longest length (prefix + 20 digits)."""
    return Annotated[Id, StringConstraints(max_length=len(prefix) + MAX_NUMERIC_ID_DIGITS, pattern=pattern)]


VariantId = _id(VARIANT_PREFIX, VARIANT_ID_PATTERN)
ProductId = _id(PRODUCT_PREFIX, PRODUCT_ID_PATTERN)
OrderId = _id(ORDER_PREFIX, ORDER_ID_PATTERN)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class VariantPriceRecord(_Strict):
    """One variant of a product the Online Store offers (status ACTIVE and published there), with its price, its
    compare-at price and the unit cost the merchant recorded in Shopify (None: no cost recorded)."""

    variant_id: VariantId
    product_id: ProductId
    available_for_sale: bool
    price_usd: Money
    compare_at_price_usd: Money | None = None
    unit_cost_usd: Money | None = None


class OrderLineCostRecord(_Strict):
    """One order line the store kept in full (paid, no refund, no edit, every unit still on the order), with the
    discounts recorded on the line itself and the recorded unit cost of its variant.

    ``line_discount_usd`` is the sum of the line's discount allocations from LINE-level discount applications only
    (Shopify ``targetSelection`` ENTITLED or EXPLICIT). Allocations of ORDER-level discounts (``targetSelection`` ALL)
    are not in it, and ``order_discount_not_counted`` says one was on the order (on this line or on any other line of
    it, AEGIS MRG-T3): the order's figure is then a floor."""

    order_id: OrderId
    line_position: int = Field(ge=0, lt=MAX_LINE_ITEMS_PER_ORDER)
    variant_id: VariantId
    units: int = Field(ge=1, le=MAX_LINE_UNITS)
    unit_price_usd: Money
    line_discount_usd: Money
    unit_cost_usd: Money
    order_discount_not_counted: bool

    @model_validator(mode="after")
    def _totals_in_range(self):
        """The line's totals stay inside the money range, and the line discount is at most what the line cost the
        shopper before discounts (a larger one is not a line Shopify records; the connector counts such a line as
        not checked)."""
        with money_context():
            gross = self.unit_price_usd * self.units
            cost = self.unit_cost_usd * self.units
        if gross > MAX_MONEY or cost > MAX_MONEY:
            raise ValueError("an order line's total is outside the money range")
        if self.line_discount_usd > gross:
            raise ValueError("an order line's discount is more than its price before discounts")
        return self


class MarginInput(_Strict):
    """Everything the margin check reads from one snapshot: the variant records that a variant rule selects and the
    order line records sold below their recorded cost (docs/rr/margin-leaks.md "Inputs")."""

    variants: list[VariantPriceRecord] = Field(max_length=MAX_VARIANT_RECORDS)
    order_lines: list[OrderLineCostRecord] = Field(max_length=MAX_LINE_RECORDS)

    @model_validator(mode="after")
    def _unique(self):
        """Two records under one id would make a finding ambiguous: refused, never resolved to either."""
        if len({v.variant_id for v in self.variants}) != len(self.variants):
            raise ValueError("a variant id appears twice in the margin records")
        keys = [(li.order_id, li.line_position) for li in self.order_lines]
        if len(set(keys)) != len(keys):
            raise ValueError("an order line appears twice in the margin records")
        return self


def variant_rules(record: VariantPriceRecord) -> tuple[str, ...]:
    """The variant rules ``record`` meets, in rule order: ``margin_below_cost`` (MR-1: the price is below the recorded
    unit cost) and ``margin_compare_at`` (MR-2: the compare-at price is below the price). The connector selects
    records and the agent judges them with this one function."""
    fired = []
    if record.unit_cost_usd is not None and record.price_usd < record.unit_cost_usd:
        fired.append("margin_below_cost")
    if record.compare_at_price_usd is not None and record.compare_at_price_usd < record.price_usd:
        fired.append("margin_compare_at")
    return tuple(fired)


def line_shortfall(record: OrderLineCostRecord) -> Decimal:
    """What the line's units cost the store (recorded unit cost x units) minus what the shopper paid for them after
    the line's own discounts, never below zero and never above the recorded cost of the units. Exact cents."""
    with money_context():
        cost = record.unit_cost_usd * record.units
        net = record.unit_price_usd * record.units - record.line_discount_usd
        short = cost - max(net, Decimal("0.00"))
    return min(max(short, Decimal("0.00")), cost)


# ---- read statistics and gaps (the one list) --------------------------------------------------------------------

# The checks a gap can disable, keyed by methodology id. Each phrase completes "not checked for ...".
MARGIN_CHECKS: dict[str, tuple[str, str]] = {
    "margin_below_cost": ("MR-1", "a price below the recorded unit cost"),
    "margin_compare_at": ("MR-2", "a compare-at price below the price"),
    "margin_line_below_cost": ("MR-3", "a sale below the recorded unit cost"),
}

_VARIANT_CHECKS = ("margin_below_cost", "margin_compare_at")
_ALL_CHECKS = (*_VARIANT_CHECKS, "margin_line_below_cost")


@dataclass(frozen=True)
class MarginGap:
    """One gap counter: the kind of value it holds (``count``: an int >= 0; ``reason``: None or a code naming why a
    list was cut short), what was missed (``{n}`` is a count's value) and the checks it disables. The client sentence
    is built from ``skips``, so it cannot name fewer checks than the gap skips."""

    kind: str
    what: str
    skips: tuple[str, ...]

    def sentence(self, n: int) -> str:
        """The "Not checked" sentence for ``n`` (> 0) of this gap."""
        checks = " or ".join(f"{MARGIN_CHECKS[c][1]} ({MARGIN_CHECKS[c][0]})" for c in self.skips)
        who = "they were" if self.kind == "count" else "some were"
        return f"{self.what.format(n=n)}, so {who} not checked for {checks}"


MARGIN_GAP_SPECS: dict[str, MarginGap] = {
    "read_failed": MarginGap("reason", "the variant and cost read stopped before it finished", _ALL_CHECKS),
    "variants_truncated_by": MarginGap("reason", "the variant list was not read to its end", _ALL_CHECKS),
    "orders_read_without_variant": MarginGap("reason", "the orders were answered without each line's product "
                                                       "variant", _ALL_CHECKS),
    "variants_bad_record": MarginGap("count", "{n} variants came back with an id, price or status we could not read",
                                     _VARIANT_CHECKS),
    "variants_cost_missing": MarginGap("count", "{n} variants on sale online have no unit cost recorded in Shopify",
                                       ("margin_below_cost",)),
    "variants_cost_unusable": MarginGap("count", "{n} variants on sale online have a unit cost that is not in US "
                                                 "dollars to the cent", ("margin_below_cost",)),
    "variant_records_over_cap": MarginGap("count", "{n} more variants matched a variant check than one request "
                                                   "carries", _VARIANT_CHECKS),
    "orders_partially_refunded": MarginGap("count", "{n} partly refunded orders were left out",
                                           ("margin_line_below_cost",)),
    "orders_refund_recorded": MarginGap("count", "{n} orders with a refund recorded were left out",
                                        ("margin_line_below_cost",)),
    "orders_edited": MarginGap("count", "{n} edited orders were left out", ("margin_line_below_cost",)),
    "orders_lines_over_cap": MarginGap("count", "{n} orders with more lines or discounts than one page holds were "
                                                "left out", ("margin_line_below_cost",)),
    "orders_status_unknown": MarginGap("count", "{n} orders with no financial status were left out",
                                       ("margin_line_below_cost",)),
    "orders_money_unusable": MarginGap("count", "{n} orders with money not in US dollars to the cent were left out",
                                       ("margin_line_below_cost",)),
    "lines_units_removed": MarginGap("count", "{n} order lines had units refunded or removed",
                                     ("margin_line_below_cost",)),
    "lines_no_variant": MarginGap("count", "{n} order lines name no product variant (a custom item or a deleted "
                                           "variant)", ("margin_line_below_cost",)),
    "lines_variant_not_read": MarginGap("count", "{n} order lines are for a variant the read did not return",
                                        ("margin_line_below_cost",)),
    "lines_cost_missing": MarginGap("count", "{n} order lines are for a variant with no unit cost recorded",
                                    ("margin_line_below_cost",)),
    "lines_cost_unusable": MarginGap("count", "{n} order lines are for a variant whose unit cost is not in US "
                                              "dollars to the cent", ("margin_line_below_cost",)),
    "lines_discount_unreadable": MarginGap("count", "{n} order lines carry a discount we could not attribute to a "
                                                    "discount on the order, or larger than the line's price",
                                           ("margin_line_below_cost",)),
    "lines_bad_record": MarginGap("count", "{n} order lines had a unit count or amounts outside what the check holds",
                                  ("margin_line_below_cost",)),
    "line_records_over_cap": MarginGap("count", "{n} more order lines were below cost than one request carries",
                                       ("margin_line_below_cost",)),
}

# Counts that describe what was read and limit no check (orders out of scope by definition included: a test,
# cancelled, unpaid or fully refunded order kept no money, so there is nothing to check on it).
MARGIN_READ_STATS = frozenset({
    "variants_read", "variants_offered_online", "variants_with_cost", "variant_records",
    "variants_checked", "variants_checked_against_cost",
    "orders_read", "orders_checked", "orders_out_of_scope", "lines_checked", "line_records",
    "lines_with_order_discount_not_counted",
})
UNRECOGNISED_GAP = "{n} other read gaps were reported that this version does not recognise; treat them as not checked"


class MarginCountsError(ValueError):
    """A counts value of the wrong kind: the read's gaps cannot be stated, so the counts are refused rather than read
    as "no gap" (fail closed)."""


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _gap_size(key: str, value: Any) -> int:
    """How many of a gap ``value`` reports (0: none). A value of the wrong kind raises MarginCountsError. An unknown
    key may hold a count or a reason and is disclosed when non-zero."""
    gap = MARGIN_GAP_SPECS.get(key)
    kinds = (gap.kind,) if gap is not None else ("count", "reason")
    if "count" in kinds and _is_count(value):
        return value
    if "reason" in kinds and (value is None or value == 0) and not isinstance(value, bool):
        return 0
    if "reason" in kinds and isinstance(value, str) and value.strip() and value.isprintable():
        return 1
    raise MarginCountsError(f"margin counts value of the wrong kind for {key!r}")


def margin_gaps(counts: Mapping[str, Any] | None) -> list[str]:
    """The "Not checked" sentences for a margin read's counts, in ``MARGIN_GAP_SPECS`` order. A non-zero key that is
    neither a gap nor a read statistic is disclosed as an unrecognised gap, never ignored. Raises MarginCountsError
    for a value of the wrong kind, including a read statistic that is not a count."""
    if not counts:
        return []
    bad = sorted(k for k in MARGIN_READ_STATS if k in counts and not _is_count(counts[k]))
    if bad:
        raise MarginCountsError(f"margin read statistics that are not counts: {bad}")
    out = [gap.sentence(n) for key, gap in MARGIN_GAP_SPECS.items() if (n := _gap_size(key, counts.get(key, 0)))]
    unknown = sum(1 for k, v in counts.items()
                  if k not in MARGIN_GAP_SPECS and k not in MARGIN_READ_STATS and _gap_size(k, v))
    if unknown:
        out.append(UNRECOGNISED_GAP.format(n=unknown))
    return out


def check_margin_counts(counts: Mapping[str, Any]) -> None:
    """Raise when a counts key is neither a read statistic nor a gap (a new counter must be classified, and so
    disclosed, before the connector can emit it), or when a value is of the wrong kind."""
    unknown = sorted(set(counts) - MARGIN_READ_STATS - set(MARGIN_GAP_SPECS))
    if unknown:
        raise RuntimeError(f"margin counts not classified as gap or read statistic: {unknown}")
    margin_gaps(counts)
