"""Lane H spec tests (tester eng-integration-2): Revenue Recovery on Lane D fake stores, from the real routes only.

fake store (Lane D CLI) -> POST /stores/sync -> POST /stores/snapshot (catalog) -> POST
/agents/broken-store-flows/detect -> findings == the manifest (planted leaks found, controls not flagged, by-design
misses listed with reasons) -> a human-applied dry-run fix record -> a later sync of the store with that leak
repaired -> POST /revenue-recovery/recheck -> fixed -> rr_report (dict, Markdown and the devtools CLI) shows it per
evidence class, never summed. Plus not fixed, recurred, another client's finding, an out-of-order snapshot, a
replay, a key conflict, the ledger down and both catalog switches off.

Written from the spec in the overnight brief, not from the builder's code. Fake data only.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import api
import rr_recheck
import rr_report
from _store_fakes import MemoryLedger
from conftest import TEST_SERVICE_TOKEN
from store_connector.ledger import ledger_from_env
from test_lane_h_fakestore import (BSF_AGENT, BY_DESIGN_MISSES, CLI, MIXES, SEEDS, SERVICE_DIR, T_AFTER, T_APPLIED,
                                   T_BEFORE, T_LATER, connect, control_entity_ids, expected_from_manifest,
                                   finding_keys, generate, load, repaired)

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
DETECT = "/agents/broken-store-flows/detect"
RECHECK = "/revenue-recovery/recheck"
CLASSES = ("OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN")
PLAN = ["Open the product in Shopify admin and correct it as the finding says.",
        "Open the storefront and confirm the product page can be added to cart."]


@pytest.fixture()
def http():
    return TestClient(api.app)


@pytest.fixture()
def ledger(monkeypatch):
    mem = MemoryLedger()
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=mem))
    return mem


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    """Generated once per module: (seed, mix) -> store directory, through Lane D's CLI."""
    cache: dict = {}

    def get(seed: int, mix: str = "default-one-of-each", extra: tuple = ()) -> tuple[dict, dict]:
        key = (seed, mix, extra)
        if key not in cache:
            out = tmp_path_factory.mktemp(f"store-{seed}-{mix}")
            cache[key] = generate(out / "store", seed, [*MIXES[mix], *extra])
        return load(cache[key])
    return get


# ---- route helpers ----------------------------------------------------------------------------------------------

