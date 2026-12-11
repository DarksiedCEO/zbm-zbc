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
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, allocation, code_app, conn,
                          money, order, with_refund_fields, without_refund_fields, write_connections, write_secret)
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


def _nodes(raw: list, *, refund_form: bool = True) -> list:
    """Parsed as the switch-on read parses them (the refund form, ADR 0020 amendment of Dec 9 2026), or plain."""
    if refund_form:
        return [m.OrderNodeRefunds.model_validate_json(json.dumps(with_refund_fields(n))) for n in raw]
    return [m.OrderNode.model_validate_json(json.dumps(without_refund_fields(n))) for n in raw]


def _rec(oid: str, lines: list[tuple[str, int, int, str]], *, refunded: str = "0.00", status: str = "paid",
         cancelled: bool = False, edited: bool = False, codes: tuple[str, ...] = (),
         lines_complete: bool = True, refund_lines: bool = True) -> OrderRefundRecord:
    """A record; ``refund_lines`` (default): as read with the refund form, the units taken off refunded at their
    price (rfx.with_refund_lines). False: as a record without refund lines."""
    r = OrderRefundRecord(
        order_id=oid, placed_at=NOW - timedelta(days=1), financial_status=FinancialStatus(status),
        cancelled=cancelled, edited=edited, refunded_usd=Decimal(refunded), lines_complete=lines_complete,
        lines=[RefundLine(sku=s, quantity=q, current_quantity=c, unit_price_usd=Decimal(p)) for s, q, c, p in lines],
        codes_complete=True, codes=list(codes))
    return rfx.with_refund_lines(r) if refund_lines and lines_complete else r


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

