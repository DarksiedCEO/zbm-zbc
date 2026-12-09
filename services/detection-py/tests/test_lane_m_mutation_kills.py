"""Lane M mutation survivors (docs/rr/mutation-lane-m.md, run 48283602040 on e2c9230; MUT-M-01..31): one test per
survivor that is not equivalent, through the real route POST /agents/revenue-anomalies/detect where the behaviour
reaches it. Tests only: no production code changes. Fake orders only, no network.

Equivalent (argued in the lane report, not tested): MUT-M-04 (`up >=`: value == median fails the percentage gate
first), MUT-M-10/11 (Decimal precision 49/51: medians of integer order counts), MUT-M-13/14/15 (lru_cache sizes),
MUT-M-16 (`len < 40`: the ISO pattern matches at most 35 characters).
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
from agents import revenue_anomalies as ra
from conftest import TEST_SERVICE_TOKEN
from zbm_schema.revenue import RevenueAnomalyRules

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/revenue-anomalies/detect"
FIRST = date(2026, 9, 1)  # a Tuesday; day index 28 (2026-09-29) and 14 (2026-09-15) are Tuesdays too

# One store day: (counted orders, gross per order, discount per order), amounts as cent strings.
Day = tuple[int, str, str]


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _records(days: list[Day]) -> list[dict[str, str]]:
    recs: list[dict[str, str]] = []
    for i, (count, gross, disc) in enumerate(days):
        d = FIRST + timedelta(days=i)
        for j in range(count):
            placed = datetime(d.year, d.month, d.day, 8, j, tzinfo=timezone.utc)
            recs.append({"order_id": f"m{i:03d}-{j:03d}", "placed_at": placed.isoformat(), "status": "counted",
                         "merchandise_gross_usd": gross, "discounts_usd": disc})
    return recs


def _body(days: list[Day], rules: dict[str, int] | None = None) -> dict[str, object]:
    body: dict[str, object] = {
        "client_id": "acme", "store_timezone": "UTC", "revenue_orders": _records(days),
        "complete_from": f"{FIRST.isoformat()}T00:00:00Z",
        "as_of": f"{(FIRST + timedelta(days=len(days))).isoformat()}T00:00:00Z",
    }
    if rules is not None:
        body["rules"] = rules
    return body


def _texts(client: TestClient, days: list[Day], entity: str, rules: dict[str, int] | None = None) -> list[str]:
    r = client.post(ROUTE, headers=AUTH, json=_body(days, rules))
    assert r.status_code == 200, r.text[:400]
    return [f["cause_description"] for f in r.json()["findings"] if f["entity_id"] == entity]


FLAT: list[Day] = [(10, "10.00", "0.00")] * 28  # 28 days of 10 orders, $100 net a day


# ---- MUT-M-21 (default drop 30 -> 29), MUT-M-03 (`value * 100` -> `* 99`), MUT-M-01 (HUNDRED) ----------------

def test_a_net_sales_day_29_5_percent_down_is_not_a_drop_by_default(client: TestClient) -> None:
    assert _texts(client, [*FLAT, (10, "7.05", "0.00")], "store-daily-net-sales") == []


@pytest.mark.parametrize(("tuesday", "other"), [pytest.param("20.00", "10.00", id="median-edge"),
                                                 pytest.param("10.00", "20.00", id="weekday-median-edge")])
def test_each_drop_gate_holds_its_own_30_percent_edge(client: TestClient, tuesday: str, other: str) -> None:
    # $70.50 is 29.5% below the $100 median that binds; the other median ($200) is far above, so only that one gate
    # keeps the day out
    days: list[Day] = [(10, tuesday if i % 7 == 0 else other, "0.00") for i in range(28)]
    assert _texts(client, [*days, (10, "7.05", "0.00")], "store-daily-net-sales") == []
    assert len(_texts(client, [*days, (10, "7.00", "0.00")], "store-daily-net-sales")) == 1


def test_a_net_sales_day_exactly_30_percent_down_is_a_drop_with_its_percentages(client: TestClient) -> None:
    texts = _texts(client, [*FLAT, (10, "7.00", "0.00")], "store-daily-net-sales")
    assert len(texts) == 1, texts
    assert ("fell on 2026-09-29: on 2026-09-29 they were 70% of the median of the previous 28 complete store days "
            "and 70% of the median of their Tuesdays (the baseline days did not vary, so the percentage threshold "
            "alone decided). Counted orders that day: 10, against a median of 10.") in texts[0]


# ---- MUT-M-01 (HUNDRED 100 -> 99), MUT-M-05 (AOV weekday_median wd[0] -> wd[1]) -----------------------------

def test_an_aov_rise_states_both_ratios(client: TestClient) -> None:
    texts = _texts(client, [*FLAT, (10, "20.00", "0.00")], "store-average-order-value")
    assert len(texts) == 1, texts
    assert ("Average order value rose on 2026-09-29: on 2026-09-29 it was 200% of the median of the 28 previous "
            "store days with at least 10 orders and 200% of the median of their Tuesdays (the baseline days did not "
            "vary, so the percentage threshold alone decided); 10 orders that day.") in texts[0]


# ---- MUT-M-18/19 (default z 3.5 -> 3.4 / 3.6), MUT-M-07 (threshold text /11), MUT-M-08 (z text None) ---------
# Discount shares alternate 10% / 12% a day: centre 0.11, MAD 0.01, robust spread 0.014826. The points minimum is
# lowered and only the 29th day is judged (an earlier day's shorter baseline is lopsided); the z threshold is the default.

ALTERNATING: list[Day] = [(10, "100.00", "10.00" if i % 2 == 0 else "12.00") for i in range(28)]
ONE_POINT = {"discount_share_min_increase_points": 1, "min_baseline_days": 28}


def test_a_share_at_z_3_45_is_below_the_default_threshold(client: TestClient) -> None:
    # (0.1612 - 0.11) / 0.014826 = 3.453
    assert _texts(client, [*ALTERNATING, (10, "100.00", "16.12")], "store-discount-share", ONE_POINT) == []


def test_a_share_at_z_3_54_passes_the_default_threshold_and_says_so(client: TestClient) -> None:
    # (0.1625 - 0.11) / 0.014826 = 3.541
    texts = _texts(client, [*ALTERNATING, (10, "100.00", "16.25")], "store-discount-share", ONE_POINT)
    assert len(texts) == 1, texts
    assert ("on 2026-09-29 discounts took 16% of gross merchandise sales, against a median of 11% over the previous "
            "28 store days with sales and 11% on their Tuesdays (up 5 points; robust z-score 3.5, threshold 3.5). "
            "10 orders that day.") in texts[0]


def test_the_documented_defaults() -> None:
    assert RevenueAnomalyRules().model_dump() == {
        "baseline_days": 28, "min_baseline_days": 14, "z_threshold_tenths": 35, "drop_min_percent": 30,
        "min_baseline_median_orders": 5, "aov_min_change_percent": 25, "aov_min_orders": 10,
        "zero_min_baseline_median_orders": 8, "discount_share_min_increase_points": 10}


# ---- MUT-M-06: RA-5 judges a day whose baseline has exactly min_baseline_days days ---------------------------

def test_discount_share_is_judged_on_exactly_min_baseline_days(client: TestClient) -> None:
    days: list[Day] = [(10, "10.00", "0.00")] * 14 + [(10, "10.00", "3.00")]
    texts = _texts(client, days, "store-discount-share")
    assert len(texts) == 1, texts
    assert "against a median of 0% over the previous 14 store days with sales" in texts[0]


# ---- MUT-M-20, 22..31: RevenueAnomalyRules bounds, through the route ------------------------------------------

@pytest.mark.parametrize(("field", "value", "accepted"), [
    ("z_threshold_tenths", 20, True), ("z_threshold_tenths", 19, False),
    ("drop_min_percent", 5, True), ("drop_min_percent", 4, False),
    ("min_baseline_median_orders", 1, True), ("min_baseline_median_orders", 0, False),
    ("aov_min_change_percent", 5, True), ("aov_min_change_percent", 4, False),
    ("aov_min_change_percent", 500, True), ("aov_min_change_percent", 501, False),
    ("aov_min_orders", 100_000, True), ("aov_min_orders", 100_001, False),
    ("zero_min_baseline_median_orders", 100_000, True), ("zero_min_baseline_median_orders", 100_001, False),
    ("discount_share_min_increase_points", 1, True), ("discount_share_min_increase_points", 0, False),
])
def test_rules_bounds(client: TestClient, field: str, value: int, accepted: bool) -> None:
    r = client.post(ROUTE, headers=AUTH, json=_body([], {field: value}))
    assert r.status_code == (200 if accepted else 422), r.text[:400]
    if not accepted:
        assert ["body", "rules", field] in [e["loc"] for e in r.json()["detail"]]


# ---- MUT-M-12 (TIMEZONE_MAX_CHARS 64 -> 63) ------------------------------------------------------------------

def test_a_64_char_zone_name_is_refused_as_unknown_not_as_too_long(client: TestClient) -> None:
    for name, kind in (("A" * 64, "value_error"), ("A" * 65, "string_too_long")):
        r = client.post(ROUTE, headers=AUTH, json={**_body([]), "store_timezone": name})
        assert r.status_code == 422, r.text[:400]
        errs = [e for e in r.json()["detail"] if e["loc"] == ["body", "store_timezone"]]
        assert [e["type"] for e in errs] == [kind], errs
        assert name not in r.text  # never echoed


# ---- MUT-M-17 (the ISO-instant refusal says what is wanted) ---------------------------------------------------

@pytest.mark.parametrize("value", [1765238400, "1765238400", "2025-12-09"])
def test_a_non_iso_instant_is_refused_with_the_iso_reason(client: TestClient, value: object) -> None:
    r = client.post(ROUTE, headers=AUTH, json={**_body([]), "as_of": value})
    assert r.status_code == 422, r.text[:400]
    msgs = [e["msg"] for e in r.json()["detail"] if e["loc"] == ["body", "as_of"]]
    assert msgs and all("ISO-8601" in m for m in msgs), msgs


# ---- MUT-M-09: judgement_facts refuses a zone it cannot resolve (never the server's local zone) ---------------

def test_judgement_facts_refuses_an_unresolvable_zone() -> None:
    t = datetime(2026, 9, 29, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="store_timezone"):
        ra.judgement_facts([], as_of=t, complete_from=t - timedelta(days=28), store_timezone="Mars/Olympus_Mons")


# ---- MUT-M-02: a built store day is immutable (and hashable) ---------------------------------------------------

def test_day_stats_are_frozen() -> None:
    d = ra.DayStats(day=FIRST, orders=1, exact_orders=1, gross=Decimal("5.00"), discounts=Decimal("0.00"),
                    not_counted=0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        d.orders = 2  # type: ignore[misc]
    assert hash(d) == hash(dataclasses.replace(d))


# ---- AEGIS final round review item: "did not vary" with $0 days in the baseline -------------------------------
# 28 baseline days: 20 at $500 net and 8 at $0 (none on the judged weekday), then a $100 day. The log-scale baseline
# keeps only the positive days, so its spread is zero and Baseline.varied is computed over those alone; the text then
# says the baseline days "did not vary" although 8 of them were $0.

ZERO_DAYS = {1, 2, 8, 9, 15, 16, 22, 23}


def _with_zero_days(zero: Day) -> list[Day]:
    return [zero if i in ZERO_DAYS else (10, "50.00", "0.00") for i in range(28)] + [(10, "10.00", "0.00")]


ZERO_DAY_KINDS = [pytest.param((10, "50.00", "50.00"), id="fully-discounted"),
                  pytest.param((0, "0.00", "0.00"), id="no-orders")]


@pytest.mark.parametrize("zero", ZERO_DAY_KINDS)
def test_zero_dollar_baseline_days_still_give_the_drop(client: TestClient, zero: Day) -> None:
    texts = _texts(client, _with_zero_days(zero), "store-daily-net-sales")
    assert len(texts) == 1, texts
    assert "fell on 2026-09-29" in texts[0]


@pytest.mark.xfail(strict=True, reason="REAL DEFECT (AEGIS final round, Lane M): _baseline computes `varied` over the "
                   "positive values only on the log scale, so a baseline of {$0 x8, $500 x20} is described as 'the "
                   "baseline days did not vary' although 8 of its days were $0")
@pytest.mark.parametrize("zero", ZERO_DAY_KINDS)
def test_zero_dollar_baseline_days_are_not_called_unvarying(client: TestClient, zero: Day) -> None:
    texts = _texts(client, _with_zero_days(zero), "store-daily-net-sales")
    assert len(texts) == 1, texts
    assert "did not vary" not in texts[0], texts[0]
