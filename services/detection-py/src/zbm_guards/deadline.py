"""C3 unbounded wait: an httpx call bounded by ONE overall deadline, not a per-operation timeout (ADR 0056).

The bug class: ``httpx.Client(timeout=5)`` bounds each socket operation, so a server that sends one byte every 4 s
keeps a call alive for as long as it likes (sweep 2026-12-11 C3-01 HttpCompliance, C3-02 HttpLedger).

This block adds no new deadline mechanism. It is the store connector's (``store_connector.net``, ADR 0020 section 4)
made reusable: ``bounded_request`` builds a fresh transport per call whose network backend is
``net.DeadlineBackend`` bound to the call's ``Deadline``. That backend runs the name lookup inside the deadline on
the shared ``DnsGate`` and bounds every connect, TLS handshake, read and write by the time left, so a response head
or body sent one byte at a time is stopped at the socket. The deadline is also checked between body chunks.

Resolvers (who may be connected to is a policy, separate from the deadline):
- default ``net.Resolver()``: the store connector's policy: DNS inside the deadline, public addresses only, no
  address literals (SSRF-safe for client-named hosts);
- ``StaticResolver({"ledger.internal": ["10.0.0.5"]})``: configured addresses only, no DNS at all, for internal
  services whose addresses are configuration;
- ``InternalResolver(names, networks)``: DNS for allowlisted names only, inside the deadline, on its own gate; every
  answer must lie in the configured networks (for internal services whose addresses move).

The default resolver also refuses IPv4-translated (``::ffff:0:0:0/96``) and ``5f00::/8`` answers, which Python's
``is_global`` accepts (rt-usurper p71); ``store_connector.net`` itself is unchanged.

``transport=`` (tests: an ``httpx.MockTransport``) replaces the socket backend; such a call is bounded between body
chunks only, so the transport must not block on its own. A transport that answers with an in-memory body
(``httpx.Response(content=...)``) has had it read and decoded by httpx before this module sees it; size and time
are still checked, the bounded decode is not.

The async form (``abounded_request``) takes any ``httpx.AsyncClient`` and runs the whole call inside
``asyncio.timeout``, which cancels a wait in progress; DNS there runs in a worker thread the cancel abandons.

Locks (guidance, shown by tests/test_guards_deadline.py::test_lock_is_not_held_across_the_wait): never hold a
shared lock across the call. Reserve under the lock, release it, make the bounded call, then take the lock again to
commit or undo. The deadline bounds how long one caller waits; only releasing the lock stops the others waiting too.

One ``Deadline`` may be passed to several calls (retries, pages): they share the one budget. A clock that steps back
expires the deadline (it never lengthens it), and ``remaining()`` never exceeds the budget.

Response bodies (red team on 465b214, rt-siphon HIGH): the raw bytes are read and decoded HERE, never inside httpx,
at most ``DECODE_STEP`` bytes of output per step, with the deadline and ``max_bytes`` checked on every step. One
content-coding layer is accepted (``gzip``/``x-gzip``/``deflate``; ``identity`` tokens are ignored); a stacked or
unknown coding raises ``ResponseRefused`` before anything is decoded; a corrupt or truncated body raises
``ResponseDecodeError``. Requests advertise ``Accept-Encoding: gzip, deflate`` unless the caller sets it.

DNS (rt-siphon p70): the default resolver takes a slot on a gate PER HOST NAME (``HOST_GATES``: 2 lookups per name,
at most 16 names resolving at once). A lookup that stalls past its caller's deadline still holds its slot until
``getaddrinfo`` returns (a thread cannot be cancelled), but it can only fill its own name's slots; the bound on
stalled threads is per_host x max_hosts. ``InternalResolver`` has its own gate.

The backend is installed through httpx's private ``HTTPTransport._pool._network_backend`` (pinned httpx 0.28.1,
httpcore 1.x), the seam ``ShopifySession`` already uses; a call fails closed (``RuntimeError``) if it is missing.
"""

from __future__ import annotations

