"""Rule tests: ONE owner of order identity within one orders read (orders-read fix 1, Dec 11 2026; contract:
docs/rr/contracts/order-identity.md). Fake data only.

A paged read is not a transaction: the same order can come back on a later page (a duplicate across pages, or a cursor
reset partway), and the copies can disagree (AUTHORIZED on page 1, PAID on page 2; no refund, then a full refund).
The money rule (Andre: airtight) is that no figure exceeds money that moved, so:

  - identical copies collapse to one;
  - copies that differ are CONFLICTED: no RR check takes a figure from either copy, and each check says so in its
    counts (``left_out["order_copies_conflict"]``);
  - every RR check consumes only that de-duplicated view, never the raw pages;
  - main's own translate is untouched; it is handed the view too (round 2, L8).

These rules were written before the code (Falcon doctrine 1) and fail on 7585e14 (the red-team base).
"""

from __future__ import annotations

import ast
import itertools
import json
import random
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import AwareDatetime

import _shipfee_fixtures as sfx
from _order_read_fakes import AnyFormShopify, repeat_on_page_two, run_sync
from _payment_kind import kind
from _store_fakes import NOW, code_app, money, order
from agents import failed_payments as fp
from agents import shipping_fee_leaks as sf
try:
    from store_connector import order_view as ov
except ImportError:          # 7585e14 has no view: every test below must still run there, and fail
    ov = None
from store_connector import service as service_mod
from store_connector import shopify_models as m
from zbm_schema.payments import OrderPaymentState
from zbm_schema.shipping_fee import ShipFeeOrderRecord, ShippingFeeRules

CONFLICT = "order_copies_conflict"
ALL_ON = dict(shipping_fee_checks_enabled=True, payment_checks_enabled=True, payment_customer_matching_enabled=True)
SERVICE_SRC = Path(service_mod.__file__)


def _node(raw: dict, model=m.OrderNode):
    return model.model_validate_json(json.dumps(raw))


def _full_refund(n: dict) -> dict:
    n["displayFinancialStatus"] = "REFUNDED"
    n["totalRefundedSet"] = {"shopMoney": dict(n["totalPriceSet"]["shopMoney"])}
    return n


def _ship_figures(snap) -> dict:
    recs = [ShipFeeOrderRecord.model_validate(r) for r in snap["shipping_fee"]]
    out: dict = {}
    for f in sf.detect(recs, client_id="acme-fake", rules=ShippingFeeRules.model_validate(sfx.RULES)):
        if f.recoverable_value is not None and f.recoverable_value.amount_usd > 0:
            out[f.entity_id] = out.get(f.entity_id, Decimal("0")) + Decimal(f.recoverable_value.amount_usd)
    return out


def _pay_figures(snap) -> list:
    """(order, kind, its record's merchandise amount) of each open or lowered finding. The finding itself carries no
    figure (tests/_payment_kind.py); the record's amount keeps these comparisons as strong as they were."""
    recs = [OrderPaymentState.model_validate(r) for r in snap["payments"]]
    net = {r.order_id: r.merchandise_net_usd for r in recs}
    return [(f.entity_id, kind(f), Decimal(net[f.entity_id]))
            for f in fp.detect(recs, client_id="acme-fake", as_of=NOW) if kind(f) != "none"]


# ---- the view itself -------------------------------------------------------------------------------------------

def test_identical_copies_collapse_to_one_in_first_copy_order():
    a, b, c = order(1), order(2), order(3)
    view = ov.build([_node(a), _node(b), _node(a), _node(c), _node(a)])
    assert [n.legacyResourceId for n in view.orders] == ["5001", "5002", "5003"]
    assert view.duplicates == 2 and view.conflicted == () and view.conflicted_ids == ()


@pytest.mark.parametrize("field,value", [
    ("displayFinancialStatus", "PAID"), ("totalRefundedSet", money("1.00")), ("cancelledAt", "2026-10-24T11:00:00Z"),
    ("test", True), ("edited", True), ("createdAt", "2026-10-01T00:00:00Z"), ("currencyCode", "CAD"),
    ("totalDiscountsSet", money("3.00")),
])
def test_copies_that_differ_in_any_field_are_conflicted_and_leave_the_view(field, value):
    a = order(1, status="AUTHORIZED")
    b = dict(json.loads(json.dumps(a)), **{field: value})
    view = ov.build([_node(a), _node(order(2)), _node(b)])
    assert [n.legacyResourceId for n in view.orders] == ["5002"]
    assert view.conflicted_ids == ("5001",) and view.duplicates == 0
    assert [len(g) for g in view.conflicted] == [2]