# Re-pinned in AEGIS round 1 (item 3): the allowance is now $90.00 + 12% of the item value (was max($50, 20%)).
@pytest.mark.parametrize("items,refunded,expected", [
    ("40.00", "134.80", None),           # exactly items + $90 + 12% ($4.80): not above
    ("40.00", "134.81", "0.01"),
    ("1000.00", "1210.00", None),        # $90 + 12% ($120) = $210
    ("1000.00", "1260.00", "50.00"),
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
    rules = RefundAnomalyRules(over_refund_allowance_usd=Decimal("10.00"), over_refund_allowance_pct=0)
    (f,) = ra.detect([r], client_id="acme", rules=rules)
    assert f.recoverable_value.amount_usd == Decimal("40.00")


# ---- R4: refund with no unit refunded ----------------------------------------------------------------------

def test_r4_threshold_share_and_minimum():
    at = _rec("o1", [("A", 2, 2, "50.00")], refunded="50.00", status="partially_refunded")
    (f,) = ra.detect([at], client_id="acme")
    # Re-pinned in AEGIS round 1 (item 2): UNKNOWN with no figure (was OBSERVED $50.00)
    assert (f.methodology_id, f.evidence_class) == ("refund_no_units", EvidenceClass.UNKNOWN)
    assert f.recoverable_value is None and f.cause_certainty.value == "uncertain"
    assert "Refund with no units returned" in f.cause_description and hallucination_check(f) is None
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
    assert a == b and len(a) == 5        # Dec 9 2026: CANDLE-5 is above its order total (R2), again flagged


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
    assert "refund_checks" not in off.status("acme")          # AEGIS round 1 (item 5): main's shape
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
        # Dec 9 2026 (ADR 0020 amendment): refund_lines_read and order_total_usd are new; nothing else
        assert set(rec) == {"order_id", "placed_at", "financial_status", "cancelled", "edited", "refunded_usd",
                            "lines_complete", "lines", "codes_complete", "codes", "refund_lines_read",
                            "order_total_usd"}
    # every refunded order's refund lines were read (one refund each, in USD, naming its own lines)
    assert snap["coverage"]["refunds"]["orders_refunded_lines_not_read"] == 1     # BULK-2: lines did not fit
    assert snap["coverage"]["refunds"]["orders_total_not_read"] == 0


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
    # Re-pinned in AEGIS round 1: R4 (5153) has no figure. Re-pinned Dec 9 2026 (order total read): R2 5151 is
    # $90.71 and 5152 $81.53 (refund - order total); with LAMP-9 $619.15: est. $791.39
    assert row["covered"] and row["findings"] == 5
    assert row["observed_usd_in_window"] is None and row["estimated_usd_in_window"] == "791.39"
    assert row["findings_without_figure"] == 2
    assert not [p for p in rep["projections"] if p["agent_id"] == ra.AGENT_ID]
    md = rr_report.render_markdown(rep)
    assert "| Refund anomalies | yes | 5 | — | est. $791.39 | — |" in md
    assert "### Refund anomalies — order `shopify-order-5153`" in md
    assert "**no dollar figure** · evidence UNKNOWN" in md and "**$150.00**" not in md
    assert "### Refund anomalies — SKU `LAMP-9`" in md and "**est. $619.15** · evidence ESTIMATED" in md
    assert "### Refund anomalies — discount code `spring50`" in md
    assert "The refund-anomaly check read 153 orders, 29 of them with a refund." in md
    assert "Left out of it: 1 money format or currency, 1 test order." in md
    assert "$791.39" not in md.split("## Findings")[1]          # the column total is never a headline figure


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


# ---- AEGIS fix round 1 (eng-leak-15; evidence /home/claude/aegis/lane-j-8bca5c1/aegis-data) ---------------------
# Guiding rule: a dollar figure never exceeds the money that moved, and never carries a stronger evidence class than
# the data supports.

def _route(client: TestClient, records: list[OrderRefundRecord], **extra) -> list[dict]:
    body = {"client_id": "acme", "refunds": [r.model_dump(mode="json") for r in records], **extra}
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["findings"]


def _hot_and_base(hot_refunded: str, *, hot_price: str = "80.00", status: str = "refunded") -> list:
    """25 one-unit HOT orders (10 with the unit taken off and ``hot_refunded`` refunded) and 100 BASE orders at
    $20.00 (2 refunded). HOT 40% vs 2%: share (rate - base) / rate = 0.95."""
    out = [_rec(f"hot-{i}", [("HOT", 1, 0 if i < 10 else 1, hot_price)],
                refunded=hot_refunded if i < 10 else "0.00", status=status if i < 10 else "paid") for i in range(25)]
    out += [_rec(f"base-{i}", [("BASE", 1, 0 if i < 2 else 1, "20.00")], refunded="20.00" if i < 2 else "0.00",
                 status="refunded" if i < 2 else "paid") for i in range(100)]
    return out


def test_aegis_r1_units_taken_off_with_nothing_refunded_give_no_figure(client):
    """P1 case A: an exchange (units off the order, $0 back) was $760.00 ESTIMATED; now no figure."""
    (f,) = [f for f in _route(client, _hot_and_base("0.00", status="paid")) if f["methodology_id"] == "refund_sku_rate"]
    assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
    assert "$" not in f["cause_description"]


def test_aegis_r1_a_refund_below_the_units_price_is_credited_at_most_the_refund(client):
    """P1 case B: $40.00 refunded on each of 10 $80.00 units was $760.00 in round 0, $380.00 in round 1, no figure in
    rounds 2-3. Dec 9 2026 (refund lines read): each order credits HOT with its refund line's money, never more than
    the order's refund: 10 x $40.00 x 0.95 = $380.00. Without refund lines the orders give no money and are disclosed."""
    (f,) = [f for f in _route(client, _hot_and_base("40.00")) if f["methodology_id"] == "refund_sku_rate"]
    assert f["evidence_class"] == "ESTIMATED" and f["recoverable_value"]["amount_usd"] == "380.00"
    not_read = [r.model_copy(update={"refund_lines_read": False,
                                     "lines": [li.model_copy(update={"refunded_subtotal_usd": None})
                                               for li in r.lines]}) for r in _hot_and_base("10.00")]
    (f,) = [f for f in _route(client, not_read) if f["methodology_id"] == "refund_sku_rate"]
    assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None and "$" not in f["cause_description"]
    assert "10 orders with this SKU's units taken off are not in any figure" in f["cause_description"]
    assert "refund lines not read or not usable: 10" in f["cause_description"]


def test_aegis_r1_a_discounted_unit_is_valued_at_the_price_paid(client):
    """Round-2 item 3: a unit sold at $40.00 under a recorded $40.00 line discount, refunded $40.00, goes into the
    figure at $40.00 (10 x $40.00 x 0.95 = $380.00), never at its $80.00 list price."""
    recs = [r.model_copy(update={"lines": [li.model_copy(update={"line_discount_usd": Decimal("40.00")})
                                           for li in r.lines]}) if r.order_id.startswith("hot-") else r
            for r in _hot_and_base("40.00")]
    (f,) = [f for f in _route(client, recs) if f["methodology_id"] == "refund_sku_rate"]
    assert f["evidence_class"] == "ESTIMATED" and f["recoverable_value"]["amount_usd"] == "380.00"
    assert "Refunded for these units on 10 orders, from the orders' refund lines" in f["cause_description"]
    assert ": $400.00." in f["cause_description"] and "$800.00" not in f["cause_description"]


def test_aegis_r1_values_units_at_the_net_paid_price_from_the_store(client, tmp_path, monkeypatch):
    """Through the real store path: a 50%-off code gives each $80.00 HOT line a $40.00 discountAllocation, which the
    connector carries. 8 orders refund the $40.00 paid; 2 refund $80.00 (the $40.00 refund line plus $40.00 of
    other money: shipping, tax). Dec 9 2026: the refund lines say $40.00 for HOT on all 10, so HOT is credited
    $400.00 and the other $80.00 is never HOT's (rounds 2-3 left those 2 orders out)."""
    nodes = []
    for i in range(25):
        hit = i < 10
        refunded = ("40.00" if i < 8 else "80.00") if hit else "0.00"
        nodes.append(order(i + 1, lines=[rfx._line("HOT", 1, "80.00", 0 if hit else 1)],
                           codes=[code_app("HALF50", pct=50)], status="REFUNDED" if hit else "PAID",
                           refunded=refunded))
    for i in range(100):
        hit = i < 2
        nodes.append(order(100 + i, lines=[rfx._line("BASE", 1, "20.00", 0 if hit else 1)],
                           status="REFUNDED" if hit else "PAID", refunded="20.00" if hit else "0.00"))
    monkeypatch.setattr(api, "STORE", _service(tmp_path, nodes, enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    hot = next(r for r in snap["refunds"] if r["order_id"] == "shopify-order-5001")
    assert hot["lines"][0]["line_discount_usd"] == "40.00" and hot["lines"][0]["unit_price_usd"] == "80.00"
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": snap["refunds"]}, headers=AUTH)
    (f,) = [f for f in r.json()["findings"] if f["methodology_id"] == "refund_sku_rate"]
    assert hot["refund_lines_read"] is True and hot["lines"][0]["refunded_subtotal_usd"] == "40.00"
    assert f["recoverable_value"]["amount_usd"] == "380.00"               # 10 x $40.00 x 0.95
    assert "not in any figure" not in f["cause_description"]


def test_aegis_r1_units_of_two_skus_on_one_order_are_credited_per_line():
    """Rounds 2-3: one refunded total could not be split between two SKUs taken off the same order, so neither got
    money. Dec 9 2026: the refund lines say $50.00 each. A 10 of 25 (40%) vs 10 of 125 (8%): share 0.8, so
    10 x $50.00 x 0.8 = $400.00 each; the two figures never exceed the $1,000.00 refunded."""
    recs = [_rec(f"pair-{i}", [("A", 1, 0 if i < 10 else 1, "50.00"), ("B", 1, 0 if i < 10 else 1, "50.00")],
                 refunded="100.00" if i < 10 else "0.00", status="refunded" if i < 10 else "paid")
            for i in range(25)]
    recs += [_rec(f"base-{i}", [("BASE", 1, 1, "20.00")]) for i in range(100)]
    found = [f for f in ra.detect(recs, client_id="acme") if f.methodology_id == "refund_sku_rate"]
    assert {f.entity_id: f.recoverable_value.amount_usd for f in found} == {"A": Decimal("400.00"),
                                                                           "B": Decimal("400.00")}
    for f in found:
        assert f.evidence_class == EvidenceClass.ESTIMATED and hallucination_check(f) is None
    # the lines say more than the order refunded ($60.00 + $60.00 against $100.00): which SKU got less cannot be
    # told, so neither is credited, and the orders are disclosed with their refund totals
    over = [rfx.with_refund_lines(r.model_copy(update={"lines": [li.model_copy(update={"refunded_subtotal_usd": None})
                                                                 for li in r.lines], "refund_lines_read": False}),
                                  {0: "50.00", 1: "50.00"} if r.order_id.startswith("pair-") and int(r.order_id[5:]) < 10
                                  else {}) for r in recs]
    over = [r.model_copy(update={"refunded_usd": Decimal("90.00")}) if r.refunded_usd > 0 and r.order_id.startswith("pair-")
            else r for r in over]
    found = [f for f in ra.detect(over, client_id="acme") if f.methodology_id == "refund_sku_rate"]
    assert {f.entity_id for f in found} == {"A", "B"}
    for f in found:
        assert f.recoverable_value is None and "refund lines above the order's refund: 10" in f.cause_description


def test_aegis_p7_exchanged_sku_never_takes_money_refunded_for_another_line_or_shipping(client):
    """P7: X1 HOT exchanged ($0) and an ACC unit refunded $80.00 on the same order gave HOT $361.29; X2 HOT
    exchanged with a $15.00 shipping refund gave HOT $147.50. The money for HOT was $0.00 in both."""
    def store(case: str) -> list:
        out = []
        for i in range(25):
            if i >= 10:
                out.append(_rec(f"hot-{i}", [("HOT", 1, 1, "80.00")]))
            elif case == "X1":   # the refund lines: $0.00 on HOT (exchanged), $80.00 on ACC
                out.append(rfx.with_refund_lines(_rec(f"hot-{i}", [("HOT", 1, 0, "80.00"), ("ACC", 1, 0, "80.00")],
                                                      refunded="80.00", status="partially_refunded",
                                                      refund_lines=False), {1: "80.00"}))
            else:                # no refund line at all: the $15.00 is a shipping refund
                out.append(rfx.with_refund_lines(_rec(f"hot-{i}", [("HOT", 1, 0, "80.00")], refunded="15.00",
                                                      status="partially_refunded", refund_lines=False), {}))
        out += [_rec(f"acc-{i}", [("ACC", 1, 1, "80.00")]) for i in range(200)]
        out += [_rec(f"base-{i}", [("BASE", 1, 0 if i < 2 else 1, "20.00")], refunded="20.00" if i < 2 else "0.00",
                     status="refunded" if i < 2 else "paid") for i in range(100)]
        return out
    for case in ("X1", "X2"):
        found = _route(client, store(case))
        assert all(f["recoverable_value"] is None for f in found if f["methodology_id"] == "refund_sku_rate"), case
        (hot,) = [f for f in found if f["entity_id"] == "HOT"]
        assert hot["evidence_class"] == "UNKNOWN", case
        assert "No money was refunded for these units" in hot["cause_description"], case
        assert "$" not in hot["cause_description"]


def test_aegis_p9_cent_rounding_never_lifts_figures_above_the_money_refunded():
    """P9: three SKUs at $0.02 each against $0.05 refunded (half-up per SKU). Now each order's money goes to one SKU
    at most, and a figure is never above its SKU's attributed money rounded down. Here: 5 orders each take 1 of 3
    $10.00 units off a line with a $0.02 discount (paid $9.99333..) and refund $10.00: $49.9666.. attributed. With a
    zero baseline the exact figure is $49.9666.., which half-up would make $49.97; it is $49.96."""
    recs = [_rec(f"a{i}", [("A", 3, 2 if i < 5 else 3, "10.00")], refunded="10.00" if i < 5 else "0.00",
                 status="partially_refunded" if i < 5 else "paid") for i in range(25)]
    recs = [r.model_copy(update={"lines": [r.lines[0].model_copy(update={"line_discount_usd": Decimal("0.02")})]})
            for r in recs]
    recs += [_rec(f"b{i}", [("BASE", 1, 1, "1.00")]) for i in range(100)]
    (f,) = ra.detect(recs, client_id="acme", rules=RefundAnomalyRules(rate_min_gap_points=1))
    assert f.recoverable_value.amount_usd == Decimal("49.96") <= Decimal("50.00")
    assert hallucination_check(f) is None
    # P9's own store: every refunded order has units of three SKUs, so no money is attributed and no figure is made
    p9 = [_rec(f"o{i}", [(s, 1, 0 if i < 5 else 1, "1.00") for s in ("A", "B", "C")],
               refunded="0.01" if i < 5 else "0.00", status="partially_refunded" if i < 5 else "paid")
          for i in range(25)]
    p9 += [_rec(f"b{i}", [("BASE", 1, 1, "1.00")]) for i in range(1000)]
    assert all(f.recoverable_value is None for f in ra.detect(p9, client_id="acme"))


def test_aegis_r2_cancelled_order_wording_and_rounding():
    """A cancelled order's over-refund says so; the figure is rounded down and the text's arithmetic holds:
    $120.00 - $10.01 - (the $91.2012 allowance shown rounded up, $91.21) = $18.78."""
    r = _rec("c1", [("A", 1, 0, "10.01")], refunded="120.00", status="refunded", cancelled=True)
    (f,) = ra.detect([r], client_id="acme")
    assert f.methodology_id == "refund_over_items" and f.recoverable_value.amount_usd == Decimal("18.78")
    assert "The order was cancelled." in f.cause_description and "allowance of $91.21" in f.cause_description
    assert hallucination_check(f) is None


def test_aegis_r1_never_exceeds_the_money_refunded_on_a_seeded_grid():
    """Invariant over many stores with known truth: each line's units taken off get a refund of $0 (exchange), a
    part, all, or all plus tax, and some orders add a shipping refund. Every R1 figure <= the money truly refunded for
    that SKU's units, and all R1 + R2 figures <= the money refunded in the store."""
    import random
    rng = random.Random(20261209)
    cent = Decimal("0.01")
    r1_figures = 0
    for _ in range(80):
        recs, truth = [], {}
        for i in range(rng.randint(80, 160)):
            lines, refunded = [], Decimal(0)
            for sku in rng.sample(["A", "B", "C", "D"], rng.randint(1, 2)):
                qty = rng.randint(1, 3)
                off = rng.choice([0, 0, 0, qty, rng.randint(0, qty)])
                price = Decimal(rng.choice(["0.01", "5.00", "19.99", "80.00", "250.00"]))
                disc = (price * qty * Decimal(rng.choice([0, 0, 10, 50])) / 100).quantize(cent)
                line = RefundLine(sku=sku, quantity=qty, current_quantity=qty - off, unit_price_usd=price,
                                  line_discount_usd=disc)
                paid = (line.net_value_usd * off / qty).quantize(cent)
                # the refund line's subtotal (before tax) and the tax refunded on it (never the SKU's money)
                sub, tax = rng.choice([(Decimal(0), Decimal(0)), (paid, Decimal(0)), ((paid / 2).quantize(cent),
                                       Decimal(0)), (paid, (paid * Decimal("0.0925")).quantize(cent))])
                truth[sku] = truth.get(sku, Decimal(0)) + sub
                refunded += sub + tax
                lines.append(line.model_copy(update={"refunded_subtotal_usd": sub}))
            refunded += rng.choice([Decimal(0), Decimal(0), Decimal("7.99"), Decimal("15.00"), Decimal("400.00")])
            recs.append(OrderRefundRecord(order_id=f"o{i}", placed_at=NOW, financial_status=FinancialStatus.PAID,
                                          cancelled=False, edited=False, refunded_usd=refunded, lines_complete=True,
                                          lines=lines, codes_complete=True, codes=[], refund_lines_read=True))
        found = ra.detect(recs, client_id="acme", rules=RefundAnomalyRules(rate_ratio_pct=101, rate_min_gap_points=1,
                                                                          sku_min_units_refunded=1))
        figures = Decimal(0)
        for f in found:
            if f.recoverable_value is None:
                continue
            figures += f.recoverable_value.amount_usd
            if f.methodology_id == "refund_sku_rate":
                r1_figures += 1
                assert f.recoverable_value.amount_usd <= truth[f.entity_id], (f.entity_id, f.cause_description)
        assert figures <= sum((r.refunded_usd for r in recs), Decimal(0))
    assert r1_figures >= 20                       # the grid does exercise R1 figures, not only no-figure cases


def test_aegis_r4_no_units_refund_is_unknown_with_no_figure_on_the_shipping_grid(client):
    """P2 R4 grid: shipping-only refunds ($4.99-$89.99) on $10-$1,000 orders were 18 OBSERVED figures; the
    observation is kept, with no figure and no dollar amount in its text."""
    recs = []
    for i, items in enumerate(["10.00", "25.00", "40.00", "50.00", "75.00", "100.00", "150.00", "200.00", "250.00",
                               "300.00", "400.00", "500.00", "750.00", "1000.00"]):
        for j, ship in enumerate(["4.99", "7.99", "9.99", "14.99", "19.99", "24.99", "29.99", "34.99", "49.99",
                                  "89.99"]):
            recs.append(_rec(f"s{i}-{j}", [("X", 1, 1, items)], refunded=ship, status="partially_refunded"))
    found = _route(client, recs)
    assert found and {f["methodology_id"] for f in found} == {"refund_no_units"}
    for f in found:
        assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
        assert "Refund with no units returned" in f["cause_description"] and "$" not in f["cause_description"]
    # P2 counted 18: two more now ($89.99 back on $10.00 and $25.00 of items) were R2 under the old allowance and are
    # inside the new one, so R4 observes them: S >= $25.00 and items <= 2 x S
    assert len(found) == 20


def test_aegis_r2_full_refunds_with_tax_to_11_5_and_shipping_to_89_99_are_never_flagged(client):
    """P2 R2 grid: 770 legitimate full refunds (items + shipping + tax on items) gave 130 flags ($3,399.85)."""
    recs, k = [], 0
    for items in ["10.00", "25.00", "40.00", "50.00", "75.00", "100.00", "150.00", "200.00", "250.00", "300.00",
                  "400.00", "500.00", "750.00", "1000.00"]:
        for ship in ["0.00", "4.99", "7.99", "9.99", "14.99", "19.99", "24.99", "29.99", "34.99", "49.99", "89.99"]:
            for tax in ["0", "7.25", "9.5", "10.25", "11.5"]:
                v = Decimal(items)
                refunded = v + Decimal(ship) + (v * Decimal(tax) / 100).quantize(Decimal("0.01"), "ROUND_HALF_UP")
                recs.append(_rec(f"g{k}", [("X", 1, 0, items)], refunded=str(refunded), status="refunded"))
                k += 1
    assert len(recs) == 770
    assert [f for f in _route(client, recs) if f["methodology_id"] == "refund_over_items"] == []
    # a real over-refund is still caught, ESTIMATED: $200.00 on $40.00 of items, allowance $90.00 + $4.80
    (f,) = _route(client, [_rec("big", [("X", 1, 0, "40.00")], refunded="200.00", status="refunded")])
    assert f["evidence_class"] == "ESTIMATED" and f["recoverable_value"]["amount_usd"] == "65.20"
    # still configurable per request
    tight = {"over_refund_allowance_usd": "10.00", "over_refund_allowance_pct": 0}
    (g,) = _route(client, [_rec("t", [("X", 1, 0, "40.00")], refunded="90.00", status="refunded")], rules=tight)
    assert g["recoverable_value"]["amount_usd"] == "40.00"


def test_aegis_rf2_a_cap_between_switch_off_and_the_dropped_note_never_fails_the_sync(client, tmp_path,
                                                                                         monkeypatch):
    """P4: with the cap 100 bytes over the switch-off snapshot, the switch-on sync failed whole
    (STORE_SNAPSHOT_TOO_LARGE). Now it serves exactly the switch-off snapshot and the ledger says what was dropped."""
    import store_connector.service as svc_mod
    (tmp_path / "off").mkdir()
    off = _service(tmp_path / "off", rfx.planted(), enabled=False)
    off.sync("acme")
    plain = off.snapshot("acme")
    for cap in (len(plain), len(plain) + 100, len(plain) + 420):
        monkeypatch.setattr(svc_mod, "MAX_SNAPSHOT_BYTES", cap)
        (tmp_path / str(cap)).mkdir()
        on = _service(tmp_path / str(cap), rfx.planted(), enabled=True)
        monkeypatch.setattr(api, "STORE", on)
        r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
        assert r.status_code == 200, (cap, r.text)
        snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
        assert snap.status_code == 200 and snap.content == plain
        done = [e for e in on._ledger.events if e["event_type"] == "rr_store_read_completed"]
        counts = done[0]["payload"]["refunds"]
        assert counts["records_dropped"] == counts["coverage_note_dropped"] == "snapshot_size_limit"
    # with room for the note, the note is served (RF-2 as before)
    monkeypatch.setattr(svc_mod, "MAX_SNAPSHOT_BYTES", len(plain) + 2000)
    (tmp_path / "room").mkdir()
    monkeypatch.setattr(api, "STORE", _service(tmp_path / "room", rfx.planted(), enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    assert snap["coverage"]["agents"][ra.AGENT_ID]["covered"] is False
    assert "coverage_note_dropped" not in snap["coverage"]["refunds"]


def test_aegis_status_has_no_refund_key_when_the_switch_is_off(client, tmp_path, monkeypatch):
    """P3: status() gained refund_checks even when off; off, its keys are main's."""
    main_keys = {"budget", "client_id", "connected", "credential_kind", "data_source", "kill_switch", "reason", "shop",
                 "snapshot_id", "snapshot_taken_at"}
    for enabled in (False, True):
        (tmp_path / str(enabled)).mkdir()
        monkeypatch.setattr(api, "STORE", _service(tmp_path / str(enabled), rfx.planted(), enabled=enabled))
        r = client.get("/stores/acme/status", headers=AUTH)
        assert r.status_code == 200, r.text
        body = r.json()
        if enabled:
            assert body.pop("refund_checks") is True
        assert set(body) == main_keys


def test_aegis_connector_carries_line_discounts_and_refuses_impossible_ones():
    ok = order(1, lines=[rfx._line("A", 2, "50.00")], codes=[code_app("TEN", pct=10)])
    over = order(2, lines=[rfx._line("A", 1, "10.00")], allocations=[[allocation(0, "10.01")]])
    cad = order(3, lines=[rfx._line("A", 1, "10.00")],
                allocations=[[{"allocatedAmountSet": {"shopMoney": {"amount": "1.00", "currencyCode": "CAD"}},
                               "discountApplication": {"index": 0}}]])
    records, counts = translate_refunds(_nodes([ok, over, cad]))
    assert [r.order_id for r in records] == ["shopify-order-5001"]
    line = records[0].lines[0]
    assert line.line_discount_usd == Decimal("10.00") and line.net_value_usd == Decimal("90.00")
    assert counts["left_out"] == {"money_format_or_currency": 1, "schema_refused": 1}


def test_aegis_r1_cause_text_stays_within_its_limit_with_every_reason_and_the_longest_sku():
    """Found running AEGIS's p8 fuzz in round 2: a finding naming several not-attributable reasons went over the
    1,024-character cause limit and the whole detect call raised. Worst case: a 64-character SKU, every reason (Dec 9
    2026: refund lines not read; lines above the order's refund), large counts, a figure and the disclosed dollars."""
    sku = "S" * 64
    recs = []
    for i in range(400):
        hit = i % 2 == 0
        kind = i % 10
        if not hit:
            recs.append(_rec(f"o{i}", [(sku, 1, 1, "999.99")]))
        elif kind in (0, 6):
            recs.append(_rec(f"o{i}", [(sku, 1, 0, "999.99")], refunded="999.99", status="refunded"))
        elif kind in (2, 8):
            recs.append(_rec(f"o{i}", [(sku, 1, 0, "999.99")], refunded="5.00", status="partially_refunded",
                             refund_lines=False))
        else:
            recs.append(rfx.with_refund_lines(_rec(f"o{i}", [(sku, 1, 0, "999.99"), ("Z", 1, 0, "1.00")],
                                                   refunded="5.00", status="partially_refunded",
                                                   refund_lines=False), {0: "999.99", 1: "1.00"}))
    recs += [_rec(f"b{i}", [("BASE", 1, 1, "1.00")]) for i in range(1000)]
    (f,) = [f for f in ra.detect(recs, client_id="acme") if f.entity_id == ra.entity_id_for(sku)]
    assert f.recoverable_value is not None and len(f.cause_description) <= 1024
    for label in ra.NOT_ATTRIBUTABLE.values():
        assert label in f.cause_description
    assert "their refunds total $" in f.cause_description
    assert hallucination_check(f) is None
    # far beyond any real store (1,000 orders a read): every count huge, the largest money, a 64-character SKU
    from collections import Counter
    from fractions import Fraction
    t = ra._Tally(total=10**14, hit=10**14 - 1, value=Fraction(99999999999999999, 100), attributed_orders=10**6,
                  not_attributable=Counter({k: 10**6 for k in ra.NOT_ATTRIBUTABLE}),
                  not_attributable_usd=Fraction(99999999999999999, 100))
    assert len(ra._sku_finding("\u00e9" * 64, t, 1, 10**14, "acme").cause_description) <= 1024
