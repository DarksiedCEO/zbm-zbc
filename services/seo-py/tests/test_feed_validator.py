"""SEO-C1 shopping feed validator: unit rules, must-nevers, hostile input, and certification against the shared MVP
fixture pool (seo_c1, 24 stores and about 600 products per seed). The key is the generator's planted answer; this
test never imports the pool's oracle."""

import copy
import re
import sys
from pathlib import Path

import pytest

import feed_validator as fv

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
AS_OF = "2026-11-29T08:00:00Z"


def row(**kw):
    base = {"id": "SKU-ONE", "title": "Fixture Cat Sweater", "description": "A fixture product.",
            "link": "https://shop.example.com/products/sweater", "image_link": "https://cdn.example.com/img/sweater",
            "availability": "in_stock", "price": "19.99 USD", "brand": "Fixture Brand", "gtin": "036000291452",
            "google_product_category": "Animals & Pet Supplies > Pet Supplies", "shipping": ["US:::4.99 USD"]}
    for k, v in kw.items():
        if v is None:
            base.pop(k, None)
        else:
            base[k] = v
    return base


def variant(offer_id="SKU-ONE", **kw):
    v = {"offer_id": offer_id, "price": "19.99", "barcode": "036000291452", "inventory_quantity": 5,
         "inventory_policy": "deny", "inventory_tracked": True}
    v.update(kw)
    return v


def store(rows=None, products=None, **kw):
    s = {"as_of": AS_OF, "target_country": "US", "currency": "USD", "account_shipping": False,
         "catalog": {"status": "ok", "currency": kw.get("currency", "USD"),
                     "products": products if products is not None else
                     [{"product_id": "p1", "condition": "new", "variants": [variant()]}]},
         "diagnostics": None, "rows": rows if rows is not None else [row()]}
    s.update(kw)
    return s


def one(store_kw=None, products=None, **kw):
    return fv.validate(store([row(**kw)], products, **(store_kw or {}))).products[0]


def codes(p):
    return ({f.code for f in p.errors}, {f.code for f in p.reviews}, {f.code for f in p.notices})


def apparel(**kw):
    base = dict(google_product_category="Apparel & Accessories > Clothing > Shirts & Tops", color="Black", size="M",
                gender="female", age_group="adult")
    base.update(kw)
    return base


# ---------------------------------------------------------------- the valid control and valid-but-unusual values
def test_the_control_passes():
    p = one()
    assert (p.verdict, codes(p)) == ("pass", (set(), set(), set()))


@pytest.mark.parametrize("gtin", ["96385074", "036000291452", "4006381333931", "10036000291459", "9780306406157",
                                  "  036000291452  "])
def test_gtin_8_12_13_14_and_isbn_with_a_correct_check_digit_pass(gtin):
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    assert one(products=products, gtin=gtin).verdict == "pass"


def test_identifier_exists_no_without_gtin_or_mpn_passes_when_the_brand_is_given():
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    assert one(products=products, gtin=None, identifier_exists="no").verdict == "pass"


def test_an_mpn_without_a_gtin_passes():
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    assert one(products=products, gtin=None, mpn="MPN-77").verdict == "pass"


@pytest.mark.parametrize("price, catalog", [("19.99 USD", "19.99"), ("19 USD", "19.00"), ("19.9 USD", "19.90")])
def test_prices_with_a_trailing_code_pass(price, catalog):
    products = [{"product_id": "p1", "variants": [variant(price=catalog)]}]
    assert one(products=products, price=price).verdict == "pass"


def test_used_goods_skip_the_new_product_identifier_rules():
    products = [{"product_id": "p1", "condition": "used", "variants": [variant(barcode="")]}]
    assert one(products=products, condition="used", gtin=None, brand=None).verdict == "pass"


# ---------------------------------------------------------------- GTIN
@pytest.mark.parametrize("gtin, code", [
    ("036000291453", "gtin_check_digit"), ("96385075", "gtin_check_digit"), ("10036000291458", "gtin_check_digit"),
    ("03600029145", "gtin_length"), ("123456789", "gtin_length"), ("036000291452000", "gtin_length"),
    ("N/A", "gtin_not_numeric"), ("UPC036000291452", "gtin_not_numeric"),
    ("2000000000008", "gtin_restricted_prefix"), ("200000000004", "gtin_restricted_prefix"),
    ("400000000008", "gtin_restricted_prefix"), ("9800000000007", "gtin_coupon_prefix"),
    ("9900000000004", "gtin_coupon_prefix")])
def test_gtin_errors(gtin, code):
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    p = one(products=products, gtin=gtin)
    assert p.verdict == "error" and code in codes(p)[0]


@pytest.mark.parametrize("gtin", ["500000000005", "00000017", "20000004", "92000000000001", "12000000000005", "0500000000005"])
def test_unverified_gtin_prefixes_are_reviewed_never_errors(gtin):
    assert fv._gs1_check_ok(gtin)
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    p = one(products=products, gtin=gtin)
    assert (p.verdict, codes(p)[1]) == ("needs_review", {"gtin_prefix_unverified"})


@pytest.mark.parametrize("gtin", ["0-36000-29145-2", "036000 291452"])
def test_a_gtin_with_dashes_or_spaces_is_a_formatting_review(gtin):
    p = one(gtin=gtin)
    assert (p.verdict, codes(p)[1]) == ("needs_review", {"gtin_formatting"})