def test_a_line_item_difference_is_a_conflict_too():
    a = order(1)
    b = json.loads(json.dumps(a))
    b["lineItems"]["nodes"][0]["currentQuantity"] = 0
    assert ov.build([_node(a), _node(b)]).conflicted_ids == ("5001",)


def test_three_copies_one_differing_conflicts_all_of_them():
    a = order(1)
    b = dict(json.loads(json.dumps(a)), displayFinancialStatus="REFUNDED")
    view = ov.build([_node(a), _node(a), _node(b)])
    assert view.orders == () and view.conflicted_ids == ("5001",) and len(view.conflicted[0]) == 3


def test_a_field_only_one_form_selects_is_not_a_difference():
    """Customer form given up between the pages: the page-1 copy has ``customer``, the page-2 copy cannot."""
    a = order(1)
    with_customer = _node(dict(a, customer={"id": "gid://shopify/Customer/555010101"}), m.OrderNodeWithCustomer)
    view = ov.build([with_customer, _node(a)])
    assert view.conflicted == () and view.duplicates == 1 and len(view.orders) == 1


def test_the_view_refuses_anything_but_a_list_or_tuple_of_order_nodes():
    with pytest.raises(TypeError):
        ov.build(iter([_node(order(1))]))
    with pytest.raises(TypeError):
        ov.build([order(1)])


# ---- the red-team findings, through the store sync ---------------------------------------------------------------

def test_shipping_fee_takes_no_figure_from_an_order_whose_later_copy_records_a_full_refund():
    """rt-gremlin repro_dup_later_refund (shipping_fee.py:127): $28.89 for 4 orders on 7585e14."""
    planted = sfx.planted()
    fake = AnyFormShopify(planted, pager=repeat_on_page_two(_full_refund))
    _, _, error, snap = run_sync(fake, rules=True, **ALL_ON)
    assert error is None
    repeated = {"shopify-order-" + n["legacyResourceId"] for n in planted[0:4]}
    assert not repeated & set(_ship_figures(snap))
    assert not repeated & {r["order_id"] for r in snap["shipping_fee"]}
    assert snap["coverage"]["shipping_fee"]["left_out"][CONFLICT] == 4


def test_failed_payments_takes_no_figure_from_an_order_read_authorized_then_paid():
    """rt-gremlin repro_pay_later_paid (payments.py:142/:184, FP-T2): an OBSERVED $90 on 7585e14."""
    ns = [order(i, status="PAID", created=NOW - timedelta(days=1, hours=i)) for i in range(1, 9)]
    ns[0] = order(1, status="AUTHORIZED", created=NOW - timedelta(days=3),
                  lines=[{"sku": "UNIQ-1", "quantity": 1, "originalUnitPriceSet": money("90.00")}])
    fake = AnyFormShopify(ns, pager=repeat_on_page_two(lambda n: dict(n, displayFinancialStatus="PAID"), 0, 1))
    _, _, error, snap = run_sync(fake, rules=True, **ALL_ON)
    assert error is None
    assert "shopify-order-5001" not in {e for e, _, _ in _pay_figures(snap)}
    assert "shopify-order-5001" not in {r["order_id"] for r in snap["payments"]}
    assert snap["coverage"]["payments"]["left_out"][CONFLICT] == 1


def test_identical_repeats_change_no_figure_and_are_counted_as_before():
    planted = sfx.planted()
    clean = run_sync(AnyFormShopify(planted), rules=True, **ALL_ON)[3]
    dup = run_sync(AnyFormShopify(planted, pager=repeat_on_page_two(lambda n: n)), rules=True, **ALL_ON)[3]
    assert _ship_figures(dup) == _ship_figures(clean) and _pay_figures(dup) == _pay_figures(clean)
    assert dup["shipping_fee"] == clean["shipping_fee"] and dup["payments"] == clean["payments"]
    assert dup["coverage"]["shipping_fee"]["left_out"].get("duplicate_in_read") == 4
    assert CONFLICT not in json.dumps(dup)


