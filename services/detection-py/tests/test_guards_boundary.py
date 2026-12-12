"""zbm_guards C2 rules (falcon doctrine, Dec 11 2026): a dependency, store or ledger error never leaks a 500.

Written before the implementation (falcon section 1). Every app here is a throwaway FastAPI app; detection-py's own
``api.app`` is NOT changed by this lane (adoption comes after the red team).
"""

from __future__ import annotations

import logging

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from store_connector.ledger import LedgerNotRecorded
from store_connector.reasons import StoreError
from zbm_guards.boundary import (DEPENDENCY_RULES, UNHANDLED_DETAIL, BoundaryMisuse, ErrorRule, detection_py_rules,
                                 install_error_boundary)
from zbm_guards.deadline import DeadlineExceeded

SECRET = "tok_SECRET_555-0199_customer@example.com"


class _Body(BaseModel):
    n: int


def _app(rules=None, *, debug: bool = False) -> FastAPI:
    app = FastAPI(debug=debug)

    @app.get("/raise/{kind}")
    def raise_kind(kind: str):
        errors = {
            "store": StoreError("STORE_UNAVAILABLE"),
            "store-409": StoreError("NOT_CONNECTED"),
            "ledger": LedgerNotRecorded(f"ledger down {SECRET}"),
            "deadline": DeadlineExceeded(f"deadline {SECRET}"),
            "httpx-timeout": httpx.ReadTimeout(f"read timeout {SECRET}"),
            "httpx-connect": httpx.ConnectError(f"connect {SECRET}"),
            "timeout": TimeoutError(SECRET),
            "conn": ConnectionResetError(SECRET),
            "unknown": RuntimeError(f"boom {SECRET}"),
            "keyerror": KeyError(SECRET),
            "http-418": HTTPException(status_code=418, detail="teapot"),
        }
        raise errors[kind]

    def dep_that_fails() -> None:
        raise LedgerNotRecorded(SECRET)

    @app.get("/dep", dependencies=[Depends(dep_that_fails)])
    def dep_route():
        return {"ok": True}

    @app.post("/body")
    def body(b: _Body):
        return {"n": b.n}

    @app.get("/ok")
    def ok():
        return {"ok": True}

    if rules is not None:
        install_error_boundary(app, rules)
    return app


@pytest.fixture
def client():
    return TestClient(_app(detection_py_rules()), raise_server_exceptions=False)


def _no_leak(r: httpx.Response) -> None:
    text = r.text
    assert SECRET not in text and "Traceback" not in text and "File \"" not in text
    assert "RuntimeError" not in text and "KeyError" not in text and "boom" not in text


# ---- rule 1: known dependency/store/ledger errors map to 4xx/503 with a fixed generic detail ---------------------

@pytest.mark.parametrize("kind", ["ledger", "deadline", "httpx-timeout", "httpx-connect", "timeout", "conn"])
def test_known_errors_are_503_with_a_fixed_detail(client, kind):
    r = client.get(f"/raise/{kind}")
    assert r.status_code == 503, (kind, r.status_code, r.text)
    body = r.json()
    assert set(body) == {"detail"} and isinstance(body["detail"], str) and body["detail"]
    _no_leak(r)


def test_store_errors_answer_their_own_status_and_closed_detail(client):
    """Round 2 (coordinator ruling on Q1): an escaped StoreError answers its own status; 502 codes answer 503."""
    r = client.get("/raise/store")                    # STORE_UNAVAILABLE: 502 in ADR 0020
    assert r.status_code == 503 and r.json() == {"detail": StoreError("STORE_UNAVAILABLE").detail()}
    r = client.get("/raise/store-409")                # NOT_CONNECTED
    assert r.status_code == 409 and r.json() == {"detail": StoreError("NOT_CONNECTED").detail()}
    _no_leak(r)


def test_details_are_the_rules_text_exactly(client):
    by_type = {r.exc_type: r.detail for r in detection_py_rules()}
    assert client.get("/raise/ledger").json() == {"detail": by_type[LedgerNotRecorded]}
    assert client.get("/raise/httpx-timeout").json() == {"detail": by_type[httpx.TimeoutException]}
    assert client.get("/raise/httpx-connect").json() == {"detail": by_type[httpx.TransportError]}
    assert client.get("/raise/deadline").json() == {"detail": by_type[TimeoutError]}
    assert client.get("/raise/conn").json() == {"detail": by_type[ConnectionError]}


