"""What a check did, counted: one account for each question a check answers (docs/rr/contracts/check-account.md).

A finding travels with its reasons; until Dec 24 2026 the work behind "nothing found" did not, so the client's page had
to guess it (red team round 2, L1 to L5, L10, L15). An account is opened by the store reader, which knows what it read
and what it had to leave out; the check closes it with what it judged and found; the orchestrator passes both on
unchanged; the page writes every sentence about a check from its account and from nothing else.

    read = looked_at + everything left out

holds at every hand-over, because no ``Account`` that breaks it can be built. A reason is a word of ``WORDS``, the one
list, and each has its sentence for a shop owner there. A word that is not in the list is refused, never shown raw.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .money import ExactInt

MAX_COUNT = 10**6

@dataclass(frozen=True)
class Question:
    check: str               # the agent that answers it
    title: str               # its name on the page
    one: str                 # what is counted: "order"
    many: str


QUESTIONS: dict[str, Question] = {
    "stacked_codes": Question("discount-misuse-v1", "Discount codes used together", "order", "orders"),
    "unpaid_orders": Question("failed-payments-v1", "Payments that never completed", "order", "orders"),
    "dead_links": Question("broken-store-flows-v1", "Menu links that lead nowhere", "menu link", "menu links"),
    "empty_collections": Question("broken-store-flows-v1", "Menu links to empty collections", "menu link",
                                  "menu links"),
    "unbuyable_products": Question("broken-store-flows-v1", "Products shoppers can open but not buy", "product",
                                   "products"),
    "free_items": Question("broken-store-flows-v1", "Items on sale for $0.00", "product", "products"),
}

# word -> the sentence for a shop owner. {n} names a rule of the account (RULE_OF).
WORDS: dict[str, str] = {
    # orders
    "test_order": "Test orders",
    "cancelled": "Cancelled orders",
    "not_paid": "Orders whose payment has not come in",
    "refunded": "Orders with a refund",
    "money_unreadable": "Orders not in US dollars, or with an amount we could not read",
    "too_long": "Orders with too many items or discounts to read in full",
    "changed_later": "Orders changed after they were placed",
    "other_discount": "Orders with an automatic or manual discount, where we cannot tell what each code gave",
    "shipping_code": "Orders with a discount code for shipping",
    "some_items_code": "Orders with a discount code that counts for some items only, or for each item",
    "odd_code": "Orders with a discount code that gives nothing, or that we could not read",
    "sums_differ": "Orders whose discounts do not add up to the total your store shows",
    "gift_card_line": "Orders with a gift card in the basket, where we cannot tell what the codes counted for",
    "record_unreadable": "Orders with a record we could not read",
    "copies_disagree": "Orders that Shopify gave us in two different versions",
    "too_new_approved": "Too new to judge, because the payment was approved less than {n} days before our check",
    "too_new_waiting": "Too new to judge, because the order was placed less than {n} days before our check",
    "paid_later": "Unpaid orders we do not list as a finding, because a later paid order has the same items (check "
                  "them, their numbers are in the full list)",
    # menu links
    "typed_address": "Links typed in as an address, which we did not open",
    "other_page": "Links to another kind of page, such as a text page or a blog",
    "target_unreadable": "Links whose target we could not read",
    "link_unreadable": "Links with a record we could not read",
    "lists_cut": "Links we could not compare, because we did not read all your products and collections",
    "no_product_count": "Links to a collection for which Shopify gave us no exact number of products",
    # products
    "many_versions": "Products with more versions than we read",
    "no_versions": "Products that came without any version",
}
RULE_OF = {"too_new_approved": "approved_min_days", "too_new_waiting": "waiting_min_days"}
# why a read ended before the end of the store -> the sentence
CUTS: dict[str, str] = {
    "max_orders": "Your store has more orders than we read in one audit, so we did not read all of them",
    "max_items": "Your store has more of them than we read in one audit, so we did not read all of them",
    "cost_budget": "We reached our own limit for how much we ask Shopify in one audit, so we did not read all of them",
    "max_pages": "We reached our own limit for one audit, so we did not read all of them",
    "menu_too_long": "One of your menus was too long, or came in a form we could not read, so we did not read all of "
                     "them",
}
ENOUGH = 90                  # percent that must have been judged before "nothing found" stands without a warning


class LeftOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    word: Literal[tuple(WORDS)]             # a word outside the list is refused here
    n: ExactInt = Field(ge=1, le=MAX_COUNT)


class Rule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    word: Literal[tuple(RULE_OF.values())]
    value: ExactInt = Field(ge=0, le=MAX_COUNT)


class Account(BaseModel):
    """One question's account. ``found`` and ``listed`` are set when the check closes it: everything it found, in the
    unit of the question, and how many findings are in its answer (a finding can hold several orders; what is over the
    check's cap is found and not listed)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    question: Literal[tuple(QUESTIONS)]
    read: ExactInt = Field(ge=0, le=MAX_COUNT)
    looked_at: ExactInt = Field(ge=0, le=MAX_COUNT)
    left_out: list[LeftOut] = Field(default_factory=list, max_length=len(WORDS))
    rules: list[Rule] = Field(default_factory=list, max_length=len(RULE_OF))
    cut_by: Literal[tuple(CUTS)] | None = None
    found: ExactInt | None = Field(default=None, ge=0, le=MAX_COUNT)
    listed: ExactInt | None = Field(default=None, ge=0, le=MAX_COUNT)

    @model_validator(mode="after")
    def _adds_up(self) -> "Account":
        words, rules = [x.word for x in self.left_out], [r.word for r in self.rules]
        if words != sorted(set(words)) or rules != sorted(set(rules)):
            raise ValueError("each word once, in order")
        if self.read != self.looked_at + sum(x.n for x in self.left_out):
            raise ValueError("read is not looked_at and what was left out")
        if any(RULE_OF[w] not in rules for w in words if w in RULE_OF):
            raise ValueError("a reason that names a rule needs the rule")
        if (self.found is None) != (self.listed is None):
            raise ValueError("found and listed are set together")
        if self.found is not None and self.listed > self.found:
            raise ValueError("more listed than found")
        if self.found and not self.looked_at:
            raise ValueError("found something without looking at anything")
        return self

    @property
    def closed(self) -> bool:
        return self.found is not None

    @property
    def enough(self) -> bool:
        """Enough was judged, and the read went to the end: "nothing found" may stand without a warning."""
        return bool(self.looked_at) and self.cut_by is None and self.looked_at * 100 >= ENOUGH * self.read

    def leave_out(self, more: Mapping[str, int], *, rules: Mapping[str, int] | None = None) -> "Account":
        """The account with ``more`` taken out of what was looked at (0 counts dropped)."""
        left = {x.word: x.n for x in self.left_out}
        for word, n in more.items():
            if n:
                left[word] = left.get(word, 0) + n
        kept = {**{r.word: r.value for r in self.rules}, **(rules or {})}
        return self._with(left_out=[{"word": w, "n": n} for w, n in sorted(left.items())],
                          looked_at=self.read - sum(left.values()),
                          rules=[{"word": w, "value": v} for w, v in sorted(kept.items())])

    def close(self, *, found: int, listed: int | None = None) -> "Account":
        return self._with(found=found, listed=found if listed is None else listed)

    def _with(self, **change) -> "Account":
        return Account.model_validate({**self.model_dump(), **change})       # model_copy would skip the checks

    def reasons(self) -> list[tuple[str, int]]:
        """[(sentence, how many)], the largest first."""
        rules = {r.word: r.value for r in self.rules}
        return [(WORDS[x.word].format(n=rules.get(RULE_OF.get(x.word, ""), 0)), x.n)
                for x in sorted(self.left_out, key=lambda x: (-x.n, x.word))]


def opened(question: str, *, read: int, left_out: Mapping[str, int] | None = None,
           cut_by: str | None = None) -> Account:
    base = Account(question=question, read=read, looked_at=read, cut_by=cut_by)
    return base.leave_out(left_out or {})


def questions_of(check: str) -> tuple[str, ...]:
    return tuple(q for q, spec in QUESTIONS.items() if spec.check == check)


def by_question(accounts: Iterable[Account], check: str) -> dict[str, Account]:
    """The accounts of one check, one for each of its questions and none of another's, or ValueError."""
    given = list(accounts)
    if sorted(a.question for a in given) != sorted(questions_of(check)):
        raise ValueError(f"the accounts are not the ones {check} has to give")
    return {a.question: a for a in given}
