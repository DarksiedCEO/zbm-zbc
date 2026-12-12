"""
Agent: Coupon-code leak tracker (Lane L, Dec 8 2026; docs/rr/coupon-leaks.md)

Single job: flag a discount code whose redemptions in one block of days ran far above that code's own earlier
daily rate (a usage-velocity break): the order-data trace of a code that escaped its intended audience, e.g. posted
on a coupon site. Reads only the records it is given; one finding per code per surge episode, its id anchored to the
episode's onset day so the next day's scan updates the same finding instead of adding one. Stateless: the route
reports through agents/coupon_claims.py, which caps every figure by the claims on the evidence ledger (C8).

What it does NOT do, because another agent already does or the data cannot: stacked codes on one order
(discount-misuse-v1), affiliate windows (affiliate-coupon-extension-v1), first-time-customer surges (the connector
reads no customer), usage caps and expiry dates (they live on the discount, behind a scope the connector does not
hold). See the table in docs/rr/coupon-leaks.md section 1.

Evidence: the cause is always UNCERTAIN (a campaign the store sent itself looks the same), and the dollar figure is
ESTIMATED at attributed/low, from amounts Shopify recorded, on sole-code orders only (stacked orders' dollars are
discount-misuse-v1's), with exact integer and Decimal arithmetic, rounded down to the cent.
"""

from __future__ import annotations

import hashlib
import re
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from fractions import Fraction

from zbm_schema import (
    CauseCertainty,
    DecisionConfidence,
    EntityType,
    EvidenceClass,
    Finding,
    LabeledValue,
    LeakCategory,
    ValueClassification,
    compute_finding_id,
    format_money,
    money_context,
    new_finding,
)
from zbm_schema.coupons import CouponLeakRules, CouponUse, code_key
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS, ID_MAX_CHARS, ID_PATTERN

AGENT_ID = "coupon-leaks-v1"
METHODOLOGY_ID = "coupon_velocity_excess"
METHODOLOGY_ID_NO_FIGURE = "coupon_velocity_unpriced"
CENT = Decimal("0.01")
# The longest history read: a store read looks back at most 365 days (store_connector.config.HARD_MAX_LOOKBACK_DAYS),
# plus a margin. Older uses cannot come from a snapshot; they are ignored so a hostile placed_at (year 1) cannot make
# the per-day arrays hundreds of thousands of entries long per code.
MAX_HISTORY_DAYS = 400
_ID_RE = re.compile(ID_PATTERN, re.ASCII)
HASH_PREFIX = "code-sha256-"
HASH_HEX_SHORT = 24
HASH_HEX_LONG = ID_MAX_CHARS - len(HASH_PREFIX)

ASSUMPTION = (
    "Assumption, not an observed breach: the uses above the code's earlier rate came from outside the audience the "
    "code was meant for, and those buyers would otherwise have paid full price. A campaign the store sent itself "
    "produces the same pattern, and order data cannot tell the two apart."
)
METHODOLOGY = (
    "Per code, UTC days: uses in the surge episode (k over L days, from its onset) against the code's own uses "
    "before the onset (b over d days). The discount Shopify recorded for the code on the episode's sole-code orders "
    "times (k*d - b*L)/(k*d), rounded down to the cent, each use counted once; stacked orders count as uses but add "
    "no dollars (discount-misuse-v1 counts them). ESTIMATED: holds only under the assumption stated in the finding."
)
METHODOLOGY_NO_FIGURE = (
    "Per code, UTC days: uses in the surge episode against the code's own daily rate before its onset. No dollar "
    "figure: no use in the episode is the only discount on an order whose discount Shopify recorded exactly, or the "
    "share above the earlier rate rounds to less than a cent."
)


METHODOLOGY_ID_CAPPED = "coupon_velocity_capped"
METHODOLOGY_ID_CLAIMED = "coupon_velocity_claimed"
METHODOLOGY_CAPPED = (
    "Per code, UTC days: uses in the surge episode (k over L days) against the code's uses before the onset (b over "
    "d days). The discount Shopify recorded on the episode's sole-code orders times (k*d - b*L)/(k*d), rounded down "
    "to the cent, then capped by the evidence ledger (C8): at most that recorded discount minus what earlier "
    "findings of this code already claim on any of those days, so no dollar is counted twice. ESTIMATED: holds "
    "only under the assumption stated in the finding."
)
METHODOLOGY_CLAIMED = (
    "Per code, UTC days: uses in the surge episode against the code's own daily rate before its onset. No dollar "
    "figure: the evidence ledger shows the discount recorded on the episode's days already claimed by earlier "
    "findings of this code (C8: no dollar is counted twice)."
)
CAPPED_NOTE = (" Capped: part of the discount recorded on these days is already claimed by an earlier finding of this "
               "code, so only the rest is counted here.")
