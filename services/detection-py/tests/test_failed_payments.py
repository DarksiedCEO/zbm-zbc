"""Lane I: the failed-payments check (docs/rr/failed-payments.md). Builder's tests; fake orders only, no network.

Path covered end to end: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/failed-payments/detect ->
rr_report.build_report / render_markdown, with the payment-check switch on; and the switch-off default."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, money, order,
                          write_connections, write_secret)
from agents import failed_payments as fp
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.payments import translate_payments
from store_connector.service import StoreService, payment_checks_enabled
from zbm_schema import EvidenceClass, LeakCategory
from zbm_schema.payments import AmountBasis, FailedPaymentRules, OrderPaymentState, PaymentState

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ROUTE = "/agents/failed-payments/detect"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _nodes(raw: list) -> list:
    return [m.OrderNode.model_validate_json(json.dumps(n)) for n in raw]


def _line(sku: str, qty: int, price: str) -> dict:
    return {"sku": sku, "quantity": qty, "originalUnitPriceSet": money(price)}


def _state(status: PaymentState, *, days: float, net: str | None = "90.00", paid_after_days: float | None = None,
           oid: str = "shopify-order-1") -> OrderPaymentState:
    placed = NOW - timedelta(days=days)
    return OrderPaymentState(
        order_id=oid, placed_at=placed, financial_status=status,
        amount_basis=AmountBasis.EXACT if net is not None else AmountBasis.EDITED,
        merchandise_net_usd=Decimal(net) if net is not None else None,
        same_items_paid_at=placed + timedelta(days=paid_after_days) if paid_after_days is not None else None)


# ---- the detector ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status,threshold", [(PaymentState.AUTHORIZED, 3), (PaymentState.PENDING, 7),
                                              (PaymentState.PARTIALLY_PAID, 7), (PaymentState.EXPIRED, 7),
                                              (PaymentState.VOIDED, 7)])
def test_each_rule_fires_at_its_threshold_and_not_a_second_before(status, threshold):
    at = fp.detect([_state(status, days=threshold)], client_id="acme", as_of=NOW)
    assert len(at) == 1 and at[0].leak_category == LeakCategory.FAILED_PAYMENT
    before = _state(status, days=threshold - 1 / 86400)
    assert fp.detect([before], client_id="acme", as_of=NOW) == []


def test_thresholds_come_from_the_rules():
    rules = FailedPaymentRules(authorized_min_age_days=10, pending_min_age_days=2, reorder_window_days=1)
    found = fp.detect([_state(PaymentState.AUTHORIZED, days=5, oid="a"), _state(PaymentState.PENDING, days=2, oid="p"),
                       _state(PaymentState.EXPIRED, days=1, oid="e")], client_id="acme", as_of=NOW, rules=rules)
    assert sorted(f.entity_id for f in found) == ["e", "p"]


def test_a_paid_reorder_of_the_same_items_inside_the_window_suppresses_every_rule():
    for status in PaymentState:
        inside = _state(status, days=30, paid_after_days=7)
        outside = _state(status, days=30, paid_after_days=7 + 1 / 86400)
        assert fp.detect([inside], client_id="acme", as_of=NOW) == [], status
        assert len(fp.detect([outside], client_id="acme", as_of=NOW)) == 1, status


def test_uncaptured_authorization_with_an_exact_amount_is_observed_and_states_that_figure():
    (f,) = fp.detect([_state(PaymentState.AUTHORIZED, days=5, net="1234.50")], client_id="acme", as_of=NOW)
    assert f.evidence_class == EvidenceClass.OBSERVED
    assert f.recoverable_value.amount_usd == Decimal("1234.50")
    assert (f.recoverable_value.classification.value, f.recoverable_value.confidence.value) == ("observed", "medium")
    assert f.methodology_id == "fp_auth_uncaptured" and "$1234.50" in f.cause_description
    assert hallucination_check(f) is None
    assert f.customer_id == "not-collected" and f.entity_type.value == "order" and f.period_label is None


def test_no_exact_amount_and_the_other_states_claim_no_figure():
    states = [_state(PaymentState.AUTHORIZED, days=5, net=None, oid="a")] + [
        _state(s, days=20, oid=s.value) for s in PaymentState if s != PaymentState.AUTHORIZED]
    found = fp.detect(states, client_id="acme", as_of=NOW)
    assert len(found) == 5
    for f in found:
        assert f.evidence_class == EvidenceClass.UNKNOWN and f.recoverable_value is None
        assert "$" not in f.cause_description and hallucination_check(f) is None
    certainty = {f.entity_id: f.cause_certainty.value for f in found}
    assert certainty == {"a": "named", "pending": "named", "partially_paid": "named", "expired": "named",
                         "voided": "uncertain"}


def test_orders_placed_after_the_read_and_naive_as_of():
    assert fp.detect([_state(PaymentState.PENDING, days=-3)], client_id="acme", as_of=NOW) == []
    with pytest.raises(ValueError):
        fp.detect([], client_id="acme", as_of=NOW.replace(tzinfo=None))


def test_detection_is_deterministic():
    states = [_state(s, days=40, oid=s.value) for s in PaymentState]
    a = [f.model_dump(exclude={"detected_at"}) for f in fp.detect(states, client_id="acme", as_of=NOW)]
    b = [f.model_dump(exclude={"detected_at"}) for f in fp.detect(states, client_id="acme", as_of=NOW)]
    assert a == b and len(a) == 5


# ---- the snapshot records (store_connector.payments) -------------------------------------------------------

def test_merchandise_amount_is_exact_decimal_or_names_why_not():
    cases = {
        "exact": order(1, status="AUTHORIZED", lines=[_line("S", 3, "0.10")], total_discounts="0.05"),
        "lines_over_cap": order(2, status="AUTHORIZED", more_lines=True),
        "edited": order(3, status="AUTHORIZED", edited=True),
        "lines_changed": order(4, status="AUTHORIZED", lines=[{**_line("S", 2, "5.00"), "currentQuantity": 1}]),
        "refunded": order(5, status="AUTHORIZED", refunded="1.00"),
        "money_format": order(6, status="AUTHORIZED", lines=[_line("S", 1, "5.001")]),
        "no_discount_total": order(7, status="AUTHORIZED", extra={"totalDiscountsSet": None}),
        "not_positive": order(8, status="AUTHORIZED", lines=[_line("S", 1, "5.00")], total_discounts="5.00"),
    }
    records, counts = translate_payments(_nodes(list(cases.values())))
    got = {r.amount_basis.value: r.merchandise_net_usd for r in records}
    assert got == {**{k: None for k in cases}, "exact": Decimal("0.25")}
    assert counts["orders_checked"] == 8 and counts["without_exact_amount"] == 7


def test_same_items_paid_at_is_the_earliest_later_completed_order():
    a = [_line("A", 2, "50.00")]
    base = NOW - timedelta(days=20)
    nodes = [
        order(1, status="EXPIRED", lines=a, created=base),
        order(2, status="PAID", lines=a, created=base - timedelta(days=1)),                 # earlier: no
        order(3, status="PAID", lines=a, created=base + timedelta(days=5), test=True),      # test: no
        order(4, status="PAID", lines=a, created=base + timedelta(days=4), cancelled=True),  # cancelled: no
        order(5, status="PAID", lines=[_line("A", 2, "49.99")], created=base + timedelta(days=1)),  # other price
        order(6, status="REFUNDED", lines=a, created=base + timedelta(days=6), refunded="100.00"),
        order(7, status="PAID", lines=a, created=base + timedelta(days=9)),
        order(8, status="VOIDED", lines=[_line("Z", 1, "1.00")], created=base),
        order(9, status="PENDING", lines=a, created=base, more_lines=True),                 # no signature
    ]
    recs = {r.order_id: r for r in translate_payments(_nodes(nodes))[0]}
    # Re-pinned (Q-I6 item 1, Andre approved Dec 9 2026; hand-derived from docs/rr/failed-payments.md "Purchase
    # intents" item 2 with the AEGIS r3 F3 read window of 30 days): 5002 PAID is before 5001 (matches nothing),
    # 5003 is a test and 5004 a cancelled order (not paid orders), 5005 has another unit price (other items), 5006 is
    # fully REFUNDED (completes nothing); 5007 PAID, same items, 9 days after 5001 is inside the read's 30-day match
    # window, so it is matched: base + 9 d. (The check counts it as completed only inside its own grouping window,
    # 7 days by default, so under default rules 5001 is still reported.) Q-I6's "None" was the 7-day read window.
    assert recs["shopify-order-5001"].same_items_paid_at == base + timedelta(days=9)
    assert recs["shopify-order-5008"].same_items_paid_at is None
    assert recs["shopify-order-5009"].same_items_paid_at is None


def test_left_out_orders_are_counted_and_other_statuses_are_ignored():
    nodes = [order(1, status="PENDING", test=True), order(2, status="VOIDED", cancelled=True),
             order(3, status="AUTHORIZED", extra={"currencyCode": "EUR"}), order(4, status="PENDING"),
             order(4, status="PENDING"), order(5, status="PAID"), order(6, status="REFUNDED", refunded="100.00"),
             order(7, extra={"displayFinancialStatus": None})]
    records, counts = translate_payments(_nodes(nodes))
    assert [r.order_id for r in records] == ["shopify-order-5004"]
    assert counts["left_out"] == {"cancelled": 1, "duplicate_in_read": 1, "money_format_or_currency": 1,
                                  "test_order": 1}
    assert counts["by_status"] == {"pending": 1}


def test_record_model_refuses_inconsistent_records():
    good = _state(PaymentState.AUTHORIZED, days=5).model_dump()
    for bad in ({**good, "amount_basis": "edited"}, {**good, "merchandise_net_usd": None},
                {**good, "same_items_paid_at": good["placed_at"]}, {**good, "merchandise_net_usd": "-1.00"},
                {**good, "extra": 1}, {**good, "placed_at": "2026-10-01T00:00:00"}):
        with pytest.raises(ValueError):
            OrderPaymentState.model_validate(bad)


# ---- the switch --------------------------------------------------------------------------------------------

def test_switch_is_off_unless_exactly_1():
    assert payment_checks_enabled({}) is False
    for v in ("", "0", "true", "yes", "11"):
        assert payment_checks_enabled({"RR_STORE_PAYMENT_CHECKS_ENABLED": v}) is False
    assert payment_checks_enabled({"RR_STORE_PAYMENT_CHECKS_ENABLED": " 1 "}) is True


def _service(tmp_path, orders: list, *, enabled: bool) -> StoreService:
    fake = FakeShopify(orders=orders)
    tok = write_secret(tmp_path, "t", TOKEN)
    return StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
                        ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                        sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
                        payment_checks_enabled=enabled)


def test_switch_off_keeps_the_snapshot_exactly_as_before(tmp_path):
    raw = _fixture("failed_payments_planted.json")["orders"]
    off = _service(tmp_path, raw, enabled=False)
    off.sync("acme")
    snap = json.loads(off.snapshot("acme"))
    assert set(snap) == {"client_id", "snapshot_id", "data_source", "orders", "coverage"}
    assert "payments" not in snap["coverage"] and fp.AGENT_ID not in snap["coverage"]["agents"]
    # Re-pinned (Q-I6 item 2, Andre approved Dec 9 2026): off, the key is absent and the status equals main's
    # (docs/rr/failed-payments.md, AEGIS round 1 item 4).
    assert "payment_checks" not in off.status("acme")


def test_switch_on_adds_records_counts_and_coverage(tmp_path):
    raw = _fixture("failed_payments_planted.json")["orders"]
    on = _service(tmp_path, raw, enabled=True)
    out = on.sync("acme")
    snap = json.loads(on.snapshot("acme"))
    assert snap["coverage"]["agents"][fp.AGENT_ID]["covered"] is True
    assert snap["coverage"]["payments"]["orders_checked"] == len(snap["payments"]) == 12
    assert snap["coverage"]["payments"]["left_out"] == {"cancelled": 1, "money_format_or_currency": 1,
                                                        "test_order": 1}
    assert out["snapshot_id"] == snap["snapshot_id"]
    done = [e for e in on._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["payments"]["orders_checked"] == 12
    # Re-pinned (Q-I6 item 3, Andre approved Dec 9 2026): the record keys docs/rr/failed-payments.md "The snapshot
    # record" lists: intent_role, items_key, sku_keys (AEGIS r1/r2) and shared_item_paid_at (AEGIS r3 F2).
    for rec in snap["payments"]:
        assert set(rec) == {"order_id", "placed_at", "financial_status", "amount_basis", "merchandise_net_usd",
                            "same_items_paid_at", "intent_role", "items_key", "sku_keys", "shared_item_paid_at"}


# ---- the route and the end-to-end path ---------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api.app)


def _wire(tmp_path, monkeypatch, name: str) -> tuple[StoreService, dict]:
    fx = _fixture(name)
    svc = _service(tmp_path, fx["orders"], enabled=True)
    monkeypatch.setattr(api, "STORE", svc)
    return svc, fx


def _scan(client: TestClient, client_id: str) -> dict:
    """What a scan does with a snapshot that carries payment records (the orchestrator-go call is not wired yet:
    docs/rr/wiring-lane-i.md): every order agent on the orders, this agent on the payments, then the report input."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    r = client.post(ROUTE, json={"client_id": client_id, "as_of": snap["coverage"]["taken_at"],
                                 "payments": snap["payments"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    findings += r.json()["findings"]
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "1" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def test_planted_store_end_to_end_finds_every_planted_case_with_evidence(client, tmp_path, monkeypatch):
    svc, fx = _wire(tmp_path, monkeypatch, "failed_payments_planted.json")
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    mine = [f for f in scan["findings"] if f["agent_id"] == fp.AGENT_ID]
    got = {f["entity_id"]: {"evidence_class": f["evidence_class"],
                            "amount_usd": (f["recoverable_value"] or {}).get("amount_usd"),
                            "methodology_id": f["methodology_id"]} for f in mine}
    assert got == fx["expected_findings"]
    assert all(f["leak_category"] == "failed_payment" for f in mine)
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == fp.AGENT_ID)
    # Re-pinned (Q-I6 item 4, Andre approved Dec 9 2026; hand derivation in the fixture's "note" field): 6 findings,
    # $90.00 OBSERVED (5101 only), 5 without a figure.
    assert row["covered"] and row["findings"] == 6
    assert row["observed_usd_in_window"] == "90.00" and row["estimated_usd_in_window"] is None
    assert row["findings_without_figure"] == 5
    assert not [p for p in rep["projections"] if p["agent_id"] == fp.AGENT_ID]
    md = rr_report.render_markdown(rep)
    assert "| Failed and unpaid payments | yes | 6 | $90.00 | — | — |" in md
    assert "### Failed and unpaid payments — order `shopify-order-5101`" in md
    assert "**$90.00** · evidence OBSERVED · labels observed/medium · quotable" in md
    assert "The failed-payment check read 12 orders whose payment had not completed" in md
    assert "$150.00" not in md.split("## Findings")[1]          # the column total is never a headline figure


