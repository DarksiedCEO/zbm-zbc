"""The first client audit's scope (rr_report.first_report): stacked discounts and broken store flows with what they
found, failed payments as a count, nothing else. The scan here goes through the real store path: fake Shopify ->
POST /stores/sync -> /stores/snapshot -> the detect routes -> the report. Fake data only."""

from __future__ import annotations

import copy
import json
import random
import re
from datetime import datetime, timedelta, timezone

import pytest

import rr_report
from conftest import TEST_SERVICE_TOKEN
import api
from fastapi.testclient import TestClient
from _store_fakes import (AllowCompliance, Clock, FakeShopify, MemoryLedger, TOKEN, code_app, conn, order,
                          write_connections, write_secret)
from store_connector.service import StoreService

NOW = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
MONEY = re.compile(r"\$\s?\d|\d\.\d\d\b")
STACK, FLOWS, FAILED = rr_report.FIRST_REPORT_AGENTS


def _nodes() -> list:
    out = [order(n, created=NOW - timedelta(days=4 + n % 20),
                 codes=[code_app("SAVE10", pct=10.0), code_app("VIP5", amount="5.00")] if n % 3 == 0 else None)
           for n in range(1, 25)]
    out += [order(n, created=NOW - timedelta(days=5), status="AUTHORIZED",
                  lines=[{"sku": f"X{n}", "quantity": 1,
                          "originalUnitPriceSet": {"shopMoney": {"amount": "777.77", "currencyCode": "USD"}}}])
            for n in range(100, 103)]
    return out


@pytest.fixture()
def scan(tmp_path, monkeypatch) -> dict:
    svc = StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", write_secret(
        tmp_path, "t.token", TOKEN))]), ledger=MemoryLedger(),
        transport=FakeShopify(orders=_nodes()).transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
        now=lambda: NOW, compliance=AllowCompliance(), payment_checks_enabled=True)
    monkeypatch.setattr(api, "STORE", svc)
    c = TestClient(api.app, headers=AUTH)
    assert c.post("/stores/sync", json={"client_id": "acme"}).status_code == 200
    snap = c.post("/stores/snapshot", json={"client_id": "acme"}).json()
    found = c.post("/agents/discount-misuse/detect",
                   json={"client_id": "acme", "orders": snap["orders"]}).json()["findings"]
    found += c.post("/agents/failed-payments/detect", json={
        "client_id": "acme", "as_of": snap["coverage"]["taken_at"], "payments": snap["payments"]}).json()["findings"]
    return {"scan_id": "1" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": found, "overlapping_claims": {}, "agents_run": [STACK, FAILED],
            "non_live_data_source": False, "ledger_events_created": 3, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}


@pytest.fixture()
def audited(scan) -> dict:
    """The same scan as an audit's is: each check closed its accounts (docs/rr/contracts/check-account.md)."""
    c = TestClient(api.app, headers=AUTH)
    snap = c.post("/stores/snapshot", json={"client_id": "acme"}).json()
    given = [("discount-misuse", STACK, {"orders": snap["orders"]}), ("failed-payments", FAILED, {
        "as_of": snap["coverage"]["taken_at"], "payments": snap["payments"]})]
    told = [c.post(f"/agents/{path}/detect",
                   json={"client_id": "acme", **body, "accounts": snap["accounts"][check]}).json()
            for path, check, body in given]
    return {**scan, "findings": [f for t in told for f in t["findings"]],
            "accounts": [a for t in told for a in t["accounts"]]}


def test_failed_payments_are_counted_and_carry_no_dollar_figure_anywhere(scan):
    # A scan kept from before Dec 24 2026, when the check still gave the uncaptured amount.
    for f in scan["findings"]:
        if f["agent_id"] == FAILED:
            f.update(evidence_class="OBSERVED", cause_description=f["cause_description"] + " Amount: $777.77.",
                     recoverable_value={"amount_usd": "777.77", "classification": "observed", "confidence": "medium"})
    full = rr_report.build_report(scan)
    assert any(r["agent_id"] == FAILED and r["amount_usd"] == "777.77" for r in full["findings"])
    rep = rr_report.first_report(scan)
    rows = [r for r in rep["findings"] if r["agent_id"] == FAILED]
    assert len(rows) == 3 and all(r["amount_usd"] is None and not r["quotable"] for r in rows)
    agent = next(a for a in rep["agents"] if a["agent_id"] == FAILED)
    assert agent["covered"] and agent["findings"] == agent["findings_without_figure"] == 3
    assert not MONEY.search(json.dumps([rows, agent]))
    for text in (json.dumps(rep), rr_report.render_markdown(rep)):
        assert "777.77" not in text and "2,333" not in text


def test_stacked_discounts_keep_their_findings_and_figures(scan):
    full, rep = rr_report.build_report(scan), rr_report.first_report(scan)
    want = [r for r in full["findings"] if r["agent_id"] == STACK]
    assert want and [r for r in rep["findings"] if r["agent_id"] == STACK] == want
    assert next(a for a in rep["agents"] if a["agent_id"] == STACK) == next(
        a for a in full["agents"] if a["agent_id"] == STACK)
    assert full["projections"] and rep["projections"] == []


def _other(scan: dict, agent: str, entity: str, amount: str = "55.55") -> dict:
    """A finding of a check outside the first set, copied from a real one."""
    f = copy.deepcopy(next(f for f in scan["findings"] if f["agent_id"] == STACK))
    f.update(agent_id=agent, entity_id=entity, finding_id="rrf1-" + "9" * 40, cause_description=f"${amount} planted")
    f["recoverable_value"]["amount_usd"] = amount
    return f


