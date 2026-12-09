"""Lane A tester (eng-leak-2): hostile catalog / navigation data through the real HTTP app.

The rule for every hostile input (brief): the service never answers 500, never crashes or hangs, never invents a
figure from garbage (no NaN, no negative, no float money), and either refuses the read with a closed reason code or
handles the entity deterministically. Idempotent re-runs give the same snapshot and the same findings.
"""

from __future__ import annotations

import copy
import json
import time

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
import test_lane_a_support as S

REFUSED = {502, 422}


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app, raise_server_exceptions=False)


def _run_hostile(tmp_path, monkeypatch, client, catalog: dict, budget_s: float = 20.0):
    """Sync a hostile catalog; returns (sync status, findings or None, report or None)."""
    S.install(tmp_path, monkeypatch, S.CatalogShopify(catalog, scopes=S.CATALOG_SCOPES))
    t0 = time.monotonic()
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code != 500, r.text
    if r.status_code != 200:
        assert r.status_code in REFUSED, r.text
        assert set(r.json()["detail"]) == {"reason", "message"}, r.text
        return r.status_code, None, None
    snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH).json()
    d = client.post(S.DETECT_ROUTE, json=S.detect_body(snap), headers=S.AUTH)
    assert d.status_code != 500, d.text
    assert time.monotonic() - t0 < budget_s, "hostile catalog took too long"
    if d.status_code != 200:
        assert d.status_code == 422, d.text
        return 200, None, None
    findings = d.json()["findings"]
    S.assert_no_float_money(findings)
    rep = rr_report.build_report(S.scan_from(snap, findings, client))
    S.assert_no_float_money(rep)
    return 200, findings, rep


def _with_variant(price, available=True) -> dict:
    cat = S.clean_catalog()
    cat["products"].append(S.product(7600001, [S.variant(7600011, price=price, available=available)]))
    return cat


# ---- prices: negative, NaN, infinities, floats, over-precise, absurd --------------------------------------------

@pytest.mark.parametrize("price", ["-5.00", "-0.01", "NaN", "nan", "Infinity", "-Infinity", "1e309", "1E3",
                                   "19.999", "0x10", "", " 10.00", "10,00", "１０.００", 19.99, 0, -1, True, [],
                                   {"amount": "1.00"}, "99999999999999999999999.00"])
def test_hostile_prices_never_produce_garbage_figures(tmp_path, monkeypatch, client, price):
    status, findings, rep = _run_hostile(tmp_path, monkeypatch, client, _with_variant(price))
    if findings is None:
        return
    blob = json.dumps(findings) + json.dumps(rep)
    assert "NaN" not in blob and "Infinity" not in blob
    for f in findings:
        rv = f["recoverable_value"]
        if rv is not None:
            assert not rv["amount_usd"].startswith("-")


@pytest.mark.parametrize("price", ["-5.00", "-0.01"])
def test_negative_price_on_a_sellable_variant_is_not_silently_clean(tmp_path, monkeypatch, client, price):
    """A sellable variant priced below zero is at least as broken as one priced at zero: refuse the read or flag it."""
    status, findings, _rep = _run_hostile(tmp_path, monkeypatch, client, _with_variant(price))
    if findings is not None:
        assert S.findings_mentioning(findings, {7600011, 7600001}), "negative price accepted as a clean variant"


# ---- missing / wrong-typed fields -----------------------------------------------------------------------------

def _drop(path: tuple, cat: dict | None = None) -> dict:
    cat = copy.deepcopy(cat or S.planted_catalog())
    node = cat
    for p in path[:-1]:
        node = node[p]
    node.pop(path[-1], None)
    return cat


