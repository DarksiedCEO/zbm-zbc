"""Store catalog and navigation, minimised (docs/rr/broken-store-flows.md "Inputs").

The platform-agnostic shape the broken-store-flows agent reads. The Shopify connector fills it
(store_connector/catalog.py); nothing here is Shopify-specific beyond the status and menu-item vocabularies, which
are kept as the platform reports them. No customer data exists in a catalog; titles are display labels only and are
treated as untrusted text by every renderer.

Every list and string is bounded so the detect route's body limit can be computed (request_limits.py).
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .limits import HANDLE_PATTERN, Id
from .money import Money

MAX_CATALOG_PRODUCTS = 500
MAX_VARIANTS_PER_PRODUCT = 50
MAX_CATALOG_COLLECTIONS = 250
MAX_CATALOG_MENUS = 50
MAX_CATALOG_MENU_ITEMS = 500
MENU_ITEM_TITLE_MAX_CHARS = 64
MAX_MENU_DEPTH = 3
MAX_PRODUCTS_COUNT = 10**9
HANDLE_MAX_CHARS = 128

Handle = Annotated[str, StringConstraints(min_length=1, max_length=HANDLE_MAX_CHARS, pattern=HANDLE_PATTERN)]
MenuItemTitle = Annotated[str, StringConstraints(max_length=MENU_ITEM_TITLE_MAX_CHARS)]
ProductStatus = Literal["ACTIVE", "ARCHIVED", "DRAFT", "UNLISTED"]
InventoryPolicy = Literal["CONTINUE", "DENY"]
MenuItemType = Literal["ARTICLE", "BLOG", "CATALOG", "COLLECTION", "COLLECTIONS", "CUSTOMER_ACCOUNT_PAGE",
                       "FRONTPAGE", "HTTP", "METAOBJECT", "PAGE", "PRODUCT", "SEARCH", "SHOP_POLICY"]

PRODUCT_ID_PATTERN = r"^shopify-product-[0-9]{1,20}$"
VARIANT_ID_PATTERN = r"^shopify-variant-[0-9]{1,20}$"
COLLECTION_ID_PATTERN = r"^shopify-collection-[0-9]{1,20}$"
MENU_ITEM_ID_PATTERN = r"^shopify-menu-item-[0-9]{1,20}$"
TARGET_ID_PATTERN = r"^shopify-(product|collection)-[0-9]{1,20}$"


def _id(prefix: str, pattern: str):
    """An Id with its own prefix pattern and its exact longest length (prefix + 20 digits), so the detect route's
    body limit is not sized for 64-character ids that cannot occur."""
    return Annotated[Id, StringConstraints(max_length=len(prefix) + 20, pattern=pattern)]


ProductId = _id("shopify-product-", PRODUCT_ID_PATTERN)
VariantId = _id("shopify-variant-", VARIANT_ID_PATTERN)
CollectionId = _id("shopify-collection-", COLLECTION_ID_PATTERN)
MenuItemId = _id("shopify-menu-item-", MENU_ITEM_ID_PATTERN)
TargetId = _id("shopify-collection-", TARGET_ID_PATTERN)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CatalogVariant(_Strict):
    """One variant: whether the storefront sells it, at what price, and what happens when it is out of stock."""

    variant_id: VariantId
    available_for_sale: bool
    price_usd: Money
    inventory_policy: InventoryPolicy


class CatalogProduct(_Strict):
    """One product. ``variants_complete`` is false when the product has more variants than were read."""

    product_id: ProductId
    handle: Optional[Handle] = None
    status: ProductStatus
    online_store_published: bool
    variants_complete: bool
    variants: list[CatalogVariant] = Field(max_length=MAX_VARIANTS_PER_PRODUCT)

    @property
    def live(self) -> bool:
        """Browsable on the Online Store: ACTIVE and published there."""
        return self.status == "ACTIVE" and self.online_store_published

    @property
    def reachable_by_link(self) -> bool:
        """A direct link opens it: ACTIVE or UNLISTED, and published to the Online Store."""
        return self.status in ("ACTIVE", "UNLISTED") and self.online_store_published


class CatalogCollection(_Strict):
    collection_id: CollectionId
    handle: Optional[Handle] = None
    products_count: int = Field(ge=0, le=MAX_PRODUCTS_COUNT)
    products_count_exact: bool


class CatalogMenuItem(_Strict):
    """One navigation link, flattened from its menu (``depth`` 1 is a top-level item)."""

    menu_item_id: MenuItemId
    menu_handle: Optional[Handle] = None
    title: MenuItemTitle
    type: MenuItemType
    depth: int = Field(ge=1, le=MAX_MENU_DEPTH)
    # shopify-product-<n> / shopify-collection-<n> for PRODUCT / COLLECTION items whose resourceId parsed; else None
    target_id: Optional[TargetId] = None


class StoreCatalog(_Strict):
    """What was read of one store's catalog and navigation, and whether each part was read to its end."""

    products_complete: bool
    collections_complete: bool
    menus_complete: bool
    products: list[CatalogProduct] = Field(max_length=MAX_CATALOG_PRODUCTS)
    collections: list[CatalogCollection] = Field(max_length=MAX_CATALOG_COLLECTIONS)
    menu_items: list[CatalogMenuItem] = Field(max_length=MAX_CATALOG_MENU_ITEMS)

    @model_validator(mode="after")
    def _ids_are_unique(self):
        """Two rows under one id would make a link's target ambiguous: refused, never resolved to either."""
        for label, ids in (("product", [p.product_id for p in self.products]),
                           ("variant", [v.variant_id for p in self.products for v in p.variants]),
                           ("collection", [c.collection_id for c in self.collections]),
                           ("menu item", [i.menu_item_id for i in self.menu_items])):
            if len(ids) != len(set(ids)):
                raise ValueError(f"a {label} id appears twice in the catalog")
        return self
