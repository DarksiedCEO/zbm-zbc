"""zbm_guards.env rules: ONE parser for env switches and numbers (falcon C1, C2, C5; sweep 2026-12-11 C2-01, C5-01).

Written as rules first, with the planted-bug checks at the end (C7).
"""

from __future__ import annotations

import math

import pytest

from zbm_guards.env import SWITCH_WIRE, EnvValueError, env_number, env_switch
from zbm_guards.strict_bool import ENV_WIRE, StrictBoolError

S = "RR_X_ENABLED"
N = "RR_X_DEADLINE_SECONDS"


# ---- switches ---------------------------------------------------------------------------------------------------

def test_switch_wire_is_exactly_1_and_0_and_read_only():
    assert dict(SWITCH_WIRE) == {"1": True, "0": False}
    with pytest.raises(TypeError):
        SWITCH_WIRE["on"] = True  # type: ignore[index]


def test_switch_absent_is_off_and_exact_forms_map():
    assert env_switch({}, S) is False
    assert env_switch({S: "1"}, S) is True
    assert env_switch({S: "0"}, S) is False
    assert env_switch({"OTHER": "1"}, S) is False


@pytest.mark.parametrize("raw", [" 1", "1 ", "1\n", "\t1", "", " ", "01", "10", "true", "True", "false", "yes",
                                 "on", "off", "2", "-1", "1.0", "١"])
def test_anything_but_exactly_1_or_0_is_refused_naming_the_switch(raw):
    with pytest.raises(StrictBoolError) as e:
        env_switch({S: raw}, S)
    assert e.value.field == S and str(e.value) == f"{S} must be a boolean, got str"


def test_switch_with_another_wire():
    assert env_switch({S: "true"}, S, wire=ENV_WIRE) is True
    assert env_switch({S: "false"}, S, wire=ENV_WIRE) is False
    with pytest.raises(StrictBoolError):
        env_switch({S: "1"}, S, wire=ENV_WIRE)


# ---- numbers ----------------------------------------------------------------------------------------------------

def _num(raw, **kw):
    args = {"default": 120.0, "lo": 10.0, "hi": 600.0} | kw
    env = {} if raw is None else {N: raw}
    return env_number(env, N, **args)


def test_number_absent_is_the_default_as_float():
    assert _num(None) == 120.0 and type(_num(None, default=120, lo=10, hi=600)) is float


@pytest.mark.parametrize("raw,want", [("120", 120.0), ("10", 10.0), ("600", 600.0), ("7.5", None), ("+30", 30.0),
                                      ("30.", 30.0), (".5", None), ("599.999", 599.999)])
def test_plain_decimals_in_range(raw, want):
    if want is None:
        with pytest.raises(EnvValueError):
            _num(raw)
    else:
        assert _num(raw) == want


@pytest.mark.parametrize("raw", ["nan", "NaN", "-nan", "inf", "-inf", "Infinity", "1e3", "1E2", " 120", "120 ",
                                 "", "abc", "0x10", "1_000", "12,5", "--1", "١٢٠", "1" * 400])
def test_nan_inf_exponents_spaces_and_garbage_are_refused(raw):
    with pytest.raises(EnvValueError) as e:
        _num(raw)
    assert e.value.name == N and str(e.value).startswith(N)


def test_huge_literal_overflowing_to_inf_is_refused_even_when_clamping():
    big = "9" * 400
    assert math.isinf(float(big))
    with pytest.raises(EnvValueError, match="finite"):
        _num(big, clamp=True)


def test_out_of_range_is_refused_unless_clamping():
    for raw in ("9.99", "600.01", "-5"):
        with pytest.raises(EnvValueError, match=r"must be in \[10, 600\]"):
            _num(raw)
    assert _num("5", clamp=True) == 10.0 and _num("9000", clamp=True) == 600.0 and _num("50", clamp=True) == 50.0
    with pytest.raises(EnvValueError):
        _num("nan", clamp=True)


@pytest.mark.parametrize("kw", [{"default": math.nan}, {"lo": math.inf}, {"hi": math.nan}, {"default": 5.0},
                                {"default": 700.0}, {"lo": True}, {"default": "120"}])
def test_bad_bounds_are_a_programming_error(kw):
    with pytest.raises(ValueError) as e:
        _num(None, **kw)
    assert not isinstance(e.value, EnvValueError)


def test_error_text_never_echoes_the_value():
    with pytest.raises(EnvValueError) as e:
        _num("tok_SECRET")
    assert "SECRET" not in str(e.value)


# ---- C7: the rules fail against the planted bugs ----------------------------------------------------------------

def _planted_strip_switch(env, name):          # sweep C5-01: .strip() == "1" while the docstring says "exactly"
    return (env.get(name) or "").strip() == "1"


def _planted_clamp_number(env, name, *, default, lo, hi):   # sweep C2-01: float() then min(max()) lets nan through
    try:
        v = float(env.get(name) or default)
    except ValueError:
        v = default
    return min(max(v, lo), hi)


def _switch_rule(fn) -> None:
    try:
        fn({S: " 1"}, S)
    except StrictBoolError:
        return
    pytest.fail("a padded switch value was accepted")


def _number_rule(fn) -> None:
    try:
        v = fn({N: "nan"}, N, default=120.0, lo=10.0, hi=600.0)
    except EnvValueError:
        return
    pytest.fail(f"nan was accepted as {v!r}")


def test_rules_hold_for_the_real_parsers():
    _switch_rule(env_switch)
    _number_rule(env_number)


def test_rules_fail_against_the_planted_bugs():
    with pytest.raises(pytest.fail.Exception):
        _switch_rule(_planted_strip_switch)
    with pytest.raises(pytest.fail.Exception):
        _number_rule(_planted_clamp_number)


def test_default_may_sit_on_either_bound():
    assert env_number({}, N, default=10.0, lo=10.0, hi=600.0) == 10.0
    assert env_number({}, N, default=600.0, lo=10.0, hi=600.0) == 600.0
