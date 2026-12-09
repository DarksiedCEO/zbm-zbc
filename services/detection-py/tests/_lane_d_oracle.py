"""Independent ground-truth oracle for Lane D's planted broken-store-flow leaks (test-only helper).

Written by the Lane D tester from first principles of a Shopify storefront, not from the generator's code. It reads
only ``store.json`` (what a store read can see) and says which objects make a shopper's path break:

  - an OFFERED product (status ACTIVE and published to the Online Store) that no shopper can buy: every variant is
    inventory-tracked, at or below 0, with policy DENY                                  -> no_purchasable_variant
  - an offered product with a variant priced at 0.00                                     -> zero_or_missing_price
  - an offered product that requires a selling plan but has no selling plan group         -> unaddable_to_cart
  - a menu item (at any depth) of type PRODUCT whose product is absent or not offered, or of type COLLECTION whose
    collection is absent or not published                                                -> dead_link
  - a published collection listing a product that is ACTIVE but not published            -> dead_link

Each finding is (kind, frozenset of entity gids): the broken product/collection, plus the menu item for menu links
and the zero-priced variants for price faults. Revenue is recomputed from the orders: quantity x unit price of every
line whose SKU belongs to the broken product(s) (or, for a dead collection link, to the collection's products).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Finding:
    """One broken shopper path: its kind and the gids of every store object that makes it up."""

    kind: str
    entities: frozenset


def _offered(p: dict) -> bool:
    return p.get("status") == "ACTIVE" and p.get("publishedOnOnlineStore") is True


def _unbuyable(v: dict) -> bool:
    tracked = bool((v.get("inventoryItem") or {}).get("tracked"))
    return tracked and int(v.get("inventoryQuantity") or 0) <= 0 and v.get("inventoryPolicy") == "DENY"


def _menu_items(items: list) -> list:
    out = []
    for it in items or []:
        out.append(it)
        out.extend(_menu_items(it.get("items") or []))
    return out


def _product_findings(products: list) -> list:
    out = []
    for p in products:
        if not _offered(p):
            continue
        variants = p.get("variants") or []
        if variants and all(_unbuyable(v) for v in variants):
            out.append(Finding("no_purchasable_variant", frozenset({p["id"]})))
        zero = [v["id"] for v in variants if Decimal(v["price"]) == 0]
        if zero:
            out.append(Finding("zero_or_missing_price", frozenset({p["id"], *zero})))
        if p.get("requiresSellingPlan") and int((p.get("sellingPlanGroupsCount") or {}).get("count", 0)) == 0:
            out.append(Finding("unaddable_to_cart", frozenset({p["id"]})))
    return out


def find_leaks(store: dict) -> set:
    """Every broken shopper path in ``store`` (the parsed ``store.json``)."""
    products = {p["id"]: p for p in store["products"]}
    collections = {c["id"]: c for c in store["collections"]}
    found = set(_product_findings(store["products"]))
    for menu in store["menus"]:
        for it in _menu_items(menu.get("items") or []):
            rid, typ = it.get("resourceId"), it.get("type")
            if typ == "PRODUCT" and (rid not in products or not _offered(products[rid])):
                found.add(Finding("dead_link", frozenset({rid, it["id"]})))
            if typ == "COLLECTION" and (rid not in collections or not collections[rid].get("publishedOnOnlineStore")):
                found.add(Finding("dead_link", frozenset({rid, it["id"]})))
    for c in collections.values():
        if not c.get("publishedOnOnlineStore"):
            continue
        for node in (c.get("products") or {}).get("nodes") or []:
            p = products.get(node["id"])
            if p is not None and p.get("status") == "ACTIVE" and not p.get("publishedOnOnlineStore"):
                found.add(Finding("dead_link", frozenset({p["id"]})))
    return found


def skus_of(store: dict, history: dict, gid: str) -> set:
    """The SKUs that a broken product or collection takes off sale (deleted products come from history)."""
    products = {p["id"]: p for p in store["products"]}
    products.update({p["id"]: p for p in history.get("deletedProducts", [])})
    if gid in products:
        return {v["sku"] for v in products[gid]["variants"]}
    for c in store["collections"]:
        if c["id"] == gid:
            return {v["sku"] for n in c["products"]["nodes"] for v in products[n["id"]]["variants"]}
    return set()


def revenue(store: dict, skus: set) -> tuple[Decimal, int]:
    """(sum of quantity x unit price of order lines with these SKUs, number of orders with any of them)."""
    total = Decimal("0.00")
    orders = 0
    for o in store["orders"]:
        hit = False
        for li in o["lineItems"]["nodes"]:
            if li.get("sku") in skus:
                total += Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]) * li["quantity"]
                hit = True
        orders += hit
    return total, orders
