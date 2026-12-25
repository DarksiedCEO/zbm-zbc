#!/usr/bin/env python3
"""The audit job on the two real programs that read and scan a store: orchestrator-go's binary and this service, over
HTTP, both signed or authorised as in production, on a made-up store.

usage: python3 devtools/joint_audit.py --orchestrator BINARY

Real: the orchestrator process, this service's app under uvicorn (service identity "on"), audit-py's job with its
clients ``net_detection.py`` and ``net_orchestrator.py``, its log and its files' rules. Stand-ins: Shopify, Compliance
and the evidence ledger of this service's tests, the job's other neighbours (audit-py ``tests/standins.py``), and the
public edge: one line here adds the address header that the orchestrator's guard wants, as the edge does.
The answers written down for audit-py's own tests (``tests/store_programs.py``) are compared with the real ones.
Binds to 127.0.0.1 only. Exit 0 when every check holds. Not collected by pytest: no Go toolchain there."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT.parent / "audit-py"
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
sys.path += [str(AUDIT / "src"), str(AUDIT / "tests")]

import store_programs as sp  # noqa: E402

ORCH_KEY, OPERATOR = secrets.token_hex(32), secrets.token_urlsafe(48)
os.environ["DETECTION_SERVICE_IDENTITY"] = "on"
os.environ["DETECTION_SVCID_KEYS"] = json.dumps({"orchestrator": [{"kid": "joint-a", "key": ORCH_KEY}],
                                                 "audit_desk": [{"kid": sp.KID, "key": sp.KEY}]})

import conftest  # noqa: E402,F401  (sets the bearer token api reads at import)
import httpx  # noqa: E402
import uvicorn  # noqa: E402

import api  # noqa: E402
from _counting_shopify import CountingShopify  # noqa: E402
from _ledger_standin import TOKEN as LEDGER_TOKEN  # noqa: E402
from _ledger_standin import StandinLedger  # noqa: E402
from _store_fakes import (  # noqa: E402
    NOW, TOKEN, AllowCompliance, Clock, code_app, conn, order, write_connections, write_secret)
from net_detection import HttpDetection  # noqa: E402
from net_orchestrator import HttpOrchestrator  # noqa: E402
from plugs import AUDIT_CHECKS, StoreAudit  # noqa: E402
from ports import No, NotYet, Silent  # noqa: E402
from standins import World  # noqa: E402
from standins import order as an_order  # noqa: E402
from store_connector.ledger import ledger_from_env  # noqa: E402
from store_connector.service import StoreService  # noqa: E402

FAILED: list[str] = []
READER = hasattr(StoreService, "measure")
RIGHTS = ("read_orders", *(("read_products", "read_online_store_navigation") if READER else ()))


def check(name: str, ok: bool, detail: object = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{'' if ok else f': {detail}'}", flush=True)
    if not ok:
        FAILED.append(name)


def with_reads(led: StandinLedger) -> StandinLedger:
    """The two more routes a scan reads, and the stored entry as the answer to an event, as ledger-rust gives it."""
    base = led.srv.RequestHandlerClass

    class Handler(base):
        def _send(self, status: int, obj: object) -> None:
            if self.command == "POST" and status in (200, 201):
                with led.lock:
                    obj = next(e for e in led.entries if e["event_id"] == self.event_id)
            super()._send(status, obj)

        def do_POST(self) -> None:
            import io
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.rfile, self.event_id, self.close_connection = io.BytesIO(raw), json.loads(raw).get("event_id"), True
            super().do_POST()

        def do_GET(self) -> None:
            if self.path not in ("/ledger/verify", "/ledger/head") or not self._authorized():
                return super().do_GET()
            with led.lock:
                n, head = len(led.entries), led.entries[-1]["hash"] if led.entries else "0" * 64
            if self.path == "/ledger/verify":
                return self._send(200, {"valid": True, "entries": n})
            return self._send(200, {"entries": n, "head_seq": n - 1 if n else None, "head_hash": head})

    led.srv.RequestHandlerClass = Handler
    return led


class Edge(httpx.HTTPTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.headers["X-Real-IP"] = "203.0.113.7"
        return super().handle_request(request)


class Joint(World):
    """audit-py's test world with the two real neighbours."""

    plug: StoreAudit

    def desk(self):
        out = super().desk()
        out.near.audits["store_audit"] = self.plug
        return out


def outcome(fn, *args) -> tuple:
    try:
        return "yes", fn(*args)
    except (No, NotYet, Silent) as e:
        return type(e).__name__, e.code


