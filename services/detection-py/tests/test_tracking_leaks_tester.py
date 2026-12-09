"""Lane Q (docs/rr/tracking-leaks.md): independent tester's tests (eng-leak-23), written from the spec, not the builder.

Every end-to-end test starts at the real HTTP entrypoints: POST /stores/sync -> POST /stores/snapshot ->
POST /agents/tracking-leaks/detect (with the snapshot's ``tracking.as_of`` and records, as orchestrator-go forwards
them) -> rr_report. The store service comes from ``StoreService.from_env`` (the switch read from the environment); only
its outside world (Shopify, clock, ledger, Compliance) is faked. Unlike a fake that answers every page with every
order, ``WindowShopify`` honours the query's ``created_at:>=`` filter, so a daily read sees a rolling 60-day window as
the real store would. Fake data only.

Tests marked ``xfail(strict=True)`` pin a defect recorded in /home/claude/briefs/tracking-findings.md (id in the
reason): they pass while the defect is there and fail (XPASS) the day it is fixed, so the fix must drop the marker.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost, order, write_secret
from agents import tracking_leaks as tl
from conftest import TEST_SERVICE_TOKEN
from store_connector import service as service_mod
from store_connector import shopify_models as m
from zbm_schema.tracking import Channel, Journey, TrackingRecord, VisitSource

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
SWITCH = "RR_STORE_TRACKING_CHECKS_ENABLED"
AGENT = "tracking-leaks-v1"
DETECT = "/agents/tracking-leaks/detect"
MARK = "QLEAKMARK"                      # planted in every free-text field Shopify could answer with


# ---- fake store data ----------------------------------------------------------------------------------------------

def _z(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def tnode(n: int, created: datetime, *, journey: str = "present", direct: bool = False, channel: str | None = "web",
          test: bool = False, cancelled: bool = False, source: str | None = None, utm: tuple | None = None) -> dict:
    """One order as TRACKING_QUERY answers it. journey: present / absent (ready, no visit) / null / not_ready."""
    summary = None
    if journey != "null":
        summary = {"ready": journey != "not_ready", "firstVisit": None, "lastVisit": None}
        if journey == "present":
            if direct:
                v = {"source": source if source is not None else "direct", "utmParameters": None}
            else:
                u = utm if utm is not None else ("news", "email")
                v = {"source": source if source is not None else "google",
                     "utmParameters": {"source": u[0], "medium": u[1]}}
            summary["lastVisit"] = v
    return {"legacyResourceId": str(700000 + n), "createdAt": _z(created),
            "cancelledAt": _z(created + timedelta(minutes=5)) if cancelled else None, "test": test,
            "sourceName": channel, "customerJourneySummary": summary}


Plan = Callable[[datetime, int], dict]


def series(start: datetime, end: datetime, per_day: int, plan: Plan, *, minute: int = 7,
           first_id: int = 0) -> list[dict]:
    """``per_day`` orders a UTC day, evenly spaced from ``minute`` past midnight, from ``start`` to ``end``, newest
    first. ``plan(t, i)`` -> tnode keyword arguments for the i-th order (placed at ``t``)."""
    out, i = [], first_id
    day = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    step = timedelta(seconds=86400 // per_day)
    while day <= end:
        for k in range(per_day):
            t = day + timedelta(minutes=minute) + k * step
            if start <= t <= end:
                i += 1
                out.append(tnode(i, t, **plan(t, i)))
        day += timedelta(days=1)
    return sorted(out, key=lambda n: n["createdAt"], reverse=True)


def tracked_until(brk: datetime, before: int = 10, after: int = 1) -> Plan:
    """``before`` in 10 orders carry visit data before ``brk``, ``after`` in 10 from it."""
    return lambda t, i: {} if (i % 10) < (before if t < brk else after) else {"journey": "absent"}


def direct_from(brk: datetime, before: int = 2, after: int = 8) -> Plan:
    """Every order tracked; ``before`` in 10 visits direct before ``brk``, ``after`` in 10 from it."""
    return lambda t, i: {"direct": (i % 10) < (before if t < brk else after)}


# ---- a Shopify that honours the read window -----------------------------------------------------------------------

class WindowShopify(FakeShopify):
    """Answers TRACKING_QUERY with the shop's nodes created at or after the query's ``created_at:>=`` bound and not
    after ``now`` (newest first, cursor pages). ``tracking_script``: per tracking request, None (answer normally), an
    httpx.Response, or a function(nodes_page) -> dict (the JSON answer)."""

    def __init__(self, *args, tracking: list, now: datetime, tracking_script: list | None = None, **kw):
        super().__init__(*args, **kw)
        self.tracking = tracking
        self.now = now
        self.tracking_script = list(tracking_script or [])
        self.tracking_requests = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        if body.get("query") != m.TRACKING_QUERY:
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        self.tracking_requests += 1
        v = body["variables"]
        bound = re.fullmatch(r"created_at:>='([0-9T:-]+Z)'", v["q"])
        assert bound, v["q"]
        lo = datetime.fromisoformat(bound.group(1).replace("Z", "+00:00"))
        nodes = [n for n in self.tracking
                 if lo <= datetime.fromisoformat(n["createdAt"].replace("Z", "+00:00")) <= self.now]
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        answer = {"data": {"orders": {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                   "endCursor": f"t:{nxt}" if page else None},
                                      "nodes": page}},
                  "extensions": cost(requested=60, actual=30)}
        step = self.tracking_script.pop(0) if self.tracking_script else None
        if isinstance(step, httpx.Response):
            return step
        if callable(step):
            answer = step(page, answer)
        return self.json(answer)


@pytest.fixture
def make_store(tmp_path, monkeypatch):
    """The production constructor (``StoreService.from_env``) with a faked outside world, installed as api.STORE."""
    def make(nodes: list, *, now: datetime = NOW, switch: str | None = "1", budget: dict | None = None,
             tracking_script: list | None = None, orders: list | None = None):
        monkeypatch.undo()
        fake = WindowShopify(shops={"acme-store": orders if orders is not None else [order(1), order(2)]},
                             tracking=nodes, now=now, tracking_script=tracking_script)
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
        svc.fake, svc.ledger = fake, ledger
        return svc
    return make


@pytest.fixture
def client():
    return TestClient(api.app)


def scan(client: TestClient, now: datetime = NOW) -> dict:
    """What orchestrator-go's RunFullScan does for this agent, then the scan result rr_report reads."""
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap_r = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert snap_r.status_code == 200, snap_r.text
    snap = snap_r.json()
    findings, detect_text = [], ""
    if snap.get("tracking") is not None:
        body = {"client_id": "acme", "as_of": snap["tracking"]["as_of"], "tracking": snap["tracking"]["records"]}
        d = client.post(DETECT, json=body, headers=AUTH)
        assert d.status_code == 200, d.text
        findings, detect_text = d.json()["findings"], d.text
    return {"scan_id": "2" * 32, "client_id": "acme", "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": now.isoformat(), "findings": findings,
            "overlapping_claims": {}, "agents_run": [AGENT], "non_live_data_source": False,
            "ledger_entries_written": len(findings), "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_append_retries": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"], "_snapshot": snap,
            "_sync": r.text, "_snapshot_text": snap_r.text, "_detect": detect_text}


