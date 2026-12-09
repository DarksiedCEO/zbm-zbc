"""
Agent: Revenue and Order-Volume Anomalies (docs/rr/revenue-anomalies.md)
Single job: flag store days whose orders, net merchandise sales, average
order value or discount share moved far from the store's own recent days
(a robust median/MAD baseline), and days with no orders at all on a store
that normally has orders every day.

Read-only, from the store connector's per-order revenue records (built
only when RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED=1). Deterministic: the
scan's ``as_of`` (the snapshot's taken_at), the instant from which the read
is complete and the store's time zone are passed in, never read from a
clock. No model, no randomness: every rule is a fixed comparison anyone can
recompute from the records.

Evidence (ADR 0001 "Evidence class and methodology"): every finding is
UNKNOWN with no dollar figure and cause certainty UNCERTAIN. An anomaly is
an observation of change, not a proven loss: what the store would have sold
on that day is not in the data, and the change can have a cause that is not
a leak (a holiday, a launch, a planned sale). The cause text states counts
and percentages only, never a dollar amount (the Hallucination Agent
refuses a dollar amount without a backing figure).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from decimal import ROUND_HALF_UP, Decimal, localcontext
from enum import Enum

from zbm_schema import (
    CauseCertainty,
    EntityType,
    EvidenceClass,
    Finding,
    LeakCategory,
    new_finding,
)
from zbm_schema.revenue import RevenueAnomalyRules, RevenueOrder, RevenueStatus, resolve_timezone

AGENT_ID = "revenue-anomalies-v1"
CUSTOMER_NOT_COLLECTED = "not-collected"  # the store connector collects no customer (ADR 0020 section 6)
DEFAULT_RULES = RevenueAnomalyRules()
# 1 / Phi^-1(3/4): makes the median absolute deviation a consistent estimate of a normal spread.
MAD_SCALE = Decimal("1.4826")
# Gremlin flat_store_500: a robust spread below this is zero ("the baseline did not vary"). Logs and ratios are rounded
# at 50 significant digits, so a spread that is truly zero can come out as a rounding residue (about 1e-49) and turn a
# z-score into about 1e49. The smallest real spread of a store's days is far above it: two different cent amounts
# up to 10^15 dollars differ by more than 1e-17 relative, and the share or a log of real days moves by far more than
# 1e-12 unless the days are, to the cent, the same. Bounded by it, a z-score is below 1e15 (every log here is within
# +-100 and every share within 0..1), which every text quantizes exactly.
SPREAD_TOLERANCE = Decimal("1e-12")
# Gremlin year1_500: instants before this are refused (no store order predates it; date arithmetic near year 1
# overflows). The route refuses them as 422 before the agent runs.
EARLIEST_INSTANT = datetime(1970, 1, 1, tzinfo=timezone.utc)
# A store read covers at most 365 days of lookback (store_connector.config.HARD_MAX_LOOKBACK_DAYS); a request that
# spans more is refused rather than walked day by day.
MAX_DAYS = 400
# A day whose counted orders lack an exact amount for more than this share is not judged on money (RA-1).
MAX_INEXACT_SHARE = Decimal("0.10")
# LM-3: at least this many same-weekday baseline days must have the metric before a day of that weekday is judged.
MIN_SAME_WEEKDAY = 2
HUNDRED = Decimal(100)
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")  # locale-independent
ZERO = Decimal(0)


class Rule(str, Enum):
    """One rule; its value is the finding's entity_id (the store-level series the rule watches)."""

    REVENUE_DROP = "store-daily-net-sales"
    ORDERS_DROP = "store-daily-orders"
    AOV_SHIFT = "store-average-order-value"
    ZERO_ORDERS = "store-zero-order-day"
    DISCOUNT_SPIKE = "store-discount-share"