def measured(detection: HttpDetection) -> None:
    """Until this app has ``POST /stores/measure``, its answer is written in here, and said."""
    if any(getattr(r, "path", "") == "/stores/measure" for r in api.app.routes):
        said = detection.measure("shop-1")
        check("the real measure says yes and names every check of the audit", said.get("readable") == "yes"
              and set(said.get("checks") or ()) >= AUDIT_CHECKS, said)
        return
    print("STAND-IN: /stores/measure is not in this service yet; its answer is made up", flush=True)
    detection.measure = lambda client, limit=None: {"orders_in_window": 3, "exact": True, "limit": 1000, "readable": "yes",
                                        "checks": sorted(AUDIT_CHECKS)}


def checks(tmp: Path, detection: HttpDetection, orchestrator_url: str, ledger: StandinLedger) -> None:
    orchestrator = HttpOrchestrator(orchestrator_url, OPERATOR, Edge())
    measured(detection)
    plug = StoreAudit(detection, orchestrator)
    check("a store without a connection is refused by both", (outcome(detection.sync, "shop-9"), outcome(
        orchestrator.scan, "shop-9")) == (("NotYet", "NOT_CONNECTED"),) * 2, outcome(orchestrator.scan, "shop-9"))
    check("a store that was never read is not scanned", outcome(orchestrator.scan, "shop-1") == (
        "Silent", "NOT_SYNCED"), outcome(orchestrator.scan, "shop-1"))
    bare = HttpOrchestrator(orchestrator_url, OPERATOR)
    check("without the edge's address the guard refuses, and that is no no", outcome(bare.scan, "shop-1") == (
        "Silent", "ORCHESTRATOR_ANSWERS_403"), outcome(bare.scan, "shop-1"))
    wrong = HttpOrchestrator(orchestrator_url, "x" * 48, Edge())
    check("a wrong token is no no", outcome(wrong.scan, "shop-1") == ("Silent", "ORCHESTRATOR_ANSWERS_401"),
          outcome(wrong.scan, "shop-1"))
    check("the fixture client is refused", outcome(orchestrator.scan, "fixture-pool") == (
        "No", "FIXTURE_SCAN_DISABLED"), outcome(orchestrator.scan, "fixture-pool"))
    check("a name that is none is refused", outcome(orchestrator.scan, "a b") == ("No", "SCAN_REFUSED"))

    w = Joint(tmp / "job")
    w.plug = plug
    desk = w.desk()
    job = desk.take(an_order())
    w.walk(desk, job, to="RELEASE", turns=40)
    j = desk.book.jobs[job]
    check("the job reads, scans and has its report made", j.state == "RELEASE", desk.view(job))
    if j.state != "RELEASE":
        return
    raw, page = desk.near.files.get(job, "result", j.result_sha), desk.near.files.get(job, "report", j.report_sha)
    scan = json.loads(raw)
    check("the scan has every field that is written down", all(isinstance(scan.get(k), t) for k, t in
                                                              sp.SCAN_FIELDS.items()), sorted(scan))
    check("its findings are real ones", bool(scan["findings"]), scan["findings"])
    check("the page is the client's report", page.startswith(b"<!doctype html>") and page == detection.report(
        "shop-1", raw), page[:80])
    recorded = {e["subject_id"] for e in ledger.events()}
    check("every finding is on the ledger", {f["finding_id"] for f in scan["findings"]} <= recorded)
    w.walk(desk, job, to="DELIVERED", turns=40)
    check("the job delivers", desk.book.jobs[job].state == "DELIVERED" and not w.wrong, desk.view(job))
    desk.close()

    api.STORE.killed = lambda: True
    check("the kill switch is the same word from both", (outcome(detection.sync, "shop-1"), outcome(
        orchestrator.scan, "shop-1")) == (("NotYet", "STORE_READS_DISABLED"),) * 2,
          outcome(orchestrator.scan, "shop-1"))


