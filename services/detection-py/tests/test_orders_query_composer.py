"""Rule tests for the ONE composed Shopify orders query (Andre, Dec 9 2026: one query for Lanes N, O, R, S and J;
per-lane fields only when that lane's switch is on). Contract: docs/rr/contracts/orders-query.md.
Fake data only, no network.

Written before the composer (falcon rule 1). Each rule is checked over EVERY combination of field groups / switches:
  - composition is deterministic (any order, any duplicates: the same bytes) and refuses non-names (C1);
  - each group's fields are present exactly when the group is on, and nothing is selected twice;
  - all switches off: the query AND the raw request bodies are byte-identical to main (C4);
  - no customer field appears unless the customer switch is on, and then only ``customer { id }``;
  - the estimated requested cost of every wired combination fits Shopify's 1,000-point single-query cap at page size 1
    (tests/_gql_cost.py; the per-field cost rule is UNVERIFIED, open item OQ-COST);
  - the response model of each wired combination selects exactly the fields its query asks for (C6);
  - the contract document lists every group, switch, selection, open item and cost row the code has (C5).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import typing
from pathlib import Path

import httpx
import pytest

import _gql_cost as gq
import _shipfee_fixtures as sfx
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost, order,
                          write_connections, write_secret)
from store_connector import orders_query as oq
from store_connector import shopify_models as m
from store_connector.service import StoreService

CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "rr" / "contracts" / "orders-query.md"

# main @ 87e98a58 (tests/test_lane_n_switch_off.py pins the same value)
MAIN_QUERY_SHA256 = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"
# main @ 87e98a58: the raw bytes of every GraphQL request body of one sync of _main_probe_store() (preflight + two
# orders pages), joined by b"\n". Computed by running main's own tree (git archive 87e98a58) on Dec 11 2026.
MAIN_BODIES_SHA256 = "66df2b79aee604aa497dc7ed6560ca31b3e38d310b8978f90f7d28b52f802a08"
# integration-7 @ 37c45bc, before the composer: the four hand-written variants. The composer must reproduce them.
BASE_FORM_SHA256 = {
    frozenset(): MAIN_QUERY_SHA256,
    frozenset({"shipping_fee"}): "088188b56113086b89616cfb9d42b3c8458ee165b847bf2ea9e322f5b61f1afa",
    frozenset({"customer_id"}): "1b7a10ab9dcb13206b06f6686787549c55dddbfd0c81bb9fae005e7f51bc8f89",
    frozenset({"customer_id", "shipping_fee"}): "f25f406007fa879ad97e77de705475c0ee74aeb8cc9b3e017ade7c6d0ec0cab4",
}
# Lane J @ d8dbb47 (claude/rr-leak-42-20261211, NOT merged): ORDERS_QUERY_REFUNDS.
LANE_J_REFUNDS_SHA256 = "acf5599395e2a97c8aad83a051dbe554e396a0fd3f0ade2d06f0172be75f37b9"

GROUP_NAMES = ("customer_id", "refunds", "shipping_fee")
ALL_SUBSETS = [frozenset(c) for r in range(len(GROUP_NAMES) + 1) for c in itertools.combinations(GROUP_NAMES, r)]
WIRED_SUBSETS = [s for s in ALL_SUBSETS if all(oq.GROUPS[g].wired for g in s)]
BASE_ORDER_FIELDS = gq.names(gq.order_node(gq.parse(m.ORDERS_QUERY)))
BASE_LINE_FIELDS = gq.names(gq.line_node(gq.parse(m.ORDERS_QUERY)))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _label(s: frozenset) -> str:
    return "+".join(sorted(s)) or "(none)"


def _added(subset: frozenset, level: str) -> list[str]:
    """Field names the groups in ``subset`` add at ``level`` ("order" or "line"), after subsumption."""
    out = []
    for key in oq.selections_for(subset):
        sel = oq.SELECTIONS[key]
        if sel.level == level:
            out.append(sel.field)
    return out


# ---- the registry itself ---------------------------------------------------------------------------------------

def test_the_registry_has_exactly_the_groups_the_contract_names():
    assert tuple(sorted(oq.GROUPS)) == GROUP_NAMES
    assert (oq.CUSTOMER_ID, oq.REFUNDS, oq.SHIPPING_FEE) == GROUP_NAMES
    for name, g in oq.GROUPS.items():
        assert g.name == name and g.selections and g.switches and g.lane
        assert all(k in oq.SELECTIONS for k in g.selections)
        assert type(g.wired) is bool and type(g.soft) is bool
    # wired on this base: Lane N and the customer id; Lane J's refund group is declared from its head, not wired
    assert {g for g in oq.GROUPS if oq.GROUPS[g].wired} == {"customer_id", "shipping_fee"}
    # the contract's "on refusal" column: soft groups are dropped and re-asked, hard ones fail the read
    assert {g for g in oq.GROUPS if oq.GROUPS[g].soft} == {"customer_id", "refunds"}
    # the client re-asks a refused page without ALL soft groups, so among wired groups only one may be soft (its
    # refusal reasons name the customer); a second soft wired group needs its own reasons first (contract)
    assert [g for g in oq.GROUPS if oq.GROUPS[g].soft and oq.GROUPS[g].wired] == ["customer_id"]
    # every selection belongs to exactly one group, and every one names its docs-check status
    owners = [k for g in oq.GROUPS.values() for k in g.selections]
    assert sorted(owners) == sorted(oq.SELECTIONS) and len(set(owners)) == len(owners)
    for sel in oq.SELECTIONS.values():
        assert sel.open_items and all(i in oq.OPEN_ITEMS for i in sel.open_items)


def test_the_registry_cannot_be_changed_at_runtime():
    import dataclasses
    # the members are frozen dataclasses ...
    for obj, attr in ((oq.ANCHORS["order_head"], "needle"), (oq.SELECTIONS["customer_id.customer"], "text"),
                      (oq.GROUPS["shipping_fee"], "wired")):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(obj, attr, getattr(obj, attr))
    # ... and the registry mappings themselves refuse every in-process write (round 2, rt-counterfeit C1: they were
    # plain dicts, so this test passed while a write could put `email` into the customer form)
    for reg in (oq.GROUPS, oq.SELECTIONS, oq.ANCHORS, oq.OPEN_ITEMS, m._ORDERS_MODELS):
        key = next(iter(reg))
        with pytest.raises(TypeError):
            reg[key] = reg[key]
        with pytest.raises(TypeError):
            del reg[key]
        assert not hasattr(reg, "update") and not hasattr(reg, "clear")


def test_every_anchor_is_found_exactly_once_in_main():
    for a in oq.ANCHORS.values():
        assert m.ORDERS_QUERY.count(a.needle) == 1
        assert 0 <= a.offset <= len(a.needle)


def test_anchor_positions_refuse_a_text_where_an_anchor_is_missing_or_repeated():
    pos = oq.anchor_positions(m.ORDERS_QUERY)
    for name, a in oq.ANCHORS.items():
        assert pos[name] == m.ORDERS_QUERY.index(a.needle) + a.offset
        with pytest.raises(RuntimeError, match=name):
            oq.anchor_positions(m.ORDERS_QUERY.replace(a.needle, "", 1))
        with pytest.raises(RuntimeError, match=name):
            oq.anchor_positions(m.ORDERS_QUERY + " " + a.needle)
    assert pos["order_head"] < pos["after_financial_status"] < pos["line_head"]


# ---- determinism and refusals (C1) -----------------------------------------------------------------------------

@pytest.mark.parametrize("subset", ALL_SUBSETS, ids=_label)
def test_composition_is_the_same_bytes_for_any_order_and_any_duplicates(subset):
    # round 2 (C1, rt-gremlin G1): only a set / frozenset is accepted, so "order" is the set's insertion order and
    # "duplicates" are repeats while building it; a list, tuple or iterator is refused (test_orders_query_round2.py)
    want = oq.compose(subset)
    items = sorted(subset)
    for perm in itertools.permutations(items):
        assert oq.compose(set(perm)) == want
        assert oq.compose(set(list(perm) + list(perm))) == want
        assert oq.compose(frozenset(reversed(perm))) == want
        if perm:
            with pytest.raises(TypeError):
                oq.compose(perm)
    assert oq.compose(set(subset)) == oq.compose(frozenset(subset)) == want
    assert oq.selections_for(set(reversed(items))) == oq.selections_for(frozenset(items))


@pytest.mark.parametrize("bad", ["shipping_fee", b"refunds", 1, None, True, ["shipping_fee", 1],
                                 ["shipping_fee", None], [True], [b"customer_id"], ["shipping_fee"],
                                 {"shipping_fee", 1}, {"shipping_fee", None}, {True}, {b"customer_id"},
                                 {"customer_id": False}])
def test_compose_refuses_anything_but_a_set_of_group_names(bad):
    with pytest.raises(TypeError):
        oq.compose(bad)
    with pytest.raises(TypeError):
        oq.selections_for(bad)


@pytest.mark.parametrize("bad", [{"lane_o"}, {"customer"}, {"Shipping_Fee"}, {"shipping_fee", ""}, {" refunds"}])
def test_compose_refuses_an_unknown_group(bad):
    with pytest.raises(ValueError):
        oq.compose(bad)


@pytest.mark.parametrize("ship", [False, True])
@pytest.mark.parametrize("customer", [False, True])
@pytest.mark.parametrize("refunds", [False, True])
def test_switches_map_to_groups(ship, customer, refunds):
    got = oq.groups_for_switches(shipping_fee=ship, customer=customer, refunds=refunds)
    assert got == frozenset(g for g, on in (("shipping_fee", ship), ("customer_id", customer),
                                            ("refunds", refunds)) if on)
    assert isinstance(got, frozenset)


@pytest.mark.parametrize("bad", ["false", "true", 0, 1, "", None, "0", 1.0, [True]])
@pytest.mark.parametrize("which", ["shipping_fee", "customer", "refunds"])
def test_switches_refuse_a_non_boolean(bad, which):
    kw = {"shipping_fee": False, "customer": False, "refunds": False, which: bad}
    with pytest.raises(TypeError):
        oq.groups_for_switches(**kw)


def test_switches_default_refunds_off():
    assert oq.groups_for_switches(shipping_fee=False, customer=False) == frozenset()


# ---- parity (C4) -----------------------------------------------------------------------------------------------

def test_all_switches_off_is_main_byte_for_byte():
    assert _sha(oq.compose(frozenset())) == MAIN_QUERY_SHA256
    assert oq.compose(frozenset()) == m.ORDERS_QUERY == oq.ORDERS_QUERY
    assert oq.compose(oq.groups_for_switches(shipping_fee=False, customer=False, refunds=False)) == m.ORDERS_QUERY
    assert oq.selections_for(frozenset()) == ()


@pytest.mark.parametrize("subset", list(BASE_FORM_SHA256), ids=_label)
def test_the_composer_reproduces_every_hand_written_variant_it_replaces(subset):
    assert _sha(oq.compose(subset)) == BASE_FORM_SHA256[subset]


def test_the_old_constant_names_are_the_composed_forms():
    assert m.ORDERS_QUERY_SHIPPING_FEE == oq.compose({"shipping_fee"})
    assert m.ORDERS_QUERY_WITH_CUSTOMER == oq.compose({"customer_id"})
    assert m.ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER == oq.compose({"shipping_fee", "customer_id"})


def test_lane_j_refund_group_reproduces_lane_j_head_and_its_customer_form_differs_only_in_position():
    assert _sha(oq.compose({"refunds"})) == LANE_J_REFUNDS_SHA256
    both = oq.compose({"refunds", "customer_id"})
    assert both.replace(m.CUSTOMER_ID_SELECTION, "", 1) == oq.compose({"refunds"})
    # one position for customer { id } in every form: after displayFinancialStatus (Lane I's, on main's line)
    assert "displayFinancialStatus " + m.CUSTOMER_ID_SELECTION in both


def _main_probe_store() -> list:
    return [order(i) for i in range(1, 13)]


def _raw_bodies(tmp_path, nodes, *, rules: bool = False, **switches) -> tuple[list[bytes], FakeShopify]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    fake = ComposedShopify(orders=nodes)
    entry = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    if rules:
        entry["shipping_fee_rules"] = sfx.RULES
    svc = StoreService(connections_file=write_connections(tmp_path, [entry]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), **switches)
    svc.sync("acme")
    return fake.raw, fake


def test_all_switches_off_sends_mains_raw_request_bodies(tmp_path):
    for i, kw in enumerate(({}, {"shipping_fee_checks_enabled": False, "payment_checks_enabled": False,
                                 "payment_customer_matching_enabled": False},
                            # a switch that needs another one does nothing alone (Lane I; Lane N without rules)
                            {"payment_customer_matching_enabled": True},
                            {"shipping_fee_checks_enabled": True})):
        raw, _ = _raw_bodies(tmp_path / str(i), _main_probe_store(), **kw)
        assert len(raw) == 3
        assert hashlib.sha256(b"\n".join(raw)).hexdigest() == MAIN_BODIES_SHA256, kw


# ---- field presence --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("subset", ALL_SUBSETS, ids=_label)
def test_each_group_adds_exactly_its_own_fields(subset):
    root = gq.parse(oq.compose(subset))
    order_fields, line_fields = gq.names(gq.order_node(root)), gq.names(gq.line_node(root))
    # nothing is selected twice at any level, so overlapping lanes (N and J both want totalPriceSet) merge
    assert len(order_fields) == len(set(order_fields)) and len(line_fields) == len(set(line_fields))
    assert sorted(order_fields) == sorted(BASE_ORDER_FIELDS + _added(subset, "order"))
    assert sorted(line_fields) == sorted(BASE_LINE_FIELDS + _added(subset, "line"))
    # main's fields keep their order, and the root and the connection are main's
    assert [f for f in order_fields if f in BASE_ORDER_FIELDS] == BASE_ORDER_FIELDS
    assert gq.names(root) == ["orders"]
    assert gq.names(gq.child(root, "orders").children) == ["pageInfo", "nodes"]
    for g in GROUP_NAMES:
        own = {oq.SELECTIONS[k].field for k in oq.GROUPS[g].selections}
        others = {oq.SELECTIONS[k].field for h in subset - {g} for k in oq.GROUPS[h].selections}
        present = set(order_fields) | set(line_fields)
        if g in subset:
            assert own <= present
        else:
            assert not (own - others - set(BASE_ORDER_FIELDS) - set(BASE_LINE_FIELDS)) & present


@pytest.mark.parametrize("subset", ALL_SUBSETS, ids=_label)
def test_a_wider_selection_replaces_a_narrower_one_of_the_same_field(subset):
    q = oq.compose(subset)
    root = gq.parse(q)
    if "totalPriceSet" in gq.names(gq.order_node(root)):
        tps = gq.child(gq.order_node(root), "totalPriceSet")
        want = ["shopMoney", "presentmentMoney"] if "shipping_fee" in subset else ["shopMoney"]
        assert gq.names(tps.children) == want
    assert q.count("totalPriceSet") == (1 if subset & {"shipping_fee", "refunds"} else 0)


@pytest.mark.parametrize("subset", ALL_SUBSETS, ids=_label)
def test_no_customer_field_unless_the_customer_switch_is_on(subset):
    q = oq.compose(subset)
    words = gq.all_names(gq.parse(q))
    if "customer_id" in subset:
        assert words.count("customer") == 1 and q.count("customer") == 1
        cust = gq.child(gq.order_node(gq.parse(q)), "customer")
        assert gq.names(cust.children) == ["id"] and cust.args == {}
    else:
        assert "customer" not in words and "customer" not in q.lower()
    # the other protected / identifying fields are never asked for, by any combination
    assert not set(words) & (set(m.FORBIDDEN_FIELDS) - {"customer"})


def test_only_the_customer_group_can_name_the_customer():
    for name, g in oq.GROUPS.items():
        text = "".join(oq.SELECTIONS[k].text for k in g.selections).lower()
        assert ("customer" in text) == (name == "customer_id")


# ---- the response models (C6) -----------------------------------------------------------------------------------

def _node_model(data_model):
    conn_model = data_model.model_fields["orders"].annotation
    (node,) = typing.get_args(conn_model.model_fields["nodes"].annotation)
    return node


@pytest.mark.parametrize("subset", WIRED_SUBSETS, ids=_label)
def test_each_wired_form_parses_with_a_model_of_exactly_its_fields(subset):
    query, model = m.orders_form(subset)
    assert query == oq.compose(subset)
    node = _node_model(model)
    aliases = {f.alias or k for k, f in node.model_fields.items()}
    assert aliases == set(gq.names(gq.order_node(gq.parse(query))))
    assert m.orders_form(set(subset)) == (query, model)


def test_the_wired_forms_keep_the_classes_every_lane_already_checks():
    assert m.orders_form(frozenset()) == (m.ORDERS_QUERY, m.OrdersData)
    assert m.orders_form({"shipping_fee"}) == (m.ORDERS_QUERY_SHIPPING_FEE, m.OrdersDataShipFee)
    assert m.orders_form({"customer_id"}) == (m.ORDERS_QUERY_WITH_CUSTOMER, m.OrdersDataWithCustomer)
    assert m.orders_form({"shipping_fee", "customer_id"}) == (m.ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER,
                                                              m.OrdersDataShipFeeWithCustomer)


@pytest.mark.parametrize("subset", [s for s in ALL_SUBSETS if s not in WIRED_SUBSETS], ids=_label)
def test_a_form_with_an_unwired_group_is_refused_not_guessed(subset):
    with pytest.raises(LookupError, match="refunds"):
        m.orders_form(subset)


@pytest.mark.parametrize("bad", ["shipping_fee", 1, None, [None], ["lane_o"]])
def test_orders_form_refuses_what_compose_refuses(bad):
    with pytest.raises((TypeError, ValueError)):
        m.orders_form(bad)


# ---- cost ------------------------------------------------------------------------------------------------------

def test_the_cost_estimator_matches_a_hand_count_of_main():
    # orders: 2 + n x order; order = 1 + refunded 2 + discounts 2 + discountApplications (2 + 10 x 2)
    #   + lineItems (2 + 50 x (1 + originalUnitPriceSet 2 + discountAllocations (1 + 2 + 1)))
    order_cost = 1 + 2 + 2 + (2 + 10 * 2) + (2 + 50 * (1 + 2 + 4))
    assert order_cost == 379
    assert gq.estimated_cost(m.ORDERS_QUERY, 1) == 2 + order_cost
    assert gq.estimated_cost(m.ORDERS_QUERY, 10) == 2 + 10 * order_cost
    assert gq.max_page_size(m.ORDERS_QUERY, m.ORDERS_PAGE_SIZE) == 2


def _cost_rows() -> list[str]:
    rows = []
    for s in ALL_SUBSETS:
        q = oq.compose(s)
        rows.append(f"| `{_label(s)}` | {'yes' if s in WIRED_SUBSETS else 'no'} | {gq.estimated_cost(q, 1)} | "
                    f"{gq.estimated_cost(q, m.ORDERS_PAGE_SIZE)} | {gq.max_page_size(q, m.ORDERS_PAGE_SIZE)} |")
    return rows


@pytest.mark.parametrize("subset", WIRED_SUBSETS, ids=_label)
def test_every_wired_combination_fits_the_single_query_cap_at_page_size_one(subset):
    assert gq.estimated_cost(oq.compose(subset), 1) <= gq.MAX_SINGLE_QUERY_COST


def test_a_group_may_be_wired_only_if_every_combination_with_it_fits_at_page_size_one():
    for s in ALL_SUBSETS:
        if gq.estimated_cost(oq.compose(s), 1) > gq.MAX_SINGLE_QUERY_COST:
            assert not all(oq.GROUPS[g].wired for g in s), _label(s)


@pytest.mark.parametrize("subset", ALL_SUBSETS, ids=_label)
def test_cost_grows_with_every_group_added(subset):
    base = gq.estimated_cost(oq.compose(subset), 1)
    for g in set(GROUP_NAMES) - subset:
        assert gq.estimated_cost(oq.compose(subset | {g}), 1) > base


# ---- the contract (C5) ----------------------------------------------------------------------------------------

def test_the_contract_names_every_group_switch_selection_open_item_and_cost_row():
    text = CONTRACT.read_text()
    for g in oq.GROUPS.values():
        assert f"`{g.name}`" in text
        for sw in g.switches:
            assert f"`{sw}`" in text
    for key in oq.SELECTIONS:
        assert f"`{key}`" in text
    for item in oq.OPEN_ITEMS:
        assert f"**{item}**" in text
    for row in _cost_rows():
        assert row in text, row
    assert MAIN_QUERY_SHA256 in text and MAIN_BODIES_SHA256 in text


# ---- the service, over every combination of its switches -------------------------------------------------------

CUSTOMER = {"id": "gid://shopify/Customer/900000000001"}


class ComposedShopify(FakeShopify):
    """Answers ANY composed orders form: every node gets exactly the order-level fields the query selects (the strict
    models refuse anything else). Keeps the raw bytes of every GraphQL request body."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.raw: list[bytes] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.raw.append(bytes(request.content))
        body = json.loads(request.content) if request.content else {}
        query = body.get("query", "")
        if not query.startswith("query RrOrders("):
            return super().handle(request)
        self.requests.append(request)
        self.graphql_bodies.append(body)
        wanted = set(gq.names(gq.order_node(gq.parse(query))))
        nodes = []
        for n in self.shops["acme-store"]:
            n = dict(n, customer=CUSTOMER)
            n.setdefault("presentmentCurrencyCode", "USD")
            n.setdefault("totalPriceSet", {"shopMoney": {"amount": "100.00", "currencyCode": "USD"},
                                           "presentmentMoney": {"amount": "100.00", "currencyCode": "USD"}})
            n.setdefault("shippingLines", {"pageInfo": {"hasNextPage": False}, "nodes": []})
            nodes.append({k: v for k, v in n.items() if k in wanted})
        v = body["variables"]
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + v["first"]]
        nxt = start + len(page)
        return self.json({"data": {"orders": {"pageInfo": {"hasNextPage": nxt < len(nodes),
                                                           "endCursor": f"c:{nxt}" if page else None},
                                              "nodes": page}}, "extensions": cost()})


