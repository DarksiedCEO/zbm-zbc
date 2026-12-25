"""The programs of the walk, each started as it is started in production, all on 127.0.0.1.

Real: ``python -m arachne`` (crawl, export), ``python -m api`` of seo-py and the child that judges, in production mode
with durable folders. Stand-ins: the evidence ledger (its contract, over HTTP; ledger-rust is not built here) and
Compliance (38), with compliance-py's own answer. ``Sender`` stands in for Arachne's sender until that command exists."""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from walk_sites import BUSINESS, Web

HERE = Path(__file__).resolve()
SEO, ARACHNE = HERE.parents[1] / "src", HERE.parents[2] / "arachne-py" / "src"


def derived(what: str) -> str:
    return hashlib.sha256(f"seo walk, test only: {what}".encode()).hexdigest()


ANDRE = {"X-Andre-Approval-Token": derived("andre")}
CALLERS = {c: derived(f"caller {c}") for c in ("dashboard", "seo_agent", "compliance_38")}


class Neighbours:
    """The ledger and Compliance on one port."""

    def __init__(self) -> None:
        house, self.events, self.allowed, self.lock = self, [], set(), threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a) -> None:
                pass

            def do_POST(self) -> None:  # noqa: N802
                event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers["Authorization"] != f"Bearer {derived('ledger')}" or self.path != "/ledger/events":
                    return self.say(401, {})
                with house.lock:
                    old = next((e for e in house.events if e["event_id"] == event["event_id"]), None)
                    if old is None:
                        house.events.append({"kind": "event", "seq": len(house.events) + 1, **event})
                same = old is None or all(old[k] == v for k, v in event.items())
                return self.say(200 if same else 409, {})

            def do_GET(self) -> None:  # noqa: N802
                if self.path.startswith("/ledger/"):
                    if self.headers["Authorization"] != f"Bearer {derived('ledger')}":
                        return self.say(401, {})
                    return self.say(200, {"valid": True} if self.path == "/ledger/verify" else house.events)
                client = self.path.split("?")[0].split("/")[-2]
                if (self.headers["Authorization"], self.headers["X-Compliance-Caller-Token"]) != (
                        f"Bearer {derived('compliance')}", derived("seo_02 at compliance")):
                    return self.say(401, {})
                yes = client in house.allowed
                return self.say(200, {
                    "client_id": client, "lane": "client", "decision": "ALLOW" if yes else "REFUSE", "current": yes,
                    "ruling_id": f"rul-{client}" if yes else None,
                    "evaluated_at": "2026-10-31T00:00:00Z" if yes else None,
                    "register_version": 2, "jurisdiction": "US-CA" if yes else None, "valid_until": None,
                    "reasons": [] if yes else ["no activation ruling"], "seed_pinned": True,
                    "sanctions_grounded": False, "sanctions_ground": None})

            def say(self, status: int, body: object) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class House:
    def __init__(self, folder: Path) -> None:
        if not (ARACHNE / "arachne").is_dir():
            raise RuntimeError(f"the walk needs arachne-py beside seo-py: {ARACHNE} is missing")
        self.folder, self.web, self.near, self.program = folder, Web(), Neighbours(), None
        for name in ("seo", "crawls"):
            (folder / name).mkdir(mode=0o700)
        key = folder / "log.key"
        key.touch(mode=0o600)
        key.write_text(derived("log key"))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.plain = {"PATH": os.environ["PATH"], "HOME": str(folder), "TMPDIR": str(folder)}
        self.ledger = {"LEDGER_SERVICE_URL": self.near.url, "LEDGER_SERVICE_TOKEN": derived("ledger")}
        self.env = self.plain | self.ledger | {
            "SEO_SERVICE_TOKEN": derived("service"), "SEO_CALLER_TOKENS": json.dumps(CALLERS),
            "SEO_TENANT_TOKENS": json.dumps({"zbm": derived("tenant zbm")}),
            "SEO_ANDRE_APPROVAL_TOKEN": derived("andre"),
            "SEO_DATA_DIR": str(folder / "seo"), "SEO_LOG_HASH_KEY_FILE": str(key), "SEO_PORT": str(self.port),
            "SEO_COMPLIANCE_URL": self.near.url, "SEO_COMPLIANCE_TOKEN": derived("compliance"),
            "SEO_COMPLIANCE_CALLER_TOKEN": derived("seo_02 at compliance")}
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=300, trust_env=False, headers={
            "Authorization": f"Bearer {derived('service')}"})

    # ---- seo-py

    def start(self, memory: int | None = None) -> None:
        """``memory``: the same program, but its judging child may hold only so much."""
        how = ["-m", "api"] if memory is None else [
            "-c", f"import api, crawl_judge; crawl_judge.MEMORY_MAX = {memory}; api.main()"]
        with (self.folder / "seo.log").open("ab") as log:
            self.program = subprocess.Popen([sys.executable, "-B", *how], cwd=SEO, env=self.env, stdout=log, stderr=log)
        until = time.monotonic() + 90
        while time.monotonic() < until and self.program.poll() is None:
            try:
                if self.http.get("/health").status_code == 200:
                    return
            except httpx.TransportError:
                time.sleep(0.1)
        raise RuntimeError((self.folder / "seo.log").read_text()[-3000:])

    def kill(self) -> None:
        self.program.kill()
        self.program.wait()

    def ask(self, method: str, path: str, body: dict | None = None, *, andre: bool = False, caller: str = "dashboard"):
        body = body if method == "GET" else {"request_id": str(uuid.uuid4())} | (body or {})
        return self.http.request(method, f"/seo/v1{path}", json=body, headers={
            "X-SEO-Caller-Token": CALLERS[caller]} | (ANDRE if andre else {}))

    def did(self, *a, **k) -> dict:
        r = self.ask(*a, **k)
        assert r.status_code in (200, 201), (a, r.status_code, r.text)
        return r.json()

    def client(self, tid: str, name: str = BUSINESS["name"]) -> None:
        """Andre takes a client in: site, contract party, business record; Compliance has allowed him."""
        self.near.allowed.add(f"party-{tid}")
        self.did("POST", "/tenants", {"tenant_id": tid, "kind": "client"}, andre=True)
        self.did("POST", f"/tenants/{tid}/domains", {"domains": [f"{tid}.test"]}, andre=True)
        self.did("POST", f"/tenants/{tid}/finance-client", {"finance_client_id": f"party-{tid}"}, andre=True)
        self.did("POST", f"/tenants/{tid}/entity", {"fields": [
            {"field": k, "value": v, "source": "client_statement", "provenance": "Synthetic",
             "authority": "first_party"}
            for k, v in (BUSINESS | {"name": name}).items()]}, andre=True)

    def release(self) -> None:
        self.did("POST", "/kill-switches", {"switch": "capability:checks", "engaged": False}, andre=True)

    def document(self, tid: str, check: str, fmt: str = "markdown") -> str:
        body = {"format": fmt, "check_ids": [check]}
        return self.did("POST", f"/tenants/{tid}/check-reports", body, andre=True)["content"]

    def annex(self, tid: str, upload: str, files: int) -> str:
        return "".join(self.did("GET", f"/tenants/{tid}/crawls/{upload}/annex/{n}", andre=True)["content"]
                       for n in range(1, files + 1))

    # ---- Arachne

    def arachne(self, *args: str) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-B", "-m", "arachne", *args], cwd=ARACHNE, env=self.plain | self.ledger,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def crawling(self, tid: str, *more: str, crawl: str | None = None) -> subprocess.Popen:
        hosts = [x for h in (f"{tid}.test", "partner.test") for x in ("--loopback-test", f"{h}={self.web.port}")]
        consent = {"own_site_consent": {"site": f"{tid}.test", "reference": "walk-0001",
                                        "recorded_at": "2026-12-01T00:00:00Z"}}
        start = ("--crawl", crawl) if crawl else ("--seed", f"http://{tid}.test/", "--config", json.dumps(consent))
        return self.arachne("crawl", "--data", str(self.folder / "crawls" / tid), "--tenant", tid, *start, *hosts,
                            "--delay", "0", "--check-external", "--check-assets", *more)

    def crawled(self, run: subprocess.Popen) -> tuple[str, str]:
        out, err = run.communicate(timeout=300)
        assert out, err[-3000:]
        told = json.loads(out.splitlines()[-1])
        return told["crawl_id"], told["state"]

    def exported(self, tid: str, crawl: str, what: str) -> bytes:
        out, err = self.arachne("export", "--data", str(self.folder / "crawls" / tid), "--tenant", tid,
                                "--crawl", crawl, "--what", what).communicate(timeout=300)
        assert not err, err[-3000:]
        return out.encode()

    def close(self) -> None:
        if self.program is not None:
            self.kill()
        self.http.close()
        self.web.close()
        self.near.close()