CLAIMED_TAIL = (" No dollar figure: the discount recorded on these days is already claimed by an earlier finding of "
                "this code, and no dollar is counted twice.")


@dataclass(frozen=True)
class Episode:
    """One contiguous surge episode of one code (docs/rr/coupon-leaks.md section 2). Day indexes count back from
    the as-of day (index 0); ``start`` is the onset day the finding id is anchored to."""

    start: date
    end: date
    surge_uses: int
    baseline_uses: int
    baseline_days: int
    span_days: int
    uses: tuple[CouponUse, ...]

    @property
    def expected(self) -> Fraction:
        """Uses the episode's days would hold at the code's daily rate before the onset."""
        return Fraction(self.baseline_uses * self.span_days, self.baseline_days)


def _digest(key: str) -> str:
    """Hex SHA-256 of a code key (a seam so the collision path can be tested)."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def entity_id_for(key: str) -> str:
    """The finding's entity id for one grouping key (``code_key``), with no lossy step: an ASCII key upper-cased
    (one-to-one, since an ASCII key holds no upper-case letter) when it fits an id, else ``code-sha256-<24 hex>``
    of the key itself. Decided on the key, never on its upper-cased form ('ınvıte'.upper() is plain 'INVITE')."""
    if key.isascii():
        upper = key.upper()
        if len(upper) <= ID_MAX_CHARS and _ID_RE.fullmatch(upper):
            return upper
    return HASH_PREFIX + _digest(key)[:HASH_HEX_SHORT]


def entity_ids_for(keys: frozenset[str]) -> dict[str, str]:
    """{key: entity id} for every key of one request, never two keys on one id. Keys whose short ids collide get
    the longest hash that fits an id; if even those collide, the rank of the key among them is appended."""
    by_id: dict[str, list[str]] = defaultdict(list)
    for key in keys:
        by_id[entity_id_for(key)].append(key)
    out: dict[str, str] = {}
    for eid, members in by_id.items():
        if len(members) == 1:
            out[members[0]] = eid
            continue
        long_ids = {key: HASH_PREFIX + _digest(key)[:HASH_HEX_LONG] for key in members}
        for long_id in set(long_ids.values()):
            same = sorted(k for k, v in long_ids.items() if v == long_id)
            for rank, key in enumerate(same):
                out[key] = long_id if len(same) == 1 else f"{long_id[:ID_MAX_CHARS - 4]}-{rank:03d}"
    return out


def _dedupe(uses: list[CouponUse]) -> list[CouponUse]:
    """One record per (order, code key).

    - An exact repeat is dropped.
    - Two different records for one order and one exact code text are refused (ValueError -> 422 through the
      route): they cannot both be what the store recorded.
    - Rows of one order whose code text differs only in case (one order carrying the code twice) count as ONE use;
      their times must agree (else refused), and the recorded amount is kept only when every row carries the same
      one, so an ambiguous order never adds dollars. The display text is the smallest spelling."""
    rows: dict[tuple[str, str], dict[str, CouponUse]] = defaultdict(dict)
    for u in uses:
        by_text = rows[(u.order_id, code_key(u.code))]
        prior = by_text.get(u.code)
        if prior is None:
            by_text[u.code] = u
        elif prior != u:
            raise ValueError(f"two different records for order {u.order_id[:64]} and one discount code")
    out: list[CouponUse] = []
    for by_text in rows.values():
        variants = [by_text[t] for t in sorted(by_text)]
        first = variants[0]
        if len(variants) == 1:
            out.append(first)
            continue
        if any(v.placed_at != first.placed_at for v in variants):
            raise ValueError(f"two different order times for order {first.order_id[:64]} and one discount code")
        amounts = {v.sole_code_discount_usd for v in variants}
        amount = first.sole_code_discount_usd if len(amounts) == 1 else None
        out.append(first.model_copy(update={"sole_code_discount_usd": amount}))
    return out


def _breaking_starts(counts: list[int], suffix: list[int], rules: CouponLeakRules) -> list[int]:
    """Start indexes (block = days s..s+W-1) of every breaking block, oldest block first."""
    oldest = len(counts) - 1
    w = rules.surge_window_days
    starts: list[int] = []
    for s in range(0, oldest + 1):
        baseline_days = oldest - (s + w) + 1
        if baseline_days < rules.min_baseline_days:
            break
        k = suffix[s] - suffix[s + w]
        b = suffix[s + w]
        if b < rules.min_baseline_uses or k < rules.min_surge_uses:
            continue
        if k * baseline_days < rules.min_rate_multiple * b * w:
            continue
        starts.append(s)
    return sorted(starts, reverse=True)


def _runs(starts: list[int], window: int) -> list[tuple[int, int]]:
    """Breaking block starts (oldest first) -> (oldest start, newest start) per episode. Two breaking blocks are one
    episode when the newer one starts at most ``window`` days after the older one; an episode ends once a full
    window of consecutive block starts passes with no breaking block."""
    runs: list[tuple[int, int]] = []
    for s in starts:
        if runs and runs[-1][1] - s <= window:
            runs[-1] = (runs[-1][0], s)
        else:
            runs.append((s, s))
    return runs


def _hot(n: int, ref_uses: int, ref_days: int, rules: CouponLeakRules, slack: int = 1) -> bool:
    """A day of ``n`` uses runs at surge pace: at least min_rate_multiple / ``slack`` times the reference daily rate
    and at least min_surge_uses / surge_window_days uses (a lone use in a sparse history is never a surge day).
    ``slack`` 2 is the looser test for a day this read cannot judge: its own reference is not in the read, so a
    day that may have been hot against it counts."""
    return (n * ref_days * slack >= rules.min_rate_multiple * ref_uses
            and n * rules.surge_window_days >= rules.min_surge_uses)


def _silenced(counts: list[int], ref_uses: int, ref_days: int, onset: int, reach: int, rules: CouponLeakRules) -> bool:
    """The LL11-F5 guard: one of the ``surge_window_days`` days just before ``onset`` lies older than every judged
    block's reach and may itself be hot (``_hot`` with slack 2 against this episode's reference): the surge may
    have begun before this read can judge it."""
    oldest = len(counts) - 1
    w = rules.surge_window_days
    if any(_hot(counts[j], ref_uses, ref_days, rules, slack=2)
           for j in range(max(onset, reach) + 1, min(oldest, onset + w) + 1)):
        return True
    return False


@dataclass(frozen=True)
class _Run:
    """One run of breaking blocks in one read: oldest and newest block start, onset and end day indexes, and
    whether the LL11-F5 guard keeps it out of the findings."""

    first: int
    last: int
    onset: int
    end: int
    silenced: bool


def _decompose(counts: list[int], rules: CouponLeakRules) -> tuple[list[_Run], int, list[int]]:
    """Every run of breaking blocks of one code's per-day counts (index 0 = the as-of day, the last index = the
    day of the read's first use), oldest first, with the judged reach and the suffix sums. The one decomposition
    used both for the findings and for every read the certification replays (``_certified``)."""
    oldest = len(counts) - 1
    w = rules.surge_window_days
    suffix = [0] * (oldest + 2)
    for i in range(oldest, -1, -1):
        suffix[i] = suffix[i + 1] + counts[i]
    judged = [s for s in range(oldest + 1) if oldest - (s + w) + 1 >= rules.min_baseline_days
              and suffix[s + w] >= rules.min_baseline_uses]
    reach = (max(judged) + w - 1) if judged else -1          # the oldest day any judged block covers
    out: list[_Run] = []
    for first, last in _runs(_breaking_starts(counts, suffix, rules), w):
        ref_days = oldest - (first + w) + 1
        ref_uses = suffix[first + w]
        hot = [i for i in range(last, first + w) if _hot(counts[i], ref_uses, ref_days, rules)]
        onset = max(i for i in hot if i >= first)
        end = max(0, min(min(hot), onset - w + 1))
        out.append(_Run(first=first, last=last, onset=onset, end=end,
                        silenced=_silenced(counts, ref_uses, ref_days, onset, reach, rules)))
    return out, reach, suffix


@dataclass(frozen=True)
class _Replay:
    """What one read of a code reports, or could report once newer days arrive (day indexes; the as-of day is 0):
    ``spans`` (onset, end) of every unsilenced run, by onset, and ``onsets`` theirs; ``longest`` the largest
    onset - end among them;
    ``grows`` the onset of the newest run if newer days could extend it down to the as-of day; ``opens`` the onsets
    of runs newer days could open."""

    spans: tuple[tuple[int, int], ...]
    onsets: tuple[int, ...]
    longest: int
    grows: int | None
    opens: tuple[int, ...]


def _replay(counts: list[int], rules: CouponLeakRules) -> _Replay:
    """The read with these counts, as ``_conflicts`` needs it.

    Reported now: every unsilenced run. Could report later (newer data only touches blocks that hold the partial
    as-of day or later days): the newest run, if such a block could chain to it, may grow its span down to the as-of
    day; a new run started by such a block has its onset at the oldest day of that block that is hot already, or
    at the as-of day (its count can still grow), and spans from there onward, unless the LL11-F5 guard would keep
    it out, judged with the reach the later read would have (it also judges those newer blocks)."""
    runs, reach, suffix = _decompose(counts, rules)
    oldest = len(counts) - 1
    w = rules.surge_window_days
    spans = tuple(sorted((r.onset, r.end) for r in runs if not r.silenced))
    pending = []                                              # blocks newer data can still change, if judged
    for s in range(1 - w, 1):
        ref_days = oldest - (s + w) + 1
        if ref_days < rules.min_baseline_days:
            continue                                          # not judged: it can never break
        ref_uses = suffix[s + w]
        if ref_uses < rules.min_baseline_uses:
            continue
        pending.append((s, ref_uses, ref_days))
    # Whether a block is judged depends only on older days, so a later read holding these blocks judges them, and
    # its reach covers their oldest days (this matters only when this read judges no block: else reach is older).
    reach = max([reach] + [s + w - 1 for s, _u, _d in pending])
    grows: int | None = None
    opens: list[int] = []
    for s, ref_uses, ref_days in pending:
        if runs and runs[-1].last - s <= w:                   # it would chain to the newest run
            if not runs[-1].silenced:
                grows = runs[-1].onset
            continue
        onset = max(i for i in range(0, s + w) if i == 0 or _hot(counts[i], ref_uses, ref_days, rules))
        if not _silenced(counts, ref_uses, ref_days, onset, reach, rules):
            opens.append(onset)
    return _Replay(spans=spans, onsets=tuple(o for o, _e in spans), longest=max((o - e for o, e in spans), default=0),
                   grows=grows, opens=tuple(opens))


def _conflicts(read: _Replay, onset_a: int, end_a: int) -> bool:
    """True when ``read`` reports, or could report once newer days arrive, an episode with an onset other than
    ``onset_a`` over any day of ``end_a``..``onset_a``. A grown newest run or a newly opened one reaches the as-of
    day, so it overlaps when its onset is not newer than ``end_a``."""
    for onset, end in read.spans[bisect_left(read.onsets, end_a):]:
        if onset > onset_a + read.longest:
            break                                             # every later span ends before onset_a's days
        if onset != onset_a and end <= onset_a:
            return True
    if read.grows is not None and read.grows != onset_a and read.grows >= end_a:
        return True
    return any(o != onset_a and o >= end_a for o in read.opens)


def _certified(per_day: dict[int, list[CouponUse]], counts: list[int], episodes: list[tuple[int, int]],
               rules: CouponLeakRules) -> set[tuple[int, int]]:
    """One id per surge across reads (C8): the (onset, end) episodes of this read that may be reported.

    Any other read of this code that shares a day with an episode starts at or after this read's start (this read
    holds all its data for those days, so this read replays it here) or before it (then that read holds this one's
    data and makes this same check). A read is the code's uses from one time on: every time-ordered suffix of this
    read's uses, so a read that starts part-way through a day is covered. An episode is reported only when no such
    read reports, or could report once newer days arrive, a different onset over any of its days; otherwise the
    finding goes away. Each replayed read is computed once and checked against every episode still open."""
    timeline = sorted((u.placed_at, i) for i, day in per_day.items() for u in day)
    last_of_day = {i: n for n, (_when, i) in enumerate(timeline)}      # later times never sit on older days
    # A read whose first use is on day index f can report, or open later, only runs with onsets up to
    # f - min_baseline_days (each needs a judged block, min_baseline_days after its first use, holding its onset), so
    # it touches end..onset only when f >= end + min_baseline_days.
    floor = {ep: rules.min_baseline_days + ep[1] for ep in episodes}
    open_eps = set(episodes)
    for n, (when, day) in enumerate(timeline):
        if n and when == timeline[n - 1][0]:
            continue                                          # the same read as the previous cut
        live = [ep for ep in open_eps if day >= floor[ep]]
        if not live:
            break                                             # first-use days only get newer from here
        cut = counts[:day + 1]
        cut[day] = last_of_day[day] - n + 1                   # that day's uses from this time on
        read = _replay(cut, rules)
        for ep in live:
            if _conflicts(read, *ep):
                open_eps.discard(ep)                          # another read may give these days another id
    return {ep for ep in episodes if ep in open_eps}


def _episodes(per_day: dict[int, list[CouponUse]], as_of_day: date, rules: CouponLeakRules) -> list[Episode]:
    """Every surge episode of one code, oldest first.

    The onset is the oldest "hot" day of the episode's oldest breaking block: a day whose own count is at least
    ``min_rate_multiple`` times the daily rate before that block, at surge pace (``_hot``; one exists: the block
    averages that much). The episode runs from the onset to the later of the onset's full window and its last hot
    day, capped at the as-of day. Every block and rate it reads lies wholly before the newest block, so onset (and
    the finding id) does not move on the next day's scan while the surge goes on; only the figure grows with it.

    The read's start (LL11-F5): a block start is judged only with min_baseline_days and min_baseline_uses before
    the block. If one of the ``surge_window_days`` days just before the onset lies older than every judged block's
    reach and may itself be hot (``_silenced``), the episode is not reported.

    One id per surge across reads (C8, ``_certified``): an episode is reported only when no read of this code that
    starts at or after this read's start reports, or could report once newer days arrive, a different onset over
    any of its days."""
    oldest = max(per_day)
    counts = [len(per_day.get(i, ())) for i in range(oldest + 1)]
    runs, _reach, suffix = _decompose(counts, rules)
    reported = [(r.onset, r.end) for r in runs if not r.silenced]
    certified = _certified(per_day, counts, reported, rules) if reported else set()
    out: list[Episode] = []
    for r in runs:
        if r.silenced:
            continue                                          # the onset may be older than this read can judge
        if (r.onset, r.end) not in certified:
            continue                                          # another read may give these days another id
        onset, end = r.onset, r.end
        uses = tuple(u for i in range(end, onset + 1) for u in sorted(per_day.get(i, ()), key=lambda u: u.order_id))
        out.append(Episode(start=as_of_day - timedelta(days=onset), end=as_of_day - timedelta(days=end),
                           surge_uses=len(uses), baseline_uses=suffix[onset + 1], baseline_days=oldest - onset,
                           span_days=onset - end + 1, uses=uses))
    return out


def recorded_cents(ep: Episode) -> int:
    """Integer cents Shopify recorded on the episode's sole-code uses (each use once): the dollars on its days."""
    with money_context():
        return sum(int(u.sole_code_discount_usd.scaleb(2)) for u in ep.uses if u.sole_code_discount_usd is not None)


