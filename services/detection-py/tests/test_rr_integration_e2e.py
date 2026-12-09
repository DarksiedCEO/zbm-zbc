"""Lane H: the Revenue Recovery path for broken store flows, end to end on FAKE data, from real entrypoints.

  devtools/sandbox_store.py generate (Lane D CLI, seeded)            -> store.json + manifest.json (ground truth)
  a fake Shopify Admin API serving that store (tests/_sandbox_admin)  -> POST /stores/sync, POST /stores/snapshot
  the routes orchestrator-go RunFullScan calls, catalog step included -> findings
  devtools/sandbox_store.py grade                                     -> findings == manifest, expected misses listed
  Lane B: POST /revenue-recovery/fix-plans (decision, then a chosen automatable option) -> /approve (approval token
  from RR_FIX_APPROVAL_TOKEN_FILE) -> a person applies the plan in the admin (tests/_sandbox_admin.apply_by_hand)
  -> /applied, which answers ``recheck_fix`` (Lane C's FixRecord)
  for a finding whose fix is a person's decision (a price, a dead link to a deleted product): a hand-applied record,
  and devtools/sandbox_store.py generate --repair L00n                -> the later store
  POST /stores/sync + /stores/snapshot -> POST /revenue-recovery/recheck -> fixed / not_fixed / recurred
  devtools/rr_report.py SCAN.json --rechecks RECHECKS.json            -> the client report shows the re-check

Wiring map: docs/rr/wiring-lane-h.md. orchestrator-go itself is not started here: the scan is driven through the same
detection-py routes, in the same order, that RunFullScan calls (orchestrator-go's own test of its catalog step is
cmd/orchestrator/store_catalog_scan_test.go). Fakes: Shopify (httpx.MockTransport), the evidence ledger (in memory),
Compliance (ALLOW). Nothing leaves the process except the CLI subprocesses, which read and write files only.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
import rr_recheck
import rr_report
from _sandbox_admin import admin_catalog, admin_orders, apply_by_hand, load_store, write_store
from _store_fakes import (CATALOG_SCOPES, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn,
                          write_connections, write_secret)
from agents import broken_store_flows as bsf
from conftest import TEST_SERVICE_TOKEN
from rr_fix.gate import ENV_TOKEN_FILE, HEADER as APPROVAL_HEADER, ApprovalGate
from rr_fix.service import FixPlanService
from sandbox_store.grade import EXPECTED_MISSES, entity_id, grade
from store_connector.service import StoreService

SERVICE_DIR = Path(__file__).resolve().parents[1]
SEED = 4242
CLIENT = "fake-client-4242"
SHOP = "acme-store"
AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
APPROVAL = "approval-TESTONLY-lane-h-not-a-secret"
# Every generated order is dated 2026-09-01..2026-11-30 (sandbox_store.generator BASE_INSTANT + 90 days), so the
# store reads happen after them; all are in the past, as the re-check route requires.
T_SCAN = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
T_APPLIED = T_SCAN + timedelta(hours=20)
T_RECHECK = T_SCAN + timedelta(days=2)
T_LATER = T_SCAN + timedelta(days=4)
ORDER_AGENTS = ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                "/agents/abandoned-cart-coverage/detect")
EMPTY_AGENTS = {"/agents/renewal-never-triggered/detect": "subscriptions",
                "/agents/server-side-attribution/detect": "events",
                "/agents/cross-channel-attribution/detect": "touchpoints",
                "/agents/platform-integration/detect": "statuses",
                "/agents/contract-pricing-term-drift/detect": "terms"}


def cli(*args: str) -> subprocess.CompletedProcess:
    """Run a devtools CLI as an operator would (no shell), from the service directory."""
    return subprocess.run([sys.executable, *args], cwd=SERVICE_DIR, capture_output=True, text=True, timeout=120,
                          check=False)


def generate(out: Path, *repairs: str) -> Path:
    args = ["devtools/sandbox_store.py", "generate", "--seed", str(SEED), "--out", str(out)]
    for leak_id in repairs:
        args += ["--repair", leak_id]
    done = cli(*args)
    assert done.returncode == 0, done.stderr
    return out


@pytest.fixture(scope="module")
def stores(tmp_path_factory) -> dict[str, Path]:
    """The planted store, and the same store after a person repaired each leak the detector reports."""
    base = tmp_path_factory.mktemp("lane-h-stores")
    out = {"planted": generate(base / "planted")}
    manifest = json.loads((out["planted"] / "manifest.json").read_text())
    for leak in manifest["leaks"]:
        out[leak["leak_id"]] = generate(base / f"repaired-{leak['leak_id']}", leak["leak_id"])
    return out


def manifest_of(store_dir: Path) -> dict:
    return json.loads((store_dir / "manifest.json").read_text())


def leak_of(store_dir: Path, subtype: str) -> dict:
    return next(l for l in manifest_of(store_dir)["leaks"] if l["subtype"] == subtype)


class StoreRig:
    """One connected fake store behind the real store connector: ``read(store_dir, at)`` makes the fake Shopify serve
    that store and syncs it at that time, like a later scheduled store read."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = T_SCAN
        self.shopify = FakeShopify(scopes=CATALOG_SCOPES, shops={SHOP: []}, tokens={SHOP: TOKEN}, catalogs={})
        c = conn(CLIENT, SHOP, write_secret(tmp_path, "fake.token", TOKEN))
        c["catalog_reads"] = True
        self.ledger = MemoryLedger()
        self.service = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=self.ledger,
                                    transport=self.shopify.transport, monotonic=Clock().monotonic,
                                    sleep=Clock().sleep, now=lambda: self.now, compliance=AllowCompliance(),
                                    catalog_reads_enabled=True)
        monkeypatch.setattr(api, "STORE", self.service)
        self.recheck_ledger = MemoryLedger(department=rr_recheck.DEPARTMENT)
        monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=self.recheck_ledger))
        # Lane B's fixer exactly as api.py builds it, its approval secret read from RR_FIX_APPROVAL_TOKEN_FILE; the
        # clock is the rig's, so approval and applied times line up with the store reads.
        gate = ApprovalGate.from_env({ENV_TOKEN_FILE: write_secret(tmp_path, "approval.token", APPROVAL)},
                                     TEST_SERVICE_TOKEN)
        self.fix_ledger = MemoryLedger()
        monkeypatch.setattr(api, "FIXER", FixPlanService(store=api._HeldSnapshots(), ledger=self.fix_ledger,
                                                         gate=gate, now=lambda: self.now))
        self.client = TestClient(api.app, headers=AUTH)

    def fix_plan(self, finding: dict, choices: dict | None = None) -> dict:
        """POST /revenue-recovery/fix-plans: the decision plan, or with ``choices`` the change plan."""
        body = {"client_id": CLIENT, "finding_id": finding["finding_id"], **({"choices": choices} if choices else {})}
        r = self.client.post("/revenue-recovery/fix-plans", json=body)
        assert r.status_code == 201, r.text
        return r.json()

    def approve(self, plan: dict) -> dict:
        """POST /revenue-recovery/fix-plans/approve with the approval token."""
        r = self.client.post("/revenue-recovery/fix-plans/approve",
                             json={"client_id": CLIENT, "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
                                   "approver": "op-andre"}, headers={APPROVAL_HEADER: APPROVAL})
        assert r.status_code == 201, r.text
        return r.json()

    def applied(self, plan: dict, at: datetime) -> dict:
        """POST /revenue-recovery/fix-plans/applied: a person says they made every change; answers recheck_fix."""
        self.now = at
        r = self.client.post("/revenue-recovery/fix-plans/applied",
                             json={"client_id": CLIENT, "plan_id": plan["plan_id"], "plan_sha256": plan["plan_sha256"],
                                   "step_keys": [s["idempotency_key"] for s in plan["steps"]],
                                   "applied_by": "op-0002", "applied_at": at.isoformat()},
                             headers={APPROVAL_HEADER: APPROVAL})
        assert r.status_code == 201, r.text
        return r.json()["recheck_fix"]

    def fix_through_lane_b(self, finding: dict, option: str) -> tuple[dict, dict]:
        """(the approved change plan, its recheck_fix) for ``option``, through Lane B's routes, applied at T_APPLIED."""
        decision = self.fix_plan(finding)
        assert decision["state"] == "draft"
        options = {o["option_id"]: o for o in decision["plan"]["steps"][0]["options"]}
        assert options[option]["automatable"], options[option]
        chosen = self.fix_plan(finding, {"s1": option})
        assert chosen["state"] == "ready", chosen
        plan = chosen["plan"]
        self.approve(plan)
        return plan, self.applied(plan, T_APPLIED)

    def read(self, store_dir: Path, at: datetime, menus_cut: bool = False) -> dict:
        """POST /stores/sync then /stores/snapshot for the store in ``store_dir`` as it is at ``at``. ``menus_cut``:
        the store also answers a menu item whose id is not a MenuItem gid (the connector's read is then cut short)."""
        store = load_store(store_dir)
        self.shopify.shops[SHOP] = admin_orders(store)
        self.shopify.catalogs[SHOP] = admin_catalog(store)
        if menus_cut:
            self.shopify.catalogs[SHOP]["menus"][0]["items"].append(
                {"id": "gid://shopify/Product/9999999", "title": "FAKE odd item", "type": "FRONTPAGE",
                 "resourceId": None, "items": []})
        self.now = at
        r = self.client.post("/stores/sync", json={"client_id": CLIENT})
        assert r.status_code == 200, r.text
        r = self.client.post("/stores/snapshot", json={"client_id": CLIENT})
        assert r.status_code == 200, r.text
        return r.json()

    def scan(self, snap: dict) -> dict:
        """The detection calls of orchestrator-go RunFullScan on this snapshot, through the real routes, in its order:
        the order agents, the other agents on empty batches, broken-store-flows when the snapshot carries a catalog,
        then correlation. Returns a scan result in RunFullScan's response shape (what rr_report reads)."""
        findings, agents_run = [], []
        for path in ORDER_AGENTS:
            r = self.client.post(path, json={"client_id": CLIENT, "orders": snap["orders"]})
            assert r.status_code == 200, r.text
            findings += r.json()["findings"]
        for path, field in EMPTY_AGENTS.items():
            body = {"client_id": CLIENT, field: []}
            if field == "subscriptions":
                body["as_of"] = self.now.isoformat()
            r = self.client.post(path, json=body)
            assert r.status_code == 200 and r.json()["findings"] == [], r.text
        if snap.get("catalog") is not None:
            r = self.client.post("/agents/broken-store-flows/detect",
                                 json={"client_id": CLIENT, "catalog": snap["catalog"]})
            assert r.status_code == 200, r.text
            findings += r.json()["findings"]
            agents_run.append(bsf.AGENT_ID)
        overlaps = {}
        if findings:
            r = self.client.post("/correlation/overlaps", json={"findings": findings})
            assert r.status_code == 200, r.text
            overlaps = r.json()
        return {"scan_id": "1" * 32, "client_id": CLIENT, "tenant_defaulted": False,
                "data_source": f"shopify:{snap['snapshot_id']}", "as_of": self.now.isoformat(), "findings": findings,
                "overlapping_claims": overlaps, "agents_run": agents_run, "non_live_data_source": False,
                "ledger_events_created": len(findings) + 2, "ledger_events_already_present": 0,
                "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
                "store_coverage": snap["coverage"]}

    def recheck(self, finding: dict, fix: dict, snap: dict, expect: int = 200) -> dict:
        """POST /revenue-recovery/recheck with the later snapshot exactly as /stores/snapshot gave it."""
        body = {"client_id": CLIENT, "finding": finding, "fix": fix,
                "snapshot": {"snapshot_id": snap["snapshot_id"], "taken_at": snap["coverage"]["taken_at"],
                             "client_id": snap["client_id"], "orders": snap["orders"],
                             "catalog": snap.get("catalog")}}
        r = self.client.post("/revenue-recovery/recheck", json=body)
        assert r.status_code == expect, r.text
        return r.json()


