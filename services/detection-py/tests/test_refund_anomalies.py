"""Lane J: the refund-anomaly check (docs/rr/refund-anomalies.md). Builder's tests; fake orders only, no network.

Path covered end to end: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/refund-anomalies/detect ->
rr_report.build_report / render_markdown, with the refund-check switch on; and the switch-off default."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import _refund_fixtures as rfx
import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, money,
                          order, write_connections, write_secret)
from agents import refund_anomalies as ra
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.reasons import StoreError
from store_connector.refunds import translate_refunds
from store_connector.service import StoreService, refund_checks_enabled
from zbm_schema import EvidenceClass, LeakCategory, labels_exceed_evidence
from zbm_schema.refunds import FinancialStatus, OrderRefundRecord, RefundAnomalyRules, RefundLine

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ROUTE = "/agents/refund-anomalies/detect"


def _nodes(raw: list) -> list:
    return [m.OrderNode.model_validate_json(json.dumps(n)) for n in raw]


def _rec(oid: str, lines: list[tuple[str, int, int, str]], *, refunded: str = "0.00", status: str = "paid",
         cancelled: bool = False, edited: bool = False, codes: tuple[str, ...] = (),
         lines_complete: bool = True) -> OrderRefundRecord:
    return OrderRefundRecord(
        order_id=oid, placed_at=NOW - timedelta(days=1), financial_status=FinancialStatus(status),
        cancelled=cancelled, edited=edited, refunded_usd=Decimal(refunded), lines_complete=lines_complete,
        lines=[RefundLine(sku=s, quantity=q, current_quantity=c, unit_price_usd=Decimal(p)) for s, q, c, p in lines],
        codes_complete=True, codes=list(codes))


def _store(sku_hits: int, *, sku_orders: int = 20, base_orders: int = 100, base_hits: int = 5,
           price: str = "10.00") -> list[OrderRefundRecord]:
    """``sku_orders`` one-unit orders of HOT (the first ``sku_hits`` refunded) and ``base_orders`` of BASE."""
    out = []
    for i in range(sku_orders):
        hit = i < sku_hits
        out.append(_rec(f"h{i}", [("HOT", 1, 0 if hit else 1, price)], refunded=price if hit else "0.00",
                        status="refunded" if hit else "paid"))
    for i in range(base_orders):
        hit = i < base_hits
        out.append(_rec(f"b{i}", [("BASE", 1, 0 if hit else 1, "10.00")], refunded="10.00" if hit else "0.00",
                        status="refunded" if hit else "paid"))
    return out


def _by_entity(findings) -> dict:
    return {f.entity_id: f for f in findings}


# ---- R1: SKU refunded-unit rate ----------------------------------------------------------------------------

def test_r1_fires_at_the_minimums_and_not_one_unit_below():
    # 5 of 20 HOT refunded (25%) vs 5 of 100 (5%): ratio 5x, gap 20 points
    (f,) = ra.detect(_store(5), client_id="acme")
    assert (f.entity_type.value, f.entity_id, f.methodology_id) == ("sku", "HOT", "refund_sku_rate")
    assert f.evidence_class == EvidenceClass.ESTIMATED and f.leak_category == LeakCategory.REFUND_ANOMALY
    # 50.00 refunded x (1/4 - 1/20) / (1/4) = 40.00
    assert f.recoverable_value.amount_usd == Decimal("40.00")
    assert (f.recoverable_value.classification.value, f.recoverable_value.confidence.value) == ("attributed", "low")
    assert ra.detect(_store(4), client_id="acme") == []                          # under sku_min_units_refunded
    assert ra.detect(_store(5, sku_orders=19), client_id="acme") == []           # under sku_min_units_sold
    assert ra.detect(_store(5, base_orders=49, base_hits=1), client_id="acme") == []  # baseline too small


def test_r1_ratio_and_gap_are_both_required():
    # ratio: 6/20 = 30% vs 10/100 = 10% is exactly 3x and 20 points -> fires; 11/100 is under 3x -> not
    assert len(ra.detect(_store(6, base_hits=10), client_id="acme")) == 1
    assert ra.detect(_store(6, base_hits=11), client_id="acme") == []
    # gap: 5/20 = 25% vs 0% is infinite ratio but must also be 10 points above; with a 30-point gap rule it is not
    rules = RefundAnomalyRules(rate_min_gap_points=30)
    assert ra.detect(_store(5, base_hits=0), client_id="acme", rules=rules) == []


def test_r1_ignores_cancelled_edited_unpaid_and_incomplete_orders():
    noise = [_rec(f"x{i}", [("HOT", 1, 0, "10.00")], refunded="10.00", status="refunded", cancelled=True)
             for i in range(10)]
    noise += [_rec(f"e{i}", [("HOT", 1, 0, "10.00")], edited=True) for i in range(10)]
    noise += [_rec(f"p{i}", [("HOT", 1, 0, "10.00")], status="pending") for i in range(10)]
    assert ra.detect(_store(4) + noise, client_id="acme") == []


def test_r1_without_a_dollar_value_is_unknown_with_no_figure():
    (f,) = ra.detect(_store(5, price="0.00"), client_id="acme")
    assert f.evidence_class == EvidenceClass.UNKNOWN and f.recoverable_value is None
    assert "$" not in f.cause_description and hallucination_check(f) is None


def test_r1_huge_values_give_no_figure_instead_of_an_error():
    recs = _store(5, price="999999999999999.99")
    (f,) = ra.detect(recs, client_id="acme")
    assert f.evidence_class == EvidenceClass.UNKNOWN


def test_r1_sku_that_is_not_an_identifier_gets_a_stable_hashed_entity():
    recs = [r.model_copy(update={"lines": [li.model_copy(update={"sku": "HOT ITEM|x"}) for li in r.lines]})
            if r.order_id.startswith("h") else r for r in _store(5)]
    (f,) = ra.detect(recs, client_id="acme")
    assert f.entity_id == ra.entity_id_for("HOT ITEM|x") and f.entity_id.startswith("sha256-")
    assert "SKU HOT ITEM|x:" in f.cause_description


# ---- R2: refund above the items plus the allowance ---------------------------------------------------------

@pytest.mark.parametrize("items,refunded,expected", [
    ("40.00", "90.00", None),            # exactly items + $50: not above
    ("40.00", "90.01", "0.01"),
    ("1000.00", "1200.00", None),        # 20% allowance = $200
    ("1000.00", "1250.00", "50.00"),
])
def test_r2_boundary_and_allowance(items, refunded, expected):
    r = _rec("o1", [("A", 1, 0, items)], refunded=refunded, status="refunded")
    found = ra.detect([r], client_id="acme")
    if expected is None:
        assert found == []
    else:
        (f,) = found
        assert f.methodology_id == "refund_over_items" and f.evidence_class == EvidenceClass.ESTIMATED
        assert f.recoverable_value.amount_usd == Decimal(expected) and hallucination_check(f) is None
        assert "Assumption" in f.cause_description


def test_r2_counts_cancelled_orders_and_skips_edited_or_incomplete_ones():
    base = dict(refunded="500.00", status="refunded")
    assert len(ra.detect([_rec("c", [("A", 1, 0, "10.00")], cancelled=True, **base)], client_id="acme")) == 1
    assert ra.detect([_rec("e", [("A", 1, 0, "10.00")], edited=True, **base)], client_id="acme") == []
    assert ra.detect([_rec("i", [], lines_complete=False, **base)], client_id="acme") == []


def test_r2_allowance_is_configurable():
    r = _rec("o1", [("A", 1, 0, "40.00")], refunded="90.00", status="refunded")
    (f,) = ra.detect([r], client_id="acme", rules=RefundAnomalyRules(over_refund_allowance_usd=Decimal("10.00")))
    assert f.recoverable_value.amount_usd == Decimal("40.00")


# ---- R4: refund with no unit refunded ----------------------------------------------------------------------

def test_r4_threshold_share_and_minimum():
    at = _rec("o1", [("A", 2, 2, "50.00")], refunded="50.00", status="partially_refunded")
    (f,) = ra.detect([at], client_id="acme")
    assert (f.methodology_id, f.evidence_class) == ("refund_no_units", EvidenceClass.OBSERVED)
    assert f.recoverable_value.amount_usd == Decimal("50.00") and f.cause_certainty.value == "uncertain"
    assert (f.recoverable_value.classification.value, f.recoverable_value.confidence.value) == ("observed", "low")
    below = at.model_copy(update={"refunded_usd": Decimal("49.99")})
    assert ra.detect([below], client_id="acme") == []
    small = _rec("o2", [("A", 1, 1, "30.00")], refunded="24.99", status="partially_refunded")
    assert ra.detect([small], client_id="acme") == []                           # under the $25 minimum


def test_r4_skips_units_refunded_cancelled_unpaid_and_free_orders():
    cases = [_rec("u", [("A", 2, 1, "50.00")], refunded="60.00", status="partially_refunded"),
             _rec("c", [("A", 2, 2, "50.00")], refunded="60.00", status="partially_refunded", cancelled=True),
             _rec("p", [("A", 2, 2, "50.00")], refunded="60.00", status="voided"),
             _rec("f", [("A", 2, 2, "0.00")], refunded="40.00", status="partially_refunded")]
    found = _by_entity(ra.detect(cases, client_id="acme"))
    # "f": items $0, refund $40 is under the $50 allowance, and R4 needs a positive item value
    assert found == {}


def test_an_order_gets_at_most_one_finding_and_r2_wins():
    r = _rec("o1", [("A", 1, 1, "10.00")], refunded="200.00", status="partially_refunded")
    (f,) = ra.detect([r], client_id="acme")
    assert f.methodology_id == "refund_over_items"


# ---- R3: discount code refunded-order rate -----------------------------------------------------------------

def _code_store(hits: int, *, code_orders: int = 20, base_orders: int = 100, base_hits: int = 10,
                spelling: str = "SAVE20") -> list[OrderRefundRecord]:
    out = []
    for i in range(code_orders):
        hit = i < hits
        out.append(_rec(f"c{i}", [("A", 2, 2, "10.00")], refunded="5.00" if hit else "0.00",
                        status="partially_refunded" if hit else "paid",
                        codes=(spelling if i % 2 else spelling.lower(),)))
    for i in range(base_orders):
        hit = i < base_hits
        out.append(_rec(f"b{i}", [("B", 2, 2, "10.00")], refunded="5.00" if hit else "0.00",
                        status="partially_refunded" if hit else "paid"))
    return out


def test_r3_flags_a_code_whose_orders_refund_far_more_and_gives_no_figure():
    (f,) = ra.detect(_code_store(6), client_id="acme")                # 30% vs 10%
    assert (f.entity_type.value, f.entity_id, f.methodology_id) == ("discount_code", "save20", "refund_code_rate")
    assert f.evidence_class == EvidenceClass.UNKNOWN and f.recoverable_value is None
    assert "Discount code SAVE20: 6 of 20" in f.cause_description and "$" not in f.cause_description
    assert ra.detect(_code_store(5, base_hits=10), client_id="acme") == []   # 25% < 3 x 10%
    assert ra.detect(_code_store(4, base_hits=0), client_id="acme") == []    # under code_min_refunded_orders
    assert ra.detect(_code_store(6, code_orders=19), client_id="acme") == []  # under code_min_orders


# ---- the detector as a whole -------------------------------------------------------------------------------

def test_every_finding_passes_the_hallucination_check_and_the_label_rule():
    raw = rfx.planted()
    records, _ = translate_refunds(_nodes(raw))
    for f in ra.detect(records, client_id="acme"):
        assert hallucination_check(f) is None, f.cause_description
        assert labels_exceed_evidence(f.evidence_class, f.recoverable_value) is None
        assert f.customer_id == "not-collected" and f.period_label is None


def test_detection_is_deterministic_and_order_independent():
    records, _ = translate_refunds(_nodes(rfx.planted()))
    a = [f.model_dump(exclude={"detected_at"}) for f in ra.detect(records, client_id="acme")]
    b = [f.model_dump(exclude={"detected_at"}) for f in ra.detect(list(reversed(records)), client_id="acme")]
    assert a == b and len(a) == 5


def test_two_different_records_for_one_order_are_refused_and_exact_repeats_dropped():
    r = _rec("o1", [("A", 1, 0, "10.00")], refunded="500.00", status="refunded")
    assert len(ra.detect([r, r], client_id="acme")) == 1
    with pytest.raises(ValueError):
        ra.detect([r, r.model_copy(update={"refunded_usd": Decimal("400.00")})], client_id="acme")


# ---- the snapshot records (store_connector.refunds) --------------------------------------------------------

def test_translation_keeps_every_order_and_counts_what_it_leaves_out():
    nodes = [order(1, status="PAID"), order(1, status="REFUNDED", refunded="100.00"),
             order(2, test=True), order(3, extra={"currencyCode": "EUR"}),
             order(4, lines=[{"sku": "S", "quantity": 1, "originalUnitPriceSet": money("5.001")}]),
             order(5, status="REFUNDED", refunded="100.00", cancelled=True),
             order(6, more_lines=True, codes=[code_app("A", pct=5)]),
             order(7, extra={"displayFinancialStatus": None}),
             order(8, lines=[{"sku": "bad\nsku", "quantity": 1, "originalUnitPriceSet": money("5.00")}])]
    records, counts = translate_refunds(_nodes(nodes))
    ids = [r.order_id for r in records]
    assert ids == ["shopify-order-5001", "shopify-order-5005", "shopify-order-5006", "shopify-order-5007",
                   "shopify-order-5008"]
    assert counts["left_out"] == {"duplicate_in_read": 1, "money_format_or_currency": 2, "test_order": 1}
    by = {r.order_id: r for r in records}
    assert by["shopify-order-5001"].refunded_usd == Decimal("0.00")            # the first copy decides
    assert by["shopify-order-5005"].cancelled and by["shopify-order-5005"].financial_status.value == "refunded"
    assert not by["shopify-order-5006"].lines_complete and by["shopify-order-5006"].lines == []
    assert by["shopify-order-5006"].codes == ["A"]
    assert by["shopify-order-5007"].financial_status == FinancialStatus.UNKNOWN
    assert by["shopify-order-5008"].lines[0].sku == ""                          # unprintable SKU: kept, unnamed
    assert counts["orders_checked"] == 5 and counts["orders_lines_incomplete"] == 1


def test_codes_are_deduplicated_case_insensitively_and_incomplete_when_unreadable():
    two = order(1, codes=[code_app("SAVE", pct=5), code_app("save", pct=5)])
    over = order(2, codes=[code_app("SAVE", pct=5)],
                 extra={"discountApplications": {"pageInfo": {"hasNextPage": True}, "nodes": []}})
    records, _ = translate_refunds(_nodes([two, over]))
    assert records[0].codes == ["SAVE"] and records[0].codes_complete
    assert records[1].codes == [] and not records[1].codes_complete


def test_record_model_refuses_inconsistent_records():
    good = _rec("o1", [("A", 2, 1, "5.00")], refunded="5.00").model_dump()
    bad_line = {**good["lines"][0], "current_quantity": 3}
    for bad in ({**good, "lines": [bad_line]}, {**good, "lines_complete": False},
                {**good, "codes_complete": False, "codes": ["X"]}, {**good, "codes": [""]},
                {**good, "refunded_usd": "-1.00"}, {**good, "extra": 1}, {**good, "placed_at": "2026-10-01T00:00:00"}):
        with pytest.raises(ValueError):
            OrderRefundRecord.model_validate(bad)


def test_fixture_files_are_the_generator_output():
    for name, nodes in (("refund_anomalies_planted.json", rfx.planted()), ("refund_anomalies_clean.json", rfx.clean())):
        doc = json.loads((FIXTURES / name).read_text())
        assert doc["orders"] == json.loads(json.dumps(nodes)), name
    assert json.loads((FIXTURES / "refund_anomalies_planted.json").read_text())["expected_findings"] == \
        rfx.EXPECTED_PLANTED


# ---- the switch --------------------------------------------------------------------------------------------

def test_switch_is_off_unless_exactly_1():
    assert refund_checks_enabled({}) is False
    for v in ("", "0", "true", "yes", "11"):
        assert refund_checks_enabled({"RR_STORE_REFUND_CHECKS_ENABLED": v}) is False
    assert refund_checks_enabled({"RR_STORE_REFUND_CHECKS_ENABLED": " 1 "}) is True


def _service(tmp_path, orders: list, *, enabled: bool) -> StoreService:
    fake = FakeShopify(orders=orders)
    tok = write_secret(tmp_path, "t", TOKEN)
    return StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
                        ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                        sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
                        refund_checks_enabled=enabled)


def test_switch_off_keeps_the_snapshot_exactly_as_before(tmp_path):
    off = _service(tmp_path, rfx.planted(), enabled=False)
    off.sync("acme")
    snap = json.loads(off.snapshot("acme"))
    assert set(snap) == {"client_id", "snapshot_id", "data_source", "orders", "coverage"}
    assert "refunds" not in snap["coverage"] and ra.AGENT_ID not in snap["coverage"]["agents"]
    assert off.status("acme")["refund_checks"] is False
    done = [e for e in off._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert "refunds" not in done[0]["payload"]


def test_switch_on_adds_records_counts_and_coverage(tmp_path):
    on = _service(tmp_path, rfx.planted(), enabled=True)
    out = on.sync("acme")
    snap = json.loads(on.snapshot("acme"))
    assert snap["coverage"]["agents"][ra.AGENT_ID]["covered"] is True
    assert snap["coverage"]["refunds"]["orders_checked"] == len(snap["refunds"]) == 153
    assert snap["coverage"]["refunds"]["left_out"] == {"money_format_or_currency": 1, "test_order": 1}
    assert out["snapshot_id"] == snap["snapshot_id"]
    done = [e for e in on._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["refunds"]["orders_refunded"] == 29
    for rec in snap["refunds"]:
        assert set(rec) == {"order_id", "placed_at", "financial_status", "cancelled", "edited", "refunded_usd",
                            "lines_complete", "lines", "codes_complete", "codes"}


# ---- the route and the end-to-end path ---------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api.app)


def _scan(client: TestClient, client_id: str) -> dict:
    """What a scan does with a snapshot that carries refund records (orchestrator-go's side is tested in
    store_refunds_scan_test.go): every order agent on the orders, this agent on the refunds, then the report input."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    r = client.post(ROUTE, json={"client_id": client_id, "refunds": snap["refunds"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    findings += r.json()["findings"]
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "1" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}


