"""Lane H, AEGIS fix round 2 (rt-inquisitor on ccddf6b): regression tests through the real routes, on FAKE data.

1. A finding entity the detector did not evaluate, for ANY reason in Lane A's gap list, is unseen: a linked
   collection whose product count is null or 0 AT_LEAST (BSF-2), a product shown with no variants (BSF-3).
2. A catalog re-check's one Compliance activation GET is counted (external_calls 1, result and ledger); a Compliance
   outage or a missing activation keeps its own closed code.
3. A route whose store connector has no connections file answers 503 SNAPSHOT_SOURCE_UNCONFIGURED.
4. A newer store read landing before or during the ledger write never leaves a 200 on a non-current snapshot.

Fakes: Shopify and Compliance (httpx.MockTransport), the evidence ledger (in memory). No network.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

import api
import rr_recheck_catalog
from _sandbox_admin import admin_catalog, admin_orders, load_store
from agents import broken_store_flows as bsf
from store_connector.compliance import HttpCompliance
from store_connector.config import Secret
from store_connector.service import StoreService
from test_rr_integration_e2e import T_LATER, T_RECHECK, T_SCAN, ZERO_PRICE_STEPS, generate, human_applied_fix, leak_of
from test_rr_lane_h_aegis_fix1 import CLIENT_A, SHOP_A, TwoStores, body_of, refused
from zbm_schema.catalog import CATALOG_GAPS

COLLECTION_GID = "gid://shopify/Collection/9300000003"      # seed 4242: the collection the main menu links to


@pytest.fixture(scope="module")
def planted(tmp_path_factory) -> Path:
    """The planted store (Lane D CLI, seed 4242)."""
    return generate(tmp_path_factory.mktemp("aegis-fix2") / "planted")


@pytest.fixture()
def rig(tmp_path, monkeypatch) -> TwoStores:
    return TwoStores(tmp_path, monkeypatch)


def read_admin(rig: TwoStores, admin: dict, store: dict, at) -> dict:
    """Sync and snapshot client A with its shop answering ``admin`` (catalog node lists) and ``store``'s orders."""
    rig.shopify.shops[SHOP_A] = admin_orders(store)
    rig.shopify.catalogs[SHOP_A] = admin
    rig.now = at
    assert rig.client.post("/stores/sync", json={"client_id": CLIENT_A}).status_code == 200
    r = rig.client.post("/stores/snapshot", json={"client_id": CLIENT_A})
    assert r.status_code == 200, r.text
    return r.json()


def zero_price_case(rig: TwoStores, planted: Path) -> tuple[dict, dict, dict]:
    """A's zero-price finding, a hand-applied fix and the later read with the leak still there (held)."""
    store = load_store(planted)
    leak = leak_of(planted, "only_variant_zero_price")
    ids = {e["id"].rsplit("/", 1)[1] for e in leak["entities"]}
    finding = next(f for f in rig.findings(CLIENT_A, rig.read(CLIENT_A, SHOP_A, store, T_SCAN))
                   if f["methodology_id"] == bsf.M_ZERO_PRICE and f["entity_id"].rsplit("-", 1)[1] in ids)
    fix = human_applied_fix(finding, fix_id="fix-aegis2-1", steps=ZERO_PRICE_STEPS)
    return finding, fix, rig.read(CLIENT_A, SHOP_A, store, T_RECHECK)


# ------------------------------------------------------------------------------------------ 1. any gap is unseen
def test_every_catalog_gap_counter_is_classified_for_the_recheck():
    assert set(CATALOG_GAPS) == rr_recheck_catalog.WHOLE_PART_GAPS | set(rr_recheck_catalog.ENTITY_GAP_REASONS)


def test_an_unclassified_gap_counter_stops_the_import(monkeypatch):
    import importlib

    from zbm_schema import catalog as zcat
    new_gap = zcat.CatalogGap("count", "{n} new", ("bsf_dead_menu_link",))
    monkeypatch.setitem(zcat.CATALOG_GAP_SPECS, "a_new_gap", new_gap)
    with pytest.raises(RuntimeError, match="not classified"):
        importlib.reload(rr_recheck_catalog)
    monkeypatch.delitem(zcat.CATALOG_GAP_SPECS, "a_new_gap")
    importlib.reload(rr_recheck_catalog)


def test_a_gap_affects_only_the_checks_it_skips():
    """In step with Lane A's registry: each per-entity gap makes a finding inconclusive only for the checks its
    CatalogGap.skips names (collection_links_without_count skips BSF-2 alone)."""
    from zbm_schema.catalog import CATALOG_GAP_SPECS
    assert CATALOG_GAP_SPECS["collection_links_without_count"].skips == ("bsf_empty_collection",)
    gaps = frozenset({"collection_links_without_count"})
    assert rr_recheck_catalog._first_reason(gaps, bsf.M_EMPTY_COLLECTION) == "collection_count_unknown"
    assert rr_recheck_catalog._first_reason(gaps, bsf.M_DEAD_LINK) is None


@pytest.mark.parametrize("count", [None, {"count": 0, "precision": "AT_LEAST"}])
def test_an_empty_collection_whose_count_is_not_known_is_inconclusive_never_fixed(planted, rig, count):
    store = load_store(planted)
    for c in store["collections"]:
        if c["id"] == COLLECTION_GID:
            c["products"]["nodes"] = []                         # the linked collection is empty: BSF-2
    finding = next(f for f in rig.findings(CLIENT_A, read_admin(rig, admin_catalog(store), store, T_SCAN))
                   if f["methodology_id"] == bsf.M_EMPTY_COLLECTION)
    admin = admin_catalog(store)
    for c in admin["collections"]:
        if c["legacyResourceId"] == COLLECTION_GID.rsplit("/", 1)[1]:
            c["productsCount"] = count                           # nothing changed; the count is not reported
    later = read_admin(rig, admin, store, T_RECHECK)
    assert later["coverage"]["catalog"]["collection_links_without_count"] == 1
    fix = human_applied_fix(finding, fix_id="fix-nc-1", steps=["Add products to the collection."])
    r = rig.recheck(finding, fix, body_of(later))
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["reason"]) == ("inconclusive", "collection_count_unknown")


