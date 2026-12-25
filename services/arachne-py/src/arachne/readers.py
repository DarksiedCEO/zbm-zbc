"""Pages are read in a child process: hostile markup can cost it its time or its memory, never the crawler's."""

from __future__ import annotations

import contextlib
import json
import os
import resource
import select
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import BinaryIO

HTML = ("text/html", "application/xhtml+xml")
DEADLINE_S = 20.0
MEMORY = 1024 ** 3
_SRC = Path(__file__).resolve().parents[1]


class ReaderFailed(RuntimeError):
    """The page took the reader's time, memory or life."""


def is_html(headers: dict, body: bytes) -> bool:
    kind = headers.get("content-type", "").split(";")[0].strip().lower()
    return kind in HTML or (not kind and body.lstrip()[:1] == b"<")


class Reader:
    """Callable from any thread; each thread has a child of its own."""

    def __init__(self, deadline_s: float = DEADLINE_S, memory: int = MEMORY):
        self.deadline_s, self.memory = deadline_s, memory
        self.local, self.children, self.lock = threading.local(), [], threading.Lock()

    def __call__(self, url: str, body: bytes, headers: dict) -> dict | None:
        if not is_html(headers, body):
            return None
        child = getattr(self.local, "child", None)
        if child is not None and child.poll() is not None:
            self._end(child)
            child = None
        if child is None:
            child = self.local.child = self._start()
        head = json.dumps({"url": url, "headers": headers}).encode()
        try:
            return self._ask(child, struct.pack(">II", len(head), len(body)) + head + body)
        except (OSError, EOFError, ValueError) as exc:
            self._end(child)
            raise ReaderFailed(type(exc).__name__) from None

    def _start(self) -> subprocess.Popen:
        child = subprocess.Popen([sys.executable, "-I", "-B", __file__, str(self.memory)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LANG": "C.UTF-8"}, cwd="/")
        os.set_blocking(child.stdin.fileno(), False)
        with self.lock:
            self.children.append(child)
        return child

    def _ask(self, child: subprocess.Popen, message: bytes) -> dict:
        end, sent, got = time.monotonic() + self.deadline_s, memoryview(message), bytearray()
        into, out = child.stdin.fileno(), child.stdout.fileno()
        while len(got) < 4 or len(got) < 4 + struct.unpack(">I", got[:4])[0]:
            left = end - time.monotonic()
            readable, writable, _ = select.select([out], [into] if sent else [], [], max(0, left))
            if left <= 0 or not (readable or writable):
                raise TimeoutError
            if writable:
                sent = sent[os.write(into, sent[:65536]):]
            if readable:
                chunk = os.read(out, 1 << 20)
                if not chunk:
                    raise EOFError
                got += chunk
        return json.loads(got[4:])

    def _end(self, child: subprocess.Popen) -> None:
        child.kill()
        child.wait()
        child.stdout.close()
        with contextlib.suppress(OSError):
            child.stdin.close()
        with self.lock:
            if child in self.children:
                self.children.remove(child)

    def close(self) -> None:
        for child in list(self.children):
            self._end(child)


def _exactly(source: BinaryIO, size: int) -> bytes:
    data = source.read(size)
    if len(data) != size:
        raise SystemExit(0)
    return data


def _child() -> None:
    limit = int(sys.argv[1])
    with contextlib.suppress(ValueError, OSError):      # macOS does not take RLIMIT_AS; the deadline holds there
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    sys.path.insert(0, str(_SRC))
    from arachne.extract import extract
    source, sink = sys.stdin.buffer, sys.stdout.buffer
    while True:
        head, body = struct.unpack(">II", _exactly(source, 8))
        ask = json.loads(_exactly(source, head))
        answer = json.dumps(extract(_exactly(source, body), ask["url"], ask["headers"])).encode()
        sink.write(struct.pack(">I", len(answer)) + answer)
        sink.flush()


if __name__ == "__main__":
    _child()
