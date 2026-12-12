"""Round 2 rules for zbm_guards.deadline, from the red team on 465b214 (rt-2026-12-11/guards-465b214). Rules first.

- rt-siphon HIGH (p10/p11/p12): a compressed body was decoded inside httpx before size and time were checked. Now
  the raw bytes are read and decoded here, at most DECODE_STEP bytes of output per step, with size and deadline
  checked per step; more than one content-coding layer, or an unknown one, is refused before any decoding.
- rt-siphon (p70): one shared 2-slot DNS gate let abandoned lookups starve every later caller. The default resolver
  now uses a gate per host name (bounded number of names), so a stalled name can only fill its own slots.
- rt-usurper info (p71): the default resolver also refuses IPv4-translated (::ffff:0:0:0/96) and 5f00::/8 answers.
- coordinator answer (Q3): InternalResolver: allowlisted names, configured address ranges, its own gate.
- rt-revenant info (p102): a clock that steps back makes the deadline expired, never longer.
"""

from __future__ import annotations

import asyncio
import gzip
import socket
import threading
import time
import tracemalloc
import zlib

import httpcore
import httpx
import pytest

from _drip_server import DripServer
from zbm_guards import deadline as dl
from zbm_guards.deadline import (ACCEPT_ENCODING, DECODE_STEP, Deadline, DeadlineExceeded, InternalResolver,
                                 ResponseDecodeError, ResponseRefused, ResponseTooLarge, StaticResolver,
                                 abounded_request, bounded_request)

MiB = 1024 * 1024
ZEROS_64M = gzip.compress(b"\0" * (64 * MiB), compresslevel=9)          # ~64 KiB on the wire


def _gz_layers(data: bytes, n: int) -> bytes:
    for _ in range(n):
        data = gzip.compress(data, compresslevel=9)
    return data


