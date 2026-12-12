"""Lane L, falcon class C8 (money over-claim), written as rules before the fix (eng-leak-45, Dec 11 2026).

The rule (Andre's standing rule: a dollar figure never exceeds money that moved or was recorded), across a whole
sequence of daily scans, each a fresh store read:

- for every group of finding ids of one code whose claimed days overlap, the sum of each id's LATEST figure is at
  most the sole-code dollars recorded on the union of the days those ids claimed (a ledger keeping the latest
  record per id is never above what was recorded);
- the same holds for each id's MAXIMUM figure;
- and the intended behaviour: one id per surge, or the finding goes away (no two ids of one code ever claim a
  common day).

An id's claimed days are the union of the spans it reported ("<start> to <end>" in its cause) over every scan.

Profiles: the AEGIS rt-revenant / rt-blackout generators (rolling_fuzz.py, fuzzgen.py of the Dec 11 red team on
c82f4da, copied here so the test owns them): single surge with $10 amounts ("fixer"), mixed and missing amounts
("mixed"), two surges ("two"); daily reads of 30, 60, 90 and 365 days and truncated reads of 40-60 days ("var").
Two profiles the red team did not run: scans at random times of day, so a read can start part-way through a day
("hours"), and the same scans recorded in a shuffled order ("shuffled"). Fake data only.
"""

from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from _store_fakes import NOW
from agents import coupon_leaks as cl
from test_lane_l_support import use
from zbm_schema.coupons import CouponLeakRules, CouponUse

_SPAN = re.compile(r"(\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d)")
_AMTS = ["10.00", "10.00", "4.99", "12.34", "25.00", "0.01", None]


def gen(seed: int, mode: str) -> tuple[list[CouponUse], int]:
    """The red team's seeded generator (fuzzgen.gen): one code, a baseline every 1-4 days, one surge (two in mode
    "two") of random daily counts. Day numbers count back from DAY0 (negative = after NOW). Returns the records and
    the newest surge day."""
    rnd = random.Random(seed)
    amt = (lambda: "10.00") if mode == "fixer" else (lambda: rnd.choice(_AMTS))
    every = rnd.choice([1, 2, 3, 4])
    lo, hi = rnd.choice([(2, 4), (3, 6), (4, 8), (1, 6), (0, 9)])
    start = rnd.randint(-30, 10)
    length = rnd.randint(5, 60)
    recs = [use("FZ", d, amount=amt(), oid=f"b{d}") for d in range(start + 1, 200, every)]
    recs += [use("FZ", d, amount=amt(), hour=2, oid=f"s{d}-{i}") for d in range(start - length + 1, start + 1)
             for i in range(rnd.randint(lo, hi))]
    if mode == "two":
        s2 = start - length - rnd.randint(3, 25)
        l2 = rnd.randint(5, 30)
        recs += [use("FZ", d, amount=amt(), hour=3, oid=f"t{d}-{i}") for d in range(s2 - l2 + 1, s2 + 1)
                 for i in range(rnd.randint(lo, hi + 2))]
    return recs, start - length


def scans(seed: int, newest: int, read: str) -> list[tuple]:
    """(as_of, read start) of every daily scan, in the order they are recorded. ``read``: a number of days, "var"
    (40-60 days per scan, the red team's truncated reads), "hours" (60 days, scan at a random time of day) or
    "shuffled" (60 days, scans recorded in a random order)."""
    out = []
    for sh in range(0, 90 - newest if newest < 0 else 90):
        as_of = NOW + timedelta(days=sh)
        days = 60
        if read == "var":
            days = random.Random(seed * 1000 + sh).randint(40, 60)
        elif read == "hours":
            as_of = as_of.replace(hour=0) + timedelta(minutes=random.Random(seed * 1000 + sh).randint(0, 1439))
        elif read.isdigit():
            days = int(read)
        out.append((as_of, as_of - timedelta(days=days)))
    if read == "shuffled":
        random.Random(seed).shuffle(out)
    return out


def recorded(records: list[CouponUse], days: set[date]) -> Decimal:
    """Sole-code dollars Shopify recorded on the given UTC days (every record, read or not)."""
    return sum((r.sole_code_discount_usd or Decimal(0) for r in records if r.placed_at.date() in days), Decimal(0))


