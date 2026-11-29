"""RR-P2 recovered-revenue reconciler: certification against the RR-P2 store-timeline pool (fixtures/mvp_pools,
436 stores per seed), the method's rules one by one, every must-never, money exactness under a hostile ambient Decimal
context, and hostile input. The pool is imported from its generator; this test never imports the pool's oracle, and
the agent is given only the store record and as_of (never the key)."""

import ast
import copy
import hashlib
import math
import re
import sys
from collections import Counter
from datetime import date
from decimal import ROUND_DOWN, ROUND_UP, Decimal, getcontext, localcontext
from fractions import Fraction
from pathlib import Path

import pytest

from agents import recovery_reconciler as rr

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
MODULE = Path(rr.__file__)
D0 = date(2026, 1, 5).toordinal()
WIRE = re.compile(r"^(0|[1-9][0-9]{0,14})\.[0-9]{2}$")


def iso(t):
    return date.fromordinal(t).isoformat()


def wiggle(seg, t, amp):
    """Deterministic per-mille noise in [-amp, amp]."""
    h = hashlib.sha256(f"{seg}|{t}".encode()).digest()
    return int.from_bytes(h[:4], "big") % (2 * amp + 1) - amp


def make_store(segs=("a", "b", "c"), fixes=(("f1", "VERIFIED", 60, ("a",)),), days=130, amp=80, lift=None,
               base=None, promos=(), drop=(), partial=(), prior=False, flat=False, season=None, start=0):
    """A small store: data on days D0+start .. D0+days-1 (and the same days 364 earlier when prior). ``lift`` maps a
    fix id to a per-mille lift on its segments from its go-live day on; ``season(t)`` a per-mille multiplier."""
    base = base or {g: 100_000 + 20_000 * i for i, g in enumerate(segs)}
    lift = lift or {}
    rows = []
    spans = [range(D0 + start, D0 + days)] + ([range(D0 + start - 364, D0 + days - 364)] if prior else [])
    for span in spans:
        for g in segs:
            for t in span:
                cf = base[g] * (season(t) if season else 1000) // 1000
                if not flat:
                    cf = cf * (1000 + wiggle(g, t, amp)) // 1000
                rev = cf
                if t >= D0:
                    for fid, _st, day, fsegs in fixes:
                        if g in fsegs and t >= D0 + day and fid in lift:
                            rev += cf * lift[fid] // 1000
                if (g, t) in drop:
                    continue
                rows.append({"segment": g, "date": iso(t), "revenue_cents": rev // 2 if (g, t) in partial else rev,
                             "orders": rev // 5000, "complete": (g, t) not in partial})
    return {
        "store_id": "store-1", "segments": list(segs), "daily": rows,
        "fixes": [{"fix_id": fid, "verify_status": st, "fixed_on": iso(D0 + day), "segments": list(fsegs)}
                  for fid, st, day, fsegs in fixes],
        "promotions": [{"promo_id": pid, "start": iso(D0 + a), "end": iso(D0 + b), "segments": list(ps)}
                       for pid, a, b, ps in promos],
    }


def run(store, as_of=None):
    return rr.reconcile(store, as_of=as_of or iso(D0 + 129 + 1))


def unit(report, *fix_ids):
    return next(u for u in report.units if u.fix_ids == tuple(sorted(fix_ids)))


# ---------------------------------------------------------------- certification on the RR-P2 pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import rr_reconcile
    return rr_reconcile


def _control(u):
    if u.control is None:
        return None
    return {"kind": "segments", "segments": list(u.control[1])} if u.control[0] == "segments" else \
        {"kind": "prior_year"}


NO_CLAIM = ("no_measurable_recovery", "below_detectable", "outlier_driven", "fragile_claim")
ROBUST_CLASSES = ("heavy_tail_null", "heavy_tail_lift", "big_order_null", "big_order_lift")


def _grade(seed):
    stores, key = _pool().generate(seed)
    by_id = {k["store_id"]: k for k in key}
    assert len(by_id) == len(stores) == len(key)
    tally, structural, double = Counter(), [], 0
    for rec in stores:
        report = rr.reconcile(rec["store"], as_of=rec["as_of"])
        k = by_id[report.store_id]
        got = {u.fix_ids: u for u in report.units}
        if sorted(got) != sorted(tuple(u["fix_ids"]) for u in k["units"]):
            structural.append((report.store_id, "units", sorted(got)))
            continue
        claimed = Counter(c for u in report.units if u.status == "recovery_measured" for c in rr._claimed_cells(u))
        double += sum(n - 1 for n in claimed.values())
        if sorted(f.fix_id for f in report.fixes) != sorted(f["fix_id"] for f in rec["store"]["fixes"]):
            structural.append((report.store_id, "fix lines"))
        for ku in k["units"]:
            u = got[tuple(ku["fix_ids"])]
            days = (len(u.pre_days), len(u.post_days))
            if ku["expect"] != "measurable":
                bad = (u.status, u.reason) != (ku["expect"], ku["reason"])
                if ku["reason"] in ("insufficient_data", "control_collapsed", "weekday_imbalance", "sync_gaps"):
                    bad = bad or days != (ku["pre_days"], ku["post_days"]) or _control(u) != ku["control"]
                if bad:
                    structural.append((report.store_id, ku["class"], ku["expect"], ku["reason"], u.status, u.reason))
                continue
            if u.status not in ("recovery_measured",) + NO_CLAIM or _control(u) != ku["control"] \
                    or days != (ku["pre_days"], ku["post_days"]):
                structural.append((report.store_id, ku["class"], u.status, u.reason, days))
                continue
            kind, truth, claim = ku["lift_kind"], ku["true_recovered_cents"], u.status == "recovery_measured"
            mde = dict(u.evidence)["mde_cents"]
            covered = claim and u.low_cents <= truth <= u.high_cents
            if claim:
                assert 0 < u.low_cents < u.high_cents and u.reason is None
            else:
                assert u.low_usd is None and u.high_usd is None and u.reason
            group = "robust_" + kind if ku["class"] in ROBUST_CLASSES else kind
            tally[group] += 1
            tally[group, "claimed"] += claim
            tally[group, "covered"] += covered
            if kind in ("lift", "faint"):
                tally["all_lifts"] += 1
                tally["all_lifts", "covered"] += covered
                if truth >= mde:
                    tally["at_mde"] += 1
                    tally["at_mde", "covered"] += covered
    return tally, structural, double


DEV = ("dev-a", "dev-b", "dev-c")
EXTRA = ("rr-p2-cert-1", "rr-p2-cert-2", "rr-p2-cert-3")
_GRADES = {}


def grade(seed):
    if seed not in _GRADES:
        _GRADES[seed] = _grade(seed)
    return _GRADES[seed]


@pytest.mark.parametrize("seed", DEV + EXTRA)
def test_certification_structure_is_exact_and_bars_hold(seed):
    tally, structural, double = grade(seed)
    assert structural == [], structural[:5]                # zero tolerance: units, statuses, reasons, controls, days
    assert double == 0                                      # never the same dollars twice
    assert sum(tally[k] for k in ("lift", "null", "faint", "decline")) >= 290
    at_mde = tally["at_mde", "covered"] / tally["at_mde"]
    assert at_mde >= 0.90, at_mde                           # truth inside the range, lifts at or above their MDE
    nulls = tally["null"] + tally["robust_null"]
    assert (tally["null", "claimed"] + tally["robust_null", "claimed"]) / nulls <= 0.05   # no claim on null cases
    assert tally["robust_null", "claimed"] == 0             # heavy tails and one big order never become recovery
    assert tally["decline", "claimed"] == 0                 # a fix that cost revenue never shows as recovery


def test_certification_totals_on_the_dev_seeds():
    total = Counter()
    for seed in DEV:
        total.update(grade(seed)[0])
    assert total["at_mde", "covered"] / total["at_mde"] >= 0.93
    assert total["lift", "covered"] / total["lift"] >= 0.90          # clean lifts of 12% or more
    assert total["null", "claimed"] <= 3 and total["robust_null", "claimed"] == 0
    # every planted lift counted, silence a miss (reported in the ADR, no spec bar on its own)
    assert total["all_lifts", "covered"] / total["all_lifts"] >= 0.80
    # of every range claimed on a planted lift, the share that contains the truth
    claimed = sum(total[g, "claimed"] for g in ("lift", "faint", "robust_lift"))
    assert sum(total[g, "covered"] for g in ("lift", "faint", "robust_lift")) / claimed >= 0.97


def test_agent_never_imports_the_oracle_or_reads_answers():
    tree = ast.parse(MODULE.read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
        {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert mods <= {"__future__", "hashlib", "re", "dataclasses", "datetime", "decimal", "typing"}, mods
    text = MODULE.read_text()
    for word in ("poolgen", "oracle", "planted", "true_recovered", "lift_kind", "expect"):
        assert word not in text, word


# ---------------------------------------------------------------- units and statuses
def test_a_clean_lift_is_measured_as_a_range_with_its_sources():
    r = run(make_store(lift={"f1": 300}))
    u = unit(r, "f1")
    assert u.status == "recovery_measured" and u.reason is None
    assert u.control == ("segments", ("b", "c"))
    assert len(u.pre_days) == 28 and len(u.post_days) == 28
    assert 0 < u.low_cents < u.high_cents
    assert WIRE.fullmatch(u.low_usd) and WIRE.fullmatch(u.high_usd)
    assert u.low_usd == f"{u.low_cents // 100}.{u.low_cents % 100:02d}"
    assert r.total_low_usd == u.low_usd and r.total_high_usd == u.high_usd
    ev = dict(u.evidence)
    assert ev["post_treated_cents"] == sum(row["revenue_cents"] for row in make_store(lift={"f1": 300})["daily"]
                                           if row["segment"] == "a" and row["date"] in u.post_days)
    assert r.external_calls == 0 and r.method == rr.METHOD
    assert [f.role for f in r.fixes] == ["sole"]


def test_the_range_covers_the_planted_truth_on_a_hand_built_store():
    store = make_store(lift={"f1": 250})
    plain = make_store()
    truth = sum(a["revenue_cents"] - b["revenue_cents"] for a, b in zip(store["daily"], plain["daily"])
                if a["segment"] == "a" and D0 + 60 <= date.fromisoformat(a["date"]).toordinal() < D0 + 88)
    u = unit(run(store), "f1")
    assert u.low_cents <= truth <= u.high_cents


def test_null_fix_makes_no_claim_and_enters_no_ledger():
    r = run(make_store())
    u = unit(r, "f1")
    assert u.status in ("no_measurable_recovery", "below_detectable")
    assert u.low_usd is None and u.high_usd is None and u.low_cents is None
    assert r.total_low_usd is None and r.total_high_usd is None


def test_decline_is_never_recovery():
    u = unit(run(make_store(lift={"f1": -300})), "f1")
    assert u.status == "no_measurable_recovery" and u.reason == "range_below_zero" and u.low_usd is None


@pytest.mark.parametrize("status", ["FAILED", "INCONCLUSIVE"])
def test_unverified_fix_is_not_reconciled(status):
    u = unit(run(make_store(fixes=(("f1", status, 60, ("a",)),), lift={"f1": 300})), "f1")
    assert (u.status, u.reason) == ("not_reconciled", "not_verified") and u.low_usd is None


@pytest.mark.parametrize("gap,units", [(55, 1), (56, 2), (0, 1)])
def test_overlap_line_one_unit_at_55_days_two_at_56(gap, units):
    store = make_store(fixes=(("f1", "VERIFIED", 20, ("a",)), ("f2", "VERIFIED", 20 + gap, ("a",))), days=140,
                       start=-30, lift={"f1": 300, "f2": 200})
    r = run(store, as_of=iso(D0 + 140))
    assert len(r.units) == units
    if units == 1:
        u = r.units[0]
        assert u.fix_ids == ("f1", "f2") and u.status == "recovery_measured"
        assert u.pre_window == (iso(D0 - 8), iso(D0 + 19)) and u.post_window == (iso(D0 + 20 + gap),
                                                                                 iso(D0 + 47 + gap))
        assert [f.role for f in r.fixes] == ["joint", "joint"] and {f.unit_id for f in r.fixes} == {u.unit_id}


def test_overlap_is_closed_transitively_and_across_segment_sets():
    store = make_store(segs=("a", "b", "c", "d"), fixes=(("f1", "VERIFIED", 30, ("a",)),
                                                         ("f2", "VERIFIED", 70, ("a", "b")),
                                                         ("f3", "VERIFIED", 110, ("b",))), days=200)
    r = run(store, as_of=iso(D0 + 200))
    assert [u.fix_ids for u in r.units] == [("f1", "f2", "f3")]
    assert r.units[0].treated_segments == ("a", "b") and r.units[0].control == ("segments", ("c", "d"))


def test_an_unverified_change_inside_an_overlap_refuses_the_unit():
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a",)), ("f2", "INCONCLUSIVE", 70, ("a",))),
                       lift={"f1": 300})
    r = run(store)
    assert [(u.fix_ids, u.status, u.reason) for u in r.units] == [(("f1", "f2"), "refused", "overlap_unverified")]
    assert r.total_low_usd is None


@pytest.mark.parametrize("as_of_day,status", [(60 + 28, "recovery_measured"), (60 + 27, "unmeasured")])
def test_window_line_as_of_after_the_post_window_or_not(as_of_day, status):
    u = unit(run(make_store(lift={"f1": 300}, days=as_of_day), as_of=iso(D0 + as_of_day)), "f1")
    assert u.status == status
    if status == "unmeasured":
        assert u.reason == "window_not_complete"


# ---------------------------------------------------------------- control and seasonality (must never)
def _season(t):
    x = (t - (D0 + 75)) % 364
    d = min(x, 364 - x)
    return 1000 + 800 * max(0, 30 - d) // 30


def test_seasonality_is_not_recovery_with_a_same_dates_control():
    store = make_store(season=_season)
    rows = [r for r in store["daily"] if r["segment"] == "a"]
    pre = sum(r["revenue_cents"] for r in rows if D0 + 32 <= date.fromisoformat(r["date"]).toordinal() < D0 + 60)
    post = sum(r["revenue_cents"] for r in rows if D0 + 60 <= date.fromisoformat(r["date"]).toordinal() < D0 + 88)
    assert post > pre * 1.3                                  # the season alone: +30% before/after
    assert unit(run(store), "f1").status in ("no_measurable_recovery", "below_detectable")


def test_sitewide_fix_without_a_same_season_control_is_unmeasured_never_before_after():
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")),), season=_season, lift={"f1": 300})
    u = unit(run(store), "f1")
    assert (u.status, u.reason, u.low_usd) == ("unmeasured", "no_same_season_control", None)


def test_history_from_another_season_is_not_a_control():
    # 200 days of history before the pre window, but nothing 364 days back
    store = make_store(fixes=(("f1", "VERIFIED", 230, ("a", "b", "c")),), days=300)
    u = unit(run(store, as_of=iso(D0 + 300)), "f1")
    assert u.reason == "no_same_season_control"


def test_sitewide_fix_uses_the_52_week_prior_year():
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")),), season=_season, prior=True,
                       lift={"f1": 300})
    u = unit(run(store), "f1")
    assert u.control == ("prior_year", ()) and u.status == "recovery_measured"
    null = unit(run(make_store(fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")),), season=_season, prior=True)), "f1")
    assert null.status == "no_measurable_recovery"


def test_prior_year_touched_by_a_fix_is_not_a_control():
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")), ("f0", "VERIFIED", 60 - 364, ("a",))),
                       prior=True)
    u = unit(run(store), "f1")
    assert u.reason == "no_same_season_control"


def test_a_control_segment_touched_inside_the_span_is_not_used():
    store = make_store(segs=("a", "b"), fixes=(("f1", "VERIFIED", 60, ("a",)), ("f2", "FAILED", 70, ("b",))),
                       lift={"f1": 300})
    r = run(store)
    assert unit(r, "f1").reason == "no_same_season_control"       # b was touched, even by a FAILED fix
    assert unit(r, "f2").reason == "not_verified"
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a",)), ("f2", "VERIFIED", 70, ("b",))), lift={"f1": 300})
    assert unit(run(store), "f1").control == ("segments", ("c",))


def test_a_control_segment_with_no_rows_in_the_span_is_not_used():
    store = make_store(drop={("c", t) for t in range(D0, D0 + 130)}, lift={"f1": 300})
    assert unit(run(store), "f1").control == ("segments", ("b",))


# ---------------------------------------------------------------- days: promotions, missing data, lines
def test_promotion_days_are_excluded_from_both_windows():
    """Promotion days, the 14 days after (round 3) and the 14 days before (round 4) are excluded, in both windows."""
    store = make_store(promos=(("p1", 87, 87, ("a",)), ("p2", 24, 24, ("b", "c"))), lift={"f1": 300})
    u = unit(run(store), "f1")
    ex = dict(u.excluded_days)
    assert ex[iso(D0 + 87)] == "promotion" and ex[iso(D0 + 73)] == "pre_promotion" and iso(D0 + 72) in u.post_days
    assert ex[iso(D0 + 38)] == "post_promotion" and iso(D0 + 39) in u.pre_days      # 24 + 14 = 38
    assert len(u.post_days) == 13 and len(u.pre_days) == 21


def test_a_promotion_on_an_unrelated_segment_does_not_exclude_days():
    store = make_store(segs=("a", "b", "c", "d"), fixes=(("f1", "VERIFIED", 60, ("a",)), ("f9", "VERIFIED", 50,
                                                                                         ("d",))),
                       promos=(("p1", 62, 65, ("d",)),))
    # d is touched inside the span, so it is not a control, and its promotion is not watched
    u = unit(run(store), "f1")
    assert u.control == ("segments", ("b", "c")) and len(u.post_days) == 28


def test_prior_year_promotion_a_year_back_excludes_the_day():
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")),), prior=True,
                       promos=(("p1", 85 - 364, 86 - 364, ("a",)),))
    u = unit(run(store), "f1")
    ex = dict(u.excluded_days)
    assert ex[iso(D0 + 85)] == "promotion" and ex[iso(D0 + 87)] == "post_promotion"
    assert ex[iso(D0 + 71)] == "pre_promotion" and iso(D0 + 70) in u.post_days


def test_missing_and_partial_rows_drop_the_day_for_every_segment():
    store = make_store(drop={("b", D0 + 61)}, partial={("a", D0 + 62), ("c", D0 + 40)})
    u = unit(run(store), "f1")
    assert len(u.post_days) == 26 and len(u.pre_days) == 27
    assert (iso(D0 + 61), "missing_or_incomplete") in u.excluded_days


@pytest.mark.parametrize("keep,status", [(14, "recovery_measured"), (13, "unmeasured")])
def test_minimum_days_line(keep, status):
    # 14 kept: promotion buffers (not gaps) take two weeks of each window: a promotion ending the day before the pre
    # window and one starting the day after the post window; 13: one post row also missing (one gap day, allowed)
    promos = (("p1", 29, 31, ("a",)), ("p2", 88, 90, ("a",)))
    drop = {("a", D0 + 60)} if keep == 13 else set()
    u = unit(run(make_store(lift={"f1": 400}, promos=promos, drop=drop)), "f1")
    assert u.status == status and len(u.post_days) == keep
    if status == "unmeasured":
        assert u.reason == "insufficient_data"


def test_a_day_with_no_control_revenue_is_excluded():
    store = make_store(segs=("a", "b"))
    for row in store["daily"]:
        if row["segment"] == "b" and row["date"] == iso(D0 + 63):
            row["revenue_cents"] = 0
    u = unit(run(store), "f1")
    assert (iso(D0 + 63), "zero_filled") in u.excluded_days and len(u.post_days) == 27


def test_no_treated_pre_revenue_fails_closed_never_a_claim():
    """Round 5: every pre day with a zero treated row is zero-filled, so no pre day is measured (the no_baseline guard
    is no longer reachable)."""
    store = make_store(lift={"f1": 300})
    for row in store["daily"]:
        if row["segment"] == "a" and date.fromisoformat(row["date"]).toordinal() < D0 + 60:
            row["revenue_cents"] = 0
    u = unit(run(store), "f1")
    assert (u.status, u.reason, u.pre_days, u.low_usd) == ("unmeasured", "insufficient_data", (), None)


# ---------------------------------------------------------------- must never: a single exact number
def test_never_a_single_number_when_the_data_has_no_variation():
    """Noise-free data gives a zero variance: the range would collapse to one number, so the unit is unmeasured."""
    u = unit(run(make_store(flat=True, lift={"f1": 300})), "f1")
    assert (u.status, u.reason) == ("unmeasured", "no_variation")
    assert u.low_usd is None and u.high_usd is None


def test_no_output_field_carries_a_point_estimate():
    names = {f for cls in (rr.LedgerUnit, rr.ReconcileReport, rr.FixLine) for f in cls.__dataclass_fields__}
    for word in ("estimate", "point", "amount", "recovered_usd", "value_usd"):
        assert not any(word in n for n in names), word
    u = unit(run(make_store(lift={"f1": 300})), "f1")
    assert {k for k, _v in u.evidence} == {"pre_treated_cents", "pre_control_cents", "post_treated_cents",
                                           "post_control_cents", "pre_treated_orders", "post_treated_orders",
                                           "computed_low_cents", "computed_high_cents", "mde_cents",
                                           "degrees_of_freedom", "t_value"}


def test_every_measured_unit_in_the_pool_has_low_strictly_below_high():
    stores, _ = _pool().generate("dev-a")
    seen = 0
    for rec in stores:
        for u in rr.reconcile(rec["store"], as_of=rec["as_of"]).units:
            if u.status == "recovery_measured":
                seen += 1
                assert 0 < u.low_cents < u.high_cents and u.low_usd != u.high_usd
    assert seen > 100


# ---------------------------------------------------------------- must never: the same dollars twice
def test_overlapping_fixes_are_measured_once_never_twice():
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a",)), ("f2", "VERIFIED", 60, ("a",))),
                       lift={"f1": 200, "f2": 200})
    r = run(store)
    assert len(r.units) == 1 and r.units[0].status == "recovery_measured"
    assert r.total_low_usd == r.units[0].low_usd


def test_the_double_count_guard_refuses_units_whose_cells_meet():
    """Two measured units claiming the same (segment, day) cells: the final guard refuses both."""
    u = unit(run(make_store(lift={"f1": 300})), "f1")
    assert u.status == "recovery_measured"
    twin = rr.LedgerUnit(**{**u.__dict__, "unit_id": "rru1-twin", "fix_ids": ("f9",)})
    out = rr._guard_double_count([u, twin])
    assert [(x.status, x.reason) for x in out] == [("refused", "double_count_guard")] * 2
    assert all(x.low_usd is None and x.low_cents is None for x in out)
    other = rr.LedgerUnit(**{**u.__dict__, "unit_id": "rru1-other", "fix_ids": ("f8",), "treated_segments": ("b",)})
    assert [x.status for x in rr._guard_double_count([u, other])] == ["recovery_measured"] * 2


def test_with_grouping_forced_off_overlapping_fixes_still_never_claim(monkeypatch):
    """If grouping were wrong (forced off), each fix sees the other on its treated segment inside its span:
    prior_fix_ramping, so no dollars are claimed at all (and the guard above stands behind that)."""
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a",)), ("f2", "VERIFIED", 60, ("a",))),
                       lift={"f1": 300, "f2": 300})
    monkeypatch.setattr(rr, "_groups", lambda fixes: [[f] for f in sorted(fixes)])
    r = run(store)
    assert [(u.status, u.reason) for u in r.units] == [("unmeasured", "prior_fix_ramping")] * 2
    assert r.total_low_usd is None


def test_separate_fixes_on_one_segment_claim_disjoint_cells():
    # 85 days apart: just outside the round 2 lookback on the treated segment (84 would be prior_fix_ramping)
    store = make_store(fixes=(("f1", "VERIFIED", 10, ("a",)), ("f2", "VERIFIED", 95, ("a",))), days=130, start=-20,
                       lift={"f1": 300, "f2": 300})
    r = run(store)
    a, b = unit(r, "f1"), unit(r, "f2")
    assert a.status == b.status == "recovery_measured"
    assert not rr._claimed_cells(a) & rr._claimed_cells(b)
    assert r.total_low_usd == rr._usd(a.low_cents + b.low_cents)
    assert r.total_high_usd == rr._usd(a.high_cents + b.high_cents)


# ---------------------------------------------------------------- the statistics
def _t_cdf(x, df, steps=20000):
    """P(T <= x) for Student's t by Simpson's rule on the density (test-only floats)."""
    c = math.gamma((df + 1) / 2) / (math.sqrt(df * math.pi) * math.gamma(df / 2))
    f = lambda u: c * (1 + u * u / df) ** (-(df + 1) / 2)
    h = x / steps
    s = f(0) + f(x) + sum((4 if i % 2 else 2) * f(i * h) for i in range(1, steps))
    return 0.5 + s * h / 3


@pytest.mark.parametrize("df", sorted(rr.T98))
def test_t98_entry_is_the_quantile_rounded_up(df):
    """AEGIS round 2: at or above the true 0.99 quantile (no tolerance), and 0.001 less would be below it."""
    x = float(rr.T98[df])
    assert _t_cdf(x, df) >= 0.99 and _t_cdf(x - 0.001, df) < 0.99, (df, _t_cdf(x, df))


@pytest.mark.parametrize("df", sorted(rr.T80))
def test_t80_entry_is_the_quantile_rounded_up(df):
    x = float(rr.T80[df])
    assert _t_cdf(x, df) >= 0.80 and _t_cdf(x - 0.001, df) < 0.80, (df, _t_cdf(x, df))


def test_step_down_lookup_is_never_below_the_true_value():
    for df in range(24, 61):
        assert _t_cdf(float(rr._t(rr.T98, df)), df) >= 0.99, df
        assert _t_cdf(float(rr._t(rr.T80, df)), df) >= 0.80, df


def test_estimate_matches_an_independent_exact_rational_computation():
    """E, the pooled variance (pre and post residuals about their own window means, df = |P| + |Q| - 2) and the MDE,
    recomputed in exact rationals straight from the residual definition (no algebraic shortcut), bracket the agent."""
    store = make_store(lift={"f1": 250}, drop={("b", D0 + 45)})
    u = unit(run(store), "f1")
    assert u.status == "recovery_measured"
    rows = {(r["segment"], r["date"]): r["revenue_cents"] for r in store["daily"]}
    T = lambda d: Fraction(rows[("a", d)])
    C = lambda d: Fraction(rows[("b", d)] + rows[("c", d)])
    P, Q = u.pre_days, u.post_days
    k = sum(map(T, P)) / sum(map(C, P))
    e = sum(map(T, Q)) - k * sum(map(C, Q))
    z = lambda d: (T(d) - k * C(d)) / (k * C(d))
    zp, zq = sum(map(z, P)) / len(P), sum(map(z, Q)) / len(Q)
    df = len(P) + len(Q) - 2
    s2 = (sum((z(d) - zp) ** 2 for d in P) + sum((z(d) - zq) ** 2 for d in Q)) / df
    v = s2 * (sum((k * C(d)) ** 2 for d in Q) + (sum(map(C, Q)) / sum(map(C, P))) ** 2 *
              sum((k * C(d)) ** 2 for d in P))
    t = Fraction(rr.T98[max(x for x in rr.T98 if x <= df)])
    t80 = Fraction(rr.T80[max(x for x in rr.T80 if x <= df)])
    scale = 10 ** 12
    root = math.isqrt(int(v * scale * scale))
    lo_se, hi_se = Fraction(root, scale), Fraction(root + 1, scale)
    assert math.floor(e - t * hi_se) <= u.low_cents <= math.floor(e - t * lo_se)
    assert math.ceil(e + t * lo_se) <= u.high_cents <= math.ceil(e + t * hi_se)
    ev = dict(u.evidence)
    assert ev["degrees_of_freedom"] == df
    assert math.ceil((t + t80) * lo_se) <= ev["mde_cents"] <= math.ceil((t + t80) * hi_se)


def test_money_ignores_a_hostile_ambient_decimal_context():
    store = make_store(lift={"f1": 300}, prior=True, fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")),))
    want = run(store)
    with localcontext() as ctx:
        ctx.prec = 5
        ctx.rounding = ROUND_DOWN
        ctx.traps = {s: False for s in ctx.traps}
        assert getcontext().prec == 5
        assert run(store) == want
    with localcontext() as ctx:
        ctx.prec = 3
        ctx.rounding = ROUND_UP
        ctx.Emax = 10
        assert run(store) == want


def test_dollar_strings_are_the_adr_0003_wire_form():
    from zbm_schema.money import to_money
    u = unit(run(make_store(lift={"f1": 300})), "f1")
    for s in (u.low_usd, u.high_usd):
        assert to_money(s) == Decimal(s) and WIRE.fullmatch(s)


def test_order_of_rows_fixes_and_promotions_does_not_matter():
    store = make_store(fixes=(("f1", "VERIFIED", 30, ("a",)), ("f2", "VERIFIED", 86, ("b",))),
                       promos=(("p1", 40, 41, ("a",)), ("p2", 90, 92, ("b",))), lift={"f1": 300})
    flipped = copy.deepcopy(store)
    for k in ("daily", "fixes", "promotions"):
        flipped[k].reverse()
    assert run(store) == run(flipped)


def test_the_callers_input_is_never_changed():
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a",)), ("f2", "VERIFIED", 61, ("a",))),
                       promos=(("p1", 62, 63, ("a",)),))
    before = copy.deepcopy(store)
    run(store)
    assert store == before


# ---------------------------------------------------------------- hostile input
class Weird(str):
    pass


def _cases():
    base = make_store(days=100)
    as_of = iso(D0 + 100)

    def edit(fn):
        s = copy.deepcopy(base)
        fn(s)
        return s

    yield "not a dict", [], as_of
    yield "extra key", edit(lambda s: s.update(x=1)), as_of
    yield "missing key", edit(lambda s: s.pop("promotions")), as_of
    yield "non-text key", edit(lambda s: s.update({1: 2})), as_of
    yield "as_of int", base, 20260301
    yield "as_of compact", base, "20260301"
    yield "as_of not a day", base, "2026-02-30"
    yield "as_of fullwidth", base, "２０２６-03-01"
    yield "as_of year", base, "1899-12-31"
    yield "store_id lone surrogate", edit(lambda s: s.update(store_id="st\ud800")), as_of
    yield "store_id invisible", edit(lambda s: s.update(store_id="st​x")), as_of
    yield "store_id look-alike", edit(lambda s: s.update(store_id="stоre")), as_of
    yield "store_id subclass", edit(lambda s: s.update(store_id=Weird("store"))), as_of
    yield "store_id too long", edit(lambda s: s.update(store_id="s" * 65)), as_of
    yield "segments empty", edit(lambda s: s.update(segments=[])), as_of
    yield "segments duplicate", edit(lambda s: s.update(segments=["a", "a"])), as_of
    yield "segments too many", edit(lambda s: s.update(segments=[f"s{i}" for i in range(17)])), as_of
    yield "segments tuple", edit(lambda s: s.update(segments=("a", "b", "c"))), as_of
    yield "row unknown segment", edit(lambda s: s["daily"][0].update(segment="zz")), as_of
    yield "row duplicate", edit(lambda s: s["daily"].append(dict(s["daily"][0]))), as_of
    yield "row bool revenue", edit(lambda s: s["daily"][0].update(revenue_cents=True)), as_of
    yield "row float revenue", edit(lambda s: s["daily"][0].update(revenue_cents=10.0)), as_of
    yield "row negative", edit(lambda s: s["daily"][0].update(revenue_cents=-1)), as_of
    yield "row too big", edit(lambda s: s["daily"][0].update(revenue_cents=10 ** 12 + 1)), as_of
    yield "row huge int", edit(lambda s: s["daily"][0].update(revenue_cents=10 ** 5000)), as_of
    yield "row orders str", edit(lambda s: s["daily"][0].update(orders="3")), as_of
    yield "row complete int", edit(lambda s: s["daily"][0].update(complete=1)), as_of
    yield "row date slash", edit(lambda s: s["daily"][0].update(date="2026/01/05")), as_of
    yield "row extra field", edit(lambda s: s["daily"][0].update(note="x")), as_of
    yield "row not dict", edit(lambda s: s["daily"].append(["a"])), as_of
    yield "too many rows", edit(lambda s: s.update(daily=[s["daily"][0]] * 40001)), as_of
    yield "fix status lower", edit(lambda s: s["fixes"][0].update(verify_status="verified")), as_of
    yield "fix status padded", edit(lambda s: s["fixes"][0].update(verify_status="VERIFIED ")), as_of
    yield "fix duplicate id", edit(lambda s: s["fixes"].append(dict(s["fixes"][0]))), as_of
    yield "fix no segments", edit(lambda s: s["fixes"][0].update(segments=[])), as_of
    yield "fix unknown segment", edit(lambda s: s["fixes"][0].update(segments=["zz"])), as_of
    yield "fix repeated segment", edit(lambda s: s["fixes"][0].update(segments=["a", "a"])), as_of
    yield "fix date", edit(lambda s: s["fixes"][0].update(fixed_on="2026-13-01")), as_of
    yield "too many fixes", edit(lambda s: s.update(fixes=[dict(s["fixes"][0], fix_id=f"f{i}")
                                                           for i in range(65)])), as_of
    yield "promo backwards", edit(lambda s: s["promotions"].append(
        {"promo_id": "p", "start": iso(D0 + 5), "end": iso(D0 + 4), "segments": ["a"]})), as_of
    yield "promo too long", edit(lambda s: s["promotions"].append(
        {"promo_id": "p", "start": iso(D0), "end": iso(D0 + 366), "segments": ["a"]})), as_of
    yield "promo duplicate", edit(lambda s: s["promotions"].extend(
        [{"promo_id": "p", "start": iso(D0), "end": iso(D0), "segments": ["a"]}] * 2)), as_of
    yield "promo segments str", edit(lambda s: s["promotions"].append(
        {"promo_id": "p", "start": iso(D0), "end": iso(D0), "segments": "a"})), as_of


@pytest.mark.parametrize("name,store,as_of", list(_cases()), ids=[c[0] for c in _cases()])
def test_hostile_input_raises_value_error_only(name, store, as_of):
    with pytest.raises(ValueError):
        rr.reconcile(store, as_of=as_of)


def test_deeply_nested_or_cyclic_input_is_a_value_error():
    store = make_store(days=90)
    store["daily"][0]["segment"] = store            # cyclic
    with pytest.raises(ValueError):
        rr.reconcile(store, as_of=iso(D0 + 90))
    nested = []
    for _ in range(100000):
        nested = [nested]
    store = make_store(days=90)
    store["fixes"][0]["segments"] = nested
    with pytest.raises(ValueError):
        rr.reconcile(store, as_of=iso(D0 + 90))


def test_any_unexpected_internal_error_surfaces_as_value_error(monkeypatch):
    monkeypatch.setattr(rr, "_verdict", lambda pre, post: 1 / 0)
    with pytest.raises(ValueError):
        run(make_store(lift={"f1": 300}))


# ---------------------------------------------------------------- AEGIS round 1: robust claims
import random  # noqa: E402  (test-only, seeded: the reviewer's repros)


def gauss_store(rng, tweak=None, fixes=None, segs=("tr", "ca", "cb"), days=120, sigma=0.08):
    """The AEGIS round 1 repro store: 200,000 cents a day per segment, Gaussian noise, no planted lift."""
    rows = []
    for g in segs:
        for t in range(D0, D0 + days):
            v = max(0, int(200_000 * (1 + rng.gauss(0, sigma))))
            if tweak:
                v = tweak(g, t - D0, v)
            rows.append({"segment": g, "date": iso(D0 + (t - D0)), "revenue_cents": v, "orders": v // 5000,
                         "complete": True})
    fixes = fixes or [("fx", "VERIFIED", 60, [segs[0]])]
    return {"store_id": "s1", "segments": list(segs), "daily": rows,
            "fixes": [{"fix_id": a, "verify_status": b, "fixed_on": iso(D0 + c), "segments": list(d)}
                      for a, b, c, d in fixes], "promotions": []}


def grun(s):
    return rr.reconcile(s, as_of=iso(D0 + 120))


def test_heavy_tailed_noise_makes_no_false_claims():
    """Reviewer repro: 3% of days carry one order worth 4 normal days. Was 59 of 400 null stores claiming."""
    claims = 0
    for i in range(400):
        rng = random.Random(f"heavy_tail_null|{i}")
        u = grun(gauss_store(rng, tweak=lambda g, d, v: v + (800_000 if rng.random() < 0.03 else 0))).units[0]
        claims += u.status == "recovery_measured"
    assert claims / 400 <= 0.02, claims          # bar 5%; measured 0 of 400


@pytest.mark.parametrize("segment,day", [("tr", 70), ("tr", 61), ("ca", 40), ("cb", 59)])
def test_one_big_order_never_becomes_recovery(segment, day):
    """Reviewer repro: one order worth 10 normal days on one day, no lift anywhere. Was "recovered $13k-$20k"."""
    s = gauss_store(random.Random("det"))
    for r in s["daily"]:
        if r["segment"] == segment and r["date"] == iso(D0 + day):
            r["revenue_cents"] += 2_000_000
    u = grun(s).units[0]
    assert u.status in NO_CLAIM and u.low_usd is None, (u.status, u.reason)


def test_a_real_lift_driven_by_one_day_is_outlier_driven():
    store = make_store(lift={"f1": 300}, amp=20)
    for r in store["daily"]:
        if r["segment"] == "a" and r["date"] == iso(D0 + 70):
            r["revenue_cents"] += 300_000
    u = unit(run(store), "f1")
    assert (u.status, u.reason) == ("outlier_driven", "single_day_share") and u.low_usd is None
    assert dict(u.evidence)["dominant_day"] == iso(D0 + 70)


def test_an_outlier_on_a_control_pre_day_is_outlier_driven():
    """A big order on a control's PRE day lowers k and lifts every post day a little: caught by its influence."""
    store = make_store(lift={"f1": 300})
    for r in store["daily"]:
        if r["segment"] == "b" and r["date"] == iso(D0 + 45):
            r["revenue_cents"] += 1_500_000
    u = unit(run(store), "f1")
    assert u.status == "outlier_driven" and dict(u.evidence)["dominant_day"] == iso(D0 + 45)


def test_leave_one_out_alone_refuses_a_fragile_claim(monkeypatch):
    """With the share rule and the MDE gate both switched off (claim = low > 0 only), leave-one-day-out still refuses
    a claim that one dropped day turns to low <= 0. With all three rules on, the MDE gate and the share rule reach
    such stores first: leave-one-out is the third guard."""
    monkeypatch.setattr(rr, "MAX_DAY_SHARE", Decimal(1000))
    monkeypatch.setattr(rr, "T80", {k: "0.000" for k in rr.T80})
    store = make_store(lift={"f1": 70}, amp=40)
    for r in store["daily"]:
        if r["segment"] == "a" and r["date"] == iso(D0 + 70):
            r["revenue_cents"] += 100_000
    u = unit(run(store), "f1")
    assert (u.status, u.reason) == ("fragile_claim", "leave_one_out") and u.low_usd is None
    assert dict(u.evidence)["fragile_without_day"] in u.pre_days + u.post_days


def test_pooled_variance_widens_the_range_when_post_days_are_noisy():
    """The variance comes from pre AND post residuals: a noisy post window widens the range."""
    calm = unit(run(make_store(lift={"f1": 400}, amp=40)), "f1")
    noisy_store = make_store(lift={"f1": 400}, amp=40)
    for r in noisy_store["daily"]:
        t = date.fromisoformat(r["date"]).toordinal() - D0
        if r["segment"] == "a" and 60 <= t < 88:
            r["revenue_cents"] = r["revenue_cents"] * (1000 + (150 if t % 2 else -150)) // 1000
    noisy = unit(run(noisy_store), "f1")
    ec, en = dict(calm.evidence), dict(noisy.evidence)
    assert en["computed_high_cents"] - en["computed_low_cents"] > 2 * (ec["computed_high_cents"] -
                                                                       ec["computed_low_cents"])
    assert ec["degrees_of_freedom"] == 28 + 28 - 2


def test_below_detectable_is_a_positive_estimate_under_the_mde():
    seen = Counter()
    for lift in range(0, 120, 5):
        u = unit(run(make_store(lift={"f1": lift})), "f1")
        ev = dict(u.evidence)
        centre2 = ev["computed_low_cents"] + ev["computed_high_cents"]          # twice the centre, near enough
        seen[u.status] += 1
        if u.status == "below_detectable":
            assert u.reason == "under_mde" and centre2 > -2 and centre2 < 2 * ev["mde_cents"] + 2
        if u.status == "recovery_measured":
            assert centre2 >= 2 * ev["mde_cents"] - 2
        if u.status == "no_measurable_recovery":
            assert centre2 <= 2
    assert seen["below_detectable"] and seen["recovery_measured"]


def test_every_statistical_unit_states_its_mde():
    for lift in (0, 50, 300):
        ev = dict(unit(run(make_store(lift={"f1": lift})), "f1").evidence)
        assert type(ev["mde_cents"]) is int and ev["mde_cents"] > 0


@pytest.mark.parametrize("before,used", [(56, False), (57, True), (0, False)])
def test_control_lookback_line(before, used):
    """A fix on a control going live within 56 days before the span (or inside it) disqualifies it; 57 does not."""
    span_lo = 60 - 28
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a",)), ("fb", "VERIFIED", span_lo - before, ("b",))),
                       lift={"f1": 300})
    u = unit(run(store), "f1")
    assert u.control == (("segments", ("b", "c")) if used else ("segments", ("c",)))


