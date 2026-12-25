"""The report's whole way with the REAL programs on this machine: a scan by the real detectors on a made-up store ->
detection-py ``POST /revenue-recovery/report`` (its launcher) -> audit-py's real job with its log, files and links
(``audit-py/tests/desk_program.py``; the job's neighbours over the network are its stand-ins) -> client-portal-py's
program -> the client's browser request. With a kill, a restart, and links that ended. Loopback only.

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
from pathlib import Path

import pytest

import rr_report_html
from _report_html_fx import CLIENT, make_scan
from conftest import TEST_SERVICE_TOKEN as SERVICE_TOKEN

SERVICES = Path(__file__).resolve().parents[2]
sys.path.append(str(SERVICES / "audit-py" / "src"))

import link_tag  # noqa: E402

OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({})).open     # never through a proxy
KEY, DESK_TOKEN = "k" * 32, "p" * 32                                          # those of audit-py's tests
DESK = str(SERVICES / "audit-py" / "tests" / "desk_program.py")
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

    def __init__(self, tmp: Path, name: str, args: list[str], cwd: Path, env: dict,
                 port_var: str | None = None, port_last: bool = False):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url, self.log = f"http://127.0.0.1:{self.port}", tmp / f"{name}.log"
        env = {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", **env}
        if port_var:
            env[port_var] = str(self.port)
        elif port_last:
            args = [*args, str(self.port)]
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

    # DOCUMENT: the report made from the exact scan bytes
    result_sha = hashlib.sha256(scan).hexdigest()
    body = {"client_id": CLIENT, "result_b64": base64.b64encode(scan).decode(), "result_sha256": result_sha}
    auth = {"Authorization": f"Bearer {SERVICE_TOKEN}"}
    status, headers, page = ask(detection.url + "/revenue-recovery/report", body, auth)
    assert status == 200, page[:300]
    assert ask(detection.url + "/revenue-recovery/report", body, auth)[2] == page
    report_sha = headers["x-report-sha256"]
    assert report_sha == hashlib.sha256(page).hexdigest()
    detection.stop()

    # DELIVERY: the job's own way, for two clients; the second one's money then goes back
    (tmp / "report.html").write_bytes(page)
    env = {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1"}
    made = subprocess.run([sys.executable, DESK, "deliver", str(tmp / "data"), str(tmp / "report.html")], env=env,
                          capture_output=True, text=True, timeout=120, check=False)
    assert made.returncode == 0, made.stderr[-2000:]
    token, short, *_ = json.loads(made.stdout)

    def start_desk() -> Program:
        return start("desk", [DESK, "serve", str(tmp / "data")], tmp, {}, port_last=True)

    def start_portal(desk: Program) -> Program:
        return start("portal", ["-m", "api"], SERVICES / "client-portal-py" / "src", {
            **ENV, "PORTAL_REPORT_URL": desk.url, "PORTAL_REPORT_TOKEN": DESK_TOKEN, "PORTAL_REPORT_LINK_KEY": KEY},
            port_var="PORTAL_PORT")
    desk = start_desk()
    portal = start_portal(desk)
    status, headers, got = ask(f"{portal.url}/report/{token}")
    assert status == 200 and got == page and hashlib.sha256(got).hexdigest() == report_sha
    assert b"The short answer" in got and b"Sample" not in got
    assert headers["cache-control"] == "no-store" and "'unsafe" not in headers["content-security-policy"]

    # the desk is killed: the portal says "not now", then serves the same report again
    desk.stop(signal.SIGKILL)
    status, headers, got = ask(f"{portal.url}/report/{token}")
    assert status == 503 and headers["retry-after"] == "60" and page[:200] not in got and b"Nothing is lost" in got
    desk = start_desk()
    portal.stop()
    portal = start_portal(desk)
    assert ask(f"{portal.url}/report/{token}")[2] == page
    ended = ask(f"{portal.url}/report/{short}")
    unknown = ask(f"{portal.url}/report/{link_tag.mint(KEY.encode())}")
    assert ended[0] == unknown[0] == 404 and ended[2] == unknown[2]

    # Andre corrects the address: the old link is shut, also after a restart
    desk.stop()
    (tmp / "data.stop").touch()
    desk = start_desk()
    portal.stop()
    portal = start_portal(desk)
    assert ask(f"{portal.url}/report/{token}")[2] == unknown[2]

    logs = "".join(p.read_text() for p in tmp.glob("*.log"))
    for secret in (token, short, DESK_TOKEN, KEY, SERVICE_TOKEN, CLIENT, "example-made-up-store", "marked.person"):
        assert secret not in logs


def test_the_portals_committed_report_is_what_this_service_renders_today(world):
    """A new layout fails here until client-portal-py/tests/fixtures/report.html is written again:
    ``python3 tests/_report_html_fx.py S.json && python3 devtools/rr_report.py S.json --html <that file>``."""
    committed = (SERVICES / "client-portal-py" / "tests" / "fixtures" / "report.html").read_bytes()
    assert rr_report_html.html_from_bytes(world["scan"]) == committed
