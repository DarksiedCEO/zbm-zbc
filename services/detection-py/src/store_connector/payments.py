"""Shopify orders -> payment-state records for the failed-payments check (docs/rr/failed-payments.md).

Reads only fields ``ORDERS_QUERY`` already fetches (ADR 0020 section 4); asks Shopify for nothing new. Runs only when
the service's payment-check switch is on (``RR_STORE_PAYMENT_CHECKS_ENABLED=1``, default off).

Kept per order in a checked state: its id, created time, payment state, the merchandise amount after recorded
discounts (or why there is no exact one), opaque keys of its items (the whole signature, and each variant id: hashes; a
line without a variant id is matched with nothing, a SKU never counts, L7),
when a paid order of the same items created after it was matched to it, that order's created time, and the created time
of the nearest order in which money moved that may share an item with it (AEGIS r3 F2).
The check groups attempts into purchase intents from those keys at ``as_of`` (agents/failed_payments.py).
No name, email, phone or address is read or kept. The customer is not read unless the customer-matching switch is on
(``RR_STORE_PAYMENT_CUSTOMER_MATCHING_ENABLED=1`` with the payment checks on; default off, Andre's approval Dec 9 2026):
then only ``Order.customer.id`` is read, and only here, to tell whether a paid order and an attempt are the SAME
customer's (``_match_paid``). It is replaced at once by a small per-read number (``_customer_slots``), is never put in a
record, count, snapshot, ledger entry, log or error, and so is never kept: no key is persisted, none is needed.
"""

from __future__ import annotations

import bisect
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from zbm_schema.money import MAX_MONEY
from zbm_schema.payments import (MAX_INTENT_WINDOW_DAYS, UNKNOWN_ITEM_KEY, AmountBasis, IntentRole, OrderPaymentState,
                                 PaymentState, item_key)

from . import shopify_models as m

CHECKED_STATES = {"AUTHORIZED": PaymentState.AUTHORIZED, "PENDING": PaymentState.PENDING,
                  "PARTIALLY_PAID": PaymentState.PARTIALLY_PAID, "EXPIRED": PaymentState.EXPIRED,
                  "VOIDED": PaymentState.VOIDED}
# A purchase the customer completed and kept at least in part. A fully REFUNDED order is not one: the money went back,
# so it completes no earlier attempt (AEGIS r1 item 3c).
COMPLETED_STATES = frozenset({"PAID", "PARTIALLY_REFUNDED"})
# Orders in which money moved (AEGIS r3 F2, Andre's ruling Dec 9 2026): one of these sharing an item with an attempt
# inside the grouping window may have paid for it, so that attempt's figure is ESTIMATED, never OBSERVED. A partly
# paid order collected some money (AEGIS r3 review: a partly paid retry). A fully REFUNDED order gave it back.
# A CANCELLED order in one of these states counts too (Andre's ruling for Lane I, p16): Shopify still marks it paid,
# so the money was not given back.
MONEY_MOVED_STATES = COMPLETED_STATES | {"PARTIALLY_PAID"}
# A paid order is matched to an attempt created at most this long before it: the widest grouping window any rule
# gives. The check counts the match only inside the request's own grouping window (AEGIS r3 F3; matching within the
# widest window and keeping the matches inside a narrower one gives exactly the matches made within the narrower one:
# see _match_paid). docs/rr/failed-payments.md "Purchase intents".
PAID_MATCH_WINDOW_DAYS = MAX_INTENT_WINDOW_DAYS
AGENT_ID = "failed-payments-v1"
COVERAGE_WHY = ("orders in authorized, pending, partially paid, expired and voided payment states are read from the "
                "store (id, date, status, item prices); the outstanding balance, the customer and payment attempts are "
                "not read")
# The coverage note when the customer-matching switch is on (off: COVERAGE_WHY, exactly as before).
COVERAGE_WHY_CUSTOMER = ("orders in authorized, pending, partially paid, expired and voided payment states are read "
                         "from the store (id, date, status, item prices); the customer's id only, compared during the "
                         "read so a paid order completes only the same customer's attempt, and not kept; the "
                         "outstanding balance, any other customer data and payment attempts are not read")
