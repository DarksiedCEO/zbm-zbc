"""The shopping-feed check end to end: real app, stored result, client document."""

from __future__ import annotations

import pytest

from checks_support import found, opened, report, run, supplied

KIND = "shopping-feed"


def row(ref: str = "SKU-ONE", **over) -> dict:
    base = {"id": ref, "title": "Fixture Sweater", "description": "A fixture product.",
            "link": "https://acme.test/products/sweater", "image_link": "https://acme.test/img/sweater",
            "availability": "in_stock", "price": "19.99 USD", "brand": "Fixture Brand", "gtin": "036000291452",
            "google_product_category": "Animals & Pet Supplies > Pet Supplies", "shipping": ["US:::4.99 USD"]}
    return {k: v for k, v in (base | over).items() if v is not None}


def product(ref: str = "SKU-ONE", **over) -> dict:
    return {"product_id": f"p-{ref}", "variants": [
        {"offer_id": ref, "price": "19.99", "barcode": "036000291452", "inventory_quantity": 5,
         "inventory_policy": "deny", "inventory_tracked": True} | over]}


def body(rows: list, **over) -> dict:
    return supplied(**{"as_of": "2026-10-08T08:00:00Z", "target_country": "US", "currency": "USD",
                       "account_shipping": False, "rows": rows, "catalog": [product()], **over})


@pytest.fixture
def o(hd):
    return opened(hd)


def test_rows_are_judged_against_the_rules_and_the_catalog(o):
    got = o.ok(run(o, KIND, body(
        [row(), row("SKU-TWO", price="18.00 USD", title=None), row("SKU-NEW")],
        catalog=[product(), product("SKU-TWO")])), 201)
    assert found(got) == {"row-2": "feed_error", "row-3": "feed_review"}
    two = got["result"]["findings"][0]
    assert two["detail"]["item"] == "SKU-TWO" and len(two["detail"]["fix"]) == 2
    assert (got["result"]["outcome"], got["result"]["judged"]) == ("OK", 3)
    doc = o.ok(report(o, [got["check_id"]]), 201)["content"]
    assert "Make the feed's price" in doc and "Merchant Center's own findings were not supplied" in doc


def test_without_the_catalog_no_row_reads_as_clean_but_errors_still_show(o):
    got = o.ok(run(o, KIND, body([row(), row("SKU-TWO", link="not a link")], catalog=None)), 201)
    assert found(got) == {"row-1": "half_checked", "row-2": "feed_error"}
    assert (got["result"]["outcome"], got["result"]["judged"]) == ("PARTIAL", 1)


def test_an_empty_catalog_is_not_a_missing_one(o):
    got = o.ok(run(o, KIND, body([row()], catalog=[])), 201)
    assert found(got) == {"row-1": "feed_review"}


def test_googles_own_error_reaches_the_row(o):
    got = o.ok(run(o, KIND, body([row()], merchant_issues=[
        {"id": "SKU-ONE", "severity": "error", "code": "image_link_broken"}])), 201)
    assert found(got) == {"row-1": "feed_error"}
    assert not any("Merchant Center's own findings" in x for x in got["result"]["limits"])


@pytest.mark.parametrize("over", [{"as_of": "2026-10-09T08:00:00Z"}, {"as_of": "2026-10-08"}, {"currency": "ZZZ"},
                                  {"catalog": [product(), product()]}])
def test_malformed_input_is_refused(o, over):
    o.refused(run(o, KIND, body([row()], **over)), 422, "CHECK_INPUT_INVALID")
