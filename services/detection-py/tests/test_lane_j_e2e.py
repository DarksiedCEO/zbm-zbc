"""Lane J tester (eng-leak-6): refund / return anomalies end to end through the real HTTP app.

Spec (brief, Dec 8 2026): planted anomalies are found with evidence; a clean store gives zero; dollar figures are
Decimal, carry their evidence class (OBSERVED / ESTIMATED / UNKNOWN) and are never summed across classes; no new
scope (the switch is OFF by default); reachable from /stores/snapshot -> detect route -> rr_report.

The planted store below is this tester's own, worked by hand (not the builder's fixture):

  BASE-A  100 orders x 2 units @ $30, every 25th order has 1 unit refunded ($30)   -> 200 units, 4 refunded
  HOT-1   30 one-unit orders @ $40, 12 fully refunded                              -> R1 (SKU refund rate)
  BASE-B  25 one-unit orders @ $100 with code LEAKY20, 14 with a $5.00 refund, no unit refunded -> R3 (code)
  GIFT    1 unit @ $30, $200.00 refunded                                           -> R2 (over item value)
  CHAIR   1 unit @ $300, $200.00 refunded, unit kept                                -> R4 (refund, no unit)
  noise   MUG-2 shipping refund $7.99 on $40; RARE 2 orders both refunded (low volume); a TEST order with a
          $5,000 refund; a CAD order with a large refund; an order whose lines did not fit a page, $9,999 refunded.

R1 HOT-1: rate 12/30; rest of store 230 units (BASE-A 200, BASE-B 25, GIFT 1, CHAIR 1, MUG-2 1, RARE 2) with 7
refunded (4 + GIFT 1 + RARE 2). Figure = 12 x $40 x (12/30 - 7/230) / (12/30) = $480 x 425/460 = $443.48 (est.).
R3 LEAKY20: 14/25 = 56% vs 22/136 = 16.2% without it (BASE-A 4, HOT-1 12, GIFT, CHAIR, MUG-2, RARE x2 and the
over-cap order, whose codes are complete). 12 of 25 would be 2.97x: not flagged.
R2 GIFT: $200.00 - $30.00 - max($50.00, 20% of $30.00) = $120.00 (est.). R4 CHAIR: $200.00 OBSERVED.

Re-pinned by eng-leak-15 in AEGIS fix round 1 (coordinator's brief items 2, 3, 4): R2's allowance is now $90.00 +
12% of the item value, so GIFT is $200.00 - $30.00 - $93.60 = $76.40 (est.); R4 is UNKNOWN with no figure (the
shipping charge is not read, so a refund with no unit returned cannot be told apart from a shipping refund); with the
switch on, records that do not fit the snapshot are dropped instead of failing the sync (RF-2 as documented).
"""

from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from store_connector import shopify_models as m
from _store_fakes import money
from store_connector.service import StoreService
from test_lane_j_support import (AGENT, AUTH, CENT, ROUTE, Seq, baseline_orders, detect, line, make_store,
                                 money_by_class, node, order_no, run, scan_from, sku_orders, stable,
                                 sync_and_snapshot)


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def planted() -> tuple[list, dict]:
    """(order nodes, {name: order number}) for the planted store described in the module docstring."""
    seq = Seq()
    nodes = baseline_orders(seq, 100, refunded_every=25)
    nodes += sku_orders(seq, "HOT-1", 30, 12)
    for i in range(25):
        nodes.append(node(seq(), [line("BASE-B", 1, "100.00")], codes=["LEAKY20"],
                          refunded="5.00" if i < 14 else "0.00"))
    ids = {}
    ids["gift"] = seq()
    # Dec 9 2026 (eng-leak-38): the order total the refund read now carries: $30.00 + $2.48 tax + $5.99 shipping
    nodes.append(node(ids["gift"], [line("GIFT", 1, "30.00", kept=0)], refunded="200.00",
                      extra={"totalPriceSet": money("38.47")}))
    ids["chair"] = seq()
    nodes.append(node(ids["chair"], [line("CHAIR", 1, "300.00")], refunded="200.00"))
    nodes += noise(seq, ids)
    return nodes, ids


