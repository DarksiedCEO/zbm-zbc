"""
Agent: Failed and Unpaid Payments (docs/rr/failed-payments.md)
Single job: flag orders whose payment never completed — an authorization
left uncaptured, an order left pending or partly paid, an authorization
that expired or was voided — and that the customer did not complete again
with a paid re-order of the same items soon after.

Read-only, from the store connector's payment-state records (built only
when RR_STORE_PAYMENT_CHECKS_ENABLED=1). Deterministic: the scan's
``as_of`` (the snapshot's taken_at) is passed in, never read from a clock.

Purchase intents (AEGIS r1, reworked in r2): attempts with the same items
(``items_key``) each within the grouping window of the previous one are one
intent; the window is max(7, authorized_observed_max_age_days), so it
follows the age limit. At most one finding per intent. Its figure comes
from what can still be collected, never from position: the largest
capturable authorization (AUTHORIZED, exact amount, aged between the
minimum age and the OBSERVED age limit, not completed by a paid order);
every other attempt is named as evidence and gets no figure. With no
capturable authorization the newest attempt that is due under its own
rule is reported, without a figure. A paid order completes ONE attempt
(the store connector matches it to the attempt nearest before it), and only
inside the grouping window (AEGIS r3 F3: one window for both).

Evidence (ADR 0001 "Evidence class and methodology"): every finding is
UNKNOWN, with no dollar figure. Andre's standing rule: a figure never
exceeds money that moved (zbm_schema/money_moved.py), and none of these
states is one in which the order's money moved and its amount is known.
  - FP-1, an uncaptured authorization: the method says whether it may
    already be paid for (an order in which money moved shares an item
    inside the grouping window, AEGIS r3 F2, or completed another attempt
    of the intent) or may be the same cart as an earlier one (AEGIS r3 F1).
    Until Dec 24 2026 it carried the uncaptured amount.
  - FP-2..FP-5: UNKNOWN. What comes back depends on the customer paying
    again, which nothing in the data measures; the order value is a ceiling,
    not a recoverable amount, so no figure is claimed or written.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from zbm_schema import (
    CauseCertainty,
    EntityType,
    EvidenceClass,
    Finding,
    LeakCategory,
    new_finding,
)
from zbm_schema.account import RULE_OF, Account, OpenAccount
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS
from zbm_schema.payments import (MIN_INTENT_WINDOW_DAYS, UNKNOWN_ITEM_KEY, FailedPaymentRules, OrderPaymentState,
                                 PaymentState)

AGENT_ID = "failed-payments-v1"
GROUP_DAYS = timedelta(days=7)            # a group of unpaid orders ends this long after its first one,
GROUP_ORDERS = 10                         # or with this many (coordinator, H1): it stands for one buyer, not a store
CUSTOMER_NOT_COLLECTED = "not-collected"  # the store connector collects no customer (ADR 0020 section 6)
DEFAULT_RULES = FailedPaymentRules()

NOT_MOVED = "No dollar figure: the payment was approved and never captured, so no money has moved."
METHOD_AUTH_NET = (
    "fp_auth_uncaptured",
    f"{NOT_MOVED} One finding per purchase intent: the largest still-capturable authorization among the attempts with "
    "the same items; the others are listed. Capturing it before the payment provider lets it lapse collects the "
    "payment.",
)
METHOD_AUTH_MAYBE_PAID = (
    "fp_auth_maybe_paid",
    f"{NOT_MOVED} A paid or partly paid order (a cancelled one that the store still marks paid counts: its money was "
    "not refunded) that shares an item with this purchase was placed within the grouping window, so this authorization "
    "may already be paid for (capturing it would charge the customer twice) or may be another customer's order; no "
    "customer is read, so it cannot be told. Check before capturing.",
)
# Q-I8b: the same method when the store read compared customers (records carry customer_compared). The check itself
# still never sees a customer, and "maybe paid" never looks at customers (they are never used to clear it).
METHOD_AUTH_MAYBE_PAID_CUSTOMER = (
    METHOD_AUTH_MAYBE_PAID[0],
    f"{NOT_MOVED} A paid or partly paid order (a cancelled one that the store still marks paid counts: its money was "
    "not refunded) that shares an item with this purchase was placed within the grouping window, so this authorization "
    "may already be paid for (capturing it would charge the customer twice) or may be another customer's order; the "
    "customer's id is compared only to match a paid order to the same customer's attempt, never to clear this, so it "
    "cannot be told. Check before capturing.",
)
# The note on several open authorizations of one purchase, with the read's customer comparison off / on (Q-I8b).
OPEN_AUTHS_NOTE = "possibly different customers (no customer is read)"
OPEN_AUTHS_NOTE_CUSTOMER = "possibly different customers (customer ids are compared only to match paid orders)"
METHOD_AUTH_SAME_CART = (
    "fp_auth_maybe_same_cart",
    f"{NOT_MOVED} An earlier uncaptured purchase shares an item with this one within the grouping window, so both may "
    "be one customer's cart (a retry with changed items or prices).",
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


def intent_window(rules: FailedPaymentRules) -> timedelta:
    """The purchase-intent grouping window: max(7 days, the OBSERVED age limit), so two capturable authorizations of
    the same items are always in one intent, at every allowed setting (AEGIS r2 review item 5)."""
    return timedelta(days=max(MIN_INTENT_WINDOW_DAYS, rules.authorized_observed_max_age_days))


def _min_age_days(state: PaymentState, rules: FailedPaymentRules) -> int:
    if state == PaymentState.AUTHORIZED:
        return rules.authorized_min_age_days
    if state in (PaymentState.PENDING, PaymentState.PARTIALLY_PAID):
        return rules.pending_min_age_days
    return rules.reorder_window_days      # EXPIRED, VOIDED: the customer had the whole window to re-order


def _order_key(p: OrderPaymentState) -> tuple[datetime, int, str]:
    """Time order; equal times fall back to the order id (numeric first), so nothing depends on the input order."""
    return p.placed_at, len(p.order_id), p.order_id


def _completed(p: OrderPaymentState, window: timedelta) -> bool:
    """A paid order of the same items, matched to this attempt (one-to-one by the store connector, within the widest
    window), was created inside the grouping window after it (AEGIS r3 F3: the paid match follows the grouping window,
    so it follows the age limit too). A hand-built record with ``same_items_paid_at`` is judged the same way."""
    paid = p.same_items_paid_at
    return paid is not None and paid <= p.placed_at + window


def _maybe_paid(p: OrderPaymentState, window: timedelta) -> bool:
    """AEGIS r3 F2 (Andre's ruling): an order in which money moved and that may share an item with this attempt was
    created within the grouping window of it, before or after (it may be this purchase, paid)."""
    paid = p.shared_item_paid_at
    return paid is not None and abs(paid - p.placed_at) <= window


def _due(p: OrderPaymentState, as_of: datetime, rules: FailedPaymentRules) -> bool:
    """Old enough under its own rule to be a leak (an order placed after ``as_of`` never is)."""
    return _days(as_of - p.placed_at) >= _min_age_days(p.financial_status, rules)


def _observed_window_open(p: OrderPaymentState, as_of: datetime, rules: FailedPaymentRules) -> bool:
    """The authorization is young enough that capturing it is still assumed possible (exact time, inclusive)."""
    return as_of - p.placed_at <= timedelta(days=rules.authorized_observed_max_age_days)


def _capturable(p: OrderPaymentState, as_of: datetime, rules: FailedPaymentRules) -> bool:
    """AUTHORIZED, exact amount, due, and inside the OBSERVED age limit: an amount that can still be collected."""
    return (p.financial_status == PaymentState.AUTHORIZED and p.merchandise_net_usd is not None
            and _due(p, as_of, rules) and _observed_window_open(p, as_of, rules))


def _intents(payments: list[OrderPaymentState]) -> list[list[OrderPaymentState]]:
    """Same ``items_key``, time-sorted: one purchase intent, up to GROUP_DAYS after its FIRST attempt and GROUP_ORDERS
    attempts. A record without an items key is an intent of its own. Until Dec 24 2026 each attempt was measured from
    the one before it, so the orders of a store with one product were one endless purchase (L6)."""
    by_key: dict[str, list[OrderPaymentState]] = defaultdict(list)
    intents: list[list[OrderPaymentState]] = []
    for p in payments:
        if p.items_key is None:
            intents.append([p])
        else:
            by_key[p.items_key].append(p)
    for group in by_key.values():
        group.sort(key=_order_key)
        chain = [group[0]]
        for p in group[1:]:
            if p.placed_at - chain[0].placed_at <= GROUP_DAYS and len(chain) < GROUP_ORDERS:
                chain.append(p)
            else:
                intents.append(chain)
                chain = [p]
        intents.append(chain)
    return intents


@dataclass
class _Pick:
    """The one attempt an intent is reported by, and what the finding says about the rest of the intent."""

    rep: OrderPaymentState
    members: list[OrderPaymentState]
    capturable: bool              # rep is a capturable authorization with an exact amount (it orders the attempts)
    open_auths: int              # uncaptured authorizations in the intent not completed by a paid order (any age)
    completed: int               # attempts of the intent a paid order completed
    settled: list[OrderPaymentState]    # those attempts (the account names them, not this finding)
    maybe_paid: bool = False     # AEGIS r3 F2: an order in which money moved may share an item, inside the window
    same_cart_as: str | None = None   # an earlier intent with a figure that may be the same cart (review item)


def _pick(members: list[OrderPaymentState], as_of: datetime, rules: FailedPaymentRules,
          window: timedelta) -> _Pick | None:
    """The intent's representative: the largest capturable authorization (newest on a tie); else the newest attempt
    that is due under its own rule; else None (nothing is due yet). Completed attempts are never representatives."""
    open_ = [m for m in members if not _completed(m, window)]
    capturable = [m for m in open_ if _capturable(m, as_of, rules)]
    if capturable:
        rep = max(capturable, key=lambda m: (m.merchandise_net_usd, _order_key(m)))
    else:
        due = [m for m in open_ if _due(m, as_of, rules)]
        if not due:
            return None
        rep = max(due, key=_order_key)
    return _Pick(rep=rep, members=members, capturable=bool(capturable),
                 open_auths=sum(1 for m in open_ if m.financial_status == PaymentState.AUTHORIZED),
                 completed=len(members) - len(open_),
                 settled=[m for m in members if _completed(m, window)],
                 maybe_paid=any(_maybe_paid(m, window) for m in members))


def _mark_same_cart(picks: list[_Pick]) -> None:
    """Review item (mixed items / changed price) and AEGIS r3 F1 (items without a sku): an intent with a figure that
    may share an item with an EARLIER intent with a figure (a shared sku, or an item without a sku on either side) may
    be the same cart; it is marked so its figure is ESTIMATED. The earliest keeps its class, so the OBSERVED column
    never holds two figures for one purchase.

    No time test is needed (MUT-I-02, AEGIS r3 side note): every intent with a figure is reported by a capturable
    authorization, aged between authorized_min_age_days (>= 1) and authorized_observed_max_age_days, so a later
    intent's start (at or before its own representative) is at most max_age - min_age days after an earlier intent's
    end (at or after its representative), which is always inside the grouping window max(7, max_age). The former
    comparison with the window could never be false; it was removed rather than kept as a test nothing can fail.
    The earlier intent named is, as before, the latest-ending one holding the first of this intent's sku keys that an
    earlier one holds; failing that (an item without a sku on one side only), the latest-ending one."""
    latest_end: dict[str, tuple[datetime, str]] = {}    # sku key -> (end of the latest such intent, its order id)
    for pick in sorted((p for p in picks if p.capturable), key=lambda p: _order_key(p.members[0])):
        end = pick.members[-1].placed_at
        keys = pick.rep.sku_keys
        seen = next((latest_end[k] for k in keys if k in latest_end), None)
        if seen is None and latest_end and UNKNOWN_ITEM_KEY in keys:
            seen = max(latest_end.values(), key=lambda v: v[0])
        elif seen is None and UNKNOWN_ITEM_KEY in latest_end and keys:
            seen = latest_end[UNKNOWN_ITEM_KEY]
        if seen is not None:
            pick.same_cart_as = seen[1]
        for sku in keys:
            if sku not in latest_end or latest_end[sku][0] < end:
                latest_end[sku] = (end, pick.rep.order_id)


def _ids(ids: list[str], shown: int) -> str:
    """The first ``shown`` order ids, then a count of the rest."""
    text = ", ".join(ids[:shown])
    rest = len(ids) - min(shown, len(ids))
    return f"{text} and {rest} more" if text and rest else text or f"{rest} orders"


def _intent_text(pick: _Pick, *, shown: int = GROUP_ORDERS) -> str:
    """What the finding says about the rest of its purchase intent (the evidence). Every unpaid order of the group is
    named by its number, so none of them is only counted (H1)."""
    others = [m.order_id.removeprefix("shopify-order-") for m in reversed(pick.members)
              if m is not pick.rep and m not in pick.settled]
    text = ""
    if others:
        text += f" Also unpaid, with the same items: {_ids(others, shown)}."
    if pick.open_auths > 1:
        note = OPEN_AUTHS_NOTE_CUSTOMER if pick.rep.customer_compared else OPEN_AUTHS_NOTE
        text += f" {pick.open_auths} uncaptured authorizations, {note}"
        text += "; reported as one purchase." if pick.capturable else "."
    if pick.completed and pick.capturable:
        text += (f" A paid order of the same items completed {pick.completed} attempt(s) of this purchase: this "
                 "authorization may be its leftover; check before capturing.")
    elif pick.completed:
        text += f" A paid order of the same items completed {pick.completed} other attempt(s) of this purchase."
    if pick.maybe_paid and pick.capturable and not pick.completed:
        text += (" A paid or partly paid order sharing an item was placed within the grouping window: this "
                 "authorization may already be paid for; check before capturing.")
    if pick.same_cart_as is not None and pick.capturable:
        same = pick.same_cart_as if shown else "an earlier purchase"
        text += f" May be the same cart as {same} (shares an item)."
    return text


def _paid_match_text(p: OrderPaymentState, window: timedelta) -> str:
    """What the cause says about a paid order of the same items (AEGIS confirm p14). A reported attempt is never
    completed, so a ``same_items_paid_at`` it carries is OUTSIDE the grouping window: the read matched a paid order to
    it (or a hand-built record names one), but the check does not count it as completing the attempt. Saying "no paid
    order was matched" then would contradict the record and the report's matched disclosure line."""
    if p.same_items_paid_at is None:
        return "no paid order of the same items was matched to this attempt"
    paid = p.same_items_paid_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")
    return (f"a paid order of the same items placed {paid} UTC was matched to this attempt, but it is outside the "
            f"{_days(window)}-day grouping window, so it is not counted as completing this purchase")


# The time is in the text so that a reader (the page) can tell the day in the store's own zone (L11).
def _cause(p: OrderPaymentState, age_days: int, *, lapsed: bool, window: timedelta) -> str:
    placed = p.placed_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")
    when = f"placed {placed} UTC, {age_days} days before the store read"
    no_reorder = _paid_match_text(p, window)
    if p.financial_status == PaymentState.AUTHORIZED:
        if lapsed:
            return (f"Payment authorized but never captured ({when}); {no_reorder}. "
                    "Authorization likely expired; recapture not assumed, so no recoverable amount is claimed.")
        return (f"Payment authorized but never captured ({when}); {no_reorder}. "
                "An authorization lapses after a period the payment provider sets; capturing it before then "
                "collects the payment. No amount is claimed: no money has moved.")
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


def _method(pick: _Pick, *, lapsed: bool) -> tuple[str, str]:
    """(methodology id, text) of an intent's finding. None of them carries a dollar figure."""
    p = pick.rep
    if pick.capturable and (pick.completed or pick.maybe_paid):
        return METHOD_AUTH_MAYBE_PAID_CUSTOMER if p.customer_compared else METHOD_AUTH_MAYBE_PAID
    if pick.capturable:
        return METHOD_AUTH_SAME_CART if pick.same_cart_as is not None else METHOD_AUTH_NET
    if p.financial_status == PaymentState.AUTHORIZED:
        return METHOD_AUTH_LAPSED if lapsed else METHOD_AUTH_NO_FIGURE
    return METHOD_NO_FIGURE[p.financial_status]


def _finding(pick: _Pick, *, client_id: str, as_of: datetime, rules: FailedPaymentRules) -> Finding:
    p = pick.rep
    lapsed = p.financial_status == PaymentState.AUTHORIZED and not _observed_window_open(p, as_of, rules)
    method = _method(pick, lapsed=lapsed)
    certainty = CauseCertainty.UNCERTAIN if p.financial_status == PaymentState.VOIDED else CauseCertainty.NAMED
    cause = _cause(p, _days(as_of - p.placed_at), lapsed=lapsed, window=intent_window(rules))
    evidence_text = _intent_text(pick)
    if len(cause) + len(evidence_text) > CAUSE_DESCRIPTION_MAX_CHARS:
        evidence_text = _intent_text(pick, shown=0)      # counts only: the text always fits its limit
    cause += evidence_text
    return new_finding(
        client_id=client_id,
        agent_id=AGENT_ID,
        leak_category=LeakCategory.FAILED_PAYMENT,
        entity_type=EntityType.ORDER,
        entity_id=p.order_id,
        customer_id=CUSTOMER_NOT_COLLECTED,
        cause_certainty=certainty,
        cause_description=cause,
        recoverable_value=None,
        evidence_class=EvidenceClass.UNKNOWN,
        methodology_id=method[0],
        methodology=method[1],
    )


def close_account(account: OpenAccount, payments: list[OrderPaymentState], findings: list[Finding], *,
                  as_of: datetime, rules: FailedPaymentRules = DEFAULT_RULES) -> Account:
    """The check's account, closed. ``found`` counts ORDERS (every unpaid one that is old enough and that no later paid
    order may have settled), ``listed`` the findings, each of which can stand for several of them."""
    left, settled, named = left_out(payments, as_of=as_of, rules=rules)
    return account.close(left, found=len(payments) - sum(left.values()), listed=len(findings), rules=named,
                         paid_later=settled)


def left_out(payments: list[OrderPaymentState], *, as_of: datetime, rules: FailedPaymentRules = DEFAULT_RULES,
             ) -> tuple[Counter, list[str], dict[str, int]]:
    """(orders that are no finding, by word; those a later paid order may have settled, by id; the rules the words
    name). Every other order is found."""
    window = intent_window(rules)
    left: Counter = Counter()
    settled = [p.order_id for p in payments if _completed(p, window)]
    left["paid_later"] = len(settled)
    for p in payments:
        if _completed(p, window):
            continue
        if not _due(p, as_of, rules):
            left["too_new_approved" if p.financial_status == PaymentState.AUTHORIZED else "too_new_waiting"] += 1
    ages = {"approved_min_days": rules.authorized_min_age_days,
            "waiting_min_days": max(rules.pending_min_age_days, rules.reorder_window_days)}
    return left, settled, {RULE_OF[w]: ages[RULE_OF[w]] for w in left if w in RULE_OF}


def first_ones(payments: list[OrderPaymentState], *, as_of: datetime, most: int, most_records: int,
               rules: FailedPaymentRules = DEFAULT_RULES) -> list[OrderPaymentState]:
    """The records of the first findings, whole purchases only: ``detect`` says of them alone what it says of them among
    all. First the approvals that can still be captured, the oldest first (they lapse first, and "may be the same cart
    as" names an earlier one); then the rest, the newest first."""
    window = intent_window(rules)
    picks = [p for intent in _intents(payments) if (p := _pick(intent, as_of, rules, window)) is not None]
    can_be_captured = sorted((p for p in picks if p.capturable), key=lambda p: _order_key(p.members[0]))
    others = sorted((p for p in picks if not p.capturable), key=lambda p: _order_key(p.rep), reverse=True)
    wanted: set[str] = set()
    for pick in (can_be_captured + others)[:most]:
        ids = {m.order_id for m in pick.members}
        if len(wanted) + len(ids) > most_records:
            break
        wanted |= ids
    return [p for p in payments if p.order_id in wanted]


def detect(payments: list[OrderPaymentState], *, client_id: str, as_of: datetime,
           rules: FailedPaymentRules = DEFAULT_RULES) -> list[Finding]:
    """Findings for the purchase intents whose payment never completed, as of ``as_of``, in the input order of the
    attempts they are reported by (docs/rr/failed-payments.md)."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    window = intent_window(rules)
    picks = [pick for intent in _intents(payments)
             if (pick := _pick(intent, as_of, rules, window)) is not None]
    _mark_same_cart(picks)
    position: dict[str, int] = {}
    for k, p in enumerate(payments):
        position.setdefault(p.order_id, k)
    picks.sort(key=lambda pick: position[pick.rep.order_id])          # stable: equal ids keep their intent order
    return [_finding(pick, client_id=client_id, as_of=as_of, rules=rules) for pick in picks]
