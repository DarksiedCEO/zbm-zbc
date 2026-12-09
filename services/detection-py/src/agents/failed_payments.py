"""
Agent: Failed and Unpaid Payments (docs/rr/failed-payments.md)
Single job: flag orders whose payment never completed — an authorization
left uncaptured, an order left pending or partly paid, an authorization
that expired or was voided — and that the customer did not complete again
with a paid re-order of the same items soon after.

Read-only, from the store connector's payment-state records (built only
when RR_STORE_PAYMENT_CHECKS_ENABLED=1). Deterministic: the scan's
``as_of`` (the snapshot's taken_at) is passed in, never read from a clock.

Purchase intents (AEGIS r1): same-items attempts are grouped by the store
connector; at most one finding per intent, about its latest attempt, and
none when a paid attempt was matched to it (``intent_role``).

Evidence (ADR 0001 "Evidence class and methodology"):
  - FP-1, an uncaptured authorization: OBSERVED. The figure is the order's
    merchandise amount after the discounts Shopify recorded, read off the
    order with exact Decimal arithmetic; capturing it is a step the merchant
    controls. No figure (UNKNOWN) when the amount is not exact, or when the
    authorization is older than ``authorized_observed_max_age_days`` (it has
    likely lapsed; recapture is not assumed).
  - FP-2..FP-5: UNKNOWN. What comes back depends on the customer paying
    again, which nothing in the data measures; the order value is a ceiling,
    not a recoverable amount, so no figure is claimed or written.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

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
from zbm_schema.payments import FailedPaymentRules, IntentRole, OrderPaymentState, PaymentState

AGENT_ID = "failed-payments-v1"
CUSTOMER_NOT_COLLECTED = "not-collected"  # the store connector collects no customer (ADR 0020 section 6)
DEFAULT_RULES = FailedPaymentRules()

METHOD_AUTH_NET = (
    "fp_auth_uncaptured",
    "Observed: the order's line prices times quantities minus the discounts the store recorded (which may include "
    "shipping discounts), exact Decimal arithmetic on the order's own records. Shipping and any tax added on top are "
    "not read, so the figure is at most the authorized amount. One figure per purchase: repeated attempts with the "
    "same items count once. Recoverable by capturing the authorization before the payment provider lets it lapse.",
)
METHOD_AUTH_LAPSED = (
    "fp_auth_likely_lapsed",
    "No dollar figure: the authorization is older than the age up to which an uncaptured authorization is treated "
    "as still capturable (authorizations commonly last about 7 days; the provider sets the period), so it has likely "
    "lapsed and recapture is not assumed.",
)
METHOD_AUTH_NO_FIGURE = (
    "fp_auth_no_exact_amount",
    "No dollar figure: the order was edited, refunded, has lines removed or more lines than were read, or its money "
    "could not be read exactly, so its uncaptured amount cannot be stated from the records read.",
)
METHOD_NO_FIGURE = {
    PaymentState.PENDING: (
        "fp_pending_unpaid",
        "No dollar figure: whether the customer would still pay a pending order is not in the data. The order's "
        "value is the ceiling of the opportunity, not a recoverable amount.",
    ),
    PaymentState.PARTIALLY_PAID: (
        "fp_partial_balance",
        "No dollar figure: the outstanding balance is not read from the store (it needs a query change, proposed in "
        "docs/rr/failed-payments.md), and whether the customer would pay it is not in the data.",
    ),
    PaymentState.EXPIRED: (
        "fp_auth_expired",
        "No dollar figure: the authorization lapsed, so collecting needs the customer to pay again, and how often "
        "that succeeds is not in the data. The order's value is a ceiling, not a recoverable amount.",
    ),
    PaymentState.VOIDED: (
        "fp_auth_voided",
        "No dollar figure: a voided authorization is often deliberate (fraud, stock-out), and collecting needs the "
        "customer to pay again; neither is in the data.",
    ),
}


def _days(delta: timedelta) -> int:
    """Whole days, rounded down (a negative delta gives a negative number)."""
    return delta // timedelta(days=1)


def _min_age_days(state: PaymentState, rules: FailedPaymentRules) -> int:
    if state == PaymentState.AUTHORIZED:
        return rules.authorized_min_age_days
    if state in (PaymentState.PENDING, PaymentState.PARTIALLY_PAID):
        return rules.pending_min_age_days
    return rules.reorder_window_days      # EXPIRED, VOIDED: the customer had the whole window to re-order


def _reordered(p: OrderPaymentState, rules: FailedPaymentRules) -> bool:
    """A paid attempt completed this order's purchase intent (matched one-to-one by the store connector), or, for a
    hand-built record, a paid order with the same items was created within the re-order window after this one."""
    if p.intent_role == IntentRole.COMPLETED_BY_PAID:
        return True
    paid = p.same_items_paid_at
    return paid is not None and paid <= p.placed_at + timedelta(days=rules.reorder_window_days)


def _observed_window_open(p: OrderPaymentState, as_of: datetime, rules: FailedPaymentRules) -> bool:
    """The authorization is young enough that capturing it is still assumed possible (exact time, inclusive)."""
    return as_of - p.placed_at <= timedelta(days=rules.authorized_observed_max_age_days)


def _cause(p: OrderPaymentState, age_days: int, amount: str | None, *, lapsed: bool) -> str:
    placed = p.placed_at.astimezone(timezone.utc).date().isoformat()
    when = f"placed {placed} UTC, {age_days} days before the store read"
    no_reorder = "no paid order of the same items was matched to this purchase"
    if p.intent_role == IntentRole.LATEST_ATTEMPT:
        no_reorder += " (the latest of several attempts with the same items; reported once for all of them)"
    if p.financial_status == PaymentState.AUTHORIZED:
        if lapsed:
            return (f"Payment authorized but never captured ({when}); {no_reorder}. "
                    "Authorization likely expired; recapture not assumed, so no recoverable amount is claimed.")
        text = (f"Payment authorized but never captured ({when}); {no_reorder}. "
                "An authorization lapses after a period the payment provider sets; capturing it before then "
                "collects the payment.")
        if amount is not None:
            text += (f" Uncaptured merchandise amount after recorded order discounts (may include shipping "
                     f"discounts): ${amount}, at most the authorized amount.")
        return text
    if p.financial_status == PaymentState.PENDING:
        return (f"Order still waiting for payment ({when}); {no_reorder}. "
                "No recoverable amount is claimed.")
    if p.financial_status == PaymentState.PARTIALLY_PAID:
        return (f"Order only partly paid ({when}); the balance was never collected and {no_reorder}. "
                "The balance is not read from the store, so no amount is claimed.")
    if p.financial_status == PaymentState.EXPIRED:
        return (f"Payment authorization expired without being captured ({when}); the order was not cancelled and "
                f"{no_reorder}. No recoverable amount is claimed.")
    return (f"Payment authorization voided on an order that was not cancelled ({when}); {no_reorder}. "
            "A void is often deliberate, so this needs a look before any action. No recoverable "
            "amount is claimed.")


def _finding(p: OrderPaymentState, *, client_id: str, age_days: int, lapsed: bool) -> Finding:
    authorized = p.financial_status == PaymentState.AUTHORIZED
    observed = authorized and not lapsed and p.merchandise_net_usd is not None
    if observed:
        method_id, method = METHOD_AUTH_NET
        value = LabeledValue(amount_usd=p.merchandise_net_usd, classification=ValueClassification.OBSERVED,
                             confidence=DecisionConfidence.MEDIUM)
        amount = format_money(p.merchandise_net_usd)
    else:
        if authorized:
            method_id, method = METHOD_AUTH_LAPSED if lapsed else METHOD_AUTH_NO_FIGURE
        else:
            method_id, method = METHOD_NO_FIGURE[p.financial_status]
        value, amount = None, None
    certainty = CauseCertainty.UNCERTAIN if p.financial_status == PaymentState.VOIDED else CauseCertainty.NAMED
    return new_finding(
        client_id=client_id,
        agent_id=AGENT_ID,
        leak_category=LeakCategory.FAILED_PAYMENT,
        entity_type=EntityType.ORDER,
        entity_id=p.order_id,
        customer_id=CUSTOMER_NOT_COLLECTED,
        cause_certainty=certainty,
        cause_description=_cause(p, age_days, amount, lapsed=lapsed),
        recoverable_value=value,
        evidence_class=EvidenceClass.OBSERVED if observed else EvidenceClass.UNKNOWN,
        methodology_id=method_id,
        methodology=method,
    )


def detect(payments: list[OrderPaymentState], *, client_id: str, as_of: datetime,
           rules: FailedPaymentRules = DEFAULT_RULES) -> list[Finding]:
    """Findings for the orders whose payment never completed, as of ``as_of`` (docs/rr/failed-payments.md)."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    findings: list[Finding] = []
    for p in payments:
        age_days = _days(as_of - p.placed_at)
        if age_days < _min_age_days(p.financial_status, rules):
            continue                      # not old enough to be a leak yet (or placed after the read)
        if p.intent_role == IntentRole.EARLIER_ATTEMPT:
            continue                      # a later attempt of the same purchase speaks for it (one finding per cart)
        if _reordered(p, rules):
            continue                      # the same items were bought and paid for
        lapsed = (p.financial_status == PaymentState.AUTHORIZED
                  and not _observed_window_open(p, as_of, rules))
        findings.append(_finding(p, client_id=client_id, age_days=age_days, lapsed=lapsed))
    return findings
