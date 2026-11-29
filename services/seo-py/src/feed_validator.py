"""
SEO-C1 — shopping feed validator (MVP spec v0.1, Commerce). One job: check a store's product feed against the
Google Merchant Center product data specification and the store's own catalog, and list every error with a fix.
Deterministic, standard library only, pure: no network, no clock (``as_of`` is an input), no randomness. Nothing is
fetched or submitted: the input is the feed rows, a read-only catalog snapshot and, optionally, Merchant Center
diagnostics. There is no live wiring.

Every row gets a verdict: ``error`` (at least one error), ``needs_review`` (no error, at least one review: a person
checks) or ``pass``. A rule this module is not certain of (marked UNVERIFIED in ``REVIEWS``) only ever gives a
review, never an error and never a silent pass. Notices (``sale_not_active``, ``mc_warning``) never change a
verdict.

Errors (sourced from the Merchant Center product data specification unless noted):
- required attributes missing (absent, None or blank): id, title, description, link, image_link, availability,
  price; id over 50 characters, title over 150, description over 5000; the same id on two rows;
- link / image_link: not an absolute http(s) URL, a character outside the RFC 3986 URI characters, or over 2000
  characters;
- price: no readable number (``price_amount_invalid``); a number with a currency token that is not a 3-letter code
  (``price_currency_invalid``). ``sale_price`` the same (``sale_price_invalid``). A sale_price_effective_date that
  is not ``start/end``, or an end that is not date-like or not on a real calendar date
  (``sale_price_effective_date_invalid``);
- availability: not one of in_stock, out_of_stock, preorder, backorder in any case/space/underscore form; preorder
  without availability_date;
- GTIN (GS1 General Specifications): not digits; all zeros, at any length (``gtin_invalid``); not 8, 12, 13 or 14
  digits; then, on the GTIN-14 form (zero-padded, so one number gets one verdict at every written length): a
  wrong mod-10 check digit; with indicator 0, a restricted-circulation prefix 02, 04 or 2, or a coupon prefix 98
  or 99, in the 13 digits after the indicator;
- identifiers, for a new product (condition absent or "new") with identifier_exists "yes" or absent: no brand
  (``brand_missing``; never for a possible book, see ``_possible_book``: that is the review ``brand_unverified``),
  neither gtin nor mpn
  (``identifier_missing``);
- condition, gender, age_group, identifier_exists: a value outside the allowed set in any letter case (for
  identifier_exists, "true" and "false" in any case are reviews too);
- apparel (google_product_category under "Apparel & Accessories", or id 166; size also under "> Clothing" /
  "> Shoes", or ids 1604 / 187), when the target country is BR, FR, DE, JP, GB or US: color, gender, age_group (and
  size) missing (a review in any other country); two or more feed rows matched to one catalog product (see
  "catalog" below) without item_group_id, any category, in the same countries (a review elsewhere);
- shipping: no shipping entry for the target country (an entry counts when its country, in any case, is the
  target; an unreadable entry might be, so it counts) while the account has no shipping settings and the target is
  US, GB, DE, FR or JP (``shipping_missing``; entries only for other countries do not count); a shipping value with fewer than 4 ``country:region:service:price`` parts, a country that is not 2 letters, or
  a price with no readable number or a non-code currency token;
- catalog (the spec requires the feed's price and availability to match the product page; the catalog snapshot
  stands in for the page here; only for a row whose id is readable, unique and at most 50 characters, matched to
  a catalog variant's ``offer_id``): the effective price (an active sale price, else the price) is not the
  catalog price (``price_mismatch``; judged only when the price is "<number> <store currency>" with no finding on
  it and any sale price and window are fully readable and not on a boundary); in_stock while the catalog tracks
  the variant at 0 or below with policy "deny" (``availability_mismatch``); a used or refurbished catalog product
  without condition (``condition_missing``);
- a Merchant Center diagnostic of severity "error" on the row's id (``mc_reported``).

Reviews (a person checks): every case in ``REVIEWS``. Among them, on purpose:
- the currency against the target country: a price or sale_price code that is not the target's own currency in
  ``COUNTRY_CURRENCY`` (or any target outside that table) is ``currency_country_unverified``; a shipping price in
  another ISO code than the price is ``shipping_currency_unverified``;
- a preorder or backorder whose availability_date is before ``as_of`` (``availability_date_past``);
- formatting-only differences the spec does not settle: "9.99USD", "USD 9.99", "9.99" with no code, "$9.99",
  "1,299.00 USD", "9,99 EUR", a lowercase code, more than 2 decimals, a minus sign, a zero price; "in stock",
  "In_Stock" or "InStock"; "Female"; "No" or "true" for identifier_exists; a GTIN with spaces or dashes;
- a sale window end in any other date-like form on a real date (date-only, no offset, fractional seconds, an
  hours-only offset such as "+05", second 60, 24:00, an offset past 23:59), an end not after the start, or a window that starts or ends exactly at
  ``as_of`` (whether the ends are inclusive is not settled); an availability_date not in the strict shape;
- a google_product_category text path whose first segment is not exactly a Google taxonomy top-level name
  (``TOP_CATEGORIES``: HTML-escaped, localized, "id - path" or another letter case), when any apparel attribute is
  missing (``category_unverified``): such text is never read as non-apparel;
- identifier_exists "no" with a gtin or an mpn, or without a brand;
- dependency failures: diagnostics given but unavailable (status "unavailable", "timeout" or "error"; any other
  status is malformed input) or the catalog unavailable (the same three statuses) put a
  review on EVERY row and make the report ``degraded`` (fail closed: no row passes on half the evidence). Errors
  found without them are still reported. No diagnostics at all (None) is ``feed_only``: the feed and catalog checks
  run and rows may pass; nothing Merchant Center crawls itself (images, landing pages) is confirmed.

Unicode: a strict field (identifiers, links, prices, enums, dates, category, shipping) holding any character outside
printable ASCII after trimming ASCII whitespace, or over 2000 characters, is not judged: ``nonstandard_characters``
(a review); only the missing-value rules, the id, link and image_link length rules and the duplicate-id rule still
apply to it, and such an id is never matched to the catalog. Free text (title, description, brand, color, size,
material, pattern) with an invisible (format), control (other than tab, "\n" and "\r"), surrogate, private-use or
unassigned character gets the same review, and its own rules still run. Attribute names other than those above
are read for nothing (not judged; disclosed). ``parse_tsv`` strips exactly one leading byte-order mark.

Malformed input (not the documented shapes and exact types, a duplicate catalog id, a catalog currency other than
the store's, past the size bounds) raises
ValueError and nothing else. The caller's input is never mutated.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

MAX_ROWS, MAX_FIELDS, MAX_VALUE, MAX_TOTAL = 10_000, 100, 100_000, 20_000_000
MAX_PRODUCTS, MAX_VARIANTS, MAX_ISSUES, MAX_SHIPPING, STRICT_MAX = 10_000, 100, 100_000, 100, 2000

LISTED_COUNTRIES = frozenset({"BR", "FR", "DE", "JP", "GB", "US"})      # apparel attributes and item_group_id
SHIPPING_REQUIRED_COUNTRIES = frozenset({"US", "GB", "DE", "FR", "JP"})
SHIPPING_KNOWN_COUNTRIES = frozenset({"US", "GB", "CA", "DE", "FR", "JP", "BR", "AU", "MX"})
ISO_4217 = frozenset("""AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN
BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD
HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA
MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF
SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES
VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWL""".split())
AVAILABILITY = ("in_stock", "out_of_stock", "preorder", "backorder")
ENUMS = {"condition": (("new", "refurbished", "used"), "condition_invalid", ()),
         "gender": (("male", "female", "unisex"), "gender_invalid", ()),
         "age_group": (("newborn", "infant", "toddler", "kids", "adult"), "age_group_invalid", ()),
         "identifier_exists": (("yes", "no"), "identifier_exists_invalid", ("true", "false"))}
APPAREL_IDS, SIZED_IDS = frozenset({"166", "1604", "187"}), frozenset({"1604", "187"})
# Google product taxonomy top-level names, exactly as written; any other text path is "unknown" (AEGIS C1 round 1)
TOP_CATEGORIES = frozenset({"Animals & Pet Supplies", "Apparel & Accessories", "Arts & Entertainment",
                            "Baby & Toddler", "Business & Industrial", "Cameras & Optics", "Electronics",
                            "Food, Beverages & Tobacco", "Furniture", "Hardware", "Health & Beauty", "Home & Garden",
                            "Luggage & Bags", "Mature", "Media", "Office Supplies", "Religious & Ceremonial",
                            "Software", "Sporting Goods", "Toys & Games", "Vehicles & Parts"})
COUNTRY_CURRENCY = {"US": "USD", "GB": "GBP", "CA": "CAD", "DE": "EUR", "FR": "EUR", "JP": "JPY", "BR": "BRL",
                    "AU": "AUD", "MX": "MXN"}
STRICT = frozenset({"id", "link", "image_link", "availability", "availability_date", "price", "sale_price",
                    "sale_price_effective_date", "gtin", "mpn", "condition", "gender", "age_group",
                    "identifier_exists", "item_group_id", "google_product_category", "shipping"})
FREE_TEXT = frozenset({"title", "description", "brand", "color", "size", "material", "pattern"})
VARIANT_ATTRS = ("color", "size", "gender", "age_group", "material", "pattern")
TOP_REQUIRED = frozenset({"as_of", "target_country", "currency", "account_shipping", "catalog", "rows"})
TOP_OPTIONAL = frozenset({"diagnostics", "store_id", "fixture", "pool"})
UNAVAILABLE = frozenset({"unavailable", "timeout", "error"})

FIXES = {
    "id_missing": "Give the item a unique id (at most 50 characters), such as the variant SKU.",
    "id_too_long": "Shorten the id to at most 50 characters and keep it stable.",
    "id_duplicate": "Give every item its own id; two rows share this one.",
    "title_missing": "Add a title (at most 150 characters) that names the product.",
    "title_too_long": "Shorten the title to at most 150 characters.",
    "description_missing": "Add a description (at most 5000 characters).",
    "description_too_long": "Shorten the description to at most 5000 characters.",
    "link_missing": "Add the product page URL (absolute, starting with http:// or https://).",
    "link_invalid": "Use an absolute http(s) product page URL, percent-encoded, at most 2000 characters.",
    "image_link_missing": "Add the main image URL (absolute, starting with http:// or https://).",
    "image_link_invalid": "Use an absolute http(s) image URL, percent-encoded (no spaces), at most 2000 characters.",
    "availability_missing": "Add availability: in_stock, out_of_stock, preorder or backorder.",
    "availability_invalid": "Use one of in_stock, out_of_stock, preorder or backorder.",
    "availability_date_missing": "Add availability_date (ISO 8601, e.g. 2026-12-15T00:00:00Z) for a preorder item.",
    "availability_mismatch": "The store shows this variant sold out: set availability to out_of_stock or restock it.",
    "price_missing": "Add the price as a number and an ISO 4217 code, e.g. 19.99 USD.",
    "price_amount_invalid": "Give the price as a number and an ISO 4217 code, e.g. 19.99 USD.",
    "price_currency_invalid": "Use a 3-letter ISO 4217 currency code after the number, e.g. 19.99 USD.",
    "price_mismatch": "Make the feed's price (or active sale price) equal the store's price for this variant.",
    "sale_price_invalid": "Give sale_price as a number and an ISO 4217 code, e.g. 14.99 USD, or remove it.",
    "sale_price_effective_date_invalid": "Give the sale window as start/end ISO 8601 date-times with offsets, "
                                         "e.g. 2026-11-20T00:00:00Z/2026-12-05T00:00:00Z.",
    "gtin_invalid": "An all-zero GTIN is not a real GTIN: use the manufacturer's GTIN or set identifier_exists.",
    "gtin_not_numeric": "Give the GTIN as digits only (8, 12, 13 or 14), or leave it out and set identifier_exists.",
    "gtin_length": "Use a GTIN of 8, 12, 13 or 14 digits (check for a dropped leading zero).",
    "gtin_check_digit": "The GTIN's check digit is wrong: copy the GTIN again from the packaging or the supplier.",
    "gtin_restricted_prefix": "This GTIN is a restricted-circulation (in-store) number: use the manufacturer's GTIN.",
    "gtin_coupon_prefix": "This GTIN is a coupon number: use the product's own GTIN.",
    "brand_missing": "Add the brand (or set identifier_exists to no if the product has no brand, GTIN or MPN).",
    "identifier_missing": "Add the gtin, or the mpn with the brand, or set identifier_exists to no if none exists.",
    "identifier_exists_invalid": "Set identifier_exists to yes or no.",
    "condition_invalid": "Use condition new, refurbished or used.",
    "condition_missing": "The store lists this product as used or refurbished: add condition.",
    "gender_invalid": "Use gender male, female or unisex.",
    "age_group_invalid": "Use age_group newborn, infant, toddler, kids or adult.",
    "color_missing": "Add color for this apparel item.",
    "size_missing": "Add size for this clothing or shoe item.",
    "gender_missing": "Add gender (male, female or unisex) for this apparel item.",
    "age_group_missing": "Add age_group (newborn, infant, toddler, kids or adult) for this apparel item.",
    "item_group_id_missing": "Give every variant of this product the same item_group_id.",
    "shipping_missing": "Add a shipping attribute (e.g. US:::4.99 USD) or set up shipping in the Merchant Center "
                        "account.",
    "shipping_invalid": "Write shipping as country:region:service:price with a 2-letter country, e.g. "
                        "US:CA:Ground:4.99 USD.",
    "mc_reported": "Fix the issue Merchant Center reported for this item.",
}

REVIEWS = {
    "nonstandard_characters": "A value holds characters outside the plain form this validator reads; a person checks.",
    "price_format_unverified": "UNVERIFIED: the spec's example is '<number> <ISO code>'; whether this form (or a zero "
                               "or negative price) is accepted is not settled.",
    "currency_unrecognized": "UNVERIFIED: a 3-letter code that is not in this validator's ISO 4217 list.",
    "currency_country_unverified": "UNVERIFIED: the currency is not the target country's own currency (or the "
                                   "country is not in this validator's table).",
    "shipping_currency_unverified": "UNVERIFIED: a shipping price in another currency than the item's price.",
    "availability_date_past": "A preorder or backorder whose availability_date is already past at as_of.",
    "brand_unverified": "UNVERIFIED: a book (ISBN) with no brand; whether brand is required for books is not "
                        "settled.",
    "currency_not_target": "UNVERIFIED: the currency is not the store's currency; Merchant Center may convert it.",
    "value_format_unverified": "UNVERIFIED: an allowed value in another letter case or spacing.",
    "availability_date_unverified": "UNVERIFIED: backorder without availability_date, or an availability_date that "
                                    "is not a full date-time with an offset.",
    "availability_unconfirmed": "The store's inventory does not plainly confirm this availability.",
    "gtin_prefix_unverified": "UNVERIFIED: in the GTIN-14 form, a GTIN-8 starting 0 or 2, 05 after the indicator "
                              "(a GTIN-12 starting 5), indicator 9, or a restricted or coupon prefix after an "
                              "indicator other than 0.",
    "gtin_formatting": "UNVERIFIED: the GTIN holds spaces or dashes.",
    "gtin_catalog_differs": "The feed's GTIN is not the store's barcode for this variant.",
    "gtin_in_catalog_not_in_feed": "The store has a barcode for this variant but the feed has no gtin.",
    "identifier_exists_unverified": "UNVERIFIED: identifier_exists 'no' together with a gtin or mpn, or without a "
                                    "brand, or "
                                    "an unreadable identifier_exists where identifiers are missing.",
    "country_requirement_unverified": "UNVERIFIED: an apparel or variant attribute is missing for a target country "
                                      "outside BR, FR, DE, JP, GB and US.",
    "category_unverified": "The category is missing, an id this validator does not know, or a text path it cannot "
                           "read exactly, so whether apparel attributes are required is not known.",
    "sale_price_not_lower": "UNVERIFIED: the sale price is not lower than the price.",
    "sale_window_unverified": "UNVERIFIED: a sale window end in an ISO 8601 form this validator does not read "
                              "strictly (date-only, no offset, fractional seconds, an hours-only offset), or an end "
                              "not after the start.",
    "sale_window_boundary": "UNVERIFIED: as_of is exactly at the sale window's start or end.",
    "variant_attributes_identical": "Rows in one item_group_id with identical variant attributes.",
    "not_in_catalog": "No catalog variant has this id.",
    "shipping_unconfirmed": "No shipping attribute, and whether the account has shipping settings is unknown.",
    "shipping_requirement_unverified": "UNVERIFIED: no shipping attribute or account shipping for a target country "
                                       "outside US, GB, DE, FR and JP.",
    "shipping_format_unverified": "UNVERIFIED: a shipping value with extra parts, a lowercase or unlisted country, "
                                  "or a price in an unsettled form.",
    "diagnostics_unavailable": "Merchant Center diagnostics were requested but unavailable: nothing passes until "
                               "they are read.",
    "catalog_unavailable": "The store catalog was unavailable: prices, stock and identifiers are not confirmed.",
}
NOTICES = {"sale_not_active": "The sale price does not apply at as_of (the window is in the past or future).",
           "mc_warning": "Merchant Center reported a warning for this item."}

_PRINTABLE = re.compile(r"[\x20-\x7e]*")
_ASCII_WS = " \t\r\n\x0b\x0c"
_URI = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
_URL_START = re.compile(r"[Hh][Tt][Tt][Pp][Ss]?://[^/?#]+")
_NUM = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
_CUR = r"(?:[A-Za-z]{3}|\$)"
_CANONICAL = re.compile(r"(\d+(?:\.\d{1,2})?) ([A-Z]{3})")
_FORMAT_VARIANT = re.compile(rf"-?\s*(?:{_CUR}\s*-?\s*{_NUM}|{_NUM}\s*{_CUR}?)")
_BAD_CURRENCY = re.compile(rf"{_NUM}\s+\S+|\S+\s+{_NUM}")
_DATETIME = re.compile(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)(?::(\d\d))?(Z|[+-]\d\d:?\d\d)")
_LOOSE_DATE = re.compile(r"\d{4}-\d\d-\d\d(?:[T ][0-9:.,+\-Z]*)?")
_AS_OF = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-]\d\d:\d\d)")
_CATALOG_PRICE = re.compile(r"\d{1,12}(?:\.\d{1,2})?")
_ISSUE_CODE = re.compile(r"[a-z0-9_]{1,64}")
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})


@dataclass(frozen=True)
class Finding:
    code: str
    attribute: str
    text: str                  # the fix (errors) or why a person checks (reviews) or what it means (notices)


@dataclass(frozen=True)
class ProductResult:
    row: int                   # 1-based position in the feed
    offer_id: str | None       # the row's id as given (trimmed), None when missing
    verdict: str               # "error", "needs_review" or "pass"
    errors: tuple
    reviews: tuple
    notices: tuple


@dataclass(frozen=True)
class FeedReport:
    store_id: str | None
    status: str                # "complete", "feed_only" or "degraded"
    reasons: tuple             # why degraded: "diagnostics_unavailable", "catalog_unavailable"
    unmatched_diagnostics: int  # diagnostics issues whose id is on no row
    products: tuple


# ------------------------------------------------------------------ input validation
def _fail(msg: str):
    raise ValueError(msg)


def _bounded_str(v, what: str, limit: int = MAX_VALUE) -> str:
    if type(v) is not str:
        _fail(f"{what} must be text")
    if len(v) > limit:
        _fail(f"{what} is over {limit} characters")
    return v


def _read_rows(rows) -> list[dict]:
    if type(rows) is not list:
        _fail("rows must be a list")
    if len(rows) > MAX_ROWS:
        _fail(f"over {MAX_ROWS} rows")
    out, total = [], 0
    for n, row in enumerate(rows, 1):
        if type(row) is not dict:
            _fail(f"row {n} must be an object")
        if len(row) > MAX_FIELDS:
            _fail(f"row {n} has over {MAX_FIELDS} attributes")
        clean = {}
        for k, v in row.items():
            if type(k) is not str or not k or len(k) > 64:
                _fail(f"row {n} has an attribute name that is not short text")
            if v is None:
                continue
            if k == "shipping" and type(v) is list:
                if len(v) > MAX_SHIPPING:
                    _fail(f"row {n} has over {MAX_SHIPPING} shipping values")
                vals = tuple(_bounded_str(x, f"row {n} shipping") for x in v)
                total += sum(map(len, vals))
                clean[k] = vals
            else:
                clean[k] = _bounded_str(v, f"row {n} {k}")
                total += len(clean[k])
        if total > MAX_TOTAL:
            _fail("the feed is over the size bound")
        out.append(clean)
    return out


def _read_catalog(cat, currency: str):
    if type(cat) is not dict or type(cat.get("status")) is not str:
        _fail("catalog must be an object with a status")
    if cat["status"] in UNAVAILABLE:
        return None
    if cat["status"] != "ok":
        _fail("catalog status must be ok, unavailable, timeout or error")
    if "currency" in cat and cat["currency"] != currency:
        _fail("the catalog's currency is not the store's currency")
    products = cat.get("products")
    if type(products) is not list or len(products) > MAX_PRODUCTS:
        _fail("catalog products must be a bounded list")
    by_offer, seen_products = {}, set()
    for p in products:
        if type(p) is not dict:
            _fail("a catalog product must be an object")
        pid = _bounded_str(p.get("product_id"), "product_id", 256)
        if not pid or pid in seen_products:
            _fail("catalog product ids must be present and unique")
        seen_products.add(pid)
        cond = p.get("condition", "new")
        if type(cond) is not str or cond not in ("new", "used", "refurbished"):
            _fail("catalog condition must be new, used or refurbished")
        variants = p.get("variants")
        if type(variants) is not list or not 1 <= len(variants) <= MAX_VARIANTS:
            _fail("catalog variants must be a list of 1 to 100")
        for v in variants:
            if type(v) is not dict:
                _fail("a catalog variant must be an object")
            oid = _bounded_str(v.get("offer_id"), "offer_id", 256)
            price = _bounded_str(v.get("price"), "catalog price", 64)
            barcode = _bounded_str(v.get("barcode", ""), "barcode", 64)
            qty, policy, tracked = v.get("inventory_quantity"), v.get("inventory_policy"), v.get("inventory_tracked")
            if not oid or oid in by_offer:
                _fail("catalog offer ids must be present and unique")
            if not _CATALOG_PRICE.fullmatch(price):
                _fail("a catalog price must be a plain amount such as 19.99")
            if type(qty) is not int or abs(qty) > 10**9:
                _fail("inventory_quantity must be a whole number")
            if type(policy) is not str or policy not in ("deny", "continue"):
                _fail("inventory_policy must be deny or continue")
            if type(tracked) is not bool:
                _fail("inventory_tracked must be true or false")
            by_offer[oid] = {"product_id": pid, "condition": cond, "price": Decimal(price), "barcode": barcode,
                             "qty": qty, "policy": policy, "tracked": tracked}
    return by_offer


def _read_diagnostics(diag):
    """None (not requested), "unavailable", or the list of (id, severity, code)."""
    if diag is None:
        return None
    if type(diag) is not dict or type(diag.get("status")) is not str:
        _fail("diagnostics must be null or an object with a status")
    if diag["status"] in UNAVAILABLE:
        return "unavailable"
    if diag["status"] != "ok":
        _fail("diagnostics status must be ok, unavailable, timeout or error")
    issues = diag.get("issues")
    if type(issues) is not list or len(issues) > MAX_ISSUES:
        _fail("diagnostics issues must be a bounded list")
    out = []
    for iss in issues:
        if type(iss) is not dict:
            _fail("a diagnostics issue must be an object")
        iid = _bounded_str(iss.get("id"), "issue id", 256)
        sev, code = iss.get("severity"), iss.get("code")
        if not iid or type(sev) is not str or sev not in ("error", "warning"):
            _fail("a diagnostics issue needs an id and severity error or warning")
        if type(code) is not str or not _ISSUE_CODE.fullmatch(code):
            _fail("a diagnostics issue code must be short lowercase text")
        out.append((iid, sev, code))
    return out


def _parse_datetime(v: str):
    """An aware datetime for a full ISO 8601 date-time with an offset, else None (also when normalizing to UTC
    overflows, e.g. 9999-12-31T23:59:59-23:59: the field becomes a review for that row, AEGIS C1 round 3)."""
    m = _DATETIME.fullmatch(v)
    if not m:
        return None
    y, mo, d, h, mi, sec, off = m.groups()
    try:
        when = datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0), tzinfo=timezone.utc)
    except ValueError:
        return None
    if off != "Z":
        hh, mm = int(off[1:3]), int(off[-2:])
        if hh > 23 or mm > 59:
            return None
        delta = timedelta(hours=hh, minutes=mm)
        try:
            when = when - delta if off[0] == "+" else when + delta
        except OverflowError:     # past year 9999 or before year 1 in UTC: not readable here, so a review (round 3)
            return None
    return when


def _date_end(v: str) -> str:
    """"error" only for text that is not date-like or whose date is not a real calendar date; "ok" for a strict
    date-time with an offset that parses; "review" for every other date-like form on a real date: date-only,
    naive, fractional seconds, "+05", and strict-shaped times the parser rejects (second 60, 24:00, an offset past
    23:59), the inverted default (AEGIS C1 rounds 1 and 2)."""
    if not _LOOSE_DATE.fullmatch(v):
        return "error"
    try:
        datetime(int(v[:4]), int(v[5:7]), int(v[8:10]))
    except ValueError:
        return "error"
    return "ok" if _DATETIME.fullmatch(v) and _parse_datetime(v) is not None else "review"


# ------------------------------------------------------------------ field rules
def _is_hidden(ch: str) -> bool:
    return unicodedata.category(ch) in _HIDDEN and ch not in "\t\n\r"


class _Row:
    """One row's trimmed values and its findings."""

    def __init__(self, raw: dict):
        self.raw = raw
        self.errors: dict = {}
        self.reviews: dict = {}
        self.notices: dict = {}
        self.unreadable: set = set()
        self.v: dict = {}
        for k, val in raw.items():
            if k == "shipping":
                vals = (val,) if type(val) is str else val
                kept = []
                for x in vals:
                    t = x.strip(_ASCII_WS)
                    if not t:
                        continue
                    if len(t) > STRICT_MAX or not _PRINTABLE.fullmatch(t):
                        self.review("nonstandard_characters", "shipping")
                        kept.append(None)            # a shipping value is present but not judged
                    else:
                        kept.append(t)
                self.v["shipping"] = kept
            elif k in STRICT:
                t = val.strip(_ASCII_WS)
                if t and (len(t) > STRICT_MAX or not _PRINTABLE.fullmatch(t)):
                    self.unreadable.add(k)
                    self.review("nonstandard_characters", k)
                self.v[k] = t
            else:
                if k in FREE_TEXT and any(_is_hidden(c) for c in val):
                    self.review("nonstandard_characters", k)
                self.v[k] = val.strip()

    def get(self, k: str) -> str:
        val = self.v.get(k, "")
        return val if type(val) is str else ""

    def readable(self, k: str) -> str | None:
        """The trimmed value when it is present and readable, "" when missing, None when present but unreadable."""
        return None if k in self.unreadable else self.get(k)

    def error(self, code: str, attr: str = "") -> None:
        self.errors.setdefault((code, attr), Finding(code, attr, FIXES[code]))

    def review(self, code: str, attr: str = "") -> None:
        self.reviews.setdefault((code, attr), Finding(code, attr, REVIEWS[code]))

    def notice(self, code: str, attr: str = "") -> None:
        self.notices.setdefault((code, attr), Finding(code, attr, NOTICES[code]))


