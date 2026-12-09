"""Lane A tester (eng-leak-2): the catalog-read gate and caps, through the real HTTP app.

Spec: ADR 0020 + the PROPOSED amendment (docs/adr/0020-amendment-draft-read-catalog.md): catalog reads happen only
with BOTH the environment switch (exactly "1") and the connection's ``catalog_reads: true``; otherwise no catalog
query is sent and a catalog scope on the credential is refused as excess. Caps are hard; a part read only up to a
cap is marked incomplete, never padded.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import api
import test_lane_a_support as S
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, write_connections, write_secret
from store_connector import shopify_models as m
from store_connector.service import StoreService


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _svc(tmp_path, monkeypatch, fake, env_value: str | None, conn_flag) -> StoreService:
    c = conn(S.CLIENT, S.SHOP, write_secret(tmp_path, "t", TOKEN))
    if conn_flag is not None:
        c["catalog_reads"] = conn_flag
    env = {"RR_STORE_CONNECTIONS_FILE": write_connections(tmp_path, [c])}
    if env_value is not None:
        env["RR_STORE_CATALOG_READS_ENABLED"] = env_value
    svc = StoreService.from_env(env)
    svc._transport, svc._ledger, svc._compliance = fake.transport, MemoryLedger(), AllowCompliance()
    clock = Clock()
    svc._mono, svc._sleep, svc._now = clock.monotonic, clock.sleep, (lambda: NOW)
    monkeypatch.setattr(api, "STORE", svc)
    return svc


def _catalog_queries(fake) -> list:
    return [b for b in fake.graphql_bodies if b["query"] in m.CATALOG_QUERIES]


@pytest.mark.parametrize("env_value,conn_flag", [(None, None), (None, True), ("1", None), ("1", False),
                                                 ("true", True), ("yes", True), ("on", True), ("0", True),
                                                 ("", True), ("11", True), ("1.0", True)])
def test_catalog_scope_refused_unless_both_switches_are_on(tmp_path, monkeypatch, client, env_value, conn_flag):
    fake = S.CatalogShopify(S.planted_catalog(), scopes=S.CATALOG_SCOPES)
    _svc(tmp_path, monkeypatch, fake, env_value, conn_flag)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "STORE_TOKEN_EXCESS_SCOPE", r.text
    assert _catalog_queries(fake) == []


@pytest.mark.parametrize("env_value,conn_flag", [(None, True), ("1", False), ("true", True)])
def test_one_switch_off_order_only_sync_unchanged(tmp_path, monkeypatch, client, env_value, conn_flag):
    fake = S.CatalogShopify(S.planted_catalog(), scopes=("read_orders",))
    _svc(tmp_path, monkeypatch, fake, env_value, conn_flag)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code == 200, r.text
    assert "catalog" not in r.json()
    snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH).json()
    assert "catalog" not in snap and S.AGENT_ID not in snap["coverage"]["agents"]
    assert _catalog_queries(fake) == []


@pytest.mark.parametrize("bad", ["1", 1, "true", None])
def test_connection_flag_must_be_a_real_boolean(tmp_path, monkeypatch, client, bad):
    """``"catalog_reads": "1"`` (a string) in Andre's approval file must not count as approval."""
    fake = S.CatalogShopify(S.planted_catalog(), scopes=S.CATALOG_SCOPES)
    _svc(tmp_path, monkeypatch, fake, "1", bad)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code != 200 or _catalog_queries(fake) == [], r.text
    assert r.status_code != 500


def test_both_on_reads_catalog_and_sends_only_catalog_queries(tmp_path, monkeypatch, client):
    fake = S.CatalogShopify(S.planted_catalog(), scopes=S.CATALOG_SCOPES)
    _svc(tmp_path, monkeypatch, fake, "1", True)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code == 200, r.text
    sent = {b["query"] for b in fake.graphql_bodies}
    assert sent <= {m.PREFLIGHT_QUERY, m.ORDERS_QUERY, *m.CATALOG_QUERIES}
    assert {m.PRODUCTS_QUERY, m.COLLECTIONS_QUERY, m.MENUS_QUERY} <= sent
    for b in _catalog_queries(fake):
        assert set(b["variables"]) == {"first", "after"}
    snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH).json()
    assert snap["coverage"]["agents"][S.AGENT_ID]["covered"] is True


def test_turning_the_connection_flag_off_drops_the_held_catalog_snapshot(tmp_path, monkeypatch, client):
    fake = S.CatalogShopify(S.planted_catalog(), scopes=S.CATALOG_SCOPES)
    svc = _svc(tmp_path, monkeypatch, fake, "1", True)
    assert client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH).status_code == 200
    c = conn(S.CLIENT, S.SHOP, write_secret(tmp_path, "t", TOKEN))
    c["catalog_reads"] = False
    write_connections(tmp_path, [c])                 # same path: the service re-reads it on every call
    r = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "NOT_SYNCED", r.text
    assert svc is api.STORE


def test_catalog_holds_no_customer_or_url_data(tmp_path, monkeypatch, client):
    cat = S.planted_catalog()
    fake = S.CatalogShopify(cat, scopes=S.CATALOG_SCOPES)
    _svc(tmp_path, monkeypatch, fake, "1", True)
    client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH).json()
    blob = json.dumps(snap["catalog"])
    assert "example.com" not in blob and "https://" not in blob and "@" not in blob
    import re
    for q in m.CATALOG_QUERIES:
        tokens = set(re.findall(r"[A-Za-z_]+", q))
        for word in m.FORBIDDEN_FIELDS + ("url", "description", "descriptionHtml", "vendor", "tags", "images",
                                          "unitCost", "inventoryItem", "mutation"):
            assert word not in tokens, (word, q[:40])


# ---- caps: a part read up to a cap is incomplete, never padded ---------------------------------------------------

def test_more_products_than_the_cap_marks_products_incomplete(tmp_path, monkeypatch, client):
    cat = S.clean_catalog()
    cat["products"] = [S.product(8000000 + i, [S.variant(9000000 + i)]) for i in range(501)]
    fake = S.CatalogShopify(cat, scopes=S.CATALOG_SCOPES)
    _svc(tmp_path, monkeypatch, fake, "1", True)
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH).json()
    assert len(snap["catalog"]["products"]) == 500
    assert snap["catalog"]["products_complete"] is False
    cov = snap["coverage"]["agents"][S.AGENT_ID]
    assert cov["covered"] is False or "not checked" in cov["why"], cov


def test_more_than_50_variants_marks_the_product_incomplete(tmp_path, monkeypatch, client):
    cat = S.clean_catalog()
    p = S.product(8100000, [S.variant(9100000 + i, available=False) for i in range(50)])
    p["variants"]["pageInfo"]["hasNextPage"] = True
    cat["products"].append(p)
    fake = S.CatalogShopify(cat, scopes=S.CATALOG_SCOPES)
    _svc(tmp_path, monkeypatch, fake, "1", True)
    assert client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH).status_code == 200
    snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH).json()
    prod = next(x for x in snap["catalog"]["products"] if x["product_id"] == "shopify-product-8100000")
    assert prod["variants_complete"] is False