METHODS: dict[Rule, tuple[str, str]] = {
    Rule.REVENUE_DROP: (
        "ra_net_sales_drop",
        "RA-1. A day's net merchandise sales (sum over counted orders of line price x quantity minus the discounts "
        "Shopify recorded) compared with the median of the previous complete store days. Flagged when it is at "
        "least the set percentage below that median AND at least the set number of robust spreads (1.4826 x the "
        "median absolute deviation) below it. No dollar figure: what the day would have sold is not in the data.",
    ),
    Rule.ORDERS_DROP: (
        "ra_orders_drop",
        "RA-2. A day's count of counted orders compared with the median of the previous complete store days. "
        "Flagged when it is at least the set percentage below that median AND at least the set number of robust "
        "spreads (1.4826 x the median absolute deviation) below it. No dollar figure.",
    ),
    Rule.AOV_SHIFT: (
        "ra_aov_shift",
        "RA-3. A day's average order value (net merchandise sales / counted orders with an exact amount) compared "
        "with the median of the previous complete store days that had enough orders. Flagged in either direction "
        "when it moved at least the set percentage AND at least the set number of robust spreads. No dollar figure.",
    ),
    Rule.ZERO_ORDERS: (
        "ra_zero_orders",
        "RA-4. A complete store day with no counted orders, when the store had orders on every same weekday of the "
        "baseline (empty days just before it, the same outage, are not baseline) and its median day has at least the "
        "set number of orders, so an empty day is very unlikely by chance. No dollar figure.",
    ),
    Rule.DISCOUNT_SPIKE: (
        "ra_discount_share",
        "RA-5. A day's discount share (recorded discounts / gross merchandise sales) compared with the median share "
        "of the previous complete store days. Flagged when it rose at least the set number of percentage points AND "
        "at least the set number of robust spreads. No dollar figure: a planned sale looks the same.",
    ),
}


@dataclass(frozen=True)
class DayStats:
    """One complete store day: counted orders, how many have an exact amount, their sums, and orders not counted."""

    day: date
    orders: int
    exact_orders: int
    gross: Decimal
    discounts: Decimal
    not_counted: int

    @property
    def net(self) -> Decimal:
        return self.gross - self.discounts

    @property
    def aov(self) -> Decimal | None:
        return self.net / self.exact_orders if self.exact_orders else None

    @property
    def share(self) -> Decimal | None:
        return self.discounts / self.gross if self.gross > 0 else None


@dataclass(frozen=True)
class Baseline:
    """One metric over the baseline days that have it: its median, and the centre and robust spread (1.4826 x the
    median absolute deviation) of the scale the z-score is taken on (natural log for sales, orders and average
    order value, whose day-to-day changes are multiplicative; plain for the discount share, a proportion)."""

    median: Decimal
    centre: Decimal
    spread: Decimal
    days: int
    log: bool
    # gremlin round 2 spread_tolerance: whether the baseline values were not all equal. A spread can be 0 for the z
    # computation (below SPREAD_TOLERANCE) while the days did vary; the text says which.
    varied: bool = False


@dataclass(frozen=True)
class Hit:
    """One rule firing on one day."""

    rule: Rule
    up: bool
    day: DayStats
    value: Decimal
    base: Baseline
    orders_median: Decimal
    baseline_days: int
    weekday_median: Decimal
    weekday_days: int


def _median(values: list[Decimal]) -> Decimal:
    """The median. Two equal middle values return that value itself (gremlin flat_store_500: ``(a + a) / 2`` is
    rounded at 50 digits and can differ from ``a`` in its last digit, which made a flat baseline's spread non-zero)."""
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2 or s[mid - 1] == s[mid]:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2


def _baseline(values: list[Decimal], *, log: bool) -> Baseline:
    """The baseline of ``values``; on the log scale only positive values can take part (the caller checks how many
    did). Equal values have a spread of exactly zero (compared as raw values, before any log), and a spread below
    SPREAD_TOLERANCE is zero, so the "baseline did not vary" path decides."""
    used = [v for v in values if v > 0] if log else list(values)
    scaled = [v.ln() for v in used] if log else used
    centre = _median(scaled) if scaled else ZERO
    spread = ZERO
    if len(set(used)) > 1:
        spread = MAD_SCALE * _median([abs(v - centre) for v in scaled])
        if spread < SPREAD_TOLERANCE:
            spread = ZERO
    return Baseline(median=_median(used) if used else ZERO, centre=centre, spread=spread, days=len(used), log=log,
                    varied=len(set(used)) > 1)


