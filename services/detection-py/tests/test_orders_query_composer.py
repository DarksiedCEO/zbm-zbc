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
                          only_asked, plain, write_connections, write_secret)
from store_connector import orders_query as oq
from store_connector import shopify_models as m
from store_connector.config import Secret
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from store_connector.shopify_client import MAX_THROTTLE_WAIT_S, ShopifySession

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

GROUP_NAMES = ("customer_id", "line_gift_card", "line_variant", "order_changed", "order_gateways", "refunds",
               "shipping_fee")
# one plain field each: the estimator's price for it is 0
FREE = frozenset({"line_gift_card", "order_changed", "order_gateways"})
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
    assert (oq.CUSTOMER_ID, *sorted(oq.AUDIT_GROUPS), oq.REFUNDS, oq.SHIPPING_FEE) == GROUP_NAMES
    for name, g in oq.GROUPS.items():
        assert g.name == name and g.selections and g.switches and g.lane
        assert all(k in oq.SELECTIONS for k in g.selections)
        assert type(g.wired) is bool and type(g.soft) is bool
    # wired on this base: Lane N, the customer id and the audit's fields; Lane J's refund group is declared from its
    # head, not wired
    assert {g for g in oq.GROUPS if oq.GROUPS[g].wired} == set(GROUP_NAMES) - {"refunds"}
    # the contract's "on refusal" column: soft groups are dropped and re-asked, hard ones fail the read
    assert {g for g in oq.GROUPS if oq.GROUPS[g].soft} == set(GROUP_NAMES) - {"shipping_fee"}
    # each soft group can be given up alone (tests/test_orders_audit_fields.py); the hard one is in every form asked
    on = set(GROUP_NAMES) - {"refunds"}
    tried = oq.narrower(on)
    assert len(tried) == len(set(tried)) == 31 and tried[-1] == {"shipping_fee"}
    assert [len(on) - len(t) for t in tried] == [1] * 5 + [2] * 10 + [3] * 10 + [4] * 5 + [5]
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


def test_the_anchor_offsets_are_read_only_and_are_where_compose_splices():
    """rt-mutagen round 2 (d2c7f71, orders_query.py:179 proxy-drop survived): ``_ANCHOR_AT`` is a MappingProxyType
    (a write or delete raises TypeError), it equals main's anchor positions, and for every set of groups each
    anchor's selections sit in the composed text exactly at that anchor's offset, shifted by the text spliced in at
    earlier anchors, with main's bytes before and after."""
    from types import MappingProxyType
    assert type(oq._ANCHOR_AT) is MappingProxyType
    assert dict(oq._ANCHOR_AT) == oq.anchor_positions(m.ORDERS_QUERY)
    for name in oq.ANCHORS:
        with pytest.raises(TypeError):
            oq._ANCHOR_AT[name] = 0
        with pytest.raises(TypeError):
            del oq._ANCHOR_AT[name]
    assert dict(oq._ANCHOR_AT) == oq.anchor_positions(m.ORDERS_QUERY)
    for subset in ALL_SUBSETS:
        text = oq.compose_declared(subset)
        by_anchor: dict = {}
        for key in oq.selections_for(subset):
            sel = oq.SELECTIONS[key]
            by_anchor[sel.anchor] = by_anchor.get(sel.anchor, "") + sel.text
        shift, last = 0, 0
        for name in sorted(oq._ANCHOR_AT, key=oq._ANCHOR_AT.__getitem__):
            at = oq._ANCHOR_AT[name]
            assert text[last + shift:at + shift] == m.ORDERS_QUERY[last:at], (subset, name)
            added = by_anchor.get(name, "")
            assert text[at + shift:at + shift + len(added)] == added, (subset, name)
            shift += len(added)
            last = at
        assert text[last + shift:] == m.ORDERS_QUERY[last:]
        assert len(text) == len(m.ORDERS_QUERY) + shift


# ---- determinism and refusals (C1) -----------------------------------------------------------------------------