@pytest.fixture()
def rig(tmp_path, monkeypatch) -> StoreRig:
    return StoreRig(tmp_path, monkeypatch)


def bsf_findings(scan: dict) -> list[dict]:
    return [f for f in scan["findings"] if f["agent_id"] == bsf.AGENT_ID]


def finding_for(scan: dict, leak: dict) -> dict:
    """The scan's finding for a planted leak the detector reports (graded: exactly one)."""
    ids = {entity_id(e)[1] for e in leak["entities"]}
    (found,) = [f for f in bsf_findings(scan) if f["entity_id"] in ids]
    return found


# ---------------------------------------------------------------------------------------- hand-applied record
def human_applied_fix(finding: dict, *, fix_id: str, steps: list[str]) -> dict:
    """A dry-run fix record a person applied by hand in the store's admin (ADR 0020: ZBM never writes to a store),
    for findings whose fix Lane B leaves to a person's decision (no automatable option: set a price, repoint or
    remove a link to a deleted product, restock). Same shape as Lane B's ``recheck_fix`` (Lane C's FixRecord); the
    automatable cases go through Lane B's routes instead (``StoreRig.fix_through_lane_b``)."""
    return {"fix_id": fix_id, "finding_id": finding["finding_id"], "mode": "dry_run", "plan_steps": steps,
            "applied_by_human": True, "applied_by": "op-0001",
            "applied_at": T_APPLIED.isoformat().replace("+00:00", "Z")}