def test_most_specific_rule_wins():
    rules = (ErrorRule(TimeoutError, 503, "generic timeout"), ErrorRule(DeadlineExceeded, 404, "deadline"))
    c = TestClient(_app(rules), raise_server_exceptions=False)
    assert c.get("/raise/deadline").json() == {"detail": "deadline"} and c.get("/raise/deadline").status_code == 404
    assert c.get("/raise/timeout").json() == {"detail": "generic timeout"}


def test_retry_after_is_sent_only_when_the_rule_sets_it():
    rules = (ErrorRule(LedgerNotRecorded, 503, "ledger unavailable", retry_after_s=7),
             ErrorRule(StoreError, 503, "store unavailable"))
    c = TestClient(_app(rules), raise_server_exceptions=False)
    assert c.get("/raise/ledger").headers["retry-after"] == "7"
    assert "retry-after" not in c.get("/raise/store").headers


def test_errors_raised_in_a_dependency_are_covered(client):
    r = client.get("/dep")
    assert r.status_code == 503
    _no_leak(r)


# ---- rule 2: an unknown route error is still handled: generic 500, no traceback, no exception text --------------

@pytest.mark.parametrize("kind", ["unknown", "keyerror"])
def test_unknown_error_is_a_generic_500_without_traceback(client, kind):
    r = client.get(f"/raise/{kind}")
    assert r.status_code == 500
    assert r.json() == {"detail": UNHANDLED_DETAIL}
    assert r.headers["content-type"].startswith("application/json")
    _no_leak(r)


def test_without_the_boundary_the_unknown_error_is_not_json(  # C7: the boundary is what makes the 500 clean
        ):
    c = TestClient(_app(None), raise_server_exceptions=False)
    r = c.get("/raise/unknown")
    assert r.status_code == 500 and r.text == "Internal Server Error"
    r2 = c.get("/raise/ledger")
    assert r2.status_code == 500        # the bug class: a ledger error leaks as a 500 without the boundary


def test_logs_name_the_type_and_route_template_never_the_message(client, caplog):
    with caplog.at_level(logging.DEBUG, logger="zbm_guards.boundary"):
        client.get("/raise/ledger")
        client.get("/raise/unknown")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "LedgerNotRecorded" in text and "RuntimeError" in text and "/raise/{kind}" in text
    assert SECRET not in text and "boom" not in text
    assert all(r.exc_info is None for r in caplog.records)


# ---- rule 3: the boundary leaves everything else alone -----------------------------------------------------------

def test_http_exceptions_validation_and_success_are_unchanged(client):
    assert client.get("/raise/http-418").status_code == 418
    assert client.get("/raise/http-418").json() == {"detail": "teapot"}
    assert client.get("/ok").json() == {"ok": True}
    r = client.post("/body", json={"n": "x"})
    assert r.status_code == 422
    assert client.post("/body", json={"n": 3}).json() == {"n": 3}


# ---- rule 4: misuse is refused at install time, so the class cannot be reintroduced ------------------------------

@pytest.mark.parametrize("status", [500, 502, 504, 200, 302, 399, 600, 499 + 1])
def test_rule_status_must_be_4xx_or_503(status):
    with pytest.raises(BoundaryMisuse):
        ErrorRule(StoreError, status, "x")


@pytest.mark.parametrize("status", [400, 404, 409, 422, 429, 499, 503])
def test_allowed_statuses(status):
    assert ErrorRule(StoreError, status, "fine").status == status


@pytest.mark.parametrize("bad", [True, 503.0, "503"])
def test_rule_status_must_be_a_real_int(bad):
    with pytest.raises(BoundaryMisuse):
        ErrorRule(StoreError, bad, "x")


@pytest.mark.parametrize("detail", ["", "x" * 201, "line\nbreak", "tab\there", "café", 5, None])
def test_rule_detail_must_be_short_printable_ascii(detail):
    with pytest.raises(BoundaryMisuse):
        ErrorRule(StoreError, 503, detail)


