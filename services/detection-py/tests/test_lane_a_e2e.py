"""Lane A tester (eng-leak-2): broken store flows, end to end from the real HTTP app.

Path under test (brief): api.app -> POST /stores/sync (fake Shopify serving catalog fixtures) -> POST
/stores/snapshot -> the broken-store-flows detect route -> rr_report.build_report / render_markdown.
Expectations come from the brief's spec, not from the builder's code.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
import test_lane_a_support as S


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _planted(tmp_path, monkeypatch, client):
    S.install(tmp_path, monkeypatch, S.CatalogShopify(S.planted_catalog(), scopes=S.CATALOG_SCOPES))
    return S.run_pipeline(client)


_LA01 = pytest.mark.xfail(strict=True, reason="LA-01: rules doc BSF-1 does not check collection publication")


@pytest.mark.parametrize("leak", [pytest.param(k, marks=_LA01) if k == "menu_link_to_unpublished_collection" else k
                                  for k in S.PLANTED])
def test_each_planted_leak_is_found_with_evidence(tmp_path, monkeypatch, client, leak):
    _snap, findings, _rep, _md = _planted(tmp_path, monkeypatch, client)
    hits = S.findings_mentioning(findings, S.PLANTED[leak])
    assert hits, f"planted leak {leak} not found; findings: {json.dumps(findings)[:2000]}"


def test_findings_carry_their_evidence(tmp_path, monkeypatch, client):
    _snap, findings, _rep, _md = _planted(tmp_path, monkeypatch, client)
    assert findings
    for f in findings:
        assert f["agent_id"] == S.AGENT_ID
        assert f["client_id"] == S.CLIENT
        assert f["cause_description"].strip() and f["methodology"].strip() and f["methodology_id"]
        assert f["evidence_class"] in {"OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN"}
        assert (f["recoverable_value"] is None) == (f["evidence_class"] == "UNKNOWN")


def test_missing_price_is_a_loud_refusal(tmp_path, monkeypatch, client):
    """Brief: a sellable variant with a missing price is a leak. Rules doc: it cannot occur and the connector refuses
    it (LA-02). Either way it must never come out as 'covered, zero findings'."""
    cat = S.clean_catalog()
    cat["products"].append(S.product(S.MISSING_PRICE_PRODUCT, [S.variant(S.MISSING_PRICE_VARIANT, price=None)]))
    S.install(tmp_path, monkeypatch, S.CatalogShopify(cat, scopes=S.CATALOG_SCOPES))
    r = client.post("/stores/sync", json={"client_id": S.CLIENT}, headers=S.AUTH)
    if r.status_code == 200:
        snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH).json()
        assert S.findings_mentioning(S.detect(client, snap), {S.MISSING_PRICE_VARIANT, S.MISSING_PRICE_PRODUCT})
    else:
        assert r.status_code == 502 and r.json()["detail"]["reason"] == "STORE_RESPONSE_INVALID", r.text
        snap = client.post("/stores/snapshot", json={"client_id": S.CLIENT}, headers=S.AUTH)
        assert snap.status_code == 409, snap.text


def test_clean_entities_are_never_flagged(tmp_path, monkeypatch, client):
    _snap, findings, _rep, _md = _planted(tmp_path, monkeypatch, client)
    flagged = {f["entity_id"] for f in findings}
    for i in S.CLEAN_IDS | {S.DRAFT_PRODUCT}:
        assert not any(str(i) in e for e in flagged), (i, flagged)


def test_one_finding_per_leak_no_duplicates(tmp_path, monkeypatch, client):
    _snap, findings, _rep, _md = _planted(tmp_path, monkeypatch, client)
    ids = [f["finding_id"] for f in findings]
    assert len(ids) == len(set(ids))
    keys = [(f["entity_id"], f["cause_description"]) for f in findings]
    assert len(keys) == len(set(keys))
    assert len(findings) <= 2 * len(S.PLANTED), "far more findings than planted leaks"


def test_clean_store_gives_zero_findings_and_a_report_that_says_so(tmp_path, monkeypatch, client):
    S.install(tmp_path, monkeypatch, S.CatalogShopify(S.clean_catalog(), scopes=S.CATALOG_SCOPES))
    _snap, findings, rep, md = S.run_pipeline(client)
    assert findings == []
    a = next(x for x in rep["agents"] if x["agent_id"] == S.AGENT_ID)
    assert a["covered"] is True and a["findings"] == 0
    assert rep["findings"] == [] and "No findings in the covered checks" in md


def test_report_shape_and_evidence_classes_kept_apart(tmp_path, monkeypatch, client):
    _snap, findings, rep, md = _planted(tmp_path, monkeypatch, client)
    for key in ("report_version", "client_id", "shop", "snapshot_id", "agents", "findings", "projections",
                "evidence_counts", "ledger"):
        assert key in rep, key
    assert rep["client_id"] == S.CLIENT and rep["shop"] == S.SHOP
    assert sum(rep["evidence_counts"].values()) == len(findings)
    a = next(x for x in rep["agents"] if x["agent_id"] == S.AGENT_ID)
    assert a["covered"] is True and a["findings"] == len(findings)
    assert a["title"] != S.AGENT_ID, "the detector has no human title in rr_report.AGENT_TITLES"
    # per-class columns are each the sum of that class only
    for cls, col in (("OBSERVED", "observed_usd_in_window"), ("ESTIMATED", "estimated_usd_in_window"),
                     ("MODELED", "modeled_usd_in_window")):
        amounts = [Decimal(r["amount_usd"]) for r in rep["findings"]
                   if r["agent_id"] == S.AGENT_ID and r["evidence_class"] == cls]
        assert a[col] == (str(sum(amounts, Decimal(0)).quantize(Decimal("0.01"))) if amounts else None)
    # never a figure summed across classes, anywhere in the report
    per_class = [Decimal(a[c]) for c in ("observed_usd_in_window", "estimated_usd_in_window",
                                         "modeled_usd_in_window") if a[c]]
    if len(per_class) > 1:
        total = str(sum(per_class, Decimal(0)).quantize(Decimal("0.01")))
        assert total not in json.dumps(rep) and f"${Decimal(total):,.2f}" not in md
    for r in rep["findings"]:
        assert r["quotable"] == (r["evidence_class"] == "OBSERVED" and r["amount_usd"] is not None)
    for p in rep["projections"]:
        assert p["evidence_class"] == "ESTIMATED" and p["base_evidence_class"] in {"OBSERVED", "ESTIMATED",
                                                                                    "MODELED"}
    S.assert_no_float_money(rep)
    S.assert_no_float_money(findings)
    assert "grand total" not in md.lower().replace("no grand total", "")


def test_report_rows_render_the_detector(tmp_path, monkeypatch, client):
    _snap, findings, rep, md = _planted(tmp_path, monkeypatch, client)
    title = rr_report.AGENT_TITLES.get(S.AGENT_ID) or getattr(rr_report, "CATALOG_AGENT_TITLES", {}).get(S.AGENT_ID)
    assert title, "detector has no client-facing title in rr_report"
    row = next((x for x in md.splitlines() if x.startswith(f"| {title} |")), None)
    assert row is not None and " | yes | " in row, row
    assert md.count("### ") >= len(findings)


def test_snapshot_coverage_marks_the_detector_covered_and_names_the_catalog_read(tmp_path, monkeypatch, client):
    S.install(tmp_path, monkeypatch, S.CatalogShopify(S.planted_catalog(), scopes=S.CATALOG_SCOPES))
    snap = S.sync_and_snapshot(client)
    agents = snap["coverage"]["agents"]
    assert agents[S.AGENT_ID]["covered"] is True
    assert snap["coverage"]["customer_data"].startswith("none")


def test_detect_route_needs_auth(client):
    assert client.post(S.DETECT_ROUTE, json={}).status_code == 401


def test_catalog_off_means_detector_not_covered_and_no_findings(tmp_path, monkeypatch, client):
    """Config OFF (the default): the order-only sync still works, the catalog is not read, and the detector is
    reported NOT COVERED rather than as a clean result."""
    fake = S.CatalogShopify(S.planted_catalog(), scopes=("read_orders",))
    S.install(tmp_path, monkeypatch, fake, catalog_enabled=False)
    snap = S.sync_and_snapshot(client)
    cov = snap["coverage"]["agents"].get(S.AGENT_ID)
    assert cov is None or cov["covered"] is False
    sent = json.dumps([b["query"] for b in fake.graphql_bodies])
    assert "variants" not in sent and "menus" not in sent and "collections" not in sent


def test_menu_linked_unlisted_product_with_nothing_buyable_is_flagged(tmp_path, monkeypatch, client):
    """LA-03 (round 1): a navigation link to an UNLISTED product whose variants are all unavailable is a dead end."""
    cat = S.clean_catalog()
    cat["products"].append(S.product(7600100, [S.variant(7600101, available=False)], status="UNLISTED"))
    cat["menus"][0]["items"].append(S.item(7600102, "PRODUCT", S.gid("Product", 7600100)))
    S.install(tmp_path, monkeypatch, S.CatalogShopify(cat, scopes=S.CATALOG_SCOPES))
    _snap, findings, _rep, _md = S.run_pipeline(client)
    assert S.findings_mentioning(findings, {7600100, 7600102}), findings


def test_unlinked_unlisted_product_with_nothing_buyable_is_not_flagged(tmp_path, monkeypatch, client):
    """No link reaches it and it is not browsable: not a flow a shopper can take (rules doc BSF-3)."""
    cat = S.clean_catalog()
    cat["products"].append(S.product(7600200, [S.variant(7600201, available=False)], status="UNLISTED"))
    S.install(tmp_path, monkeypatch, S.CatalogShopify(cat, scopes=S.CATALOG_SCOPES))
    _snap, findings, _rep, _md = S.run_pipeline(client)
    assert findings == []
