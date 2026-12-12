"""
Agent: Amazon FBA reimbursements (Lane P, Dec 9 2026). Rules, the accepted file and the reasons:
docs/rr/fba-reimbursement.md.

Single job: from reports a merchant exports from Amazon Seller Central (``zbm_schema.fba``; there is no Amazon
connector and no live call), find units and money Amazon may still owe the merchant. Read-only and deterministic: the
same file and rules always give the same findings. Three rules, each with its own entity, so one unit's money is never
claimed twice:

  P1 ``fba_lost_unreimbursed``   (entity: FNSKU) units recorded lost or damaged in a fulfilment centre, older than
       the waiting period, with neither a "found" record nor a reimbursement in the files. Figure: those units x the
       LOWEST amount per unit among the USD cash payments for that FNSKU in the file that Amazon kept (money that
       moved), ESTIMATED; none (UNKNOWN) when Amazon kept no cash payment for it in the file or the money one of its
       cash payments kept is unknown.
  P2 ``fba_refund_not_returned`` (entity: Amazon order) units refunded to a customer, older than the waiting period,
       neither received back nor reimbursed. Figure: the principal refunded for those units (money that moved),
       ESTIMATED; none (UNKNOWN) when nothing was refunded.
  P3 ``fba_below_recorded_value`` (entity: reimbursement) a cash reimbursement below the merchant's own recorded unit
       value of the SKU. Figure: recorded value x units kept - money kept, ESTIMATED.

P1 and P2 count only units with NO reimbursement; P3 counts only units WITH one: the three never claim the same
unit. Every rule receives only the canonical events (``_fba_rows.canonical_events``, rounds 5-6), never the raw rows:
copies of an event with no reversal are merged once, before any rule (adding effects once, subtracting ones per copy);
a payment whose reversal meets a merge is ambiguous and never contributes a figure. Every figure is
cent-exact and rounded down. The evidence classes are never added together and never
projected (``rr_report``). A report that is missing, unreadable or partial makes every rule that needs it NOT
COVERED with the reason; a rule that did not run is never shown as clean.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal

from agents._fba_rows import (
    Event,
    Events,
    Payment,
    Refund,
    Reimbursement,
    SkuValue,
    canonical_events,
    read_reports,
    report_counts,
    sku_key,
)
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
)
from zbm_schema.fba import (
    FbaCheckCoverage,
    FbaCoverage,
    FbaReimbursementRules,
    FbaReport,
    FbaReportHeader,
    FbaRow,
)
from zbm_schema.limits import ID_PATTERN

AGENT_ID = "fba-reimbursement-v1"
SWITCH_ENV = "RR_FBA_REIMBURSEMENT_ENABLED"
METHOD_LOST = "fba_lost_unreimbursed"
METHOD_REFUND = "fba_refund_not_returned"
METHOD_BELOW = "fba_below_recorded_value"
NOT_COLLECTED = "not-collected"
_ID = re.compile(ID_PATTERN)
CENT = Decimal("0.01")
MAX_LISTED = 3

NEEDS: dict[str, tuple[FbaReport, ...]] = {
    METHOD_LOST: (FbaReport.INVENTORY_ADJUSTMENTS, FbaReport.REIMBURSEMENTS),
    METHOD_REFUND: (FbaReport.REFUNDS, FbaReport.CUSTOMER_RETURNS, FbaReport.REIMBURSEMENTS),
    METHOD_BELOW: (FbaReport.REIMBURSEMENTS, FbaReport.SKU_VALUES),
}
CHECK_TITLES = {
    METHOD_LOST: "P1 units lost or damaged in a fulfilment centre, not reimbursed",
    METHOD_REFUND: "P2 refunds whose units were neither returned nor reimbursed",
    METHOD_BELOW: "P3 reimbursements below the recorded unit value",
}

EMPTY_RETURNS = ("PARTLY COVERED: the customer returns report holds no row (the export declared 0), so no refund "
                 "could be matched to a return; an empty or failed export cannot be told from no returns")
UNMATCHED_RETURNS = ("PARTLY COVERED: no row of the customer returns report is for a judged refund (same order and "
                     "SKU), so no refund could be matched to a return; a returns export of other orders only cannot "
                     "be told from no returns")
AMBIGUOUS_NOTE = ("PARTLY COVERED: a reimbursement with a reversal is merged with an alike row, or one of its "
                  "reversals is (reversal_merge_ambiguous), so what Amazon kept is unknown; the FNSKUs, orders and "
                  "reimbursement it touches are not judged")
PARTLY = (EMPTY_RETURNS, UNMATCHED_RETURNS, AMBIGUOUS_NOTE)
NO_VALUE_BASES = "no recorded-value basis to compare: rules.value_bases is empty"

METHODOLOGY_LOST = (
    "From the merchant's exported FBA inventory adjustments and reimbursements: units of this FNSKU recorded lost or "
    "damaged in a fulfilment centre at least the waiting period before the files end, minus every unit of it recorded "
    "found again and every unit of it Amazon reimbursed (cash or inventory, any reason, net of reversals). Figure: "
    "the units left x the lowest USD amount per unit among the cash payments for this FNSKU in the file that Amazon "
    "kept (each what it paid per unit; every such payment's money known), rounded down. ESTIMATED: assumes Amazon "
    "would pay that again."
)
METHODOLOGY_LOST_NO_FIGURE = (
    "From the merchant's exported FBA inventory adjustments and reimbursements: units of this FNSKU recorded lost or "
    "damaged in a fulfilment centre at least the waiting period before the files end, minus every unit of it recorded "
    "found again and every unit of it Amazon reimbursed (cash or inventory, any reason, net of reversals). No figure: "
    "no USD cash amount per unit that Amazon kept paid for this FNSKU is documented in the file."
)
METHODOLOGY_REFUND = (
    "From the merchant's exported refunds, FBA customer returns and reimbursements: units of a SKU refunded on this "
    "order at least the waiting period before the files end, minus units received back and units Amazon reimbursed "
    "for this order (net of reversals). Refund lines are never added up (they may be partial refunds of one unit): "
    "units refunded are the largest single line's. Figure: units left x the lowest amount per unit of any refund "
    "line, per SKU, rounded down; never above the money refunded. ESTIMATED: assumes Amazon reimburses the "
    "refunded principal."
)
METHODOLOGY_REFUND_NO_FIGURE = (
    "From the merchant's exported refunds, FBA customer returns and reimbursements: units of a SKU refunded on this "
    "order at least the waiting period before the files end, minus units of it received back and units Amazon "
    "reimbursed for this order (net of reversals). No figure: no principal was refunded for these units, or the "
    "amount is beyond the money range."
)
METHODOLOGY_BELOW = (
    "From the merchant's exported reimbursements and its own recorded unit values: the recorded value of the SKU x "
    "the cash units Amazon kept reimbursed (net of reversals), minus the money it kept paid for them. Exact. "
    "ESTIMATED: assumes Amazon's policy pays the recorded value on the basis named; the merchant's figure, not "
    "Amazon's."
)


@dataclass
class RuleResult:
    """One rule's findings and its coverage line."""

    findings: list[Finding]
    coverage: FbaCheckCoverage


