"""Round-2 rule tests for the ONE composed Shopify orders query (red team rt-2026-12-11/orders-query-b8a0137).
Contract: docs/rr/contracts/orders-query.md. Fake data only, no network. Written before the fixes (falcon rule 1).

  C1  the composer takes only a set / frozenset of group names: a mapping (whose OFF values would be read as ON by its
      keys), a list, a tuple, an iterator, a string or anything else is refused (rt-gremlin G1);
  C1  StoreService refuses a non-bool switch at construction, with an error naming the switch, so a falsy non-bool
      can no longer surface later as a "bad Shopify answer" (rt-gremlin G2), and string switches meaning off can
      no longer send ``customer { id }`` (rt-gremlin G3);
  C7  the registry really is read-only in-process (rt-counterfeit C1): every write to GROUPS, SELECTIONS, ANCHORS,
      OPEN_ITEMS and shopify_models._ORDERS_MODELS fails, and the composed forms are unchanged afterwards;
  read_orders behaviour the suite did not pin (rt-mutagen 385 / 398 / 402 and the other E2 survivors): the customer
      form is tried at page size 1 before it is dropped; a page longer than asked, a stalled cursor or a missing
      cursor is refused; the cost budget, page count and pacing rules hold at their boundaries.
"""

from __future__ import annotations

import collections
import json
import types

import httpx
import pytest

import _gql_cost as gq
from _store_fakes import NOW, TOKEN, Clock, FakeShopify, cost, order
from store_connector import orders_query as oq
from store_connector import shopify_models as m
from store_connector.config import Secret
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from store_connector.shopify_client import MAX_THROTTLE_WAIT_S, ShopifySession

CUSTOMER = {"id": "gid://shopify/Customer/900000000001"}


# ---- C1: the composer's input ----------------------------------------------------------------------------------

class _SetSub(set):
    pass


def _gen():
    yield "customer_id"


BAD_GROUP_ARGS = {
    "mapping_off_value": {"customer_id": False},
    "mapping_zero_value": {"customer_id": 0},
    "mapping_none_and_false": {"customer_id": None, "shipping_fee": False},
    "mapping_on_value": {"customer_id": True},
    "ordered_dict": collections.OrderedDict(customer_id=False),
    "counter": collections.Counter({"customer_id": 0}),
    "mapping_proxy": types.MappingProxyType({"customer_id": False}),
    "dict_keys_view": {"customer_id": False}.keys(),
    "list": ["customer_id"],
    "tuple": ("customer_id",),
    "empty_tuple": (),
    "iterator": iter(["customer_id"]),
    "generator": _gen(),
    "set_subclass": _SetSub({"customer_id"}),
    "bare_str": "customer_id",
    "bytes": b"customer_id",
    "none": None,
    "int": 1,
}


@pytest.mark.parametrize("name", list(BAD_GROUP_ARGS))
@pytest.mark.parametrize("fn", ["group_set", "selections_for", "compose", "orders_form"])
def test_the_composer_accepts_only_a_set_or_frozenset(name, fn):
    target = m.orders_form if fn == "orders_form" else getattr(oq, fn)
    with pytest.raises(TypeError):
        target(BAD_GROUP_ARGS[name])


@pytest.mark.parametrize("fn", ["selections_for", "compose", "orders_form"])
def test_a_mapping_whose_values_say_off_never_yields_the_customer_form(fn):
    """rt-gremlin G1's exact inputs: refused, so no caller can get ``customer { id }`` from an OFF value."""
    target = m.orders_form if fn == "orders_form" else getattr(oq, fn)
    for mp in ({"customer_id": False}, {"customer_id": 0}, {"customer_id": None, "shipping_fee": False}):
        with pytest.raises(TypeError):
            target(mp)


