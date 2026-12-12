"""Lane L LL11-F5 (High, AEGIS round 3 on 8191d59 / 721b14c): the default store read covers the last 60 days, so each
daily scan loses its oldest day. The oldest breaking block of a long surge lost the baseline it is judged on, the
next block became "first" and the onset moved: new finding ids (2026-10-21, 2026-10-23) re-claimed uses that
2026-10-20 already held ($670.90 + $533.33 + $384.76 = $1,588.99 against at most $720.00 recorded on those uses).

Now an episode whose onset may be older than the read can judge is not reported: one id, or silence, never a
second id over the same uses. The scans go through the real route (POST /agents/coupon-leaks/detect) with a fresh
60-day window per day, as store_connector reads it. Fake data only."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import NOW
from conftest import TEST_SERVICE_TOKEN
from test_lane_l_support import use
from zbm_schema.coupons import CouponUse


@pytest.fixture(autouse=True)
def _coupon_claim_ledger(monkeypatch):
    """docs/rr/coupon-leaks.md section 6: the route reports only through the claim book; one in-memory ledger."""
    from _coupon_ledger import use_memory_claim_book
    return use_memory_claim_book(monkeypatch, api)


AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/coupon-leaks/detect"
STORE_READ_DAYS = 60            # store_connector.config: default lookback_days
BACK = 90                       # every scan is this many days before NOW: the route refuses a future as_of
_SPAN = re.compile(r"(\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d)")


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(api.app)


def scan(client: TestClient, records: list[CouponUse], shift: int) -> list[dict]:
    """The findings of the daily scan ``shift`` days after NOW - BACK: a fresh read of the last 60 days, via the
    route."""
    as_of = NOW + timedelta(days=shift - BACK)
    rows = [r.model_dump(mode="json") for r in records
            if as_of - timedelta(days=STORE_READ_DAYS) <= r.placed_at <= as_of]
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": as_of.isoformat(), "coupon_uses": rows}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["findings"]


def held_by_id(client: TestClient, records: list[CouponUse], shifts: range) -> dict[str, dict]:
    """What a ledger keeping each finding id would hold after the daily scans: {period_label: {first, last day
    covered, the last figure reported}}."""
    out: dict[str, dict] = {}
    for shift in shifts:
        for f in scan(client, records, shift):
            lo, hi = (date.fromisoformat(x) for x in _SPAN.search(f["cause_description"]).groups())
            held = out.setdefault(f["period_label"], {"lo": lo, "hi": hi})
            held["lo"], held["hi"] = min(held["lo"], lo), max(held["hi"], hi)
            value = f["recoverable_value"]
            held["figure"] = Decimal(value["amount_usd"]) if value else Decimal(0)
    return out


def recorded(records: list[CouponUse], lo: date, hi: date) -> Decimal:
    return sum((r.sole_code_discount_usd or Decimal(0) for r in records if lo <= r.placed_at.date() <= hi),
               Decimal(0))


def assert_one_claim(records: list[CouponUse], held: dict[str, dict]) -> None:
    """No two ids over overlapping days, and no id holding more than the dollars recorded on its days."""
    spans = sorted((h["lo"], h["hi"], label) for label, h in held.items())
    for (_lo1, hi1, a), (lo2, _hi2, b) in zip(spans, spans[1:]):
        assert hi1 < lo2, f"{a} and {b} claim the same days"
    for label, h in held.items():
        assert h["figure"] <= recorded(records, h["lo"], h["hi"]), label


def aegis_long_surge() -> list[CouponUse]:
    """AEGIS LL11-F5 (moved BACK days earlier): one use every other day for 190 days, then 6 uses a day from the
    onset (AEGIS: 2026-10-20) on, still going."""
    base = [use("ROLL", BACK + d, oid=f"roll-b{d}") for d in range(10, 200, 2)]
    return base + [use("ROLL", BACK + d, hour=2, oid=f"roll-s{d}-{i}") for d in range(-40, 5) for i in range(6)]


def test_aegis_ll11_f5_a_long_surge_keeps_one_id_then_goes_silent_through_the_route(client):
    records = aegis_long_surge()
    onset = (date(2026, 10, 20) - timedelta(days=BACK)).isoformat()
    held = held_by_id(client, records, range(0, 45))
    assert list(held) == [onset]                             # was the onset, onset + 1 day, onset + 3 days
    assert held[onset]["figure"] == Decimal("670.90")         # its last figure, scan 33 (as AEGIS measured)
    assert scan(client, records, 33)[0]["period_label"] == onset
    assert all(scan(client, records, s) == [] for s in (34, 35, 36, 40))    # silent, never re-labelled
    assert_one_claim(records, held)


def test_a_surge_with_a_weak_first_week_keeps_one_id_under_the_rolling_read(client):
    """A sparse earlier rate (one use in four days) and a surge that starts weakly (1, 3, 2 uses): a lone use is
    never the onset, and the day the onset rolls out of judgement the episode goes silent."""
    daily = [1, 3, 2, 5, 6, 5, 3, 5, 1, 2, 3, 2, 5, 2, 5, 3, 4, 3, 4, 4, 5]
    onset_day = BACK - 28
    records = [use("WEAK", d, oid=f"weak-b{d}") for d in range(onset_day + 1, BACK + 200, 4)]
    records += [use("WEAK", onset_day - i, hour=2, oid=f"weak-s{i}-{n}") for i, k in enumerate(daily)
                for n in range(k)]
    held = held_by_id(client, records, range(20, 75))
    assert len(held) == 1                                     # was three ids (onset, + 2 days, + 5 days)
    assert_one_claim(records, held)


@pytest.mark.parametrize("pace", [3, 6])
@pytest.mark.parametrize("every", [1, 2, 4])
@pytest.mark.parametrize(("onset_day", "length"), [(4, 45), (-10, 12), (2, 30)])
def test_a_steady_surge_never_gets_a_second_id_as_the_read_rolls(client, pace, every, onset_day, length):
    onset_day += BACK
    records = [use("STEADY", d, oid=f"st-b{d}") for d in range(onset_day + 1, BACK + 200, every)]
    records += [use("STEADY", d, hour=2, oid=f"st-s{d}-{n}") for d in range(onset_day - length + 1, onset_day + 1)
                for n in range(pace)]
    held = held_by_id(client, records, range(0, 70))
    assert len(held) <= 1, sorted(held)
    assert_one_claim(records, held)
