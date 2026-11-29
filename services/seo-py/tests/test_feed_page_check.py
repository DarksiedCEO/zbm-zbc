"""SEO-C2 feed-vs-page checker: unit rules, must-nevers, hostile input, and certification against the shared MVP fixture
pool (``fixtures/mvp_pools/poolgen/feed_page.py``). The key is the generator's planted answer; this test never imports
the pool's oracle, and the module never reads an answer field."""

import copy
import json
import re
import sys
from pathlib import Path

import pytest

import feed_page_check as fpc

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(fpc.__file__).read_text(encoding="utf-8")
IMG = "https://cdn.shop-abc.test/img/heated-fleece-cat-bed"


def page(**kw):
    base = {"url": "https://shop-abc.test/products/heated-fleece-cat-bed", "locale": "en-US", "truncated": False,
            "title": "Heated Fleece Cat Bed", "image_url": IMG + "?width=600", "og_image": None,
            "tax_display": "not_shown", "was_price_text": None, "price_texts": ["$1,299.00"],
            "availability_text": "In stock", "structured_data": [], "variants": []}
    base.update(kw)
    return base


def feed(**kw):
    base = {"id": "SKU-HFCB-10", "title": "Heated Fleece Cat Bed", "price": "1299.00 USD", "sale_price": None,
            "sale_price_effective_date": None, "availability": "in_stock", "image_link": IMG + "?width=800",
            "link": "https://shop-abc.test/products/heated-fleece-cat-bed"}
    base.update(kw)
    return base


def pair(f=None, p="default", at="2026-11-29T10:00:00Z"):
    return {"pair_id": "pair-1", "checked_at": at, "feed_item": f or feed(), "page": page() if p == "default" else p}


def one(f=None, p="default", at="2026-11-29T10:00:00Z"):
    r = fpc.check_pair(pair(f, p, at))
    return r.verdicts(), r.reasons()


def ld(obj):
    return {"format": "json-ld", "text": json.dumps(obj)}


def product_ld(price="1299.00", cur="USD", avail="InStock", sku="SKU-HFCB-10", **extra):
    offer = {"@type": "Offer", "sku": sku, "price": price, "priceCurrency": cur, "availability": avail}
    return ld({"@context": "https://schema.org", "@type": "Product", "name": "Heated Fleece Cat Bed", "sku": sku,
               "offers": offer, **extra})


VARIANTS = [
    {"variant_id": "var-aaa", "sku": "SKU-HFCB-SG", "label": "Small / Grey", "price_texts": ["$999.00"],
     "availability_text": "Sold out", "image_url": IMG + "-small-grey?width=600"},
    {"variant_id": "var-bbb", "sku": "SKU-HFCB-LG", "label": "Large / Grey", "price_texts": ["$1,299.00"],
     "availability_text": "In stock", "image_url": IMG + "-large-grey?width=600"},
]


def vpage(**kw):
    return page(**{"variants": copy.deepcopy(VARIANTS), "price_texts": ["$999.00"], "availability_text": "Sold out",
                   **kw})


def vfeed(**kw):
    return feed(**{"id": "SKU-HFCB-LG", "image_link": IMG + "-large-grey?width=800", **kw})


ALL_MATCH = {f: "match" for f in fpc.FIELDS}


def test_a_clean_pair_matches_on_every_field_with_evidence():
    r = fpc.check_pair(pair())
    assert r.verdicts() == ALL_MATCH and r.matched_variant is None
    price = r.fields[fpc.FIELDS.index("price")]
    assert price.page_value == "$1,299.00" and price.feed_value == "1299.00 USD" and price.evidence


# ---------------------------------------------------------------- price formatting is not a mismatch
@pytest.mark.parametrize("locale, text, feed_price", [
    ("en-US", "$1,299.00", "1299.00 USD"), ("en-US", "$1299.00", "1299.00 USD"), ("en-US", "$1,299", "1299.00 USD"),
    ("en-US", "US$1,299.00", "1299.00 USD"), ("en-US", "1,299.00 USD", "1299 USD"), ("en-US", "USD 1,299.00",
                                                                                     "1299.0 USD"),
    ("en-CA", "$1,299.00", "1299.00 CAD"), ("en-CA", "CA$1,299.00", "1299.00 CAD"), ("en-AU", "A$1,299.00",
                                                                                     "1299.00 AUD"),
    ("de-DE", "1.299,00 EUR", "1299.00 EUR"), ("de-DE", "EUR 1.299,00", "1299.00 EUR"),
    ("de-DE", "1.299,00 €", "1299.00 EUR"), ("fr-FR", "1 299,00 EUR", "1299.00 EUR"),
    ("fr-FR", "1 299,00 EUR", "1299.00 EUR"), ("en-GB", "£1,299.00", "1299.00 GBP"),
    ("en-GB", "1,299.00 GBP", "1299.00 GBP"), ("en-US", "  $1,299.00 ", "1299.00 USD")])
def test_currency_formatting_and_locale_decimals_match(locale, text, feed_price):
    v, r = one(feed(price=feed_price), page(locale=locale, price_texts=[text]))
    assert (v["price"], r["price"]) == ("match", "equal")


@pytest.mark.parametrize("locale, text, reason", [
    ("en-US", "$1.299", "page_price_unreadable"), ("en-US", "From $1,299.00", "page_price_unreadable"),
    ("en-US", "Call for price", "page_price_unreadable"), ("en-US", "$1,29,9.00", "page_price_unreadable"),
    ("en-US", "$USD 1,299.00", "page_price_unreadable"), ("en-US", "1,299.00 XYZ", "page_price_unreadable"),
    ("de-DE", "1299.00 EUR", "page_price_unreadable"), ("en-US", "$١,299.00", "page_price_unreadable"),
    ("en-US", "$1,299.00​", "page_price_unreadable"), ("en-US", "", "page_price_unreadable"),
    ("de-DE", "$1.299,00", "currency_ambiguous"), ("en-GB", "$1,299.00", "currency_ambiguous"),
    ("xx-XX", "$1,299.00", "locale_unknown")])
def test_a_price_text_that_cannot_be_read_is_reviewed_never_matched(locale, text, reason):
    v, r = one(feed(), page(locale=locale, price_texts=[text]))
    assert (v["price"], r["price"]) == ("needs_review", reason)


def test_price_mismatch_explicit_currency_and_inferred_currency():
    assert one(feed(price="1199.00 USD"))[1]["price"] == "price_differs"
    assert one(feed(), page(price_texts=["1,299.00 CAD"]))[0]["price"] == "mismatch"
    assert one(feed(), page(price_texts=["1,299.00 CAD"]))[1]["price"] == "currency_differs"
    v, r = one(feed(), page(locale="en-CA", price_texts=["$1,299.00"]))      # bare "$" in en-CA reads as CAD
    assert (v["price"], r["price"]) == ("needs_review", "currency_inferred")


def test_tax_inclusive_and_several_prices_are_reviewed_even_when_the_amount_differs():
    assert one(feed(), page(tax_display="included", price_texts=["$1,559.00"]))[1]["price"] == "tax_inclusive"
    assert one(feed(), page(tax_display="gross"))[1]["price"] == "tax_display_unknown"
    v, r = one(feed(), page(price_texts=["$1,299.00", "$3,507.30"]))
    assert (v["price"], r["price"]) == ("needs_review", "multiple_prices")
    assert one(feed(), page(price_texts=[]))[1]["price"] == "page_value_missing"
    assert one(feed(), page(tax_display="excluded"))[0]["price"] == "match"


def test_a_was_price_on_the_page_is_not_read():
    assert one(feed(), page(was_price_text="$1,599.00"))[0] == ALL_MATCH


@pytest.mark.parametrize("bad", ["1299,00 USD", "$1299.00", "1299.00USD", "1299.00 usd", "1299.00 XYZ", "1299.123 USD",
                                 "", "1,299.00 USD"])
def test_an_unreadable_feed_price_is_reviewed(bad):
    assert one(feed(price=bad))[1]["price"] == "feed_price_unreadable"