@pytest.mark.parametrize("subset", ALL_SUBSETS, ids=_label)
def test_composition_is_the_same_bytes_for_any_order_and_any_duplicates(subset):
    # round 2 (C1, rt-gremlin G1): only a set / frozenset is accepted, so "order" is the set's insertion order and
    # "duplicates" are repeats while building it; a list, tuple or iterator is refused (test_orders_query_round2.py)
    want = oq.compose_declared(subset)
    items = sorted(subset)
    for perm in itertools.islice(itertools.permutations(items), 24):
        assert oq.compose_declared(set(perm)) == want
        assert oq.compose_declared(set(list(perm) + list(perm))) == want
        assert oq.compose_declared(frozenset(reversed(perm))) == want
        if perm:
            with pytest.raises(TypeError):
                oq.compose_declared(perm)
    assert oq.compose_declared(set(subset)) == oq.compose_declared(frozenset(subset)) == want
    assert oq.selections_for(set(reversed(items))) == oq.selections_for(frozenset(items))


@pytest.mark.parametrize("bad", ["shipping_fee", b"refunds", 1, None, True, ["shipping_fee", 1],
                                 ["shipping_fee", None], [True], [b"customer_id"], ["shipping_fee"],
                                 {"shipping_fee", 1}, {"shipping_fee", None}, {True}, {b"customer_id"},
                                 {"customer_id": False}])
def test_compose_refuses_anything_but_a_set_of_group_names(bad):
    with pytest.raises(TypeError):
        oq.compose_declared(bad)
    with pytest.raises(TypeError):
        oq.selections_for(bad)


@pytest.mark.parametrize("bad", [{"lane_o"}, {"customer"}, {"Shipping_Fee"}, {"shipping_fee", ""}, {" refunds"}])
def test_compose_refuses_an_unknown_group(bad):
    with pytest.raises(ValueError):
        oq.compose_declared(bad)


@pytest.mark.parametrize("ship", [False, True])
@pytest.mark.parametrize("customer", [False, True])
@pytest.mark.parametrize("refunds", [False, True])
def test_switches_map_to_groups(ship, customer, refunds):
    if refunds:      # orders-read fix 1: the unwired refunds group is refused until Lane J wires it
        with pytest.raises(LookupError):
            oq.groups_for_switches(shipping_fee=ship, customer=customer, refunds=refunds)
        return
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
    assert _sha(oq.compose_declared(subset)) == BASE_FORM_SHA256[subset]


def test_the_old_constant_names_are_the_composed_forms():
    assert m.ORDERS_QUERY_SHIPPING_FEE == oq.compose_declared({"shipping_fee"})
    assert m.ORDERS_QUERY_WITH_CUSTOMER == oq.compose_declared({"customer_id"})
    assert m.ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER == oq.compose_declared({"shipping_fee", "customer_id"})


def test_lane_j_refund_group_reproduces_lane_j_head_and_its_customer_form_differs_only_in_position():
    assert _sha(oq.compose_declared({"refunds"})) == LANE_J_REFUNDS_SHA256
    both = oq.compose_declared({"refunds", "customer_id"})
    assert both.replace(m.CUSTOMER_ID_SELECTION, "", 1) == oq.compose_declared({"refunds"})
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
    root = gq.parse(oq.compose_declared(subset))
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
    q = oq.compose_declared(subset)
    root = gq.parse(q)
    if "totalPriceSet" in gq.names(gq.order_node(root)):
        tps = gq.child(gq.order_node(root), "totalPriceSet")
        want = ["shopMoney", "presentmentMoney"] if "shipping_fee" in subset else ["shopMoney"]
        assert gq.names(tps.children) == want
    assert q.count("totalPriceSet") == (1 if subset & {"shipping_fee", "refunds"} else 0)


@pytest.mark.parametrize("subset", ALL_SUBSETS, ids=_label)
def test_no_customer_field_unless_the_customer_switch_is_on(subset):
    q = oq.compose_declared(subset)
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
    assert query == oq.compose_declared(subset)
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
    for s in (s for s in ALL_SUBSETS if not s & FREE):
        q = oq.compose_declared(s)
        rows.append(f"| `{_label(s)}` | {'yes' if s in WIRED_SUBSETS else 'no'} | {gq.estimated_cost(q, 1)} | "
                    f"{gq.estimated_cost(q, m.ORDERS_PAGE_SIZE)} | {gq.max_page_size(q, m.ORDERS_PAGE_SIZE)} |")
    return rows


@pytest.mark.parametrize("subset", WIRED_SUBSETS, ids=_label)
def test_every_wired_combination_fits_the_single_query_cap_at_page_size_one(subset):
    assert gq.estimated_cost(oq.compose_declared(subset), 1) <= gq.MAX_SINGLE_QUERY_COST


