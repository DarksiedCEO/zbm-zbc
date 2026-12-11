"""zbm_guards C1 rules (falcon doctrine, Dec 11 2026): a non-boolean is never treated as a boolean.

Written before the implementation (falcon section 1). Each rule names what it refuses; the planted-bug tests at the
end show the rules fail against the truthy coercion they exist to stop (C7).
"""

from __future__ import annotations

import random
from decimal import Decimal
from fractions import Fraction

import pytest
from pydantic import BaseModel, ValidationError

from zbm_guards import strict_bool as sb
from zbm_guards.strict_bool import (ENV_WIRE, StrictBool, StrictBoolError, WireBool, WireSpecError, env_switch,
                                    strict_bool, wire_bool)

# Every value a 2019-style `bool(x)` / `if x:` would have turned into a boolean.
NOT_BOOLS = ["false", "False", "true", "True", "0", "1", "", " ", "no", "yes", "off", "on", 0, 1, -1, 2, 0.0, 1.0,
             float("nan"), Decimal("0"), Fraction(1, 1), None, [], [True], {}, {"x": False}, (), set(), b"",
             b"false", bytearray(b"1"), object(), 1j]


# ---- rule 1: only the two bool singletons pass ----------------------------------------------------------------

def test_real_bools_pass_unchanged():
    assert strict_bool(True) is True
    assert strict_bool(False) is False


@pytest.mark.parametrize("value", NOT_BOOLS, ids=lambda v: f"{type(v).__name__}:{v!r}"[:40])
def test_every_non_bool_is_refused_with_a_typed_error(value):
    with pytest.raises(StrictBoolError) as e:
        strict_bool(value)
    assert e.value.got_type == type(value).__name__
    assert e.value.field == "value"


def test_error_is_both_type_and_value_error_so_pydantic_turns_it_into_a_422():
    assert issubclass(StrictBoolError, TypeError) and issubclass(StrictBoolError, ValueError)


def test_error_text_never_echoes_the_refused_value():
    secret = "tok_SECRET_do_not_log_555-0142"
    with pytest.raises(StrictBoolError) as e:
        strict_bool(secret, field="send_receipts")
    assert secret not in str(e.value) and "SECRET" not in repr(e.value)
    assert str(e.value) == "send_receipts must be a boolean, got str"


def test_randomised_values_never_coerce():
    rng = random.Random(20261211)
    pool = [lambda: rng.randint(-5, 5), lambda: rng.random(), lambda: rng.choice(["true", "false", "1", "0", ""]),
            lambda: None, lambda: [rng.random()], lambda: str(rng.random())]
    for _ in range(2000):
        v = rng.choice(pool)()
        with pytest.raises(StrictBoolError):
            strict_bool(v)


# ---- rule 2: wire forms only when explicitly listed, matched exactly ---------------------------------------------

def test_listed_wire_forms_map_exactly():
    assert strict_bool("true", wire=ENV_WIRE) is True
    assert strict_bool("false", wire=ENV_WIRE) is False
    assert strict_bool(True, wire=ENV_WIRE) is True
    assert strict_bool(False, wire=ENV_WIRE) is False


@pytest.mark.parametrize("value", ["TRUE", "False", " true", "true ", "1", "0", "", "yes", 1, 0, None, b"true"])
def test_unlisted_or_inexact_wire_forms_are_refused(value):
    with pytest.raises(StrictBoolError):
        strict_bool(value, wire=ENV_WIRE)


def test_a_str_subclass_is_not_a_wire_form():
    class Sneaky(str):
        pass
    with pytest.raises(StrictBoolError):
        strict_bool(Sneaky("true"), wire=ENV_WIRE)


def test_custom_wire_is_honoured_and_env_wire_is_read_only():
    assert strict_bool("on", wire={"on": True, "off": False}) is True
    assert strict_bool("off", wire={"on": True, "off": False}) is False
    with pytest.raises(TypeError):
        ENV_WIRE["yes"] = True  # type: ignore[index]
    assert dict(ENV_WIRE) == {"true": True, "false": False}


@pytest.mark.parametrize("wire", [{"true": 1}, {"true": "yes"}, {1: True}, {"": True}, {" on": True},
                                  {"on ": True}, ["true"], "true", {"x": None}])
def test_a_malformed_wire_spec_is_refused_even_for_a_real_bool(wire):
    with pytest.raises(WireSpecError):
        strict_bool(True, wire=wire)
    with pytest.raises(WireSpecError):
        wire_bool(wire)


