"""Lane Q builder fixes for the independent tester's findings Q-T1..Q-T6 (eng-leak-23, Dec 9 2026; findings in
/home/claude/briefs/tracking-findings.md, spec docs/rr/tracking-leaks.md).

Regressions run from the real entrypoints wherever the defect lives there: POST /stores/sync (a fake Shopify that
honours the query's ``created_at:>=`` bound, so each daily read sees a rolling 60-day window) -> POST /stores/snapshot
-> POST /agents/tracking-leaks/detect (with the snapshot's ``tracking.as_of``, ``store_timezone`` and records, as
orchestrator-go forwards them) -> rr_report. Sweeps over many seeds call the detector on the same rolling windows
directly (the route adds nothing to the judgement; ``test_route_and_detector_agree`` pins that). Fake data only.
"""

from __future__ import annotations

import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, order, write_secret
from agents import tracking_leaks as tl
from conftest import TEST_SERVICE_TOKEN
from store_connector import service as service_mod
from test_tracking_leaks_tester import (BREAK, WindowShopify, _noisy, _rolling_labels, _stationary, direct_from,
                                        series, tnode, tracked_until)
from zbm_schema.tracking import Channel, Journey, TrackingRecord, VisitSource

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
SWITCH = "RR_STORE_TRACKING_CHECKS_ENABLED"
AGENT = "tracking-leaks-v1"
DETECT = "/agents/tracking-leaks/detect"


# ---- the real entrypoints with a faked outside world ----------------------------------------------------------------

@pytest.fixture
def store(tmp_path, monkeypatch):
    """``StoreService.from_env`` (switch on) installed as api.STORE; ``extra`` goes into the connection entry (e.g.
    ``store_timezone``); ``script`` is WindowShopify's per-tracking-request script."""
    def make(nodes: list, *, now: datetime = NOW, extra: dict | None = None, script: list | None = None):
        monkeypatch.undo()
        fake = WindowShopify(shops={"acme-store": [order(1), order(2)]}, tracking=nodes, now=now,
                             tracking_script=script)
        entry = {**conn("acme", "acme-store", write_secret(tmp_path, "tok-acme", TOKEN)), **(extra or {})}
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
        svc = service_mod.StoreService.from_env({SWITCH: "1"})
        monkeypatch.setattr(api, "STORE", svc)
        svc.fake, svc.ledger = fake, ledger
        return svc
    return make


@pytest.fixture
def client():
    return TestClient(api.app)