ZERO_PRICE_STEPS = ["In the store admin, open the product's variant priced 0.00 and set its price back to the price "
                    "it sold at before.", "Save; confirm the storefront shows the price."]


# ---------------------------------------------------------------------------------------- 1. scan == manifest
def test_scan_of_generated_store_matches_the_manifest_exactly(stores, rig, tmp_path):
    snap = rig.read(stores["planted"], T_SCAN)
    assert snap["catalog"] is not None
    assert snap["coverage"]["agents"][bsf.AGENT_ID]["covered"] is True
    scan = rig.scan(snap)
    manifest = manifest_of(stores["planted"])

    result = grade(manifest, scan["findings"])
    assert result.exact, result.as_dict()
    detectable = [l["leak_id"] for l in manifest["leaks"] if l["subtype"] not in EXPECTED_MISSES]
    assert result.found == detectable and len(detectable) == 6
    assert {m["subtype"] for m in result.expected_misses} == set(EXPECTED_MISSES)
    assert all(m["reason"] for m in result.expected_misses)
    assert len(bsf_findings(scan)) == 6                     # nothing else: no control, no clean product
    control_ids = {entity_id(e)[1] for c in manifest["controls"] for e in c["entities"]}
    assert not control_ids & {f["entity_id"] for f in scan["findings"]}

    # the grader's own CLI says the same thing (exit 0 = exact)
    (tmp_path / "scan.json").write_text(json.dumps(scan))
    done = cli("devtools/sandbox_store.py", "grade", "--store", str(stores["planted"]),
               "--findings", str(tmp_path / "scan.json"))
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout)["found"] == detectable

    rep = rr_report.build_report(scan)
    agent = next(a for a in rep["agents"] if a["agent_id"] == bsf.AGENT_ID)
    assert agent["covered"] and agent["findings"] == 6 and agent["findings_without_figure"] == 6


