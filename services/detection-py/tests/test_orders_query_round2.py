"""Round-2 rule tests for the ONE composed Shopify orders query (red team rt-2026-12-11/orders-query-b8a0137).
Contract: docs/rr/contracts/orders-query.md. Fake data only, no network. Written before the fixes (falcon rule 1).

  C1  the composer takes only a set / frozenset of group names: a mapping (whose OFF values would be read as ON by its
      keys), a list, a tuple, an iterator, a string or anything else is refused (rt-gremlin G1);
  C1  StoreService refuses a non-bool switch at construction, with an error naming the switch, so a falsy non-bool
      can no longer surface later as a "bad Shopify answer" (rt-gremlin G2), and string switches meaning off can
      no longer send ``customer { id }`` (rt-gremlin G3);
  C7  the registry really is read-only in-process (rt-counterfeit C1): every write to GROUPS, SELECTIONS, ANCHORS,
      OPEN_ITEMS and shopify_models._ORDERS_MODELS fails, and the composed forms are unchanged afterwards;
  read_orders behaviour (rt-mutagen 385 / 398 / 402 and the other E2 survivors) is in test_orders_query_composer.py,
      so the red team's fixed mutation test list runs it.
"""

from __future__ import annotations

import collections
import types

import pytest

from store_connector import orders_query as oq
from store_connector import shopify_models as m
from store_connector.reasons import StoreError
from store_connector.service import StoreService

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


@pytest.mark.parametrize("fn", ["group_set", "selections_for", "compose", "orders_form"])
def test_the_refusal_names_what_is_accepted(fn):
    target = m.orders_form if fn == "orders_form" else getattr(oq, fn)
    with pytest.raises(TypeError, match=r"^groups must be a set or frozenset of group names \(a mapping"):
        target({"customer_id": False})


def test_the_discount_allocations_cost_assumption_is_an_open_item():
    """C5: the load-bearing estimator assumption (rt-siphon) is named in code and contract, with what settles it."""
    text = oq.OPEN_ITEMS["OQ-COST-DA"]
    assert "discountAllocations" in text and "ONE object" in text and "Cost-Debug" in text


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
    assert {g for g in oq.GROUPS if oq.GROUPS[g].soft and oq.GROUPS[g].wired} == {"customer_id", *oq.AUDIT_GROUPS}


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