@pytest.mark.parametrize("path", [("products", 0, "variants"), ("products", 0, "status"),
                                  ("products", 0, "id"), ("products", 0, "variants", "nodes", 0, "price"),
                                  ("products", 0, "variants", "nodes", 0, "availableForSale"),
                                  ("products", 0, "publishedOnCurrentPublication"), ("menus", 0, "items"),
                                  ("menus", 0, "items", 0, "type"), ("menus", 0, "items", 0, "resourceId"),
                                  ("collections", 0, "publishedOnCurrentPublication")])
def test_missing_fields_never_500(tmp_path, monkeypatch, client, path):
    _run_hostile(tmp_path, monkeypatch, client, _drop(path))


@pytest.mark.parametrize("mutate", [
    lambda c: c["products"][0].__setitem__("status", 7),
    lambda c: c["products"][0].__setitem__("status", "PUBLISHED_EVERYWHERE"),
    lambda c: c["products"][0].__setitem__("variants", None),
    lambda c: c["products"][0]["variants"].__setitem__("nodes", "x"),
    lambda c: c["products"][0].__setitem__("publishedOnCurrentPublication", "yes"),
    lambda c: c["menus"][0]["items"][0].__setitem__("resourceId", 12345),
    lambda c: c["menus"][0]["items"][0].__setitem__("resourceId", "gid://shopify/Product/../../admin"),
    lambda c: c["menus"][0]["items"][0].__setitem__("type", "javascript"),
    lambda c: c["products"].append(None),
    lambda c: c["products"].append({"__proto__": {}, "constructor": "x"}),
    lambda c: c.__setitem__("menus", {"not": "a list"}),
    lambda c: c["products"][0].__setitem__("customer", {"email": "someone@example.com"}),
])
def test_wrong_types_and_unexpected_fields_never_500(tmp_path, monkeypatch, client, mutate):
    cat = S.planted_catalog()
    mutate(cat)
    _status, findings, rep = _run_hostile(tmp_path, monkeypatch, client, cat)
    if findings is not None:
        assert "someone@example.com" not in json.dumps(findings) + json.dumps(rep)


# ---- huge strings and unicode ---------------------------------------------------------------------------------

@pytest.mark.parametrize("title", ["A" * 1_000_000, "‮evil‬", "​" * 1000, "🐱" * 5000,
                                   "[click](https://evil.example)<img src=x onerror=alert(1)>|*x*",
                                   "line1\nline2\r\n| injected | row |", "\x00\x01\x1b[31m", "\ud800"],
                         ids=["huge", "rtl", "zwsp", "emoji", "md-inject", "newline-row", "ctrl", "surrogate"])
def test_hostile_titles_and_handles(tmp_path, monkeypatch, client, title):
    cat = S.planted_catalog()
    for p in cat["products"]:
        p["title"] = title
        p["handle"] = title[:300]
    for it in cat["menus"][0]["items"]:
        it["title"] = title
    _status, findings, rep = _run_hostile(tmp_path, monkeypatch, client, cat)
    if rep is None:
        return
    md = rr_report.render_markdown(rep)
    assert len(md) < 2_000_000, "report size not bounded by the hostile title"
    import re
    code_span = re.compile(r"(`+) .*? \1")
    for line in md.splitlines():
        outside = code_span.sub("", line)
        assert re.search(r"(?<!\\)[<>\[\]]", outside) is None or not any(
            t in line for t in ("evil", "injected", "onerror")), line   # store text: nothing unescaped outside spans
        assert "://" not in outside or "evil" not in outside, line
    for line in md.splitlines():
        if line.startswith("| ") and "injected" in line:
            pytest.fail(f"table row injected: {line}")


# ---- duplicates ------------------------------------------------------------------------------------------------

def test_duplicate_product_ids_do_not_double_count(tmp_path, monkeypatch, client):
    cat = S.planted_catalog()
    dup = next(p for p in cat["products"] if p["legacyResourceId"] == str(S.ZERO_PRICE_PRODUCT))
    cat["products"].append(copy.deepcopy(dup))
    _status, findings, _rep = _run_hostile(tmp_path, monkeypatch, client, cat)
    if findings is None:
        return
    hits = S.findings_mentioning(findings, {S.ZERO_PRICE_VARIANT, S.ZERO_PRICE_PRODUCT})
    assert len({f["finding_id"] for f in findings}) == len(findings)
    assert len(hits) == 1, f"duplicate product produced {len(hits)} findings"


