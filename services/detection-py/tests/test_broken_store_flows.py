"""Lane A: the broken-store-flows agent (docs/rr/broken-store-flows.md), its detect route, and the path a scan of a
connected store takes: /stores/sync -> /stores/snapshot -> /agents/*/detect -> rr_report. Fakes only.

Fixtures: tests/fixtures/catalog_planted.json (every planted leak listed under "expected") and catalog_clean.json
(zero findings expected). They are hand-built in Shopify's node shapes, not a real store.
"""

from __future__ import annotations

import copy
import json

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (CATALOG_SCOPES, NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn,
                          load_catalog_fixture, order, write_connections, write_secret)
from agents import broken_store_flows as bsf
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService
from zbm_schema import EvidenceClass, compute_finding_id
from zbm_schema.catalog import CatalogMenuItem, CatalogProduct, CatalogVariant, StoreCatalog

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/broken-store-flows/detect"
ORDER_AGENTS = ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                "/agents/abandoned-cart-coverage/detect")
EMPTY_AGENTS = {"/agents/renewal-never-triggered/detect": "subscriptions",
                "/agents/server-side-attribution/detect": "events",
                "/agents/cross-channel-attribution/detect": "touchpoints",
                "/agents/platform-integration/detect": "statuses",
                "/agents/contract-pricing-term-drift/detect": "terms"}


def _expected(name: str) -> set[tuple[str, str]]:
    fx = load_catalog_fixture(name)
    return {(mid, eid) for mid, ids in fx["expected"].items() for eid in ids}


def _store(tmp_path, monkeypatch, name: str, *, enabled: bool = True) -> StoreService:
    fx = load_catalog_fixture(name)
    fake = FakeShopify(orders=[order(1), order(2)], scopes=CATALOG_SCOPES if enabled else ("read_orders",),
                       catalogs={"acme-store": {k: fx[k] for k in ("products", "collections", "menus")}})
    c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN))
    c["catalog_reads"] = True
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), catalog_reads_enabled=enabled)
    monkeypatch.setattr(api, "STORE", svc)
    return svc


@pytest.fixture
def client():
    return TestClient(api.app)


