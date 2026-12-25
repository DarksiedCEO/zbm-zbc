"""
REST surface for the Python detection-agent layer (Decision, voice session
Sep 21 2026: plain REST/JSON between services, not gRPC — pragmatic choice
for a solo-builder team, revisit only if a specific connection proves it
needs stricter contracts).

This is what the Go orchestrator calls. It is a thin, honest wrapper: no
business logic lives here, only request/response marshaling around the
pure agent functions in agents/*.py. Fixture endpoints exist for local
dev/testing convenience only and are explicitly labeled non-live.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import hashlib
import hmac
import logging
import os
import threading

from datetime import datetime, timedelta, timezone
from typing import Callable, TypeVar

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from starlette.concurrency import run_in_threadpool

from agents import (
    abandoned_cart_coverage,
    affiliate_coupon_extension,
    broken_store_flows,
    contract_pricing_term_drift,
    coupon_claims,
    coupon_leaks,
    cross_channel_attribution,
    discount_misuse,
    failed_payments,
    platform_integration,
    refund_anomalies,
    renewal_never_triggered,
    revenue_anomalies,
    server_side_attribution,
    shipping_fee_leaks,
)
from request_limits import body_limit_for, max_number_values
import rr_recheck
import rr_report_html
from rr_report import ReportInputError
from fixtures_loader import (
    load_channel_touchpoints,
    load_contract_terms,
    load_customers,
    load_orders,
    load_platform_connections,
    load_server_side_events,
    load_subscriptions,
)
from zbm_schema import Finding, Order, Subscription
from zbm_schema.account import Account, OpenAccount, by_question
from zbm_schema.catalog import StoreCatalog
from zbm_schema.coupons import CouponLeakRules, CouponUse, code_key
from zbm_schema.limits import BASE64_PATTERN, SCAN_RESULT_B64_MAX_CHARS, SHA256_PATTERN, ClientId
from zbm_schema.revenue import (
    DEFAULT_TIMEZONE,
    TIMEZONE_MAX_CHARS,
    TIMEZONE_PATTERN,
    IsoInstant,
    RevenueAnomalyRules,
    RevenueOrder,
    resolve_timezone,
)
from zbm_schema.payments import FailedPaymentRules, OrderPaymentState
from zbm_schema.money import InexactNumberError, refuse_inexact_json_numbers
from zbm_schema.correlation import find_overlapping_entities
from store_connector.ledger import ledger_from_env
from zbm_schema.refunds import OrderRefundRecord, RefundAnomalyRules
from zbm_schema.shipping_fee import ShipFeeOrderRecord, ShippingFeeRules
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from rr_fix import models as fix_models
from rr_fix import service as fix_service
from rr_fix.errors import FixError
from rr_fix.gate import HEADER as APPROVAL_HEADER, ApprovalGate
import audit_ready
import svc_identity
from zbm_schema.tier2 import (
    ChannelTouchpoint,
    ContractTerm,
    PlatformConnectionStatus,
    ServerSideAttributionEvent,
)

# --- auth ---------------------------------------------------------------
#
# Fail-closed by design: this service refuses to start at all if no token
# is configured, rather than silently serving every endpoint unauthenticated.
# Every route except /health requires `Authorization: Bearer <token>`.
# orchestrator-go must be configured with the same shared secret
# (DETECTION_SERVICE_TOKEN env var there — see internal/client/client.go).
#
# This is a single shared-secret bearer token, not a real auth system
# (no per-caller identity, no rotation, no scoping) — adequate for a
# service-to-service call between two processes on the same private
# network, and explicitly not adequate for anything internet-facing.
# That upgrade (mTLS, or per-service signed tokens) is a real gap if this
# ever leaves a private network, and is tracked as a known limitation in
# the README rather than silently assumed away.


def _load_required_token() -> str:
    token = os.environ.get("ZBM_SERVICE_TOKEN")
    if not token:
        raise RuntimeError(
            "ZBM_SERVICE_TOKEN is not set. This service refuses to start "
            "without an auth token configured (fail closed, not open). "
            "Set ZBM_SERVICE_TOKEN to a shared secret before starting "
            "detection-py, and set the identical value as "
            "DETECTION_SERVICE_TOKEN on orchestrator-go, which calls this "
            "service."
        )
    return token


# ADR 0055: per-service identity, behind DETECTION_SERVICE_IDENTITY. Unset/off = the bearer path below, unchanged,
# and no DETECTION_SVCID_* variable is read. on = signed requests only, so the shared token is not required.
_SVCID_MODE = svc_identity.mode_from_env(os.environ)
_REQUIRED_TOKEN = _load_required_token() if _SVCID_MODE is not svc_identity.Mode.ON else None
# The bearer this process would accept if one is configured, whatever the mode: in `on` the shared token is not
# required (so _REQUIRED_TOKEN is None), but an approval token equal to a configured ZBM_SERVICE_TOKEN is still refused.
_LEGACY_BEARER = _REQUIRED_TOKEN if _REQUIRED_TOKEN is not None else (os.environ.get("ZBM_SERVICE_TOKEN") or None)


def require_auth(authorization: str | None = Header(default=None)) -> None:
    """Bearer-token auth dependency, applied to every endpoint below except
    /health. Uses hmac.compare_digest for the token comparison to avoid a
    timing side-channel that could otherwise leak the secret byte-by-byte."""
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or malformed Authorization header (expected: Bearer <token>)",
            headers={"WWW-Authenticate": "Bearer"},
        )
    supplied = authorization.removeprefix("Bearer ")
    # Port of a confirmed Sep 22 2026 finding from fulfillment-py's
    # independent review: hmac.compare_digest raises TypeError when either
    # operand contains non-ASCII characters ("comparing strings with
    # non-ASCII characters is not supported"). Unhandled, that turned an
    # attacker-reachable invalid-token request into an unauthenticated 500
    # instead of a 401 — a crash, and one that risks leaking more than
    # "invalid token" via its traceback. Same bug pattern, same fix.
    try:
        valid = hmac.compare_digest(supplied, _REQUIRED_TOKEN)
    except TypeError:
        valid = False
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )


_SVCID_VERIFIER: svc_identity.Verifier | None = None
if _SVCID_MODE is not svc_identity.Mode.OFF:
    _SVCID_VERIFIER = svc_identity.verifier_from_env(os.environ, _SVCID_MODE, _REQUIRED_TOKEN)
    require_auth = svc_identity.build_dependency(  # noqa: F811 (deliberate: every route below picks this one up)
        _SVCID_MODE, _SVCID_VERIFIER, require_auth)


app = FastAPI(
    title="ZBM Revenue Recovery — Detection Agents (1A: e-commerce)",
    description=(
        "Tier 1 detection agents over REST. NON-LIVE: this service has no "
        "connection to a real store. All data is either request-supplied "
        "or served from the fixtures/ pool for dev/testing only."
    ),
    version="0.1.0",
    # Confirmed Sep 22 2026 finding (same pattern as fulfillment-py):
    # FastAPI's auto-generated /docs, /redoc, /openapi.json were reachable
    # with NO auth, exposing the full route/schema map to anyone who found
    # the port. Disabled outright rather than gated — no interactive-docs
    # need for a private service-to-service API.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


# --- request limits (fix wave 1, Sep 24 2026) --------------------------------
#
# Finding (LOW, CONFIRMED): no body-size limit, and the body was parsed ON the
# event loop — a 33 MB body held /health for 3.2 s, and a 33 MB batch was
# accepted and run. Now (ADR 0001 "Request limits"):
#   - MAX_BATCH_ITEMS caps every request list (orders, subscriptions, events,
#     touchpoints, statuses, terms, findings): more is a 422 "too_long".
#   - Every field of every request model has a limit (zbm_schema/limits.py),
#     and each route's body limit is the worst-case JSON size of its largest
#     LEGAL batch at those limits, computed by request_limits.py, plus 25%
#     headroom (ROUTE_BODY_LIMITS below). LOW-C (fix wave 1): the old single
#     2 MiB limit was sized from a typical order, so 1,000 orders x 30 line
#     items (2.12 MiB) — a batch the API advertised — got 413. A larger body
#     is refused with 413 BEFORE any parsing: from Content-Length without
#     reading a byte of the body, and — for a chunked body with no
#     Content-Length — as soon as the running total passes it. Any path that
#     takes no body (GET /health, the fixture routes, unknown paths) gets
#     DEFAULT_BODY_BYTES.
#   - At most MAX_CONCURRENT_HEAVY requests whose body may exceed
#     HEAVY_BODY_BYTES (declared larger, or chunked with no length) run at
#     once; one more is answered 503 + Retry-After at once, before its body
#     is read. Parsing, agents and serialization hold the GIL (pydantic-core
#     keeps it for tens of ms per call), so concurrent large batches do not
#     run in parallel anyway — they only take turns delaying the event loop.
#     Measured with 16 clients sending ~28 MiB worst-case batches: cap 2 ->
#     /health max 0.43-0.52 s, p50 50-120 ms; cap 1 -> max 0.19-0.22 s, p50
#     8 ms, with the same batch throughput. Fix wave 23: on a 2-CPU box the
#     cap-1 max was 0.44-0.63 s — GIL re-acquisition at the default 5 ms
#     switch interval, not a blocked loop; serve.py now sets 1 ms (as the
#     other serve.py launchers do). Measured with it (fix wave 24, the
#     same numbers and conditions as serve.py's note: 2-CPU box, 3.13.13,
#     the live test, 5 runs each): 1 ms, no other load — p50 11-17 ms,
#     max 0.10-0.16 s; 1 ms, three busy loops — p50 6-8 ms, max
#     0.21-0.27 s; 5 ms, three busy loops — p50 11-14 ms, max 0.23-0.45 s.
#     The live test's bound stays 0.5 s. Small requests (every
#     orchestrator scan sends fixture-sized batches) are never capped.
#   - BODY_READ_TIMEOUT_S bounds how long one request may take to deliver its
#     body (408), so a slow-drip body cannot hold a request open forever.
#   - MAX_HEADER_BYTES bounds the request line + headers. The real bound is in
#     the HTTP parser (serve.py runs uvicorn's h11 parser with
#     h11_max_incomplete_event_size = MAX_HEADER_BYTES, so an oversized head
#     is refused while it is being read); the middleware re-checks it (431)
#     for any other launcher. uvicorn's default httptools parser has NO head
#     size limit (a 20 MB header was accepted), which is why serve.py exists.
#   - JSON parsing runs in the threadpool (run_in_threadpool below), and every
#     agent route handler is a plain `def`, which FastAPI runs in the
#     threadpool, so neither parsing nor agent execution runs on the event
#     loop. /health is `async def`: it is answered on the event loop itself,
#     never queued behind the threadpool.

DEFAULT_BODY_BYTES = 64 * 1024
MAX_BATCH_ITEMS = 1000
MAX_HEADER_BYTES = 16 * 1024
BODY_READ_TIMEOUT_S = 30.0
HEAVY_BODY_BYTES = 256 * 1024
MAX_CONCURRENT_HEAVY = 1
HEAVY_RETRY_AFTER_S = 1


class _BodyLimitMiddleware:
    """Pure ASGI middleware (no buffering of its own) enforcing the head size,
    the per-route body size, the heavy-request concurrency cap and the body
    read deadline on every HTTP request, before routing, auth or parsing."""

    def __init__(self, app, route_limits: dict[str, int] | None = None,
                 default_body: int = DEFAULT_BODY_BYTES, max_head: int = MAX_HEADER_BYTES,
                 read_timeout: float = BODY_READ_TIMEOUT_S, heavy_body: int = HEAVY_BODY_BYTES,
                 max_heavy: int = MAX_CONCURRENT_HEAVY):
        self.app = app
        self.route_limits = route_limits or {}
        self.default_body = default_body
        self.max_head = max_head
        self.read_timeout = read_timeout
        self.heavy_body = heavy_body
        self.max_heavy = max_heavy
        # One event loop, and the check-and-increment below has no await in
        # between, so a plain counter is exact.
        self.heavy_in_flight = 0

    @staticmethod
    async def _refuse(send, code: int, detail: str, extra_headers: dict[str, str] | None = None) -> None:
        body = JSONResponse(status_code=code, content={"detail": detail},
                            headers={"Connection": "close", **(extra_headers or {})})
        await send({"type": "http.response.start", "status": code, "headers": body.raw_headers})
        await send({"type": "http.response.body", "body": body.body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        head = len(scope.get("raw_path") or b"") + len(scope.get("query_string") or b"")
        head += sum(len(k) + len(v) + 4 for k, v in scope["headers"])
        if head > self.max_head:
            return await self._refuse(send, 431, f"request head exceeds {self.max_head} bytes")

        max_body = self.route_limits.get(scope["path"], self.default_body)
        declared = [v for k, v in scope["headers"] if k == b"content-length"]
        declared_len: int | None = None
        if declared:
            if len(declared) > 1 or not declared[0].isdigit():
                return await self._refuse(send, 400, "invalid Content-Length")
            declared_len = int(declared[0])
            if declared_len > max_body:
                return await self._refuse(send, 413, f"request body exceeds {max_body} bytes")

        chunked = any(k == b"transfer-encoding" for k, _ in scope["headers"])
        heavy = (declared_len is not None and declared_len > self.heavy_body) or (declared_len is None and chunked)
        if heavy:
            if self.heavy_in_flight >= self.max_heavy:
                return await self._refuse(
                    send, 503,
                    f"busy: {self.max_heavy} large requests already in progress; retry shortly",
                    {"Retry-After": str(HEAVY_RETRY_AFTER_S)})
            self.heavy_in_flight += 1

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.read_timeout
        received = 0
        body_done = False

        async def limited_receive():
            nonlocal received, body_done
            if body_done:
                return await receive()
            remaining = deadline - loop.time()
            try:
                if remaining <= 0:
                    raise TimeoutError
                message = await asyncio.wait_for(receive(), remaining)
            except TimeoutError:
                raise HTTPException(status_code=status.HTTP_408_REQUEST_TIMEOUT,
                                    detail=f"request body not received within {self.read_timeout:g}s",
                                    headers={"Connection": "close"}) from None
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_body:
                    # Raised inside the route, so FastAPI's HTTPException
                    # handler answers it (nothing has been sent yet).
                    raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                                        detail=f"request body exceeds {max_body} bytes",
                                        headers={"Connection": "close"})
                if not message.get("more_body", False):
                    body_done = True
            else:
                body_done = True
            return message

        try:
            return await self.app(scope, limited_receive, send)
        finally:
            if heavy:
                self.heavy_in_flight -= 1


# --- request parsing and validation errors (fix wave 1, Sep 24 2026) ------
#
# Every request body is parsed with pydantic's own JSON parser
# (`model_validate_json`) instead of FastAPI's default json.loads +
# python-mode validation, for two reasons:
#   1. Money on the wire is a JSON string (build contract section 1). In
#      JSON mode the money validator can see that a value was a JSON number
#      and reject it, exactly as orchestrator-go and the ledger do; in
#      python mode 12.345 and "12.345" are indistinguishable from a float
#      fixture value and the number was silently rounded.
#   2. json.loads accepts NaN/Infinity. FastAPI's default 422 handler then
#      echoed the NaN back and json.dumps(allow_nan=False) crashed rendering
#      the error: invalid input -> 500. Pydantic's parser rejects NaN.
# And the 422 body never echoes the rejected input (it can be huge, or not
# JSON-serializable) — only where it was and why.

_M = TypeVar("_M", bound=BaseModel)


def _clean_errors(errors) -> list[dict]:
    return [{"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": str(e.get("msg", ""))} for e in errors]


def wire_body(model: type[_M]) -> Callable:
    async def parse(request: Request) -> _M:
        # Same requirement FastAPI's default body parsing had: a JSON body.
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype != "application/json" and not (ctype.startswith("application/") and ctype.endswith("+json")):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="request body must be JSON (Content-Type: application/json)",
            )
        # Size and read deadline are enforced by _BodyLimitMiddleware while
        # this reads; parsing happens off the event loop.
        raw = await request.body()
        try:
            parsed = await run_in_threadpool(model.model_validate_json, raw)
        except ValidationError as e:
            errors = e.errors(include_url=False, include_input=False, include_context=False)
            raise RequestValidationError(
                [{**err, "loc": ("body", *err["loc"])} for err in errors]
            ) from None
        try:
            # MQ-1 (money lane r2): a JSON number a double cannot hold exactly is refused, never silently cut.
            # Checked after the model accepted the text (known JSON, no second parse) by one linear scan with O(cap)
            # memory, cap = the schema's own count of numeric leaves (MAX_SUSPECT_NUMBERS). Every failure of the
            # check, including a number Decimal cannot build (round 5, p84), is an InexactNumberError: a coded 422.
            await run_in_threadpool(refuse_inexact_json_numbers, raw, MAX_SUSPECT_NUMBERS, True)
        except InexactNumberError as e:
            raise RequestValidationError([{"type": e.code, "loc": ("body",), "msg": str(e)}]) from None
        return parsed

    return parse


async def _validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content={"detail": _clean_errors(exc.errors())})


app.add_exception_handler(RequestValidationError, _validation_error_handler)


# Every detect request names the tenant (E-3, Oct 6 2026): the ZBM client
# whose data the batch is. Every finding carries it (Finding.client_id) and
# its identity includes it. Required — there is no default here; only
# orchestrator-go's fixture path defaults it, and records that it did.
class OrdersRequest(BaseModel):
    client_id: ClientId
    orders: list[Order] = Field(max_length=MAX_BATCH_ITEMS)


class DiscountMisuseRequest(OrdersRequest):
    """``accounts`` (docs/rr/contracts/check-account.md): the check's account as the store reader opened it; the answer
    then carries it closed. Absent: the answer is findings only, as before."""
    accounts: list[OpenAccount] = Field(default_factory=list, max_length=1)


# AEGIS M3 (Oct 7 2026): the largest clock difference tolerated between the
# caller (orchestrator-go, which passes its own clock or a caller's ?as_of=)
# and this service. An as_of later than now + this is refused (422): a future
# instant would report renewals that are not due yet as missed (probe P11's
# regression, through as_of instead of the subscription). orchestrator-go
# applies the same bound to ?as_of= (cmd/orchestrator/main.go).
AS_OF_CLOCK_SKEW = timedelta(seconds=60)


class SubscriptionsRequest(BaseModel):
    client_id: ClientId
    # E-13: the scan's instant. A renewal counts as missed only if it was due
    # at or before it. Timezone required; never in the future (M3).
    as_of: AwareDatetime
    subscriptions: list[Subscription] = Field(max_length=MAX_BATCH_ITEMS)

    @field_validator("as_of")
    @classmethod
    def _as_of_not_in_the_future(cls, value: datetime) -> datetime:
        now = datetime.now(timezone.utc)
        if value > now + AS_OF_CLOCK_SKEW:
            raise ValueError(
                f"as_of is in the future ({value.isoformat()} > now {now.isoformat(timespec='seconds')} "
                f"+ {int(AS_OF_CLOCK_SKEW.total_seconds())} s clock-skew tolerance): a renewal not yet due "
                f"would be reported as missed"
            )
        return value


class RefundAnomaliesRequest(BaseModel):
    """docs/rr/refund-anomalies.md: a store snapshot's ``refunds`` records (the whole read: the rates need every
    order) and the rule thresholds (defaults when absent). Two different records under one order id are refused."""
    client_id: ClientId
    refunds: list[OrderRefundRecord] = Field(max_length=MAX_BATCH_ITEMS)
    rules: RefundAnomalyRules = RefundAnomalyRules()

    @field_validator("refunds")
    @classmethod
    def _one_record_per_order(cls, value: list[OrderRefundRecord]) -> list[OrderRefundRecord]:
        seen: dict[str, OrderRefundRecord] = {}
        for i, r in enumerate(value):
            prior = seen.setdefault(r.order_id, r)
            if prior != r:
                raise ValueError(f"refunds[{i}]: a different record for an order_id already given")
        return value


class CouponLeaksRequest(BaseModel):
    """docs/rr/coupon-leaks.md: a store snapshot's ``coupon_uses`` records, the snapshot's taken_at as ``as_of`` (the
    last day of every code's history), and the rule thresholds (defaults when absent)."""
    client_id: ClientId
    as_of: AwareDatetime
    coupon_uses: list[CouponUse] = Field(max_length=MAX_BATCH_ITEMS)
    rules: CouponLeakRules = CouponLeakRules()

    @field_validator("as_of")
    @classmethod
    def _as_of_not_in_the_future(cls, value: datetime) -> datetime:
        now = datetime.now(timezone.utc)
        if value > now + AS_OF_CLOCK_SKEW:
            raise ValueError(
                f"as_of is in the future ({value.isoformat()} > now {now.isoformat(timespec='seconds')} "
                f"+ {int(AS_OF_CLOCK_SKEW.total_seconds())} s clock-skew tolerance): days not yet over would be "
                f"counted as a code's quiet history"
            )
        return value


class FailedPaymentsRequest(BaseModel):
    """docs/rr/failed-payments.md: a store snapshot's ``payments`` records, the snapshot's taken_at as ``as_of`` (the
    payment states are as of the read), and the rule thresholds (defaults when absent)."""
    client_id: ClientId
    as_of: AwareDatetime
    payments: list[OrderPaymentState] = Field(max_length=MAX_BATCH_ITEMS)
    rules: FailedPaymentRules = FailedPaymentRules()
    accounts: list[OpenAccount] = Field(default_factory=list, max_length=1)

    @field_validator("as_of")
    @classmethod
    def _as_of_not_in_the_future(cls, value: datetime) -> datetime:
        now = datetime.now(timezone.utc)
        if value > now + AS_OF_CLOCK_SKEW:
            raise ValueError(
                f"as_of is in the future ({value.isoformat()} > now {now.isoformat(timespec='seconds')} "
                f"+ {int(AS_OF_CLOCK_SKEW.total_seconds())} s clock-skew tolerance): an order not yet old enough "
                f"would be reported as a failed payment"
            )
        return value


# docs/rr/revenue-anomalies.md: the read may span at most this long (a store read's lookback is at most 365 days).
REVENUE_MAX_SPAN = timedelta(days=366)
# Gremlin year1_500: no instant of the request may be earlier than this (the agent refuses it too).
REVENUE_EARLIEST_INSTANT = revenue_anomalies.EARLIEST_INSTANT


class RevenueAnomaliesRequest(BaseModel):
    """docs/rr/revenue-anomalies.md: a store snapshot's ``revenue_orders``, the snapshot's taken_at as ``as_of``, its
    ``coverage.revenue.complete_from`` (from when every order was read) and ``store_timezone``, and the thresholds
    (defaults when absent). Unknown keys are refused (gremlin misspelled_tz_key: a misspelled ``store_timezone`` was
    dropped and the days judged in UTC)."""
    model_config = ConfigDict(extra="forbid")

    client_id: ClientId
    as_of: IsoInstant
    revenue_orders: list[RevenueOrder] = Field(max_length=MAX_BATCH_ITEMS)
    complete_from: IsoInstant
    store_timezone: str = Field(default=DEFAULT_TIMEZONE, min_length=1, max_length=TIMEZONE_MAX_CHARS,
                                pattern=TIMEZONE_PATTERN)
    rules: RevenueAnomalyRules = RevenueAnomalyRules()

    @field_validator("as_of")
    @classmethod
    def _as_of_not_in_the_future(cls, value: datetime) -> datetime:
        now = datetime.now(timezone.utc)
        if value > now + AS_OF_CLOCK_SKEW:
            raise ValueError(
                f"as_of is in the future ({value.isoformat()} > now {now.isoformat(timespec='seconds')} "
                f"+ {int(AS_OF_CLOCK_SKEW.total_seconds())} s clock-skew tolerance): a day not yet over would be "
                f"judged as complete"
            )
        return value

    @field_validator("store_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        if resolve_timezone(value) is None:
            raise ValueError("store_timezone is not an IANA time zone this service can resolve")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "RevenueAnomaliesRequest":
        if self.complete_from < REVENUE_EARLIEST_INSTANT:
            raise ValueError(f"complete_from is before {REVENUE_EARLIEST_INSTANT.isoformat()}")
        if self.complete_from > self.as_of:
            raise ValueError("complete_from is after as_of")
        if self.as_of - self.complete_from > REVENUE_MAX_SPAN:
            raise ValueError(f"the read spans more than {REVENUE_MAX_SPAN.days} days")
        seen: dict[str, RevenueOrder] = {}
        for o in self.revenue_orders:
            if seen.setdefault(o.order_id, o) != o:
                raise ValueError(f"two different revenue_orders share order_id {o.order_id}")
        return self


class ShippingFeeLeaksRequest(BaseModel):
    """docs/rr/shipping-and-fee-leaks.md: a store snapshot's ``shipping_fee`` records (the whole read: the threshold
    rule's pattern needs every order) and the client's rules (the snapshot's ``shipping_fee_rules``; absent, no rule is
    configured and nothing is found). Two different records under one order id are refused."""
    client_id: ClientId
    shipping_fee: list[ShipFeeOrderRecord] = Field(max_length=MAX_BATCH_ITEMS)
    rules: ShippingFeeRules = ShippingFeeRules()

    @field_validator("shipping_fee")
    @classmethod
    def _one_record_per_order(cls, value: list[ShipFeeOrderRecord]) -> list[ShipFeeOrderRecord]:
        seen: dict[str, ShipFeeOrderRecord] = {}
        for i, r in enumerate(value):
            if seen.setdefault(r.order_id, r) != r:
                raise ValueError(f"shipping_fee[{i}]: a different record for an order_id already given")
        return value


class ServerSideEventsRequest(BaseModel):
    client_id: ClientId
    events: list[ServerSideAttributionEvent] = Field(max_length=MAX_BATCH_ITEMS)


class ChannelTouchpointsRequest(BaseModel):
    client_id: ClientId
    touchpoints: list[ChannelTouchpoint] = Field(max_length=MAX_BATCH_ITEMS)


class PlatformConnectionsRequest(BaseModel):
    client_id: ClientId
    statuses: list[PlatformConnectionStatus] = Field(max_length=MAX_BATCH_ITEMS)


class ContractTermsRequest(BaseModel):
    client_id: ClientId
    terms: list[ContractTerm] = Field(max_length=MAX_BATCH_ITEMS)


class FindingsRequest(BaseModel):
    findings: list[Finding] = Field(max_length=MAX_BATCH_ITEMS)


class FindingsResponse(BaseModel):
    findings: list[Finding]


class AccountedResponse(FindingsResponse):
    accounts: list[Account]


# Lane A (docs/rr/broken-store-flows.md): one store's whole catalog in one request, because a navigation link is
# checked against the full product and collection lists. Not batched.
class BrokenStoreFlowsRequest(BaseModel):
    client_id: ClientId
    catalog: StoreCatalog
    accounts: list[OpenAccount] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def _links_match_their_kind(self):
        """AEGIS Gremlin ec2abca R3: a PRODUCT link whose target is a collection (or the reverse) is a shape the
        connector never produces; the agent could only skip it without a word, so the route refuses it (422)."""
        if any(item.target_kind_mismatch for item in self.catalog.menu_items):
            raise ValueError("a PRODUCT or COLLECTION menu item's target is of the other kind")
        return self


# ADR 0020: a store sync or snapshot read names only the tenant.
class StoreRequest(BaseModel):
    client_id: ClientId


# The client's report (docs/rr/wiring-lane-reportdoc.md): the stored bytes of one scan result, and what they must be.
class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: ClientId
    result_b64: str = Field(min_length=4, max_length=SCAN_RESULT_B64_MAX_CHARS, pattern=BASE64_PATTERN)
    result_sha256: str = Field(min_length=64, max_length=64, pattern=SHA256_PATTERN)


# Every route that takes a body, and its request model. The body limit of
# each is computed from the model (request_limits.body_limit_for); a route
# missing here would get DEFAULT_BODY_BYTES (64 KiB).
ROUTE_REQUEST_MODELS: dict[str, type[BaseModel]] = {
    "/agents/affiliate-coupon-extension/detect": OrdersRequest,
    "/agents/discount-misuse/detect": DiscountMisuseRequest,
    "/agents/abandoned-cart-coverage/detect": OrdersRequest,
    "/agents/renewal-never-triggered/detect": SubscriptionsRequest,
    "/agents/refund-anomalies/detect": RefundAnomaliesRequest,
    "/agents/coupon-leaks/detect": CouponLeaksRequest,
    "/agents/revenue-anomalies/detect": RevenueAnomaliesRequest,
    "/agents/shipping-fee-leaks/detect": ShippingFeeLeaksRequest,
    "/agents/failed-payments/detect": FailedPaymentsRequest,
    "/agents/server-side-attribution/detect": ServerSideEventsRequest,
    "/agents/cross-channel-attribution/detect": ChannelTouchpointsRequest,
    "/agents/platform-integration/detect": PlatformConnectionsRequest,
    "/agents/contract-pricing-term-drift/detect": ContractTermsRequest,
    "/agents/broken-store-flows/detect": BrokenStoreFlowsRequest,
    "/correlation/overlaps": FindingsRequest,
    "/revenue-recovery/recheck": rr_recheck.RecheckRequest,
    "/revenue-recovery/report": ReportRequest,
}
# Body routes deliberately NOT in the table: they take only {"client_id"} (ADR 0020 /stores routes), so the
# 64 KiB DEFAULT_BODY_BYTES is their limit (tests/test_body_limits.py checks the two sets cover every POST route).
# Lane B (docs/rr/wiring-lane-b.md): the fixer routes take ids, hashes and operator references only (the plan route
# reads the catalog from the held snapshot), so the 64 KiB default is their limit too.
FIX_PLAN_ROUTES = frozenset({"/revenue-recovery/fix-plans", "/revenue-recovery/fix-plans/approve",
                             "/revenue-recovery/fix-plans/applied", "/revenue-recovery/fix-plans/undo"})
SMALL_BODY_ROUTES = frozenset({"/stores/sync", "/stores/snapshot", "/stores/measure"}) | FIX_PLAN_ROUTES
ROUTE_BODY_LIMITS: dict[str, int] = {path: body_limit_for(model) for path, model in ROUTE_REQUEST_MODELS.items()}
MAX_BODY_BYTES = max(ROUTE_BODY_LIMITS.values())  # the largest limit of any route
# MQ-1 bound (money lane round 5): the most JSON numbers with a fraction or exponent a legal body of any route holds,
# from the schema's own list limits: every float and lax datetime field accepts one, ExactInt and ExactBool refuse it
# (round 6). A body with more suspect numbers than this is refused with a coded 422 before any is checked.
MAX_SUSPECT_NUMBERS = max(max_number_values(m) for m in ROUTE_REQUEST_MODELS.values())

app.add_middleware(_BodyLimitMiddleware, route_limits=ROUTE_BODY_LIMITS)


@app.get("/health")
async def health() -> dict:
    # async (LOW-C, fix wave 1): answered on the event loop, not queued in
    # the threadpool behind parsing and agent work.
    return {"status": "ok", "service": "detection-py", "data_source": "non-live"}


# --- fixture endpoints (dev/test only, explicitly labeled) -----------------

@app.get("/fixtures/orders", dependencies=[Depends(require_auth)])
def fixtures_orders() -> list[Order]:
    return load_orders()


@app.get("/fixtures/customers", dependencies=[Depends(require_auth)])
def fixtures_customers():
    return load_customers()


@app.get("/fixtures/subscriptions", dependencies=[Depends(require_auth)])
def fixtures_subscriptions() -> list[Subscription]:
    return load_subscriptions()


@app.get("/fixtures/tier2/server-side-events", dependencies=[Depends(require_auth)])
def fixtures_server_side_events() -> list[ServerSideAttributionEvent]:
    return load_server_side_events()


@app.get("/fixtures/tier2/channel-touchpoints", dependencies=[Depends(require_auth)])
def fixtures_channel_touchpoints() -> list[ChannelTouchpoint]:
    return load_channel_touchpoints()


@app.get("/fixtures/tier2/platform-connections", dependencies=[Depends(require_auth)])
def fixtures_platform_connections() -> list[PlatformConnectionStatus]:
    return load_platform_connections()


@app.get("/fixtures/tier2/contract-terms", dependencies=[Depends(require_auth)])
def fixtures_contract_terms() -> list[ContractTerm]:
    return load_contract_terms()


# --- agent endpoints ---------------------------------------------------------
#
# N6 (AEGIS round 2, Sep 24 2026): a pydantic ValidationError raised INSIDE
# an agent (a computed value that failed its own model, e.g. a 0.00
# LabeledValue) used to escape as an unhandled exception -> HTTP 500, and
# failed the whole batch with no hint of which item caused it. The agents
# no longer do that for any valid input (ADR 0001 "Zero-value findings";
# tests/test_zero_value_no_500.py fuzzes all eight). As defense in depth,
# every agent now runs through _run_agent:
#   - each item (each order/subscription/event/status/term; for cross-channel,
#     each order's group of touchpoints, since that agent reasons per order)
#     is run through the agent on its own;
#   - a ValueError from the agent for an item (pydantic's ValidationError and
#     zbm_schema's MoneyRangeError are both ValueErrors) is recorded against
#     that item, and the other items still run so every failing item is named;
#   - if any item failed, the response is 422 with one detail entry per
#     failed item ({"type": "agent_value_error", "loc": ["body", <field>,
#     <index>], "msg": ...}) and NO findings. Deliberately not a partial 200:
#     the orchestrator writes every returned finding to the evidence ledger,
#     and a silently shortened list would be recorded as a complete scan.
# Any other exception is a bug. It used to surface as a 500 (gremlin flat_store_500: a decimal.InvalidOperation from
# revenue-anomalies-v1). It now fails closed: 503 with one detail entry per item of the failed group
# ({"type": "agent_internal_error", ...}, a fixed message naming only the exception class) and NO findings, for the
# same reason as the 422; the exception class and field are logged, never the input.

_T = TypeVar("_T")
_LOG = logging.getLogger("detection.api")

# LOW-C (fix wave 1): the response JSON is built HERE, in the route's
# threadpool thread. Returning a model made FastAPI validate it in the
# threadpool but serialize it on the event loop — for 1,000 findings that
# held /health. The findings are already validated Finding objects.
_FINDINGS_RESPONSE = TypeAdapter(FindingsResponse)
_OVERLAPS = TypeAdapter(dict[str, list[Finding]])


def _findings_json(findings: list[Finding]) -> Response:
    return Response(_FINDINGS_RESPONSE.dump_json(FindingsResponse(findings=findings)), media_type="application/json")


_ACCOUNTED_RESPONSE = TypeAdapter(AccountedResponse)


def _accounted_json(findings: list[Finding], opened: list[OpenAccount],
                    close: Callable[[list[Finding]], list[Account]],
                    keep: Callable[[list[Finding]], list[Finding]] = list) -> Response:
    """The findings with the check's accounts closed; without accounts in the request, the findings alone. Accounts
    that are not this check's, or that do not fit what it was sent, are refused with no findings. ``keep``: the check's cap on its list (only with
    accounts, which tell the true total)."""
    if not opened:
        return _findings_json(findings)
    try:
        body = AccountedResponse(findings=keep(findings), accounts=close(findings))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=[{
            "type": "account_mismatch", "loc": ["body", "accounts"],
            "msg": "the accounts do not fit the records they were sent with"}]) from None
    return Response(_ACCOUNTED_RESPONSE.dump_json(body), media_type="application/json")


def _item_label(item: object) -> str:
    for attr in ("order_id", "subscription_id", "term_id"):
        value = getattr(item, attr, None)
        if isinstance(value, str):
            return f"{attr}={value[:64]}"
    return type(item).__name__


def _agent_error_message(item: object, err: ValueError) -> str:
    if isinstance(err, ValidationError):
        parts = [f"{'.'.join(map(str, e['loc'])) or '(model)'}: {e['msg']}"
                 for e in err.errors(include_url=False, include_input=False, include_context=False)]
        reason = f"{err.title}: " + "; ".join(parts)
    else:
        reason = str(err)
    return f"agent could not produce a valid finding for {_item_label(item)} ({reason[:300]})"


def _run_agent(detect: Callable[[list[_T]], list[Finding]], items: list[_T], field: str,
               group_by: Callable[[_T], str] | None = None) -> list[Finding]:
    if group_by is None:
        groups = [([i], [item]) for i, item in enumerate(items)]
    else:
        by_key: dict[str, tuple[list[int], list[_T]]] = {}
        for i, item in enumerate(items):
            idx, members = by_key.setdefault(group_by(item), ([], []))
            idx.append(i)
            members.append(item)
        groups = list(by_key.values())

    findings: list[Finding] = []
    errors: list[dict] = []
    internal: list[dict] = []
    # E-10 / probe P8: the same input row sent twice used to produce the same
    # finding twice. One finding per finding_id: an exact repeat (the same
    # leak found again; detected_at aside) is dropped; two DIFFERENT findings
    # under one id mean two different input rows share an identifier, which
    # is refused rather than one of them silently winning.
    seen: dict[str, tuple[int, dict]] = {}
    for indexes, members in groups:
        try:
            produced = detect(members)
        except ValueError as err:
            msg = _agent_error_message(members[0], err)
            errors.extend({"type": "agent_value_error", "loc": ["body", field, i], "msg": msg} for i in indexes)
            continue
        except Exception as err:  # noqa: BLE001 - fail closed: an agent bug is a closed 503, never a 500
            kind = type(err).__name__
            _LOG.error("agent raised %s on %s; answered 503 agent_internal_error", kind, field)
            msg = f"the check failed inside on {_item_label(members[0])} ({kind}); no findings were returned"
            internal.extend({"type": "agent_internal_error", "loc": ["body", field, i], "msg": msg} for i in indexes)
            continue
        for f in produced:
            content = f.model_dump(mode="json", exclude={"detected_at"})
            prior = seen.get(f.finding_id)
            if prior is None:
                seen[f.finding_id] = (indexes[0], content)
                findings.append(f)
            elif prior[1] != content:
                errors.append({
                    "type": "duplicate_entity", "loc": ["body", field, indexes[0]],
                    "msg": (f"{_item_label(members[0])} produces a different finding for the same entity "
                            f"as item {prior[0]} ({f.entity_type.value} {f.entity_id[:64]}): two different "
                            f"input rows share one identifier"),
                })
    if internal:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=internal + errors)
    if errors:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=errors)
    return findings


