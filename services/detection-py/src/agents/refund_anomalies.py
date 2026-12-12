"""
Agent: Refund Anomalies (Lane J, Dec 8 2026). Rules and their reasons: docs/rr/refund-anomalies.md.

Single job: from the refund records a store snapshot carries (``zbm_schema.refunds``), flag refunds that are out
of line with the store's own records. Read-only and deterministic: the same records and rules always give the same
findings. Four rules, each with its own evidence class; figures of different classes are never added together:

  R1 ``refund_sku_rate``  (entity: SKU, ESTIMATED) one SKU's refunded-unit rate far above the rest of the store's.
       Figure: the money refunded for its units x (rate - baseline) / rate, i.e. the refunds above what the
       rest-of-store rate would have given. Money is credited to a SKU only from the order's refund lines
       (``_attribute``, ADR 0020 amendment of Dec 9 2026: refundLineItems subtotals, never shipping, tax or fees),
       each line at most what its units taken off were paid, each order at most its refund; units taken off with
       nothing refunded count $0. An order whose refund lines were not read gives no money and is disclosed, with
       its refund total. Assumes the SKU would refund at that rate.
  R2 ``refund_over_total`` (entity: order, ESTIMATED) when the order's total was read (totalPriceSet, same
       amendment): a refund above it. Figure: refund - total, exact.
     ``refund_over_items`` (entity: order, ESTIMATED) when it was not: a refund above the order's item value plus an
       allowance for shipping and tax (a fixed amount plus a share of the item value). Figure: the excess beyond
       both, a floor under the stated assumption that shipping and tax were at most the allowance.
  R3 ``refund_code_rate`` (entity: discount code, UNKNOWN) the refunded-order rate of orders with one code far above
       that of orders without it. No figure: the refunds it covers are the same money R1 and R2 may already count.
  R4 ``refund_no_units``  (entity: order, UNKNOWN) a large refund on an order with no unit refunded or removed.
       No figure: without the order's shipping amount (not read) such a refund cannot be told apart from a
       shipping refund (RQ-1 in the doc).

An order gets at most one finding (R2 before R4). R1 never credits the part of an order's refund that R2 counts
as above its total. Rates are exact fractions; money is Decimal, rounded to the cent
half-up once, at the end of each figure, but an R1 figure never above its SKU's attributed money rounded down and an
R2 figure rounded down, so the figures together never exceed the money refunded.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal
from fractions import Fraction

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
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS, ID_MAX_CHARS, ID_PATTERN
from zbm_schema.refunds import CAPTURED_STATUSES, OrderRefundRecord, RefundAnomalyRules, line_has_refund

AGENT_ID = "refund-anomalies-v1"
METHOD_SKU = "refund_sku_rate"
METHOD_OVER = "refund_over_items"
METHOD_OVER_TOTAL = "refund_over_total"
METHOD_CODE = "refund_code_rate"
METHOD_NO_UNITS = "refund_no_units"

METHODOLOGY_SKU = (
    "Units of this SKU refunded (ordered minus current quantity) over units sold, on paid, uncancelled, unedited "
    "orders in the window, against the same rate for every other unit sold, above the minimum volumes, ratio and "
    "gap. Figure: money on its lines from the orders' refund lines (Shopify refundLineItems subtotal less the "
    "refunds' order adjustments; never shipping, tax or fees), per line at most its units' price paid, per order at "
    "most its refund, x (rate - baseline) / rate. Orders whose refund lines were not read give no money; disclosed. "
    "ESTIMATED: assumes the rest-of-store rate."
)
METHODOLOGY_SKU_NO_FIGURE = (
    "Units of this SKU refunded (ordered minus current quantity) over units sold, on paid, uncancelled, unedited "
    "orders in the window, against the same rate for every other unit sold. Flagged only above the minimum volumes "
    "and when the rate is at least the set multiple of, and the set points above, the baseline. No figure: no money "
    "left on these units' refund lines (nothing refunded, or order adjustments took it), refund lines not read so "
    "the money cannot be told apart, a figure below a cent, or a value beyond the money range."
)
# Customer matching on (docs/rr/refund-anomalies.md "Customer matching"): the same rule, with the same-customer step.
METHODOLOGY_SKU_CUSTOMER = (
    "Units of this SKU refunded over units sold (paid, uncancelled, unedited orders) against the rate of every other "
    "unit sold, above the minimum volumes, ratio and gap. Figure: money on its refund lines (less the refunds' order "
    "adjustments; never shipping, tax or fees), per line at most its units' price paid, x (rate - baseline) / rate; "
    "never above the same figure without the SKU's largest refunding customer (matched by a keyed hash of the "
    "customer id). Orders whose refund lines were not read give no money; disclosed. ESTIMATED: assumes the "
    "rest-of-store rate."
)
METHODOLOGY_SKU_NO_FIGURE_CUSTOMER = (
    "Units of this SKU refunded over units sold (paid, uncancelled, unedited orders) against the rate of every other "
    "unit sold, above the minimum volumes, ratio and gap. No figure: no money left on its refund lines, refund lines "
    "not read, a figure below one cent, a value beyond the money range, or, without the SKU's largest refunding "
    "customer (matched by a keyed hash of the customer id), the rate is not an outlier."
)
METHODOLOGY_OVER = (
    "Order's refunded total (Shopify totalRefundedSet) minus its item value (each line's quantity x original unit "
    "price, before discounts) minus an allowance for shipping and tax, which the connector does not read: a fixed "
    "amount plus a share of the item value. Exact Decimal. ESTIMATED: a floor of the over-refund only if "
    "shipping and tax were at most the allowance."
)
METHODOLOGY_CODE = (
    "Orders with this discount code that have any refund, over all paid, uncancelled orders with the code in the "
    "window, against the same rate for orders without it. Flagged only above the minimum volumes and when the rate "
    "is at least the set multiple of, and the set points above, the baseline. No figure: these refunds may be the "
    "same money other refund findings count."
)
METHODOLOGY_NO_UNITS = (
    "Order's refunded total (Shopify totalRefundedSet) on a paid, uncancelled, unedited order where every line's "
    "current quantity equals its ordered quantity (no unit refunded or removed), when the refund is at least the "
    "set share of the item value and the set amount. No figure: the order's shipping amount is not read, so this "
    "cannot be told apart from a shipping refund."
)
METHODOLOGY_OVER_TOTAL = (
    "Order's refunded total (Shopify totalRefundedSet) minus the order's total (Shopify totalPriceSet: items after "
    "discounts, shipping and tax), both read from the order, on an unedited order. Exact Decimal. ESTIMATED until "
    "the field's meaning is checked against Shopify's documentation (ADR 0020 amendment of Dec 9 2026)."
)
OVER_TOTAL_ASSUMPTION = ("Assumption: the order total read is everything the customer was charged on this order "
                         "(the field's meaning is pending a documentation check).")
OVER_ASSUMPTION = ("Assumption: the order's shipping and tax were at most this allowance; the connector does not "
                   "read them.")
PCT = Decimal("0.1")
# Every R1 cause is kept at least this far under the schema's cap (AEGIS rt-gremlin p68, Dec 11 2026: 1,023 of 1,024
# at d8dbb47): a full cause longer than CAUSE_SOFT_MAX_CHARS is given in its compact form, and the compact form (the
# one text not measured before use) is at most CAUSE_SOFT_MAX_CHARS for every combination of disclosures and counts
# far past the route's reach (test_lane_j_leak44.py enumerates every combination).
CAUSE_MARGIN_CHARS = 64
CAUSE_SOFT_MAX_CHARS = CAUSE_DESCRIPTION_MAX_CHARS - CAUSE_MARGIN_CHARS
_ID_RE = re.compile(ID_PATTERN)


@dataclass
class _Tally:
    """Counts for one SKU or one code (or the whole store)."""

    total: int = 0
    hit: int = 0
    # R1: money refunded for this SKU's units, exact, from orders where it can be attributed (``_attribute``)
    value: Fraction = field(default_factory=Fraction)
    attributed_orders: int = 0
    not_attributable: Counter = field(default_factory=Counter)
    # R1 disclosure: the whole refund totals of the orders counted in not_attributable (other lines, shipping and
    # tax included), so the money left out of the figure is stated in dollars, not only as a count
    not_attributable_usd: Fraction = field(default_factory=Fraction)
    spellings: set[str] = field(default_factory=set)
    # RQ-4 disclosure: order adjustments (kept fees, discrepancies) taken off the refund lines of attributed orders
    # AEGIS rt-counterfeit p61: per SKU, what the adjustments took off THIS SKU's lines (never the order's total)
    adjustments_usd: Fraction = field(default_factory=Fraction)
    adjusted_orders: int = 0
    # orders with order adjustments where what came off this SKU's lines was not recorded (no amount is stated)
    adjustments_unrecorded: int = 0
    # Customer matching (switch on only): customer key -> [units sold, units refunded, money credited] for this SKU.
    # In memory only; a key never reaches a finding.
    by_customer: dict = field(default_factory=dict)


def entity_id_for(text: str) -> str:
    """The text itself when it is a valid identifier, else a stable hash of it (store text such as a SKU or a code
    may hold spaces or characters an identifier refuses)."""
    if len(text) <= ID_MAX_CHARS and _ID_RE.fullmatch(text):
        return text
    return "sha256-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:40]


def _pct(rate: Fraction) -> str:
    """A rate as a percent with one decimal, half-up (display only; every comparison uses the exact fraction)."""
    value = (Decimal(rate.numerator) * 100 / Decimal(rate.denominator)).quantize(PCT, ROUND_HALF_UP)
    return f"{value}%"


def _decimal(value: Fraction) -> Decimal:
    """An exact fraction as a Decimal under the money context (50 digits: exact for any value in the money range
    to far below a cent); callers quantize once, at the end."""
    with money_context():
        return Decimal(value.numerator) / Decimal(value.denominator)


def _cents_down(value: Decimal) -> Decimal:
    """Cents, rounded toward zero: a bound built from refunded money never rounds above it (AEGIS Lane J round 2,
    item 2: half-up per SKU let three $0.02 figures exceed $0.05 refunded)."""
    with money_context():
        return quantize_money(value.quantize(Decimal("0.01"), rounding=ROUND_DOWN))


def _outlier(hit: int, total: int, base_hit: int, base_total: int, rules: RefundAnomalyRules) -> bool:
    rate = Fraction(hit, total)
    base = Fraction(base_hit, base_total)
    return rate * 100 >= base * rules.rate_ratio_pct and (rate - base) * 100 >= rules.rate_min_gap_points


def _unique(records: list[OrderRefundRecord]) -> list[OrderRefundRecord]:
    """One record per order id; an exact repeat is dropped, two different records under one id are refused."""
    by_id: dict[str, OrderRefundRecord] = {}
    for r in records:
        prior = by_id.get(r.order_id)
        if prior is None:
            by_id[r.order_id] = r
        elif prior != r:
            raise ValueError(f"two different refund records share order_id {r.order_id[:64]}")
    return [by_id[k] for k in sorted(by_id)]


def _rate_eligible(r: OrderRefundRecord) -> bool:
    return r.financial_status in CAPTURED_STATUSES and not r.cancelled


# ---- R2 and R4: one order at a time ----------------------------------------------------------------------------

def _order_finding(r: OrderRefundRecord, client_id: str, rules: RefundAnomalyRules) -> Finding | None:
    if r.refunded_usd <= 0 or r.edited:
        return None
    if r.order_total_usd is not None and r.refunded_usd > r.order_total_usd:
        # Q-J3 / RQ-2 (ADR 0020 amendment, Dec 9 2026): more refunded than the order's total. Exact, both read.
        with money_context():
            return _over_total_finding(r, client_id, quantize_money(r.refunded_usd - r.order_total_usd))
    if not r.lines_complete:
        return None
    with money_context():
        items = r.item_value_usd
        allowance = rules.over_refund_allowance_usd + items * rules.over_refund_allowance_pct / 100
        # The allowance rule only when the order's total was not read (with it, the rule above is exact).
        if r.order_total_usd is None and r.refunded_usd > items + allowance:
            # Cents toward zero (AEGIS round 2, item 2); refunded and items are whole cents, so the excess shown
            # equals refunded - items - (the allowance rounded up), the text's own arithmetic.
            excess = _cents_down(r.refunded_usd - items - allowance)
            if excess > 0:
                shown = quantize_money(allowance.quantize(Decimal("0.01"), rounding=ROUND_UP))
                return _over_finding(r, client_id, items, shown, excess)
            return None
        no_units = all(li.units_refunded_or_removed == 0 for li in r.lines)
        threshold = max(rules.kept_items_min_usd, items * rules.kept_items_min_share_pct / 100)
    if (no_units and items > 0 and _rate_eligible(r) and r.refunded_usd >= threshold):
        return _no_units_finding(r, client_id)
    return None


def _over_finding(r: OrderRefundRecord, client_id: str, items: Decimal, allowance: Decimal,
                  excess: Decimal) -> Finding:
    cancelled = " The order was cancelled." if r.cancelled else ""
    cause = (f"${format_money(r.refunded_usd)} was refunded on an order whose items cost ${format_money(items)} "
             f"before discounts, tax and shipping: ${format_money(excess)} more than the items plus an allowance of "
             f"${format_money(allowance)} for shipping and tax.{cancelled} {OVER_ASSUMPTION}")
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
        entity_type=EntityType.ORDER, entity_id=r.order_id, customer_id="not-collected",
        cause_certainty=CauseCertainty.NAMED, cause_description=cause,
        recoverable_value=LabeledValue(amount_usd=excess, classification=ValueClassification.ATTRIBUTED,
                                       confidence=DecisionConfidence.MEDIUM),
        evidence_class=EvidenceClass.ESTIMATED, methodology_id=METHOD_OVER, methodology=METHODOLOGY_OVER)


def _over_total_finding(r: OrderRefundRecord, client_id: str, excess: Decimal) -> Finding:
    cancelled = " The order was cancelled." if r.cancelled else ""
    cause = (f"${format_money(r.refunded_usd)} was refunded on an order whose total (items after discounts, "
             f"shipping and tax) was ${format_money(r.order_total_usd)}: ${format_money(excess)} more than the "
             f"customer was charged.{cancelled} {OVER_TOTAL_ASSUMPTION}")
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
        entity_type=EntityType.ORDER, entity_id=r.order_id, customer_id="not-collected",
        cause_certainty=CauseCertainty.NAMED, cause_description=cause,
        recoverable_value=LabeledValue(amount_usd=excess, classification=ValueClassification.ATTRIBUTED,
                                       confidence=DecisionConfidence.MEDIUM),
        evidence_class=EvidenceClass.ESTIMATED, methodology_id=METHOD_OVER_TOTAL, methodology=METHODOLOGY_OVER_TOTAL)


def _no_units_finding(r: OrderRefundRecord, client_id: str) -> Finding:
    # AEGIS (Lane J round 1, item 2): UNKNOWN with no figure. The shipping amount is not read, so a refund with no
    # unit returned cannot be told apart from a shipping refund; the amount stays in the order record, not here.
    cause = ("Refund with no units returned: this order has a refund at or above the check's threshold (a share "
             "of its item value), and no unit of any line was refunded or removed. No dollar figure: the order's "
             "shipping charge is not read, so this cannot be told apart from a shipping refund. Other possible "
             "reasons (a goodwill credit, a price adjustment, an item kept after a complaint) are not in the order "
             "data either.")
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
        entity_type=EntityType.ORDER, entity_id=r.order_id, customer_id="not-collected",
        cause_certainty=CauseCertainty.UNCERTAIN, cause_description=cause,
        evidence_class=EvidenceClass.UNKNOWN, methodology_id=METHOD_NO_UNITS, methodology=METHODOLOGY_NO_UNITS)


# ---- R1: refunded-unit rate per SKU ----------------------------------------------------------------------------

# Why an order's refund gives a SKU no money (AEGIS Lane J round 3, the High): money is credited to a SKU only from
# the order's refund lines (refundLineItems, ADR 0020 amendment of Dec 9 2026), which carry the money refunded for
# each line's units and never shipping, tax or fees. Without them the order's refund total cannot be split, so the
# order gives no money (the old rule that credited a SKU when the order's total landed in its price window took
# shipping refunds and kept fees for the SKU's money). Short labels, in the finding text; the doc gives each in full.
# "not read or not usable" (AEGIS rt-counterfeit p66, Dec 11 2026): a record says only refund_lines_read false, which
# is also what the connector writes when the lines WERE read but a sum is beyond the money range (the sync's
# coverage counts tell the two apart: orders_refunded_lines_not_read / orders_refunded_lines_beyond_range).
NOT_ATTRIBUTABLE = {
    "refund_lines_not_read": "refund lines not read or not usable",
    "line_refunds_above_order_refund": "refund lines above the order's refund",
}


@dataclass(frozen=True)
class _Attribution:
    """What one order's refund says about the SKUs of its refunded lines."""

    skus: frozenset[str]                       # named SKUs with units taken off or money refunded (empty: none)
    values: dict[str, Fraction]                # money credited to each SKU (empty when a reason is given)
    reason: str | None                         # a NOT_ATTRIBUTABLE key, or None when attributed (including $0)
    order_refund: Fraction = Fraction(0)       # the order's whole refund total (for the disclosure only)

    @property
    def value(self) -> Fraction:
        return sum(self.values.values(), Fraction(0))


