"""Lane L tester (eng-leak-11): coupon-leaks-v1 end to end through the real HTTP app, from the spec.

Path: fake Shopify -> POST /stores/sync -> POST /stores/snapshot -> POST /agents/coupon-leaks/detect ->
rr_report.build_report / render_markdown. Hand-built stores (test_lane_l_support), fake data only, no network.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, write_connections, \
    write_secret
from conftest import TEST_SERVICE_TOKEN
from store_connector import shopify_models as m
from store_connector.service import StoreService
from store_connector.translate import AGENT_COVERAGE
from test_lane_l_support import (FLASH_B, FLASH_D, FLASH_FIGURE, FLASH_K, FLASH_PERIOD, floor_figure,
                                 oracle_breaks, planted_nodes, single_promotion_nodes, steady_nodes)
from zbm_schema.coupons import CouponUse


@pytest.fixture(autouse=True)
def _coupon_claim_ledger(monkeypatch):
    """docs/rr/coupon-leaks.md section 6: the route reports only through the claim book; one in-memory ledger."""
    from _coupon_ledger import use_memory_claim_book
    return use_memory_claim_book(monkeypatch, api)


AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/coupon-leaks/detect"
AGENT = "coupon-leaks-v1"
TITLE = "Discount codes used far above their usual rate"
# sha256 of ORDERS_QUERY at base commit 87e98a58 (computed from `git archive 87e98a5`): the check may read no new field.
BASE_ORDERS_QUERY_SHA256 = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"


def _service(tmp_path, nodes: list, *, enabled: bool | None) -> tuple[StoreService, FakeShopify]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    fake = FakeShopify(orders=nodes)
    tok = write_secret(tmp_path, "t", TOKEN)
    kw = {} if enabled is None else {"coupon_checks_enabled": enabled}
    svc = StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
                       ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(), **kw)
    return svc, fake


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _sync_and_snapshot(client: TestClient, monkeypatch, tmp_path, nodes: list, *, enabled: bool | None) -> dict:
    svc, fake = _service(tmp_path, nodes, enabled=enabled)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    r = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    # No new scope and no new query: only the two queries the connector already sends, under read_orders alone.
    assert {b["query"] for b in fake.graphql_bodies} <= {m.PREFLIGHT_QUERY, m.ORDERS_QUERY}
    assert fake.scopes == ["read_orders"]
    return r.json()


def _scan(client: TestClient, snap: dict) -> dict:
    """Run the covered checks on the snapshot over HTTP and shape the report input as a scan does."""
    findings = []
    r = client.post("/agents/discount-misuse/detect", json={"client_id": "acme", "orders": snap["orders"]},
                    headers=AUTH)
    assert r.status_code == 200, r.text
    findings += r.json()["findings"]
    if "coupon_uses" in snap:
        r = client.post(ROUTE, json={"client_id": "acme", "as_of": snap["coverage"]["taken_at"],
                                     "coupon_uses": snap["coupon_uses"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    overlaps = {}
    if findings:
        r = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH)
        assert r.status_code == 200, r.text
        overlaps = r.json()
    return {"scan_id": "b" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def test_orders_query_is_unchanged_from_base():
    assert hashlib.sha256(m.ORDERS_QUERY.encode()).hexdigest() == BASE_ORDERS_QUERY_SHA256


def test_planted_surge_is_found_with_the_exact_floored_figure(client, monkeypatch, tmp_path):
    snap = _sync_and_snapshot(client, monkeypatch, tmp_path, planted_nodes(), enabled=True)
    cov = snap["coverage"]["coupon_uses"]
    # 10 + 35 FLASHLEAK, 3 BONUS5, 60 EVERYDAY, 30 NEWLAUNCH; the re-read order once; test/cancelled/voided left out.
    assert cov["uses"] == len(snap["coupon_uses"]) == 138
    assert cov["left_out"] == {"cancelled": 1, "duplicate_in_read": 1, "financial_status_voided": 1,
                               "test_order": 1}
    assert snap["coverage"]["agents"][AGENT]["covered"] is True

    # The spec oracle on the snapshot's own records: only FLASHLEAK breaks, and its biggest block is days 1..7.
    records = [CouponUse.model_validate(r) for r in snap["coupon_uses"]]
    hits = oracle_breaks(records, NOW)
    assert set(hits) == {"flashleak"}
    start, k, b, d = max(hits["flashleak"], key=lambda h: (k_excess(h), h[0]))
    assert (start.isoformat(), k, b, d) == (FLASH_PERIOD, FLASH_K, FLASH_B, FLASH_D)
    block = [r for r in records if r.code.lower() == "flashleak"
             and start.isoformat() <= r.placed_at.date().isoformat() <= "2026-10-23"]
    assert len(block) == FLASH_K
    sole = [r.sole_code_discount_usd for r in block if r.sole_code_discount_usd is not None]
    assert sorted(sole) == [Decimal("8.33")] + [Decimal("20.00")] * 28       # stacked, refunded, EUR: no amount
    assert floor_figure(sole, k, b, d) == FLASH_FIGURE                      # 56833 x 13/14 = 52773.5 -> 52773

    scan = _scan(client, snap)
    mine = [f for f in scan["findings"] if f["agent_id"] == AGENT]
    assert len(mine) == 1
    f = mine[0]
    assert (f["entity_type"], f["entity_id"], f["period_label"]) == ("discount_code", "FLASHLEAK", FLASH_PERIOD)
    assert f["evidence_class"] == "ESTIMATED" and f["cause_certainty"] == "uncertain"
    assert f["recoverable_value"]["amount_usd"] == str(FLASH_FIGURE)
    assert (f["recoverable_value"]["classification"], f["recoverable_value"]["confidence"]) == ("attributed", "low")
    assert f"redeemed {FLASH_K} times" in f["cause_description"]

    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert row["covered"] and row["findings"] == 1
    assert row["estimated_usd_in_window"] == str(FLASH_FIGURE) and row["observed_usd_in_window"] is None
    assert not [p for p in rep["projections"] if p["agent_id"] == AGENT]   # never projected to a year
    md = rr_report.render_markdown(rep)
    assert f"est. ${FLASH_FIGURE}" in md
    assert not [ln for ln in md.splitlines() if TITLE in ln and "a year" in ln]
    # Never summed across classes: the coupon row's estimate is its own finding's figure, nothing else.
    misuse = sum(Decimal(x["recoverable_value"]["amount_usd"]) for x in scan["findings"]
                 if x["agent_id"] == "discount-misuse-v1" and x["recoverable_value"])
    assert misuse > 0 and Decimal(row["estimated_usd_in_window"]) == FLASH_FIGURE


def k_excess(hit: tuple) -> object:
    """Uses above the expected count for one oracle hit (start, k, b, d), as an exact fraction."""
    from fractions import Fraction
    _, k, b, d = hit
    return Fraction(k) - Fraction(b * 7, d)


@pytest.mark.parametrize("nodes", [steady_nodes, single_promotion_nodes], ids=["steady", "single_promotion"])
def test_normal_stores_give_zero_coupon_findings(client, monkeypatch, tmp_path, nodes):
    snap = _sync_and_snapshot(client, monkeypatch, tmp_path, nodes(), enabled=True)
    assert snap["coupon_uses"] and snap["coverage"]["agents"][AGENT]["covered"] is True
    assert oracle_breaks([CouponUse.model_validate(r) for r in snap["coupon_uses"]], NOW) == {}
    scan = _scan(client, snap)
    assert [f for f in scan["findings"] if f["agent_id"] == AGENT] == []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert f"| {TITLE} | yes | 0 |" in md


def test_switch_off_changes_nothing(client, monkeypatch, tmp_path):
    default = _sync_and_snapshot(client, monkeypatch, tmp_path / "a", planted_nodes(), enabled=None)
    raw_default = api.STORE.snapshot("acme")
    off = _sync_and_snapshot(client, monkeypatch, tmp_path / "b", planted_nodes(), enabled=False)
    raw_off = api.STORE.snapshot("acme")
    assert raw_default == raw_off and default == off
    assert set(off) == {"client_id", "snapshot_id", "data_source", "orders", "coverage"}
    assert "coupon_uses" not in off["coverage"] and set(off["coverage"]["agents"]) == set(AGENT_COVERAGE)
    # The snapshot id is computed exactly as at the base commit: sha256 of client, orders and coverage.
    canon = json.dumps({"client_id": "acme", "orders": off["orders"], "coverage": off["coverage"]},
                       sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    assert off["snapshot_id"] == "snap-" + hashlib.sha256(canon).hexdigest()[:24]
    # On, the orders and every pre-existing coverage field are the same; only the coupon parts are added.
    on = _sync_and_snapshot(client, monkeypatch, tmp_path / "c", planted_nodes(), enabled=True)
    assert on["orders"] == off["orders"]
    stripped = {k: v for k, v in on["coverage"].items() if k != "coupon_uses"}
    stripped["agents"] = {k: v for k, v in stripped["agents"].items() if k != AGENT}
    assert stripped == off["coverage"]
    # And the report from a switch-off scan carries no coupon row at all.
    md = rr_report.render_markdown(rr_report.build_report(_scan(client, off)))
    assert TITLE not in md
