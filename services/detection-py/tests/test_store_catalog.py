"""Lane A: the read-only catalog/navigation read path (docs/adr/0020-amendment-draft-read-catalog.md, PROPOSED).

Fake GraphQL only (tests/_store_fakes.py FakeShopify, catalog fixtures in tests/fixtures/): no network, no clock.
What is pinned here: catalog reads are OFF unless BOTH switches are on; with them off nothing changes (the token
must hold only the order scopes, and no catalog query is ever sent); write scopes are refused in every mode; the
catalog queries are read-only constants; the translation is minimised and conservative.
"""

from __future__ import annotations

import copy
import json
import re

import httpx
import pytest

from _store_fakes import (CATALOG_SCOPES, CC_ID, CC_SECRET, NOW, TOKEN, AllowCompliance, Clock, FakeShopify,
                          MemoryLedger, conn, load_catalog_fixture, order, plain, write_connections,
                          write_secret)
from store_connector import shopify_models as m
from store_connector.catalog import translate_catalog
from store_connector.config import Secret, catalog_reads_enabled, load_connections
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from store_connector.shopify_client import CATALOG_SCOPES as CLIENT_CATALOG_SCOPES
from store_connector.shopify_client import ShopifySession, check_scopes
from zbm_schema.catalog import MAX_CATALOG_MENU_ITEMS


def _err(fn, *a, **kw) -> str:
    with pytest.raises(StoreError) as e:
        fn(*a, **kw)
    return e.value.code


def _catalog(name: str) -> dict:
    fx = load_catalog_fixture(name)
    return {k: fx[k] for k in ("products", "collections", "menus")}


def _conns(tmp_path, *, catalog_reads: bool, cc: bool = False) -> list:
    if cc:
        c = {"client_id": "acme", "platform": "shopify", "shop": "acme-store",
             "credential": {"kind": "client_credentials", "client_id_file": write_secret(tmp_path, "cid", CC_ID),
                            "client_secret_file": write_secret(tmp_path, "csec", CC_SECRET)},
             "approval": {"approved_by": "andre", "approved_on": "2026-12-08", "approval_ref": "a-cat"}}
    else:
        c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN))
    if catalog_reads:
        c["catalog_reads"] = True
    return [c]


def _service(tmp_path, fake, *, enabled: bool, catalog_reads: bool = True, cc: bool = False, ledger=None):
    path = write_connections(tmp_path, _conns(tmp_path, catalog_reads=catalog_reads, cc=cc))
    return StoreService(connections_file=path, ledger=ledger if ledger is not None else MemoryLedger(),
                        transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                        compliance=AllowCompliance(), catalog_reads_enabled=enabled,
                        new_sync_id=iter(f"{i:032x}" for i in range(1, 99)).__next__)


def _fake(name="planted", scopes=CATALOG_SCOPES, **kw) -> FakeShopify:
    return FakeShopify(orders=[order(1)], scopes=scopes, catalogs={"acme-store": _catalog(name)}, **kw)


def _queries(fake: FakeShopify) -> list[str]:
    return [plain(b["query"]) for b in fake.graphql_bodies]


# ---- the scope policy ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("scopes,code", [
    ({"read_orders", "read_products", "read_online_store_navigation", "write_products"},
     "STORE_TOKEN_HAS_WRITE_SCOPE"),
    ({"read_orders", "read_products", "read_online_store_navigation", "write_online_store_navigation"},
     "STORE_TOKEN_HAS_WRITE_SCOPE"),
    ({"read_orders", "read_products", "read_online_store_navigation", "write_orders"}, "STORE_TOKEN_HAS_WRITE_SCOPE"),
    ({"read_orders", "read_products", "read_online_store_navigation", "write_themes"}, "STORE_TOKEN_HAS_WRITE_SCOPE"),
    ({"read_orders", "read_products", "read_online_store_navigation", "read_customers"}, "STORE_TOKEN_EXCESS_SCOPE"),
    ({"read_orders", "read_products", "read_online_store_navigation", "read_publications"},
     "STORE_TOKEN_EXCESS_SCOPE"),
    ({"read_orders", "read_products", "read_online_store_navigation", "read_inventory"}, "STORE_TOKEN_EXCESS_SCOPE"),
    ({"read_orders", "read_products"}, "STORE_SCOPE_MISSING"),
    ({"read_orders", "read_online_store_navigation"}, "STORE_SCOPE_MISSING"),
    ({"read_products", "read_online_store_navigation"}, "STORE_SCOPE_MISSING"),
])
def test_catalog_scope_policy_refuses(scopes, code):
    assert _err(check_scopes, scopes, catalog=True) == code


