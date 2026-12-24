"""Shipping and FX records of a store's orders, and the client's rules, for the shipping-fee check (Lane N).

docs/rr/shipping-and-fee-leaks.md. One ``ShipFeeOrderRecord`` per order the store connector read with the
shipping-fee query (``store_connector.shipping_fee``); nothing about a person is in it. ``ShippingFeeRules`` are the
client's own numbers (rate floors, free-shipping threshold, reference FX rates), written by Andre in the client's
connection entry. Every field has a limit, so request_limits can size the detect route's body.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from zbm_schema.limits import CURRENCY_PATTERN, DATE_PATTERN, FX_RATE_PATTERN, PRESENTMENT_AMOUNT_PATTERN, Id
from zbm_schema.money import ExactBool, ExactInt, Money, PositiveMoney

MAX_SHIPPING_LINES = 5              # store_connector.shopify_models.SHIPPING_LINES_PER_ORDER
MAX_UNITS = 10**11                  # 50 lines x the connector's bound of 10^9 units per line
RATE_CODE_MAX_CHARS = 64            # like a SKU; a longer code is kept as "" and never matches a floor
MAX_FLOORS = 50
MAX_REFERENCE_RATES = 1000
MAX_RULE_COUNT = 1_000_000
# Patterns (zbm_schema.limits, ASCII-safe for request sizing): a presentment amount as Shopify writes it
# (non-negative; JPY has no decimals, a few currencies have three); a reference rate, USD per one unit of the foreign
# currency, plain decimal, up to 10 decimal places; a calendar date.


class OrderFinancialStatus(str, Enum):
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


# Statuses of an order whose money was taken: the only ones the rules read.
CAPTURED = frozenset({OrderFinancialStatus.PAID, OrderFinancialStatus.PARTIALLY_PAID,
                      OrderFinancialStatus.PARTIALLY_REFUNDED, OrderFinancialStatus.REFUNDED})


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ShippingCharge(_Frozen):
    """One shipping line: the rate's code ("" for custom shipping), its price before and after shipping discounts."""

    # Store text: the connector keeps only printable codes; anything that prints it quotes it (repr) or escapes it.
    code: str = Field(default="", max_length=RATE_CODE_MAX_CHARS)
    original_usd: Money
    charged_usd: Money


class ShipFeeOrderRecord(_Frozen):
    """One order as of the store read: line totals, refunds, shipping lines and the order total in both currencies."""

    order_id: Id
    placed_at: AwareDatetime
    financial_status: OrderFinancialStatus
    cancelled: ExactBool
    edited: ExactBool
    refunded_usd: Money
    # False when the order has more line items than one page holds: every line total is then zero.
    lines_complete: ExactBool
    item_value_usd: Money               # sum of quantity x original unit price
    line_discounts_usd: Money           # sum of Shopify's recorded line discount allocations
    kept_item_value_usd: Money          # sum of current quantity x original unit price
    units_ordered: ExactInt = Field(ge=0, le=MAX_UNITS)
    units_kept: ExactInt = Field(ge=0, le=MAX_UNITS)
    # False when the order has more shipping lines than one page holds: shipping_lines is then empty.
    shipping_complete: ExactBool
    shipping_lines: list[ShippingCharge] = Field(default_factory=list, max_length=MAX_SHIPPING_LINES)
    presentment_currency: str = Field(pattern=CURRENCY_PATTERN, max_length=3)
    total_shop_usd: Money
    total_presentment: str = Field(pattern=PRESENTMENT_AMOUNT_PATTERN, max_length=22)

    @model_validator(mode="after")
    def _consistent(self) -> "ShipFeeOrderRecord":
        if not self.lines_complete and (self.item_value_usd or self.line_discounts_usd or self.kept_item_value_usd
                                        or self.units_ordered or self.units_kept):
            raise ValueError("line totals must be zero when lines_complete is false")
        if not self.shipping_complete and self.shipping_lines:
            raise ValueError("shipping_lines must be empty when shipping_complete is false")
        if self.units_kept > self.units_ordered:
            raise ValueError("units_kept cannot exceed units_ordered")
        if self.kept_item_value_usd > self.item_value_usd or self.line_discounts_usd > self.item_value_usd:
            raise ValueError("kept value and line discounts cannot exceed the item value")
        if self.presentment_currency == "USD" and Decimal(self.total_presentment) != self.total_shop_usd:
            raise ValueError("a USD presentment total must equal the shop total")
        return self

    @property
    def presentment_amount(self) -> Decimal:
        """The order total in the presentment currency, exact."""
        return Decimal(self.total_presentment)


class RateFloor(_Frozen):
    """A paid shipping rate (by code) and the least the client wants it to charge."""

    code: str = Field(min_length=1, max_length=RATE_CODE_MAX_CHARS)
    floor_usd: PositiveMoney


class ReferenceRate(_Frozen):
    """USD per one unit of ``currency`` on ``date`` (UTC), from a source the client or Andre names."""

    currency: str = Field(pattern=CURRENCY_PATTERN, max_length=3)
    date: str = Field(pattern=DATE_PATTERN, max_length=10)
    usd_per_unit: str = Field(pattern=FX_RATE_PATTERN, max_length=17)

    @model_validator(mode="after")
    def _valid(self) -> "ReferenceRate":
        if self.currency == "USD":
            raise ValueError("a reference rate is for a currency other than USD")
        try:
            date.fromisoformat(self.date)
            positive = Decimal(self.usd_per_unit) > 0
        except (ValueError, InvalidOperation):
            raise ValueError("date must be a calendar date and usd_per_unit a decimal") from None
        if not positive:
            raise ValueError("usd_per_unit must be above zero")
        return self


class ShippingFeeRules(_Frozen):
    """The check's configuration. A rule with no configuration does not run (docs/rr/shipping-and-fee-leaks.md)."""

    # SF-1
    paid_rate_floors: list[RateFloor] = Field(default_factory=list, max_length=MAX_FLOORS)
    # SF-2
    free_shipping_threshold_usd: PositiveMoney | None = None
    threshold_band_usd: PositiveMoney = Decimal("10.00")
    threshold_min_orders: ExactInt = Field(default=3, ge=1, le=MAX_RULE_COUNT)
    standard_shipping_usd: PositiveMoney | None = None
    # SF-4
    fx_reference_rates: list[ReferenceRate] = Field(default_factory=list, max_length=MAX_REFERENCE_RATES)
    fx_min_loss_usd: PositiveMoney = Decimal("1.00")
    fx_min_loss_bps: ExactInt = Field(default=200, ge=1, le=10_000)

    @model_validator(mode="after")
    def _unique_keys(self) -> "ShippingFeeRules":
        codes = [f.code for f in self.paid_rate_floors]
        if len(set(codes)) != len(codes):
            raise ValueError("a rate code has two floors")
        keys = [(r.currency, r.date) for r in self.fx_reference_rates]
        if len(set(keys)) != len(keys):
            raise ValueError("a currency has two reference rates on one date")
        return self

    def configured(self) -> list[str]:
        """The rules that will run, by methodology id, in rule order."""
        out = []
        if self.free_shipping_threshold_usd is not None:
            out.append("free_ship_threshold")
        if self.paid_rate_floors:
            out.append("ship_below_floor")
        if self.fx_reference_rates:
            out.append("fx_below_reference")
        return out
