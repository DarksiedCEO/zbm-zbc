"""SEO-C1 feed corpus (shopping feed validator): 24 fictional stores per seed, each with a Shopify-like catalog
snapshot, its Merchant Center product feed (as rows of attributes) and, for most stores, Merchant Center diagnostics.

Ground truth is PLANTED: every feed row is built as a valid product and then given exactly one planted class (most
rows) or left a valid control. The generator records, per row, the error, review and notice codes its class plants;
``feed_products_oracle`` re-derives every code from the row data and the rules, without reading the class.

Classes (see ``CLASSES``): hard spec violations (GTIN check digit, length, characters and GS1 prefix; price and
currency format; the availability enum; image and landing links; shipping; required attributes, by category for
apparel and by product type for variants, pre-orders and used goods), "needs review" cases where the spec is not
certain (formatting-only differences, unrecognised currency codes, boundary sale windows), valid-but-unusual
controls (GTIN-8/12/13/14, ISBN, identifier_exists=no, an MPN only, sale windows in the past or future, variants
sharing an item_group_id), and dependency failures (diagnostics unavailable or timed out, catalog unavailable).

Fixture safety: every id and host is letters and hyphens only (opaque per seed), every host is ``.test``, every value is
printable ASCII, and every 13- or 14-digit GTIN is drawn so that it does NOT pass the Luhn check (the pool scan
reads a 13-19 digit Luhn-valid run as a card number). Dashed or spaced GTINs are therefore not generated here (the
scan would read their digit groups as phone numbers); the agent's own tests cover them.
"""

from __future__ import annotations

from . import common
from .common import Stream

POOL_ID = "feed-products"
STORES, CONTROLS_PER_STORE, INSTANCES_PER_STORE, PER_CLASS = 24, 10, 18, 3
AS_OF = "2026-11-29T08:00:00Z"
CURRENCY = {"US": "USD", "GB": "GBP", "CA": "CAD"}
WINDOWS = {
    "past": "2026-10-01T00:00:00Z/2026-10-31T00:00:00Z",
    "future": "2026-12-01T00:00:00Z/2026-12-31T00:00:00Z",
    "active": "2026-11-20T00:00:00Z/2026-12-05T00:00:00Z",
    "active_offset": "2026-11-28T00:00:00-08:00/2026-11-29T00:30:00-08:00",   # ends 08:30Z, after AS_OF
    "end_at_as_of": "2026-11-20T00:00:00Z/2026-11-29T08:00:00Z",
    "start_at_as_of": "2026-11-29T08:00:00Z/2026-12-05T00:00:00Z",
    "end_at_as_of_offset": "2026-11-20T00:00:00-08:00/2026-11-29T00:00:00-08:00",  # 00:00-08:00 is 08:00Z
}
PET_CATEGORIES = ("Animals & Pet Supplies > Pet Supplies > Cat Supplies > Cat Toys",
                  "Animals & Pet Supplies > Pet Supplies > Cat Supplies > Cat Beds",
                  "Animals & Pet Supplies > Pet Supplies > Pet Grooming Supplies")
CLOTHING_CATEGORIES = ("Apparel & Accessories > Clothing > Shirts & Tops", "Apparel & Accessories > Shoes", "1604")
ACCESSORY_CATEGORIES = ("Apparel & Accessories > Handbags, Wallets & Cases > Handbags", "166")
WORDS = ("Velvet", "Sphynx", "Cozy", "Rare", "Plush", "Midnight", "Blush", "Feather", "Sunny", "Royal")
NOUNS = ("Sweater", "Bed", "Wand", "Hoodie", "Tote", "Blanket", "Collar", "Tee", "Slipper", "Brush")
COLORS = ("Black", "Pink", "Grey", "Blue", "Cream")
SIZES = ("XS", "S", "M", "L", "XL")
GENDERS = ("male", "female", "unisex")
AGES = ("newborn", "infant", "toddler", "kids", "adult")
APPAREL_COUNTRIES = ("US", "GB")          # the stores' targets that are in the spec's apparel/variant country list


def _letters(s: Stream, n: int, upper: bool = False) -> str:
    base = 65 if upper else 97
    return "".join(chr(base + s.below(26)) for _ in range(n))


def _digits(s: Stream, n: int) -> str:
    return "".join(str(s.below(10)) for _ in range(n))


def _check_digit(body: str) -> str:
    """GS1 mod-10: weights 3, 1, 3, ... from the digit next to the check digit."""
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body)))
    return str((10 - total % 10) % 10)


def _luhn(digits: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(digits)):
        d = int(c) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


SAFE_LEADS = {8: ("1", "3", "4", "5", "6", "7", "8", "9"),
              12: ("01", "03", "06", "07", "08", "09", "1", "3", "6", "7", "8", "9"),   # never 0000 (a GTIN-8 form)
              13: ("3", "4", "5", "6", "7"), 14: ("13", "24", "35", "46", "57", "83")}


