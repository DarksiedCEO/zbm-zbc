"""Lane L (eng-leak-45, Dec 11 2026): behaviour tests that pin each rule of the onset and of the LL11-F5 guard at its
boundary, with a control case on the other side of it. They kill the mutants the Dec 11 red team (rt-mutagen) found
surviving on c82f4da (M05, M07, M08, M12, M13, M16, M17, M23, M28) and two that the cross-read check (C8) made
live (M11, M21). Each pair differs in one count only. Fake data only.

Defaults unless stated: window 7, baseline >= 21 days and >= 5 uses, surge >= 20 uses, multiple 4.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from _store_fakes import NOW
from agents import coupon_leaks as cl
from test_lane_l_support import use, uses_by_day
from zbm_schema.coupons import CouponLeakRules, CouponUse


def recs(code: str, counts: dict[int, int]) -> list[CouponUse]:
    return [use(code, d, oid=f"{code}-{d}-{i}") for d, n in counts.items() for i in range(n)]


def found(records: list[CouponUse], *, as_of=NOW, rules: CouponLeakRules | None = None) -> list[tuple[str, str]]:
    return [(f.period_label, str(f.recoverable_value.amount_usd if f.recoverable_value else None))
            for f in cl.detect(records, client_id="acme", as_of=as_of, rules=rules)]


# ---- the onset is the oldest day at the full multiple (kills M05, M23) -------------------------------------------

@pytest.mark.parametrize(("c19", "expected"), [(3, [("2026-10-06", "347.30")]), (2, [("2026-10-06", "348.65")])])
def test_a_day_at_half_the_multiple_before_the_surge_is_not_its_onset(c19, expected):
    # Baseline 1 a day on days 20..70; 6 a day on days 12..18; day 19 has c19 uses. The oldest breaking block is
    # judged against about 1 use a day: 3 uses (surge pace, 3 x 7 >= 20) is 3x the rate, below 4x, so day 19 is
    # not hot and the onset is day 18, 2026-10-06. (Hot at half the multiple, M05 and M23, it would be day 19.)
    assert found(recs("ONS", {**{d: 1 for d in range(20, 71)}, 19: c19, **{d: 6 for d in range(12, 19)}})) == expected


# ---- the guard: a day before the onset that the read cannot judge, at half the multiple (kills M12, M13) ---------

def _guard(day: int, c: int, *, base: int = 1, surge: int = 5) -> list[CouponUse]:
    """Read from day 40: ``base`` a day on days 21..40, ``surge`` a day on days 13..19, ``c`` more uses on ``day``.
    Block 13 (days 13..19) is the oldest with 21 baseline days, so the judged reach is day 19; it is the oldest
    breaking block and the onset is day 19: the guard looks at days 20..26, against block 13's reference."""
    counts = {d: base for d in range(21, 41)}
    counts[day] = counts.get(day, 0) + c
    counts.update({d: surge for d in range(13, 20)})
    return recs("GRD", counts)


def test_a_day_at_half_the_multiple_just_before_an_unjudgeable_onset_silences_the_episode():
    # Reference 23 uses over 21 days. Day 20 with 3 uses: 3 x 21 x 2 >= 4 x 23 (half the multiple) and 3 x 7 >= 20
    # (surge pace): the surge may have begun before this read can judge it, so it is not reported (slack 2; at
    # slack 1, M12, 3 x 21 < 92 and the episode would be reported). Control: 2 uses is below surge pace.
    assert found(_guard(20, 3)) == []
    assert found(_guard(20, 2)) == [("2026-10-05", "276.66")]


def test_a_day_below_half_the_multiple_does_not_silence_the_episode():
    # Baseline 2 a day, surge 9 a day. Reference 43 uses over 21 days; day 20 with 3 uses: 3 x 21 x 2 = 126 is below
    # 4 x 43 = 172 (not half the multiple), though 3 x 21 x 3 = 189 is above it (M13, a third of the multiple).
    assert found(_guard(20, 3, base=2, surge=9)) == [("2026-10-05", "486.66")]