# ---------------------------------------------------------------- sale price and time
SALE = dict(sale_price="999.00 USD")


@pytest.mark.parametrize("window, at, shown, verdict", [
    ("2026-11-20T00:00:00Z/2026-12-05T00:00:00Z", "2026-11-29T10:00:00Z", "$999.00", "match"),
    ("2026-11-29T10:00:00Z/2026-12-05T00:00:00Z", "2026-11-29T10:00:00Z", "$999.00", "match"),       # start: on
    ("2026-11-20T00:00:00Z/2026-11-29T10:00:00Z", "2026-11-29T10:00:00Z", "$1,299.00", "match"),     # end: off
    ("2026-11-20T00:00:00Z/2026-11-29T11:00:00+01:00", "2026-11-29T10:00:00Z", "$1,299.00", "match"),  # end, offset
    ("2026-11-20T00:00:00Z/2026-11-29T02:00:00-0800", "2026-11-29T10:00:00Z", "$1,299.00", "match"),
    ("2026-11-29T11:00:00+01:00/2026-12-05T00:00:00Z", "2026-11-29T10:00:00Z", "$999.00", "match"),  # start, offset
    ("2026-11-30T00:00:00Z/2026-12-05T00:00:00Z", "2026-11-29T10:00:00Z", "$1,299.00", "match"),     # not started
    (None, "2026-11-29T10:00:00Z", "$999.00", "match"),                                              # no window
    ("2026-11-20T00:00:00Z/2026-12-05T00:00:00Z", "2026-11-29T10:00:00Z", "$1,299.00", "mismatch"),  # not shown
    ("2026-11-20T00:00:00Z/2026-11-29T10:00:00Z", "2026-11-29T10:00:00Z", "$999.00", "mismatch"),    # shown after
])
def test_the_sale_price_applies_inside_its_window_only(window, at, shown, verdict):
    v, _ = one(feed(**SALE, sale_price_effective_date=window), page(price_texts=[shown]), at=at)
    assert v["price"] == verdict


@pytest.mark.parametrize("sale, window", [
    ("999.00 USD", "2026-11-20/2026-12-05"), ("999.00 USD", "2026-12-05T00:00:00Z/2026-11-20T00:00:00Z"),
    ("999.00 USD", "2026-11-29T10:00:00Z/2026-11-29T10:00:00Z"), ("999.00 USD", "a/b/c"),
    ("999.00 USD", "2026-02-30T00:00:00Z/2026-12-05T00:00:00Z"), ("999.00 USD", "2026-11-20T00:00:00+25:00/2026-12-05T00:00:00Z"),
    ("999.00 EUR", None), ("sale!", None), ("999.00 USD", "2026-11-20T00:00:00/2026-12-05T00:00:00Z")])
def test_an_unreadable_sale_is_reviewed_never_guessed(sale, window):
    v, r = one(feed(sale_price=sale, sale_price_effective_date=window))
    assert (v["price"], r["price"]) == ("needs_review", "feed_price_unreadable")


def test_a_window_without_a_sale_price_is_ignored():
    assert one(feed(sale_price_effective_date="2026-11-20T00:00:00Z/2026-12-05T00:00:00Z"))[0] == ALL_MATCH


# ---------------------------------------------------------------- availability
@pytest.mark.parametrize("feed_av, text", [
    ("in_stock", "In stock"), ("in stock", "IN STOCK"), ("In_Stock", "Available"), ("in_stock", "Ready to ship"),
    ("in_stock", "Only 3 left"), ("in_stock", "only 120 LEFT"), ("out_of_stock", "Sold out"),
    ("out of stock", "Currently unavailable"), ("preorder", "Pre-order"), ("preorder", "Available for pre-order"),
    ("backorder", "On backorder"), ("backorder", "Backordered"), ("in_stock", "  In   stock ")])
def test_availability_maps_to_merchant_centers_values(feed_av, text):
    assert one(feed(availability=feed_av), page(availability_text=text))[0]["availability"] == "match"


@pytest.mark.parametrize("feed_av, text", [("in_stock", "Sold out"), ("in_stock", "Out of stock"),
                                           ("out_of_stock", "In stock"), ("preorder", "In stock"),
                                           ("in_stock", "Backorder"), ("backorder", "Pre-order")])
def test_availability_differences_are_mismatches(feed_av, text):
    v, r = one(feed(availability=feed_av), page(availability_text=text))
    assert (v["availability"], r["availability"]) == ("mismatch", "availability_differs")


@pytest.mark.parametrize("feed_av, text, reason", [
    ("in_stock", "Ships soon", "page_availability_unknown"), ("in_stock", "Only 0 left", "page_availability_unknown"),
    ("in_stock", "In stоck", "page_availability_unknown"), ("in_stock", "In​stock", "page_availability_unknown"),
    ("in_stock", None, "page_value_missing"), ("limited", "In stock", "feed_availability_unknown"),
    ("", "In stock", "feed_availability_unknown")])
def test_unknown_availability_is_reviewed(feed_av, text, reason):
    v, r = one(feed(availability=feed_av), page(availability_text=text))
    assert (v["availability"], r["availability"]) == ("needs_review", reason)


# ---------------------------------------------------------------- structured data
def test_jsonld_that_agrees_is_quiet_and_schema_org_forms_are_read():
    for avail in ("InStock", "https://schema.org/InStock", "http://schema.org/InStock"):
        assert one(feed(), page(structured_data=[product_ld(avail=avail)]))[0] == ALL_MATCH
    nodes = [{"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Home"}]},
        {"@context": "https://schema.org", "@type": "Product", "offers": [
            {"@type": "Offer", "price": 1299.00, "priceCurrency": "USD"}]}]
    assert one(feed(), page(structured_data=[ld(nodes)]))[0] == ALL_MATCH          # single offer, no sku: used


@pytest.mark.parametrize("block, field", [
    (product_ld(price="1199.00"), "price"), (product_ld(cur="CAD"), "price"), (product_ld(price=1199), "price"),
    (product_ld(avail="OutOfStock"), "availability"), (product_ld(avail="SoldOut"), "availability")])
def test_jsonld_that_disagrees_with_the_visible_page_is_reviewed(block, field):
    v, r = one(feed(), page(structured_data=[block]))
    assert (v[field], r[field]) == ("needs_review", "structured_data_conflict")


@pytest.mark.parametrize("obj", [
    {"@context": "https://example.test/ctx", "@type": "Product", "offers": {"price": "1299.00"}},
    {"@type": "ProductGroup", "hasVariant": []},
    [{"@type": "Product", "offers": {"price": "1299.00"}}, {"@type": "Product", "offers": {"price": "5.00"}}],
    {"@type": "Product", "offers": {"@type": "AggregateOffer", "lowPrice": "5.00"}},
    {"@type": "Product", "offers": [{"sku": "SKU-HFCB-10", "price": "1299.00"}, {"sku": "SKU-HFCB-10"}]},
    {"@type": "Product", "offers": [{"sku": "OTHER", "price": "1299.00"}]},
    {"@type": "Product", "offers": {"price": True}}, {"@type": "Product", "offers": {"price": "1,299.00"}},
    {"@type": "Product", "offers": {"price": -5}}, {"@type": "Product", "offers": {"priceCurrency": "usd"}},
    {"@type": "Product", "offers": {"availability": "https://schema.org/Discontinued"}},
    {"@type": "Product", "offers": {"availability": 3}}, {"@type": "Product", "offers": "free"},
    {"@graph": {"@type": "Product"}}, {"@context": ["https://schema.org"], "@type": "Product", "offers": {}},
    {"@context": {"@vocab": "https://example.test/"}, "@graph": []}])
def test_structured_data_that_cannot_be_read_as_one_offer_is_reviewed(obj):
    v, r = one(feed(), page(structured_data=[ld(obj)]))
    reviewed = [f for f in ("price", "availability") if r[f] == "structured_data_ambiguous"]
    assert reviewed and all(v[f] == "needs_review" for f in reviewed)


