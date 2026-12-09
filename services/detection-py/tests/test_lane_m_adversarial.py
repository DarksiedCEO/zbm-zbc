"""Lane M tester (eng-leak-8): adversarial cases for the revenue / AOV anomaly check, from the lane spec.

Most cases go through the real route (POST /agents/revenue-anomalies/detect) with hand-built revenue records; the
connector-side cases (refunds, currencies, bad money from the store) go through fake Shopify -> /stores/sync ->
/stores/snapshot. Only the scale case calls the detector function directly (the route caps a request at 1,000
records and 366 days, which is itself asserted). Fake data only.
"""

from __future__ import annotations

import random
import time
import tracemalloc
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import api
from agents import revenue_anomalies as ra
from conftest import TEST_SERVICE_TOKEN
from test_lane_m_e2e import (LA_FIRST, LA_LAST, Plan, detect, keyset, make_service, planted_plan, strip_time,
                             sync_and_snapshot)
from zbm_schema.revenue import RevenueOrder, RevenueStatus

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/revenue-anomalies/detect"
U_FROM = datetime(2026, 9, 1, tzinfo=timezone.utc)
U_ASOF = datetime(2026, 10, 1, 6, tzinfo=timezone.utc)       # complete UTC days: Sep 1 .. Sep 30
SEP = [date(2026, 9, 1) + timedelta(days=i) for i in range(30)]


@pytest.fixture
def client():
    return TestClient(api.app, raise_server_exceptions=False)


