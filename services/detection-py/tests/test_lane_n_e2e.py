"""Lane N tester (eng-leak-12): shipping-margin and FX leaks end to end through the real HTTP app.

Path: POST /stores/sync -> POST /stores/snapshot -> POST /agents/shipping-fee-leaks/detect (the snapshot's
``shipping_fee`` records and ``shipping_fee_rules``, as orchestrator-go forwards them) -> rr_report. The store service
is built by ``StoreService.from_env`` (the production constructor, so the switch is read from the environment); only
its outside world (Shopify, clock, ledger, Compliance) is faked. Expected figures are worked out by hand from the spec
(docs/rr/shipping-and-fee-leaks.md SF-1, SF-2, SF-4), not from the builder's code. Fake data only.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, money,
                          order, write_secret)
from conftest import TEST_SERVICE_TOKEN
from store_connector import service as service_mod
from store_connector import shopify_models as m

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
SWITCH = "RR_STORE_SHIPPING_FEE_CHECKS_ENABLED"
AGENT = "shipping-fee-leaks-v1"
DETECT = "/agents/shipping-fee-leaks/detect"
DAY = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)

RULES = {
    "paid_rate_floors": [{"code": "std", "floor_usd": "6.50"}, {"code": "exp", "floor_usd": "15.00"}],
    "free_shipping_threshold_usd": "50.00",
    "threshold_band_usd": "10.00",
    "threshold_min_orders": 3,
    "standard_shipping_usd": "5.95",
    "fx_reference_rates": [{"currency": "GBP", "date": "2026-10-20", "usd_per_unit": "1.2500"}],
    "fx_min_loss_usd": "1.00",
    "fx_min_loss_bps": 200,
}


# ---- fake Shopify nodes with the Lane N selections ---------------------------------------------------------------

def lines(*items: tuple[int, str, int]) -> list:
    """(quantity, unit price, current quantity) per line."""
    return [{"sku": f"SKU-{i}", "quantity": q, "currentQuantity": cur, "originalUnitPriceSet": money(p)}
            for i, (q, p, cur) in enumerate(items)]


def node(n: int, *, items: list | None = None, ship: list | None = None, status: str = "PAID",
         refunded: str = "0.00", presentment: tuple[str, str] | None = None, shop_total: str | None = None,
         created: datetime | None = None, more_shipping: bool = False, **kw) -> dict:
    """A fake order as ORDERS_QUERY_SHIPPING_FEE returns it. ``ship``: (code, pre-discount, charged) per line."""
    items = items if items is not None else lines((1, "20.00", 1))
    ship = ship if ship is not None else [("std", "6.50", "6.50")]
    base = order(n, lines=items, status=status, refunded=refunded, created=created or DAY, **kw)
    value = sum((Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]) * li["quantity"] for li in items),
                Decimal("0.00"))
    total = Decimal(shop_total) if shop_total is not None else value + sum((Decimal(c) for _, _, c in ship),
                                                                           Decimal("0.00"))
    cur, amount = presentment or ("USD", str(total))
    base.update({
        "presentmentCurrencyCode": cur,
        "totalPriceSet": {"shopMoney": {"amount": str(total), "currencyCode": "USD"},
                          "presentmentMoney": {"amount": amount, "currencyCode": cur}},
        "shippingLines": {"pageInfo": {"hasNextPage": more_shipping},
                          "nodes": [{"code": c, "originalPriceSet": money(o), "discountedPriceSet": money(d)}
                                    for c, o, d in ship]},
    })
    return base


FREESHIP = code_app("FREESHIP", pct=100.0, target="SHIPPING_LINE")


def gamed(n: int, *, ship: tuple, codes: list | None = None, unit: str = "27.50") -> dict:
    """2 x unit at checkout (55.00 by default: in [50.00, 60.00)), free shipping, one unit refunded (kept 27.50)."""
    return node(n, items=lines((2, unit, 1)), ship=[ship], status="PARTIALLY_REFUNDED", refunded=unit,
                codes=codes)


def planted_nodes() -> list:
    """Seven planted leaks (5001-5007) among noise (5010-5019) that must not fire."""
    return [
        node(1, ship=[("std", "0.00", "0.00")]),                                     # SF-1: 6.50
        node(2, ship=[("exp", "9.99", "9.99")]),                                     # SF-1: 5.01
        node(3, ship=[("std", "2.00", "2.00"), ("exp", "10.00", "10.00")]),          # SF-1: 4.50 + 5.00
        gamed(4, ship=("std", "6.50", "0.00"), codes=[FREESHIP]),                    # SF-2 OBSERVED 6.50
        gamed(5, ship=("ground", "5.95", "0.00"), codes=[FREESHIP]),                 # SF-2 OBSERVED 5.95
        gamed(6, ship=("free", "0.00", "0.00")),                                     # SF-2 ESTIMATED 5.95
        node(7, presentment=("GBP", "100.00"), shop_total="120.00"),                 # SF-4: 125.00 - 120.00
        *clean_nodes(),
    ]


def clean_nodes() -> list:
    return [
        node(10, ship=[("std", "6.50", "6.50")]),                                     # at the floor
        node(11, ship=[("std", "6.50", "0.00")], codes=[FREESHIP]),                   # promo below the floor
        node(12, ship=[(None, "0.00", "0.00")]),                                      # custom shipping, no code
        node(13, presentment=("GBP", "100.00"), shop_total="125.00"),                 # at the reference rate
        node(14, presentment=("GBP", "100.00"), shop_total="124.00"),                 # 1.00 but 80 bps
        node(15, presentment=("EUR", "100.00"), shop_total="90.00"),                  # no EUR rate
        node(16, items=lines((2, "27.50", 1)), ship=[], status="PARTIALLY_REFUNDED",  # local pickup
             refunded="27.50"),
        node(17, ship=[("std", "0.00", "0.00")], cancelled=True),                     # cancelled
        node(18, ship=[("std", "0.00", "0.00")], test=True),                          # test order
        node(19, ship=[("std", "0.00", "0.00")], status="PENDING"),                   # no money taken
        node(20, presentment=("GBP", "100.00"), shop_total="100.00",                  # no GBP rate that day
             created=DAY + timedelta(days=1)),
    ]


EXPECTED = {   # entity -> (evidence class, amount, methodology id)
    "shopify-order-5001": ("ESTIMATED", "6.50", "ship_below_floor"),
    "shopify-order-5002": ("ESTIMATED", "5.01", "ship_below_floor"),
    "shopify-order-5003": ("ESTIMATED", "9.50", "ship_below_floor"),
    "shopify-order-5004": ("OBSERVED", "6.50", "free_ship_threshold"),
    "shopify-order-5005": ("OBSERVED", "5.95", "free_ship_threshold"),
    "shopify-order-5006": ("ESTIMATED", "5.95", "free_ship_threshold"),
    "shopify-order-5007": ("ESTIMATED", "5.00", "fx_below_reference"),
}


# ---- the real app with a faked outside world ---------------------------------------------------------------------

class LaneNShopify(FakeShopify):
    """Answers ORDERS_QUERY with main's fields only (main's models forbid the others) and the shipping-fee query
    with every field the node carries."""

    def handle(self, request):
        body = json.loads(request.content)
        if body.get("query") == m.ORDERS_QUERY:
            for nodes in self.shops.values():
                for n in nodes:
                    for k in ("presentmentCurrencyCode", "totalPriceSet", "shippingLines"):
                        n.pop(k, None)
        return super().handle(request)


@pytest.fixture
def make_store(tmp_path, monkeypatch):
    def make(nodes: list, *, rules: dict | None = RULES, switch: str | None = "1", clients=("acme",)):
        fake = LaneNShopify(shops={f"{c}-store": (nodes if c == clients[0] else []) for c in clients},
                            tokens={f"{c}-store": TOKEN for c in clients})
        conns = []
        for c in clients:
            entry = conn(c, f"{c}-store", write_secret(tmp_path, f"tok-{c}", TOKEN))
            if rules is not None:
                entry["shipping_fee_rules"] = rules
            conns.append(entry)
        path = tmp_path / "connections.json"
        path.write_text(json.dumps({"version": 1, "connections": conns}))
        os.chmod(path, 0o600)
        clock = Clock()
        original = service_mod.StoreService.__init__

        def init(self, **kw):
            kw.update(connections_file=str(path), ledger=MemoryLedger(), transport=fake.transport,
                      monotonic=clock.monotonic, sleep=clock.sleep, now=lambda: NOW, compliance=AllowCompliance())
            original(self, **kw)

        monkeypatch.setattr(service_mod.StoreService, "__init__", init)
        env = {} if switch is None else {SWITCH: switch}
        svc = service_mod.StoreService.from_env(env)
        monkeypatch.setattr(api, "STORE", svc)
        svc.fake, svc.conn_path = fake, path
        return svc
    return make


@pytest.fixture
def client():
    return TestClient(api.app)


def scan(client: TestClient, client_id: str = "acme") -> dict:
    """What orchestrator-go does (sync, snapshot, the shipping-fee agent with the snapshot's records and rules),
    as a scan result rr_report accepts."""
    r = client.post("/stores/sync", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert snap.status_code == 200, snap.text
    snap = snap.json()
    findings = []
    if snap.get("shipping_fee") is not None:
        body = {"client_id": client_id, "shipping_fee": snap["shipping_fee"]}
        if snap.get("shipping_fee_rules") is not None:
            body["rules"] = snap["shipping_fee_rules"]
        d = client.post(DETECT, json=body, headers=AUTH)
        assert d.status_code == 200, d.text
        findings = d.json()["findings"]
    return {"scan_id": "1" * 32, "client_id": client_id, "tenant_defaulted": False,
            "data_source": f"shopify:{snap['snapshot_id']}", "as_of": NOW.isoformat(), "findings": findings,
            "overlapping_claims": {}, "agents_run": [AGENT], "non_live_data_source": False,
            "ledger_entries_written": len(findings), "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_append_retries": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"], "_snapshot": snap}


def by_entity(findings: list) -> dict:
    out = {}
    for f in findings:
        assert f["entity_id"] not in out, "one finding per order"
        out[f["entity_id"]] = f
    return out


# ---- planted store -------------------------------------------------------------------------------------------------

def test_planted_store_every_leak_found_with_exact_figures(client, make_store):
    make_store(planted_nodes())
    s = scan(client)
    got = by_entity(s["findings"])
    assert set(got) == set(EXPECTED), sorted(got)
    for entity, (ev, amount, method) in EXPECTED.items():
        f = got[entity]
        assert f["agent_id"] == AGENT and f["client_id"] == "acme"
        assert f["evidence_class"] == ev, entity
        assert f["methodology_id"] == method, entity
        assert f["recoverable_value"]["amount_usd"] == amount, (entity, f["recoverable_value"])
        assert f["customer_id"] == "not-collected"
        assert f["cause_description"] and f["methodology"]


def test_planted_findings_carry_their_inputs_as_evidence(client, make_store):
    make_store(planted_nodes())
    got = by_entity(scan(client)["findings"])
    floor = got["shopify-order-5002"]["cause_description"]
    assert "exp" in floor and "9.99" in floor and "15.00" in floor
    thr = got["shopify-order-5004"]["cause_description"]
    assert "55.00" in thr and "50.00" in thr and "27.50" in thr
    fx = got["shopify-order-5007"]["cause_description"]
    assert "GBP" in fx and "100.00" in fx and "120.00" in fx and "125.00" in fx
    for f in got.values():          # an ESTIMATED figure states its assumption
        if f["evidence_class"] == "ESTIMATED":
            assert "assum" in (f["cause_description"] + f["methodology"]).lower(), f["entity_id"]


def test_planted_report_keeps_classes_apart_and_never_projects(client, make_store):
    make_store(planted_nodes())
    s = scan(client)
    rep = rr_report.build_report(s)
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert row["covered"] is True and row["findings"] == 7
    assert row["observed_usd_in_window"] == "12.45"            # 6.50 + 5.95
    assert row["estimated_usd_in_window"] == "31.96"           # 6.50 + 5.01 + 9.50 + 5.95 + 5.00
    assert rep["evidence_counts"]["OBSERVED"] == 2 and rep["evidence_counts"]["ESTIMATED"] == 5
    assert not [p for p in rep["projections"] if p["agent_id"] == AGENT]
    quotable = {r["entity_id"] for r in rep["findings"] if r["quotable"]}
    assert quotable == {"shopify-order-5004", "shopify-order-5005"}
    md = rr_report.render_markdown(rep)
    assert "44.41" not in md and "44.41" not in json.dumps(rep)    # the two classes are never added
    assert "est. $31.96" in md and "$12.45" in md
    assert "@" not in md


def test_shipping_discount_orders_are_left_out_of_the_discount_agent_but_not_of_this_check(client, make_store):
    make_store(planted_nodes())
    s = scan(client)
    excluded = s["_snapshot"]["coverage"]["counts"]["orders_excluded"]
    assert excluded.get("shipping_discount_code_not_modelled") == 1 and excluded.get("partially_refunded") == 4
    ids = {r["order_id"] for r in s["_snapshot"]["shipping_fee"]}
    assert {"shopify-order-5004", "shopify-order-5005", "shopify-order-5011"} <= ids
    assert "shopify-order-5018" not in ids                       # the test order


# ---- clean store, no rules -----------------------------------------------------------------------------------------

def test_clean_store_gives_zero_findings_and_says_it_looked(client, make_store):
    make_store(clean_nodes())
    s = scan(client)
    assert s["findings"] == []
    cov = s["_snapshot"]["coverage"]["agents"][AGENT]
    assert cov["covered"] is True
    rep = rr_report.build_report(s)
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert row["findings"] == 0 and row["observed_usd_in_window"] is None and row["estimated_usd_in_window"] is None


@pytest.mark.parametrize("rules", [None, {}, {"threshold_band_usd": "5.00"}])
def test_no_configured_rule_means_the_check_does_not_run_for_that_client(client, make_store, rules):
    """Builder head 80631f3 (second switch): no floor, threshold or reference rate -> main's query, no records, no
    agent row, and the report does not claim the check ran (it is neither clean nor listed)."""
    svc = make_store(planted_nodes(), rules=rules)
    s = scan(client)
    assert s["findings"] == [] and "shipping_fee" not in s["_snapshot"]
    assert AGENT not in s["_snapshot"]["coverage"]["agents"]
    assert {b["query"] for b in svc.fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY}
    md = rr_report.render_markdown(rr_report.build_report(s))
    assert "Shipping and currency" not in md and "shipping and currency" not in md


def test_gateway_fee_check_is_reported_as_not_checked(client, make_store):
    """SF-3 (gateway fee share) is PROPOSED, not built: the client must not read silence as a clean result."""
    make_store(clean_nodes())
    why = scan(client)["_snapshot"]["coverage"]["agents"][AGENT]["why"].lower()
    assert "fee" in why and "not" in why


# ---- the query with the switch on -----------------------------------------------------------------------------------

def test_switch_on_query_adds_only_read_orders_fields(client, make_store):
    svc = make_store(planted_nodes())
    scan(client)
    sent = {b["query"] for b in svc.fake.graphql_bodies}
    assert m.ORDERS_QUERY_SHIPPING_FEE in sent and m.ORDERS_QUERY not in sent
    q = m.ORDERS_QUERY_SHIPPING_FEE
    marker = "nodes { legacyResourceId createdAt "
    head, tail = m.ORDERS_QUERY.split(marker, 1)
    # every selection of main's query is still there, unchanged, and something is inserted in the order node only
    assert q.startswith(head + marker) and q.endswith(tail)
    added = q[len(head + marker):len(q) - len(tail)]
    words = set(re.findall(r"[A-Za-z_]+", added))
    assert words == {"presentmentCurrencyCode", "totalPriceSet", "shopMoney", "presentmentMoney", "amount",
                     "currencyCode", "shippingLines", "first", "pageInfo", "hasNextPage", "nodes", "code",
                     "originalPriceSet", "discountedPriceSet"}, words
    for word in m.FORBIDDEN_FIELDS + ("transactions", "fees", "deliveryProfiles", "balanceTransactions",
                                      "payouts", "mutation"):
        assert word not in words, word
    assert svc.fake.scopes == ["read_orders"]


def test_rules_change_drops_the_held_snapshot(client, make_store):
    svc = make_store(planted_nodes())
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    doc = json.loads(svc.conn_path.read_text())
    doc["connections"][0]["shipping_fee_rules"] = {**RULES, "free_shipping_threshold_usd": "40.00"}
    svc.conn_path.write_text(json.dumps(doc))
    r = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "NOT_SYNCED"


def test_tenancy_rules_and_records_stay_with_their_client(client, make_store):
    make_store(planted_nodes(), clients=("acme", "bravo"))
    assert scan(client, "bravo")["findings"] == []
    assert len(scan(client, "acme")["findings"]) == 7
