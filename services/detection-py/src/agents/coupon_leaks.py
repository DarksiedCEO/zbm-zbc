"""
Agent: Coupon-code leak tracker (Lane L, Dec 8 2026; docs/rr/coupon-leaks.md)

Single job: flag a discount code whose redemptions in one block of days ran far above that code's own earlier
daily rate (a usage-velocity break): the order-data trace of a code that escaped its intended audience, e.g. posted
on a coupon site. Read-only; one finding per code per scan.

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

ASSUMPTION = (
    "Assumption, not an observed breach: the uses above the code's earlier rate came from outside the audience the "
    "code was meant for, and those buyers would otherwise have paid full price. A campaign the store sent itself "
    "produces the same pattern, and order data cannot tell the two apart."
)
METHODOLOGY = (
    "Per code, UTC days: uses in the flagged block (k) against the code's own earlier uses (b over d days). The "
    "discount Shopify recorded for the code on the block's sole-code orders times (k*d - b*W)/(k*d), rounded down "
    "to the cent; stacked orders count as uses but add no dollars (discount-misuse-v1 counts them). ESTIMATED: holds "
    "only under the assumption stated in the finding."
)
METHODOLOGY_NO_FIGURE = (
    "Per code, UTC days: uses in the flagged block against the code's own earlier daily rate. No dollar figure: no "
    "use in the block is the only discount on an order whose discount Shopify recorded exactly, or the share above "
    "the earlier rate rounds to less than a cent."
)


@dataclass(frozen=True)
class Break:
    """The breaking block chosen for one code. Days count back from the as-of day (index 0)."""

    start: date
    end: date
    surge_uses: int
    baseline_uses: int
    baseline_days: int
    window_days: int
    block: tuple[CouponUse, ...]

    @property
    def expected(self) -> Fraction:
        """Uses the block would hold at the code's earlier daily rate."""
        return Fraction(self.baseline_uses * self.window_days, self.baseline_days)


def entity_id_for(key: str) -> str:
    """The finding's entity id: the code upper-cased when it is plain ASCII that fits an id, else a stable hash."""
    upper = key.upper()
    if upper.isascii() and len(upper) <= ID_MAX_CHARS and _ID_RE.fullmatch(upper):
        return upper
    return "code-sha256-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _dedupe(uses: list[CouponUse]) -> list[CouponUse]:
    """One record per (order, code key). An exact repeat is dropped; two different records for one pair are refused
    (ValueError -> 422 through the route): they cannot both be what the store recorded."""
    seen: dict[tuple[str, str], CouponUse] = {}
    for u in uses:
        pair = (u.order_id, code_key(u.code))
        prior = seen.get(pair)
        if prior is None:
            seen[pair] = u
        elif prior != u:
            raise ValueError(f"two different records for order {u.order_id[:64]} and one discount code")
    return list(seen.values())


def _best_break(per_day: dict[int, list[CouponUse]], as_of_day: date, rules: CouponLeakRules) -> Break | None:
    """The breaking block with the most uses above its expected count (ties: the most recent), or None."""
    oldest = max(per_day)
    w = rules.surge_window_days
    counts = [len(per_day.get(i, ())) for i in range(oldest + 1)]
    suffix = [0] * (oldest + 2)
    for i in range(oldest, -1, -1):
        suffix[i] = suffix[i + 1] + counts[i]
    best: tuple[Fraction, int] | None = None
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
        excess = Fraction(k * baseline_days - b * w, baseline_days)
        if best is None or excess > best[0]:
            best = (excess, s)
    if best is None:
        return None
    s = best[1]
    block = tuple(u for i in range(s, s + w) for u in sorted(per_day.get(i, ()), key=lambda u: u.order_id))
    return Break(start=as_of_day - timedelta(days=s + w - 1), end=as_of_day - timedelta(days=s),
                 surge_uses=len(block), baseline_uses=sum(counts[s + w:]), baseline_days=oldest - (s + w) + 1,
                 window_days=w, block=block)


