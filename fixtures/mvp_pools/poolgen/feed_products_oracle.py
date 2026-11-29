"""Independent re-derivation of SEO-C1's answers: read each store's feed rows, catalog snapshot and diagnostics,
apply the feed rules below, and rebuild every field of every answer row. It never reads the planted class, and it
shares nothing with the generator or the agent beyond ``common``.

The rules (each code is an error, a review or a notice; a row with any error is "error", else with any review
"needs_review", else "pass"):
- required: id, title, description, link, image_link, availability, price (missing: absent or blank);
  id over 50 characters, title over 150, description over 5000; an id used by two rows (id_duplicate).
- links: an absolute http(s) URL whose characters are all RFC 3986 URI characters, at most 2000 long.
- price: "<number> <CODE>" with up to 2 decimals. A number with another currency token is currency_invalid; no
  readable number is amount_invalid; a format variant (no space, code first, no code, "$", thousands or decimal
  commas, a lowercase code, more decimals, a minus sign) or a zero price needs review; a 3-letter code not in the
  ISO 4217 list needs review; a code other than the store's currency needs review.
- availability: in_stock, out_of_stock, preorder, backorder; a case, space or underscore variant needs review;
  preorder without availability_date is an error, backorder without one needs review; an availability_date that is
  not a full date-time with an offset, or is before as_of, needs review.
- GTIN: digits with ASCII spaces or hyphens between them need review (gtin_formatting) and are judged on the
  digits; otherwise digits only; not all zeros (gtin_invalid), 8/12/13/14 long; then on the 14-digit zero-padded form: the
  GS1 check digit; after an indicator 0, a prefix of 02, 04 or 2 is restricted and 98-99 a coupon; a GTIN-8 form
  (00000 after the indicator) starting 0 or 2, 05 after the indicator, indicator 9, or a restricted or coupon prefix
  after another indicator need review.
- identifiers (condition absent or "new"): no brand is brand_missing, neither gtin nor mpn is identifier_missing,
  when identifier_exists is "yes" or absent; no brand with a gtin whose digits (spaces and hyphens removed) are a
  valid ISBN-13 or ISBN-10 is always the review brand_unverified, never brand_missing; any other
  identifier_exists turns those into a review; identifier_exists "no" with a gtin or mpn, or without a brand,
  needs review.
- apparel (google_product_category "Apparel & Accessories" or 166; size also under "> Clothing" / "> Shoes" or
  1604 / 187): color, gender, age_group (and size) are errors when missing in a listed country, reviews elsewhere;
  no category, a numeric id outside those three, or a text path whose first segment is not exactly a taxonomy
  top-level name, with any of the four missing needs review.
- shipping: no entry whose country (any case) is the target, and no account shipping, is an error when the account has none and the target is listed, a review when
  the account setting is unknown or the target is not listed; each value "C:R:S:<price>" with a two-letter
  country; a shipping ISO code other than the price's needs review.
- currency: a price or sale_price ISO code other than the target country's own (or a target outside the table)
  needs review (currency_country_unverified).
- sale: sale_price as a price (sale_price_invalid); window "start/end" of full date-times with offsets; other
  date-like ends on a real date (date-only, naive, fractions, "+05", second 60, 24:00, any time the strict parse
  rejects), or end not after start, need review; only ends that are not date-like or not real dates are errors; as_of exactly on start or end needs review; a valid window that
  does not hold as_of is the notice sale_not_active; sale not lower than price needs review.
- catalog (when the catalog is available, for rows with a unique id of at most 50 characters): no variant with that
  offer_id needs review; the effective price (an active sale, else the price) unequal to the catalog price is
  price_mismatch; in_stock while tracked, at or below 0 and "deny" is availability_mismatch ("continue": review);
  out_of_stock while untracked or above 0 needs review; a valid catalog barcode that the feed lacks or contradicts
  needs review; a used or refurbished catalog product without condition is condition_missing; two or more rows of
  one catalog product without item_group_id is item_group_id_missing (listed) or a review.
- variants sharing an item_group_id with identical color/size/gender/age_group/material/pattern need review.
- diagnostics: an issue of severity "error" on a row's id is mc_reported, "warning" the notice mc_warning; unmatched
  issues are counted. Diagnostics unavailable or timed out, or the catalog unavailable, adds a review to every row
  and makes the store "degraded".
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from . import common

LISTED = {"BR", "FR", "DE", "JP", "GB", "US"}
ISO_4217 = set("""AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD
CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL
HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA
MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF
SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS
VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWL""".split())
AVAIL = {"in_stock", "out_of_stock", "preorder", "backorder"}
TOP = {"Animals & Pet Supplies", "Apparel & Accessories", "Arts & Entertainment", "Baby & Toddler",
       "Business & Industrial", "Cameras & Optics", "Electronics", "Food, Beverages & Tobacco", "Furniture",
       "Hardware", "Health & Beauty", "Home & Garden", "Luggage & Bags", "Mature", "Media", "Office Supplies",
       "Religious & Ceremonial", "Software", "Sporting Goods", "Toys & Games", "Vehicles & Parts"}
OWN_CURRENCY = {"US": "USD", "GB": "GBP", "CA": "CAD", "DE": "EUR", "FR": "EUR", "JP": "JPY", "BR": "BRL",
                "AU": "AUD", "MX": "MXN"}
URI_CHARS = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
NUM = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
CUR = r"(?:[A-Za-z]{3}|\$)"
DT = re.compile(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)(?::(\d\d))?(Z|[+-]\d\d:?\d\d)")
LOOSE_DT = re.compile(r"\d{4}-\d\d-\d\d(?:[T ][0-9:.,+\-Z]*)?")


def _txt(row, k):
    v = row.get(k)
    if isinstance(v, list):
        return v
    return v.strip() if isinstance(v, str) else ""


def _price(v: str, store_cur: str, zero_ok: bool):
    """(kind, amount, code): kind is ok, review, unrecognized, not_target, currency_invalid or amount_invalid."""
    m = re.fullmatch(r"(\d+(?:\.\d{1,2})?) ([A-Z]{3})", v)
    if m:
        amount, code = Decimal(m.group(1)), m.group(2)
        if code not in ISO_4217:
            return "unrecognized", amount, code
        if amount == 0 and not zero_ok:
            return "review", amount, code
        if store_cur is not None and code != store_cur:
            return "not_target", amount, code
        return "ok", amount, code
    if re.fullmatch(rf"-?\s*(?:{CUR}\s*-?\s*{NUM}|{NUM}\s*{CUR}?)", v):
        return "review", None, None
    if re.fullmatch(rf"{NUM}\s+\S+|\S+\s+{NUM}", v):
        return "currency_invalid", None, None
    return "amount_invalid", None, None


def _dt(v: str):
    m = DT.fullmatch(v)
    if not m:
        return None
    y, mo, d, h, mi, sec, off = m.groups()
    try:
        base = datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0), tzinfo=timezone.utc)
    except ValueError:
        return None
    if off != "Z":
        sign = 1 if off[0] == "+" else -1
        digits = off[1:].replace(":", "")
        if int(digits[:2]) > 23 or int(digits[2:]) > 59:
            return None
        try:
            base -= sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
        except OverflowError:
            return None                       # outside the datetime range in UTC: a review, never a crash
    return base


def _end_kind(v: str) -> str:
    """error only when not date-like or not a real calendar date; ok when strict and parsed; else review."""
    if not LOOSE_DT.fullmatch(v):
        return "error"
    try:
        datetime(int(v[:4]), int(v[5:7]), int(v[8:10]))
    except ValueError:
        return "error"
    return "ok" if _dt(v) is not None else "review"


def _book(v: str) -> bool:
    """A valid ISBN-13 (also with a leading 0) or ISBN-10 once spaces and hyphens are removed."""
    d = "".join(c for c in v if c not in " -")
    if len(d) in (13, 14) and d.isdigit() and d.lstrip("0")[:3] in ("978", "979") and len(d.lstrip("0")) == 13:
        x = [int(c) for c in d[-13:]]
        return (10 - sum(n * (1 if i % 2 == 0 else 3) for i, n in enumerate(x[:-1])) % 10) % 10 == x[-1]
    if len(d) == 10 and d[:9].isdigit() and (d[9].isdigit() or d[9] in "Xx"):
        vals = [int(c) for c in d[:9]] + [10 if d[9] in "Xx" else int(d[9])]
        return sum(w * n for w, n in zip(range(10, 0, -1), vals)) % 11 == 0
    return False


def _gtin(v: str):
    """(errors, reviews, normalised 14 digits or None). Prefix and check rules read the 14-digit form."""
    if not v.isascii() or not v.isdigit():
        return {"gtin_not_numeric"}, set(), None
    if v.strip("0") == "":
        return {"gtin_invalid"}, set(), None
    if len(v) not in (8, 12, 13, 14):
        return {"gtin_length"}, set(), None
    errs, revs = set(), set()
    full = v.rjust(14, "0")
    digits = [int(c) for c in full]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(digits[:-1])))
    if (10 - total % 10) % 10 != digits[-1]:
        errs.add("gtin_check_digit")
    ind, body = full[0], full[1:]
    if body[:5] == "00000":
        if body[5] in "02":
            revs.add("gtin_prefix_unverified")
    elif body.startswith(("02", "04", "2")):
        errs.add("gtin_restricted_prefix") if ind == "0" else revs.add("gtin_prefix_unverified")
    elif body.startswith(("98", "99")):
        errs.add("gtin_coupon_prefix") if ind == "0" else revs.add("gtin_prefix_unverified")
    elif body.startswith("05"):
        revs.add("gtin_prefix_unverified")
    if ind == "9":
        revs.add("gtin_prefix_unverified")
    return errs, revs, (full if not errs and not revs else None)


def _url_ok(v: str) -> bool:
    return (len(v) <= 2000 and URI_CHARS.fullmatch(v) is not None
            and re.match(r"(?i)https?://[^/?#]+", v) is not None)


def _category(v: str):
    """(apparel, size_required, known)."""
    if not v:
        return False, False, False
    if v.isdigit():
        return v in ("166", "1604", "187"), v in ("1604", "187"), v in ("166", "1604", "187")
    seg = [" ".join(x.split()) for x in v.split(">")]
    if seg[0] not in TOP:
        return False, False, False
    apparel = seg[0] == "Apparel & Accessories"
    return apparel, apparel and len(seg) > 1 and seg[1].lower() in ("clothing", "shoes"), True


def _row(row, store, as_of, dup_ids, catalog_by_offer, product_rows):
    errs, revs, notes = set(), set(), set()
    g = lambda k: _txt(row, k)          # noqa: E731
    target, cur = store["target_country"], store["currency"]
    rid = g("id")
    for k in ("id", "title", "description", "link", "image_link", "availability", "price"):
        if not g(k):
            errs.add(f"{k}_missing")
    if len(rid) > 50:
        errs.add("id_too_long")
    if rid and rid in dup_ids:
        errs.add("id_duplicate")
    if len(g("title")) > 150:
        errs.add("title_too_long")
    if len(g("description")) > 5000:
        errs.add("description_too_long")
    for k in ("link", "image_link"):
        if g(k) and not _url_ok(g(k)):
            errs.add(f"{k}_invalid")
    for k in ("price", "sale_price"):
        m = re.fullmatch(r"\d+(?:\.\d{1,2})? ([A-Z]{3})", g(k))
        if m and m.group(1) in ISO_4217 and OWN_CURRENCY.get(target) != m.group(1):
            revs.add("currency_country_unverified")
    # price
    price_kind, price_amt = None, None
    if g("price"):
        price_kind, price_amt, _c = _price(g("price"), cur, False)
        errs |= {"currency_invalid": {"price_currency_invalid"}, "amount_invalid": {"price_amount_invalid"}}.get(
            price_kind, set())
        revs |= {"review": {"price_format_unverified"}, "unrecognized": {"currency_unrecognized"},
                 "not_target": {"currency_not_target"}}.get(price_kind, set())
    # sale
    sale_state = "none"                 # none, unusable, active, inactive
    sale_amt = None
    if g("sale_price"):
        k, sale_amt, _c = _price(g("sale_price"), cur, False)
        if k in ("currency_invalid", "amount_invalid"):
            errs.add("sale_price_invalid")
        elif k == "review":
            revs.add("price_format_unverified")
        elif k == "unrecognized":
            revs.add("currency_unrecognized")
        elif k == "not_target":
            revs.add("currency_not_target")
        sale_state = "active" if k == "ok" else "unusable"
        win = g("sale_price_effective_date")
        if win:
            parts = win.split("/")
            if len(parts) != 2:
                errs.add("sale_price_effective_date_invalid")
                sale_state = "unusable"
            else:
                a, b = (_dt(p.strip()) for p in parts)
                kinds = {_end_kind(p.strip()) for p in parts}
                if kinds != {"ok"}:
                    if "error" in kinds:
                        errs.add("sale_price_effective_date_invalid")
                    else:
                        revs.add("sale_window_unverified")
                    sale_state = "unusable"
                elif b <= a:
                    revs.add("sale_window_unverified")
                    sale_state = "unusable"
                elif as_of in (a, b):
                    revs.add("sale_window_boundary")
                    sale_state = "unusable"
                elif not (a < as_of < b):
                    notes.add("sale_not_active")
                    if sale_state == "active":
                        sale_state = "inactive"
        if k == "ok" and price_kind == "ok" and sale_amt >= price_amt:
            revs.add("sale_price_not_lower")
    # availability
    av = g("availability")
    if av and av not in AVAIL:
        low = av.lower().replace(" ", "_").replace("-", "_")
        if low in AVAIL or low.replace("_", "") in {a.replace("_", "") for a in AVAIL}:
            revs.add("value_format_unverified")
        else:
            errs.add("availability_invalid")
    if av in ("preorder", "backorder"):
        date = g("availability_date")
        if not date:
            (errs if av == "preorder" else revs).add("availability_date_missing" if av == "preorder"
                                                     else "availability_date_unverified")
        elif _dt(date) is None:
            revs.add("availability_date_unverified")
        elif _dt(date) < as_of:
            revs.add("availability_date_past")
    # enums
    for k, allowed, code in (("condition", {"new", "refurbished", "used"}, "condition_invalid"),
                             ("gender", {"male", "female", "unisex"}, "gender_invalid"),
                             ("age_group", {"newborn", "infant", "toddler", "kids", "adult"}, "age_group_invalid"),
                             ("identifier_exists", {"yes", "no"}, "identifier_exists_invalid")):
        v = g(k)
        if v and v not in allowed:
            extra = {"true", "false"} if k == "identifier_exists" else set()
            if v.lower() in allowed | extra:
                revs.add("value_format_unverified")
            else:
                errs.add(code)
    # gtin
    gtin14 = None
    gv = g("gtin")
    if gv and re.fullmatch(r"[0-9][0-9 -]*[0-9]", gv) and (" " in gv or "-" in gv):
        revs.add("gtin_formatting")              # the agent's rule: judged on the digits, never passed
        e, r, _g14 = _gtin(gv.replace(" ", "").replace("-", ""))
        errs |= e
        revs |= r
    elif gv:
        e, r, gtin14 = _gtin(gv)
        errs |= e
        revs |= r
    # identifiers
    ie = g("identifier_exists")
    if not g("condition") or g("condition").lower() == "new":
        if ie == "no":
            if g("gtin") or g("mpn") or not g("brand"):
                revs.add("identifier_exists_unverified")
        else:
            lacking = []
            if not g("brand") and g("gtin") and _book(g("gtin")):
                revs.add("brand_unverified")
            elif not g("brand"):
                lacking.append("brand_missing")
            if not g("gtin") and not g("mpn"):
                lacking.append("identifier_missing")
            if lacking:
                if ie in ("", "yes"):
                    errs |= set(lacking)
                else:
                    revs.add("identifier_exists_unverified")
    # apparel
    apparel, size_req, known = _category(g("google_product_category"))
    needed = ["color", "gender", "age_group"] + (["size"] if size_req else [])
    if apparel:
        for k in needed:
            if not g(k):
                (errs.add(f"{k}_missing") if target in LISTED else revs.add("country_requirement_unverified"))
    elif not known and any(not g(k) for k in ("color", "gender", "age_group", "size")):
        revs.add("category_unverified")
    # shipping
    ship = row.get("shipping")
    ship = [ship] if isinstance(ship, str) else (ship or [])
    ship = [x.strip() for x in ship if x.strip()]
    if store["account_shipping"] is not True and not any(x.split(":")[0].upper() == target for x in ship):
        acct = store["account_shipping"]
        if acct is None:
            revs.add("shipping_unconfirmed")
        elif acct is False:
            (errs.add("shipping_missing") if target in {"US", "GB", "DE", "FR", "JP"}
             else revs.add("shipping_requirement_unverified"))
    for x in ship:
        parts = x.split(":")
        if len(parts) < 4:
            errs.add("shipping_invalid")
            continue
        if len(parts) > 4:
            revs.add("shipping_format_unverified")
            continue
        country, price = parts[0], parts[3].strip()
        if not re.fullmatch(r"[A-Za-z]{2}", country):
            errs.add("shipping_invalid")
            continue
        if not country.isupper() or country not in {"US", "GB", "CA", "DE", "FR", "JP", "BR", "AU", "MX"}:
            revs.add("shipping_format_unverified")
        k, _a, ship_code = _price(price, None, True) if price else ("amount_invalid", None, None)
        if k in ("currency_invalid", "amount_invalid"):
            errs.add("shipping_invalid")
        elif k != "ok":
            revs.add("shipping_format_unverified")
        pm = re.fullmatch(r"\d+(?:\.\d{1,2})? ([A-Z]{3})", g("price"))
        if k == "ok" and pm and pm.group(1) in ISO_4217 and ship_code != pm.group(1):
            revs.add("shipping_currency_unverified")
    # catalog
    if catalog_by_offer is not None and rid and len(rid) <= 50 and rid not in dup_ids:
        hit = catalog_by_offer.get(rid)
        if hit is None:
            revs.add("not_in_catalog")
        else:
            product, var = hit
            if price_kind == "ok" and sale_state in ("none", "active", "inactive"):
                eff = sale_amt if sale_state == "active" else price_amt
                if eff != Decimal(var["price"]):
                    errs.add("price_mismatch")
            tracked, qty, pol = var["inventory_tracked"], var["inventory_quantity"], var["inventory_policy"]
            if av == "in_stock" and tracked and qty <= 0:
                (errs.add("availability_mismatch") if pol == "deny" else revs.add("availability_unconfirmed"))
            if av == "out_of_stock" and (not tracked or qty > 0):
                revs.add("availability_unconfirmed")
            bc = var["barcode"]
            bc_ok = _gtin(bc)[2] if bc else None
            if bc_ok:
                if not g("gtin"):
                    revs.add("gtin_in_catalog_not_in_feed")
                elif gtin14 and gtin14 != bc_ok:
                    revs.add("gtin_catalog_differs")
            if product["condition"] in ("used", "refurbished") and not g("condition"):
                errs.add("condition_missing")
            if len(product_rows[product["product_id"]]) >= 2 and not g("item_group_id"):
                (errs.add("item_group_id_missing") if target in LISTED else revs.add("country_requirement_unverified"))
    return errs, revs, notes


def derive(store: dict) -> dict:
    as_of = _dt(store["as_of"])
    rows = store["rows"]
    ids = [_txt(r, "id") for r in rows]
    dup_ids = {i for i in ids if i and ids.count(i) > 1}
    cat = store["catalog"]
    by_offer, product_rows = None, {}
    if cat["status"] == "ok":
        by_offer = {v["offer_id"]: (p, v) for p in cat["products"] for v in p["variants"]}
        for i in ids:
            if i and len(i) <= 50 and i not in dup_ids and i in by_offer:
                product_rows.setdefault(by_offer[i][0]["product_id"], []).append(i)
        for p in cat["products"]:
            product_rows.setdefault(p["product_id"], [])
    diag = store["diagnostics"]
    reasons = []
    if diag is not None and diag["status"] != "ok":
        reasons.append("diagnostics_unavailable")
    if cat["status"] != "ok":
        reasons.append("catalog_unavailable")
    issues = diag["issues"] if diag is not None and diag["status"] == "ok" else []
    groups: dict = {}
    for n, r in enumerate(rows):
        if _txt(r, "item_group_id"):
            attrs = tuple(_txt(r, k) for k in ("color", "size", "gender", "age_group", "material", "pattern"))
            groups.setdefault((_txt(r, "item_group_id"), attrs), []).append(n)
    twins = {n for members in groups.values() if len(members) > 1 for n in members}
    out = []
    for n, row in enumerate(rows, 1):
        errs, revs, notes = _row(row, store, as_of, dup_ids, by_offer, product_rows)
        for iss in issues:
            if ids[n - 1] and iss["id"] == ids[n - 1]:
                (errs.add("mc_reported") if iss["severity"] == "error" else notes.add("mc_warning"))
        if n - 1 in twins:
            revs.add("variant_attributes_identical")
        revs |= set(reasons)
        verdict = "error" if errs else "needs_review" if revs else "pass"
        out.append({"row": n, "verdict": verdict, "errors": sorted(errs), "reviews": sorted(revs),
                    "notices": sorted(notes)})
    status = "degraded" if reasons else "complete" if diag is not None else "feed_only"
    unmatched = sum(1 for iss in issues if iss["id"] not in set(ids))
    return {"store_id": store["store_id"], "status": status, "reasons": reasons, "unmatched_diagnostics": unmatched,
            "products": out}


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by = {k["store_id"]: k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(s["store_id"] for s in subjects):
        errors.append("answer rows do not match the stores one to one")
    for s in subjects:
        want = derive(s)
        got = by.get(s["store_id"])
        if common.differs(got, want):
            if got is None:
                errors.append(f"{s['store_id']}: no answer row")
                continue
            bad = [(w["row"], g, w) for g, w in zip(got.get("products", []), want["products"]) if common.differs(g, w)]
            errors.append(f"{s['store_id']}: key differs from the data ({bad[:2] or 'store fields'})")
    return errors
