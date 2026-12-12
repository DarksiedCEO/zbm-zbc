"""C2 unhandled error: known dependency, store and ledger errors never leak a 500 (ADR 0056).

``install_error_boundary(app, rules)`` registers one exception handler per ``ErrorRule`` plus a catch-all:

- an exception that is an instance of a rule's ``exc_type`` (the most specific rule wins, by the exception's MRO)
  answers the rule's status with ``{"detail": ...}``. The status and detail are the rule's fixed values, or, when
  the rule names them, the exception's own ``status_attr`` / ``detail_method`` results, which are checked when the
  error is answered: a status outside 4xx/503 (a 502, a 500, a non-int) becomes the rule's status, and a detail that
  is not short printable ASCII text (or a small dict of it) becomes the rule's fixed detail. Never the message;
- the catch-all also maps known errors that reach it from outside the routes: raised in ``@app.middleware`` or a
  pure ASGI middleware, or wrapped in an ``ExceptionGroup`` (leaves depth first: when every leaf is known, the first
  leaf's rule answers; otherwise the group is unknown);
- anything else answers 500 ``{"detail": "internal error"}``: no traceback, type or message;
- ``HTTPException``, request validation (422) and successful answers are untouched;
- mounted Starlette/FastAPI sub-apps get the same boundary (they have their own error handling): those mounted
  before install at install, those mounted later when the app builds its middleware stack (first request).

A rule's status must be 4xx or 503. The handlers log the exception's TYPE, the status, the method and the route
TEMPLATE, never the message. Starlette re-raises an unknown error after the 500 is sent, so the server log keeps its
traceback; the client never sees it.

Install refuses a debug app, an app that has already served, a second install, duplicate rule types, overriding an
existing handler for a rule type, and an existing handler for a SUBCLASS of a rule type (it would shadow the rule).

Staying in force (red team on 465b214, p30): Starlette reads ``debug`` and the handler table once, when it builds the
middleware stack on the first request. Install wraps that build: it first gives the boundary to any Starlette sub-app
mounted after install, then runs ``verify_error_boundary``, so debug switched on later, a later catch-all, a replaced
or removed rule handler, a later handler that shadows a rule, or a late sub-app the boundary cannot be installed on
make the app refuse to serve (the server answers a plain 500, no traceback) instead of leaking. Call ``verify_error_boundary(app)`` in a startup check or a test to see the same verdict as an exception.
After the stack is built, Starlette ignores changes to ``debug`` and to the handler table.

Not covered (the status line is already sent): an error in a background task (it runs after the answer) and an
error raised by a streaming body after its first chunk. A raw ASGI app mounted inside the app is covered by the
parent's catch-all.
"""

from __future__ import annotations

import logging
import threading
import weakref
from builtins import BaseExceptionGroup     # explicit: the repo's lint targets pre-3.11 names
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Final

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Host, Mount

__all__ = ["DEPENDENCY_RULES", "UNHANDLED_DETAIL", "BoundaryMisuse", "ErrorRule", "detection_py_rules",
           "install_error_boundary", "verify_error_boundary"]

UNHANDLED_DETAIL: Final = "internal error"
_DETAIL_MAX: Final = 200
_DETAIL_KEYS_MAX: Final = 4
_log = logging.getLogger("zbm_guards.boundary")
_INSTALL_LOCK = threading.Lock()


class BoundaryMisuse(ValueError):
    """An error rule or an app state that would let the bug class back in."""


def _ascii_text(v: object, limit: int = _DETAIL_MAX) -> bool:
    return type(v) is str and 1 <= len(v) <= limit and all(" " <= ch <= "~" for ch in v)


def _public_name(v: object) -> bool:
    return type(v) is str and v.isidentifier() and not v.startswith("_")


@dataclass(frozen=True, slots=True)
class ErrorRule:
    exc_type: type[Exception]
    status: int
    detail: str
    retry_after_s: int | None = None
    status_attr: str | None = None
    detail_method: str | None = None

    def __post_init__(self) -> None:
        if not (isinstance(self.exc_type, type) and issubclass(self.exc_type, Exception)
                and self.exc_type is not Exception):
            raise BoundaryMisuse("exc_type must be a specific Exception subclass (the boundary handles the rest)")
        if type(self.status) is not int or not (400 <= self.status <= 499 or self.status == 503):
            raise BoundaryMisuse("status must be a 4xx int or 503")
        if not _ascii_text(self.detail):
            raise BoundaryMisuse(f"detail must be 1..{_DETAIL_MAX} printable ASCII characters")
        if self.retry_after_s is not None:
            if type(self.retry_after_s) is not int or not 1 <= self.retry_after_s <= 3600:
                raise BoundaryMisuse("retry_after_s must be an int in 1..3600")
            if self.status != 503:
                raise BoundaryMisuse("retry_after_s goes with 503 only")
        for name in (self.status_attr, self.detail_method):
            if name is not None and not _public_name(name):
                raise BoundaryMisuse("status_attr and detail_method must be public attribute names")


