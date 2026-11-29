"""Independent re-derivation of the RR-P2 answer key from the store records alone (plus the key's planted lift for
the truth), using the rules stated in ``rr_reconcile.py`` and the RR-P2 ADR amendment. Imports nothing from the
generator.

What is re-derived for every store, field by field, and compared type-strictly with the key:
- the units: fixes that share a segment and whose 56-day spans meet are one unit (closed transitively);
- each unit's structural answer: not_reconciled / refused / unmeasured (window_not_complete, no_same_season_control,
  insufficient_data) / measurable, from the verify statuses, as_of, the other fixes, the rows and the calendar;
- the control (same-dates segments with no fix inside the span or in the 56 days before it, else the 52-week prior
  year under the same rule, else none);
- a fix on a TREATED segment, not in the unit, live in the 56 days before the pre window or inside the span
  (prior_fix_ramping);
- promotion days, the 14 days after each promotion ends and the 14 days before each one starts are not measured;
- zero-filled rows (round 5): a day on which any treated or control series (prior-year: also the treated segments a
  year back) has a complete row at 0 cents is not measured;
- sync gaps: more than 10% of a window's days are gap days, a gap day being one on which any treated or control series
  (prior-year: also the treated segments a year back) is missing, partial or at 0 cents (round 5: one series is
  enough);
- weekday imbalance: the measured pre and post days' counts of any weekday differ by more than one;
- a collapsed control: any measured post day whose control revenue is under a quarter of the control's mean over the
  measured pre days;
- the number of measurable pre and post days;
- the truth: the key's planted lift summed over exactly the unit's measurable post cells;
- ``lift_kind`` from the planted lift (null: none planted; decline: only negative; faint: every positive fix planted
  under 7% of the revenue on its own planted cells; otherwise lift);
- the planted lift itself is checked: only on a fix's own segments, on or after its go-live day, on days the store's
  span covers, one sign per fix.
``class`` is the set's label (only checked to be a known class name).
"""

from __future__ import annotations

from datetime import date

from . import common

PRE, POST, MIN_KEEP, SHIFT = 28, 28, 14, 364
LOOKBACK = 56      # AEGIS round 1: no fix on a control in the 56 days before the span (nor inside it)
BUFFER = 14        # AEGIS round 3: the 14 days after a promotion ends count as promotion days
GAP_SHARE = 10     # AEGIS rounds 3-4: more than 1/10 of a window's days are gap days -> sync_gaps
LEAD_IN = 14       # AEGIS round 4: the 14 days before a promotion starts count as promotion days
KNOWN_CLASSES = frozenset({
    "lift", "null", "seasonal_null", "seasonal_lift", "promo_null", "promo_lift", "prior_year_lift",
    "prior_year_null", "no_same_season", "overlap_group", "overlap_unverified", "contaminated_control",
    "missing_light", "missing_heavy", "not_verified", "window_not_complete", "decline", "faint", "separate_fixes",
    "heavy_tail_null", "heavy_tail_lift", "big_order_null", "big_order_lift", "ramp_control", "near_zero_control",
    "zero_series"})


def _o(text: str) -> int:
    return date.fromisoformat(text).toordinal()


def _units(fixes: list[dict]) -> list[list[dict]]:
    groups = [[f] for f in fixes]
    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                if any(set(a["segments"]) & set(b["segments"]) and abs(_o(a["fixed_on"]) - _o(b["fixed_on"])) < PRE + POST
                       for a in groups[i] for b in groups[j]):
                    groups[i] += groups.pop(j)
                    merged = True
                    break
            if merged:
                break
    return groups


