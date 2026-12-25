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


def test_an_issue_about_an_item_elsewhere_is_shown_and_never_reads_as_clean(o):
    issues = [{"id": "NOT-IN-ROWS", "severity": s, "code": "policy_violation"} for s in ("error", "warning")]
    got = o.ok(run(o, KIND, body([row()], merchant_issues=issues)), 201)
    assert found(got) == {"issue-1": "issue_elsewhere", "issue-2": "issue_elsewhere"}
    assert got["result"]["findings"][0]["detail"] == {"item": "NOT-IN-ROWS", "severity": "error",
                                                      "google_code": "policy_violation"}
    assert (got["result"]["outcome"], got["result"]["judged"], got["result"]["items"]) == ("PARTIAL", 1, 1)
    doc = o.ok(report(o, [got["check_id"]]), 201)["content"].replace("\\", "")
    assert "an item that is not among the supplied rows" in doc and "NOT-IN-ROWS" in doc and "policy_violation" in doc
    assert "The same id used twice in different parts" in doc


def test_a_warning_from_google_and_a_sale_that_is_over_are_shown(o):
    over = {"sale_price": "15.00 USD", "sale_price_effective_date": "2026-09-01T00:00:00Z/2026-09-10T00:00:00Z"}
    got = o.ok(run(o, KIND, body([row(**over)], merchant_issues=[
        {"id": "SKU-ONE", "severity": "warning", "code": "image_small"}])), 201)
    assert found(got) == {"row-1": "feed_note"} and got["result"]["outcome"] == "OK"
    note = " ".join(got["result"]["findings"][0]["detail"]["note"])
    assert "Merchant Center reported a warning" in note and "does not apply" in note and "image small" in note


@pytest.mark.parametrize("over", [{"as_of": "2026-10-09T08:00:00Z"}, {"as_of": "2026-10-08"}, {"currency": "ZZZ"},
                                  {"catalog": [product(), product()]}])
def test_malformed_input_is_refused(o, over):
    o.refused(run(o, KIND, body([row()], **over)), 422, "CHECK_INPUT_INVALID")
