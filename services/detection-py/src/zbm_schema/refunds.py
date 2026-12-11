"""Refund records of a store's orders, for the refund-anomaly check (docs/rr/refund-anomalies.md).

One ``OrderRefundRecord`` per order the store connector read (refunded or not: the rates need every order as a
denominator). Built by ``store_connector.refunds`` from the orders read (ADR 0020 section 4; with the refund switch
on also the order total and the refund lines' amounts, ADR 0020 amendment of Dec 9 2026); nothing about a person is
in it. Every field has a limit, so request_limits can size the detect route's body.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from fractions import Fraction

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from zbm_schema.limits import DiscountCode, Id, Sku
from zbm_schema.money import Money, money_context

# A keyed HMAC-SHA-256 of a store's customer id (store_connector.refunds.customer_key): opaque, fixed length.
CUSTOMER_KEY_PATTERN = r"^hmac-sha256-[0-9a-f]{64}$"
CustomerKey = Annotated[str, StringConstraints(min_length=76, max_length=76, pattern=CUSTOMER_KEY_PATTERN)]

MAX_LINES = 50                  # store_connector.shopify_models.LINE_ITEMS_PER_ORDER
MAX_CODES = 10                  # store_connector.shopify_models.DISCOUNT_APPLICATIONS_PER_ORDER
MAX_LINE_QUANTITY = 10**9       # the connector's own bound on a Shopify line quantity
# Lines per record whose order-adjustment amounts are recorded (RQ-4 per-line disclosure). Bounded by the detect
# route's approved 40 MiB body limit (Dec 9 2026): more would raise it (test_lane_j_leak42.py pins 40 MiB).
MAX_ADJUSTED_LINES = 4
MAX_RULE_COUNT = 1_000_000
MAX_RULE_PERCENT = 10_000


class FinancialStatus(str, Enum):
    """The order's Shopify ``displayFinancialStatus``, lower-cased; ``unknown`` when Shopify gave none."""

    AUTHORIZED = "authorized"
    EXPIRED = "expired"
    PAID = "paid"
    PARTIALLY_PAID = "partially_paid"
    PARTIALLY_REFUNDED = "partially_refunded"
    PENDING = "pending"
    REFUNDED = "refunded"
    VOIDED = "voided"
    UNKNOWN = "unknown"


# Statuses of an order whose money was taken: only these count in the refund-rate denominators.
CAPTURED_STATUSES = frozenset({FinancialStatus.PAID, FinancialStatus.PARTIALLY_PAID,
                               FinancialStatus.PARTIALLY_REFUNDED, FinancialStatus.REFUNDED})


class RefundLine(BaseModel):
    """One line item: what was ordered, what is left after refunds and removals, its price before discounts, and
    the discounts Shopify recorded on the whole line (so the price the customer actually paid can be derived)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sku: Sku = ""
    quantity: int = Field(ge=0, le=MAX_LINE_QUANTITY)
    current_quantity: int = Field(ge=0, le=MAX_LINE_QUANTITY)
    unit_price_usd: Money
    # Sum of the line's discountAllocations (Shopify records them for the whole line, refunded units included).
    # Absent means none was recorded: the net paid price is then the original price.
    line_discount_usd: Money = Decimal("0.00")
    # ADR 0020 amendment (docs/adr/0020-amendment-2026-12-09-refund-lines-and-order-total.md, approved by Andre Dec 9
    # 2026): the money refunded for this line's units, the sum of its refund line items' subtotalSet (after the
    # line's discounts, before tax; shipping and fees are never on a refund line). None when the refund lines were
    # not read (the record's ``refund_lines_read`` is then false); 0.00 when read and nothing was refunded on it.
    refunded_subtotal_usd: Money | None = None

    @model_validator(mode="after")
    def _current_not_above_ordered(self) -> "RefundLine":
        if self.current_quantity > self.quantity:
            raise ValueError("current_quantity cannot exceed quantity")
        with money_context():
            if self.line_discount_usd > self.unit_price_usd * self.quantity:
                raise ValueError("line_discount_usd cannot exceed quantity x unit_price_usd")
        return self

    @property
    def units_refunded_or_removed(self) -> int:
        """Units no longer on the order (refunded, or removed by an edit)."""
        return self.quantity - self.current_quantity

    @property
    def value_usd(self) -> Decimal:
        """quantity x unit price, before discounts, tax and shipping. Exact."""
        with money_context():
            return self.unit_price_usd * self.quantity

    @property
    def net_value_usd(self) -> Decimal:
        """What the customer paid for the whole line: quantity x unit price minus the line's discounts. Exact."""
        with money_context():
            return self.unit_price_usd * self.quantity - self.line_discount_usd

    @property
    def net_unit_price_usd(self) -> Fraction:
        """The net paid price of one unit, as an exact fraction (a line discount need not split into whole cents).
        Zero for a line of zero units."""
        if self.quantity == 0:
            return Fraction(0)
        return Fraction(self.net_value_usd) / self.quantity


