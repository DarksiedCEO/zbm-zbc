"""zbm_guards C4 worked example: one switch-off parity scenario over the REAL store -> scan -> report path.

Not a test module (no ``test_`` prefix): it is the scenario both sides run. ``tests/test_guards_parity.py`` runs it on
this branch; ``python -m zbm_guards.parity record`` ran it against main 87e98a58 to write the committed baseline
``tests/fixtures/parity/rr_store_report.main.json``. Fake data only (FakeShopify, MemoryLedger, example.com).

Channels it fills: status (sync + status answers), snapshot (snapshot answer), report_json (the bytes
devtools/rr_report.py writes), report_md, ledger_events (MemoryLedger, in order), request_bodies (every request sent
to the fake store, through ``ParityRecorder.record_requests``).

Parity compares bytes, so the scenario must be deterministic: it fixes the sync id, the store clock, and the
wall clock that stamps ``Finding.detected_at`` (``zbm_schema.datetime``, swapped for the scenario's duration and
restored after). The checker runs the scenario twice and refuses it if the two runs differ.

The example switch ``RR_GUARDS_EXAMPLE_ENABLED`` is read with ``zbm_guards.env.env_switch`` ("1" on, "0" or absent
off) and, when ON, adds one Markdown line.
Main has no such switch, so with it off the branch must equal main byte for byte.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from datetime import datetime, tzinfo

# api.py refuses to import without a service token. Same fixed test-only value as tests/conftest.py; set here too
# because the recorder runs this module in a subprocess on main's tree, where no conftest is loaded.
os.environ.setdefault("ZBM_SERVICE_TOKEN", "test-shared-secret-do-not-use-in-production")

SWITCH = "RR_GUARDS_EXAMPLE_ENABLED"


def scenario(rec, env: Mapping[str, str]) -> None:
    import rr_report
    import zbm_schema
    from _store_fakes import NOW, code_app, order
    from zbm_guards.env import env_switch

    auth = {"Authorization": f"Bearer {os.environ['ZBM_SERVICE_TOKEN']}"}
    nodes = [order(i, codes=[code_app("SAVE10", pct=10.0), code_app("TAKE5", amount="5.00")]) for i in (1, 2)]
    nodes += [order(i) for i in range(3, 8)]
    for i, n in enumerate(nodes):
        n["createdAt"] = f"2026-10-{i + 1:02d}T10:00:00Z"

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)

    saved_datetime = zbm_schema.datetime
    zbm_schema.datetime = FrozenDatetime
    try:
        findings, overlaps, snap, ledger = _drive(rec, auth, nodes)
    finally:
        zbm_schema.datetime = saved_datetime
    scan = _scan(findings, overlaps, snap, NOW)
    rep = rr_report.build_report(scan)
    rec.report_json(json.dumps(rep, indent=2, sort_keys=True))      # what devtools/rr_report.py writes
    md = rr_report.render_markdown(rep)
    if env_switch(env, SWITCH):
        md += "\n_example switch on_\n"
    rec.report_md(md)
    for ev in ledger.events:
        rec.ledger_event(ev)


def _drive(rec, auth: dict, nodes: list) -> tuple:
    """Sync, status, snapshot and one detect run through the real routes, on a fake store and a memory ledger."""
    from fastapi.testclient import TestClient

    import api
    from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, write_connections, \
        write_secret
    from store_connector.service import StoreService
    with tempfile.TemporaryDirectory() as d:
        fake = FakeShopify(shops={"acme-store": nodes}, tokens={"acme-store": TOKEN})
        ledger = MemoryLedger()
        clock = Clock()
        svc = StoreService(connections_file=write_connections(d, [conn("acme", "acme-store",
                                                                       write_secret(d, "a", TOKEN))]),
                           ledger=ledger, transport=rec.record_requests(fake.transport), monotonic=clock.monotonic,
                           sleep=clock.sleep, now=lambda: NOW, compliance=AllowCompliance(),
                           new_sync_id=lambda: "a" * 32)
        saved = api.STORE
        api.STORE = svc
        try:
            client = TestClient(api.app)
            rec.response("status", client.post("/stores/sync", json={"client_id": "acme"}, headers=auth))
            rec.response("status", client.get("/stores/acme/status", headers=auth))
            snap_r = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=auth)
            rec.response("snapshot", snap_r)
            snap = snap_r.json()
            r = client.post("/agents/discount-misuse/detect", json={"client_id": "acme", "orders": snap["orders"]},
                            headers=auth)
            rec.response("status", r)
            findings = r.json()["findings"]
            overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=auth).json()
        finally:
            api.STORE = saved
    return findings, overlaps, snap, ledger


def _scan(findings, overlaps, snap, NOW) -> dict:
    return {"scan_id": "0" * 32, "client_id": "acme", "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": NOW.isoformat(), "findings": findings,
            "overlapping_claims": overlaps, "agents_run": ["discount-misuse-v1"], "non_live_data_source": False,
            "ledger_entries_written": len(findings), "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_append_retries": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}