def test_a_conflicted_paid_copy_still_completes_or_lowers_an_attempt_of_the_same_items():
    """Under-claim only: the conflicted order X (PAID on one page, PARTIALLY_REFUNDED on the other: money moved either
    way) is not dropped from the paid-order matching, so the earlier AUTHORIZED attempt of the same items never
    becomes an OBSERVED figure because X left the read."""
    lines = [{"sku": "MATCH-1", "quantity": 1, "originalUnitPriceSet": money("80.00")}]
    ns = [order(1, status="PAID", created=NOW - timedelta(days=2), lines=lines)]
    ns += [order(i, status="PAID", created=NOW - timedelta(hours=i)) for i in range(2, 9)]
    ns[1] = order(2, status="AUTHORIZED", created=NOW - timedelta(days=3), lines=lines)
    pager = repeat_on_page_two(lambda n: dict(n, displayFinancialStatus="PARTIALLY_REFUNDED"), 0, 1)
    snap = run_sync(AnyFormShopify(ns, pager=pager), rules=True, **ALL_ON)[3]
    assert snap["coverage"]["payments"]["left_out"][CONFLICT] == 1
    assert ("shopify-order-5002", "open") not in {(e, c) for e, c, _ in _pay_figures(snap)}


# ---- randomised: across many reads, a conflicted read never claims more than ANY way of resolving it -------------

def _resolutions(store: list, repeats: dict) -> list:
    """Every clean store in which each repeated order is one of its copies (the truth is one of them)."""
    ids = sorted(repeats)
    out = []
    for pick in itertools.product((0, 1), repeat=len(ids)):
        s = [json.loads(json.dumps(n)) for n in store]
        for oid, p in zip(ids, pick):
            if p:
                k = next(i for i, n in enumerate(s) if n["legacyResourceId"] == oid)
                s[k] = repeats[oid]
        out.append(s)
    return out


def _random_pager(repeats: dict):
    def pager(fake, nodes, v, idx):
        start = int(v["after"].split(":")[1]) if v["after"] else 0
        page = nodes[start:start + 4]
        if start == 4:
            page = [{**n, **{k: val for k, val in repeats[n["legacyResourceId"]].items() if k in n}}
                    for n in nodes[:4] if n["legacyResourceId"] in repeats] + page
        return page[:v["first"]], start + 4 < len(nodes), f"c:{start + 4}"
    return pager


def test_random_ship_fee_reads_never_claim_more_than_any_resolution():
    rng = random.Random(20261211)
    planted = sfx.planted()
    mutations = [_full_refund, lambda n: dict(n, displayFinancialStatus="PARTIALLY_REFUNDED"),
                 lambda n: dict(n, cancelledAt="2026-10-24T11:00:00Z"), lambda n: n]
    for case in range(12):
        repeats = {}
        for k in rng.sample(range(4), rng.randint(1, 3)):
            n = json.loads(json.dumps(planted[k]))
            repeats[n["legacyResourceId"]] = rng.choice(mutations)(n)
        snap = run_sync(AnyFormShopify(planted, pager=_random_pager(repeats)), rules=True, **ALL_ON)[3]
        got = _ship_figures(snap)
        conflicted = {"shopify-order-" + oid for oid, r in repeats.items()
                      if r != next(n for n in planted if n["legacyResourceId"] == oid)}
        assert not conflicted & set(got), case
        for res in _resolutions(planted, repeats):
            want = _ship_figures(run_sync(AnyFormShopify(res), rules=True, **ALL_ON)[3])
            for oid, amount in got.items():
                assert amount <= want.get(oid, Decimal("0")), (case, oid)


def _rank(cls: str) -> int:
    return {"open": 2, "lowered": 1}.get(cls, 0)


def test_random_payment_reads_never_claim_more_than_any_resolution():
    rng = random.Random(1211)
    states = ["AUTHORIZED", "AUTHORIZED", "PENDING", "PAID", "PARTIALLY_REFUNDED", "EXPIRED", "VOIDED", "REFUNDED"]
    for case in range(40):
        size = rng.randint(5, 8)
        store = []
        for i in range(1, size + 1):
            sku = rng.choice(["A", "B"])
            store.append(order(i, status=rng.choice(states), created=NOW - timedelta(hours=rng.randint(26, 200)),
                               lines=[{"sku": sku, "quantity": 1, "originalUnitPriceSet": money("40.00")}]))
        repeats = {}
        for k in rng.sample(range(4), rng.randint(1, 2)):
            n = json.loads(json.dumps(store[k]))
            n["displayFinancialStatus"] = rng.choice(states)
            repeats[n["legacyResourceId"]] = n
        snap = run_sync(AnyFormShopify(store, pager=_random_pager(repeats)), **ALL_ON)[3]
        got = _pay_figures(snap)
        conflicted = {"shopify-order-" + oid for oid, r in repeats.items()
                      if r != next(n for n in store if n["legacyResourceId"] == oid)}
        assert not conflicted & {e for e, _, _ in got}, case
        observed = sum((a for _, c, a in got if c == "open"), Decimal("0"))
        for res in _resolutions(store, repeats):
            want = _pay_figures(run_sync(AnyFormShopify(res), **ALL_ON)[3])
            assert observed <= sum((a for _, c, a in want if c == "open"), Decimal("0")), case