def test_catalog_scope_policy_accepts_the_minimum():
    check_scopes({"read_orders", "read_products", "read_online_store_navigation"}, catalog=True)
    check_scopes({"read_orders", "read_all_orders", "read_products", "read_online_store_navigation"}, catalog=True)
    assert CLIENT_CATALOG_SCOPES == frozenset({"read_products", "read_online_store_navigation"})


@pytest.mark.parametrize("scopes", [{"read_orders", "read_products"}, {"read_orders", "read_online_store_navigation"},
                                    {"read_orders", "read_products", "read_online_store_navigation"}])
def test_catalog_scopes_stay_excess_when_catalog_reads_are_off(scopes):
    assert _err(check_scopes, scopes) == "STORE_TOKEN_EXCESS_SCOPE"


# ---- the switches: off by default, both needed -----------------------------------------------------------------

def test_env_switch_is_exactly_one():
    assert catalog_reads_enabled({"RR_STORE_CATALOG_READS_ENABLED": "1"}) is True
    for v in ("", "0", "true", "yes", "11", " 1x"):
        assert catalog_reads_enabled({"RR_STORE_CATALOG_READS_ENABLED": v}) is False
    assert catalog_reads_enabled({}) is False


def test_from_env_defaults_off(monkeypatch):
    assert StoreService.from_env({})._catalog_enabled is False
    assert StoreService.from_env({"RR_STORE_CATALOG_READS_ENABLED": "1"})._catalog_enabled is True


def test_connection_flag_defaults_off_and_is_strict(tmp_path):
    p = write_connections(tmp_path, [conn("acme", "acme-store", "/x")])
    assert load_connections(p)["acme"].catalog_reads is False
    c = conn("acme", "acme-store", "/x")
    c["catalog_reads"] = "yes"
    assert _err(load_connections, write_connections(tmp_path, [c])) == "STORE_CONFIG_INVALID"


@pytest.mark.parametrize("enabled,flag", [(False, True), (True, False), (False, False)])
def test_without_both_switches_no_catalog_query_is_sent_and_nothing_changes(tmp_path, enabled, flag):
    fake = _fake(scopes=("read_orders",))
    svc = _service(tmp_path, fake, enabled=enabled, catalog_reads=flag)
    svc.sync("acme")
    assert _queries(fake) == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]
    snap = json.loads(svc.snapshot("acme"))
    assert "catalog" not in snap and "catalog" not in snap["coverage"]
    assert "broken-store-flows-v1" not in snap["coverage"]["agents"]
    # integration X2: the key exists only with the global switch on, so switch-off status equals main's
    assert svc.status("acme").get("catalog_reads", False) is False
    assert ("catalog_reads" in svc.status("acme")) is enabled


@pytest.mark.parametrize("enabled,flag", [(False, True), (True, False)])
def test_with_a_switch_off_a_token_with_catalog_scopes_is_still_excess(tmp_path, enabled, flag):
    fake = _fake()
    svc = _service(tmp_path, fake, enabled=enabled, catalog_reads=flag)
    assert _err(svc.sync, "acme") == "STORE_TOKEN_EXCESS_SCOPE"
    assert _queries(fake) == [m.PREFLIGHT_QUERY]


# ---- both switches on ------------------------------------------------------------------------------------------