def test_rule_detail_limits_are_inclusive():
    assert ErrorRule(StoreError, 503, "x" * 200).detail == "x" * 200
    assert ErrorRule(StoreError, 503, "~ !").detail == "~ !"


@pytest.mark.parametrize("exc", [Exception, BaseException, KeyboardInterrupt, int, "StoreError", None])
def test_rule_type_must_be_a_specific_exception_class(exc):
    with pytest.raises(BoundaryMisuse):
        ErrorRule(exc, 503, "x")


@pytest.mark.parametrize("retry", [0, -1, 3601, True, 1.5])
def test_retry_after_bounds(retry):
    with pytest.raises(BoundaryMisuse):
        ErrorRule(StoreError, 503, "x", retry_after_s=retry)


def test_retry_after_limits_inclusive_and_only_with_503():
    assert ErrorRule(StoreError, 503, "x", retry_after_s=1).retry_after_s == 1
    assert ErrorRule(StoreError, 503, "x", retry_after_s=3600).retry_after_s == 3600
    with pytest.raises(BoundaryMisuse):
        ErrorRule(StoreError, 429, "x", retry_after_s=5)


def test_install_refuses_debug_mode_which_would_return_tracebacks():
    with pytest.raises(BoundaryMisuse):
        _app(DEPENDENCY_RULES, debug=True)


def test_install_refuses_duplicates_non_rules_and_double_install():
    with pytest.raises(BoundaryMisuse):
        _app((ErrorRule(StoreError, 503, "a"), ErrorRule(StoreError, 409, "b")))
    with pytest.raises(BoundaryMisuse):
        _app(((StoreError, 503, "a"),))
    app = _app(DEPENDENCY_RULES)
    with pytest.raises(BoundaryMisuse):
        install_error_boundary(app, ())


def test_install_refuses_to_override_an_existing_handler():
    app = FastAPI()

    async def mine(request, exc):   # pragma: no cover - never called
        raise AssertionError
    app.add_exception_handler(StoreError, mine)
    with pytest.raises(BoundaryMisuse):
        install_error_boundary(app, (ErrorRule(StoreError, 503, "x"),))
    app2 = FastAPI()
    app2.add_exception_handler(Exception, mine)
    with pytest.raises(BoundaryMisuse):
        install_error_boundary(app2, ())
    app3 = FastAPI()
    app3.add_exception_handler(500, mine)
    with pytest.raises(BoundaryMisuse):
        install_error_boundary(app3, ())


def test_install_refuses_an_app_that_already_served():
    app = FastAPI()

    @app.get("/x")
    def x():
        return {}
    TestClient(app).get("/x")       # builds the middleware stack; handlers added now would be ignored
    with pytest.raises(BoundaryMisuse):
        install_error_boundary(app, DEPENDENCY_RULES)


def test_install_returns_and_records_the_rules():
    app = FastAPI()
    got = install_error_boundary(app, DEPENDENCY_RULES)
    assert got == DEPENDENCY_RULES and app.state.zbm_error_boundary == DEPENDENCY_RULES


def test_default_rule_sets_are_all_503():
    assert {r.status for r in DEPENDENCY_RULES} == {503}
    rules = detection_py_rules()
    assert {r.exc_type for r in rules} >= {StoreError, LedgerNotRecorded, TimeoutError, httpx.TransportError,
                                           httpx.TimeoutException, ConnectionError}
    assert {r.status for r in rules} == {503}
    assert rules[:len(DEPENDENCY_RULES)] == DEPENDENCY_RULES


def test_default_install_covers_dependency_errors():
    app = _app(None)
    install_error_boundary(app)
    c = TestClient(app, raise_server_exceptions=False)
    assert c.get("/raise/httpx-timeout").status_code == 503
    assert c.get("/raise/ledger").status_code == 500 and c.get("/raise/ledger").json() == {"detail": UNHANDLED_DETAIL}


def test_error_rule_is_immutable_and_slotted():
    r = ErrorRule(StoreError, 503, "x")
    with pytest.raises(AttributeError):
        r.status = 500      # type: ignore[misc]
    assert not hasattr(r, "__dict__")
