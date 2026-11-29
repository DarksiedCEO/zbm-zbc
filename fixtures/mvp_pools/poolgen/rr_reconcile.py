"""RR-P2 recovered-revenue reconciler pool: synthetic store timelines with planted lifts (test set for RR-P2).

Each record is one store: daily revenue per segment (integer cents), the verify records of its fixes (from RR-P1:
fix id, VERIFIED / FAILED / INCONCLUSIVE, the day the fix went live, the segments it touched), and the store's
promotion calendar. The reconciler must turn the VERIFIED fixes into an honest dollar RANGE, or say why it cannot.

How a timeline is made (integer arithmetic only, from the SHA-256 counter stream in ``common.py``):
- per segment a base level (cents/day) and a noise level (5-10% per day, an Irwin-Hall draw of four uniforms);
- a store-wide weekday pattern and a store-wide season (a peak that repeats every 52 weeks, so a date 364 days
  earlier is in exactly the same season);
- a prior year, when present, is the same process at a lower level (year-over-year growth of 0-15%);
- promotions multiply the covered segments' revenue on the covered days (+25% to +60%), and are on the calendar;
- a fix's planted lift is ``counterfactual * pct / 1000`` on its segments from its go-live day on; ``pct`` is 0 for a
  null case, 120-400 for a lift, 15-40 for a faint lift and -300..-150 for a decline. The planted lift of every cell
  is written to the key, so the truth is known to the cent;
- missing data: rows left out, or rows marked ``complete: false`` (a partial sync) with only part of the revenue;
- AEGIS round 1 classes: heavy tails (on 3% of cells one order worth 2-5 average days), one big order (5-15 average
  days on a treated post day or a control pre day), a fix on a control that ramps in over 20-40 days and goes live
  1-57 days before the treated span (56: still inside the lookback; 57: just outside it), and a control that collapses
  to a few cents on 3-6 post days (or, as a trap, dips to 50-70%, which stays above the quarter floor).
- AEGIS rounds 3-4: every promotion is preceded by an anticipation lull (deepening to 10% on its eve, over 14 days)
  and followed by a stock-up dip (15% the day after, fading over 14 days); missing, partial and zero-filled control
  days are counted once per day across all watched series (the union).
- AEGIS round 5: a zero-filled sync is per series. ``zero_series`` stores zero-fill ONE series (a complete row at 0
  cents) on 2 days of one window (allowed) or 3 (sync_gaps): one control segment of two or three, or the treated
  segment.

Classes (per seed, 436 stores): see CLASSES. The key gives, per store, every reconciliation unit (a fix, or a group
of overlapping fixes measured once), its expected structural answer, the control it must use, the number of pre and
post days it can measure, and the planted truth on exactly those days. The oracle (``rr_reconcile_oracle.py``)
re-derives all of that from the subject data and the stated rules, without this module.

Visible fields carry no class: ids are letters-only hashes (no digits, so the fixture-safety number scan has nothing
to read), store order is shuffled per seed, and fix order is shuffled per store.
"""

from __future__ import annotations

import hashlib
from datetime import date

from . import common
from .common import Stream

POOL_ID = "rr-p2"
PRE_DAYS = 28          # pre window: the 28 days before the (earliest) fix
POST_DAYS = 28         # post window: 28 days from the (latest) fix's go-live day
MIN_DAYS = 14          # fewest measurable days a window may keep
YEAR = 364             # the same-season control period: 52 weeks earlier, same weekday
VERIFIED = "VERIFIED"
UNVERIFIED = ("FAILED", "INCONCLUSIVE")

