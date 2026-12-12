"""Round 2 rules for zbm_guards.boundary, from the red team on 465b214. Rules first.

- rt-blackout (p20): known errors raised in middleware, in an ExceptionGroup or in a mounted sub-app now answer
  their rule; background tasks and streaming bodies cannot (the status is already sent) and are pinned as limits.
- rt-usurper (p30): debug switched on later, a later catch-all, or a handler that shadows a rule are caught when
  the middleware stack is built (the first request): the app refuses to serve instead of leaking. Install refuses
  an existing handler for a subclass of a rule type. ``verify_error_boundary`` checks all of it on demand.
- coordinator ruling (Q1): an escaped StoreError answers its own http_status and closed detail; 502 becomes 503.
- rt-splitsecond info (p80): concurrent installs on one app: exactly one succeeds.
"""

from __future__ import annotations

import secrets
import threading
from builtins import ExceptionGroup     # explicit: the repo's lint targets pre-3.11 names

import httpx
import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Route

from store_connector.ledger import LedgerNotRecorded
from store_connector.reasons import REASONS, StoreError
from zbm_guards.boundary import (UNHANDLED_DETAIL, BoundaryMisuse, ErrorRule, detection_py_rules,
                                 install_error_boundary, verify_error_boundary)

CANARY = "canary-" + secrets.token_hex(6)


def _client(app) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def _base_app() -> FastAPI:
    app = FastAPI()

    @app.get("/store/{code}")
    def store(code: str):
        raise StoreError(code)

    @app.get("/boom")
    def boom():
        raise RuntimeError(CANARY)

    @app.get("/timeout")
    def timeout():
        raise httpx.ConnectTimeout(CANARY)

    @app.get("/ok")
    def ok():
        return {"ok": True}
    return app


# ---- Q1: StoreError answers its own status and closed detail -------------------------------------------------------

@pytest.mark.parametrize("code", sorted(REASONS))
def test_store_error_answers_its_own_status_and_closed_detail(code):
    app = _base_app()
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get(f"/store/{code}")
    want = REASONS[code][0]
    assert r.status_code == (503 if want == 502 else want), (code, r.status_code)
    assert r.json() == {"detail": {"reason": code, "message": REASONS[code][1]}}


class _Odd(Exception):
    def __init__(self, status, detail) -> None:
        super().__init__(CANARY)
        self.status_value, self.detail_value = status, detail

    @property
    def http_status(self):
        return self.status_value

    def detail(self):
        return self.detail_value


ODD_RULE = ErrorRule(_Odd, 503, "fallback detail", status_attr="http_status", detail_method="detail")


@pytest.mark.parametrize("status,detail,want_status,want_detail", [
    (409, "fine", 409, "fine"),
    (500, "fine", 503, "fine"),
    (502, "fine", 503, "fine"),
    (504, "fine", 503, "fine"),
    (True, "fine", 503, "fine"),
    ("409", "fine", 503, "fine"),
    (429, {"reason": "R", "message": "m"}, 429, {"reason": "R", "message": "m"}),
    (409, "café", 409, "fallback detail"),
    (409, "x" * 201, 409, "fallback detail"),
    (409, {"reason": 5}, 409, "fallback detail"),
    (409, {f"k{i}": "v" for i in range(5)}, 409, "fallback detail"),
    (409, None, 409, "fallback detail"),
    (409, {"a\nb": "v"}, 409, "fallback detail"),
])
def test_dynamic_status_and_detail_are_validated_at_answer_time(status, detail, want_status, want_detail):
    app = FastAPI()

    @app.get("/odd")
    def odd():
        raise _Odd(status, detail)
    install_error_boundary(app, (ODD_RULE,))
    r = _client(app).get("/odd")
    assert r.status_code == want_status and r.json() == {"detail": want_detail} and CANARY not in r.text


