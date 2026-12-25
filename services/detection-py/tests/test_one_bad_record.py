"""One record that cannot be read never loses the store (red team GRE-1): it is left out, counted, and told on the
client's page; measure and the paid read have the same rule. Fake data only."""

from __future__ import annotations

import copy
import json

import pytest
from fastapi.testclient import TestClient

import api
from _audit_world import DEAD, EMPTY, FREE, STACKED, UNBUYABLE, UNPAID_T, Page, _product
from _metered_shopify import GOODS, sales
from _report_html_fx import scan_held
from conftest import TEST_SERVICE_TOKEN
from store_connector.reasons import StoreError
from test_every_yes_ends_in_a_report import report
from test_store_measure import desk
from test_typed_link import item

ABSURD = "1000000000000000.00"          # 16 digits before the point
LONG = {"sync_deadline_s": 120.0}


def link(n, target, kind="PRODUCT"):
    return item(n, kind, None, resource=f"gid://shopify/{kind.title()}/{target}")


def store(products, *, links=None, collections=()):
    return {"products": products, "collections": list(collections),
            "menus": [{"handle": "main", "items": links or [link(1, 1)]}]}


def bent(tmp_path, orders, at, how, **more):
    """A store whose orders with the numbers ``at`` come with something nobody expects."""
    d = desk(tmp_path, orders, switches=LONG, **more)
    real = d.shopify.handle

    def handle(request):
        d.shopify.request = request
        return real(request)
    d.shopify.handle = handle

    def once(shop, query, v):
        if not query.startswith("query RrOrders("):
            return None
        shop.before = None
        answer = real(shop.request)
        shop.before = once
        body = json.loads(answer.content)
        for node in (body.get("data") or {}).get("orders", {}).get("nodes", []):
            if node["legacyResourceId"] in at:
                how(node)
        return shop.json(body)
    d.shopify.before = once
    d.restart()                         # so that the service asks through ``handle``
    return d


def page_of(d, monkeypatch) -> tuple[Page, str]:
    monkeypatch.setattr(api, "STORE", d.service)
    http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    d.read()
    r = report(http, scan_held(http, "acme"))
    assert r.status_code == 200, r.text
    return Page(r.content), r.headers["x-report-complete"]


def price(value):
    return lambda p: p["variants"]["nodes"][0].update(price=value)


@pytest.mark.parametrize("how", [
    price(ABSURD), price("-1.00"), price("1.005"), price(25), price("NaN"), lambda p: p.update(status="PUBLISHED"),
    lambda p: p.update(variants=None), lambda p: p.update(handle="x" * 2000),
    lambda p: p["variants"]["nodes"].append(copy.deepcopy(p["variants"]["nodes"][0]))])
def test_a_product_that_cannot_be_read_is_left_out_and_told(tmp_path, monkeypatch, how):
    goods = [_product(n) for n in range(1, 31)]
    how(goods[1])
    d = desk(tmp_path, sales(20), switches=LONG, catalog=store(goods, links=[link(1, 1), link(2, 2)]))
    assert d.service.measure("acme")["readable"] == "yes"
    page, word = page_of(d, monkeypatch)
    catalog = d.snapshot()["catalog"]
    assert len(catalog["products"]) == 29 and catalog["products_refused"] == ["shopify-product-2"]
    assert catalog["products_complete"] is True
    for title in (UNBUYABLE, FREE):
        assert "29 of 30 products" in page.checks[title], page.checks[title]
        assert "Products with a record we could not read: 1." in page.checks[title]
    assert "Links whose target we could not read: 1." in page.checks[DEAD]           # there, not dead
    assert "Found" not in page.checks[DEAD] and word == "partly"


def test_the_first_product_too_and_measure_sees_the_others(tmp_path):
    goods = [_product(n) for n in range(1, 4)]
    price(ABSURD)(goods[0])
    d = desk(tmp_path, sales(20), switches=LONG, catalog=store(goods, links=[link(1, 2)]))
    assert d.service.measure("acme")["readable"] == "yes"
    assert d.read()["orders_read"] == 20


def test_a_record_without_an_id_leaves_the_list_open(tmp_path, monkeypatch):
    goods = [_product(n) for n in range(1, 31)]
    goods[3]["legacyResourceId"] = "0"
    d = desk(tmp_path, sales(20), switches=LONG, catalog=store(goods, links=[link(1, 1), link(2, 4)]))
    page, _ = page_of(d, monkeypatch)
    catalog = d.snapshot()["catalog"]
    assert catalog["products_complete"] is False and "products_refused" not in catalog
    assert "because we did not read all your products and collections: 1." in page.checks[DEAD]
    assert d.snapshot()["coverage"]["catalog"]["products_unreadable"] == 1


def test_a_typed_address_of_a_product_that_cannot_be_read_is_not_said_to_be_missing(tmp_path, monkeypatch):
    goods = [_product(n) for n in range(1, 31)]
    price(ABSURD)(goods[1])
    d = desk(tmp_path, sales(20), switches=LONG, catalog=store(goods, links=[
        link(1, 1), item(2, "HTTP", "https://acme-store.myshopify.com/products/thing-2")]))
    page, _ = page_of(d, monkeypatch)
    assert "did not find in your store" not in page.text
    assert "because we did not read all your products and collections: 1." in page.checks[DEAD], page.checks[DEAD]


