"""The ONE owner of order identity within one orders read (contract: docs/rr/contracts/order-identity.md).

A paged read is not a transaction: the same order can come back on a later page (a duplicate across pages, or a cursor
reset partway), and its copies can disagree (AUTHORIZED on page 1, PAID on page 2; no refund, then a full refund).
``build`` groups every order node of one read by Shopify's order id (``legacyResourceId``), across all pages:

  - copies that agree in every field both copies carry collapse to ONE (the first copy's position); each extra copy is
    counted in ``duplicates``;
  - copies that differ in ANY such field (money, state, dates, lines, discounts: every field, not a chosen subset) make
    the order CONFLICTED: it is not in ``orders`` at all, and ``conflicted`` holds every copy, for the checks that must
    still let it lower someone else's figure (payments: a copy in which money moved). No figure may come from either
    copy: the money rule is that no figure exceeds money that moved, and either copy may be the stale one.

A field only one copy carries is not compared: it is a field one form of the query selected and the other did not
(the customer form given up between the two pages), never a disagreement.

Every RR check of the store sync consumes only this view (store_connector.service). Main's own ``translate`` keeps
main's rule (the first copy decides; tests/test_store_connector.py pins it) and never sees the view, so with every
switch off the sync's output is main's, byte for byte.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel

CONFLICT_REASON = "order_copies_conflict"        # the coded reason each RR check's ``left_out`` uses
DUPLICATE_REASON = "duplicate_in_read"           # an extra identical copy (the name every check already used)


@dataclass(frozen=True)
class OrderView:
    orders: tuple            # one node per order id whose copies all agree, in first-copy order
    duplicates: int          # extra copies collapsed (identical to the copy kept)
    conflicted: tuple        # per conflicted order (first-copy order), every copy read, in read order

    @property
    def conflicted_ids(self) -> tuple:
        return tuple(group[0].legacyResourceId for group in self.conflicted)

    def disclose(self, counts: dict) -> dict:
        """``counts`` with this view's extra copies and conflicted orders added to its ``left_out`` (keys absent at
        0; keys sorted, as every check writes them)."""
        left = dict(counts.get("left_out", {}))
        if self.duplicates:
            left[DUPLICATE_REASON] = left.get(DUPLICATE_REASON, 0) + self.duplicates
        if self.conflicted:
            left[CONFLICT_REASON] = len(self.conflicted)
        return {**counts, "left_out": dict(sorted(left.items()))}


def _fields(node: BaseModel) -> dict:
    return node.model_dump(mode="json", by_alias=True)


def _agree(a: dict, b: dict) -> bool:
    return all(a[k] == b[k] for k in a.keys() & b.keys())


def build(nodes) -> OrderView:
    """The de-duplicated view of one read's order nodes (a list or tuple of parsed order models, as read_orders
    returns them). Anything else is a TypeError: never a partial view."""
    if type(nodes) not in (list, tuple):
        raise TypeError("the order view needs the read's list of order nodes")
    copies: dict[str, list] = {}
    for n in nodes:
        if not isinstance(n, BaseModel) or not isinstance(getattr(n, "legacyResourceId", None), str):
            raise TypeError("the order view needs parsed order nodes")
        copies.setdefault(n.legacyResourceId, []).append(n)
    orders, conflicted, duplicates = [], [], 0
    for group in copies.values():                       # dicts keep first-insertion order: first-copy order
        dumped = [_fields(n) for n in group]
        if all(_agree(dumped[i], dumped[j]) for i in range(len(group)) for j in range(i + 1, len(group))):
            orders.append(group[0])
            duplicates += len(group) - 1
        else:
            conflicted.append(tuple(group))
    return OrderView(orders=tuple(orders), duplicates=duplicates, conflicted=tuple(conflicted))