def noise(seq: Seq, ids: dict) -> list:
    """Orders that must never be flagged."""
    out = []
    ids["shipping"] = seq()
    out.append(node(ids["shipping"], [line("MUG-2", 1, "40.00")], refunded="7.99"))
    out += sku_orders(seq, "RARE", 2, 2)
    ids["test"] = seq()
    out.append(node(ids["test"], [line("CHAIR", 1, "10.00")], refunded="5000.00", test=True))
    ids["cad"] = seq()
    out.append(node(ids["cad"], [line("CHAIR", 1, "10.00", cur="CAD")], refunded="900.00",
                    extra={"currencyCode": "CAD", "totalRefundedSet": {"shopMoney": {"amount": "900.00",
                                                                                     "currencyCode": "CAD"}}}))
    ids["overcap"] = seq()
    # (its lines did not fit one page; Dec 9 2026: its $12,000.00 order total is read, and the refund is under it)
    out.append(node(ids["overcap"], [line("BULK", 1, "10.00", kept=0)], refunded="9999.00", more_lines=True,
                    extra={"totalPriceSet": money("12000.00")}))
    return out


def clean() -> list:
    """A store with ordinary refunds only: low, even rates and small shipping refunds."""
    seq = Seq()
    nodes = baseline_orders(seq, 120, refunded_every=20)
    nodes += baseline_orders(seq, 60, sku="BASE-C", price="15.00", qty=1, refunded_every=0)
    nodes += [node(seq(), [line("MUG-2", 1, "40.00")], refunded="6.50") for _ in range(5)]
    nodes += [node(seq(), [line("LAMP", 2, "80.00", kept=1)], refunded="80.00", codes=["WELCOME"])]
    return nodes