@pytest.mark.parametrize("text", ['{"@type":"Product","offers":{"price":"12', '{"a":1,"a":2}', '{"price": NaN}',
                                  '{"p": Infinity}', "[" * 100_000 + "]" * 100_000, "", "not json"])
def test_unreadable_jsonld_reviews_every_field(text):
    v, r = one(feed(), page(structured_data=[{"format": "json-ld", "text": text}]))
    assert v == {f: "needs_review" for f in fpc.FIELDS}
    assert set(r.values()) == {"structured_data_unreadable"}


def test_microdata_is_not_read_so_price_and_availability_are_reviewed():
    v, r = one(feed(), page(structured_data=[{"format": "microdata", "text": "<div itemscope></div>"}]))
    assert (v["price"], v["availability"], v["title"], v["image"]) == ("needs_review", "needs_review", "match", "match")
    assert r["price"] == r["availability"] == "structured_data_unread"


def test_a_canonical_product_without_offers_has_nothing_to_cross_check():
    for obj in ({"@type": "Product"}, {"@type": "Product", "offers": []}):
        assert one(feed(), page(structured_data=[ld(obj)]))[0] == ALL_MATCH


def test_jsonld_without_exactly_one_product_is_not_canonical():
    for obj in ({"@type": "Organization"}, 5, "text", [], [{"@type": "WebSite"}]):
        r = one(feed(), page(structured_data=[ld(obj)]))[1]
        assert r["price"] == r["availability"] == "structured_data_ambiguous"


# ---------------------------------------------------------------- variants: by id or SKU, never by position
def test_variants_are_matched_by_sku_not_by_position():
    r = fpc.check_pair(pair(vfeed(), vpage()))
    assert r.verdicts() == ALL_MATCH and r.matched_variant == "var-bbb"


def test_variants_are_matched_by_variant_id():
    r = fpc.check_pair(pair(vfeed(id="var-bbb"), vpage()))
    assert r.verdicts() == ALL_MATCH and r.matched_variant == "var-bbb"


def test_reordering_the_variants_changes_nothing():
    p = vpage()
    p["variants"] = list(reversed(p["variants"]))
    assert fpc.check_pair(pair(vfeed(), p)) == fpc.check_pair(pair(vfeed(), vpage()))


def test_the_page_level_buy_box_of_the_default_variant_is_never_read():
    """The first variant (and the page-level price) agrees with the feed; the matched variant does not."""
    p = vpage(price_texts=["$1,299.00"], availability_text="In stock")
    p["variants"][0].update(price_texts=["$1,299.00"], availability_text="In stock")
    p["variants"][1].update(price_texts=["$1,399.00"], availability_text="Sold out")
    v, r = one(vfeed(), p)
    assert (v["price"], v["availability"]) == ("mismatch", "mismatch")


def test_a_feed_id_no_variant_carries_or_two_variants_carry_is_reviewed_everywhere():
    v, r = one(vfeed(id="SKU-HFCB-XX"), vpage())
    assert v == {f: "needs_review" for f in fpc.FIELDS} and set(r.values()) == {"variant_not_found"}
    p = vpage()
    p["variants"][0]["variant_id"] = "SKU-HFCB-LG"
    rep = fpc.check_pair(pair(vfeed(), p))
    assert set(rep.reasons().values()) == {"variant_ambiguous"} and rep.matched_variant is None
    v, r = one(vfeed(id="sku-hfcb-lg"), vpage())                  # exact, case and all
    assert set(r.values()) == {"variant_not_found"}


def test_variant_jsonld_is_read_for_the_matched_variants_sku():
    obj = {"@type": "Product", "offers": [
        {"@type": "Offer", "sku": "SKU-HFCB-SG", "price": "999.00", "priceCurrency": "USD", "availability": "OutOfStock"},
        {"@type": "Offer", "sku": "SKU-HFCB-LG", "price": "1299.00", "priceCurrency": "USD", "availability": "InStock"}]}
    assert one(vfeed(), vpage(structured_data=[ld(obj)]))[0] == ALL_MATCH
    obj["offers"][1]["price"] = "1399.00"
    assert one(vfeed(), vpage(structured_data=[ld(obj)]))[1]["price"] == "structured_data_conflict"
    obj["offers"] = obj["offers"][:1]
    assert one(vfeed(), vpage(structured_data=[ld(obj)]))[1]["price"] == "structured_data_ambiguous"


def test_a_variant_without_an_image_falls_back_to_the_main_image():
    p = vpage()
    p["variants"][1]["image_url"] = None
    assert one(vfeed(image_link=IMG + "?width=800"), p)[0]["image"] == "match"


# ---------------------------------------------------------------- title
@pytest.mark.parametrize("ft, pt", [("Heated Fleece Cat Bed", "HEATED FLEECE CAT BED"),
                                    ("heated  fleece cat bed", "  Heated Fleece Cat Bed "),
                                    ("Heated Fleece Cat Bed", "Heated Fleece Cat Bed"),
                                    ("Café Cat Bed", "CAFÉ CAT BED")])
def test_title_case_and_whitespace_are_not_mismatches(ft, pt):
    assert one(feed(title=ft), page(title=pt))[0]["title"] == "match"


@pytest.mark.parametrize("ft, pt, verdict, reason", [
    ("Heated Fleece Cat Bed", "Plush Fleece Cat Bed", "mismatch", "title_differs"),
    ("Heated Fleece Cat Bed", "Heated-Fleece Cat Bed", "needs_review", "title_punctuation"),
    ("Heated Fleece Cat Bed XL", "Heated Fleece Cat Bed", "needs_review", "title_partial"),
    ("Heated Fleece Cat", "Heated Fleece Cat Bed", "needs_review", "title_partial"),
    ("Heated Fleece Cat Bed", "Heated Flеece Cat Bed", "needs_review", "title_unsure_characters"),
    ("Heated Fleece Cat Bed", "Heated Fleece Cat Bed​", "needs_review", "title_unsure_characters"),
    ("Heated Fleece Cat Bed", None, "needs_review", "page_value_missing"),
    ("Heated Fleece Cat Bed", "   ", "needs_review", "page_value_missing"),
    ("", "Heated Fleece Cat Bed", "needs_review", "feed_value_missing")])
def test_title_rules(ft, pt, verdict, reason):
    v, r = one(feed(title=ft), page(title=pt))
    assert (v["title"], r["title"]) == (verdict, reason)


@pytest.mark.parametrize("ft", ["Heated Fleece Cat Bed Large / Grey", "Heated Fleece Cat Bed - Large / Grey",
                                "heated fleece cat bed, large / grey"])
def test_a_feed_title_with_the_matched_variants_label_matches(ft):
    v, r = one(vfeed(title=ft), vpage())
    assert (v["title"], r["title"]) == ("match", "variant_label")


def test_another_variants_label_is_not_a_match():
    assert one(vfeed(title="Heated Fleece Cat Bed - Small / Grey"), vpage())[0]["title"] == "needs_review"


