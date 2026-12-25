"""Discount-code use records of a store's orders, for the coupon-leak check (docs/rr/coupon-leaks.md).

One ``CouponUse`` per (order, discount code) the store connector read on an order whose code was accepted at
checkout. Built by ``store_connector.coupons`` from fields the connector already fetches; nothing about a person is
in it. Every field has a limit (request_limits sizes the route's body from them).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from zbm_schema.limits import DISCOUNT_CODE_MAX_CHARS, Id
from zbm_schema.money import ExactInt, PositiveMoney

MAX_SURGE_WINDOW_DAYS = 30
MAX_BASELINE_DAYS = 365
MAX_RULE_USES = 1000
MAX_RATE_MULTIPLE = 100

CouponCode = Annotated[str, StringConstraints(min_length=1, max_length=DISCOUNT_CODE_MAX_CHARS)]


def _fold_char(c: str) -> str:
    """``c`` lower-cased only when ``c`` and its lower case are a simple one-to-one case pair (each maps back to
    the other). 'S'/'s', 'I'/'i', fullwidth 'Ｓ'/'ｓ', Cyrillic and Greek letters merge with their own case partner;
    KELVIN SIGN (U+212A, lower 'k' but upper of 'k' is 'K'), OHM SIGN, dotted capital I and 'ß' do not."""
    low = c.lower()
    if len(low) == 1 and low.upper() == c:
        return low
    return c


def code_key(code: str) -> str:
    """The grouping key of a discount code: outer whitespace stripped, then simple case variants merged, character
    by character (docs/rr/coupon-leaks.md section 2). No Unicode normalisation and no full case folding: casefold()
    merges 'ß' with 'ss' and NFC maps KELVIN SIGN to 'K', so a look-alike code would land on a real code's history.
    Two codes share a key only when every character is equal or is the other's simple case partner. Whether
    Shopify compares codes exactly this way is unverified (needs a docs check; Q-L3); splitting is the safe side."""
    return "".join(_fold_char(c) for c in code.strip())


class CouponUse(BaseModel):
    """One discount code applied to one order, as of the store read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: Id
    placed_at: AwareDatetime
    code: CouponCode
    # What Shopify recorded for this code on this order, USD, set only when the code is the order's ONLY discount
    # and the order's discounts are exactly attributable (the orders store_connector.translate analyses). At most what
    # the customer paid for the items, and None for an order whose payment did not fully arrive
    # (zbm_schema/money_moved.py). None otherwise: a stacked order's dollars belong to discount-misuse-v1's figure and
    # are never counted twice.
    sole_code_discount_usd: PositiveMoney | None = None


class CouponLeakRules(BaseModel):
    """The velocity-break thresholds (docs/rr/coupon-leaks.md section 2). Whole days and whole uses."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    surge_window_days: ExactInt = Field(default=7, ge=1, le=MAX_SURGE_WINDOW_DAYS)
    min_baseline_days: ExactInt = Field(default=21, ge=7, le=MAX_BASELINE_DAYS)
    min_baseline_uses: ExactInt = Field(default=5, ge=1, le=MAX_RULE_USES)
    min_surge_uses: ExactInt = Field(default=20, ge=2, le=MAX_RULE_USES)
    min_rate_multiple: ExactInt = Field(default=4, ge=2, le=MAX_RATE_MULTIPLE)
