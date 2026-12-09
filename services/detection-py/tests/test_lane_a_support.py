"""Lane A tester (eng-leak-2): shared fixtures and the pipeline driver for the broken-store-flows tests.

No tests live here. Two parts:

1. SPEC FIXTURES (written from the brief, before the builder's code existed): catalog / navigation data in the
   shape of Shopify Admin GraphQL 2026-10 objects (Product, ProductVariant, Collection, Menu, MenuItem), with leaks
   planted on purpose and a clean control. Every planted id is a distinctive number so a finding can be matched to
   it by searching the finding's JSON, whatever field the builder puts the evidence in.

2. ADAPTER: the only place that knows the builder's interface (how the fake store serves catalog data, the detect
   route, how the catalog read is switched on). Binding it never changes an expectation.
"""

from __future__ import annotations

import copy
import json
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, write_connections, \
    write_secret
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
SHOP = "acme-store"
CLIENT = "acme"

# ---- 1. spec fixtures ---------------------------------------------------------------------------------------


def gid(kind: str, n: int) -> str:
    return f"gid://shopify/{kind}/{n}"


def variant(n: int, price: Any = "25.00", available: bool = True, **extra: Any) -> dict:
    v = {"id": gid("ProductVariant", n), "legacyResourceId": str(n), "sku": f"SKU-{n}", "title": "Default",
         "price": price, "availableForSale": available}
    v.update(extra)
    return v


def product(n: int, variants: list, status: str = "ACTIVE", published: bool = True, **extra: Any) -> dict:
    p = {"id": gid("Product", n), "legacyResourceId": str(n), "handle": f"product-{n}", "title": f"Product {n}",
         "status": status, "publishedOnCurrentPublication": published,
         "onlineStoreUrl": f"https://{SHOP}.example.com/products/product-{n}" if published else None,
         "variants": {"pageInfo": {"hasNextPage": False}, "nodes": variants}}
    p.update(extra)
    return p


def collection(n: int, published: bool = True, **extra: Any) -> dict:
    c = {"id": gid("Collection", n), "legacyResourceId": str(n), "handle": f"collection-{n}",
         "title": f"Collection {n}", "publishedOnCurrentPublication": published}
    c.update(extra)
    return c


def item(n: int, kind: str, target: str | None, children: list | None = None, title: str | None = None) -> dict:
    url = {"PRODUCT": "/products/x", "COLLECTION": "/collections/x", "HTTP": "/pages/about"}.get(kind, "/")
    return {"id": gid("MenuItem", n), "title": title or f"Item {n}", "type": kind, "resourceId": target, "url": url,
            "items": children or []}


def menu(n: int, items: list, handle: str = "main-menu") -> dict:
    return {"id": gid("Menu", n), "handle": handle, "title": handle.replace("-", " ").title(), "items": items}


# Clean entities (must never be flagged).
GOOD_PRODUCT = 7100001
GOOD_VARIANT = 7100011
DRAFT_PRODUCT = 7100002            # unpublished draft with a $0 unavailable variant: not on sale, not a leak
DRAFT_VARIANT = 7100021
GOOD_COLLECTION = 7300001
MIXED_PRODUCT = 7100003            # one variant sold out, one on sale: buyable, never "cannot be bought"
MIXED_VARIANTS = (7100031, 7100032)
# Planted leaks.
NO_BUYABLE_PRODUCT = 7200001       # published, every variant unavailable for sale
NO_BUYABLE_VARIANTS = (7200011, 7200012)
ZERO_PRICE_PRODUCT = 7200002
ZERO_PRICE_VARIANT = 7200021       # sellable variant priced 0.00
MISSING_PRICE_PRODUCT = 7200003
MISSING_PRICE_VARIANT = 7200031    # sellable variant with no price
DELETED_PRODUCT = 7999999          # a menu links to it; it is not in the catalog
UNPUBLISHED_COLLECTION = 7300009   # a menu links to it; it exists but is unpublished
LINK_TO_DELETED = 7400002          # the menu item ids of the broken links
LINK_TO_UNPUBLISHED_COLLECTION = 7400003
LINK_TO_DRAFT_PRODUCT = 7400004
UNLISTED_ZERO_PRODUCT = 7200004    # UNLISTED (opens by direct link), published, a $0.00 variant on sale
UNLISTED_ZERO_VARIANT = 7200041


def clean_catalog() -> dict:
    """A store whose flows all work: zero findings expected."""
    return {
        "products": [product(GOOD_PRODUCT, [variant(GOOD_VARIANT)]),
                     product(MIXED_PRODUCT, [variant(MIXED_VARIANTS[0], available=False),
                                             variant(MIXED_VARIANTS[1])]),
                     product(DRAFT_PRODUCT, [variant(DRAFT_VARIANT, price="0.00", available=False)],
                             status="DRAFT", published=False)],
        "collections": [collection(GOOD_COLLECTION)],
        "menus": [menu(7500001, [item(7400001, "PRODUCT", gid("Product", GOOD_PRODUCT)),
                                 item(7400005, "COLLECTION", gid("Collection", GOOD_COLLECTION)),
                                 item(7400006, "HTTP", None)])],
    }