# ---------------------------------------------------------------- image
@pytest.mark.parametrize("page_img, feed_img, verdict, reason", [
    (IMG + "?w=640&h=480", IMG + "?width=800", "match", "equal"),
    (IMG, IMG + "?size=600x600", "match", "equal"),
    (IMG, IMG + "?size=large", "needs_review", "image_query_differs"),
    (IMG + "?width=auto", IMG + "?width=800", "needs_review", "image_query_differs"),
    (IMG + "?width=600px", IMG + "?width=800", "needs_review", "image_query_differs"),
    (IMG + "?w=\u0666\u0660\u0660", IMG + "?width=800", "needs_review", "image_url_unreadable"),
    (IMG + "?size=600xauto", IMG, "needs_review", "image_query_differs"),
    (IMG + "?width=", IMG, "needs_review", "image_query_differs"),
    (IMG + "?v=1&width=600", IMG + "?width=800&v=1", "match", "equal"),
    (IMG + "?v=2&width=600", IMG + "?width=800&v=1", "needs_review", "image_query_differs"),
    (IMG.replace("//cdn.", "//img.") + "?width=600", IMG, "needs_review", "image_host_differs"),
    (IMG.replace("https:", "http:"), IMG, "needs_review", "image_host_differs"),
    (IMG + "_800x?width=600", IMG + "?width=800", "needs_review", "image_size_path"),
    (IMG + "-alt?width=600", IMG + "?width=800", "mismatch", "image_differs"),
    (IMG.upper(), IMG, "needs_review", "image_url_unreadable"),
    (IMG + "#top", IMG, "needs_review", "image_url_unreadable"),
    ("https://cdn.shop-abc.test:8443/img/a", IMG, "needs_review", "image_url_unreadable"),
    ("https://user@cdn.shop-abc.test/img/a", IMG, "needs_review", "image_url_unreadable"),
    ("https://cdn.shop-abc.test\\.evil.test/img", IMG, "needs_review", "image_url_unreadable"),
    ("https://cdn.shоp-abc.test/img", IMG, "needs_review", "image_url_unreadable"),
    ("https://cdn.shop-abc.test", IMG, "needs_review", "image_url_unreadable"),
    ("javascript:alert(1)", IMG, "needs_review", "image_url_unreadable"), ("", IMG, "needs_review",
                                                                          "image_url_unreadable"),
    (IMG, "ftp://cdn.shop-abc.test/img", "needs_review", "image_url_unreadable")])
def test_image_rules(page_img, feed_img, verdict, reason):
    v, r = one(feed(image_link=feed_img), page(image_url=page_img))
    assert (v["image"], r["image"]) == (verdict, reason)


def test_the_main_image_wins_over_og_image_and_og_image_is_the_fallback():
    assert one(feed(), page(og_image=IMG + "-social-card"))[0]["image"] == "match"
    assert one(feed(), page(image_url=None, og_image=IMG + "?width=1200"))[0]["image"] == "match"
    assert one(feed(), page(image_url=None, og_image=None))[1]["image"] == "page_value_missing"


# ---------------------------------------------------------------- must-nevers
UNSURE = [   # (feed, page, the field the checker cannot be sure of); every case agrees on price otherwise
    (feed(), None, "price"), (feed(), page(truncated=True), "price"), (feed(), page(tax_display="included"), "price"),
    (feed(), page(price_texts=["$1,299.00", "$1,299.00"]), "price"),
    (feed(), page(locale="en-GB", price_texts=["$1,299.00"]), "price"),
    (feed(), page(locale="en-CA", price_texts=["$1,299.00"]), "price"),
    (feed(), page(availability_text="Ships soon"), "availability"),
    (feed(title="Heated Fleece Cat Bed XL"), "default", "title"),
    (feed(), page(title="Heated-Fleece Cat Bed"), "title"), (feed(), page(title="Heated Fl\u0435ece Cat Bed"), "title"),
    (feed(), page(image_url=IMG + "_800x"), "image"), (feed(), page(image_url=IMG + "?v=2"), "image"),
    (vfeed(id="SKU-NONE"), vpage(), "price"),
    (feed(sale_price="999.00 USD", sale_price_effective_date="bad"), "default", "price"),
    (feed(), page(structured_data=[{"format": "json-ld", "text": "{"}]), "availability"),
    (feed(), page(structured_data=[product_ld(price="1199.00")]), "price"),
    (feed(), page(structured_data=[{"format": "rdfa", "text": "x"}]), "availability")]


@pytest.mark.parametrize("f, p, field", UNSURE)
def test_must_never_answer_match_when_unsure(f, p, field):
    assert one(f, p)[0][field] == "needs_review"


@pytest.mark.parametrize("p", [None, page(truncated=True), page(truncated=True, structured_data=[
    {"format": "json-ld", "text": '{"@type":"Product","offers":{"price":"12'}])])
def test_must_never_judge_a_missing_or_truncated_page(p):
    rep = fpc.check_pair(pair(feed(), p))
    assert rep.verdicts() == {f: "needs_review" for f in fpc.FIELDS} and rep.matched_variant is None
    assert set(rep.reasons().values()) <= {"page_missing", "page_truncated"}


def test_must_never_match_a_variant_by_position():
    """Positional matching would pick the first variant; here no variant carries the feed id at all."""
    p = vpage()
    p["variants"][0].update(price_texts=["$1,299.00"], availability_text="In stock",
                            image_url=IMG + "-large-grey?width=600")
    assert set(one(vfeed(id="SKU-HFCB-ZZ"), p)[0].values()) == {"needs_review"}


def test_must_never_read_the_clock_the_network_or_randomness():
    for banned in ("import socket", "urllib.request", "http.client", "import random", "import time", ".now(",
                   ".today(", "utcnow", "import os", "subprocess", "open("):
        assert banned not in SRC, banned


# ---------------------------------------------------------------- validation and hostile input
def _bad(mutate):
    p = pair()
    mutate(p)
    with pytest.raises(ValueError):
        fpc.check_pair(p)


class S(str):
    pass


class D(dict):
    pass


@pytest.mark.parametrize("mutate", [
    lambda p: p.pop("pair_id"), lambda p: p.update(extra=1), lambda p: p.update(pair_id=5),
    lambda p: p.update(pair_id=""), lambda p: p.update(pair_id="a b"), lambda p: p.update(pair_id=S("pair-1")),
    lambda p: p.update(checked_at="2026-11-29 10:00:00"), lambda p: p.update(checked_at="2026-11-29T10:00:00"),
    lambda p: p.update(checked_at="٢026-11-29T10:00:00Z"), lambda p: p.update(checked_at=None),
    lambda p: p.update(feed_item=None), lambda p: p.update(feed_item=D(feed())),
    lambda p: p["feed_item"].pop("price"), lambda p: p["feed_item"].update(price=1299),
    lambda p: p["feed_item"].update(colour="grey"), lambda p: p["feed_item"].update(title="x" * 3000),
    lambda p: p["feed_item"].update(title="\ud800"), lambda p: p["feed_item"].update(sale_price=999),
    lambda p: p.update(page=[]), lambda p: p["page"].update(truncated=0), lambda p: p["page"].update(truncated="no"),
    lambda p: p["page"].pop("variants"), lambda p: p["page"].update(price_texts="$1"),
    lambda p: p["page"].update(price_texts=[1]), lambda p: p["page"].update(price_texts=["$1"] * 21),
    lambda p: p["page"].update(structured_data=[{"format": "json-ld"}]),
    lambda p: p["page"].update(structured_data=[{"format": "json-ld", "text": "x" * 200_001}]),
    lambda p: p["page"].update(structured_data=[ld({})] * 21), lambda p: p["page"].update(variants=[{}]),
    lambda p: p["page"].update(variants=[dict(VARIANTS[0], sku=None)]),
    lambda p: p["page"].update(variants=[VARIANTS[0]] * 501), lambda p: p["page"].update(locale=None),
    lambda p: p["page"].update(title=["x"]), lambda p: p["page"].update(image_url=b"x")])
def test_malformed_input_raises_value_error_only(mutate):
    _bad(mutate)


def test_check_refuses_duplicates_non_lists_and_keeps_input_order():
    with pytest.raises(ValueError):
        fpc.check([pair(), pair()])
    for bad in (None, (pair(),), "x", [None]):
        with pytest.raises(ValueError):
            fpc.check(bad)
    a, b = pair(), pair()
    b["pair_id"] = "pair-0"
    assert [r.pair_id for r in fpc.check([a, b])] == ["pair-1", "pair-0"]


def test_the_callers_input_is_never_changed():
    pairs = [pair(vfeed(), vpage(structured_data=[product_ld()])), pair(feed(), None), pair()]
    pairs[2]["pair_id"] = "pair-2"
    pairs[1]["pair_id"] = "pair-3"
    before = copy.deepcopy(pairs)
    fpc.check(pairs)
    assert pairs == before


def test_output_is_deterministic():
    assert fpc.check_pair(pair()) == fpc.check_pair(copy.deepcopy(pair()))


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import feed_page
    return feed_page