CLASSES = (
    ("lift", 60), ("null", 50), ("seasonal_null", 25), ("seasonal_lift", 25), ("promo_null", 15),
    ("promo_lift", 15), ("prior_year_lift", 20), ("prior_year_null", 15), ("no_same_season", 15),
    ("overlap_group", 20), ("overlap_unverified", 10), ("contaminated_control", 16), ("missing_light", 15),
    ("missing_heavy", 10), ("not_verified", 10), ("window_not_complete", 10), ("decline", 10), ("faint", 10),
    ("separate_fixes", 9),
    # AEGIS round 1: heavy tails, one big order, a ramping fix on a control, a control that collapses
    ("heavy_tail_null", 15), ("heavy_tail_lift", 10), ("big_order_null", 10), ("big_order_lift", 5),
    ("ramp_control", 12), ("near_zero_control", 8),
    # AEGIS round 5: one series (one control of several, or the treated segment) zero-filled on 2 / 3 days
    ("zero_series", 16),
)
CONTROL_LOOKBACK = 56  # a control must have had no fix go live in the 56 days before the span (nor inside it)
POST_PROMO_BUFFER = 14  # round 3: the 14 days after a promotion are excluded (the stock-up dip)
MAX_GAP_DAYS = 2        # rounds 3-4: more than 10% of a 28-day window (3+ gap days, union of series) -> sync_gaps
PRE_PROMO_BUFFER = 14   # round 4: the 14 days before a promotion starts are excluded (the anticipation lull)
STORES = sum(n for _c, n in CLASSES)

F_LO = date(2026, 2, 2).toordinal()
F_HI = date(2026, 8, 20).toordinal()
_LETTERS = "abcdefghijklmnop"


def lid(prefix: str, seed: str, *parts: object) -> str:
    """An opaque id with no digits at all: 16 letters a-p from SHA-256 of the seed and the record's coordinates."""
    digest = hashlib.sha256("|".join([POOL_ID, seed, *map(str, parts)]).encode("utf-8")).digest()
    return prefix + "-" + "".join(_LETTERS[b >> 4] + _LETTERS[b & 15] for b in digest[:8])


def iso(ordinal: int) -> str:
    return date.fromordinal(ordinal).isoformat()


def _pct(s: Stream, kind: str) -> int:
    if kind == "lift":
        return s.between(120, 400)
    if kind == "faint":
        return s.between(15, 40)
    if kind == "decline":
        return -s.between(150, 300)
    return 0


def _season(plan: dict, t: int) -> int:
    a, c, h = plan["season"]
    x = (t - c) % YEAR
    d = min(x, YEAR - x)
    return 1000 + a * max(0, h - d) // h


def _noise(s: Stream, sigma: int) -> int:
    """Per-mille noise: four 15-bit uniforms from one 60-bit draw, centred, scaled to ``sigma`` per mille."""
    x = s.below(1 << 60)
    total = 0
    for _ in range(4):
        total += 2 * (x & 0x7FFF) - 0x7FFF
        x >>= 15
    return total * sigma // 37838


# ------------------------------------------------------------------------------------------------ planning
def _base_plan(s: Stream, seed: str, idx: int, n_seg: int) -> dict:
    segs = [lid("seg", seed, idx, j) for j in range(n_seg)]
    return {
        "segs": segs,
        "base": {g: s.between(40_000, 400_000) for g in segs},
        "sigma": {g: s.between(50, 100) for g in segs},
        "dow": [s.between(850, 1150) for _ in range(7)],
        "season": (s.between(0, 150), s.between(F_LO - 200, F_HI + 200), s.between(20, 60)),
        "growth": s.between(0, 150),
        "aov": s.between(3500, 9000),
        "fixes": [], "promos": [], "drop": set(), "partial": set(), "prior": False, "heavy": False, "big": {},
        "collapse": {}, "zero": set(),
        "pre_extra": s.between(0, 14),
    }


def _fix(seed: str, idx: int, j: int, status: str, f: int, segs: list, pct: int, ramp: int = 0) -> dict:
    return {"fix_id": lid("fix", seed, idx, j), "status": status, "F": f, "segs": list(segs), "pct": pct,
            "ramp": ramp}


def _as_of_after(s: Stream, last_f: int) -> int:
    # on the line (post window ends the day before as_of) one time in five
    return last_f + POST_DAYS + (0 if s.chance(1, 5) else s.between(1, 25))


