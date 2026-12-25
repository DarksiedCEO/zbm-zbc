"""How large a store is, before anybody pays: POST /stores/measure (service.measure). "unknown" is never a yes. Fake
data only; the store is _metered_shopify.py's."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

import api
from _metered_shopify import sales
from conftest import TEST_SERVICE_TOKEN
from test_long_reads import BIG, desk


@pytest.mark.parametrize(("n", "budget", "readable", "reason"), [
    (100, {}, "yes", None), (3_000, {}, "no", "MORE_ORDERS_THAN_LIMIT"),
    (1_000, {}, "yes", None), (1_001, {}, "no", "MORE_ORDERS_THAN_LIMIT"),
    (5_000, {"max_orders": 10_000}, "no", "MORE_POINTS_THAN_LIMIT"), (10_000, BIG, "yes", None)])
def test_measure_says_yes_or_no_with_the_limit_in_the_way(tmp_path, n, budget, readable, reason):
    d = desk(tmp_path, sales(n), budget=budget)
    got = d.service.measure("acme")
    assert (got["readable"], got["reason"]) == (readable, reason)
    assert got["orders_in_window"] == min(n, got["limit"] + 1) and got["exact"] is (n <= got["limit"] + 1)
    assert d.shopify.asked == [] and "read_open" not in d.service.status("acme")
    assert [e["event_type"] for e in d.ledger.events] == ["rr_store_measure_requested"]


def test_the_estimate_is_not_under_what_the_read_takes(tmp_path):
    d = desk(tmp_path, sales(300, lines=5), budget=BIG)
    told = d.service.measure("acme")
    before = d.shopify.clock.t
    got = d.read()
    assert told["read_seconds"] >= d.shopify.clock.t - before - 5 and told["steps"] >= len(d.answers)
    assert got["cost_points"] <= 40 * 300


def test_measure_never_says_yes_when_it_does_not_know(tmp_path):
    d = desk(tmp_path, sales(10))
    said = lambda: (d.service.measure("acme")["readable"], d.service.measure("acme")["reason"])  # noqa: E731
    d.shopify.before = lambda *_: httpx.Response(503)
    assert said() == ("unknown", "STORE_UNAVAILABLE")
    d.shopify.before = lambda s, q, v: s.json({"data": {"ordersCount": {"count": 10, "precision": "AT_LEAST"}}}) \
        if "ordersCount" in q else None
    assert said() == ("unknown", "COUNT_NOT_EXACT")
    d.shopify.before = lambda s, q, v: s.json({"data": {"ordersCount": None}}) if "ordersCount" in q else None
    assert said() == ("unknown", "STORE_RESPONSE_INVALID")
    d.shopify.before = None
    d.shopify.currency = "EUR"
    assert said() == ("no", "STORE_CURRENCY_UNSUPPORTED")
    d.compliance.refuse.add("acme")
    calls = d.shopify.clock.t
    assert said() == ("unknown", "COMPLIANCE_NOT_ACTIVATED")
    d.compliance.refuse.clear()
    d.ledger.fail_types = ("rr_store_measure_requested",)
    assert said() == ("unknown", "LEDGER_UNAVAILABLE")
    assert d.service.measure("nobody")["reason"] == "NOT_CONNECTED"
    assert d.shopify.clock.t == calls                                      # none of these asked the store


def test_measuring_has_its_own_daily_limit(tmp_path):
    d = desk(tmp_path, sales(3))
    assert {d.service.measure("acme")["readable"] for _ in range(24)} == {"yes"}
    assert d.service.measure("acme")["reason"] == "STORE_BUDGET_EXHAUSTED"
    assert d.read()["orders_read"] == 3                          # and takes nothing from the reads of the day


def test_the_route_answers_200_whatever_the_store_says_and_needs_the_token(tmp_path, monkeypatch):
    d = desk(tmp_path, sales(100))
    monkeypatch.setattr(api, "STORE", d.service)
    http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    r = http.post("/stores/measure", json={"client_id": "acme"})
    assert r.status_code == 200 and r.json() == {
        "client_id": "acme", "orders_in_window": 100, "exact": True, "limit": 1_000, "readable": "yes", "reason": None,
        "read_seconds": 40, "steps": 2}
    r = http.post("/stores/measure", json={"client_id": "nobody"})
    assert r.status_code == 200 and (r.json()["readable"], r.json()["reason"]) == ("unknown", "NOT_CONNECTED")
    assert http.post("/stores/measure", json={"client_id": "not an id"}).status_code == 422
    assert TestClient(api.app).post("/stores/measure", json={"client_id": "acme"}).status_code == 401


def test_the_sync_route_says_how_far_an_unfinished_read_is(tmp_path, monkeypatch):
    d = desk(tmp_path, sales(200))
    monkeypatch.setattr(api, "STORE", d.service)
    http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    answers = [http.post("/stores/sync", json={"client_id": "acme"})]
    while answers[-1].status_code == 409:
        answers.append(http.post("/stores/sync", json={"client_id": "acme"}))
    said = [a.json()["detail"] for a in answers[:-1]]
    assert answers[-1].status_code == 200 and {s["reason"] for s in said} == {"STORE_READ_NOT_FINISHED"}
    assert said[0]["progress"]["orders_expected"] is None
    assert all(set(s["progress"]) == {"orders_read", "orders_expected"} for s in said)
