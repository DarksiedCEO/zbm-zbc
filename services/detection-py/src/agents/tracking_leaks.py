"""Agent Q: tracking / attribution breaks on a Shopify store (Lane Q, docs/rr/tracking-leaks.md).

Single job: find the day a store's own conversion-tracking record broke, against the store's own earlier weeks, so the
client knows its ad spend has been optimised on a blind or skewed signal since then. Two rules, both on online-store
("web") orders only, both from what Shopify itself recorded about the visit that led to each order:

  TQ-1 ``trk_visit_data_break``: the share of web orders carrying Shopify's visit data fell to at most half of the
       store's own 28-day baseline (and by at least 30 points), and is still that low in the last 7 days.
  TQ-2 ``trk_direct_surge``: among web orders whose visit Shopify did record, the share that is direct/unknown (no
       named source, no UTM tag) rose from at most two thirds by at least 30 points and to at least 1.5x the
       baseline, and is still that high.

Days are the STORE's days, in the time zone registered for the store (UTC when none is registered; the coverage note
says which), never the server's local time (Q-T2).

The named day (the finding's ``period_label``, and so its id) is the break's ONSET, found by a rule whose answer does
not change as later daily reads extend or roll the window (Q-T1; ``_break_day``). Days are taken in order and the
FIRST day the change shows from decides: against the week before it, the day's own orders moved and so did the block
of days starting with it and the block after that; against its baseline, the days since and the last 7 days moved.
That day is named only if the change there is a step, not a drift (``_step``), its first week moved, every count
guard holds and the move is significant (a pooled two-proportion z score of at least ``MIN_Z``, exact: Q-T3, so a
steady small store's day-to-day noise is not a break); otherwise nothing is named, and a later day is never named in
its place. A day in the read's first week (its week before not in the read) whose own orders had already moved, with
the change holding since, silences the rule: the break may have begun before the read can see it, so a break whose
onset has rolled out of the daily read goes unreported rather than re-labelled (Lane L's LL11-F5 failure mode).

Why it is stable: the onset's own orders, the blocks after it and the week before it are fixed facts once the blocks
are complete; later reads only add days after it, which keep the change holding while the break lasts. A fully
tracked day is never named (its own orders must have moved). Tolerance: a change made part-way through a day is named
on that day when that day's own orders already moved by the full test, else on the next day, and the same day on
every later read. What can still move it: an order whose visit data Shopify finishes later (``not_ready`` -> ready),
or a late-arriving order, on the days around the onset.

Every finding is UNKNOWN with no dollar figure and cause certainty UNCERTAIN. The orders were paid either way; what is
lost is the record of which channel brought them, and the money that loses (ad spend steered by a wrong signal) is
not in the store's data. The data cannot name the cause either (a theme or checkout change, a cookie banner, a
headless storefront, a redirect that strips tags, or a real change in where customers come from); the text says so.
Whether the ad platforms' own pixels still fire is not read and is never claimed.

``coverage_facts`` is the same judgement the detector makes, so the coverage note and the findings never disagree: a
rule is judged only on days that passed every count guard of that rule, and no finding comes from any other day.
Deterministic: no clock, no randomness; the instant judged against is the snapshot's ``as_of``.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Callable

from zbm_schema import CauseCertainty, EntityType, EvidenceClass, Finding, LeakCategory, new_finding
from zbm_schema.store_zone import DEFAULT_TIMEZONE, resolve_timezone
from zbm_schema.tracking import AGENT_ID, Channel, Journey, TrackingRecord, VisitSource

BASELINE_DAYS = 28
MIN_BASELINE_ORDERS = 30
MIN_RECENT_ORDERS = 20
MIN_RECENT_DAYS = 3
TAIL_DAYS = 7
MIN_TAIL_ORDERS = 5
ONSET_WEEK_DAYS = 7
MIN_BLOCK_ORDERS = 5               # each block from the day, and each week before it, holds at least this many orders
# A step, not a drift: from the week two weeks before the day to the week before it, the share had moved (in the
# rule's direction) by at most this share of the move from the week before to the day's first week. A slow decline
# moves about as much every week, so it is given no onset day. All three weeks are fixed once the first week passes.
MAX_DRIFT_SHARE = Fraction(1, 3)
MIN_BASELINE_TRACKED_PCT = 50      # TQ-1: the store had visit data on at least half its web orders before the day
# TQ-2: the baseline direct share is at most two thirds, the highest share a 1.5x rise can still reach (100%)
MIN_MOVE_POINTS = 30
# Q-T3 significance guard: the baseline-vs-since move must have a pooled two-proportion z score of at least this,
# compared exactly (squared, as fractions). About a 1-in-30,000 one-sided chance per comparison for a store whose
# share did not change; see the spec for the measured false-positive rate.
MIN_Z = 4
# A day in the read's first week whose short week before it already shows the change silences the rule (see
# _break_day) when its two blocks' move from that short reference has z >= this: lower than MIN_Z because silencing is
# the safe side (no finding rather than a re-labelled one); measured in the spec.
SILENCE_MIN_Z = 2

CUSTOMER_ID = "not-collected"
VISIT_DATA = "visit_data"
DIRECT_SHARE = "direct_share"


@dataclass(frozen=True)
class Tally:
    """``hit`` of ``n`` orders (tracked orders for TQ-1, direct/unknown visits for TQ-2)."""
    n: int = 0
    hit: int = 0

    def __add__(self, other: Tally) -> Tally:
        return Tally(self.n + other.n, self.hit + other.hit)

    @property
    def share(self) -> Fraction:
        return Fraction(self.hit, self.n) if self.n else Fraction(0)


@dataclass(frozen=True)
class Candidate:
    """One store day the break could have started on, with the tallies around it."""
    day: date
    base: Tally            # the 28 days before the day
    recent: Tally          # the day to the read
    tail: Tally            # the last 7 days (never before the day)
    tail_from: date
    recent_days: int       # days with a counted order from the day to the read
    head: Tally = Tally()          # the day itself
    head_block: Tally | None = None  # the day and the next days, until they hold MIN_BLOCK_ORDERS+ orders
    next_block: Tally | None = None  # the days after the head block, until they hold MIN_BLOCK_ORDERS+ orders
    week: Tally = Tally()          # the day and the 6 days after it (as far as the read goes)
    pre_week: Tally = Tally()      # the 7 days before the day
    pre_week2: Tally = Tally()     # the week before that (14 to 8 days before the day; what the read holds of it)
    week_before_read: bool = True   # the week before the day is inside the read (its first day or later)


@dataclass(frozen=True)
class Rule:
    """One rule: which orders it counts, what a hit is, its baseline precondition and the direction of the move."""
    key: str
    entity_id: str
    methodology_id: str
    counts: Callable[[TrackingRecord], bool]
    is_hit: Callable[[TrackingRecord], bool]
    baseline_ok: Callable[[Tally], bool]
    falls: bool
    baseline_reason: str


def _web_judgeable(r: TrackingRecord) -> bool:
    return r.channel == Channel.WEB and r.journey != Journey.NOT_READY


def _web_present(r: TrackingRecord) -> bool:
    return r.channel == Channel.WEB and r.journey == Journey.PRESENT


RULES = (
    Rule(VISIT_DATA, "store-visit-data", "trk_visit_data_break", _web_judgeable,
         lambda r: r.journey == Journey.PRESENT,
         lambda b: b.hit * 100 >= MIN_BASELINE_TRACKED_PCT * b.n, falls=True, baseline_reason="baseline_untracked"),
    Rule(DIRECT_SHARE, "store-direct-share", "trk_direct_surge", _web_present,
         lambda r: r.visit_source == VisitSource.DIRECT_UNKNOWN,
         lambda b: b.hit * 3 <= b.n * 2, falls=False, baseline_reason="baseline_mostly_direct"),
)


class ConflictingRecords(ValueError):
    """Two different tracking records for one order id."""


def unique_records(records: list[TrackingRecord]) -> list[TrackingRecord]:
    """One record per order: an exact repeat counts once; two different records for one order are refused."""
    by_id: dict[str, TrackingRecord] = {}
    for r in records:
        if by_id.setdefault(r.order_id, r) != r:
            raise ConflictingRecords(f"two different tracking records for {r.order_id[:64]}")
    return list(by_id.values())


def store_zone(name: str) -> tzinfo:
    """The tzinfo for the store's registered zone name; a name this service cannot resolve is refused."""
    tz = resolve_timezone(name)
    if tz is None:
        raise ValueError("store_timezone is not an IANA time zone this service can resolve")
    return tz


