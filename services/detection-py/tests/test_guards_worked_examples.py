"""Worked examples: the real cases from the Falcon sweep (/home/claude/aegis/sweep-2026-12-11, subject
claude/rr-integration-7-20261211 @ 37c45bc), each reproduced by SHAPE and shown refused by the shared block.

The lanes' code is not on this branch (it is based on main 87e98a58) and is not adopted here (that comes after the
red team), so each example copies the exact field, model config or expression the sweep cites (quoted below) and
shows (1) the bug reproduces with that shape and (2) the block refuses it. Fake data only.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

import parity_example_rr_store as example
import rr_report
from zbm_guards.env import EnvValueError, env_number, env_switch
from zbm_guards.deadline import Deadline
from zbm_guards.parity import ParityMismatch, assert_switch_off_parity
from zbm_guards.strict_bool import StrictBool, StrictBoolError, strict_bool

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "parity" / "rr_store_report.main.json"


# ---- C1-02 rr_recheck.py:217: FixRecord.applied_by_human ----------------------------------------------------------
# @37c45bc:  class _Strict(BaseModel): model_config = ConfigDict(extra="forbid", frozen=True)
#            class FixRecord(_Strict): ... applied_by_human: bool ...
#                @model_validator(mode="after") ... if self.applied_by_human is not True: raise ValueError(...)
# The lax bool turns "yes" / 1 / "true" into True BEFORE the `is not True` guard runs, so the guard never sees them.

class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _FixRecordAsFound(_Strict):
    applied_by_human: bool

    @model_validator(mode="after")
    def _applied_by_a_person(self) -> "_FixRecordAsFound":
        if self.applied_by_human is not True:
            raise ValueError("applied_by_human must be true")
        return self


class _FixRecordGuarded(_Strict):
    applied_by_human: StrictBool

    @model_validator(mode="after")
    def _applied_by_a_person(self) -> "_FixRecordGuarded":
        if self.applied_by_human is not True:
            raise ValueError("applied_by_human must be true")
        return self


@pytest.mark.parametrize("v", ["yes", 1, "true"])
def test_c1_02_applied_by_human_as_found_accepts_non_bools(v):
    assert _FixRecordAsFound.model_validate({"applied_by_human": v}).applied_by_human is True       # the bug


@pytest.mark.parametrize("v", ["yes", 1, "true"])
def test_c1_02_applied_by_human_guarded_refuses_them(v):
    with pytest.raises(ValidationError):
        _FixRecordGuarded.model_validate({"applied_by_human": v})
    with pytest.raises(ValidationError):
        _FixRecordGuarded.model_validate_json(json.dumps({"applied_by_human": v}))
    assert _FixRecordGuarded.model_validate_json('{"applied_by_human": true}').applied_by_human is True
    with pytest.raises(ValidationError):
        _FixRecordGuarded.model_validate_json('{"applied_by_human": false}')     # the person check still applies


# ---- C1-03 zbm_schema/refunds.py:102-110 and C1-04 zbm_schema/shipping_fee.py:69-80: completeness flags ---------
# @37c45bc:  class OrderRefundRecord(BaseModel): model_config = ConfigDict(frozen=True, extra="forbid")
#                cancelled: bool / edited: bool / lines_complete: bool / codes_complete: bool
#            class ShipFeeOrderRecord(_Frozen): cancelled / edited / lines_complete / shipping_complete: bool
# These flags gate R1/R2 refund figures and the shipping-fee figures (money: C8 risk if "false" reads as complete).

REFUND_FLAGS = ("cancelled", "edited", "lines_complete", "codes_complete")
SHIP_FLAGS = ("cancelled", "edited", "lines_complete", "shipping_complete")


def _flags_model(name: str, flags: tuple[str, ...], kind: object, *, strict: bool = False) -> type[BaseModel]:
    cfg = ConfigDict(frozen=True, extra="forbid", strict=strict) if strict else ConfigDict(frozen=True, extra="forbid")
    return type(name, (BaseModel,), {"model_config": cfg, "__annotations__": dict.fromkeys(flags, kind)})


@pytest.mark.parametrize("flags", [REFUND_FLAGS, SHIP_FLAGS], ids=["refunds", "shipping_fee"])
@pytest.mark.parametrize("v", ["yes", "on", "false", 0])
def test_c1_03_04_completeness_flags_as_found_accept_non_bools(flags, v):
    m = _flags_model("AsFound", flags, bool)
    body = dict.fromkeys(flags, True) | {"lines_complete": v}
    assert m.model_validate_json(json.dumps(body)).lines_complete in (True, False)      # accepted: the bug


@pytest.mark.parametrize("flags", [REFUND_FLAGS, SHIP_FLAGS], ids=["refunds", "shipping_fee"])
@pytest.mark.parametrize("fix", ["StrictBool", "strict=True"])
@pytest.mark.parametrize("v", ["yes", "on", "false", 0])
def test_c1_03_04_both_fixes_refuse_every_flag(flags, fix, v):
    m = _flags_model("Fixed", flags, StrictBool) if fix == "StrictBool" else _flags_model("Fixed", flags, bool,
                                                                                         strict=True)
    for f in flags:
        body = dict.fromkeys(flags, True) | {f: v}
        with pytest.raises(ValidationError):
            m.model_validate_json(json.dumps(body))
    assert m.model_validate_json(json.dumps(dict.fromkeys(flags, False))).lines_complete is False


# ---- C1-05 rr_recheck.py:316 PricingInput.numbers_consented (a CONSENT flag) ---------------------------------------
# @37c45bc:  class PricingInput(_Strict): vertical: Vertical / numbers_consented: bool / ...

class _PricingAsFound(_Strict):
    numbers_consented: bool


class _PricingGuarded(_Strict):
    numbers_consented: StrictBool


@pytest.mark.parametrize("v", ["yes", 1, "true", "on"])
def test_c1_05_consent_must_be_a_real_true(v):
    assert _PricingAsFound.model_validate({"numbers_consented": v}).numbers_consented is True       # the bug
    with pytest.raises(ValidationError):
        _PricingGuarded.model_validate({"numbers_consented": v})
    assert _PricingGuarded.model_validate_json('{"numbers_consented": true}').numbers_consented is True


# ---- C1-01 rr_report.py:409 coverage "covered" coerced with bool() -------------------------------------------------
# @37c45bc:  entry = {"agent_id": agent_id, ..., "covered": bool(c["covered"]), ...}
# A coverage of {"covered": "false"} renders the check as covered "yes".

def test_c1_01_covered_false_string():
    c = {"covered": "false", "why": "not read"}
    assert bool(c["covered"]) is True                                                   # the bug, as written
    with pytest.raises(StrictBoolError) as e:
        strict_bool(c["covered"], field="coverage.agents[*].covered")                   # the guarded read
    assert e.value.field == "coverage.agents[*].covered"
    assert strict_bool(False, field="covered") is False


def test_c1_01_report_input_errors_are_report_input_errors():
    """How a lane would wire it: a refused flag becomes rr_report's own ReportInputError (the CLI's exit 2)."""
    def covered(c: dict) -> bool:
        try:
            return strict_bool(c["covered"], field="covered")
        except StrictBoolError as e:
            raise rr_report.ReportInputError(str(e)) from None
    with pytest.raises(rr_report.ReportInputError, match="covered must be a boolean, got str"):
        covered({"covered": "false"})
    assert covered({"covered": True}) is True


# ---- C2-01 service.py:282-293 RR_STORE_SYNC_DEADLINE_SECONDS=nan passes the clamp ---------------------------------
# @37c45bc (and main):  deadline = float(env.get("RR_STORE_SYNC_DEADLINE_SECONDS") or DEFAULT_SYNC_DEADLINE_S)
#                       ... sync_deadline_s=min(max(deadline, 10.0), 600.0)
# nan survives min/max; every sync then raises ValueError (not StoreError) -> HTTP 500, after the ledger event and
# the daily budget slot are spent.

def _from_env_as_found(env: dict) -> float:
    try:
        deadline = float(env.get("RR_STORE_SYNC_DEADLINE_SECONDS") or 120.0)
    except ValueError:
        deadline = 120.0
    return min(max(deadline, 10.0), 600.0)


def _from_env_guarded(env: dict) -> float:
    return env_number(env, "RR_STORE_SYNC_DEADLINE_SECONDS", default=120.0, lo=10.0, hi=600.0, clamp=True)


@pytest.mark.parametrize("raw", ["nan", "NaN", "inf", "-inf", "1e999"])
def test_c2_01_non_finite_deadline(raw):
    found = _from_env_as_found({"RR_STORE_SYNC_DEADLINE_SECONDS": raw})
    assert math.isnan(found) or found in (10.0, 600.0)       # nan passes; inf is clamped only by luck of min/max
    with pytest.raises(EnvValueError) as e:                  # refused at startup, before any request is served
        _from_env_guarded({"RR_STORE_SYNC_DEADLINE_SECONDS": raw})
    assert e.value.name == "RR_STORE_SYNC_DEADLINE_SECONDS"
    with pytest.raises(ValueError):
        Deadline(float(raw))                                 # and the deadline type refuses it as well


def test_c2_01_nan_really_passes_the_clamp():
    assert math.isnan(_from_env_as_found({"RR_STORE_SYNC_DEADLINE_SECONDS": "nan"}))
    assert _from_env_guarded({}) == 120.0 and _from_env_guarded({"RR_STORE_SYNC_DEADLINE_SECONDS": "5"}) == 10.0


# ---- C5-01 service.py:138/:154/:162 switch docstring says "exactly 1" but the value is stripped --------------------
# @37c45bc:  def refund_checks_enabled(env) -> bool:
#                """... Anything but exactly "1" is off."""
#                return (env.get(REFUND_CHECKS_ENV) or "").strip() == "1"

def _refund_checks_as_found(env: dict) -> bool:
    return (env.get("RR_STORE_REFUND_CHECKS_ENABLED") or "").strip() == "1"


@pytest.mark.parametrize("raw", [" 1", "1\n", "\t1 "])
def test_c5_01_padded_switch(raw):
    env = {"RR_STORE_REFUND_CHECKS_ENABLED": raw}
    assert _refund_checks_as_found(env) is True                 # contradicts its own docstring
    with pytest.raises(StrictBoolError):
        env_switch(env, "RR_STORE_REFUND_CHECKS_ENABLED")       # one parser, one rule: exactly "1" or "0"
    assert env_switch({"RR_STORE_REFUND_CHECKS_ENABLED": "1"}, "RR_STORE_REFUND_CHECKS_ENABLED") is True


# ---- C4-02 rr_report.py:434-438 the report JSON gains five *_counts: null keys with every switch off ---------------
# @37c45bc:  "catalog_counts": cov.get("catalog") if isinstance(cov.get("catalog"), dict) else None,
#            "refund_counts": ..., "revenue_counts": ..., "shipping_fee_counts": ..., "payment_counts": ...
# The worked parity example (real store -> scan -> report path, main baseline recorded from 87e98a58) catches it.

FIVE = ("catalog_counts", "refund_counts", "revenue_counts", "shipping_fee_counts", "payment_counts")


def test_c4_02_five_null_count_keys_break_switch_off_parity(monkeypatch):
    real = rr_report.build_report

    def as_found(scan: dict) -> dict:
        rep = real(scan)
        cov = scan.get("store_coverage") or {}
        for key, src in zip(FIVE, ("catalog", "refunds", "revenue", "shipping_fee", "payments"), strict=True):
            rep[key] = cov.get(src) if isinstance(cov.get(src), dict) else None
        return rep
    monkeypatch.setattr(rr_report, "build_report", as_found)
    with pytest.raises(ParityMismatch, match="report_json") as e:
        assert_switch_off_parity(example.scenario, FIXTURE, switches=(example.SWITCH,))
    assert "[absent]" in str(e.value)


def test_c4_02_without_the_change_parity_holds():
    assert_switch_off_parity(example.scenario, FIXTURE, switches=(example.SWITCH,))
