"""Sandbox loader (Lane D, piece 2): a generated fake store -> a PLAN of Shopify Admin GraphQL operations.

The plan is a JSON file. Building it executes nothing: this module has no network client, reads no credential and
sends nothing. A separate, human-approved step may apply the plan later; until then it is inert data.

Only one target is accepted: ``ra4p-patbtc-gs.myshopify.com`` (the founder-approved free sandbox PreviewStore).
Any other shop domain, a handle without the domain, a different case, whitespace or a non-string is refused
(``PlanRefused``). Only generator fake data is accepted as input: every product must be titled ``FAKE ...`` and
tagged ``zbm-fake``, and the shop's host must be under example.com.

Operations (Admin GraphQL API 2026-10; names and argument types checked against shopify.dev on 2026-12-08):
``locations``, ``publications`` (lookups), ``collectionCreate(collection: CollectionCreateInput)``,
``productCreate(product: ProductCreateInput)`` with ``productOptions`` and ``collectionsToJoin``,
``productVariantsBulkCreate(productId, strategy: REMOVE_STANDALONE_VARIANT, variants)`` (Shopify's documented way
to create all variants of a new product), ``publishablePublish`` / ``publishableUnpublish(id, input:
[PublicationInput!]!)``, ``menuCreate(title, handle, items: [MenuItemCreateInput!]!)`` and
``productDelete(input: ProductDeleteInput!, synchronous: true)``.

Ids that only exist after an earlier step are written as ``{"$ref": "<name>"}``; the step that produces a name
lists it under ``captures`` (a ``path`` into that step's response, or for a lookup a ``list`` with a ``where``
filter that must match exactly one node). ``validate_plan`` checks that every reference is captured earlier.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from store_connector.shop_domain import ShopDomainError, shop_handle

from . import canonical
from . import models as sm

ALLOWED_SHOP = "ra4p-patbtc-gs.myshopify.com"
PLAN_FORMAT = "zbm-sandbox-plan/v1"
API_VERSION = "2026-10"
ONLINE_STORE_TITLE = "Online Store"

LOCATIONS_QUERY = "query ZbmSandboxLocations { locations(first: 2) { nodes { id name } } }"
PUBLICATIONS_QUERY = "query ZbmSandboxPublications { publications(first: 25) { nodes { id catalog { title } } } }"
COLLECTION_CREATE = (
    "mutation ZbmSandboxCollectionCreate($collection: CollectionCreateInput!) { "
    "collectionCreate(collection: $collection) { collection { id handle } userErrors { field message } } }")
PRODUCT_CREATE = (
    "mutation ZbmSandboxProductCreate($product: ProductCreateInput!) { "
    "productCreate(product: $product) { product { id handle } userErrors { field message } } }")
VARIANTS_CREATE = (
    "mutation ZbmSandboxVariantsCreate($productId: ID!, $strategy: ProductVariantsBulkCreateStrategy, "
    "$variants: [ProductVariantsBulkInput!]!) { productVariantsBulkCreate(productId: $productId, "
    "strategy: $strategy, variants: $variants) { productVariants { id sku } userErrors { field message } } }")
PUBLISH = (
    "mutation ZbmSandboxPublish($id: ID!, $input: [PublicationInput!]!) { "
    "publishablePublish(id: $id, input: $input) { userErrors { field message } } }")
UNPUBLISH = (
    "mutation ZbmSandboxUnpublish($id: ID!, $input: [PublicationInput!]!) { "
    "publishableUnpublish(id: $id, input: $input) { userErrors { field message } } }")
MENU_CREATE = (
    "mutation ZbmSandboxMenuCreate($title: String!, $handle: String!, $items: [MenuItemCreateInput!]!) { "
    "menuCreate(title: $title, handle: $handle, items: $items) { menu { id handle } "
    "userErrors { field message code } } }")
PRODUCT_DELETE = (
    "mutation ZbmSandboxProductDelete($input: ProductDeleteInput!) { "
    "productDelete(input: $input, synchronous: true) { deletedProductId userErrors { field message } } }")

DOCUMENTS = {
    "locations": LOCATIONS_QUERY, "publications": PUBLICATIONS_QUERY, "collectionCreate": COLLECTION_CREATE,
    "productCreate": PRODUCT_CREATE, "productVariantsBulkCreate": VARIANTS_CREATE,
    "publishablePublish": PUBLISH, "publishableUnpublish": UNPUBLISH, "menuCreate": MENU_CREATE,
    "productDelete": PRODUCT_DELETE,
}
LOCATION_REF = "location:primary"
PUBLICATION_REF = "publication:online_store"


class PlanRefused(ValueError):
    """The target shop or the input is not one this loader may plan for."""


def check_target(shop: object) -> str:
    """Return the one allowed shop domain, or raise PlanRefused. Only the exact string is accepted."""
    try:
        shop_handle(shop)
    except ShopDomainError as exc:
        raise PlanRefused(f"target shop refused: {exc}") from None
    if shop != ALLOWED_SHOP:
        raise PlanRefused(f"target shop refused: only {ALLOWED_SHOP} may be planned for")
    return ALLOWED_SHOP


def _ref(name: str) -> dict:
    return {"$ref": name}


def _product_ref(handle: str) -> str:
    return f"product:{handle}"


def _collection_ref(handle: str) -> str:
    return f"collection:{handle}"


class _Steps:
    """Accumulates numbered steps; each gets an idempotency key derived from the target and its unique key."""

    def __init__(self, target: str) -> None:
        self.target = target
        self.items: list[dict] = []
        self._keys: set[str] = set()

    def add(self, key: str, operation: str, variables: dict, captures: dict | None = None,
            errors_path: str | None = None) -> None:
        if key in self._keys:
            raise PlanRefused(f"duplicate step {key!r}: the store holds two objects with one handle")
        self._keys.add(key)
        kind = "query" if operation in ("locations", "publications") else "mutation"
        self.items.append({
            "step": len(self.items) + 1, "key": key, "kind": kind, "operation": operation,
            "document": DOCUMENTS[operation], "variables": variables, "captures": captures or {},
            "user_errors_path": errors_path,
            "idempotency_key": canonical.sha256_hex(f"{PLAN_FORMAT}|{self.target}|{key}".encode())[:32],
        })


def _require_fake(store: sm.StoreSnapshot, history: sm.StoreHistory) -> None:
    if not store.shop.primaryDomainHost.endswith(".example.com"):
        raise PlanRefused("input refused: the shop is not a generated fake shop")
    for product in [*store.products, *history.deletedProducts]:
        if not product.title.startswith("FAKE ") or "zbm-fake" not in product.tags:
            raise PlanRefused(f"input refused: product {product.handle} is not generator fake data")


def _lookups(steps: _Steps) -> None:
    steps.add("lookup:locations", "locations", {}, {LOCATION_REF: {
        "list": "data.locations.nodes", "where": {}, "take": "id", "exactly_one": True}})
    steps.add("lookup:publications", "publications", {}, {PUBLICATION_REF: {
        "list": "data.publications.nodes", "where": {"catalog.title": ONLINE_STORE_TITLE}, "take": "id",
        "exactly_one": True}})


def _publication(steps: _Steps, key: str, ref: str, published: bool) -> None:
    operation = "publishablePublish" if published else "publishableUnpublish"
    steps.add(f"{'publish' if published else 'unpublish'}:{key}", operation,
              {"id": _ref(ref), "input": [{"publicationId": _ref(PUBLICATION_REF)}]},
              errors_path=f"data.{operation}.userErrors")


def _collections(steps: _Steps, store: sm.StoreSnapshot) -> None:
    for coll in store.collections:
        steps.add(f"collection.create:{coll.handle}", "collectionCreate",
                  {"collection": {"title": coll.title, "handle": coll.handle}},
                  {_collection_ref(coll.handle): {"path": "data.collectionCreate.collection.id"}},
                  "data.collectionCreate.userErrors")


def _product_input(product: sm.Product, collections: list[str]) -> dict:
    data: dict[str, Any] = {
        "title": product.title, "handle": product.handle, "status": product.status, "vendor": product.vendor,
        "productType": product.productType, "tags": list(product.tags),
        "requiresSellingPlan": product.requiresSellingPlan,
        "productOptions": [{"name": o.name, "values": [{"name": v.name} for v in o.values]}
                           for o in product.productOptions],
    }
    if collections:
        data["collectionsToJoin"] = [_ref(_collection_ref(handle)) for handle in collections]
    return data


def _variant_input(variant: sm.Variant) -> dict:
    data: dict[str, Any] = {
        "optionValues": [{"optionName": o.name, "name": o.value} for o in variant.selectedOptions],
        "price": variant.price, "inventoryPolicy": variant.inventoryPolicy,
        "inventoryItem": {"sku": variant.sku, "tracked": variant.inventoryItem.tracked},
    }
    if variant.compareAtPrice is not None:
        data["compareAtPrice"] = variant.compareAtPrice
    if variant.inventoryItem.tracked:
        data["inventoryQuantities"] = [{"availableQuantity": variant.inventoryQuantity,
                                        "locationId": _ref(LOCATION_REF)}]
    return data


def _products(steps: _Steps, store: sm.StoreSnapshot, products: list[sm.Product]) -> None:
    member_of: dict[str, list[str]] = {}
    for coll in store.collections:
        for node in coll.products.nodes:
            member_of.setdefault(node.id, []).append(coll.handle)
    for product in products:
        ref = _product_ref(product.handle)
        steps.add(f"product.create:{product.handle}", "productCreate",
                  {"product": _product_input(product, member_of.get(product.id, []))},
                  {ref: {"path": "data.productCreate.product.id"}}, "data.productCreate.userErrors")
        steps.add(f"variants.create:{product.handle}", "productVariantsBulkCreate",
                  {"productId": _ref(ref), "strategy": "REMOVE_STANDALONE_VARIANT",
                   "variants": [_variant_input(v) for v in product.variants]},
                  errors_path="data.productVariantsBulkCreate.userErrors")
    for product in products:
        _publication(steps, f"product:{product.handle}", _product_ref(product.handle),
                     product.publishedOnOnlineStore)
    for coll in store.collections:
        _publication(steps, f"collection:{coll.handle}", _collection_ref(coll.handle), coll.publishedOnOnlineStore)


def _menu_item_input(item: sm.MenuItem, handles: dict[str, tuple[str, str]]) -> dict:
    data: dict[str, Any] = {"title": item.title, "type": item.type}
    if item.type == "HTTP":
        if not item.url:
            raise PlanRefused(f"menu item {item.id} is HTTP without a url")
        data["url"] = item.url
    else:
        target = handles.get(item.resourceId or "")
        if target is None or target[0] != item.type:
            raise PlanRefused(f"menu item {item.id} names {item.resourceId!r}, which no {item.type} in the input has")
        data["resourceId"] = _ref(target[1])
    if item.tags:
        data["tags"] = list(item.tags)
    if item.items:
        data["items"] = [_menu_item_input(child, handles) for child in item.items]
    return data


def _menus(steps: _Steps, store: sm.StoreSnapshot, products: list[sm.Product]) -> None:
    handles = {p.id: ("PRODUCT", _product_ref(p.handle)) for p in products}
    handles.update({c.id: ("COLLECTION", _collection_ref(c.handle)) for c in store.collections})
    for menu in store.menus:
        steps.add(f"menu.create:{menu.handle}", "menuCreate",
                  {"title": menu.title, "handle": menu.handle,
                   "items": [_menu_item_input(item, handles) for item in menu.items]},
                  errors_path="data.menuCreate.userErrors")


def build_plan(store: sm.StoreSnapshot, history: sm.StoreHistory, target_shop: object,
               sources: dict | None = None) -> dict:
    """The plan for loading ``store`` (and reproducing ``history``) into the allowed sandbox shop. Pure."""
    target = check_target(target_shop)
    _require_fake(store, history)
    if store.seed != history.seed:
        raise PlanRefused("input refused: store.json and history.json come from different seeds")
    products = [*store.products, *history.deletedProducts]
    if len({p.handle for p in products}) != len(products) or len({p.id for p in products}) != len(products):
        raise PlanRefused("input refused: a product handle or id repeats")
    steps = _Steps(target)
    _lookups(steps)
    _collections(steps, store)
    _products(steps, store, products)
    _menus(steps, store, products)
    for product in history.deletedProducts:
        steps.add(f"product.delete:{product.handle}", "productDelete",
                  {"input": {"id": _ref(_product_ref(product.handle))}}, errors_path="data.productDelete.userErrors")
    plan = {"_fixture_note": "PLAN ONLY. Built from generator fake data. Nothing here has been executed. Applying "
                             "it needs the founder's approval and is a separate step.",
            "format": PLAN_FORMAT, "target_shop": target, "api_version": API_VERSION, "executes": False,
            "requires_human_approval": True, "seed": store.seed, "sources": dict(sources or {}),
            "steps": steps.items}
    plan["plan_sha256"] = canonical.sha256_hex(canonical.dumps(plan))
    validate_plan(plan)
    return plan


class PlanInvalid(ValueError):
    """A plan file does not hold together (unknown operation, altered document, dangling reference, bad hash)."""


def _refs(value: Any, found: list[str]) -> None:
    if isinstance(value, dict):
        if set(value) == {"$ref"}:
            found.append(value["$ref"])
            return
        for item in value.values():
            _refs(item, found)
    elif isinstance(value, list):
        for item in value:
            _refs(item, found)


def validate_plan(plan: dict) -> None:
    """Raise PlanInvalid (or PlanRefused for the target) unless ``plan`` is a well-formed, unexecuted plan for the
    allowed shop whose every reference is captured by an earlier step and whose hash matches its content."""
    if not isinstance(plan, dict) or plan.get("format") != PLAN_FORMAT:
        raise PlanInvalid("not a zbm-sandbox-plan/v1 document")
    check_target(plan.get("target_shop"))
    if plan.get("executes") is not False or plan.get("requires_human_approval") is not True:
        raise PlanInvalid("a plan must say executes=false and requires_human_approval=true")
    body = {k: v for k, v in plan.items() if k != "plan_sha256"}
    if plan.get("plan_sha256") != canonical.sha256_hex(canonical.dumps(body)):
        raise PlanInvalid("plan_sha256 does not match the plan's content")
    captured: set[str] = set()
    steps = plan.get("steps")
    if not isinstance(steps, list):
        raise PlanInvalid("steps must be a list")
    for number, step in enumerate(steps, 1):
        if not isinstance(step, dict) or step.get("step") != number:
            raise PlanInvalid(f"step {number} is missing or out of order")
        operation = step.get("operation")
        if operation not in DOCUMENTS or step.get("document") != DOCUMENTS[operation]:
            raise PlanInvalid(f"step {number}: unknown operation or altered document")
        refs: list[str] = []
        _refs(step.get("variables"), refs)
        missing = sorted(set(refs) - captured)
        if missing:
            raise PlanInvalid(f"step {number} uses {missing} before any earlier step captures them")
        for name in step.get("captures") or {}:
            if name in captured:
                raise PlanInvalid(f"step {number} captures {name!r} a second time")
            captured.add(name)


MAX_INPUT_BYTES = 64 * 1024 * 1024
# The generator's files (sandbox_store.generator writes these names); a plan is never written over one of them.
INPUT_FILES = ("store.json", "history.json", "manifest.json", "orders.json")


def _read(path: Path) -> bytes:
    if not path.is_file():
        raise PlanRefused(f"input refused: {path.name} is missing")
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise PlanRefused(f"input refused: {path.name} is over {MAX_INPUT_BYTES} bytes")
    return path.read_bytes()


def load_inputs(store_dir: Path) -> tuple[sm.StoreSnapshot, sm.StoreHistory, dict]:
    """Read and validate ``store.json`` and ``history.json`` from ``store_dir``. When ``manifest.json`` is there,
    its recorded hashes must match both files (a hand-edited store is refused)."""
    store_bytes, history_bytes = _read(store_dir / "store.json"), _read(store_dir / "history.json")
    store = sm.StoreSnapshot.model_validate_json(store_bytes)
    history = sm.StoreHistory.model_validate_json(history_bytes)
    sources = {"store_sha256": canonical.sha256_hex(store_bytes),
               "history_sha256": canonical.sha256_hex(history_bytes)}
    manifest_path = store_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(_read(manifest_path))
        if (manifest.get("store_sha256"), manifest.get("history_sha256")) != (sources["store_sha256"],
                                                                                sources["history_sha256"]):
            raise PlanRefused("input refused: store.json or history.json does not match manifest.json")
    return store, history, sources


def write_plan(store_dir: Path, target_shop: object, out_path: Path) -> dict:
    """Build the plan for the store in ``store_dir`` and write it to ``out_path``. The target is checked before
    any input is read. Returns the plan."""
    check_target(target_shop)
    inputs = {(store_dir / name).resolve() for name in INPUT_FILES}
    if out_path.resolve() in inputs:
        raise PlanRefused(f"output refused: {out_path} is one of the generator's files")
    store, history, sources = load_inputs(store_dir)
    plan = build_plan(store, history, target_shop, sources)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_atomic(out_path, canonical.dumps(plan))
    return plan
