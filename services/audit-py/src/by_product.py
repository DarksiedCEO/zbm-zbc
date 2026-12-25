"""The words that differ between the two audits: a client who ordered an audit of his site never reads of a store."""

from __future__ import annotations

from typing import NamedTuple


class Words(NamedTuple):
    cannot: str  # Andre: found before the invoice that it cannot be audited, and the order was closed
    refused: str  # Andre: found at the payment button
    not_checked: str  # Andre: at the button nobody answered
    not_told: str  # Andre: the mail with the no did not go out
    cannot_mail: str
    access_mail: str  # his part is missing before the invoice
    says: dict[str, str]  # what the portal is told at the button


STORE = Words(
    "STORE_CANNOT_BE_READ",
    "STORE_REFUSED_AT_PAYMENT",
    "STORE_NOT_CHECKED_AT_PAYMENT",
    "REFUSAL_NOT_SENT",
    "store_cannot_be_audited",
    "reminder_access",
    {},
)
SITE = Words(
    "SITE_CANNOT_BE_READ",
    "SITE_REFUSED_AT_PAYMENT",
    "SITE_NOT_CHECKED_AT_PAYMENT",
    "SITE_REFUSAL_NOT_SENT",
    "site_cannot_be_audited",
    "site_does_not_let_us_in",
    {"store_no": "site_no", "store_right": "site_right"},
)
OF = {"store_audit": STORE, "site_audit": SITE}
