"""Discount-code use records of a store's orders, for the coupon-leak check (docs/rr/coupon-leaks.md).

One ``CouponUse`` per (order, discount code) the store connector read on an order whose code was accepted at
checkout. Built by ``store_connector.coupons`` from fields the connector already fetches; nothing about a person is
in it. Every field has a limit (request_limits sizes the route's body from them).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from zbm_schema.limits import DISCOUNT_CODE_MAX_CHARS, Id
from zbm_schema.money import PositiveMoney

MAX_SURGE_WINDOW_DAYS = 30
MAX_BASELINE_DAYS = 365
MAX_RULE_USES = 1000
MAX_RATE_MULTIPLE = 100

CouponCode = Annotated[str, StringConstraints(min_length=1, max_length=DISCOUNT_CODE_MAX_CHARS)]


def code_key(code: str) -> str:
    """Shopify discount codes are case-insensitive: one key per code however it was typed."""
    return code.strip().casefold()


class CouponUse(BaseModel):
    """One discount code applied to one order, as of the store read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: Id
    placed_at: AwareDatetime
    code: CouponCode
    # What Shopify recorded for this code on this order, USD, set only when the code is the order's ONLY discount
    # and the order's discounts are exactly attributable (the orders store_connector.translate analyses). None
    # otherwise: a stacked order's dollars belong to discount-misuse-v1's figure and are never counted twice.
    sole_code_discount_usd: PositiveMoney | None = None


class CouponLeakRules(BaseModel):
    """The velocity-break thresholds (docs/rr/coupon-leaks.md section 2). Whole days and whole uses."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    surge_window_days: int = Field(default=7, ge=1, le=MAX_SURGE_WINDOW_DAYS)
    min_baseline_days: int = Field(default=21, ge=7, le=MAX_BASELINE_DAYS)
    min_baseline_uses: int = Field(default=5, ge=1, le=MAX_RULE_USES)
    min_surge_uses: int = Field(default=20, ge=2, le=MAX_RULE_USES)
    min_rate_multiple: int = Field(default=4, ge=2, le=MAX_RATE_MULTIPLE)
