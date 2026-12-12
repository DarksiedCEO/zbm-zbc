"""One way to read switches and numbers from the environment (ADR 0056; sweep 2026-12-11 C1, C2-01, C5-01).

``env_switch(env, NAME)``: a feature switch. Absent is OFF. Present, the raw text must be EXACTLY one of the wire
forms, default ``SWITCH_WIRE`` = ``"1"`` (on) / ``"0"`` (off), the repo's existing switch convention. Nothing is
stripped or case-folded: ``" 1"``, ``"1\\n"``, ``""``, ``"true"``, ``"yes"`` raise ``StrictBoolError`` naming the
switch, so a mistyped switch fails at startup instead of silently turning a feature on or off.

``env_number(env, NAME, default=, lo=, hi=)``: a finite decimal in ``[lo, hi]``. Absent is ``default``. Present,
the raw text must be a plain decimal (``120``, ``7.5``, ``-1``; no exponent, no spaces, no ``nan``/``inf``) whose
EXACT value lies inside the range (``10.0000000000000001`` is above 10, not rounded to it), else ``EnvValueError``
naming the variable. The result is never ``-0.0``. ``clamp=True`` clamps a finite in-format value into the range
instead of refusing it; ``nan``, ``inf`` and garbage are refused either way (``min(max(nan, lo), hi)`` is ``nan``:
the clamp idiom does not stop it).

Error texts name the variable, never the value.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType
from typing import Final

from .strict_bool import strict_bool

__all__ = ["SWITCH_WIRE", "EnvValueError", "env_number", "env_switch"]

SWITCH_WIRE: Final[Mapping[str, bool]] = MappingProxyType({"1": True, "0": False})
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")     # ASCII digits only: \d also matches other scripts


class EnvValueError(ValueError):
    """An environment variable that is set but not acceptable. ``name`` is the variable."""

    def __init__(self, name: str, why: str) -> None:
        self.name = name
        super().__init__(f"{name} {why}")


def env_switch(env: Mapping[str, str], name: str, *, wire: Mapping[str, bool] = SWITCH_WIRE) -> bool:
    """Absent: False. Present: exactly a ``wire`` form, else ``StrictBoolError`` naming ``name``."""
    raw = env.get(name)
    if raw is None:
        return False
    return strict_bool(raw, field=name, wire=wire)


def env_number(env: Mapping[str, str], name: str, *, default: float, lo: float, hi: float,
               clamp: bool = False) -> float:
    """A finite plain-decimal number in ``[lo, hi]``; ``default`` when absent."""
    for v in (default, lo, hi):
        if type(v) not in (int, float) or not math.isfinite(v):
            raise ValueError("default, lo and hi must be finite numbers")
    if not lo <= default <= hi:
        raise ValueError("default must lie in [lo, hi]")
    raw = env.get(name)
    if raw is None:
        return float(default)
    if type(raw) is not str or not _DECIMAL.fullmatch(raw):
        raise EnvValueError(name, "must be a plain decimal number")
    exact = Decimal(raw)
    if not math.isfinite(float(exact)):     # a 400-digit literal overflows to inf
        raise EnvValueError(name, "must be a finite number")
    low, high = Decimal(lo), Decimal(hi)    # the floats' exact values: no literal rounds into range
    if clamp:
        exact = min(max(exact, low), high)
    elif not low <= exact <= high:
        raise EnvValueError(name, f"must be in [{lo:g}, {hi:g}]")
    return float(exact) + 0.0               # + 0.0 turns -0.0 into 0.0
