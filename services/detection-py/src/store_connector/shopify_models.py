"""Strict models of exactly what the connector asks Shopify for (ADR 0020 section 4).

The connector selects only the fields below, so an answer with any other field in a node (an email, a name, an
address — protected customer data it never asked for) is not the expected response: every node model forbids
extra fields, and the whole response is refused (STORE_RESPONSE_INVALID). Parsing is JSON-mode strict: a number
where a string belongs, a naive timestamp or an unknown enum value is refused too.

The queries are constants; nothing a client or caller supplies is ever interpolated into them (variables only).
"""

from __future__ import annotations

from typing import Any, Literal, Optional, Union

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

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

# ---- inventory reads (Lane S, docs/rr/inventory-leaks.md; PROPOSED docs/adr/0020-amendment-draft-inventory-reads.md) -
# Sent only when detection-py runs with RR_STORE_INVENTORY_CHECKS_ENABLED=1 AND the connection says
# "inventory_reads": true. ORDERS_QUERY_INVENTORY is ORDERS_QUERY with one more selection per line item (the variant's
# id, to count the window's sales of each variant and name the orders); ORDERS_QUERY itself is unchanged (a test pins
# its SHA-256). It is the same string as Lane R's ORDERS_QUERY_MARGINS (one composed query at merge). Field names
# unverified: needs a docs check (no web access on Dec 9 2026). The new line field is parsed leniently: an odd value
# costs only that line (counted), never the orders page.
_LINE_NODE_HEAD = "nodes { sku quantity "
if ORDERS_QUERY.count(_LINE_NODE_HEAD) != 1:
    raise RuntimeError("ORDERS_QUERY no longer has exactly one line item node selection")
ORDERS_QUERY_INVENTORY = ORDERS_QUERY.replace(_LINE_NODE_HEAD, _LINE_NODE_HEAD + "variant { legacyResourceId } ", 1)

# Every variant with its stock count, selling policy and availability, whether its inventory is tracked, the units on
# the way to each of its locations (at most INVENTORY_LEVELS_PER_VARIANT locations; more makes "on the way" unknown),
# and its product's status, Online Store publication and whether it is in at least one collection. Flat
# ``productVariants`` pagination. Variables only; the one quantity name asked for ("incoming") is part of the constant,
# so each level answers exactly one quantity and its ``name`` is not selected (FORBIDDEN_FIELDS lists "name").
INVENTORY_VARIANTS_PAGE_SIZE = 25
INVENTORY_LEVELS_PER_VARIANT = 10
INVENTORY_VARIANTS_QUERY = (
    "query RrInventoryVariants($first: Int!, $after: String) { "
    "productVariants(first: $first, after: $after) { pageInfo { hasNextPage endCursor } "
    "nodes { legacyResourceId availableForSale inventoryPolicy inventoryQuantity "
    f"inventoryItem {{ tracked inventoryLevels(first: {INVENTORY_LEVELS_PER_VARIANT}) {{ pageInfo {{ hasNextPage }} "
    'nodes { quantities(names: ["incoming"]) { quantity } } } } '
    "product { legacyResourceId status onlineStoreUrl collections(first: 1) { nodes { id } } } } } }"
)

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


class OrdersPageInfo(_Node):
    hasNextPage: bool
    endCursor: Optional[str] = Field(default=None, max_length=1024)


