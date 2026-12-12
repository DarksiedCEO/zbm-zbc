#!/usr/bin/env python3
"""guards_lint (ADR 0056, red team on 465b214 p62): flag lax booleans in FastAPI's ``= Query(...)`` parameter style.

FastAPI drops the metadata of an ``Annotated`` alias when the default is a ``Query(...)`` / ``Header(...)`` /
``Cookie(...)`` / ``Form(...)`` / ``Path(...)`` / ``Body(...)`` call, so pydantic's own ``StrictBool`` (an alias)
and any module-level ``X = Annotated[bool, ...]`` become plain lax ``bool`` there, and a plain ``bool`` reads
"yes", "on", "1" as True. ``zbm_guards.strict_bool.WireBool`` / ``StrictBool`` are real types that keep their
schema in that style (tests/test_guards_r2_strict_bool_env.py) and are not flagged.

    python3 devtools/guards_lint.py <file-or-dir> [...]

One line per finding: ``<path>:<line>: GUARDS-L1 ...``. Exit 0 no finding, 1 findings, 2 cannot run (no path, a
file that does not parse). Standard library only; report-only until lanes adopt the guards.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from pathlib import Path

FIELD_FUNCS = frozenset({"Query", "Header", "Cookie", "Form", "Path", "Body"})
CODE = "GUARDS-L1"


class _Scope:
    def __init__(self, tree: ast.Module) -> None:
        self.pydantic_modules: set[str] = set()
        self.lax_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name == "pydantic":
                        self.pydantic_modules.add(a.asname or a.name)
            elif isinstance(node, ast.ImportFrom) and node.module == "pydantic":
                for a in node.names:
                    if a.name == "StrictBool":
                        self.lax_names.add(a.asname or a.name)
        for node in tree.body:                      # module-level Annotated aliases
            target, value = None, None
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                target, value = node.targets[0].id, node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                target, value = node.target.id, node.value
            if target and isinstance(value, ast.Subscript) and _name(value.value) == "Annotated":
                self.lax_names.add(target)

    def lax(self, ann: ast.expr | None) -> bool:
        if ann is None:
            return False
        if isinstance(ann, ast.Name):
            return ann.id == "bool" or ann.id in self.lax_names
        if isinstance(ann, ast.Attribute):
            return (ann.attr == "StrictBool" and isinstance(ann.value, ast.Name)
                    and ann.value.id in self.pydantic_modules)
        if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):          # bool | None
            return self.lax(ann.left) or self.lax(ann.right)
        if isinstance(ann, ast.Subscript) and _name(ann.value) in ("Optional", "Annotated"):
            first = ann.slice.elts[0] if isinstance(ann.slice, ast.Tuple) else ann.slice
            return self.lax(first)
        return False


def _name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _params(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[tuple[ast.arg, ast.expr | None]]:
    a = fn.args
    positional = [*a.posonlyargs, *a.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    yield from zip(positional, defaults, strict=True)
    yield from zip(a.kwonlyargs, a.kw_defaults, strict=True)


def lint_source(text: str, path: str) -> list[str]:
    tree = ast.parse(text, filename=path)
    scope = _Scope(tree)
    out = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for arg, default in _params(fn):
            if not (isinstance(default, ast.Call) and _name(default.func) in FIELD_FUNCS):
                continue
            if scope.lax(arg.annotation):
                out.append(f"{path}:{arg.lineno}: {CODE} lax boolean parameter '{arg.arg}' with a "
                           f"{_name(default.func)}(...) default: use zbm_guards.strict_bool.WireBool or StrictBool")
    return out


def _files(target: Path) -> Iterator[Path]:
    if target.is_dir():
        yield from sorted(p for p in target.rglob("*.py") if "__pycache__" not in p.parts)
    else:
        yield target


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: guards_lint.py <file-or-dir> [...]", file=sys.stderr)
        return 2
    findings: list[str] = []
    for arg in argv:
        for f in _files(Path(arg)):
            try:
                findings += lint_source(f.read_text(encoding="utf-8"), str(f))
            except (OSError, SyntaxError, UnicodeDecodeError) as e:
                print(f"guards_lint: cannot read {f}: {type(e).__name__}", file=sys.stderr)
                return 2
    for line in findings:
        print(line)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
