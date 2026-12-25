"""The ONE composed Shopify orders query (Andre's decision, Dec 9 2026; contract: docs/rr/contracts/orders-query.md).

Every lane that needs more order fields than main's ``ORDERS_QUERY`` (Lanes N, O, R, S and J) declares them here as a
FIELD GROUP. ``compose(groups)`` builds the query from the set of groups whose switches are on:

  - the text is main's ``ORDERS_QUERY`` with each enabled selection spliced in after its anchor. The anchors are found
    in main's text, and the selections are placed in the one fixed order of ``SELECTIONS``, so the result depends
    only on WHICH groups are on: never on the order they were given in, or on repeats;
  - no group on: the text IS main's ``ORDERS_QUERY``, byte for byte;
  - a selection that a wider selection of the same field covers is left out when the wider one is on (Lane J's
    ``totalPriceSet { shopMoney }`` inside Lane N's ``totalPriceSet { shopMoney presentmentMoney }``), so no field is
    asked for twice;
  - only the ``customer_id`` group names the customer, and only as ``customer { id }`` (day brief Dec 11).

The queries stay constants of our own: nothing a client or caller supplies is ever put into the text (the page size,
cursor and date filter are GraphQL variables). Field names marked in ``OPEN_ITEMS`` are UNVERIFIED against Shopify's
docs; a name Shopify refuses fails closed (the lane is NOT COVERED or the read fails), never a figure from a guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from types import MappingProxyType
from typing import AbstractSet

# ---- main's query (moved here unchanged from shopify_models; tests pin its SHA-256 at 87e98a58) -------------------
# Page sizes: ORDERS_PAGE_SIZE is the starting size and is halved (down to 1) when Shopify refuses the requested
# cost (S6: a single query may not exceed 1,000 points). The nested caps are the schema's own per-order limits
# (zbm_schema.limits): an order with more line items or discount applications than these is excluded, never cut.
ORDERS_PAGE_SIZE = 10
LINE_ITEMS_PER_ORDER = 50
DISCOUNT_APPLICATIONS_PER_ORDER = 10

ORDERS_QUERY = (
    "query RrOrders($first: Int!, $after: String, $q: String!) { "
    "orders(first: $first, after: $after, query: $q, sortKey: CREATED_AT, reverse: true) { "
    "pageInfo { hasNextPage endCursor } "
    "nodes { legacyResourceId createdAt cancelledAt test currencyCode displayFinancialStatus "
    "edited totalRefundedSet { shopMoney { amount currencyCode } } "
    "totalDiscountsSet { shopMoney { amount currencyCode } } "
    f"discountApplications(first: {DISCOUNT_APPLICATIONS_PER_ORDER}) {{ pageInfo {{ hasNextPage }} "
    "nodes { __typename index allocationMethod targetSelection targetType "
    "value { __typename ... on MoneyV2 { amount currencyCode } ... on PricingPercentageValue { percentage } } "
    "... on DiscountCodeApplication { code } } } "
    f"lineItems(first: {LINE_ITEMS_PER_ORDER}) {{ pageInfo {{ hasNextPage }} "
    "nodes { sku quantity currentQuantity originalUnitPriceSet { shopMoney { amount currencyCode } } "
    "discountAllocations { allocatedAmountSet { shopMoney { amount currencyCode } } "
    "discountApplication { index } } } } } } }"
)

SHIPPING_LINES_PER_ORDER = 5            # Lane N
REFUNDS_PER_ORDER = 5                   # Lane J (declared from its head d8dbb47; not wired on this base)
REFUND_LINES_PER_REFUND = 25
ORDER_ADJUSTMENTS_PER_REFUND = 10

_MONEY = "{ shopMoney { amount currencyCode } }"

# ---- group names (sorted; the switch that turns each on is in GROUPS) ---------------------------------------------
CUSTOMER_ID = "customer_id"
LINE_GIFT_CARD = "line_gift_card"
LINE_VARIANT = "line_variant"
ORDER_CHANGED = "order_changed"
ORDER_GATEWAYS = "order_gateways"
REFUNDS = "refunds"
SHIPPING_FEE = "shipping_fee"
# What the client's audit needs beyond main's fields (red team: L7, L14, L8, L19). Each may be refused on its own.
AUDIT_GROUPS = (LINE_VARIANT, LINE_GIFT_CARD, ORDER_CHANGED, ORDER_GATEWAYS)


@dataclass(frozen=True)
class Anchor:
    """A place in main's text: selections go right after ``needle[:offset]``, where ``needle`` occurs exactly once."""
    needle: str
    offset: int


