"""Lane R (margin-leaks-v1): independent adversarial tests by the tester (eng-leak-24), Dec 9 2026.

Written against the spec (docs/rr/margin-leaks.md) and the wiring map (docs/rr/wiring-lane-r.md), driven from the real
entrypoints: POST /stores/sync on a fake Shopify (no network), POST /stores/snapshot, POST
/agents/margin-leaks/detect, POST /correlation/overlaps, rr_report.build_report / render_markdown. Fake data only
(example.com hosts, no real shop, price list or cost). The builder's tests are not edited.

Each defect found is pinned as ``xfail(strict=True)`` with the defect in its reason: the test states the expected
behaviour, so it starts passing (and the strict xfail then fails the run) when the defect is fixed. Findings and
repros: /home/claude/briefs/margin-findings.md.
"""

from __future__ import annotations

import copy
import json
import random
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _margin_fixtures import MarginShopify, alloc, app, line, vnode
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, order, write_connections, write_secret
from agents import margin_leaks as ml
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_client as sc
from store_connector import shopify_models as m
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from zbm_schema import compute_finding_id
from zbm_schema.margins import (MARGIN_GAP_SPECS, MARGIN_READ_STATS, MAX_LINE_RECORDS, MAX_VARIANT_RECORDS,
                                MarginCountsError, OrderLineCostRecord, VariantPriceRecord, margin_gaps)

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/margin-leaks/detect"
SCOPES = ("read_orders", "read_products", "read_inventory")
C0 = Decimal("0.00")


# ---- harness: real entrypoints only ----------------------------------------------------------------------------

def _svc(tmp_path, fake, conns: list[dict], *, env: bool = True, **kw) -> StoreService:
    return StoreService(connections_file=write_connections(tmp_path, conns), ledger=kw.pop("ledger", MemoryLedger()),
                        transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                        compliance=AllowCompliance(), new_sync_id=lambda: "sync-1", margin_checks_enabled=env, **kw)


def _conn(tmp_path, client_id: str = "acme", shop: str = "acme-store", *, flag: bool = True, name: str = "t",
          **budget) -> dict:
    c = conn(client_id, shop, write_secret(tmp_path, name, TOKEN), **budget)
    if flag:
        c["margin_reads"] = True
    return c


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _sync(client: TestClient, monkeypatch, svc: StoreService, cid: str = "acme") -> dict:
    """POST /stores/sync then /stores/snapshot; the snapshot as JSON."""
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": cid}, headers=AUTH)
    assert r.status_code == 200, r.text
    r = client.post("/stores/snapshot", json={"client_id": cid}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def _store(client: TestClient, monkeypatch, tmp_path, orders: list, variants: list) -> dict:
    """A one-client store with both switches on, synced through the real routes."""
    fake = MarginShopify(orders=orders, variants=variants)
    return _sync(client, monkeypatch, _svc(tmp_path, fake, [_conn(tmp_path)]))


def _detect(client: TestClient, cid: str, margins: dict) -> list[dict]:
    r = client.post(ROUTE, json={"client_id": cid, "margins": margins}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["findings"]


def _scan(client: TestClient, snap: dict, cid: str = "acme", *, order_agents: bool = True) -> dict:
    """What orchestrator-go's RunFullScan does with a snapshot (docs/rr/wiring-lane-r.md): order agents on the
    orders, margin-leaks on the margins when present, correlation; the scan result the report reads."""
    findings: list[dict] = []
    if order_agents:
        for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                     "/agents/abandoned-cart-coverage/detect"):
            r = client.post(path, json={"client_id": cid, "orders": snap["orders"]}, headers=AUTH)
            assert r.status_code == 200, r.text
            findings += r.json()["findings"]
    if "margins" in snap:
        findings += _detect(client, cid, snap["margins"])
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "2" * 32, "client_id": cid, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}


def _mine(findings: list[dict]) -> dict[str, dict]:
    return {f["entity_id"]: f for f in findings if f["agent_id"] == ml.AGENT_ID}


def _amount(f: dict) -> Decimal | None:
    rv = f.get("recoverable_value")
    return Decimal(rv["amount_usd"]) if rv else None


def _md(client, snap, cid="acme") -> str:
    return rr_report.render_markdown(rr_report.build_report(_scan(client, snap, cid)))


# ---- 1. the money rule: an independent oracle over a seeded grid of stores --------------------------------------

def _oracle(orders: list[dict], variants: list[dict]) -> dict[str, Decimal]:
    """MR-3 figures computed from the spec only: orders kept in full, line-level (ENTITLED/EXPLICIT LINE_ITEM)
    allocations subtracted, ALL allocations ignored, per-line shortfall clamped to [0, cost x units], summed per order,
    never netted. Lines whose discount cannot be attributed are skipped. Duplicate variants/orders: first copy."""
    cost: dict[str, Decimal] = {}
    for v in variants:
        vid = v["legacyResourceId"].lstrip("0")
        uc = v["inventoryItem"]["unitCost"]
        if vid in cost or vid == "":
            continue
        ok = uc is not None and uc["currencyCode"] == "USD" and not uc["amount"].startswith("-") \
            and len(uc["amount"].partition(".")[2]) <= 2
        cost[vid] = Decimal(uc["amount"]) if ok else None
    out: dict[str, Decimal] = {}
    seen: set = set()
    for o in orders:
        oid = o["legacyResourceId"].lstrip("0")
        if oid in seen:
            continue
        seen.add(oid)
        if (o["test"] or o["cancelledAt"] or o["displayFinancialStatus"] != "PAID" or o["edited"]
                or Decimal(o["totalRefundedSet"]["shopMoney"]["amount"]) != 0):
            continue
        apps = {a["index"]: a for a in o["discountApplications"]["nodes"]}
        total = C0
        for li in o["lineItems"]["nodes"]:
            q = li["quantity"]
            if q == 0 or li["currentQuantity"] != q or li.get("variant") is None:
                continue
            c = cost.get(li["variant"]["legacyResourceId"].lstrip("0"))
            if c is None:
                continue
            disc, bad = C0, False
            for al in li["discountAllocations"]:
                a = apps.get(al["discountApplication"]["index"])
                if a is None or a["targetType"] != "LINE_ITEM":
                    bad = True
                elif a["targetSelection"] in ("ENTITLED", "EXPLICIT"):
                    disc += Decimal(al["allocatedAmountSet"]["shopMoney"]["amount"])
            price = Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"])
            if bad or disc > price * q:
                continue
            cu = c * q
            total += min(max(cu - max(price * q - disc, C0), C0), cu)
        if total > 0:
            out[f"shopify-order-{oid}"] = total
    return out