def scan_like_orchestrator(client: TestClient, client_id: str) -> dict:
    """What orchestrator-go RunFullScan does for a connected tenant, through the real routes: the order agents on
    the snapshot's orders, the other agents on empty batches, broken-store-flows on the catalog when the snapshot
    carries one, then correlation. (orchestrator-go's own test of the same wiring: store_catalog_scan_test.go.)"""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings, agents_run = [], []
    for path in ORDER_AGENTS:
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    for path, field in EMPTY_AGENTS.items():
        body = {"client_id": client_id, field: []}
        if field == "subscriptions":
            body["as_of"] = NOW.isoformat()
        assert client.post(path, json=body, headers=AUTH).json()["findings"] == []
    if snap.get("catalog") is not None:
        r = client.post(ROUTE, json={"client_id": client_id, "catalog": snap["catalog"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
        agents_run.append(bsf.AGENT_ID)
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "0" * 32, "client_id": client_id, "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": NOW.isoformat(), "findings": findings,
            "overlapping_claims": overlaps, "agents_run": agents_run, "non_live_data_source": False,
            "ledger_events_created": len(findings) + 2, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"]}


# ---- the real entrypoint path ----------------------------------------------------------------------------------

def test_planted_leaks_are_found_end_to_end_and_reported_with_evidence(client, tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch, "planted")
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = scan_like_orchestrator(client, "acme")
    got = {(f["methodology_id"], f["entity_id"]) for f in scan["findings"] if f["agent_id"] == bsf.AGENT_ID}
    assert got == _expected("planted")
    rep = rr_report.build_report(scan)
    rows = [r for r in rep["findings"] if r["agent_id"] == bsf.AGENT_ID]
    assert len(rows) == 6
    assert all(r["evidence_class"] == "UNKNOWN" and r["amount_usd"] is None and not r["quotable"] for r in rows)
    agent = next(a for a in rep["agents"] if a["agent_id"] == bsf.AGENT_ID)
    assert agent["covered"] and agent["findings"] == 6 and agent["findings_without_figure"] == 6
    assert agent["title"] == "Broken store flows"
    assert not any(p["agent_id"] == bsf.AGENT_ID for p in rep["projections"])
    assert rep["evidence_counts"]["UNKNOWN"] == 6
    md = rr_report.render_markdown(rep)
    assert "### Broken store flows — navigation link `shopify-menu-item-4006`" in md
    assert "### Broken store flows — product `shopify-product-1002`" in md
    assert "### Broken store flows — product variant `shopify-variant-2005`" in md
    assert "| Broken store flows | yes | 6 | — | — | — |" in md
    assert "- Catalog read for the store-flow checks: 8 products, 4 collections, 13 navigation links in 2 menus." \
        in md
    assert "1 products have more variants than were read" in md
    assert "**no dollar figure** · evidence UNKNOWN" in md
    assert "sold out with continue-selling off" in md and "at $0.00" in md


def test_clean_store_gives_zero_findings_end_to_end(client, tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch, "clean")
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = scan_like_orchestrator(client, "acme")
    assert scan["agents_run"] == [bsf.AGENT_ID]
    assert [f for f in scan["findings"] if f["agent_id"] == bsf.AGENT_ID] == []
    rep = rr_report.build_report(scan)
    agent = next(a for a in rep["agents"] if a["agent_id"] == bsf.AGENT_ID)
    assert agent["covered"] and agent["findings"] == 0


def test_with_catalog_reads_off_the_check_does_not_run_and_is_not_listed(client, tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch, "planted", enabled=False)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = scan_like_orchestrator(client, "acme")
    assert scan["agents_run"] == []
    rep = rr_report.build_report(scan)
    assert bsf.AGENT_ID not in {a["agent_id"] for a in rep["agents"]}
    assert "Broken store flows" not in rr_report.render_markdown(rep)


def test_report_refuses_broken_flow_findings_without_a_catalog_coverage_entry(client, tmp_path, monkeypatch):
    _store(tmp_path, monkeypatch, "planted")
    client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    scan = scan_like_orchestrator(client, "acme")
    del scan["store_coverage"]["agents"][bsf.AGENT_ID]
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan)


def test_store_text_in_a_finding_cannot_inject_markdown(client, tmp_path, monkeypatch):
    fx = load_catalog_fixture("planted")
    fx["menus"][0]["items"][2]["title"] = "[click](https://evil.example.com) <script>|x|"
    fake = FakeShopify(orders=[order(1)], scopes=CATALOG_SCOPES,
                       catalogs={"acme-store": {k: fx[k] for k in ("products", "collections", "menus")}})
    c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN))
    c["catalog_reads"] = True
    monkeypatch.setattr(api, "STORE", StoreService(
        connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(), transport=fake.transport,
        monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
        catalog_reads_enabled=True))
    client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    md = rr_report.render_markdown(rr_report.build_report(scan_like_orchestrator(client, "acme")))
    # the existing report escaping applies: HTML escaped, the link-shaped token inside a code span
    assert "\\<script\\>" in md and "<script>" not in md.replace("\\<script\\>", "")
    assert '` "[click](https://evil.example.com) `' in md
    assert md.count("https://evil") == md.count('` "[click](https://evil.example.com) `')


# ---- the route -------------------------------------------------------------------------------------------------

def _route_catalog(name: str) -> dict:
    """The fixture through the real translation, as the snapshot carries it."""
    from store_connector.catalog import translate_catalog
    from store_connector.shopify_client import CatalogRead, ConnectionRead
    from store_connector import shopify_models as m
    fx = load_catalog_fixture(name)
    read = CatalogRead(
        products=ConnectionRead([m.ProductNode.model_validate_json(json.dumps(p)) for p in fx["products"]], None),
        collections=ConnectionRead([m.CollectionNode.model_validate_json(json.dumps(c))
                                    for c in fx["collections"]], None),
        menus=ConnectionRead([m.MenuNode.model_validate_json(json.dumps(x)) for x in fx["menus"]], None))
    return translate_catalog(read)[0].model_dump(mode="json")


