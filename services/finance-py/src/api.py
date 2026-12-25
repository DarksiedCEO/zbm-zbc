"""
REST surface for Finance (31) (spec §D, ADR 0009).

Same discipline as services/verification-py and services/compliance-py (the shared blocks below are copied from
verification-py's api.py):
- fail-closed bearer auth on every route except /health; the service refuses to start without FIN_SERVICE_TOKEN;
  ``hmac.compare_digest`` wrapped in ``try/except TypeError`` (a non-ASCII token is a 401, never a 500);
- caller identity from ``X-FIN-Caller-Token`` (FIN_CALLER_TOKENS; SHA-256 digests compared against EVERY configured
  token, no early exit); a wrong or absent caller token on a route that needs one is a 403;
- Andre's routes need ``X-Andre-Approval-Token`` (FIN_ANDRE_APPROVAL_TOKEN, the FounderGate; a token equal to the
  service, a caller or the second approver's token counts as not configured); a refusal is a 403 recorded as
  ``founder_approval_refused``; the optional second approver sends ``X-FIN-Second-Approver-Token``;
- separation of duties (FIN-19) is enforced HERE by caller identity: the release route takes only the scheduler and
  refuses any request that carries an Andre token (the approver cannot release); approval routes take only Andre's
  token (no caller, the scheduler or the service bearer can approve);
- /docs, /redoc, /openapi.json disabled; bind 127.0.0.1 unless FIN_BIND_ADDR says otherwise; hardened launcher;
- request limits before any route: target 4 KiB (414), head 16 KiB (431), per-route body caps inside the 1 MiB cap
  (413), JSON content type only (415), JSON depth and member count bounded (422), body read deadline (408);
- every body is scanned for bank/card/tax/identity data (422 SENSITIVE_DATA_REFUSED, FIN-28, never echoed); the
  protocol routes refuse any key naming a count, metric, amount or rate (callers never supply them, FIN-04).
"""

from __future__ import annotations

from startup_profile import existing_store_profile
existing_store_profile()  # Refuse invalid profile before eager construction/configuration.

import asyncio
import hashlib
import hmac
import logging
import os
import re
import threading
import time
from typing import Any, Callable, Optional

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

import config as config_mod
import models as m
import money as M
import reasons as R
from clock import Clock, SystemClock
from errors import FinError, Forbidden, FounderRefused, Invalid, Unavailable
from founder import FounderGate
from intelligences import registry
from ledger import HttpLedgerClient, Recorder, UnconfiguredLedgerClient
from ports import Ports
from service import Service
from store import RecordLog

log = logging.getLogger("finance.api")

CALLER_HEADER = "X-FIN-Caller-Token"
FOUNDER_HEADER = "X-Andre-Approval-Token"
SECOND_HEADER = "X-FIN-Second-Approver-Token"
MAX_BODY_BYTES = 1024 * 1024
MAX_TARGET_BYTES = 4096
MAX_HEAD_BYTES = 16 * 1024
BODY_READ_TIMEOUT_S = 30.0
MAX_JSON_DEPTH = 32
MAX_JSON_MEMBERS = 20_000
ERROR_MAX_ERRORS = 20
ERROR_MAX_STR = 120

# Per-route body caps (all inside MAX_BODY_BYTES).
ROUTE_LIMITS: list[tuple[re.Pattern, int]] = [
    (re.compile(r"^/fin/v1/rules/(proposals|decisions)$"), 64 * 1024),
    (re.compile(r"^/fin/v1/rate-cards/decisions$"), 64 * 1024),
    (re.compile(r"^/fin/v1/bank/events$"), 128 * 1024),
    (re.compile(r"^/fin/v1/rails/[a-z]+/events$"), 64 * 1024),
    (re.compile(r"^/fin/v1/stripe/events$"), 600 * 1024),          # a raw Stripe event (<= 256 KiB), JSON-escaped (RTM-10)
    (re.compile(r"^/fin/v1/invoices$"), 64 * 1024),
    (re.compile(r"^/fin/v1/payout-handoffs$"), 32 * 1024),
    (re.compile(r"^/fin/v1/journal/[a-z]+/corrections$"), 32 * 1024),
    (re.compile(r"^/fin/v1/reconcile$"), 1024 * 1024),              # up to 10,000 voided ids
]
DEFAULT_ROUTE_LIMIT = 16 * 1024


def route_limit(path: str) -> int:
    for rx, limit in ROUTE_LIMITS:
        if rx.match(path):
            return limit
    return DEFAULT_ROUTE_LIMIT


def _plain(status_code: int, detail: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail, **extra})


def json_shape_problem(body: bytes) -> Optional[str]:
    """Nesting depth and member count of a JSON text, counted outside strings
    (linear, no parsing). Members = object keys + array items, approximated
    by separators; enough to refuse a hostile shape before the parser."""
    depth = members = 0
    in_str = esc = False
    for b in body:
        if in_str:
            if esc:
                esc = False
            elif b == 0x5C:
                esc = True
            elif b == 0x22:
                in_str = False
            continue
        if b == 0x22:
            in_str = True
        elif b in (0x7B, 0x5B):
            depth += 1
            members += 1
            if depth > MAX_JSON_DEPTH:
                return f"JSON nested deeper than {MAX_JSON_DEPTH}"
        elif b in (0x7D, 0x5D):
            depth -= 1
        elif b == 0x2C:
            members += 1
            if members > MAX_JSON_MEMBERS:
                return f"JSON with more than {MAX_JSON_MEMBERS} members"
    return None


def is_json_content_type(value: Optional[bytes]) -> bool:
    if not value:
        return False
    main = value.split(b";", 1)[0].strip().lower()
    return main == b"application/json" or (main.startswith(b"application/") and main.endswith(b"+json"))