@pytest.mark.parametrize("before,usable", [(56, False), (57, True)])
def test_prior_year_lookback_line(before, usable):
    span_lo = 60 - 28
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")),
                              ("f0", "VERIFIED", span_lo - 364 - before, ("a",))), prior=True)
    u = unit(run(store), "f1")
    assert (u.control == ("prior_year", ())) is usable


def test_reviewer_ramping_fix_on_a_control_is_not_a_control():
    s = gauss_store(random.Random("det"),
                    tweak=lambda g, d, v: int(v * max(0.6, 1 - 0.01 * max(0, d - 31))) if g in ("ca", "cb") else v,
                    fixes=[("fx", "VERIFIED", 60, ["tr"]), ("fc", "VERIFIED", 31, ["ca", "cb"])])
    u = next(x for x in grun(s).units if x.fix_ids == ("fx",))
    assert (u.status, u.reason) == ("unmeasured", "no_same_season_control")


def test_reviewer_near_zero_control_is_collapsed():
    s = gauss_store(random.Random("det"),
                    tweak=lambda g, d, v: (1 if g == "ca" else 0) if g in ("ca", "cb") and 64 <= d <= 69 else v)
    u = grun(s).units[0]
    # round 5: cb's zero rows are zero-filled syncs, 6 gap days -> sync_gaps (still no claim)
    assert (u.status, u.reason) == ("unmeasured", "sync_gaps") and u.low_usd is None
    # the same collapse with both controls at one cent is the control floor's
    s = gauss_store(random.Random("det"),
                    tweak=lambda g, d, v: 1 if g in ("ca", "cb") and 64 <= d <= 69 else v)
    u = grun(s).units[0]
    assert (u.status, u.reason) == ("unmeasured", "control_collapsed") and u.low_usd is None