def _floor_cent(value: Decimal) -> Decimal:
    with money_context():
        return value.quantize(CENT, rounding=ROUND_DOWN)


def _labeled(amount: Decimal) -> LabeledValue:
    return LabeledValue(amount_usd=amount, classification=ValueClassification.ATTRIBUTED,
                        confidence=DecisionConfidence.LOW)


def _day(at: datetime) -> str:
    return at.date().isoformat()


def _shift(at: datetime, days: int) -> datetime | None:
    """``at`` moved by ``days``, or None when that leaves the calendar (red team rt-gremlin, Dec 11 2026: a header
    period in year 0001 made ``end - timedelta(days=...)`` raise OverflowError, a 500). The schema bounds periods to
    2000-2099, so this is the defence behind it: a rule whose window cannot be computed is NOT COVERED, never a
    crash."""
    try:
        return at + timedelta(days=days)
    except OverflowError:
        return None


def _units(n: int) -> str:
    return f"{n} unit" if n == 1 else f"{n} units"


def _sku_text(sku: str) -> str:
    """A SKU as written when it is a plain identifier, else a digest of it: a merchant's SKU text never carries a
    "$" figure, markup or a line break into a finding's text."""
    if _ID.fullmatch(sku):
        return sku
    return "sha256-" + hashlib.sha256(sku.encode("utf-8")).hexdigest()[:16]