def _by_rule(findings: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for f in findings:
        out.setdefault(f["methodology_id"], []).append(f)
    return out


def test_planted_store_end_to_end_finds_each_anomaly_with_evidence(client, tmp_path, monkeypatch):
    nodes, ids = planted()
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    assert {f["agent_id"] for f in findings} == {AGENT}
    assert {f["client_id"] for f in findings} == {"acme"}
    rules = _by_rule(findings)
    assert len(findings) == 4, json.dumps(findings, indent=1)

    (sku,) = rules["refund_sku_rate"]
    assert "HOT-1" in sku["entity_id"] + sku["cause_description"]
    assert sku["evidence_class"] == "ESTIMATED"
    exact = Fraction(480) * (1 - Fraction(7, 230) / Fraction(12, 30))
    expected = (Decimal(exact.numerator) / Decimal(exact.denominator)).quantize(CENT, ROUND_HALF_UP)
    assert Decimal(sku["recoverable_value"]["amount_usd"]) == expected == Decimal("443.48")

    (code,) = rules["refund_code_rate"]
    assert code["evidence_class"] == "UNKNOWN" and code["recoverable_value"] is None
    assert "leaky20" in code["entity_id"].lower() and "LEAKY20" in code["cause_description"]

    # re-pinned Dec 9 2026 (Q-J3 / RQ-2, eng-leak-38): with the order total read, R2 is refund - total, exact:
    # $200.00 - $38.47 = $161.53 (the $90 + 12% allowance rule gave $76.40, AEGIS round 1 item 3)
    (over,) = rules["refund_over_total"]
    assert order_no(over) == ids["gift"] and over["evidence_class"] == "ESTIMATED"
    assert over["recoverable_value"]["amount_usd"] == "161.53"

    (kept,) = rules["refund_no_units"]
    assert order_no(kept) == ids["chair"] and kept["evidence_class"] == "UNKNOWN"   # re-pinned, item 2
    assert kept["recoverable_value"] is None

    for f in findings:              # evidence: a cause and a methodology on every finding
        assert len(f["cause_description"]) > 20 and len(f["methodology"]) > 20
        assert f["evidence_class"] in ("OBSERVED", "ESTIMATED", "UNKNOWN")
    flagged = {order_no(f) for f in findings if f["entity_type"] == "order"}
    for name in ("shipping", "test", "cad", "overcap"):
        assert ids[name] not in flagged, name
    assert snap["coverage"]["refunds"]["left_out"].get("test_order") == 1


def test_clean_store_gives_zero_findings(client, tmp_path, monkeypatch):
    snap, findings = run(client, tmp_path, monkeypatch, clean())
    assert len(snap["refunds"]) == len(clean())
    assert findings == []


def test_store_with_zero_refunds_and_empty_store(client, tmp_path, monkeypatch):
    seq = Seq()
    nodes = baseline_orders(seq, 80) + sku_orders(seq, "HOT-1", 30, 0)
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    assert findings == []
    assert detect(client, []) == []


def test_money_is_decimal_text_per_class_and_never_summed_across_classes(client, tmp_path, monkeypatch):
    nodes, _ = planted()
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    for f in findings:
        rv = f["recoverable_value"]
        if rv is not None:
            assert isinstance(rv["amount_usd"], str)            # Decimal text on the wire, never a float
            d = Decimal(rv["amount_usd"])
            assert d == d.quantize(CENT) and d > 0
    per = money_by_class(findings)
    assert per["MODELED"] == []
    rep = rr_report.build_report(scan_from(client, snap, findings))
    (row,) = [a for a in rep["agents"] if a["agent_id"] == AGENT]
    assert row["covered"] is True and row["findings"] == 4
    # re-pinned, AEGIS round 1: no OBSERVED figure (R4 is UNKNOWN); Dec 9 2026: ESTIMATED = 443.48 + 161.53
    assert row["observed_usd_in_window"] is None and per["OBSERVED"] == []
    assert Decimal(row["estimated_usd_in_window"]) == sum(per["ESTIMATED"]) == Decimal("605.01")
    assert row["findings_without_figure"] == 2
    assert row["modeled_usd_in_window"] is None
    assert not [p for p in rep["projections"] if p["agent_id"] == AGENT]
    quotable = {r["finding_id"] for r in rep["findings"] if r["quotable"]}
    assert quotable == {f["finding_id"] for f in findings if f["evidence_class"] == "OBSERVED"}
    md = rr_report.render_markdown(rep)
    assert "805.01" not in md and "$805" not in md            # 200.00 + 605.01 would be a cross-class sum
    assert "est. $605.01" in md


def test_switch_is_off_by_default_and_off_changes_nothing(client, tmp_path, monkeypatch):
    nodes, _ = planted()
    assert StoreService.from_env({})._refunds_enabled is False
    for value in ("", "0", "true", "yes", "on", "2"):
        assert StoreService.from_env({"RR_STORE_REFUND_CHECKS_ENABLED": value})._refunds_enabled is False, value
    assert StoreService.from_env({"RR_STORE_REFUND_CHECKS_ENABLED": "1"})._refunds_enabled is True
    (tmp_path / "off").mkdir()
    make_store(tmp_path / "off", monkeypatch, nodes, enabled=False)
    off = sync_and_snapshot(client)
    assert "refunds" not in off and AGENT not in off["coverage"]["agents"] and "refunds" not in off["coverage"]
    (tmp_path / "on").mkdir()
    make_store(tmp_path / "on", monkeypatch, nodes, enabled=True)
    on = sync_and_snapshot(client)
    assert on["orders"] == off["orders"]                    # the order agents' view is unchanged by the switch
    assert on["coverage"]["counts"] == off["coverage"]["counts"]
    rep = rr_report.build_report(scan_from(client, off, []))
    assert AGENT not in {a["agent_id"] for a in rep["agents"]}


def test_no_new_scope_and_no_customer_field_is_requested(client, tmp_path, monkeypatch):
    """Repeat refunders need a customer, which the connector forbids (ADR 0020 S11): with the switch on, the read
    asks Shopify for the refund form of the orders query (re-pinned Dec 9 2026: ADR 0020 amendment approved by Andre,
    the order total and the refund lines' amounts, read-only, no new scope), and the records hold nothing about a
    person."""
    nodes, _ = planted()
    svc = make_store(tmp_path, monkeypatch, nodes, enabled=True)
    snap = sync_and_snapshot(client)
    queries = {b["query"] for b in svc.fake.graphql_bodies}
    assert queries == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY_REFUNDS}
    for field in m.FORBIDDEN_FIELDS:
        for q in (m.ORDERS_QUERY, m.ORDERS_QUERY_REFUNDS):
            assert f" {field} " not in q and f"{{{field} " not in q
    text = json.dumps(snap["refunds"]).lower()
    for word in ("customer", "email", "phone", "address", "name\""):
        assert word not in text
    assert svc.fake.scopes == ["read_orders"]