def test_clean_store_end_to_end_gives_zero_findings(client, tmp_path, monkeypatch):
    _wire(tmp_path, monkeypatch, "failed_payments_clean.json")
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert scan["findings"] == []
    rep = rr_report.build_report(scan)
    md = rr_report.render_markdown(rep)
    assert "| Failed and unpaid payments | yes | 0 | — | — | — |" in md
    assert "No findings in the covered checks for this window." in md


def test_route_needs_auth_and_refuses_bad_input(client):
    body = {"client_id": "acme", "as_of": NOW.isoformat(),
            "payments": [_state(PaymentState.AUTHORIZED, days=5).model_dump(mode="json")]}
    assert client.post(ROUTE, json=body).status_code == 401
    assert client.post(ROUTE, json=body, headers=AUTH).status_code == 200
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    for bad in ({**body, "as_of": future}, {**body, "as_of": "2026-10-24T12:00:00"},
                {**body, "rules": {"pending_min_age_days": 0}}, {**body, "rules": {"reorder_window_days": 91}},
                {**body, "rules": {"unknown": 1}}, {**body, "client_id": "a|b"},
                {**body, "payments": [{**body["payments"][0], "amount_basis": "edited"}]}):
        r = client.post(ROUTE, json=bad, headers=AUTH)
        assert r.status_code == 422, (bad, r.text)