class Recs:
    """Hand-built revenue records (the route's wire form)."""

    def __init__(self, tz: str = "UTC"):
        self.tz = timezone.utc if tz == "UTC" else ZoneInfo(tz)
        self.rows: list[dict] = []
        self.n = 0

    def add(self, day: date, *, gross: str | None = "50.00", disc: str = "0.00", status: str = "counted",
            hour: int = 12, minute: int = 0, second: int = 0, micro: int = 0, fold: int = 0) -> None:
        placed = datetime(day.year, day.month, day.day, hour, minute, second, micro, tzinfo=self.tz, fold=fold)
        self.n += 1
        row = {"order_id": f"t-{self.n}", "placed_at": placed.isoformat(), "status": status}
        if gross is not None and status == "counted":
            row["merchandise_gross_usd"] = gross
            row["discounts_usd"] = disc
        self.rows.append(row)

    def days(self, days: list[date], per_day: int | dict, **kw) -> "Recs":
        for d in days:
            n = per_day if isinstance(per_day, int) else per_day.get(d, 0)
            for j in range(n):
                self.add(d, hour=1 + (j * 22) // max(n, 1), minute=j % 60, **kw)
        return self


def body(rows: list[dict], *, tz: str = "UTC", as_of: datetime = U_ASOF, cfrom: datetime = U_FROM, **extra) -> dict:
    out = {"client_id": "acme", "as_of": as_of.isoformat(), "complete_from": cfrom.isoformat(),
           "store_timezone": tz, "revenue_orders": rows}
    out.update(extra)
    return out


def post(client: TestClient, b: dict) -> list[dict]:
    r = client.post(ROUTE, json=b, headers=AUTH)
    assert r.status_code == 200, (r.status_code, r.text[:400])
    return r.json()["findings"]


def code(client: TestClient, b: dict) -> int:
    return client.post(ROUTE, json=b, headers=AUTH).status_code


# ---- exactly at the threshold, one order under or over -----------------------------------------------------------

@pytest.mark.parametrize("n,fires", [(6, True), (7, True), (8, False)])
def test_orders_drop_at_exactly_30_percent(client, n, fires):
    """Baseline 10 orders a day; the rule fires at <= 70% of the median: 7 orders fires, 8 does not."""
    r = Recs().days(SEP, {**{d: 10 for d in SEP}, SEP[25]: n})
    got = keyset(post(client, body(r.rows)))
    assert (("ra_orders_drop", "2026-09-26") in got) is fires
    assert (("ra_net_sales_drop", "2026-09-26") in got) is fires
    assert {p for _, p in got} <= {"2026-09-26"}


@pytest.mark.parametrize("total,fires", [("500.00", True), ("499.90", False), ("300.00", True), ("300.10", False)])
def test_aov_shift_at_exactly_25_percent(client, total, fires):
    """Baseline AOV $40.00 over 10 orders a day; the shift day's 10 orders total ``total`` (AOV 50.00 = +25%,
    49.99 just under; 30.00 = -25%, 30.01 just under)."""
    r = Recs().days(SEP, 10, gross="40.00")
    each = (Decimal(total) / 10).quantize(Decimal("0.01"))
    rest = Decimal(total) - each * 9
    r.rows = [x for x in r.rows if not x["placed_at"].startswith("2026-09-26")]
    for j in range(10):
        r.add(SEP[25], gross=str(rest if j == 0 else each), hour=1 + 2 * j)
    got = keyset(post(client, body(r.rows)))
    assert (("ra_aov_shift", "2026-09-26") in got) is fires, got


@pytest.mark.parametrize("disc_total,fires", [("150.00", True), ("149.99", False)])
def test_discount_share_at_exactly_10_points(client, disc_total, fires):
    """Baseline share 5% (gross $100, discount $5 on each of 10 orders); the day's share is 15.00% or 14.999%."""
    r = Recs().days([d for d in SEP if d != SEP[25]], 10, gross="100.00", disc="5.00")
    first = Decimal(disc_total) - Decimal("15.00") * 9
    for j in range(10):
        r.add(SEP[25], gross="100.00", disc=str(first if j == 0 else Decimal("15.00")), hour=1 + 2 * j)
    got = keyset(post(client, body(r.rows)))
    assert (("ra_discount_share", "2026-09-26") in got) is fires, got


@pytest.mark.parametrize("per_day,fires", [(8, True), (7, False)])
def test_zero_day_needs_a_median_of_8_orders(client, per_day, fires):
    r = Recs().days([d for d in SEP if d != SEP[25]], per_day)
    got = keyset(post(client, body(r.rows)))
    assert got == ({("ra_zero_orders", "2026-09-26")} if fires else set())


# ---- minimum-history boundary -------------------------------------------------------------------------------------

@pytest.mark.parametrize("zero_index,cfrom,fires", [
    (14, U_FROM, True),                                   # 14 complete days before it: judged
    (13, U_FROM, False),                                  # 13: not judged
    (14, U_FROM + timedelta(seconds=1), False),           # Sep 1 is now partial: 13 complete days
    (14, U_FROM - timedelta(microseconds=1), True),       # Aug 31 partial, Sep 1 still the first whole day
])
def test_minimum_history_boundary(client, zero_index, cfrom, fires):
    r = Recs().days([d for i, d in enumerate(SEP) if i != zero_index], 10)
    got = keyset(post(client, body(r.rows, cfrom=cfrom)))
    assert got == ({("ra_zero_orders", SEP[zero_index].isoformat())} if fires else set())


# ---- DST, extreme offsets, midnight ------------------------------------------------------------------------------

def _local_days(first: date, n: int) -> list[date]:
    return [first + timedelta(days=i) for i in range(n)]


@pytest.mark.parametrize("tz,first,dst_day,as_of", [
    ("America/New_York", date(2026, 10, 2), date(2026, 11, 1), datetime(2026, 11, 20, 12, tzinfo=timezone.utc)),
    ("America/New_York", date(2026, 2, 6), date(2026, 3, 8), datetime(2026, 3, 25, 12, tzinfo=timezone.utc)),
    ("Europe/London", date(2026, 2, 27), date(2026, 3, 29), datetime(2026, 4, 15, 12, tzinfo=timezone.utc)),
])
def test_dst_days_are_one_whole_day(client, tz, first, dst_day, as_of):
    """25-hour and 23-hour days: orders at 00:30, in the repeated / skipped hour, and at 23:30 local all land on the
    DST day; a steady store gives nothing; the DST day emptied is exactly one zero-order finding on that date."""
    zone = ZoneInfo(tz)
    cfrom = datetime(first.year, first.month, first.day, tzinfo=zone)
    days = [d for d in _local_days(first, 60) if datetime(d.year, d.month, d.day, tzinfo=zone) < as_of.astimezone(
        zone).replace(hour=0, minute=0, second=0, microsecond=0)]

    def recs(skip: date | None) -> list[dict]:
        r = Recs(tz)
        for d in days:
            if d == skip:
                continue
            for h, fold in ((0, 0), (1, 0), (1, 1), (3, 0), (6, 0), (9, 0), (12, 0), (15, 0), (20, 0), (23, 0)):
                r.add(d, hour=h, minute=30, fold=fold)
        return r.rows
    assert post(client, body(recs(None), tz=tz, as_of=as_of, cfrom=cfrom)) == []
    got = keyset(post(client, body(recs(dst_day), tz=tz, as_of=as_of, cfrom=cfrom)))
    assert got == {("ra_zero_orders", dst_day.isoformat())}


@pytest.mark.parametrize("tz", ["Pacific/Kiritimati", "Etc/GMT+12", "Pacific/Chatham", "Asia/Kathmandu"])
def test_extreme_offsets_and_orders_at_the_edges_of_midnight(client, tz):
    """+14:00 and -12:00 (and odd offsets): orders at local 00:00:00.000000 and 23:59:59.999999 stay on their local
    day. One empty local day is one finding on that date; the same records judged on UTC days are not."""
    zone = ZoneInfo(tz)
    first = date(2026, 8, 20)
    cfrom = datetime(first.year, first.month, first.day, tzinfo=zone)
    as_of = datetime(2026, 9, 30, 0, 0, 1, tzinfo=zone)
    empty = date(2026, 9, 23)
    r = Recs(tz)
    for d in _local_days(first, 41):
        if d == empty:
            continue
        r.add(d, hour=0, minute=0)
        r.add(d, hour=23, minute=59, second=59, micro=999999)
        for h in range(2, 22, 3):
            r.add(d, hour=h)
    assert keyset(post(client, body(r.rows, tz=tz, as_of=as_of, cfrom=cfrom))) == {("ra_zero_orders", "2026-09-23")}
    utc = keyset(post(client, body(r.rows, tz="UTC", as_of=as_of, cfrom=cfrom)))
    assert ("ra_zero_orders", "2026-09-23") not in utc


# ---- store shapes ---------------------------------------------------------------------------------------------------

def test_brand_new_and_empty_stores_give_nothing(client):
    assert post(client, body([])) == []
    r = Recs().days(SEP[-3:], 10)
    assert post(client, body(r.rows, cfrom=datetime(2026, 9, 28, tzinfo=timezone.utc))) == []
    # complete_from == as_of: no complete day at all
    assert post(client, body(r.rows, cfrom=U_ASOF)) == []


def test_one_order_a_week_gives_nothing(client):
    r = Recs()
    for d in SEP[::7]:
        r.add(d)
    assert post(client, body(r.rows)) == []
    r = Recs().days(SEP, {d: (1 if i % 2 else 0) for i, d in enumerate(SEP)})
    assert post(client, body(r.rows)) == []


def test_black_friday_spike_then_a_normal_day_gives_nothing(client):
    counts = {d: 10 + (i % 3) for i, d in enumerate(SEP)}
    counts[SEP[24]] = 120                                  # a 10x day
    r = Recs().days(SEP, counts)
    assert post(client, body(r.rows)) == []
    counts[SEP[25]] = 0                                    # the day after it empty is still a finding
    got = keyset(post(client, body(Recs().days(SEP, counts).rows)))
    assert got == {("ra_zero_orders", "2026-09-26")}


# ---- refunds and currencies (through the connector) ----------------------------------------------------------------

def test_all_orders_refunded_count_as_order_time_demand(client, tmp_path, monkeypatch):
    """Documented rule: a refund does not move an order out of its day. An all-REFUNDED store reads exactly like the
    same store PAID: same findings, nothing extra, no dollar figure."""
    paid = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, planted_plan().nodes, enabled=True))
    p = planted_plan()
    for n in p.nodes:
        n["displayFinancialStatus"] = "REFUNDED"
        n["totalRefundedSet"] = {"shopMoney": {"amount": "1.00", "currencyCode": "USD"}}
    refunded = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    assert refunded["coverage"]["revenue"]["by_status"] == {"counted": len(p.nodes)}
    assert refunded["orders"] == []                       # the discount agents analyse none of them
    a, b = detect(client, paid), detect(client, refunded)
    assert keyset(a) == keyset(b) and all(f["recoverable_value"] is None for f in b)


