"""A hostile local HTTP/1.1 server on 127.0.0.1 for deadline tests (zbm_guards C3). Test helper only; fake data.

Modes:
  - body drip (default): sends the status line and headers at once, then the body ONE byte per ``interval``;
  - ``drip_head=True``: sends the status line and headers one byte per ``interval`` too;
  - ``silent=True``: accepts the request and never answers.
A client with only a per-operation read timeout never times out against the drip modes (every read returns within
``interval``), which is exactly the bug class C3 is about.

Every connection thread and the accept thread stop when the ``with`` block ends; nothing outlives the test.
"""

from __future__ import annotations

import socket
import threading
import time
from types import TracebackType


class DripServer:
    def __init__(self, *, body_len: int = 400, interval: float = 0.02, drip_head: bool = False,
                 silent: bool = False, body: bytes | None = None, headers: dict[str, str] | None = None) -> None:
        self.body_len, self.interval, self.drip_head, self.silent = body_len, interval, drip_head, silent
        self.body = body if body is not None else b"x" * body_len
        self.extra_headers = headers or {}
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._sock: socket.socket | None = None
        self.bytes_sent = 0
        self.requests_seen = 0

    @property
    def port(self) -> int:
        assert self._sock is not None
        return self._sock.getsockname()[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/drip"

    @property
    def named_url(self) -> str:
        """The same server under a configured name (resolve ``drip.test`` to 127.0.0.1 with a StaticResolver)."""
        return f"http://drip.test:{self.port}/drip"

    def __enter__(self) -> DripServer:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen(16)
        s.settimeout(0.05)
        self._sock = s
        t = threading.Thread(target=self._accept_loop, name="drip-accept", daemon=True)
        t.start()
        self._threads.append(t)
        return self

    def __exit__(self, et: type[BaseException] | None, ev: BaseException | None, tb: TracebackType | None) -> None:
        self._stop.set()
        # Re-scan until every thread is gone (one overall budget): a connection thread can be registered by the
        # accept loop after a one-time snapshot of the list was taken.
        end = time.monotonic() + 5
        while (pending := [t for t in list(self._threads) if t.is_alive()]) and time.monotonic() < end:
            for t in pending:
                t.join(timeout=0.1)
        if self._sock is not None:
            self._sock.close()
        alive = [t.name for t in list(self._threads) if t.is_alive()]
        assert not alive, f"drip server threads still alive: {alive}"

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except (TimeoutError, OSError):
                continue
            t = threading.Thread(target=self._serve, args=(conn,), name="drip-conn", daemon=True)
            t.start()
            self._threads.append(t)

    def _send_slowly(self, conn: socket.socket, data: bytes) -> bool:
        for i in range(len(data)):
            if self._stop.is_set():
                return False
            try:
                conn.sendall(data[i:i + 1])
            except OSError:
                return False
            self.bytes_sent += 1
            time.sleep(self.interval)
        return True

    def _serve(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(0.05)
            head = b""
            while b"\r\n\r\n" not in head and not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except TimeoutError:
                    continue
                except OSError:
                    return
                if not chunk:
                    return
                head += chunk
            self.requests_seen += 1
            if self.silent:
                self._stop.wait()
                return
            extra = "".join(f"{k}: {v}\r\n" for k, v in self.extra_headers.items()).encode("ascii")
            status = (b"HTTP/1.1 200 OK\r\ncontent-type: text/plain\r\n" + extra +
                      b"content-length: %d\r\nconnection: close\r\n\r\n" % len(self.body))
            if self.drip_head:
                if not self._send_slowly(conn, status):
                    return
            else:
                try:
                    conn.sendall(status)
                except OSError:
                    return
            if self.interval:
                self._send_slowly(conn, self.body)
            else:
                try:
                    conn.sendall(self.body)
                    self.bytes_sent += len(self.body)
                except OSError:
                    return
