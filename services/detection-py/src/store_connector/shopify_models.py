"""Strict models of exactly what the connector asks Shopify for (ADR 0020 section 4).

The connector selects only the fields below, so an answer with any other field in a node (an email, a name, an
address — protected customer data it never asked for) is not the expected response: every node model forbids
extra fields, and the whole response is refused (STORE_RESPONSE_INVALID). Parsing is JSON-mode strict: a number
where a string belongs, a naive timestamp or an unknown enum value is refused too.

The queries are constants; nothing a client or caller supplies is ever interpolated into them (variables only).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, Union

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

# Lane O (docs/rr/chargeback-leaks.md; PROPOSED docs/adr/0020-amendment-draft-dispute-reads.md): sent INSTEAD of
# ORDERS_QUERY only when detection-py runs with RR_STORE_DISPUTE_CHECKS_ENABLED=1 AND the connection says
# "dispute_reads": true. It is ORDERS_QUERY with two more selections per order; ORDERS_QUERY itself is unchanged (a
# test pins its SHA-256). Field names unverified: needs a docs check (no web access on Dec 9 2026); a wrong one fails
# closed. The tracking number is requested only to learn WHETHER one exists; it is never kept, logged or hashed.
FULFILLMENTS_PER_ORDER = 5
MAX_DISPUTES_PER_ORDER_READ = 50
_DISPUTE_ORDER_FIELDS = (
    "disputes { id initiatedAs status } "
    f"fulfillments(first: {FULFILLMENTS_PER_ORDER}) {{ trackingInfo(first: 1) {{ number }} }} "
)
_ORDER_NODE_HEAD = "nodes { legacyResourceId createdAt "
if ORDERS_QUERY.count(_ORDER_NODE_HEAD) != 1:
    raise RuntimeError("ORDERS_QUERY no longer has exactly one order node selection")
ORDERS_QUERY_DISPUTES = ORDERS_QUERY.replace(_ORDER_NODE_HEAD, _ORDER_NODE_HEAD + _DISPUTE_ORDER_FIELDS, 1)

# The dispute details, by the ids the orders carried (Relay ``nodes``: one null per id the token cannot see).
# Needs read_shopify_payments_disputes (PROPOSED scope). Variables only.
DISPUTES_PER_REQUEST = 50
DISPUTES_QUERY = (
    "query RrDisputes($ids: [ID!]!) { nodes(ids: $ids) { __typename "
    "... on ShopifyPaymentsDispute { id legacyResourceId status type initiatedAt evidenceDueBy evidenceSentOn "
    "finalizedOn amount { amount currencyCode } reasonDetails { reason } order { legacyResourceId } } } }"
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


_ENUM_TEXT = r"^[A-Z][A-Z_]{0,63}$"
_DATE_TEXT = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
DISPUTE_GID = r"^gid://shopify/ShopifyPaymentsDispute/[0-9]{1,20}$"


class OrderDisputeSummaryNode(_Node):
    """One ``Order.disputes`` entry the connector can read (Lane O). Never parsed as part of the order page: see
    ``OrderDisputes``."""
    id: str = Field(max_length=128)
    initiatedAs: str = Field(pattern=_ENUM_TEXT)
    status: str = Field(pattern=_ENUM_TEXT)


class OrderDisputes(_Node):
    """What ``Order.disputes`` said, with no store text kept but the readable entries (AEGIS round 1, CB-T2).

    One odd order never fails the orders page (and with it the whole sync): ``readable`` False when the field is
    missing or not a list; ``listed`` the number of entries; ``repeats`` the entries that repeat an id already listed
    on the order (AEGIS round 2: a dispute listed twice is one dispute, and the copies are dropped BEFORE any cap, so
    repeats never push a real dispute over a cap; when one copy is readable and another is not, the readable copy is
    kept); ``entries`` (only when the distinct entries are at most ``MAX_DISPUTES_PER_ORDER_READ``) one per distinct
    entry, None for an entry the connector cannot read (an unknown status text such as a new enum value, a missing or
    extra field, not an object). The odd value itself is dropped, never echoed; an entry's id is looked at only to
    find repeats. ``chargebacks.translate_disputes`` turns these into disclosed unread counts."""
    readable: bool
    listed: int = Field(ge=0)
    repeats: int = Field(default=0, ge=0)
    entries: list[OrderDisputeSummaryNode | None]

    @classmethod
    def from_raw(cls, raw: Any) -> "OrderDisputes":
        if not isinstance(raw, list):
            return cls(readable=False, listed=0, entries=[])
        groups: dict[str, list[Any]] = {}
        keyed: list[str | None] = []    # per distinct entry: its id, or None for an entry with no id to compare
        loose: list[Any] = []
        for x in raw:
            key = x.get("id") if isinstance(x, dict) and isinstance(x.get("id"), str) else None
            if key is None:
                keyed.append(None)
                loose.append(x)
            elif key in groups:
                groups[key].append(x)
            else:
                groups[key] = [x]
                keyed.append(key)
        distinct = len(keyed)
        repeats = len(raw) - distinct
        if distinct > MAX_DISPUTES_PER_ORDER_READ:
            return cls(readable=True, listed=len(raw), repeats=repeats, entries=[])
        loose_iter = iter(loose)
        entries = [_first_readable(groups[k]) if k is not None else _summary_or_none(next(loose_iter)) for k in keyed]
        return cls(readable=True, listed=len(raw), repeats=repeats, entries=entries)


def _first_readable(copies: list[Any]) -> OrderDisputeSummaryNode | None:
    """The first readable copy of one dispute id listed (possibly) more than once, or None if no copy is readable."""
    for x in copies:
        summary = _summary_or_none(x)
        if summary is not None:
            return summary
    return None


def _summary_or_none(raw: Any) -> OrderDisputeSummaryNode | None:
    try:
        return OrderDisputeSummaryNode.model_validate(raw)
    except (ValidationError, ValueError):
        return None


FulfilmentState = Literal["tracked", "untracked", "unfulfilled", "unknown"]


class OrderFulfilments(_Node):
    """What ``Order.fulfillments { trackingInfo { number } }`` said about tracking, as one word (AEGIS round 1,
    CB-T2): the tracking number is looked at only to learn whether one exists and is dropped here, at parse time, so
    no model, snapshot, log or error ever holds it, whatever its length. ``tracked``: some fulfilment has a non-blank
    number. ``unfulfilled``: an empty list. ``unknown``: the field is missing or in a form the connector does not
    know, or the read holds the cap of fulfilments and none is tracked (a later one might be). ``untracked``
    otherwise."""
    state: FulfilmentState

    @classmethod
    def from_raw(cls, raw: Any) -> "OrderFulfilments":
        if not isinstance(raw, list):
            return cls(state="unknown")
        if not raw:
            return cls(state="unfulfilled")
        odd = len(raw) > FULFILLMENTS_PER_ORDER
        for f in raw:
            infos = f.get("trackingInfo") if isinstance(f, dict) and set(f) == {"trackingInfo"} else None
            if not isinstance(infos, list) or len(infos) > 1:
                odd = True
                continue
            for t in infos:
                number = t.get("number") if isinstance(t, dict) and set(t) <= {"number"} else 0
                if isinstance(number, str) and number.strip():
                    return cls(state="tracked")
                if number is not None and not isinstance(number, str):
                    odd = True
        if odd or len(raw) >= FULFILLMENTS_PER_ORDER:
            return cls(state="unknown")
        return cls(state="untracked")


class OrderNodeDisputes(OrderNode):
    """An order read with ORDERS_QUERY_DISPUTES: today's fields (as strict as main's) plus the two Lane O fields,
    parsed leniently into value-free summaries so that one odd order costs only its own dispute coverage."""
    disputes: OrderDisputes = Field(default=None, validate_default=True)
    fulfillments: OrderFulfilments = Field(default=None, validate_default=True)

    @field_validator("disputes", mode="before")
    @classmethod
    def _disputes(cls, raw: Any) -> OrderDisputes:
        return raw if isinstance(raw, OrderDisputes) else OrderDisputes.from_raw(raw)

    @field_validator("fulfillments", mode="before")
    @classmethod
    def _fulfillments(cls, raw: Any) -> OrderFulfilments:
        return raw if isinstance(raw, OrderFulfilments) else OrderFulfilments.from_raw(raw)


class DisputeReasonDetails(_Node):
    reason: str = Field(pattern=_ENUM_TEXT)


class DisputeOrderRef(_Node):
    legacyResourceId: str = Field(pattern=r"^[0-9]{1,20}$")


class ShopifyPaymentsDisputeNode(_Node):
    """One ``ShopifyPaymentsDispute`` (Lane O; field names and types unverified: needs a docs check)."""
    typename: Literal["ShopifyPaymentsDispute"] = Field(alias="__typename")
    id: str = Field(pattern=DISPUTE_GID)
    legacyResourceId: str = Field(pattern=r"^[0-9]{1,20}$")
    status: str = Field(pattern=_ENUM_TEXT)
    type: str = Field(pattern=_ENUM_TEXT)
    initiatedAt: AwareDatetime
    evidenceDueBy: Optional[str] = Field(default=None, pattern=_DATE_TEXT)
    evidenceSentOn: Optional[str] = Field(default=None, pattern=_DATE_TEXT)
    finalizedOn: Optional[str] = Field(default=None, pattern=_DATE_TEXT)
    amount: MoneyV2
    reasonDetails: DisputeReasonDetails
    order: Optional[DisputeOrderRef] = None


class OtherTypedNode(_Node):
    """A node of another type in the ``nodes`` answer: only its ``__typename`` was asked for."""
    typename: str = Field(alias="__typename", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


class DisputesData(_Node):
    """The answer to DISPUTES_QUERY: one entry per id asked, in order (null for an id the token cannot see)."""
    nodes: list[Optional[Annotated[Union[ShopifyPaymentsDisputeNode, OtherTypedNode],
                                   Field(union_mode="left_to_right")]]] = Field(max_length=DISPUTES_PER_REQUEST)


class OrdersPageInfo(_Node):
    hasNextPage: bool
    endCursor: Optional[str] = Field(default=None, max_length=1024)


class OrdersConnection(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[OrderNode] = Field(max_length=250)


class OrdersData(_Node):
    orders: OrdersConnection


class OrdersConnectionDisputes(_Node):
    pageInfo: OrdersPageInfo
    nodes: list[OrderNodeDisputes] = Field(max_length=250)


class OrdersDataDisputes(_Node):
    """The answer to ORDERS_QUERY_DISPUTES."""
    orders: OrdersConnectionDisputes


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