def test_catalog_is_read_after_orders_and_lands_in_the_snapshot(tmp_path):
    fake = _fake()
    ledger = MemoryLedger()
    svc = _service(tmp_path, fake, enabled=True, ledger=ledger)
    out = svc.sync("acme")
    assert _queries(fake) == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY, m.PRODUCTS_QUERY, m.COLLECTIONS_QUERY,
                              m.MENUS_QUERY]
    assert out["catalog"]["products_read"] == 8 and out["catalog"]["menu_items_read"] == 13
    snap = json.loads(svc.snapshot("acme"))
    cat = snap["catalog"]
    assert cat["products_complete"] and cat["collections_complete"] and cat["menus_complete"]
    assert [p["product_id"] for p in cat["products"]][:2] == ["shopify-product-1001", "shopify-product-1002"]
    assert snap["coverage"]["agents"]["broken-store-flows-v1"]["covered"] is True
    assert snap["coverage"]["catalog"]["menu_items_unresolved"] == 1          # 4013: a PRODUCT link with no id
    assert snap["coverage"]["catalog"]["products_variants_over_cap"] == 1     # 1007
    done = ledger.events[-1]
    assert done["event_type"] == "rr_store_read_completed"
    assert done["payload"]["catalog"]["products_read"] == 8
    assert done["payload"]["granted_scopes"] == sorted(CATALOG_SCOPES)
    assert svc.status("acme")["catalog_reads"] is True
    # the online store URL is reduced to a boolean; no URL from the store is kept
    assert "example.com" not in svc.snapshot("acme").decode()


def test_missing_catalog_scope_is_refused_before_any_order_is_read(tmp_path):
    fake = _fake(scopes=("read_orders", "read_products"))
    svc = _service(tmp_path, fake, enabled=True)
    assert _err(svc.sync, "acme") == "STORE_SCOPE_MISSING"
    assert _queries(fake) == [m.PREFLIGHT_QUERY]


@pytest.mark.parametrize("extra", ["write_products", "write_online_store_navigation", "write_orders"])
def test_write_scope_is_refused_before_any_read_with_catalog_on(tmp_path, extra):
    fake = _fake(scopes=CATALOG_SCOPES + (extra,))
    svc = _service(tmp_path, fake, enabled=True)
    assert _err(svc.sync, "acme") == "STORE_TOKEN_HAS_WRITE_SCOPE"
    assert _queries(fake) == [m.PREFLIGHT_QUERY]
    assert _err(svc.snapshot, "acme") == "NOT_SYNCED"


def test_client_credentials_with_a_catalog_write_scope_are_refused_before_graphql(tmp_path):
    fake = _fake(tokens={}, cc_scope="read_orders,read_products,read_online_store_navigation,write_products")
    svc = _service(tmp_path, fake, enabled=True, cc=True)
    assert _err(svc.sync, "acme") == "STORE_TOKEN_HAS_WRITE_SCOPE"
    assert fake.graphql_bodies == []


def test_client_credentials_with_catalog_scopes_read_the_catalog(tmp_path):
    fake = _fake(tokens={}, cc_scope="read_orders,read_products,read_online_store_navigation")
    svc = _service(tmp_path, fake, enabled=True, cc=True)
    assert svc.sync("acme")["catalog"]["collections_read"] == 4


def test_turning_the_connection_flag_off_drops_a_catalog_snapshot(tmp_path):
    fake = _fake()
    svc = _service(tmp_path, fake, enabled=True)
    svc.sync("acme")
    write_connections(tmp_path, _conns(tmp_path, catalog_reads=False))
    assert _err(svc.snapshot, "acme") == "NOT_SYNCED"


def test_read_catalog_refuses_without_the_session_switch():
    fake = _fake()
    s = ShopifySession("acme-store", deadline_s=60.0, transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep)
    s.use_static_token(Secret(TOKEN))
    assert _err(s.preflight) == "STORE_TOKEN_EXCESS_SCOPE"
    s.stats.granted_scopes = sorted(CATALOG_SCOPES)          # even if scopes were somehow recorded
    assert _err(s.read_catalog, max_products=5, max_collections=5, max_menus=5,
                max_cost_points=1e6) == "STORE_SCOPE_MISSING"
    assert m.PRODUCTS_QUERY not in _queries(fake)