def _price(text: str, store_currency: str | None, zero_ok: bool):
    """(kind, amount, code); kind: ok, format, unrecognized, not_target, bad_currency, bad_amount."""
    m = _CANONICAL.fullmatch(text)
    if m:
        amount, code = Decimal(m.group(1)), m.group(2)
        if code not in ISO_4217:
            return "unrecognized", amount, code
        if amount == 0 and not zero_ok:
            return "format", amount, code
        if store_currency is not None and code != store_currency:
            return "not_target", amount, code
        return "ok", amount, code
    if _FORMAT_VARIANT.fullmatch(text):
        return "format", None, None
    if _BAD_CURRENCY.fullmatch(text):
        return "bad_currency", None, None
    return "bad_amount", None, None


def _gs1_check_ok(digits: str) -> bool:
    body, check = digits[:-1], int(digits[-1])
    total = 0
    for i, c in enumerate(reversed(body)):
        total += int(c) * (3 if i % 2 == 0 else 1)
    return (10 - total % 10) % 10 == check


def _gtin_rules(digits: str):
    """(errors, reviews) for an all-digit string. Every rule but the length reads the GTIN-14 form (zero-padded),
    so one number gets one verdict whatever its written length (AEGIS C1 round 1)."""
    if set(digits) == {"0"}:
        return ["gtin_invalid"], []
    if len(digits) not in (8, 12, 13, 14):
        return ["gtin_length"], []
    g14 = digits.zfill(14)
    indicator, rest = g14[0], g14[1:]
    errors, reviews = [], []
    if not _gs1_check_ok(g14):
        errors.append("gtin_check_digit")
    if rest.startswith("00000"):                       # a GTIN-8 in the GTIN-13 form
        if rest[5] in "02":
            reviews.append("gtin_prefix_unverified")
    elif rest[:2] in ("02", "04") or rest[0] == "2":
        (errors.append("gtin_restricted_prefix") if indicator == "0" else reviews.append("gtin_prefix_unverified"))
    elif rest[:2] in ("98", "99"):
        (errors.append("gtin_coupon_prefix") if indicator == "0" else reviews.append("gtin_prefix_unverified"))
    elif rest[:2] == "05":
        reviews.append("gtin_prefix_unverified")
    if indicator == "9" and "gtin_prefix_unverified" not in reviews:
        reviews.append("gtin_prefix_unverified")
    return errors, reviews


