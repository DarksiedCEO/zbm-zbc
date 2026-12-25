"""Shopify catalog and navigation nodes -> ``zbm_schema.catalog.StoreCatalog`` (docs/rr/broken-store-flows.md).

Minimisation: only what the broken-store-flows checks need is kept. Per product: its numeric id, its handle (only
if it is plain ``[a-z0-9-]``), status, whether it is published to the Online Store (the URL itself is dropped) and
up to 50 variants (id, availability, price, inventory policy). Per collection: id, handle, product count. Per menu
item: id, menu handle, the first 64 printable characters of its title, type, depth, and the product/collection it
points at; for a link typed in as an address one word about where it leads, and never the address (typed_link.py).
Nothing about a customer exists in this data.

Conservative by rule, like the order translation: a part that was not read to its end is marked incomplete, never
padded. Products and collections are read one by one (red team GRE-1): one that the schema cannot hold (an absurd or
over-precise price) is left out, counted and named by its id, so that no link to it is called dead. When more than half
of a list cannot be read, the read is refused (STORE_RESPONSE_INVALID, ``refuse_when_most_are``).

Ids (AEGIS Gremlin ec2abca R2): every Shopify numeric id, from ``legacyResourceId`` or from a gid, goes through
``zbm_schema.catalog.canonical_numeric_id`` (leading zeros dropped), so ``"0001"`` and ``gid://.../Product/1`` are
one product. A ``legacyResourceId`` that is not a positive number leaves its record out, and the list incomplete; a gid that is not becomes an
unresolved target (or, for the menu item's own id, a dropped item that marks the menus incomplete).

Published (R4): ``onlineStoreUrl`` null OR blank counts as NOT published to the Online Store. Blank is defined once
(round 2), as ``zbm_schema.catalog.is_blank``: empty after removing whitespace and every non-printable/format
character. Shopify documents null for an unpublished product; a blank string is not a page a shopper can open, so
it is treated the same way (a link to it is a BSF-1 dead link) rather than as published.

Gaps (R1/R4): every counter is classified in ``zbm_schema.catalog`` (``CATALOG_GAP_SPECS`` / ``CATALOG_READ_STATS``),
including the gaps the catalog itself shows (``StoreCatalog.unchecked_counts``), and the translation refuses to
emit an unclassified one, so the coverage reason and the report's "Not checked" line cannot miss a counter.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from decimal import Decimal, InvalidOperation

from zbm_schema.catalog import (
    COLLECTION_PREFIX,
    HANDLE_MAX_CHARS,
    MAX_CATALOG_COLLECTIONS,
    MAX_CATALOG_MENU_ITEMS,
    MAX_CATALOG_PRODUCTS,
    MENU_ITEM_TITLE_MAX_CHARS,
    PRODUCT_PREFIX,
    CatalogCollection,
    CatalogMenuItem,
    CatalogProduct,
    CatalogVariant,
    StoreCatalog,
    canonical_numeric_id,
    check_counts_classified,
    is_blank,
    printable_label,
)

from . import shopify_models as m
from .reasons import StoreError
from .shopify_client import CatalogRead, ConnectionRead, refuse_when_most_are

_HANDLE = re.compile(r"[a-z0-9][a-z0-9-]*")
_MENU_ITEM_GID = re.compile(r"gid://shopify/MenuItem/([0-9]{1,20})")       # digits canonicalised after the match
_TARGET_GID = {"PRODUCT": (re.compile(r"gid://shopify/Product/([0-9]{1,20})"), "shopify-product-"),
               "COLLECTION": (re.compile(r"gid://shopify/Collection/([0-9]{1,20})"), "shopify-collection-")}


def _handle(raw: str) -> str | None:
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
    return printable_label(raw)[:MENU_ITEM_TITLE_MAX_CHARS]


def _legacy_id(raw: str) -> str:
    """A ``legacyResourceId`` in canonical form; one that names no positive number refuses the record."""
    canonical = canonical_numeric_id(raw)
    if canonical is None:
        raise StoreError("STORE_RESPONSE_INVALID")
    return canonical


def _gid_number(pattern: re.Pattern[str], raw: str | None) -> str | None:
    """The canonical number of a gid of the pattern's kind, or None."""
    match = pattern.fullmatch(raw or "")
    return canonical_numeric_id(match.group(1)) if match else None


def _published(url: str | None) -> bool:
    """Published to the Online Store: a non-blank onlineStoreUrl (module docstring, R4)."""
    return url is not None and not is_blank(url)


def _product(n: m.ProductNode) -> CatalogProduct:
    variants = [CatalogVariant(variant_id=f"shopify-variant-{_legacy_id(v.legacyResourceId)}",
                               available_for_sale=v.availableForSale, price_usd=_price(v.price),
                               inventory_policy=v.inventoryPolicy) for v in n.variants.nodes]
    if len({v.variant_id for v in variants}) != len(variants):
        raise ValueError("a variant id appears twice in the product")
    return CatalogProduct(product_id=f"shopify-product-{_legacy_id(n.legacyResourceId)}", handle=_handle(n.handle),
                          status=n.status, online_store_published=_published(n.onlineStoreUrl),
                          variants_complete=not n.variants.pageInfo.hasNextPage, variants=variants)


