#!/usr/bin/env python3
"""Run a store scan through the two real programs together: orchestrator-go's binary and this service, over HTTP with
signed requests (ADR 0055 mode "on"), on a made-up store, down to the HTML page a client would see.

usage: python3 devtools/joint_scan.py --orchestrator BINARY [--out DIR]

Real: the orchestrator process, every route of this service, the store connector, the detectors, the claim book, the
report. The page is rendered in this process from the scan's bytes: no caller holds POST /revenue-recovery/report yet
(the audit job will). Stand-ins: Shopify (tests/_store_fakes.py), Compliance (always ALLOW) and the evidence ledger
(tests/
_ledger_standin.py with /ledger/verify and /ledger/head added; it does not check its
own chain, and answers an event with the stored entry as ledger-rust does). Everything binds to
127.0.0.1. Prints one line per check; exit 0 when all hold, 1 when one does not. Not collected by pytest: the test
runners of this service have no Go toolchain.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
KEY, OPERATOR = secrets.token_hex(32), secrets.token_urlsafe(48)
os.environ["DETECTION_SERVICE_IDENTITY"] = "on"
os.environ["DETECTION_SVCID_KEYS"] = json.dumps({"orchestrator": [{"kid": "joint-a", "key": KEY}]})

import conftest  # noqa: E402,F401  (sets the bearer token api reads at import)
import uvicorn  # noqa: E402

import api  # noqa: E402
import rr_report  # noqa: E402
import rr_report_html  # noqa: E402
from _coupon_store import EXPECTED_PLANTED, planted_store  # noqa: E402
from _ledger_standin import TOKEN as LEDGER_TOKEN  # noqa: E402
from _ledger_standin import StandinLedger  # noqa: E402
from _store_fakes import (  # noqa: E402
    NOW, TOKEN, AllowCompliance, Clock, FakeShopify, allocation, code_app, conn, load_catalog_fixture, order,
    write_connections, write_secret)
from agents.coupon_claims import ClaimBook  # noqa: E402
from store_connector.ledger import ledger_from_env  # noqa: E402
from store_connector.service import StoreService  # noqa: E402
from test_lane_m_e2e import planted_plan  # noqa: E402

ORDER_CHECKS = {"discount-misuse-v1", "coupon-leaks-v1", "revenue-anomalies-v1", "failed-payments-v1",
                "broken-store-flows-v1"}


NOT_PAID_IN_FULL = {"PARTIALLY_PAID": 10, "AUTHORIZED": 5, "PENDING": 10}     # state -> days old (each is due)


class JointLedger(StandinLedger):
    """The stand-in ledger with the two routes a scan also reads."""

    def __init__(self) -> None:
        super().__init__()
        base = self.srv.RequestHandlerClass
        led = self

        class Handler(base):
            def _send(self, code: int, obj: object) -> None:
                if self.command == "POST" and code in (200, 201):      # ledger-rust answers the stored entry
                    with led.lock:
                        obj = next(e for e in led.entries if e["event_id"] == self.event_id)
                super()._send(code, obj)

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self.rfile = io.BytesIO(raw)
                self.event_id = json.loads(raw).get("event_id")
                self.close_connection = True
                super().do_POST()

            def do_GET(self) -> None:
                if self.path not in ("/ledger/verify", "/ledger/head") or not self._authorized():
                    return super().do_GET()
                with led.lock:
                    n, head = len(led.entries), led.entries[-1]["hash"] if led.entries else "0" * 64
                if self.path == "/ledger/verify":
                    return self._send(200, {"valid": True, "entries": n})
                return self._send(200, {"entries": n, "head_seq": n - 1 if n else None, "head_hash": head})

        self.srv.RequestHandlerClass = Handler


def store_nodes() -> list[dict]:
    """The coupon lane's planted store and the revenue lane's, as one store with distinct order ids, newest first."""
    extra = []
    for i, node in enumerate(planted_plan().nodes):
        node = {**node, "legacyResourceId": str(700_000 + i)}
        amount = node["totalDiscountsSet"]["shopMoney"]["amount"]
        if Decimal(amount) > 0:
            # The revenue lane sets a total discount and nothing that gave it, which Shopify never records. Give it the
            # code it would come from: one application, allocated on the order's one line.
            app = {"index": 0, **code_app("BASE5", amount=amount)}
            line = {**node["lineItems"]["nodes"][0], "discountAllocations": [allocation(0, amount)]}
            node["discountApplications"] = {**node["discountApplications"], "nodes": [app]}
            node["lineItems"] = {**node["lineItems"], "nodes": [line]}
        extra.append(node)
    # A stacked discount and a price, on money that has not moved or not all of it.
    for i, (state, days) in enumerate(NOT_PAID_IN_FULL.items()):
        extra.append(order(800 + i, status=state, created=NOW - timedelta(days=days),
                           codes=[code_app("SAVE10", pct=10.0), code_app("VIP20", pct=20.0)]))
    return sorted(planted_store() + extra, key=lambda n: n["createdAt"], reverse=True)


def scan(port: int, client: str, keep: list | None = None) -> tuple[int, dict]:
    """(status, answer); ``keep`` receives the answer's exact bytes, as the audit job stores them."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/revenue-recovery/scan?client_id={client}", method="POST",
                                 # X-Real-IP: what the deployment's edge adds; without it the guard refuses
                                 headers={"Authorization": f"Bearer {OPERATOR}", "X-Real-IP": "203.0.113.7"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            raw = r.read()
            if keep is not None:
                keep.append(raw)
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--orchestrator", required=True)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    failed: list[str] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}{'' if ok else f': {detail}'}")
        if not ok:
            failed.append(name)

    with tempfile.TemporaryDirectory(prefix="joint-scan-") as tmp:
        tmp_path = Path(tmp)
        ledger = JointLedger()
        env = {"DETECTION_LEDGER_URL": ledger.url, "DETECTION_LEDGER_TOKEN_FILE": ledger.token_file}
        shop = conn("acme", "acme-store", write_secret(tmp_path, "store.token", TOKEN))
        shop["catalog_reads"] = True
        shop["store_timezone"] = "America/Los_Angeles"
        fake = FakeShopify(shops={"acme-store": store_nodes()}, tokens={"acme-store": TOKEN},
                           scopes=("read_orders", "read_products", "read_online_store_navigation"),
                           catalogs={"acme-store": load_catalog_fixture("planted")})
        api.STORE = StoreService(
            connections_file=write_connections(tmp_path, [shop]), ledger=ledger_from_env(env),
            transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
            compliance=AllowCompliance(), catalog_reads_enabled=True, coupon_checks_enabled=True,
            revenue_anomaly_checks_enabled=True, payment_checks_enabled=True)
        api._COUPON_BOOK = ClaimBook(ledger_from_env(env), deadline_s=api.COUPON_BOOK_DEADLINE_S)
        server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=0, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        api.STORE.sync("acme")
        port_file = tmp_path / "orchestrator.port"
        proc = subprocess.Popen([args.orchestrator], env={
            "PATH": "/usr/bin:/bin", "ORCHESTRATOR_SERVICE_IDENTITY": "on", "DETECTION_SVCID_KEY_ID": "joint-a",
            "DETECTION_SVCID_KEY": KEY, "DETECTION_SERVICE_URL": f"http://127.0.0.1:{port}",
            "LEDGER_SERVICE_URL": ledger.url, "LEDGER_SERVICE_TOKEN": LEDGER_TOKEN,
            "ORCHESTRATOR_SERVICE_TOKEN": OPERATOR, "ORCHESTRATOR_BIND_ADDR": "127.0.0.1", "ORCHESTRATOR_PORT": "0",
            "ORCHESTRATOR_PORT_FILE": str(port_file)})
        try:
            deadline = time.monotonic() + 30
            while not (port_file.exists() and port_file.read_text().strip()):
                if proc.poll() is not None or time.monotonic() > deadline:
                    print(f"FAIL the orchestrator did not start (exit {proc.poll()})")
                    return 1
                time.sleep(0.05)
            orch = int(port_file.read_text())

            raw: list[bytes] = []
            code, first = scan(orch, "acme", raw)
            check("a signed scan of the store answers 200", code == 200, (code, str(first)[:400]))
            if code != 200:
                return 1
            ran = set(first["agents_run"])
            check("the checks fed by the store ran", ORDER_CHECKS <= ran, sorted(ORDER_CHECKS - ran))
            covered = {k for k, v in first["store_coverage"]["agents"].items() if v["covered"]}
            check("every check called covered ran", covered <= ran, sorted(covered - ran))
            counts = first["store_coverage"]["counts"]
            check("most of the store is analysed", counts["orders_analysed"] > 0.9 * counts["orders_read"], counts)
            by = {a: [f for f in first["findings"] if f["agent_id"] == a] for a in ran}
            coupons = {f["entity_id"]: (f["recoverable_value"] or {}).get("amount_usd") for f in by["coupon-leaks-v1"]}
            want = {k: v["amount_usd"] for k, v in EXPECTED_PLANTED.items()}
            check("the planted coupon leaks are found with their figures", coupons == want, coupons)
            check("revenue anomalies are found and carry no figure", bool(by["revenue-anomalies-v1"]) and all(
                f["recoverable_value"] is None for f in by["revenue-anomalies-v1"]), len(by["revenue-anomalies-v1"]))
            check("broken store flows are found", bool(by["broken-store-flows-v1"]))
            check("one coupon claim per priced finding is on the ledger",
                  len(ledger.events("rr_coupon_claim")) == sum(v is not None for v in want.values()))
            recorded = {e["subject_id"] for e in ledger.events()}
            check("every finding is on the ledger", {f["finding_id"] for f in first["findings"]} <= recorded)

            code, again = scan(orch, "acme")
            figures = [sorted((f["finding_id"], json.dumps(f["recoverable_value"])) for f in s["findings"])
                       for s in (first, again)]
            check("a second scan gives the same findings and figures", code == 200 and figures[0] == figures[1])
            check("and records no second claim", len(ledger.events("rr_coupon_claim")) == 1)

            before = len(ledger.events())
            code, refusal = scan(orch, "other-client")
            check("a client with no store is refused and nothing is recorded",
                  code == 409 and len(ledger.events()) == before, (code, refusal))

            unpaid = {f"shopify-order-{5800 + i}" for i in range(len(NOT_PAID_IN_FULL))}
            seen = [f for f in first["findings"] if f["entity_id"] in unpaid]
            check("orders not paid in full are reported and carry no figure",
                  {f["entity_id"] for f in seen} == unpaid and all(f["recoverable_value"] is None for f in seen), seen)
            without = {s.lower(): 1 for s in NOT_PAID_IN_FULL}
            check("and the scan counts them", first["store_coverage"].get("orders_without_figure") == without | {
                "voided": 1}, first["store_coverage"].get("orders_without_figure"))

            page = rr_report_html.html_from_bytes(raw[0], client_id="acme", sample=True)
            check("the client's page is made from the scan's exact bytes, the same each time",
                  page.startswith(b"<!doctype html>") and page == rr_report_html.html_from_bytes(
                      raw[0], client_id="acme", sample=True))
            check("and says how many orders have no figure", b"4 orders get no dollar figure in any check" in page)
            rep = rr_report.first_report(first)
            check("the first report is made from the scan",
                  {r["agent_id"] for r in rep["findings"]} <= set(rr_report.FIRST_REPORT_AGENTS) and rep["findings"])
            if args.out:
                Path(args.out).mkdir(parents=True, exist_ok=True)
                (Path(args.out) / "scan.json").write_bytes(raw[0])
                (Path(args.out) / "report.html").write_bytes(page)
                (Path(args.out) / "first-report.md").write_text(rr_report.render_markdown(rep))

            ledger.readable = False
            api._COUPON_BOOK = ClaimBook(ledger_from_env(env), deadline_s=api.COUPON_BOOK_DEADLINE_S)
            before = len(ledger.events())
            code, refusal = scan(orch, "acme")
            check("with the ledger's entries unreadable the scan fails and nothing is recorded",
                  code >= 500 and len(ledger.events()) == before, (code, refusal))
        finally:
            proc.terminate()
            proc.wait(10)
            server.should_exit = True
            thread.join(10)
            ledger.stop()
    print(f"{'FAILED: ' + ', '.join(failed) if failed else 'all checks hold'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