def _store_day(t: datetime, tz: tzinfo) -> date:
    return t.astimezone(tz).date()


def _utc_day(t: datetime) -> date:
    return _store_day(t, timezone.utc)


class _Days:
    """Per-day tallies on the sorted days that have a counted order, with prefix sums: any span of days in O(log n)."""

    def __init__(self, daily: dict[date, Tally]) -> None:
        self.days = sorted(daily)
        self.tallies = [daily[d] for d in self.days]
        self.n = [0]
        self.hit = [0]
        for t in self.tallies:
            self.n.append(self.n[-1] + t.n)
            self.hit.append(self.hit[-1] + t.hit)

    def index(self, d: date) -> int:
        """The index of the first day on or after ``d``."""
        return bisect_left(self.days, d)

    def span(self, lo: int, hi: int) -> Tally:
        """The days with index lo .. hi - 1."""
        return Tally(self.n[hi] - self.n[lo], self.hit[hi] - self.hit[lo])

    def block_from(self, i: int) -> tuple[Tally, int] | None:
        """Index ``i`` and the next days until they hold MIN_BLOCK_ORDERS+ orders, and the index after them; None
        while the read does not hold that many yet."""
        for j in range(i + 1, len(self.days) + 1):
            if self.n[j] - self.n[i] >= MIN_BLOCK_ORDERS:
                return self.span(i, j), j
        return None


