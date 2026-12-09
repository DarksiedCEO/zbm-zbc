"""Lane I, AEGIS data-finder round 1 (money path; gate FAIL on e468e69). Regression tests for cases C1-C8 and
probes p3 / p5 of /home/claude/aegis/lane-i-e468e69/aegis-data/probes, all through the real path:
fake Shopify -> POST /stores/sync -> POST /stores/snapshot -> POST /agents/failed-payments/detect ->
rr_report.build_report / render_markdown. Fake orders only, no network.

Rule under test (docs/rr/failed-payments.md "Purchase intents"): an OBSERVED figure never overstates recoverable
money. Same-items attempts within the re-order window are one purchase intent with at most one finding; a paid
attempt completes at most one intent (nearest in time); a fully refunded order completes nothing; an authorization
older than ``authorized_observed_max_age_days`` (default 7) keeps its finding but loses its figure.
"""

from __future__ import annotations

import random
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, money, order,
                          write_connections, write_secret)
from agents import failed_payments as fp
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector.service import StoreService
from zbm_schema import Finding

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/failed-payments/detect"
CART = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("120.00")}]
LAPSED_TEXT = "authorization likely expired; recapture not assumed"
# The status keys of main (87e98a58), from the AEGIS p1_main.out probe output.
MAIN_STATUS_KEYS = {"budget", "client_id", "connected", "credential_kind", "data_source", "kill_switch", "reason",
                    "shop", "snapshot_id", "snapshot_taken_at"}


def d(days: float, seconds: int = 0):
    return NOW - timedelta(days=days, seconds=seconds)


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _service(tmp_path, orders: list, *, enabled: bool = True) -> StoreService:
    fake = FakeShopify(orders=orders)
    tok = write_secret(tmp_path, "t", TOKEN)
    return StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
                        ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                        sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(),
                        payment_checks_enabled=enabled)


def run(client, tmp_path, monkeypatch, orders: list, rules: dict | None = None) -> tuple[dict, list, dict]:
    """(snapshot, failed-payments findings as JSON, this agent's report row) through the real routes."""
    monkeypatch.setattr(api, "STORE", _service(tmp_path, orders))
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
    scan = {"scan_id": "1" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": 0, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": snap["snapshot_id"],
            "store_coverage": snap["coverage"]}
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == fp.AGENT_ID)
    row["markdown"] = rr_report.render_markdown(rep)
    return snap, findings, row


def summary(findings: list) -> list[tuple]:
    return sorted((f["entity_id"], f["evidence_class"], (f["recoverable_value"] or {}).get("amount_usd"))
                  for f in findings)


def roles(snap: dict) -> dict[str, str]:
    return {p["order_id"]: p["intent_role"] for p in snap["payments"]}


# ---- item 1 (HIGH): one purchase intent, at most one finding --------------------------------------------------