def _not_covered(method: str, events: Events) -> FbaCheckCoverage | None:
    bad = [events.reports[k] for k in NEEDS[method] if not events.reports[k].usable]
    if not bad:
        return None
    return FbaCheckCoverage(covered=False, why="; ".join(r.why for r in bad))


def _window(events: Events, method: str) -> tuple[datetime, datetime]:
    """(start, end) common to every report the rule needs: the latest start and the earliest end."""
    headers = [events.reports[k].header for k in NEEDS[method]]
    return max(h.period_start for h in headers), min(h.period_end for h in headers)


def _exact_unit(spellings: list[str], amounts: dict[str, list[Decimal]], key: str) -> tuple[Decimal | None, bool]:
    """The amount per unit P1 may use for units left under one ``sku_key``. Each spelling that may still have units
    left must have its OWN USD cash amount per unit (from payments with a copy of exactly that spelling); then the
    amount is the lowest under the whole key, so the figure is never above either reading (spellings are one FNSKU, or
    different ones). Otherwise None: a case-folded match may hide or lower a figure, never lend one spelling's amount
    to another (AEGIS round 2: X00AEG7 2 lost, nothing paid, borrowed x00aeg7's $100.00). The flag says an amount
    exists under the key but not for every spelling with units left."""
    under_key = [u for f, us in amounts.items() if sku_key(f) == key for u in us]
    lowest = min(under_key) if under_key else None
    if spellings and all(amounts.get(f) for f in spellings):
        return lowest, False
    return None, lowest is not None


def _in_window(event: Event, start: datetime, end: datetime) -> bool:
    """True when EVERY copy of the event is dated in [start, end]: a copy dated otherwise never pulls an event into
    a judged window (a date-only copy reads as 00:00 UTC, earlier than its event's instant)."""
    return all(start <= c.at <= end for c in event.copies)


