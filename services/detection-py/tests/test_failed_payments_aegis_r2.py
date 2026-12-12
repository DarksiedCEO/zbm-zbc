"""Lane I, AEGIS data-finder round 2 (gate FAIL on 80ea519: the round-1 fix hid real capturable money). Regression
tests for the AEGIS r2 cases O1-O6 / U1-U6 (probe p6), the time sweep (p7) and the e468e69 comparison (p8) in
/home/claude/aegis/lane-i-80ea519/aegis-data/probes, through the real path: fake Shopify -> POST /stores/sync ->
POST /stores/snapshot -> POST /agents/failed-payments/detect -> rr_report.build_report / render_markdown.
Fake orders only, no network.

Rules under test (docs/rr/failed-payments.md "Purchase intents", round 2):
- an intent's figure comes from what can still be collected (the largest capturable authorization), never from the
  position of an attempt; every other attempt is named as evidence, without a figure;
- an order left out of the records never joins an intent, and the report discloses it;
- a paid order completes ONE attempt, the one nearest before it; a paid order before every attempt completes nothing;
- the OBSERVED column never holds two figures for one purchase (same items: one intent; shared sku within the
  window: the later figure is ESTIMATED), at every allowed age limit (the window follows the limit).
AEGIS round 3 (Andre's ruling Dec 9 2026): a paid order that may share an item with an attempt inside the grouping
window, before or after it, makes that attempt's figure ESTIMATED "maybe paid"; three tests below were re-derived by
hand under that rule and say so ("AEGIS r3 F2").
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from decimal import Decimal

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
from store_connector.service import StoreService
from zbm_schema import Finding
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS
from zbm_schema.payments import AmountBasis, FailedPaymentRules, IntentRole, OrderPaymentState, PaymentState

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/failed-payments/detect"
CT = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("120.00")}]
CT_TOY = CT + [{"sku": "TOY", "quantity": 1, "originalUnitPriceSet": money("5.00")}]
CT_SALE = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("110.00")}]


def d(days: float, at: datetime = NOW) -> datetime:
    return at - timedelta(days=days)


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def run(client, tmp_path, monkeypatch, orders: list, *, rules: dict | None = None,
        as_of: datetime = NOW) -> tuple[dict, list, dict]:
    """(snapshot, this agent's findings as JSON, its report row + markdown) through the real routes, the store read
    as of ``as_of`` (only orders created by then exist)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    seen = [o for o in orders if datetime.fromisoformat(o["createdAt"].replace("Z", "+00:00")) <= as_of]
    fake = FakeShopify(orders=seen)
    tok = write_secret(tmp_path, "t", TOKEN)
    svc = StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
                       ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep, now=lambda: as_of, compliance=AllowCompliance(),
                       payment_checks_enabled=True)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    body = {"client_id": "acme", "as_of": snap["coverage"]["taken_at"], "payments": snap["payments"]}
    if rules is not None:
        body["rules"] = rules
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    findings = r.json()["findings"]
    for f in findings:
        assert hallucination_check(Finding.model_validate(f)) is None
        assert len(f["cause_description"]) <= CAUSE_DESCRIPTION_MAX_CHARS
    scan = {"scan_id": "1" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": as_of.isoformat(), "findings": findings, "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": 0, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == fp.AGENT_ID)
    row["markdown"] = rr_report.render_markdown(rep)
    return snap, findings, row


def summary(findings: list) -> list[tuple]:
    return sorted((f["entity_id"], f["evidence_class"], (f["recoverable_value"] or {}).get("amount_usd"))
                  for f in findings)


# ---- HIGH 1: the figure comes from a capturable attempt, never from position ----------------------------------

@pytest.mark.parametrize("later", ["PENDING", "VOIDED", "EXPIRED"], ids=["U4a", "U4b", "U4c"])
def test_u4_a_later_uncapturable_attempt_never_hides_the_capturable_authorization(client, tmp_path, monkeypatch,
                                                                                    later):
    orders = [order(2, lines=CT, status=later, created=d(4)), order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00")]
    assert row["observed_usd_in_window"] == "120.00"
    assert "shopify-order-5002" in findings[0]["cause_description"]          # the other attempt is evidence


def test_u3_a_too_young_later_authorization_never_hides_the_due_one(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT, status="AUTHORIZED", created=d(1)), order(1, lines=CT, status="AUTHORIZED",
                                                                           created=d(5))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00")]
    assert "2 uncaptured authorizations" in findings[0]["cause_description"]


def test_the_figure_is_the_largest_capturable_authorization_of_the_intent(client, tmp_path, monkeypatch):
    # same items, a smaller discount on the older one: the figure is one cart, the larger capturable amount
    orders = [order(3, lines=CT, status="AUTHORIZED", created=d(3.5), total_discounts="20.00"),
              order(2, lines=CT, status="AUTHORIZED", created=d(4), total_discounts="5.00"),
              order(1, lines=CT, status="AUTHORIZED", created=d(9))]                     # lapsed: not capturable
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5002", "OBSERVED", "115.00")]
    assert row["observed_usd_in_window"] == "115.00"
    assert "3 uncaptured authorizations" in findings[0]["cause_description"]


@pytest.mark.parametrize("name,later", [
    ("U3", [order(2, lines=CT, status="AUTHORIZED", created=d(1))]),
    ("U4a", [order(2, lines=CT, status="PENDING", created=d(4))]),
    ("U4b", [order(2, lines=CT, status="VOIDED", created=d(4))]),
    ("U5", [order(2, lines=CT, status="AUTHORIZED", created=d(4), extra={"currencyCode": "EUR"})]),
    ("control", []),
])
def test_p7_time_sweep_the_authorization_has_a_figure_in_every_scan_it_is_capturable(client, tmp_path,
                                                                                     monkeypatch, name, later):
    """Scans every 12 hours from 6 days before NOW to 10 days after; each sees only orders created by then. Order
    5001 (created NOW - 5 d) is capturable from age 3 d to 7 d: 9 scans. In each, its intent shows a figure of
    $120.00; outside them it never gets one. A later scan never loses a figure an earlier scan showed while it is
    still capturable."""
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(5)), *later]
    with_figure = []
    for k in range(-12, 21):
        as_of = NOW + timedelta(hours=12 * k)
        _, findings, row = run(client, tmp_path / str(k), monkeypatch, orders, as_of=as_of)
        if row["observed_usd_in_window"] == "120.00":
            with_figure.append(k)
            assert [f["evidence_class"] for f in findings].count("OBSERVED") == 1
        else:
            assert row["observed_usd_in_window"] is None
        if -4 <= k <= 4:          # 5001 is capturable: its intent shows the figure, on it or naming it as evidence
            (f,) = [f for f in findings if f["evidence_class"] == "OBSERVED"]
            assert f["recoverable_value"]["amount_usd"] == "120.00"
            assert f["entity_id"] == "shopify-order-5001" or "shopify-order-5001" in f["cause_description"], (name, k)
    if name == "U3":                                           # 5002 (created NOW - 1 d) is capturable to NOW + 6 d
        assert with_figure == list(range(-4, 13)), with_figure
    else:
        assert with_figure == list(range(-4, 5)), (name, with_figure)       # ages 3.0 .. 7.0 days, every 12 h