def test_route_needs_auth(client):
    assert client.post(ROUTE, json={"client_id": "acme", "catalog": _route_catalog("clean")}).status_code == 401


def test_route_validates_the_catalog(client):
    cat = _route_catalog("planted")
    bad = copy.deepcopy(cat)
    bad["products"].append(copy.deepcopy(bad["products"][0]))
    r = client.post(ROUTE, json={"client_id": "acme", "catalog": bad}, headers=AUTH)
    assert r.status_code == 422
    for mutate in (lambda c: c["products"][0].update(status="LIVE"),
                   lambda c: c["products"][0]["variants"][0].update(price_usd="-1.00"),
                   lambda c: c["menu_items"][0].update(target_id="https://evil.example.com"),
                   lambda c: c.update(extra=True)):
        bad = copy.deepcopy(cat)
        mutate(bad)
        assert client.post(ROUTE, json={"client_id": "acme", "catalog": bad}, headers=AUTH).status_code == 422
    assert client.post(ROUTE, json={"client_id": "a|b", "catalog": cat}, headers=AUTH).status_code == 422


def test_route_is_deterministic_and_ids_are_derived(client):
    cat = _route_catalog("planted")
    a = client.post(ROUTE, json={"client_id": "acme", "catalog": cat}, headers=AUTH).json()["findings"]
    b = client.post(ROUTE, json={"client_id": "acme", "catalog": cat}, headers=AUTH).json()["findings"]
    strip = [{k: v for k, v in f.items() if k != "detected_at"} for f in a]
    assert strip == [{k: v for k, v in f.items() if k != "detected_at"} for f in b]
    for f in a:
        assert f["finding_id"] == compute_finding_id("acme", bsf.AGENT_ID, f["entity_type"], f["entity_id"], None)
        assert f["client_id"] == "acme" and f["leak_category"] == "broken_store_flow"
        assert f["cause_certainty"] == "named" and f["recoverable_value"] is None
    # read order: menu items first (4004 precedes 4005 in the menu), then products, then variants
    assert [f["entity_id"] for f in a] == ["shopify-menu-item-4004", "shopify-menu-item-4005",
                                           "shopify-menu-item-4006", "shopify-menu-item-4008",
                                           "shopify-product-1002", "shopify-variant-2005"]


def test_another_tenants_catalog_gives_findings_only_for_the_named_client(client):
    cat = _route_catalog("planted")
    a = client.post(ROUTE, json={"client_id": "acme", "catalog": cat}, headers=AUTH).json()["findings"]
    b = client.post(ROUTE, json={"client_id": "bravo", "catalog": cat}, headers=AUTH).json()["findings"]
    assert {f["client_id"] for f in a} == {"acme"} and {f["client_id"] for f in b} == {"bravo"}
    assert not {f["finding_id"] for f in a} & {f["finding_id"] for f in b}


# ---- the checks one by one (the spec's rules and its false-positive guards) -------------------------------------

def _variant(i: int, avail: bool = True, price: str = "10.00", pol: str = "DENY") -> CatalogVariant:
    return CatalogVariant(variant_id=f"shopify-variant-{i}", available_for_sale=avail, price_usd=price,
                          inventory_policy=pol)


def _product(i: int, status="ACTIVE", published=True, variants=None, complete=True) -> CatalogProduct:
    return CatalogProduct(product_id=f"shopify-product-{i}", handle=f"p{i}", status=status,
                          online_store_published=published, variants_complete=complete,
                          variants=variants if variants is not None else [_variant(i * 10)])


def _link(i: int, typ: str, target: str | None) -> CatalogMenuItem:
    return CatalogMenuItem(menu_item_id=f"shopify-menu-item-{i}", menu_handle="main-menu", title=f"L{i}", type=typ,
                           depth=1, target_id=target)