def test_a_check_outside_the_set_shows_nothing_and_says_so(scan):
    scan["findings"].append(_other(scan, "refund-anomalies-v1", "shopify-order-1"))
    scan["agents_run"].append("refund-anomalies-v1")
    scan["store_coverage"]["agents"]["refund-anomalies-v1"] = {"covered": True, "why": "refunds read"}
    scan["store_coverage"]["refunds"] = {"orders_checked": 7}
    rep = rr_report.first_report(scan)
    entry = next(a for a in rep["agents"] if a["agent_id"] == "refund-anomalies-v1")
    assert (entry["covered"], entry["findings"], entry["why"]) == (False, 0, rr_report.NOT_IN_FIRST_REPORT_WHY)
    assert "refund_counts" not in rep and "55.55" not in json.dumps(rep) + rr_report.render_markdown(rep)


def test_an_order_shared_only_with_a_hidden_check_is_not_called_shared(scan):
    stacked = next(f for f in scan["findings"] if f["agent_id"] == STACK)["entity_id"]
    scan["findings"].append(_other(scan, "refund-anomalies-v1", stacked))
    scan["agents_run"].append("refund-anomalies-v1")
    scan["store_coverage"]["agents"]["refund-anomalies-v1"] = {"covered": True, "why": "refunds read"}
    scan["overlapping_claims"] = {f"acme|order|{stacked}": []}
    assert stacked in rr_report.build_report(scan)["overlapping_entities"]
    rep = rr_report.first_report(scan)
    assert rep["overlapping_entities"] == [] and not any(r["also_claimed_by_another_agent"] for r in rep["findings"])


def test_an_order_two_shown_checks_claim_is_marked(scan):
    failed = next(f for f in scan["findings"] if f["agent_id"] == FAILED)["entity_id"]
    scan["findings"].append(_other(scan, STACK, failed))
    rep = rr_report.first_report(scan)
    assert rep["overlapping_entities"] == [failed]
    assert sum(r["also_claimed_by_another_agent"] for r in rep["findings"]) == 2


def test_what_build_report_refuses_is_refused_here_too(scan):
    for change in ({"non_live_data_source": True}, {"ledger_verify": {"valid": False}}, {"agents_run": None}):
        with pytest.raises(rr_report.ReportInputError):
            rr_report.first_report({**scan, **change})


def test_the_scan_is_not_changed_and_the_same_scan_gives_the_same_report(scan):
    before = json.dumps(scan)
    assert json.dumps(rr_report.first_report(scan)) == json.dumps(rr_report.first_report(scan))
    assert json.dumps(scan) == before


@pytest.mark.parametrize("seed", range(20))
def test_the_figures_shown_are_exactly_the_shown_rows(seed, scan):
    """No figure without its rows: random mixes of findings, every class total equals the sum of its own rows."""
    rnd = random.Random(seed)
    scan["findings"] = rnd.sample(scan["findings"], rnd.randint(0, len(scan["findings"])))
    rep = rr_report.first_report(scan)
    for a in rep["agents"]:
        rows = [r for r in rep["findings"] if r["agent_id"] == a["agent_id"]]
        total = sum(round(float(r["amount_usd"]) * 100) for r in rows if r["evidence_class"] == "ESTIMATED")
        assert a["findings"] == len(rows)
        assert round(float(a["estimated_usd_in_window"] or 0) * 100) == total
    assert sum(rep["evidence_counts"].values()) == len(rep["findings"])


def test_the_command_writes_the_first_report(audited, tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    src, md, out = tmp_path / "scan.json", tmp_path / "r.md", tmp_path / "r.json"
    src.write_text(json.dumps(audited))
    tool = Path(__file__).resolve().parents[1] / "devtools" / "rr_report.py"
    r = subprocess.run([sys.executable, str(tool), str(src), "--md", str(md), "--json", str(out), "--first"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(out.read_text()) == rr_report.first_report(audited) and "777.77" not in md.read_text()


def _command(tmp_path, scan: dict, *more: str):
    import subprocess
    import sys
    from pathlib import Path
    src, md = tmp_path / "scan.json", tmp_path / "draft.md"
    md.unlink(missing_ok=True)
    src.write_text(json.dumps(scan))
    tool = Path(__file__).resolve().parents[1] / "devtools" / "rr_report.py"
    r = subprocess.run([sys.executable, str(tool), str(src), "--md", str(md), *more], capture_output=True, text=True,
                       timeout=120)
    return r, md.read_text(encoding="utf-8") if md.exists() else None


@pytest.mark.parametrize("more", [(), ("--first",)])
def test_the_markdown_file_says_first_that_it_is_not_for_a_client(more, audited, tmp_path):
    r, text = _command(tmp_path, audited, *more)
    assert r.returncode == 0, r.stderr
    first, blank, rest = text.split("\n", 2)
    assert first == "Internal draft. Do not send to a client: the client's report is the page." and not blank
    report = rr_report.first_report(audited) if more else rr_report.build_report(audited)
    assert rest == rr_report.render_markdown(report)                       # the report's own words are untouched


def test_the_command_writes_no_audit_without_its_accounts(audited, tmp_path):
    bare = {k: v for k, v in audited.items() if k != "accounts"}
    wrong = {**audited, "accounts": audited["accounts"][:-1]}
    for given, more in ((bare, ("--first",)), ({**audited, "accounts": []}, ("--first",)), (wrong, ("--first",)),
                        (wrong, ())):
        r, text = _command(tmp_path, given, *more)
        assert r.returncode == 2 and r.stderr.startswith("refused: ") and text is None, (more, r.stderr)