# ---- the cross-order checks (baselines over many orders) fail closed on a conflict --------------------------------

def test_refund_coupon_and_revenue_checks_are_not_covered_when_a_copy_conflicts():
    """Their figures compare an order with the rest of the store (rates, baselines, day totals): leaving a conflicted
    order out can RAISE another figure, and keeping either copy can be wrong, so no figure: NOT COVERED, with the
    coded reason, and no records."""
    ns = [order(i, codes=[code_app("SAVE10", pct=10.0)], created=NOW - timedelta(hours=i)) for i in range(1, 9)]
    fake = AnyFormShopify(ns, pager=repeat_on_page_two(_full_refund_plain, 0, 1))
    _, _, error, snap = run_sync(fake, refund_checks_enabled=True, coupon_checks_enabled=True,
                                 revenue_anomaly_checks_enabled=True)
    assert error is None
    agents = snap["coverage"]["agents"]
    for agent_id, part, records in (("refund-anomalies-v1", "refunds", "refunds"),
                                    ("coupon-leaks-v1", "coupon_uses", "coupon_uses"),
                                    ("revenue-anomalies-v1", "revenue", "revenue_orders")):
        assert agents[agent_id]["covered"] is False, agent_id
        assert CONFLICT in agents[agent_id]["why"], agent_id
        assert snap["coverage"][part]["left_out"][CONFLICT] == 1, agent_id
        assert snap[records] == [], agent_id


def _full_refund_plain(n: dict) -> dict:
    n["displayFinancialStatus"] = "REFUNDED"
    n["totalRefundedSet"] = money("100.00")
    return n


def test_cross_order_checks_are_unchanged_by_identical_repeats():
    ns = [order(i, codes=[code_app("SAVE10", pct=10.0)], created=NOW - timedelta(hours=i)) for i in range(1, 9)]
    sw = dict(refund_checks_enabled=True, coupon_checks_enabled=True, revenue_anomaly_checks_enabled=True)
    clean = run_sync(AnyFormShopify(ns), **sw)[3]
    dup = run_sync(AnyFormShopify(ns, pager=repeat_on_page_two(lambda n: n, 0, 2)), **sw)[3]
    for agent_id in ("refund-anomalies-v1", "coupon-leaks-v1", "revenue-anomalies-v1"):
        assert dup["coverage"]["agents"][agent_id] == clean["coverage"]["agents"][agent_id]
    for key in ("refunds", "coupon_uses", "revenue_orders"):
        assert dup[key] == clean[key]


# ---- every RR check consumes only the view -------------------------------------------------------------------

RR_TRANSLATORS = ("translate_shipping_fee", "translate_payments", "translate_refunds", "translate_coupon_uses",
                  "translate_revenue")


def test_every_rr_check_receives_only_the_de_duplicated_view(monkeypatch):
    """Fails if any RR check is handed the raw pages: each translator is wrapped and must see each order id once and
    never a conflicted one."""
    seen: dict = {}
    for name in RR_TRANSLATORS:
        real = getattr(service_mod, name)

        def spy(nodes, *a, _real=real, _name=name, **kw):
            seen[_name] = [n.legacyResourceId for n in nodes]
            return _real(nodes, *a, **kw)
        monkeypatch.setattr(service_mod, name, spy)
    planted = sfx.planted()
    pager = repeat_on_page_two(lambda n: _full_refund(n) if n["legacyResourceId"] == planted[0]["legacyResourceId"]
                               else n)
    run_sync(AnyFormShopify(planted, pager=pager), rules=True, refund_checks_enabled=True,
             coupon_checks_enabled=True, revenue_anomaly_checks_enabled=True, **ALL_ON)
    assert set(seen) == set(RR_TRANSLATORS)
    for name, ids in seen.items():
        assert len(ids) == len(set(ids)), name
        assert planted[0]["legacyResourceId"] not in ids, name