def _candidates(records: list[TrackingRecord], as_of: datetime, rule: Rule, tz: tzinfo) -> list[Candidate]:
    """Every store day with a counted order, with its baseline (the 28 days before it), the rest
    of the read from it, the tail (the last 7 days before ``as_of``, never earlier than the day itself), the day
    itself, the blocks of days starting with it, the week before it and its first week. Orders after ``as_of`` are not
    counted."""
    daily: dict[date, Tally] = defaultdict(Tally)
    for r in records:
        if rule.counts(r) and r.placed_at <= as_of:
            daily[_store_day(r.placed_at, tz)] += Tally(1, int(rule.is_hit(r)))
    ds = _Days(daily)
    end = len(ds.days)
    seen = [_store_day(r.placed_at, tz) for r in records if r.placed_at <= as_of]
    first_day = min(seen) if seen else None
    tail_from = _store_day(as_of - timedelta(days=TAIL_DAYS), tz)
    out = []
    for i, d in enumerate(ds.days):
        base_lo = ds.index(d - timedelta(days=BASELINE_DAYS))
        start = max(d, tail_from)
        head = ds.block_from(i)
        nxt = ds.block_from(head[1]) if head else None
        out.append(Candidate(
            day=d, base=ds.span(base_lo, i), recent=ds.span(i, end), tail=ds.span(ds.index(start), end),
            tail_from=start, recent_days=end - i, head=ds.tallies[i],
            week=ds.span(i, ds.index(d + timedelta(days=ONSET_WEEK_DAYS))),
            head_block=head[0] if head else None, next_block=nxt[0] if nxt else None,
            pre_week=ds.span(ds.index(d - timedelta(days=ONSET_WEEK_DAYS)), i),
            pre_week2=ds.span(ds.index(d - timedelta(days=2 * ONSET_WEEK_DAYS)),
                              ds.index(d - timedelta(days=ONSET_WEEK_DAYS))),
            week_before_read=first_day is not None and first_day <= d - timedelta(days=ONSET_WEEK_DAYS)))
    return out


def _enough(c: Candidate) -> bool:
    return (c.base.n >= MIN_BASELINE_ORDERS and c.recent.n >= MIN_RECENT_ORDERS
            and c.recent_days >= MIN_RECENT_DAYS and c.tail.n >= MIN_TAIL_ORDERS)


def _moved(base: Tally, after: Tally, falls: bool) -> bool:
    """Exact: the share moved at least MIN_MOVE_POINTS points in the rule's direction, and to at most half the
    baseline (falls) or at least 1.5x it (rises)."""
    b, a = base.share, after.share
    if falls:
        return (b - a) * 100 >= MIN_MOVE_POINTS and a * 2 <= b
    return (a - b) * 100 >= MIN_MOVE_POINTS and a * 2 >= b * 3


def _significant(base: Tally, after: Tally, falls: bool, z: int = MIN_Z) -> bool:
    """Exact pooled two-proportion z test: the move is in the rule's direction and z >= ``z`` (MIN_Z unless said),
    i.e. diff^2 * nb * na >= z^2 * p * (1 - p) * (nb + na), all as fractions."""
    if not base.n or not after.n:
        return False
    diff = (base.share - after.share) if falls else (after.share - base.share)
    if diff <= 0:
        return False
    pooled = Fraction(base.hit + after.hit, base.n + after.n)
    return diff * diff * base.n * after.n >= z * z * pooled * (1 - pooled) * (base.n + after.n)


def _judged(cands: list[Candidate], rule: Rule) -> list[Candidate]:
    return [c for c in cands if _enough(c) and rule.baseline_ok(c.base)]