def test_a_detail_method_that_raises_falls_back():
    class Bad(Exception):
        http_status = 409

        def detail(self):
            raise RuntimeError(CANARY)
    app = FastAPI()

    @app.get("/bad")
    def bad():
        raise Bad()
    install_error_boundary(app, (ErrorRule(Bad, 503, "fixed", status_attr="http_status", detail_method="detail"),))
    r = _client(app).get("/bad")
    assert r.status_code == 409 and r.json() == {"detail": "fixed"}


@pytest.mark.parametrize("kw", [{"status_attr": ""}, {"status_attr": "not an identifier"}, {"detail_method": "a.b"},
                                {"status_attr": 5}, {"detail_method": "_private"}])
def test_dynamic_names_must_be_plain_public_identifiers(kw):
    with pytest.raises(BoundaryMisuse):
        ErrorRule(StoreError, 503, "x", **kw)


# ---- p20: middleware, ExceptionGroup and sub-apps are covered -----------------------------------------------------

def test_known_errors_from_http_middleware_are_mapped():
    app = _base_app()

    @app.middleware("http")
    async def mw(request, call_next):
        if request.url.path == "/mw":
            raise StoreError("STORE_UNAVAILABLE")
        return await call_next(request)
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get("/mw")
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "STORE_UNAVAILABLE"


def test_known_errors_from_pure_asgi_middleware_are_mapped():
    app = _base_app()

    class Mw:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http" and scope["path"] == "/asgi":
                raise LedgerNotRecorded(CANARY)
            await self.inner(scope, receive, send)
    app.add_middleware(Mw)
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get("/asgi")
    assert r.status_code == 503 and r.json() == {"detail": "the evidence ledger is unavailable"}
    assert _client(app).get("/ok").json() == {"ok": True}


@pytest.mark.parametrize("group,want", [
    (lambda: ExceptionGroup("g", [StoreError("NOT_CONNECTED")]), 409),
    (lambda: ExceptionGroup("g", [ExceptionGroup("inner", [LedgerNotRecorded(CANARY)])]), 503),
    (lambda: ExceptionGroup("g", [LedgerNotRecorded(CANARY), StoreError("NOT_CONNECTED")]), 503),
    (lambda: ExceptionGroup("g", [StoreError("NOT_CONNECTED"), RuntimeError(CANARY)]), 500),
    (lambda: ExceptionGroup("g", [RuntimeError(CANARY)]), 500),
])
def test_exception_groups_are_unwrapped(group, want):
    app = FastAPI()

    @app.get("/g")
    def g():
        raise group()
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get("/g")
    assert r.status_code == want and CANARY not in r.text
    if want == 500:
        assert r.json() == {"detail": UNHANDLED_DETAIL}


def test_groups_answer_the_first_known_leaf_depth_first():
    app = FastAPI()

    @app.get("/g")
    def g():
        raise ExceptionGroup("g", [ExceptionGroup("a", [StoreError("NOT_SYNCED")]), LedgerNotRecorded("x")])
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get("/g")
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "NOT_SYNCED"


def _sub() -> FastAPI:
    sub = FastAPI()

    @sub.get("/x")
    def x():
        raise StoreError("STORE_UNAVAILABLE")
    return sub


def test_mounted_sub_apps_get_the_boundary_at_install():
    app = _base_app()
    app.mount("/sub", _sub())
    star = Starlette(routes=[Route("/y", lambda request: (_ for _ in ()).throw(LedgerNotRecorded(CANARY)))])
    app.mount("/star", star)
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get("/sub/x")
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "STORE_UNAVAILABLE"
    r = _client(app).get("/star/y")
    assert r.status_code == 503 and CANARY not in r.text
    verify_error_boundary(app)


def test_a_sub_app_mounted_after_install_is_covered_at_the_first_request():
    """p20: the wiring note said "install right after app = FastAPI(...)"; a later mount must still be covered."""
    app = _base_app()
    install_error_boundary(app, detection_py_rules())
    app.mount("/late", _sub())
    with pytest.raises(BoundaryMisuse, match="mounted"):          # before the first request it is not yet in force
        verify_error_boundary(app)
    r = _client(app).get("/late/x")
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "STORE_UNAVAILABLE"
    verify_error_boundary(app)


