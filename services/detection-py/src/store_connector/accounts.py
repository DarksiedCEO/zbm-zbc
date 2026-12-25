"""Opens the accounts of the first audit's three checks (docs/rr/contracts/check-account.md): what the read holds, and
what the reader itself had to leave out. The checks close them (zbm_schema.account)."""

from __future__ import annotations

from collections import Counter

from zbm_schema.account import OpenAccount, opened

from .order_view import CONFLICT_REASON, DUPLICATE_REASON, OrderView
from .payments import CHECKED_STATES

STACKED, UNPAID, FLOWS = "discount-misuse-v1", "failed-payments-v1", "broken-store-flows-v1"
AUDIT_CHECKS = (STACKED, UNPAID, FLOWS)         # what the client buys: rr_report.FIRST_REPORT_AGENTS (a test compares)

UNREADABLE = "record_unreadable"                 # an order that is not even in the order view (GRE-1)
# main's translate counts orders under its own reasons; each is one word of the list. A reason that is missing here
# fails the sync (KeyError): a new one must get its sentence first.
STACKED_WORDS = {
    CONFLICT_REASON: "copies_disagree", "test_order": "test_order", "cancelled": "cancelled",
    "partially_refunded": "refunded", "refund_recorded": "refunded", "financial_status_refunded": "refunded",
    "financial_status_authorized": "not_paid", "financial_status_pending": "not_paid",
    "financial_status_expired": "not_paid", "financial_status_voided": "not_paid",
    "financial_status_unknown": "record_unreadable", "money_format_or_currency": "money_unreadable",
    "line_items_over_cap": "too_long", "discount_applications_over_cap": "too_long",
    "order_edited": "changed_later", "line_items_refunded_or_removed": "changed_later",
    "non_code_discount_present": "other_discount", "shipping_discount_code_not_modelled": "shipping_code",
    "targeted_discount_code_not_modelled": "some_items_code", "per_item_fixed_discount_not_modelled": "some_items_code",
    "discount_code_format": "odd_code", "zero_value_code": "odd_code",
    "discount_allocation_unmatched": "sums_differ", "discount_total_mismatch": "sums_differ",
    "gift_card_line": "gift_card_line", "gift_card_flag_not_read": "record_unreadable",
    "recorded_discount_exceeds_subtotal": "sums_differ", "schema_refused": "record_unreadable",
    UNREADABLE: "record_unreadable",
}


def stacked(view: OrderView, excluded: dict, cut_by: str | None, refused: int = 0) -> list[OpenAccount]:
    """``refused``: orders whose record could not be read at all; they are in ``excluded`` and in no view."""
    left: Counter = Counter()
    for reason, n in excluded.items():
        if reason != DUPLICATE_REASON:              # an extra copy of an order that was judged is no order left out
            left[STACKED_WORDS[reason]] += n
    return [opened("stacked_codes", read=len(view.orders) + len(view.conflicted) + refused, left_out=left,
                   cut_by=cut_by)]


def unpaid(view: OrderView, records: list, cut_by: str | None, refused: int = 0) -> list[OpenAccount]:
    """Every order read is judged: a paid one is one whose payment came in. Left out here: what has no usable state."""
    kept = {r.order_id.removeprefix("shopify-order-") for r in records}
    left = Counter({"copies_disagree": len(view.conflicted), "record_unreadable": refused})
    for n in view.orders:
        state = n.displayFinancialStatus
        left["test_order"] += n.test
        left["cancelled"] += not n.test and n.cancelledAt is not None
        if n.test or n.cancelledAt is not None:
            continue
        if state is None:
            left["record_unreadable"] += 1
        elif state in CHECKED_STATES and n.legacyResourceId not in kept:
            left["money_unreadable" if n.currencyCode != "USD" else "record_unreadable"] += 1
    return [opened("unpaid_orders", read=len(view.orders) + len(view.conflicted) + refused, left_out=left,
                   cut_by=cut_by)]


def flows(counts: dict) -> list[OpenAccount]:
    bad = counts["menu_items_bad_id"]
    links = {"read": counts["menu_items_read"] + bad, "left_out": {"link_unreadable": bad},
             "cut_by": counts["menus_truncated_by"] or ("max_items" if counts["menu_items_capped"] else None)}
    unread = counts["products_unreadable"]
    goods = {"read": counts["products_read"] + unread, "left_out": {"product_unreadable": unread},
             "cut_by": counts["products_truncated_by"]}
    return [opened("dead_links", **links), opened("empty_collections", **links),
            opened("unbuyable_products", **goods), opened("free_items", **goods)]
