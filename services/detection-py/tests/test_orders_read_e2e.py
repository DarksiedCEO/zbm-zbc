"""End to end from the store sync entry (POST /stores/sync -> /stores/snapshot -> the agents' detect routes), for the
order-identity rule (orders-read fix 1, Dec 11 2026; docs/rr/contracts/order-identity.md). Fake data only.

Wiring: api /stores/sync -> StoreService.sync -> ShopifySession.read_orders (composed form) -> order_view.build ->
translate_shipping_fee / translate_payments (view only) -> snapshot (coverage left_out) -> /agents/*/detect."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import _shipfee_fixtures as sfx
import api
from _order_read_fakes import AnyFormShopify, repeat_on_page_two
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, money, order
from _store_fakes import write_connections, write_secret
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _sync(client, tmp_path, monkeypatch, fake) -> dict:
    entry = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    entry["shipping_fee_rules"] = sfx.RULES
    svc = StoreService(connections_file=write_connections(tmp_path, [entry]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), shipping_fee_checks_enabled=True, payment_checks_enabled=True,
                       payment_customer_matching_enabled=True)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    return client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()


def _full_refund(n: dict) -> dict:
    n["displayFinancialStatus"] = "REFUNDED"
    n["totalRefundedSet"] = {"shopMoney": dict(n["totalPriceSet"]["shopMoney"])}
    return n


def test_shipping_fee_route_gets_no_figure_for_orders_a_later_page_shows_refunded(client, tmp_path, monkeypatch):
    planted = sfx.planted()
    snap = _sync(client, tmp_path, monkeypatch, AnyFormShopify(planted, pager=repeat_on_page_two(_full_refund)))
    r = client.post("/agents/shipping-fee-leaks/detect", headers=AUTH,
                    json={"client_id": "acme", "shipping_fee": snap["shipping_fee"],
                          "rules": snap["shipping_fee_rules"]})
    assert r.status_code == 200, r.text
    repeated = {"shopify-order-" + n["legacyResourceId"] for n in planted[:4]}
    assert not repeated & {f["entity_id"] for f in r.json()["findings"]}
    assert snap["coverage"]["shipping_fee"]["left_out"]["order_copies_conflict"] == 4
    assert r.json()["findings"], "the other planted leaks are still found"


def test_failed_payments_route_gets_no_figure_for_an_order_read_authorized_then_paid(client, tmp_path, monkeypatch):
    ns = [order(i, status="PAID", created=NOW - timedelta(days=1, hours=i)) for i in range(1, 9)]
    ns[0] = order(1, status="AUTHORIZED", created=NOW - timedelta(days=3),
                  lines=[{"sku": "UNIQ-1", "quantity": 1, "originalUnitPriceSet": money("90.00")}])
    ns[5] = order(6, status="AUTHORIZED", created=NOW - timedelta(days=3),
                  lines=[{"sku": "UNIQ-6", "quantity": 1, "originalUnitPriceSet": money("70.00")}])
    fake = AnyFormShopify(ns, pager=repeat_on_page_two(lambda n: dict(n, displayFinancialStatus="PAID"), 0, 1))
    snap = _sync(client, tmp_path, monkeypatch, fake)
    r = client.post("/agents/failed-payments/detect", headers=AUTH,
                    json={"client_id": "acme", "as_of": snap["coverage"]["taken_at"], "payments": snap["payments"]})
    assert r.status_code == 200, r.text
    figures = {f["entity_id"]: f["recoverable_value"]["amount_usd"] for f in r.json()["findings"]
               if f.get("recoverable_value")}
    assert "shopify-order-5001" not in figures
    assert figures.get("shopify-order-5006") == "70.00"          # the consistent attempt is still reported
    assert snap["coverage"]["payments"]["left_out"] == {"order_copies_conflict": 1}