def test_p3_c1_two_uncaptured_authorizations_of_one_cart_count_once(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CART, status="AUTHORIZED", created=d(4)),
              order(1, lines=CART, status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5002", "OBSERVED", "120.00")]     # the latest attempt only
    assert row["observed_usd_in_window"] == "120.00" and row["findings"] == 1
    assert row["markdown"].count("evidence OBSERVED · labels observed/medium · quotable") == 1
    assert roles(snap) == {"shopify-order-5002": "latest_attempt", "shopify-order-5001": "earlier_attempt"}
    assert "reported once for all of them" in findings[0]["cause_description"]


def test_p3_c1_exact_probe_ages_give_one_finding_and_no_double_count(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CART, status="AUTHORIZED", created=d(9)),
              order(1, lines=CART, status="AUTHORIZED", created=d(10))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5002", "UNKNOWN", None)]          # 9 days: past the 7-day bound
    assert row["observed_usd_in_window"] is None


def test_c2_authorized_then_pending_reorder_is_one_finding_without_a_figure(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CART, status="PENDING", created=d(9)),
              order(1, lines=CART, status="AUTHORIZED", created=d(10))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5002", "UNKNOWN", None)]
    assert findings[0]["methodology_id"] == "fp_pending_unpaid"
    assert row["observed_usd_in_window"] is None


def test_c2_a_pending_original_and_an_authorized_retry_report_the_retry(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CART, status="AUTHORIZED", created=d(4)),
              order(1, lines=CART, status="PENDING", created=d(9))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5002", "OBSERVED", "120.00")]
    assert row["observed_usd_in_window"] == "120.00"


def test_the_intent_waits_while_its_latest_attempt_is_too_young(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CART, status="AUTHORIZED", created=d(1)),
              order(1, lines=CART, status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert findings == []          # the customer is mid-retry; the earlier attempt is never reported on its own


def test_attempts_chain_through_the_window_and_split_past_it(client, tmp_path, monkeypatch):
    chained = [order(1, lines=CART, status="EXPIRED", created=d(20)),
               order(2, lines=CART, status="VOIDED", created=d(13)),           # exactly 7 days later: same intent
               order(3, lines=CART, status="AUTHORIZED", created=d(6))]        # 7 days later again: same intent
    _, findings, _ = run(client, tmp_path, monkeypatch, chained)
    assert summary(findings) == [("shopify-order-5003", "OBSERVED", "120.00")]
    split = [order(1, lines=CART, status="AUTHORIZED", created=d(6, seconds=1)),
             order(2, lines=CART, status="AUTHORIZED", created=d(13, seconds=2))]   # 7 days + 1 s apart: two
    _, findings, row = run(client, tmp_path, monkeypatch, split)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00"),
                                 ("shopify-order-5002", "UNKNOWN", None)]          # older one past 7 days
    assert row["observed_usd_in_window"] == "120.00"


def test_c3_one_paid_attempt_in_the_intent_suppresses_the_whole_intent(client, tmp_path, monkeypatch):
    orders = [order(3, lines=CART, status="PAID", created=d(8)),
              order(2, lines=CART, status="AUTHORIZED", created=d(9)),
              order(1, lines=CART, status="AUTHORIZED", created=d(10))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert findings == [] and row["observed_usd_in_window"] is None
    assert set(roles(snap).values()) == {"completed_by_paid"}


def test_a_paid_attempt_before_the_failed_one_also_completes_its_intent(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CART, status="AUTHORIZED", created=d(4)),
              order(1, lines=CART, status="PAID", created=d(5))]
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert findings == []
    assert snap["payments"][0]["same_items_paid_at"] is None        # the paid attempt was not after this order


# ---- item 3a: one paid order completes at most one intent, the nearest in time --------------------------------

def test_one_paid_order_completes_only_the_nearest_intent(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CART, status="AUTHORIZED", created=d(16)),
              order(2, lines=CART, status="PAID", created=d(10)),       # 6 days after 5001, 3 days before 5003
              order(3, lines=CART, status="AUTHORIZED", created=d(7))]  # 9 days after 5001: a separate intent
    snap, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "UNKNOWN", None)]
    assert roles(snap) == {"shopify-order-5001": "only_attempt", "shopify-order-5003": "completed_by_paid"}


def test_a_tie_goes_to_the_intent_before_the_paid_order(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CART, status="AUTHORIZED", created=d(15)),
              order(2, lines=CART, status="PAID", created=d(10)),
              order(3, lines=CART, status="AUTHORIZED", created=d(5))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5003", "OBSERVED", "120.00")]
    assert row["observed_usd_in_window"] == "120.00"


