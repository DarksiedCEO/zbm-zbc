"""The audit's own order fields (red team round 2: L7, L8, L14): each may be refused by Shopify without the others, and
what is missing has a safe answer. Fake data only."""

from __future__ import annotations

import itertools
from datetime import timedelta

import pytest

from _order_read_fakes import AnyFormShopify, err, run_sync
from _store_fakes import NOW, code_app, money, order
from agents import discount_misuse
from store_connector import orders_query as oq
from zbm_schema import Order

FIELD = {"line_variant": "variant {", "line_gift_card": "isGiftCard", "order_changed": "updatedAt",
         "order_gateways": "paymentGatewayNames",
         "customer_id": "customer {"}


def refusing(*groups, code=None):
    def hook(fake, body, query, idx):
        return err(fake, code, "Field is not there") if any(FIELD[g] in query for g in groups) else None
    return hook


def line(sku="MUG", variant="77", gift=False, price="100.00"):
    return {"sku": sku, "quantity": 1, "originalUnitPriceSet": money(price), "isGiftCard": gift,
            "variant": {"legacyResourceId": variant} if variant else None}


def ago(days):
    return NOW - timedelta(days=days)


@pytest.mark.parametrize("code", [None, "ACCESS_DENIED", "undefinedField"])
@pytest.mark.parametrize("gone", [c for n in range(6) for c in itertools.combinations(sorted(FIELD), n)],
                         ids=lambda c: "+".join(c) or "none")
def test_only_the_refused_fields_are_given_up(gone, code):
    fake = AnyFormShopify([order(n) for n in range(1, 14)], hook=refusing(*gone, code=code))
    _, result, error, snap = run_sync(fake, payment_checks_enabled=True, payment_customer_matching_enabled=True)
    assert error is None and result["orders_read"] == 13
    last = fake.orders_bodies[-1]["query"]
    assert {g for g in FIELD if FIELD[g] in last} == set(FIELD) - set(gone)
    assert snap["coverage"].get("order_fields_refused", []) == sorted(set(gone) - {"customer_id"})
    why = snap["coverage"]["payments"].get("customer_matching_not_covered")
    assert why == (None if "customer_id" not in gone else
                   "customer_field_access_denied" if code == "ACCESS_DENIED" else "customer_field_refused")
    assert len(fake.orders_bodies) <= 32 + 1                # every form once at most, then the second page


def test_an_error_after_one_search_fails_the_read_and_costs_no_other_field():
    def hook(fake, body, query, idx):
        if FIELD["order_changed"] in query or len(fake.orders_bodies) == 7:
            return err(fake, None)
        return None
    _, _, error, _ = run_sync(AnyFormShopify([order(n) for n in range(1, 60)], hook=hook), payment_checks_enabled=True)
    assert error == "STORE_RESPONSE_INVALID"


def test_a_field_refused_in_the_middle_of_a_read_is_given_up_from_there_on():
    def hook(fake, body, query, idx):
        return err(fake, "ACCESS_DENIED") if idx and FIELD["line_variant"] in query else None
    fake = AnyFormShopify([order(n) for n in range(1, 26)], hook=hook)
    _, result, error, snap = run_sync(fake, payment_checks_enabled=True)
    assert error is None and result["orders_read"] == 25
    assert snap["coverage"]["order_fields_refused"] == ["line_variant"]


def test_the_forms_are_the_audits_only_with_the_payment_or_the_catalog_checks():
    for name, on in (("disabled", False), ("refund_checks_enabled", False), ("payment_checks_enabled", True)):
        switches = {name: on or name.startswith("refund")}
        fake = AnyFormShopify([order(1)])
        run_sync(fake, **switches)
        assert all((FIELD[g] in fake.orders_bodies[0]["query"]) is on for g in oq.AUDIT_GROUPS), switches


# ---- L7: the same item is the same variant ------------------------------------------------------------------------