def _figure(ep: Episode) -> tuple[Decimal | None, int]:
    """(the ESTIMATED amount or None, how many episode uses carried an exact sole-code amount).

    Exact: recorded cents (integers) times the share above the earlier rate as a Fraction, floored to whole cents,
    so the figure never rounds up past what the arithmetic gives. Each use is counted once (never summed across
    days or blocks)."""
    with_amount = sum(1 for u in ep.uses if u.sole_code_discount_usd is not None)
    k, d = ep.surge_uses, ep.baseline_days
    share = Fraction(k * d - ep.baseline_uses * ep.span_days, k * d)
    cents = (recorded_cents(ep) * share.numerator) // share.denominator
    if cents <= 0:
        return None, with_amount
    with money_context():
        return Decimal(cents).scaleb(-2).quantize(CENT, rounding=ROUND_DOWN), with_amount


def _rate_text(value: Fraction) -> str:
    """A non-negative fraction as text with one decimal (display only; no figure is derived from it)."""
    with money_context():
        return str((Decimal(value.numerator) / Decimal(value.denominator)).quantize(Decimal("0.1")))


def _days(n: int) -> str:
    """'1 day' / 'n days'."""
    return f"{n} day" if n == 1 else f"{n} days"


def _cause(display: str, entity_id: str, ep: Episode, amount: Decimal | None, with_amount: int,
           capped: str | None = None) -> str:
    """The client-facing reason. A '$' appears only in the claimed figure (hallucination_check). ``capped``: None
    (the detector's own figure), "capped" (a smaller figure after the ledger cap) or "claimed" (nothing left)."""
    name = f"Code {display}" if "$" not in display else f"Code {entity_id} (its text contains a dollar sign)"
    expected = ep.expected
    ratio = _rate_text(Fraction(ep.surge_uses) / expected) if expected else "no earlier rate"
    head = (f"{name} was redeemed {ep.surge_uses} times in the {_days(ep.span_days)} {ep.start.isoformat()} to "
            f"{ep.end.isoformat()}, against {ep.baseline_uses} times in the {ep.baseline_days} days before; at that "
            f"earlier rate about {_rate_text(expected)} uses were expected ({ratio}x). "
            "A code shared beyond its intended audience (a coupon site, say) looks like this.")
    if capped == "claimed":
        tail = CLAIMED_TAIL
    elif amount is None:
        tail = " No dollar figure: the surge's uses carry no exact sole-code discount amount to estimate from."
    else:
        tail = (f" Estimated discount given on the uses above the earlier rate: ${format_money(amount)} "
                f"({with_amount} of the {ep.surge_uses} uses were the order's only discount with an exact recorded "
                f"amount).{CAPPED_NOTE if capped == 'capped' else ''} {ASSUMPTION}")
    text = head + tail
    if len(text) > CAUSE_DESCRIPTION_MAX_CHARS:
        text = (f"Code {entity_id} was redeemed {ep.surge_uses} times in {_days(ep.span_days)} from "
                f"{ep.start.isoformat()} to {ep.end.isoformat()}, against {ep.baseline_uses} in the "
                f"{ep.baseline_days} days before." + tail) if capped else \
               (f"Code {entity_id} was redeemed {ep.surge_uses} times in {_days(ep.span_days)} from "
                f"{ep.start.isoformat()}, against {ep.baseline_uses} in the {ep.baseline_days} days before." + tail)
    return text