def _order_cap(r: OrderRefundRecord) -> Fraction:
    """The most money R1 may credit from one order: what was refunded on it, and never the part R2 already counts
    as refunded above the order's total."""
    cap = Fraction(r.refunded_usd)
    if r.order_total_usd is not None:
        cap = min(cap, Fraction(r.order_total_usd))
    return cap


def _attribute(r: OrderRefundRecord, rules: RefundAnomalyRules | None = None) -> _Attribution:
    """Credit each SKU with the money refunded on its own lines, read from the order's refund lines: per line the
    smaller of its refund lines' subtotal and what the units taken off it were paid (net of the line's discounts).
    Shipping, tax and fees are never on a refund line, so they are never credited. The order's credits together
    never exceed its refund (or its total, when read); if the lines say more and more than one SKU is credited, the
    order gives no money (which SKU got less cannot be told). Without refund lines no money is credited, and the
    order is counted, with its refund total, in the finding's disclosure. Units taken off with nothing refunded
    (an exchange, a removal) are $0. ``rules`` is unused (kept so callers of the round-3 signature still run)."""
    del rules
    off = [li for li in r.lines if li.units_refunded_or_removed > 0]
    named = frozenset(li.sku for li in off if li.sku)
    refunded = Fraction(r.refunded_usd)
    if refunded == 0:
        return _Attribution(named, {}, None)
    if not r.refund_lines_read:
        return _Attribution(named, {}, "refund_lines_not_read" if off else None, refunded)
    values: dict[str, Fraction] = {}
    for li in r.lines:
        sub = Fraction(li.refunded_subtotal_usd)
        if sub <= 0:
            continue
        paid_off = li.net_unit_price_usd * li.units_refunded_or_removed
        values[li.sku] = values.get(li.sku, Fraction(0)) + min(sub, paid_off)
    skus = named | frozenset(k for k, v in values.items() if k and v > 0)
    credited = {k: v for k, v in values.items() if v > 0}
    total = sum(credited.values(), Fraction(0))
    cap = _order_cap(r)
    if total > cap:
        if len(credited) != 1:
            return _Attribution(skus, {}, "line_refunds_above_order_refund", refunded)
        credited = {k: cap for k in credited}
    # An unnamed line's money is never a SKU's (it stays in the order's refund, not in any SKU figure).
    return _Attribution(skus, {k: v for k, v in credited.items() if k}, None)


