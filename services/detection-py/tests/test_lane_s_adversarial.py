"""Lane S (inventory-leaks-v1): independent adversarial tests by the tester (eng-leak-31), Dec 9 2026.

Written against the spec (docs/rr/inventory-leaks.md), the wiring map (docs/rr/wiring-lane-s.md) and the questions
(Q-S1..Q-S8), driven from the real entrypoints: a fake Shopify (no network) -> POST /stores/sync -> POST
/stores/snapshot -> POST /agents/inventory-leaks/detect (and the order agents) -> POST /correlation/overlaps ->
rr_report.build_report / render_markdown. Fake data only (example.com hosts; no real shop, person or stock list). The
builder's tests and fixtures are imported, never edited.

Each defect found is pinned as ``xfail(strict=True)`` with the defect in its reason: the test states the expected
behaviour, so it starts passing (and the strict xfail then fails the run) when the defect is fixed. Findings and
repros: /home/claude/briefs/inventory-findings.md. See a defect fail with ``--runxfail -k <key>``.
"""

from __future__ import annotations

import copy
import json
import random
from collections.abc import Callable
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _inventory_fixtures import InventoryShopify, line, off_fingerprint, vnode
from _store_fakes import NOW, TOKEN, TOKEN_B, AllowCompliance, Clock, MemoryLedger, code_app, conn, order
from _store_fakes import write_connections
from _store_fakes import write_secret
from agents import inventory_leaks as il
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import service as service_mod
from store_connector import shopify_client as sc
from store_connector import shopify_models as m
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from zbm_schema import Finding, compute_finding_id
from zbm_schema.inventory import (INV1, INV2, INV3, INVENTORY_GAP_SPECS, MAX_INVENTORY_RECORDS, MAX_ORDERS_NAMED,
                                  MAX_STOCK, InventoryVariantRecord, Policy)

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/inventory-leaks/detect"
AGENT = il.AGENT_ID
ROW = "Stock-outs and overselling"
HOSTILE = ("=HYPERLINK(\"https://evil.example.com\",\"x\")", "<img src=x onerror=alert(1)>",
           "[click](https://evil.example.com)", "javascript:alert(1)", "| injected | cell |")


# ---- harness: real entrypoints only ------------------------------------------------------------------------------

def _svc(tmp_path: Path, fake: InventoryShopify, conns: list[dict], *, env: bool = True,
         ledger: MemoryLedger | None = None) -> StoreService:
    return StoreService(connections_file=write_connections(tmp_path, conns), ledger=ledger or MemoryLedger(),
                        transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                        compliance=AllowCompliance(), new_sync_id=lambda: "sync-1", inventory_checks_enabled=env)


def _conn(tmp_path: Path, client_id: str = "acme", shop: str = "acme-store", *, flag: bool = True,
          token: str = TOKEN, name: str = "t", **budget: Any) -> dict:
    c = conn(client_id, shop, write_secret(tmp_path, name, token), **budget)
    if flag:
        c["inventory_reads"] = True
    return c


def _store(tmp_path: Path, orders: list, variants: list, **fake_kw: Any) -> tuple[StoreService, InventoryShopify]:
    fake = InventoryShopify(orders=orders, variants=variants, **fake_kw)
    return _svc(tmp_path, fake, [_conn(tmp_path)]), fake