def _valid_barcode(code: str) -> str | None:
    """A catalog barcode as 14 digits when it is a fully valid GTIN; anything else is not used."""
    if not code.isascii() or not code.isdigit():
        return None
    errors, reviews = _gtin_rules(code)
    return None if errors or reviews else code.zfill(14)


def _possible_book(gtin: str | None) -> bool:
    """True when the gtin, with ASCII spaces and hyphens removed, is a valid ISBN-13 (978/979 and a correct check
    digit; also as a 14-digit form with a leading 0) or a valid ISBN-10 (mod 11, final X allowed), and when the gtin
    is present but unreadable (it might be one). AEGIS C1 round 2: an unsure book is never an error."""
    if gtin is None:
        return True
    d = gtin.replace(" ", "").replace("-", "")
    if re.fullmatch(r"0?97[89][0-9]{10}", d):
        return _gs1_check_ok(d[-13:])
    if re.fullmatch(r"[0-9]{9}[0-9Xx]", d):
        total = sum((10 - i) * (10 if c in "Xx" else int(c)) for i, c in enumerate(d))
        return total % 11 == 0
    return False


def _check_gtin(r: _Row) -> str | None:
    """Judge the gtin; return it as 14 digits when it is fully valid."""
    g = r.readable("gtin")
    if not g:
        return None
    if re.fullmatch(r"[0-9][0-9 \-]*[0-9]", g) and re.search(r"[ \-]", g):
        r.review("gtin_formatting", "gtin")
        digits = re.sub(r"[ \-]", "", g)
        errors, reviews = _gtin_rules(digits)
        for c in errors:
            r.error(c, "gtin")
        for c in reviews:
            r.review(c, "gtin")
        return None
    if not re.fullmatch(r"[0-9]+", g):
        r.error("gtin_not_numeric", "gtin")
        return None
    errors, reviews = _gtin_rules(g)
    for c in errors:
        r.error(c, "gtin")
    for c in reviews:
        r.review(c, "gtin")
    return None if errors or reviews else g.zfill(14)


