"""Per-service identity for callers of detection-py (ADR 0055).

HMAC-SHA-256 signed requests with a key id, a per-caller route allowlist, a bounded replay window, overlap rotation
and revocation. Standard library primitives only (hmac, hashlib, secrets): no crypto of our own beyond building the
canonical string. Behind DETECTION_SERVICE_IDENTITY (off | dual | on); off (the default) is never routed here.

Secrets: key bytes live only in _Key.secret. No message, log line, repr or exception built here contains them.
"""

from __future__ import annotations

import enum
import hashlib
import heapq
import hmac
import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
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
NONCE_CACHE_MAX = 100_000  # per caller (ADR 0055 step 6): one caller can never fill another's partition
NONCE_EXPIRE_BATCH = 64  # expired entries dropped per call at most (amortized; more only when a partition is full)
THREADPOOL_HASH_BYTES = 256 * 1024

PUBLIC_401 = "invalid service credential"
PUBLIC_403 = "caller not allowed for this route"
PUBLIC_503 = "replay cache full, retry"
PUBLIC_503_CLOCK = "service temporarily unavailable, retry"

_KID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_KEY_RE = re.compile(r"[0-9a-f]{64}")
_TS_RE = re.compile(r"[0-9]{1,12}")
_NONCE_RE = re.compile(r"[0-9a-f]{32}")
# A kid is logged, so it must never be key material: a run of 32+ hex characters is refused at start-up.
_KEYLIKE_RE = re.compile(r"[0-9a-fA-F]{32,}")
_SIG_RE = re.compile(r"v1=([0-9a-f]{64})")

_AGENT_ROUTES = frozenset(("POST", f"/agents/{name}/detect") for name in (
    "affiliate-coupon-extension", "discount-misuse", "abandoned-cart-coverage", "renewal-never-triggered",
    "server-side-attribution", "cross-channel-attribution", "platform-integration", "contract-pricing-term-drift",
)) | {("POST", "/correlation/overlaps")}
# Store-snapshot agents only orchestrator-go calls (RunFullScan, Q-I7-1); onboarding-py never does.
_STORE_AGENT_ROUTES = frozenset(("POST", f"/agents/{name}/detect") for name in (
    "broken-store-flows", "coupon-leaks", "failed-payments", "refund-anomalies", "revenue-anomalies",
    "shipping-fee-leaks",
))