@pytest.mark.parametrize("kind", [set, frozenset])
def test_a_set_or_frozenset_of_known_names_is_accepted(kind):
    assert oq.compose(kind()) == m.ORDERS_QUERY
    assert oq.compose(kind({"customer_id"})) == m.ORDERS_QUERY_WITH_CUSTOMER
    assert m.orders_form(kind({"shipping_fee"})) == (m.ORDERS_QUERY_SHIPPING_FEE, m.OrdersDataShipFee)
    assert oq.group_set(kind({"customer_id", "shipping_fee"})) == frozenset({"customer_id", "shipping_fee"})
    assert type(oq.group_set(kind())) is frozenset


@pytest.mark.parametrize("bad", [{1}, {None}, {b"customer_id"}, {"customer_id", 2}, {frozenset({"customer_id"})}])
def test_a_set_with_a_non_str_member_is_refused(bad):
    with pytest.raises(TypeError):
        oq.compose(bad)


@pytest.mark.parametrize("bad", [{"lane_o"}, {"Customer_Id"}, {"customer_id "}, {""}])
def test_a_set_with_an_unknown_name_is_refused(bad):
    with pytest.raises(ValueError):
        oq.compose(bad)
    with pytest.raises(ValueError):
        m.orders_form(bad)


# ---- C7: the registry is read-only in-process (rt-counterfeit C1) -----------------------------------------------

def _registries():
    return {"GROUPS": oq.GROUPS, "SELECTIONS": oq.SELECTIONS, "ANCHORS": oq.ANCHORS, "OPEN_ITEMS": oq.OPEN_ITEMS,
            "_ORDERS_MODELS": m._ORDERS_MODELS}


@pytest.mark.parametrize("name", ["GROUPS", "SELECTIONS", "ANCHORS", "OPEN_ITEMS", "_ORDERS_MODELS"])
def test_an_in_process_write_to_the_registry_fails(name):
    reg = _registries()[name]
    key = next(iter(reg))
    before = dict(reg)
    with pytest.raises(TypeError):
        reg[key] = reg[key]
    with pytest.raises(TypeError):
        reg["planted"] = reg[key]
    with pytest.raises(TypeError):
        del reg[key]
    for method in ("update", "clear", "pop", "popitem", "setdefault"):
        assert not callable(getattr(reg, method, None)), method
    assert dict(reg) == before


def test_rt_counterfeit_c1_writes_fail_and_change_nothing():
    """The red team's exact writes: a FORBIDDEN field into the customer selection, a model for the unwired refunds
    group, and shipping_fee made soft. Each must fail, and the composed forms must be what they were."""
    import dataclasses
    customer_q = oq.compose({"customer_id"})
    with pytest.raises(TypeError):
        oq.SELECTIONS["customer_id.customer"] = dataclasses.replace(oq.SELECTIONS["customer_id.customer"],
                                                                   text="customer { id email } ")
    with pytest.raises(TypeError):
        m._ORDERS_MODELS[frozenset({"refunds"})] = m.OrdersData
    with pytest.raises(TypeError):
        oq.GROUPS["shipping_fee"] = dataclasses.replace(oq.GROUPS["shipping_fee"], soft=True)
    assert oq.compose({"customer_id"}) == customer_q and "email" not in customer_q
    with pytest.raises(LookupError):
        m.orders_form({"refunds"})
    assert [g for g in oq.GROUPS if oq.GROUPS[g].soft and oq.GROUPS[g].wired] == ["customer_id"]


def test_registry_members_are_frozen_all_the_way_down():
    import dataclasses
    for g in oq.GROUPS.values():
        assert type(g.switches) is tuple and type(g.selections) is tuple
        with pytest.raises(dataclasses.FrozenInstanceError):
            g.soft = not g.soft
    for s in oq.SELECTIONS.values():
        assert type(s.open_items) is tuple
        with pytest.raises(dataclasses.FrozenInstanceError):
            s.text = s.text
    for a in oq.ANCHORS.values():
        with pytest.raises(dataclasses.FrozenInstanceError):
            a.offset = a.offset


# ---- C1: StoreService switches (rt-gremlin G2 / G3) ---------------------------------------------------------------

