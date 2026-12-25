"""How large a store is, before anybody pays: POST /stores/measure (service.measure). "unknown" is never a yes. Fake
data only; the store is _metered_shopify.py's."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

import api
from _metered_shopify import sales
from conftest import TEST_SERVICE_TOKEN
from test_long_reads import BIG
from test_long_reads import desk as orders_only

RIGHTS = ("read_orders", "read_products", "read_online_store_navigation")
CHECKS = ["discount-misuse-v1", "failed-payments-v1", "broken-store-flows-v1"]


def desk(tmp_path, orders, *, budget=None, switches=None, **shop):
    """A store connected as an audit needs it: with the catalog, and every check of the audit switched on."""
    d = orders_only(tmp_path, orders, budget=budget, switches={"catalog_reads_enabled": True, **(switches or {})},
                    **{"granted": RIGHTS, **shop})
    d.register(catalog_reads=True)
    d.restart()
    return d


@pytest.mark.parametrize(("n", "budget", "readable", "reason"), [
    (100, {}, "yes", None), (3_000, {}, "no", "MORE_ORDERS_THAN_LIMIT"),
    (1_000, {}, "yes", None), (1_001, {}, "no", "MORE_ORDERS_THAN_LIMIT"),
    (5_000, {"max_orders": 10_000}, "no", "MORE_POINTS_THAN_LIMIT"), (10_000, BIG, "yes", None)])
def test_measure_says_yes_or_no_with_the_limit_in_the_way(tmp_path, n, budget, readable, reason):
    d = desk(tmp_path, sales(n), budget=budget)
    got = d.service.measure("acme")
    assert (got["readable"], got["reason"]) == (readable, reason)
    assert got["orders_in_window"] == min(n, got["limit"] + 1) and got["exact"] is (n <= got["limit"] + 1)
    assert [v["first"] for _, v in d.shopify.asked] == [1] * (readable == "yes")     # one order, asked as a read does
    assert d.service.held_snapshot_id("acme") is None and "read_open" not in d.service.status("acme")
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
    d.service._connections_file = None
    assert said() == ("unknown", "CONNECTIONS_NOT_CONFIGURED")
    assert d.shopify.clock.t == calls                                      # none of these asked the store


def refuse(field):
    """Shopify's answer to a query with a field it does not give this credential."""
    return lambda s, q, v: s._error("ACCESS_DENIED", 10) if field in q else None


def test_a_shop_that_does_not_say_how_orders_were_paid_is_a_no_before_the_invoice(tmp_path):
    d = desk(tmp_path, sales(10))
    d.shopify.before = refuse("paymentGatewayNames")
    got = d.service.measure("acme")
    assert (got["readable"], got["reason"], got["orders_in_window"]) == ("no", "PAYMENT_METHODS_REFUSED", 10)
    d.shopify.before = refuse("isGiftCard")                     # costs one check its answers, and the page says so
    assert d.service.measure("acme")["readable"] == "yes"
    d.shopify.before = refuse("displayFinancialStatus")         # nothing can be read without it
    got = d.service.measure("acme")
    assert (got["readable"], got["reason"]) == ("unknown", "STORE_AUTH_REFUSED")


def test_a_shop_with_no_order_at_all_is_asked_too(tmp_path):
    d = desk(tmp_path, [])
    assert d.service.measure("acme")["readable"] == "yes"
    d.shopify.before = refuse("paymentGatewayNames")
    assert d.service.measure("acme")["reason"] == "PAYMENT_METHODS_REFUSED"


def test_the_other_lists_of_the_read_are_tried_too(tmp_path):
    d = desk(tmp_path, sales(10))
    assert d.service.measure("acme")["readable"] == "yes"
    for word in ("products(", "collections(", "menus("):
        d.shopify.before = refuse(word)
        assert d.service.measure("acme")["readable"] == "unknown", word


def test_one_order_that_shopify_finds_too_dear_is_a_no(tmp_path):
    d = desk(tmp_path, sales(10))
    d.shopify.before = lambda s, q, v: s._error("MAX_COST_EXCEEDED", 1_200) if "RrOrders(" in q else None
    got = d.service.measure("acme")
    assert (got["readable"], got["reason"]) == ("no", "STORE_QUERY_TOO_COSTLY")


def test_a_read_that_would_grow_too_old_before_its_end_is_a_no(tmp_path):
    """Half of the snapshot's life is what a read may take; then it begins again, so this one would never end."""
    d = desk(tmp_path, sales(10_000), budget={**BIG, "snapshot_max_age_hours": 4},
             switches={"sync_deadline_s": 120.0})
    got = d.service.measure("acme")
    assert (got["readable"], got["reason"]) == ("no", "MORE_TIME_THAN_LIMIT")
    d.register(budget={**d.entry["budget"], "snapshot_max_age_hours": 5})
    d.restart()
    assert d.service.measure("acme")["readable"] == "yes"


def test_measuring_has_its_own_daily_limit(tmp_path):
    d = desk(tmp_path, sales(3))
    assert {d.service.measure("acme")["readable"] for _ in range(24)} == {"yes"}
    assert d.service.measure("acme")["reason"] == "STORE_BUDGET_EXHAUSTED"
    assert d.read()["orders_read"] == 3                          # and takes nothing from the reads of the day


def test_not_connected_says_whose_matter_it_is(tmp_path, monkeypatch):
    d = desk(tmp_path, sales(3))
    monkeypatch.setattr(api, "STORE", d.service)
    http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})

    def said(client):
        out = [http.get(f"/stores/{client}/status").json()]
        for path in ("/stores/sync", "/stores/snapshot"):
            r = http.post(path, json={"client_id": client})
            assert r.status_code == 409
            out.append(r.json()["detail"])
        assert {o["reason"] for o in out} == {"NOT_CONNECTED"}
        return {o["because"] for o in out}
    assert "because" not in http.get("/stores/acme/status").json()
    assert said("nobody") == {"CLIENT_NOT_REGISTERED"}
    d.service._connections_file = None
    assert said("nobody") == said("acme") == {"CONNECTIONS_NOT_CONFIGURED"}


def test_the_route_answers_200_whatever_the_store_says_and_needs_the_token(tmp_path, monkeypatch):
    d = desk(tmp_path, sales(100))
    monkeypatch.setattr(api, "STORE", d.service)
    http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    r = http.post("/stores/measure", json={"client_id": "acme"})
    assert r.status_code == 200 and r.json() == {
        "client_id": "acme", "orders_in_window": 100, "exact": True, "limit": 1_000, "readable": "yes", "reason": None,
        "read_seconds": 40, "steps": 2, "checks": CHECKS}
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
