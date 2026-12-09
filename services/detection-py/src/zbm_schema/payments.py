"""Payment-state records of a store's orders, for the failed-payments check (docs/rr/failed-payments.md).

One ``OrderPaymentState`` per order the store connector read in a checked payment state (authorized, pending,
partially paid, expired, voided). Built by ``store_connector.payments`` from fields the connector already fetches;
nothing about a person is in it. Every field has a limit (request_limits sizes the route's body from them).
"""

from __future__ import annotations

from enum import Enum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from zbm_schema.limits import Id
from zbm_schema.money import PositiveMoney

MAX_RULE_DAYS = 90


class PaymentState(str, Enum):
    """The order's ``displayFinancialStatus`` for the states this check looks at, lower-cased."""

    AUTHORIZED = "authorized"
    PENDING = "pending"
    PARTIALLY_PAID = "partially_paid"
    EXPIRED = "expired"
    VOIDED = "voided"


class AmountBasis(str, Enum):
    """Whether the merchandise amount is exact, or the first reason it is not (docs/rr/failed-payments.md)."""

    EXACT = "exact"
    LINES_OVER_CAP = "lines_over_cap"
    EDITED = "edited"
    LINES_CHANGED = "lines_changed"
    REFUNDED = "refunded"
    MONEY_FORMAT = "money_format"
    NO_DISCOUNT_TOTAL = "no_discount_total"
    NOT_POSITIVE = "not_positive"
    # FP-T1 (tester, round 1): above zbm_schema.money.MAX_MONEY, which no money field can hold
    OUT_OF_RANGE = "out_of_range"


class OrderPaymentState(BaseModel):
    """One order in a checked payment state, as of the store read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: Id
    placed_at: AwareDatetime
    financial_status: PaymentState
    amount_basis: AmountBasis
    # Sum of line price x quantity minus the order's recorded discounts, USD; set exactly when amount_basis is exact.
    merchandise_net_usd: PositiveMoney | None = None
    # The earliest later order in the same read with the same items and a completed purchase, if any.
    same_items_paid_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "OrderPaymentState":
        if (self.merchandise_net_usd is not None) != (self.amount_basis == AmountBasis.EXACT):
            raise ValueError("merchandise_net_usd is set exactly when amount_basis is exact")
        if self.same_items_paid_at is not None and self.same_items_paid_at <= self.placed_at:
            raise ValueError("same_items_paid_at must be after placed_at")
        return self


class FailedPaymentRules(BaseModel):
    """The check's thresholds, in whole days (docs/rr/failed-payments.md "Rules")."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    authorized_min_age_days: int = Field(default=3, ge=1, le=MAX_RULE_DAYS)
    pending_min_age_days: int = Field(default=7, ge=1, le=MAX_RULE_DAYS)
    reorder_window_days: int = Field(default=7, ge=1, le=MAX_RULE_DAYS)

