"""A store with more findings than one scan request or one page can hold still gets its report, with the totals of the
whole store (store_connector/hand_over.py). The second count is _audit_world.py's, which imports nothing from src."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from decimal import Decimal

import pytest

import request_limits
import rr_report
import rr_report_html
from _audit_world import STACKED, UNPAID_T, Made, Page, World, expected_stacked, expected_unpaid, nodes
from _report_html_fx import AT, make_scan
from _store_fakes import audit_nodes
from agents import discount_misuse, failed_payments
from store_connector import hand_over, service
from store_connector.accounts import stacked, unpaid
from store_connector.config import HARD_MAX_ORDERS
from store_connector.order_view import build
from store_connector.payments import translate_payments
from store_connector.translate import translate
from test_page_tells_the_truth import check
from zbm_schema import account as A

NONE = {"products": [], "collections": [], "menus": []}


def world(n: int) -> World:
    """Of ten orders four are unpaid and three have two codes. Of fifty, one unpaid order has a later paid one of the
    same item, and two are one purchase."""
    states = ("AUTHORIZED", "PENDING", "EXPIRED", "PARTIALLY_PAID")
    out = []
    for i in range(1, n + 1):
        age, k = round(59 * i / n, 4), i % 10
        thing = {0: f"late-{i // 50}", 9: f"late-{i // 50 + 1}", 1: f"pair-{i // 50}", 2: f"pair-{i // 50}"}.get(
            i % 50, "")
        out.append(Made(i, age, states[k] if k < 4 else "PAID", codes=2 if 4 <= k < 7 else k % 2, item=thing))
    return World(tuple(out))


def total(scan: dict, w: World) -> None:
    """The page's numbers and dollars are those of the whole store, and it says that its lists are cut."""
    page = Page(rr_report_html.render_html(scan))
    codes, never = expected_stacked(w), expected_unpaid(w)
    check(page, STACKED, codes, "order")
    check(page, UNPAID_T, never, "order")
    money = f"est. ${Decimal(10) * codes.found:,.2f}"                  # 10 % beside 20 % of $100.00
    assert f"{money} on {codes.found:,} orders" in page.text, page.text[:3000]
    assert f"{never.found:,} unpaid orders, the first" in page.text
    for title in (STACKED, UNPAID_T):
        assert "report lists" in page.checks[title], page.checks[title]
    assert f"Unpaid orders with a later paid order ({len(never.named):,})" in page.text
    listed = {f["entity_id"] for f in scan["findings"]}
    assert not listed & {f"shopify-order-{5000 + n}" for n in never.named}
    (codes_said,) = [a for a in rr_report.build_report(scan)["agents"] if a["agent_id"] == "discount-misuse-v1"]
    assert codes_said["estimated_usd_in_window"] == f"{10 * codes.found}.00"


def test_ten_thousand_orders_with_four_thousand_unpaid_and_three_thousand_stacked_end_in_a_report(tmp_path,
                                                                                                  monkeypatch):
    w = world(10_000)
    assert sum(o.state != "PAID" for o in w.orders) == 4_000 and sum(o.codes == 2 for o in w.orders) == 3_000
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=NONE, max_orders=10_000)
    total(scan, w)
    assert len(scan["findings"]) == 1_000 and len(json.dumps(scan)) < 7 * 1024 * 1024
    assert Counter(f["agent_id"] for f in scan["findings"]) == {"discount-misuse-v1": 500, "failed-payments-v1": 500}


def test_a_read_just_over_a_thousand_orders(tmp_path, monkeypatch):
    monkeypatch.setattr(hand_over, "MAX_LISTED", 40)
    w = world(1_001)
    total(make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=NONE, max_orders=10_000), w)


def test_records_that_do_not_fit_the_size_limit_make_the_lists_shorter_and_not_the_totals(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_SNAPSHOT_BYTES", 60_000)
    w = world(400)
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=nodes(w, AT), catalog=NONE)
    assert 0 < len(scan["findings"]) < 130
    total(scan, w)


