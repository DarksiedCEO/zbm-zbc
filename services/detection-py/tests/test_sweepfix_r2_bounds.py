"""Falcon sweep fixes, round 2 (Dec 11 2026): behaviour tests for the bounds that round-1 mutation left unpinned.

C3-03 (rr_recheck._sync / _fresh): the default page cap is 120 pages; a page cap of 1 is valid; the deadline is
reached at exactly ``end`` (not one read later); a ledger that cannot be read is 503 LEDGER_UNAVAILABLE; a negative
seq in another reader's leading run is never skipped.

C3-01 (store_connector.compliance): the first-attempt / retry decision uses the time left exactly (0 left = no
retry; some left = a retry); the body read stops at exactly ``end``; a transport that cannot carry the deadline is
refused before any request; headers dripped byte by byte are bounded by the deadline; the transport ignores ambient
TLS environment variables; Compliance's DNS gate is reset in a forked child. Loopback and fakes only."""

from __future__ import annotations

import json
import os
import time
import warnings

import httpx
import pytest

import rr_recheck
from store_connector import compliance as C
from store_connector.config import Secret
from store_connector.ledger import LedgerNotRecorded, LedgerUnreadable
from store_connector.reasons import StoreError
from test_sweepfix_c3_compliance_deadline import ALLOW, CLIENT, Loopback, _timed
from test_sweepfix_c3_recheck_sync import CursorOnlyIndex, Scripted, _code, _other_reader_applies, _populate, led  # noqa: F401


# ================================================================ C3-03
def _endless(after, limit):
    return [{"seq": 0 if after is None else after + 1}]