def _url_ok(v: str) -> bool:
    return len(v) <= 2000 and _URI.fullmatch(v) is not None and _URL_START.match(v) is not None


def _check_basics(r: _Row, dup_ids: set) -> None:
    for k in ("id", "title", "description", "link", "image_link", "availability", "price"):
        if not r.get(k):
            r.error(f"{k}_missing", k)
    rid = r.get("id")
    if len(rid) > 50:
        r.error("id_too_long", "id")
    if rid and rid in dup_ids:
        r.error("id_duplicate", "id")
    if len(r.get("title")) > 150:
        r.error("title_too_long", "title")
    if len(r.get("description")) > 5000:
        r.error("description_too_long", "description")
    for k in ("link", "image_link"):
        val = r.get(k)
        if val and (len(val) > 2000 or (k not in r.unreadable and not _url_ok(val))):
            r.error(f"{k}_invalid", k)


def _check_enums(r: _Row, as_of: datetime) -> None:
    av = r.readable("availability")
    if av and av not in AVAILABILITY:
        folded = av.lower().replace(" ", "_").replace("-", "_")
        squeezed = {a.replace("_", "") for a in AVAILABILITY}
        if folded in AVAILABILITY or folded.replace("_", "") in squeezed:
            r.review("value_format_unverified", "availability")
        else:
            r.error("availability_invalid", "availability")
    if av in ("preorder", "backorder"):
        date = r.readable("availability_date")
        if date == "":
            if av == "preorder":
                r.error("availability_date_missing", "availability_date")
            else:
                r.review("availability_date_unverified", "availability_date")
        elif date is not None:
            when = _parse_datetime(date)
            if when is None:
                r.review("availability_date_unverified", "availability_date")
            elif when < as_of:
                r.review("availability_date_past", "availability_date")
    for k, (allowed, code, extra) in ENUMS.items():
        val = r.readable(k)
        if val and val not in allowed:
            if val.lower() in allowed or val.lower() in extra:
                r.review("value_format_unverified", k)
            else:
                r.error(code, k)


