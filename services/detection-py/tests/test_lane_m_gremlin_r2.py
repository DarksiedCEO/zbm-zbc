"""Lane M, AEGIS fix round 2: one deterministic test per rt-gremlin round-2 probe on 6962683 (casey_fold,
spread_tolerance, host_zone, cfg_sentinel, numeric_instants). Fake orders only, no network."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, order,
                          write_connections, write_secret)
from agents import revenue_anomalies as ra
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService
from zbm_schema.revenue import RevenueOrder, resolve_timezone

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/revenue-anomalies/detect"
CASEY = ZoneInfo("Antarctica/Casey")


@pytest.fixture
def client():
    return TestClient(api.app)


def _rec(n: int, placed: datetime, gross: str = "40.00") -> dict:
    return {"order_id": f"o{n}", "placed_at": placed.astimezone(timezone.utc).isoformat(), "status": "counted",
            "merchandise_gross_usd": gross, "discounts_usd": "0.00"}


# ---- casey_fold -------------------------------------------------------------------------------------------------

def _casey_records() -> list[dict]:
    """10 orders every local evening 2010-02-01 .. 03-03 at 23:xx (+11), and 2010-03-04's in the resumed hour (+08)."""
    recs, n = [], 0
    for i in range(31):
        day = datetime(2010, 2, 1) + timedelta(days=i)
        for j in range(10):
            n += 1
            recs.append(_rec(n, day.replace(hour=23, minute=j * 4, tzinfo=CASEY)))
    for j in range(10):
        n += 1
        recs.append(_rec(n, datetime(2010, 3, 4, 15, j * 4, tzinfo=timezone.utc)))
    return recs


def test_a_day_that_resumes_after_a_backward_transition_ends_when_it_is_over():
    # Casey went from +11 back to +08 at 2010-03-04T15:00Z: local 2010-03-04 resumed 15:00Z-16:00Z
    assert ra._day_end(date(2010, 3, 4), CASEY) == datetime(2010, 3, 4, 16, tzinfo=timezone.utc)
    assert ra._day_start(date(2010, 3, 5), CASEY) == datetime(2010, 3, 4, 13, tzinfo=timezone.utc)
    # a skipped next date: Apia's 2011-12-29 ends at the transition
    assert ra._day_end(date(2011, 12, 29), ZoneInfo("Pacific/Apia")) == datetime(2011, 12, 30, 10, tzinfo=timezone.utc)
    assert ra._day_end(date(2026, 3, 1), timezone.utc) == datetime(2026, 3, 2, tzinfo=timezone.utc)


def test_an_unfinished_day_is_not_judged(client):
    recs = _casey_records()
    orders = [RevenueOrder.model_validate(r) for r in recs]
    cf = datetime(2010, 2, 1, tzinfo=CASEY)
    early = ra.build_days(orders, as_of=datetime(2010, 3, 4, 14, 30, tzinfo=timezone.utc), complete_from=cf, tz=CASEY)
    assert date(2010, 3, 4) not in {d.day for d in early}
    later = ra.build_days(orders, as_of=datetime(2010, 3, 4, 17, tzinfo=timezone.utc), complete_from=cf, tz=CASEY)
    assert {d.day: d.orders for d in later}[date(2010, 3, 4)] == 10
    for as_of in ("2010-03-04T14:30:00Z", "2010-03-04T17:00:00Z"):
        r = client.post(ROUTE, headers=AUTH, json={"client_id": "acme", "as_of": as_of,
                                                    "complete_from": cf.astimezone(timezone.utc).isoformat(),
                                                    "store_timezone": "Antarctica/Casey", "revenue_orders": recs})
        assert r.status_code == 200 and r.json()["findings"] == [], (as_of, r.text[:300])


# ---- spread_tolerance -------------------------------------------------------------------------------------------

