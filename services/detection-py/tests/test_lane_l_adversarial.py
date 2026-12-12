"""Lane L tester (eng-leak-11): adversarial tests for coupon-leaks-v1, from the spec (fake data only).

Each test names the spec line it holds the detector to. Tests marked xfail(strict=True) reproduce a defect recorded
in /home/claude/briefs/coupon-findings.md (id in the reason); they turn into a failure the moment the defect is fixed,
so the marker is removed with the fix.
"""

from __future__ import annotations

import json
import random
import time
import tracemalloc
from datetime import timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import NOW, code_app, order
from agents import coupon_leaks as cl
from conftest import TEST_SERVICE_TOKEN
from store_connector import shopify_models as m
from store_connector.coupons import translate_coupon_uses
from store_connector.translate import translate
from test_lane_l_support import DAY0, at, floor_figure, oracle_breaks, spread, use, uses_by_day
from zbm_schema.coupons import CouponUse


@pytest.fixture(autouse=True)
def _coupon_claim_ledger(monkeypatch):
    """docs/rr/coupon-leaks.md section 6: the route reports only through the claim book; one in-memory ledger."""
    from _coupon_ledger import use_memory_claim_book
    return use_memory_claim_book(monkeypatch, api)


AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/coupon-leaks/detect"
BASE5 = {34: 1, 28: 1, 22: 1, 16: 1, 10: 1}          # 5 uses, first use day 34 -> d = 28 for the newest block


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def detect(records: list[CouponUse], as_of=NOW) -> list:
    return cl.detect(records, client_id="acme", as_of=as_of)


def post(client: TestClient, records: list, as_of=NOW):
    rows = [r.model_dump(mode="json") if isinstance(r, CouponUse) else r for r in records]
    return client.post(ROUTE, json={"client_id": "acme", "as_of": as_of.isoformat(), "coupon_uses": rows},
                       headers=AUTH)


def flagged(records: list[CouponUse], as_of=NOW) -> set[str]:
    """Entity ids the detector flags, after checking it agrees with the spec oracle on which codes break."""
    got = {f.entity_id for f in detect(records, as_of)}
    assert {k.upper() for k in oracle_breaks(records, as_of)} == got
    return got


def _clean(findings: list) -> list[dict]:
    return [f.model_dump(mode="json", exclude={"detected_at"}) for f in findings]


# ---- exact threshold edges ------------------------------------------------------------------------------------

def _breaks(records: list[CouponUse], as_of=NOW) -> set[str]:
    """Entity ids with a breaking run in the decomposition (before the C8 cross-read check), one code per call."""
    counts: dict[int, int] = {}
    for r in records:
        i = (as_of.date() - r.placed_at.astimezone(timezone.utc).date()).days
        counts[i] = counts.get(i, 0) + 1
    runs = cl._decompose([counts.get(i, 0) for i in range(max(counts) + 1)], cl.CouponLeakRules())[0]
    return {records[0].code.upper()} if runs else set()


def test_19_surge_uses_do_not_break_and_20_do():
    assert flagged(uses_by_day("EDGEK", {**BASE5, **spread(19, range(0, 7))})) == set()
    twenty = uses_by_day("EDGEK", {**BASE5, **spread(20, range(0, 7))})
    assert {k.upper() for k in oracle_breaks(twenty, NOW)} == _breaks(twenty) == {"EDGEK"}
    # Re-pinned by eng-leak-45 (C8, Dec 11): the 20-use surge breaks but is withheld. It runs up to the as-of day,
    # and a read of this code starting on day 28 judges no block; if the coming days break a block whose oldest hot
    # day is the as-of day, that read opens it as its own id over a day this episode claims.
    assert detect(twenty) == []


def test_3_99x_does_not_break_and_exactly_4x_does():
    # d = 21 (days 7..27). 133*21 = 2793 = 3.99 x 100*7; 132*21 = 2772 = 4.00 x 99*7.
    under = uses_by_day("RATE", {**spread(100, range(7, 28)), **spread(133, range(0, 7))})
    exact = uses_by_day("RATE", {**spread(99, range(7, 28)), **spread(132, range(0, 7))})
    assert flagged(under) == set()
    assert flagged(exact) == {"RATE"}


def test_20_history_days_do_not_qualify_and_21_do():
    twenty = uses_by_day("DAYS", {26: 1, 20: 1, 15: 1, 10: 1, 7: 1, **spread(40, range(0, 7))})
    twenty_one = uses_by_day("DAYS", {27: 1, 20: 1, 15: 1, 10: 1, 7: 1, **spread(40, range(0, 7))})
    assert flagged(twenty) == set()
    assert flagged(twenty_one) == {"DAYS"}


