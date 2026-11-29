"""Feed-vs-page pairs for SEO-C2 (feed-vs-page consistency checker, spec draft v0.1).

Each subject row is one product-feed item and the snapshot of its live product page as a fetcher would hand it over
(no fetching here): the page's title, its visible price texts, availability text, main and og:image addresses, its
variant selectors, its structured data as given (JSON-LD text, or a microdata block), its locale, a tax-display note,
and whether the capture was cut short. Time is an input (``checked_at``), so a sale window can be judged.

The answer for every pair is one verdict per field (``price``, ``availability``, ``title``, ``image``): ``match``,
``mismatch`` or ``needs_review``, with a reason code, and the variant the feed item was matched to (by id or SKU,
never by position). Ground truth is planted: each case below changes the page (or the feed) in one known way and
records the planted verdicts; ``feed_page_oracle`` re-derives every one of them from the subject data alone.

Classes (per seed, shuffled):
- clean controls and "not a fault" traps: currency formatting (``$1,299.00`` vs ``1299.00 USD``, ``US$``/``CA$``/``A$``,
  ISO code before or after, comma decimals in de-DE and fr-FR), title case and whitespace, numeric image size query
  parameters, "Only N left", an og:image that differs from the main image, a struck-through "was" price, sale windows
  (active, starting exactly now, ended exactly now, not started, no dates), variants matched by SKU and by variant
  id where the default (first) variant differs, a feed title carrying the variant label, preorder and backorder,
  og:image used when the page has no main image, canonical JSON-LD with ignored node types (a BreadcrumbList, an
  Organization) beside the product;
- planted mismatches: price, an active sale not shown, a sale still shown after it ended, an explicit other currency,
  out of stock on the page while in stock in the feed (and other availability differences), title, image path, the
  matched variant differing while the first variant agrees with the feed, and two faults at once;
- needs-review cases: tax-inclusive display, several prices on the page (single and bundle), a feed id no variant
  carries, a feed id that is one variant's SKU and another's id, structured data that disagrees with the visible
  price or availability, JSON-LD outside the canonical shape (``schema:Product``/``schema:Offer`` types, a key the
  checker does not read such as ``priceSpecification`` or ``lowPrice``/``highPrice``, a product nested under a page's
  ``mainEntity``, an ``@id`` on the offer or product, a ``schema:``-prefixed property key, a ``@graph`` wrapper, an
  offer without ``@type``, a disallowed node beside the product), a sku-less offer beside the item's own offer or
  two sku-less offers, a disagreeing decoy offer with an empty, look-alike or unknown sku on product and variant
  pages (ambiguous: zero or several candidate offers), a single sku-less offer (read as the item's), an image size parameter holding a word
  (``size=large``, ``width=auto``), a repeated image query key, a partial title, a punctuation-only title difference, an availability text outside the
  fixed set, an image whose other query parameters, host or size-in-path differ, a bare ``$`` outside a dollar locale,
  a bare ``$`` whose locale currency is not the feed's, a price text that cannot be read, microdata the checker
  does not read, a page with no price text, availability text, title or image;
- dependency failures (fail closed): no page snapshot, a snapshot marked truncated, JSON-LD text cut off mid-way.

Fixture-safety limits on the pool (by construction, from the shared scan in tests/test_pools.py): only printable
ASCII, so no currency signs but ``$`` (euro and pound appear only as ISO codes); JSON-LD carries no ``@context`` and
uses bare schema.org availability names (the scan refuses any non-reserved host, ``schema.org`` included); image
paths carry no file extension (``name.jpg`` reads as a host to the scan); a sale window's start is always written
in UTC (an offset there joins two times' digits into a run the scan reads as a card number), so UTC offsets appear
only on a window's end. ``checked_at`` is always UTC.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from . import common
from .common import Stream

POOL_ID = "feed-page"
FIELDS = ("availability", "image", "price", "title")

LOCALE_CURRENCY = {"en-US": "USD", "en-CA": "CAD", "en-AU": "AUD", "en-GB": "GBP", "de-DE": "EUR", "fr-FR": "EUR"}
BASE_LOCALES = ("en-US",) * 5 + ("en-CA", "en-AU", "en-GB", "de-DE", "fr-FR")
SEPARATORS = {"en": (",", "."), "de": (".", ","), "fr": (" ", ",")}          # (group, decimal)
DOLLAR_LOCALES = {"en-US": "USD", "en-CA": "CAD", "en-AU": "AUD"}
DOLLAR_PREFIX = {"USD": "US$", "CAD": "CA$", "AUD": "A$"}

ADJ = ("Heated", "Plush", "Orthopedic", "Washable", "Cozy", "Modern", "Classic", "Deluxe")
MAT = ("Fleece", "Velvet", "Cotton", "Sherpa", "Bamboo", "Canvas", "Wool", "Felt")
NOUN = ("Cat Bed", "Cat Tree", "Scratching Post", "Pet Blanket", "Litter Mat", "Cat Hoodie", "Window Perch",
        "Toy Bundle")
SIZES = (("Small", "S"), ("Medium", "M"), ("Large", "L"))
COLORS = (("Grey", "G"), ("Cream", "C"), ("Black", "B"))
EXTRA_TITLE_WORDS = ("XL", "2 Pack", "for Indoor Cats", "Gift Set")

AVAIL_TEXT = {
    "in_stock": ("In stock", "In Stock", "IN STOCK", "Available", "Ready to ship"),
    "out_of_stock": ("Out of stock", "Sold out", "Sold Out", "Currently unavailable"),
    "preorder": ("Pre-order", "Preorder", "Available for pre-order"),
    "backorder": ("Backorder", "On backorder", "Backordered"),
}
UNKNOWN_AVAIL_TEXT = ("Ships soon", "Limited stock", "Coming soon")
LD_AVAIL = {"in_stock": ("InStock",), "out_of_stock": ("OutOfStock", "SoldOut"), "preorder": ("PreOrder",),
            "backorder": ("BackOrder",)}
FEED_AVAIL = {"in_stock": ("in_stock", "in stock"), "out_of_stock": ("out_of_stock", "out of stock"),
              "preorder": ("preorder",), "backorder": ("backorder",)}
WIDTHS = (600, 800, 1000, 1200)
CHECK_TIMES = (datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc), datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc),
               datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc))
OFFSETS = (0, 60, -480)            # minutes east of UTC used to write a sale window's end ("Z", "+01:00", "-08:00")

# (case, count). Order here is only the definition order; rows are shuffled per seed.
CASES = (
    ("clean", 50), ("price_grouped", 20), ("price_locale_comma", 20), ("price_code_styles", 15),
    ("title_case_space", 20), ("image_size_param", 20), ("low_stock_text", 10), ("og_image_differs", 10),
    ("was_price_distractor", 10), ("sale_active", 15), ("sale_starts_now", 5), ("sale_ended", 5),
    ("sale_future", 5), ("sale_no_dates", 5), ("variant_by_sku", 20), ("variant_by_id", 10),
    ("title_variant_suffix", 10), ("preorder_backorder", 10),
    ("price_differs", 20), ("sale_not_shown", 10), ("sale_shown_after_end", 5), ("currency_differs", 5),
    ("stock_oos", 20), ("stock_other", 10), ("title_differs", 20), ("image_differs", 20),
    ("variant_differs", 10), ("two_faults", 10),
    ("tax_inclusive", 10), ("multiple_prices", 10), ("variant_not_found", 5), ("variant_ambiguous", 5),
    ("ld_conflict_price", 5), ("ld_conflict_availability", 5), ("ld_price_spec", 5), ("ld_iri_type", 5),
    ("ld_nested_product", 5), ("image_size_word", 5), ("ld_id_ref", 5), ("ld_prefixed_key", 5),
    ("ld_graph_wrap", 5), ("ld_untyped_offer", 5), ("ld_extra_nodes", 10), ("ld_side_node", 5),
    ("ld_skuless_single", 10), ("ld_skuless_plus_match", 5), ("ld_two_skuless", 5), ("ld_decoy_offer", 10),
    ("image_query_repeated", 5), ("title_partial", 10), ("title_punctuation", 5),
    ("availability_unknown", 5), ("image_query_differs", 5), ("image_host_differs", 5), ("image_path_size", 5),
    ("dollar_ambiguous", 3), ("currency_inferred", 3), ("price_unreadable", 5), ("microdata", 5),
    ("og_image_fallback", 5), ("page_value_missing", 8),
    ("page_missing", 10), ("page_truncated", 10), ("ld_broken", 5),
)
CASE_NAMES = tuple(c for c, _ in CASES)


def _letters(s: Stream, n: int) -> str:
    return "".join(chr(97 + s.below(26)) for _ in range(n))


def _when(dt: datetime, offset_min: int) -> str:
    """ISO 8601 with "Z" or a +HH:MM offset; the instant is the same either way."""
    if offset_min == 0:
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    local = dt.astimezone(timezone(timedelta(minutes=offset_min)))
    sign = "+" if offset_min > 0 else "-"
    hh, mm = divmod(abs(offset_min), 60)
    return local.strftime("%Y-%m-%dT%H:%M:%S") + f"{sign}{hh:02d}:{mm:02d}"


def amount_text(cents: int, locale: str, *, grouped: bool = True, decimals: bool = True) -> str:
    group, dec = SEPARATORS[locale[:2]]
    whole = str(cents // 100)
    if grouped:
        parts = []
        while len(whole) > 3:
            parts.insert(0, whole[-3:])
            whole = whole[:-3]
        whole = group.join([whole, *parts])
    return whole + (f"{dec}{cents % 100:02d}" if decimals else "")


def price_text(cents: int, currency: str, locale: str, style: str, *, grouped: bool = True,
               decimals: bool = True) -> str:
    a = amount_text(cents, locale, grouped=grouped, decimals=decimals)
    if style == "sym":
        return "$" + a
    if style == "xsym":
        return DOLLAR_PREFIX[currency] + a
    if style == "code_before":
        return f"{currency} {a}"
    return f"{a} {currency}"


def _default_style(locale: str, currency: str) -> str:
    return "sym" if DOLLAR_LOCALES.get(locale) == currency else "code_after"


def _feed_money(cents: int, currency: str) -> str:
    return f"{cents // 100}.{cents % 100:02d} {currency}"


def _ld_money(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _image(host: str, path: str, query: str) -> str:
    return f"https://{host}/img/{path}" + (f"?{query}" if query else "")


def _base(s: Stream, *, variants: bool, locale: str | None = None, min_cents: int = 1500) -> tuple[dict, dict]:
    """A consistent feed item and page model; cases then change one known thing."""
    locale = locale or s.pick(BASE_LOCALES)
    currency = LOCALE_CURRENCY[locale]
    shop = _letters(s, 6)
    host, cdn = f"shop-{shop}.test", f"cdn.shop-{shop}.test"
    adj, mat, noun = s.pick(ADJ), s.pick(MAT), s.pick(NOUN)
    title = f"{adj} {mat} {noun}"
    slug = common.slugify(title)
    cents = s.between(min_cents // 100, 2499) * 100 + s.pick((0, 0, 50, 95, 99))
    code = "".join(w[0] for w in title.split()).upper()
    width = s.pick(WIDTHS)
    pm = {"locale": locale, "currency": currency, "host": host, "cdn": cdn, "title": title, "slug": slug,
          "style": _default_style(locale, currency), "grouped": True, "decimals": True,
          "main_image": _image(cdn, slug, f"width={s.pick(WIDTHS)}"),
          "og_image": None, "tax_display": s.pick(("not_shown", "not_shown", "excluded")), "was_cents": None,
          "variants": [], "product": None, "structured": s.pick(("json-ld",) * 7 + ("none",) * 3),
          "ld_override": {}, "truncated": False, "ld_cut": False, "price_texts": None, "avail_text": None,
          "match_index": None}
    if s.chance(1, 2):
        pm["og_image"] = _image(cdn, slug, f"width={s.pick(WIDTHS)}")
    feed = {"id": f"SKU-{code}-{s.between(10, 99)}", "title": title, "price": None, "sale_price": None,
            "sale_price_effective_date": None, "availability": s.pick(FEED_AVAIL["in_stock"]),
            "image_link": _image(cdn, slug, f"width={width}"), "link": f"https://{host}/products/{slug}"}
    if not variants:
        pm["product"] = {"sku": feed["id"], "cents": cents, "currency": currency, "avail": "in_stock",
                         "avail_text": s.pick(AVAIL_TEXT["in_stock"])}
        feed["price"] = _feed_money(cents, currency)
        return feed, pm
    combos = s.shuffled([(sz, co) for sz in SIZES for co in COLORS])[: s.between(3, 4)]
    for j, ((size, sc), (color, cc)) in enumerate(combos):
        vpath = f"{slug}-{size.lower()}-{color.lower()}"
        pm["variants"].append({
            "variant_id": f"var-{_letters(s, 6)}", "sku": f"SKU-{code}-{sc}{cc}", "label": f"{size} / {color}",
            "cents": cents + 500 * j, "currency": currency, "avail": "in_stock",
            "avail_text": s.pick(AVAIL_TEXT["in_stock"]),
            "image": _image(cdn, vpath, f"width={s.pick(WIDTHS)}") if s.chance(3, 4) else None})
    k = s.between(1, len(pm["variants"]) - 1)          # never the first (default-selected) variant
    pm["match_index"] = k
    v = pm["variants"][k]
    first = pm["variants"][0]
    first["cents"] = v["cents"] + s.pick((-300, 300, 700))   # the default variant never agrees on price
    first["avail"] = "out_of_stock"
    first["avail_text"] = s.pick(AVAIL_TEXT["out_of_stock"])
    feed["id"] = v["sku"]
    feed["price"] = _feed_money(v["cents"], currency)
    feed["link"] += f"?variant={v['variant_id']}"
    img = v["image"] or pm["main_image"]
    feed["image_link"] = img.split("?")[0] + f"?width={width}"
    return feed, pm


def _target(pm: dict) -> dict:
    """The offer the feed item is about: the product, or the matched variant."""
    return pm["product"] if pm["product"] is not None else pm["variants"][pm["match_index"]]


def _target_image_key(pm: dict) -> str:
    return "main_image" if pm["product"] is not None or pm["variants"][pm["match_index"]]["image"] is None else "v"


def _set_target_image(pm: dict, url: str) -> None:
    if _target_image_key(pm) == "main_image":
        pm["main_image"] = url
    else:
        pm["variants"][pm["match_index"]]["image"] = url


def _get_target_image(pm: dict) -> str:
    return pm["main_image"] if _target_image_key(pm) == "main_image" else pm["variants"][pm["match_index"]]["image"]


def _texts(pm: dict, offer: dict) -> list[str]:
    return [price_text(offer["cents"], offer["currency"], pm["locale"], pm["style"], grouped=pm["grouped"],
                       decimals=pm["decimals"])]


def _jsonld(pm: dict, s: Stream) -> str:
    offers = []
    items = [pm["product"]] if pm["product"] is not None else pm["variants"]
    for j, o in enumerate(items):
        offer = {"@type": "Offer", "sku": o["sku"], "price": _ld_money(o["cents"]), "priceCurrency": o["currency"],
                 "availability": s.pick(LD_AVAIL[o["avail"]])}
        is_target = (pm["product"] is not None) or j == pm["match_index"]
        if is_target:
            offer.update(pm["ld_override"])
        offers.append(offer)
    obj = {"@type": "Product", "name": pm["title"], "image": pm["main_image"],
           "offers": offers[0] if pm["product"] is not None else offers}
    if pm["product"] is not None:
        obj["sku"] = pm["product"]["sku"]
    obj = {k: v for k, v in obj.items() if v is not None}     # a null value is not the canonical shape
    if pm.get("ld_iri"):            # the schema: compact IRI form of the types (an https IRI would fail the host scan)
        obj["@type"] = "schema:Product"
        for o in offers:
            o["@type"] = "schema:Offer"
    target = obj["offers"] if pm["product"] is not None else obj["offers"][pm["match_index"]]
    form = pm.get("ld_form")
    if form == "id_ref":            # an @id on the offer or the product (a node reference)
        (target if s.chance(1, 2) else obj)["@id"] = "#" + s.pick(("offer", "o1", "product"))
    elif form == "prefixed_key":    # a compact-IRI property key, which a JSON-LD processor expands
        key = s.pick(("availability", "price"))
        target["schema:" + key] = target.pop(key)
    elif form == "untyped_offer":
        del target["@type"]
    elif form == "decoy_offer":     # a disagreeing offer not positively another variant's: a candidate, so ambiguous
        skus = ["", target["sku"].lower(), target["sku"] + " ", target["sku"][:-2] + "ZZ"]
        if pm["product"] is None:   # a look-alike of ANOTHER variant's sku is not that variant's: still a candidate
            other = s.pick([v["sku"] for j, v in enumerate(pm["variants"]) if j != pm["match_index"]])
            skus = [other.lower(), other + " ", " " + other] * 2 + skus
        decoy = dict(target, price=_ld_money(_target(pm)["cents"] + 100), availability="OutOfStock", sku=s.pick(skus))
        if pm["product"] is not None:
            obj["offers"] = s.shuffled([target, decoy])
        else:
            obj["offers"].insert(s.below(len(obj["offers"]) + 1), decoy)
    elif form in ("skuless_single", "skuless_plus_match", "two_skuless"):
        # an offer without a sku may be this item's: one such candidate is read, a second candidate is ambiguous
        bare = {k: v for k, v in target.items() if k != "sku"}
        if form == "skuless_single":
            del target["sku"]
        elif form == "skuless_plus_match":
            obj["offers"] = s.shuffled([target, dict(bare, price=_ld_money(pm["product"]["cents"] + 100))])
        else:
            obj["offers"] = [bare, dict(bare, price=_ld_money(pm["product"]["cents"] + 100))]
    if pm.get("ld_nested"):         # the product sits under a page's mainEntity, where it is not read
        obj = {"@type": "WebPage", "name": pm["title"], "mainEntity": obj}
    if form == "graph_wrap":
        obj = {"@graph": [obj]}
    elif form == "extra_nodes":     # canonical: ignored node types beside the product, which is still read
        crumbs = {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": j + 1, "name": n} for j, n in enumerate(("Home", "Cats"))]}
        org = {"@type": "Organization", "name": "Fixture Shop", "url": "https://" + pm["host"] + "/"}
        obj = s.shuffled([obj, crumbs] + ([org] if s.chance(1, 2) else []))
    elif form == "side_node":       # a node beside the product that is not on the ignore list, or that hides an offer
        side = s.pick(({"@type": "Review", "name": "Great bed"},
                       {"@type": "WebPage", "name": "Deals", "about": {"@type": "Offer", "price": "1.00"}},
                       {"@type": "WebSite", "name": "Shop", "hasOffer": "yes"}))
        obj = s.shuffled([obj, side])
    return json.dumps(obj, separators=(",", ":"))


def _render(pm: dict, s: Stream) -> dict:
    page = {"url": f"https://{pm['host']}/products/{pm['slug']}", "locale": pm["locale"],
            "truncated": pm["truncated"], "title": pm["title"], "image_url": pm["main_image"],
            "og_image": pm["og_image"], "tax_display": pm["tax_display"], "was_price_text": None,
            "price_texts": [], "availability_text": None, "structured_data": [], "variants": []}
    if pm["was_cents"] is not None:
        page["was_price_text"] = price_text(pm["was_cents"], pm["currency"], pm["locale"], pm["style"])
    if pm["product"] is not None:
        page["price_texts"] = pm["price_texts"] if pm["price_texts"] is not None else _texts(pm, pm["product"])
        page["availability_text"] = None if pm.get("avail_none") else (pm["avail_text"] or pm["product"]["avail_text"])
    else:
        for j, v in enumerate(pm["variants"]):
            override = j == pm["match_index"]
            page["variants"].append({
                "variant_id": v["variant_id"], "sku": v["sku"], "label": v["label"],
                "price_texts": (pm["price_texts"] if override and pm["price_texts"] is not None else _texts(pm, v)),
                "availability_text": (pm["avail_text"] if override and pm["avail_text"] else v["avail_text"]),
                "image_url": v["image"]})
        first = page["variants"][0]                   # the page-level buy box shows the default variant
        page["price_texts"] = list(first["price_texts"])
        page["availability_text"] = first["availability_text"]
    if pm["structured"] == "json-ld":
        text = _jsonld(pm, s.child("ld"))
        if pm["ld_cut"]:
            cuts = [i for i, ch in enumerate(text) if ch == "," and 0 < i < len(text) - 2]
            text = text[: s.pick(cuts) + 1]
        page["structured_data"] = [{"format": "json-ld", "text": text}]
    elif pm["structured"] == "microdata":
        t = _target(pm)
        page["structured_data"] = [{"format": "microdata", "text":
                                    f'<div itemscope itemtype="Product"><span itemprop="price" content='
                                    f'"{_ld_money(t["cents"])}"></span></div>'}]
    return page


def _other_cents(s: Stream, cents: int) -> int:
    return max(100, cents + s.pick((-1000, -500, -100, -1, 1, 100, 500, 2000)))


def _plant(case: str, s: Stream, checked_at: datetime) -> tuple[dict, dict | None, dict, str | None]:
    """Build one pair. Returns (feed item, page model or None, planted {field: (verdict, reason)}, matched variant)."""
    ok = {f: ("match", "equal") for f in FIELDS}
    variants = case in ("variant_by_sku", "variant_by_id", "title_variant_suffix", "variant_differs",
                        "variant_not_found", "variant_ambiguous") or (
        case in ("clean", "stock_oos", "image_differs", "ld_conflict_availability", "page_truncated")
        and s.chance(1, 3)) or (case == "ld_decoy_offer" and s.chance(1, 2))
    locale = None
    if case == "price_locale_comma":
        locale = s.pick(("de-DE", "fr-FR"))
    elif case in ("price_code_styles", "currency_inferred"):
        locale = s.pick(("en-US", "en-CA", "en-AU")) if case == "price_code_styles" else "en-CA"
    elif case == "dollar_ambiguous":
        locale = s.pick(("de-DE", "en-GB", "fr-FR"))
    elif case == "tax_inclusive":
        locale = s.pick(("de-DE", "fr-FR", "en-GB"))
    feed, pm = _base(s, variants=variants, locale=locale,
                     min_cents=100000 if case in ("price_grouped", "price_locale_comma") else 1500)
    t = _target(pm)

    if case == "price_grouped":
        if s.chance(1, 3):
            t["cents"] -= t["cents"] % 100
            feed["price"] = _feed_money(t["cents"], t["currency"])
            pm["decimals"] = False
        elif s.chance(1, 3):
            pm["grouped"] = False
    elif case == "price_code_styles":
        pm["style"] = s.pick(("xsym", "code_before", "code_after"))
    elif case == "title_case_space":
        title = s.pick((pm["title"].upper(), pm["title"].lower(), "  " + pm["title"] + " ",
                        pm["title"].replace(" ", "  ", 1)))
        if title == pm["title"]:
            title = pm["title"].upper()
        pm["title"] = title
    elif case == "image_size_param":
        base = _get_target_image(pm).split("?")[0]
        _set_target_image(pm, base + "?" + s.pick(("w=640", "h=480", "width=320&height=320", "size=600x600",
                                                    "height=900")))
    elif case == "low_stock_text":
        t["avail_text"] = f"Only {s.between(1, 9)} left"
    elif case == "og_image_differs":
        pm["og_image"] = _image(pm["cdn"], pm["slug"] + "-social-card", "width=1200")
    elif case == "was_price_distractor":
        pm["was_cents"] = t["cents"] + s.pick((500, 1000, 2500))
    elif case in ("sale_active", "sale_starts_now", "sale_ended", "sale_future", "sale_no_dates",
                  "sale_not_shown", "sale_shown_after_end"):
        regular = t["cents"]
        sale = max(100, regular * s.pick((70, 75, 80, 85, 90)) // 100)
        if sale == regular:
            sale = regular - 1
        feed["sale_price"] = _feed_money(sale, t["currency"])
        if case == "sale_active" or case == "sale_not_shown":
            start, end = checked_at - timedelta(days=s.between(1, 9)), checked_at + timedelta(days=s.between(1, 9))
        elif case == "sale_starts_now":
            start, end = checked_at, checked_at + timedelta(days=s.between(1, 9))
        elif case == "sale_ended":
            start, end = checked_at - timedelta(days=s.between(2, 9)), checked_at
        elif case == "sale_shown_after_end":
            start, end = checked_at - timedelta(days=s.between(3, 9)), checked_at - timedelta(hours=s.pick((0, 1, 24)))
        else:
            start, end = checked_at + timedelta(minutes=s.pick((1, 60, 1440))), checked_at + timedelta(days=12)
        if case != "sale_no_dates":
            # the start is always written in UTC ("Z"): an offset there would join the start's and the end's digits
            # into one long run that the shared fixture scan reads as a card number; the end carries the offsets
            feed["sale_price_effective_date"] = f"{_when(start, 0)}/{_when(end, s.pick(OFFSETS))}"
        if case in ("sale_active", "sale_starts_now", "sale_no_dates", "sale_shown_after_end"):
            t["cents"] = sale
            pm["was_cents"] = regular
        if case in ("sale_not_shown", "sale_shown_after_end"):
            ok["price"] = ("mismatch", "price_differs")
    elif case == "variant_by_id":
        feed["id"] = pm["variants"][pm["match_index"]]["variant_id"]
    elif case == "title_variant_suffix":
        label = pm["variants"][pm["match_index"]]["label"]
        feed["title"] = pm["title"] + s.pick((" ", " - ", ", ")) + label
        if s.chance(1, 2):
            feed["title"] = feed["title"].lower()
        ok["title"] = ("match", "variant_label")
    elif case == "preorder_backorder":
        state = s.pick(("preorder", "backorder"))
        feed["availability"] = s.pick(FEED_AVAIL[state])
        t["avail"], t["avail_text"] = state, s.pick(AVAIL_TEXT[state])
    elif case == "price_differs":
        t["cents"] = _other_cents(s, t["cents"])
        ok["price"] = ("mismatch", "price_differs")
    elif case == "currency_differs":
        t["currency"] = s.pick([c for c in ("USD", "CAD", "EUR", "GBP") if c != t["currency"]])
        pm["style"] = s.pick(("code_after", "code_before"))
        ok["price"] = ("mismatch", "currency_differs")
    elif case in ("stock_oos", "stock_other"):
        if case == "stock_oos":
            fstate, pstate = "in_stock", "out_of_stock"
        else:
            fstate, pstate = s.pick((("out_of_stock", "in_stock"), ("preorder", "in_stock"),
                                     ("in_stock", "backorder"), ("backorder", "preorder")))
        feed["availability"] = s.pick(FEED_AVAIL[fstate])
        t["avail"], t["avail_text"] = pstate, s.pick(AVAIL_TEXT[pstate])
        ok["availability"] = ("mismatch", "availability_differs")
    elif case == "title_differs":
        first = pm["title"].split()[0]
        pm["title"] = " ".join([s.pick([a for a in ADJ if a != first])] + pm["title"].split()[1:])
        ok["title"] = ("mismatch", "title_differs")
    elif case == "image_differs":
        base = _get_target_image(pm).split("?")[0]
        _set_target_image(pm, base + s.pick(("-alt", "-back", "-v2")) + "?width=800")
        ok["image"] = ("mismatch", "image_differs")
    elif case == "variant_differs":
        first = pm["variants"][0]
        if s.chance(1, 2):
            first["cents"] = t["cents"]                        # the default variant agrees with the feed ...
            t["cents"] = _other_cents(s, t["cents"])          # ... the matched one does not
            ok["price"] = ("mismatch", "price_differs")
        else:
            first["avail"], first["avail_text"] = "in_stock", s.pick(AVAIL_TEXT["in_stock"])
            t["avail"], t["avail_text"] = "out_of_stock", s.pick(AVAIL_TEXT["out_of_stock"])
            ok["availability"] = ("mismatch", "availability_differs")
    elif case == "two_faults":
        if s.chance(1, 2):
            t["cents"] = _other_cents(s, t["cents"])
            t["avail"], t["avail_text"] = "out_of_stock", s.pick(AVAIL_TEXT["out_of_stock"])
            ok["price"], ok["availability"] = ("mismatch", "price_differs"), ("mismatch", "availability_differs")
        else:
            first = pm["title"].split()[0]
            pm["title"] = " ".join([s.pick([a for a in ADJ if a != first])] + pm["title"].split()[1:])
            _set_target_image(pm, _get_target_image(pm).split("?")[0] + "-alt?width=800")
            ok["title"], ok["image"] = ("mismatch", "title_differs"), ("mismatch", "image_differs")
    elif case == "tax_inclusive":
        pm["tax_display"] = "included"
        if s.chance(1, 2):
            t["cents"] = t["cents"] * 120 // 100            # gross price shown; a naive check would call it a mismatch
        ok["price"] = ("needs_review", "tax_inclusive")
    elif case == "multiple_prices":
        single = _texts(pm, t)[0]
        bundle = price_text(t["cents"] * 3 * 9 // 10, t["currency"], pm["locale"], pm["style"])
        pm["price_texts"] = s.shuffled([single, bundle])
        ok["price"] = ("needs_review", "multiple_prices")
    elif case == "variant_not_found":
        feed["id"] = feed["id"][:-2] + s.pick(("XX", "ZZ"))
        ok = {f: ("needs_review", "variant_not_found") for f in FIELDS}
    elif case == "variant_ambiguous":
        other = s.pick([j for j in range(len(pm["variants"])) if j != pm["match_index"]])
        pm["variants"][other]["variant_id"] = feed["id"]
        ok = {f: ("needs_review", "variant_ambiguous") for f in FIELDS}
    elif case == "ld_conflict_price":
        pm["structured"] = "json-ld"
        pm["ld_override"] = {"price": _ld_money(_other_cents(s, t["cents"]))}
        ok["price"] = ("needs_review", "structured_data_conflict")
    elif case == "ld_conflict_availability":
        pm["structured"] = "json-ld"
        pm["ld_override"] = {"availability": s.pick(("OutOfStock", "SoldOut", "PreOrder", "BackOrder"))}
        ok["availability"] = ("needs_review", "structured_data_conflict")
    elif case == "ld_price_spec":
        pm["structured"] = "json-ld"
        lo = _ld_money(t["cents"])
        pm["ld_override"] = s.pick(({"priceSpecification": {"@type": "UnitPriceSpecification", "price": lo}},
                                    {"lowPrice": lo, "highPrice": _ld_money(t["cents"] * 2)},
                                    {"minPrice": lo}, {"maxPrice": lo}))
        ok["price"] = ok["availability"] = ("needs_review", "structured_data_ambiguous")
    elif case == "ld_iri_type":
        pm["structured"], pm["ld_iri"] = "json-ld", True
        if s.chance(1, 2):
            pm["ld_override"] = {"price": _ld_money(_other_cents(s, t["cents"]))}
        ok["price"] = ok["availability"] = ("needs_review", "structured_data_ambiguous")
    elif case in ("ld_id_ref", "ld_prefixed_key", "ld_graph_wrap", "ld_untyped_offer", "ld_side_node"):
        pm["structured"], pm["ld_form"] = "json-ld", case[3:]
        if s.chance(1, 2):              # often a conflict hides behind the non-canonical form
            pm["ld_override"] = {"price": _ld_money(_other_cents(s, t["cents"]))}
        ok["price"] = ok["availability"] = ("needs_review", "structured_data_ambiguous")
    elif case == "ld_decoy_offer":
        pm["structured"], pm["ld_form"] = "json-ld", "decoy_offer"
        ok["price"] = ok["availability"] = ("needs_review", "structured_data_ambiguous")
    elif case in ("ld_skuless_single", "ld_skuless_plus_match", "ld_two_skuless"):
        pm["structured"], pm["ld_form"] = "json-ld", case[3:]
        if case == "ld_skuless_single":
            if s.chance(1, 2):          # the lone sku-less offer is read: a disagreeing price is caught
                pm["ld_override"] = {"price": _ld_money(_other_cents(s, t["cents"]))}
                ok["price"] = ("needs_review", "structured_data_conflict")
        else:
            ok["price"] = ok["availability"] = ("needs_review", "structured_data_ambiguous")
    elif case == "ld_extra_nodes":
        pm["structured"], pm["ld_form"] = "json-ld", "extra_nodes"
    elif case == "image_query_repeated":
        base = _get_target_image(pm).split("?")[0]
        feed["image_link"] = base + "?id=1&id=2"
        _set_target_image(pm, base + s.pick(("?id=2&id=1", "?id=1&id=2", "?id=1")))
        ok["image"] = ("needs_review", "image_query_repeated")
    elif case == "ld_nested_product":
        pm["structured"], pm["ld_nested"] = "json-ld", True
        ok["price"] = ("needs_review", "structured_data_ambiguous")
        ok["availability"] = ("needs_review", "structured_data_ambiguous")
    elif case == "image_size_word":
        base = _get_target_image(pm).split("?")[0]
        _set_target_image(pm, base + "?" + s.pick(("size=large", "width=auto", "w=full", "size=600xauto")))
        ok["image"] = ("needs_review", "image_query_differs")
    elif case == "title_partial":
        feed["title"] = pm["title"] + " " + s.pick(EXTRA_TITLE_WORDS)
        if s.chance(1, 2):
            feed["title"], pm["title"] = pm["title"], feed["title"]
        ok["title"] = ("needs_review", "title_partial")
    elif case == "title_punctuation":
        words = pm["title"].split()
        j = s.below(len(words) - 1)
        pm["title"] = " ".join(words[:j]) + (" " if j else "") + words[j] + "-" + " ".join(words[j + 1:])
        ok["title"] = ("needs_review", "title_punctuation")
    elif case == "availability_unknown":
        t["avail_text"] = s.pick(UNKNOWN_AVAIL_TEXT)
        ok["availability"] = ("needs_review", "page_availability_unknown")
    elif case == "image_query_differs":
        base = _get_target_image(pm).split("?")[0]
        feed["image_link"] = base + "?width=800&v=1"
        _set_target_image(pm, base + "?v=" + s.pick(("2", "3", "9")) + "&width=600")
        ok["image"] = ("needs_review", "image_query_differs")
    elif case == "image_host_differs":
        base = _get_target_image(pm).split("?")[0]
        _set_target_image(pm, base.replace("//cdn.", "//img.", 1) + "?width=800")
        ok["image"] = ("needs_review", "image_host_differs")
    elif case == "image_path_size":
        base = _get_target_image(pm).split("?")[0]
        _set_target_image(pm, base + s.pick(("_800x", "_600x600", "_1200x")))
        ok["image"] = ("needs_review", "image_size_path")
    elif case == "dollar_ambiguous":
        t["currency"] = "USD"
        feed["price"] = _feed_money(t["cents"], "USD")
        pm["style"] = "sym"
        ok["price"] = ("needs_review", "currency_ambiguous")
    elif case == "currency_inferred":
        feed["price"] = _feed_money(t["cents"], "USD")       # the page's bare "$" in en-CA reads as CAD
        pm["style"] = "sym"
        ok["price"] = ("needs_review", "currency_inferred")
    elif case == "price_unreadable":
        txt = _texts(pm, t)[0]
        pm["price_texts"] = [s.pick(("From " + txt, "Call for price", "Now " + txt, "Price on request", txt + " each*"))]
        ok["price"] = ("needs_review", "page_price_unreadable")
    elif case == "microdata":
        pm["structured"] = "microdata"
        ok["price"] = ("needs_review", "structured_data_unread")
        ok["availability"] = ("needs_review", "structured_data_unread")
    elif case == "og_image_fallback":
        pm["og_image"] = pm["main_image"].split("?")[0] + "?width=1200"
        pm["main_image"] = None
    elif case == "page_value_missing":
        field = s.pick(FIELDS)
        if field == "price":
            pm["price_texts"] = []
        elif field == "availability":
            pm["avail_none"] = True
        elif field == "title":
            pm["title"] = None
        else:
            pm["main_image"], pm["og_image"] = None, None
        ok[field] = ("needs_review", "page_value_missing")
    elif case == "page_missing":
        return feed, None, {f: ("needs_review", "page_missing") for f in FIELDS}, None
    elif case == "page_truncated":
        pm["truncated"] = True
        pm["ld_cut"] = pm["structured"] == "json-ld" and s.chance(1, 2)
        ok = {f: ("needs_review", "page_truncated") for f in FIELDS}
    elif case == "ld_broken":
        pm["structured"], pm["ld_cut"] = "json-ld", True
        ok = {f: ("needs_review", "structured_data_unreadable") for f in FIELDS}

    if case in ("variant_not_found", "variant_ambiguous", "page_truncated", "ld_broken"):   # nothing is matched
        matched = None
    else:
        matched = pm["variants"][pm["match_index"]]["variant_id"] if pm["variants"] else None
    return feed, pm, ok, matched


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    plan = root.child("order").shuffled([c for c, n in CASES for _ in range(n)])
    subjects, key = [], []
    for i, case in enumerate(plan):
        s = root.child(f"pair{i}")
        checked_at = s.pick(CHECK_TIMES)
        feed, pm, planted, matched = _plant(case, s.child("plant"), checked_at)
        page = None if pm is None else _render(pm, s.child("render"))
        pair_id = common.opaque_id("pair", seed, "feed-page", i)
        subjects.append({"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "pair_id": pair_id,
                         "checked_at": _when(checked_at, 0), "feed_item": feed, "page": page})
        key.append({"pair_id": pair_id, "case": case, "matched_variant": matched,
                    "verdicts": {f: planted[f][0] for f in FIELDS}, "reasons": {f: planted[f][1] for f in FIELDS}})
    return subjects, key
