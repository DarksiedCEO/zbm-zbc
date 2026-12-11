"""Lane I (failed payments), Dec 11 2026 fix lane eng-leak-39 on 0d645f1 (AEGIS-confirmed), Andre-approved changes:

1. p16: a cancelled order Shopify still marks paid (not refunded) counts as an order in which money moved: an
   authorization sharing an item with it inside the grouping window is ESTIMATED, never OBSERVED; it completes nothing;
   the report discloses how many were counted.
2. p14: an attempt the read matched to a paid order of the same items, outside the grouping window, never says "no paid
   order of the same items was matched to this attempt".
3. Customer identity (Order.customer.id only, own switch, default off): see the customer section below.

Every test drives the real path unless it says otherwise: fake Shopify -> POST /stores/sync -> POST /stores/snapshot ->
POST /agents/failed-payments/detect -> rr_report. Fake orders only, no network.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost, money, order,
                          write_connections, write_secret)
from agents import failed_payments as fp
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.service import StoreService
from zbm_schema import Finding
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/failed-payments/detect"
CT = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("120.00")}]
CT_SALE = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("110.00")}]
NO_SKU = [{"sku": None, "quantity": 1, "originalUnitPriceSet": money("120.00")}]
NO_REORDER = "no paid order of the same items was matched to this attempt"
MAYBE_PAID = "may already be paid for; check before capturing"


def d(days: float) -> datetime:
    return NOW - timedelta(days=days)


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


class CustomerShopify(FakeShopify):
    """FakeShopify that also answers the customer-id orders query (m.ORDERS_QUERY_WITH_CUSTOMER); ``customers`` maps
    an order's legacyResourceId to the customer node to serve (absent: no customer key in the node)."""

    def __init__(self, *a, customers: dict | None = None, **kw):
        super().__init__(*a, **kw)
        self.customers = customers or {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        q = getattr(m, "ORDERS_QUERY_WITH_CUSTOMER", None)
        if q is None or body.get("query") != q:
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        if request.headers.get("x-shopify-access-token") != TOKEN:
            return httpx.Response(401, content=b'{"errors":"[API] Invalid API key or access token"}')
        nodes = []
        for n in self.shops["acme-store"]:
            n = dict(n)
            if n["legacyResourceId"] in self.customers:
                n["customer"] = self.customers[n["legacyResourceId"]]
            nodes.append(n)
        v = body["variables"]
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        return self.json({"data": {"orders": {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                           "endCursor": f"c:{nxt}" if page else None},
                                              "nodes": page}},
                          "extensions": cost()})


def service(tmp_path: Path, fake: FakeShopify, *, as_of: datetime = NOW, ledger: MemoryLedger | None = None,
            **switches) -> StoreService:
    tmp_path.mkdir(parents=True, exist_ok=True)
    tok = write_secret(tmp_path, "t", TOKEN)
    kw = dict(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
              ledger=ledger if ledger is not None else MemoryLedger(), transport=fake.transport,
              monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: as_of, compliance=AllowCompliance(),
              payment_checks_enabled=True)
    kw.update(switches)
    return StoreService(**kw)


def run(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, orders: list[dict], *,
        customers: dict | None = None, rules: dict | None = None, as_of: datetime = NOW,
        **switches) -> tuple[dict, list[dict], dict, StoreService, CustomerShopify]:
    """(snapshot, findings JSON, report row with markdown, service, fake) through the real routes."""
    fake = CustomerShopify(orders=orders, customers=customers)
    svc = service(tmp_path, fake, as_of=as_of, **switches)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    body: dict[str, Any] = {"client_id": "acme", "as_of": snap["coverage"]["taken_at"], "payments": snap["payments"]}
    if rules is not None:
        body["rules"] = rules
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    findings = r.json()["findings"]
    for f in findings:
        assert hallucination_check(Finding.model_validate(f)) is None
        assert len(f["cause_description"]) <= CAUSE_DESCRIPTION_MAX_CHARS
    scan = {"scan_id": "1" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": as_of.isoformat(), "findings": findings, "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": 0, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"]}
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == fp.AGENT_ID)
    row["markdown"] = rr_report.render_markdown(rep)
    return snap, findings, row, svc, fake