def test_planted_store_end_to_end_finds_every_planted_case_with_evidence(client, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "STORE", _service(tmp_path, rfx.planted(), enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    mine = [f for f in scan["findings"] if f["agent_id"] == ra.AGENT_ID]
    got = {f["entity_id"]: {"entity_type": f["entity_type"], "evidence_class": f["evidence_class"],
                            "amount_usd": (f["recoverable_value"] or {}).get("amount_usd"),
                            "methodology_id": f["methodology_id"]} for f in mine}
    assert got == rfx.EXPECTED_PLANTED
    assert all(f["leak_category"] == "refund_anomaly" for f in mine)
    assert [f for f in scan["findings"] if f["agent_id"] != ra.AGENT_ID] == []
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == ra.AGENT_ID)
    assert row["covered"] and row["findings"] == 5
    assert row["observed_usd_in_window"] == "150.00" and row["estimated_usd_in_window"] == "709.15"
    assert row["findings_without_figure"] == 1
    assert not [p for p in rep["projections"] if p["agent_id"] == ra.AGENT_ID]
    md = rr_report.render_markdown(rep)
    assert "| Refund anomalies | yes | 5 | $150.00 | est. $709.15 | — |" in md
    assert "### Refund anomalies — order `shopify-order-5153`" in md
    assert "**$150.00** · evidence OBSERVED · labels observed/low · quotable" in md
    assert "### Refund anomalies — SKU `LAMP-9`" in md and "**est. $619.15** · evidence ESTIMATED" in md
    assert "### Refund anomalies — discount code `spring50`" in md
    assert "The refund-anomaly check read 153 orders, 29 of them with a refund." in md
    assert "Left out of it: 1 money format or currency, 1 test order." in md
    assert "$709.15" not in md.split("## Findings")[1]          # the column total is never a headline figure


def test_clean_store_end_to_end_gives_zero_findings(client, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "STORE", _service(tmp_path, rfx.clean(), enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert scan["findings"] == []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Refund anomalies | yes | 0 | — | — | — |" in md
    assert "No findings in the covered checks for this window." in md


def test_route_needs_auth_and_refuses_bad_input(client):
    rec = _rec("o1", [("A", 1, 0, "10.00")], refunded="500.00", status="refunded").model_dump(mode="json")
    body = {"client_id": "acme", "refunds": [rec]}
    assert client.post(ROUTE, json=body).status_code == 401
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200 and len(r.json()["findings"]) == 1
    other = {**rec, "refunded_usd": "400.00"}
    for bad in ({**body, "rules": {"rate_ratio_pct": 100}}, {**body, "rules": {"unknown": 1}},
                {**body, "rules": {"kept_items_min_share_pct": 0}}, {**body, "client_id": "a|b"},
                {**body, "refunds": [rec, other]}, {**body, "refunds": [{**rec, "refunded_usd": 5}]},
                {**body, "refunds": [{**rec, "lines_complete": False}]}):
        r = client.post(ROUTE, json=bad, headers=AUTH)
        assert r.status_code == 422, (bad, r.text)
    assert len(client.post(ROUTE, json={**body, "refunds": [rec, rec]}, headers=AUTH).json()["findings"]) == 1


# ---- round 1 (tester findings /home/claude/briefs/refund-findings.md) --------------------------------------

def test_rf1_one_order_counts_once_per_code_whatever_the_spellings():
    def two(recs):
        return [r.model_copy(update={"codes": [r.codes[0].upper(), r.codes[0].lower()]}) if r.codes else r
                for r in recs]
    assert ra.detect(two(_code_store(4, base_hits=0)), client_id="acme") == []       # 4 refunded orders, not 8
    (f,) = ra.detect(two(_code_store(6)), client_id="acme")
    assert "6 of 20 paid orders" in f.cause_description and "(10 of 100)" in f.cause_description


# ---- round 2 ---------------------------------------------------------------------------------------------------

def test_rf2_records_that_do_not_fit_are_dropped_and_the_check_is_not_covered(tmp_path, monkeypatch):
    import store_connector.service as svc_mod
    off = _service(tmp_path, rfx.planted(), enabled=False)
    off.sync("acme")
    plain = off.snapshot("acme")
    monkeypatch.setattr(svc_mod, "MAX_SNAPSHOT_BYTES", len(plain) + 2000)
    on = _service(tmp_path, rfx.planted(), enabled=True)
    on.sync("acme")
    snap = json.loads(on.snapshot("acme"))
    assert "refunds" not in snap and snap["orders"] == json.loads(plain)["orders"]
    assert snap["coverage"]["agents"][ra.AGENT_ID]["covered"] is False
    assert "size limit" in snap["coverage"]["agents"][ra.AGENT_ID]["why"]
    assert snap["coverage"]["refunds"]["records_dropped"] == "snapshot_size_limit"
    done = [e for e in on._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["refunds"]["records_dropped"] == "snapshot_size_limit"
    scan = {"scan_id": "1" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": [], "overlapping_claims": {}, "non_live_data_source": False,
            "ledger_events_created": 2, "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Refund anomalies | NOT COVERED — the refund records of this read would not fit" in md
    monkeypatch.setattr(svc_mod, "MAX_SNAPSHOT_BYTES", len(plain) - 1)       # without refunds it does not fit either
    still = _service(tmp_path, rfx.planted(), enabled=True)
    with pytest.raises(StoreError) as e:
        still.sync("acme")
    assert e.value.code == "STORE_SNAPSHOT_TOO_LARGE"
