"""Lane I tester (eng-leak-4): adversarial tests of the failed-payment / dunning check.

Written from the Lane I spec, not from the builder's tests. Boundaries (thresholds, re-order window, DST and odd UTC
offsets), money that is not plain USD cents, duplicate ids, test / cancelled / refunded orders, hostile route input,
and bounded time and memory at 100k orders. Fake data only.
"""

from __future__ import annotations

import gc
import json
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import code_app, money, order
from agents import failed_payments
from store_connector import shopify_models as m
from store_connector.payments import translate_payments
from test_lane_i_e2e import (AUTH, NOW, ROUTE, by_order, detect, line, make_store, node, run,
                             sync_and_snapshot)
from zbm_schema.payments import AmountBasis, FailedPaymentRules, OrderPaymentState, PaymentState

DAY = timedelta(days=1)
SEC = timedelta(seconds=1)
THRESHOLDS = {"AUTHORIZED": 3, "PENDING": 7, "PARTIALLY_PAID": 7, "EXPIRED": 7, "VOIDED": 7}


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


# ---- age threshold: exactly at, one second under, custom rules -------------------------------------------------

@pytest.mark.parametrize("status,days", sorted(THRESHOLDS.items()))
def test_exactly_at_threshold_flags_and_one_second_under_does_not(client, tmp_path, monkeypatch, status, days):
    nodes = [node(1, status, age=days * DAY, lines=[line("A", 1, "10.00")]),
             node(2, status, age=days * DAY - SEC, lines=[line("B", 1, "10.00")]),
             node(3, status, age=days * DAY + SEC, lines=[line("C", 1, "10.00")])]
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    assert sorted(by_order(findings)) == [1, 3]


def test_custom_thresholds_through_the_route(client, tmp_path, monkeypatch):
    nodes = [node(1, "AUTHORIZED", age=1 * DAY), node(2, "PENDING", age=2 * DAY), node(3, "EXPIRED", age=2 * DAY)]
    rules = {"authorized_min_age_days": 1, "pending_min_age_days": 2, "reorder_window_days": 2}
    _, findings = run(client, tmp_path, monkeypatch, nodes, rules=rules)
    assert sorted(by_order(findings)) == [1, 2, 3]


def test_order_placed_after_the_read_is_not_flagged(client, tmp_path, monkeypatch):
    nodes = [order(1, status="AUTHORIZED", created=NOW + timedelta(minutes=5))]
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    assert findings == []


# ---- timezones and DST ---------------------------------------------------------------------------------------

def _with_created(n: int, status: str, created: str, sku: str = "TZ", price: str = "10.00") -> dict:
    nd = order(n, status=status, lines=[line(sku, 1, price)])
    nd["createdAt"] = created
    return nd


def test_dst_fall_back_ambiguous_wall_clock_uses_the_real_instant(client, tmp_path, monkeypatch):
    """US DST ends 2026-11-01 02:00 PDT: 01:30 happens twice (-07:00, then -08:00), one hour apart."""
    now = datetime(2026, 11, 4, 8, 30, tzinfo=timezone.utc)          # exactly 3 days after 01:30 PDT
    nodes = [_with_created(1, "AUTHORIZED", "2026-11-01T01:30:00-07:00", "PDT"),
             _with_created(2, "AUTHORIZED", "2026-11-01T01:30:00-08:00", "PST")]
    make_store(tmp_path, monkeypatch, nodes, now=now)
    findings = detect(client, sync_and_snapshot(client))
    assert sorted(by_order(findings)) == [1]                          # PST one is 2d23h old


def test_dst_spring_forward_day_is_23_hours_and_age_counts_real_hours(client, tmp_path, monkeypatch):
    """US DST starts 2026-03-08: 3 calendar days across it are 71 real hours, which is under 3 days."""
    now = datetime(2026, 3, 10, 9, 0, tzinfo=timezone.utc)            # 02:00 PDT Mar 10
    nodes = [_with_created(1, "AUTHORIZED", "2026-03-07T02:00:00-08:00", "A"),     # 2026-03-07T10:00Z: 2d23h
             _with_created(2, "AUTHORIZED", "2026-03-07T01:00:00-08:00", "B")]     # 2026-03-07T09:00Z: 3d
    make_store(tmp_path, monkeypatch, nodes, now=now)
    findings = detect(client, sync_and_snapshot(client))
    assert sorted(by_order(findings)) == [2]


