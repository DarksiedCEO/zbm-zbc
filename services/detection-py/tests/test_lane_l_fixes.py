"""Lane L fix round (eng-leak-14): tests for LL11-F1..F4 (/home/claude/briefs/coupon-findings.md). Fake data only.

F1 one finding per code per surge episode, id anchored to the onset; F2 entity ids never shared; F3 one order with one
code in two spellings counts once; F4 only simple case variants are merged.
"""

from __future__ import annotations

from datetime import timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import NOW
from agents import coupon_leaks as cl
from conftest import TEST_SERVICE_TOKEN
from test_lane_l_support import DAY0, spread, use, uses_by_day
from zbm_schema.coupons import CouponUse, code_key


@pytest.fixture(autouse=True)
def _coupon_claim_ledger(monkeypatch):
    """docs/rr/coupon-leaks.md section 9: the route reports only through the claim book; one in-memory ledger."""
    from _coupon_ledger import use_memory_claim_book
    return use_memory_claim_book(monkeypatch, api)


AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/coupon-leaks/detect"
BASE5 = {34: 1, 28: 1, 22: 1, 16: 1, 10: 1}


def detect(records: list[CouponUse], as_of=NOW) -> list:
    return cl.detect(records, client_id="acme", as_of=as_of)


def post(records: list[CouponUse], as_of=NOW):
    rows = [r.model_dump(mode="json") for r in records]
    return TestClient(api.app).post(ROUTE, json={"client_id": "acme", "as_of": as_of.isoformat(),
                                                 "coupon_uses": rows}, headers=AUTH)


# ---- F1: one finding per surge episode ---------------------------------------------------------------------------

def _live(shift: int, *, days_running: int = 5) -> list[CouponUse]:
    """Baseline every other day on days 10..38; 6 uses a day from 2026-10-20 (day 4) up to the scan day."""
    base = uses_by_day("LIVE", {d: 1 for d in range(10, 40, 2)})
    return base + [use("LIVE", d, hour=2, oid=f"live-{d}-{i}") for d in range(-shift, days_running) for i in range(6)]


def test_a_running_surge_keeps_one_id_for_twenty_days_and_its_figure_counts_each_use_once():
    seen = []
    for shift in range(20):
        found = detect(_live(shift), as_of=NOW + timedelta(days=shift))
        # Re-pinned by eng-leak-45 (C8, Dec 11): scans 0 and 7..10 withhold the finding. A read of this code
        # starting later (23 days back at scan 7) judges no block over the surge, yet the block of the as-of day
        # (still partial) and the days after it could break later and open an id on the as-of day, which this
        # episode claims. From scan 11 the episode no longer reaches the as-of day and is reported again under the
        # same id.
        if shift == 0 or 7 <= shift <= 10:
            assert found == []
            with pytest.MonkeyPatch.context() as m:            # the episode itself is unchanged: pin it below
                m.setattr(cl, "_certified", lambda _p, _c, episodes, _r: set(episodes))
                found = detect(_live(shift), as_of=NOW + timedelta(days=shift))
        (f,) = found
        seen.append(f)
    assert {f.finding_id for f in seen} == {seen[0].finding_id}
    assert {f.period_label for f in seen} == {"2026-10-20"}                 # the onset, not a moving block
    # While its newest 7-day block still breaks (scans 0..10) the episode grows by one day (6 uses) a scan and the
    # one finding is recomputed. From scan 11 the newest block's own baseline holds enough surge days that 6 a day
    # is no longer 4x the code's rate: the episode stops growing and the finding stays exactly as it was.
    for shift, f in enumerate(seen):
        uses = 6 * (5 + min(shift, 10))
        assert f"redeemed {uses} times" in f.cause_description
        # Never more than what Shopify recorded on the episode's uses ($10.00 each): no day is claimed twice.
        assert f.recoverable_value.amount_usd <= Decimal("10.00") * uses
    amounts = [f.recoverable_value.amount_usd for f in seen[:11]]
    assert amounts == sorted(amounts) and len(set(amounts)) == len(amounts)
    frozen = [f.model_dump(exclude={"detected_at"}) for f in seen[10:]]
    assert all(x == frozen[0] for x in frozen)


def test_the_running_surge_figure_is_the_episode_figure_exactly():
    assert detect(_live(0)) == []                     # re-pinned by eng-leak-45 (C8): withheld on scan 0 (above)
    with pytest.MonkeyPatch.context() as m:           # the episode and its figure are unchanged: pinned here
        m.setattr(cl, "_certified", lambda _p, _c, episodes, _r: set(episodes))
        (f,) = detect(_live(0))
    # Onset day 4 (2026-10-20), as-of day 0: L = 5 days, k = 30; baseline days 5..38: b = 15 over d = 34.
    # 30 x $10.00 x (30*34 - 15*5)/(30*34) = 30000 x 945/1020 = 27794.1 cents -> $277.94.
    assert f.recoverable_value.amount_usd == Decimal("277.94")
    assert "in the 5 days 2026-10-20 to 2026-10-24, against 15 times in the 34 days before" in f.cause_description


