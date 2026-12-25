"""Rule tests for the LOCAL items of the int7 orders red team (rt-2026-12-11, base 7585e14). Fake data only.

  - H5 (rt-mutagen, shopify_client.py:380): once the customer form is given up, a later error answer is NOT a customer
    refusal: it fails the read as it would have without customer matching.
  - rt-siphon (shopify_client.py:387): after a fallback the page size never grows back past the last size Shopify
    accepted in this read.
  - rt-counterfeit: the contract's "wired here", "on refusal" and switches columns are bound to the code's registry;
    guest-only reads do not say customers were compared.
  - rt-inquisitor: read_orders' docstring and FieldGroup.switches' comment say what the code does.
  - the unwired refunds group is refused by groups_for_switches, compose and orders_form alike.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

import _gql_cost as gq
from _order_read_fakes import AnyFormShopify, err, run_sync
from _store_fakes import order
from store_connector import orders_query as oq
from store_connector import service as service_mod
from store_connector import shopify_client as sc
from store_connector import shopify_models as m

CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "rr" / "contracts" / "orders-query.md"
PAY_CUSTOMER = dict(payment_checks_enabled=True, payment_customer_matching_enabled=True)


# ---- H5: errors after the soft fallback still fail the read -----------------------------------------------------

def _refuse_shipping(fake, body, q, idx):
    if "shippingLines" in q:
        return err(fake, "ACCESS_DENIED", "shipping refused")


def test_a_hard_group_refused_after_the_customer_fallback_fails_the_read_closed():
    """repro_h5's setup: shipping fee + customer matching on, Shopify refuses every form that selects shippingLines.
    Every form without one or more of the soft fields (the customer, the audit's four) is tried once; the refusal of
    the shipping-only form then fails the read STORE_AUTH_REFUSED. Mutant H5 (``soft=with_customer``)
    re-asks until max_pages and completes the sync."""
    fake = AnyFormShopify([order(i) for i in range(1, 26)], hook=_refuse_shipping)
    _, result, error, _ = run_sync(fake, rules=True, shipping_fee_checks_enabled=True, **PAY_CUSTOMER)
    assert result is None and error == "STORE_AUTH_REFUSED"
    sent = [b["query"] for b in fake.orders_bodies]
    assert len(sent) == len(set(sent)) == 32 and sent[-1] == m.ORDERS_QUERY_SHIPPING_FEE
    assert "customer { id }" in sent[0] and "customer { id }" not in sent[1]


@pytest.mark.parametrize("code,expected", [(None, "STORE_RESPONSE_INVALID"), ("BAD_REQUEST", "STORE_RESPONSE_INVALID"),
                                           ("ACCESS_DENIED", "STORE_AUTH_REFUSED")])
def test_any_error_after_the_fallback_fails_the_read(code, expected):
    """Without shipping fee: the customer form is refused on page 1; every later error answer (to the plain form)
    fails the read with main's code instead of being taken for one more customer refusal."""
    def hook(fake, body, q, idx):
        if idx == 0:
            return err(fake, "ACCESS_DENIED", "customer refused")
        if idx == 2:
            return err(fake, code, "later error")
    fake = AnyFormShopify([order(i) for i in range(1, 26)], hook=hook)
    _, result, error, _ = run_sync(fake, **PAY_CUSTOMER)
    assert result is None and error == expected
    assert len(fake.orders_bodies) == 3


# ---- rt-siphon: no regrowth after the fallback ------------------------------------------------------------------

def _cost_refusal(fake, c):
    return err(fake, "MAX_COST_EXCEEDED", "too costly", {"cost": {
        "requestedQueryCost": c, "actualQueryCost": None,
        "throttleStatus": {"maximumAvailable": 1000, "currentlyAvailable": 1000, "restoreRate": 50}}})


def test_after_the_customer_form_is_too_costly_at_one_order_the_page_size_stays_at_the_last_accepted():
    """repro_fallback_regrow: a cap between the plain and the customer cost at one order per page. Nothing was ever
    accepted at more than one order, so no plain request asks for more than one (7585e14 sent 10, 5 and 2, each
    refused: 3 extra requests, 14,549 points vs 8,100)."""
    cap = 381

    def refuse(fake, b, q, i):
        c = gq.estimated_cost(q, b["variables"]["first"])
        if c > cap:
            return _cost_refusal(fake, c)
    fake = AnyFormShopify([order(i) for i in range(1, 26)], hook=refuse)
    _, result, error, _ = run_sync(fake, **PAY_CUSTOMER)
    assert error is None
    bodies = fake.orders_bodies
    last_customer = max(i for i, b in enumerate(bodies) if "customer { id }" in b["query"])
    after = [b["variables"]["first"] for b in bodies[last_customer + 1:]]
    assert after and max(after) == 1
    refused_after = [b for b in bodies[last_customer + 1:]
                     if gq.estimated_cost(b["query"], b["variables"]["first"]) > cap]
    assert refused_after == []
    assert result["cost_points"] < 14549


def test_after_a_later_fallback_the_plain_form_is_refused_at_most_once_then_keeps_the_size_known_safe():
    """Q-ORF-1 (coordinator, Dec 12 2026): page sizes are remembered PER FORM. The customer form is accepted at 5 on
    page 1 (refused at 10), then refused at every size on page 2 with a cost over the documented 1,000-point cap. The
    plain form was never asked, so it starts at the normal size and may be refused once; it then goes on at 5, the
    size at which the customer form (a superset of it) was accepted, never at a size below that."""
    state = {"accepted": False}

    def hook(fake, b, q, i):
        first = b["variables"]["first"]
        if "customer { id }" in q:
            if first > 5 or state["accepted"]:
                return _cost_refusal(fake, 2000)
            state["accepted"] = True
            return None
        if first > 5:
            return _cost_refusal(fake, 2000)
    fake = AnyFormShopify([order(i) for i in range(1, 26)], hook=hook)
    _, result, error, _ = run_sync(fake, **PAY_CUSTOMER)
    assert error is None and result["orders_read"] == 25
    plain = [b["variables"]["first"] for b in fake.orders_bodies if "customer { id }" not in b["query"]]
    assert plain[0] == 10 and plain[1:] == [5, 5, 5, 5]
    refused_plain = sum(1 for f in plain if f > 5)
    assert refused_plain == 1


def _refuse_customer_over_cap(fake, b, q, i):
    """rt-blackout b_fallback ``kind=max_cost persistent=1``: every customer form refused, requested cost 1200."""
    if "customer { id }" in q:
        return _cost_refusal(fake, 1200)


@pytest.mark.parametrize("ship", [False, True])
def test_b_fallback_only_the_customer_form_too_costly_keeps_the_plain_form_at_the_normal_size(ship):
    """Q-ORF-1: b_fallback's 25-order read. Only the refused form drops; the plain form, never refused, reads at the
    normal size: 4 customer requests (10, 5, 2, 1, all refused) + 3 plain pages = 7 requests (f8c9f041: 29), and no
    plain request refused (refused cost no higher than before)."""
    fake = AnyFormShopify([order(i) for i in range(1, 26)], hook=_refuse_customer_over_cap)
    _, result, error, _ = run_sync(fake, rules=ship, shipping_fee_checks_enabled=ship, **PAY_CUSTOMER)
    assert error is None and result["orders_read"] == 25
    sizes = [("C" if "customer { id }" in b["query"] else "P", b["variables"]["first"]) for b in fake.orders_bodies]
    assert sizes == [("C", 10), ("C", 5), ("C", 2), ("C", 1), ("P", 10), ("P", 10), ("P", 10)]
    assert len(fake.orders_bodies) == 7


def test_the_plain_form_alone_still_halves_exactly_as_main():
    """Switch off (no customer form): the plain form is refused at 10 and 5 and read at 2, as main does."""
    def hook(fake, b, q, i):
        if b["variables"]["first"] > 2:
            return _cost_refusal(fake, 1200)
    fake = AnyFormShopify([order(i) for i in range(1, 6)], hook=hook)
    _, result, error, _ = run_sync(fake)
    assert error is None
    assert [b["variables"]["first"] for b in fake.orders_bodies] == [10, 5, 2, 2, 2]


# ---- the contract's columns are the code's ----------------------------------------------------------------------

def _contract_rows(text: str) -> dict:
    """group -> (switches cell, wired cell, refusal cell) from the contract's group table."""
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 6 and re.fullmatch(r"`[a-z_]+`", cells[0]):
            rows[cells[0].strip("`")] = (cells[2], cells[4], cells[5])
    return rows


def check_contract_columns(text: str) -> None:
    rows = _contract_rows(text)
    assert set(rows) == set(oq.GROUPS), "the table must list every group exactly once"
    for name, g in oq.GROUPS.items():
        switches, wired, refusal = rows[name]
        assert set(re.findall(r"`(RR_[A-Z_]+)`", switches)) == set(g.switches), name
        assert wired.lstrip("*").lower().startswith("yes" if g.wired else "no"), name
        assert refusal.lower().startswith("soft" if g.soft else "hard"), name


def test_the_contract_wired_soft_hard_and_switch_columns_match_the_registry():
    check_contract_columns(CONTRACT.read_text())


@pytest.mark.parametrize("swap", [("soft: dropped, the page", "hard: dropped, the page"),
                                  ("hard: a refusal fails", "soft: a refusal fails"),
                                  ("| yes (Lane I) |", "| no (Lane I) |"),
                                  ("**no**: declared", "yes: declared"),
                                  ("`RR_STORE_SHIPPING_FEE_CHECKS_ENABLED` and at least",
                                   "`RR_STORE_COUPON_CHECKS_ENABLED` and at least")])
def test_the_column_check_fails_on_an_inverted_contract_copy(swap):
    """C7: rt-counterfeit's copy with the hard rule inverted passed the old test; each such edit fails this one."""
    text = CONTRACT.read_text()
    assert swap[0] in text
    with pytest.raises(AssertionError):
        check_contract_columns(text.replace(swap[0], swap[1], 1))


# ---- truthful customer flags on guest-only reads ----------------------------------------------------------------

def test_a_guest_only_read_does_not_say_customers_were_compared():
    fake = AnyFormShopify([order(i, status="AUTHORIZED") for i in range(1, 9)], customer=lambda n, i: None)
    _, _, error, snap = run_sync(fake, **PAY_CUSTOMER)
    assert error is None
    assert all("customer_compared" not in r for r in snap["payments"])
    assert snap["coverage"]["payments"]["no_customer_named"] is True
    assert snap["coverage"]["customer_data"] == service_mod.CUSTOMER_DATA_ID_NONE_GIVEN
    assert "compared during the read" not in snap["coverage"]["customer_data"]
    assert snap["coverage"]["agents"]["failed-payments-v1"]["why"] == service_mod.PAYMENTS_COVERAGE_WHY_CUSTOMER_NONE


def test_only_records_whose_own_order_named_a_customer_say_compared():
    fake = AnyFormShopify([order(i, status="AUTHORIZED") for i in range(1, 9)],
                          customer=lambda n, i: {"id": "gid://shopify/Customer/5550100"} if i % 2 else None)
    snap = run_sync(fake, **PAY_CUSTOMER)[3]
    flags = {r["order_id"]: r.get("customer_compared") for r in snap["payments"]}
    assert flags == {f"shopify-order-{5000 + i}": (True if (i - 1) % 2 else None) for i in range(1, 9)}
    assert snap["coverage"]["payments"]["customer_compared"] is True
    assert "no_customer_named" not in snap["coverage"]["payments"]
    assert snap["coverage"]["customer_data"] == service_mod.CUSTOMER_DATA_ID_ONLY


# ---- C5: the docstring and the comment say what the code does ---------------------------------------------------

def test_read_orders_docstring_no_longer_promises_the_read_never_fails_because_of_the_customer_field():
    doc = inspect.getdoc(sc.ShopifySession.read_orders)
    assert "never fails because of the customer field alone" not in doc
    assert "STORE_RESPONSE_INVALID" in doc


@pytest.mark.parametrize("bad", [{"id": 12345}, {"id": "x" * 5000}])
def test_a_malformed_customer_node_fails_the_read_as_the_docstring_says(bad):
    fake = AnyFormShopify([order(i) for i in range(1, 6)], customer=lambda n, i: bad)
    _, result, error, _ = run_sync(fake, **PAY_CUSTOMER)
    assert result is None and error == "STORE_RESPONSE_INVALID"


def test_an_oversized_answer_to_the_customer_form_fails_the_read_as_the_docstring_says():
    def hook(fake, body, q, idx):
        return fake.json({"data": None, "pad": "x" * (sc.MAX_RESPONSE_BYTES + 10)})
    _, result, error, _ = run_sync(AnyFormShopify([order(1)], hook=hook), **PAY_CUSTOMER)
    assert result is None and error == "STORE_RESPONSE_INVALID"


def test_the_switches_comment_does_not_say_all_of_them_turn_the_group_on():
    src = inspect.getsource(oq.FieldGroup)
    line = next(ln for ln in src.splitlines() if ln.strip().startswith("switches:"))
    assert "all of them" not in line


# ---- the unwired refunds group is refused everywhere -------------------------------------------------------------

def test_groups_for_switches_refuses_the_unwired_refunds_group():
    with pytest.raises(LookupError):
        oq.groups_for_switches(shipping_fee=False, customer=False, refunds=True)


@pytest.mark.parametrize("groups", [{"refunds"}, {"refunds", "customer_id"}, frozenset({"refunds", "shipping_fee"})])
def test_compose_and_orders_form_refuse_the_unwired_refunds_group(groups):
    with pytest.raises(LookupError):
        oq.compose(groups)
    with pytest.raises(LookupError):
        m.orders_form(groups)
    assert "refunds(first:" in oq.compose_declared(groups)     # the contract's cost table may still price it


def test_no_source_module_composes_a_declared_but_unwired_group():
    src = Path(oq.__file__).parent
    users = [p.name for p in src.glob("*.py") if "compose_declared" in p.read_text() and p.name != "orders_query.py"]
    assert users == []


def test_plain_form_refused_at_the_size_its_superset_was_accepted_at_halves_once_not_re_asks():
    """Customer form accepted at 10 on page 1, then refused at every size (cost 2000). Plain form starts at 10; if
    Shopify refuses it there, it halves once to 5 (it never re-asks 10)."""
    state = {"accepted": False}

    def hook(fake, b, q, i):
        first = b["variables"]["first"]
        if "customer { id }" in q:
            if state["accepted"]:
                return _cost_refusal(fake, 2000)
            state["accepted"] = True
            return None
        if first > 5:
            return _cost_refusal(fake, 2000)
    fake = AnyFormShopify([order(i) for i in range(1, 26)], hook=hook)
    _, result, error, _ = run_sync(fake, **PAY_CUSTOMER)
    assert error is None and result["orders_read"] == 25
    plain = [b["variables"]["first"] for b in fake.orders_bodies if "customer { id }" not in b["query"]]
    assert plain == [10, 5, 5, 5]


@pytest.mark.parametrize("refused,first_plain", [(1000, 1), (1001, 10)])
def test_a_customer_refusal_at_the_documented_cap_counts_as_under_it(refused, first_plain):
    """S6: a single query may cost up to 1,000 points. A refusal at exactly 1,000 is not explained by the documented
    cap, so the plain form starts at the known-safe size (1); above it, at the normal size."""
    def hook(fake, b, q, i):
        if "customer { id }" in q:
            return _cost_refusal(fake, refused)
    fake = AnyFormShopify([order(i) for i in range(1, 6)], hook=hook)
    _, _, error, _ = run_sync(fake, **PAY_CUSTOMER)
    assert error is None
    plain = [b["variables"]["first"] for b in fake.orders_bodies if "customer { id }" not in b["query"]]
    assert plain[0] == first_plain