def payments_of(*orders, hook=None):
    fake = AnyFormShopify(sorted(orders, key=lambda o: o["createdAt"], reverse=True), hook=hook)
    _, _, error, snap = run_sync(fake, payment_checks_enabled=True)
    assert error is None
    return {p["order_id"]: p for p in snap["payments"]}


@pytest.mark.parametrize(("unpaid", "paid", "same"), [
    (line(), line(), True),
    (line(sku="OLD"), line(sku="NEW"), True),                       # renamed SKU, same variant
    (line(variant="77"), line(variant="78"), False),                # one SKU for two items
    (line(sku="", variant="77"), line(sku="", variant="78"), False),
    (line(variant=None), line(variant=None), False),                # deleted or typed-in items: nothing known
    (line(variant=None), line(), False),
])
def test_an_unpaid_order_is_settled_only_by_the_same_variant(unpaid, paid, same):
    got = payments_of(order(1, lines=[unpaid], status="PENDING", created=ago(20)),
                      order(2, lines=[paid], created=ago(18)))["shopify-order-5001"]
    assert (got["intent_role"] == "completed_by_paid") is same
    assert (got["same_items_paid_at"] is not None) is same
    assert (got["shared_item_paid_at"] is not None) is same


def test_one_line_without_a_variant_keeps_the_whole_order_unmatched():
    both = [line(), line(sku="", variant=None)]
    got = payments_of(order(1, lines=both, status="PENDING", created=ago(20)), order(2, lines=both, created=ago(18)))
    assert got["shopify-order-5001"]["items_key"] is None
    assert got["shopify-order-5001"]["same_items_paid_at"] is None


def test_without_the_variant_field_no_order_is_matched():
    got = payments_of(order(1, lines=[line()], status="PENDING", created=ago(20)),
                      order(2, lines=[line()], created=ago(18)), hook=refusing("line_variant"))
    assert got["shopify-order-5001"]["same_items_paid_at"] is None


# ---- L14: a gift card beside codes --------------------------------------------------------------------------------

TWO = [code_app("SAVE10", pct=10.0), code_app("VIP20", pct=20.0)]


def stacked_of(o, hook=None, **switches):
    fake = AnyFormShopify([o], hook=hook)
    _, _, error, snap = run_sync(fake, **(switches or {"payment_checks_enabled": True}))
    assert error is None
    return snap


@pytest.mark.parametrize(("codes", "gift", "word"), [
    (TWO, True, "gift_card_line"), (TWO, False, None), (TWO[:1], True, None), ([], True, None)])
def test_codes_beside_a_gift_card_are_left_out_and_counted(codes, gift, word):
    snap = stacked_of(order(1, codes=codes, lines=[line(), line(sku="GC", variant="9", gift=gift)]))
    assert snap["accounts"]["discount-misuse-v1"][0]["left_out"] == ([{"word": word, "n": 1}] if word else [])
    assert len(snap["orders"]) == (0 if word else 1)


def test_codes_whose_lines_may_be_gift_cards_are_left_out_too():
    snap = stacked_of(order(1, codes=TWO, lines=[line()]), hook=refusing("line_gift_card"))
    assert snap["coverage"]["counts"]["orders_excluded"] == {"gift_card_flag_not_read": 1}
    assert snap["accounts"]["discount-misuse-v1"][0]["left_out"] == [{"word": "record_unreadable", "n": 1}]


def test_with_both_switches_off_the_gift_card_rule_is_not_there():
    assert len(stacked_of(order(1, codes=TWO, lines=[line(gift=True)]), refund_checks_enabled=False)["orders"]) == 1


# ---- L8: copies ---------------------------------------------------------------------------------------------------

def twice(first, second):
    def pager(fake, nodes, v, idx):
        return ([first], True, "c:1") if v["after"] is None else ([second], False, "c:2")
    return pager


