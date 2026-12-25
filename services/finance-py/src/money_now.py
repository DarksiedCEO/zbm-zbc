"""
What is here NOW for one invoice, computed only from the journal: each movement of money is one append-only entry with
its own identity from Stripe or the bank. Pure: no clock, no network, no state. Nothing decides about an invoice's money
from any other field; every other record is only checked against this one, and a disagreement is a reason, never a yes.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

import money as M

CASH = ("1060", "1010")                            # Stripe's balance, the operating account
WITHHELD, OWED, UNAPPLIED, LOSS = "1300", "1100", "2070", "5030"
ALLOCATION = "F14"
# Stripe's own fees: money, but not the client's payment
FEE_KEYS = ("F13f|", "F13xf|", "F7f|", "F7af|")
REFUND_FLOWS, BANK_FLOWS = ("F7r",), ("F13x", "F11x", "F12x")


@dataclass
class MoneyNow:
    total: Decimal
    here: Decimal = M.ZERO                         # cash of the payments that count for the invoice, all together
    unapplied: Decimal = M.ZERO                    # cash that names the invoice but does not count for it
    withheld: Decimal = M.ZERO                     # in an undecided dispute, whichever payment
    withheld_applied: Decimal = M.ZERO             # ... of the payments that count
    came_in: Decimal = M.ZERO
    refunded: Decimal = M.ZERO                     # net, over all payments
    charged_back: Decimal = M.ZERO                 # net, without what is only withheld
    failed: Decimal = M.ZERO                       # bank debits and transfers the bank took back
    billed: Decimal = M.ZERO                       # what the invoice's own entries still say is owed (P11)
    by_hand: bool = False                          # money in that only Andre's own entry says (set by svc_money)
    off: dict = field(default_factory=dict)        # account -> what the books miss there (debit > 0), without any cash
    problems: list = field(default_factory=list)

    @property
    def counted(self) -> Decimal:
        """The client's money for this invoice: here, or only withheld. Everything follows from this sum, never from which
        payment came first or what a record is called."""
        return self.here + self.withheld_applied

    @property
    def seen(self) -> bool:
        return self.came_in > 0

    @property
    def nothing(self) -> bool:
        return self.here + self.unapplied == 0 and self.withheld == 0

    @property
    def extra(self) -> Decimal:
        return max(M.ZERO, self.counted - self.total) + max(M.ZERO, self.unapplied)

    @property
    def price_is_here(self) -> bool:
        return self.here == self.total == self.billed and self.unapplied == 0 and self.withheld == 0


def line_sum(entry: dict, accounts: tuple) -> Decimal:
    return M.total(M.D(ln["debit"]) - M.D(ln["credit"]) for ln in entry["lines"] if ln["account"] in accounts)


def compute(total: Decimal, issued: bool, own: Iterable[dict], payments: Iterable[tuple]) -> MoneyNow:
    """``own``: the entries of the invoice itself (its receivable, its reversal, and ``F14``, which moves no cash).
    ``payments``: one (journal entries, amount, does it count) per payment that names the invoice.

    K1: where the money stands in the books is a function of the sum alone: owed = billed - min(sum, billed), unapplied = the
    sum beyond the price + what does not count, a loss is owed by the client and never our expense. ``off`` is the difference
    to what the entries say; one entry without cash settles it, so every order of the same facts ends in the same books."""
    out, booked = MoneyNow(total), {a: M.ZERO for a in (OWED, UNAPPLIED, LOSS)}
    for e in own:
        if e["memo_code"] == ALLOCATION:
            for a in booked:
                booked[a] += line_sum(e, (a,))
        else:
            out.billed += line_sum(e, (OWED,))
    booked[OWED] += out.billed
    aside = M.ZERO
    for entries, amount, counts in payments:
        cash = held = M.ZERO
        for e in entries:
            if str(e["idempotency_key"]).startswith(FEE_KEYS):
                continue
            moved = line_sum(e, CASH)
            cash += moved
            held += line_sum(e, (WITHHELD,))
            for a in booked:
                booked[a] += line_sum(e, (a,))
            memo, kind = e["memo_code"], (e.get("source") or {}).get("kind")
            if memo in REFUND_FLOWS or kind == "hand_refund":
                out.refunded -= moved
            elif memo in BANK_FLOWS or memo == "FH" and kind != "hand_dispute":
                out.failed -= moved
            elif kind in ("stripe_dispute", "hand_dispute"):
                out.charged_back -= moved
            else:
                out.came_in += moved                # the payment itself; less, if Andre reversed its entry
        out.charged_back -= held
        out.withheld += held
        if counts:
            out.here += cash
            out.withheld_applied += held
        else:
            out.unapplied += cash
            aside += cash + held
        if cash > amount or held < 0:
            out.problems.append("BOOKS_DISAGREE")
    want = {OWED: out.billed - min(out.counted, out.billed), LOSS: M.ZERO,
            UNAPPLIED: -(max(M.ZERO, out.counted - out.billed) + aside)}
    out.off = {a: want[a] - booked[a] for a in booked if want[a] != booked[a]}
    if out.here + out.unapplied < 0:
        out.problems.append("MORE_WENT_BACK_THAN_CAME")
    if issued and out.billed != total:
        out.problems.append("INVOICE_NOT_IN_THE_BOOKS")
    return out