DEPENDENCY_RULES: Final[tuple[ErrorRule, ...]] = (
    ErrorRule(httpx.TimeoutException, 503, "a dependency did not answer in time"),
    ErrorRule(httpx.TransportError, 503, "a dependency could not be reached"),
    ErrorRule(TimeoutError, 503, "an operation did not finish within its deadline"),
    ErrorRule(ConnectionError, 503, "a dependency connection failed"),
)


def detection_py_rules() -> tuple[ErrorRule, ...]:
    """DEPENDENCY_RULES plus detection-py's store and ledger errors (imported here, on call, not at module load).

    An escaped ``StoreError`` answers its own ``http_status`` and closed ``detail()`` (ADR 0020's reason table);
    its 502 codes answer 503 (coordinator ruling on the round-1 question, Dec 11 2026).
    """
    from store_connector.ledger import LedgerNotRecorded
    from store_connector.reasons import StoreError
    return (*DEPENDENCY_RULES,
            ErrorRule(StoreError, 503, "the store or a store dependency is unavailable", status_attr="http_status",
                      detail_method="detail"),
            ErrorRule(LedgerNotRecorded, 503, "the evidence ledger is unavailable"))


def _detail_ok(v: object) -> bool:
    if isinstance(v, str):
        return _ascii_text(v)
    return (type(v) is dict and 1 <= len(v) <= _DETAIL_KEYS_MAX
            and all(_ascii_text(k, 64) and _ascii_text(x) for k, x in v.items()))


def _answer(rule: ErrorRule, exc: BaseException) -> tuple[int, Any]:
    status: int = rule.status
    detail: Any = rule.detail
    if rule.status_attr is not None:
        try:
            got = getattr(exc, rule.status_attr)
        except Exception:  # noqa: BLE001 - a broken attribute falls back to the rule's status
            got = None
        if type(got) is int and (400 <= got <= 499 or got == 503):
            status = got
    if rule.detail_method is not None:
        try:
            got = getattr(exc, rule.detail_method)()
        except Exception:  # noqa: BLE001 - a broken method falls back to the rule's detail
            got = None
        if _detail_ok(got):
            detail = got
    return status, detail


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", "<unmatched>")


def _respond(rule: ErrorRule, exc: BaseException, request: Request) -> Response:
    status, detail = _answer(rule, exc)
    _log.warning("error boundary: %s -> %d on %s %s", type(exc).__name__, status, request.method,
                 _route_template(request))
    headers = {"Retry-After": str(rule.retry_after_s)} if rule.retry_after_s is not None and status == 503 else None
    return JSONResponse({"detail": detail}, status_code=status, headers=headers)


def _rule_for(exc: BaseException, by_type: dict[type, ErrorRule]) -> ErrorRule | None:
    for cls in type(exc).__mro__:
        if cls in by_type:
            return by_type[cls]
    return None