def labels(s: dict) -> list[tuple[str, str, str]]:
    return [(f["entity_id"], f["period_label"], f["finding_id"]) for f in s["findings"]]


def daily_ids(client, make_store, nodes: list, first: datetime, reads: int) -> dict:
    """Run ``reads`` daily scans (as_of = ``first`` + k days) through the real entrypoints; finding ids -> reads."""
    seen: dict = {}
    for k in range(reads):
        now = first + timedelta(days=k)
        make_store(nodes, now=now)
        for f in scan(client, now)["findings"]:
            seen.setdefault((f["entity_id"], f["period_label"], f["finding_id"]), []).append(k)
    return seen


# ---- 1. finding ids across rolling daily reads (Lane L's failure mode) ----------------------------------------------

BREAK = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)


def test_a_midnight_utc_break_keeps_one_id_for_a_month_of_daily_reads(client, make_store):
    """Deterministic shares, break at 00:00 UTC: 30 daily reads from 2 days after the break name one day, one id."""
    nodes = series(BREAK - timedelta(days=90), BREAK + timedelta(days=40), 10, tracked_until(BREAK))
    seen = daily_ids(client, make_store, nodes, BREAK + timedelta(days=2, hours=9), 30)
    assert [k[:2] for k in seen] == [("store-visit-data", "2026-09-01")], seen.keys()
    assert sorted(i for v in seen.values() for i in v) == list(range(30))