# ---- the queries --------------------------------------------------------------------------------------------

def test_catalog_queries_are_read_only_constants_without_customer_fields_or_urls():
    for q in m.CATALOG_QUERIES:
        assert q.startswith("query ") and "mutation" not in q.lower()
        words = set(re.findall(r"[A-Za-z_]+", q))
        assert not words & set(m.FORBIDDEN_FIELDS), words & set(m.FORBIDDEN_FIELDS)
        assert ("url" in words) is (q is m.MENUS_QUERY)     # one form asks for it, and drops it (test_typed_link.py)
        assert "$" not in q.replace("$first", "").replace("$after", "")   # only the two pagination variables
    assert q.count("{") == q.count("}")


# ---- caps and truncation ------------------------------------------------------------------------------------------

def _session(fake, **kw) -> ShopifySession:
    s = ShopifySession("acme-store", deadline_s=60.0, transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep, catalog_reads=True)
    s.use_static_token(Secret(TOKEN))
    s.preflight()
    return s


def test_product_cap_marks_products_incomplete():
    fake = _fake()
    read = _session(fake).read_catalog(max_products=3, max_collections=250, max_menus=50, max_cost_points=1e6)
    assert len(read.products.nodes) == 3 and read.products.truncated_by == "max_items"
    catalog, counts = translate_catalog(read)
    assert catalog.products_complete is False and catalog.collections_complete is True
    assert counts["products_truncated_by"] == "max_items"


def test_cost_budget_marks_the_rest_incomplete():
    fake = _fake()
    s = _session(fake)
    s.stats.cost_points = 10.0
    read = s.read_catalog(max_products=500, max_collections=250, max_menus=50, max_cost_points=10.0)
    assert read.products.truncated_by == read.collections.truncated_by == read.menus.truncated_by == "cost_budget"
    catalog, _ = translate_catalog(read)
    assert not (catalog.products_complete or catalog.collections_complete or catalog.menus_complete)


def test_menu_item_cap_marks_menus_incomplete():
    items = [{"id": f"gid://shopify/MenuItem/{i}", "title": "x", "type": "SEARCH", "resourceId": None, "items": []}
             for i in range(1, MAX_CATALOG_MENU_ITEMS + 2)]
    cat = {"products": [], "collections": [],
           "menus": [{"handle": "big", "items": items[:250]}, {"handle": "big2", "items": items[250:500]},
                     {"handle": "big3", "items": items[500:]}]}
    fake = FakeShopify(orders=[], scopes=CATALOG_SCOPES, catalogs={"acme-store": cat})
    catalog, counts = translate_catalog(_session(fake).read_catalog(max_products=5, max_collections=5, max_menus=50,
                                                                    max_cost_points=1e6))
    assert len(catalog.menu_items) == MAX_CATALOG_MENU_ITEMS and counts["menu_items_capped"] is True
    assert catalog.menus_complete is False


def test_too_costly_page_is_halved():
    fake = _fake()
    err = httpx.Response(200, headers={"content-type": "application/json", "x-shopify-api-version": m.API_VERSION},
                         content=json.dumps({"errors": [{"message": "too costly",
                                                         "extensions": {"code": "MAX_COST_EXCEEDED"}}]}).encode())
    s = _session(fake)
    fake.script = [err]
    read = s.read_catalog(max_products=500, max_collections=250, max_menus=50, max_cost_points=1e6)
    assert len(read.products.nodes) == 8
    assert fake.graphql_bodies[2]["variables"]["first"] == m.PRODUCTS_PAGE_SIZE // 2


# ---- strict parsing and minimisation ---------------------------------------------------------------------------

def _with(mutate) -> FakeShopify:
    cat = _catalog("planted")
    mutate(cat)
    return FakeShopify(orders=[], scopes=CATALOG_SCOPES, catalogs={"acme-store": cat})


