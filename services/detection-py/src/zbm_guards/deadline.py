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
  services whose addresses are configuration.

``transport=`` (tests: an ``httpx.MockTransport``) replaces the socket backend; such a call is bounded between body
chunks only, so the transport must not block on its own.

The async form (``abounded_request``) takes any ``httpx.AsyncClient`` and runs the whole call inside
``asyncio.timeout``, which cancels a wait in progress; DNS there runs in a worker thread the cancel abandons.

Locks (guidance, shown by tests/test_guards_deadline.py::test_lock_is_not_held_across_the_wait): never hold a
shared lock across the call. Reserve under the lock, release it, make the bounded call, then take the lock again to
commit or undo. The deadline bounds how long one caller waits; only releasing the lock stops the others waiting too.

One ``Deadline`` may be passed to several calls (retries, pages): they share the one budget.

The backend is installed through httpx's private ``HTTPTransport._pool._network_backend`` (pinned httpx 0.28.1,
httpcore 1.x), the seam ``ShopifySession`` already uses; a call fails closed (``RuntimeError``) if it is missing.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import httpcore
import httpx

from store_connector.net import DeadlineBackend, Resolver, ip_literal

__all__ = ["DEFAULT_MAX_BYTES", "MAX_DEADLINE_S", "MAX_MAX_BYTES", "BoundedResponse", "Deadline", "DeadlineExceeded",
           "ResponseTooLarge", "StaticResolver", "abounded_request", "bounded_request"]

MAX_DEADLINE_S: Final = 900.0
DEFAULT_MAX_BYTES: Final = 8 * 1024 * 1024
MAX_MAX_BYTES: Final = 256 * 1024 * 1024

ResolverFn = Callable[[str, int, float], list[str]]


class DeadlineExceeded(TimeoutError):
    """The overall deadline passed. The message never carries the URL, headers or body."""


class ResponseTooLarge(ValueError):
    """The response body grew past ``max_bytes``; reading stopped there."""


class Deadline:
    """A monotonic budget of ``seconds`` that starts when it is created."""

    __slots__ = ("_clock", "_end", "seconds")

    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= MAX_DEADLINE_S:
            raise ValueError(f"deadline must be a finite number of seconds in (0, {MAX_DEADLINE_S:g}]")
        self.seconds = seconds
        self._clock = clock
        self._end = clock() + seconds

    @property
    def clock(self) -> Callable[[], float]:
        return self._clock

    @property
    def end(self) -> float:
        return self._end

    def remaining(self) -> float:
        return self._end - self._clock()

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
    pool._network_backend = DeadlineBackend(d.clock, d.end, resolver=resolver if resolver is not None else Resolver())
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
    body; any other httpx error (refused connection, unresolvable or refused host) propagates unchanged.
    """
    d = _setup(deadline, max_bytes, request_kwargs)
    tr = transport if transport is not None else _deadline_transport(d, resolver)
    body = bytearray()
    try:
        # The transport is always explicit, so httpx applies no environment proxy (it reads them only when
        # transport is None); tests/test_guards_deadline.py::test_proxy_settings_in_the_environment_are_ignored.
        # Per-operation timeout = the whole budget; DeadlineBackend clamps each operation to the time left.
        with httpx.Client(transport=tr, follow_redirects=False, timeout=httpx.Timeout(d.seconds)) as client:
            request = client.build_request(method, url, **request_kwargs)
            response = client.send(request, stream=True)
            try:
                for chunk in response.iter_bytes():
                    _take(body, chunk, d, max_bytes)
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
            request = client.build_request(method, url, **request_kwargs)
            response = await client.send(request, stream=True)
            try:
                async for chunk in response.aiter_bytes():
                    _take(body, chunk, d, max_bytes)
            finally:
                await response.aclose()
    except (httpx.TimeoutException, TimeoutError):
        raise DeadlineExceeded(f"overall deadline of {d.seconds:g}s exceeded") from None
    return BoundedResponse(response.status_code, response.headers, bytes(body))
