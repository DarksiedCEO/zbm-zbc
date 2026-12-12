"""Lane A, AEGIS Gremlin at ec2abca (round 1 of 3): regressions for R1-R4 (broken-store-flows-v1).

R1  a read gap (a linked collection with no exact product count, or any other gap counter) reaches the coverage
    reason and the report's "Not checked" line, from one list (zbm_schema.catalog.CATALOG_GAPS);
R2  numeric ids are canonical at both boundaries: the connector drops leading zeros, the route refuses them;
R3  the detect route is as strict as the connector: strict types, titles through the one label normaliser, and a
    PRODUCT/COLLECTION link with a target of the other kind is refused;
R4  a shown product with no variants is disclosed as not checked; a blank onlineStoreUrl is NOT published.

Fake Shopify only (tests/_store_fakes.py); no network, no clock; every id and domain is made up.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, order,
                          write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from store_connector import shopify_models as m
from store_connector.catalog import translate_catalog
from store_connector.reasons import StoreError
from store_connector.service import StoreService, _catalog_why
from store_connector.shopify_client import CatalogRead, ConnectionRead
from zbm_schema import catalog as C

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/broken-store-flows/detect"
AGENT = "broken-store-flows-v1"


# ---- Shopify-shaped builders (made-up ids, example domains) -----------------------------------------------------

def _var(vid, *, avail: bool = True, price: str = "10.00") -> dict:
    return {"legacyResourceId": str(vid), "availableForSale": avail, "price": price, "inventoryPolicy": "DENY"}


def _prod(pid, *, status: str = "ACTIVE", url: str | None = "https://shop.example.com/p", variants=None) -> dict:
    return {"legacyResourceId": str(pid), "handle": f"p-{pid}", "status": status, "onlineStoreUrl": url,
            "variants": {"pageInfo": {"hasNextPage": False},
                         "nodes": variants if variants is not None else [_var(f"{pid}0")]}}


def _coll(cid, *, count=3, precision: str = "EXACT", null: bool = False) -> dict:
    return {"legacyResourceId": str(cid), "handle": f"c-{cid}",
            "productsCount": None if null else {"count": count, "precision": precision}}


def _item(iid, typ: str, rid: str | None, title: str = "Link") -> dict:
    return {"id": f"gid://shopify/MenuItem/{iid}", "title": title, "type": typ, "resourceId": rid, "items": []}


def _shop(products, collections, items) -> dict:
    return {"products": products, "collections": collections, "menus": [{"handle": "main-menu", "items": items}]}


def _translate(shop: dict):
    read = CatalogRead(
        products=ConnectionRead([m.ProductNode.model_validate(p) for p in shop["products"]], None),
        collections=ConnectionRead([m.CollectionNode.model_validate(c) for c in shop["collections"]], None),
        menus=ConnectionRead([m.MenuNode.model_validate(x) for x in shop["menus"]], None))
    return translate_catalog(read)


@pytest.fixture
def client():
    return TestClient(api.app)


def _scan(client, tmp_path, monkeypatch, shop: dict) -> dict:
    """/stores/sync -> /stores/snapshot -> the detect route -> rr_report, as orchestrator-go runs it."""
    fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES, catalogs={"acme-store": shop})
    c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN))
    c["catalog_reads"] = True
    monkeypatch.setattr(api, "STORE", StoreService(
        connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(), transport=fake.transport,
        monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
        catalog_reads_enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    r = client.post(ROUTE, json={"client_id": "acme", "catalog": snap["catalog"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    scan = {"scan_id": "0" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": r.json()["findings"], "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": 2, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}
    md = rr_report.render_markdown(rr_report.build_report(scan))
    return {"snap": snap, "findings": scan["findings"], "md": md, "entry": snap["coverage"]["agents"][AGENT]}


def _not_checked(md: str) -> list[str]:
    return [line for line in md.splitlines() if line.startswith("- Not checked:")]


def _methods(findings) -> list[str]:
    return sorted(f["methodology_id"] for f in findings)


# ---- R1: a linked collection without an exact count is disclosed, never covered-and-clean ------------------------

@pytest.mark.parametrize("coll", [_coll(2, null=True), _coll(2, count=0, precision="AT_LEAST")],
                         ids=["count-null", "zero-at-least"])
def test_r1_linked_collection_without_exact_count_is_disclosed(client, tmp_path, monkeypatch, coll):
    shop = _shop([_prod(1)], [_coll(1), coll],
                 [_item(1, "PRODUCT", "gid://shopify/Product/1"), _item(2, "COLLECTION", "gid://shopify/Collection/2")])
    out = _scan(client, tmp_path, monkeypatch, shop)
    assert "bsf_empty_collection" not in _methods(out["findings"])
    assert out["snap"]["coverage"]["catalog"]["collection_links_without_count"] == 1
    lines = _not_checked(out["md"])
    assert len(lines) == 1 and "1 navigation links go to a collection whose product count" in lines[0]
    assert "not checked for being empty" in out["entry"]["why"]


def test_r1_unlinked_collection_without_count_is_reported_but_limits_no_check(client, tmp_path, monkeypatch):
    shop = _shop([_prod(1)], [_coll(1), _coll(2, null=True)], [_item(1, "PRODUCT", "gid://shopify/Product/1")])
    out = _scan(client, tmp_path, monkeypatch, shop)
    assert out["snap"]["coverage"]["catalog"]["collections_without_count"] == 1
    assert out["snap"]["coverage"]["catalog"]["collection_links_without_count"] == 0
    assert _not_checked(out["md"]) == []
    assert "1 collections came back without a product count." in out["md"]


@pytest.mark.parametrize("key", sorted(C.CATALOG_GAPS))
def test_r1_every_gap_counter_reaches_the_report_and_the_coverage_reason(key):
    """Generic over the one list: a counter added to CATALOG_GAPS is checked here without a new test."""
    value = "cost_budget" if key.endswith("_truncated_by") else (True if key == "menu_items_capped" else 2)
    counts = {k: 0 for k in C.CATALOG_READ_STATS} | {k: 0 for k in C.CATALOG_GAPS} | {key: value}
    sentence = C.CATALOG_GAPS[key].format(n=2)
    lines = rr_report._catalog_lines(counts)
    assert len(lines) == 2 and lines[1].startswith("- Not checked: ") and sentence in lines[1]
    complete, _ = _translate(_shop([_prod(1)], [_coll(1)], []))
    assert sentence in _catalog_why(complete, counts)


def test_r1_a_counter_outside_the_list_cannot_be_emitted_or_hidden():
    with pytest.raises(RuntimeError):
        C.check_counts_classified({"products_read": 1, "brand_new_gap": 3})
    lines = rr_report._catalog_lines({"products_read": 1, "brand_new_gap": 3})
    assert len(_not_checked("\n".join(lines))) == 1 and "1 other read gaps" in lines[1]
    _, counts = _translate(_shop([_prod(1)], [_coll(1)], [_item(1, "PRODUCT", "gid://shopify/Product/1")]))
    assert set(counts) <= C.CATALOG_READ_STATS | set(C.CATALOG_GAPS)


# ---- R2: canonical numeric ids at both boundaries --------------------------------------------------------------

def test_r2_zero_padded_shopify_ids_are_one_product(client, tmp_path, monkeypatch):
    shop = _shop([_prod("0001", variants=[_var("010")])], [_coll("01")],
                 [_item("007", "PRODUCT", "gid://shopify/Product/1"),
                  _item(8, "COLLECTION", "gid://shopify/Collection/0001")])
    out = _scan(client, tmp_path, monkeypatch, shop)
    cat = out["snap"]["catalog"]
    assert cat["products"][0]["product_id"] == "shopify-product-1"
    assert cat["products"][0]["variants"][0]["variant_id"] == "shopify-variant-10"
    assert cat["collections"][0]["collection_id"] == "shopify-collection-1"
    assert [(i["menu_item_id"], i["target_id"]) for i in cat["menu_items"]] == [
        ("shopify-menu-item-7", "shopify-product-1"), ("shopify-menu-item-8", "shopify-collection-1")]
    assert out["findings"] == []


@pytest.mark.parametrize("shop", [
    _shop([_prod("0")], [], []),                                                 # Shopify ids are never zero
    _shop([_prod("1"), _prod("01")], [], []),                                    # one product twice
    _shop([_prod(1, variants=[_var("5"), _var("005")])], [], []),
])
def test_r2_connector_refuses_a_zero_id_and_padded_duplicates(shop):
    with pytest.raises(StoreError) as e:
        _translate(shop)
    assert e.value.code == "STORE_RESPONSE_INVALID"


def test_r2_a_zero_gid_target_is_unresolved_not_a_product():
    catalog, counts = _translate(_shop([_prod(1)], [], [_item(1, "PRODUCT", "gid://shopify/Product/000")]))
    assert catalog.menu_items[0].target_id is None and counts["menu_items_unresolved"] == 1


def _route_cat() -> dict:
    return {"products_complete": True, "collections_complete": True, "menus_complete": True,
            "products": [{"product_id": "shopify-product-1", "handle": "p-1", "status": "ACTIVE",
                          "online_store_published": True, "variants_complete": True,
                          "variants": [{"variant_id": "shopify-variant-10", "available_for_sale": True,
                                        "price_usd": "10.00", "inventory_policy": "DENY"}]}],
            "collections": [{"collection_id": "shopify-collection-5", "handle": None, "products_count": 2,
                             "products_count_exact": True}],
            "menu_items": [{"menu_item_id": "shopify-menu-item-1", "menu_handle": "main", "title": "Go",
                            "type": "PRODUCT", "depth": 1, "target_id": "shopify-product-1"}]}


@pytest.mark.parametrize("mutate", [
    lambda c: c["products"][0].update(product_id="shopify-product-01"),
    lambda c: c["products"][0]["variants"][0].update(variant_id="shopify-variant-010"),
    lambda c: c["collections"][0].update(collection_id="shopify-collection-0"),
    lambda c: c["menu_items"][0].update(menu_item_id="shopify-menu-item-007"),
    lambda c: c["menu_items"][0].update(target_id="shopify-product-0001"),
])
def test_r2_route_refuses_non_canonical_ids(client, mutate):
    cat = _route_cat()
    assert client.post(ROUTE, json={"client_id": "acme", "catalog": cat}, headers=AUTH).status_code == 200
    mutate(cat)
    assert client.post(ROUTE, json={"client_id": "acme", "catalog": cat}, headers=AUTH).status_code == 422


def test_r2_canonical_numeric_id():
    assert C.canonical_numeric_id("0001") == "1" and C.canonical_numeric_id("10") == "10"
    for bad in ("0", "000", "", "1" * 21, "-1", "1.0", "١", " 1"):
        assert C.canonical_numeric_id(bad) is None, bad


# ---- R3: the route is as strict as the connector ---------------------------------------------------------------

@pytest.mark.parametrize("mutate", [
    lambda c: c.update(products_complete="on"),
    lambda c: c["products"][0].update(online_store_published=1),
    lambda c: c["products"][0]["variants"][0].update(available_for_sale="no"),
    lambda c: c["menu_items"][0].update(depth="1"),
    lambda c: c["menu_items"][0].update(depth=1.0),
    lambda c: c["collections"][0].update(products_count="2"),
    lambda c: c["collections"][0].update(products_count_exact="true"),
])
def test_r3_route_refuses_lax_types(client, mutate):
    cat = _route_cat()
    mutate(cat)
    assert client.post(ROUTE, json={"client_id": "acme", "catalog": cat}, headers=AUTH).status_code == 422


@pytest.mark.parametrize("typ,target", [("PRODUCT", "shopify-collection-5"), ("COLLECTION", "shopify-product-1")])
def test_r3_route_refuses_a_link_whose_target_is_the_other_kind(client, typ, target):
    cat = _route_cat()
    cat["menu_items"][0].update(type=typ, target_id=target)
    r = client.post(ROUTE, json={"client_id": "acme", "catalog": cat}, headers=AUTH)
    assert r.status_code == 422 and "other kind" in r.text


def test_r3_titles_are_normalised_the_same_way_on_both_paths(client):
    raw = "Sale‮\x00​now !"
    cat = _route_cat()
    cat["menu_items"][0].update(title=raw, target_id="shopify-product-99")
    r = client.post(ROUTE, json={"client_id": "acme", "catalog": cat}, headers=AUTH)
    assert r.status_code == 200
    cause = r.json()["findings"][0]["cause_description"]
    md = rr_report._md(cause)
    for ch in ("‮", "\x00", "​", " "):
        assert ch not in cause and ch not in md
    connector, _ = _translate(_shop([], [], [_item(1, "PRODUCT", "gid://shopify/Product/99", title=raw)]))
    route = C.StoreCatalog.model_validate(cat)
    assert connector.menu_items[0].title == route.menu_items[0].title == C.printable_label(raw) == "Sale   now !"


# ---- R4: degenerate Shopify values -----------------------------------------------------------------------------

def test_r4_a_live_product_with_no_variants_is_disclosed_as_not_checked(client, tmp_path, monkeypatch):
    shop = _shop([_prod(1, variants=[]), _prod(2, status="UNLISTED", variants=[])], [_coll(1)],
                 [_item(1, "PRODUCT", "gid://shopify/Product/1")])
    out = _scan(client, tmp_path, monkeypatch, shop)
    assert out["snap"]["coverage"]["catalog"]["products_without_variants"] == 1    # the unlinked UNLISTED is not shown
    lines = _not_checked(out["md"])
    assert len(lines) == 1 and "1 products shown to shoppers came back with no variants" in lines[0]
    assert "not checked for being unbuyable" in out["entry"]["why"]


@pytest.mark.parametrize("url", ["", "   "])
def test_r4_a_blank_online_store_url_is_not_published(client, tmp_path, monkeypatch, url):
    shop = _shop([_prod(1, url=url)], [_coll(1)], [_item(1, "PRODUCT", "gid://shopify/Product/1")])
    out = _scan(client, tmp_path, monkeypatch, shop)
    assert out["snap"]["catalog"]["products"][0]["online_store_published"] is False
    dead = [f for f in out["findings"] if f["methodology_id"] == "bsf_dead_menu_link"]
    assert len(dead) == 1 and "not published to the Online Store" in dead[0]["cause_description"]


def test_r4_a_real_url_is_still_published():
    catalog, _ = _translate(_shop([_prod(1, url="https://shop.example.com/products/p-1")], [], []))
    assert catalog.products[0].online_store_published is True
