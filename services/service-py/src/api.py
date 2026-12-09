"""
REST surface for Customer Service (30) + Client Success (29) (ADR 0014).

Same discipline as security-py / legal-py (the request-limit, no-store, bearer and caller blocks are copied from
security-py's api.py):
- fail-closed bearer auth on every route except /health; the service refuses to start without SVC_SERVICE_TOKEN;
  ``hmac.compare_digest`` in ``try/except TypeError`` (a non-ASCII token is a 401, never a 500);
- caller identity from ``X-SVC-Caller-Token`` (SVC_CALLER_TOKENS; SHA-256 digests compared against EVERY configured
  token, no early exit); a wrong or absent caller token is a 403;
- Andre's actions arrive through the ``dashboard`` caller AND carry ``X-Andre-Approval-Token`` (FounderGate,
  legal-py's): the dashboard alone is never Andre;
- a body naming a date of birth, government id, card or bank account number, IP or device anywhere is refused 422
  before it is parsed (legal-py's FORBIDDEN_KEYS);
- every response carries ``Cache-Control: no-store``; /docs, /redoc, /openapi.json disabled; bind 127.0.0.1 unless
  SVC_BIND_ADDR says otherwise; port 8460; hardened launcher (serve.py);
- request limits before any route: target 4 KiB (414), head 16 KiB (431), body 128 KiB (413), JSON only (415),
  JSON nesting depth and member count bounded (422, counted on the DECODED text: UTF-8, -16 or -32, as the parser reads
  it), body read deadline (408). Error bodies carry a reason code from reasons.py and never echo request content.
- the voice-decision route alone has a larger cap, derived from the turn and text limits the voice brain and the call
  summarizer declare (``VOICE_MAX_BODY_BYTES``), and only for a request carrying the service bearer token; a body
  over it, or with a hostile JSON shape, is never a silent 413 / 422 there: it is a call nobody read and pages
  VOICE_UNREADABLE_CALL (AEGIS rt-gremlin round 2).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
import unicodedata
from typing import Any, Callable, Optional

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool

import call_summarizer
import config as config_mod
import lookalikes
import models as m
import voice_brain
from errors import Forbidden, Invalid, SvcError
from founder import HEADER as FOUNDER_HEADER
from founder import FounderGate
from legal_client import HttpLegal
from ledger import HttpLedgerClient, Recorder, UnconfiguredLedgerClient
from ports import Ports
from reasons import R
from service import CATALOGS, JOBS, SupportService
from store import BodyStore, RecordLog

log = logging.getLogger("service.api")

CALLER_HEADER = "X-SVC-Caller-Token"
MAX_BODY_BYTES = 128 * 1024
MAX_TARGET_BYTES = 4096
MAX_HEAD_BYTES = 16 * 1024
BODY_READ_TIMEOUT_S = 30.0
MAX_JSON_DEPTH = 32
MAX_JSON_MEMBERS = 20_000
ERROR_MAX_ERRORS = 20
ERROR_MAX_STR = 120

ROUTE_LIMITS: list[tuple[re.Pattern, int]] = []
DEFAULT_ROUTE_LIMIT = 128 * 1024

# The voice-decision route's body cap, derived from the limits the two readers of the body declare (AEGIS rt-gremlin
# round 2, G2: a valid long emergency call was refused 413 by the 128 KiB cap before anyone read it). Every caller
# turn is carried twice: in call.turns (the voice brain: at most 200 turns of 2000 characters) and in
# transcript.turns (the call summarizer: at most 400 turns of 2000 characters, the receptionist's included). A
# character is counted at 6 bytes, its widest JSON form in the Basic Multilingual Plane (a "\uXXXX" escape, what
# Python's json.dumps writes by default; raw UTF-8 needs at most 4), plus 256 bytes of keys and punctuation per turn
# and 512 KiB for everything else (the pack, the schedule, up to 500 prior records, transcript metadata).
# 1,200,000 characters -> 7,877,888 bytes. A body over it still pages (VOICE_UNREADABLE_CALL, nothing kept).
VOICE_DECISION_PATH = "/svc/v1/calls/voice-decision"
VOICE_TEXT_CHARS = (voice_brain.MAX_TURNS * voice_brain.MAX_TEXT
                    + call_summarizer.MAX_TURNS * call_summarizer.MAX_TURN_TEXT)
VOICE_BYTES_PER_CHAR = 6
VOICE_TURN_OVERHEAD_BYTES = 256
VOICE_ENVELOPE_BYTES = 512 * 1024
VOICE_MAX_BODY_BYTES = (VOICE_TEXT_CHARS * VOICE_BYTES_PER_CHAR
                        + (voice_brain.MAX_TURNS + call_summarizer.MAX_TURNS) * VOICE_TURN_OVERHEAD_BYTES
                        + VOICE_ENVELOPE_BYTES)
# the ASGI scope key that carries, to the route, the SHA-256 of a body the input limits did not let the parser read
# (over the route's raised cap: its first bytes up to the cap; a hostile JSON shape: all of it)
UNREAD_SCOPE_KEY = "zbm.unread_body_sha256"

# legal-py's i03_acceptance.FORBIDDEN_KEYS: refused anywhere in a body, at any depth (ADR 0014 decision 21)
FORBIDDEN_KEYS = frozenset({
    "ip", "ip_address", "ipaddress", "ip_addr", "remote_addr", "remote_ip", "client_ip", "x_forwarded_for",
    "user_agent", "useragent", "ua", "device", "device_id", "device_fingerprint", "fingerprint", "browser",
    "dob", "date_of_birth", "birth_date", "birthdate", "ssn", "tin", "ein", "tax_id", "government_id", "passport",
    "drivers_license", "national_id", "card_number", "pan", "cvv", "cvc", "account_number", "routing_number", "iban",
})


FORBIDDEN_COMPACT = frozenset(k.replace("_", "") for k in FORBIDDEN_KEYS)
_CAMEL_BREAK = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_KEY_SEPARATORS = re.compile(r"[^a-z0-9]+")


def key_forms(key: str) -> tuple[str, str]:
    """(snake form, compact form) of one body key, the way it is matched against ``FORBIDDEN_KEYS`` (AEGIS rt-gremlin
    round 2, G5: only case and "-" were folded, so "deviceId", "clientIp", "ｉｐ", "i\u200bp" or "user agent" got
    through). NFKC (fullwidth letters), invisible and format characters removed, camelCase split, casefolded, every
    run of other characters one "_"; the compact form drops the "_" too ("devIce_ID" -> "deviceid")."""
    t = lookalikes.strip_invisible(unicodedata.normalize("NFKC", key))
    t = _CAMEL_BREAK.sub("_", t).casefold()
    snake = _KEY_SEPARATORS.sub("_", t).strip("_")
    return snake, snake.replace("_", "")


def forbidden_key(key: Any) -> bool:
    """The key names a field this service never takes (IP, user agent, device, date of birth, government id, payment
    data), in any spelling ``key_forms`` folds."""
    snake, compact = key_forms(str(key))
    return snake in FORBIDDEN_KEYS or compact in FORBIDDEN_COMPACT


def forbidden_keys(obj: Any, path: str = "", depth: int = 0) -> list[str]:
    """The paths of every forbidden key in a parsed body, at any depth up to 40."""
    out: list[str] = []
    if depth > 40:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if forbidden_key(k):
                out.append(p[:120])
            out += forbidden_keys(v, p, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:10_000]:
            out += forbidden_keys(v, path, depth + 1)
    return out


# Python's own bound on the digits of an integer read from text (sys.int_info.str_digits_check_threshold's default)
MAX_INT_DIGITS = 4300
_REQUEST_ID = TypeAdapter(m.Id)


def decode_json_text(raw: bytes) -> tuple[str, bool]:
    """(the text, damaged) of one JSON body, decoded the way ``json.loads`` decodes bytes: the encoding from
    ``json.detect_encoding`` (UTF-8 with or without a BOM, UTF-16 or UTF-32 by the byte pattern), lone surrogates
    passed through. A byte sequence that does not decode in that encoding is read as U+FFFD and makes the body
    ``damaged``. The ONE decoder of a body: the shape check and the voice route read the same text (AEGIS
    rt-gremlin round 2, G1: the shape check read UTF-16 bytes as if they were UTF-8)."""
    encoding = json.detect_encoding(raw)
    try:
        return raw.decode(encoding, "surrogatepass"), False
    except UnicodeDecodeError:
        return raw.decode(encoding, "replace"), True


def _parse_json(raw: bytes) -> tuple[Any, bool]:
    """(the JSON value, damaged) for one request body, decoded by ``decode_json_text`` (a byte that does not decode is
    read as U+FFFD) and with an integer longer than ``MAX_INT_DIGITS`` digits read as text; either one makes the body
    ``damaged``. ``None`` for an empty body. A body that is not JSON at all raises ``RequestValidationError`` (422)."""
    if not raw:
        return None, False
    text, damaged = decode_json_text(raw)

    def bounded_int(digits: str):
        nonlocal damaged
        if len(digits.lstrip("-")) > MAX_INT_DIGITS:
            damaged = True
            return digits
        return int(digits)

    try:
        return json.loads(text, parse_int=bounded_int), damaged
    except json.JSONDecodeError as exc:
        raise RequestValidationError([{"loc": ("body", exc.pos), "msg": "JSON decode error",
                                       "type": "json_invalid"}]) from None


def _voice_shaped(payload: Any) -> bool:
    """The body is a voice-decision request at all: an object with a call object and a valid request id."""
    if not isinstance(payload, dict) or not isinstance(payload.get("call"), dict):
        return False
    try:
        _REQUEST_ID.validate_python(payload.get("request_id"))
    except ValidationError:
        return False
    return True


def unreadable_voice_request(payload: dict) -> dict:
    """What is kept of a voice-decision request that has a call object and a request id but is otherwise invalid:
    the request id, the brand when it is one of ours, and the mark that nobody read the call. Nothing else of the
    body (no forbidden value, no transcript line) is kept, logged or echoed."""
    brand = payload.get("brand")
    return {"request_id": payload["request_id"], "brand": brand if brand in ("zbm", "zbc") and type(brand) is str
            else None, "unreadable": True}


def unread_voice_request(digest: str, key: bytes) -> dict:
    """What is kept of a voice-decision body the route could not read at all (over ``VOICE_MAX_BODY_BYTES``, a
    hostile JSON shape, or a parser failure): no request id could be read, so the request id is a digest of the bytes
    received, keyed with the service's HMAC key (a retry of the same body is the same request; the id cannot be
    matched against a guessed body). Nothing of the body is kept; the service pages VOICE_UNREADABLE_CALL (AEGIS
    rt-gremlin round 2, G2)."""
    keyed = hmac.new(key, digest.encode("ascii"), hashlib.sha256).hexdigest()
    return {"request_id": "unread:" + keyed[:48], "brand": None, "unreadable": True}


def _strict_or_422(strict: Callable[[Any], dict], payload: Any) -> dict:
    """The strict read of a body that is not a voice-decision request at all: its 422, and never a 500 (a failure
    other than a validation error is a 422 too)."""
    try:
        return strict(payload)
    except RequestValidationError:
        raise
    except Exception as exc:                                # noqa: BLE001 - never a 500 on the voice route
        log.warning("voice-decision body refused (%s)", type(exc).__name__)
        raise RequestValidationError([{"loc": ("body",), "msg": "not a voice-decision request",
                                       "type": "invalid"}]) from None


def route_limit(path: str) -> int:
    for rx, limit in ROUTE_LIMITS:
        if rx.match(path):
            return limit
    return DEFAULT_ROUTE_LIMIT


def utf8_safe(value: Any) -> Any:
    """``value`` with every string made UTF-8 encodable: a character that cannot be encoded (a lone surrogate, which
    valid JSON can carry as a ``\\udc00`` escape) is written as its backslash escape text. The ONE guard for text a
    caller sent that an error body echoes (AEGIS rt-gremlin round 3, G6: a lone-surrogate key named in a 422 ``loc``
    could not be encoded, so the handler raised and the route answered 500). Applied to every error body."""
    if isinstance(value, str):
        return value.encode("utf-8", "backslashreplace").decode("utf-8")
    if isinstance(value, dict):
        return {utf8_safe(k): utf8_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [utf8_safe(v) for v in value]
    return value


def _plain(status_code: int, detail: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=utf8_safe({"detail": detail, **extra}))


# a JSON string, closed or running to the end of the text (the unrolled form: linear, no backtracking)
_JSON_STRING = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"?', re.DOTALL)
_JSON_STRUCTURE = re.compile(r"[\[\]{},]")


def json_shape_problem(body: bytes | str) -> Optional[str]:
    """Nesting depth and member count of a JSON text, counted outside strings on the DECODED text
    (``decode_json_text``: UTF-8, -16 or -32, as the parser will read it; AEGIS rt-gremlin round 2, G1: a byte scan
    of a UTF-16 body lost track of its strings at a character whose low byte is a quote, so depth and commas went
    uncounted). Linear, no parsing. Members = object keys + array items, approximated by separators; enough to refuse
    a hostile shape before the parser."""
    text = decode_json_text(body)[0] if isinstance(body, bytes) else body
    depth = members = 0
    for found in _JSON_STRUCTURE.finditer(_JSON_STRING.sub("", text)):
        c = found.group()
        if c in "{[":
            depth += 1
            members += 1
            if depth > MAX_JSON_DEPTH:
                return f"JSON nested deeper than {MAX_JSON_DEPTH}"
        elif c in "}]":
            depth -= 1
        else:
            members += 1
            if members > MAX_JSON_MEMBERS:
                return f"JSON with more than {MAX_JSON_MEMBERS} members"
    return None


def is_json_content_type(value: Optional[bytes]) -> bool:
    if not value:
        return False
    main = value.split(b";", 1)[0].strip().lower()
    return main == b"application/json" or (main.startswith(b"application/") and main.endswith(b"+json"))


async def _read_body(receive, limit: int) -> tuple[str, bytes]:
    """Read one request body against its cap and the read deadline: ("ok", the body), ("over", exactly its first
    ``limit`` bytes; the rest is not read), ("late", b"") when the deadline passed, ("gone", b"") when the client
    went away."""
    chunks, size = [], 0
    deadline = time.monotonic() + BODY_READ_TIMEOUT_S
    while True:
        try:
            message = await asyncio.wait_for(receive(), max(0.0, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            return "late", b""
        if message["type"] != "http.request":
            return "gone", b""
        chunk = message.get("body") or b""
        if size + len(chunk) > limit:
            chunks.append(chunk[:limit - size])
            return "over", b"".join(chunks)
        size += len(chunk)
        chunks.append(chunk)
        if not message.get("more_body"):
            return "ok", b"".join(chunks)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class InputLimits:
    """Outermost ASGI middleware: refuse over-long targets and heads, bodies over the route's cap (by Content-Length
    and on the bytes received), non-JSON bodies and hostile JSON shapes, before any route sees them.

    ``raised`` gives a route a larger cap than the default (the voice-decision route: ``VOICE_MAX_BODY_BYTES``), used
    only when the request carries the service bearer token ``bearer`` (an unauthenticated body never gets more than
    the default cap). On such a route a body over the raised cap, or one with a hostile JSON shape, is not refused:
    the route gets an empty body and the SHA-256 of the bytes read (up to the cap) under ``UNREAD_SCOPE_KEY``, and
    decides what an unread body means (the voice route pages VOICE_UNREADABLE_CALL; AEGIS rt-gremlin round 2, G1,
    G2: an emergency is never refused silently by a limit)."""

    def __init__(self, app, bearer: Optional[str] = None, raised: Optional[dict[str, int]] = None):
        self.app = app
        self._bearer = bearer.encode("utf-8") if bearer else None
        self._raised = dict(raised or {})

    def _raised_limit(self, path: str, headers) -> Optional[int]:
        """The path's raised cap when it has one and the request's bearer token is the service token, else None."""
        limit = self._raised.get(path)
        if limit is None or self._bearer is None:
            return None
        for name, value in headers:
            if name == b"authorization":
                ok = value.startswith(b"Bearer ") and hmac.compare_digest(value[7:], self._bearer)
                return limit if ok else None
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        target = len(scope.get("raw_path") or path.encode("utf-8", "surrogatepass")) \
            + len(scope.get("query_string") or b"")
        if target > MAX_TARGET_BYTES:
            too_long = _plain(414, f"request target longer than {MAX_TARGET_BYTES} bytes; refused")
            return await too_long(scope, receive, send)
        headers = scope.get("headers") or ()
        if target + sum(len(k) + len(v) + 4 for k, v in headers) > MAX_HEAD_BYTES:
            return await _plain(431, f"request head larger than {MAX_HEAD_BYTES} bytes; refused")(scope, receive, send)
        raised = self._raised_limit(path, headers)
        limit = raised if raised is not None else min(route_limit(path), MAX_BODY_BYTES)
        too_large = _plain(413, f"request body larger than {limit} bytes for this route; refused")
        ctype = None
        declared = None
        chunked = False
        for name, value in headers:
            if name == b"content-length":
                if not value.isdigit():
                    return await _plain(400, "invalid Content-Length")(scope, receive, send)
                declared = int(value)
                if declared > limit and raised is None:
                    return await too_large(scope, receive, send)
            elif name == b"content-type":
                ctype = value
            elif name == b"transfer-encoding" and b"chunked" in value.lower():
                chunked = True
        if (declared or chunked) and not is_json_content_type(ctype):
            return await _plain(415, "request bodies must be application/json")(scope, receive, send)
        state, body = await _read_body(receive, limit)
        if state == "late":
            return await _plain(408, "request body not received in time; refused")(scope, receive, send)
        if state == "gone":
            return
        if state == "over" and raised is None:
            return await too_large(scope, receive, send)
        if state == "ok" and body:
            if not is_json_content_type(ctype):
                return await _plain(415, "request bodies must be application/json")(scope, receive, send)
            problem = await run_in_threadpool(json_shape_problem, body)
            if problem and raised is None:
                return await _plain(422, f"request body refused: {problem}")(scope, receive, send)
            state = "over" if problem else state
        if state == "over":                     # a raised route: the route decides what an unread body means
            scope = {**scope, UNREAD_SCOPE_KEY: await run_in_threadpool(_sha256_hex, body)}
            body = b""
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def make_require_auth(required_token: str, on_failure: Callable[[], None] = lambda: None) -> Callable:
    def require_auth(authorization: Optional[str] = Header(default=None)) -> None:
        if authorization is None or not authorization.startswith("Bearer "):
            on_failure()
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                                detail="missing or malformed Authorization header (expected: Bearer <token>)",
                                headers={"WWW-Authenticate": "Bearer"})
        supplied = authorization.removeprefix("Bearer ")
        try:
            valid = hmac.compare_digest(supplied, required_token)
        except TypeError:
            valid = False  # non-ASCII token: invalid (401), never a 500
        if not valid:
            on_failure()
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token",
                                headers={"WWW-Authenticate": "Bearer"})

    return require_auth


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).digest()


class Callers:
    def __init__(self, tokens: dict[str, str]):
        self._digests = {name: _digest(tok) for name, tok in tokens.items()}

    def identify(self, supplied: Optional[str]) -> Optional[str]:
        if not supplied:
            return None
        d = _digest(supplied)
        found = None
        for name, dg in self._digests.items():  # no early exit
            if hmac.compare_digest(d, dg):
                found = name
        return found


def _sanitize(errors: list[dict]) -> dict:
    out = []
    for e in errors[:ERROR_MAX_ERRORS]:
        loc = [utf8_safe(x)[:ERROR_MAX_STR] if isinstance(x, str) else x for x in list(e.get("loc", ()))[:8]]
        out.append({"loc": loc, "msg": utf8_safe(str(e.get("msg", "")))[:ERROR_MAX_STR], "type": e.get("type")})
    return utf8_safe({"detail": out, "errors_total": len(errors)})




class NoStore:
    """Every answer (a released secret above all) is marked not to be cached or stored anywhere."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_no_store(message):
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                headers += [(b"cache-control", b"no-store"), (b"pragma", b"no-cache"),
                            (b"x-content-type-options", b"nosniff")]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_no_store)