def sync_and_snapshot(http: TestClient, cs) -> dict:
    r = http.post("/stores/sync", json={"client_id": cs.client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    r = http.post("/stores/snapshot", json={"client_id": cs.client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def detect(http: TestClient, client_id: str, snap: dict) -> list[dict]:
    r = http.post(DETECT, json={"client_id": client_id, "catalog": snap["catalog"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["findings"]


def read_store(http, monkeypatch, cs, store: dict, at: datetime) -> dict:
    """Serve ``store`` at time ``at`` and take a snapshot through the real routes."""
    monkeypatch.setattr(api, "STORE", cs.service)
    cs.serve(store, at)
    return sync_and_snapshot(http, cs)


def recheck_snapshot(snap: dict) -> dict:
    """The re-check's snapshot, straight from the /stores/snapshot body."""
    out = {"snapshot_id": snap["snapshot_id"], "taken_at": snap["coverage"]["taken_at"], "orders": snap["orders"]}
    if "catalog" in snap:
        out["catalog"] = snap["catalog"]
        out["client_id"] = snap["client_id"]        # whose store this is, as /stores/snapshot names it (LH-T1)
    return out


def fix_record(finding: dict, *, fix_id: str = "fix-lane-h-1", applied_at: datetime = T_APPLIED) -> dict:
    return {"fix_id": fix_id, "finding_id": finding["finding_id"], "mode": "dry_run", "plan_steps": list(PLAN),
            "applied_by_human": True, "applied_by": "op-0001", "applied_at": applied_at.isoformat()}


def recheck_body(finding: dict, fix: dict, snap: dict, **extra) -> dict:
    return {"client_id": finding["client_id"], "finding": finding, "fix": fix, "snapshot": recheck_snapshot(snap),
            **extra}


def post_recheck(http: TestClient, body: dict):
    return http.post(RECHECK, json=body, headers=AUTH)


def scan_result(client_id: str, snap: dict, findings: list[dict]) -> dict:
    """A scan result of a connected store in the shape orchestrator-go returns (only BSF findings here)."""
    return {"scan_id": "1" * 32, "client_id": client_id, "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": snap["coverage"]["taken_at"],
            "findings": findings, "overlapping_claims": {}, "agents_run": [BSF_AGENT],
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}


def _leak_and_finding(manifest: dict, findings: list[dict], subtype: str) -> tuple[dict, dict]:
    exp = expected_from_manifest(manifest)
    leak = next(lk for lk in manifest["leaks"] if lk["subtype"] == subtype)
    meth, etype, eid = exp.found[leak["leak_id"]]
    finding = next(f for f in findings if (f["methodology_id"], f["entity_type"], f["entity_id"]) == (meth, etype, eid))
    return leak, finding


def _a_total_line(text: str) -> bool:
    """A line that states a summed dollar amount ("total ... $" in any case)."""
    return any("total" in ln.lower() and "$" in ln for ln in text.splitlines())


def _no_figure_anywhere(result: dict) -> bool:
    return all(result["recovered"][c]["figure"] is None for c in CLASSES)


# ---- 1. scan == manifest, 5 seeds x 3 leak mixes ---------------------------------------------------------------

@pytest.mark.parametrize("mix", sorted(MIXES))
@pytest.mark.parametrize("seed", SEEDS)
def test_scan_findings_equal_the_manifest(http, monkeypatch, tmp_path, stores, seed, mix):
    store, manifest = stores(seed, mix)
    cs = connect(tmp_path, store)
    snap = read_store(http, monkeypatch, cs, store, T_BEFORE)
    assert snap["coverage"]["agents"][BSF_AGENT]["covered"] is True
    findings = detect(http, cs.client_id, snap)
    exp = expected_from_manifest(manifest)
    assert finding_keys(findings) == exp.keys
    assert len(findings) == len(exp.keys)                      # one finding per planted leak, no duplicates
    named = {f["entity_id"] for f in findings}
    assert not named & control_entity_ids(manifest)            # no look-alike control flagged
    for f in findings:
        assert f["client_id"] == cs.client_id and f["evidence_class"] == "UNKNOWN"
        assert f.get("recoverable_value") is None
    # by-design misses: exactly the planted leaks of the three subtypes the checks cannot see, each with a reason
    missed_subtypes = {lk["subtype"] for lk in manifest["leaks"] if lk["leak_id"] in exp.missed}
    assert missed_subtypes <= set(BY_DESIGN_MISSES)
    assert all(exp.missed[k] for k in exp.missed)


@pytest.mark.parametrize("seed", SEEDS[:2])
def test_a_store_with_only_controls_gives_no_finding(http, monkeypatch, tmp_path, stores, seed):
    store, manifest = stores(seed, "default-one-of-each", ("--leak", "all=0"))
    assert manifest["leaks"] == [] and manifest["controls"]
    cs = connect(tmp_path, store)
    assert detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE)) == []


@pytest.mark.parametrize("seed", SEEDS[:3])
def test_the_lane_h_grader_agrees_and_lists_by_design_misses_with_reasons(http, monkeypatch, tmp_path, stores, seed):
    """Cross-check with the integration's own grader CLI (devtools/sandbox_store.py grade)."""
    store, manifest = stores(seed)
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    store_dir = tmp_path / "graded"
    generate(store_dir, seed)
    fpath = tmp_path / "findings.json"
    fpath.write_text(json.dumps(findings), encoding="utf-8")
    res = subprocess.run([sys.executable, str(CLI), "grade", "--store", str(store_dir), "--findings", str(fpath)],
                         cwd=SERVICE_DIR, capture_output=True, text=True, timeout=120, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    text = res.stdout
    for leak_id in expected_from_manifest(manifest).missed:
        assert leak_id in text
    # a finding dropped is caught by the grader
    fpath.write_text(json.dumps(findings[1:]), encoding="utf-8")
    res = subprocess.run([sys.executable, str(CLI), "grade", "--store", str(store_dir), "--findings", str(fpath)],
                         cwd=SERVICE_DIR, capture_output=True, text=True, timeout=120, check=False)
    assert res.returncode == 1, res.stdout + res.stderr


# ---- 2. fixed / not fixed / recurred, through the routes ---------------------------------------------------------

DETECTABLE = ("single_variant_sold_out", "all_variants_sold_out", "only_variant_zero_price",
              "one_of_many_variants_zero_price", "menu_item_to_deleted_product", "menu_item_to_draft_product")


@pytest.mark.parametrize("subtype,seed", list(zip(DETECTABLE, SEEDS + SEEDS[:1])))
def test_a_repaired_leak_rechecks_fixed_and_the_report_shows_it(http, ledger, monkeypatch, tmp_path, stores,
                                                                 subtype, seed):
    store, manifest = stores(seed)
    cs = connect(tmp_path, store)
    before = read_store(http, monkeypatch, cs, store, T_BEFORE)
    findings = detect(http, cs.client_id, before)
    leak, finding = _leak_and_finding(manifest, findings, subtype)
    fixed_store = repaired(store, leak)
    after = read_store(http, monkeypatch, cs, fixed_store, T_AFTER)
    # the repair removed exactly that leak from a fresh scan; every other planted leak is still found
    assert finding_keys(detect(http, cs.client_id, after)) == finding_keys(findings) - finding_keys([finding])
    r = post_recheck(http, recheck_body(finding, fix_record(finding), after))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "fixed", out
    assert out["finding_id"] == finding["finding_id"]
    assert set(out["recovered"]) == set(CLASSES)
    assert out["recovered"]["UNKNOWN"]["figure"] is None
    assert not any("total" in k.lower() for k in out)
    assert len(ledger.events) == 1 and ledger.events[0]["payload"] == out
    # the report: one re-check row, its status, one line per evidence class, never a total
    rep = rr_report.build_report(scan_result(cs.client_id, before, findings), [out])
    (row,) = rep["rechecks"]
    assert row["finding_id"] == finding["finding_id"] and row["status"] == "fixed"
    assert [e["evidence_class"] for e in row["recovered"]] == list(CLASSES)
    md = rr_report.render_markdown(rep)
    assert finding["finding_id"] in md
    section = md[md.index(finding["finding_id"]) - 400:]
    assert "fixed" in section
    for c in CLASSES:
        assert f"| {c} |" in section
    assert not _a_total_line(section)


def test_the_leak_still_there_rechecks_not_fixed(http, ledger, monkeypatch, tmp_path, stores):
    store, manifest = stores(SEEDS[1])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    _, finding = _leak_and_finding(manifest, findings, "all_variants_sold_out")
    after = read_store(http, monkeypatch, cs, store, T_AFTER)            # nobody repaired anything
    out = post_recheck(http, recheck_body(finding, fix_record(finding), after)).json()
    assert out["status"] == "not_fixed", out
    assert _no_figure_anywhere(out)


def test_a_different_leak_repaired_does_not_fix_this_one(http, ledger, monkeypatch, tmp_path, stores):
    store, manifest = stores(SEEDS[2])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    _, finding = _leak_and_finding(manifest, findings, "only_variant_zero_price")
    other, _ = _leak_and_finding(manifest, findings, "one_of_many_variants_zero_price")
    after = read_store(http, monkeypatch, cs, repaired(store, other), T_AFTER)
    out = post_recheck(http, recheck_body(finding, fix_record(finding), after)).json()
    assert out["status"] == "not_fixed", out


@pytest.mark.parametrize("subtype", ["single_variant_sold_out", "menu_item_to_draft_product"])
def test_fixed_then_back_rechecks_recurred(http, ledger, monkeypatch, tmp_path, stores, subtype):
    store, manifest = stores(SEEDS[3])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    leak, finding = _leak_and_finding(manifest, findings, subtype)
    fixed_snap = read_store(http, monkeypatch, cs, repaired(store, leak), T_AFTER)
    first = post_recheck(http, recheck_body(finding, fix_record(finding), fixed_snap)).json()
    assert first["status"] == "fixed", first
    back = read_store(http, monkeypatch, cs, store, T_LATER)              # the same fault is back
    out = post_recheck(http, recheck_body(finding, fix_record(finding), back)).json()
    assert out["status"] == "recurred", out
    assert out["recurred_after_snapshot_id"] == fixed_snap["snapshot_id"]
    assert _no_figure_anywhere(out)
    assert len(ledger.events) == 2
    rep = rr_report.build_report(scan_result(cs.client_id, back, findings), [first, out])
    assert [r["status"] for r in rep["rechecks"]] == ["fixed", "recurred"]


# ---- 3. refusals and ordering ------------------------------------------------------------------------------------

def _two_clients(http, monkeypatch, tmp_path, stores):
    store_a, man_a = stores(SEEDS[0])
    store_b, man_b = stores(SEEDS[4])
    assert store_a["client"]["client_id"] != store_b["client"]["client_id"]
    a = connect(tmp_path, store_a)
    fa = detect(http, a.client_id, read_store(http, monkeypatch, a, store_a, T_BEFORE))
    b = connect(tmp_path, store_b)
    fb = detect(http, b.client_id, read_store(http, monkeypatch, b, store_b, T_BEFORE))
    leak_a, finding_a = _leak_and_finding(man_a, fa, "all_variants_sold_out")
    after_a = read_store(http, monkeypatch, a, repaired(store_a, leak_a), T_AFTER)
    return finding_a, fb[0], after_a


def test_a_fix_record_for_another_clients_finding_is_refused(http, ledger, monkeypatch, tmp_path, stores):
    finding_a, finding_b, after_a = _two_clients(http, monkeypatch, tmp_path, stores)
    # the fix names client B's finding while the re-check is client A's finding
    body = recheck_body(finding_a, fix_record(finding_b), after_a)
    r = post_recheck(http, body)
    assert r.status_code == 422, r.text
    # client B's finding sent as client A's re-check
    body = recheck_body(finding_b, fix_record(finding_b), after_a)
    body["client_id"] = finding_a["client_id"]
    r = post_recheck(http, body)
    assert r.status_code == 422, r.text
    assert ledger.events == []


def test_a_snapshot_taken_before_the_fix_never_says_fixed(http, ledger, monkeypatch, tmp_path, stores):
    store, manifest = stores(SEEDS[0])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    leak, finding = _leak_and_finding(manifest, findings, "only_variant_zero_price")
    # the store already looks repaired, but this read is from before the fix was applied
    early = read_store(http, monkeypatch, cs, repaired(store, leak), T_APPLIED - timedelta(hours=2))
    out = post_recheck(http, recheck_body(finding, fix_record(finding), early)).json()
    assert out["status"] == "inconclusive", out
    assert _no_figure_anywhere(out)


def test_an_older_snapshot_after_a_newer_fixed_is_not_a_recurrence(http, ledger, monkeypatch, tmp_path, stores):
    store, manifest = stores(SEEDS[2])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    leak, finding = _leak_and_finding(manifest, findings, "single_variant_sold_out")
    still_broken = read_store(http, monkeypatch, cs, store, T_AFTER)
    fixed_later = read_store(http, monkeypatch, cs, repaired(store, leak), T_LATER)
    assert post_recheck(http, recheck_body(finding, fix_record(finding), fixed_later)).json()["status"] == "fixed"
    out = post_recheck(http, recheck_body(finding, fix_record(finding), still_broken)).json()
    assert out["status"] in ("not_fixed", "inconclusive"), out
    assert _no_figure_anywhere(out)


def test_a_replayed_recheck_is_idempotent(http, ledger, monkeypatch, tmp_path, stores):
    store, manifest = stores(SEEDS[4])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    leak, finding = _leak_and_finding(manifest, findings, "menu_item_to_deleted_product")
    body = recheck_body(finding, fix_record(finding),
                        read_store(http, monkeypatch, cs, repaired(store, leak), T_AFTER))
    first = post_recheck(http, body)
    second = post_recheck(http, copy.deepcopy(body))
    assert (first.status_code, second.status_code) == (200, 200)
    assert first.headers["Idempotent-Replay"] == "false" and second.headers["Idempotent-Replay"] == "true"
    assert first.json() == second.json() and first.json()["status"] == "fixed"
    assert len(ledger.events) == 1


@pytest.mark.parametrize("change", ["catalog_leak_back", "plan_steps", "applied_at"])
def test_the_same_key_with_a_different_body_is_409(http, ledger, monkeypatch, tmp_path, stores, change):
    store, manifest = stores(SEEDS[1])
    cs = connect(tmp_path, store)
    before = read_store(http, monkeypatch, cs, store, T_BEFORE)
    findings = detect(http, cs.client_id, before)
    leak, finding = _leak_and_finding(manifest, findings, "single_variant_sold_out")
    body = recheck_body(finding, fix_record(finding),
                        read_store(http, monkeypatch, cs, repaired(store, leak), T_AFTER))
    first = post_recheck(http, body)
    assert first.status_code == 200 and first.json()["status"] == "fixed"
    other = copy.deepcopy(body)
    if change == "catalog_leak_back":       # same snapshot id, but the catalog of the unrepaired store
        other["snapshot"]["catalog"] = before["catalog"]
    elif change == "plan_steps":
        other["fix"]["plan_steps"] = ["Something else was done."]
    else:
        other["fix"]["applied_at"] = (T_APPLIED - timedelta(hours=1)).isoformat()
    r = post_recheck(http, other)
    assert r.status_code == 409, r.text
    assert len(ledger.events) == 1
    again = post_recheck(http, body)
    assert again.status_code == 200 and again.json() == first.json()


@pytest.mark.parametrize("down", ["no_ledger_configured", "ledger_write_fails"])
def test_ledger_down_is_503_and_nothing_is_stored(http, monkeypatch, tmp_path, stores, down):
    store, manifest = stores(SEEDS[3])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    leak, finding = _leak_and_finding(manifest, findings, "only_variant_zero_price")
    fixed_snap = read_store(http, monkeypatch, cs, repaired(store, leak), T_AFTER)
    body = recheck_body(finding, fix_record(finding), fixed_snap)
    if down == "no_ledger_configured":      # what api.py builds when DETECTION_LEDGER_URL / _TOKEN_FILE are unset
        failing = ledger_from_env({}, department=rr_recheck.DEPARTMENT)
    else:
        failing = MemoryLedger(fail_types=("rr_recheck_recorded",))
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=failing))
    r = post_recheck(http, body)
    assert r.status_code == 503, r.text
    assert "LEDGER_UNAVAILABLE" in r.text
    if isinstance(failing, MemoryLedger):
        assert failing.events == []
    # nothing stored: the ledger is back, the same request is computed fresh (not a replay) ...
    up = MemoryLedger()
    failing_service = api.RECHECK
    healthy = rr_recheck.RecheckService(ledger=up)
    monkeypatch.setattr(api, "RECHECK", healthy)
    assert failing_service is not healthy
    back = read_store(http, monkeypatch, cs, store, T_LATER)
    # ... and a later leak-present re-check on the healthy service has no earlier "fixed" to recur from
    out = post_recheck(http, recheck_body(finding, fix_record(finding), back)).json()
    assert out["status"] == "not_fixed", out
    r = post_recheck(http, body)
    assert r.status_code == 200 and r.headers["Idempotent-Replay"] == "false"
    assert len(up.events) == 2


def test_ledger_down_on_the_same_service_stores_nothing(http, monkeypatch, tmp_path, stores):
    """One service: the ledger fails, then recovers. The failed attempt left no result and no "fixed" memory."""
    store, manifest = stores(SEEDS[3])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    leak, finding = _leak_and_finding(manifest, findings, "only_variant_zero_price")
    fixed_snap = read_store(http, monkeypatch, cs, repaired(store, leak), T_AFTER)
    back = read_store(http, monkeypatch, cs, store, T_LATER)
    mem = MemoryLedger(fail_types=("rr_recheck_recorded",))
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=mem))
    assert post_recheck(http, recheck_body(finding, fix_record(finding), fixed_snap)).status_code == 503
    mem.fail_types = ()
    out = post_recheck(http, recheck_body(finding, fix_record(finding), back)).json()
    assert out["status"] == "not_fixed", out                    # not "recurred": the failed "fixed" was not kept
    r = post_recheck(http, recheck_body(finding, fix_record(finding), fixed_snap))
    assert r.status_code == 200 and r.headers["Idempotent-Replay"] == "false"
    assert [e["payload"]["status"] for e in mem.events] == ["not_fixed", "fixed"]


# ---- 4. incomplete catalogs never prove a fix ------------------------------------------------------------------

@pytest.mark.parametrize("subtype,cut", [("all_variants_sold_out", "products_complete"),
                                         ("menu_item_to_deleted_product", "menus_complete"),
                                         ("menu_item_to_draft_product", "products_complete"),
                                         ("only_variant_zero_price", "products_complete")])
def test_a_catalog_cut_short_without_the_entity_is_never_fixed(http, ledger, monkeypatch, tmp_path, stores,
                                                                subtype, cut):
    store, manifest = stores(SEEDS[0])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    _, finding = _leak_and_finding(manifest, findings, subtype)
    after = read_store(http, monkeypatch, cs, store, T_AFTER)              # leak still there in the store ...
    body = copy.deepcopy(recheck_body(finding, fix_record(finding), after))
    cat = body["snapshot"]["catalog"]
    eid = finding["entity_id"]
    # ... but this read was cut short before it reached the entity (or the product it links to)
    cat[cut] = False
    if finding["entity_type"] == "menu_item" and cut == "menus_complete":
        cat["menu_items"] = [i for i in cat["menu_items"] if i["menu_item_id"] != eid]
    elif finding["entity_type"] == "menu_item":
        target = next(i["target_id"] for i in cat["menu_items"] if i["menu_item_id"] == eid)
        cat["products"] = [p for p in cat["products"] if p["product_id"] != target]
    elif finding["entity_type"] == "product":
        cat["products"] = [p for p in cat["products"] if p["product_id"] != eid]
    else:
        cat["products"] = [p for p in cat["products"] if all(v["variant_id"] != eid for v in p["variants"])]
    body["snapshot"]["snapshot_id"] = "snap-cut-short-1"
    out = post_recheck(http, body).json()
    assert out.get("status") == "inconclusive", out
    assert _no_figure_anywhere(out)


# ---- 5. both catalog switches off: behaviour as on main ----------------------------------------------------------

MAIN_SNAPSHOT_KEYS = {"client_id", "orders", "coverage", "snapshot_id", "data_source"}


@pytest.mark.parametrize("env_switch,conn_switch", [(False, False), (False, True), (True, False)])
def test_catalog_switches_off_change_nothing(http, ledger, monkeypatch, tmp_path, stores, env_switch, conn_switch):
    store, manifest = stores(SEEDS[0])
    on = connect(tmp_path, store)
    findings = detect(http, on.client_id, read_store(http, monkeypatch, on, store, T_BEFORE))
    leak, finding = _leak_and_finding(manifest, findings, "all_variants_sold_out")
    (tmp_path / "off").mkdir()
    off = connect(tmp_path / "off", store, env_switch=env_switch, conn_switch=conn_switch)
    snap = read_store(http, monkeypatch, off, repaired(store, leak), T_AFTER)
    assert set(snap) == MAIN_SNAPSHOT_KEYS
    assert BSF_AGENT not in snap["coverage"]["agents"] and "catalog" not in snap["coverage"]
    from store_connector import shopify_models as m
    sent = {b["query"] for b in off.fake.graphql_bodies}
    assert not sent & set(m.CATALOG_QUERIES)
    # no catalog: a broken-store-flow finding cannot be proved fixed
    out = post_recheck(http, recheck_body(finding, fix_record(finding), snap)).json()
    assert out["status"] == "inconclusive", out
    # the report of a scan without the catalog does not list the check
    scan = scan_result(off.client_id, snap, [])
    scan["agents_run"] = []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "Broken store flows" not in md


# ---- 6. money per class, never summed: a MODELED figure from RR-P2 -----------------------------------------------

def _daily(fix_day: date, days_before: int, days_after: int) -> list[dict]:
    rows = []
    base = {"web": 90_000, "retail": 110_000, "wholesale": 130_000}
    for seg, b in base.items():
        for t in range(-days_before, days_after):
            day = fix_day + timedelta(days=t)
            wiggle = ((t * 7919 + len(seg) * 104729) % 61) - 30
            cents = b * (1000 + wiggle) // 1000
            if seg == "web" and t >= 0:
                cents += cents // 4
            rows.append({"segment": seg, "date": day.isoformat(), "revenue_cents": cents, "orders": cents // 4000,
                         "complete": True})
    return rows


def test_report_shows_a_modeled_figure_on_its_own_row_and_never_a_sum(http, ledger, monkeypatch, tmp_path, stores):
    store, manifest = stores(SEEDS[2], "default-one-of-each", ("--orders", "0"))
    cs = connect(tmp_path, store)
    t0 = datetime(2026, 10, 1, 12, tzinfo=T_BEFORE.tzinfo)
    applied = datetime(2026, 10, 2, 9, tzinfo=T_BEFORE.tzinfo)
    t1 = datetime(2026, 11, 2, 12, tzinfo=T_BEFORE.tzinfo)
    before = read_store(http, monkeypatch, cs, store, t0)
    findings = detect(http, cs.client_id, before)
    leak, finding = _leak_and_finding(manifest, findings, "one_of_many_variants_zero_price")
    after = read_store(http, monkeypatch, cs, repaired(store, leak), t1)
    revenue = {"segments": ["web", "retail", "wholesale"], "fix_segments": ["web"],
               "daily": _daily(applied.date(), 60, 31), "other_fixes": [], "promotions": []}
    r = post_recheck(http, recheck_body(finding, fix_record(finding, applied_at=applied), after, revenue=revenue))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "fixed", out
    figures = {c: out["recovered"][c]["figure"] for c in CLASSES}
    assert figures["UNKNOWN"] is None
    assert figures["MODELED"] is not None, out["recovered"]["MODELED"]
    scan = scan_result(cs.client_id, before, findings)
    rep = rr_report.build_report(scan, [out])
    md = rr_report.render_markdown(rep)
    lo, hi = figures["MODELED"]["low_usd"], figures["MODELED"]["high_usd"]
    modeled_lines = [ln for ln in md.splitlines() if ln.startswith("| MODELED |")]
    assert len(modeled_lines) == 1
    assert lo in modeled_lines[0].replace(",", "") and hi in modeled_lines[0].replace(",", "")
    assert not _a_total_line(md[md.index(finding["finding_id"]):])
    # the devtools CLI (the report's real entrypoint) renders the same section
    scan_path, rc_path, md_path = tmp_path / "scan.json", tmp_path / "rechecks.json", tmp_path / "report.md"
    scan_path.write_text(json.dumps(scan), encoding="utf-8")
    rc_path.write_text(json.dumps([out]), encoding="utf-8")
    res = subprocess.run([sys.executable, str(SERVICE_DIR / "devtools" / "rr_report.py"), str(scan_path), "--md",
                          str(md_path), "--rechecks", str(rc_path)], cwd=SERVICE_DIR, capture_output=True, text=True,
                         timeout=120, check=False)
    assert res.returncode == 0, res.stderr
    assert md_path.read_text(encoding="utf-8") == md


def test_the_report_refuses_a_recheck_of_another_client(http, ledger, monkeypatch, tmp_path, stores):
    finding_a, finding_b, after_a = _two_clients(http, monkeypatch, tmp_path, stores)
    out = post_recheck(http, recheck_body(finding_a, fix_record(finding_a), after_a)).json()
    assert out["status"] == "fixed"
    scan_b = scan_result(finding_b["client_id"], after_a, [finding_b])
    scan_b["store_coverage"] = copy.deepcopy(scan_b["store_coverage"])
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan_b, [out])


# ---- 7. adversarial: what the re-check is given --------------------------------------------------------------------

def test_a_finding_whose_id_is_not_its_own_is_never_fixed(http, ledger, monkeypatch, tmp_path, stores):
    """A finding id that compute_finding_id would not give for its client/agent/entity matches nothing the detector
    re-finds, so 'absent' proves nothing: refused or inconclusive, never fixed."""
    store, manifest = stores(SEEDS[1])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    _, finding = _leak_and_finding(manifest, findings, "all_variants_sold_out")
    forged = copy.deepcopy(finding)
    forged["finding_id"] = "rrf1-" + "0" * 40
    after = read_store(http, monkeypatch, cs, store, T_AFTER)              # the leak is still in the store
    r = post_recheck(http, recheck_body(forged, fix_record(forged), after))
    assert r.status_code == 422 or r.json()["status"] != "fixed", r.text


def test_another_clients_snapshot_never_proves_a_fix(http, ledger, monkeypatch, tmp_path, stores):
    """Client A's finding re-checked on client B's store read (B's store has no such leak): never 'fixed'."""
    store_a, man_a = stores(SEEDS[0])
    store_b, _ = stores(SEEDS[4], "default-one-of-each", ("--leak", "all=0"))
    a = connect(tmp_path, store_a)
    findings = detect(http, a.client_id, read_store(http, monkeypatch, a, store_a, T_BEFORE))
    _, finding = _leak_and_finding(man_a, findings, "menu_item_to_deleted_product")
    b = connect(tmp_path, store_b)
    snap_b = read_store(http, monkeypatch, b, store_b, T_AFTER)
    assert snap_b["client_id"] != a.client_id
    r = post_recheck(http, recheck_body(finding, fix_record(finding), snap_b))
    assert r.status_code == 422 or r.json()["status"] != "fixed", r.text
    assert ledger.events == []
    # the same with the snapshot's client id dropped (a caller that strips it): still never fixed
    body = recheck_body(finding, fix_record(finding), snap_b)
    del body["snapshot"]["client_id"]
    r = post_recheck(http, body)
    assert r.status_code == 422 or r.json()["status"] != "fixed", r.text
    assert ledger.events == []


def test_one_snapshot_id_names_one_catalog_across_rechecks(http, ledger, monkeypatch, tmp_path, stores):
    """Two re-checks (two findings, so two keys) on the same snapshot id must carry the same catalog: a second
    body that reuses the id with another catalog is a conflict, not a second truth about the store."""
    store, manifest = stores(SEEDS[2])
    cs = connect(tmp_path, store)
    before = read_store(http, monkeypatch, cs, store, T_BEFORE)
    findings = detect(http, cs.client_id, before)
    leak, first = _leak_and_finding(manifest, findings, "single_variant_sold_out")
    _, second = _leak_and_finding(manifest, findings, "all_variants_sold_out")
    after = read_store(http, monkeypatch, cs, repaired(store, leak), T_AFTER)
    assert post_recheck(http, recheck_body(first, fix_record(first), after)).json()["status"] == "fixed"
    other = copy.deepcopy(recheck_body(second, fix_record(second, fix_id="fix-lane-h-2"), after))
    other["snapshot"]["catalog"] = copy.deepcopy(before["catalog"])     # same snapshot id, another catalog
    r = post_recheck(http, other)
    assert r.status_code == 409, r.text
    assert len(ledger.events) == 1


def test_a_dead_link_repointed_to_an_empty_collection_is_not_fixed(http, ledger, monkeypatch, tmp_path, stores):
    """The menu item no longer points at a deleted product, but now at an empty collection (BSF-2 on the same
    menu item, so the same finding id): the shopper's path is still broken. Never fixed, and not a plain
    'leak present' either: the original dead link is gone, the object has another leak."""
    store, manifest = stores(SEEDS[3])
    cs = connect(tmp_path, store)
    findings = detect(http, cs.client_id, read_store(http, monkeypatch, cs, store, T_BEFORE))
    leak, finding = _leak_and_finding(manifest, findings, "menu_item_to_deleted_product")
    changed = copy.deepcopy(store)
    changed["collections"].append({"handle": "fake-empty-lane-h", "id": "gid://shopify/Collection/9399999999",
                                   "legacyResourceId": "9399999999", "products": {"nodes": []},
                                   "publishedOnOnlineStore": True, "title": "Fake Empty Lane H"})
    item_gid = next(e["id"] for e in leak["entities"] if e["type"] == "MenuItem")
    for mn in changed["menus"]:
        for item in mn["items"]:
            if item["id"] == item_gid:
                item["type"] = "COLLECTION"
                item["resourceId"] = "gid://shopify/Collection/9399999999"
    after = read_store(http, monkeypatch, cs, changed, T_AFTER)
    refound = [f for f in detect(http, cs.client_id, after) if f["finding_id"] == finding["finding_id"]]
    assert [f["methodology_id"] for f in refound] == ["bsf_empty_collection"]
    out = post_recheck(http, recheck_body(finding, fix_record(finding), after)).json()
    assert out["status"] == "inconclusive", out
    assert _no_figure_anywhere(out)