def _plan_store(cls: str, s: Stream, seed: str, idx: int) -> dict:
    single = {"lift": "lift", "null": "null", "seasonal_null": "null", "seasonal_lift": "lift", "promo_null": "null",
              "promo_lift": "lift", "decline": "decline", "faint": "faint", "missing_light": None,
              "missing_heavy": None, "not_verified": None, "window_not_complete": None}
    if cls in single:
        p = _base_plan(s, seed, idx, s.between(2, 4))
        f = s.between(F_LO, F_HI)
        x = s.pick(p["segs"])
        kind = single[cls] or s.pick(("lift", "null"))
        status = s.pick(UNVERIFIED) if cls == "not_verified" else VERIFIED
        p["fixes"].append(_fix(seed, idx, 0, status, f, [x], _pct(s, kind)))
        p["as_of"] = _as_of_after(s, f)
        p["prior"] = s.chance(1, 3)
        if cls.startswith("seasonal"):
            p["season"] = (s.between(400, 900), f + s.between(8, 24), s.between(20, 35))   # peak inside the post window
        if cls.startswith("promo") and s.chance(1, 2):
            # buffer lines, as the store's only promotion, on the treated segment. Round 3: ending 14 days before the
            # pre window (its buffer still covers the first pre day) or 15 days before (clear). Round 4: starting 14
            # days after the post window's last day (its lead-in still covers that day) or 15 days after (clear)
            gap = s.pick((POST_PROMO_BUFFER, POST_PROMO_BUFFER + 1))
            if s.chance(1, 2):
                end = f - PRE_DAYS - gap
                start = end - s.below(3)
            else:
                start = f + POST_DAYS - 1 + gap
                end = start + s.below(3)
            p["promos"].append({"promo_id": lid("promo", seed, idx, 2), "start": start, "end": end,
                                "segs": [x], "boost": s.between(250, 600)})
        elif cls.startswith("promo"):
            start = f + s.between(0, 22)
            p["promos"].append({"promo_id": lid("promo", seed, idx, 0), "start": start,
                                "end": start + s.between(1, 5), "segs": [x], "boost": s.between(250, 600)})
            if s.chance(1, 2):
                start = f - s.between(6, 27)
                p["promos"].append({"promo_id": lid("promo", seed, idx, 1), "start": start,
                                    "end": min(f - 1, start + s.between(0, 3)), "segs": list(p["segs"]),
                                    "boost": s.between(250, 600)})
        if cls == "window_not_complete":
            p["as_of"] = f + POST_DAYS - 1 if s.chance(1, 2) else f + s.between(1, POST_DAYS - 2)
        if cls == "missing_light":
            variant = s.pick(("random", "two", "three"))
            if variant == "random":
                cells = [(g, t) for g in p["segs"] for t in range(f - PRE_DAYS, f + POST_DAYS)]
                for _ in range(s.between(1, 6)):
                    (p["drop"] if s.chance(1, 2) else p["partial"]).add(s.pick(cells))
            else:
                # 10% line on the UNION of series (round 4): 2 gap days in one window (allowed) or 3 (sync_gaps), each
                # day's gap on a different series where there are several, and one in three a zero-filled control day
                order = s.shuffled(p["segs"])
                # "two" days are consecutive or one week apart (the same weekday twice: allowed as gaps, but then
                # weekday_imbalance, which no other class reaches since the round 3-4 promotion buffers)
                step = s.pick((1, 7)) if variant == "two" else 1
                start = (f if s.chance(1, 2) else f - PRE_DAYS) + s.below(PRE_DAYS - 2 * step - 1)
                for j, t in enumerate(range(start, start + (2 if variant == "two" else 3) * step, step)):
                    if s.chance(1, 3):
                        p["zero"].update((g, t) for g in p["segs"] if g != x)
                    else:
                        (p["drop"] if s.chance(1, 2) else p["partial"]).add((order[j % len(order)], t))
        if cls == "missing_heavy":
            window = range(f, f + POST_DAYS) if s.chance(1, 2) else range(f - PRE_DAYS, f)
            # on the line (14 kept: still measurable), one under it, or well under it
            keep = s.pick((MIN_DAYS, MIN_DAYS - 1, s.between(5, MIN_DAYS - 2)))
            if keep == MIN_DAYS:
                # 14 days of BOTH windows are lost to promotion buffers, not gaps (rounds 3-4: missing or zero days
                # would be sync_gaps): a promotion ending the day before the pre window (its buffer takes the first
                # two pre weeks) and one starting the day after the post window (its lead-in takes the last two)
                p["promos"].append({"promo_id": lid("promo", seed, idx, 3), "start": f - PRE_DAYS - 3,
                                    "end": f - PRE_DAYS - 1, "segs": [x], "boost": s.between(250, 600)})
                p["promos"].append({"promo_id": lid("promo", seed, idx, 4), "start": f + POST_DAYS,
                                    "end": f + POST_DAYS + 2, "segs": [x], "boost": s.between(250, 600)})
                return p
            for t in s.shuffled(list(window))[: len(window) - keep]:
                (p["drop"] if s.chance(2, 3) else p["partial"]).add((x, t))
        return p
    if cls in ("prior_year_lift", "prior_year_null", "no_same_season"):
        p = _base_plan(s, seed, idx, s.between(1, 3))
        f = s.between(F_LO, F_HI)
        kind = {"prior_year_lift": "lift", "prior_year_null": "null"}.get(cls) or s.pick(("lift", "null"))
        p["fixes"].append(_fix(seed, idx, 0, VERIFIED, f, p["segs"], _pct(s, kind)))
        p["as_of"] = _as_of_after(s, f)
        p["season"] = (s.between(0, 700), f + s.between(-20, 30), s.between(25, 60))
        p["prior"] = cls != "no_same_season"
        if cls == "no_same_season" and s.chance(1, 2):
            p["pre_extra"] = s.between(60, 200)      # history, but from another season: not a control
        return p
    if cls in ("overlap_group", "overlap_unverified"):
        p = _base_plan(s, seed, idx, s.between(2, 4))
        f1 = s.between(F_LO, F_HI)
        f2 = f1 + (PRE_DAYS + POST_DAYS - 1 if s.chance(1, 5) else s.between(0, 40))   # 55: spans still touch
        x = s.pick(p["segs"])
        others = [g for g in p["segs"] if g != x]
        second = [x, s.pick(others)] if len(others) >= 2 and s.chance(1, 3) else [x]
        statuses = [VERIFIED, VERIFIED]
        if cls == "overlap_unverified":
            statuses[s.below(2)] = s.pick(UNVERIFIED)
        p["fixes"].append(_fix(seed, idx, 0, statuses[0], f1, [x], _pct(s, s.pick(("lift", "lift", "null")))))
        p["fixes"].append(_fix(seed, idx, 1, statuses[1], f2, second, _pct(s, s.pick(("lift", "null")))))
        p["as_of"] = _as_of_after(s, f2)
        p["prior"] = s.chance(1, 3)
        return p
    if cls in ("heavy_tail_null", "heavy_tail_lift", "big_order_null", "big_order_lift", "near_zero_control"):
        p = _base_plan(s, seed, idx, 3 if cls == "near_zero_control" else s.between(2, 4))
        f = s.between(F_LO, F_HI)
        x = s.pick(p["segs"])
        kind = "null" if cls.endswith("null") else "lift" if cls != "near_zero_control" else s.pick(("lift", "null"))
        pct = s.between(200, 400) if cls == "big_order_lift" else _pct(s, kind)
        p["fixes"].append(_fix(seed, idx, 0, VERIFIED, f, [x], pct))
        p["as_of"] = _as_of_after(s, f)
        others = [g for g in p["segs"] if g != x]
        if cls.startswith("heavy"):
            p["heavy"] = True               # on 3% of cells, one big order worth 2-5 average days
        elif cls.startswith("big"):
            where = s.pick(("treated_post", "treated_post", "control_pre"))
            cell = (x, f + s.below(POST_DAYS)) if where == "treated_post" else (s.pick(others), f - 1 - s.below(PRE_DAYS))
            p["big"][cell] = s.between(5000, 15000)          # one order worth 5-15 average days, per mille
        else:
            p["variant"] = "dip" if s.chance(1, 3) else "collapse"
            start = f + s.below(POST_DAYS - 6)
            for g in others:
                for t in range(start, start + s.between(3, 6)):
                    p["collapse"][(g, t)] = s.between(500, 700) if p["variant"] == "dip" else -s.between(1, 30)
        return p
    if cls == "zero_series":
        # round 5: ONE series zero-filled (complete rows at 0 cents) on 2 consecutive days of one window (allowed) or
        # 3 (sync_gaps). idx % 4 picks the series (one control of two or three; or the treated segment) and the count
        variant = idx % 4
        p = _base_plan(s, seed, idx, s.between(3, 4))
        f = s.between(F_LO, F_HI)
        x = p["segs"][0]
        p["fixes"].append(_fix(seed, idx, 0, VERIFIED, f, [x], _pct(s, s.pick(("lift", "null")))))
        p["as_of"] = _as_of_after(s, f)
        target = x if variant >= 2 else s.pick(p["segs"][1:])
        n = 2 + variant % 2
        start = (f if s.chance(1, 2) else f - PRE_DAYS) + s.below(PRE_DAYS - n + 1)
        p["zero"].update((target, t) for t in range(start, start + n))
        p["variant"] = ("treated" if variant >= 2 else "control", n)
        return p
    if cls == "ramp_control":
        variant = idx % 2                   # 0: two segments, 1: three
        p = _base_plan(s, seed, idx, 2 + variant)
        f = s.between(F_LO + 120, F_HI)
        gap = s.pick((CONTROL_LOOKBACK, CONTROL_LOOKBACK + 1, s.between(1, CONTROL_LOOKBACK - 1)))
        x, y = p["segs"][0], p["segs"][1]
        g_day = f - PRE_DAYS - gap           # the control's fix goes live `gap` days before the treated span
        p["fixes"].append(_fix(seed, idx, 0, VERIFIED, f, [x], _pct(s, s.pick(("lift", "null")))))
        p["fixes"].append(_fix(seed, idx, 1, VERIFIED, g_day, [y], s.between(200, 300), ramp=s.between(20, 40)))
        p["as_of"] = _as_of_after(s, f)
        p["gap"] = gap
        return p
    if cls == "contaminated_control":
        variant = idx % 4
        p = _base_plan(s, seed, idx, 3 if variant == 3 else 2)
        f = s.between(F_LO, F_HI - 20)
        fb = f + s.between(-20, 20)
        x, y = p["segs"][0], p["segs"][1]
        p["fixes"].append(_fix(seed, idx, 0, VERIFIED, f, [x], _pct(s, s.pick(("lift", "null")))))
        p["fixes"].append(_fix(seed, idx, 1, s.pick(UNVERIFIED) if variant == 1 else VERIFIED, fb, [y],
                               _pct(s, s.pick(("lift", "null")))))
        p["as_of"] = _as_of_after(s, max(f, fb))
        p["prior"] = variant == 2
        p["variant"] = variant
        return p
    if cls == "separate_fixes":
        p = _base_plan(s, seed, idx, 3)
        f = s.between(F_LO, F_LO + 60)
        # 56: spans no longer touch (two units). Round 2: the earlier fix on the SAME segment is inside the second
        # unit's lookback when fb - f <= 28 + 56 = 84 (prior_fix_ramping); 85 is just outside it
        fb = f + s.pick((PRE_DAYS + POST_DAYS, PRE_DAYS + CONTROL_LOOKBACK, PRE_DAYS + CONTROL_LOOKBACK + 1,
                         s.between(57, 110)))
        x = s.pick(p["segs"])
        ramp = s.between(20, CONTROL_LOOKBACK) if s.chance(1, 2) else 0
        p["fixes"].append(_fix(seed, idx, 0, VERIFIED, f, [x], _pct(s, s.pick(("lift", "null"))), ramp=ramp))
        p["fixes"].append(_fix(seed, idx, 1, VERIFIED, fb, [x], _pct(s, s.pick(("lift", "null")))))
        p["as_of"] = _as_of_after(s, fb)
        return p
    raise ValueError(f"unknown class {cls}")