# The switch on, but Shopify refused the customer field during the read: the check ran without customers.
COVERAGE_WHY_CUSTOMER_REFUSED = ("orders in authorized, pending, partially paid, expired and voided payment states are "
                                 "read from the store (id, date, status, item prices); the customer's id was asked "
                                 "for but Shopify refused it, so no customer was compared and none is kept; the "
                                 "outstanding balance, any other customer data and payment attempts are not read")

# The switch on and the field given, but no order of the read named a customer (guest checkouts only, rt-counterfeit
# Dec 11 2026): nothing was compared, so the note must not say it was.
COVERAGE_WHY_CUSTOMER_NONE = ("orders in authorized, pending, partially paid, expired and voided payment states are "
                              "read from the store (id, date, status, item prices); the customer's id was asked for, "
                              "but no order in this read named a customer (guest checkouts), so no customer was "
                              "compared and none is kept; the outstanding balance, any other customer data and payment "
                              "attempts are not read")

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
    """The sorted (variant id, quantity, unit price, currency) over the lines with a positive quantity, quantities
    summed per (variant id, unit price, currency) first, so one line of 2 equals two lines of 1 (AEGIS r1 item 3b).
    None when the lines run past one page, there is no such line, or a line has no variant id (a deleted or typed-in
    item, or Shopify refused the field): such an order matches nothing. A SKU is no identity (L7): shops leave it
    empty or use one for many items, and an unpaid order was then hidden behind somebody else's paid one."""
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
        if (item := _variant(li)) is None:
            return None
        quantities[(item, amount, price.currencyCode)] += li.quantity
    return tuple(sorted((item, qty, amount, cur) for (item, amount, cur), qty in quantities.items())) or None


def _variant(li: m.LineItemNode) -> str | None:
    ref = getattr(li, "variant", None)
    return None if ref is None else ref.legacyResourceId


def _item_keys(n: m.OrderNode) -> list[str]:
    """The sorted distinct keys of the variants on the order. A line without a variant id gives none. Lines past one
    page give UNKNOWN_ITEM_KEY: what was not read may be any item."""
    if n.lineItems.pageInfo.hasNextPage:
        return [UNKNOWN_ITEM_KEY]
    return sorted({item_key("fp-variant-v1", v) for li in n.lineItems.nodes
                   if li.quantity > 0 and (v := _variant(li)) is not None})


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
    """The positions of each order id's first copy in ``nodes``. The store sync passes the order view, in which each
    id comes once and an order whose copies disagree is absent (FP-T2 as amended Dec 11 2026: no figure from either
    copy; ``translate_payments(conflicted=...)``). For a direct caller with raw repeats the first copy still decides,
    so an order is never both analysed as paid and reported as unpaid. Keyed on the id and the position, never on
    object identity (FP-T4: one object passed twice)."""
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
    who: int | None = None   # the per-read customer number (customer matching on), None: no customer known

    @property
    def key(self) -> tuple[datetime, int, str]:
        """Time order; equal times fall back to the order id (numeric first), so the result never depends on the
        order of the read."""
        return self.at, len(self.oid), self.oid


def _items_key(sig: Signature | None) -> str | None:
    """The key of the whole signature, or None: the order is grouped with nothing."""
    return None if sig is None else item_key("fp-items-v2", json.dumps(sig, separators=(",", ":")))


def _counted(n, i: int, first: set[int]) -> bool:
    """A first copy, not a test, not cancelled: an order whose payment state the matching may use."""
    return i in first and not n.test and n.cancelledAt is None


def _moved_money(n, i: int, first: set[int]) -> bool:
    """A first copy, not a test, in MONEY_MOVED_STATES, cancelled or not (Andre's ruling, Dec 9 2026; AEGIS probe p16):
    a cancelled order Shopify still marks paid kept money that was never refunded, so it may have paid for an attempt
    that shares an item. It lowers such an attempt's class (never raises one); it still completes nothing
    (_paid_by_signature keeps cancelled orders out), so no finding is hidden by it."""
    return i in first and not n.test and (n.displayFinancialStatus or "") in MONEY_MOVED_STATES


