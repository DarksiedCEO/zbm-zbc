"""What a read gives to the two checks that judge orders, however many orders it holds.

One request takes 1,000 records of a kind (api.MAX_BATCH_ITEMS, orchestrator-go MaxSnapshotOrders), and a scan writes
one event for each finding. So a read of over 1,000 orders is judged here first, by the checks' own code: the records
of the first findings are handed over, and the account of the question says what all the others come to
(zbm_schema/account.py ``kept_back``, ``not_listed``). The check judges what it is handed again and
adds the two, so the totals are those of the whole store and only the lists are short. Nothing here can end a read."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from agents import discount_misuse, failed_payments
from zbm_schema import EvidenceClass, Order, money_context
from zbm_schema.account import OpenAccount
from zbm_schema.payments import OrderPaymentState

MAX_RECORDS = 1000          # of one kind in a request
MAX_LISTED = 500            # findings of one question of a large read, as in agents/broken_store_flows.py


def is_large(read: int) -> bool:
    return read > MAX_RECORDS


def _with(account: OpenAccount, **parts) -> OpenAccount:
    return OpenAccount.model_validate({**account.model_dump(), **parts})


def stacked(orders: list[Order], account: OpenAccount, *, most: int, client_id: str) -> tuple[list[Order], OpenAccount]:
    """The orders with the largest amounts given beyond one code, at most ``most``, and the account of all of them."""
    several = [o for o in orders if len(o.discounts) > 1]
    back = [{"word": "under_two_codes", "n": len(orders) - len(several)}]
    if len(several) <= most:
        return several, _with(account, kept_back=[b for b in back if b["n"]])
    found = discount_misuse.detect(several, client_id=client_id, audited=True)
    if any(f.recoverable_value is not None and f.evidence_class is not EvidenceClass.ESTIMATED for f in found):
        raise ValueError("a figure of a kind this account has no room for")

    def amount(f) -> Decimal:
        return f.recoverable_value.amount_usd if f.recoverable_value is not None else Decimal(0)
    found.sort(key=lambda f: (-amount(f), f.entity_id))
    first, rest = {f.entity_id for f in found[:most]}, found[most:]
    back.append({"word": "nothing_beyond_one_code", "n": len(several) - len(found)})
    with money_context():
        total = sum(map(amount, rest), Decimal("0.00"))
    said = _with(account, kept_back=sorted((b for b in back if b["n"]), key=lambda b: b["word"]), not_listed={
        "found": len(rest), "with_amount": sum(1 for f in rest if amount(f)), "estimated_usd": total or None})
    return [o for o in several if o.order_id in first], said


def unpaid(payments: list[OrderPaymentState], account: OpenAccount, *, most: int, as_of: datetime,
           ) -> tuple[list[OrderPaymentState], OpenAccount, list[str]]:
    """The records of the first ``most`` purchases that were never paid, and the account of all of them, and
    the ids of the orders not handed over that a later paid one may have settled: each stays named (H1)."""
    if len(payments) <= most:
        return payments, account, []
    first = failed_payments.first_ones(payments, as_of=as_of, most=most, most_records=MAX_RECORDS)
    handed = {p.order_id for p in first}
    rest = [p for p in payments if p.order_id not in handed]
    left, settled, rules = failed_payments.left_out(rest, as_of=as_of)
    words = {x.word: x.n for x in account.left_out}
    for word, n in left.items():
        words[word] = words.get(word, 0) + n
    said = _with(
        account, looked_at=account.looked_at - sum(left.values()),
        left_out=[{"word": w, "n": n} for w, n in sorted(words.items()) if n],
        rules=[{"word": w, "value": v} for w, v in sorted(rules.items())],
        not_listed={"found": len(rest) - sum(left.values()), "paid_later": len(settled)})
    return first, said, sorted(settled, key=lambda i: (len(i), i))