@pytest.mark.parametrize("mutate", [
    lambda c: c["products"][0].update(title="Classic Tee"),                         # a field never requested
    lambda c: c["products"][0]["variants"]["nodes"][0].update(price="-1.00"),
    lambda c: c["products"][0]["variants"]["nodes"][0].update(price="1.005"),
    lambda c: c["products"][0]["variants"]["nodes"][0].update(price=25),
    lambda c: c["products"][0].update(status="PUBLISHED"),
    lambda c: c["collections"][0]["productsCount"].update(precision="ROUGH"),
    lambda c: c["products"].append(copy.deepcopy(c["products"][0])),                # one product id twice
])
def test_unexpected_answers_are_refused(mutate):
    s = _session(_with(mutate))
    with pytest.raises(StoreError) as e:
        translate_catalog(s.read_catalog(max_products=500, max_collections=250, max_menus=50, max_cost_points=1e6))
    assert e.value.code == "STORE_RESPONSE_INVALID"


@pytest.mark.parametrize("change", [{"type": "LINK"}, {"tags": ["x"]}])     # a field never requested
def test_a_menu_that_is_not_what_was_asked_loses_itself_only(change):
    """Round 2, L25 (coordinator's H5): until Dec 24 2026 it refused the whole read, the orders too."""
    s = _session(_with(lambda c: c["menus"][0]["items"][0].update(change)))
    catalog, counts = translate_catalog(s.read_catalog(max_products=500, max_collections=250, max_menus=50,
                                                       max_cost_points=1e6))
    whole, _ = translate_catalog(_session(_with(lambda c: None)).read_catalog(
        max_products=500, max_collections=250, max_menus=50, max_cost_points=1e6))
    first = whole.menu_items[0].menu_handle
    assert [i.menu_item_id for i in catalog.menu_items] == [
        i.menu_item_id for i in whole.menu_items if i.menu_handle != first]
    assert catalog.menus_complete is False and counts["menus_truncated_by"] == "menu_too_long"
    assert catalog.products == whole.products


def test_titles_and_handles_are_minimised():
    def mutate(c):
        c["menus"][0]["items"][0]["title"] = "Home\x00\x1b[31m" + "y" * 200
        c["products"][0]["handle"] = "Überhut"
    catalog, _ = translate_catalog(_session(_with(mutate)).read_catalog(
        max_products=500, max_collections=250, max_menus=50, max_cost_points=1e6))
    title = catalog.menu_items[0].title
    assert len(title) == 64 and title.isprintable() and "\x00" not in title and "\x1b" not in title
    assert catalog.products[0].handle is None


def test_menu_items_are_flattened_in_read_order_with_depth_and_targets():
    catalog, counts = translate_catalog(_session(_fake()).read_catalog(
        max_products=500, max_collections=250, max_menus=50, max_cost_points=1e6))
    got = [(i.menu_item_id[len("shopify-menu-item-"):], i.depth, i.target_id) for i in catalog.menu_items]
    assert got[:6] == [("4001", 1, None), ("4002", 1, "shopify-collection-3001"), ("4003", 2, "shopify-product-1002"),
                       ("4014", 3, "shopify-product-1008"), ("4004", 2, "shopify-collection-3002"),
                       ("4005", 2, "shopify-product-1003")]
    assert counts["menu_items_unresolved"] == 1


def test_a_menu_item_target_of_the_wrong_kind_is_unresolved():
    def mutate(c):
        c["menus"][0]["items"][2]["resourceId"] = "gid://shopify/Collection/3001"      # 4006 is a PRODUCT item
    catalog, counts = translate_catalog(_session(_with(mutate)).read_catalog(
        max_products=500, max_collections=250, max_menus=50, max_cost_points=1e6))
    item = next(i for i in catalog.menu_items if i.menu_item_id == "shopify-menu-item-4006")
    assert item.target_id is None and counts["menu_items_unresolved"] == 2
