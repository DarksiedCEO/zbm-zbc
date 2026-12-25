"""The one place where this service speaks to another over the network.

A call has three outcomes: an answer (status, headers, body), or ``Silent``: no connection, no answer in time, an
answer that is too long (``TOO_LONG``), a redirect. ``limit`` counts for the whole answer, not for each read, and the
size is bounded. Nothing is logged here, and no exception carries an address, a header or a body.

The headers are given in once. None of them may be Andre's: the job has no approval to give (a test reads the
source)."""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from ports import Silent

MIB = 1024 * 1024
BOTH_WAYS = 2  # socket.SHUT_RDWR; only this file may hold a socket, and it makes none itself
LOOKS_UP_S = 0.1  # how often a long question looks whether it is cut short
DEFAULT_S = 10.0  # each ``ask`` sets its own limit; this one is for a request that forgets to


def numbers_only(data: bytes) -> Any:
    """JSON without the numbers that are none: NaN and Infinity, which Python reads, and 1e999, which it makes Infinity."""

    def none(word: str) -> Any:
        raise ValueError("not a number")

    def number(text: str) -> float:
        value = float(text)
        return value if math.isfinite(value) else none(text)

    return json.loads(data, parse_constant=none, parse_float=number)


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> Any:
        try:
            return numbers_only(self.body)
        except (ValueError, RecursionError):
            raise Silent("UNREADABLE") from None

    def object(self) -> dict:
        got = self.json()
        if not isinstance(got, dict):
            raise Silent("UNREADABLE")
        return got


class _Line:
    """The socket of one question, so that whoever waits can end it. httpcore tells of it when it is there."""

    def __init__(self) -> None:
        self._lock, self._socket, self._over = threading.Lock(), None, False

    def trace(self, event: str, info: Mapping[str, Any]) -> None:
        if event in ("connection.connect_tcp.complete", "connection.start_tls.complete"):
            with self._lock:
                self._socket = info["return_value"].get_extra_info("socket")
                if self._over:
                    self._shut()

    def shut(self) -> None:
        with self._lock:
            self._over = True
            self._shut()

    def _shut(self) -> None:
        if self._socket is not None:
            try:
                self._socket.shutdown(BOTH_WAYS)
            except OSError:
                pass  # it is closed already


class Net:
    def __init__(
        self,
        base_url: str,
        headers: Mapping[str, str],
        transport: httpx.BaseTransport | None = None,
        sign: Callable[[str, str, bytes], Mapping[str, str]] | None = None,
        cut: threading.Event | None = None,
    ):
        """``cut``: once it is set, no answer is waited for any longer (``rounds.py``). What arrives then is dropped."""
        self._cut = cut
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("a neighbour's address must begin with http:// or https://")
        if any(v.strip() in ("", "Bearer") for v in headers.values()):
            raise ValueError("a neighbour's token is empty")
        self._base, self._sign = base_url.rstrip("/"), sign
        self._client = httpx.Client(
            headers=dict(headers), transport=transport, follow_redirects=False, trust_env=False, timeout=DEFAULT_S,
            limits=httpx.Limits(max_keepalive_connections=0),  # a line of its own for each question (``_Line``)
        )

    def close(self) -> None:
        self._client.close()

    def ask(
        self,
        method: str,
        path: str,
        *,
        limit: float,
        body: Any = None,
        max_bytes: int = MIB,
        headers: Mapping[str, str] | None = None,
        reasons: bool = False,
    ) -> Answer:
        """The question runs beside us and is waited for exactly ``limit``: over the name, the line, the headers and the body
        together. httpx's own limits begin anew with each byte. When the time is over its line is shut, so the thread
        ends too; what the neighbour did with the question nobody knows."""
        line = _Line()
        how = {"limit": limit, "body": body, "max_bytes": max_bytes, "headers": headers, "reasons": reasons, "line": line}
        box: list = []
        done = threading.Event()

        def question() -> None:
            try:
                box.append(self._ask(method, path, **how))
            except BaseException as e:  # noqa: BLE001 - handed to who waits
                box.append(e)
            finally:
                done.set()

        if self._cut is not None and self._cut.is_set():
            raise Silent("CUT_SHORT")
        until = time.monotonic() + limit
        threading.Thread(target=question, name="question", daemon=True).start()
        while not done.wait(max(0.0, min(until - time.monotonic(), LOOKS_UP_S if self._cut else limit))):
            if self._cut is not None and self._cut.is_set():
                line.shut()
                raise Silent("CUT_SHORT")
            if time.monotonic() >= until:
                line.shut()
                raise Silent()
        if isinstance(box[0], BaseException):
            raise box[0]
        return box[0]

    def _ask(
        self,
        method: str,
        path: str,
        *,
        limit: float,
        body: Any,
        max_bytes: int,
        headers: Mapping[str, str] | None,
        reasons: bool,
        line: _Line,
    ) -> Answer:
        """``reasons: this neighbour says in a 5xx what is wrong, so that answer is given back too."""
        until = time.monotonic() + limit
        data = None if body is None else json.dumps(body, separators=(",", ":"), allow_nan=False).encode()
        more = {**(headers or {}), **({} if data is None else {"Content-Type": "application/json"})}
        if self._sign:
            more |= self._sign(method, path, data or b"")
        try:
            with self._client.stream(
                method, self._base + path, content=data, headers=more, timeout=limit, extensions={"trace": line.trace}
            ) as r:
                got = bytearray()
                for chunk in r.iter_bytes():
                    got += chunk
                    if len(got) > max_bytes:
                        raise Silent("TOO_LONG")
                    if time.monotonic() > until:
                        raise Silent()
        except (httpx.HTTPError, httpx.InvalidURL):
            raise Silent() from None
        if (r.status_code >= 500 and not reasons) or 300 <= r.status_code < 400:
            raise Silent()
        return Answer(r.status_code, r.headers, bytes(got))