def _adjusted_by_sku(r: OrderRefundRecord) -> tuple[dict[str, Fraction], frozenset[str]]:
    """RQ-4 disclosure for one order: ({SKU: money the order adjustments took off its lines}, SKUs whose amount was not
    recorded). From ``refund_adjustment_lines`` when every entry is one the current connector would write
    (``_entry_within_line``) and no SKU's amount is above ``_statement_cap``. A SKU's amount from one order is never
    above the record's own refund_adjustments_usd (AEGIS rt-gremlin p64): two lines of one SKU in one refund (each
    bearing the whole adjustment), or an entry above it (the d8dbb47 connector wrote one for a line named twice in a
    refund, AEGIS rt-revenant p102), are stated as the record's amount, as the current connector writes them. Not
    recorded (no amount stated; every named line with units or money off is counted): no per-line list, with one line
    or several (AEGIS rt-revenant p67: a single line's refund lines can be floored at $0.00, so the record's total can
    exceed what came off it), or a list naming a line with no refund (a d8dbb47 record, p102: which line bore the
    adjustment is then unknown; the current connector writes no list for that shape), an entry whose line would hold
    more than its value after discounts (p101/p106), or a SKU amount above the order's refund total or order total
    (p107)."""
    if r.refund_adjustments_usd is None or r.refund_adjustments_usd <= 0:
        return {}, frozenset()
    entries = r.refund_adjustment_lines
    if entries is not None and all(_entry_within_line(r, a) for a in entries):
        total = Fraction(r.refund_adjustments_usd)
        out: dict[str, Fraction] = {}
        for a in entries:
            sku = r.lines[a.line].sku
            if sku:
                out[sku] = min(out.get(sku, Fraction(0)) + Fraction(a.usd), total)
        if all(v <= _statement_cap(r) for v in out.values()):
            return out, frozenset()
    return {}, frozenset(li.sku for li in r.lines if li.sku and line_has_refund(li))


