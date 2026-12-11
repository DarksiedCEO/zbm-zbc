"""Lane J, Dec 11 2026 (eng-leak-42): mutation survivors of store_connector.shopify_client and store_connector.refunds
(GitHub run 48852201140, seed 1, cap 40). Each test pins behaviour the module's docs or ADR 0020 state. Fake Shopify
only (httpx.MockTransport): no network, no real store, no person.
"""

from __future__ import annotations

import json

import httpx
import pytest

from _store_fakes import (CC_ID, CC_SECRET, TOKEN, Clock, FakeShopify, code_app, cost, money, order,
                          with_refund_fields, without_refund_fields)
from store_connector import shopify_models as m
from store_connector.config import Secret
from store_connector.reasons import StoreError
from store_connector.refunds import translate_refunds
from store_connector.shopify_client import MAX_RESPONSE_BYTES, ShopifySession
from test_lane_j_rq4_customer import adjustments, gid_line, refund
from test_lane_j_support import NOW, line, node


def _session(transport, clock: Clock | None = None, deadline: float = 60.0, **kw) -> ShopifySession:
    clock = clock or Clock()
    s = ShopifySession("acme-store", deadline_s=deadline, transport=transport, monotonic=clock.monotonic,
                       sleep=clock.sleep, **kw)
    s.use_static_token(Secret(TOKEN))
    return s


def _err(fn, *a, **kw) -> str:
    with pytest.raises(StoreError) as e:
        fn(*a, **kw)
    return e.value.code


# ---- shopify_client ------------------------------------------------------------------------------------------------

def test_response_cap_is_the_adr_value():
    """ADR 0020 "Bounded response": 2 MiB per answer, the session's default."""
    assert MAX_RESPONSE_BYTES == 2 * 1024 * 1024
    assert ShopifySession("acme-store", deadline_s=30, transport=FakeShopify().transport)._max_bytes == 2 * 1024 * 1024


def test_deadline_is_reached_at_zero_seconds_left_not_before():
    """Deadline 10 s from t=1000: with half a second left a request is still made; at 0 left it is not."""
    fake, clock = FakeShopify(), Clock()
    s = _session(fake.transport, clock, deadline=10.0)
    clock.t = 1009.5
    s.preflight()
    clock.t = 1010.0
    assert _err(s.preflight) == "STORE_DEADLINE_EXCEEDED"


def _token_transport(statuses: list[int]):
    """Token endpoint answering each status in turn (then a valid token); records the requests."""
    seen: list[httpx.Request] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        st = statuses.pop(0) if statuses else 200
        if st == 200:
            return httpx.Response(200, headers={"content-type": "application/json"},
                                  content=json.dumps({"access_token": "fake-cc-token-0001", "scope": "read_orders",
                                                      "expires_in": 86399}).encode())
        return httpx.Response(st, content=b"{}")
    return httpx.MockTransport(handle), seen


@pytest.mark.parametrize("status", [402, 423])
def test_client_credentials_on_an_unavailable_shop(status):
    transport, seen = _token_transport([status])
    s = ShopifySession("acme-store", deadline_s=30, transport=transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep)
    assert _err(s.exchange_client_credentials, Secret(CC_ID), Secret(CC_SECRET)) == "STORE_SHOP_UNAVAILABLE"
    assert len(seen) == 1


def test_client_credentials_5xx_is_retried_then_the_token_is_used():
    transport, seen = _token_transport([503])
    clock = Clock()
    s = ShopifySession("acme-store", deadline_s=30, transport=transport, monotonic=clock.monotonic,
                       sleep=clock.sleep)
    s.exchange_client_credentials(Secret(CC_ID), Secret(CC_SECRET))
    assert len(seen) == 2 and clock.sleeps == [1.0] and s._token.reveal() == "fake-cc-token-0001"


def test_graphql_internal_server_error_is_retried():
    """A GraphQL INTERNAL_SERVER_ERROR answer is retried once after a wait; the second answer is used."""
    fake, clock = FakeShopify(), Clock()
    fake.script = [fake.json({"errors": [{"message": "m", "extensions": {"code": "INTERNAL_SERVER_ERROR"}}]})]
    s = _session(fake.transport, clock)
    s.preflight()
    assert len(fake.graphql_bodies) == 2 and clock.sleeps == [1.0]


