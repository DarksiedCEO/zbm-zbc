"""Dispute (chargeback / inquiry) records for the chargeback-leaks check (Lane O, docs/rr/chargeback-leaks.md).

One ``DisputeRecord`` per dispute the store connector could read in full, built from an order the store read and
the dispute's own details (PROPOSED ADR 0020 amendment, docs/adr/0020-amendment-draft-dispute-reads.md). Nothing
about a person is in it: no customer, no address, no card, no tracking number (only whether one exists), no
evidence text. Money is ``Decimal`` in USD cents; a dispute whose amount is not readable USD has no amount.
"""

from __future__ import annotations

from datetime import date, timedelta
from enum import Enum
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Strict, model_validator

from zbm_schema.limits import Id
from zbm_schema.money import Money, PositiveMoney

# A calendar date as "YYYY-MM-DD" only (strict: no epoch numbers), so the route's worst-case body size holds.
StrictDate = Annotated[date, Strict()]


class DisputeKind(str, Enum):
    """Shopify ``DisputeType`` (unverified: needs a docs check): a chargeback withdraws the money; an inquiry asks
    the merchant for information first."""
    CHARGEBACK = "chargeback"
    INQUIRY = "inquiry"


class DisputeStatus(str, Enum):
    """Shopify ``DisputeStatus`` values as the connector maps them (unverified: needs a docs check)."""
    NEEDS_RESPONSE = "needs_response"
    UNDER_REVIEW = "under_review"
    CHARGE_REFUNDED = "charge_refunded"
    ACCEPTED = "accepted"
    WON = "won"
    LOST = "lost"


class DisputeReason(str, Enum):
    """``ShopifyPaymentsDisputeReason`` values (unverified: needs a docs check). A value the connector does not know
    is ``other``: only ``product_not_received`` changes what the check says."""
    BANK_CANNOT_PROCESS = "bank_cannot_process"
    CREDIT_NOT_PROCESSED = "credit_not_processed"
    CUSTOMER_INITIATED = "customer_initiated"
    DEBIT_NOT_AUTHORIZED = "debit_not_authorized"
    DUPLICATE = "duplicate"
    FRAUDULENT = "fraudulent"
    GENERAL = "general"
    INCORRECT_ACCOUNT_DETAILS = "incorrect_account_details"
    INSUFFICIENT_FUNDS = "insufficient_funds"
    PRODUCT_NOT_RECEIVED = "product_not_received"
    PRODUCT_UNACCEPTABLE = "product_unacceptable"
    SUBSCRIPTION_CANCELLED = "subscription_cancelled"
    UNRECOGNIZED = "unrecognized"
    OTHER = "other"


class Fulfilment(str, Enum):
    """What the order's fulfilments say about tracking. ``unknown``: the read holds the cap of fulfilments and none
    of them has a tracking number, so a later one might."""
    TRACKED = "tracked"
    UNTRACKED = "untracked"
    UNFULFILLED = "unfulfilled"
    UNKNOWN = "unknown"


class DisputeRecord(BaseModel):
    """One dispute on one order, as read. ``order_refunded_usd`` is the order's recorded refund total (None when it
    is not readable USD); it is the cap on the refunded-and-lost figure."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    order_id: Id
    dispute_id: Id
    kind: DisputeKind
    status: DisputeStatus
    reason: DisputeReason
    amount_usd: PositiveMoney | None = None
    initiated_at: AwareDatetime
    evidence_due_by: StrictDate | None = None
    evidence_sent_on: StrictDate | None = None
    finalized_on: StrictDate | None = None
    order_refunded_usd: Money | None = None
    fulfilment: Fulfilment

    @model_validator(mode="after")
    def _dates_in_order(self) -> "DisputeRecord":
        # A date has no zone (unverified: needs a docs check); one day of slack keeps a zone difference legal.
        start = self.initiated_at.date()
        for name in ("evidence_sent_on", "finalized_on"):
            value = getattr(self, name)
            if value is not None and value < start - timedelta(days=1):
                raise ValueError(f"{name} is before the dispute was initiated")
        return self

