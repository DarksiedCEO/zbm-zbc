"""Refund records of a store's orders, for the refund-anomaly check (docs/rr/refund-anomalies.md).

One ``OrderRefundRecord`` per order the store connector read (refunded or not: the rates need every order as a
denominator). Built by ``store_connector.refunds`` from fields the connector already fetches (ADR 0020 section 4);
nothing about a person is in it. Every field has a limit, so request_limits can size the detect route's body.
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from zbm_schema.limits import DiscountCode, Id, Sku
from zbm_schema.money import Money

MAX_LINES = 50                  # store_connector.shopify_models.LINE_ITEMS_PER_ORDER
MAX_CODES = 10                  # store_connector.shopify_models.DISCOUNT_APPLICATIONS_PER_ORDER
MAX_LINE_QUANTITY = 10**9       # the connector's own bound on a Shopify line quantity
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
    """One line item: what was ordered, what is left after refunds and removals, and its price before discounts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sku: Sku = ""
    quantity: int = Field(ge=0, le=MAX_LINE_QUANTITY)
    current_quantity: int = Field(ge=0, le=MAX_LINE_QUANTITY)
    unit_price_usd: Money

    @model_validator(mode="after")
    def _current_not_above_ordered(self) -> "RefundLine":
        if self.current_quantity > self.quantity:
            raise ValueError("current_quantity cannot exceed quantity")
        return self

    @property
    def units_refunded_or_removed(self) -> int:
        """Units no longer on the order (refunded, or removed by an edit)."""
        return self.quantity - self.current_quantity

    @property
    def value_usd(self) -> Decimal:
        """quantity x unit price, before discounts, tax and shipping. Exact."""
        return self.unit_price_usd * self.quantity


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

    @model_validator(mode="after")
    def _incomplete_lists_are_empty(self) -> "OrderRefundRecord":
        if not self.lines_complete and self.lines:
            raise ValueError("lines must be empty when lines_complete is false")
        if not self.codes_complete and self.codes:
            raise ValueError("codes must be empty when codes_complete is false")
        if any(not c for c in self.codes):
            raise ValueError("a discount code cannot be empty")
        return self

    @property
    def item_value_usd(self) -> Decimal:
        """Sum of the lines' quantity x unit price (before discounts, tax and shipping). Exact."""
        return sum((li.value_usd for li in self.lines), Decimal("0.00"))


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
    # R2: refund above the order's item value plus the larger of these two allowances (shipping and tax, unread).
    over_refund_allowance_pct: int = Field(default=20, ge=0, le=MAX_RULE_PERCENT)
    over_refund_allowance_usd: Money = Decimal("50.00")
    # R4: a refund with no unit refunded, of at least this share of the item value and at least this amount.
    kept_items_min_share_pct: int = Field(default=50, ge=1, le=100)
    kept_items_min_usd: Money = Decimal("25.00")
