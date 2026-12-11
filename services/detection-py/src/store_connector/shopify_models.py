"""Strict models of exactly what the connector asks Shopify for (ADR 0020 section 4).

The connector selects only the fields below, so an answer with any other field in a node (an email, a name, an
address — protected customer data it never asked for) is not the expected response: every node model forbids
extra fields, and the whole response is refused (STORE_RESPONSE_INVALID). Parsing is JSON-mode strict: a number
where a string belongs, a naive timestamp or an unknown enum value is refused too.

The queries are constants; nothing a client or caller supplies is ever interpolated into them (variables only).
"""

from __future__ import annotations

from typing import Any, Literal, Optional, Union

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

API_VERSION = "2026-10"          # ADR 0020 S4: "Latest stable" on Oct 24 2026; supported at least 12 months

PREFLIGHT_QUERY = (
    "query RrPreflight { shop { currencyCode myshopifyDomain } "
    "currentAppInstallation { accessScopes { handle } } }"
)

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

# ---- catalog and navigation (docs/adr/0020-amendment-draft-read-catalog.md, PROPOSED; off unless switched on) ----
# Read only for a connection with catalog reads switched on (config.catalog_reads_enabled). Needs read_products
# (products, variants, collections) and read_online_store_navigation (menus). Nothing a caller supplies is
# interpolated: page sizes are constants, cursors are variables. MenuItem.url is deliberately NOT requested (an
# HTTP item's URL can be anything; the checks need only the type and the resource id).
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

_MENU_ITEM_FIELDS = "id title type resourceId"
MENUS_QUERY = (
    "query RrMenus($first: Int!, $after: String) { "
    "menus(first: $first, after: $after) { pageInfo { hasNextPage endCursor } "
    f"nodes {{ handle items {{ {_MENU_ITEM_FIELDS} items {{ {_MENU_ITEM_FIELDS} "
    f"items {{ {_MENU_ITEM_FIELDS} }} }} }} }} }} }}"
)

CATALOG_QUERIES = (PRODUCTS_QUERY, COLLECTIONS_QUERY, MENUS_QUERY)

# Lane N (docs/rr/shipping-and-fee-leaks.md; PROPOSED docs/adr/0020-amendment-draft-shipping-fee-fields.md): sent
# INSTEAD of ORDERS_QUERY only when detection-py runs with RR_STORE_SHIPPING_FEE_CHECKS_ENABLED=1. It is
# ORDERS_QUERY with three more selections per order; ORDERS_QUERY itself is unchanged (a test pins its SHA-256).
# Field names unverified: needs a docs check (no web access on Dec 8-9 2026); a wrong one fails closed.
SHIPPING_LINES_PER_ORDER = 5
_SHIP_FEE_FIELDS = (
    "presentmentCurrencyCode "
    "totalPriceSet { shopMoney { amount currencyCode } presentmentMoney { amount currencyCode } } "
    f"shippingLines(first: {SHIPPING_LINES_PER_ORDER}) {{ pageInfo {{ hasNextPage }} "
    "nodes { code originalPriceSet { shopMoney { amount currencyCode } } "
    "discountedPriceSet { shopMoney { amount currencyCode } } } } "
)
_ORDER_NODE_HEAD = "nodes { legacyResourceId createdAt "
if ORDERS_QUERY.count(_ORDER_NODE_HEAD) != 1:
    raise RuntimeError("ORDERS_QUERY no longer has exactly one order node selection")
ORDERS_QUERY_SHIPPING_FEE = ORDERS_QUERY.replace(_ORDER_NODE_HEAD, _ORDER_NODE_HEAD + _SHIP_FEE_FIELDS, 1)

# Lane I customer matching (Andre's approval, Dec 9 2026): the SAME orders query plus ``customer { id }`` and nothing
# else, sent only when the payment checks AND their customer-matching switch are on (service.py). Off, ORDERS_QUERY is
# sent, byte for byte as before. The id is compared at the read only (store_connector/payments.py) and never kept.
# Field shape (Order.customer: Customer, nullable; Customer.id: ID, a "gid://shopify/Customer/<n>" global id) and the
# protected-customer-data access it needs: unverified, needs a docs check.
CUSTOMER_ID_SELECTION = "customer { id } "
ORDERS_QUERY_WITH_CUSTOMER = ORDERS_QUERY.replace("displayFinancialStatus ",
                                                  "displayFinancialStatus " + CUSTOMER_ID_SELECTION, 1)
assert ORDERS_QUERY_WITH_CUSTOMER.count(CUSTOMER_ID_SELECTION) == 1

# Integration-7 (Lane N x Lane I): both switches on -> the shipping-fee query plus the same ``customer { id }`` and
# nothing else. Either switch off, the query sent is exactly that lane's own (ORDERS_QUERY_SHIPPING_FEE or
# ORDERS_QUERY_WITH_CUSTOMER). A refused customer form falls back to ORDERS_QUERY_SHIPPING_FEE (shopify_client).
ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER = ORDERS_QUERY_SHIPPING_FEE.replace(
    "displayFinancialStatus ", "displayFinancialStatus " + CUSTOMER_ID_SELECTION, 1)
assert ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER.count(CUSTOMER_ID_SELECTION) == 1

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


class MenuItemMid(MenuItemLeaf):
    items: list[MenuItemLeaf] = Field(max_length=250)


class MenuItemTop(MenuItemLeaf):
    items: list[MenuItemMid] = Field(max_length=250)


class MenuNode(_Node):
    handle: str = Field(max_length=1024)
    items: list[MenuItemTop] = Field(max_length=250)


class MenusConnection(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[MenuNode] = Field(max_length=250)


class MenusData(_Node):
    menus: MenusConnection