def test_two_paid_orders_complete_two_intents(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CART, status="AUTHORIZED", created=d(15)),
              order(2, lines=CART, status="PAID", created=d(10)),
              order(4, lines=CART, status="PARTIALLY_REFUNDED", created=d(9), refunded="10.00"),
              order(3, lines=CART, status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert findings == []


# ---- item 3b: quantities summed per (sku, unit price, currency) -----------------------------------------------

def test_c4_a_paid_reorder_split_over_two_lines_is_the_same_items(client, tmp_path, monkeypatch):
    two = [{"sku": "LITTER", "quantity": 2, "originalUnitPriceSet": money("30.00")}]
    split = [{"sku": "LITTER", "quantity": 1, "originalUnitPriceSet": money("30.00")},
             {"sku": "LITTER", "quantity": 1, "originalUnitPriceSet": money("30.00")}]
    orders = [order(2, lines=split, status="PAID", created=d(9)), order(1, lines=two, status="AUTHORIZED",
                                                                         created=d(10))]
    _, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert findings == [] and row["observed_usd_in_window"] is None
    other_price = [{"sku": "LITTER", "quantity": 1, "originalUnitPriceSet": money("30.00")},
                   {"sku": "LITTER", "quantity": 1, "originalUnitPriceSet": money("29.00")}]
    orders = [order(2, lines=other_price, status="PAID", created=d(4)),
              order(1, lines=two, status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "60.00")]       # not the same items


# ---- item 3c: a fully refunded re-order completes nothing --------------------------------------------------------

def test_c5_a_fully_refunded_reorder_does_not_suppress(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CART, status="REFUNDED", created=d(4), refunded="120.00"),
              order(1, lines=CART, status="AUTHORIZED", created=d(5))]
    snap, findings, row = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "OBSERVED", "120.00")]
    assert row["observed_usd_in_window"] == "120.00"
    assert snap["payments"][0]["same_items_paid_at"] is None
    probe = [order(2, lines=CART, status="REFUNDED", created=d(9), refunded="120.00"),
             order(1, lines=CART, status="AUTHORIZED", created=d(10))]
    _, findings, _ = run(client, tmp_path, monkeypatch, probe)
    assert summary(findings) == [("shopify-order-5001", "UNKNOWN", None)]           # stands; 10 days: no figure


def test_a_partially_refunded_reorder_still_completes_the_purchase(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CART, status="PARTIALLY_REFUNDED", created=d(4), refunded="20.00"),
              order(1, lines=CART, status="AUTHORIZED", created=d(5))]
    _, findings, _ = run(client, tmp_path, monkeypatch, orders)
    assert findings == []


# ---- C6-C8: money that is not plain USD cents, and the partly paid overlap (regressions) ---------------------

@pytest.mark.parametrize("raw", [
    order(1, lines=[{"sku": "X", "quantity": 1, "originalUnitPriceSet": money("10.00", "CAD")}],
          status="AUTHORIZED", created=d(5)),
    order(1, lines=CART, status="AUTHORIZED", created=d(5), extra={"totalDiscountsSet": money("5.00", "CAD")}),
    order(1, lines=[{"sku": "X", "quantity": 1, "originalUnitPriceSet": money("10.500")}], status="AUTHORIZED",
          created=d(5)),
    order(1, lines=CART, status="PARTIALLY_PAID", created=d(10)),
], ids=["C6a_cad_line", "C6b_cad_discount_total", "C7_three_decimals", "C8_partially_paid"])
def test_c6_c8_no_figure_unless_the_amount_is_exact_usd(client, tmp_path, monkeypatch, raw):
    _, findings, row = run(client, tmp_path, monkeypatch, [raw])
    assert summary(findings) == [("shopify-order-5001", "UNKNOWN", None)]
    assert row["observed_usd_in_window"] is None


# ---- item 2: an OBSERVED figure only while the authorization is plausibly capturable ---------------------------

@pytest.mark.parametrize("age,observed", [(timedelta(days=3), True), (timedelta(days=7), True),
                                          (timedelta(days=7, seconds=1), False), (timedelta(days=30), False),
                                          (timedelta(days=59), False)])
