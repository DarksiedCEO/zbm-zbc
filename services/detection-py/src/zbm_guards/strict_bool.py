"""C1 truthy coercion: a non-boolean is never treated as a boolean (ADR 0056).

``strict_bool(value)`` returns ``value`` only when it is ``True`` or ``False`` itself. Anything else ("false", 0, "",
None, 1.0, a list) raises ``StrictBoolError``. Strings are accepted only when the caller lists them in ``wire``, and
only as exact matches of an exact ``str`` (no case folding, no trimming, no ``str`` subclasses).

Pydantic and FastAPI: ``StrictBool`` (JSON ``true``/``false`` only) and ``WireBool`` (also exactly ``"true"`` /
``"false"``, for query strings and headers) are real types that carry their own pydantic schema, so they hold in
every FastAPI parameter style, including the house style ``x: WireBool = Query(False)`` / ``= Header(False)``, where
an ``Annotated`` alias (pydantic's own ``StrictBool`` included) silently loses its validator (red team on 465b214,
p62). ``wire_bool({...})`` builds one with your own exact forms. A refused value answers 422 and is never echoed:
the error's ``input`` is ``REFUSED_PLACEHOLDER``. ``devtools/guards_lint.py`` flags the lax forms that remain
possible (``bool``, pydantic's ``StrictBool`` or an ``Annotated`` alias with a ``= Query(...)``-style default).
``StrictBoolError`` subclasses ``ValueError`` too, so code calling ``strict_bool`` inside a validator gets a 422.

The error text names the field and the refused value's type, never the value itself (it may be a secret).

Cookie (red team on 758db69, p63): Starlette parses the Cookie header as RFC 6265 section 5.2 tells a user agent to,
removing leading and trailing whitespace from each value, so ``flag= true`` reaches ``WireBool`` as ``"true"``. That
trimmed string is the cookie's value; every other non-wire form is still refused
(tests/test_guards_r3_strict_bool.py). Header values: the HTTP server strips leading and trailing whitespace
(optional whitespace, RFC 9110 section 5.5) before Starlette sees them; under uvicorn's h11 (and httptools)
``X-Flag:  true`` arrives as ``"true"``, which is the header's value. Query strings and bodies are not trimmed.

Environment switches and numbers: ``zbm_guards.env`` (``env_switch``, ``env_number``), built on ``strict_bool``.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, ClassVar, Final, NoReturn

from pydantic import GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic_core import PydanticCustomError, core_schema

__all__ = ["ENV_WIRE", "REFUSED_PLACEHOLDER", "StrictBool", "StrictBoolError", "WireBool", "WireSpecError",
           "strict_bool", "wire_bool"]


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


REFUSED_PLACEHOLDER: Final = "<refused>"


def _bool_schema(wire: Mapping[str, bool] | None) -> core_schema.CoreSchema:
    """Two steps, so a refused value never reaches an error report: step 1 maps it to REFUSED_PLACEHOLDER, step 2
    refuses anything that is not a bool (pydantic records step 2's input, the placeholder, as the error input)."""

    def to_bool_or_placeholder(value: object) -> object:
        try:
            return strict_bool(value, wire=wire)
        except StrictBoolError:
            return REFUSED_PLACEHOLDER

    def only_bool(value: object) -> bool:
        if value is True or value is False:
            return value
        raise PydanticCustomError("strict_bool", "value must be a boolean")

    return core_schema.chain_schema([core_schema.no_info_plain_validator_function(to_bool_or_placeholder),
                                     core_schema.no_info_plain_validator_function(only_bool)])


class _BoolType:
    """A validation type whose values are plain ``bool``. It carries its own pydantic schema, so FastAPI keeps it in
    every parameter style (``x: WireBool = Query(False)``, ``Header(False)``, ``Annotated[...]``) and in models."""

    __slots__ = ()
    _wire: ClassVar[Mapping[str, bool] | None] = None

    def __new__(cls, *args: object, **kwargs: object) -> NoReturn:
        raise TypeError(f"{cls.__name__} is a validation type; its values are plain bool")

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> core_schema.CoreSchema:
        return _bool_schema(cls._wire)

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: core_schema.CoreSchema,
                                     handler: GetJsonSchemaHandler) -> dict[str, str]:
        return {"type": "boolean"}


class StrictBool(_BoolType):
    """JSON ``true``/``false`` (Python ``True``/``False``) only: every string, number or null is refused."""

    __slots__ = ()


class WireBool(_BoolType):
    """``True``/``False`` or exactly the strings ``"true"``/``"false"`` (``ENV_WIRE``)."""

    __slots__ = ()
    _wire = ENV_WIRE


def wire_bool(wire: Mapping[str, bool] = ENV_WIRE) -> type[_BoolType]:
    """A validation type accepting ``True``/``False`` and exactly the listed wire forms (copied at call time)."""
    frozen: Mapping[str, bool] = MappingProxyType(dict(_check_wire(wire)))
    return type("WireBool", (_BoolType,), {"__slots__": (), "_wire": frozen})