import asyncio
import ipaddress
import math
import threading
import time
import zlib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import httpcore
import httpx

from store_connector.net import DeadlineBackend, DnsGate, Resolver, ip_literal, system_resolve

__all__ = ["ACCEPT_ENCODING", "DECODE_STEP", "DEFAULT_MAX_BYTES", "HOST_GATES", "MAX_DEADLINE_S", "MAX_MAX_BYTES",
           "BoundedResponse", "Deadline", "DeadlineExceeded", "HostGates", "InternalResolver", "ResponseDecodeError",
           "ResponseRefused", "ResponseTooLarge", "StaticResolver", "abounded_request", "bounded_request"]

MAX_DEADLINE_S: Final = 900.0
DEFAULT_MAX_BYTES: Final = 8 * 1024 * 1024
MAX_MAX_BYTES: Final = 256 * 1024 * 1024
DECODE_STEP: Final = 64 * 1024
ACCEPT_ENCODING: Final = "gzip, deflate"
_EXTRA_REFUSED_V6: Final = (ipaddress.ip_network("::ffff:0:0:0/96"), ipaddress.ip_network("5f00::/8"))

ResolverFn = Callable[[str, int, float], list[str]]


class DeadlineExceeded(TimeoutError):
    """The overall deadline passed. The message never carries the URL, headers or body."""


class ResponseTooLarge(ValueError):
    """The response body grew past ``max_bytes``; reading stopped there."""


class ResponseRefused(ValueError):
    """The response uses a content coding this module does not decode (stacked layers, or not gzip/deflate)."""


class ResponseDecodeError(ValueError):
    """The compressed body is corrupt or truncated."""


class Deadline:
    """A monotonic budget of ``seconds`` that starts when it is created."""

    __slots__ = ("_broken", "_clock", "_end", "_last", "seconds")

    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= MAX_DEADLINE_S:
            raise ValueError(f"deadline must be a finite number of seconds in (0, {MAX_DEADLINE_S:g}]")
        self.seconds = seconds
        self._clock = clock
        self._last = clock()
        self._end = self._last + seconds
        self._broken = False

    @property
    def clock(self) -> Callable[[], float]:
        return self._clock

    @property
    def end(self) -> float:
        return self._end

    def remaining(self) -> float:
        """Seconds left, never more than the budget; 0.0 for good once the clock has been seen stepping back."""
        if self._broken:
            return 0.0
        now = self._clock()
        if now < self._last:
            self._broken = True
            return 0.0
        self._last = now
        return min(self._end - now, float(self.seconds))

    def now(self) -> float:
        """A clock reading for ``net.DeadlineBackend``: ``end - remaining()``, so a step back cannot lengthen a call."""
        return self._end - self.remaining()

    def expired(self) -> bool:
        return self.remaining() <= 0

    def check(self) -> None:
        if self.expired():
            raise DeadlineExceeded(f"overall deadline of {self.seconds:g}s exceeded")


class StaticResolver:
    """Resolves only configured hosts to configured address literals; no DNS. Unknown hosts are refused."""

    def __init__(self, hosts: Mapping[str, Sequence[str]]) -> None:
        table: dict[str, tuple[str, ...]] = {}
        for host, addrs in hosts.items():
            if type(host) is not str or not host or isinstance(addrs, str):
                raise ValueError("hosts maps a host name to a list of address literals")
            got = tuple(addrs)
            if not got or any(type(a) is not str or ip_literal(a) is None for a in got):
                raise ValueError("every address must be an IP address literal")
            table[host.lower()] = got
        if not table:
            raise ValueError("at least one host")
        self._table = table

    def __call__(self, host: str, port: int, timeout: float) -> list[str]:
        if timeout <= 0:
            raise httpcore.ConnectTimeout("the deadline has passed")
        addrs = self._table.get(host.lower())
        if addrs is None:
            raise httpcore.ConnectError("the host is not configured")
        return list(addrs)


