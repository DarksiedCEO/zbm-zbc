"""Strict models of the files the generator writes (``store.json``, ``history.json``, ``manifest.json``).

Field names follow Shopify Admin GraphQL (API 2026-10) wherever Shopify has the field: ``Product.handle``,
``status``, ``requiresSellingPlan``, ``sellingPlanGroupsCount``, ``publishedAt``; ``ProductVariant.price``,
``compareAtPrice``, ``availableForSale``, ``inventoryPolicy``, ``inventoryQuantity``, ``inventoryItem.tracked``,
``selectedOptions``; ``Collection.products``; ``MenuItem.type``/``url``/``resourceId``/``tags``/``items``. Two
names are ZBM's own and documented as such:

- ``publishedOnOnlineStore`` is the GraphQL alias the reader uses for
  ``publishedOnPublication(publicationId: <Online Store publication>)`` on products and collections;
- ``productOptions`` mirrors ``ProductCreateInput.productOptions`` (``OptionCreateInput``: name, values[].name).

Orders are exactly ``store_connector.shopify_models.OrderNode`` (the connector's own model validates them).
Money is a ``Decimal`` written as a string with two decimals, never a float. Every model refuses unknown fields.
"""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

STORE_FORMAT = "zbm-sandbox-store/v1"
HISTORY_FORMAT = "zbm-sandbox-history/v1"
MANIFEST_FORMAT = "zbm-sandbox-manifest/v1"
LEAK_FAMILY = "broken_store_flows"

MONEY_PATTERN = r"^(0|[1-9][0-9]{0,8})\.[0-9]{2}$"
GID_PATTERN = r"^gid://shopify/(Product|ProductVariant|Collection|Menu|MenuItem|Location)/[0-9]{1,20}$"
HANDLE_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
FAKE_PHONE_PATTERN = r"^\+1-[0-9]{3}-555-01[0-9]{2}$"
FAKE_EMAIL_PATTERN = r"^[a-z0-9.-]+@[a-z0-9.-]*example\.com$"

ProductStatus = Literal["ACTIVE", "ARCHIVED", "DRAFT", "UNLISTED"]
InventoryPolicy = Literal["CONTINUE", "DENY"]
MenuItemType = Literal["COLLECTION", "HTTP", "PRODUCT"]