# caller -> (METHOD, route template). Fixed in code so configuration can never widen it (ADR 0055). Equal, per caller,
# to the routes that caller's code calls, no more and no fewer: tests/test_svc_identity_route_drift.py derives them
# from the call sites and fails on any difference. Inventory: docs/security/service-identity-routes.json (rendered)
# and docs/security/service-identity-inventory.md section 1.
ROUTE_ALLOWLIST: Mapping[str, frozenset[tuple[str, str]]] = {
    "orchestrator": _AGENT_ROUTES | _STORE_AGENT_ROUTES | frozenset({
        ("GET", "/fixtures/orders"),
        ("GET", "/fixtures/subscriptions"),
        ("GET", "/fixtures/tier2/server-side-events"),
        ("GET", "/fixtures/tier2/channel-touchpoints"),
        ("GET", "/fixtures/tier2/platform-connections"),
        ("GET", "/fixtures/tier2/contract-terms"),
        ("POST", "/stores/snapshot"),
    }),
    "onboarding": _AGENT_ROUTES,
    # The human: store status and sync, and Lane B's fix-plan path (approve/applied also need the approval token).
    # Call sites: docs/deploy/railway.md "connecting a real store" steps 11, 12 and 15-19.
    "operator": frozenset({
        ("GET", "/stores/{client_id}/status"),
        ("POST", "/stores/sync"),
        ("POST", "/revenue-recovery/fix-plans"),
        ("POST", "/revenue-recovery/fix-plans/approve"),
        ("POST", "/revenue-recovery/fix-plans/applied"),
        ("POST", "/revenue-recovery/fix-plans/undo"),
        ("GET", "/revenue-recovery/fix-plans/{plan_id}"),
    }),
    # audit-py, src/net_detection.py: the audit job measures and reads a store, and has its client's report made
    "audit_desk": frozenset({("GET", "/stores/{client_id}/status"), ("POST", "/stores/sync"),
                             ("POST", "/stores/measure"), ("POST", "/revenue-recovery/report")}),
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


def _finite(now: object) -> bool:
    """True only for a real, finite clock reading. NaN makes every comparison False (fresh, unexpired, not stale: fail
    open) and +/-inf would pin the replay horizon for good, so a non-finite reading is never compared: every place
    that judges a time with it refuses instead (rt-blackout, Dec 11)."""
    if isinstance(now, bool) or not isinstance(now, (int, float)):
        return False
    try:
        return math.isfinite(now)
    except OverflowError:  # an int too large for a float
        return False


def _safe(s: str | None) -> str:
    """A header value fit for a log line: at most 64 printable ASCII characters."""
    if not s:
        return "-"
    return "".join(c if 0x21 <= ord(c) < 0x7F else "?" for c in s[:64])


class _Key:
    """One caller's key. Not a dataclass on purpose: no __dict__ (vars() fails), dataclasses.asdict() of a holder keeps
    this object (whose repr is redacted) instead of expanding the secret, and pickling refuses."""

    __slots__ = ("caller", "kid", "secret", "not_after")

    def __init__(self, caller: str, kid: str, secret: bytes, not_after: float | None):
        if hasattr(self, "secret"):
            raise AttributeError("svcid keys are immutable")  # key.__init__(...) again would rewrite the slots
        for name, value in (("caller", caller), ("kid", kid), ("secret", secret), ("not_after", not_after)):
            object.__setattr__(self, name, value)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("svcid keys are immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("svcid keys are immutable")

    def __repr__(self) -> str:
        return f"<svcid key {self.caller}/{self.kid} redacted>"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("svcid keys are not serializable")

    def __getstate__(self):
        raise TypeError("svcid keys are not serializable")  # the default would return the slots, secret included

    def __copy__(self) -> _Key:
        return self

    def __deepcopy__(self, memo: dict) -> _Key:
        return self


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
        text = None
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            pass  # raised below, outside the handler: UnicodeDecodeError.object holds the whole file
        if text is None:
            raise ConfigError(f"{KEYS_FILE_ENV} is not UTF-8")
        return text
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
        if not _finite(now):
            raise ConfigError("svcid: the clock reading at start-up is not a finite number (fail closed)")
        overlap = _int_env(env, OVERLAP_ENV, DEFAULT_OVERLAP_S, 60, MAX_OVERLAP_S)
        listed = [k.strip() for k in (env.get(REVOKED_ENV) or "").split(",") if k.strip()]
        for i, kid in enumerate(listed, 1):
            # Never echo the value: whatever was pasted here may be a key.
            if not _KID_RE.fullmatch(kid):
                raise ConfigError(f"{REVOKED_ENV} has a malformed kid (entry {i})")
            if _KEYLIKE_RE.search(kid):
                raise ConfigError(f"{REVOKED_ENV} entry {i} looks like key material, not a kid")
        revoked = frozenset(listed)
        raw = _read_keys_source(env)
        if raw is None:
            return cls({}, revoked)
        doc, where_bad = None, None
        try:
            doc = json.loads(raw)
        except json.JSONDecodeError as e:
            where_bad = f" (line {e.lineno}, column {e.colno})"  # position only: e.doc is the raw keys JSON
        except (ValueError, RecursionError):
            where_bad = ""
        if where_bad is not None:
            # Raised outside the handler so no __context__ carries the decoder error (and with it the raw JSON).
            raise ConfigError(f"{KEYS_ENV}: not valid JSON{where_bad}")
        if not isinstance(doc, dict):
            raise ConfigError(f"{KEYS_ENV} must be a JSON object {{caller: [keys]}}")
        keys: dict[tuple[str, str], _Key] = {}
        seen_kids: set[str] = set()
        seen_secrets: set[bytes] = set()
        legacy = legacy_token.encode() if legacy_token else None
        for pos, (caller, entries) in enumerate(doc.items(), 1):
            if caller not in ROUTE_ALLOWLIST:
                # Never echo the name: a mis-nested config can put a key here (aegis-security, Dec 11).
                raise ConfigError(f"{KEYS_ENV} entry {pos} names an unknown caller "
                                  f"(expected one of: {', '.join(KNOWN_CALLERS)})")
            if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_KEYS_PER_CALLER:
                raise ConfigError(f"{KEYS_ENV}[{caller}] must be a list of 1..{MAX_KEYS_PER_CALLER} keys")
            live_without_expiry = 0
            for entry in entries:
                if not isinstance(entry, dict) or set(entry) - {"kid", "key", "not_after"}:
                    raise ConfigError(f"{KEYS_ENV}[{caller}]: each key is {{kid, key, not_after?}}")
                kid, key_hex = entry.get("kid"), entry.get("key")
                if not isinstance(kid, str) or not _KID_RE.fullmatch(kid):
                    raise ConfigError(f"{KEYS_ENV}[{caller}]: malformed kid")
                if _KEYLIKE_RE.search(kid):
                    raise ConfigError(f"{KEYS_ENV}[{caller}]: a kid looks like key material (kids are logged)")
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
        if not _finite(now):
            return 0
        return sum(1 for k in self._keys.values()
                   if k.kid not in self._revoked and (k.not_after is None or k.not_after > now))

    def holds(self, caller: str, at: float) -> bool:
        """Whether ``caller`` has a key that is good at this time."""
        return any(self.lookup(c, kid, at)[0] is not None for c, kid in self._keys if c == caller)

    def lookup(self, caller: str, kid: str, now: float) -> tuple[_Key | None, str]:
        if not _finite(now):
            return None, "CLOCK_UNUSABLE"
        key = self._keys.get((caller, kid))
        if key is None:
            return None, "UNKNOWN_KEY"
        if kid in self._revoked:
            return None, "REVOKED_KEY"
        if key.not_after is not None and now >= key.not_after:
            return None, "EXPIRED_KEY"
        return key, "OK"


class _Partition:
    __slots__ = ("seen", "heap")

    def __init__(self) -> None:
        self.seen: dict[str, int] = {}  # nonce -> expiry (signed timestamp + window), alive while expiry >= now
        self.heap: list[tuple[int, str]] = []  # (expiry, nonce), one entry per recorded nonce


class NonceCache:
    """(caller, nonce) pairs for as long as their signed timestamp is fresh (ADR 0055 step 6).

    Expiry is anchored to the SIGNED timestamp: a nonce signed at ts lives until ts + window, inclusive. A request is
    fresh only while |now - ts| <= window, so any request that is still fresh when it reaches this cache finds its
    nonce if it was seen before, however long its body took to arrive.

    One partition per caller, each bounded by max_entries, so a caller can only ever fill its own. Expired entries
    leave through a heap a few at a time (amortized O(log n) per request under the lock, never an O(n) rebuild).

    `horizon` is the latest clock reading this cache has ever acted on. Entries are dropped only once expiry < horizon,
    and a request whose expiry is < horizon is refused as STALE, so a nonce that might have been dropped can never be
    accepted again, even if the wall clock steps backwards.
    """

    def __init__(self, ttl_s: float, max_entries: int = NONCE_CACHE_MAX):
        self._ttl = int(ttl_s)  # the window: how long past its signed timestamp a nonce is kept
        self._max = max_entries
        self._parts: dict[str, _Partition] = {}
        self._horizon = float("-inf")
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return sum(len(p.seen) for p in self._parts.values())

    def check_and_add(self, caller: str, nonce: str, ts: int, now: float) -> str:
        """OK (recorded) | REPLAY | STALE (outside the window at this reading) | FULL (this caller's partition)."""
        if not _finite(now):
            return "STALE"  # never moves the horizon: NaN would pass every test below, inf would end all requests
        exp = int(ts) + self._ttl
        with self._lock:
            if now > self._horizon:
                self._horizon = now
            horizon = self._horizon
            if exp < horizon or int(ts) - self._ttl > now:
                return "STALE"
            part = self._parts.get(caller)
            if part is None:
                part = self._parts[caller] = _Partition()
            dropped = 0
            while part.heap and part.heap[0][0] < horizon and (
                    dropped < NONCE_EXPIRE_BATCH or len(part.seen) >= self._max):
                old_exp, old = heapq.heappop(part.heap)
                if part.seen.get(old) == old_exp:
                    del part.seen[old]
                dropped += 1
            prev = part.seen.get(nonce)
            if prev is not None and prev >= horizon:
                return "REPLAY"
            if prev is None and len(part.seen) >= self._max:
                return "FULL"
            part.seen[nonce] = exp
            heapq.heappush(part.heap, (exp, nonce))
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
    key: _Key  # repr, asdict and deepcopy all keep the redacted _Key object; the secret is never expanded


class Verifier:
    def __init__(self, keyring: Keyring, max_skew_s: int = DEFAULT_SKEW_S, audience: str = AUDIENCE,
                 clock: Callable[[], float] = time.time, nonces: NonceCache | None = None,
                 started: float | None = None):
        """``started``: when this process began. Which nonces an earlier one had seen is lost, so nothing signed before
        that second is taken (REV-5). None: no process behind it, as in a test."""
        self.keyring = keyring
        self.max_skew_s = max_skew_s
        self.audience = audience
        self.clock = clock
        self.not_before = None if started is None else math.floor(started)
        self.nonces = nonces if nonces is not None else NonceCache(ttl_s=max_skew_s)  # an empty cache is falsy
        if self.nonces._ttl < max_skew_s:
            raise ValueError("nonce window shorter than the skew window would let fresh replays through")

    def __repr__(self) -> str:
        return f"<svcid verifier {self.audience} redacted>"

    def _fresh_key(self, caller: str, kid: str, ts: str, now: float) -> _Key:
        """Key usable and timestamp fresh, both judged against the one reading `now` (inclusive edges). A non-finite
        reading is a fault on this side, not the caller's: 503, and nothing is judged with it."""
        if not _finite(now):
            raise Denied(503, "CLOCK_UNUSABLE", caller, kid)
        key, reason = self.keyring.lookup(caller, kid, now)
        if key is None:
            raise Denied(401, reason, caller, kid)
        if abs(now - int(ts)) > self.max_skew_s or (self.not_before is not None and int(ts) < self.not_before):
            raise Denied(401, "STALE", caller, kid)
        return key

    def check_headers(self, headers: Mapping[str, str], now: float | None = None) -> Signed:
        """Steps 1-3 of ADR 0055: shape, key, freshness. Needs no body. One clock reading for all three."""
        caller, kid, ts = headers.get(H_CALLER), headers.get(H_KID), headers.get(H_TS)
        nonce, sig = headers.get(H_NONCE), headers.get(H_SIG)
        m = _SIG_RE.fullmatch(sig or "")
        if (not caller or not kid or not _KID_RE.fullmatch(kid) or not _TS_RE.fullmatch(ts or "")
                or not _NONCE_RE.fullmatch(nonce or "") or m is None):
            raise Denied(401, "MALFORMED", caller, kid)
        key = self._fresh_key(caller, kid, ts, self.clock() if now is None else now)
        return Signed(caller, kid, ts, nonce, m.group(1), key)

    def check_signature(self, s: Signed, method: str, target: bytes, body_sha256_hex: str) -> None:
        """Step 4: the signature only. Records nothing."""
        msg = canonical(self.audience, s.caller, s.kid, s.timestamp, s.nonce, method, target, body_sha256_hex)
        expected = hmac.new(s.key.secret, msg, hashlib.sha256).hexdigest().encode("ascii")
        if not hmac.compare_digest(expected, s.signature.encode("ascii")):
            raise Denied(401, "BAD_SIGNATURE", s.caller, s.kid)

    @staticmethod
    def check_route(s: Signed, method: str, route_template: str | None) -> None:
        """Step 5: the caller's allowlist. Runs before the nonce is recorded, so a denied request consumes nothing."""
        allowed = ROUTE_ALLOWLIST.get(s.caller, frozenset())
        if route_template is None or (method.upper(), route_template) not in allowed:
            raise Denied(403, "ROUTE_DENIED", s.caller, s.kid)

    def check_nonce(self, s: Signed, now: float | None = None) -> None:
        """Step 6: re-judge key and freshness at this moment (the body may have taken a while), then the replay check,
        all against one clock reading taken here, after the body."""
        now = self.clock() if now is None else now
        self._fresh_key(s.caller, s.kid, s.timestamp, now)
        verdict = self.nonces.check_and_add(s.caller, s.nonce, int(s.timestamp), now)
        if verdict == "STALE":
            raise Denied(401, "STALE", s.caller, s.kid)
        if verdict == "REPLAY":
            raise Denied(401, "REPLAY", s.caller, s.kid)
        if verdict == "FULL":
            raise Denied(503, "NONCE_CACHE_FULL", s.caller, s.kid)

    def verify(self, headers: Mapping[str, str], method: str, target: bytes, body_sha256_hex: str,
               route_template: str | None) -> Signed:
        """All six steps for a request whose body is already in hand (one reading for 1-3, one for 6)."""
        s = self.check_headers(headers)
        self.check_signature(s, method, target, body_sha256_hex)
        self.check_route(s, method, route_template)
        self.check_nonce(s)
        return s


def verifier_from_env(env: Mapping[str, str], mode: Mode, legacy_token: str | None,
                      clock: Callable[[], float] = time.time) -> Verifier:
    skew = _int_env(env, SKEW_ENV, DEFAULT_SKEW_S, MIN_SKEW_S, MAX_SKEW_S)
    now = clock()
    ring = Keyring.from_env(env, now, legacy_token)
    if mode is Mode.ON and ring.usable(now) == 0:
        raise ConfigError(f"{MODE_ENV}=on but no usable key is configured ({KEYS_ENV} / {KEYS_FILE_ENV}): "
                          "every request would be refused, so this service refuses to start (fail closed)")
    return Verifier(ring, max_skew_s=skew, clock=clock, started=now)


def build_dependency(mode: Mode, verifier: Verifier, legacy: Callable[[str | None], None]) -> Callable:
    """The FastAPI dependency replacing api.require_auth when the switch is dual or on (never for off)."""
    def deny(d: Denied) -> HTTPException:
        log.warning("svcid event=denied reason=%s caller=%s kid=%s", d.reason, _safe(d.caller), _safe(d.kid))
        if d.status == 403:
            return HTTPException(status_code=403, detail=PUBLIC_403)
        if d.status == 503:
            detail = PUBLIC_503 if d.reason == "NONCE_CACHE_FULL" else PUBLIC_503_CLOCK
            return HTTPException(status_code=503, detail=detail, headers={"Retry-After": "1"})
        return HTTPException(status_code=401, detail=PUBLIC_401, headers={"WWW-Authenticate": "ZBM-HMAC-SHA256"})

    async def require_service_identity(request: Request) -> None:
        if H_SIG not in request.headers:
            if mode is Mode.DUAL:
                legacy(request.headers.get("authorization"))
                log.info("svcid event=legacy_bearer method=%s", _safe(request.method))
                return
            raise deny(Denied(401, "MALFORMED"))
        try:
            signed = verifier.check_headers(request.headers, verifier.clock())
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
            verifier.check_nonce(signed)  # its own clock reading, after the body: see NonceCache
        except Denied as d:
            raise deny(d) from None
        request.state.svc_caller = signed.caller

    return require_service_identity
