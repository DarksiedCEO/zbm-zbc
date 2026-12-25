"""Shopify orders -> discount-code use records for the coupon-leak check (docs/rr/coupon-leaks.md).

Reads only fields ``ORDERS_QUERY`` already fetches (ADR 0020 section 4); asks Shopify for nothing new. Runs only when
the service's coupon-check switch is on (``RR_STORE_COUPON_CHECKS_ENABLED=1``, default off).

Kept per (order, code): the order id, its created time, the code text, and the discount Shopify recorded for the
code when it is the order's only discount on an order ``translate`` analyses (exact attribution, H-1). Nothing about
a person is read or kept.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal

from pydantic import ValidationError

from zbm_schema import Order
from zbm_schema.coupons import CouponUse, code_key
from zbm_schema.money import money_context, quantize_money
from zbm_schema.money_moved import capped, no_figure_reason

from . import shopify_models as m

AGENT_ID = "coupon-leaks-v1"
# A code was accepted at checkout on an order in one of these states (a later refund does not undo the redemption).
USE_STATUSES = frozenset({"PAID", "PARTIALLY_PAID", "PARTIALLY_REFUNDED", "REFUNDED", "AUTHORIZED", "PENDING"})
# One detect request holds at most this many records (api.MAX_BATCH_ITEMS). A history cut to fit would invent
# surges, so a read with more uses sends none and the check is listed NOT COVERED.
MAX_USES_PER_REQUEST = 1000
COVERAGE_WHY = ("discount codes on orders, with each order's date, are read from the store; a code's usage limit and "
                "end date are on the discount itself and are not read")
COVERAGE_WHY_OVER_CAP = (f"the read holds more discount-code uses than one check request takes "
                         f"({MAX_USES_PER_REQUEST}); a cut history could invent a surge, so no code was checked")


def _sole_code_amounts(orders: list[Order]) -> dict[str, tuple[str, Decimal]]:
    """{order id: (code, USD)} for analysed orders whose only discount is one code with a positive amount: what the
    store recorded for it, at most what the customer paid for the items (zbm_schema/money_moved.py). An order whose
    payment did not fully arrive has none; its use of the code still counts."""
    out: dict[str, tuple[str, Decimal]] = {}
    for o in orders:
        if len(o.discounts) != 1 or o.discounts[0].recorded_usd is None or no_figure_reason(o.status) is not None:
            continue
        recorded = o.discounts[0].recorded_usd
        with money_context():
            paid = quantize_money(max(o.subtotal_usd - recorded, Decimal(0)))
        amount = capped(recorded, paid)
        if amount > 0:
            out[o.order_id] = (o.discounts[0].code, amount)
    return out


def _skip_reason(n: m.OrderNode) -> str | None:
    """Why this order's codes are not counted as uses, or None."""
    if n.test:
        return "test_order"
    if n.cancelledAt is not None:
        return "cancelled"
    if n.displayFinancialStatus not in USE_STATUSES:
        return f"financial_status_{(n.displayFinancialStatus or 'unknown').lower()}"
    if n.discountApplications.pageInfo.hasNextPage:
        return "discount_applications_over_cap"
    return None


def translate_coupon_uses(nodes: list, orders: list[Order]) -> tuple[list[CouponUse], dict]:
    """(records, aggregate counts). ``orders`` is ``translate(nodes)[0]``: the orders whose per-code amounts are
    exact. The first copy of an order read twice decides; a code the schema cannot hold is counted, never cut."""
    sole = _sole_code_amounts(orders)
    records: list[CouponUse] = []
    left_out: Counter = Counter()
    seen: set[str] = set()
    orders_with_codes = 0
    for n in nodes:
        oid = f"shopify-order-{n.legacyResourceId}"
        if oid in seen:
            left_out["duplicate_in_read"] += 1
            continue
        seen.add(oid)
        codes = [app.code for app in n.discountApplications.nodes if app.typename == "DiscountCodeApplication"]
        if not codes:
            continue
        reason = _skip_reason(n)
        if reason:
            left_out[reason] += 1
            continue
        orders_with_codes += 1
        for code in codes:
            if not code or len(code) > 64 or not code.isprintable():
                left_out["discount_code_format"] += 1
                continue
            known = sole.get(oid)
            amount = known[1] if known is not None and known[0] == code else None
            try:
                records.append(CouponUse(order_id=oid, placed_at=n.createdAt, code=code,
                                         sole_code_discount_usd=amount))
            except (ValidationError, ValueError):
                left_out["schema_refused"] += 1
    counts = {
        "orders_with_codes": orders_with_codes,
        "uses": len(records),
        "codes": len({code_key(r.code) for r in records}),
        "uses_with_exact_amount": sum(1 for r in records if r.sole_code_discount_usd is not None),
        "left_out": dict(sorted(left_out.items())),
        "over_request_cap": len(records) > MAX_USES_PER_REQUEST,
    }
    return records, counts
