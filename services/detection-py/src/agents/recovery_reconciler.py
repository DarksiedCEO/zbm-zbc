"""
Agent: RR-P2 recovered-revenue reconciler (MVP spec v0.1, Revenue Recovery proof layer).
Single job: turn VERIFIED fixes into a recovered-revenue ledger with an honest dollar RANGE and its sources, or say
exactly why no range can be given.

At MVP the agent is a deterministic function of one store's daily revenue, its fixes' verify records (RR-P1) and its
promotion calendar. It performs no network I/O, reads no clock (``as_of`` is an input), uses no randomness and imports
only the standard library. It makes no external calls (``external_calls`` is 0 on every report).

Money (ADR 0003): every revenue figure is an integer number of cents and every sum is exact integer arithmetic. The
statistics (a ratio, a variance, a square root) run in ``decimal`` under this module's private context ``_STATS``
(precision 50, ROUND_HALF_EVEN, InvalidOperation / DivisionByZero / Overflow trapped), entered with ``localcontext``,
never the ambient thread context. The two ends of a range are rounded OUTWARD to whole cents (low down, high up), the
conservative direction for a bound. Dollar strings use the ADR 0003 wire form (``"1234.56"``).

Input (``reconcile(store, *, as_of)``), a dict with exactly these keys:
- ``store_id``: 1-64 ASCII characters ``[A-Za-z0-9._:-]``, starting with a letter or digit;
- ``segments``: 1-16 distinct ids (same charset). Segments are disjoint parts of the store (an order belongs to one);
  the agent cannot check that and relies on it;
- ``daily``: at most 40,000 rows ``{segment, date, revenue_cents, orders, complete}``; ``date`` is ``YYYY-MM-DD``
  (years 1900-2199); ``revenue_cents`` an int from 0 to 10^12; ``orders`` an int from 0 to 10^9; ``complete`` a bool
  (false = a partial sync for that day). One row per (segment, date);
- ``fixes``: at most 64 verify records ``{fix_id, verify_status, fixed_on, segments}``; ``verify_status`` is
  ``VERIFIED``, ``FAILED`` or ``INCONCLUSIVE``; ``fixed_on`` the go-live day; ``segments`` the 1-16 segments it touched;
- ``promotions``: at most 256 ``{promo_id, start, end, segments}`` with start <= end, at most 366 days long.
``as_of`` is a ``YYYY-MM-DD`` date: only days before it are ever measured (rows on or after it are validated, then
unused). Strings must be exactly ASCII
(``type(x) is str``; no normalisation, so look-alikes, invisibles and lone surrogates are refused); ints are exact
ints (bool refused); a missing or extra key, a duplicate id or row, or an unknown segment raises ValueError, and no
other exception escapes. The caller's input is only read, never changed.

Method (ratio-adjusted difference-in-differences, nominal 98% range, robust-claim rules of AEGIS round 1):
1. Units. Two fixes overlap when they share a segment and their spans [fixed_on - 28, fixed_on + 27] intersect.
   Overlap is closed transitively; each connected set is ONE unit, measured once. A unit's pre window is the 28 days
   before its earliest fix; its post window the 28 days from its latest fix (days between are not measured).
2. Status before any arithmetic (first match wins): no VERIFIED fix -> ``not_reconciled`` (``not_verified``); a
   FAILED or INCONCLUSIVE fix in the unit -> ``refused`` (``overlap_unverified``); the post window is not over before
   ``as_of`` -> ``unmeasured`` (``window_not_complete``); any fix of any status, not in the unit, that touched a
   treated segment and went live in the 56 days before the pre window or inside the span -> ``unmeasured``
   (``prior_fix_ramping``): its ramp would be credited to this unit.
3. Control (it must cover the same season). First choice: every segment outside the unit that no fix (of any
   status) touched with a go-live day inside the unit's span or in the CONTROL_LOOKBACK (56) days before it (a fix
   that ramps in may still be moving the control), and that has at least one row in the span; their revenue is summed
   per day. Otherwise, the same treated segments 364 days earlier (52 weeks, same weekday), usable when no fix touched
   them inside that earlier span or the 56 days before it, and both earlier windows hold at least one complete row
   for every treated segment. Otherwise ``unmeasured`` (``no_same_season_control``): a before/after comparison with no
   same-season control would present seasonality as recovery, so it is never made.
4. Days. A window day is measured only when every treated and control segment has a complete row that day (for a
   prior-year control: also on the day 364 earlier), no promotion on the calendar touches a treated or control
   segment that day (or, for a prior-year control, 364 days earlier), the day is not within POST_PROMO_BUFFER (14)
   days after such a promotion ended (``post_promotion``: the stock-up dip that follows a promotion) nor within
   PRE_PROMO_BUFFER (14) days before one starts, whenever it starts, even after the window ends (``pre_promotion``:
   the lull while shoppers wait), and no watched series (each treated and control segment; for a prior-year control
   also the treated segments 364 days earlier) reports zero revenue that day (``zero_filled``: AEGIS round 5, a
   complete row at zero is treated like a partial one). Fewer than 14 measured days in either
   window -> ``unmeasured`` (``insufficient_data``); more than 10% of either window's 28 days are gap days ->
   ``unmeasured`` (``sync_gaps``: missing days are assumed unrelated to sales only below that share). A gap day is a
   day on which ANY watched series (each treated and control segment; for a prior-year control also the treated
   segments 364 days earlier) is missing or incomplete, or reports zero revenue (a zero-filled sync, AEGIS round 5:
   per series, so one control segment or one treated segment at zero is enough), counted once per day whatever
   else excluded it; the measured pre and post days' counts of any weekday differ by
   more than one -> ``unmeasured`` (``weekday_imbalance``; excluded days must not turn a weekday pattern into a
   lift); no treated revenue in the pre window -> ``unmeasured`` (``no_baseline``; kept as a guard, but since round 5
   a measured day has revenue on every treated segment, so it cannot fire); any measured post day whose control revenue is under a quarter of the
   control's mean over the measured pre days (decided in integers) -> ``unmeasured`` (``control_collapsed``).
5. Estimate. T and C are the treated and control revenue per measured day; P the pre days, Q the post days;
   r = T / C per day. k = sum_P T / sum_P C. E = sum_Q T - k * sum_Q C (the change beyond what the control predicts).
   Pooled variance (AEGIS round 1): the relative residual z = (T - kC) / kC of every pre AND post day, about its own
   window's mean, df = |P| + |Q| - 2; with SSr = sum r^2 - (sum r)^2 / n per window this is
   V = (SSr_P + SSr_Q) / df * (sum_Q C^2 + (sum_Q C / sum_P C)^2 * sum_P C^2) (k cancels). SE = sqrt(V).
   t is the two-sided 98% Student-t value and t80 the one-tail 20% value (for 80% power), each for the nearest
   tabulated df at or below df (a larger value: conservative). low = floor(E - t SE), high = ceil(E + t SE) in cents;
   MDE = (t + t80) * SE, the minimum detectable effect: the true lift the low > 0 test finds with about 80% power.
6. Verdict (inverted default), first match wins; every unit past ``no_variation`` states its MDE in ``evidence``
   (``mde_cents``, rounded up):
   - every day's T / C the same within each window (decided exactly in integers: no noise can be estimated, the
     range would collapse to one number) -> ``unmeasured`` (``no_variation``);
   - E <= 0 -> ``no_measurable_recovery`` (``range_below_zero`` or ``range_includes_zero``);
   - 0 < E < MDE, or low <= 0 -> ``below_detectable`` (``under_mde``): a lift this unit cannot reliably detect;
   - dropping any one measured day (pre or post) moves E by more than MAX_DAY_SHARE (15%) of E ->
     ``outlier_driven`` (``single_day_share``); for a post day that is its own share of the lift;
   - dropping any one measured day (pre or post) leaves a range with low <= 0, or no variance ->
     ``fragile_claim`` (``leave_one_out``). Leave-two-out is not done;
   - otherwise ``recovery_measured``: the ledger records the RANGE [low, high] (low > 0, low < high), never one number.
   For every status but the last, nothing enters the ledger (the computed bounds stay in ``evidence`` for audit only;
   ``low_usd`` / ``high_usd`` stay None).
7. Double counting. Every measured unit claims the (segment, day) cells of its post window. Units are built so these
   never meet; a final check still refuses (``double_count_guard``) any measured units whose cells meet, so the same dollars
   can never sit under two entries. A unit of several fixes gets one range; it is never split among its fixes, and
   each fix line says ``joint``.

Totals: ``total_low_usd`` / ``total_high_usd`` add the ends of the measured units' ranges (wider than a 98% range of
the sum, so conservative); both are None when nothing was measured.

Disclosed limits: parallel trends between treated and control is assumed, not tested; a promotion that is not on the
calendar, or segments that are not really disjoint, mislead the estimate; lead data is not joined (this version
measures revenue only: a lead has no observed dollar value here); the range is nominal 98% under roughly independent,
level-proportional daily noise, and strong autocorrelation would make it too narrow; heavy-tailed revenue (big orders)
makes most real lifts unclaimable (``below_detectable`` / ``outlier_driven``): the rules trade recall for no false claims; the prior-year control assumes
the season repeats on the 52-week calendar.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Optional

AGENT = "RR-P2"
AGENT_ID = "recovery-reconciler-v2"
METHOD = ("ratio-adjusted difference-in-differences, untouched same-dates segment control or 52-week prior-year "
          "control, pooled pre+post variance, nominal 98% Student-t range, outward-rounded cents; a claim needs the "
          "estimate at or above the unit's MDE, no day moving it by more than 15%, and every leave-one-day-out range "
          "above zero; docs/adr/0001-amendments/2026-11-29-rr-p2.md")

PRE_DAYS = 28
POST_DAYS = 28
MIN_DAYS = 14
YEAR_DAYS = 364
SPAN_BEFORE, SPAN_AFTER = PRE_DAYS, POST_DAYS - 1   # a fix's span: [fixed_on - 28, fixed_on + 27]

MAX_SEGMENTS = 16
MAX_ROWS = 40_000
MAX_FIXES = 64
MAX_PROMOS = 256
MAX_PROMO_DAYS = 366
MAX_DAY_CENTS = 10 ** 12
MAX_ORDERS = 10 ** 9
STATUSES = ("VERIFIED", "FAILED", "INCONCLUSIVE")

STORE_KEYS = frozenset({"store_id", "segments", "daily", "fixes", "promotions"})
ROW_KEYS = frozenset({"segment", "date", "revenue_cents", "orders", "complete"})
FIX_KEYS = frozenset({"fix_id", "verify_status", "fixed_on", "segments"})
PROMO_KEYS = frozenset({"promo_id", "start", "end", "segments"})

# Student-t critical values by degrees of freedom: T98 the 0.99 quantile (two-sided 98%, the claim level), T80 the
# 0.80 quantile (80% power, for the MDE). Each is the true quantile rounded UP at the third decimal (AEGIS round 2: the
# standard table rounds to nearest, which is up to 1e-5 below the quantile), so no entry is below the true value. A df
# that is not in the table uses the nearest tabulated df BELOW it, whose value is larger (conservative).
# tests/test_recovery_reconciler.py checks, by numerical integration of the t density, that every value used for df
# 24..60 is at or above the true quantile, with no tolerance.
T98 = {24: "2.493", 25: "2.486", 26: "2.479", 27: "2.473", 28: "2.468", 29: "2.463", 30: "2.458", 40: "2.424",
       50: "2.404"}
T80 = {24: "0.857", 25: "0.857", 26: "0.856", 27: "0.856", 28: "0.855", 29: "0.855", 30: "0.854", 40: "0.851",
       50: "0.849"}

# AEGIS round 1 (docs/adr/0001-amendments/2026-11-29-rr-p2.md): robustness of a claim.
MAX_DAY_SHARE = Decimal("0.15")   # no single day (pre or post) may move the estimate by more than 15% of it
CONTROL_LOOKBACK = 56             # a control segment must have had no fix go live in the 56 days before the span
CONTROL_FLOOR_NUM, CONTROL_FLOOR_DEN = 1, 4   # every post day's control >= 1/4 of the control's pre-window mean
# AEGIS round 3
POST_PROMO_BUFFER = 14            # the 14 days after a promotion ends are excluded like promotion days (stock-up dips)
MAX_INCOMPLETE_NUM, MAX_INCOMPLETE_DEN = 1, 10  # more than 10% of a window's days are gap days -> sync_gaps
# AEGIS round 4
PRE_PROMO_BUFFER = 14             # the 14 days before a promotion starts are excluded too (the anticipation lull)
# AEGIS round 5: a zero-revenue row on ANY watched series (treated, control, prior-year treated) is a zero-filled
# sync: the day is excluded (zero_filled) and is a gap day. Revenue is validated >= 0, so this includes the round 4
# zero-control-sum case.

# The private context for the statistics (never the ambient one).
_STATS = Context(prec=50, rounding=ROUND_HALF_EVEN, traps=[InvalidOperation, DivisionByZero, Overflow])

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}", re.ASCII)
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)


@dataclass(frozen=True)
class LedgerUnit:
    unit_id: str
    fix_ids: tuple                  # sorted
    treated_segments: tuple         # sorted
    status: str                     # recovery_measured | no_measurable_recovery | below_detectable | outlier_driven |
                                    # fragile_claim | unmeasured | refused | not_reconciled
    reason: Optional[str]           # None only for recovery_measured
    control: Optional[tuple]        # ("segments", (ids...)) or ("prior_year", ()) or None
    pre_window: Optional[tuple]     # (first, last) ISO dates
    post_window: Optional[tuple]
    pre_days: tuple                 # measured ISO dates
    post_days: tuple
    excluded_days: tuple            # (ISO date, why) for window days not measured
    low_cents: Optional[int]        # the ledger range: set only for recovery_measured
    high_cents: Optional[int]
    low_usd: Optional[str]
    high_usd: Optional[str]
    evidence: tuple                 # (name, value) pairs: sums in cents, order counts, the computed bounds


@dataclass(frozen=True)
class FixLine:
    fix_id: str
    verify_status: str
    unit_id: str
    role: str                       # "sole" (its own unit) or "joint" (one range for the whole unit, never split)


@dataclass(frozen=True)
class ReconcileReport:
    store_id: str
    agent_id: str
    as_of: str
    method: str
    units: tuple                    # LedgerUnit, ordered by unit_id
    fixes: tuple                    # FixLine, ordered by fix_id
    total_low_usd: Optional[str]
    total_high_usd: Optional[str]
    external_calls: int = 0


# ------------------------------------------------------------------------------------------------ validation
def _id(value: object, what: str) -> str:
    if type(value) is not str or not _ID_RE.fullmatch(value):
        raise ValueError(f"{what} must be 1-64 ASCII letters, digits or . _ : - (starting with a letter or digit)")
    return value


def _date(value: object, what: str) -> int:
    if type(value) is not str or not _DATE_RE.fullmatch(value):
        raise ValueError(f"{what} must be a YYYY-MM-DD date")
    try:
        d = date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{what} is not a real calendar date") from None
    if not 1900 <= d.year <= 2199:
        raise ValueError(f"{what} must fall in the years 1900-2199")
    return d.toordinal()


def _int(value: object, lo: int, hi: int, what: str) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{what} must be an int from {lo} to {hi}")
    return value


def _exact_keys(obj: object, keys: frozenset, what: str) -> dict:
    if type(obj) is not dict:
        raise ValueError(f"{what} must be an object")
    for k in obj:
        if type(k) is not str:
            raise ValueError(f"{what}: every field name must be text")
    if set(obj) != keys:
        raise ValueError(f"{what} must hold exactly the fields {sorted(keys)}")
    return obj


def _list(value: object, hi: int, what: str, lo: int = 0) -> list:
    if type(value) is not list or not lo <= len(value) <= hi:
        raise ValueError(f"{what} must be a list of {lo} to {hi} items")
    return value


def _segments(value: object, known: frozenset, what: str) -> frozenset:
    items = _list(value, MAX_SEGMENTS, what, lo=1)
    out = []
    for g in items:
        _id(g, f"{what} entry")
        if g not in known:
            raise ValueError(f"{what} names a segment the store does not have")
        out.append(g)
    if len(set(out)) != len(out):
        raise ValueError(f"{what} lists a segment twice")
    return frozenset(out)


def _parse(store: object, as_of: object):
    s = _exact_keys(store, STORE_KEYS, "store")
    store_id = _id(s["store_id"], "store_id")
    as_of_ord = _date(as_of, "as_of")
    seg_list = _list(s["segments"], MAX_SEGMENTS, "segments", lo=1)
    for g in seg_list:
        _id(g, "segment id")
    if len(set(seg_list)) != len(seg_list):
        raise ValueError("segments lists a segment twice")
    known = frozenset(seg_list)

    cells: dict = {}            # (segment, ordinal) -> (revenue_cents, orders, complete)
    for row in _list(s["daily"], MAX_ROWS, "daily"):
        r = _exact_keys(row, ROW_KEYS, "daily row")
        g = _id(r["segment"], "daily row segment")
        if g not in known:
            raise ValueError("a daily row names a segment the store does not have")
        t = _date(r["date"], "daily row date")
        rev = _int(r["revenue_cents"], 0, MAX_DAY_CENTS, "revenue_cents")
        orders = _int(r["orders"], 0, MAX_ORDERS, "orders")
        if type(r["complete"]) is not bool:
            raise ValueError("complete must be true or false")
        if (g, t) in cells:
            raise ValueError("two daily rows for the same segment and date")
        cells[(g, t)] = (rev, orders, r["complete"])

    fixes = []
    seen = set()
    for item in _list(s["fixes"], MAX_FIXES, "fixes"):
        f = _exact_keys(item, FIX_KEYS, "fix")
        fid = _id(f["fix_id"], "fix_id")
        if fid in seen:
            raise ValueError("two fixes share a fix_id")
        seen.add(fid)
        status = f["verify_status"]
        if type(status) is not str or status not in STATUSES:
            raise ValueError(f"verify_status must be exactly one of {STATUSES}")
        fixes.append((fid, status, _date(f["fixed_on"], "fixed_on"), _segments(f["segments"], known, "fix segments")))

    promos = []
    seen = set()
    for item in _list(s["promotions"], MAX_PROMOS, "promotions"):
        pr = _exact_keys(item, PROMO_KEYS, "promotion")
        pid = _id(pr["promo_id"], "promo_id")
        if pid in seen:
            raise ValueError("two promotions share a promo_id")
        seen.add(pid)
        start, end = _date(pr["start"], "promotion start"), _date(pr["end"], "promotion end")
        if end < start or end - start + 1 > MAX_PROMO_DAYS:
            raise ValueError(f"a promotion must end on or after its start and last at most {MAX_PROMO_DAYS} days")
        promos.append((start, end, _segments(pr["segments"], known, "promotion segments")))
    return store_id, as_of_ord, seg_list, cells, sorted(fixes), promos


# ------------------------------------------------------------------------------------------------ units
def _groups(fixes: list) -> list:
    """Connected sets of overlapping fixes (shared segment and intersecting spans), as sorted lists of fixes."""
    parent = list(range(len(fixes)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (_a, _sa, fa, ga) in enumerate(fixes):
        for j in range(i + 1, len(fixes)):
            _b, _sb, fb, gb = fixes[j]
            if ga & gb and abs(fa - fb) <= SPAN_BEFORE + SPAN_AFTER:
                parent[root(j)] = root(i)
    by_root: dict = {}
    for i, f in enumerate(fixes):
        by_root.setdefault(root(i), []).append(f)
    return sorted((sorted(v) for v in by_root.values()), key=lambda grp: grp[0][0])


def _iso(t: int) -> str:
    return date.fromordinal(t).isoformat()


def _usd(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _unit_id(store_id: str, fix_ids: tuple) -> str:
    text = "rru1\n" + store_id + "\n" + "\n".join(fix_ids)
    return "rru1-" + hashlib.sha256(text.encode("ascii")).hexdigest()[:40]


def _touched(fixes: list, segment: str, lo: int, hi: int) -> bool:
    return any(segment in g and lo <= f <= hi for _i, _s, f, g in fixes)


def _has_row(cells: dict, segment: str, lo: int, hi: int) -> bool:
    return any((segment, t) in cells for t in range(lo, hi + 1))


def _complete(cells: dict, segment: str, t: int) -> bool:
    c = cells.get((segment, t))
    return c is not None and c[2]


def _choose_control(store, unit_fixes, treated, span):
    _sid, _as_of, seg_list, cells, fixes, _promos = store
    lo, hi = span
    controls = tuple(sorted(g for g in seg_list if g not in treated
                            and not _touched(fixes, g, lo - CONTROL_LOOKBACK, hi) and _has_row(cells, g, lo, hi)))
    if controls:
        return ("segments", controls)
    plo, phi = lo - YEAR_DAYS, hi - YEAR_DAYS
    pre_lo, pre_hi = lo, lo + PRE_DAYS - 1
    post_lo, post_hi = hi - POST_DAYS + 1, hi
    usable = not any(_touched(fixes, g, plo - CONTROL_LOOKBACK, phi) for g in treated) and all(
        any(_complete(cells, g, t - YEAR_DAYS) for t in range(a, b + 1))
        for g in treated for a, b in ((pre_lo, pre_hi), (post_lo, post_hi)))
    return ("prior_year", ()) if usable else None


def _series(treated, control, t: int) -> list:
    """The (segment, day) cells of every watched series on day t: each treated and control segment, and for a
    prior-year control also each treated segment 364 days earlier."""
    kind, controls = control
    cells = [(g, t) for g in sorted(treated | frozenset(controls))]
    if kind == "prior_year":
        cells += [(g, t - YEAR_DAYS) for g in sorted(treated)]
    return cells


def _gap_day(cells, treated, control, t: int) -> bool:
    """Any watched series missing, incomplete or at zero revenue on day t (AEGIS rounds 4-5: the union of series;
    a zero on one series is enough)."""
    series = _series(treated, control, t)
    if not all(_complete(cells, g, d) for g, d in series):
        return True
    return any(cells[c][0] == 0 for c in series)


def _select(store, treated, control, window):
    """Measured days of one window as (ordinal, T, C, orders_T), and the excluded days with why."""
    _sid, _as_of, _segs, cells, _fixes, promos = store
    kind, controls = control
    prior = kind == "prior_year"
    watched = treated | frozenset(controls)
    kept, excluded = [], []
    for t in window:
        days = (t, t - YEAR_DAYS) if prior else (t,)
        if not all(_complete(cells, g, t) for g in watched) or (
                prior and not all(_complete(cells, g, t - YEAR_DAYS) for g in treated)):
            excluded.append((_iso(t), "missing_or_incomplete"))
            continue
        if any(s <= d <= e and pg & watched for d in days for s, e, pg in promos):
            excluded.append((_iso(t), "promotion"))
            continue
        if any(e < d <= e + POST_PROMO_BUFFER and pg & watched for d in days for _s, e, pg in promos):
            excluded.append((_iso(t), "post_promotion"))     # AEGIS round 3: the pull-forward dip after a promotion
            continue
        if any(s - PRE_PROMO_BUFFER <= d < s and pg & watched for d in days for s, _e, pg in promos):
            excluded.append((_iso(t), "pre_promotion"))      # AEGIS round 4: shoppers waiting for a promotion
            continue
        if any(cells[c][0] == 0 for c in _series(treated, control, t)):
            excluded.append((_iso(t), "zero_filled"))        # AEGIS round 5: one series at zero is a zero-filled sync
            continue
        tv = sum(cells[(g, t)][0] for g in sorted(treated))
        cv = sum(cells[(g, t - YEAR_DAYS)][0] for g in sorted(treated)) if prior else \
            sum(cells[(g, t)][0] for g in controls)
        kept.append((t, tv, cv, sum(cells[(g, t)][1] for g in sorted(treated))))
    return kept, excluded


def _t(table: dict, df: int) -> Decimal:
    """The tabulated value for the nearest tabulated df at or below ``df`` (larger t: conservative)."""
    usable = [d for d in table if d <= df]
    if not usable:
        raise ValueError("too few measured days for the t table")      # unreachable: windows keep >= 14 days
    return Decimal(table[max(usable)])


def _sums(days: list) -> list:
    """Per window: [n, sum T, sum C, sum C^2 (ints, exact), sum r, sum r^2 (Decimal)], r = T / C per day."""
    n, st, sc, sc2, sr, sr2 = 0, 0, 0, 0, Decimal(0), Decimal(0)
    for _t, tv, cv, _o in days:
        r = Decimal(tv) / Decimal(cv)
        n, st, sc, sc2, sr, sr2 = n + 1, st + tv, sc + cv, sc2 + cv * cv, sr + r, sr2 + r * r
    return [n, st, sc, sc2, sr, sr2]


def _without(s: list, day: tuple) -> list:
    _t, tv, cv, _o = day
    r = Decimal(tv) / Decimal(cv)
    return [s[0] - 1, s[1] - tv, s[2] - cv, s[3] - cv * cv, s[4] - r, s[5] - r * r]


def _bounds(p: list, q: list):
    """(e, low, high, mde, df, t) for window sums p (pre) and q (post), or None when the pooled variance is not > 0.
    Must run under _STATS.

    k = sum_P T / sum_P C; e = sum_Q T - k sum_Q C. The pooled variance of the relative residual z = (T - kC) / kC,
    taken about each window's own mean, is (SSr_P + SSr_Q) / (k^2 df) with SSr = sum r^2 - (sum r)^2 / n and
    df = |P| + |Q| - 2, so V = s2 * k^2 * (sum_Q C^2 + (sum_Q C / sum_P C)^2 sum_P C^2) = (SSr_P + SSr_Q) / df *
    (sum_Q C^2 + (sum_Q C / sum_P C)^2 sum_P C^2): k cancels."""
    if p[0] < 2 or q[0] < 2 or p[1] <= 0:
        return None
    k = Decimal(p[1]) / Decimal(p[2])
    e = Decimal(q[1]) - k * Decimal(q[2])
    ss = (p[5] - p[4] * p[4] / p[0]) + (q[5] - q[4] * q[4] / q[0])
    df = p[0] + q[0] - 2
    ratio = Decimal(q[2]) / Decimal(p[2])
    v = ss / df * (Decimal(q[3]) + ratio * ratio * Decimal(p[3]))
    if v <= 0:
        return None
    se = v.sqrt()
    t = _t(T98, df)
    low = int((e - t * se).to_integral_value(rounding=ROUND_FLOOR))
    high = int((e + t * se).to_integral_value(rounding=ROUND_CEILING))
    mde = (t + _t(T80, df)) * se
    return e, low, high, mde, df, t


def _constant_ratio(days: list) -> bool:
    """True when T / C is the same on every day of the window, decided exactly in integers."""
    _t0, t0, c0, _o0 = days[0]
    return all(tv * c0 == t0 * cv for _t, tv, cv, _o in days)


def _verdict(pre: list, post: list):
    """(status, reason, extra evidence, (low, high) or None) by the stated method and the AEGIS round 1 rules."""
    if _constant_ratio(pre) and _constant_ratio(post):
        return "unmeasured", "no_variation", (), None
    with localcontext(_STATS):
        p, q = _sums(pre), _sums(post)
        full = _bounds(p, q)
        if full is None:
            return "unmeasured", "no_variation", (), None
        e, low, high, mde, df, t = full
        mde_cents = int(mde.to_integral_value(rounding=ROUND_CEILING))
        ev = (("computed_low_cents", low), ("computed_high_cents", high), ("mde_cents", mde_cents),
              ("degrees_of_freedom", df), ("t_value", f"{t}"))
        if e <= 0:
            return "no_measurable_recovery", "range_below_zero" if high < 0 else "range_includes_zero", ev, None
        if e < mde or low <= 0:
            return "below_detectable", "under_mde", ev, None
        # every measured day is dropped in turn (pre and post): its influence on the estimate, and the range without it
        drops = [(_without(p, day), q, day) for day in pre] + [(p, _without(q, day), day) for day in post]
        influence = []
        for p2, q2, day in drops:
            k2 = Decimal(p2[1]) / Decimal(p2[2]) if p2[2] > 0 else None
            e2 = None if k2 is None else Decimal(q2[1]) - k2 * Decimal(q2[2])
            influence.append((None if e2 is None else (e - e2).copy_abs(), day))
        for size, day in influence:
            if size is None or size > MAX_DAY_SHARE * e:
                return "outlier_driven", "single_day_share", ev + (("dominant_day", _iso(day[0])),), None
        for p2, q2, day in drops:
            alt = _bounds(p2, q2)
            if alt is None or alt[1] <= 0:
                return "fragile_claim", "leave_one_out", ev + (("fragile_without_day", _iso(day[0])),), None
    if not 0 < low < high:
        return "unmeasured", "no_variation", ev, None      # fail closed: never a collapsed range
    return "recovery_measured", None, ev, (low, high)


def _measure(store, fix_group):
    store_id, as_of, _segs, _cells, _fixes, _promos = store
    fix_ids = tuple(f[0] for f in fix_group)
    treated = frozenset().union(*(f[3] for f in fix_group))
    first, last = min(f[2] for f in fix_group), max(f[2] for f in fix_group)
    pre_w, post_w = (first - PRE_DAYS, first - 1), (last, last + POST_DAYS - 1)
    statuses = {f[1] for f in fix_group}
    base = dict(unit_id=_unit_id(store_id, fix_ids), fix_ids=fix_ids, treated_segments=tuple(sorted(treated)),
                control=None, pre_window=(_iso(pre_w[0]), _iso(pre_w[1])),
                post_window=(_iso(post_w[0]), _iso(post_w[1])), pre_days=(), post_days=(), excluded_days=(),
                low_cents=None, high_cents=None, low_usd=None, high_usd=None, evidence=())

    def done(status, reason, **kw):
        return LedgerUnit(**{**base, **kw, "status": status, "reason": reason})

    if "VERIFIED" not in statuses:
        return done("not_reconciled", "not_verified")
    if statuses != {"VERIFIED"}:
        return done("refused", "overlap_unverified")
    if post_w[1] >= as_of:
        return done("unmeasured", "window_not_complete")
    # AEGIS round 2: the lookback applies to the TREATED segments too. A fix of any status, not in this unit, that
    # touched a treated segment and went live in the 56 days before the pre window (or inside the span) may still be
    # ramping in, and its ramp would be credited to this unit.
    if any(f[0] not in fix_ids and f[3] & treated and pre_w[0] - CONTROL_LOOKBACK <= f[2] <= post_w[1]
           for f in store[4]):
        return done("unmeasured", "prior_fix_ramping")
    control = _choose_control(store, fix_group, treated, (pre_w[0], post_w[1]))
    if control is None:
        return done("unmeasured", "no_same_season_control")
    pre, ex_pre = _select(store, treated, control, range(pre_w[0], pre_w[1] + 1))
    post, ex_post = _select(store, treated, control, range(post_w[0], post_w[1] + 1))
    kw = dict(control=control, pre_days=tuple(_iso(x[0]) for x in pre), post_days=tuple(_iso(x[0]) for x in post),
              excluded_days=tuple(ex_pre + ex_post))
    sums = (("pre_treated_cents", sum(x[1] for x in pre)), ("pre_control_cents", sum(x[2] for x in pre)),
            ("post_treated_cents", sum(x[1] for x in post)), ("post_control_cents", sum(x[2] for x in post)),
            ("pre_treated_orders", sum(x[3] for x in pre)), ("post_treated_orders", sum(x[3] for x in post)))
    kw["evidence"] = sums
    if len(pre) < MIN_DAYS or len(post) < MIN_DAYS:
        return done("unmeasured", "insufficient_data", **kw)
    # AEGIS rounds 3-5: missing, partial or zero-filled days are assumed unrelated to sales only while they are rare.
    # A window day is a gap day when ANY watched series (each treated and control segment; for a prior-year control
    # also the treated segments 364 days earlier) is missing or incomplete that day, or reports zero revenue (a
    # zero-filled sync; round 5: per series). More than 10% gap days in either window -> not measured.
    # Decided from the rows, whatever reason the day was excluded for (a zero-filled promotion day is a gap day too).
    for lo_w, hi_w in (pre_w, post_w):
        n_gaps = sum(_gap_day(store[3], treated, control, d) for d in range(lo_w, hi_w + 1))
        if MAX_INCOMPLETE_DEN * n_gaps > MAX_INCOMPLETE_NUM * (hi_w - lo_w + 1):
            return done("unmeasured", "sync_gaps", **kw)
    # AEGIS round 2 (fail closed): excluded days must not unbalance the weekdays. If the pre and post windows' counts
    # of any weekday differ by more than one day, a weekday pattern could pass for recovery.
    pre_wd, post_wd = [0] * 7, [0] * 7
    for x in pre:
        pre_wd[x[0] % 7] += 1
    for x in post:
        post_wd[x[0] % 7] += 1
    if any(abs(a - b) > 1 for a, b in zip(pre_wd, post_wd)):
        return done("unmeasured", "weekday_imbalance", **kw)
    if sums[0][1] == 0:
        return done("unmeasured", "no_baseline", **kw)
    pre_c = sums[1][1]
    for d, _tv, cv, _o in post:
        if CONTROL_FLOOR_DEN * cv * len(pre) < CONTROL_FLOOR_NUM * pre_c:
            kw["evidence"] = sums + (("collapsed_control_day", _iso(d)),)
            return done("unmeasured", "control_collapsed", **kw)
    status, reason, extra, bounds = _verdict(pre, post)
    kw["evidence"] = sums + extra
    if bounds is None:
        return done(status, reason, **kw)
    low, high = bounds
    return done(status, reason, low_cents=low, high_cents=high, low_usd=_usd(low), high_usd=_usd(high), **kw)


def _claimed_cells(unit: LedgerUnit) -> set:
    return {(g, d) for g in unit.treated_segments for d in unit.post_days}


def _guard_double_count(units: list) -> list:
    """Refuse every measured unit whose claimed cells meet another measured unit's (never count dollars twice)."""
    measured = [u for u in units if u.status == "recovery_measured"]
    clash = set()
    for i, a in enumerate(measured):
        for b in measured[i + 1:]:
            if _claimed_cells(a) & _claimed_cells(b):
                clash.update((a.unit_id, b.unit_id))
    out = []
    for u in units:
        if u.unit_id in clash:
            u = LedgerUnit(**{**u.__dict__, "status": "refused", "reason": "double_count_guard", "low_cents": None,
                              "high_cents": None, "low_usd": None, "high_usd": None})
        out.append(u)
    return out


