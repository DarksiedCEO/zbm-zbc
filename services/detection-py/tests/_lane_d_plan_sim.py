"""An offline simulator of Lane D's load plan (test-only helper): applies the plan's steps, in order, to an empty
in-memory store and returns what a store read would then see, keyed by handle, so it can be compared with the
generator's ``store.json``. Executes nothing against any network or service.

It follows the plan format's own reference rules: a ``{"$ref": name}`` value must name something an EARLIER step
captured, otherwise ``PlanSimError``. Every product and collection must get an explicit publish or unpublish step
(new objects may be auto-published by Shopify, so silence is not an answer).
"""

from __future__ import annotations

from dataclasses import dataclass, field


class PlanSimError(AssertionError):
    """The plan cannot be applied as written."""


@dataclass
class SimStore:
    """What the plan would leave behind."""

    products: dict = field(default_factory=dict)       # handle -> dict
    collections: dict = field(default_factory=dict)    # handle -> dict
    menus: dict = field(default_factory=dict)          # handle -> list of item tuples
    deleted: set = field(default_factory=set)          # product handles deleted after the menus
    ids: dict = field(default_factory=dict)            # synthetic id -> ("product"|"collection", handle)


def _resolve(value: object, refs: dict) -> object:
    if isinstance(value, dict) and set(value) == {"$ref"}:
        name = value["$ref"]
        if name not in refs:
            raise PlanSimError(f"reference {name!r} used before any step captured it")
        return refs[name]
    if isinstance(value, dict):
        return {k: _resolve(v, refs) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, refs) for v in value]
    return value


def _menu_item(it: dict, sim: SimStore) -> tuple:
    target = it.get("resourceId")
    if target is not None:
        if target not in sim.ids:
            raise PlanSimError(f"menu item names an unknown object {target!r}")
        target = sim.ids[target][1]
    kids = tuple(_menu_item(k, sim) for k in it.get("items") or [])
    return (it["type"], it["title"], target, it.get("url"), tuple(it.get("tags") or []), kids)


def _apply(op: str, v: dict, sim: SimStore, captured: dict) -> None:
    if op == "collectionCreate":
        c = v["collection"]
        sim.collections[c["handle"]] = {"title": c["title"], "published": None, "products": set()}
        captured["id"] = ("collection", c["handle"])
    elif op == "productCreate":
        p = v["product"]
        sim.products[p["handle"]] = {"title": p["title"], "status": p["status"], "published": None,
                                     "requiresSellingPlan": p.get("requiresSellingPlan", False), "variants": {}}
        for cid in p.get("collectionsToJoin") or []:
            sim.collections[sim.ids[cid][1]]["products"].add(p["handle"])
        captured["id"] = ("product", p["handle"])
    elif op == "productVariantsBulkCreate":
        handle = sim.ids[v["productId"]][1]
        if v.get("strategy") != "REMOVE_STANDALONE_VARIANT":
            raise PlanSimError("variants created without removing the standalone default variant")
        for var in v["variants"]:
            qty = sum(q["availableQuantity"] for q in var.get("inventoryQuantities") or [])
            sim.products[handle]["variants"][var["inventoryItem"]["sku"]] = {
                "price": var["price"], "compareAtPrice": var.get("compareAtPrice"),
                "tracked": var["inventoryItem"].get("tracked"), "inventoryPolicy": var.get("inventoryPolicy"),
                "inventoryQuantity": qty,
                "options": sorted((o["optionName"], o["name"]) for o in var.get("optionValues") or [])}
    elif op in ("publishablePublish", "publishableUnpublish"):
        kind, handle = sim.ids[v["id"]]
        target = sim.products if kind == "product" else sim.collections
        target[handle]["published"] = op == "publishablePublish"
    elif op == "menuCreate":
        sim.menus[v["handle"]] = [_menu_item(it, sim) for it in v["items"]]
    elif op == "productDelete":
        sim.deleted.add(sim.ids[v["input"]["id"]][1])
    elif op not in ("locations", "publications"):
        raise PlanSimError(f"unknown operation {op!r}")


def simulate(plan: dict) -> SimStore:
    """Apply every step of ``plan`` (the parsed plan JSON) to an empty store."""
    sim = SimStore()
    refs: dict = {}
    for n, step in enumerate(plan["steps"], 1):
        if step["step"] != n:
            raise PlanSimError(f"steps out of order at {n}")
        v = _resolve(step["variables"], refs)
        captured: dict = {}
        _apply(step["operation"], v, sim, captured)
        for name, how in (step.get("captures") or {}).items():
            if name in refs:
                raise PlanSimError(f"{name!r} captured twice")
            if "id" in captured:
                synthetic = f"sim://{captured['id'][0]}/{captured['id'][1]}"
                sim.ids[synthetic] = captured["id"]
            else:
                synthetic = f"sim://{name}"
            refs[name] = synthetic
    return sim


def expected_from_store(store: dict, history: dict) -> SimStore:
    """The same view built straight from the generator's files, for comparison."""
    want = SimStore()
    by_id: dict = {}
    for p in list(store["products"]) + list(history.get("deletedProducts", [])):
        by_id[p["id"]] = p["handle"]
        want.products[p["handle"]] = {
            "title": p["title"], "status": p["status"], "published": p["publishedOnOnlineStore"],
            "requiresSellingPlan": p["requiresSellingPlan"],
            "variants": {v["sku"]: {"price": v["price"], "compareAtPrice": v["compareAtPrice"],
                                    "tracked": v["inventoryItem"]["tracked"], "inventoryPolicy": v["inventoryPolicy"],
                                    "inventoryQuantity": v["inventoryQuantity"],
                                    "options": sorted((o["name"], o["value"]) for o in v["selectedOptions"])}
                         for v in p["variants"]}}
    for p in history.get("deletedProducts", []):
        want.deleted.add(p["handle"])
    for c in store["collections"]:
        by_id[c["id"]] = c["handle"]
        want.collections[c["handle"]] = {"title": c["title"], "published": c["publishedOnOnlineStore"],
                                         "products": {by_id[n["id"]] for n in c["products"]["nodes"]}}

    def item(it: dict) -> tuple:
        rid = it.get("resourceId")
        return (it["type"], it["title"], by_id.get(rid, rid) if rid else None, it.get("url"),
                tuple(it.get("tags") or []), tuple(item(k) for k in it.get("items") or []))

    for m in store["menus"]:
        want.menus[m["handle"]] = [item(it) for it in m["items"]]
    return want
