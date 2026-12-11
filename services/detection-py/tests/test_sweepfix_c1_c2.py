"""Falcon sweep fixes C1-02 (class C1, truthy coercion) and C2-01 (class C2, unhandled error), Dec 11 2026.

C1-02: FixRecord.applied_by_human is the proof that a PERSON applied the fix; only a real boolean ``true`` is accepted
(Python ``True`` or JSON ``true``), never "yes", "true", 1 or 1.0.

C2-01: RR_STORE_SYNC_DEADLINE_SECONDS that is not a finite number (nan, inf, garbage) is clamped to the default at
startup; a StoreService is never constructed with a deadline a ShopifySession would refuse, so a sync can never fail
with a 500 after its rr_store_read_requested event and its daily budget slot are spent. Fake data only."""

from __future__ import annotations

import json
import math

import pytest
from pydantic import ValidationError

import rr_recheck
from _recheck_fx import finding_json, fix
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, order,
                          write_connections, write_secret)
from store_connector.service import DEFAULT_SYNC_DEADLINE_S, StoreService


# ---------------------------------------------------------------- C1-02
def _fix(**over):
    d = fix(finding_json())
    d.update(over)
    return d


@pytest.mark.parametrize("bad", ["yes", "true", "True", 1, 1.0, "1", "on"])
def test_applied_by_human_refuses_every_non_boolean(bad):
    with pytest.raises(ValidationError):
        rr_recheck.FixRecord.model_validate(_fix(applied_by_human=bad))
    with pytest.raises(ValidationError):
        rr_recheck.FixRecord.model_validate_json(json.dumps(_fix(applied_by_human=bad)))


@pytest.mark.parametrize("bad", [False, 0, "false", "", None])
def test_applied_by_human_false_or_empty_is_refused(bad):
    with pytest.raises(ValidationError):
        rr_recheck.FixRecord.model_validate(_fix(applied_by_human=bad))


def test_applied_by_human_true_is_accepted_from_python_and_json():
    assert rr_recheck.FixRecord.model_validate(_fix(applied_by_human=True)).applied_by_human is True
    assert rr_recheck.FixRecord.model_validate_json(json.dumps(_fix(applied_by_human=True))).applied_by_human is True


def test_the_sweep_probe_values_are_refused():
    for v in ("yes", 1, "true"):
        with pytest.raises(ValidationError):
            rr_recheck.FixRecord(**{**_fix(), "applied_by_human": v})


# ---------------------------------------------------------------- C2-01
@pytest.mark.parametrize("raw", ["nan", "NaN", "-nan", "inf", "-inf", "Infinity", "1e999", "abc", "", "  "])
def test_a_non_finite_or_garbage_deadline_is_the_default(raw):
    assert StoreService.from_env({"RR_STORE_SYNC_DEADLINE_SECONDS": raw})._deadline == DEFAULT_SYNC_DEADLINE_S


@pytest.mark.parametrize("raw,want", [("5", 10.0), ("10", 10.0), ("300", 300.0), ("601", 600.0), ("-3", 10.0),
                                      ("120.5", 120.5)])
def test_a_finite_deadline_is_still_clamped_10_to_600(raw, want):
    assert StoreService.from_env({"RR_STORE_SYNC_DEADLINE_SECONDS": raw})._deadline == want


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, 0.0, 0.99, 900.01, True, "120", None])
def test_a_service_is_never_built_with_a_deadline_a_session_would_refuse(bad):
    with pytest.raises(ValueError):
        StoreService(sync_deadline_s=bad)


@pytest.mark.parametrize("ok", [1, 1.0, 120.0, 900, 900.0])
def test_the_session_range_is_accepted(ok):
    assert StoreService(sync_deadline_s=ok)._deadline == ok


@pytest.mark.parametrize("raw", ["nan", "inf"])
def test_a_sync_from_the_env_deadline_is_answered_and_recorded_whole(tmp_path, raw):
    # The sweep probe (p_store_nan.py) end to end: no ValueError, a completed record after the requested one.
    d = StoreService.from_env({"RR_STORE_SYNC_DEADLINE_SECONDS": raw})._deadline
    fake = FakeShopify(orders=[order(1)])
    tok = write_secret(tmp_path, "acme.token", TOKEN)
    led, clock = MemoryLedger(), Clock()
    svc = StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]), ledger=led,
                       transport=fake.transport, monotonic=clock.monotonic, sleep=clock.sleep, now=lambda: NOW,
                       sync_deadline_s=d, compliance=AllowCompliance())
    out = svc.sync("acme")
    assert out
    types = [e["event_type"] for e in led.events]
    assert types[0] == "rr_store_read_requested" and len(types) == 2 and types[1] != "rr_store_read_requested"
    assert dict(svc._syncs_today) == {("acme", NOW.date().isoformat()): 1}
