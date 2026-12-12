"""Round 4 rules for zbm_guards.deadline (red team on 2348e293).

- H3 (rt-siphon p210, regression from round 3): abandoned lookups are capped PER NAME (default ``per_host``) on top of
  the global ``max_abandoned``. One stalled name hit by many short-deadline callers cannot fill the global cap: past
  its own cap that name's callers are refused at once, and every other name keeps resolving;
- R2 (rt-siphon review): the compressed (wire) bytes are capped as well as the decoded bytes; a body of endless empty
  deflate blocks stops at the wire cap, not at the deadline;
- R3 (rt-gremlin review): a valid raw-deflate body whose first chunk is over 64 KiB decodes;
- Info (trust-boundary): strict_bool's docstring no longer claims headers reach it untrimmed (h11 strips OWS).
"""

from __future__ import annotations

import gzip
import os
import socket
import threading
import time
import zlib

import httpcore
import httpx
import pytest

import zbm_guards.deadline as dl
from zbm_guards import strict_bool
from zbm_guards.deadline import BoundedResponse, HostGates, ResponseTooLarge, bounded_request


@pytest.fixture
def stall(monkeypatch):
    release = threading.Event()

    def fake(host, port, *a, **k):
        if host.rstrip(".").lower().startswith("stall"):
            release.wait(20)
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    monkeypatch.setattr(dl, "HOST_GATES", HostGates())
    yield release
    release.set()


def _resolve(host: str, timeout: float) -> str:
    try:
        dl._DefaultResolver()(host, 80, timeout)
        return "returned"
    except httpcore.ConnectTimeout:
        return "deadline"
    except httpcore.ConnectError as e:
        return f"ConnectError:{e}"


