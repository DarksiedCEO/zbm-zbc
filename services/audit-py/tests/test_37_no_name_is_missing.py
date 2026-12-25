"""Every name that a module of the desk uses is there. A merge without a conflict once left ``serve.py`` with
a class that
was used and gone: the program would have broken only at the moment it wanted to refuse a start."""

import builtins
import importlib
import types
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


def used(code: types.CodeType):
    import dis

    for i in dis.get_instructions(code):
        if i.opname in ("LOAD_GLOBAL", "LOAD_NAME"):
            yield i.argval
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            yield from used(c)


@pytest.mark.parametrize("name", sorted(p.stem for p in SRC.glob("*.py")))
def test_no_name_is_used_and_gone(name):
    module = importlib.import_module(name)
    code = compile((SRC / f"{name}.py").read_text(), name, "exec")
    inside = set()  # names of class bodies

    def bodies(c):
        for x in c.co_consts:
            if isinstance(x, types.CodeType):
                inside.update(x.co_names if x.co_name[:1].isupper() or x.co_name == "<module>" else ())
                bodies(x)

    bodies(code)
    gone = {n for n in used(code) if not hasattr(module, n) and not hasattr(builtins, n)}
    typing_only = {n for n in gone if n in inside}
    assert gone - typing_only == set()


def test_it_notices():
    code = compile("def f():\n    raise CannotStart('x')\n", "x", "exec")
    assert "CannotStart" in set(used(code))
