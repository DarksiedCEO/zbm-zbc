"""Shopify orders -> the platform-agnostic ``zbm_schema.Order`` (ADR 0001 decision 5; ADR 0020 section 6).

Minimisation (Shopify protected customer data, ADR 0020 S11): the connector never asks for a customer, a name, an
email, a phone number, an address, a note or an IP, so none can be stored. Every order gets the same
``customer_id`` (``CUSTOMER_NOT_COLLECTED``): the agents that read this data never need to link orders to a person.
What is kept per order: its Shopify numeric id (as ``shopify-order-<id>``), created time, financial status, line
items (SKU, unit price, quantity) and discount codes with their values and the amount Shopify recorded for each —
the inputs of the discount-misuse agent.

Conservative by rule: an order whose discounts the agent's model would misstate is EXCLUDED and counted, never
reshaped into something the store did not record. Excluded: test and cancelled orders; orders not paid; orders with
more line items or discount applications than one page holds; codes on shipping, codes on selected items only
(ENTITLED/EXPLICIT), fixed-amount codes applied to each item (EACH), zero-value codes; non-USD money; codes the schema
cannot hold.

H-1 (final go-live AEGIS, Oct 25 2026). Each code's dollar amount is what Shopify RECORDED for it (the sum of the
line items' ``discountAllocations`` that point at the code's discount application ``index``), never a
recomputation from the code's nominal value. Shopify's allocations include amounts on refunded and removed units,
and an automatic, manual or script discount changes what each code was applied to, so no exact per-code attribution
exists for: an order with any non-code discount application (``non_code_discount_present``), a partially refunded
order (``partially_refunded``), an order with any refund recorded (``refund_recorded``), an order whose line
quantities were reduced by a refund or an edit (``line_items_refunded_or_removed``), an edited order
(``order_edited``: ``discountApplications`` omits order-edit discounts), and an order whose line allocations do not
add up to Shopify's ``totalDiscountsSet`` (``discount_total_mismatch``). Those orders are excluded and
counted; the report lists them as left out.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Optional

from pydantic import ValidationError

from zbm_schema import DiscountApplication, Order, OrderLineItem
from zbm_schema.money import parse_decimal_amount, sum_money, to_cents

from . import shopify_models as m

CUSTOMER_NOT_COLLECTED = "not-collected"
SOURCE_PLATFORM = "shopify"
# PARTIALLY_REFUNDED is not analysed (H-1): the refunded units' discounts are still in the recorded allocations.
ANALYSED_STATUSES = frozenset({"PAID", "PARTIALLY_PAID"})

# Which Revenue Recovery agents this data source feeds, and why the others get nothing from it. A report must
# never present "no finding" from an agent that had no data as a clean result.
AGENT_COVERAGE = {
    "discount-misuse-v1": (True, "orders with their discount codes are read from the store"),
    "affiliate-coupon-extension-v1": (False, "affiliate clicks and commission rates are not in Shopify order data; "
                                             "no affiliate source is connected"),
    "abandoned-cart-coverage-v1": (False, "abandoned checkouts are not read: they hold customer contact details, "
                                          "and whether a recovery message was sent is not in the order data"),
    "renewal-never-triggered-v1": (False, "subscription contracts are not read"),
    "server-side-attribution-v1": (False, "no server-side tracking source is connected"),
    "cross-channel-attribution-v1": (False, "no marketing-touchpoint source is connected"),
    "platform-integration-v1": (False, "no platform-connection status source is connected"),
    "contract-pricing-term-drift-v1": (False, "no contract or invoice source is connected"),
}


def _usd(money: m.MoneyV2) -> Optional[Decimal]:
    """The amount as an exact cent Decimal, or None for non-USD, negative, more than two decimals or malformed
    (money lane, Dec 11 2026: exact text parsing, never float, independent of the ambient Decimal context)."""
    try:
        return parse_decimal_amount(money.amount, money.currencyCode)
    except ValueError:
        return None


def _discount(app: m.DiscountApplicationNode) -> tuple[Optional[DiscountApplication], Optional[str]]:
    """(the code, None) or (None, the exclusion reason for the whole order)."""
    if app.targetType != "LINE_ITEM":
        return None, "shipping_discount_code_not_modelled"
    if app.targetSelection != "ALL":
        return None, "targeted_discount_code_not_modelled"
    code = app.code or ""
    if not 1 <= len(code) <= 64 or not code.isprintable():
        return None, "discount_code_format"
    if isinstance(app.value, m.PercentValue):
        if app.value.percentage <= 0:
            return None, "zero_value_code"
        return DiscountApplication(code=code, percent_off=app.value.percentage), None
    if app.allocationMethod == "EACH":
        return None, "per_item_fixed_discount_not_modelled"
    amount = _usd(m.MoneyV2(amount=app.value.amount, currencyCode=app.value.currencyCode))
    if amount is None:
        return None, "money_format_or_currency"
    if amount <= 0:
        return None, "zero_value_code"
    return DiscountApplication(code=code, amount_off_usd=amount), None


def _recorded_by_index(n: m.OrderNode) -> tuple[Optional[dict], Optional[str]]:
    """({application index: the USD amount Shopify recorded for it on this order}, None) or (None, the exclusion
    reason). Every line's allocations count, including lines dropped as zero-value."""
    known = {app.index for app in n.discountApplications.nodes}
    if len(known) != len(n.discountApplications.nodes):
        return None, "discount_allocation_unmatched"
    total = _usd(n.totalDiscountsSet.shopMoney) if n.totalDiscountsSet is not None else None
    if total is None:
        return None, "money_format_or_currency"
    by_index: dict = {}
    for li in n.lineItems.nodes:
        for al in li.discountAllocations:
            idx = al.discountApplication.index
            if idx not in known:
                return None, "discount_allocation_unmatched"
            amount = _usd(al.allocatedAmountSet.shopMoney)
            if amount is None:
                return None, "money_format_or_currency"
            try:
                by_index[idx] = sum_money((by_index.get(idx, Decimal("0.00")), amount))
            except ValueError:  # the running sum left the money bound (< 10^15 dollars)
                return None, "money_format_or_currency"
    # L-B: every discount on the order must be accounted for by the allocations read; a discount the list omits
    # (an order-edit discount) or an allocation that inflates a code would make the sums differ. Compared in
    # unbounded integer cents (money lane r2, gremlin C2): a total past the money bound is simply a mismatch for
    # this one order, never an error that fails the whole store read.
    if sum(to_cents(v) for v in by_index.values()) != to_cents(total):
        return None, "discount_total_mismatch"
    return by_index, None


