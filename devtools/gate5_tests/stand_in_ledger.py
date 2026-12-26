#!/usr/bin/env python3
"""A stand-in for the Ledger's server binary where none is built: the routes, the files and the shutdown receipt that the supervisor and the four applications read. It proves nothing about the real Ledger. Synthetic data only."""
import fcntl
import hashlib
import json
import os
import secrets
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIELDS = ("event_id", "department", "event_type", "actor", "subject_id", "payload_sha256", "summary")
def main():
    log = Path(os.environ["LEDGER_LOG_PATH"])
    log.parent.mkdir(parents=True, exist_ok=True)
    held = os.open(str(log) + ".lock", os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)  # held until the process ends
    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    log.touch()
    entries = [json.loads(x) for x in log.read_text().splitlines()]
    callers = json.loads(Path(os.environ["LEDGER_CALLERS_FILE"]).read_text()) if os.environ.get("LEDGER_CALLERS_FILE") else {}
    lock = threading.Lock()

    def head():
        return {"len": len(entries), "head_hash": entries[-1]["hash"] if entries else "0" * 64}

    def keep():
        Path(str(log) + ".head").write_text(json.dumps(head()))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def answer(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def allowed(self):
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            return token == os.environ.get("LEDGER_SERVICE_TOKEN") or hashlib.sha256(token.encode()).hexdigest() in callers

        def do_GET(self):
            if self.path == "/health":
                return self.answer(200, {"status": "ok"})
            if not self.allowed():
                return self.answer(401, {"error": "unauthorized"})
            return self.answer(200, {"valid": True, "len": len(entries)} if self.path == "/ledger/verify" else entries) if self.path in ("/ledger/verify", "/ledger/entries") else self.answer(404, {})

        def do_POST(self):
            event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if not self.allowed():
                return self.answer(401, {"error": "unauthorized"})
            with lock:
                old = next((e for e in entries if e["event_id"] == event["event_id"]), None)
                if old is not None:
                    return self.answer(200 if all(old[k] == event[k] for k in FIELDS) else 409, old)
                e = {**{k: event[k] for k in FIELDS}, "seq": len(entries), "prev_hash": head()["head_hash"], "timestamp": "2026-12-28T00:00:00Z"}
                e["hash"] = hashlib.sha256(json.dumps(e, sort_keys=True).encode()).hexdigest()
                with log.open("a") as f:
                    f.write(json.dumps(e) + "\n")
                entries.append(e)
                keep()
            return self.answer(201, e)

    server = ThreadingHTTPServer((os.environ.get("LEDGER_BIND_ADDR", "0.0.0.0").replace("::", "0.0.0.0"), int(os.environ.get("LEDGER_PORT", "8090"))), Handler)
    instance = secrets.token_hex(16)
    keep()
    print("ledger-rust: INSTANCE %d %s" % (os.getpid(), instance), flush=True)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    server.serve_forever()
    print("ledger-rust: CLEAN_SHUTDOWN " + json.dumps({"pid": os.getpid(), "instance": instance, "head": head()}), flush=True)


if __name__ == "__main__":
    main()