def _gtin(s: Stream, length: int, leads: tuple = (), check_ok: bool = True) -> str:
    leads = leads or SAFE_LEADS[length]
    while True:
        lead = s.pick(leads)
        body = lead + _digits(s, length - 1 - len(lead))
        good = _check_digit(body)
        check = good if check_ok else str((int(good) + 1 + s.below(9)) % 10)
        g = body + check
        if set(g) == {"0"} or (length >= 13 and _luhn(g)):
            continue                       # fixture safety: never a card-shaped number
        return g


def _amount(s: Stream, lo: int = 5, hi: int = 120) -> str:
    return f"{s.between(lo, hi)}.{s.pick(('00', '49', '95', '99'))}"


def _plus(amount: str, delta: int) -> str:
    whole, cents = amount.split(".")
    return f"{int(whole) + delta}.{cents}"


# ------------------------------------------------------------------ the valid product
def _product(st: dict, s: Stream, kind: str = "", variants: int = 1) -> tuple[list[dict], dict]:
    """A valid product: its feed rows (one per variant) and its catalog record."""
    kind = kind or s.pick(("pet", "pet", "clothing", "accessory"))
    cur = st["currency"]
    title = f"Fixture {s.pick(WORDS)} {s.pick(NOUNS)}"
    handle = _letters(s, 10)
    category = s.pick({"pet": PET_CATEGORIES, "clothing": CLOTHING_CATEGORIES,
                       "accessory": ACCESSORY_CATEGORIES}[kind])
    price = _amount(s)
    brand = f"Fixture {s.pick(('Alpha', 'Bravo', 'Cobalt', 'Delta', 'Ember'))}"
    group = f"GRP-{_letters(s, 10, True)}" if variants > 1 else None
    color, gender, age = s.pick(COLORS), s.pick(GENDERS), s.pick(AGES)
    sizes = s.shuffled(SIZES)
    rows, cat_variants = [], []
    for v in range(variants):
        gtin = _gtin(s, s.pick((8, 12, 13, 14)))
        row = {"id": f"SKU-{_letters(s, 12, True)}", "title": title, "description": "Fixture product for feed tests.",
               "link": f"https://{st['shop_host']}/products/{handle}",
               "image_link": f"https://{st['cdn_host']}/img/{_letters(s, 10)}",
               "availability": "in_stock", "price": f"{price} {cur}", "brand": brand, "gtin": gtin,
               "google_product_category": category}
        if s.chance(1, 2):
            row["condition"] = "new"
        if not (st["account_shipping"] is True and s.chance(1, 2)):
            row["shipping"] = [f"{st['target']}:::{_amount(s, 0, 9)} {cur}"]
        if kind != "pet":
            row.update(color=color, gender=gender, age_group=age)
            if kind == "clothing":
                row["size"] = sizes[v % len(sizes)]
        if group:
            row["item_group_id"] = group
        rows.append(row)
        cat_variants.append({"offer_id": row["id"], "price": price, "barcode": gtin if s.chance(2, 3) else "",
                             "inventory_quantity": s.between(1, 40), "inventory_policy": "deny",
                             "inventory_tracked": True})
    product = {"product_id": f"prod-{_letters(s, 12)}", "title": title, "product_type": kind, "condition": "new",
               "variants": cat_variants}
    return rows, product


def _one(st, s, kind=""):
    rows, product = _product(st, s, kind)
    return rows[0], product, product["variants"][0]


def _planted(rows, products, errors=(), reviews=(), notices=(), issues=()):
    return {"rows": [(r, set(errors), set(reviews), set(notices)) for r in rows], "products": products,
            "issues": list(issues)}


# ------------------------------------------------------------------ the classes
def _simple(mutate, errors=(), reviews=(), notices=(), kind=""):
    def build(st, s):
        row, product, var = _one(st, s, kind)
        mutate(row, var, product, st, s)
        return _planted([row], [product], errors, reviews, notices)
    return build


def _set(**kw):
    def m(row, var, product, st, s):
        for k, v in kw.items():
            if v is None:
                row.pop(k, None)
            else:
                row[k] = v(s, st) if callable(v) else v
    return m


def _no_gtin(row, var):
    row.pop("gtin", None)
    var["barcode"] = ""


def m_gtin(length, leads=(), check_ok=True):
    def m(row, var, product, st, s):
        row["gtin"] = _gtin(s, length, leads, check_ok)
        var["barcode"] = "" if not check_ok or leads else row["gtin"]
    return m


SPLITS = {8: (4,), 12: (6,), 13: (1, 7)}      # group layouts the fixture scan accepts (no 7/10/11-digit run of
#                                              whole groups ending in a 4-digit group, no dialable 10 or 11 digits)


def _dashed(s: Stream, g: str) -> str:
    sep, out, last = s.pick(("-", " ")), [], 0
    for cut in SPLITS[len(g)]:
        out.append(g[last:cut])
        last = cut
    return sep.join(out + [g[last:]])


def m_gtin_dashed(length, check_ok=True):
    def m(row, var, product, st, s):
        row["gtin"] = _dashed(s, _gtin(s, length, check_ok=check_ok))
        var["barcode"] = ""
    return m


