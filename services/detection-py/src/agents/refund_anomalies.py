"""
Agent: Refund Anomalies (Lane J, Dec 8 2026). Rules and their reasons: docs/rr/refund-anomalies.md.

Single job: from the refund records a store snapshot carries (``zbm_schema.refunds``), flag refunds that are out
of line with the store's own records. Read-only and deterministic: the same records and rules always give the same
findings. Four rules, each with its own evidence class; figures of different classes are never added together:

  R1 ``refund_sku_rate``  (entity: SKU, ESTIMATED) one SKU's refunded-unit rate far above the rest of the store's.
       Figure: its refunded units at their original unit price x (rate - baseline) / rate, i.e. the refunds above
       what the rest-of-store rate would have given. Assumes the SKU would refund at that rate.
  R2 ``refund_over_items`` (entity: order, ESTIMATED) a refund above the order's item value plus an allowance for
       the shipping and tax the connector does not read. Figure: the excess beyond both, a floor under the stated
       assumption that shipping and tax were at most the allowance.
  R3 ``refund_code_rate`` (entity: discount code, UNKNOWN) the refunded-order rate of orders with one code far above
       that of orders without it. No figure: the refunds it covers are the same money R1 and R2 may already count.
  R4 ``refund_no_units``  (entity: order, OBSERVED) a large refund on an order with no unit refunded or removed:
       money went back and, by the store's own records, every item stayed with the customer. Figure: the refunded
       total, read off the order.

An order gets at most one finding (R2 before R4). Rates are exact fractions; money is Decimal, cent-quantized
half-up once, at the end of each figure.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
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
from zbm_schema.limits import ID_MAX_CHARS, ID_PATTERN
from zbm_schema.refunds import CAPTURED_STATUSES, OrderRefundRecord, RefundAnomalyRules

AGENT_ID = "refund-anomalies-v1"
METHOD_SKU = "refund_sku_rate"
METHOD_OVER = "refund_over_items"
METHOD_CODE = "refund_code_rate"
METHOD_NO_UNITS = "refund_no_units"

METHODOLOGY_SKU = (
    "Units of this SKU refunded (ordered minus current quantity) over units sold, on paid, uncancelled, unedited "
    "orders in the window, against the same rate for every other unit sold. Flagged only above the minimum volumes "
    "and when the rate is at least the set multiple of, and the set points above, the baseline. Figure: refunded "
    "units at original unit price x (rate - baseline) / rate, exact Decimal. ESTIMATED: assumes the SKU would "
    "refund at the rest of the store's rate."
)
METHODOLOGY_SKU_NO_FIGURE = (
    "Units of this SKU refunded (ordered minus current quantity) over units sold, on paid, uncancelled, unedited "
    "orders in the window, against the same rate for every other unit sold. Flagged only above the minimum volumes "
    "and when the rate is at least the set multiple of, and the set points above, the baseline. No figure: the "
    "refunded units' value is zero or beyond the money range."
)
METHODOLOGY_OVER = (
    "Order's refunded total (Shopify totalRefundedSet) minus its item value (each line's quantity x original unit "
    "price, before discounts) minus an allowance for shipping and tax, which the connector does not read: the larger "
    "of a fixed amount and a share of the item value. Exact Decimal. ESTIMATED: a floor of the over-refund only if "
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
    "set share of the item value and the set amount. Figure: the refunded total, read off the order."
)
OVER_ASSUMPTION = ("Assumption: the order's shipping and tax were at most this allowance; the connector does not "
                   "read them.")
PCT = Decimal("0.1")
_ID_RE = re.compile(ID_PATTERN)


@dataclass
class _Tally:
    """Counts for one SKU or one code (or the whole store)."""

    total: int = 0
    hit: int = 0
    value: Decimal = field(default_factory=lambda: Decimal("0.00"))
    spellings: set[str] = field(default_factory=set)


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
    if r.refunded_usd <= 0 or not r.lines_complete or r.edited:
        return None
    with money_context():
        items = r.item_value_usd
        allowance = max(rules.over_refund_allowance_usd, items * rules.over_refund_allowance_pct / 100)
        if r.refunded_usd > items + allowance:
            excess = quantize_money(r.refunded_usd - items - allowance)
            if excess > 0:
                return _over_finding(r, client_id, items, quantize_money(allowance), excess)
            return None
        no_units = all(li.units_refunded_or_removed == 0 for li in r.lines)
        threshold = max(rules.kept_items_min_usd, items * rules.kept_items_min_share_pct / 100)
    if (no_units and items > 0 and _rate_eligible(r) and r.refunded_usd >= threshold):
        return _no_units_finding(r, client_id, items)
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


def _no_units_finding(r: OrderRefundRecord, client_id: str, items: Decimal) -> Finding:
    cause = (f"${format_money(r.refunded_usd)} was refunded on an order whose items cost ${format_money(items)} "
             f"before discounts, and no unit of any line was refunded or removed: by the store's records every item "
             f"stayed with the customer. Why is not in the order data (a goodwill credit, a price adjustment, a "
             f"shipping refund, or an item kept after a complaint).")
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
        entity_type=EntityType.ORDER, entity_id=r.order_id, customer_id="not-collected",
        cause_certainty=CauseCertainty.UNCERTAIN, cause_description=cause,
        recoverable_value=LabeledValue(amount_usd=r.refunded_usd, classification=ValueClassification.OBSERVED,
                                       confidence=DecisionConfidence.LOW),
        evidence_class=EvidenceClass.OBSERVED, methodology_id=METHOD_NO_UNITS, methodology=METHODOLOGY_NO_UNITS)


# ---- R1: refunded-unit rate per SKU ----------------------------------------------------------------------------

def _sku_tallies(records: list[OrderRefundRecord]) -> tuple[dict[str, _Tally], _Tally]:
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
                t.value += li.unit_price_usd * li.units_refunded_or_removed
    return by_sku, store


def _sku_findings(records: list[OrderRefundRecord], client_id: str, rules: RefundAnomalyRules) -> list[Finding]:
    by_sku, store = _sku_tallies(records)
    out: list[Finding] = []
    for sku in sorted(by_sku):
        t = by_sku[sku]
        rest_total, rest_hit = store.total - t.total, store.hit - t.hit
        if t.total < rules.sku_min_units_sold or t.hit < rules.sku_min_units_refunded:
            continue
        if rest_total < rules.sku_baseline_min_units or not _outlier(t.hit, t.total, rest_hit, rest_total, rules):
            continue
        out.append(_sku_finding(sku, t, rest_hit, rest_total, client_id))
    return out


def _sku_finding(sku: str, t: _Tally, rest_hit: int, rest_total: int, client_id: str) -> Finding:
    rate, base = Fraction(t.hit, t.total), Fraction(rest_hit, rest_total)
    share = (rate - base) / rate
    with money_context():
        excess = t.value * share.numerator / share.denominator
    head = (f"SKU {sku}: {t.hit} of {t.total} units sold in the window were refunded ({_pct(rate)}), against "
            f"{_pct(base)} for every other unit the store sold ({rest_hit} of {rest_total}).")
    if not 0 < t.value <= MAX_MONEY or quantize_money(excess) <= 0:
        return new_finding(
            client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
            entity_type=EntityType.SKU, entity_id=entity_id_for(sku), customer_id="not-collected",
            cause_certainty=CauseCertainty.UNCERTAIN, cause_description=head + " No dollar figure is given.",
            evidence_class=EvidenceClass.UNKNOWN, methodology_id=METHOD_SKU, methodology=METHODOLOGY_SKU_NO_FIGURE)
    amount = quantize_money(excess)
    cause = (f"{head} Est. ${format_money(amount)} of the refunds are above what the rest-of-store rate would give "
             f"(the refunded units' original price is ${format_money(quantize_money(t.value))}). Assumption: this SKU "
             f"would refund at the rest of the store's rate. The cause (a defect, a misleading listing, sizing, "
             f"abuse) is not in the order data.")
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, leak_category=LeakCategory.REFUND_ANOMALY,
        entity_type=EntityType.SKU, entity_id=entity_id_for(sku), customer_id="not-collected",
        cause_certainty=CauseCertainty.UNCERTAIN, cause_description=cause,
        recoverable_value=LabeledValue(amount_usd=amount, classification=ValueClassification.ATTRIBUTED,
                                       confidence=DecisionConfidence.LOW),
        evidence_class=EvidenceClass.ESTIMATED, methodology_id=METHOD_SKU, methodology=METHODOLOGY_SKU)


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