def _step(c: Candidate, falls: bool) -> bool:
    """The change is a step at the day, not a drift: the week before it had moved from the week before that by at
    most MAX_DRIFT_SHARE of the move from the week before it to its first week (in the rule's direction)."""
    sign = 1 if falls else -1
    move = sign * (c.pre_week.share - c.week.share)
    return (c.pre_week2.n >= MIN_BLOCK_ORDERS and move > 0
            and sign * (c.pre_week2.share - c.pre_week.share) <= MAX_DRIFT_SHARE * move)


def _break_like(c: Candidate, rule: Rule) -> bool:
    """The change shows from this day, against the week before it (a reference later reads do not change while the
    day is in view; every part here is fixed once the day's first week has passed): the day's own orders moved, so
    did the block of days starting with it, the block after that (MIN_BLOCK_ORDERS+ orders each) and its first
    week."""
    f = rule.falls
    return (c.pre_week.n >= MIN_BLOCK_ORDERS and c.head_block is not None and c.next_block is not None
            and _moved(c.pre_week, c.head, f)
            and _moved(c.pre_week, c.head_block, f) and _moved(c.pre_week, c.next_block, f)
            and _moved(c.pre_week, c.week, f))


def _named(c: Candidate, rule: Rule) -> bool:
    """A day the change shows from is named when the change there is a step (``_step``), it holds since against the
    28-day baseline and still holds in the last 7 days against the week before the day (the rule's move: a break
    that recovered is not reported), every count guard holds and the move from the baseline to since is
    significant."""
    f = rule.falls
    return (_step(c, f) and _moved(c.base, c.recent, f) and _moved(c.pre_week, c.tail, f)
            and _enough(c) and _significant(c.base, c.recent, f))


def _may_be_an_earlier_onset(c: Candidate, rule: Rule) -> bool:
    """For a day in the read's first week (the read holds only part of the week before it): the change shows from it
    against that part (``_break_like``), its two blocks' move from it has z >= SILENCE_MIN_Z (a short reference is
    noisy), and since moved against its baseline."""
    f = rule.falls
    return (_break_like(c, rule) and _significant(c.pre_week, c.head_block + c.next_block, f, SILENCE_MIN_Z)
            and _moved(c.base, c.recent, f))


def _break_day(cands: list[Candidate], rule: Rule) -> Candidate | None:
    """The onset of a break still under way, or None. Days are taken in order; the FIRST day the change shows from
    (``_break_like``) decides: it is named if ``_named`` holds; otherwise nothing is named (a drift, or a break this
    read cannot judge). A later day is never named in its place (Q-T1).

    The read's first week: a day without a whole week before it in the read is never named; if it may be the onset
    (``_may_be_an_earlier_onset``), the break may have begun before the read can see it whole, and nothing is named.
    A day after it inside the same break has broken days in the week before it, so it does not show the change. So
    when a break's onset rolls out of the daily read, the break goes unreported rather than re-labelled under a day
    inside it (Lane L's LL11-F5 failure mode)."""
    for c in cands:
        if c.base.n < MIN_BLOCK_ORDERS or not rule.baseline_ok(c.base):
            continue
        if not c.week_before_read:
            if _may_be_an_earlier_onset(c, rule):
                return None
            continue
        if _break_like(c, rule):
            return c if _named(c, rule) else None
    return None


def _rule_reason(cands: list[Candidate], rule: Rule) -> str | None:
    """Why a rule judged no day (None when it judged at least one)."""
    if _judged(cands, rule):
        return None
    if not cands:
        return "no_web_orders" if rule.key == VISIT_DATA else "no_visit_data"
    return rule.baseline_reason if any(_enough(c) for c in cands) else "too_few_orders"


def coverage_facts(records: list[TrackingRecord], as_of: datetime, store_timezone: str = DEFAULT_TIMEZONE) -> dict:
    """What the check could judge in this read, from the same guards the rules use (counts only), per rule."""
    tz = store_zone(store_timezone)
    records = unique_records(records)
    cands = {rule.key: _candidates(records, as_of, rule, tz) for rule in RULES}
    judged = {rule.key: len(_judged(cands[rule.key], rule)) for rule in RULES}
    by_rule = {rule.key: _rule_reason(cands[rule.key], rule) for rule in RULES}
    enough_any = any(_enough(c) for rule in RULES for c in cands[rule.key])
    web = sum(1 for r in records if _web_judgeable(r) and r.placed_at <= as_of)
    reason = None
    if not any(judged.values()):
        reason = "no_web_orders" if web == 0 else "too_few_orders" if not enough_any else "baseline_untracked"
    return {"web_orders_judgeable": web,
            "web_orders_not_ready": sum(1 for r in records if r.channel == Channel.WEB
                                        and r.journey == Journey.NOT_READY),
            "after_as_of": sum(1 for r in records if r.placed_at > as_of),
            "days_judged_visit_data": judged[VISIT_DATA], "days_judged_direct_share": judged[DIRECT_SHARE],
            "reason_not_judged": reason,
            "reason_not_judged_visit_data": by_rule[VISIT_DATA],
            "reason_not_judged_direct_share": by_rule[DIRECT_SHARE]}