def _leaves(exc: BaseException) -> Iterator[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        for inner in exc.exceptions:
            yield from _leaves(inner)
    else:
        yield exc


Handler = Callable[[Request, Exception], Awaitable[Response]]


def _rule_handler(rule: ErrorRule) -> Handler:
    async def handle(request: Request, exc: Exception) -> Response:
        return _respond(rule, exc, request)
    return handle


def _catch_all(by_type: dict[type, ErrorRule]) -> Handler:
    async def handle(request: Request, exc: Exception) -> Response:
        leaves = list(_leaves(exc))
        rules = [_rule_for(leaf, by_type) for leaf in leaves]
        if leaves and all(r is not None for r in rules):
            return _respond(rules[0], leaves[0], request)       # type: ignore[arg-type]
        _log.error("error boundary: unhandled %s -> 500 on %s %s", type(exc).__name__, request.method,
                   _route_template(request))
        return JSONResponse({"detail": UNHANDLED_DETAIL}, status_code=500)
    return handle


@dataclass(frozen=True, slots=True)
class _Installed:
    rules: tuple[ErrorRule, ...]
    handlers: dict[type, Handler]
    catch_all: Handler
    build: Callable[[], Any]


_REGISTRY: weakref.WeakKeyDictionary[Starlette, _Installed] = weakref.WeakKeyDictionary()


def _mounted(app: Starlette) -> Iterator[Starlette]:
    for route in app.routes:
        if isinstance(route, (Mount, Host)) and isinstance(route.app, Starlette):
            yield route.app


def _install(app: Starlette, got: tuple[ErrorRule, ...]) -> None:
    if app in _REGISTRY:
        raise BoundaryMisuse("the error boundary is already installed on this app")
    if app.debug:
        raise BoundaryMisuse("refusing a debug app: debug mode returns tracebacks whatever the handler")
    if app.middleware_stack is not None:
        raise BoundaryMisuse("install before the app serves its first request; later handlers are ignored")
    types = [r.exc_type for r in got]
    taken = set(app.exception_handlers)
    if Exception in taken or 500 in taken:
        raise BoundaryMisuse("the app already has a catch-all handler")
    for key in taken:
        if isinstance(key, type) and key in types:
            raise BoundaryMisuse(f"the app already has a handler for {key.__name__}")
        if isinstance(key, type) and any(issubclass(key, t) for t in types):
            raise BoundaryMisuse(f"the app has a handler for {key.__name__}, a subclass of a rule type: it would "
                                 "shadow the rule")
    for sub in _mounted(app):
        if sub not in _REGISTRY:
            _install(sub, got)
    by_type = {r.exc_type: r for r in got}
    handlers: dict[type, Handler] = {}
    for rule in got:
        handlers[rule.exc_type] = _rule_handler(rule)
        app.add_exception_handler(rule.exc_type, handlers[rule.exc_type])
    catch_all = _catch_all(by_type)
    app.add_exception_handler(Exception, catch_all)
    original = app.build_middleware_stack

    def guarded_build() -> Any:
        with _INSTALL_LOCK:                 # sub-apps mounted after install are covered now, before the first request
            for sub in _mounted(app):
                if sub not in _REGISTRY:
                    _install(sub, got)
        verify_error_boundary(app)          # raises: the app refuses to serve rather than serve without the boundary
        return original()

    app.build_middleware_stack = guarded_build      # type: ignore[method-assign]
    _REGISTRY[app] = _Installed(got, handlers, catch_all, guarded_build)
    app.state.zbm_error_boundary = got


def install_error_boundary(app: Starlette, rules: Iterable[ErrorRule] = DEPENDENCY_RULES) -> tuple[ErrorRule, ...]:
    """Register the boundary on ``app`` (FastAPI or Starlette) and its mounted sub-apps before it serves."""
    got = tuple(rules)
    if not all(isinstance(r, ErrorRule) for r in got):
        raise BoundaryMisuse("rules must be ErrorRule instances")
    types = [r.exc_type for r in got]
    if len(set(types)) != len(types):
        raise BoundaryMisuse("two rules for the same exception type")
    with _INSTALL_LOCK:
        _install(app, got)
    return got


def verify_error_boundary(app: Starlette) -> None:
    """Raise ``BoundaryMisuse`` unless the boundary on ``app`` (and its mounted sub-apps) is still in force."""
    inst = _REGISTRY.get(app)
    if inst is None:
        raise BoundaryMisuse("the error boundary is not installed on this app")
    if app.debug:
        raise BoundaryMisuse("debug is on: Starlette would return tracebacks")
    h = app.exception_handlers
    if h.get(Exception) is not inst.catch_all or 500 in h:
        raise BoundaryMisuse("the catch-all handler was replaced")
    for exc_type, fn in inst.handlers.items():
        if h.get(exc_type) is not fn:
            raise BoundaryMisuse(f"the handler for {exc_type.__name__} was replaced or removed")
    for key in h:
        if (isinstance(key, type) and key is not Exception and key not in inst.handlers
                and any(issubclass(key, t) for t in inst.handlers)):
            raise BoundaryMisuse(f"a handler for {key.__name__} shadows a rule")
    if app.__dict__.get("build_middleware_stack") is not inst.build:
        raise BoundaryMisuse("the boundary's build check was removed")
    for sub in _mounted(app):
        if sub not in _REGISTRY:
            raise BoundaryMisuse("a sub-app mounted after install has no boundary")
        verify_error_boundary(sub)