SERVICE_SWITCHES = ("disabled", "catalog_reads_enabled", "refund_checks_enabled", "coupon_checks_enabled",
                    "revenue_anomaly_checks_enabled", "shipping_fee_checks_enabled", "payment_checks_enabled",
                    "payment_customer_matching_enabled")
NON_BOOLS = ["0", "1", "false", "true", "", 0, 1, None, 1.0, [True]]


@pytest.mark.parametrize("bad", NON_BOOLS, ids=repr)
@pytest.mark.parametrize("name", SERVICE_SWITCHES)
def test_store_service_refuses_a_non_bool_switch_at_construction(name, bad):
    with pytest.raises(TypeError, match=name) as exc:
        StoreService(**{name: bad})
    assert not isinstance(exc.value, StoreError)
    assert "bool" in str(exc.value)


@pytest.mark.parametrize("name", SERVICE_SWITCHES)
@pytest.mark.parametrize("value", [False, True])
def test_store_service_accepts_real_bools(name, value):
    assert repr(StoreService(**{name: value})) == "StoreService()"


@pytest.mark.parametrize("a, b", [("0", "0"), ("false", "false"), (True, "0"), ("0", True), (1, 1)])
def test_string_or_int_payment_switches_never_reach_a_sync(a, b):
    """rt-gremlin G3: these used to send ``customer { id }`` on every orders request. Now nothing is built."""
    with pytest.raises(TypeError):
        StoreService(payment_checks_enabled=a, payment_customer_matching_enabled=b)


def test_from_env_still_builds_with_real_bools():
    env = {"RR_STORE_PAYMENT_CHECKS_ENABLED": "1", "RR_STORE_PAYMENT_CUSTOMER_MATCHING_ENABLED": "1",
           "RR_STORE_SHIPPING_FEE_CHECKS_ENABLED": "0", "RR_STORE_READS_DISABLED": "1"}
    assert repr(StoreService.from_env(env)) == "StoreService()"


# ---- read_orders behaviour (rt-mutagen) --------------------------------------------------------------------------

class PagedShopify(FakeShopify):
    """Answers any composed orders form with exactly the order-level fields it selects. Hooks:
    ``refuse(query, first)`` -> True answers MAX_COST_EXCEEDED; ``shape(query, variables, page, nxt)`` -> the
    connection dict to send (default: a correct page); ``ext(n)`` -> the extensions of the n-th orders answer."""

    def __init__(self, orders, *, refuse=None, shape=None, ext=None):
        super().__init__(orders=orders, scopes=("read_orders", "read_all_orders"))
        self.refuse = refuse or (lambda q, first: False)
        self.shape = shape
        self.ext = ext or (lambda n: cost())
        self.sent: list[tuple[str, int, object]] = []     # (query, first, after) of every orders request

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        query = body.get("query", "")
        if not query.startswith("query RrOrders("):
            return super().handle(request)
        v = body["variables"]
        self.sent.append((query, v["first"], v["after"]))
        if self.refuse(query, v["first"]):
            return self.json({"errors": [{"message": "Query cost exceeds the single query max cost limit.",
                                          "extensions": {"code": "MAX_COST_EXCEEDED"}}],
                              "extensions": cost(requested=1200, actual=0)})
        wanted = set(gq.names(gq.order_node(gq.parse(query))))
        nodes = []
        for n in self.shops["acme-store"]:
            n = dict(n, customer=CUSTOMER)
            n.setdefault("presentmentCurrencyCode", "USD")
            n.setdefault("totalPriceSet", {"shopMoney": {"amount": "100.00", "currencyCode": "USD"},
                                           "presentmentMoney": {"amount": "100.00", "currencyCode": "USD"}})
            n.setdefault("shippingLines", {"pageInfo": {"hasNextPage": False}, "nodes": []})
            nodes.append({k: val for k, val in n.items() if k in wanted})
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        conn = (self.shape(query, v, nodes, start) if self.shape else
                {"pageInfo": {"hasNextPage": nxt < len(nodes), "endCursor": f"c:{nxt}" if page else None},
                 "nodes": page})
        out = {"data": {"orders": conn}}
        e = self.ext(len(self.sent))
        if e is not None:
            out["extensions"] = e
        return self.json(out)