@dataclass(frozen=True)
class Selection:
    key: str
    anchor: str              # a key of ANCHORS
    level: str               # "order" (an Order field) or "line" (a LineItem field)
    field: str               # the top-level field name the selection adds at that level
    text: str                # the exact text spliced in, ending in one space
    open_items: tuple        # keys of OPEN_ITEMS: why the name is not checked against Shopify's docs yet
    subsumed_by: str = ""    # the key of a wider selection of the same field that makes this one redundant


@dataclass(frozen=True)
class FieldGroup:
    name: str
    lane: str
    switches: tuple          # every lane's switch names for this group (contract table); one lane's set turns it on
                             # (customer_id: Lane I's two, or, once Lane J is merged, Lane J's two). Metadata only.
    selections: tuple        # keys of SELECTIONS
    wired: bool              # sent by shopify_client on this branch (False: declared for a lane not merged here)
    soft: bool               # a refusal of this group drops the group and re-asks the page (else the read fails)


# The registry is READ-ONLY in-process (round 2, rt-counterfeit C1): every mapping below (and _ANCHOR_AT) is a
# MappingProxyType; members are str, int or frozen dataclasses of str/int/bool/tuple. A write raises TypeError.
ANCHORS = MappingProxyType({
    "order_head": Anchor("nodes { legacyResourceId createdAt ", len("nodes { legacyResourceId createdAt ")),
    "after_financial_status": Anchor("displayFinancialStatus ", len("displayFinancialStatus ")),
    "line_head": Anchor("nodes { sku quantity ", len("nodes { ")),
})

OPEN_ITEMS = MappingProxyType({
    "OQ-N": "Lane N field names and read_orders coverage: presentmentCurrencyCode, totalPriceSet.presentmentMoney, "
            "shippingLines(first:) { code originalPriceSet discountedPriceSet } (docs/adr/0020-amendment-draft-"
            "shipping-fee-fields.md: unverified, needs a docs check)",
    "D1": "Order.refunds(first: Int): a plain list taking first (Lane J amendment)",
    "D2": "Order.totalPriceSet: name and meaning (Lane J amendment; Lane N reads it too)",
    "D3": "Refund.refundLineItems(first:) and RefundLineItem.subtotalSet (Lane J amendment)",
    "D4": "RefundLineItem.lineItem { id } and LineItem.id, gid format (Lane J amendment)",
    "D5": "scope / protected-data level of Order.refunds and RefundLineItem (Lane J amendment)",
    "D6": "query cost of refunds x refundLineItems per order (Lane J amendment)",
    "D8": "where a kept restocking fee / refund discrepancy is recorded (Lane J RQ-4)",
    "D9": "Refund.orderAdjustments(first:) and OrderAdjustment.amountSet (Lane J RQ-4)",
    "D10": "whether OrderAdjustment.amountSet includes tax (Lane J RQ-4)",
    "D11": "Order.customer { id }: name, nullability, gid format (Lanes I and J)",
    "D12": "scope and protected customer data level for Order.customer.id (Lanes I and J)",
    "D13": "whether a merged or deleted customer keeps the same id across orders (Lanes I and J)",
    "D14": "query cost of orderAdjustments(first: 10) and customer { id } per order (Lane J)",
    "D15": "Order.updatedAt: name, and that it moves on a payment, a refund and an edit (from memory)",
    "D16": "LineItem.variant { legacyResourceId }: name, null for a deleted or custom item, whether it needs "
           "read_products (from memory)",
    "D17": "LineItem.isGiftCard: name (from memory)",
    "D18": "Order.paymentGatewayNames: a non-null list of names (Shopify's docs, read by the coordinator Dec 24 2026); "
           "which names a gift card and store credit have there is from memory",
    "OQ-COST": "Shopify's per-field requested-cost rule (only the 1,000-point single-query cap, ADR 0020 S6, is "
               "checked); the contract's cost table is an estimate by tests/_gql_cost.py",
    "OQ-COST-DA": "the estimator counts the unbounded LineItem.discountAllocations list (no first:) as ONE object; "
                  "this assumption is load-bearing (at 5+ objects main's own query is estimated over 1,000 points at "
                  "one order per page, rt-siphon): needs a real Cost-Debug run against a development store",
})