def _finding(client_id: str, entity_id: str, display: str, ep: Episode) -> Finding:
    """One finding for one surge episode of one code; ``period_label`` is the episode's onset day."""
    amount, with_amount = _figure(ep)
    common = {
        "client_id": client_id, "agent_id": AGENT_ID, "leak_category": LeakCategory.COUPON_LEAK,
        "entity_type": EntityType.DISCOUNT_CODE, "entity_id": entity_id, "period_label": ep.start.isoformat(),
        "customer_id": "not-collected", "cause_certainty": CauseCertainty.UNCERTAIN,
        "cause_description": _cause(display, entity_id, ep, amount, with_amount),
    }
    if amount is None:
        return new_finding(**common, recoverable_value=None, evidence_class=EvidenceClass.UNKNOWN,
                           methodology_id=METHODOLOGY_ID_NO_FIGURE, methodology=METHODOLOGY_NO_FIGURE)
    value = LabeledValue(amount_usd=amount, classification=ValueClassification.ATTRIBUTED,
                         confidence=DecisionConfidence.LOW)
    return new_finding(**common, recoverable_value=value, evidence_class=EvidenceClass.ESTIMATED,
                       methodology_id=METHODOLOGY_ID, methodology=METHODOLOGY)


def capped_finding(client_id: str, entity_id: str, display: str, ep: Episode, cents: int) -> Finding:
    """The finding for ``ep`` with its figure lowered to ``cents`` by the claim book's ledger cap
    (agents/coupon_claims.py). ``cents`` must be below the detector's own figure (else use ``_finding``); 0 gives a
    finding with no dollar figure. Same id, same period: only the figure, the reason and the methodology change."""
    amount, with_amount = _figure(ep)
    if amount is None or type(cents) is not int or not 0 <= cents < int(amount.scaleb(2)):
        raise ValueError("a capped figure must be a whole number of cents below the detector's figure")
    common = {
        "client_id": client_id, "agent_id": AGENT_ID, "leak_category": LeakCategory.COUPON_LEAK,
        "entity_type": EntityType.DISCOUNT_CODE, "entity_id": entity_id, "period_label": ep.start.isoformat(),
        "customer_id": "not-collected", "cause_certainty": CauseCertainty.UNCERTAIN,
    }
    if cents == 0:
        return new_finding(**common, cause_description=_cause(display, entity_id, ep, None, with_amount, "claimed"),
                           recoverable_value=None, evidence_class=EvidenceClass.UNKNOWN,
                           methodology_id=METHODOLOGY_ID_CLAIMED, methodology=METHODOLOGY_CLAIMED)
    with money_context():
        capped = Decimal(cents).scaleb(-2).quantize(CENT, rounding=ROUND_DOWN)
    value = LabeledValue(amount_usd=capped, classification=ValueClassification.ATTRIBUTED,
                         confidence=DecisionConfidence.LOW)
    return new_finding(**common, cause_description=_cause(display, entity_id, ep, capped, with_amount, "capped"),
                       recoverable_value=value, evidence_class=EvidenceClass.ESTIMATED,
                       methodology_id=METHODOLOGY_ID_CAPPED, methodology=METHODOLOGY_CAPPED)