class OrdersConnection(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[OrderNode] = Field(max_length=250)


class OrdersData(_Node):
    orders: OrdersConnection


# ---- inventory models (Lane S; field names and types unverified: needs a docs check) ------------------------------
#
# Lenient where an odd value is one record's problem (AEGIS lessons CB-T2 / MRG-T2): each new field or node is
# parsed on its own into a value-free summary; the odd value itself is dropped, never kept, logged or echoed. The
# page-level shape (pageInfo, a list of nodes) stays strict: an odd page fails the inventory read (NOT COVERED), and
# the orders page fails only for main's own fields, exactly as on main.

_LEGACY_ID = r"^[0-9]{1,20}$"
_ENUM_TEXT = r"^[A-Z][A-Z_]{0,63}$"
_ABSENT = object()                    # the line node had no ``variant`` key at all (not the same as null)
MAX_STOCK_READ = 10**9


class LineVariantSeen(_Node):
    """What a line's ``variant`` said, as one of three states: ``id`` (a variant id, its digits in ``legacy_id``),
    ``none`` (null: a custom item or a variant deleted since the order), ``unreadable`` (the key missing, not an object,
    an extra key, or an id that is not 1-20 digits). A missing key is never read as null (Lane R finding MRG-T2)."""
    state: Literal["id", "none", "unreadable"]
    legacy_id: Optional[str] = Field(default=None, pattern=_LEGACY_ID)

    @classmethod
    def from_raw(cls, raw: Any) -> "LineVariantSeen":
        if raw is None:
            return cls(state="none")
        if isinstance(raw, dict) and set(raw) == {"legacyResourceId"}:
            value = raw["legacyResourceId"]
            if isinstance(value, str) and 1 <= len(value) <= 20 and value.isascii() and value.isdigit():
                return cls(state="id", legacy_id=value)
        return cls(state="unreadable")


class LineItemNodeInventory(LineItemNode):
    """A line read with ORDERS_QUERY_INVENTORY: today's fields (as strict as main's) plus the variant, parsed
    leniently."""
    variant: LineVariantSeen = Field(default=_ABSENT, validate_default=True)    # type: ignore[assignment]

    @field_validator("variant", mode="before")
    @classmethod
    def _variant(cls, raw: Any) -> LineVariantSeen:
        if isinstance(raw, LineVariantSeen):
            return raw
        return LineVariantSeen(state="unreadable") if raw is _ABSENT else LineVariantSeen.from_raw(raw)


class LineItemsInventory(_Node):
    pageInfo: HasNext
    nodes: list[LineItemNodeInventory] = Field(max_length=LINE_ITEMS_PER_ORDER)


class OrderNodeInventory(OrderNode):
    """An order read with ORDERS_QUERY_INVENTORY: today's fields, its lines carrying the variant."""
    lineItems: LineItemsInventory


class OrdersConnectionInventory(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[OrderNodeInventory] = Field(max_length=250)


class OrdersDataInventory(_Node):
    """The answer to ORDERS_QUERY_INVENTORY."""
    orders: OrdersConnectionInventory


class InventoryQuantity(_Node):
    quantity: int = Field(ge=-MAX_STOCK_READ, le=MAX_STOCK_READ)


class InventoryLevelNode(_Node):
    quantities: list[InventoryQuantity] = Field(max_length=10)


class InventoryLevels(_Node):
    pageInfo: HasNext
    nodes: list[InventoryLevelNode] = Field(max_length=INVENTORY_LEVELS_PER_VARIANT)


class InventoryItemStock(_Node):
    tracked: bool
    inventoryLevels: InventoryLevels


class CollectionRef(_Node):
    id: str = Field(min_length=1, max_length=255)


class CollectionsFirst(_Node):
    nodes: list[CollectionRef] = Field(max_length=1)


class InventoryProductRef(_Node):
    """The variant's product. ``status`` is kept as text: an unknown value means "not on sale online"."""
    legacyResourceId: str = Field(pattern=_LEGACY_ID)
    status: str = Field(pattern=_ENUM_TEXT)
    onlineStoreUrl: Optional[str] = Field(default=None, max_length=4096)
    collections: CollectionsFirst


class InventoryVariantNode(_Node):
    """One variant as INVENTORY_VARIANTS_QUERY answers it. ``inventoryPolicy`` is kept as text: a value this version
    does not know is "UNKNOWN" downstream, never read as DENY or CONTINUE."""
    legacyResourceId: str = Field(pattern=_LEGACY_ID)
    availableForSale: bool
    inventoryPolicy: str = Field(pattern=_ENUM_TEXT)
    inventoryQuantity: Optional[int] = Field(default=None, ge=-MAX_STOCK_READ, le=MAX_STOCK_READ)
    inventoryItem: InventoryItemStock
    product: InventoryProductRef


class InventoryVariantSeen(_Node):
    """One entry of the variants page: the parsed node, or ``node`` None when the entry could not be read (a missing,
    extra or odd field, not an object). The odd entry itself is dropped here, never echoed."""
    node: Optional[InventoryVariantNode] = None

    @classmethod
    def from_raw(cls, raw: Any) -> "InventoryVariantSeen":
        try:
            return cls(node=InventoryVariantNode.model_validate(raw))
        except (ValidationError, ValueError, TypeError):
            return cls(node=None)


class InventoryVariantsConnection(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[InventoryVariantSeen] = Field(max_length=250)

    @field_validator("nodes", mode="before")
    @classmethod
    def _each(cls, raw: Any) -> Any:
        if not isinstance(raw, list):
            return raw                                  # not a list: the page is refused (strict)
        return [x if isinstance(x, InventoryVariantSeen) else InventoryVariantSeen.from_raw(x) for x in raw]


class InventoryVariantsData(_Node):
    """The answer to INVENTORY_VARIANTS_QUERY."""
    productVariants: InventoryVariantsConnection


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

