"""Lane H tester (eng-integration-2): a Lane D fake store served as a fake Shopify Admin API, and the spec oracle.

Written from the Lane H spec in the overnight brief, not from the integration builder's code:

* stores come from Lane D's real CLI (``devtools/sandbox_store.py generate``), run as a subprocess;
* ``store.json`` is served through ``_store_fakes.FakeShopify`` (httpx.MockTransport) in exactly the node shapes the
  connector's catalog queries ask for, so the scan starts at the real ``/stores/sync`` route;
* ``expected_from_manifest`` is the tester's own reading of docs/rr/broken-store-flows.md (BSF-1..4) against
  Lane D's leak table: every planted leak maps either to one finding or to a by-design miss with its reason.

Repairs are the tester's own edits to ``store.json`` (what a person would change in Shopify admin), not the
generator's ``--repair`` option. Fake data only: no network, no real store, no real person.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from _store_fakes import (CATALOG_SCOPES, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn,
                          write_connections, write_secret)
from store_connector import shopify_models as m
from store_connector.service import StoreService

SERVICE_DIR = Path(__file__).resolve().parents[1]
CLI = SERVICE_DIR / "devtools" / "sandbox_store.py"

# Store reads at fixed times, after every generated order (the generator's orders end before 2026-12-01).
T_BEFORE = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
T_APPLIED = datetime(2026, 12, 2, 9, 0, 0, tzinfo=timezone.utc)
T_AFTER = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
T_LATER = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)

BSF_AGENT = "broken-store-flows-v1"
BSF_DEAD_LINK = "bsf_dead_menu_link"
BSF_EMPTY_COLLECTION = "bsf_empty_collection"
BSF_UNBUYABLE = "bsf_unbuyable_product"
BSF_ZERO_PRICE = "bsf_zero_price_variant"

# By-design misses of broken-store-flows-v1, from docs/rr/broken-store-flows.md (the tester's reading).
BY_DESIGN_MISSES = {
    "menu_item_to_unpublished_collection":
        "Collection publication needs read_publications, which is not requested (BSF-1 false negative LA-01)",
    "collection_lists_unpublished_product":
        "an unpublished ACTIVE product is not live, and a collection's listing of it is not checked (BSF-3 reads "
        "live products only)",
    "requires_selling_plan_without_plan":
        "requiresSellingPlan and sellingPlanGroupsCount are not read; availableForSale is true (no BSF check)",
}

# Three leak mixes (Lane D CLI flags) and at least five seeds per mix.
MIXES: dict[str, list[str]] = {
    "default-one-of-each": [],
    "dead-links-only-x6": ["--leak", "all=0", "--leak", "dead_link=6"],
    "price-and-stock-x3": ["--leak", "all=0", "--leak", "no_purchasable_variant=3",
                           "--leak", "zero_or_missing_price=3"],
}
SEEDS = (11, 202, 3003, 40404, 505050)


def generate(out: Path, seed: int, extra: list[str] | None = None) -> Path:
    """Run Lane D's real CLI. Returns the store directory."""
    cmd = [sys.executable, str(CLI), "generate", "--seed", str(seed), "--out", str(out), *(extra or [])]
    res = subprocess.run(cmd, cwd=SERVICE_DIR, capture_output=True, text=True, timeout=120, check=False)
    assert res.returncode == 0, res.stderr
    return out


def load(store_dir: Path) -> tuple[dict, dict]:
    """(store.json, manifest.json) of a generated store."""
    store = json.loads((store_dir / "store.json").read_text(encoding="utf-8"))
    manifest = json.loads((store_dir / "manifest.json").read_text(encoding="utf-8"))
    return store, manifest


def _num(gid: str) -> str:
    return gid.rsplit("/", 1)[1]


# ---- store.json -> the Shopify node shapes the connector's catalog queries read ---------------------------------

def _variant_node(v: dict) -> dict:
    return {"legacyResourceId": v["legacyResourceId"], "availableForSale": v["availableForSale"],
            "price": v["price"], "inventoryPolicy": v["inventoryPolicy"]}


def _product_node(p: dict) -> dict:
    variants = p["variants"]
    return {"legacyResourceId": p["legacyResourceId"], "handle": p["handle"], "status": p["status"],
            "onlineStoreUrl": p.get("onlineStoreUrl"),
            "variants": {"pageInfo": {"hasNextPage": len(variants) > m.VARIANTS_PER_PRODUCT},
                         "nodes": [_variant_node(v) for v in variants[:m.VARIANTS_PER_PRODUCT]]}}