def test_the_copy_that_changed_last_is_the_order_whatever_page_it_came_on():
    paid = order(1, codes=TWO, lines=[line()])
    gone = {**paid, "displayFinancialStatus": "REFUNDED", "totalRefundedSet": money("70.00"),
            "updatedAt": NOW.isoformat().replace("+00:00", "Z")}
    for pair in ((paid, gone), (gone, paid)):
        shown = [{"updatedAt": n["createdAt"], **n} for n in pair]
        _, _, error, snap = run_sync(AnyFormShopify([paid], pager=twice(*shown)), payment_checks_enabled=True)
        assert error is None and snap["orders"] == []
        assert snap["coverage"]["counts"]["orders_excluded"]["financial_status_refunded"] == 1


def test_a_copy_read_without_a_line_field_is_no_disagreement():
    paid = order(1, lines=[line()])
    def hook(fake, body, query, idx):
        return err(fake, None) if body["variables"]["after"] and FIELD["line_variant"] in query else None
    def pager(fake, nodes, v, idx):
        n = nodes[0]
        return ([n], v["after"] is None, "c:1" if v["after"] is None else "c:2")
    _, _, error, snap = run_sync(AnyFormShopify([paid], hook=hook, pager=pager), payment_checks_enabled=True)
    assert error is None
    assert snap["coverage"]["counts"]["orders_excluded"] == {"duplicate_in_read": 1}


# ---- L19: paid with a gift card or store credit --------------------------------------------------------------------

@pytest.mark.parametrize(("names", "status"), [
    (["shopify_payments"], "paid"), ([], "paid"), (["Gift Shop"], "paid"),
    (["gift_card"], "paid_with_stored_value"), (["shopify_payments", "gift_card"], "paid_with_stored_value"),
    (["Gift Card"], "paid_with_stored_value"), (["shopify_store_credit"], "paid_with_stored_value"),
    (["Store-Credit"], "paid_with_stored_value")])
def test_an_order_paid_with_stored_value_says_so_and_gets_no_figure(names, status):
    snap = stacked_of(order(1, codes=TWO, lines=[line()], extra={"paymentGatewayNames": names}))
    (o,) = snap["orders"]
    assert o["status"] == status
    (finding,) = discount_misuse.detect([Order.model_validate(o)], client_id="acme")
    assert (finding.recoverable_value is None) is (status != "paid")


def test_a_state_that_never_has_a_figure_keeps_its_own_word():
    snap = stacked_of(order(1, codes=TWO, lines=[line()], status="PARTIALLY_PAID",
                            extra={"paymentGatewayNames": ["gift_card"]}))
    assert snap["orders"][0]["status"] == "partially_paid"


# ---- L11: the shop's time zone -------------------------------------------------------------------------------------

@pytest.mark.parametrize(("shop", "registered", "said"), [
    ("America/Los_Angeles", None, "America/Los_Angeles"),
    ("America/Los_Angeles", "Europe/Paris", "America/Los_Angeles"),
    (None, "Europe/Paris", "Europe/Paris"), ("Mars/Base", "Europe/Paris", "Europe/Paris"), ("Mars/Base", None, None),
    (None, None, None)])
def test_the_note_names_the_shops_time_zone_or_the_registered_one_or_none(tmp_path, shop, registered, said):
    fake = AnyFormShopify([order(1)])
    fake.zone = shop
    _, _, error, snap = run_sync(fake, tmp=str(tmp_path), entry={"store_timezone": registered} if registered else {},
                                 payment_checks_enabled=True)
    assert error is None and snap["coverage"].get("store_timezone") == said


def test_a_refused_time_zone_costs_nothing_but_the_zone():
    fake = AnyFormShopify([order(1)], script=[lambda r: err(fake, "ACCESS_DENIED")])
    fake.zone = "America/Los_Angeles"
    _, result, error, snap = run_sync(fake, payment_checks_enabled=True)
    assert error is None and result["orders_read"] == 1 and "store_timezone" not in snap["coverage"]


def test_without_the_audit_the_zone_is_not_asked():
    fake = AnyFormShopify([order(1)])
    fake.zone = "America/Los_Angeles"
    _, _, _, snap = run_sync(fake)
    assert "store_timezone" not in snap["coverage"] and "ianaTimezone" not in fake.graphql_bodies[0]["query"]
