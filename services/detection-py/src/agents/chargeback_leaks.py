"""Chargeback and dispute leaks (Lane O, docs/rr/chargeback-leaks.md): ``chargeback-leaks-v1``.

Input: the ``disputes`` records of a store snapshot (``zbm_schema.chargebacks.DisputeRecord``), the snapshot's
``taken_at`` as ``as_of``. Output: at most ONE finding per order (entity ``order``), chosen by the rules below in
order of precedence; every other dispute on the order is named in the cause as evidence and gets no figure of its own.

Money rules (Andre's, and the AEGIS lessons of Lanes I, J and N):
  - a figure never exceeds money that actually moved: only a LOST chargeback carries one (its disputed amount was
    taken back), the refunded-and-lost figure is capped at the order's recorded refund, and an order's figure is ONE
    dispute's amount (the largest), never a sum, so two disputes of one charge are never counted twice;
  - every figure is ESTIMATED (labels attributed / low): the money moved, but that a response or a tracking number
    would have won it back is an assumption, stated next to the figure;
  - open disputes (a response due or overdue) carry no figure: the outcome is not decided and whether the money was
    withheld is not read (UNKNOWN; the cause states no dollar amount).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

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
    new_finding,
)
from zbm_schema.chargebacks import DisputeKind, DisputeReason, DisputeRecord, DisputeStatus, Fulfilment

AGENT_ID = "chargeback-leaks-v1"
NOT_COLLECTED = "not-collected"
MAX_NAMED_OTHERS = 2

_METHODS = {
    "cb_refunded_and_lost": (
        "A chargeback on this order was lost while the order also has a refund recorded: the customer may have been "
        "paid back twice. Figure: the smaller of the lost dispute's amount and the order's recorded refund (the most "
        "that can have been paid twice). Assumes the refund and the chargeback cover the same charge; whether Shopify "
        "or the bank reversed either is not read."),
    "cb_inr_untracked": (
        "A chargeback for item not received was lost on an order whose fulfilments carry no tracking number. Figure: "
        "the lost dispute's amount (the money taken back). Assumes a tracking number would have given evidence to win "
        "it; the bank's decision is not read."),
    "cb_lost_uncontested": (
        "A chargeback was lost and no evidence was ever sent. Figure: the lost dispute's amount (the money taken "
        "back), the most a response could have saved. Assumes a response could have won it; no win rate is read."),
    "cb_lost_no_amount": (
        "A chargeback was lost without evidence, or for item not received without tracking, or on a refunded order, "
        "but its amount is not readable US dollars: no figure."),
    "cb_response_overdue": (
        "A dispute still needs a response, no evidence was sent and its evidence due date has passed: it will likely "
        "be lost by default. No figure: the outcome is not decided yet."),
    "cb_response_due": (
        "A dispute needs a response and no evidence has been sent yet: respond before the due date. No figure: the "
        "outcome is not decided yet."),
}
FIGURE_METHODS = ("cb_refunded_and_lost", "cb_inr_untracked", "cb_lost_uncontested")


def detect(records: list[DisputeRecord], *, client_id: str, as_of: datetime) -> list[Finding]:
    """At most one finding per order. ``as_of`` must be timezone-aware; a dispute initiated after it is not seen."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    by_order: dict[str, list[DisputeRecord]] = defaultdict(list)
    for r in records:
        if r.initiated_at <= as_of:
            by_order[r.order_id].append(r)
    today = as_of.date()
    out: list[Finding] = []
    for order_id in sorted(by_order):
        found = _order_finding(order_id, by_order[order_id], client_id=client_id, today=today)
        if found is not None:
            out.append(found)
    return out


def _sort_key(r: DisputeRecord) -> tuple:
    """Largest amount first, then the earliest initiated, then the id: the choice never depends on input order."""
    return (-(r.amount_usd or Decimal(0)), r.initiated_at, r.dispute_id)


def _lost_chargebacks(recs: list[DisputeRecord]) -> list[DisputeRecord]:
    return [r for r in recs if r.kind == DisputeKind.CHARGEBACK and r.status == DisputeStatus.LOST]


def _choose(recs: list[DisputeRecord]) -> tuple[str, DisputeRecord] | None:
    """(rule, the dispute the order is reported by), by precedence; None when no rule applies."""
    lost = sorted(_lost_chargebacks(recs), key=_sort_key)
    refunded = [r for r in lost if r.order_refunded_usd is not None and r.order_refunded_usd > 0]
    inr = [r for r in lost if r.reason == DisputeReason.PRODUCT_NOT_RECEIVED and r.fulfilment == Fulfilment.UNTRACKED]
    uncontested = [r for r in lost if r.evidence_sent_on is None]
    for rule, group in (("cb_refunded_and_lost", refunded), ("cb_inr_untracked", inr),
                        ("cb_lost_uncontested", uncontested)):
        if group:
            return rule, group[0]
    open_ = sorted((r for r in recs if r.status == DisputeStatus.NEEDS_RESPONSE and r.evidence_sent_on is None),
                   key=lambda r: (r.evidence_due_by or date.max, r.initiated_at, r.dispute_id))
    if open_:
        return "open", open_[0]
    return None


