"""SEO-X3 schema pages: 320 fictional pages to write and check JSON-LD for (MVP spec v0.1, SEO-X3).

Each page carries the client's structured data (the business, a product, the FAQ, the breadcrumb trail), the page's
visible content model (text runs, image and link addresses, prices, reviews, the rating summary, the FAQ and the
breadcrumb as shown), the schema types the page template asks for, and sometimes the JSON-LD the page already has.

The answer key is PLANTED: the generator builds the correct block from the client data, then hides, alters or adds
one thing and records the exact effect. Rules the key follows (the agent's spec):
- A property is written only when its value is visibly on the page. A text value must equal one visible text run
  after NFKC and whitespace collapsing; a run equal only when letter case is ignored is ``case_differs`` (a person
  checks). A phone is on the page when a run holds the same ten digits. A price is on the page when a shown price has
  the same amount (as a decimal) and currency. A review, FAQ pair or breadcrumb trail must be shown whole.
- Review and rating markup is never written for a LocalBusiness or Organization (Google's self-serving review rule).
- A product rating is fake when its value is outside 1..5, its count is below 1, its source is not the client's own
  customers, the page shows more reviews than it counts, or the page shows exactly its count of reviews and their mean
  (rounded half up to the rating's decimals) is another value. A client review is fake when its source is not a
  customer or its stars are outside 1..5.
- Types the agent has no rules for, a page whose content could not be read and client data that could not be loaded
  are refused whole.
Existing markup is checked with the same rules; each script gets a verdict (valid, invalid, needs_review) and the exact
findings. The schema.org context URL is written as a placeholder (``{SCHEMA_ORG_HTTPS}`` / ``{SCHEMA_ORG_HTTP}``) in
these files because the fixture-safety scan allows only reserved hosts; graders replace it before the agent reads it.

Traps (not faults): a phone shown in another format, double spaces in a shown run, a price shown as "49.9" for
"49.90", review markup on a Product (not self-serving), a visible review the client data does not hold (ignored), all
reviews shown with a consistent mean, the last breadcrumb item without a link, and in existing markup the http
context, a trailing slash on the context, and a price written as a JSON number.
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal

from . import common
from .common import Stream

POOL_ID = "seo-x3-schema-pages"
PAGES = 320
CTX_HTTPS, CTX_HTTP = "{SCHEMA_ORG_HTTPS}", "{SCHEMA_ORG_HTTP}"
LB_TYPES = ("Dentist", "Plumber", "HVACBusiness", "AutoRepair", "Restaurant", "InsuranceAgency", "LegalService",
            "HealthAndBeautyBusiness", "LocalBusiness")
UNSUPPORTED = ("Recipe", "Event", "JobPosting", "Course")
CITIES = (("Phoenix", "AZ", "85004", "602"), ("Mesa", "AZ", "85201", "480"), ("Las Vegas", "NV", "89101", "702"),
          ("Portland", "OR", "97204", "503"), ("Seattle", "WA", "98101", "206"), ("Los Angeles", "CA", "90012", "213"),
          ("Long Beach", "CA", "90802", "562"), ("San Diego", "CA", "92101", "619"))
STREETS = ("Testwell", "Mesquite", "Harbor", "Juniper", "Canyon", "Saguaro", "Cedar", "Ridgeline")
STREET_TYPES = ("Drive", "Street", "Avenue", "Boulevard", "Road", "Way")
NAME_A = ("Desert Sky", "Blue Harbor", "Cedar Ridge", "Sunset Mesa", "Pacific Line", "Copper Canyon", "Silver Pine",
          "North Star")
TRADE = {"Dentist": "Dental", "Plumber": "Plumbing", "HVACBusiness": "Heating and Air", "AutoRepair": "Auto Service",
         "Restaurant": "Kitchen", "InsuranceAgency": "Insurance", "LegalService": "Law Group",
         "HealthAndBeautyBusiness": "Skin Studio", "LocalBusiness": "Services"}
PRODUCTS = ("Gentle Pet Shampoo", "Fleece Cat Hoodie", "Water Heater Flush Kit", "Whitening Toothpaste",
            "Brake Cleaner Spray", "Cooling Face Mist", "Air Filter Pack", "Cast Iron Skillet")
ADJ = ("Classic", "Deluxe", "Travel", "Everyday", "Pro", "Mini")
BRANDS = ("Harborline", "Sunmesa", "Cedarworks", "Northlight", "Pinecrest")
DESCS = ("Made for daily use and easy to clean.", "Soft, light and built to last.", "Our best seller for three years.",
         "Gentle formula with no added scent.", "Fits most standard sizes.")
AUTHORS = ("Maria G", "Dan P", "Lena K", "Omar R", "Jess T", "Sam W", "Priya N", "Tom B", "Ana L", "Ray C")
BODIES = ("Works great and arrived fast.", "Good value for the price.", "My cat loves it.", "Does what it says.",
          "Would buy again.", "A bit small but nice.", "Exactly as pictured.", "Solid quality.")
FAQS = (("Do you offer free estimates?", "Yes, every estimate is free."),
        ("What are your hours?", "We are open Monday to Saturday."),
        ("Do you take walk-ins?", "Walk-ins are welcome when a slot is open."),
        ("Is parking available?", "Free parking is behind the building."),
        ("Do you offer payment plans?", "Ask our front desk about payment plans."),
        ("Which areas do you serve?", "We serve the whole metro area."))
FILLER = ("Call today", "Book online", "Licensed and insured", "Family owned", "Free shipping on orders over $50",
          "Add to cart", "Read more")

GEN_COMMON = ("page_unavailable", "client_unavailable", "unsupported_type", "no_request")
GEN = {
    "home": ("clean", "clean", "space_trap", "phone_format_trap", "optional_hidden", "address_part_hidden",
             "name_case", "self_serving", "country_hidden", "phone_with_words", "client_phone_words"),
    "about": ("clean", "clean", "space_trap", "optional_hidden", "address_part_hidden", "self_serving", "name_hidden"),
    "product": ("clean", "clean", "space_trap", "price_format_trap", "optional_hidden", "name_hidden", "stale_price",
                "stale_price_only", "rating_out_of_range", "rating_count_zero", "rating_source", "rating_mean",
                "rating_more_visible", "rating_hidden", "review_hidden", "fake_review_source", "fake_review_range",
                "extra_visible_review", "all_reviews_consistent", "no_client_product", "summary_scale_10",
                "summary_scale_5_trap", "review_scale_10", "description_breakout", "product_named_as_business",
                "product_named_as_legal_name", "review_by_business",
                # AEGIS X3 round 5 (generated with the ratings flag on)
                "markup_name_form", "product_name_variant_self", "product_name_variant_shared",
                # AEGIS X3 round 6: a shared word holding digits ("Area51")
                "product_digit_word"),
    "faq": ("clean", "clean", "space_trap", "answer_differs", "all_answers_differ", "question_hidden", "no_client_faq"),
}
KIND_COUNTS = (("product", 128), ("faq", 64), ("home", 64), ("about", 64))
BREADCRUMB = ("match", "match", "last_no_url", "name_differs", "href_differs", "no_client_breadcrumb")
# conditions whose generated block is complete, so existing markup can be built from it with one planted fault
CLEANISH = {"clean", "space_trap", "phone_format_trap", "price_format_trap", "all_reviews_consistent",
            "extra_visible_review", "summary_scale_5_trap", "client_unavailable", "page_unavailable"}
MARKUP_COMMON = ("valid", "valid", "ctx_http", "ctx_slash", "ctx_missing", "ctx_other", "unknown_property",
                 "unknown_type", "unparseable", "dup_key", "breakout")
BUSINESS_MARKUP = ("name_changed", "drop_name", "self_serving_added", "standalone_self_review", "list_type_self",
                   "self_by_id", "self_by_absolute_id", "self_in_graph", "self_by_variant_id",
                   # AEGIS X3 round 4: more ways to write one address, and the near-miss net
                   # (a backslash @id is unit-tested only: the fixture scan cannot read a host written with "\\")
                   "self_by_dot_segment", "self_by_pct_id", "self_by_trailing_dot_id", "self_by_idn_id",
                   "self_by_near_id",
                   # AEGIS X3 round 5: a business node whose type cannot be read
                   "untyped_business_node", "empty_type_business_node", "alias_context_business_node",
                   # AEGIS X3 round 10: every name it goes by on the page, and the four-part address floor
                   "legal_name_offpage", "legal_name_number", "alternate_name_offpage", "address_partial",
                   "address_empty",
                   # AEGIS X3 round 11: every listed type is judged; @id, sameAs and priceRange forms
                   "type_list_org_first", "type_list_unknown", "type_list_business_product", "address_type_list",
                   "id_object", "same_as_empty", "price_range_stars")
MARKUP = {
    "home": MARKUP_COMMON + BUSINESS_MARKUP + ("drop_address",),
    "about": MARKUP_COMMON + BUSINESS_MARKUP,
    "product": MARKUP_COMMON + ("name_changed", "drop_name", "price_symbol", "currency_lower", "price_number",
                                "price_changed", "drop_currency", "rating_range", "review_range",
                                # AEGIS X3 round 1
                                "standalone_product_review", "standalone_offpage_product", "empty_offers",
                                "best_equals_value", "rating_count_mismatch", "review_count_above_rating_count",
                                "review_scale", "nested_self_rating", "product_named_as_business", "aggregate_offer",
                                # AEGIS X3 round 2
                                "rating_count_only_more_shown",
                                # AEGIS X3 round 3
                                "self_under_brand",
                                # AEGIS X3 round 4
                                "unreadable_plus_rated", "rated_item_mixed_unknown", "rated_item_mixed_business",
                                "business_authored_review",
                                # AEGIS X3 round 11
                                "type_list_unknown", "offer_type_list", "brand_type_list", "review_type_list",
                                "id_empty"),
    "faq": MARKUP_COMMON + ("drop_answer", "answer_changed",
                            # AEGIS X3 round 11
                            "type_list_unknown", "question_type_list", "answer_type_list"),
}
MARKUP_BREADCRUMB = ("valid", "zero_based", "drop_position", "name_changed", "truncated",
                     "type_list_unknown", "listitem_type_list")            # AEGIS X3 round 11
UNKNOWN_PROPERTY = {"home": "slogan", "about": "slogan", "product": "color", "faq": "about"}


def _refusal(t: str, prop: str, reason: str, ref=None) -> dict:
    return {"type": t, "property": prop, "reason": reason, "ref": ref}


def _sorted_refusals(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (r["type"], r["property"], -1 if r["ref"] is None else r["ref"], r["reason"]))


def _phone_formats(e164: str) -> tuple[str, ...]:
    a, x, line = e164[2:5], e164[5:8], e164[8:]
    return (f"({a}) {x}-{line}", f"{a}-{x}-{line}", f"{a}.{x}.{line}", f"+1 {a} {x} {line}")


def _spaced(text: str) -> str:
    """The same run as the page shows it with extra spaces (formatting only)."""
    return "  " + text.replace(" ", "  ") + " "


def _price(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _mean(stars: list[int]) -> str:
    return str((Decimal(sum(stars)) / Decimal(len(stars))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


# ------------------------------------------------------------------------------------------------ the client data
def _business(s: Stream) -> dict:
    t = s.pick(LB_TYPES)
    city, region, postal, area = s.pick(CITIES)
    name = f"{s.pick(NAME_A)} {TRADE[t]} {s.between(10, 99)}"
    slug = common.slugify(name)
    host = f"{slug}.test"
    return {"type": t, "name": name, "street": f"{s.between(100, 9899)} {s.pick(STREETS)} {s.pick(STREET_TYPES)}",
            "locality": city, "region": region, "postal_code": postal, "country": "US",
            "telephone": common.fixture_phone(area, s.below(100)), "url": f"https://{host}/",
            "logo": f"https://{host}/img/logo", "price_range": s.pick(("$", "$$", "$$$")),
            "same_as": [f"https://social.example.com/{slug}", f"https://video.example.com/{slug}"],
            "rating": None, "reviews": None}


def _reviews(s: Stream, n: int) -> list[dict]:
    authors = s.shuffled(AUTHORS)
    return [{"author": authors[k], "ratingValue": str(s.between(3, 5)), "body": s.pick(BODIES),
             "datePublished": f"2026-{s.between(1, 10):02d}-{s.between(1, 28):02d}", "source": "customer"}
            for k in range(n)]


def _shown(review: dict) -> dict:
    return {k: review[k] for k in ("author", "ratingValue", "body", "datePublished")}


def _product(s: Stream, biz: dict) -> dict:
    name = f"{s.pick(ADJ)} {s.pick(PRODUCTS)}"
    slug = common.slugify(name)
    host = biz["url"].split("/")[2]
    reviews = _reviews(s.child("reviews"), s.between(2, 4))
    return {"name": name, "description": s.pick(DESCS), "image": f"https://{host}/img/{slug}",
            "sku": f"{''.join(s.pick('ABCDEFGHJKLMNPRSTUVWXYZ') for _ in range(3))}-{s.between(10, 99)}",
            "brand": s.pick(BRANDS), "price": _price(s.between(900, 19999)), "currency": "USD",
            "rating": {"ratingValue": f"{s.between(35, 49) / 10:.1f}", "reviewCount": len(reviews) + s.between(3, 80),
                       "source": "customers"},
            "reviews": reviews}


def _breadcrumb(s: Stream, biz: dict, page_url: str, leaf: str) -> list[dict]:
    trail = [{"name": "Home", "url": biz["url"]}]
    if s.chance(1, 2):
        trail.append({"name": s.pick(("Shop", "Help", "Company", "Services")), "url": biz["url"] + "section"})
    trail.append({"name": leaf, "url": page_url})
    return trail


# ------------------------------------------------------------------------------------------------ the blocks
def _address(biz: dict, country: bool) -> dict:
    out = {"@type": "PostalAddress", "streetAddress": biz["street"], "addressLocality": biz["locality"],
           "addressRegion": biz["region"], "postalCode": biz["postal_code"]}
    if country:
        out["addressCountry"] = biz["country"]
    return out


def _org_block(t: str, biz: dict, hidden: set, shown_phone: str) -> dict:
    """The business block with every property the page shows (``hidden`` names what it does not). The telephone is
    written exactly as the page shows it (AEGIS X3 round 1)."""
    b = {"@type": t, "name": biz["name"]}
    if "address" not in hidden:
        b["address"] = _address(biz, "addressCountry" not in hidden)
    if "telephone" not in hidden:
        b["telephone"] = shown_phone
    for prop in ("url", "logo"):
        if prop not in hidden:
            b[prop] = biz[prop]
    if t != "Organization" and "priceRange" not in hidden:
        b["priceRange"] = biz["price_range"]
    same = [u for k, u in enumerate(biz["same_as"]) if f"sameAs{k}" not in hidden]
    if same:
        b["sameAs"] = same
    return b


def _review_block(r: dict) -> dict:
    return {"@type": "Review", "author": {"@type": "Person", "name": r["author"]},
            "reviewRating": {"@type": "Rating", "ratingValue": r["ratingValue"]}, "reviewBody": r["body"],
            "datePublished": r["datePublished"]}


def _product_block(p: dict, hidden: set, review_idx: list[int], shown_price: str) -> dict:
    b = {"@type": "Product", "name": p["name"]}
    for prop in ("description", "image", "sku"):
        if prop not in hidden:
            b[prop] = p[prop]
    if "brand" not in hidden:
        b["brand"] = {"@type": "Brand", "name": p["brand"]}
    if "offers" not in hidden:
        b["offers"] = {"@type": "Offer", "price": shown_price, "priceCurrency": p["currency"]}   # as shown
    if p["rating"] is not None and "aggregateRating" not in hidden:
        b["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": p["rating"]["ratingValue"],
                                "reviewCount": p["rating"]["reviewCount"]}
    if review_idx:
        b["review"] = [_review_block(p["reviews"][k]) for k in review_idx]
    return b


def _faq_block(pairs: list[tuple[str, str]]) -> dict:
    return {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q,
                                                "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in pairs]}


def _breadcrumb_block(trail: list[dict]) -> dict:
    items = []
    for k, it in enumerate(trail, 1):
        li = {"@type": "ListItem", "position": k, "name": it["name"]}
        if it["url"] is not None:
            li["item"] = it["url"]
        items.append(li)
    return {"@type": "BreadcrumbList", "itemListElement": items}


# ------------------------------------------------------------------------------------------------ one page
def _visible_base() -> dict:
    return {"text": [], "images": [], "links": [], "prices": [], "reviews": [], "rating_summary": None, "faq": [],
            "breadcrumb": []}


def _biz_runs(biz: dict, s: Stream, phone_format: int) -> list[str]:
    return [biz["name"], biz["street"], biz["locality"], biz["region"], biz["postal_code"], biz["country"],
            _phone_formats(biz["telephone"])[phone_format], biz["price_range"]]


def _page_business(kind: str, cond: str, s: Stream, biz: dict, vis: dict) -> tuple[dict, list[dict], str]:
    t = biz["type"] if kind == "home" else "Organization"
    hidden: set = set()
    refusals: list[dict] = []
    runs = _biz_runs(biz, s, s.below(4) if cond == "phone_format_trap" else 0)
    shown_phone = runs[6]
    links = [biz["url"]] + list(biz["same_as"])
    images = [biz["logo"]]
    emitted = True
    if cond == "optional_hidden":
        choices = ["telephone", "url", "logo", "sameAs0", "sameAs1"] + (["priceRange"] if kind == "home" else [])
        h = s.pick(choices)
        hidden.add(h)
        if h == "telephone":
            runs[6] = s.pick(FILLER)
        elif h == "priceRange":
            runs[7] = s.pick(FILLER)
        elif h == "url":
            links.remove(biz["url"])
        elif h == "logo":
            images.remove(biz["logo"])
        else:
            links.remove(biz["same_as"][int(h[-1])])
        prop = "sameAs" if h.startswith("sameAs") else h
        refusals.append(_refusal(t, prop, "not_on_page", int(h[-1]) if h.startswith("sameAs") else None))
    elif cond == "address_part_hidden":
        runs[s.between(1, 4)] = s.pick(FILLER)
        hidden.add("address")
        refusals.append(_refusal(t, "address", "not_on_page"))
        if kind == "home":                       # address is required for a LocalBusiness
            refusals.append(_refusal(t, "*", "missing_required"))
            emitted = False
    elif cond == "country_hidden":
        runs[5] = s.pick(FILLER)
        hidden.add("addressCountry")
        refusals.append(_refusal(t, "addressCountry", "not_on_page"))
    elif cond == "name_case":
        runs[0] = biz["name"].upper()
        refusals += [_refusal(t, "name", "case_differs"), _refusal(t, "*", "missing_required")]
        emitted = False
    elif cond == "name_hidden":
        runs[0] = s.pick(FILLER)
        refusals += [_refusal(t, "name", "not_on_page"), _refusal(t, "*", "missing_required")]
        emitted = False
    elif cond == "phone_with_words":            # a run that says more than the number is not the number shown
        runs[6] = f"Call {runs[6]} today"
        hidden.add("telephone")
        refusals.append(_refusal(t, "telephone", "not_on_page"))
    elif cond == "client_phone_words":          # client data with words in the phone is never written
        biz["telephone"] = biz["telephone"] + " ext 4"
        hidden.add("telephone")
        refusals.append(_refusal(t, "telephone", "invalid_client_value"))
    elif cond == "self_serving":
        revs = _reviews(s.child("own-reviews"), s.between(1, 3))
        biz["rating"] = {"ratingValue": "4.8", "reviewCount": len(revs) + 20, "source": "customers"}
        biz["reviews"] = revs
        vis["reviews"] = [_shown(r) for r in revs]
        vis["rating_summary"] = {"ratingValue": "4.8", "reviewCount": len(revs) + 20}
        refusals += [_refusal(t, "aggregateRating", "self_serving_review"), _refusal(t, "review", "self_serving_review")]
    if t == "Organization":
        runs.pop(7)                              # an Organization has no price range to show
    if cond == "space_trap":
        runs = [_spaced(r) for r in runs]
    vis["text"] += runs
    vis["links"] += links
    vis["images"] += images
    return (_org_block(t, biz, hidden, shown_phone) if emitted else None), refusals, t


def _page_product(cond: str, s: Stream, p: dict, vis: dict, biz_name: str = "") -> tuple[dict, list[dict]]:
    hidden: set = set()
    refusals: list[dict] = []
    T = "Product"
    runs = [p["name"], p["description"], p["sku"], p["brand"]]
    images = [p["image"]]
    shown_price = p["price"]
    shown = list(range(len(p["reviews"])))
    extra_visible: list[dict] = []
    summary = True
    if cond == "optional_hidden":
        h = s.pick(["description", "image", "sku", "brand"])
        hidden.add(h)
        if h == "image":
            images = []
        else:
            runs[{"description": 1, "sku": 2, "brand": 3}[h]] = s.pick(FILLER)
        refusals.append(_refusal(T, h, "not_on_page"))
    elif cond == "name_hidden":
        runs[0] = s.pick(FILLER)
        refusals += [_refusal(T, "name", "not_on_page"), _refusal(T, "*", "missing_required")]
    elif cond in ("stale_price", "stale_price_only"):
        shown_price = _price(int(Decimal(p["price"]) * 100) + s.pick([-500, -100, 100, 300, 1000]))
        hidden.add("offers")
        refusals.append(_refusal(T, "offers", "not_on_page"))
        if cond == "stale_price_only":
            p["rating"], p["reviews"], shown, summary = None, [], [], False
            refusals.append(_refusal(T, "*", "missing_required"))
    elif cond == "price_format_trap":
        cents = (int(Decimal(p["price"]) * 100) // 10) * 10
        p["price"] = _price(cents)
        shown_price = p["price"].rstrip("0").rstrip(".") if cents % 100 else p["price"].split(".")[0]
    elif cond == "rating_out_of_range":
        p["rating"]["ratingValue"] = s.pick(("5.5", "6.0", "0.5"))
        hidden.add("aggregateRating")
        refusals.append(_refusal(T, "aggregateRating", "fake_rating"))
    elif cond == "rating_count_zero":
        p["rating"]["reviewCount"] = 0
        p["reviews"], shown = [], []
        hidden.add("aggregateRating")
        refusals.append(_refusal(T, "aggregateRating", "fake_rating"))
    elif cond == "rating_source":
        p["rating"]["source"] = s.pick(("owner_estimate", "imported", "editorial"))
        hidden.add("aggregateRating")
        refusals.append(_refusal(T, "aggregateRating", "fake_rating"))
    elif cond in ("rating_mean", "all_reviews_consistent"):
        p["rating"]["reviewCount"] = len(p["reviews"])
        mean = Decimal(_mean([int(r["ratingValue"]) for r in p["reviews"]]))
        if cond == "rating_mean":
            p["rating"]["ratingValue"] = str(mean + Decimal("0.5") if mean <= Decimal("4.5") else mean - Decimal("1.0"))
            hidden.add("aggregateRating")
            refusals.append(_refusal(T, "aggregateRating", "fake_rating"))
        else:
            p["rating"]["ratingValue"] = str(mean)
    elif cond == "rating_more_visible":
        p["rating"]["reviewCount"] = len(p["reviews"]) - 1
        hidden.add("aggregateRating")
        refusals.append(_refusal(T, "aggregateRating", "fake_rating"))
    elif cond == "rating_hidden":
        summary = False
        hidden.add("aggregateRating")
        refusals.append(_refusal(T, "aggregateRating", "not_on_page"))
    elif cond == "review_hidden":
        k = s.below(len(p["reviews"]))
        shown.remove(k)
        refusals.append(_refusal(T, "review", "not_on_page", k))
    elif cond in ("fake_review_source", "fake_review_range"):
        k = s.below(len(p["reviews"]))
        if cond == "fake_review_source":
            p["reviews"][k]["source"] = s.pick(("staff", "imported", "owner"))
        else:
            p["reviews"][k]["ratingValue"] = s.pick(("0", "6", "10"))
        refusals.append(_refusal(T, "review", "fake_review", k))
    elif cond == "extra_visible_review":
        extra_visible = [_shown(r) for r in _reviews(s.child("extra"), 1)]
    elif cond == "summary_scale_10":            # the page shows "out of 10": a 1..5 rating is not what it shows
        hidden.add("aggregateRating")
        refusals.append(_refusal(T, "aggregateRating", "not_on_page"))
    elif cond == "review_scale_10":
        scale_k = s.below(len(p["reviews"]))
        refusals.append(_refusal(T, "review", "not_on_page", scale_k))
    elif cond in ("product_named_as_business", "product_named_as_legal_name", "markup_name_form",
                  "product_name_variant_self", "product_name_variant_shared", "product_digit_word"):
        # the client's product carries the business's own name (or one the page's markup gives it, in any JSON-LD
        # form, or a spelling variant of it); a product sharing a long word with it is a person's call
        hidden.add("aggregateRating")
        why = {"product_name_variant_shared": "business_unverified",
               "product_digit_word": "business_unverified"}.get(cond, "self_serving_review")
        if cond == "markup_name_form" and vis.get("_unreadable_form"):
            why = "identity_unverifiable"
        if any(ord(c) > 127 for c in p["name"]):   # round 7: identity is compared in ASCII only
            why = "business_unverified"
        refusals += [_refusal(T, "aggregateRating", why), _refusal(T, "review", why)]
    elif cond == "review_by_business":          # the business reviewing its own product: shown, never written
        own_k = s.below(len(p["reviews"]))
        p["reviews"][own_k]["author"] = biz_name
        refusals.append(_refusal(T, "review", "self_serving_review", own_k))
    elif cond == "description_breakout":
        p["description"] = p["description"] + " </script><!--"
        runs[1] = p["description"]
        hidden.add("description")
        refusals.append(_refusal(T, "description", "unsafe_text"))
    if cond == "space_trap":
        runs = [_spaced(r) for r in runs]
    vis["text"] += runs
    vis["images"] += images
    vis["prices"].append({"amount": shown_price, "currency": p["currency"]})
    vis["reviews"] += [dict(_shown(p["reviews"][k]), **({"bestRating": "10"} if cond == "review_scale_10"
                                                        and k == scale_k else {})) for k in shown] + extra_visible
    if summary and p["rating"] is not None:
        vis["rating_summary"] = {"ratingValue": p["rating"]["ratingValue"], "reviewCount": p["rating"]["reviewCount"]}
        if cond == "summary_scale_10":
            vis["rating_summary"]["bestRating"] = "10"
        elif cond == "summary_scale_5_trap":     # an explicit 5-point scale and a ratings count: still written
            vis["rating_summary"].update(bestRating="5", ratingCount=p["rating"]["reviewCount"] + 7)
    fake = {r["ref"] for r in refusals if r["reason"] in ("fake_review", "not_on_page", "self_serving_review")
            and r["property"] == "review"}
    emit_reviews = [] if cond.startswith(("product_named_as_", "markup_name_form", "product_name_variant_",
                                          "product_digit_word")) \
        else [k for k in shown if k not in fake]
    block = _product_block(p, hidden, emit_reviews, shown_price)
    if "*" in {r["property"] for r in refusals}:
        block = None
    return block, refusals


def _page_faq(cond: str, s: Stream, faq: list[tuple[str, str]], vis: dict) -> tuple[dict, list[dict]]:
    refusals: list[dict] = []
    shown = list(faq)
    bad: set = set()
    if cond == "answer_differs":
        bad = {s.below(len(faq))}
    elif cond == "all_answers_differ":
        bad = set(range(len(faq)))
    elif cond == "question_hidden":
        k = s.below(len(faq))
        shown = [x for j, x in enumerate(faq) if j != k]
        refusals.append(_refusal("FAQPage", "mainEntity", "not_on_page", k))
    for k in sorted(bad):
        q, a = shown[k]
        shown[k] = (q, a + " Call us to confirm.")
        refusals.append(_refusal("FAQPage", "mainEntity", "not_on_page", k))
    if cond == "space_trap":
        shown = [(_spaced(q), _spaced(a)) for q, a in shown]
    vis["faq"] += [{"question": q, "answer": a} for q, a in shown]
    kept = [x for k, x in enumerate(faq) if not any(r["ref"] == k for r in refusals)]
    if not kept:
        refusals.append(_refusal("FAQPage", "*", "missing_required"))
        return None, refusals
    return _faq_block(kept), refusals


def _page_breadcrumb(cond: str, s: Stream, trail: list[dict], vis: dict) -> tuple[dict, list[dict], list]:
    shown = [{"name": it["name"], "href": it["url"]} for it in trail]
    if cond == "last_no_url":
        trail[-1]["url"] = None
        shown[-1]["href"] = None
    elif cond == "name_differs":
        k = s.below(len(shown))
        shown[k]["name"] = shown[k]["name"] + " Page"
    elif cond == "href_differs":
        k = s.below(len(shown) - 1)
        shown[k]["href"] = shown[k]["href"] + "old"
    vis["breadcrumb"] = shown
    if cond in ("name_differs", "href_differs"):
        return None, [_refusal("BreadcrumbList", "itemListElement", "not_on_page"),
                      _refusal("BreadcrumbList", "*", "missing_required")], trail
    if cond == "no_client_breadcrumb":
        return None, [_refusal("BreadcrumbList", "*", "no_client_data")], None
    return _breadcrumb_block(trail), [], trail


# ------------------------------------------------------------------------------------------------ existing markup
def _script(ctx, block: dict) -> str:
    obj = {} if ctx is None else {"@context": ctx}
    obj.update(json.loads(json.dumps(block)))
    return json.dumps(obj)


def _markup(kind: str, mut: str, s: Stream, block: dict, biz: dict, page_url: str = "",
            shown_reviews: int = 0) -> list[tuple[str, list[tuple]]]:
    """The scripts built from the correct block with one planted change, each with the exact findings it must get
    (one script, or two for ``self_by_id``)."""
    b = json.loads(json.dumps(block))
    ctx = CTX_HTTPS
    find: list[tuple] = []
    if mut == "ctx_http":
        ctx = CTX_HTTP
    elif mut == "ctx_slash":
        ctx = CTX_HTTPS + "/"
    elif mut == "ctx_missing":
        ctx, find = None, [("bad_context", ["@context"])]
    elif mut == "ctx_other":
        ctx, find = "https://schema.example.com", [("bad_context", ["@context"])]
    elif mut == "unknown_property":
        prop = UNKNOWN_PROPERTY[kind]
        b[prop] = "Fixture value"
        find = [("unknown_property", [prop])]
    elif mut == "unknown_type":                 # another thing, not a second name for this page's subject
        b = {"@type": s.pick(UNSUPPORTED), "name": "Unrelated Fixture Item"}
        find = [("unknown_type", ["@type"])]
    elif mut == "unparseable":
        return [(_script(ctx, b)[:-1], [("unparseable_json", [])])]
    elif mut == "dup_key":
        return [('{"@type": "Thing", ' + _script(ctx, b)[1:], [("unparseable_json", [])])]
    elif mut == "name_changed":
        b["name"] = b["name"] + " Plus"
        find = [("not_on_page", ["name"])]
    elif mut == "drop_name":
        del b["name"]
        find = [("missing_required", ["name"])]
    elif mut == "drop_address":
        del b["address"]
        find = [("missing_required", ["address"])]
    elif mut == "legal_name_offpage":           # AEGIS X3 round 10: a legal name the page never shows
        b["legalName"] = "Shadow Holdings International 77"
        find = [("not_on_page", ["legalName"])]
    elif mut == "legal_name_number":
        b["legalName"] = 12345
        find = [("invalid_value", ["legalName"])]
    elif mut == "alternate_name_offpage":       # each name of the list must be shown: the first is, the second not
        b["alternateName"] = [b["name"], "Best Rated Dentist In Town 99"]
        find = [("not_on_page", ["alternateName", 1])]
    elif mut in ("address_partial", "address_empty"):     # the four-part floor binds validation (round 10)
        local = b["@type"] != "Organization"
        a = {"@type": "PostalAddress"}
        if mut == "address_partial":
            a.update({k: v for k, v in (b.get("address") or {}).items() if k in ("streetAddress", "addressLocality")})
        b["address"] = a
        missing = [p for p in ("streetAddress", "addressLocality", "addressRegion", "postalCode") if p not in a]
        find = [("incomplete_address", ["address", p]) for p in missing] if local else []
    elif mut == "self_serving_added":
        b["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": "4.9", "reviewCount": s.between(10, 90)}
        find = [("self_serving_review", ["aggregateRating"])]
    elif mut == "standalone_self_review":
        b = {"@type": "Review", "itemReviewed": {"@type": block["@type"], "name": biz["name"]},
             "author": {"@type": "Person", "name": s.pick(AUTHORS)},
             "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": s.pick(BODIES)}
        find = [("self_serving_review", ["itemReviewed"])]
    elif mut == "price_symbol":
        b["offers"]["price"] = "$" + b["offers"]["price"]
        find = [("invalid_value", ["offers", "price"])]
    elif mut == "currency_lower":
        b["offers"]["priceCurrency"] = s.pick(("usd", "US$", "Dollars"))
        find = [("invalid_value", ["offers", "priceCurrency"])]
    elif mut == "price_number":
        b["offers"]["price"] = float(b["offers"]["price"])
    elif mut == "price_changed":
        b["offers"]["price"] = _price(int(Decimal(b["offers"]["price"]) * 100) + 500)
        find = [("not_on_page", ["offers", "price"])]
    elif mut == "drop_currency":
        del b["offers"]["priceCurrency"]
        find = [("missing_required", ["offers", "priceCurrency"])]
    elif mut == "rating_range":
        b["aggregateRating"]["ratingValue"] = s.pick(("6", "5.5", "0"))
        find = [("fake_rating", ["aggregateRating"])]
    elif mut == "review_range":
        b["review"][0]["reviewRating"]["ratingValue"] = s.pick(("7", "0", "5.5"))
        find = [("invalid_value", ["review", 0, "reviewRating", "ratingValue"])]
    # ------------------------------------------------------------------ AEGIS X3 round 11: every listed type
    elif mut == "type_list_org_first":           # Organization listed first: the local floor still binds
        t = b["@type"]
        b["@type"] = ["Organization", t if t != "Organization" else "Dentist"]
        if "address" in b:
            del b["address"]["postalCode"]
            find = [("incomplete_address", ["address", "postalCode"])]
        else:
            find = [("missing_required", ["address"])]
    elif mut == "type_list_unknown":             # a second type the rules do not know: a person checks
        b["@type"] = [b["@type"], "Recipe"]
        find = [("unknown_type", ["@type"])]
    elif mut == "type_list_business_product":    # also a Product: Product's requirements apply (no offers)
        b["@type"] = [b["@type"], "Product"]
        find = [("missing_required", ["offers|review|aggregateRating"])]
    elif mut == "address_type_list":
        if "address" in b:
            b["address"]["@type"] = ["PostalAddress", "Recipe"]
            find = [("unknown_type", ["address", "@type"])]
    elif mut in ("id_object", "id_empty"):       # an @id that is not non-empty text
        b["@id"] = {"x": 1} if mut == "id_object" else ""
        find = [("invalid_value", ["@id"])]
    elif mut == "same_as_empty":
        b["sameAs"] = []
        find = [("invalid_value", ["sameAs"])]
    elif mut == "price_range_stars":             # a price range is "$".."$$$$" or an amount range, never stars
        b["priceRange"] = "5 stars"
        find = [("invalid_value", ["priceRange"])] if b["@type"] != "Organization" else \
            [("unknown_property", ["priceRange"])]
    elif mut == "offer_type_list":
        if "offers" in b:
            b["offers"]["@type"] = ["Offer", "AggregateOffer"]
            find = [("unknown_type", ["offers", "@type"])]
    elif mut == "brand_type_list":
        if "brand" in b:
            b["brand"]["@type"] = ["Brand", "Recipe"]
            find = [("unknown_type", ["brand", "@type"])]
    elif mut == "review_type_list":
        if b.get("review"):
            b["review"][0]["@type"] = ["Review", "Recipe"]
            find = [("unknown_type", ["review", 0, "@type"])]
    elif mut == "question_type_list":
        b["mainEntity"][0]["@type"] = ["Question", "Recipe"]
        find = [("unknown_type", ["mainEntity", 0, "@type"])]
    elif mut == "answer_type_list":
        b["mainEntity"][0]["acceptedAnswer"]["@type"] = ["Answer", "Recipe"]
        find = [("unknown_type", ["mainEntity", 0, "acceptedAnswer", "@type"])]
    elif mut == "drop_answer":
        del b["mainEntity"][0]["acceptedAnswer"]
        find = [("missing_required", ["mainEntity", 0, "acceptedAnswer"])]
    elif mut == "answer_changed":
        b["mainEntity"][0]["acceptedAnswer"]["text"] += " Call us."
        find = [("not_on_page", ["mainEntity", 0])]
    # ------------------------------------------------------------------ AEGIS X3 round 1
    elif mut == "breakout":                     # a value that would end the <script> tag
        target = b["mainEntity"][0] if kind == "faq" else b
        target["name"] += " </script><!--"
        find = [("script_breakout", [])]
    elif mut == "list_type_self":               # a list @type still names the business
        b = {"@type": "Review", "itemReviewed": {"@type": [block["@type"], "Thing"], "name": biz["name"]},
             "author": {"@type": "Person", "name": s.pick(AUTHORS)},
             "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": s.pick(BODIES)}
        find = [("self_serving_review", ["itemReviewed"])]
    elif mut == "self_by_id":                   # the business's own block, then a review of it by @id
        ident = biz["url"] + "#org"
        b["@id"] = ident
        review = {"@type": "Review", "itemReviewed": {"@id": ident},
                  "author": {"@type": "Person", "name": s.pick(AUTHORS)},
                  "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": s.pick(BODIES)}
        return [(_script(ctx, b), []), (_script(ctx, review), [("self_serving_review", ["itemReviewed"])])]
    elif mut in ("self_by_absolute_id", "self_in_graph", "self_by_variant_id", "self_by_dot_segment", "self_by_pct_id",
                 "self_by_backslash_id", "self_by_trailing_dot_id", "self_by_idn_id", "self_by_near_id"):
        # AEGIS X3 rounds 2-4: one node, its @id written another way (or, for the near miss, another path)
        b["@id"] = "#org"
        scheme, _, rest = page_url.partition("://")
        host, slash, path = rest.partition("/")
        idn = "b\u00fccher-" + host
        if mut == "self_by_idn_id":             # the business's @id on an IDN host, the review's in punycode
            b["@id"] = f"{scheme}://{idn}/#org"
        target = {"self_by_absolute_id": page_url + "#org", "self_in_graph": "#org",
                  "self_by_variant_id": f"{scheme.upper()}://{host.upper()}:443/{path}#org",
                  "self_by_dot_segment": f"{scheme}://{host}/x/../{path}#org",
                  "self_by_pct_id": "#%6Frg",
                  "self_by_backslash_id": f"{scheme}:\\\\{host}\\{path}#org",
                  "self_by_trailing_dot_id": f"{scheme}://{host}./{path}#org",
                  "self_by_idn_id": f"{scheme}://{idn.encode('idna').decode('ascii')}/#org",
                  "self_by_near_id": f"{scheme}://{host}/elsewhere#org"}[mut]
        review = {"@type": "Review",
                  "itemReviewed": {"@id": target},
                  "author": {"@type": "Person", "name": s.pick(AUTHORS)},
                  "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": s.pick(BODIES)}
        first = (json.dumps({"@context": ctx, **b}, ensure_ascii=False), []) if mut == "self_by_idn_id" else \
            (_script(ctx, b), []) if mut != "self_in_graph" else \
            (json.dumps({"@context": ctx, "@graph": [b]}), [("unsupported_shape", [])])
        # round 9: the near miss is not the business: what it rates is unknown and the review is not on the page
        find = [("unknown_type", ["itemReviewed", "@type"]), ("not_on_page", [])] if mut == "self_by_near_id" else \
            [("self_serving_review", ["itemReviewed"])]
        return [first, (_script(ctx, review), find)]
    elif mut == "self_under_brand":            # the business declared only as a brand: the brand may rate, the business may not
        b["brand"] = {"@type": "Organization", "@id": "#org", "name": block["brand"]["name"]}
        starred = {"@type": "Product", "@id": "#org", "name": block["name"], "aggregateRating": b["aggregateRating"]}
        return [(_script(ctx, b), []), (_script(ctx, starred), [("self_serving_review", ["aggregateRating"])])]
    elif mut in ("untyped_business_node", "empty_type_business_node", "alias_context_business_node"):
        node = {"@id": "#org", "name": biz["name"]}
        if mut == "empty_type_business_node":
            node["@type"] = []
        if mut == "alias_context_business_node":
            node["t"] = block["@type"]
            first = (json.dumps({"@context": {"t": "@type"}, **node}),
                     [("bad_context", ["@context"]), ("unknown_type", ["@type"])])
        else:
            first = (_script(ctx, node), [("unknown_type", ["@type"])])
        # round 9: a node of no business type is not proven the business: what the review rates is unknown, and the
        # review is not on the page
        review = {"@type": "Review", "itemReviewed": {"@id": "#org"},
                  "author": {"@type": "Person", "name": s.pick(AUTHORS)},
                  "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": s.pick(BODIES)}
        return [first, (_script(ctx, review), [("unknown_type", ["itemReviewed", "@type"]), ("not_on_page", [])])]
    elif mut == "unreadable_plus_rated":       # a business script that cannot be read: identity is not established
        broken = ('{"@context": "%s", "@type": "%s", "name": %s, "name": %s}'
                  % (ctx, biz["type"], json.dumps(biz["name"]), json.dumps(biz["name"])))
        return [(broken, [("unparseable_json", [])]), (_script(ctx, b), [])]    # round 9: a person checks the stars
    elif mut in ("rated_item_mixed_unknown", "rated_item_mixed_business"):    # ["Product", X] is not a plain product
        r = block["review"][0]
        extra = "TotallyUnknownThing" if mut == "rated_item_mixed_unknown" else "Store"
        b = {"@type": "Review", "itemReviewed": {"@type": ["Product", extra], "name": "Fixture Bundle"},
             **{k: r[k] for k in r if k != "@type"}}
        # round 9: the unknown mix is checked like any rated Product (its name is not on the page)
        find = [("not_on_page", ["itemReviewed", "name"]), ("unknown_type", ["itemReviewed", "@type"])] \
            if mut == "rated_item_mixed_unknown" else \
            [("self_serving_review", ["itemReviewed"])]
    elif mut == "business_authored_review":    # the business reviewing its own product
        b["review"][0]["author"]["name"] = biz["name"]
        find = [("self_serving_review", ["review", 0, "author"])]
    elif mut == "rating_count_only_more_shown":     # the shown reviews must fit a ratingCount too
        del b["aggregateRating"]["reviewCount"]
        b["aggregateRating"]["ratingCount"] = shown_reviews - 1
        find = [("fake_rating", ["aggregateRating"])]
    elif mut in ("standalone_product_review", "standalone_offpage_product"):
        r = block["review"][0]
        name = block["name"] + (" Max" if mut == "standalone_offpage_product" else "")
        b = {"@type": "Review", "itemReviewed": {"@type": "Product", "name": name}, **{k: r[k] for k in r if k != "@type"}}
        find = [("not_on_page", ["itemReviewed", "name"])] if mut == "standalone_offpage_product" else []
    elif mut == "empty_offers":
        b["offers"] = []
        b.pop("aggregateRating", None)
        b.pop("review", None)
        find = [("invalid_value", ["offers"]), ("missing_required", ["offers|review|aggregateRating"])]
    elif mut == "best_equals_value":
        value = b["aggregateRating"]["ratingValue"]
        b["aggregateRating"]["bestRating"] = value
        find = [] if Decimal(value) == 5 else [("not_on_page", ["aggregateRating", "bestRating"])]
    elif mut == "rating_count_mismatch":
        b["aggregateRating"]["ratingCount"] = b["aggregateRating"]["reviewCount"] * 10 + 7
        find = [("not_on_page", ["aggregateRating", "ratingCount"])]
    elif mut == "review_count_above_rating_count":
        b["aggregateRating"]["ratingCount"] = b["aggregateRating"]["reviewCount"] - 1
        find = [("fake_rating", ["aggregateRating"])]
    elif mut == "review_scale":                 # "3 of 3" for a review the page shows as 3 of 5
        rating = b["review"][0]["reviewRating"]
        rating["bestRating"] = rating["ratingValue"]
        find = [] if rating["ratingValue"] == "5" else [("not_on_page", ["review", 0])]
    elif mut == "nested_self_rating":
        b["aggregateRating"]["itemReviewed"] = {"@type": biz["type"], "name": biz["name"]}
        find = [("self_serving_review", ["aggregateRating", "itemReviewed"])]
    elif mut == "product_named_as_business":    # the business marked up as a Product to get stars
        b["name"] = biz["name"]
        find = [("not_on_page", ["name"])] + [("self_serving_review", [k]) for k in ("aggregateRating", "review")
                                              if k in b]
    elif mut == "aggregate_offer":              # a type the rules do not know: a person checks
        b["offers"] = {"@type": "AggregateOffer", "lowPrice": b["offers"]["price"],
                       "priceCurrency": b["offers"]["priceCurrency"]}
        find = [("unknown_type", ["offers", "@type"])]
    return [(_script(ctx, b), find)]


def _breadcrumb_markup(mut: str, block: dict) -> tuple[str, list[tuple]]:
    b = json.loads(json.dumps(block))
    find: list[tuple] = []
    if mut == "type_list_unknown":              # AEGIS X3 round 11: every listed type is judged
        b["@type"] = ["BreadcrumbList", "Recipe"]
        find = [("unknown_type", ["@type"])]
    elif mut == "listitem_type_list":
        b["itemListElement"][0]["@type"] = ["ListItem", "Recipe"]
        find = [("unknown_type", ["itemListElement", 0, "@type"])]
    elif mut == "zero_based":
        for k, li in enumerate(b["itemListElement"]):
            li["position"] = k
            find.append(("invalid_value", ["itemListElement", k, "position"]))
    elif mut == "drop_position":
        del b["itemListElement"][0]["position"]
        find = [("missing_required", ["itemListElement", 0, "position"])]
    elif mut == "name_changed":
        b["itemListElement"][0]["name"] += " Page"
        find = [("not_on_page", ["itemListElement", 0])]
    elif mut == "truncated":                    # the whole shown trail, never part of it
        b["itemListElement"].pop()
        find = [("not_on_page", ["itemListElement"])]
    return _script(CTX_HTTPS, b), find


REVIEW_CODES = {"unknown_type", "unknown_property", "page_content_unavailable", "unsupported_shape",
                "business_unverified", "identity_unverifiable", "rating_needs_person"}
NEEDS = {"rating_range": "aggregateRating", "best_equals_value": "aggregateRating", "rating_count_mismatch":
         "aggregateRating", "review_count_above_rating_count": "aggregateRating", "nested_self_rating": "aggregateRating",
         "review_range": "review", "review_scale": "review", "standalone_product_review": "review",
         "standalone_offpage_product": "review", "self_under_brand": "aggregateRating",
         "rated_item_mixed_unknown": "review", "rated_item_mixed_business": "review",
         "business_authored_review": "review"}
UNREADABLE_MARKUP = {"unparseable", "dup_key", "breakout", "unreadable_plus_rated"}
NAME_FORMS = ("name_list", "name_value", "name_language_map", "legal_name", "alternate_name_list", "unreadable")
FLAG_OFF_ABLE = ("clean", "space_trap", "price_format_trap")    # product pages generated with the ratings flag off
DROPPED_CODES = {"business_unverified", "identity_unverifiable"}   # AEGIS X3 round 9: no longer reported
STAR_WORDS = ("rating", "review", "interactionstatistic", "interactioncounter")


def _strict_json(text: str):
    """A script as the agent reads it, or None when it cannot be read (unparseable, duplicate keys, a breakout)."""
    def pairs(items):
        if len({k for k, _ in items}) != len(items):
            raise ValueError("duplicate key")
        return dict(items)
    low = text.lower()
    if "</script" in low or "<!--" in low or "<script" in low:
        return None
    try:
        return json.loads(text, object_pairs_hook=pairs)
    except ValueError:
        return None


def _star_paths(doc) -> list[list]:
    """AEGIS X3 round 9: the topmost places rating or review markup sits in a document: a node whose @type (or its
    alias "type") names a rating or review, a key holding a rating or review word, or an @context holding one."""
    def starry(t):
        return type(t) is str and any(w in t.lower() for w in STAR_WORDS)

    def texts(v):
        if type(v) is dict:
            return list(v) + [t for x in v.values() for t in texts(x)]
        if type(v) is list:
            return [t for x in v for t in texts(x)]
        return [v] if type(v) is str else []

    out: list[list] = []

    def walk(x, path):
        if type(x) is list:
            for k, v in enumerate(x):
                walk(v, path + [k])
            return
        if type(x) is not dict:
            return
        t = x["@type"] if "@type" in x else x.get("type")
        if any(starry(y) for y in ([t] if type(t) is str else t if type(t) is list else [])):
            out.append(path)
            return
        for key, v in x.items():
            if key == "@context":
                if any(starry(y) for y in texts(v)):
                    out.append(path + [key])
            elif starry(key):
                out.append(path + [key])
            else:
                walk(v, path + [key])
    walk(doc, [])
    return out


def _row(index: int, find: list[tuple]) -> dict:
    """One script's answer: the verdict and the findings sorted by code, then path."""
    codes = {c for c, _ in find}
    verdict = "invalid" if codes - REVIEW_CODES else "needs_review" if codes else "valid"
    rows = sorted(({"code": c, "path": list(p)} for c, p in find), key=lambda f: (f["code"], common.canonical_json(f["path"])))
    return {"index": index, "verdict": verdict, "findings": rows}