def _entry_within_line(r: OrderRefundRecord, a) -> bool:
    """A per-line entry the current connector would also write: on a line with units or money refunded, and with
    what stayed on the line at most the line's value after its discounts (AEGIS rt-gremlin p101; rt-revenant p106:
    records the d8dbb47 / bd3bd3e connectors wrote for refund lines above the line's value are read as today's
    connector writes them, 'not recorded', never refused). The price after discounts is what the connector reads
    (originalUnitPriceSet less discountAllocations)."""
    li = r.lines[a.line]
    left = Fraction(li.refunded_subtotal_usd or 0)
    return line_has_refund(li) and Fraction(a.usd) + left <= Fraction(li.net_value_usd)


def _statement_cap(r: OrderRefundRecord) -> Fraction:
    """The most a SKU's stated adjustment from one order may be (AEGIS rt-gremlin p107): the order's refund total and,
    when read, the order's total. Above it the order is 'not recorded' (no amount), never a clamped amount: a fee
    larger than the money given back is a real shape (the $0.00 floor), and stating less than the record says would
    be as untrue as stating more. These caps bind a forger who lifts the record's prices (fields the figure does not
    use); a forger who also lifts refunded_usd and, when the record carries one, order_total_usd (with no order total,
    refunded_usd alone) is not bound by anything in the record. The cap applies per SKU, so one order's refund total
    can be stated once for each of its SKUs (disclosed limit: only a signed snapshot closes it, Q-J44-2 / Q-J47-3)."""
    cap = Fraction(r.refunded_usd)
    if r.order_total_usd is not None:
        cap = min(cap, Fraction(r.order_total_usd))
    return cap


