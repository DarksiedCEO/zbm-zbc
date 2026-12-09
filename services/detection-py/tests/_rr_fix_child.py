"""One detection-py process lifetime for the fixer's restart tests (Lane B, AEGIS Revenant fix round 1).

Imports ``api`` with FIXER as api.py builds it from the environment (HttpLedger over loopback to the ledger-rust
stand-in, department rr_fix; ApprovalGate from RR_FIX_APPROVAL_TOKEN_FILE; the real clock). Only ``api.STORE`` is a
StoreService over Lane A's FakeShopify (httpx.MockTransport, no socket), as the in-process e2e tests do. Reads
``{"catalog", "plans", "ops"}`` from stdin, runs the ops through the real routes and prints one JSON line:
``{"results": [[status, code or state, Idempotent-Replay], ...], "plans": {label: plan}}``. ``touch`` / ``wait`` ops
create / wait for a file, so a test can interleave two live processes deterministically. Run as a script by
tests/test_rr_fix_restart.py and tests/test_rr_fix_races.py; never imported by the suite. Fake data only."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone


def main() -> None:
    """Run the ops, print the answers."""
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:0] = [os.path.join(os.path.dirname(here), "src"), here]
    from fastapi.testclient import TestClient

    import api
    from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn,
                              order, write_connections, write_secret)
    from rr_fix.gate import HEADER
    from store_connector.service import StoreService

    job = json.loads(sys.stdin.read())
    tmp = tempfile.mkdtemp(prefix="rr-fix-child-")
    try:
        fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES, catalogs={"acme-store": job["catalog"]})
        c = conn("acme", "acme-store", write_secret(tmp, "acme.token", TOKEN))
        c["catalog_reads"] = True
        api.STORE = StoreService(connections_file=write_connections(tmp, [c]), ledger=MemoryLedger(),
                                 transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                                 now=lambda: NOW, compliance=AllowCompliance(), catalog_reads_enabled=True)
        assert type(api.FIXER._ledger).__name__ == "HttpLedger" and api.FIXER._gate.configured
        auth = {"Authorization": f"Bearer {os.environ['ZBM_SERVICE_TOKEN']}"}
        both = {**auth, HEADER: os.environ["RR_FIX_TEST_APPROVAL"]}
        http = TestClient(api.app)
        plans = dict(job.get("plans", {}))
        out = []
        assert http.post("/stores/sync", json={"client_id": "acme"}, headers=auth).status_code == 200
        for op in job["ops"]:
            r = _run(http, op, plans, fake, auth, both)
            if r is None:
                continue
            body = r.json()
            detail = body.get("detail") if isinstance(body, dict) else None
            label = detail.get("code") if isinstance(detail, dict) else body.get("state")
            if op["op"] in ("plan", "undo") and r.status_code < 300:
                plans[op["as"]] = body["plan"]
            out.append([r.status_code, label, r.headers.get("Idempotent-Replay")])
        print(json.dumps({"results": out, "plans": plans}))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _finding(http, auth: dict, entity: str) -> str:
    snap = http.post("/stores/snapshot", json={"client_id": "acme"}, headers=auth).json()
    r = http.post("/agents/broken-store-flows/detect", json={"client_id": "acme", "catalog": snap["catalog"]},
                  headers=auth)
    return next(f["finding_id"] for f in r.json()["findings"] if f["entity_id"] == entity)


def _run(http, op: dict, plans: dict, fake, auth: dict, both: dict):
    kind = op["op"]
    if kind == "touch":                     # tell the test this process reached this point
        open(op["path"], "x", encoding="ascii").close()
        return None
    if kind == "wait":                      # until the test says go (a deterministic interleaving of processes)
        deadline = time.monotonic() + 60
        while not os.path.exists(op["path"]):
            if time.monotonic() > deadline:
                raise TimeoutError("the test never said go")
            time.sleep(0.01)
        return None
    if kind == "catalog":
        fake.catalogs["acme-store"] = op["catalog"]
        assert http.post("/stores/sync", json={"client_id": "acme"}, headers=auth).status_code == 200
        return None
    if kind == "plan":
        body = {"client_id": "acme", "finding_id": _finding(http, auth, op["entity"]), "choices": op["choices"]}
        return http.post("/revenue-recovery/fix-plans", json=body, headers=auth)
    plan = plans[op["plan"]]
    if kind == "approve":
        return http.post("/revenue-recovery/fix-plans/approve", headers=both, json={
            "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
            "approver": op.get("approver", "op-andre")})
    if kind == "applied":
        return http.post("/revenue-recovery/fix-plans/applied", headers=both, json={
            "client_id": "acme", "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
            "step_keys": [s["idempotency_key"] for s in plan["steps"] if s["kind"] == "change"],
            "applied_by": op.get("by", "op-damon"),
            "applied_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat()})
    if kind == "undo":
        return http.post("/revenue-recovery/fix-plans/undo", headers=auth,
                         json={"client_id": "acme", "plan_id": plan["plan_id"]})
    return http.get(f"/revenue-recovery/fix-plans/{plan['plan_id']}?client_id=acme", headers=auth)


if __name__ == "__main__":
    main()