SV_ID = re.compile(r"^sv-[a-z]{3}-[0-9a-f]{40}$")
ITEM_ID = re.compile(r"^[a-z][a-z0-9_-]{2,59}$")
ACCOUNT_ID = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
CONTACT_REF = re.compile(r"^[a-z_]{1,20}:[A-Za-z0-9._-]{1,100}$")
BRAND = re.compile(r"^(zbm|zbc)$")


def _id(value: str, rx: re.Pattern) -> str:
    if not isinstance(value, str) or not rx.fullmatch(value):
        raise Invalid(R("INVALID"), field="path")
    return value


CATALOG_MODELS = {"kb": m.ArticleSave, "template": m.TemplateSave, "offer": m.OfferSave}
CATALOG_PATHS = {"kb": "kb/articles", "template": "templates", "offer": "offers"}


def create_app(service: SupportService, settings: config_mod.Settings) -> FastAPI:
    app = FastAPI(title="ZBM/ZBC Customer Service (30) + Client Success (29)", version="0.1.0", docs_url=None,
                  redoc_url=None, openapi_url=None,
                  description="Tickets, approved answers, escalations, consent, health scores and save plans.")
    svc = service
    auth = [Depends(make_require_auth(settings.service_token))]
    callers = Callers(settings.caller_tokens)
    gate = FounderGate.build(settings.andre_token, settings.service_token, settings.caller_tokens.values())
    app.state.service = svc
    app.state.gate = gate

    def caller(*allowed: str) -> Callable:
        def dep(request: Request) -> str:
            name = callers.identify(request.headers.get(CALLER_HEADER))
            if name is None:
                raise Forbidden(R("CALLER_UNKNOWN"))
            if allowed and name not in allowed:
                raise Forbidden(R("CALLER_NOT_ALLOWED"))
            return name
        return dep

    dashboard = caller("dashboard")

    def andre(request: Request, who: str = Depends(dashboard)) -> str:
        gate.verify(request.headers.get(FOUNDER_HEADER))
        return "andre"

    def andre_if_presented(request: Request) -> bool:
        """True only for a VERIFIED Andre token; a presented but wrong token is refused (403), never ignored."""
        supplied = request.headers.get(FOUNDER_HEADER)
        if supplied is None:
            return False
        gate.verify(supplied)
        return True

    def body(model: type[BaseModel]) -> Callable:
        def parse(payload: Any = Body(default=None)) -> dict:
            if payload is None:
                raise RequestValidationError([{"loc": ("body",), "msg": "a JSON body is required", "type": "missing"}])
            bad = forbidden_keys(payload)
            if bad:
                raise RequestValidationError([{"loc": ("body", b), "msg": "this service never takes an IP, "
                                               "user-agent, device, date of birth, government id or payment data",
                                               "type": "forbidden_field"} for b in bad[:20]])
            try:
                return model.model_validate(payload).model_dump(mode="json")
            except ValidationError as exc:
                raise RequestValidationError(
                    [{**e, "loc": ("body", *e.get("loc", ()))} for e in exc.errors(include_url=False,
                                                                                   include_input=False)]
                ) from None
        return parse

    def voice_body(model: type[BaseModel]) -> Callable:
        """The voice-decision route's body (AEGIS rt-gremlin R4; docs/rr/f1b-rebuild.md "Fail closed toward the
        owner"): only a body that is not the request shape at all (not JSON, no call object, no valid request id) is
        a 422, read with the usual strict checks. Any other invalid body (a forbidden key such as ``device``, ``ua`` or
        ``ip`` anywhere in it, a bad brand, a transcript that is not an object, a byte that does not decode, an
        over-long integer) is a call nobody read: it becomes ``unreadable_voice_request`` (no content, no forbidden
        value) and the service pages Andre with VOICE_UNREADABLE_CALL. A refused emergency must never be silent.

        AEGIS rt-gremlin round 2 (G1, G2): this runs after the bearer check, and NO exception leaves it as a 500. A
        body over ``VOICE_MAX_BODY_BYTES`` or nested deeper / wider than the JSON limits (the middleware hands over
        only its digest), or one the parser fails on
        (a RecursionError, a MemoryError) becomes ``unread_voice_request`` (an id keyed from the bytes, nothing kept);
        any failure past the request id (a serializer ValueError on a deep value, anything else) becomes
        ``unreadable_voice_request``."""
        strict = body(model)
        key = settings.hmac_key

        async def parse(request: Request) -> dict:
            unread = request.scope.get(UNREAD_SCOPE_KEY)
            if unread is not None:
                log.warning("voice-decision body over the input limits: paged unread")
                return unread_voice_request(unread, key)
            raw = await request.body()
            try:
                payload, damaged = await run_in_threadpool(_parse_json, raw)
            except RequestValidationError:
                raise                                       # not JSON at all: not the request shape (422)
            except Exception as exc:                        # noqa: BLE001 - fail closed toward the owner
                log.warning("voice-decision body not parsed (%s): paged unread", type(exc).__name__)
                return unread_voice_request(_sha256_hex(raw), key)
            if not _voice_shaped(payload):
                return _strict_or_422(strict, payload)
            try:
                if damaged or forbidden_keys(payload):
                    return unreadable_voice_request(payload)
                return model.model_validate(payload).model_dump(mode="json")
            except Exception as exc:                        # noqa: BLE001 - ValidationError, a serializer ValueError
                if not isinstance(exc, ValidationError):
                    log.warning("voice-decision body not validated (%s): paged unreadable", type(exc).__name__)
                return unreadable_voice_request(payload)
        return parse

    def inbound_body(model: type[BaseModel]) -> Callable:
        """Sweep A (AEGIS M2): an inbound email / SMS from the gateway is read leniently (models._lenient_inbound) and
        has no forbidden-key scan: unknown fields are dropped before validation and never stored, so a gateway field
        named like an IP or a device cannot get an opt-out refused. A body that is not a JSON object is read as empty."""
        def parse(payload: Any = Body(default=None)) -> dict:
            raw = payload if isinstance(payload, dict) else {}
            try:
                return model.model_validate(raw).model_dump(mode="json")
            except ValidationError as exc:
                raise RequestValidationError(
                    [{**e, "loc": ("body", *e.get("loc", ()))} for e in exc.errors(include_url=False,
                                                                                   include_input=False)]
                ) from None
        return parse

    @app.exception_handler(RequestValidationError)
    def _validation(_: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content=_sanitize(exc.errors()))

    @app.exception_handler(SvcError)
    def _domain(_: Request, exc: SvcError):
        return JSONResponse(status_code=exc.status_code, content=utf8_safe({"detail": exc.reason, **exc.body}))

    @app.exception_handler(Exception)
    def _unexpected(_: Request, exc: Exception):
        log.error("unexpected %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    # ------------------------------------------------------------------ health and status

    @app.get("/health")
    def health():
        status = svc.health()["status"]                    # unauthenticated: ok, degraded or closed, nothing more
        if status == "closed":                             # AEGIS a5dd261 I7: a closed instance is not serving
            return JSONResponse(status_code=503, content={"status": status})
        return {"status": status}

    @app.get("/svc/v1/status", dependencies=auth)
    def full_status(who: str = Depends(dashboard)) -> dict:
        return {**svc.health(), "andre_approvals_configured": gate.configured}

    # ------------------------------------------------------------------ contacts and consent

    @app.post("/svc/v1/contacts", dependencies=auth, status_code=201)
    def save_contact(req: dict = Depends(body(m.ContactSave)), who: str = Depends(caller("hub", "onboarding"))) -> dict:
        return svc.save_contact(who, req)

    @app.get("/svc/v1/contacts/{contact_id}", dependencies=auth)
    def contact(contact_id: str, who: str = Depends(dashboard)) -> dict:
        return svc.contact_view(_id(contact_id, SV_ID))

    @app.get("/svc/v1/contacts/{contact_id}/consents", dependencies=auth)
    def consents(contact_id: str, who: str = Depends(caller("dashboard", "hub", "compliance_38"))) -> list:
        return svc.consents_view(_id(contact_id, SV_ID))

    @app.post("/svc/v1/contacts/{contact_id}/sms-pause/clear", dependencies=auth)
    def clear_sms_pause(contact_id: str, req: dict = Depends(body(m.RequestOnly)), who: str = Depends(andre)) -> dict:
        return svc.clear_sms_pause(_id(contact_id, SV_ID), req)

    @app.post("/svc/v1/consents", dependencies=auth, status_code=201)
    def consent(req: dict = Depends(body(m.ConsentRecord)), who: str = Depends(caller("hub", "onboarding"))) -> dict:
        return svc.record_consent(who, req)

    @app.post("/svc/v1/consents/revoke", dependencies=auth)
    def revoke(request: Request, req: dict = Depends(body(m.ConsentRevoke)),
               who: str = Depends(caller("hub", "dashboard"))) -> dict:
        # V2-L2: a revocation always goes through; a bad optional Andre token only means it is recorded as "dashboard"
        try:
            andre_ok = who == "dashboard" and andre_if_presented(request)
        except SvcError:
            andre_ok = False
        return svc.revoke_consent(who, req, andre=andre_ok)

    # ------------------------------------------------------------------ inbound

    @app.post("/svc/v1/chat/messages", dependencies=auth, status_code=201)
    def chat(req: dict = Depends(body(m.ChatIn)), who: str = Depends(caller("hub"))) -> dict:
        return svc.inbound(who, "chat", req)

    @app.get("/svc/v1/chat/threads/{ticket_id}", dependencies=auth)
    def thread(ticket_id: str, contact_ref: str = Query(max_length=121), brand: str = Query(max_length=3),
               who: str = Depends(caller("hub"))) -> dict:
        return svc.thread(_id(ticket_id, SV_ID), _id(contact_ref, CONTACT_REF), _id(brand, BRAND))

    @app.post("/svc/v1/inbound/email", dependencies=auth, status_code=201)
    def email_in(req: dict = Depends(inbound_body(m.EmailIn)), who: str = Depends(caller("email_gateway"))) -> dict:
        return svc.inbound(who, "email", req)

    @app.post("/svc/v1/inbound/sms", dependencies=auth, status_code=201)
    def sms_in(req: dict = Depends(inbound_body(m.SmsIn)), who: str = Depends(caller("sms_gateway"))) -> dict:
        return svc.inbound(who, "sms", req)

    # ------------------------------------------------------------------ phone (plumbing; no voice provider)

    @app.post("/svc/v1/calls", dependencies=auth, status_code=201)
    def call(req: dict = Depends(body(m.CallIn)), who: str = Depends(caller("voice_gateway"))) -> dict:
        return svc.record_call(who, req)

    @app.post("/svc/v1/calls/voice-decision", dependencies=auth, status_code=201)
    def voice_decision(req: dict = Depends(voice_body(m.VoiceDecisionIn)),
                       who: str = Depends(caller("voice_gateway"))) -> dict:
        """RR-F1b: one answered call through the voice brain and the summarizer; pages and CHECK NOW alert Andre."""
        return svc.voice_decision(who, req)

    @app.post("/svc/v1/calls/route", dependencies=auth)
    def call_route(req: dict = Depends(body(m.CallRoute)), who: str = Depends(caller("voice_gateway"))) -> dict:
        return svc.route_call(req["brand"])

    @app.post("/svc/v1/calls/{call_id}/handoff", dependencies=auth)
    def call_handoff(call_id: str, req: dict = Depends(body(m.RequestOnly)),
                     who: str = Depends(caller("voice_gateway", "dashboard"))) -> dict:
        return svc.call_handoff(who, _id(call_id, SV_ID), req)

    @app.put("/svc/v1/phone/routing/{brand}", dependencies=auth)
    def routing(brand: str, req: dict = Depends(body(m.RoutingSet)), who: str = Depends(andre)) -> dict:
        return svc.set_routing(_id(brand, BRAND), req)

    # ------------------------------------------------------------------ tickets

    @app.get("/svc/v1/tickets", dependencies=auth)
    def tickets(status_: Optional[str] = Query(default=None, alias="status",
                                               pattern="^(open|pending_customer|escalated|resolved|closed)$"),
                brand: Optional[str] = Query(default=None, pattern="^(zbm|zbc)$"),
                queue: Optional[str] = Query(default=None, pattern="^(bot|andre)$"),
                who: str = Depends(dashboard)) -> list:
        return svc.tickets_view(status_, brand, queue)

    @app.get("/svc/v1/tickets/{ticket_id}", dependencies=auth)
    def ticket(ticket_id: str, who: str = Depends(dashboard)) -> dict:
        return svc.ticket_view(_id(ticket_id, SV_ID))

    @app.post("/svc/v1/tickets/{ticket_id}/reply", dependencies=auth, status_code=201)
    def reply(ticket_id: str, req: dict = Depends(body(m.Reply)), who: str = Depends(andre)) -> dict:
        return svc.reply(_id(ticket_id, SV_ID), req)

    @app.post("/svc/v1/tickets/{ticket_id}/status", dependencies=auth)
    def set_status(request: Request, ticket_id: str, req: dict = Depends(body(m.StatusSet)),
                   who: str = Depends(dashboard)) -> dict:
        return svc.set_status(who, _id(ticket_id, SV_ID), req, andre=andre_if_presented(request))

    @app.post("/svc/v1/tickets/{ticket_id}/priority", dependencies=auth)
    def set_priority(ticket_id: str, req: dict = Depends(body(m.PrioritySet)), who: str = Depends(dashboard)) -> dict:
        return svc.set_priority(who, _id(ticket_id, SV_ID), req)

    # ------------------------------------------------------------------ catalogue: KB articles, templates, offers

    def catalog_routes(catalog: str) -> None:
        base = f"/svc/v1/{CATALOG_PATHS[catalog]}"
        model = CATALOG_MODELS[catalog]

        @app.post(base, dependencies=auth, status_code=201, name=f"{catalog}_save")
        def save(req: dict = Depends(body(model)), who: str = Depends(dashboard)) -> dict:
            return svc.save_item(catalog, req)

        @app.get(base, dependencies=auth, name=f"{catalog}_list")
        def listing(who: str = Depends(dashboard)) -> list:
            return svc.catalog_view(catalog)

        @app.post(base + "/{item_id}/approve", dependencies=auth, name=f"{catalog}_approve")
        def approve(item_id: str, req: dict = Depends(body(m.Approve)), who: str = Depends(andre)) -> dict:
            return svc.approve_item(catalog, _id(item_id, ITEM_ID), req)

        @app.post(base + "/{item_id}/retire", dependencies=auth, name=f"{catalog}_retire")
        def retire(item_id: str, req: dict = Depends(body(m.RequestOnly)), who: str = Depends(andre)) -> dict:
            return svc.retire_item(catalog, _id(item_id, ITEM_ID), req)

    for c in CATALOGS:
        catalog_routes(c)

    # ------------------------------------------------------------------ client success

    @app.post("/svc/v1/accounts", dependencies=auth, status_code=201)
    def save_account(req: dict = Depends(body(m.AccountSave)), who: str = Depends(caller("onboarding"))) -> dict:
        return svc.save_account(who, req)

    @app.get("/svc/v1/accounts", dependencies=auth)
    def accounts(who: str = Depends(dashboard)) -> list:
        return svc.accounts_view()

    @app.post("/svc/v1/accounts/{account_id}/events", dependencies=auth, status_code=201)
    def account_event(account_id: str, req: dict = Depends(body(m.AccountEvent)),
                      who: str = Depends(caller("hub"))) -> dict:
        return svc.account_event(who, _id(account_id, ACCOUNT_ID), req)

    @app.get("/svc/v1/accounts/{account_id}/health", dependencies=auth)
    def account_health(account_id: str, who: str = Depends(dashboard)) -> dict:
        return svc.account_health(_id(account_id, ACCOUNT_ID))

    @app.get("/svc/v1/renewals", dependencies=auth)
    def renewals(who: str = Depends(dashboard)) -> list:
        return svc.renewals_view()

    @app.get("/svc/v1/save-plans", dependencies=auth)
    def plans(status_: Optional[str] = Query(default=None, alias="status", pattern="^(active|closed)$"),
              who: str = Depends(dashboard)) -> list:
        return svc.plans_view(status_)

    @app.post("/svc/v1/save-plans/{plan_id}/offer", dependencies=auth)
    def plan_offer(plan_id: str, req: dict = Depends(body(m.OfferSelect)), who: str = Depends(andre)) -> dict:
        return svc.select_offer(_id(plan_id, SV_ID), req)

    @app.post("/svc/v1/save-plans/{plan_id}/steps/{step_id}/done", dependencies=auth)
    def plan_step(plan_id: str, step_id: str, req: dict = Depends(body(m.RequestOnly)),
                  who: str = Depends(dashboard)) -> dict:
        return svc.complete_step(_id(plan_id, SV_ID), _id(step_id, SV_ID), req)

    @app.post("/svc/v1/save-plans/{plan_id}/close", dependencies=auth)
    def plan_close(plan_id: str, req: dict = Depends(body(m.PlanClose)), who: str = Depends(andre)) -> dict:
        return svc.close_plan(_id(plan_id, SV_ID), req)

    @app.post("/svc/v1/nps/surveys", dependencies=auth, status_code=201)
    def survey(req: dict = Depends(body(m.SurveySend)), who: str = Depends(caller("dashboard", "scheduler"))) -> dict:
        return svc.send_survey(who, req)

    @app.post("/svc/v1/nps/responses", dependencies=auth, status_code=201)
    def nps(req: dict = Depends(body(m.NpsResponse)), who: str = Depends(caller("hub"))) -> dict:
        return svc.nps_response(who, req)

    # ------------------------------------------------------------------ alerts, outbound, jobs, audit

    @app.get("/svc/v1/alerts", dependencies=auth)
    def alerts(who: str = Depends(dashboard)) -> list:
        return svc.alerts_view()

    @app.get("/svc/v1/outbound", dependencies=auth)
    def outbound(status_: Optional[str] = Query(default=None, alias="status",
                                                pattern="^(queued|sending|sent|cancelled)$"),
                 who: str = Depends(dashboard)) -> list:
        return svc.outbound_view(status_)

    @app.post("/svc/v1/outbound/{message_id}/resolve", dependencies=auth)
    def resolve_held(message_id: str, req: dict = Depends(body(m.ResolveHeld)), who: str = Depends(andre)) -> dict:
        return svc.resolve_held(_id(message_id, SV_ID), req)

    @app.post("/svc/v1/jobs/{name}/run", dependencies=auth)
    def run_job(name: str, req: dict = Depends(body(m.RequestOnly)), who: str = Depends(caller("scheduler"))) -> dict:
        if name not in JOBS:
            raise Invalid(R("JOB_UNKNOWN"))
        return svc.run_job(name, req)

    @app.get("/svc/v1/audit/integrity", dependencies=auth)
    def integrity(who: str = Depends(caller("dashboard", "compliance_38"))) -> dict:
        return svc.audit_integrity()

    @app.get("/svc/v1/audit/events", dependencies=auth)
    def audit_events(since: int = Query(default=1, ge=1, le=10_000_000), limit: int = Query(default=200, ge=1, le=1000),
                     who: str = Depends(caller("dashboard", "compliance_38"))) -> dict:
        return svc.audit_events(since, limit)

    @app.get("/svc/v1/audit/evidence", dependencies=auth)
    def audit_evidence(limit: int = Query(default=200, ge=1, le=1000), offset: int = Query(default=0, ge=0, le=10_000_000),
                       event_type: Optional[str] = Query(default=None, pattern=r"^[a-z_]{1,64}$"),
                       who: str = Depends(caller("dashboard", "compliance_38"))) -> dict:
        """Sweep A R6-M1: the evidence view Compliance (38) and auditors use; unanchored evidence = attempted."""
        return svc.audit_evidence(limit, offset, event_type)

    return app


def _wrap(app: FastAPI):
    """The ASGI app as it is served: input limits (the voice-decision route's raised cap keyed to the service bearer
    token), then no-store on every answer."""
    token = app.state.service.settings.service_token
    return InputLimits(NoStore(app), bearer=token, raised={VOICE_DECISION_PATH: VOICE_MAX_BODY_BYTES})


def build_ports(settings: config_mod.Settings) -> Ports:
    ports = Ports.default()
    if settings.nonprod_outbox:
        from nonprod_sender import NonProdFileSender
        ports.senders["sms"] = NonProdFileSender(settings.nonprod_outbox)
    if settings.legal_url:
        ports.handoffs["legal_37"] = HttpLegal(settings.legal_url, settings.legal_token, settings.legal_caller_token)
    return ports


def build(env: Optional[dict] = None):
    """The production wiring: settings, ledger, log, body store, ports; returns (asgi, service)."""
    settings = config_mod.load(env)
    lock = settings.data_dir_lock              # the flock, taken by config.load before the key (V4b-I1)
    token = lock.claim() if lock is not None else None   # V5r-L1: claimed BEFORE the log and body store
    try:
        if settings.ledger_url and settings.ledger_token:
            ledger = HttpLedgerClient(settings.ledger_url, settings.ledger_token)
        else:
            ledger = UnconfiguredLedgerClient()
        svc = SupportService(settings, Recorder(ledger), RecordLog(settings.data_dir),
                             BodyStore(settings.data_dir, settings.hmac_key), build_ports(settings), lock_token=token)
    except BaseException:
        if lock is not None:
            lock.release_claim(token)
        raise
    svc.data_dir_lock = lock
    return _wrap(create_app(svc, settings)), svc


def main() -> None:
    import serve
    app, svc = build()
    serve.run(app, svc.settings.bind_addr, svc.settings.port)


if __name__ == "__main__":
    main()