def _random_store(rnd: random.Random) -> tuple[list[dict], list[dict]]:
    variants = []
    for n in range(1, rnd.randint(3, 9)):
        cost = rnd.choice([None, "0.00", f"{rnd.randint(1, 4000) / 100:.2f}", f"{rnd.randint(1, 4000) / 100:.2f}"])
        price = f"{rnd.randint(0, 5000) / 100:.2f}"
        compare = rnd.choice([None, None, f"{rnd.randint(0, 5000) / 100:.2f}"])
        variants.append(vnode(100 + n, 200 + n, price=price, cost_amount=cost, compare=compare,
                              currency=rnd.choice(["USD"] * 5 + ["CAD"]),
                              status=rnd.choice(["ACTIVE", "ACTIVE", "DRAFT"]), published=rnd.random() < 0.8))
    orders = []
    for n in range(1, rnd.randint(2, 12)):
        apps = []
        if rnd.random() < 0.5:
            apps.append(app(0, sel="ENTITLED", amount="1.00"))
        if rnd.random() < 0.4:
            apps.append(app(len(apps), sel="ALL", pct=10.0))
        lines = []
        for _ in range(rnd.randint(1, 4)):
            vid = rnd.choice([v for v in range(101, 101 + len(variants))] + [999])
            q = rnd.randint(0, 4)
            price = f"{rnd.randint(0, 5000) / 100:.2f}"
            allocs = []
            for a in apps:
                amt = Decimal(rnd.randint(0, 3000)) / 100
                allocs.append(alloc(a["index"], f"{amt:.2f}"))
            lines.append(line(vid, q, price, allocations=allocs, current=q if rnd.random() < 0.9 else max(q - 1, 0)))
        status = rnd.choice(["PAID"] * 6 + ["PARTIALLY_REFUNDED", "AUTHORIZED", "PENDING", "REFUNDED"])
        orders.append(order(n, codes=apps, lines=lines, status=status, edited=rnd.random() < 0.1,
                            refunded=rnd.choice(["0.00"] * 8 + ["3.00"]), test=rnd.random() < 0.05))
    return orders, variants


def test_money_rule_matches_an_independent_oracle_on_120_seeded_stores(tmp_path, client, monkeypatch):
    rnd = random.Random(24_20261209)
    checked = 0
    for i in range(120):
        orders, variants = _random_store(rnd)
        d = tmp_path / f"s{i}"
        d.mkdir()
        fake = MarginShopify(orders=orders, variants=variants)
        snap = _sync(client, monkeypatch, _svc(d, fake, [_conn(d)]))
        fs = _detect(client, "acme", snap["margins"])
        got = {f["entity_id"]: _amount(f) for f in fs if f["entity_type"] == "order"}
        assert got == _oracle(orders, variants), i
        for f in fs:
            if f["entity_type"] == "order":
                checked += 1
                assert f["evidence_class"] == "ESTIMATED" and f["methodology_id"] == "margin_line_below_cost"
                # never above the recorded cost of the order's below-cost units (the cap)
                recs = [r for r in snap["margins"]["order_lines"] if r["order_id"] == f["entity_id"]]
                cap = sum(Decimal(r["unit_cost_usd"]) * r["units"] for r in recs)
                assert _amount(f) <= cap
            else:
                assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
                assert "$" not in f["cause_description"]
    assert checked > 50                     # the grid really exercises MR-3