def test_a_late_sub_app_that_cannot_take_the_boundary_stops_the_app_serving():
    app = _base_app()
    install_error_boundary(app, detection_py_rules())
    sub = _sub()

    async def leaky(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=500)
    sub.add_exception_handler(Exception, leaky)
    app.mount("/late", sub)
    r = _client(app).get("/ok")
    assert r.status_code == 500 and r.text in ("", "Internal Server Error")      # TestClient sends an empty body


# ---- limits, pinned (C5): background tasks and streaming cannot change a status already sent ----------------------

def test_limit_background_task_errors_cannot_change_the_answer():
    app = FastAPI()

    def task():
        raise LedgerNotRecorded(CANARY)

    @app.get("/bg")
    def bg(tasks: BackgroundTasks):
        tasks.add_task(task)
        return {"recorded": True}
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get("/bg")
    assert r.status_code == 200 and r.json() == {"recorded": True} and CANARY not in r.text


def test_limit_streaming_errors_after_the_first_chunk_cannot_change_the_status():
    app = FastAPI()

    def gen():
        yield b"partial"
        raise StoreError("STORE_UNAVAILABLE")

    @app.get("/stream")
    def stream():
        return StreamingResponse(gen())
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get("/stream")
    assert r.status_code == 200 and CANARY not in r.text


# ---- p30: takeover after install is caught when the stack is built ------------------------------------------------

def test_debug_switched_on_after_install_refuses_to_serve_without_leaking():
    app = _base_app()
    install_error_boundary(app, detection_py_rules())
    app.debug = True
    with pytest.raises(BoundaryMisuse, match="debug"):
        verify_error_boundary(app)
    r = _client(app).get("/boom")
    assert r.status_code == 500 and CANARY not in r.text and "Traceback" not in r.text


def test_a_later_catch_all_refuses_to_serve_without_leaking():
    app = _base_app()
    install_error_boundary(app, detection_py_rules())

    @app.exception_handler(Exception)
    async def leaky(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=500)
    with pytest.raises(BoundaryMisuse, match="catch-all"):
        verify_error_boundary(app)
    r = _client(app).get("/boom")
    assert r.status_code == 500 and CANARY not in r.text


@pytest.mark.parametrize("key", [httpx.TimeoutException, httpx.ConnectTimeout, StoreError])
def test_a_later_handler_for_a_rule_type_or_its_subclass_refuses_to_serve(key):
    app = _base_app()
    install_error_boundary(app, detection_py_rules())

    async def mine(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=500)
    app.add_exception_handler(key, mine)
    with pytest.raises(BoundaryMisuse, match="shadows|replaced"):
        verify_error_boundary(app)
    r = _client(app).get("/timeout")
    assert r.status_code == 500 and CANARY not in r.text


def test_install_refuses_an_existing_handler_for_a_subclass_of_a_rule_type():
    app = _base_app()

    async def old(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=500)
    app.add_exception_handler(httpx.ConnectTimeout, old)
    with pytest.raises(BoundaryMisuse, match="subclass"):
        install_error_boundary(app, detection_py_rules())


def test_an_existing_handler_for_a_superclass_is_fine():
    app = _base_app()

    async def old(request, exc):            # pragma: no cover - the more specific rule wins
        return JSONResponse({"error": "os"}, status_code=500)
    app.add_exception_handler(OSError, old)
    install_error_boundary(app, detection_py_rules())
    assert _client(app).get("/timeout").status_code == 503


def test_verify_passes_on_an_intact_app_and_refuses_an_unprotected_one():
    app = _base_app()
    with pytest.raises(BoundaryMisuse, match="not installed"):
        verify_error_boundary(app)
    install_error_boundary(app, detection_py_rules())
    verify_error_boundary(app)
    assert _client(app).get("/ok").json() == {"ok": True}
    verify_error_boundary(app)                # still in force after serving


def test_a_removed_rule_handler_is_caught():
    app = _base_app()
    install_error_boundary(app, detection_py_rules())
    del app.exception_handlers[StoreError]
    with pytest.raises(BoundaryMisuse, match="replaced"):
        verify_error_boundary(app)


