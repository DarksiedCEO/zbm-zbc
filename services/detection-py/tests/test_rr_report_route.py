"""POST /revenue-recovery/report and the CLI's --html: the two entry points of the client's HTML report."""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
import rr_report_html as H
import svc_identity
from _report_html_fx import AUTH, CLIENT, make_scan

PATH = "/revenue-recovery/report"
CLI = Path(__file__).resolve().parents[1] / "devtools" / "rr_report.py"


@pytest.fixture(scope="module")
def raw(tmp_path_factory) -> bytes:
    mp = pytest.MonkeyPatch()
    try:
        return json.dumps(make_scan(tmp_path_factory.mktemp("s"), mp.setattr)).encode()
    finally:
        mp.undo()


def body(raw: bytes, **over) -> dict:
    return {"client_id": CLIENT, "result_b64": base64.b64encode(raw).decode(),
            "result_sha256": hashlib.sha256(raw).hexdigest(), **over}


def post(b: dict, headers=AUTH):
    return TestClient(api.app).post(PATH, json=b, headers=headers)


def test_route_answers_the_reports_exact_bytes_each_time(raw):
    r = post(body(raw))
    assert r.status_code == 200 and r.headers["content-type"] == "text/html; charset=utf-8"
    assert r.content == H.html_from_bytes(raw) and b"Sample" not in r.content
    assert r.headers["x-report-sha256"] == hashlib.sha256(r.content).hexdigest()
    assert r.headers["x-report-version"] == H.HTML_VERSION and r.headers["cache-control"] == "no-store"
    assert post(body(raw)).content == r.content


def test_route_needs_the_service_token(raw):
    assert post(body(raw), headers={}).status_code == 401
    assert post(body(raw), headers={"Authorization": "Bearer wrong"}).status_code == 401


@pytest.mark.parametrize("over, reason", [
    ({"client_id": "another-client"}, "REPORT_REFUSED"), ({"result_sha256": "0" * 64}, "RESULT_HASH_MISMATCH"),
    ({"result_b64": "AAAAA"}, "RESULT_NOT_READABLE")])
def test_route_refuses_with_a_fixed_reason(raw, over, reason):
    r = post(body(raw, **over))
    assert r.status_code == 422 and r.json()["detail"]["reason"] == reason


def test_a_refusal_never_repeats_the_input(raw):
    marked = json.dumps({**json.loads(raw), "client_id": CLIENT}).encode()[:-1] + b', "MARK-pat@example.com":1, ' \
        b'"MARK-pat@example.com":2}'
    r = post(body(marked))
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "REPORT_REFUSED" and "MARK" not in r.text


@pytest.mark.parametrize("over", [{"extra": 1}, {"result_b64": ""}, {"result_b64": "a b="}, {"result_sha256": "A" * 64},
                                  {"client_id": "a|b"}])
def test_route_refuses_a_malformed_request(raw, over):
    assert post(body(raw, **over)).status_code == 422


def test_no_caller_is_named_for_the_route_before_its_call_site_exists():
    """The allowlist holds what a caller's code calls, no more (ADR 0055). The audit job's real client adds
    ``audit_desk`` together with its call; until then signed identity refuses everyone here."""
    assert not any(("POST", PATH) in routes for routes in svc_identity.ROUTE_ALLOWLIST.values())


def cli(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True, timeout=120,
                          check=False)


def test_cli_writes_the_same_bytes_and_marks_a_sample(raw, tmp_path):
    scan, out = tmp_path / "scan.json", tmp_path / "r.html"
    scan.write_bytes(raw)
    assert cli(scan, "--html", out).returncode == 0
    assert out.read_bytes() == H.html_from_bytes(raw)
    assert cli(scan, "--html", out, "--sample").returncode == 0
    assert b"Sample with made-up data" in out.read_bytes()


def test_cli_refuses_and_writes_nothing(raw, tmp_path):
    scan, out = tmp_path / "scan.json", tmp_path / "r.html"
    scan.write_text(json.dumps({**json.loads(raw), "ledger_verify": {"valid": False}}))
    assert cli(scan, "--html", out).returncode == 2 and not out.exists()
    scan.write_bytes(raw)
    for bad in ((), ("--sample", "--md", out), ("--html", out, "--rechecks", scan), ("--html", out, "--json", out)):
        assert cli(scan, *bad).returncode == 2 and not out.exists()