class HostGates:
    """One ``DnsGate`` per host name: ``per_host`` lookups per name, at most ``max_hosts`` names with a gate."""

    def __init__(self, *, per_host: int = 2, max_hosts: int = 16) -> None:
        if per_host < 1 or max_hosts < 1:
            raise ValueError("per_host and max_hosts must be at least 1")
        self.per_host, self.max_hosts = per_host, max_hosts
        self._lock = threading.Lock()
        self._gates: dict[str, DnsGate] = {}

    def peek(self, host: str) -> DnsGate | None:
        with self._lock:
            return self._gates.get(host.lower())

    def for_host(self, host: str) -> DnsGate | None:
        """The name's gate; None when ``max_hosts`` names are all busy resolving (fail closed)."""
        key = host.lower()
        with self._lock:
            gate = self._gates.get(key)
            if gate is not None:
                return gate
            if len(self._gates) >= self.max_hosts:
                for name in [n for n, g in self._gates.items() if g.busy == 0]:
                    del self._gates[name]
            if len(self._gates) >= self.max_hosts:
                return None
            gate = self._gates[key] = DnsGate(self.per_host)
            return gate


HOST_GATES: Final = HostGates()


def _extra_refused(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return isinstance(addr, ipaddress.IPv6Address) and any(addr in n for n in _EXTRA_REFUSED_V6)


class _DefaultResolver:
    """``net.Resolver`` (public addresses only, no literals) on this host's gate, plus the extra v6 refusals."""

    def __call__(self, host: str, port: int, timeout: float) -> list[str]:
        gate = HOST_GATES.for_host(host)
        if gate is None:
            raise httpcore.ConnectError("too many host names are being resolved at once")
        addrs = Resolver(gate=gate)(host, port, timeout)
        if any(_extra_refused(a) for a in addrs):
            raise httpcore.ConnectError("the host resolved to a non-public address")
        return addrs


def _gated_lookup(resolve: Callable[[str, int], list[str]], gate: DnsGate, host: str, port: int,
                  timeout: float) -> list[str]:
    if timeout <= 0:
        raise httpcore.ConnectTimeout("the deadline has passed")
    slot = gate.try_take()
    if slot is None:
        raise httpcore.ConnectError("every DNS worker is busy")
    box: dict[str, Any] = {}
    done = threading.Event()

    def work() -> None:
        try:
            box["addrs"] = resolve(host, port)
        except BaseException as exc:  # noqa: BLE001 - reported to the waiting caller as a connect error
            box["error"] = exc
        finally:
            slot.release()
            done.set()
    threading.Thread(target=work, name="zbm-guards-dns", daemon=True).start()
    if not done.wait(timeout):
        raise httpcore.ConnectTimeout("the host did not resolve within the deadline")
    if "error" in box:
        raise httpcore.ConnectError("the host does not resolve")
    return list(box["addrs"])


class InternalResolver:
    """DNS for allowlisted names only, inside the deadline, on its own gate; answers must lie in ``networks``."""

    def __init__(self, names: Iterable[str], networks: Iterable[str], *, workers: int = 2,
                 resolve: Callable[[str, int], list[str]] = system_resolve) -> None:
        if isinstance(names, str) or isinstance(networks, str):
            raise ValueError("names and networks are lists")
        self._names = frozenset(n.lower() for n in names)
        if not self._names or any(type(n) is not str or not n for n in self._names):
            raise ValueError("at least one non-empty host name")
        try:
            self._nets = tuple(ipaddress.ip_network(n) for n in networks)
        except (TypeError, ValueError):
            raise ValueError("networks must be CIDR ranges") from None
        if not self._nets:
            raise ValueError("at least one network")
        self._gate = DnsGate(workers)
        self._resolve = resolve

    def __call__(self, host: str, port: int, timeout: float) -> list[str]:
        if ip_literal(host) is not None:
            raise httpcore.ConnectError("an address literal is never connected to")
        if host.lower() not in self._names:
            raise httpcore.ConnectError("the host is not on the allowlist")
        addrs = _gated_lookup(self._resolve, self._gate, host.lower(), port, timeout)
        out: list[str] = []
        for a in addrs:
            ip = ip_literal(a) if isinstance(a, str) else None
            if ip is None or not any(ipaddress.ip_address(ip) in n for n in self._nets):
                raise httpcore.ConnectError("the host resolved outside the configured networks")
            out.append(ip)
        if not out:
            raise httpcore.ConnectError("the host does not resolve")
        return out


# ---- content decoding ---------------------------------------------------------------------------------------------

def _coding(headers: httpx.Headers) -> str | None:
    tokens = [t.strip().lower() for v in headers.get_list("content-encoding") for t in v.split(",")]
    tokens = [t for t in tokens if t and t != "identity"]
    if not tokens:
        return None
    if len(tokens) > 1:
        raise ResponseRefused("more than one content-coding layer")
    (only,) = tokens
    if only in ("gzip", "x-gzip"):
        return "gzip"
    if only == "deflate":
        return "deflate"
    raise ResponseRefused("unsupported content-coding")


class _Decoder:
    """Decodes one content-coding layer, yielding at most DECODE_STEP bytes per piece."""

    def __init__(self, coding: str | None) -> None:
        self._coding = coding
        self._raw_deflate = False
        self._started = False
        self._d = self._new() if coding else None

    def _new(self) -> Any:
        if self._coding == "gzip":
            return zlib.decompressobj(16 + zlib.MAX_WBITS)
        return zlib.decompressobj(-zlib.MAX_WBITS if self._raw_deflate else zlib.MAX_WBITS)

    def _step(self, buf: bytes) -> bytes:
        try:
            out = self._d.decompress(buf, DECODE_STEP)
        except zlib.error:
            if self._coding == "deflate" and not self._started and not self._raw_deflate:
                self._raw_deflate = True                 # "deflate" sent as a raw stream (no zlib header)
                self._d = self._new()
                return self._step(buf)
            raise ResponseDecodeError("the compressed body does not decode") from None
        self._started = True
        return out

    def feed(self, data: bytes) -> Iterator[bytes]:
        if self._d is None:
            for i in range(0, len(data), DECODE_STEP):
                yield data[i:i + DECODE_STEP]
            return
        buf = data
        while True:
            out = self._step(buf)
            if out:
                yield out
            if self._d.eof:
                rest = self._d.unused_data
                if self._coding == "gzip" and rest[:2] == b"\x1f\x8b":
                    self._d = self._new()              # another gzip member follows
                    buf = rest
                    continue
                return
            buf = self._d.unconsumed_tail
            if not buf and len(out) < DECODE_STEP:
                return

    def finish(self) -> None:
        if self._d is not None and self._started and not self._d.eof:
            raise ResponseDecodeError("the compressed body is truncated")


def _with_accept_encoding(kwargs: dict[str, Any]) -> dict[str, Any]:
    headers = httpx.Headers(kwargs.get("headers"))
    if "accept-encoding" not in headers:
        headers["accept-encoding"] = ACCEPT_ENCODING
    return {**kwargs, "headers": headers}


@dataclass(frozen=True, slots=True)
class BoundedResponse:
    status_code: int
    headers: httpx.Headers
    content: bytes


def _setup(deadline: float | Deadline, max_bytes: int, kwargs: dict[str, Any]) -> Deadline:
    if "timeout" in kwargs:
        raise TypeError("no per-request timeout; the overall deadline replaces it")
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_MAX_BYTES:
        raise ValueError(f"max_bytes must be an int in 1..{MAX_MAX_BYTES}")
    d = deadline if isinstance(deadline, Deadline) else Deadline(deadline)
    d.check()
    return d


def _deadline_transport(d: Deadline, resolver: ResolverFn | None) -> httpx.HTTPTransport:
    transport = httpx.HTTPTransport(trust_env=False)
    pool = getattr(transport, "_pool", None)
    if pool is None or not hasattr(pool, "_network_backend"):
        raise RuntimeError("httpx's transport has no network backend seam; refusing a call without a deadline")
    pool._network_backend = DeadlineBackend(d.now, d.end,
                                            resolver=resolver if resolver is not None else _DefaultResolver())
    return transport


def _take(body: bytearray, chunk: bytes, d: Deadline, max_bytes: int) -> None:
    d.check()
    body += chunk
    if len(body) > max_bytes:
        raise ResponseTooLarge(f"response body exceeds {max_bytes} bytes")


def bounded_request(method: str, url: str, *, deadline: float | Deadline, max_bytes: int = DEFAULT_MAX_BYTES,
                    resolver: ResolverFn | None = None, transport: httpx.BaseTransport | None = None,
                    **request_kwargs: Any) -> BoundedResponse:
    """Send one request and read the whole response within ``deadline`` (seconds, or a shared ``Deadline``).

    ``request_kwargs`` go to ``httpx.Client.build_request`` (content, json, headers, params, ...); ``timeout`` is
    refused. No redirects are followed and no proxy or environment settings are read. Raises ``DeadlineExceeded``
    (a ``TimeoutError``) when the deadline passes in any phase, ``ResponseTooLarge`` past ``max_bytes`` of decoded
    body, ``ResponseRefused`` / ``ResponseDecodeError`` for a coding it will not or cannot decode; any other httpx
    error (refused connection, unresolvable or refused host) propagates unchanged.
    """
    d = _setup(deadline, max_bytes, request_kwargs)
    tr = transport if transport is not None else _deadline_transport(d, resolver)
    body = bytearray()
    try:
        # The transport is always explicit, so httpx applies no environment proxy (it reads them only when
        # transport is None); tests/test_guards_deadline.py::test_proxy_settings_in_the_environment_are_ignored.
        # Per-operation timeout = the whole budget; DeadlineBackend clamps each operation to the time left.
        with httpx.Client(transport=tr, follow_redirects=False, timeout=httpx.Timeout(d.seconds)) as client:
            request = client.build_request(method, url, **_with_accept_encoding(request_kwargs))
            response = client.send(request, stream=True)
            try:
                if response.is_stream_consumed:
                    # A transport that built its answer in memory (httpx.MockTransport with content=...) has
                    # already had httpx read and decode it; only the size and time checks remain possible.
                    for piece in _Decoder(None).feed(response.content):
                        _take(body, piece, d, max_bytes)
                else:
                    decoder = _Decoder(_coding(response.headers))
                    for raw in response.iter_raw():
                        d.check()
                        for piece in decoder.feed(raw):
                            _take(body, piece, d, max_bytes)
                    decoder.finish()
            finally:
                response.close()
    except httpx.TimeoutException:
        raise DeadlineExceeded(f"overall deadline of {d.seconds:g}s exceeded") from None
    return BoundedResponse(response.status_code, response.headers, bytes(body))


async def abounded_request(client: httpx.AsyncClient, method: str, url: str, *, deadline: float | Deadline,
                           max_bytes: int = DEFAULT_MAX_BYTES, **request_kwargs: Any) -> BoundedResponse:
    """The async form: any ``AsyncClient``; the whole call is cancelled at the deadline."""
    d = _setup(deadline, max_bytes, request_kwargs)
    body = bytearray()
    try:
        async with asyncio.timeout(d.remaining()):
            request = client.build_request(method, url, **_with_accept_encoding(request_kwargs))
            response = await client.send(request, stream=True)
            try:
                if response.is_stream_consumed:
                    for piece in _Decoder(None).feed(response.content):
                        _take(body, piece, d, max_bytes)
                else:
                    decoder = _Decoder(_coding(response.headers))
                    async for raw in response.aiter_raw():
                        d.check()
                        for piece in decoder.feed(raw):
                            _take(body, piece, d, max_bytes)
                    decoder.finish()
            finally:
                await response.aclose()
    except (httpx.TimeoutException, TimeoutError):
        raise DeadlineExceeded(f"overall deadline of {d.seconds:g}s exceeded") from None
    return BoundedResponse(response.status_code, response.headers, bytes(body))
