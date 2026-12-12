"""Lane J tester (eng-leak-6): shared helpers for the refund / return anomaly tests (no tests in this module).

Written from the Lane J spec (brief, Dec 8 2026): deterministic refund-anomaly rules over order fields the store
connector already fetches, reached through the real HTTP app: ``POST /stores/sync`` -> ``POST /stores/snapshot`` ->
the detect route -> ``rr_report``. Fake data only: no network, no real store, example.com / 555-01xx only.

Interface (names only) from docs/rr/refund-anomalies.md on the builder's branch: agent ``refund-anomalies-v1``,
route ``/agents/refund-anomalies/detect`` taking ``{client_id, refunds, rules?}``, switch
``RR_STORE_REFUND_CHECKS_ENABLED`` (``refund_checks_enabled`` on StoreService), snapshot key ``refunds``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi.testclient import TestClient

import api
from _store_fakes import (TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, money, order,
                          write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
AGENT = "refund-anomalies-v1"
ROUTE = "/agents/refund-anomalies/detect"
DISCOUNT_ROUTE = "/agents/discount-misuse/detect"
NOW = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)
CENT = Decimal("0.01")
CLASSES = ("OBSERVED", "ESTIMATED", "UNKNOWN")


class Seq:
    """Hands out unique fake order numbers (legacyResourceId = 5000 + n)."""

    def __init__(self, start: int = 1) -> None:
        self.n = start - 1

    def __call__(self) -> int:
        self.n += 1
        return self.n


def line(sku: str, qty: int, price: str, *, kept: int | None = None, cur: str = "USD") -> dict:
    """One fake line: ``qty`` ordered at ``price``; ``kept`` units still on the order (default all)."""
    return {"sku": sku, "quantity": qty, "currentQuantity": qty if kept is None else kept,
            "originalUnitPriceSet": money(price, cur)}


def node(n: int, lines: list, *, refunded: str = "0.00", status: str | None = None, codes: list | None = None,
         age_h: float = 24.0, now: datetime = NOW, **kw) -> dict:
    """A fake Shopify order node. Status follows the refund unless given: PAID, PARTIALLY_REFUNDED or REFUNDED."""
    if status is None:
        if Decimal(refunded) <= 0:
            status = "PAID"
        else:
            full = sum(Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]) * li["quantity"] for li in lines)
            status = "REFUNDED" if Decimal(refunded) >= full else "PARTIALLY_REFUNDED"
    apps = [code_app(c, pct=10.0) for c in (codes or [])]
    return order(n, lines=lines, refunded=refunded, status=status, codes=apps,
                 created=now - timedelta(hours=age_h), allocations=[[] for _ in lines], total_discounts="0.00", **kw)


def make_store(tmp_path, monkeypatch, nodes: list, *, enabled: bool = True, now: datetime = NOW,
               client_id: str = "acme") -> StoreService:
    """A StoreService on a fake Shopify holding ``nodes``, installed as the app's STORE."""
    fake = FakeShopify(shops={"acme-store": nodes}, tokens={"acme-store": TOKEN})
    conns = [conn(client_id, "acme-store", write_secret(tmp_path, f"tok-{client_id}", TOKEN))]
    clock = Clock()
    svc = StoreService(connections_file=write_connections(tmp_path, conns), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=clock.monotonic, sleep=clock.sleep, now=lambda: now,
                       compliance=AllowCompliance(), refund_checks_enabled=enabled)
    svc.fake = fake
    monkeypatch.setattr(api, "STORE", svc)
    return svc


def sync_and_snapshot(client: TestClient, client_id: str = "acme") -> dict:
    """POST /stores/sync then POST /stores/snapshot; the snapshot JSON."""
    r = client.post("/stores/sync", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def detect(client: TestClient, records: list, *, rules: dict | None = None, client_id: str = "acme") -> list[dict]:
    """The refund-anomaly findings for ``records`` (one request, as orchestrator-go sends them)."""
    body: dict = {"client_id": client_id, "refunds": records}
    if rules is not None:
        body["rules"] = rules
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["findings"]


def run(client: TestClient, tmp_path, monkeypatch, nodes: list, **kw) -> tuple[dict, list[dict]]:
    """Sync a fake store holding ``nodes`` and run the check on its snapshot: (snapshot, findings)."""
    make_store(tmp_path, monkeypatch, nodes, **kw)
    snap = sync_and_snapshot(client)
    return snap, detect(client, snap.get("refunds") or [])


def order_no(f: dict) -> int:
    """The fake order number of an order finding."""
    return int(f["entity_id"].rsplit("-", 1)[1]) - 5000


def stable(findings: list[dict]) -> list[dict]:
    """Findings without their run time, sorted: what must be equal across re-runs."""
    return sorted(({k: v for k, v in f.items() if k != "detected_at"} for f in findings),
                  key=lambda f: f["finding_id"])


def money_by_class(findings: list[dict]) -> dict[str, list[Decimal]]:
    """Each finding's figure under its own evidence class; UNKNOWN collects None."""
    out: dict[str, list] = {c: [] for c in CLASSES + ("MODELED",)}
    for f in findings:
        rv = f["recoverable_value"]
        out[f["evidence_class"]].append(Decimal(rv["amount_usd"]) if rv else None)
    return out


def scan_from(client: TestClient, snap: dict, findings: list[dict], client_id: str = "acme") -> dict:
    """The scan dict orchestrator-go hands rr_report (discount-misuse run on the same snapshot too)."""
    disc: list = []
    if snap["orders"]:
        r = client.post(DISCOUNT_ROUTE, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        disc = r.json()["findings"]
    allf = findings + disc
    return {"scan_id": "2" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": snap["coverage"]["taken_at"], "findings": allf, "overlapping_claims": {},
            "non_live_data_source": False, "ledger_verify": {"valid": True}, "ledger_events_created": len(allf),
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def baseline_orders(seq: Seq, count: int, sku: str = "BASE-A", price: str = "30.00", qty: int = 2,
                    refunded_every: int = 0) -> list:
    """``count`` ordinary orders of ``qty`` units; every ``refunded_every``-th one has one unit refunded."""
    out = []
    for i in range(count):
        if refunded_every and i % refunded_every == 0:
            out.append(node(seq(), [line(sku, qty, price, kept=qty - 1)], refunded=price))
        else:
            out.append(node(seq(), [line(sku, qty, price)]))
    return out


def sku_orders(seq: Seq, sku: str, units: int, refunded: int, price: str = "40.00") -> list:
    """``units`` one-unit orders of ``sku``, the first ``refunded`` of them fully refunded (unit returned)."""
    out = []
    for i in range(units):
        if i < refunded:
            out.append(node(seq(), [line(sku, 1, price, kept=0)], refunded=price))
        else:
            out.append(node(seq(), [line(sku, 1, price)]))
    return out
