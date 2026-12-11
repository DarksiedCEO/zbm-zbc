"""Falcon sweep fix C3-01 (class C3, unbounded wait), Dec 11 2026.

Rule: every Compliance request has ONE overall deadline across every phase (connect, headers, each body read) and
both attempts, not only a per-operation timeout. A Compliance that drip-feeds its answer one byte at a time is refused
as COMPLIANCE_UNAVAILABLE within the deadline; a prompt ALLOW still passes through the same deadline plumbing
(store_connector.net.DeadlineBackend). Every server here is a loopback socket on 127.0.0.1 with fake data."""

from __future__ import annotations

import json
import math
import socket
import threading
import time

import pytest

from store_connector.compliance import HttpCompliance
from store_connector.config import Secret
from store_connector.reasons import StoreError

CLIENT = "acme"
ALLOW = {"client_id": CLIENT, "lane": "client", "decision": "ALLOW", "current": True, "ruling_id": "cmp-rul-abc",
         "evaluated_at": "2026-10-30T12:00:00Z", "register_version": 1, "jurisdiction": "US-CA",
         "valid_until": "2027-01-28T12:00:00Z", "reasons": [], "seed_pinned": True}


class Loopback:
    """A loopback HTTP server. ``modes`` is consumed one per connection (the last one repeats):
    "drip" sends headers then one byte every ``gap`` seconds forever; "allow" answers ALLOW at once;
    "silent_headers" accepts and never answers."""

    def __init__(self, modes, gap=0.2):
        self.modes, self.gap, self.connections = list(modes), gap, 0
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(16)
        self.url = f"http://127.0.0.1:{self.srv.getsockname()[1]}"
        self._stop = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            mode = self.modes[min(self.connections, len(self.modes) - 1)]
            self.connections += 1
            threading.Thread(target=self._one, args=(c, mode), daemon=True).start()

    def _one(self, c, mode):
        try:
            c.recv(65536)
            if mode == "allow":
                body = json.dumps(ALLOW).encode()
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                          + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
                return
            if mode == "drip":
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 60000\r\n\r\n")
                while not self._stop.is_set():
                    c.sendall(b" ")
                    time.sleep(self.gap)
            else:                                   # silent_headers
                self._stop.wait(30)
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self._stop.set()
        self.srv.close()


def _timed(fn, limit):
    box = {}

    def run():
        t0 = time.monotonic()
        try:
            box["r"] = fn()
        except Exception as e:  # noqa: BLE001 - reported to the test
            box["r"] = e
        box["t"] = time.monotonic() - t0

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(limit)
    return box


def _client(url, **kw):
    return HttpCompliance(url, Secret("s" * 40), Secret("c" * 40), **kw)


def test_a_one_byte_drip_is_refused_within_the_overall_deadline():
    srv = Loopback(["drip"])
    try:
        box = _timed(lambda: _client(srv.url, timeout_s=1.0, deadline_s=1.5).require_allow(CLIENT), 8.0)
    finally:
        srv.close()
    assert "r" in box, "still waiting at 8 s: the Compliance call has no overall deadline"
    assert isinstance(box["r"], StoreError) and box["r"].code == "COMPLIANCE_UNAVAILABLE"
    assert box["t"] < 1.5 + 1.0                      # the deadline plus scheduling slack, never 2 x per-op x n


def test_the_default_deadline_is_both_attempts_timeouts_so_the_sweep_probe_is_bounded():
    srv = Loopback(["drip"])
    try:
        box = _timed(lambda: _client(srv.url, timeout_s=1.0).require_allow(CLIENT), 8.0)
    finally:
        srv.close()
    assert isinstance(box.get("r"), StoreError) and box["r"].code == "COMPLIANCE_UNAVAILABLE"
    assert box["t"] < 2.0 + 1.0