def test_p5_stale_authorization_keeps_the_finding_and_loses_the_figure(client, tmp_path, monkeypatch, age,
                                                                         observed):
    _, (f,), row = run(client, tmp_path, monkeypatch, [order(1, lines=CART, status="AUTHORIZED",
                                                                 created=NOW - age)])
    if observed:
        assert (f["evidence_class"], f["recoverable_value"]["amount_usd"]) == ("OBSERVED", "120.00")
        assert f["methodology_id"] == "fp_auth_uncaptured" and LAPSED_TEXT not in f["cause_description"]
    else:
        assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
        assert f["methodology_id"] == "fp_auth_likely_lapsed" and f["cause_certainty"] == "named"
        assert LAPSED_TEXT in f["cause_description"].lower() and "$" not in f["cause_description"]
        assert row["observed_usd_in_window"] is None


def test_the_observed_age_bound_is_a_rule_from_1_to_30_days(client, tmp_path, monkeypatch):
    raw = [order(1, lines=CART, status="AUTHORIZED", created=d(30))]
    _, (f,), _ = run(client, tmp_path, monkeypatch, raw, rules={"authorized_observed_max_age_days": 30})
    assert f["evidence_class"] == "OBSERVED"
    _, (f,), _ = run(client, tmp_path, monkeypatch, [order(1, lines=CART, status="AUTHORIZED", created=d(4))],
                     rules={"authorized_observed_max_age_days": 3})
    assert f["evidence_class"] == "UNKNOWN"
    rec = {"order_id": "shopify-order-1", "placed_at": d(4).isoformat(), "financial_status": "authorized",
           "amount_basis": "exact", "merchandise_net_usd": "1.00"}
    for bad in (0, 31, -1, "7.5"):
        r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": [rec],
                                     "rules": {"authorized_observed_max_age_days": bad}}, headers=AUTH)
        assert r.status_code == 422, (bad, r.text)


# ---- item 4: wording, and the status with the switch off -------------------------------------------------------

def test_cause_states_what_the_figure_is_without_a_tax_claim(client, tmp_path, monkeypatch):
    raw = [order(1, lines=CART, status="AUTHORIZED", created=d(4), total_discounts="20.00")]
    _, (f,), _ = run(client, tmp_path, monkeypatch, raw)
    text = f["cause_description"]
    assert "after recorded order discounts (may include shipping discounts): $100.00" in text
    assert "at most the authorized amount" in text and "tax" not in text.lower()


def test_status_omits_payment_checks_when_the_switch_is_off(tmp_path):
    (tmp_path / "off").mkdir()
    (tmp_path / "on").mkdir()
    off = _service(tmp_path / "off", [], enabled=False)
    assert set(off.status("acme")) == MAIN_STATUS_KEYS
    on = _service(tmp_path / "on", [], enabled=True)
    st = on.status("acme")
    assert set(st) == MAIN_STATUS_KEYS | {"payment_checks"} and st["payment_checks"] is True


def test_status_route_with_the_switch_off_equals_main(client, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "STORE", _service(tmp_path, [], enabled=False))
    r = client.get("/stores/acme/status", headers=AUTH)
    assert r.status_code == 200, r.text
    assert set(r.json()) == MAIN_STATUS_KEYS


# ---- determinism ------------------------------------------------------------------------------------------------

def test_intents_do_not_depend_on_the_order_of_the_read(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CART, status="AUTHORIZED", created=d(16)),
              order(2, lines=CART, status="PAID", created=d(10)),
              order(3, lines=CART, status="AUTHORIZED", created=d(7)),
              order(4, lines=CART, status="AUTHORIZED", created=d(4)),
              order(5, lines=CART, status="AUTHORIZED", created=d(4))]          # same instant: id decides
    want = None
    for seed in range(5):
        shuffled = list(orders)
        random.Random(seed).shuffle(shuffled)
        (tmp_path / str(seed)).mkdir()
        snap, findings, _ = run(client, tmp_path / str(seed), monkeypatch, shuffled)
        got = (summary(findings), roles(snap))
        want = want or got
        assert got == want
    assert want[0] == [("shopify-order-5001", "UNKNOWN", None)]
    assert want[1]["shopify-order-5003"] == "completed_by_paid"
