"""Lane A, AEGIS Gremlin at 4c9d75a (approved fix round 4): regressions for broken-store-flows-v1.

r7  the report refused a gap VALUE of the wrong kind but accepted a gap CONTAINER of the wrong kind: with
    broken-store-flows-v1 in the coverage note, ``store_coverage.catalog`` as a list, null, ``{}``, missing, or with
    a gap counter missing, or a duplicate JSON key resetting a gap to 0, rendered "Broken store flows | yes" with no
    "Not checked" line (exit 0). Each now refuses the report (exit 2) through the real CLI.
X2  ``/stores/{client}/status`` carried ``catalog_reads`` even with the switch off, so switch-off status was not
    main's. The key is now present only with the global catalog switch on.

Real entrypoints: fake Shopify -> /stores/sync -> /stores/snapshot -> detect route -> devtools/rr_report.py;
GET /stores/{client}/status. Fake data only (example.com). No network, no clock.
"""

from __future__ import annotations

import copy
import json
import pathlib
import subprocess
import sys

import pytest

import api
from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, order,
                          write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService
from test_bsf_gremlin_round1 import _coll, _prod, _shop, _translate, _var, client  # noqa: F401
from zbm_schema import catalog as C

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
CLI = pathlib.Path(__file__).resolve().parents[1] / "devtools" / "rr_report.py"
GAP_KEY = "products_variants_over_cap"
# main's /stores/{client}/status keys for a connected client, in order (switch-off parity, integration X2)
MAIN_STATUS_KEYS = ["client_id", "data_source", "kill_switch", "connected", "reason", "shop", "credential_kind",
                    "budget", "snapshot_id", "snapshot_taken_at"]


def _service(tmp_path, fake, *, enabled: bool, flag: bool) -> StoreService:
    c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN))
    if flag:
        c["catalog_reads"] = True
    return StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                        transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                        now=lambda: NOW, compliance=AllowCompliance(), catalog_reads_enabled=enabled)