def _figure(brk: Break) -> tuple[Decimal | None, int]:
    """(the ESTIMATED amount or None, how many block uses carried an exact sole-code amount).

    Exact: recorded cents (integers) times the share above the earlier rate as a Fraction, floored to whole cents,
    so the figure never rounds up past what the arithmetic gives."""
    amounts = [u.sole_code_discount_usd for u in brk.block if u.sole_code_discount_usd is not None]
    with money_context():
        recorded_cents = sum(int(a.scaleb(2)) for a in amounts)
    k, d = brk.surge_uses, brk.baseline_days
    share = Fraction(k * d - brk.baseline_uses * brk.window_days, k * d)
    cents = (recorded_cents * share.numerator) // share.denominator
    if cents <= 0:
        return None, len(amounts)
    with money_context():
        return Decimal(cents).scaleb(-2).quantize(CENT, rounding=ROUND_DOWN), len(amounts)


def _rate_text(value: Fraction) -> str:
    """A non-negative fraction as text with one decimal (display only; no figure is derived from it)."""
    with money_context():
        return str((Decimal(value.numerator) / Decimal(value.denominator)).quantize(Decimal("0.1")))


def _cause(display: str, entity_id: str, brk: Break, amount: Decimal | None, with_amount: int) -> str:
    """The client-facing reason. A '$' appears only in the claimed figure (hallucination_check)."""
    name = f"Code {display}" if "$" not in display else f"Code {entity_id} (its text contains a dollar sign)"
    expected = brk.expected
    ratio = _rate_text(Fraction(brk.surge_uses) / expected) if expected else "no earlier rate"
    head = (f"{name} was redeemed {brk.surge_uses} times in the {brk.window_days} days {brk.start.isoformat()} to "
            f"{brk.end.isoformat()}, against {brk.baseline_uses} times in the {brk.baseline_days} days before; at that "
            f"earlier rate about {_rate_text(expected)} uses were expected ({ratio}x). "
            "A code shared beyond its intended audience (a coupon site, say) looks like this.")
    if amount is None:
        tail = " No dollar figure: the block's uses carry no exact sole-code discount amount to estimate from."
    else:
        tail = (f" Estimated discount given on the uses above the earlier rate: ${format_money(amount)} "
                f"({with_amount} of the {brk.surge_uses} uses were the order's only discount with an exact recorded "
                f"amount). {ASSUMPTION}")
    text = head + tail
    if len(text) > CAUSE_DESCRIPTION_MAX_CHARS:
        text = (f"Code {entity_id} was redeemed {brk.surge_uses} times in {brk.window_days} days from "
                f"{brk.start.isoformat()}, against {brk.baseline_uses} in the {brk.baseline_days} days before." + tail)
    return text


def _finding(client_id: str, key: str, display: str, brk: Break) -> Finding:
    """One finding for one code's breaking block."""
    entity_id = entity_id_for(key)
    amount, with_amount = _figure(brk)
    common = {
        "client_id": client_id, "agent_id": AGENT_ID, "leak_category": LeakCategory.COUPON_LEAK,
        "entity_type": EntityType.DISCOUNT_CODE, "entity_id": entity_id, "period_label": brk.start.isoformat(),
        "customer_id": "not-collected", "cause_certainty": CauseCertainty.UNCERTAIN,
        "cause_description": _cause(display, entity_id, brk, amount, with_amount),
    }
    if amount is None:
        return new_finding(**common, recoverable_value=None, evidence_class=EvidenceClass.UNKNOWN,
                           methodology_id=METHODOLOGY_ID_NO_FIGURE, methodology=METHODOLOGY_NO_FIGURE)
    value = LabeledValue(amount_usd=amount, classification=ValueClassification.ATTRIBUTED,
                         confidence=DecisionConfidence.LOW)
    return new_finding(**common, recoverable_value=value, evidence_class=EvidenceClass.ESTIMATED,
                       methodology_id=METHODOLOGY_ID, methodology=METHODOLOGY)


def detect(uses: list[CouponUse], *, client_id: str, as_of: datetime,
           rules: CouponLeakRules | None = None) -> list[Finding]:
    """Findings for every code whose use broke its own earlier rate, in code-key order. ``as_of`` must be aware
    (the store read's time); uses after it are ignored."""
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
    findings: list[Finding] = []
    for key in sorted(by_code):
        brk = _best_break(by_code[key], as_of_day, rules)
        if brk is not None:
            findings.append(_finding(client_id, key, min(spellings[key]), brk))
    return findings
