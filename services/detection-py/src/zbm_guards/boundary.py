"""C2 unhandled error: known dependency, store and ledger errors never leak a 500 (ADR 0056).

``install_error_boundary(app, rules)`` registers one exception handler per ``ErrorRule`` plus a last-resort handler:

- a raised exception that is an instance of a rule's ``exc_type`` (the most specific registered class wins, by the
  exception's MRO) answers ``rule.status`` with ``{"detail": rule.detail}``; the detail is fixed text from the rule,
  never the exception's message;
- any other exception answers 500 ``{"detail": "internal error"}``: no traceback, no exception type, no message;
- ``HTTPException``, request validation (422) and successful answers are untouched.

A rule's status must be 4xx or 503, so a rule cannot itself reintroduce a 500 or 502. The handlers log the
exception's TYPE, the status, the method and the route TEMPLATE (``/stores/{client_id}/status``, not the URL), never
the message, at WARNING (rules) and ERROR (unknown). Starlette re-raises an unknown error after the 500 is sent, so
the server log still gets its traceback; the client never does.

Install refuses: a debug app (Starlette returns a traceback page in debug mode whatever the handler), an app that
has already served (its middleware stack is built; new handlers would be ignored), a second install, duplicate
rule types, and overriding a handler the app already has.

Not covered: an error raised after a streaming response has started (the status line is already sent).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Final

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

__all__ = ["DEPENDENCY_RULES", "UNHANDLED_DETAIL", "BoundaryMisuse", "ErrorRule", "detection_py_rules",
           "install_error_boundary"]

UNHANDLED_DETAIL: Final = "internal error"
_DETAIL_MAX: Final = 200
_log = logging.getLogger("zbm_guards.boundary")


class BoundaryMisuse(ValueError):
    """An error rule or an install that would let the bug class back in."""


@dataclass(frozen=True, slots=True)
class ErrorRule:
    exc_type: type[Exception]
    status: int
    detail: str
    retry_after_s: int | None = None

    def __post_init__(self) -> None:
        if not (isinstance(self.exc_type, type) and issubclass(self.exc_type, Exception)
                and self.exc_type is not Exception):
            raise BoundaryMisuse("exc_type must be a specific Exception subclass (the boundary handles the rest)")
        if type(self.status) is not int or not (400 <= self.status <= 499 or self.status == 503):
            raise BoundaryMisuse("status must be a 4xx int or 503")
        if (type(self.detail) is not str or not 1 <= len(self.detail) <= _DETAIL_MAX
                or not all(" " <= ch <= "~" for ch in self.detail)):
            raise BoundaryMisuse(f"detail must be 1..{_DETAIL_MAX} printable ASCII characters")
        if self.retry_after_s is not None:
            if type(self.retry_after_s) is not int or not 1 <= self.retry_after_s <= 3600:
                raise BoundaryMisuse("retry_after_s must be an int in 1..3600")
            if self.status != 503:
                raise BoundaryMisuse("retry_after_s goes with 503 only")


DEPENDENCY_RULES: Final[tuple[ErrorRule, ...]] = (
    ErrorRule(httpx.TimeoutException, 503, "a dependency did not answer in time"),
    ErrorRule(httpx.TransportError, 503, "a dependency could not be reached"),
    ErrorRule(TimeoutError, 503, "an operation did not finish within its deadline"),
    ErrorRule(ConnectionError, 503, "a dependency connection failed"),
)


def detection_py_rules() -> tuple[ErrorRule, ...]:
    """DEPENDENCY_RULES plus detection-py's store and ledger errors (imported here, on call, not at module load)."""
    from store_connector.ledger import LedgerNotRecorded
    from store_connector.reasons import StoreError
    return (*DEPENDENCY_RULES,
            ErrorRule(StoreError, 503, "the store or a store dependency is unavailable"),
            ErrorRule(LedgerNotRecorded, 503, "the evidence ledger is unavailable"))


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", "<unmatched>")


Handler = Callable[[Request, Exception], Awaitable[Response]]


def _rule_handler(rule: ErrorRule) -> Handler:
    headers = {"Retry-After": str(rule.retry_after_s)} if rule.retry_after_s is not None else None

    async def handle(request: Request, exc: Exception) -> Response:
        _log.warning("error boundary: %s -> %d on %s %s", type(exc).__name__, rule.status, request.method,
                     _route_template(request))
        return JSONResponse({"detail": rule.detail}, status_code=rule.status, headers=headers)
    return handle


async def _unhandled(request: Request, exc: Exception) -> Response:
    _log.error("error boundary: unhandled %s -> 500 on %s %s", type(exc).__name__, request.method,
               _route_template(request))
    return JSONResponse({"detail": UNHANDLED_DETAIL}, status_code=500)


def install_error_boundary(app: Starlette, rules: Iterable[ErrorRule] = DEPENDENCY_RULES) -> tuple[ErrorRule, ...]:
    """Register the boundary on ``app`` (FastAPI or Starlette) before it serves. Returns the installed rules."""
    if app.debug:
        raise BoundaryMisuse("refusing a debug app: debug mode returns tracebacks whatever the handler")
    if app.middleware_stack is not None:
        raise BoundaryMisuse("install before the app serves its first request; later handlers are ignored")
    if hasattr(app.state, "zbm_error_boundary"):
        raise BoundaryMisuse("the error boundary is already installed on this app")
    got = tuple(rules)
    if not all(isinstance(r, ErrorRule) for r in got):
        raise BoundaryMisuse("rules must be ErrorRule instances")
    types = [r.exc_type for r in got]
    if len(set(types)) != len(types):
        raise BoundaryMisuse("two rules for the same exception type")
    taken = set(app.exception_handlers)
    if Exception in taken or 500 in taken or taken & set(types):
        raise BoundaryMisuse("the app already has a handler for one of these exceptions")
    for rule in got:
        app.add_exception_handler(rule.exc_type, _rule_handler(rule))
    app.add_exception_handler(Exception, _unhandled)
    app.state.zbm_error_boundary = got
    return got