class LineAdjustment(BaseModel):
    """RQ-4 disclosure, per line: the money order adjustments actually took off one line's refund lines (each
    refund's adjustment comes off every refund line of that refund, floored at $0.00, so a line can bear less than
    the adjustment, or a line in a refund with no adjustment bears none). Short keys: the record's worst-case size
    sets the detect route's body limit (40 MiB, approved Dec 9)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    line: int = Field(ge=0, le=MAX_LINES - 1)     # index into the record's ``lines``
    usd: Money


def line_has_refund(li: RefundLine) -> bool:
    """A line a refund line can name: units taken off it, or money refunded on it."""
    return li.units_refunded_or_removed > 0 or (li.refunded_subtotal_usd or 0) > 0


class OrderRefundRecord(BaseModel):
    """One order as of the store read: its refund total, its lines and its discount codes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: Id
    placed_at: AwareDatetime
    financial_status: FinancialStatus
    cancelled: bool
    edited: bool
    refunded_usd: Money
    # False when the order has more line items than one page holds: lines is then empty (never a partial list).
    lines_complete: bool
    lines: list[RefundLine] = Field(default_factory=list, max_length=MAX_LINES)
    # False when the order has more discount applications than one page holds, or a code the schema cannot hold:
    # codes is then empty.
    codes_complete: bool
    codes: list[DiscountCode] = Field(default_factory=list, max_length=MAX_CODES)
    # ADR 0020 amendment (Dec 9 2026, read-only, behind RR_STORE_REFUND_CHECKS_ENABLED): true only when every refund
    # line of the order was read and matched to one of its lines; then every line carries refunded_subtotal_usd.
    # False (the default, and every record from before the amendment): no line carries it, and R1 gives no figure
    # for the order's refund (docs/rr/refund-anomalies.md "Which money is the SKU's").
    refund_lines_read: bool = False
    # The order's total as Shopify records it (totalPriceSet, shop currency): items after discounts, shipping and
    # tax. None when not read; R2 then uses its allowance rule.
    order_total_usd: Money | None = None
    # RQ-4 (APPROVED BY ANDRE 2026-12-09, voice): the order adjustments (Refund.orderAdjustments, absolute amounts) of
    # the refunds that have refund lines: a restocking fee or refund discrepancy the store kept, or another
    # adjustment. Already taken off every refund line of the same refund (each line's refunded_subtotal_usd is net of
    # it); kept here only so a finding can disclose it. None when there were none, or when not read (records from
    # before RQ-4, or refund lines not read); only with refund_lines_read.
    refund_adjustments_usd: Money | None = None
    # RQ-4 per-line disclosure (AEGIS rt-counterfeit p61, Dec 11 2026): for each line that order adjustments took
    # money off, what they took (ascending line index, amounts above $0.00, each with the line's refunded subtotal at
    # most the line's value). Only with refund_adjustments_usd. None when not recorded: a record from before this
    # field, more lines bore adjustments than the list holds, or a line the list could not truthfully name (each
    # SKU's finding then says the amount off its lines was not recorded, never the order's total as its own; one
    # line or several: AEGIS rt-revenant p67).
    refund_adjustment_lines: list[LineAdjustment] | None = Field(default=None, max_length=MAX_ADJUSTED_LINES)
    # Customer matching (own switch, default off; Order.customer.id ONLY): a keyed HMAC-SHA-256 of the store's
    # customer id, never the id. None for a guest order, when the switch is off, or when the read gave up the
    # customer form. Used only to match two orders of the same customer; never in a finding, report or log.
    customer_key: CustomerKey | None = None

    @model_validator(mode="after")
    def _incomplete_lists_are_empty(self) -> "OrderRefundRecord":
        if not self.lines_complete and self.lines:
            raise ValueError("lines must be empty when lines_complete is false")
        if self.refund_lines_read and not self.lines_complete:
            raise ValueError("refund_lines_read needs a complete list of lines")
        if self.refund_adjustments_usd is not None and not self.refund_lines_read:
            raise ValueError("refund_adjustments_usd is given only with refund_lines_read")
        if self.refund_adjustment_lines is not None:
            if self.refund_adjustments_usd is None:
                raise ValueError("refund_adjustment_lines is given only with refund_adjustments_usd")
            idx = [a.line for a in self.refund_adjustment_lines]
            if idx != sorted(set(idx)) or any(i >= len(self.lines) for i in idx):
                raise ValueError("refund_adjustment_lines: distinct indexes of lines, ascending")
            if any(a.usd <= 0 for a in self.refund_adjustment_lines):
                raise ValueError("refund_adjustment_lines: amounts above 0.00 only")
            # AEGIS rt-gremlin p101 (Dec 11 2026): an entry is money that came off one line's refund lines, and what
            # stayed on them is refunded_subtotal_usd, so together they are never above the line's value
            # (quantity x unit price, before discounts). The connector writes no list that breaks this (it records
            # 'not recorded' instead), so only a record the connector did not write is refused.
            # An entry above refund_adjustments_usd, or on a line with no refund, is NOT refused (AEGIS rt-revenant
            # p102: the d8dbb47 connector wrote both); the agent reads such a record as the current connector would
            # have written it (agents.refund_anomalies._adjusted_by_sku).
            with money_context():
                if any(a.usd + (self.lines[a.line].refunded_subtotal_usd or 0) > self.lines[a.line].value_usd
                       for a in self.refund_adjustment_lines):
                    raise ValueError("refund_adjustment_lines: an amount plus the line's refunded_subtotal_usd "
                                     "above the line's quantity x unit_price_usd")
        if any((li.refunded_subtotal_usd is not None) != self.refund_lines_read for li in self.lines):
            raise ValueError("refunded_subtotal_usd is given on every line exactly when refund_lines_read is true")
        if not self.codes_complete and self.codes:
            raise ValueError("codes must be empty when codes_complete is false")
        if any(not c for c in self.codes):
            raise ValueError("a discount code cannot be empty")
        return self

    @property
    def item_value_usd(self) -> Decimal:
        """Sum of the lines' quantity x unit price (before discounts, tax and shipping). Exact."""
        return sum((li.value_usd for li in self.lines), Decimal("0.00"))

    def snapshot_json(self) -> dict:
        """The record as the store snapshot carries it. ``customer_key`` and ``refund_adjustments_usd`` are left out
        when there is none, so with the customer switch off, and on a store with no order adjustment, a record is
        byte-for-byte what it was before they existed."""
        absent = {k for k in ("customer_key", "refund_adjustments_usd", "refund_adjustment_lines")
                  if getattr(self, k) is None}
        return self.model_dump(mode="json", exclude=absent or None)