@pytest.mark.parametrize("created,flagged", [
    ("2026-10-22T02:00:00+14:00", True),     # 2026-10-21T12:00Z: exactly 3 days (local date is Oct 22)
    ("2026-10-21T00:00:00-12:00", True),     # 2026-10-21T12:00Z: exactly 3 days
    ("2026-10-21T17:30:01+05:30", False),    # 2026-10-21T12:00:01Z: one second under
])
def test_extreme_utc_offsets(client, tmp_path, monkeypatch, created, flagged):
    _, findings = run(client, tmp_path, monkeypatch, [_with_created(1, "AUTHORIZED", created)])
    dt = datetime.fromisoformat(created).astimezone(timezone.utc)
    assert ((NOW - dt) >= 3 * DAY) is flagged
    assert bool(findings) is flagged
    if findings:
        assert dt.date().isoformat() in findings[0]["cause_description"]       # cause states the UTC date


def test_as_of_with_an_offset_is_the_same_instant(client, tmp_path, monkeypatch):
    make_store(tmp_path, monkeypatch, [node(1, "AUTHORIZED", age=3 * DAY)])
    snap = sync_and_snapshot(client)
    shifted = NOW.astimezone(timezone(timedelta(hours=-10)))
    body = {"client_id": "acme", "as_of": shifted.isoformat(), "payments": snap["payments"]}
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200 and len(r.json()["findings"]) == 1


def test_naive_or_future_as_of_is_refused(client, tmp_path, monkeypatch):
    make_store(tmp_path, monkeypatch, [node(1, "AUTHORIZED", age=3 * DAY)])
    snap = sync_and_snapshot(client)
    for as_of in ("2026-10-24T12:00:00", (datetime.now(timezone.utc) + DAY).isoformat(), "yesterday"):
        r = client.post(ROUTE, json={"client_id": "acme", "as_of": as_of, "payments": snap["payments"]}, headers=AUTH)
        assert r.status_code == 422, (as_of, r.text)


# ---- re-order window ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("status", ["AUTHORIZED", "PENDING", "PARTIALLY_PAID", "EXPIRED", "VOIDED"])
def test_reorder_one_second_inside_and_outside_the_window(client, tmp_path, monkeypatch, status):
    placed = NOW - 20 * DAY
    items = [line("RE", 2, "15.00")]
    nodes = [order(1, status=status, created=placed, lines=items),
             order(2, status="PAID", created=placed + 7 * DAY, lines=items),             # exactly at: suppresses
             order(3, status=status, created=placed - DAY, lines=[line("RX", 1, "9.00")]),
             order(4, status="PAID", created=placed - DAY + 7 * DAY + SEC, lines=[line("RX", 1, "9.00")])]
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    assert sorted(by_order(findings)) == [3]


def test_reorder_rules_completed_statuses_and_what_does_not_count(client, tmp_path, monkeypatch):
    placed = NOW - 20 * DAY
    it = [line("S", 1, "12.00")]
    nodes = [
        order(1, status="EXPIRED", created=placed, lines=it),
        order(2, status="PARTIALLY_REFUNDED", created=placed + DAY, lines=it, refunded="1.00"),  # completed: suppresses
        order(3, status="EXPIRED", created=placed, lines=[line("T", 1, "12.00")]),
        order(4, status="PAID", created=placed + DAY, lines=[line("T", 1, "12.00")], test=True),  # test: no
        order(5, status="EXPIRED", created=placed, lines=[line("U", 1, "12.00")]),
        order(6, status="PAID", created=placed + DAY, lines=[line("U", 1, "12.00")], cancelled=True),  # cancelled: no
        order(7, status="EXPIRED", created=placed, lines=[line("V", 1, "12.00")]),
        order(8, status="PAID", created=placed - DAY, lines=[line("V", 1, "12.00")]),   # paid BEFORE: no
        order(9, status="EXPIRED", created=placed, lines=[line("W", 1, "12.00")]),
        order(10, status="PENDING", created=placed + DAY, lines=[line("W", 1, "12.00")]),  # not paid: no (and is
        #                                                       itself 19 days pending, so FP-2 flags it)
        order(11, status="EXPIRED", created=placed, lines=[line("X", 1, "12.00")]),
        order(12, status="PAID", created=placed + DAY, lines=[line("X", 1, "12.01")]),   # other price: no
    ]
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    assert sorted(by_order(findings)) == [3, 5, 7, 9, 10, 11]