def _isbn13_dashed(s: Stream) -> str:
    """978/979, a one-digit group of 0 or 1 (so no run of whole groups is a dialable number), then 3-5-1."""
    while True:
        body = s.pick(("978", "979")) + s.pick(("0", "1")) + _digits(s, 8)
        g = body + _check_digit(body)
        if not _luhn(g):
            return "-".join((g[:3], g[3], g[4:7], g[7:12], g[12]))


def _isbn10(s: Stream) -> str:
    body = s.pick(("0", "1")) + _digits(s, 8)
    check = (11 - sum((10 - i) * int(c) for i, c in enumerate(body)) % 11) % 11
    return body + ("X" if check == 10 else str(check))


def m_isbn10(row, var, product, st, s):
    row["gtin"] = _isbn10(s)
    var["barcode"] = ""
    row.pop("brand", None)


def b_isbn10(st, s):
    row, product, var = _one(st, s)
    m_isbn10(row, var, product, st, s)
    err = "gtin_not_numeric" if row["gtin"].endswith("X") else "gtin_length"
    return _planted([row], [product], {err}, {"brand_unverified"})


def m_gtin_value(values):
    def m(row, var, product, st, s):
        row["gtin"] = s.pick(values) if not callable(values) else values(s)
        var["barcode"] = ""
    return m


def m_price(fmt, catalog=None):
    """fmt receives the catalog amount and currency and returns the feed price."""
    def m(row, var, product, st, s):
        if catalog:
            var["price"] = catalog
        row["price"] = fmt(var["price"], st["currency"], s)
    return m


def m_sale(window, sale_delta=-3, catalog_is_sale=False, sale_text=None):
    def m(row, var, product, st, s):
        base = var["price"]               # at least 5.00, so a sale 3.00 lower is still positive
        sale = _plus(base, sale_delta)
        row["sale_price"] = sale_text if sale_text else f"{sale} {st['currency']}"
        if window:
            row["sale_price_effective_date"] = window
        if catalog_is_sale:
            var["price"] = sale
    return m


def m_inventory(availability, qty, policy="deny", tracked=True, date=None):
    def m(row, var, product, st, s):
        row["availability"] = availability
        if date:
            row["availability_date"] = date
        var.update(inventory_quantity=qty, inventory_policy=policy, inventory_tracked=tracked)
    return m


def m_shipping(fmt, keep_target=False):
    """Replace the shipping values; ``keep_target`` also keeps a valid entry for the target country."""
    def m(row, var, product, st, s):
        row["shipping"] = ([f"{st['target']}:::4.99 {st['currency']}"] if keep_target else []) + \
            [fmt(st["target"], st["currency"])]
    return m


def _other(target):
    return "CA" if target != "CA" else "US"


def m_identifiers(**kw):
    def m(row, var, product, st, s):
        if kw.get("drop_gtin"):
            _no_gtin(row, var)
        for k in ("mpn", "identifier_exists", "brand"):
            if k in kw:
                if kw[k] is None:
                    row.pop(k, None)
                else:
                    row[k] = kw[k] if not callable(kw[k]) else kw[k](s)
        if "barcode" in kw:
            var["barcode"] = kw["barcode"](s) if callable(kw["barcode"]) else kw["barcode"]
    return m


def b_two_variants(group, same_size=False, errors=(), reviews=()):
    def build(st, s):
        rows, product = _product(st, s, "clothing", variants=2)
        for r in rows:
            if group is None:
                r.pop("item_group_id", None)
        if same_size:
            rows[1]["size"] = rows[0]["size"]
        return _planted(rows, [product], errors, reviews)
    return build


def b_variant_group(st, s):
    rows, product = _product(st, s, "clothing", variants=s.between(2, 3))
    return _planted(rows, [product])


def b_duplicate_id(st, s):
    row, product, var = _one(st, s)
    twin, _p2, _v2 = _one(st, s)
    twin["id"] = row["id"]
    return _planted([row, twin], [product], errors={"id_duplicate"})


def b_not_in_catalog(st, s):
    row, _product_, _var = _one(st, s)
    return _planted([row], [], reviews={"not_in_catalog"})


def b_mc(severity):
    def build(st, s):
        row, product, var = _one(st, s)
        issue = {"id": row["id"], "severity": severity, "code": s.pick(("image_not_crawlable", "landing_page_error",
                                                                        "policy_violation"))}
        if severity == "error":
            return _planted([row], [product], errors={"mc_reported"}, issues=[issue])
        return _planted([row], [product], notices={"mc_warning"}, issues=[issue])
    return build


def b_double(st, s):
    row, product, var = _one(st, s)
    row["gtin"] = _gtin(s, 13, check_ok=False)
    var["barcode"] = ""
    row["availability"] = "available"
    return _planted([row], [product], errors={"gtin_check_digit", "availability_invalid"})


def _apparel_drop(attr, kind, errors=(), reviews=()):
    return _simple(_set(**{attr: None}), errors, reviews, kind=kind)