# ---- the guard looks at exactly the window's days before the onset (kills M16, M17, M28) -------------------------

def test_the_guard_reaches_exactly_surge_window_days_before_the_onset():
    # Onset day 19: the guard covers days 20..26. 3 more uses on day 26 (its last day) silence the episode; on day
    # 27 they do not.
    assert found(_guard(26, 3)) == []
    assert found(_guard(27, 3)) == [("2026-10-05", "273.33")]


R_WIDE = CouponLeakRules(surge_window_days=10, min_baseline_days=7, min_baseline_uses=1, min_surge_uses=20,
                         min_rate_multiple=4)


@pytest.mark.parametrize(("c30", "expected"), [(3, []), (1, [("2026-10-01", "385.71")])])
def test_the_guard_includes_the_reads_first_use_day(c30, expected):
    # Window 10, baseline >= 7 days: read from day 30 (c30 uses), 4 a day on days 14..23. Block 14 is the oldest
    # judged block (reach day 23), the onset is day 23, and the guard covers days 24..30: day 30 itself, the read's
    # first-use day, is in it. 3 uses there (3 x 10 >= 20, and hot against 3 uses over 7 days) silence the episode.
    assert found(recs("OLD", {30: c30, **{d: 4 for d in range(14, 24)}}), rules=R_WIDE) == expected


# ---- the judged reach needs min_baseline_uses, inclusive (kills M07, M08) ----------------------------------------

@pytest.mark.parametrize(("tail", "expected"), [(5, [("2026-09-22", "180.00")]), (4, [])])
def test_the_judged_reach_counts_blocks_with_exactly_min_baseline_uses_before_them(tail, expected):
    # First use day 60: ``tail`` single uses on days 60, 59, ...; 3 uses on day 39; 20 on day 32 (the onset). Block 33
    # has 21 baseline days and ``tail`` baseline uses. With 5 (>= min_baseline_uses) it is judged: reach day 39, the
    # guard window after onset 32 (days 33..39) holds no unjudged day, and the episode is reported. With 4 it is not
    # judged: reach day 38, day 39 (3 uses, hot at half the multiple) is unjudged, and the episode is silenced.
    assert found(recs("JDG", {**{60 - i: 1 for i in range(tail)}, 39: 3, 32: 20})) == expected


# ---- the cross-read check uses the same guard when no block of a later read is judged (kills M11, M21) -----------

def test_a_run_newer_days_could_start_that_the_guard_would_keep_out_does_not_withhold_the_episode():
    # Baseline 1 a day on days 8..39, 5 a day from day 2 onward, scanned 3 days later. A read of this code starting
    # 21-26 days back judges no block; a run the coming days could start there would have its onset on the as-of
    # day, and the surge days just before it are hot at half the multiple: the LL11-F5 guard keeps it out, so it
    # cannot take the as-of day, and the episode is reported. ("No judged block" is reach -1: every unjudged day is
    # looked at; M11 made it "no day", which withheld the episode.)
    records = [use("POT", d, oid=f"b{d}") for d in range(8, 40)]
    records += [use("POT", d, hour=2, oid=f"s{d}-{i}") for d in range(-3, 3) for i in range(5)]
    assert found(records, as_of=NOW + timedelta(days=3)) == [("2026-10-22", "248.10")]


def test_the_guard_of_a_run_newer_days_could_start_never_counts_its_own_onset_day():
    # The 20-day running surge of test_lane_l_fixes at scan 7 (withheld: a read starting 23 days back could open
    # an id on the as-of day), with 6 more uses on the as-of day. Its guard looks at the days before that onset
    # only; the onset day's own count never silences it (M21 counted it, and reported the episode).
    records = uses_by_day("LIVE", {d: 1 for d in range(10, 40, 2)})
    records += [use("LIVE", d, hour=2, oid=f"live-{d}-{i}") for d in range(-7, 5) for i in range(6)]
    records += [use("LIVE", -7, hour=3, oid=f"x-{i}") for i in range(6)]
    assert found(records, as_of=NOW + timedelta(days=7)) == []