def planted_catalog() -> dict:
    """The clean store plus one of each leak the brief names."""
    cat = clean_catalog()
    cat["products"] += [
        product(NO_BUYABLE_PRODUCT, [variant(v, available=False) for v in NO_BUYABLE_VARIANTS]),
        product(ZERO_PRICE_PRODUCT, [variant(ZERO_PRICE_VARIANT, price="0.00")]),
        product(UNLISTED_ZERO_PRODUCT, [variant(UNLISTED_ZERO_VARIANT, price="0.00")], status="UNLISTED"),
    ]
    cat["collections"] += [collection(UNPUBLISHED_COLLECTION, published=False)]
    cat["menus"][0]["items"] += [
        item(LINK_TO_DELETED, "PRODUCT", gid("Product", DELETED_PRODUCT)),
        item(LINK_TO_UNPUBLISHED_COLLECTION, "COLLECTION", gid("Collection", UNPUBLISHED_COLLECTION)),
        item(LINK_TO_DRAFT_PRODUCT, "PRODUCT", gid("Product", DRAFT_PRODUCT)),
    ]
    return cat


# A null price cannot sit in the same catalog: per docs/rr/broken-store-flows.md it refuses the whole read (LA-02),
# so it has its own test (test_lane_a_e2e.test_missing_price_is_a_loud_refusal).
#
# planted leak -> the ids, any one of which must appear in the JSON of at least one finding
PLANTED = {
    "published_product_without_purchasable_variant": {NO_BUYABLE_PRODUCT},
    "sellable_variant_zero_price": {ZERO_PRICE_VARIANT, ZERO_PRICE_PRODUCT},
    "unlisted_variant_zero_price": {UNLISTED_ZERO_VARIANT},
    "menu_link_to_deleted_product": {DELETED_PRODUCT, LINK_TO_DELETED},
    "menu_link_to_unpublished_collection": {UNPUBLISHED_COLLECTION, LINK_TO_UNPUBLISHED_COLLECTION},
    "menu_link_to_unpublished_product": {LINK_TO_DRAFT_PRODUCT},
}
CLEAN_IDS = {GOOD_PRODUCT, GOOD_VARIANT, GOOD_COLLECTION, MIXED_PRODUCT, *MIXED_VARIANTS}


def findings_mentioning(findings: list[dict], ids: set[int]) -> list[dict]:
    out = []
    for f in findings:
        blob = json.dumps(f, sort_keys=True)
        if any(str(i) in blob for i in ids):
            out.append(f)
    return out


# ---- money / float hygiene -------------------------------------------------------------------------------------

def walk(obj: Any, path: str = "$"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, f"{path}[{i}]")
    else:
        yield path, obj


MONEY_KEYS = ("amount_usd", "usd", "price", "amount")


def assert_no_float_money(obj: Any) -> None:
    """No float anywhere a money key lives; every money string is a finite Decimal with at most 2 places."""
    for path, v in walk(obj):
        leaf = path.rsplit(".", 1)[-1].split("[")[0].lower()
        if not any(k in leaf for k in MONEY_KEYS):
            continue
        assert not isinstance(v, float), f"float money at {path}: {v!r}"
        if isinstance(v, str):
            d = Decimal(v)
            assert d.is_finite(), f"non-finite money at {path}: {v!r}"
            assert d.as_tuple().exponent >= -2, f"over-precise money at {path}: {v!r}"


# ---- 2. adapter (bound to the builder's interface; see module docstring) ----------------------------------------

# Keys present only in the neutral spec fixtures (the builder's queries do not ask for them; a strict parser would
# rightly refuse them, so the adapter drops them). Anything else, hostile junk included, is passed through as is.
_NEUTRAL_ONLY = {"product": ("id", "title", "publishedOnCurrentPublication"), "variant": ("id", "sku", "title"),
                 "collection": ("id", "title", "publishedOnCurrentPublication"), "menu": ("id", "title"),
                 "item": ("url",)}


def _strip(node: Any, kind: str) -> Any:
    if not isinstance(node, dict):
        return node
    return {k: v for k, v in node.items() if k not in _NEUTRAL_ONLY[kind]}


def _to_product(p: Any) -> Any:
    if not isinstance(p, dict):
        return p
    out = _strip(p, "product")
    if "publishedOnCurrentPublication" in p:      # published <=> onlineStoreUrl non-null (rules doc, assumption 1)
        out["onlineStoreUrl"] = (f"https://{SHOP}.example.com/products/{p.get('handle')}"
                                 if p["publishedOnCurrentPublication"] is True else
                                 (None if p["publishedOnCurrentPublication"] is False
                                  else p["publishedOnCurrentPublication"]))
    v = out.get("variants")
    if isinstance(v, dict) and isinstance(v.get("nodes"), list):
        out["variants"] = {**v, "nodes": [{"inventoryPolicy": "DENY", **_strip(x, "variant")}
                                          if isinstance(x, dict) else x for x in v["nodes"]]}
    return out