SWITCH_COMBOS = list(itertools.product([False, True], repeat=4))


@pytest.mark.parametrize(("ship", "rules", "payments", "customer"), SWITCH_COMBOS,
                         ids=lambda v: "1" if v else "0")
def test_every_service_switch_combination_sends_exactly_its_composed_form(tmp_path, ship, rules, payments, customer):
    raw, fake = _raw_bodies(tmp_path, sfx.planted(), rules=rules, shipping_fee_checks_enabled=ship,
                            payment_checks_enabled=payments, payment_customer_matching_enabled=customer)
    want = oq.groups_for_switches(shipping_fee=ship and rules, customer=payments and customer)
    sent = {b["query"] for b in fake.graphql_bodies if b["query"] != m.PREFLIGHT_QUERY}
    assert sent == {oq.compose(want)}
    blob = b"".join(raw)
    assert (b"customer" in blob) == (payments and customer)
    assert (b"shippingLines" in blob) == (ship and rules)


@pytest.mark.parametrize("bad", ["false", 0, 1, None, ""])
@pytest.mark.parametrize("which", ["shipping_fee", "with_customer"])
def test_read_orders_refuses_a_non_boolean_switch_before_any_orders_request(bad, which):
    from store_connector.config import Secret
    from store_connector.shopify_client import ShopifySession
    fake = ComposedShopify(orders=_main_probe_store())
    s = ShopifySession("acme-store", deadline_s=30.0, transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep)
    s.use_static_token(Secret(TOKEN))
    s.preflight()
    before = len(fake.raw)
    with pytest.raises(TypeError):
        s.read_orders(now=NOW, lookback_days=30, max_orders=50, max_cost_points=10000.0, **{which: bad})
    assert len(fake.raw) == before


