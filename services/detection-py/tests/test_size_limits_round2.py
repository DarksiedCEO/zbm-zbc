"""Red team round 2, siphon's rows: what a big or odd store does to the read, the checks and the page. Fake data only.

L20/H3 the full list; L22 what counts as spent; L23 a cap for each question with the true total; L25 one long menu."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

import api
import rr_report_html as H
from _audit_world import Link, Made, Page, World, catalog, nodes
from _report_html_fx import AT, AUTH, CLIENT, make_scan
from _store_fakes import NOW, FakeShopify, order
from agents import broken_store_flows as bsf
from test_orders_query_composer import _session
from zbm_schema.account import opened
from zbm_schema.catalog import StoreCatalog

ANSWER_CAP = 8 << 20            # orchestrator-go detectioncall/client.go maxDetectionResponseBytes


def _free_store(products: int, variants: int = 50) -> dict:
    return {"collections": [], "menus": [], "products": [{
        "legacyResourceId": str(10_000 + i), "handle": f"price-on-request-{i}", "status": "ACTIVE",
        "onlineStoreUrl": f"https://example.com/products/{i}", "variants": {
            "pageInfo": {"hasNextPage": False}, "nodes": [{
                "legacyResourceId": str(1_000_000 + i * 100 + k), "availableForSale": True, "price": "0.00",
                "inventoryPolicy": "DENY"} for k in range(variants)]}} for i in range(products)]}


def test_l23_the_largest_legal_catalog_fits_the_answer_and_the_total_is_told(tmp_path, monkeypatch):
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=[], catalog=_free_store(500))
    snap = json.loads(api.STORE.snapshot(CLIENT))
    r = TestClient(api.app, headers=AUTH).post("/agents/broken-store-flows/detect", json={
        "client_id": CLIENT, "catalog": snap["catalog"], "accounts": snap["accounts"]["broken-store-flows-v1"]})
    assert r.status_code == 200 and len(r.content) < ANSWER_CAP // 4
    free = next(a for a in r.json()["accounts"] if a["question"] == "free_items")
    assert (free["found"], free["listed"]) == (25_000, bsf.MAX_LISTED) and len(r.json()["findings"]) == bsf.MAX_LISTED
    page = Page(H.render_html(scan))
    assert "Found 25,000, of which this report lists 500." in page.checks["Items on sale for $0.00"]
    assert "Items on sale for $0.00 25,000 items" in page.text


def _flood(tmp_path, monkeypatch, n_unpaid=12):
    w = World(tuple(Made(i, 20 + i / 100, "PENDING") for i in range(1, n_unpaid + 1)),
              tuple(Link(i, "gone") for i in range(1, 9)))
    cat = catalog(w)
    cat["products"] += _free_store(50)["products"]
    return make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=cat)


@pytest.mark.parametrize("rows", [2000, 100, 30])
def test_l20_a_flood_in_one_check_pushes_no_other_out_of_the_full_list(rows, tmp_path, monkeypatch):
    monkeypatch.setattr(H, "MAX_LIST_ROWS", rows)
    page = Page(H.render_html(_flood(tmp_path, monkeypatch))).text
    before, full = page.split("Full list", 1)
    unpaid = {str(5000 + i) for i in range(1, 13)}
    listed = {n for n in unpaid if re.search(rf"Order {n}\b", full)}
    assert listed == unpaid if rows >= 100 else len(listed) >= 10
    assert full.count("Menu link ") >= 8
    # what the first part promises is what the list holds
    promised = [int(n.replace(",", "")) for n in re.findall(r"([0-9,]+) more (?:is|are) in the full list", before)]
    held = len(re.findall(r"(?:Order|Menu link|Variant) [0-9]+", full))
    shown = len(re.findall(r"(?:Order|Menu link|Variant) [0-9]+", before.split("What we found", 1)[1]))
    assert sum(promised) == held - shown


def test_l20_a_share_smaller_than_the_first_lines_promises_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "MAX_LIST_ROWS", 9)
    page = Page(H.render_html(_flood(tmp_path, monkeypatch))).text
    assert "in the full list at the end" not in page and "-" + "2 more" not in page
    assert "497 more lines are not shown" in page


def test_l23_links_are_not_judged_against_a_list_that_was_cut():
    """A link to a product beyond the end of a cut list is no dead link, and not a good one either: it is left out."""
    item = {"menu_handle": None, "title": "x", "depth": 1}
    cat = StoreCatalog(products_complete=False, collections_complete=False, menus_complete=True, products=[],
                       collections=[], menu_items=[
                           {**item, "menu_item_id": "shopify-menu-item-1", "type": "PRODUCT",
                            "target_id": "shopify-product-7"},
                           {**item, "menu_item_id": "shopify-menu-item-2", "type": "COLLECTION",
                            "target_id": "shopify-collection-7"}])
    accounts = [opened(q, read=n) for q, n in (("dead_links", 2), ("empty_collections", 2), ("unbuyable_products", 0),
                                                ("free_items", 0))]
    assert bsf.detect([cat], client_id="acme") == []
    dead, empty, *_ = bsf.close_accounts(cat, [], accounts)
    assert (dead.looked_at, [(x.word, x.n) for x in dead.left_out]) == (0, [("lists_cut", 2)])
    assert (empty.looked_at, [(x.word, x.n) for x in empty.left_out]) == (1, [("lists_cut", 1)])


def test_l20_shares_are_fair_and_protect_unpaid_orders_and_dead_ends():
    def group(n, weight, agent="x"):
        return H.Group({"agent_id": agent}, "", "", "", "", weight, 0, [], [{}] * n)
    flood, dead = group(5000, H.COSTS), group(900, H.BLOCKS, "broken-store-flows-v1")
    unpaid = group(700, H.LOOK, "failed-payments-v1")
    assert H._shares([dead, flood, unpaid], 2000) == [667, 666, 667]
    assert H._shares([dead, flood, unpaid], 3000) == [900, 1400, 700]
    assert H._shares([dead, flood, unpaid], 0) == [0, 0, 0]
    small = group(3, H.COSTS)
    assert H._shares([dead, small], 100) == [97, 3]


def _cost_answer(code, actual):
    return lambda fake: lambda _r: fake.json({
        "errors": [{"message": code, "extensions": {"code": code}}],
        "extensions": {"cost": {"requestedQueryCost": 760, "actualQueryCost": actual, "throttleStatus": {
            "maximumAvailable": 2000, "currentlyAvailable": 1900, "restoreRate": 100}}}})


@pytest.mark.parametrize("code", ["THROTTLED", "MAX_COST_EXCEEDED"])
@pytest.mark.parametrize("actual, charged", [(None, 0), (3, 3)])
def test_l22_a_refused_query_counts_only_what_shopify_says_it_charged(code, actual, charged):
    fake = FakeShopify(orders=[order(1)])
    s = _session(fake)
    s.stats.cost_points = 0.0
    fake.script = [_cost_answer(code, actual)(fake)]
    s.read_orders(now=NOW, lookback_days=30, max_orders=10, max_cost_points=1000.0)
    assert s.stats.cost_points == charged + 50              # 50: the one page that was answered


def test_l22_an_answer_without_its_price_still_counts_as_what_was_asked():
    """Shopify answered and did not say the price: the budget then takes the asked one, never nothing."""
    fake = FakeShopify(orders=[order(1)])
    s = _session(fake)
    s.stats.cost_points = 0.0
    plain = fake.handle

    def no_price(request):
        fake.graphql_bodies.pop()
        body = json.loads(plain(request).content)
        body["extensions"]["cost"]["actualQueryCost"] = None
        return fake.json(body)
    fake.script = [no_price]
    s.read_orders(now=NOW, lookback_days=30, max_orders=10, max_cost_points=1000.0)
    assert s.stats.cost_points == 100


def _long_menu(n: int) -> dict:
    return {"handle": "long", "items": [{"id": f"gid://shopify/MenuItem/{1000 + i}", "title": "x", "type": "HTTP",
                                         "resourceId": None, "items": []} for i in range(n)]}


@pytest.mark.parametrize("bad", [_long_menu(251), {"handle": "odd", "items": [{"id": 5}]}, "no menu", None])
def test_l25_one_menu_we_cannot_read_loses_that_menu_and_nothing_else(bad, tmp_path, monkeypatch):
    w = World((Made(1, 1), Made(2, 2, codes=2)), (Link(1, "good"), Link(2, "gone")))
    cat = catalog(w)
    cat["menus"].insert(0, bad)
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=cat)
    page = Page(H.render_html(scan))
    line = page.checks["Menu links that lead nowhere"]
    assert "We could judge 2 of 2 menu links to products and collections. Found 1." in line and "could not read" in line
    assert "We could judge 2 of 2 orders. Found 1." in page.checks["Discount codes used together"]
    assert scan["store_coverage"]["agents"]["broken-store-flows-v1"]["covered"] is False


def test_l25_a_menu_of_250_links_is_read_whole(tmp_path, monkeypatch):
    w = World((Made(1, 1),))
    cat = {**catalog(w), "menus": [_long_menu(250)]}
    page = Page(H.render_html(make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=cat)))
    assert "250 menu links" in page.checks["Menu links that lead nowhere"]