# The ONE order of every selection. compose() places selections in this order, whatever order groups arrive in.
_SELECTION_LIST = (
    Selection("order_changed.updatedAt", "order_head", "order", "updatedAt", "updatedAt ", ("D15",)),
    Selection("order_gateways.paymentGatewayNames", "order_head", "order", "paymentGatewayNames",
              "paymentGatewayNames ", ("D18",)),
    Selection("shipping_fee.presentmentCurrencyCode", "order_head", "order", "presentmentCurrencyCode",
              "presentmentCurrencyCode ", ("OQ-N",)),
    Selection("shipping_fee.totalPriceSet", "order_head", "order", "totalPriceSet",
              "totalPriceSet { shopMoney { amount currencyCode } presentmentMoney { amount currencyCode } } ",
              ("OQ-N", "D2")),
    Selection("refunds.totalPriceSet", "order_head", "order", "totalPriceSet", f"totalPriceSet {_MONEY} ",
              ("D2",), subsumed_by="shipping_fee.totalPriceSet"),
    Selection("shipping_fee.shippingLines", "order_head", "order", "shippingLines",
              f"shippingLines(first: {SHIPPING_LINES_PER_ORDER}) {{ pageInfo {{ hasNextPage }} "
              f"nodes {{ code originalPriceSet {_MONEY} discountedPriceSet {_MONEY} }} }} ", ("OQ-N",)),
    Selection("refunds.refunds", "order_head", "order", "refunds",
              f"refunds(first: {REFUNDS_PER_ORDER}) {{ "
              f"refundLineItems(first: {REFUND_LINES_PER_REFUND}) {{ pageInfo {{ hasNextPage }} "
              f"nodes {{ lineItem {{ id }} subtotalSet {_MONEY} }} }} "
              f"orderAdjustments(first: {ORDER_ADJUSTMENTS_PER_REFUND}) {{ pageInfo {{ hasNextPage }} "
              f"nodes {{ amountSet {_MONEY} }} }} }} ",
              ("D1", "D3", "D4", "D5", "D6", "D8", "D9", "D10", "D14")),
    Selection("customer_id.customer", "after_financial_status", "order", "customer", "customer { id } ",
              ("D11", "D12", "D13", "D14")),
    Selection("refunds.lineItemId", "line_head", "line", "id", "id ", ("D4",)),
    Selection("line_variant.variant", "line_head", "line", "variant", "variant { legacyResourceId } ", ("D16",)),
    Selection("line_gift_card.isGiftCard", "line_head", "line", "isGiftCard", "isGiftCard ", ("D17",)),
)
SELECTIONS = MappingProxyType({s.key: s for s in _SELECTION_LIST})

_AUDIT_SWITCHES = ("RR_STORE_PAYMENT_CHECKS_ENABLED", "RR_STORE_CATALOG_READS_ENABLED")      # either of them
GROUPS = MappingProxyType({
    LINE_GIFT_CARD: FieldGroup(
        LINE_GIFT_CARD, "audit: a gift card in the basket changes what a code counted for (L14)", _AUDIT_SWITCHES,
        ("line_gift_card.isGiftCard",), wired=True, soft=True),
    LINE_VARIANT: FieldGroup(
        LINE_VARIANT, "audit: the same item is the same variant, never the same SKU (L7)", _AUDIT_SWITCHES,
        ("line_variant.variant",), wired=True, soft=True),
    ORDER_CHANGED: FieldGroup(
        ORDER_CHANGED, "audit: of copies that differ, the one that changed last (L8)", _AUDIT_SWITCHES,
        ("order_changed.updatedAt",), wired=True, soft=True),
    ORDER_GATEWAYS: FieldGroup(
        ORDER_GATEWAYS, "audit: an order paid with a gift card or store credit gets no figure (L19)", _AUDIT_SWITCHES,
        ("order_gateways.paymentGatewayNames",), wired=True, soft=True),
    CUSTOMER_ID: FieldGroup(
        CUSTOMER_ID, "I (payments) and J (refunds): same-customer matching",
        ("RR_STORE_PAYMENT_CHECKS_ENABLED", "RR_STORE_PAYMENT_CUSTOMER_MATCHING_ENABLED",
         "RR_STORE_REFUND_CHECKS_ENABLED", "RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED"),
        ("customer_id.customer",), wired=True, soft=True),
    REFUNDS: FieldGroup(
        REFUNDS, "J (refund anomalies, RQ-4)", ("RR_STORE_REFUND_CHECKS_ENABLED",),
        ("refunds.totalPriceSet", "refunds.refunds", "refunds.lineItemId"), wired=False, soft=True),
    SHIPPING_FEE: FieldGroup(
        SHIPPING_FEE, "N (shipping and fee leaks)", ("RR_STORE_SHIPPING_FEE_CHECKS_ENABLED",),
        ("shipping_fee.presentmentCurrencyCode", "shipping_fee.totalPriceSet", "shipping_fee.shippingLines"),
        wired=True, soft=False),
})

# Kept for the code and tests that name them; each is the composed text (shopify_models re-exports them).
CUSTOMER_ID_SELECTION = SELECTIONS["customer_id.customer"].text