def _grade(seed, run=fpc.check):
    subjects, key = _pool().generate(seed)
    want = {k["pair_id"]: k for k in key}
    got = run(subjects)
    assert sorted(r.pair_id for r in got) == sorted(want)
    planted = caught = false_mismatch = 0
    wrong = []
    for r in got:
        k = want[r.pair_id]
        if (r.verdicts(), r.reasons(), r.matched_variant) != (k["verdicts"], k["reasons"], k["matched_variant"]):
            wrong.append((r.pair_id, k["case"], r.verdicts(), r.reasons(), k["verdicts"], k["reasons"]))
        for f in fpc.FIELDS:
            if k["verdicts"][f] == "mismatch":
                planted += 1
                caught += r.verdicts()[f] == "mismatch"
            elif r.verdicts()[f] == "mismatch":
                false_mismatch += 1
    return {"pairs": len(got), "planted": planted, "caught": caught, "false_mismatch": false_mismatch,
            "wrong": wrong}


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "c2-cert-1", "c2-cert-2", "c2-cert-3"])
def test_certification_on_the_shared_feed_page_pool(seed):
    g = _grade(seed)
    assert g["pairs"] >= 300 and g["planted"] >= 100
    assert g["wrong"] == [], g["wrong"][:3]
    assert g["caught"] == g["planted"] and g["false_mismatch"] == 0      # bar: 100% caught, 0 false mismatches


def test_the_certification_grader_catches_a_missed_mismatch_and_a_false_one():
    def flip(subjects, frm, to):
        out = fpc.check(subjects)
        i = next(i for i, r in enumerate(out) if r.verdicts()["price"] == frm)
        fields = tuple(fpc.FieldVerdict("price", to, "x", None, None) if f.field == "price" else f
                       for f in out[i].fields)
        out[i] = fpc.PairReport(out[i].pair_id, out[i].matched_variant, fields)
        return out
    base = _grade("dev-a")
    assert _grade("dev-a", lambda s: flip(s, "mismatch", "match"))["caught"] == base["caught"] - 1
    assert _grade("dev-a", lambda s: flip(s, "match", "mismatch"))["false_mismatch"] == 1


def test_a_position_matcher_would_fail_the_variant_pairs():
    """Replacing each feed id by the first variant's SKU (what a positional matcher assumes) changes the answers."""
    subjects, key = _pool().generate("dev-a")
    want = {k["pair_id"]: k for k in key}
    changed = 0
    for s in subjects:
        if s["page"] and s["page"]["variants"] and want[s["pair_id"]]["matched_variant"]:
            t = copy.deepcopy(s)
            t["feed_item"]["id"] = t["page"]["variants"][0]["sku"]
            changed += fpc.check_pair(t).verdicts() != want[s["pair_id"]]["verdicts"]
    assert changed >= 40


def test_the_module_never_reads_answer_fields_or_the_oracle():
    for word in ("oracle", "poolgen", '"case"', '"verdicts"', '"reasons"', "matched_variant\"]", "answers"):
        assert word not in SRC, word
    assert not re.search(r"\bfeed_page\b(?!_)", SRC.replace("feed_page_check", ""))


# ---------------------------------------------------------------- AEGIS round 1 (a6835d78)
def test_aegis_r1_money_is_exact_integer_cents_not_decimal_arithmetic():
    """High: amounts were Decimal sums under the ambient context, so 27-digit prices a cent apart matched."""
    assert not re.search(r"^\s*(?:import|from)\s+decimal\b|\bDecimal\(|\bfloat\(|\blocalcontext\b", SRC, re.M)
    v, r = one(feed(price="123456789012345678901234567.00 USD"),
               page(price_texts=["$123,456,789,012,345,678,901,234,567.01"]))
    assert (v["price"], r["price"]) == ("needs_review", "feed_price_unreadable")       # past the 15-digit bound
    v, r = one(feed(price="1299.00 USD"), page(price_texts=["$123,456,789,012,345,678,901,234,567.01"]))
    assert (v["price"], r["price"]) == ("needs_review", "page_price_unreadable")


def test_aegis_r1_the_fifteen_digit_bound_is_exact():
    big = "999999999999999"                                     # 15 integer digits: read exactly
    grouped = "999,999,999,999,999"
    assert one(feed(price=big + ".99 USD"), page(price_texts=["$" + grouped + ".99"]))[0]["price"] == "match"
    assert one(feed(price=big + ".99 USD"), page(price_texts=["$" + grouped + ".98"]))[0]["price"] == "mismatch"
    v, r = one(feed(price="1" + big + ".00 USD"))                # 16 digits: not read
    assert (v["price"], r["price"]) == ("needs_review", "feed_price_unreadable")
    v, r = one(feed(), page(price_texts=["$1," + grouped + ".00"]))
    assert (v["price"], r["price"]) == ("needs_review", "page_price_unreadable")
    obj = {"@type": "Product", "sku": "SKU-HFCB-10",
           "offers": {"@type": "Offer", "sku": "SKU-HFCB-10", "price": "1" + big + ".00"}}
    assert one(feed(), page(structured_data=[ld(obj)]))[1]["price"] == "structured_data_ambiguous"


@pytest.mark.parametrize("prec", [1, 6])
def test_aegis_r1_a_hostile_ambient_decimal_context_changes_nothing(prec):
    import decimal
    with decimal.localcontext() as ctx:
        ctx.prec = prec
        ctx.traps[decimal.Inexact] = ctx.traps[decimal.Rounded] = True
        ctx.traps[decimal.InvalidOperation] = False
        v, r = one(feed(price="12999.99 USD"), page(price_texts=["$12,999.98"]))
        assert (v["price"], r["price"]) == ("mismatch", "price_differs")
        assert one(feed(price="12999.99 USD"), page(price_texts=["$12,999.99"]))[0]["price"] == "match"
        obj = {"@type": "Product", "offers": {"@type": "Offer", "price": 12999.99, "priceCurrency": "USD"}}
        assert one(feed(price="12999.99 USD"), page(price_texts=["$12,999.99"], structured_data=[ld(obj)]))[0] \
            == ALL_MATCH
        obj["offers"]["price"] = 12999.98
        assert one(feed(price="12999.99 USD"), page(price_texts=["$12,999.99"], structured_data=[ld(obj)]))[1][
            "price"] == "structured_data_conflict"


@pytest.mark.parametrize("price, verdict", [("1299.0000", "match"), ("1299", "match"), ("1299.001", "review"),
                                            ("1.299e3", "review"), ("0x51", "review")])
def test_aegis_r1_jsonld_prices_are_read_as_exact_digit_text(price, verdict):
    for value in (price, _raw(price)):
        r = one(feed(), page(structured_data=[{"format": "json-ld", "text":
                                               '{"@type":"Product","offers":{"@type":"Offer","price":%s}}' % value}]))
        if verdict == "match":
            assert r[0]["price"] == "match"
        else:
            ok = {"structured_data_ambiguous"} if value == _raw(price) else {"structured_data_ambiguous",
                                                                            "structured_data_unreadable"}
            assert r[0]["price"] == "needs_review" and r[1]["price"] in ok     # a bare 0x51 is not JSON at all


def test_aegis_r1_a_sub_cent_fraction_is_never_rounded_into_cents():
    for feed_price, text in (("1299.001 USD", "$1,299.00"), ("1299.00 USD", "$1,299.001")):
        assert one(feed(price=feed_price), page(price_texts=[text]))[0]["price"] == "needs_review"


def _raw(text):
    return json.dumps(text)


@pytest.mark.parametrize("offer_extra", [{"priceSpecification": {"@type": "UnitPriceSpecification", "price": "1"}},
                                         {"lowPrice": "1299.00", "highPrice": "1399.00"}, {"minPrice": "1"},
                                         {"maxPrice": "1"}, {"Price": "1"}, {"PRICE": "1299.00"},
                                         {"priceRange": "$$"}])