def _z(value: Decimal, base: Baseline) -> Decimal | None:
    """The robust z-score of ``value``; None when the spread is zero, or (log scale) the value is not positive
    (infinitely far below any positive baseline)."""
    if base.spread == 0 or (base.log and value <= 0):
        return None
    return ((value.ln() if base.log else value) - base.centre) / base.spread


def _far(value: Decimal, base: Baseline, z_tenths: int) -> bool:
    """At least z robust spreads from the centre. A zero spread (the baseline did not vary) leaves the decision to the
    percentage threshold alone; a value of zero is beyond any log-scale threshold."""
    z = _z(value, base)
    return z is None or abs(z) * 10 >= z_tenths


def _midnights(d: date, tz: tzinfo) -> list[datetime]:
    """The UTC instants local midnight of ``d`` names, read before (fold 0) and after (fold 1) a transition."""
    return sorted({datetime.combine(d, time(0), tzinfo=tz).replace(fold=f).astimezone(timezone.utc) for f in (0, 1)})


def _day_start(d: date, tz: tzinfo) -> datetime:
    """The first instant of store day ``d``: the earliest midnight reading that is on ``d`` (a gap at midnight starts
    the day at the transition)."""
    marks = _midnights(d, tz)
    on_day = [t for t in marks if t.astimezone(tz).date() == d]
    return min(on_day) if on_day else marks[0]


def _day_end(d: date, tz: tzinfo) -> datetime:
    """The instant store day ``d`` is over: the latest midnight reading of the next date with ``d`` just before it.
    Gremlin round 2 casey_fold: Antarctica/Casey went from +11 back to +08 at 2010-03-04T15:00Z, so local
    2010-03-04 resumed for an hour after 2010-03-05 had begun; that day ends at 16:00Z, not at 13:00Z."""
    marks = _midnights(d + timedelta(days=1), tz)
    ends = [t for t in marks if (t - timedelta(microseconds=1)).astimezone(tz).date() == d]
    return max(ends) if ends else marks[-1]


def _is_store_day(d: date, tz: tzinfo) -> bool:
    """Whether calendar date ``d`` happens in ``tz`` at all (gremlin apia_skipped_day: Pacific/Apia skipped
    2011-12-30; such a date has no instant, so it is no store day and can never be an empty day). The date exists
    when the start or the end of it, read before or after a transition, maps back to it: a daylight-saving gap at
    midnight shortens a day but leaves its end, so only a skipped date fails all four."""
    for clock in (time(0), time(23, 59, 59, 999999)):
        for fold in (0, 1):
            local = datetime.combine(d, clock, tzinfo=tz).replace(fold=fold)
            if local.astimezone(timezone.utc).astimezone(tz).date() == d:
                return True
    return False


def _check_instants(as_of: datetime, complete_from: datetime) -> None:
    """Both instants aware, in order, and not before EARLIEST_INSTANT (ValueError otherwise)."""
    for name, t in (("as_of", as_of), ("complete_from", complete_from)):
        if t.tzinfo is None or t.utcoffset() is None:
            raise ValueError(f"{name} must be timezone-aware")
        if t < EARLIEST_INSTANT:
            raise ValueError(f"{name} is before {EARLIEST_INSTANT.isoformat()}")
    if complete_from > as_of:
        raise ValueError("complete_from is after as_of")


def _unique(orders: list[RevenueOrder]) -> list[RevenueOrder]:
    """One record per order id; an exact repeat is dropped, two different records under one id are refused."""
    by_id: dict[str, RevenueOrder] = {}
    for o in orders:
        prior = by_id.setdefault(o.order_id, o)
        if prior != o:
            raise ValueError(f"two different records share order_id {o.order_id[:64]}")
    return list(by_id.values())


