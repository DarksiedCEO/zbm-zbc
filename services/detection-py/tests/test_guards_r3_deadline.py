"""Round 3 rules for zbm_guards.deadline, from the red team on 758db69. Rules first.

- rt-siphon p71 (DNS name-cap starvation): 16 stalled names filled ``HOST_GATES`` and every other name failed at
  once. A name's slot is released when every caller waiting on it has given up; an abandoned lookup does not count
  toward the per-name limit or the name cap (it counts only toward a separate bound on abandoned lookups, so the
  number of stuck threads stays bounded). A victim with a 5 s deadline succeeds while 16 or more stalled names
  exist, and a caller that finds the name cap full waits for a slot inside its own deadline instead of failing.
- p71 (per-name cap bypass): names are normalised before gating (case-folded, one trailing dot stripped, IDNA),
  so ``StallX.Example.`` and ``stallx.example`` share one gate.
- rt-siphon p13: raw deflate sent one byte per chunk decodes (the zlib-or-raw decision no longer depends on how the
  body was chunked).
"""

from __future__ import annotations

import socket
import threading
import time
import zlib

import httpcore
import httpx
import pytest

from zbm_guards import deadline as dl
from zbm_guards.deadline import DeadlineExceeded, HostGates, ResponseDecodeError, bounded_request


@pytest.fixture
def stalls(monkeypatch):
    """getaddrinfo: names starting with "stall" block until released; every name then answers NONAME."""
    release = threading.Event()
    release.entered = 0                                   # lookups that really reached getaddrinfo and stalled
    lock = threading.Lock()

    def fake(host, port, *a, **k):
        if host.rstrip(".").lower().startswith("stall"):
            with lock:
                release.entered += 1
            release.wait(10)
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    monkeypatch.setattr(dl, "HOST_GATES", HostGates())
    yield release
    release.set()


def _try(url: str, deadline: float, out: list | None = None) -> str:
    try:
        bounded_request("GET", url, deadline=deadline)
        r = "returned"
    except DeadlineExceeded:
        r = "deadline"
    except httpx.HTTPError as e:
        r = f"{type(e).__name__}:{e}"
    if out is not None:
        out.append(r)
    return r


def _resolve(host: str, timeout: float, out: list | None = None) -> str:
    """The default resolver alone (building an httpx transport per call costs CPU time a short deadline may not
    cover on a busy runner; the gate logic is what is under test)."""
    try:
        dl._DefaultResolver()(host, 80, timeout)
        r = "returned"
    except httpcore.ConnectTimeout:
        r = "deadline"
    except httpcore.ConnectError as e:
        r = f"ConnectError:{e}"
    if out is not None:
        out.append(r)
    return r


def _run(targets: list[tuple[str, float]], fn=None) -> list[str]:
    out: list[str] = []
    th = [threading.Thread(target=fn or _resolve, args=(u, d, out)) for u, d in targets]
    for t in th:
        t.start()
    for t in th:
        t.join()
    return out


# ---- p71: abandoned lookups release their slots ---------------------------------------------------------------

def test_p71_victim_succeeds_after_16_stalled_names_were_abandoned(stalls):
    got = _run([(f"stall{i}.example", 1.0) for i in range(16)])
    assert set(got) == {"deadline"}, got
    assert stalls.entered >= 12                           # (a starved thread may give up before its lookup starts)
    assert dl.HOST_GATES.abandoned == stalls.entered and dl.HOST_GATES.names_busy == 0
    t = time.monotonic()
    victim = _try("http://victim.example/", 5.0)
    assert "does not resolve" in victim and "too many" not in victim, victim
    assert time.monotonic() - t < 1.0


def test_p71_victim_succeeds_while_more_than_16_stalled_names_exist(stalls):
    _run([(f"stall{i}.example", 1.0) for i in range(24)])
    assert stalls.entered >= 16 and dl.HOST_GATES.abandoned == stalls.entered
    assert "does not resolve" in _try("http://victim.example/", 5.0)


def test_a_full_name_cap_makes_a_caller_wait_inside_its_deadline_not_fail_at_once(stalls):
    holders = [threading.Thread(target=_resolve, args=(f"stall{i}.example", 1.0)) for i in range(16)]
    for h in holders:
        h.start()
    time.sleep(0.2)                                       # all 16 names busy, their callers still waiting
    assert dl.HOST_GATES.names_busy == 16
    t = time.monotonic()
    victim = _try("http://victim.example/", 5.0)
    took = time.monotonic() - t
    for h in holders:
        h.join()
    assert "does not resolve" in victim, victim
    assert 0.5 < took < 3.0, took                         # waited for the stalled callers to give up, then ran


