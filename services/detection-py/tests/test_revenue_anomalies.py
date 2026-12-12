"""Lane M: the revenue-anomaly check (docs/rr/revenue-anomalies.md). Builder's tests; fake orders only, no network.

Path covered end to end: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/revenue-anomalies/detect ->
rr_report.build_report / render_markdown, with the revenue-anomaly switch on; and the switch-off default."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, money, order,
                          write_connections, write_secret)
from agents import revenue_anomalies as ra
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.revenue import complete_from, translate_revenue
from store_connector.service import StoreService, revenue_anomaly_checks_enabled
from zbm_schema import EvidenceClass, LeakCategory
from zbm_schema.revenue import RevenueAnomalyRules, RevenueOrder, RevenueStatus

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ROUTE = "/agents/revenue-anomalies/detect"
LA = "America/Los_Angeles"
START = NOW - timedelta(days=60)          # the default 60-day lookback's window start


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _expand(plan: dict) -> list[dict]:
    """The fake Shopify order nodes a store plan describes (the rules are in the fixture's ``_about``)."""
    tz, base = ZoneInfo(plan["store_timezone"]), plan["base"]
    first, last = date.fromisoformat(plan["first_day"]), date.fromisoformat(plan["last_day"])
    nodes, n, d = [], 0, first
    while d <= last:
        i = (d - first).days - 1
        o = plan["overrides"].get(d.isoformat(), {})
        count = o.get("orders", base["orders"] + base["weekly"][i % 7] + base["five_day"][i % 5])
        for j in range(count):
            n += 1
            placed = datetime(d.year, d.month, d.day, 6, 0, tzinfo=tz) + timedelta(minutes=j * 960 // count)
            price = o.get("price", base["prices"][(i * 7 + j * 3) % 3])
            qty = o.get("qty", 2 if (i + j) % 4 == 0 else 1)
            pct = o.get("pct", base["discount_percent"] if (i + j) % base["discount_every"] == 0 else None)
            line = {"sku": "SKU-A", "quantity": qty, "originalUnitPriceSet": money(price)}
            nodes.append(order(n, lines=[line], codes=[code_app("SAVE", pct=pct)] if pct else [],
                               created=placed.astimezone(timezone.utc)))
        for j in range(o.get("cancelled", 0)):
            n += 1
            nodes.append(order(n, cancelled=True,
                               created=datetime(d.year, d.month, d.day, 12, j, tzinfo=tz).astimezone(timezone.utc)))
        d += timedelta(days=1)
    return nodes


def _nodes(raw: list) -> list:
    return [m.OrderNode.model_validate_json(json.dumps(x)) for x in raw]


def _rec(day: date, *, oid: str, hour: int = 12, gross: str | None = "50.00", disc: str = "0.00",
         status: RevenueStatus = RevenueStatus.COUNTED, tz: str = "UTC") -> RevenueOrder:
    placed = datetime(day.year, day.month, day.day, hour, tzinfo=ZoneInfo(tz) if tz != "UTC" else timezone.utc)
    amounts = gross is not None and status == RevenueStatus.COUNTED
    return RevenueOrder(order_id=oid, placed_at=placed, status=status,
                        merchandise_gross_usd=Decimal(gross) if amounts else None,
                        discounts_usd=Decimal(disc) if amounts else None)


def _daily(counts: dict[date, int], *, gross: str = "50.00", disc: str = "0.00") -> list[RevenueOrder]:
    out = []
    for day, c in counts.items():
        out += [_rec(day, oid=f"o-{day.isoformat()}-{j}", hour=1 + j % 22, gross=gross, disc=disc) for j in range(c)]
    return out


# UTC store, read complete from 2026-09-01 00:00 UTC, as of 2026-10-01 06:00 UTC: complete days Sep 1 .. Sep 30.
U_FROM = datetime(2026, 9, 1, tzinfo=timezone.utc)
U_ASOF = datetime(2026, 10, 1, 6, tzinfo=timezone.utc)
U_DAYS = [date(2026, 9, 1) + timedelta(days=i) for i in range(30)]


def _detect(orders: list[RevenueOrder], *, tz: str = "UTC", rules: RevenueAnomalyRules = ra.DEFAULT_RULES,
            as_of: datetime = U_ASOF, cfrom: datetime = U_FROM) -> list:
    return ra.detect(orders, client_id="acme", as_of=as_of, complete_from=cfrom, store_timezone=tz, rules=rules)


def _wobble(i: int) -> int:
    return [0, 2, -1, 3, -2, 1, -3][i % 7]


# ---- the detector ------------------------------------------------------------------------------------------

def test_steady_days_give_nothing_and_a_zero_day_on_a_busy_store_is_found():
    counts = {d: 20 + _wobble(i) for i, d in enumerate(U_DAYS)}
    assert _detect(_daily(counts)) == []
    counts[U_DAYS[25]] = 0
    (f,) = _detect(_daily(counts))
    assert (f.entity_id, f.period_label, f.methodology_id) == ("store-zero-order-day", "2026-09-26", "ra_zero_orders")
    assert f.leak_category == LeakCategory.REVENUE_ANOMALY and f.entity_type.value == "platform"
    assert f.evidence_class == EvidenceClass.UNKNOWN and f.recoverable_value is None
    assert f.cause_certainty.value == "uncertain" and f.customer_id == "not-collected"
    assert "$" not in f.cause_description and hallucination_check(f) is None


def test_a_multi_day_outage_is_one_finding_naming_every_day():
    counts = {d: 20 + _wobble(i) for i, d in enumerate(U_DAYS)}
    for i in (20, 21, 22):
        counts[U_DAYS[i]] = 0
    (f,) = _detect(_daily(counts))
    assert f.period_label == "2026-09-21" and "2026-09-21 to 2026-09-23 (3 days)" in f.cause_description


def test_zero_day_rules_low_volume_and_closed_weekdays_never_fire():
    low = {d: 3 + (i % 3) for i, d in enumerate(U_DAYS)}
    low[U_DAYS[25]] = 0
    assert _detect(_daily(low)) == []                      # median 4 < 8: an empty day is plausible by chance
    closed = {d: (0 if d.weekday() == 6 else 20 + _wobble(i)) for i, d in enumerate(U_DAYS)}
    assert _detect(_daily(closed)) == []                   # closed every Sunday: Sundays are never flagged
    tuesday = next(d for d in U_DAYS[20:] if d.weekday() == 1)
    closed[tuesday] = 0
    found = _detect(_daily(closed))
    assert [(f.entity_id, f.period_label) for f in found] == [("store-zero-order-day", tuesday.isoformat())]
    assert "every Tuesday" in found[0].cause_description


def test_order_and_sales_drop_needs_both_the_percentage_and_the_z_threshold():
    counts = {d: 20 + _wobble(i) for i, d in enumerate(U_DAYS)}
    counts[U_DAYS[25]] = 14                    # 70% of median 20 and 78% of its weekday's 18: z and weekday say no
    assert _detect(_daily(counts)) == []
    counts[U_DAYS[25]] = 6
    found = {f.entity_id for f in _detect(_daily(counts))}
    assert found == {"store-daily-orders", "store-daily-net-sales"}
    lenient = RevenueAnomalyRules(drop_min_percent=20, z_threshold_tenths=20)
    counts[U_DAYS[25]] = 14
    assert {f.entity_id for f in _detect(_daily(counts), rules=lenient)} == {"store-daily-orders",
                                                                            "store-daily-net-sales"}


def test_a_flat_baseline_leaves_the_decision_to_the_percentage_alone():
    counts = {d: 20 for d in U_DAYS}
    counts[U_DAYS[25]] = 15                                # 75%: a 25% drop, under 30%
    assert _detect(_daily(counts)) == []
    counts[U_DAYS[25]] = 14                                # exactly 70%: a 30% drop fires
    found = _detect(_daily(counts))
    assert {f.entity_id for f in found} == {"store-daily-orders", "store-daily-net-sales"}
    assert all("did not vary" in f.cause_description for f in found)


def test_aov_shift_both_ways_and_discount_share_spike():
    orders = []
    for i, d in enumerate(U_DAYS):
        c = 20 + _wobble(i)
        gross, disc = ("50.00", "5.00") if i % 2 else ("60.00", "3.00")
        if i == 22:
            gross = "200.00"                                  # baskets jump
        if i == 25:
            gross = "10.00"                                   # a pricing error
        if i == 28:
            disc = "30.00"                                    # a leaked code
        orders += [_rec(d, oid=f"o-{i}-{j}", hour=1 + j, gross=gross, disc=disc) for j in range(c)]
    got = {(f.entity_id, f.period_label) for f in _detect(orders)}
    assert ("store-average-order-value", "2026-09-23") in got
    assert ("store-average-order-value", "2026-09-26") in got
    assert ("store-discount-share", "2026-09-29") in got
    rose = next(f for f in _detect(orders) if f.period_label == "2026-09-23")
    assert "Average order value rose" in rose.cause_description


def test_lm1_first_sale_on_a_store_that_never_discounts_is_found_not_a_500(client):
    """LM-1 (tester, round 1): the baseline median discount share is 0; the text used to divide by it."""
    orders = []
    for i, d in enumerate(U_DAYS):
        disc = "10.00" if i in (25, 26) else "0.00"          # 20% off: under the 25% AOV threshold
        orders += [_rec(d, oid=f"o-{i}-{j}", hour=1 + j, gross="50.00", disc=disc) for j in range(10 + i % 3)]
    (f,) = _detect(orders)
    assert (f.entity_id, f.period_label) == ("store-discount-share", "2026-09-26")
    assert "2026-09-26 to 2026-09-27 (2 days)" in f.cause_description and "up 20 points" in f.cause_description
    assert "against a median of 0%" in f.cause_description and hallucination_check(f) is None
    body = {"client_id": "acme", "as_of": U_ASOF.isoformat(), "complete_from": U_FROM.isoformat(),
            "revenue_orders": [o.model_dump(mode="json") for o in orders]}
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    assert [x["methodology_id"] for x in r.json()["findings"]] == ["ra_discount_share"]


def test_lm3_a_weekly_rhythm_is_not_an_anomaly_but_a_drop_on_that_weekday_still_is():
    """LM-3 (tester, round 2): quiet Sundays used to be flagged every week (RA-1 and RA-2)."""
    days = [date(2026, 8, 1) + timedelta(days=i) for i in range(61)]
    asof, cfrom = datetime(2026, 10, 1, 6, tzinfo=timezone.utc), datetime(2026, 8, 1, tzinfo=timezone.utc)
    for quiet in (1, 2, 5, 6):
        counts = {d: (quiet if d.weekday() == 6 else 10 + i % 3) for i, d in enumerate(days)}
        assert _detect(_daily(counts), as_of=asof, cfrom=cfrom) == [], quiet
    counts = {d: (6 if d.weekday() == 6 else 10 + i % 3) for i, d in enumerate(days)}
    counts[date(2026, 9, 27)] = 1                          # a Sunday far below the store's usual Sunday
    found = {(f.entity_id, f.period_label) for f in _detect(_daily(counts), as_of=asof, cfrom=cfrom)}
    assert found == {("store-daily-orders", "2026-09-27"), ("store-daily-net-sales", "2026-09-27")}
    # a weekly sale day: every Tuesday 30% off is the store's rhythm, not a spike
    orders = []
    for i, d in enumerate(days):
        disc = "15.00" if d.weekday() == 1 else "0.00"
        orders += [_rec(d, oid=f"o-{i}-{j}", hour=1 + j, gross="50.00", disc=disc) for j in range(10 + i % 3)]
    assert [f.entity_id for f in _detect(orders, as_of=asof, cfrom=cfrom)] == []


def test_lm2_a_read_that_lets_no_day_be_judged_is_not_covered(tmp_path):
    """LM-2 (tester, round 2): a capped read of a busy store, and a store below every volume minimum."""
    busy = []
    for k in range(1200):                                  # 80 a day for 15 days: the 1,000-order cap cuts it
        placed = NOW - timedelta(minutes=18 * (k + 1))
        busy.append(order(k + 1, created=placed))
    svc = _service(tmp_path, busy, enabled=True)
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    rev, agent = snap["coverage"]["revenue"], snap["coverage"]["agents"][ra.AGENT_ID]
    assert agent["covered"] is False and rev["reason_not_judged"] == "too_few_complete_days"
    assert rev["days_judged"] == 0 and "max orders limit" in agent["why"]
    low = _expand({**_fixture("revenue_anomalies_steady.json"),
                   "base": {**_fixture("revenue_anomalies_steady.json")["base"], "orders": 4,
                            "weekly": [0] * 7, "five_day": [0] * 5}})
    sub = tmp_path / "low"
    sub.mkdir()
    svc = _service(sub, low, enabled=True)
    svc.sync("acme")
    cov = json.loads(svc.snapshot("acme"))["coverage"]
    assert cov["agents"][ra.AGENT_ID]["covered"] is False and cov["revenue"]["reason_not_judged"] == "low_volume"
    scan = {"scan_id": "1" * 32, "client_id": "acme", "data_source": "shopify:snap-x", "as_of": NOW.isoformat(),
            "findings": [], "overlapping_claims": {}, "non_live_data_source": False, "ledger_events_created": 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True}, "store_snapshot_id": "snap-x",
            "store_coverage": cov,
            "agents_run": list(cov["agents"])}
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert ("| Revenue and order-volume anomalies | NOT COVERED — no store day had a baseline busy enough to judge "
            "(at least 5 counted orders on a median day; this store's median day over the read: 4)") in md
    assert "It judged no store day" in md


def test_lm4_coverage_counts_the_days_the_rules_could_judge():
    """LM-4 (tester, round 3): a store that grew from 2 to 20 orders a day, then had an empty day. The finding and the
    coverage note must agree: covered, with the judged days counted by the rules' own rolling guards."""
    days = [date(2026, 8, 1) + timedelta(days=i) for i in range(61)]
    asof, cfrom = datetime(2026, 10, 1, 6, tzinfo=timezone.utc), datetime(2026, 8, 1, tzinfo=timezone.utc)
    counts = {d: (2 if i < 40 else 20 + _wobble(i)) for i, d in enumerate(days)}
    counts[days[59]] = 0
    found = _detect(_daily(counts), as_of=asof, cfrom=cfrom)
    assert [(f.entity_id, f.period_label) for f in found] == [("store-zero-order-day", days[59].isoformat())]
    facts = ra.judgement_facts(_daily(counts), as_of=asof, complete_from=cfrom, store_timezone="UTC")
    assert facts["reason_not_judged"] is None and facts["median_orders_per_day"] == "2"
    # judged: the days whose 28-day baseline median reached 5 orders (from day 54 on) and the empty day 59
    assert facts["days_judged"] == 7
    shrunk = {d: (20 + _wobble(i) if i < 30 else 2) for i, d in enumerate(days)}
    facts = ra.judgement_facts(_daily(shrunk), as_of=asof, complete_from=cfrom, store_timezone="UTC")
    assert 0 < facts["days_judged"] < 61 - 14


def test_lm5_a_baseline_too_short_for_the_weekday_check_is_refused():
    for bad in ({"baseline_days": 13}, {"baseline_days": 7, "min_baseline_days": 7}, {"min_baseline_days": 13}):
        with pytest.raises(ValueError):
            RevenueAnomalyRules(**bad)
    assert RevenueAnomalyRules(baseline_days=14, min_baseline_days=14).baseline_days == 14


def test_too_little_history_and_partial_days_are_never_judged():
    counts = {d: 20 for d in U_DAYS[:14]}
    counts[U_DAYS[13]] = 0                                 # the 14th day has only 13 days before it
    assert _detect(_daily(counts), as_of=datetime(2026, 9, 15, 6, tzinfo=timezone.utc)) == []
    # the read started mid-day on Sep 1 and the snapshot was taken mid-day on Oct 1: both partial days are skipped
    counts = {d: 20 + _wobble(i) for i, d in enumerate(U_DAYS)}
    days = ra.build_days(_daily(counts), as_of=U_ASOF, complete_from=U_FROM + timedelta(hours=3),
                         tz=timezone.utc)
    assert days[0].day == date(2026, 9, 2) and days[-1].day == date(2026, 9, 30)


def test_store_timezone_decides_the_day_and_dst_days_are_whole():
    la = ZoneInfo(LA)
    # 2026-11-01 is 25 hours long in Los Angeles: 01:30 PDT and 01:30 PST are both that day
    recs = [RevenueOrder(order_id="a", placed_at=datetime(2026, 11, 1, 8, 30, tzinfo=timezone.utc),
                         status=RevenueStatus.COUNTED, merchandise_gross_usd=Decimal("1.00"),
                         discounts_usd=Decimal("0.00")),
            RevenueOrder(order_id="b", placed_at=datetime(2026, 11, 1, 9, 30, tzinfo=timezone.utc),
                         status=RevenueStatus.COUNTED, merchandise_gross_usd=Decimal("1.00"),
                         discounts_usd=Decimal("0.00")),
            RevenueOrder(order_id="c", placed_at=datetime(2026, 11, 2, 7, 59, tzinfo=timezone.utc),
                         status=RevenueStatus.COUNTED, merchandise_gross_usd=Decimal("1.00"),
                         discounts_usd=Decimal("0.00"))]
    days = ra.build_days(recs, as_of=datetime(2026, 11, 3, 12, tzinfo=timezone.utc),
                         complete_from=datetime(2026, 10, 31, 7, tzinfo=timezone.utc), tz=la)
    assert [(d.day.isoformat(), d.orders) for d in days] == [("2026-10-31", 0), ("2026-11-01", 3),
                                                             ("2026-11-02", 0)]


def test_the_same_store_on_utc_days_is_judged_differently():
    """A Los Angeles store's evening orders fall on the next UTC day: the planted empty day is not empty in UTC."""
    plan = _fixture("revenue_anomalies_planted.json")
    recs, _ = translate_revenue(_nodes(_expand(plan)))
    local = {(f.entity_id, f.period_label) for f in _detect(recs, tz=LA, as_of=NOW, cfrom=START)}
    utc = {(f.entity_id, f.period_label) for f in _detect(recs, tz="UTC", as_of=NOW, cfrom=START)}
    assert ("store-zero-order-day", "2026-09-30") in local
    assert ("store-zero-order-day", "2026-09-30") not in utc and local != utc


def test_bad_inputs_raise_value_error():
    with pytest.raises(ValueError):
        _detect([], as_of=U_ASOF.replace(tzinfo=None))
    with pytest.raises(ValueError):
        _detect([], cfrom=U_ASOF + timedelta(seconds=1))
    with pytest.raises(ValueError):
        _detect([], tz="Mars/Olympus_Mons")
    with pytest.raises(ValueError):
        _detect([], cfrom=U_ASOF - timedelta(days=500))
    a = _rec(U_DAYS[0], oid="x")
    assert _detect([a, a]) == []
    with pytest.raises(ValueError):
        _detect([a, _rec(U_DAYS[1], oid="x")])


def test_detection_is_deterministic():
    plan = _fixture("revenue_anomalies_planted.json")
    recs, _ = translate_revenue(_nodes(_expand(plan)))
    run = [[f.model_dump(exclude={"detected_at"}) for f in _detect(recs, tz=LA, as_of=NOW, cfrom=START)]
           for _ in range(2)]
    assert run[0] == run[1] and len(run[0]) == len(plan["expected_findings"])


# ---- the snapshot records (store_connector.revenue) --------------------------------------------------------

def test_records_keep_status_and_exact_order_time_amounts_only():
    nodes = _nodes([
        order(1, lines=[{"sku": "A", "quantity": 3, "originalUnitPriceSet": money("0.10")}],
              codes=[code_app("X", amount="0.05")]),
        order(2, status="REFUNDED", refunded="100.00"),                  # counted: order-time sales
        order(3, status="AUTHORIZED"),
        order(4, cancelled=True),
        order(5, status="VOIDED"), order(6, status="EXPIRED"),
        order(7, extra={"currencyCode": "EUR"}),
        order(8, extra={"displayFinancialStatus": None}),
        order(9, more_lines=True), order(10, edited=True),
        order(11, lines=[{"sku": "A", "quantity": 1, "originalUnitPriceSet": money("5.001")}]),
        order(12, extra={"totalDiscountsSet": None}),
        order(13, total_discounts="500.00"),
        order(14, test=True), order(1),
    ])
    recs, counts = translate_revenue(nodes)
    by = {r.order_id: r for r in recs}
    assert (by["shopify-order-5001"].merchandise_gross_usd, by["shopify-order-5001"].discounts_usd) == (
        Decimal("0.30"), Decimal("0.05"))
    assert by["shopify-order-5002"].merchandise_gross_usd == Decimal("100.00")
    assert by["shopify-order-5003"].status == RevenueStatus.COUNTED
    assert by["shopify-order-5004"].status == RevenueStatus.CANCELLED
    assert by["shopify-order-5005"].status == by["shopify-order-5006"].status == RevenueStatus.PAYMENT_NOT_COMPLETED
    assert by["shopify-order-5007"].status == RevenueStatus.NOT_USD
    assert by["shopify-order-5008"].status == RevenueStatus.STATUS_UNKNOWN
    assert counts["counted_without_exact_amount"] == {"discounts_exceed_gross": 1, "edited": 1, "lines_over_cap": 1,
                                                      "money_format": 1, "no_discount_total": 1}
    assert counts["left_out"] == {"duplicate_in_read": 1, "test_order": 1}
    assert counts["orders_recorded"] == 13 and sum(counts["by_status"].values()) == 13
    for r in recs:
        assert set(r.model_dump()) == {"order_id", "placed_at", "status", "merchandise_gross_usd", "discounts_usd"}


def test_complete_from_is_the_window_start_unless_the_read_was_cut_short():
    class Read:
        truncated_by, window_start = None, START
        orders = _nodes([order(1, created=NOW - timedelta(days=3))])

    assert complete_from(Read()) == START
    Read.truncated_by = "max_orders"
    assert complete_from(Read()) == NOW - timedelta(days=3)


def test_record_model_refuses_inconsistent_records():
    good = _rec(U_DAYS[0], oid="x").model_dump()
    for bad in ({**good, "discounts_usd": None}, {**good, "status": "cancelled"},
                {**good, "discounts_usd": "60.00"}, {**good, "extra": 1}, {**good, "placed_at": "2026-10-01T00:00:00"},
                {**good, "merchandise_gross_usd": "-1.00", "discounts_usd": "0.00"}):
        with pytest.raises(ValueError):
            RevenueOrder.model_validate(bad)
    with pytest.raises(ValueError):
        RevenueAnomalyRules(baseline_days=14, min_baseline_days=21)


# ---- the switch and the snapshot ---------------------------------------------------------------------------

def test_switch_is_off_unless_exactly_1():
    assert revenue_anomaly_checks_enabled({}) is False
    for v in ("", "0", "true", "yes", "11"):
        assert revenue_anomaly_checks_enabled({"RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED": v}) is False
    assert revenue_anomaly_checks_enabled({"RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED": " 1 "}) is True


def _service(tmp_path, orders: list, *, enabled: bool, tz: str | None = LA) -> StoreService:
    fake = FakeShopify(orders=orders)
    tok = write_secret(tmp_path, "t", TOKEN)
    c = conn("acme", "acme-store", tok)
    if tz is not None:
        c["store_timezone"] = tz
    return StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                        transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                        compliance=AllowCompliance(), revenue_anomaly_checks_enabled=enabled)