@contextmanager
def orchestrator_program(binary: str, tmp: Path, url: str, ledger: StandinLedger, **other: str) -> Iterator[str]:
    """The real program with the settings of a scan that runs through, but for ``other``. Gives its address."""
    port_file = Path(tempfile.mkdtemp(dir=tmp)) / "port"
    proc = subprocess.Popen([binary], env={
        "PATH": "/usr/bin:/bin", "ORCHESTRATOR_SERVICE_IDENTITY": "on", "DETECTION_SVCID_KEY_ID": "joint-a",
        "DETECTION_SVCID_KEY": ORCH_KEY, "DETECTION_SERVICE_URL": url, "LEDGER_SERVICE_URL": ledger.url,
        "LEDGER_SERVICE_TOKEN": LEDGER_TOKEN, "ORCHESTRATOR_SERVICE_TOKEN": OPERATOR, "ORCHESTRATOR_DRY_RUN": "1",
        "ORCHESTRATOR_RATE_PER_MIN": "600", "ORCHESTRATOR_RATE_BURST": "600", "ORCHESTRATOR_BIND_ADDR": "127.0.0.1",
        "ORCHESTRATOR_PORT": "0", "ORCHESTRATOR_PORT_FILE": str(port_file), **other})
    try:
        until = time.monotonic() + 30
        while not (port_file.exists() and port_file.read_text().strip()):
            if proc.poll() is not None or time.monotonic() > until:
                raise SystemExit(f"FAIL the orchestrator did not start (exit {proc.poll()})")
            time.sleep(0.05)
        yield f"http://127.0.0.1:{int(port_file.read_text())}"
    finally:
        proc.terminate()
        proc.wait(10)


def dry_runs(binary: str, tmp: Path, url: str, ledger: StandinLedger, right: str) -> None:
    """Each setting that would fail a scan after the client paid, wrong on its own: the dry run names it."""
    def says(at: str, token: str = OPERATOR, transport: httpx.BaseTransport | None = None) -> tuple:
        return outcome(HttpOrchestrator(at, token, transport or Edge()).dry_run)

    before = len(ledger.events())
    check("with the right settings a scan would run through", says(right) == ("yes", []), says(right))
    check("not through the edge", says(right, transport=httpx.HTTPTransport()) == (
        "yes", ["ORCHESTRATOR_NOT_BY_THE_EDGE"]))
    check("the desk's token is wrong", says(right, token="x" * 48) == ("yes", ["ORCHESTRATOR_REFUSED"]))
    for name, setting, want in (
            ("the signing key is wrong", {"DETECTION_SVCID_KEY": "7c" * 32}, "DETECTION_REFUSED"),
            ("the key's name is wrong", {"DETECTION_SVCID_KEY_ID": "joint-z"}, "DETECTION_REFUSED"),
            ("the ledger token is wrong", {"LEDGER_SERVICE_TOKEN": "y" * 40}, "LEDGER_REFUSED"),
            ("nobody is at the ledger's address", {"LEDGER_SERVICE_URL": "http://127.0.0.1:9"}, "LEDGER_SILENT"),
            ("another service is at detection's address", {"DETECTION_SERVICE_URL": ledger.url},
             "DETECTION_REFUSED"),
            ("it is not switched on", {"ORCHESTRATOR_DRY_RUN": ""}, "DRY_RUN_OFF")):
        with orchestrator_program(binary, tmp, url, ledger, **setting) as at:
            check(name, says(at) == ("yes", [want]), says(at))
    check("no dry run wrote to the ledger", len(ledger.events()) == before)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--orchestrator", required=True)
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="joint-audit-") as folder:
        tmp = Path(folder)
        ledger = with_reads(StandinLedger())
        env = {"DETECTION_LEDGER_URL": ledger.url, "DETECTION_LEDGER_TOKEN_FILE": ledger.token_file}
        shop = {**conn("shop-1", "acme-store", write_secret(tmp, "store.token", TOKEN)), "catalog_reads": READER}
        nodes = [order(n, codes=[code_app("SAVE10", pct=10.0), code_app("VIP20", pct=20.0)]) for n in (3, 2, 1)]
        api.STORE = StoreService(connections_file=write_connections(tmp, [shop]), ledger=ledger_from_env(env),
                                 transport=CountingShopify(orders=nodes, scopes=RIGHTS).transport,
                                 monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                                 compliance=AllowCompliance(),
                                 payment_checks_enabled=READER, catalog_reads_enabled=READER)
        # The newer report needs the accounts that the payment check gives; the same branches bring /stores/measure.
        server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=0, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.05)
        url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        try:
            with orchestrator_program(args.orchestrator, tmp, url, ledger) as at:
                dry_runs(args.orchestrator, tmp, url, ledger, at)
                checks(tmp, HttpDetection(url, sp.KID, sp.KEY), at, ledger)
        finally:
            server.should_exit = True
            thread.join(10)
            ledger.stop()
    print(f"FAILED: {', '.join(FAILED)}" if FAILED else "all checks hold")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
