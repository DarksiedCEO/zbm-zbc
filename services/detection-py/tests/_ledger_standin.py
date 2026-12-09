"""A localhost stand-in for ledger-rust's event routes, for process-restart tests of the re-check (Lane C).

It follows services/ledger-rust/src/bin/server.rs as read at 8d62776 (cargo cannot build ledger-rust offline on this
box, so the real binary is not used):
- ``POST /ledger/events``: ``EventInput`` body (unknown fields refused, 400); 201 new, 200 the same content again, 409
  the same event_id with other content (``handle_event``, ``EventEntry::same_content_as``).
- ``GET /ledger/entries?after_seq=&limit=&department=&event_type=``: strict query (``parse_entries_query``: only those
  keys, each at most once, digits or ``[a-z0-9_]{1,64}``, limit 1-10000, default 1000; anything else 400); entries
  with seq > after_seq in seq order, filtered, at most ``limit`` (``entries_selected``); each entry is ``EventEntry``
  serialized with ``kind: "event"`` (lib.rs ``LedgerEntry``).
- Bearer auth on every route (401).
``faults`` makes the next N event writes record the event and then answer 500 (a partial write: recorded, answer
lost). Fake data only; binds 127.0.0.1 only."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

TOKEN = "standin-ledger-token-000000000001"
_FIELDS = ("event_id", "department", "event_type", "actor", "subject_id", "payload_sha256", "summary")
_SLUG = re.compile(r"[a-z0-9_]{1,64}")
_DIGITS = re.compile(r"[0-9]{1,20}")


class StandinLedger:
    """The stand-in server, its stored entries and a log of every event write (code, event id, summary)."""

    def __init__(self, faults: int = 0, readable: bool = True) -> None:
        self.entries: list[dict] = []
        self.calls: list[dict] = []
        self.reads = 0
        self.faults = faults
        self.readable = readable
        self.lock = threading.Lock()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.tmp = tempfile.mkdtemp(prefix="standin-ledger-")
        self.token_file = os.path.join(self.tmp, "ledger.token")
        fd = os.open(self.token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, TOKEN.encode())
        os.close(fd)

    def stop(self) -> None:
        """Stop serving and remove the token file."""
        self.srv.shutdown()
        self.srv.server_close()
        os.remove(self.token_file)
        os.rmdir(self.tmp)

    def events(self, event_type: str | None = None) -> list[dict]:
        """The stored events (optionally of one type), in seq order."""
        with self.lock:
            return [dict(e) for e in self.entries if event_type in (None, e["event_type"])]

    def append(self, body: dict) -> int:
        """Store one event the way ``handle_event`` does; returns the HTTP status."""
        with self.lock:
            have = next((e for e in self.entries if e["event_id"] == body["event_id"]), None)
            if have is None:
                prev = self.entries[-1]["hash"] if self.entries else "0" * 64
                entry = {"kind": "event", "seq": len(self.entries), **{k: body[k] for k in _FIELDS},
                         "recorded_at": "2026-12-09T00:00:00Z", "prev_hash": prev}
                entry["hash"] = hashlib.sha256((prev + json.dumps(body, sort_keys=True)).encode()).hexdigest()
                self.entries.append(entry)
                code = 201
            else:
                code = 200 if all(have[k] == body[k] for k in _FIELDS) else 409
            if self.faults > 0:
                self.faults -= 1
                code = 500
            self.calls.append({"code": code, "event_id": body["event_id"], "summary": body["summary"]})
            return code

    def select(self, query: str) -> tuple[int, object]:
        """``GET /ledger/entries`` with ``query``: (status, body)."""
        q: dict = {"limit": 1000}
        seen: set = set()
        if query:
            for pair in query.split("&"):
                k, sep, v = pair.partition("=")
                if not sep or k in seen or k not in ("after_seq", "limit", "department", "event_type"):
                    return 400, {"error": "bad query"}
                seen.add(k)
                if k in ("after_seq", "limit") and not _DIGITS.fullmatch(v):
                    return 400, {"error": "bad number"}
                if k in ("department", "event_type") and not _SLUG.fullmatch(v):
                    return 400, {"error": "bad slug"}
                q[k] = int(v) if k in ("after_seq", "limit") else v
            if not 1 <= q["limit"] <= 10_000:
                return 400, {"error": "limit must be 1-10000"}
        start = q["after_seq"] + 1 if "after_seq" in q else 0
        with self.lock:
            self.reads += 1
            out = [dict(e) for e in self.entries[start:]
                   if q.get("department", e["department"]) == e["department"]
                   and q.get("event_type", e["event_type"]) == e["event_type"]]
        return 200, out[:q["limit"]]


def _handler(led: StandinLedger) -> type:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return None

        def _send(self, code: int, obj: object) -> None:
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            return self.headers.get("Authorization") == f"Bearer {TOKEN}"

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            if self.path != "/ledger/events":
                return self._send(404, {"error": "not found"})
            try:
                body = json.loads(raw)
            except ValueError:
                return self._send(400, {"error": "invalid event"})
            if not isinstance(body, dict) or set(body) != set(_FIELDS):
                return self._send(400, {"error": "invalid event"})
            self._send(led.append(body), {})

        def do_GET(self) -> None:
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            parts = urlsplit(self.path)
            if parts.path != "/ledger/entries" or not led.readable:
                return self._send(404, {"error": "not found"})
            self._send(*led.select(parts.query))

    return Handler
