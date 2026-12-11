"""C1 truthy coercion: a non-boolean is never treated as a boolean (ADR 0056).

``strict_bool(value)`` returns ``value`` only when it is ``True`` or ``False`` itself. Anything else ("false", 0, "",
None, 1.0, a list) raises ``StrictBoolError``. Strings are accepted only when the caller lists them in ``wire``, and
only as exact matches of an exact ``str`` (no case folding, no trimming, no ``str`` subclasses).

Pydantic: for JSON body fields use ``StrictBool`` (pydantic's own, re-exported here): it accepts JSON ``true`` and
``false`` only. For values that arrive as strings (query strings, env-shaped config) use ``WireBool`` (``"true"`` /
``"false"``) or ``wire_bool({...})`` with your own exact forms. ``StrictBoolError`` subclasses ``ValueError`` so
pydantic reports it as a validation error (a 422 on a FastAPI route), never as an unhandled ``TypeError``.

The error text names the field and the refused value's type, never the value itself (it may be a secret).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Annotated, Any, Final

from pydantic import PlainValidator, StrictBool, WithJsonSchema

__all__ = ["ENV_WIRE", "StrictBool", "StrictBoolError", "WireBool", "WireSpecError", "env_switch", "strict_bool",
           "wire_bool"]


class StrictBoolError(TypeError, ValueError):
    """A value that is not ``True``/``False`` (or a listed wire form) was offered as a boolean."""

    def __init__(self, field: str, got: object) -> None:
        self.field = field
        self.got_type = type(got).__name__
        super().__init__(f"{field} must be a boolean, got {self.got_type}")


class WireSpecError(ValueError):
    """A ``wire`` mapping is not a mapping of non-empty, untrimmed ``str`` to ``bool``."""


ENV_WIRE: Final[Mapping[str, bool]] = MappingProxyType({"true": True, "false": False})


def _check_wire(wire: object) -> Mapping[str, bool]:
    if not isinstance(wire, Mapping):
        raise WireSpecError("wire must be a mapping of str to bool")
    for key, val in wire.items():
        if type(key) is not str or not key or key != key.strip():
            raise WireSpecError("wire keys must be non-empty strings without surrounding whitespace")
        if type(val) is not bool:
            raise WireSpecError("wire values must be True or False")
    return wire


def strict_bool(value: object, *, field: str = "value", wire: Mapping[str, bool] | None = None) -> bool:
    """Return ``value`` if it is ``True``/``False``, or ``wire[value]`` for an exact listed wire form; else raise."""
    if wire is not None:
        _check_wire(wire)
    if value is True or value is False:
        return value
    if wire is not None and type(value) is str and value in wire:
        return wire[value]
    raise StrictBoolError(field, value)


def env_switch(env: Mapping[str, str], name: str, *, wire: Mapping[str, bool] = ENV_WIRE) -> bool:
    """A feature switch from an environment mapping: absent is OFF; present must be an exact ``wire`` form.

    An empty string, "0", "False" or any other unlisted text raises ``StrictBoolError`` naming the switch, so a
    mistyped switch fails loudly at startup instead of silently turning a feature on.
    """
    raw = env.get(name)
    if raw is None:
        return False
    return strict_bool(raw, field=name, wire=wire)


def wire_bool(wire: Mapping[str, bool] = ENV_WIRE) -> Any:
    """A pydantic field type accepting ``True``/``False`` and exactly the listed wire forms (copied at call time)."""
    frozen: Mapping[str, bool] = MappingProxyType(dict(_check_wire(wire)))

    def validate(value: object) -> bool:
        return strict_bool(value, wire=frozen)

    check: Callable[[object], bool] = validate
    return Annotated[bool, PlainValidator(check), WithJsonSchema({"type": "boolean"})]


WireBool = wire_bool(ENV_WIRE)
