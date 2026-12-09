"""A strict, independent syntax checker for GraphQL executable documents (GraphQL spec, October 2021, section 2).

Test-only helper for the Lane D sandbox loader tests. graphql-core is not a dependency of this service, so the
loader's plan output is checked against this small recursive-descent parser instead. It accepts operations
(query / mutation / subscription, named or anonymous), variable definitions with types and defaults, selection
sets, fields with aliases and arguments, fragment spreads, inline fragments, fragment definitions, directives and
every value literal (variables, int, float, string, block string, boolean, null, enum, list, object). It rejects
anything else with ``GraphQLSyntaxError``. It does no schema validation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_PUNCT = "!$&():=@[]{}|"
_NAME = re.compile(r"[_A-Za-z][_0-9A-Za-z]*")
_INT = r"-?(?:0|[1-9][0-9]*)"
_NUMBER = re.compile(_INT + r"(?:(\.[0-9]+)?([eE][+-]?[0-9]+)?)")
_STRING = re.compile(r'"(?:[^"\\\n\r]|\\(?:["\\/bfnrt]|u[0-9A-Fa-f]{4}))*"')
_BLOCK = re.compile(r'"""(?:[^"\\]|\\"""|\\(?!""")|"(?!""))*"""', re.S)
_IGNORED = re.compile(r"(?:[\s,﻿]+|#[^\n\r]*)+")


class GraphQLSyntaxError(ValueError):
    """The text is not a syntactically valid GraphQL executable document."""


@dataclass(frozen=True)
class Operation:
    """One parsed operation: its type (query/mutation/subscription), its name (or None), its root field names."""

    kind: str
    name: str | None
    root_fields: tuple[str, ...]


def _tokenize(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(text):
        m = _IGNORED.match(text, i)
        if m:
            i = m.end()
            continue
        if text.startswith("...", i):
            out.append(("P", "..."))
            i += 3
            continue
        ch = text[i]
        if ch in _PUNCT:
            out.append(("P", ch))
            i += 1
            continue
        for kind, rx in (("S", _BLOCK), ("S", _STRING), ("N", _NAME), ("V", _NUMBER)):
            m = rx.match(text, i)
            if m:
                break
        else:
            raise GraphQLSyntaxError(f"unexpected character {ch!r} at {i}")
        end = m.end()
        if kind == "V" and end < len(text) and (text[end] == "." or _NAME.match(text, end)):
            raise GraphQLSyntaxError(f"malformed number at {i}")
        out.append((kind, m.group(0)))
        i = end
    return out


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.t = tokens
        self.i = 0

    def peek(self, value: str | None = None, kind: str | None = None) -> bool:
        if self.i >= len(self.t):
            return False
        k, v = self.t[self.i]
        return (value is None or v == value) and (kind is None or k == kind)

    def take(self, value: str | None = None, kind: str | None = None) -> str:
        if not self.peek(value, kind):
            got = self.t[self.i] if self.i < len(self.t) else "end of document"
            raise GraphQLSyntaxError(f"expected {value or kind} at token {self.i}, got {got!r}")
        self.i += 1
        return self.t[self.i - 1][1]

    def document(self) -> list[Operation]:
        ops: list[Operation] = []
        if not self.t:
            raise GraphQLSyntaxError("empty document")
        while self.i < len(self.t):
            if self.peek("{"):
                ops.append(Operation("query", None, self.selection_set()))
            elif self.peek("fragment", "N"):
                self.fragment_definition()
            elif self.peek(kind="N") and self.t[self.i][1] in ("query", "mutation", "subscription"):
                ops.append(self.operation())
            else:
                raise GraphQLSyntaxError(f"unexpected token {self.t[self.i]!r}")
        return ops

    def operation(self) -> Operation:
        kind = self.take(kind="N")
        name = self.take(kind="N") if self.peek(kind="N") else None
        if self.peek("("):
            self.take("(")
            while not self.peek(")"):
                self.take("$")
                self.take(kind="N")
                self.take(":")
                self.type_ref()
                if self.peek("="):
                    self.take("=")
                    self.value(const=True)
                self.directives()
            self.take(")")
        self.directives()
        return Operation(kind, name, self.selection_set())

    def fragment_definition(self) -> None:
        self.take("fragment")
        if self.peek("on"):
            raise GraphQLSyntaxError("fragment name cannot be 'on'")
        self.take(kind="N")
        self.take("on")
        self.take(kind="N")
        self.directives()
        self.selection_set()

    def type_ref(self) -> None:
        if self.peek("["):
            self.take("[")
            self.type_ref()
            self.take("]")
        else:
            self.take(kind="N")
        if self.peek("!"):
            self.take("!")

    def directives(self) -> None:
        while self.peek("@"):
            self.take("@")
            self.take(kind="N")
            if self.peek("("):
                self.arguments()

    def arguments(self) -> None:
        self.take("(")
        if self.peek(")"):
            raise GraphQLSyntaxError("empty argument list")
        while not self.peek(")"):
            self.take(kind="N")
            self.take(":")
            self.value(const=False)
        self.take(")")

    def selection_set(self) -> tuple[str, ...]:
        self.take("{")
        names: list[str] = []
        if self.peek("}"):
            raise GraphQLSyntaxError("empty selection set")
        while not self.peek("}"):
            if self.peek("..."):
                self.take("...")
                if self.peek("on"):
                    self.take("on")
                    self.take(kind="N")
                    self.directives()
                    self.selection_set()
                elif self.peek(kind="N"):
                    self.take(kind="N")
                    self.directives()
                else:
                    self.directives()
                    self.selection_set()
                continue
            name = self.take(kind="N")
            if self.peek(":"):
                self.take(":")
                name = self.take(kind="N")
            names.append(name)
            if self.peek("("):
                self.arguments()
            self.directives()
            if self.peek("{"):
                self.selection_set()
        self.take("}")
        return tuple(names)

    def value(self, *, const: bool) -> None:
        if self.peek("$"):
            if const:
                raise GraphQLSyntaxError("variable in a constant value")
            self.take("$")
            self.take(kind="N")
        elif self.peek(kind="V") or self.peek(kind="S") or self.peek(kind="N"):
            self.i += 1
        elif self.peek("["):
            self.take("[")
            while not self.peek("]"):
                self.value(const=const)
            self.take("]")
        elif self.peek("{"):
            self.take("{")
            while not self.peek("}"):
                self.take(kind="N")
                self.take(":")
                self.value(const=const)
            self.take("}")
        else:
            raise GraphQLSyntaxError(f"expected a value at token {self.i}")


def parse_executable(text: str) -> list[Operation]:
    """Parse ``text`` as a GraphQL executable document; return its operations or raise GraphQLSyntaxError."""
    if not isinstance(text, str):
        raise GraphQLSyntaxError("document must be a string")
    return _Parser(_tokenize(text)).document()