def test_aegis_r1_price_like_keys_the_checker_does_not_read_force_review(offer_extra):
    offer = {"@type": "Offer", "sku": "SKU-HFCB-10", "price": "1299.00", "priceCurrency": "USD", **offer_extra}
    v, r = one(feed(), page(structured_data=[ld({"@type": "Product", "offers": offer})]))
    assert (v["price"], r["price"]) == ("needs_review", "structured_data_ambiguous")
    untyped = {k: v for k, v in offer.items() if k not in ("price",)}
    assert one(feed(), page(structured_data=[ld({"@type": "Product", "offers": untyped})]))[0]["price"] \
        == "needs_review"


def test_aegis_r1_a_price_on_the_product_itself_forces_review():
    obj = {"@type": "Product", "price": "5.00", "offers": {"@type": "Offer", "price": "1299.00"}}
    assert one(feed(), page(structured_data=[ld(obj)]))[1]["price"] == "structured_data_ambiguous"


def test_aegis_r1_price_valid_until_is_read_and_ignored():
    obj = {"@type": "Product", "offers": {"@type": "Offer", "price": "1299.00", "priceValidUntil": "2026-12-31"}}
    assert one(feed(), page(structured_data=[ld(obj)]))[0] == ALL_MATCH


@pytest.mark.parametrize("ptype, otype", [("https://schema.org/Product", "https://schema.org/Offer"),
                                          ("http://schema.org/Product", "http://schema.org/Offer"),
                                          ("schema:Product", "schema:Offer"), (["Product"], ["Offer"])])
def test_aegis_r1_iri_type_forms_are_never_read_as_agreeing(ptype, otype):
    """Round 2 ruling: only the bare string types are canonical; IRI or list forms are reviewed, never matched."""
    for price in ("1199.00", "1299.00"):
        obj = {"@type": ptype, "offers": {"@type": otype, "sku": "SKU-HFCB-10", "price": price}}
        v, r = one(feed(), page(structured_data=[ld(obj)]))
        assert (v["price"], r["price"], r["availability"]) == (
            "needs_review", "structured_data_ambiguous", "structured_data_ambiguous")


@pytest.mark.parametrize("obj", [
    {"@type": "WebPage", "mainEntity": {"@type": "Product", "offers": {"price": "1199.00"}}},
    {"@graph": [{"@type": "WebPage", "hasPart": {"@graph": [{"@type": "Product", "offers": {"price": "5"}}]}}]},
    {"@type": "ItemPage", "mainEntity": {"@type": "https://schema.org/Product"}},
    {"@type": "Product", "offers": {"price": "1299.00"}, "isRelatedTo": {"@type": "Product", "offers": {"price": "1"}}},
    {"@type": "Product", "offers": {"price": "1299.00", "addOn": {"@type": "Offer", "price": "5"}}},
    {"@type": "Review", "itemReviewed": {"@type": "Offer", "price": "5"}},
    [{"@type": "Product", "offers": {"price": "1299.00"}}, {"@type": "WebSite", "x": {"@type": "AggregateOffer"}}]])
def test_aegis_r1_a_product_or_offer_nested_where_it_is_not_read_forces_review(obj):
    v, r = one(feed(), page(structured_data=[ld(obj)]))
    assert (v["price"], r["price"], v["availability"], r["availability"]) == (
        "needs_review", "structured_data_ambiguous", "needs_review", "structured_data_ambiguous")


@pytest.mark.parametrize("ch", ["\t", "\n", "\r", "\x00", "\x1f", "\x7f", "\x85"])
def test_aegis_r1_control_characters_are_never_whitespace(ch):
    v, r = one(feed(title="Heated" + ch + "Fleece Cat Bed"))
    assert (v["title"], r["title"]) == ("needs_review", "title_control_characters")
    assert one(feed(), page(title="Heated Fleece Cat Bed" + ch))[1]["title"] == "title_control_characters"
    assert one(feed(), page(price_texts=[ch + "$1,299.00"]))[1]["price"] == "page_price_unreadable"
    assert one(feed(), page(availability_text="In" + ch + "stock"))[1]["availability"] == "page_availability_unknown"
    assert one(feed(availability="in" + ch + "stock"))[1]["availability"] == "feed_availability_unknown"
    p = vpage()
    p["variants"][1]["label"] = "Large" + ch + "/ Grey"
    assert one(vfeed(title="Heated Fleece Cat Bed Large / Grey"), p)[0]["title"] == "needs_review"
    for mutate in (lambda q: q["feed_item"].update(id="SKU" + ch + "HFCB-10"),
                   lambda q: q["feed_item"].update(id=""),
                   lambda q: q.update(page=vpage()) or q["page"]["variants"][0].update(sku="SKU" + ch),
                   lambda q: q.update(page=vpage()) or q["page"]["variants"][0].update(variant_id="var" + ch)):
        _bad(mutate)


def test_aegis_r1_the_catch_all_turns_an_unforeseen_error_into_value_error(monkeypatch):
    """The net is kept: no known input reaches it (the fuzz find, a list @context, was fixed at its source), so this
    test reaches it by making the judge raise."""
    def boom(_p):
        raise RuntimeError("unforeseen")
    monkeypatch.setattr(fpc, "_judge", boom)
    with pytest.raises(ValueError) as e:
        fpc.check_pair(pair())
    assert isinstance(e.value.__cause__, RuntimeError)


# ---------------------------------------------------------------- AEGIS round 2 (a6b99623): canonical-only JSON-LD
SCHEMA = "https://schema.org"


def _ld_reasons(*docs):
    return one(feed(price="12.00 USD"), page(price_texts=["$12.00"], structured_data=[ld(d) for d in docs]))


def _reviewed(r):
    return r[0]["price"] == r[0]["availability"] == "needs_review" and \
        r[1]["price"] == r[1]["availability"] == "structured_data_ambiguous"


def test_aegis_r2_repro_full_iri_property_keys():
    """repro_ld_iri_keys.py: a property written as its full schema.org IRI was not read, and the field matched."""
    assert _reviewed(_ld_reasons({"@context": SCHEMA + "/", "@type": "Product", "offers": {
        "@type": "Offer", SCHEMA + "/availability": SCHEMA + "/OutOfStock"}}))
    assert _reviewed(_ld_reasons({"@context": SCHEMA, "@type": "Product", "offers": {
        "@type": "Offer", SCHEMA + "/availability": SCHEMA + "/OutOfStock"}}))
    assert _reviewed(_ld_reasons({"@context": SCHEMA, "@type": "Product", SCHEMA + "/offers": {
        "@type": "Offer", "price": "99.00", "priceCurrency": "USD"}}))
    assert _reviewed(_ld_reasons({"@type": "Product", "offers": {"@type": "Offer", "schema:price": "99.00"}}))


@pytest.mark.parametrize("docs", [
    [{"@context": SCHEMA, "@graph": [{"@type": "Product", "@id": "#p", "offers": {"@id": "#o"}},
                                {"@id": "#o", "price": "99.00", "priceCurrency": "USD"}]}],
    [{"@context": SCHEMA, "@type": "Product", "offers": {"@id": "#o"}},
     {"@context": SCHEMA, "@id": "#o", "price": "99.00", "priceCurrency": "USD"}],
    [{"@context": SCHEMA, "@graph": [{"@type": "Product", "@id": "#p", "name": "Plush Cat Bed"},
                                {"@id": "#p", "offers": {"price": "99.00", "priceCurrency": "USD"}}]}],
    [{"@context": SCHEMA, "@graph": [{"@type": "Product", "offers": {"@id": "#o"}},
                                {"@id": "#o", "availability": SCHEMA + "/OutOfStock"}]}],
    [{"@type": "Product", "@id": "#p", "offers": {"@type": "Offer", "price": "12.00"}}],
    [{"@type": "Product", "offers": {"@type": "Offer", "@id": "#o", "price": "12.00"}}]])
def test_aegis_r2_repro_id_references_and_merging(docs):
    """repro_ld_id_ref.py: an offer or product merged by @id was read as empty, and the price matched. Ruling: no
    @id anywhere (refused on the Product too: the simpler choice)."""
    assert _reviewed(_ld_reasons(*docs))