def _to_collection(c: Any) -> Any:
    if not isinstance(c, dict):
        return c
    out = _strip(c, "collection")
    out.setdefault("productsCount", {"count": 3, "precision": "EXACT"})
    return out


def _to_item(it: Any, depth: int) -> Any:
    if not isinstance(it, dict):
        return it
    out = _strip(it, "item")
    kids = out.get("items")
    if isinstance(kids, list):
        if depth >= 3 and not kids:
            out.pop("items")                      # the builder's query asks for no items below level 3
        else:
            out["items"] = [_to_item(k, depth + 1) for k in kids]
    return out


def _to_menu(mn: Any) -> Any:
    if not isinstance(mn, dict):
        return mn
    out = _strip(mn, "menu")
    if isinstance(out.get("items"), list):
        out["items"] = [_to_item(i, 1) for i in out["items"]]
    return out


def to_shopify_nodes(catalog: dict) -> dict:
    """Neutral spec fixture -> the node shapes the builder's RrProducts / RrCollections / RrMenus queries read."""
    out = {}
    for key, fn in (("products", _to_product), ("collections", _to_collection), ("menus", _to_menu)):
        if key not in catalog:
            continue
        val = catalog[key]
        out[key] = [fn(x) for x in val] if isinstance(val, list) else val
    return out


class CatalogShopify(FakeShopify):
    """FakeShopify (builder's tests/_store_fakes.py, which serves ``catalogs``) fed from a neutral spec fixture."""

    def __init__(self, catalog: dict, *, scopes: tuple = ("read_orders",), **kw: Any):
        super().__init__(shops={SHOP: []}, scopes=scopes, catalogs={SHOP: to_shopify_nodes(copy.deepcopy(catalog))},
                         **kw)


CATALOG_SCOPES: tuple = ("read_orders", "read_products", "read_online_store_navigation")
DETECT_ROUTE = "/agents/broken-store-flows/detect"
AGENT_ID = "broken-store-flows-v1"


def install(tmp_path, monkeypatch, fake: FakeShopify, catalog_enabled: bool = True, **budget: Any) -> StoreService:
    """Swap the real app's StoreService for one wired to the fakes. Catalog reads need BOTH switches (amendment
    draft section 3): the service flag (env RR_STORE_CATALOG_READS_ENABLED=1) and the connection's catalog_reads."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    c = conn(CLIENT, SHOP, write_secret(tmp_path, "t", TOKEN), **budget)
    if catalog_enabled:
        c["catalog_reads"] = True
    svc = StoreService.from_env({"RR_STORE_CONNECTIONS_FILE": write_connections(tmp_path, [c]),
                                 **({"RR_STORE_CATALOG_READS_ENABLED": "1"} if catalog_enabled else {})})
    svc._transport, svc._ledger, svc._compliance = fake.transport, MemoryLedger(), AllowCompliance()
    clock = Clock()
    svc._mono, svc._sleep, svc._now = clock.monotonic, clock.sleep, (lambda: NOW)
    monkeypatch.setattr(api, "STORE", svc)
    svc.fake = fake
    return svc


def detect_body(snapshot: dict) -> dict:
    """The detect route's request body built from a /stores/snapshot answer."""
    return {"client_id": snapshot["client_id"], "catalog": snapshot["catalog"]}


def default_service(tmp_path, fake: FakeShopify, **kw: Any) -> StoreService:
    return StoreService(connections_file=write_connections(tmp_path, [conn(CLIENT, SHOP,
                                                                           write_secret(tmp_path, "t", TOKEN))]),
                        ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                        sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(), **kw)


# ---- the pipeline: real entrypoints only -------------------------------------------------------------------------

def sync_and_snapshot(client: TestClient) -> dict:
    r = client.post("/stores/sync", json={"client_id": CLIENT}, headers=AUTH)
    assert r.status_code == 200, r.text
    r = client.post("/stores/snapshot", json={"client_id": CLIENT}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def detect(client: TestClient, snapshot: dict) -> list[dict]:
    r = client.post(DETECT_ROUTE, json=detect_body(snapshot), headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["findings"]


def scan_from(snapshot: dict, findings: list[dict], client: TestClient) -> dict:
    """The scan result orchestrator-go would hand rr_report (same shape as test_store_api_report.simulate_scan)."""
    overlaps: dict = {}
    if findings:
        r = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH)
        assert r.status_code == 200, r.text
        overlaps = r.json()
    return {"scan_id": "0" * 32, "client_id": CLIENT, "tenant_defaulted": False,
            "data_source": f"shopify:{snapshot['snapshot_id']}", "as_of": NOW.isoformat(), "findings": findings,
            "overlapping_claims": overlaps, "non_live_data_source": False,
            "ledger_entries_written": len(findings), "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_append_retries": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snapshot["snapshot_id"], "store_coverage": snapshot["coverage"]}


def run_pipeline(client: TestClient) -> tuple[dict, list[dict], dict, str]:
    snap = sync_and_snapshot(client)
    findings = detect(client, snap)
    rep = rr_report.build_report(scan_from(snap, findings, client))
    return snap, findings, rep, rr_report.render_markdown(rep)


__all__ = ["api"]
