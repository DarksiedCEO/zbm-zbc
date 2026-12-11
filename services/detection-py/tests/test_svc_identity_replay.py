"""ADR 0055 hardening, Dec 11 2026 (red team creds-505c467): replay window, nonce-store isolation, secret hygiene.

- rt-revenant (High): a captured signed request replayed with 200 when its body was slowed past the original nonce's
  expiry. These tests drive the REAL api.py app (body-limit middleware -> FastAPI -> the signed dependency) through
  ASGI with a receive() that advances the verifier's clock between body chunks, across skews 5/10/29/120 and caller
  clocks ahead of, behind and in step with the verifier. The original request must be 200 (so the tests cannot pass
  vacuously) and every replay, at any header time and any upload duration, must be 401.
- rt-siphon: a denied route consumes no nonce; one caller filling its partition never refuses another caller; expiry
  work per request is bounded.
- aegis-security: no key material in start-up errors, their exception chains, asdict/vars/pickle.
- rt-mutagen M013: invalid keys JSON must refuse with ConfigError (not any exception).

Every key here is generated in the test (secrets.token_hex). Nothing is real.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import hashlib
import importlib.util
import json
import logging
import pickle
import secrets
import sys
import traceback
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import svc_identity as si

SRC = Path(__file__).resolve().parents[1] / "src"
T0 = 1_900_000_000
TARGET = b"/correlation/overlaps"
BODY = json.dumps({"findings": []}).encode()
_seq = 0


class Clock:
    def __init__(self, t: float):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t


def _key() -> str:
    return secrets.token_hex(32)


def load_api(monkeypatch, mode: str | None, keys: dict | None = None, **extra: str):
    global _seq
    for name in (si.MODE_ENV, si.KEYS_ENV, si.KEYS_FILE_ENV, si.REVOKED_ENV, si.SKEW_ENV, si.OVERLAP_ENV):
        monkeypatch.delenv(name, raising=False)
    if mode is not None:
        monkeypatch.setenv(si.MODE_ENV, mode)
    if keys is not None:
        monkeypatch.setenv(si.KEYS_ENV, json.dumps(keys))
    for k, v in extra.items():
        monkeypatch.setenv(k, v)
    _seq += 1
    spec = importlib.util.spec_from_file_location(f"api_svcid_replay_{_seq}", SRC / "api.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(spec.name, None)
    return mod


def verifier_of(api) -> si.Verifier:
    for cell in api.require_auth.__closure__ or ():
        if isinstance(cell.cell_contents, si.Verifier):
            return cell.cell_contents
    raise AssertionError("no Verifier behind require_auth")


def headers(caller: str, kid: str, key_hex: str, method: str, target: bytes, body: bytes, ts: int,
            nonce: str | None = None) -> list[tuple[bytes, bytes]]:
    nonce = nonce or secrets.token_hex(16)
    sig = si.sign(bytes.fromhex(key_hex), si.AUDIENCE, caller, kid, str(ts), nonce, method, target, body)
    return [(b"x-zbm-caller", caller.encode()), (b"x-zbm-key-id", kid.encode()), (b"x-zbm-timestamp", str(ts).encode()),
            (b"x-zbm-nonce", nonce.encode()), (b"x-zbm-signature", sig.encode())]


def asgi(app, method: str, target: bytes, hdrs: list[tuple[bytes, bytes]], body: bytes, on_chunk=None) -> int:
    """One request into the ASGI app; the body arrives in two chunks and on_chunk(i) runs before chunk i."""
    raw_path, _, qs = target.partition(b"?")
    half = len(body) // 2
    chunks = [body[:half], body[half:]] if body else [b""]
    h = list(hdrs) + [(b"content-length", str(len(body)).encode()), (b"host", b"detection.example.com")]
    if body:
        h.append((b"content-type", b"application/json"))
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
             "method": method, "scheme": "http", "path": raw_path.decode(), "raw_path": raw_path, "query_string": qs,
             "root_path": "", "headers": h, "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8000),
             "state": {}}
    sent: list[dict] = []

    async def run() -> None:
        idx = 0
        done = asyncio.Event()

        async def receive():
            nonlocal idx
            if idx < len(chunks):
                if on_chunk is not None:
                    on_chunk(idx)
                idx += 1
                return {"type": "http.request", "body": chunks[idx - 1], "more_body": idx < len(chunks)}
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(msg):
            sent.append(msg)

        try:
            await asyncio.wait_for(app(scope, receive, send), 30)
        finally:
            done.set()

    asyncio.run(run())
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def _app_with_clock(monkeypatch, skew: int):
    key = _key()
    api = load_api(monkeypatch, "on", {"orchestrator": [{"kid": "orch-a", "key": key}]},
                   **{si.SKEW_ENV: str(skew)})
    ver = verifier_of(api)
    clock = Clock(T0)
    ver.clock = clock
    return api, ver, clock, key


# --- rt-revenant: slow-body replay -------------------------------------------------------------------------------


@pytest.mark.parametrize("skew", [5, 10, 29, 120])
@pytest.mark.parametrize("lead", ["behind_max", "behind_half", "sync", "ahead_half", "ahead_max"])
def test_slow_body_replay_is_never_accepted(monkeypatch, caplog, skew, lead):
    # lead = how far the caller's clock is from the verifier's when it signs (inside the window by construction).
    d = {"behind_max": -skew, "behind_half": -(skew // 2), "sync": 0, "ahead_half": skew // 2, "ahead_max": skew}[lead]
    api, ver, clock, key = _app_with_clock(monkeypatch, skew)
    ts = T0 + d
    hdrs = headers("orchestrator", "orch-a", key, "POST", TARGET, BODY, ts)
    clock.t = T0
    assert asgi(api.app, "POST", TARGET, hdrs, BODY) == 200  # the legitimate request
    caplog.set_level(logging.WARNING, logger="detection.svcid")
    # Replay headers at every second the signed ts is still fresh, bodies trickled 0 s .. past the 30 s deadline-ish
    # (29 s) and past the window.
    for hdr_at in sorted({max(T0, ts - skew), T0, ts, ts + skew - 1, ts + skew}):
        if abs(hdr_at - ts) > skew or hdr_at < T0:
            continue
        for upload in sorted({0, 1, skew - 1, skew, skew + 1, 2 * skew + 1, 29}):
            def tick(i, hdr_at=hdr_at, upload=upload):
                clock.t = hdr_at if i == 0 else hdr_at + upload
            clock.t = hdr_at
            caplog.clear()
            status = asgi(api.app, "POST", TARGET, hdrs, BODY, on_chunk=tick)
            reasons = [r.getMessage() for r in caplog.records]
            assert status == 401, (skew, lead, hdr_at - T0, upload, reasons)
            end = hdr_at + upload
            want = "reason=REPLAY" if abs(end - ts) <= skew else "reason=STALE"
            assert any(want in m for m in reasons), (skew, lead, hdr_at - T0, upload, reasons)


@pytest.mark.parametrize("skew", [5, 10, 29, 120])
def test_fresh_slow_body_is_accepted_until_the_window_ends(monkeypatch, skew):
    # Positive control: a NEW request (fresh nonce) whose body ends exactly at ts + skew is accepted; one second later
    # it is STALE. So the fix refuses replays, not slow legitimate requests inside the window.
    api, ver, clock, key = _app_with_clock(monkeypatch, skew)
    for upload, want in [(skew, 200), (skew + 1, 401)]:
        hdrs = headers("orchestrator", "orch-a", key, "POST", TARGET, BODY, T0)

        def tick(i, upload=upload):
            clock.t = T0 if i == 0 else T0 + upload
        clock.t = T0
        assert asgi(api.app, "POST", TARGET, hdrs, BODY, on_chunk=tick) == want, (skew, upload)


def test_red_team_scenarios_exactly(monkeypatch):
    # rt-revenant's three measured scenarios (A, B, C), replayed here as regression tests.
    for skew, lead, hdr_at, upload in [(10, 0, 10, 11), (120, 100, 220, 21), (120, 120, 240, 0)]:
        api, ver, clock, key = _app_with_clock(monkeypatch, skew)
        ts = T0 + lead
        hdrs = headers("orchestrator", "orch-a", key, "POST", TARGET, BODY, ts)
        clock.t = T0
        assert asgi(api.app, "POST", TARGET, hdrs, BODY) == 200
        assert asgi(api.app, "POST", TARGET, hdrs, BODY) == 401

        def tick(i, hdr_at=hdr_at, upload=upload):
            clock.t = T0 + hdr_at + (upload if i else 0)
        clock.t = T0 + hdr_at
        assert asgi(api.app, "POST", TARGET, hdrs, BODY, on_chunk=tick) == 401, (skew, lead, hdr_at, upload)


def test_nonce_dropped_by_a_later_request_is_never_reaccepted():
    # A replay whose clock reading is older than a reading this cache already pruned with (a slow request, or a wall
    # clock stepping back) must not find an empty slot and be accepted.
    c = si.NonceCache(ttl_s=10)
    assert c.check_and_add("o", "n", 0, 0) == "OK"  # lives until 10
    for i in range(si.NONCE_EXPIRE_BATCH + 5):
        assert c.check_and_add("o", f"x{i}", 40, 50) == "OK"  # drops "n"
    assert c.check_and_add("o", "n", 0, 9) == "STALE"
    assert c.check_and_add("o", "n", 0, 10) == "STALE"


def test_future_dated_beyond_window_is_stale_at_nonce_time():
    c = si.NonceCache(ttl_s=10)
    assert c.check_and_add("o", "n", 21, 10) == "STALE"
    assert c.check_and_add("o", "n", 20, 10) == "OK"


def test_check_nonce_rejudges_freshness_with_its_own_reading():
    k = _key()
    ring = si.Keyring.from_env({si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": k}]})}, T0)
    clock = Clock(T0)
    v = si.Verifier(ring, max_skew_s=10, clock=clock)
    h = {a.decode(): b.decode() for a, b in headers("orchestrator", "o", k, "GET", b"/x", b"", T0)}
    s = v.check_headers(h)
    clock.t = T0 + 11  # the body took 11 s
    with pytest.raises(si.Denied) as e:
        v.check_nonce(s)
    assert (e.value.status, e.value.reason) == (401, "STALE")
    assert len(v.nonces) == 0


def test_verifier_refuses_a_nonce_window_shorter_than_skew():
    ring = si.Keyring({}, frozenset())
    with pytest.raises(ValueError):
        si.Verifier(ring, max_skew_s=120, nonces=si.NonceCache(ttl_s=119))
    si.Verifier(ring, max_skew_s=120, nonces=si.NonceCache(ttl_s=120))


def test_verify_runs_all_steps():
    k = _key()
    ring = si.Keyring.from_env({si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": k}]})}, T0)
    v = si.Verifier(ring, clock=Clock(T0))
    h = {a.decode(): b.decode() for a, b in headers("orchestrator", "o", k, "GET", b"/fixtures/orders", b"", T0)}
    empty = si.hashlib.sha256(b"").hexdigest()
    assert v.verify(h, "GET", b"/fixtures/orders", empty, "/fixtures/orders").caller == "orchestrator"
    with pytest.raises(si.Denied) as e:
        v.verify(h, "GET", b"/fixtures/orders", empty, "/fixtures/orders")
    assert e.value.reason == "REPLAY"


# --- rt-siphon: isolation and bounded expiry ----------------------------------------------------------------------


def test_denied_route_consumes_no_nonce_and_cannot_lock_out_orchestrator(monkeypatch):
    okey, ckey = _key(), _key()
    api = load_api(monkeypatch, "on", {"orchestrator": [{"kid": "orch-a", "key": ckey}],
                                       "onboarding": [{"kid": "onb-a", "key": okey}]})
    ver = verifier_of(api)
    ver.nonces = si.NonceCache(ttl_s=ver.max_skew_s, max_entries=20)
    clock = Clock(T0)
    ver.clock = clock
    body = b'{"client_id":"demo"}'
    for _ in range(50):  # onboarding hammers a route it is denied
        h = headers("onboarding", "onb-a", okey, "POST", b"/stores/sync", body, T0)
        assert asgi(api.app, "POST", b"/stores/sync", h, body) == 403
    assert len(ver.nonces) == 0
    for _ in range(20):  # then fills its own partition with routes it IS allowed
        h = headers("onboarding", "onb-a", okey, "POST", TARGET, BODY, T0)
        assert asgi(api.app, "POST", TARGET, h, BODY) == 200
    h = headers("onboarding", "onb-a", okey, "POST", TARGET, BODY, T0)
    assert asgi(api.app, "POST", TARGET, h, BODY) == 503  # its own partition is full: refused, never accepted
    h = headers("orchestrator", "orch-a", ckey, "POST", TARGET, BODY, T0)
    assert asgi(api.app, "POST", TARGET, h, BODY) == 200  # the orchestrator is unaffected


def test_replay_to_a_denied_route_stays_403_and_replay_to_allowed_is_401(monkeypatch):
    okey = _key()
    api = load_api(monkeypatch, "on", {"onboarding": [{"kid": "onb-a", "key": okey}]})
    verifier_of(api).clock = Clock(T0)
    body = b'{"client_id":"demo"}'
    h = headers("onboarding", "onb-a", okey, "POST", b"/stores/sync", body, T0)
    assert asgi(api.app, "POST", b"/stores/sync", h, body) == 403
    assert asgi(api.app, "POST", b"/stores/sync", h, body) == 403
    h = headers("onboarding", "onb-a", okey, "POST", TARGET, BODY, T0)
    assert asgi(api.app, "POST", TARGET, h, BODY) == 200
    assert asgi(api.app, "POST", TARGET, h, BODY) == 401


def test_expiry_work_per_request_is_bounded_and_amortized():
    c = si.NonceCache(ttl_s=10, max_entries=10_000)
    for i in range(5_000):
        assert c.check_and_add("o", f"a{i}", 0, 0) == "OK"
    part = c._parts["o"]
    assert len(part.heap) == 5_000
    assert c.check_and_add("o", "b0", 100, 100) == "OK"  # all 5,000 are now expired
    assert len(part.heap) == 5_000 + 1 - si.NONCE_EXPIRE_BATCH  # at most one batch dropped in this call
    for i in range(1, 200):
        c.check_and_add("o", f"b{i}", 100, 100)
    assert len(c) == 200 and len(part.heap) == 200  # every expired entry left within ~5,000 / 64 calls


def test_full_partition_drops_expired_beyond_the_batch_to_make_room():
    c = si.NonceCache(ttl_s=10, max_entries=si.NONCE_EXPIRE_BATCH * 2)
    for i in range(si.NONCE_EXPIRE_BATCH * 2):
        assert c.check_and_add("o", f"a{i}", 0, 0) == "OK"
    assert c.check_and_add("o", "late", 0, 0) == "FULL"
    assert c.check_and_add("o", "new", 100, 100) == "OK"


def test_nonce_reused_with_a_new_timestamp_after_expiry_is_kept_correctly():
    # A lingering expired entry (beyond the batch) must not shadow, and its heap twin must not delete, a new record.
    c = si.NonceCache(ttl_s=10, max_entries=1000)
    for i in range(si.NONCE_EXPIRE_BATCH):
        c.check_and_add("o", f"f{i}", 0, 0)
    c.check_and_add("o", "n", 0, 0)
    assert c.check_and_add("o", "n", 100, 100) == "OK"  # "n" was beyond this call's batch, so it lingered
    for i in range(10):
        c.check_and_add("o", f"g{i}", 100, 100)  # drains the old heap entries, including ("n", 10)
    assert c.check_and_add("o", "n", 100, 105) == "REPLAY"


# --- aegis-security: no key material in errors or serialisations --------------------------------------------------


def _chain_text(e: BaseException) -> str:
    parts = ["".join(traceback.format_exception(e))]
    seen = set()
    cur: BaseException | None = e
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        parts.append(repr(cur))
        parts.append(repr(getattr(cur, "doc", "")))
        parts.append(repr(getattr(cur, "object", "")))
        cur = cur.__context__ or cur.__cause__
    return "\n".join(parts)


def _assert_no_key(e: BaseException, key: str) -> None:
    text = _chain_text(e)
    for i in range(0, len(key) - 11):
        assert key[i:i + 12] not in text and key[i:i + 12].upper() not in text


@pytest.mark.parametrize("doc_of", [
    lambda k: {k: [{"kid": "orch-a", "key": k}]},  # key pasted as the caller name (aegis-security repro)
    lambda k: {k[:40]: [{"kid": "orch-a", "key": _key()}]},  # part of one
    lambda k: {"orchestrator": [{"kid": k, "key": _key()}]},  # key pasted as the kid
    lambda k: {"orchestrator": [{"kid": "orch-" + k[:40], "key": _key()}]},
])
def test_key_in_a_name_position_is_refused_without_echo(monkeypatch, doc_of):
    k = _key()
    with pytest.raises(si.ConfigError) as e:
        load_api(monkeypatch, "on", None, **{si.KEYS_ENV: json.dumps(doc_of(k))})
    _assert_no_key(e.value, k)


def test_unknown_caller_error_says_what_is_expected(monkeypatch):
    with pytest.raises(si.ConfigError, match="entry 2 names an unknown caller") as e:
        si.Keyring.from_env({si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "a", "key": _key()}],
                                                     "billing": [{"kid": "b", "key": _key()}]})}, T0)
    assert "orchestrator, onboarding, operator" in str(e.value)
    assert "billing" not in str(e.value)


@pytest.mark.parametrize("revoked_of", [lambda k: k, lambda k: k.upper(), lambda k: "ok-kid," + k + "x" * 10])
def test_key_in_the_revoked_list_is_refused_without_echo(revoked_of):
    k = _key()
    with pytest.raises(si.ConfigError) as e:
        si.Keyring.from_env({si.REVOKED_ENV: revoked_of(k)}, T0)
    _assert_no_key(e.value, k)


@pytest.mark.parametrize("raw_of", [lambda k: '{"orchestrator": [{"kid": "a", "key": "%s"}' % k,
                                    lambda k: '{"orchestrator": [{"kid": "a", "key": "%s"}]} trailing' % k,
                                    lambda k: "[" * 100_000 + k])
def test_invalid_json_refuses_with_config_error_and_no_raw_document(raw_of):
    # Kills rt-mutagen M013 (deleting this raise left every test passing) and closes the latent JSONDecodeError.doc
    # leak: the ConfigError has no __context__ / __cause__ carrying the raw keys JSON.
    k = _key()
    with pytest.raises(si.ConfigError, match="not valid JSON") as e:
        si.Keyring.from_env({si.KEYS_ENV: raw_of(k)}, T0)
    assert e.value.__context__ is None and e.value.__cause__ is None
    _assert_no_key(e.value, k)


def test_invalid_json_refuses_start_up(monkeypatch):
    with pytest.raises(si.ConfigError, match="not valid JSON"):
        load_api(monkeypatch, "on", None, **{si.KEYS_ENV: "{bad"})


def test_non_utf8_keys_file_has_no_raw_bytes_in_the_chain(tmp_path):
    k = _key()
    p = tmp_path / "k.json"
    p.write_bytes(('{"orchestrator": [{"kid": "a", "key": "%s"}]}' % k).encode() + b"\xff")
    with pytest.raises(si.ConfigError, match="not UTF-8") as e:
        si.Keyring.from_env({si.KEYS_FILE_ENV: str(p)}, T0)
    assert e.value.__context__ is None and e.value.__cause__ is None
    _assert_no_key(e.value, k)


def test_signed_and_key_serialisations_hold_no_secret():
    k = _key()
    ring = si.Keyring.from_env({si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": k}]})}, T0)
    v = si.Verifier(ring, clock=Clock(T0))
    h = {a.decode(): b.decode() for a, b in headers("orchestrator", "o", k, "GET", b"/x", b"", T0)}
    s = v.check_headers(h)
    raw = bytes.fromhex(k)
    for blob in (repr(dataclasses.asdict(s)), repr(s), str(s), repr(copy.deepcopy(s)), repr(dataclasses.astuple(s))):
        assert k not in blob and repr(raw)[2:20] not in blob and "secret" not in blob
    key = s.key
    with pytest.raises(TypeError):
        vars(key)
    with pytest.raises(TypeError):
        pickle.dumps(key)
    with pytest.raises(TypeError):
        pickle.dumps(s)
    assert copy.deepcopy(key) is key and copy.copy(key) is key
    with pytest.raises(AttributeError):
        key.secret = b"x"
    with pytest.raises(AttributeError):
        del key.secret
    assert str(key) == repr(key) == "<svcid key orchestrator/o redacted>"
    with pytest.raises(TypeError):
        json.dumps(dataclasses.asdict(s))


# --- rt-mutagen M030 (Dec 11): the STALE refusal in check_nonce must be load-bearing --------------------------------


def test_pruned_nonce_replayed_after_clock_steps_back_is_401(monkeypatch, caplog):
    # Accepted at T0; later requests at T0+200 prune its nonce (its window ended at T0+120); the verifier clock then
    # steps back to T0+60, where the byte-identical replay is fresh by the clock and its nonce is gone. Only the
    # cache's horizon (STALE) stands between it and a 200.
    api, ver, clock, key = _app_with_clock(monkeypatch, 120)
    orig = headers("orchestrator", "orch-a", key, "POST", TARGET, BODY, T0)
    clock.t = T0
    assert asgi(api.app, "POST", TARGET, orig, BODY) == 200
    clock.t = T0 + 200
    for _ in range(3):
        assert asgi(api.app, "POST", TARGET, headers("orchestrator", "orch-a", key, "POST", TARGET, BODY, T0 + 200),
                    BODY) == 200
    nonce = dict(orig)[b"x-zbm-nonce"].decode()
    assert nonce not in ver.nonces._parts["orchestrator"].seen  # pruned
    clock.t = T0 + 60
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=si.log.name):
        assert asgi(api.app, "POST", TARGET, orig, BODY) == 401
    assert "reason=STALE" in caplog.text
    # The same at the Verifier: the refusal is STALE, raised by check_nonce, and records nothing.
    s = ver.check_headers({a.decode(): b.decode() for a, b in orig})
    with pytest.raises(si.Denied) as e:
        ver.check_nonce(s)
    assert (e.value.status, e.value.reason) == (401, "STALE")
    assert nonce not in ver.nonces._parts["orchestrator"].seen


# --- rt-blackout (Dec 11): a non-finite clock reading is never judged with -------------------------------------------

_BAD_READINGS = [float("nan"), float("inf"), float("-inf"), True, "1900000000", None, 10 ** 400]


@pytest.mark.parametrize("bad", _BAD_READINGS, ids=repr)
def test_finite_rejects_every_non_finite_or_non_numeric_reading(bad):
    assert si._finite(bad) is False


def test_finite_accepts_real_readings():
    assert si._finite(T0) is True and si._finite(float(T0)) is True and si._finite(0) is True


def _ring(k: str) -> si.Keyring:
    return si.Keyring.from_env({si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": k}]})}, T0)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")], ids=repr)
def test_non_finite_clock_refuses_at_headers_and_at_nonce_time(bad):
    k = _key()
    clock = Clock(T0)
    v = si.Verifier(_ring(k), max_skew_s=10, clock=clock)
    h = {a.decode(): b.decode() for a, b in headers("orchestrator", "o", k, "GET", b"/x", b"", T0)}
    clock.t = bad
    with pytest.raises(si.Denied) as e:
        v.check_headers(h)
    assert (e.value.status, e.value.reason) == (503, "CLOCK_UNUSABLE")
    clock.t = T0
    s = v.check_headers(h)
    clock.t = bad
    with pytest.raises(si.Denied) as e:
        v.check_nonce(s)
    assert (e.value.status, e.value.reason) == (503, "CLOCK_UNUSABLE")
    assert len(v.nonces) == 0
    # Explicit readings are judged the same way.
    with pytest.raises(si.Denied) as e:
        v.check_headers(h, now=bad)
    assert e.value.status == 503
    with pytest.raises(si.Denied) as e:
        v.check_nonce(s, now=bad)
    assert e.value.status == 503
    # And the clock coming back: the same request is fine, so nothing was poisoned.
    clock.t = T0
    v.check_nonce(s)
    assert len(v.nonces) == 1


def test_nan_clock_no_longer_accepts_a_long_stale_request():
    # rt-blackout's measured case: ts 100,000 s in the past was a 200 under a NaN clock.
    k = _key()
    v = si.Verifier(_ring(k), max_skew_s=10, clock=lambda: float("nan"))
    h = {a.decode(): b.decode() for a, b in headers("orchestrator", "o", k, "POST", TARGET, BODY, T0 - 100_000)}
    with pytest.raises(si.Denied) as e:
        v.verify(h, "POST", TARGET, hashlib.sha256(BODY).hexdigest(), "/correlation/overlaps")
    assert e.value.status == 503


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")], ids=repr)
def test_non_finite_clock_through_the_app_is_503_with_a_generic_detail(monkeypatch, bad):
    api, ver, clock, key = _app_with_clock(monkeypatch, 120)
    hdrs = headers("orchestrator", "orch-a", key, "POST", TARGET, BODY, T0)
    clock.t = bad
    r = TestClient(api.app).post(TARGET.decode(), content=BODY, headers={a.decode(): b.decode() for a, b in hdrs}
                                 | {"content-type": "application/json"})
    assert r.status_code == 503
    assert r.json() == {"detail": si.PUBLIC_503_CLOCK}
    assert r.headers.get("retry-after") == "1"
    assert len(ver.nonces) == 0
    clock.t = T0
    assert asgi(api.app, "POST", TARGET, hdrs, BODY) == 200  # the clock recovers, the request is judged normally


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")], ids=repr)
def test_nonce_cache_refuses_a_non_finite_reading_and_keeps_its_horizon(bad):
    c = si.NonceCache(ttl_s=10)
    assert c.check_and_add("o", "a", 100, 100) == "OK"
    assert c.check_and_add("o", "b", 100, bad) == "STALE"
    assert c._horizon == 100 and "b" not in c._parts["o"].seen
    assert c.check_and_add("o", "c", 105, 105) == "OK"  # +inf would have pinned the horizon and refused this
    assert c.check_and_add("o", "a", 100, 105) == "REPLAY"  # NaN would have let this through


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")], ids=repr)
def test_keyring_refuses_non_finite_readings(bad):
    k = _key()
    doc = {si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": k}]})}
    with pytest.raises(si.ConfigError, match="not a finite number"):
        si.Keyring.from_env(doc, bad)
    ring = _ring(k)
    assert ring.usable(T0) == 1 and ring.usable(bad) == 0
    assert ring.lookup("orchestrator", "o", bad) == (None, "CLOCK_UNUSABLE")
    assert ring.lookup("orchestrator", "o", T0)[1] == "OK"
    with pytest.raises(si.ConfigError):
        si.verifier_from_env(doc, si.Mode.ON, None, clock=lambda: bad)


# --- _Key: no secret through __getstate__, no second __init__ --------------------------------------------------------


def test_key_getstate_refuses_and_init_cannot_be_called_again():
    k = _key()
    key = _ring(k).lookup("orchestrator", "o", T0)[0]
    with pytest.raises(TypeError, match="not serializable"):
        key.__getstate__()
    with pytest.raises(AttributeError, match="immutable"):
        key.__init__("orchestrator", "o", b"\x00" * 32, None)
    assert key.secret == bytes.fromhex(k) and key.not_after is None