def _mock_raw(body: bytes, encoding: str | list[str] | None, seen: dict | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen["accept-encoding"] = request.headers.get("accept-encoding")
        headers: list[tuple[str, str]] = []
        if isinstance(encoding, str):
            headers.append(("content-encoding", encoding))
        elif encoding:
            headers += [("content-encoding", e) for e in encoding]
        return httpx.Response(200, headers=headers, stream=httpx.ByteStream(body))
    return httpx.MockTransport(handler)


def _get(transport, **kw):
    return bounded_request("GET", "http://x.example.com/", transport=transport, **kw)


# ---- HIGH: compressed bodies are decoded here, bounded per step ---------------------------------------------------

@pytest.mark.parametrize("enc", ["gzip, gzip, gzip", "gzip,gzip", "deflate, gzip", ["gzip", "gzip"], "br", "zstd",
                                 "compress", "gzip, br", "x-unknown"])
def test_stacked_or_unknown_content_codings_are_refused_before_decoding(enc):
    body = _gz_layers(b"\0" * (8 * MiB), 3)
    tracemalloc.start()
    try:
        with pytest.raises(ResponseRefused):
            _get(_mock_raw(body, enc), deadline=5.0, max_bytes=MiB)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 2 * MiB, peak


@pytest.mark.parametrize("enc", ["gzip", "x-gzip", "GZip", " gzip ", "identity, gzip", "gzip, identity"])
def test_one_gzip_layer_is_decoded(enc):
    assert _get(_mock_raw(gzip.compress(b"hello"), enc), deadline=2.0).content == b"hello"


@pytest.mark.parametrize("enc", [None, "identity", "", " identity "])
def test_identity_bodies_pass_through(enc):
    assert _get(_mock_raw(b"plain", enc), deadline=2.0).content == b"plain"


def test_deflate_in_both_forms_is_decoded():
    assert _get(_mock_raw(zlib.compress(b"zlib-wrapped"), "deflate"), deadline=2.0).content == b"zlib-wrapped"
    raw = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    assert _get(_mock_raw(raw.compress(b"raw-deflate") + raw.flush(), "deflate"),
                deadline=2.0).content == b"raw-deflate"


def test_multi_member_gzip_is_decoded_whole():
    body = gzip.compress(b"part one ") + gzip.compress(b"part two")
    assert _get(_mock_raw(body, "gzip"), deadline=2.0).content == b"part one part two"


@pytest.mark.parametrize("body", [b"not gzip at all", gzip.compress(b"x" * 100)[:12] + b"\xff" * 20])
def test_corrupt_compressed_body_is_a_decode_error(body):
    with pytest.raises(ResponseDecodeError):
        _get(_mock_raw(body, "gzip"), deadline=2.0)


def test_single_layer_bomb_stops_at_the_cap_with_bounded_memory():
    tracemalloc.start()
    try:
        with pytest.raises(ResponseTooLarge):
            _get(_mock_raw(ZEROS_64M, "gzip"), deadline=10.0, max_bytes=MiB)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < MiB + 4 * DECODE_STEP + len(ZEROS_64M) + MiB, peak     # cap + a few steps + the wire bytes


class _StepClock:
    """Advances 1 s every time it is read: a deadline of N s expires after about N reads."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        self.t += 1.0
        return self.t


def test_deadline_is_checked_per_decoded_step():
    clk = _StepClock()
    d = Deadline(40.0, clock=clk)
    got = {}
    real = dl._take

    def spy(body, chunk, deadline, max_bytes):
        got["max_len"] = max(got.get("max_len", 0), len(chunk))
        got["n"] = got.get("n", 0) + 1
        return real(body, chunk, deadline, max_bytes)
    try:
        dl._take = spy
        with pytest.raises(DeadlineExceeded):
            _get(_mock_raw(ZEROS_64M, "gzip"), deadline=d, max_bytes=256 * MiB)
    finally:
        dl._take = real
    assert got["max_len"] <= DECODE_STEP and got["n"] < 64          # stopped after ~40 steps, not 64 MiB later


def test_accept_encoding_advertises_only_what_is_decoded():
    seen: dict = {}
    _get(_mock_raw(b"x", None, seen), deadline=2.0)
    assert ACCEPT_ENCODING == "gzip, deflate" and seen["accept-encoding"] == ACCEPT_ENCODING
    _get(_mock_raw(b"x", None, seen), deadline=2.0, headers={"accept-encoding": "identity"})
    assert seen["accept-encoding"] == "identity"


def test_a_real_socket_bomb_is_bounded_too():
    """The red team's path: StaticResolver -> 127.0.0.1, the real DeadlineBackend, three stacked gzip layers."""
    body = _gz_layers(b"\0" * (64 * MiB), 3)
    with DripServer(body_len=len(body), interval=0.0, body=body, headers={"content-encoding": "gzip, gzip, gzip"}) \
            as srv:
        with pytest.raises(ResponseRefused):
            bounded_request("GET", srv.named_url, deadline=5.0, resolver=StaticResolver({"drip.test": ["127.0.0.1"]}))
        assert srv.requests_seen == 1


# ---- async path: same decoder, same refusals ---------------------------------------------------------------------

def _amock(body: bytes, enc: str | None) -> httpx.MockTransport:
    async def handler(request: httpx.Request) -> httpx.Response:
        headers = [("content-encoding", enc)] if enc else []
        return httpx.Response(200, headers=headers, stream=httpx.ByteStream(body))
    return httpx.MockTransport(handler)


def test_async_refuses_stacked_codings_and_bounds_a_bomb():
    async def go() -> None:
        async with httpx.AsyncClient(transport=_amock(_gz_layers(b"\0" * MiB, 3), "gzip, gzip, gzip"),
                                     timeout=5.0) as c:
            with pytest.raises(ResponseRefused):
                await abounded_request(c, "GET", "http://x.example.com/", deadline=5.0)
        async with httpx.AsyncClient(transport=_amock(ZEROS_64M, "gzip"), timeout=5.0) as c:
            with pytest.raises(ResponseTooLarge):
                await abounded_request(c, "GET", "http://x.example.com/", deadline=10.0, max_bytes=MiB)
        async with httpx.AsyncClient(transport=_amock(gzip.compress(b"ok"), "gzip"), timeout=5.0) as c:
            assert (await abounded_request(c, "GET", "http://x.example.com/", deadline=5.0)).content == b"ok"
        async with httpx.AsyncClient(transport=_amock(b"junk", "gzip"), timeout=5.0) as c:
            with pytest.raises(ResponseDecodeError):
                await abounded_request(c, "GET", "http://x.example.com/", deadline=5.0)
    tracemalloc.start()
    try:
        asyncio.run(go())
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 8 * MiB, peak


def test_async_checks_the_deadline_per_decoded_step():
    async def go() -> None:
        clk = _StepClock()
        async with httpx.AsyncClient(transport=_amock(ZEROS_64M, "gzip"), timeout=5.0) as c:
            with pytest.raises(DeadlineExceeded):
                await abounded_request(c, "GET", "http://x.example.com/", deadline=Deadline(40.0, clock=clk),
                                       max_bytes=256 * MiB)
        assert clk.t < 200
    asyncio.run(go())


# ---- clocks -------------------------------------------------------------------------------------------------------

class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_a_clock_that_steps_back_expires_the_deadline():
    clk = _Clock()
    d = Deadline(1.0, clock=clk)
    clk.t -= 3600                      # wall clock stepped back an hour
    assert d.remaining() == 0.0 and d.expired()
    with pytest.raises(DeadlineExceeded):
        d.check()
    clk.t += 7200                      # and stays expired once seen going back
    assert d.expired()


def test_remaining_never_exceeds_the_budget():
    clk = _Clock()
    d = Deadline(2.0, clock=clk)
    assert d.remaining() == 2.0
    clk.t += 0.5
    assert d.remaining() == 1.5


# ---- DNS: per-host gates for the default resolver -----------------------------------------------------------------

@pytest.fixture
def fake_dns(monkeypatch):
    stall = threading.Event()

    def fake(host, port, *a, **k):
        if host == "stall.example":
            stall.wait(3)
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    yield stall
    stall.set()


def _try(url: str, deadline: float) -> str:
    try:
        bounded_request("GET", url, deadline=deadline)
        return "returned"
    except DeadlineExceeded:
        return "deadline"
    except httpx.HTTPError as e:
        return f"{type(e).__name__}:{e}"


def test_stalled_lookups_for_one_name_do_not_starve_other_names(fake_dns, monkeypatch):
    # Round 4 (red team on 2348e293, p210): the round-3 edit checked only 2 stalls, below the global abandoned cap,
    # so it could not fail. Restored: at least 64 stalls on ONE name (the global cap), then other names still resolve.
    monkeypatch.setattr(dl, "HOST_GATES", dl.HostGates())
    long_stall = threading.Event()                          # the fixture's 3 s stall can end mid-churn on a busy box
    entered = []

    def fake(host, port, *a, **k):
        if host == "stall.example":
            entered.append(1)
            long_stall.wait(30)
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    # 80 callers, two at a time, each giving up. 0.5 s each so a caller reaches DNS even on a busy box (building the
    # transport alone can take more than 0.05 s); past the name's own cap they are refused at once, so it stays fast.
    for _ in range(40):
        stalls = [threading.Thread(target=_try, args=("http://stall.example/", 0.5)) for _ in range(2)]
        for s in stalls:
            s.start()
        for s in stalls:
            s.join()
    assert len(entered) >= 2, len(entered)                  # the stall was really reached (the test can fail)
    third = _try("http://stall.example/", 5.0)              # the stalled name is held to its own bound
    assert "abandoned" in third or "busy" in third, third
    victim = _try("http://victim.example/", 5.0)
    assert "does not resolve" in victim and "busy" not in victim and "abandoned" not in victim, victim
    assert dl.HOST_GATES.abandoned <= dl.HOST_GATES.per_host < dl.HOST_GATES.max_abandoned
    long_stall.set()


def test_host_gates_are_bounded_and_idle_gates_are_reused():
    gates = dl.HostGates(per_host=1, max_hosts=2)
    a = gates.for_host("a.example")
    assert gates.for_host("A.EXAMPLE") is a and a.workers == 1
    slot_a = a.try_take()
    b = gates.for_host("b.example")
    slot_b = b.try_take()
    assert gates.for_host("c.example") is None              # two names busy: a third is refused, not unbounded
    slot_b.release()
    c = gates.for_host("c.example")                         # b was idle: evicted, c gets a gate
    assert c is not None and c is not b
    slot_a.release()
    with pytest.raises(ValueError):
        dl.HostGates(per_host=0, max_hosts=1)
    with pytest.raises(ValueError):
        dl.HostGates(per_host=1, max_hosts=0)


def test_default_resolver_refuses_translated_and_sid_addresses(monkeypatch):
    def fake(host, port, *a, **k):
        table = {"t1.example": "::ffff:0:7f00:1", "t2.example": "::ffff:0:a00:5", "t3.example": "5f00::1",
                 "ok.example": "2606:4700::1111"}
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (table[host], port, 0, 0))]
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    r = dl._DefaultResolver()
    for host in ("t1.example", "t2.example", "t3.example"):
        with pytest.raises(httpcore.ConnectError):
            r(host, 80, 1.0)
    assert r("ok.example", 80, 1.0) == ["2606:4700::1111"]