def _pct(t: Tally) -> str:
    return str((Decimal(t.hit) * 100 / Decimal(t.n)).quantize(Decimal(1), ROUND_HALF_UP)) if t.n else "0"


def _cause(rule: Rule, c: Candidate, zone: str) -> str:
    day = c.day.isoformat()
    if rule.key == VISIT_DATA:
        what = (f"Shopify's own record of where online-store orders came from (its visit data) was on {c.base.hit} "
                f"of {c.base.n} web orders in the {BASELINE_DAYS} days before {day} ({_pct(c.base)}%), and on "
                f"{c.recent.hit} of {c.recent.n} from {day} to the read ({_pct(c.recent)}%; {c.tail.hit} of "
                f"{c.tail.n} since {c.tail_from.isoformat()}).")
    else:
        what = (f"Among online-store orders whose visit Shopify recorded, the share with no named source and no UTM "
                f"tag (direct or unknown) was {c.base.hit} of {c.base.n} in the {BASELINE_DAYS} days before {day} "
                f"({_pct(c.base)}%), and {c.recent.hit} of {c.recent.n} from {day} to the read ({_pct(c.recent)}%; "
                f"{c.tail.hit} of {c.tail.n} since {c.tail_from.isoformat()}).")
    return (f"{what} Days are the store's days ({zone}). {day} is the first day whose own orders already showed the "
            f"change ({c.head.hit} of {c.head.n}). A change like this usually means the store's tracking changed on "
            f"or about {day} (a theme, checkout or consent-banner change, a headless storefront, or links that lose "
            f"their tags); it can also be a real change in where customers come from, and this data cannot tell "
            f"which. The ad platforms' own pixels (Meta, Google, TikTok) are not read, so whether they still record "
            f"these orders is not shown. No dollar figure: the orders were paid; what is lost is the record of which "
            f"channel brought them.")


_ONSET_TEXT = (f"Named: the first day whose own orders and next two blocks moved against the week before, if the "
               f"change is a step and holds since ({MIN_RECENT_ORDERS}+ orders, {MIN_RECENT_DAYS}+ days) and in the "
               f"last {TAIL_DAYS} days, at z >= {MIN_Z}.")
METHODOLOGY = {
    VISIT_DATA: (f"Share of online-store orders carrying Shopify's visit data, per store day, in the {BASELINE_DAYS} "
                 f"days before a day against that day to the read. A move: at most half of a baseline of at least "
                 f"{MIN_BASELINE_TRACKED_PCT}% on {MIN_BASELINE_ORDERS}+ orders, and {MIN_MOVE_POINTS}+ points "
                 f"lower. {_ONSET_TEXT} Unfinished visit data not counted. No dollar figure."),
    DIRECT_SHARE: (f"Share of direct/unknown visits among online-store orders with Shopify visit data, per store day, "
                   f"in the {BASELINE_DAYS} days before a day against that day to the read. A move: at least 1.5x a "
                   f"baseline of at most two thirds on {MIN_BASELINE_ORDERS}+ orders, and {MIN_MOVE_POINTS}+ points "
                   f"higher. {_ONSET_TEXT} No dollar figure."),
}


def detect(records: list[TrackingRecord], *, client_id: str, as_of: datetime,
           store_timezone: str = DEFAULT_TIMEZONE) -> list[Finding]:
    """At most one finding per rule: the onset day of a break of the store's tracking record still under way, if
    there is one. All UNKNOWN. ``store_timezone``: the store's registered IANA zone (UTC when none is registered)."""
    tz = store_zone(store_timezone)
    records = unique_records(records)
    findings: list[Finding] = []
    for rule in RULES:
        c = _break_day(_candidates(records, as_of, rule, tz), rule)
        if c is None:
            continue
        findings.append(new_finding(
            client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.TRACKING_ATTRIBUTION_BREAK,
            entity_type=EntityType.PLATFORM, entity_id=rule.entity_id, period_label=c.day.isoformat(),
            customer_id=CUSTOMER_ID, cause_certainty=CauseCertainty.UNCERTAIN,
            cause_description=_cause(rule, c, store_timezone), recoverable_value=None,
            evidence_class=EvidenceClass.UNKNOWN, methodology_id=rule.methodology_id,
            methodology=METHODOLOGY[rule.key]))
    return findings