@pytest.mark.xfail(strict=True, reason="Q-T1: the named day (and so the finding id) moves between daily reads")
def test_a_break_inside_a_utc_day_keeps_one_id_across_daily_reads(client, make_store):
    """A theme published at 12:00 UTC (or at a US store's local midnight, 07:00/08:00 UTC) leaves one mixed UTC day.
    Whether that day or the next is named depends on how many days follow the break, so a daily scan names
    2026-09-01 on some reads and 2026-09-02 on others: two finding ids for one break."""
    brk = BREAK + timedelta(hours=12)
    nodes = series(BREAK - timedelta(days=90), BREAK + timedelta(days=60), 10, tracked_until(brk))
    seen = daily_ids(client, make_store, nodes, brk + timedelta(days=2), 40)
    assert len(seen) == 1, {k[:2]: (v[0], v[-1], len(v)) for k, v in seen.items()}


def _noisy(seed: int, brk: datetime, per_day: int = 10) -> list[TrackingRecord]:
    """Random order times and a 90% -> 10% visit-data share at ``brk``: what a real store's days look like."""
    rng = random.Random(seed)
    out = []
    for d in range(150):
        day = brk - timedelta(days=80) + timedelta(days=d)
        for _ in range(rng.choice([per_day - 1, per_day, per_day + 1])):
            t = day + timedelta(seconds=rng.randint(0, 86399))
            hit = rng.random() < (0.9 if t < brk else 0.1)
            out.append(TrackingRecord(order_id=f"o{len(out)}", placed_at=t, channel=Channel.WEB,
                                      journey=Journey.PRESENT if hit else Journey.ABSENT,
                                      visit_source=VisitSource.REFERRED if hit else None))
    return out


def _rolling_labels(records: list[TrackingRecord], first: datetime, reads: int) -> dict:
    """The detector over a 60-day window ending at each daily as_of (what each daily sync holds)."""
    seen: dict = {}
    for k in range(reads):
        as_of = first + timedelta(days=k)
        window = [r for r in records if as_of - timedelta(days=60) <= r.placed_at <= as_of]
        for f in tl.detect(window, client_id="acme", as_of=as_of):
            seen.setdefault((f.entity_id, f.period_label, f.finding_id), []).append(k)
    return seen


@pytest.mark.xfail(strict=True, reason="Q-T1: day-to-day noise moves the argmax day; the id changes")
def test_a_clean_midnight_break_in_noisy_data_keeps_one_id():
    """Seed 0: a clean 00:00 UTC break, real-looking noise, 50 daily reads: 2026-09-01 and 2026-08-31 both named."""
    seen = _rolling_labels(_noisy(100, BREAK), BREAK + timedelta(days=1, hours=9), 50)
    assert len(seen) == 1, {k[:2]: (v[0], v[-1], len(v)) for k, v in seen.items()}


@pytest.mark.xfail(strict=True, reason="Q-T1: a gradual decay is reported under a new day/id on many reads")
def test_a_gradual_decay_is_one_finding_not_one_per_read():
    """Visit data fading from 90% to 10% over 40 days: one ongoing problem, but daily reads name many days."""
    rng = random.Random(5)
    out = []
    for d in range(150):
        day = BREAK - timedelta(days=60) + timedelta(days=d)
        for _ in range(10):
            t = day + timedelta(seconds=rng.randint(0, 86399))
            share = max(0.1, 0.9 - 0.8 * max(0.0, (t - BREAK).total_seconds()) / (40 * 86400))
            hit = rng.random() < share
            out.append(TrackingRecord(order_id=f"o{len(out)}", placed_at=t, channel=Channel.WEB,
                                      journey=Journey.PRESENT if hit else Journey.ABSENT,
                                      visit_source=VisitSource.REFERRED if hit else None))
    seen = _rolling_labels(out, BREAK + timedelta(days=10, hours=9), 60)
    assert len(seen) <= 1, sorted(k[1] for k in seen)