def _session(fake, clock=None, deadline=120.0):
    clock = clock or Clock()
    s = ShopifySession("acme-store", deadline_s=deadline, transport=fake.transport, monotonic=clock.monotonic,
                       sleep=clock.sleep)
    s.use_static_token(Secret(TOKEN))
    s.preflight()
    return s


def _read(s, **kw):
    args = dict(now=NOW, lookback_days=30, max_orders=50, max_cost_points=100000.0)
    args.update(kw)
    return s.read_orders(**args)


def _orders(n):
    return [order(i) for i in range(1, n + 1)]


def _has_customer(q):
    return "customer { id }" in q


# 385: the customer form is tried at page size 1 before it is dropped

def test_customer_form_refused_above_size_one_is_kept_when_size_one_fits():
    fake = PagedShopify(_orders(3), refuse=lambda q, first: _has_customer(q) and first > 1)
    read = _read(_session(fake), with_customer=True, max_orders=3)
    assert read.customer_form_refused is None
    assert len(read.orders) == 3
    assert all(_has_customer(q) for q, _, _ in fake.sent)
    assert [f for _, f, _ in fake.sent][:4] == [3, 3, 2, 1]


def test_customer_form_too_costly_at_every_size_is_tried_at_one_then_dropped():
    fake = PagedShopify(_orders(3), refuse=lambda q, first: _has_customer(q))
    s = _session(fake)
    read = _read(s, with_customer=True, max_orders=50)
    cust = [f for q, f, _ in fake.sent if _has_customer(q)]
    plain = [(f, a) for q, f, a in fake.sent if not _has_customer(q)]
    assert cust == [10, 5, 2, 1]
    assert plain == [(10, None)]                       # page size back to the start, same page re-asked
    assert read.customer_form_refused == "customer_query_too_costly"
    assert len(read.orders) == 3 and s.stats.pages == 1 and s.stats.page_size_final == m.ORDERS_PAGE_SIZE


def test_plain_form_too_costly_at_every_size_fails_after_trying_size_one():
    fake = PagedShopify(_orders(3), refuse=lambda q, first: True)
    with pytest.raises(StoreError) as e:
        _read(_session(fake))
    assert e.value.code == "STORE_QUERY_TOO_COSTLY"
    assert [f for _, f, _ in fake.sent] == [10, 5, 2, 1]


def test_halving_keeps_size_one_reachable_and_records_the_final_size():
    fake = PagedShopify(_orders(3), refuse=lambda q, first: first > 1)
    s = _session(fake)
    read = _read(s)
    assert [f for _, f, _ in fake.sent] == [10, 5, 2, 1, 1, 1]
    assert len(read.orders) == 3 and s.stats.page_size_final == 1 and s.stats.pages == 3


# 398: a page longer than requested is refused

def _overlong(q, v, nodes, start):
    return {"pageInfo": {"hasNextPage": False, "endCursor": "c:x"}, "nodes": nodes[:v["first"] + 1]}


def test_a_page_longer_than_requested_is_refused():
    fake = PagedShopify(_orders(5), shape=_overlong)
    with pytest.raises(StoreError) as e:
        _read(_session(fake), max_orders=2)
    assert e.value.code == "STORE_RESPONSE_INVALID"


def test_a_page_of_exactly_the_requested_length_is_accepted():
    fake = PagedShopify(_orders(5), shape=lambda q, v, nodes, start: {
        "pageInfo": {"hasNextPage": False, "endCursor": "c:x"}, "nodes": nodes[:v["first"]]})
    read = _read(_session(fake), max_orders=2)
    assert len(read.orders) == 2


# 402: a cursor that does not advance, or is missing, is refused

def _stalled(q, v, nodes, start):
    return {"pageInfo": {"hasNextPage": True, "endCursor": "c:1"}, "nodes": nodes[:1]}


