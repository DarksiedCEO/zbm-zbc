"""Shopify orders -> per-order revenue records for the revenue-anomaly check (docs/rr/revenue-anomalies.md).

Reads only fields ``ORDERS_QUERY`` already fetches (ADR 0020 section 4); asks Shopify for nothing new. Runs only when
the service's revenue-anomaly switch is on (``RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED=1``, default off).

Kept per order: its id, created time, whether it counts toward order-time sales (or why not) and, when exact, its gross
merchandise amount (original unit price x ordered quantity over its lines) and the discount total Shopify recorded.
No customer, name, email, phone, address, SKU or code text is kept.

Also built here: the coverage facts the check needs to know which store days were read in full (``complete_from``) and
in which time zone the store's days fall (from the connection registration; UTC when none is registered).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from agents.revenue_anomalies import judgement_facts   # the check's own day rules decide what it can judge

from zbm_schema.money import MAX_MONEY
from zbm_schema.revenue import (
    DEFAULT_TIMEZONE,
    MALFORMED_TIMEZONE,
    RevenueOrder,
    RevenueStatus,
    resolve_timezone,
)

from . import shopify_models as m

AGENT_ID = "revenue-anomalies-v1"
COVERAGE_WHY = ("every order's created time, payment status and line prices are read from the store, so daily orders, "
                "merchandise sales, average order value and discount share can be compared with the store's own "
                "recent days; store sessions are not read, so conversion rate is not checked")
NOT_COUNTED = {"EXPIRED": RevenueStatus.PAYMENT_NOT_COMPLETED, "VOIDED": RevenueStatus.PAYMENT_NOT_COMPLETED}
CENT = Decimal("0.01")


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
    # gremlin neg_zero_discount: "-0.00" is zero, as translate() counts it; the record holds 0.00, never a signed zero
    return d.copy_abs().quantize(CENT) if d.is_zero() else d.quantize(CENT)


def _amounts(n: m.OrderNode) -> tuple[Decimal | None, Decimal | None, str | None]:
    """(gross, discounts, None) for an order whose order-time amounts are exact, else (None, None, why not)."""
    if n.lineItems.pageInfo.hasNextPage:
        return None, None, "lines_over_cap"
    if n.edited:
        return None, None, "edited"            # quantity may no longer be what was ordered at checkout
    gross = Decimal("0.00")
    for li in n.lineItems.nodes:
        price = _usd(li.originalUnitPriceSet.shopMoney)
        if price is None:
            return None, None, "money_format"
        gross += price * li.quantity
        if gross > MAX_MONEY:                  # checked per line: the sum never outgrows what Decimal holds exactly
            return None, None, "out_of_range"
    if n.totalDiscountsSet is None:
        return None, None, "no_discount_total"
    discounts = _usd(n.totalDiscountsSet.shopMoney)
    if discounts is None:
        return None, None, "money_format"
    if discounts > gross:                      # a shipping discount larger than the merchandise: no exact share
        return None, None, "discounts_exceed_gross"
    return gross, discounts, None


def _status(n: m.OrderNode) -> RevenueStatus:
    if n.cancelledAt is not None:
        return RevenueStatus.CANCELLED
    if n.currencyCode != "USD":
        return RevenueStatus.NOT_USD
    if n.displayFinancialStatus is None:
        return RevenueStatus.STATUS_UNKNOWN
    return NOT_COUNTED.get(n.displayFinancialStatus, RevenueStatus.COUNTED)


def _record(n: m.OrderNode, without_amount: Counter) -> RevenueOrder:
    status = _status(n)
    gross = discounts = None
    if status == RevenueStatus.COUNTED:
        gross, discounts, why = _amounts(n)
        if why is not None:
            without_amount[why] += 1
    return RevenueOrder(order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt, status=status,
                        merchandise_gross_usd=gross, discounts_usd=discounts)


def translate_revenue(nodes: list) -> tuple[list[RevenueOrder], dict]:
    """(one record per non-test order, first copy of each id; aggregate counts for the coverage note)."""
    records: list[RevenueOrder] = []
    left_out: Counter = Counter()
    by_status: Counter = Counter()
    without_amount: Counter = Counter()
    seen: set[str] = set()
    for n in nodes:
        if n.legacyResourceId in seen:
            left_out["duplicate_in_read"] += 1    # the first copy is the order, as in translate()
            continue
        seen.add(n.legacyResourceId)
        if n.test:
            left_out["test_order"] += 1
            continue
        try:
            record = _record(n, without_amount)
        except (ValidationError, ValueError):
            left_out["schema_refused"] += 1       # one order the record cannot hold never fails the whole read
            continue
        records.append(record)
        by_status[record.status.value] += 1
    counts = {
        "orders_recorded": len(records),
        "by_status": dict(sorted(by_status.items())),
        "counted_without_exact_amount": dict(sorted(without_amount.items())),
        "left_out": dict(sorted(left_out.items())),
    }
    return records, counts


def complete_from(read) -> datetime:
    """The earliest instant from which the read holds every order: the requested window start, or, when the read
    stopped at a limit, the oldest order it did read (older orders exist but were not read). Never before the window
    start (gremlin sync_probe: an order dated outside the requested window, e.g. 2020 or year 1, said nothing about
    which window days were read in full, and moved the read's start out of every bound)."""
    if read.truncated_by and read.orders:
        return max(read.window_start, min(n.createdAt for n in read.orders))
    return read.window_start


def revenue_facts(records: list[RevenueOrder], *, as_of: datetime, complete_from: datetime, registered: str | None,
                  truncated_by: str | None) -> dict:
    """The coverage note's ``revenue`` facts plus ``covered`` and ``why`` for the check's agent entry. LM-2: a read
    that lets the check judge no store day (too few complete days, or a median day below every rule's order
    minimum) is NOT covered, with the reason, so its silence is never shown as a clean result."""
    tz = timezone_facts(registered)
    facts = {**tz, "complete_from": complete_from.isoformat()}
    if registered == MALFORMED_TIMEZONE:
        return {**facts, "covered": False, "days_judged": 0, "reason_not_judged": "timezone_malformed",
                "why": "the registered store time zone is not a well-formed IANA time zone name, so store days "
                       "cannot be drawn; fix the registration's store_timezone"}
    if not tz["timezone_resolved"]:
        return {**facts, "covered": False, "days_judged": 0, "reason_not_judged": "timezone_unresolved",
                "why": "the registered store time zone is not in this service's time zone database, so store days "
                       "cannot be drawn; fix the registration's store_timezone"}
    judged = judgement_facts(records, as_of=as_of, complete_from=complete_from, store_timezone=tz["store_timezone"])
    facts.update(judged)
    reason = judged["reason_not_judged"]
    if reason is None:
        return {**facts, "covered": True, "why": COVERAGE_WHY}
    if reason == "too_few_complete_days":
        stop = f" (the read stopped at the {truncated_by.replace('_', ' ')} limit)" if truncated_by else ""
        why = (f"only {judged['complete_days']} complete store days were read{stop}; a day is judged only after "
               f"{judged['min_history_days']} days of history, so no day was judged")
    else:
        why = (f"no store day had a baseline busy enough to judge (at least {judged['min_median_orders']} counted "
               f"orders on a median day; this store's median day over the read: {judged['median_orders_per_day']}), "
               f"so no day was judged")
    return {**facts, "covered": False, "why": why}


def unusable_facts(*, registered: str | None, error: str) -> dict:
    """The coverage facts when the revenue records or their facts could not be built at all (gremlin sync_probe: an
    optional check never takes the other checks' snapshot away). ``error`` is a closed name (an exception class);
    the check is NOT COVERED with the reason and the snapshot carries no revenue records."""
    return {**timezone_facts(registered), "covered": False, "days_judged": 0,
            "reason_not_judged": "revenue_records_unusable", "error": error,
            "why": "the revenue records of this read could not be built, so no store day was judged; the other "
                   "checks of this read are unaffected"}


def timezone_facts(registered: str | None) -> dict:
    """The store's time zone for day boundaries: the connection's registered ``store_timezone``, else UTC. A name the
    tz database here cannot resolve is reported, and the check is then not run (no silent fallback to UTC)."""
    name = registered or DEFAULT_TIMEZONE
    return {"store_timezone": name, "timezone_source": "registration" if registered else "default_utc",
            "timezone_resolved": resolve_timezone(name) is not None}