def _customer_slots(nodes: list, enabled: bool) -> list[int | None]:
    """Per node, a small number standing for its customer (equal ids give equal numbers, within this read only), or
    None: customer matching off, or the node has no customer. The ids themselves go no further than this function."""
    if not enabled:
        return [None] * len(nodes)
    slots: dict[str, int] = {}
    out: list[int | None] = []
    for n in nodes:
        c = getattr(n, "customer", None)
        out.append(None if c is None else slots.setdefault(c.id, len(slots)))
    return out


def _paid_by_signature(nodes: list, first: set[int], who: list[int | None]) -> dict[Signature, list[_Attempt]]:
    """Paid orders (PAID or PARTIALLY_REFUNDED; first copies, not test, not cancelled, any currency) per signature.
    A fully REFUNDED order is not one: the money went back (AEGIS r1 item 3c)."""
    paid: dict[Signature, list[_Attempt]] = defaultdict(list)
    for i, n in enumerate(nodes):
        if not _counted(n, i, first) or (n.displayFinancialStatus or "") not in COMPLETED_STATES:
            continue
        sig = _signature(n)
        if sig is not None:
            paid[sig].append(_Attempt(n.createdAt, n.legacyResourceId, who=who[i]))
    return paid


class _MoneyMoved:
    """The orders in which money moved (MONEY_MOVED_STATES; first copies, not test, cancelled or not, any currency),
    indexed by item key, for "the nearest one that may share an item with this attempt" (AEGIS r3 F2). An order with
    more lines than were read may share any item; a line without a variant id shares none."""

    def __init__(self, nodes: list, first: set[int], disclosed: int | None = None):
        by_key: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
        everyone: list[tuple[datetime, str]] = []
        self.cancelled = 0           # cancelled orders still marked paid that were counted (disclosed)
        for i, n in enumerate(nodes):
            if not _moved_money(n, i, first):
                continue
            # ``disclosed``: only the first ``disclosed`` nodes are counted in ``cancelled`` (the copies of conflicted
            # orders appended after them lower figures but are disclosed as conflicted, not here)
            self.cancelled += n.cancelledAt is not None and (disclosed is None or i < disclosed)
            keys = _item_keys(n)
            entry = (n.createdAt, n.legacyResourceId)
            everyone.append(entry)
            for k in keys:
                by_key[k].append(entry)
        self._by_key = {k: sorted(v) for k, v in by_key.items()}
        self._everyone = sorted(everyone)

    @staticmethod
    def _nearest(entries: list[tuple[datetime, str]], at: datetime, own: str) -> datetime | None:
        """The created time nearest ``at`` (the earlier on a tie) among ``entries``, never the order ``own`` itself
        (a partly paid order is both an attempt and an order in which money moved). Each order is in ``entries`` at
        most once, so skipping it takes at most one more step on each side."""
        k = bisect.bisect_left(entries, (at, ""))
        best: datetime | None = None
        for side in (range(k - 1, -1, -1), range(k, len(entries))):
            for j in side:
                t, oid = entries[j]
                if oid == own:
                    continue
                if best is None or abs(t - at) < abs(best - at) or (abs(t - at) == abs(best - at) and t < best):
                    best = t
                break
        return best

    def nearest(self, rec: OrderPaymentState, own: str) -> datetime | None:
        if not rec.sku_keys:
            return None              # no signature: no figure, and nothing to compare
        lists = [self._everyone] if UNKNOWN_ITEM_KEY in rec.sku_keys else (
            [self._by_key.get(k, []) for k in rec.sku_keys] + [self._by_key.get(UNKNOWN_ITEM_KEY, [])])
        found = [t for entries in lists if (t := self._nearest(entries, rec.placed_at, own)) is not None]
        return min(found, key=lambda t: (abs(t - rec.placed_at), t)) if found else None