LeakKind = Literal["no_purchasable_variant", "zero_or_missing_price", "dead_link", "unaddable_to_cart"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Count(_Strict):
    """Shopify's ``Count`` object."""

    count: int = Field(ge=0, le=10**6)
    precision: Literal["EXACT"]


class InventoryItem(_Strict):
    """The part of ``InventoryItem`` the leak checks need."""

    tracked: bool


class SelectedOption(_Strict):
    """``ProductVariant.selectedOptions`` entry."""

    name: str = Field(min_length=1, max_length=255)
    value: str = Field(min_length=1, max_length=255)


class Variant(_Strict):
    """A product variant as read from the store."""

    id: str = Field(pattern=GID_PATTERN)
    legacyResourceId: str = Field(pattern=r"^[0-9]{1,20}$")
    sku: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    price: str = Field(pattern=MONEY_PATTERN)
    compareAtPrice: str | None = Field(default=None, pattern=MONEY_PATTERN)
    availableForSale: bool
    inventoryPolicy: InventoryPolicy
    inventoryQuantity: int = Field(ge=0, le=10**6)
    inventoryItem: InventoryItem
    selectedOptions: list[SelectedOption] = Field(min_length=1, max_length=3)


class OptionValue(_Strict):
    """``OptionValueCreateInput`` (name only)."""

    name: str = Field(min_length=1, max_length=255)


class ProductOption(_Strict):
    """``OptionCreateInput`` (name and values)."""

    name: str = Field(min_length=1, max_length=255)
    values: list[OptionValue] = Field(min_length=1, max_length=100)


class Product(_Strict):
    """A product as read from the store, with all of its variants."""

    id: str = Field(pattern=GID_PATTERN)
    legacyResourceId: str = Field(pattern=r"^[0-9]{1,20}$")
    handle: str = Field(pattern=HANDLE_PATTERN, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    status: ProductStatus
    vendor: str = Field(min_length=1, max_length=255)
    productType: str = Field(max_length=255)
    tags: list[str] = Field(max_length=50)
    requiresSellingPlan: bool
    sellingPlanGroupsCount: Count
    publishedOnOnlineStore: bool
    publishedAt: AwareDatetime | None = None
    # Shopify's Product.onlineStoreUrl: set only when the product is visible on the Online Store (read by the
    # catalog read path proposed in the broken-store-flows lane). Here: ACTIVE and published -> a URL under the fake
    # shop's example.com host, otherwise null.
    onlineStoreUrl: str | None = Field(default=None, pattern=r"^https://[a-z0-9-]+\.example\.com/products/[a-z0-9-]+$")
    productOptions: list[ProductOption] = Field(min_length=1, max_length=3)
    variants: list[Variant] = Field(min_length=1, max_length=100)


class NodeRef(_Strict):
    """A ``{ id }`` node in a connection."""

    id: str = Field(pattern=GID_PATTERN)


class ProductNodes(_Strict):
    """``Collection.products`` read as ``nodes { id }``."""

    nodes: list[NodeRef] = Field(max_length=1000)


class Collection(_Strict):
    """A manual collection as read from the store."""

    id: str = Field(pattern=GID_PATTERN)
    legacyResourceId: str = Field(pattern=r"^[0-9]{1,20}$")
    handle: str = Field(pattern=HANDLE_PATTERN, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    publishedOnOnlineStore: bool
    products: ProductNodes


class MenuItem(_Strict):
    """A navigation menu item. ``resourceId`` names a product or collection; ``url`` is set for HTTP items."""

    id: str = Field(pattern=GID_PATTERN)
    title: str = Field(min_length=1, max_length=255)
    type: MenuItemType
    url: str | None = Field(default=None, max_length=2048)
    resourceId: str | None = Field(default=None, pattern=GID_PATTERN)
    tags: list[str] = Field(max_length=10)
    items: list["MenuItem"] = Field(max_length=50)


class Menu(_Strict):
    """A navigation menu."""

    id: str = Field(pattern=GID_PATTERN)
    handle: str = Field(pattern=HANDLE_PATTERN, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    items: list[MenuItem] = Field(max_length=50)


class Location(_Strict):
    """The store's single stocking location."""

    id: str = Field(pattern=GID_PATTERN)
    name: str = Field(min_length=1, max_length=255)


class Shop(_Strict):
    """The fake shop. Its host is under example.com; it is never a real shop."""

    name: str = Field(min_length=1, max_length=255)
    primaryDomainHost: str = Field(pattern=r"^[a-z0-9-]+\.example\.com$")
    currencyCode: Literal["USD"]
    contactEmail: str = Field(pattern=FAKE_EMAIL_PATTERN)
    phone: str = Field(pattern=FAKE_PHONE_PATTERN)


class FakeClient(_Strict):
    """The fake ZBM client who owns the fake shop."""

    client_id: str = Field(pattern=r"^fake-client-[0-9]{1,10}$")
    owner_name: str = Field(min_length=1, max_length=255)
    email: str = Field(pattern=FAKE_EMAIL_PATTERN)
    phone: str = Field(pattern=FAKE_PHONE_PATTERN)


class StoreSnapshot(_Strict):
    """``store.json``: what a reader of the (fake or sandbox) store sees. Orders are validated separately with the
    store connector's ``OrderNode`` so this model keeps them as plain mappings."""

    fixture_note: str = Field(alias="_fixture_note", min_length=1)
    format: Literal["zbm-sandbox-store/v1"]
    seed: int = Field(ge=0, le=2**32 - 1)
    client: FakeClient
    shop: Shop
    locations: list[Location] = Field(min_length=1, max_length=1)
    collections: list[Collection] = Field(max_length=1000)
    products: list[Product] = Field(max_length=5000)
    menus: list[Menu] = Field(max_length=50)
    orders: list[dict] = Field(max_length=5000)


class StoreHistory(_Strict):
    """``history.json``: what happened to the store that a read cannot show. Products listed here existed, were
    linked from a menu, and were then deleted; the loader recreates and deletes them to reproduce the dead link.
    A detector must never read this file."""

    fixture_note: str = Field(alias="_fixture_note", min_length=1)
    format: Literal["zbm-sandbox-history/v1"]
    seed: int = Field(ge=0, le=2**32 - 1)
    deletedProducts: list[Product] = Field(max_length=500)


class EntityRef(_Strict):
    """One store object a leak or control is about."""

    type: Literal["Product", "ProductVariant", "Collection", "MenuItem"]
    id: str = Field(pattern=GID_PATTERN)
    handle: str | None = None
    sku: str | None = None


class LeakRecord(_Strict):
    """One planted leak (the ground truth a detector is graded against)."""

    leak_id: str = Field(pattern=r"^L[0-9]{3}$")
    kind: LeakKind
    subtype: str = Field(pattern=r"^[a-z_]{3,64}$")
    entities: list[EntityRef] = Field(min_length=1, max_length=10)
    linked_from: list[EntityRef] = Field(max_length=10)
    why: str = Field(min_length=1)
    affected_skus: list[str] = Field(max_length=100)
    orders_with_affected_skus: int = Field(ge=0)
    historic_revenue_usd: str = Field(pattern=MONEY_PATTERN)


class ControlRecord(_Strict):
    """One planted look-alike that is NOT a leak (a detector that flags it has a false positive)."""

    control_id: str = Field(pattern=r"^C[0-9]{3}$")
    subtype: str = Field(pattern=r"^[a-z_]{3,64}$")
    entities: list[EntityRef] = Field(min_length=1, max_length=10)
    why_not_a_leak: str = Field(min_length=1)


class Manifest(_Strict):
    """``manifest.json``: ground truth for graders and tests. Never given to a detector."""

    fixture_note: str = Field(alias="_fixture_note", min_length=1)
    format: Literal["zbm-sandbox-manifest/v1"]
    leak_family: Literal["broken_store_flows"]
    seed: int = Field(ge=0, le=2**32 - 1)
    config: dict
    store_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    history_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    orders_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    leaks: list[LeakRecord]
    controls: list[ControlRecord]
    counts: dict[str, int]