def test_the_service_never_hands_the_raw_read_to_an_rr_translator():
    """Static twin of the test above: no call ``translate_*(read.orders ...)`` in service.py but main's translate."""
    tree = ast.parse(SERVICE_SRC.read_text())
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in RR_TRANSLATORS:
            for arg in node.args:
                if ast.unparse(arg).startswith("read."):
                    bad.append(node.func.id)
    assert bad == []


# ---- main is untouched (C4) -------------------------------------------------------------------------------------

def test_with_every_switch_off_identical_repeats_give_mains_own_output():
    """Until round 2 the view was not even built with every switch off, so a refunded order kept a figure (L8). Now the
    view decides; for copies that agree the orders and the counts are what main's translate gives the raw read."""
    planted = sfx.planted()
    fake = AnyFormShopify(planted, pager=repeat_on_page_two(lambda n: n))
    _, _, error, snap = run_sync(fake)
    raw = [_node({k: v for k, v in n.items() if k in m.OrderNode.model_fields}) for n in planted]
    orders, counts = service_mod.translate(raw[:4] + raw[:4] + raw[4:])
    assert error is None and counts["orders_excluded"]["duplicate_in_read"] == 4
    assert snap["orders"] == [o.model_dump(mode="json") for o in orders]
    assert snap["coverage"]["counts"] == counts


# ---- the contract (docs/rr/contracts/order-identity.md) names what the code does ----------------------------------

CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "rr" / "contracts" / "order-identity.md"
AGENTS_BY_HANDLING = {"no record, no figure": ("shipping-fee-leaks-v1", "failed-payments-v1"),
                      "NOT COVERED": ("refund-anomalies-v1", "coupon-leaks-v1", "revenue-anomalies-v1")}


def _contract_table(text: str) -> dict:
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].split(" ")[0].endswith("-v1"):
            rows[cells[0].split(" ")[0]] = cells[2]
    return rows


def check_identity_contract(text: str) -> None:
    rows = _contract_table(text)
    assert set(rows) == {a for agents in AGENTS_BY_HANDLING.values() for a in agents}
    for handling, agents in AGENTS_BY_HANDLING.items():
        for a in agents:
            assert rows[a].startswith("no record, no figure" if handling.startswith("no") else "check NOT COVERED"), a
    assert f"left_out.{ov.CONFLICT_REASON}" in text and f"left_out.{ov.DUPLICATE_REASON}" in text
    assert "(order_copies_conflict)" in text and "(order_copies_conflict)" in service_mod.ORDER_COPIES_CONFLICT_WHY


def test_the_identity_contract_matches_the_code():
    check_identity_contract(CONTRACT.read_text())


@pytest.mark.parametrize("swap", [("| check NOT COVERED for the read, no records |", "| no record, no figure |"),
                                  ("| no record, no figure; counted |", "| check NOT COVERED for the read |"),
                                  ("left_out.order_copies_conflict", "left_out.copies")])
def test_the_identity_contract_check_fails_on_a_wrong_copy(swap):
    text = CONTRACT.read_text()
    assert swap[0] in text
    with pytest.raises(AssertionError):
        check_identity_contract(text.replace(swap[0], swap[1]))


def test_the_client_report_discloses_conflicted_orders_for_both_money_checks():
    """C6: the report renders what the snapshot now says (payments: a NOT COVERED line; shipping fee: left out)."""
    import rr_report
    pay = rr_report._payment_lines({"orders_checked": 3, "by_status": {"authorized": 3},
                                    "left_out": {CONFLICT: 2}, "matched_to_paid": {}})
    assert any(line.startswith("- NOT COVERED: 2 orders came back more than once") for line in pay)
    assert not any("came back more than once" in line for line in rr_report._payment_lines(
        {"orders_checked": 3, "by_status": {"authorized": 3}, "left_out": {}, "matched_to_paid": {}}))


# ---- mutation follow-ups (remote run 48946734330: survivors on changed lines) -----------------------------------

def test_the_view_keeps_the_first_copy_object_and_is_immutable():
    first, again = _node(order(1)), _node(order(1))
    view = ov.build([first, _node(order(2)), again])
    assert view.orders[0] is first and view.duplicates == 1
    with pytest.raises(Exception):
        view.orders = ()                                   # frozen: a check cannot rewrite the view it was handed