def _check_identifiers(r: _Row) -> None:
    cond = r.readable("condition")
    if cond is None or (cond and cond.lower() != "new"):
        return                        # identifier rules are for new products only
    ie = r.readable("identifier_exists")
    has_gtin, has_mpn, has_brand = bool(r.get("gtin")), bool(r.get("mpn")), bool(r.get("brand"))
    if ie == "no":
        if has_gtin or has_mpn or not has_brand:
            r.review("identifier_exists_unverified", "identifier_exists")
        return
    if not has_brand and has_gtin and _possible_book(r.readable("gtin")):
        r.review("brand_unverified", "brand")         # a possible book: brand is not settled (AEGIS C1 rounds 1-2)
        has_brand = True
    lacking = ([("brand_missing", "brand")] if not has_brand else []) + \
              ([("identifier_missing", "gtin")] if not has_gtin and not has_mpn else [])
    if not lacking:
        return
    if ie in ("", "yes"):
        for code, attr in lacking:
            r.error(code, attr)
    else:
        r.review("identifier_exists_unverified", "identifier_exists")


def _category(r: _Row):
    """(apparel, size_required, known)."""
    cat = r.readable("google_product_category")
    if not cat:                                   # missing or unreadable
        return False, False, False
    if cat.isdigit():
        return cat in APPAREL_IDS, cat in SIZED_IDS, cat in APPAREL_IDS
    parts = [" ".join(p.split()) for p in cat.split(">")]
    if parts[0] not in TOP_CATEGORIES:          # escaped, localized, "id - path", other case: not read
        return False, False, False
    apparel = parts[0] == "Apparel & Accessories"
    return apparel, apparel and len(parts) > 1 and parts[1].casefold() in ("clothing", "shoes"), True


