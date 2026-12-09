"""Lane I tester (eng-leak-4): failed-payment / dunning check, end to end through the real HTTP app.

Written from the Lane I spec (brief, Dec 8 2026), not from the builder's tests: a fake Shopify store is synced through
``POST /stores/sync``, read back through ``POST /stores/snapshot``, its payment records are posted to the detect route,
and the scan is rendered by ``rr_report``. Fake data only (no real store, no network, example.com / 555-01xx only).

Interface taken from docs/rr/failed-payments.md (builder's branch): agent ``failed-payments-v1``, route
``/agents/failed-payments/detect`` with ``{client_id, as_of, payments, rules?}``, switch
``RR_STORE_PAYMENT_CHECKS_ENABLED`` (``payment_checks_enabled`` on StoreService), snapshot key ``payments``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, money, order,
                          write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from store_connector import shopify_models as m
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
AGENT = "failed-payments-v1"
ROUTE = "/agents/failed-payments/detect"
DISCOUNT_ROUTE = "/agents/discount-misuse/detect"
NOW = datetime(2026, 10, 24, 12, 0, 0, tzinfo=timezone.utc)
FP_STATES = ("AUTHORIZED", "PENDING", "PARTIALLY_PAID", "EXPIRED", "VOIDED")


# ---- helpers (also imported by test_lane_i_adversarial.py) ----------------------------------------------------

def line(sku: str, qty: int, price: str, cur: str = "USD") -> dict:
    """One fake order line."""
    return {"sku": sku, "quantity": qty, "originalUnitPriceSet": money(price, cur)}


def node(n: int, status: str, *, age: timedelta, now: datetime = NOW, lines: list | None = None, **kw) -> dict:
    """A fake Shopify order node created ``age`` before ``now``."""
    return order(n, status=status, created=now - age, lines=lines, **kw)


def make_store(tmp_path, monkeypatch, nodes: list, *, now: datetime = NOW, enabled: bool = True,
               client_id: str = "acme") -> StoreService:
    """A StoreService on a fake Shopify, installed as the app's STORE."""
    fake = FakeShopify(shops={"acme-store": nodes}, tokens={"acme-store": TOKEN})
    conns = [conn(client_id, "acme-store", write_secret(tmp_path, f"tok-{client_id}", TOKEN))]
    svc = StoreService(connections_file=write_connections(tmp_path, conns), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                       now=lambda: now, compliance=AllowCompliance(), payment_checks_enabled=enabled)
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


def detect(client: TestClient, snap: dict, *, rules: dict | None = None, client_id: str = "acme") -> list[dict]:
    """The failed-payment findings for a snapshot, posted in batches of 1000 as orchestrator-go would."""
    payments = snap.get("payments") or []
    out: list[dict] = []
    for i in range(0, max(len(payments), 1), 1000):
        body = {"client_id": client_id, "as_of": snap["coverage"]["taken_at"], "payments": payments[i:i + 1000]}
        if rules is not None:
            body["rules"] = rules
        r = client.post(ROUTE, json=body, headers=AUTH)
        assert r.status_code == 200, r.text
        out += r.json()["findings"]
    return out


def run(client: TestClient, tmp_path, monkeypatch, nodes: list, *, now: datetime = NOW,
        rules: dict | None = None) -> tuple[dict, list[dict]]:
    """Sync a fake store holding ``nodes`` and run the check; (snapshot, findings)."""
    make_store(tmp_path, monkeypatch, nodes, now=now)
    snap = sync_and_snapshot(client)
    return snap, detect(client, snap, rules=rules)


def by_order(findings: list[dict]) -> dict[str, dict]:
    """Findings keyed by order number (the fake's legacyResourceId is 5000 + n)."""
    return {int(f["entity_id"].rsplit("-", 1)[1]) - 5000: f for f in findings}