def lost_unreimbursed(events: Events, client_id: str, rules: FbaReimbursementRules) -> RuleResult:
    """P1: units lost or damaged in a fulfilment centre with no found record and no reimbursement."""
    missing = _not_covered(METHOD_LOST, events)
    if missing:
        return RuleResult([], missing)
    start, end = _window(events, METHOD_LOST)
    cutoff = _shift(end, -rules.lost_wait_days)
    if cutoff is None or cutoff < start:
        return RuleResult([], FbaCheckCoverage(
            covered=False, why=f"the files cover {(end - start).days} days, less than the {rules.lost_wait_days}-day "
                               f"waiting period"))
    # Every input is a canonical event (``_fba_rows.canonical_events``). A loss adds to the figure, so a loss event
    # counts ONCE (and only when every copy is in the window); found records and payments only subtract, so every
    # copy of them subtracts (that can only hide a finding). Units match under ``sku_key``; an amount per unit is only
    # taken from payments with a copy of the EXACT spelling of the units left (AEGIS round 2, ``_exact_unit``).
    lost: Counter = Counter()
    found: Counter = Counter()
    shown: dict[str, str] = {}
    exact_lost: Counter = Counter()
    exact_found: Counter = Counter()
    group_spellings: dict[str, set[str]] = defaultdict(set)
    for event in events.losses:
        if not _in_window(event, start, cutoff):
            continue
        spellings = {c.fnsku for c in event.copies}
        fnsku = min(spellings)
        key = sku_key(fnsku)
        lost[key] += event.first.quantity
        exact_lost[fnsku] += event.first.quantity
        shown[key] = min(shown.get(key, fnsku), fnsku)
        if len(spellings) > 1:
            group_spellings[key].update(spellings)
    for event in events.founds:
        for c in event.copies:
            found[sku_key(c.fnsku)] += c.quantity
            exact_found[c.fnsku] += c.quantity
    reimbursed: Counter = Counter()
    exact_reimbursed: Counter = Counter()
    amounts: dict[str, list[Decimal]] = defaultdict(list)
    unknown: set[str] = set()
    unjudged: set[str] = set()
    for p in events.payments:
        if p.ambiguous:
            # Round 6: its units and money are unknown, so no FNSKU any copy of it names is judged.
            unjudged.update(sku_key(c.fnsku) for c in p.copies)
            continue
        unit = p.cash_unit_amount()
        for c in p.copies:
            reimbursed[sku_key(c.fnsku)] += p.units
            exact_reimbursed[c.fnsku] += p.units
        for fnsku in {c.fnsku for c in p.copies}:
            if unit is not None:
                amounts[fnsku].append(unit)
            if not p.money_known:
                unknown.add(sku_key(fnsku))
    findings = []
    for key in sorted(set(lost) - unjudged, key=lambda k: shown[k]):
        left = lost[key] - found[key] - reimbursed[key]
        if left < 1:
            continue
        # The spellings under this key whose own units may still be left (exact lost - found - reimbursed > 0).
        open_spellings = sorted({f for f in exact_lost if sku_key(f) == key
                                 and exact_lost[f] - exact_found[f] - exact_reimbursed[f] > 0} | group_spellings[key])
        # Fail closed: when the money one payment of this FNSKU kept is unknown, the lowest amount per unit is
        # unknown too (that payment may have been the lowest), so there is no figure. Round 6: an inventory-only
        # payment counts too (a reversal in another currency or an inconsistent one says the file's reversals of this
        # FNSKU cannot be read; red-team oracle_r5 mode C seed 2778).
        unit, borrowed = (None, False) if key in unknown else _exact_unit(open_spellings, amounts, key)
        findings.append(_lost_finding(client_id, shown[key], left, (lost[key], found[key], reimbursed[key]),
                                      unit, (start, cutoff, end), key in unknown, borrowed))
    why = (f"judged units lost or damaged from {_day(start)} to {_day(cutoff)} (files end {_day(end)}; "
           f"{rules.lost_wait_days}-day wait)")
    if unjudged & set(lost):
        why += f"; {AMBIGUOUS_NOTE}"
    return RuleResult(findings, FbaCheckCoverage(covered=True, why=why))


def _lost_finding(client_id: str, fnsku: str, left: int, tally: tuple[int, int, int], unit: Decimal | None,
                  dates: tuple[datetime, datetime, datetime], money_unknown: bool, other_spelling: bool) -> Finding:
    lost, found, reimbursed = tally
    start, cutoff, end = dates
    cause = (f"{_units(left)} of FNSKU {fnsku} recorded lost or damaged in an Amazon fulfilment centre between "
             f"{_day(start)} and {_day(cutoff)} have no found record and no reimbursement in the files (to "
             f"{_day(end)}): {lost} lost or damaged, {found} found again, {reimbursed} reimbursed for this FNSKU.")
    if unit is not None and unit > 0:
        with money_context():
            amount = unit * left
        if amount <= MAX_MONEY:
            cause += (f" Estimated at ${format_money(amount)}: ${format_money(unit)} a unit, the lowest amount per "
                      f"unit among the cash payments for this FNSKU in the file that Amazon kept; assumes it would "
                      f"pay that again.")
            return _finding(client_id, EntityType.FNSKU, fnsku, cause, amount, METHOD_LOST, METHODOLOGY_LOST,
                            CauseCertainty.UNCERTAIN)
        cause += " No dollar figure: the amount is beyond the money range."
    elif other_spelling:
        cause += (" No dollar figure: Amazon paid cash in the file only for this FNSKU spelled in another letter "
                  "case, which is never used as the amount for these units.")
    elif money_unknown:
        cause += (" No dollar figure: the money Amazon kept paid for a reimbursement of this FNSKU is not known "
                  "(it was reversed in another currency, a reversal of it was itself reversed, or a reversal "
                  "took back more than it paid), so the lowest amount per unit Amazon kept paid is not known.")
    else:
        cause += " No dollar figure: Amazon paid no cash for this FNSKU in the file."
    return _finding(client_id, EntityType.FNSKU, fnsku, cause, None, METHOD_LOST, METHODOLOGY_LOST_NO_FIGURE,
                    CauseCertainty.UNCERTAIN)