def test_a_dashed_gtin_with_a_wrong_check_digit_is_still_an_error():
    p = one(gtin="0-36000-29145-3")
    assert p.verdict == "error" and "gtin_check_digit" in codes(p)[0]


def test_feed_gtin_and_catalog_barcode():
    p = one(products=[{"product_id": "p1", "variants": [variant(barcode="4006381333931")]}])
    assert codes(p)[1] == {"gtin_catalog_differs"}
    same = one(products=[{"product_id": "p1", "variants": [variant(barcode="0036000291452")]}])   # GTIN-13 form
    assert same.verdict == "pass"
    missing = one(gtin=None, mpn="M1")
    assert codes(missing)[1] == {"gtin_in_catalog_not_in_feed"}
    junk = one(products=[{"product_id": "p1", "variants": [variant(barcode="SHOPIFY-123")]}])
    assert junk.verdict == "pass"                    # a barcode that is not a valid GTIN is not used


@pytest.mark.parametrize("n", range(1, 15))
def test_an_all_zero_gtin_is_invalid_at_any_length(n):
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    assert codes(one(products=products, gtin="0" * n))[0] == {"gtin_invalid"}


def _equivalent_forms(g):
    g14 = g.zfill(14)
    return [g14[14 - n:] for n in (8, 12, 13, 14) if set(g14[:14 - n]) <= {"0"}]


def test_one_gtin_gets_one_verdict_at_every_written_length():
    """AEGIS C1 round 1: the prefix rules read the GTIN-14 form, so a GTIN-12 and its GTIN-13 and GTIN-14 forms
    (and a GTIN-8 written with leading zeros) are judged alike. Every pool GTIN, every equivalent length."""
    seen = 0
    for seed in ("dev-a", "dev-b", "dev-c"):
        for s in _pool().generate(seed)[0]:
            for r in s["rows"]:
                g = r.get("gtin", "")
                if not (g.isdigit() and len(g) in (8, 12, 13, 14)):
                    continue
                forms = _equivalent_forms(g)
                verdicts = {(tuple(e), tuple(v)) for e, v in (fv._gtin_rules(f) for f in forms)}
                assert len(verdicts) == 1, (g, forms, verdicts)
                seen += len(forms) > 1
    assert seen > 500
    for g in ("200000000004", "500000000005", "96385074", "20000004", "9800000000007", "036000291452"):
        forms = _equivalent_forms(g)
        assert len(forms) >= 2
        assert len({tuple(map(frozenset, codes(one(products=[{"product_id": "p1", "variants": [variant(barcode="")]}],
                                                   gtin=f)))) for f in forms}) == 1, g


@pytest.mark.parametrize("gtin, extra_errors, extra_reviews", [
    ("978-0-306-40615-7", set(), {"gtin_formatting"}), ("978 0306406157", set(), {"gtin_formatting"}),
    ("09780306406157", set(), set()), ("0306406152", {"gtin_length"}, set()),
    ("0-306-40615-2", {"gtin_length"}, {"gtin_formatting"}), ("080442957X", {"gtin_not_numeric"}, set()),
    ("080442957x", {"gtin_not_numeric"}, set()), ("\uff19780306406157", set(), {"nonstandard_characters"})])
def test_a_possible_book_without_a_brand_is_never_brand_missing(gtin, extra_errors, extra_reviews):
    """AEGIS C1 round 2: the book test reads the digits after spaces and hyphens are removed, ISBN-10 included;
    an unreadable gtin might be a book too."""
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    p = one(products=products, gtin=gtin, brand=None)
    assert codes(p)[0] == extra_errors and codes(p)[1] == {"brand_unverified"} | extra_reviews
    q = one(products=products, gtin=gtin, brand=None, identifier_exists="Yes")      # an unreadable flag: still a review
    assert "brand_missing" not in codes(q)[0] and "brand_unverified" in codes(q)[1]


def test_a_non_book_without_a_brand_is_still_brand_missing():
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    for gtin in ("978-0-306-40615-8", "0306406153", "4006381333931"):        # bad ISBN check digits; not a book
        assert "brand_missing" in codes(one(products=products, gtin=gtin, brand=None))[0], gtin


def test_a_coupon_or_restricted_prefix_after_a_nonzero_indicator_is_a_review():
    for gtin in ("19800000000004", "19900000000001", "12000000000005"):
        assert fv._gs1_check_ok(gtin)
        p = one(products=[{"product_id": "p1", "variants": [variant(barcode="")]}], gtin=gtin)
        assert (p.verdict, codes(p)[0], codes(p)[1]) == ("needs_review", set(), {"gtin_prefix_unverified"}), gtin


def test_isbn_without_a_brand_is_reviewed():
    products = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    p = one(products=products, gtin="9780306406157", brand=None)
    assert (p.verdict, codes(p)[1]) == ("needs_review", {"brand_unverified"})
    assert codes(one(products=products, gtin="4006381333931", brand=None))[0] == {"brand_missing"}