# needs: frozenset of store conditions: "catalog" (catalog ok), "diag" (diagnostics ok), "listed" (target in the
# apparel/variant country list), "unlisted", "account_false", "account_none", "account_true"
CLASSES: dict[str, tuple] = {
    # --- controls with something unusual but valid (pass)
    "valid_gtin8": (_simple(m_gtin(8)), ()),
    "valid_gtin12": (_simple(m_gtin(12)), ()),
    "valid_gtin13": (_simple(m_gtin(13)), ()),
    "valid_gtin14": (_simple(m_gtin(14)), ()),
    "valid_isbn13": (_simple(m_gtin(13, ("978", "979"), True)), ()),
    "valid_identifier_exists_no": (_simple(m_identifiers(drop_gtin=True, identifier_exists="no", mpn=None)), ()),
    "valid_mpn_only": (_simple(m_identifiers(drop_gtin=True, mpn=lambda s: f"MPN-{_letters(s, 8, True)}")), ()),
    "valid_sale_active": (_simple(m_sale(WINDOWS["active"], catalog_is_sale=True)), ("catalog",)),
    "valid_sale_active_offset": (_simple(m_sale(WINDOWS["active_offset"], catalog_is_sale=True)), ("catalog",)),
    "valid_sale_no_window": (_simple(m_sale(None, catalog_is_sale=True)), ("catalog",)),
    "valid_sale_start_window": (_simple(m_sale("2026-11-29T07:59:00Z/2026-12-05T00:00:00Z", catalog_is_sale=True)),
                                ("catalog",)),
    "valid_sale_expired": (_simple(m_sale(WINDOWS["past"]), notices={"sale_not_active"}), ()),
    "valid_sale_future": (_simple(m_sale(WINDOWS["future"]), notices={"sale_not_active"}), ()),
    "valid_variant_group": (b_variant_group, ()),
    "valid_preorder_dated": (_simple(m_inventory("preorder", 0, date="2026-12-15T00:00:00Z")), ()),
    "valid_backorder_dated": (_simple(m_inventory("backorder", 0, policy="continue", date="2026-12-20T00:00:00Z")),
                              ()),
    "valid_out_of_stock": (_simple(m_inventory("out_of_stock", 0)), ()),
    "valid_untracked_in_stock": (_simple(m_inventory("in_stock", 0, tracked=False)), ()),
    "valid_free_shipping": (_simple(m_shipping(lambda t, c: f"{t}:::0.00 {c}")), ()),
    "valid_shipping_region_service": (_simple(m_shipping(lambda t, c: f"{t}:CA:Ground:4.95 {c}")), ()),
    "valid_account_shipping": (_simple(_set(shipping=None)), ("account_true",)),
    "valid_http_image": (_simple(lambda r, v, p, st, s: r.update(image_link=r["image_link"].replace("https:", "http:"))),
                         ()),
    "valid_title_150": (_simple(_set(title=lambda s, st: "Fixture " + "x" * 142)), ()),
    "valid_description_5000": (_simple(_set(description=lambda s, st: "d" * 5000)), ()),
    "valid_id_50": (_simple(lambda r, v, p, st, s: (r.update(id="SKU-" + _letters(s, 46, True)),
                                                     v.update(offer_id=r["id"]))), ()),
    "valid_used": (_simple(lambda r, v, p, st, s: (r.update(condition="used"), p.update(condition="used"))), ()),
    "valid_mc_warning": (b_mc("warning"), ("diag",)),
    # --- hard spec violations (error)
    "id_missing": (_simple(_set(id=""), {"id_missing"}), ()),
    "id_too_long": (_simple(_set(id=lambda s, st: "SKU-" + _letters(s, 47, True)), {"id_too_long"}), ()),
    "id_duplicate": (b_duplicate_id, ()),
    "title_missing": (_simple(_set(title=""), {"title_missing"}), ()),
    "title_too_long": (_simple(_set(title=lambda s, st: "Fixture " + "x" * 143), {"title_too_long"}), ()),
    "description_missing": (_simple(_set(description=None), {"description_missing"}), ()),
    "description_too_long": (_simple(_set(description=lambda s, st: "d" * 5001), {"description_too_long"}), ()),
    "link_missing": (_simple(_set(link=None), {"link_missing"}), ()),
    "link_invalid": (_simple(lambda r, v, p, st, s: r.update(link=r["link"].replace("https://", "")),
                             {"link_invalid"}), ()),
    "image_link_missing": (_simple(_set(image_link=None), {"image_link_missing"}), ()),
    "image_link_relative": (_simple(_set(image_link=lambda s, st: f"/img/{_letters(s, 8)}"), {"image_link_invalid"}), ()),
    "image_link_ftp": (_simple(lambda r, v, p, st, s: r.update(image_link=r["image_link"].replace("https:", "ftp:")),
                               {"image_link_invalid"}), ()),
    "image_link_space": (_simple(lambda r, v, p, st, s: r.update(image_link=r["image_link"] + " copy"),
                                 {"image_link_invalid"}), ()),
    "image_link_data": (_simple(_set(image_link="data:image/png;base64,AAAA"), {"image_link_invalid"}), ()),
    "availability_missing": (_simple(_set(availability=None), {"availability_missing"}), ()),
    "availability_invalid": (_simple(_set(availability=lambda s, st: s.pick(("available", "yes", "limited", "sold"))),
                                     {"availability_invalid"}), ()),
    "availability_date_missing": (_simple(m_inventory("preorder", 0), {"availability_date_missing"}), ()),
    "availability_mismatch": (_simple(m_inventory("in_stock", 0), {"availability_mismatch"}), ("catalog",)),
    "price_missing": (_simple(_set(price=None), {"price_missing"}), ()),
    "price_amount_invalid": (_simple(m_price(lambda a, c, s: s.pick(("call for price", "TBD", f"N/A {c}",
                                                                     f"9.99.99 {c}", "free"))),
                                     {"price_amount_invalid"}), ()),
    "price_currency_invalid": (_simple(m_price(lambda a, c, s: f"{a} {s.pick(('US$', 'dollars', c + 'D'))}"),
                                       {"price_currency_invalid"}), ()),
    "price_mismatch": (_simple(m_price(lambda a, c, s: f"{_plus(a, 5)} {c}"), {"price_mismatch"}), ("catalog",)),
    "price_mismatch_active_sale": (_simple(m_sale(WINDOWS["active"]), {"price_mismatch"}), ("catalog",)),
    "price_mismatch_sale_no_window": (_simple(m_sale(None), {"price_mismatch"}), ("catalog",)),
    "sale_price_invalid": (_simple(m_sale(None, sale_text="on sale"), {"sale_price_invalid"}), ()),
    "sale_date_invalid": (_simple(m_sale("next week"), {"sale_price_effective_date_invalid"}), ()),
    "sale_date_bad_calendar": (_simple(m_sale("2026-11-31T00:00:00Z/2026-12-31T00:00:00Z"),
                                       {"sale_price_effective_date_invalid"}), ()),
    "gtin_not_numeric": (_simple(m_gtin_value(lambda s: s.pick(("N/A", "none", "UPC" + _gtin(s, 8)))),
                                 {"gtin_not_numeric"}), ()),
    "gtin_length": (_simple(m_gtin_value(lambda s: s.pick(("9" + _digits(s, 8), "0" + _digits(s, 10)))),
                            {"gtin_length"}), ()),
    "gtin_check_digit": (_simple(lambda r, v, p, st, s: m_gtin(s.pick((8, 12, 13, 14)), check_ok=False)(r, v, p, st, s),
                                 {"gtin_check_digit"}), ()),
    "gtin_restricted_prefix": (_simple(lambda r, v, p, st, s: m_gtin(*s.pick(((13, ("20", "21", "25", "29")),
                                                                              (12, ("2", "4")))))(r, v, p, st, s),
                                       {"gtin_restricted_prefix"}), ()),
    "gtin_coupon_prefix": (_simple(m_gtin(13, ("98", "99")), {"gtin_coupon_prefix"}), ()),
    "identifier_missing": (_simple(m_identifiers(drop_gtin=True, mpn=None), {"identifier_missing"}), ()),
    "brand_missing": (_simple(_set(brand=None), {"brand_missing"}), ()),
    "identifier_exists_invalid": (_simple(_set(identifier_exists="maybe"), {"identifier_exists_invalid"}), ()),
    "condition_invalid": (_simple(_set(condition="brand new"), {"condition_invalid"}), ()),
    "condition_missing": (_simple(lambda r, v, p, st, s: (r.pop("condition", None), p.update(condition="used")),
                                  {"condition_missing"}), ("catalog",)),
    "shipping_missing": (_simple(_set(shipping=None), {"shipping_missing"}), ("account_false", "listed")),
    "shipping_too_few_parts": (_simple(m_shipping(lambda t, c: f"{t}::Ground"), {"shipping_invalid"}), ()),
    "shipping_country_invalid": (_simple(m_shipping(lambda t, c: f"USA:::4.99 {c}", keep_target=True),
                                         {"shipping_invalid"}), ()),
    "shipping_other_country_only": (_simple(m_shipping(lambda t, c: f"{_other(t)}:::4.99 {c}"), {"shipping_missing"}),
                                    ("account_false", "listed")),
    "shipping_other_country_unknown_account": (_simple(m_shipping(lambda t, c: f"{_other(t)}:::4.99 {c}"), (),
                                                       {"shipping_unconfirmed"}), ("account_none",)),
    "shipping_other_country_account_set": (_simple(m_shipping(lambda t, c: f"{_other(t)}:::4.99 {c}")), ("account_true",)),
    "shipping_currency_differs": (_simple(m_shipping(lambda t, c: f"{t}:::4.99 {'EUR' if c != 'EUR' else 'USD'}"), (),
                                          {"shipping_currency_unverified"}), ()),
    "gtin_all_zero": (_simple(m_gtin_value(lambda s: "0" * s.pick((8, 12))), {"gtin_invalid"}), ()),
    "availability_date_past": (_simple(m_inventory("preorder", 0, date="2026-11-01T00:00:00Z"), (),
                                       {"availability_date_past"}), ()),
    "identifier_exists_no_with_mpn": (_simple(m_identifiers(drop_gtin=True, identifier_exists="no",
                                                            mpn=lambda s: f"MPN-{_letters(s, 8, True)}"), (),
                                              {"identifier_exists_unverified"}), ()),
    "sale_window_fractional_seconds": (_simple(m_sale("2026-11-20T00:00:00.500Z/2026-12-05T00:00:00Z"), (),
                                               {"sale_window_unverified"}), ()),
    "sale_window_hours_offset": (_simple(m_sale("2026-11-20T00:00:00+05/2026-12-05T00:00:00+05"), (),
                                         {"sale_window_unverified"}), ()),
    "isbn_no_brand": (_simple(lambda r, v, p, st, s: (m_gtin(13, ("978", "979"))(r, v, p, st, s), r.pop("brand")),
                              (), {"brand_unverified"}), ()),
    "gtin_dashed_valid": (_simple(lambda r, v, p, st, s: m_gtin_dashed(s.pick((8, 12, 13)))(r, v, p, st, s), (),
                                  {"gtin_formatting"}), ()),
    "gtin_dashed_check_digit": (_simple(lambda r, v, p, st, s: m_gtin_dashed(s.pick((8, 12, 13)), False)(r, v, p, st, s),
                                        {"gtin_check_digit"}, {"gtin_formatting"}), ()),
    "isbn_dashed_no_brand": (_simple(lambda r, v, p, st, s: (r.update(gtin=_isbn13_dashed(s)), v.update(barcode=""),
                                                             r.pop("brand")), (),
                                     {"gtin_formatting", "brand_unverified"}), ()),
    "isbn10_no_brand": (b_isbn10, ()),
    "sale_window_leap_second": (_simple(m_sale("2026-11-20T23:59:60Z/2026-12-05T00:00:00Z"), (),
                                        {"sale_window_unverified"}), ()),
    "sale_window_hour_24": (_simple(m_sale("2026-11-20T24:00:00Z/2026-12-05T00:00:00Z"), (),
                                    {"sale_window_unverified"}), ()),
    "category_unparsed": (_simple(_set(color=None, google_product_category=lambda s, st: s.pick((
        "Apparel &amp; Accessories > Clothing", "1604 - Apparel & Accessories > Clothing",
        "Bekleidung & Accessoires > Bekleidung", "apparel & accessories > clothing"))), (), {"category_unverified"},
        kind="clothing"), ()),
    "shipping_price_invalid": (_simple(m_shipping(lambda t, c: f"{t}:::five {c}"), {"shipping_invalid"}), ()),
    "color_missing": (_apparel_drop("color", "accessory", {"color_missing"}), ("listed",)),
    "size_missing": (_apparel_drop("size", "clothing", {"size_missing"}), ("listed",)),
    "gender_missing": (_apparel_drop("gender", "clothing", {"gender_missing"}), ("listed",)),
    "age_group_missing": (_apparel_drop("age_group", "accessory", {"age_group_missing"}), ("listed",)),
    "gender_invalid": (_simple(_set(gender="men"), {"gender_invalid"}, kind="clothing"), ()),
    "age_group_invalid": (_simple(_set(age_group="teen"), {"age_group_invalid"}, kind="clothing"), ()),
    "item_group_id_missing": (b_two_variants(None, errors={"item_group_id_missing"}), ("catalog", "listed")),
    "mc_reported": (b_mc("error"), ("diag",)),
    "two_violations": (b_double, ()),
    # --- the spec is not certain, or the data cannot tell (needs_review)
    "price_no_space": (_simple(m_price(lambda a, c, s: f"{a}{c}"), (), {"price_format_unverified"}), ()),
    "price_code_first": (_simple(m_price(lambda a, c, s: f"{c} {a}"), (), {"price_format_unverified"}), ()),
    "price_no_currency": (_simple(m_price(lambda a, c, s: a), (), {"price_format_unverified"}), ()),
    "price_thousands": (_simple(m_price(lambda a, c, s: f"1,{a.split('.')[0]:0>3}.{a.split('.')[1]} {c}"), (),
                                {"price_format_unverified"}), ()),
    "price_dollar_sign": (_simple(m_price(lambda a, c, s: f"${a}"), (), {"price_format_unverified"}), ()),
    "price_lowercase_code": (_simple(m_price(lambda a, c, s: f"{a} {c.lower()}"), (), {"price_format_unverified"}), ()),
    "price_zero": (_simple(m_price(lambda a, c, s: f"0.00 {c}", catalog="0.00"), (), {"price_format_unverified"}), ()),
    "currency_unrecognized": (_simple(m_price(lambda a, c, s: f"{a} QQQ"), (), {"currency_unrecognized"}), ()),
    "currency_not_target": (_simple(lambda r, v, p, st, s: (m_price(lambda a, c, s2: f"{a} EUR")(r, v, p, st, s),
                                                            r.update(shipping=[f"{st['target']}:::4.99 EUR"])), (),
                                    {"currency_not_target", "currency_country_unverified"}), ()),
    "availability_spaced": (_simple(_set(availability=lambda s, st: s.pick(("in stock", "In_Stock", "InStock"))), (),
                                    {"value_format_unverified"}), ()),
    "backorder_no_date": (_simple(m_inventory("backorder", 0, policy="continue"), (),
                                  {"availability_date_unverified"}), ()),
    "availability_unconfirmed": (_simple(m_inventory("in_stock", 0, policy="continue"), (),
                                         {"availability_unconfirmed"}), ("catalog",)),
    "out_of_stock_but_stocked": (_simple(m_inventory("out_of_stock", 12), (), {"availability_unconfirmed"}),
                                 ("catalog",)),
    "gtin_prefix_unverified": (_simple(lambda r, v, p, st, s: m_gtin(*s.pick(((12, ("5",)), (8, ("0", "2")),
                                                                              (14, ("12", "302", "93")))))(r, v, p, st, s),
                                       (), {"gtin_prefix_unverified"}), ()),
    "gtin_catalog_differs": (_simple(lambda r, v, p, st, s: v.update(barcode=_gtin(s, 12)), (),
                                     {"gtin_catalog_differs"}), ("catalog",)),
    "gtin_in_catalog_not_in_feed": (_simple(m_identifiers(drop_gtin=True, mpn=lambda s: f"MPN-{_letters(s, 8, True)}",
                                                          barcode=lambda s: _gtin(s, 12)),
                                            (), {"gtin_in_catalog_not_in_feed"}), ("catalog",)),
    "identifier_exists_no_with_gtin": (_simple(_set(identifier_exists="no"), (), {"identifier_exists_unverified"}), ()),
    "identifier_exists_no_without_brand": (_simple(m_identifiers(drop_gtin=True, identifier_exists="no", brand=None),
                                                   (), {"identifier_exists_unverified"}), ()),
    "identifier_exists_capitalised": (_simple(m_identifiers(drop_gtin=True, identifier_exists="No"), (),
                                              {"value_format_unverified", "identifier_exists_unverified"}), ()),
    "gender_capitalised": (_simple(_set(gender="Female"), (), {"value_format_unverified"}, kind="clothing"), ()),
    "apparel_outside_country_list": (_apparel_drop("color", "clothing", (), {"country_requirement_unverified"}),
                                     ("unlisted",)),
    "category_missing": (_simple(_set(google_product_category=None), (), {"category_unverified"}, kind="pet"), ()),
    "category_unknown_id": (_simple(_set(google_product_category="2"), (), {"category_unverified"}, kind="pet"), ()),
    "sale_not_lower": (_simple(m_sale(WINDOWS["past"], sale_delta=5), (), {"sale_price_not_lower"},
                               {"sale_not_active"}), ()),
    "sale_window_date_only": (_simple(m_sale("2026-11-01/2026-12-01"), (), {"sale_window_unverified"}), ()),
    "sale_window_reversed": (_simple(m_sale("2026-12-31T00:00:00Z/2026-12-01T00:00:00Z"), (),
                                     {"sale_window_unverified"}), ()),
    "sale_window_ends_at_as_of": (_simple(m_sale(WINDOWS["end_at_as_of"]), (), {"sale_window_boundary"}), ()),
    "sale_window_starts_at_as_of": (_simple(m_sale(WINDOWS["start_at_as_of"]), (), {"sale_window_boundary"}), ()),
    "sale_window_ends_at_as_of_offset": (_simple(m_sale(WINDOWS["end_at_as_of_offset"]), (),
                                                 {"sale_window_boundary"}), ()),
    "variant_attributes_identical": (b_two_variants("keep", same_size=True,
                                                    reviews={"variant_attributes_identical"}), ()),
    "item_group_outside_country_list": (b_two_variants(None, reviews={"country_requirement_unverified"}),
                                        ("catalog", "unlisted")),
    "not_in_catalog": (b_not_in_catalog, ("catalog",)),
    "shipping_unconfirmed": (_simple(_set(shipping=None), (), {"shipping_unconfirmed"}), ("account_none",)),
    "shipping_requirement_unverified": (_simple(_set(shipping=None), (), {"shipping_requirement_unverified"}),
                                        ("account_false", "unlisted")),
    "shipping_lowercase_country": (_simple(m_shipping(lambda t, c: f"{t.lower()}:::4.99 {c}"), (),
                                           {"shipping_format_unverified"}), ()),
    "shipping_price_no_space": (_simple(m_shipping(lambda t, c: f"{t}:::4.99{c}"), (),
                                        {"shipping_format_unverified"}), ()),
    "shipping_extra_parts": (_simple(m_shipping(lambda t, c: f"{t}:CA:Ground:4.99 {c}:1:3"), (),
                                     {"shipping_format_unverified"}), ()),
}

