"""Shopify orders -> payment-state records for the failed-payments check (docs/rr/failed-payments.md).

Reads only fields ``ORDERS_QUERY`` already fetches (ADR 0020 section 4); asks Shopify for nothing new. Runs only when
the service's payment-check switch is on (``RR_STORE_PAYMENT_CHECKS_ENABLED=1``, default off).

Kept per order in a checked state: its id, created time, payment state, the merchandise amount after recorded
discounts (or why there is no exact one), its role in its purchase intent (same-items attempts grouped so one cart is
reported at most once) and the created time of the paid attempt matched to that intent, if any and later.
No customer, name, email, phone, address or item text other than what the signature compares in memory is kept.
"""

from __future__ import annotations

import bisect
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from zbm_schema.money import MAX_MONEY
from zbm_schema.payments import AmountBasis, FailedPaymentRules, IntentRole, OrderPaymentState, PaymentState

from . import shopify_models as m

CHECKED_STATES = {"AUTHORIZED": PaymentState.AUTHORIZED, "PENDING": PaymentState.PENDING,
                  "PARTIALLY_PAID": PaymentState.PARTIALLY_PAID, "EXPIRED": PaymentState.EXPIRED,
                  "VOIDED": PaymentState.VOIDED}
# A purchase the customer completed and kept at least in part. A fully REFUNDED order is not one: the money went back,
# so it completes no earlier attempt (AEGIS r1 item 3c).
COMPLETED_STATES = frozenset({"PAID", "PARTIALLY_REFUNDED"})
# Purchase intents are formed at the read with the check's default re-order window (docs/rr/failed-payments.md).
PURCHASE_INTENT_WINDOW_DAYS = FailedPaymentRules().reorder_window_days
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
    """One order of a purchase-intent computation: its position in the read, created time and id."""

    pos: int
    at: datetime
    oid: str

    @property
    def key(self) -> tuple[datetime, int, str]:
        """Time order; equal times fall back to the order id (numeric first), so the result never depends on the
        order of the read."""
        return self.at, len(self.oid), self.oid


def _by_signature(nodes: list, first: set[int]) -> tuple[dict[Signature, list[_Attempt]],
                                                         dict[Signature, list[_Attempt]]]:
    """(uncompleted attempts, paid attempts) per signature, each sorted by time. Both: first copies, not test, not
    cancelled. Uncompleted: a checked payment state, any currency (an attempt left out of the records still joins its
    purchase). Paid: PAID or PARTIALLY_REFUNDED; a fully REFUNDED order is neither (the money went back)."""
    open_: dict[Signature, list[_Attempt]] = defaultdict(list)
    paid: dict[Signature, list[_Attempt]] = defaultdict(list)
    for i, n in enumerate(nodes):
        if i not in first or n.test or n.cancelledAt is not None:
            continue
        status = n.displayFinancialStatus or ""
        target = open_ if status in CHECKED_STATES else paid if status in COMPLETED_STATES else None
        if target is None:
            continue
        sig = _signature(n)
        if sig is not None:
            target[sig].append(_Attempt(i, n.createdAt, n.legacyResourceId))
    for group in (*open_.values(), *paid.values()):
        group.sort(key=lambda a: a.key)
    return open_, paid


def _chain(attempts: list[_Attempt], window: timedelta) -> list[list[_Attempt]]:
    """Time-sorted attempts -> purchase intents: an attempt within ``window`` of the previous one joins its intent.
    Chaining merges rather than splits a retry sequence, so one cart is never counted twice (AEGIS r1 item 1)."""
    intents: list[list[_Attempt]] = []
    for a in attempts:
        if intents and a.at - intents[-1][-1].at <= window:
            intents[-1].append(a)
        else:
            intents.append([a])
    return intents


def _match_paid(intents: list[list[_Attempt]], paid: list[_Attempt], window: timedelta) -> dict[int, _Attempt]:
    """One-to-one: each paid attempt completes at most ONE intent, the one with the member nearest in time within
    ``window`` (a tie goes to the intent before the paid attempt, a re-order of it). Pairs are taken nearest first.
    Intents are separated by more than ``window``, so a paid attempt has at most two candidates (AEGIS r1 item 3a)."""
    times = [a.at for intent in intents for a in intent]
    owner = [k for k, intent in enumerate(intents) for _ in intent]
    pairs = []
    for p in paid:
        j = bisect.bisect_right(times, p.at)
        for idx in (j - 1, j):
            if 0 <= idx < len(times) and abs(p.at - times[idx]) <= window:
                after = 0 if p.at >= times[idx] else 1          # 0: the paid attempt came after the member
                pairs.append((abs(p.at - times[idx]), after, p.key, owner[idx], p))
    pairs.sort(key=lambda t: t[:4])
    matched: dict[int, _Attempt] = {}
    used: set[int] = set()
    for _, _, _, k, p in pairs:
        if k not in matched and p.pos not in used:
            matched[k] = p
            used.add(p.pos)
    return matched


def _intent_roles(nodes: list, first: set[int]) -> dict[int, tuple[IntentRole, datetime | None]]:
    """Read position -> (intent role, matched paid time when after the order) for every grouped uncompleted
    attempt. An order with no signature is in no group and keeps the default role (only attempt)."""
    window = timedelta(days=PURCHASE_INTENT_WINDOW_DAYS)
    open_, paid = _by_signature(nodes, first)
    roles: dict[int, tuple[IntentRole, datetime | None]] = {}
    for sig, attempts in open_.items():
        intents = _chain(attempts, window)
        matched = _match_paid(intents, paid.get(sig, []), window)
        for k, intent in enumerate(intents):
            p = matched.get(k)
            for a in intent:
                if p is not None:
                    roles[a.pos] = (IntentRole.COMPLETED_BY_PAID, p.at if p.at > a.at else None)
                elif len(intent) == 1:
                    roles[a.pos] = (IntentRole.ONLY_ATTEMPT, None)
                else:
                    last = a is intent[-1]
                    roles[a.pos] = (IntentRole.LATEST_ATTEMPT if last else IntentRole.EARLIER_ATTEMPT, None)
    return roles


def translate_payments(nodes: list) -> tuple[list[OrderPaymentState], dict]:
    """(one record per order in a checked payment state, aggregate counts for the coverage note)."""
    first = _first_copies(nodes)
    roles = _intent_roles(nodes, first)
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
        role, paid_at = roles.get(i, (IntentRole.ONLY_ATTEMPT, None))
        try:
            record = OrderPaymentState(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt,
                                       financial_status=state, amount_basis=basis, merchandise_net_usd=net,
                                       same_items_paid_at=paid_at, intent_role=role)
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