# ---- InternalResolver: allowlisted names, configured ranges, its own gate -----------------------------------------

def _answers(table: dict[str, list[str]], delay: float = 0.0):
    def resolve(host: str, port: int) -> list[str]:
        if delay:
            time.sleep(delay)
        return table[host]
    return resolve


def test_internal_resolver_allows_listed_names_in_configured_ranges():
    r = InternalResolver(["ledger.internal"], ["10.0.0.0/8", "fd00::/8"],
                         resolve=_answers({"ledger.internal": ["10.1.2.3", "fd00::5"]}))
    assert r("LEDGER.internal", 80, 1.0) == ["10.1.2.3", "fd00::5"]


@pytest.mark.parametrize("host,answer", [("other.internal", ["10.1.2.3"]), ("ledger.internal", ["192.168.1.1"]),
                                         ("ledger.internal", ["10.1.2.3", "8.8.8.8"]), ("ledger.internal", []),
                                         ("ledger.internal", ["not-an-ip"]), ("10.1.2.3", ["10.1.2.3"])])
def test_internal_resolver_refuses_unlisted_names_and_out_of_range_answers(host, answer):
    r = InternalResolver(["ledger.internal", "10.1.2.3"], ["10.0.0.0/8"], resolve=_answers({host: answer}))
    with pytest.raises(httpcore.ConnectError):
        r(host, 80, 1.0)


