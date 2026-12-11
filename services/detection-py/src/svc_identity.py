"""Per-service identity for callers of detection-py (ADR 0055).

HMAC-SHA-256 signed requests with a key id, a per-caller route allowlist, a bounded replay window, overlap rotation
and revocation. Standard library primitives only (hmac, hashlib, secrets): no crypto of our own beyond building the
canonical string. Behind DETECTION_SERVICE_IDENTITY (off | dual | on); off (the default) is never routed here.

Secrets: key bytes live only in _Key.secret. No message, log line, repr or exception built here contains them.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

SCHEME = "ZBM-SVCID-HMAC-SHA256-v1"
AUDIENCE = "detection-py"
MODE_ENV = "DETECTION_SERVICE_IDENTITY"
KEYS_ENV = "DETECTION_SVCID_KEYS"
KEYS_FILE_ENV = "DETECTION_SVCID_KEYS_FILE"
REVOKED_ENV = "DETECTION_SVCID_REVOKED_KIDS"
SKEW_ENV = "DETECTION_SVCID_MAX_SKEW_S"
OVERLAP_ENV = "DETECTION_SVCID_MAX_OVERLAP_S"

H_CALLER = "x-zbm-caller"
H_KID = "x-zbm-key-id"
H_TS = "x-zbm-timestamp"
H_NONCE = "x-zbm-nonce"
H_SIG = "x-zbm-signature"

DEFAULT_SKEW_S = 120
MIN_SKEW_S, MAX_SKEW_S = 5, 300
DEFAULT_OVERLAP_S = 7 * 24 * 3600
MAX_OVERLAP_S = 30 * 24 * 3600
MAX_KEYS_PER_CALLER = 2
MAX_KEYS_FILE_BYTES = 64 * 1024
NONCE_CACHE_MAX = 100_000
THREADPOOL_HASH_BYTES = 256 * 1024

PUBLIC_401 = "invalid service credential"
PUBLIC_403 = "caller not allowed for this route"
PUBLIC_503 = "replay cache full, retry"

_KID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_KEY_RE = re.compile(r"[0-9a-f]{64}")
_TS_RE = re.compile(r"[0-9]{1,12}")
_NONCE_RE = re.compile(r"[0-9a-f]{32}")
_SIG_RE = re.compile(r"v1=([0-9a-f]{64})")

_AGENT_ROUTES = frozenset(("POST", f"/agents/{name}/detect") for name in (
    "affiliate-coupon-extension", "discount-misuse", "abandoned-cart-coverage", "renewal-never-triggered",
    "server-side-attribution", "cross-channel-attribution", "platform-integration", "contract-pricing-term-drift",
)) | {("POST", "/correlation/overlaps")}

# caller -> (METHOD, route template). Fixed in code so configuration can never widen it (ADR 0055). Derived from the
# call sites: docs/security/service-identity-inventory.md section 1.
ROUTE_ALLOWLIST: Mapping[str, frozenset[tuple[str, str]]] = {
    "orchestrator": _AGENT_ROUTES | frozenset({
        ("GET", "/fixtures/orders"),
        ("GET", "/fixtures/subscriptions"),
        ("GET", "/fixtures/tier2/server-side-events"),
        ("GET", "/fixtures/tier2/channel-touchpoints"),
        ("GET", "/fixtures/tier2/platform-connections"),
        ("GET", "/fixtures/tier2/contract-terms"),
        ("POST", "/stores/snapshot"),
    }),
    "onboarding": _AGENT_ROUTES,
    "operator": frozenset({("GET", "/stores/{client_id}/status"), ("POST", "/stores/sync")}),
}
KNOWN_CALLERS = tuple(ROUTE_ALLOWLIST)

log = logging.getLogger("detection.svcid")


class Mode(enum.Enum):
    OFF = "off"
    DUAL = "dual"
    ON = "on"


class ConfigError(RuntimeError):
    """Start-up refusal. Messages name variables, callers and kids, never key material."""


def mode_from_env(env: Mapping[str, str]) -> Mode:
    raw = (env.get(MODE_ENV) or "").strip().lower()
    if raw in ("", "off"):
        return Mode.OFF
    try:
        return Mode(raw)
    except ValueError:
        raise ConfigError(f"{MODE_ENV} must be off, dual or on") from None


def _safe(s: str | None) -> str:
    """A header value fit for a log line: at most 64 printable ASCII characters."""
    if not s:
        return "-"
    return "".join(c if 0x21 <= ord(c) < 0x7F else "?" for c in s[:64])


@dataclass(frozen=True, repr=False)
class _Key:
    caller: str
    kid: str
    secret: bytes = field(compare=False)
    not_after: float | None

    def __repr__(self) -> str:
        return f"<svcid key {self.caller}/{self.kid} redacted>"


def _parse_time(value: object, where: str) -> float:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ConfigError(f"{where}: not_after must be an RFC 3339 UTC time ending in Z")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00").astimezone(timezone.utc).timestamp()
    except ValueError:
        raise ConfigError(f"{where}: not_after is not a valid time") from None


def _int_env(env: Mapping[str, str], name: str, default: int, lo: int, hi: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not lo <= int(raw) <= hi:
        raise ConfigError(f"{name} must be an integer {lo}..{hi}")
    return int(raw)


def _read_keys_source(env: Mapping[str, str]) -> str | None:
    inline, path = env.get(KEYS_ENV), env.get(KEYS_FILE_ENV)
    if inline and path:
        raise ConfigError(f"set {KEYS_ENV} or {KEYS_FILE_ENV}, not both")
    if path:
        try:
            with open(path, "rb") as f:
                data = f.read(MAX_KEYS_FILE_BYTES + 1)
        except OSError as e:
            raise ConfigError(f"{KEYS_FILE_ENV} is unreadable ({type(e).__name__})") from None
        if len(data) > MAX_KEYS_FILE_BYTES:
            raise ConfigError(f"{KEYS_FILE_ENV} exceeds {MAX_KEYS_FILE_BYTES} bytes")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise ConfigError(f"{KEYS_FILE_ENV} is not UTF-8") from None
    return inline or None


class Keyring:
    """caller -> kid -> key, with revocation and expiry. Built once at start-up."""

    def __init__(self, keys: dict[tuple[str, str], _Key], revoked: frozenset[str]):
        self._keys = keys
        self._revoked = revoked

    def __repr__(self) -> str:
        return f"<svcid keyring {len(self._keys)} keys redacted>"

    def __len__(self) -> int:
        return len(self._keys)

    @classmethod
    def from_env(cls, env: Mapping[str, str], now: float, legacy_token: str | None = None) -> Keyring:
        overlap = _int_env(env, OVERLAP_ENV, DEFAULT_OVERLAP_S, 60, MAX_OVERLAP_S)
        revoked = frozenset(k.strip() for k in (env.get(REVOKED_ENV) or "").split(",") if k.strip())
        for kid in revoked:
            if not _KID_RE.fullmatch(kid):
                raise ConfigError(f"{REVOKED_ENV} has a malformed kid {_safe(kid)!r}")
        raw = _read_keys_source(env)
        if raw is None:
            return cls({}, revoked)
        try:
            doc = json.loads(raw)
        except ValueError:
            raise ConfigError(f"{KEYS_ENV}: not valid JSON") from None
        if not isinstance(doc, dict):
            raise ConfigError(f"{KEYS_ENV} must be a JSON object {{caller: [keys]}}")
        keys: dict[tuple[str, str], _Key] = {}
        seen_kids: set[str] = set()
        seen_secrets: set[bytes] = set()
        legacy = legacy_token.encode() if legacy_token else None
        for caller, entries in doc.items():
            if caller not in ROUTE_ALLOWLIST:
                raise ConfigError(f"{KEYS_ENV} names an unknown caller {_safe(caller)!r}")
            if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_KEYS_PER_CALLER:
                raise ConfigError(f"{KEYS_ENV}[{caller}] must be a list of 1..{MAX_KEYS_PER_CALLER} keys")
            live_without_expiry = 0
            for entry in entries:
                if not isinstance(entry, dict) or set(entry) - {"kid", "key", "not_after"}:
                    raise ConfigError(f"{KEYS_ENV}[{caller}]: each key is {{kid, key, not_after?}}")
                kid, key_hex = entry.get("kid"), entry.get("key")
                if not isinstance(kid, str) or not _KID_RE.fullmatch(kid):
                    raise ConfigError(f"{KEYS_ENV}[{caller}]: malformed kid")
                where = f"{KEYS_ENV}[{caller}/{kid}]"
                if kid in seen_kids:
                    raise ConfigError(f"{where}: duplicate kid")
                if not isinstance(key_hex, str) or not _KEY_RE.fullmatch(key_hex):
                    raise ConfigError(f"{where}: key must be 64 lowercase hex characters (openssl rand -hex 32)")
                secret = bytes.fromhex(key_hex)
                if secret in seen_secrets:
                    raise ConfigError(f"{where}: the same key is configured twice")
                if legacy is not None and (hmac.compare_digest(key_hex.encode(), legacy)
                                           or hmac.compare_digest(secret, legacy)):
                    raise ConfigError(f"{where}: key must differ from ZBM_SERVICE_TOKEN")
                not_after = None
                if "not_after" in entry:
                    not_after = _parse_time(entry["not_after"], where)
                    if not_after > now + overlap:
                        raise ConfigError(f"{where}: not_after is more than {OVERLAP_ENV}={overlap}s ahead")
                if kid in revoked or (not_after is not None and not_after <= now):
                    pass  # kept so lookups name the reason; never verifies
                elif not_after is None:
                    live_without_expiry += 1
                seen_kids.add(kid)
                seen_secrets.add(secret)
                keys[(caller, kid)] = _Key(caller, kid, secret, not_after)
            if live_without_expiry > 1:
                raise ConfigError(f"{KEYS_ENV}[{caller}]: two live keys and neither has not_after "
                                  "(an overlap window must be bounded)")
        return cls(keys, revoked)

    def usable(self, now: float) -> int:
        return sum(1 for k in self._keys.values()
                   if k.kid not in self._revoked and (k.not_after is None or k.not_after > now))

    def lookup(self, caller: str, kid: str, now: float) -> tuple[_Key | None, str]:
        key = self._keys.get((caller, kid))
        if key is None:
            return None, "UNKNOWN_KEY"
        if kid in self._revoked:
            return None, "REVOKED_KEY"
        if key.not_after is not None and now >= key.not_after:
            return None, "EXPIRED_KEY"
        return key, "OK"


class NonceCache:
    """(caller, nonce) seen within the skew window. Bounded; full after pruning = refuse, never accept."""

    def __init__(self, ttl_s: float, max_entries: int = NONCE_CACHE_MAX):
        self._ttl = ttl_s
        self._max = max_entries
        self._seen: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def check_and_add(self, caller: str, nonce: str, now: float) -> str:
        with self._lock:
            k = (caller, nonce)
            exp = self._seen.get(k)
            if exp is not None and exp > now:
                return "REPLAY"
            if len(self._seen) >= self._max:
                self._seen = {key: e for key, e in self._seen.items() if e > now}
                if len(self._seen) >= self._max:
                    return "FULL"
            self._seen[k] = now + self._ttl
            return "OK"


def canonical(audience: str, caller: str, kid: str, timestamp: str, nonce: str, method: str,
              target: bytes, body_sha256_hex: str) -> bytes:
    head = "\n".join((SCHEME, audience, caller, kid, timestamp, nonce, method.upper())).encode("utf-8")
    return head + b"\n" + target + b"\n" + body_sha256_hex.encode("ascii")


def sign(secret: bytes, audience: str, caller: str, kid: str, timestamp: str, nonce: str, method: str,
         target: bytes, body: bytes) -> str:
    msg = canonical(audience, caller, kid, timestamp, nonce, method, target, hashlib.sha256(body).hexdigest())
    return "v1=" + hmac.new(secret, msg, hashlib.sha256).hexdigest()


class Denied(Exception):
    def __init__(self, status: int, reason: str, caller: str | None = None, kid: str | None = None):
        super().__init__(reason)
        self.status, self.reason, self.caller, self.kid = status, reason, caller, kid


@dataclass(frozen=True)
class Signed:
    caller: str
    kid: str
    timestamp: str
    nonce: str
    signature: str
    key: _Key = field(repr=False)


class Verifier:
    def __init__(self, keyring: Keyring, max_skew_s: int = DEFAULT_SKEW_S, audience: str = AUDIENCE,
                 clock: Callable[[], float] = time.time, nonces: NonceCache | None = None):
        self.keyring = keyring
        self.max_skew_s = max_skew_s
        self.audience = audience
        self.clock = clock
        self.nonces = nonces or NonceCache(ttl_s=2 * max_skew_s)

    def __repr__(self) -> str:
        return f"<svcid verifier {self.audience} redacted>"

    def check_headers(self, headers: Mapping[str, str]) -> Signed:
        """Steps 1-3 of ADR 0055: shape, key, freshness. Needs no body."""
        caller, kid, ts = headers.get(H_CALLER), headers.get(H_KID), headers.get(H_TS)
        nonce, sig = headers.get(H_NONCE), headers.get(H_SIG)
        m = _SIG_RE.fullmatch(sig or "")
        if (not caller or not kid or not _KID_RE.fullmatch(kid) or not _TS_RE.fullmatch(ts or "")
                or not _NONCE_RE.fullmatch(nonce or "") or m is None):
            raise Denied(401, "MALFORMED", caller, kid)
        now = self.clock()
        key, reason = self.keyring.lookup(caller, kid, now)
        if key is None:
            raise Denied(401, reason, caller, kid)
        if abs(now - int(ts)) > self.max_skew_s:
            raise Denied(401, "STALE", caller, kid)
        return Signed(caller, kid, ts, nonce, m.group(1), key)

    def check_signature(self, s: Signed, method: str, target: bytes, body_sha256_hex: str) -> None:
        msg = canonical(self.audience, s.caller, s.kid, s.timestamp, s.nonce, method, target, body_sha256_hex)
        expected = hmac.new(s.key.secret, msg, hashlib.sha256).hexdigest().encode("ascii")
        if not hmac.compare_digest(expected, s.signature.encode("ascii")):
            raise Denied(401, "BAD_SIGNATURE", s.caller, s.kid)
        verdict = self.nonces.check_and_add(s.caller, s.nonce, self.clock())
        if verdict == "REPLAY":
            raise Denied(401, "REPLAY", s.caller, s.kid)
        if verdict == "FULL":
            raise Denied(503, "NONCE_CACHE_FULL", s.caller, s.kid)

    @staticmethod
    def check_route(s: Signed, method: str, route_template: str | None) -> None:
        allowed = ROUTE_ALLOWLIST.get(s.caller, frozenset())
        if route_template is None or (method.upper(), route_template) not in allowed:
            raise Denied(403, "ROUTE_DENIED", s.caller, s.kid)


def verifier_from_env(env: Mapping[str, str], mode: Mode, legacy_token: str | None,
                      clock: Callable[[], float] = time.time) -> Verifier:
    skew = _int_env(env, SKEW_ENV, DEFAULT_SKEW_S, MIN_SKEW_S, MAX_SKEW_S)
    now = clock()
    ring = Keyring.from_env(env, now, legacy_token)
    if mode is Mode.ON and ring.usable(now) == 0:
        raise ConfigError(f"{MODE_ENV}=on but no usable key is configured ({KEYS_ENV} / {KEYS_FILE_ENV}): "
                          "every request would be refused, so this service refuses to start (fail closed)")
    return Verifier(ring, max_skew_s=skew, clock=clock)


def build_dependency(mode: Mode, verifier: Verifier, legacy: Callable[[str | None], None]) -> Callable:
    """The FastAPI dependency replacing api.require_auth when the switch is dual or on (never for off)."""
    def deny(d: Denied) -> HTTPException:
        log.warning("svcid event=denied reason=%s caller=%s kid=%s", d.reason, _safe(d.caller), _safe(d.kid))
        if d.status == 403:
            return HTTPException(status_code=403, detail=PUBLIC_403)
        if d.status == 503:
            return HTTPException(status_code=503, detail=PUBLIC_503, headers={"Retry-After": "1"})
        return HTTPException(status_code=401, detail=PUBLIC_401, headers={"WWW-Authenticate": "ZBM-HMAC-SHA256"})

    async def require_service_identity(request: Request) -> None:
        if H_SIG not in request.headers:
            if mode is Mode.DUAL:
                legacy(request.headers.get("authorization"))
                log.info("svcid event=legacy_bearer method=%s", _safe(request.method))
                return
            raise deny(Denied(401, "MALFORMED"))
        try:
            signed = verifier.check_headers(request.headers)
            raw_path = request.scope.get("raw_path")
            if not isinstance(raw_path, bytes) or not raw_path:
                raise Denied(401, "MALFORMED", signed.caller, signed.kid)
            qs = request.scope.get("query_string") or b""
            target = raw_path + (b"?" + qs if qs else b"")
            body = await request.body()
            if len(body) > THREADPOOL_HASH_BYTES:
                digest = (await run_in_threadpool(hashlib.sha256, body)).hexdigest()
            else:
                digest = hashlib.sha256(body).hexdigest()
            verifier.check_signature(signed, request.method, target, digest)
            route = request.scope.get("route")
            verifier.check_route(signed, request.method, getattr(route, "path", None))
        except Denied as d:
            raise deny(d) from None
        request.state.svc_caller = signed.caller

    return require_service_identity