def test_mixed_currencies_are_never_summed_into_usd(client, tmp_path, monkeypatch):
    """Every day: the steady USD orders plus big EUR orders. EUR orders are not counted and carry no amount, so no
    AOV or sales anomaly can come from them; a day of EUR orders only is a zero-USD-order day that says how many
    orders were left out."""
    p = Plan()
    p.base_pct = 5
    eur_only = date(2026, 10, 14)
    p.steady(LA_FIRST, LA_LAST, skip=(eur_only,))
    for i in range((LA_LAST - LA_FIRST).days + 1):
        d = LA_FIRST + timedelta(days=i)
        for j in range(12 if d == eur_only else (3 if i % 5 == 0 else 0)):
            p.add(d, price="9000.00", currency="EUR", hour=10 + j % 10)
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    eur = [r for r in snap["revenue_orders"] if r["status"] == "not_usd"]
    assert eur and all(r.get("merchandise_gross_usd") is None and r.get("discounts_usd") is None for r in eur)
    findings = detect(client, snap)
    assert keyset(findings) == {("ra_zero_orders", eur_only.isoformat())}
    assert "not counted" in findings[0]["cause_description"] and ": 12." in findings[0]["cause_description"]
    # an order in USD whose lines are priced in another currency: counted, no amount
    q = Plan()
    q.add(LA_FIRST, price="10.00", currency="USD", line_currency="CAD")
    s2 = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, q.nodes, enabled=True))
    (rec,) = s2["revenue_orders"]
    assert rec["status"] == "counted" and rec.get("merchandise_gross_usd") is None