def test_a_baseline_that_varied_by_cents_is_never_called_flat(client):
    first, recs, n = date(2026, 9, 1), [], 0
    big = Decimal("10000000000.00")
    for i in range(30):
        d = first + timedelta(days=i)
        for j in range(1 if i == 29 else 10):
            n += 1
            g = big + Decimal(i % 7) / 100 if j == 0 else big
            recs.append(_rec(n, datetime(d.year, d.month, d.day, 10 + j, tzinfo=timezone.utc), f"{g:.2f}"))
    r = client.post(ROUTE, headers=AUTH, json={"client_id": "acme", "as_of": "2026-10-01T00:00:00Z",
                                                "complete_from": "2026-09-01T00:00:00Z", "store_timezone": "UTC",
                                                "revenue_orders": recs})
    assert r.status_code == 200, r.text[:300]
    net = [f["cause_description"] for f in r.json()["findings"] if f["entity_id"] == "store-daily-net-sales"]
    assert net and "did not vary" not in net[0] and "varied by less than a robust log-scale spread of 1e-12" in net[0]
    base = ra._baseline([Decimal("1e11"), Decimal("100000000000.01")] * 14, log=True)
    assert base.spread == 0 and base.varied
    assert not ra._baseline([Decimal("5")] * 14, log=True).varied


# ---- host_zone / cfg_sentinel -----------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["localtime", "posixrules", "Factory", "right/UTC", "posix/UTC",
                                  "posix/America/New_York", "leapseconds"])
def test_tz_database_files_that_are_not_iana_zones_are_refused(client, name):
    assert resolve_timezone(name) is None
    r = client.post(ROUTE, headers=AUTH, json={"client_id": "acme", "as_of": "2026-10-01T00:00:00Z",
                                                "complete_from": "2026-09-01T00:00:00Z", "store_timezone": name,
                                                "revenue_orders": []})
    assert r.status_code == 422, r.text[:300]


@pytest.mark.parametrize("name", ["UTC", "America/Los_Angeles", "Etc/GMT-14", "EST5EDT", "Antarctica/Casey"])
def test_real_iana_zones_still_resolve(name):
    assert resolve_timezone(name) is not None


@pytest.mark.parametrize("name", ["localtime", "posixrules", "Factory", "right/UTC"])
def test_a_registered_non_zone_is_not_covered(tmp_path, name):
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    c["store_timezone"] = name
    nodes = [order(i + 1, created=NOW - timedelta(hours=3 * i + 1)) for i in range(300)]
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       transport=FakeShopify(orders=nodes).transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
                       revenue_anomaly_checks_enabled=True)
    svc.sync("acme")
    cov = json.loads(svc.snapshot("acme"))["coverage"]
    assert cov["agents"][ra.AGENT_ID]["covered"] is False
    assert cov["revenue"]["reason_not_judged"] == "timezone_unresolved"


# ---- numeric_instants -------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("field", "value"), [
    ("as_of", 1765238400), ("as_of", "1765238400"), ("as_of", 1765238400.5), ("as_of", " 2025-12-09T00:00:00Z"),
    ("as_of", "2025-12-09"), ("complete_from", 1764547200000), ("complete_from", True), ("placed_at", 1764590400),
    ("placed_at", "1764590400"),
])
def test_instants_must_be_iso_text(client, field, value):
    rec = {"order_id": "o1", "placed_at": "2025-12-02T10:00:00Z", "status": "counted",
           "merchandise_gross_usd": "5.00", "discounts_usd": "0.00"}
    body = {"client_id": "acme", "as_of": "2025-12-09T00:00:00Z", "complete_from": "2025-12-01T00:00:00Z",
            "store_timezone": "UTC", "revenue_orders": [rec]}
    if field == "placed_at":
        rec["placed_at"] = value
    else:
        body[field] = value
    r = client.post(ROUTE, headers=AUTH, json=body)
    assert r.status_code == 422, r.text[:300]


def test_iso_text_forms_are_accepted(client):
    for as_of in ("2025-12-09T00:00:00Z", "2025-12-09T00:00:00+00:00", "2025-12-08T16:00:00.123456-08:00"):
        r = client.post(ROUTE, headers=AUTH, json={"client_id": "acme", "as_of": as_of,
                                                    "complete_from": "2025-12-01T00:00:00Z", "store_timezone": "UTC",
                                                    "revenue_orders": []})
        assert r.status_code == 200, (as_of, r.text[:300])
    # Python callers (the store connector) still build records from datetimes
    assert RevenueOrder(order_id="o1", placed_at=datetime(2025, 12, 2, tzinfo=timezone.utc), status="counted")