def test_cost_budget_already_spent_stops_before_the_first_page():
    """Preflight costs 2 points. A budget of exactly 2 is spent: no order page is asked for. A budget of 3 reads."""
    fake = FakeShopify(orders=[order(1)])
    s = _session(fake.transport)
    s.preflight()
    assert s.stats.cost_points == 2
    assert _err(s.read_orders, now=NOW, lookback_days=30, max_orders=10, max_cost_points=2) == \
        "STORE_COST_BUDGET_EXHAUSTED"
    assert len(fake.graphql_bodies) == 1
    assert len(s.read_orders(now=NOW, lookback_days=30, max_orders=10, max_cost_points=3).orders) == 1


def test_pages_without_cost_information_are_read_without_pacing():
    """Two pages answered with no cost extension: both are read, no pacing wait (nothing to pace on)."""
    fake, clock = FakeShopify(), Clock()
    nodes = [without_refund_fields(order(i)) for i in (1, 2)]

    def page(i: int, more: bool):
        return fake.json({"data": {"orders": {"pageInfo": {"hasNextPage": more, "endCursor": f"c:{i + 1}"},
                                              "nodes": [nodes[i]]}}})
    fake.script = [None, page(0, True), page(1, False)]
    s = _session(fake.transport, clock)
    s.preflight()
    r = s.read_orders(now=NOW, lookback_days=30, max_orders=10, max_cost_points=10_000)
    assert [o.legacyResourceId for o in r.orders] == ["5001", "5002"] and clock.sleeps == []


def test_kill_switch_during_the_last_pacing_wait_stops_the_read():
    """max_pages=1: the one page's cost says the bucket is short (requested 1000, available 100, restore 100), so
    the read paces 9 s before the next page; the kill switch is turned on during that wait. The read stops with
    STORE_READS_DISABLED, never returned as a read truncated by max_pages."""
    fake, clock, state = FakeShopify(), Clock(), {"killed": False}
    nodes = [without_refund_fields(order(i)) for i in (1, 2)]
    fake.script = [None, fake.json({"data": {"orders": {"pageInfo": {"hasNextPage": True, "endCursor": "c:1"},
                                                        "nodes": [nodes[0]]}},
                                    "extensions": cost(requested=1000, available=100, restore=100)})]

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        state["killed"] = True
    s = ShopifySession("acme-store", deadline_s=60, transport=fake.transport, monotonic=clock.monotonic,
                       sleep=sleep, kill_check=lambda: state["killed"])
    s.use_static_token(Secret(TOKEN))
    s.preflight()
    assert _err(s.read_orders, now=NOW, lookback_days=30, max_orders=10, max_cost_points=10_000, max_pages=1) == \
        "STORE_READS_DISABLED"
    assert clock.sleeps == [9.0]


# ---- store_connector.refunds coverage counts and code refusal ---------------------------------------------------

def _parsed(nodes: list) -> list:
    return [m.OrderNodeRefunds.model_validate_json(json.dumps(with_refund_fields(x))) for x in nodes]


def test_a_code_the_schema_cannot_hold_marks_the_codes_incomplete():
    """A discount code with a control character: the order's code list is incomplete (and empty), never cut and
    never a crash; the order is still kept."""
    nd = order(1, codes=[code_app("SAVE\u000710", pct=10.0)], lines=[line("A", 1, "10.00")])
    (r,), counts = translate_refunds(_parsed([nd]))
    assert r.codes_complete is False and r.codes == []
    assert counts["orders_codes_incomplete"] == 1 and counts["left_out"] == {}


def test_coverage_counts_a_small_refund_whose_lines_were_not_read():
    """$0.50 refunded, its refund lines unusable (a CAD adjustment): counted in orders_refunded_lines_not_read."""
    nd = node(1, [line("A", 1, "10.00", kept=0)], refunded="0.50",
              extra={"refunds": [refund([(gid_line(1), "0.50")], adjustments("-0.10", cur="CAD"))]})
    (r,), counts = translate_refunds(_parsed([nd]))
    assert r.refund_lines_read is False
    assert counts["orders_refunded_lines_not_read"] == 1


def test_coverage_counts_an_order_total_that_could_not_be_read():
    """totalPriceSet in CAD: the order's total is left empty and counted (R2 then uses its allowance rule)."""
    nd = node(1, [line("A", 1, "10.00")], extra={"totalPriceSet": money("10.00", "CAD")})
    (r,), counts = translate_refunds(_parsed([nd]))
    assert r.order_total_usd is None and counts["orders_total_not_read"] == 1