def test_two_different_rows_with_one_order_id_are_refused(client):
    a = _state(PaymentState.AUTHORIZED, days=5).model_dump(mode="json")
    b = _state(PaymentState.AUTHORIZED, days=6).model_dump(mode="json")
    body = {"client_id": "acme", "as_of": NOW.isoformat(), "payments": [a, a]}
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200 and len(r.json()["findings"]) == 1
    r = client.post(ROUTE, json={**body, "payments": [a, b]}, headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "duplicate_entity"


# ---- round 1 (tester findings /home/claude/briefs/failedpay-findings.md) ----------------------------------

def test_fp_t1_an_amount_beyond_max_money_gets_no_figure_and_the_read_still_succeeds(tmp_path):
    huge = order(1, status="AUTHORIZED", created=NOW - timedelta(days=5),
                 lines=[_line("BIG", 2, "999999999999999.99")])
    many = order(2, status="AUTHORIZED", created=NOW - timedelta(days=5),
                 lines=[_line("MANY", 1_000_000_000, "999999999999999.99")] * 50)
    small = order(3, status="AUTHORIZED", created=NOW - timedelta(days=5), lines=[_line("S", 1, "10.00")])
    records, counts = translate_payments(_nodes([huge, many, small]))
    basis = {r.order_id: (r.amount_basis.value, r.merchandise_net_usd) for r in records}
    assert basis == {"shopify-order-5001": ("out_of_range", None), "shopify-order-5002": ("out_of_range", None),
                     "shopify-order-5003": ("exact", Decimal("10.00"))}
    svc = _service(tmp_path, [huge, many, small], enabled=True)
    svc.sync("acme")
    snap = json.loads(svc.snapshot("acme"))
    found = fp.detect([OrderPaymentState.model_validate(p) for p in snap["payments"]], client_id="acme", as_of=NOW)
    assert {f.entity_id: f.evidence_class.value for f in found} == {
        "shopify-order-5001": "UNKNOWN", "shopify-order-5002": "UNKNOWN", "shopify-order-5003": "OBSERVED"}


def test_fp_t2_the_first_copy_of_an_order_read_twice_decides_its_status():
    paid_first = [order(1, status="PAID", created=NOW - timedelta(days=5)),
                  order(1, status="AUTHORIZED", created=NOW - timedelta(days=5))]
    records, counts = translate_payments(_nodes(paid_first))
    assert records == [] and counts["left_out"] == {"duplicate_in_read": 1}
    auth_first = list(reversed(paid_first))
    records, counts = translate_payments(_nodes(auth_first))
    assert [r.order_id for r in records] == ["shopify-order-5001"] and counts["left_out"] == {}
    assert records[0].same_items_paid_at is None          # its own second copy is not a re-order


def test_a_record_the_model_refuses_is_counted_not_fatal(monkeypatch):
    import store_connector.payments as sp

    def refuse(*_a, **_k):
        raise ValueError("refused")
    monkeypatch.setattr(sp, "OrderPaymentState", refuse)
    records, counts = sp.translate_payments(_nodes([order(1, status="PENDING")]))
    assert records == [] and counts["left_out"] == {"schema_refused": 1}


def test_fp_t4_one_object_passed_twice_is_a_duplicate():
    (n,) = _nodes([order(1, status="AUTHORIZED", created=NOW - timedelta(days=4))])
    records, counts = translate_payments([n, n])
    assert len(records) == 1 and counts["orders_checked"] == 1
    assert counts["left_out"] == {"duplicate_in_read": 1}
