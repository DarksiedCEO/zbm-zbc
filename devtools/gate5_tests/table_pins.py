"""Round 18 (class D): how a module's constants are read for the pins of oracle_tables.py, and how the pinned literals become
Python values again (K) for the tests that need one. No expected value lives here."""
import ast
import datetime as dt
import re
import types
from pathlib import Path

GATE5 = Path(__file__).resolve().parents[2] / "deploy/gate5"


def bound_names(tree):
    """Every name bound at module level (assignments, loops, with, try and if included), in order."""
    out = []

    def targets(t):
        if isinstance(t, ast.Name):
            out.append(t.id)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for x in t.elts:
                targets(x)
        elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name):
            out.append(t.value.id)

    def walk(body):
        for n in body:
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    targets(t)
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign)):
                targets(n.target)
            elif isinstance(n, ast.For):
                targets(n.target)
            for part in ("body", "orelse", "finalbody"):
                if not isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                    walk(getattr(n, part, []))
            for h in getattr(n, "handlers", []):
                walk(h.body)
    walk(tree.body)
    return list(dict.fromkeys(out))


class Reader:
    """plain(value): the literal form of a constant. A list and a tuple keep their order; a set is sorted; a lambda is its
    source text; every other type is refused, so nothing is pinned by accident as an opaque object."""

    def __init__(self, tree):
        self.lambdas = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Lambda):
                self.lambdas.setdefault(n.lineno, []).append(n)

    def plain(self, v):
        if v is None or type(v) in (bool, int, float, str):
            return v
        if type(v) is bytes:
            return {"bytes": v.decode("latin-1")}
        if type(v) in (tuple, list):
            return {type(v).__name__: [self.plain(x) for x in v]}
        if type(v) in (set, frozenset):
            return {"set": sorted((self.plain(x) for x in v), key=repr)}
        if type(v) is dict:
            return {"dict": [[self.plain(k), self.plain(x)] for k, x in v.items()]}
        if type(v) is types.SimpleNamespace:
            return {"row": [[k, self.plain(x)] for k, x in vars(v).items()]}
        if isinstance(v, re.Pattern):
            return {"re": v.pattern if type(v.pattern) is str else v.pattern.decode("latin-1"), "flags": v.flags}
        if type(v) is dt.timedelta:
            return {"seconds": v.total_seconds()}
        if type(v) is dt.datetime:
            return {"instant": v.isoformat()}
        if isinstance(v, types.FunctionType) and v.__name__ == "<lambda>":
            found = self.lambdas.get(v.__code__.co_firstlineno, [])
            if len(found) == 1:
                return {"lambda": ast.unparse(found[0])}
        if isinstance(v, int):  # a signal number or another enum: its value
            return int(v)
        raise TypeError("no literal form: " + type(v).__name__)


def python(p):
    """The Python value of a pinned literal (a lambda or pattern has none: its literal form is returned)."""
    if type(p) is not dict:
        return p
    kind = next(iter(p))
    if kind in ("tuple", "list"):
        return {"tuple": tuple, "list": list}[kind](python(x) for x in p[kind])
    if kind == "set":
        return {python(x) for x in p[kind]}
    if kind == "dict":
        return {python(k): python(v) for k, v in p[kind]}
    if kind == "row":
        return types.SimpleNamespace(**{k: python(v) for k, v in p[kind]})
    if kind == "seconds":
        return dt.timedelta(seconds=p[kind])
    return p


def _load():
    import oracle_tables
    return types.SimpleNamespace(**{m: types.SimpleNamespace(**{n: python(v) for n, v in t.items()})
                                    for m, t in oracle_tables.TABLES.items()})


K = _load() if (Path(__file__).resolve().parent / "oracle_tables.py").exists() else None


def parts(p, path=()):
    """Every place an entry can be deleted from a pinned literal: (path to its container, kind, index)."""
    if type(p) is not dict:
        return
    kind = next(iter(p))
    if kind not in ("tuple", "list", "set", "dict", "row"):
        return
    for i, x in enumerate(p[kind]):
        yield path, kind, i
        for sub in ((1, x[1]),) if kind in ("dict", "row") else ((None, x),):
            yield from parts(sub[1], path + ((i,) if sub[0] is None else (i, sub[0])))


def deleted(value, path, kind, i):
    """`value` (the REAL constant) without the i-th entry of the container at `path`; every container on the way is rebuilt,
    the original is untouched. Set entries are counted in the pinned (sorted) order."""
    def order(v):
        return sorted(v, key=lambda x: repr(Reader(ast.parse("")).plain(x))) if type(v) in (set, frozenset) else list(v)

    def go(v, path):
        if type(v) is dict:
            items = list(v.items())
            if not path:
                del items[i]
                return dict(items)
            k, x = items[path[0]]
            items[path[0]] = (k, go(x, path[2:]))
            return dict(items)
        if type(v) is types.SimpleNamespace:
            return types.SimpleNamespace(**go(vars(v), path))
        items = order(v)
        if not path:
            del items[i]
        else:
            items[path[0]] = go(items[path[0]], path[1:])
        return type(v)(items)
    return go(value, path)
