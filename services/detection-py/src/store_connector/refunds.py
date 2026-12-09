"""Shopify orders -> refund records for the refund-anomaly check (docs/rr/refund-anomalies.md).

No new scope (ADR 0020). Inputs from ``ORDERS_QUERY``: ``totalRefundedSet``, ``cancelledAt``, ``edited``, ``test``,
``displayFinancialStatus``, the line items' ``sku``, ``quantity``, ``currentQuantity``, ``originalUnitPriceSet`` and
``discountAllocations`` (the line's recorded discounts, so the net paid price is known), and the discount
applications' ``code``. With the refund switch on, the orders are read with ``ORDERS_QUERY_REFUNDS`` (ADR 0020
amendment of Dec 9 2026, APPROVED BY ANDRE, read-only): also the order's ``totalPriceSet`` and, per refund line, its
line item's ``id`` and its ``subtotalSet``, matched to the order's line items by id. Nothing about a person is read
or kept (the connector never asks for a customer, ADR 0020 S11; Q-J2 stays open).

Refund lines are used for an order only when all of them were read (fewer refunds than the per-order page, no refund
line page cut), each in USD, each naming one of the order's lines, and the order's line list is complete; otherwise
the record says ``refund_lines_read`` false and R1 gives that order no money (disclosed). An order total that is not
USD or not readable leaves ``order_total_usd`` empty (R2 then uses its allowance rule).

Unlike ``translate.translate`` (the order agents' view, which leaves out every refunded order), every order read is
kept here, refunded or not, because the refund rates need every order as a denominator. Left out, and counted:
test orders, a second copy of an order already read, orders in a currency other than USD or with money the
connector cannot read exactly, and records the schema refuses. An order with more line items or discount
applications than one page holds is kept with that list marked incomplete (and empty), never cut.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal

from pydantic import ValidationError

from zbm_schema.limits import DISCOUNT_CODE_MAX_CHARS, SKU_MAX_CHARS
from zbm_schema.refunds import FinancialStatus, OrderRefundRecord, RefundLine

from . import shopify_models as m
from .translate import _usd

AGENT_ID = "refund-anomalies-v1"
COVERAGE_WHY = ("every order read, with its refunded total, its order total, its line items' ordered and current "
                "quantities, the money refunded on each line (refund lines) and its discount codes; no customer is "
                "read, so repeat refunders cannot be checked")
FIELDS_REFUSED_WHY = ("Shopify refused the refund fields of the orders read (order total and refund lines; their "
                      "names are pending a documentation check), so the orders were read without them and no refund "
                      "record was kept; the other checks have their data")
TOO_LARGE_WHY = ("the refund records of this read would not fit the snapshot size limit, so they were left out; "
                 "the other checks have their data")


class _LeftOut(Exception):
    """An order this translation cannot represent exactly; the reason is counted."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _text_ok(text: str | None, limit: int) -> bool:
    return bool(text) and len(text) <= limit and text.isprintable()


def _refunded_by_line(n: m.OrderNode) -> dict[str, Decimal] | None:
    """{line item id: money refunded on it} from the order's refund lines, or None when they cannot all be used
    (not read with the refund form, a page cut, money not in USD, a line item the order does not list, or two of
    the order's lines sharing an id)."""
    if not isinstance(n, m.OrderNodeRefunds) or n.lineItems.pageInfo.hasNextPage:
        return None
    if len(n.refunds) >= m.REFUNDS_PER_ORDER:
        return None                     # the list may have been cut at the page size: never a partial sum
    ids = [li.id for li in n.lineItems.nodes]
    if len(set(ids)) != len(ids):
        return None
    out = {i: Decimal("0.00") for i in ids}
    for refund in n.refunds:
        if refund.refundLineItems.pageInfo.hasNextPage:
            return None
        for rl in refund.refundLineItems.nodes:
            amount = _usd(rl.subtotalSet.shopMoney)
            if amount is None or rl.lineItem.id not in out:
                return None
            out[rl.lineItem.id] += amount
    return out


