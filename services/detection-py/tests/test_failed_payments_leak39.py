"""Lane I (failed payments), Dec 11 2026 fix lane eng-leak-39 on 0d645f1 (AEGIS-confirmed), Andre-approved changes:

1. p16: a cancelled order Shopify still marks paid (not refunded) counts as an order in which money moved: an
   authorization sharing an item with it inside the grouping window is ESTIMATED, never OBSERVED; it completes nothing;
   the report discloses how many were counted.
2. p14: an attempt the read matched to a paid order of the same items, outside the grouping window, never says "no paid
   order of the same items was matched to this attempt".
3. Customer identity (Order.customer.id only, own switch, default off): see the customer section below.

Every test drives the real path unless it says otherwise: fake Shopify -> POST /stores/sync -> POST /stores/snapshot ->
POST /agents/failed-payments/detect -> rr_report. Fake orders only, no network.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _payment_kind import kind, no_figure_in
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost, money,
                          only_asked, order, plain, write_connections, write_secret)
from agents import failed_payments as fp
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.service import StoreService
from zbm_schema import Finding
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/failed-payments/detect"
CT = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("120.00")}]
CT_SALE = [{"sku": "CAT-TREE", "quantity": 1, "originalUnitPriceSet": money("110.00")}]
# no SKU, but an item Shopify knows (L7: without a variant id nothing is matched, test_orders_audit_fields.py)
NO_SKU = [{"sku": None, "quantity": 1, "originalUnitPriceSet": money("120.00"), "variant": {"legacyResourceId": "7"}}]
NO_REORDER = "no paid order of the same items was matched to this attempt"
MAYBE_PAID = "may already be paid for; check before capturing"


def d(days: float) -> datetime:
    return NOW - timedelta(days=days)


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


class CustomerShopify(FakeShopify):
    """FakeShopify that also answers the customer-id orders query (m.ORDERS_QUERY_WITH_CUSTOMER); ``customers`` maps
    an order's legacyResourceId to the customer node to serve (absent: no customer key in the node)."""

    def __init__(self, *a, customers: dict | None = None, **kw):
        super().__init__(*a, **kw)
        self.customers = customers or {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        q = getattr(m, "ORDERS_QUERY_WITH_CUSTOMER", None)
        if q is None or plain(body.get("query")) != q:
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        if request.headers.get("x-shopify-access-token") != TOKEN:
            return httpx.Response(401, content=b'{"errors":"[API] Invalid API key or access token"}')
        nodes = []
        for n in self.shops["acme-store"]:
            n = dict(n)
            if n["legacyResourceId"] in self.customers:
                n["customer"] = self.customers[n["legacyResourceId"]]
            nodes.append(only_asked(n, body["query"]))
        v = body["variables"]
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        return self.json({"data": {"orders": {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                           "endCursor": f"c:{nxt}" if page else None},
                                              "nodes": page}},
                          "extensions": cost()})


def service(tmp_path: Path, fake: FakeShopify, *, as_of: datetime = NOW, ledger: MemoryLedger | None = None,
            **switches) -> StoreService:
    tmp_path.mkdir(parents=True, exist_ok=True)
    tok = write_secret(tmp_path, "t", TOKEN)
    kw = dict(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
              ledger=ledger if ledger is not None else MemoryLedger(), transport=fake.transport,
              monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: as_of, compliance=AllowCompliance(),
              payment_checks_enabled=True)
    kw.update(switches)
    return StoreService(**kw)


def run(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, orders: list[dict], *,
        customers: dict | None = None, rules: dict | None = None, as_of: datetime = NOW,
        **switches) -> tuple[dict, list[dict], dict, StoreService, CustomerShopify]:
    """(snapshot, findings JSON, report row with markdown, service, fake) through the real routes."""
    fake = CustomerShopify(orders=orders, customers=customers)
    svc = service(tmp_path, fake, as_of=as_of, **switches)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    body: dict[str, Any] = {"client_id": "acme", "as_of": snap["coverage"]["taken_at"], "payments": snap["payments"]}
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
    return snap, findings, row, svc, fake


def summary(findings: list[dict]) -> list[tuple[str, str, str | None, str]]:
    return sorted((f["entity_id"], kind(f),
                   f["methodology_id"]) for f in findings)


# ==== 1. p16: cancelled orders Shopify still marks paid ==========================================================

