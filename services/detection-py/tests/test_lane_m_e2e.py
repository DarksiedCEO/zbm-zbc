"""Lane M tester (eng-leak-8): revenue / AOV anomaly alerts, end to end through the real HTTP app.

Written from the lane spec, not from the builder's tests: deterministic, explainable rules over order fields the
connector already fetches; a default-OFF switch; store-time-zone days; an anomaly is not a proven loss, so any dollar
figure sits in its evidence class and is never summed across classes. Path exercised every time:
fake Shopify -> POST /stores/sync -> POST /stores/snapshot -> POST /agents/revenue-anomalies/detect -> rr_report.

Fake data only: example shops, fake tokens, no network.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, money, order,
                          write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/revenue-anomalies/detect"
AGENT = "revenue-anomalies-v1"
LA = "America/Los_Angeles"
# Default 60-day lookback ending at NOW (2026-10-24 12:00 UTC = 05:00 in Los Angeles): complete LA days are
# 2026-08-26 .. 2026-10-23.
LA_FIRST = date(2026, 8, 26)
LA_LAST = date(2026, 10, 23)
CYCLE = (10, 9, 11, 10, 12, 8, 10)          # a store with ordinary day-to-day wobble
PRICES = ("45.00", "50.00", "55.00")


class Plan:
    """A store plan: for each local day, a list of orders (price, discount, status, currency, local hour/minute)."""

    def __init__(self, tz: str = LA):
        self.tz = ZoneInfo(tz)
        self.nodes: list[dict] = []
        self.n = 0
        self.base_pct = 0

    def add(self, day: date, *, price: str = "50.00", disc: str = "0.00", status: str = "PAID",
            currency: str = "USD", hour: int = 12, minute: int = 0, cancelled: bool = False,
            qty: int = 1, line_currency: str | None = None, edited: bool = False) -> None:
        self.n += 1
        placed = datetime(day.year, day.month, day.day, hour, minute, tzinfo=self.tz).astimezone(timezone.utc)
        line = {"sku": "SKU-T", "quantity": qty,
                "originalUnitPriceSet": money(price, line_currency or currency)}
        node = order(self.n, lines=[line], created=placed, status=status, cancelled=cancelled,
                     total_discounts=disc, edited=edited, extra={"currencyCode": currency})
        node["totalDiscountsSet"] = money(disc, currency)
        node["totalRefundedSet"] = money("0.00", currency)
        self.nodes.append(node)

    def steady(self, first: date, last: date, *, skip: tuple = (), counts: dict | None = None,
               disc_pct: dict | None = None, price_of: dict | None = None, status: str = "PAID") -> None:
        """Every local day first..last: CYCLE orders (or ``counts[day]``) spread over the day, prices from PRICES."""
        d, i = first, 0
        while d <= last:
            if d not in skip:
                c = (counts or {}).get(d, CYCLE[i % 7])
                for j in range(c):
                    price = (price_of or {}).get(d, PRICES[(i + j) % 3])
                    pct = (disc_pct or {}).get(d, self.base_pct)
                    disc = f"{float(price) * pct / 100:.2f}"
                    self.add(d, price=price, disc=disc, status=status, hour=7 + (j * 13) // max(c, 1), minute=j % 60)
            d += timedelta(days=1)
            i += 1


def make_service(tmp_path, nodes: list, *, enabled: bool | None, tz: str | None = LA, now: datetime = NOW,
                 lookback: int | None = None) -> StoreService:
    c = conn("acme", "acme-store", write_secret(tmp_path, "tok", TOKEN))
    if tz is not None:
        c["store_timezone"] = tz
    if lookback is not None:
        c["budget"] = {"lookback_days": lookback}
    fake = FakeShopify(shops={"acme-store": nodes}, tokens={"acme-store": TOKEN}, scopes=("read_orders",
                                                                                          "read_all_orders"))
    kwargs = {} if enabled is None else {"revenue_anomaly_checks_enabled": enabled}
    return StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                        transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                        now=lambda: now, compliance=AllowCompliance(), **kwargs)


@pytest.fixture
def client():
    return TestClient(api.app)


def sync_and_snapshot(client: TestClient, monkeypatch, svc: StoreService) -> dict:
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    r = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def detect_body(snap: dict, **override) -> dict:
    cov = snap["coverage"]
    body = {"client_id": snap["client_id"], "as_of": cov["taken_at"],
            "complete_from": cov["revenue"]["complete_from"], "store_timezone": cov["revenue"]["store_timezone"],
            "revenue_orders": snap["revenue_orders"]}
    body.update(override)
    return body


def detect(client: TestClient, snap: dict, **override) -> list[dict]:
    r = client.post(ROUTE, json=detect_body(snap, **override), headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["findings"]


def scan_dict(snap: dict, findings: list[dict]) -> dict:
    cov = snap["coverage"]
    return {"scan_id": "1" * 32, "client_id": snap["client_id"], "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": cov["taken_at"], "findings": findings,
            "overlapping_claims": {}, "agents_run": list(cov["agents"]), "non_live_data_source": False,
            "ledger_entries_written": len(findings), "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_append_retries": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": cov}


def keyset(findings: list[dict]) -> set[tuple[str, str]]:
    return {(f["methodology_id"], f["period_label"]) for f in findings}


def strip_time(findings: list[dict]) -> list[dict]:
    return sorted(({k: v for k, v in f.items() if k != "detected_at"} for f in findings),
                  key=lambda f: f["finding_id"])


# ---- planted anomalies -------------------------------------------------------------------------------------------

ZERO_DAY = date(2026, 10, 7)        # a Wednesday; every Wednesday before it had orders
DROP_DAY = date(2026, 10, 12)       # 2 orders instead of ~10
DISC_DAY = date(2026, 10, 16)       # 25% off every order vs 5% normally: share +20 points, net and AOV -21%
BASE_PCT = 5                        # the planted store always gives 5% (a store that never discounts: see LM-1)
AOV_DAY = date(2026, 10, 20)        # every basket $80 instead of ~$50: AOV +60%


def planted_plan() -> Plan:
    p = Plan()
    p.base_pct = BASE_PCT
    p.steady(LA_FIRST, LA_LAST, skip=(ZERO_DAY,), counts={DROP_DAY: 2}, disc_pct={DISC_DAY: 25},
             price_of={AOV_DAY: "80.00"})
    return p


def test_planted_anomalies_are_found_with_evidence_through_http(client, tmp_path, monkeypatch):
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, planted_plan().nodes, enabled=True))
    assert snap["coverage"]["agents"][AGENT]["covered"] is True
    assert snap["coverage"]["revenue"]["store_timezone"] == LA
    findings = detect(client, snap)
    got = keyset(findings)
    assert ("ra_zero_orders", "2026-10-07") in got
    assert ("ra_orders_drop", "2026-10-12") in got
    assert ("ra_net_sales_drop", "2026-10-12") in got
    assert ("ra_discount_share", "2026-10-16") in got
    assert ("ra_aov_shift", "2026-10-20") in got
    # nothing fires on a day that was not planted
    assert {p for _, p in got} <= {"2026-10-07", "2026-10-12", "2026-10-16", "2026-10-20"}, got
    for f in findings:
        assert f["agent_id"] == AGENT and f["client_id"] == "acme"
        assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
        assert f["cause_certainty"] == "uncertain"
        assert "$" not in f["cause_description"]
        assert f["period_label"] in f["cause_description"]          # the evidence names its day
        assert LA in f["cause_description"]                         # and the time zone the day is in
    drop = next(f for f in findings if f["methodology_id"] == "ra_orders_drop")
    assert "2 counted orders" in drop["cause_description"]


def test_planted_report_has_no_dollar_figure_projection_or_cross_class_sum(client, tmp_path, monkeypatch):
    """Revenue findings next to discount-misuse ESTIMATED findings: the two classes are never added, the anomaly row
    carries no figure, and no anomaly projection exists."""
    p = planted_plan()
    for k in range(3):                                   # three stacked-code orders: ESTIMATED discount findings
        p.n += 1
        node = order(p.n, codes=[code_app("SAVE10", pct=10.0), code_app("TAKE5", amount="5.00")],
                     created=datetime(2026, 10, 1 + k, 18, tzinfo=timezone.utc))
        p.nodes.append(node)
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    findings = detect(client, snap)
    for path in ("/agents/discount-misuse/detect",):
        r = client.post(path, json={"client_id": "acme", "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    rep = rr_report.build_report(scan_dict(snap, findings))
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert row["covered"] and row["findings"] >= 5
    assert row["observed_usd_in_window"] is None and row["estimated_usd_in_window"] is None
    assert row["modeled_usd_in_window"] is None and row["findings_without_figure"] == row["findings"]
    assert all(pr["agent_id"] != AGENT for pr in rep["projections"])
    disc = next(a for a in rep["agents"] if a["agent_id"] == "discount-misuse-v1")
    assert disc["estimated_usd_in_window"] == "15.00"
    assert rep["evidence_counts"]["UNKNOWN"] == row["findings"]
    md = rr_report.render_markdown(rep)
    sections = md.split("### ")
    for s in sections:
        if s.startswith("Revenue and order-volume anomalies"):
            assert "$" not in s and "no dollar figure" in s and "quotable" not in s
    assert "grand total" not in md.lower().replace("no grand total", "")


def test_steady_store_gives_zero_findings_through_http(client, tmp_path, monkeypatch):
    p = Plan()
    p.steady(LA_FIRST - timedelta(days=1), LA_LAST + timedelta(days=1))
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    assert len(snap["revenue_orders"]) > 500
    assert detect(client, snap) == []
    rep = rr_report.build_report(scan_dict(snap, []))
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert row["covered"] and row["findings"] == 0


def test_switch_off_changes_nothing(client, tmp_path, monkeypatch):
    """Off (the default): the snapshot is byte-identical to a service built without the switch, carries no revenue
    records and no revenue coverage, and the report has no anomaly row."""
    nodes = planted_plan().nodes
    default = make_service(tmp_path, nodes, enabled=None)
    snap_default = sync_and_snapshot(client, monkeypatch, default)
    raw_default = default.snapshot("acme")
    explicit_off = make_service(tmp_path, nodes, enabled=False)
    sync_and_snapshot(client, monkeypatch, explicit_off)
    assert explicit_off.snapshot("acme") == raw_default
    assert "revenue_orders" not in snap_default and "revenue" not in snap_default["coverage"]
    assert AGENT not in snap_default["coverage"]["agents"]
    rep = rr_report.build_report(scan_dict(snap_default, []))
    assert all(a["agent_id"] != AGENT for a in rep["agents"]) and rep["revenue_counts"] is None
    assert "revenue-anomaly" not in rr_report.render_markdown(rep)
    # the environment switch: anything but exactly "1" is off
    for value in ("", "0", "true", "yes", "on", " 2", "1 1"):
        svc = StoreService.from_env({"RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED": value})
        assert svc._revenue_enabled is False, value
    assert StoreService.from_env({})._revenue_enabled is False


def test_switch_on_leaves_the_existing_agents_input_unchanged(client, tmp_path, monkeypatch):
    nodes = planted_plan().nodes
    off = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, nodes, enabled=False))
    on = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, nodes, enabled=True))
    assert on["orders"] == off["orders"]
    assert on["coverage"]["counts"] == off["coverage"]["counts"]
    for a, v in off["coverage"]["agents"].items():
        assert on["coverage"]["agents"][a] == v


def test_detection_is_idempotent_and_order_independent_through_http(client, tmp_path, monkeypatch):
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, planted_plan().nodes, enabled=True))
    first = strip_time(detect(client, snap))
    assert first and strip_time(detect(client, snap)) == first
    rev = list(reversed(snap["revenue_orders"]))
    assert strip_time(detect(client, snap, revenue_orders=rev)) == first
    shuffled = snap["revenue_orders"][1::2] + snap["revenue_orders"][0::2]
    assert strip_time(detect(client, snap, revenue_orders=shuffled)) == first
    # the same store read again (a fresh sync of the same data) is the same snapshot
    snap2 = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, planted_plan().nodes, enabled=True))
    assert snap2["snapshot_id"] == snap["snapshot_id"]
    # shuffling the store's own answer order changes nothing either
    nodes = planted_plan().nodes
    nodes = nodes[::3] + nodes[1::3] + nodes[2::3]
    snap3 = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, nodes, enabled=True))
    assert strip_time(detect(client, snap3)) == first


def test_store_timezone_decides_days_end_to_end(client, tmp_path, monkeypatch):
    """The same orders judged in UTC put the LA evening orders on the next day: the planted empty LA day is not
    empty in UTC. Registering the zone is what finds it."""
    snap_la = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, planted_plan().nodes, enabled=True))
    snap_utc = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, planted_plan().nodes, enabled=True,
                                                                   tz=None))
    assert snap_utc["coverage"]["revenue"]["store_timezone"] == "UTC"
    assert snap_utc["coverage"]["revenue"]["timezone_source"] == "default_utc"
    la = keyset(detect(client, snap_la))
    utc = keyset(detect(client, snap_utc))
    assert ("ra_zero_orders", "2026-10-07") in la
    assert ("ra_zero_orders", "2026-10-07") not in utc
    assert la != utc


def test_detect_route_needs_auth(client, tmp_path, monkeypatch):
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, planted_plan().nodes, enabled=True))
    assert client.post(ROUTE, json=detect_body(snap)).status_code == 401
    assert client.post(ROUTE, json=detect_body(snap), headers={"Authorization": "Bearer nope"}).status_code == 401
    assert json.loads(client.post(ROUTE, json=detect_body(snap), headers=AUTH).text)["findings"]


def test_lm1_discount_spike_on_a_store_that_never_discounts_is_a_finding_not_a_500(tmp_path, monkeypatch):
    """LM-1: the commonest store (no discounts at all) runs its first sale. RA-5 must report it; it must never fail
    the whole check with a server error."""
    p = Plan()
    p.steady(LA_FIRST, LA_LAST, disc_pct={DISC_DAY: 25})
    c = TestClient(api.app, raise_server_exceptions=False)
    snap = sync_and_snapshot(c, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    r = c.post(ROUTE, json=detect_body(snap), headers=AUTH)
    assert r.status_code == 200, (r.status_code, r.text[:200])
    assert ("ra_discount_share", DISC_DAY.isoformat()) in keyset(r.json()["findings"])


def test_lm2_a_store_whose_days_were_never_judged_is_not_shown_as_a_clean_result(client, tmp_path, monkeypatch):
    """LM-2: 80 orders a day hits the connector's 1,000-order cap after about 12 days, so no store day has the 14
    days of history the rules need. A whole empty day (2026-10-20) is missed. The report must not show the check as
    covered with a clean zero; it must say that no day was judged (rr_report: silence is never a clean result)."""
    p = Plan()
    busy = {LA_FIRST + timedelta(days=i): 80 for i in range(60)}
    p.steady(LA_FIRST, LA_LAST, counts=busy, skip=(date(2026, 10, 20),))
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    assert snap["coverage"]["window"]["truncated_by"] == "max_orders"
    findings = detect(client, snap)
    rep = rr_report.build_report(scan_dict(snap, findings))
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    md = rr_report.render_markdown(rep)
    lines = [ln for ln in md.splitlines() if "anomal" in ln.lower()]
    says_none_judged = any(re.search(r"\b(0|no|zero|none)\b[^.|]*\b(store )?days?\b[^.|]*judged|"
                                     r"judged[^.|]*\b(0|no|zero|none)\b[^.|]*days?", ln.lower()) for ln in lines)
    assert findings or row["covered"] is False or says_none_judged, lines


def test_lm2_low_volume_store_is_not_shown_as_a_clean_result(client, tmp_path, monkeypatch):
    """LM-2, second shape: 3 orders a day is below every rule's volume guard, so nothing can ever fire; a whole
    empty day is missed. Same expectation: not a clean 'yes, 0 findings'."""
    p = Plan()
    p.steady(LA_FIRST, LA_LAST, counts={LA_FIRST + timedelta(days=i): 3 for i in range(60)},
             skip=(date(2026, 10, 20),))
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    findings = detect(client, snap)
    rep = rr_report.build_report(scan_dict(snap, findings))
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    md = rr_report.render_markdown(rep).lower()
    assert findings or row["covered"] is False or "too few orders" in md or "low volume" in md \
        or "no rule could" in md, [ln for ln in md.splitlines() if "anomal" in ln]


def test_lm4_coverage_note_and_findings_never_contradict_each_other(client, tmp_path, monkeypatch):
    """LM-4: a store that grew (2 orders a day for 40 days, then 20 a day) with an empty day 2026-10-21. The coverage
    note is decided from the whole window's median (2) but the rules use a rolling 28-day baseline (median 20). The
    report must not say 'NOT COVERED ... no day was judged' and list a finding from that same check."""
    p = Plan()
    p.base_pct = 5
    counts = {LA_FIRST + timedelta(days=i): (2 if i < 40 else 20) for i in range(60)}
    p.steady(LA_FIRST, LA_LAST, counts=counts, skip=(date(2026, 10, 21),))
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    findings = detect(client, snap)
    rep = rr_report.build_report(scan_dict(snap, findings))
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    judged = snap["coverage"]["revenue"]["days_judged"]
    if findings:
        assert row["covered"] and judged > 0, (row, judged, keyset(findings))
    if not row["covered"]:
        assert findings == []
    # the empty day after two busy weeks is exactly what the check exists for
    assert ("ra_zero_orders", "2026-10-21") in keyset(findings)
