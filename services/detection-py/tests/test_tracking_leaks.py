"""Lane Q (docs/rr/tracking-leaks.md): tracking / attribution breaks, builder's tests (eng-leak-19).

End to end through the real HTTP app: POST /stores/sync -> POST /stores/snapshot -> POST /agents/tracking-leaks/detect
(the snapshot's ``tracking`` records and ``as_of``, as orchestrator-go forwards them) -> rr_report. The store service is
built by ``StoreService.from_env`` (the production constructor, so the switch is read from the environment); only its
outside world (Shopify, clock, ledger, Compliance) is faked. Fake data only: no real store, pixel id or token.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, cost,
                          order, write_secret)
from agents import tracking_leaks as tl
from conftest import TEST_SERVICE_TOKEN
from store_connector import service as service_mod
from store_connector import shopify_models as m
from store_connector.tracking import NOT_JUDGED_WHY, to_record, translate_tracking
from zbm_schema import EvidenceClass
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS, METHODOLOGY_MAX_CHARS
from zbm_schema.tracking import Channel, Journey, TrackingRecord, VisitSource

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
SWITCH = "RR_STORE_TRACKING_CHECKS_ENABLED"
AGENT = "tracking-leaks-v1"
DETECT = "/agents/tracking-leaks/detect"
BREAK = date(2026, 10, 10)
# Main's query digests (87e98a58), computed from main's own module: the switch never changes them.
MAIN_ORDERS_QUERY_SHA256 = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"
MAIN_PREFLIGHT_QUERY_SHA256 = "b4687903f9edd68340681080f71550a14ceeb8dd61ecbf9e59777ed53b4f97e2"
# Switch off: sha256 of the sync answer, snapshot body, status, ledger events and query list for the fixed store in
# _switch_off_run(), produced by main's code at 87e98a58 with the same inputs (scratch golden script, Dec 9 2026).
MAIN_SWITCH_OFF = {
    "sync": "23d6a43460ff4e8b81d8e7f8600573b363ae91faf78f52de9dcdbfc6f61fe2a4",
    "snapshot": "aee9fc481915e637be40db971efed93d5685a024002beb5b826934044d993d10",
    "status": "f143b0a73253ec98cc112095633f86c6409f0ee18cf57096fc251c5f6038dbb1",
    "ledger": "5265a63066066f9a0854d3223df925d9cafeb8241c555b886ac47b6b2a96dcb8",
    "queries": "a694fbc23d2db8162943a523b9dc910524e07f46e7f0eaeb5a210946857a8940",
}


# ---- fake tracking nodes ------------------------------------------------------------------------------------------

def visit(source: str | None = "google", utm: tuple | None = ("google", "cpc")) -> dict:
    return {"source": source,
            "utmParameters": None if utm is None else {"source": utm[0], "medium": utm[1]}}


def tnode(n: int, created: datetime, *, journey: str = "present", channel: str | None = "web",
          last: dict | None = None, first: dict | None = None, test: bool = False, cancelled: bool = False) -> dict:
    """A fake order as TRACKING_QUERY returns it. journey: present / absent (summary ready, no visit) / null (no
    summary) / not_ready."""
    if journey == "null":
        summary = None
    else:
        summary = {"ready": journey != "not_ready", "firstVisit": None, "lastVisit": None}
        if journey == "present":
            summary["lastVisit"] = last if last is not None else visit()
            summary["firstVisit"] = first
    return {"legacyResourceId": str(90000 + n), "createdAt": created.isoformat().replace("+00:00", "Z"),
            "cancelledAt": (created + timedelta(hours=1)).isoformat().replace("+00:00", "Z") if cancelled else None,
            "test": test, "sourceName": channel, "customerJourneySummary": summary}


DIRECT = visit(source="direct", utm=None)


def store(days: int = 59, per_day: int = 6, *, plan=None, end: datetime = NOW) -> list:
    """``per_day`` web orders a day for ``days`` days before ``end`` (newest first, as Shopify answers). ``plan(day,
    k)`` -> tnode kwargs for the k-th order of that day (default: tracked, referred)."""
    nodes, n = [], 0
    for back in range(days, 0, -1):
        day = (end - timedelta(days=back)).replace(hour=0, minute=0, second=0, microsecond=0)
        for k in range(per_day):
            n += 1
            kw = plan(day.date(), k) if plan else {}
            nodes.append(tnode(n, day + timedelta(hours=1 + k), **kw))
    return list(reversed(nodes))


def visit_data_break(day: date, k: int) -> dict:
    """TQ-1: every web order tracked before BREAK; from BREAK only 1 in 6."""
    return {"journey": "absent"} if day >= BREAK and k > 0 else {}


def direct_surge(day: date, k: int) -> dict:
    """TQ-2: 1 in 6 visits direct before BREAK, 5 in 6 from BREAK; every order still tracked."""
    direct = (k == 0) if day < BREAK else (k > 0)
    return {"last": DIRECT} if direct else {}


def steady(day: date, k: int) -> dict:
    """Clean: 4 in 6 tracked (2 of those direct), 2 in 6 without visit data, every day."""
    return [{}, {"last": DIRECT}, {}, {"last": DIRECT}, {"journey": "absent"}, {"journey": "null"}][k]


# ---- the real app with a faked outside world ---------------------------------------------------------------------

class TrackingShopify(FakeShopify):
    """Answers the tracking query from ``tracking`` (per shop) and everything else as FakeShopify does.
    ``tracking_errors``: GraphQL error codes to answer the tracking query with (one per request), or a callable."""

    def __init__(self, *args, tracking: dict | None = None, tracking_errors: list | None = None, **kw):
        super().__init__(*args, **kw)
        self.tracking = tracking or {}
        self.tracking_errors = list(tracking_errors or [])
        self.on_tracking = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        if body.get("query") != m.TRACKING_QUERY:
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        if self.on_tracking:
            self.on_tracking()
        if self.tracking_errors:
            code = self.tracking_errors.pop(0)
            return self.json({"errors": [{"message": "x", "extensions": {"code": code}}], "extensions": cost()})
        handle = request.url.host[: -len(".myshopify.com")]
        nodes = self.tracking.get(handle, [])
        v = body["variables"]
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        return self.json({"data": {"orders": {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                           "endCursor": f"t:{nxt}" if page else None},
                                              "nodes": page}},
                          "extensions": cost(requested=60, actual=30)})


@pytest.fixture
def make_store(tmp_path, monkeypatch):
    def make(tracking_nodes: list, *, switch: str | None = "1", orders: list | None = None, now: datetime = NOW,
             budget: dict | None = None, **fake_kw):
        fake = TrackingShopify(shops={"acme-store": orders if orders is not None else [order(1), order(2)]},
                               tracking={"acme-store": tracking_nodes}, **fake_kw)
        entry = conn("acme", "acme-store", write_secret(tmp_path, "tok-acme", TOKEN), **(budget or {}))
        path = tmp_path / "connections.json"
        path.write_text(json.dumps({"version": 1, "connections": [entry]}))
        os.chmod(path, 0o600)
        clock, ledger = Clock(), MemoryLedger()
        original = service_mod.StoreService.__init__

        def init(self, **kw):
            kw.update(connections_file=str(path), ledger=ledger, transport=fake.transport, monotonic=clock.monotonic,
                      sleep=clock.sleep, now=lambda: now, compliance=AllowCompliance())
            original(self, **kw)

        monkeypatch.setattr(service_mod.StoreService, "__init__", init)
        svc = service_mod.StoreService.from_env({} if switch is None else {SWITCH: switch})
        monkeypatch.setattr(api, "STORE", svc)
        svc.fake, svc.ledger, svc.conn_path = fake, ledger, path
        return svc
    return make


@pytest.fixture
def client():
    return TestClient(api.app)


def scan(client: TestClient, now: datetime = NOW) -> dict:
    """What orchestrator-go does (sync, snapshot, the tracking agent with the snapshot's records and as_of), as a scan
    result rr_report accepts."""
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert snap.status_code == 200, snap.text
    snap = snap.json()
    findings = []
    if snap.get("tracking") is not None:
        body = {"client_id": "acme", "as_of": snap["tracking"]["as_of"], "tracking": snap["tracking"]["records"]}
        d = client.post(DETECT, json=body, headers=AUTH)
        assert d.status_code == 200, d.text
        findings = d.json()["findings"]
    return {"scan_id": "1" * 32, "client_id": "acme", "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": now.isoformat(), "findings": findings,
            "overlapping_claims": {}, "agents_run": [AGENT], "non_live_data_source": False,
            "ledger_entries_written": len(findings), "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_append_retries": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"], "_snapshot": snap}


def row(rep: dict) -> dict:
    return next(a for a in rep["agents"] if a["agent_id"] == AGENT)


# ---- switch off: exactly main -------------------------------------------------------------------------------------

def test_main_queries_are_unchanged():
    assert hashlib.sha256(m.ORDERS_QUERY.encode()).hexdigest() == MAIN_ORDERS_QUERY_SHA256
    assert hashlib.sha256(m.PREFLIGHT_QUERY.encode()).hexdigest() == MAIN_PREFLIGHT_QUERY_SHA256


def _switch_off_run(tmp_path, env: dict) -> dict:
    """The fixed store of the golden run: two stacked codes, a plain order and a test order."""
    from _store_fakes import write_connections
    fake = FakeShopify(orders=[order(1, codes=[code_app("A", pct=10.0), code_app("B", pct=10.0)]), order(2),
                               order(3, test=True)])
    path = write_connections(tmp_path, [conn("acme", "acme-store", write_secret(tmp_path, "tok", TOKEN))])
    led, clock = MemoryLedger(), Clock()
    svc = service_mod.StoreService(connections_file=path, ledger=led, transport=fake.transport,
                                   monotonic=clock.monotonic, sleep=clock.sleep, now=lambda: NOW,
                                   compliance=AllowCompliance(), new_sync_id=lambda: "s" * 32,
                                   tracking_checks_enabled=service_mod.tracking_checks_enabled(env))
    out = svc.sync("acme")

    def h(b) -> str:
        return hashlib.sha256(b if isinstance(b, bytes) else json.dumps(b, sort_keys=True).encode()).hexdigest()

    return {"sync": h(out), "snapshot": h(svc.snapshot("acme")), "status": h(svc.status("acme")),
            "ledger": h(led.events), "queries": h([b["query"] for b in fake.graphql_bodies])}


@pytest.mark.parametrize("env", [{}, {SWITCH: "0"}, {SWITCH: "true"}, {SWITCH: " 1x"}, {SWITCH: ""}])
def test_switch_off_is_byte_identical_to_main(tmp_path, env):
    assert _switch_off_run(tmp_path, env) == MAIN_SWITCH_OFF


def test_switch_off_sends_no_tracking_query_and_adds_nothing(client, make_store):
    svc = make_store(store(plan=visit_data_break), switch=None)
    s = scan(client)
    assert [b["query"] for b in svc.fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]
    assert "tracking" not in s["_snapshot"] and "tracking" not in s["store_coverage"]
    assert AGENT not in s["store_coverage"]["agents"]
    assert "tracking_checks" not in svc.status("acme")
    rep = rr_report.build_report(s)
    assert "tracking_counts" not in rep and AGENT not in {a["agent_id"] for a in rep["agents"]}
    assert "Tracking" not in rr_report.render_markdown(rep)


def test_the_switch_is_exactly_one():
    assert service_mod.tracking_checks_enabled({SWITCH: "1"}) is True
    assert service_mod.tracking_checks_enabled({SWITCH: " 1 "}) is True
    for v in ("", "0", "yes", "true", "11", "on"):
        assert service_mod.tracking_checks_enabled({SWITCH: v}) is False


# ---- the query: read-only, minimal, no customer or URL fields ------------------------------------------------------

def test_tracking_query_is_a_read_only_constant_without_customer_or_url_fields():
    q = m.TRACKING_QUERY
    assert q.startswith("query ") and "mutation" not in q
    words = set(re.findall(r"[A-Za-z_]+", q))
    assert not words & set(m.FORBIDDEN_FIELDS), words & set(m.FORBIDDEN_FIELDS)
    assert not words & set(m.TRACKING_FORBIDDEN_FIELDS), words & set(m.TRACKING_FORBIDDEN_FIELDS)
    assert {w for w in words if w.lower().startswith("customer")} == {"customerJourneySummary"}
    for frag in ("url", "Url", "landing", "referr", "clid", "pixel", "campaign"):
        assert frag not in q


def test_switch_on_sends_both_queries_in_order(client, make_store):
    svc = make_store(store(plan=visit_data_break))
    scan(client)
    qs = [b["query"] for b in svc.fake.graphql_bodies]
    assert qs[0] == m.PREFLIGHT_QUERY and qs[1] == m.ORDERS_QUERY
    assert set(qs[2:]) == {m.TRACKING_QUERY} and len(qs) >= 3
    assert all(b["variables"]["first"] <= m.TRACKING_PAGE_SIZE for b in svc.fake.graphql_bodies[2:])
    assert svc.status("acme")["tracking_checks"] is True


def test_snapshot_keeps_categories_only_never_source_or_utm_text(client, make_store):
    nodes = store(plan=lambda d, k: {"last": visit(source="newsletter-PLANTED-src", utm=("utm-PLANTED", "x"))})
    make_store(nodes)
    s = scan(client)
    text = json.dumps(s["_snapshot"])
    assert "PLANTED" not in text and "newsletter" not in text and "utm" not in text.lower()
    rec = s["_snapshot"]["tracking"]["records"][0]
    assert set(rec) == {"order_id", "placed_at", "channel", "journey", "visit_source"}


def test_an_unrequested_field_refuses_the_tracking_read_only(client, make_store):
    nodes = store(plan=visit_data_break)
    nodes[-1]["customerJourneySummary"]["lastVisit"]["landingPage"] = "https://shop.example.com/?email=a@example.com"
    make_store(nodes)
    s = scan(client)
    cov = s["store_coverage"]
    assert cov["agents"][AGENT]["covered"] is False and "STORE_RESPONSE_INVALID" in cov["agents"][AGENT]["why"]
    assert cov["tracking"] == {"read_failed": "STORE_RESPONSE_INVALID"}
    assert "tracking" not in s["_snapshot"] and s["findings"] == []
    assert cov["agents"]["discount-misuse-v1"]["covered"] is True and s["_snapshot"]["orders"]
    assert "example.com" not in json.dumps(s["_snapshot"])


# ---- a failed tracking read is NOT COVERED, never clean; the orders read stands ------------------------------------

@pytest.mark.parametrize("code,reason", [("ACCESS_DENIED", "STORE_AUTH_REFUSED"),
                                         ("UNDEFINED_FIELD", "STORE_RESPONSE_INVALID"),
                                         ("SHOP_INACTIVE", "STORE_SHOP_UNAVAILABLE")])
def test_tracking_read_failure_is_not_covered_and_recorded(client, make_store, code, reason):
    svc = make_store(store(plan=visit_data_break), tracking_errors=[code])
    s = scan(client)
    assert s["store_coverage"]["agents"][AGENT] == {"covered": False, "why": (
        f"the store's visit data could not be read ({reason}), so this check could not look; the rest of the read is "
        f"unaffected")}
    done = next(e for e in svc.ledger.events if e["event_type"] == "rr_store_read_completed")
    assert done["payload"]["tracking"] == {"read_failed": reason}
    assert done["payload"]["orders_read"] == 2                  # the orders read stands
    rep = rr_report.build_report(s)
    assert row(rep)["covered"] is False
    md = rr_report.render_markdown(rep)
    assert f"could not read the store's visit data (`{reason}`)" in md
    assert "Tracking and attribution breaks | NOT COVERED" in md


def test_cost_budget_spent_by_the_orders_read_is_not_covered(client, make_store):
    svc = make_store(store(plan=visit_data_break), budget={"max_cost_points": 1000},
                     orders=[order(i) for i in range(1, 250)])        # 21 pages x 50 points: the budget is spent
    s = scan(client)
    assert s["store_coverage"]["tracking"]["read_failed"] == "STORE_COST_BUDGET_EXHAUSTED"
    assert s["store_coverage"]["agents"][AGENT]["covered"] is False
    assert all(b["query"] != m.TRACKING_QUERY for b in svc.fake.graphql_bodies)


def test_kill_switch_during_the_tracking_read_stops_the_whole_sync(client, make_store, tmp_path):
    kill = tmp_path / "KILL"
    svc = make_store(store(plan=visit_data_break))
    svc._kill_file = str(kill)
    svc.fake.on_tracking = lambda: kill.write_text("")
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code != 200 and r.json()["detail"]["reason"] == "STORE_READS_DISABLED"
    assert [e["event_type"] for e in svc.ledger.events] == ["rr_store_read_requested", "rr_store_read_failed"]
    kill.unlink()
    assert client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()["detail"]["reason"] == \
        "NOT_SYNCED"


# ---- end to end: planted stores -------------------------------------------------------------------------------------

def test_planted_visit_data_break_end_to_end(client, make_store):
    svc = make_store(store(plan=visit_data_break))
    s = scan(client)
    assert len(s["findings"]) == 1
    f = s["findings"][0]
    assert f["agent_id"] == AGENT and f["client_id"] == "acme" and f["leak_category"] == "tracking_attribution_break"
    assert f["entity_type"] == "platform" and f["entity_id"] == "store-visit-data"
    assert f["period_label"] == "2026-10-10" and f["methodology_id"] == "trk_visit_data_break"
    assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None and f["value_basis"] is None
    assert f["cause_certainty"] == "uncertain" and f["customer_id"] == "not-collected"
    cause = f["cause_description"]
    assert "168 of 168" in cause and "(100%)" in cause and "14 of 84" in cause and "(17%" in cause
    assert "$" not in cause and "not read" in cause
    done = next(e for e in svc.ledger.events if e["event_type"] == "rr_store_read_completed")["payload"]["tracking"]
    assert done["records"] == 354 and done["read_failed"] is None and done["days_judged_visit_data"] > 0
    rep = rr_report.build_report(s)
    r = row(rep)
    assert r["covered"] is True and r["findings"] == 1 and r["findings_without_figure"] == 1
    assert r["observed_usd_in_window"] is None and r["estimated_usd_in_window"] is None
    assert not [p for p in rep["projections"] if p["agent_id"] == AGENT]
    md = rr_report.render_markdown(rep)
    assert "### Tracking and attribution breaks — Shopify's visit data on online-store orders" in md
    assert "no dollar figure" in md and "The tracking check read 354 orders" in md


def test_planted_direct_surge_end_to_end(client, make_store):
    make_store(store(plan=direct_surge))
    s = scan(client)
    assert [(f["entity_id"], f["period_label"], f["methodology_id"]) for f in s["findings"]] == [
        ("store-direct-share", "2026-10-10", "trk_direct_surge")]
    f = s["findings"][0]
    assert "28 of 168" in f["cause_description"] and "70 of 84" in f["cause_description"]
    assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None


def test_clean_store_is_covered_with_no_findings(client, make_store):
    make_store(store(plan=steady))
    s = scan(client)
    assert s["findings"] == []
    cov = s["store_coverage"]
    assert cov["agents"][AGENT]["covered"] is True
    assert cov["tracking"]["days_judged_visit_data"] > 0 and cov["tracking"]["days_judged_direct_share"] > 0
    assert row(rr_report.build_report(s))["covered"] is True


def test_noise_orders_never_judged(client, make_store):
    """POS, draft and app orders (never any visit data), test and cancelled orders (a bot burst) added daily after
    the 'break' day of a steady store: no finding."""
    nodes = store(plan=lambda d, k: {} if k < 5 else (
        {"channel": "pos", "journey": "null"} if d < BREAK else
        {"journey": "absent", "cancelled": True}))
    extra = [tnode(5000 + i, NOW - timedelta(days=i % 14, hours=3), journey="null",
                   channel=["shopify_draft_order", "pos", "1234567", None][i % 4]) for i in range(200)]
    extra += [tnode(6000 + i, NOW - timedelta(days=i % 14, hours=4), journey="absent", test=True) for i in range(60)]
    make_store(sorted(nodes + extra, key=lambda n: n["createdAt"], reverse=True))
    s = scan(client)
    assert s["findings"] == []
    assert s["store_coverage"]["tracking"]["left_out"]["test"] == 60
    assert s["store_coverage"]["tracking"]["left_out"]["cancelled"] > 0


# ---- what the store's data cannot judge is NOT COVERED, never a clean zero ----------------------------------------

@pytest.mark.parametrize("nodes,reason", [
    ([], "no_web_orders"),
    (store(per_day=1, plan=visit_data_break), "too_few_orders"),
    (store(days=8, plan=steady), "too_few_orders"),
    (store(plan=lambda d, k: {"journey": "absent"} if k > 1 else {"last": DIRECT}), "baseline_untracked"),
])
def test_unjudgeable_store_is_not_covered_with_the_reason(client, make_store, nodes, reason):
    make_store(nodes)
    s = scan(client)
    assert s["findings"] == []
    assert s["store_coverage"]["tracking"]["reason_not_judged"] == reason
    assert s["store_coverage"]["agents"][AGENT] == {"covered": False, "why": NOT_JUDGED_WHY[reason]}
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "Tracking and attribution breaks | NOT COVERED" in md


def test_orders_shopify_has_not_finished_are_not_counted_as_untracked(client, make_store):
    make_store(store(plan=lambda d, k: {"journey": "not_ready"} if d >= BREAK and k > 0 else {}))
    s = scan(client)
    assert s["findings"] == []
    assert s["store_coverage"]["tracking"]["web_orders_not_ready"] == 70


def test_a_break_that_recovered_is_not_reported_as_ongoing(client, make_store):
    make_store(store(plan=lambda d, k: visit_data_break(d, k) if d < date(2026, 10, 18) else {}))
    assert scan(client)["findings"] == []


@pytest.mark.parametrize("base,after,falls,moved", [
    ((100, 100), (100, 60), True, False),     # 40 points lower, but more than half
    ((100, 100), (100, 50), True, True),      # exactly half, 50 points
    ((100, 60), (100, 31), True, False),      # 29 points lower, and more than half of 60%
    ((100, 60), (100, 30), True, True),       # exactly half, exactly 30 points
    ((100, 65), (100, 96), False, False),     # 31 points higher, but 1.477x
    ((100, 64), (100, 96), False, True),      # 32 points, exactly 1.5x
    ((100, 20), (100, 49), False, False),     # 2.45x, but 29 points
])
def test_the_move_guards_exactly(base, after, falls, moved):
    assert tl._moved(tl.Tally(*base), tl.Tally(*after), falls) is moved


def test_a_break_still_low_overall_but_recovered_in_the_tail_is_not_reported(client, make_store):
    """Recovered on 2026-10-21: from the break to the read the share is still under half the baseline, but the last
    days are tracked again, so the break is not ongoing (the tail guard)."""
    make_store(store(plan=lambda d, k: visit_data_break(d, k) if d < date(2026, 10, 21) else {}))
    assert scan(client)["findings"] == []


def test_direct_surge_on_other_channels_is_not_counted():
    """Draft and other-channel orders whose visits are direct surge; web orders stay steady: no TQ-2 finding."""
    recs = _records((40, 8), (20, 4), journey_rule=False)
    n = len(recs)
    for i in range(60):
        n += 1
        t = datetime(2026, 10, 11, 6, tzinfo=timezone.utc) + timedelta(hours=i)
        recs.append(TrackingRecord(order_id=f"o{n}", placed_at=t, channel=[Channel.DRAFT, Channel.OTHER][i % 2],
                                   journey=Journey.PRESENT, visit_source=VisitSource.DIRECT_UNKNOWN))
    assert tl.detect(recs, client_id="acme", as_of=AS_OF) == []


def test_finding_id_is_stable_as_the_read_moves_forward(client, make_store, monkeypatch):
    ids = []
    for shift in (0, 1, 3, 6):
        now = NOW + timedelta(days=shift)
        monkeypatch.undo()
        make_store(store(days=59 + shift, plan=visit_data_break, end=now), now=now)
        ids.append([(f["finding_id"], f["period_label"]) for f in scan(client, now)["findings"]])
    assert all(x == ids[0] for x in ids) and len(ids[0]) == 1


# ---- the rules at their thresholds (unit) ---------------------------------------------------------------------------

def _records(base: tuple[int, int], recent: tuple[int, int], *, days_recent: int = 5, journey_rule: bool = True):
    """base/recent: (orders, hits) spread over the 28 days before BREAK and ``days_recent`` days from BREAK."""
    out, n = [], 0

    def add(day: date, hit: bool):
        nonlocal n
        n += 1
        t = datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc) + timedelta(minutes=n)
        if journey_rule:
            out.append(TrackingRecord(order_id=f"o{n}", placed_at=t, channel=Channel.WEB,
                                      journey=Journey.PRESENT if hit else Journey.ABSENT,
                                      visit_source=VisitSource.REFERRED if hit else None))
        else:
            out.append(TrackingRecord(order_id=f"o{n}", placed_at=t, channel=Channel.WEB, journey=Journey.PRESENT,
                                      visit_source=VisitSource.DIRECT_UNKNOWN if hit else VisitSource.REFERRED))
    # Hits spread evenly (no change point inside either side). eng-leak-23 (Q-T1): consecutive orders go to the same
    # day (was: round robin over days, which gave alternating 0% / 50% days after the break), so each day's share is
    # its side's share; the onset rule judges the break day and the blocks after it against the week before it.
    for i in range(base[0]):
        add(BREAK - timedelta(days=28 - (i * 28) // base[0]), _even(i, *base))
    for i in range(recent[0]):
        add(BREAK + timedelta(days=(i * days_recent) // recent[0]), _even(i, *recent))
    return out


def _even(i: int, n: int, hits: int) -> bool:
    """The i-th of n slots is a hit when hits are spread evenly over the n slots."""
    return (i * hits) // n != ((i + 1) * hits) // n


AS_OF = datetime(2026, 10, 15, 0, 0, tzinfo=timezone.utc)


# Q-T3 (eng-leak-23): counts x5 (200 baseline / 100 since orders) so that the share thresholds stay what these rows
# test; at 40/20 orders a 60% -> 30% move is within binomial noise (z 2.2) and the significance guard rightly holds it.
@pytest.mark.parametrize("base,recent,fires", [
    ((200, 200), (100, 50), True),     # 100% -> 50%: exactly half, 50 points
    ((200, 120), (100, 10), True),     # 60% -> 10%: half and 50 points
    ((200, 120), (100, 30), True),     # 60% -> 30%: exactly half and exactly 30 points
    ((200, 120), (100, 35), False),    # 60% -> 35%: more than half
    ((200, 200), (100, 60), False),    # 100% -> 60%: 40 points lower but more than half
    ((200, 100), (100, 0), True),      # 50% baseline (the minimum) -> 0%
    ((200, 95), (100, 0), False),      # 47.5% baseline: below the minimum, not judged
    ((29, 29), (20, 0), False),        # 29 baseline orders: too few
])
def test_visit_data_thresholds(base, recent, fires):
    got = tl.detect(_records(base, recent), client_id="acme", as_of=AS_OF)
    assert bool(got) is fires and all(f.methodology_id == "trk_visit_data_break" for f in got)
    facts = tl.coverage_facts(_records(base, recent), AS_OF)
    assert (facts["days_judged_visit_data"] > 0) or not fires


@pytest.mark.parametrize("base,recent,fires", [         # counts x5: see test_visit_data_thresholds
    ((200, 40), (100, 50), True),      # 20% -> 50%: 30 points and 2.5x
    ((200, 40), (100, 45), False),     # 20% -> 45%: 25 points
    ((168, 112), (100, 100), True),    # two thirds (the maximum baseline) -> 100%: exactly 1.5x, 33 points
    ((200, 135), (100, 100), False),   # 67.5% baseline: above two thirds, not judged
    ((200, 0), (100, 30), True),       # 0% -> 30%
])
def test_direct_share_thresholds(base, recent, fires):
    got = tl.detect(_records(base, recent, journey_rule=False), client_id="acme", as_of=AS_OF)
    assert bool(got) is fires and all(f.methodology_id == "trk_direct_surge" for f in got)


@pytest.mark.parametrize("base_n,recent_n,days,tail_n,ok", [
    (30, 20, 3, 5, True), (29, 20, 3, 5, False), (30, 19, 3, 5, False), (30, 20, 2, 5, False),
    (30, 20, 3, 4, False)])
def test_the_count_guards_at_their_minimums(base_n, recent_n, days, tail_n, ok):
    c = tl.Candidate(BREAK, tl.Tally(base_n, base_n), tl.Tally(recent_n, 0), tl.Tally(tail_n, 0), BREAK, days)
    assert tl._enough(c) is ok


def test_a_break_seen_on_two_days_is_not_named_on_its_own_day():
    """Two days of broken orders: the break day itself has too few days after it; at most a day with a tracked order
    before it (one more day) is named, never a later one."""
    got = tl.detect(_records((40, 40), (20, 0), days_recent=2), client_id="acme", as_of=AS_OF)
    assert all(f.period_label < BREAK.isoformat() for f in got)


def test_orders_after_as_of_are_not_counted():
    recs = _records((40, 40), (20, 0))
    late = AS_OF - timedelta(days=10)
    assert tl.detect(recs, client_id="acme", as_of=late) == []
    assert tl.coverage_facts(recs, late)["after_as_of"] > 0


def test_exact_repeats_count_once_and_conflicts_are_refused():
    recs = _records((40, 40), (20, 0))
    assert [f.finding_id for f in tl.detect(recs + recs, client_id="acme", as_of=AS_OF)] == \
        [f.finding_id for f in tl.detect(recs, client_id="acme", as_of=AS_OF)]
    assert tl.coverage_facts(recs + recs, AS_OF) == tl.coverage_facts(recs, AS_OF)
    bad = recs[0].model_copy(update={"channel": Channel.POS})
    with pytest.raises(ValueError):
        tl.detect(recs + [bad], client_id="acme", as_of=AS_OF)


def test_coverage_and_findings_never_disagree_on_random_stores():
    """LM-4 lesson: over many seeded stores, a finding only ever comes from a check the coverage note calls covered."""
    rng = random.Random(20261209)
    for _ in range(120):
        days, per_day = rng.randint(5, 60), rng.randint(0, 6)
        brk = AS_OF.date() - timedelta(days=rng.randint(0, 30))
        p_before, p_after = rng.random(), rng.random()
        recs, n = [], 0
        for back in range(days, 0, -1):
            d = AS_OF - timedelta(days=back)
            for _k in range(per_day):
                n += 1
                p = p_before if d.date() < brk else p_after
                j = rng.choice([Journey.PRESENT, Journey.PRESENT, Journey.ABSENT, Journey.NOT_READY]) \
                    if rng.random() < 0.2 else (Journey.PRESENT if rng.random() < p else Journey.ABSENT)
                vs = (VisitSource.DIRECT_UNKNOWN if rng.random() < 1 - p else VisitSource.REFERRED) \
                    if j == Journey.PRESENT else None
                recs.append(TrackingRecord(order_id=f"o{n}", placed_at=d + timedelta(minutes=n), channel=Channel.WEB,
                                           journey=j, visit_source=vs))
        facts = tl.coverage_facts(recs, AS_OF)
        for f in tl.detect(recs, client_id="acme", as_of=AS_OF):
            key = "days_judged_visit_data" if f.entity_id == "store-visit-data" else "days_judged_direct_share"
            assert facts[key] > 0, (f, facts)


def test_worst_case_texts_fit_the_schema():
    big = _records((900, 900), (99, 0), days_recent=7)
    f = tl.detect(big, client_id="acme", as_of=AS_OF)[0]
    assert len(f.cause_description) <= CAUSE_DESCRIPTION_MAX_CHARS
    assert all(len(t) <= METHODOLOGY_MAX_CHARS for t in tl.METHODOLOGY.values())
    assert f.evidence_class == EvidenceClass.UNKNOWN


# ---- translation ---------------------------------------------------------------------------------------------------

def _node(**kw) -> m.TrackingOrderNode:
    return m.TrackingOrderNode.model_validate_json(json.dumps(tnode(1, NOW, **kw)))


@pytest.mark.parametrize("kw,channel,journey,vs", [
    ({}, "web", "present", "referred"),
    ({"last": DIRECT}, "web", "present", "direct_unknown"),
    ({"last": visit(source="unknown", utm=(None, ""))}, "web", "present", "direct_unknown"),
    ({"last": visit(source="Direct ", utm=None)}, "web", "present", "direct_unknown"),
    ({"last": visit(source="direct", utm=("newsletter", None))}, "web", "present", "referred"),
    ({"last": visit(source=None, utm=None)}, "web", "present", "direct_unknown"),
    ({"journey": "absent"}, "web", "absent", None),
    ({"journey": "null"}, "web", "absent", None),
    ({"journey": "not_ready"}, "web", "not_ready", None),
    ({"channel": "pos", "journey": "null"}, "pos", "absent", None),
    ({"channel": "shopify_draft_order"}, "draft", "present", "referred"),
    ({"channel": "580111"}, "other", "present", "referred"),
    ({"channel": None}, "other", "present", "referred"),
])
def test_translation(kw, channel, journey, vs):
    r = to_record(_node(**kw))
    assert (r.channel.value, r.journey.value, r.visit_source.value if r.visit_source else None) == \
        (channel, journey, vs)


def test_first_visit_is_used_when_there_is_no_last_visit():
    n = tnode(1, NOW)
    n["customerJourneySummary"].update({"lastVisit": None, "firstVisit": DIRECT})
    r = to_record(m.TrackingOrderNode.model_validate_json(json.dumps(n)))
    assert r.journey == Journey.PRESENT and r.visit_source == VisitSource.DIRECT_UNKNOWN


def test_translate_counts():
    nodes = [_node(), _node(test=True), _node(cancelled=True), _node(channel="pos", journey="null"),
             _node(journey="not_ready")]
    recs, counts = translate_tracking(nodes)
    assert len(recs) == 3 and counts == {"orders_read": 5, "records": 3, "left_out": {"cancelled": 1, "test": 1},
                                         "by_channel": {"pos": 1, "web": 2},
                                         "web_by_journey": {"not_ready": 1, "present": 1}}


# ---- the detect route --------------------------------------------------------------------------------------------

def _body(recs: list[TrackingRecord], as_of: datetime = AS_OF) -> dict:
    return {"client_id": "acme", "as_of": as_of.isoformat(), "tracking": [r.model_dump(mode="json") for r in recs]}


def test_route_requires_auth(client):
    assert client.post(DETECT, json=_body([])).status_code == 401


def test_route_finds_and_refuses_conflicting_duplicates(client):
    recs = _records((40, 40), (20, 0))
    r = client.post(DETECT, json=_body(recs + recs[:3]), headers=AUTH)
    assert r.status_code == 200 and len(r.json()["findings"]) == 1
    bad = _body(recs)
    bad["tracking"].append({**bad["tracking"][0], "channel": "pos"})
    assert client.post(DETECT, json=bad, headers=AUTH).status_code == 422


@pytest.mark.parametrize("mutate", [
    lambda b: b.update(as_of="2026-10-15T00:00:00"),                          # naive time
    lambda b: b["tracking"][0].update(journey="absent"),                      # visit_source without a journey
    lambda b: b["tracking"][0].update(url="https://example.com"),             # an unknown field
    lambda b: b.update(tracking=b["tracking"] * 20),                          # over 1,000 records
])
def test_route_refuses_malformed_bodies(client, mutate):
    b = _body(_records((40, 40), (20, 0)))
    mutate(b)
    assert client.post(DETECT, json=b, headers=AUTH).status_code in (413, 422)


def test_report_refuses_a_not_covered_tracking_row_with_findings(client, make_store):
    make_store(store(plan=visit_data_break))
    s = scan(client)
    s["store_coverage"]["agents"][AGENT] = {"covered": False, "why": "x"}
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(s)