def _match_paid(attempts: list[_Attempt], paid: list[_Attempt], window: timedelta,
                unknown_side: set[int] | None = None) -> dict[int, datetime]:
    """Record index -> created time of the paid order matched to that attempt (AEGIS r2 items 3 and 4).

    Each paid order completes at most ONE attempt: the unmatched attempt created nearest BEFORE it, within ``window``
    (inclusive), among those of a COMPATIBLE customer (Lane I customer matching): the same customer number, or no
    customer known on either side (``who`` None: matching off, or a guest order), which is the behaviour before
    customer matching. A known different customer's paid order completes nothing of this customer's (it can still
    lower the class: shared_item_paid_at never looks at customers). ``unknown_side`` (optional) receives the indexes
    matched with no customer known on one side or both.

    A paid order created before every attempt completes nothing; one at the same instant as an attempt
    is not after it. One linear walk over both lists in time order (paid first on equal times): the stack holds the
    unmatched attempts seen so far, newest on top.

    AEGIS r3 F3: the store read matches within the widest grouping window W, and the check keeps a match only when the
    paid order is inside the request's own window w <= W. That is exactly the matching made within w: an attempt that
    is more than w older than the current event stays more than w older than every later one, so after any event the
    attempts within w of it sit on top of the stack, in the same order in both walks (they are pushed alike, and
    either walk pops one only for a match within w); a pop the W-walk makes beyond w takes an attempt that the w-walk
    could never match again. Checked by a seeded differential test (tests/test_failed_payments_aegis_r3.py)."""
    events = [(a.at, 1, a.key, a) for a in attempts] + [(p.at, 0, p.key, p) for p in paid]
    events.sort(key=lambda t: t[:3])
    # Unmatched attempts, newest on top: ``every`` holds all of them; ``by_who`` per customer number (None: no customer
    # known). A matched attempt is skipped lazily on each stack it is on, so each is pushed and popped at most twice:
    # linear after the sort. Without customers ``every`` and ``by_who[None]`` hold the same attempts, so the walk is the
    # one before customer matching. The window argument above holds per compatible set (the candidates within w of an
    # event are on top of each stack in both walks; a match beyond w takes an attempt no later w-match could take).
    every: list[_Attempt] = []
    by_who: dict[int | None, list[_Attempt]] = defaultdict(list)
    done: set[int] = set()

    def top(stack: list[_Attempt]) -> _Attempt | None:
        while stack and stack[-1].index in done:
            stack.pop()
        return stack[-1] if stack else None

    matched: dict[int, datetime] = {}
    for _, is_attempt, _, e in events:
        if is_attempt:
            every.append(e)
            by_who[e.who].append(e)
            continue
        tops = [top(every)] if e.who is None else [top(by_who[e.who]), top(by_who[None])]
        cand = max((a for a in tops if a is not None), key=lambda a: a.key, default=None)
        if cand is not None and cand.at < e.at and e.at - cand.at <= window:
            done.add(cand.index)
            matched[cand.index] = e.at
            if unknown_side is not None and (cand.who is None or e.who is None):
                unknown_side.add(cand.index)
    return matched


def _complete(records: list[tuple[OrderPaymentState, Signature | None, int | None]],
              paid: dict[Signature, list[_Attempt]], moved: _MoneyMoved,
              unknown_side: set[int] | None = None) -> list[OrderPaymentState]:
    """The records with a matched paid order marked (``completed_by_paid`` and its time), and the nearest order in
    which money moved that may share an item (``shared_item_paid_at``). Only records join: an order left out of the
    records (non-USD, test, cancelled, refused) is never an attempt (AEGIS r2 item 2)."""
    window = timedelta(days=PAID_MATCH_WINDOW_DAYS)
    attempts: dict[Signature, list[_Attempt]] = defaultdict(list)
    for k, (rec, sig, who) in enumerate(records):
        if sig is not None:
            attempts[sig].append(_Attempt(rec.placed_at, rec.order_id, k, who))
    out = [rec.model_copy(update={"shared_item_paid_at":
                                  moved.nearest(rec, rec.order_id.removeprefix("shopify-order-"))})
           for rec, _, _ in records]
    for sig, group in attempts.items():
        for k, at in _match_paid(group, paid.get(sig, []), window, unknown_side).items():
            out[k] = out[k].model_copy(update={"same_items_paid_at": at,
                                               "intent_role": IntentRole.COMPLETED_BY_PAID})
    return out