def test_internal_resolver_is_bounded_by_the_deadline_and_has_its_own_gate():
    r = InternalResolver(["slow.internal"], ["10.0.0.0/8"], workers=1,
                         resolve=_answers({"slow.internal": ["10.0.0.1"]}, delay=1.0))
    with pytest.raises(httpcore.ConnectTimeout):      # the lookup would succeed after 1 s: giving up proves the bound
        r("slow.internal", 80, 0.2)
    with pytest.raises(httpcore.ConnectError, match="busy"):        # its one worker is still stuck: own gate full
        r("slow.internal", 80, 0.2)
    with pytest.raises(httpcore.ConnectTimeout):
        r("slow.internal", 80, 0.0)
    assert r._gate.workers == 1 and dl.HOST_GATES.peek("slow.internal") is None     # not the public gates


@pytest.mark.parametrize("kw", [{"names": [], "networks": ["10.0.0.0/8"]}, {"names": ["a"], "networks": []},
                                {"names": ["a"], "networks": ["not-a-net"]},
                                {"names": [""], "networks": ["10.0.0.0/8"]},
                                {"names": "a", "networks": ["10.0.0.0/8"]}, {"names": ["a"], "networks": "10.0.0.0/8"}])
def test_internal_resolver_refuses_bad_configuration(kw):
    with pytest.raises(ValueError):
        InternalResolver(kw["names"], kw["networks"])


def test_internal_resolver_through_bounded_request_reaches_a_local_service():
    with DripServer(body_len=3, interval=0.0) as srv:
        r = InternalResolver(["drip.test"], ["127.0.0.0/8"], resolve=_answers({"drip.test": ["127.0.0.1"]}))
        assert bounded_request("GET", srv.named_url, deadline=3.0, resolver=r).content == b"xxx"


# ---- added after the round-2 mutation run (897a90e): each closes a surviving mutant that marked a real gap --------

def test_decode_step_is_pinned():
    assert DECODE_STEP == 64 * 1024


def test_a_clock_step_back_latches_even_if_the_clock_later_moves_forward():
    clk = _Clock()
    d = Deadline(10.0, clock=clk)
    clk.t -= 10                         # back
    assert d.expired()
    clk.t += 12                         # forward again, still before the original end (1010): stays expired
    assert d.remaining() == 0.0 and d.expired()


class _ChunkStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    def __iter__(self):
        yield from self.chunks


