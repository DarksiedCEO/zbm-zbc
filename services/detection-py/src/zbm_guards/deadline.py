"""C3 unbounded wait: an httpx call bounded by ONE overall deadline, not a per-operation timeout (ADR 0056).

The bug class: ``httpx.Client(timeout=5)`` bounds each socket operation, so a server that sends one byte every 4 s
keeps a call alive for as long as it likes. ``bounded_request`` gives the whole call (pool wait, connect, write,
response head and every body chunk) one deadline:

- sync: the client must come from ``deadline_client()``. Its network backend clamps EVERY socket read, write and
  connect to the time left on the active deadline (httpcore reads the response head with one timeout fetched once,
  so a head sent one byte at a time is only stopped at the socket level); the pool wait gets the time left through
  the request's ``timeout`` extension; the deadline is checked again between body chunks. A
  ``deadline_client(transport=...)`` built on a caller's transport (a MockTransport in tests) is bounded between
  chunks only: such a transport must not block on its own. ``bounded_request`` refuses any other client;
- async: any ``httpx.AsyncClient``; the whole call runs inside ``asyncio.timeout``, which cancels a wait that is in
  progress, plus the same extension and between-chunk checks.

The backend wrap uses httpx's private ``HTTPTransport._pool._network_backend`` (pinned httpx 0.28.1, httpcore 1.x),
the same seam the store connector's ``DeadlineBackend`` uses; ``deadline_client()`` fails closed (``RuntimeError``)
if that seam is missing, and a test pins it.

Not covered by the sync form: DNS resolution (``getaddrinfo`` has no timeout; resolve through a gate like the store
connector's ``DnsGate``, or call literal addresses). The async form's ``asyncio.timeout`` stops waiting for it but
cannot stop the resolver thread.

Locks (guidance, shown by tests/test_guards_deadline.py::test_lock_is_not_held_across_the_wait): never hold a
shared lock across the call. Reserve under the lock, release it, make the bounded call, then take the lock again
to commit or undo the reservation. The deadline bounds how long one caller waits; only releasing the lock stops
every other caller waiting with it.

One ``Deadline`` may be passed to several calls (retries, pages): they share the one budget.
"""

from __future__ import annotations

import asyncio
import math
import time
import weakref
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Final

import httpcore
import httpx

__all__ = ["DEFAULT_MAX_BYTES", "MAX_DEADLINE_S", "MAX_MAX_BYTES", "BoundedResponse", "Deadline", "DeadlineExceeded",
           "DeadlineMisuse", "ResponseTooLarge", "abounded_request", "bounded_request", "deadline_client"]

MAX_DEADLINE_S: Final = 900.0
DEFAULT_MAX_BYTES: Final = 8 * 1024 * 1024
MAX_MAX_BYTES: Final = 256 * 1024 * 1024
_MIN_PHASE_S: Final = 0.001             # a socket timeout of 0 would mean non-blocking, not "expired"
_PHASES: Final = frozenset({"connect", "read", "write", "pool"})


class DeadlineExceeded(TimeoutError):
    """The overall deadline passed. The message never carries the URL, headers or body."""


class ResponseTooLarge(ValueError):
    """The response body grew past ``max_bytes``; reading stopped there."""


class DeadlineMisuse(TypeError):
    """A sync call on a client that cannot enforce the deadline at the socket (not made by ``deadline_client``)."""


class Deadline:
    """A monotonic budget of ``seconds`` that starts when it is created."""

    __slots__ = ("_clock", "_end", "seconds")

    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= MAX_DEADLINE_S:
            raise ValueError(f"deadline must be a finite number of seconds in (0, {MAX_DEADLINE_S:g}]")
        self.seconds = seconds
        self._clock = clock
        self._end = clock() + seconds

    def remaining(self) -> float:
        return self._end - self._clock()

    def expired(self) -> bool:
        return self.remaining() <= 0

    def check(self) -> None:
        if self.expired():
            raise DeadlineExceeded(f"overall deadline of {self.seconds:g}s exceeded")


