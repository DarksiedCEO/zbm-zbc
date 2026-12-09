"""TEST-ONLY: what Shopify's Admin API would answer the store connector's catalog queries (RrProducts, RrCollections,
RrMenus; store_connector/shopify_models.py) for a fake store written by Lane D's generator (``store.json``).

Lane D writes the store in Shopify's own field names; this keeps only the fields each connector query requests, in
the node shapes ``tests/_store_fakes.FakeShopify`` serves. ``history.json`` and ``manifest.json`` are never read here:
a store read cannot see them. No network, no clock.
"""

from __future__ import annotations

import json
from pathlib import Path

MENU_LEVELS = 3     # Shopify nests menu items at most 3 levels deep; the deepest level has no ``items`` field


def load_store(store_dir: Path) -> dict:
    """The generated ``store.json`` as a dict."""
    return json.loads((store_dir / "store.json").read_text(encoding="utf-8"))


def _variant(v: dict) -> dict:
    return {"legacyResourceId": v["legacyResourceId"], "availableForSale": v["availableForSale"],
            "price": v["price"], "inventoryPolicy": v["inventoryPolicy"]}


def _product(p: dict) -> dict:
    return {"legacyResourceId": p["legacyResourceId"], "handle": p["handle"], "status": p["status"],
            "onlineStoreUrl": p["onlineStoreUrl"],
            "variants": {"pageInfo": {"hasNextPage": False}, "nodes": [_variant(v) for v in p["variants"]]}}


def _collection(c: dict) -> dict:
    return {"legacyResourceId": c["legacyResourceId"], "handle": c["handle"],
            "productsCount": {"count": len(c["products"]["nodes"]), "precision": "EXACT"}}


def _menu_item(item: dict, level: int) -> dict:
    node = {"id": item["id"], "title": item["title"], "type": item["type"], "resourceId": item["resourceId"]}
    if level < MENU_LEVELS:
        node["items"] = [_menu_item(child, level + 1) for child in item["items"]]
    elif item["items"]:
        raise ValueError("a menu nested deeper than Shopify allows")
    return node


def admin_catalog(store: dict) -> dict:
    """{"products", "collections", "menus"}: the node lists the three catalog queries page through."""
    return {"products": [_product(p) for p in store["products"]],
            "collections": [_collection(c) for c in store["collections"]],
            "menus": [{"handle": m["handle"], "items": [_menu_item(i, 1) for i in m["items"]]}
                      for m in store["menus"]]}


def admin_orders(store: dict) -> list[dict]:
    """The store's orders: Lane D writes them in the connector's own ``OrderNode`` shape already."""
    return list(store["orders"])