def build_days(orders: list[RevenueOrder], *, as_of: datetime, complete_from: datetime, tz: tzinfo) -> list[DayStats]:
    """Every complete store day of the read, including days with no orders: a date that happens in the zone (a
    skipped date is no day), whose first instant is not before ``complete_from`` and whose end instant (with the fold
    rules: a day that resumes after a backward transition ends when it is really over) is not after ``as_of``.
    Orders on partial days are not used."""
    _check_instants(as_of, complete_from)
    first = complete_from.astimezone(tz).date()
    last = as_of.astimezone(tz).date()
    if (last - first).days >= MAX_DAYS + 2:
        raise ValueError(f"the read spans more than {MAX_DAYS} days")
    calendar = (first + timedelta(days=i) for i in range((last - first).days + 1))
    # a day is complete when its first instant is in the read and its end instant is not after as_of
    acc = {d: [0, 0, Decimal("0.00"), Decimal("0.00"), 0] for d in calendar
           if _is_store_day(d, tz) and _day_start(d, tz) >= complete_from and _day_end(d, tz) <= as_of}
    if not acc:
        return []
    for o in orders:
        if o.placed_at < complete_from or o.placed_at >= as_of:
            continue
        slot = acc.get(o.placed_at.astimezone(tz).date())
        if slot is None:
            continue
        if o.status != RevenueStatus.COUNTED:
            slot[4] += 1
            continue
        slot[0] += 1
        if o.merchandise_gross_usd is not None:
            slot[1] += 1
            slot[2] += o.merchandise_gross_usd
            slot[3] += o.discounts_usd
    return [DayStats(day=d, orders=a[0], exact_orders=a[1], gross=a[2], discounts=a[3], not_counted=a[4])
            for d, a in sorted(acc.items())]


def _same_weekday(d: DayStats, prior: list[DayStats], metric: Callable[[DayStats], Decimal | None]) -> list[Decimal]:
    """``metric`` on the baseline days that fall on ``d``'s weekday and have it."""
    return [v for b in prior if b.day.weekday() == d.day.weekday() and (v := metric(b)) is not None]


def _weekday_median(d: DayStats, prior: list[DayStats],
                    metric: Callable[[DayStats], Decimal | None]) -> tuple[Decimal, int] | None:
    """LM-3: the median of ``metric`` on the baseline's same weekdays, or None when fewer than MIN_SAME_WEEKDAY have
    it. Every rule's change must also hold against it, so a weekly rhythm (quiet Sundays, a weekly sale day) is
    never a finding."""
    vals = _same_weekday(d, prior, metric)
    return (_median(vals), len(vals)) if len(vals) >= MIN_SAME_WEEKDAY else None


def _orders(b: DayStats) -> Decimal:
    return Decimal(b.orders)


def _net(b: DayStats) -> Decimal:
    return b.net


def _drop(rule: Rule, d: DayStats, prior: list[DayStats], metric: Callable[[DayStats], Decimal], om: Decimal,
          rules: RevenueAnomalyRules) -> Hit | None:
    """RA-1 / RA-2: the day is at least drop_min_percent below the baseline median AND below its same-weekday median,
    and at least z robust spreads below on the log scale."""
    value = metric(d)
    base = _baseline([metric(b) for b in prior], log=True)
    wd = _weekday_median(d, prior, metric)
    keep = 100 - rules.drop_min_percent
    if base.days < rules.min_baseline_days or wd is None or wd[0] <= 0:
        return None          # a weekday that normally sells nothing cannot drop
    if value * 100 > base.median * keep or value * 100 > wd[0] * keep:
        return None
    if not _far(value, base, rules.z_threshold_tenths):
        return None
    return Hit(rule, False, d, value, base, om, len(prior), wd[0], wd[1])


def _aov(d: DayStats, prior: list[DayStats], om: Decimal, rules: RevenueAnomalyRules) -> Hit | None:
    if d.exact_orders < rules.aov_min_orders or om < rules.aov_min_orders:
        return None
    eligible = [b for b in prior if b.exact_orders >= rules.aov_min_orders]
    base = _baseline([b.aov for b in eligible], log=True)
    wd = _weekday_median(d, eligible, lambda b: b.aov)
    if base.days < rules.min_baseline_days or wd is None or wd[0] <= 0:
        return None
    value, pct = d.aov, rules.aov_min_change_percent
    up = value > base.median
    if abs(value - base.median) * 100 < base.median * pct or abs(value - wd[0]) * 100 < wd[0] * pct:
        return None
    if (value > wd[0]) != up or not _far(value, base, rules.z_threshold_tenths):
        return None
    return Hit(Rule.AOV_SHIFT, up, d, value, base, om, len(prior), wd[0], wd[1])


