"""Lane L tester (eng-leak-11), review round 3: attacks on the surge-episode fix (eng-leak-14, 36ca226).

Written from the Lane L spec and docs/rr/coupon-leaks.md section 2 (episodes), not from the fixer's tests. Fake data
only. A defect still open has an ``xfail(strict=True)`` test with its id in the reason (fixing it makes the test
XPASS -> fail, so remove the marker in the same change).
"""

from __future__ import annotations

import random
from datetime import timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from _store_fakes import NOW
from agents import coupon_leaks as cl
from test_lane_l_support import at, use
from zbm_schema.coupons import CouponLeakRules, CouponUse

STORE_READ_DAYS = 60            # store_connector.config: default lookback_days (and the read_orders-scope cap)


def detect(records: list[CouponUse], as_of=NOW, rules: CouponLeakRules | None = None) -> list:
    return cl.detect(records, client_id="acme", as_of=as_of, rules=rules)


def _brief(f) -> tuple[str, str, str]:
    amount = f.recoverable_value.amount_usd if f.recoverable_value else None
    return f.period_label, f.cause_description.split(" was redeemed ")[1].split(",")[0], str(amount)


# ---- the store read window rolls forward (LL11-F5) -------------------------------------------------------------

def _long_running() -> list[CouponUse]:
    """Baseline one use every other day for 190 days, then 6 uses a day from 2026-10-20 (day 4) on, still going."""
    base = [use("ROLL", d, oid=f"roll-b{d}") for d in range(10, 200, 2)]
    return base + [use("ROLL", d, hour=2, oid=f"roll-s{d}-{i}") for d in range(-40, 5) for i in range(6)]


def _daily_read(records: list[CouponUse], shift: int) -> list:
    """What the scan on day ``shift`` sees: a fresh store read of the last 60 days (the default), nothing older."""
    as_of = NOW + timedelta(days=shift)
    window = [r for r in records if as_of - timedelta(days=STORE_READ_DAYS) <= r.placed_at <= as_of]
    return detect(window, as_of=as_of)


def test_a_long_surge_under_a_rolling_store_read_goes_silent_instead_of_moving_its_onset():
    # Was the defect's shape (eng-leak-36 re-pinned it after the LL11-F5 fix): scan 34 re-labelled the surge
    # 2026-10-21 ($533.33) and scan 36 2026-10-23 ($384.76), re-claiming uses 2026-10-20 already held ($670.90).
    records = _long_running()
    assert [_brief(f) for f in _daily_read(records, 33)] == [
        ("2026-10-20", "72 times in the 12 days 2026-10-20 to 2026-10-31", "670.90")]
    assert _daily_read(records, 34) == []
    assert _daily_read(records, 36) == []


def test_a_long_surge_keeps_one_finding_id_while_the_store_read_rolls_forward():
    records = _long_running()
    labels = {f.period_label for shift in range(38) for f in _daily_read(records, shift)}
    assert len(labels) <= 1                       # one id, or the finding goes away; never a second id


# ---- episode boundaries --------------------------------------------------------------------------------------

_BASE = [use("GAP", d, oid=f"gap-b{d}") for d in range(30, 90, 3)]


def _burst(when, tag: str, n: int = 20) -> list[CouponUse]:
    return [CouponUse(order_id=f"{tag}-{i}", code="GAP", placed_at=when, sole_code_discount_usd=Decimal("10.00"))
            for i in range(n)]


def _runs_of(records: list[CouponUse]) -> list[tuple[int, int]]:
    """(onset, end) day indexes of every unsilenced run of the one code in ``records``, read as of NOW: the episode
    grouping before the C8 cross-read check (``cl._decompose``)."""
    per_day: dict[int, int] = {}
    for r in records:
        i = (NOW.date() - r.placed_at.astimezone(timezone.utc).date()).days
        per_day[i] = per_day.get(i, 0) + 1
    counts = [per_day.get(i, 0) for i in range(max(per_day) + 1)]
    return [(r.onset, r.end) for r in cl._decompose(counts, CouponLeakRules())[0] if not r.silenced]


def test_bursts_13_calendar_days_apart_are_one_episode_and_14_are_two():
    one = _BASE + _burst(at(15), "a") + _burst(at(2), "b")
    assert _runs_of(one) == [(15, 2)]                       # one episode, 2026-10-09 to 2026-10-22
    two = _BASE + _burst(at(16), "a") + _burst(at(2), "b")
    assert _runs_of(two) == [(16, 10), (2, 0)]              # two episodes
    # Re-pinned by eng-leak-45 (C8, Dec 11): the one 14-day episode ($361.11) is withheld: a read of this code
    # starting 39 days back (no judged block over the first burst) would give the second burst its own id
    # 2026-10-22 over the same days (the red team's "episode splits" double id). For the same reason the newer
    # episode of the 14-day case (2026-10-22, $185.88) is withheld: a later read could open an id on the partial
    # as-of day it claims. The older one is reported as before.
    assert detect(one) == []
    assert [_brief(f) for f in detect(two)] == [
        ("2026-10-08", "20 times in the 7 days 2026-10-08 to 2026-10-14", "180.28"),   # onset + full window
    ]