class RefusingShopify(ComposedShopify):
    """Refuses every form that names the customer (ACCESS_DENIED), as Shopify might without the access (D12)."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        if "customer { id }" in body.get("query", ""):
            self.raw.append(bytes(request.content))
            self.graphql_bodies.append(body)
            return self.json({"errors": [{"message": "Access denied.", "extensions": {"code": "ACCESS_DENIED"}}],
                              "extensions": cost()})
        return super().handle(request)


@pytest.mark.parametrize("ship", [False, True])
def test_a_refused_customer_form_drops_only_the_soft_group(ship):
    from store_connector.config import Secret
    from store_connector.shopify_client import ShopifySession
    fake = RefusingShopify(orders=sfx.planted())
    s = ShopifySession("acme-store", deadline_s=30.0, transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep)
    s.use_static_token(Secret(TOKEN))
    s.preflight()
    read = s.read_orders(now=NOW, lookback_days=30, max_orders=50, max_cost_points=10000.0, shipping_fee=ship,
                         with_customer=True)
    sent = [b["query"] for b in fake.graphql_bodies if b["query"] != m.PREFLIGHT_QUERY]
    keep = {"shipping_fee"} if ship else set()
    assert sent[0] == oq.compose(keep | {"customer_id"})
    assert set(sent[1:]) == {oq.compose(keep)}
    assert read.customer_form_refused == "customer_field_access_denied" and read.orders