class RefundAnomalyRules(BaseModel):
    """The check's thresholds (docs/rr/refund-anomalies.md "Rules" gives the reason for each default).

    Rates are compared as exact fractions; percentages are whole numbers (300 means 3x; 10 means 10 points)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # R1: one SKU's refunded-unit rate against the rest of the store's.
    sku_min_units_sold: int = Field(default=20, ge=1, le=MAX_RULE_COUNT)
    sku_min_units_refunded: int = Field(default=5, ge=1, le=MAX_RULE_COUNT)
    sku_baseline_min_units: int = Field(default=50, ge=1, le=MAX_RULE_COUNT)
    # R3: one discount code's refunded-order rate against orders without it.
    code_min_orders: int = Field(default=20, ge=1, le=MAX_RULE_COUNT)
    code_min_refunded_orders: int = Field(default=5, ge=1, le=MAX_RULE_COUNT)
    code_baseline_min_orders: int = Field(default=50, ge=1, le=MAX_RULE_COUNT)
    # R1 and R3: the rate must be at least this many times the baseline (percent) AND this many points above it.
    rate_ratio_pct: int = Field(default=300, ge=101, le=MAX_RULE_PERCENT)
    rate_min_gap_points: int = Field(default=10, ge=1, le=100)
    # R2: refund above the order's item value plus an allowance for the shipping and tax the connector does not read:
    # the fixed amount (shipping) PLUS this share of the item value (sales tax). Defaults: $90.00 covers shipping up
    # to $89.99 and 12% covers US combined sales tax up to 11.5% with its rounding (docs/rr/refund-anomalies.md R2).
    over_refund_allowance_pct: int = Field(default=12, ge=0, le=MAX_RULE_PERCENT)
    over_refund_allowance_usd: Money = Decimal("90.00")
    # R4: a refund with no unit refunded, of at least this share of the item value and at least this amount.
    kept_items_min_share_pct: int = Field(default=50, ge=1, le=100)
    kept_items_min_usd: Money = Decimal("25.00")
