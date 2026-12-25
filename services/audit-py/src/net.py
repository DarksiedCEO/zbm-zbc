"""The one place where this service speaks to another over the network.

A call has three outcomes: an answer (status, headers, body), or ``Silent``: no connection, no answer in time, an
answer that is too long (``TOO_LONG``), a redirect. ``limit`` counts for the whole answer, not for each read, and the
size is bounded. Nothing is logged here, and no exception carries an address, a header or a body.

The headers are given in once. None of them may be Andre's: the job has no approval to give (a test reads the
source)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from ports import Silent

MIB = 1024 * 1024
DEFAULT_S = 10.0  # each ``ask`` sets its own limit; this one is for a request that forgets to


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str]
    body: bytes

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except (ValueError, RecursionError):
            raise Silent("UNREADABLE") from None

    def object(self) -> dict:
        got = self.json()
        if not isinstance(got, dict):
            raise Silent("UNREADABLE")
        return got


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
            headers=dict(headers), transport=transport, follow_redirects=False, trust_env=False, timeout=DEFAULT_S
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
        how = {"limit": limit, "body": body, "max_bytes": max_bytes, "headers": headers, "reasons": reasons}
        if self._cut is None:
            return self._ask(method, path, **how)
        box: list = []
        done = threading.Event()

        def ask() -> None:
            try:
                box.append(self._ask(method, path, **how))
            except BaseException as e:  # noqa: BLE001 - handed to who waits
                box.append(e)
            finally:
                done.set()

        if self._cut.is_set():
            raise Silent("CUT_SHORT")
        threading.Thread(target=ask, name="long-question", daemon=True).start()
        while not done.wait(0.1):
            if self._cut.is_set():
                raise Silent("CUT_SHORT")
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
    ) -> Answer:
        """``reasons: this neighbour says in a 5xx what is wrong, so that answer is given back too."""
        until = time.monotonic() + limit
        data = None if body is None else json.dumps(body, separators=(",", ":"), allow_nan=False).encode()
        more = {**(headers or {}), **({} if data is None else {"Content-Type": "application/json"})}
        if self._sign:
            more |= self._sign(method, path, data or b"")
        try:
            with self._client.stream(method, self._base + path, content=data, headers=more, timeout=limit) as r:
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
