"""The ONE owner of order identity within one orders read (contract: docs/rr/contracts/order-identity.md).

A paged read is not a transaction: the same order can come back on a later page (a duplicate across pages, or a cursor
reset partway), and its copies can disagree (AUTHORIZED on page 1, PAID on page 2; no refund, then a full refund).
``build`` groups every order node of one read by Shopify's order id (``legacyResourceId``), across all pages:

  - copies that agree in every field both copies carry collapse to ONE (the first copy's position); each extra copy is
    counted in ``duplicates``;
  - copies that differ in ANY such field (money, state, dates, lines, discounts: every field, not a chosen subset), and
    every copy says when the order last changed (``updatedAt``, read only with the audit fields on): the copy that
    changed LAST is the order, whatever page it came on. The others are counted in ``duplicates`` too;
  - copies that differ and do not say which is later (no ``updatedAt`` on one of them, or two different copies with the
    same one): the order is CONFLICTED. It is not in ``orders`` at all, and ``conflicted`` holds every copy, for the
    checks that must still let it lower someone else's figure (payments: a copy in which money moved). No figure may
    come from either copy: the money rule is that no figure exceeds money that moved, and either may be the stale one.
    The place in the read proves nothing about which is later.

A field only one copy carries is not compared: it is a field one form of the query selected and the other did not
(a form given up between the two pages), never a disagreement. The same holds for the line fields the audit adds.

Every check of the store sync consumes only this view (store_connector.service), main's ``translate`` too since round 2
(L8: a PAID copy with a stacked discount kept its figure although a later copy said REFUNDED). ``translate`` itself is
main's, unchanged, and still keeps the first copy when it is handed raw repeats (tests/test_store_connector.py).
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel

from .orders_query import SELECTIONS

CONFLICT_REASON = "order_copies_conflict"        # the coded reason each RR check's ``left_out`` uses
DUPLICATE_REASON = "duplicate_in_read"           # an extra identical copy (the name every check already used)


@dataclass(frozen=True)
class OrderView:
    orders: tuple            # one node per order id whose copies agree or name the latest, in first-copy order
    duplicates: int          # extra copies not used (identical to the copy kept, or older than it)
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


CHANGED = "updatedAt"
LINE_KEYS = tuple(SELECTIONS[k].field for k in ("line_variant.variant", "line_gift_card.isGiftCard"))


def _agree(copies: list) -> bool:
    """No field has two values over the copies that carry it. One pass over each copy (L26: comparing every pair took
    quadratic time). ``updatedAt`` alone is no difference."""
    seen: dict = {}
    return all(seen.setdefault(k, v) == v for c in copies for k, v in c.items() if k != CHANGED)


def _latest(group: list) -> BaseModel | None:
    """The one copy that changed last, or None when the copies do not say which it is."""
    stamps = [getattr(n, CHANGED, None) for n in group]
    if None in stamps:
        return None
    newest = max(stamps)
    last = [n for n, t in zip(group, stamps) if t == newest]
    return last[0] if _agree(_contents(last)) else None


def _fields(node: BaseModel) -> dict:
    return node.model_dump(mode="json")


def _contents(group: list) -> list:
    """Every copy as plain data, each line without the audit fields that not every copy was asked for."""
    dumped = [_fields(n) for n in group]
    for key in LINE_KEYS:
        if not all(key in line for d in dumped for line in d["lineItems"]["nodes"]):
            for d in dumped:
                for line in d["lineItems"]["nodes"]:
                    line.pop(key, None)
    return dumped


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
        keep = group[0] if len(group) == 1 or _agree(_contents(group)) else _latest(group)
        if keep is not None:
            orders.append(keep)
            duplicates += len(group) - 1
        else:
            conflicted.append(tuple(group))
    return OrderView(orders=tuple(orders), duplicates=duplicates, conflicted=tuple(conflicted))