def test_a_product_shown_with_no_variants_is_inconclusive_never_fixed(planted, rig):
    store = load_store(planted)
    leak = leak_of(planted, "all_variants_sold_out")
    pid = next(e["id"] for e in leak["entities"] if e["type"] == "Product").rsplit("/", 1)[1]
    finding = next(f for f in rig.findings(CLIENT_A, read_admin(rig, admin_catalog(store), store, T_SCAN))
                   if f["methodology_id"] == bsf.M_UNBUYABLE and f["entity_id"] == f"shopify-product-{pid}")
    admin = admin_catalog(store)
    for p in admin["products"]:
        if p["legacyResourceId"] == pid:
            p["variants"]["nodes"] = []
    later = read_admin(rig, admin, store, T_RECHECK)
    assert later["coverage"]["catalog"]["products_without_variants"] == 1
    r = rig.recheck(finding, human_applied_fix(finding, fix_id="fix-nv-1", steps=["Restock."]), body_of(later))
    assert (r.json()["status"], r.json()["reason"]) == ("inconclusive", "product_variants_missing"), r.text


# ------------------------------------------------------------------------------------------ 2. the outbound call
def _compliance(rig: TwoStores, answer: str) -> list[str]:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if answer == "down":
            return httpx.Response(503, json={})
        cid = request.url.path.split("/")[-2]
        return httpx.Response(200, json={"client_id": cid, "lane": "client", "decision": answer, "current": True,
                                         "seed_pinned": True, "ruling_id": "cmp-rul-fake-1",
                                         "jurisdiction": "US-CA"})
    rig.store._compliance = HttpCompliance("https://compliance-fake.invalid",
                                           Secret("fake-service-token-0000000000000001"),
                                           Secret("fake-caller-token-00000000000000001"),
                                           transport=httpx.MockTransport(handler))
    return calls


def test_a_catalog_recheck_records_its_one_compliance_call(planted, rig):
    finding, fix, later = zero_price_case(rig, planted)
    calls = _compliance(rig, "ALLOW")
    r = rig.recheck(finding, fix, body_of(later))
    assert r.status_code == 200, r.text
    assert len(calls) == 1 and calls[0].endswith(f"/clients/{CLIENT_A}/activation")
    assert r.json()["external_calls"] == 1
    assert [e["payload"]["external_calls"] for e in rig.ledger.events] == [1]


@pytest.mark.parametrize("answer,status,reason", [("down", 503, "COMPLIANCE_UNAVAILABLE"),
                                                  ("REFUSE", 409, "COMPLIANCE_NOT_ACTIVATED")])
def test_a_compliance_refusal_keeps_its_own_code(planted, rig, answer, status, reason):
    finding, fix, later = zero_price_case(rig, planted)
    _compliance(rig, answer)
    refused(rig.recheck(finding, fix, body_of(later)), status, reason)
    assert rig.ledger.events == []


# ------------------------------------------------------------------------------------------ 3. unconfigured
def test_a_route_with_no_store_connections_configured_is_503_unconfigured(planted, rig, monkeypatch):
    finding, fix, later = zero_price_case(rig, planted)
    monkeypatch.setattr(api, "STORE", StoreService.from_env({}))
    refused(rig.recheck(finding, fix, body_of(later)), 503, "SNAPSHOT_SOURCE_UNCONFIGURED")
    assert rig.ledger.events == []


# ------------------------------------------------------------------------------------------ 4. a newer read lands
def test_a_newer_read_during_the_ledger_write_is_never_answered_200(planted, rig):
    finding, fix, later = zero_price_case(rig, planted)
    record = rig.ledger.record

    def record_while_a_sync_lands(*args):
        rig.read(CLIENT_A, SHOP_A, load_store(planted), T_RECHECK + timedelta(hours=1))
        return record(*args)
    rig.ledger.record = record_while_a_sync_lands
    r = rig.recheck(finding, fix, body_of(later))
    refused(r, 409, "SNAPSHOT_CHANGED_DURING_RECHECK")
    assert [e["payload"]["snapshot_id"] for e in rig.ledger.events] == [later["snapshot_id"]]


def test_a_newer_read_between_the_bind_and_the_write_records_nothing(planted, rig, monkeypatch):
    finding, fix, later = zero_price_case(rig, planted)
    serve = rig.store.snapshot

    def serve_then_sync(client_id: str) -> bytes:
        body = serve(client_id)                          # the bind sees the snapshot the request names ...
        monkeypatch.setattr(rig.store, "snapshot", serve)
        rig.read(CLIENT_A, SHOP_A, load_store(planted), T_LATER)       # ... then a newer read replaces it
        return body
    monkeypatch.setattr(rig.store, "snapshot", serve_then_sync)
    refused(rig.recheck(finding, fix, body_of(later)), 409, "SNAPSHOT_NOT_HELD")
    assert rig.ledger.events == []


def test_an_orders_only_recheck_makes_no_external_call(planted, rig):
    finding, fix, later = zero_price_case(rig, planted)
    body = {**body_of(later), "catalog": None}
    r = rig.recheck(finding, fix, body)
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["reason"], r.json()["external_calls"]) == \
        ("inconclusive", "no_catalog_in_snapshot", 0)
    assert json.loads(json.dumps(rig.ledger.events[0]["payload"]))["external_calls"] == 0
