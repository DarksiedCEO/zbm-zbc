"""Strict models of exactly what the connector asks Shopify for (ADR 0020 section 4).

The connector selects only the fields below, so an answer with any other field in a node (an email, a name, an
address — protected customer data it never asked for) is not the expected response: every node model forbids
extra fields, and the whole response is refused (STORE_RESPONSE_INVALID). Parsing is JSON-mode strict: a number
where a string belongs, a naive timestamp or an unknown enum value is refused too.

The queries are constants; nothing a client or caller supplies is ever interpolated into them (variables only).
"""

from __future__ import annotations

from itertools import combinations
from types import MappingProxyType
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, create_model, model_validator

# The orders query and its page sizes live in orders_query.py (the ONE composed query, Andre Dec 9 2026; contract
# docs/rr/contracts/orders-query.md). ORDERS_QUERY there is main's text, unchanged (a test pins its SHA-256).
from .orders_query import (AUDIT_GROUPS, CUSTOMER_ID, CUSTOMER_ID_SELECTION,  # noqa: F401
                           DISCOUNT_APPLICATIONS_PER_ORDER, GROUPS, LINE_GIFT_CARD, LINE_ITEMS_PER_ORDER,
                           LINE_VARIANT, ORDER_CHANGED, ORDER_GATEWAYS, ORDERS_PAGE_SIZE, ORDERS_QUERY,
                           SELECTIONS, SHIPPING_FEE, SHIPPING_LINES_PER_ORDER, compose, group_set, selections_for)

API_VERSION = "2026-10"          # ADR 0020 S4: "Latest stable" on Oct 24 2026; supported at least 12 months

PREFLIGHT_QUERY = (
    "query RrPreflight { shop { currencyCode myshopifyDomain } "
    "currentAppInstallation { accessScopes { handle } } }"
)
# With the payment or the catalog checks on: also the shop's time zone, so that the client's page can show its days
# (L11). Refused, the plain form is asked.
PREFLIGHT_ZONE_QUERY = PREFLIGHT_QUERY.replace("myshopifyDomain }", "myshopifyDomain ianaTimezone }")

# How many orders the search holds, up to ``limit`` (service.measure and the second step of a long read). From the
# public docs (read Dec 24 2026 by the report engineer): needs read_orders only; EXACT, or AT_LEAST when there are more.
ORDERS_COUNT_QUERY = ("query RrOrdersCount($q: String!, $limit: Int!) { "
                      "ordersCount(query: $q, limit: $limit) { count precision } }")

# ---- catalog and navigation (docs/adr/0020-amendment-draft-read-catalog.md, PROPOSED; off unless switched on) ----
# Read only for a connection with catalog reads switched on (config.catalog_reads_enabled). Needs read_products
# (products, variants, collections) and read_online_store_navigation (menus). Nothing a caller supplies is
# interpolated: page sizes are constants, cursors are variables. MenuItem.url is asked for one word about
# where a typed link leads, and dropped before the page is kept (typed_link.py). Shopify may refuse it alone.
PRODUCTS_PAGE_SIZE = 10
VARIANTS_PER_PRODUCT = 50
COLLECTIONS_PAGE_SIZE = 50
MENUS_PAGE_SIZE = 10

PRODUCTS_QUERY = (
    "query RrProducts($first: Int!, $after: String) { "
    "products(first: $first, after: $after) { pageInfo { hasNextPage endCursor } "
    "nodes { legacyResourceId handle status onlineStoreUrl "
    f"variants(first: {VARIANTS_PER_PRODUCT}) {{ pageInfo {{ hasNextPage }} "
    "nodes { legacyResourceId availableForSale price inventoryPolicy } } } } }"
)

COLLECTIONS_QUERY = (
    "query RrCollections($first: Int!, $after: String) { "
    "collections(first: $first, after: $after) { pageInfo { hasNextPage endCursor } "
    "nodes { legacyResourceId handle productsCount { count precision } } } }"
)



def _menus_query(fields: str) -> str:
    return ("query RrMenus($first: Int!, $after: String) { "
            "menus(first: $first, after: $after) { pageInfo { hasNextPage endCursor } "
            f"nodes {{ handle items {{ {fields} items {{ {fields} items {{ {fields} }} }} }} }} }} }}")