def test_aegis_r2_repro_offer_level_context():
    """repro_ld_nested_context.py: a @context on the offer remapped price, and the price matched."""
    ctx = {"price": "http://example.com/listPrice", "amount": "http://schema.org/price"}
    assert _reviewed(_ld_reasons({"@type": "Product", "offers": {"@context": ctx, "@type": "Offer", "price": "12.00",
                                                                 "amount": "99.00"}}))
    assert _reviewed(_ld_reasons({"@context": ctx, "@type": "Product", "offers": {"@type": "Offer", "price": "12.00"}}))
    assert _reviewed(_ld_reasons({"@type": "Product", "offers": {"@context": SCHEMA, "@type": "Offer", "price": "12.00"}}))
    assert _reviewed(_ld_reasons({"@context": SCHEMA + "/", "@type": "Product", "offers": {"@type": "Offer"}}))


def test_aegis_r2_repro_repeated_image_query_key():
    """repro_img_dupkey.py: id=1&id=2 vs id=2&id=1 was sorted into a match."""
    u = "https://cdn.shop-abc.test/img/a?"
    for a, b in ((u + "id=1&id=2", u + "id=2&id=1"), (u + "width=1&width=2", u + "width=1"), (u + "v=1", u + "v=1&v=1")):
        v, r = one(feed(image_link=a), page(image_url=b))
        assert (v["image"], r["image"]) == ("needs_review", "image_query_repeated")


@pytest.mark.parametrize("price", ["12e3", "12e0", "1.2E1", "12E+0", "-12.00", "12.", ".5"])
def test_aegis_r2_a_price_with_an_exponent_or_sign_is_reviewed(price):
    for value in (price, json.dumps(price)):
        r = one(feed(price="12.00 USD"), page(price_texts=["$12.00"], structured_data=[{"format": "json-ld", "text":
                '{"@type":"Product","offers":{"@type":"Offer","price":%s}}' % value}]))
        assert r[0]["price"] == "needs_review", value


@pytest.mark.parametrize("obj", [
    {"@type": "Product", "offers": {"@type": ["Offer", "Thing"], "price": "12.00"}},
    {"@type": "Product", "offers": {"@type": ["Offer"], "price": "12.00"}},
    {"@type": ["Product"], "offers": {"@type": "Offer", "price": "12.00"}},
    {"@type": "Product", "offers": {"price": "12.00"}},
    {"@type": "Product", "offers": {"@type": "AggregateOffer", "lowPrice": "12.00"}},
    {"@type": "Product", "offers": {"@type": "Offer", "price": "12.00", "offers": {"@type": "Offer"}}},
    {"@type": "Product", "offers": {"@type": "Offer", "price": "12.00", "priceSpecification": {"price": "1"}}},
    {"@type": "Product", "offers": {"@type": "Offer", "price": "12.00", "warranty": "1 year"}},
    {"@type": "Product", "offers": {"@type": "Offer", "price": None}},
    {"@type": "Product", "offers": {"@type": "Offer", "price": "12.00", "seller": {"name": "A", "url": "x"}}},
    {"@type": "Product", "offers": {"@type": "Offer", "seller": {"@type": "Store", "name": "A"}}},
    {"@type": "Product", "review": {"@type": "Review"}, "offers": {"@type": "Offer"}},
    {"@type": "Product", "name": None}, {"@type": "Product", "name": ["a"]}, {"@type": "Product", "sku": 12},
    {"@type": "Product", "brand": {"@type": "Brand", "name": "A", "logo": "x"}},
    {"@type": "Product", "@graph": []}, {"@type": "Product", "@reverse": {}}, {"@type": "Product", "a/b": "x"},
    {"@type": "Product", "a:b": "x"}, {"@type": "Product", "offers": "free"},
    [{"@type": "Product"}, {"@type": "Product"}], [{"@type": "Product"}, {"@type": "Review"}],
    [{"@type": "Product"}, {"@type": "WebPage", "mainEntity": {"@type": "Product"}}],
    [{"@type": "Product"}, {"@type": "WebPage", "about": {"offers": {"price": "1"}}}],
    [{"@type": "Product"}, {"@type": "WebPage", "x": {"@type": "schema:Offer"}}],
    [{"@type": "Product"}, {"@type": "WebPage", "x": {"@context": SCHEMA}}],
    [{"@type": "Product"}, {"@type": "WebPage", "x": {"@id": "#p"}}],
    [{"@type": "Product"}, {"@type": "WebPage", "x": {"s:y": 1}}],
    [{"@type": "Product"}, 5], [[{"@type": "Product"}]],
    [{"@type": "Product"}, {"@context": SCHEMA + "/", "@type": "WebSite"}],
    [{"@type": "Product"}, {"@context": {"price": "x"}, "@type": "WebSite"}],
    [{"@type": "Product"}, {"@context": [SCHEMA], "@type": "Organization"}],
    {"@type": "Product", "offers": {"@type": "Offer", "sku": 12}},
    {"@type": "Product", "offers": {"@type": "Offer", "availability": ["InStock"]}},
    {"@type": "Product", "offers": {"@type": "Offer", "url": {"a": "b"}}},
    {"@type": "Product", "offers": {"@type": "Offer", "priceCurrency": None}},
    {"@type": "Product", "offers": {"@type": "Offer", "itemCondition": True}}])
def test_aegis_r2_anything_outside_the_canonical_shape_is_ambiguous(obj):
    assert _reviewed(_ld_reasons(obj))


def test_aegis_r2_the_canonical_shape_is_read():
    canonical = [
        {"@context": SCHEMA, "@type": "Product", "name": "Plush Cat Bed", "sku": "SKU-HFCB-10", "image": ["a", "b"],
         "brand": {"@type": "Brand", "name": "Acme"}, "gtin13": "0001",
         "offers": {"@type": "Offer", "sku": "SKU-HFCB-10", "price": "12.00", "priceCurrency": "USD",
                    "availability": SCHEMA + "/InStock", "url": "https://shop-abc.test/p", "itemCondition": "NewCondition",
                    "priceValidUntil": "2026-12-31", "seller": {"@type": "Organization", "name": "Acme"}}},
        {"@context": "http://schema.org", "@type": "WebSite", "name": "Acme", "url": "https://shop-abc.test/"},
        [{"@type": "Organization", "name": "Acme", "address": {"@type": "PostalAddress", "streetAddress": "1 Main"}},
         {"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Home"}]}]]
    assert _ld_reasons(*canonical)[0] == ALL_MATCH
    canonical[0]["offers"]["price"] = "13.00"
    assert _ld_reasons(*canonical)[1]["price"] == "structured_data_conflict"


# ---------------------------------------------------------------- AEGIS round 3 (d04dc2c1)
def _offer(sku=None, price="12.00", **kw):
    o = {"@type": "Offer", "price": price, "priceCurrency": "USD", "availability": "InStock", **kw}
    if sku is not None:
        o["sku"] = sku
    return o


def _with_offers(offers, f=None, p=None):
    f = f or feed(price="12.00 USD")
    p = p or page(price_texts=["$12.00"])
    p = dict(p, structured_data=[ld({"@type": "Product", "offers": offers})])
    return one(f, p)


def test_aegis_r3_a_single_sku_less_offer_is_the_items_offer():
    assert _with_offers(_offer())[0] == ALL_MATCH
    assert _with_offers([_offer(price="99.00")])[1]["price"] == "structured_data_conflict"
    assert _with_offers([_offer(availability="OutOfStock")])[1]["availability"] == "structured_data_conflict"


@pytest.mark.parametrize("offers", [
    [_offer(sku="SKU-HFCB-10"), _offer(price="99.00")],                 # the hidden sku-less offer of round 3
    [_offer(price="99.00"), _offer(sku="SKU-HFCB-10")],
    [_offer(), _offer(price="99.00")],                                   # two sku-less offers
    [_offer(sku="SKU-HFCB-10"), _offer(sku="SKU-HFCB-10", price="99.00")],
    [_offer(sku="OTHER"), _offer(sku="OTHER-2")]])        # round 4: unknown skus are candidates too