def _cat(products=(), collections=(), items=(), complete=True) -> StoreCatalog:
    from zbm_schema.catalog import CatalogCollection
    cols = [CatalogCollection(collection_id=f"shopify-collection-{i}", handle=None, products_count=n,
                              products_count_exact=exact) for i, n, exact in collections]
    return StoreCatalog(products_complete=complete, collections_complete=complete, menus_complete=True,
                        products=list(products), collections=cols, menu_items=list(items))


def _ids(catalog: StoreCatalog) -> list[tuple[str, str]]:
    return [(f.methodology_id, f.entity_id) for f in bsf.detect([catalog], client_id="acme")]


@pytest.mark.parametrize("status,published,dead", [
    ("ACTIVE", True, False), ("UNLISTED", True, False), ("ACTIVE", False, True), ("UNLISTED", False, True),
    ("DRAFT", False, True), ("ARCHIVED", False, True), ("DRAFT", True, True),
])
def test_bsf1_product_link_reachability(status, published, dead):
    cat = _cat(products=[_product(1, status, published)], items=[_link(9, "PRODUCT", "shopify-product-1")])
    assert (("bsf_dead_menu_link", "shopify-menu-item-9") in _ids(cat)) is dead


def test_bsf1_missing_targets_only_when_the_lists_are_complete():
    items = [_link(1, "PRODUCT", "shopify-product-77"), _link(2, "COLLECTION", "shopify-collection-77")]
    assert _ids(_cat(items=items)) == [("bsf_dead_menu_link", "shopify-menu-item-1"),
                                       ("bsf_dead_menu_link", "shopify-menu-item-2")]
    assert _ids(_cat(items=items, complete=False)) == []
    # a draft product's link is also not judged when the lists are incomplete
    assert _ids(_cat(products=[_product(1, "DRAFT", False)], items=[_link(3, "PRODUCT", "shopify-product-1")],
                     complete=False)) == []


def test_bsf1_ignores_links_without_a_target_and_other_types():
    items = [_link(1, "PRODUCT", None), _link(2, "HTTP", None), _link(3, "FRONTPAGE", None),
             _link(4, "PRODUCT", "shopify-collection-5"), _link(5, "COLLECTION", "shopify-product-5")]
    assert _ids(_cat(items=items)) == []


@pytest.mark.parametrize("count,exact,flag", [(0, True, True), (0, False, False), (1, True, False)])
def test_bsf2_empty_collection_link(count, exact, flag):
    cat = _cat(collections=[(5, count, exact)], items=[_link(1, "COLLECTION", "shopify-collection-5")])
    assert _ids(cat) == ([("bsf_empty_collection", "shopify-menu-item-1")] if flag else [])


def test_bsf3_unbuyable_live_product_and_its_guards():
    sold_out = [_variant(1, False), _variant(2, False)]
    assert _ids(_cat(products=[_product(1, variants=sold_out)])) == [("bsf_unbuyable_product", "shopify-product-1")]
    f = bsf.detect([_cat(products=[_product(1, variants=sold_out)])], client_id="acme")[0]
    assert "sold out with continue-selling off" in f.cause_description and f.evidence_class == EvidenceClass.UNKNOWN
    mixed = [_variant(1, False, pol="CONTINUE"), _variant(2, False)]
    assert "no variant is available for sale" in bsf.detect([_cat(products=[_product(1, variants=mixed)])],
                                                            client_id="acme")[0].cause_description
    for guard in (_product(1, variants=sold_out, complete=False),       # an unread variant could be buyable
                  _product(1, "UNLISTED", True, sold_out),              # not browsable
                  _product(1, "ACTIVE", False, sold_out),               # not on the Online Store
                  _product(1, "DRAFT", False, sold_out),
                  _product(1, variants=[]),                             # no variant read: nothing to judge
                  _product(1, variants=[_variant(1, False), _variant(2, True)])):
        assert _ids(_cat(products=[guard])) == []