# ------------------------------------------------------------------------------------------------ rendering
def _span(p: dict) -> tuple[int, int]:
    return min(f["F"] for f in p["fixes"]) - PRE_DAYS - p["pre_extra"], p["as_of"] - 1


def _prior_span(p: dict) -> tuple[int, int]:
    lo = min(f["F"] for f in p["fixes"]) - PRE_DAYS - YEAR - 3
    hi = max(f["F"] for f in p["fixes"]) + POST_DAYS - 1 - YEAR + 3
    return lo, hi


def _render(p: dict, s: Stream) -> tuple[list, dict]:
    """Daily rows and the planted lift per fix ({fix_id: {segment: {date: cents}}})."""
    lo, hi = _span(p)
    rows, lifts = [], {f["fix_id"]: {} for f in p["fixes"]}
    for g in p["segs"]:
        ns = s.child(f"noise|{g}")
        for t in range(lo, hi + 1):
            mu = p["base"][g] * _season(p, t) // 1000 * p["dow"][t % 7] // 1000
            cf = mu * (1000 + _noise(ns, p["sigma"][g])) // 1000
            rev = cf
            for pr in p["promos"]:
                if g in pr["segs"] and pr["start"] <= t <= pr["end"]:
                    rev = rev * (1000 + pr["boost"]) // 1000
                if g in pr["segs"] and pr["start"] - PRE_PROMO_BUFFER <= t < pr["start"]:
                    # the anticipation lull: deepening to 100 per mille on the eve of the promotion
                    rev = rev * (1000 - 100 * (t - pr["start"] + PRE_PROMO_BUFFER + 1) // PRE_PROMO_BUFFER) // 1000
                if g in pr["segs"] and pr["end"] < t <= pr["end"] + POST_PROMO_BUFFER:
                    # the stock-up dip: 150 per mille the day after, fading to nothing by the end of the buffer
                    rev = rev * (1000 - 150 * (pr["end"] + POST_PROMO_BUFFER + 1 - t) // POST_PROMO_BUFFER) // 1000
            if p["heavy"] and s.child(f"heavy|{g}|{t}").chance(3, 100):
                rev += mu * s.child(f"heavy-size|{g}|{t}").between(2000, 5000) // 1000
            if (g, t) in p["big"]:
                rev += mu * p["big"][(g, t)] // 1000
            for f in p["fixes"]:
                if g in f["segs"] and t >= f["F"] and f["pct"]:
                    lift = cf * f["pct"] // 1000
                    if f["ramp"]:
                        lift = lift * min(t - f["F"], f["ramp"]) // f["ramp"]
                    if not lift:
                        continue
                    lifts[f["fix_id"]].setdefault(g, {})[iso(t)] = lift
                    rev += lift
            if (g, t) in p["zero"]:
                rev = 0
            if (g, t) in p["collapse"]:
                c = p["collapse"][(g, t)]
                rev = -c if c < 0 else rev * c // 1000          # collapse: a few cents; dip: 50-70% of the day
            if (g, t) in p["drop"]:
                continue
            complete = (g, t) not in p["partial"]
            if not complete:
                rev = rev * s.child(f"partial|{g}|{t}").between(300, 800) // 1000
            rows.append({"segment": g, "date": iso(t), "revenue_cents": rev, "orders": rev // p["aov"],
                         "complete": complete})
        if p["prior"]:
            ps = s.child(f"prior|{g}")
            plo, phi = _prior_span(p)
            for t in range(plo, phi + 1):
                mu = p["base"][g] * (1000 - p["growth"]) // 1000 * _season(p, t) // 1000 * p["dow"][t % 7] // 1000
                rev = mu * (1000 + _noise(ps, p["sigma"][g])) // 1000
                rows.append({"segment": g, "date": iso(t), "revenue_cents": rev, "orders": rev // p["aov"],
                             "complete": True})
    rows.sort(key=lambda r: (r["date"], r["segment"]))
    return rows, lifts


# ------------------------------------------------------------------------------------------------ intent
def _days(p: dict, window: range, segs: list, prior: bool) -> list[int]:
    """The window days the plan leaves measurable for these segments: present, complete, no promotion on them."""
    lo, hi = _span(p)
    plo, phi = _prior_span(p)
    out = []
    for t in window:
        ok = all(lo <= t <= hi and (g, t) not in p["drop"] and (g, t) not in p["partial"] for g in segs)
        ok = ok and not any(pr["start"] - PRE_PROMO_BUFFER <= t <= pr["end"] + POST_PROMO_BUFFER
                            and set(pr["segs"]) & set(segs) for pr in p["promos"])
        ok = ok and not any((g, t) in p["zero"] for g in segs)
        if prior:
            ok = ok and p["prior"] and all(plo <= t - YEAR <= phi for _g in segs)
        if ok:
            out.append(t)
    return out


def _expect(cls: str, p: dict) -> list[dict]:
    """Every unit the plan intends, with the answer that follows from the rules (written from intent, not parsed)."""
    fixes = p["fixes"]
    if cls in ("overlap_group", "overlap_unverified"):
        groups = [fixes]
    else:
        groups = [[f] for f in fixes]
    units = []
    for grp in groups:
        treated = sorted({g for f in grp for g in f["segs"]})
        first, last = min(f["F"] for f in grp), max(f["F"] for f in grp)
        pre, post = range(first - PRE_DAYS, first), range(last, last + POST_DAYS)
        statuses = {f["status"] for f in grp}
        unit = {"fix_ids": sorted(f["fix_id"] for f in grp), "class": cls, "expect": "measurable", "reason": None,
                "control": None, "pre_days": None, "post_days": None, "true_recovered_cents": None,
                "lift_kind": _lift_kind([f["pct"] for f in grp])}
        if VERIFIED not in statuses:
            unit.update(expect="not_reconciled", reason="not_verified")
        elif statuses != {VERIFIED}:
            unit.update(expect="refused", reason="overlap_unverified")
        elif post.stop - 1 >= p["as_of"]:
            unit.update(expect="unmeasured", reason="window_not_complete")
        elif cls == "separate_fixes" and grp[0] is fixes[1] and fixes[1]["F"] - fixes[0]["F"] <= PRE_DAYS + CONTROL_LOOKBACK:
            unit.update(expect="unmeasured", reason="prior_fix_ramping")   # the first fix may still be ramping in
        else:
            controls = [g for g in p["segs"] if g not in treated]
            if cls == "contaminated_control" and p["variant"] != 3:
                controls = []                       # the only other segment was touched inside the window
            elif cls == "contaminated_control":
                controls = [p["segs"][2]]
            elif cls == "ramp_control" and grp[0]["ramp"] == 0 and p["gap"] <= CONTROL_LOOKBACK:
                controls = p["segs"][2:]            # the ramping control's fix went live inside the lookback
            if controls:
                control, prior = {"kind": "segments", "segments": sorted(controls)}, False
            elif p["prior"]:
                control, prior = {"kind": "prior_year"}, True
            else:
                control, prior = None, False
            if control is None:
                unit.update(expect="unmeasured", reason="no_same_season_control")
            else:
                segs = treated + ([] if prior else controls)
                pre_d, post_d = _days(p, pre, segs, prior), _days(p, post, segs, prior)
                unit.update(control=control, pre_days=len(pre_d), post_days=len(post_d))
                lo_span, hi_span = _span(p)
                plo, phi = _prior_span(p)

                def gap_day(t: int) -> bool:
                    # rounds 4-5: the union of series; a zero-filled row on ANY one series counts as a gap
                    if any(not lo_span <= t <= hi_span or (g, t) in p["drop"] or (g, t) in p["partial"]
                           or (g, t) in p["zero"] for g in segs):
                        return True
                    if prior:
                        return not (p["prior"] and plo <= t - YEAR <= phi)
                    return False

                if len(pre_d) < MIN_DAYS or len(post_d) < MIN_DAYS:
                    unit.update(expect="unmeasured", reason="insufficient_data")
                elif any(sum(gap_day(t) for t in w) > MAX_GAP_DAYS for w in (pre, post)):
                    unit.update(expect="unmeasured", reason="sync_gaps")
                elif any(abs(sum(d % 7 == w for d in pre_d) - sum(d % 7 == w for d in post_d)) > 1 for w in range(7)):
                    unit.update(expect="unmeasured", reason="weekday_imbalance")
                elif cls == "near_zero_control" and p["variant"] == "collapse":
                    unit.update(expect="unmeasured", reason="control_collapsed")
                else:
                    unit["true_recovered_cents"] = 0      # filled from the renderer's recorded lift
        units.append(unit)
    return units


def _lift_kind(pcts: list[int]) -> str:
    if all(x == 0 for x in pcts):
        return "null"
    if all(x <= 0 for x in pcts):
        return "decline"
    if max(pcts) < 100:
        return "faint"
    return "lift"


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    plan_order = [c for c, n in CLASSES for _ in range(n)]
    stores, key = [], []
    for idx, cls in enumerate(plan_order):
        s = root.child(f"store{idx}")
        p = _plan_store(cls, s.child("plan"), seed, idx)
        rows, lifts = _render(p, s.child("render"))
        units = _expect_with_lifts(cls, p, lifts)
        order = s.child("order")
        store_id = lid("store", seed, idx)
        stores.append({
            "fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "as_of": iso(p["as_of"]),
            "store": {
                "store_id": store_id,
                "segments": list(p["segs"]),
                "daily": rows,
                "fixes": [{"fix_id": f["fix_id"], "verify_status": f["status"], "fixed_on": iso(f["F"]),
                           "segments": list(f["segs"])} for f in order.shuffled(p["fixes"])],
                "promotions": [{"promo_id": pr["promo_id"], "start": iso(pr["start"]), "end": iso(pr["end"]),
                                "segments": list(pr["segs"])} for pr in p["promos"]],
            },
        })
        key.append({"store_id": store_id, "units": units,
                    "planted_lift": {fid: by_seg for fid, by_seg in sorted(lifts.items()) if by_seg}})
    perm = root.child("shuffle").shuffled(range(len(stores)))
    return [stores[i] for i in perm], [key[i] for i in perm]


def _expect_with_lifts(cls: str, p: dict, lifts: dict) -> list[dict]:
    units = _expect(cls, p)
    for u in units:
        if u["true_recovered_cents"] is None:
            continue
        # recompute the truth from the renderer's recorded lift on exactly the measurable post days
        grp = [f for f in p["fixes"] if f["fix_id"] in u["fix_ids"]]
        treated = sorted({g for f in grp for g in f["segs"]})
        last = max(f["F"] for f in grp)
        segs = treated + (u["control"]["segments"] if u["control"]["kind"] == "segments" else [])
        post_d = _days(p, range(last, last + POST_DAYS), segs, u["control"]["kind"] == "prior_year")
        u["true_recovered_cents"] = sum(lifts[f["fix_id"]].get(g, {}).get(iso(t), 0)
                                        for f in grp for g in treated for t in post_d)
    return units
