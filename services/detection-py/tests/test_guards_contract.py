"""Checks docs/rr/contracts/zbm-guards.md against the code (falcon section 1 contract test; C5, C6).

Every ``api:`` line must equal that module's ``__all__`` exactly, and every ``pinned-by:`` test must exist.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
CONTRACT = TESTS.parents[2] / "docs" / "rr" / "contracts" / "zbm-guards.md"
MODULES = ("zbm_guards.strict_bool", "zbm_guards.env", "zbm_guards.boundary", "zbm_guards.deadline",
           "zbm_guards.parity")


def _lines(prefix: str) -> list[str]:
    return [ln[len(prefix):].strip() for ln in CONTRACT.read_text(encoding="utf-8").splitlines()
            if ln.startswith(prefix)]


def _api() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for ln in _lines("api:"):
        mod, _, names = ln.partition(":")
        out[mod.strip()] = set(names.split())
    return out


def test_contract_lists_every_module_once():
    assert sorted(_api()) == sorted(MODULES)
    assert len(_lines("api:")) == len(MODULES)


@pytest.mark.parametrize("mod", MODULES)
def test_contract_api_equals_module_all(mod):
    m = importlib.import_module(mod)
    assert _api()[mod] == set(m.__all__)
    for name in m.__all__:
        assert hasattr(m, name), name


def test_every_pinned_test_exists():
    pins = _lines("pinned-by:")
    assert len(pins) >= 10
    for pin in pins:
        file, _, func = pin.partition("::")
        tree = ast.parse((TESTS / file).read_text(encoding="utf-8"))
        names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        assert func in names, pin


def test_a_drifted_contract_is_detected(tmp_path, monkeypatch):
    """C7: the check fails when the contract and the code disagree."""
    text = CONTRACT.read_text(encoding="utf-8").replace(" strict_bool wire_bool", " strict_bool")
    fake = tmp_path / "c.md"
    fake.write_text(text, encoding="utf-8")
    monkeypatch.setattr(__import__(__name__), "CONTRACT", fake)
    with pytest.raises(AssertionError):
        test_contract_api_equals_module_all("zbm_guards.strict_bool")