def _sku_tallies(records: list[OrderRefundRecord],
                 rules: RefundAnomalyRules) -> tuple[dict[str, _Tally], _Tally]:
    by_sku: dict[str, _Tally] = {}
    store = _Tally()
    for r in records:
        if not (_rate_eligible(r) and r.lines_complete and not r.edited):
            continue
        for li in r.lines:
            if li.quantity <= 0:
                continue
            store.total += li.quantity
            store.hit += li.units_refunded_or_removed
            if li.sku:
                t = by_sku.setdefault(li.sku, _Tally())
                t.total += li.quantity
                t.hit += li.units_refunded_or_removed
                if r.customer_key is not None:
                    cu = t.by_customer.setdefault(r.customer_key, [0, 0, Fraction(0)])
                    cu[0] += li.quantity
                    cu[1] += li.units_refunded_or_removed
        a = _attribute(r)
        adjusted, unrecorded = _adjusted_by_sku(r)
        for sku in sorted(a.skus | (frozenset(adjusted) if a.reason is None else frozenset())):
            t = by_sku.get(sku)
            if t is None:
                continue
            if a.reason is not None:
                t.not_attributable[a.reason] += 1
                t.not_attributable_usd += a.order_refund
                continue
            if adjusted.get(sku, 0) > 0:
                t.adjustments_usd += adjusted[sku]
                t.adjusted_orders += 1
            elif sku in unrecorded:
                t.adjustments_unrecorded += 1
            if a.values.get(sku, 0) > 0:
                t.value += a.values[sku]
                t.attributed_orders += 1
                if r.customer_key is not None and r.customer_key in t.by_customer:
                    t.by_customer[r.customer_key][2] += a.values[sku]
    return by_sku, store


