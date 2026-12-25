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

from .limits import Id
from .money import ExactInt, PositiveMoney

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
    "dead_links": Question("broken-store-flows-v1", "Menu links that lead nowhere",
                           "menu link to a product or collection", "menu links to products and collections"),
    "empty_collections": Question("broken-store-flows-v1", "Menu links to empty collections",
                                  "menu link to a product or collection", "menu links to products and collections"),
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
    "typed_address": "Links typed in as an address, where we cannot tell if they lead to a product or collection",
    "typed_not_found": "Links typed in as the address of a product or collection we did not find in your store (open "
                       "them, to see where they lead)",
    "target_unreadable": "Links whose target we could not read",
    "link_unreadable": "Links with a record we could not read",
    "lists_cut": "Links we could not compare, because we did not read all your products and collections",
    "no_product_count": "Links to a collection for which Shopify gave us no exact number of products",
    # products
    "many_versions": "Products with more versions than we read",
    "no_versions": "Products that came without any version",
    "product_unreadable": "Products with a record we could not read",
}
NAMED = "paid_later"         # the word whose orders are named one by one, not only counted (H1)
MAX_NAMED = 1000             # the most orders one check is handed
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


# Orders the reader looked at itself and did not hand to the check, because they cannot be a finding of it: judged, not
# left out. word -> the one question that knows it. A read of over 1,000 orders hands over only what can matter.
KEPT_BACK = {"under_two_codes": "stacked_codes", "nothing_beyond_one_code": "stacked_codes"}
SCOPED = frozenset({"dead_links", "empty_collections"})      # about links to products and collections, not all links
BOUNDED = frozenset({"stacked_codes", "unpaid_orders"})      # whose list the reader may cut (NotListed)