def test_lines_are_never_netted_across_one_order(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="5.00", cost_amount="9.00"), vnode(2, 12, price="500.00", cost_amount="1.00")]
    # line 0: 2 x $5.00 against 2 x $9.00 -> $8.00 below; line 1: $499.00 above cost. Netting would give $0.
    orders = [order(1, lines=[line(1, 2, "5.00"), line(2, 1, "500.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    f = _mine(_detect(client, "acme", snap["margins"]))["shopify-order-5001"]
    assert _amount(f) == Decimal("8.00") and hallucination_check(api.Finding.model_validate(f)) is None


def test_order_level_discount_is_never_subtracted_and_the_line_says_floor(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="20.00", cost_amount="15.00")]
    # 20% order-level code ($4.00 ALL) takes $20.00 to $16.00 (above $15.00); a further $2.00 ALL code to $14.00:
    # truly $1.00 below cost, but order-level money is never attributed -> no finding (a stated false negative).
    orders = [order(1, codes=[app(0, sel="ALL", pct=20.0), app(1, sel="ALL", amount="2.00")],
                    lines=[line(1, 1, "20.00", allocations=[alloc(0, "4.00"), alloc(1, "2.00")])]),
              # line-level $6.00 takes it to $14.00 ($1.00 below) and an ALL $3.00 on top: figure $1.00, a floor
              order(2, codes=[app(0, sel="ENTITLED", amount="6.00"), app(1, sel="ALL", amount="3.00")],
                    lines=[line(1, 1, "20.00", allocations=[alloc(0, "6.00"), alloc(1, "3.00")])])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    mine = _mine(_detect(client, "acme", snap["margins"]))
    assert set(mine) == {"shopify-order-5002"}
    assert _amount(mine["shopify-order-5002"]) == Decimal("1.00")
    assert "the figure is a floor" in mine["shopify-order-5002"]["cause_description"]
    assert snap["coverage"]["margins"]["lines_with_order_discount_not_counted"] == 2


@pytest.mark.xfail(strict=True, reason="MRG-T3 (Low): an order-level discount on ANOTHER line of the same order "
                   "(that line not below cost before it) leaves the order's figure a floor, but the cause says "
                   "'line by line' with no floor wording; the spec says the figure is a floor whenever order-level "
                   "money was not attributed")
def test_floor_wording_when_an_order_level_discount_sits_on_another_line(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00"), vnode(2, 12, price="30.00", cost_amount="25.00")]
    # line 0: $10.00 vs $12.00 -> $2.00 below (no order-level money on it). line 1: $30.00 with an $8.00 ALL
    # allocation -> paid $22.00 vs cost $25.00 (truly $3.00 below), not attributed. Figure $2.00 = a floor of $5.00.
    orders = [order(1, codes=[app(0, sel="ALL", amount="8.00")],
                    lines=[line(1, 1, "10.00", allocations=[]), line(2, 1, "30.00", allocations=[alloc(0, "8.00")])])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    f = _mine(_detect(client, "acme", snap["margins"]))["shopify-order-5001"]
    assert _amount(f) == Decimal("2.00")
    assert "floor" in f["cause_description"]


def test_cap_holds_with_a_100_percent_line_discount_and_a_zero_price(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="40.00", cost_amount="7.50"), vnode(2, 12, price="0.00", cost_amount="3.00")]
    orders = [order(1, codes=[app(0, sel="ENTITLED", pct=100.0)],
                    lines=[line(1, 4, "40.00", allocations=[alloc(0, "160.00")]), line(2, 3, "0.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    f = _mine(_detect(client, "acme", snap["margins"]))["shopify-order-5001"]
    assert _amount(f) == Decimal("39.00")          # 4 x 7.50 + 3 x 3.00: exactly the recorded cost, never more


# ---- 2. orders the store did not keep in full are never valued -------------------------------------------------

@pytest.mark.parametrize("kw,counter", [
    ({"status": "PARTIALLY_REFUNDED", "refunded": "1.00"}, "orders_partially_refunded"),
    ({"refunded": "0.01"}, "orders_refund_recorded"),
    ({"edited": True}, "orders_edited"),
    ({"status": "AUTHORIZED"}, "orders_out_of_scope"),
    ({"status": "PENDING"}, "orders_out_of_scope"),
    ({"status": "PARTIALLY_PAID"}, "orders_out_of_scope"),
    ({"status": "VOIDED"}, "orders_out_of_scope"),
    ({"status": "EXPIRED"}, "orders_out_of_scope"),
    ({"status": "REFUNDED", "refunded": "30.00"}, "orders_out_of_scope"),
    ({"test": True}, "orders_out_of_scope"),
    ({"cancelled": True}, "orders_out_of_scope"),
    ({"more_lines": True}, "orders_lines_over_cap"),
    ({"extra": {"currencyCode": "CAD"}}, "orders_money_unusable"),
    ({"extra": {"displayFinancialStatus": None}}, "orders_status_unknown"),
])
def test_orders_not_kept_in_full_are_left_out_and_counted(tmp_path, client, monkeypatch, kw, counter):
    variants = [vnode(1, 11, price="10.00", cost_amount="30.00")]
    orders = [order(1, lines=[line(1, 3, "10.00")], **kw), order(2, lines=[line(1, 1, "10.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    mine = _mine(_detect(client, "acme", snap["margins"]))
    assert "shopify-order-5001" not in mine                     # $60.00 would be claimed if it were valued
    assert _amount(mine["shopify-order-5002"]) == Decimal("20.00")
    assert snap["coverage"]["margins"][counter] == 1
    md = _md(client, snap)
    if counter in MARGIN_GAP_SPECS:
        assert MARGIN_GAP_SPECS[counter].sentence(1) in md      # disclosed under "Not checked"


@pytest.mark.parametrize("where", ["line_price", "allocation", "refunded"])
def test_money_in_another_currency_inside_a_usd_order_is_never_valued(tmp_path, client, monkeypatch, where):
    variants = [vnode(1, 11, price="10.00", cost_amount="30.00")]
    li = line(1, 1, "10.00")
    o = order(1, codes=[app(0, sel="ENTITLED", amount="1.00")], lines=[li])
    if where == "line_price":
        o["lineItems"]["nodes"][0]["originalUnitPriceSet"]["shopMoney"]["currencyCode"] = "CAD"
    elif where == "allocation":
        o["lineItems"]["nodes"][0]["discountAllocations"] = [
            {"allocatedAmountSet": {"shopMoney": {"amount": "1.00", "currencyCode": "EUR"}},
             "discountApplication": {"index": 0}}]
    else:
        o["totalRefundedSet"]["shopMoney"]["currencyCode"] = "JPY"
    snap = _sync(client, monkeypatch, _svc(tmp_path, MarginShopify(orders=[o], variants=variants), [_conn(tmp_path)]))
    assert snap["margins"]["order_lines"] == []
    assert snap["coverage"]["margins"]["orders_money_unusable"] == 1


# ---- 3. costs: zero, negative, missing, odd text, another currency ----------------------------------------------

def test_cost_edge_cases_are_counted_never_guessed(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="0.00"),          # free goods: never below cost
                vnode(2, 12, price="10.00", cost_amount="-5.00"),         # negative: unusable
                vnode(3, 13, price="10.00", cost_amount="12.345"),        # sub-cent: unusable
                vnode(4, 14, price="10.00", cost_amount="12.00", currency="CAD"),  # price USD, cost CAD: unusable
                vnode(5, 15, price="10.00", cost_amount=None),            # missing
                vnode(6, 16, price="10.00", cost_amount="12.5")]          # one decimal: $12.50, usable
    orders = [order(n, lines=[line(n, 1, "10.00")]) for n in range(1, 7)]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    mine = _mine(_detect(client, "acme", snap["margins"]))
    assert set(mine) == {"shopify-variant-6", "shopify-order-5006"}
    assert _amount(mine["shopify-order-5006"]) == Decimal("2.50")
    c = snap["coverage"]["margins"]
    assert (c["variants_cost_unusable"], c["variants_cost_missing"]) == (3, 1)
    assert (c["lines_cost_unusable"], c["lines_cost_missing"]) == (3, 1)


def test_an_unparseable_cost_amount_fails_the_variant_read_closed_and_keeps_the_orders(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00"), vnode(2, 12, price="1.00", cost_amount="1E+3")]
    orders = [order(1, lines=[line(1, 1, "10.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    assert snap["coverage"]["margins"] == {"read_failed": "STORE_RESPONSE_INVALID"}
    assert snap["coverage"]["agents"][ml.AGENT_ID]["covered"] is False
    assert snap["margins"] == {"variants": [], "order_lines": []} and len(snap["orders"]) == 1


# ---- 4. quantities -------------------------------------------------------------------------------------------------

def test_quantity_zero_huge_and_the_largest_legal(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="0.01", cost_amount="0.02")]
    orders = [order(1, lines=[line(1, 0, "0.01")]),                  # nothing sold: no figure
              order(2, lines=[line(1, 1_000_001, "0.01")]),          # above the record's unit bound: not checked
              order(3, lines=[line(1, 1_000_000, "0.01")])]          # the largest legal line: $10,000.00 below
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    mine = _mine(_detect(client, "acme", snap["margins"]))
    assert set(mine) == {"shopify-variant-1", "shopify-order-5003"}
    assert _amount(mine["shopify-order-5003"]) == Decimal("10000.00")
    assert snap["coverage"]["margins"]["lines_bad_record"] == 1


# ---- 5. duplicates across pages, replays ------------------------------------------------------------------------

def test_duplicate_variants_and_orders_across_pages_count_once(tmp_path, client, monkeypatch):
    monkeypatch.setattr(m, "MARGIN_VARIANTS_PAGE_SIZE", 2)
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00"), vnode(2, 12, price="5.00", cost_amount="1.00"),
                # page 2 repeats variant 1 with a different cost: the first copy stands, never two records
                vnode(1, 11, price="10.00", cost_amount="50.00"), vnode(3, 13, price="5.00", cost_amount="1.00")]
    o = order(1, lines=[line(1, 2, "10.00")])
    orders = [o, order(2, lines=[line(2, 1, "5.00")]), copy.deepcopy(o)]      # order 5001 twice in the read
    snap = _sync(client, monkeypatch, _svc(tmp_path, MarginShopify(orders=orders, variants=variants),
                                           [_conn(tmp_path, max_orders=50)]))
    assert [v["variant_id"] for v in snap["margins"]["variants"]] == ["shopify-variant-1"]
    mine = _mine(_detect(client, "acme", snap["margins"]))
    assert _amount(mine["shopify-order-5001"]) == Decimal("4.00")             # not $8.00, not $80.00
    assert snap["coverage"]["margins"]["orders_read"] == 2


def test_replaying_the_same_sync_gives_the_same_snapshot_ids_and_figures(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00", compare="9.00")]
    orders = [order(1, lines=[line(1, 3, "10.00")])]
    svc = _svc(tmp_path, MarginShopify(orders=orders, variants=variants), [_conn(tmp_path)])
    a = _sync(client, monkeypatch, svc)
    fa = _detect(client, "acme", a["margins"])
    b = _sync(client, monkeypatch, svc)
    fb = _detect(client, "acme", b["margins"])
    assert a == b
    strip = [{k: v for k, v in f.items() if k != "detected_at"} for f in fa]
    assert strip == [{k: v for k, v in f.items() if k != "detected_at"} for f in fb]
    assert [f["finding_id"] for f in fa] == [
        compute_finding_id("acme", ml.AGENT_ID, "product_variant", "shopify-variant-1", None),
        compute_finding_id("acme", ml.AGENT_ID, "order", "shopify-order-5001", None)]
    # the same records sent twice in one request are refused, never doubled
    dup = {"variants": a["margins"]["variants"] * 2, "order_lines": []}
    assert client.post(ROUTE, json={"client_id": "acme", "margins": dup}, headers=AUTH).status_code == 422


def test_q_r3_a_cost_edit_reissues_the_same_finding_id_with_another_figure(tmp_path, client, monkeypatch):
    """Q-R3 (known, open): documented with figures. Sync 1 reads cost $12.00 -> $6.00; the merchant edits the cost
    to $15.00 -> sync 2 gives the SAME finding id with $15.00 for the same, unchanged order."""
    orders = [order(1, lines=[line(1, 3, "10.00")])]
    fake = MarginShopify(orders=orders, variants=[vnode(1, 11, price="10.00", cost_amount="12.00")])
    svc = _svc(tmp_path, fake, [_conn(tmp_path)])
    f1 = _mine(_detect(client, "acme", _sync(client, monkeypatch, svc)["margins"]))["shopify-order-5001"]
    fake.variants = [vnode(1, 11, price="10.00", cost_amount="15.00")]
    f2 = _mine(_detect(client, "acme", _sync(client, monkeypatch, svc)["margins"]))["shopify-order-5001"]
    assert f1["finding_id"] == f2["finding_id"]
    assert (_amount(f1), _amount(f2)) == (Decimal("6.00"), Decimal("15.00"))


# ---- 6. two clients ------------------------------------------------------------------------------------------------

def test_two_clients_rules_switches_and_records_stay_apart(tmp_path, client, monkeypatch):
    fake = MarginShopify(orders=[], variants=[vnode(1, 11, price="10.00", cost_amount="12.00")],
                         shops={"acme-store": [order(1, lines=[line(1, 2, "10.00")])],
                                "bravo-store": [order(9, lines=[line(1, 5, "10.00")])]},
                         tokens={"acme-store": TOKEN, "bravo-store": TOKEN})
    fake.margin_orders = None

    def handle(request: httpx.Request, _orig=fake.handle) -> httpx.Response:
        shop = request.url.host[: -len(".myshopify.com")]
        fake.margin_orders = fake.shops[shop]
        fake.scopes = list(SCOPES) if shop == "acme-store" else ["read_orders"]   # bravo: order scopes only
        return _orig(request)

    fake.handle = handle
    conns = [_conn(tmp_path, "acme", "acme-store", name="a"), _conn(tmp_path, "bravo", "bravo-store", flag=False,
                                                                     name="b")]
    svc = _svc(tmp_path, fake, conns)
    a = _sync(client, monkeypatch, svc, "acme")
    sent_a = len(fake.graphql_bodies)
    b = _sync(client, monkeypatch, svc, "bravo")
    assert m.ORDERS_QUERY_MARGINS in [x["query"] for x in fake.graphql_bodies[:sent_a]]
    assert {x["query"] for x in fake.graphql_bodies[sent_a:]} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY}
    assert "margins" not in b and ml.AGENT_ID not in b["coverage"]["agents"]
    assert svc.status("acme").get("margin_checks") is True and "margin_checks" not in svc.status("bravo")
    assert {li["order_id"] for li in a["margins"]["order_lines"]} == {"shopify-order-5001"}
    fa = _detect(client, "acme", a["margins"])
    assert {f["client_id"] for f in fa} == {"acme"}
    # bravo's report never shows acme's margin row or figures
    md = _md(client, b, "bravo")
    assert "below cost" not in md and "shopify-order-5001" not in md
    # a finding stamped for acme cannot be reported for bravo
    scan_b = _scan(client, b, "bravo")
    scan_b["findings"] = fa
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan_b)


def test_flipping_the_connection_flag_on_drops_a_snapshot_read_without_it(tmp_path):
    fake = MarginShopify(orders=[order(1, lines=[line(1, 1, "10.00")])],
                         variants=[vnode(1, 11, price="10.00", cost_amount="12.00")])
    c = _conn(tmp_path, flag=False)
    fake.scopes = ["read_orders"]
    svc = _svc(tmp_path, fake, [c])
    svc.sync("acme")
    assert svc.status("acme")["snapshot_id"]
    c["margin_reads"] = True
    write_connections(tmp_path, [c])
    assert svc.status("acme")["snapshot_id"] is None
    fake.scopes = list(SCOPES)
    svc.sync("acme")
    assert svc.status("acme")["margin_checks"] is True and "margins" in json.loads(svc.snapshot("acme"))


# ---- 7. switch off: byte-identical to main ----------------------------------------------------------------------

def _off_bytes(tmp_path, *, env: bool, flag: bool) -> dict:
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00", compare="9.00")]
    orders = [order(1, codes=[app(0, sel="ALL", pct=10.0), app(1, sel="ALL", pct=10.0)], lines=[line(1, 3, "10.00")]),
              order(2, lines=[line(None, 1, "1.00", sku="[x](https://evil.example.com)")])]
    fake = MarginShopify(orders=orders, variants=variants, scopes=("read_orders",))
    ledger = MemoryLedger()
    svc = _svc(tmp_path, fake, [_conn(tmp_path, flag=flag)], env=env, ledger=ledger)
    out = svc.sync("acme")
    return {"sync": out, "snap": svc.snapshot("acme"), "status": svc.status("acme"), "ledger": ledger.events,
            "queries": [b["query"] for b in fake.graphql_bodies]}


def test_either_switch_off_gives_the_same_bytes_and_only_main_queries(tmp_path):
    base = _off_bytes(tmp_path, env=False, flag=False)
    for env, flag in ((True, False), (False, True)):
        assert _off_bytes(tmp_path, env=env, flag=flag) == base
    assert set(base["queries"]) == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY}
    assert b"margin" not in base["snap"] and "margin" not in json.dumps(base["ledger"])
    assert not any(k.startswith("margin") for k in base["status"])


# ---- 8. truncated / failed variant reads -------------------------------------------------------------------------

class _FailOnPage(MarginShopify):
    """Answers the first variants page, then an error on page ``fail_at`` (1-based)."""

    def __init__(self, *, fail_at: int, code: str = "INTERNAL_SERVER_ERROR", **kw):
        super().__init__(**kw)
        self.fail_at, self.code = fail_at, code

    def handle(self, request):
        body = json.loads(request.content) if request.content else {}
        if body.get("query") == m.MARGIN_VARIANTS_QUERY and self.variant_queries + 1 == self.fail_at:
            self.variant_queries += 1
            self.graphql_bodies.append(body)
            return self.json({"data": {"productVariants": {"pageInfo": {"hasNextPage": True, "endCursor": "c:2"},
                                                           "nodes": "not-a-list"}}, "extensions": {}})
        return super().handle(request)


def test_a_read_failing_on_page_two_keeps_nothing_from_page_one_and_keeps_the_orders(tmp_path, client, monkeypatch):
    monkeypatch.setattr(m, "MARGIN_VARIANTS_PAGE_SIZE", 2)
    variants = [vnode(1, 11, price="1.00", cost_amount="9.00"), vnode(2, 12, price="1.00", cost_amount="9.00"),
                vnode(3, 13, price="1.00", cost_amount="9.00")]
    orders = [order(1, codes=[app(0, sel="ALL", pct=10.0), app(1, sel="ALL", pct=10.0)],
                    lines=[line(1, 2, "10.00")])]
    fake = _FailOnPage(fail_at=2, orders=orders, variants=variants)
    snap = _sync(client, monkeypatch, _svc(tmp_path, fake, [_conn(tmp_path)]))
    assert snap["margins"] == {"variants": [], "order_lines": []}
    assert snap["coverage"]["margins"] == {"read_failed": "STORE_RESPONSE_INVALID"}
    scan = _scan(client, snap)
    assert any(f["agent_id"] == "discount-misuse-v1" for f in scan["findings"])      # the orders still scanned
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Prices and sales below cost | NOT COVERED" in md and "no finding does not mean no leak" in md


def test_the_cost_budget_spent_by_the_orders_read_leaves_the_margin_check_not_covered(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="1.00", cost_amount="9.00")]
    orders = [order(n, lines=[line(1, 1, "1.00")]) for n in range(1, 4)]
    # The orders page reports actualQueryCost 1,000: the smallest legal budget (1,000) is spent by the orders read.
    import _margin_fixtures
    from _store_fakes import cost as base_cost
    monkeypatch.setattr(_margin_fixtures, "cost", lambda: base_cost(actual=1000))
    svc = _svc(tmp_path, MarginShopify(orders=orders, variants=variants), [_conn(tmp_path, max_cost_points=1000)])
    snap = _sync(client, monkeypatch, svc)
    row = snap["coverage"]["agents"][ml.AGENT_ID]
    assert row["covered"] is False and snap["margins"]["order_lines"] == []
    assert snap["coverage"]["margins"]["variants_truncated_by"] == "cost_budget"
    assert len(snap["orders"]) == 3


def test_throttled_until_failure_is_not_covered(tmp_path, client, monkeypatch):
    fake = MarginShopify(orders=[order(1, lines=[line(1, 1, "1.00")])],
                         variants=[vnode(1, 11, price="1.00", cost_amount="9.00")],
                         variant_errors=["THROTTLED"] * 30)
    snap = _sync(client, monkeypatch, _svc(tmp_path, fake, [_conn(tmp_path)]))
    assert snap["coverage"]["agents"][ml.AGENT_ID]["covered"] is False
    assert snap["margins"]["variants"] == []


# ---- 9. coverage honesty -----------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="MRG-T1 (Medium): a store with NO unit cost recorded on any variant gets the "
                   "margin check 'covered: yes, 0 findings' although MR-1 and MR-3 judged nothing (variants_with_cost "
                   "0, lines_checked 0); the gap is disclosed under Not checked but the coverage row reads clean")
def test_a_store_with_no_cost_recorded_anywhere_is_not_reported_as_covered(tmp_path, client, monkeypatch):
    variants = [vnode(n, 10 + n, price="10.00", cost_amount=None) for n in range(1, 6)]
    orders = [order(n, lines=[line(n, 4, "10.00")]) for n in range(1, 6)]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    c = snap["coverage"]["margins"]
    assert c["variants_with_cost"] == 0 and c["lines_checked"] == 0 and c["orders_checked"] == 5
    md = _md(client, snap)
    assert "| Prices and sales below cost | yes |" not in md


@pytest.mark.xfail(strict=True, reason="MRG-T2 (Medium, Q-R6): a margins-form orders answer whose lines carry NO "
                   "'variant' key (what Shopify returns if the composed query lost the selection, e.g. Lane O's "
                   "ORDERS_QUERY_DISPUTES winning a merge) is accepted: every line becomes 'names no product "
                   "variant (a custom item or a deleted variant)' and the check stays covered with 0 lines checked. "
                   "Expected: the key is required-but-nullable, so the read is refused (STORE_RESPONSE_INVALID)")
def test_a_margins_answer_missing_the_variant_selection_is_refused(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="30.00")]
    orders = [order(n, lines=[line(1, 3, "10.00")]) for n in range(1, 4)]
    for o in orders:
        for li in o["lineItems"]["nodes"]:
            del li["variant"]
    svc = _svc(tmp_path, MarginShopify(orders=orders, variants=variants), [_conn(tmp_path)])
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    # today: 200, 3 x $60.00 = $180.00 of below-cost sales silently reported as "no variant", check covered
    assert r.status_code != 200 or svc.status("acme")["snapshot_id"] is None


# ---- 10. the gap list and the report --------------------------------------------------------------------------

def test_every_gap_a_sync_emits_is_classified_and_disclosed(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00"), vnode(2, 12, price="10.00", cost_amount=None),
                vnode(3, 13, price="10.00", cost_amount="1.00", currency="EUR"), vnode(0, 14, price="1.00")]
    orders = [order(1, lines=[line(1, 1, "10.00"), line(None, 1, "1.00"), line(77, 1, "1.00"),
                              line(2, 1, "10.00"), line(3, 1, "10.00"), line(1, 2, "10.00", current=1),
                              line(1, 1, "10.00", allocations=[alloc(9, "1.00")])]),
              order(2, status="PARTIALLY_REFUNDED", refunded="1.00", lines=[line(1, 1, "10.00")]),
              order(3, edited=True, lines=[line(1, 1, "10.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    c = snap["coverage"]["margins"]
    assert set(c) <= MARGIN_READ_STATS | set(MARGIN_GAP_SPECS)
    md = _md(client, snap)
    gaps = [k for k in MARGIN_GAP_SPECS if MARGIN_GAP_SPECS[k].kind == "count" and c.get(k)]
    assert {"variants_bad_record", "variants_cost_missing", "variants_cost_unusable", "lines_no_variant",
            "lines_variant_not_read", "lines_cost_missing", "lines_cost_unusable", "lines_units_removed",
            "lines_discount_unreadable", "orders_partially_refunded", "orders_edited"} <= set(gaps)
    for k in gaps:
        assert MARGIN_GAP_SPECS[k].sentence(c[k]) in md, k


@pytest.mark.parametrize("bad", [{"lines_cost_missing": True}, {"lines_cost_missing": 1.0},
                                 {"lines_cost_missing": "3"}, {"variants_read": -1},
                                 {"read_failed": 7}, {"variants_truncated_by": "\x1b[2J"}])
def test_report_fails_closed_on_counts_of_the_wrong_kind(tmp_path, client, monkeypatch, bad):
    snap = _sync(client, monkeypatch, _svc(tmp_path, MarginShopify(
        orders=[order(1, lines=[line(1, 1, "10.00")])], variants=[vnode(1, 11, price="10.00", cost_amount="12.00")]),
        [_conn(tmp_path)]))
    scan = _scan(client, snap)
    scan["store_coverage"]["margins"].update(bad)
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan)


def test_unknown_counters_are_disclosed_and_reason_text_is_never_echoed(tmp_path, client, monkeypatch):
    snap = _sync(client, monkeypatch, _svc(tmp_path, MarginShopify(
        orders=[order(1, lines=[line(1, 1, "10.00")])], variants=[vnode(1, 11, price="10.00", cost_amount="12.00")]),
        [_conn(tmp_path)]))
    scan = _scan(client, snap)
    scan["store_coverage"]["margins"].update({"lines_from_the_future": 4,
                                              "read_failed_why": "[click](https://evil.example.com) <b>x</b>"})
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "2 other read gaps were reported that this version does not recognise" in md
    assert "evil.example.com" not in md and "<b>" not in md
    with pytest.raises(MarginCountsError):
        margin_gaps({"read_failed": False})


def test_store_text_from_titles_skus_and_urls_never_reaches_the_report(tmp_path, client, monkeypatch):
    nasty = ["[x](https://evil.example.com)", "=HYPERLINK(\"https://evil.example.com\")", "<img src=x onerror=1>",
             "| a | b |", "`code`", "www.evil.example.com", "555-0123"]
    variants = [vnode(n + 1, 100 + n, price="1.00", cost_amount="2.00", compare="0.50") for n in range(len(nasty))]
    for v, s in zip(variants, nasty):
        v["product"]["onlineStoreUrl"] = f"https://shop.example.com/p/{s}"
    orders = [order(n + 1, lines=[line(n + 1, 1, "1.00", sku=s)]) for n, s in enumerate(nasty)]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    blob = json.dumps(snap["margins"])
    md = _md(client, snap)
    for s in nasty:
        assert s not in blob
        assert s not in md.split("## Your customers' data")[0].split("## Findings")[1]
    assert "shop.example.com" not in blob and "sku" not in blob


# ---- 11. evidence classes are never summed --------------------------------------------------------------------

def test_unknown_findings_never_carry_dollars_and_columns_never_mix(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00", compare="5.00"),
                vnode(2, 12, price="0.00", cost_amount="999999.99")]
    orders = [order(1, lines=[line(1, 3, "10.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    scan = _scan(client, snap)
    mine = _mine(scan["findings"])
    for vid in ("shopify-variant-1", "shopify-variant-2"):
        assert mine[vid]["evidence_class"] == "UNKNOWN" and mine[vid]["recoverable_value"] is None
        assert "$" not in mine[vid]["cause_description"]
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == ml.AGENT_ID)
    assert row["estimated_usd_in_window"] == "6.00" and row["findings_without_figure"] == 2
    assert row["observed_usd_in_window"] is None and row["modeled_usd_in_window"] is None
    assert not [p for p in rep["projections"] if p["agent_id"] == ml.AGENT_ID]
    md = rr_report.render_markdown(rep)
    assert "999,999.99" not in md
    assert "## Projections" not in md or "Prices and sales" not in md.split("## Projections")[1]
    # a tampered scan giving an MR-1 finding a figure is refused
    bad = copy.deepcopy(scan)
    f = next(x for x in bad["findings"] if x["entity_id"] == "shopify-variant-2")
    f["recoverable_value"] = {"amount_usd": "999999.99", "classification": "attributed", "confidence": "low"}
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(bad)


def test_no_projection_even_on_a_long_window(tmp_path, client, monkeypatch):
    orders = [order(1, lines=[line(1, 3, "10.00")])]
    snap = _sync(client, monkeypatch, _svc(tmp_path, MarginShopify(
        orders=orders, variants=[vnode(1, 11, price="10.00", cost_amount="12.00")]), [_conn(tmp_path)]))
    scan = _scan(client, snap)
    scan["store_coverage"]["window"]["requested_start"] = "2026-06-01T00:00:00+00:00"
    rep = rr_report.build_report(scan)
    assert rep["window_days"] == 146 and rep["window_days"] >= rr_report.MIN_PROJECTION_WINDOW_DAYS
    assert not [p for p in rep["projections"] if p["agent_id"] == ml.AGENT_ID]


# ---- 12. overlaps (Q-R4, discount-misuse) and id forms ---------------------------------------------------------

def test_q_r4_line_level_code_money_sits_inside_the_mr3_figure(tmp_path, client, monkeypatch):
    """Q-R4 (known, open) with figures: one ENTITLED code SAVE80 gives $48.00 on a 2 x $30.00 line (cost $20.00):
    without the code the line is $40.00 ABOVE cost, with it $8.00 below. The whole $8.00 is caused by code money a
    coupon check would also count on a discount_code entity; correlation pairs only equal entity ids, so nothing
    marks it 'do not add'."""
    variants = [vnode(1, 11, price="30.00", cost_amount="10.00")]
    orders = [order(1, codes=[app(0, sel="ENTITLED", pct=80.0, code="SAVE80")],
                    lines=[line(1, 2, "30.00", allocations=[alloc(0, "48.00")])]),
              order(2, lines=[line(1, 2, "30.00")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    mine = _mine(_detect(client, "acme", snap["margins"]))
    assert _amount(mine["shopify-order-5001"]) == Decimal("8.00") and "shopify-order-5002" not in mine


def test_discount_misuse_and_mr3_on_one_order_are_marked_do_not_add(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00")]
    orders = [order(1, codes=[app(0, sel="ALL", pct=10.0), app(1, sel="ALL", pct=10.0)],
                    lines=[line(1, 1, "10.00", allocations=[alloc(0, "1.00"), alloc(1, "1.00")])])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    md = _md(client, snap)
    sec = md.split("### Prices and sales below cost — order `shopify-order-5001`")[1].split("###")[0]
    assert "do not add the two figures together" in sec


@pytest.mark.xfail(strict=True, reason="MRG-T4 (Low): order ids are canonicalised (leading zeros stripped, '0' "
                   "dropped) by the margin connector but not by translate(): an order read as '05001' is "
                   "'shopify-order-05001' to discount-misuse and 'shopify-order-5001' to MR-3, so correlation does "
                   "not mark the two figures 'do not add'; an order id '0' is dropped from the margin read with no "
                   "counter. Shopify ids never have leading zeros (unverified: needs a docs check), so Low")
def test_margin_and_order_agents_name_one_order_with_one_id(tmp_path, client, monkeypatch):
    variants = [vnode(1, 11, price="10.00", cost_amount="12.00")]
    orders = [order(1, codes=[app(0, sel="ALL", pct=10.0), app(1, sel="ALL", pct=10.0)],
                    lines=[line(1, 1, "10.00", allocations=[alloc(0, "1.00"), alloc(1, "1.00")])],
                    extra={"legacyResourceId": "05001"}),
              order(2, lines=[line(1, 1, "10.00")], extra={"legacyResourceId": "0"})]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    scan = _scan(client, snap)
    ids = {f["entity_id"] for f in scan["findings"] if f["entity_type"] == "order"}
    assert len(ids) == 1, ids
    assert snap["coverage"]["margins"]["orders_read"] == 2


# ---- 13. the route: body limit and record caps ---------------------------------------------------------------

def test_the_largest_legal_request_is_accepted_and_one_more_record_is_refused(client):
    big = 10 ** 19
    variants = [VariantPriceRecord(variant_id=f"shopify-variant-{big + i}", product_id=f"shopify-product-{big + i}",
                                   available_for_sale=True, price_usd=Decimal("999999.99"),
                                   compare_at_price_usd=Decimal("999999.98"),
                                   unit_cost_usd=Decimal("9999999.99")).model_dump(mode="json")
                for i in range(MAX_VARIANT_RECORDS)]
    lines = [OrderLineCostRecord(order_id=f"shopify-order-{big + i}", line_position=0,
                                 variant_id=f"shopify-variant-{big + i}", units=1, unit_price_usd=Decimal("0.00"),
                                 line_discount_usd=Decimal("0.00"), unit_cost_usd=Decimal("99999.99"),
                                 order_discount_not_counted=True).model_dump(mode="json")
             for i in range(MAX_LINE_RECORDS)]
    r = client.post(ROUTE, json={"client_id": "acme", "margins": {"variants": variants, "order_lines": lines}},
                    headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    assert len(r.json()["findings"]) == MAX_VARIANT_RECORDS + MAX_LINE_RECORDS
    over = {"variants": variants + [{**variants[0], "variant_id": "shopify-variant-1"}], "order_lines": []}
    assert client.post(ROUTE, json={"client_id": "acme", "margins": over}, headers=AUTH).status_code == 422


@pytest.mark.parametrize("patch", [{"variant_id": "shopify-variant-0"}, {"variant_id": "shopify-variant-007"},
                                   {"unit_cost_usd": "-1.00"}, {"unit_cost_usd": "1.001"},
                                   {"unit_cost_usd": 1}, {"product_id": "shopify-order-1"},
                                   {"available_for_sale": "true"}, {"customer_email": "a@example.com"}])
def test_route_refuses_malformed_variant_records(client, patch):
    rec = {"variant_id": "shopify-variant-1", "product_id": "shopify-product-1", "available_for_sale": True,
           "price_usd": "10.00", "compare_at_price_usd": None, "unit_cost_usd": "12.00"}
    rec.update(patch)
    r = client.post(ROUTE, json={"client_id": "acme", "margins": {"variants": [rec], "order_lines": []}}, headers=AUTH)
    assert r.status_code == 422


def test_scope_mode_matches_the_switch(tmp_path):
    for scopes in (("read_orders", "read_products"), ("read_orders", "read_inventory")):
        with pytest.raises(StoreError) as e:
            sc.check_scopes(set(scopes), margins=True)
        assert e.value.code == "STORE_SCOPE_MISSING"
        with pytest.raises(StoreError) as e:
            sc.check_scopes(set(scopes))
        assert e.value.code == "STORE_TOKEN_EXCESS_SCOPE"
    with pytest.raises(StoreError) as e:
        sc.check_scopes({*SCOPES, "write_inventory"}, margins=True)
    assert e.value.code == "STORE_TOKEN_HAS_WRITE_SCOPE"


# ---- 14. added after the mutation spot-check ----------------------------------------------------------------------

def test_lines_at_or_above_cost_never_make_a_finding_or_a_zero_dollar_line(client):
    """Mutant M1 (a $0.00 shortfall line kept) survived the e2e tests above, because the connector only sends
    below-cost lines; the route accepts any record, so the agent's own selection is tested here."""
    def li(o: int, pos: int, price: str, cost: str) -> dict:
        return OrderLineCostRecord(order_id=f"shopify-order-{o}", line_position=pos,
                                   variant_id=f"shopify-variant-{pos + 1}", units=1, unit_price_usd=Decimal(price),
                                   line_discount_usd=C0, unit_cost_usd=Decimal(cost),
                                   order_discount_not_counted=False).model_dump(mode="json")
    lines = [li(1, 0, "12.00", "12.00"), li(1, 1, "50.00", "1.00"),
             li(2, 0, "12.00", "12.00"), li(2, 1, "1.00", "3.00")]
    fs = _detect(client, "acme", {"variants": [], "order_lines": lines})
    assert [f["entity_id"] for f in fs] == ["shopify-order-2"]
    assert _amount(fs[0]) == Decimal("2.00") and "$0.00 below cost" not in fs[0]["cause_description"]
    assert "shopify-variant-1 " not in fs[0]["cause_description"] and "1 unit of shopify-variant-2" in \
        fs[0]["cause_description"]


@pytest.mark.parametrize("perturb", ["status_key", "ledger_key", "coverage_key"])
def test_the_builders_switch_off_pin_fails_when_off_behaviour_changes(tmp_path, monkeypatch, perturb):
    """The builder's MAIN_OFF_FINGERPRINT pin is only worth something if a change to the off path breaks it."""
    from _margin_fixtures import off_fingerprint
    from test_margin_leaks import MAIN_OFF_FINGERPRINT
    assert off_fingerprint(tmp_path, StoreService, service_kw={"margin_checks_enabled": True},
                           flag=False) == MAIN_OFF_FINGERPRINT
    if perturb == "status_key":
        orig = StoreService.status
        monkeypatch.setattr(StoreService, "status", lambda self, cid: {**orig(self, cid), "margin_checks": False})
    elif perturb == "ledger_key":
        orig_rec = MemoryLedger.record
        monkeypatch.setattr(MemoryLedger, "record", lambda self, eid, et, sid, payload, summ: orig_rec(
            self, eid, et, sid, {**payload, "margins": None} if et == "rr_store_read_completed" else payload, summ))
    else:
        orig_build = StoreService._build

        def build(self, conn, now, orders, counts, read, margins=None):
            return orig_build(self, conn, now, orders, counts, read, ({"variants": [], "order_lines": []}, {}))
        monkeypatch.setattr(StoreService, "_build", build)
    assert off_fingerprint(tmp_path, StoreService, service_kw={"margin_checks_enabled": True},
                           flag=False) != MAIN_OFF_FINGERPRINT


def test_boundaries_equal_price_cost_and_equal_compare_are_not_findings(tmp_path, client, monkeypatch):
    """Mutant M3 (MR-1 '<' -> '<=') survived the e2e tests above: the exact boundaries through a sync."""
    variants = [vnode(1, 11, price="12.00", cost_amount="12.00"), vnode(2, 12, price="12.00", cost_amount="1.00",
                                                                        compare="12.00"),
                vnode(3, 13, price="11.99", cost_amount="12.00", compare="11.98")]
    orders = [order(1, lines=[line(1, 5, "12.00")]), order(2, lines=[line(3, 1, "11.99")])]
    snap = _store(client, monkeypatch, tmp_path, orders, variants)
    mine = _mine(_detect(client, "acme", snap["margins"]))
    assert set(mine) == {"shopify-variant-3", "shopify-order-5002"}
    assert mine["shopify-variant-3"]["methodology_id"] == "margin_cost_and_compare"
    assert "less than 1% below" in mine["shopify-variant-3"]["cause_description"]
    assert _amount(mine["shopify-order-5002"]) == Decimal("0.01")