def _check_apparel(r: _Row, target: str) -> None:
    apparel, sized, known = _category(r)
    if apparel:
        for k in ("color", "gender", "age_group") + (("size",) if sized else ()):
            if not r.get(k):
                if target in LISTED_COUNTRIES:
                    r.error(f"{k}_missing", k)
                else:
                    r.review("country_requirement_unverified", k)
    elif not known and any(not r.get(k) for k in ("color", "gender", "age_group", "size")):
        r.review("category_unverified", "google_product_category")


def _iso_code(text) -> str | None:
    """The currency of a "<number> <CODE>" price whose code is in the ISO 4217 list, else None."""
    m = _CANONICAL.fullmatch(text) if text else None
    return m.group(2) if m and m.group(2) in ISO_4217 else None


def _check_shipping(r: _Row, target: str, account) -> None:
    values = r.v.get("shipping") or []
    # shipping counts only when an entry is for the target country (an unreadable entry might be), or the account
    # has shipping settings (AEGIS C1 round 1: entries only for other countries used to count)
    covered = account is True or any(v is None or v.split(":")[0].upper() == target for v in values)
    if not covered:
        if account is None:
            r.review("shipping_unconfirmed", "shipping")
        elif account is False:
            if target in SHIPPING_REQUIRED_COUNTRIES:
                r.error("shipping_missing", "shipping")
            else:
                r.review("shipping_requirement_unverified", "shipping")
    price_code = _iso_code(r.readable("price"))
    for val in values:
        if val is None:
            continue
        parts = val.split(":")
        if len(parts) < 4:
            r.error("shipping_invalid", "shipping")
            continue
        if len(parts) > 4:
            r.review("shipping_format_unverified", "shipping")
            continue
        country, price = parts[0], parts[3].strip(_ASCII_WS)
        if not re.fullmatch(r"[A-Za-z]{2}", country):
            r.error("shipping_invalid", "shipping")
            continue
        if country not in SHIPPING_KNOWN_COUNTRIES:      # lowercase, or a country this list does not hold
            r.review("shipping_format_unverified", "shipping")
        kind = _price(price, None, True)[0] if price else "bad_amount"
        if kind in ("bad_currency", "bad_amount"):
            r.error("shipping_invalid", "shipping")
        elif kind != "ok":
            r.review("shipping_format_unverified", "shipping")
        code = _iso_code(price)
        if code and price_code and code != price_code:
            r.review("shipping_currency_unverified", "shipping")