def test_the_boundary_is_the_utc_calendar_day_not_elapsed_time():
    # 13 days 23:59:58 apart but 13 calendar days: one episode. 13 days 00:00:01 apart but 14 calendar days: two.
    near = _BASE + _burst(at(15, hour=0), "a") + _burst(at(2, hour=23, minute=59, second=59), "b")
    assert len(_runs_of(near)) == 1
    far = _BASE + _burst(at(16, hour=23, minute=59, second=59), "a") + _burst(at(2, hour=0), "b")
    assert len(_runs_of(far)) == 2
    # Re-pinned by eng-leak-45 (C8): reported, the same as the test above (near: none; far: the older episode).
    assert detect(near) == []
    assert [f.period_label for f in detect(far)] == ["2026-10-08"]


def test_a_surge_across_the_dst_change_is_counted_on_utc_days_whatever_the_offset():
    # 6 a day from 2026-10-28 to 2026-11-04 UTC, across the US DST end (2026-11-01); scanned on 2026-11-07.
    la = ZoneInfo("America/Los_Angeles")
    base = [use("DST", d, oid=f"dst-b{d}") for d in range(10, 40, 2)]
    surge = [use("DST", d, hour=7, oid=f"dst-s{d}-{i}") for d in range(-11, -3) for i in range(6)]
    as_of = NOW + timedelta(days=14)
    utc = detect(base + surge, as_of=as_of)
    local = detect([r.model_copy(update={"placed_at": r.placed_at.astimezone(la)}) for r in base + surge],
                   as_of=as_of.astimezone(la))
    assert [f.model_dump(exclude={"detected_at"}) for f in local] == \
        [f.model_dump(exclude={"detected_at"}) for f in utc]
    assert [f.period_label for f in utc] == ["2026-10-28"]


def test_a_lone_ordinary_use_before_the_surge_is_not_its_onset():
    # Baseline 20 uses (days 30..87, every 3rd); 4 a day on days 2..9; one ordinary use on day 10. The oldest breaking
    # block starts on day 5 (days 5..11, 21 uses) with 20 uses over the 76 days before it: a hot day needs
    # count * 76 >= 4 * 20, so day 10's single use (76) is not hot and the onset is day 9, 2026-10-15.
    # Figure: k 32, L 8, b 21, d 78 -> 32 x $10.00 x (32*78 - 21*8)/(32*78) = 29846.15 cents -> $298.46.
    counts = {**{d: 1 for d in range(30, 90, 3)}, **{d: 4 for d in range(2, 10)}, 10: 1}
    records = [use("WARM", d, oid=f"warm-{d}-{i}") for d, c in counts.items() for i in range(c)]
    (f,) = detect(records)
    assert _brief(f) == ("2026-10-15", "32 times in the 8 days 2026-10-15 to 2026-10-22", "298.46")


# ---- money: each use once, never above what Shopify recorded ---------------------------------------------------

def test_episodes_never_share_a_use_and_figures_never_exceed_the_recorded_discount():
    rng = random.Random(20261209)
    multi = 0
    for trial in range(300):         # was 150; eng-leak-45: C8 withholds more episodes, so more trials keep >= 20
        rules = CouponLeakRules(surge_window_days=rng.randint(1, 10), min_baseline_days=rng.randint(7, 25),
                                min_baseline_uses=rng.randint(1, 6), min_surge_uses=rng.randint(2, 20),
                                min_rate_multiple=rng.randint(2, 6))
        counts = {d: rng.choice([0, 0, 0, 1, 1, 2]) for d in range(rng.randint(30, 90))}
        for _ in range(rng.randint(1, 5)):
            start = rng.randint(0, len(counts) - 10)
            for d in range(start, start + rng.randint(1, 8)):
                counts[d] += rng.randint(1, 15)
        records = [use("PROP", d, oid=f"p{trial}-{d}-{i}", amount=rng.choice(["7.00", "0.01", None]))
                   for d, c in counts.items() for i in range(c)]
        findings = detect(records, rules=rules)
        multi += len(findings) > 1
        per_day: dict[int, list[CouponUse]] = {}
        for r in records:
            per_day.setdefault((NOW.date() - r.placed_at.astimezone(timezone.utc).date()).days, []).append(r)
        episodes = cl._episodes(per_day, NOW.date(), rules) if per_day else []
        assert [e.start.isoformat() for e in episodes] == [f.period_label for f in findings]
        claimed = [u.order_id for e in episodes for u in e.uses]
        assert len(claimed) == len(set(claimed)), "a use is in two episodes"
        for e, f in zip(episodes, findings):
            recorded = sum((u.sole_code_discount_usd for u in e.uses if u.sole_code_discount_usd), Decimal(0))
            assert f.recoverable_value is None or f.recoverable_value.amount_usd <= recorded
    assert multi >= 20                                         # the property was exercised on multi-episode codes