def test_a_group_may_be_wired_only_if_every_combination_with_it_fits_at_page_size_one():
    for s in ALL_SUBSETS:
        if gq.estimated_cost(oq.compose_declared(s), 1) > gq.MAX_SINGLE_QUERY_COST:
            assert not all(oq.GROUPS[g].wired for g in s), _label(s)


@pytest.mark.parametrize("subset", ALL_SUBSETS, ids=_label)
def test_cost_grows_with_every_group_added(subset):
    base = gq.estimated_cost(oq.compose_declared(subset), 1)
    for g in set(GROUP_NAMES) - subset:
        more = gq.estimated_cost(oq.compose_declared(subset | {g}), 1)
        assert more == base if g in FREE else more > base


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


def _promise(n: int) -> str:
    """The text of the contract's numbered promise ``n`` (from ``n. **`` up to the next numbered item or heading).
    Fails if the promise is missing or appears more than once."""
    import re
    text = CONTRACT.read_text()
    starts = [mt.start() for mt in re.finditer(rf"^{n}\. \*\*", text, flags=re.M)]
    assert len(starts) == 1, f"contract promise {n} must appear exactly once, found {len(starts)}"
    rest = text[starts[0]:]
    end = re.search(r"^(\d+\. \*\*|#)", rest[1:], flags=re.M)
    return rest[: end.start() + 1] if end else rest


def _bool_switches_of_store_service() -> set[str]:
    """Every keyword of ``StoreService.__init__`` annotated ``bool``: the switches promise 8 must list."""
    import inspect
    params = inspect.signature(StoreService.__init__).parameters
    return {n for n, p in params.items() if p.annotation in (bool, "bool")}


def test_contract_promise_8_lists_exactly_the_switches_store_service_checks():
    """C5 (rt-counterfeit round 2, d2c7f71): promise 8's switch list is tied to the code. Dropping a switch from the
    list, or adding one the code does not check, fails here; and every listed switch is really refused."""
    import re
    p8 = _promise(8)
    assert "Switches are checked where they enter" in p8
    head = p8.split(") that is not a real `bool`", 1)
    assert len(head) == 2, "promise 8 must keep its '(<switch list>) that is not a real `bool`' sentence"
    listed = re.findall(r"`([a-z_]+)`", head[0].rsplit("(", 1)[1])
    assert len(listed) == len(set(listed))
    want = _bool_switches_of_store_service()
    assert "payment_customer_matching_enabled" in want and len(want) == 8
    assert set(listed) == want
    for name in listed:
        with pytest.raises(TypeError, match=name):
            StoreService(**{name: "false"})


# Every module-level registry promise 9 names, with the object it names.
FROZEN_REGISTRIES = {
    "GROUPS": oq.GROUPS, "SELECTIONS": oq.SELECTIONS, "ANCHORS": oq.ANCHORS, "OPEN_ITEMS": oq.OPEN_ITEMS,
    "_ANCHOR_AT": oq._ANCHOR_AT, "shopify_models._ORDERS_MODELS": m._ORDERS_MODELS,
}


