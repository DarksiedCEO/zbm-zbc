"""Made-up scans for the HTML report tests (docs/rr/wiring-lane-reportdoc.md). Fake store, real code: Lane D's store
generator, the real store connector on a fake Shopify, the real detection routes in the order RunFullScan calls them.
``python3 tests/_report_html_fx.py OUT.json`` writes the sample scan. Fake data only, no network."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "src")]
    import conftest  # noqa: F401  (sets the test service token before api is imported)

from fastapi.testclient import TestClient

import api
from _sandbox_admin import admin_catalog, admin_orders, load_store
from _store_fakes import (CATALOG_SCOPES, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn,
                          order, write_connections, write_secret)
from conftest import TEST_SERVICE_TOKEN
from store_connector.service import StoreService

SERVICE_DIR = Path(__file__).resolve().parents[1]
CLIENT = "example-client"
SHOP = "example-made-up-store"
AT = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ORDER_AGENTS = ("affiliate-coupon-extension", "discount-misuse", "abandoned-cart-coverage")
EMPTY_AGENTS = {"renewal-never-triggered": "subscriptions", "server-side-attribution": "events",
                "cross-channel-attribution": "touchpoints", "platform-integration": "statuses",
                "contract-pricing-term-drift": "terms"}


CLEAN_CATALOG = {
    "products": [{"legacyResourceId": "1", "handle": "blue-mug", "status": "ACTIVE",
                  "onlineStoreUrl": "https://example.com/products/blue-mug", "variants": {
                      "pageInfo": {"hasNextPage": False}, "nodes": [{
                          "legacyResourceId": "2", "availableForSale": True, "price": "9.00",
                          "inventoryPolicy": "DENY"}]}}],
    "collections": [], "menus": [{"handle": "main-menu", "items": [{
        "id": "gid://shopify/MenuItem/3", "title": "Mug", "type": "PRODUCT",
        "resourceId": "gid://shopify/Product/1", "items": []}]}]}
QUESTION_OF = {"bsf_dead_menu_link": "dead_links", "bsf_empty_collection": "empty_collections",
               "bsf_unbuyable_product": "unbuyable_products", "bsf_zero_price_variant": "free_items"}


def refit(scan: dict, accounts: list | None = None) -> dict:
    """For a test that changes the findings of a finished scan by hand: the accounts say that number again.
    ``accounts``: for a scan made without any."""
    if accounts is not None:
        scan["accounts"] = accounts
    for a in scan["accounts"]:
        a["found"] = a["listed"] = sum(
            QUESTION_OF.get(f["methodology_id"], {"discount-misuse-v1": "stacked_codes", "failed-payments-v1":
                                                  "unpaid_orders"}.get(f["agent_id"])) == a["question"]
            for f in scan["findings"])
    return scan


def extra_orders(stacked: int = 14) -> list[dict]:
    """Orders with two codes, and payments that never completed."""
    out = [order(100 + i, codes=[code_app("WELCOME10", pct=10.0), code_app("HOLIDAY", amount=f"{4 + i}.50")],
                 created=AT - timedelta(days=2 + i)) for i in range(stacked)]
    out += [order(200 + i, status=s, created=AT - timedelta(days=(3, 10, 11)[i]),
                  lines=[{"sku": f"PAY-{i}", "quantity": 1,
                          "originalUnitPriceSet": {"shopMoney": {"amount": "77.77", "currencyCode": "USD"}}}])
            for i, s in enumerate(("AUTHORIZED", "AUTHORIZED", "PENDING"))]
    out.append(order(300, test=True, created=AT - timedelta(days=5)))
    out.append(order(301, created=AT - timedelta(days=6),
                     extra={"paymentGatewayNames": ["shopify_payments", "gift_card"]}))
    return out


def make_scan(work: Path, monkey, *, orders: list[dict] | None = None, catalog: dict | None = None,
              clean: bool = False, max_orders: int = 0, payments: bool = True, catalog_reads: bool = True) -> dict:
    """One scan result as orchestrator-go answers it. ``monkey``: setattr(obj, name, value). ``clean``: no leak.
    ``max_orders``: the read stops there; ``payments``, ``catalog_reads``: the switches."""
    if catalog is None and not clean:
        out = work / "store"
        done = subprocess.run([sys.executable, "devtools/sandbox_store.py", "generate", "--seed", "4242", "--out",
                               str(out)], cwd=SERVICE_DIR, capture_output=True, text=True, timeout=120, check=False)
        if done.returncode:
            raise RuntimeError(done.stderr)
        store = load_store(out)
        catalog, orders = admin_catalog(store), (admin_orders(store) + extra_orders() if orders is None else orders)
    elif clean:
        catalog, orders = CLEAN_CATALOG, [
            order(i, created=AT - timedelta(days=i)) for i in range(1, 31)]
    fake = FakeShopify(scopes=CATALOG_SCOPES if catalog_reads else ("read_orders",), shops={SHOP: orders or []},
                       tokens={SHOP: TOKEN}, catalogs={SHOP: catalog})
    c = conn(CLIENT, SHOP, write_secret(work, "fake.token", TOKEN))
    c["catalog_reads"] = catalog_reads
    if max_orders:
        c["budget"] = {"max_orders": max_orders, "max_cost_points": 1_000_000}
    service = StoreService(connections_file=write_connections(work, [c]), ledger=MemoryLedger(),
                           transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep,
                           now=lambda: AT, compliance=AllowCompliance(), catalog_reads_enabled=catalog_reads,
                           payment_checks_enabled=payments)
    monkey(api, "STORE", service)
    http = TestClient(api.app, headers=AUTH)
    _post(http, "/stores/sync", {"client_id": CLIENT})
    return scan_held(http, CLIENT)


def _post(http: TestClient, path: str, body: dict) -> dict:
    r = http.post(path, json=body)
    if r.status_code != 200:
        raise RuntimeError(f"{path}: {r.status_code} {r.text[:400]}")
    return r.json()


def scan_held(http: TestClient, client: str) -> dict:
    """What orchestrator-go answers for the snapshot that is held: each check runs when its records are there."""
    snap = _post(http, "/stores/snapshot", {"client_id": client})
    findings, ran, accounts = [], [], []

    def run(agent: str, body: dict) -> None:
        opened = snap.get("accounts", {}).get(f"{agent}-v1")
        with_them = {"accounts": opened} if opened else {}
        said = _post(http, f"/agents/{agent}/detect", {"client_id": client, **body, **with_them})
        findings.extend(said["findings"])
        accounts.extend(said.get("accounts", []))
        ran.append(f"{agent}-v1")

    for agent in ORDER_AGENTS:
        run(agent, {"orders": snap["orders"]})
    for agent, field in EMPTY_AGENTS.items():
        run(agent, {field: [], **({"as_of": snap["coverage"]["taken_at"]} if field == "subscriptions" else {})})
    if "catalog" in snap:
        run("broken-store-flows", {"catalog": snap["catalog"]})
    if "payments" in snap:
        run("failed-payments", {"as_of": snap["coverage"]["taken_at"], "payments": snap["payments"]})
    overlaps = _post(http, "/correlation/overlaps", {"findings": findings}) if findings else {}
    return {"scan_id": "5a" * 16, "client_id": client, "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": snap["coverage"]["taken_at"],
            "findings": findings,
            "overlapping_claims": overlaps, "agents_run": ran, "non_live_data_source": False,
            "ledger_entries_written": len(findings), "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_append_retries": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"],
            **({"accounts": accounts} if accounts else {})}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        Path(sys.argv[1]).write_text(json.dumps(make_scan(Path(tmp), setattr), indent=1), encoding="utf-8")
