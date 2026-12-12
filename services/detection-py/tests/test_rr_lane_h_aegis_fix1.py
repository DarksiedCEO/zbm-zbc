"""Lane H, AEGIS fix round 1 (rt-inquisitor on e3f8e43): regression tests through the real routes, on FAKE data.

1. The re-check's catalog is bound to the snapshot the store connector holds for the client (``bind_to_held``):
   another tenant's real snapshot relabelled, a fabricated catalog, a tampered catalog or time, a snapshot the
   connector no longer holds - all refused before any ledger write; a replay of a recorded request still answers.
2. A link the detector did not evaluate (target-less after the read) is unseen: inconclusive, never fixed.
3. A broken-store-flow re-check with ``pricing`` answers status and MODELED; ESTIMATED gives no figure, with a reason.
4. The client report refuses any re-check result key the re-check never writes (a total, any name, any depth).

Fakes: Shopify (httpx.MockTransport), the evidence ledger (in memory), Compliance (ALLOW). No network.
"""

from __future__ import annotations

import copy
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
import rr_recheck
import rr_report
from _sandbox_admin import admin_catalog, admin_orders, load_store
from _store_fakes import (CATALOG_SCOPES, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn,
                          write_connections, write_secret)
from agents import broken_store_flows as bsf
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService
from test_rr_integration_e2e import (SERVICE_DIR, T_APPLIED, T_LATER, T_RECHECK, T_SCAN, ZERO_PRICE_STEPS, cli,
                                     generate, human_applied_fix, leak_of)

CLIENT_A, SHOP_A = "fake-client-4242", "acme-store"
CLIENT_B, SHOP_B = "fake-client-0505", "bravo-store"
AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}