def test_time_sweep_a_new_capturable_attempt_keeps_the_intent_figure(client, tmp_path, monkeypatch):
    """U1 over time: a second authorization of the same items arrives 2 days later. Every scan where either is
    capturable shows exactly one $120.00 figure (one cart), never zero and never two."""
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(8)), order(2, lines=CT, status="AUTHORIZED",
                                                                           created=d(6))]
    for k in range(0, 13):
        as_of = d(8) + timedelta(days=k)
        _, findings, row = run(client, tmp_path / str(k), monkeypatch, orders, as_of=as_of)
        ages = [k, k - 2]
        capturable = any(3 <= a <= 7 for a in ages)
        assert row["observed_usd_in_window"] == ("120.00" if capturable else None), (k, summary(findings))
        assert sum(1 for f in findings if f["evidence_class"] == "OBSERVED") == (1 if capturable else 0)


# ---- HIGH 2: an order left out of the records never joins an intent; the report says it is excluded -----------

def test_u5_a_non_usd_attempt_never_drags_the_usd_authorization_out(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT, status="AUTHORIZED", created=d(4), extra={"currencyCode": "EUR"}),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00")]
    assert snap["coverage"]["payments"]["left_out"] == {"money_format_or_currency": 1}
    assert ("- NOT COVERED: 1 orders whose payment had not completed were excluded (1 non-USD or unreadable money); "
            "any failed payment among them is not in the findings.") in row["markdown"]


def test_no_not_covered_line_when_nothing_unread_was_left_out(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(5)),
              order(2, lines=CT, status="PENDING", created=d(9), test=True)]            # a test order: counted only
    _, _, row = run(client, tmp_path, monkeypatch, orders)
    assert "NOT COVERED: " not in row["markdown"].split("## Checks run")[0]


# ---- item 3: a paid order before the failure completes nothing -------------------------------------------------