def test_contract_promise_9_names_exactly_the_frozen_registries_and_their_member_types():
    """C5 (rt-counterfeit round 2, d2c7f71): promise 9 is tied to the code. Removing it, dropping a registry from its
    list, or claiming members of fewer field types than they hold fails here."""
    import dataclasses
    import re
    from types import MappingProxyType
    p9 = " ".join(_promise(9).split())
    assert "The registry is read-only in-process" in p9
    head = p9.split(" are `MappingProxyType`s", 1)
    assert len(head) == 2, "promise 9 must keep its '<registries> are `MappingProxyType`s' sentence"
    named = re.findall(r"`([A-Za-z_.]+)`", head[0])
    assert len(named) == len(set(named)) and set(named) == set(FROZEN_REGISTRIES), named
    # every module-level MappingProxyType in orders_query is in the list (none can be added and left out)
    proxies = {k for k, v in vars(oq).items() if isinstance(v, MappingProxyType)}
    assert proxies == {k for k in FROZEN_REGISTRIES if "." not in k}
    for name, reg in FROZEN_REGISTRIES.items():
        assert type(reg) is MappingProxyType, name
        key = next(iter(reg))
        with pytest.raises(TypeError):
            reg[key] = reg[key]
        with pytest.raises(TypeError):
            del reg[key]
    # the member claim: strings, ints, or frozen dataclasses whose fields are str, int, bool and tuple only
    assert "frozen dataclass" in p9 and all(f"`{t}`" in p9 for t in ("str", "int", "bool", "tuple"))
    assert "of tuples and strings" not in p9
    field_types = set()
    for name, reg in FROZEN_REGISTRIES.items():
        if name == "shopify_models._ORDERS_MODELS":
            continue                       # its members are pydantic model classes (named separately in the text)
        for v in reg.values():
            if dataclasses.is_dataclass(v):
                assert type(v).__dataclass_params__.frozen, (name, v)
                field_types |= {type(getattr(v, f.name)) for f in dataclasses.fields(v)}
            else:
                assert type(v) in (str, int), (name, v)
    assert field_types == {str, int, bool, tuple}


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
            n = only_asked(n, query)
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
    want = oq.groups_for_switches(shipping_fee=ship and rules, customer=payments and customer, audit=payments)
    sent = {b["query"] for b in fake.graphql_bodies if plain(b["query"]) != m.PREFLIGHT_QUERY}
    assert sent == {oq.compose_declared(want)}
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
    sent = [b["query"] for b in fake.graphql_bodies if plain(b["query"]) != m.PREFLIGHT_QUERY]
    keep = {"shipping_fee"} if ship else set()
    assert sent[0] == oq.compose_declared(keep | {"customer_id"})
    assert set(sent[1:]) == {oq.compose_declared(keep)}
    assert read.customer_form_refused == "customer_field_access_denied" and read.orders


# ---- read_orders behaviour (round 2: rt-mutagen 385, 398, 402 and the E2 survivors) --------------------------------

class PagedShopify(FakeShopify):
    """Answers any composed orders form with exactly the order-level fields it selects. Hooks:
    ``refuse(query, first)`` -> True answers MAX_COST_EXCEEDED; ``shape(query, variables, page, nxt)`` -> the
    connection dict to send (default: a correct page); ``ext(n)`` -> the extensions of the n-th orders answer."""

    def __init__(self, orders, *, refuse=None, shape=None, ext=None, scopes=("read_orders", "read_all_orders")):
        super().__init__(orders=orders, scopes=scopes)
        self.refuse = refuse or (lambda q, first: False)
        self.shape = shape
        self.ext = ext or (lambda n: cost())
        self.sent: list[tuple[str, int, object]] = []     # (query, first, after) of every orders request
        self.qs: list[str] = []                             # the date filter variable of every orders request

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        query = body.get("query", "")
        if not query.startswith("query RrOrders("):
            return super().handle(request)
        v = body["variables"]
        self.sent.append((query, v["first"], v["after"]))
        self.qs.append(v["q"])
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


# the lookback window without read_all_orders (S10) and the max_orders cap

@pytest.mark.parametrize("scopes, lookback, want_days, want_limited", [
    (("read_orders",), 90, 60, True),                       # longer than 60 days without the scope: cut to 60
    (("read_orders",), 60, 60, False),                      # exactly 60: not cut
    (("read_orders",), 30, 30, False),
    (("read_orders", "read_all_orders"), 90, 90, False),    # the scope allows the whole lookback
])
def test_the_lookback_is_cut_to_60_days_only_without_read_all_orders(scopes, lookback, want_days, want_limited):
    from datetime import timedelta
    fake = PagedShopify(_orders(3), scopes=scopes)
    now = NOW.replace(microsecond=123456)
    read = _read(_session(fake), now=now, lookback_days=lookback)
    assert read.lookback_days == want_days and read.lookback_limited_by_scope is want_limited
    assert read.window_start == (now - timedelta(days=want_days)).replace(microsecond=0)
    assert read.window_start.microsecond == 0
    start = read.window_start.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert fake.qs and set(fake.qs) == {f"created_at:>='{start}'"}


def test_reaching_max_orders_exactly_with_more_pages_truncates_by_max_orders():
    fake = PagedShopify(_orders(25))
    read = _read(_session(fake), max_orders=20)
    assert read.truncated_by == "max_orders" and len(read.orders) == 20
    assert [f for _, f, _ in fake.sent] == [10, 10]
