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

import hashlib
import hmac
from collections import Counter
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from zbm_schema.limits import DISCOUNT_CODE_MAX_CHARS, SKU_MAX_CHARS
from zbm_schema.money import MAX_MONEY, money_context
from zbm_schema.refunds import MAX_ADJUSTED_LINES, FinancialStatus, OrderRefundRecord, RefundLine, line_has_refund

from . import shopify_models as m
from .translate import _usd

AGENT_ID = "refund-anomalies-v1"
COVERAGE_WHY = ("every order read, with its refunded total, its order total, its line items' ordered and current "
                "quantities, the money refunded on each line (refund lines) and its discount codes; no customer is "
                "read, so repeat refunders cannot be checked")
# With the customer-matching switch on (and its keys kept). Off, COVERAGE_WHY above is used, unchanged.
COVERAGE_WHY_CUSTOMER = ("every order read, with its refunded total, its order total, its line items' ordered and "
                         "current quantities, the money refunded on each line (refund lines, less the refunds' order "
                         "adjustments) and its discount codes; the customer id is read only to match orders of the "
                         "same customer and is kept as a keyed hash, never the id")
CUSTOMER_DATA_NOTE = ("customer id only, for same-customer matching, kept as a keyed HMAC-SHA-256 (never the id); no "
                      "name, email, phone, address or IP was requested")
FIELDS_REFUSED_WHY = ("Shopify refused the refund fields of the orders read (order total and refund lines; their "
                      "names are pending a documentation check), so the orders were read without them and no refund "
                      "record was kept; the other checks have their data")
TOO_LARGE_WHY = ("the refund records of this read would not fit the snapshot size limit, so they were left out; "
                 "the other checks have their data")


# _refunded_by_line's answer when every refund line WAS read but a sum is beyond the money range: the record says
# refund_lines_read false like an unread order, and the sync's coverage counts it apart (AEGIS rt-counterfeit p66).
BEYOND_RANGE = "beyond_range"