def new_finding_id(client_id: str, entity_id: str, ep: Episode) -> str:
    """The id ``_finding`` gives ``ep`` (the claim book records it before the finding is built)."""
    return compute_finding_id(client_id, AGENT_ID, EntityType.DISCOUNT_CODE.value, entity_id, ep.start.isoformat())


def figure_cents(ep: Episode) -> int:
    """The detector's own figure for ``ep`` in whole cents (0 when it has none)."""
    amount, _n = _figure(ep)
    return int(amount.scaleb(2)) if amount is not None else 0


def episodes(uses: list[CouponUse], *, as_of: datetime, rules: CouponLeakRules | None = None,
             request_keys: frozenset[str] | None = None) -> list[tuple[str, str, str, Episode]]:
    """(code key, entity id, display text, episode) for every surge episode of every code that broke its own
    earlier rate, in code-key order, then onset order: what ``detect`` turns into findings, and what the claim book
    (agents/coupon_claims.py) caps against the evidence ledger before anything is reported."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must carry a UTC offset")
    rules = rules or CouponLeakRules()
    as_of_day = as_of.astimezone(timezone.utc).date()
    by_code: dict[str, dict[int, list[CouponUse]]] = defaultdict(lambda: defaultdict(list))
    spellings: dict[str, set[str]] = defaultdict(set)
    for u in _dedupe(uses):
        if u.placed_at > as_of:
            continue
        key = code_key(u.code)
        if not key:
            continue
        day_index = (as_of_day - u.placed_at.astimezone(timezone.utc).date()).days
        if day_index > MAX_HISTORY_DAYS:
            continue
        by_code[key][day_index].append(u)
        spellings[key].add(u.code.strip())
    ids = entity_ids_for(frozenset(by_code) | frozenset(k for k in (request_keys or ()) if k))
    out: list[tuple[str, str, str, Episode]] = []
    for key in sorted(by_code):
        for ep in _episodes(by_code[key], as_of_day, rules):
            out.append((key, ids[key], min(spellings[key]), ep))
    return out


def detect(uses: list[CouponUse], *, client_id: str, as_of: datetime, rules: CouponLeakRules | None = None,
           request_keys: frozenset[str] | None = None) -> list[Finding]:
    """Findings for every surge episode of every code that broke its own earlier rate, in code-key order, then
    onset order. ``as_of`` must be aware (the store read's time); uses after it are ignored. ``request_keys``: every
    code key of the whole request when the caller passes one code's records at a time (the route), so entity ids
    are kept distinct across codes; default: the keys of ``uses``.

    Stateless: it does not know what earlier reads claimed, so its figures alone are NOT safe to report across
    reads (C8). The route reports through ``coupon_claims.ClaimBook``, which caps them by the evidence ledger."""
    return [_finding(client_id, eid, display, ep)
            for _key, eid, display, ep in episodes(uses, as_of=as_of, rules=rules, request_keys=request_keys)]