# --- the two hand-overs on their own ---------------------------------------------------------------------------------

def read(w: World) -> tuple:
    raw = nodes(w, AT)
    view = build([n for i in range(0, len(raw), 50) for n in audit_nodes(raw[i:i + 50])])
    orders, counts = translate(list(view.orders), gift_cards=True)
    payments, _ = translate_payments(list(view.orders))
    return (orders, stacked(view, counts["orders_excluded"], None)[0], payments, unpaid(view, payments, None)[0])


@pytest.mark.parametrize("most", [1, 7, 60, 10_000])
def test_the_totals_do_not_depend_on_how_much_is_listed(most):
    w = replace(world(500), orders=(*world(500).orders, Made(900, 3.01, codes=2, item="x"), Made(901, 3.02, "REFUNDED"),
                                    Made(902, 4, "PENDING", test=True), Made(903, 9, "PENDING", cancelled=True)))
    orders, codes, payments, never = read(w)

    def closed(most):
        some, a = hand_over.stacked(orders, codes, most=most, client_id="acme")
        first = discount_misuse.close_account(a, some, discount_misuse.detect(some, client_id="acme", audited=True))
        part, b, names = hand_over.unpaid(payments, never, most=most, as_of=AT)
        said = failed_payments.detect(part, client_id="acme", as_of=AT)
        b = failed_payments.close_account(b, part, said, as_of=AT)
        return first, b, said, sorted([*names, *b.paid_later])
    (a, b, some, named), (all_a, all_b, every, all_named) = closed(most), closed(10_000)
    assert named == all_named and named
    for got, whole in ((a, all_a), (b, all_b)):
        assert (got.read, got.looked_at, got.found, got.left_out, got.rules) == (
            whole.read, whole.looked_at, whole.found, whole.left_out, whole.rules)
        assert got.listed == min(most, whole.listed)
    words = {f.finding_id: (f.cause_description, f.methodology_id) for f in every}
    assert all(words[f.finding_id] == (f.cause_description, f.methodology_id) for f in some)


def test_the_largest_amounts_are_listed_and_the_rest_is_added_up_to_the_cent():
    orders, codes, _, _ = read(World(tuple(Made(i, i / 10, codes=2) for i in range(1, 41))))
    orders = [o.model_copy(update={"line_items": [o.line_items[0].model_copy(update={"unit_price_usd": Decimal(
        f"{100 + i}.{i:02d}")})], "discounts": [d.model_copy(update={"recorded_usd": Decimal(f"{20 + i / 2:.2f}")})
                                                for d in o.discounts]}) for i, o in enumerate(orders)]
    amounts = {f.entity_id: f.recoverable_value.amount_usd
               for f in discount_misuse.detect(orders, client_id="acme", audited=True)}
    assert len(set(amounts.values())) == 40
    some, a = hand_over.stacked(orders, codes, most=9, client_id="acme")
    top = sorted(amounts.values(), reverse=True)
    assert sorted((amounts[o.order_id] for o in some), reverse=True) == top[:9]
    assert (a.not_listed.found, a.not_listed.with_amount, a.not_listed.estimated_usd) == (31, 31, sum(top[9:]))


def test_two_codes_that_gave_no_more_than_one_are_judged_and_no_finding():
    orders, codes, _, _ = read(World(tuple(Made(i, i, codes=2) for i in range(1, 21))))
    orders = [o.model_copy(update={"discounts": [d.model_copy(update={"recorded_usd": Decimal(r)})
                                                 for d, r in zip(o.discounts, ("0.00", "20.00"), strict=True)]})
              if i < 8 else o for i, o in enumerate(orders)]
    some, a = hand_over.stacked(orders, codes, most=5, client_id="acme")
    closed = discount_misuse.close_account(a, some, discount_misuse.detect(some, client_id="acme", audited=True))
    assert (closed.looked_at, closed.found, closed.listed) == (20, 12, 5)
    assert [(b.word, b.n) for b in closed.kept_back] == [("nothing_beyond_one_code", 8)]