def anchor_positions(text: str) -> dict:
    """Where each anchor's selections go in ``text``. Refuses (RuntimeError) a text in which any anchor's needle is
    missing or occurs more than once: a selection would land in the wrong place."""
    out = {}
    for name, a in ANCHORS.items():
        if text.count(a.needle) != 1:
            raise RuntimeError(f"orders query anchor {name!r} is not found exactly once")
        out[name] = text.index(a.needle) + a.offset
    return out


_ANCHOR_AT = MappingProxyType(anchor_positions(ORDERS_QUERY))      # checked once, at import


def group_set(groups: AbstractSet[str]) -> frozenset:
    """``groups`` as a frozenset of known group names. Only an exact ``set`` or ``frozenset`` is accepted (C1, round
    2): a mapping would be read by its KEYS, so ``{"customer_id": False}`` meant customer ON (rt-gremlin G1); a list,
    tuple, iterator, string, set subclass or anything else is refused too, with TypeError. A member that is not a
    ``str`` is a TypeError; an unknown name is a ValueError."""
    if type(groups) not in (set, frozenset):
        raise TypeError("groups must be a set or frozenset of group names (a mapping, list, tuple, iterator or string "
                        "is refused)")
    out = set()
    for g in groups:
        if type(g) is not str:
            raise TypeError("a group name must be a str")
        if g not in GROUPS:
            raise ValueError(f"unknown orders query group: {g!r}")
        out.add(g)
    return frozenset(out)


def selections_for(groups: AbstractSet[str]) -> tuple:
    """The keys of the selections the enabled ``groups`` add, in the one fixed order, with every selection that an
    enabled wider selection covers left out."""
    on = group_set(groups)
    keys = {k for g in on for k in GROUPS[g].selections}
    return tuple(s.key for s in _SELECTION_LIST if s.key in keys and s.subsumed_by not in keys)


def _refuse_unwired(on: frozenset) -> None:
    unwired = sorted(g for g in on if not GROUPS[g].wired)
    if unwired:
        raise LookupError("orders query group not wired on this branch: " + ", ".join(unwired))


def compose(groups: AbstractSet[str]) -> str:
    """The orders query for the enabled ``groups``: main's ``ORDERS_QUERY`` plus exactly their selections. A group
    that is declared but not wired on this branch (``refunds``: Lane J is not merged) is refused with LookupError, as
    ``groups_for_switches`` and ``shopify_models.orders_form`` refuse it: no code path can send its fields."""
    _refuse_unwired(group_set(groups))
    return compose_declared(groups)


def compose_declared(groups: AbstractSet[str]) -> str:
    """``compose`` for any DECLARED group, wired or not: only for the contract's cost table and the pins of a lane not
    merged yet (tests). No source module calls it (tests/test_orders_read_local_fixes.py checks)."""
    by_anchor: dict = {}
    for key in selections_for(groups):
        sel = SELECTIONS[key]
        by_anchor.setdefault(sel.anchor, []).append(sel.text)
    out, last = [], 0
    for name in sorted(by_anchor, key=_ANCHOR_AT.__getitem__):
        at = _ANCHOR_AT[name]
        out.append(ORDERS_QUERY[last:at])
        out.extend(by_anchor[name])
        last = at
    out.append(ORDERS_QUERY[last:])
    return "".join(out)


def narrower(groups: AbstractSet[str]) -> list:
    """What to ask instead of a refused form, in order: without one of its soft groups, then without two, and so on to
    the hard groups alone. Shopify does not say which field it refused, so the first form it accepts tells: no field
    is lost for another's sake."""
    on = group_set(groups)
    order = (CUSTOMER_ID, REFUNDS, *AUDIT_GROUPS)            # the one most likely to be refused first
    soft = [g for g in order if g in on and GROUPS[g].soft]
    return [on - set(drop) for n in range(1, len(soft) + 1) for drop in combinations(soft, n)]


def groups_for_switches(*, shipping_fee: bool, customer: bool, refunds: bool = False,
                        audit: bool = False) -> frozenset:
    """The groups for the lane switches as the caller has already combined them (Lane N: environment switch AND a
    configured rule; customer: a lane's checks AND its customer-matching switch; audit: the payment or the catalog
    checks, whichever is on). Only real booleans (C1): anything
    else is a TypeError. A switch for a group not wired on this branch (``refunds``) is a LookupError."""
    for v in (shipping_fee, customer, refunds, audit):
        if type(v) is not bool:
            raise TypeError("orders query switches must be bool")
    on = frozenset(g for g, on in ((SHIPPING_FEE, shipping_fee), (CUSTOMER_ID, customer), (REFUNDS, refunds),
                                   *((g, audit) for g in AUDIT_GROUPS)) if on)
    _refuse_unwired(on)                       # refunds=True: LookupError until Lane J is merged and wires it
    return on