def test_reorder_in_another_currency_is_not_the_same_items(client, tmp_path, monkeypatch):
    placed = NOW - 20 * DAY
    nodes = [order(1, status="EXPIRED", created=placed, lines=[line("CUR", 1, "10.00")]),
             order(2, status="PAID", created=placed + DAY, lines=[line("CUR", 1, "10.00", "CAD")],
                   extra={"currencyCode": "CAD"})]
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    assert sorted(by_order(findings)) == [1]


def test_no_customer_is_read_so_none_can_leak_into_the_snapshot(client, tmp_path, monkeypatch):
    """The spec's 'same customer' match: the connector never asks for a customer (ADR 0020 S11), so the builder
    matches re-orders by item signature. A store answer that carries customer data is refused whole."""
    for field in ("customer", "email"):
        bad = node(1, "AUTHORIZED", age=4 * DAY)
        bad[field] = {"email": "Buyer@Example.com"} if field == "customer" else "BUYER@example.com"
        make_store(tmp_path, monkeypatch, [bad])
        r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
        assert r.status_code == 502 and r.json()["detail"]["reason"] == "STORE_RESPONSE_INVALID"
    _, findings = run(client, tmp_path, monkeypatch, [node(1, "AUTHORIZED", age=4 * DAY)])
    assert findings[0]["customer_id"] == "not-collected"


# ---- currency and money --------------------------------------------------------------------------------------

def test_currency_mismatches_never_produce_a_usd_figure(client, tmp_path, monkeypatch):
    nodes = [node(1, "AUTHORIZED", age=4 * DAY, extra={"currencyCode": "EUR"},
                  lines=[line("E", 1, "10.00", "EUR")]),                                  # non-USD order: left out
             node(2, "AUTHORIZED", age=4 * DAY, lines=[line("M", 1, "10.00", "EUR")]),     # USD order, EUR line
             node(3, "AUTHORIZED", age=4 * DAY, lines=[line("D", 1, "10.00")])]
    nodes[2]["totalDiscountsSet"] = money("0.00", "CAD")                                    # discount in CAD
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    got = by_order(findings)
    assert sorted(got) == [2, 3]
    for f in got.values():
        assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
    assert snap["coverage"]["payments"]["left_out"] == {"money_format_or_currency": 1}


def test_negative_and_sub_cent_amounts_get_no_figure(client, tmp_path, monkeypatch):
    nodes = [node(1, "AUTHORIZED", age=4 * DAY, lines=[line("N", 1, "-5.00")]),
             node(2, "AUTHORIZED", age=4 * DAY, lines=[line("P", 1, "10.005")]),
             node(3, "AUTHORIZED", age=4 * DAY, lines=[line("Q", 1, "10.00")], total_discounts="-1.00"),
             node(4, "AUTHORIZED", age=4 * DAY, lines=[line("R", 1, "10.00")], total_discounts="10.00"),
             node(5, "AUTHORIZED", age=4 * DAY, lines=[line("S", 1, "0.00")])]
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    got = by_order(findings)
    assert sorted(got) == [1, 2, 3, 4, 5]
    assert all(f["recoverable_value"] is None and f["evidence_class"] == "UNKNOWN" for f in got.values())
    bases = {r["order_id"]: r["amount_basis"] for r in snap["payments"]}
    assert bases["shopify-order-5004"] == "not_positive" and bases["shopify-order-5001"] == "money_format"


@pytest.mark.parametrize("amount", [10.0, "NaN", "Infinity", "1e3", "0x10", " 10.00", "1" * 16 + ".00"])
def test_malformed_store_money_is_refused_not_guessed(client, tmp_path, monkeypatch, amount):
    nd = node(1, "AUTHORIZED", age=4 * DAY)
    nd["lineItems"]["nodes"][0]["originalUnitPriceSet"]["shopMoney"]["amount"] = amount
    make_store(tmp_path, monkeypatch, [nd])
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 502 and r.json()["detail"]["reason"] == "STORE_RESPONSE_INVALID"