def test_the_page_says_how_many_of_all_orders_have_an_amount(tmp_path, monkeypatch):
    monkeypatch.setattr(hand_over, "MAX_LISTED", 5)
    monkeypatch.setattr(hand_over, "MAX_RECORDS", 10)
    raw = nodes(World(tuple(Made(i, i, codes=2) for i in range(1, 21))), AT)
    for n in raw[:3]:
        n["paymentGatewayNames"] = ["gift_card"]
    text = Page(rr_report_html.render_html(make_scan(tmp_path, monkeypatch.setattr, orders=raw, catalog=NONE))).text
    assert "est. $170.00 on 17 of 20 orders; 3 have no amount" in text


def test_an_approval_that_can_still_be_captured_is_never_the_one_that_is_cut():
    """It lapses; an old unpaid order does not. And one that "may be the same cart" keeps the one it names."""
    late = [Made(i, 10 + i / 10, "PENDING") for i in range(1, 60)]
    soon = [Made(100 + i, 4 + i / 10, "AUTHORIZED") for i in range(5)]
    _, _, payments, never = read(World((*late, *soon)))
    some, _, _ = hand_over.unpaid(payments, never, most=6, as_of=AT)
    assert {p.order_id for p in some} == {*(f"shopify-order-{5100 + i}" for i in range(5)), "shopify-order-5001"}


def test_a_purchase_is_handed_over_whole_or_not_at_all():
    _, _, payments, never = read(World(tuple(Made(i, 20 + i / 10, "PENDING", item="mug") for i in range(1, 41))))
    first = failed_payments.first_ones(payments, as_of=AT, most=10, most_records=25)
    assert len(first) == 20
    _, a, _ = hand_over.unpaid(payments, never, most=1, as_of=AT)
    assert a.not_listed.found == 30


@pytest.mark.parametrize("bad", [
    {"not_listed": {"found": 9}}, {"not_listed": {"found": 1, "with_amount": 1}},
    {"not_listed": {"found": 1, "estimated_usd": "3.00"}},
    {"not_listed": {"found": 1, "with_amount": 2, "estimated_usd": "3.00"}},
    {"not_listed": {"found": 1}, "question": "dead_links"}, {"not_listed": {"found": 1, "paid_later": 1}}])
def test_an_account_whose_unlisted_part_does_not_fit_cannot_be_made(bad):
    good = {"question": "stacked_codes", "read": 5, "looked_at": 5}
    assert A.OpenAccount.model_validate({**good, "not_listed": {"found": 2}}).handed_over == 3
    with pytest.raises(ValueError):
        A.OpenAccount.model_validate_json(json.dumps({**good, **bad}))


@pytest.mark.parametrize("change", [
    lambda names: names[1:], lambda names: [*names, "shopify-order-1"], lambda names: [names[0], *names[:-1]],
    lambda names: ["<b>", *names[1:]], lambda names: None, lambda names: [*names, names[0]]])
def test_a_report_whose_named_orders_are_not_all_there_is_refused(change, tmp_path, monkeypatch):
    monkeypatch.setattr(hand_over, "MAX_LISTED", 5)
    monkeypatch.setattr(hand_over, "MAX_RECORDS", 100)
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=nodes(world(400), AT), catalog=NONE)
    names = scan["store_coverage"]["orders_paid_later"]
    assert len(names) > 1 and rr_report_html.render_html(scan)
    scan["store_coverage"]["orders_paid_later"] = change(names)
    with pytest.raises(rr_report.ReportInputError):
        rr_report_html.render_html(scan)


def test_the_largest_catalog_leaves_room_for_the_orders():
    """What the reader cannot make shorter is under the size limit, so no store is too large for its report."""
    from zbm_schema.catalog import StoreCatalog
    whole = request_limits.worst_case_json_bytes(StoreCatalog)
    names = HARD_MAX_ORDERS * (len("shopify-order-") + 20 + 3)
    assert whole + names < service.MAX_SNAPSHOT_BYTES - 1024 * 1024