def test_detect_route_needs_auth_and_refuses_customer_fields(client):
    rec = {"order_id": "shopify-order-1", "placed_at": "2026-11-01T10:00:00Z", "financial_status": "refunded",
           "cancelled": False, "edited": False, "refunded_usd": "10.00", "lines_complete": True,
           "lines": [{"sku": "X", "quantity": 1, "current_quantity": 0, "unit_price_usd": "10.00"}],
           "codes_complete": True, "codes": []}
    assert client.post(ROUTE, json={"client_id": "acme", "refunds": [rec]}).status_code == 401
    bad = {**rec, "customer_email": "Buyer@Example.com"}
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": [bad]}, headers=AUTH)
    assert r.status_code == 422


def test_idempotent_reruns_resync_and_record_order(client, tmp_path, monkeypatch):
    nodes, _ = planted()
    make_store(tmp_path, monkeypatch, nodes)
    snap1 = sync_and_snapshot(client)
    f1 = detect(client, snap1["refunds"])
    f2 = detect(client, snap1["refunds"])
    snap2 = sync_and_snapshot(client)
    f3 = detect(client, snap2["refunds"])
    f4 = detect(client, list(reversed(snap2["refunds"])))
    assert snap1["refunds"] == snap2["refunds"]
    assert stable(f1) == stable(f2) == stable(f3) == stable(f4)
    assert len({f["finding_id"] for f in f1}) == len(f1)


def test_store_text_in_codes_and_skus_cannot_inject_markdown_into_the_report(client, tmp_path, monkeypatch):
    evil_code = "[win](https://evil.example.com)<img src=x>"
    evil_sku = "**SKU**|<script>|x"
    seq = Seq()
    nodes = baseline_orders(seq, 60)
    nodes += sku_orders(seq, evil_sku, 25, 10)
    nodes += [node(seq(), [line("C", 1, "100.00")], codes=[evil_code], refunded="3.00" if i < 15 else "0.00")
              for i in range(25)]
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    assert sorted(f["methodology_id"] for f in findings) == ["refund_code_rate", "refund_sku_rate"]
    md = rr_report.render_markdown(rr_report.build_report(scan_from(client, snap, findings)))
    outside = re.sub(r"(`+) .*? \1", "", md)               # a code span shows its text literally
    for raw in ("<img", "<script>", "](https://", "**SKU**"):
        assert raw not in outside, raw


def test_switch_on_store_too_large_drops_the_records_and_switch_off_still_reads(client, tmp_path, monkeypatch):
    """RF-2 (Low, documented limit): 1,000 orders x 50 lines is a 3.1 MB snapshot with the switch off; with it on
    the refund records would push it over the 7 MiB cap. Re-pinned by eng-leak-15 (AEGIS fix round 1) from the
    old fail-closed behaviour to the builder's documented RF-2 behaviour (docs/rr/refund-anomalies.md "Known
    limits"): the records are dropped whole, the check is NOT COVERED with the reason, and the other checks keep
    their data. Nothing partial is served."""
    seq = Seq()
    nodes = [node(seq(), [line(f"SKU-{i}-{j}", 3, "19.99") for j in range(50)]) for i in range(1000)]
    (tmp_path / "off").mkdir()
    make_store(tmp_path / "off", monkeypatch, nodes, enabled=False)
    off = sync_and_snapshot(client)
    assert len(off["orders"]) == 1000
    (tmp_path / "on").mkdir()
    make_store(tmp_path / "on", monkeypatch, nodes, enabled=True)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    r = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200
    snap = r.json()
    assert "refunds" not in snap and snap["orders"] == off["orders"]
    agent = snap["coverage"]["agents"][AGENT]
    assert agent["covered"] is False and "size limit" in agent["why"]
    assert snap["coverage"]["refunds"]["records_dropped"] == "snapshot_size_limit"