def ledger(records: list[CouponUse], plan: list[tuple], rules: CouponLeakRules | None = None) -> dict[str, dict]:
    """{period_label: {"days": claimed days, "latest": last figure recorded, "max": largest figure}}."""
    held: dict[str, dict] = {}
    for as_of, start in plan:
        window = [r for r in records if start <= r.placed_at <= as_of]
        for f in cl.detect(window, client_id="acme", as_of=as_of, rules=rules):
            lo, hi = (date.fromisoformat(x) for x in _SPAN.search(f.cause_description).groups())
            h = held.setdefault(f.period_label, {"days": set(), "max": Decimal(0)})
            h["days"] |= {lo + timedelta(days=i) for i in range((hi - lo).days + 1)}
            h["latest"] = f.recoverable_value.amount_usd if f.recoverable_value else Decimal(0)
            h["max"] = max(h["max"], h["latest"])
    return held


def violations(records: list[CouponUse], held: dict[str, dict]) -> list[str]:
    """Every breach of the rule: overlapping ids (DOUBLE), and per group of overlapping ids the latest (OVER_LAST)
    and maximum (OVER_MAX) figures summed above the dollars recorded on the union of their days."""
    groups: list[list[str]] = []
    for label in sorted(held, key=lambda k: min(held[k]["days"])):
        if groups and held[label]["days"] & set().union(*(held[g]["days"] for g in groups[-1])):
            groups[-1].append(label)
        else:
            groups.append([label])
    out = []
    for g in groups:
        days = set().union(*(held[k]["days"] for k in g))
        rec = recorded(records, days)
        if len(g) > 1:
            out.append(f"DOUBLE {g}")
        for kind in ("latest", "max"):
            total = sum((held[k][kind] for k in g), Decimal(0))
            if total > rec:
                out.append(f"OVER_{kind.upper()} {g} {total} > {rec} (over by {total - rec})")
    return out


def check(mode: str, read: str, seeds) -> tuple[list[str], int]:
    bad, with_findings = [], 0
    for seed in seeds:
        records, newest = gen(seed, mode)
        held = ledger(records, scans(seed, newest, read))
        with_findings += bool(held)
        bad += [f"seed {seed}: {v}" for v in violations(records, held)]
    return bad, with_findings


# ---- the two High repros of the Dec 11 red team, pinned ---------------------------------------------------------

@pytest.mark.parametrize(("mode", "seed"), [("two", 6), ("fixer", 15), ("fixer", 1737)])
def test_c8_red_team_repros_hold_no_over_claim_and_one_id(mode, seed):
    # rt-revenant: two-surge seed 6, ids 2026-11-29 ($257.71) + 2026-11-30 ($225.61) = $483.32 vs $306.34 recorded.
    # rt-counterfeit: fixer seed 15, $404.31 vs $360.00 recorded.
    # eng-leak-45's own fuzz on 6358e4c: fixer seed 1737, ids 2026-11-20 ($183.77, scans 30-32, surge still running)
    # + 2026-11-21 ($270.90, scans 64-65) vs $370.00 recorded: a later read judged a block that was still to come
    # at scan 32, so its reach covered a day the earlier read's replay had let the guard look at.
    records, newest = gen(seed, mode)
    held = ledger(records, scans(seed, newest, "60"))
    assert violations(records, held) == []


# ---- the rule across random sequences of daily scans -------------------------------------------------------------

PROFILES = [
    ("fixer", "60", range(0, 40)),
    ("mixed", "60", range(0, 40)),
    ("two", "60", range(0, 40)),
    ("mixed", "30", range(0, 20)),
    ("mixed", "90", range(0, 30)),
    ("mixed", "365", range(0, 12)),
    ("mixed", "var", range(0, 40)),
    ("two", "var", range(100, 130)),
    ("mixed", "hours", range(200, 230)),
    ("two", "shuffled", range(300, 330)),
]


@pytest.mark.parametrize(("mode", "read", "seeds"), PROFILES, ids=[f"{m}-r{r}" for m, r, _ in PROFILES])
def test_c8_no_id_group_ever_holds_more_than_was_recorded_on_its_days(mode, read, seeds):
    bad, with_findings = check(mode, read, seeds)
    assert bad == [], "\n".join(bad[:20])
    assert with_findings >= len(seeds) // 4       # the rule was exercised: surges were reported, not all silenced


