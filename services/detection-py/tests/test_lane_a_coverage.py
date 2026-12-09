"""Lane A tester (eng-leak-2): a catalog check that could not look must never read as a clean result.

rr_report's own rule (module docstring): "an agent that had no data from this source is listed as NOT COVERED with
the reason — its silence is never shown as a clean result." These tests push the catalog read into its partial
states through the real app and check what the client report would say.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
import test_lane_a_support as S
from _store_fakes import order


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _agent(rep: dict) -> dict:
    return next(a for a in rep["agents"] if a["agent_id"] == S.AGENT_ID)


def test_cost_budget_spent_on_orders_does_not_report_an_unread_catalog_as_clean(tmp_path, monkeypatch, client):
    """Orders use the whole per-sync cost budget, so not one product is read. The planted store must not come out
    as 'Broken store flows: covered, 0 findings, No findings in the covered checks'."""
    fake = S.CatalogShopify(S.planted_catalog(), scopes=S.CATALOG_SCOPES)
    fake.shops[S.SHOP] = [order(i) for i in range(1, 400)]
    S.install(tmp_path, monkeypatch, fake, max_cost_points=1000)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code != 500, r.text
    if r.status_code != 200:
        return                                       # refusing the read outright is acceptable
    snap, findings, rep, md = S.run_pipeline(client)
    cat = snap["catalog"]
    unread = not cat["products_complete"] and cat["products"] == []
    assert unread, "precondition: the budget should have stopped the catalog read"
    a = _agent(rep)
    clean_claim = a["covered"] and a["findings"] == 0 and "No findings in the covered checks" in md
    assert not clean_claim, (a, [x for x in md.splitlines() if "Broken store flows" in x or "Catalog" in x])


def test_partial_product_list_is_reported_as_partial(tmp_path, monkeypatch, client):
    cat = S.clean_catalog()
    cat["products"] = [S.product(8000000 + i, [S.variant(9000000 + i)]) for i in range(501)]
    S.install(tmp_path, monkeypatch, S.CatalogShopify(cat, scopes=S.CATALOG_SCOPES))
    _snap, _f, rep, md = S.run_pipeline(client)
    a = _agent(rep)
    assert a["covered"] is False or "not checked" in a["why"]
    assert "not read to its end" in md or "NOT COVERED" in md


def test_detect_route_accepts_the_largest_catalog_the_connector_can_produce(client):
    """The orchestrator posts the snapshot's catalog to the detect route. A catalog at every connector cap must fit
    the route's body limit, or a big (legitimate) store fails its scan with 413."""
    from zbm_schema import catalog as zc
    title = "é" * zc.MENU_ITEM_TITLE_MAX_CHARS          # 2 bytes each in UTF-8, worst case escaped by clients
    products = [{"product_id": f"shopify-product-{10**19 + i}", "handle": "h" * zc.HANDLE_MAX_CHARS,
                 "status": "UNLISTED", "online_store_published": True, "variants_complete": True,
                 "variants": [{"variant_id": f"shopify-variant-{10**19 + i * 100 + j}", "available_for_sale": True,
                               "price_usd": "99999.99", "inventory_policy": "CONTINUE"}
                              for j in range(zc.MAX_VARIANTS_PER_PRODUCT)]}
                for i in range(zc.MAX_CATALOG_PRODUCTS)]
    collections = [{"collection_id": f"shopify-collection-{10**19 + i}", "handle": "c" * zc.HANDLE_MAX_CHARS,
                    "products_count": 10**9, "products_count_exact": False} for i in range(zc.MAX_CATALOG_COLLECTIONS)]
    items = [{"menu_item_id": f"shopify-menu-item-{10**19 + i}", "menu_handle": "m" * zc.HANDLE_MAX_CHARS,
              "title": title, "type": "COLLECTION", "depth": 3,
              "target_id": f"shopify-collection-{10**19 + i % zc.MAX_CATALOG_COLLECTIONS}"}
             for i in range(zc.MAX_CATALOG_MENU_ITEMS)]
    body = {"client_id": S.CLIENT, "catalog": {"products_complete": True, "collections_complete": True,
                                               "menus_complete": True, "products": products,
                                               "collections": collections, "menu_items": items}}
    r = client.post(S.DETECT_ROUTE, json=body, headers=S.AUTH)
    assert r.status_code == 200, r.text[:300]
    assert r.json()["findings"] == []


@pytest.mark.parametrize("n", [0, 2])
def test_detect_route_refuses_other_than_one_catalog_shape(client, n):
    r = client.post(S.DETECT_ROUTE, json={"client_id": S.CLIENT, "catalog": [{}] * n}, headers=S.AUTH)
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("body", [{}, {"client_id": S.CLIENT}, {"catalog": {}}, {"client_id": "a|b", "catalog": {}},
                                  {"client_id": S.CLIENT, "catalog": {"products_complete": True}},
                                  {"client_id": S.CLIENT, "catalog": None}, [], "x"])
def test_detect_route_malformed_bodies_are_422_not_500(client, body):
    r = client.post(S.DETECT_ROUTE, json=body, headers=S.AUTH)
    assert r.status_code == 422, r.text


def test_detect_route_negative_and_float_prices_refused(client):
    base = {"products_complete": True, "collections_complete": True, "menus_complete": True, "collections": [],
            "menu_items": []}
    for price in (-1, "-1.00", 0.1, "NaN", "Infinity", "1.001", "1e309", 1e300):
        prod = {"product_id": "shopify-product-1", "status": "ACTIVE", "online_store_published": True,
                "variants_complete": True, "variants": [{"variant_id": "shopify-variant-1", "available_for_sale": True,
                                                          "price_usd": price, "inventory_policy": "DENY"}]}
        r = client.post(S.DETECT_ROUTE, json={"client_id": S.CLIENT, "catalog": {**base, "products": [prod]}},
                        headers=S.AUTH)
        assert r.status_code == 422, (price, r.status_code, r.text[:200])
    import json
    raw = json.dumps({"client_id": S.CLIENT, "catalog": {**base, "products": [prod]}}).replace('"1e300"', "1e309")
    raw = raw.replace("1e+300", "1e309")
    assert "1e309" in raw
    r = client.post(S.DETECT_ROUTE, content=raw.encode(), headers={**S.AUTH, "content-type": "application/json"})
    assert r.status_code == 422, r.text[:200]
    _ = rr_report