def test_huge_amount_on_one_order_does_not_break_the_whole_store_read(client, tmp_path, monkeypatch):
    """A line Shopify's own model accepts (15 integer digits) times a quantity can exceed MAX_MONEY. That order must
    get no figure (or be left out); the read and the other orders' findings must survive."""
    big = node(1, "AUTHORIZED", age=4 * DAY, lines=[line("BIG", 2, "999999999999999.99")])
    ok = node(2, "AUTHORIZED", age=4 * DAY, lines=[line("OK", 1, "10.00")])
    make_store(tmp_path, monkeypatch, [big, ok])
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    got = by_order(detect(client, snap))
    assert got[2]["recoverable_value"]["amount_usd"] == "10.00"
    assert 1 not in got or got[1]["recoverable_value"] is None


def test_largest_exact_amount_stays_exact(client, tmp_path, monkeypatch):
    nd = node(1, "AUTHORIZED", age=4 * DAY, lines=[line("L", 1, "999999999999999.98"), line("M", 1, "0.01")])
    _, findings = run(client, tmp_path, monkeypatch, [nd])
    assert findings[0]["recoverable_value"]["amount_usd"] == "999999999999999.99"


@pytest.mark.parametrize("bad", [1.5, "NaN", "-1.00", "1e400", "0.001", "0.00", "Infinity", True, [], "1" * 40])
def test_hostile_amount_on_the_route_is_422_never_500(client, bad):
    rec = {"order_id": "shopify-order-1", "placed_at": "2026-10-01T00:00:00Z", "financial_status": "authorized",
           "amount_basis": "exact", "merchandise_net_usd": bad}
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": [rec]}, headers=AUTH)
    assert r.status_code == 422, (bad, r.status_code, r.text)


@pytest.mark.parametrize("patch", [
    {"financial_status": "paid"}, {"financial_status": "AUTHORIZED "}, {"amount_basis": "exact"},
    {"amount_basis": "money_format", "merchandise_net_usd": "5.00"}, {"placed_at": "2026-10-01T00:00:00"},
    {"same_items_paid_at": "2026-09-01T00:00:00Z"}, {"customer_email": "a@example.com"}, {"order_id": "a|b"},
])
def test_inconsistent_records_on_the_route_are_422(client, patch):
    rec = {"order_id": "shopify-order-1", "placed_at": "2026-10-01T00:00:00Z", "financial_status": "authorized",
           "amount_basis": "money_format", **patch}
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": [rec]}, headers=AUTH)
    assert r.status_code == 422, (patch, r.text)


@pytest.mark.parametrize("rules", [{"authorized_min_age_days": 0}, {"pending_min_age_days": 91},
                                   {"reorder_window_days": 3.5}, {"reorder_window_days": "7.5"},
                                   {"authorized_min_age_days": -1}, {"unknown": 1}])
def test_bad_rules_are_422(client, rules):
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": [], "rules": rules},
                    headers=AUTH)
    assert r.status_code == 422, (rules, r.text)


def test_batch_over_1000_records_is_refused(client):
    rec = {"placed_at": "2026-10-01T00:00:00Z", "financial_status": "pending", "amount_basis": "money_format"}
    payments = [{"order_id": f"shopify-order-{i}", **rec} for i in range(1001)]
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": payments}, headers=AUTH)
    assert r.status_code in (413, 422)


# ---- duplicates, test, cancelled, refunded ------------------------------------------------------------------

def test_duplicate_order_id_in_one_read_gives_one_finding(client, tmp_path, monkeypatch):
    a = node(1, "AUTHORIZED", age=4 * DAY)
    snap, findings = run(client, tmp_path, monkeypatch, [a, dict(a)])
    assert len(findings) == 1
    assert snap["coverage"]["payments"]["left_out"] == {"duplicate_in_read": 1}


