"""seo-py on this machine for the sender's tests: the real program, or a stand-in with the same answers where it is not
at hand; in front of it a wire that can break. Run as a program it sends one crawl until it is killed."""

from __future__ import annotations

import base64
import gzip
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

SERVICE = Path(__file__).resolve().parents[1]
TOKEN, AGENT, DASHBOARD, ANDRE, LEDGER = (secrets.token_hex(24) for _ in range(5))


def program_source() -> Path | None:
    """The seo-py that takes whole crawls: SEO_PY names the service's folder, or it stands beside this one."""
    for folder in (os.environ.get("SEO_PY"), SERVICE.parent / "seo-py"):
        if folder and (Path(folder) / "src/svc_crawls.py").is_file():
            return Path(folder) / "src"
    return None


class _Server:
    """``answer(method, path, headers, body)`` gives (status, object), or None: the connection is dropped."""

    def __init__(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                told = outer.answer(self.command, self.path, dict(self.headers.items()), body)
                if told is None:
                    return self.connection.close()
                data = json.dumps(told[1]).encode()
                self.send_response(told[0])
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_POST = do_GET
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class LedgerServer(_Server):
    """ledger-rust's contract: the same record twice is one record, another under the same id is 409."""

    def __init__(self):
        self.events, self.down, self.lock = [], False, threading.Lock()
        super().__init__()

    def answer(self, method, path, headers, body):
        if self.down:
            return 500, {}
        with self.lock:
            if path == "/ledger/verify":
                return 200, {"valid": True}
            if path == "/ledger/entries":
                return 200, self.events
            new = json.loads(body)
            old = next((e for e in self.events if e["event_id"] == new["event_id"]), None)
            if old is None:
                self.events.append({"kind": "event", "seq": len(self.events) + 1, **new})
                return 201, {}
            return (200 if all(old[k] == v for k, v in new.items()) else 409), {}

    def of(self, kind):
        return [e for e in self.events if e["event_type"] == kind]


class StandIn(_Server):
    """The answers that sender.py was written against. The program below is the proof that they are the real ones."""

    def __init__(self, folder):
        self.uploads, self.asked, self.held, self.down, self.domains = {}, {}, {}, False, ("shop.test",)
        self.lock = threading.RLock()
        super().__init__()

    def restart(self):
        self.held.clear()

    def view(self, up):
        gone = up["status"] == "open" and up["upload_id"] not in self.held
        return {k: v for k, v in up.items() if k != "summary"} | ({"status": "interrupted"} if gone else {})

    def answer(self, method, path, headers, body):
        if headers.get("Authorization") != f"Bearer {TOKEN}":
            return 401, {"detail": "invalid token"}
        if headers.get("X-Seo-Caller-Token", headers.get("X-SEO-Caller-Token")) not in (AGENT, DASHBOARD):
            return 403, {"detail": "CALLER_UNKNOWN"}
        with self.lock:
            return self.step(method, path.split("/seo/v1/tenants/acme/crawls")[1].strip("/"), json.loads(body or "{}"))

    def step(self, method, path, body):
        if method == "GET":
            return 200, [self.view(u) for u in self.uploads.values()]
        if self.down:
            for uid in ([path.split("/")[0]] if path else []):
                self.held.pop(uid, None)
            return 503, {"detail": "LEDGER_UNAVAILABLE"}
        uid, _, act = path.partition("/")
        key, mark = (path, body["request_id"]), json.dumps(body, sort_keys=True)
        if key in self.asked:
            kept, up = self.asked[key]
            return (200, self.view(self.uploads[up])) if kept == mark else (409, {"detail": "REQUEST_ID_REUSED"})
        if not path:
            if any(self.view(u)["status"] == "open" for u in self.uploads.values()):
                return 409, {"detail": "CRAWL_OPEN"}
            if body["summary"]["seed"].split("/")[2] not in self.domains:
                return 403, {"detail": "DOMAIN_NOT_AUTHORIZED"}
            uid = f"seo-crl-{len(self.uploads):040x}"
            self.uploads[uid] = {"upload_id": uid, "crawl_id": body["summary"]["crawl_id"], "status": "open",
                                 "next_seq": 1, "received": None, "reason": None, "summary": body["summary"]}
            self.held[uid] = {"pages": b"", "links": b"", "robots": b""}
            self.asked[key] = mark, uid
            return 201, self.view(self.uploads[uid])
        up = self.uploads[uid]
        if self.view(up)["status"] != "open":
            return 409, {"detail": "CRAWL_NOT_OPEN"}
        if act == "pieces":
            if body["seq"] != up["next_seq"]:
                return 409, {"detail": "CHUNK_SEQ"}
            self.held[uid][body["stream"]] += base64.b64decode(body["data_b64"])
            up["next_seq"] += 1
        else:
            count = {k: len(gzip.decompress(v).splitlines()) for k, v in self.held.pop(uid).items()}
            if any(count[k] != up["summary"]["records"][k] for k in count):
                up["status"], up["reason"] = "ended", "CRAWL_INCOMPLETE_UPLOAD"
                return 409, {"detail": up["reason"]}
            up["status"], up["received"] = "received", {"check_id": "seo-chk-" + uid[8:], **count}
        self.asked[key] = mark, uid
        return 200, self.view(up)


class Program:
    """The real seo-py from its own entry point, with a data directory that outlives it."""

    def __init__(self, folder):
        self.folder, self.ledger = Path(folder), LedgerServer()
        self.folder.mkdir(mode=0o700)
        (self.folder / "data").mkdir(mode=0o700)
        key = self.folder / "key"
        key.write_text(secrets.token_hex(32))
        key.chmod(0o600)
        self.start()
        self.founder("/kill-switches", {"switch": "capability:checks", "engaged": False})
        self.founder("/tenants", {"tenant_id": "acme", "kind": "own"})
        self.set_domains("shop.test")

    def start(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as free:
            port = free.server_address[1]
        self.url = f"http://127.0.0.1:{port}"
        env = {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "SEO_SERVICE_TOKEN": TOKEN,
               "SEO_CALLER_TOKENS": json.dumps({"seo_agent": AGENT, "dashboard": DASHBOARD}),
               "SEO_ANDRE_APPROVAL_TOKEN": ANDRE, "SEO_DATA_DIR": str(self.folder / "data"), "SEO_PORT": str(port),
               "SEO_LOG_HASH_KEY_FILE": str(self.folder / "key"), "LEDGER_SERVICE_URL": self.ledger.url,
               "LEDGER_SERVICE_TOKEN": LEDGER}
        with open(self.folder / "log", "ab") as log:
            self.process = subprocess.Popen([sys.executable, "-m", "api"], cwd=program_source(), env=env, stdout=log,
                                            stderr=log)
        for _ in range(600):
            try:
                if httpx.get(self.url + "/health", trust_env=False, timeout=5).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.1)
        raise RuntimeError((self.folder / "log").read_text()[-2000:])

    def founder(self, path, body):
        got = httpx.post(self.url + "/seo/v1" + path, json={"request_id": str(uuid.uuid4()), **body}, trust_env=False,
                         timeout=60, headers={"Authorization": f"Bearer {TOKEN}", "X-SEO-Caller-Token": DASHBOARD,
                                              "X-Andre-Approval-Token": ANDRE})
        assert got.status_code in (200, 201), got.text
        return got.json()

    def set_domains(self, *names):
        self.founder("/tenants/acme/domains", {"domains": list(names)})

    @property
    def down(self):
        return self.ledger.down

    @down.setter
    def down(self, value):
        self.ledger.down = value

    def restart(self):
        self.process.kill()
        self.process.wait()
        self.start()

    def close(self):
        self.process.kill()
        self.process.wait()
        self.ledger.close()


class Wire(_Server):
    """Between the sender and seo-py. ``broken(step, nth)`` may say "lost" (it never arrives), "unheard" (it arrives,
    its answer does not) or a (status, code) that is answered in seo-py's place. Steps: look, open, pieces, finish."""

    def __init__(self, seo):
        self.seo, self.seen, self.broken = seo, [], lambda step, nth: None
        super().__init__()

    def answer(self, method, path, headers, body):
        last = path.rsplit("/", 1)[1]
        step = "look" if method == "GET" else "open" if last == "crawls" else last
        self.seen.append(step)
        fault = self.broken(step, self.seen.count(step))
        if fault == "lost":
            return None
        if isinstance(fault, tuple):
            return fault[0], {"detail": fault[1]}
        try:
            got = httpx.request(method, self.seo.url + path, content=body, trust_env=False, timeout=300, headers={
                k: v for k, v in headers.items() if k.lower() not in ("host", "content-length")})
        except httpx.HTTPError:
            return None
        return None if fault == "unheard" else (got.status_code, got.json())

    def uploads(self):
        headers = {"Authorization": f"Bearer {TOKEN}", "X-SEO-Caller-Token": AGENT}
        return httpx.get(self.seo.url + "/seo/v1/tenants/acme/crawls", headers=headers, trust_env=False,
                         timeout=60).json()


def main():
    """seo_rig.py FOLDER ADDRESS CRAWL FAULT NTH; the two tokens come in the environment."""
    folder, address, crawl, fault, nth = sys.argv[1:]
    from arachne import sender
    from arachne.engine import open_stores
    from arachne.seo_client import SeoClient
    from arachne.store import TenantStore
    sender.PIECE = 400
    left = [int(nth)]

    def die(point):
        if point == fault:
            left[0] -= 1
            if left[0] == 0:
                os.kill(os.getpid(), signal.SIGKILL)
    lock, control = open_stores(Path(folder))
    store = TenantStore(Path(folder), "acme")
    s = sender.Sender(Path(folder), SeoClient.from_env(address, dict(os.environ)), control, fault=die)
    s.queue(store)
    print(s.send(store, crawl)["state"])
    lock.close()


if __name__ == "__main__":
    sys.path.insert(0, str(SERVICE / "src"))
    main()