def derive(record: dict, planted: dict) -> list[dict]:
    store, as_of = record["store"], _o(record["as_of"])
    rows = {(r["segment"], _o(r["date"])): r for r in store["daily"]}
    fixes = store["fixes"]
    out = []
    for grp in _units(fixes):
        ids = sorted(f["fix_id"] for f in grp)
        treated = sorted({g for f in grp for g in f["segments"]})
        first = min(_o(f["fixed_on"]) for f in grp)
        last = max(_o(f["fixed_on"]) for f in grp)
        lo, hi = first - PRE, last + POST - 1
        verified = [f["verify_status"] == "VERIFIED" for f in grp]
        ans = {"fix_ids": ids, "expect": "measurable", "reason": None, "control": None, "pre_days": None,
               "post_days": None, "true_recovered_cents": None}
        out.append(ans)
        if not any(verified):
            ans.update(expect="not_reconciled", reason="not_verified")
            continue
        if not all(verified):
            ans.update(expect="refused", reason="overlap_unverified")
            continue
        if hi >= as_of:
            ans.update(expect="unmeasured", reason="window_not_complete")
            continue
        others = [f for f in fixes if f["fix_id"] not in ids]
        if any(set(f["segments"]) & set(treated) and lo - LOOKBACK <= _o(f["fixed_on"]) <= hi for f in others):
            ans.update(expect="unmeasured", reason="prior_fix_ramping")      # round 2: a fix on a treated segment
            continue

        def touched(g: str, a: int, b: int) -> bool:
            return any(g in f["segments"] and a <= _o(f["fixed_on"]) <= b for f in fixes)

        controls = [g for g in store["segments"] if g not in treated and not touched(g, lo - LOOKBACK, hi)
                    and any((g, t) in rows for t in range(lo, hi + 1))]
        prior = False
        if not controls:
            windows = ((lo, lo + PRE - 1), (hi - POST + 1, hi))
            prior = not any(touched(g, lo - SHIFT - LOOKBACK, hi - SHIFT) for g in treated) and all(
                any((g, t - SHIFT) in rows and rows[(g, t - SHIFT)]["complete"] for t in range(a, b + 1))
                for g in treated for a, b in windows)
            if not prior:
                ans.update(expect="unmeasured", reason="no_same_season_control")
                continue
        ans["control"] = {"kind": "prior_year"} if prior else {"kind": "segments", "segments": sorted(controls)}
        watch = set(treated) | set(controls)

        def keep(t: int) -> bool:
            stamps = [t, t - SHIFT] if prior else [t]
            for g in watch:
                r = rows.get((g, t))
                if r is None or r["complete"] is not True or r["revenue_cents"] == 0:
                    return False
            if prior:
                for g in treated:
                    r = rows.get((g, t - SHIFT))
                    if r is None or r["complete"] is not True or r["revenue_cents"] == 0:
                        return False
            for p in store["promotions"]:
                if set(p["segments"]) & watch and any(_o(p["start"]) - LEAD_IN <= d <= _o(p["end"]) + BUFFER
                                                      for d in stamps):
                    return False
            ctl = sum(rows[(g, t - SHIFT)]["revenue_cents"] for g in treated) if prior else \
                sum(rows[(g, t)]["revenue_cents"] for g in controls)
            return ctl > 0

        pre_days = [t for t in range(lo, lo + PRE) if keep(t)]
        post_days = [t for t in range(hi - POST + 1, hi + 1) if keep(t)]
        ans.update(pre_days=len(pre_days), post_days=len(post_days))
        if len(pre_days) < MIN_KEEP or len(post_days) < MIN_KEEP:
            ans.update(expect="unmeasured", reason="insufficient_data")
            continue

        def control_on(t: int) -> int:
            return sum(rows[(g, t - SHIFT)]["revenue_cents"] for g in treated) if prior else \
                sum(rows[(g, t)]["revenue_cents"] for g in controls)

        streams = [(g, 0) for g in sorted(watch)] + ([(g, SHIFT) for g in treated] if prior else [])
        windows = (range(lo, lo + PRE), range(hi - POST + 1, hi + 1))

        def gap(t: int) -> bool:
            # rounds 4-5: a day counts once if ANY series is missing, partial, or zero-filled (0 cents)
            for g, back in streams:
                r = rows.get((g, t - back))
                if r is None or r["complete"] is not True or r["revenue_cents"] == 0:
                    return True
            return False

        if any(GAP_SHARE * sum(gap(t) for t in w) > len(w) for w in windows):
            ans.update(expect="unmeasured", reason="sync_gaps")             # round 3: too many missing days
            continue
        weekday = lambda d: date.fromordinal(d).weekday()
        if any(abs(sum(weekday(d) == w for d in pre_days) - sum(weekday(d) == w for d in post_days)) > 1
               for w in range(7)):
            ans.update(expect="unmeasured", reason="weekday_imbalance")       # round 2: weekdays unbalanced
            continue

        pre_total = sum(control_on(t) for t in pre_days)
        if any(4 * len(pre_days) * control_on(t) < pre_total for t in post_days):   # under a quarter of the pre mean
            ans.update(expect="unmeasured", reason="control_collapsed")
            continue
        ans["true_recovered_cents"] = sum(planted.get(fid, {}).get(g, {}).get(date.fromordinal(t).isoformat(), 0)
                                          for fid in ids for g in treated for t in post_days)
    return out