def test_c8_holds_and_never_raises_with_rules_at_their_bounds():
    # rt-gremlin's hostile rules (schema bounds: window 1..30, baseline 7..365 days, 1.. uses, surge 2.., multiple
    # 2..100), under daily 60-day reads. A window longer than the baseline (30 vs 7) once made a replayed read with a
    # short history index past its sums (IndexError -> HTTP 500 through the route).
    rnd = random.Random(20261211)
    bad = []
    for seed in range(400, 424):
        rules = CouponLeakRules(surge_window_days=rnd.choice([1, 2, 7, 29, 30]),
                                min_baseline_days=rnd.choice([7, 8, 21, 45]),
                                min_baseline_uses=rnd.choice([1, 2, 5]), min_surge_uses=rnd.choice([2, 3, 20]),
                                min_rate_multiple=rnd.choice([2, 3, 4, 100]))
        records, newest = gen(seed, rnd.choice(["fixer", "mixed", "two"]))
        held = ledger(records, scans(seed, newest, "60"), rules)
        bad += [f"seed {seed} {rules}: {v}" for v in violations(records, held)]
    assert bad == [], "\n".join(bad[:10])


def test_c8_check_fails_on_a_planted_double_claim():
    # C7: the checker itself can fail. Two ids over overlapping days whose latest figures add up past the recorded.
    records = [use("FZ", d, amount="10.00", oid=f"p{d}") for d in range(0, 10)]           # $100.00 recorded
    day = lambda d: (NOW - timedelta(days=d)).date()                                    # noqa: E731
    held = {"a": {"days": {day(d) for d in range(5, 10)}, "latest": Decimal("30.00"), "max": Decimal("50.00")},
            "b": {"days": {day(d) for d in range(3, 8)}, "latest": Decimal("40.00"), "max": Decimal("60.00")}}
    out = violations(records, held)                       # union = days 3..9 = $70.00 recorded
    assert out[0] == "DOUBLE ['a', 'b']"
    assert not any(v.startswith("OVER_LATEST") for v in out)                           # 30 + 40 = 70, not above
    assert any(v.startswith("OVER_MAX") for v in out)                                  # 50 + 60 > 70
    held["b"]["latest"] = Decimal("40.01")                                             # 30 + 40.01 > 70
    assert any(v.startswith("OVER_LATEST") for v in violations(records, held))
    assert violations(records, {"a": held["a"]}) == []                                 # one id alone: within $50


def test_c3_each_replayed_read_is_decomposed_once_however_many_episodes(monkeypatch):
    # Load bound of the cross-read check (C3): one code at 600 uses with 196 reported episodes under loose rules
    # (window 1, 7 baseline days). Each replayed read is decomposed once and checked against every episode, so the
    # decompositions are at most one per distinct use time plus the read itself (was one per episode per replay:
    # 19.6 s on this input; 0.3 s once shared).
    rules = CouponLeakRules(surge_window_days=1, min_baseline_days=7, min_baseline_uses=1, min_surge_uses=2,
                            min_rate_multiple=2)
    records = [use("S", d, oid=f"s{d}-{i}", hour=1 + i % 20) for d in range(400) for i in range(3 if d % 2 == 0 else 0)]
    records = records[:600]
    calls = []
    real = cl._decompose
    monkeypatch.setattr(cl, "_decompose", lambda counts, r: calls.append(1) or real(counts, r))
    found = cl.detect(records, client_id="acme", as_of=NOW, rules=rules)
    assert len(found) >= 100
    assert len(calls) <= len({r.placed_at for r in records}) + 1


# ---- the replay's own edges (eng-leak-45 mutation kills; outputs pinned from a seeded generator) -----------------

def _scattered(seed: int) -> tuple[list[CouponUse], CouponLeakRules | None]:
    """eng-leak-45's search generator: one code, a baseline every 1-3 days and 1-3 surges, uses at random times
    of day (sometimes several at one instant), random rules half the time."""
    rnd = random.Random(seed)
    day0 = NOW.replace(hour=0, minute=0)
    recs: list[CouponUse] = []

    def add(day: int, n: int, same: bool = False) -> None:
        h, m = rnd.randint(0, 23), rnd.randint(0, 59)
        for _ in range(n):
            if not same:
                h, m = rnd.randint(0, 23), rnd.randint(0, 59)
            recs.append(CouponUse(order_id=f"o{len(recs) + 1}", code="Q", sole_code_discount_usd=Decimal("10.00"),
                                  placed_at=day0 - timedelta(days=day) + timedelta(hours=h, minutes=m)))
    every, top = rnd.choice([1, 2, 3]), rnd.randint(40, 120)
    for d in range(rnd.randint(-5, 15), top, every):
        add(d, rnd.choice([1, 1, 2]), same=rnd.random() < 0.3)
    for _ in range(rnd.randint(1, 3)):
        s, length, c = rnd.randint(-10, 40), rnd.randint(1, 14), rnd.randint(2, 10)
        for d in range(s, s + length):
            add(d, c, same=rnd.random() < 0.5)
    rules = None if rnd.random() < 0.5 else CouponLeakRules(
        surge_window_days=rnd.choice([1, 2, 3, 5, 7]), min_baseline_days=rnd.choice([7, 10, 14, 21]),
        min_baseline_uses=rnd.choice([1, 2, 5]), min_surge_uses=rnd.choice([2, 4, 10, 20]),
        min_rate_multiple=rnd.choice([2, 3, 4]))
    return recs, rules