def _finding(client_id: str, entity_type: EntityType, entity_id: str, cause: str, amount: Decimal | None,
             method: str, methodology: str, certainty: CauseCertainty) -> Finding:
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, entity_type=entity_type, entity_id=entity_id,
        leak_category=LeakCategory.FBA_REIMBURSEMENT, customer_id=NOT_COLLECTED, cause_certainty=certainty,
        cause_description=cause, recoverable_value=_labeled(amount) if amount is not None else None,
        evidence_class=EvidenceClass.ESTIMATED if amount is not None else EvidenceClass.UNKNOWN,
        methodology_id=method, methodology=methodology)


@dataclass
class _Pair:
    """One (order, SKU key): its judged refund lines, units received back and units reimbursed."""

    lines: list[Refund] = field(default_factory=list)
    returned: int = 0
    reimbursed: int = 0

    @property
    def sku(self) -> str:
        """The SKU as first written (lowest spelling among the refund lines)."""
        return min(r.sku for r in self.lines)

    @property
    def money(self) -> Decimal:
        """The principal refunded on these lines."""
        with money_context():
            return sum((r.amount for r in self.lines), Decimal(0))

    @property
    def split(self) -> bool:
        """True when the lines' amounts per unit differ: at least one line is a partial refund."""
        with money_context():
            return len({r.amount / r.quantity for r in self.lines}) > 1

    @property
    def refunded(self) -> int:
        """Units refunded, never counting a unit twice (FBA-T1; AEGIS round 2, DOUBLE_SPEND ...:361): the LARGEST
        SINGLE line's quantity, never a sum of lines. The file cannot tell several lines for one unit (partial
        refunds, equal or not) from lines for different units, so it never adds lines up. This under-claims when
        lines really are different units (two $15.00 lines that are two units, one not returned, give $15.00 not
        $30.00: documented in the spec), and can never claim a unit that was not refunded."""
        return max(r.quantity for r in self.lines)

    def share(self, left: int) -> Decimal:
        """Money for ``left`` units: the LOWEST amount per unit of any line x left, rounded down. Never above what
        was refunded for those units, whichever line they were on."""
        with money_context():
            return min(_floor_cent(r.amount * left / r.quantity) for r in self.lines)


def _refund_pairs(events: Events, start: datetime,
                  cutoff: datetime) -> tuple[dict[tuple[str, str], _Pair], set[tuple[str, str]]]:
    # SKUs of refunds, returns and reimbursements are matched under the one ``sku_key`` (NEW-7 / FBA-T6), the key P3
    # never claims a unit through unless P2 subtracted it here; order ids are compared exactly. A refund adds to the
    # figure, so a refund event is one line (judged only when every copy is in the window); returns and payments only
    # subtract, so every copy subtracts, each under its own order id and SKU.
    counts = events.reports[FbaReport.REFUNDS].left_out
    pairs: dict[tuple[str, str], _Pair] = defaultdict(_Pair)
    for event in events.refunds:
        refund: Refund = event.first
        if refund.quantity < 1:
            # C2 (Lane P mutation run MUT-P-17): the reader refuses a 0-unit line; should one ever reach here it is
            # left out and counted, never divided by (``_Pair.split`` / ``share``).
            counts["refund_without_units"] += len(event.copies)
        elif not refund.usd:
            counts["not_usd"] += len(event.copies)
        elif _in_window(event, start, cutoff):
            pairs[(refund.order_id, sku_key(refund.sku))].lines.append(refund)
    for event in events.returns:
        for back in event.copies:
            key = (back.order_id, sku_key(back.sku))
            if key in pairs:
                pairs[key].returned += back.quantity
    unjudged: set[tuple[str, str]] = set()
    for p in events.payments:
        for c in p.copies:
            if c.order_id is None:
                continue
            reimbursed_key = sku_key(c.sku) if c.sku is not None else None
            for (o, key), pair in pairs.items():
                # A reimbursement for the order with no SKU counts against every SKU of the order: it can only hide a
                # finding, never make one. An ambiguous one (round 6) makes the pair unknown: not judged.
                if o == c.order_id and (reimbursed_key is None or reimbursed_key == key):
                    pair.reimbursed += p.units
                    if p.ambiguous:
                        unjudged.add((o, key))
    return pairs, unjudged