# ---- float, NaN, negative, huge --------------------------------------------------------------------------------------

@pytest.mark.parametrize("gross,disc", [
    (12.5, "0.00"), ("NaN", "0.00"), ("Infinity", "0.00"), ("-1.00", "0.00"), ("1e3", "0.00"), ("0.001", "0.00"),
    ("1000000000000000.00", "0.00"), ("10.00", "10.01"), ("10.00", "-0.01"), ("10.00", None), (None, "0.00"),
    ("10.00", 0.0), (True, "0.00"),
])
def test_bad_money_is_422_never_500(client, gross, disc):
    r = Recs().days(SEP, 10)
    bad = dict(r.rows[0])
    for k, v in (("merchandise_gross_usd", gross), ("discounts_usd", disc)):
        if v is None:
            bad.pop(k, None)
        else:
            bad[k] = v
    r.rows[0] = bad
    assert code(client, body(r.rows)) == 422


def test_huge_legal_amounts_and_a_status_without_amount_do_not_crash(client):
    r = Recs().days(SEP, 10, gross="999999999999999.99", disc="999999999999999.99")
    assert post(client, body(r.rows)) == []
    r = Recs().days(SEP, 10, gross="0.00")              # free orders: zero sales every day
    assert post(client, body(r.rows)) == []
    r = Recs().days(SEP, 10, gross="999999999999999.99")
    r.rows = [x for x in r.rows if not x["placed_at"].startswith("2026-09-26")]
    r.days([SEP[25]], 10, gross="0.01")
    got = keyset(post(client, body(r.rows)))
    assert {("ra_net_sales_drop", "2026-09-26"), ("ra_aov_shift", "2026-09-26")} <= got


def test_bad_money_from_the_store_never_fails_the_read(client, tmp_path, monkeypatch):
    p = Plan()
    p.steady(LA_FIRST, LA_FIRST + timedelta(days=2))
    p.add(LA_FIRST, price="-5.00")
    p.add(LA_FIRST, price="999999999999999.999999", qty=10**9)
    p.add(LA_FIRST, price="12.345")
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    extra = snap["revenue_orders"][-3:]
    assert all(x["status"] == "counted" and x.get("merchandise_gross_usd") is None for x in extra)
    assert sum(snap["coverage"]["revenue"]["counted_without_exact_amount"].values()) == 3
    assert detect(client, snap) == []


