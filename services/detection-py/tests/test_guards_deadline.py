"""zbm_guards C3 rules (falcon doctrine, Dec 11 2026): every external call has an OVERALL deadline.

Written before the implementation (falcon section 1). The hostile servers are local (127.0.0.1, tests/_drip_server.py);
no live service is called. Timing margins are generous for shared CI runners but far below what a per-operation
timeout allows against a drip (the planted-bug test shows the gap).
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
from zbm_guards import deadline as dl
from zbm_guards.deadline import (DEFAULT_MAX_BYTES, MAX_DEADLINE_S, MAX_MAX_BYTES, BoundedResponse, Deadline,
                                 DeadlineExceeded, DeadlineMisuse, ResponseTooLarge, abounded_request,
                                 bounded_request, deadline_client)

DEADLINE = 0.5
SLACK = 0.4          # scheduling slack on a shared runner; a per-op timeout overshoots by seconds, not by this


def _client() -> httpx.Client:
    return deadline_client(follow_redirects=False)


def _mock(handler) -> httpx.Client:
    return deadline_client(transport=httpx.MockTransport(handler))


# ---- rule 1: the deadline covers every phase, measured against a 1-byte drip -----------------------------------

@pytest.mark.parametrize("mode", [{"drip_head": False}, {"drip_head": True}, {"silent": True}],
                         ids=["body-drip", "head-drip", "silent"])
def test_overall_deadline_holds_against_a_hostile_server(mode):
    with DripServer(body_len=400, interval=0.02, **mode) as srv, _client() as c:
        t0 = time.monotonic()
        with pytest.raises(DeadlineExceeded):
            bounded_request(c, "GET", srv.url, deadline=DEADLINE)
        took = time.monotonic() - t0
        assert DEADLINE - 0.05 <= took < DEADLINE + SLACK, took
        assert srv.requests_seen == 1


def test_planted_per_operation_timeout_overruns_the_deadline():
    """C7: the bug class is real. A plain per-operation timeout equal to the deadline does not stop a drip."""
    with DripServer(body_len=60, interval=0.02) as srv, httpx.Client(timeout=DEADLINE, trust_env=False) as c:
        t0 = time.monotonic()
        r = c.get(srv.url)
        took = time.monotonic() - t0
    assert r.status_code == 200 and len(r.content) == 60
    assert took > DEADLINE + 0.3, took      # finished well past the "deadline" without any error


def test_deadline_message_never_carries_the_url():
    with DripServer(body_len=400, interval=0.02) as srv, _client() as c:
        url = srv.url + "?token=tok_SECRET"
        with pytest.raises(DeadlineExceeded) as e:
            bounded_request(c, "GET", url, deadline=0.2)
    assert "SECRET" not in str(e.value) and "127.0.0.1" not in str(e.value)
    assert isinstance(e.value, TimeoutError)


# ---- rule 2: success path, size cap ------------------------------------------------------------------------------

def test_fast_answer_is_returned_whole():
    with DripServer(body_len=5, interval=0.0) as srv, _client() as c:
        r = bounded_request(c, "GET", srv.url, deadline=3.0)
    assert isinstance(r, BoundedResponse)
    assert r.status_code == 200 and r.content == b"xxxxx" and r.headers["content-length"] == "5"


def test_post_body_and_headers_pass_through():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"], seen["h"] = request.content, request.headers.get("x-test")
        return httpx.Response(201, content=b"ok")
    with _mock(handler) as c:
        r = bounded_request(c, "POST", "http://ledger.example.com/events", deadline=2.0, content=b'{"a":1}',
                            headers={"x-test": "1"})
    assert r.status_code == 201 and r.content == b"ok" and seen == {"body": b'{"a":1}', "h": "1"}


def test_size_cap_is_enforced_and_inclusive():
    with DripServer(body_len=10, interval=0.0) as srv, _client() as c:
        assert bounded_request(c, "GET", srv.url, deadline=3.0, max_bytes=10).content == b"x" * 10
        with pytest.raises(ResponseTooLarge):
            bounded_request(c, "GET", srv.url, deadline=3.0, max_bytes=9)


def _slow_stream(n: int, gap: float) -> Iterator[bytes]:
    for _ in range(n):
        time.sleep(gap)
        yield b"y"


def test_deadline_is_checked_between_chunks_even_on_a_transport_that_ignores_timeouts():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_slow_stream(100, 0.02))
    with _mock(handler) as c:
        t0 = time.monotonic()
        with pytest.raises(DeadlineExceeded):
            bounded_request(c, "GET", "http://store.example.com/", deadline=0.3)
        assert time.monotonic() - t0 < 0.3 + SLACK


# ---- rule 3: argument rules --------------------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [0, -1, 0.0, MAX_DEADLINE_S + 0.001, math.inf, math.nan, True, "1", None])
def test_deadline_seconds_must_be_finite_positive_and_bounded(bad):
    with pytest.raises(ValueError):
        Deadline(bad)


def test_deadline_limits_inclusive():
    assert Deadline(MAX_DEADLINE_S).seconds == MAX_DEADLINE_S
    assert Deadline(1).seconds == 1


@pytest.mark.parametrize("bad", [0, -1, MAX_MAX_BYTES + 1, True, 1.5, "10"])
def test_max_bytes_bounds(bad):
    with _mock(lambda r: httpx.Response(200)) as c:
        with pytest.raises(ValueError):
            bounded_request(c, "GET", "http://x.example.com/", deadline=1.0, max_bytes=bad)


def test_max_bytes_limits_inclusive_and_default():
    assert DEFAULT_MAX_BYTES == 8 * 1024 * 1024 and MAX_MAX_BYTES == 256 * 1024 * 1024
    with _mock(lambda r: httpx.Response(200, content=b"z")) as c:
        assert bounded_request(c, "GET", "http://x.example.com/", deadline=1.0, max_bytes=1).content == b"z"
        assert bounded_request(c, "GET", "http://x.example.com/", deadline=1.0,
                               max_bytes=MAX_MAX_BYTES).content == b"z"


def test_a_per_request_timeout_argument_is_refused():
    with _mock(lambda r: httpx.Response(200)) as c:
        with pytest.raises(TypeError):
            bounded_request(c, "GET", "http://x.example.com/", deadline=1.0, timeout=30)


# ---- rule 4: one Deadline is a budget shared across calls and retries --------------------------------------------

class _Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def test_deadline_object_counts_down_on_its_clock():
    clk = _Clock()
    d = Deadline(2.0, clock=clk)
    assert d.remaining() == 2.0 and not d.expired()
    d.check()
    clk.t += 1.5
    assert d.remaining() == 0.5 and not d.expired()
    clk.t += 0.5
    assert d.remaining() == 0.0 and d.expired()
    with pytest.raises(DeadlineExceeded):
        d.check()


def test_an_expired_deadline_never_connects():
    clk = _Clock()
    d = Deadline(1.0, clock=clk)
    clk.t += 1.0
    with DripServer(body_len=5, interval=0.0) as srv, _client() as c:
        with pytest.raises(DeadlineExceeded):
            bounded_request(c, "GET", srv.url, deadline=d)
        assert srv.requests_seen == 0


def test_a_shared_deadline_bounds_a_retry_loop_overall():
    d = Deadline(0.6)
    attempts = 0
    t0 = time.monotonic()
    with DripServer(body_len=400, interval=0.02) as srv, _client() as c:
        with pytest.raises(DeadlineExceeded):
            while True:          # a naive retry loop: the shared budget, not the loop, ends it
                attempts += 1
                try:
                    bounded_request(c, "GET", srv.url, deadline=d)
                except DeadlineExceeded:
                    if d.expired():
                        raise
    assert time.monotonic() - t0 < 0.6 + SLACK and attempts >= 1


def test_phase_timeouts_shrink_with_the_deadline():
    clk = _Clock()
    d = Deadline(3.0, clock=clk)
    pt = dl._PhaseTimeouts(d)
    assert {k: pt.get(k) for k in ("connect", "read", "write", "pool")} == dict.fromkeys(
        ("connect", "read", "write", "pool"), 3.0)
    clk.t += 2.0
    assert pt.get("read") == 1.0 and pt["connect"] == 1.0
    clk.t += 5.0
    assert pt.get("read") == dl._MIN_PHASE_S and pt["pool"] == dl._MIN_PHASE_S
    assert pt.get("other", "dflt") == "dflt"
    with pytest.raises(KeyError):
        pt["other"]


# ---- rule 5: async path, same guarantee --------------------------------------------------------------------------

@pytest.mark.parametrize("mode", [{"drip_head": False}, {"drip_head": True}, {"silent": True}],
                         ids=["body-drip", "head-drip", "silent"])
def test_async_overall_deadline(mode):
    async def go() -> float:
        async with httpx.AsyncClient(trust_env=False) as c:
            t0 = time.monotonic()
            with pytest.raises(DeadlineExceeded):
                await abounded_request(c, "GET", srv.url, deadline=DEADLINE)
            return time.monotonic() - t0
    with DripServer(body_len=400, interval=0.02, **mode) as srv:
        took = asyncio.run(go())
    assert DEADLINE - 0.05 <= took < DEADLINE + SLACK, took


def test_async_success_size_cap_and_argument_rules():
    async def go() -> None:
        async with httpx.AsyncClient(trust_env=False) as c:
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


def test_async_deadline_checked_between_chunks():
    async def slow():
        for _ in range(100):
            await asyncio.sleep(0.02)
            yield b"y"

    async def go() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=slow())
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            with pytest.raises(DeadlineExceeded):
                await abounded_request(c, "GET", "http://store.example.com/", deadline=0.3)
    t0 = time.monotonic()
    asyncio.run(go())
    assert time.monotonic() - t0 < 0.3 + SLACK


# ---- rule 6: no lock is held across the wait (the guidance, demonstrated) ----------------------------------------

def _worker(lock: threading.Lock, url: str, hold_across_wait: bool, waiting: threading.Event,
            out: dict) -> None:
    with _client() as c:
        if hold_across_wait:                    # the planted bug: global lock held across the external call
            with lock:
                waiting.set()
                try:
                    bounded_request(c, "GET", url, deadline=0.6)
                except DeadlineExceeded:
                    out["result"] = "deadline"
            return
        with lock:                              # 1. reserve under the lock (fast, in-memory only)
            out["reserved"] = True
        waiting.set()
        try:                                    # 2. wait with NO lock held, under an overall deadline
            bounded_request(c, "GET", url, deadline=0.6)
        except DeadlineExceeded:
            out["result"] = "deadline"
        with lock:                              # 3. commit (or release the reservation) under the lock again
            out["committed"] = True


def _other_thread_gets_the_lock(hold_across_wait: bool) -> tuple[bool, dict]:
    lock = threading.Lock()
    waiting = threading.Event()
    out: dict = {}
    with DripServer(body_len=400, interval=0.02) as srv:
        t = threading.Thread(target=_worker, args=(lock, srv.url, hold_across_wait, waiting, out))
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


# ---- rule 7: only a client that can hold the deadline at the socket is accepted (sync) ---------------------------

def test_a_plain_client_is_refused():
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as c:
        with pytest.raises(DeadlineMisuse):
            bounded_request(c, "GET", "http://x.example.com/", deadline=1.0)
    assert issubclass(DeadlineMisuse, TypeError)


@pytest.mark.parametrize("kw", ["timeout", "trust_env", "proxy", "mounts"])
def test_deadline_client_refuses_settings_that_bypass_it(kw):
    with pytest.raises(TypeError):
        deadline_client(**{kw: None})


def test_deadline_client_wraps_the_socket_backend_and_fails_closed_without_the_seam(monkeypatch):
    with deadline_client() as c:
        backend = c._transport._pool._network_backend
        assert isinstance(backend, dl._DeadlineBackend)
        assert c._trust_env is False

    class NoSeam(httpx.HTTPTransport):
        def __init__(self, **kw):
            super().__init__(**kw)
            self._pool = object()
    monkeypatch.setattr(dl.httpx, "HTTPTransport", NoSeam)
    with pytest.raises(RuntimeError):
        deadline_client()


def test_client_kwargs_pass_through():
    with deadline_client(headers={"x-a": "1"}, follow_redirects=True) as c:
        assert c.headers["x-a"] == "1" and c.follow_redirects is True


class _FakeStream(httpcore.NetworkStream):
    def __init__(self, log: list) -> None:
        self.log = log

    def read(self, max_bytes, timeout=None):
        self.log.append(("read", max_bytes, timeout))
        return b"r"

    def write(self, buffer, timeout=None):
        self.log.append(("write", buffer, timeout))

    def close(self):
        self.log.append(("close",))

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.log.append(("tls", ssl_context, server_hostname, timeout))
        return _FakeStream(self.log)

    def get_extra_info(self, info):
        return f"info:{info}"


class _FakeBackend(httpcore.NetworkBackend):
    def __init__(self) -> None:
        self.log: list = []

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.log.append(("tcp", host, port, timeout, local_address, socket_options))
        return _FakeStream(self.log)

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        self.log.append(("unix", path, timeout, socket_options))
        return _FakeStream(self.log)

    def sleep(self, seconds):
        self.log.append(("sleep", seconds))


def test_backend_passes_through_when_no_deadline_is_active():
    fake = _FakeBackend()
    b = dl._DeadlineBackend(fake)
    s = b.connect_tcp("127.0.0.1", 80, 9.0, "0.0.0.0", [1])
    assert s.read(5, 9.0) == b"r"
    s.write(b"w", 9.0)
    t = s.start_tls("CTX", "h.example.com", 9.0)
    assert isinstance(t, dl._DeadlineStream) and t.get_extra_info("x") == "info:x"
    u = b.connect_unix_socket("/sock", 9.0, [2])
    u.close()
    b.sleep(0.5)
    assert fake.log == [("tcp", "127.0.0.1", 80, 9.0, "0.0.0.0", [1]), ("read", 5, 9.0), ("write", b"w", 9.0),
                        ("tls", "CTX", "h.example.com", 9.0), ("unix", "/sock", 9.0, [2]), ("close",),
                        ("sleep", 0.5)]


def test_backend_clamps_every_operation_to_the_time_left():
    clk = _Clock()
    d = Deadline(2.0, clock=clk)
    fake = _FakeBackend()
    b = dl._DeadlineBackend(fake)
    token = dl._ACTIVE.set(d)
    try:
        s = b.connect_tcp("h", 1, 30.0)
        clk.t += 0.5
        s.read(1, 30.0)
        s.read(1, None)
        s.read(1, 1.0)
        s.write(b"x", 30.0)
        s.start_tls("C", None, 30.0)
        b.connect_unix_socket("/s", None)
        clk.t += 1.5
        with pytest.raises(httpcore.ReadTimeout):
            s.read(1, 30.0)
        with pytest.raises(httpcore.WriteTimeout):
            s.write(b"x", 30.0)
        with pytest.raises(httpcore.ConnectTimeout):
            b.connect_tcp("h", 1, 30.0)
        with pytest.raises(httpcore.ConnectTimeout):
            b.connect_unix_socket("/s", 30.0)
        with pytest.raises(httpcore.ConnectTimeout):
            s.start_tls("C", None, 30.0)
    finally:
        dl._ACTIVE.reset(token)
    timeout_at = {"tcp": 3, "read": 2, "write": 2, "tls": 3, "unix": 2}     # position of the timeout argument
    assert [(e[0], e[timeout_at[e[0]]]) for e in fake.log] == [
        ("tcp", 2.0), ("read", 1.5), ("read", 1.5), ("read", 1.0), ("write", 1.5), ("tls", 1.5), ("unix", 1.5)]
    assert dl._ACTIVE.get() is None


def test_active_deadline_is_cleared_after_each_call():
    with DripServer(body_len=3, interval=0.0) as srv, _client() as c:
        bounded_request(c, "GET", srv.url, deadline=2.0)
        assert dl._ACTIVE.get() is None
    with DripServer(body_len=400, interval=0.02) as srv, _client() as c:
        with pytest.raises(DeadlineExceeded):
            bounded_request(c, "GET", srv.url, deadline=0.2)
        assert dl._ACTIVE.get() is None