def test_grader_fails_when_a_planted_leak_is_missing_or_a_control_is_flagged(stores, rig):
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    manifest = manifest_of(stores["planted"])
    first = bsf_findings(scan)[0]
    dropped = grade(manifest, [f for f in scan["findings"] if f is not first])
    assert not dropped.exact and len(dropped.missed) == 1
    control = manifest["controls"][0]
    fake = {**first, "entity_id": entity_id(control["entities"][0])[1]}
    flagged = grade(manifest, scan["findings"] + [fake])
    assert not flagged.exact and flagged.controls_flagged == [control["control_id"]]


# ---------------------------------------------------------------------------------------- 2. fix -> re-check
def test_fixed_end_to_end_and_report_shows_it(stores, rig, tmp_path):
    leak = leak_of(stores["planted"], "only_variant_zero_price")
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    assert finding["methodology_id"] == bsf.M_ZERO_PRICE
    fix = human_applied_fix(finding, fix_id="fix-zero-price-1", steps=ZERO_PRICE_STEPS)

    later = rig.read(stores[leak["leak_id"]], T_RECHECK)       # the store after the person repaired that leak
    out = rig.recheck(finding, fix, later)
    assert (out["status"], out["reason"]) == ("fixed", "leak_absent_catalog_read_whole")
    assert out["redetection"]["method"] == "broken-store-flows-v1 on the snapshot catalog"
    assert out["recovered"]["UNKNOWN"]["classes"] == ["OBSERVED", "ESTIMATED", "MODELED"]
    assert all(out["recovered"][c]["figure"] is None for c in ("OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN"))
    assert "total" not in json.dumps(out["recovered"]).lower()
    assert [e["event_type"] for e in rig.recheck_ledger.events] == ["rr_recheck_recorded"]
    # the later scan no longer reports that leak, and still reports every other one
    later_scan = rig.scan(later)
    assert finding["finding_id"] not in {f["finding_id"] for f in later_scan["findings"]}
    assert grade(manifest_of(stores[leak["leak_id"]]), later_scan["findings"]).exact

    # the client report CLI renders the re-check from the files an operator would hold
    (tmp_path / "scan.json").write_text(json.dumps(later_scan))
    (tmp_path / "rechecks.json").write_text(json.dumps([out]))
    done = cli("devtools/rr_report.py", str(tmp_path / "scan.json"), "--md", str(tmp_path / "report.md"),
               "--json", str(tmp_path / "report.json"), "--rechecks", str(tmp_path / "rechecks.json"))
    assert done.returncode == 0, done.stderr
    md = (tmp_path / "report.md").read_text()
    assert "## Re-checks after fixes" in md
    assert f"### Re-check — Broken store flows finding `{finding['finding_id']}`" in md
    assert "**fixed — the leak was not found again on the later snapshot** (`leak\\_absent\\_catalog\\_read\\_whole`)" \
        in md
    for cls in ("OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN"):
        assert f"| {cls} | no figure |" in md
    rows = json.loads((tmp_path / "report.json").read_text())["rechecks"]
    assert [r["status"] for r in rows] == ["fixed"]
    assert [e["evidence_class"] for e in rows[0]["recovered"]] == ["OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN"]


