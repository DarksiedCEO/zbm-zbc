"""
Agent: Amazon FBA reimbursements (Lane P, Dec 9 2026). Rules, the accepted file and the reasons:
docs/rr/fba-reimbursement.md.

Single job: from reports a merchant exports from Amazon Seller Central (``zbm_schema.fba``; there is no Amazon
connector and no live call), find units and money Amazon may still owe the merchant. Read-only and deterministic: the
same file and rules always give the same findings. Three rules, each with its own entity, so one unit's money is never
claimed twice:

  P1 ``fba_lost_unreimbursed``   (entity: FNSKU) units recorded lost or damaged in a fulfilment centre, older than
       the waiting period, with neither a "found" record nor a reimbursement in the files. Figure: those units x the
       LOWEST amount per unit Amazon already paid for that FNSKU in the file (money that moved), ESTIMATED; none
       (UNKNOWN) when Amazon paid nothing in cash for it in the file.
  P2 ``fba_refund_not_returned`` (entity: Amazon order) units refunded to a customer, older than the waiting period,
       neither received back nor reimbursed. Figure: the principal refunded for those units (money that moved),
       ESTIMATED; none (UNKNOWN) when nothing was refunded.
  P3 ``fba_below_recorded_value`` (entity: reimbursement) a cash reimbursement below the merchant's own recorded unit
       value of the SKU. Figure: recorded value x units kept - money kept, ESTIMATED.

P1 and P2 count only units with NO reimbursement; P3 counts only units WITH one: the three never claim the same
unit. Every figure is cent-exact and rounded down. The evidence classes are never added together and never
projected (``rr_report``). A report that is missing, unreadable or partial makes every rule that needs it NOT
COVERED with the reason; a rule that did not run is never shown as clean.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal

from agents._fba_rows import (
    AdjustmentKind,
    CustomerReturn,
    Refund,
    Reimbursement,
    ReportRead,
    SkuValue,
    read_reports,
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
    FbaReportCounts,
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
PARTLY = (EMPTY_RETURNS, UNMATCHED_RETURNS)
NO_VALUE_BASES = "no recorded-value basis to compare: rules.value_bases is empty"

METHODOLOGY_LOST = (
    "From the merchant's exported FBA inventory adjustments and reimbursements: units of this FNSKU recorded lost or "
    "damaged in a fulfilment centre at least the waiting period before the files end, minus every unit of it recorded "
    "found again and every unit of it Amazon reimbursed (cash or inventory, any reason, net of reversals). Figure: "
    "the units left x the lowest USD amount per unit Amazon paid in cash for this FNSKU in the file (each the lower "
    "of before and after reversals; none reversed in another currency), rounded down. ESTIMATED: assumes Amazon "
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


@dataclass(frozen=True)
class NetReimbursement:
    """A reimbursement after the reversals that name it: what Amazon kept paid."""

    record: Reimbursement
    cash: int
    inventory: int
    amount: Decimal
    # False when a reversal of it is in another currency (AEGIS round 1, FBA-T3 / NEW-1), a reversal of it was
    # itself reversed (round 2), or its reversals took back more units or money than it paid (red team Dec 11): what
    # Amazon kept paid is then not known, and ``amount`` must never be used as money. Units are netted either way.
    money_known: bool = True

    @property
    def units(self) -> int:
        """Cash and inventory units together."""
        return self.cash + self.inventory

    def cash_unit_amount(self) -> Decimal | None:
        """The USD amount per cash unit this reimbursement documents, rounded down: the LOWER of what it paid per
        unit before its reversals and what it kept per unit after them, so a reversal that takes units without
        (all of) their money can never raise it (FBA-T4). None when no USD cash amount per unit is known."""
        if not self.record.usd or not self.money_known or self.cash < 1 or self.record.quantity_cash < 1:
            return None
        with money_context():
            return min(_floor_cent(self.record.amount / self.record.quantity_cash),
                       _floor_cent(self.amount / self.cash))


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


def _root(r: Reimbursement, by_id: dict[str, Reimbursement]) -> tuple[Reimbursement | None, int]:
    """The original (non-reversal) reimbursement a reversal leads back to through ``original_id`` links, and how
    many links (1: it reverses the original itself). None when a link leaves the file or the links loop."""
    depth, seen = 1, {r.record_id}
    current = by_id.get(r.original_id) if r.original_id is not None else None
    while current is not None and current.original_id is not None and current.record_id not in seen:
        seen.add(current.record_id)
        depth += 1
        current = by_id.get(current.original_id)
    if current is None or current.original_id is not None:
        return None, depth
    return current, depth


def net_reimbursements(records: list[Reimbursement], counts: Counter) -> list[NetReimbursement]:
    """Each reimbursement net of the reversals in the file that name it (never below zero). A reversal whose
    original is not in the file (or whose links loop) is counted as ``reversal_without_original`` and otherwise
    ignored: the original's units then still count as reimbursed, which can only hide a finding, never make one.
    Money is never netted across currencies: a reversal in another currency than its original nets the units only
    and makes the original's money unknown (counted as ``reversal_currency_differs``).

    A reversal of a reversal (AEGIS round 2, ...:197) is not interpreted: the file does not say whether it re-pays
    or takes back again. Each is counted as ``reversal_of_reversal``; the original's money becomes unknown (no
    figure is ever built on it), and its units are the most any reading allows: the original's, minus only the
    reversals that nothing reverses, plus every reversal further down the chain (as if each re-paid). More units
    reimbursed can only hide a finding, never make one."""
    by_id = {r.record_id: r for r in records}
    originals = [r for r in records if r.original_id is None]
    taken: dict[str, list[Reimbursement]] = defaultdict(list)
    chained: dict[str, list[Reimbursement]] = defaultdict(list)
    for r in records:
        if r.original_id is None:
            continue
        root, depth = _root(r, by_id)
        if root is None:
            counts["reversal_without_original"] += 1
        elif depth == 1:
            taken[root.record_id].append(r)
        else:
            chained[root.record_id].append(r)
            counts["reversal_of_reversal"] += 1
    out = []
    for r in originals:
        rev = taken.get(r.record_id, [])
        deep = chained.get(r.record_id, [])
        if deep:
            reversed_ids = {x.original_id for x in deep}
            known = [x for x in rev if x.record_id not in reversed_ids]
            cash = r.quantity_cash - sum(x.quantity_cash for x in known) + sum(x.quantity_cash for x in deep)
            inventory = (r.quantity_inventory - sum(x.quantity_inventory for x in known)
                         + sum(x.quantity_inventory for x in deep))
            out.append(NetReimbursement(record=r, cash=max(cash, 0), inventory=max(inventory, 0),
                                        amount=Decimal(0), money_known=False))
            continue
        cash = r.quantity_cash - sum(x.quantity_cash for x in rev)
        inventory = r.quantity_inventory - sum(x.quantity_inventory for x in rev)
        foreign = sum(1 for x in rev if x.currency != r.currency)
        if foreign:
            counts["reversal_currency_differs"] += foreign
            amount = Decimal(0)
        else:
            with money_context():
                amount = r.amount - sum((x.amount for x in rev), Decimal(0))
        exceeds = cash < 0 or inventory < 0 or amount < 0
        if exceeds:
            # Red team Dec 11 (info): reversals that take back more units or money than the original paid say the
            # file is inconsistent; what Amazon kept paid is then not known (never "kept $0.00").
            counts["reversal_exceeds_original"] += 1
        out.append(NetReimbursement(record=r, cash=max(cash, 0), inventory=max(inventory, 0),
                                    amount=max(amount, Decimal(0)), money_known=not foreign and not exceeds))
    return out


def _not_covered(method: str, reads: dict[FbaReport, ReportRead]) -> FbaCheckCoverage | None:
    bad = [reads[k] for k in NEEDS[method] if not reads[k].usable]
    if not bad:
        return None
    return FbaCheckCoverage(covered=False, why="; ".join(r.why for r in bad))


def _window(reads: dict[FbaReport, ReportRead], method: str) -> tuple[datetime, datetime]:
    """(start, end) common to every report the rule needs: the latest start and the earliest end."""
    headers = [reads[k].header for k in NEEDS[method]]
    return max(h.period_start for h in headers), min(h.period_end for h in headers)


def _lowest_cash_unit(nets: list[NetReimbursement]) -> Decimal | None:
    """The lowest USD cash amount per unit among these reimbursements (``NetReimbursement.cash_unit_amount``)."""
    per_unit = [u for u in (n.cash_unit_amount() for n in nets) if u is not None]
    return min(per_unit) if per_unit else None


def _exact_unit(spellings: list[str], nets: list[NetReimbursement]) -> tuple[Decimal | None, bool]:
    """The amount per unit P1 may use for units left under one ``sku_key``. Each spelling that may still have units
    left must have its OWN USD cash amount per unit (from reimbursements of exactly that spelling); then the amount
    is the lowest under the whole key, so the figure is never above either reading (spellings are one FNSKU, or
    different ones). Otherwise None: a case-folded match may hide or lower a figure, never lend one spelling's amount
    to another (AEGIS round 2: X00AEG7 2 lost, nothing paid, borrowed x00aeg7's $100.00). The flag says an amount
    exists under the key but not for every spelling with units left."""
    lowest = _lowest_cash_unit(nets)
    if spellings and all(_lowest_cash_unit([n for n in nets if n.record.fnsku == f]) is not None
                         for f in spellings):
        return lowest, False
    return None, lowest is not None


def lost_unreimbursed(reads: dict[FbaReport, ReportRead], nets: list[NetReimbursement], client_id: str,
                      rules: FbaReimbursementRules) -> RuleResult:
    """P1: units lost or damaged in a fulfilment centre with no found record and no reimbursement."""
    missing = _not_covered(METHOD_LOST, reads)
    if missing:
        return RuleResult([], missing)
    start, end = _window(reads, METHOD_LOST)
    cutoff = _shift(end, -rules.lost_wait_days)
    if cutoff is None or cutoff < start:
        return RuleResult([], FbaCheckCoverage(
            covered=False, why=f"the files cover {(end - start).days} days, less than the {rules.lost_wait_days}-day "
                               f"waiting period"))
    # Units: every FNSKU is matched under ``sku_key`` (lost, found and reimbursed alike), so a unit P3 claims through
    # a reimbursement is always subtracted here; the finding names the FNSKU as first written (lowest spelling).
    # Money (AEGIS round 2, ...:263): an amount per unit is only ever taken from reimbursements of the EXACT spelling
    # of the units left, never lent from another spelling under the same key (``_exact_unit``).
    lost: Counter = Counter()
    found: Counter = Counter()
    shown: dict[str, str] = {}
    exact_lost: Counter = Counter()
    exact_found: Counter = Counter()
    loss_groups: dict[tuple, list] = defaultdict(list)
    for a in reads[FbaReport.INVENTORY_ADJUSTMENTS].records:
        key = sku_key(a.fnsku)
        if a.kind is AdjustmentKind.FOUND:
            found[key] += a.quantity
            exact_found[a.fnsku] += a.quantity
            continue
        if a.kind is AdjustmentKind.OTHER:
            continue
        loss_groups[_loss_content(a)].append(a)
    # C8 (red team Dec 11, R2-DUP-REKEYED-ADJ; review round 3): a loss can only ADD to the figure, so loss rows of one
    # FNSKU (under ``sku_key``) on one UTC calendar date with the same units and kind count once; the others are
    # possible duplicates. The SKU cell is never compared: P1's money never reads it, so it cannot split a group. The
    # copy kept is the first in a total order of its cells and record id (never the file's row order), and every
    # spelling in the group must have its own cash amount per unit before a figure is built (``_exact_unit``), so the
    # result never depends on which copy came first. Found records and reimbursements only subtract: every copy counts.
    group_spellings: dict[str, set[str]] = defaultdict(set)
    for members in loss_groups.values():
        a = min(members, key=lambda m: (m.at, m.fnsku, m.sku or "", m.record_id))
        if len(members) > 1:
            reads[FbaReport.INVENTORY_ADJUSTMENTS].left_out["possible_duplicate_loss"] += len(members) - 1
        if start <= a.at <= cutoff:
            key = sku_key(a.fnsku)
            lost[key] += a.quantity
            exact_lost[a.fnsku] += a.quantity
            shown[key] = min(shown.get(key, a.fnsku), a.fnsku)
            if len(members) > 1:
                group_spellings[key].update(m.fnsku for m in members)
    reimbursed: Counter = Counter()
    exact_reimbursed: Counter = Counter()
    by_fnsku: dict[str, list[NetReimbursement]] = defaultdict(list)
    for n in nets:
        reimbursed[sku_key(n.record.fnsku)] += n.units
        exact_reimbursed[n.record.fnsku] += n.units
        by_fnsku[sku_key(n.record.fnsku)].append(n)
    findings = []
    for key in sorted(lost, key=lambda k: shown[k]):
        left = lost[key] - found[key] - reimbursed[key]
        if left < 1:
            continue
        # The spellings under this key whose own units may still be left (exact lost - found - reimbursed > 0).
        open_spellings = sorted({f for f in exact_lost if sku_key(f) == key
                                 and exact_lost[f] - exact_found[f] - exact_reimbursed[f] > 0} | group_spellings[key])
        unit, borrowed = _exact_unit(open_spellings, by_fnsku[key])
        unknown = any(not n.money_known for n in by_fnsku[key])
        findings.append(_lost_finding(client_id, shown[key], left, (lost[key], found[key], reimbursed[key]),
                                      unit, (start, cutoff, end), unknown, borrowed))
    why = (f"judged units lost or damaged from {_day(start)} to {_day(cutoff)} (files end {_day(end)}; "
           f"{rules.lost_wait_days}-day wait)")
    return RuleResult(findings, FbaCheckCoverage(covered=True, why=why))


def _lost_finding(client_id: str, fnsku: str, left: int, tally: tuple[int, int, int], unit: Decimal | None,
                  dates: tuple[datetime, datetime, datetime], money_unknown: bool = False,
                  other_spelling: bool = False) -> Finding:
    lost, found, reimbursed = tally
    start, cutoff, end = dates
    cause = (f"{_units(left)} of FNSKU {fnsku} recorded lost or damaged in an Amazon fulfilment centre between "
             f"{_day(start)} and {_day(cutoff)} have no found record and no reimbursement in the files (to "
             f"{_day(end)}): {lost} lost or damaged, {found} found again, {reimbursed} reimbursed for this FNSKU.")
    amount = None
    if unit is not None and unit > 0:
        with money_context():
            amount = unit * left
        if amount > MAX_MONEY:
            amount = None
    if amount is None:
        if unit is not None and unit > 0:
            cause += " No dollar figure: the amount is beyond the money range."
        elif other_spelling:
            cause += (" No dollar figure: Amazon paid cash in the file only for this FNSKU spelled in another letter "
                      "case, which is never used as the amount for these units.")
        elif money_unknown:
            cause += (" No dollar figure: the money Amazon kept paid for a reimbursement of this FNSKU is not known "
                      "(it was reversed in another currency, a reversal of it was itself reversed, or a reversal "
                      "took back more than it paid), and no other USD cash payment for it is in the file.")
        else:
            cause += " No dollar figure: Amazon paid no cash for this FNSKU in the file."
        return _finding(client_id, EntityType.FNSKU, fnsku, cause, None, METHOD_LOST, METHODOLOGY_LOST_NO_FIGURE,
                        CauseCertainty.UNCERTAIN)
    cause += (f" Estimated at ${format_money(amount)}: ${format_money(unit)} a unit, the lowest Amazon paid per "
              f"unit for this FNSKU in the file; assumes it would pay that again.")
    return _finding(client_id, EntityType.FNSKU, fnsku, cause, amount, METHOD_LOST, METHODOLOGY_LOST,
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


def _refund_pairs(reads: dict[FbaReport, ReportRead], nets: list[NetReimbursement], start: datetime,
                  cutoff: datetime, counts: Counter) -> dict[tuple[str, str], _Pair]:
    # SKUs of refunds, returns and reimbursements are matched under the one ``sku_key`` (NEW-7 / FBA-T6), the key P3
    # never claims a unit through unless P2 subtracted it here; order ids are compared exactly.
    pairs: dict[tuple[str, str], _Pair] = defaultdict(_Pair)
    refund: Refund
    for refund in reads[FbaReport.REFUNDS].records:
        if refund.quantity < 1:
            # C2 (Lane P mutation run MUT-P-17): the reader refuses a 0-unit line; should one ever reach here it is
            # left out and counted, never divided by (``_Pair.split`` / ``share``).
            counts["refund_without_units"] += 1
        elif not refund.usd:
            counts["not_usd"] += 1
        elif start <= refund.at <= cutoff:
            pairs[(refund.order_id, sku_key(refund.sku))].lines.append(refund)
    back: CustomerReturn
    for back in reads[FbaReport.CUSTOMER_RETURNS].records:
        key = (back.order_id, sku_key(back.sku))
        if key in pairs:
            pairs[key].returned += back.quantity
    for n in nets:
        order = n.record.order_id
        if order is None:
            continue
        reimbursed_key = sku_key(n.record.sku) if n.record.sku is not None else None
        for (o, key), p in pairs.items():
            # A reimbursement for the order with no SKU counts against every SKU of the order: it can only hide a
            # finding, never make one.
            if o == order and (reimbursed_key is None or reimbursed_key == key):
                p.reimbursed += n.units
    return pairs


def refund_not_returned(reads: dict[FbaReport, ReportRead], nets: list[NetReimbursement], client_id: str,
                        rules: FbaReimbursementRules) -> RuleResult:
    """P2: refunded units neither received back nor reimbursed, per Amazon order."""
    missing = _not_covered(METHOD_REFUND, reads)
    if missing:
        return RuleResult([], missing)
    start, end = _window(reads, METHOD_REFUND)
    returns_start = reads[FbaReport.CUSTOMER_RETURNS].header.period_start
    earliest = _shift(returns_start, rules.return_before_refund_days)
    cutoff = _shift(end, -rules.refund_return_wait_days)
    if earliest is None or cutoff is None or cutoff < max(start, earliest):
        return RuleResult([], FbaCheckCoverage(
            covered=False, why=(f"the files do not cover a refund at least {rules.return_before_refund_days} days "
                                f"after the returns report starts and {rules.refund_return_wait_days} days before "
                                f"they end")))
    start = max(start, earliest)
    pairs = _refund_pairs(reads, nets, start, cutoff, reads[FbaReport.REFUNDS].left_out)
    by_order: dict[str, list[tuple[str, _Pair, int]]] = defaultdict(list)
    for (order, _key), p in sorted(pairs.items()):
        left = p.refunded - p.returned - p.reimbursed
        if left >= 1:
            by_order[order].append((p.sku, p, min(left, p.refunded)))
    findings = [_refund_finding(client_id, order, lines, (start, cutoff, end)) for order, lines in by_order.items()]
    why = (f"judged refunds from {_day(start)} to {_day(cutoff)} (files end {_day(end)}; "
           f"{rules.refund_return_wait_days}-day wait)")
    returns = reads[FbaReport.CUSTOMER_RETURNS]
    if pairs and returns.header is not None and returns.header.row_count == 0:
        # FBA-T5: a returns export declared with no row cannot be told from a blank or failed export, and then
        # every judged refund counts as not returned. The rule ran, but only partly: said here and in the check's
        # overall reason (never "every rule ran").
        why += f"; {EMPTY_RETURNS}"
    elif pairs and not any(p.returned for p in pairs.values()):
        # AEGIS round 2 (T5 bypass, ...:424): rows only for other orders say no more than an empty report does
        # about the judged refunds. Disclosed the same way.
        why += f"; {UNMATCHED_RETURNS}"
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
        cause += (" No dollar figure: no principal refunded for these units is in the file." if total <= 0
                  else " No dollar figure: the amount is beyond the money range.")
        return _finding(client_id, EntityType.AMAZON_ORDER, order, cause, None, METHOD_REFUND,
                        METHODOLOGY_REFUND_NO_FIGURE, CauseCertainty.UNCERTAIN)
    cause += f" Estimated at ${format_money(total)}, the principal refunded for them; assumes Amazon reimburses it."
    return _finding(client_id, EntityType.AMAZON_ORDER, order, cause, total, METHOD_REFUND,
                    METHODOLOGY_REFUND, CauseCertainty.UNCERTAIN)


def below_recorded_value(reads: dict[FbaReport, ReportRead], nets: list[NetReimbursement], client_id: str,
                         rules: FbaReimbursementRules) -> RuleResult:
    """P3: cash reimbursements below the merchant's recorded unit value of the SKU."""
    missing = _not_covered(METHOD_BELOW, reads)
    if missing:
        return RuleResult([], missing)
    if not rules.value_bases:
        # C5 (Lane P mutation run MUT-P-35): the schema refuses an empty list; rules that hold none compare nothing,
        # which is never shown as a covered P3.
        return RuleResult([], FbaCheckCoverage(covered=False, why=NO_VALUE_BASES))
    values: dict[str, SkuValue] = {sku_key(v.sku): v for v in reads[FbaReport.SKU_VALUES].records}
    left_out = reads[FbaReport.REIMBURSEMENTS].left_out
    # C8 (red team Dec 11, rt-revenant rekeyed_p3): reimbursements alike in the cells ``_payment_content`` compares
    # (same UTC date; not the record id, FNSKU, order id, reason or time of day) may be one payment re-keyed by an
    # export or converter; the file cannot tell. They give at most ONE figure: the lowest any copy supports, under that
    # copy's id, and none when any copy supports none. The other copies are counted as possible duplicates. Two real
    # payments that alike are then under-claimed (accepted; spec, docs/rr/fba-reimbursement.md). P1 and P2 still
    # subtract every copy's units (that can only hide a finding).
    groups: dict[tuple, list[NetReimbursement]] = defaultdict(list)
    for n in sorted(nets, key=lambda x: x.record.record_id):
        groups[_payment_content(n.record)].append(n)
    findings = []
    for members in groups.values():
        outcomes = [_shortfall(n, values, rules, left_out if i == 0 else None) for i, n in enumerate(members)]
        if len(members) > 1:
            left_out["possible_duplicate_reimbursement"] += len(members) - 1
        if any(o is None for o in outcomes):
            continue
        (shortfall, owed, value), n = min(zip(outcomes, members), key=lambda om: (om[0][0], om[1].record.record_id))
        cause = (f"Amazon reimbursement {n.record.record_id} ({_day(n.record.at)}, FNSKU {n.record.fnsku}, SKU "
                 f"{_sku_text(n.record.sku)}) kept ${format_money(n.amount)} paid for {_units(n.cash)} in cash; the "
                 f"merchant's recorded {value.basis.value.replace('_', ' ')} is ${format_money(value.value)} a unit, "
                 f"${format_money(owed)} for them. Estimated shortfall ${format_money(shortfall)}; assumes Amazon's "
                 f"policy pays that value.")
        if len(members) > 1:
            cause += (f" {len(members) - 1} other reimbursement row(s) on the same date alike in SKU, units, amount, "
                      f"currency and reversal (record id, FNSKU, order id, reason and time of day not compared) are "
                      f"counted once, as possible duplicates.")
        findings.append(_finding(client_id, EntityType.REIMBURSEMENT, n.record.record_id, cause, shortfall,
                                 METHOD_BELOW, METHODOLOGY_BELOW, CauseCertainty.NAMED))
    bases = ", ".join(b.value for b in rules.value_bases)
    return RuleResult(findings, FbaCheckCoverage(covered=True, why=f"compared with recorded values ({bases})"))


def _utc_date(at: datetime):
    """The UTC calendar date of an instant: rows "on the same date" share it whatever their time of day or offset."""
    return at.astimezone(timezone.utc).date()


def _loss_content(a) -> tuple:
    """What two loss rows of one re-keyed event share for P1: UTC date, FNSKU under ``sku_key``, units and kind. The
    SKU and the time of day are never compared (review round 3: either split a group and doubled a figure)."""
    return (_utc_date(a.at), sku_key(a.fnsku), a.quantity, a.kind)


def _payment_content(r: Reimbursement) -> tuple:
    """The cells of a reimbursement compared for P3's re-keyed rule: UTC date (not the instant: review round 3), SKU
    under ``sku_key`` (a merge can only lower a figure), cash and inventory units, amount, currency and the
    reimbursement it reverses. The record id, FNSKU, order id, reason and time of day are not compared: P3's money
    never reads them, so a copy that adds or changes one must not give a second figure (review round 4, oracle2
    mode B). Two real payments alike in every compared cell merge: a disclosed under-claim."""
    return (_utc_date(r.at), sku_key(r.sku) if r.sku is not None else None, r.quantity_cash,
            r.quantity_inventory, r.amount, r.currency, r.original_id)


def _shortfall(n: NetReimbursement, values: dict[str, SkuValue], rules: FbaReimbursementRules,
               left_out: Counter | None) -> tuple[Decimal, Decimal, SkuValue] | None:
    """P3's (shortfall, owed, recorded value) for one reimbursement, or None when it gives no figure. A reason it is
    left out is counted in ``left_out`` (None: not counted, for a possible duplicate)."""
    if n.cash < 1:
        if not n.money_known and n.record.quantity_cash > 0 and left_out is not None:
            # Info (review round 3): cash units reversed beyond the original leave no cash to compare, and the money
            # is not known; counted, never a silent drop.
            left_out["reimbursement_money_unknown"] += 1
        return None
    value = values.get(sku_key(n.record.sku)) if n.record.sku is not None else None
    reason = _value_left_out(n, value, rules)
    if reason is not None or value is None:
        if left_out is not None:
            left_out[reason or "no_recorded_value"] += 1
        return None
    with money_context():
        owed = value.value * n.cash
        shortfall = owed - n.amount
    if owed > MAX_MONEY:
        if left_out is not None:
            left_out["beyond_money_range"] += 1
        return None
    if shortfall <= 0 or shortfall < rules.min_shortfall_usd:
        return None
    return shortfall, owed, value


def _value_left_out(n: NetReimbursement, value: SkuValue | None, rules: FbaReimbursementRules) -> str | None:
    if not n.record.usd:
        return "reimbursement_not_usd"
    if not n.money_known:
        return "reimbursement_money_unknown"
    if n.record.sku is None:
        return "reimbursement_without_sku"
    if value is None:
        return "no_recorded_value"
    if value.sku != n.record.sku:
        # Matched only under sku_key: if Amazon SKUs are case-sensitive (unverified) this is another product's value.
        return "recorded_value_sku_spelled_differently"
    if not value.usd:
        return "recorded_value_not_usd"
    if value.basis not in rules.value_bases:
        return "value_basis_not_compared"
    return None


def _report_counts(read: ReportRead) -> FbaReportCounts:
    h: FbaReportHeader | None = read.header
    return FbaReportCounts(
        declared=h.row_count if h else None, received=read.received,
        read=read.received - len(read.refused), usable=read.usable, why=read.why,
        period_start=h.period_start if h else None, period_end=h.period_end if h else None,
        left_out=dict(sorted(read.left_out.items())))


def switched_off(why: str, *, client_id: str) -> FbaCoverage:
    """The coverage note when the check did not run at all (switch off): every rule NOT COVERED, nothing read."""
    return FbaCoverage(agent_id=AGENT_ID, client_id=client_id, covered=False, why=why,
                       checks={m: FbaCheckCoverage(covered=False, why=why) for m in NEEDS}, reports={})


def detect(rows: list[FbaRow], *, client_id: str, headers: list[FbaReportHeader],
           rules: FbaReimbursementRules) -> tuple[list[Finding], FbaCoverage]:
    """Run P1-P3 over one exported file. Returns the findings and the coverage note (rules and reports)."""
    reads = read_reports(rows, headers)
    reimbursements = reads[FbaReport.REIMBURSEMENTS]
    nets = net_reimbursements(reimbursements.records, reimbursements.left_out) if reimbursements.usable else []
    results = {
        METHOD_LOST: lost_unreimbursed(reads, nets, client_id, rules),
        METHOD_REFUND: refund_not_returned(reads, nets, client_id, rules),
        METHOD_BELOW: below_recorded_value(reads, nets, client_id, rules),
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
                           reports={k.value: _report_counts(reads[k]) for k in FbaReport})
    findings = [f for r in results.values() for f in r.findings]
    return findings, coverage