# ---- 2. UTC day vs the store's day ----------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="Q-T2: days are UTC; a store off UTC is told a day it changed nothing")
@pytest.mark.parametrize("zone,days_after", [("America/Los_Angeles", 6), ("Asia/Tokyo", 48)])
def test_a_store_is_told_its_own_local_day(zone, days_after):
    """The store changes its theme at local midnight on 2026-09-01 (Los Angeles: 07:00 UTC; Tokyo: 15:00 UTC the
    day before). Read ``days_after`` days later (60-day window): Los Angeles is told 2026-09-02, Tokyo 2026-08-31."""
    brk = datetime(2026, 9, 1, 0, 0, tzinfo=ZoneInfo(zone))
    recs = []
    t = datetime(2026, 7, 1, tzinfo=timezone.utc) + timedelta(minutes=13)
    while t < datetime(2026, 11, 1, tzinfo=timezone.utc):
        hit = (len(recs) % 10) < (9 if t < brk else 1)
        recs.append(TrackingRecord(order_id=f"o{len(recs)}", placed_at=t, channel=Channel.WEB,
                                   journey=Journey.PRESENT if hit else Journey.ABSENT,
                                   visit_source=VisitSource.REFERRED if hit else None))
        t += timedelta(hours=2, minutes=24)
    as_of = datetime(2026, 8, 31, 9, tzinfo=timezone.utc) + timedelta(days=days_after)
    window = [r for r in recs if as_of - timedelta(days=60) <= r.placed_at <= as_of]
    assert [x.period_label for x in tl.detect(window, client_id="acme", as_of=as_of)] == ["2026-09-01"]


