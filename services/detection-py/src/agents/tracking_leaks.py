"""Agent Q: tracking / attribution breaks on a Shopify store (Lane Q, docs/rr/tracking-leaks.md).

Single job: find the day a store's own conversion-tracking record broke, against the store's own earlier weeks, so the
client knows its ad spend has been optimised on a blind or skewed signal since then. Two rules, both on online-store
("web") orders only, both from what Shopify itself recorded about the visit that led to each order:

  TQ-1 ``trk_visit_data_break``: the share of web orders carrying Shopify's visit data fell to at most half of the
       store's own 28-day baseline (and by at least 30 points), and is still that low in the last 7 days.
  TQ-2 ``trk_direct_surge``: among web orders whose visit Shopify did record, the share that is direct/unknown (no
       named source, no UTM tag) rose from at most two thirds by at least 30 points and to at least 1.5x the
       baseline, and is still that high.

Every finding is UNKNOWN with no dollar figure and cause certainty UNCERTAIN. The orders were paid either way; what is
lost is the record of which channel brought them, and the money that loses (ad spend steered by a wrong signal) is
not in the store's data. The data cannot name the cause either (a theme or checkout change, a cookie banner, a
headless storefront, a redirect that strips tags, or a real change in where customers come from); the text says so.
Whether the ad platforms' own pixels still fire is not read and is never claimed.

``coverage_facts`` is the same judgement the detector makes, so the coverage note and the findings never disagree: a
check is covered only when at least one day passed every guard of a rule, and no finding comes from any other day.
Deterministic: no clock, no randomness; the instant judged against is the snapshot's ``as_of``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Callable

from zbm_schema import CauseCertainty, EntityType, EvidenceClass, Finding, LeakCategory, new_finding
from zbm_schema.tracking import AGENT_ID, Channel, Journey, TrackingRecord, VisitSource

BASELINE_DAYS = 28
MIN_BASELINE_ORDERS = 30
MIN_RECENT_ORDERS = 20
MIN_RECENT_DAYS = 3
TAIL_DAYS = 7
MIN_TAIL_ORDERS = 5
MIN_BASELINE_TRACKED_PCT = 50      # TQ-1: the store had visit data on at least half its web orders before the day
# TQ-2: the baseline direct share is at most two thirds, the highest share a 1.5x rise can still reach (100%)
MIN_MOVE_POINTS = 30

CUSTOMER_ID = "not-collected"
VISIT_DATA = "visit_data"
DIRECT_SHARE = "direct_share"


@dataclass(frozen=True)
class Tally:
    """``hit`` of ``n`` orders (tracked orders for TQ-1, direct/unknown visits for TQ-2)."""
    n: int = 0
    hit: int = 0

    def __add__(self, other: "Tally") -> "Tally":
        return Tally(self.n + other.n, self.hit + other.hit)

    @property
    def share(self) -> Fraction:
        return Fraction(self.hit, self.n) if self.n else Fraction(0)


@dataclass(frozen=True)
class Candidate:
    """One UTC day the break could have started on, with the tallies either side of it."""
    day: date
    base: Tally
    recent: Tally
    tail: Tally
    tail_from: date
    recent_days: int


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


def _web_judgeable(r: TrackingRecord) -> bool:
    return r.channel == Channel.WEB and r.journey != Journey.NOT_READY


def _web_present(r: TrackingRecord) -> bool:
    return r.channel == Channel.WEB and r.journey == Journey.PRESENT


RULES = (
    Rule(VISIT_DATA, "store-visit-data", "trk_visit_data_break", _web_judgeable,
         lambda r: r.journey == Journey.PRESENT,
         lambda b: b.hit * 100 >= MIN_BASELINE_TRACKED_PCT * b.n, falls=True),
    Rule(DIRECT_SHARE, "store-direct-share", "trk_direct_surge", _web_present,
         lambda r: r.visit_source == VisitSource.DIRECT_UNKNOWN,
         lambda b: b.hit * 3 <= b.n * 2, falls=False),
)


def _unique(records: list[TrackingRecord]) -> list[TrackingRecord]:
    """One record per order: an exact repeat counts once; two different records for one order are refused."""
    by_id: dict[str, TrackingRecord] = {}
    for r in records:
        if by_id.setdefault(r.order_id, r) != r:
            raise ValueError(f"two different tracking records for {r.order_id[:64]}")
    return list(by_id.values())


def _utc_day(t: datetime) -> date:
    return t.astimezone(timezone.utc).date()


def _candidates(records: list[TrackingRecord], as_of: datetime, rule: Rule) -> list[Candidate]:
    """Every UTC day with a counted order, with its baseline (the 28 days before it), the rest of the read from it,
    and the tail (the last 7 days before ``as_of``, never earlier than the day itself). Orders after ``as_of`` are
    not counted."""
    daily: dict[date, Tally] = defaultdict(Tally)
    for r in records:
        if rule.counts(r) and r.placed_at <= as_of:
            daily[_utc_day(r.placed_at)] += Tally(1, int(rule.is_hit(r)))
    days = sorted(daily)
    tail_from = _utc_day(as_of - timedelta(days=TAIL_DAYS))
    out = []
    for d in days:
        base = sum((daily[x] for x in days if d - timedelta(days=BASELINE_DAYS) <= x < d), Tally())
        recent = sum((daily[x] for x in days if x >= d), Tally())
        tail = sum((daily[x] for x in days if x >= max(d, tail_from)), Tally())
        out.append(Candidate(d, base, recent, tail, max(d, tail_from), sum(1 for x in days if x >= d)))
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


def _judged(cands: list[Candidate], rule: Rule) -> list[Candidate]:
    return [c for c in cands if _enough(c) and rule.baseline_ok(c.base)]


def _break_day(cands: list[Candidate], rule: Rule) -> Candidate | None:
    """The judged day with the largest move that meets every threshold (recent AND tail); ties: the earliest."""
    best: Candidate | None = None
    for c in _judged(cands, rule):
        if not (_moved(c.base, c.recent, rule.falls) and _moved(c.base, c.tail, rule.falls)):
            continue
        gap = abs(c.base.share - c.recent.share)
        if best is None or gap > abs(best.base.share - best.recent.share):
            best = c
    return best


def coverage_facts(records: list[TrackingRecord], as_of: datetime) -> dict:
    """What the check could judge in this read, from the same guards the rules use (counts only)."""
    records = _unique(records)
    cands = {rule.key: _candidates(records, as_of, rule) for rule in RULES}
    judged = {rule.key: len(_judged(cands[rule.key], rule)) for rule in RULES}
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
            "reason_not_judged": reason}


def _pct(t: Tally) -> str:
    return str((Decimal(t.hit) * 100 / Decimal(t.n)).quantize(Decimal(1), ROUND_HALF_UP)) if t.n else "0"


def _cause(rule: Rule, c: Candidate) -> str:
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
    return (f"{what} A change like this usually means the store's tracking changed on or about {day} (a theme, "
            f"checkout or consent-banner change, a headless storefront, or links that lose their tags); it can also "
            f"be a real change in where customers come from, and this data cannot tell which. The ad platforms' own "
            f"pixels (Meta, Google, TikTok) are not read, so whether they still record these orders is not shown. "
            f"No dollar figure: the orders were paid; what is lost is the record of which channel brought them.")


METHODOLOGY = {
    VISIT_DATA: (f"Share of online-store orders carrying Shopify's visit data, per UTC day, in the {BASELINE_DAYS} "
                 f"days before a day against that day to the read. Named: the day with the largest drop where the "
                 f"baseline is at least {MIN_BASELINE_TRACKED_PCT}% on {MIN_BASELINE_ORDERS}+ orders and the share "
                 f"since (on {MIN_RECENT_ORDERS}+ orders over {MIN_RECENT_DAYS}+ days) and in the last {TAIL_DAYS} "
                 f"days is at most half of it and {MIN_MOVE_POINTS}+ points lower. Orders Shopify had not finished "
                 f"are not counted. No dollar figure: no money moved."),
    DIRECT_SHARE: (f"Share of direct/unknown visits among online-store orders with Shopify visit data, per UTC day, in "
                   f"the {BASELINE_DAYS} days before a day against that day to the read. Named: the day with the "
                   f"largest rise where the baseline is at most two thirds on {MIN_BASELINE_ORDERS}+ "
                   f"orders and the share since (on {MIN_RECENT_ORDERS}+ orders over {MIN_RECENT_DAYS}+ days) and in "
                   f"the last {TAIL_DAYS} days is at least 1.5x it and {MIN_MOVE_POINTS}+ points higher. No dollar "
                   f"figure: no money moved."),
}


def detect(records: list[TrackingRecord], *, client_id: str, as_of: datetime) -> list[Finding]:
    """At most one finding per rule: the day the store's tracking record broke, if it did. All UNKNOWN."""
    records = _unique(records)
    findings: list[Finding] = []
    for rule in RULES:
        c = _break_day(_candidates(records, as_of, rule), rule)
        if c is None:
            continue
        findings.append(new_finding(
            client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.TRACKING_ATTRIBUTION_BREAK,
            entity_type=EntityType.PLATFORM, entity_id=rule.entity_id, period_label=c.day.isoformat(),
            customer_id=CUSTOMER_ID, cause_certainty=CauseCertainty.UNCERTAIN, cause_description=_cause(rule, c),
            recoverable_value=None, evidence_class=EvidenceClass.UNKNOWN, methodology_id=rule.methodology_id,
            methodology=METHODOLOGY[rule.key]))
    return findings
