"""A tiny parser for the orders query text and a requested-cost ESTIMATOR (tests only; contract: orders-query.md).

The parser reads exactly the subset of GraphQL our query constants use: one operation, fields with optional arguments
(``first: 10`` or ``first: $first``) and selection sets, and inline fragments (``... on Type { }``). Anything else
raises ``ValueError``, so a malformed composition fails the tests instead of being half-read.

Cost model (UNVERIFIED: needs a docs check, contract open item OQ-COST). The only cost fact the repo has checked is ADR
0020 S6: "A single query may not exceed a cost of 1,000 points". The per-field rule below is the commonly described
Shopify rule, written down so the bound is computed the same way every time:
  - a scalar or enum field (no selection set): 0
  - an object field (selection set, no ``first``): 1 + its children
  - a field with ``first: N``: 2 + N x (cost of one item); for a connection the item is its ``nodes`` object (1 +
    its children) and ``pageInfo`` costs nothing extra; for a plain list taking ``first`` the item is the field's
    own object (1 + its children)
  - inline fragments: the dearest fragment counts (only one type can match)
  - a list WITHOUT ``first`` (``discountAllocations``) is counted as one object (``UNBOUNDED_LIST_FACTOR`` = 1). This
    is the weakest assumption: if Shopify sizes such lists differently, every figure here is low.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

MAX_SINGLE_QUERY_COST = 1000          # ADR 0020 S6 (checked against shopify.dev on Oct 24 2026)
UNBOUNDED_LIST_FACTOR = 1

_TOKEN = re.compile(r"\s*(\.\.\.|[{}():,!$\[\]]|[_A-Za-z][_0-9A-Za-z]*|-?[0-9]+)")


@dataclass
class Field:
    name: str
    args: dict = field(default_factory=dict)
    children: Optional[list] = None        # None: a leaf (scalar or enum)


@dataclass
class Fragment:
    on: str
    children: list


def _tokens(text: str) -> list[str]:
    out, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        mt = _TOKEN.match(text, pos)
        if mt is None:
            raise ValueError(f"unexpected character at {pos}")
        out.append(mt.group(1))
        pos = mt.end()
    return out


class _Parser:
    def __init__(self, toks: list[str]):
        self.t, self.i = toks, 0

    def peek(self) -> Optional[str]:
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, want: Optional[str] = None) -> str:
        tok = self.peek()
        if tok is None or (want is not None and tok != want):
            raise ValueError(f"expected {want!r}, got {tok!r}")
        self.i += 1
        return tok

    def selection_set(self) -> list:
        self.take("{")
        out = []
        while self.peek() != "}":
            if self.peek() is None:
                raise ValueError("unclosed selection set")
            if self.peek() == "...":
                self.take("...")
                self.take("on")
                on = self.take()
                out.append(Fragment(on, self.selection_set()))
                continue
            name = self.take()
            if not re.fullmatch(r"[_A-Za-z][_0-9A-Za-z]*", name):
                raise ValueError(f"bad field name {name!r}")
            args = {}
            if self.peek() == "(":
                self.take("(")
                while self.peek() != ")":
                    key = self.take()
                    self.take(":")
                    if self.peek() == "$":
                        self.take("$")
                        args[key] = "$" + self.take()
                    else:
                        args[key] = self.take()
                    if self.peek() == ",":
                        self.take(",")
                self.take(")")
            children = self.selection_set() if self.peek() == "{" else None
            out.append(Field(name, args, children))
        self.take("}")
        return out


def parse(query: str) -> list:
    """The root selection set of ``query`` (the operation header is checked and skipped)."""
    p = _Parser(_tokens(query))
    p.take("query")
    p.take()                                  # operation name
    if p.peek() == "(":                       # variable definitions
        depth = 0
        while True:
            tok = p.take()
            depth += tok == "("
            depth -= tok == ")"
            if depth == 0:
                break
    root = p.selection_set()
    if p.peek() is not None:
        raise ValueError("text after the operation")
    return root


def child(fields: list, name: str) -> Field:
    (hit,) = [f for f in fields if isinstance(f, Field) and f.name == name]
    return hit


def names(fields: list) -> list[str]:
    """Field names of one selection level, in order (fragments' fields not included)."""
    return [f.name for f in fields if isinstance(f, Field)]


def order_node(root: list) -> list:
    return child(child(root, "orders").children, "nodes").children


def line_node(root: list) -> list:
    return child(child(order_node(root), "lineItems").children, "nodes").children


def all_names(fields: list) -> list[str]:
    out = []
    for f in fields:
        if isinstance(f, Field):
            out.append(f.name)
            if f.children:
                out.extend(all_names(f.children))
        else:
            out.extend(all_names(f.children))
    return out


def _level(fields: list, page_size: int) -> int:
    plain = sum(_field(f, page_size) for f in fields if isinstance(f, Field))
    frags = [_level(f.children, page_size) for f in fields if isinstance(f, Fragment)]
    return plain + (max(frags) if frags else 0)


def _field(f: Field, page_size: int) -> int:
    if f.children is None:
        return 0
    if "first" not in f.args:
        return 1 + _level(f.children, page_size) if f.name != "discountAllocations" else \
            UNBOUNDED_LIST_FACTOR * (1 + _level(f.children, page_size))
    raw = f.args["first"]
    n = page_size if raw == "$first" else int(raw)
    kids = [c for c in f.children if not (isinstance(c, Field) and c.name == "pageInfo")]
    nodes = [c for c in kids if isinstance(c, Field) and c.name == "nodes"]
    item = (1 + _level(nodes[0].children, page_size)) if nodes else (1 + _level(kids, page_size))
    return 2 + n * item


def estimated_cost(query: str, page_size: int) -> int:
    """Requested cost of ``query`` with ``$first`` = ``page_size``, by the model in this module's docstring."""
    return _level(parse(query), page_size)


def max_page_size(query: str, cap: int, limit: int = MAX_SINGLE_QUERY_COST) -> int:
    """The largest page size in 1..cap whose estimated cost fits ``limit`` (0: not even one order fits)."""
    best = 0
    for size in range(1, cap + 1):
        if estimated_cost(query, size) <= limit:
            best = size
    return best