def refund_not_returned(events: Events, client_id: str, rules: FbaReimbursementRules) -> RuleResult:
    """P2: refunded units neither received back nor reimbursed, per Amazon order."""
    missing = _not_covered(METHOD_REFUND, events)
    if missing:
        return RuleResult([], missing)
    start, end = _window(events, METHOD_REFUND)
    returns = events.reports[FbaReport.CUSTOMER_RETURNS]
    returns_start = returns.header.period_start
    earliest = _shift(returns_start, rules.return_before_refund_days)
    cutoff = _shift(end, -rules.refund_return_wait_days)
    if earliest is None or cutoff is None or cutoff < max(start, earliest):
        return RuleResult([], FbaCheckCoverage(
            covered=False, why=(f"the files do not cover a refund at least {rules.return_before_refund_days} days "
                                f"after the returns report starts and {rules.refund_return_wait_days} days before "
                                f"they end")))
    start = max(start, earliest)
    pairs, unjudged = _refund_pairs(events, start, cutoff)
    by_order: dict[str, list[tuple[str, _Pair, int]]] = defaultdict(list)
    for (order, key), p in sorted(pairs.items()):
        if (order, key) in unjudged:
            continue
        left = p.refunded - p.returned - p.reimbursed
        if left >= 1:
            by_order[order].append((p.sku, p, min(left, p.refunded)))
    findings = [_refund_finding(client_id, order, lines, (start, cutoff, end)) for order, lines in by_order.items()]
    why = (f"judged refunds from {_day(start)} to {_day(cutoff)} (files end {_day(end)}; "
           f"{rules.refund_return_wait_days}-day wait)")
    if pairs and returns.header.row_count == 0:
        # FBA-T5: a returns export declared with no row cannot be told from a blank or failed export, and then
        # every judged refund counts as not returned. The rule ran, but only partly: said here and in the check's
        # overall reason (never "every rule ran").
        why += f"; {EMPTY_RETURNS}"
    elif pairs and not any(p.returned for p in pairs.values()):
        # AEGIS round 2 (T5 bypass, ...:424): rows only for other orders say no more than an empty report does
        # about the judged refunds. Disclosed the same way.
        why += f"; {UNMATCHED_RETURNS}"
    if unjudged:
        why += f"; {AMBIGUOUS_NOTE}"
    return RuleResult(findings, FbaCheckCoverage(covered=True, why=why))


