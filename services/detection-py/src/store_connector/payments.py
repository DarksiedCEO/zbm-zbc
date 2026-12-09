"""Shopify orders -> payment-state records for the failed-payments check (docs/rr/failed-payments.md).

Reads only fields ``ORDERS_QUERY`` already fetches (ADR 0020 section 4); asks Shopify for nothing new. Runs only when
the service's payment-check switch is on (``RR_STORE_PAYMENT_CHECKS_ENABLED=1``, default off).

Kept per order in a checked state: its id, created time, payment state, the merchandise amount after recorded
discounts (or why there is no exact one), opaque keys of its items (the whole signature, and each sku: hashes, so no
item text is kept) and, when a paid order of the same items created after it was matched to it, that order's created
time. The check groups attempts into purchase intents from those keys at ``as_of`` (agents/failed_payments.py).
No customer, name, email, phone or address is read or kept.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from zbm_schema.money import MAX_MONEY
from zbm_schema.payments import (ITEM_KEY_CHARS, AmountBasis, FailedPaymentRules, IntentRole, OrderPaymentState,
                                 PaymentState)

from . import shopify_models as m

CHECKED_STATES = {"AUTHORIZED": PaymentState.AUTHORIZED, "PENDING": PaymentState.PENDING,
                  "PARTIALLY_PAID": PaymentState.PARTIALLY_PAID, "EXPIRED": PaymentState.EXPIRED,
                  "VOIDED": PaymentState.VOIDED}
# A purchase the customer completed and kept at least in part. A fully REFUNDED order is not one: the money went back,
# so it completes no earlier attempt (AEGIS r1 item 3c).
COMPLETED_STATES = frozenset({"PAID", "PARTIALLY_REFUNDED"})
# A paid order completes an attempt created at most this long before it: the check's default re-order window, fixed at
# the read (the read does not know a later request's rules). docs/rr/failed-payments.md "Purchase intents".
PAID_MATCH_WINDOW_DAYS = FailedPaymentRules().reorder_window_days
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
    """The sorted (sku, quantity, unit price, currency) over the lines with a positive quantity, quantities summed per
    (sku, unit price, currency) first, so one line of 2 equals two lines of 1 (AEGIS r1 item 3b). None when the lines
    run past one page or there is no such line (such an order matches nothing)."""
    if n.lineItems.pageInfo.hasNextPage:
        return None
    quantities: dict[tuple[str, str, str], int] = defaultdict(int)
    for li in n.lineItems.nodes:
        if li.quantity <= 0:
            continue
        price = li.originalUnitPriceSet.shopMoney
        try:
            amount = str(Decimal(price.amount).normalize())
        except InvalidOperation:
            return None
        quantities[(li.sku or "", amount, price.currencyCode)] += li.quantity
    return tuple(sorted((sku, qty, amount, cur) for (sku, amount, cur), qty in quantities.items())) or None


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


@dataclass(frozen=True)
class _Attempt:
    """One order in the paid-order matching: its created time, its id and, for an uncompleted attempt, its position in
    the records list."""

    at: datetime
    oid: str
    index: int = -1          # -1 for a paid order

    @property
    def key(self) -> tuple[datetime, int, str]:
        """Time order; equal times fall back to the order id (numeric first), so the result never depends on the
        order of the read."""
        return self.at, len(self.oid), self.oid


def _key(domain: str, text: str) -> str:
    """An opaque, fixed-length key for ``text`` (lower-case hex): equal inputs give equal keys; no item text kept."""
    return hashlib.sha256(f"{domain}\x00{text}".encode()).hexdigest()[:ITEM_KEY_CHARS]


def _items_keys(sig: Signature | None) -> tuple[str | None, list[str]]:
    """(the key of the whole signature, the sorted distinct keys of its non-empty skus)."""
    if sig is None:
        return None, []
    items = _key("fp-items-v1", json.dumps(sig, separators=(",", ":")))
    return items, sorted({_key("fp-sku-v1", sku) for sku, _, _, _ in sig if sku})


def _paid_by_signature(nodes: list, first: set[int]) -> dict[Signature, list[_Attempt]]:
    """Paid orders (PAID or PARTIALLY_REFUNDED; first copies, not test, not cancelled, any currency) per signature.
    A fully REFUNDED order is not one: the money went back (AEGIS r1 item 3c)."""
    paid: dict[Signature, list[_Attempt]] = defaultdict(list)
    for i, n in enumerate(nodes):
        if i not in first or n.test or n.cancelledAt is not None:
            continue
        if (n.displayFinancialStatus or "") not in COMPLETED_STATES:
            continue
        sig = _signature(n)
        if sig is not None:
            paid[sig].append(_Attempt(n.createdAt, n.legacyResourceId))
    return paid


def _match_paid(attempts: list[_Attempt], paid: list[_Attempt], window: timedelta) -> dict[int, datetime]:
    """Record index -> created time of the paid order matched to that attempt (AEGIS r2 items 3 and 4).

    Each paid order completes at most ONE attempt: the unmatched attempt created nearest BEFORE it, within ``window``
    (inclusive). A paid order created before every attempt completes nothing; one at the same instant as an attempt
    is not after it. One linear walk over both lists in time order (paid first on equal times): the stack holds the
    unmatched attempts seen so far, newest on top."""
    events = [(a.at, 1, a.key, a) for a in attempts] + [(p.at, 0, p.key, p) for p in paid]
    events.sort(key=lambda t: t[:3])
    stack: list[_Attempt] = []
    matched: dict[int, datetime] = {}
    for _, is_attempt, _, e in events:
        if is_attempt:
            stack.append(e)
        elif stack and stack[-1].at < e.at and e.at - stack[-1].at <= window:
            matched[stack.pop().index] = e.at
    return matched


def _complete(records: list[tuple[OrderPaymentState, Signature | None]],
              paid: dict[Signature, list[_Attempt]]) -> list[OrderPaymentState]:
    """The records with a matched paid order marked (``completed_by_paid`` and its time). Only records join: an order
    left out of the records (non-USD, test, cancelled, refused) is never an attempt (AEGIS r2 item 2)."""
    window = timedelta(days=PAID_MATCH_WINDOW_DAYS)
    attempts: dict[Signature, list[_Attempt]] = defaultdict(list)
    for k, (rec, sig) in enumerate(records):
        if sig is not None:
            attempts[sig].append(_Attempt(rec.placed_at, rec.order_id, k))
    out = [rec for rec, _ in records]
    for sig, group in attempts.items():
        for k, at in _match_paid(group, paid.get(sig, []), window).items():
            out[k] = out[k].model_copy(update={"same_items_paid_at": at,
                                               "intent_role": IntentRole.COMPLETED_BY_PAID})
    return out


def translate_payments(nodes: list) -> tuple[list[OrderPaymentState], dict]:
    """(one record per order in a checked payment state, aggregate counts for the coverage note)."""
    first = _first_copies(nodes)
    built: list[tuple[OrderPaymentState, Signature | None]] = []
    left_out: Counter = Counter()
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
        sig = _signature(n)
        items_key, sku_keys = _items_keys(sig)
        try:
            record = OrderPaymentState(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt,
                                       financial_status=state, amount_basis=basis, merchandise_net_usd=net,
                                       items_key=items_key, sku_keys=sku_keys)
        except (ValidationError, ValueError):
            left_out["schema_refused"] += 1      # one order the record cannot hold never fails the whole read
            continue
        built.append((record, sig))
    records = _complete(built, _paid_by_signature(nodes, first))
    by_status = Counter(r.financial_status.value for r in records)
    counts = {
        "orders_checked": len(records),
        "by_status": dict(sorted(by_status.items())),
        "without_exact_amount": sum(1 for r in records if r.merchandise_net_usd is None),
        "left_out": dict(sorted(left_out.items())),
    }
    return records, counts