def _labels(seed: int, start: str, as_of: str) -> list[str]:
    recs, rules = _scattered(seed)
    lo, hi = datetime.fromisoformat(start), datetime.fromisoformat(as_of)
    return [f.period_label for f in cl.detect([r for r in recs if lo <= r.placed_at <= hi], client_id="acme",
                                               as_of=hi, rules=rules)]


def test_c8_the_replay_reaches_a_read_whose_first_use_is_exactly_at_the_floor():
    # A read can touch an episode's days only if its first use is at least min_baseline_days + (the episode's end
    # day index) back; the replay starting exactly there is the one that withholds 2026-10-17 here. Starting the
    # replays one day later (floor + 1, or "first-use day > floor") reported it.
    assert _labels(6415, "2026-08-24T15:31:00+00:00", "2026-10-22T06:15:00+00:00") == []


def test_c8_the_replay_never_invents_a_read_that_starts_inside_one_instant():
    # Several uses at one instant start a read together; a cut between them is not a read anyone can make. Cutting
    # there anyway withheld 2026-10-26 for a conflict no real read has.
    assert _labels(516, "2026-09-09T15:52:00+00:00", "2026-11-06T05:28:00+00:00") == ["2026-10-17", "2026-10-26"]


def test_c8_the_replay_covers_a_read_that_starts_part_way_through_a_day():
    # Only a read that starts part-way through its first day gives 2026-09-22's days another id, so it is withheld.
    # Replaying whole first days only reported it.
    assert _labels(89, "2026-09-07T09:56:00+00:00", "2026-11-13T00:43:00+00:00") == ["2026-09-18"]


def test_c8_the_block_of_the_partial_as_of_day_counts_as_one_newer_data_can_still_break():
    # Only the block holding the (partial) as-of day could later open a run whose onset falls on 2026-10-18's days,
    # so it is withheld. Treating that block as settled reported it.
    assert _labels(22, "2026-08-28T23:55:00+00:00", "2026-11-02T07:08:00+00:00") == []


def test_c8_a_newer_block_with_exactly_min_baseline_uses_before_it_is_judged():
    # The block that could later open a run over 2026-10-21's days has exactly min_baseline_uses (5) before it: it is
    # judged, so the episode is withheld. Requiring more than 5 reported it.
    assert _labels(2025, "2026-09-17T06:42:00+00:00", "2026-10-26T11:44:00+00:00") == []


def test_c8_a_newer_block_exactly_one_window_after_the_newest_run_chains_to_it():
    # A block that could still break, starting exactly surge_window_days after the newest run's last breaking block,
    # would extend that run (one episode), not open another, so 2026-10-08 is reported. Treating it as a new run
    # withheld it.
    assert _labels(6, "2026-08-31T13:20:00+00:00", "2026-10-19T19:45:00+00:00") == ["2026-10-08"]


def test_c8_a_run_whose_newest_day_is_the_episodes_onset_day_shares_that_day():
    # Another read's run ends exactly on 2026-10-05, the onset day of this episode: one shared day is a shared day,
    # so it is withheld. Requiring the overlap to be more than that day reported it.
    assert _labels(645, "2026-08-28T19:58:00+00:00", "2026-10-19T16:23:00+00:00") == []


def test_c8_a_run_newer_data_could_open_with_the_same_onset_is_the_same_id():
    # The run newer days could open has this episode's own onset (2026-10-23): same id, no second claim, so it is
    # reported. Counting it as a conflict withheld it.
    assert _labels(1148, "2026-09-21T14:54:00+00:00", "2026-10-23T21:00:00+00:00") == ["2026-10-23"]