def _collection_node(c: dict) -> dict:
    # Shopify's productsCount counts every product in the collection, published or not.
    return {"legacyResourceId": c["legacyResourceId"], "handle": c["handle"],
            "productsCount": {"count": len(c["products"]["nodes"]), "precision": "EXACT"}}


def _menu_item(item: dict, depth: int) -> dict:
    node = {"id": item["id"], "title": item["title"], "type": item["type"], "resourceId": item.get("resourceId")}
    if depth < 3:
        node["items"] = [_menu_item(child, depth + 1) for child in item.get("items", [])]
    return node


def shopify_catalog(store: dict) -> dict:
    """What a Shopify Admin API answers for this store (RrProducts / RrCollections / RrMenus node lists)."""
    return {"products": [_product_node(p) for p in store["products"]],
            "collections": [_collection_node(c) for c in store["collections"]],
            "menus": [{"handle": mn["handle"], "items": [_menu_item(i, 1) for i in mn["items"]]}
                      for mn in store["menus"]]}


# ---- a connected store whose content and clock a test can change -------------------------------------------------

@dataclass
class ConnectedStore:
    """One fake store connected to the detection app's real StoreService; ``serve`` swaps what Shopify answers."""

    client_id: str
    shop: str
    fake: FakeShopify
    service: StoreService
    clock: dict = field(default_factory=dict)

    def serve(self, store: dict, at: datetime) -> None:
        """From now on Shopify answers with ``store`` and the service's clock reads ``at``."""
        self.fake.catalogs[self.shop] = shopify_catalog(store)
        self.fake.shops[self.shop] = copy.deepcopy(store["orders"])
        self.clock["now"] = at


def connect(tmp_path: Path, store: dict, *, client_id: str | None = None, shop: str | None = None,
            env_switch: bool = True, conn_switch: bool = True, ledger: MemoryLedger | None = None,
            at: datetime = T_BEFORE) -> ConnectedStore:
    """A StoreService for one fake store, both catalog switches as given (default on)."""
    client_id = client_id or store["client"]["client_id"]
    shop = shop or f"lane-h-{store['seed']}"
    scopes = CATALOG_SCOPES if (env_switch and conn_switch) else ("read_orders",)
    fake = FakeShopify(shops={shop: []}, scopes=scopes, tokens={shop: TOKEN})
    secret_dir = tmp_path / f"secrets-{client_id}"
    secret_dir.mkdir(exist_ok=True)
    c = conn(client_id, shop, write_secret(secret_dir, "token", TOKEN), syncs_per_day=50)
    c["catalog_reads"] = conn_switch
    clock: dict = {"now": at}
    svc = StoreService(connections_file=write_connections(secret_dir, [c]), ledger=ledger or MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                       now=lambda: clock["now"], compliance=AllowCompliance(), catalog_reads_enabled=env_switch)
    cs = ConnectedStore(client_id=client_id, shop=shop, fake=fake, service=svc, clock=clock)
    cs.serve(store, at)
    return cs


# ---- the oracle -------------------------------------------------------------------------------------------------

def _entity(leak: dict, kind: str) -> dict:
    found = [e for e in leak["entities"] if e["type"] == kind]
    assert len(found) == 1, (leak["leak_id"], kind, leak["entities"])
    return found[0]


@dataclass(frozen=True)
class Expected:
    """The oracle for one store: leak id -> (methodology, entity type, entity id), and leak id -> miss reason."""

    found: dict
    missed: dict

    @property
    def keys(self) -> set[tuple[str, str, str]]:
        return set(self.found.values())