MENUS_QUERY = _menus_query("id title type resourceId url")
MENUS_QUERY_NO_ADDRESS = _menus_query("id title type resourceId")
MENU_ADDRESS = "menu_item_url"                  # its name in the coverage note when Shopify refuses it

CATALOG_QUERIES = (PRODUCTS_QUERY, COLLECTIONS_QUERY, MENUS_QUERY, MENUS_QUERY_NO_ADDRESS)

# The per-lane forms, each now built by the one composer (orders_query.compose) from the groups that are on. The
# names stay for the code and tests that use them; the bytes are what they were (tests pin each SHA-256).
# Lane N (docs/rr/shipping-and-fee-leaks.md; PROPOSED docs/adr/0020-amendment-draft-shipping-fee-fields.md): sent
# only with RR_STORE_SHIPPING_FEE_CHECKS_ENABLED=1 and a configured rule. Field names unverified (open item OQ-N).
ORDERS_QUERY_SHIPPING_FEE = compose({SHIPPING_FEE})
_SHIP_FEE_FIELDS = "".join(SELECTIONS[k].text for k in selections_for({SHIPPING_FEE}))   # Lane N's added text
# Lane I customer matching (Andre's approval, Dec 9 2026): ORDERS_QUERY plus ``customer { id }`` and nothing else,
# sent only when the payment checks AND their customer-matching switch are on (service.py). The id is compared at
# the read only (store_connector/payments.py) and never kept. Field shape and access: unverified (D11, D12).
ORDERS_QUERY_WITH_CUSTOMER = compose({CUSTOMER_ID})
# Integration-7 (Lane N x Lane I): both on. A refused customer form falls back to ORDERS_QUERY_SHIPPING_FEE.
ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER = compose({SHIPPING_FEE, CUSTOMER_ID})

# Fields the connector must never request (protected customer data level 2 and identifying order fields).
FORBIDDEN_FIELDS = ("email", "phone", "customer", "billingAddress", "shippingAddress", "displayAddress", "firstName",
                    "lastName", "note", "clientIp", "customAttributes", "name")

_DECIMAL = r"^-?[0-9]{1,15}(\.[0-9]{1,6})?$"