def test_4_history_uses_do_not_qualify_and_5_do():
    four = uses_by_day("HIST", {34: 1, 28: 1, 22: 1, 16: 1, **spread(40, range(0, 7))})
    five = uses_by_day("HIST", {**BASE5, **spread(40, range(0, 7))})
    assert flagged(four) == set()
    assert flagged(five) == {"HIST"}


def test_edges_hold_through_the_http_route(client):
    under = uses_by_day("RATE", {**spread(100, range(7, 28)), **spread(133, range(0, 7))})
    exact = uses_by_day("RATE", {**spread(99, range(7, 28)), **spread(132, range(0, 7))})
    assert post(client, under).json()["findings"] == []
    assert [f["entity_id"] for f in post(client, exact).json()["findings"]] == ["RATE"]


# ---- case, unicode look-alikes and whitespace -----------------------------------------------------------------

def test_case_variants_and_outer_whitespace_merge_into_one_code():
    base = uses_by_day("save10", BASE5)
    surge = [u.model_copy(update={"code": ("SAVE10", "Save10", " SAVE10 ", "sAvE10　")[i % 4]})
             for i, u in enumerate(uses_by_day("x", spread(30, range(0, 7))))]
    (f,) = detect(base + surge)
    assert f.entity_id == "SAVE10" and "redeemed 30 times" in f.cause_description


@pytest.mark.parametrize("lookalike", ["ＳＡＶＥ１０", "ЅАVЕ10", "SAVE 10", "SAVE​10"],
                         ids=["fullwidth", "cyrillic", "inner_space", "zero_width"])
def test_lookalike_codes_stay_separate_and_never_borrow_a_real_codes_history(lookalike):
    # SAVE10 has a history; the look-alike has only a burst. Merged, SAVE10 would get a false surge and dollars.
    records = uses_by_day("SAVE10", BASE5) + uses_by_day(lookalike, spread(30, range(0, 7)))
    assert detect(records) == []


def test_two_different_codes_never_share_an_entity_id(client):
    rows = []
    for code in ("INVITE", "ınvıte"):          # 'ınvıte' (dotless i) is not the same code as INVITE
        rows += uses_by_day(code, {**BASE5, **spread(30, range(0, 7))})
    r = post(client, rows)
    assert r.status_code == 200, r.text[:300]
    ids = [f["entity_id"] for f in r.json()["findings"]]
    assert len(ids) == 2 and len(set(ids)) == 2


def test_whitespace_only_and_control_codes_do_not_break_the_request(client):
    rows = uses_by_day("REAL", {**BASE5, **spread(30, range(0, 7))})
    rows += [use("   ", 1), use("　", 2), use("\t", 3)]
    r = post(client, rows)
    assert r.status_code == 200, r.text[:300]
    assert [f["entity_id"] for f in r.json()["findings"]] == ["REAL"]
    # From the store: a code with a control character is left out and counted, not cut or merged.
    nodes = [m.OrderNode.model_validate_json(json.dumps(order(1, codes=[code_app("BAD\nCODE", pct=10.0)])))]
    records, counts = translate_coupon_uses(nodes, translate(nodes)[0])
    assert records == [] and counts["left_out"] == {"discount_code_format": 1}


# ---- UTC days ---------------------------------------------------------------------------------------------------

def _twenty_at(when) -> list[CouponUse]:
    return [CouponUse(order_id=f"utc-{i}", code="MIDNIGHT", placed_at=when) for i in range(20)]


def test_midnight_utc_starts_the_day_and_one_second_earlier_is_the_day_before():
    base = uses_by_day("MIDNIGHT", BASE5)
    (f,) = detect(base + _twenty_at(at(6, hour=0)))                       # 2026-10-18T00:00:00Z
    assert f.period_label == "2026-10-18"
    (g,) = detect(base + _twenty_at(at(6, hour=0) - timedelta(seconds=1)))   # 2026-10-17T23:59:59Z
    assert g.period_label == "2026-10-17"
    local = (at(6, hour=0)).astimezone(timezone(timedelta(hours=-5)))       # 2026-10-17T19:00:00-05:00
    (h,) = detect(base + _twenty_at(local))
    assert h.period_label == "2026-10-18"


def test_a_use_at_as_of_counts_and_one_microsecond_later_does_not():
    base = uses_by_day("ASOF", {**BASE5, 2: 19})
    at_as_of = CouponUse(order_id="asof-1", code="ASOF", placed_at=NOW)
    after = CouponUse(order_id="asof-1", code="ASOF", placed_at=NOW + timedelta(microseconds=1))
    assert [f.entity_id for f in detect(base + [at_as_of])] == ["ASOF"]
    assert detect(base + [after]) == []