# ---------------------------------------------------------------- price and currency
@pytest.mark.parametrize("price", ["19.99USD", "USD 19.99", "19.99", "$19.99", "1,299.00 USD", "19,99 USD",
                                   "19.999 USD", "-19.99 USD", "19.99 usd", "19.99  USD", "0.00 USD", "19.99 $"])
def test_formatting_only_price_differences_are_reviewed_never_errors(price):
    p = one(price=price)
    assert (p.verdict, codes(p)[0], codes(p)[1]) == ("needs_review", set(), {"price_format_unverified"})


@pytest.mark.parametrize("price, code", [("19.99 US$", "price_currency_invalid"), ("19.99 dollars", "price_currency_invalid"),
                                         ("19.99 USDD", "price_currency_invalid"), ("call for price", "price_amount_invalid"),
                                         ("TBD", "price_amount_invalid"), ("9.99.99 USD", "price_amount_invalid"),
                                         ("free", "price_amount_invalid")])
def test_price_errors(price, code):
    p = one(price=price)
    assert p.verdict == "error" and codes(p)[0] == {code}


def test_currency_codes():
    assert codes(one(price="19.99 QQQ"))[1] == {"currency_unrecognized"}
    assert codes(one(price="19.99 EUR", shipping=["US:::4.99 EUR"]))[1] == \
        {"currency_not_target", "currency_country_unverified"}


def test_currency_against_the_target_country():
    ca = {"target_country": "CA", "currency": "USD"}       # a USD store selling into Canada
    assert codes(one(ca, shipping=["CA:::4.99 USD"]))[1] == {"currency_country_unverified"}
    nz = {"target_country": "NZ", "currency": "NZD"}       # not in the table: review
    p = one(nz, [{"product_id": "p1", "variants": [variant()]}], price="19.99 NZD", shipping=["NZ:::4.99 NZD"])
    assert "currency_country_unverified" in codes(p)[1] and p.verdict == "needs_review"
    assert codes(one(shipping=["US:::4.99 EUR"]))[1] == {"shipping_currency_unverified"}
    p = one(sale_price="14.99 EUR", products=[{"product_id": "p1", "variants": [variant(price="19.99")]}])
    assert ("currency_country_unverified", "sale_price") in {(f.code, f.attribute) for f in p.reviews}
    assert ("currency_country_unverified", "price") not in {(f.code, f.attribute) for f in p.reviews}


def test_shipping_only_for_other_countries_does_not_count():
    assert codes(one(shipping=["CA:::4.99 USD"]))[0] == {"shipping_missing"}
    assert codes(one({"account_shipping": None}, shipping=["CA:::4.99 USD"]))[1] == {"shipping_unconfirmed"}
    assert one({"account_shipping": True}, shipping=["CA:::4.99 USD"]).verdict == "pass"
    assert one(shipping=["CA:::4.99 USD", "US:::4.99 USD"]).verdict == "pass"
    p = one(shipping=["\uff35S:::4.99 USD"])               # unreadable: may be the target, never a hard miss
    assert "shipping_missing" not in codes(p)[0] and p.verdict == "needs_review"


def test_price_mismatch_with_the_catalog():
    p = one(price="24.99 USD")
    assert codes(p)[0] == {"price_mismatch"}


# ---------------------------------------------------------------- sale price and time as an input
WINDOW = "2026-11-20T00:00:00Z/2026-12-05T00:00:00Z"


def sale_case(window, catalog="14.99", as_of=AS_OF, sale="14.99 USD"):
    kw = {"sale_price": sale}
    if window is not None:
        kw["sale_price_effective_date"] = window
    products = [{"product_id": "p1", "variants": [variant(price=catalog)]}]
    return one({"as_of": as_of}, products, **kw)


def test_an_active_sale_must_match_the_store_price():
    assert sale_case(WINDOW).verdict == "pass"
    assert codes(sale_case(WINDOW, catalog="19.99"))[0] == {"price_mismatch"}
    assert sale_case(None).verdict == "pass"                         # no window: the sale applies


@pytest.mark.parametrize("window", ["2026-10-01T00:00:00Z/2026-10-31T00:00:00Z",
                                    "2026-12-01T00:00:00Z/2026-12-31T00:00:00Z"])
def test_a_sale_in_the_past_or_future_is_a_notice_and_the_regular_price_applies(window):
    p = sale_case(window, catalog="19.99")
    assert (p.verdict, codes(p)) == ("pass", (set(), set(), {"sale_not_active"}))


def test_the_same_feed_judged_at_another_time():
    assert sale_case(WINDOW, catalog="14.99", as_of="2027-01-01T00:00:00Z").verdict == "error"
    assert sale_case(WINDOW, catalog="19.99", as_of="2027-01-01T00:00:00Z").verdict == "pass"


@pytest.mark.parametrize("window", ["2026-11-20T00:00:00Z/2026-11-29T08:00:00Z",
                                    "2026-11-29T08:00:00Z/2026-12-05T00:00:00Z",
                                    "2026-11-20T00:00:00-08:00/2026-11-29T00:00:00-08:00",
                                    "2026-11-20T00:00:00+0100/2026-11-29T09:00:00+0100"])
def test_as_of_exactly_on_a_window_end_is_reviewed(window):
    assert codes(sale_case(window))[1] == {"sale_window_boundary"}