def test_not_fixed_when_the_later_store_still_has_the_leak(stores, rig):
    leak = leak_of(stores["planted"], "only_variant_zero_price")
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    fix = human_applied_fix(finding, fix_id="fix-zero-price-2", steps=ZERO_PRICE_STEPS)
    later = rig.read(stores["planted"], T_RECHECK)             # the person recorded the fix; the store did not change
    out = rig.recheck(finding, fix, later)
    assert (out["status"], out["reason"]) == ("not_fixed", "leak_present_after_fix")
    assert out["redetection"]["evidence"] == [f"catalog:{later['snapshot_id']}:{finding['entity_id']}"]
    rep = rr_report.render_markdown(rr_report.build_report(rig.scan(later), [out]))
    assert "**not fixed — the leak is still there on the later snapshot**" in rep


def test_recurred_when_the_leak_comes_back_after_a_fixed_recheck(stores, rig):
    leak = leak_of(stores["planted"], "only_variant_zero_price")
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    fix = human_applied_fix(finding, fix_id="fix-zero-price-3", steps=ZERO_PRICE_STEPS)
    repaired = rig.read(stores[leak["leak_id"]], T_RECHECK)
    assert rig.recheck(finding, fix, repaired)["status"] == "fixed"
    broken_again = rig.read(stores["planted"], T_LATER)       # someone set the price back to 0.00
    out = rig.recheck(finding, fix, broken_again)
    assert (out["status"], out["reason"]) == ("recurred", "leak_back_after_fixed_recheck")
    assert out["recurred_after_snapshot_id"] == repaired["snapshot_id"]
    md = rr_report.render_markdown(rr_report.build_report(rig.scan(broken_again), [out]))
    assert "**recurred — the leak came back after an earlier re-check found it fixed**" in md
    assert f"snapshot `{repaired['snapshot_id']}`" in md