def test_as_of_day_is_the_utc_day_even_when_as_of_carries_another_offset():
    # 2026-10-24T20:00-05:00 is 2026-10-25T01:00Z: the as-of day is Oct 25 (UTC), so the surge on day 0 and -1
    # (Oct 24 and 25 UTC) counts whole: 20 uses. Were the local day (Oct 24) used, the 10 uses of Oct 25 UTC would
    # fall after the last day and 10 uses could not break.
    # Re-pinned by eng-leak-11 in review round 3 (Q-L4): the label was "2026-10-19" (the newest 7-day block's first
    # day), which is the LL11-F1 moving label; after the F1 fix the label is the surge's onset day, Oct 24 UTC.
    as_of = (DAY0 + timedelta(days=1, hours=1)).astimezone(timezone(timedelta(hours=-5)))
    records = uses_by_day("ZONE", BASE5) + [use("ZONE", -1, hour=0) for _ in range(10)] + \
        [use("ZONE", 0, hour=3) for _ in range(10)]
    (f,) = detect(records, as_of=as_of)
    assert f.period_label == "2026-10-24"
    assert "redeemed 20 times in the 2 days 2026-10-24 to 2026-10-25" in f.cause_description


# ---- stacked and sole uses; the same order twice ----------------------------------------------------------------

def test_stacked_uses_count_but_add_no_dollars():
    base = uses_by_day("MIX", BASE5)
    surge = uses_by_day("MIX", spread(12, range(0, 7)), amount="7.77") + \
        uses_by_day("MIX", spread(18, range(0, 7)), amount=None)
    (f,) = detect(base + surge)
    assert "redeemed 30 times" in f.cause_description
    # k = 30, b = 5, d = 28: 12 x $7.77 = $93.24 x (840 - 35)/840 -> 9324 x 805/840 = 8935.5 -> $89.35
    assert f.recoverable_value.amount_usd == floor_figure([Decimal("7.77")] * 12, 30, 5, 28) == Decimal("89.35")
    (g,) = detect(base + uses_by_day("MIX", spread(30, range(0, 7)), amount=None))
    assert g.recoverable_value is None and g.evidence_class.value == "UNKNOWN" and "$" not in g.cause_description


def test_an_exact_repeat_of_a_row_counts_once(client):
    rows = uses_by_day("TWICE", {**BASE5, **spread(30, range(0, 7))})
    once = post(client, rows).json()["findings"]
    twice = post(client, rows + rows[-10:]).json()["findings"]
    strip = [{k: v for k, v in f.items() if k != "detected_at"} for f in once]
    assert strip == [{k: v for k, v in f.items() if k != "detected_at"} for f in twice]
    # 19 surge uses repeated: still 19, still no finding.
    short = uses_by_day("TWICE", {**BASE5, **spread(19, range(0, 7))})
    assert post(client, short + short[-19:]).json()["findings"] == []


def test_one_order_with_the_same_code_in_two_spellings_counts_once(client):
    rows = uses_by_day("CASE", {**BASE5, **spread(30, range(0, 7))})
    last = rows[-1]
    rows.append(last.model_copy(update={"code": "case", "sole_code_discount_usd": None}))
    r = post(client, rows)
    assert r.status_code == 200, r.text[:300]
    assert "redeemed 30 times" in r.json()["findings"][0]["cause_description"]


# ---- amounts and currencies -------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", ["-1.00", "0.00", "0", "NaN", "Infinity", "-Infinity", "10.001", "1e400",
                                 "1000000000000000.00", 1.5, -2, True, ""],
                         ids=lambda v: repr(v))
def test_bad_amounts_are_refused_with_422_never_500(client, bad):
    rows = [r.model_dump(mode="json") for r in uses_by_day("AMT", {**BASE5, **spread(30, range(0, 7))})]
    rows[-1]["sole_code_discount_usd"] = bad
    r = post(client, rows)
    assert r.status_code == 422, (bad, r.status_code, r.text[:200])


def test_huge_but_legal_amounts_never_give_a_500_or_a_rounded_up_figure(client):
    rows = uses_by_day("HUGE", BASE5) + uses_by_day("HUGE", spread(30, range(0, 7)), amount="999999999999999.99")
    r = post(client, rows)
    assert r.status_code in (200, 422), r.text[:300]
    one = uses_by_day("ONEBIG", BASE5) + uses_by_day("ONEBIG", spread(29, range(0, 7)), amount=None) + \
        [use("ONEBIG", 0, amount="999999999999999.99", hour=5)]
    (f,) = detect(one)
    assert f.recoverable_value.amount_usd == floor_figure([Decimal("999999999999999.99")], 30, 5, 28)