@pytest.mark.parametrize("window", ["2026-11-01/2026-12-01", "2026-11-01T00:00/2026-12-01T00:00",
                                    "2026-11-20T00:00:00.500Z/2026-12-05T00:00:00Z",
                                    "2026-11-20T00:00:00+05/2026-12-05T00:00:00+05", "2026-11-20 00:00/2026-12-05",
                                    "2026-11-20T23:59:60Z/2026-12-05T00:00:00Z",
                                    "2026-11-20T24:00:00Z/2026-12-05T00:00:00Z",
                                    "2026-11-01T25:00:00Z/2026-12-01T00:00:00Z",
                                    "2026-11-01T00:00:00+24:00/2026-12-01T00:00:00Z",
                                    "2026-12-31T00:00:00Z/2026-12-01T00:00:00Z"])
def test_unsettled_windows_are_reviewed(window):
    p = sale_case(window)
    assert (p.verdict, codes(p)[1]) == ("needs_review", {"sale_window_unverified"})


@pytest.mark.parametrize("window", ["next week", "2026-11-31T00:00:00Z/2026-12-31T00:00:00Z", "a/b/c",
                                    "2026-02-29T00:00:00Z/2026-12-31T00:00:00Z", "2026-11-01Tnoon/2026-12-01",
                                    "1 Nov 2026/2026-12-01T00:00:00Z"])
def test_unreadable_windows_are_errors(window):
    assert "sale_price_effective_date_invalid" in codes(sale_case(window))[0]


@pytest.mark.parametrize("edge", ["9999-12-31T23:59:59-23:59", "0001-01-01T00:00:00+23:59", "9999-12-31T23:59-0100",
                                  "0001-01-01T00:30+01"])
def test_a_date_that_overflows_in_utc_is_a_review_for_that_row_only(edge):
    """AEGIS C1 round 3: normalizing to UTC overflowed and refused the whole store."""
    rows = [row(id="R1", sale_price="14.99 USD", sale_price_effective_date=f"{edge}/2026-12-05T00:00:00Z"),
            row(id="R2", sale_price="14.99 USD", sale_price_effective_date=f"2026-11-01T00:00:00Z/{edge}"),
            row(id="R3", availability="preorder", availability_date=edge),
            row(id="R4", availability="backorder", availability_date=edge),
            row(id="R5")]
    products = [{"product_id": f"p{n}", "variants": [variant(f"R{n}")]} for n in range(1, 6)]
    rep = fv.validate(store(rows, products))
    assert [codes(p)[1] for p in rep.products] == [{"sale_window_unverified"}] * 2 + \
        [{"availability_date_unverified"}] * 2 + [set()]
    assert [p.verdict for p in rep.products] == ["needs_review"] * 4 + ["pass"]
    assert all(not codes(p)[0] for p in rep.products)
    assert fv._parse_datetime(edge) is None


def test_sale_price_rules():
    assert codes(sale_case(None, sale="on sale"))[0] == {"sale_price_invalid"}
    p = sale_case("2026-10-01T00:00:00Z/2026-10-31T00:00:00Z", catalog="19.99", sale="24.99 USD")
    assert codes(p) == (set(), {"sale_price_not_lower"}, {"sale_not_active"})


# ---------------------------------------------------------------- availability
@pytest.mark.parametrize("value", ["in stock", "In_Stock", "InStock", "IN-STOCK", "Out Of Stock"])
def test_availability_spelling_variants_are_reviewed(value):
    assert codes(one(availability=value))[1] == {"value_format_unverified"}


@pytest.mark.parametrize("value", ["available", "yes", "limited", "sold", "in_stocks"])
def test_availability_outside_the_enum_is_an_error(value):
    assert codes(one(availability=value))[0] == {"availability_invalid"}


def test_availability_dates_and_stock():
    assert codes(one(availability="preorder"))[0] == {"availability_date_missing"}
    assert one(availability="preorder", availability_date="2026-12-15T00:00:00Z").verdict == "pass"
    assert codes(one(availability="backorder"))[1] == {"availability_date_unverified"}
    assert codes(one(availability="backorder", availability_date="2026-12-15"))[1] == {"availability_date_unverified"}
    for av in ("preorder", "backorder"):
        assert codes(one(availability=av, availability_date="2026-11-01T00:00:00Z"))[1] == {"availability_date_past"}
        for odd in ("2026-11-01T00:00:00.5Z", "2026-12-01T23:59:60Z", "2026-12-01T24:00:00Z", "soon"):
            p = one(availability=av, availability_date=odd)
            assert (codes(p)[0], codes(p)[1]) == (set(), {"availability_date_unverified"}), odd
    assert one(availability="preorder", availability_date=AS_OF).verdict == "pass"   # at as_of is not past
    sold_out = [{"product_id": "p1", "variants": [variant(inventory_quantity=0)]}]
    assert codes(one(products=sold_out))[0] == {"availability_mismatch"}
    assert one(products=sold_out, availability="out_of_stock").verdict == "pass"
    oversell = [{"product_id": "p1", "variants": [variant(inventory_quantity=0, inventory_policy="continue")]}]
    assert codes(one(products=oversell))[1] == {"availability_unconfirmed"}
    untracked = [{"product_id": "p1", "variants": [variant(inventory_quantity=0, inventory_tracked=False)]}]
    assert one(products=untracked).verdict == "pass"
    assert codes(one(availability="out_of_stock"))[1] == {"availability_unconfirmed"}