def _snap(svc: StoreService, client_id: str = "acme") -> dict:
    return json.loads(svc.snapshot(client_id))


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _scan(client: TestClient, client_id: str = "acme") -> dict:
    """What orchestrator-go does with a snapshot (docs/rr/wiring-lane-s.md): the order agents on the orders, this
    agent on ``inventory`` when the snapshot carries it, correlation; shaped as the scan JSON rr_report reads."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings: list[dict] = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    if "inventory" in snap:
        r = client.post(ROUTE, json={"client_id": client_id, "inventory": snap["inventory"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "2" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}


def _sync_and_scan(client: TestClient, monkeypatch: pytest.MonkeyPatch, svc: StoreService,
                   client_id: str = "acme") -> dict:
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    return _scan(client, client_id)


def _mine(scan: dict) -> dict[str, dict]:
    return {f["entity_id"]: f for f in scan["findings"] if f["agent_id"] == AGENT}


def _row_md(md: str) -> str:
    return next(x for x in md.splitlines() if x.startswith(f"| {ROW} |"))


def _rec(n: int = 1, **kw: Any) -> dict:
    base = {"variant_id": f"shopify-variant-{n}", "product_id": f"shopify-product-{n}", "on_sale_online": True,
            "available_for_sale": False, "policy": "DENY", "available": 0, "incoming": 0, "in_collection": True,
            "orders_in_window": 0, "units_in_window": 0, "order_ids": []}
    return {**base, **kw}


# ---- 1. no figure, ever --------------------------------------------------------------------------------------------

def test_no_figure_on_any_route_finding_random_records(client):
    """Random legal records through the real route: every finding UNKNOWN, no amount, no "$" anywhere it writes."""
    rnd = random.Random(31)
    for _ in range(40):
        recs = []
        for n in range(1, rnd.randint(2, 30)):
            orders = rnd.choice([0, 0, 1, 3, 14])
            recs.append(_rec(n, on_sale_online=rnd.random() < .7, available_for_sale=rnd.random() < .3,
                             policy=rnd.choice(["DENY", "CONTINUE", "UNKNOWN"]),
                             available=rnd.choice([None, -MAX_STOCK, -3, 0, 1, MAX_STOCK]),
                             incoming=rnd.choice([None, 0, 5]), in_collection=rnd.random() < .5,
                             orders_in_window=orders, units_in_window=orders * rnd.randint(1, 4),
                             order_ids=[f"shopify-order-{10**19 + k}" for k in range(min(orders, 10))]))
        r = client.post(ROUTE, json={"client_id": "acme", "inventory": {"variants": recs}}, headers=AUTH)
        assert r.status_code == 200, r.text
        for f in r.json()["findings"]:
            assert f["recoverable_value"] is None and f["evidence_class"] == "UNKNOWN"
            assert "$" not in f["cause_description"] and "$" not in f["methodology"]
            assert "USD" not in f["cause_description"] and "dollar figure" in f["cause_description"].lower()
            assert hallucination_check(Finding.model_validate(f)) is None


def test_report_never_shows_a_figure_or_projection_for_inventory(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, available=-4), vnode(2, 12, available=0, in_collection=True),
                vnode(3, 13, available=0, policy="CONTINUE", incoming=[0, 0])]
    orders = [order(i, created=NOW - timedelta(days=i), lines=[line(1, 2)]) for i in range(1, 30)]
    svc, _ = _store(tmp_path, orders, variants)
    scan = _sync_and_scan(client, monkeypatch, svc)
    rep = rr_report.build_report(scan)
    assert rep["window_days"] and rep["window_days"] >= rr_report.MIN_PROJECTION_WINDOW_DAYS   # a projection could run
    assert not [p for p in rep["projections"] if p["agent_id"] == AGENT]
    md = rr_report.render_markdown(rep)
    assert _row_md(md) == f"| {ROW} | yes | 3 | — | — | — |"
    for section in md.split("### ")[1:]:
        if section.startswith(ROW):
            assert "$" not in section and "est." not in section and "**no dollar figure**" in section
    # a figure smuggled onto an inventory finding refuses the whole report (fail closed)
    f = next(x for x in scan["findings"] if x["agent_id"] == AGENT)
    f["recoverable_value"] = {"amount_usd": "0.00", "classification": "OBSERVED", "confidence": "high"}
    f["evidence_class"] = "OBSERVED"
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan)


# ---- 2. covered only when something was judged --------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason=(
    "INV-T1 (Medium): 'covered: yes, 0 findings' when no rule could judge any variant. Every tracked variant came "
    "back with inventoryQuantity null and policy DENY (or unknown): INV-1/INV-2 need the count, INV-3 needs CONTINUE, "
    "so nothing was judged, yet variants_judged counts them and coverage_entry says covered; the report row reads "
    "'yes | 0' (same class as Lane R MRG-T1)."))
@pytest.mark.parametrize("policy", ["DENY", "SOMETHING_NEW"])
def test_nothing_judgeable_is_not_a_clean_yes(tmp_path, client, monkeypatch, policy):
    variants = [vnode(n, 100 + n, available=None, policy=policy, in_collection=True) for n in range(1, 6)]
    orders = [order(i, lines=[line(1 + i % 5, 1)]) for i in range(1, 6)]
    svc, _ = _store(tmp_path, orders, variants)
    scan = _sync_and_scan(client, monkeypatch, svc)
    assert scan["store_coverage"]["inventory"]["variants_quantity_missing"] == 5          # disclosed as a gap ...
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert scan["store_coverage"]["agents"][AGENT]["covered"] is False                    # ... but not a clean yes
    assert "| yes |" not in _row_md(md)


def test_nothing_tracked_or_empty_store_is_not_covered(tmp_path, client, monkeypatch):
    svc, _ = _store(tmp_path, [order(1, lines=[line(1, 1)])], [vnode(1, 11, available=-1, tracked=False)])
    md = rr_report.render_markdown(rr_report.build_report(_sync_and_scan(client, monkeypatch, svc)))
    assert _row_md(md).startswith(f"| {ROW} | NOT COVERED — ") and "no finding does not mean no leak" in md


# ---- 3. odd / missing / duplicate variant and line entries ---------------------------------------------------------

@pytest.mark.xfail(strict=True, reason=(
    "INV-T2 (Medium): a variant entry WITHOUT the product's onlineStoreUrl key is accepted as null (the field has a "
    "default), read as 'not on sale online' with no gap counter: an out-of-stock variant in a collection gives no "
    "INV-1 and the check reports a clean 'covered'. The spec says a missing field makes the entry "
    "variants_bad_record (missing key read as null: Lane R MRG-T2)."))
def test_missing_online_store_url_key_is_not_read_as_unpublished(tmp_path):
    v = vnode(1, 11, available=0, in_collection=True)
    del v["product"]["onlineStoreUrl"]
    svc, _ = _store(tmp_path, [order(1, lines=[line(1, 1)])], [v, vnode(2, 12, available=4)])
    svc.sync("acme")
    c = _snap(svc)["coverage"]["inventory"]
    assert c.get("variants_bad_record") == 1


@pytest.mark.xfail(strict=True, reason=(
    "INV-T2b (Low): a variant entry WITHOUT the inventoryQuantity key is accepted as null (default None) and counted "
    "variants_quantity_missing ('came back with no stock count') instead of variants_bad_record as the spec says for "
    "a missing field; a query that lost the selection would read as 'Shopify has no count'."))
def test_missing_inventory_quantity_key_is_a_bad_record(tmp_path):
    v = vnode(1, 11, available=-3)
    del v["inventoryQuantity"]
    svc, _ = _store(tmp_path, [], [v, vnode(2, 12, available=4)])
    svc.sync("acme")
    c = _snap(svc)["coverage"]["inventory"]
    assert c.get("variants_bad_record") == 1 and "variants_quantity_missing" not in c


@pytest.mark.parametrize("drop", ["availableForSale", "inventoryPolicy", "inventoryItem", "product"])
def test_other_missing_variant_keys_are_bad_records_and_cost_only_themselves(tmp_path, drop):
    bad = vnode(1, 11, available=-2)
    del bad[drop]
    svc, _ = _store(tmp_path, [], [vnode(5, 15, available=-1), bad, vnode(6, 16, available=-1)])
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["coverage"]["inventory"]["variants_bad_record"] == 1
    assert [r["variant_id"] for r in snap["inventory"]["variants"]] == ["shopify-variant-5", "shopify-variant-6"]


def test_a_duplicate_variant_in_the_middle_does_not_drop_later_records(tmp_path):
    vs = [vnode(1, 11, available=-1), vnode(2, 12, available=-1), vnode(1, 11, available=-1),
          vnode(3, 13, available=-1), vnode(4, 14, available=-1)]
    svc, _ = _store(tmp_path, [], vs)
    svc.sync("acme")
    snap = _snap(svc)
    assert [r["variant_id"] for r in snap["inventory"]["variants"]] == [f"shopify-variant-{n}" for n in (1, 2, 3, 4)]


@pytest.mark.xfail(strict=True, reason=(
    "INV-T6 (Low): variants_read counts every copy of a variant the read returned twice (e.g. on two pages), so the "
    "client report says '5 variants' for 4 distinct ones; the duplicate is not disclosed anywhere either."))
def test_variants_read_counts_distinct_variants(tmp_path):
    vs = [vnode(1, 11, available=-1), vnode(2, 12, available=-1), vnode(1, 11, available=-1),
          vnode(3, 13, available=-1), vnode(4, 14, available=-1)]
    svc, _ = _store(tmp_path, [], vs)
    svc.sync("acme")
    assert _snap(svc)["coverage"]["inventory"]["variants_read"] == 4


def test_duplicate_and_odd_orders_in_the_middle_keep_later_orders(tmp_path):
    o2 = order(2, lines=[line(1, 1)])
    odd = order(3, lines=[line(1, 5, raw_variant={"legacyResourceId": "1", "title": HOSTILE[1]}), line(1, 2)])
    orders = [order(1, lines=[line(1, 1)]), o2, copy.deepcopy(o2), odd, order(4, lines=[line(1, 3)])]
    svc, _ = _store(tmp_path, orders, [vnode(1, 11, available=-2)])
    svc.sync("acme")
    snap = _snap(svc)
    rec = snap["inventory"]["variants"][0]
    assert rec["orders_in_window"] == 4 and rec["units_in_window"] == 1 + 1 + 2 + 3
    assert snap["coverage"]["inventory"]["lines_variant_unreadable"] == 1
    assert snap["coverage"]["inventory"]["orders_read"] == 4
    assert HOSTILE[1] not in svc.snapshot("acme").decode()


def test_line_variant_dropped_from_every_answer_is_unreadable_never_none(tmp_path, client, monkeypatch):
    """Q-S6 / MRG-T2 at store level: if the variant selection is lost (merge with Lane R), every line is counted
    unreadable (a gap disabling INV-1/INV-2's sales part), never 'custom item'; stock-only judgement still runs."""
    orders = [order(i, lines=[line(1, 1), line(2, 2)]) for i in range(1, 4)]
    for o in orders:
        for li in o["lineItems"]["nodes"]:
            del li["variant"]
    svc, _ = _store(tmp_path, orders, [vnode(1, 11, available=-2), vnode(2, 12, available=4)])
    scan = _sync_and_scan(client, monkeypatch, svc)
    c = scan["store_coverage"]["inventory"]
    assert c["lines_variant_unreadable"] == 6 and c["lines_no_variant"] == 0
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "6 order lines came back with a variant we could not read" in md
    assert _mine(scan)["shopify-variant-1"]["methodology_id"] == INV2


# ---- 4. failed / truncated / malformed variant reads ----------------------------------------------------------------

def _two_pages(first_page_ok: Callable, second: Any) -> Callable:
    def pages(i: int, v: dict) -> Any:
        return first_page_ok(i, v) if i == 0 else second
    return pages


@pytest.mark.parametrize("second", [
    None,                                                                      # data.productVariants null
    {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [vnode(9, 19)] * 3},   # more nodes than asked
    {"pageInfo": {"hasNextPage": True, "endCursor": "c:2"}, "nodes": [vnode(9, 19)]},       # cursor does not advance
    {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": {"0": vnode(9, 19)}},  # nodes not a list
])
def test_a_malformed_second_page_keeps_orders_and_is_not_covered(tmp_path, client, monkeypatch, second):
    monkeypatch.setattr(m, "INVENTORY_VARIANTS_PAGE_SIZE", 2)
    vs = [vnode(1, 11, available=-1), vnode(2, 12, available=-1), vnode(3, 13, available=-1)]
    svc, fake = _store(tmp_path, [order(1, lines=[line(1, 1)])], vs)

    def first(i: int, v: dict) -> dict:
        return {"pageInfo": {"hasNextPage": True, "endCursor": "c:2"}, "nodes": vs[:2]}
    fake.variant_pages = _two_pages(first, second)
    scan = _sync_and_scan(client, monkeypatch, svc)
    assert scan["store_coverage"]["inventory"] == {"read_failed": "STORE_RESPONSE_INVALID"}
    assert _mine(scan) == {}                                       # nothing from page one is kept
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert _row_md(md).startswith(f"| {ROW} | NOT COVERED — ") and "1 orders read" in md


@pytest.mark.parametrize("code", ["THROTTLED", "INTERNAL_SERVER_ERROR", "ACCESS_DENIED"])
def test_variant_read_errors_never_fail_the_orders_sync(tmp_path, code):
    svc, fake = _store(tmp_path, [order(1, lines=[line(1, 1)])], [vnode(1, 11, available=-1)],
                       variant_errors=[code] * 20)
    out = svc.sync("acme")
    snap = _snap(svc)
    assert out["snapshot_id"] == snap["snapshot_id"] and len(snap["orders"]) == 1
    assert snap["coverage"]["agents"][AGENT]["covered"] is False and snap["inventory"] == {"variants": []}


def test_exactly_the_variant_cap_read_to_its_end_is_not_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MAX_INVENTORY_VARIANTS", 4)
    monkeypatch.setattr(m, "INVENTORY_VARIANTS_PAGE_SIZE", 2)
    svc, _ = _store(tmp_path, [], [vnode(n, 10 + n, available=-1) for n in range(1, 5)])
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["coverage"]["inventory"]["variants_truncated_by"] is None
    assert snap["coverage"]["agents"][AGENT]["covered"] is True and len(snap["inventory"]["variants"]) == 4


def test_one_more_than_the_cap_is_truncated_not_covered(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MAX_INVENTORY_VARIANTS", 4)
    monkeypatch.setattr(m, "INVENTORY_VARIANTS_PAGE_SIZE", 2)
    svc, _ = _store(tmp_path, [], [vnode(n, 10 + n, available=-1) for n in range(1, 6)])
    svc.sync("acme")
    c = _snap(svc)["coverage"]
    assert c["inventory"]["variants_truncated_by"] == "max_variants" and c["agents"][AGENT]["covered"] is False


@pytest.mark.xfail(strict=True, reason=(
    "INV-T7 (Low): turning inventory reads on can fail the WHOLE sync. The inventory records go into the same "
    "snapshot body as the orders and the 7 MiB MAX_SNAPSHOT_BYTES check raises STORE_SNAPSHOT_TOO_LARGE, so a store "
    "whose orders fit with the switch off loses every order check (no snapshot) with it on; the spec says a variant "
    "read never fails the orders sync. Up to ~0.6 MB of records (1,000 x 10 order ids) can be added."))
def test_inventory_records_never_make_the_orders_sync_fail(tmp_path, monkeypatch):
    orders = [order(i, lines=[line(9, 1)]) for i in range(1, 20)]
    variants = [vnode(100 + i, 500 + i, available=-1) for i in range(150)]
    fake_off = InventoryShopify(orders=orders, variants=variants, scopes=("read_orders",))
    off = _svc(tmp_path, fake_off, [_conn(tmp_path, flag=False)])
    off.sync("acme")
    monkeypatch.setattr(service_mod, "MAX_SNAPSHOT_BYTES", len(off.snapshot("acme")) + 64)
    off2 = _svc(tmp_path, InventoryShopify(orders=orders, variants=variants, scopes=("read_orders",)),
                [_conn(tmp_path, flag=False)])
    off2.sync("acme")                                             # the orders alone fit
    on, _ = _store(tmp_path, orders, variants)
    on.sync("acme")                                               # raises STORE_SNAPSHOT_TOO_LARGE today
    snap = _snap(on)
    assert len(snap["orders"]) == 19 and snap["coverage"]["agents"][AGENT]["covered"] is False


def test_worst_case_inventory_bytes_measured():
    """Records the size INV-T7 is about: the largest legal InventoryInput, compact JSON."""
    big = 10**19
    rec = {"variant_id": f"shopify-variant-{big}", "product_id": f"shopify-product-{big}", "on_sale_online": False,
           "available_for_sale": False, "policy": "CONTINUE", "available": -MAX_STOCK, "incoming": MAX_STOCK,
           "in_collection": False, "orders_in_window": 10**6, "units_in_window": 10**15,
           "order_ids": [f"shopify-order-{big + k}" for k in range(MAX_ORDERS_NAMED)]}
    InventoryVariantRecord.model_validate_json(json.dumps(rec))
    size = len(json.dumps({"variants": [rec] * MAX_INVENTORY_RECORDS}, separators=(",", ":")))
    assert 500_000 < size < service_mod.MAX_SNAPSHOT_BYTES


# ---- 5. finding id stability across daily reads ----------------------------------------------------------------------

def test_finding_id_is_stable_as_stock_changes_day_to_day(tmp_path, client, monkeypatch):
    days = [  # (variant 1 stock, its orders) -> expected methodology for variant 1
        (0, [order(1, lines=[line(1, 1)])], INV1),
        (-2, [order(2, created=NOW + timedelta(days=1), lines=[line(1, 3)]), order(1, lines=[line(1, 1)])],
         "inv_oversold_and_out"),
        (5, [order(2, created=NOW + timedelta(days=1), lines=[line(1, 3)])], None),
        (-1, [order(3, created=NOW + timedelta(days=3), lines=[line(1, 1)])], "inv_oversold_and_out"),
    ]
    ids, snaps = set(), set()
    for k, (stock, orders, want) in enumerate(days):
        d = tmp_path / f"d{k}"
        d.mkdir()
        svc, _ = _store(d, orders, [vnode(1, 11, available=stock), vnode(2, 12, available=-1)])
        scan = _sync_and_scan(client, monkeypatch, svc)
        mine = _mine(scan)
        snaps.add(scan["store_snapshot_id"])
        assert mine["shopify-variant-2"]["finding_id"] == compute_finding_id(
            "acme", AGENT, "product_variant", "shopify-variant-2", None)
        if want is None:
            assert "shopify-variant-1" not in mine
            continue
        assert mine["shopify-variant-1"]["methodology_id"] == want
        ids.add(mine["shopify-variant-1"]["finding_id"])
    assert len(ids) == 1 and len(snaps) == 4


def test_replay_with_shopify_returning_variants_in_another_order(tmp_path, client, monkeypatch):
    vs = [vnode(n, 10 + n, available=-n, in_collection=bool(n % 2)) for n in range(1, 8)]
    orders = [order(i, lines=[line(1 + i % 7, i)]) for i in range(1, 9)]
    got = []
    for k, perm in enumerate((vs, list(reversed(vs)), vs)):
        d = tmp_path / f"r{k}"
        d.mkdir()
        svc, _ = _store(d, orders, perm)
        scan = _sync_and_scan(client, monkeypatch, svc)
        got.append((scan["store_snapshot_id"],
                    sorted((f["finding_id"], f["methodology_id"], f["cause_description"]) for f in scan["findings"])))
    assert got[0] == got[2]                                    # a true replay: same snapshot id and findings
    assert got[0][1] == got[1][1]                              # read order never changes ids or causes


# ---- 6. INV-2 order naming -----------------------------------------------------------------------------------------

def test_inv2_names_ten_newest_across_offsets_with_ties_and_counts_the_rest(tmp_path, client, monkeypatch):
    orders = []
    for i in range(1, 26):
        created = NOW - timedelta(hours=i)
        zone = timezone(timedelta(hours=(-8, 0, 14)[i % 3]))
        orders.append(order(i, created=created.astimezone(zone), lines=[line(1, 1)]))
    # a tie at the newest instant: the larger id first
    orders.append(order(40, created=NOW - timedelta(minutes=30), lines=[line(1, 2)]))
    orders.append(order(30, created=(NOW - timedelta(minutes=30)).astimezone(timezone(timedelta(hours=5))),
                        lines=[line(1, 1)]))
    random.Random(7).shuffle(orders)
    svc, _ = _store(tmp_path, orders, [vnode(1, 11, available=-6, published=False)])
    scan = _sync_and_scan(client, monkeypatch, svc)
    f = _mine(scan)["shopify-variant-1"]
    assert f["methodology_id"] == INV2
    want = ["shopify-order-5040", "shopify-order-5030"] + [f"shopify-order-{5000 + i}" for i in range(1, 9)]
    cause = f["cause_description"]
    assert f"27 orders of the read window included it (28 units), newest first: {', '.join(want)} and 17 more." \
        in cause
    assert "6 units more were sold than the store had" in cause
    assert "the read does not show which orders took them" in cause
    for o in want:                                             # never says which order took the missing units
        assert f"{o} took" not in cause and f"{o} oversold" not in cause
    assert "oversold order" not in cause.lower()


def test_inv2_with_no_order_in_the_window_records_wording(client):
    """Behaviour recorded (not a defect pin): with no order of the window, the INV-2 cause still says units 'were
    sold' past zero; the read cannot tell a sale from a stock adjustment (spec false positive). See findings."""
    r = client.post(ROUTE, json={"client_id": "acme", "inventory": {"variants": [
        _rec(1, on_sale_online=False, available=-3, in_collection=False)]}}, headers=AUTH)
    cause = r.json()["findings"][0]["cause_description"]
    assert "3 units more were sold than the store had" in cause and "No order of the read window included it." in cause


# ---- 7. INV-3 scope (Q-S3), multi-location incoming, policies ------------------------------------------------------

def test_q_s3_inv3_fires_with_plenty_on_hand(tmp_path):
    """Q-S3 recorded: INV-3 names a CONTINUE variant with 500 units on hand and nothing incoming."""
    svc, _ = _store(tmp_path, [], [vnode(1, 11, available=500, policy="CONTINUE", incoming=[0, 0, 0])])
    svc.sync("acme")
    recs = _snap(svc)["inventory"]["variants"]
    assert [r["variant_id"] for r in recs] == ["shopify-variant-1"]
    f = il.detect([InventoryVariantRecord.model_validate_json(json.dumps(recs[0]))], client_id="acme")[0]
    assert f.methodology_id == INV3 and "available stock 500." in f.cause_description


@pytest.mark.parametrize("incoming,more,fires,unread", [
    ([0] * 10, False, True, 0),           # ten locations, all read, nothing on the way
    ([0, 0, 0, 1], False, False, 0),      # one unit on the way at the fourth location
    ([0] * 10, True, False, 1),           # more than ten locations: unknown, counted
    ([0, -1], False, False, 1),           # an odd level answer: unknown, counted
])
def test_inv3_incoming_sums_every_location(tmp_path, incoming, more, fires, unread):
    svc, _ = _store(tmp_path, [], [vnode(1, 11, available=0, policy="CONTINUE", incoming=incoming, more_levels=more),
                                   vnode(2, 12, available=-1)])
    svc.sync("acme")
    snap = _snap(svc)
    ids = [r["variant_id"] for r in snap["inventory"]["variants"]]
    assert ("shopify-variant-1" in ids) is fires
    assert snap["coverage"]["inventory"].get("variants_incoming_unread", 0) == unread


def test_a_level_with_no_or_two_quantities_is_unread(tmp_path):
    a = vnode(1, 11, available=0, policy="CONTINUE")
    a["inventoryItem"]["inventoryLevels"]["nodes"] = [{"quantities": []}]
    b = vnode(2, 12, available=0, policy="CONTINUE")
    b["inventoryItem"]["inventoryLevels"]["nodes"] = [{"quantities": [{"quantity": 0}, {"quantity": 0}]}]
    svc, _ = _store(tmp_path, [], [a, b, vnode(3, 13, available=-1)])
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["coverage"]["inventory"]["variants_incoming_unread"] == 2
    assert [r["variant_id"] for r in snap["inventory"]["variants"]] == ["shopify-variant-3"]


@pytest.mark.xfail(strict=True, reason=(
    "INV-T5 (Low): a CONTINUE variant whose inventory item has NO inventory level (stocked at no location) gets "
    "incoming 0 (an empty sum) and INV-3 says 'no units on the way to any location'; with no location read, stock on "
    "the way is unknown, not zero (spec: 'every location read is 0 (all locations read)')."))
def test_inv3_with_no_location_is_not_nothing_on_the_way(tmp_path):
    svc, _ = _store(tmp_path, [], [vnode(1, 11, available=0, policy="CONTINUE", incoming=[]),
                                   vnode(2, 12, available=-1)])
    svc.sync("acme")
    snap = _snap(svc)
    assert "shopify-variant-1" not in [r["variant_id"] for r in snap["inventory"]["variants"]]


@pytest.mark.xfail(strict=True, reason=(
    "INV-T3 (Low): stock on the way summed over locations above MAX_STOCK (10**9; each level may hold up to 10**9) "
    "fails the record model, so the WHOLE variant is dropped as variants_bad_record ('came back in a form we could not "
    "read'): its INV-1/INV-2 judgement (here: 3 units sold below zero under DENY) is lost although every value Shopify "
    "sent was legal. Expected: incoming unknown (counted) and INV-1/INV-2 still judged."))
def test_huge_incoming_sum_does_not_drop_the_variant(tmp_path):
    svc, _ = _store(tmp_path, [], [vnode(1, 11, available=-3, incoming=[10**9, 10**9])])
    svc.sync("acme")
    assert [r["variant_id"] for r in _snap(svc)["inventory"]["variants"]] == ["shopify-variant-1"]


@pytest.mark.parametrize("policy,kept,unknown", [
    ("DENY", True, 0), ("CONTINUE", False, 0), ("BRAND_NEW_VALUE", True, 1), ("UNKNOWN", True, 1),
])
def test_policy_values_oversold(tmp_path, policy, kept, unknown):
    svc, _ = _store(tmp_path, [], [vnode(1, 11, available=-2, policy=policy, published=False)])
    svc.sync("acme")
    snap = _snap(svc)
    assert bool(snap["inventory"]["variants"]) is kept
    assert snap["coverage"]["inventory"].get("variants_policy_unknown", 0) == unknown


@pytest.mark.parametrize("policy", ["deny", "Continue", "", "CONTINUE ", " DENY", "DENY\n", HOSTILE[1], 7, None])
def test_odd_policy_text_is_a_bad_record_never_echoed(tmp_path, policy):
    v = vnode(1, 11, available=-2)
    v["inventoryPolicy"] = policy
    svc, _ = _store(tmp_path, [], [v, vnode(2, 12, available=-1)])
    out = svc.sync("acme")
    snap = _snap(svc)
    assert snap["coverage"]["inventory"]["variants_bad_record"] == 1
    assert [r["variant_id"] for r in snap["inventory"]["variants"]] == ["shopify-variant-2"]
    if policy == HOSTILE[1]:
        assert policy not in svc.snapshot("acme").decode() + json.dumps(out) + json.dumps(svc.status("acme"))


@pytest.mark.xfail(strict=True, reason=(
    "INV-T4 (Low): a product status this version does not know (e.g. 'UNLISTED') silently means 'not on sale "
    "online': INV-1 and INV-3 are skipped for the variant with no gap counter and the check reports a clean "
    "'covered', unlike an unknown selling policy, which is counted (variants_policy_unknown). Spec: items no rule "
    "could judge inside a complete read are never silent."))
def test_unknown_product_status_is_disclosed(tmp_path):
    svc, _ = _store(tmp_path, [order(1, lines=[line(1, 1)])],
                    [vnode(1, 11, available=0, in_collection=True, status="UNLISTED"), vnode(2, 12, available=3)])
    svc.sync("acme")
    c = _snap(svc)["coverage"]["inventory"]
    assert any(c.get(k) for k in INVENTORY_GAP_SPECS)


# ---- 8. two clients, switch off, report escaping -------------------------------------------------------------------

def test_two_clients_both_on_same_variant_ids_isolated(tmp_path, client, monkeypatch):
    vs = [vnode(1, 11, available=-2), vnode(2, 12, available=0, in_collection=True)]
    fake = InventoryShopify(shops={"acme-store": [order(1, lines=[line(1, 1)])],
                                   "bravo-store": [order(1, lines=[line(1, 4)])]},
                            orders=None, variants={"acme-store": vs, "bravo-store": copy.deepcopy(vs)},
                            tokens={"acme-store": TOKEN, "bravo-store": TOKEN_B})
    svc = _svc(tmp_path, fake, [_conn(tmp_path), _conn(tmp_path, "bravo", "bravo-store", token=TOKEN_B, name="tb")])
    a = _sync_and_scan(client, monkeypatch, svc, "acme")
    fake.variant_errors = ["ACCESS_DENIED"] * 10                  # bravo's variant read fails
    b = _sync_and_scan(client, monkeypatch, svc, "bravo")
    assert set(_mine(a)) == {"shopify-variant-1", "shopify-variant-2"} and _mine(b) == {}
    assert a["store_coverage"]["agents"][AGENT]["covered"] is True
    assert b["store_coverage"]["agents"][AGENT]["covered"] is False
    assert _snap(svc, "acme")["inventory"]["variants"][0]["units_in_window"] == 1      # never bravo's 4 units
    both = {(f["client_id"], f["finding_id"]) for f in a["findings"]}
    assert len({fid for _, fid in both}) == len(both) and {c for c, _ in both} == {"acme"}
    assert compute_finding_id("acme", AGENT, "product_variant", "shopify-variant-1", None) != compute_finding_id(
        "bravo", AGENT, "product_variant", "shopify-variant-1", None)


def _adversarial_store() -> tuple[list, list]:
    vs = [vnode(1, 11, available=-2), vnode(2, 12, available=0, policy="CONTINUE", incoming=[0, 0]),
          vnode(3, 13, available=0, in_collection=True), {"weird": HOSTILE[0]}, vnode(4, 14, policy="NEW_THING")]
    orders = [order(1, lines=[line(1, 1, sku=HOSTILE[0])]), order(2, test=True, lines=[line(3, 1)]),
              order(3, lines=[line(None, 2)])]
    return orders, vs


@pytest.mark.parametrize("env,flag", [(False, False), (False, True), (True, False)])
def test_every_off_mode_is_identical_on_an_adversarial_store(tmp_path, env, flag):
    """The builder pins the planted store against main; here the three off modes must give the same bytes as each
    other on a different, hostile store (sync, snapshot, status, ledger, queries)."""
    orders, vs = _adversarial_store()

    def fp(d: Path, e: bool, fl: bool) -> dict:
        fake = InventoryShopify(orders=orders, variants=vs, scopes=("read_orders",))
        ledger = MemoryLedger()
        svc = _svc(d, fake, [_conn(d, flag=fl)], env=e, ledger=ledger)
        out = svc.sync("acme")
        return {"sync": out, "snapshot": svc.snapshot("acme"), "status": svc.status("acme"),
                "ledger": ledger.events, "queries": [b["query"] for b in fake.graphql_bodies],
                "variant_queries": fake.variant_queries}
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    ref = fp(tmp_path / "a", False, False)
    got = fp(tmp_path / "b", env, flag)
    assert json.dumps(got, sort_keys=True, default=str) == json.dumps(ref, sort_keys=True, default=str)
    assert got["variant_queries"] == 0 and got["queries"] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]


def test_builder_off_pin_is_not_trivially_equal(tmp_path):
    """The off fingerprint must move when the off path's output moves (a guard against a pin that hashes nothing)."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = off_fingerprint(tmp_path / "a", StoreService, service_kw={}, flag=False)

    class Drifted(StoreService):
        def status(self, client_id: str) -> dict:
            return {**super().status(client_id), "inventory_checks": False}
    b = off_fingerprint(tmp_path / "b", Drifted, service_kw={}, flag=False)
    assert a["status"] != b["status"] and a["snapshot"] == b["snapshot"]


def test_hostile_store_text_never_reaches_inventory_records_or_report(tmp_path, client, monkeypatch):
    orders, vs = _adversarial_store()
    vs[2]["product"]["onlineStoreUrl"] = HOSTILE[3]
    vs[2]["product"]["collections"]["nodes"] = [{"id": HOSTILE[2]}]
    svc, _ = _store(tmp_path, orders, vs)
    scan = _sync_and_scan(client, monkeypatch, svc)
    snap = _snap(svc)
    inv_text = json.dumps(snap["inventory"]) + json.dumps(snap["coverage"]["inventory"]) \
        + json.dumps(snap["coverage"]["agents"][AGENT]) + json.dumps(list(_mine(scan).values()))
    md = rr_report.render_markdown(rr_report.build_report(scan))
    inv_md = "\n".join(x for x in md.splitlines() if "inventory" in x.lower() or "variant" in x.lower())
    for bad in HOSTILE:
        assert bad not in inv_text and bad not in inv_md, bad
    assert snap["coverage"]["inventory"]["variants_bad_record"] == 1


def test_report_counts_with_hostile_keys_are_disclosed_not_echoed(tmp_path, client, monkeypatch):
    svc, _ = _store(tmp_path, [], [vnode(1, 11, available=-1)])
    scan = _sync_and_scan(client, monkeypatch, svc)
    scan["store_coverage"]["inventory"][HOSTILE[2]] = 3
    scan["store_coverage"]["inventory"]["variants_new_gap"] = HOSTILE[0]
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "2 other read gaps were reported that this version does not recognise" in md
    assert HOSTILE[0] not in md and HOSTILE[2] not in md
    for bad in (1.5, -1, True, "3", None):
        s = copy.deepcopy(scan)
        s["store_coverage"]["inventory"]["variants_bad_record"] = bad
        with pytest.raises(rr_report.ReportInputError):
            rr_report.build_report(s)


# ---- 9. overlaps: Lane R (Q-S6) and Lane A (Q-S5) ------------------------------------------------------------------

def test_q_s6_inventory_scope_set_is_the_lane_r_set_and_write_refused_first():
    """Q-S6: Lane R asks for exactly read_products + read_inventory too, so one union is the same set; a write scope
    is still refused before anything else with the switch on."""
    assert sc.INVENTORY_SCOPES == {"read_products", "read_inventory"}
    sc.check_scopes({"read_orders", "read_all_orders", "read_products", "read_inventory"}, inventory=True)
    for extra in ("write_products", "write_inventory", "write_orders"):
        with pytest.raises(StoreError) as e:
            sc.check_scopes({"read_orders", "read_products", "read_inventory", extra, "read_customers"},
                            inventory=True)
        assert e.value.code == "STORE_TOKEN_HAS_WRITE_SCOPE"
    for granted in ({"read_orders", "read_products", "read_inventory", "read_locations"},
                    {"read_orders", "read_products", "read_inventory", "read_customers"}):
        with pytest.raises(StoreError) as e:
            sc.check_scopes(granted, inventory=True)
        assert e.value.code == "STORE_TOKEN_EXCESS_SCOPE"


def test_q_s5_lane_a_and_inventory_on_one_variant_are_marked_do_not_add(tmp_path, client, monkeypatch):
    svc, _ = _store(tmp_path, [order(1, lines=[line(1, 1)])], [vnode(1, 11, available=0, in_collection=True)])
    scan = _sync_and_scan(client, monkeypatch, svc)
    mine = _mine(scan)["shopify-variant-1"]
    lane_a = {**mine, "agent_id": "broken-store-flows-v1", "methodology_id": "sold_out_linked",
              "finding_id": compute_finding_id("acme", "broken-store-flows-v1", "product_variant",
                                               "shopify-variant-1", None)}
    scan["findings"].append(lane_a)
    scan["overlapping_claims"] = client.post("/correlation/overlaps", json={"findings": scan["findings"]},
                                             headers=AUTH).json()
    assert list(scan["overlapping_claims"]) == ["acme|product_variant|shopify-variant-1"]
    scan["store_coverage"]["agents"]["broken-store-flows-v1"] = {"covered": True, "why": "fake Lane A row"}
    rep = rr_report.build_report(scan)
    flagged = [r for r in rep["findings"] if r["entity_id"] == "shopify-variant-1"]
    assert len(flagged) == 2 and all(r["also_claimed_by_another_agent"] for r in flagged)
    assert all(r["amount_usd"] is None for r in flagged)


def test_inventory_variant_and_order_findings_never_pair(tmp_path, client, monkeypatch):
    """A variant id and an order id with the same digits are different entities: no false 'do not add'."""
    o = order(1, codes=[code_app("A10", pct=10.0), code_app("B10", pct=10.0)], lines=[line(5001, 1)])
    svc, _ = _store(tmp_path, [o], [vnode(5001, 11, available=-1)])
    scan = _sync_and_scan(client, monkeypatch, svc)
    kinds = {(f["entity_type"], f["entity_id"]) for f in scan["findings"]}
    assert ("product_variant", "shopify-variant-5001") in kinds and ("order", "shopify-order-5001") in kinds
    assert all("|product_variant|" not in k or k.endswith("shopify-variant-5001") for k in scan["overlapping_claims"])
    assert not any(k.endswith("shopify-order-5001") and "product_variant" in k for k in scan["overlapping_claims"])
    assert all(not r["also_claimed_by_another_agent"] for r in rr_report.build_report(scan)["findings"])


def test_route_judges_unknown_and_null_fields_conservatively(client):
    recs = [_rec(1, policy="UNKNOWN", available=-1, on_sale_online=False, in_collection=False),
            _rec(2, policy="DENY", available=None),
            _rec(3, policy="CONTINUE", available=0, available_for_sale=True, incoming=None),
            _rec(4, policy=Policy.UNKNOWN.value, available=0, available_for_sale=True, incoming=0)]
    fs = client.post(ROUTE, json={"client_id": "acme", "inventory": {"variants": recs}}, headers=AUTH).json()
    assert [(f["entity_id"], f["methodology_id"]) for f in fs["findings"]] == [("shopify-variant-1", INV2)]
    assert "is not a value this check knows" in fs["findings"][0]["cause_description"]
    assert INV1 and INV3                                            # imported rule ids stay the spec's names


# ---- 10. mutation spot-check survivors (eng-leak-31): tests added for M10 and M13 ---------------------------------

def test_session_contract_a_failed_variant_read_returns_no_variant(tmp_path, monkeypatch):
    """M10 survivor: ``read_inventory_variants`` itself must return nothing from a read that failed on page two (its
    docstring's contract), not only build_inventory downstream."""
    from store_connector.config import Secret
    monkeypatch.setattr(m, "INVENTORY_VARIANTS_PAGE_SIZE", 2)
    vs = [vnode(1, 11, available=-1), vnode(2, 12, available=-1), vnode(3, 13, available=-1)]
    fake = InventoryShopify(orders=[], variants=vs)
    fake.variant_pages = _two_pages(
        lambda i, v: {"pageInfo": {"hasNextPage": True, "endCursor": "c:2"}, "nodes": vs[:2]}, None)
    clock = Clock()
    session = sc.ShopifySession("acme-store", deadline_s=60.0, transport=fake.transport, monotonic=clock.monotonic,
                                sleep=clock.sleep, inventory_reads=True)
    session.use_static_token(Secret(TOKEN))
    session.preflight()
    read = session.read_inventory_variants(max_cost_points=10_000.0)
    assert read.failed == "STORE_RESPONSE_INVALID" and read.variants == [] and read.truncated_by is None


@pytest.mark.parametrize("status", ["DRAFT", "ARCHIVED", "UNLISTED", "SOME_FUTURE_STATUS"])
def test_any_status_but_active_is_not_on_sale_online(tmp_path, status):
    """M13 survivor: only ACTIVE (with an Online Store URL) is 'on sale online'; any other status, known or not, gives
    no INV-1 / INV-3 (spec, Inputs table). INV-T4 asks for the unknown ones to be counted as well."""
    svc, _ = _store(tmp_path, [order(1, lines=[line(1, 1)])],
                    [vnode(1, 11, available=0, in_collection=True, status=status),
                     vnode(2, 12, available=0, policy="CONTINUE", incoming=[0], status=status),
                     vnode(3, 13, available=0, in_collection=True)])
    svc.sync("acme")
    snap = _snap(svc)
    assert [r["variant_id"] for r in snap["inventory"]["variants"]] == ["shopify-variant-3"]
    assert snap["coverage"]["inventory"]["variants_offered_online"] == 1