def _sku_findings(records: list[OrderRefundRecord], client_id: str, rules: RefundAnomalyRules) -> list[Finding]:
    by_sku, store = _sku_tallies(records, rules)
    out: list[Finding] = []
    for sku in sorted(by_sku):
        t = by_sku[sku]
        rest_total, rest_hit = store.total - t.total, store.hit - t.hit
        if t.total < rules.sku_min_units_sold or t.hit < rules.sku_min_units_refunded:
            continue
        if rest_total < rules.sku_baseline_min_units or not _outlier(t.hit, t.total, rest_hit, rest_total, rules):
            continue
        out.append(_sku_finding(sku, t, rest_hit, rest_total, client_id, _one_customer(t, rest_hit, rest_total, rules)))
    return out


@dataclass(frozen=True)
class _OneCustomer:
    """R1 same-customer step: the SKU's refunds with its largest refunding customer left out."""

    units_refunded: int                 # that customer's refunded units of this SKU
    still_outlier: bool                 # the rest of the SKU's units still pass every R1 threshold
    value: Fraction                     # the money credited without that customer
    share: Fraction                     # (rate - baseline) / rate without that customer (0 when not an outlier)


def _without(t: _Tally, units: int, hit: int, value: Fraction, rest_hit: int, rest_total: int,
             rules: RefundAnomalyRules) -> _OneCustomer:
    """The SKU's tally with one customer's units and money taken out."""
    total, left = t.total - units, t.hit - hit
    still = (total >= rules.sku_min_units_sold and left >= rules.sku_min_units_refunded
             and _outlier(left, total, rest_hit, rest_total, rules))
    share = Fraction(0)
    if still:
        rate = Fraction(left, total)
        share = (rate - Fraction(rest_hit, rest_total)) / rate
    return _OneCustomer(units_refunded=hit, still_outlier=still, value=max(t.value - value, Fraction(0)), share=share)


def _figure_without(c: _OneCustomer) -> Decimal:
    """The SKU's figure worked without that customer, exactly as ``_sku_finding`` caps it; 0 means no figure."""
    if not c.still_outlier or not 0 < c.value <= Fraction(MAX_MONEY):
        return Decimal(0)
    return min(quantize_money(_decimal(c.value * c.share)), _cents_down(_decimal(c.value)))


def _one_customer(t: _Tally, rest_hit: int, rest_total: int, rules: RefundAnomalyRules) -> _OneCustomer | None:
    """Customer matching (switch on only; docs/rr/refund-anomalies.md "Customer matching"). When one customer, matched
    across orders by the keyed hash of the store's customer id, refunded at least two of the SKU's units, the SKU's
    rate may be that customer's choice (a bulk or repeat return) rather than the SKU's. The figure is then worked
    again without that customer's units and money, and the smaller of the two is used; if without them the SKU is no
    longer an outlier, no figure is given. This only ever lowers or removes a figure. Guest orders (no customer) are
    never matched to each other. The largest refunding customer is the one with the most refunded units of the SKU.
    Ties (AEGIS rt-counterfeit p62, Dec 11 2026): every tied customer is tried, and the one whose removal gives the
    lowest figure is used (no figure is the lowest; at an equal figure, 'not an outlier' before 'still an outlier',
    then the lower exact amount), then the first by key. So the step always gives the lowest figure any tied choice
    would give."""
    tied: list[tuple[str, int, int, Fraction]] = []
    for key in sorted(t.by_customer):
        units, hit, value = t.by_customer[key]
        if hit < 2:
            continue                    # one refunded unit is not a pattern (a bulk or repeat return needs two)
        if tied and hit < tied[0][2]:
            continue
        if tied and hit > tied[0][2]:
            tied = []
        tied.append((key, units, hit, value))
    best = None
    for _key, units, hit, value in tied:            # sorted by key: the first of equal candidates is kept
        c = _without(t, units, hit, value, rest_hit, rest_total, rules)
        rank = (_figure_without(c), c.still_outlier, c.value * c.share)
        if best is None or rank < best[0]:
            best = (rank, c)
    return None if best is None else best[1]


def _customer_text(c: _OneCustomer, refunded: int, *, figure: bool = True, compact: bool = False) -> str:
    """No key, no name, no amount: counts only (the key never leaves the records). ``figure``: the finding carries a
    figure; without one, 'the figure leaves them out' is never said (AEGIS rt-counterfeit p66, Dec 11 2026)."""
    if compact:
        return (f" One customer (not named) has {c.units_refunded} of the {refunded} refunded units; "
                + ("the figure leaves them out." if c.still_outlier else "without them no outlier."))
    head = (f" One customer (matched by a keyed hash of the customer id, not named) accounts for {c.units_refunded} "
            f"of the {refunded} refunded units")
    if not c.still_outlier:
        return head + "; without them the rate is not an outlier."
    if not figure:
        return head + "; without them the rate is still an outlier."
    return head + "; the figure leaves them out."