def test_bsf4_zero_price_and_its_guards():
    assert _ids(_cat(products=[_product(1, variants=[_variant(5, True, "0.00")])])) == [
        ("bsf_zero_price_variant", "shopify-variant-5")]
    assert _ids(_cat(products=[_product(1, "UNLISTED", True, [_variant(5, True, "0.00")])])) == [
        ("bsf_zero_price_variant", "shopify-variant-5")]
    for guard in (_product(1, variants=[_variant(5, False, "0.00"), _variant(6, True, "1.00")]),
                  _product(1, variants=[_variant(5, True, "0.01")]),
                  _product(1, "DRAFT", False, [_variant(5, True, "0.00")]),
                  _product(1, "ACTIVE", False, [_variant(5, True, "0.00")])):
        assert _ids(_cat(products=[guard])) == []


def test_more_than_one_catalog_per_request_is_refused():
    with pytest.raises(ValueError):
        bsf.detect([_cat(), _cat()], client_id="acme")
    with pytest.raises(ValueError):
        bsf.detect([], client_id="acme")


def test_every_methodology_note_fits_the_schema_and_says_no_figure():
    from zbm_schema.limits import METHODOLOGY_ID_MAX_CHARS, METHODOLOGY_MAX_CHARS
    for mid in bsf.METHODOLOGY_IDS:
        assert len(mid) <= METHODOLOGY_ID_MAX_CHARS and len(bsf.METHODOLOGY[mid]) <= METHODOLOGY_MAX_CHARS
        assert "No dollar figure" in bsf.METHODOLOGY[mid]


# ---- round 1 fixes (tester findings in /home/claude/briefs/leak-findings.md) -----------------------------------

def test_la03_menu_linked_unlisted_product_that_cannot_be_bought_is_flagged():
    sold_out = [_variant(1, False), _variant(2, False)]
    linked = _cat(products=[_product(1, "UNLISTED", True, sold_out)],
                  items=[_link(9, "PRODUCT", "shopify-product-1")])
    assert _ids(linked) == [("bsf_unbuyable_product", "shopify-product-1")]
    assert "linked from the store navigation" in bsf.detect([linked], client_id="acme")[0].cause_description
    # not linked: an UNLISTED page nobody is sent to stays out of BSF-3
    assert _ids(_cat(products=[_product(1, "UNLISTED", True, sold_out)])) == []


def test_la05_a_catalog_cut_short_by_the_cost_budget_is_not_covered(client, tmp_path, monkeypatch):
    fx = load_catalog_fixture("planted")
    fake = FakeShopify(orders=[order(i) for i in range(1, 251)], scopes=CATALOG_SCOPES,
                       catalogs={"acme-store": {k: fx[k] for k in ("products", "collections", "menus")}})
    c = conn("acme", "acme-store", write_secret(tmp_path, "acme.token", TOKEN), max_cost_points=1000)
    c["catalog_reads"] = True
    monkeypatch.setattr(api, "STORE", StoreService(
        connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(), transport=fake.transport,
        monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
        catalog_reads_enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = scan_like_orchestrator(client, "acme")
    assert scan["store_coverage"]["catalog"]["products_truncated_by"] == "cost_budget"
    entry = scan["store_coverage"]["agents"][bsf.AGENT_ID]
    assert entry["covered"] is False and "no finding does not mean no leak" in entry["why"]
    rep = rr_report.build_report(scan)
    agent = next(a for a in rep["agents"] if a["agent_id"] == bsf.AGENT_ID)
    assert agent["covered"] is False
    md = rr_report.render_markdown(rep)
    row = next(line for line in md.splitlines() if line.startswith("| Broken store flows |"))
    assert " | NOT COVERED — " in row and " | yes | " not in row


def test_la05_a_partly_read_catalog_still_reports_what_it_found():
    cat = _cat(products=[_product(1, variants=[_variant(1, False)])], complete=False)
    assert _ids(cat) == [("bsf_unbuyable_product", "shopify-product-1")]