def test_orders_in_another_currency_count_as_uses_but_carry_no_amount():
    nodes = []
    for i in range(30):
        nodes.append(order(100 + i, codes=[code_app("EURO", pct=10.0)], created=at(i % 7, hour=2),
                           extra={"currencyCode": "EUR"}))
    nodes += [order(200 + d, codes=[code_app("EURO", pct=10.0)], created=at(d, hour=2), extra={"currencyCode": "EUR"})
              for d in BASE5]
    parsed = [m.OrderNode.model_validate_json(json.dumps(n)) for n in nodes]
    records, counts = translate_coupon_uses(parsed, translate(parsed)[0])
    assert counts["uses"] == 35 and counts["uses_with_exact_amount"] == 0
    (f,) = detect(records)
    assert f.recoverable_value is None and f.evidence_class.value == "UNKNOWN"


# ---- coverage cap -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("n,covered", [(1000, True), (1001, False)])
def test_1000_uses_are_covered_and_1001_are_not(n, covered):
    nodes = [m.OrderNode.model_validate_json(json.dumps(
        order(i, codes=[code_app(f"C{i % 7}", pct=10.0)], created=NOW - timedelta(minutes=i)))) for i in range(n)]
    records, counts = translate_coupon_uses(nodes, translate(nodes)[0])
    assert counts["uses"] == n and counts["over_request_cap"] is (not covered)


def test_exactly_1000_rows_go_through_the_route_and_1001_are_refused(client):
    rows = [use(f"K{i % 500}", (0, 400)[i % 2] if i < 1000 else 3) for i in range(1001)]
    t = time.perf_counter()
    assert post(client, rows[:1000]).status_code == 200
    assert time.perf_counter() - t < 20                       # 500 codes, each spanning 400 days: the worst shape
    assert post(client, rows).status_code == 422


# ---- finding id stability ---------------------------------------------------------------------------------------

def test_a_finished_surge_keeps_its_finding_id_on_the_next_two_days():
    records = uses_by_day("DONE", {**{d: 1 for d in range(12, 45, 3)}, **spread(30, range(5, 12))})
    ids = {(f.finding_id, f.period_label) for d in range(3) for f in detect(records, as_of=NOW + timedelta(days=d))}
    assert len(ids) == 1


def test_a_surge_still_running_keeps_its_finding_id_on_the_next_day():
    base = uses_by_day("LIVE", {d: 1 for d in range(10, 40, 2)})
    ids = []
    for shift in range(3):                                       # the surge began 2026-10-20 and is still going
        surge = [use("LIVE", d, hour=2) for d in range(-shift, 5) for _ in range(6)]
        found = detect(base + surge, as_of=NOW + timedelta(days=shift))
        # Re-pinned by eng-leak-45 (C8): withheld on the first day (see test_lane_l_fixes, scan 0).
        if shift == 0:
            assert found == []
            continue
        (f,) = found
        ids.append(f.finding_id)
    assert len(ids) == 2 and len(set(ids)) == 1


# ---- order independence, idempotence, scale ---------------------------------------------------------------------

def _mixed() -> list[CouponUse]:
    out = uses_by_day("ALPHA", {**BASE5, **spread(30, range(0, 7))})
    out += uses_by_day("beta", {**{d: 2 for d in range(8, 40)}, **spread(80, range(1, 8))}, amount="3.33")
    out += uses_by_day("GAMMA", {d: 3 for d in range(0, 60)})
    out += uses_by_day("delta", spread(40, range(0, 4)))
    return out


def test_shuffled_records_give_the_same_findings():
    records = _mixed()
    want = _clean(detect(records))
    assert [f["entity_id"] for f in want] == ["ALPHA", "BETA"]
    rnd = random.Random(20261208)
    for _ in range(5):
        shuffled = records[:]
        rnd.shuffle(shuffled)
        assert _clean(detect(shuffled)) == want


def test_reruns_through_the_route_are_idempotent(client):
    records = _mixed()
    a = post(client, records).json()["findings"]
    b = post(client, list(reversed(records))).json()["findings"]
    def strip(fs: list[dict]) -> list[dict]:          # the route answers in input-group order; compare as a set
        return sorted(({k: v for k, v in f.items() if k != "detected_at"} for f in fs), key=lambda f: f["finding_id"])
    assert strip(a) == strip(b) and len(a) == 2


def test_100k_uses_run_in_bounded_time_and_memory():
    records = [CouponUse(order_id=f"big-{i}", code=f"C{i % 50}", placed_at=at(i % 60, hour=i % 20))
               for i in range(100_000)]
    tracemalloc.start()
    t = time.perf_counter()
    findings = detect(records)
    elapsed = time.perf_counter() - t
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert findings == []                                        # steady codes
    assert elapsed < 30 and peak < 256 * 2**20, (elapsed, peak)