class Sender:
    """STAND-IN for ``python -m arachne send`` (notes: rr-coord/INTERFACES.md). To be deleted when that exists."""

    def __init__(self, house: House, tid: str, crawl: str) -> None:
        self.house, self.tid, self.crawl = house, tid, crawl
        self.summary = json.loads(house.exported(tid, crawl, "summary"))
        self.upload: str | None = None
        self.busy = 0

    def opens(self) -> httpx.Response:
        """Andre's own act for a client: the sender never has his token."""
        r = self.house.ask("POST", f"/tenants/{self.tid}/crawls", {"summary": self.summary, "record_is_complete": True},
                           andre=True)
        self.upload = r.json().get("upload_id")
        return r

    def pieces(self) -> None:
        seq = 0
        for stream in ("pages", "links", "robots"):
            data = gzip.compress(self.house.exported(self.tid, self.crawl, stream))
            for i in range(0, len(data), 90_000):
                seq += 1
                self.house.did("POST", f"/tenants/{self.tid}/crawls/{self.upload}/pieces", {
                    "seq": seq, "stream": stream, "data_b64": base64.b64encode(data[i:i + 90_000]).decode()},
                    caller="seo_agent")

    def finish(self) -> httpx.Response:
        body = {"request_id": str(uuid.uuid4())}
        while True:
            r = self.house.ask("POST", f"/tenants/{self.tid}/crawls/{self.upload}/finish", body, caller="seo_agent")
            if r.status_code != 503 or r.json()["detail"] != "CRAWL_JUDGE_BUSY":
                return r
            self.busy += 1
            time.sleep(0.2)

    def all(self) -> httpx.Response:
        r = self.opens()
        assert r.status_code == 201, r.text
        self.pieces()
        return self.finish()