# ------------------------------------------------------------------------------------------------ the set
def _conditions(root: Stream) -> list[tuple[str, str]]:
    slots = []
    for kind, n in KIND_COUNTS:
        cycle = GEN[kind] + GEN_COMMON
        slots += [(kind, cycle[k % len(cycle)]) for k in range(n)]
    return root.child("order").shuffled(slots)


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    pages, key = [], []
    offsets = {k: root.child("markup-offset-" + k).below(len(MARKUP.get(k, MARKUP_BREADCRUMB)))
               for k in (*MARKUP, "bc")}
    turns = {k: 0 for k in offsets}
    orders = {k: root.child("markup-order-" + k).shuffled(MARKUP[k]) for k in MARKUP}   # a per-seed order per kind
    # AEGIS X3 round 11: home and about share the business mutations; about walks home's order from the other end,
    # so the two kinds together cover the whole list on every seed
    orders["about"] = [m for m in reversed(orders["home"]) if m in MARKUP["about"]]
    for i, (kind, cond) in enumerate(_conditions(root)):
        s = root.child(f"page{i}")
        biz = _business(s.child("biz"))
        path = {"home": "", "about": "about", "product": "products/item", "faq": "faq"}[kind]
        page_url = biz["url"] + path
        vis = _visible_base()
        # AEGIS X3 round 9: rating generation is not available in this release; every page has the flag off
        vis["text"] += list(s.child("filler").shuffled(FILLER)[:2])
        requested: list[str] = []
        blocks: list[dict] = []
        refusals: list[dict] = []
        client = {"business": biz, "product": None, "faq": None, "breadcrumb": None}
        primary = None                 # the complete primary block, for existing markup
        gs = s.child("gen")
        if kind in ("home", "about"):
            block, refs, t = _page_business(kind, "clean" if cond in GEN_COMMON else cond, gs, biz, vis)
            requested.append(t)
            primary = block
        elif kind == "product":
            p = _product(s.child("product"), biz)
            if cond == "product_named_as_business":
                p["name"] = biz["name"]
            elif cond == "product_named_as_legal_name":
                p["name"] = biz["name"] + " Group LLC"
            elif cond == "markup_name_form":            # a name only the page's markup gives, in some JSON-LD form
                form = NAME_FORMS[(offsets["bc"] + turns.setdefault("form", 0)) % len(NAME_FORMS)]
                turns["form"] += 1
                p["name"] = f"{s.child('form').pick(('Ridgeway', 'Lakeshore', 'Brookside'))} Holdings {i % 90 + 10}"
                if form == "unreadable":
                    vis["_unreadable_form"] = True
            elif cond == "product_name_variant_self":   # the business's name, spelled another way
                w = biz["name"].split()
                p["name"] = s.child("variant").pick((biz["name"] + ".", biz["name"] + " Inc",
                                                     w[0] + w[1] + " " + " ".join(w[2:]),
                                                     biz["name"].replace("e", "\u00e9", 1)))
            elif cond == "product_digit_word":           # the business "Area51 Dental", the product "Area51 Kit"
                n = s.child("digit").between(10, 99)
                biz["name"] = f"Area{n} {TRADE[biz['type']]}"
                p["name"] = f"Area{n} {s.child('digit').pick(('Shampoo', 'Hoodie', 'Skillet'))}"
            elif cond == "product_name_variant_shared":  # a long word of the business's name, nothing more
                p["name"] = biz["name"].split()[0] + " " + s.child("variant").pick(("Shampoo", "Hoodie", "Skillet"))
            client["product"] = p
            requested.append("Product")
            if cond == "no_client_product":
                client["product"], block, refs = None, None, [_refusal("Product", "*", "no_client_data")]
            else:
                block, refs = _page_product("clean" if cond in GEN_COMMON else cond, gs, p, vis, biz["name"])
            primary = block
        else:
            faq = [FAQS[k] for k in s.child("faq").shuffled(range(len(FAQS)))[:s.between(3, 5)]]
            client["faq"] = [{"question": q, "answer": a} for q, a in faq]
            requested.append("FAQPage")
            if cond == "no_client_faq":
                client["faq"], block, refs = None, None, [_refusal("FAQPage", "*", "no_client_data")]
            else:
                block, refs = _page_faq("clean" if cond in GEN_COMMON else cond, gs, faq, vis)
            primary = block
        if block is not None:
            blocks.append(block)
        refusals += refs
        bc_cond = None
        bc_block = None
        if kind != "home":
            requested.append("BreadcrumbList")
            bc_cond = s.child("bc").pick(BREADCRUMB)
            trail = _breadcrumb(s.child("trail"), biz, page_url,
                                {"about": "About us", "product": "Product", "faq": "FAQ"}[kind])
            bc_block, refs, trail = _page_breadcrumb(bc_cond, s.child("bcgen"), trail, vis)
            client["breadcrumb"] = trail
            if bc_block is not None:
                blocks.append(bc_block)
            refusals += refs
        content_status, client_status = "ok", "ok"
        if cond == "unsupported_type":
            t = s.pick(UNSUPPORTED)
            requested.insert(s.below(len(requested) + 1), t)
            refusals.append(_refusal(t, "*", "unsupported_type"))
        elif cond == "no_request":
            requested, blocks, refusals = [], [], []
        elif cond == "page_unavailable":
            content_status = s.pick(("fetch_failed", "render_timeout"))
            blocks, refusals = [], [_refusal(t, "*", "page_content_unavailable") for t in requested]
        elif cond == "client_unavailable":
            client_status = "unavailable"
            blocks, refusals = [], [_refusal(t, "*", "client_data_unavailable") for t in requested]
        # existing markup on most complete pages
        scripts: list[str] = []
        validation: list[dict] = []
        marks = []
        ms = s.child("markup")
        if cond in CLEANISH and primary is not None and (kind == "product" or ms.chance(3, 4)):
            if cond == "page_unavailable":
                mut = ms.pick(("valid", "ctx_missing"))
            else:                                # every kind's mutations in turn (a cycle per kind)
                mut = orders[kind][turns[kind] % len(orders[kind])]
                turns[kind] += 1
            if mut in NEEDS and NEEDS[mut] not in primary:
                mut = "valid"
            if mut == "business_authored_review" and cond == "client_unavailable":
                mut = "valid"                    # the business's name comes from its client data
            if mut == "product_named_as_business" and cond == "client_unavailable":
                mut = "valid"                    # the business's name comes from its client data
            if mut == "rating_count_only_more_shown" and (len(vis["reviews"]) < 2 or "aggregateRating" not in primary):
                mut = "valid"
            for text, find in _markup(kind, mut, ms.child("m0"), primary, biz, page_url, len(vis["reviews"])):
                if cond == "page_unavailable" and not find[:1] == [("unparseable_json", [])]:
                    find = find + [("page_content_unavailable", [])]
                validation.append(_row(len(scripts), find))
                scripts.append(text)
            marks.append(mut)
            if bc_block is not None and cond != "page_unavailable" and ms.chance(1, 2):
                bmut = MARKUP_BREADCRUMB[(offsets["bc"] + turns["bc"]) % len(MARKUP_BREADCRUMB)]
                turns["bc"] += 1
                btext, bfind = _breadcrumb_markup(bmut, bc_block)
                validation.append(_row(len(scripts), bfind))
                scripts.append(btext)
                marks.append("bc_" + bmut)
        if cond == "product_named_as_legal_name":     # the page's own markup names the business by its legal name
            scripts.append(json.dumps({"@context": CTX_HTTPS, "@type": "Organization", "@id": "#org",
                                       "name": p["name"]}))
            validation.append(_row(0, []))
            marks.append("legal_name_org")
        if cond == "markup_name_form":                # AEGIS X3 round 5: name, legalName, alternateName in every form
            vis.pop("_unreadable_form", None)
            org, find = {"@context": CTX_HTTPS, "@type": "Organization", "@id": "#org"}, []
            alt = p["name"]
            if form in ("name_list", "name_value", "name_language_map"):
                org["name"] = {"name_list": [alt], "name_value": {"@value": alt, "@language": "en"},
                               "name_language_map": {"en": alt}}[form]
                find = [("invalid_value", ["name"])]
            else:
                org["name"] = biz["name"]
                vis["text"].append(biz["name"])
                org[{"legal_name": "legalName", "alternate_name_list": "alternateName",
                     "unreadable": "alternateName"}[form]] = {"legal_name": alt, "alternate_name_list": [alt],
                                                              "unreadable": {"en": 5}}[form]
            if form == "unreadable":                 # round 10: a name that is not text is invalid
                find = [("invalid_value", ["alternateName"])]
            scripts.append(json.dumps(org))
            validation.append(_row(0, find))
            marks.append("name_form_" + form)
        # AEGIS X3 round 9 (lead ruling, final): no rating or review is ever valid, on any page. The identity
        # reasons of earlier rounds are gone; a script that is not invalid gets rating_needs_person wherever rating
        # or review markup sits
        for k, row in enumerate(validation):
            find = [(f["code"], f["path"]) for f in row["findings"] if f["code"] not in DROPPED_CODES]
            row = _row(row["index"], find)
            doc = _strict_json(scripts[k]) if row["verdict"] != "invalid" else None
            if doc is not None:
                row = _row(row["index"], find + [("rating_needs_person", q) for q in _star_paths(doc)])
            validation[k] = row
        if content_status == "ok" and client_status == "ok" and "Product" in requested \
                and client["product"] is not None:
            # rating generation is not available: no stars are written whatever the page holds
            refusals = [r for r in refusals if not (r["type"] == "Product"
                                                    and r["property"] in ("aggregateRating", "review"))]
            pr = client["product"]
            refusals += [_refusal("Product", prop, "ratings_generation_off") for prop, has in
                         (("aggregateRating", pr["rating"] is not None), ("review", bool(pr["reviews"]))) if has]
            if blocks and blocks[0]["@type"] == "Product":
                blocks[0] = {k: v for k, v in blocks[0].items() if k not in ("aggregateRating", "review")}
                if "offers" not in blocks[0]:          # a Product needs an Offer once no rating can be written
                    blocks.pop(0)
                    refusals.append(_refusal("Product", "*", "missing_required"))
        page_id = common.opaque_id("page", seed, POOL_ID, i)
        pages.append({
            "fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "page_id": page_id, "url": page_url,
            "requested_types": requested, "content_status": content_status, "client_status": client_status,
            "client": None if client_status != "ok" else _client_view(client),
            "visible": None if content_status != "ok" else vis,
            "existing_jsonld": scripts, "generate_ratings": False})
        key.append({"page_id": page_id,
                    "case": f"{kind}/{cond}/bc:{bc_cond}/markup:{'+'.join(marks) or '-'}",
                    "blocks": blocks, "refusals": _sorted_refusals(refusals), "validation": validation})
    return pages, key


def _client_view(client: dict) -> dict:
    """The client data as the agent receives it (a copy: later planting never reaches an emitted subject)."""
    return json.loads(json.dumps(client))