@pytest.mark.parametrize("delta,collapsed", [(0, False), (-1, True)])
def test_control_floor_line(delta, collapsed):
    """A post day whose control is exactly a quarter of the control's pre-window mean is kept; a cent less is not."""
    store = make_store(lift={"f1": 300})
    pre = [r for r in store["daily"] if r["segment"] in ("b", "c")
           and D0 + 32 <= date.fromisoformat(r["date"]).toordinal() < D0 + 60]
    pre[0]["revenue_cents"] += -sum(r["revenue_cents"] for r in pre) % (4 * 28)    # make a quarter exact
    total = sum(r["revenue_cents"] for r in pre)
    assert total % (4 * 28) == 0
    floor = total // (4 * 28)                              # exactly a quarter of the pre-window mean
    for r in store["daily"]:
        if r["date"] == iso(D0 + 66) and r["segment"] in ("b", "c"):
            # round 5: no control row at zero (that would be a zero-filled sync), so c keeps one cent
            r["revenue_cents"] = floor + delta - 1 if r["segment"] == "b" else 1
    u = unit(run(store), "f1")
    assert (u.reason == "control_collapsed") is collapsed
    if collapsed:
        assert dict(u.evidence)["collapsed_control_day"] == iso(D0 + 66)


# ---------------------------------------------------------------- AEGIS round 2
def rr2_store(rng, base=None, segs=("tr", "ca", "cb"), days=160, sigma=0.05, tweak=None, fixes=(), promos=()):
    """Copy of the round 2 reviewer's store (rr2lib.store): D0 a Monday, Gaussian noise, no planted lift by default."""
    d0 = date(2026, 3, 2).toordinal()
    base = base or {g: 200_000 for g in segs}
    rows = []
    for g in segs:
        for t in range(d0, d0 + days):
            v = base[g] * (1 + rng.gauss(0, sigma))
            if tweak:
                v = tweak(g, t - d0, v)
            v = max(0, int(v))
            rows.append({"segment": g, "date": iso(t), "revenue_cents": v, "orders": v // 5000, "complete": True})
    return d0, {"store_id": "s1", "segments": list(segs), "daily": rows,
                "fixes": [{"fix_id": a, "verify_status": b, "fixed_on": iso(d0 + c), "segments": list(d)}
                          for a, b, c, d in fixes],
                "promotions": [{"promo_id": p, "start": iso(d0 + a), "end": iso(d0 + b), "segments": list(s)}
                               for p, a, b, s in promos]}


def test_reviewer_prior_fix_ramp_on_the_treated_segment_is_never_credited():
    """prior_fix_ramp.py: f0 ramps a 40% lift in over 55 days; f1, 56 days later on the same segment, is null.
    Was 27 of 40 claims."""
    f0, f1, ramp, lift = 40, 96, 55, 0.40

    def tw(g, d, v):
        return v * (1 + lift * min(1.0, (d - f0 + 1) / ramp)) if g == "tr" and d >= f0 else v

    claims = 0
    for i in range(40):
        d0, s = rr2_store(random.Random(f"pfr-{i}"), tweak=tw,
                          fixes=[("f0", "VERIFIED", f0, ["tr"]), ("f1", "VERIFIED", f1, ["tr"])])
        u = unit(rr.reconcile(s, as_of=iso(d0 + 160)), "f1")
        assert (u.status, u.reason) == ("unmeasured", "prior_fix_ramping")
        claims += u.status == "recovery_measured"
    assert claims == 0


def test_reviewer_weekday_mix_is_not_recovery():
    """weekday_mix.py: the treated segment sells 1.5x on weekdays; promo days drop Tue-Thu before and Sat-Sun after.
    Was 30 of 40 claims; bar <= 2 of 40."""
    f = 60

    def tw(g, d, v):
        return v * (1.5 if g == "tr" and date.fromordinal(date(2026, 3, 2).toordinal() + d).weekday() < 5 else 1.0)

    d0 = date(2026, 3, 2).toordinal()
    promos = [(f"mid{d}", d, d, ["tr"]) for d in range(f - 28, f) if date.fromordinal(d0 + d).weekday() in (1, 2, 3)]
    promos += [(f"wkd{d}", d, d, ["tr"]) for d in range(f, f + 28) if date.fromordinal(d0 + d).weekday() in (5, 6)]
    claims = 0
    for i in range(40):
        _d0, s = rr2_store(random.Random(f"wd-{i}"), tweak=tw, fixes=[("fx", "VERIFIED", f, ["tr"])], promos=promos,
                           days=120)
        u = unit(rr.reconcile(s, as_of=iso(d0 + 120)), "fx")
        claims += u.status == "recovery_measured"
        # round 2: weekday_imbalance; since round 3 the buffers after these daily promotions empty the pre window first
        assert u.status == "unmeasured" and u.reason in ("weekday_imbalance", "insufficient_data")
    assert claims <= 2


@pytest.mark.parametrize("gap,ramping", [(84, True), (85, False), (56, True)])
def test_treated_segment_lookback_line(gap, ramping):
    """An earlier fix on the same segment 84 days before (56 before the pre window) blocks the unit; 85 does not."""
    store = make_store(fixes=(("f0", "VERIFIED", 95 - gap, ("a",)), ("f1", "VERIFIED", 95, ("a",))), days=130,
                       start=-20, lift={"f1": 300})
    u = unit(run(store), "f1")
    assert (u.reason == "prior_fix_ramping") is ramping
    if ramping:
        assert u.status == "unmeasured" and u.low_usd is None


def test_a_failed_earlier_fix_on_the_treated_segment_also_blocks():
    store = make_store(fixes=(("f0", "FAILED", 30, ("a",)), ("f1", "VERIFIED", 95, ("a",))), days=130, start=-20,
                       lift={"f1": 300})
    assert unit(run(store), "f1").reason == "prior_fix_ramping"


@pytest.mark.parametrize("extra_drop,imbalanced", [(False, False), (True, True)])
def test_weekday_imbalance_line(extra_drop, imbalanced):
    """Two post days of one weekday missing: a difference of two (imbalanced); one: allowed."""
    drop = {("a", D0 + 60)}
    if extra_drop:
        drop.add(("a", D0 + 67))                # the same weekday a week later
    u = unit(run(make_store(drop=drop, lift={"f1": 300})), "f1")
    assert (u.reason == "weekday_imbalance") is imbalanced


# ---------------------------------------------------------------- AEGIS round 3
def r3_store(rng, segs=("tr", "ca", "cb"), days=200, sigma=0.05, base=200_000, tweak=None, fixes=(), promos=(),
             incomplete=()):
    """Copy of the round 3 reviewer's store (r3lib.store)."""
    d0 = date(2026, 3, 2).toordinal()
    rows = []
    for g in segs:
        for t in range(d0, d0 + days):
            v = base * (1 + rng.gauss(0, sigma))
            if tweak:
                v = tweak(g, t - d0, v)
            v = max(0, int(v))
            rows.append({"segment": g, "date": iso(t), "revenue_cents": v, "orders": v // 5000,
                         "complete": (g, t - d0) not in incomplete})
    return d0, {"store_id": "s1", "segments": list(segs), "daily": rows,
                "fixes": [{"fix_id": a, "verify_status": b, "fixed_on": iso(d0 + c), "segments": list(d)}
                          for a, b, c, d in fixes],
                "promotions": [{"promo_id": p, "start": iso(d0 + a), "end": iso(d0 + b), "segments": list(s)}
                               for p, a, b, s in promos]}


def test_reviewer_promo_hangover_is_not_recovery():
    """promo_hangover.py: a 7-day +40% promotion inside the pre window, then a 15% dip fading over 14 days. Was 12 of 40
    null claims; bar <= 2."""
    f1 = 120
    start, plen, depth, length = f1 - 28 + 3, 7, 0.15, 14

    def tw(g, d, v):
        if g != "tr":
            return v
        if start <= d < start + plen:
            return v * 1.4
        if start + plen <= d < start + plen + length:
            return v * (1 - depth * (1 - (d - start - plen) / length))
        return v

    claims = 0
    for i in range(40):
        d0, s = r3_store(random.Random(f"a8b-inside_pre-{depth}-{length}-{i}"), tweak=tw,
                         fixes=[("f1", "VERIFIED", f1, ["tr"])], promos=[("p", start, start + plen - 1, ["tr"])])
        claims += unit(rr.reconcile(s, as_of=iso(d0 + 200)), "f1").status == "recovery_measured"
    assert claims <= 2, claims


def test_reviewer_outcome_dependent_partial_syncs_are_not_recovery():
    """mnar_sync.py: in each window 2 of the 4 days of every weekday are partial on the treated segment, the best days
    before and the worst after. Was 24 of 40 null claims; bar <= 2."""
    f1 = 120
    pre0 = f1 - 28
    claims = 0
    for i in range(40):
        d0, s0 = r3_store(random.Random(f"a7-{i}"), sigma=0.08, fixes=[("f1", "VERIFIED", f1, ["tr"])])
        rev = {(r["segment"], r["date"]): r["revenue_cents"] for r in s0["daily"]}

        def ratio(d):
            return rev[("tr", iso(d0 + d))] / (rev[("ca", iso(d0 + d))] + rev[("cb", iso(d0 + d))])

        inc = set()
        for lo, top in ((pre0, True), (f1, False)):
            for w in range(7):
                days = sorted((d for d in range(lo, lo + 28) if d % 7 == w), key=ratio, reverse=top)
                inc |= {("tr", d) for d in days[:2]}
        _d0, s = r3_store(random.Random(f"a7-{i}"), sigma=0.08, fixes=[("f1", "VERIFIED", f1, ["tr"])],
                          incomplete=inc)
        u = unit(rr.reconcile(s, as_of=iso(d0 + 200)), "f1")
        assert (u.status, u.reason) == ("unmeasured", "sync_gaps")
        claims += u.status == "recovery_measured"
    assert claims <= 2


@pytest.mark.parametrize("ends_before,excluded", [(14, True), (15, False)])
def test_post_promotion_buffer_line(ends_before, excluded):
    """A promotion ending 14 days before the pre window still covers its first day; 15 days before does not."""
    end = 32 - ends_before
    u = unit(run(make_store(promos=(("p", end - 1, end, ("a",)),), lift={"f1": 300})), "f1")
    assert ((iso(D0 + 32), "post_promotion") in u.excluded_days) is excluded
    assert (iso(D0 + 32) in u.pre_days) is not excluded


@pytest.mark.parametrize("gaps,blocked", [(2, False), (3, True)])
def test_sync_gap_line(gaps, blocked):
    """Two missing or partial days of one series in one window (7%) are allowed; three (11%, over 10%) are not."""
    drop = {("b", D0 + 61)}
    partial = {("b", D0 + 62 + i) for i in range(gaps - 1)}
    u = unit(run(make_store(drop=drop, partial=partial, lift={"f1": 300})), "f1")
    assert (u.reason == "sync_gaps") is blocked
    if blocked:
        assert u.status == "unmeasured" and u.low_usd is None


def test_sync_gaps_count_the_prior_year_series_too():
    drop = {(g, D0 + 61 + i - 364) for g in ("a",) for i in range(3)}
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")),), prior=True, drop=drop)
    u = unit(run(store), "f1")
    assert u.control == ("prior_year", ()) and u.reason == "sync_gaps"


# ---------------------------------------------------------------- AEGIS round 4
def _r4_ratio_picks(rev, lo, top, per_wd, tr=("tr",)):
    d0 = date(2026, 3, 2).toordinal()

    def ratio(d):
        return sum(rev[(g, iso(d0 + d))] for g in tr) / (rev[("ca", iso(d0 + d))] + rev[("cb", iso(d0 + d))])

    picks = []
    for w in range(7):
        picks += sorted((d for d in range(lo, lo + 28) if d % 7 == w), key=ratio, reverse=top)[:per_wd]
    return picks, ratio


def test_reviewer_three_series_two_gaps_each_is_sync_gaps():
    """three_series_mnar.py: each of tr, ca, cb partial on 2 days per window (7% each), 6 different days in all."""
    f1 = 120
    pre0 = f1 - 28
    claims = 0
    for i in range(40):
        mk = lambda inc=(): r3_store(random.Random(f"r4-3s-{i}"), sigma=0.08, fixes=[("f1", "VERIFIED", f1, ["tr"])],
                                     incomplete=inc)[1]
        rev = {(r["segment"], r["date"]): r["revenue_cents"] for r in mk()["daily"]}
        _p, ratio = _r4_ratio_picks(rev, pre0, True, 1)
        inc = set()
        for lo, top in ((pre0, True), (f1, False)):
            sign = 1 if top else -1
            picks = sorted((max((d for d in range(lo, lo + 28) if d % 7 == w), key=lambda d: sign * ratio(d))
                            for w in range(7)), key=lambda d: sign * ratio(d), reverse=True)[:6]
            for j, d in enumerate(picks):
                inc.add((("tr", "ca", "cb")[j % 3], d))
        u = unit(rr.reconcile(mk(inc), as_of=iso(date(2026, 3, 2).toordinal() + 200)), "f1")
        assert u.reason == "sync_gaps"
        claims += u.status == "recovery_measured"
    assert claims <= 2


@pytest.mark.parametrize("nseg,per_wd", [(7, 2), (4, 1), (3, 1)])
def test_reviewer_gaps_split_over_many_treated_segments_are_sync_gaps(nseg, per_wd):
    """multi_series_mnar.py: each treated segment has at most 2 gap days per window, but together they drop 7-14."""
    f1 = 120
    pre0 = f1 - 28
    tr = tuple(f"t{j}" for j in range(nseg))
    claims = 0
    for i in range(40):
        mk = lambda inc=(): r3_store(random.Random(f"r4-msm-{nseg}-{i}"), segs=tr + ("ca", "cb"), sigma=0.08,
                                     fixes=[("f1", "VERIFIED", f1, list(tr))], incomplete=inc)[1]
        rev = {(r["segment"], r["date"]): r["revenue_cents"] for r in mk()["daily"]}
        inc = set()
        for lo, top in ((pre0, True), (f1, False)):
            picks, _ratio = _r4_ratio_picks(rev, lo, top, per_wd, tr)
            for j, d in enumerate(picks):
                inc.add((tr[j % nseg], d))
        u = unit(rr.reconcile(mk(inc), as_of=iso(date(2026, 3, 2).toordinal() + 200)), "f1")
        assert u.reason == "sync_gaps"
        claims += u.status == "recovery_measured"
    assert claims <= 2


@pytest.mark.parametrize("depth,length", [(0.10, 14), (0.20, 7), (0.20, 14)])
def test_reviewer_pre_promotion_lull_is_not_recovery(depth, length):
    """pre_promo_lull.py: the controls dip while shoppers wait for a promotion that starts the day after the post
    window. Was up to 8 of 40 null claims (round 3 agent)."""
    f1 = 120
    start = f1 + 28

    def tw(g, d, v):
        if g == "tr":
            return v
        if start - length <= d < start:
            return v * (1 - depth * (d - (start - length) + 1) / length)
        if start <= d < start + 7:
            return v * 1.4
        return v

    claims = 0
    for i in range(40):
        d0, s = r3_store(random.Random(f"r4-lull-ctl-{depth}-{length}-{i}"), tweak=tw,
                         fixes=[("f1", "VERIFIED", f1, ["tr"])], promos=[("p", start, start + 6, ["ca", "cb"])])
        claims += unit(rr.reconcile(s, as_of=iso(d0 + 200)), "f1").status == "recovery_measured"
    assert claims <= 2


@pytest.mark.parametrize("per_wd", [1, 2])
def test_reviewer_zero_filled_controls_are_sync_gaps(per_wd):
    """zero_control_mnar.py: the mnar_sync days, but as complete control rows at zero revenue."""
    f1 = 120
    pre0 = f1 - 28
    claims = 0
    for i in range(40):
        _d0, s0 = r3_store(random.Random(f"a7-{i}"), sigma=0.08, fixes=[("f1", "VERIFIED", f1, ["tr"])])
        rev = {(r["segment"], r["date"]): r["revenue_cents"] for r in s0["daily"]}
        zero = set()
        for lo, top in ((pre0, True), (f1, False)):
            zero |= set(_r4_ratio_picks(rev, lo, top, per_wd)[0])
        d0, s = r3_store(random.Random(f"a7-{i}"), sigma=0.08,
                         tweak=lambda g, d, v: 0 if g != "tr" and d in zero else v,
                         fixes=[("f1", "VERIFIED", f1, ["tr"])])
        u = unit(rr.reconcile(s, as_of=iso(d0 + 200)), "f1")
        assert u.reason == "sync_gaps"
        claims += u.status == "recovery_measured"
    assert claims <= 2


@pytest.mark.parametrize("starts_after,excluded", [(14, True), (15, False)])
def test_pre_promotion_buffer_line(starts_after, excluded):
    """A promotion starting 14 days after the post window's last day still covers that day; 15 days after does not."""
    start = 87 + starts_after
    u = unit(run(make_store(promos=(("p", start, start + 1, ("b",)),), lift={"f1": 300}, days=130)), "f1")
    assert ((iso(D0 + 87), "pre_promotion") in u.excluded_days) is excluded


@pytest.mark.parametrize("gaps,blocked", [(2, False), (3, True)])
def test_union_gap_line_across_series(gaps, blocked):
    """Gap days on DIFFERENT series count once each toward one window's share: 2 allowed, 3 (one a zero-filled control
    day) not."""
    store = make_store(drop={("a", D0 + 61)}, partial={("b", D0 + 63)}, lift={"f1": 300})
    if gaps == 3:
        for r in store["daily"]:
            if r["segment"] in ("b", "c") and r["date"] == iso(D0 + 66):
                r["revenue_cents"] = 0
    u = unit(run(store), "f1")
    assert (u.reason == "sync_gaps") is blocked


def test_a_zero_filled_promotion_day_is_still_a_gap_day():
    """A zero-control day counts as a gap even when a promotion was the reason it was excluded."""
    store = make_store(drop={("a", D0 + 40)}, promos=(("p", 28, 30, ("b",)),), lift={"f1": 300})
    for r in store["daily"]:
        if r["segment"] in ("b", "c") and r["date"] in (iso(D0 + 33), iso(D0 + 34)):
            r["revenue_cents"] = 0
    u = unit(run(store), "f1")
    assert dict(u.excluded_days)[iso(D0 + 33)] == "post_promotion" and u.reason == "sync_gaps"


# ---------------------------------------------------------------- AEGIS round 5: a zero-filled sync is per series
def _r5_zero(store, cells):
    """Zero the revenue of complete rows at these (segment, ordinal) cells (a zero-filled sync)."""
    want = {(g, iso(t)) for g, t in cells}
    for r in store["daily"]:
        if (r["segment"], r["date"]) in want:
            r["revenue_cents"] = 0
            r["orders"] = 0
    return store


def test_reviewer_one_control_series_zero_filled_is_sync_gaps():
    """zero_series_gap.py: a 14-day outage on ONE of three controls from go-live, sent as zero rows and as partial
    rows. Was 37 of 40 null claims as zero rows (40 of 40 sync_gaps as partial rows); bar <= 2."""
    f1 = 120
    out = set(range(f1, f1 + 14))
    segs = ("tr", "c0", "c1", "c2")
    claims = 0
    for i in range(40):
        for zero in (True, False):
            tw = (lambda g, d, v, z=zero: v * 3 if g == "tr" else (0 if z and g == "c0" and d in out else v))
            d0, s = r3_store(random.Random(f"r5-zsg-{i}"), segs=segs, tweak=tw, fixes=[("f1", "VERIFIED", f1, ["tr"])],
                             incomplete=() if zero else {("c0", d) for d in out})
            u = unit(rr.reconcile(s, as_of=iso(d0 + 200)), "f1")
            assert u.reason == "sync_gaps"
            claims += u.status == "recovery_measured"
    assert claims <= 2


@pytest.mark.parametrize("n_ctl", [2, 3, 4])
@pytest.mark.parametrize("n_days", [1, 2, 3, 5, 7, 10, 14, 28])
def test_reviewer_one_control_zero_fill_sweep(n_ctl, n_days):
    """one_control_zero_fill.py: control c0 of n zero-filled on n_days post days from go-live, null fix. Was up to 40 of
    40 null claims (28 days); bar <= 2 in every cell of 14+ days. 3+ days now sync_gaps, 28 days insufficient_data."""
    f1 = 120
    ctl = tuple(f"c{j}" for j in range(n_ctl))
    days = set(range(f1, f1 + n_days))

    def tw(g, d, v):
        if g == "tr":
            return v * n_ctl
        return 0 if (g == "c0" and d in days) else v

    claims = 0
    for i in range(40):
        d0, s = r3_store(random.Random(f"r5-ozf-{n_ctl}-{n_days}-0-{i}"), segs=("tr",) + ctl, tweak=tw,
                         fixes=[("f1", "VERIFIED", f1, ["tr"])])
        u = unit(rr.reconcile(s, as_of=iso(d0 + 200)), "f1")
        if n_days >= 3:
            assert u.reason == ("insufficient_data" if n_days > 14 else "sync_gaps")
        else:
            assert all((iso(d0 + d), "zero_filled") in u.excluded_days for d in days)
        claims += u.status == "recovery_measured"
    assert claims <= 2


@pytest.mark.parametrize("mode", ["zero_rows", "partial_rows", "missing_rows"])
def test_reviewer_zero_fill_contrast_zero_rows_behave_like_partial_rows(mode):
    """zero_fill_contrast.py: the same 14-day outage on control c0 of 3, sent three ways: all sync_gaps. Zero rows
    were 39 of 40 recovery_measured."""
    f1 = 120
    days = set(range(f1, f1 + 14))
    for i in range(40):
        tw = (lambda g, d, v: v * 3 if g == "tr" else (0 if mode == "zero_rows" and g == "c0" and d in days else v))
        d0, s = r3_store(random.Random(f"r5-ozf-3-14-0-{i}"), segs=("tr", "c0", "c1", "c2"), tweak=tw,
                         fixes=[("f1", "VERIFIED", f1, ["tr"])],
                         incomplete={("c0", d) for d in days} if mode == "partial_rows" else ())
        if mode == "missing_rows":
            gone = {iso(d0 + d) for d in days}
            s["daily"] = [r for r in s["daily"] if not (r["segment"] == "c0" and r["date"] in gone)]
        assert unit(rr.reconcile(s, as_of=iso(d0 + 200)), "f1").reason == "sync_gaps"


def test_reviewer_treated_segment_zero_filled_is_sync_gaps():
    """zero_fill_contrast.py mirror: a unit treating t1 and t2, t2 zero-filled on 14 pre days. Was 40 of 40 claims."""
    f1 = 120
    pre = set(range(f1 - 28, f1 - 14))
    for i in range(40):
        d0, s = r3_store(random.Random(f"r5-tzf-{i}"), segs=("t1", "t2", "c0", "c1"),
                         tweak=lambda g, d, v: 0 if (g == "t2" and d in pre) else v,
                         fixes=[("f1", "VERIFIED", f1, ["t1", "t2"])])
        u = unit(rr.reconcile(s, as_of=iso(d0 + 200)), "f1")
        assert (u.status, u.reason, u.low_usd) == ("unmeasured", "sync_gaps", None)


@pytest.mark.parametrize("series", ["one_control", "treated"])
@pytest.mark.parametrize("gaps,blocked", [(2, False), (3, True)])
def test_zero_filled_series_line(series, gaps, blocked):
    """One control of two (b of b, c), or the treated segment a, zero-filled on 2 post days (allowed, both days not
    measured) or 3 (sync_gaps)."""
    g = "b" if series == "one_control" else "a"
    store = _r5_zero(make_store(lift={"f1": 300}), [(g, D0 + 61 + i) for i in range(gaps)])
    u = unit(run(store), "f1")
    assert (u.reason == "sync_gaps") is blocked
    if not blocked:
        assert u.status == "recovery_measured" and len(u.post_days) == 26
        assert {(iso(D0 + 61), "zero_filled"), (iso(D0 + 62), "zero_filled")} <= set(u.excluded_days)


@pytest.mark.parametrize("gaps,blocked", [(2, False), (3, True)])
def test_zero_filled_prior_year_row_is_a_gap_day(gaps, blocked):
    """For a prior-year control, a zero row 364 days back on one treated segment is a gap day and not measured."""
    store = make_store(fixes=(("f1", "VERIFIED", 60, ("a", "b", "c")),), prior=True, lift={"f1": 300})
    _r5_zero(store, [("b", D0 + 61 + i - 364) for i in range(gaps)])
    u = unit(run(store), "f1")
    assert u.control == ("prior_year", ())
    assert (u.reason == "sync_gaps") is blocked
    if not blocked:
        assert (iso(D0 + 61), "zero_filled") in u.excluded_days and iso(D0 + 61) not in u.post_days


def test_a_low_control_above_zero_is_not_a_gap():
    """ADR: a control that is low but above zero is not a gap (one cent on 3 post days of one control of two)."""
    store = make_store(lift={"f1": 300})
    want = {("b", iso(D0 + 61 + i)) for i in range(3)}
    for r in store["daily"]:
        if (r["segment"], r["date"]) in want:
            r["revenue_cents"] = 1
    u = unit(run(store), "f1")
    assert u.reason != "sync_gaps" and iso(D0 + 61) in u.post_days