def test_duplicate_id_read_as_paid_then_authorized_is_not_reported_as_unpaid(client, tmp_path, monkeypatch):
    """Paging is not a transaction: one order can be read twice with a status that changed between pages. The order
    checks keep the FIRST copy (translate: duplicate_in_read); the payment check must not report as uncaptured an
    order the same snapshot analyses as paid."""
    paid = node(1, "PAID", age=4 * DAY)
    stale = dict(paid, displayFinancialStatus="AUTHORIZED")
    snap, findings = run(client, tmp_path, monkeypatch, [paid, stale])
    analysed_as_paid = {o["order_id"] for o in snap["orders"]}
    reported = {f["entity_id"] for f in findings}
    assert not analysed_as_paid & reported


@pytest.mark.parametrize("status", sorted(THRESHOLDS))
def test_test_and_cancelled_orders_never_flagged(client, tmp_path, monkeypatch, status):
    nodes = [node(1, status, age=30 * DAY, test=True), node(2, status, age=30 * DAY, cancelled=True),
             node(3, status, age=30 * DAY, test=True, cancelled=True)]
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    assert findings == []
    assert snap["coverage"]["payments"]["left_out"] == {"cancelled": 1, "test_order": 2}


def test_cancelled_then_paid_again(client, tmp_path, monkeypatch):
    placed = NOW - 20 * DAY
    it = [line("CP", 1, "30.00")]
    nodes = [order(1, status="AUTHORIZED", created=placed, lines=it, cancelled=True),
             order(2, status="PAID", created=placed + DAY, lines=it)]
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    assert findings == []


def test_refunded_and_partially_refunded_never_flagged_and_refund_kills_the_figure(client, tmp_path, monkeypatch):
    nodes = [node(1, "REFUNDED", age=30 * DAY, refunded="100.00"),
             node(2, "PARTIALLY_REFUNDED", age=30 * DAY, refunded="10.00"),
             node(3, "AUTHORIZED", age=30 * DAY, refunded="10.00"),
             node(4, "AUTHORIZED", age=30 * DAY, lines=[{**line("Z", 2, "10.00"), "currentQuantity": 1}])]
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    got = by_order(findings)
    assert sorted(got) == [3, 4]
    assert all(f["recoverable_value"] is None for f in got.values())


def test_discounts_reduce_the_figure_and_never_raise_it(client, tmp_path, monkeypatch):
    nodes = [node(1, "AUTHORIZED", age=4 * DAY, lines=[line("D1", 4, "25.00")],
                  codes=[code_app("TEN", pct=10.0), code_app("FIVE", amount="5.00")])]
    _, findings = run(client, tmp_path, monkeypatch, nodes)
    assert findings[0]["recoverable_value"]["amount_usd"] == "85.00"           # 100 - 10 - 5


# ---- idempotence and order independence -----------------------------------------------------------------------

def test_route_result_does_not_depend_on_record_order(client, tmp_path, monkeypatch):
    nodes = [node(i, s, age=(10 + i) * DAY, lines=[line(f"O{i}", 1, "10.00")])
             for i, s in enumerate(sorted(THRESHOLDS) * 3, start=1)]
    make_store(tmp_path, monkeypatch, nodes)
    snap = sync_and_snapshot(client)
    a = detect(client, snap)
    snap_rev = {**snap, "payments": list(reversed(snap["payments"]))}
    b = detect(client, snap_rev)
    key = lambda f: f["finding_id"]  # noqa: E731
    strip = lambda fs: [{k: v for k, v in f.items() if k != "detected_at"} for f in sorted(fs, key=key)]  # noqa: E731
    assert strip(a) == strip(b) and len(a) == 15


# ---- 100k orders: bounded time and memory --------------------------------------------------------------------

def _nodes(n: int) -> list:
    statuses = ("AUTHORIZED", "PENDING", "PARTIALLY_PAID", "EXPIRED", "VOIDED", "PAID", "PAID", "REFUNDED")
    out = []
    for i in range(n):
        status = statuses[i % len(statuses)]
        sku = f"SKU-{i % 50}" if status in ("PAID", "REFUNDED") else f"U-{i}"    # checked orders: unique items
        raw = order(i, status=status, created=NOW - timedelta(minutes=7 * i + 1), lines=[line(sku, 1 + i % 3, "19.99")])
        out.append(m.OrderNode.model_validate_json(json.dumps(raw)))
    return out