def test_a_stalled_cursor_is_refused_not_re_read():
    fake = PagedShopify(_orders(5), shape=_stalled)
    with pytest.raises(StoreError) as e:
        _read(_session(fake), max_orders=50, max_pages=6)
    assert e.value.code == "STORE_RESPONSE_INVALID"
    assert [a for _, _, a in fake.sent] == [None, "c:1"]


def test_a_missing_cursor_with_more_pages_is_refused():
    fake = PagedShopify(_orders(5), shape=lambda q, v, nodes, start: {
        "pageInfo": {"hasNextPage": True, "endCursor": None}, "nodes": nodes[:1]})
    with pytest.raises(StoreError) as e:
        _read(_session(fake))
    assert e.value.code == "STORE_RESPONSE_INVALID"
    assert len(fake.sent) == 1


def test_an_empty_cursor_with_more_pages_is_refused():
    fake = PagedShopify(_orders(5), shape=lambda q, v, nodes, start: {
        "pageInfo": {"hasNextPage": True, "endCursor": ""}, "nodes": nodes[:1]})
    with pytest.raises(StoreError) as e:
        _read(_session(fake))
    assert e.value.code == "STORE_RESPONSE_INVALID"


# the other E2 survivors: budget, page count, max_pages, pacing

def test_the_cost_budget_already_spent_is_refused_by_name_before_any_orders_request():
    fake = PagedShopify(_orders(3))
    s = _session(fake)
    s.stats.cost_points = 500.0
    with pytest.raises(StoreError) as e:
        _read(s, max_cost_points=500.0)
    assert e.value.code == "STORE_COST_BUDGET_EXHAUSTED"
    assert fake.sent == []


def test_a_budget_reached_exactly_after_a_page_truncates_the_read():
    # preflight costs 2 (actual), each orders page 50 (actual): after page 1 the spend is exactly 52
    fake = PagedShopify(_orders(15))
    s = _session(fake)
    read = _read(s, max_orders=50, max_cost_points=52.0)
    assert s.stats.cost_points == 52.0
    assert read.truncated_by == "cost_budget" and len(fake.sent) == 1


def test_pages_counts_only_accepted_pages():
    fake = PagedShopify(_orders(25), refuse=lambda q, first: first == 10 and not fake.sent[:-1])
    s = _session(fake)
    read = _read(s)
    assert len(read.orders) == 25
    # first request refused (10), then 5 per page: 5 accepted pages
    assert s.stats.pages == 5 and len(fake.sent) == 6


def test_max_pages_truncates():
    fake = PagedShopify(_orders(25))
    read = _read(_session(fake), max_pages=2)
    assert read.truncated_by == "max_pages" and len(read.orders) == 20


def test_pages_without_a_cost_extension_are_read_without_pacing():
    clock = Clock()
    fake = PagedShopify(_orders(25), ext=lambda n: None)
    read = _read(_session(fake, clock))
    assert len(read.orders) == 25 and clock.sleeps == []


def test_a_cost_without_requested_cost_is_read_without_pacing():
    clock = Clock()
    fake = PagedShopify(_orders(25), ext=lambda n: cost(requested=None, actual=50))
    read = _read(_session(fake, clock))
    assert len(read.orders) == 25 and clock.sleeps == []


def test_a_small_deficit_paces_by_deficit_over_restore_rate():
    clock = Clock()
    fake = PagedShopify(_orders(15), ext=lambda n: cost(requested=100, actual=50, available=99.5, restore=100))
    _read(_session(fake, clock))
    assert clock.sleeps == [pytest.approx(0.005)]


def test_no_deficit_means_no_wait():
    clock = Clock()
    fake = PagedShopify(_orders(25), ext=lambda n: cost(requested=100, actual=50, available=100, restore=100))
    _read(_session(fake, clock))
    assert clock.sleeps == []


def test_a_large_deficit_waits_at_most_the_cap():
    clock = Clock()
    fake = PagedShopify(_orders(15), ext=lambda n: cost(requested=1000, actual=50, available=0, restore=1))
    _read(_session(fake, clock, deadline=300.0))
    assert clock.sleeps == [MAX_THROTTLE_WAIT_S]