class InputLimits:
    """Outermost ASGI middleware: refuse over-long targets and heads, bodies
    over the route's cap (by Content-Length and on the bytes received),
    non-JSON bodies and hostile JSON shapes, before any route sees them."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        target = len(scope.get("raw_path") or path.encode("utf-8", "surrogatepass")) + len(scope.get("query_string") or b"")
        if target > MAX_TARGET_BYTES:
            return await _plain(414, f"request target longer than {MAX_TARGET_BYTES} bytes; refused")(scope, receive, send)
        headers = scope.get("headers") or ()
        if target + sum(len(k) + len(v) + 4 for k, v in headers) > MAX_HEAD_BYTES:
            return await _plain(431, f"request head larger than {MAX_HEAD_BYTES} bytes; refused")(scope, receive, send)
        limit = min(route_limit(path), MAX_BODY_BYTES)
        too_large = _plain(413, f"request body larger than {limit} bytes for this route; refused")
        ctype = None
        declared = None
        chunked = False
        for name, value in headers:
            if name == b"content-length":
                if not value.isdigit():
                    return await _plain(400, "invalid Content-Length")(scope, receive, send)
                declared = int(value)
                if declared > limit:
                    return await too_large(scope, receive, send)
            elif name == b"content-type":
                ctype = value
            elif name == b"transfer-encoding" and b"chunked" in value.lower():
                chunked = True
        if (declared or chunked) and not is_json_content_type(ctype):
            return await _plain(415, "request bodies must be application/json")(scope, receive, send)
        chunks, size = [], 0
        deadline = time.monotonic() + BODY_READ_TIMEOUT_S
        while True:
            try:
                message = await asyncio.wait_for(receive(), max(0.0, deadline - time.monotonic()))
            except asyncio.TimeoutError:
                return await _plain(408, "request body not received in time; refused")(scope, receive, send)
            if message["type"] != "http.request":
                return
            chunk = message.get("body") or b""
            size += len(chunk)
            if size > limit:
                return await too_large(scope, receive, send)
            chunks.append(chunk)
            if not message.get("more_body"):
                break
        body = b"".join(chunks)
        if body:
            if not is_json_content_type(ctype):
                return await _plain(415, "request bodies must be application/json")(scope, receive, send)
            problem = await run_in_threadpool(json_shape_problem, body)
            if problem:
                return await _plain(422, f"request body refused: {problem}")(scope, receive, send)
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def make_require_auth(required_token: str) -> Callable:
    def require_auth(authorization: Optional[str] = Header(default=None)) -> None:
        if authorization is None or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                                detail="missing or malformed Authorization header (expected: Bearer <token>)",
                                headers={"WWW-Authenticate": "Bearer"})
        supplied = authorization.removeprefix("Bearer ")
        try:
            valid = hmac.compare_digest(supplied, required_token)
        except TypeError:
            valid = False  # non-ASCII token: invalid (401), never a 500
        if not valid:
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
        loc = [str(x)[:ERROR_MAX_STR] if isinstance(x, str) else x for x in list(e.get("loc", ()))[:8]]
        out.append({"loc": loc, "msg": str(e.get("msg", ""))[:ERROR_MAX_STR], "type": e.get("type")})
    return {"detail": out, "errors_total": len(errors)}


ID_RE = m.ID_RE
SEO_STATUS_ROUTE = re.compile(r"/fin/v1/invoices/[A-Za-z0-9._:-]{1,128}/status")
AUDIT_STATUS_ROUTE = re.compile(r"/fin/v1/invoices/[A-Za-z0-9._:-]{1,128}/audit-status")
STRIPE_EVENTS_ROUTE = re.compile(r"/fin/v1/stripe/events")
PAYOUT_RAIL_EVENTS_ROUTE = re.compile(r"/fin/v1/rails/(?:%s)/events" % "|".join(config_mod.RAILS))
# Route allowlist per narrow caller: each reaches EXACTLY these (method, path) pairs, plus GET /health (open to anyone
# without any token), and nothing else, enforced before any route, dependency or body parsing. ``caller()`` with no
# names does not admit them, so no route that forgot to name its callers and no Andre-only route can answer them
# anything but 403.
#   - seo_02 (AEGIS SEO Wave 3 M2): the narrow invoice status read.
#   - audit_desk (the audit job): drafts the invoice of an accepted SOW, makes or replaces its payment page,
#     asks for its status (a POST: it asks Stripe and books what Stripe says) and reads whether a draft request made an
#     invoice (its own invoices only). It never approves, voids or refunds.
#   - rail_gateway (ADR 0023, AEGIS A1 M1): the internet-facing stripe-gateway's caller; Stripe webhooks only. It
#     used to reach every ``caller()`` route (invoices, treasury, breaks, audit export, payables) and the dispute
#     opener.
#   - payout_rail_gateway (ADR 0023): payout-rail webhooks (paid/failed/returned/destination_changed, each one
#     signature-verified by the rail adapter). Split from rail_gateway so the Stripe gateway's token cannot post them;
#     no deployed service holds it yet.
NAMED_ROUTES: dict[str, tuple[tuple[str, re.Pattern], ...]] = {
    "seo_02": (("GET", SEO_STATUS_ROUTE),),
    "rail_gateway": (("POST", STRIPE_EVENTS_ROUTE),),
    "payout_rail_gateway": (("POST", PAYOUT_RAIL_EVENTS_ROUTE),),
    "audit_desk": (("POST", AUDIT_STATUS_ROUTE), ("POST", re.compile(r"/fin/v1/invoices")),
                   ("POST", re.compile(r"/fin/v1/invoices/[A-Za-z0-9._:-]{1,128}/stripe-checkout(/replace|/close)?")),
                   ("GET", re.compile(r"/fin/v1/audit-desk/drafts/[A-Za-z0-9._:-]{1,128}")),
                   ("GET", re.compile(r"/fin/v1/audit-desk/money-setup"))),
    "ops_cron": (("POST", re.compile(r"/fin/v1/jobs/stripe-sessions/run")),),
    "ops_alerts": (("POST", re.compile(r"/fin/v1/ops/observations/run")),),
}
# Callers that reach only routes naming them explicitly.
NAMED_ONLY = frozenset(NAMED_ROUTES)


def named_route_allowed(name: str, method: str, path: str) -> bool:
    """For a NAMED_ONLY caller: is (method, path) one of its routes (or GET /health)? Exact matches only."""
    if method == "GET" and path == "/health":
        return True
    return any(method == mth and rx.fullmatch(path) for mth, rx in NAMED_ROUTES.get(name, ()))
_NO_ID = re.compile(r"[^A-Za-z0-9._:-]")


def _id(value: str) -> str:
    if not ID_RE.fullmatch(value or "") or m.sensitive_value(value or ""):
        raise Invalid("id format (1-128 characters of [A-Za-z0-9._:-]; never bank/card/tax data)")
    return value


def create_app(service: Service, settings: config_mod.Settings) -> FastAPI:
    app = FastAPI(title="ZBM/ZBC Finance (31)",
                  description="NON-LIVE: rails, bank, tax agent, GL, vault, V&I, Compliance, Clipper Network, Legal, "
                              "People and push are fail-closed stand-ins unless wired.",
                  version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    auth = [Depends(make_require_auth(settings.service_token))]
    callers = Callers(settings.caller_tokens)
    others = list(settings.caller_tokens.values()) + [t for t in (settings.second_approver_token,) if t]
    founder = FounderGate.build(settings.andre_token, settings.service_token, others)
    second = FounderGate.build(settings.second_approver_token, settings.service_token,
                               list(settings.caller_tokens.values()) + [t for t in (settings.andre_token,) if t],
                               who="second approver")
    app.state.service = service
    svc = service

    def caller(*allowed: str) -> Callable:
        def dep(x_fin_caller_token: Optional[str] = Header(default=None)) -> str:
            name = callers.identify(x_fin_caller_token)
            if name is None:
                raise Forbidden("caller token missing or not recognised")
            if name in NAMED_ONLY and name not in allowed:
                # worded apart from the middleware's refusal so a test can tell which layer answered (AEGIS L-3)
                raise Forbidden("this route does not name this caller (route check)")
            if allowed and name not in allowed:
                raise Forbidden("this caller is not authorized for this route (separation of duties, FIN-19)")
            return name
        return dep

    def andre(route: str) -> Callable:
        def dep(x_andre_approval_token: Optional[str] = Header(default=None)) -> str:
            try:
                founder.verify(x_andre_approval_token)
            except FounderRefused as exc:
                svc.founder_refused(route, exc.reason)
                raise
            return "andre"
        return dep

    def andre_or_any_caller(route: str) -> Callable:
        """AEGIS r6: a read every (general) caller may make, where Andre's token also shows the Compliance sanctions
        details the others do not see."""
        def dep(request: Request) -> str:
            a = request.headers.get(FOUNDER_HEADER)
            if a is not None:
                try:
                    founder.verify(a)
                except FounderRefused as exc:
                    svc.founder_refused(route, exc.reason)
                    raise
                return "andre"
            name = callers.identify(request.headers.get(CALLER_HEADER))
            if name is None:
                raise Forbidden("caller token missing or not recognised")
            if name in NAMED_ONLY:
                raise Forbidden("this caller reaches only the routes that name it")
            return name
        return dep

    def andre_or_caller(route: str, *allowed: str) -> Callable:
        def dep(request: Request) -> str:
            a = request.headers.get(FOUNDER_HEADER)
            if a is not None:
                try:
                    founder.verify(a)
                except FounderRefused as exc:
                    svc.founder_refused(route, exc.reason)
                    raise
                return "andre"
            name = callers.identify(request.headers.get(CALLER_HEADER))
            if name is None or name not in allowed:
                raise Forbidden("Andre's token or an authorized caller token is required")
            return name
        return dep

    def body(model: type[BaseModel], no_counts: bool = False) -> Callable:
        def parse(payload: Any = Body(default=None)) -> Any:
            if payload is None:
                raise RequestValidationError([{"loc": ("body",), "msg": "a JSON body is required", "type": "missing"}])
            bad = m.sensitive_problems(payload)
            if bad:
                raise RequestValidationError([{"loc": ("body",), "msg": p, "type": "SENSITIVE_DATA_REFUSED"}
                                              for p in bad[:20]])
            if no_counts:
                fk = m.forbidden_keys(payload)
                if fk:
                    raise RequestValidationError([{"loc": ("body", k), "msg": "callers never send counts, metrics, "
                                                   "amounts or rates (FIN-04)", "type": "forbidden_field"}
                                                  for k in fk[:20]])
            try:
                return model.model_validate(payload)
            except ValidationError as exc:
                raise RequestValidationError(
                    [{**e, "loc": ("body", *e.get("loc", ()))} for e in exc.errors(include_url=False, include_input=False)]
                ) from None
        return parse

    def dump(x: BaseModel) -> dict:
        return x.model_dump(mode="python")

    @app.exception_handler(RequestValidationError)
    def _validation(_: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content=_sanitize(exc.errors()))

    @app.exception_handler(FinError)
    def _domain(_: Request, exc: FinError):
        content = {"detail": exc.reason, **exc.body}
        if isinstance(exc, Unavailable):
            # sweep B-F2: a path where money may already have moved says so ("unknown", reconciling); only a 503
            # raised before any money could move says false
            content.setdefault("took_effect", False)
            return JSONResponse(status_code=503, headers={"Retry-After": "1"}, content=content)
        return JSONResponse(status_code=exc.status_code, content=content)

    @app.exception_handler(M.MoneyError)
    def _money(_: Request, exc: M.MoneyError):
        # AEGIS N17-11: an amount out of range is the caller's input (a rate card, a count), never a 500
        return JSONResponse(status_code=422, content={"detail": "AMOUNT_OUT_OF_RANGE", "reasons": [
            R.item("AMOUNT_OUT_OF_RANGE", str(exc)[:120])]})

    @app.middleware("http")
    async def _named_route_allowlist(request: Request, call_next):
        # NAMED_ROUTES: seo_02 (AEGIS SEO Wave 3 M2), rail_gateway and payout_rail_gateway (ADR 0023) reach exactly
        # their routes. Enforced before any route, dependency or body parsing, so no route that forgot to name its
        # callers (``caller()`` admits any caller) and no Andre-only route can answer them anything but 403.
        # /health is open to anyone without any token (no bearer, no caller), so refusing it to them would protect
        # nothing; it answers them exactly what it answers an anonymous caller (AEGIS SEO Wave 3 round 2)
        # AEGIS edge review L-2: match the path the ROUTER uses (scope["path"]), never request.url.path (rebuilt and
        # parsed again, so "/fin/v1/stripe/events%3F" looked allowed here and routed elsewhere); and refuse any
        # percent-encoding at all in a narrow caller's path: none of their routes needs one.
        name = callers.identify(request.headers.get(CALLER_HEADER))
        raw_path = request.scope.get("raw_path") or b""
        if name == "audit_desk" and request.method == "GET" and b"%" not in raw_path \
                and AUDIT_STATUS_ROUTE.fullmatch(request.scope["path"]):
            # the status was a GET until 2026-12-24: its one caller gets the router's own answer, not "not yours"
            return JSONResponse(status_code=405, headers={"Allow": "POST"}, content={"detail": "Method Not Allowed"})
        if name in NAMED_ONLY and (b"%" in raw_path or "?" in request.scope["path"] or "#" in request.scope["path"]
                                   or not named_route_allowed(name, request.method, request.scope["path"])):
            return JSONResponse(status_code=403, content={"detail": "this caller reaches only the routes that "
                                                                   "name it"})
        return await call_next(request)

    @app.middleware("http")
    async def _unhandled(request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:  # noqa: BLE001 - only the TYPE is logged (never input, never a secret)
            log.error("unhandled error: %s", type(exc).__name__)
            return JSONResponse(status_code=500, content={"detail": "internal error"})

    app.add_middleware(InputLimits)

    @app.get("/health")
    async def health() -> dict:
        return svc.health()

    @app.get("/fin/v1/intelligences", dependencies=auth)
    def intelligences(_: str = Depends(caller())) -> list[dict]:
        return registry()

    @app.get("/fin/v1/integrity", dependencies=auth)
    def integrity(who: str = Depends(andre_or_any_caller("integrity"))) -> dict:
        """AEGIS r12 R12-1: Andre's token reads the whole answer; another caller reads the verdict only (no counter:
        a log-line count moved by a hold's upgrade was a sanctions tell)."""
        out = svc.integrity()
        return out if who == "andre" else {"status": out["status"], "checked_at": out["checked_at"]}

    # --- protocol routes (§D.1) --------------------------------------------------------------------------------------

    @app.post("/fin/v1/payout-handoffs", dependencies=auth)
    def handoff(who: str = Depends(caller("creative_production")),
                req: m.PayoutHandoff = Depends(body(m.PayoutHandoff, no_counts=True))) -> dict:
        return svc.accept_handoff(who, req.request_id, req.submission_id, dump(req.facts))

    @app.post("/fin/v1/payees", dependencies=auth)
    def payees(who: str = Depends(caller("onboarding", "clipper_network")),
               req: m.PayeeCreate = Depends(body(m.PayeeCreate, no_counts=True))) -> dict:
        return svc.create_payee(who, req.request_id, req.model_dump(mode="python", exclude_none=True))

    @app.get("/fin/v1/payees/{payee_id}", dependencies=auth)
    def payee(payee_id: str, _: str = Depends(caller())) -> dict:
        return svc.payee_view(_id(payee_id))

    @app.get("/fin/v1/payees/{payee_id}/tax-status", dependencies=auth)
    def tax_status(payee_id: str, who: str = Depends(caller("compliance_38", "clipper_network"))) -> dict:
        return svc.tax_status(who, _id(payee_id))

    @app.get("/fin/v1/payees/{payee_id}/rail-status", dependencies=auth)
    def rail_status(payee_id: str, who: str = Depends(caller("compliance_38"))) -> dict:
        return svc.rail_status(who, _id(payee_id))

    @app.get("/fin/v1/payees/{payee_id}/payout-identity", dependencies=auth)
    def payout_identity(payee_id: str, who: str = Depends(caller("verification_integrity"))) -> dict:
        return svc.payout_identity(who, _id(payee_id))

    @app.get("/fin/v1/payees/{payee_id}/open-items", dependencies=auth)
    def open_items(payee_id: str, who: str = Depends(caller("clipper_network"))) -> dict:
        return svc.open_items(who, _id(payee_id))

    @app.post("/fin/v1/payees/{payee_id}/offboarding-notices", dependencies=auth)
    def offboarding(payee_id: str, who: str = Depends(caller("clipper_network")),
                    req: m.OffboardingNotice = Depends(body(m.OffboardingNotice, no_counts=True))) -> dict:
        return svc.offboarding_notice(who, req.request_id, _id(payee_id), req.offboarding_id)

    @app.post("/fin/v1/payees/{payee_id}/callbacks", dependencies=auth)
    def callbacks(payee_id: str, _: str = Depends(andre("callbacks")),
                  req: m.CallbackRecord = Depends(body(m.CallbackRecord))) -> dict:
        return svc.record_callback(req.request_id, _id(payee_id), dump(req))

    @app.post("/fin/v1/payees/{payee_id}/tax/b-notices", dependencies=auth)
    def b_notices(payee_id: str, _: str = Depends(andre("b-notices")), req: m.BNotice = Depends(body(m.BNotice))) -> dict:
        return svc.b_notice(req.request_id, _id(payee_id), dump(req))

    # --- rate cards, profiles, billing ------------------------------------------------------------------------------

    @app.get("/fin/v1/rate-cards/{doc_id}/versions/{version}", dependencies=auth)
    def rate_card(doc_id: str, version: int, _: str = Depends(caller())) -> dict:
        return svc.rate_card_meta(_id(doc_id), version)

    @app.get("/fin/v1/rate-cards/{doc_id}/versions/{version}/document", dependencies=auth)
    def rate_card_doc(doc_id: str, version: int, _: str = Depends(andre("rate-cards/document"))) -> dict:
        return svc.rate_card_document(_id(doc_id), version)

    @app.post("/fin/v1/rate-cards/proposals", dependencies=auth, status_code=201)
    def rc_propose(_: str = Depends(andre("rate-cards/proposals")),
                   req: m.RateCardProposal = Depends(body(m.RateCardProposal))) -> dict:
        return svc.propose_rate_card(req.request_id, dump(req))

    @app.post("/fin/v1/rate-cards/decisions", dependencies=auth)
    def rc_decide(_: str = Depends(andre("rate-cards/decisions")),
                  req: m.RuleDecisions = Depends(body(m.RuleDecisions))) -> dict:
        return svc.decide_rate_cards(req.request_id, [dump(d) for d in req.decisions])

    @app.put("/fin/v1/campaigns/{campaign_id}/commercial-profile", dependencies=auth)
    def profile(campaign_id: str, _: str = Depends(andre("commercial-profile")),
                req: m.CommercialProfile = Depends(body(m.CommercialProfile))) -> dict:
        return svc.put_profile(req.request_id, _id(campaign_id), dump(req))

    @app.get("/fin/v1/campaigns/{campaign_id}/budget", dependencies=auth)
    def budget(campaign_id: str, _: str = Depends(caller("clipper_network", "creative_production"))) -> dict:
        return svc.budget_view(_id(campaign_id))

    @app.put("/fin/v1/clients/{client_id}/billing-profile", dependencies=auth)
    def billing_profile(client_id: str, _: str = Depends(andre("billing-profile")),
                        req: m.BillingProfile = Depends(body(m.BillingProfile))) -> dict:
        if not m.CLIENT_ID_RE.fullmatch(client_id or ""):
            raise Invalid("client id must be 1-100 characters of [A-Za-z0-9._-] (it is the client's party reference "
                          "at Legal)")
        return svc.put_billing_profile(req.request_id, _id(client_id), dump(req))

    @app.get("/fin/v1/clients/{client_id}/billing-readiness", dependencies=auth)
    def billing_readiness(client_id: str, who: str = Depends(andre_or_caller("billing-readiness", "onboarding"))) -> dict:
        return svc.billing_readiness(who, _id(client_id))

    @app.get("/fin/v1/readiness/sales-tax-nexus", dependencies=auth)
    def sales_tax_nexus(_: str = Depends(andre_or_caller("readiness/sales-tax-nexus", "onboarding"))) -> dict:
        """ADR 0024 (memo MEMO-FIN-CQ-11-2026-10-30): invoiced totals per client state/territory, trailing 12 months
        and calendar year, flagged at 75% of each economic-nexus threshold (Compliance row US-SALESTAX-NEXUS)."""
        return svc.sales_tax_nexus()

    # --- receivables ------------------------------------------------------------------------------------------------

    @app.post("/fin/v1/invoices", dependencies=auth, status_code=201)
    def invoice_draft(who: str = Depends(caller("onboarding", "scheduler", "audit_desk")),
                      req: m.InvoiceDraft = Depends(body(m.InvoiceDraft))) -> dict:
        return svc.draft_invoice(who, req.request_id, dump(req))

    @app.get("/fin/v1/invoices/{invoice_id}/status", dependencies=auth)
    def invoice_status(invoice_id: str, _: str = Depends(caller("seo_02"))) -> dict:
        """AEGIS SEO Wave 3 M2: what Search & Answer Intelligence (2) needs to verify a paid audit's invoice and
        nothing more (no lines, amounts, descriptions, template variables or legal references)."""
        return svc.invoice_status(_id(invoice_id))

    @app.post("/fin/v1/invoices/{invoice_id}/audit-status", dependencies=auth)
    def invoice_audit_status(invoice_id: str, _: str = Depends(caller("audit_desk")),
                             _req: m.AuditStatusAsk = Depends(body(m.AuditStatusAsk))) -> dict:
        """What the audit job needs before it goes on: money taken back, an open dispute, a hold, the payment page and
        the status, all from one moment, for an invoice this caller drafted (any other: 404). A POST because it writes:
        it asks Stripe and books a movement Finance had not heard of. No answer is ever kept or given twice."""
        return svc.audit_status(_id(invoice_id))

    @app.get("/fin/v1/audit-desk/money-setup", dependencies=auth)
    def audit_desk_money_setup(_: str = Depends(caller("audit_desk"))) -> dict:
        """The two addresses Stripe sends clients back to, and whether Stripe's signed events reach us
        (svc_money_setup.py). Asks nobody and writes nothing."""
        return svc.money_setup()

    @app.get("/fin/v1/audit-desk/drafts/{request_id}", dependencies=auth)
    def audit_desk_draft(request_id: str, _: str = Depends(caller("audit_desk"))) -> dict:
        """Did this draft request make an invoice? 503 while it is being worked on."""
        return svc.desk_draft_lookup(_id(request_id))

    @app.get("/fin/v1/invoices/{invoice_id}", dependencies=auth)
    def invoice_get(invoice_id: str, who: str = Depends(andre_or_any_caller("invoices/get"))) -> dict:
        return svc.get_invoice(_id(invoice_id), full=who == "andre")

    @app.post("/fin/v1/invoices/{invoice_id}/decision", dependencies=auth)
    def invoice_decide(invoice_id: str, _: str = Depends(andre("invoices/decision")),
                       req: m.Decision = Depends(body(m.Decision))) -> dict:
        return svc.decide_invoice(req.request_id, _id(invoice_id), dump(req))

    @app.post("/fin/v1/invoices/{invoice_id}/void", dependencies=auth)
    def invoice_void(invoice_id: str, _: str = Depends(andre("invoices/void")),
                     req: m.InvoiceVoid = Depends(body(m.InvoiceVoid))) -> dict:
        return svc.void_invoice(req.request_id, _id(invoice_id), dump(req))

    # --- media buys and client receipts (ADR 0009 amendment, Oct 5 2026) ---------------------------------------------

    @app.post("/fin/v1/media-buys", dependencies=auth, status_code=201)
    def media_buy(_: str = Depends(andre("media-buys")),
                  req: m.MediaBuyCreate = Depends(body(m.MediaBuyCreate))) -> dict:
        return svc.create_media_buy(req.request_id, dump(req))

    @app.get("/fin/v1/media-buys/{buy_id}", dependencies=auth)
    def media_buy_get(buy_id: str, _: str = Depends(andre_or_caller("media-buys/get", "scheduler", "onboarding"))) -> dict:
        return svc.get_media_buy(_id(buy_id))

    @app.post("/fin/v1/media-buys/{buy_id}/vendor-payments", dependencies=auth)
    def media_vendor_payment(buy_id: str, _: str = Depends(andre("media-buys/vendor-payments")),
                             req: m.VendorPayment = Depends(body(m.VendorPayment))) -> dict:
        return svc.record_vendor_payment(req.request_id, _id(buy_id), dump(req))

    @app.post("/fin/v1/media-buys/{buy_id}/delivery", dependencies=auth)
    def media_delivery(buy_id: str, _: str = Depends(andre("media-buys/delivery")),
                       req: m.MediaDelivery = Depends(body(m.MediaDelivery))) -> dict:
        return svc.record_media_delivery(req.request_id, _id(buy_id), dump(req))

    @app.post("/fin/v1/media-buys/{buy_id}/cancel", dependencies=auth)
    def media_cancel(buy_id: str, _: str = Depends(andre("media-buys/cancel")),
                     req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        return svc.cancel_media_buy(req.request_id, _id(buy_id))

    @app.put("/fin/v1/clients/{client_id}/billing-contact", dependencies=auth)
    def billing_contact(client_id: str, _: str = Depends(andre("billing-contact")),
                        req: m.BillingContact = Depends(body(m.BillingContact))) -> dict:
        return svc.put_receipt_contact(req.request_id, _id(client_id), dump(req))

    @app.post("/fin/v1/client-receipts/{client_receipt_id}/delivery-review", dependencies=auth)
    def receipt_delivery_review(client_receipt_id: str, _: str = Depends(andre("receipt-delivery-review")),
                                req: m.ReceiptDeliveryReview = Depends(body(m.ReceiptDeliveryReview))) -> dict:
        return svc.review_receipt_delivery(req.request_id, _id(client_receipt_id), dump(req))

    @app.get("/fin/v1/client-receipts/backlog", dependencies=auth)
    def receipt_backlog_get(limit: Optional[str] = None, cursor: Optional[str] = None,
                            _: str = Depends(andre("receipt-backlog"))) -> dict:
        return svc.get_receipt_backlog(limit, cursor)

    @app.get("/fin/v1/client-receipts/{client_receipt_id}", dependencies=auth)
    def client_receipt_get(client_receipt_id: str, _: str = Depends(caller())) -> dict:
        return svc.get_client_receipt(_id(client_receipt_id))

    @app.post("/fin/v1/client-receipts/{client_receipt_id}/send", dependencies=auth)
    def client_receipt_send(client_receipt_id: str, who: str = Depends(caller("scheduler")),
                            req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        try:
            return svc.send_client_receipt(who, req.request_id, _id(client_receipt_id))
        except Unavailable:
            raise Unavailable("Receipt delivery outcome is unknown; inspect state before another invocation",
                              took_effect=None, outcome="outcome_unknown") from None

    @app.post("/fin/v1/bank/events", dependencies=auth)
    def bank_events(who: str = Depends(caller("bank_feed")), req: m.BankEvents = Depends(body(m.BankEvents))) -> dict:
        return svc.bank_events(who, req.request_id, [dump(line) for line in req.lines])

    @app.post("/fin/v1/receipts/{receipt_id}/apply", dependencies=auth)
    def receipt_apply(receipt_id: str, _: str = Depends(andre("receipts/apply")),
                      req: m.ApplyReceipt = Depends(body(m.ApplyReceipt))) -> dict:
        return svc.apply_receipt(req.request_id, _id(receipt_id), req.invoice_id)

    @app.post("/fin/v1/receipts/{receipt_id}/return", dependencies=auth)
    def receipt_return(receipt_id: str, who: str = Depends(andre_or_caller("receipts/return", "bank_feed")),
                       req: m.DepositReturn = Depends(body(m.DepositReturn))) -> dict:
        return svc.deposit_return(who, req.request_id, _id(receipt_id), dump(req))

    @app.post("/fin/v1/receipts/{receipt_id}/movements", dependencies=auth, status_code=201)
    def receipt_settle(receipt_id: str, response: Response, _: str = Depends(andre("receipts/movements")),
                       req: m.SettleMovement = Depends(body(m.SettleMovement))) -> dict:
        """Andre books ONE movement of a client's money that Finance is missing, under its Stripe or bank identity."""
        out = svc.settle_movement(req.request_id, _id(receipt_id), dump(req))
        response.status_code = 200 if out["already_booked"] else 201
        return out

    @app.post("/fin/v1/rails/{rail}/events", dependencies=auth)
    def rail_events(rail: str, who: str = Depends(caller("payout_rail_gateway")),
                    req: m.RailEvents = Depends(body(m.RailEvents))) -> dict:
        return svc.rail_events(who, req.request_id, _id(rail), [e.model_dump(mode="python") for e in req.events])

    # --- Stripe incoming (ADR 0009 amendment, Oct 5 2026) -----------------------------------------------------------

    @app.post("/fin/v1/invoices/{invoice_id}/stripe-checkout", dependencies=auth)
    def stripe_checkout(invoice_id: str,
                        who: str = Depends(andre_or_caller("stripe/checkout", "onboarding", "audit_desk")),
                        req: m.StripeCheckoutRequest = Depends(body(m.StripeCheckoutRequest))) -> dict:
        return svc.stripe_checkout(who, req.request_id, _id(invoice_id))

    @app.post("/fin/v1/invoices/{invoice_id}/stripe-checkout/close", dependencies=auth)
    def stripe_checkout_close(invoice_id: str, _: str = Depends(caller("audit_desk")),
                              req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        """The order is over: close every open page of this invoice at Stripe. Nothing else."""
        return svc.close_pages(req.request_id, _id(invoice_id))

    @app.post("/fin/v1/invoices/{invoice_id}/stripe-checkout/replace", dependencies=auth)
    def stripe_checkout_replace(invoice_id: str, _: str = Depends(caller("audit_desk")),
                                req: m.PageReplace = Depends(body(m.PageReplace))) -> dict:
        """The link went to a wrong address: close the open page at Stripe, then make a new one."""
        return svc.replace_page(req.request_id, _id(invoice_id))

    @app.get("/fin/v1/invoices/{invoice_id}/stripe-checkout", dependencies=auth)
    def stripe_checkout_view(invoice_id: str, _: str = Depends(andre_or_caller("stripe/checkout", "onboarding"))) -> dict:
        return svc.get_stripe_checkout(_id(invoice_id))

    def stripe_body(payload: Any = Body(default=None)) -> m.StripeEventIn:
        # NOT body(): Stripe's raw event legitimately carries bank last-4s, emails and names, which the sensitive-data
        # scan refuses. Finance verifies the signature, reads only ids from it, and never stores or logs the body.
        if payload is None:
            raise RequestValidationError([{"loc": ("body",), "msg": "a JSON body is required", "type": "missing"}])
        try:
            return m.StripeEventIn.model_validate(payload)
        except ValidationError as exc:
            raise RequestValidationError(
                [{**e, "loc": ("body", *e.get("loc", ()))} for e in exc.errors(include_url=False, include_input=False)]
            ) from None

    @app.post("/fin/v1/stripe/events", dependencies=auth)
    def stripe_events(who: str = Depends(caller("rail_gateway")), req: m.StripeEventIn = Depends(stripe_body)) -> dict:
        return svc.stripe_event(who, req.request_id, req.payload, req.signature)

    @app.post("/fin/v1/disputes", dependencies=auth, status_code=201)
    # Andre only: a card chargeback is never opened by hand (it arrives as a Stripe event), so no caller opens one
    # (ADR 0023 removed rail_gateway, which the service refused anyway)
    def dispute(who: str = Depends(andre_or_caller("disputes")),
                req: m.DisputeOpen = Depends(body(m.DisputeOpen))) -> dict:
        return svc.open_dispute(who, req.request_id, dump(req))

    @app.post("/fin/v1/disputes/{dispute_id}/outcome", dependencies=auth)
    def dispute_outcome(dispute_id: str, _: str = Depends(andre("disputes/outcome")),
                        req: m.DisputeOutcome = Depends(body(m.DisputeOutcome))) -> dict:
        return svc.dispute_outcome(req.request_id, _id(dispute_id), req.outcome, req.reason)

    @app.post("/fin/v1/refunds/{campaign_id}", dependencies=auth, status_code=201)
    def refund(campaign_id: str, who: str = Depends(caller("scheduler")),
               req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        return svc.propose_refund(who, req.request_id, _id(campaign_id))

    @app.post("/fin/v1/refunds/{refund_id}/repay", dependencies=auth)
    def refund_repay(refund_id: str, _: str = Depends(andre("refunds/repay")),
                     req: m.RefundRepay = Depends(body(m.RefundRepay))) -> dict:
        return svc.repay_refund(req.request_id, _id(refund_id), dump(req))

    @app.post("/fin/v1/refunds/{refund_id}/cancel", dependencies=auth)
    def refund_cancel(refund_id: str, _: str = Depends(andre("refunds/cancel")),
                      req: m.RefundCancel = Depends(body(m.RefundCancel))) -> dict:
        """AEGIS r11: an approved refund whose payment was refused at execution (no money moved) is cancelled."""
        return svc.cancel_refund(req.request_id, _id(refund_id), dump(req))

    @app.post("/fin/v1/refunds/{refund_id}/decision", dependencies=auth)
    def refund_decide(refund_id: str, _: str = Depends(andre("refunds/decision")),
                      req: m.Decision = Depends(body(m.Decision))) -> dict:
        return svc.decide_refund(req.request_id, _id(refund_id), dump(req))

    @app.post("/fin/v1/ops/observations/run", dependencies=auth)
    def ops_observations(_: str = Depends(caller("ops_alerts")), req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        # request_id is syntax-validated, not a delivery/idempotency claim: each call observes anew.
        return svc.observe_ops()

    # --- jobs, payouts ----------------------------------------------------------------------------------------------

    @app.post("/fin/v1/jobs/{job}/run", dependencies=auth)
    def job(job: str, who: str = Depends(caller("scheduler", "ops_cron")), req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        if who == "ops_cron" and job != "stripe-sessions":
            raise Forbidden("this caller is not authorized for this job")
        try:
            return svc.run_job(who, req.request_id, job)
        except Unavailable:
            if job != "stripe-sessions":
                raise
            # Expiry or earlier housekeeping may precede a failed local write, including the final job record.
            # Conservative even before provider contact: this response never proves an external effect occurred.
            raise Unavailable("Stripe housekeeping outcome is unknown; inspect state before another invocation",
                              took_effect=None, outcome="outcome_unknown") from None

    @app.post("/fin/v1/payout-runs", dependencies=auth, status_code=201)
    def payout_run(who: str = Depends(caller("scheduler")), req: m.PayoutRun = Depends(body(m.PayoutRun))) -> dict:
        return svc.run_payouts(who, req.request_id, req.rail)

    @app.get("/fin/v1/payout-batches/{batch_id}", dependencies=auth)
    def batch_get(batch_id: str, _: str = Depends(caller())) -> dict:
        return svc.get_batch(_id(batch_id))

    @app.get("/fin/v1/payout-batches", dependencies=auth)
    def batch_list(status_: Optional[str] = Query(default=None, alias="status", max_length=20),
                   _: str = Depends(caller())) -> dict:
        return svc.list_batches(status_)

    @app.post("/fin/v1/payout-batches/{batch_id}/decision", dependencies=auth)
    def batch_decide(batch_id: str, request: Request, _: str = Depends(andre("payout-batches/decision")),
                     req: m.Decision = Depends(body(m.Decision))) -> dict:
        if request.headers.get(SECOND_HEADER) is not None:
            # AEGIS N17-13: two tokens on one request are one actor; the second approver sends its own request
            svc.founder_refused("payout-batches/decision:second", "a second-approver token on Andre's request")
            raise Forbidden("the second approver approves on its own request (POST .../second-approval), never "
                            "alongside Andre's token")
        return svc.decide_batch(req.request_id, _id(batch_id), dump(req))

    def second_identity(request: Request) -> str:
        """RTM-11: the second approver's identity, checked BEFORE the body is validated."""
        if request.headers.get(FOUNDER_HEADER) is not None or request.headers.get(CALLER_HEADER) is not None:
            svc.founder_refused("payout-batches/second-approval", "another identity's token on the second approval")
            raise Forbidden("the second approval carries the second approver's token only (one identity per request)")
        try:
            second.verify(request.headers.get(SECOND_HEADER))
        except FounderRefused as exc:
            svc.founder_refused("payout-batches/second-approval", exc.reason)
            raise
        return "second"

    @app.post("/fin/v1/payout-batches/{batch_id}/second-approval", dependencies=auth)
    def batch_second(batch_id: str, _: str = Depends(second_identity),
                     req: m.Decision = Depends(body(m.Decision))) -> dict:
        return svc.second_approve_batch(req.request_id, _id(batch_id), dump(req))

    @app.post("/fin/v1/payout-batches/{batch_id}/release", dependencies=auth)
    def batch_release(batch_id: str, request: Request, who: str = Depends(caller("scheduler")),
                      req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        if request.headers.get(FOUNDER_HEADER) is not None or request.headers.get(SECOND_HEADER) is not None:
            svc.founder_refused("payout-batches/release", "an approver token was presented on the release route")
            raise Forbidden("the approver cannot release (separation of duties, FIN-19): send no approval token here")
        return svc.release_batch(who, req.request_id, _id(batch_id))

    @app.get("/fin/v1/payables/{payable_id}", dependencies=auth)
    def payable_get(payable_id: str, _: str = Depends(caller())) -> dict:
        return svc.get_payable(_id(payable_id))

    @app.get("/fin/v1/exceptions", dependencies=auth)
    def exceptions(_: str = Depends(caller())) -> dict:
        return svc.list_exceptions()

    @app.post("/fin/v1/exceptions/{exception_id}/decision", dependencies=auth)
    def exception_decide(exception_id: str, _: str = Depends(andre("exceptions/decision")),
                         req: m.ExceptionDecision = Depends(body(m.ExceptionDecision))) -> dict:
        return svc.decide_exception(req.request_id, _id(exception_id), req.decision)

    # --- reconciliation, treasury, clawbacks, close, journal ---------------------------------------------------------

    @app.post("/fin/v1/reconciliations/run", dependencies=auth)
    def recon(who: str = Depends(caller("scheduler")), req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        return svc.run_recon(who, req.request_id)

    @app.get("/fin/v1/breaks", dependencies=auth)
    def breaks(who: str = Depends(andre_or_any_caller("breaks/list"))) -> dict:
        return svc.list_breaks(full=who == "andre")

    @app.get("/fin/v1/invoices/{invoice_id}/compliance-hold", dependencies=auth)
    def compliance_hold_status(invoice_id: str, _: str = Depends(andre("compliance-hold/status"))) -> dict:
        return svc.compliance_hold_status(_id(invoice_id))

    @app.post("/fin/v1/invoices/{invoice_id}/compliance-hold/release", dependencies=auth)
    def compliance_hold_release(invoice_id: str, _: str = Depends(andre("compliance-hold/release")),
                                req: m.ComplianceHoldRelease = Depends(body(m.ComplianceHoldRelease))) -> dict:
        return svc.compliance_hold_release(req.request_id, _id(invoice_id), dump(req))

    @app.post("/fin/v1/receipts/{receipt_id}/compliance-hold/release", dependencies=auth)
    def receipt_hold_release(receipt_id: str, _: str = Depends(andre("receipts/compliance-hold/release")),
                             req: m.ComplianceHoldRelease = Depends(body(m.ComplianceHoldRelease))) -> dict:
        """AEGIS r11 R11-2: release the hold on held unapplied money (the invoice release's bases and kinds)."""
        return svc.receipt_hold_release(req.request_id, _id(receipt_id), dump(req))

    @app.post("/fin/v1/breaks/{break_id}/resolution", dependencies=auth)
    def break_resolve(break_id: str, _: str = Depends(andre("breaks/resolution")),
                      req: m.BreakResolution = Depends(body(m.BreakResolution))) -> dict:
        return svc.resolve_break(req.request_id, _id(break_id), dump(req))

    @app.get("/fin/v1/treasury", dependencies=auth)
    def treasury(_: str = Depends(caller())) -> dict:
        return svc.treasury_view()

    @app.post("/fin/v1/treasury/sweeps", dependencies=auth, status_code=201)
    def sweeps(who: str = Depends(caller("scheduler")), req: m.SweepProposal = Depends(body(m.SweepProposal))) -> dict:
        return svc.propose_sweep(who, req.request_id, req.amount)

    @app.post("/fin/v1/treasury/sweeps/{op_id}/decision", dependencies=auth)
    def sweep_decide(op_id: str, _: str = Depends(andre("treasury/sweeps")), req: m.Decision = Depends(body(m.Decision))) -> dict:
        return svc.decide_treasury(req.request_id, "sweep", _id(op_id), dump(req))

    @app.post("/fin/v1/treasury/funding", dependencies=auth, status_code=201)
    def funding(who: str = Depends(caller("scheduler")), req: m.FundingProposal = Depends(body(m.FundingProposal))) -> dict:
        return svc.propose_funding(who, req.request_id, _id(req.batch_id))

    @app.post("/fin/v1/treasury/funding/{op_id}/decision", dependencies=auth)
    def funding_decide(op_id: str, _: str = Depends(andre("treasury/funding")),
                       req: m.Decision = Depends(body(m.Decision))) -> dict:
        return svc.decide_treasury(req.request_id, "funding", _id(op_id), dump(req))

    @app.post("/fin/v1/treasury/operations/{op_id}/settlement", dependencies=auth)
    def treasury_settle(op_id: str, _: str = Depends(andre("treasury/settlement")),
                        req: m.TreasurySettlement = Depends(body(m.TreasurySettlement))) -> dict:
        return svc.settle_treasury(req.request_id, _id(op_id), dump(req))

    @app.post("/fin/v1/treasury/top-ups", dependencies=auth)
    def top_up(_: str = Depends(andre("treasury/top-ups")), req: m.TopUp = Depends(body(m.TopUp))) -> dict:
        return svc.top_up(req.request_id, dump(req))

    @app.post("/fin/v1/clawbacks/{payee_id}/write-off", dependencies=auth)
    def write_off(payee_id: str, _: str = Depends(andre("clawbacks/write-off")),
                  req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        return svc.write_off(req.request_id, _id(payee_id))

    @app.post("/fin/v1/close/{entity}/{period}/tasks/{task}", dependencies=auth)
    def close_task(entity: str, period: str, task: str, who: str = Depends(caller("scheduler")),
                   req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", period):
            raise Invalid("period must be YYYY-MM")
        return svc.close_task(who, req.request_id, _id(entity), period, _id(task))

    @app.post("/fin/v1/close/{entity}/{period}/approve", dependencies=auth)
    def close_approve(entity: str, period: str, _: str = Depends(andre("close/approve")),
                      req: m.RunRequest = Depends(body(m.RunRequest))) -> dict:
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", period):
            raise Invalid("period must be YYYY-MM")
        return svc.close_approve(req.request_id, _id(entity), period)

    @app.post("/fin/v1/journal/{entity}/corrections", dependencies=auth, status_code=201)
    def correction(entity: str, _: str = Depends(andre("journal/corrections")),
                   req: m.Correction = Depends(body(m.Correction))) -> dict:
        return svc.correction(req.request_id, _id(entity), dump(req))

    @app.get("/fin/v1/journal/{entity}/entries", dependencies=auth)
    def journal_entries(entity: str, cursor: int = Query(default=0, ge=0, le=10**9), _: str = Depends(caller())) -> dict:
        return svc.journal_entries(_id(entity), cursor)

    @app.get("/fin/v1/journal/{entity}/trial-balance", dependencies=auth)
    def trial_balance(entity: str, as_of: Optional[str] = Query(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"),
                      _: str = Depends(caller())) -> dict:
        return svc.trial_balance(_id(entity), as_of)

    # --- controls, rules, tax, audit, reconcile ------------------------------------------------------------------------

    @app.get("/fin/v1/controls", dependencies=auth)
    def controls(_: str = Depends(caller())) -> dict:
        return svc.controls_view()

    @app.post("/fin/v1/controls/{control_id}/results", dependencies=auth)
    def control_result(control_id: str, who: str = Depends(andre_or_caller("controls/results", "compliance_38")),
                       req: m.ControlResult = Depends(body(m.ControlResult))) -> dict:
        return svc.record_control_result(who, req.request_id, _id(control_id), dump(req))

    @app.get("/fin/v1/rules", dependencies=auth)
    def rules(_: str = Depends(caller())) -> dict:
        return svc.rules_view()

    @app.post("/fin/v1/rules/proposals", dependencies=auth, status_code=201)
    def rules_propose(_: str = Depends(andre("rules/proposals")),
                      req: m.RuleProposalRequest = Depends(body(m.RuleProposalRequest))) -> dict:
        return svc.create_rule_proposal(req.request_id, req.model_dump(exclude={"request_id"}))

    @app.post("/fin/v1/rules/decisions", dependencies=auth)
    def rules_decide(_: str = Depends(andre("rules/decisions")), req: m.RuleDecisions = Depends(body(m.RuleDecisions))) -> dict:
        return svc.decide_rules(req.request_id, [d.model_dump() for d in req.decisions])

    @app.post("/fin/v1/tax/readiness", dependencies=auth)
    def tax_readiness(_: str = Depends(andre("tax/readiness")), req: m.TaxReadiness = Depends(body(m.TaxReadiness))) -> dict:
        return svc.tax_readiness(req.request_id, dump(req))

    @app.get("/fin/v1/tax/1099/{tax_year}", dependencies=auth)
    def form_1099(tax_year: int, _: str = Depends(andre("tax/1099"))) -> dict:
        if not 2026 <= tax_year <= 2100:
            raise Invalid("tax year out of range")
        return svc.form_1099("andre", tax_year)

    @app.get("/fin/v1/audit/evidence", dependencies=auth)
    def audit_evidence(who: str = Depends(andre("audit/evidence")),
                       limit: int = Query(default=200, ge=1, le=1000),
                       offset: int = Query(default=0, ge=0, le=10_000_000),
                       event_type: Optional[str] = Query(default=None, pattern=r"^[a-z_]{1,64}$")) -> dict:
        """Sweep B-F2 (bizdev R6 M1): every Finance evidence event on the ledger, ``committed`` (named by an anchored
        local log line whose seq and request key its payload carries) or ``attempted`` (recorded first, never
        committed under that id); unanchored evidence = attempted, not done. AEGIS r11 R11-3: Andre's token only (a
        row's rk, event id and payload hash let a reader recompute a hold event's real type)."""
        return svc.audit_evidence(limit, offset, event_type, full=who == "andre")

    @app.get("/fin/v1/audit/export", dependencies=auth)
    def audit(who: str = Depends(andre("audit/export")),           # AEGIS r11 R11-3: Andre's token only
              since: Optional[str] = Query(default=None, max_length=40),
              until: Optional[str] = Query(default=None, max_length=40),
              cursor: int = Query(default=0, ge=0, le=10**12)) -> dict:
        try:
            return svc.audit_export(who, since, until, cursor, full=who == "andre")
        except ValueError:
            raise Invalid("since/until must be RFC 3339 timestamps with offset") from None

    @app.get("/fin/v1/reconcile", dependencies=auth)
    def reconcile_plan(_: str = Depends(andre("reconcile"))) -> dict:
        return svc.reconcile_plan()

    @app.post("/fin/v1/reconcile", dependencies=auth)
    def reconcile(_: str = Depends(andre("reconcile")), req: m.ReconcileRequest = Depends(body(m.ReconcileRequest))) -> dict:
        return svc.reconcile(req.request_id, req.head_sha256, list(req.void_lines), list(req.void_event_ids))

    return app


def build_ports(settings: config_mod.Settings) -> Ports:
    """Production wiring: every port is its fail-closed stand-in except the V&I, Compliance and Legal thin clients,
    each wired only when all three of its FIN_VI_* / FIN_COMPLIANCE_* / FIN_LEGAL_* settings are present, and Stripe
    incoming when FIN_STRIPE_INCOMING=1."""
    ports = Ports()
    if settings.receipt_mail_provider == "resend":
        from receipt_resend_adapter import ResendReceiptMail
        ports.client_mail = ResendReceiptMail(settings.receipt_mail_profile, settings.receipt_mail_key.reveal(),
                                              settings.receipt_mail_deadline)
    if settings.vi_url:
        from clients import HttpVerification
        ports.vi = HttpVerification(settings.vi_url, settings.vi_token, settings.vi_caller_token)
    if settings.compliance_url:
        from clients import HttpCompliance
        ports.compliance = HttpCompliance(settings.compliance_url, settings.compliance_token,
                                          settings.compliance_caller_token)
    if settings.legal_url:
        from clients import HttpLegal
        ports.legal = HttpLegal(settings.legal_url, settings.legal_token, settings.legal_caller_token)
    if settings.stripe_incoming:
        from stripe_incoming import StripeIncoming
        ports.stripe_in = StripeIncoming(settings.stripe_secret_key.reveal(), settings.stripe_webhook_secret.reveal(),
                                         settings.stripe_livemode, settings.stripe_success_url,
                                         settings.stripe_cancel_url)
    return ports


def build_service(settings: config_mod.Settings, clock: Optional[Clock] = None, ports: Optional[Ports] = None,
                  ledger=None, *, require_existing_seed: bool = False) -> Service:
    if type(require_existing_seed) is not bool:
        raise ValueError("require_existing_seed must be boolean")
    clock = clock or SystemClock()
    if ledger is None:
        ledger = (HttpLedgerClient(settings.ledger_url, settings.ledger_token)
                  if settings.ledger_url and settings.ledger_token else UnconfiguredLedgerClient())
    with open(settings.seed_path, "rb") as fh:
        seed_bytes = fh.read()
    expected = settings.seed_sha256 if (settings.allow_unpinned_seed and settings.seed_sha256) else \
        config_mod.PINNED_SEED_SHA256
    lock = settings.data_dir_lock                       # the flock, taken by config.load before the log is opened
    token = lock.claim() if lock is not None else None  # claimed BEFORE the log is built (sweep F-3/E-5 backport)
    try:
        return Service(settings, Recorder(ledger), RecordLog(settings.data_dir), seed_bytes, expected,
                       ports or build_ports(settings), clock, config_mod.PINNED_SEED_SHA256, lock_token=token,
                            require_existing_seed=require_existing_seed)
    except BaseException:
        if lock is not None:
            lock.release_claim(token)
        raise


def _app_from_env() -> FastAPI:
    existing = existing_store_profile()
    settings = config_mod.load()
    return create_app(build_service(settings, require_existing_seed=existing), settings)


app = _app_from_env()


def _ask_key_rights() -> None:
    """Beside the start, never in its way: a Stripe that is slow or down must not keep Finance from starting."""
    try:
        app.state.service.check_stripe_key()
    except Exception as exc:  # noqa: BLE001 - the hourly job asks again
        log.warning("the Stripe key could not be checked at the start: %s", type(exc).__name__)


def main() -> None:
    import serve

    host = os.environ.get("FIN_BIND_ADDR", "127.0.0.1")
    port = int(os.environ.get("FIN_PORT", "8410"))
    threading.Thread(target=_ask_key_rights, daemon=True, name="stripe-key-check").start()
    serve.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