def _check_prices(r: _Row, currency: str, as_of: datetime, target: str):
    """Judge price, sale_price and the sale window; return the effective price when it can be known, else None."""
    for attr in ("price", "sale_price"):
        code = _iso_code(r.readable(attr))
        if code and COUNTRY_CURRENCY.get(target) != code:
            r.review("currency_country_unverified", attr)
    price_kind = price_amount = None
    text = r.readable("price")
    if text:
        price_kind, price_amount, _code = _price(text, currency, False)
        _price_findings(r, price_kind, "price", "price_amount_invalid", "price_currency_invalid")
    sale_text = r.readable("sale_price")
    if sale_text is None:
        return None
    if not sale_text:
        return price_amount if price_kind == "ok" else None
    sale_kind, sale_amount, _code = _price(sale_text, currency, False)
    _price_findings(r, sale_kind, "sale_price", "sale_price_invalid", "sale_price_invalid")
    usable = sale_kind == "ok"
    active = usable
    window = r.readable("sale_price_effective_date")
    if window is None:
        usable = False
    elif window:
        ends = window.split("/")
        if len(ends) != 2:
            r.error("sale_price_effective_date_invalid", "sale_price_effective_date")
            usable = False
        else:
            ends = [e.strip(_ASCII_WS) for e in ends]
            kinds = [_date_end(e) for e in ends]
            start, end = (_parse_datetime(e) for e in ends)
            if "error" in kinds:
                r.error("sale_price_effective_date_invalid", "sale_price_effective_date")
                usable = False
            elif "review" in kinds:
                r.review("sale_window_unverified", "sale_price_effective_date")
                usable = False
            elif end <= start:
                r.review("sale_window_unverified", "sale_price_effective_date")
                usable = False
            elif as_of == start or as_of == end:
                r.review("sale_window_boundary", "sale_price_effective_date")
                usable = False
            elif not start < as_of < end:
                r.notice("sale_not_active", "sale_price_effective_date")
                active = False
    if sale_kind == "ok" and price_kind == "ok" and sale_amount >= price_amount:
        r.review("sale_price_not_lower", "sale_price")
    if price_kind != "ok" or not usable:
        return None
    return sale_amount if active else price_amount


def _price_findings(r: _Row, kind: str, attr: str, amount_code: str, currency_code: str) -> None:
    if kind == "bad_amount":
        r.error(amount_code, attr)
    elif kind == "bad_currency":
        r.error(currency_code, attr)
    elif kind == "format":
        r.review("price_format_unverified", attr)
    elif kind == "unrecognized":
        r.review("currency_unrecognized", attr)
    elif kind == "not_target":
        r.review("currency_not_target", attr)


def _check_catalog(r: _Row, var: dict, effective, gtin14, product_rows: dict, target: str) -> None:
    if effective is not None and effective != var["price"]:
        r.error("price_mismatch", "price")
    av = r.readable("availability")
    if av == "in_stock" and var["tracked"] and var["qty"] <= 0:
        if var["policy"] == "deny":
            r.error("availability_mismatch", "availability")
        else:
            r.review("availability_unconfirmed", "availability")
    if av == "out_of_stock" and (not var["tracked"] or var["qty"] > 0):
        r.review("availability_unconfirmed", "availability")
    barcode = _valid_barcode(var["barcode"])
    if barcode:
        if not r.get("gtin"):
            r.review("gtin_in_catalog_not_in_feed", "gtin")
        elif gtin14 and gtin14 != barcode:
            r.review("gtin_catalog_differs", "gtin")
    if var["condition"] in ("used", "refurbished") and not r.get("condition"):
        r.error("condition_missing", "condition")
    if product_rows[var["product_id"]] >= 2 and not r.get("item_group_id"):
        if target in LISTED_COUNTRIES:
            r.error("item_group_id_missing", "item_group_id")
        else:
            r.review("country_requirement_unverified", "item_group_id")