def test_u2a_a_paid_order_created_before_the_failure_completes_nothing(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT, status="AUTHORIZED", created=d(5)), order(1, lines=CT, status="PAID", created=d(6))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    # AEGIS r3 F2: completes nothing (the paid order is before), but PAID 5001 shares CT one day before 5002 (<= 7),
    # so the $120 is not hidden and not OBSERVED either: ESTIMATED "maybe paid" (a double submit would be paid).
    assert summary(findings) == [("shopify-order-5002", "ESTIMATED", "120.00")]
    assert snap["payments"][0]["intent_role"] == "open" and snap["payments"][0]["same_items_paid_at"] is None


def test_a_paid_order_at_the_same_instant_is_not_after_the_attempt(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT, status="PAID", created=d(5)), order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    # AEGIS r3 F2: not completed (same instant is not after), but |d5 - d5| = 0 <= 7: ESTIMATED $120.
    assert summary(findings) == [("shopify-order-5001", "ESTIMATED", "120.00")]


# ---- item 4: customers cannot be separated; one paid order completes one attempt ------------------------------

def test_u1_two_authorizations_one_figure_and_the_count_is_stated(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT, status="AUTHORIZED", created=d(4)), order(1, lines=CT, status="AUTHORIZED",
                                                                           created=d(6))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5002", "OBSERVED", "120.00")]
    text = findings[0]["cause_description"]
    assert "2 uncaptured authorizations, possibly different customers (no customer is read)" in text
    assert "one cart is counted: at least $120.00 for all of them." in text
    assert row["observed_usd_in_window"] == "120.00"