class KeptBack(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    word: Literal[tuple(KEPT_BACK)]
    n: ExactInt = Field(ge=1, le=MAX_COUNT)


NAMES_FIELD = "orders_paid_later"        # in the coverage note: a check has no use for ten thousand ids


class NotListed(BaseModel):
    """What a large read found and does not list. The reader puts every record through the check's own code, hands over
    the first ones, and says here what the rest comes to, so every total is that of the whole store. ``paid_later``:
    how many orders it left out itself under that word; their ids are in the coverage note (NAMES_FIELD)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    found: ExactInt = Field(ge=0, le=MAX_COUNT)
    with_amount: ExactInt = Field(default=0, ge=0, le=MAX_COUNT)
    estimated_usd: PositiveMoney | None = None
    paid_later: ExactInt = Field(default=0, ge=0, le=MAX_COUNT)

    @model_validator(mode="after")
    def _fits(self):
        if self.with_amount > self.found or (self.with_amount > 0) != (self.estimated_usd is not None):
            raise ValueError("an amount belongs to findings that have one")
        return self


class Rule(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    word: Literal[tuple(RULE_OF.values())]
    value: ExactInt = Field(ge=0, le=MAX_COUNT)


class OpenAccount(BaseModel):
    """One question's account as the store reader opens it, and as a check is sent it: what was read, what was left out
    so far. It has no room for what only a check can say, so a request cannot carry a finished one."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    question: Literal[tuple(QUESTIONS)]
    read: ExactInt = Field(ge=0, le=MAX_COUNT)
    looked_at: ExactInt = Field(ge=0, le=MAX_COUNT)
    left_out: list[LeftOut] = Field(default_factory=list, max_length=len(WORDS))
    rules: list[Rule] = Field(default_factory=list, max_length=len(RULE_OF))
    cut_by: Literal[tuple(CUTS)] | None = None
    kept_back: list[KeptBack] = Field(default_factory=list, max_length=len(KEPT_BACK))      # part of looked_at
    not_listed: NotListed | None = None                     # its findings are part of looked_at and of found

    @model_validator(mode="after")
    def _adds_up(self):
        words, rules = [x.word for x in self.left_out], [r.word for r in self.rules]
        if words != sorted(set(words)) or rules != sorted(set(rules)):
            raise ValueError("each word once, in order")
        if self.in_scope != self.looked_at + sum(x.n for x in self.left_out):
            raise ValueError("read is not looked_at, what was left out and what the question does not cover")
        if any(RULE_OF[w] not in rules for w in words if w in RULE_OF):
            raise ValueError("a reason that names a rule needs the rule")
        back = [x.word for x in self.kept_back]
        if back != sorted(set(back)) or any(KEPT_BACK[w] != self.question for w in back):
            raise ValueError("kept back: each word once, in order, and only for its question")
        if self.not_listed is not None and self.question not in BOUNDED:
            raise ValueError("this question's list is never cut by the reader")
        if self.named_elsewhere > sum(x.n for x in self.left_out if x.word == NAMED):
            raise ValueError("more orders named than left out")
        if self.handed_over < 0:
            raise ValueError("more kept back than looked at")
        return self

    @property
    def in_scope(self) -> int:
        """What the question is about. Only a check knows what is not, so in an open account it is all that was read."""
        return self.read

    @property
    def handed_over(self) -> int:
        """How many records the check must have been given, exactly."""
        return self.looked_at - sum(x.n for x in self.kept_back) - self.found_beyond

    @property
    def found_beyond(self) -> int:
        """What the reader found and this check is not given."""
        return self.not_listed.found if self.not_listed is not None else 0

    @property
    def named_elsewhere(self) -> int:
        return self.not_listed.paid_later if self.not_listed is not None else 0

    def close(self, left_out: Mapping[str, int] | None = None, *, found: int, listed: int | None = None,
              rules: Mapping[str, int] | None = None, paid_later: Iterable[str] = (),
              not_covered: int = 0) -> "Account":
        """The check's last word. ``left_out``: what it could not judge, taken out of what was looked at (0 counts
        dropped); ``rules`` and ``paid_later`` (order ids, kept in the order of their numbers, never in that of the
        read: the same store gives the same page) go with their words. What the reader found and did not hand over is
        added to ``found``. ``not_covered``: what the question is not about, neither judged nor left out."""
        left = _merged(self.left_out, left_out)
        kept = {**{r.word: r.value for r in self.rules}, **(rules or {})}
        return Account.model_validate({
            **self.model_dump(), "left_out": left, "not_covered": not_covered,
            "looked_at": self.read - not_covered - sum(x["n"] for x in left),
            "rules": [{"word": w, "value": v} for w, v in sorted(kept.items())],
            "paid_later": sorted(paid_later, key=lambda i: (len(i), i)),
            "found": found + self.found_beyond, "listed": found if listed is None else listed})


class Account(OpenAccount):
    """The account a check has closed. ``found``: everything it found, in the unit of the question; ``listed``: how
    many findings are in its answer (one can hold several orders; what is over the check's cap is found, not listed)."""

    paid_later: list[Id] = Field(max_length=MAX_NAMED)          # the orders left out under NAMED
    found: ExactInt = Field(ge=0, le=MAX_COUNT)
    listed: ExactInt = Field(ge=0, le=MAX_COUNT)
    not_covered: ExactInt = Field(default=0, ge=0, le=MAX_COUNT)            # menu links to other pages (SCOPED)

    @model_validator(mode="after")
    def _fits(self):
        settled = sum(x.n for x in self.left_out if x.word == NAMED) - self.named_elsewhere
        if len(self.paid_later) != settled or len(set(self.paid_later)) != settled:
            raise ValueError("the orders with a later paid order are all named, once")
        if self.listed > self.found - self.found_beyond:
            raise ValueError("more listed than found")
        if self.found and not self.looked_at:
            raise ValueError("found something without looking at anything")
        if self.not_covered and self.question not in SCOPED:
            raise ValueError("this question covers everything that is read for it")
        return self

    @property
    def in_scope(self) -> int:
        return self.read - self.not_covered

    @property
    def nothing_to_check(self) -> bool:
        """The whole menu was read, and no link in it is one the question is about."""
        return self.not_covered > 0 and not self.in_scope and self.cut_by is None

    @property
    def enough(self) -> bool:
        """Enough was judged, and the read went to the end: "nothing found" may stand without a warning."""
        return self.nothing_to_check or (
            bool(self.looked_at) and self.cut_by is None and self.looked_at * 100 >= ENOUGH * self.in_scope)

    def reasons(self) -> list[tuple[str, int]]:
        """[(sentence, how many)], the largest first."""
        rules = {r.word: r.value for r in self.rules}
        return [(WORDS[x.word].format(n=rules.get(RULE_OF.get(x.word, ""), 0)), x.n)
                for x in sorted(self.left_out, key=lambda x: (-x.n, x.word))]


def _merged(have: Iterable[LeftOut], more: Mapping[str, int] | None) -> list[dict]:
    left = {x.word: x.n for x in have}
    for word, n in (more or {}).items():
        if n:
            left[word] = left.get(word, 0) + n
    return [{"word": w, "n": n} for w, n in sorted(left.items())]


def opened(question: str, *, read: int, left_out: Mapping[str, int] | None = None,
           cut_by: str | None = None) -> OpenAccount:
    left = _merged((), left_out)
    return OpenAccount.model_validate({"question": question, "read": read, "left_out": left, "cut_by": cut_by,
                                       "looked_at": read - sum(x["n"] for x in left)})


def questions_of(check: str) -> tuple[str, ...]:
    return tuple(q for q, spec in QUESTIONS.items() if spec.check == check)


def by_question(accounts: Iterable[OpenAccount], check: str) -> dict[str, OpenAccount]:
    """The accounts of one check, one for each of its questions and none of another's, or ValueError."""
    given = list(accounts)
    if sorted(a.question for a in given) != sorted(questions_of(check)):
        raise ValueError(f"the accounts are not the ones {check} has to give")
    return {a.question: a for a in given}