def test_a_collection_that_cannot_be_read(tmp_path, monkeypatch):
    lists = [{"legacyResourceId": str(n), "handle": f"g-{n}", "productsCount": {"count": 3, "precision": "EXACT"}}
             for n in (5, 6, 7)]
    lists[1]["productsCount"]["precision"] = "ROUGH"
    d = desk(tmp_path, sales(20), switches=LONG, catalog=store(
        [_product(1)], links=[link(1, 5, "COLLECTION"), link(2, 6, "COLLECTION")], collections=lists))
    page, _ = page_of(d, monkeypatch)
    assert d.snapshot()["catalog"]["collections_refused"] == ["shopify-collection-6"]
    for title in (DEAD, EMPTY):
        assert "Links whose target we could not read: 1." in page.checks[title], page.checks[title]


def test_a_product_that_comes_twice_is_one_and_two_that_differ_cannot_be_read(tmp_path):
    goods = [*(_product(n) for n in range(1, 6)), _product(2), _product(3, price="7.00")]
    d = desk(tmp_path, sales(20), switches=LONG, catalog=store(goods))
    d.read()
    catalog = d.snapshot()["catalog"]
    assert [p["product_id"][-1] for p in catalog["products"]] == ["1", "2", "4", "5"]
    assert catalog["products_refused"] == ["shopify-product-3"]


def test_a_menu_link_that_comes_twice_is_left_out(tmp_path):
    d = desk(tmp_path, sales(20), switches=LONG, catalog=store([_product(1)], links=[link(1, 1), link(1, 1)]))
    d.read()
    snap = d.snapshot()
    assert len(snap["catalog"]["menu_items"]) == 1 and snap["coverage"]["catalog"]["menu_items_bad_id"] == 1


# ---- orders ----

def amount(node):
    node["lineItems"]["nodes"][0]["originalUnitPriceSet"]["shopMoney"]["amount"] = ABSURD


@pytest.mark.parametrize("how", [amount, lambda n: n.update(displayFinancialStatus="SOMETHING_NEW"),
                                 lambda n: n.update(currencyCode="dollars"), lambda n: n.pop("edited")])
def test_an_order_that_cannot_be_read_is_left_out_and_told(tmp_path, monkeypatch, how):
    d = bent(tmp_path, sales(40), {"5007", "5009"}, how)
    assert d.service.measure("acme")["readable"] == "yes"
    page, _ = page_of(d, monkeypatch)
    for title in (STACKED, UNPAID_T):
        assert "of 40 orders" in page.checks[title], page.checks[title]
        assert "Orders with a record we could not read: 2." in page.checks[title], page.checks[title]
    counts = d.snapshot()["coverage"]["counts"]
    assert counts["orders_read"] == 40 == counts["orders_analysed"] + sum(counts["orders_excluded"].values())


def test_it_is_remembered_over_the_steps_of_a_long_read(tmp_path):
    d = bent(tmp_path, sales(300), {"5007", "5290"}, amount)
    d.switches["sync_deadline_s"] = 20.0
    d.restart()
    got = d.read()
    assert len(d.answers) > 1 and got["orders_read"] == 300 and got["orders_excluded"]["record_unreadable"] == 2


def test_what_nobody_asked_for_still_refuses_everything(tmp_path):
    """An e-mail address in one order: nothing of that answer is kept, whatever else is in it."""
    d = bent(tmp_path, sales(40), {"5007"}, lambda n: n.update(email="jane@example.com"))
    with pytest.raises(StoreError) as e:
        d.service.sync("acme")
    assert e.value.code == "STORE_RESPONSE_INVALID"
    assert d.service.held_snapshot_id("acme") is None


def test_a_check_beside_the_audit_does_not_run_on_a_list_with_a_hole(tmp_path):
    more = {"refund_checks_enabled": True, "coupon_checks_enabled": True, "revenue_anomaly_checks_enabled": True}
    d = bent(tmp_path, sales(40), {"5007"}, amount)
    d.switches |= more
    d.restart()
    d.read()
    agents = d.snapshot()["coverage"]["agents"]
    assert not any(agents.get(a, {}).get("covered") for a in (
        "refund-anomalies-v1", "coupon-leaks-v1", "revenue-anomalies-v1"))
    assert agents["discount-misuse-v1"]["covered"] and agents["failed-payments-v1"]["covered"]


# ---- when it is not one record ----

@pytest.mark.parametrize("bad", [2, 3])
def test_more_than_half_of_a_list_is_a_no_for_both(tmp_path, bad):
    goods = [_product(n) for n in range(1, 5)]
    for p in goods[:bad]:
        price(ABSURD)(p)
    d = desk(tmp_path, sales(20), switches=LONG, catalog=store(goods, links=[link(1, 4)]))
    said = d.service.measure("acme")
    if bad == 2:
        assert said["readable"] == "yes" and d.read()["orders_read"] == 20
        return
    assert (said["readable"], said["reason"]) == ("unknown", "STORE_RESPONSE_INVALID")
    assert d.step() is None and d.answers == ["STORE_RESPONSE_INVALID"]


def test_most_orders_unreadable_is_a_no_for_both(tmp_path):
    d = bent(tmp_path, sales(9), {str(5000 + n) for n in range(1, 6)}, amount)
    assert d.service.measure("acme")["reason"] == "STORE_RESPONSE_INVALID"
    assert d.step() is None and d.answers == ["STORE_RESPONSE_INVALID"]


def test_an_ordinary_store_says_nothing_of_it(tmp_path):
    d = desk(tmp_path, sales(20), switches=LONG, catalog=GOODS)
    d.read()
    text = json.dumps(d.snapshot())
    assert "refused\":" not in text and "record_unreadable" not in text
