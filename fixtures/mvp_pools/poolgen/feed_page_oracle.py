"""Independent re-derivation of SEO-C2's answers from the feed item and page snapshot alone (no planted fields read).

The rules (spec draft v0.1 plus the fixed forms the pool uses), applied in this order:
1. Whole pair, every field ``needs_review``: no page (``page_missing``); the capture marked truncated
   (``page_truncated``); a JSON-LD block that does not parse (``structured_data_unreadable``); the page has variants
   and none carries the feed id as its variant id or SKU (``variant_not_found``), or two do (``variant_ambiguous``).
   A matched variant supplies the price texts, availability text and (when it has one) the image; the page-level buy
   box belongs to the default variant and is not used.
2. Price: expected = the sale price when one is given and its window holds ``checked_at`` (start inclusive, end
   exclusive; no window = always on), else the regular price. ``needs_review`` for: no price text, more than one,
   tax-inclusive display, a microdata block (not read), a text outside the fixed money forms of the page's locale,
   a bare ``$`` outside en-US/en-CA/en-AU, JSON-LD that is not in the canonical shape (``_canonical``: one
   Product with ``@type`` exactly "Product" and allow-listed keys, Offers with ``@type`` exactly "Offer" and
   allow-listed keys, other top-level nodes only of ignored types with no offer, price or product inside, the
   schema.org ``@context`` string only at the top, no ``@id``, ``@graph``, ``schema:`` prefixes or other ``@`` keys),
   zero or several candidate offers (every offer is a candidate unless its ``sku`` is exactly another variant's), an
   offer price or currency it cannot read, a JSON-LD offer disagreeing with the visible price, a bare ``$`` whose
   locale currency is not the feed's. ``mismatch`` for an explicit other currency or another amount.
3. Availability: the feed's value and the page text mapped onto Merchant Center's four values; ``needs_review`` for
   no text, a microdata block, a text outside the fixed list, non-canonical JSON-LD, a JSON-LD offer disagreeing; ``mismatch`` if they differ.
4. Title: NFKC, case and whitespace aside equal (or the page title plus the matched variant's label) is a ``match``;
   the same letters and digits with other punctuation, or one title a word-prefix of the other, ``needs_review``;
   otherwise ``mismatch``.
5. Image: the matched variant's image, else the main image, else og:image. Size query parameters (width, height,
   w, h, size) whose value is digits, or digits "x" digits, are ignored (any other value is part of the address); a query key repeated in either address, ``needs_review``; another host or scheme, a size token in the path, or other query parameters differing,
   ``needs_review``; another path, ``mismatch``.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from . import common

FIELDS = ("availability", "image", "price", "title")
CODES = {"USD", "CAD", "AUD", "GBP", "EUR"}
SEP = {"en": (",", r"\."), "de": (r"\.", ","), "fr": (" ", ",")}
DOLLAR = {"en-US": "USD", "en-CA": "CAD", "en-AU": "AUD"}
PAGE_AVAIL = {"in stock": "in_stock", "available": "in_stock", "ready to ship": "in_stock",
              "out of stock": "out_of_stock", "sold out": "out_of_stock", "currently unavailable": "out_of_stock",
              "unavailable": "out_of_stock", "pre-order": "preorder", "preorder": "preorder",
              "available for pre-order": "preorder", "backorder": "backorder", "on backorder": "backorder",
              "backordered": "backorder"}
LD_AVAIL = {"InStock": "in_stock", "OutOfStock": "out_of_stock", "SoldOut": "out_of_stock", "PreOrder": "preorder",
            "BackOrder": "backorder"}
SIZE_KEYS = {"width", "height", "w", "h", "size"}
# The label vocabulary (written out here, not imported, so the oracle shares nothing with the generator but common).
# The label itself is not re-derived: every other field is.
CASE_LABELS = frozenset((
    "clean", "price_grouped", "price_locale_comma", "price_code_styles", "title_case_space", "image_size_param",
    "low_stock_text", "og_image_differs", "was_price_distractor", "sale_active", "sale_starts_now", "sale_ended",
    "sale_future", "sale_no_dates", "variant_by_sku", "variant_by_id", "title_variant_suffix", "preorder_backorder",
    "price_differs", "sale_not_shown", "sale_shown_after_end", "currency_differs", "stock_oos", "stock_other",
    "title_differs", "image_differs", "variant_differs", "two_faults", "tax_inclusive", "multiple_prices",
    "variant_not_found", "variant_ambiguous", "ld_conflict_price", "ld_conflict_availability", "title_partial",
    "title_punctuation", "availability_unknown", "image_query_differs", "image_host_differs", "image_path_size",
    "dollar_ambiguous", "currency_inferred", "price_unreadable", "microdata", "og_image_fallback",
    "page_value_missing", "page_missing", "page_truncated", "ld_broken", "ld_price_spec", "ld_iri_type",
    "ld_nested_product", "image_size_word", "ld_id_ref", "ld_prefixed_key", "ld_graph_wrap", "ld_untyped_offer",
    "ld_extra_nodes", "ld_side_node", "image_query_repeated", "ld_skuless_single", "ld_skuless_plus_match",
    "ld_two_skuless", "ld_decoy_offer"))
TIME = re.compile(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(Z|[+-]\d\d:\d\d)")


def _instant(text: str) -> datetime:
    m = TIME.fullmatch(text)
    y, mo, d, h, mi, s, z = m.groups()
    tz = timezone.utc if z == "Z" else timezone((1 if z[0] == "+" else -1) * timedelta(hours=int(z[1:3]),
                                                                                       minutes=int(z[4:])))
    return datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), tzinfo=tz)


def _feed_money(text: str) -> tuple[int, str]:
    whole, frac, cur = re.fullmatch(r"(\d+)\.(\d\d) ([A-Z]{3})", text).groups()
    return int(whole) * 100 + int(frac), cur


def _page_money(text: str, locale: str):
    """(cents, currency, explicit) or the reason it cannot be read."""
    g, d = SEP[locale[:2]]
    num = rf"(\d{{1,3}}(?:{g}\d{{3}})+|\d+)(?:{d}(\d\d))?"
    m = re.fullmatch(rf"(US\$|CA\$|A\$|\$)?(?:([A-Z]{{3}}) )?{num}(?: ([A-Z]{{3}}))?", text.strip())
    if not m:
        return "page_price_unreadable"
    sym, before, whole, frac, after = m.groups()
    marks = [x for x in (sym, before, after) if x]
    if len(marks) != 1:
        return "page_price_unreadable"
    amount = int(re.sub(r"\D", "", whole)) * 100 + int(frac or 0)
    if sym == "$":
        if locale not in DOLLAR:
            return "currency_ambiguous"
        return amount, DOLLAR[locale], False
    if sym:
        return amount, {"US$": "USD", "CA$": "CAD", "A$": "AUD"}[sym], True
    code = before or after
    if code not in CODES:
        return "page_price_unreadable"
    return amount, code, True


def _ws(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _tokens(text: str) -> list[str]:
    return re.findall(r"[0-9a-z]+", _ws(text))


def _split_url(url: str):
    m = re.fullmatch(r"(https?)://([a-z0-9.-]+)(/[^?#]*)(?:\?([^#]*))?", url)
    if not m:
        return None
    scheme, host, path, query = m.groups()
    params = sorted(tuple(p.split("=", 1)) for p in (query or "").split("&") if p)
    if len({p[0] for p in params}) != len(params):
        return "repeated"
    # a size parameter is ignored only when its value is digits, or digits "x" digits; a word is part of the identity
    return scheme, host, path, [p for p in params
                                if not (p[0] in SIZE_KEYS and len(p) == 2 and re.fullmatch(r"\d+(?:x\d+)?", p[1]))]


class Number(str):
    """A JSON number as its source text, so the oracle never turns 12e3 into a float."""


def _unique(pairs):
    if len({k for k, _ in pairs}) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def _refuse(name):
    raise ValueError(name)


def _load(text: str):
    return json.loads(text, parse_float=Number, parse_int=Number, parse_constant=_refuse, object_pairs_hook=_unique)


def _is_text(v) -> bool:
    return type(v) is str


# The canonical JSON-LD shape (AEGIS round 2 ruling), written out here independently of the checker.
CONTEXTS = ("https://schema.org", "http://schema.org")
IGNORED = ("BreadcrumbList", "Organization", "WebSite", "WebPage")
PRODUCT_FIELDS = ("@context", "@type", "name", "description", "sku", "gtin", "gtin8", "gtin12", "gtin13", "gtin14",
                  "mpn", "image", "url", "color", "size", "material", "category", "brand", "offers")
OFFER_FIELDS = ("@type", "price", "priceCurrency", "availability", "sku", "url", "itemCondition", "priceValidUntil",
                "seller")
NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,39}")


def _side_node_ok(node, top=True) -> bool:
    if isinstance(node, list):
        return all(_side_node_ok(v, False) for v in node)
    if not isinstance(node, dict):
        return True
    for k, v in node.items():
        if k == "@context" and top:
            if v not in CONTEXTS or not isinstance(v, str):
                return False
        elif k == "@type":
            if not isinstance(v, str) or not NAME.fullmatch(v) or re.search("product|offer", v, re.I):
                return False
        elif not NAME.fullmatch(k) or re.search("price|offer", k, re.I) or not _side_node_ok(v, False):
            return False
    return True


def _small_object(x, types) -> bool:
    return (isinstance(x, dict) and set(x) <= {"@type", "name"} and x.get("@type", types[0]) in types
            and all(_is_text(v) for v in x.values()))


def _canonical(lds: list):
    """The one Product of a canonical set of JSON-LD documents, or None."""
    nodes = []
    for d in lds:
        items = d if isinstance(d, list) else [d]
        if not items or not all(isinstance(n, dict) for n in items):
            return None
        nodes += items
    products = [n for n in nodes if isinstance(n.get("@type"), str) and n["@type"] == "Product"]
    if len(products) != 1:
        return None
    p = products[0]
    if not set(p) <= set(PRODUCT_FIELDS) or ("@context" in p and not (isinstance(p["@context"], str)
                                                                      and p["@context"] in CONTEXTS)):
        return None
    for k, v in p.items():
        if k == "image" and isinstance(v, list) and all(_is_text(i) for i in v):
            continue
        if k == "brand" and _small_object(v, ("Brand", "Organization")):
            continue
        if k not in ("@type", "@context", "offers") and not _is_text(v):
            return None
    offers = p.get("offers", [])
    for o in offers if isinstance(offers, list) else [offers]:
        if not isinstance(o, dict) or not set(o) <= set(OFFER_FIELDS) or o.get("@type") != "Offer":
            return None
        for k, v in o.items():
            if k == "seller":
                if not _small_object(v, ("Organization", "Person")):
                    return None
            elif not _is_text(v) and not (k == "price" and isinstance(v, Number)):
                return None
    if not all(n is p or (isinstance(n.get("@type"), str) and n["@type"] in IGNORED and _side_node_ok(n))
               for n in nodes):
        return None
    return p


def _offer(lds: list, elsewhere: set):
    """The item's offer, "ambiguous", or None (nothing to cross-check). An offer is dropped only when its sku is,
    exactly, another variant's sku (``elsewhere``); every other offer may be this item's (AEGIS round 4)."""
    if not lds:
        return None
    p = _canonical(lds)
    if p is None:
        return "ambiguous"
    offers = p.get("offers", [])
    offers = offers if isinstance(offers, list) else [offers]
    if not offers:
        return None
    candidates = [o for o in offers if o.get("sku", None) not in elsewhere or "sku" not in o]
    return candidates[0] if len(candidates) == 1 else "ambiguous"


def derive(row: dict) -> dict:
    feed, page = row["feed_item"], row["page"]
    every = None
    if page is None:
        every = "page_missing"
    elif page["truncated"]:
        every = "page_truncated"
    lds = []
    if every is None:
        for block in page["structured_data"]:
            if block["format"] == "json-ld":
                try:
                    lds.append(_load(block["text"]))
                except ValueError:
                    every = "structured_data_unreadable"
    variant = None
    if every is None and page["variants"]:
        hits = [v for v in page["variants"] if feed["id"] in (v["variant_id"], v["sku"])]
        if not hits:
            every = "variant_not_found"
        elif len(hits) > 1:
            every = "variant_ambiguous"
        else:
            variant = hits[0]
    if every is not None:
        return {"matched_variant": None, "verdicts": {f: "needs_review" for f in FIELDS},
                "reasons": {f: every for f in FIELDS}}
    microdata = any(b["format"] != "json-ld" for b in page["structured_data"])
    src = variant or page
    elsewhere = {v["sku"] for v in page["variants"] if v is not variant} - ({variant["sku"]} if variant else set())
    offer = _offer(lds, elsewhere)
    out = {"price": _price(row, feed, page, src, offer, microdata),
           "availability": _availability(feed, src, offer, microdata),
           "title": _title(feed, page, variant),
           "image": _image(feed, page, variant)}
    return {"matched_variant": variant["variant_id"] if variant else None,
            "verdicts": {f: out[f][0] for f in FIELDS}, "reasons": {f: out[f][1] for f in FIELDS}}


def _price(row, feed, page, src, offer, microdata):
    regular, cur = _feed_money(feed["price"])
    want = regular
    if feed.get("sale_price") is not None:
        sale, _ = _feed_money(feed["sale_price"])
        on = True
        if feed.get("sale_price_effective_date") is not None:
            a, b = feed["sale_price_effective_date"].split("/")
            on = _instant(a) <= _instant(row["checked_at"]) < _instant(b)
        want = sale if on else regular
    texts = src["price_texts"]
    if not texts:
        return "needs_review", "page_value_missing"
    if len(texts) > 1:
        return "needs_review", "multiple_prices"
    if page["tax_display"] == "included":
        return "needs_review", "tax_inclusive"
    if microdata:
        return "needs_review", "structured_data_unread"
    got = _page_money(texts[0], page["locale"])
    if isinstance(got, str):
        return "needs_review", got
    cents, pcur, explicit = got
    if offer == "ambiguous":
        return "needs_review", "structured_data_ambiguous"
    if offer is not None:
        oprice, ocur = offer.get("price"), offer.get("priceCurrency")
        m = re.fullmatch(r"([0-9]+)(?:\.([0-9]+))?", oprice) if oprice is not None else None
        frac = ((m.group(2) or "") if m else "").rstrip("0")
        if (oprice is not None and (not m or len(m.group(1)) > 15 or len(frac) > 2)) or \
                (ocur is not None and ocur not in CODES | {"NZD", "CHF", "MXN"}):
            return "needs_review", "structured_data_ambiguous"
        ocents = int(m.group(1)) * 100 + int(frac.ljust(2, "0")) if m else None
        if (ocents is not None and ocents != cents) or (ocur is not None and ocur != pcur):
            return "needs_review", "structured_data_conflict"
    if pcur != cur:
        return ("mismatch", "currency_differs") if explicit else ("needs_review", "currency_inferred")
    return ("match", "equal") if cents == want else ("mismatch", "price_differs")


def _availability(feed, src, offer, microdata):
    fv = feed["availability"].replace(" ", "_")
    text = src["availability_text"]
    if text is None:
        return "needs_review", "page_value_missing"
    if microdata:
        return "needs_review", "structured_data_unread"
    t = _ws(text)
    pv = PAGE_AVAIL.get(t) or ("in_stock" if re.fullmatch(r"only [1-9]\d{0,2} left", t) else None)
    if pv is None:
        return "needs_review", "page_availability_unknown"
    if offer == "ambiguous":
        return "needs_review", "structured_data_ambiguous"
    if offer is not None and offer.get("availability") is not None:
        name = offer["availability"]
        for prefix in ("https://schema.org/", "http://schema.org/"):     # one prefix at most
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
        if name not in LD_AVAIL:
            return "needs_review", "structured_data_ambiguous"
        if LD_AVAIL[name] != pv:
            return "needs_review", "structured_data_conflict"
    return ("match", "equal") if pv == fv else ("mismatch", "availability_differs")


def _title(feed, page, variant):
    if page["title"] is None:
        return "needs_review", "page_value_missing"
    f, p = _ws(feed["title"]), _ws(page["title"])
    if f == p:
        return "match", "equal"
    if variant is not None:
        label = _ws(variant["label"])
        if f in (f"{p} {label}", f"{p} - {label}", f"{p}, {label}"):
            return "match", "variant_label"
    ft, pt = _tokens(feed["title"]), _tokens(page["title"])
    if ft == pt:
        return "needs_review", "title_punctuation"
    short, long_ = sorted((ft, pt), key=len)
    if short and long_[: len(short)] == short:
        return "needs_review", "title_partial"
    return "mismatch", "title_differs"


def _image(feed, page, variant):
    url = (variant or {}).get("image_url") or page["image_url"] or page["og_image"]
    if url is None:
        return "needs_review", "page_value_missing"
    a, b = _split_url(feed["image_link"]), _split_url(url)
    if a is None or b is None:
        return "needs_review", "image_url_unreadable"
    if "repeated" in (a, b):
        return "needs_review", "image_query_repeated"
    if a[:2] != b[:2]:
        return "needs_review", "image_host_differs"
    if a[2] != b[2]:
        size = re.compile(r"_\d{1,4}x\d{0,4}$")
        if size.sub("", a[2]) == size.sub("", b[2]):
            return "needs_review", "image_size_path"
        return "mismatch", "image_differs"
    if a[3] != b[3]:
        return "needs_review", "image_query_differs"
    return "match", "equal"


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by = {k["pair_id"]: k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(s["pair_id"] for s in subjects):
        errors.append("answer rows do not match the subjects one to one")
    for s in subjects:
        k = by.get(s["pair_id"])
        if k is None:
            continue
        try:
            want = {"pair_id": s["pair_id"], "case": k.get("case"), **derive(s)}
        except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
            errors.append(f"{s['pair_id']}: the subject is not in the pool's form ({type(exc).__name__})")
            continue
        if k.get("case") not in CASE_LABELS:
            errors.append(f"{s['pair_id']}: unknown case label {k.get('case')!r}")
        if common.differs(k, want):
            errors.append(f"{s['pair_id']}: key {k} vs derived {want}")
    return errors