MODES = ("ok",) * 13 + ("none",) * 5 + ("diag_unavailable",) * 2 + ("diag_timeout",) + ("catalog_unavailable",) * 3
TARGETS = ("US", "US", "GB", "CA")
ACCOUNTS = (False, True, None)


def _store_slots(root: Stream, seed: str) -> list[dict]:
    order = root.child("store-order").shuffled(range(STORES))
    stores = []
    for i in range(STORES):
        s = root.child(f"store{i}")
        target = TARGETS[i % 4]
        stores.append({"index": order[i],
                       "target": target, "currency": CURRENCY[target], "account_shipping": ACCOUNTS[i % 3],
                       "mode": MODES[i], "shop_host": f"shop-{_letters(s, 8)}.test",
                       "cdn_host": f"cdn-{_letters(s, 8)}.test"})
    return sorted(stores, key=lambda x: x["index"])


def _fits(st: dict, needs: tuple) -> bool:
    checks = {"catalog": st["mode"] != "catalog_unavailable", "diag": st["mode"] == "ok",
              "listed": st["target"] in APPAREL_COUNTRIES, "unlisted": st["target"] not in APPAREL_COUNTRIES,
              "account_false": st["account_shipping"] is False, "account_none": st["account_shipping"] is None,
              "account_true": st["account_shipping"] is True}
    return all(checks[n] for n in needs)


