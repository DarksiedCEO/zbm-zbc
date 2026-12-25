"""The one owner of Andre's standing rule: a dollar figure never exceeds money that moved.

Every check that prices an order asks here; none keeps a list of its own (tests/test_money_moved.py drives all of them
with every payment state). Three parts:

- ``no_figure_reason``: which payment states may carry a figure. They are named; every other word, known or not, gets
  none, with a reason. A state may carry one only where the money moved and the check knows how much of it stayed.
- ``capped``: for an order that was paid, a figure is at most what its customer paid for it.
- ``orders_without_figure``: how many orders of one read the first rule touches, per state. The coverage note carries
  it and every report says it, so a missing figure is never silent.

A refund figure is money that went back, so it is bounded by the refunded total (agents/refund_anomalies.py); a
shipping figure is capped at the money the order kept (agents/shipping_fee_leaks.py ``money_kept``).
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from typing import Iterable

# The money moved in full and none went back. "completed" is the word of sources that are not Shopify for a finished
# order (zbm_schema.Order.status); Shopify never sends it.
PAID_IN_FULL = frozenset({"paid", "completed"})
# The money moved and some or all of it went back: only for a check that holds its figure to the refunded total, or to
# what was kept after it (``refund_bounded``).
REFUNDED_STATES = frozenset({"partially_refunded", "refunded"})

# Why the states we know get none. A word that is in no list here gets UNKNOWN_STATE: it is never taken for paid.
NO_FIGURE: dict[str, str] = {
    "partially_paid": "only partly paid, and the store read does not say how much has been paid so far",
    "authorized": "the payment was approved and never captured, so no money has moved",
    "pending": "the payment has not arrived, so no money has moved",
    "expired": "the payment approval ran out before it was captured, so no money has moved",
    "voided": "the payment approval was cancelled, so no money has moved",
    "unknown": "the store gives no payment state, so it is not known that money moved",
}
# A paid order with a gift card or store credit among its payments (L19). The word is the reader's
# (store_connector/translate.py); a test holds the two readings of an order together.
PAID_WITH_STORED_VALUE = "paid_with_stored_value"
STORED_VALUE_GATEWAYS = frozenset({"gift_card", "shopify_store_credit", "store_credit"})
NO_FIGURE[PAID_WITH_STORED_VALUE] = ("paid, in part at least, with a gift card or store credit, and we cannot tell how "
                                     "much of it was money")
REFUND_NOT_BOUNDED = "money went back on this order, and this check does not see how much the customer paid in the end"
UNKNOWN_STATE = "a payment state we do not know, so it is not known that money moved"
_WORD = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}", re.ASCII)


def state_word(status: object) -> str:
    """The payment state as one safe lower-case word; ``unknown`` when there is none or it is not a plain word (it is
    written into the coverage note and the client's report)."""
    word = status.strip().lower() if isinstance(status, str) else ""
    return word if _WORD.fullmatch(word) else "unknown"


def no_figure_reason(status: object, *, refund_bounded: bool = False) -> str | None:
    """Why an order in this payment state gets no dollar figure, or None when it may have one. ``status`` in any case,
    as Shopify or the records write it. ``refund_bounded``: the caller holds its figure to the refund (above)."""
    word = state_word(status)
    if word in PAID_IN_FULL:
        return None
    if word in REFUNDED_STATES:
        return None if refund_bounded else REFUND_NOT_BOUNDED
    return NO_FIGURE.get(word, UNKNOWN_STATE)


def capped(figure: Decimal, paid: Decimal) -> Decimal:
    """``figure``, at most what the customer paid (both exact cents), and never below zero."""
    return max(Decimal("0.00"), min(figure, paid))


def order_state(node: object) -> str:
    """The payment state of one order as it was read: Shopify's own, but a paid order whose payments name a gift card or
    store credit is ``paid_with_stored_value``."""
    word = state_word(node.displayFinancialStatus)
    names = {"_".join(re.split(r"[\s_-]+", g.casefold().strip(" _-")))
             for g in getattr(node, "paymentGatewayNames", None) or ()}
    return PAID_WITH_STORED_VALUE if word == "paid" and names & STORED_VALUE_GATEWAYS else word


def orders_without_figure(nodes: Iterable) -> dict[str, int]:
    """{payment state: orders} over one read's order nodes, for the states without a figure in any check (a refunded
    order can have one in the checks that see the refund). Test and cancelled orders
    are in no check, so they are not counted; an order read twice counts once, by its first copy."""
    seen: set[str] = set()
    states: Counter = Counter()
    for n in nodes:
        if n.legacyResourceId in seen:
            continue
        seen.add(n.legacyResourceId)
        word = order_state(n)
        if not n.test and n.cancelledAt is None and no_figure_reason(word, refund_bounded=True) is not None:
            states[word] += 1
    return dict(sorted(states.items()))