def test_the_view_refuses_a_model_without_a_string_order_id():
    from pydantic import BaseModel

    class NoId(BaseModel):
        name: str = "x"

    class IntId(BaseModel):
        legacyResourceId: int = 5001

    for bad in (NoId(), IntId()):
        with pytest.raises(TypeError):
            ov.build([_node(order(1)), bad])


def test_cancelled_paid_copies_of_a_conflicted_order_are_disclosed_as_conflicted_not_as_cancelled_still_paid():
    """A conflicted order's copies may lower figures, but its count is ``order_copies_conflict`` only: the p16
    ``cancelled_still_paid`` disclosure counts the view's own orders, never the conflicted copies."""
    from store_connector.payments import translate_payments
    paid = order(1, status="PAID", cancelled=True)
    other = dict(json.loads(json.dumps(paid)), displayFinancialStatus="PARTIALLY_REFUNDED")
    view = ov.build([_node(paid), _node(order(2, status="AUTHORIZED")), _node(other)])
    _, counts = translate_payments(list(view.orders), conflicted=view.conflicted)
    assert "cancelled_still_paid" not in counts
    mine = order(3, status="PAID", cancelled=True)
    view = ov.build([_node(paid), _node(mine), _node(other)])
    _, counts = translate_payments(list(view.orders), conflicted=view.conflicted)
    assert counts["cancelled_still_paid"] == 1


# ---- round 2: the copy that changed last (L8), and linear time (L26) ----------------------------------------------

class _Dated(m.OrderNode):
    updatedAt: AwareDatetime


def _dated(raw: dict, at: str, **change) -> _Dated:
    return _node({**raw, **change, "updatedAt": at}, _Dated)


EARLY, LATE = "2026-10-20T10:00:00Z", "2026-10-21T10:00:00Z"


@pytest.mark.parametrize("late_first", [True, False])
def test_of_copies_that_differ_the_one_that_changed_last_is_the_order(late_first):
    old, new = _dated(order(1), EARLY), _dated(order(1), LATE, displayFinancialStatus="REFUNDED")
    view = ov.build([new, old, new] if late_first else [old, new, old])
    assert [n.displayFinancialStatus for n in view.orders] == ["REFUNDED"]
    assert view.duplicates == 2 and view.conflicted == ()


@pytest.mark.parametrize("copies", [
    lambda a: [_dated(a, LATE), _dated(a, LATE, test=True)],
    lambda a: [_dated(a, EARLY), _dated(a, LATE), _dated(a, LATE, test=True)],
    lambda a: [_dated(a, LATE), _node({**a, "test": True})]], ids=["same time", "two latest", "one without a time"])
def test_copies_that_do_not_say_which_is_later_are_left_out(copies):
    view = ov.build(copies(order(1)))
    assert view.orders == () and view.conflicted_ids == ("5001",)


def test_a_later_time_alone_is_no_difference():
    view = ov.build([_dated(order(1), EARLY), _dated(order(1), LATE)])
    assert view.conflicted == () and view.duplicates == 1 and len(view.orders) == 1


def test_three_copies_two_forms_and_a_hidden_difference_is_still_a_conflict():
    """The middle copy agrees with both others, which differ from each other."""
    a = order(1)
    c1, c2 = (_node(dict(a, customer={"id": f"gid://shopify/Customer/55501010{i}"}), m.OrderNodeWithCustomer)
              for i in (1, 2))
    assert ov.build([c1, _node(a), c2]).conflicted_ids == ("5001",)


def test_many_copies_of_one_order_are_compared_once_each(monkeypatch):
    calls = []
    real = ov._fields
    monkeypatch.setattr(ov, "_fields", lambda n: calls.append(1) or real(n))
    assert ov.build([_node(order(1))] * 500).duplicates == 499
    assert len(calls) == 500


def test_the_stacked_discount_check_never_sees_an_order_whose_copies_differ():
    ns = [order(i, codes=[code_app("SAVE10", pct=10.0), code_app("VIP20", pct=20.0)],
                created=NOW - timedelta(hours=i)) for i in range(1, 9)]
    for switches in ({}, dict(payment_checks_enabled=True)):
        snap = run_sync(AnyFormShopify(ns, pager=repeat_on_page_two(_full_refund_plain, 0, 1)), **switches)[3]
        assert "shopify-order-5001" not in {o["order_id"] for o in snap["orders"]}
        counts = snap["coverage"]["counts"]
        assert counts["orders_excluded"] == {CONFLICT: 1} and counts["orders_read"] == 9