def test_a_full_name_cap_still_fails_closed_at_the_callers_deadline(stalls):
    holders = [threading.Thread(target=_resolve, args=(f"stall{i}.example", 3.0)) for i in range(16)]
    for h in holders:
        h.start()
    time.sleep(0.2)
    t = time.monotonic()
    victim = _resolve("victim.example", 0.5)
    took = time.monotonic() - t
    stalls.set()
    for h in holders:
        h.join()
    assert "too many host names" in victim, victim
    assert took < 1.5, took


def test_abandoned_lookups_are_bounded_separately(monkeypatch):
    release = threading.Event()

    def fake(host, port, *a, **k):
        release.wait(10)
        raise socket.gaierror(socket.EAI_NONAME, "x")
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    gates = HostGates(per_host=1, max_hosts=4, max_abandoned=3)
    monkeypatch.setattr(dl, "HOST_GATES", gates)
    try:
        assert set(_run([(f"s{i}.example", 0.2) for i in range(3)])) == {"deadline"}
        assert gates.abandoned == 3
        t = time.monotonic()
        refused = _resolve("s9.example", 5.0)
        assert "abandoned" in refused and time.monotonic() - t < 0.5, refused     # fail closed, bounded threads
    finally:
        release.set()
    for _ in range(200):
        if gates.abandoned == 0:
            break
        time.sleep(0.01)
    assert gates.abandoned == 0                            # a finished abandoned lookup gives its count back once


def test_slot_states_release_and_abandon_count_once():
    gates = HostGates(per_host=2, max_hosts=2, max_abandoned=4)
    g = gates.for_host("a.example")
    s1, s2 = g.try_take(), g.try_take()
    assert g.busy == 2 and g.try_take() is None
    s1.abandon()
    assert g.busy == 1 and gates.abandoned == 1
    s1.abandon()                                          # twice: no double count
    assert g.busy == 1 and gates.abandoned == 1
    s1.release()                                          # the abandoned lookup finished
    assert gates.abandoned == 0 and g.busy == 1
    s1.release()
    assert gates.abandoned == 0 and g.busy == 1
    s2.release()
    s2.abandon()                                          # finished first: abandoning it afterwards is a no-op
    assert g.busy == 0 and gates.abandoned == 0
    with pytest.raises(ValueError):
        HostGates(per_host=1, max_hosts=1, max_abandoned=0)


def test_a_caller_that_gives_up_frees_the_per_name_slot(stalls):
    gates = dl.HOST_GATES
    _run([("stall.example", 0.3)] * 2)
    assert gates.peek("stall.example") is None or gates.peek("stall.example").busy == 0
    assert gates.abandoned == stalls.entered


def test_literal_hosts_and_bad_names_never_leak_a_slot(stalls):
    r = dl._DefaultResolver()
    with pytest.raises(httpcore.ConnectError):
        r("127.0.0.1", 80, 1.0)
    with pytest.raises(httpcore.ConnectError, match="not a valid host name"):
        r("x..example", 80, 1.0)
    with pytest.raises(httpcore.ConnectTimeout):
        r("ok.example", 80, 0.0)
    with pytest.raises(httpcore.ConnectTimeout):
        r("ok.example", 80, -1.0)
    assert dl.HOST_GATES.names_busy == 0 and dl.HOST_GATES.abandoned == 0


# ---- p71: one name, one gate ----------------------------------------------------------------------------------

@pytest.mark.parametrize("variant,key", [("StallX.Example.", "stallx.example"), ("stallx.example.", "stallx.example"),
                                         ("STALLX.EXAMPLE", "stallx.example"),
                                         ("Bücher.Example", "xn--bcher-kva.example"),
                                         ("xn--bcher-kva.example.", "xn--bcher-kva.example")])
def test_host_names_are_normalised(variant, key):
    assert HostGates.key(variant) == key


@pytest.mark.parametrize("bad", ["", ".", "x..example", "x.example..", "a" * 64 + ".example", 5, None, b"x.example"])
def test_invalid_host_names_are_refused(bad):
    with pytest.raises(ValueError):
        HostGates.key(bad)


def test_p71_variants_of_one_name_share_its_per_name_limit(stalls):
    variants = ["stallx.example", "stallx.example.", "STALLX.example", "StallX.Example."]
    seen: list[int] = []
    gates = dl.HOST_GATES
    stop = threading.Event()

    def watch() -> None:
        while not stop.is_set():
            g = gates.peek("stallx.example")
            seen.append(0 if g is None else g.busy)
            time.sleep(0.005)
    w = threading.Thread(target=watch)
    w.start()
    got = _run([(h, 0.6) for h in variants for _ in range(2)])
    stop.set()
    w.join()
    assert max(seen) <= gates.per_host, max(seen)
    assert sorted(gates._gates) in ([], ["stallx.example"])
    assert sum("busy" in r for r in got) >= len(got) - gates.per_host, got