def _not_attributable_text(t: _Tally, *, dollars: bool, compact: bool = False) -> str:
    """The disclosure of the orders left out of the figure. With ``dollars`` (a finding that carries a figure) it
    states their refund totals; a finding with no figure states no dollar amount at all (hallucination rule)."""
    if not t.not_attributable:
        return ""
    n = sum(t.not_attributable.values())
    why = "; ".join(f"{NOT_ATTRIBUTABLE[key]}: {count}" for key, count in sorted(t.not_attributable.items()))
    text = (f" {n} order{'s' if n != 1 else ''} with this SKU's units taken off {'are' if n != 1 else 'is'} not in "
            f"any figure: the money refunded on its lines cannot be told apart ({why})")
    if not dollars:
        return text + "."
    usd = format_money(_cents_down(_decimal(t.not_attributable_usd)))
    if compact:                         # only on a finding with a figure whose full text is too long
        return f" {n} more order{'s' if n != 1 else ''} not in any figure ({why}): ${usd} refunded (whole orders)."
    return (text + f"; {'their refunds total' if n != 1 else 'its refund totals'} ${usd} "
            f"(whole orders: other lines, shipping and tax included).")


def _adjustments_text(t: _Tally, *, compact: bool = False) -> str:
    """RQ-4 disclosure, on a finding with a figure only (it states dollars): what the adjustments took off THIS
    SKU's refund lines (AEGIS rt-counterfeit p61), and how many orders' amounts were not recorded (no amount)."""
    text = ""
    if t.adjustments_usd > 0:
        usd = format_money(_cents_down(_decimal(t.adjustments_usd)))
        text = (f" Kept fees or discrepancies off this SKU's lines on {t.adjusted_orders} orders: ${usd}."
                if compact else
                f" Order adjustments (fees or discrepancies kept) on {t.adjusted_orders} of these orders' refunds, "
                f"${usd}, were taken off their refund lines first. That is the amount off this SKU's lines (an "
                f"adjustment comes off every line of its refund).")
    if t.adjustments_unrecorded:
        n = t.adjustments_unrecorded
        text += (f" On {n} more, not recorded." if compact else
                 f" On {n} more of these orders, order adjustments came off refund lines; how much came off this "
                 f"SKU's lines was not recorded.")
    return text


def _compact_cause(sku: str, t: _Tally, rest_hit: int, rest_total: int, amount: Decimal,
                   one: _OneCustomer | None) -> str:
    """Only with the RQ-4 / customer disclosures on a long SKU and large counts: the same counts, figures and
    disclosures in fewer words (the methodology states the refund-line rule). At most CAUSE_SOFT_MAX_CHARS."""
    rate, base = Fraction(t.hit, t.total), Fraction(rest_hit, rest_total)
    orders = f"{t.attributed_orders} order{'s' if t.attributed_orders != 1 else ''}"
    return (f"SKU {sku}: {t.hit} of {t.total} units refunded ({_pct(rate)}); rest of store {_pct(base)} "
            f"({rest_hit} of {rest_total}). Est. ${format_money(amount)} above the rest-of-store rate. Refunded "
            f"on {orders}: at most ${format_money(_cents_down(_decimal(t.value)))} (price paid)."
            f"{_not_attributable_text(t, dollars=True, compact=True)}{_adjustments_text(t, compact=True)}"
            f"{_customer_text(one, t.hit, compact=True) if one is not None else ''}"
            f" Assumes the rest-of-store rate; the cause is not in the order data.")