@pytest.mark.parametrize("override", [
    {"store_timezone": "Mars/Olympus"}, {"store_timezone": "../../etc/passwd"}, {"store_timezone": ""},
    {"complete_from": (U_ASOF + timedelta(seconds=1)).isoformat()},
    {"complete_from": (U_ASOF - timedelta(days=367)).isoformat()},
    {"as_of": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
    {"as_of": "2026-10-01T06:00:00"}, {"rules": {"baseline_days": 7, "min_baseline_days": 8}},
    {"rules": {"z_threshold_tenths": 0}}, {"rules": {"surprise": 1}},
])
def test_bad_request_fields_are_422(client, override):
    b = body(Recs().days(SEP, 10).rows)
    b.update(override)
    assert code(client, b) == 422


# ---- scale ----------------------------------------------------------------------------------------------------------

def _bulk(n: int, days: int, start: datetime, seed: int = 7) -> list[RevenueOrder]:
    rnd = random.Random(seed)
    span = days * 86400
    out = []
    for i in range(n):
        g = Decimal(rnd.randint(500, 20000)) / 100
        out.append(RevenueOrder(order_id=f"b-{i}", placed_at=start + timedelta(seconds=rnd.randrange(span)),
                                status=RevenueStatus.COUNTED, merchandise_gross_usd=g,
                                discounts_usd=(g / 10).quantize(Decimal("0.01")) if i % 4 == 0 else Decimal("0.00")))
    return out


def test_route_bounds_a_request_at_1000_records_and_366_days(client):
    r = Recs().days(SEP, 34)
    assert len(r.rows) > 1000 and code(client, body(r.rows)) == 422
    assert code(client, body(r.rows[:1000])) == 200


def test_100k_orders_over_two_years_is_bounded_in_time_and_memory():
    start = datetime(2024, 10, 1, tzinfo=timezone.utc)
    orders = _bulk(100_000, 730, start)
    as_of = start + timedelta(days=730)
    t0 = time.monotonic()
    with pytest.raises(ValueError):
        ra.detect(orders, client_id="acme", as_of=as_of, complete_from=start, store_timezone="America/Chicago")
    assert time.monotonic() - t0 < 10
    # one year of the same density (the most a store read holds) runs to completion within bounds
    year = [o for o in orders if o.placed_at >= as_of - timedelta(days=365)]
    tracemalloc.start()
    t0 = time.monotonic()
    findings = ra.detect(year, client_id="acme", as_of=as_of, complete_from=as_of - timedelta(days=365),
                         store_timezone="America/Chicago")
    elapsed = time.monotonic() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert elapsed < 60, elapsed
    assert peak < 200 * 1024 * 1024, peak
    assert all(f.recoverable_value is None for f in findings)


# ---- order independence and re-runs -------------------------------------------------------------------------------

def test_shuffled_records_and_exact_repeats_give_the_same_findings(client):
    counts = {d: 10 + (i % 4) for i, d in enumerate(SEP)}
    counts[SEP[20]] = 0
    counts[SEP[26]] = 2
    r = Recs().days(SEP, counts)
    base = strip_time(post(client, body(r.rows)))
    assert base
    for seed in range(5):
        rows = list(r.rows)
        random.Random(seed).shuffle(rows)
        assert strip_time(post(client, body(rows))) == base
    assert strip_time(post(client, body(r.rows + r.rows[:50]))) == base      # an exact repeat changes nothing
    changed = dict(r.rows[0], placed_at=r.rows[1]["placed_at"])
    assert code(client, body(r.rows + [changed])) == 422                    # one id, two records: refused


def test_rerun_on_the_same_snapshot_is_identical(client, tmp_path, monkeypatch):
    p = Plan()
    p.base_pct = 5
    p.steady(LA_FIRST, LA_LAST, skip=(date(2026, 10, 7),))
    snap = sync_and_snapshot(client, monkeypatch, make_service(tmp_path, p.nodes, enabled=True))
    runs = [strip_time(detect(client, snap)) for _ in range(3)]
    assert runs[0] and runs[0] == runs[1] == runs[2]


@pytest.mark.parametrize("quiet", [2, 5, 6])
def test_lm3_a_routine_quiet_weekday_is_not_an_anomaly_every_week(client, quiet):
    """LM-3: a store that sells 10-12 orders on weekdays and ``quiet`` on every Sunday (a normal weekly rhythm, most
    B2B and many retail stores) must not get a drop finding every Sunday: one Sunday in seven is not enough to move a
    28-day median/MAD, so the weekly pattern is judged against weekday days."""
    days = [date(2026, 8, 1) + timedelta(days=i) for i in range(61)]
    counts = {d: (quiet if d.weekday() == 6 else 10 + (i % 3)) for i, d in enumerate(days)}
    got = keyset(post(client, body(Recs().days(days, counts).rows, cfrom=datetime(2026, 8, 1, tzinfo=timezone.utc))))
    assert got == set(), sorted(got)


@pytest.mark.parametrize("bd", [7, 10, 13])
def test_lm5_an_accepted_short_baseline_still_judges_or_is_refused(client, bd):
    """LM-5: baseline_days 7..13 is accepted (range 7-90), but the same-weekday check needs 2 same weekdays in the
    baseline, so RA-1/2/3/5 can never fire: a 80% drop is silently missed. Either judge it or refuse the rules."""
    counts = {d: 10 for d in SEP}
    counts[SEP[25]] = 2
    b = body(Recs().days(SEP, counts).rows, rules={"baseline_days": bd, "min_baseline_days": 7})
    r = client.post(ROUTE, json=b, headers=AUTH)
    assert r.status_code == 422 or ("ra_orders_drop", "2026-09-26") in keyset(r.json()["findings"]), r.text[:300]
