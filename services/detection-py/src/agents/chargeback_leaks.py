"""Chargeback and dispute leaks (Lane O, docs/rr/chargeback-leaks.md): ``chargeback-leaks-v1``.

Input: the ``disputes`` records of a store snapshot (``zbm_schema.chargebacks.DisputeRecord``), the snapshot's
``taken_at`` as ``as_of``. Output: at most ONE finding per order (entity ``order``), chosen by the rules below in
order of precedence; every other dispute on the order is named in the cause as evidence and gets no figure of its own.

Money rules (Andre's, and the AEGIS lessons of Lanes I, J and N):
  - a figure never exceeds money that actually moved: only a LOST chargeback carries one (its disputed amount was
    taken back), and an order's figure is ONE dispute's amount (the largest), never a sum, so two disputes of one
    charge are never counted twice;
  - refunded-and-lost (CB-2) carries NO figure (UNKNOWN; AEGIS round 1, CB-T1): "paid back twice" needs the refund to
    be tied to the disputed charge, and nothing read ties them (no refund line items, no disputed transaction; the
    order's refund total may be for another item, or may even be the chargeback's own debit: unverified). Q-O5 asks
    Andre which evidence would allow a figure;
  - CB-2 never hides a loss that has a figure (CB-T3): a lost chargeback with no evidence sent (CB-1) or item not
    received shipped untracked (CB-3) on the same order is the order's finding, with its figure, and the possible
    double payment is named in its cause without a figure;
  - every figure is ESTIMATED (labels attributed / low): the money moved, but that a response or a tracking number
    would have won it back is an assumption, stated next to the figure;
  - open disputes (a response due or overdue) carry no figure: the outcome is not decided and whether the money was
    withheld is not read (UNKNOWN; the cause states no dollar amount).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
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
        "paid back twice. No figure: the refund is not tied to the disputed charge (refund line items and the "
        "disputed transaction are not read), so it may be for another item, or the order's refund total may include "
        "the chargeback itself (unverified). Reported only when neither the item-not-received rule nor the "
        "lost-uncontested rule applies on the order."),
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
FIGURE_METHODS = ("cb_inr_untracked", "cb_lost_uncontested")
# Rules that report a lost chargeback (with or without a figure): an open dispute on the order is named in the cause.
LOST_METHODS = FIGURE_METHODS + ("cb_refunded_and_lost", "cb_lost_no_amount")


def detect(records: list[DisputeRecord], *, client_id: str, as_of: datetime) -> list[Finding]:
    """At most one finding per order. ``as_of`` must be timezone-aware; a dispute initiated after it is not seen."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    by_order: dict[str, list[DisputeRecord]] = defaultdict(list)
    for r in records:
        if r.initiated_at <= as_of:
            by_order[r.order_id].append(r)
    today = as_of.astimezone(timezone.utc).date()          # the spec's "as_of's UTC date", whatever its offset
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


def _refunded_and_lost(recs: list[DisputeRecord]) -> list[DisputeRecord]:
    """Lost chargebacks on an order whose recorded refund is above zero (CB-2: a possible double payment)."""
    return [r for r in sorted(_lost_chargebacks(recs), key=_sort_key)
            if r.order_refunded_usd is not None and r.order_refunded_usd > 0]


def _choose(recs: list[DisputeRecord]) -> tuple[str, DisputeRecord] | None:
    """(rule, the dispute the order is reported by), by precedence; None when no rule applies.

    The rules that can carry a figure come first (CB-3, then CB-1), so CB-2, which never carries one, can never hide a
    loss that has one (CB-T3); CB-2 is then named in that finding's cause."""
    lost = sorted(_lost_chargebacks(recs), key=_sort_key)
    inr = [r for r in lost if r.reason == DisputeReason.PRODUCT_NOT_RECEIVED and r.fulfilment == Fulfilment.UNTRACKED]
    uncontested = [r for r in lost if r.evidence_sent_on is None]
    with_figure = (("cb_inr_untracked", inr), ("cb_lost_uncontested", uncontested))
    for rule, group in with_figure:         # a rule whose dispute has a USD amount first: a figure is never hidden
        if group and group[0].amount_usd is not None:
            return rule, group[0]
    for rule, group in with_figure + (("cb_refunded_and_lost", _refunded_and_lost(recs)),):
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
    elif rule == "cb_refunded_and_lost":
        figure = None                       # never tied to the disputed charge: no figure (see the module docstring)
    else:
        figure = d.amount_usd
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
                                 f"refund recorded: the customer may have been paid back twice. {_CB2_NO_FIGURE}"),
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
    if rule != "cb_refunded_and_lost" and rule in LOST_METHODS and _refunded_and_lost(recs):
        parts.append("The order also has a refund recorded, so the customer may have been paid back twice. "
                     + _CB2_NO_FIGURE)
    others = sorted((r for r in recs if r.dispute_id != d.dispute_id), key=_sort_key)
    if others:
        named = ", ".join(f"{r.dispute_id} ({r.status.value})" for r in others[:MAX_NAMED_OTHERS])
        more = len(others) - MAX_NAMED_OTHERS
        parts.append(f"Other disputes on this order: {named}" + (f" and {more} more" if more > 0 else "")
                     + "; they are not counted again.")
    due = [r for r in others if r.status == DisputeStatus.NEEDS_RESPONSE and r.evidence_sent_on is None
           and r.evidence_due_by is not None and r.evidence_due_by >= today]
    if due and rule in LOST_METHODS:
        first = min(due, key=lambda r: (r.evidence_due_by, r.dispute_id))
        parts.append(f"Dispute {first.dispute_id} on this order still needs a response by {first.evidence_due_by}.")
    return " ".join(parts)


_CB2_NO_FIGURE = ("No figure is given for that: the refund is not tied to the disputed charge (refund line items and "
                  "the disputed transaction are not read), so it may be for another item. Check the order's refunds "
                  "in Shopify.")


def _reason(d: DisputeRecord) -> str:
    return d.reason.value.replace("_", " ")


def _usd(value: Decimal | None) -> str:
    return f"${format_money(value)}" if value is not None else "no figure"