# ---------------------------------------------------------------- links
@pytest.mark.parametrize("url", ["/img/x", "cdn.example.com/img/x", "ftp://cdn.example.com/x", "data:image/png;base64,AA",
                                 "https://cdn.example.com/my photo", "https://cdn.example.com/a<b", "https://",
                                 "https://cdn.example.com/" + "a" * 2000])
def test_image_link_errors(url):
    assert codes(one(image_link=url))[0] == {"image_link_invalid"}


def test_image_link_valid_forms_and_missing():
    assert one(image_link="http://cdn.example.com/img/x").verdict == "pass"
    assert one(image_link="HTTPS://cdn.example.com/img/x%20y?w=1").verdict == "pass"
    assert codes(one(image_link=None))[0] == {"image_link_missing"}
    assert codes(one(image_link="   "))[0] == {"image_link_missing"}
    assert codes(one(link="shop.example.com/x"))[0] == {"link_invalid"}


# ---------------------------------------------------------------- shipping
def test_shipping_rules():
    assert codes(one(shipping=None))[0] == {"shipping_missing"}
    assert one({"account_shipping": True}, shipping=None).verdict == "pass"
    assert codes(one({"account_shipping": None}, shipping=None))[1] == {"shipping_unconfirmed"}
    assert codes(one({"target_country": "CA", "currency": "CAD"},
                     [{"product_id": "p1", "variants": [variant()]}], shipping=None, price="19.99 CAD"))[1] == \
        {"shipping_requirement_unverified"}
    assert one(shipping="US:CA:Ground:0.00 USD").verdict == "pass"
    for bad in ("US::Ground", "US:::five USD", "US:::"):
        assert codes(one(shipping=[bad]))[0] == {"shipping_invalid"}, bad
    for bad in ("USA:::4.99 USD", "1:::4.99 USD"):        # not for the target country either
        assert codes(one(shipping=[bad]))[0] == {"shipping_invalid", "shipping_missing"}, bad
    for unsure in ("us:::4.99 USD", "US:::4.99USD", "US:CA:Ground:4.99 USD:1:3", "ZZ:::4.99 USD"):
        assert codes(one(shipping=[unsure]))[1] == {"shipping_format_unverified"}, unsure


# ---------------------------------------------------------------- required attributes by category and type
@pytest.mark.parametrize("drop", ["color", "size", "gender", "age_group"])
def test_apparel_attributes_are_required_in_listed_countries(drop):
    p = one(**apparel(**{drop: None}))
    assert codes(p)[0] == {f"{drop}_missing"}


def test_size_is_only_required_for_clothing_and_shoes():
    assert one(**apparel(google_product_category="Apparel & Accessories > Handbags, Wallets & Cases > Handbags",
                         size=None)).verdict == "pass"
    assert codes(one(**apparel(google_product_category="187", size=None)))[0] == {"size_missing"}
    assert one(**apparel(google_product_category="166", size=None)).verdict == "pass"


def test_apparel_outside_the_country_list_is_reviewed():
    s = {"target_country": "CA", "currency": "CAD"}
    p = one(s, None, price="19.99 CAD", shipping=["CA:::4.99 CAD"], **apparel(color=None))
    assert (p.verdict, codes(p)[1]) == ("needs_review", {"country_requirement_unverified"})


@pytest.mark.parametrize("category", ["Apparel &amp; Accessories > Clothing", "1604 - Apparel & Accessories > Clothing",
                                      "Bekleidung & Accessoires > Bekleidung", "apparel & accessories > clothing",
                                      "Apparel and Accessories > Clothing"])
def test_apparel_text_that_cannot_be_read_exactly_is_reviewed_never_passed(category):
    p = one(**apparel(google_product_category=category, color=None))
    assert (p.verdict, codes(p)[1]) == ("needs_review", {"category_unverified"})


def test_category_unknown():
    assert codes(one(google_product_category=None))[1] == {"category_unverified"}
    assert codes(one(google_product_category="2"))[1] == {"category_unverified"}
    assert one(google_product_category=None, **{k: v for k, v in apparel().items()
                                               if k != "google_product_category"}).verdict == "pass"


def test_enum_values():
    assert codes(one(**apparel(gender="men")))[0] == {"gender_invalid"}
    assert codes(one(**apparel(age_group="teen")))[0] == {"age_group_invalid"}
    assert codes(one(**apparel(gender="Female")))[1] == {"value_format_unverified"}
    assert codes(one(condition="brand new"))[0] == {"condition_invalid"}
    assert codes(one(identifier_exists="maybe"))[0] == {"identifier_exists_invalid"}


def test_identifier_rules():
    no_bar = [{"product_id": "p1", "variants": [variant(barcode="")]}]
    assert codes(one(products=no_bar, gtin=None))[0] == {"identifier_missing"}
    assert codes(one(brand=None))[0] == {"brand_missing"}
    assert codes(one(identifier_exists="no"))[1] == {"identifier_exists_unverified"}
    assert codes(one(products=no_bar, gtin=None, mpn="M1", identifier_exists="no"))[1] == \
        {"identifier_exists_unverified"}
    assert codes(one(products=no_bar, gtin=None, identifier_exists="no", brand=None))[1] == \
        {"identifier_exists_unverified"}
    p = one(products=no_bar, gtin=None, identifier_exists="No")
    assert codes(p) == (set(), {"value_format_unverified", "identifier_exists_unverified"}, set())
    used = [{"product_id": "p1", "condition": "used", "variants": [variant()]}]
    assert codes(one(products=used))[0] == {"condition_missing"}


