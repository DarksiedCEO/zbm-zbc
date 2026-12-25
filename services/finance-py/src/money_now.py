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
WITHHELD, OWED, UNAPPLIED = "1300", "1100", "2070"
# Stripe's own fees: money, but not the client's payment
FEE_KEYS = ("F13f|", "F13xf|", "F7f|", "F7af|")
REFUND_FLOWS, BANK_FLOWS = ("F7r",), ("F13x", "F11x", "F12x")


@dataclass
class MoneyNow:
    total: Decimal
    here: Decimal = M.ZERO                         # cash of the payments applied to the invoice
    unapplied: Decimal = M.ZERO                    # cash that names the invoice but could not be applied
    withheld: Decimal = M.ZERO                     # in an undecided dispute, whichever payment
    withheld_applied: Decimal = M.ZERO             # ... of the payments applied to the invoice
    came_in: Decimal = M.ZERO
    refunded: Decimal = M.ZERO                     # net, over all payments
    charged_back: Decimal = M.ZERO                 # net, without what is only withheld
    failed: Decimal = M.ZERO                       # bank debits and transfers the bank took back
    by_hand: bool = False                          # money in that only Andre's own entry says (set by svc_money)
    problems: list = field(default_factory=list)

    @property
    def seen(self) -> bool:
        return self.came_in > 0

    @property
    def nothing(self) -> bool:
        return self.here == 0 and self.unapplied == 0 and self.withheld == 0

    @property
    def extra(self) -> Decimal:
        return max(M.ZERO, self.here + self.withheld_applied - self.total) + max(M.ZERO, self.unapplied)

    @property
    def price_is_here(self) -> bool:
        return self.here == self.total and self.unapplied == 0 and self.withheld == 0


def line_sum(entry: dict, accounts: tuple) -> Decimal:
    return M.total(M.D(ln["debit"]) - M.D(ln["credit"]) for ln in entry["lines"] if ln["account"] in accounts)


def compute(total: Decimal, issued: bool, applied: Iterable[tuple], unapplied: Iterable[tuple]) -> MoneyNow:
    """``applied`` / ``unapplied``: one (journal entries, amount) per payment. ``issued``: the invoice's own receivable
    is in the books."""
    out = MoneyNow(total)
    owed = total if issued else M.ZERO
    for name, group in (("here", applied), ("unapplied", unapplied)):
        for entries, amount in group:
            cash = held = back = M.ZERO
            for e in entries:
                if str(e["idempotency_key"]).startswith(FEE_KEYS):
                    continue
                moved = line_sum(e, CASH)
                cash += moved
                held += line_sum(e, (WITHHELD,))
                if name == "here":
                    owed += line_sum(e, (OWED,))
                else:
                    back += line_sum(e, (UNAPPLIED,))
                memo = e["memo_code"]
                if memo in REFUND_FLOWS:
                    out.refunded -= moved
                elif memo in BANK_FLOWS:
                    out.failed -= moved
                elif (e.get("source") or {}).get("kind") in ("stripe_dispute", "hand_dispute"):
                    out.charged_back -= moved
                elif memo == "FH" and (e.get("source") or {}).get("kind") == "hand_refund":
                    out.refunded -= moved
                elif memo == "FH":
                    out.failed -= moved
                else:
                    out.came_in += moved            # the payment itself; less, if Andre reversed its entry
            out.charged_back -= held
            out.withheld += held
            out.withheld_applied += held if name == "here" else M.ZERO
            setattr(out, name, getattr(out, name) + cash)
            if name == "unapplied" and cash + held + back != 0:
                out.problems.append("BOOKS_DISAGREE")
            if cash < 0 or cash > amount or held < 0:
                out.problems.append("MORE_WENT_BACK_THAN_CAME" if cash < 0 else "BOOKS_DISAGREE")
    if issued and owed != total - out.here - out.withheld_applied:
        out.problems.append("BOOKS_DISAGREE")
    return out