def translate_payments(nodes: list, *, customers: bool = False,
                       conflicted: tuple = ()) -> tuple[list[OrderPaymentState], dict]:
    """(one record per order in a checked payment state, aggregate counts for the coverage note). ``customers``: the
    customer-matching switch (the nodes then carry ``customer``); off, the result is exactly as before.

    ``conflicted`` (the store sync's order view, store_connector.order_view): per order whose copies in this read
    DISAGREE, every copy. Such an order is never an attempt and never gets a record or a figure (FP-T2, Dec 11 2026:
    either copy may be the stale one). It still only LOWERS other figures, as any copy could be the truth: each copy in
    which money moved may share an item with an attempt (``shared_item_paid_at``), and each completed copy may complete
    an attempt of its items (``completed_by_paid``). Empty (the default): the result is exactly as before. The sync
    passes ``nodes`` already de-duplicated; called directly with repeats, the first copy of an id still decides."""
    extra = [copy for group in conflicted for copy in group]
    pool = list(nodes) + extra
    # every copy of a conflicted order is a candidate payer (never an attempt: they are not in ``nodes``)
    first = _first_copies(nodes) | set(range(len(nodes), len(pool)))
    who_all = _customer_slots(pool, customers)
    who = who_all[:len(nodes)]
    built: list[tuple[OrderPaymentState, Signature | None, int | None]] = []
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
        try:
            record = OrderPaymentState(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt,
                                       financial_status=state, amount_basis=basis, merchandise_net_usd=net,
                                       items_key=_items_key(sig),
                                       sku_keys=_item_keys(n) if sig is not None else [])
        except (ValidationError, ValueError):
            left_out["schema_refused"] += 1      # one order the record cannot hold never fails the whole read
            continue
        built.append((record, sig, who[i]))
    moved = _MoneyMoved(pool, first, disclosed=len(nodes))
    unknown_side: set[int] = set()
    records = _complete(built, _paid_by_signature(pool, first, who_all), moved, unknown_side)
    named = [w for _, _, w in built]
    if customers:
        # Q-I8b: a record says customers were compared (the check's wording follows it) only when its own order named
        # a customer (rt-counterfeit, Dec 11: a guest order compared nothing); off, or a guest order: the key is absent
        records = [r.model_copy(update={"customer_compared": True}) if w is not None else r
                   for r, w in zip(records, named)]
    by_status = Counter(r.financial_status.value for r in records)
    counts = {
        "orders_checked": len(records),
        "by_status": dict(sorted(by_status.items())),
        "without_exact_amount": sum(1 for r in records if r.merchandise_net_usd is None),
        "left_out": dict(sorted(left_out.items())),
        # AEGIS r3 (Andre's ruling): how many attempts a paid order of the same items was matched to (within the widest
        # grouping window); the check does not report one whose paid order is inside its own window. Disclosed in the
        # report: no customer is read, so some may be other customers' orders.
        "matched_to_paid": dict(sorted(Counter(r.financial_status.value for r in records
                                               if r.intent_role == IntentRole.COMPLETED_BY_PAID).items())),
    }
    if customers:
        # Customer matching on: said in the counts (off: these keys are absent). How many matches had no customer on
        # one side (a guest order: may be another customer's purchase, as before), per status. Numbers only.
        counts["customer_compared"] = True
        if not any(w is not None for w in who_all):
            # rt-counterfeit (Dec 11 2026): no order of the read named a customer (guest checkouts only), so nothing
            # was compared; the service's notes then say so. Absent when any order named one.
            counts["no_customer_named"] = True
        counts["matched_without_customer"] = dict(sorted(Counter(
            records[k].financial_status.value for k in unknown_side).items()))
    if moved.cancelled:
        # p16 (Andre's ruling): cancelled orders Shopify still marks paid were counted as orders in which money moved
        # (they can lower a sharing attempt to ESTIMATED, never complete one). Disclosed in the report; absent at 0.
        counts["cancelled_still_paid"] = moved.cancelled
    return records, counts
