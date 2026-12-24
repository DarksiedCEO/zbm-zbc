"""The report's whole way with the REAL programs on this machine: a scan by the real detectors on a made-up store ->
detection-py ``POST /revenue-recovery/report`` (its launcher) -> audit-py's kept files and link -> audit-py's
``report_desk`` program -> client-portal-py's program -> the client's browser request. With a kill, a restart, a
revoked and an ended link. Only the store, the evidence ledger and Compliance are stand-ins. Loopback only.

It lives here because this service's pins cover all three programs (the desk and the portal need uvicorn and httpx
only); the portal's own tests hold the committed bytes of the same report (tests/fixtures/report.html there)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import rr_report_html
from _report_html_fx import CLIENT, make_scan
from conftest import TEST_SERVICE_TOKEN as SERVICE_TOKEN

SERVICES = Path(__file__).resolve().parents[2]
sys.path.append(str(SERVICES / "audit-py" / "src"))

from kept_files import KeptFiles  # noqa: E402
from report_links import ReportLinks  # noqa: E402

OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({})).open     # never through a proxy
KEY = "test-report-link-key-do-not-use-0123456789"
DESK_TOKEN = "test-audit-portal-token-do-not-use-01234567"
JOB = "job-0001"
ENV = {"PORTAL_LEGAL_URL": "http://127.0.0.1:9", "PORTAL_PUBLIC_ORIGIN": "https://accept.zbm.example",
       "PORTAL_LEGAL_SERVICE_TOKEN": "test-portal-legal-service-token-do-not-use",
       "PORTAL_LEGAL_CALLER_TOKEN": "test-portal-legal-caller-token-do-not-use-0",
       "PORTAL_EVIDENCE_KEY": "test-portal-evidence-key-do-not-use-0123456789",
       "PORTAL_LINK_TAG_KEY": "test-link-tag-key-shared-with-the-portal-do-not-use"}

pytestmark = pytest.mark.live


def ask(url: str, body: dict | None = None, headers: dict | None = None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with OPEN(req, timeout=30) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


class Program:
    """One real program on a free loopback port; its output is kept to look for secrets."""

    def __init__(self, tmp: Path, name: str, args: list[str], cwd: Path, env: dict, port_var: str | None = None):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url, self.log = f"http://127.0.0.1:{self.port}", tmp / f"{name}.log"
        env = {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", **env}
        if port_var:
            env[port_var] = str(self.port)
        else:
            args = [*args, "--port", str(self.port)]
        with open(self.log, "ab") as out:
            self.p = subprocess.Popen([sys.executable, *args], cwd=cwd, env=env, stdout=out, stderr=out)
        until = time.time() + 60
        while time.time() < until and self.p.poll() is None:
            try:
                ask(self.url + "/health")
                return
            except (urllib.error.URLError, OSError):
                time.sleep(0.2)
        self.stop()
        raise AssertionError(f"{name} did not start: {self.log.read_text()[-2000:]}")

    def stop(self, sig: int = signal.SIGTERM) -> None:
        if self.p.poll() is None:
            self.p.send_signal(sig)
        self.p.wait(timeout=30)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("report-e2e")
    running: list[Program] = []

    def start(*a, **k) -> Program:
        running.append(Program(tmp, *a, **k))
        return running[-1]
    mp = pytest.MonkeyPatch()
    try:
        scan = json.dumps(make_scan(tmp, mp.setattr)).encode()
        yield {"tmp": tmp, "start": start, "scan": scan, "detection": SERVICES / "detection-py"}
    finally:
        mp.undo()
        for p in running:
            p.stop(signal.SIGKILL)


def test_from_a_scan_to_the_clients_browser_through_a_kill_to_a_closed_link(world):
    tmp, start, scan = world["tmp"], world["start"], world["scan"]
    detection = start("detection", ["serve.py"], world["detection"] / "src", {"ZBM_SERVICE_TOKEN": SERVICE_TOKEN})

    # DOCUMENT: keep the result, have the report made from the kept bytes, keep the report
    files = KeptFiles(tmp / "data")
    result_sha = files.put(JOB, "result", scan)
    raw = files.get(JOB, "result", result_sha)
    body = {"client_id": CLIENT, "result_b64": base64.b64encode(raw).decode(), "result_sha256": result_sha}
    auth = {"Authorization": f"Bearer {SERVICE_TOKEN}"}
    status, headers, page = ask(detection.url + "/revenue-recovery/report", body, auth)
    assert status == 200, page[:300]
    assert ask(detection.url + "/revenue-recovery/report", body, auth)[2] == page
    report_sha = files.put(JOB, "report", page)
    assert report_sha == headers["x-report-sha256"]
    detection.stop()

    # DELIVERY: two links, one of them short-lived
    links = ReportLinks(files, KEY.encode())
    token, short = links.mint(), links.mint()
    links.publish(token, JOB, report_sha, datetime.now(timezone.utc) + timedelta(days=30))
    files.put("job-0002", "report", page)
    short_end = datetime.now(timezone.utc) + timedelta(seconds=1)
    links.publish(short, "job-0002", report_sha, short_end)
    files.close()

    audit = SERVICES / "audit-py" / "src"
    desk_env = {"AUDIT_DATA_DIR": str(tmp / "data"), "AUDIT_PORTAL_TOKEN": DESK_TOKEN, "AUDIT_REPORT_LINK_KEY": KEY}
    desk = start("desk", ["-m", "report_desk"], audit, desk_env, port_var="AUDIT_PORT")
    portal = start("portal", ["-m", "api"], SERVICES / "client-portal-py" / "src", {
        **ENV, "PORTAL_REPORT_URL": desk.url, "PORTAL_REPORT_TOKEN": DESK_TOKEN, "PORTAL_REPORT_LINK_KEY": KEY},
        port_var="PORTAL_PORT")
    status, headers, got = ask(f"{portal.url}/report/{token}")
    assert status == 200 and got == page and hashlib.sha256(got).hexdigest() == report_sha
    assert b"The short answer" in got and b"Sample" not in got
    assert headers["cache-control"] == "no-store" and "'unsafe" not in headers["content-security-policy"]

    # the desk is killed: the portal says "not now", then serves the same report again
    desk.stop(signal.SIGKILL)
    status, headers, got = ask(f"{portal.url}/report/{token}")
    assert status == 503 and headers["retry-after"] == "60" and page[:200] not in got
    files = KeptFiles(tmp / "data")
    links = ReportLinks(files, KEY.encode())
    (link,) = links.status(JOB)
    assert link.opened == 1 and link.first_opened_at                       # the opening outlived the kill
    files.close()
    desk = start("desk", ["-m", "report_desk"], audit, desk_env, port_var="AUDIT_PORT")
    portal.stop()
    portal = start("portal", ["-m", "api"], SERVICES / "client-portal-py" / "src", {
        **ENV, "PORTAL_REPORT_URL": desk.url, "PORTAL_REPORT_TOKEN": DESK_TOKEN, "PORTAL_REPORT_LINK_KEY": KEY},
        port_var="PORTAL_PORT")
    assert ask(f"{portal.url}/report/{token}")[2] == page
    while datetime.now(timezone.utc) < short_end:
        time.sleep(0.1)
    ended = ask(f"{portal.url}/report/{short}")
    unknown = ask(f"{portal.url}/report/{links.mint()}")
    assert ended[0] == unknown[0] == 404 and ended[2] == unknown[2]

    # revoked, then deleted: the door is shut and the bytes are gone
    desk.stop()
    files = KeptFiles(tmp / "data")
    links = ReportLinks(files, KEY.encode())
    assert links.status(JOB)[0].opened == 2 and links.revoke(JOB) is True
    assert files.delete_job(JOB) is True and files.get(JOB, "result", result_sha) is None
    files.close()
    desk = start("desk", ["-m", "report_desk"], audit, desk_env, port_var="AUDIT_PORT")
    portal.stop()
    portal = start("portal", ["-m", "api"], SERVICES / "client-portal-py" / "src", {
        **ENV, "PORTAL_REPORT_URL": desk.url, "PORTAL_REPORT_TOKEN": DESK_TOKEN, "PORTAL_REPORT_LINK_KEY": KEY},
        port_var="PORTAL_PORT")
    assert ask(f"{portal.url}/report/{token}")[2] == unknown[2]

    logs = "".join(p.read_text() for p in tmp.glob("*.log"))
    for secret in (token, short, DESK_TOKEN, KEY, SERVICE_TOKEN, CLIENT, "example-made-up-store", JOB):
        assert secret not in logs


def test_the_portals_committed_report_is_what_this_service_renders_today(world):
    """A new layout fails here until client-portal-py/tests/fixtures/report.html is written again:
    ``python3 tests/_report_html_fx.py S.json && python3 devtools/rr_report.py S.json --html <that file>``."""
    committed = (SERVICES / "client-portal-py" / "tests" / "fixtures" / "report.html").read_bytes()
    assert rr_report_html.html_from_bytes(world["scan"]) == committed


def test_the_desk_refuses_to_start_without_its_settings(tmp_path):
    good = {"AUDIT_DATA_DIR": str(tmp_path / "d"), "AUDIT_PORTAL_TOKEN": DESK_TOKEN, "AUDIT_REPORT_LINK_KEY": KEY}
    for over in ({"AUDIT_PORTAL_TOKEN": ""}, {"AUDIT_REPORT_LINK_KEY": "short"}, {"AUDIT_PORTAL_TOKEN": KEY},
                 {"AUDIT_DATA_DIR": "/proc/no"}, {"AUDIT_PORT": "x"}):
        p = subprocess.run([sys.executable, "-m", "report_desk"], cwd=SERVICES / "audit-py" / "src", timeout=60,
                           env={"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", **good, **over},
                           capture_output=True, text=True, check=False)
        assert p.returncode == 1 and "refusing to start" in p.stderr
        assert KEY not in p.stderr and DESK_TOKEN not in p.stderr