def test_required_basics():
    for k in ("id", "title", "description", "link", "image_link", "availability", "price"):
        assert f"{k}_missing" in codes(one(**{k: None}))[0], k
        assert f"{k}_missing" in codes(one(**{k: ""}))[0], k
    assert codes(one(title="t" * 151))[0] == {"title_too_long"}
    assert one(title="t" * 150).verdict == "pass"
    assert codes(one(description="d" * 5001))[0] == {"description_too_long"}
    assert codes(one(id="S" * 51))[0] == {"id_too_long"}


def test_duplicate_ids_are_errors_on_both_rows_and_skip_the_catalog():
    rep = fv.validate(store([row(), row(price="99.99 USD")]))
    assert [codes(p)[0] for p in rep.products] == [{"id_duplicate"}, {"id_duplicate"}]


# ---------------------------------------------------------------- variants sharing an item_group_id
def group_store(sizes, group="G1", target="US"):
    rows = [row(id=f"V{n}", item_group_id=group, **apparel(size=sz)) for n, sz in enumerate(sizes)]
    products = [{"product_id": "p1", "variants": [variant(f"V{n}") for n in range(len(sizes))]}]
    return fv.validate(store(rows, products, target_country=target))


def test_variants_sharing_an_item_group_id_pass():
    rep = group_store(["S", "M", "L"])
    assert [p.verdict for p in rep.products] == ["pass"] * 3


def test_variants_with_identical_attributes_are_reviewed():
    rep = group_store(["S", "S", "M"])
    assert [codes(p)[1] for p in rep.products] == [{"variant_attributes_identical"}] * 2 + [set()]


def test_variants_without_an_item_group_id():
    assert [codes(p)[0] for p in group_store(["S", "M"], None).products] == [{"item_group_id_missing"}] * 2


def test_not_in_catalog():
    assert codes(one(id="SKU-OTHER"))[1] == {"not_in_catalog"}


# ---------------------------------------------------------------- Merchant Center diagnostics and dependencies
def diag_ok(*issues):
    return {"status": "ok", "issues": list(issues)}


def test_diagnostics_issues():
    rep = fv.validate(store(diagnostics=diag_ok({"id": "SKU-ONE", "severity": "error", "code": "image_not_crawlable"},
                                                {"id": "SKU-GONE", "severity": "error", "code": "x"})))
    p = rep.products[0]
    assert (rep.status, rep.unmatched_diagnostics, codes(p)[0]) == ("complete", 1, {"mc_reported"})
    assert "image_not_crawlable" in p.errors[0].text
    warn = fv.validate(store(diagnostics=diag_ok({"id": "SKU-ONE", "severity": "warning", "code": "w"})))
    assert (warn.products[0].verdict, codes(warn.products[0])[2]) == ("pass", {"mc_warning"})


@pytest.mark.parametrize("diag", [{"status": "unavailable"}, {"status": "timeout"}, {"status": "error"}])
def test_diagnostics_unavailable_fails_closed(diag):
    rep = fv.validate(store([row(), row(id="SKU-TWO", price="bad")], diagnostics=diag))
    assert (rep.status, rep.reasons) == ("degraded", ("diagnostics_unavailable",))
    assert [p.verdict for p in rep.products] == ["needs_review", "error"]      # errors still reported, nothing passes
    assert all("diagnostics_unavailable" in codes(p)[1] for p in rep.products)


@pytest.mark.parametrize("status", ["unavailable", "timeout", "error"])
def test_catalog_unavailable_fails_closed(status):
    rep = fv.validate(store(catalog={"status": status}, rows=[row(price="99.99 USD")]))
    assert (rep.status, rep.reasons) == ("degraded", ("catalog_unavailable",))
    assert (rep.products[0].verdict, codes(rep.products[0])[1]) == ("needs_review", {"catalog_unavailable"})


def test_no_diagnostics_is_feed_only_and_rows_may_pass():
    rep = fv.validate(store())
    assert (rep.status, rep.products[0].verdict) == ("feed_only", "pass")


@pytest.mark.parametrize("diag", [{"status": "ok"}, {"status": "ok", "issues": [{"id": "x"}]}, {"status": "maybe"},
                                  {"status": "ok", "issues": [{"id": "x", "severity": "fatal", "code": "c"}]},
                                  {"status": "ok", "issues": [{"id": "x", "severity": "error", "code": "Bad Code!"}]},
                                  "unavailable", []])
def test_malformed_diagnostics_refuse(diag):
    with pytest.raises(ValueError):
        fv.validate(store(diagnostics=diag))


# ---------------------------------------------------------------- must-nevers
def test_must_never_an_unverified_rule_is_an_error():
    """Every review code is a review only: no review code is ever an error code, and each UNVERIFIED one is listed."""
    assert not set(fv.REVIEWS) & set(fv.FIXES)
    unverified = {c for c, t in fv.REVIEWS.items() if t.startswith("UNVERIFIED")}
    assert {"price_format_unverified", "currency_unrecognized", "gtin_prefix_unverified", "gtin_formatting",
            "sale_window_boundary", "sale_window_unverified", "value_format_unverified"} <= unverified