def test_conflicting_duplicates_are_not_resolved_by_luck(tmp_path, monkeypatch, client):
    """Same product id twice, once broken and once fine: the outcome must not depend on list order."""
    outcomes = []
    for order_ in (0, 1):
        cat = S.clean_catalog()
        broken = S.product(7600001, [S.variant(7600011, price="0.00")])
        fine = S.product(7600001, [S.variant(7600011, price="10.00")])
        cat["products"] += [broken, fine] if order_ == 0 else [fine, broken]
        _status, findings, _rep = _run_hostile(tmp_path / f"o{order_}", monkeypatch, client, cat)
        outcomes.append(None if findings is None else bool(S.findings_mentioning(findings, {7600011, 7600001})))
    assert outcomes[0] == outcomes[1], f"order-dependent outcome: {outcomes}"


def test_duplicate_menu_items(tmp_path, monkeypatch, client):
    cat = S.planted_catalog()
    cat["menus"][0]["items"] += copy.deepcopy(cat["menus"][0]["items"])
    _status, findings, _rep = _run_hostile(tmp_path, monkeypatch, client, cat)
    if findings is not None:
        assert len({f["finding_id"] for f in findings}) == len(findings)


# ---- cyclic / deep menus ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("depth", [3, 4, 50])
def test_deep_menus_terminate(tmp_path, monkeypatch, client, depth):
    cat = S.clean_catalog()
    leaf = S.item(7700000, "PRODUCT", S.gid("Product", S.DELETED_PRODUCT))
    node = leaf
    for i in range(depth):
        node = S.item(7700001 + i, "HTTP", None, children=[node])
    cat["menus"].append(S.menu(7500002, [node], handle="deep"))
    _run_hostile(tmp_path, monkeypatch, client, cat)


@pytest.mark.parametrize("which", [4, 2, 3])        # script slot: 2 products, 3 collections, 4 menus
@pytest.mark.parametrize("depth", [5_000, 200_000])
def test_pathologically_nested_store_answer_is_refused_not_500(tmp_path, monkeypatch, client, which, depth):
    """Raw bytes from the store nested far past any recursion limit (a hostile or broken upstream). The GraphQL
    requests of a catalog sync are: 0 preflight, 1 orders page, 2 products, 3 collections, 4 menus."""
    import httpx
    field = {2: "products", 3: "collections", 4: "menus"}[which]
    body = (b'{"data":{"' + field.encode() + b'":{"pageInfo":{"hasNextPage":false,"endCursor":null},"nodes":'
            + b"[" * depth + b"]" * depth + b"}}}")
    raw = httpx.Response(200, content=body, headers={"content-type": "application/json",
                                                     "x-shopify-api-version": "2026-10"})
    fake = S.CatalogShopify(S.clean_catalog(), scopes=S.CATALOG_SCOPES, script=[None] * which + [raw])
    S.install(tmp_path, monkeypatch, fake)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code == 502 and r.json()["detail"]["reason"] == "STORE_RESPONSE_INVALID", r.text[:300]


def test_self_referencing_menu_ids_terminate(tmp_path, monkeypatch, client):
    """JSON cannot hold a true cycle; the closest a store can send is items that repeat their ancestors' ids, or a
    menu item pointing at a menu. Neither may loop or crash."""
    cat = S.clean_catalog()
    a = S.item(7800001, "HTTP", None)
    b = S.item(7800002, "HTTP", None, children=[S.item(7800001, "HTTP", None, children=[
        S.item(7800002, "HTTP", None)])])
    a["items"] = [b]
    cat["menus"].append(S.menu(7500003, [a, S.item(7800003, "MENU", S.gid("Menu", 7500003))], handle="loop"))
    _run_hostile(tmp_path, monkeypatch, client, cat)