def _churn(name: str, calls: int, deadline: float = 0.05) -> list[str]:
    out: list[str] = []
    for _ in range(calls // 2):                       # two at a time: the name's own slots
        res: list[str] = []
        th = [threading.Thread(target=lambda: res.append(_resolve(name, deadline))) for _ in range(2)]
        for t in th:
            t.start()
        for t in th:
            t.join()
        out += res
    return out


def test_p210_eighty_stalls_on_one_name_do_not_starve_other_names(stall):
    got = _churn("stall.example", 80)
    gates = dl.HOST_GATES
    assert gates.abandoned <= gates.per_host, (gates.abandoned, sorted(set(got)))
    assert sum(r == "deadline" for r in got) <= gates.per_host
    assert any("abandoned" in r and "this name" in r for r in got), sorted(set(got))
    t = time.monotonic()
    for i in range(4):
        victim = _resolve(f"name{i}.example", 5.0)
        assert "does not resolve" in victim and "abandoned" not in victim, victim
    assert time.monotonic() - t < 2.0


def test_p210_the_global_cap_still_backs_the_per_name_cap(stall):
    gates = HostGates(per_host=2, max_hosts=16, max_abandoned=6)
    dl.HOST_GATES = gates                              # the stall fixture restores the module attribute
    for i in range(3):
        _churn(f"stall{i}.example", 4)
    assert gates.abandoned == 6
    assert "abandoned" in _resolve("victim.example", 5.0)


def test_per_name_abandoned_count_survives_gate_eviction():
    """A name whose callers all gave up keeps its abandoned count (its gate is not evicted while lookups run)."""
    gates = HostGates(per_host=1, max_hosts=1, max_abandoned=8)
    s = gates.take("a.example", 1.0)
    s.abandon()
    s2 = gates.take("b.example", 1.0)                  # the only name place: a's gate must not be dropped and reset
    s2.release()
    with pytest.raises(httpcore.ConnectError, match="this name"):
        gates.take("a.example", 1.0)
    s.release()                                        # a's abandoned lookup ended: a resolves again
    gates.take("a.example", 1.0).release()
    assert gates.abandoned == 0


def test_per_name_abandoned_cap_is_configurable_and_checked():
    assert HostGates().max_abandoned_per_name == 2 == HostGates().per_host
    assert HostGates(per_host=3).max_abandoned_per_name == 3
    assert HostGates(max_abandoned_per_name=1).max_abandoned_per_name == 1
    with pytest.raises(ValueError):
        HostGates(max_abandoned_per_name=0)


# ---- R2: wire bytes are capped too -----------------------------------------------------------------------------

class _Chunks(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    def __iter__(self):
        yield from self.chunks


def _empty_stored_blocks(n: int) -> bytes:
    """A zlib stream of ``n`` empty stored deflate blocks (each decodes to nothing), never finished."""
    return b"\x78\x01" + b"\x00\x00\x00\xff\xff" * n


def test_r2_endless_empty_deflate_blocks_stop_at_the_wire_cap():
    wire = _empty_stored_blocks(200_000)                # ~1 MB on the wire, 0 bytes decoded
    chunks = [wire[i:i + 4096] for i in range(0, len(wire), 4096)]
    tr = httpx.MockTransport(lambda r: httpx.Response(200, headers=[("content-encoding", "deflate")],
                                                      stream=_Chunks(chunks)))
    with pytest.raises(ResponseTooLarge, match="compressed"):
        bounded_request("GET", "http://x.example.com/", deadline=30.0, max_bytes=64 * 1024, transport=tr)


def test_r2_incompressible_gzip_at_exactly_max_bytes_still_passes():
    data = os.urandom(256 * 1024)
    wire = gzip.compress(data)
    assert len(wire) > len(data)                       # gzip of random data is a little larger than the data
    tr = httpx.MockTransport(lambda r: httpx.Response(200, headers=[("content-encoding", "gzip")],
                                                      stream=_Chunks([wire[i:i + 8192]
                                                                      for i in range(0, len(wire), 8192)])))
    got = bounded_request("GET", "http://x.example.com/", deadline=30.0, max_bytes=len(data), transport=tr)
    assert isinstance(got, BoundedResponse) and got.content == data


def test_r2_an_explicit_wire_cap_is_honoured_and_checked():
    wire = gzip.compress(b"a" * 100_000)
    tr = httpx.MockTransport(lambda r: httpx.Response(200, headers=[("content-encoding", "gzip")],
                                                      stream=_Chunks([wire])))
    with pytest.raises(ResponseTooLarge, match="compressed"):
        bounded_request("GET", "http://x.example.com/", deadline=30.0, max_wire_bytes=len(wire) - 1, transport=tr)
    assert bounded_request("GET", "http://x.example.com/", deadline=30.0, max_wire_bytes=len(wire),
                           transport=tr).content == b"a" * 100_000
    for bad in (0, -1, True, 1.5, dl.MAX_MAX_BYTES * 2):
        with pytest.raises(ValueError):
            bounded_request("GET", "http://x.example.com/", deadline=30.0, max_wire_bytes=bad, transport=tr)


# ---- R3: a raw-deflate first chunk over 64 KiB decodes ----------------------------------------------------------

@pytest.mark.parametrize("size", [65_537, 200_000])
def test_r3_raw_deflate_with_a_first_chunk_over_64k_decodes(size):
    data = os.urandom(size)
    c = zlib.compressobj(6, zlib.DEFLATED, -zlib.MAX_WBITS)
    raw = c.compress(data) + c.flush()
    assert len(raw) > 64 * 1024
    tr = httpx.MockTransport(lambda r: httpx.Response(200, headers=[("content-encoding", "deflate")],
                                                      stream=_Chunks([raw])))
    got = bounded_request("GET", "http://x.example.com/", deadline=30.0, transport=tr)
    assert got.content == data


# ---- Info: the strict_bool docstring is true (C5) ----------------------------------------------------------------

def test_strict_bool_doc_no_longer_claims_headers_are_untrimmed():
    doc = strict_bool.__doc__ or ""
    assert "Query strings, headers and bodies are not trimmed by anyone" not in doc
    assert "h11" in doc and "header" in doc
