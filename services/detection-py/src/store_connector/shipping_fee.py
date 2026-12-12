"""Shopify orders read with the shipping-fee query -> shipping-fee records (Lane N, docs/rr/shipping-and-fee-leaks.md).

Inputs: ``shopify_models.OrderNodeShipFee`` (today's order fields plus ``presentmentCurrencyCode``, ``totalPriceSet``
in both currencies and up to five ``shippingLines``). Nothing about a person is read or kept (ADR 0020 S11).

Every order read is kept, whatever its status, so the counts say what the check saw. The store sync passes only its
order view (store_connector.order_view): identical copies collapsed, and an order whose copies disagree left out with
``order_copies_conflict`` (no figure from either copy; the sync adds both counts). Left out here, and counted: test
orders, a second copy of an order already read (only when called with raw repeats), orders with money the connector cannot read exactly (not USD in the
shop currency, over-precise, or line totals beyond the money range), and records the schema refuses. An order with
more line items or shipping lines than one page holds is kept with that part marked incomplete (and empty). Kept but
not scored, and counted under ``not_checked`` with the reason: ``PARTIALLY_PAID`` orders (amount received not read).
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal

from pydantic import ValidationError

from zbm_schema.money import MAX_MONEY, money_context
from zbm_schema.shipping_fee import (
    RATE_CODE_MAX_CHARS,
    OrderFinancialStatus,
    ShipFeeOrderRecord,
    ShippingCharge,
    ShippingFeeRules,
)

from . import shopify_models as m
from .translate import _usd

AGENT_ID = "shipping-fee-leaks-v1"
RULE_WHY = {
    "ship_below_floor": "shipping lines' rate codes and prices against the rate floors set for this client",
    "free_ship_threshold": "orders just over the free-shipping threshold set for this client, then partly refunded",
    "fx_below_reference": "foreign-currency order totals against the reference rates set for this client",
}
NOT_CHECKED = ("card-processing fees by gateway are not checked: transaction fees are not read (PROPOSED, field scope "
               "unverified)")
ZERO = Decimal("0.00")
NOT_CHECKED_PARTIALLY_PAID = "partially_paid_amount_received_not_read"


class _LeftOut(Exception):
    """An order this translation cannot represent exactly; the reason is counted."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _money(money: m.MoneyV2) -> Decimal:
    value = _usd(money)
    if value is None:
        raise _LeftOut("money_format_or_currency")
    return value


def _line_totals(n: m.OrderNodeShipFee) -> dict:
    """Item value, recorded line discounts, kept value and units, or all zero when the lines are incomplete."""
    if n.lineItems.pageInfo.hasNextPage:
        return {"lines_complete": False, "item_value_usd": ZERO, "line_discounts_usd": ZERO,
                "kept_item_value_usd": ZERO, "units_ordered": 0, "units_kept": 0}
    item = discounts = kept = ZERO
    ordered = current = 0
    with money_context():
        for li in n.lineItems.nodes:
            price = _money(li.originalUnitPriceSet.shopMoney)
            item += price * li.quantity
            kept += price * li.currentQuantity
            discounts += sum((_money(a.allocatedAmountSet.shopMoney) for a in li.discountAllocations), ZERO)
            ordered += li.quantity
            current += li.currentQuantity
    if max(item, discounts, kept) > MAX_MONEY:
        raise _LeftOut("money_out_of_range")
    return {"lines_complete": True, "item_value_usd": item, "line_discounts_usd": discounts,
            "kept_item_value_usd": kept, "units_ordered": ordered, "units_kept": current}


def _shipping(n: m.OrderNodeShipFee) -> tuple[bool, list[ShippingCharge]]:
    if n.shippingLines.pageInfo.hasNextPage:
        return False, []
    out = []
    for s in n.shippingLines.nodes:
        code = s.code if s.code and len(s.code) <= RATE_CODE_MAX_CHARS and s.code.isprintable() else ""
        out.append(ShippingCharge(code=code, original_usd=_money(s.originalPriceSet.shopMoney),
                                  charged_usd=_money(s.discountedPriceSet.shopMoney)))
    return True, out


def _record(n: m.OrderNodeShipFee) -> ShipFeeOrderRecord:
    if n.currencyCode != "USD":
        raise _LeftOut("money_format_or_currency")
    total = n.totalPriceSet
    presentment = total.presentmentMoney
    if presentment.currencyCode != n.presentmentCurrencyCode or presentment.amount.startswith("-"):
        raise _LeftOut("money_format_or_currency")
    try:
        shipping_complete, shipping_lines = _shipping(n)
        return ShipFeeOrderRecord(
            order_id=f"shopify-order-{n.legacyResourceId}", placed_at=n.createdAt,
            financial_status=OrderFinancialStatus((n.displayFinancialStatus or "unknown").lower()),
            cancelled=n.cancelledAt is not None, edited=n.edited, refunded_usd=_money(n.totalRefundedSet.shopMoney),
            **_line_totals(n), shipping_complete=shipping_complete, shipping_lines=shipping_lines,
            presentment_currency=n.presentmentCurrencyCode, total_shop_usd=_money(total.shopMoney),
            total_presentment=total.presentmentMoney.amount)
    except (ValidationError, ValueError):
        raise _LeftOut("schema_refused") from None


def _not_checked(records: list[ShipFeeOrderRecord]) -> dict[str, int]:
    """Orders kept in the snapshot that no rule scores, by reason. ``PARTIALLY_PAID``: the amount received is not a
    field the query reads, so the money that moved is unknown (adding it is a PROPOSED query change, not made)."""
    n = sum(1 for r in records if r.financial_status is OrderFinancialStatus.PARTIALLY_PAID)
    return {NOT_CHECKED_PARTIALLY_PAID: n} if n else {}


def translate_shipping_fee(nodes: list) -> tuple[list[ShipFeeOrderRecord], dict]:
    """(one record per order read, aggregate counts). The store sync passes the order view, so each id comes once and
    no conflicted order reaches here (docs/rr/contracts/order-identity.md); called directly with raw repeats, the first
    copy of an id is kept and the rest counted ``duplicate_in_read``. ``nodes`` must be ``OrderNodeShipFee`` (the
    shipping-fee query's answer); any other node is a programming error."""
    records: list[ShipFeeOrderRecord] = []
    left_out: Counter = Counter()
    seen: set[str] = set()
    for n in nodes:
        if not isinstance(n, m.OrderNodeShipFee):
            raise TypeError("translate_shipping_fee needs the shipping-fee query's order nodes")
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
        "orders_with_shipping": sum(1 for r in records if r.shipping_lines),
        "orders_foreign_currency": sum(1 for r in records if r.presentment_currency != "USD"),
        "orders_lines_incomplete": sum(1 for r in records if not r.lines_complete),
        "orders_shipping_incomplete": sum(1 for r in records if not r.shipping_complete),
        "left_out": dict(sorted(left_out.items())),
        # Read, kept, and never scored: no figure could be bounded by the money that moved (agents.shipping_fee_leaks).
        "not_checked": _not_checked(records),
    }
    return records, counts


def coverage_entry(rules: ShippingFeeRules) -> dict:
    """The coverage note's row for this check. The service reads shipping-fee records only for a client with at least
    one rule configured; rules with none are a caller error."""
    ran = rules.configured()
    if not ran:
        raise ValueError("no shipping-fee rule is configured: the check is not run for this client")
    return {"covered": True, "why": "; ".join(RULE_WHY[r] for r in ran) + "; " + NOT_CHECKED}