def scan(client: TestClient, now: datetime = NOW) -> dict:
    """sync -> snapshot -> detect (what orchestrator-go's RunFullScan forwards) -> the scan result rr_report reads."""
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    findings = []
    if snap.get("tracking") is not None:
        t = snap["tracking"]
        body = {"client_id": "acme", "as_of": t["as_of"], "tracking": t["records"]}
        if "store_timezone" in t:
            body["store_timezone"] = t["store_timezone"]
        d = client.post(DETECT, json=body, headers=AUTH)
        assert d.status_code == 200, d.text
        findings = d.json()["findings"]
    return {"scan_id": "3" * 32, "client_id": "acme", "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": now.isoformat(), "findings": findings,
            "overlapping_claims": {}, "agents_run": [AGENT], "non_live_data_source": False,
            "ledger_entries_written": len(findings), "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_append_retries": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"], "_snapshot": snap}


def daily(client, store, nodes: list, first: datetime, reads: int, **kw) -> dict:
    """``reads`` daily scans from ``first``: {(entity, day, finding id): [read indexes]}."""
    seen: dict = {}
    for k in range(reads):
        now = first + timedelta(days=k)
        store(nodes, now=now, **kw)
        for f in scan(client, now)["findings"]:
            seen.setdefault((f["entity_id"], f["period_label"], f["finding_id"]), []).append(k)
    return seen


def nodes_of(records: list[TrackingRecord]) -> list[dict]:
    """Tracking records as TRACKING_QUERY answers them (newest first)."""
    out = [tnode(i, r.placed_at, journey="present" if r.journey == Journey.PRESENT else "absent")
           for i, r in enumerate(records)]
    return sorted(out, key=lambda n: n["createdAt"], reverse=True)


def _own_day_share(cause: str) -> Fraction:
    """The named day's own share from the finding's text ('... showed the change (h of n)')."""
    head = cause.split("showed the change (", 1)[1].split(")", 1)[0]
    h, n = head.split(" of ")
    return Fraction(int(h), int(n))


# ---- Q-T1: one id per break across daily reads ------------------------------------------------------------------

def test_qt1_a_break_inside_a_utc_day_keeps_one_id_for_40_daily_reads(client, store):
    """Tester sequence (a): break at 12:00 UTC, 40 daily 60-day reads. Before: 2026-09-01 on 9 reads, 2026-09-02 on
    31 (two ids). Now: one id from the first read that can judge it (read 0 has only 1.5 days after 2026-09-02) to
    the last; the mixed day is not named (its own share had not moved by the full test)."""
    brk = BREAK + timedelta(hours=12)
    nodes = series(BREAK - timedelta(days=90), BREAK + timedelta(days=60), 10, tracked_until(brk))
    seen = daily(client, store, nodes, brk + timedelta(days=2), 40)
    assert [k[:2] for k in seen] == [("store-visit-data", "2026-09-02")], seen.keys()
    assert next(iter(seen.values())) == list(range(1, 40))


@pytest.mark.parametrize("seed", range(8))
def test_qt1_noisy_midnight_breaks_keep_one_id_over_50_daily_reads(seed):
    """Tester probe (b): seeds 0-7 of a clean 00:00 UTC break in noisy data (random times, 90% -> 10%), 50 daily
    60-day reads. Before: 5 of 8 seeds gave 2-4 ids. Now: one id, on the break day, on every read."""
    seen = _rolling_labels(_noisy(seed, BREAK), BREAK + timedelta(days=1, hours=9), 50)
    assert [k[:2] for k in seen] == [("store-visit-data", "2026-09-01")], seen.keys()


def test_qt1_the_pinned_noisy_seed_through_the_entrypoints(client, store):
    """Tester's pinned seed (100), 50 daily reads through sync -> snapshot -> detect: one id, the break day."""
    nodes = nodes_of(_noisy(100, BREAK))
    seen = daily(client, store, nodes, BREAK + timedelta(days=1, hours=9), 50)
    assert [k[:2] for k in seen] == [("store-visit-data", "2026-09-01")], seen.keys()


def test_qt1_a_two_day_old_break_is_never_named_on_a_day_before_it(client, store):
    """Tester sequence (d): break 2026-10-23 00:00 UTC. Read 2026-10-24 12:00: nothing (the break day cannot be
    judged yet; 2026-10-22, fully tracked, is never named). Every later daily read: 2026-10-23, one id."""
    brk = datetime(2026, 10, 23, tzinfo=timezone.utc)
    nodes = series(brk - timedelta(days=70), brk + timedelta(days=20), 10, tracked_until(brk))
    seen = daily(client, store, nodes, datetime(2026, 10, 24, 12, tzinfo=timezone.utc), 15)
    assert [k[:2] for k in seen] == [("store-visit-data", "2026-10-23")], seen.keys()
    assert next(iter(seen.values())) == list(range(1, 15))


def test_qt1_when_the_onset_rolls_out_of_the_read_the_break_goes_silent_never_relabelled(client, store):
    """Lane L's LL11-F5 failure mode: reads continue until the onset's own baseline has left the 60-day read. The
    break keeps its one id while the onset can be judged, then nothing is reported; it is never re-named under a
    day inside the break (whose baseline would hold broken days)."""
    nodes = series(BREAK - timedelta(days=90), BREAK + timedelta(days=80), 10, tracked_until(BREAK))
    seen = daily(client, store, nodes, BREAK + timedelta(days=3, hours=12), 66)
    assert [k[:2] for k in seen] == [("store-visit-data", "2026-09-01")], seen.keys()
    reads = next(iter(seen.values()))
    assert reads == list(range(reads[-1] + 1)) and 50 <= len(reads) < 66     # one run from the first read, then off


@pytest.mark.parametrize("seed", range(6))
def test_qt1_a_noisy_break_never_names_a_day_whose_own_orders_had_not_moved(seed):
    """Over 60 rolling reads of noisy breaks (5 orders a day, random hour): one id at most, and the named day's own
    share is at most half the baseline's and 30+ points below it (a fully tracked day is never named)."""
    brk = BREAK + timedelta(hours=random.Random(seed).randint(0, 23))
    rng = random.Random(seed)
    recs = []
    for d in range(160):
        day = BREAK - timedelta(days=90) + timedelta(days=d)
        for _ in range(rng.choice([4, 5, 6])):
            t = day + timedelta(seconds=rng.randint(0, 86399))
            hit = rng.random() < (0.9 if t < brk else 0.1)
            recs.append(TrackingRecord(order_id=f"o{len(recs)}", placed_at=t, channel=Channel.WEB,
                                       journey=Journey.PRESENT if hit else Journey.ABSENT,
                                       visit_source=VisitSource.REFERRED if hit else None))
    named = set()
    for k in range(60):
        as_of = BREAK + timedelta(days=3 + k, hours=12)
        window = [r for r in recs if as_of - timedelta(days=60) <= r.placed_at <= as_of]
        for f in tl.detect(window, client_id="acme", as_of=as_of):
            named.add(f.finding_id)
            assert _own_day_share(f.cause_description) <= Fraction(9, 20)       # at most half of a 90% baseline
    assert len(named) <= 1


# ---- Q-T2: store days in the store's registered zone ----------------------------------------------------------------

LA_BREAK = datetime(2026, 9, 1, 7, 0, tzinfo=timezone.utc)          # 2026-09-01 00:00 in Los Angeles (PDT)


def _hourly_la_break() -> list[dict]:
    """One web order an hour (at :20); 60% carry visit data before the store's local midnight of 2026-09-01, 20%
    after. The UTC day 2026-09-01 mixes 7 hours before with 17 after (about 32%: not half of 60%), so UTC days would
    name 2026-09-02; the store's own day 2026-09-01 is wholly after the change."""
    out, t, i = [], datetime(2026, 6, 20, 0, 20, tzinfo=timezone.utc), 0
    while t < datetime(2026, 10, 20, tzinfo=timezone.utc):
        tracked = (i % 5) < (3 if t < LA_BREAK else 1)
        out.append(tnode(i, t, journey="present" if tracked else "absent"))
        t, i = t + timedelta(hours=1), i + 1
    return sorted(out, key=lambda n: n["createdAt"], reverse=True)


def test_qt2_a_registered_zone_names_the_stores_own_day_end_to_end(client, store):
    now = datetime(2026, 9, 20, 12, tzinfo=timezone.utc)
    store(_hourly_la_break(), now=now, extra={"store_timezone": "America/Los_Angeles"})
    s = scan(client, now)
    assert s["_snapshot"]["tracking"]["store_timezone"] == "America/Los_Angeles"
    tc = s["store_coverage"]["tracking"]
    assert (tc["store_timezone"], tc["timezone_source"], tc["timezone_resolved"]) == \
        ("America/Los_Angeles", "registration", True)
    assert [(f["entity_id"], f["period_label"]) for f in s["findings"]] == [("store-visit-data", "2026-09-01")]
    assert "store's days (America/Los_Angeles)" in s["findings"][0]["cause_description"]
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "Days are the store's days in America/Los_Angeles (registered for the store)." in md
    # the same records judged in UTC days name another day: the zone, not the onset rule, gives the store its day
    t = s["_snapshot"]["tracking"]
    utc = client.post(DETECT, json={"client_id": "acme", "as_of": t["as_of"], "tracking": t["records"]},
                      headers=AUTH).json()["findings"]
    assert [f["period_label"] for f in utc] == ["2026-09-02"]


def test_qt2_no_registered_zone_means_utc_days_and_says_so(client, store):
    now = datetime(2026, 9, 20, 12, tzinfo=timezone.utc)
    store(_hourly_la_break(), now=now)
    s = scan(client, now)
    assert s["_snapshot"]["tracking"]["store_timezone"] == "UTC"
    assert s["store_coverage"]["tracking"]["timezone_source"] == "default_utc"
    assert [f["period_label"] for f in s["findings"]] == ["2026-09-02"]
    assert "Days are the store's days in UTC (none registered)." in rr_report.render_markdown(
        rr_report.build_report(s))


@pytest.mark.parametrize("zone,reason", [("Mars/Olympus_Mons", "timezone_unresolved"), ("localtime", "timezone_unresolved"),
                                         ("../etc/passwd", "timezone_malformed"), (5, "timezone_malformed")])
def test_qt2_an_unusable_zone_is_not_covered_and_nothing_is_read(client, store, zone, reason):
    now = datetime(2026, 9, 20, 12, tzinfo=timezone.utc)
    svc = store(_hourly_la_break(), now=now, extra={"store_timezone": zone})
    s = scan(client, now)
    assert svc.fake.tracking_requests == 0 and "tracking" not in s["_snapshot"] and s["findings"] == []
    row = s["store_coverage"]["agents"][AGENT]
    assert row["covered"] is False and "time zone" in row["why"]
    assert s["store_coverage"]["tracking"]["reason_not_judged"] == reason
    assert s["store_coverage"]["agents"]["discount-misuse-v1"]["covered"] is True    # the orders read stands
    assert "../etc" not in json.dumps(s["_snapshot"])
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "Tracking and attribution breaks | NOT COVERED" in md and "registered time zone cannot be used" in md


@pytest.mark.parametrize("zone", ["Mars/Olympus_Mons", "localtime", "../x", "", "a" * 65])
def test_qt2_the_route_refuses_a_zone_it_cannot_resolve(client, zone):
    body = {"client_id": "acme", "as_of": "2026-10-24T00:00:00Z", "tracking": [], "store_timezone": zone}
    assert client.post(DETECT, json=body, headers=AUTH).status_code == 422


def test_qt2_days_never_follow_the_servers_local_zone():
    """The process zone (TZ) changes nothing: days are the store's (UTC by default), never the server's."""
    recs = _noisy(3, BREAK)
    as_of = BREAK + timedelta(days=20)
    before = [f.finding_id for f in tl.detect(recs, client_id="acme", as_of=as_of)]
    old = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "Pacific/Kiritimati"
        time.tzset()
        assert [f.finding_id for f in tl.detect(recs, client_id="acme", as_of=as_of)] == before
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()
    assert before


# ---- Q-T3: steady stores are not told their tracking broke ---------------------------------------------------------

def _steady(seed: int, per_day: int, p: float, *, direct: bool = False) -> list[TrackingRecord]:
    """120 days of a store whose share never changes (per_day - 1 .. per_day + 1 orders a day, random times)."""
    rng = random.Random(seed)
    out = []
    for d in range(120):
        day = datetime(2026, 7, 1, tzinfo=timezone.utc) + timedelta(days=d)
        for _ in range(rng.choice([per_day - 1, per_day, per_day + 1])):
            t = day + timedelta(seconds=rng.randint(0, 86399))
            hit = rng.random() < p
            if direct:
                out.append(TrackingRecord(order_id=f"o{len(out)}", placed_at=t, channel=Channel.WEB,
                                          journey=Journey.PRESENT,
                                          visit_source=VisitSource.DIRECT_UNKNOWN if hit else VisitSource.REFERRED))
            else:
                out.append(TrackingRecord(order_id=f"o{len(out)}", placed_at=t, channel=Channel.WEB,
                                          journey=Journey.PRESENT if hit else Journey.ABSENT,
                                          visit_source=VisitSource.REFERRED if hit else None))
    return out


def test_qt3_the_testers_steady_stores_get_no_finding_on_one_read():
    """Tester's simulation: seeds 0-299, 2 web orders a day, 55% with visit data every day. Before: 5 fired."""
    as_of = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    assert sum(bool(tl.detect(_stationary(s, 2, 0.55, as_of), client_id="acme", as_of=as_of))
               for s in range(300)) == 0


@pytest.mark.parametrize("per_day,p,direct", [(2, 0.55, False), (3, 0.55, False), (2, 0.3, True)])
def test_qt3_steady_small_stores_get_no_finding_over_30_daily_reads(per_day, p, direct):
    """60 steady stores each, 30 daily rolling 60-day reads. Before: 3, 5 and 4 of 60 stores got a finding."""
    first = datetime(2026, 7, 1, tzinfo=timezone.utc) + timedelta(days=61, hours=12)
    fired = []
    for s in range(60):
        recs = _steady(1000 + s, per_day, p, direct=direct)
        for k in range(30):
            as_of = first + timedelta(days=k)
            window = [r for r in recs if as_of - timedelta(days=60) <= r.placed_at <= as_of]
            if tl.detect(window, client_id="acme", as_of=as_of):
                fired.append((s, k))
    assert fired == []


def test_qt3_a_steady_two_a_day_store_through_the_entrypoints(client, store):
    """Seed 8 of the tester (one of the five that fired), 30 daily reads through the real entrypoints: no finding,
    and the row stays covered (the store was judged, the move was not significant)."""
    recs = _steady(8, 2, 0.55)
    first = datetime(2026, 7, 1, tzinfo=timezone.utc) + timedelta(days=61, hours=12)
    assert daily(client, store, nodes_of(recs), first, 30) == {}
    store(nodes_of(recs), now=first)
    assert scan(client, first)["store_coverage"]["agents"][AGENT]["covered"] is True


def test_qt3_the_significance_guard_is_exact_at_z_4():
    """z^2 = 16 exactly at 40/80 (50%) vs 5/40 (12.5%): significant; 6/40 is not. Fractions, no float."""
    assert tl._significant(tl.Tally(80, 40), tl.Tally(40, 5), True) is True
    assert tl._significant(tl.Tally(80, 40), tl.Tally(40, 6), True) is False
    assert tl._significant(tl.Tally(40, 5), tl.Tally(80, 40), False) is True        # the same test, rising
    assert tl._significant(tl.Tally(80, 40), tl.Tally(40, 5), False) is False       # wrong direction
    assert tl._significant(tl.Tally(80, 80), tl.Tally(40, 40), True) is False       # no move, pooled share 1


def test_qt3_the_guard_keeps_the_minimum_real_break_firing(client, store):
    """30 baseline orders all tracked, then 20 untracked over 3 days (the spec's minimum): z about 7, fires."""
    now = datetime(2026, 10, 24, 23, tzinfo=timezone.utc)
    d = datetime(2026, 10, 22, tzinfo=timezone.utc)
    nodes = [tnode(i, d - timedelta(days=28 - (i % 28), minutes=-60 - i)) for i in range(30)]
    nodes += [tnode(1000 + i, d + timedelta(days=i % 3, hours=1, minutes=i), journey="absent") for i in range(20)]
    store(sorted(nodes, key=lambda n: n["createdAt"], reverse=True), now=now)
    assert [f["period_label"] for f in scan(client, now)["findings"]] == ["2026-10-22"]


# ---- Q-T4: a requested field left out is refused, not read as "no visit data" ---------------------------------------

def _drop(path: tuple):
    def f(page, answer):
        for n in page:
            node = n
            for k in path[:-1]:
                node = node.get(k) if isinstance(node, dict) else None
            if isinstance(node, dict):
                node.pop(path[-1], None)
        return answer
    return f


@pytest.mark.parametrize("path", [("customerJourneySummary",), ("sourceName",), ("cancelledAt",),
                                  ("customerJourneySummary", "firstVisit"), ("customerJourneySummary", "lastVisit"),
                                  ("customerJourneySummary", "lastVisit", "source"),
                                  ("customerJourneySummary", "lastVisit", "utmParameters"),
                                  ("customerJourneySummary", "lastVisit", "utmParameters", "medium")])
def test_qt4_an_answer_missing_a_requested_field_is_not_covered(client, store, path):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    svc = store(series(now - timedelta(days=59), now, 10, lambda t, i: {}), now=now, script=[_drop(path)])
    s = scan(client, now)
    assert s["store_coverage"]["tracking"] == {"read_failed": "STORE_RESPONSE_INVALID"}
    assert s["findings"] == [] and s["store_coverage"]["agents"][AGENT]["covered"] is False
    assert len(s["_snapshot"]["orders"]) == 2 and svc.fake.tracking_requests == 1


def test_qt4_null_values_are_still_accepted(client, store):
    """Required but nullable: an explicit null journey, source name, visit or UTM is a real answer."""
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    nodes = series(now - timedelta(days=59), now, 10, lambda t, i: [{}, {"journey": "null"}, {"channel": None},
                                                                     {"direct": True, "source": None}][i % 4])
    store(nodes, now=now)
    s = scan(client, now)
    assert s["store_coverage"]["tracking"]["read_failed"] is None
    assert s["store_coverage"]["tracking"]["web_by_journey"]["absent"] > 0


# ---- Q-T5: one bad record never fails the whole sync ----------------------------------------------------------------

def test_qt5_a_conflicting_duplicate_loses_only_the_tracking_check(client, store):
    nodes = series(NOW - timedelta(days=59), NOW, 6, lambda t, i: {})
    twin = dict(nodes[-1], customerJourneySummary=None)
    svc = store(nodes + [twin])
    s = scan(client)
    cov = s["store_coverage"]
    assert cov["tracking"] == {"read_failed": "TRACKING_RECORDS_CONFLICT"}
    assert cov["agents"][AGENT] == {"covered": False, "why": (
        "the store answered one order twice with different visit data (TRACKING_RECORDS_CONFLICT), so this check "
        "could not look; the rest of the read is unaffected")}
    assert "tracking" not in s["_snapshot"] and len(s["_snapshot"]["orders"]) == 2
    assert cov["agents"]["discount-misuse-v1"]["covered"] is True
    done = next(e for e in svc.ledger.events if e["event_type"] == "rr_store_read_completed")["payload"]
    assert done["tracking"] == {"read_failed": "TRACKING_RECORDS_CONFLICT"}
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "(`TRACKING_RECORDS_CONFLICT`)" in md and "Tracking and attribution breaks | NOT COVERED" in md


def test_qt5_an_exact_repeat_is_counted_once(client, store):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    nodes = series(now - timedelta(days=59), now, 10, tracked_until(datetime(2026, 10, 10, tzinfo=timezone.utc)))
    store(nodes, now=now)
    once = scan(client, now)
    store(nodes + [dict(nodes[5])], now=now)
    twice = scan(client, now)
    assert twice["store_coverage"]["agents"][AGENT]["covered"] is True
    assert [f["finding_id"] for f in twice["findings"]] == [f["finding_id"] for f in once["findings"]] != []


# ---- Q-T6: COVERED only when both rules judged ---------------------------------------------------------------------

def test_qt6_one_rule_judging_is_partly_covered_with_the_reason(client, store):
    """Every recorded visit is direct (baseline direct share above two thirds): TQ-2 cannot judge; TQ-1 can."""
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    store(series(now - timedelta(days=59), now, 10, lambda t, i: {"direct": True}), now=now)
    s = scan(client, now)
    row = s["store_coverage"]["agents"][AGENT]
    assert row["covered"] is True and row["partly"] is True
    assert row["why"].startswith("PARTLY: ") and "a direct/unknown surge (TQ-2) was not judged" in row["why"]
    assert "already direct or unknown" in row["why"]
    tc = s["store_coverage"]["tracking"]
    assert tc["days_judged_direct_share"] == 0 and tc["days_judged_visit_data"] > 0
    assert (tc["reason_not_judged_direct_share"], tc["reason_not_judged_visit_data"]) == \
        ("baseline_mostly_direct", None)
    rep = rr_report.build_report(s)
    entry = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert entry["covered"] is True and entry["partly"] is True
    assert "| Tracking and attribution breaks | PARTLY — " in rr_report.render_markdown(rep)


def test_qt6_tq1_findings_still_come_from_a_partly_covered_row(client, store):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    brk = datetime(2026, 10, 10, tzinfo=timezone.utc)
    store(series(now - timedelta(days=59), now, 10,
                 lambda t, i: {"direct": True} if t < brk or i % 10 == 0 else {"journey": "absent"}), now=now)
    s = scan(client, now)
    assert s["store_coverage"]["agents"][AGENT]["partly"] is True
    assert [(f["entity_id"], f["period_label"]) for f in s["findings"]] == [("store-visit-data", "2026-10-10")]
    rr_report.render_markdown(rr_report.build_report(s))                 # renders; not refused


def test_qt6_both_rules_judging_is_plainly_covered(client, store):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    store(series(now - timedelta(days=59), now, 10, lambda t, i: {"direct": i % 5 == 0}), now=now)
    s = scan(client, now)
    row = s["store_coverage"]["agents"][AGENT]
    assert row["covered"] is True and "partly" not in row and not row["why"].startswith("PARTLY")
    assert "partly" not in next(a for a in rr_report.build_report(s)["agents"] if a["agent_id"] == AGENT)


def test_qt6_neither_rule_judging_is_not_covered(client, store):
    now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
    store(series(now - timedelta(days=10), now, 1, lambda t, i: {}), now=now)
    row = scan(client, now)["store_coverage"]["agents"][AGENT]
    assert row["covered"] is False and "partly" not in row


# ---- the route and the detector agree; TQ-2's onset is stable too ---------------------------------------------------

def test_route_and_detector_agree(client):
    as_of = BREAK + timedelta(days=20)
    recs = [r for r in _noisy(4, BREAK) if as_of - timedelta(days=60) <= r.placed_at <= as_of]
    body = {"client_id": "acme", "as_of": as_of.isoformat(), "store_timezone": "Asia/Tokyo",
            "tracking": [r.model_dump(mode="json") for r in recs]}
    got = client.post(DETECT, json=body, headers=AUTH).json()["findings"]
    want = tl.detect(recs, client_id="acme", as_of=as_of, store_timezone="Asia/Tokyo")
    assert [f["finding_id"] for f in got] == [f.finding_id for f in want] != []


def test_a_direct_surge_keeps_one_id_over_30_daily_reads(client, store):
    camp = datetime(2026, 10, 3, 9, tzinfo=timezone.utc)
    nodes = series(camp - timedelta(days=80), camp + timedelta(days=40), 10, direct_from(camp, 2, 7))
    seen = daily(client, store, nodes, camp + timedelta(days=3), 30)
    assert len(seen) == 1 and next(iter(seen))[0] == "store-direct-share", seen.keys()


# ---- the onset rule's parts, each pinned by a sequence that needs it ---------------------------------------------

def _sharp(seed: int, per_day: int, before: float, after: float, *, direct: bool = False) -> list[TrackingRecord]:
    """A break at a random hour of 2026-09-01 in noisy data (per_day - 1 .. per_day + 1 orders a day at random
    times), 90 days before it to 80 after: the simulation the Q-T1 numbers in the spec were measured on."""
    rng = random.Random(seed)
    brk = BREAK + timedelta(hours=random.Random(seed).randint(0, 23))
    out = []
    for d in range(170):
        day = BREAK - timedelta(days=90) + timedelta(days=d)
        for _ in range(rng.choice([per_day - 1, per_day, per_day + 1])):
            t = day + timedelta(seconds=rng.randint(0, 86399))
            hit = rng.random() < (before if t < brk else after)
            if direct:
                out.append(TrackingRecord(order_id=f"o{len(out)}", placed_at=t, channel=Channel.WEB,
                                          journey=Journey.PRESENT,
                                          visit_source=VisitSource.DIRECT_UNKNOWN if hit else VisitSource.REFERRED))
            else:
                out.append(TrackingRecord(order_id=f"o{len(out)}", placed_at=t, channel=Channel.WEB,
                                          journey=Journey.PRESENT if hit else Journey.ABSENT,
                                          visit_source=VisitSource.REFERRED if hit else None))
    return out


def _ids_over_68_reads(records: list[TrackingRecord]) -> dict:
    seen: dict = {}
    for k in range(68):
        as_of = BREAK + timedelta(days=3 + k, hours=12)
        window = [r for r in records if as_of - timedelta(days=60) <= r.placed_at <= as_of]
        for f in tl.detect(window, client_id="acme", as_of=as_of):
            seen.setdefault((f.entity_id, f.period_label), []).append(k)
    return seen


@pytest.mark.parametrize("seed,per_day,before,after,direct", [
    (6, 10, 0.2, 0.7, True),     # a noisy high day two days before the surge: its next block did not move
    (13, 10, 0.2, 0.7, True),    # the onset rolls into the read's first week: silent, not re-named a day later
    (9, 5, 0.9, 0.1, False),     # the same for a visit-data break at 5 orders a day
    (10, 10, 0.9, 0.1, False),   # the week before the onset leaves the read: without the step test, a day later
    (25, 5, 0.9, 0.1, False),    # without the read's-first-week silence (or with it at z 4): re-named 3 days later
    (0, 10, 0.2, 0.7, True),     # the same for a surge at 10 orders a day
    (7, 3, 0.2, 0.7, True),      # a noise week 17 days before a 3-a-day surge: without "first week moved", named
])
def test_qt1_seeded_breaks_keep_one_id_from_day_3_to_day_70(seed, per_day, before, after, direct):
    """Seeds where dropping one part of the onset rule gave a second id (see each row); with all of them, one id
    over 68 daily reads (day 3 to day 70 after the break)."""
    seen = _ids_over_68_reads(_sharp(seed, per_day, before, after, direct=direct))
    assert len(seen) == 1, {k: (v[0], v[-1], len(v)) for k, v in seen.items()}


def test_qt1_a_slow_drift_gets_at_most_one_id():
    """Visit data fading 90% -> 10% over 40 days (the tester's gradual sequence), seeds 0-19, 60 daily reads each:
    at most one id per store (before: 7 ids on seed 5); most seeds name nothing (a drift has no step)."""
    named = []
    for seed in range(20):
        rng = random.Random(seed)
        recs = []
        for d in range(150):
            day = BREAK - timedelta(days=60) + timedelta(days=d)
            for _ in range(10):
                t = day + timedelta(seconds=rng.randint(0, 86399))
                share = max(0.1, 0.9 - 0.8 * max(0.0, (t - BREAK).total_seconds()) / (40 * 86400))
                hit = rng.random() < share
                recs.append(TrackingRecord(order_id=f"o{len(recs)}", placed_at=t, channel=Channel.WEB,
                                           journey=Journey.PRESENT if hit else Journey.ABSENT,
                                           visit_source=VisitSource.REFERRED if hit else None))
        named.append(len(_rolling_labels(recs, BREAK + timedelta(days=10, hours=9), 60)))
    assert max(named) <= 1 and sum(named) <= 3, named