def _assign(root: Stream, stores: list[dict]) -> list[list[str]]:
    deck = root.child("deck").shuffled([name for name in sorted(CLASSES) for _ in range(PER_CLASS)])
    deck.sort(key=lambda n: sum(_fits(st, CLASSES[n][1]) for st in stores))      # most constrained first (stable)
    slots: list[list[str]] = [[] for _ in stores]
    rot = root.child("rotate")
    for name in deck:
        start = rot.below(len(stores))
        for k in range(len(stores)):
            j = (start + k) % len(stores)
            if len(slots[j]) < INSTANCES_PER_STORE and _fits(stores[j], CLASSES[name][1]):
                slots[j].append(name)
                break
        else:
            raise RuntimeError(f"no store can take {name}")
    return slots


def _hex_free_id(prefix: str, seed: str, *parts) -> str:
    """An opaque id of letters only (the pool's number scan reads hex digits as phone numbers otherwise)."""
    digest = common.sha256_text("|".join([seed, *map(str, parts)]))
    return prefix + "".join(chr(97 + int(c, 16)) for c in digest[:16])


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    stores = _store_slots(root, seed)
    slots = _assign(root, stores)
    subjects, key = [], []
    for st, names in zip(stores, slots):
        st["store_id"] = _hex_free_id("store-", seed, st["index"])
        s = root.child(f"build{st['index']}")
        built = []
        for n in range(CONTROLS_PER_STORE):
            row, product, _v = _one(st, s.child(f"c{n}"))
            built.append(_planted([row], [product]))
        for n, name in enumerate(names):
            build = CLASSES[name][0]
            built.append(build(st, s.child(f"x{n}-{name}")))
        rows, products, issues = [], [], []
        for b in built:
            rows += b["rows"]
            products += b["products"]
            issues += b["issues"]
        rows = s.child("row-order").shuffled(rows)
        products = s.child("product-order").shuffled(products)
        mode = st["mode"]
        if mode == "ok":
            issues.append({"id": f"SKU-{_letters(s.child('stale'), 12, True)}", "severity": "error",
                           "code": "landing_page_error"})          # an item no longer in the feed: not matched
            diagnostics = {"status": "ok", "issues": s.child("issue-order").shuffled(issues)}
        elif mode in ("none", "catalog_unavailable"):
            diagnostics = None
        else:
            diagnostics = {"status": "timeout" if mode == "diag_timeout" else "unavailable"}
        catalog = {"status": "unavailable"} if mode == "catalog_unavailable" else \
            {"status": "ok", "currency": st["currency"], "products": products}
        store_review = {"diag_unavailable": "diagnostics_unavailable", "diag_timeout": "diagnostics_unavailable",
                        "catalog_unavailable": "catalog_unavailable"}.get(mode)
        subjects.append({"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "store_id": st["store_id"],
                         "as_of": AS_OF, "target_country": st["target"], "currency": st["currency"],
                         "account_shipping": st["account_shipping"], "catalog": catalog, "diagnostics": diagnostics,
                         "rows": [r for r, *_ in rows]})
        products_key = []
        for n, (_r, errs, revs, notes) in enumerate(rows, 1):
            revs = set(revs) | ({store_review} if store_review else set())
            verdict = "error" if errs else "needs_review" if revs else "pass"
            products_key.append({"row": n, "verdict": verdict, "errors": sorted(errs), "reviews": sorted(revs),
                                 "notices": sorted(notes)})
        status = {"ok": "complete", "none": "feed_only"}.get(mode, "degraded")
        key.append({"store_id": st["store_id"], "status": status, "reasons": [store_review] if store_review else [],
                    "unmatched_diagnostics": 1 if mode == "ok" else 0, "products": products_key})
    return subjects, key