def test_switch_off_keeps_the_snapshot_exactly_as_before(tmp_path):
    raw = _expand(_fixture("revenue_anomalies_steady.json"))[:40]
    off = _service(tmp_path, raw, enabled=False)
    off.sync("acme")
    snap = json.loads(off.snapshot("acme"))
    assert set(snap) == {"client_id", "snapshot_id", "data_source", "orders", "coverage"}
    assert "revenue" not in snap["coverage"] and ra.AGENT_ID not in snap["coverage"]["agents"]
    # AEGIS gremlin off_bytes (fix round 1, ordered by the coordinator): switch OFF, status has main's keys only
    assert "revenue_anomaly_checks" not in off.status("acme")
    # the same read with no store_timezone registered: the snapshot bytes do not depend on the new optional field
    sub = tmp_path / "bare"
    sub.mkdir()
    bare = _service(sub, raw, enabled=False, tz=None)
    bare.sync("acme")
    assert bare.snapshot("acme") == off.snapshot("acme")


def test_switch_on_adds_records_counts_and_coverage(tmp_path):
    raw = _expand(_fixture("revenue_anomalies_planted.json"))
    on = _service(tmp_path, raw, enabled=True)
    out = on.sync("acme")
    snap = json.loads(on.snapshot("acme"))
    rev = snap["coverage"]["revenue"]
    assert snap["coverage"]["agents"][ra.AGENT_ID]["covered"] is True
    assert rev["orders_recorded"] == len(snap["revenue_orders"]) == len(raw)
    assert rev["by_status"] == {"cancelled": 2, "counted": len(raw) - 2}
    assert (rev["store_timezone"], rev["timezone_source"], rev["timezone_resolved"]) == (LA, "registration", True)
    assert rev["complete_from"] == START.isoformat()
    assert (rev["complete_days"], rev["days_judged"], rev["reason_not_judged"]) == (59, 45, None)
    assert out["snapshot_id"] == snap["snapshot_id"]
    done = [e for e in on._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["revenue"]["orders_recorded"] == len(raw)


def test_store_timezone_registration_unset_bad_form_and_unknown_zone(tmp_path):
    raw = _expand(_fixture("revenue_anomalies_steady.json"))[:20]
    utc = _service(tmp_path, raw, enabled=True, tz=None)
    utc.sync("acme")
    rev = json.loads(utc.snapshot("acme"))["coverage"]["revenue"]
    assert (rev["store_timezone"], rev["timezone_source"]) == ("UTC", "default_utc")
    unknown = _service(tmp_path, raw, enabled=True, tz="Nowhere/Atlantis")
    unknown.sync("acme")
    cov = json.loads(unknown.snapshot("acme"))["coverage"]
    assert cov["agents"][ra.AGENT_ID]["covered"] is False and cov["revenue"]["timezone_resolved"] is False
    # AEGIS gremlin cfg_tz_probe (fix round 1, ordered by the coordinator): a malformed name no longer invalidates the
    # connections file; only this client's revenue check is off, with the reason, and the name is not echoed
    for bad in ("../etc/passwd", "/etc/localtime", "America/../../x", "a" * 65):
        svc = _service(tmp_path, raw, enabled=True, tz=bad)
        svc.sync("acme")
        cov = json.loads(svc.snapshot("acme"))["coverage"]
        assert cov["agents"][ra.AGENT_ID]["covered"] is False
        assert cov["revenue"]["reason_not_judged"] == "timezone_malformed"
        assert cov["revenue"]["store_timezone"] == "(malformed)" and bad not in json.dumps(cov)


# ---- the route and the end-to-end path ---------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api.app)


def _scan(client: TestClient, client_id: str) -> dict:
    """What a scan does with a snapshot that carries revenue records (the orchestrator-go call is not wired yet:
    docs/rr/wiring-lane-m.md): the order agents on the orders, this agent on the revenue records, then the report."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    rev = snap["coverage"]["revenue"]
    r = client.post(ROUTE, json={"client_id": client_id, "as_of": snap["coverage"]["taken_at"],
                                 "complete_from": rev["complete_from"], "store_timezone": rev["store_timezone"],
                                 "revenue_orders": snap["revenue_orders"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    findings += r.json()["findings"]
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "1" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def _wire(tmp_path, monkeypatch, name: str) -> dict:
    plan = _fixture(name)
    monkeypatch.setattr(api, "STORE", _service(tmp_path, _expand(plan), enabled=True))
    return plan


def test_planted_store_end_to_end_finds_every_planted_anomaly(client, tmp_path, monkeypatch):
    plan = _wire(tmp_path, monkeypatch, "revenue_anomalies_planted.json")
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    mine = [f for f in scan["findings"] if f["agent_id"] == ra.AGENT_ID]
    got = sorted((f["entity_id"], f["period_label"], f["methodology_id"]) for f in mine)
    assert got == sorted((e["entity_id"], e["period_label"], e["methodology_id"]) for e in plan["expected_findings"])
    for f in mine:
        assert f["leak_category"] == "revenue_anomaly" and f["evidence_class"] == "UNKNOWN"
        assert f["recoverable_value"] is None and "$" not in f["cause_description"]
        assert "America/Los_Angeles" in f["cause_description"]
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == ra.AGENT_ID)
    assert row["covered"] and row["findings"] == 7 and row["findings_without_figure"] == 7
    assert row["observed_usd_in_window"] is None and row["estimated_usd_in_window"] is None
    assert not [p for p in rep["projections"] if p["agent_id"] == ra.AGENT_ID]
    md = rr_report.render_markdown(rep)
    assert "| Revenue and order-volume anomalies | yes | 7 | — | — | — |" in md
    assert ("### Revenue and order-volume anomalies — store days from 2026-09-30 (`store-zero-order-day`)" in md)
    assert ("store days in time zone America/Los\\_Angeles (registered for the store). "
            "It judged 45 whole store days") in md


def test_steady_store_end_to_end_gives_zero_findings(client, tmp_path, monkeypatch):
    _wire(tmp_path, monkeypatch, "revenue_anomalies_steady.json")
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert scan["findings"] == []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Revenue and order-volume anomalies | yes | 0 | — | — | — |" in md
    assert "No findings in the covered checks for this window." in md


def test_route_needs_auth_and_refuses_bad_input(client):
    rec = _rec(U_DAYS[0], oid="x").model_dump(mode="json")
    body = {"client_id": "acme", "as_of": U_ASOF.isoformat(), "complete_from": U_FROM.isoformat(),
            "revenue_orders": [rec]}
    assert client.post(ROUTE, json=body).status_code == 401
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200 and r.json() == {"findings": []}
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    other = {**rec, "placed_at": U_DAYS[1].isoformat() + "T12:00:00+00:00"}
    for bad in ({**body, "as_of": future}, {**body, "as_of": "2026-10-01T06:00:00"},
                {**body, "complete_from": (U_ASOF + timedelta(seconds=1)).isoformat()},
                {**body, "complete_from": (U_ASOF - timedelta(days=367)).isoformat()},
                {**body, "store_timezone": "Mars/Olympus_Mons"}, {**body, "store_timezone": "../../etc/passwd"},
                {**body, "rules": {"min_baseline_days": 30}}, {**body, "rules": {"z_threshold_tenths": 101}},
                {**body, "rules": {"unknown": 1}}, {**body, "client_id": "a|b"},
                {**body, "revenue_orders": [{**rec, "status": "cancelled"}]},
                {**body, "revenue_orders": [rec, other]}):
        r = client.post(ROUTE, json=bad, headers=AUTH)
        assert r.status_code == 422, (bad, r.text)
    assert client.post(ROUTE, json={**body, "revenue_orders": [rec, rec]}, headers=AUTH).status_code == 200