class _PhaseTimeouts(dict[str, float | None]):
    """httpcore's ``timeout`` extension, answering every phase with the time left on the deadline."""

    def __init__(self, deadline: Deadline) -> None:
        super().__init__(dict.fromkeys(_PHASES))
        self._deadline = deadline

    def _left(self) -> float:
        return max(self._deadline.remaining(), _MIN_PHASE_S)

    def get(self, key: str, default: Any = None) -> Any:    # type: ignore[override]
        if key in _PHASES:
            return self._left()
        return default

    def __getitem__(self, key: str) -> float:
        if key in _PHASES:
            return self._left()
        raise KeyError(key)


# ---- socket-level clamp (sync) --------------------------------------------------------------------------------

_ACTIVE: ContextVar[Deadline | None] = ContextVar("zbm_guards_active_deadline", default=None)
_GUARDED: weakref.WeakSet[httpx.Client] = weakref.WeakSet()


def _clamp(timeout: float | None, exc: type[Exception]) -> float | None:
    d = _ACTIVE.get()
    if d is None:
        return timeout
    left = d.remaining()
    if left <= 0:
        raise exc("the overall deadline has passed")
    return left if timeout is None else min(timeout, left)


class _DeadlineStream(httpcore.NetworkStream):
    def __init__(self, inner: httpcore.NetworkStream) -> None:
        self._inner = inner

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._inner.read(max_bytes, _clamp(timeout, httpcore.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._inner.write(buffer, _clamp(timeout, httpcore.WriteTimeout))

    def close(self) -> None:
        self._inner.close()

    def start_tls(self, ssl_context: Any, server_hostname: str | None = None,
                  timeout: float | None = None) -> httpcore.NetworkStream:
        return _DeadlineStream(self._inner.start_tls(ssl_context, server_hostname,
                                                     _clamp(timeout, httpcore.ConnectTimeout)))

    def get_extra_info(self, info: str) -> Any:
        return self._inner.get_extra_info(info)


class _DeadlineBackend(httpcore.NetworkBackend):
    def __init__(self, inner: httpcore.NetworkBackend) -> None:
        self._inner = inner

    def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                    socket_options: Iterable[Any] | None = None) -> httpcore.NetworkStream:
        return _DeadlineStream(self._inner.connect_tcp(host, port, _clamp(timeout, httpcore.ConnectTimeout),
                                                       local_address, socket_options))

    def connect_unix_socket(self, path: str, timeout: float | None = None,
                            socket_options: Iterable[Any] | None = None) -> httpcore.NetworkStream:
        return _DeadlineStream(self._inner.connect_unix_socket(path, _clamp(timeout, httpcore.ConnectTimeout),
                                                               socket_options))

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


_REFUSED_CLIENT_KWARGS: Final = frozenset({"timeout", "trust_env", "proxy", "mounts", "transport"})


def deadline_client(*, transport: httpx.BaseTransport | None = None, **client_kwargs: Any) -> httpx.Client:
    """An ``httpx.Client`` that ``bounded_request`` accepts (``trust_env=False``, no proxy or mounts).

    Without ``transport``: a fresh ``HTTPTransport`` whose network backend clamps every socket operation to the
    active deadline. With ``transport``: that transport as given, bounded between body chunks only.
    """
    refused = _REFUSED_CLIENT_KWARGS & set(client_kwargs)
    if refused:
        raise TypeError(f"deadline_client does not take {sorted(refused)}")
    if transport is None:
        transport = httpx.HTTPTransport(trust_env=False)
        pool = getattr(transport, "_pool", None)
        backend = getattr(pool, "_network_backend", None)
        if not isinstance(backend, httpcore.NetworkBackend):
            raise RuntimeError("httpx's transport has no network backend seam; refusing to make a client that "
                               "cannot hold a deadline")
        pool._network_backend = _DeadlineBackend(backend)      # type: ignore[union-attr]
    client = httpx.Client(transport=transport, trust_env=False, **client_kwargs)
    _GUARDED.add(client)
    return client


@dataclass(frozen=True, slots=True)
class BoundedResponse:
    status_code: int
    headers: httpx.Headers
    content: bytes


def _setup(deadline: float | Deadline, max_bytes: int, kwargs: dict[str, Any]) -> Deadline:
    if "timeout" in kwargs:
        raise TypeError("bounded_request takes no per-request timeout; the overall deadline replaces it")
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_MAX_BYTES:
        raise ValueError(f"max_bytes must be an int in 1..{MAX_MAX_BYTES}")
    d = deadline if isinstance(deadline, Deadline) else Deadline(deadline)
    d.check()
    return d


def _build(client: httpx.Client | httpx.AsyncClient, method: str, url: str, d: Deadline,
           kwargs: dict[str, Any]) -> httpx.Request:
    request = client.build_request(method, url, **kwargs)
    request.extensions = {**request.extensions, "timeout": _PhaseTimeouts(d)}
    return request


def _take(body: bytearray, chunk: bytes, d: Deadline, max_bytes: int) -> None:
    d.check()
    body += chunk
    if len(body) > max_bytes:
        raise ResponseTooLarge(f"response body exceeds {max_bytes} bytes")


def bounded_request(client: httpx.Client, method: str, url: str, *, deadline: float | Deadline,
                    max_bytes: int = DEFAULT_MAX_BYTES, **request_kwargs: Any) -> BoundedResponse:
    """Send one request on ``client`` (from ``deadline_client``) and read the whole response within ``deadline``.

    ``deadline`` is seconds or a shared ``Deadline``.

    ``request_kwargs`` go to ``client.build_request`` (content, json, headers, params, ...); ``timeout`` is refused.
    Raises ``DeadlineExceeded`` (a ``TimeoutError``) when the deadline passes in any phase, ``ResponseTooLarge`` past
    ``max_bytes`` of decoded body; other httpx transport errors propagate unchanged.
    """
    if client not in _GUARDED:
        raise DeadlineMisuse("bounded_request needs a client from deadline_client()")
    d = _setup(deadline, max_bytes, request_kwargs)
    request = _build(client, method, url, d, request_kwargs)
    body = bytearray()
    token = _ACTIVE.set(d)
    try:
        response = client.send(request, stream=True)
        try:
            for chunk in response.iter_bytes():
                _take(body, chunk, d, max_bytes)
        finally:
            response.close()
    except httpx.TimeoutException:
        raise DeadlineExceeded(f"overall deadline of {d.seconds:g}s exceeded") from None
    finally:
        _ACTIVE.reset(token)
    return BoundedResponse(response.status_code, response.headers, bytes(body))


async def abounded_request(client: httpx.AsyncClient, method: str, url: str, *, deadline: float | Deadline,
                           max_bytes: int = DEFAULT_MAX_BYTES, **request_kwargs: Any) -> BoundedResponse:
    """The async form of ``bounded_request``; additionally cancels an in-progress wait at the deadline."""
    d = _setup(deadline, max_bytes, request_kwargs)
    request = _build(client, method, url, d, request_kwargs)
    body = bytearray()
    try:
        async with asyncio.timeout(d.remaining()):
            response = await client.send(request, stream=True)
            try:
                async for chunk in response.aiter_bytes():
                    _take(body, chunk, d, max_bytes)
            finally:
                await response.aclose()
    except (httpx.TimeoutException, TimeoutError) as e:
        if isinstance(e, DeadlineExceeded):
            raise
        raise DeadlineExceeded(f"overall deadline of {d.seconds:g}s exceeded") from None
    return BoundedResponse(response.status_code, response.headers, bytes(body))