@app.post("/agents/affiliate-coupon-extension/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_affiliate_coupon_extension(req: OrdersRequest = Depends(wire_body(OrdersRequest))) -> Response:
    return _findings_json(_run_agent(functools.partial(affiliate_coupon_extension.detect, client_id=req.client_id), req.orders, "orders"))


@app.post("/agents/discount-misuse/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_discount_misuse(req: DiscountMisuseRequest = Depends(wire_body(DiscountMisuseRequest))) -> Response:
    detect = functools.partial(discount_misuse.detect, client_id=req.client_id, audited=bool(req.accounts))
    found = _run_agent(detect, req.orders, "orders")
    return _accounted_json(found, req.accounts, lambda fs: [discount_misuse.close_account(
        by_question(req.accounts, discount_misuse.AGENT_ID)["stacked_codes"], req.orders, fs)])


@app.post("/agents/abandoned-cart-coverage/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_abandoned_cart_coverage(req: OrdersRequest = Depends(wire_body(OrdersRequest))) -> Response:
    return _findings_json(_run_agent(functools.partial(abandoned_cart_coverage.detect, client_id=req.client_id), req.orders, "orders"))


@app.post("/agents/renewal-never-triggered/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_renewal_never_triggered(req: SubscriptionsRequest = Depends(wire_body(SubscriptionsRequest))) -> Response:
    return _findings_json(_run_agent(
        functools.partial(renewal_never_triggered.detect, client_id=req.client_id, as_of=req.as_of),
        req.subscriptions, "subscriptions"))


@app.post("/agents/refund-anomalies/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_refund_anomalies(req: RefundAnomaliesRequest = Depends(wire_body(RefundAnomaliesRequest))) -> Response:
    """docs/rr/refund-anomalies.md: refunds out of line with the store's own records. One batch: the rates are over
    every record, so the whole list is one item to the agent runner (an error names every index)."""
    detect = functools.partial(refund_anomalies.detect, client_id=req.client_id, rules=req.rules)
    return _findings_json(_run_agent(detect, req.refunds, "refunds", group_by=lambda _r: "store"))
# docs/rr/coupon-leaks.md section 6: coupon figures are reported only through the claim book, which caps each one by
# the claims already on the evidence ledger (C8). One book per process (its cache of the ledger only grows); built on
# first use from DETECTION_LEDGER_URL / DETECTION_LEDGER_TOKEN_FILE. No ledger configured: every request with a
# finding is refused (503 COUPON_LEDGER_UNREADABLE), never answered with an uncapped figure.
_COUPON_BOOK: coupon_claims.ClaimBook | None = None
_COUPON_BOOK_LOCK = threading.Lock()
# Under the 10 s orchestrator-go gives one call (detectioncall upstreamCallTimeout), so a slow ledger is answered with
# the coded 503 while the caller is still there.
COUPON_BOOK_DEADLINE_S = 8.0
COUPON_REFUSAL_MESSAGE = ("Coupon findings are not reported: the evidence ledger's earlier claims could not be read "
                          "or this claim could not be recorded, and a figure is never reported uncapped.")


def coupon_claim_book() -> coupon_claims.ClaimBook:
    global _COUPON_BOOK
    with _COUPON_BOOK_LOCK:
        if _COUPON_BOOK is None:
            _COUPON_BOOK = coupon_claims.ClaimBook(ledger_from_env(os.environ), deadline_s=COUPON_BOOK_DEADLINE_S)
        return _COUPON_BOOK


@app.post("/agents/coupon-leaks/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_coupon_leaks(req: CouponLeaksRequest = Depends(wire_body(CouponLeaksRequest))) -> Response:
    """docs/rr/coupon-leaks.md: discount codes redeemed far above their own earlier rate, from a snapshot's
    ``coupon_uses`` records. One finding per code per surge episode. Records are grouped per code (simple case
    variants merged), so a refused group names its own rows; every code key of the request is passed along so two
    codes never share an entity id (LL11-F2). Each priced finding is recorded on the evidence ledger as a claim and
    its figure capped by earlier claims (agents/coupon_claims.py); the ledger unreadable or a claim not recorded:
    503 with a reason code and no findings at all (fail closed)."""
    keys = frozenset(code_key(u.code) for u in req.coupon_uses)
    ask = {"as_of": req.as_of, "rules": req.rules, "request_keys": keys}

    def check(uses: list[CouponUse]) -> list[Finding]:
        coupon_leaks.episodes(uses, **ask)
        return []

    # First every code's records are checked, so a refused code names its own rows and nothing has been claimed yet.
    # Then the whole request makes one claim-book call, with one deadline.
    _run_agent(check, req.coupon_uses, "coupon_uses", group_by=lambda u: code_key(u.code))
    refused: list[coupon_claims.ClaimsUnavailable] = []

    def report(uses: list[CouponUse]) -> list[Finding]:
        try:
            return coupon_claim_book().report(uses, client_id=req.client_id, **ask)
        except coupon_claims.ClaimsUnavailable as e:
            refused.append(e)
            return []

    findings = _run_agent(report, req.coupon_uses, "coupon_uses", group_by=lambda _u: "request")
    if refused:
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            content={"detail": {"reason": refused[0].code, "message": COUPON_REFUSAL_MESSAGE}})
    order = {code: n for n, code in enumerate(dict.fromkeys(code_key(u.code) for u in req.coupon_uses))}
    entity_order = {eid: order[key] for key, eid in coupon_leaks.entity_ids_for(keys - {""}).items()}
    return _findings_json(sorted(findings, key=lambda f: entity_order[f.entity_id]))


@app.post("/agents/revenue-anomalies/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_revenue_anomalies(req: RevenueAnomaliesRequest = Depends(wire_body(RevenueAnomaliesRequest))) -> Response:
    """docs/rr/revenue-anomalies.md: anomalous store days, from a snapshot's ``revenue_orders`` records. One group:
    the rules compare the store's days with each other, never one order with itself."""
    detect = functools.partial(revenue_anomalies.detect, client_id=req.client_id, as_of=req.as_of,
                               complete_from=req.complete_from, store_timezone=req.store_timezone, rules=req.rules)
    return _findings_json(_run_agent(detect, req.revenue_orders, "revenue_orders", group_by=lambda _o: "store"))


@app.post("/agents/shipping-fee-leaks/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_shipping_fee_leaks(
        req: ShippingFeeLeaksRequest = Depends(wire_body(ShippingFeeLeaksRequest))) -> Response:
    """docs/rr/shipping-and-fee-leaks.md: shipping charged below the client's floors, a gamed free-shipping threshold,
    foreign-currency orders converted below the reference rate. Read-only, no side effect. One batch: the threshold
    rule counts a pattern over every record, so the whole list is one item to the agent runner."""
    detect = functools.partial(shipping_fee_leaks.detect, client_id=req.client_id, rules=req.rules)
    return _findings_json(_run_agent(detect, req.shipping_fee, "shipping_fee", group_by=lambda _r: "store"))


@app.post("/agents/failed-payments/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_failed_payments(req: FailedPaymentsRequest = Depends(wire_body(FailedPaymentsRequest))) -> Response:
    """docs/rr/failed-payments.md: orders whose payment never completed, from a snapshot's ``payments`` records."""
    detect = functools.partial(failed_payments.detect, client_id=req.client_id, as_of=req.as_of, rules=req.rules)
    # AEGIS r2: purchase intents span records, so the agent sees the whole batch at once (one group), after an
    # exact repeat of a row is dropped and two different rows under one order id are refused (as for every agent).
    payments = _unique_rows(req.payments, "payments", key=lambda p: p.order_id)
    found = _run_agent(detect, payments, "payments", group_by=lambda _p: "batch")
    return _accounted_json(found, req.accounts, lambda fs: [failed_payments.close_account(
        by_question(req.accounts, failed_payments.AGENT_ID)["unpaid_orders"], payments, fs, as_of=req.as_of,
        rules=req.rules)])


def _unique_rows(items: list[_T], field: str, *, key: Callable[[_T], str]) -> list[_T]:
    """The rows with exact repeats dropped (first copy kept); 422 ``duplicate_entity`` when two DIFFERENT rows share
    one identifier (E-10 / probe P8, the rule ``_run_agent`` applies per finding, applied per row for a batch agent)."""
    first: dict[str, tuple[int, _T]] = {}
    out: list[_T] = []
    errors: list[dict] = []
    for i, item in enumerate(items):
        k = key(item)
        prior = first.get(k)
        if prior is None:
            first[k] = (i, item)
            out.append(item)
        elif prior[1] != item:
            errors.append({"type": "duplicate_entity", "loc": ["body", field, i],
                           "msg": (f"{_item_label(item)} differs from item {prior[0]} under the same identifier "
                                   f"({k[:64]}): two different input rows share one identifier")})
    if errors:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=errors)
    return out


@app.post("/agents/server-side-attribution/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_server_side_attribution(req: ServerSideEventsRequest = Depends(wire_body(ServerSideEventsRequest))) -> Response:
    return _findings_json(_run_agent(functools.partial(server_side_attribution.detect, client_id=req.client_id), req.events, "events"))


@app.post("/agents/cross-channel-attribution/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_cross_channel_attribution(req: ChannelTouchpointsRequest = Depends(wire_body(ChannelTouchpointsRequest))) -> Response:
    # This agent reasons over all touchpoints of one order together, so an
    # order's touchpoints are one item.
    return _findings_json(_run_agent(
        functools.partial(cross_channel_attribution.detect, client_id=req.client_id),
        req.touchpoints, "touchpoints", group_by=lambda t: t.order_id))


@app.post("/agents/platform-integration/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_platform_integration(req: PlatformConnectionsRequest = Depends(wire_body(PlatformConnectionsRequest))) -> Response:
    return _findings_json(_run_agent(functools.partial(platform_integration.detect, client_id=req.client_id), req.statuses, "statuses"))


@app.post("/agents/contract-pricing-term-drift/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_contract_pricing_term_drift(req: ContractTermsRequest = Depends(wire_body(ContractTermsRequest))) -> Response:
    return _findings_json(_run_agent(functools.partial(contract_pricing_term_drift.detect, client_id=req.client_id), req.terms, "terms"))


@app.post("/agents/broken-store-flows/detect", response_model=FindingsResponse, dependencies=[Depends(require_auth)])
def detect_broken_store_flows(req: BrokenStoreFlowsRequest = Depends(wire_body(BrokenStoreFlowsRequest))) -> Response:
    found = _run_agent(functools.partial(broken_store_flows.detect, client_id=req.client_id), [req.catalog], "catalog",
                       group_by=lambda _c: "catalog")
    return _accounted_json(found, req.accounts,
                           lambda fs: broken_store_flows.close_accounts(req.catalog, fs, req.accounts),
                           keep=broken_store_flows.listed)


# --- correlation (Decision 3 / Failure Mode #2 safeguard) -------------------

@app.post("/correlation/overlaps", dependencies=[Depends(require_auth)])
def correlation_overlaps(req: FindingsRequest = Depends(wire_body(FindingsRequest))) -> Response:
    return Response(_OVERLAPS.dump_json(find_overlapping_entities(req.findings)), media_type="application/json")


# --- store connections (ADR 0020) -------------------------------------------
#
# The only routes that can lead to an outbound call, and only /stores/sync and /stores/measure can: status and snapshot
# never leave the process. With no RR_STORE_CONNECTIONS_FILE every client is NOT_CONNECTED. Errors carry a closed reason code and a
# fixed message (store_connector/reasons.py), never upstream text.

STORE = StoreService.from_env(os.environ)


def _store_error(e: StoreError) -> JSONResponse:
    return JSONResponse(status_code=e.http_status, content={"detail": e.detail()})


@app.get("/stores/{client_id}/status", dependencies=[Depends(require_auth)])
def store_status(client_id: str) -> Response:
    try:
        TypeAdapter(ClientId).validate_python(client_id)
    except ValidationError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid client_id") from None
    return JSONResponse(STORE.status(client_id))


def _scan_can_ask(later_s: float) -> bool:
    """Whether the orchestrator will still be let in this many seconds from now (a key can run out while we run)."""
    if _SVCID_VERIFIER is None:
        return True
    return audit_ready.scan_can_ask(_SVCID_MODE, _SVCID_VERIFIER.keyring, _SVCID_VERIFIER.clock() + later_s)


@app.post("/stores/sync", dependencies=[Depends(require_auth)])
def store_sync(request: Request, req: StoreRequest = Depends(wire_body(StoreRequest))) -> Response:
    paid = getattr(request.state, "svc_caller", None) == "audit_desk"        # its reads are for a report that is sold
    try:
        return JSONResponse(STORE.sync(req.client_id, **(
            {"for_audit": True, "scan_ready": _scan_can_ask(0)} if paid else {})))
    except StoreError as e:
        return _store_error(e)


@app.post("/stores/measure", dependencies=[Depends(require_auth)])
def store_measure(req: StoreRequest = Depends(wire_body(StoreRequest))) -> Response:
    """How many orders a read would have to take, before anybody pays (docs/rr/contracts/store-read.md). Always 200: a
    store that cannot be asked is ``readable: unknown`` with the reason, and that is never a yes."""
    return JSONResponse(STORE.measure(req.client_id, scan_ready=_scan_can_ask(audit_ready.SALE_TAKES_S)))


@app.post("/stores/snapshot", dependencies=[Depends(require_auth)])
def store_snapshot(req: StoreRequest = Depends(wire_body(StoreRequest))) -> Response:
    try:
        return Response(STORE.snapshot(req.client_id), media_type="application/json")
    except StoreError as e:
        return _store_error(e)


# --- Revenue Recovery re-check (Lane C, Dec 8 2026; docs/rr/wiring-lane-c.md) ----------------------------------------
#
# After a person applied a recorded dry-run fix (ADR 0020: ZBM never writes to a store), re-detect the finding's leak
# on a later snapshot: fixed / not_fixed / recurred / inconclusive, with recovered dollars per evidence class (never
# summed). Idempotent on (finding_id, fix_id, snapshot_id): a replay answers the stored result with
# ``Idempotent-Replay: true``. Record-first on the evidence ledger, department rr_recheck, which is the system of
# record: the service reads its rr_recheck entries back before each re-check (guards, history and replays survive a
# restart). With no ledger configured, or one that cannot be read, every re-check is 503 (fail closed).
# A snapshot with a catalog is re-checked only when it is the snapshot the store connector holds for the client, with
# the same content (rr_recheck.bind_to_held): a caller-supplied catalog is never trusted on its word.

class _HeldSnapshots:
    """The store connector's held snapshot, read through whatever STORE is current (no store call; ``snapshot`` makes
    Compliance's activation check). Lane B's fixer plans from it; the re-check binds a catalog snapshot to it
    (rr_recheck.bind_to_held) and confirms it is still held around its ledger write (``held_id``)."""

    def snapshot(self, client_id: str) -> bytes:
        """The held snapshot body ``POST /stores/snapshot`` would serve for ``client_id`` (after Compliance's
        activation check: one outbound GET when Compliance is configured, ADR 0024)."""
        return STORE.snapshot(client_id)

    def held_id(self, client_id: str) -> str | None:
        """The held snapshot's id only (process memory and the connections file; no outbound call)."""
        return STORE.held_snapshot_id(client_id)

    def configured(self) -> bool:
        """Whether the store connector has a connections file configured."""
        return STORE.configured


RECHECK = rr_recheck.RecheckService(ledger=ledger_from_env(os.environ, department=rr_recheck.DEPARTMENT))


@app.post("/revenue-recovery/recheck", dependencies=[Depends(require_auth)])
def revenue_recovery_recheck(req: rr_recheck.RecheckRequest = Depends(wire_body(rr_recheck.RecheckRequest))
                             ) -> Response:
    """Re-check one finding after its applied fix, on one later snapshot (rr_recheck module docstring)."""
    try:
        result, replayed = RECHECK.run(req, held=_HeldSnapshots())
    except rr_recheck.RecheckError as e:
        return JSONResponse(status_code=e.http_status, content={"detail": e.detail()})
    return JSONResponse(result, headers={"Idempotent-Replay": "true" if replayed else "false"})


# --- the client's report (docs/rr/wiring-lane-reportdoc.md) ----------------------------------------------------------
#
# One stored scan result in, the client's HTML report out. It reads nothing else, stores nothing and calls nothing.
# The same bytes in give the same bytes out for one X-Report-Version. A refusal is final for these bytes.

def _report_refused(reason: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        content={"detail": {"reason": reason, "message": message}})


@app.post("/revenue-recovery/report", dependencies=[Depends(require_auth)])
def revenue_recovery_report(req: ReportRequest = Depends(wire_body(ReportRequest))) -> Response:
    try:
        raw = base64.b64decode(req.result_b64, validate=True)
    except ValueError:
        return _report_refused("RESULT_NOT_READABLE", "the result is not base64")
    if hashlib.sha256(raw).hexdigest() != req.result_sha256:
        return _report_refused("RESULT_HASH_MISMATCH", "the result is not the one its SHA-256 names")
    try:
        page, complete = rr_report_html.html_from_bytes(raw, client_id=req.client_id), rr_report_html.complete(raw)
    except ReportInputError:           # its text can quote the input, so it is not passed on
        return _report_refused("REPORT_REFUSED", "no client report may be made from this result")
    return Response(page, media_type="text/html; charset=utf-8",
                    headers={"X-Report-SHA256": hashlib.sha256(page).hexdigest(),
                             "X-Report-Version": rr_report_html.HTML_VERSION, "X-Report-Complete": complete,
                             "Cache-Control": "no-store"})


# --- Revenue Recovery fixer (Lane B, Dec 8 2026; docs/rr/wiring-lane-b.md) ------------------------------------------
#
# Dry-run change plans for broken-store-flow findings. ADR 0020: ZBM never writes to a store; a person applies an
# approved plan in the store's admin and records it here, and Lane C's re-check confirms it on a later snapshot.
# Every route needs the service token; approve and applied also need the separate approval token
# (X-Andre-Approval-Token, RR_FIX_APPROVAL_TOKEN_FILE; unset = every approval refused). Record-first on the evidence
# ledger, department rr_fix: with no ledger every state change is 503 LEDGER_UNAVAILABLE and nothing is stored.
# Replays answer 200 with ``Idempotent-Replay: true``; a new plan or record answers 201.


FIXER = fix_service.FixPlanService(store=_HeldSnapshots(),
                                   ledger=ledger_from_env(os.environ, department=fix_service.DEPARTMENT),
                                   gate=ApprovalGate.from_env(os.environ, _LEGACY_BEARER))


def _fix_call(run: Callable[[], _T]) -> tuple[_T | None, Response | None]:
    """Run one fixer action: (its result, None), or (None, the coded answer) for every error a fixer action can raise
    (its own FixError, and the store connector's StoreError from a held-snapshot read). Every fixer route answers
    through this one mapping, so no route can let one of them escape as a 500 (AEGIS rt-blackout, Dec 11 2026)."""
    try:
        return run(), None
    except FixError as e:
        return None, JSONResponse(status_code=e.http_status, content={"detail": e.detail()})
    except StoreError as e:
        return None, _store_error(e)


def _fix_answer(run: Callable[[], tuple[dict, bool]]) -> Response:
    result, refused = _fix_call(run)
    if refused is not None:
        return refused
    view, replayed = result
    return JSONResponse(view, status_code=200 if replayed else 201,
                        headers={"Idempotent-Replay": "true" if replayed else "false"})


@app.post("/revenue-recovery/fix-plans", dependencies=[Depends(require_auth)])
def fix_plan_create(req: fix_models.FixPlanRequest = Depends(wire_body(fix_models.FixPlanRequest))) -> Response:
    """finding id -> dry-run plan, built from the client's held snapshot (executes nothing)."""
    return _fix_answer(lambda: FIXER.create_plan(req.client_id, req.finding_id, dict(req.choices)))


@app.post("/revenue-recovery/fix-plans/approve", dependencies=[Depends(require_auth)])
def fix_plan_approve(req: fix_models.FixApproveRequest = Depends(wire_body(fix_models.FixApproveRequest)),
                     approval_token: str | None = Header(default=None, alias=APPROVAL_HEADER)) -> Response:
    """Record a human approval of one plan hash (deny by default)."""
    return _fix_answer(lambda: FIXER.approve(req.client_id, req.plan_id, req.plan_sha256, req.approver,
                                             approval_token))


@app.post("/revenue-recovery/fix-plans/applied", dependencies=[Depends(require_auth)])
def fix_plan_applied(req: fix_models.FixAppliedRequest = Depends(wire_body(fix_models.FixAppliedRequest)),
                     approval_token: str | None = Header(default=None, alias=APPROVAL_HEADER)) -> Response:
    """Record that a person applied an approved plan; answers the fix record for Lane C's re-check."""
    return _fix_answer(lambda: FIXER.record_applied(req.client_id, req.plan_id, req.plan_sha256,
                                                    list(req.step_keys), req.applied_by, req.applied_at,
                                                    approval_token))


@app.post("/revenue-recovery/fix-plans/undo", dependencies=[Depends(require_auth)])
def fix_plan_undo(req: fix_models.FixUndoRequest = Depends(wire_body(fix_models.FixUndoRequest))) -> Response:
    """The exact reverse plan of an applied fix plan (inert; approved and recorded like any plan)."""
    return _fix_answer(lambda: FIXER.plan_undo(req.client_id, req.plan_id))


@app.get("/revenue-recovery/fix-plans/{plan_id}", dependencies=[Depends(require_auth)])
def fix_plan_get(plan_id: str, client_id: str) -> Response:
    """One plan with its state, approval, applied record and audit entries. Reads the held snapshot only to rebuild a
    plan's content after a restart; a store error there is the connector's own coded answer (e.g. 409 NOT_SYNCED)."""
    try:
        TypeAdapter(ClientId).validate_python(client_id)
        TypeAdapter(fix_models.PlanId).validate_python(plan_id)
    except ValidationError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="invalid client_id or plan_id") from None
    view, refused = _fix_call(lambda: FIXER.get(client_id, plan_id))
    return refused if refused is not None else JSONResponse(view)