# ------------------------------------------------------------------ the public entry points
def validate(store: dict) -> FeedReport:
    """Validate one store's feed. Malformed input raises ValueError and nothing else."""
    try:
        return _validate(store)
    except ValueError:
        raise
    except Exception as exc:       # a hostile object, deep nesting, anything unforeseen: refused, never a verdict
        raise ValueError("the feed cannot be read") from exc


def _validate(store: dict) -> FeedReport:
    if type(store) is not dict:
        _fail("a store must be an object")
    keys = set(store)
    if not TOP_REQUIRED <= keys or not keys <= TOP_REQUIRED | TOP_OPTIONAL:
        _fail("a store needs exactly the documented fields")
    for k in ("store_id", "fixture", "pool"):
        if k in store:
            _bounded_str(store[k], k, 256)
    as_of_text = _bounded_str(store["as_of"], "as_of", 64)
    as_of = _parse_datetime(as_of_text) if _AS_OF.fullmatch(as_of_text) else None
    if as_of is None:
        _fail("as_of must be an ISO 8601 date-time with seconds and an offset")
    target = _bounded_str(store["target_country"], "target_country", 2)
    currency = _bounded_str(store["currency"], "currency", 3)
    if not re.fullmatch(r"[A-Z]{2}", target) or currency not in ISO_4217:
        _fail("target_country must be two capital letters and currency an ISO 4217 code")
    account = store["account_shipping"]
    if account is not None and type(account) is not bool:
        _fail("account_shipping must be true, false or null")
    rows = [_Row(raw) for raw in _read_rows(store["rows"])]
    catalog = _read_catalog(store["catalog"], currency)
    diagnostics = _read_diagnostics(store.get("diagnostics"))

    ids = [r.get("id") for r in rows]
    counts: dict = {}
    for i in ids:
        if i:
            counts[i] = counts.get(i, 0) + 1
    dup_ids = {i for i, c in counts.items() if c > 1}

    def joinable(r: _Row) -> bool:
        rid = r.readable("id")
        return bool(rid) and len(rid) <= 50 and rid not in dup_ids

    product_rows: dict = {}
    if catalog is not None:
        for v in catalog.values():
            product_rows.setdefault(v["product_id"], 0)
        for r in rows:
            if joinable(r) and r.get("id") in catalog:
                product_rows[catalog[r.get("id")]["product_id"]] += 1

    twins: dict = {}
    for n, r in enumerate(rows):
        group = r.readable("item_group_id")
        if group:
            twins.setdefault((group, tuple(r.get(k) for k in VARIANT_ATTRS)), []).append(n)
    twin_rows = {n for members in twins.values() if len(members) > 1 for n in members}

    reasons = []
    if diagnostics == "unavailable":
        reasons.append("diagnostics_unavailable")
    if catalog is None:
        reasons.append("catalog_unavailable")
    issues = diagnostics if type(diagnostics) is list else []

    results = []
    for n, r in enumerate(rows):
        _check_basics(r, dup_ids)
        _check_enums(r, as_of)
        gtin14 = _check_gtin(r)
        _check_identifiers(r)
        _check_apparel(r, target)
        _check_shipping(r, target, account)
        effective = _check_prices(r, currency, as_of, target)
        if catalog is not None and joinable(r):
            var = catalog.get(r.get("id"))
            if var is None:
                r.review("not_in_catalog", "id")
            else:
                _check_catalog(r, var, effective, gtin14, product_rows, target)
        if n in twin_rows:
            r.review("variant_attributes_identical", "item_group_id")
        for iid, sev, code in issues:
            if ids[n] and iid == ids[n]:
                if sev == "error":
                    r.errors.setdefault(("mc_reported", code),
                                        Finding("mc_reported", code, FIXES["mc_reported"] + f" (issue: {code})"))
                else:
                    r.notices.setdefault(("mc_warning", code),
                                         Finding("mc_warning", code, NOTICES["mc_warning"] + f" (issue: {code})"))
        for reason in reasons:
            r.review(reason)
        verdict = "error" if r.errors else "needs_review" if r.reviews else "pass"
        results.append(ProductResult(n + 1, ids[n] or None, verdict, _sorted(r.errors), _sorted(r.reviews),
                                     _sorted(r.notices)))
    row_ids = set(ids)
    unmatched = sum(1 for iid, _s, _c in issues if iid not in row_ids)
    status = "degraded" if reasons else "complete" if diagnostics is not None else "feed_only"
    return FeedReport(store.get("store_id"), status, tuple(reasons), unmatched, tuple(results))


def _sorted(findings: dict) -> tuple:
    return tuple(findings[k] for k in sorted(findings))


def parse_tsv(text: str) -> list[dict]:
    """A tab-separated feed (a header line of attribute names, then one line per item) as rows for ``validate``.
    No quoting: every tab separates and every line break ends a row. A repeated ``shipping`` column collects into a
    list; any other repeated or empty header, or a line with another number of fields, raises ValueError."""
    try:
        return _parse_tsv(text)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("the TSV cannot be read") from exc


def _parse_tsv(text: str) -> list[dict]:
    _bounded_str(text, "the TSV text", MAX_TOTAL)
    if text.startswith("\ufeff"):
        text = text[1:]                 # exactly one UTF-8 byte-order mark (AEGIS C1 round 1)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    if not lines:
        _fail("the TSV has no header")
    header = lines[0].split("\t")
    if len(header) > MAX_FIELDS or any(not h or h != h.strip(_ASCII_WS) for h in header):
        _fail("the TSV header must be non-empty attribute names")
    names = [h for h in header if h != "shipping"]
    if len(names) != len(set(names)):
        _fail("a TSV attribute other than shipping is repeated")
    if len(lines) - 1 > MAX_ROWS:
        _fail(f"over {MAX_ROWS} rows")
    rows = []
    for n, line in enumerate(lines[1:], 2):
        cells = line.split("\t")
        if len(cells) != len(header):
            _fail(f"TSV line {n} has {len(cells)} fields, the header has {len(header)}")
        row: dict = {}
        for h, c in zip(header, cells):
            if h == "shipping":
                if c.strip(_ASCII_WS):
                    row.setdefault("shipping", []).append(c)
            else:
                row[h] = c
        rows.append(row)
    return rows