def test_aegis_r3_zero_or_several_candidate_offers_are_ambiguous(offers):
    r = _with_offers(offers)
    assert r[0]["price"] == r[0]["availability"] == "needs_review"
    assert r[1]["price"] == r[1]["availability"] == "structured_data_ambiguous"


def test_aegis_r4_without_variants_an_unknown_sku_is_still_a_candidate():
    """Round 4 ruling replaces round 3's "another sku is not a candidate": with no variants nothing is excluded."""
    r = _with_offers([_offer(sku="SKU-HFCB-10"), _offer(sku="OTHER", price="99.00")])
    assert r[1]["price"] == r[1]["availability"] == "structured_data_ambiguous"
    assert _with_offers([_offer(sku="OTHER")])[0] == ALL_MATCH               # the one candidate is read ...
    assert _with_offers([_offer(sku="OTHER", price="99.00")])[1]["price"] == "structured_data_conflict"   # ... checked


def test_aegis_r3_the_candidate_rule_holds_on_variant_pages_too():
    lg, sg = "SKU-HFCB-LG", "SKU-HFCB-SG"
    vp = vpage()
    vp["variants"][1]["price_texts"] = ["$12.00"]
    f = vfeed(price="12.00 USD")
    assert _with_offers([_offer(sku=sg, price="9.00"), _offer(sku=lg)], f, vp)[0] == ALL_MATCH
    assert _with_offers([_offer()], f, vp)[0] == ALL_MATCH                       # one sku-less candidate is read
    assert _with_offers([_offer(price="99.00")], f, vp)[1]["price"] == "structured_data_conflict"
    for offers in ([_offer(sku=sg), _offer(sku=lg), _offer(price="99.00")], [_offer(sku=sg)], [_offer(), _offer()]):
        r = _with_offers(offers, f, vp)
        assert r[1]["price"] == r[1]["availability"] == "structured_data_ambiguous", offers


def test_aegis_r3_an_aggregate_offer_with_otherwise_allowed_keys_is_ambiguous():
    for kind in ("AggregateOffer", "Demand", "offer", "Offer "):
        r = _with_offers({"@type": kind, "price": "12.00", "priceCurrency": "USD", "availability": "InStock"})
        assert r[1]["price"] == r[1]["availability"] == "structured_data_ambiguous", kind


@pytest.mark.parametrize("image", [5, {"url": "x"}, [1], [{"@type": "ImageObject", "url": "x"}], None, True,
                                   ["a", None]])
def test_aegis_r3_a_product_image_must_be_text_or_a_list_of_text(image):
    obj = {"@type": "Product", "image": image, "offers": _offer()}
    r = one(feed(price="12.00 USD"), page(price_texts=["$12.00"], structured_data=[ld(obj)]))
    assert r[1]["price"] == r[1]["availability"] == "structured_data_ambiguous"
    obj["image"] = ["a", "b"]
    assert one(feed(price="12.00 USD"), page(price_texts=["$12.00"], structured_data=[ld(obj)]))[0] == ALL_MATCH


@pytest.mark.parametrize("value", ["schema:InStock", "InStock ", "https://schema.org/https://schema.org/InStock",
                                   "https://schema.org:443/InStock", "HTTPS://schema.org/InStock", "instock",
                                   "https://example.test/InStock"])
def test_aegis_r3_only_the_bare_name_and_the_http_s_url_forms_of_availability_are_read(value):
    v, r = _with_offers(_offer(availability=value))
    assert (v["availability"], r["availability"]) == ("needs_review", "structured_data_ambiguous")
    assert v["price"] == "match"
    for ok in ("InStock", "https://schema.org/InStock", "http://schema.org/InStock"):
        assert _with_offers(_offer(availability=ok))[0] == ALL_MATCH


# ---------------------------------------------------------------- AEGIS round 4 (80e0be17): decoy offers
GOOD = {"@type": "Offer", "price": "12.00", "priceCurrency": "USD", "availability": SCHEMA + "/InStock"}
BAD = {"@type": "Offer", "price": "99.00", "priceCurrency": "USD", "availability": SCHEMA + "/OutOfStock"}


def _decoy_var(vid, sku, price="$12.00"):
    return {"variant_id": vid, "sku": sku, "label": "Large", "price_texts": [price], "availability_text": "In stock",
            "image_url": None}


def _decoy(offers, variants=()):
    p = page(price_texts=["$12.00"], variants=list(variants), structured_data=[ld(
        {"@context": SCHEMA, "@type": "Product", "name": "Heated Fleece Cat Bed", "offers": offers})])
    return one(feed(id="SKU1", price="12.00 USD"), p)


DECOYS = {   # repro_candidate_decoys.py, each case: the visible page agrees; a 99.00 / OutOfStock offer must be seen
    "a_variant_offer_tagged_feed_id": ([dict(GOOD, sku="VSKU-1"), dict(BAD, sku="SKU1")],
                                       [_decoy_var("SKU1", "VSKU-1"), _decoy_var("v2", "VSKU-2", "$9.00")]),
    "b_variant_empty_sku_feed_id": ([GOOD, dict(BAD, sku="SKU1")],
                                    [_decoy_var("SKU1", ""), _decoy_var("v2", "VSKU-2", "$9.00")]),
    "c_skuless_plus_empty_sku": ([GOOD, dict(BAD, sku="")], []),
    "d_exact_plus_case_variant": ([dict(GOOD, sku="SKU1"), dict(BAD, sku="sku1")], []),
    "control_exact_sku_twice": ([dict(GOOD, sku="SKU1"), dict(BAD, sku="SKU1")], []),
}


@pytest.mark.parametrize("name", sorted(DECOYS))
def test_aegis_r4_repro_decoy_offers_are_never_silently_skipped(name):
    offers, variants = DECOYS[name]
    v, r = _decoy(offers, variants)
    assert v["price"] == v["availability"] == "needs_review"
    assert r["price"] == r["availability"] == "structured_data_ambiguous"


@pytest.mark.parametrize("lookalike", ["vsku-2", "VSKU-2 ", " VSKU-2", "VSKU-2\u200b", "VSKU\u20112", "\uff36SKU-2",
                                       "VSKU-2\n"])
def test_aegis_r4_only_a_byte_exact_other_variant_sku_is_excluded(lookalike):
    """Kills casefold and strip mutants: a look-alike of another variant's sku is a candidate, so it is ambiguous."""
    variants = [_decoy_var("SKU1", "VSKU-1"), _decoy_var("v2", "VSKU-2", "$9.00")]
    exact = _decoy([dict(GOOD, sku="VSKU-1"), dict(BAD, sku="VSKU-2")], variants)
    assert exact[0] == ALL_MATCH                                     # the other variant's offer is excluded
    v, r = _decoy([dict(GOOD, sku="VSKU-1"), dict(BAD, sku=lookalike)], variants)
    assert r["price"] == r["availability"] == "structured_data_ambiguous"


def test_aegis_r4_the_matched_variants_own_sku_or_the_feed_id_is_never_excluded():
    """A sku that is both another variant's and the item's own is not positively another item; the feed id is never
    another variant's sku (that page is variant_ambiguous), so an offer tagged with it stays a candidate."""
    variants = [_decoy_var("SKU1", "VSKU-1"), _decoy_var("v2", "VSKU-1", "$9.00")]
    assert _decoy([dict(BAD, sku="VSKU-1")], variants)[1]["price"] == "structured_data_conflict"
    variants = [_decoy_var("SKU1", "VSKU-1"), _decoy_var("v2", "VSKU-2", "$9.00")]
    assert _decoy([dict(BAD, sku="SKU1")], variants)[1]["price"] == "structured_data_conflict"   # the feed id: read


def test_aegis_r4_offers_null_is_ambiguous():
    r = _with_offers(None)
    assert r[1]["price"] == r[1]["availability"] == "structured_data_ambiguous"
    assert one(feed(price="12.00 USD"), page(price_texts=["$12.00"], structured_data=[ld(
        {"@type": "Product"})]))[0] == ALL_MATCH                   # no offers key at all: nothing to cross-check