@pytest.mark.parametrize("status", ["PAID", "PARTIALLY_REFUNDED", "PARTIALLY_PAID"])
def test_p16_cancelled_order_still_marked_paid_lowers_a_sharing_authorization_to_estimated(
        client, tmp_path, monkeypatch, status):
    """p16 repro: a cancelled order still marked paid (any money-moved state) sharing CAT-TREE 1 day before a $120
    authorization: ESTIMATED fp_auth_maybe_paid $120 (was OBSERVED), disclosed in coverage, ledger and report."""
    orders = [order(2, lines=CT_SALE, status=status, cancelled=True, created=d(6)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row, svc, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "lowered", "fp_auth_maybe_paid")]
    (f,) = findings
    assert MAYBE_PAID in f["cause_description"]
    assert "a cancelled one that the store still marks paid counts" in f["methodology"]
    assert datetime.fromisoformat(snap["payments"][0]["shared_item_paid_at"]) == d(6)
    pc = snap["coverage"]["payments"]
    assert pc["cancelled_still_paid"] == 1 and pc["left_out"].get("cancelled", 0) == (status == "PARTIALLY_PAID")
    assert pc["matched_to_paid"] == {}            # it completes nothing
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["payments"]["cancelled_still_paid"] == 1
    assert ("- 1 cancelled order that Shopify still marks paid (not refunded) counted as orders in which money moved: "
            "an authorization sharing an item with one inside the grouping window gets an estimated figure, never an "
            "observed one. They complete no attempt.") in row["markdown"]
    assert no_figure_in(row)


def test_p16_control_the_same_order_not_cancelled_is_unchanged(client, tmp_path, monkeypatch):
    orders = [order(2, lines=CT_SALE, status="PAID", created=d(6)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row, _, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "lowered", "fp_auth_maybe_paid")]
    assert "cancelled_still_paid" not in snap["coverage"]["payments"]
    assert "still marks paid (not refunded)" not in row["markdown"]


def test_p16_cancelled_paid_order_of_the_same_items_after_the_attempt_completes_nothing(client, tmp_path, monkeypatch):
    """A cancelled PAID re-order of the SAME items 1 day after: not a completion (the finding stays), but ESTIMATED."""
    orders = [order(2, lines=CT, status="PAID", cancelled=True, created=d(4)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, _, _, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "lowered", "fp_auth_maybe_paid")]
    rec = snap["payments"][0]
    assert rec["intent_role"] == "open" and rec["same_items_paid_at"] is None
    assert snap["coverage"]["payments"]["matched_to_paid"] == {}


