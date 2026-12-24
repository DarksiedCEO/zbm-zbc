"""Payment-state records of a store's orders, for the failed-payments check (docs/rr/failed-payments.md).

One ``OrderPaymentState`` per order the store connector read in a checked payment state (authorized, pending,
partially paid, expired, voided). Built by ``store_connector.payments`` from fields the connector already fetches;
nothing about a person is in it. Every field has a limit (request_limits sizes the route's body from them).
"""

from __future__ import annotations

import hashlib
from enum import Enum
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_serializer, model_validator

from zbm_schema.limits import MAX_LINE_ITEMS_PER_ORDER, SLUG_PATTERN, Id
from zbm_schema.money import ExactBool, ExactInt, PositiveMoney

MAX_RULE_DAYS = 90
MAX_OBSERVED_AUTH_AGE_DAYS = 30
# A purchase intent's grouping window is max(this, authorized_observed_max_age_days) (AEGIS r2 review item 5).
MIN_INTENT_WINDOW_DAYS = 7
# The widest grouping window any allowed rule gives. The store read matches paid orders within it; the check then
# counts a match only inside the request's own grouping window (AEGIS r3 F3: one window for grouping and paid matches).
MAX_INTENT_WINDOW_DAYS = max(MIN_INTENT_WINDOW_DAYS, MAX_OBSERVED_AUTH_AGE_DAYS)
ITEM_KEY_CHARS = 24


def item_key(domain: str, text: str) -> str:
    """An opaque, fixed-length key for ``text`` (lower-case hex): equal inputs give equal keys; no item text kept."""
    return hashlib.sha256(f"{domain}\x00{text}".encode()).hexdigest()[:ITEM_KEY_CHARS]


# The sku key of a line WITHOUT a sku (AEGIS r3 F1). Such an item cannot be compared with anything, so this key is a
# wildcard: a purchase holding it may share an item with every other purchase (docs/rr/failed-payments.md).
UNKNOWN_ITEM_KEY = item_key("fp-sku-v1", "")
# An opaque key (lower-case hex of a hash): the same items, or the same sku, give the same key. No item text.
ItemKey = Annotated[str, StringConstraints(min_length=ITEM_KEY_CHARS, max_length=ITEM_KEY_CHARS,
                                           pattern=SLUG_PATTERN)]


def may_share_an_item(a: "list[str] | set[str] | frozenset[str]", b: "list[str] | set[str] | frozenset[str]") -> bool:
    """Two purchases may hold the same item: they share a sku key, or either holds an item without a sku."""
    a, b = set(a), set(b)
    return bool(a & b) or (UNKNOWN_ITEM_KEY in a and bool(b)) or (UNKNOWN_ITEM_KEY in b and bool(a))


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


class IntentRole(str, Enum):
    """Whether the store read matched a paid order of the same items to this attempt (docs/rr/failed-payments.md
    "Purchase intents").

    Set at the read, independent of the request's rules: a match is made within MAX_INTENT_WINDOW_DAYS. The check
    counts the attempt as completed only when that paid order is inside the request's grouping window (AEGIS r3 F3).
    Which attempt of an intent is reported, and with what figure, is decided by the check at ``as_of``.
    """

    OPEN = "open"                              # no paid order was matched to this attempt
    COMPLETED_BY_PAID = "completed_by_paid"    # a paid order created after it, same items, was matched to it


class OrderPaymentState(BaseModel):
    """One order in a checked payment state, as of the store read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: Id
    placed_at: AwareDatetime
    financial_status: PaymentState
    amount_basis: AmountBasis
    # Sum of line price x quantity minus the order's recorded discounts, USD; set exactly when amount_basis is exact.
    merchandise_net_usd: PositiveMoney | None = None
    # The paid order (PAID or PARTIALLY_REFUNDED, same normalized items, created after this order) matched to THIS
    # attempt, one paid order to one attempt; otherwise None. A hand-built record may carry it with the default role:
    # the check then suppresses it within the request's grouping window, like a matched one (AEGIS r3 F3).
    same_items_paid_at: AwareDatetime | None = None
    # completed_by_paid exactly when the store connector matched a paid order to this attempt.
    intent_role: IntentRole = IntentRole.OPEN
    # The same items (normalized signature) give the same key; None: no signature (the order is grouped with nothing).
    items_key: ItemKey | None = None
    # One key per distinct sku on the order, sorted: two purchases that share a sku may be one cart. Lines without a
    # sku give UNKNOWN_ITEM_KEY (AEGIS r3 F1: such items cannot be compared, so they may match anything).
    sku_keys: list[ItemKey] = Field(default_factory=list, max_length=MAX_LINE_ITEMS_PER_ORDER)
    # AEGIS r3 F2 (Andre's ruling, Dec 9 2026): the created time of the order nearest in time to this one, before or
    # after, in which money moved (PAID, PARTIALLY_REFUNDED, PARTIALLY_PAID) and that may share an item with it
    # (may_share_an_item; a paid order whose items could not be read may share any). None: there is none. Inside the
    # grouping window the check lowers this attempt's figure to ESTIMATED "maybe paid"; it never completes it.
    shared_item_paid_at: AwareDatetime | None = None
    # Lane I customer matching (Q-I8b): True when the store read compared customers to match paid orders to attempts
    # (the switch on and the customer field given on every page); the check's wording then says so. Only True or
    # absent: it is never serialized unset, so a record built with the switch off is byte-identical to before.
    customer_compared: ExactBool | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_customer_flag(self, handler):
        out = handler(self)
        if isinstance(out, dict) and out.get("customer_compared") is None:
            out.pop("customer_compared", None)
        return out

    @model_validator(mode="after")
    def _consistent(self) -> "OrderPaymentState":
        if (self.merchandise_net_usd is not None) != (self.amount_basis == AmountBasis.EXACT):
            raise ValueError("merchandise_net_usd is set exactly when amount_basis is exact")
        if self.same_items_paid_at is not None and self.same_items_paid_at <= self.placed_at:
            raise ValueError("same_items_paid_at must be after placed_at")
        if self.intent_role == IntentRole.COMPLETED_BY_PAID and self.same_items_paid_at is None:
            raise ValueError("completed_by_paid needs same_items_paid_at")
        if self.sku_keys != sorted(set(self.sku_keys)):
            raise ValueError("sku_keys must be sorted and distinct")
        if self.customer_compared is False:
            raise ValueError("customer_compared is true or absent")
        return self


class FailedPaymentRules(BaseModel):
    """The check's thresholds, in whole days (docs/rr/failed-payments.md "Rules")."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    authorized_min_age_days: ExactInt = Field(default=3, ge=1, le=MAX_RULE_DAYS)
    pending_min_age_days: ExactInt = Field(default=7, ge=1, le=MAX_RULE_DAYS)
    # When an EXPIRED / VOIDED order is due (the customer had this long to re-order). Completion by a paid order
    # follows the grouping window instead (AEGIS r3 F3).
    reorder_window_days: ExactInt = Field(default=7, ge=1, le=MAX_RULE_DAYS)
    # FP-1 is OBSERVED only while the authorization is at most this old; past it the figure is dropped (UNKNOWN):
    # card authorizations commonly last about 7 days (provider-set; unverified tonight, needs a docs check).
    authorized_observed_max_age_days: ExactInt = Field(default=7, ge=1, le=MAX_OBSERVED_AUTH_AGE_DAYS)