def _lines(n: m.OrderNode) -> tuple[bool, list[RefundLine], bool]:
    """(lines complete, lines, refund lines read)."""
    if n.lineItems.pageInfo.hasNextPage:
        return False, [], False
    refunded = _refunded_by_line(n)
    out: list[RefundLine] = []
    for li in n.lineItems.nodes:
        price = _usd(li.originalUnitPriceSet.shopMoney)
        if price is None:
            raise _LeftOut("money_format_or_currency")
        discount = Decimal("0.00")
        for al in li.discountAllocations:
            amount = _usd(al.allocatedAmountSet.shopMoney)
            if amount is None:
                raise _LeftOut("money_format_or_currency")
            discount += amount
        sku = li.sku if _text_ok(li.sku, SKU_MAX_CHARS) else ""
        # A recorded discount above the line's value cannot be represented: RefundLine refuses it, and _record
        # counts the order as schema_refused (never a line priced below zero).
        extra = {"refunded_subtotal_usd": refunded[li.id]} if refunded is not None else {}
        out.append(RefundLine(sku=sku, quantity=li.quantity, current_quantity=li.currentQuantity,
                              unit_price_usd=price, line_discount_usd=discount, **extra))
    return True, out, refunded is not None


def _codes(n: m.OrderNode) -> tuple[bool, list[str]]:
    if n.discountApplications.pageInfo.hasNextPage:
        return False, []
    codes: list[str] = []
    seen: set[str] = set()
    for app in n.discountApplications.nodes:
        if app.typename != "DiscountCodeApplication":
            continue
        if not _text_ok(app.code, DISCOUNT_CODE_MAX_CHARS):
            return False, []
        key = app.code.casefold()
        if key not in seen:
            seen.add(key)
            codes.append(app.code)
    return True, codes


def _record(n: m.OrderNode) -> OrderRefundRecord:
    if n.currencyCode != "USD":
        raise _LeftOut("money_format_or_currency")
    refunded = _usd(n.totalRefundedSet.shopMoney)
    if refunded is None:
        raise _LeftOut("money_format_or_currency")
    try:
        lines_complete, lines, refund_lines_read = _lines(n)
    except (ValidationError, ValueError):
        raise _LeftOut("schema_refused") from None
    codes_complete, codes = _codes(n)
    status = FinancialStatus((n.displayFinancialStatus or "unknown").lower())
    extra = {}
    if isinstance(n, m.OrderNodeRefunds):
        extra = {"refund_lines_read": refund_lines_read, "order_total_usd": _usd(n.totalPriceSet.shopMoney)}
    try:
        return OrderRefundRecord(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt,
                                 financial_status=status, cancelled=n.cancelledAt is not None, edited=n.edited,
                                 refunded_usd=refunded, lines_complete=lines_complete, lines=lines,
                                 codes_complete=codes_complete, codes=codes, **extra)
    except (ValidationError, ValueError):
        raise _LeftOut("schema_refused") from None


def translate_refunds(nodes: list[m.OrderNode], *,
                      refused: str | None = None) -> tuple[list[OrderRefundRecord], dict]:
    """(one record per order read, aggregate counts). The first copy of an order read twice decides.

    ``refused``: the read gave up the refund form of the query (shopify_client); then no record is kept and the
    counts say why (``records_dropped``), so the check is listed NOT COVERED, never run on part of the fields."""
    if refused is not None:
        return [], {"orders_checked": 0, "records_dropped": refused}
    records: list[OrderRefundRecord] = []
    left_out: Counter = Counter()
    seen: set[str] = set()
    for n in nodes:
        if n.legacyResourceId in seen:
            left_out["duplicate_in_read"] += 1
            continue
        seen.add(n.legacyResourceId)
        if n.test:
            left_out["test_order"] += 1
            continue
        try:
            records.append(_record(n))
        except _LeftOut as e:
            left_out[e.reason] += 1
    counts = {
        "orders_checked": len(records),
        "orders_refunded": sum(1 for r in records if r.refunded_usd > 0),
        "orders_cancelled": sum(1 for r in records if r.cancelled),
        "orders_edited": sum(1 for r in records if r.edited),
        "orders_lines_incomplete": sum(1 for r in records if not r.lines_complete),
        "orders_codes_incomplete": sum(1 for r in records if not r.codes_complete),
        "orders_refunded_lines_not_read": sum(1 for r in records if r.refunded_usd > 0 and not r.refund_lines_read),
        "orders_total_not_read": sum(1 for r in records if r.order_total_usd is None),
        "left_out": dict(sorted(left_out.items())),
    }
    return records, counts