@pytest.mark.parametrize("subtype", ["single_variant_sold_out", "all_variants_sold_out", "only_variant_zero_price",
                                     "one_of_many_variants_zero_price", "menu_item_to_deleted_product",
                                     "menu_item_to_draft_product"])
def test_every_detectable_leak_reads_fixed_after_its_repair_and_not_fixed_without(stores, rig, subtype):
    leak = leak_of(stores["planted"], subtype)
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    fix = human_applied_fix(finding, fix_id=f"fix-{leak['leak_id'].lower()}", steps=["Repair it in the admin."])
    assert rig.recheck(finding, fix, rig.read(stores[leak["leak_id"]], T_RECHECK))["status"] == "fixed"
    other = human_applied_fix(finding, fix_id=f"fix-{leak['leak_id'].lower()}-b", steps=["Repair it in the admin."])
    assert rig.recheck(finding, other, rig.read(stores["planted"], T_LATER))["status"] == "not_fixed"


def test_repairing_a_leak_the_detector_cannot_see_changes_no_finding(stores, rig):
    for subtype in EXPECTED_MISSES:
        leak = leak_of(stores["planted"], subtype)
        scan = rig.scan(rig.read(stores[leak["leak_id"]], T_SCAN))
        assert grade(manifest_of(stores[leak["leak_id"]]), scan["findings"]).exact
        assert len(bsf_findings(scan)) == 6


# ---------------------------------------------------------------------------------------- fail closed
def test_snapshot_without_catalog_is_inconclusive_never_fixed(stores, rig):
    leak = leak_of(stores["planted"], "only_variant_zero_price")
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    later = {**rig.read(stores[leak["leak_id"]], T_RECHECK), "catalog": None}
    out = rig.recheck(finding, human_applied_fix(finding, fix_id="fix-nocat", steps=ZERO_PRICE_STEPS), later)
    assert (out["status"], out["reason"]) == ("inconclusive", "no_catalog_in_snapshot")


def test_catalog_cut_short_is_inconclusive_never_fixed(stores, rig):
    leak = leak_of(stores["planted"], "menu_item_to_draft_product")
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    # A real cut-short read by the connector (AEGIS fix 1: a hand-edited catalog is no longer accepted): the store
    # answers one menu item whose id is not a MenuItem gid, so the connector drops it and marks menus incomplete.
    later = rig.read(stores[leak["leak_id"]], T_RECHECK, menus_cut=True)
    assert later["catalog"]["menus_complete"] is False
    out = rig.recheck(finding, human_applied_fix(finding, fix_id="fix-short", steps=["Publish it."]), later)
    assert (out["status"], out["reason"]) == ("inconclusive", "catalog_incomplete")


# ---------------------------------------------------------------------------------------- 3. through Lane B
LANE_B_CASES = [("menu_item_to_draft_product", "set_status_active"),
                ("single_variant_sold_out", "allow_backorder"),
                ("single_variant_sold_out", "unpublish_product"),
                ("all_variants_sold_out", "allow_backorder")]