def scan_from(client: TestClient, snap: dict, findings: list[dict], client_id: str = "acme") -> dict:
    """The scan dict orchestrator-go would hand rr_report, with discount-misuse run on the same snapshot."""
    disc = []
    if snap["orders"]:
        r = client.post(DISCOUNT_ROUTE, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        disc = r.json()["findings"]
    allf = findings + disc
    return {"scan_id": "1" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": snap["coverage"]["taken_at"], "findings": allf, "overlapping_claims": {},
            "non_live_data_source": False, "ledger_verify": {"valid": True}, "ledger_events_created": len(allf),
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


# ---- planted store -----------------------------------------------------------------------------------------------

def planted() -> list:
    """One order per planted case, plus noise that must never be flagged."""
    d = timedelta(days=1)
    return [
        # flagged
        node(1, "AUTHORIZED", age=4 * d, lines=[line("FP-A", 2, "40.00")]),                 # FP-1 OBSERVED 80.00
        node(2, "AUTHORIZED", age=5 * d, lines=[line("FP-B", 1, "100.00")],
             codes=[code_app("SAVE10", pct=10.0)]),                                          # FP-1 OBSERVED 90.00
        node(3, "PENDING", age=8 * d, lines=[line("FP-C", 1, "25.00")]),                     # FP-2 UNKNOWN
        node(4, "PARTIALLY_PAID", age=9 * d, lines=[line("FP-D", 3, "10.00")]),              # FP-3 UNKNOWN
        node(5, "EXPIRED", age=10 * d, lines=[line("FP-E", 1, "60.00")]),                    # FP-4 UNKNOWN
        node(6, "VOIDED", age=11 * d, lines=[line("FP-F", 1, "70.00")]),                     # FP-5 UNKNOWN
        node(7, "AUTHORIZED", age=6 * d, lines=[line("FP-G", 1, "50.00")], edited=True),     # FP-1 UNKNOWN
        # never flagged
        node(20, "AUTHORIZED", age=1 * d, lines=[line("Y-1", 1, "10.00")]),                  # too young
        node(21, "PENDING", age=2 * d, lines=[line("Y-2", 1, "10.00")]),                     # too young
        node(22, "AUTHORIZED", age=9 * d, lines=[line("T-1", 1, "10.00")], test=True),       # test order
        node(23, "PENDING", age=9 * d, lines=[line("C-1", 1, "10.00")], cancelled=True),     # cancelled
        node(24, "REFUNDED", age=9 * d, lines=[line("R-1", 1, "10.00")], refunded="10.00"),  # refunded
        node(25, "PARTIALLY_REFUNDED", age=9 * d, lines=[line("R-2", 2, "10.00")], refunded="10.00"),
        node(26, "PAID", age=9 * d, lines=[line("P-1", 1, "10.00")]),                        # paid
        node(27, "EXPIRED", age=12 * d, lines=[line("RE-1", 1, "33.00")]),                   # re-ordered, paid:
        node(28, "PAID", age=10 * d, lines=[line("RE-1", 1, "33.00")]),                      # suppresses 27
    ]


def test_planted_failed_payments_are_found_with_evidence(client, tmp_path, monkeypatch):
    snap, findings = run(client, tmp_path, monkeypatch, planted())
    got = by_order(findings)
    assert sorted(got) == [1, 2, 3, 4, 5, 6, 7]
    expect = {1: ("OBSERVED", "80.00", "fp_auth_uncaptured"), 2: ("OBSERVED", "90.00", "fp_auth_uncaptured"),
              3: ("UNKNOWN", None, "fp_pending_unpaid"), 4: ("UNKNOWN", None, "fp_partial_balance"),
              5: ("UNKNOWN", None, "fp_auth_expired"), 6: ("UNKNOWN", None, "fp_auth_voided"),
              7: ("UNKNOWN", None, "fp_auth_no_exact_amount")}
    for n, (ev, amount, method) in expect.items():
        f = got[n]
        assert f["agent_id"] == AGENT and f["client_id"] == "acme"
        assert f["entity_type"] == "order" and f["entity_id"] == f"shopify-order-{5000 + n}"
        assert f["evidence_class"] == ev and f["methodology_id"] == method
        assert f["leak_category"] == "failed_payment"
        assert f["cause_description"] and f["methodology"]
        if amount is None:
            assert f["recoverable_value"] is None
            assert "$" not in f["cause_description"]          # no figure claimed in the text either
        else:
            assert Decimal(f["recoverable_value"]["amount_usd"]) == Decimal(amount)
            assert f["recoverable_value"]["amount_usd"] == amount   # Decimal string, cents, not a float
            assert f"${amount}" in f["cause_description"]
    assert got[6]["cause_certainty"] == "uncertain"
    assert {got[n]["cause_certainty"] for n in (1, 2, 3, 4, 5, 7)} == {"named"}
    # no customer data anywhere in the payment records
    for rec in snap["payments"]:
        assert set(rec) <= {"order_id", "placed_at", "financial_status", "amount_basis", "merchandise_net_usd",
                            "same_items_paid_at"}
    assert "@" not in json.dumps(snap)


def test_clean_store_gives_zero_findings(client, tmp_path, monkeypatch):
    d = timedelta(days=1)
    nodes = [node(i, "PAID", age=i * d, lines=[line(f"OK-{i}", 1, "20.00")]) for i in range(1, 30)]
    nodes += [node(40, "AUTHORIZED", age=2 * d), node(41, "PENDING", age=6 * d),
              node(42, "REFUNDED", age=20 * d, refunded="100.00"), node(43, "VOIDED", age=20 * d, test=True)]
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    assert findings == []
    scan = scan_from(client, snap, findings)
    rep = rr_report.build_report(scan)
    fp = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert fp["covered"] is True and fp["findings"] == 0
    assert fp["observed_usd_in_window"] is None and fp["estimated_usd_in_window"] is None
    assert "No findings in the covered checks" in rr_report.render_markdown(rep)


def test_report_shape_and_money_kept_per_evidence_class(client, tmp_path, monkeypatch):
    nodes = planted()
    # stacked discount codes on paid orders give ESTIMATED discount-misuse findings in the same report
    nodes += [order(60 + i, codes=[code_app("SAVE10", pct=10.0), code_app("TAKE5", amount="5.00")],
                    created=NOW - timedelta(days=3 + i)) for i in range(3)]
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    scan = scan_from(client, snap, findings)
    rep = rr_report.build_report(scan)
    fp = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert fp["title"] == "Failed and unpaid payments" and fp["covered"] is True
    assert fp["findings"] == 7
    assert fp["observed_usd_in_window"] == "170.00"              # 80.00 + 90.00, OBSERVED only
    assert fp["estimated_usd_in_window"] is None and fp["modeled_usd_in_window"] is None
    assert fp["findings_without_figure"] == 5
    disc = next(a for a in rep["agents"] if a["agent_id"] == "discount-misuse-v1")
    assert disc["estimated_usd_in_window"] is not None and disc["observed_usd_in_window"] is None
    assert rep["evidence_counts"]["OBSERVED"] == 2 and rep["evidence_counts"]["UNKNOWN"] == 5
    assert rep["evidence_counts"]["ESTIMATED"] == 3
    # no projection for an open-authorization state, and no grand total anywhere
    assert all(p["agent_id"] != AGENT for p in rep["projections"])
    flat = json.dumps(rep)
    total = Decimal("170.00") + Decimal(disc["estimated_usd_in_window"])
    assert str(total) not in flat
    rows = [r for r in rep["findings"] if r["agent_id"] == AGENT]
    assert {r["quotable"] for r in rows if r["evidence_class"] == "OBSERVED"} == {True}
    assert {r["quotable"] for r in rows if r["evidence_class"] == "UNKNOWN"} == {False}
    md = rr_report.render_markdown(rep)
    row = next(x for x in md.splitlines() if x.startswith("| Failed and unpaid payments |"))
    assert row == "| Failed and unpaid payments | yes | 7 | $170.00 | — | — |"
    assert "grand total" not in md.lower().replace("no grand total", "")
    assert rep["payment_counts"]["orders_checked"] == 10    # 1-7, young 20 and 21, re-ordered 27
    for f in rows:
        if f["evidence_class"] == "UNKNOWN":
            assert f["amount_usd"] is None


def test_switch_off_by_default_no_payment_records_and_no_new_query(client, tmp_path, monkeypatch):
    svc = StoreService(connections_file=None)
    assert svc._payments_enabled is False                           # constructor default
    assert StoreService.from_env({})._payments_enabled is False     # environment default
    for v in ("0", "true", "yes", " 1x", "on"):
        assert StoreService.from_env({"RR_STORE_PAYMENT_CHECKS_ENABLED": v})._payments_enabled is False
    store = make_store(tmp_path, monkeypatch, planted(), enabled=False)
    snap = sync_and_snapshot(client)
    assert "payments" not in snap and "payments" not in snap["coverage"]
    assert AGENT not in snap["coverage"]["agents"]
    # ADR 0020: same query, no customer or other protected field requested, with the switch on or off
    for body in store.fake.graphql_bodies:
        assert body["query"] in (m.PREFLIGHT_QUERY, m.ORDERS_QUERY)
    for field in m.FORBIDDEN_FIELDS:
        assert f" {field} " not in m.ORDERS_QUERY and f"{{ {field}" not in m.ORDERS_QUERY


def test_rerun_is_idempotent(client, tmp_path, monkeypatch):
    make_store(tmp_path, monkeypatch, planted())
    snap1 = sync_and_snapshot(client)
    f1 = detect(client, snap1)
    snap2 = sync_and_snapshot(client)
    f2 = detect(client, snap2)
    assert snap1["snapshot_id"] == snap2["snapshot_id"]
    strip = [{k: v for k, v in f.items() if k != "detected_at"} for f in f1]
    assert strip == [{k: v for k, v in f.items() if k != "detected_at"} for f in f2]
    assert len({f["finding_id"] for f in f1}) == len(f1)
    # posting the same records twice in one request gives one finding per order, not two
    body = {"client_id": "acme", "as_of": snap1["coverage"]["taken_at"], "payments": snap1["payments"] * 2}
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    assert len(r.json()["findings"]) == len(f1)


def test_route_needs_auth(client):
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": []})
    assert r.status_code == 401
