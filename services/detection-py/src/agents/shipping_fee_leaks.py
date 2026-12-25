"""
Agent: Shipping-margin and FX leaks (Lane N, Dec 9 2026). Rules and reasons: docs/rr/shipping-and-fee-leaks.md.

Single job: from the shipping-fee records a store snapshot carries (``zbm_schema.shipping_fee``) and the client's own
rules, flag orders that leaked shipping or currency-conversion money. Read-only and deterministic: the same records
and rules always give the same findings. Three rules, each figure in one evidence class, never added across classes:

  SF-2 ``free_ship_threshold`` (OBSERVED, ESTIMATED or UNKNOWN) free shipping earned just over the client's
       threshold, then units refunded so the kept items are certainly below it; only when the pattern repeats.
  SF-1 ``ship_below_floor`` (ESTIMATED) a listed paid shipping rate priced below the client's floor before any
       shipping discount. Figure: floor minus pre-discount price, per line.
  SF-4 ``fx_below_reference`` (ESTIMATED) a foreign-currency order whose recorded USD total is below the presentment
       total at the client's reference rate for that day, by at least the set dollars and share.

SF-3 (gateway fee share) is PROPOSED, not built: transaction fees are not read. One finding per order: the first of
SF-2, SF-1, SF-4 that has a figure (else the first that matched); the others that matched are named in the text
without their figures. Money is Decimal under the
money context, cent-quantized half-up once at the end of each figure.

Money that moved (Andre's rule: a dollar figure never exceeds money that actually moved; lower the class when in
doubt). One rule for every check: money kept = max(0, shop total - refunded). An order that kept nothing (refunded in
full) gives no finding; every figure is capped at the money kept, and a figure the cap lowered is never OBSERVED.
A rule's minimums are checked on the capped figure (cap first, then minimums), so no reported figure falls below
the client's own minimum.
``PARTIALLY_PAID`` orders are not scored: the amount received is not read (``not_checked``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from decimal import Decimal

from zbm_schema import (
    MAX_MONEY,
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
    quantize_money,
)
from zbm_schema.money_moved import no_figure_reason
from zbm_schema.shipping_fee import CAPTURED, ShipFeeOrderRecord, ShippingFeeRules

AGENT_ID = "shipping-fee-leaks-v1"
METHOD_FLOOR = "ship_below_floor"
METHOD_THRESHOLD = "free_ship_threshold"
METHOD_FX = "fx_below_reference"
ZERO = Decimal("0.00")
RULE_NAMES = {METHOD_FLOOR: "the shipping-floor rule", METHOD_THRESHOLD: "the free-shipping-threshold rule",
              METHOD_FX: "the currency-conversion rule"}

METHODOLOGY_FLOOR = (
    "Each shipping line whose rate code is on the client's list of paid rates, priced before any shipping discount "
    "(Shopify originalPriceSet) below that code's floor. Figure: the sum of floor minus that price over those lines, "
    "exact Decimal. ESTIMATED: the floor is the client's stated price; assumes the customer would have paid it."
)
METHODOLOGY_THRESHOLD = (
    "Paid, uncancelled, unedited USD order with free shipping whose checkout subtotal (items less Shopify's recorded "
    "line discounts) was at or just over the client's free-shipping threshold, then had units refunded so the kept "
    "items at full price (an upper bound) are below it; flagged only when at least the set number of orders do this. "
    "Figure: the waived shipping read off the order, or the client's standard rate, or none."
)
METHODOLOGY_FX = (
    "Foreign-currency order: its presentment total x the client's reference rate (USD per unit) for that UTC day, "
    "rounded to cents, minus the USD total Shopify recorded. Flagged above the set dollars and share. "
    "ESTIMATED: the reference rate is not a store record and the settled USD amount is not read."
)
FX_ASSUMPTION = ("Assumption: the store's settlement follows the order's recorded USD total; the amount actually "
                 "settled after conversion fees is not read, and a market priced by hand on purpose is a pricing "
                 "choice.")


@dataclass(frozen=True)
class _Hit:
    """One rule's match on one order: the finding it would give."""

    method: str
    finding: Finding