def test_timestamps_with_offsets_are_bucketed_by_the_utc_instant():
    """The same instants written with a -07:00 or +09:00 offset give the same finding (spec: UTC days)."""
    def recs(tz) -> list[TrackingRecord]:
        out = []
        t = datetime(2026, 7, 1, 3, tzinfo=timezone.utc)
        while t < datetime(2026, 9, 20, tzinfo=timezone.utc):
            hit = (len(out) % 10) < (9 if t < BREAK else 1)
            out.append(TrackingRecord(order_id=f"o{len(out)}", placed_at=t.astimezone(tz), channel=Channel.WEB,
                                      journey=Journey.PRESENT if hit else Journey.ABSENT,
                                      visit_source=VisitSource.REFERRED if hit else None))
            t += timedelta(hours=2, minutes=24)
        return out
    as_of = datetime(2026, 9, 20, tzinfo=timezone.utc)
    got = {tl.detect(recs(z), client_id="acme", as_of=as_of)[0].finding_id
           for z in (timezone.utc, ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Tokyo"))}
    assert len(got) == 1


# ---- 3. false alarms ------------------------------------------------------------------------------------------------

def test_a_direct_mail_campaign_fires_tq2_but_says_it_may_be_real(client, make_store):
    """Postcards drive typed-in visits (direct) from 20% to 70% for three weeks. Spec "False positives left": TQ-2
    fires; the text must say the data cannot tell this from a tracking change and give no figure."""
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    camp = datetime(2026, 10, 3, tzinfo=timezone.utc)
    make_store(series(now - timedelta(days=59), now, 10, direct_from(camp, 2, 7)), now=now)
    s = scan(client, now)
    assert [(e, p) for e, p, _ in labels(s)] == [("store-direct-share", "2026-10-03")]
    f = s["findings"][0]
    assert f["cause_certainty"] == "uncertain" and f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
    assert "real change in where customers come from" in f["cause_description"]
    assert "cannot tell" in f["cause_description"]


def test_a_seasonal_rise_in_direct_share_below_the_move_is_silent(client, make_store):
    """Holiday traffic: direct share 30% -> 50% (20 points, 1.67x): under the 30-point move, no finding."""
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    make_store(series(now - timedelta(days=59), now, 10, direct_from(datetime(2026, 11, 27, tzinfo=timezone.utc),
                                                                        3, 5)), now=now)
    s = scan(client, now)
    assert s["findings"] == [] and s["store_coverage"]["agents"][AGENT]["covered"] is True


def test_a_traffic_surge_with_unchanged_shares_is_silent(client, make_store):
    """Black-Friday volume (5 -> 20 orders a day) with the same shares: volume alone never fires."""
    now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
    surge = datetime(2026, 11, 27, tzinfo=timezone.utc)
    nodes = (series(now - timedelta(days=59), surge - timedelta(seconds=1), 5, lambda t, i: {"direct": i % 5 == 0})
             + series(surge, now, 20, lambda t, i: {"direct": i % 5 == 0}, first_id=10_000))
    make_store(sorted(nodes, key=lambda n: n["createdAt"], reverse=True), now=now)
    assert scan(client, now)["findings"] == []


def _stationary(seed: int, per_day: int, p: float, as_of: datetime) -> list[TrackingRecord]:
    rng = random.Random(seed)
    out = []
    for back in range(60, -1, -1):
        d0 = datetime(as_of.year, as_of.month, as_of.day, tzinfo=timezone.utc) - timedelta(days=back)
        for _ in range(rng.choice([per_day - 1, per_day, per_day + 1])):
            t = d0 + timedelta(seconds=rng.randint(0, 86399))
            if as_of - timedelta(days=60) <= t <= as_of:
                hit = rng.random() < p
                out.append(TrackingRecord(order_id=f"o{len(out)}", placed_at=t, channel=Channel.WEB,
                                          journey=Journey.PRESENT if hit else Journey.ABSENT,
                                          visit_source=VisitSource.REFERRED if hit else None))
    return out


STATIONARY_SEED = 8                    # 5 of seeds 0-299 fire (1.7% of steady stores on one read)


@pytest.mark.xfail(strict=True, reason="Q-T3: no significance test; a steady small store is told its tracking broke")
def test_a_steady_small_store_gets_no_break():
    """2 web orders a day, 55% with visit data every day (no change at all). Seeded: the noise alone passes every
    guard on one day."""
    as_of = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    recs = _stationary(STATIONARY_SEED, 2, 0.55, as_of)
    assert tl.detect(recs, client_id="acme", as_of=as_of) == []


# ---- 4. small stores at the guard edges, through the entrypoints ----------------------------------------------------

def _edge_store(base: int, recent: int, recent_days: int, now: datetime) -> list[dict]:
    """``base`` web orders all tracked in the 28 days before D, then ``recent`` untracked over ``recent_days``
    days from D (D = now's day - recent_days + 1), at 01:00 + i minutes."""
    d = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=recent_days - 1)
    out = [tnode(i, d - timedelta(days=28 - (i % 28), minutes=-60 - i)) for i in range(base)]
    out += [tnode(1000 + i, d + timedelta(days=i % recent_days, hours=1, minutes=i), journey="absent")
            for i in range(recent)]
    return sorted(out, key=lambda n: n["createdAt"], reverse=True)


@pytest.mark.parametrize("base,recent,days,found", [
    (30, 20, 3, True),          # every guard at its minimum
    (29, 20, 3, False),         # one baseline order short
    (30, 19, 3, False),         # one recent order short
    (30, 20, 2, False),         # two days after the break
])
def test_guard_edges_end_to_end(client, make_store, base, recent, days, found):
    now = datetime(2026, 10, 24, 23, 0, tzinfo=timezone.utc)
    make_store(_edge_store(base, recent, days, now), now=now)
    s = scan(client, now)
    assert bool(s["findings"]) is found
    row = s["store_coverage"]["agents"][AGENT]
    assert row["covered"] is found                     # nothing else in the read is judgeable
    if not found:
        assert s["store_coverage"]["tracking"]["reason_not_judged"] == "too_few_orders"
        assert "Tracking and attribution breaks | NOT COVERED" in rr_report.render_markdown(rr_report.build_report(s))


# ---- 5. missed breaks -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("days_ago", [45, 30, 28, 8, 7, 3])
def test_a_break_anywhere_in_the_window_with_enough_orders_is_found(client, make_store, days_ago):
    """10 web orders a day: a break 45 days ago (its baseline only 15 days inside the window), at the 28-day edge,
    on the tail's first day (7) and 3 days ago (the minimum number of days after it) is named on its own day."""
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    brk = datetime(2026, 10, 24, tzinfo=timezone.utc) - timedelta(days=days_ago - 1)
    make_store(series(now - timedelta(days=90), now, 10, tracked_until(brk)), now=now)
    s = scan(client, now)
    assert [(e, p) for e, p, _ in labels(s)] == [("store-visit-data", brk.date().isoformat())]


@pytest.mark.xfail(strict=True, reason="Q-T1: a fresh break is first named on the day BEFORE it, then moves")
def test_a_break_two_days_old_is_not_named_on_a_day_before_it(client, make_store):
    """Break 2026-10-23 00:00 UTC, read 2026-10-24 12:00: the break day itself cannot be judged yet (3 days needed),
    but 2026-10-22 (fully tracked) passes every guard because its 'since' mixes one good day with the bad ones; the
    client is told the tracking broke on a day it did not, and the next read names another day (a new id)."""
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    brk = datetime(2026, 10, 23, tzinfo=timezone.utc)
    make_store(series(now - timedelta(days=59), now, 10, tracked_until(brk)), now=now)
    assert [p for _, p, _ in labels(scan(client, now))] in ([], ["2026-10-23"])


def test_a_partial_break_of_half_is_found_and_a_third_is_not(client, make_store):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    brk = datetime(2026, 10, 10, tzinfo=timezone.utc)
    make_store(series(now - timedelta(days=59), now, 10, tracked_until(brk, 10, 5)), now=now)
    assert [p for _, p, _ in labels(scan(client, now))] == ["2026-10-10"]
    make_store(series(now - timedelta(days=59), now, 10, tracked_until(brk, 9, 6)), now=now)
    assert scan(client, now)["findings"] == []


def test_exactly_half_and_exactly_30_points_is_a_break(client, make_store):
    """60% -> 30% of web orders with visit data: exactly half and exactly 30 points (both 'at most' / 'at least').
    Read at midnight so every day is whole and every share is exact."""
    now = datetime(2026, 10, 24, 0, 0, tzinfo=timezone.utc)
    brk = datetime(2026, 10, 10, tzinfo=timezone.utc)
    make_store(series(now - timedelta(days=59), now, 10, tracked_until(brk, 6, 3)), now=now)
    assert [p for _, p, _ in labels(scan(client, now))] == ["2026-10-10"]


def test_a_break_that_recovered_four_days_ago_is_not_reported(client, make_store):
    """Broken 2026-10-05 to 2026-10-19, fixed from 2026-10-20: 'since' is still under half overall, but the last
    seven days are mostly tracked again, so the break is not ongoing (spec: tail guard; TQ-5 not built)."""
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    brk, fixed = datetime(2026, 10, 5, tzinfo=timezone.utc), datetime(2026, 10, 20, tzinfo=timezone.utc)
    make_store(series(now - timedelta(days=59), now, 10,
                      lambda t, i: {} if t < brk or t >= fixed or i % 10 == 0 else {"journey": "absent"}), now=now)
    s = scan(client, now)
    assert s["findings"] == [] and s["store_coverage"]["agents"][AGENT]["covered"] is True


# ---- 6. no text leaves the parser ------------------------------------------------------------------------------------

def _marked(t: datetime, i: int) -> dict:
    src = [f"{MARK}-src", f"https://evil.example.com/?email=a{MARK}@example.com", f"{MARK} jane doe"][i % 3]
    return {"source": src, "utm": (f"{MARK}-utm-src", f"{MARK}-utm-med")} if i % 2 else \
        {"direct": True, "source": src}


def test_no_source_utm_or_url_text_reaches_any_output(client, make_store, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    brk = datetime(2026, 10, 10, tzinfo=timezone.utc)
    nodes = series(now - timedelta(days=59), now, 10,
                   lambda t, i: _marked(t, i) if t < brk or i % 10 == 0 else {"journey": "absent"})
    svc = make_store(nodes, now=now)
    s = scan(client, now)
    assert s["findings"], "the planted break must be found for this test to mean anything"
    rep = rr_report.build_report(s)
    out = capsys.readouterr()
    texts = [s["_sync"], s["_snapshot_text"], s["_detect"], json.dumps(svc.ledger.events),
             json.dumps(svc.status("acme")), json.dumps(rep), rr_report.render_markdown(rep), caplog.text,
             out.out, out.err]
    for text in texts:
        assert MARK not in text and "example.com" not in text and "jane" not in text


def test_a_refused_answer_carrying_text_leaks_none_of_it(client, make_store, caplog, capsys):
    """An answer whose visit has an unrequested URL field is refused; its text appears nowhere (logs included)."""
    caplog.set_level(logging.DEBUG)

    def poison(page, answer):
        page[0]["customerJourneySummary"] = {"ready": True, "firstVisit": None, "lastVisit": {
            "source": f"{MARK}-s", "utmParameters": None, "landingPage": f"https://x.example.com/?e={MARK}@example.com"}}
        return answer
    svc = make_store(series(NOW - timedelta(days=59), NOW, 6, lambda t, i: {}), tracking_script=[poison])
    s = scan(client)
    assert s["store_coverage"]["tracking"] == {"read_failed": "STORE_RESPONSE_INVALID"}
    out = capsys.readouterr()
    for text in (s["_sync"], s["_snapshot_text"], json.dumps(svc.ledger.events), caplog.text, out.out, out.err):
        assert MARK not in text and "example.com" not in text


def test_records_hold_only_the_four_categories_and_a_shopify_order_id(client, make_store):
    make_store(series(NOW - timedelta(days=59), NOW, 6, _marked))
    recs = scan(client)["_snapshot"]["tracking"]["records"]
    assert recs and all(set(r) == {"order_id", "placed_at", "channel", "journey", "visit_source"} for r in recs)
    assert all(re.fullmatch(r"shopify-order-[0-9]+", r["order_id"]) for r in recs)


# ---- 7. malformed answers and cost / throttle failures are NOT COVERED, never covered --------------------------------

def _err(code: str):
    return lambda page, answer: {"errors": [{"message": "x", "extensions": {"code": code}}], "extensions": cost()}


def _set(path: tuple, value):
    def f(page, answer):
        if not page:
            return answer
        node = page[0]
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = value
        return answer
    return f


def _many(step, n: int = 12) -> list:
    return [step] * n


@pytest.mark.parametrize("script,code", [
    ([_set(("customerJourneySummary", "ready"), None)], "STORE_RESPONSE_INVALID"),
    ([_set(("createdAt",), "2026-10-20T10:00:00")], "STORE_RESPONSE_INVALID"),          # no offset
    ([_set(("legacyResourceId",), "gid://shopify/Order/1")], "STORE_RESPONSE_INVALID"),
    ([_set(("test",), "false")], "STORE_RESPONSE_INVALID"),
    ([_set(("customerJourneySummary", "lastVisit", "source"), "x" * 300)], "STORE_RESPONSE_INVALID"),
    ([lambda p, a: {"data": None, "extensions": cost()}], "STORE_RESPONSE_INVALID"),
    ([lambda p, a: {**a, "errors": [{"message": "partial", "extensions": {"code": "SOMETHING"}}]}],
     "STORE_RESPONSE_INVALID"),                                                            # data with errors
    ([lambda p, a: {"data": {"orders": {"pageInfo": {"hasNextPage": True, "endCursor": None}, "nodes": p}}}],
     "STORE_RESPONSE_INVALID"),                                                            # cursor does not advance
    ([httpx.Response(200, content=b"<html>", headers={"content-type": "text/html",
                                                      "x-shopify-api-version": m.API_VERSION})],
     "STORE_RESPONSE_INVALID"),
    ([httpx.Response(200, content=b"{}", headers={"content-type": "application/json",
                                                  "x-shopify-api-version": "2099-01"})], "STORE_API_VERSION_MISMATCH"),
    (_many(_err("THROTTLED")), "STORE_THROTTLED"),
    (_many(_err("MAX_COST_EXCEEDED")), "STORE_QUERY_TOO_COSTLY"),
    (_many(httpx.Response(503, content=b"")), "STORE_UNAVAILABLE"),
    ([httpx.Response(403, content=b"")], "STORE_AUTH_REFUSED"),
])
def test_a_bad_tracking_answer_is_not_covered_and_the_orders_read_stands(client, make_store, script, code):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    svc = make_store(series(now - timedelta(days=59), now, 10, tracked_until(datetime(2026, 10, 10,
                                                                                       tzinfo=timezone.utc))),
                     now=now, tracking_script=script)
    s = scan(client, now)
    cov = s["store_coverage"]
    assert cov["tracking"] == {"read_failed": code}
    assert cov["agents"][AGENT]["covered"] is False and code in cov["agents"][AGENT]["why"]
    assert s["findings"] == [] and "tracking" not in s["_snapshot"]
    assert cov["agents"]["discount-misuse-v1"]["covered"] is True and len(s["_snapshot"]["orders"]) == 2
    done = next(e for e in svc.ledger.events if e["event_type"] == "rr_store_read_completed")["payload"]
    assert done["tracking"] == {"read_failed": code}
    rep = rr_report.build_report(s)
    assert next(a for a in rep["agents"] if a["agent_id"] == AGENT)["covered"] is False


@pytest.mark.xfail(strict=True, reason="Q-T4: an answer missing a requested field is accepted as 'no visit data'")
def test_an_answer_missing_the_requested_journey_field_is_refused_not_read_as_a_break(client, make_store):
    """The newest pages come back without ``customerJourneySummary`` at all (not null: absent). The parser fills
    the default (None = no visit data), so a malformed answer becomes a TQ-1 'break' on a covered row."""
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)

    def drop(page, answer):
        for n in page:
            n.pop("customerJourneySummary", None)
        return answer
    make_store(series(now - timedelta(days=59), now, 10, lambda t, i: {}), now=now,
               tracking_script=[drop] * 4)              # the 200 newest orders (20 days)
    s = scan(client, now)
    assert s["store_coverage"]["tracking"].get("read_failed") == "STORE_RESPONSE_INVALID", labels(s)


@pytest.mark.xfail(strict=True, reason="Q-T5: a conflicting duplicate in the tracking answer fails the WHOLE sync")
def test_a_conflicting_duplicate_in_the_tracking_answer_loses_only_the_tracking_check(client, make_store):
    """Shopify answers one order twice with different visit data (e.g. its journey became ready between two pages).
    Spec: a failed tracking read leaves the orders read standing. Actual: ``_unique`` raises inside ``_build`` and
    the whole sync answers 502 STORE_RESPONSE_INVALID; the discount check's orders are lost too."""
    nodes = series(NOW - timedelta(days=59), NOW, 6, lambda t, i: {})
    twin = dict(nodes[-1], customerJourneySummary=None)
    make_store(nodes + [twin])
    s = scan(client)
    assert s["store_coverage"]["agents"][AGENT]["covered"] is False and len(s["_snapshot"]["orders"]) == 2


def test_a_read_cut_by_the_cost_budget_says_so_in_the_report(client, make_store):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    make_store(series(now - timedelta(days=59), now, 10, lambda t, i: {}), now=now, budget={"max_cost_points": 1000},
               orders=[order(i) for i in range(1, 171)])  # 17 order pages x 50 points; then 30 a tracking page
    s = scan(client, now)
    tc = s["store_coverage"]["tracking"]
    assert tc["truncated_by"] == "cost_budget" and tc["read_failed"] is None
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "Its read stopped at the cost budget limit." in md


# ---- 8. switch parity and idempotency -------------------------------------------------------------------------------

def _without_tracking(snap: dict) -> dict:
    cov = {k: v for k, v in snap["coverage"].items() if k != "tracking"}
    cov["agents"] = {k: v for k, v in cov["agents"].items() if k != AGENT}
    return {"orders": snap["orders"], "coverage": cov, "client_id": snap["client_id"],
            "data_source": snap["data_source"]}


@pytest.mark.parametrize("script", [None, [httpx.Response(403, content=b"")]])
def test_switching_on_changes_nothing_but_the_tracking_parts(client, make_store, script):
    nodes = series(NOW - timedelta(days=59), NOW, 6, lambda t, i: {})
    make_store(nodes, switch=None)
    off = scan(client)
    make_store(nodes, tracking_script=script)
    on = scan(client)
    assert _without_tracking(on["_snapshot"]) == _without_tracking(off["_snapshot"])
    assert set(on["_snapshot"]) - set(off["_snapshot"]) <= {"tracking"}


def test_the_same_read_twice_gives_the_same_snapshot_and_findings(client, make_store):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    nodes = series(now - timedelta(days=59), now, 10, tracked_until(datetime(2026, 10, 10, tzinfo=timezone.utc)))
    make_store(nodes, now=now)
    a = scan(client, now)
    b = scan(client, now)
    assert a["_snapshot_text"] == b["_snapshot_text"]
    strip = [{k: v for k, v in f.items() if k != "detected_at"} for f in a["findings"]]
    assert strip == [{k: v for k, v in f.items() if k != "detected_at"} for f in b["findings"]] and strip
    recs = a["_snapshot"]["tracking"]["records"]
    body = {"client_id": "acme", "as_of": a["_snapshot"]["tracking"]["as_of"],
            "tracking": list(reversed(recs)) + recs[:50]}           # shuffled order, exact repeats
    again = client.post(DETECT, json=body, headers=AUTH)
    assert again.status_code == 200
    assert [f["finding_id"] for f in again.json()["findings"]] == [f["finding_id"] for f in a["findings"]]


def test_the_detect_route_does_not_echo_record_text_on_refusal(client):
    """A refused body (a conflicting duplicate) answers 422 naming the index, without echoing the records back."""
    rec = {"order_id": "shopify-order-1", "placed_at": "2026-10-01T00:00:00Z", "channel": "web",
           "journey": "present", "visit_source": "referred"}
    body = {"client_id": "acme", "as_of": "2026-10-24T00:00:00Z",
            "tracking": [rec, {**rec, "visit_source": "direct_unknown"}]}
    r = client.post(DETECT, json=body, headers=AUTH)
    assert r.status_code == 422
    assert "referred" not in r.text and "direct_unknown" not in r.text


def test_store_day_bucketing_helper_is_pure():
    """Guard for the tests above: tl._utc_day is the bucket the spec names."""
    t = datetime(2026, 9, 1, 0, 30, tzinfo=ZoneInfo("Asia/Tokyo"))
    assert tl._utc_day(t) == date(2026, 8, 31)