# ---- rule 3: environment switches are off unless set to an exact wire form ---------------------------------------

def test_env_switch_absent_is_off():
    assert env_switch({}, "RR_X_ENABLED") is False


def test_env_switch_exact_forms():
    assert env_switch({"RR_X_ENABLED": "true"}, "RR_X_ENABLED") is True
    assert env_switch({"RR_X_ENABLED": "false"}, "RR_X_ENABLED") is False


@pytest.mark.parametrize("raw", ["", "0", "1", "False", "TRUE", "yes", " true"])
def test_env_switch_refuses_anything_else_naming_the_switch(raw):
    with pytest.raises(StrictBoolError) as e:
        env_switch({"RR_X_ENABLED": raw}, "RR_X_ENABLED")
    assert e.value.field == "RR_X_ENABLED"


def test_env_switch_custom_wire():
    assert env_switch({"S": "1"}, "S", wire={"1": True, "0": False}) is True
    assert env_switch({"S": "0"}, "S", wire={"1": True, "0": False}) is False


# ---- rule 4: pydantic models ------------------------------------------------------------------------------------

class _Body(BaseModel):
    flag: StrictBool


class _Wire(BaseModel):
    flag: WireBool


def test_pydantic_strictbool_reexport_refuses_strings_and_ints_on_the_json_path():
    assert _Body.model_validate_json('{"flag": true}').flag is True
    assert _Body.model_validate_json('{"flag": false}').flag is False
    for raw in ('{"flag": "false"}', '{"flag": 0}', '{"flag": 1}', '{"flag": null}', '{"flag": ""}'):
        with pytest.raises(ValidationError):
            _Body.model_validate_json(raw)
    for v in ("false", 0, 1, None, "true"):
        with pytest.raises(ValidationError):
            _Body.model_validate({"flag": v})


def test_wirebool_accepts_bools_and_listed_forms_only():
    assert _Wire.model_validate({"flag": True}).flag is True
    assert _Wire.model_validate({"flag": "false"}).flag is False
    assert _Wire.model_validate_json('{"flag": "true"}').flag is True
    for v in ("False", 0, 1, None, "", "yes", 1.0):
        with pytest.raises(ValidationError):
            _Wire.model_validate({"flag": v})


def test_wire_bool_builder_and_json_schema():
    class Custom(BaseModel):
        flag: wire_bool({"on": True, "off": False})
    assert Custom.model_validate({"flag": "on"}).flag is True
    assert Custom.model_validate({"flag": "off"}).flag is False
    with pytest.raises(ValidationError):
        Custom.model_validate({"flag": "true"})
    assert Custom.model_json_schema()["properties"]["flag"]["type"] == "boolean"


def test_wire_bool_copies_the_spec_so_later_edits_cannot_widen_it():
    spec = {"on": True}

    class Custom(BaseModel):
        flag: wire_bool(spec)
    spec["yes"] = True
    with pytest.raises(ValidationError):
        Custom.model_validate({"flag": "yes"})


# ---- C7: the rules fail against the planted bug -----------------------------------------------------------------

def _planted_truthy(value, *, field="value", wire=None):   # the 2019-style bug: bool(x)
    return bool(value)


def _planted_wire_casefold(value, *, field="value", wire=None):   # a looser bug: case-insensitive wire match
    if isinstance(value, str) and wire is not None and value.lower() in wire:
        return wire[value.lower()]
    return strict_bool(value, field=field, wire=wire)


def _rule_refuses_non_bools(fn) -> None:
    """The C1 rule as a reusable check: every NOT_BOOLS value and every inexact wire form must be refused."""
    for v in NOT_BOOLS:
        try:
            fn(v)
        except StrictBoolError:
            continue
        pytest.fail(f"non-bool {type(v).__name__} accepted")
    for v in ("TRUE", "False"):
        try:
            fn(v, wire=ENV_WIRE)
        except StrictBoolError:
            continue
        pytest.fail("inexact wire form accepted")


def test_the_rule_holds_for_the_real_function():
    _rule_refuses_non_bools(strict_bool)
    assert sb.strict_bool is strict_bool


@pytest.mark.parametrize("planted", [_planted_truthy, _planted_wire_casefold])
def test_the_rule_fails_against_planted_coercion(planted):
    with pytest.raises(pytest.fail.Exception):
        _rule_refuses_non_bools(planted)