def _unique(records: list[ShipFeeOrderRecord]) -> list[ShipFeeOrderRecord]:
    """One record per order id, sorted; an exact repeat is dropped, two different records under one id are refused."""
    by_id: dict[str, ShipFeeOrderRecord] = {}
    for r in records:
        prior = by_id.get(r.order_id)
        if prior is None:
            by_id[r.order_id] = r
        elif prior != r:
            raise ValueError(f"two different shipping-fee records share order_id {r.order_id[:64]}")
    return [by_id[k] for k in sorted(by_id)]


# Statuses the rules score: money taken, and a state in which a figure is allowed (zbm_schema/money_moved.py, the one
# owner of that rule). PARTIALLY_PAID is captured and not allowed: counted at translation as ``not_checked``.
SCORED = frozenset(s for s in CAPTURED if no_figure_reason(s.value, refund_bounded=True) is None)


def money_kept(r: ShipFeeOrderRecord) -> Decimal:
    """The money the order kept: shop total less everything refunded, never below zero. Every figure is capped by it."""
    with money_context():
        return max(ZERO, r.total_shop_usd - r.refunded_usd)


def _eligible(r: ShipFeeOrderRecord) -> bool:
    """Scored status, not cancelled, and some money kept (an order refunded in full moved no money: no figure)."""
    return r.financial_status in SCORED and not r.cancelled and r.refunded_usd < r.total_shop_usd   # money kept > 0


@dataclass(frozen=True)
class _Capped:
    """A figure after the money-kept cap: the amount, and the sentence saying so when the cap lowered it."""

    amount: Decimal
    capped: bool
    note: str


def _cap(amount: Decimal, r: ShipFeeOrderRecord) -> _Capped:
    """``amount`` capped at the money the order kept (both already cent-exact)."""
    kept = money_kept(r)
    if amount <= kept:
        return _Capped(amount, False, "")
    note = (f" Capped at ${format_money(kept)}, the money this order kept (shop total "
            f"${format_money(r.total_shop_usd)} less ${format_money(r.refunded_usd)} refunded); the uncapped figure "
            f"was ${format_money(amount)}.")
    return _Capped(kept, True, note)


def _finding(r: ShipFeeOrderRecord, client_id: str, method: str, cause: str, evidence: EvidenceClass,
             value: LabeledValue | None, certainty: CauseCertainty, methodology: str) -> Finding:
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.SHIPPING_FEE_LEAK,
        entity_type=EntityType.ORDER, entity_id=r.order_id, customer_id="not-collected",
        cause_certainty=certainty, cause_description=cause, recoverable_value=value, evidence_class=evidence,
        methodology_id=method, methodology=methodology)


# ---- SF-1: a listed paid rate priced below its floor ------------------------------------------------------------

def _floor_hit(r: ShipFeeOrderRecord, client_id: str, rules: ShippingFeeRules) -> _Hit | None:
    if not (rules.paid_rate_floors and _eligible(r) and r.shipping_complete):
        return None
    floors = {f.code: f.floor_usd for f in rules.paid_rate_floors}
    parts: list[str] = []
    with money_context():
        short = ZERO
        for s in r.shipping_lines:
            floor = floors.get(s.code)
            if floor is None or s.original_usd >= floor:
                continue
            short += floor - s.original_usd
            parts.append(f"rate {s.code[:40]!r} priced ${format_money(s.original_usd)} before discounts "
                         f"(charged ${format_money(s.charged_usd)}) against your floor of ${format_money(floor)}")
    if not 0 < short <= MAX_MONEY:          # checked before quantizing: five maximal floors would not fit
        return None
    below = quantize_money(short)
    cap = _cap(below, r)
    amount = cap.amount
    cause = (f"Shipping on this order was priced below the floor you set for a paid rate: {'; '.join(parts[:2])}. "
             f"Est. ${format_money(below)} below the floor.{cap.note} Assumption: the customer would have paid the "
             f"floor. Whether the rate is misconfigured or free on purpose for some zone is not in the order data.")
    value = LabeledValue(amount_usd=amount, classification=ValueClassification.ATTRIBUTED,
                         confidence=DecisionConfidence.MEDIUM)
    return _Hit(METHOD_FLOOR, _finding(r, client_id, METHOD_FLOOR, cause, EvidenceClass.ESTIMATED, value,
                                       CauseCertainty.NAMED, METHODOLOGY_FLOOR))