def test_a_failing_build_never_falls_back_to_a_debug_page():
    app = _base_app()
    install_error_boundary(app, detection_py_rules())
    app.debug = True
    for _ in range(3):                         # every request keeps refusing; nothing is cached half-built
        r = _client(app).get("/ok")
        assert r.status_code == 500 and r.text in ("", "Internal Server Error")
    app.debug = False
    assert _client(app).get("/ok").json() == {"ok": True}


# ---- p80: concurrent installs ---------------------------------------------------------------------------------------

def test_concurrent_installs_on_one_app_succeed_once():
    for _ in range(10):
        app = _base_app()
        ok, refused = [], []
        barrier = threading.Barrier(12)

        def go() -> None:
            barrier.wait()
            try:
                install_error_boundary(app, detection_py_rules())
                ok.append(1)
            except BoundaryMisuse:
                refused.append(1)
        threads = [threading.Thread(target=go) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(ok) == 1 and len(refused) == 11


# ---- added after the round-2 mutation run (897a90e) ---------------------------------------------------------------

@pytest.mark.parametrize("detail,ok", [({"a": "1", "b": "2", "c": "3", "d": "4"}, True), ({"k": "v"}, True),
                                       ({}, False), ({"k" * 64: "v"}, True), ({"k" * 65: "v"}, False)])
def test_dict_detail_bounds(detail, ok):
    app = FastAPI()

    @app.get("/odd")
    def odd():
        raise _Odd(409, detail)
    install_error_boundary(app, (ODD_RULE,))
    assert _client(app).get("/odd").json() == {"detail": detail if ok else "fallback detail"}


@pytest.mark.parametrize("status,want", [(400, 400), (499, 499), (399, 503), (500, 503), (401, 401)])
def test_dynamic_status_bounds(status, want):
    app = FastAPI()

    @app.get("/odd")
    def odd():
        raise _Odd(status, "fine")
    install_error_boundary(app, (ODD_RULE,))
    assert _client(app).get("/odd").status_code == want


def test_sub_apps_are_protected_from_install_time_and_verify_reaches_them():
    app = _base_app()
    sub = _sub()
    app.mount("/sub", sub)
    install_error_boundary(app, detection_py_rules())
    verify_error_boundary(app)                 # before any request: the sub-app already has it
    verify_error_boundary(sub)
    sub.debug = True
    with pytest.raises(BoundaryMisuse, match="debug"):
        verify_error_boundary(app)


def test_a_raw_asgi_mount_is_covered_by_the_parents_catch_all():
    app = _base_app()

    async def raw(scope, receive, send):
        raise LedgerNotRecorded(CANARY)
    app.mount("/raw", raw)
    install_error_boundary(app, detection_py_rules())
    r = _client(app).get("/raw/x")
    assert r.status_code == 503 and CANARY not in r.text


def test_a_later_500_handler_or_a_removed_build_check_is_caught():
    app = _base_app()
    install_error_boundary(app, detection_py_rules())

    async def mine(request, exc):           # pragma: no cover - never called
        raise AssertionError
    app.add_exception_handler(500, mine)
    with pytest.raises(BoundaryMisuse, match="catch-all"):
        verify_error_boundary(app)
    app2 = _base_app()
    install_error_boundary(app2, detection_py_rules())
    del app2.build_middleware_stack
    with pytest.raises(BoundaryMisuse, match="build check"):
        verify_error_boundary(app2)


def test_a_second_install_is_refused():
    app = _base_app()
    install_error_boundary(app, detection_py_rules())
    with pytest.raises(BoundaryMisuse):
        install_error_boundary(app, detection_py_rules())


def test_an_existing_handler_for_a_rule_type_is_refused_by_name():
    app = _base_app()

    async def mine(request, exc):           # pragma: no cover - never called
        raise AssertionError
    app.add_exception_handler(StoreError, mine)
    with pytest.raises(BoundaryMisuse, match="StoreError"):
        install_error_boundary(app, detection_py_rules())
