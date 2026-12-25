"""Lane M, AEGIS fix round 1: one deterministic test per rt-gremlin probe on 532ecb3 (flat_store_500, flat_z_text,
year1_500, sync_probe, cfg_tz_probe, report_figure, apia_skipped_day, misspelled_tz_key, neg_zero_discount,
off_bytes status keys) plus the route's fail-closed guard. Fake orders only, no network."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, TOKEN_B, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, order,
                          write_connections, write_secret)
from agents import revenue_anomalies as ra
from conftest import TEST_SERVICE_TOKEN
from store_connector import revenue as store_revenue
from store_connector import shopify_models as m
from store_connector.revenue import translate_revenue
from store_connector.service import StoreService
from zbm_schema import compute_finding_id
from zbm_schema.revenue import RevenueOrder

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/revenue-anomalies/detect"
# main's StoreService.status keys for a connected client (87e98a58)
MAIN_STATUS_KEYS = {"client_id", "data_source", "kill_switch", "connected", "reason", "shop", "credential_kind",
                    "budget", "snapshot_id", "snapshot_taken_at"}


def _flat_body(slow_day_orders: int, normal_orders: int = 10) -> dict:
    """30 UTC days of ``normal_orders`` x $50.00, the last day with ``slow_day_orders``: a perfectly flat baseline."""
    first, recs, n = date(2026, 9, 1), [], 0
    for i in range(30):
        d = first + timedelta(days=i)
        for j in range(slow_day_orders if i == 29 else normal_orders):
            n += 1
            recs.append({"order_id": f"ord-{n}", "placed_at": f"{d.isoformat()}T{10 + j:02d}:00:00Z",
                         "status": "counted", "merchandise_gross_usd": "50.00", "discounts_usd": "0.00"})
    return {"client_id": "acme", "as_of": "2026-10-01T00:00:00Z", "complete_from": "2026-09-01T00:00:00Z",
            "store_timezone": "UTC", "revenue_orders": recs}


@pytest.fixture
def client():
    return TestClient(api.app)


# ---- flat_store_500 / flat_z_text -------------------------------------------------------------------------------

def test_equal_baseline_has_exactly_zero_spread_on_the_log_scale():
    with localcontext() as ctx:
        ctx.prec = 50
        for v in ("500.00", "300.00", "6", "0.01", "999999999999999.99"):
            base = ra._baseline([Decimal(v)] * 28, log=True)
            assert base.spread == 0 and base.median == Decimal(v)
        # a spread that is only rounding residue is zero too
        assert ra._baseline([Decimal("50"), Decimal("50"), Decimal("50.0")], log=True).spread == 0


def test_flat_store_with_one_slow_day_is_200_and_says_the_baseline_did_not_vary(client):
    r = client.post(ROUTE, json=_flat_body(1), headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    by = {f["methodology_id"]: f["cause_description"] for f in r.json()["findings"]}
    assert {"ra_orders_drop", "ra_net_sales_drop"} <= set(by)
    for text in (by["ra_orders_drop"], by["ra_net_sales_drop"]):
        assert "the baseline days did not vary" in text and "robust z-score" not in text


def test_flat_store_net_sales_and_orders_tell_one_story(client):
    r = client.post(ROUTE, json=_flat_body(2, normal_orders=6), headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    by = {f["methodology_id"]: f["cause_description"] for f in r.json()["findings"]}
    assert "did not vary" in by["ra_orders_drop"] and "did not vary" in by["ra_net_sales_drop"]


def test_an_agent_exception_that_is_not_a_value_error_is_a_closed_503_never_a_500(client, monkeypatch):
    def broken(*_a, **_k):
        raise ArithmeticError("internal detail that must not reach the caller")

    monkeypatch.setattr(api.revenue_anomalies, "detect", broken)
    r = TestClient(api.app, raise_server_exceptions=False).post(ROUTE, json=_flat_body(1), headers=AUTH)
    assert r.status_code == 503, r.text[:300]
    detail = r.json()["detail"]
    assert detail and all(d["type"] == "agent_internal_error" for d in detail)
    assert "internal detail" not in r.text and "ArithmeticError" in detail[0]["msg"]


# ---- year1_500 --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("as_of", "cfrom", "tz"), [
    ("0001-01-01T00:00:00Z", "0001-01-01T00:00:00Z", "UTC"),
    ("0001-01-05T00:00:00Z", "0001-01-01T00:00:00Z", "America/Los_Angeles"),
    ("1970-01-20T00:00:00Z", "1969-12-31T23:59:59Z", "UTC"),
])
def test_instants_before_1970_are_422(client, as_of, cfrom, tz):
    rec = [{"order_id": "a1", "placed_at": "0001-01-02T00:00:00Z", "status": "counted",
            "merchandise_gross_usd": "5.00", "discounts_usd": "0.00"}]
    r = TestClient(api.app, raise_server_exceptions=False).post(ROUTE, headers=AUTH, json={
        "client_id": "acme", "as_of": as_of, "complete_from": cfrom, "store_timezone": tz, "revenue_orders": rec})
    assert r.status_code == 422, r.text[:300]


def test_the_agent_refuses_instants_before_1970_with_a_value_error():
    early = datetime(1, 1, 1, tzinfo=timezone.utc)
    for kwargs in ({"as_of": early, "complete_from": early},
                   {"as_of": datetime(1970, 2, 1, tzinfo=timezone.utc), "complete_from": early}):
        with pytest.raises(ValueError, match="before 1970"):
            ra.detect([], client_id="acme", store_timezone="America/Los_Angeles", **kwargs)
        with pytest.raises(ValueError, match="before 1970"):
            ra.judgement_facts([], store_timezone="America/Los_Angeles", **kwargs)


# ---- sync_probe -------------------------------------------------------------------------------------------------

def _svc(tmp_path, nodes: list, *, enabled: bool, tz: str | None = None, max_orders: int = 3) -> StoreService:
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN), max_orders=max_orders)
    if tz is not None:
        c["store_timezone"] = tz
    return StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                        transport=FakeShopify(orders=nodes, any_age=True).transport, monotonic=Clock().monotonic,
                        sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
                        revenue_anomaly_checks_enabled=enabled)


def _nodes(oldest: datetime) -> list:
    nodes = [order(i + 1, created=NOW - timedelta(hours=i + 1)) for i in range(2)]
    nodes.append(order(3, created=oldest))
    return nodes + [order(10 + i, created=NOW - timedelta(hours=50 + i)) for i in range(3)]


@pytest.mark.parametrize(("oldest", "tz"), [(datetime(2020, 1, 1, tzinfo=timezone.utc), None),
                                            (datetime(1, 1, 1, tzinfo=timezone.utc), "America/Los_Angeles")])
def test_an_order_outside_the_window_never_fails_the_sync_with_the_switch_on(tmp_path, monkeypatch, oldest, tz):
    sub_on, sub_off = tmp_path / "on", tmp_path / "off"
    sub_on.mkdir()
    sub_off.mkdir()
    on = _svc(sub_on, _nodes(oldest), enabled=True, tz=tz)
    monkeypatch.setattr(api, "STORE", on)
    r = TestClient(api.app).post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    snap = json.loads(on.snapshot("acme"))
    # the read's complete-from never precedes the requested window start
    assert snap["coverage"]["revenue"]["complete_from"] == snap["coverage"]["window"]["requested_start"]
    off = _svc(sub_off, _nodes(oldest), enabled=False, tz=tz)
    off.sync("acme")
    assert snap["orders"] == json.loads(off.snapshot("acme"))["orders"]


def test_a_failure_building_revenue_records_marks_only_that_check_not_covered(tmp_path, monkeypatch):
    def broken(_nodes):
        raise OverflowError("date value out of range")

    monkeypatch.setattr(store_revenue, "translate_revenue", broken)
    import store_connector.service as service_module
    monkeypatch.setattr(service_module, "translate_revenue", broken)
    sub_on, sub_off = tmp_path / "on", tmp_path / "off"
    sub_on.mkdir()
    sub_off.mkdir()
    on = _svc(sub_on, _nodes(NOW - timedelta(hours=3)), enabled=True)
    out = on.sync("acme")
    snap = json.loads(on.snapshot("acme"))
    assert snap["coverage"]["agents"][ra.AGENT_ID]["covered"] is False
    assert snap["coverage"]["revenue"]["reason_not_judged"] == "revenue_records_unusable"
    assert snap["coverage"]["revenue"]["error"] == "OverflowError" and snap["revenue_orders"] == []
    assert "date value out of range" not in json.dumps(snap)
    off = _svc(sub_off, _nodes(NOW - timedelta(hours=3)), enabled=False)
    off_out = off.sync("acme")
    off_snap = json.loads(off.snapshot("acme"))
    assert snap["orders"] == off_snap["orders"] and out["orders_analysed"] == off_out["orders_analysed"]
    assert {k: v for k, v in snap["coverage"]["agents"].items() if k != ra.AGENT_ID} == off_snap["coverage"]["agents"]


# ---- cfg_tz_probe -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", ["America/Los Angeles", "UTC+05:30", " America/Los_Angeles", "a" * 65, "../x", 42])
@pytest.mark.parametrize("enabled", [False, True])
def test_one_clients_malformed_time_zone_never_breaks_another_client(tmp_path, bad, enabled):
    a = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    b = conn("beta", "beta-store", write_secret(tmp_path, "u", TOKEN_B))
    b["store_timezone"] = bad
    fake = FakeShopify(shops={"acme-store": [order(1)], "beta-store": [order(2)]},
                       tokens={"acme-store": TOKEN, "beta-store": TOKEN_B})
    svc = StoreService(connections_file=write_connections(tmp_path, [a, b]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), revenue_anomaly_checks_enabled=enabled)
    svc.sync("acme")
    svc.sync("beta")
    beta = json.loads(svc.snapshot("beta"))["coverage"]
    if enabled:
        assert beta["agents"][ra.AGENT_ID]["covered"] is False
        assert beta["revenue"]["reason_not_judged"] == "timezone_malformed"
        assert "well-formed" in beta["agents"][ra.AGENT_ID]["why"]
    else:
        assert "revenue" not in beta


# ---- report_figure ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("evidence", "figure"), [
    ("OBSERVED", {"amount_usd": "4321.09", "classification": "fact", "confidence": "high"}),
    ("ESTIMATED", {"amount_usd": "10.00", "classification": "estimate", "confidence": "low"}),
])
def test_report_refuses_a_dollar_figure_on_a_revenue_anomaly_finding(evidence, figure):
    fid = compute_finding_id("acme", ra.AGENT_ID, "platform", "store-daily-net-sales", "2026-10-10")
    finding = {"finding_id": fid, "client_id": "acme", "agent_id": ra.AGENT_ID, "entity_type": "platform",
               "entity_id": "store-daily-net-sales", "period_label": "2026-10-10", "evidence_class": evidence,
               "recoverable_value": figure, "cause_description": "Net merchandise sales fell.", "methodology": "RA-1"}
    scan = {"client_id": "acme", "scan_id": "scan-1", "data_source": "shopify:acme-store",
            "as_of": "2026-10-24T12:00:00+00:00", "findings": [finding], "overlapping_claims": {},
            "non_live_data_source": False, "ledger_verify": {"valid": True}, "store_snapshot_id": "snap-x",
            "store_coverage": {"shop": "acme-store", "api_version": "2025-10", "taken_at": "2026-10-24T12:00:00+00:00",
                               "window": {"requested_start": "2026-08-25T12:00:00+00:00", "lookback_days": 60,
                                          "truncated_by": None},
                               "counts": {}, "agents": {ra.AGENT_ID: {"covered": True, "why": "x"}}}}
    with pytest.raises(rr_report.ReportInputError, match="revenue-anomaly"):
        rr_report.build_report(scan)


# ---- apia_skipped_day -------------------------------------------------------------------------------------------

def test_a_calendar_date_the_zone_skipped_is_no_store_day(client):
    tz = ZoneInfo("Pacific/Apia")
    start = datetime(2011, 12, 1, tzinfo=tz)
    days = [date(2011, 12, 1) + timedelta(days=i) for i in range(40)]
    days = [d for d in days if d != date(2011, 12, 30)]       # Samoa went from Dec 29 straight to Dec 31
    recs = [{"order_id": f"ord-{d.isoformat()}-{j}",
             "placed_at": datetime(d.year, d.month, d.day, 8 + j, tzinfo=tz).isoformat(), "status": "counted",
             "merchandise_gross_usd": "40.00", "discounts_usd": "0.00"} for d in days for j in range(12)]
    as_of = datetime(2012, 1, 10, tzinfo=tz)
    built = ra.build_days([RevenueOrder.model_validate(r) for r in recs], as_of=as_of, complete_from=start, tz=tz)
    assert date(2011, 12, 30) not in {b.day for b in built} and date(2011, 12, 31) in {b.day for b in built}
    assert all(b.orders == 12 for b in built)
    r = client.post(ROUTE, headers=AUTH, json={"client_id": "acme", "as_of": as_of.isoformat(),
                                                "complete_from": start.isoformat(), "store_timezone": "Pacific/Apia",
                                                "revenue_orders": recs})
    assert r.status_code == 200 and r.json()["findings"] == [], r.text[:300]


def test_a_daylight_saving_gap_at_midnight_keeps_the_day():
    # America/Sao_Paulo began DST at 00:00 on 2018-11-04 (midnight did not happen; the day did)
    tz = ZoneInfo("America/Sao_Paulo")
    assert ra._is_store_day(date(2018, 11, 4), tz)
    assert not ra._is_store_day(date(2011, 12, 30), ZoneInfo("Pacific/Apia"))


# ---- misspelled_tz_key ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["storeTimezone", "store_time_zone", "timezone"])
def test_an_unknown_request_key_is_422_never_judged_in_utc(client, key):
    body = _flat_body(1)
    body.pop("store_timezone")
    body[key] = "America/Los_Angeles"
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 422, r.text[:300]
    assert key in r.text


# ---- neg_zero_discount ------------------------------------------------------------------------------------------

def test_a_negative_zero_amount_is_zero_and_the_order_is_counted():
    nodes = [m.OrderNode.model_validate_json(json.dumps(order(i, total_discounts="-0.00"))) for i in range(1, 6)]
    recs, counts = translate_revenue(nodes)
    assert counts["left_out"] == {} and len(recs) == 5
    assert all(r.discounts_usd == Decimal("0.00") and not r.discounts_usd.is_signed() for r in recs)
    assert all(json.loads(r.model_dump_json())["discounts_usd"] == "0.00" for r in recs)


# ---- off_bytes (status keys) ------------------------------------------------------------------------------------

def test_status_keys_equal_mains_with_the_switch_off_and_name_the_switch_when_on(tmp_path):
    sub_on, sub_off = tmp_path / "on", tmp_path / "off"
    sub_on.mkdir()
    sub_off.mkdir()
    off = _svc(sub_off, _nodes(NOW - timedelta(hours=3)), enabled=False)
    assert set(off.status("acme")) == MAIN_STATUS_KEYS
    on = _svc(sub_on, _nodes(NOW - timedelta(hours=3)), enabled=True)
    st = on.status("acme")
    assert set(st) == MAIN_STATUS_KEYS | {"revenue_anomaly_checks"} and st["revenue_anomaly_checks"] is True
