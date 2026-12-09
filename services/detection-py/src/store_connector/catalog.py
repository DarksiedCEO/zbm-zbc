"""Shopify catalog and navigation nodes -> ``zbm_schema.catalog.StoreCatalog`` (docs/rr/broken-store-flows.md).

Minimisation: only what the broken-store-flows checks need is kept. Per product: its numeric id, its handle (only
if it is plain ``[a-z0-9-]``), status, whether it is published to the Online Store (the URL itself is dropped) and
up to 50 variants (id, availability, price, inventory policy). Per collection: id, handle, product count. Per menu
item: id, menu handle, the first 64 printable characters of its title, type, depth, and the product/collection it
points at. Nothing about a customer exists in this data.

Conservative by rule, like the order translation: a part that was not read to its end is marked incomplete, never
padded; a value the schema cannot hold (a non-USD or over-precise price) refuses the whole read
(STORE_RESPONSE_INVALID), because a catalog with a hole in it would turn into wrong findings.
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Optional

from zbm_schema.catalog import (
    HANDLE_MAX_CHARS,
    MAX_CATALOG_MENU_ITEMS,
    MENU_ITEM_TITLE_MAX_CHARS,
    CatalogCollection,
    CatalogMenuItem,
    CatalogProduct,
    CatalogVariant,
    StoreCatalog,
)

from . import shopify_models as m
from .reasons import StoreError
from .shopify_client import CatalogRead

_HANDLE = re.compile(r"[a-z0-9][a-z0-9-]*")
_MENU_ITEM_GID = re.compile(r"gid://shopify/MenuItem/([0-9]{1,20})")
_TARGET_GID = {"PRODUCT": (re.compile(r"gid://shopify/Product/([0-9]{1,20})"), "shopify-product-"),
               "COLLECTION": (re.compile(r"gid://shopify/Collection/([0-9]{1,20})"), "shopify-collection-")}


def _handle(raw: str) -> Optional[str]:
    return raw if len(raw) <= HANDLE_MAX_CHARS and _HANDLE.fullmatch(raw) else None


def _price(raw: str) -> Decimal:
    """A variant price as exact cents. The preflight already checked the shop currency is USD."""
    try:
        d = Decimal(raw)
    except InvalidOperation:
        raise StoreError("STORE_RESPONSE_INVALID") from None
    if d < 0 or d.as_tuple().exponent < -2:
        raise StoreError("STORE_RESPONSE_INVALID")
    return d.quantize(Decimal("0.01"))


def _title(raw: str) -> str:
    """A display label: control and other non-printable characters become spaces, then the first 64 kept."""
    return "".join(ch if ch.isprintable() else " " for ch in raw)[:MENU_ITEM_TITLE_MAX_CHARS]


def _products(nodes: list[m.ProductNode]) -> tuple[list[CatalogProduct], int]:
    out: list[CatalogProduct] = []
    over_cap = 0
    for n in nodes:
        complete = not n.variants.pageInfo.hasNextPage
        if not complete:
            over_cap += 1
        variants = [CatalogVariant(variant_id=f"shopify-variant-{v.legacyResourceId}",
                                   available_for_sale=v.availableForSale, price_usd=_price(v.price),
                                   inventory_policy=v.inventoryPolicy) for v in n.variants.nodes]
        out.append(CatalogProduct(product_id=f"shopify-product-{n.legacyResourceId}", handle=_handle(n.handle),
                                  status=n.status, online_store_published=n.onlineStoreUrl is not None,
                                  variants_complete=complete, variants=variants))
    return out, over_cap


def _collections(nodes: list[m.CollectionNode]) -> tuple[list[CatalogCollection], int]:
    out: list[CatalogCollection] = []
    no_count = 0
    for n in nodes:
        if n.productsCount is None:
            no_count += 1                       # nullable in the schema: unknown size, never "empty"
            count, exact = 0, False
        else:
            count, exact = n.productsCount.count, n.productsCount.precision == "EXACT"
        out.append(CatalogCollection(collection_id=f"shopify-collection-{n.legacyResourceId}",
                                     handle=_handle(n.handle), products_count=count, products_count_exact=exact))
    return out, no_count


def _flatten(menus: list[m.MenuNode]) -> tuple[list[CatalogMenuItem], Counter, bool]:
    """Menu items in read order (depth-first), up to the cap. Returns (items, counts, cap_reached)."""
    items: list[CatalogMenuItem] = []
    counts: Counter = Counter()

    def visit(item, menu_handle: Optional[str], depth: int) -> bool:
        if len(items) >= MAX_CATALOG_MENU_ITEMS:
            return False
        idm = _MENU_ITEM_GID.fullmatch(item.id)
        if idm is None:
            counts["menu_items_bad_id"] += 1
        else:
            target = None
            if item.type in _TARGET_GID:
                pattern, prefix = _TARGET_GID[item.type]
                tm = pattern.fullmatch(item.resourceId or "")
                if tm is None:
                    counts["menu_items_unresolved"] += 1
                else:
                    target = prefix + tm.group(1)
            items.append(CatalogMenuItem(menu_item_id=f"shopify-menu-item-{idm.group(1)}", menu_handle=menu_handle,
                                         title=_title(item.title), type=item.type, depth=depth, target_id=target))
        return all(visit(child, menu_handle, depth + 1) for child in getattr(item, "items", []))

    for menu in menus:
        handle = _handle(menu.handle)
        if not all(visit(item, handle, 1) for item in menu.items):
            return items, counts, True
    return items, counts, False


def translate_catalog(read: CatalogRead) -> tuple[StoreCatalog, dict]:
    """(the minimised catalog, aggregate counts for the coverage note)."""
    products, variants_over_cap = _products(read.products.nodes)
    collections, collections_no_count = _collections(read.collections.nodes)
    menu_items, menu_counts, items_capped = _flatten(read.menus.nodes)
    # A menu item whose id is not a MenuItem gid is dropped, so the menu part is no longer the whole menu.
    menus_complete = read.menus.truncated_by is None and not items_capped and not menu_counts["menu_items_bad_id"]
    try:
        catalog = StoreCatalog(products_complete=read.products.truncated_by is None,
                               collections_complete=read.collections.truncated_by is None,
                               menus_complete=menus_complete, products=products, collections=collections,
                               menu_items=menu_items)
    except ValueError:
        raise StoreError("STORE_RESPONSE_INVALID") from None
    counts = {
        "products_read": len(products),
        "products_truncated_by": read.products.truncated_by,
        "products_variants_over_cap": variants_over_cap,
        "collections_read": len(collections),
        "collections_truncated_by": read.collections.truncated_by,
        "collections_without_count": collections_no_count,
        "menus_read": len(read.menus.nodes),
        "menus_truncated_by": read.menus.truncated_by,
        "menu_items_read": len(menu_items),
        "menu_items_capped": items_capped,
        "menu_items_unresolved": menu_counts["menu_items_unresolved"],
        "menu_items_bad_id": menu_counts["menu_items_bad_id"],
    }
    return catalog, counts
