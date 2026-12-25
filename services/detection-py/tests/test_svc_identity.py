"""ADR 0055: per-service identity on detection-py (signed requests, per-route allowlist, rotation, revocation).

Every key here is generated in the test (secrets.token_hex) or is the fixed, public test-vector key bytes(range(32)).
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import logging
import secrets
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import svc_identity as si

SRC = Path(__file__).resolve().parents[1] / "src"
LEGACY = "test-shared-secret-do-not-use-in-production"  # conftest's ZBM_SERVICE_TOKEN
ORDERS_BODY = json.dumps({"client_id": "demo", "orders": []}).encode()
_seq = 0


def _key() -> str:
    return secrets.token_hex(32)


def _future(seconds: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds))


def _past(seconds: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))


def load_api(monkeypatch, mode: str | None, keys: dict | None = None, **extra: str):
    """A fresh copy of api.py imported under the given switch, as its own module (the shared `api` is untouched)."""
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
    spec = importlib.util.spec_from_file_location(f"api_svcid_{_seq}", SRC / "api.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(spec.name, None)
    return mod


def signed_headers(caller: str, kid: str, key_hex: str, method: str, target: str, body: bytes = b"",
                   ts: int | None = None, nonce: str | None = None, audience: str = si.AUDIENCE) -> dict:
    ts_s = str(int(time.time()) if ts is None else ts)
    nonce = nonce or secrets.token_hex(16)
    sig = si.sign(bytes.fromhex(key_hex), audience, caller, kid, ts_s, nonce, method, target.encode(), body)
    h = {"X-ZBM-Caller": caller, "X-ZBM-Key-Id": kid, "X-ZBM-Timestamp": ts_s, "X-ZBM-Nonce": nonce,
         "X-ZBM-Signature": sig}
    if body:
        h["Content-Type"] = "application/json"
    return h


@pytest.fixture
def three(monkeypatch):
    """Mode on, one key per caller."""
    keys = {c: _key() for c in ("orchestrator", "onboarding", "operator")}
    api = load_api(monkeypatch, "on", {c: [{"kid": f"{c[:4]}-a", "key": k}] for c, k in keys.items()})
    return TestClient(api.app), {c: (f"{c[:4]}-a", k) for c, k in keys.items()}


def call(client, caller_kid_key, caller, method, path, body=b"", **kw):
    kid, key = caller_kid_key[caller]
    h = signed_headers(caller, kid, key, method, path, body, **kw)
    return client.request(method, path, content=body or None, headers=h)


# --- wire format ------------------------------------------------------------------------------------------------


def test_known_vector():
    # Same value as orchestrator-go internal/client/svcid_test.go TestKnownVector, and as `openssl dgst -sha256 -mac
    # HMAC -macopt hexkey:000102...1f` over the ADR's canonical string.
    sig = si.sign(bytes(range(32)), "detection-py", "orchestrator", "orch-2026-12a", "1765400000",
                  "00112233445566778899aabbccddeeff", "POST", b"/agents/discount-misuse/detect",
                  b'{"client_id":"demo","orders":[]}')
    assert sig == "v1=0a62675240342de7ce260baef31182906b45034ef0cf667f04b0ae598cd914e6"


def test_every_canonical_field_is_bound():
    base = dict(audience="detection-py", caller="orchestrator", kid="k1", timestamp="1", nonce="0" * 32,
                method="GET", target=b"/fixtures/orders", body_sha256_hex=hashlib.sha256(b"").hexdigest())
    ref = si.canonical(**base)
    for field, other in [("audience", "ledger-rust"), ("caller", "onboarding"), ("kid", "k2"), ("timestamp", "2"),
                         ("nonce", "1" * 32), ("method", "POST"), ("target", b"/fixtures/orders?x=1"),
                         ("body_sha256_hex", hashlib.sha256(b"x").hexdigest())]:
        assert si.canonical(**{**base, field: other}) != ref, field


# --- happy path and least privilege ------------------------------------------------------------------------------


def test_orchestrator_signed_reaches_its_routes(three):
    client, ck = three
    assert call(client, ck, "orchestrator", "GET", "/fixtures/orders").status_code == 200
    r = call(client, ck, "orchestrator", "POST", "/agents/discount-misuse/detect", ORDERS_BODY)
    assert r.status_code == 200, r.text
    assert r.json() == {"findings": []}


@pytest.mark.parametrize("caller,method,path,body", [
    ("orchestrator", "POST", "/stores/sync", b'{"client_id": "demo"}'),
    ("orchestrator", "GET", "/stores/demo/status", b""),
    ("orchestrator", "GET", "/fixtures/customers", b""),
    ("onboarding", "GET", "/fixtures/orders", b""),
    ("onboarding", "POST", "/stores/snapshot", b'{"client_id": "demo"}'),
    ("operator", "POST", "/agents/discount-misuse/detect", ORDERS_BODY),
    ("operator", "GET", "/fixtures/orders", b""),
])
def test_wrong_service_for_route_is_403(three, caller, method, path, body):
    client, ck = three
    r = call(client, ck, caller, method, path, body)
    assert r.status_code == 403
    assert r.json() == {"detail": si.PUBLIC_403}


def test_allowed_routes_for_onboarding_and_operator(three):
    client, ck = three
    assert call(client, ck, "onboarding", "POST", "/agents/discount-misuse/detect", ORDERS_BODY).status_code == 200
    assert call(client, ck, "onboarding", "POST", "/correlation/overlaps",
                b'{"findings": []}').status_code == 200
    assert call(client, ck, "operator", "GET", "/stores/demo/status").status_code == 200


def test_every_allowlisted_route_exists_in_the_app(monkeypatch):
    api = load_api(monkeypatch, None)
    real = {(m, r.path) for r in api.app.routes for m in getattr(r, "methods", ()) or ()}
    for caller, routes in si.ROUTE_ALLOWLIST.items():
        missing = routes - real
        assert not missing, (caller, missing)


def test_caller_cannot_sign_as_another(three):
    client, ck = three
    kid, key = ck["onboarding"]
    h = signed_headers("orchestrator", kid, key, "GET", "/fixtures/orders")  # onboarding's kid under another name
    assert client.get("/fixtures/orders", headers=h).status_code == 401


# --- authentication failures (all 401, same body) ------------------------------------------------------------------


def _assert_401(r):
    assert r.status_code == 401
    assert r.json() == {"detail": si.PUBLIC_401}
    assert r.headers["www-authenticate"] == "ZBM-HMAC-SHA256"


def test_bare_bearer_refused_when_on(three):
    client, _ = three
    _assert_401(client.get("/fixtures/orders", headers={"Authorization": f"Bearer {LEGACY}"}))
    _assert_401(client.get("/fixtures/orders"))


@pytest.mark.parametrize("drop", ["X-ZBM-Caller", "X-ZBM-Key-Id", "X-ZBM-Timestamp", "X-ZBM-Nonce"])
def test_missing_header_is_401(three, drop):
    client, ck = three
    h = signed_headers("orchestrator", *ck["orchestrator"], "GET", "/fixtures/orders")
    del h[drop]
    _assert_401(client.get("/fixtures/orders", headers=h))


@pytest.mark.parametrize("name,value", [
    ("X-ZBM-Signature", "v1=" + "0" * 63), ("X-ZBM-Signature", "v2=" + "0" * 64), ("X-ZBM-Nonce", "ab" * 15),
    ("X-ZBM-Nonce", "AB" * 16), ("X-ZBM-Timestamp", "-5"), ("X-ZBM-Key-Id", "UPPER"),
    ("X-ZBM-Key-Id", "ü".encode("latin-1")), ("X-ZBM-Caller", "ü".encode("latin-1")),
])
def test_malformed_header_is_401_not_500(three, name, value):
    client, ck = three
    h = signed_headers("orchestrator", *ck["orchestrator"], "GET", "/fixtures/orders")
    h[name] = value
    _assert_401(client.get("/fixtures/orders", headers=h))


def test_tampered_body_path_and_method(three):
    client, ck = three
    kid, key = ck["orchestrator"]
    h = signed_headers("orchestrator", kid, key, "POST", "/agents/discount-misuse/detect", ORDERS_BODY)
    _assert_401(client.post("/agents/discount-misuse/detect", content=ORDERS_BODY.replace(b"demo", b"demx"),
                            headers=h))
    h = signed_headers("orchestrator", kid, key, "POST", "/agents/discount-misuse/detect", ORDERS_BODY)
    _assert_401(client.post("/agents/abandoned-cart-coverage/detect", content=ORDERS_BODY, headers=h))
    h = signed_headers("orchestrator", kid, key, "GET", "/fixtures/orders")
    _assert_401(client.get("/fixtures/orders?extra=1", headers=h))


def test_signature_for_another_audience_is_refused(three):
    client, ck = three
    h = signed_headers("orchestrator", *ck["orchestrator"], "GET", "/fixtures/orders", audience="ledger-rust")
    _assert_401(client.get("/fixtures/orders", headers=h))


def test_replay_is_refused(three):
    client, ck = three
    h = signed_headers("orchestrator", *ck["orchestrator"], "GET", "/fixtures/orders")
    assert client.get("/fixtures/orders", headers=h).status_code == 200
    _assert_401(client.get("/fixtures/orders", headers=h))


@pytest.mark.parametrize("offset", [-121, 121, -10**6])
def test_stale_or_future_timestamp_is_refused(three, offset):
    client, ck = three
    h = signed_headers("orchestrator", *ck["orchestrator"], "GET", "/fixtures/orders", ts=int(time.time()) + offset)
    _assert_401(client.get("/fixtures/orders", headers=h))


def test_timestamp_inside_window_is_accepted_unless_it_is_older_than_this_process(monkeypatch):
    k = _key()
    mod = load_api(monkeypatch, "on", {"orchestrator": [{"kid": "o", "key": k}]})
    client = TestClient(mod.app)

    def ask():
        return client.get("/fixtures/orders", headers=signed_headers("orchestrator", "o", k, "GET", "/fixtures/orders",
                                                                     ts=int(time.time()) - 100))
    _assert_401(ask())                                  # it has only just started (test_svc_identity_restart.py)
    mod._SVCID_VERIFIER.not_before -= 200               # it runs for a while
    assert ask().status_code == 200


def test_unauthenticated_requests_do_not_fill_the_nonce_cache():
    ring = si.Keyring.from_env({si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": _key()}]})},
                               time.time())
    v = si.Verifier(ring)
    other = _key()
    for _ in range(50):
        h = {k.lower(): val for k, val in
             signed_headers("orchestrator", "o", other, "GET", "/fixtures/orders").items()}
        s = v.check_headers(h)
        with pytest.raises(si.Denied) as e:
            v.check_signature(s, "GET", b"/fixtures/orders", hashlib.sha256(b"").hexdigest())
        assert e.value.reason == "BAD_SIGNATURE"
    assert len(v.nonces) == 0


# --- rotation, expiry, revocation --------------------------------------------------------------------------------


class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


def _verify(v: si.Verifier, caller: str, kid: str, key: str, clock: Clock) -> str:
    h = {k.lower(): val for k, val in
         signed_headers(caller, kid, key, "GET", "/fixtures/orders", ts=int(clock.t)).items()}
    try:
        s = v.check_headers(h)
        v.check_signature(s, "GET", b"/fixtures/orders", hashlib.sha256(b"").hexdigest())
        v.check_route(s, "GET", "/fixtures/orders")
        v.check_nonce(s)
    except si.Denied as d:
        return d.reason
    return "OK"


def test_rotation_overlap_then_old_key_expires():
    old, new = _key(), _key()
    t0 = 1_800_000_000
    clock = Clock(t0)
    cfg = {"orchestrator": [
        {"kid": "orch-old", "key": old,
         "not_after": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 + 3600))},
        {"kid": "orch-new", "key": new}]}
    v = si.verifier_from_env({si.KEYS_ENV: json.dumps(cfg)}, si.Mode.ON, LEGACY, clock=clock)
    assert _verify(v, "orchestrator", "orch-old", old, clock) == "OK"
    assert _verify(v, "orchestrator", "orch-new", new, clock) == "OK"
    clock.t = t0 + 3599
    assert _verify(v, "orchestrator", "orch-old", old, clock) == "OK"
    clock.t = t0 + 3600
    assert _verify(v, "orchestrator", "orch-old", old, clock) == "EXPIRED_KEY"
    assert _verify(v, "orchestrator", "orch-new", new, clock) == "OK"


def test_expired_key_refused_end_to_end(monkeypatch):
    old, new = _key(), _key()
    api = load_api(monkeypatch, "on", {"orchestrator": [{"kid": "orch-old", "key": old, "not_after": _past(5)},
                                                        {"kid": "orch-new", "key": new}]})
    client = TestClient(api.app)
    _assert_401(client.get("/fixtures/orders", headers=signed_headers("orchestrator", "orch-old", old, "GET",
                                                                      "/fixtures/orders")))
    assert client.get("/fixtures/orders", headers=signed_headers("orchestrator", "orch-new", new, "GET",
                                                                 "/fixtures/orders")).status_code == 200


def test_revoked_kid_refused_and_other_callers_unaffected(monkeypatch):
    ko, kb = _key(), _key()
    api = load_api(monkeypatch, "on", {"orchestrator": [{"kid": "orch-a", "key": ko}],
                                       "onboarding": [{"kid": "onb-a", "key": kb}]},
                   **{si.REVOKED_ENV: "orch-a"})
    client = TestClient(api.app)
    _assert_401(client.get("/fixtures/orders",
                           headers=signed_headers("orchestrator", "orch-a", ko, "GET", "/fixtures/orders")))
    h = signed_headers("onboarding", "onb-a", kb, "POST", "/agents/discount-misuse/detect", ORDERS_BODY)
    assert client.post("/agents/discount-misuse/detect", content=ORDERS_BODY, headers=h).status_code == 200


# --- fail closed on configuration ---------------------------------------------------------------------------------


@pytest.mark.parametrize("keys,extra", [
    (None, {}),
    ({}, {}),
    ({"orchestrator": [{"kid": "o", "key": "00" * 32, "not_after": _past(1)}]}, {}),
    ({"orchestrator": [{"kid": "o", "key": "00" * 32}]}, {si.REVOKED_ENV: "o"}),
])
def test_on_without_a_usable_key_refuses_to_start(monkeypatch, keys, extra):
    with pytest.raises(si.ConfigError, match="no usable key"):
        load_api(monkeypatch, "on", keys, **extra)


def test_missing_keys_file_refuses_to_start(monkeypatch, tmp_path):
    with pytest.raises(si.ConfigError, match="unreadable"):
        load_api(monkeypatch, "on", None, **{si.KEYS_FILE_ENV: str(tmp_path / "absent.json")})


def test_keys_file_is_read(monkeypatch, tmp_path):
    k = _key()
    p = tmp_path / "keys.json"
    p.write_text(json.dumps({"orchestrator": [{"kid": "o", "key": k}]}))
    api = load_api(monkeypatch, "on", None, **{si.KEYS_FILE_ENV: str(p)})
    r = TestClient(api.app).get("/fixtures/orders", headers=signed_headers("orchestrator", "o", k, "GET",
                                                                           "/fixtures/orders"))
    assert r.status_code == 200


def test_bad_mode_value_refuses_to_start(monkeypatch):
    with pytest.raises(si.ConfigError, match="off, dual or on"):
        load_api(monkeypatch, "yes")


def test_on_does_not_need_the_shared_token(monkeypatch):
    monkeypatch.delenv("ZBM_SERVICE_TOKEN")
    k = _key()
    api = load_api(monkeypatch, "on", {"orchestrator": [{"kid": "o", "key": k}]})
    assert api._REQUIRED_TOKEN is None


def test_dual_still_needs_the_shared_token(monkeypatch):
    monkeypatch.delenv("ZBM_SERVICE_TOKEN")
    with pytest.raises(RuntimeError, match="ZBM_SERVICE_TOKEN is not set"):
        load_api(monkeypatch, "dual", {"orchestrator": [{"kid": "o", "key": _key()}]})


K = "ab" * 32


@pytest.mark.parametrize("cfg,extra,msg", [
    ({"stranger": [{"kid": "s", "key": K}]}, {}, "unknown caller"),
    ({"orchestrator": [{"kid": "o", "key": K.upper()}]}, {}, "64 lowercase hex"),
    ({"orchestrator": [{"kid": "o", "key": K[:-2]}]}, {}, "64 lowercase hex"),
    ({"orchestrator": [{"kid": "O!", "key": K}]}, {}, "malformed kid"),
    ({"orchestrator": [{"kid": "o", "key": K}], "onboarding": [{"kid": "o", "key": "cd" * 32}]}, {}, "duplicate kid"),
    ({"orchestrator": [{"kid": "o", "key": K}], "onboarding": [{"kid": "b", "key": K}]}, {}, "configured twice"),
    ({"orchestrator": [{"kid": "a", "key": K}, {"kid": "b", "key": "cd" * 32}]}, {}, "neither has not_after"),
    ({"orchestrator": [{"kid": "a", "key": K, "not_after": _future(3600)}, {"kid": "b", "key": "cd" * 32},
                       {"kid": "c", "key": "ef" * 32}]}, {}, "1..2 keys"),
    ({"orchestrator": [{"kid": "a", "key": K, "not_after": _future(8 * 24 * 3600)}]}, {}, "ahead"),
    ({"orchestrator": [{"kid": "a", "key": K, "not_after": "2026-12-20"}]}, {}, "RFC 3339"),
    ({"orchestrator": [{"kid": "a", "key": K, "role": "admin"}]}, {}, "kid, key, not_after"),
    ({"orchestrator": {"kid": "a", "key": K}}, {}, "list of"),
    ({"orchestrator": [{"kid": "a", "key": K}]}, {si.SKEW_ENV: "3600"}, "5..300"),
    ({"orchestrator": [{"kid": "a", "key": K}]}, {si.REVOKED_ENV: "Bad Kid"}, "malformed kid"),
])
def test_bad_key_config_refuses_to_start_without_echoing_keys(monkeypatch, cfg, extra, msg):
    with pytest.raises(si.ConfigError) as e:
        load_api(monkeypatch, "on", cfg, **extra)
    assert msg in str(e.value)
    for secret in (K, K.upper(), "cd" * 32, "ef" * 32):
        assert secret not in str(e.value)
        assert secret[:16] not in str(e.value)


def test_key_equal_to_shared_token_refused(monkeypatch):
    legacy_hex = "12" * 32
    monkeypatch.setenv("ZBM_SERVICE_TOKEN", legacy_hex)
    with pytest.raises(si.ConfigError, match="differ from ZBM_SERVICE_TOKEN") as e:
        load_api(monkeypatch, "dual", {"orchestrator": [{"kid": "o", "key": legacy_hex}]})
    assert legacy_hex not in str(e.value)


def test_both_inline_and_file_refused(monkeypatch, tmp_path):
    p = tmp_path / "k.json"
    p.write_text("{}")
    with pytest.raises(si.ConfigError, match="not both"):
        load_api(monkeypatch, "on", {"orchestrator": [{"kid": "o", "key": K}]}, **{si.KEYS_FILE_ENV: str(p)})


def test_oversized_keys_file_refused(monkeypatch, tmp_path):
    p = tmp_path / "k.json"
    p.write_bytes(b" " * (si.MAX_KEYS_FILE_BYTES + 1))
    with pytest.raises(si.ConfigError, match="exceeds"):
        load_api(monkeypatch, "on", None, **{si.KEYS_FILE_ENV: str(p)})


# --- timing-safe compare and no secret leakage --------------------------------------------------------------------


def test_signature_compare_is_constant_time(three, monkeypatch):
    client, ck = three
    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((type(a), type(b), len(a), len(b)))
        return real(a, b)

    monkeypatch.setattr(si.hmac, "compare_digest", spy)
    h = signed_headers("orchestrator", *ck["orchestrator"], "GET", "/fixtures/orders")
    assert client.get("/fixtures/orders", headers=h).status_code == 200
    h["X-ZBM-Signature"] = "v1=" + "f" * 64
    h["X-ZBM-Nonce"] = secrets.token_hex(16)
    _assert_401(client.get("/fixtures/orders", headers=h))
    assert calls == [(bytes, bytes, 64, 64)] * 2


def test_no_secret_in_logs_errors_or_reprs(monkeypatch, caplog):
    k_orch, k_onb = _key(), _key()
    api = load_api(monkeypatch, "on", {"orchestrator": [{"kid": "orch-a", "key": k_orch}],
                                       "onboarding": [{"kid": "onb-a", "key": k_onb}]})
    client = TestClient(api.app)
    caplog.set_level(logging.DEBUG)
    bodies = []
    h = signed_headers("orchestrator", "orch-a", k_orch, "GET", "/fixtures/orders")
    bodies.append(client.get("/fixtures/orders", headers=h).text)
    bodies.append(client.get("/fixtures/orders", headers=h).text)  # replay
    bodies.append(client.get("/stores/sync", headers=signed_headers("orchestrator", "orch-a", k_orch, "GET",
                                                                    "/stores/sync")).text)
    bodies.append(client.post("/stores/sync", content=b'{"client_id":"demo"}',
                              headers=signed_headers("onboarding", "onb-a", k_onb, "POST", "/stores/sync",
                                                     b'{"client_id":"demo"}')).text)
    bad = signed_headers("orchestrator", "orch-a", k_orch, "GET", "/fixtures/orders")
    bad["X-ZBM-Signature"] = "v1=" + k_orch  # a key pasted where a signature goes must not be echoed
    bodies.append(client.get("/fixtures/orders", headers=bad).text)
    ring = si.Keyring.from_env({si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": k_orch}]})},
                               time.time())
    blobs = [caplog.text, *bodies, repr(ring), repr(si.Verifier(ring)), repr(ring.lookup("orchestrator", "o",
                                                                                          time.time()))]
    assert "ROUTE_DENIED" in caplog.text and "REPLAY" in caplog.text and "BAD_SIGNATURE" in caplog.text
    for blob in blobs:
        for k in (k_orch, k_onb):
            assert k not in blob
            assert k[:16] not in blob
            assert repr(bytes.fromhex(k))[2:20] not in blob


def test_log_fields_are_sanitized(three, caplog):
    client, _ = three
    caplog.set_level(logging.WARNING)
    h = {"X-ZBM-Caller": "evil\r\nINJECTED " + "x" * 200, "X-ZBM-Key-Id": "k", "X-ZBM-Timestamp": "1",
         "X-ZBM-Nonce": "0" * 32, "X-ZBM-Signature": "v1=" + "0" * 64}
    _assert_401(client.get("/fixtures/orders", headers=h))
    line = next(r.getMessage() for r in caplog.records if r.name == "detection.svcid")
    assert "\n" not in line and "\r" not in line and "x" * 65 not in line


# --- nonce cache bound --------------------------------------------------------------------------------------------


def test_nonce_cache_full_refuses_and_prunes_expired():
    # Rewritten Dec 11 for the ts-anchored, per-caller cache (rt-revenant / rt-siphon): expiry = signed ts + window.
    c = si.NonceCache(ttl_s=10, max_entries=2)
    assert c.check_and_add("o", "a", 0, 0) == "OK"  # lives until 0 + 10, inclusive
    assert c.check_and_add("o", "a", 0, 5) == "REPLAY"
    assert c.check_and_add("o", "b", 5, 5) == "OK"  # lives until 15
    assert c.check_and_add("o", "c", 5, 5) == "FULL"
    assert c.check_and_add("o", "c", 5, 10) == "FULL"  # "a" still alive at exactly 10
    assert c.check_and_add("o", "c", 5, 11) == "OK"  # "a" expired after 10 and was dropped
    assert c.check_and_add("x", "b", 5, 11) == "OK"  # another caller has its own partition
    assert c.check_and_add("o", "d", 5, 11) == "FULL"
    assert c.check_and_add("o", "a", 0, 11) == "STALE"  # outside the window: refused, never re-accepted


def test_nonce_is_per_caller():
    c = si.NonceCache(ttl_s=10)
    assert c.check_and_add("orchestrator", "n", 0, 0) == "OK"
    assert c.check_and_add("onboarding", "n", 0, 0) == "OK"


# --- migration: dual and off ---------------------------------------------------------------------------------------


def test_dual_accepts_bearer_and_signed_with_allowlist(monkeypatch, caplog):
    k = _key()
    api = load_api(monkeypatch, "dual", {"onboarding": [{"kid": "onb-a", "key": k}]})
    client = TestClient(api.app)
    caplog.set_level(logging.INFO)
    assert client.get("/fixtures/orders", headers={"Authorization": f"Bearer {LEGACY}"}).status_code == 200
    assert "legacy_bearer" in caplog.text
    r = client.get("/fixtures/orders", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401 and r.json() == {"detail": "invalid token"}
    assert client.get("/fixtures/orders", headers=signed_headers("onboarding", "onb-a", k, "GET",
                                                                 "/fixtures/orders")).status_code == 403


def test_dual_failed_signature_never_falls_back_to_bearer(monkeypatch):
    k = _key()
    api = load_api(monkeypatch, "dual", {"orchestrator": [{"kid": "o", "key": k}]})
    client = TestClient(api.app)
    h = signed_headers("orchestrator", "o", _key(), "GET", "/fixtures/orders")
    h["Authorization"] = f"Bearer {LEGACY}"
    _assert_401(client.get("/fixtures/orders", headers=h))


def test_off_reads_no_svcid_variable_and_keeps_the_bearer_dependency(monkeypatch):
    api = load_api(monkeypatch, None, None, **{si.KEYS_ENV: "not json", si.REVOKED_ENV: "Bad Kid",
                                               si.SKEW_ENV: "nonsense", si.KEYS_FILE_ENV: "/nonexistent"})
    assert api._SVCID_MODE is si.Mode.OFF
    assert api._REQUIRED_TOKEN == LEGACY
    assert "authorization" in api.require_auth.__code__.co_varnames
    explicit = load_api(monkeypatch, "off")
    for mod in (api, explicit):
        c = TestClient(mod.app)
        assert c.get("/fixtures/orders", headers={"Authorization": f"Bearer {LEGACY}"}).status_code == 200
        r = c.get("/fixtures/orders")
        assert r.status_code == 401
        assert r.json() == {"detail": "missing or malformed Authorization header (expected: Bearer <token>)"}
        h = signed_headers("orchestrator", "o", _key(), "GET", "/fixtures/orders")
        assert c.get("/fixtures/orders", headers=h).status_code == 401  # signed headers mean nothing when off


# --- boundaries and exact behavior (mutation round 1, Dec 11) ------------------------------------------------------


def _ring(cfg: dict, now: float, **env: str) -> si.Keyring:
    return si.Keyring.from_env({si.KEYS_ENV: json.dumps(cfg), **env}, now)


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def test_skew_window_edges_and_configured_value():
    t0 = 1_800_000_000
    k = _key()
    clock = Clock(t0)
    v = si.Verifier(_ring({"orchestrator": [{"kid": "o", "key": k}]}, t0), clock=clock)
    assert v.max_skew_s == si.DEFAULT_SKEW_S == 120
    for offset, want in [(-120, "OK"), (120, "OK"), (-121, "STALE"), (121, "STALE")]:
        h = {x.lower(): y for x, y in signed_headers("orchestrator", "o", k, "GET", "/fixtures/orders",
                                                     ts=t0 + offset).items()}
        try:
            v.check_headers(h)
            got = "OK"
        except si.Denied as d:
            got = d.reason
            assert d.status == 401
        assert got == want, offset
    v30 = si.verifier_from_env({si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": k}]}),
                                si.SKEW_ENV: "30"}, si.Mode.ON, None, clock=clock)
    # Dec 11: the nonce window is the skew window, anchored to the signed timestamp (was 2 x skew from arrival).
    assert v30.max_skew_s == 30 and v30.nonces._ttl == 30
    assert si.Verifier(v30.keyring, max_skew_s=50).nonces._ttl == 50


@pytest.mark.parametrize("value,ok", [("5", True), ("300", True), ("4", False), ("301", False), ("1e2", False)])
def test_skew_env_range(value, ok):
    env = {si.KEYS_ENV: json.dumps({"orchestrator": [{"kid": "o", "key": _key()}]}), si.SKEW_ENV: value}
    if ok:
        assert si.verifier_from_env(env, si.Mode.ON, None).max_skew_s == int(value)
    else:
        with pytest.raises(si.ConfigError):
            si.verifier_from_env(env, si.Mode.ON, None)


def test_overlap_window_edges():
    t0 = 1_800_000_000
    week = 7 * 24 * 3600
    assert si.DEFAULT_OVERLAP_S == week and si.MAX_OVERLAP_S == 30 * 24 * 3600
    _ring({"orchestrator": [{"kid": "o", "key": _key(), "not_after": _iso(t0 + week)}]}, t0)
    with pytest.raises(si.ConfigError, match="ahead"):
        _ring({"orchestrator": [{"kid": "o", "key": _key(), "not_after": _iso(t0 + week + 1)}]}, t0)
    month = si.MAX_OVERLAP_S
    _ring({"orchestrator": [{"kid": "o", "key": _key(), "not_after": _iso(t0 + month)}]}, t0,
          **{si.OVERLAP_ENV: str(month)})
    with pytest.raises(si.ConfigError, match="60..2592000"):
        _ring({"orchestrator": [{"kid": "o", "key": _key()}]}, t0, **{si.OVERLAP_ENV: str(month + 1)})
    with pytest.raises(si.ConfigError, match="ahead"):
        _ring({"orchestrator": [{"kid": "o", "key": _key(), "not_after": _iso(t0 + 3601)}]}, t0,
              **{si.OVERLAP_ENV: "3600"})


def test_key_expires_exactly_at_not_after():
    t0 = 1_800_000_000
    ring = _ring({"orchestrator": [{"kid": "o", "key": _key(), "not_after": _iso(t0 + 10)}]}, t0)
    assert ring.lookup("orchestrator", "o", t0 + 9.999)[1] == "OK"
    assert ring.lookup("orchestrator", "o", t0 + 10)[1] == "EXPIRED_KEY"


def test_usable_and_len_count_keys():
    t0 = 1_800_000_000
    cfg = {"orchestrator": [{"kid": "a", "key": _key(), "not_after": _iso(t0 + 60)}, {"kid": "b", "key": _key()}],
           "onboarding": [{"kid": "c", "key": _key(), "not_after": _iso(t0 - 1)}],
           "operator": [{"kid": "d", "key": _key()}]}
    ring = _ring(cfg, t0, **{si.REVOKED_ENV: "d"})
    assert len(ring) == 4
    assert ring.usable(t0) == 2
    assert ring.usable(t0 + 60) == 1


def test_keys_file_size_edge(tmp_path):
    body = json.dumps({"orchestrator": [{"kid": "o", "key": _key()}]})
    p = tmp_path / "k.json"
    p.write_text(body + " " * (si.MAX_KEYS_FILE_BYTES - len(body)))
    assert len(si.Keyring.from_env({si.KEYS_FILE_ENV: str(p)}, time.time())) == 1
    p.write_text(body + " " * (si.MAX_KEYS_FILE_BYTES - len(body) + 1))
    with pytest.raises(si.ConfigError, match="exceeds"):
        si.Keyring.from_env({si.KEYS_FILE_ENV: str(p)}, time.time())


def test_nonce_expires_exactly_at_ttl():
    # Dec 11: inclusive at the edge (alive while ts + window >= now), and past it the request is STALE, never OK.
    c = si.NonceCache(ttl_s=10)
    assert c.check_and_add("o", "n", 0, 0) == "OK"
    assert c.check_and_add("o", "n", 0, 9.999) == "REPLAY"
    assert c.check_and_add("o", "n", 0, 10) == "REPLAY"
    assert c.check_and_add("o", "n", 0, 10.001) == "STALE"
    assert si.NonceCache(ttl_s=1)._max == si.NONCE_CACHE_MAX == 100_000


def test_denied_statuses():
    t0 = 1_800_000_000
    k = _key()
    v = si.Verifier(_ring({"orchestrator": [{"kid": "o", "key": k}]}, t0), clock=Clock(t0),
                    nonces=si.NonceCache(ttl_s=240, max_entries=1))
    with pytest.raises(si.Denied) as e:
        v.check_headers({})
    assert (e.value.status, e.value.reason) == (401, "MALFORMED")
    h = {x.lower(): y for x, y in signed_headers("orchestrator", "o", k, "GET", "/x", ts=t0).items()}
    s = v.check_headers(h)
    empty = hashlib.sha256(b"").hexdigest()
    with pytest.raises(si.Denied) as e:
        v.check_signature(s, "GET", b"/y", empty)
    assert (e.value.status, e.value.reason) == (401, "BAD_SIGNATURE")
    v.check_signature(s, "GET", b"/x", empty)
    v.check_nonce(s)  # Dec 11: the nonce step is its own call, after the route check
    with pytest.raises(si.Denied) as e:
        v.check_nonce(s)
    assert (e.value.status, e.value.reason) == (401, "REPLAY")
    h2 = {x.lower(): y for x, y in signed_headers("orchestrator", "o", k, "GET", "/x", ts=t0).items()}
    with pytest.raises(si.Denied) as e:
        v.check_nonce(v.check_headers(h2))
    assert (e.value.status, e.value.reason) == (503, "NONCE_CACHE_FULL")
    with pytest.raises(si.Denied) as e:
        si.Verifier.check_route(s, "GET", "/stores/sync")
    assert (e.value.status, e.value.reason) == (403, "ROUTE_DENIED")
    with pytest.raises(si.Denied) as e:
        si.Verifier.check_route(s, "GET", None)
    assert e.value.status == 403


def test_full_nonce_cache_is_503_with_retry_after_end_to_end(three, monkeypatch):
    client, ck = three
    monkeypatch.setattr(si.NonceCache, "check_and_add", lambda self, caller, nonce, ts, now: "FULL")
    r = call(client, ck, "orchestrator", "GET", "/fixtures/orders")
    assert r.status_code == 503
    assert r.json() == {"detail": si.PUBLIC_503}
    assert r.headers["retry-after"] == "1"


def test_large_body_is_hashed_off_loop_and_verifies(three):
    client, ck = three
    pad = b" " * (si.THREADPOOL_HASH_BYTES + 1)
    body = ORDERS_BODY[:-1] + pad + b"}"
    r = call(client, ck, "orchestrator", "POST", "/agents/discount-misuse/detect", body)
    assert r.status_code == 200, r.text


def test_reprs_name_the_key_and_nothing_secret():
    k = _key()
    ring = _ring({"orchestrator": [{"kid": "orch-a", "key": k}]}, time.time())
    key, _ = ring.lookup("orchestrator", "orch-a", time.time())
    assert repr(key) == "<svcid key orchestrator/orch-a redacted>"
    assert repr(ring) == "<svcid keyring 1 keys redacted>"
    assert repr(si.Verifier(ring)) == "<svcid verifier detection-py redacted>"
    with pytest.raises(AttributeError):
        key.secret = b"x"  # frozen


def test_safe_keeps_printable_ascii_only():
    assert si._safe("!~az09") == "!~az09"
    assert si._safe(" \x7f\x80é\n") == "?????"
    assert si._safe("x" * 70) == "x" * 64
    assert si._safe("") == "-" and si._safe(None) == "-"