def test_must_never_a_degraded_report_passes_a_row():
    rows = [row(id=f"R{n}") for n in range(5)]
    for kw in ({"diagnostics": {"status": "timeout"}}, {"catalog": {"status": "unavailable"}}):
        assert all(p.verdict != "pass" for p in fv.validate(store(rows, **kw)).products)


def test_must_never_an_error_without_a_fix():
    rep = fv.validate(store([row(gtin="1", price="x", availability="z", image_link="/a", shipping=["Q"],
                                 **apparel(color=None, gender="x"))]))
    errs = rep.products[0].errors
    assert len(errs) >= 6 and all(e.text and e.code in fv.FIXES for e in errs)


# ---------------------------------------------------------------- Unicode and hostile input
@pytest.mark.parametrize("field, value", [("gtin", "０３６000291452"), ("gtin", "036000​291452"),
                                          ("availability", "in_stоck"), ("price", "19.99 UЅD"),
                                          ("price", "19٫99 USD"), ("id", "SKU-ONE​"),
                                          ("gtin", "٠٣٦000291452"), ("availability", "in_stock\ud800")])
def test_nonstandard_characters_in_strict_fields_are_reviewed_never_judged(field, value):
    p = one(**{field: value})
    assert "nonstandard_characters" in codes(p)[1]
    assert p.verdict != "pass"
    assert not [f for f in p.errors if f.attribute == field]        # flagged, never judged as written


@pytest.mark.parametrize("title", ["Cat​ Sweater", "Cat\x00Sweater", "Cat \ud83d Sweater", "Cat"])
def test_hidden_characters_in_free_text_are_reviewed(title):
    assert codes(one(title=title))[1] == {"nonstandard_characters"}


def test_ordinary_unicode_in_free_text_passes():
    assert one(title="Café Cat Sweater™", description="Soft\nwarm\tcozy").verdict == "pass"


class Str(str):
    pass


class Dict(dict):
    pass


HOSTILE = [None, [], "x", 1, Dict(store()), {**store(), "extra": 1}, {k: v for k, v in store().items() if k != "rows"},
           store(as_of="2026-11-29"), store(as_of="2026-11-29T08:00:00"), store(as_of=Str(AS_OF)),
           store(as_of="2026-13-01T00:00:00Z"), store(target_country="usa"), store(currency="QQQ"),
           store(account_shipping=0), store(account_shipping="no"), store(rows={}), store(rows=[1]),
           store(rows=[{"id": 1}]), store(rows=[{"id": True}]), store(rows=[{"price": 19.99}]),
           store(rows=[{1: "x"}]), store(rows=[{"id": Str("x")}]), store(rows=[{"shipping": [1]}]),
           store(rows=[{"title": "x" * (fv.MAX_VALUE + 1)}]), store(rows=[{}] * (fv.MAX_ROWS + 1)),
           store(rows=[{f"k{n}": "v" for n in range(fv.MAX_FIELDS + 1)}]),
           store(catalog=None), store(catalog={"status": "ok"}), store(catalog={"status": "down"}),
           store(catalog={"status": "ok", "currency": "EUR", "products": []}),
           store(products=[{"product_id": "p1", "variants": [variant(), variant()]}]),
           store(products=[{"product_id": "p1", "variants": []}]),
           store(products=[{"product_id": "p1", "variants": [variant(price=19.99)]}]),
           store(products=[{"product_id": "p1", "variants": [variant(price="$19.99")]}]),
           store(products=[{"product_id": "p1", "variants": [variant(inventory_quantity=True)]}]),
           store(products=[{"product_id": "p1", "variants": [variant(inventory_quantity=5.0)]}]),
           store(products=[{"product_id": "p1", "variants": [variant(inventory_tracked=1)]}]),
           store(products=[{"product_id": "p1", "variants": [variant(inventory_policy="sometimes")]}]),
           store(products=[{"product_id": "p1", "condition": "mint", "variants": [variant()]}]),
           store(products=[{"product_id": "p1", "variants": [variant()]}, {"product_id": "p1", "variants": [variant("B")]}])]


@pytest.mark.parametrize("bad", HOSTILE)
def test_malformed_input_raises_value_error_only(bad):
    with pytest.raises(ValueError):
        fv.validate(bad)


def test_a_hostile_object_inside_raises_value_error_only():
    class Boom(dict):
        def items(self):
            raise RuntimeError("boom")
    deep = []
    for _ in range(100_000):
        deep = [deep]
    for bad in (store(rows=[Boom(row())]), store(rows=deep), store(diagnostics={"status": "ok", "issues": deep})):
        with pytest.raises(ValueError):
            fv.validate(bad)


def test_an_unforeseen_internal_error_is_refused_as_value_error(monkeypatch):
    def boom(_rows):
        raise RuntimeError("unforeseen")
    monkeypatch.setattr(fv, "_read_rows", boom)
    with pytest.raises(ValueError):
        fv.validate(store())
    monkeypatch.setattr(fv, "_parse_tsv", boom)
    with pytest.raises(ValueError):
        fv.parse_tsv("id\nA\n")