def _refund_finding(client_id: str, order: str, lines: list[tuple[str, _Pair, int]],
                    dates: tuple[datetime, datetime, datetime]) -> Finding:
    start, cutoff, end = dates
    shares = []
    with money_context():
        for _sku, p, left in lines:
            shares.append(p.share(left))
        total = sum(shares, Decimal(0))
    figure = 0 < total <= MAX_MONEY
    parts = []
    for (sku, p, left), share in zip(lines, shares):
        money = ""
        if figure and share > 0:
            money = (f"; ${format_money(share)} of ${format_money(p.money)} refunded" if p.money <= MAX_MONEY
                     else f"; ${format_money(share)} refunded for them")
        lines_note = ""
        if p.split:
            lines_note = f", refunded in {len(p.lines)} lines whose amounts per unit differ, counted once"
        elif len(p.lines) > 1:
            lines_note = f", refunded in {len(p.lines)} lines, counted as the largest single line"
        parts.append(f"{left} of {_units(p.refunded)} of SKU {_sku_text(sku)} ({p.returned} returned, "
                     f"{p.reimbursed} reimbursed{money}{lines_note})")
    listed = "; ".join(parts[:MAX_LISTED])
    if len(parts) > MAX_LISTED:
        listed += f"; and {len(parts) - MAX_LISTED} more SKUs"
    units = sum(left for _sku, _p, left in lines)
    cause = (f"{_units(units)} refunded to the customer on Amazon order {order} between {_day(start)} and "
             f"{_day(cutoff)} were neither received back nor reimbursed in the files (to {_day(end)}): {listed}.")
    if not figure:
        cause += (" No dollar figure: the amount is beyond the money range." if total > MAX_MONEY
                  else " No dollar figure: no principal refunded for these units is in the file.")
        return _finding(client_id, EntityType.AMAZON_ORDER, order, cause, None, METHOD_REFUND,
                        METHODOLOGY_REFUND_NO_FIGURE, CauseCertainty.UNCERTAIN)
    cause += f" Estimated at ${format_money(total)}, the principal refunded for them; assumes Amazon reimburses it."
    return _finding(client_id, EntityType.AMAZON_ORDER, order, cause, total, METHOD_REFUND,
                    METHODOLOGY_REFUND, CauseCertainty.UNCERTAIN)


def below_recorded_value(events: Events, client_id: str, rules: FbaReimbursementRules) -> RuleResult:
    """P3: cash reimbursements below the merchant's recorded unit value of the SKU."""
    missing = _not_covered(METHOD_BELOW, events)
    if missing:
        return RuleResult([], missing)
    if not rules.value_bases:
        # C5 (Lane P mutation run MUT-P-35): the schema refuses an empty list; rules that hold none compare nothing,
        # which is never shown as a covered P3.
        return RuleResult([], FbaCheckCoverage(covered=False, why=NO_VALUE_BASES))
    left_out = events.reports[FbaReport.REIMBURSEMENTS].left_out
    # One canonical payment gives at most ONE figure (C8; round 5: the copies were merged once, before any rule, by
    # ``_fba_rows.canonical_events``), under its lowest record id, and none when any copy supports none (a copy whose
    # SKU is spelled differently from the recorded value's). Two real payments alike in every compared cell, on dates
    # that may be one day, are then under-claimed (accepted; spec).
    findings = []
    ambiguous = False
    for p in events.payments:
        if p.ambiguous:
            # Round 6: counted once as reversal_merge_ambiguous by the canonical layer; never a figure.
            ambiguous = True
            continue
        n, *others = p.copies
        outcome = _shortfall(p, n, events.values, rules, left_out)
        if outcome is None or any(_shortfall(p, c, events.values, rules, None) is None for c in others):
            continue
        shortfall, owed, value = outcome
        cause = (f"Amazon reimbursement {n.record_id} ({_day(n.at)}, FNSKU {n.fnsku}, SKU {_sku_text(n.sku)}) kept "
                 f"${format_money(p.amount)} paid for {_units(p.cash)} in cash; the merchant's recorded "
                 f"{value.basis.value.replace('_', ' ')} is ${format_money(value.value)} a unit, "
                 f"${format_money(owed)} for them. Estimated shortfall ${format_money(shortfall)}; assumes Amazon's "
                 f"policy pays that value.")
        if len(p.copies) > 1:
            cause += (f" {len(p.copies) - 1} other reimbursement row(s) alike in SKU, units, amount and currency, "
                      f"dated on what may be the same day (record id, FNSKU, order id, reason and time of day not "
                      f"compared), are counted once, as possible duplicates.")
        findings.append(_finding(client_id, EntityType.REIMBURSEMENT, n.record_id, cause, shortfall,
                                 METHOD_BELOW, METHODOLOGY_BELOW, CauseCertainty.NAMED))
    bases = ", ".join(b.value for b in rules.value_bases)
    why = f"compared with recorded values ({bases})"
    if ambiguous:
        why += f"; {AMBIGUOUS_NOTE}"
    return RuleResult(findings, FbaCheckCoverage(covered=True, why=why))