# ---- SF-2: free-shipping threshold met, then refunded below it --------------------------------------------------

def _threshold_candidate(r: ShipFeeOrderRecord, rules: ShippingFeeRules) -> bool:
    threshold = rules.free_shipping_threshold_usd
    if threshold is None or not _eligible(r) or r.edited or r.presentment_currency != "USD":
        return False
    if not (r.lines_complete and r.shipping_complete and r.shipping_lines):
        return False
    if not 0 < r.refunded_usd < r.total_shop_usd or not 0 < r.units_kept < r.units_ordered:
        return False
    if any(s.charged_usd != 0 for s in r.shipping_lines):
        return False
    with money_context():
        subtotal = r.item_value_usd - r.line_discounts_usd
        return threshold <= subtotal < threshold + rules.threshold_band_usd and r.kept_item_value_usd < threshold


def _threshold_hit(r: ShipFeeOrderRecord, client_id: str, rules: ShippingFeeRules, pattern: int) -> _Hit:
    threshold = rules.free_shipping_threshold_usd
    with money_context():
        subtotal = r.item_value_usd - r.line_discounts_usd
        waived = sum((s.original_usd for s in r.shipping_lines), ZERO)
    head = (f"Free shipping was earned with a checkout subtotal of ${format_money(subtotal)}, at or just over your "
            f"free-shipping threshold of ${format_money(threshold)}; then ${format_money(r.refunded_usd)} was "
            f"refunded and {r.units_ordered - r.units_kept} of {r.units_ordered} units went back, leaving items worth "
            f"at most ${format_money(r.kept_item_value_usd)}, below the threshold. {pattern} orders in this read "
            f"follow the same pattern. Whether this is threshold gaming or ordinary returns is not in the order data.")
    if 0 < waived <= MAX_MONEY:
        cap = _cap(quantize_money(waived), r)
        amount = cap.amount
        cause = (f"{head} Shopify recorded ${format_money(quantize_money(waived))} of shipping waived by a discount on "
                 f"this order.{cap.note}")
        if cap.capped:                      # the cap is a bound, not a record: never OBSERVED
            value = LabeledValue(amount_usd=amount, classification=ValueClassification.ATTRIBUTED,
                                 confidence=DecisionConfidence.LOW)
            evidence = EvidenceClass.ESTIMATED
        else:
            value = LabeledValue(amount_usd=amount, classification=ValueClassification.OBSERVED,
                                 confidence=DecisionConfidence.MEDIUM)
            evidence = EvidenceClass.OBSERVED
    elif rules.standard_shipping_usd is not None:
        cap = _cap(rules.standard_shipping_usd, r)
        amount = cap.amount
        cause = (f"{head} Est. ${format_money(rules.standard_shipping_usd)}: your standard shipping rate.{cap.note} "
                 f"Assumption: the order would otherwise have paid it.")
        value = LabeledValue(amount_usd=amount, classification=ValueClassification.ATTRIBUTED,
                             confidence=DecisionConfidence.LOW)
        evidence = EvidenceClass.ESTIMATED
    else:
        cause = ("Free shipping was earned at or just over your free-shipping threshold, then units were refunded so "
                 "the kept items are below it. No dollar figure: the shipping was a free rate and no standard rate "
                 f"is set. {pattern} orders in this read follow the same pattern.")
        value, evidence = None, EvidenceClass.UNKNOWN
    return _Hit(METHOD_THRESHOLD, _finding(r, client_id, METHOD_THRESHOLD, cause, evidence, value,
                                           CauseCertainty.UNCERTAIN, METHODOLOGY_THRESHOLD))