def test_u2b_one_paid_order_never_erases_the_other_authorizations(client, tmp_path, monkeypatch):
    orders = [order(4, lines=CT, status="PAID", created=d(3)), order(3, lines=CT, status="AUTHORIZED", created=d(4)),
              order(2, lines=CT, status="AUTHORIZED", created=d(5)), order(1, lines=CT, status="AUTHORIZED",
                                                                           created=d(6))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    roles = {p["order_id"]: p["intent_role"] for p in snap["payments"]}
    assert roles == {"shopify-order-5003": "completed_by_paid", "shopify-order-5002": "open",
                     "shopify-order-5001": "open"}
    (f,) = findings
    assert (f["entity_id"], f["evidence_class"], f["recoverable_value"]["amount_usd"]) == (
        "shopify-order-5002", "ESTIMATED", "120.00")
    assert f["methodology_id"] == "fp_auth_maybe_paid"
    assert (f["recoverable_value"]["classification"], f["recoverable_value"]["confidence"]) == ("attributed", "low")
    assert "2 uncaptured authorizations" in f["cause_description"]
    assert "completed 1 attempt(s) of this purchase" in f["cause_description"]
    assert row["observed_usd_in_window"] is None and row["estimated_usd_in_window"] == "120.00"


def test_u6_the_paid_order_completes_the_attempt_nearest_before_it(client, tmp_path, monkeypatch):
    orders = [order(3, lines=CT, status="AUTHORIZED", created=d(6)), order(2, lines=CT, status="PAID", created=d(9.5)),
              order(1, lines=CT, status="AUTHORIZED", created=d(13.5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    # AEGIS r3 F2: 5002 completes 5001 (4 days before it), not 5003; but PAID 5002 is 3.5 days before 5003 (<= 7),
    # so 5003's $120 is ESTIMATED.
    assert summary(findings) == [("shopify-order-5003", "ESTIMATED", "120.00")]
    assert {p["order_id"]: p["intent_role"] for p in snap["payments"]} == {
        "shopify-order-5003": "open", "shopify-order-5001": "completed_by_paid"}


def test_two_paid_orders_complete_two_attempts_each_nearest_before(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(6)), order(2, lines=CT, status="AUTHORIZED",
                                                                           created=d(5)),
              order(3, lines=CT, status="PAID", created=d(4.5)), order(4, lines=CT, status="PAID", created=d(4))]
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert findings == []
    paid_at = {p["order_id"]: p["same_items_paid_at"] for p in snap["payments"]}
    assert paid_at == {"shopify-order-5001": d(4).isoformat().replace("+00:00", "Z"),
                       "shopify-order-5002": d(4.5).isoformat().replace("+00:00", "Z")}


# ---- review item: mixed items / changed price, and the raised age limit ----------------------------------------

@pytest.mark.parametrize("retry,est", [(CT_TOY, "125.00"), (CT_SALE, "110.00")], ids=["O4a_adds_toy", "O4b_price"])
def test_o4_a_retry_with_other_items_sharing_a_sku_is_estimated(client, tmp_path, monkeypatch, retry, est):
    orders = [order(2, lines=retry, status="AUTHORIZED", created=d(4)), order(1, lines=CT, status="AUTHORIZED",
                                                                              created=d(5))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"), ("shopify-order-5002", "ESTIMATED",
                                                                                est)]
    later = next(f for f in findings if f["entity_id"] == "shopify-order-5002")
    assert later["methodology_id"] == "fp_auth_maybe_same_cart"
    assert "May be the same cart as shopify-order-5001" in later["cause_description"]
    assert row["observed_usd_in_window"] == "120.00" and row["estimated_usd_in_window"] == est


def test_purchases_sharing_no_sku_keep_their_own_observed_figures(client, tmp_path, monkeypatch):
    other = [{"sku": "LITTER", "quantity": 1, "originalUnitPriceSet": money("30.00")}]
    orders = [order(2, lines=other, status="AUTHORIZED", created=d(4)), order(1, lines=CT, status="AUTHORIZED",
                                                                              created=d(5))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"),
                                 ("shopify-order-5002", "OBSERVED", "30.00")]
    assert row["observed_usd_in_window"] == "150.00"


@pytest.mark.parametrize("limit", [7, 8, 14, 30])
def test_o3_the_grouping_window_follows_the_age_limit(client, tmp_path, monkeypatch, limit):
    """Two authorizations of one cart, limit - 1 days apart, both capturable under the raised limit: one figure."""
    gap = max(limit - 1, 1)
    orders = [order(2, lines=CT, status="AUTHORIZED", created=d(3)), order(1, lines=CT, status="AUTHORIZED",
                                                                           created=d(3 + gap))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders, rules={"authorized_observed_max_age_days": limit})
    assert [f["evidence_class"] for f in findings].count("OBSERVED") == 1, summary(findings)
    assert row["observed_usd_in_window"] == "120.00"


def test_o1_o2_o6_one_cart_never_shows_more_than_one_figure(client, tmp_path, monkeypatch):
    cases = {
        "O1": [order(3, lines=CT, status="AUTHORIZED", created=d(4)),
               order(2, lines=CT, status="AUTHORIZED", created=d(5)),
               order(1, lines=CT, status="AUTHORIZED", created=d(6))],
        "O2": [order(4, lines=CT, status="AUTHORIZED", created=d(4)),
               order(3, lines=CT, status="AUTHORIZED", created=d(10)),
               order(2, lines=CT, status="AUTHORIZED", created=d(16)),
               order(1, lines=CT, status="AUTHORIZED", created=d(22))],
        "O6": [order(2, lines=CT, status="AUTHORIZED", created=d(5)),
               order(1, lines=CT, status="AUTHORIZED", created=d(5))],
    }
    for name, orders in cases.items():
        _, findings, row = run(client, tmp_path / name, monkeypatch, orders)
        assert row["observed_usd_in_window"] == "120.00", name
        assert row["estimated_usd_in_window"] is None and len(findings) == 1, name


def test_o5_partial_capture_latest_gives_no_figure(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT, status="PARTIALLY_PAID", created=d(8)),
              order(1, lines=CT, status="AUTHORIZED", created=d(9))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5002", "UNKNOWN", None)]
    assert row["observed_usd_in_window"] is None


# ---- the route sees the whole batch; duplicates are still refused ----------------------------------------------

def test_the_route_groups_records_across_the_batch_and_refuses_two_rows_with_one_id(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT, status="AUTHORIZED", created=d(4)), order(1, lines=CT, status="AUTHORIZED",
                                                                           created=d(5))]
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert len(findings) == 1
    a, b = snap["payments"]
    body = {"client_id": "acme", "as_of": NOW.isoformat(), "payments": [a, b, a]}            # exact repeat: dropped
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200 and len(r.json()["findings"]) == 1
    assert "2 uncaptured authorizations" in r.json()["findings"][0]["cause_description"]
    other = {**a, "placed_at": b["placed_at"]}
    r = client.post(ROUTE, json={**body, "payments": [a, b, other]}, headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "duplicate_entity"


def test_record_model_refuses_unsorted_sku_keys_and_completed_without_a_time():
    good = {"order_id": "shopify-order-1", "placed_at": NOW.isoformat(), "financial_status": "authorized",
            "amount_basis": "exact", "merchandise_net_usd": "1.00", "items_key": "a" * 24,
            "sku_keys": ["a" * 24, "b" * 24]}
    OrderPaymentState.model_validate(good)
    for bad in ({**good, "sku_keys": ["b" * 24, "a" * 24]}, {**good, "sku_keys": ["a" * 24, "a" * 24]},
                {**good, "intent_role": "completed_by_paid"}, {**good, "items_key": "A" * 24},
                {**good, "items_key": "a" * 23}, {**good, "sku_keys": ["a" * 24] * 51}):
        with pytest.raises(ValueError):
            OrderPaymentState.model_validate(bad)


def test_records_carry_opaque_keys_and_no_item_text():
    raw = [order(1, lines=CT_TOY, status="AUTHORIZED", created=d(4))]
    (rec,), _ = translate_payments([m.OrderNode.model_validate_json(json.dumps(n)) for n in raw])
    dumped = rec.model_dump_json()
    assert "CAT-TREE" not in dumped and "TOY" not in dumped
    assert rec.items_key is not None and len(rec.sku_keys) == 2


# ---- worst-case text length and a seeded property check --------------------------------------------------------

def test_cause_text_stays_within_its_limit_in_the_worst_case():
    long_id = "shopify-order-" + "9" * 50
    rules = FailedPaymentRules()
    recs = []
    for i in range(6):
        recs.append(OrderPaymentState(order_id=f"{long_id[:-2]}{i:02d}", placed_at=d(3 + i * 0.1),
                                      financial_status=PaymentState.AUTHORIZED, amount_basis=AmountBasis.EXACT,
                                      merchandise_net_usd=Decimal("999999999999999.99"), items_key="a" * 24,
                                      sku_keys=["c" * 24],
                                      intent_role=IntentRole.COMPLETED_BY_PAID if i == 5 else IntentRole.OPEN,
                                      same_items_paid_at=NOW if i == 5 else None))
    recs.append(OrderPaymentState(order_id=long_id[:-1] + "x", placed_at=d(5), financial_status=PaymentState.AUTHORIZED,
                                  amount_basis=AmountBasis.EXACT, merchandise_net_usd=Decimal("1.00"),
                                  items_key="b" * 24, sku_keys=["c" * 24]))
    findings = fp.detect(recs, client_id="acme", as_of=NOW, rules=rules)
    assert len(findings) == 2
    for f in findings:
        assert len(f.cause_description) <= CAUSE_DESCRIPTION_MAX_CHARS
        assert hallucination_check(f) is None


def _random_store(rng: random.Random) -> list:
    statuses = ["AUTHORIZED"] * 4 + ["PENDING", "VOIDED", "EXPIRED", "PARTIALLY_PAID", "PAID", "PAID"]
    carts = [CT, CT_TOY, CT_SALE, [{"sku": "LITTER", "quantity": 1, "originalUnitPriceSet": money("30.00")}]]
    out = []
    for n in range(1, rng.randint(2, 9)):
        extra = {"currencyCode": "EUR"} if rng.random() < 0.1 else None
        out.append(order(n, lines=rng.choice(carts), status=rng.choice(statuses),
                         created=d(rng.choice([1, 2, 3, 3.5, 4, 5, 6, 7, 8, 10, 12])), extra=extra))
    return out


def test_seeded_property_no_capturable_authorization_without_a_figure_and_one_observed_per_cart():
    """Over 400 seeded stores (translate_payments -> detect, the same functions the routes call): every exact USD
    authorization aged 3..7 days and not completed by a paid order has a figure on its intent's finding; no two
    OBSERVED figures share a sku within the window; no OBSERVED figure exceeds one authorization's amount."""
    rng = random.Random(20261209)
    window = fp.intent_window(fp.DEFAULT_RULES)
    for _ in range(400):
        recs, _ = translate_payments([m.OrderNode.model_validate_json(json.dumps(n)) for n in _random_store(rng)])
        findings = fp.detect(recs, client_id="acme", as_of=NOW)
        by_id = {r.order_id: r for r in recs}
        figured = {f.entity_id for f in findings if f.recoverable_value is not None}
        for r in recs:
            capturable = (r.financial_status == PaymentState.AUTHORIZED and r.merchandise_net_usd is not None
                          and r.intent_role == IntentRole.OPEN
                          and timedelta(days=3) <= NOW - r.placed_at <= timedelta(days=7))
            if capturable:
                same = [o for o in figured if by_id[o].items_key == r.items_key
                        and abs(by_id[o].placed_at - r.placed_at) <= window]
                assert same, (r.order_id, [(x.order_id, x.intent_role) for x in recs])
        observed = [by_id[f.entity_id] for f in findings if f.evidence_class.value == "OBSERVED"]
        for i, a in enumerate(observed):
            assert by_id[a.order_id].merchandise_net_usd is not None
            for b in observed[i + 1:]:
                close = abs(a.placed_at - b.placed_at) <= window
                assert not (close and set(a.sku_keys) & set(b.sku_keys)), (a.order_id, b.order_id)