def test_the_deadline_is_checked_per_raw_chunk_even_when_nothing_decodes():
    """Fifty empty gzip members sent a byte at a time decode to nothing: only the per-chunk check stops them."""
    wire = gzip.compress(b"") * 50
    chunks = [wire[i:i + 1] for i in range(len(wire))]
    d = Deadline(40.0, clock=_StepClock())
    tr = httpx.MockTransport(lambda r: httpx.Response(200, headers=[("content-encoding", "gzip")],
                                                      stream=_ChunkStream(chunks)))
    with pytest.raises(DeadlineExceeded):
        bounded_request("GET", "http://x.example.com/", deadline=d, transport=tr)


def test_async_deadline_is_checked_per_raw_chunk_even_when_nothing_decodes():
    wire = gzip.compress(b"") * 50

    class _AChunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            for i in range(len(wire)):
                yield wire[i:i + 1]

    async def go() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers=[("content-encoding", "gzip")], stream=_AChunks())
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0) as c:
            with pytest.raises(DeadlineExceeded):
                await abounded_request(c, "GET", "http://x.example.com/", deadline=Deadline(40.0, clock=_StepClock()))
    asyncio.run(go())


def test_async_in_memory_answers_are_size_checked():
    async def go() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"abcdef")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0) as c:
            assert (await abounded_request(c, "GET", "http://x.example.com/", deadline=5.0)).content == b"abcdef"
            with pytest.raises(ResponseTooLarge):
                await abounded_request(c, "GET", "http://x.example.com/", deadline=5.0, max_bytes=5)
    asyncio.run(go())


def test_async_truncated_gzip_is_a_decode_error():
    body = gzip.compress(b"x" * 5000)[:-10]

    async def go() -> None:
        async with httpx.AsyncClient(transport=_amock(body, "gzip"), timeout=5.0) as c:
            with pytest.raises(ResponseDecodeError, match="truncated"):
                await abounded_request(c, "GET", "http://x.example.com/", deadline=5.0)
    asyncio.run(go())


def test_sync_truncated_gzip_is_a_decode_error():
    with pytest.raises(ResponseDecodeError, match="truncated"):
        _get(_mock_raw(gzip.compress(b"x" * 5000)[:-10], "gzip"), deadline=5.0)


def test_gzip_needs_the_full_window_and_never_accepts_zlib():
    import random
    block = random.Random(7).randbytes(20000)
    body = gzip.compress(block * 2)                       # back-references 20000 bytes away: a 32 KiB window
    assert _get(_mock_raw(body, "gzip"), deadline=5.0).content == block * 2
    with pytest.raises(ResponseDecodeError):              # a zlib stream labelled gzip is not gzip
        _get(_mock_raw(zlib.compress(b"labelled gzip"), "gzip"), deadline=5.0)


def test_host_gate_defaults_and_slots_are_returned():
    assert dl.HOST_GATES.per_host == 2 and dl.HOST_GATES.max_hosts == 16
    g = dl.HostGates(per_host=1, max_hosts=1)
    assert g.max_hosts == 1 and g.peek("none.example") is None
    gate = g.for_host("one.example")
    assert g.peek("ONE.example") is gate
    r = InternalResolver(["svc.internal"], ["10.0.0.0/8"], resolve=_answers({"svc.internal": ["10.0.0.9"]}))
    assert r._gate.workers == 2
    assert r("svc.internal", 80, 2.0) == ["10.0.0.9"]
    for _ in range(50):
        if r._gate.busy == 0:
            break
        time.sleep(0.01)
    assert r._gate.busy == 0                                # the slot comes back when the lookup ends


def test_a_failing_lookup_is_a_connect_error():
    def boom(host: str, port: int) -> list[str]:
        raise OSError("resolver down")
    r = InternalResolver(["svc.internal"], ["10.0.0.0/8"], resolve=boom)
    with pytest.raises(httpcore.ConnectError, match="does not resolve"):
        r("svc.internal", 80, 2.0)


def test_too_many_names_resolving_is_refused(monkeypatch):
    monkeypatch.setattr(dl, "HOST_GATES", dl.HostGates(per_host=1, max_hosts=1))
    busy = dl.HOST_GATES.for_host("held.example").try_take()
    try:
        with pytest.raises(httpcore.ConnectError, match="too many host names"):
            dl._DefaultResolver()("other.example", 80, 1.0)
    finally:
        busy.release()