def _discount(d: DayStats, prior: list[DayStats], om: Decimal, rules: RevenueAnomalyRules) -> Hit | None:
    if d.share is None or d.exact_orders < rules.min_baseline_median_orders:
        return None
    base = _baseline([b.share for b in prior if b.share is not None], log=False)
    wd = _weekday_median(d, prior, lambda b: b.share)
    if base.days < rules.min_baseline_days or wd is None:
        return None
    points = rules.discount_share_min_increase_points
    if (d.share - base.median) * 100 < points or (d.share - wd[0]) * 100 < points:
        return None
    if not _far(d.share, base, rules.z_threshold_tenths):
        return None
    return Hit(Rule.DISCOUNT_SPIKE, True, d, d.share, base, om, len(prior), wd[0], wd[1])


def _run_free(prior: list[DayStats]) -> list[DayStats]:
    """The baseline without the empty days just before the judged day (the same outage)."""
    run_free = list(prior)
    while run_free and run_free[-1].orders == 0:
        run_free.pop()
    return run_free


def _judgeable(d: DayStats, prior: list[DayStats], rules: RevenueAnomalyRules) -> bool:
    """LM-4: whether any rule can judge ``d`` at all, by the same volume and history guards the rules use (RA-4 on an
    empty day, RA-1/2/3/5 otherwise). The coverage note counts these days, so it agrees with the findings."""
    if d.orders == 0:
        run_free = _run_free(prior)
        return (len(run_free) >= rules.min_baseline_days
                and _median([Decimal(b.orders) for b in run_free]) >= rules.zero_min_baseline_median_orders)
    return _median([Decimal(b.orders) for b in prior]) >= rules.min_baseline_median_orders


def _zero(d: DayStats, prior: list[DayStats], rules: RevenueAnomalyRules) -> Hit | None:
    """RA-4 on a day with no counted orders. The empty days just before it (the same outage) are not its baseline;
    the store must have had orders on every earlier same weekday of the baseline (a store closed on Sundays is never
    flagged on a Sunday) and a median day busy enough that an empty day is very unlikely by chance."""
    if not _judgeable(d, prior, rules):
        return None
    run_free = _run_free(prior)
    counts = [Decimal(b.orders) for b in run_free]
    om = _median(counts)
    same = _same_weekday(d, run_free, _orders)
    if not same or any(v == 0 for v in same):
        return None
    return Hit(Rule.ZERO_ORDERS, False, d, ZERO, _baseline(counts, log=False), om, len(run_free), _median(same),
               len(same))


def _hits_for_day(d: DayStats, prior: list[DayStats], rules: RevenueAnomalyRules) -> list[Hit]:
    """Every rule that fires on ``d`` against ``prior`` (its baseline days, oldest first)."""
    if d.orders == 0:
        zero = _zero(d, prior, rules)
        return [zero] if zero else []   # no orders: no average or share exists, and a drop would restate RA-4
    if not _judgeable(d, prior, rules):
        return []      # a low-volume baseline: chance alone moves its days by more than any threshold here
    om = _median([Decimal(b.orders) for b in prior])
    hits = [_drop(Rule.ORDERS_DROP, d, prior, _orders, om, rules)]
    if (d.orders - d.exact_orders) <= MAX_INEXACT_SHARE * d.orders:
        hits.append(_drop(Rule.REVENUE_DROP, d, prior, _net, om, rules))
    hits.append(_aov(d, prior, om, rules))
    hits.append(_discount(d, prior, om, rules))
    return [h for h in hits if h is not None]


def _episodes(hits: list[Hit]) -> list[list[Hit]]:
    """Hits of one rule and direction on consecutive store days, as one episode each."""
    out: list[list[Hit]] = []
    for h in sorted(hits, key=lambda h: (h.rule.value, h.up, h.day.day)):
        last = out[-1][-1] if out else None
        if last and (last.rule, last.up) == (h.rule, h.up) and h.day.day == last.day.day + timedelta(days=1):
            out[-1].append(h)
        else:
            out.append([h])
    return out


def _pct(numerator: Decimal, denominator: Decimal) -> str:
    return str((numerator * HUNDRED / denominator).quantize(Decimal(1), ROUND_HALF_UP))