@pytest.mark.parametrize("kind", ["refunded", "test", "far"])
def test_p16_what_does_not_lower_the_class(client, tmp_path, monkeypatch, kind):
    """A cancelled REFUNDED order (money went back), a cancelled TEST order, or a cancelled PAID order outside the
    7-day window: the authorization stays OBSERVED $120."""
    status, test, created = {"refunded": ("REFUNDED", False, d(6)), "test": ("PAID", True, d(6)),
                             "far": ("PAID", False, d(13))}[kind]
    orders = [order(2, lines=CT_SALE, status=status, cancelled=True, test=test, created=created),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, findings, row, _, _ = run(client, tmp_path, monkeypatch, orders)
    assert summary(findings) == [("shopify-order-5001", "open", "fp_auth_uncaptured")]
    assert snap["coverage"]["payments"].get("cancelled_still_paid") == (1 if kind == "far" else None)
    assert no_figure_in(row)


# ==== 2. p14: an attempt matched to a paid order outside the grouping window ======================================

MATCHED_OUTSIDE = ("a paid order of the same items placed 2026-10-14 12:00 UTC was matched to this attempt, but it is "
                   "outside the 7-day grouping window, so it is not counted as completing this purchase")


@pytest.mark.parametrize("status,start", [
    ("PENDING", "Order still waiting for payment (placed 2026-10-04 12:00 UTC, 20 days before the store read); "),
    ("AUTHORIZED", "Payment authorized but never captured (placed 2026-10-04 12:00 UTC, 20 days before the store "
                   "read); "),
    ("EXPIRED", "Payment authorization expired without being captured (placed 2026-10-04 12:00 UTC, 20 days before the "
                "store read); the order was not cancelled and "),
    ("VOIDED", "Payment authorization voided on an order that was not cancelled (placed 2026-10-04 12:00 UTC, 20 days "
               "before the store read); "),
    ("PARTIALLY_PAID", "Order only partly paid (placed 2026-10-04 12:00 UTC, 20 days before the store read); the "
                       "balance was "
                       "never collected and "),
])
def test_p14_matched_outside_the_window_never_says_no_paid_order_was_matched(client, tmp_path, monkeypatch, status,
                                                                             start):
    """p14 repro: a PAID order of the same items 10 days after a 20-day-old attempt. The read matches it (role
    completed_by_paid, counted in the report's matched line); outside the 7-day window it does not complete the attempt,
    which is reported - and its cause now says what the record and the report say."""
    orders = [order(2, lines=CT, status="PAID", created=d(10)), order(1, lines=CT, status=status, created=d(20))]
    snap, findings, row, _, _ = run(client, tmp_path, monkeypatch, orders)
    (rec,) = snap["payments"]
    assert rec["intent_role"] == "completed_by_paid" and datetime.fromisoformat(rec["same_items_paid_at"]) == d(10)
    assert snap["coverage"]["payments"]["matched_to_paid"] == {status.lower(): 1}
    (f,) = findings
    cause = f["cause_description"]
    assert cause.startswith(start + MATCHED_OUTSIDE + ". ")
    assert NO_REORDER not in cause
    assert kind(f) == "none"
    assert "had a later paid order of the same items matched to them" in row["markdown"]


def test_p14_the_same_match_inside_a_wider_window_completes_the_attempt(client, tmp_path, monkeypatch):
    """Consistency: with a 30-day grouping window (authorized_observed_max_age_days=30) the same match is inside it, so
    the attempt is completed and not reported; the report's matched line still discloses it."""
    orders = [order(2, lines=CT, status="PAID", created=d(10)), order(1, lines=CT, status="PENDING", created=d(20))]
    snap, findings, row, _, _ = run(client, tmp_path, monkeypatch, orders,
                                    rules={"authorized_observed_max_age_days": 30})
    assert findings == [] and snap["coverage"]["payments"]["matched_to_paid"] == {"pending": 1}
    assert "had a later paid order of the same items matched to them" in row["markdown"]


def test_p14_an_unmatched_attempt_keeps_the_original_words(client, tmp_path, monkeypatch):
    orders = [order(1, lines=CT, status="PENDING", created=d(20))]
    _, findings, _, _, _ = run(client, tmp_path, monkeypatch, orders)
    (f,) = findings
    assert NO_REORDER in f["cause_description"] and "outside the" not in f["cause_description"]


def test_p14_hand_built_record_with_a_paid_order_outside_the_window_says_so(client):
    """Route only (hand-built record, the field's documented use): same_items_paid_at 8 days after, default role."""
    rec = {"order_id": "shopify-order-1", "placed_at": d(20).isoformat(), "financial_status": "expired",
           "amount_basis": "money_format", "same_items_paid_at": d(12).isoformat()}
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": [rec]}, headers=AUTH)
    assert r.status_code == 200, r.text
    (f,) = r.json()["findings"]
    assert ("a paid order of the same items placed 2026-10-12 12:00 UTC was matched to this attempt, but it is "
            "outside the "
            "7-day grouping window") in f["cause_description"]
    assert NO_REORDER not in f["cause_description"]


def test_p14_longest_cause_still_fits_its_limit(client):
    """Route only: a 1024-char-limit check with the longer paid-match text, many attempts and the longest ids."""
    big = "shopify-order-" + "9" * 20
    recs = [{"order_id": f"{big[:-3]}{k:03d}", "placed_at": (d(20) + timedelta(hours=k)).isoformat(),
             "financial_status": "authorized", "amount_basis": "money_format", "items_key": "a" * 24,
             "same_items_paid_at": d(1).isoformat()} for k in range(100)]
    r = client.post(ROUTE, json={"client_id": "acme", "as_of": NOW.isoformat(), "payments": recs}, headers=AUTH)
    assert r.status_code == 200, r.text
    for f in r.json()["findings"]:
        assert len(f["cause_description"]) <= CAUSE_DESCRIPTION_MAX_CHARS
        assert NO_REORDER not in f["cause_description"]


# ==== 3. Customer identity: Order.customer.id only, own switch (default off) ======================================
# Fake ids only. A distinctive digit run so any leak of it (snapshot, ledger, findings, report, status, logs, errors,
# reprs) is found by a plain substring search.

ID_A, ID_B = "gid://shopify/Customer/918273645501", "gid://shopify/Customer/918273645502"
DIGITS = ("918273645501", "918273645502")
CA, CB = {"id": ID_A}, {"id": ID_B}
ON = dict(payment_customer_matching_enabled=True)


def no_id_anywhere(*blobs: Any) -> None:
    for b in blobs:
        text = b if isinstance(b, str) else b.decode() if isinstance(b, bytes) else json.dumps(b, default=str)
        for dg in DIGITS:
            assert dg not in text


def everything_kept(svc: StoreService, snap: dict, findings: list, row: dict) -> list:
    """Every place the read or the check writes to: snapshot, status, every ledger event (payload and summary),
    findings, the report (row and markdown)."""
    return [json.dumps(snap), svc.status("acme"), svc._ledger.events, findings, row, repr(svc)]


def test_customer_switch_on_requests_exactly_customer_id_and_nothing_else(client, tmp_path, monkeypatch):
    import re
    added = set(re.findall(r"[A-Za-z_]+", m.ORDERS_QUERY_WITH_CUSTOMER)) - set(re.findall(r"[A-Za-z_]+",
                                                                                          m.ORDERS_QUERY))
    assert added == {"customer", "id"}
    assert m.ORDERS_QUERY_WITH_CUSTOMER.replace(m.CUSTOMER_ID_SELECTION, "") == m.ORDERS_QUERY
    words = set(re.findall(r"[A-Za-z_]+", m.ORDERS_QUERY_WITH_CUSTOMER))
    assert not words & (set(m.FORBIDDEN_FIELDS) - {"customer"})
    orders = [order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    snap, _, _, svc, fake = run(client, tmp_path, monkeypatch, orders, customers={"5001": CA}, **ON)
    queries = [plain(b["query"]) for b in fake.graphql_bodies]
    assert queries == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY_WITH_CUSTOMER]
    assert svc.status("acme")["payment_customer_matching"] is True
    assert snap["coverage"]["payments"]["customer_compared"] is True
    assert snap["coverage"]["customer_data"].startswith("customer id only (Order.customer.id)")
    assert "the customer's id only" in snap["coverage"]["agents"][fp.AGENT_ID]["why"]


@pytest.mark.parametrize("payments_on", [False, True])
def test_customer_switch_off_sends_the_old_query_and_never_customer(client, tmp_path, monkeypatch, payments_on):
    """Off (or on while the payment checks are off): ORDERS_QUERY exactly; no customer key anywhere."""
    fake = CustomerShopify(orders=[order(1, lines=CT, status="AUTHORIZED", created=d(5))], customers={"5001": CA})
    sw = {"payment_checks_enabled": payments_on, "payment_customer_matching_enabled": not payments_on}
    svc = service(tmp_path, fake, **sw)
    svc.sync("acme")
    assert [plain(b["query"]) for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]
    snap = json.loads(svc.snapshot("acme"))
    assert "payment_customer_matching" not in svc.status("acme")
    assert snap["coverage"]["customer_data"] == ("none collected: no customer, name, email, phone, address or IP was "
                                                 "requested")
    assert "customer_compared" not in json.dumps(snap)


def test_a_different_customers_same_price_no_sku_paid_order_does_not_complete_the_attempt(client, tmp_path,
                                                                                         monkeypatch):
    """The approved example: an AUTHORIZED $120 no-SKU attempt by customer A; a PAID $120 no-SKU order by customer B
    one day later. Off: B's order completes A's attempt (no finding). On: it completes nothing; the attempt is reported,
    and ESTIMATED (B's paid order still shares the unknown item inside the window), never OBSERVED."""
    orders = [order(2, lines=NO_SKU, status="PAID", created=d(4)),
              order(1, lines=NO_SKU, status="AUTHORIZED", created=d(5))]
    off_snap, off, _, _, _ = run(client, tmp_path / "off", monkeypatch, orders, customers={"5001": CA, "5002": CB})
    assert off == [] and off_snap["coverage"]["payments"]["matched_to_paid"] == {"authorized": 1}
    snap, findings, row, svc, _ = run(client, tmp_path / "on", monkeypatch, orders,
                                      customers={"5001": CA, "5002": CB}, **ON)
    (rec,) = snap["payments"]
    assert rec["intent_role"] == "open" and rec["same_items_paid_at"] is None
    assert summary(findings) == [("shopify-order-5001", "lowered", "fp_auth_maybe_paid")]
    assert MAYBE_PAID in findings[0]["cause_description"] and NO_REORDER in findings[0]["cause_description"]
    assert snap["coverage"]["payments"]["matched_to_paid"] == {}
    assert no_figure_in(row)
    no_id_anywhere(*everything_kept(svc, snap, findings, row))


def test_the_same_customers_paid_order_completes_the_attempt(client, tmp_path, monkeypatch):
    orders = [order(2, lines=NO_SKU, status="PAID", created=d(4)),
              order(1, lines=NO_SKU, status="AUTHORIZED", created=d(5))]
    snap, findings, row, svc, _ = run(client, tmp_path, monkeypatch, orders, customers={"5001": CA, "5002": CA}, **ON)
    assert findings == []
    pc = snap["coverage"]["payments"]
    assert pc["matched_to_paid"] == {"authorized": 1} and pc["matched_without_customer"] == {}
    assert ("The customer's id is compared: a paid order completes only the same customer's attempt when the store "
            "names a customer on both orders. 0 of these matches had no customer on one side") in row["markdown"]
    assert "No customer is read" not in row["markdown"]
    no_id_anywhere(*everything_kept(svc, snap, findings, row))


@pytest.mark.parametrize("who", ["guest-paid", "guest-attempt", "both-guest"])
def test_a_missing_customer_keeps_the_behaviour_before_customer_matching(client, tmp_path, monkeypatch, who):
    """customer null on one side or both (a guest checkout): the paid order completes the attempt, exactly as with the
    switch off, and the report says that match may be another customer's purchase."""
    customers = {"guest-paid": {"5001": CA, "5002": None}, "guest-attempt": {"5001": None, "5002": CB},
                 "both-guest": {"5001": None, "5002": None}}[who]
    orders = [order(2, lines=NO_SKU, status="PAID", created=d(4)),
              order(1, lines=NO_SKU, status="AUTHORIZED", created=d(5))]
    snap, findings, row, _, _ = run(client, tmp_path, monkeypatch, orders, customers=customers, **ON)
    assert findings == []
    pc = snap["coverage"]["payments"]
    assert pc["matched_to_paid"] == {"authorized": 1} and pc["matched_without_customer"] == {"authorized": 1}
    assert ("1 of these matches had no customer on one side (for example a guest checkout), so their paid order may be "
            "another customer's purchase: up to 1 uncaptured authorization among them may still be capturable."
            ) in row["markdown"]


def test_the_paid_order_completes_its_own_customers_attempt_not_the_nearest_one(client, tmp_path, monkeypatch):
    """A (customer A, 6 days) and B (customer B, 5 days), same items; customer A pays 4 days ago. Off: the paid order
    completes B (the nearest before it) and A is reported. On: it completes A (its own customer's), and B, another
    customer's authorization, is reported - ESTIMATED, since a paid order of the same items is inside the window."""
    orders = [order(3, lines=CT, status="PAID", created=d(4)), order(2, lines=CT, status="AUTHORIZED", created=d(5)),
              order(1, lines=CT, status="AUTHORIZED", created=d(6))]
    customers = {"5001": CA, "5002": CB, "5003": CA}
    off_snap, off, _, _, _ = run(client, tmp_path / "off", monkeypatch, orders, customers=customers)
    assert {p["order_id"]: p["intent_role"] for p in off_snap["payments"]} == {
        "shopify-order-5001": "open", "shopify-order-5002": "completed_by_paid"}
    assert summary(off) == [("shopify-order-5001", "lowered", "fp_auth_maybe_paid")]
    snap, findings, row, svc, _ = run(client, tmp_path / "on", monkeypatch, orders, customers=customers, **ON)
    assert {p["order_id"]: p["intent_role"] for p in snap["payments"]} == {
        "shopify-order-5001": "completed_by_paid", "shopify-order-5002": "open"}
    assert summary(findings) == [("shopify-order-5002", "lowered", "fp_auth_maybe_paid")]
    assert snap["coverage"]["payments"]["matched_without_customer"] == {}
    no_id_anywhere(*everything_kept(svc, snap, findings, row))


def test_customer_matching_never_raises_a_class(client, tmp_path, monkeypatch):
    """A different customer's paid order of OTHER items that share a sku, 1 day after: the class was ESTIMATED with
    customer matching off; it stays ESTIMATED on (customers are never used to clear 'maybe paid')."""
    orders = [order(2, lines=CT_SALE, status="PAID", created=d(4)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    _, off, _, _, _ = run(client, tmp_path / "off", monkeypatch, orders, customers={"5001": CA, "5002": CB})
    _, on, _, _, _ = run(client, tmp_path / "on", monkeypatch, orders, customers={"5001": CA, "5002": CB}, **ON)
    assert summary(off) == summary(on) == [("shopify-order-5001", "lowered", "fp_auth_maybe_paid")]


@pytest.mark.parametrize("node", [{"id": "918273645501"}, {"id": "gid://shopify/Customer/918273645501x"},
                                  {"id": ID_A, "email": "someone@example.com"}, {}],
                         ids=["bare-number", "bad-shape", "extra-field", "no-id"])
def test_an_unexpected_customer_node_refuses_the_read_without_showing_it(client, tmp_path, monkeypatch, node, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    fake = CustomerShopify(orders=[order(1, lines=CT, status="AUTHORIZED", created=d(5))], customers={"5001": node})
    svc = service(tmp_path, fake, **ON)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code != 200 and "STORE_RESPONSE_INVALID" in r.text
    no_id_anywhere(r.text, svc._ledger.events, caplog.text)
    assert "example.com" not in r.text + json.dumps(svc._ledger.events, default=str) + caplog.text


def test_a_node_without_the_customer_key_is_refused_when_the_switch_is_on():
    raw = order(1, lines=CT, status="AUTHORIZED", created=d(5))
    with pytest.raises(Exception):
        m.OrderNodeWithCustomer.model_validate_json(json.dumps(raw))
    ok = m.OrderNodeWithCustomer.model_validate_json(json.dumps({**raw, "customer": CA}))
    no_id_anywhere(repr(ok), str(ok))


def test_the_customer_id_is_never_in_logs_reprs_or_records(client, tmp_path, monkeypatch, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    orders = [order(3, lines=CT, status="PAID", created=d(4)), order(2, lines=CT, status="AUTHORIZED", created=d(5)),
              order(1, lines=CT, status="PENDING", created=d(9))]
    snap, findings, row, svc, _ = run(client, tmp_path, monkeypatch, orders,
                                      customers={"5001": CA, "5002": CB, "5003": CA}, **ON)
    no_id_anywhere(*everything_kept(svc, snap, findings, row), caplog.text)
    from store_connector.payments import translate_payments
    nodes = [m.OrderNodeWithCustomer.model_validate_json(json.dumps({**o, "customer": CA})) for o in orders]
    recs, counts = translate_payments(nodes, customers=True)
    no_id_anywhere(repr(nodes), repr(recs), counts, [r.model_dump(mode="json") for r in recs])


# ---- the matching, against an independent reference ---------------------------------------------------------------

def _reference(attempts: list[tuple], paid: list[tuple], days: int) -> dict[int, datetime]:
    """Spec, written apart from _match_paid: events in time order (paid before attempts at the same instant; ties by
    numeric id). Each paid order completes the newest still-unmatched attempt created strictly before it whose customer
    is compatible (equal, or None on either side), if that attempt is at most ``days`` older; else nothing."""
    def k(t: tuple) -> tuple:
        return t[0], len(t[1]), t[1]
    done: dict[int, datetime] = {}
    for p in sorted(paid, key=k):
        cands = [a for a in attempts if a[2] not in done and a[0] < p[0]
                 and (a[3] is None or p[3] is None or a[3] == p[3])]
        if cands:
            a = max(cands, key=k)
            if p[0] - a[0] <= timedelta(days=days):
                done[a[2]] = p[0]
    return done


def test_match_paid_agrees_with_the_reference_on_seeded_random_stores_with_customers():
    import random
    from store_connector.payments import _Attempt, _match_paid
    rng = random.Random(20261211)
    for case in range(2000):
        n_att, n_paid = rng.randint(1, 8), rng.randint(0, 8)
        who = [None, 0, 1, 2]
        def at() -> datetime:
            return d(14) + timedelta(hours=rng.choice([0, 24, 48, 167, 168, 169, 200, 300]) + rng.randint(0, 3) * 12)
        atts = [(at(), str(100 + i), i, rng.choice(who)) for i in range(n_att)]
        pays = [(at(), str(500 + j), -1, rng.choice(who)) for j in range(n_paid)]
        for days in (7, 30):
            got = _match_paid([_Attempt(t, o, i, w) for t, o, i, w in atts],
                              [_Attempt(t, o, -1, w) for t, o, _, w in pays], timedelta(days=days))
            assert got == _reference(atts, pays, days), (case, days, atts, pays)
            # F3 claim, kept with customers: the 30-day walk's matches within 7 days are the 7-day walk's matches
            if days == 30:
                wide = got
        narrow = _match_paid([_Attempt(t, o, i, w) for t, o, i, w in atts],
                             [_Attempt(t, o, -1, w) for t, o, _, w in pays], timedelta(days=7))
        assert {i: t for i, t in wide.items() if t - atts[i][0] <= timedelta(days=7)} == narrow, case


def test_match_paid_without_customers_is_the_walk_before_customer_matching():
    """who None everywhere (the switch off, or no customer on any order): the same matches as the 0d645f1 walk,
    copied here verbatim as the reference."""
    import random
    from store_connector.payments import _Attempt, _match_paid

    def old(attempts, paid, window):
        events = [(a.at, 1, a.key, a) for a in attempts] + [(p.at, 0, p.key, p) for p in paid]
        events.sort(key=lambda t: t[:3])
        stack, matched = [], {}
        for _, is_attempt, _, e in events:
            if is_attempt:
                stack.append(e)
            elif stack and stack[-1].at < e.at and e.at - stack[-1].at <= window:
                matched[stack.pop().index] = e.at
        return matched

    rng = random.Random(7)
    for _ in range(2000):
        atts = [_Attempt(d(14) + timedelta(hours=rng.randint(0, 400)), str(100 + i), i)
                for i in range(rng.randint(1, 9))]
        pays = [_Attempt(d(14) + timedelta(hours=rng.randint(0, 400)), str(500 + j)) for j in range(rng.randint(0, 9))]
        w = timedelta(days=rng.choice([7, 30]))
        assert _match_paid(atts, pays, w) == old(atts, pays, w)


def test_match_paid_with_many_distinct_customers_stays_linear():
    """rt-siphon: 40k attempts of 40k customers, 40k paid orders of 40k OTHER customers, one signature. A scan down the
    stack for a compatible attempt would be quadratic (1.6e9 steps); the lazy per-customer stacks are linear."""
    import time
    from store_connector.payments import _Attempt, _match_paid
    n = 40_000
    atts = [_Attempt(d(20) + timedelta(seconds=10 * i), str(10**6 + i), i, i) for i in range(n)]
    pays = [_Attempt(d(20) + timedelta(seconds=10 * i + 5), str(10**7 + i), -1, n + i) for i in range(n)]
    t = time.perf_counter()
    assert _match_paid(atts, pays, timedelta(days=30)) == {}
    assert time.perf_counter() - t < 10


# ---- A3 (AEGIS confirm, open): a variant-swap retry that shares no sku -------------------------------------------

def test_a3_state_variant_swap_by_one_customer_is_still_two_observed_figures(client, tmp_path, monkeypatch):
    """A3 STATE RECORDED, NOT FIXED (failedpay-questions.md Q-I8): one customer authorizes $120 of CAT-TREE, then
    retries with a $120 CAT-TREE-XL (different sku, nothing shared). Customer matching compares customers only at the
    read, to match PAID orders; the check groups attempts at as_of with no customer, so both stay OBSERVED: $240 for
    what may be one cart. Closing A3 needs a decision (Q-I8). When A3 is fixed, this test must change with it."""
    xl = [{"sku": "CAT-TREE-XL", "quantity": 1, "originalUnitPriceSet": money("120.00")}]
    orders = [order(2, lines=xl, status="AUTHORIZED", created=d(4)),
              order(1, lines=CT, status="AUTHORIZED", created=d(5))]
    _, findings, row, _, _ = run(client, tmp_path, monkeypatch, orders, customers={"5001": CA, "5002": CA}, **ON)
    assert summary(findings) == [("shopify-order-5001", "open", "fp_auth_uncaptured"),
                                 ("shopify-order-5002", "open", "fp_auth_uncaptured")]
    assert no_figure_in(row)
