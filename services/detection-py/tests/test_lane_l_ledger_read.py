"""Lane L: the store ledger client's read of its own department (``HttpLedger.read_events``), which the coupon claim
book (agents/coupon_claims.py) uses to read prior claims. Fail closed on anything but a 200 with a JSON list (C2).
Fake transport only; no network."""

from __future__ import annotations

import json

import httpx
import pytest

from store_connector.config import Secret
from store_connector.ledger import (
    READ_PAGE_MAX,
    HttpLedger,
    LedgerConflict,
    LedgerNotRecorded,
    LedgerUnreadable,
    UnconfiguredLedger,
    ledger_from_env,
)

TOKEN = "t" * 40


def _client(handler, department: str = "rr_store") -> tuple[HttpLedger, list]:
    seen: list = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return HttpLedger("http://ledger.example.com/", Secret(TOKEN), transport=httpx.MockTransport(wrapped),
                      department=department), seen


def test_read_events_asks_for_its_department_after_a_seq_with_the_token():
    page = [{"seq": 4, "kind": "event"}]
    led, seen = _client(lambda r: httpx.Response(200, json=page))
    assert led.read_events(3, 50) == page
    r = seen[0]
    assert r.method == "GET" and r.url.path == "/ledger/entries"
    assert dict(r.url.params) == {"department": "rr_store", "limit": "50", "after_seq": "3"}
    assert r.headers["authorization"] == f"Bearer {TOKEN}"


def test_read_events_from_the_start_sends_no_after_seq():
    led, seen = _client(lambda r: httpx.Response(200, json=[]))
    assert led.read_events(None, READ_PAGE_MAX) == []
    assert dict(seen[0].url.params) == {"department": "rr_store", "limit": str(READ_PAGE_MAX)}


@pytest.mark.parametrize("limit", [0, READ_PAGE_MAX + 1, -1, True, 1.0, "5"])
def test_read_events_refuses_a_bad_limit(limit):
    led, seen = _client(lambda r: httpx.Response(200, json=[]))
    with pytest.raises(ValueError):
        led.read_events(None, limit)
    assert seen == []


def test_read_events_accepts_the_limit_bounds():
    led, _seen = _client(lambda r: httpx.Response(200, json=[]))
    assert led.read_events(None, 1) == [] and led.read_events(0, READ_PAGE_MAX) == []


@pytest.mark.parametrize("after", [-1, True, 1.5, "3"])
def test_read_events_refuses_a_bad_after_seq(after):
    led, seen = _client(lambda r: httpx.Response(200, json=[]))
    with pytest.raises(ValueError):
        led.read_events(after, 10)
    assert seen == []


@pytest.mark.parametrize("response", [
    httpx.Response(500, json=[]), httpx.Response(403, json=[]), httpx.Response(201, json=[]),
    httpx.Response(200, content=b"not json"), httpx.Response(200, json={"entries": []}),
    httpx.Response(200, json="x"),
])
def test_read_events_fails_closed_on_anything_but_a_200_list(response):
    led, seen = _client(lambda r: response)
    with pytest.raises(LedgerUnreadable):
        led.read_events(None, 10)
    assert len(seen) == 1                       # an answer is never retried: only a transport error is


def test_read_events_retries_one_transport_error_then_fails_closed():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("down", request=request)
        return httpx.Response(200, json=[{"seq": 0}])

    led, _ = _client(handler)
    assert led.read_events(None, 10) == [{"seq": 0}]

    def always(request):
        raise httpx.ReadTimeout("slow", request=request)

    led2, seen2 = _client(always)
    with pytest.raises(LedgerUnreadable):
        led2.read_events(None, 10)
    assert len(seen2) == 2


def test_record_maps_409_to_a_conflict_and_sends_its_department():
    led, seen = _client(lambda r: httpx.Response(409, json={}))
    with pytest.raises(LedgerConflict):
        led.record("e1", "rr_coupon_claim", "s1", {"a": 1}, "summary")
    assert len(seen) == 1 and json.loads(seen[0].content)["department"] == "rr_store"
    assert issubclass(LedgerConflict, LedgerNotRecorded)


def test_record_with_a_named_department_and_a_bad_department_is_refused():
    led, seen = _client(lambda r: httpx.Response(201, json={}), department="rr_recheck")
    led.record("e1", "rr_coupon_claim", "s1", {}, "summary")
    assert json.loads(seen[0].content)["department"] == "rr_recheck"
    with pytest.raises(ValueError):
        HttpLedger("http://ledger.example.com", Secret(TOKEN), department="RR")


def test_unconfigured_ledger_cannot_be_read(tmp_path):
    with pytest.raises(LedgerUnreadable):
        UnconfiguredLedger().read_events(None, 10)
    assert isinstance(ledger_from_env({}), UnconfiguredLedger)
    tok = tmp_path / "tok"
    tok.write_text(TOKEN)
    tok.chmod(0o600)
    led = ledger_from_env({"DETECTION_LEDGER_URL": "http://ledger.example.com",
                           "DETECTION_LEDGER_TOKEN_FILE": str(tok)}, department="rr_recheck")
    assert isinstance(led, HttpLedger) and led._department == "rr_recheck"
    assert ledger_from_env({"DETECTION_LEDGER_URL": "http://ledger.example.com",
                            "DETECTION_LEDGER_TOKEN_FILE": str(tok)})._department == "rr_store"


def test_the_page_bound_is_ledger_rusts_max_page():
    """services/ledger-rust/src/bin/server.rs: const MAX_PAGE: usize = 10_000 (C6: the two must agree)."""
    assert READ_PAGE_MAX == 10_000


def test_read_events_never_takes_proxy_settings_from_the_environment(monkeypatch):
    import store_connector.ledger as ledger_mod
    seen = []

    def client(*args, **kwargs):
        seen.append(kwargs.get("trust_env"))
        raise httpx.ConnectError("no network in this test")

    monkeypatch.setattr(ledger_mod.httpx, "Client", client)
    led, _ = _client(lambda r: httpx.Response(200, json=[]))
    with pytest.raises(LedgerUnreadable):
        led.read_events(None, 10)
    assert seen == [False, False]               # both tries, never the environment's proxy settings
