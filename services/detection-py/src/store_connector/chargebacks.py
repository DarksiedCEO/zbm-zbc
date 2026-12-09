"""Dispute records for the chargeback-leaks check (Lane O, docs/rr/chargeback-leaks.md).

Built only when the dispute switch is on (environment ``RR_STORE_DISPUTE_CHECKS_ENABLED=1`` AND the connection's
``"dispute_reads": true``), from the orders read with ``ORDERS_QUERY_DISPUTES`` and the details read with
``DISPUTES_QUERY``. Rule-independent: the agent applies the rules at the snapshot's time.

Honesty rules (AEGIS lessons from Lanes I, J and N, Dec 8-9 2026):
  - a dispute that could not be read in full is never dropped silently: it is counted under ``unread`` with the
    reason, the coverage note says how many, and the client report prints a NOT COVERED line for them;
  - a failed details read makes the whole check NOT COVERED (no record is kept from a read that stopped);
  - nothing is attributed to a line or a SKU as money: the repeated-SKU pattern is a count of disputed orders, with
    no dollar figure;
  - the tracking number is read only to learn whether one exists; it is never kept (the order model drops it);
  - one odd order (too many disputes, an unknown summary form, a long tracking number) costs only that order's
    disputes, disclosed as unread; it never fails the orders read (AEGIS round 1, CB-T2);
  - a dispute listed twice on one order is one dispute: one record, counted once (CB-T5), and the copies are
    dropped before any cap, so repeats never push a real dispute over a cap (AEGIS round 2);
  - an entry the connector cannot read costs only itself: the per-order cap counts only the disputes that would be
    read, so one odd entry never makes the valid ones on its order unread (AEGIS round 2);
  - the check is covered only if at least one order's dispute list was read: when every non-test order's list is
    unreadable it is NOT COVERED, never "yes" with 0 disputes (AEGIS round 2); some unreadable is "partly".
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from zbm_schema.chargebacks import DisputeKind, DisputeReason, DisputeRecord, DisputeStatus, Fulfilment
from zbm_schema.limits import SKU_MAX_CHARS
from zbm_schema.money import MAX_MONEY

from . import shopify_models as m
from .shopify_client import DisputesRead

AGENT_ID = "chargeback-leaks-v1"
REPEAT_MIN_ORDERS = 3           # an item on this many disputed orders in one read is listed as a pattern
MAX_REPEAT_ROWS = 10
MAX_DISPUTES_PER_ORDER = 20     # more readable disputes on one order: they are unread (disclosed), never cut
_GID = re.compile(m.DISPUTE_GID)
_MONEY_TEXT = re.compile(r"^[0-9]{1,15}(\.[0-9]{1,2})?$")

# Why a dispute could not be read in full. Every key is disclosed in the report's NOT COVERED line.
UNREAD_REASONS = {
    "read_failed": "the dispute details read stopped",
    "over_cap": "more disputes than one read takes",
    "too_many_on_order": "more disputes on one order than the check takes",
    "id_not_readable": "a dispute id the connector does not recognise",
    "not_returned": "a dispute the store did not return",
    "order_mismatch": "a dispute that names another order",
    "unknown_value": "a status, type or date the connector does not know",
    "schema_refused": "a dispute the record model refuses",
    "summary_unreadable": "a dispute listed on its order in a form the connector does not know",
}


def coverage_entry(counts: dict) -> dict:
    """The agent's row in the coverage note. A failed details read is NOT COVERED, and so is a read where no order's
    dispute list could be read (nothing was judged, AEGIS round 2); a partial one is covered with the unread count in
    the reason (the report prints the NOT COVERED line from the counts)."""
    if counts.get("read_failed"):
        return {"covered": False,
                "why": f"the dispute details could not be read ({counts['read_failed']}); no dispute was checked"}
    unread = sum(counts.get("unread", {}).values())
    lists = counts.get("orders_dispute_list_unreadable", 0)
    if lists and not counts.get("orders_dispute_list_read", 0):
        return {"covered": False,
                "why": f"the dispute list of every order read ({lists}) could not be read; no dispute was checked"}
    why = ("disputes on orders created in the window: lost without a response, refunded and also lost, "
           "item-not-received on an order shipped without tracking, responses due; dispute fees are not read")
    if unread:
        why += f"; partly: {unread} of {counts.get('disputes_seen', 0)} disputes could not be read and are not checked"
    if lists:
        why += f"; partly: the dispute list of {lists} orders could not be read, so their disputes are not checked"
    return {"covered": True, "why": why}


def dispute_ids(orders: list) -> list[str]:
    """The dispute GIDs to read, in read order (first copy of each order, test orders left out), each once. Ids the
    connector does not recognise, unreadable entries and orders with too many readable disputes are left for
    ``translate_disputes`` to count."""
    out: list[str] = []
    seen: set[str] = set()
    for node in _first_copies(orders):
        if node.test:
            continue
        summaries = _order_summaries(node)
        if summaries is None:
            continue
        for d in _to_read(summaries) or ():
            if d.id not in seen:
                seen.add(d.id)
                out.append(d.id)
    return out


def _order_summaries(node) -> list | None:
    """The order's distinct dispute entries (the order model already kept a repeated id once, before any cap), or None
    when its list could not be read or lists more distinct entries than ``MAX_DISPUTES_PER_ORDER_READ``. An
    unreadable entry (None) is kept: it is one dispute the connector could not read."""
    disputes = node.disputes
    if not disputes.readable or disputes.listed - disputes.repeats > len(disputes.entries):
        return None
    return list(disputes.entries)


def _to_read(summaries: list) -> list | None:
    """The entries the details read would ask for (readable, with a recognised id), or None when there are more than
    ``MAX_DISPUTES_PER_ORDER``. Odd entries do not count toward the cap: one costs only itself (AEGIS round 2)."""
    out = [d for d in summaries if d is not None and _GID.match(d.id)]
    return None if len(out) > MAX_DISPUTES_PER_ORDER else out


def _first_copies(orders: list) -> list:
    seen: set[str] = set()
    out = []
    for node in orders:
        if node.legacyResourceId in seen:
            continue
        seen.add(node.legacyResourceId)
        out.append(node)
    return out


def translate_disputes(orders: list, read: DisputesRead | None) -> tuple[list[DisputeRecord], dict]:
    """(records, counts). ``read`` None means no dispute was on any order (nothing was asked)."""
    counts: dict = {"orders_read": 0, "orders_with_disputes": 0, "disputes_seen": 0, "disputes_read": 0,
                    "by_status": {}, "by_kind": {}, "unread": {}, "read_failed": read.failed if read else None,
                    "left_out": {}, "without_exact_amount": 0, "inr_untracked": 0, "dispute_fees": "not_read"}
    unread: Counter = Counter()
    left_out: Counter = Counter()
    records: list[DisputeRecord] = []
    disputed_skus: list[set] = []
    lists_unreadable = 0
    lists_read = 0
    left_out["duplicate_in_read"] = len(orders) - len(_first_copies(orders))
    for node in _first_copies(orders):
        counts["orders_read"] += 1
        if not node.disputes.readable:
            lists_unreadable += 0 if node.test else 1
            continue
        lists_read += 0 if node.test else 1
        if not node.disputes.listed:
            continue
        repeats = node.disputes.repeats
        listed = node.disputes.listed - repeats    # distinct disputes
        if node.test:
            left_out["test_order"] += listed
            continue
        counts["orders_with_disputes"] += 1
        counts["disputes_seen"] += listed
        left_out["listed_twice_on_order"] += repeats
        disputed_skus.append(_order_skus(node))
        summaries = _order_summaries(node)
        if summaries is None:
            unread["too_many_on_order"] += listed
            continue
        if _to_read(summaries) is None:
            capped = [d for d in summaries if d is not None and _GID.match(d.id)]
            unread["too_many_on_order"] += len(capped)
            summaries = [d for d in summaries if d is None or not _GID.match(d.id)]
        for summary in summaries:
            if summary is None:
                unread["summary_unreadable"] += 1
                continue
            rec, why = _record(node, summary, read)
            if rec is None:
                unread[why] += 1
                continue
            records.append(rec)
    _tally(records, counts)
    counts["unread"] = {k: v for k, v in sorted(unread.items()) if v}
    counts["left_out"] = {k: v for k, v in sorted(left_out.items()) if v}
    counts["orders_dispute_list_read"] = lists_read
    if lists_unreadable:
        counts["orders_dispute_list_unreadable"] = lists_unreadable
    counts["repeat_skus"], counts["repeat_skus_more"] = _repeat_skus(disputed_skus)
    return records, counts


def _tally(records: list[DisputeRecord], counts: dict) -> None:
    counts["disputes_read"] = len(records)
    counts["by_status"] = dict(sorted(Counter(r.status.value for r in records).items()))
    counts["by_kind"] = dict(sorted(Counter(r.kind.value for r in records).items()))
    counts["without_exact_amount"] = sum(1 for r in records if r.amount_usd is None)
    counts["inr_untracked"] = sum(1 for r in records if r.reason == DisputeReason.PRODUCT_NOT_RECEIVED
                                  and r.fulfilment == Fulfilment.UNTRACKED)


def _record(node, summary, read: DisputesRead | None) -> tuple[DisputeRecord | None, str]:
    """The record for one dispute summary, or (None, the unread reason)."""
    if not _GID.match(summary.id):
        return None, "id_not_readable"
    if read is None or read.failed:
        return None, "read_failed"
    if summary.id in read.not_asked:
        return None, "over_cap"
    detail = read.by_id.get(summary.id)
    if detail is None:
        return None, "not_returned"
    if detail.order is None or detail.order.legacyResourceId != node.legacyResourceId:
        return None, "order_mismatch"
    try:
        status = DisputeStatus(detail.status.lower())
        kind = DisputeKind(detail.type.lower())
        dates = [_date(getattr(detail, f)) for f in ("evidenceDueBy", "evidenceSentOn", "finalizedOn")]
    except ValueError:
        return None, "unknown_value"
    try:
        rec = DisputeRecord(
            order_id=f"shopify-order-{node.legacyResourceId}", dispute_id=f"shopify-dispute-{detail.legacyResourceId}",
            kind=kind, status=status, reason=_reason(detail.reasonDetails.reason),
            amount_usd=_usd(detail.amount), initiated_at=detail.initiatedAt, evidence_due_by=dates[0],
            evidence_sent_on=dates[1], finalized_on=dates[2], order_refunded_usd=_usd(node.totalRefundedSet.shopMoney,
                                                                                         allow_zero=True),
            fulfilment=_fulfilment(node))
    except (ValidationError, ValueError):
        return None, "schema_refused"
    return rec, ""


def _date(text: str | None) -> date | None:
    return date.fromisoformat(text) if text is not None else None


def _reason(text: str) -> DisputeReason:
    try:
        reason = DisputeReason(text.lower())
    except ValueError:
        return DisputeReason.OTHER
    return reason


def _usd(money, *, allow_zero: bool = False) -> Decimal | None:
    """Exact USD cents from a MoneyV2, or None (another currency, more than two decimals, out of range, or zero when
    zero is not a figure)."""
    if money.currencyCode != "USD" or not _MONEY_TEXT.match(money.amount):
        return None
    try:
        value = Decimal(money.amount)
    except InvalidOperation:
        return None
    if value > MAX_MONEY or (value == 0 and not allow_zero):
        return None
    return value.quantize(Decimal("0.01"))


def _fulfilment(node) -> Fulfilment:
    """The order model already reduced the fulfilments to one word (the tracking number is never held)."""
    return Fulfilment(node.fulfillments.state)


def _order_skus(node) -> set:
    """The order's distinct SKUs (lines with units, SKU at most the schema's length). Lines past one page are not
    read, so such an order adds only the SKUs read."""
    return {li.sku.strip() for li in node.lineItems.nodes
            if li.sku and li.sku.strip() and li.quantity > 0 and len(li.sku.strip()) <= SKU_MAX_CHARS}


def _repeat_skus(disputed: list[set]) -> tuple[list[dict], int]:
    """SKUs on at least REPEAT_MIN_ORDERS disputed orders: a count, never a dollar figure (a dispute is on an order,
    not on a line, so no money is attributed to a SKU)."""
    tally: Counter = Counter(sku for skus in disputed for sku in skus)
    rows = sorted(((sku, n) for sku, n in tally.items() if n >= REPEAT_MIN_ORDERS), key=lambda r: (-r[1], r[0]))
    listed = [{"sku": sku, "disputed_orders": n} for sku, n in rows[:MAX_REPEAT_ROWS]]
    return listed, max(0, len(rows) - MAX_REPEAT_ROWS)


def ledger_counts(counts: dict) -> dict:
    """The counts for the ledger's completion record: numbers only (the repeated SKUs' text stays in the snapshot)."""
    return {k: v for k, v in counts.items() if k != "repeat_skus"} | {"repeat_skus": len(counts["repeat_skus"])}