def _sku_finding(sku: str, t: _Tally, rest_hit: int, rest_total: int, client_id: str,
                 one: _OneCustomer | None = None) -> Finding:
    rate, base = Fraction(t.hit, t.total), Fraction(rest_hit, rest_total)
    share = (rate - base) / rate
    head = (f"SKU {sku}: {t.hit} of {t.total} units sold in the window were refunded ({_pct(rate)}), against "
            f"{_pct(base)} for every other unit the store sold ({rest_hit} of {rest_total}).")
    amount = Decimal(0)
    # AEGIS rt-gremlin p20: a disclosed sum beyond the money range cannot be stated, so this SKU gets no figure (said
    # so) instead of the whole store's batch being refused.
    beyond = t.value > Fraction(MAX_MONEY) or t.adjustments_usd > Fraction(MAX_MONEY) or \
        t.not_attributable_usd > Fraction(MAX_MONEY)
    if not beyond and 0 < t.value:
        # Half-up to the cent, but never above the attributed money rounded down: each order's money is credited to
        # one SKU at most, so the figures together never exceed the money refunded (AEGIS round 2, item 2).
        amount = min(quantize_money(_decimal(t.value * share)), _cents_down(_decimal(t.value)))
    if one is not None and amount > 0:
        # Customer matching: never above the figure worked without the largest refunding customer.
        amount = min(amount, _figure_without(one))
    customer = _customer_text(one, t.hit, figure=amount > 0) if one is not None else ""
    if amount <= 0:
        unattributed = _not_attributable_text(t, dollars=False)
        if beyond:
            nothing = (" The money refunded for these units, or a sum disclosed with it (order adjustments, orders "
                       "left out), is beyond the money range, so it cannot be stated.")
            if t.not_attributable:
                unattributed = unattributed + nothing
        elif t.not_attributable or (one is not None and not one.still_outlier):
            nothing = ""
        elif one is not None and t.value > 0:
            nothing = " Without that customer the money refunded for these units gives no figure of a cent or more."
        elif t.value == 0 and t.adjusted_orders:
            nothing = (" After the order adjustments on their refunds (a fee or discrepancy the store kept, or "
                       "another adjustment) were taken off the refund lines, no money is left to credit.")
        elif t.value == 0 and t.adjustments_unrecorded:
            nothing = (" No money is left on these units' refund lines (an exchange, a removal, or order "
                       "adjustments taken off them; how much they took was not recorded).")
        elif t.value > 0:
            # MUT-J-BUG-1: money was refunded, but the figure rounds below a cent; never say nothing was refunded.
            nothing = " The money refunded for these units gives a figure below one cent."
        else:
            nothing = " No money was refunded for these units (exchanges or removals)."
        return new_finding(
            client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
            entity_type=EntityType.SKU, entity_id=entity_id_for(sku), customer_id="not-collected",
            cause_certainty=CauseCertainty.UNCERTAIN,
            cause_description=head + " No dollar figure is given." + (unattributed or nothing) + customer,
            evidence_class=EvidenceClass.UNKNOWN, methodology_id=METHOD_SKU,
            methodology=METHODOLOGY_SKU_NO_FIGURE if one is None else METHODOLOGY_SKU_NO_FIGURE_CUSTOMER)
    unattributed = _not_attributable_text(t, dollars=True)
    orders = f"{t.attributed_orders} order{'s' if t.attributed_orders != 1 else ''}"
    paid = f"at most the price paid: ${format_money(_cents_down(_decimal(t.value)))}.{unattributed}"
    lead = (f"{head} Est. ${format_money(amount)} of the refunds are above what the rest-of-store rate would give. "
            f"Refunded for these units on {orders}, from the orders' refund lines (never shipping, tax or fees), "
            f"{paid}")
    cause = (f"{lead}{_adjustments_text(t)}{customer} Assumption: this SKU would refund at the rest of the store's "
             f"rate. The cause (a defect, a misleading listing, sizing, abuse) is not in the order data.")
    if len(cause) > CAUSE_SOFT_MAX_CHARS:
        cause = _compact_cause(sku, t, rest_hit, rest_total, amount, one)
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
        entity_type=EntityType.SKU, entity_id=entity_id_for(sku), customer_id="not-collected",
        cause_certainty=CauseCertainty.UNCERTAIN, cause_description=cause,
        recoverable_value=LabeledValue(amount_usd=amount, classification=ValueClassification.ATTRIBUTED,
                                       confidence=DecisionConfidence.LOW),
        evidence_class=EvidenceClass.ESTIMATED, methodology_id=METHOD_SKU,
        methodology=METHODOLOGY_SKU if one is None else METHODOLOGY_SKU_CUSTOMER)


# ---- R3: refunded-order rate per discount code ----------------------------------------------------------------

def _code_findings(records: list[OrderRefundRecord], client_id: str, rules: RefundAnomalyRules) -> list[Finding]:
    by_code: dict[str, _Tally] = {}
    store = _Tally()
    for r in records:
        if not (_rate_eligible(r) and r.codes_complete):
            continue
        refunded = 1 if r.refunded_usd > 0 else 0
        store.total += 1
        store.hit += refunded
        # RF-1 (tester, round 1): one order counts once per code, however many spellings of it the record lists
        spellings: dict[str, set[str]] = {}
        for code in r.codes:
            spellings.setdefault(code.casefold(), set()).add(code)
        for key, written in spellings.items():
            t = by_code.setdefault(key, _Tally())
            t.total += 1
            t.hit += refunded
            t.spellings |= written
    out: list[Finding] = []
    for key in sorted(by_code):
        t = by_code[key]
        rest_total, rest_hit = store.total - t.total, store.hit - t.hit
        if t.total < rules.code_min_orders or t.hit < rules.code_min_refunded_orders:
            continue
        if rest_total < rules.code_baseline_min_orders or not _outlier(t.hit, t.total, rest_hit, rest_total, rules):
            continue
        rate, base = Fraction(t.hit, t.total), Fraction(rest_hit, rest_total)
        cause = (f"Discount code {min(t.spellings)}: {t.hit} of {t.total} paid orders with it in the window have a "
                 f"refund ({_pct(rate)}), against {_pct(base)} of orders without it ({rest_hit} of {rest_total}). "
                 f"No dollar figure: these refunds may be counted by the store's other refund findings. The cause "
                 f"(a leaked code, a promotion that attracts returners, a mismatched offer) is not in the order data.")
        out.append(new_finding(
            client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
            entity_type=EntityType.DISCOUNT_CODE, entity_id=entity_id_for(key), customer_id="not-collected",
            cause_certainty=CauseCertainty.UNCERTAIN, cause_description=cause, evidence_class=EvidenceClass.UNKNOWN,
            methodology_id=METHOD_CODE, methodology=METHODOLOGY_CODE))
    return out


def detect(records: list[OrderRefundRecord], *, client_id: str,
           rules: RefundAnomalyRules | None = None) -> list[Finding]:
    """Every refund-anomaly finding in one store's records (the whole read is one batch: the rates need it)."""
    rules = rules if rules is not None else RefundAnomalyRules()
    unique = _unique(records)
    findings = [f for r in unique if (f := _order_finding(r, client_id, rules)) is not None]
    findings += _sku_findings(unique, client_id, rules)
    findings += _code_findings(unique, client_id, rules)
    return findings
