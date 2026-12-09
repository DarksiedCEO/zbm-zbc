"""Per-order revenue records of a store read, for the revenue-anomaly check (docs/rr/revenue-anomalies.md).

One ``RevenueOrder`` per non-test order the store connector read (first copy of each order id). Built by
``store_connector.revenue`` from fields the connector already fetches; nothing about a person is in it: the order's
Shopify id, when it was placed, whether it counts toward the store's order-time sales, and, when exact, its gross
merchandise amount and the discounts Shopify recorded on it. Every field has a limit (request_limits sizes the
route's body from them).
"""

from __future__ import annotations

import re
from datetime import timezone, tzinfo
from enum import Enum
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from zbm_schema.limits import Id
from zbm_schema.money import Money

# An IANA time zone name ("America/Los_Angeles", "UTC", "Etc/GMT+5"): letters first, then at most two more path
# parts. No ".", so no relative path can reach the tz database loader.
TIMEZONE_PATTERN = r"^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}$"
TIMEZONE_MAX_CHARS = 64
_TIMEZONE_RE = re.compile(TIMEZONE_PATTERN)
DEFAULT_TIMEZONE = "UTC"
# Gremlin cfg_tz_probe: what a connection registration holds in place of a store_timezone that is not a well-formed
# name (any type, any text). It is not well-formed itself, so it never resolves: only that client's revenue check is
# off, with the reason; the name as written is never kept or echoed.
MALFORMED_TIMEZONE = "(malformed)"


def timezone_well_formed(name: object) -> bool:
    """Whether ``name`` has the form of an IANA time zone name (TIMEZONE_PATTERN, at most TIMEZONE_MAX_CHARS)."""
    return isinstance(name, str) and len(name) <= TIMEZONE_MAX_CHARS and _TIMEZONE_RE.fullmatch(name) is not None


@lru_cache(maxsize=256)
def resolve_timezone(name: str) -> tzinfo | None:
    """The tzinfo for an IANA name, or None when the name is malformed or not in the tz database (callers refuse
    it). "UTC" never needs the tz database. Bounded cache: zoneinfo keeps only a few zones strongly cached."""
    if not timezone_well_formed(name):
        return None
    if name == DEFAULT_TIMEZONE:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


class RevenueStatus(str, Enum):
    """Whether the order counts toward order-time sales, or why not (docs/rr/revenue-anomalies.md "Inputs")."""

    COUNTED = "counted"
    CANCELLED = "cancelled"
    PAYMENT_NOT_COMPLETED = "not_paid"      # EXPIRED or VOIDED: the authorization lapsed or was voided
    NOT_USD = "not_usd"
    STATUS_UNKNOWN = "no_status"            # displayFinancialStatus absent


class RevenueOrder(BaseModel):
    """One order of a store read, as of the read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: Id
    placed_at: AwareDatetime
    status: RevenueStatus
    # Sum of line original unit price x ordered quantity, USD; set only on a counted order whose amount is exact.
    merchandise_gross_usd: Money | None = None
    # Shopify's totalDiscountsSet for the order, USD; set exactly when merchandise_gross_usd is.
    discounts_usd: Money | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "RevenueOrder":
        if (self.merchandise_gross_usd is None) != (self.discounts_usd is None):
            raise ValueError("merchandise_gross_usd and discounts_usd are set together or not at all")
        if self.merchandise_gross_usd is not None:
            if self.status != RevenueStatus.COUNTED:
                raise ValueError("amounts are set only on a counted order")
            if self.discounts_usd > self.merchandise_gross_usd:
                raise ValueError("discounts_usd exceeds merchandise_gross_usd")
        return self


class RevenueAnomalyRules(BaseModel):
    """The check's thresholds (docs/rr/revenue-anomalies.md "Thresholds"). Integers only: percentages are whole
    percent, the robust z threshold is in tenths (35 = 3.5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # LM-5: at least 14, so every weekday appears twice (the same-weekday check needs two of them)
    baseline_days: int = Field(default=28, ge=14, le=90)
    min_baseline_days: int = Field(default=14, ge=14, le=90)
    z_threshold_tenths: int = Field(default=35, ge=20, le=100)
    drop_min_percent: int = Field(default=30, ge=5, le=95)
    min_baseline_median_orders: int = Field(default=5, ge=1, le=100_000)
    aov_min_change_percent: int = Field(default=25, ge=5, le=500)
    aov_min_orders: int = Field(default=10, ge=1, le=100_000)
    zero_min_baseline_median_orders: int = Field(default=8, ge=1, le=100_000)
    discount_share_min_increase_points: int = Field(default=10, ge=1, le=100)

    @model_validator(mode="after")
    def _history_fits_baseline(self) -> "RevenueAnomalyRules":
        if self.min_baseline_days > self.baseline_days:
            raise ValueError("min_baseline_days cannot exceed baseline_days")
        return self