def _collection(n: m.CollectionNode) -> CatalogCollection:
    size = n.productsCount                      # nullable in the schema: unknown size, never "empty"
    return CatalogCollection(collection_id=f"shopify-collection-{_legacy_id(n.legacyResourceId)}",
                             handle=_handle(n.handle), products_count=size.count if size else 0,
                             products_count_exact=size is not None and size.precision == "EXACT")


def _one_by_one(read: ConnectionRead, make: Callable, name: Callable, prefix: str) -> tuple[list, list[str], int]:
    """(the records that can be judged, the ids of the others, how many others had not even an id). A record that comes
    twice, as when somebody edits the store while it is read, is one; two that differ are one that cannot be read."""
    held: dict[str, object] = {}
    bad = [prefix + i if i else "" for i in read.refused]
    for n in read.nodes:
        try:
            one = make(n)
        except (StoreError, ValueError):
            number = canonical_numeric_id(n.legacyResourceId)
            bad.append(prefix + number if number else "")
            continue
        if held.setdefault(name(one), one) != one:
            bad.append(name(one))
    known = dict.fromkeys(i for i in bad if i)
    return [one for i, one in held.items() if i not in known], list(known), bad.count("")


def _own_variants(products: list[CatalogProduct]) -> tuple[list[CatalogProduct], list[str]]:
    """A version that two products claim belongs to the first: the other's record cannot be right."""
    seen: set[str] = set()
    good, bad = [], []
    for p in products:
        ids = {v.variant_id for v in p.variants}
        (bad if ids & seen else good).append(p)
        seen |= ids
    return good, [p.product_id for p in bad]


def _flatten(menus: list[m.MenuNode]) -> tuple[list[CatalogMenuItem], Counter, bool]:
    """Menu items in read order (depth-first), up to the cap. Returns (items, counts, cap_reached)."""
    items: list[CatalogMenuItem] = []
    counts: Counter = Counter()
    seen: set[str] = set()

    def visit(item, menu_handle: str | None, depth: int) -> bool:
        if len(items) >= MAX_CATALOG_MENU_ITEMS:
            return False
        item_number = _gid_number(_MENU_ITEM_GID, item.id)
        if item_number is None or item_number in seen:              # no id, or that of another item
            counts["menu_items_bad_id"] += 1
        else:
            seen.add(item_number)
            target = None
            if item.type in _TARGET_GID:
                pattern, prefix = _TARGET_GID[item.type]
                number = _gid_number(pattern, item.resourceId)
                if number is None:
                    counts["menu_items_unresolved"] += 1
                else:
                    target = prefix + number
            items.append(CatalogMenuItem(menu_item_id=f"shopify-menu-item-{item_number}", menu_handle=menu_handle,
                                         title=_title(item.title), type=item.type, depth=depth, target_id=target,
                                         leads_to=item.leads_to, leads_to_handle=item.leads_to_handle))
        return all(visit(child, menu_handle, depth + 1) for child in getattr(item, "items", []))

    for menu in menus:
        handle = _handle(menu.handle)
        if not all(visit(item, handle, 1) for item in menu.items):
            return items, counts, True
    return items, counts, False


def translate_catalog(read: CatalogRead) -> tuple[StoreCatalog, dict]:
    """(the minimised catalog, aggregate counts for the coverage note)."""
    products, products_bad, nameless = _one_by_one(read.products, _product, lambda p: p.product_id, PRODUCT_PREFIX)
    products, claimed = _own_variants(products)
    products_bad += claimed
    collections, collections_bad, nameless_lists = _one_by_one(read.collections, _collection,
                                                               lambda c: c.collection_id, COLLECTION_PREFIX)
    for good, bad in ((products, len(products_bad) + nameless), (collections, len(collections_bad) + nameless_lists)):
        refuse_when_most_are(bad, len(good) + bad)
    menu_items, menu_counts, items_capped = _flatten(read.menus.nodes)
    # A menu item whose id is not a MenuItem gid is dropped, so the menu part is no longer the whole menu.
    menus_complete = read.menus.truncated_by is None and not items_capped and not menu_counts["menu_items_bad_id"]
    try:
        catalog = StoreCatalog(products_complete=read.products.truncated_by is None and not nameless,
                               collections_complete=read.collections.truncated_by is None and not nameless_lists,
                               menus_complete=menus_complete, products=products, collections=collections,
                               menu_items=menu_items, products_refused=products_bad[:MAX_CATALOG_PRODUCTS],
                               collections_refused=collections_bad[:MAX_CATALOG_COLLECTIONS])
    except ValueError:
        raise StoreError("STORE_RESPONSE_INVALID") from None
    counts = {
        "products_read": len(products),
        "products_truncated_by": read.products.truncated_by,
        "products_unreadable": len(products_bad) + nameless,
        "products_variants_over_cap": sum(not p.variants_complete for p in products),
        "collections_read": len(collections),
        "collections_truncated_by": read.collections.truncated_by,
        "collections_unreadable": len(collections_bad) + nameless_lists,
        "collections_without_count": sum(n.productsCount is None for n in read.collections.nodes),
        "menus_read": len(read.menus.nodes),
        "menus_truncated_by": read.menus.truncated_by,
        "menu_items_read": len(menu_items),
        "menu_items_capped": items_capped,
        "menu_items_unresolved": menu_counts["menu_items_unresolved"],
        "menu_items_bad_id": menu_counts["menu_items_bad_id"],
        **catalog.unchecked_counts(),
    }
    check_counts_classified(counts)
    return catalog, counts
