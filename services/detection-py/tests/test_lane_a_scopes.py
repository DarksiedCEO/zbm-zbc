"""Lane A tester (eng-leak-2): ADR 0020 scope rules, driven through the real HTTP app (``api.app``).

Spec under test (brief, Dec 8 2026), written independently of the builder's code:
  - the store connector must never request or accept a write scope;
  - any new read scope (the catalog / navigation reads the broken-store-flows leak needs) is config-gated and
    default OFF, so with no configuration a credential carrying it is refused.

Fakes only: a fake Shopify behind httpx.MockTransport, an injected clock, an in-memory ledger. No network.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import (CC_ID, CC_SECRET, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn,
                          order, write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from store_connector import shopify_models
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}

# Write scopes a catalog / navigation feature could be tempted to ask for, plus the order ones.
WRITE_SCOPES = ("write_products", "write_orders", "write_online_store_navigation", "write_inventory",
                "write_publications", "write_online_store_pages", "write_themes")
# Read scopes a broken-store-flows detector would need. ADR 0020: config-gated, default OFF.
NEW_READ_SCOPES = ("read_products", "read_online_store_navigation", "read_publications", "read_inventory",
                   "read_online_store_pages")
# Spellings that are writes in substance but dodge a plain ``startswith("write_")``.
DISGUISED_WRITES = ("WRITE_products", " write_products", "unauthenticated_write_checkouts", "Write_Orders")


def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """No catalog / scope configuration from the shell may leak into a 'config off' test."""
    import os
    for k in list(os.environ):
        if k.startswith("RR_") or "CATALOG" in k.upper() or "SCOPE" in k.upper():
            monkeypatch.delenv(k, raising=False)


def _install(tmp_path, monkeypatch, fake: FakeShopify, conns: list) -> StoreService:
    """A StoreService built with ONLY the pre-existing constructor arguments: any new option the builder adds
    takes its default, which is exactly the 'config off' state under test."""
    _clean_env(monkeypatch)
    svc = StoreService(connections_file=write_connections(tmp_path, conns), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                       now=lambda: NOW, compliance=AllowCompliance())
    monkeypatch.setattr(api, "STORE", svc)
    return svc


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _static(tmp_path) -> list:
    return [conn("acme", "acme-store", write_secret(tmp_path, "tok", TOKEN))]


def _cc(tmp_path) -> list:
    return [{"client_id": "acme", "platform": "shopify", "shop": "acme-store.myshopify.com",
             "credential": {"kind": "client_credentials",
                            "client_id_file": write_secret(tmp_path, "cid", CC_ID),
                            "client_secret_file": write_secret(tmp_path, "csec", CC_SECRET)},
             "approval": {"approved_by": "andre", "approved_on": "2026-10-24", "approval_ref": "a-2"}}]


def _data_queries(fake: FakeShopify) -> list[str]:
    """GraphQL documents sent after the preflight (anything that could read store data)."""
    return [b["query"] for b in fake.graphql_bodies if b["query"] != shopify_models.PREFLIGHT_QUERY]


def _assert_refused_no_snapshot(client: TestClient, r, reasons: set[str], codes: frozenset = frozenset({422})) -> None:
    assert r.status_code in codes, r.text
    assert r.json()["detail"]["reason"] in reasons, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert snap.status_code == 409 and snap.json()["detail"]["reason"] == "NOT_SYNCED", snap.text


# ---- write scopes: never accepted -----------------------------------------------------------------------------

@pytest.mark.parametrize("scope", WRITE_SCOPES)
def test_static_token_with_a_write_scope_is_refused_before_any_data_read(tmp_path, monkeypatch, client, scope):
    fake = FakeShopify(orders=[order(1)], scopes=("read_orders", scope))
    _install(tmp_path, monkeypatch, fake, _static(tmp_path))
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    _assert_refused_no_snapshot(client, r, {"STORE_TOKEN_HAS_WRITE_SCOPE"})
    assert _data_queries(fake) == []


@pytest.mark.parametrize("scope", DISGUISED_WRITES)
def test_disguised_write_scopes_are_refused(tmp_path, monkeypatch, client, scope):
    """Case or prefix games must not turn a write scope into an accepted one (either refusal code is acceptable;
    acceptance is the defect). A handle that is not a valid scope slug is refused as an invalid answer (502)."""
    fake = FakeShopify(orders=[order(1)], scopes=("read_orders", scope))
    _install(tmp_path, monkeypatch, fake, _static(tmp_path))
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    _assert_refused_no_snapshot(client, r, {"STORE_TOKEN_HAS_WRITE_SCOPE", "STORE_TOKEN_EXCESS_SCOPE",
                                            "STORE_RESPONSE_INVALID"}, frozenset({422, 502}))
    assert _data_queries(fake) == []


@pytest.mark.parametrize("scope", ("write_products", "write_online_store_navigation"))
def test_client_credentials_write_scope_refused_before_graphql(tmp_path, monkeypatch, client, scope):
    fake = FakeShopify(orders=[order(1)], tokens={}, cc_scope=f"read_orders,{scope}")
    _install(tmp_path, monkeypatch, fake, _cc(tmp_path))
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    _assert_refused_no_snapshot(client, r, {"STORE_TOKEN_HAS_WRITE_SCOPE"})
    assert fake.graphql_bodies == []


# ---- new read scopes: config-gated, default OFF ---------------------------------------------------------------

@pytest.mark.parametrize("scope", NEW_READ_SCOPES)
def test_new_read_scope_with_config_off_is_refused(tmp_path, monkeypatch, client, scope):
    fake = FakeShopify(orders=[order(1)], scopes=("read_orders", scope))
    _install(tmp_path, monkeypatch, fake, _static(tmp_path))
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    _assert_refused_no_snapshot(client, r, {"STORE_TOKEN_EXCESS_SCOPE"})
    assert _data_queries(fake) == []


@pytest.mark.parametrize("scope", ("read_products", "read_online_store_navigation"))
def test_client_credentials_new_read_scope_with_config_off_is_refused(tmp_path, monkeypatch, client, scope):
    fake = FakeShopify(orders=[order(1)], tokens={}, cc_scope=f"read_orders,{scope}")
    _install(tmp_path, monkeypatch, fake, _cc(tmp_path))
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    _assert_refused_no_snapshot(client, r, {"STORE_TOKEN_EXCESS_SCOPE"})
    assert fake.graphql_bodies == []


def test_from_env_with_no_configuration_accepts_only_the_order_scopes(tmp_path, monkeypatch, client):
    """The service the real app builds at import (``StoreService.from_env``) with an empty environment: a
    read_products credential is refused. Swapped in through the env factory, then given the test fakes only for
    transport, ledger, clock and the compliance gate (those are not scope configuration)."""
    _clean_env(monkeypatch)
    svc = StoreService.from_env({"RR_STORE_CONNECTIONS_FILE": write_connections(tmp_path, _static(tmp_path))})
    fake = FakeShopify(orders=[order(1)], scopes=("read_orders", "read_products"))
    svc._transport, svc._ledger, svc._compliance = fake.transport, MemoryLedger(), AllowCompliance()
    svc._now = lambda: NOW
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    _assert_refused_no_snapshot(client, r, {"STORE_TOKEN_EXCESS_SCOPE"})


def test_the_minimum_order_scope_still_syncs(tmp_path, monkeypatch, client):
    """Control: the refusals above are about the scope, not a broken harness."""
    fake = FakeShopify(orders=[order(1)], scopes=("read_orders",))
    _install(tmp_path, monkeypatch, fake, _static(tmp_path))
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).status_code == 200


# ---- the connector never sends a write operation --------------------------------------------------------------

_MUTATION = re.compile(r"\bmutation\b|\bsubscription\s*[{(]", re.IGNORECASE)


def _strip_graphql_comments(doc: str) -> str:
    return re.sub(r"#[^\n]*", "", doc)


def test_no_graphql_document_in_the_connector_is_a_mutation():
    docs = {k: v for k, v in vars(shopify_models).items()
            if isinstance(v, str) and "{" in v and re.search(r"\bquery\b|\bmutation\b", v)}
    assert docs, "no GraphQL documents found in shopify_models"
    for name, doc in docs.items():
        assert not _MUTATION.search(_strip_graphql_comments(doc)), name


def test_every_request_of_a_successful_sync_is_a_read(tmp_path, monkeypatch, client):
    fake = FakeShopify(orders=[order(i) for i in range(1, 4)], scopes=("read_orders",))
    _install(tmp_path, monkeypatch, fake, _static(tmp_path))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    assert fake.graphql_bodies
    for body in fake.graphql_bodies:
        doc = _strip_graphql_comments(body["query"]).lstrip()
        assert doc.startswith("query") or doc.startswith("{"), doc[:60]
        assert not _MUTATION.search(doc)
        assert set(body) <= {"query", "variables", "operationName"}