def _num(v: Decimal) -> str:
    """A count or a median of counts: whole numbers without decimals, halves as .5."""
    q = v.quantize(Decimal("0.1"), ROUND_HALF_UP)
    return str(q.to_integral_value()) if q == q.to_integral_value() else str(q)


def _z_text(h: Hit, rules: RevenueAnomalyRules) -> str:
    threshold = Decimal(rules.z_threshold_tenths) / 10
    if h.base.spread == 0 and not h.base.varied:
        return "the baseline days did not vary, so the percentage threshold alone decided"
    if h.base.spread == 0:
        scale = "log-scale " if h.base.log else ""
        return (f"the baseline days varied by less than a robust {scale}spread of {SPREAD_TOLERANCE:e}, so the "
                f"percentage threshold alone decided")
    z = _z(h.value, h.base)
    if z is None:
        return "zero is beyond any log-scale threshold"
    scale = " on a log scale" if h.base.log else ""
    return f"robust z-score{scale} {z.quantize(Decimal('0.1'), ROUND_HALF_UP)}, threshold {threshold}"


def _worst(ep: list[Hit]) -> Hit:
    """The episode's most extreme day (the earliest on a tie): by points for the discount share (its median can be
    0), by the change relative to the median otherwise."""
    def size(h: Hit) -> Decimal:
        gap = abs(h.value - h.base.median)
        if h.rule == Rule.DISCOUNT_SPIKE:
            return gap
        return gap / h.base.median if h.base.median else ZERO

    return max(ep, key=lambda h: (size(h), -h.day.day.toordinal()))


def _span(ep: list[Hit]) -> str:
    a, b = ep[0].day.day.isoformat(), ep[-1].day.day.isoformat()
    return a if len(ep) == 1 else f"{a} to {b} ({len(ep)} days)"


def _observation(ep: list[Hit], rules: RevenueAnomalyRules) -> str:
    h = _worst(ep)
    w, k, om = h.day.day.isoformat(), h.baseline_days, _num(h.orders_median)
    if h.rule == Rule.ZERO_ORDERS:
        skipped = sum(x.day.not_counted for x in ep)
        weekday = WEEKDAYS[ep[0].day.day.weekday()]
        return (f"No counted orders on {_span(ep)}, although the store had orders on every {weekday} of the "
                f"previous {k} complete store days (median {om} orders a day). Orders placed on the empty days but "
                f"not counted (cancelled, payment not completed, other currency or unknown status): {skipped}.")
    zt = _z_text(h, rules)
    wd_name = f"{WEEKDAYS[h.day.day.weekday()]}s"
    if h.rule == Rule.DISCOUNT_SPIKE:
        # LM-1: a store that never discounted has a median share of 0; the change is stated in points, never as a
        # ratio to that median
        points = ((h.value - h.base.median) * HUNDRED).quantize(Decimal(1), ROUND_HALF_UP)
        return (f"Discount share rose on {_span(ep)}: on {w} discounts took {_pct(h.value, Decimal(1))}% of gross "
                f"merchandise sales, against a median of {_pct(h.base.median, Decimal(1))}% over the previous "
                f"{h.base.days} store days with sales and {_pct(h.weekday_median, Decimal(1))}% on their "
                f"{wd_name} (up {points} points; {zt}). {h.day.exact_orders} orders that day.")
    # RA-1/2/3 baselines are log-scale over positive values only, so their median is above zero
    ratio = _pct(h.value, h.base.median)
    # the same-weekday median of a drop or an AOV shift is above zero: _drop and _aov require it
    wd_ratio = _pct(h.value, h.weekday_median)
    if h.rule == Rule.ORDERS_DROP:
        return (f"Orders fell on {_span(ep)}: on {w} the store had {h.day.orders} counted orders against a median of "
                f"{om} over the previous {k} complete store days and {_num(h.weekday_median)} on their {wd_name} "
                f"({ratio}% and {wd_ratio}% of those medians; {zt}).")
    if h.rule == Rule.REVENUE_DROP:
        return (f"Net merchandise sales (line prices minus recorded discounts, before tax and shipping) fell on "
                f"{_span(ep)}: on {w} they were {ratio}% of the median of the previous {k} complete store days and "
                f"{wd_ratio}% of the median of their {wd_name} ({zt}). Counted orders that day: {h.day.orders}, "
                f"against a median of {om}.")
    way = "rose" if h.up else "fell"
    return (f"Average order value {way} on {_span(ep)}: on {w} it was {ratio}% of the median of the "
            f"{h.base.days} previous store days with at least {rules.aov_min_orders} orders and {wd_ratio}% of "
            f"the median of their {wd_name} ({zt}); "
            f"{h.day.exact_orders} orders that day. A fall can mean a price or discount error; a rise, unusually "
            f"large baskets or a price change.")