# ------------------------------------------------------------------------------------------------ entry point
def reconcile(store: dict, *, as_of: str) -> ReconcileReport:
    """Reconcile one store's fixes into ledger units. Malformed input raises ValueError and nothing else."""
    try:
        return _reconcile(store, as_of)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the store record cannot be reconciled") from exc


def _reconcile(store: object, as_of: object) -> ReconcileReport:
    parsed = _parse(store, as_of)
    store_id, as_of_ord, _segs, _cells, fixes, _promos = parsed
    units = _guard_double_count([_measure(parsed, grp) for grp in _groups(fixes)])
    units.sort(key=lambda u: u.unit_id)
    lines = []
    for u in units:
        role = "sole" if len(u.fix_ids) == 1 else "joint"
        status_of = {f[0]: f[1] for f in fixes}
        lines.extend(FixLine(fid, status_of[fid], u.unit_id, role) for fid in u.fix_ids)
    lines.sort(key=lambda x: x.fix_id)
    measured = [u for u in units if u.status == "recovery_measured"]
    low = _usd(sum(u.low_cents for u in measured)) if measured else None
    high = _usd(sum(u.high_cents for u in measured)) if measured else None
    return ReconcileReport(store_id, AGENT_ID, _iso(as_of_ord), METHOD, tuple(units), tuple(lines), low, high)
