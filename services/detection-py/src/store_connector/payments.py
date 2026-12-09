"""Shopify orders -> payment-state records for the failed-payments check (docs/rr/failed-payments.md).

Reads only fields ``ORDERS_QUERY`` already fetches (ADR 0020 section 4); asks Shopify for nothing new. Runs only when
the service's payment-check switch is on (``RR_STORE_PAYMENT_CHECKS_ENABLED=1``, default off).

Kept per order in a checked state: its id, created time, payment state, the merchandise amount after recorded
discounts (or why there is no exact one) and the created time of the earliest later paid order with the same items.
No customer, name, email, phone, address or item text other than what the signature compares in memory is kept.
"""

from __future__ import annotations

import bisect
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from zbm_schema.money import MAX_MONEY
from zbm_schema.payments import AmountBasis, OrderPaymentState, PaymentState

from . import shopify_models as m

CHECKED_STATES = {"AUTHORIZED": PaymentState.AUTHORIZED, "PENDING": PaymentState.PENDING,
                  "PARTIALLY_PAID": PaymentState.PARTIALLY_PAID, "EXPIRED": PaymentState.EXPIRED,
                  "VOIDED": PaymentState.VOIDED}
# A purchase that was paid in full at some point (a later refund does not undo that the customer completed it).
COMPLETED_STATES = frozenset({"PAID", "PARTIALLY_REFUNDED", "REFUNDED"})
AGENT_ID = "failed-payments-v1"
COVERAGE_WHY = ("orders in authorized, pending, partially paid, expired and voided payment states are read from the "
                "store (id, date, status, item prices); the outstanding balance, the customer and payment attempts are "
                "not read")

Signature = tuple[tuple[str, int, str, str], ...]


def _usd(money: m.MoneyV2) -> Decimal | None:
    """The amount in USD cents, or None when it is not USD, negative or more precise than cents."""
    if money.currencyCode != "USD":
        return None
    try:
        d = Decimal(money.amount)
    except InvalidOperation:
        return None
    if not d.is_finite() or d < 0 or d.as_tuple().exponent < -2:
        return None
    return d.quantize(Decimal("0.01"))


def _signature(n: m.OrderNode) -> Signature | None:
    """The sorted (sku, quantity, unit price, currency) of every line with a positive quantity; None when the lines
    run past one page or there is no such line (such an order matches nothing)."""
    if n.lineItems.pageInfo.hasNextPage:
        return None
    lines = []
    for li in n.lineItems.nodes:
        if li.quantity <= 0:
            continue
        price = li.originalUnitPriceSet.shopMoney
        try:
            amount = str(Decimal(price.amount).normalize())
        except InvalidOperation:
            return None
        lines.append((li.sku or "", li.quantity, amount, price.currencyCode))
    return tuple(sorted(lines)) or None


def _merchandise_net(n: m.OrderNode) -> tuple[AmountBasis, Decimal | None]:
    """(EXACT, amount) or (the first reason there is no exact amount, None). docs/rr/failed-payments.md."""
    if n.lineItems.pageInfo.hasNextPage:
        return AmountBasis.LINES_OVER_CAP, None
    if n.edited:
        return AmountBasis.EDITED, None
    if any(li.currentQuantity != li.quantity for li in n.lineItems.nodes):
        return AmountBasis.LINES_CHANGED, None
    refunded = _usd(n.totalRefundedSet.shopMoney)
    if refunded is None:
        return AmountBasis.MONEY_FORMAT, None
    if refunded > 0:
        return AmountBasis.REFUNDED, None
    gross = Decimal("0.00")
    for li in n.lineItems.nodes:
        price = _usd(li.originalUnitPriceSet.shopMoney)
        if price is None:
            return AmountBasis.MONEY_FORMAT, None
        gross += price * li.quantity
        if gross > MAX_MONEY:
            # FP-T1: checked per line, so the sum never grows past what Decimal's 28 digits hold exactly
            return AmountBasis.OUT_OF_RANGE, None
    if n.totalDiscountsSet is None:
        return AmountBasis.NO_DISCOUNT_TOTAL, None
    discounts = _usd(n.totalDiscountsSet.shopMoney)
    if discounts is None:
        return AmountBasis.MONEY_FORMAT, None
    net = gross - discounts
    if net <= 0:
        return AmountBasis.NOT_POSITIVE, None
    return AmountBasis.EXACT, net


def _first_copies(nodes: list) -> set[int]:
    """The positions of each order id's first copy in the read (as ``translate`` keeps it): FP-T2, an order read
    twice with two statuses (paged reads are not a transaction) must not be both analysed as paid and reported as
    unpaid. Keyed on the id and the position, never on object identity (FP-T4: one object passed twice)."""
    seen: set[str] = set()
    first: set[int] = set()
    for i, n in enumerate(nodes):
        if n.legacyResourceId not in seen:
            seen.add(n.legacyResourceId)
            first.add(i)
    return first


def _paid_index(nodes: list) -> dict[Signature, list[datetime]]:
    """Signature -> sorted created times of completed, non-test, non-cancelled orders."""
    index: dict[Signature, list[datetime]] = defaultdict(list)
    for n in nodes:
        if n.test or n.cancelledAt is not None or n.displayFinancialStatus not in COMPLETED_STATES:
            continue
        sig = _signature(n)
        if sig is not None:
            index[sig].append(n.createdAt)
    for times in index.values():
        times.sort()
    return index


def _first_paid_after(index: dict[Signature, list[datetime]], n: m.OrderNode) -> datetime | None:
    sig = _signature(n)
    times = index.get(sig) if sig is not None else None
    if not times:
        return None
    i = bisect.bisect_right(times, n.createdAt)
    return times[i] if i < len(times) else None


def translate_payments(nodes: list) -> tuple[list[OrderPaymentState], dict]:
    """(one record per order in a checked payment state, aggregate counts for the coverage note)."""
    first = _first_copies(nodes)
    index = _paid_index([n for i, n in enumerate(nodes) if i in first])
    records: list[OrderPaymentState] = []
    left_out: Counter = Counter()
    by_status: Counter = Counter()
    for i, n in enumerate(nodes):
        state = CHECKED_STATES.get(n.displayFinancialStatus or "")
        if state is None:
            continue
        if i not in first:
            left_out["duplicate_in_read"] += 1
            continue
        if n.test:
            left_out["test_order"] += 1
            continue
        if n.cancelledAt is not None:
            left_out["cancelled"] += 1
            continue
        if n.currencyCode != "USD":
            left_out["money_format_or_currency"] += 1
            continue
        basis, net = _merchandise_net(n)
        try:
            record = OrderPaymentState(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt,
                                       financial_status=state, amount_basis=basis, merchandise_net_usd=net,
                                       same_items_paid_at=_first_paid_after(index, n))
        except (ValidationError, ValueError):
            left_out["schema_refused"] += 1      # one order the record cannot hold never fails the whole read
            continue
        records.append(record)
        by_status[state.value] += 1
    counts = {
        "orders_checked": len(records),
        "by_status": dict(sorted(by_status.items())),
        "without_exact_amount": sum(1 for r in records if r.merchandise_net_usd is None),
        "left_out": dict(sorted(left_out.items())),
    }
    return records, counts