def _order(n: m.OrderNode, oid: str, methods_refused: bool = False) -> tuple[Optional[Order], Optional[str], int]:
    """(the Order, None, zero-value lines dropped) or (None, the exclusion reason, zero-value lines dropped)."""
    zero_lines = 0
    lines: list[OrderLineItem] = []
    for li in n.lineItems.nodes:
        price = _usd(li.originalUnitPriceSet.shopMoney)
        if price is None:
            return None, "money_format_or_currency", zero_lines
        if price <= 0 or li.quantity <= 0:
            zero_lines += 1
            continue
        sku = li.sku if li.sku and len(li.sku) <= 64 and li.sku.isprintable() else ""
        lines.append(OrderLineItem(sku=sku, unit_price_usd=price, quantity=li.quantity))
    recorded, reason = _recorded_by_index(n)
    if reason:
        return None, reason, zero_lines
    discounts: list[DiscountApplication] = []
    for app in n.discountApplications.nodes:
        d, why = _discount(app)
        if why:
            return None, why, zero_lines
        discounts.append(d.model_copy(update={"recorded_usd": recorded.get(app.index, Decimal("0.00"))}))
    # Integer cents: exact for any size, whatever the ambient Decimal context.
    subtotal_cents = sum(to_cents(li.unit_price_usd) * li.quantity for li in lines)
    if sum(to_cents(d.recorded_usd) for d in discounts) > subtotal_cents:
        return None, "recorded_discount_exceeds_subtotal", zero_lines
    try:
        return Order(order_id=oid, customer_id=CUSTOMER_NOT_COLLECTED, placed_at=n.createdAt,
                     status=payment_state(n, methods_refused), line_items=lines, discounts=discounts,
                     affiliate=None, source_platform=SOURCE_PLATFORM, recovery_attempted=False), None, zero_lines
    except (ValidationError, ValueError):
        return None, "schema_refused", zero_lines


# What Order.paymentGatewayNames says when the customer paid, in part at least, with value the shop had given him. From
# memory (notes/rr-int8/VERIFY-AT-SANDBOX.md); a shop can give a manual payment method any name.
STORED_VALUE = frozenset({"gift_card", "shopify_store_credit", "store_credit"})
STORED_VALUE_STATUS = "paid_with_stored_value"
NOT_TOLD_STATUS = "payment_method_not_read"