def _shortfall(p: Payment, copy: Reimbursement, values: dict[str, SkuValue], rules: FbaReimbursementRules,
               left_out: Counter | None) -> tuple[Decimal, Decimal, SkuValue] | None:
    """P3's (shortfall, owed, recorded value) for one copy of a payment, or None when it gives no figure. A reason it
    is left out is counted in ``left_out`` (None: not counted, for a possible duplicate)."""
    if p.cash < 1:
        if not p.money_known and copy.quantity_cash > 0 and left_out is not None:
            # Info (review round 3): cash units reversed beyond the original leave no cash to compare, and the money
            # is not known; counted, never a silent drop.
            left_out["reimbursement_money_unknown"] += 1
        return None
    value = values.get(sku_key(copy.sku)) if copy.sku is not None else None
    reason = _value_left_out(p, copy, value, rules)
    if reason is not None:
        if left_out is not None:
            left_out[reason] += 1
        return None
    with money_context():
        owed = value.value * p.cash
        shortfall = owed - p.amount
    if owed > MAX_MONEY:
        if left_out is not None:
            left_out["beyond_money_range"] += 1
        return None
    if shortfall <= 0 or shortfall < rules.min_shortfall_usd:
        return None
    return shortfall, owed, value


def _value_left_out(p: Payment, copy: Reimbursement, value: SkuValue | None,
                    rules: FbaReimbursementRules) -> str | None:
    if not copy.usd:
        return "reimbursement_not_usd"
    if not p.money_known:
        return "reimbursement_money_unknown"
    if copy.sku is None:
        return "reimbursement_without_sku"
    if value is None:
        return "no_recorded_value"
    if value.sku != copy.sku:
        # Matched only under sku_key: if Amazon SKUs are case-sensitive (unverified) this is another product's value.
        return "recorded_value_sku_spelled_differently"
    if not value.usd:
        return "recorded_value_not_usd"
    if value.basis not in rules.value_bases:
        return "value_basis_not_compared"
    return None


def switched_off(why: str, *, client_id: str) -> FbaCoverage:
    """The coverage note when the check did not run at all (switch off): every rule NOT COVERED, nothing read."""
    return FbaCoverage(agent_id=AGENT_ID, client_id=client_id, covered=False, why=why,
                       checks={m: FbaCheckCoverage(covered=False, why=why) for m in NEEDS}, reports={})


def detect(rows: list[FbaRow], *, client_id: str, headers: list[FbaReportHeader],
           rules: FbaReimbursementRules) -> tuple[list[Finding], FbaCoverage]:
    """Run P1-P3 over one exported file. Returns the findings and the coverage note (rules and reports)."""
    reads = read_reports(rows, headers)
    # The one canonical event layer, built once before any rule; the rules never read raw rows (round 5).
    events = canonical_events(reads)
    results = {
        METHOD_LOST: lost_unreimbursed(events, client_id, rules),
        METHOD_REFUND: refund_not_returned(events, client_id, rules),
        METHOD_BELOW: below_recorded_value(events, client_id, rules),
    }
    checks = {m: r.coverage for m, r in results.items()}
    ran = [m for m, c in checks.items() if c.covered]
    skipped = [f"{CHECK_TITLES[m]}: NOT COVERED ({c.why})" for m, c in checks.items() if not c.covered]
    skipped += [f"{CHECK_TITLES[m]}: {note}" for m, c in checks.items() if c.covered for note in PARTLY
                if note in c.why]
    if not ran:
        why = "no rule could run: " + "; ".join(skipped)
    elif skipped:
        why = "partly covered: " + "; ".join(skipped)
    else:
        why = "every rule ran"
    coverage = FbaCoverage(agent_id=AGENT_ID, client_id=client_id, covered=bool(ran), why=why, checks=checks,
                           reports={k.value: report_counts(reads[k]) for k in FbaReport})
    findings = [f for r in results.values() for f in r.findings]
    return findings, coverage