class _LeftOut(Exception):
    """An order this translation cannot represent exactly; the reason is counted."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _text_ok(text: str | None, limit: int) -> bool:
    return bool(text) and len(text) <= limit and text.isprintable()


def _usd_abs(money: m.MoneyV2) -> Decimal | None:
    """An order adjustment's amount, absolute, in exact cents; None when not USD or not whole cents. Its sign is
    UNVERIFIED (docs check D9), and the absolute value is only ever taken OFF a credit, so either sign is safe."""
    if money.currencyCode != "USD":
        return None
    try:
        d = abs(Decimal(money.amount))
    except InvalidOperation:
        return None
    if d.as_tuple().exponent < -2:
        return None
    return d.quantize(Decimal("0.01"))


def _refunded_by_line(n: m.OrderNode) -> tuple[dict[str, Decimal], Decimal, dict[str, Decimal]] | str | None:
    """({line item id: money refunded on it}, adjustments taken off, {line item id: money adjustments took off it})
    from the order's refund lines, or None when they cannot all be used (not read with the refund form, a page cut,
    money not in USD (an order adjustment included: never subtracted as if USD), a line item the order does not list,
    or two of the order's lines sharing an id), or BEYOND_RANGE when all were read but a sum is beyond the money
    range (AEGIS rt-gremlin p20: the order's lines are then unusable and disclosed, never the whole order refused).

    RQ-4: each refund's order adjustments (a restocking fee or refund discrepancy kept, or another adjustment; their
    absolute amounts) are taken off EVERY refund line of that refund, each line floored at $0.00. Which line a fee
    belongs to is not in the answer, so every line of the refund bears all of it: a line's money can only come out
    lower than what was given back for it, never higher. A refund with no refund lines credits no SKU, so its
    adjustments are not counted."""
    if not isinstance(n, m.OrderNodeRefunds) or n.lineItems.pageInfo.hasNextPage:
        return None
    if len(n.refunds) >= m.REFUNDS_PER_ORDER:
        return None                     # the list may have been cut at the page size: never a partial sum
    ids = [li.id for li in n.lineItems.nodes]
    if len(set(ids)) != len(ids):
        return None
    out = {i: Decimal("0.00") for i in ids}
    off = {i: Decimal("0.00") for i in ids}
    taken_off = Decimal("0.00")
    for refund in n.refunds:
        if refund.refundLineItems.pageInfo.hasNextPage or refund.orderAdjustments.pageInfo.hasNextPage:
            return None
        adjust = Decimal("0.00")
        for adj in refund.orderAdjustments.nodes:
            amount = _usd_abs(adj.amountSet.shopMoney)
            if amount is None:
                return None
            adjust += amount
        if refund.refundLineItems.nodes:
            taken_off += adjust
        for rl in refund.refundLineItems.nodes:
            amount = _usd(rl.subtotalSet.shopMoney)
            if amount is None or rl.lineItem.id not in out:
                return None
            out[rl.lineItem.id] += max(amount - adjust, Decimal("0.00"))
            off[rl.lineItem.id] += min(amount, adjust)          # what the floor at $0.00 let it take off this line
    if taken_off > MAX_MONEY or any(v > MAX_MONEY for v in (*out.values(), *off.values())):
        return BEYOND_RANGE
    return out, taken_off, off


def customer_key(key: bytes, client_id: str, shop: str, customer_gid: str) -> str:
    """The keyed HMAC-SHA-256 of a store's customer id, scoped to the client and the shop (the same customer of two
    stores gets two unrelated keys). The key is the service's own secret (RR_STORE_CUSTOMER_MATCH_KEY); without it
    the value cannot be linked back to the id."""
    msg = b"\x1f".join((b"rr-customer-v1", client_id.encode("utf-8"), shop.encode("utf-8"),
                        customer_gid.encode("utf-8")))
    return "hmac-sha256-" + hmac.new(key, msg, hashlib.sha256).hexdigest()


def _lines(n: m.OrderNode, beyond: list | None = None) -> tuple[bool, list[RefundLine], bool, Decimal | None,
                                                                  list | None]:
    """(lines complete, lines, refund lines read, adjustments taken off, per-line adjustments or None). An order
    whose refund lines were read but whose sums are beyond the money range is appended to ``beyond``."""
    if n.lineItems.pageInfo.hasNextPage:
        return False, [], False, None, None
    by_line = _refunded_by_line(n)
    if isinstance(by_line, str):        # BEYOND_RANGE
        if beyond is not None:
            beyond.append(f"shopify-order-{n.legacyResourceId}")
        by_line = None
    refunded, taken_off, off = by_line if by_line is not None else (None, None, None)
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
    per_line = None
    if off is not None:
        # Never above the record's own adjustments (a line named twice in one refund would bear them twice).
        per_line = [{"line": i, "usd": min(off[li.id], taken_off)} for i, li in enumerate(n.lineItems.nodes)
                    if off[li.id] > 0]
        with money_context():
            # AEGIS rt-gremlin p101 / p107: entry + what stayed on the line <= the line's value after its discounts
            # (the price the connector reads: originalUnitPriceSet less discountAllocations). entry + refunded
            # subtotal is at most the line's refund line subtotals; whether Shopify ever has those above that value
            # (rounding, tax-inclusive shops, a line refunded twice) is unverified (Q-J47-1), so the order's amounts
            # are then not recorded. The agent applies the same rule to records earlier connectors wrote.
            over_value = any(e["usd"] + out[e["line"]].refunded_subtotal_usd > out[e["line"]].net_value_usd
                             for e in per_line)
        if len(per_line) > MAX_ADJUSTED_LINES or over_value or \
                not all(line_has_refund(out[e["line"]]) for e in per_line):
            # Not recorded (each SKU's finding says so, never the order's total as its own): more lines than the
            # list holds, a line whose refund lines say more than its value, or a line with no units or money left
            # on it (which line bore the adjustment is then unknown); the order is kept.
            per_line = None
    return True, out, refunded is not None, taken_off, per_line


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


def _record(n: m.OrderNode, key_of=None, beyond: list | None = None) -> OrderRefundRecord:
    if n.currencyCode != "USD":
        raise _LeftOut("money_format_or_currency")
    refunded = _usd(n.totalRefundedSet.shopMoney)
    if refunded is None:
        raise _LeftOut("money_format_or_currency")
    try:
        lines_complete, lines, refund_lines_read, taken_off, per_line = _lines(n, beyond)
    except (ValidationError, ValueError):
        raise _LeftOut("schema_refused") from None
    codes_complete, codes = _codes(n)
    status = FinancialStatus((n.displayFinancialStatus or "unknown").lower())
    extra = {}
    if isinstance(n, m.OrderNodeRefunds):
        extra = {"refund_lines_read": refund_lines_read, "order_total_usd": _usd(n.totalPriceSet.shopMoney),
                 # disclosure only (already taken off the lines); absent when there were none
                 "refund_adjustments_usd": taken_off if refund_lines_read and taken_off else None}
        if extra["refund_adjustments_usd"] is not None and per_line is not None:
            # an empty list is a record too: adjustments were read and took nothing off any line (all floored at 0)
            extra["refund_adjustment_lines"] = per_line
    if key_of is not None and isinstance(n, m.OrderNodeRefundsCustomer) and n.customer is not None:
        extra["customer_key"] = key_of(n.customer.id)
    try:
        return OrderRefundRecord(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt,
                                 financial_status=status, cancelled=n.cancelledAt is not None, edited=n.edited,
                                 refunded_usd=refunded, lines_complete=lines_complete, lines=lines,
                                 codes_complete=codes_complete, codes=codes, **extra)
    except (ValidationError, ValueError):
        raise _LeftOut("schema_refused") from None


def translate_refunds(nodes: list[m.OrderNode], *, refused: str | None = None,
                      customer: tuple | None = None) -> tuple[list[OrderRefundRecord], dict]:
    """(one record per order read, aggregate counts). The first copy of an order read twice decides.

    ``refused``: the read gave up the refund form of the query (shopify_client); then no record is kept and the
    counts say why (``records_dropped``), so the check is listed NOT COVERED, never run on part of the fields.

    ``customer`` (only with the customer-matching switch on): ``(key_of, customer_refused)``, where ``key_of`` maps a
    customer gid to its keyed HMAC (``customer_key``). If the read gave up the customer form (``customer_refused``),
    no record carries a key (some pages were read without the id: never a partial match); the counts say why. Off
    (None), the records and counts are exactly what they were before the switch existed."""
    if refused is not None:
        out = {"orders_checked": 0, "records_dropped": refused}
        if customer is not None:
            out["customer_match"] = {"keys_dropped": customer[1] or refused}
        return [], out
    key_of = customer[0] if customer is not None and customer[1] is None else None
    records: list[OrderRefundRecord] = []
    left_out: Counter = Counter()
    seen: set[str] = set()
    beyond: list[str] = []
    for n in nodes:
        if n.legacyResourceId in seen:
            left_out["duplicate_in_read"] += 1
            continue
        seen.add(n.legacyResourceId)
        if n.test:
            left_out["test_order"] += 1
            continue
        try:
            records.append(_record(n, key_of, beyond))
        except _LeftOut as e:
            left_out[e.reason] += 1     # counted once, here (only kept records are counted beyond the range)
    # Read but beyond the money range is not 'not read' (AEGIS rt-counterfeit p66): its own count, present only when
    # there is one, so every other sync's counts are byte-for-byte what they were.
    over = frozenset(beyond)
    unusable = [r for r in records if r.refunded_usd > 0 and not r.refund_lines_read]
    beyond_n = sum(1 for r in unusable if r.order_id in over)
    counts = {
        "orders_checked": len(records),
        "orders_refunded": sum(1 for r in records if r.refunded_usd > 0),
        "orders_cancelled": sum(1 for r in records if r.cancelled),
        "orders_edited": sum(1 for r in records if r.edited),
        "orders_lines_incomplete": sum(1 for r in records if not r.lines_complete),
        "orders_codes_incomplete": sum(1 for r in records if not r.codes_complete),
        "orders_refunded_lines_not_read": len(unusable) - beyond_n,
        "orders_total_not_read": sum(1 for r in records if r.order_total_usd is None),
        "left_out": dict(sorted(left_out.items())),
    }
    if beyond_n:
        counts["orders_refunded_lines_beyond_range"] = beyond_n
    if customer is not None:
        if customer[1] is not None:
            counts["customer_match"] = {"keys_dropped": customer[1]}
        else:
            keyed = sum(1 for r in records if r.customer_key is not None)
            counts["customer_match"] = {"orders_with_customer": keyed, "orders_without_customer": len(records) - keyed}
    return records, counts