def test_both_attempts_share_one_deadline():
    # First connection drips past the deadline; the second would answer ALLOW at once. One deadline across both
    # attempts: the retry gets no fresh budget, so the answer is UNAVAILABLE, never a late ALLOW.
    srv = Loopback(["drip", "allow"])
    try:
        box = _timed(lambda: _client(srv.url, timeout_s=5.0, deadline_s=1.0).require_allow(CLIENT), 8.0)
    finally:
        srv.close()
    assert isinstance(box.get("r"), StoreError) and box["r"].code == "COMPLIANCE_UNAVAILABLE"
    assert box["t"] < 1.0 + 1.0


def test_a_server_that_never_answers_is_bounded_by_the_deadline_not_two_timeouts():
    srv = Loopback(["silent_headers"])
    try:
        box = _timed(lambda: _client(srv.url, timeout_s=5.0, deadline_s=1.0).require_allow(CLIENT), 8.0)
    finally:
        srv.close()
    assert isinstance(box.get("r"), StoreError) and box["r"].code == "COMPLIANCE_UNAVAILABLE"
    assert box["t"] < 1.0 + 1.0


def test_a_prompt_allow_passes_through_the_deadline_plumbing_on_loopback():
    srv = Loopback(["allow"])
    try:
        got = _client(srv.url, timeout_s=2.0, deadline_s=3.0).require_allow(CLIENT)
    finally:
        srv.close()
    assert got == {"ruling_id": "cmp-rul-abc", "jurisdiction": "US-CA"}


def test_a_5xx_then_allow_still_retries_inside_the_deadline():
    class Seq(Loopback):
        def _one(self, c, mode):
            if mode == "503":
                try:
                    c.recv(65536)
                    c.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                finally:
                    c.close()
                return
            super()._one(c, mode)

    srv = Seq(["503", "allow"])
    try:
        got = _client(srv.url, timeout_s=2.0, deadline_s=3.0).require_allow(CLIENT)
    finally:
        srv.close()
    assert got["jurisdiction"] == "US-CA" and srv.connections == 2


def test_the_deadline_is_measured_on_the_injected_clock_between_body_chunks():
    # With an injected transport (tests) the backend is not ours, so the body loop checks the clock itself.
    import httpx

    now = [0.0]

    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(100):
                now[0] += 1.0                         # each chunk takes one fake second
                yield b" "

    def handler(req):
        return httpx.Response(200, stream=Stream())

    c = _client("http://compliance.railway.internal:8380", transport=httpx.MockTransport(handler),
                timeout_s=1.0, deadline_s=5.0, monotonic=lambda: now[0])
    with pytest.raises(StoreError) as e:
        c.require_allow(CLIENT)
    assert e.value.code == "COMPLIANCE_UNAVAILABLE"
    assert now[0] <= 6.0                             # stopped at the deadline, the second attempt got nothing


@pytest.mark.parametrize("bad", [0, -1.0, math.nan, math.inf, True, "5"])
def test_an_invalid_deadline_is_refused_at_construction(bad):
    with pytest.raises(ValueError):
        _client("http://127.0.0.1:1", deadline_s=bad)


@pytest.mark.parametrize("bad", [0, -1.0, math.nan, math.inf, True])
def test_an_invalid_per_operation_timeout_is_refused_at_construction(bad):
    with pytest.raises(ValueError):
        _client("http://127.0.0.1:1", timeout_s=bad)


def test_the_internal_resolver_keeps_the_store_resolver_strict():
    # The Compliance URL is operator-set (loopback / *.railway.internal / https). Its resolver may connect to those;
    # the store connector's default resolver still refuses every literal and non-public address.
    import httpcore

    from store_connector.net import Resolver

    with pytest.raises(httpcore.ConnectError):
        Resolver()("127.0.0.1", 443, 1.0)
    with pytest.raises(httpcore.ConnectError):
        Resolver(resolve=lambda h, p: ["10.0.0.5"])("x.myshopify.com", 443, 1.0)
    assert Resolver(allow_internal=True)("127.0.0.1", 443, 1.0) == ["127.0.0.1"]
    assert Resolver(resolve=lambda h, p: ["fd12::1", "fd12::1"], allow_internal=True)(
        "c.railway.internal", 80, 1.0) == ["fd12::1"]
    with pytest.raises(httpcore.ConnectTimeout):
        Resolver(allow_internal=True)("127.0.0.1", 443, 0.0)