def _over_cap_scan(client, tmp_path, monkeypatch) -> dict:  # noqa: F811
    """A real scan of a store with one product whose variants run past the read cap (one real gap)."""
    product = _prod(1, variants=[_var(11 + i) for i in range(50)])
    product["variants"]["pageInfo"]["hasNextPage"] = True
    fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES,
                       catalogs={"acme-store": _shop([product], [_coll(1)], [])})
    monkeypatch.setattr(api, "STORE", _service(tmp_path, fake, enabled=True, flag=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    r = client.post("/agents/broken-store-flows/detect", json={"client_id": "acme", "catalog": snap["catalog"]},
                    headers=AUTH)
    assert r.status_code == 200, r.text
    return {"scan_id": "0" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": r.json()["findings"], "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": 2, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def _cli(tmp_path, raw: str) -> tuple[int, str]:
    src, md = tmp_path / "scan.json", tmp_path / "out.md"
    md.unlink(missing_ok=True)
    src.write_text(raw, encoding="utf-8")
    rc = subprocess.run([sys.executable, "-I", str(CLI), str(src), "--md", str(md)], capture_output=True, text=True,
                        timeout=120).returncode
    return rc, md.read_text(encoding="utf-8") if md.exists() else ""


def _with_catalog(scan: dict, value) -> str:
    s = copy.deepcopy(scan)
    if value is _MISSING:
        del s["store_coverage"]["catalog"]
    else:
        s["store_coverage"]["catalog"] = value
    return json.dumps(s)


_MISSING = object()


# ---- r7: the catalog counts container is held to the same fail-closed rule as its values -------------------------

def test_r7_control_a_real_gap_is_disclosed(client, tmp_path, monkeypatch):  # noqa: F811
    scan = _over_cap_scan(client, tmp_path, monkeypatch)
    assert scan["store_coverage"]["catalog"][GAP_KEY] == 1
    assert "broken-store-flows-v1" in scan["store_coverage"]["agents"]
    rc, md = _cli(tmp_path, json.dumps(scan))
    assert rc == 0
    assert sum(1 for line in md.splitlines() if line.startswith("- Not checked:")) == 1


@pytest.mark.parametrize("label", ["list", "null", "empty", "missing", "string", "gap_key_missing"])
def test_r7_a_catalog_container_of_the_wrong_kind_refuses_the_report(client, tmp_path, monkeypatch, label):  # noqa: F811
    scan = _over_cap_scan(client, tmp_path, monkeypatch)
    cat = scan["store_coverage"]["catalog"]
    value = {"list": [cat], "null": None, "empty": {}, "missing": _MISSING, "string": "1",
             "gap_key_missing": {k: v for k, v in cat.items() if k != GAP_KEY}}[label]
    rc, md = _cli(tmp_path, _with_catalog(scan, value))
    assert rc == 2 and md == ""


def test_r7_a_duplicate_json_key_cannot_reset_a_gap(client, tmp_path, monkeypatch):  # noqa: F811
    scan = _over_cap_scan(client, tmp_path, monkeypatch)
    raw = json.dumps(scan)
    dup = raw.replace(f'"{GAP_KEY}": 1', f'"{GAP_KEY}": 1, "{GAP_KEY}": 0')
    assert dup != raw
    rc, md = _cli(tmp_path, dup)
    assert rc == 2 and md == ""


def test_r7_a_duplicate_key_anywhere_in_the_scan_is_refused(client, tmp_path, monkeypatch):  # noqa: F811
    scan = _over_cap_scan(client, tmp_path, monkeypatch)
    raw = json.dumps(scan)
    dup = raw.replace('"non_live_data_source": false', '"non_live_data_source": false, "non_live_data_source": false')
    assert dup != raw
    assert _cli(tmp_path, dup)[0] == 2


def test_r7_a_scan_without_catalog_checks_still_renders(client, tmp_path, monkeypatch):  # noqa: F811
    """A connected store whose catalog was not read: no catalog check, no catalog key -> still reported."""
    scan = _over_cap_scan(client, tmp_path, monkeypatch)
    del scan["store_coverage"]["catalog"]
    del scan["store_coverage"]["agents"]["broken-store-flows-v1"]
    scan["findings"] = [f for f in scan["findings"] if f["agent_id"] != "broken-store-flows-v1"]
    rc, md = _cli(tmp_path, json.dumps(scan))
    assert rc == 0 and "Broken store flows" not in md


def test_r7_the_connector_emits_every_gap_counter_the_report_requires():
    _, counts = _translate(_shop([_prod(1)], [_coll(1)], []))
    assert set(C.CATALOG_GAP_SPECS) <= set(counts)


# ---- X2: switch-off status equals main ---------------------------------------------------------------------------

@pytest.mark.parametrize("flag", [False, True])
def test_x2_switch_off_status_has_mains_keys(client, tmp_path, monkeypatch, flag):  # noqa: F811
    fake = FakeShopify(orders=[order(1)], scopes=("read_orders",))
    monkeypatch.setattr(api, "STORE", _service(tmp_path, fake, enabled=False, flag=flag))
    r = client.get("/stores/acme/status", headers=AUTH)
    assert r.status_code == 200
    assert list(r.json()) == MAIN_STATUS_KEYS
    assert b"catalog_reads" not in r.content


@pytest.mark.parametrize("flag", [False, True])
def test_x2_switch_on_status_says_whether_this_connection_reads_its_catalog(client, tmp_path, monkeypatch,  # noqa: F811
                                                                           flag):
    fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES if flag else ("read_orders",))
    monkeypatch.setattr(api, "STORE", _service(tmp_path, fake, enabled=True, flag=flag))
    st = client.get("/stores/acme/status", headers=AUTH).json()
    assert st["catalog_reads"] is flag
    assert [k for k in st if k != "catalog_reads"] == MAIN_STATUS_KEYS