def summary(findings: list[dict]) -> list[tuple[str, str, str | None, str]]:
    return sorted((f["entity_id"], f["evidence_class"], (f["recoverable_value"] or {}).get("amount_usd"),
                   f["methodology_id"]) for f in findings)


# ==== 1. p16: cancelled orders Shopify still marks paid ==========================================================

@pytest.mark.parametrize("status", ["PAID", "PARTIALLY_REFUNDED", "PARTIALLY_PAID"])
def test_p16_cancelled_order_still_marked_paid_lowers_a_sharing_authorization_to_estimated(
        client, tmp_path, monkeypatch, status):
    """p16 repro: a cancelled order still marked paid (any money-moved state) sharing CAT-TREE 1 day before a $120
    authorization: ESTIMATED fp_auth_maybe_paid $120 (was OBSERVED), disclosed in coverage, ledger and report."""
    orders = [order(2, lines=CT_SALE, status=status, cancelled=True, created=d(6)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row, svc, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "120.00", "fp_auth_maybe_paid")]
    (f,) = findings
    assert MAYBE_PAID in f["cause_description"]
    assert "a cancelled one that the store still marks paid counts" in f["methodology"]
    assert datetime.fromisoformat(snap["payments"][0]["shared_item_paid_at"]) == d(6)
    pc = snap["coverage"]["payments"]
    assert pc["cancelled_still_paid"] == 1 and pc["left_out"].get("cancelled", 0) == (status == "PARTIALLY_PAID")
    assert pc["matched_to_paid"] == {}            # it completes nothing
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["payments"]["cancelled_still_paid"] == 1
    assert ("- 1 cancelled order that Shopify still marks paid (not refunded) counted as orders in which money moved: "
            "an authorization sharing an item with one inside the grouping window gets an estimated figure, never an "
            "observed one. They complete no attempt.") in row["markdown"]
    assert row["observed_usd_in_window"] is None


def test_p16_control_the_same_order_not_cancelled_is_unchanged(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT_SALE, status="PAID", created=d(6)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row, _, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "120.00", "fp_auth_maybe_paid")]
    assert "cancelled_still_paid" not in snap["coverage"]["payments"]
    assert "still marks paid (not refunded)" not in row["markdown"]


def test_p16_cancelled_paid_order_of_the_same_items_after_the_attempt_completes_nothing(client, tmp_path, monkeypatch):
    """A cancelled PAID re-order of the SAME items 1 day after: not a completion (the finding stays), but ESTIMATED."""
    orders = [order(2, lines=CT, status="PAID", cancelled=True, created=d(4)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, _, _, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "120.00", "fp_auth_maybe_paid")]
    rec = snap["payments"][0]
    assert rec["intent_role"] == "open" and rec["same_items_paid_at"] is None
    assert snap["coverage"]["payments"]["matched_to_paid"] == {}


@pytest.mark.parametrize("kind", ["refunded", "test", "far"])
def test_p16_what_does_not_lower_the_class(client, tmp_path, monkeypatch, kind):
    """A cancelled REFUNDED order (money went back), a cancelled TEST order, or a cancelled PAID order outside the
    7-day window: the authorization stays OBSERVED $120."""
    status, test, created = {"refunded": ("REFUNDED", False, d(6)), "test": ("PAID", True, d(6)),
                             "far": ("PAID", False, d(13))}[kind]
    orders = [order(2, lines=CT_SALE, status=status, cancelled=True, test=test, created=created),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row, _, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00", "fp_auth_uncaptured")]
    assert snap["coverage"]["payments"].get("cancelled_still_paid") == (1 if kind == "far" else None)
    assert row["observed_usd_in_window"] == "120.00"