def test_a_second_surge_after_a_full_quiet_window_is_a_new_episode_and_a_short_gap_is_not():
    base = {d: 1 for d in range(40, 80, 2)}                      # 20 uses, first use day 78
    first = spread(30, range(30, 35))                            # days 30..34
    late = spread(30, range(0, 5))                               # days 0..4: 25 days later, past a full window
    findings = detect(uses_by_day("TWICE", {**base, **first, **late}))
    assert [f.period_label for f in findings] == ["2026-09-20", "2026-10-20"]
    assert len({f.finding_id for f in findings}) == 2
    # The older episode's finding is the same as when it was the only one (same id, same figure).
    (alone,) = detect(uses_by_day("TWICE", {**base, **first}))
    assert alone.model_dump(exclude={"detected_at"}) == findings[0].model_dump(exclude={"detected_at"})
    # A burst 3 days after the first ends (inside one window): still one episode, one finding.
    close = spread(30, range(23, 27))
    (one,) = detect(uses_by_day("TWICE", {**base, **first, **close}))
    assert one.period_label == "2026-09-20" and "redeemed 60 times" in one.cause_description


def test_utc_day_of_as_of_with_another_offset_counts_both_utc_days():
    # Same records as test_lane_l_adversarial's as-of-offset test: as_of 2026-10-24T20:00-05:00 = 10-25T01:00Z.
    as_of = (DAY0 + timedelta(days=1, hours=1)).astimezone(timezone(timedelta(hours=-5)))
    records = uses_by_day("ZONE", BASE5) + [use("ZONE", -1, hour=0) for _ in range(10)] + \
        [use("ZONE", 0, hour=3) for _ in range(10)]
    (f,) = detect(records, as_of=as_of)
    assert f.period_label == "2026-10-24"                       # the onset; both UTC days are in the episode
    assert "redeemed 20 times in the 2 days 2026-10-24 to 2026-10-25" in f.cause_description


# ---- F2: entity ids ------------------------------------------------------------------------------------------------

def test_the_entity_id_is_decided_on_the_key_never_on_its_upper_case():
    assert cl.entity_id_for(code_key("INVITE")) == "INVITE"
    assert cl.entity_id_for(code_key("ınvıte")).startswith("code-sha256-")
    assert cl.entity_id_for(code_key("İNVİTE")).startswith("code-sha256-")


def test_colliding_hash_ids_are_kept_apart_and_the_request_is_not_refused(monkeypatch):
    monkeypatch.setattr(cl, "_digest", lambda key: "0" * 64)       # every non-ASCII key hashes alike
    rows = []
    for code in ("été", "ünï", "ñoño"):
        rows += uses_by_day(code, {**BASE5, **spread(30, range(0, 7))})
    r = post(rows)
    assert r.status_code == 200, r.text[:300]
    ids = [f["entity_id"] for f in r.json()["findings"]]
    assert len(ids) == 3 and len(set(ids)) == 3 and all(len(i) <= 64 for i in ids)
    assert sorted(ids) == sorted(f.entity_id for f in detect(rows))   # route and direct call agree


# ---- F3: one order, one code, two spellings -------------------------------------------------------------------------

def test_two_spellings_on_one_order_count_once_and_disagreeing_amounts_add_no_dollars():
    surge = uses_by_day("CASE", spread(30, range(0, 7)), amount=None)
    one = surge[0]
    a = one.model_copy(update={"sole_code_discount_usd": Decimal("10.00")})
    b = a.model_copy(update={"code": "case", "sole_code_discount_usd": Decimal("99.00")})
    rest = uses_by_day("CASE", BASE5) + surge[1:]
    (f,) = detect(rest + [a, b])
    assert "redeemed 30 times" in f.cause_description and f.recoverable_value is None
    (g,) = detect(rest + [a, a.model_copy(update={"code": "Case"})])    # amounts agree: kept
    assert g.recoverable_value is not None
    (h,) = detect(rest + [b, a, b, a])                                   # input order and exact repeats
    assert h.model_dump(exclude={"detected_at"}) == f.model_dump(exclude={"detected_at"})


def test_two_spellings_on_one_order_with_two_different_times_are_refused():
    a = use("CASE", 1, oid="order-x")
    b = a.model_copy(update={"code": "case", "placed_at": a.placed_at + timedelta(minutes=1)})
    with pytest.raises(ValueError):
        detect([a, b])


# ---- F4: only simple case variants merge ----------------------------------------------------------------------------

@pytest.mark.parametrize("real,lookalike", [("STRASSE", "straße"), ("SAVEK", "SAVEK"), ("OHMΩ", "OHMΩ"),
                                            ("INVITE", "ınvıte"), ("SAVE10", "ＳＡＶＥ１０")],
                         ids=["sharp_s", "kelvin", "ohm", "dotless_i", "fullwidth"])
def test_a_lookalike_burst_never_lands_on_the_real_codes_history(real, lookalike):
    assert code_key(real) != code_key(lookalike)
    records = uses_by_day(real, BASE5) + uses_by_day(lookalike, spread(30, range(0, 7)))
    assert detect(records) == []


@pytest.mark.parametrize("a,b", [("save10", " SAVE10　"), ("ｓａｖｅ", "ＳＡＶＥ"), ("скидка", "СКИДКА"),
                                 ("σωσ", "ΣΩΣ")])
def test_simple_case_variants_merge(a, b):
    assert code_key(a) == code_key(b)
