"""What would cost a paying client his report is found when the service starts, or before he pays (audit_ready.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import audit_ready
from _metered_shopify import sales
from _store_fakes import conn, write_connections, write_secret
from conftest import TEST_SERVICE_TOKEN
from test_store_measure import desk
from test_svc_identity import load_api, signed_headers

NOW = time.time()
KEYS = {"audit_desk": "ab" * 32, "orchestrator": "ef" * 32, "operator": "cd" * 32}


def until(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ring(*callers, **not_after) -> str:
    return json.dumps({c: [{"kid": f"{c[:4]}-a", "key": KEYS[c], **({"not_after": not_after[c]} if c in not_after
                                                                    else {})}] for c in callers})


def setup(**changes) -> dict:
    env = {"DETECTION_SERVICE_IDENTITY": "on", "DETECTION_SVCID_KEYS": ring("audit_desk", "orchestrator"),
           "RR_STORE_PAYMENT_CHECKS_ENABLED": "1", "RR_STORE_CATALOG_READS_ENABLED": "1", **changes}
    return {k: v for k, v in env.items() if v is not None}


@pytest.mark.parametrize(("changes", "names"), [
    ({}, []), ({"DETECTION_SERVICE_IDENTITY": "dual"}, []),
    ({"RR_STORE_PAYMENT_CHECKS_ENABLED": None}, ["RR_STORE_PAYMENT_CHECKS_ENABLED is not set"]),
    ({"RR_STORE_PAYMENT_CHECKS_ENABLED": "true"}, ["RR_STORE_PAYMENT_CHECKS_ENABLED is set, but not to 1"]),
    ({"RR_STORE_CATALOG_READS_ENABLED": "0"}, ["RR_STORE_CATALOG_READS_ENABLED is set, but not to 1"]),
    ({"RR_STORE_CATALOG_READS_ENABLED": None, "RR_STORE_PAYMENT_CHECKS_ENABLED": None},
     ["RR_STORE_PAYMENT_CHECKS_ENABLED", "RR_STORE_CATALOG_READS_ENABLED"]),
    ({"DETECTION_SVCID_KEYS": ring("audit_desk")}, ["DETECTION_SVCID_KEYS holds no key for orchestrator"]),
    ({"DETECTION_SVCID_KEYS": ring("audit_desk"), "DETECTION_SERVICE_IDENTITY": "dual"}, []),
    ({"DETECTION_SVCID_KEYS": ring("audit_desk", "orchestrator", orchestrator=until(3600))},
     ["DETECTION_SVCID_KEYS holds no key for orchestrator"]),
    ({"DETECTION_SVCID_REVOKED_KIDS": "orch-a"}, ["DETECTION_SVCID_KEYS holds no key for orchestrator"]),
    ({"RR_STORE_SYNC_DEADLINE_SECONDS": "200"}, []),
    ({"RR_STORE_SYNC_DEADLINE_SECONDS": "300"}, ["RR_STORE_SYNC_DEADLINE_SECONDS is 300"])])
def test_every_setting_that_shows_only_after_the_payment_has_its_sentence(changes, names):
    said = audit_ready.faults(setup(**changes), NOW)
    assert len(said) == len(names) and all(s.startswith(n) for s, n in zip(said, names, strict=True)), said
    assert not any(k in s for k in KEYS.values() for s in said)


@pytest.mark.parametrize("changes", [
    {"DETECTION_SERVICE_IDENTITY": None}, {"DETECTION_SERVICE_IDENTITY": "off"},
    {"DETECTION_SVCID_KEYS": ring("orchestrator")}, {"DETECTION_SVCID_REVOKED_KIDS": "audi-a"}])
def test_nothing_is_demanded_where_the_audit_job_is_not_let_in(changes):
    assert audit_ready.faults(setup(RR_STORE_PAYMENT_CHECKS_ENABLED=None, **changes), NOW) == []


def test_the_hints_name_the_client_and_the_setting(tmp_path):
    entry = conn("acme", "acme-store", write_secret(tmp_path, "t", "x" * 40))
    env = {"RR_STORE_CONNECTIONS_FILE": write_connections(tmp_path, [entry])}
    (one,) = audit_ready.hints(env)
    assert one.startswith("no audit can be sold to acme:")
    env["RR_STORE_CONNECTIONS_FILE"] = write_connections(tmp_path, [{**entry, "catalog_reads": True}])
    assert audit_ready.hints(env) == []
    assert "kill switch" in audit_ready.hints({**env, "RR_STORE_READS_DISABLED": "1"})[0]
    assert "is not set" in audit_ready.hints({})[0]
    assert "STORE_CONFIG_INVALID" in audit_ready.hints({"RR_STORE_CONNECTIONS_FILE": str(tmp_path / "none")})[0]
    key = tmp_path / "k"
    key.write_text("ab" * 32)
    key.chmod(0o600)
    folder = tmp_path / "kept"
    folder.mkdir(mode=0o700)
    assert "ADR 0020" in audit_ready.hints({**env, "RR_STORE_PROGRESS_DIR": str(folder),
                                            "RR_STORE_PROGRESS_KEY_FILE": str(key)})[0]


def launch(changes: dict, code: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DETECTION_", "RR_STORE_"))}
    return subprocess.run([sys.executable, "-c", code], cwd=Path(audit_ready.__file__).parent, text=True, timeout=60,
                          env={**env, "ZBM_SERVICE_TOKEN": TEST_SERVICE_TOKEN, "PYTHONDONTWRITEBYTECODE": "1",
                               **setup(**changes)}, capture_output=True, check=False)


SERVE = ("import sys, serve\nsys.argv = ['serve.py', '--port', '0']\n"
         "serve.dual_stack.serve = lambda *a, **k: print('serving')\nserve.main()\n")


def test_the_real_launcher_refuses_with_every_sentence_and_starts_when_all_is_well():
    bad = launch({"RR_STORE_PAYMENT_CHECKS_ENABLED": "yes", "DETECTION_SVCID_KEYS": ring("audit_desk")}, SERVE)
    assert bad.returncode == 1 and "serving" not in bad.stdout
    assert bad.stderr.count("REFUSING TO START") == 3
    assert not any(k in bad.stderr for k in KEYS.values())
    good = launch({}, SERVE)
    assert (good.returncode, good.stdout) == (0, "serving\n") and "REFUSING" not in good.stderr


def test_a_key_that_runs_out_while_the_service_runs_stops_the_sale_and_then_the_paid_read(tmp_path, monkeypatch):
    d = desk(tmp_path, sales(5), switches={"sync_deadline_s": 120.0})
    keys = json.loads(ring("audit_desk", "orchestrator", orchestrator=until(24 * 3600 - 60)))
    mod = load_api(monkeypatch, "on", keys)
    mod.STORE = d.service
    http, body = TestClient(mod.app), b'{"client_id":"acme"}'

    def ask(path):
        return http.post(path, content=body, headers=signed_headers("audit_desk", "audi-a", KEYS["audit_desk"], "POST",
                                                                    path, body))
    said = ask("/stores/measure").json()
    assert (said["readable"], said["reason"]) == ("no", "AUDIT_CHECKS_OFF") and len(said["checks"]) == 3
    assert ask("/stores/sync").status_code == 200                      # still good for a scan that comes now
    monkeypatch.setattr(mod.audit_ready, "scan_can_ask", lambda *_: False)
    r = ask("/stores/sync")
    assert r.status_code == 503 and r.json()["detail"]["reason"] == "AUDIT_CHECKS_OFF"
