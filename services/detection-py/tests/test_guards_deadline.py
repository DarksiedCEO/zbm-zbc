"""zbm_guards C3 rules (falcon doctrine, Dec 11 2026): every external call has an OVERALL deadline.

Rules first (falcon section 1); revised after the Falcon sweep so the block is built on the store connector's
``net.DeadlineBackend`` (one deadline mechanism in the repo). The hostile servers are local (127.0.0.1,
tests/_drip_server.py), reached as ``drip.test`` through a ``StaticResolver``; no live service is called. Timing
margins are generous for shared CI runners but far below what a per-operation timeout allows against a drip (the
planted-bug test shows the gap).
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections.abc import Iterator

import httpcore
import httpx
import pytest

from _drip_server import DripServer
from store_connector import net
from zbm_guards import deadline as dl
from zbm_guards.deadline import (DEFAULT_MAX_BYTES, MAX_DEADLINE_S, MAX_MAX_BYTES, BoundedResponse, Deadline,
                                 DeadlineExceeded, ResponseTooLarge, StaticResolver, abounded_request,
                                 bounded_request)

DEADLINE = 0.5
SLACK = 0.4          # scheduling slack on a shared runner; a per-op timeout overshoots by seconds, not by this
RES = StaticResolver({"drip.test": ["127.0.0.1"]})


def _get(srv: DripServer, deadline, **kw) -> BoundedResponse:
    return bounded_request("GET", srv.named_url, deadline=deadline, resolver=RES, **kw)


def _mock(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


# ---- rule 1: the deadline covers every phase, measured against a 1-byte drip -----------------------------------

@pytest.mark.parametrize("mode", [{"drip_head": False}, {"drip_head": True}, {"silent": True}],
                         ids=["body-drip", "head-drip", "silent"])
def test_overall_deadline_holds_against_a_hostile_server(mode):
    with DripServer(body_len=400, interval=0.02, **mode) as srv:
        t0 = time.monotonic()
        with pytest.raises(DeadlineExceeded):
            _get(srv, DEADLINE)
        took = time.monotonic() - t0
        assert DEADLINE - 0.05 <= took < DEADLINE + SLACK, took
        assert srv.requests_seen == 1
        assert srv.bytes_sent < 400          # structural: the client hung up long before the drip could finish


def test_planted_per_operation_timeout_overruns_the_deadline():
    """C7: the bug class is real. A plain per-operation timeout equal to the deadline does not stop a drip."""
    with DripServer(body_len=60, interval=0.02) as srv, httpx.Client(timeout=DEADLINE, trust_env=False) as c:
        t0 = time.monotonic()
        r = c.get(srv.url)
        took = time.monotonic() - t0
    assert r.status_code == 200 and len(r.content) == 60
    assert took > DEADLINE + 0.3, took      # finished well past the "deadline" without any error


def test_the_socket_backend_is_the_store_connectors(monkeypatch):
    seen = []
    real = net.DeadlineBackend

    class Spy(real):
        def __init__(self, *a, **kw):
            seen.append((a, kw))
            super().__init__(*a, **kw)
    monkeypatch.setattr(dl, "DeadlineBackend", Spy)
    d = Deadline(3.0)
    with DripServer(body_len=3, interval=0.0) as srv:
        assert _get(srv, d).content == b"xxx"
    ((args, kw),) = seen
    assert args == (d.now, d.end) and kw == {"resolver": RES}       # the guarded clock (round 2, p102)


def test_default_resolver_is_the_store_connector_policy():
    """Default: net.Resolver (DNS inside the deadline, public addresses only, no literals): loopback is refused."""
    with DripServer(body_len=3, interval=0.0) as srv:
        with pytest.raises(httpx.ConnectError):
            bounded_request("GET", srv.url, deadline=2.0)
        assert srv.requests_seen == 0


def test_fails_closed_without_the_backend_seam(monkeypatch):
    class NoSeam(httpx.HTTPTransport):
        def __init__(self, **kw):
            super().__init__(**kw)
            self._pool = object()
    monkeypatch.setattr(dl.httpx, "HTTPTransport", NoSeam)
    with pytest.raises(RuntimeError):
        bounded_request("GET", "http://drip.test/", deadline=1.0, resolver=RES)


def test_transport_reads_no_environment(monkeypatch):
    seen = {}
    real = httpx.HTTPTransport

    class Rec(real):
        def __init__(self, **kw):
            seen.update(kw)
            super().__init__(**kw)
    monkeypatch.setattr(dl.httpx, "HTTPTransport", Rec)
    with DripServer(body_len=1, interval=0.0) as srv:
        _get(srv, 2.0)
    assert seen == {"trust_env": False}


def test_deadline_message_never_carries_the_url():
    with DripServer(body_len=400, interval=0.02) as srv:
        with pytest.raises(DeadlineExceeded) as e:
            bounded_request("GET", srv.named_url + "?token=tok_SECRET", deadline=0.2, resolver=RES)
    assert "SECRET" not in str(e.value) and "drip.test" not in str(e.value)
    assert isinstance(e.value, TimeoutError)


# ---- rule 2: StaticResolver ---------------------------------------------------------------------------------------

def test_static_resolver_maps_configured_hosts_only():
    r = StaticResolver({"Ledger.Internal": ["10.0.0.5", "fd00::5"]})
    assert r("ledger.internal", 80, 1.0) == ["10.0.0.5", "fd00::5"]
    assert r("LEDGER.internal", 80, 1.0) == ["10.0.0.5", "fd00::5"]
    with pytest.raises(httpcore.ConnectError):
        r("other.internal", 80, 1.0)
    with pytest.raises(httpcore.ConnectTimeout):
        r("ledger.internal", 80, 0.0)
    with pytest.raises(httpcore.ConnectTimeout):
        r("ledger.internal", 80, -1.0)
    assert r("ledger.internal", 80, 0.001) == ["10.0.0.5", "fd00::5"]


@pytest.mark.parametrize("hosts", [{}, {"h": []}, {"h": "10.0.0.1"}, {"h": ["ledger.example.com"]}, {"": ["1.1.1.1"]},
                                   {"h": [10]}, {1: ["10.0.0.1"]}])
def test_static_resolver_refuses_bad_tables(hosts):
    with pytest.raises(ValueError):
        StaticResolver(hosts)


def test_unconfigured_host_is_refused_before_connecting():
    with DripServer(body_len=3, interval=0.0) as srv:
        with pytest.raises(httpx.ConnectError):
            bounded_request("GET", f"http://other.test:{srv.port}/", deadline=2.0, resolver=RES)
        assert srv.requests_seen == 0


# ---- rule 3: success path, size cap -------------------------------------------------------------------------------

def test_fast_answer_is_returned_whole():
    with DripServer(body_len=5, interval=0.0) as srv:
        r = _get(srv, 3.0)
    assert isinstance(r, BoundedResponse)
    assert r.status_code == 200 and r.content == b"xxxxx" and r.headers["content-length"] == "5"


def test_response_is_immutable():
    r = BoundedResponse(200, httpx.Headers(), b"x")
    with pytest.raises(AttributeError):
        r.content = b"y"    # type: ignore[misc]
    assert not hasattr(r, "__dict__")


def test_post_body_and_headers_pass_through_and_redirects_are_not_followed():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"], seen["h"] = request.content, request.headers.get("x-test")
        return httpx.Response(307, headers={"location": "http://elsewhere.example.com/"}, content=b"ok")
    r = bounded_request("POST", "http://ledger.example.com/events", deadline=2.0, content=b'{"a":1}',
                        headers={"x-test": "1"}, transport=_mock(handler))
    assert r.status_code == 307 and r.content == b"ok" and seen == {"body": b'{"a":1}', "h": "1"}


def test_size_cap_is_enforced_and_inclusive():
    with DripServer(body_len=10, interval=0.0) as srv:
        assert _get(srv, 3.0, max_bytes=10).content == b"x" * 10
        with pytest.raises(ResponseTooLarge):
            _get(srv, 3.0, max_bytes=9)


class _Stream(httpx.SyncByteStream):
    def __init__(self, n: int, gap: float) -> None:
        self.n, self.gap, self.produced, self.closed = n, gap, 0, False

    def __iter__(self) -> Iterator[bytes]:
        for _ in range(self.n):
            time.sleep(self.gap)
            self.produced += 1
            yield b"y"

    def close(self) -> None:
        self.closed = True


def test_deadline_is_checked_between_chunks_on_a_transport_that_ignores_timeouts():
    stream = _Stream(100, 0.02)
    t0 = time.monotonic()
    with pytest.raises(DeadlineExceeded):
        bounded_request("GET", "http://store.example.com/", deadline=0.3,
                        transport=_mock(lambda r: httpx.Response(200, stream=stream)))
    assert time.monotonic() - t0 < 0.3 + SLACK
    assert stream.closed and stream.produced < 100


def test_reading_stops_at_the_cap_and_the_stream_is_closed():
    stream = _Stream(1000, 0.0)
    with pytest.raises(ResponseTooLarge):
        bounded_request("GET", "http://store.example.com/", deadline=5.0, max_bytes=5,
                        transport=_mock(lambda r: httpx.Response(200, stream=stream)))
    assert stream.produced == 6 and stream.closed


# ---- rule 4: argument rules ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [0, -1, 0.0, MAX_DEADLINE_S + 0.001, math.inf, math.nan, True, "1", None])
def test_deadline_seconds_must_be_finite_positive_and_bounded(bad):
    with pytest.raises(ValueError):
        Deadline(bad)


def test_deadline_limits_inclusive():
    assert Deadline(MAX_DEADLINE_S).seconds == MAX_DEADLINE_S
    assert Deadline(1).seconds == 1


@pytest.mark.parametrize("bad", [0, -1, MAX_MAX_BYTES + 1, True, 1.5, "10"])
def test_max_bytes_bounds(bad):
    with pytest.raises(ValueError):
        bounded_request("GET", "http://x.example.com/", deadline=1.0, max_bytes=bad,
                        transport=_mock(lambda r: httpx.Response(200)))


def test_max_bytes_limits_inclusive_and_default():
    assert DEFAULT_MAX_BYTES == 8 * 1024 * 1024 and MAX_MAX_BYTES == 256 * 1024 * 1024
    tr = _mock(lambda r: httpx.Response(200, content=b"z"))
    assert bounded_request("GET", "http://x.example.com/", deadline=1.0, max_bytes=1, transport=tr).content == b"z"
    assert bounded_request("GET", "http://x.example.com/", deadline=1.0, max_bytes=MAX_MAX_BYTES,
                           transport=tr).content == b"z"


def test_a_per_request_timeout_argument_is_refused():
    with pytest.raises(TypeError):
        bounded_request("GET", "http://x.example.com/", deadline=1.0, timeout=30,
                        transport=_mock(lambda r: httpx.Response(200)))


# ---- rule 5: one Deadline is a budget shared across calls and retries --------------------------------------------

class _Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def test_deadline_object_counts_down_on_its_clock():
    clk = _Clock()
    d = Deadline(2.0, clock=clk)
    assert d.clock is clk and d.end == 102.0
    assert d.remaining() == 2.0 and not d.expired()
    d.check()
    clk.t += 1.5
    assert d.remaining() == 0.5 and not d.expired()
    clk.t += 0.5
    assert d.remaining() == 0.0 and d.expired()
    with pytest.raises(DeadlineExceeded):
        d.check()


def test_an_expired_deadline_never_sends():
    clk = _Clock()
    d = Deadline(1.0, clock=clk)
    clk.t += 1.0
    calls = []
    with DripServer(body_len=5, interval=0.0) as srv:
        with pytest.raises(DeadlineExceeded):
            _get(srv, d)
        assert srv.requests_seen == 0
    with pytest.raises(DeadlineExceeded):           # also on a transport with an empty answer
        bounded_request("GET", "http://x.example.com/", deadline=d,
                        transport=_mock(lambda r: calls.append(1) or httpx.Response(204)))
    assert calls == []


def test_a_shared_deadline_bounds_a_retry_loop_overall():
    d = Deadline(0.6)
    attempts = 0
    t0 = time.monotonic()
    with DripServer(body_len=400, interval=0.02) as srv:
        with pytest.raises(DeadlineExceeded):
            while True:          # a naive retry loop: the shared budget, not the loop, ends it
                attempts += 1
                try:
                    _get(srv, d)
                except DeadlineExceeded:
                    if d.expired():
                        raise
    assert time.monotonic() - t0 < 0.6 + SLACK and attempts >= 1


# ---- rule 6: async path, same guarantee --------------------------------------------------------------------------

@pytest.mark.parametrize("mode", [{"drip_head": False}, {"drip_head": True}, {"silent": True}],
                         ids=["body-drip", "head-drip", "silent"])
def test_async_overall_deadline(mode):
    async def go() -> float:
        async with httpx.AsyncClient(trust_env=False, timeout=10.0) as c:
            t0 = time.monotonic()
            with pytest.raises(DeadlineExceeded):
                await abounded_request(c, "GET", srv.url, deadline=DEADLINE)
            return time.monotonic() - t0
    with DripServer(body_len=400, interval=0.02, **mode) as srv:
        took = asyncio.run(go())
    assert DEADLINE - 0.05 <= took < DEADLINE + SLACK, took


def test_async_success_size_cap_and_argument_rules():
    async def go() -> None:
        async with httpx.AsyncClient(trust_env=False, timeout=10.0) as c:
            r = await abounded_request(c, "GET", srv.url, deadline=3.0)
            assert r.status_code == 200 and r.content == b"x" * 10
            assert (await abounded_request(c, "GET", srv.url, deadline=3.0, max_bytes=10)).content == b"x" * 10
            with pytest.raises(ResponseTooLarge):
                await abounded_request(c, "GET", srv.url, deadline=3.0, max_bytes=9)
            with pytest.raises(TypeError):
                await abounded_request(c, "GET", srv.url, deadline=3.0, timeout=5)
            with pytest.raises(ValueError):
                await abounded_request(c, "GET", srv.url, deadline=3.0, max_bytes=0)
            clk = _Clock()
            d = Deadline(1.0, clock=clk)
            clk.t += 2
            with pytest.raises(DeadlineExceeded):
                await abounded_request(c, "GET", srv.url, deadline=d)
    with DripServer(body_len=10, interval=0.0) as srv:
        asyncio.run(go())
        assert srv.requests_seen == 3


class _AStream(httpx.AsyncByteStream):
    def __init__(self, n: int, gap: float) -> None:
        self.n, self.gap, self.produced, self.closed = n, gap, 0, False

    async def __aiter__(self):
        for _ in range(self.n):
            await asyncio.sleep(self.gap)
            self.produced += 1
            yield b"y"

    async def aclose(self) -> None:
        self.closed = True


def test_async_deadline_checked_between_chunks_and_stream_closed():
    stream = _AStream(100, 0.02)

    async def go() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10.0) as c:
            with pytest.raises(DeadlineExceeded):
                await abounded_request(c, "GET", "http://store.example.com/", deadline=0.3)
    t0 = time.monotonic()
    asyncio.run(go())
    assert time.monotonic() - t0 < 0.3 + SLACK
    assert stream.closed and stream.produced < 100


def test_async_reading_stops_at_the_cap():
    stream = _AStream(1000, 0.0)

    async def go() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10.0) as c:
            with pytest.raises(ResponseTooLarge):
                await abounded_request(c, "GET", "http://store.example.com/", deadline=5.0, max_bytes=5)
    asyncio.run(go())
    assert stream.produced == 6 and stream.closed


# ---- rule 7: no lock is held across the wait (the guidance, demonstrated) ----------------------------------------

def _worker(lock: threading.Lock, srv: DripServer, hold_across_wait: bool, waiting: threading.Event,
            out: dict) -> None:
    if hold_across_wait:                    # the planted bug: global lock held across the external call
        with lock:
            waiting.set()
            try:
                _get(srv, 0.6)
            except DeadlineExceeded:
                out["result"] = "deadline"
        return
    with lock:                              # 1. reserve under the lock (fast, in-memory only)
        out["reserved"] = True
    waiting.set()
    try:                                    # 2. wait with NO lock held, under an overall deadline
        _get(srv, 0.6)
    except DeadlineExceeded:
        out["result"] = "deadline"
    with lock:                              # 3. commit (or release the reservation) under the lock again
        out["committed"] = True


def _other_thread_gets_the_lock(hold_across_wait: bool) -> tuple[bool, dict]:
    lock = threading.Lock()
    waiting = threading.Event()
    out: dict = {}
    with DripServer(body_len=400, interval=0.02) as srv:
        t = threading.Thread(target=_worker, args=(lock, srv, hold_across_wait, waiting, out))
        t.start()
        assert waiting.wait(5)
        time.sleep(0.1)                         # the worker is now inside the wait
        got = lock.acquire(timeout=0.2)
        if got:
            lock.release()
        t.join(5)
        assert not t.is_alive()
    return got, out


def test_lock_is_not_held_across_the_wait():
    got, out = _other_thread_gets_the_lock(hold_across_wait=False)
    assert got, "another thread could not take the lock while the call was waiting"
    assert out == {"reserved": True, "result": "deadline", "committed": True}


def test_planted_lock_across_wait_is_detected():
    got, out = _other_thread_gets_the_lock(hold_across_wait=True)
    assert not got and out == {"result": "deadline"}


def test_proxy_settings_in_the_environment_are_ignored(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(var, "http://proxy.invalid:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    calls = []
    r = bounded_request("GET", "http://x.example.com/", deadline=2.0,
                        transport=_mock(lambda req: calls.append(1) or httpx.Response(200, content=b"ok")))
    assert r.content == b"ok" and calls == [1]       # the call went to our transport, not to an env proxy