def payment_state(n: m.OrderNode, methods_refused: bool = False) -> Optional[str]:
    """The payment state as the checks get it. A paid order with a gift card or store credit among its payments is
    ``paid_with_stored_value``: no state that may have a dollar figure (zbm_schema/money_moved.py), because we cannot
    tell how much of it was money (L19). ``methods_refused``: the read asked how orders were paid and Shopify did not
    say, so no paid order may have a figure."""
    names = {"_".join(g.casefold().replace("-", " ").replace("_", " ").split())
             for g in getattr(n, "paymentGatewayNames", ())}
    if n.displayFinancialStatus is None:
        return None
    status = n.displayFinancialStatus.lower()
    if status == "paid" and methods_refused:
        return NOT_TOLD_STATUS
    return STORED_VALUE_STATUS if status == "paid" and names & STORED_VALUE else status


def _gift_card(n: m.OrderNode) -> Optional[str]:
    """Why codes used together cannot be judged on this order, or None. Codes do not count for a gift card, but its
    price is in the sum a code alone is worked out on, so a real stack looks like no more than one code (L14)."""
    if len(n.discountApplications.nodes) < 2:
        return None
    flags = [getattr(li, "isGiftCard", None) for li in n.lineItems.nodes]
    return "gift_card_line" if True in flags else "gift_card_flag_not_read" if None in flags else None


def translate(nodes: list, *, gift_cards: bool = False, methods_refused: bool = False) -> tuple[list[Order], dict]:
    """(orders the agents can read, aggregate counts). Nothing per-order is kept beyond the Order itself.
    ``gift_cards``: the read asked which lines are gift cards; an order with two or more codes and such a line, or a
    line Shopify did not say it of, is left out. ``methods_refused``: payment_state. Both off, the result is main's."""
    orders: list[Order] = []
    excluded: Counter = Counter()
    zero_lines = non_code_discounts = 0
    seen: set = set()
    for n in nodes:
        oid = f"shopify-order-{n.legacyResourceId}"
        if oid in seen:
            excluded["duplicate_in_read"] += 1
            continue
        seen.add(oid)
        if n.test:
            excluded["test_order"] += 1
            continue
        if n.cancelledAt is not None:
            excluded["cancelled"] += 1
            continue
        if n.currencyCode != "USD":
            excluded["money_format_or_currency"] += 1
            continue
        if n.displayFinancialStatus == "PARTIALLY_REFUNDED":
            excluded["partially_refunded"] += 1
            continue
        if n.displayFinancialStatus not in ANALYSED_STATUSES:
            excluded[f"financial_status_{(n.displayFinancialStatus or 'unknown').lower()}"] += 1
            continue
        refunded = _usd(n.totalRefundedSet.shopMoney)
        if refunded is None:
            excluded["money_format_or_currency"] += 1
            continue
        if refunded > 0:
            excluded["refund_recorded"] += 1
            continue
        if n.lineItems.pageInfo.hasNextPage:
            excluded["line_items_over_cap"] += 1
            continue
        if n.discountApplications.pageInfo.hasNextPage:
            excluded["discount_applications_over_cap"] += 1
            continue
        if n.edited:
            excluded["order_edited"] += 1
            continue
        if any(li.currentQuantity != li.quantity for li in n.lineItems.nodes):
            excluded["line_items_refunded_or_removed"] += 1
            continue
        non_code = sum(1 for app in n.discountApplications.nodes if app.typename != "DiscountCodeApplication")
        if non_code:
            non_code_discounts += non_code
            excluded["non_code_discount_present"] += 1
            continue
        if gift_cards and (reason := _gift_card(n)):
            excluded[reason] += 1
            continue
        # One order's money is translated on its own: whatever it holds, a refusal excludes THAT order under a
        # disclosed reason and every other order in the read is still analysed (money lane r2, gremlin C2).
        try:
            o, reason, dropped = _order(n, oid, methods_refused)
        except (ValidationError, ValueError):
            excluded["schema_refused"] += 1
            continue
        zero_lines += dropped
        if reason:
            excluded[reason] += 1
            continue
        orders.append(o)
    counts = {
        "orders_read": len(nodes),
        "orders_analysed": len(orders),
        "orders_excluded": dict(sorted(excluded.items())),
        "orders_with_two_or_more_codes": sum(1 for o in orders if len(o.discounts) > 1),
        "line_items_dropped_zero_value": zero_lines,
        # Non-code discount applications seen on orders excluded as non_code_discount_present.
        "non_code_discounts_left_out": non_code_discounts,
    }
    return orders, counts


def agent_coverage() -> dict:
    return {a: {"covered": c, "why": why} for a, (c, why) in AGENT_COVERAGE.items()}