def test_the_callers_input_is_never_mutated_and_the_result_is_deterministic():
    s = store([row(), row(id="SKU-TWO", shipping="US:::1.00 USD"), row(id="", title="  ")],
              diagnostics=diag_ok({"id": "SKU-ONE", "severity": "warning", "code": "w"}))
    before = copy.deepcopy(s)
    first = fv.validate(s)
    assert s == before and fv.validate(s) == first


def test_pure_no_clock_network_or_randomness():
    src = Path(fv.__file__).read_text(encoding="utf-8")
    for banned in ("import time", "import random", "import socket", "urllib", "http.client", "datetime.now",
                   "datetime.utcnow", "date.today", "open(", "os.environ"):
        assert banned not in src, banned


# ---------------------------------------------------------------- TSV
def test_parse_tsv():
    text = "id\ttitle\tprice\tshipping\tshipping\r\nA\tCat\t1.00 USD\tUS:::1.00 USD\t\nB\tDog\t2.00 USD\t\t\n"
    assert fv.parse_tsv(text) == [{"id": "A", "title": "Cat", "price": "1.00 USD", "shipping": ["US:::1.00 USD"]},
                                  {"id": "B", "title": "Dog", "price": "2.00 USD"}]
    for bad in ("", "id\tid\nA\tB\n", "id\ttitle\nA\n", "\ttitle\nA\tB\n", None, Str("id\nA")):
        with pytest.raises(ValueError):
            fv.parse_tsv(bad)


def test_parse_tsv_strips_exactly_one_byte_order_mark():
    assert fv.parse_tsv("\ufeffid\ttitle\nA\tCat\n") == [{"id": "A", "title": "Cat"}]
    rows = fv.parse_tsv("\ufeff\ufeffid\nA\n")         # a second mark is part of the header name: not trimmed
    assert list(rows[0]) == ["\ufeffid"]


def test_a_tsv_feed_validates():
    rows = fv.parse_tsv("\t".join(row()) + "\n" + "\t".join(
        v if isinstance(v, str) else v[0] for v in row().values()) + "\n")
    assert fv.validate(store(rows)).products[0].verdict == "pass"


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import feed_products
    return feed_products


def _as_key(rep):
    return {"store_id": rep.store_id, "status": rep.status, "reasons": list(rep.reasons),
            "unmatched_diagnostics": rep.unmatched_diagnostics,
            "products": [{"row": p.row, "verdict": p.verdict, "errors": sorted({f.code for f in p.errors}),
                          "reviews": sorted({f.code for f in p.reviews}), "notices": sorted({f.code for f in p.notices})}
                         for p in rep.products]}


def _grade(seed, validate=fv.validate):
    subjects, key = _pool().generate(seed)
    assert [k["store_id"] for k in key] == [s["store_id"] for s in subjects]
    wrong, n, planted, found, valid, false_errors = [], 0, 0, 0, 0, 0
    for s, k in zip(subjects, key):
        got = _as_key(validate(s))
        if {f: got[f] for f in got if f != "products"} != {f: k[f] for f in k if f != "products"}:
            wrong.append((k["store_id"], "store fields"))
        assert len(got["products"]) == len(k["products"])
        for g, w in zip(got["products"], k["products"]):
            n += 1
            planted += len(w["errors"])
            found += len(set(w["errors"]) & set(g["errors"]))
            if not w["errors"]:
                valid += 1
                false_errors += bool(g["errors"])
            if g != w:
                wrong.append((w, g))
    return n, wrong, (planted, found, valid, false_errors)


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "c1-cert-1", "c1-cert-2", "c1-cert-3"])
def test_certification_on_the_shared_c1_pool(seed):
    n, wrong, (planted, found, valid, false_errors) = _grade(seed)
    assert n >= 500
    assert wrong == [], wrong[:3]
    assert found == planted and false_errors == 0 and valid > 300


def test_the_grader_notices_a_missed_error_and_a_false_error():
    def drops_errors(s):
        rep = fv.validate(s)
        p = rep.products[0]
        return fv.FeedReport(rep.store_id, rep.status, rep.reasons, rep.unmatched_diagnostics,
                             (fv.ProductResult(p.row, p.offer_id, "pass", (), p.reviews, p.notices),) + rep.products[1:])
    assert _grade("dev-a", drops_errors)[1]

    def adds_error(s):
        rep = fv.validate(s)
        p = rep.products[-1]
        extra = fv.Finding("price_mismatch", "price", "x")
        return fv.FeedReport(rep.store_id, rep.status, rep.reasons, rep.unmatched_diagnostics,
                             rep.products[:-1] + (fv.ProductResult(p.row, p.offer_id, "error", p.errors + (extra,),
                                                                   p.reviews, p.notices),))
    assert _grade("dev-a", adds_error)[1]


def test_the_agent_never_reads_the_oracle_or_answer_fields():
    src = Path(fv.__file__).read_text(encoding="utf-8")
    assert "oracle" not in src and "poolgen" not in src
    for word in ("verdict\"]", "\"errors\"", "\"reviews\"", "planted"):
        assert word not in src
    assert re.search(r"^import|^from", src, re.MULTILINE)