def _order_finding(order_id: str, recs: list[DisputeRecord], *, client_id: str, today: date) -> Finding | None:
    chosen = _choose(recs)
    if chosen is None:
        return None
    rule, d = chosen
    why_no_figure = ""
    if rule == "open":
        overdue = d.evidence_due_by is not None and d.evidence_due_by < today
        rule = "cb_response_overdue" if overdue else "cb_response_due"
        figure = None
    else:
        figure = d.amount_usd
        if figure is not None and rule == "cb_refunded_and_lost":
            figure = min(figure, d.order_refunded_usd)
        if figure is None:
            why_no_figure = _rule_sentence(rule)
            rule = "cb_lost_no_amount"
    cause = _cause(rule, d, figure, recs, today, why_no_figure)
    value = None
    if figure is not None:
        value = LabeledValue(amount_usd=figure, classification=ValueClassification.ATTRIBUTED,
                             confidence=DecisionConfidence.LOW)
    return new_finding(
        client_id=client_id, agent_id=AGENT_ID, entity_type=EntityType.ORDER, entity_id=order_id,
        leak_category=LeakCategory.CHARGEBACK_DISPUTE, customer_id=NOT_COLLECTED,
        cause_certainty=CauseCertainty.NAMED, cause_description=cause, recoverable_value=value,
        evidence_class=EvidenceClass.ESTIMATED if value is not None else EvidenceClass.UNKNOWN,
        methodology_id=rule, methodology=_METHODS[rule])


def _rule_sentence(rule: str) -> str:
    return {"cb_refunded_and_lost": "lost on an order that also has a refund recorded",
            "cb_inr_untracked": "lost for item not received on an order shipped without tracking",
            "cb_lost_uncontested": "lost with no evidence sent"}[rule]


def _cause(rule: str, d: DisputeRecord, figure: Decimal | None, recs: list[DisputeRecord], today: date,
           why_no_figure: str) -> str:
    head = {
        "cb_refunded_and_lost": (f"Chargeback {d.dispute_id} ({_reason(d)}) was lost on an order that also has a "
                                 f"refund recorded: the customer may have been paid back twice. At most "
                                 f"{_usd(figure)} can have been paid twice (the smaller of the lost amount and the "
                                 f"refund). Estimate: assumes the refund and the chargeback cover the same charge."),
        "cb_inr_untracked": (f"Chargeback {d.dispute_id} for item not received was lost; the order was shipped without "
                             f"a tracking number. {_usd(figure)} was taken back. Estimate: assumes a tracking number "
                             f"would have won it. Ship with tracking to answer these disputes."),
        "cb_lost_uncontested": (f"Chargeback {d.dispute_id} ({_reason(d)}) was lost and no evidence was sent. "
                                f"{_usd(figure)} was taken back. Estimate: assumes a response could have won it; it "
                                f"is the most a response could have saved."),
        "cb_lost_no_amount": (f"Chargeback {d.dispute_id} ({_reason(d)}) was {why_no_figure}; its amount is not "
                              f"readable US dollars, so no figure is given."),
        "cb_response_overdue": (f"Dispute {d.dispute_id} ({d.kind.value}, {_reason(d)}) still needs a response and no "
                                f"evidence was sent; the evidence was due {d.evidence_due_by}. It will likely be lost "
                                f"by default."),
        "cb_response_due": (f"Dispute {d.dispute_id} ({d.kind.value}, {_reason(d)}) needs a response and no evidence "
                            f"has been sent; respond by {d.evidence_due_by or 'the due date in Shopify'}."),
    }[rule]
    parts = [head]
    if rule in ("cb_response_due", "cb_response_overdue") and d.reason == DisputeReason.PRODUCT_NOT_RECEIVED \
            and d.fulfilment == Fulfilment.UNTRACKED:
        parts.append("The order was shipped without a tracking number.")
    others = sorted((r for r in recs if r.dispute_id != d.dispute_id), key=_sort_key)
    if others:
        named = ", ".join(f"{r.dispute_id} ({r.status.value})" for r in others[:MAX_NAMED_OTHERS])
        more = len(others) - MAX_NAMED_OTHERS
        parts.append(f"Other disputes on this order: {named}" + (f" and {more} more" if more > 0 else "")
                     + "; they are not counted again.")
    due = [r for r in others if r.status == DisputeStatus.NEEDS_RESPONSE and r.evidence_sent_on is None
           and r.evidence_due_by is not None and r.evidence_due_by >= today]
    if due and rule in FIGURE_METHODS + ("cb_lost_no_amount",):
        first = min(due, key=lambda r: (r.evidence_due_by, r.dispute_id))
        parts.append(f"Dispute {first.dispute_id} on this order still needs a response by {first.evidence_due_by}.")
    return " ".join(parts)


def _reason(d: DisputeRecord) -> str:
    return d.reason.value.replace("_", " ")


def _usd(value: Decimal | None) -> str:
    return f"${format_money(value)}" if value is not None else "no figure"