def expected_from_manifest(manifest: dict) -> Expected:
    """Map every planted leak to the one finding BSF-1..4 must give, or to a by-design miss with its reason."""
    found, missed = {}, {}
    for leak in manifest["leaks"]:
        kind, sub = leak["kind"], leak["subtype"]
        if sub in BY_DESIGN_MISSES:
            missed[leak["leak_id"]] = BY_DESIGN_MISSES[sub]
        elif kind == "no_purchasable_variant":
            found[leak["leak_id"]] = (BSF_UNBUYABLE, "product",
                                      f"shopify-product-{_num(_entity(leak, 'Product')['id'])}")
        elif kind == "zero_or_missing_price":
            found[leak["leak_id"]] = (BSF_ZERO_PRICE, "product_variant",
                                      f"shopify-variant-{_num(_entity(leak, 'ProductVariant')['id'])}")
        elif sub in ("menu_item_to_deleted_product", "menu_item_to_draft_product"):
            found[leak["leak_id"]] = (BSF_DEAD_LINK, "menu_item",
                                      f"shopify-menu-item-{_num(_entity(leak, 'MenuItem')['id'])}")
        else:
            raise AssertionError(f"leak subtype not in the tester's oracle: {kind}/{sub}")
    return Expected(found=found, missed=missed)


def control_entity_ids(manifest: dict) -> set[str]:
    """Every control entity in the finding id space (none may be named by a finding)."""
    prefix = {"Product": "shopify-product-", "ProductVariant": "shopify-variant-", "MenuItem": "shopify-menu-item-",
              "Collection": "shopify-collection-"}
    return {prefix[e["type"]] + _num(e["id"]) for c in manifest["controls"] for e in c["entities"]}


def finding_keys(findings: list[dict]) -> set[tuple[str, str, str]]:
    return {(f["methodology_id"], f["entity_type"], f["entity_id"]) for f in findings if f["agent_id"] == BSF_AGENT}


# ---- the tester's repairs (what a person would change in Shopify admin) ----------------------------------------

def _product(store: dict, gid: str) -> dict:
    return next(p for p in store["products"] if p["id"] == gid)


def _restock(store: dict, leak: dict) -> None:
    for v in _product(store, _entity(leak, "Product")["id"])["variants"]:
        v["inventoryQuantity"] = 5
        v["availableForSale"] = True


def _reprice(store: dict, leak: dict) -> None:
    vid = _entity(leak, "ProductVariant")["id"]
    v = next(v for p in store["products"] for v in p["variants"] if v["id"] == vid)
    v["price"] = "24.99"


def _drop_menu_item(store: dict, leak: dict) -> None:
    gid = _entity(leak, "MenuItem")["id"]
    for mn in store["menus"]:
        mn["items"] = [i for i in mn["items"] if i["id"] != gid]


def _publish_draft(store: dict, leak: dict) -> None:
    p = _product(store, _entity(leak, "Product")["id"])
    p["status"] = "ACTIVE"
    p["publishedOnOnlineStore"] = True
    p["onlineStoreUrl"] = f"https://{store['shop']['primaryDomainHost']}/products/{p['handle']}"


REPAIRS: dict[str, Callable[[dict, dict], None]] = {
    "single_variant_sold_out": _restock,
    "all_variants_sold_out": _restock,
    "only_variant_zero_price": _reprice,
    "one_of_many_variants_zero_price": _reprice,
    "menu_item_to_deleted_product": _drop_menu_item,
    "menu_item_to_draft_product": _publish_draft,
}


def repaired(store: dict, leak: dict) -> dict:
    """A copy of the store with one planted leak repaired by hand."""
    out = copy.deepcopy(store)
    REPAIRS[leak["subtype"]](out, leak)
    return out


# ---- sanity of the tester's own tools ---------------------------------------------------------------------------

def test_served_nodes_parse_with_the_connectors_own_models(tmp_path):
    store, _ = load(generate(tmp_path / "s", 11))
    cat = shopify_catalog(store)
    for p in cat["products"]:
        m.ProductNode.model_validate_json(json.dumps(p))
    for c in cat["collections"]:
        m.CollectionNode.model_validate_json(json.dumps(c))
    for mn in cat["menus"]:
        m.MenuNode.model_validate_json(json.dumps(mn))


def test_oracle_covers_every_planted_subtype_and_repairs_every_detectable_one(tmp_path):
    _, manifest = load(generate(tmp_path / "s", 202))
    exp = expected_from_manifest(manifest)
    subtypes = {lk["subtype"] for lk in manifest["leaks"]}
    assert len(subtypes) == 9
    assert set(exp.found) | set(exp.missed) == {lk["leak_id"] for lk in manifest["leaks"]}
    assert {lk["subtype"] for lk in manifest["leaks"] if lk["leak_id"] in exp.found} == set(REPAIRS)
