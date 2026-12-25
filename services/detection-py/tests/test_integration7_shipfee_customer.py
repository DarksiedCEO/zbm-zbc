"""Integration-7 (Lane N x Lane I): the orders query when the shipping-fee switch and the customer-matching switch are
both in play. Fake data only.

Each switch adds only its own fields: shipping fee -> ORDERS_QUERY_SHIPPING_FEE; customer matching (payment checks
on) -> ``customer { id }``; both -> ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER. A refused customer form falls back to the
query without the customer field, which with the shipping-fee switch on is ORDERS_QUERY_SHIPPING_FEE (Lane N's fields
are never dropped because of Lane I's). No figure or rule of either lane changes here.
"""

from __future__ import annotations

import json

import httpx
import pytest

import _shipfee_fixtures as sfx
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost,
                          only_asked, plain, write_connections, write_secret)
from store_connector import shopify_models as m
from store_connector.service import CUSTOMER_DATA_ID_ONLY, CUSTOMER_DATA_ID_REFUSED, StoreService

CUSTOMER_DIGITS = "424242424242"
CUSTOMER = {"id": f"gid://shopify/Customer/{CUSTOMER_DIGITS}"}
CUSTOMER_QUERIES = (m.ORDERS_QUERY_WITH_CUSTOMER, m.ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER)
ORDERS_FORMS = (m.ORDERS_QUERY, m.ORDERS_QUERY_SHIPPING_FEE) + CUSTOMER_QUERIES
LANE_N_FIELDS = ("presentmentCurrencyCode", "totalPriceSet", "shippingLines")


class BothFormsShopify(FakeShopify):
    """FakeShopify that also answers the two customer forms (every node gets the same fake customer), or refuses
    them with ACCESS_DENIED when ``refuse_customer`` is set."""

    def __init__(self, *a, refuse_customer: bool = False, **kw):
        super().__init__(*a, **kw)
        self.refuse_customer = refuse_customer

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        query = plain(body.get("query"))
        if query not in ORDERS_FORMS:
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        if request.headers.get("x-shopify-access-token") != TOKEN:
            return httpx.Response(401, content=b"{}")
        if self.refuse_customer and query in CUSTOMER_QUERIES:
            return self.json({"errors": [{"message": "Access denied for customer field.",
                                          "extensions": {"code": "ACCESS_DENIED"}}], "extensions": cost()})
        # each form gets exactly the fields it selects (the node models refuse anything else)
        nodes = [only_asked(n, body["query"]) for n in self.shops["acme-store"]]
        if query in CUSTOMER_QUERIES:
            nodes = [dict(n, customer=CUSTOMER) for n in nodes]
        if query in (m.ORDERS_QUERY, m.ORDERS_QUERY_WITH_CUSTOMER):
            nodes = [{k: v for k, v in n.items() if k not in LANE_N_FIELDS} for n in nodes]
        v = body["variables"]
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        return self.json({"data": {"orders": {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                           "endCursor": f"c:{nxt}" if page else None},
                                              "nodes": page}}, "extensions": cost()})


def _service(tmp_path, *, ship: bool, payments: bool, customer: bool, refuse: bool = False):
    tmp_path.mkdir(parents=True, exist_ok=True)
    fake = BothFormsShopify(orders=sfx.planted(), refuse_customer=refuse)
    entry = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    entry["shipping_fee_rules"] = sfx.RULES
    svc = StoreService(connections_file=write_connections(tmp_path, [entry]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), shipping_fee_checks_enabled=ship,
                       payment_checks_enabled=payments, payment_customer_matching_enabled=customer)
    svc.sync("acme")
    return svc, fake


def _orders_queries(fake) -> list[str]:
    return [plain(b["query"]) for b in fake.graphql_bodies if plain(b["query"]) != m.PREFLIGHT_QUERY]


@pytest.mark.parametrize(("ship", "customer", "want"), [
    (False, False, m.ORDERS_QUERY),
    (True, False, m.ORDERS_QUERY_SHIPPING_FEE),
    (False, True, m.ORDERS_QUERY_WITH_CUSTOMER),
    (True, True, m.ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER),
])
def test_each_switch_adds_only_its_own_fields(tmp_path, ship, customer, want):
    _, fake = _service(tmp_path, ship=ship, payments=True, customer=customer)
    assert set(_orders_queries(fake)) == {want}


def test_the_composed_query_is_the_shipping_fee_query_plus_the_customer_id_and_nothing_else():
    composed = m.ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER
    assert composed.replace(m.CUSTOMER_ID_SELECTION, "", 1) == m.ORDERS_QUERY_SHIPPING_FEE
    assert m.ORDERS_QUERY_WITH_CUSTOMER.replace(m.CUSTOMER_ID_SELECTION, "", 1) == m.ORDERS_QUERY


def test_both_on_keeps_lane_n_records_identical_and_compares_customers_without_keeping_the_id(tmp_path):
    ref, _ = _service(tmp_path / "ref", ship=True, payments=True, customer=False)
    svc, _ = _service(tmp_path / "both", ship=True, payments=True, customer=True)
    ref_snap, snap = json.loads(ref.snapshot("acme")), json.loads(svc.snapshot("acme"))
    assert snap["shipping_fee"] == ref_snap["shipping_fee"]
    assert snap["shipping_fee_rules"] == ref_snap["shipping_fee_rules"]
    assert snap["coverage"]["shipping_fee"] == ref_snap["coverage"]["shipping_fee"]
    assert snap["coverage"]["customer_data"] == CUSTOMER_DATA_ID_ONLY
    assert snap["coverage"]["payments"]["customer_compared"] is True
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert "shipping_fee" in done[0]["payload"] and "payments" in done[0]["payload"]
    blob = json.dumps(snap) + json.dumps(svc.status("acme")) + json.dumps(svc._ledger.events, default=str)
    assert CUSTOMER_DIGITS not in blob


def test_a_refused_customer_form_falls_back_to_the_shipping_fee_query_not_the_plain_one(tmp_path):
    ref, _ = _service(tmp_path / "ref", ship=True, payments=True, customer=False)
    svc, fake = _service(tmp_path / "refused", ship=True, payments=True, customer=True, refuse=True)
    q = _orders_queries(fake)
    assert q[0] == m.ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER and q[-1] == m.ORDERS_QUERY_SHIPPING_FEE
    assert m.ORDERS_QUERY not in q
    ref_snap, snap = json.loads(ref.snapshot("acme")), json.loads(svc.snapshot("acme"))
    assert snap["shipping_fee"] == ref_snap["shipping_fee"]
    assert snap["payments"] == ref_snap["payments"]
    assert snap["coverage"]["payments"]["customer_matching_not_covered"] == "customer_field_access_denied"
    assert snap["coverage"]["customer_data"] == CUSTOMER_DATA_ID_REFUSED


def test_customer_switch_without_payment_checks_never_asks_for_the_customer_even_with_shipping_fee_on(tmp_path):
    ref, fref = _service(tmp_path / "ref", ship=True, payments=False, customer=False)
    svc, fake = _service(tmp_path / "c", ship=True, payments=False, customer=True)
    assert set(_orders_queries(fake)) == {m.ORDERS_QUERY_SHIPPING_FEE}
    assert fake.graphql_bodies == fref.graphql_bodies
    assert svc.snapshot("acme") == ref.snapshot("acme")
    assert "payment_customer_matching" not in svc.status("acme")