# ---- SF-4: converted below the reference rate -------------------------------------------------------------------

def _fx_hit(r: ShipFeeOrderRecord, client_id: str, rules: ShippingFeeRules,
            rates: dict[tuple[str, str], Decimal]) -> _Hit | None:
    if r.presentment_currency == "USD" or not _eligible(r):
        return None
    day = r.placed_at.astimezone(timezone.utc).date().isoformat()
    rate = rates.get((r.presentment_currency, day))
    if rate is None:
        return None
    with money_context():
        raw = r.presentment_amount * rate
        if raw > MAX_MONEY:                 # checked before quantizing: no figure beyond the money range
            return None
        expected = quantize_money(raw)
        loss = expected - r.total_shop_usd
        if loss <= 0:
            return None
    # Cap first, then the minimums: the figure reported is the capped one, so it is the one that must be MORE THAN
    # both of the client's thresholds (SN-2). Checking the uncapped loss let a $0.50 figure through a $1.00 minimum.
    cap = _cap(loss, r)
    with money_context():
        if cap.amount <= rules.fx_min_loss_usd or cap.amount * 10_000 <= expected * rules.fx_min_loss_bps:
            return None
    cause = (f"This order was paid in {r.presentment_currency}: {r.total_presentment} at your reference rate of "
             f"{rates_text(rate)} USD on {day} is ${format_money(expected)}, but Shopify recorded "
             f"${format_money(r.total_shop_usd)}. Est. ${format_money(loss)} below the reference.{cap.note} "
             f"{FX_ASSUMPTION}")
    value = LabeledValue(amount_usd=cap.amount, classification=ValueClassification.ATTRIBUTED,
                         confidence=DecisionConfidence.LOW)
    return _Hit(METHOD_FX, _finding(r, client_id, METHOD_FX, cause, EvidenceClass.ESTIMATED, value,
                                    CauseCertainty.UNCERTAIN, METHODOLOGY_FX))


def rates_text(rate: Decimal) -> str:
    """A reference rate as plain decimal text (never exponent notation)."""
    return format(rate.normalize(), "f")


def _with_also(hit: _Hit, others: list[str]) -> Finding:
    """The first hit's finding, naming the other rules the order also matched (without their figures). Rebuilt
    through validation, so the longer text is checked against the schema's limit."""
    if not others:
        return hit.finding
    note = " This order also matched " + " and ".join(RULE_NAMES[o] for o in others) + "; that is not counted here."
    data = hit.finding.model_dump()
    data["cause_description"] = hit.finding.cause_description + note
    return Finding.model_validate(data)


def detect(records: list[ShipFeeOrderRecord], *, client_id: str,
           rules: ShippingFeeRules | None = None) -> list[Finding]:
    """Every shipping-fee finding in one store's records (the whole read is one batch: SF-2's pattern needs it)."""
    rules = rules if rules is not None else ShippingFeeRules()
    unique = _unique(records)
    candidates = [r for r in unique if _threshold_candidate(r, rules)]
    pattern = len(candidates) if len(candidates) >= rules.threshold_min_orders else 0
    gamed = {r.order_id for r in candidates} if pattern else set()
    rates = {(x.currency, x.date): Decimal(x.usd_per_unit) for x in rules.fx_reference_rates}
    findings: list[Finding] = []
    for r in unique:
        hits = []
        if r.order_id in gamed:
            hits.append(_threshold_hit(r, client_id, rules, pattern))
        hits += [h for h in (_floor_hit(r, client_id, rules), _fx_hit(r, client_id, rules, rates)) if h]
        hits.sort(key=lambda h: h.finding.recoverable_value is None)    # stable: the first rule WITH a figure leads
        if hits:
            findings.append(_with_also(hits[0], [h.method for h in hits[1:]]))
    return findings