def _kind(record: dict, planted: dict, fix_ids: list) -> str:
    """null: nothing planted; decline: only negative lift; otherwise faint when every fix with positive lift planted
    under 7% of the revenue on its own planted cells (complete rows only), else lift. Faint plants are at most 4%,
    lifts at least 10.7%, so the 7% line sits in the gap."""
    values = [c for fid in fix_ids for by_day in planted.get(fid, {}).values() for c in by_day.values()]
    if not any(values):
        return "null"
    if all(v <= 0 for v in values):
        return "decline"
    rows = {(r["segment"], r["date"]): r for r in record["store"]["daily"]}
    for fid in fix_ids:
        lift = revenue = 0
        for g, by_day in planted.get(fid, {}).items():
            for d, cents in by_day.items():
                r = rows.get((g, d))
                if r is not None and r["complete"] is True:
                    lift += cents
                    revenue += r["revenue_cents"]
        if lift > 0 and lift * 100 >= 7 * revenue:
            return "lift"
    return "faint"


def _planting_errors(record: dict, planted: dict) -> list[str]:
    store = record["store"]
    fixes = {f["fix_id"]: f for f in store["fixes"]}
    days = [_o(r["date"]) for r in store["daily"]]
    lo_day, hi_day = (min(days), max(days)) if days else (0, -1)
    errors = []
    for fid, by_seg in planted.items():
        f = fixes.get(fid)
        if f is None:
            errors.append(f"lift planted for unknown fix {fid}")
            continue
        signs = set()
        for g, by_day in by_seg.items():
            if g not in f["segments"]:
                errors.append(f"{fid}: lift on a segment the fix did not touch")
            for d, cents in by_day.items():
                t = _o(d)
                if type(cents) is not int or cents == 0:
                    errors.append(f"{fid}: planted lift must be a non-zero int")
                    continue
                signs.add(cents > 0)
                if t < _o(f["fixed_on"]) or not lo_day <= t <= hi_day:
                    errors.append(f"{fid}: lift on {d}, before the fix or outside the data")
        if len(signs) > 1:
            errors.append(f"{fid}: planted lift changes sign")
    return errors


def check(records: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by_id = {k["store_id"]: k for k in key}
    if len(by_id) != len(key) or sorted(by_id) != sorted(r["store"]["store_id"] for r in records):
        errors.append("answer rows do not match the stores one to one")
    for rec in records:
        sid = rec["store"]["store_id"]
        k = by_id.get(sid)
        if k is None:
            continue
        if set(k) != {"store_id", "units", "planted_lift"}:
            errors.append(f"{sid}: key fields {sorted(k)}")
            continue
        planted = k["planted_lift"]
        errors += [f"{sid}: {e}" for e in _planting_errors(rec, planted)]
        want = derive(rec, planted)
        for w in want:
            w["lift_kind"] = _kind(rec, planted, w["fix_ids"])
        got = []
        for u in k["units"]:
            if type(u) is not dict or u.get("class") not in KNOWN_CLASSES:
                errors.append(f"{sid}: unit with an unknown class")
                continue
            got.append({x: v for x, v in u.items() if x != "class"})
        if common.differs(sorted(got, key=lambda u: u.get("fix_ids")), sorted(want, key=lambda u: u["fix_ids"])):
            errors.append(f"{sid}: key units {got} vs derived {want}")
    return errors