class _Node(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class MoneyV2(_Node):
    amount: str = Field(pattern=_DECIMAL, max_length=24)
    currencyCode: str = Field(pattern=r"^[A-Z]{3}$")


class MoneyBag(_Node):
    shopMoney: MoneyV2


class HasNext(_Node):
    hasNextPage: bool


class AllocationApplicationRef(_Node):
    index: int = Field(ge=0, le=10**6)


class DiscountAllocationNode(_Node):
    """What Shopify recorded as given to this line by one discount application (H-1: the recorded amount is used,
    not a recomputation from the code's nominal value)."""
    allocatedAmountSet: MoneyBag
    discountApplication: AllocationApplicationRef


class LineItemNode(_Node):
    sku: Optional[str] = Field(default=None, max_length=1024)
    quantity: int = Field(ge=0, le=10**9)
    # Units excluding refunded and removed ones; differs from quantity after a refund or an order edit.
    currentQuantity: int = Field(ge=0, le=10**9)
    originalUnitPriceSet: MoneyBag
    # One per discount application that gave this line anything. Includes amounts on refunded and removed units.
    discountAllocations: list[DiscountAllocationNode] = Field(max_length=250)


class LineItems(_Node):
    pageInfo: HasNext
    nodes: list[LineItemNode] = Field(max_length=LINE_ITEMS_PER_ORDER)


class MoneyValue(_Node):
    typename: Literal["MoneyV2"] = Field(alias="__typename")
    amount: str = Field(pattern=_DECIMAL, max_length=24)
    currencyCode: str = Field(pattern=r"^[A-Z]{3}$")


class PercentValue(_Node):
    typename: Literal["PricingPercentageValue"] = Field(alias="__typename")
    percentage: float = Field(ge=0, le=100, allow_inf_nan=False)


class DiscountApplicationNode(_Node):
    typename: Literal["AutomaticDiscountApplication", "DiscountCodeApplication", "ManualDiscountApplication",
                      "ScriptDiscountApplication"] = Field(alias="__typename")
    index: int = Field(ge=0, le=10**6)
    allocationMethod: Literal["ACROSS", "EACH"]
    targetSelection: Literal["ALL", "ENTITLED", "EXPLICIT"]
    targetType: Literal["LINE_ITEM", "SHIPPING_LINE"]
    value: Union[MoneyValue, PercentValue] = Field(discriminator="typename")
    code: Optional[str] = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _code_iff_code_application(self):
        if (self.code is not None) != (self.typename == "DiscountCodeApplication"):
            raise ValueError("code present exactly on DiscountCodeApplication")
        return self


class DiscountApplications(_Node):
    pageInfo: HasNext
    nodes: list[DiscountApplicationNode] = Field(max_length=DISCOUNT_APPLICATIONS_PER_ORDER)


FinancialStatus = Literal["AUTHORIZED", "EXPIRED", "PAID", "PARTIALLY_PAID", "PARTIALLY_REFUNDED", "PENDING",
                          "REFUNDED", "VOIDED"]


class OrderNode(_Node):
    legacyResourceId: str = Field(pattern=r"^[0-9]{1,20}$")
    createdAt: AwareDatetime
    cancelledAt: Optional[AwareDatetime] = None
    test: bool
    currencyCode: str = Field(pattern=r"^[A-Z]{3}$")
    displayFinancialStatus: Optional[FinancialStatus] = None
    totalRefundedSet: MoneyBag
    # L-B (AEGIS wave3 re-review): "Whether the order has had any edits applied", and the order's total discount
    # ("both order and line level discounts", nullable). discountApplications omits order-edit discounts, so an
    # edited order, or one whose line allocations do not add up to this total, has no exact per-code figure.
    edited: bool
    totalDiscountsSet: Optional[MoneyBag] = None
    discountApplications: DiscountApplications
    lineItems: LineItems


class MoneyBagPresentment(_Node):
    """A money bag with both currencies (Lane N: the order total in shop and presentment currency)."""

    shopMoney: MoneyV2
    presentmentMoney: MoneyV2


class ShippingLineNode(_Node):
    """One shipping line (Lane N). ``code`` is the rate's handle; null for custom or manual shipping."""

    code: Optional[str] = Field(default=None, max_length=1024)
    originalPriceSet: MoneyBag          # the rate's price before shipping discounts
    discountedPriceSet: MoneyBag        # what was charged for it after shipping discounts


class ShippingLines(_Node):
    pageInfo: HasNext
    nodes: list[ShippingLineNode] = Field(max_length=SHIPPING_LINES_PER_ORDER)


class OrderNodeShipFee(OrderNode):
    """An order read with ORDERS_QUERY_SHIPPING_FEE: today's fields plus the Lane N fields, nothing else."""

    presentmentCurrencyCode: str = Field(pattern=r"^[A-Z]{3}$")
    totalPriceSet: MoneyBagPresentment
    shippingLines: ShippingLines


class CustomerRef(_Node):
    """Order.customer with only its id (customer matching switch on). The id is never shown: hidden from repr, and a
    parse failure becomes STORE_RESPONSE_INVALID without the input (shopify_client)."""
    id: str = Field(pattern=r"^gid://shopify/Customer/[0-9]{1,20}$", max_length=64, repr=False)


class OrderNodeWithCustomer(OrderNode):
    # Present in every node of the customer query; null when the order has no customer (e.g. a guest checkout).
    customer: Optional[CustomerRef]



class OrderNodeShipFeeWithCustomer(OrderNodeShipFee):
    """An order read with ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER (both switches on): Lane N's node plus the customer
    reference, nothing else."""

    customer: Optional[CustomerRef]


class OrdersPageInfo(_Node):
    hasNextPage: bool
    endCursor: Optional[str] = Field(default=None, max_length=1024)


class OrdersConnection(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[OrderNode] = Field(max_length=250)


class OrdersData(_Node):
    orders: OrdersConnection


class OrdersConnectionShipFee(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[OrderNodeShipFee] = Field(max_length=250)


class OrdersDataShipFee(_Node):
    """The answer to ORDERS_QUERY_SHIPPING_FEE."""

    orders: OrdersConnectionShipFee


class OrdersConnectionWithCustomer(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[OrderNodeWithCustomer] = Field(max_length=250)


class OrdersDataWithCustomer(_Node):
    orders: OrdersConnectionWithCustomer



class OrdersConnectionShipFeeWithCustomer(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[OrderNodeShipFeeWithCustomer] = Field(max_length=250)


class OrdersDataShipFeeWithCustomer(_Node):
    """The answer to ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER."""

    orders: OrdersConnectionShipFeeWithCustomer


class VariantRef(_Node):
    legacyResourceId: str = Field(pattern=r"^[0-9]{1,20}$")


_BASE_MODELS = {frozenset(): (OrderNode, OrdersData), frozenset({SHIPPING_FEE}): (OrderNodeShipFee, OrdersDataShipFee),
                frozenset({CUSTOMER_ID}): (OrderNodeWithCustomer, OrdersDataWithCustomer),
                frozenset({SHIPPING_FEE, CUSTOMER_ID}): (OrderNodeShipFeeWithCustomer, OrdersDataShipFeeWithCustomer)}


def _with_audit(node: type, groups: frozenset) -> type:
    """The answer to a form with audit fields: ``node`` plus exactly the fields of ``groups``, each required. A line's
    ``variant`` is null when the item was deleted or typed in by hand."""
    line, order = {}, {}
    if LINE_VARIANT in groups:
        line["variant"] = (Optional[VariantRef], ...)
    if LINE_GIFT_CARD in groups:
        line["isGiftCard"] = (bool, ...)
    if ORDER_CHANGED in groups:
        order["updatedAt"] = (AwareDatetime, ...)
    if ORDER_GATEWAYS in groups:
        order["paymentGatewayNames"] = (list[Annotated[str, Field(max_length=255)]], Field(max_length=100))
    if line:
        one = create_model("AuditLine", __base__=LineItemNode, **line)
        order["lineItems"] = (create_model("AuditLines", __base__=LineItems,
                                           nodes=(list[one], Field(max_length=LINE_ITEMS_PER_ORDER))), ...)
    kind = create_model(f"Audit{node.__name__}", __base__=node, **order)
    page = create_model("AuditOrders", __base__=_Node, pageInfo=(OrdersPageInfo, ...),
                        nodes=(list[kind], Field(max_length=250)))
    return create_model("AuditOrdersData", __base__=_Node, orders=(page, ...))


# The response model of each WIRED composed form (orders_query.GROUPS[...].wired). The hand-written classes are kept, so
# every lane's isinstance checks (shipping_fee.py) and parsing are what they were; a form with audit fields extends
# them. A group declared for a lane that is not merged on this branch (Lane J's ``refunds``) has no model here: asking
# for it is refused, never guessed. Read-only in-process (round 2, rt-counterfeit C1): a write raises TypeError, so no
# code can map an unwired group to a model at runtime.
_ORDERS_MODELS = MappingProxyType({
    base | frozenset(extra): _with_audit(node, frozenset(extra)) if extra else data
    for base, (node, data) in _BASE_MODELS.items()
    for n in range(len(AUDIT_GROUPS) + 1) for extra in combinations(AUDIT_GROUPS, n)})


def orders_form(groups) -> tuple:
    """(query text, response model) for the enabled ``groups`` (a set or frozenset only). TypeError / ValueError as
    ``compose``; LookupError for a combination with a group that is not wired on this branch."""
    on = group_set(groups)
    model = _ORDERS_MODELS.get(on)
    if model is None:
        raise LookupError("orders query group not wired on this branch: " + ", ".join(
            sorted(g for g in on if not GROUPS[g].wired)))
    return compose(on), model


class AccessScope(_Node):
    handle: str = Field(pattern=r"^[a-z_]{1,64}$")


class AppInstallation(_Node):
    accessScopes: list[AccessScope] = Field(max_length=500)


class ShopInfo(_Node):
    currencyCode: str = Field(pattern=r"^[A-Z]{3}$")
    myshopifyDomain: str = Field(max_length=255)


class PreflightData(_Node):
    shop: ShopInfo
    currentAppInstallation: AppInstallation


class ShopInfoZone(ShopInfo):
    ianaTimezone: Optional[str] = Field(max_length=255)


class PreflightZoneData(PreflightData):
    shop: ShopInfoZone


class ThrottleStatus(BaseModel):
    model_config = ConfigDict(strict=True)
    maximumAvailable: float = Field(ge=0, le=1e7, allow_inf_nan=False)
    currentlyAvailable: float = Field(ge=0, le=1e7, allow_inf_nan=False)
    restoreRate: float = Field(gt=0, le=1e6, allow_inf_nan=False)


class Cost(BaseModel):
    model_config = ConfigDict(strict=True)
    requestedQueryCost: Optional[float] = Field(default=None, ge=0, le=1e7, allow_inf_nan=False)
    actualQueryCost: Optional[float] = Field(default=None, ge=0, le=1e7, allow_inf_nan=False)
    throttleStatus: ThrottleStatus


class GraphQLErrorExt(BaseModel):
    code: Optional[str] = Field(default=None, max_length=64)


class GraphQLError(BaseModel):
    message: str = Field(default="", max_length=4096)
    extensions: Optional[GraphQLErrorExt] = None


class Extensions(BaseModel):
    cost: Optional[Cost] = None


class Envelope(BaseModel):
    """The top level: ``data`` is parsed separately into the model the query expects."""

    model_config = ConfigDict(strict=True)
    data: Optional[dict[str, Any]] = None
    errors: Optional[list[GraphQLError]] = Field(default=None, max_length=100)
    extensions: Optional[Extensions] = None


class TokenResponse(BaseModel):
    """The client credentials grant's answer (S2)."""

    model_config = ConfigDict(strict=True)
    access_token: str = Field(min_length=8, max_length=1024, pattern=r"^[A-Za-z0-9_.:+/=-]+$")
    scope: str = Field(default="", max_length=4096, pattern=r"^[a-z_, ]*$")
    expires_in: int = Field(ge=60, le=10**7)



# ---- catalog and navigation models ------------------------------------------------------------------------------

_LEGACY_ID = r"^[0-9]{1,20}$"


class VariantNode(_Node):
    legacyResourceId: str = Field(pattern=_LEGACY_ID)
    availableForSale: bool
    price: str = Field(pattern=_DECIMAL, max_length=24)          # Money scalar: a decimal string in shop currency
    inventoryPolicy: Literal["CONTINUE", "DENY"]


class Variants(_Node):
    pageInfo: HasNext
    nodes: list[VariantNode] = Field(max_length=VARIANTS_PER_PRODUCT)


class ProductNode(_Node):
    legacyResourceId: str = Field(pattern=_LEGACY_ID)
    handle: str = Field(max_length=1024)
    status: Literal["ACTIVE", "ARCHIVED", "DRAFT", "UNLISTED"]
    onlineStoreUrl: Optional[str] = Field(default=None, max_length=4096)
    variants: Variants


class ProductsConnection(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[ProductNode] = Field(max_length=250)


class ProductsData(_Node):
    products: ProductsConnection


class CountNode(_Node):
    count: int = Field(ge=0, le=10**9)
    precision: Literal["AT_LEAST", "EXACT"]


class OrdersCountData(_Node):
    ordersCount: Optional[CountNode]


class CollectionNode(_Node):
    legacyResourceId: str = Field(pattern=_LEGACY_ID)
    handle: str = Field(max_length=1024)
    productsCount: Optional[CountNode] = None


class CollectionsConnection(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[CollectionNode] = Field(max_length=250)


class CollectionsData(_Node):
    collections: CollectionsConnection


MenuItemTypeName = Literal["ARTICLE", "BLOG", "CATALOG", "COLLECTION", "COLLECTIONS", "CUSTOMER_ACCOUNT_PAGE",
                           "FRONTPAGE", "HTTP", "METAOBJECT", "PAGE", "PRODUCT", "SEARCH", "SHOP_POLICY"]


class MenuItemLeaf(_Node):
    """Third (deepest) level: Shopify nests menu items at most 3 levels deep."""
    id: str = Field(max_length=255)
    title: str = Field(max_length=1024)
    type: MenuItemTypeName
    resourceId: Optional[str] = Field(default=None, max_length=255)
    # ours, in the place of Shopify's ``url`` (typed_link.drop_addresses): this model never sees an address
    leads_to: Optional[str] = Field(default=None, max_length=16)
    leads_to_handle: Optional[str] = Field(default=None, max_length=128)


class MenuItemMid(MenuItemLeaf):
    items: list[MenuItemLeaf] = Field(max_length=250)


class MenuItemTop(MenuItemLeaf):
    items: list[MenuItemMid] = Field(max_length=250)


class MenuNode(_Node):
    handle: str = Field(max_length=1024)
    items: list[MenuItemTop] = Field(max_length=250)


class MenusConnection(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[Any] = Field(max_length=250)        # each is parsed as a MenuNode by read_catalog, on its own (L25)


class MenusData(_Node):
    menus: MenusConnection