# ---- p13: raw deflate in 1-byte chunks --------------------------------------------------------------------------

def _raw_deflate(data: bytes) -> bytes:
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    return c.compress(data) + c.flush()


@pytest.mark.parametrize("chunk", [1, 2, 3, 7, 1000])
@pytest.mark.parametrize("kind", ["raw", "zlib"])
def test_deflate_decodes_whatever_the_chunking(chunk, kind):
    plain = bytes(range(256)) * 300
    body = _raw_deflate(plain) if kind == "raw" else zlib.compress(plain)
    dec = dl._Decoder("deflate")
    out = b"".join(p for i in range(0, len(body), chunk) for p in dec.feed(body[i:i + chunk]))
    dec.finish()
    assert out == plain


def test_corrupt_deflate_in_small_chunks_is_still_a_decode_error():
    dec = dl._Decoder("deflate")
    with pytest.raises(ResponseDecodeError):
        for b in (b"\xff\xff\xff\xff\xff\xff\xff\xff"):
            list(dec.feed(bytes([b])))
        dec.finish()


def test_a_zlib_stream_corrupted_after_output_is_not_retried_as_raw():
    plain = bytes(range(256)) * 300
    body = bytearray(zlib.compress(plain))
    body[len(body) // 2] ^= 0xFF
    dec = dl._Decoder("deflate")
    with pytest.raises(ResponseDecodeError):
        for i in range(0, len(body), 1):
            list(dec.feed(bytes(body[i:i + 1])))
        dec.finish()


def test_a_truncated_raw_deflate_in_1_byte_chunks_is_reported_truncated():
    body = _raw_deflate(bytes(range(256)) * 300)[:-10]
    dec = dl._Decoder("deflate")
    for i in range(len(body)):
        list(dec.feed(body[i:i + 1]))
    with pytest.raises(ResponseDecodeError, match="truncated"):
        dec.finish()


# ---- mutation round: pin the replay window, the defaults and the wake-up --------------------------------------

def _raw_needs_two_bytes() -> bytes:
    body = _raw_deflate(bytes(range(256)) * 300)
    d = zlib.decompressobj(zlib.MAX_WBITS)
    d.decompress(body[:1])
    with pytest.raises(zlib.error):                       # the zlib reading fails on the 2nd byte, not the 1st
        d.decompress(body[1:2])
    return body


@pytest.mark.parametrize("window,ok", [(1, False), (2, True)])
def test_the_replay_window_bounds_the_raw_deflate_fallback(monkeypatch, window, ok):
    body = _raw_needs_two_bytes()
    monkeypatch.setattr(dl._Decoder, "_REPLAY_MAX", window)
    dec = dl._Decoder("deflate")
    if ok:
        out = b"".join(p for i in range(len(body)) for p in dec.feed(body[i:i + 1]))
        dec.finish()
        assert out == bytes(range(256)) * 300
    else:
        with pytest.raises(ResponseDecodeError):
            for i in range(len(body)):
                list(dec.feed(body[i:i + 1]))


def test_the_replay_buffer_is_dropped_once_output_appears():
    body = zlib.compress(bytes(range(256)) * 300)
    dec = dl._Decoder("deflate")
    for i in range(len(body)):
        list(dec.feed(body[i:i + 1]))
    assert dec._produced and dec._seen == bytearray()
    assert dl._Decoder._REPLAY_MAX == 64 * 1024


def test_host_gate_defaults_include_the_abandoned_bound():
    assert dl.HOST_GATES.max_abandoned == 64 and HostGates().max_abandoned == 64
    assert HostGates(per_host=1, max_hosts=1, max_abandoned=1).max_abandoned == 1


def test_an_abandoned_slot_wakes_a_caller_waiting_for_the_name_cap():
    gates = HostGates(per_host=1, max_hosts=1, max_abandoned=4)
    slot = gates.for_host("a.example").try_take()
    got: list = []
    t = threading.Thread(target=lambda: got.append(gates.take("b.example", 5.0)))
    start = time.monotonic()
    t.start()
    time.sleep(0.2)
    slot.abandon()
    t.join(6)
    assert got and time.monotonic() - start < 1.0          # woken by the abandon, not by its own 5 s timeout
    got[0].release()
    slot.release()
    assert gates.abandoned == 0 and gates.names_busy == 0