def _finding(ep: list[Hit], *, client_id: str, tz_name: str, rules: RevenueAnomalyRules) -> Finding:
    rule = ep[0].rule
    method_id, method = METHODS[rule]
    cause = (_observation(ep, rules) + f" Days are store days in {tz_name}. This is a change against the store's own "
             "recent days, not a measured loss: its cause is not in the data (a holiday, launch, sale, outage or "
             "tracking change can do this), so no amount is claimed.")
    return new_finding(
        client_id=client_id,
        agent_id=AGENT_ID,
        leak_category=LeakCategory.REVENUE_ANOMALY,
        entity_type=EntityType.PLATFORM,
        entity_id=rule.value,
        period_label=ep[0].day.day.isoformat(),
        customer_id=CUSTOMER_NOT_COLLECTED,
        cause_certainty=CauseCertainty.UNCERTAIN,
        cause_description=cause,
        recoverable_value=None,
        evidence_class=EvidenceClass.UNKNOWN,
        methodology_id=method_id,
        methodology=method,
    )


def judgement_facts(orders: list[RevenueOrder], *, as_of: datetime, complete_from: datetime, store_timezone: str,
                    rules: RevenueAnomalyRules = DEFAULT_RULES) -> dict:
    """LM-2: what a read lets this check judge, for the coverage note (a check that judged nothing must never look like
    a clean result). ``reason_not_judged`` is None, ``too_few_complete_days`` (fewer complete store days than the
    history the first judged day needs) or ``low_volume`` (no day's baseline reaches the order minimum of the rules
    that would judge it). ``days_judged`` counts the days the rules' own guards let through (LM-4), so a finding
    never sits under a check the note calls NOT COVERED."""
    tz = resolve_timezone(store_timezone)
    if tz is None:
        raise ValueError("store_timezone is not a time zone this service can resolve")
    with localcontext() as ctx:
        ctx.prec = 50
        days = build_days(_unique(orders), as_of=as_of, complete_from=complete_from, tz=tz)
        median = _median([Decimal(d.orders) for d in days]) if days else ZERO
        judged = sum(1 for i in range(rules.min_baseline_days, len(days))
                     if _judgeable(days[i], days[max(0, i - rules.baseline_days):i], rules))
    reason = None
    if len(days) <= rules.min_baseline_days:
        reason = "too_few_complete_days"
    elif judged == 0:
        reason = "low_volume"
    return {"complete_days": len(days), "days_judged": judged,
            "median_orders_per_day": _num(median), "min_history_days": rules.min_baseline_days,
            "min_median_orders": rules.min_baseline_median_orders, "reason_not_judged": reason}


def detect(orders: list[RevenueOrder], *, client_id: str, as_of: datetime, complete_from: datetime,
           store_timezone: str, rules: RevenueAnomalyRules = DEFAULT_RULES) -> list[Finding]:
    """Findings for the anomalous store days in the read (docs/rr/revenue-anomalies.md). One finding per episode:
    consecutive days on which one rule fired in one direction."""
    _check_instants(as_of, complete_from)
    tz = resolve_timezone(store_timezone)
    if tz is None:
        raise ValueError("store_timezone is not a time zone this service can resolve")
    with localcontext() as ctx:
        ctx.prec = 50          # money sums are at most 21 digits; ratios keep 50 significant digits
        days = build_days(_unique(orders), as_of=as_of, complete_from=complete_from, tz=tz)
        hits: list[Hit] = []
        for i in range(rules.min_baseline_days, len(days)):
            prior = days[max(0, i - rules.baseline_days):i]
            hits += _hits_for_day(days[i], prior, rules)
        return [_finding(ep, client_id=client_id, tz_name=store_timezone, rules=rules) for ep in _episodes(hits)]