def test_menu_links_to_a_menu_resource_kind_it_does_not_know(tmp_path, monkeypatch, client):
    cat = S.clean_catalog()
    cat["menus"][0]["items"].append(S.item(7800010, "BLOG", S.gid("Blog", 1)))
    _status, findings, _rep = _run_hostile(tmp_path, monkeypatch, client, cat)
    if findings is not None:
        assert not S.findings_mentioning(findings, {S.GOOD_PRODUCT, S.GOOD_COLLECTION})


# ---- idempotency ------------------------------------------------------------------------------------------------

def test_re_runs_are_idempotent(tmp_path, monkeypatch):
    client = TestClient(api.app)
    S.install(tmp_path, monkeypatch, S.CatalogShopify(S.planted_catalog(), scopes=S.CATALOG_SCOPES))
    snap1, f1, rep1, md1 = S.run_pipeline(client)
    snap2, f2, rep2, md2 = S.run_pipeline(client)
    assert snap1["snapshot_id"] == snap2["snapshot_id"]
    assert [x["finding_id"] for x in f1] == [x["finding_id"] for x in f2]

    def strip(fs):
        return [{k: v for k, v in f.items() if k != "detected_at"} for f in fs]
    assert strip(f1) == strip(f2)
    f3 = S.detect(client, snap1)
    assert strip(f3) == strip(f1)
    assert md1 == md2


def test_catalog_order_does_not_change_the_findings(tmp_path, monkeypatch):
    client = TestClient(api.app)
    cat = S.planted_catalog()
    S.install(tmp_path / "a", monkeypatch, S.CatalogShopify(cat, scopes=S.CATALOG_SCOPES))
    _s, f1, _r, _m = S.run_pipeline(client)
    rev = copy.deepcopy(cat)
    rev["products"].reverse()
    rev["menus"][0]["items"].reverse()
    rev["collections"].reverse()
    S.install(tmp_path / "b", monkeypatch, S.CatalogShopify(rev, scopes=S.CATALOG_SCOPES))
    _s, f2, _r, _m = S.run_pipeline(client)
    assert sorted(x["finding_id"] for x in f1) == sorted(x["finding_id"] for x in f2)


# ---- scope: catalog enabled still never accepts a write scope ---------------------------------------------------

@pytest.mark.parametrize("scope", ["write_products", "write_online_store_navigation", "write_orders"])
def test_catalog_enabled_still_refuses_write_scopes(tmp_path, monkeypatch, client, scope):
    fake = S.CatalogShopify(S.planted_catalog(), scopes=tuple(S.CATALOG_SCOPES) + (scope,))
    S.install(tmp_path, monkeypatch, fake)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "STORE_TOKEN_HAS_WRITE_SCOPE", r.text


def test_catalog_enabled_still_refuses_unrelated_read_scopes(tmp_path, monkeypatch, client):
    fake = S.CatalogShopify(S.planted_catalog(), scopes=tuple(S.CATALOG_SCOPES) + ("read_customers",))
    S.install(tmp_path, monkeypatch, fake)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "STORE_TOKEN_EXCESS_SCOPE", r.text


def test_catalog_enabled_without_the_catalog_scope_is_not_a_clean_result(tmp_path, monkeypatch, client):
    """Config on but the credential lacks the catalog scope: either refused, or the detector is NOT COVERED. A
    silent 'zero findings, covered' would tell the client a broken store is clean."""
    fake = S.CatalogShopify(S.planted_catalog(), scopes=("read_orders",))
    S.install(tmp_path, monkeypatch, fake)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code != 500, r.text
    if r.status_code == 200:
        snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH).json()
        cov = snap["coverage"]["agents"].get(S.AGENT_ID)
        assert cov is None or cov["covered"] is False, cov