@pytest.mark.parametrize("subtype,option", LANE_B_CASES)
def test_lane_b_plan_approve_apply_then_recheck_fixed(stores, rig, tmp_path, subtype, option):
    leak = leak_of(stores["planted"], subtype)
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    plan, fix = rig.fix_through_lane_b(finding, option)
    assert fix["fix_id"] == plan["plan_id"] and fix["finding_id"] == finding["finding_id"]
    assert fix["mode"] == "dry_run" and fix["applied_by_human"] is True
    assert {e["event_type"] for e in rig.fix_ledger.events} >= {"rr_fix_plan_created", "rr_fix_plan_approved",
                                                                "rr_fix_plan_applied_by_human"}
    after = write_store(apply_by_hand(load_store(stores["planted"]), plan), tmp_path / "after")
    later = rig.read(after, T_RECHECK)
    out = rig.recheck(finding, fix, later)
    assert (out["status"], out["reason"]) == ("fixed", "leak_absent_catalog_read_whole"), out
    later_scan = rig.scan(later)
    assert finding["finding_id"] not in {f["finding_id"] for f in later_scan["findings"]}
    md = rr_report.render_markdown(rr_report.build_report(later_scan, [out]))
    assert f"Fix `{plan['plan_id']}`" in md and "**fixed — the leak was not found again" in md


def test_lane_b_fix_recorded_but_not_made_is_not_fixed_and_comes_back_as_recurred(stores, rig, tmp_path):
    leak = leak_of(stores["planted"], "menu_item_to_draft_product")
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    plan, fix = rig.fix_through_lane_b(finding, "set_status_active")
    after = write_store(apply_by_hand(load_store(stores["planted"]), plan), tmp_path / "after")
    fixed = rig.recheck(finding, fix, rig.read(after, T_RECHECK))
    assert fixed["status"] == "fixed"
    back = rig.recheck(finding, fix, rig.read(stores["planted"], T_LATER))    # someone set it back to DRAFT
    assert (back["status"], back["recurred_after_snapshot_id"]) == ("recurred", fixed["snapshot_id"])


def test_lane_b_applied_but_store_unchanged_is_not_fixed(stores, rig):
    leak = leak_of(stores["planted"], "all_variants_sold_out")
    scan = rig.scan(rig.read(stores["planted"], T_SCAN))
    finding = finding_for(scan, leak)
    _plan, fix = rig.fix_through_lane_b(finding, "allow_backorder")
    out = rig.recheck(finding, fix, rig.read(stores["planted"], T_RECHECK))
    assert (out["status"], out["reason"]) == ("not_fixed", "leak_present_after_fix")


@pytest.mark.parametrize("subtype", ["only_variant_zero_price", "one_of_many_variants_zero_price",
                                     "menu_item_to_deleted_product"])
def test_lane_b_offers_no_automatable_option_for_person_decisions(stores, rig, subtype):
    leak = leak_of(stores["planted"], subtype)
    finding = finding_for(rig.scan(rig.read(stores["planted"], T_SCAN)), leak)
    decision = rig.fix_plan(finding)
    assert not any(o["automatable"] for o in decision["plan"]["steps"][0]["options"])


def test_a_snapshot_must_be_bound_to_the_client_whose_fix_it_proves(stores, rig):
    """LH-T1: another tenant's snapshot, or a catalog snapshot that names no client, is refused (422), never fixed."""
    leak = leak_of(stores["planted"], "only_variant_zero_price")
    finding = finding_for(rig.scan(rig.read(stores["planted"], T_SCAN)), leak)
    fix = human_applied_fix(finding, fix_id="fix-bound", steps=ZERO_PRICE_STEPS)
    later = rig.read(stores[leak["leak_id"]], T_RECHECK)
    r = rig.recheck(finding, fix, {**later, "client_id": "fake-client-505050"}, expect=422)
    assert "another client" in json.dumps(r)
    body = {"client_id": CLIENT, "finding": finding, "fix": fix,
            "snapshot": {"snapshot_id": later["snapshot_id"], "taken_at": later["coverage"]["taken_at"],
                         "orders": later["orders"], "catalog": later["catalog"]}}
    r = rig.client.post("/revenue-recovery/recheck", json=body)
    assert r.status_code == 422 and "must name its client" in r.text
    assert rig.recheck_ledger.events == []