def _measure(nodes: list) -> tuple[float, int, int]:
    gc.collect()
    tracemalloc.start()
    t0 = time.perf_counter()
    records, counts = translate_payments(nodes)
    findings = failed_payments.detect(records, client_id="acme", as_of=NOW)
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert counts["orders_checked"] == len(records)
    return elapsed, peak, len(findings)


def test_100k_orders_time_and_memory_stay_bounded_and_linear():
    small = _nodes(10_000)
    big = _nodes(100_000)
    t_small, m_small, f_small = _measure(small)
    t_big, m_big, f_big = _measure(big)
    assert f_big > f_small > 0
    assert t_big < 120.0, t_big                         # generous for a shared 2-core box under tracemalloc
    assert m_big < 512 * 1024 * 1024, m_big
    assert t_big < 25 * max(t_small, 0.05), (t_small, t_big)     # 10x input: no quadratic blow-up
    assert m_big < 20 * max(m_small, 1 << 20), (m_small, m_big)


def test_one_signature_shared_by_100k_paid_orders_is_not_quadratic():
    """Worst case for the re-order index: every order has the same items."""
    nodes = []
    for i in range(100_000):
        raw = order(i, status="PAID" if i % 2 else "AUTHORIZED", created=NOW - timedelta(seconds=30 * i + 1),
                    lines=[line("SAME", 1, "5.00")])
        nodes.append(m.OrderNode.model_validate_json(json.dumps(raw)))
    t0 = time.perf_counter()
    records, _ = translate_payments(nodes)
    assert time.perf_counter() - t0 < 60.0
    assert len(records) == 50_000
    # each authorization except the newest (i == 0) has a later paid copy within seconds
    assert sum(1 for r in records if r.same_items_paid_at is None) == 1


def test_detect_unit_level_boundaries_are_inclusive_at_threshold():
    """Direct detector check (no HTTP) used by the mutation spot-check."""
    placed = NOW - 3 * DAY
    rec = OrderPaymentState(order_id="shopify-order-1", placed_at=placed, financial_status=PaymentState.AUTHORIZED,
                            amount_basis=AmountBasis.EXACT, merchandise_net_usd=Decimal("12.34"),
                            same_items_paid_at=placed + 7 * DAY)
    assert failed_payments.detect([rec], client_id="acme", as_of=NOW) == []        # re-order exactly at window
    rec2 = rec.model_copy(update={"same_items_paid_at": placed + 7 * DAY + SEC})
    (f,) = failed_payments.detect([rec2], client_id="acme", as_of=NOW)
    assert f.evidence_class.value == "OBSERVED" and f.recoverable_value.amount_usd == Decimal("12.34")
    assert failed_payments.detect([rec2], client_id="acme", as_of=NOW - SEC) == []
    rules = FailedPaymentRules(authorized_min_age_days=4)
    assert failed_payments.detect([rec2], client_id="acme", as_of=NOW, rules=rules) == []


def test_duplicates_are_found_by_order_id_not_by_object_identity():
    """FP-T4 (round 2): translate_payments must treat one order id as one order whatever the caller passes."""
    raw = node(1, "AUTHORIZED", age=4 * DAY)
    one = m.OrderNode.model_validate_json(json.dumps(raw))
    for nodes in ([one, one], [one, m.OrderNode.model_validate_json(json.dumps(raw))]):
        records, counts = translate_payments(nodes)
        assert len(records) == 1 and counts["left_out"] == {"duplicate_in_read": 1}


def test_out_of_range_amount_is_named_and_counted(client, tmp_path, monkeypatch):
    big = node(1, "AUTHORIZED", age=4 * DAY, lines=[line("B1", 1, "999999999999999.99"), line("B2", 1, "0.01")])
    snap, findings = run(client, tmp_path, monkeypatch, [big])
    assert [r["amount_basis"] for r in snap["payments"]] == ["out_of_range"]
    assert findings[0]["recoverable_value"] is None and findings[0]["evidence_class"] == "UNKNOWN"
    assert snap["coverage"]["payments"]["without_exact_amount"] == 1
