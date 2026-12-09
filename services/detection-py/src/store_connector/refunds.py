"""Shopify orders -> refund records for the refund-anomaly check (docs/rr/refund-anomalies.md).

No new scope, no new query field (ADR 0020): every input is already in ``ORDERS_QUERY`` — ``totalRefundedSet``,
``cancelledAt``, ``edited``, ``test``, ``displayFinancialStatus``, the line items' ``sku``, ``quantity``,
``currentQuantity``, ``originalUnitPriceSet`` and ``discountAllocations`` (the line's recorded discounts, so the net
paid price is known), and the discount applications' ``code``. Nothing about a person is
read or kept (the connector never asks for a customer, ADR 0020 S11).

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
COVERAGE_WHY = ("every order read, with its refunded total, its line items' ordered and current quantities and its "
                "discount codes; no customer is read, so repeat refunders cannot be checked")
TOO_LARGE_WHY = ("the refund records of this read would not fit the snapshot size limit, so they were left out; "
                 "the other checks have their data")


class _LeftOut(Exception):
    """An order this translation cannot represent exactly; the reason is counted."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _text_ok(text: str | None, limit: int) -> bool:
    return bool(text) and len(text) <= limit and text.isprintable()


def _lines(n: m.OrderNode) -> tuple[bool, list[RefundLine]]:
    if n.lineItems.pageInfo.hasNextPage:
        return False, []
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
        out.append(RefundLine(sku=sku, quantity=li.quantity, current_quantity=li.currentQuantity,
                              unit_price_usd=price, line_discount_usd=discount))
    return True, out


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
        lines_complete, lines = _lines(n)
    except (ValidationError, ValueError):
        raise _LeftOut("schema_refused") from None
    codes_complete, codes = _codes(n)
    status = FinancialStatus((n.displayFinancialStatus or "unknown").lower())
    try:
        return OrderRefundRecord(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt,
                                 financial_status=status, cancelled=n.cancelledAt is not None, edited=n.edited,
                                 refunded_usd=refunded, lines_complete=lines_complete, lines=lines,
                                 codes_complete=codes_complete, codes=codes)
    except (ValidationError, ValueError):
        raise _LeftOut("schema_refused") from None


def translate_refunds(nodes: list[m.OrderNode]) -> tuple[list[OrderRefundRecord], dict]:
    """(one record per order read, aggregate counts). The first copy of an order read twice decides."""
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
        "left_out": dict(sorted(left_out.items())),
    }
    return records, counts
