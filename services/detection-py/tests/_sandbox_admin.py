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


def _available(variant: dict) -> bool:
    """Shopify's availableForSale as the generator computes it: untracked, in stock, or selling past zero."""
    return (not variant["inventoryItem"]["tracked"]) or variant["inventoryQuantity"] > 0 \
        or variant["inventoryPolicy"] == "CONTINUE"


def _set_product(product: dict, field: str, value: object, host: str) -> None:
    if field == "status":
        product["status"] = value
    elif field == "online_store_published":
        product["publishedOnOnlineStore"] = value
        product["publishedAt"] = "2026-09-01T00:00:00Z" if value else None
    else:
        raise ValueError(f"no admin action for product field {field!r}")
    live = product["status"] == "ACTIVE" and product["publishedOnOnlineStore"]
    product["onlineStoreUrl"] = f"https://{host}/products/{product['handle']}" if live else None


def apply_by_hand(store: dict, plan: dict) -> dict:
    """A copy of ``store`` after a person made every change of an approved Lane B plan in the store's admin. Each
    change's ``current_value`` must be what the store shows (a person would stop otherwise). Only the fields Lane B's
    automatable options change are known; any other is refused, never guessed."""
    out = json.loads(json.dumps(store))
    products = {f"shopify-product-{p['legacyResourceId']}": p for p in out["products"]}
    variants = {f"shopify-variant-{v['legacyResourceId']}": v for p in out["products"] for v in p["variants"]}
    host = out["shop"]["primaryDomainHost"]
    for step in plan["steps"]:
        if step["kind"] != "change":
            raise ValueError("a plan with an open decision cannot be applied")
        for c in step["changes"]:
            if c["object_type"] == "product":
                p = products[c["object_id"]]
                shown = {"status": p["status"], "online_store_published": p["onlineStoreUrl"] is not None}
                if shown.get(c["field"]) != c["current_value"]:
                    raise ValueError(f"{c['object_id']} {c['field']} is not at the plan's current value")
                _set_product(p, c["field"], c["proposed_value"], host)
            elif c["object_type"] == "product_variant" and c["field"] == "inventory_policy":
                v = variants[c["object_id"]]
                if v["inventoryPolicy"] != c["current_value"]:
                    raise ValueError(f"{c['object_id']} inventory_policy is not at the plan's current value")
                v["inventoryPolicy"] = c["proposed_value"]
                v["availableForSale"] = _available(v)
            else:
                raise ValueError(f"no admin action for {c['object_type']} field {c['field']!r}")
    return out


def write_store(store: dict, store_dir: Path) -> Path:
    """Write ``store`` as ``store_dir/store.json`` (what a later read of the store would see)."""
    store_dir.mkdir(parents=True, exist_ok=True)
    (store_dir / "store.json").write_text(json.dumps(store, sort_keys=True, indent=2), encoding="utf-8")
    return store_dir
