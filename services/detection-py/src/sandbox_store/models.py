"""Strict models of the files the generator writes (``store.json``, ``history.json``, ``manifest.json``).

Field names follow Shopify Admin GraphQL (API 2026-10) wherever Shopify has the field: ``Product.handle``,
``status``, ``requiresSellingPlan``, ``sellingPlanGroupsCount``, ``publishedAt``; ``ProductVariant.price``,
``compareAtPrice``, ``availableForSale``, ``inventoryPolicy``, ``inventoryQuantity``, ``inventoryItem.tracked``,
``selectedOptions``; ``Collection.products``; ``MenuItem.type``/``url``/``resourceId``/``tags``/``items``. Two
names are ZBM's own and documented as such:

- ``publishedOnOnlineStore`` is the GraphQL alias the reader uses for
  ``publishedOnPublication(publicationId: <Online Store publication>)`` on products and collections;
- ``productOptions`` mirrors ``ProductCreateInput.productOptions`` (``OptionCreateInput``: name, values[].name).

Orders are exactly ``store_connector.shopify_models.OrderNode`` (the connector's own model validates them), and
every line's SKU must be a generator ``FAKE-`` SKU. Money is a ``Decimal`` written as a string with two decimals,
never a float. Every model refuses unknown fields.

The models also hold the cross-field rules a reader of the files relies on, so every file is checked before use:
a variant's ``selectedOptions`` name exactly the product's options in order and use only their values, no two
variants share an option combination, a collection lists only products of the store, an HTTP menu item has an
``example.com`` http(s) url and no resource, and any other menu item names a resource and has no url.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from store_connector.shopify_models import OrderNode

STORE_FORMAT = "zbm-sandbox-store/v1"
HISTORY_FORMAT = "zbm-sandbox-history/v1"
MANIFEST_FORMAT = "zbm-sandbox-manifest/v1"
LEAK_FAMILY = "broken_store_flows"

MONEY_PATTERN = r"^(0|[1-9][0-9]{0,8})\.[0-9]{2}$"
GID_PATTERN = r"^gid://shopify/(Product|ProductVariant|Collection|Menu|MenuItem|Location)/[0-9]{1,20}$"
HANDLE_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"
FAKE_PHONE_PATTERN = r"^\+1-[0-9]{3}-555-01[0-9]{2}$"
# Exactly example.com or a subdomain of it: "@example.com" or "@x.example.com", never "@notexample.com".
FAKE_EMAIL_PATTERN = r"^[a-z0-9._%+-]+@([a-z0-9-]+\.)*example\.com$"
# An HTTP menu item's url: http(s) to example.com or a subdomain, with an optional plain path. No javascript:,
# data:, userinfo, port, query or fragment.
FAKE_URL_PATTERN = r"^https?://([a-z0-9-]+\.)*example\.com(/[A-Za-z0-9._~%/-]*)?$"
FAKE_SKU_PATTERN = r"^FAKE-[0-9]{4,5}-[0-9]{1,3}$"
# One source of truth for how many items a menu (and a menu item's children) may hold; the generator refuses a
# configuration whose planted menu items would not fit.
MAX_MENU_ITEMS = 50
MAX_ORDERS = 1000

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

    @model_validator(mode="after")
    def _variants_match_options(self) -> "Product":
        names = [option.name for option in self.productOptions]
        if len(set(names)) != len(names):
            raise ValueError(f"product {self.handle}: an option name repeats")
        allowed = {}
        for option in self.productOptions:
            values = [value.name for value in option.values]
            if len(set(values)) != len(values):
                raise ValueError(f"product {self.handle}: option {option.name!r} repeats a value")
            allowed[option.name] = set(values)
        combos, ids, skus = set(), set(), set()
        for variant in self.variants:
            if [o.name for o in variant.selectedOptions] != names:
                raise ValueError(f"product {self.handle}: variant {variant.sku} options are not {names}")
            for o in variant.selectedOptions:
                if o.value not in allowed[o.name]:
                    raise ValueError(f"product {self.handle}: variant {variant.sku} uses {o.name}={o.value!r}, "
                                     "which productOptions does not list")
            combo = tuple(o.value for o in variant.selectedOptions)
            if combo in combos or variant.id in ids or variant.sku in skus:
                raise ValueError(f"product {self.handle}: two variants share an option combination, id or sku")
            combos.add(combo)
            ids.add(variant.id)
            skus.add(variant.sku)
        return self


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
    url: str | None = Field(default=None, max_length=2048, pattern=FAKE_URL_PATTERN)
    resourceId: str | None = Field(default=None, pattern=GID_PATTERN)
    tags: list[str] = Field(max_length=10)
    items: list["MenuItem"] = Field(max_length=MAX_MENU_ITEMS)

    @model_validator(mode="after")
    def _target_matches_type(self) -> "MenuItem":
        if self.type == "HTTP" and (self.url is None or self.resourceId is not None):
            raise ValueError(f"menu item {self.id}: an HTTP item has a url and no resourceId")
        if self.type != "HTTP" and (self.resourceId is None or self.url is not None):
            raise ValueError(f"menu item {self.id}: a {self.type} item has a resourceId and no url")
        return self


class Menu(_Strict):
    """A navigation menu."""

    id: str = Field(pattern=GID_PATTERN)
    handle: str = Field(pattern=HANDLE_PATTERN, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    items: list[MenuItem] = Field(max_length=MAX_MENU_ITEMS)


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
    """``store.json``: what a reader of the (fake or sandbox) store sees. Orders are the store connector's own
    ``OrderNode`` (no customer fields exist in it), each line carrying a generator ``FAKE-`` SKU."""

    fixture_note: str = Field(alias="_fixture_note", min_length=1)
    format: Literal["zbm-sandbox-store/v1"]
    seed: int = Field(ge=0, le=2**32 - 1)
    client: FakeClient
    shop: Shop
    locations: list[Location] = Field(min_length=1, max_length=1)
    collections: list[Collection] = Field(max_length=1000)
    products: list[Product] = Field(max_length=5000)
    menus: list[Menu] = Field(max_length=50)
    orders: list[OrderNode] = Field(max_length=MAX_ORDERS)

    @model_validator(mode="after")
    def _references_hold(self) -> "StoreSnapshot":
        products = {product.id for product in self.products}
        if len(products) != len(self.products):
            raise ValueError("a product id repeats")
        if len({coll.id for coll in self.collections}) != len(self.collections):
            raise ValueError("a collection id repeats")
        skus = [variant.sku for product in self.products for variant in product.variants]
        if len(set(skus)) != len(skus):
            raise ValueError("a variant sku repeats across products")
        for coll in self.collections:
            members = [node.id for node in coll.products.nodes]
            ghosts = sorted(set(members) - products)
            if ghosts:
                raise ValueError(f"collection {coll.handle} lists {ghosts[0]}, which is not a product of the store")
            if len(set(members)) != len(members):
                raise ValueError(f"collection {coll.handle} lists a product twice")
        for order in self.orders:
            for line in order.lineItems.nodes:
                if line.sku is None or re.fullmatch(FAKE_SKU_PATTERN, line.sku) is None:
                    raise ValueError(f"order {order.legacyResourceId} has a line whose sku is not a FAKE- sku")
                price = line.originalUnitPriceSet.shopMoney
                if price.currencyCode != order.currencyCode or re.fullmatch(MONEY_PATTERN, price.amount) is None:
                    raise ValueError(f"order {order.legacyResourceId} has a line priced {price.amount} "
                                     f"{price.currencyCode}; lines are non-negative two-decimal {order.currencyCode}")
            if order.currencyCode != "USD":
                raise ValueError(f"order {order.legacyResourceId} is not in USD")
        return self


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


class ManifestLeakCounts(_Strict):
    """How many leaks of each kind the generator was asked to plant."""

    no_purchasable_variant: int = Field(ge=0, le=10**4)
    zero_or_missing_price: int = Field(ge=0, le=10**4)
    dead_link: int = Field(ge=0, le=10**4)
    unaddable_to_cart: int = Field(ge=0, le=10**4)


class ManifestConfig(_Strict):
    """The generator configuration recorded in the manifest (``GeneratorConfig.as_record``). With the manifest's
    seed it is enough to regenerate the store byte for byte, which is how ``plan`` proves its input."""

    clean_products: int = Field(ge=0, le=10**6)
    orders: int = Field(ge=0, le=10**6)
    controls: bool
    leaks: ManifestLeakCounts
    # Lane H: the planted leaks a person has since repaired (``generate --repair``); written only when there are some,
    # so a store without repairs keeps its exact bytes, and passed back to the generator when regenerating.
    repairs: list[Annotated[str, StringConstraints(pattern=r"^L[0-9]{3}$")]] | None = Field(default=None, max_length=50)


class Manifest(_Strict):
    """``manifest.json``: ground truth for graders and tests. Never given to a detector."""

    fixture_note: str = Field(alias="_fixture_note", min_length=1)
    format: Literal["zbm-sandbox-manifest/v1"]
    leak_family: Literal["broken_store_flows"]
    seed: int = Field(ge=0, le=2**32 - 1)
    config: ManifestConfig
    store_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    history_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    orders_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    leaks: list[LeakRecord]
    controls: list[ControlRecord]
    counts: dict[str, int]