class TwoStores:
    """Two connected fake stores behind one real store connector, and the re-check route over it."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = T_SCAN
        self.shopify = FakeShopify(scopes=CATALOG_SCOPES, shops={SHOP_A: [], SHOP_B: []},
                                   tokens={SHOP_A: TOKEN, SHOP_B: TOKEN}, catalogs={})
        conns = []
        for client, shop in ((CLIENT_A, SHOP_A), (CLIENT_B, SHOP_B)):
            c = conn(client, shop, write_secret(tmp_path, f"{shop}.token", TOKEN))
            c["catalog_reads"] = True
            conns.append(c)
        self.store = StoreService(connections_file=write_connections(tmp_path, conns), ledger=MemoryLedger(),
                                  transport=self.shopify.transport, monotonic=Clock().monotonic,
                                  sleep=Clock().sleep, now=lambda: self.now, compliance=AllowCompliance(),
                                  catalog_reads_enabled=True)
        monkeypatch.setattr(api, "STORE", self.store)
        self.ledger = MemoryLedger(department=rr_recheck.DEPARTMENT)
        monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=self.ledger))
        self.client = TestClient(api.app, headers=AUTH)

    def read(self, client: str, shop: str, store: dict, at) -> dict:
        """POST /stores/sync then /stores/snapshot for ``client`` with its shop serving ``store`` at ``at``."""
        self.shopify.shops[shop] = admin_orders(store)
        self.shopify.catalogs[shop] = admin_catalog(store)
        self.now = at
        assert self.client.post("/stores/sync", json={"client_id": client}).status_code == 200
        r = self.client.post("/stores/snapshot", json={"client_id": client})
        assert r.status_code == 200, r.text
        return r.json()

    def findings(self, client: str, snap: dict) -> list[dict]:
        r = self.client.post("/agents/broken-store-flows/detect",
                             json={"client_id": client, "catalog": snap["catalog"]})
        assert r.status_code == 200, r.text
        return r.json()["findings"]

    def recheck(self, finding: dict, fix: dict, snapshot: dict, **extra):
        body = {"client_id": CLIENT_A, "finding": finding, "fix": fix, "snapshot": snapshot, **extra}
        return self.client.post("/revenue-recovery/recheck", json=body)


def body_of(snap: dict) -> dict:
    """The re-check ``snapshot`` exactly as /stores/snapshot gave it."""
    return {"snapshot_id": snap["snapshot_id"], "taken_at": snap["coverage"]["taken_at"],
            "client_id": snap["client_id"], "orders": snap["orders"], "catalog": snap["catalog"]}


def empty_store(planted: Path) -> dict:
    """The planted store with nothing in it: a catalog read whole shows no leak at all."""
    s = load_store(planted)
    s["products"], s["collections"], s["orders"] = [], [], []
    for menu in s["menus"]:
        menu["items"] = []
    return s


@pytest.fixture(scope="module")
def stores(tmp_path_factory) -> dict[str, Path]:
    """The planted store (Lane D CLI, seed 4242) and the same store after each planted leak was repaired."""
    base = tmp_path_factory.mktemp("aegis-fix1-stores")
    out = {"planted": generate(base / "planted")}
    for leak in json.loads((out["planted"] / "manifest.json").read_text())["leaks"]:
        out[leak["leak_id"]] = generate(base / f"repaired-{leak['leak_id']}", leak["leak_id"])
    return out


@pytest.fixture()
def two(tmp_path, monkeypatch) -> TwoStores:
    return TwoStores(tmp_path, monkeypatch)


@pytest.fixture()
def zero_price(stores, two):
    """A's zero-price finding, its hand-applied fix, and A's later read with the leak still there (held)."""
    planted = load_store(stores["planted"])
    leak = leak_of(stores["planted"], "only_variant_zero_price")
    ids = {e["id"].rsplit("/", 1)[1] for e in leak["entities"]}
    finding = next(f for f in two.findings(CLIENT_A, two.read(CLIENT_A, SHOP_A, planted, T_SCAN))
                   if f["methodology_id"] == bsf.M_ZERO_PRICE and f["entity_id"].rsplit("-", 1)[1] in ids)
    fix = human_applied_fix(finding, fix_id="fix-aegis-1", steps=ZERO_PRICE_STEPS)
    later = two.read(CLIENT_A, SHOP_A, planted, T_RECHECK)
    return finding, fix, later


def refused(r, status: int, reason: str) -> None:
    assert r.status_code == status, r.text
    assert r.json()["detail"]["reason"] == reason, r.text


# ------------------------------------------------------------------------------------------ 1. the binding
def test_another_tenants_real_snapshot_relabelled_is_refused_and_nothing_recorded(stores, two, zero_price):
    finding, fix, _later = zero_price
    snap_b = two.read(CLIENT_B, SHOP_B, empty_store(stores["planted"]), T_RECHECK)
    relabelled = {**body_of(snap_b), "client_id": CLIENT_A}
    refused(two.recheck(finding, fix, relabelled), 409, "SNAPSHOT_NOT_HELD")
    assert two.ledger.events == []


def test_a_fabricated_complete_catalog_is_refused_and_nothing_recorded(two, zero_price):
    finding, fix, later = zero_price
    fab = {"snapshot_id": "snap-fabricated-1", "taken_at": later["coverage"]["taken_at"], "client_id": CLIENT_A,
           "orders": [], "catalog": {"products_complete": True, "collections_complete": True, "menus_complete": True,
                                     "products": [], "collections": [], "menu_items": []}}
    refused(two.recheck(finding, fix, fab), 409, "SNAPSHOT_NOT_HELD")
    # the same fabricated catalog under the held snapshot's id is other content: refused too
    refused(two.recheck(finding, fix, {**fab, "snapshot_id": later["snapshot_id"]}), 422, "SNAPSHOT_CONTENT_MISMATCH")
    assert two.ledger.events == []


@pytest.mark.parametrize("tamper", ["catalog", "taken_at", "orders", "complete_flag"])
def test_the_held_snapshot_id_with_other_content_is_refused(two, zero_price, tamper):
    finding, fix, later = zero_price
    body = copy.deepcopy(body_of(later))
    if tamper == "catalog":                     # the person "repaired" the leak in the request, not in the store
        for p in body["catalog"]["products"]:
            for v in p["variants"]:
                if v["variant_id"] == finding["entity_id"]:
                    v["price_usd"] = "19.00"
    elif tamper == "taken_at":
        body["taken_at"] = (T_RECHECK + timedelta(hours=1)).isoformat()
    elif tamper == "orders":
        body["orders"] = body["orders"][1:]
    else:
        body["catalog"]["menus_complete"] = False
    refused(two.recheck(finding, fix, body), 422, "SNAPSHOT_CONTENT_MISMATCH")
    assert two.ledger.events == []


def test_the_held_snapshot_as_read_is_rechecked(two, zero_price):
    finding, fix, later = zero_price
    r = two.recheck(finding, fix, body_of(later))
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["reason"]) == ("not_fixed", "leak_present_after_fix")
    assert [e["event_type"] for e in two.ledger.events] == [rr_recheck.EVENT_TYPE]


def test_a_snapshot_the_connector_no_longer_holds_is_refused_but_a_recorded_one_replays(stores, two, zero_price):
    finding, fix, later = zero_price
    first = two.recheck(finding, fix, body_of(later))
    assert first.status_code == 200 and first.headers["Idempotent-Replay"] == "false"
    two.read(CLIENT_A, SHOP_A, load_store(stores["planted"]), T_LATER)          # a newer sync replaces the held one
    replay = two.recheck(finding, fix, body_of(later))
    assert replay.status_code == 200 and replay.headers["Idempotent-Replay"] == "true"
    assert replay.json() == first.json()
    other_fix = human_applied_fix(finding, fix_id="fix-aegis-2", steps=ZERO_PRICE_STEPS)
    refused(two.recheck(finding, other_fix, body_of(later)), 409, "SNAPSHOT_NOT_HELD")
    assert len(two.ledger.events) == 1


def test_a_client_never_synced_has_no_held_snapshot(stores, two, zero_price):
    finding, fix, later = zero_price
    two.store._snapshots.clear()                                                   # e.g. a restarted connector
    r = two.recheck(finding, fix, body_of(later))
    refused(r, 409, "SNAPSHOT_NOT_HELD")
    assert "NOT_SYNCED" in r.json()["detail"]["message"]
    assert two.ledger.events == []


def test_the_service_without_a_store_connector_refuses_a_catalog_snapshot(zero_price):
    finding, fix, later = zero_price
    req = rr_recheck.RecheckRequest.model_validate({"client_id": CLIENT_A, "finding": finding, "fix": fix,
                                                    "snapshot": body_of(later)})
    ledger = MemoryLedger(department=rr_recheck.DEPARTMENT)
    with pytest.raises(rr_recheck.RecheckError) as e:
        rr_recheck.RecheckService(ledger=ledger).run(req)
    assert (e.value.http_status, e.value.reason) == (503, "SNAPSHOT_SOURCE_UNCONFIGURED")
    assert ledger.events == []


# ------------------------------------------------------------------------------------------ 2. unseen links
def _null_target(store: dict, item_gid: str) -> dict:
    def walk(items: list) -> bool:
        for i in items:
            if i["id"] == item_gid:
                i["resourceId"] = None
                return True
            if walk(i["items"]):
                return True
        return False
    assert any(walk(m["items"]) for m in store["menus"])
    return store


def test_a_dead_link_whose_target_became_null_is_inconclusive_never_fixed(stores, two):
    planted = load_store(stores["planted"])
    leak = leak_of(stores["planted"], "menu_item_to_deleted_product")
    item_gid = next(e["id"] for e in leak["entities"] if e["type"] == "MenuItem")
    item_id = "shopify-menu-item-" + item_gid.rsplit("/", 1)[1]
    finding = next(f for f in two.findings(CLIENT_A, two.read(CLIENT_A, SHOP_A, planted, T_SCAN))
                   if f["entity_id"] == item_id)
    fix = human_applied_fix(finding, fix_id="fix-unres", steps=["Repoint or remove the link."])
    later = two.read(CLIENT_A, SHOP_A, _null_target(planted, item_gid), T_RECHECK)
    assert later["coverage"]["catalog"]["menu_items_unresolved"] == 1
    assert any(i["menu_item_id"] == item_id and i["target_id"] is None for i in later["catalog"]["menu_items"])
    r = two.recheck(finding, fix, body_of(later))
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["reason"]) == ("inconclusive", "menu_link_not_evaluated")
    # removing the link for real is still a fix
    removed = load_store(stores[leak["leak_id"]])
    out = two.recheck(finding, {**fix, "fix_id": "fix-unres-2"}, body_of(two.read(CLIENT_A, SHOP_A, removed, T_LATER)))
    assert (out.json()["status"], out.json()["reason"]) == ("fixed", "leak_absent_catalog_read_whole")


def _catalog(products: list, items: list) -> dict:
    return {"products_complete": True, "collections_complete": True, "menus_complete": True,
            "products": products, "collections": [], "menu_items": items}


def _product(pid: str, status: str, available: bool) -> dict:
    return {"product_id": pid, "status": status, "online_store_published": True, "variants_complete": True,
            "variants": [{"variant_id": "shopify-variant-" + pid.rsplit("-", 1)[1], "available_for_sale": available,
                          "price_usd": "5.00", "inventory_policy": "DENY"}]}


def _link(n: int, target: str | None, kind: str = "PRODUCT") -> dict:
    return {"menu_item_id": f"shopify-menu-item-{n}", "menu_handle": "main", "title": "FAKE link", "type": kind,
            "depth": 1, "target_id": target}


@pytest.mark.parametrize("later_items,reason", [
    ([_link(1, None)], "menu_link_not_evaluated"),                       # the only link lost its target
    ([_link(1, "shopify-collection-7", "PRODUCT")], "menu_link_not_evaluated"),   # a target of the other kind
    ([], "leak_absent_catalog_read_whole"),                              # the link was removed: fixed
])
def test_bsf3_on_an_unlisted_product_judges_unresolved_links_unseen(later_items, reason):
    """BSF-3 judges an UNLISTED product only when a menu links it: an unresolved PRODUCT link may be that link."""
    before = _catalog([_product("shopify-product-1", "UNLISTED", False)], [_link(1, "shopify-product-1")])
    (finding,) = bsf.detect([rr_recheck.StoreCatalog.model_validate(before)], client_id="c-1")
    assert finding.methodology_id == bsf.M_UNBUYABLE
    after = _catalog([_product("shopify-product-1", "UNLISTED", False)], later_items)
    req = rr_recheck.RecheckRequest.model_validate({
        "client_id": "c-1", "finding": finding.model_dump(mode="json"),
        "fix": {"fix_id": "fix-1", "finding_id": finding.finding_id, "mode": "dry_run", "plan_steps": ["x"],
                "applied_by_human": True, "applied_by": "op-1", "applied_at": T_APPLIED.isoformat()},
        "snapshot": {"snapshot_id": "snap-1", "taken_at": T_RECHECK.isoformat(), "client_id": "c-1", "orders": [],
                     "catalog": after}})
    out = rr_recheck.evaluate(req)
    assert out["reason"] == reason and out["status"] == ("fixed" if reason.startswith("leak_absent") else
                                                         "inconclusive")


# ------------------------------------------------------------------------------------------ 3. pricing
PRICING = {"vertical": "ecommerce", "numbers_consented": True, "business_numbers": [], "finding_numbers": []}


def test_a_broken_store_flow_recheck_with_pricing_answers_status_and_modeled(two, zero_price):
    finding, fix, later = zero_price
    r = two.recheck(finding, fix, body_of(later), pricing=PRICING)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["status"], out["reason"]) == ("not_fixed", "leak_present_after_fix")
    est = out["recovered"]["ESTIMATED"]
    assert est["figure"] is None and est["reason"] == "class_not_priced_by_rr_p3:broken_store_flow"
    assert out["recovered"]["MODELED"]["evidence_class"] == "MODELED"
    assert "ESTIMATED" in out["recovered"]["UNKNOWN"]["classes"]


def test_malformed_pricing_is_still_refused_for_a_class_rr_p3_does_not_price(two, zero_price):
    finding, fix, later = zero_price
    bad = {**PRICING, "business_numbers": [{"name": "aov", "low": "1", "high": "2"}] * 2}
    refused(two.recheck(finding, fix, body_of(later), pricing=bad), 422, "RECHECK_INPUT_REFUSED")
    assert two.ledger.events == []


# ------------------------------------------------------------------------------------------ 4. the report
def _scan(snap: dict) -> dict:
    return {"scan_id": "1" * 32, "client_id": CLIENT_A, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": snap["coverage"]["taken_at"], "findings": [], "overlapping_claims": {},
            "non_live_data_source": False, "ledger_verify": {"valid": True}, "ledger_events_created": 2,
            "ledger_events_already_present": 0, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def _inject(result: dict, where: str) -> dict:
    r = copy.deepcopy(result)
    if where == "top":
        r["recovered_total_usd"] = {"low_usd": "1.00", "high_usd": "2.00"}
    elif where == "top_case":
        r["Total"] = "3.00"
    elif where == "class":
        r["recovered"]["MODELED"]["total_usd"] = "4.00"
    elif where == "figure":
        r["recovered"]["UNKNOWN"]["TOTAL"] = "5.00"
    elif where == "deep":
        r["fix"]["sum_of_classes_usd"] = "6.00"
    else:
        r["redetection"]["method"] = {"total": "7.00"}
    return r


@pytest.mark.parametrize("where", ["top", "top_case", "class", "figure", "deep", "mapping_in_leaf"])
def test_the_report_refuses_any_key_a_recheck_never_writes(two, zero_price, tmp_path, where):
    finding, fix, later = zero_price
    result = two.recheck(finding, fix, body_of(later), pricing=PRICING).json()
    rr_report.render_markdown(rr_report.build_report(_scan(later), [result]))      # the real result is accepted
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(_scan(later), [_inject(result, where)])
    # the CLI entrypoint refuses it too
    (tmp_path / "scan.json").write_text(json.dumps(_scan(later)))
    (tmp_path / "rechecks.json").write_text(json.dumps([_inject(result, where)]))
    done = cli("devtools/rr_report.py", str(tmp_path / "scan.json"), "--md", str(tmp_path / "report.md"),
               "--rechecks", str(tmp_path / "rechecks.json"))
    assert done.returncode != 0 and not (tmp_path / "report.md").exists(), (done.returncode, SERVICE_DIR)