def test_the_default_page_cap_is_120_pages(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    svc = rr_recheck.RecheckService(ledger=Scripted(_endless), monotonic=lambda: 0.0)
    svc._index = CursorOnlyIndex()
    assert _code(svc._sync) == (503, "LEDGER_UNAVAILABLE")
    assert len(svc.ledger.reads) == 120 == rr_recheck.MAX_SYNC_PAGES


def test_a_page_cap_of_one_is_valid_and_reads_one_page(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    svc = rr_recheck.RecheckService(ledger=Scripted(_endless), max_sync_pages=1, monotonic=lambda: 0.0)
    svc._index = CursorOnlyIndex()
    assert _code(svc._sync) == (503, "LEDGER_UNAVAILABLE") and len(svc.ledger.reads) == 1


def test_the_deadline_is_reached_at_exactly_its_end(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    now = [0.0]

    def hook(after, limit):
        now[0] += 1.0
        return _endless(after, limit)

    svc = rr_recheck.RecheckService(ledger=Scripted(hook), sync_deadline_s=3.0, monotonic=lambda: now[0])
    svc._index = CursorOnlyIndex()
    assert _code(svc._sync) == (503, "LEDGER_UNAVAILABLE")
    assert len(svc.ledger.reads) == 3                    # at t == end no 4th read is started


@pytest.mark.parametrize("exc", [LedgerUnreadable, LedgerNotRecorded])
@pytest.mark.parametrize("after_write,tail", [(False, "nothing was stored"), (True, "may be recorded")])
def test_a_ledger_that_cannot_be_read_is_503_ledger_unavailable(exc, after_write, tail):
    def hook(after, limit):
        raise exc("down")

    svc = rr_recheck.RecheckService(ledger=Scripted(hook))
    with pytest.raises(rr_recheck.RecheckError) as e:
        svc._sync(after_write=after_write)
    assert (e.value.http_status, e.value.reason) == (503, "LEDGER_UNAVAILABLE")
    assert e.value.message.startswith("the evidence ledger could not be read; ") and tail in e.value.message


def test_a_negative_seq_in_another_readers_run_is_never_skipped(led):  # noqa: F811
    es = _populate(led, 3)
    svc = None

    def hook(after, limit):
        if after is None:
            _other_reader_applies(svc, es[:2])
            return [dict(es[0], seq=-1), es[2]]
        return []

    svc = rr_recheck.RecheckService(ledger=Scripted(hook))
    assert _code(svc._sync) == (503, "LEDGER_STATE_UNREADABLE")


# ================================================================ C3-01
def _mock(responses, now, deadline_s=5.0, timeout_s=5.0):
    """A client over MockTransport. ``responses`` is a list of callables(req) run one per request."""
    calls = []

    def handler(req):
        calls.append(req)
        return responses[min(len(calls), len(responses)) - 1](req)

    c = C.HttpCompliance("http://compliance.railway.internal:8380", Secret("s" * 40), Secret("c" * 40),
                         transport=httpx.MockTransport(handler), timeout_s=timeout_s, deadline_s=deadline_s,
                         monotonic=lambda: now[0])
    return c, calls


def _fail_at(now, t):
    def first(req):
        now[0] = t
        raise httpx.ConnectError("down", request=req)
    return first


def _allow(req):
    return httpx.Response(200, content=json.dumps(ALLOW).encode())


@pytest.mark.parametrize("t", [5.0, 5.5])
def test_no_retry_once_no_time_is_left(t):
    now = [0.0]
    c, calls = _mock([_fail_at(now, t), _allow], now)
    with pytest.raises(StoreError) as e:
        c.require_allow(CLIENT)
    assert e.value.code == "COMPLIANCE_UNAVAILABLE" and len(calls) == 1


def test_a_retry_with_time_left_still_passes():
    now = [0.0]
    c, calls = _mock([_fail_at(now, 4.5), _allow], now)
    assert c.require_allow(CLIENT)["jurisdiction"] == "US-CA" and len(calls) == 2


def _five_chunk_client(deadline_s):
    body = json.dumps(ALLOW).encode()
    parts = [body[i * len(body) // 5:(i + 1) * len(body) // 5] for i in range(5)]
    now = [0.0]

    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            for p in parts:
                now[0] += 1.0                                     # each chunk arrives one fake second later
                yield p

    c, _ = _mock([lambda req: httpx.Response(200, stream=Stream())], now, deadline_s=deadline_s)
    return c


def test_the_body_read_stops_at_exactly_the_deadline():
    with pytest.raises(StoreError) as e:                          # the 5th chunk arrives at t == end
        _five_chunk_client(5.0).require_allow(CLIENT)
    assert e.value.code == "COMPLIANCE_UNAVAILABLE"
    assert _five_chunk_client(5.5).require_allow(CLIENT)["ruling_id"] == "cmp-rul-abc"   # before end: read whole


class _NoBackendPool:
    pass


class _StubTransport(httpx.BaseTransport):
    used = []

    def __init__(self, *a, **k):
        self._pool = _NoBackendPool()

    def handle_request(self, request):
        _StubTransport.used.append(request)
        return _allow(request)


def test_a_transport_that_cannot_carry_the_deadline_is_refused_before_any_request(monkeypatch):
    _StubTransport.used = []
    monkeypatch.setattr(C.httpx, "HTTPTransport", _StubTransport)
    c = C.HttpCompliance("http://127.0.0.1:9", Secret("s" * 40), Secret("c" * 40))
    with pytest.raises(StoreError) as e:
        c.require_allow(CLIENT)
    assert e.value.code == "COMPLIANCE_UNAVAILABLE" and _StubTransport.used == []


class _HeaderDrip(Loopback):
    def _one(self, c, mode):
        try:
            c.recv(65536)
            for b in b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n" * 1000:
                if self._stop.is_set():
                    break
                c.sendall(bytes([b]))
                time.sleep(self.gap)
        except OSError:
            pass
        finally:
            c.close()


def test_headers_dripped_byte_by_byte_are_bounded_by_the_deadline():
    srv = _HeaderDrip(["x"], gap=0.1)
    try:
        box = _timed(lambda: C.HttpCompliance(srv.url, Secret("s" * 40), Secret("c" * 40), timeout_s=1.0,
                                              deadline_s=1.5).require_allow(CLIENT), 8.0)
    finally:
        srv.close()
    assert "r" in box, "headers dripped byte by byte held the call past 8 s"
    assert isinstance(box["r"], StoreError) and box["r"].code == "COMPLIANCE_UNAVAILABLE"
    assert box["t"] < 1.5 + 1.0


def test_the_transport_ignores_ambient_tls_environment(monkeypatch, tmp_path):
    bad = tmp_path / "empty.pem"
    bad.write_bytes(b"")
    monkeypatch.setenv("SSL_CERT_FILE", str(bad))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    srv = Loopback(["allow"])
    try:
        got = C.HttpCompliance(srv.url, Secret("s" * 40), Secret("c" * 40), timeout_s=2.0,
                               deadline_s=3.0).require_allow(CLIENT)
    finally:
        srv.close()
    assert got["jurisdiction"] == "US-CA"


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork only")
def test_compliances_dns_gate_is_reset_in_a_forked_child():
    slot = C.DNS_GATE.try_take()
    assert slot is not None and C.DNS_GATE.busy >= 1
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pid = os.fork()
        if pid == 0:                                              # the child: only os._exit, never return to pytest
            os._exit(0 if C.DNS_GATE.busy == 0 else 7)
        _, status = os.waitpid(pid, 0)
    finally:
        slot.release()
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
