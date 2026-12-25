"""A restart forgets which nonces were seen, so nothing that was signed before it is taken again (red team
REV-5). Through ``verifier_from_env``, as the service builds it. Made-up keys only."""

from __future__ import annotations

import hashlib
import json
import secrets

import pytest

import svc_identity as si

KEY = secrets.token_hex(32)
ENV = {si.KEYS_ENV: json.dumps({"audit_desk": [{"kid": "a", "key": KEY}]})}
BODY, PATH = b'{"client_id":"x"}', "/stores/sync"
T0 = 1_790_000_000.4


class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


def signed(at: float) -> dict:
    ts, nonce = str(int(at)), secrets.token_hex(16)
    return {si.H_CALLER: "audit_desk", si.H_KID: "a", si.H_TS: ts, si.H_NONCE: nonce, si.H_SIG: si.sign(
        bytes.fromhex(KEY), si.AUDIENCE, "audit_desk", "a", ts, nonce, "POST", PATH.encode(), BODY)}


def started(clock: Clock) -> si.Verifier:
    return si.verifier_from_env(ENV, si.Mode.ON, None, clock=clock)


def said(verifier: si.Verifier, headers: dict) -> str:
    try:
        verifier.verify(headers, "POST", PATH.encode(), hashlib.sha256(BODY).hexdigest(), PATH)
    except si.Denied as d:
        return d.reason
    return "taken"


@pytest.mark.parametrize("later", [1, 60, 119, 120])
def test_a_request_from_before_the_restart_is_not_taken_again(later):
    clock = Clock(T0)
    before, headers = started(clock), signed(T0)
    assert said(before, headers) == "taken" and said(before, headers) == "REPLAY"
    clock.t += later
    assert said(started(clock), headers) == "STALE"


def test_new_requests_are_taken_from_the_first_second_on():
    clock = Clock(T0)
    after = started(clock)
    assert said(after, signed(T0)) == "taken"                      # the same second
    clock.t += 90
    late = signed(T0 + 1)
    assert said(after, late) == "taken" and said(after, late) == "REPLAY"


def test_what_is_left_a_caller_whose_clock_runs_ahead():
    """The limit that ADR 0055 names."""
    clock = Clock(T0)
    headers = signed(T0 + 30)
    assert said(started(clock), headers) == "taken"
    clock.t += 20
    assert said(started(clock), headers) == "taken"
    clock.t += 11
    assert said(started(clock), headers) == "STALE"
