"""SEO-X3 schema generator + validator: certification against the shared MVP pool (SEO-X3, 320 pages per seed) and the
rules one by one. The key is the generator's planted answer; this test never imports the pool's oracle."""

import copy
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

import schema_markup as sm

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
CTX = "https://schema.org"

BIZ = {"type": "Dentist", "name": "Desert Sky Dental 12", "street": "4533 Testwell Drive", "locality": "Las Vegas",
       "region": "NV", "postal_code": "89101", "country": "US", "telephone": "+17025550102",
       "url": "https://desert-sky.test/", "logo": "https://desert-sky.test/img/logo", "price_range": "$$",
       "same_as": ["https://social.example.com/desert-sky"], "rating": None, "reviews": None}
PRODUCT = {"name": "Gentle Pet Shampoo", "description": "Soft and kind.", "image": "https://desert-sky.test/img/sh",
           "sku": "GPS-10", "brand": "Harborline", "price": "19.90", "currency": "USD",
           "rating": {"ratingValue": "4.5", "reviewCount": 10, "source": "customers"},
           "reviews": [{"author": "Ana L", "ratingValue": "5", "body": "Great.", "datePublished": "2026-03-01",
                        "source": "customer"},
                       {"author": "Ray C", "ratingValue": "4", "body": "Good.", "datePublished": "2026-03-02",
                        "source": "customer"}]}
FAQ = [{"question": "Do you take walk-ins?", "answer": "Yes."}, {"question": "Parking?", "answer": "Behind us."}]
TRAIL = [{"name": "Home", "url": "https://desert-sky.test/"}, {"name": "FAQ", "url": None}]


def visible(**kw):
    v = {"text": ["Desert Sky Dental 12", "4533 Testwell Drive", "Las Vegas", "NV", "89101", "US", "(702) 555-0102",
                  "$$", "Gentle Pet Shampoo", "Soft and kind.", "GPS-10", "Harborline"],
         "images": ["https://desert-sky.test/img/logo", "https://desert-sky.test/img/sh"],
         "links": ["https://desert-sky.test/", "https://social.example.com/desert-sky"],
         "prices": [{"amount": "19.9", "currency": "USD"}],
         "reviews": [{k: r[k] for k in ("author", "ratingValue", "body", "datePublished")} for r in PRODUCT["reviews"]],
         "rating_summary": {"ratingValue": "4.5", "reviewCount": 10},
         "faq": copy.deepcopy(FAQ), "breadcrumb": [{"name": "Home", "href": "https://desert-sky.test/"},
                                                  {"name": "FAQ", "href": None}]}
    v.update(kw)
    return v


def page(types=("Dentist",), vis=None, client=None, scripts=(), content="ok", client_status="ok"):
    c = {"business": copy.deepcopy(BIZ), "product": copy.deepcopy(PRODUCT), "faq": copy.deepcopy(FAQ),
         "breadcrumb": copy.deepcopy(TRAIL)}
    c.update(client or {})
    return {"page_id": "p1", "url": "https://desert-sky.test/", "requested_types": list(types),
            "content_status": content, "client_status": client_status, "client": c,
            "visible": visible() if vis is None else vis, "existing_jsonld": list(scripts)}


def refusals(result):
    return {(r.type, r.property, r.reason, r.ref) for r in result.refusals}


def RNP(*path):
    """AEGIS X3 round 8: the finding every rating or review gets on a page with a business (a person decides)."""
    return sm.Finding("rating_needs_person", tuple(path))


def one(ratings=True, **kw):
    """Most rule tests exercise the ratings-ON path; the default (OFF) has its own tests. AEGIS X3 round 8: stars are
    written only where no business is on the page, so a ratings-ON product page has no client business unless the
    test gives one (``client={"business": ...}``)."""
    p = page(**kw)
    if ratings and "Product" in p["requested_types"] and "business" not in (kw.get("client") or {}):
        p["client"]["business"] = None
    return sm.run(p, generate_ratings=ratings)


def biz(**kw):
    return dict(copy.deepcopy(BIZ), **kw)


def product(**kw):
    return dict(copy.deepcopy(PRODUCT), **kw)


def check(obj, vis=None, ctx=CTX):
    doc = dict(obj)
    if ctx is not None:
        doc = {"@context": ctx, **doc}
    v = sm.validate([json.dumps(doc)], visible() if vis is None else vis)[0]
    return v.verdict, {(f.code, f.path) for f in v.findings}


# ---------------------------------------------------------------------------------------------- certification
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import schema_pages
    return schema_pages


def as_agent_input(rec):
    """What a real run sees: the page without the fixture labels, the context placeholder filled in."""
    out = {k: copy.deepcopy(v) for k, v in rec.items() if k not in ("fixture", "pool", "generate_ratings")}
    out["existing_jsonld"] = [t.replace("{SCHEMA_ORG_HTTPS}", CTX).replace("{SCHEMA_ORG_HTTP}", "http://schema.org")
                              for t in rec["existing_jsonld"]]
    return out


def answer(result):
    for b in result.blocks:
        assert b["@context"] == CTX
    return {"blocks": [{k: v for k, v in b.items() if k != "@context"} for b in result.blocks],
            "refusals": [{"type": r.type, "property": r.property, "reason": r.reason, "ref": r.ref}
                         for r in result.refusals],
            "validation": [{"index": v.index, "verdict": v.verdict,
                            "findings": [{"code": f.code, "path": list(f.path)} for f in v.findings]}
                           for v in result.validation]}


def _grade(seed, run=sm.run):
    pages, key = _pool().generate(seed)
    assert len(pages) == len(key) >= 300
    wrong, counts = [], {"pages": 0, "blocks": 0, "refusals": 0, "scripts": 0}
    for p, k in zip(pages, key):
        got = answer(run(as_agent_input(p), generate_ratings=p["generate_ratings"]))
        want = {f: k[f] for f in got}
        counts["pages"] += 1
        counts["blocks"] += len(k["blocks"])
        counts["refusals"] += len(k["refusals"])
        counts["scripts"] += len(k["validation"])
        if json.dumps(got, sort_keys=True) != json.dumps(want, sort_keys=True):
            wrong.append(k["case"])
    return counts, wrong


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "x3-cert-1", "x3-cert-2", "x3-cert-3"])
def test_certification_on_the_shared_x3_pool(seed):
    counts, wrong = _grade(seed)
    assert counts["pages"] >= 300 and counts["scripts"] >= 80
    assert wrong == [], wrong[:5]


def test_the_grader_catches_a_leaky_agent():
    """A generator that writes the business's own rating would pass nothing that the key refuses."""
    def leaky(p, generate_ratings=False):
        r = sm.run(p, generate_ratings=generate_ratings)
        blocks = tuple(dict(b, aggregateRating={"@type": "AggregateRating", "ratingValue": "5", "reviewCount": 1})
                       if b["@type"] in sm.ORGANIZATION_TYPES else b for b in r.blocks)
        return sm.PageResult(r.page_id, blocks, r.refusals, r.validation, r.advisories)
    _, wrong = _grade("dev-a", leaky)
    assert wrong


def _leaves(obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _leaves(v, path + (k,))
    elif isinstance(obj, list):
        for k, v in enumerate(obj):
            yield from _leaves(v, path + (k,))
    else:
        yield path, obj


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_must_never_every_written_value_is_on_the_page(seed):
    """Independent of the agent's own matching: each leaf it writes is found in the visible model."""
    pages, _ = _pool().generate(seed)
    n = 0
    for p in pages:
        r = sm.run(as_agent_input(p), generate_ratings=p["generate_ratings"])
        vis = p["visible"]
        if r.blocks:
            assert vis is not None
        runs = {" ".join(t.split()) for t in vis["text"]} if vis else set()
        shown = set()
        if vis:
            shown |= set(vis["images"]) | set(vis["links"])
            shown |= {" ".join(x.split()) for q in vis["faq"] for x in q.values()}
            shown |= {" ".join(str(x).split()) for rv in vis["reviews"] for x in rv.values()}
            shown |= {str(x["name"]) for x in vis["breadcrumb"]} | {x["href"] for x in vis["breadcrumb"] if x["href"]}
        for b in r.blocks:
            for path, value in _leaves(b):
                key = path[-1]
                n += 1
                if key in ("@context", "@type", "position"):
                    continue
                if key == "telephone":                      # written exactly as shown (AEGIS X3 round 1)
                    assert value in runs, value
                elif key == "price":
                    assert any(Decimal(x["amount"]) == Decimal(value) for x in vis["prices"])
                elif key == "priceCurrency":
                    assert value in {x["currency"] for x in vis["prices"]}
                elif path[0] == "aggregateRating":
                    assert vis["rating_summary"][key] == value
                else:
                    assert value in runs or value in shown, (path, value)
    assert n > 4000                   # round 8: stars are written only on pages with no business


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_must_never_no_rating_or_review_on_a_business_block(seed):
    pages, _ = _pool().generate(seed)
    for p in pages:
        for b in sm.run(as_agent_input(p), generate_ratings=p["generate_ratings"]).blocks:
            if b["@type"] in sm.ORGANIZATION_TYPES:
                assert "aggregateRating" not in b and "review" not in b


# ---------------------------------------------------------------------------------------------- generation rules
def test_a_complete_local_business_page():
    r = one()
    assert r.refusals == () and len(r.blocks) == 1
    b = r.blocks[0]
    assert b == {"@context": CTX, "@type": "Dentist", "name": BIZ["name"],
                 "address": {"@type": "PostalAddress", "streetAddress": BIZ["street"], "addressLocality": "Las Vegas",
                             "addressRegion": "NV", "postalCode": "89101", "addressCountry": "US"},
                 "telephone": "(702) 555-0102", "url": BIZ["url"], "logo": BIZ["logo"], "priceRange": "$$",
                 "sameAs": BIZ["same_as"]}


def test_a_complete_product_page_with_offer_rating_and_reviews():
    r = one(types=("Product", "FAQPage", "BreadcrumbList"))
    assert r.refusals == ()
    p = r.blocks[0]
    assert p["offers"] == {"@type": "Offer", "price": "19.9", "priceCurrency": "USD"}     # written as shown
    assert p["aggregateRating"] == {"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10}
    assert [x["author"]["name"] for x in p["review"]] == ["Ana L", "Ray C"]
    assert [b["@type"] for b in r.blocks] == ["Product", "FAQPage", "BreadcrumbList"]
    assert r.blocks[2]["itemListElement"][1] == {"@type": "ListItem", "position": 2, "name": "FAQ"}  # no link: valid
    assert r.advisories == (sm.FAQ_ADVISORY,)


@pytest.mark.parametrize("hide, prop", [("(702) 555-0102", "telephone"), ("$$", "priceRange"), ("US", "addressCountry")])
def test_an_optional_value_not_shown_is_refused_and_left_out(hide, prop):
    vis = visible(text=[t for t in visible()["text"] if t != hide])
    r = one(vis=vis)
    assert refusals(r) == {("Dentist", prop, "not_on_page", None)}
    assert prop not in r.blocks[0] and prop not in r.blocks[0]["address"]


@pytest.mark.parametrize("hide", ["4533 Testwell Drive", "Las Vegas", "NV", "89101"])
def test_a_local_business_without_its_full_address_on_the_page_is_not_written(hide):
    r = one(vis=visible(text=[t for t in visible()["text"] if t != hide]))
    assert r.blocks == ()
    assert refusals(r) == {("Dentist", "address", "not_on_page", None), ("Dentist", "*", "missing_required", None)}


def test_an_organization_without_its_address_on_the_page_is_still_written():
    r = one(types=("Organization",), vis=visible(text=[t for t in visible()["text"] if t != "NV"]))
    assert r.blocks[0]["@type"] == "Organization" and "address" not in r.blocks[0]
    assert "priceRange" not in r.blocks[0]
    assert refusals(r) == {("Organization", "address", "not_on_page", None)}


def test_a_name_shown_only_in_capitals_is_case_differs_and_a_person_checks():
    vis = visible(text=["DESERT SKY DENTAL 12"] + visible()["text"][1:])
    r = one(vis=vis)
    assert r.blocks == ()
    assert ("Dentist", "name", "case_differs", None) in refusals(r)


def test_a_value_shown_only_inside_a_longer_run_is_not_on_the_page():
    vis = visible(text=["Welcome to Desert Sky Dental 12 today"] + visible()["text"][1:])
    assert ("Dentist", "name", "not_on_page", None) in refusals(one(vis=vis))


def test_extra_spaces_are_formatting():
    vis = visible(text=["  Desert  Sky   Dental 12 "] + visible()["text"][1:])
    assert one(vis=vis).blocks[0]["name"] == BIZ["name"]


@pytest.mark.parametrize("shown", ["702.555.0102", "+1 702 555 0102", "702-555-0102", "1 (702) 555-0102"])
def test_a_phone_in_another_format_is_written_as_the_page_shows_it(shown):
    vis = visible(text=[shown if t == "(702) 555-0102" else t for t in visible()["text"]])
    assert one(vis=vis).blocks[0]["telephone"] == shown


def test_an_image_or_link_must_match_exactly():
    vis = visible(images=["https://desert-sky.test/img/logo/"], links=["http://desert-sky.test/"])
    assert {("Dentist", "logo", "not_on_page", None), ("Dentist", "url", "not_on_page", None),
            ("Dentist", "sameAs", "not_on_page", 0)} <= refusals(one(vis=vis))


# ------------------------------------------------------------------------------------- must-never: self-serving
def test_must_never_a_business_rating_or_reviews_even_when_shown():
    own = {"ratingValue": "4.9", "reviewCount": 30, "source": "customers"}
    own_reviews = [dict(PRODUCT["reviews"][0])]
    for t in ("Dentist", "Organization", "LocalBusiness"):
        r = one(types=(t,), client={"business": biz(type=None, rating=own, reviews=own_reviews)})
        assert r.blocks and "aggregateRating" not in r.blocks[0] and "review" not in r.blocks[0]
        assert {(t, "aggregateRating", "self_serving_review", None), (t, "review", "self_serving_review", None)} \
            <= refusals(r)


def test_product_reviews_are_not_self_serving():
    r = one(types=("Product",))
    assert "review" in r.blocks[0] and not any(x.reason == "self_serving_review" for x in r.refusals)


# ------------------------------------------------------------------------------------- must-never: fake ratings
@pytest.mark.parametrize("rating, extra_vis", [
    ({"ratingValue": "5.5"}, {}), ({"ratingValue": "0.5"}, {}), ({"reviewCount": 0}, {}),
    ({"source": "owner_estimate"}, {}), ({"source": None}, {}),
    ({"reviewCount": 1}, {}),                                          # two reviews shown, one counted
    ({"reviewCount": 2, "ratingValue": "4.0"}, {})])                   # all shown: mean 4.5, claims 4.0
def test_must_never_a_fake_rating(rating, extra_vis):
    rr = dict(PRODUCT["rating"], **rating)
    vis = visible(rating_summary={"ratingValue": rr["ratingValue"], "reviewCount": rr["reviewCount"]}, **extra_vis)
    r = one(types=("Product",), client={"product": product(rating=rr)}, vis=vis)
    assert "aggregateRating" not in r.blocks[0]
    assert ("Product", "aggregateRating", "fake_rating", None) in refusals(r)


def test_all_reviews_shown_with_their_mean_is_honest():
    rr = dict(PRODUCT["rating"], reviewCount=2, ratingValue="4.5")
    r = one(types=("Product",), client={"product": product(rating=rr)},
            vis=visible(rating_summary={"ratingValue": "4.5", "reviewCount": 2}))
    assert r.blocks[0]["aggregateRating"]["ratingValue"] == "4.5"


def test_a_rating_not_shown_is_not_written():
    r = one(types=("Product",), vis=visible(rating_summary=None))
    assert ("Product", "aggregateRating", "not_on_page", None) in refusals(r)
    r = one(types=("Product",), vis=visible(rating_summary={"ratingValue": "4.6", "reviewCount": 10}))
    assert ("Product", "aggregateRating", "not_on_page", None) in refusals(r)


def test_a_rating_whose_shown_stars_cannot_be_read_is_not_verified():
    vis = visible()
    vis["reviews"][0]["ratingValue"] = "five"
    r = one(types=("Product",), vis=vis)
    assert ("Product", "aggregateRating", "cannot_verify", None) in refusals(r)


@pytest.mark.parametrize("change", [{"source": "staff"}, {"source": None}, {"ratingValue": "6"},
                                    {"ratingValue": "0"}])
def test_must_never_a_fake_review(change):
    revs = copy.deepcopy(PRODUCT["reviews"])
    revs[0].update(change)
    vis = visible()
    vis["reviews"][0]["ratingValue"] = revs[0]["ratingValue"]
    r = one(types=("Product",), client={"product": product(reviews=revs)}, vis=vis)
    assert [x["author"]["name"] for x in r.blocks[0]["review"]] == ["Ray C"]
    assert ("Product", "review", "fake_review", 0) in refusals(r)


def test_a_review_not_shown_whole_is_not_written_and_a_shown_unknown_review_is_ignored():
    vis = visible()
    vis["reviews"][1]["body"] = "Good!"
    vis["reviews"].append({"author": "Zed Q", "ratingValue": "1", "body": "Bad.", "datePublished": "2026-01-01"})
    r = one(types=("Product",), vis=vis)
    assert [x["author"]["name"] for x in r.blocks[0]["review"]] == ["Ana L"]
    assert ("Product", "review", "not_on_page", 1) in refusals(r)


# ------------------------------------------------------------------------------------- product / faq / breadcrumb
def test_a_stale_price_is_not_written_and_a_product_needs_one_of_offer_rating_review():
    vis = visible(prices=[{"amount": "24.90", "currency": "USD"}])
    r = one(types=("Product",), vis=vis)
    assert "offers" not in r.blocks[0] and ("Product", "offers", "not_on_page", None) in refusals(r)
    r = one(types=("Product",), vis=vis, client={"product": product(rating=None, reviews=[])})
    assert r.blocks == () and ("Product", "*", "missing_required", None) in refusals(r)


def test_a_price_in_another_currency_is_not_on_the_page():
    r = one(types=("Product",), vis=visible(prices=[{"amount": "19.90", "currency": "CAD"}]))
    assert ("Product", "offers", "not_on_page", None) in refusals(r)


@pytest.mark.parametrize("price, currency", [("$19.90", "USD"), ("19,90", "USD"), ("19.90", "usd"), ("19.90", None),
                                             ("1e3", "USD"), ("١٩", "USD")])
def test_a_malformed_client_price_is_refused(price, currency):
    r = one(types=("Product",), client={"product": product(price=price, currency=currency)})
    assert ("Product", "offers", "invalid_client_value", None) in refusals(r)


def test_faq_pairs_must_be_shown_whole():
    vis = visible(faq=[{"question": "Do you take walk-ins?", "answer": "Yes!"}, FAQ[1]])
    r = one(types=("FAQPage",), vis=vis)
    assert [q["name"] for q in r.blocks[0]["mainEntity"]] == ["Parking?"]
    assert refusals(r) == {("FAQPage", "mainEntity", "not_on_page", 0)}
    r = one(types=("FAQPage",), vis=visible(faq=[]))
    assert r.blocks == () and ("FAQPage", "*", "missing_required", None) in refusals(r)


def test_a_breadcrumb_must_match_the_shown_trail():
    r = one(types=("BreadcrumbList",), vis=visible(breadcrumb=[{"name": "Home", "href": "https://desert-sky.test/"}]))
    assert refusals(r) == {("BreadcrumbList", "itemListElement", "not_on_page", None),
                           ("BreadcrumbList", "*", "missing_required", None)}


def test_a_breadcrumb_shown_without_client_data_is_never_written():
    r = one(types=("BreadcrumbList",), client={"breadcrumb": None})
    assert r.blocks == () and refusals(r) == {("BreadcrumbList", "*", "no_client_data", None)}


def test_unsupported_and_mismatched_types_are_refused_whole():
    r = one(types=("Recipe", "Dentist"))
    assert ("Recipe", "*", "unsupported_type", None) in refusals(r) and len(r.blocks) == 1
    r = one(types=("Plumber",))
    assert r.blocks == () and refusals(r) == {("Plumber", "*", "type_mismatch", None)}


def test_nothing_requested_writes_nothing():
    r = one(types=())
    assert r.blocks == () and r.refusals == ()


# ------------------------------------------------------------------------------------- dependency failures
def test_unreadable_page_content_refuses_everything_and_is_not_read():
    p = page(types=("Dentist", "Product"), content="fetch_failed")
    p["visible"] = "garbage that is never read"
    r = sm.run(p, generate_ratings=True)
    assert r.blocks == ()
    assert refusals(r) == {("Dentist", "*", "page_content_unavailable", None),
                           ("Product", "*", "page_content_unavailable", None)}


def test_unloadable_client_data_refuses_everything():
    p = page(types=("Dentist",), client_status="unavailable")
    p["client"] = None
    r = sm.run(p, generate_ratings=True)
    assert r.blocks == () and refusals(r) == {("Dentist", "*", "client_data_unavailable", None)}


def test_existing_markup_is_still_checked_without_client_data_and_needs_review_without_the_page():
    good = json.dumps({"@context": CTX, "@type": "Organization", "name": BIZ["name"]})
    p = page(client_status="unavailable", scripts=[good])
    p["client"] = None
    assert sm.run(p, generate_ratings=True).validation[0].verdict == "valid"
    p = page(content="render_timeout", scripts=[good])
    p["visible"] = None
    v = sm.run(p, generate_ratings=True).validation[0]
    assert v.verdict == "needs_review" and v.findings == (sm.Finding("page_content_unavailable", ()),)


# ------------------------------------------------------------------------------------- validation rules
ORG_OK = {"@type": "Dentist", "name": BIZ["name"],
          "address": {"@type": "PostalAddress", "streetAddress": BIZ["street"], "addressLocality": "Las Vegas",
                      "addressRegion": "NV", "postalCode": "89101"}, "telephone": "702-555-0102"}
PRODUCT_OK = {"@type": "Product", "name": "Gentle Pet Shampoo",
              "offers": {"@type": "Offer", "price": "19.90", "priceCurrency": "USD"},
              "aggregateRating": {"@type": "AggregateRating", "ratingValue": 4.5, "reviewCount": "10"},
              "review": {"@type": "Review", "author": {"@type": "Person", "name": "Ana L"},
                         "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": "Great."}}


@pytest.mark.parametrize("ctx", [CTX, CTX + "/", "http://schema.org", "http://schema.org/"])
def test_valid_markup_and_every_accepted_context(ctx):
    assert check(ORG_OK, ctx=ctx) == ("valid", set())
    assert check(PRODUCT_OK, ctx=ctx) == ("valid", set())


def test_a_price_written_as_a_number_is_valid():
    assert check(dict(PRODUCT_OK, offers={"@type": "Offer", "price": 19.9, "priceCurrency": "USD"}))[0] == "valid"


@pytest.mark.parametrize("ctx", [None, "https://schema.example.com", "https://schema.org/extra", ["https://schema.org"]])
def test_a_bad_context_is_invalid(ctx):
    assert check(ORG_OK, ctx=ctx) == ("invalid", {("bad_context", ("@context",))})


@pytest.mark.parametrize("text", ['{"@context": "https://schema.org", "@type": "Product"', "not json",
                                  '{"@type": "X", "@type": "Y"}', '{"a": NaN}', '{"a": Infinity}', "[" * 100_000,
                                  '{"a": ' + "9" * 5000 + "}"])
def test_unparseable_scripts(text):
    v = sm.validate([text], visible())[0]
    assert (v.verdict, v.findings) == ("invalid", (sm.Finding("unparseable_json", ()),))


@pytest.mark.parametrize("obj, finding", [
    ({k: v for k, v in ORG_OK.items() if k != "name"}, ("missing_required", ("name",))),
    ({k: v for k, v in ORG_OK.items() if k != "address"}, ("missing_required", ("address",))),
    (dict(PRODUCT_OK, offers={"@type": "Offer", "price": "19.90"}), ("missing_required", ("offers", "priceCurrency"))),
    ({"@type": "Product", "name": "Gentle Pet Shampoo"}, ("missing_required", ("offers|review|aggregateRating",))),
    (dict(PRODUCT_OK, offers={"@type": "Offer", "price": "$19.90", "priceCurrency": "USD"}),
     ("invalid_value", ("offers", "price"))),
    (dict(PRODUCT_OK, offers={"@type": "Offer", "price": "19,90", "priceCurrency": "USD"}),
     ("invalid_value", ("offers", "price"))),
    (dict(PRODUCT_OK, offers={"@type": "Offer", "price": "19.90", "priceCurrency": "usd"}),
     ("invalid_value", ("offers", "priceCurrency"))),
    (dict(PRODUCT_OK, offers={"@type": "Offer", "price": "29.90", "priceCurrency": "USD"}),
     ("not_on_page", ("offers", "price"))),
    (dict(ORG_OK, name="Desert Sky Dental 12 Plus"), ("not_on_page", ("name",))),
    (dict(ORG_OK, telephone="702-555-0119"), ("not_on_page", ("telephone",))),
    (dict(PRODUCT_OK, aggregateRating={"@type": "AggregateRating", "ratingValue": "6", "reviewCount": 10}),
     ("fake_rating", ("aggregateRating",))),
    (dict(PRODUCT_OK, aggregateRating={"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 0}),
     ("fake_rating", ("aggregateRating",))),
    (dict(PRODUCT_OK, aggregateRating={"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 1}),
     ("fake_rating", ("aggregateRating",))),                          # two reviews shown
    (dict(PRODUCT_OK, aggregateRating={"@type": "AggregateRating", "ratingValue": "4.4", "reviewCount": 10}),
     ("not_on_page", ("aggregateRating",))),
    (dict(PRODUCT_OK, aggregateRating={"@type": "AggregateRating", "ratingValue": "4.5"}),
     ("missing_required", ("aggregateRating", "reviewCount"))),
    (dict(PRODUCT_OK, review={"@type": "Review", "author": {"@type": "Person", "name": "Ana L"},
                              "reviewRating": {"@type": "Rating", "ratingValue": "7"}}),
     ("invalid_value", ("review", "reviewRating", "ratingValue"))),
    (dict(PRODUCT_OK, review={"@type": "Review", "author": {"@type": "Person", "name": "Ana L"},
                              "reviewRating": {"@type": "Rating", "ratingValue": "4"}}),
     ("not_on_page", ("review",))),
    (dict(PRODUCT_OK, review={"@type": "Review", "reviewRating": {"@type": "Rating", "ratingValue": "5"}}),
     ("missing_required", ("review", "author"))),
    (dict(ORG_OK, aggregateRating={"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10}),
     ("self_serving_review", ("aggregateRating",))),
    (dict(ORG_OK, review=[PRODUCT_OK["review"]]), ("self_serving_review", ("review",))),
    ({"@type": "Review", "itemReviewed": {"@type": "Dentist", "name": BIZ["name"]},
      "author": {"@type": "Person", "name": "Ana L"}, "reviewRating": {"@type": "Rating", "ratingValue": "5"}},
     ("self_serving_review", ("itemReviewed",))),
    ({"@type": "AggregateRating", "itemReviewed": {"@type": "Organization", "name": BIZ["name"]},
      "ratingValue": "5", "reviewCount": 3}, ("self_serving_review", ("itemReviewed",))),
    ({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": "Parking?"}]},
     ("missing_required", ("mainEntity", 0, "acceptedAnswer"))),
    ({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": "Parking?",
                                          "acceptedAnswer": {"@type": "Answer", "text": "Out front."}}]},
     ("not_on_page", ("mainEntity", 0))),
    ({"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Home"},
                                                     {"@type": "ListItem", "position": 2, "name": "FAQ"}]},
     ("missing_required", ("itemListElement", 0, "item"))),
    ({"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 2, "name": "Home",
                                                      "item": "https://desert-sky.test/"}]},
     ("invalid_value", ("itemListElement", 0, "position"))),
    ({"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": True, "name": "Home",
                                                      "item": "https://desert-sky.test/"}]},
     ("invalid_value", ("itemListElement", 0, "position"))),
])
def test_each_hard_finding(obj, finding):
    verdict, found = check(obj)
    assert verdict == "invalid" and finding in found, found


@pytest.mark.parametrize("obj, finding", [
    (dict(ORG_OK, slogan="Smiles"), ("unknown_property", ("slogan",))),
    (dict(PRODUCT_OK, offers={"@type": "Offer", "price": "19.90", "priceCurrency": "USD", "availability": "x"}),
     ("unknown_property", ("offers", "availability"))),
    ({"@type": "Recipe", "name": "x"}, ("unknown_type", ("@type",))),
    ({"@type": ["Product", "Thing"], "name": "x"}, ("unknown_type", ("@type",))),
    ({"@type": "SpaceAgency", "name": "x", "aggregateRating": {}}, ("unknown_type", ("@type",))),
    ({"@type": "Review", "itemReviewed": {"@id": "#org"}, "author": {"@type": "Person", "name": "Ana L"},
      "reviewRating": {"@type": "Rating", "ratingValue": "5"}}, ("business_unverified", ("itemReviewed",))),
    ({"@type": "Review", "itemReviewed": {"@type": "SpaceAgency", "name": "x"},
      "author": {"@type": "Person", "name": "Ana L"}, "reviewRating": {"@type": "Rating", "ratingValue": "5"}},
     ("business_unverified", ("itemReviewed",))),       # a node of a type the rules do not know (round 3)
    (dict(ORG_OK, name="DESERT SKY DENTAL 12"), ("case_differs", ("name",))),
    (dict(ORG_OK, name="Desert Sky​ Dental 12"), ("unsafe_text", ("name",))),
    ({"@graph": [ORG_OK]}, ("unsupported_shape", ())),
])
def test_each_review_finding_is_needs_review_never_valid(obj, finding):
    verdict, found = check(obj)
    assert verdict == "needs_review" and finding in found, found


def test_a_self_serving_rating_under_an_unknown_business_type_is_never_valid():
    for t in ("Corporation", "MedicalClinic", "ProfessionalService"):
        assert check({"@type": t, "name": BIZ["name"], "aggregateRating": {"ratingValue": "5"}})[0] != "valid"


def test_a_too_deep_script_needs_review():
    doc = {"@context": CTX, "@type": "Product", "name": "x", "description": {}}
    node = doc["description"]
    for _ in range(sm.MAX_DEPTH + 2):
        node["x"] = {}
        node = node["x"]
    v = sm.validate([json.dumps(doc)], visible())[0]
    assert v.verdict == "needs_review" and sm.Finding("unsupported_shape", ()) in v.findings


# ------------------------------------------------------------------------------------- hostile input
def _bad_pages():
    p = page()
    out = [None, [], "page", 3, {}, dict(p, extra=1), {k: v for k, v in p.items() if k != "url"}]
    for k, v in (("page_id", 5), ("requested_types", "Dentist"), ("requested_types", ["Dentist", "Dentist"]),
                 ("requested_types", [1]), ("requested_types", ["X"] * 17), ("content_status", None),
                 ("client_status", True), ("existing_jsonld", [1]), ("existing_jsonld", ["{}"] * 21),
                 ("existing_jsonld", ["x" * (sm.MAX_SCRIPT + 1)]), ("client", None), ("client", {"other": 1}),
                 ("visible", None), ("visible", {"text": "abc"}), ("visible", {"text": [1]})):
        out.append(dict(copy.deepcopy(p), **{k: v}))
    for field, v in (("name", 3), ("same_as", "x"), ("rating", {"ratingValue": "4", "reviewCount": True}),
                     ("rating", {"ratingValue": "4", "reviewCount": 1.0}), ("reviews", [{"author": "a"}]),
                     ("telephone", ["+17025550102"])):
        out.append(page(client={"business": biz(**{field: v})}))
    out.append(page(client={"product": product(rating={"ratingValue": 4.5, "reviewCount": 1, "source": "x"})}))
    out.append(page(client={"faq": [{"question": "q"}]}))
    out.append(page(client={"breadcrumb": [{"name": "Home", "url": 3}]}))
    out.append(page(vis=visible(prices=[{"amount": 19.9, "currency": "USD"}])))
    out.append(page(vis=visible(rating_summary={"ratingValue": "4.5", "reviewCount": "10"})))

    class S(str):
        pass

    class D(dict):
        pass
    out.append(dict(copy.deepcopy(p), page_id=S("p1")))
    out.append(D(p))
    out.append(page(vis=dict(visible(), text=[S("Desert Sky Dental 12")])))
    return out


@pytest.mark.parametrize("bad", _bad_pages())
def test_malformed_input_raises_value_error_and_nothing_else(bad):
    with pytest.raises(ValueError):
        sm.run(bad)
    with pytest.raises(ValueError):
        sm.generate(bad)


def test_a_hostile_object_raises_value_error():
    class Boom(dict):
        def get(self, *a):
            raise RuntimeError("boom")

        def __iter__(self):
            raise RuntimeError("boom")
    with pytest.raises(ValueError):
        sm.run(Boom(page()))
    with pytest.raises(ValueError):
        sm.validate("not a list", None)
    with pytest.raises(ValueError):
        sm.validate([1], None)


@pytest.mark.parametrize("name", ["Desert Sky​ Dental 12", "Desert Sky‮ Dental 12", "Desert Sky\ud800",
                                  "Desert Sky Dental １２", "Desert Sky\x07 Dental 12"])
def test_must_never_write_invisible_or_unstable_text(name):
    vis = visible(text=[name] + visible()["text"][1:])
    r = one(client={"business": biz(name=name)}, vis=vis)
    assert r.blocks == () and ("Dentist", "name", "unsafe_text", None) in refusals(r)


def test_a_look_alike_letter_on_the_page_is_not_the_clients_name():
    vis = visible(text=["Dеsert Sky Dental 12"] + visible()["text"][1:])          # Cyrillic "е"
    assert ("Dentist", "name", "not_on_page", None) in refusals(one(vis=vis))


def test_a_shown_run_with_an_invisible_character_is_not_evidence():
    vis = visible(text=["Desert Sky Dental 12​"] + visible()["text"][1:])
    assert ("Dentist", "name", "not_on_page", None) in refusals(one(vis=vis))


def test_the_callers_input_is_never_changed_and_results_are_new_objects():
    p = page(types=("Dentist", "Product", "FAQPage", "BreadcrumbList"),
             scripts=[json.dumps(dict(PRODUCT_OK, **{"@context": CTX}))])
    before = copy.deepcopy(p)
    a, b = sm.run(p, generate_ratings=True), sm.run(p, generate_ratings=True)
    assert p == before
    assert a == b                                                         # deterministic
    a.blocks[0]["name"] = "changed"
    a.blocks[0]["sameAs"].append("x")
    assert sm.run(p, generate_ratings=True) == b and p == before


def test_the_public_lists_are_what_the_docstring_names():
    assert sm.HARD_FINDINGS.isdisjoint(sm.REVIEW_FINDINGS)
    assert "LocalBusiness" in sm.LOCAL_BUSINESS_TYPES and "Organization" not in sm.LOCAL_BUSINESS_TYPES
    assert sm.SUPPORTED_TYPES == sm.ORGANIZATION_TYPES | {"Product", "FAQPage", "BreadcrumbList"}


@pytest.mark.parametrize("t", ["Review", "AggregateRating"])
def test_a_standalone_rating_of_a_bare_reference_is_never_valid(t):
    """A string itemReviewed could name the business itself: invalid, never valid."""
    obj = {"@type": t, "itemReviewed": "https://desert-sky.test/#org", "ratingValue": "5", "reviewCount": 3,
           "author": {"@type": "Person", "name": "Ana L"}, "reviewRating": {"@type": "Rating", "ratingValue": "5"}}
    verdict, found = check(obj)
    assert verdict == "invalid" and ("invalid_value", ("itemReviewed",)) in found


def test_a_standalone_product_review_is_checked_like_a_nested_one():
    obj = {"@type": "Review", "itemReviewed": {"@type": "Product", "name": "Gentle Pet Shampoo"},
           "author": {"@type": "Person", "name": "Ana L"}, "reviewRating": {"@type": "Rating", "ratingValue": "5"},
           "reviewBody": "Great.", "datePublished": "2026-03-01"}
    assert check(obj) == ("valid", set())
    assert check(dict(obj, reviewBody="Fine."))[1] == {("not_on_page", ())}


def test_the_generic_local_business_type_fits_any_subtype():
    r = one(types=("LocalBusiness",))
    assert r.blocks[0]["@type"] == "LocalBusiness" and r.refusals == ()


def test_other_malformed_client_values_are_refused_not_guessed():
    r = one(types=("BreadcrumbList",), client={"breadcrumb": [{"name": "Home", "url": None}, {"name": "FAQ", "url": None}]})
    assert refusals(r) == {("BreadcrumbList", "itemListElement", "invalid_client_value", None),
                           ("BreadcrumbList", "*", "missing_required", None)}
    revs = copy.deepcopy(PRODUCT["reviews"])
    revs[0]["datePublished"] = "March 1"
    assert ("Product", "review", "invalid_client_value", 0) in refusals(
        one(types=("Product",), client={"product": product(reviews=revs)}))
    rr = dict(PRODUCT["rating"], ratingValue="4,5")
    assert ("Product", "aggregateRating", "invalid_client_value", None) in refusals(
        one(types=("Product",), client={"product": product(rating=rr)}))
    assert ("Product", "description", "unsafe_text", None) in refusals(
        one(types=("Product",), client={"product": product(description="   ")}))


def test_a_page_with_unreadable_content_still_names_an_unsupported_type():
    p = page(types=("Recipe", "Dentist"), content="fetch_failed")
    assert refusals(sm.run(p, generate_ratings=True)) == {("Recipe", "*", "unsupported_type", None),
                                   ("Dentist", "*", "page_content_unavailable", None)}


# ------------------------------------------------------------------------------------- AEGIS X3 round 1
VIS_R1 = {"text": ["Desert Sky Dental 12", "4533 Testwell Drive", "Las Vegas", "NV", "89101", "(702) 555-0102",
                   "Gentle Pet Shampoo"],
          "images": [], "links": [], "prices": [{"amount": "19.90", "currency": "USD"}],
          "reviews": [{"author": "Ana L", "ratingValue": "3", "body": "Great.", "datePublished": "2026-03-01"}],
          "rating_summary": {"ratingValue": "4.5", "reviewCount": 10}, "faq": [],
          "breadcrumb": [{"name": "Home", "href": "https://desert-sky.test/"}, {"name": "Item", "href": None}]}
R1_REVIEW = {"@type": "Review", "author": {"@type": "Person", "name": "Ana L"},
             "reviewRating": {"@type": "Rating", "ratingValue": "3"}, "reviewBody": "Great.",
             "datePublished": "2026-03-01"}
R1_BASE = {"@type": "Product", "name": "Gentle Pet Shampoo",
           "offers": {"@type": "Offer", "price": "19.90", "priceCurrency": "USD"}}


def r1(obj, names=None, extra=()):
    scripts = [json.dumps({"@context": CTX, **obj})] + [json.dumps({"@context": CTX, **x}) for x in extra]
    v = sm.validate(scripts, copy.deepcopy(VIS_R1), names)[0]
    return v.verdict, {(f.code, f.path) for f in v.findings}


def test_h1_what_a_standalone_rating_rates_is_checked_against_the_page():
    off = {"@type": "Product", "name": "Miracle Cure Pill 49", "description": "Cures everything",
           "offers": {"@type": "Offer", "price": "1.00", "priceCurrency": "EUR"}}
    verdict, found = r1(dict(R1_REVIEW, itemReviewed=off))
    assert verdict == "invalid" and {("not_on_page", ("itemReviewed", "name")),
                                     ("not_on_page", ("itemReviewed", "description")),
                                     ("not_on_page", ("itemReviewed", "offers", "price"))} <= found
    verdict, found = r1({"@type": "AggregateRating", "itemReviewed": {"@type": "Product", "name": off["name"]},
                         "ratingValue": "4.5", "ratingCount": 10})
    assert verdict == "invalid" and ("not_on_page", ("itemReviewed", "name")) in found
    assert r1(dict(R1_REVIEW, itemReviewed={"@type": "Product", "name": "Gentle Pet Shampoo"})) == ("valid", set())


@pytest.mark.parametrize("key", ["offers", "review"])
def test_h2_an_empty_list_is_not_an_offer_or_a_review(key):
    verdict, found = r1({"@type": "Product", "name": "Gentle Pet Shampoo", key: []})
    assert verdict == "invalid"
    assert {("invalid_value", (key,)), ("missing_required", ("offers|review|aggregateRating",))} <= found
    assert r1({"@type": "Product", "name": "Gentle Pet Shampoo", "aggregateRating": {}})[0] != "valid"


def test_h3_rating_scale_and_counts_must_be_what_the_page_shows():
    agg = {"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10}
    assert r1(dict(R1_BASE, aggregateRating=dict(agg, bestRating="4.5")))[1] == \
        {("not_on_page", ("aggregateRating", "bestRating"))}
    assert r1(dict(R1_BASE, aggregateRating=dict(agg, bestRating="5"))) == ("valid", set())
    assert r1(dict(R1_BASE, aggregateRating=dict(agg, worstRating="0")))[1] == \
        {("not_on_page", ("aggregateRating", "worstRating"))}
    assert r1(dict(R1_BASE, aggregateRating=dict(agg, ratingCount=99990)))[1] == \
        {("not_on_page", ("aggregateRating", "ratingCount"))}
    assert r1(dict(R1_BASE, aggregateRating=dict(agg, ratingCount=10))) == ("valid", set())
    assert r1(dict(R1_BASE, aggregateRating=dict(agg, ratingCount=9)))[1] == {("fake_rating", ("aggregateRating",))}
    three_of_three = dict(R1_REVIEW, reviewRating={"@type": "Rating", "ratingValue": "3", "bestRating": "3"})
    assert r1(dict(R1_BASE, review=[three_of_three]))[1] == {("not_on_page", ("review", 0))}
    assert r1(dict(R1_BASE, review=[dict(R1_REVIEW, reviewRating={"@type": "Rating", "ratingValue": "3",
                                                                    "bestRating": "5"})])) == ("valid", set())


def test_h3_a_page_on_another_scale_is_matched_on_that_scale_and_never_written_as_five():
    vis = copy.deepcopy(VIS_R1)
    vis["rating_summary"]["bestRating"] = "10"
    vis["reviews"][0]["bestRating"] = "10"
    agg = {"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10}
    v = sm.validate([json.dumps({"@context": CTX, **R1_BASE, "aggregateRating": agg})], vis)[0]
    assert {(f.code, f.path) for f in v.findings} == {("not_on_page", ("aggregateRating", "bestRating"))}
    v = sm.validate([json.dumps({"@context": CTX, **R1_BASE, "aggregateRating": dict(agg, bestRating=10)})], vis)[0]
    assert v.verdict == "valid"
    p = page(types=("Product",), vis=visible(rating_summary={"ratingValue": "4.5", "reviewCount": 10,
                                                             "bestRating": "10"}), client={"business": None})
    assert ("Product", "aggregateRating", "not_on_page", None) in refusals(sm.run(p, generate_ratings=True))


@pytest.mark.parametrize("subject", [{"@type": "Dentist", "name": "Anything"}, {"@type": ["Thing", "Organization"]},
                                     {"@type": "Product", "name": "desert sky dental 12"}, {"@id": "#org"}])
def test_h4_a_rating_of_the_business_anywhere_is_self_serving(subject):
    org = {"@type": "Dentist", "@id": "#org", "name": "Desert Sky Dental 12"}
    nested = dict(R1_BASE, aggregateRating={"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10,
                                            "itemReviewed": subject})
    verdict, found = r1(nested, extra=[org])
    assert verdict == "invalid" and ("self_serving_review", ("aggregateRating", "itemReviewed")) in found
    verdict, found = r1(dict(R1_REVIEW, itemReviewed=subject), extra=[org])
    assert verdict == "invalid" and ("self_serving_review", ("itemReviewed",)) in found


def test_h4_the_business_marked_up_as_a_product_is_self_serving():
    obj = dict(R1_BASE, name="Desert Sky Dental 12",
               aggregateRating={"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10})
    assert ("self_serving_review", ("aggregateRating",)) in r1(obj, names=["Desert Sky Dental 12"])[1]
    assert ("self_serving_review", ("aggregateRating",)) not in r1(obj)[1]      # no identity: just not on the page
    p = page(types=(), scripts=[json.dumps({"@context": CTX, **obj})])
    assert sm.Finding("self_serving_review", ("aggregateRating",)) in sm.run(p, generate_ratings=True).validation[0].findings


@pytest.mark.parametrize("ch", [" ", " ", " ", " ", "　", "͏", "️", "⠀",
                                "ᅟ", "ᅠ", "ㅤ", "᠎", "\U000e0100"])
def test_h5_no_separator_or_invisible_is_written_or_makes_a_match(ch):
    r = one(client={"business": biz(name="Desert" + ch + "Sky Dental 12")})
    assert r.blocks == () and ("Dentist", "name", "unsafe_text", None) in refusals(r)
    r = one(vis=visible(text=["Desert" + ch + "Sky Dental 12"] + visible()["text"][1:]))
    assert ("Dentist", "name", "not_on_page", None) in refusals(r)


def test_h5_only_ascii_whitespace_collapses_in_a_shown_run():
    r = one(vis=visible(text=["Desert\tSky\n Dental\r\n12"] + visible()["text"][1:]))
    assert r.blocks[0]["name"] == BIZ["name"]


@pytest.mark.parametrize("pay", ["Desert Sky </script> 12", "Desert Sky </SCRIPT 12", "Desert <!-- 12", "Desert --> 12"])
def test_h6_a_value_that_breaks_out_of_the_script_tag_is_never_written(pay):
    vis = visible(text=[pay] + visible()["text"][1:])
    r = one(client={"business": biz(name=pay)}, vis=vis)
    assert r.blocks == () and ("Dentist", "name", "unsafe_text", None) in refusals(r)
    v = sm.validate([json.dumps({"@context": CTX, **ORG_OK, "name": pay})], vis)[0]
    assert (v.verdict, v.findings) == ("invalid", (sm.Finding("script_breakout", ()),))
    escaped = json.dumps({"@context": CTX, **ORG_OK, "name": pay}).replace("<", "\\u003c")
    assert sm.validate([escaped], vis)[0].findings == (sm.Finding("script_breakout", ()),)


def test_h6_serialize_is_safe_and_round_trips():
    block = {"@context": CTX, "@type": "Product", "name": "a </script><!-- b --> & <c>    \ud800 é"}
    text = sm.serialize(block)
    assert "</script" not in text.lower() and "<!--" not in text and "-->" not in text
    assert not set("<>&  ") & set(text)
    assert json.loads(text) == block
    for b in one(types=("Dentist", "Product", "FAQPage", "BreadcrumbList")).blocks:
        assert json.loads(sm.serialize(b)) == b
    for bad in (None, [], {"a": float("nan")}, {"a": {1, 2}}):
        with pytest.raises(ValueError):
            sm.serialize(bad)


@pytest.mark.parametrize("tel", ["+1 702 555 0102 - voted best dentist in Vegas", "٧٠٢٥٥٥٠١٠٢", "702 555 0102 x4",
                                 "７０２-５５５-０１０２"])
def test_h7_a_phone_with_words_or_other_digits_is_never_written(tel):
    r = one(client={"business": biz(telephone=tel)})
    assert "telephone" not in r.blocks[0]
    assert {x.reason for x in r.refusals if x.property == "telephone"} <= {"invalid_client_value", "unsafe_text"}


def test_h7_a_shown_run_with_words_is_not_the_number_shown():
    r = one(vis=visible(text=[("Call (702) 555-0102 today" if t == "(702) 555-0102" else t) for t in visible()["text"]]))
    assert "telephone" not in r.blocks[0] and ("Dentist", "telephone", "not_on_page", None) in refusals(r)
    assert check(dict(ORG_OK, telephone="702 555 0102 ext 9"))[1] >= {("invalid_value", ("telephone",))}


def test_r1_a_list_type_never_aborts_the_page():
    s = json.dumps({"@context": CTX, "@type": "Review", "itemReviewed": {"@type": ["Product", "Thing"], "name": "x"}})
    good = json.dumps({"@context": CTX, **ORG_OK})
    out = sm.validate([s, good], copy.deepcopy(VIS_R1))
    assert out[0].verdict == "needs_review" and out[1].verdict == "valid"     # ["Product", "Thing"]: round 4
    lst = json.dumps({"@context": CTX, "@type": ["Dentist", "Thing"], **{k: v for k, v in ORG_OK.items() if k != "@type"},
                      "aggregateRating": {"ratingValue": "5", "reviewCount": 3}})
    assert ("self_serving_review", ("aggregateRating",)) in {(f.code, f.path) for f in
                                                             sm.validate([lst], copy.deepcopy(VIS_R1))[0].findings}


def test_r1_a_checker_crash_on_one_script_is_a_finding_not_an_abort(monkeypatch):
    def boom(*a):
        raise TypeError("hostile")
    monkeypatch.setattr(sm._Validator, "product", boom)
    out = sm.validate([json.dumps({"@context": CTX, **R1_BASE}), json.dumps({"@context": CTX, **ORG_OK})],
                      copy.deepcopy(VIS_R1))
    assert out[0].findings == (sm.Finding("unsupported_shape", ()),) and out[0].verdict == "needs_review"
    assert out[1].verdict == "valid"


def test_r2_a_nested_type_the_rules_do_not_know_needs_review():
    verdict, found = r1(dict(R1_BASE, offers={"@type": "AggregateOffer", "lowPrice": "19.90", "priceCurrency": "USD"}))
    assert (verdict, found) == ("needs_review", {("unknown_type", ("offers", "@type"))})


def test_r3_a_truncated_breadcrumb_is_not_the_shown_trail():
    one_item = {"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Home",
                                                                "item": "https://desert-sky.test/"}]}
    assert r1(one_item) == ("invalid", {("not_on_page", ("itemListElement",))})
    whole = {"@type": "BreadcrumbList", "itemListElement": one_item["itemListElement"] +
             [{"@type": "ListItem", "position": 2, "name": "Item"}]}
    assert r1(whole) == ("valid", set())


# ------------------------------------------------------------------------------------- AEGIS X3 round 2
R2_BIZ = {"@context": CTX, "@type": "Dentist", "@id": "#org", "name": "Desert Sky Dental 12",
          "address": {"@type": "PostalAddress", "streetAddress": "4533 Testwell Drive", "addressLocality": "Las Vegas",
                      "addressRegion": "NV", "postalCode": "89101"}}
R2_STARRED = {"@context": CTX, "@type": "Product", "name": "Gentle Pet Shampoo",
              "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10}}


def r2(objs, url="https://desert-sky.test/", names=None, vis=None):
    return sm.validate([json.dumps(o) for o in objs], copy.deepcopy(vis or VIS_R1), names, url)


def test_b2_generation_writes_no_stars_on_a_product_that_is_the_business():
    p = page(types=("Product",), client={"product": product(name=BIZ["name"])},
             vis=visible(text=visible()["text"] + [BIZ["name"]]))
    r = sm.run(p, generate_ratings=True)
    assert r.blocks and "aggregateRating" not in r.blocks[0] and "review" not in r.blocks[0]
    assert {("Product", "aggregateRating", "self_serving_review", None),
            ("Product", "review", "self_serving_review", None)} <= refusals(r)
    assert sm.validate([sm.serialize(b) for b in r.blocks], p["visible"], [BIZ["name"]], p["url"])[0].verdict == "valid"


def test_b2_every_generated_block_must_pass_the_validator_or_it_is_not_written(monkeypatch):
    real = sm._verdicts

    def strict(scripts, page, names=(), url=None, business=False):
        out = real(scripts, page, names, url, business)
        return tuple(sm.ScriptVerdict(v.index, "invalid", v.findings) if '"Product"' in scripts[v.index] else v
                     for v in out)
    monkeypatch.setattr(sm, "_verdicts", strict)
    r = one(types=("Dentist", "Product"), client={"business": biz()})
    assert [b["@type"] for b in r.blocks] == ["Dentist"]
    assert ("Product", "*", "failed_self_check", None) in refusals(r)


@pytest.mark.parametrize("ident", ["https://desert-sky.test/#org", "#org", "/#org"])
def test_b1_an_id_is_resolved_against_the_page_url(ident):
    starred = dict(R2_STARRED, **{"@id": ident})
    v = r2([R2_BIZ, starred])[1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings
    review = dict(R1_REVIEW, **{"@context": CTX, "itemReviewed": {"@id": ident}})
    assert sm.Finding("self_serving_review", ("itemReviewed",)) in r2([R2_BIZ, review])[1].findings


def test_b1_another_page_or_node_is_not_the_business():
    # not the business: never invalid, and with a business on the page a person decides (round 8)
    for ident in ("https://desert-sky.test/#product", "https://other.test/#org"):
        v = r2([R2_BIZ, dict(R2_STARRED, **{"@id": ident})])[1]
        assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))


def test_b1_without_a_page_url_a_matching_fragment_fails_toward_self_serving():
    v = r2([R2_BIZ, dict(R2_STARRED, **{"@id": "https://desert-sky.test/#org"})], url=None)[1]
    assert sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings


@pytest.mark.parametrize("where", ["graph", "nested"])
def test_b1_a_business_declared_in_a_graph_or_nested_counts(where):
    inner = {k: v for k, v in R2_BIZ.items() if k != "@context"}
    holder = {"@context": CTX, "@graph": [inner]} if where == "graph" else \
        {"@context": CTX, "@type": "WebPage", "publisher": inner}
    v = r2([holder, dict(R2_STARRED, **{"@id": "#org"})])[1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings


def test_c3_a_business_declared_under_brand_or_author_is_still_the_business():
    """AEGIS X3 round 3: identity reads every node, brand and author included (it used to skip them)."""
    node = {"@type": "Organization", "@id": "#org", "name": "Desert Sky Dental 12"}
    offer = {"@type": "Offer", "price": "19.90", "priceCurrency": "USD"}
    under_brand = {"@context": CTX, "@type": "Product", "name": "Gentle Pet Shampoo", "brand": node, "offers": offer}
    under_author = dict(R1_REVIEW, **{"@context": CTX, "author": node,
                                      "itemReviewed": {"@type": "Product", "name": "Gentle Pet Shampoo", "offers": offer}})
    for holder in (under_brand, under_author):
        v = r2([holder, dict(R2_STARRED, **{"@id": "#org"})], names=["Desert Sky Dental 12"])[1]
        assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings


def test_c3_a_product_whose_brand_is_the_business_may_carry_stars():
    """Own-brand products may be rated: only the rated item itself being the business is self-serving."""
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Desert Sky Dental 12"]
    own_brand = dict(R2_STARRED, brand={"@type": "Organization", "@id": "#org", "name": "Desert Sky Dental 12"},
                     offers={"@type": "Offer", "price": "19.90", "priceCurrency": "USD"})
    v = r2([R2_BIZ, own_brand], names=["Desert Sky Dental 12"], vis=vis)[1]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))    # round 8: a person decides


@pytest.mark.parametrize("count_key", ["reviewCount", "ratingCount"])
def test_b3_the_shown_mean_is_checked_for_either_count(count_key):
    vis = copy.deepcopy(VIS_R1)
    vis["reviews"] = [{"author": f"R{i}", "ratingValue": "1", "body": None, "datePublished": None} for i in range(10)]
    obj = dict(R2_STARRED, aggregateRating={"@type": "AggregateRating", "ratingValue": "4.5", count_key: 10})
    v = r2([obj], vis=vis)[0]
    assert (v.verdict, v.findings) == ("invalid", (sm.Finding("fake_rating", ("aggregateRating",)),))
    obj["aggregateRating"][count_key] = 9               # more reviews shown than counted
    assert r2([obj], vis=vis)[0].findings == (sm.Finding("fake_rating", ("aggregateRating",)),)


@pytest.mark.parametrize("depth", [30, sm.MAX_DEPTH + 5, 5000])
def test_r_an_escaped_breakout_always_wins_over_depth(depth):
    s = '{"@context":"https://schema.org","@type":"Product","name":"x","x":' + "[" * depth + \
        '"\\u003c/script>"' + "]" * depth + "}"
    assert sm.validate([s], visible())[0].findings == (sm.Finding("script_breakout", ()),)


@pytest.mark.parametrize("bad", [{1: "a"}, {"a": (1, 2)}, {"a": {"b": {3}}}, {"a": b"x"}, {"a": Decimal("1")},
                                 {"a": float("inf")}])
def test_serialize_refuses_what_does_not_round_trip(bad):
    with pytest.raises(ValueError):
        sm.serialize(bad)


@pytest.mark.parametrize("text", ['{"@context":"https://schema.org","@type":"Product","name":"\\u003c/script>"',
                                  '{"x":' + "[" * 90_000 + '"\\u003C!--"', '{"x": "\\u002d\\u002d>"}'])
def test_r_an_escaped_breakout_wins_even_where_json_cannot_be_read(text):
    assert sm.validate([text], visible())[0].findings == (sm.Finding("script_breakout", ()),)


# ------------------------------------------------------------------------------------- AEGIS X3 round 3
LEGAL = "Desert Sky Dental Group LLC"


def _legal_page(existing):
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += [LEGAL]
    vis["reviews"] = []
    return {"page_id": "p1", "url": "https://desert-sky.test/", "requested_types": ["Product"],
            "content_status": "ok", "client_status": "ok",
            "client": {"business": {"type": "Dentist", "name": "Desert Sky Dental 12"},
                       "product": {"name": LEGAL, "price": "19.90", "currency": "USD",
                                   "rating": {"ratingValue": "4.5", "reviewCount": 10, "source": "customers"}}},
            "visible": vis, "existing_jsonld": existing}


def test_c1_generation_reads_business_names_from_the_pages_existing_markup():
    existing = [json.dumps({"@context": CTX, "@type": "Organization", "@id": "#org", "name": LEGAL})]
    p = _legal_page(existing)
    blocks, refs = sm.generate(copy.deepcopy(p), generate_ratings=True)
    assert blocks and "aggregateRating" not in blocks[0]
    assert ("Product", "aggregateRating", "self_serving_review", None) in {(r.type, r.property, r.reason, r.ref)
                                                                          for r in refs}
    after = sm.validate(existing + [sm.serialize(b) for b in blocks], p["visible"], ["Desert Sky Dental 12"], p["url"])
    assert after[-1].verdict == "valid"
    clean = _legal_page([])           # no markup names it, but it shares "Desert Sky" with the business: a person checks
    blocks, refs = sm.generate(clean, generate_ratings=True)
    assert "aggregateRating" not in blocks[0]
    assert ("aggregateRating", "business_unverified") in {(r.property, r.reason) for r in refs}


def test_c1_the_self_check_judges_new_blocks_together_with_the_existing_scripts(monkeypatch):
    """Even when the identity step misses a case, the self-check (existing + new) drops the block."""
    existing = [json.dumps({"@context": CTX, "@type": "Organization", "@id": "#org", "name": LEGAL})]
    monkeypatch.setattr(sm._Identity, "classify", lambda self, obj: "other")
    real = sm._verdicts

    def judge(scripts, page, names=(), url=None, business=False):
        out = real(scripts, page, names, url, business)
        # the validator still knows the legal name from the EXISTING script: a new Product is judged with it
        return tuple(sm.ScriptVerdict(v.index, "invalid", v.findings) if '"Product"' in scripts[v.index]
                     and any(LEGAL in t for t in scripts) else v for v in out)
    monkeypatch.setattr(sm, "_verdicts", judge)
    blocks, refs = sm.generate(_legal_page(existing), generate_ratings=True)
    assert blocks == () and ("Product", "*", "failed_self_check") in {(r.type, r.property, r.reason) for r in refs}


@pytest.mark.parametrize("page_url", ["https://desert-sky.test", "https://DESERT-SKY.test/",
                                      "https://desert-sky.test:443/", "HTTPS://desert-sky.test/", "", None])
def test_c2_page_url_forms_are_one_address(page_url):
    starred = dict(R2_STARRED, **{"@id": "https://desert-sky.test/#org"})
    v = r2([R2_BIZ, starred], url=page_url)[1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings


@pytest.mark.parametrize("ident", ["https://DESERT-SKY.TEST:443/#org", "https://desert-sky.test#org"])
def test_c2_id_forms_are_normalised_too(ident):
    v = r2([R2_BIZ, dict(R2_STARRED, **{"@id": ident})])[1]
    assert sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings


def test_c2_another_port_is_another_address_and_another_scheme_needs_review():
    v = r2([R2_BIZ, dict(R2_STARRED, **{"@id": "https://desert-sky.test:8443/#org"})])[1]
    assert v.findings == (RNP("aggregateRating"),)       # not the business; round 8: a person decides
    # the same host and fragment, not the same address: the round-4 net, a person checks
    v = r2([R2_BIZ, dict(R2_STARRED, **{"@id": "http://desert-sky.test/#org"})])[1]
    assert v.findings == (sm.Finding("business_unverified", ("aggregateRating",)), RNP("aggregateRating"))


def test_c2_url_normaliser():
    n = sm._norm_url
    assert n("HTTPS://Desert-Sky.TEST:443") == "https://desert-sky.test/"
    assert n("http://a.test:80/x?q=1#f") == "http://a.test/x?q=1#f"
    assert n("https://a.test:8443/X") == "https://a.test:8443/X"
    assert n("#org") == "#org" and n("https://[bad") == "https://[bad"


def test_c4_an_escaped_slash_breakout_in_an_unparseable_script():
    for text in ('{"a":1,"a":"<\\/script>"}', '{"a":"<\\/script>"}', '{"a": "<\\/SCRIPT"'):
        assert sm.validate([text], visible())[0].findings == (sm.Finding("script_breakout", ()),)


@pytest.mark.parametrize("t", ["Store", "PetStore", "MedicalBusiness", "ProfessionalService", "Hotel", "Corporation",
                               "OnlineStore", "SportsTeam", "Attorney"])
def test_r3_common_business_subtypes_are_recognised(t):
    node = {"@context": CTX, "@type": t, "@id": "#org", "name": "Desert Sky Dental 12"}
    v = r2([node, dict(R2_STARRED, **{"@id": "#org"})])[1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings
    own = sm.validate([json.dumps(dict(node, aggregateRating={"ratingValue": "5", "reviewCount": 3}))],
                      copy.deepcopy(VIS_R1))[0]
    assert sm.Finding("self_serving_review", ("aggregateRating",)) in own.findings


@pytest.mark.parametrize("match", [{"@id": "#x"}, {"name": "Space Corp 9"}])
def test_r3_a_rated_item_matching_a_node_of_an_unknown_type_needs_review(match):
    unknown = {"@context": CTX, "@type": "SpaceAgency", "@id": "#x", "name": "Space Corp 9"}
    starred = dict(R2_STARRED, **match)
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Space Corp 9"]
    v = r2([unknown, starred], vis=vis)[1]
    assert v.verdict == "needs_review" and sm.Finding("business_unverified", ("aggregateRating",)) in v.findings
    review = dict(R1_REVIEW, **{"@context": CTX, "itemReviewed": dict({"@type": "Product"}, **match)})
    assert r2([unknown, review], vis=vis)[1].verdict == "needs_review"


def test_r3_generation_refuses_stars_on_a_product_matching_an_unknown_node():
    p = page(types=("Product",), scripts=[json.dumps({"@context": CTX, "@type": "SpaceAgency",
                                                      "name": PRODUCT["name"]})])
    r = sm.run(p, generate_ratings=True)
    assert "aggregateRating" not in r.blocks[0]
    assert ("Product", "aggregateRating", "business_unverified", None) in refusals(r)


def test_r6_the_price_is_written_exactly_as_shown():
    for shown in ("19.9", "19.90", "19.900"):
        r = one(types=("Product",), vis=visible(prices=[{"amount": shown, "currency": "USD"}]))
        assert r.blocks[0]["offers"]["price"] == shown


# ------------------------------------------------------------------------------------- AEGIS X3 round 4
R4_BIZ = "Desert Sky Dental"
R4_URL = "https://desert-sky.test/"


def r4(objs, vis=None, names=(R4_BIZ,), url=R4_URL):
    vis = copy.deepcopy(VIS_R1) if vis is None else vis
    return sm.validate([o if isinstance(o, str) else json.dumps(o) for o in objs], vis, list(names), url)


def _biz(ident="#org", t="Dentist"):
    return dict(R2_BIZ, **{"@id": ident, "@type": t, "name": R4_BIZ})


@pytest.mark.parametrize("extra, code", [("TotallyUnknownType", "business_unverified"),
                                         ("Physiotherapy", "business_unverified"),
                                         ("Store", "self_serving_review"), ("Thing", "business_unverified")])
def test_k1_a_rated_item_with_any_other_type_is_not_a_plain_product(extra, code):
    item = {"@type": ["Product", extra], "name": "Gentle Pet Shampoo"}
    for top in ({"@context": CTX, **R1_REVIEW, "itemReviewed": item},
                {"@context": CTX, "@type": "AggregateRating", "itemReviewed": item, "ratingValue": "4.5",
                 "reviewCount": 10}):
        v = r4([top])[0]
        assert v.verdict != "valid" and sm.Finding(code, ("itemReviewed",)) in v.findings
    nested = dict(R2_STARRED, aggregateRating=dict(R2_STARRED["aggregateRating"], itemReviewed=item))
    assert r4([nested])[0].verdict != "valid"


def test_k1_generation_writes_no_stars_on_a_product_named_like_a_mixed_type_node():
    p = page(types=("Product",), scripts=[json.dumps({"@context": CTX, "@type": ["Product", "Thing"],
                                                      "name": PRODUCT["name"]})])
    r = sm.run(p, generate_ratings=True)
    assert "aggregateRating" not in r.blocks[0]
    assert ("Product", "aggregateRating", "business_unverified", None) in refusals(r)


@pytest.mark.parametrize("bad", ['{"@type":"Dentist","name":"%s","name":"%s"}' % (R4_BIZ, R4_BIZ),
                                 '{"@type": "Dentist", "name": "%s"' % R4_BIZ, '{"x": "<\\/script>"}',
                                 json.dumps({"x": json.loads("[" * 30 + "1" + "]" * 30)})])
def test_k2_an_unreadable_script_means_no_stars_and_every_rating_needs_review(bad):
    p = page(types=("Product",), client={"product": product(name=R4_BIZ)}, scripts=[bad],
             vis=visible(text=visible()["text"] + [R4_BIZ]))
    r = sm.run(p, generate_ratings=True)
    assert r.blocks and not {"aggregateRating", "review"} & set(r.blocks[0])
    assert {("Product", "aggregateRating", "identity_unverifiable", None),
            ("Product", "review", "identity_unverifiable", None)} <= refusals(r)
    v = r4([bad, R2_STARRED])[1]
    assert v.verdict == "needs_review" and sm.Finding("identity_unverifiable", ("aggregateRating",)) in v.findings
    # a plain page with no ratings is unaffected
    assert r4([bad, {"@context": CTX, **ORG_OK}], names=())[1].verdict == "valid"


def test_k2_duplicate_keys_are_never_read_first_or_last_wins():
    for text in ('{"a": 1, "a": 2}', '{"x": {"name": "a", "name": "b"}}'):
        assert sm.validate([text], visible())[0].findings == (sm.Finding("unparseable_json", ()),)


@pytest.mark.parametrize("biz_id, item_id", [
    ("https://desert-sky.test/#org", "https://desert-sky.test/x/../#org"),
    ("https://desert-sky.test/#org", "https://desert-sky.test/./#org"),
    ("https://bücher.test/#org", "https://xn--bcher-kva.test/#org"),
    ("https://desert-sky.test/#org", "https://desert-sky.test/#%6Frg"),
    ("https://desert-sky.test/#org", "https:\\\\desert-sky.test\\#org"),
    ("https://desert-sky.test/#org", "https://desert-sky.test./#org"),
    ("https://desert-sky.test/#org", "HTTPS://Desert-Sky.TEST:443/%2E/#org")])
def test_u_url_forms_of_one_address_are_one_node(biz_id, item_id):
    v = r4([_biz(biz_id), dict(R2_STARRED, **{"@id": item_id})])[1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings


@pytest.mark.parametrize("item_id", ["https://desert-sky.test/other#org", "https://desert-sky.test/?q=1#org",
                                     "http://desert-sky.test/#org"])
def test_u_the_business_host_and_fragment_on_another_address_needs_review(item_id):
    v = r4([_biz("https://desert-sky.test/#org"), dict(R2_STARRED, **{"@id": item_id})])[1]
    assert (v.verdict, v.findings) == ("needs_review", (sm.Finding("business_unverified", ("aggregateRating",)),
                                                        RNP("aggregateRating")))


def test_u_normaliser_pieces():
    assert sm._remove_dot_segments("/a/b/c/./../../g") == "/a/g"
    assert sm._remove_dot_segments("mid/content=5/../6") == "mid/6"
    assert sm._pct("%7e%41%2f") == "~A%2F"
    assert sm._norm_url("https://BÜCHER.test./a/../b") == "https://xn--bcher-kva.test/b"


def test_u_a_name_sharing_two_words_with_the_business_needs_review():
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Desert Sky Whitening Kit"]
    v = r4([dict(R2_STARRED, name="Desert Sky Whitening Kit")], vis=vis)[0]
    assert sm.Finding("business_unverified", ("aggregateRating",)) in v.findings
    vis["text"] += ["Desert Whitening Kit", "Sky Whitening Kit"]
    # round 5: one shared word of four letters or more is enough for a person to check; a short one is not
    assert sm.Finding("business_unverified", ("aggregateRating",)) in \
        r4([dict(R2_STARRED, name="Desert Whitening Kit")], vis=vis)[0].findings
    v = r4([dict(R2_STARRED, name="Sky Whitening Kit")], vis=vis)[0]
    assert v.findings == (RNP("aggregateRating"),)      # no rule claims it; round 8: still a person decides


@pytest.mark.parametrize("author", [{"@type": "Person", "name": R4_BIZ}, {"@type": "Organization", "@id": "#org"},
                                    {"@type": "Person", "name": "desert  sky DENTAL"}])
def test_b_a_review_written_by_the_business_is_self_serving(author):
    review = dict(R1_REVIEW, author=author)
    v = r4([_biz(), dict(R1_BASE, review=[review])])[1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("review", 0, "author")) in v.findings
    top = dict(R1_REVIEW, **{"@context": CTX, "author": author,
                             "itemReviewed": {"@type": "Product", "name": "Gentle Pet Shampoo"}})
    assert sm.Finding("self_serving_review", ("author",)) in r4([_biz(), top])[1].findings


def test_b_generation_writes_no_review_by_the_business():
    revs = copy.deepcopy(PRODUCT["reviews"])
    revs[0]["author"] = BIZ["name"]
    vis = visible()
    vis["reviews"][0]["author"] = BIZ["name"]
    r = one(types=("Product",), client={"product": product(reviews=revs), "business": biz()}, vis=vis)
    # round 8: the business is on the page, so no review is written at all, the business's own least of all
    assert "review" not in r.blocks[0] and ("Product", "review", "rating_needs_person", None) in refusals(r)


# ---- the oracle is written apart and stricter: the agent must never be LESS strict than it on a rating
_RANK = {"valid": 0, "needs_review": 1, "invalid": 2}
STRICTNESS_CASES = [
    [_biz(), dict(R2_STARRED, **{"@id": "https://desert-sky.test/x/../#org"})],
    [_biz("https://desert-sky.test/#org"), dict(R2_STARRED, **{"@id": "https://desert-sky.test/other#org"})],
    [_biz(), dict(R2_STARRED, name="Desert Sky Whitening Kit")],
    [{"@context": CTX, "@type": ["Product", "Thing"], "name": "Gentle Pet Shampoo"}, R2_STARRED],
    [{"@context": CTX, **R1_REVIEW, "itemReviewed": {"@type": ["Product", "Physiotherapy"], "name": "x"}}],
    ['{"a":1,"a":2}', R2_STARRED],
    [_biz(), dict(R1_BASE, review=[dict(R1_REVIEW, author={"@type": "Person", "name": R4_BIZ})])],
    [{"@context": CTX, "@type": "Product", "name": "Gentle Pet Shampoo",
      "brand": {"@type": "Organization", "@id": "#org", "name": R4_BIZ}, "offers": R1_BASE["offers"]},
     dict(R2_STARRED, **{"@id": "#org"})],
    [_biz(), R2_STARRED],
]


@pytest.mark.parametrize("case", range(len(STRICTNESS_CASES)))
def test_the_agent_is_never_less_strict_than_the_independent_oracle(case):
    oracle = _pool_oracle()
    texts = [o if isinstance(o, str) else json.dumps(o) for o in STRICTNESS_CASES[case]]
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Desert Sky Whitening Kit", R4_BIZ]
    agent = [v.verdict for v in sm.validate(texts, copy.deepcopy(vis), [R4_BIZ], R4_URL)]
    pg = {"client_status": "ok", "client": {"business": {"name": R4_BIZ}}, "url": R4_URL,
          "existing_jsonld": texts, "visible": vis, "content_status": "ok"}
    ident = oracle._ident(pg, texts)
    for a, t in zip(agent, texts):
        codes = {c for c, _ in oracle.check_script(t, vis, ident)}
        o = "invalid" if codes - oracle.SOFT else "needs_review" if codes else "valid"
        assert _RANK[a] >= _RANK[o], (case, a, o)


def _pool_oracle():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import schema_pages_oracle
    return schema_pages_oracle


# ------------------------------------------------------------------------------------- AEGIS X3 round 5
def test_rating_generation_is_off_by_default():
    for call in (lambda p: sm.run(p).blocks, lambda p: sm.generate(p)[0]):
        blocks = call(page(types=("Product", "Dentist")))
        assert blocks and not any({"aggregateRating", "review"} & set(b) for b in blocks)
    r = sm.run(page(types=("Product",)))
    assert {("Product", "aggregateRating", "ratings_generation_off", None),
            ("Product", "review", "ratings_generation_off", None)} <= refusals(r)
    assert "offers" in r.blocks[0]                       # everything else generates as before
    assert "aggregateRating" in sm.run(page(types=("Product",), client={"business": None}),
                                       generate_ratings=True).blocks[0]


def test_the_validator_checks_ratings_whatever_the_flag():
    p = page(types=("Product",), scripts=[json.dumps(dict(ORG_OK, **{"@context": CTX},
                                                          aggregateRating={"ratingValue": "5", "reviewCount": 3}))])
    assert sm.run(p).validation[0].verdict == "invalid"


@pytest.mark.parametrize("flag", [1, 0, "yes", None])
def test_the_ratings_flag_must_be_a_bool(flag):
    with pytest.raises(ValueError):
        sm.run(page(), generate_ratings=flag)
    with pytest.raises(ValueError):
        sm.generate(page(), generate_ratings=flag)


L1 = "Desert Sky Dental"
L1_FORMS = [("name", [L1]), ("name", {"@value": L1, "@language": "en"}), ("name", {"en": L1, "es": [L1]}),
            ("legalName", L1), ("alternateName", [L1]), ("alternateName", [{"@value": L1}])]


@pytest.mark.parametrize("field, form", L1_FORMS)
@pytest.mark.parametrize("client", [None, "Silverline Group"])
def test_l1_business_names_are_read_in_every_json_ld_form(field, form, client):
    node = dict(R2_BIZ, name="DSD Holdings", **{"@id": "#org"})
    node[field] = form
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += [L1, "DSD Holdings"]
    names = [client] if client else []
    v = sm.validate([json.dumps(node), json.dumps(dict(R2_STARRED, name=L1))], vis, names, R4_URL)[1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings
    p = page(types=("Product",), client={"business": None if client is None else biz(name=client, type=None),
                                         "product": product(name=L1)},
             vis=visible(text=visible()["text"] + [L1]), scripts=[json.dumps(node)])
    r = sm.run(p, generate_ratings=True)
    assert "aggregateRating" not in r.blocks[0]
    assert ("Product", "aggregateRating", "self_serving_review", None) in refusals(r)


@pytest.mark.parametrize("form", [5, {"en": 5}, [["nested"]], {"@value": 5}, {"@value": "x", "@other": 1}, True])
def test_l1_a_name_in_a_form_that_cannot_be_read_means_identity_is_unverifiable(form):
    node = dict(R2_BIZ, alternateName=form)
    v = r4([node, R2_STARRED])[1]
    assert sm.Finding("identity_unverifiable", ("aggregateRating",)) in v.findings and v.verdict == "needs_review"
    r = sm.run(page(types=("Product",), scripts=[json.dumps(node)]), generate_ratings=True)
    assert ("Product", "aggregateRating", "identity_unverifiable", None) in refusals(r)


@pytest.mark.parametrize("business, product_name, verdict", [
    ("Zenith", "Zenith.", "invalid"), ("Zenith", "Zenith Inc", "invalid"), ("Zenith Dental", "Zenith", "needs_review"),
    ("Desert Sky Dental", "DesertSky Dental", "invalid"),
    ("Café Zenith", "Cafe Zenith", "needs_review"),         # round 7: ASCII only, an accented name goes to a person
    ("O'Brien Dental", "OBrien Dental", "invalid"),
    ("Зенит Дентал", "Zenit Dental", "needs_review"),       # round 6: another script goes to a person, no transliteration
    ("The Zenith Company", "zenith", "invalid"), ("Zenith Dental", "Zenith Floss", "needs_review")])
def test_l2_name_variants(business, product_name, verdict):
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += [product_name]
    v = sm.validate([json.dumps(dict(R2_STARRED, name=product_name))], vis, [business], R4_URL)[0]
    assert v.verdict == verdict, v.findings
    p = page(types=("Product",), client={"business": biz(name=business, type=None), "product": product(name=product_name)},
             vis=visible(text=visible()["text"] + [product_name]))
    assert "aggregateRating" not in sm.run(p, generate_ratings=True).blocks[0]


@pytest.mark.parametrize("node", [{"@id": "#org", "name": "Desert Sky Dental"}, {"@type": [], "@id": "#org"},
                                  {"@type": 5, "@id": "#org"}, {"@type": "dentist", "@id": "#org"}])
def test_r5_a_named_node_of_no_readable_type_is_unknown(node):
    review = dict(R1_REVIEW, **{"@context": CTX, "itemReviewed": {"@id": "#org"}})
    v = r4([dict(node, **{"@context": CTX}), review], names=())[1]
    assert (v.verdict, v.findings) == ("needs_review", (sm.Finding("business_unverified", ("itemReviewed",)), RNP()))


def test_r5_a_context_object_makes_identity_unverifiable():
    alias = {"@context": {"t": "@type"}, "t": "Dentist", "@id": "#org", "name": "Desert Sky Dental"}
    v = r4([alias, dict(R2_STARRED, **{"@id": "#org"})], names=())[1]
    assert v.verdict == "needs_review" and sm.Finding("identity_unverifiable", ("aggregateRating",)) in v.findings
    p = page(types=("Product",), scripts=[json.dumps(alias)])
    assert ("Product", "aggregateRating", "identity_unverifiable", None) in refusals(sm.run(p, generate_ratings=True))


def test_r5_the_oracle_reads_an_object_context_without_crashing():
    oracle = _pool_oracle()
    text = json.dumps({"@context": {"t": "@type"}, "t": "Dentist", "name": "x"})
    pg = {"client_status": "ok", "client": {"business": None}, "url": R4_URL, "existing_jsonld": [text],
          "visible": VIS_R1, "content_status": "ok"}
    codes = {c for c, _ in oracle.check_script(text, VIS_R1, oracle._ident(pg, [text]))}
    assert "bad_context" in codes


ROUND5_STRICTNESS = [
    [dict(R2_BIZ, name="DSD Holdings", legalName="Desert Sky Dental"), dict(R2_STARRED, name="Desert Sky Dental")],
    [dict(R2_BIZ, name=["Desert Sky Dental"]), dict(R2_STARRED, name="Desert Sky Dental")],
    [dict(R2_BIZ, name="Zenith Dental"), dict(R2_STARRED, name="Zenith")],
    [{"@context": CTX, "@id": "#org", "name": "Desert Sky Dental"}, dict(R2_STARRED, **{"@id": "#org"})],
    [{"@context": {"t": "@type"}, "t": "Dentist", "name": "Desert Sky Dental"}, R2_STARRED],
    [dict(R2_BIZ, alternateName={"en": 5}), R2_STARRED],
    [dict(R2_BIZ, name="Desert Sky Dental"), dict(R2_STARRED, name="DesertSky Dental Inc.")],
]


@pytest.mark.parametrize("case", range(len(STRICTNESS_CASES) + len(ROUND5_STRICTNESS)))
def test_the_agent_never_calls_valid_a_rating_the_independent_oracle_does_not(case):
    """The safety property, on the hand-made cases of rounds 4-5: wherever the oracle (written apart, reading every
    string of a business-ish node as a name) does not call a script valid, neither does the agent."""
    oracle = _pool_oracle()
    objs = (STRICTNESS_CASES + ROUND5_STRICTNESS)[case]
    texts = [o if isinstance(o, str) else json.dumps(o) for o in objs]
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Desert Sky Whitening Kit", R4_BIZ, "Zenith", "DSD Holdings", "DesertSky Dental Inc."]
    agent = [v.verdict for v in sm.validate(texts, copy.deepcopy(vis), [R4_BIZ], R4_URL)]
    pg = {"client_status": "ok", "client": {"business": {"name": R4_BIZ}}, "url": R4_URL,
          "existing_jsonld": texts, "visible": vis, "content_status": "ok"}
    ident = oracle._ident(pg, texts)
    for a, t in zip(agent, texts):
        codes = {c for c, _ in oracle.check_script(t, vis, ident)}
        o = "invalid" if codes - oracle.SOFT else "needs_review" if codes else "valid"
        assert not (a == "valid" and o != "valid"), (case, a, o)


def test_the_documented_difference_from_the_oracle():
    """Known and intended: the oracle reads EVERY string of a business node as a name, so a product named exactly like
    the business's street is self-serving to it; the agent reads names only from name, legalName and alternateName and
    treats the street only as a word for the word net: needs_review. Neither calls it valid."""
    oracle = _pool_oracle()
    texts = [json.dumps(R2_BIZ), json.dumps(dict(R2_STARRED, name="4533 Testwell Drive"))]
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["4533 Testwell Drive"]
    agent = sm.validate(texts, copy.deepcopy(vis), [], R4_URL)[1]
    pg = {"client_status": "ok", "client": {"business": None}, "url": R4_URL, "existing_jsonld": texts,
          "visible": vis, "content_status": "ok"}
    codes = {c for c, _ in oracle.check_script(texts[1], vis, oracle._ident(pg, texts))}
    assert agent.verdict == "needs_review" and "self_serving_review" in codes


# ------------------------------------------------------------------------------------- AEGIS X3 round 6
def _oracle_verdicts(texts, vis, names):
    oracle = _pool_oracle()
    pg = {"client_status": "ok", "client": {"business": {"name": names[0]} if names else None}, "url": R4_URL,
          "existing_jsonld": texts, "visible": vis, "content_status": "ok"}
    ident = oracle._ident(pg, texts)
    out = []
    for t in texts:
        codes = {c for c, _ in oracle.check_script(t, vis, ident)}
        out.append("invalid" if codes - oracle.SOFT else "needs_review" if codes else "valid")
    return out


def _rated_pair(business, product_name):
    texts = [json.dumps(dict(R2_BIZ, name=business)), json.dumps(dict(R2_STARRED, name=product_name))]
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += [business, product_name]
    return texts, vis


@pytest.mark.parametrize("product_name", ["Desertͅ Sky Dentalͅ", "DesertͅSkyͅDental",
                                          "Desert Sky Dentaĺ", "Desert Sky Dental⃝"])
def test_m1_marks_are_never_compared_round_7(product_name):
    """Round 7 (lead decision): any character above U+007F after NFKC is not compared; a person checks."""
    texts, vis = _rated_pair("Desert Sky Dental", product_name)
    v = sm.validate(texts, vis, ["Desert Sky Dental"], R4_URL)[1]
    assert v.verdict == "needs_review" and sm.Finding("business_unverified", ("aggregateRating",)) in v.findings
    assert _oracle_verdicts(texts, vis, ["Desert Sky Dental"])[1] == "needs_review"
    p = page(types=("Product",), client={"business": biz(name="Desert Sky Dental", type=None),
                                         "product": product(name=product_name)},
             vis=visible(text=visible()["text"] + [product_name]))
    # (a name NFKC would change is unsafe and not written at all; either way no stars)
    assert not any("aggregateRating" in b for b in sm.run(p, generate_ratings=True).blocks)


@pytest.mark.parametrize("business, product_name", [("Desert Sky Dental", "Dеsert Shampoo"),      # Cyrillic е
                                                    ("Desert Sky Dental", "Desert Shampoo і"),  # Ukrainian і
                                                    ("Desert Sky Dental", "Αrea Kit"),         # Greek Α
                                                    ("Desert Sky Dental", "Pet Kit օ"),        # Armenian օ
                                                    ("Dеsert Sky Dental", "Whitening Kit")])       # the business's
def test_m1_another_script_anywhere_is_business_unverified(business, product_name):
    texts, vis = _rated_pair(business, product_name)
    v = sm.validate(texts, vis, [business], R4_URL)[1]
    assert v.verdict == "needs_review" and sm.Finding("business_unverified", ("aggregateRating",)) in v.findings
    assert _oracle_verdicts(texts, vis, [business])[1] != "valid"


def test_m1_another_script_is_fine_when_the_page_has_no_business():
    texts = [json.dumps(dict(R2_STARRED, name="Gentle Pet Shampoo Α"))]
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Gentle Pet Shampoo Α"]
    assert sm.validate(texts, vis, [], R4_URL)[0].verdict == "valid"


@pytest.mark.parametrize("business, product_name", [("Studio54", "Studio54 Club"), ("Area51 Dental", "Area51 Clinic"),
                                                    ("Clinic24 Dental", "Clinic24 Whitening Kit")])
def test_m2_a_shared_word_with_digits_is_business_unverified(business, product_name):
    texts, vis = _rated_pair(business, product_name)
    v = sm.validate(texts, vis, [business], R4_URL)[1]
    assert (v.verdict, v.findings) == ("needs_review", (sm.Finding("business_unverified", ("aggregateRating",)),
                                                        RNP("aggregateRating")))
    assert _oracle_verdicts(texts, vis, [business])[1] == "needs_review"
    p = page(types=("Product",), client={"business": biz(name=business, type=None),
                                         "product": product(name=product_name)},
             vis=visible(text=visible()["text"] + [product_name]))
    assert ("Product", "aggregateRating", "business_unverified", None) in refusals(sm.run(p, generate_ratings=True))


def test_m2_a_number_alone_is_not_a_name_word():
    assert sm._long_words("4533 Testwell 89101") == {"testwell"}
    assert sm._long_words("Studio54 Area51") == {"studio54", "area51"}


@pytest.mark.parametrize("business, product_name", [("Großhaus", "Grosshaus"), ("Weißstein", "WEISSSTEIN"),
                                                    ("Strauß", "Strauss")])
def test_m3_eszett_both_readers_send_it_to_a_person(business, product_name):
    texts, vis = _rated_pair(business, product_name)
    assert sm.validate(texts, vis, [business], R4_URL)[1].verdict == "needs_review"
    assert _oracle_verdicts(texts, vis, [business])[1] == "needs_review"


def test_r6_business_ratings_are_self_serving_whatever_the_flag():
    own = {"ratingValue": "4.9", "reviewCount": 30, "source": "customers"}
    for flag in (False, True):
        r = sm.run(page(client={"business": biz(rating=own)}), generate_ratings=flag)
        assert ("Dentist", "aggregateRating", "self_serving_review", None) in refusals(r)


# ---- randomised Unicode property: the agent and the independent oracle agree on what is valid, both ways
_CHARS = (list("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .-'&,") +
          ["́", "̈", "ͅ", "⃝", "̧", "ß", "ẞ", "é", "ü", "ñ",
           "а", "е", "о", "і", "Α", "ο", "օ", "٠", "Ａ", "Ⅰ",
           "ﬁ", "ſ", "ı", "ª", "’",
           # round 7: the u7_corpus and sweep7 code points
           "\ufe0f", "\u034f", "\u180b", "\u1d05", "\u1d00", "\u029f", "\u026a", "\ua731", "\u00f8", "\u0251",
           "\u0110", "\u0142", "\u0167", "\u2010", "\u00b7", "\u2027", "\U0001d400", "\u24b6", "\u00b2",
           "\u0488", "\u0900", "\u07a6", "\u6771", "\u0627"])


def _random_name(rng, base):
    words = base.split()
    out = []
    for w in words:
        roll = rng.random()
        if roll < 0.3:
            w = "".join(c + (rng.choice(_CHARS) if rng.random() < 0.3 else "") for c in w)
        elif roll < 0.45:
            w = rng.choice(["Inc", "LLC", "Group", "The", "Co"]) + " " + w
        elif roll < 0.6:
            w = "".join(rng.choice(_CHARS) for _ in range(rng.randint(2, 8)))
        elif roll < 0.7:
            w = w.upper()
        out.append(w)
    if rng.random() < 0.3:
        out.append("".join(rng.choice(_CHARS) for _ in range(rng.randint(1, 6))))
    return " ".join(out).strip() or "x"


@pytest.mark.parametrize("seed", range(12))
def test_random_unicode_names_agent_and_oracle_agree_on_validity(seed):
    import random
    rng = random.Random(seed)
    bases = ["Desert Sky Dental", "Großhaus Plumbing", "Café Zenith", "Studio54 Club", "O'Brien Law Group",
             "Blue Harbor Auto Service", "Pet Kit", "Whitening Toothpaste"]
    disagreements = []
    for _ in range(150):
        business = _random_name(rng, rng.choice(bases))
        product_name = _random_name(rng, rng.choice(bases + [business]))
        texts, vis = _rated_pair(business, product_name)
        try:
            agent = sm.validate(texts, vis, [business], R4_URL)[1].verdict
        except ValueError:
            continue                                     # malformed for the agent (e.g. over the bounds): skipped
        oracle = _oracle_verdicts(texts, vis, [business])[1]
        if (agent == "valid") != (oracle == "valid"):
            disagreements.append((business, product_name, agent, oracle))
    assert disagreements == [], disagreements[:5]


# ------------------------------------------------------------------------------------- AEGIS X3 round 7
@pytest.mark.parametrize("business, product_name", [
    ("Hollis Law Group", "Hollıs Law Group"), ("Hollis Law Group", "Hᴏʟʟɪꜱ Lᴀᴡ Gʀᴏᴜᴘ"),
    ("Desert Sky Dental", "Đeserŧ Sky Đenŧał"), ("ABC Dental", "ABC Dentɑl"),
    ("Bright Smile Clinic", "Brıght Smıle Clınıc"),
    ("Hollis Law Group", "Ho‐llis Law Gr‐oup"), ("Hollis Law Group", "Hollis Law Gr·oup"),
    ("Hollis Law Group", "Ho‧llis Law Gr‧oup"),
    ("Hollis Law Group", "Ho⃝llis Law Gr⃝oup"), ("Hollis Law Group", "Ho️llis Law Gr️oup"),
    ("Hollis Law Group", "Ho͏llis Law Gr͏oup"), ("Hollis Law Group", "Ho᠋llis Law Gr᠋oup"),
    ("Høllis Law Group", "Hollis Law Group")])
def test_x_any_non_ascii_name_is_business_unverified_for_both_readers(business, product_name):
    texts, vis = _rated_pair(business, product_name)
    v = sm.validate(texts, vis, [business], R4_URL)[1]
    assert v.verdict == "needs_review" and sm.Finding("business_unverified", ("aggregateRating",)) in v.findings
    assert _oracle_verdicts(texts, vis, [business])[1] == "needs_review"
    p = page(types=("Product",), client={"business": biz(name=business, type=None),
                                         "product": product(name=product_name)},
             vis=visible(text=visible()["text"] + [product_name]))
    assert not any("aggregateRating" in b for b in sm.run(p, generate_ratings=True).blocks)


@pytest.mark.parametrize("product_name", ["Ho-llis Law Gr-oup", "Hollis.Law.Group", "Hollis_Law_Group!",
                                          "HOLLIS LAW (GROUP)", "Hollis Law"])
def test_x_ascii_punctuation_is_a_word_break_and_also_removed(product_name):
    texts, vis = _rated_pair("Hollis Law Group", product_name)
    v = sm.validate(texts, vis, ["Hollis Law Group"], R4_URL)[1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings
    assert _oracle_verdicts(texts, vis, ["Hollis Law Group"])[1] == "invalid"


@pytest.mark.parametrize("business, product_name, verdict", [
    ("The Company Inc", "The Company Inc", "invalid"), ("The Company Inc", "Company", "invalid"),   # round 8: unglued
    ("ABC Dental", "ABC Whitening Kit", "needs_review"), ("ABC Co", "ABC Kit", "needs_review"),
    # round 8: with a business on the page no rating is valid; these reach no identity rule, a person decides
    ("ABC Co", "XYZ Kit", "needs_review"), ("Desert Sky Dental", "Sky Kit", "needs_review")])
def test_r7_corporate_only_and_short_business_names(business, product_name, verdict):
    texts, vis = _rated_pair(business, product_name)
    assert sm.validate(texts, vis, [business], R4_URL)[1].verdict == verdict
    assert _oracle_verdicts(texts, vis, [business])[1] == verdict


def test_r7_keys_of_a_corporate_only_name_are_the_full_name():
    assert {"the company inc", "thecompanyinc", "company"} <= sm._keys("The Company Inc")   # round 8: unglued too
    assert sm._keys("Hollis Law Gr-oup") >= {"hollis law", "hollislaw"}
    assert sm._keys("Café") == set() and sm._nonascii("Café") and not sm._nonascii("Ｃafe")


# ------------------------------------------------------------------------------------- AEGIS X3 round 8
# Lead ruling: with a business on the page, no rating or review is ever `valid`: proven self-serving is `invalid`,
# anything else is `needs_review` (`rating_needs_person`). The name rules only decide invalid vs needs_review.
@pytest.mark.parametrize("business, product_name, control", [
    ("Hollis Law Group", "HollisLawGroup", "HollisLaw"), ("Desert Sky Dental LLC", "DesertSkyDentalLLC", "DesertSkyDental"),
    ("Desert Sky Dental Inc", "DesertSkyDentalInc", "DesertSkyDental"), ("Bright Smile Co", "BrightSmileCo", "BrightSmile"),
    ("The Desert Sky Dental", "TheDesertSkyDental", "DesertSkyDental"), ("CoLab Inc", "Co Lab", "CoLab")])
def test_h8_glued_corporate(business, product_name, control):
    """Cheap fix 1: the unspaced key also drops corporate words glued to either end ("hollislawgroup" is "hollislaw")."""
    for name in (product_name, control):
        texts, vis = _rated_pair(business, name)
        v = sm.validate(texts, vis, [business], R4_URL)[1]
        assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings, name
        assert _oracle_verdicts(texts, vis, [business])[1] == "invalid", name
    p = page(types=("Product",), client={"business": biz(name=business), "product": product(name=product_name)},
             vis=visible(text=visible()["text"] + [business, product_name]))
    r = sm.run(p, generate_ratings=True)
    assert not any({"aggregateRating", "review"} & set(b) for b in r.blocks)
    assert ("Product", "aggregateRating", "self_serving_review", None) in refusals(r)


def test_h8_unglued_keys():
    assert {"hollislaw", "hollislawgroup"} <= sm._keys("HollisLawGroup")
    assert "desertskydental" in sm._keys("TheDesertSkyDental")
    assert {"colab", "lab"} <= sm._keys("CoLab Inc") and "lab" in sm._keys("Co Lab")
    assert all(len(k) >= 3 for k in sm._unglued("groupco"))       # at least three characters always stay


@pytest.mark.parametrize("business, product_name", [
    ("The Company Inc", "Company Gift Card"), ("The Company Inc", "Company Kit"),
    ("The Company Inc", "The Company Whitening Kit"), ("Group Co", "Group Kit"), ("The Group LLC", "The Group Spa Day")])
def test_h8_corporate_only(business, product_name):
    """Cheap fix 2: a corporate-only business name's words meet the product's words before its corporate words are
    dropped: business_unverified (and, round 8, never valid)."""
    want = (sm.Finding("business_unverified", ("aggregateRating",)), RNP("aggregateRating"))
    texts, vis = _rated_pair(business, product_name)
    v = sm.validate(texts, vis, [business], R4_URL)[1]
    assert (v.verdict, v.findings) == ("needs_review", want)
    assert _oracle_verdicts(texts, vis, [business])[1] == "needs_review"
    v = sm.validate(texts[1:], vis, [business], R4_URL)[0]          # the client's name only, no markup node
    assert (v.verdict, v.findings) == ("needs_review", want)


# the round 8 ASCII corpus (a8_ascii): business, product, alternateName; the domain rows written on .test
A8_ASCII = [
    ("Desert Sky Dental", "Desert Sky Dental", None), ("Desert Sky Dental", "Desert Sky Dental Whitening Kit", None),
    ("Desert Sky Dental", "D3sert Sky D3ntal", None), ("Desert Sky Dental", "Deser7 Sky Denta1 Kit", None),
    ("Oasis Dental Studio", "0asis D3ntal Studi0", None), ("Summit Dental Smiles", "Surnrnit DentaI Srniles", None),
    ("Willow Wellness", "Vvillow Vvellness Kit", None), ("Desert Sky Dental", "Des ert Sky Den tal", None),
    ("Desert Sky Dental", "Des ert Sky Den tal Kit", None), ("Desert Sky Dental", "Desert  Sky   Dental", None),
    ("Desert Sky Dental", "Deserrt Sky Dentall", None), ("Desert Sky Dental", "Sky Desert Dental", None),
    ("Desert Sky Dental", "DSD", None), ("Desert Sky Dental", "DSD Whitening Kit", None),
    ("Desert Sky Dental", "Desert Sky Dntl", None), ("Desert Sky Dental", "Dsrt Sky Dntl", None),
    ("Desert Sky Dental", "Deserts Sky Dentals", None), ("Smiles Dental", "Smile Dentals Kit", None),
    ("Sun & Sky Dental", "Sun and Sky", None), ("Desert Sky & Sun Dental", "Sky and Sun Whitening", None),
    ("Desert Sky & Sun Dental", "Sky & Sun Whitening", None), ("Desert Sky Dental", "The Desert Sky Dental", None),
    ("The Desert Sky Dental", "Desert Sky Dental", None), ("Desert Sky Dental", "desertskydental.test", None),
    ("Desert Sky Dental", "www.desertskydental.test", None), ("Desert Sky Dental", "DesertSkyDental", None),
    ("Desert Sky Dental", "DesertSkyDental Whitening Kit", None), ("Desert Sky Dental", "DesertSky Whitening Kit", None),
    ("DesertSkyDental", "Desert Sky Dental", None), ("DesertSkyDental", "Desert Sky Dental Whitening Kit", None),
    ("Desert Sky Dental", "Desert-Sky-Dental Kit", None), ("Desert Sky Dental", "Desert Sky", "Dental"),
    ("Desert Sky Dental", "DesertSky", "DentalKit"), ("Sky Spa", "Sky Spa Whitening Kit", None),
    ("Sky Spa", "SkySpa Whitening Kit", None), ("ABC Dental", "ABC Whitening Kit", None),
    ("ABC Dental", "ABCDental Kit", None), ("ABC Dental", "ABC-Dental Kit", None),
    ("Hollis Law Group", "HollisLaw Gift Card", None), ("The Company Inc", "Company Kit", None),
    ("The Company Inc", "TheCompany Kit", None), ("CoLab Inc", "Co Lab Kit", None)]
_AGG = {"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10}


def _rating_shapes(product_name, alt=None):
    """Rating and review markup every way it can sit: top-level, nested, and reached through itemReviewed."""
    item = {"@type": "Product", "name": product_name, **({"alternateName": alt} if alt else {})}
    offer = {"@type": "Offer", "price": "19.90", "priceCurrency": "USD"}
    return [
        dict(item, **{"@context": CTX, "aggregateRating": _AGG}),
        dict(item, **{"@context": CTX, "offers": offer, "review": [R1_REVIEW]}),
        dict(R1_REVIEW, **{"@context": CTX, "itemReviewed": item}),
        dict(_AGG, **{"@context": CTX, "itemReviewed": item}),
        {"@context": CTX, "@type": "WebPage", "mainEntity": dict(item, aggregateRating=_AGG)},
        dict(item, **{"@context": CTX, "aggregateRating": {"ratingValue": "4.5", "reviewCount": 10}}),
    ]


def _a8_and_random_rows():
    import random
    rng = random.Random(8)
    bases = ["Desert Sky Dental", "Hollis Law Group", "The Company Inc", "Sky Spa", "ABC Dental", "Pet Kit"]
    rows = list(A8_ASCII)
    for _ in range(120):
        b = _random_name(rng, rng.choice(bases))
        rows.append((b, _random_name(rng, rng.choice(bases + [b, "Gentle Pet Shampoo"])), None))
    return rows


def test_h8_property_no_rating_is_ever_valid_on_a_business_page():
    """With a business on the page (the client's name, a business node, or both) no rating or review markup is valid,
    for the agent and the oracle, over the a8_ascii corpus and random names."""
    leaks = []
    for business, product_name, alt in _a8_and_random_rows():
        vis = copy.deepcopy(VIS_R1)
        vis["text"] += [business, product_name] + ([alt] if alt else [])
        for shape in _rating_shapes(product_name, alt):
            for names, nodes in (([business], [dict(R2_BIZ, name=business)]), ([business], []),
                                 ([], [dict(R2_BIZ, name=business)])):
                texts = [json.dumps(n) for n in nodes] + [json.dumps(shape)]
                try:
                    agent = sm.validate(texts, vis, names, R4_URL)[-1]
                except ValueError:
                    continue
                oracle = _oracle_verdicts(texts, vis, names)[-1]
                if agent.verdict == "valid" or oracle == "valid":
                    leaks.append((business, product_name, shape.get("@type"), agent.verdict, oracle))
                if agent.verdict == "needs_review":
                    assert "rating_needs_person" in {f.code for f in agent.findings}, (business, product_name)
    assert leaks == [], leaks[:5]


def test_h8_rating_markup_can_still_be_valid_without_a_business():
    vis = copy.deepcopy(VIS_R1)
    for shape in _rating_shapes("Gentle Pet Shampoo")[:1]:
        texts = [json.dumps(shape)]
        assert sm.validate(texts, vis, [], R4_URL)[0].verdict == "valid"
        assert _oracle_verdicts(texts, vis, [])[0] == "valid"


@pytest.mark.parametrize("where", ["client", "markup", "unknown_node", "unreadable_script"])
def test_h8_flag_on_never_writes_stars_on_a_business_page(where):
    oracle = _pool_oracle()
    for business, product_name, _ in _a8_and_random_rows():
        if where == "client":
            client, scripts = {"business": biz(name=business), "product": product(name=product_name)}, []
        else:
            node = {"markup": dict(R2_BIZ, name=business), "unknown_node": {"@context": CTX, "name": business},
                    "unreadable_script": None}[where]
            client = {"business": None, "product": product(name=product_name)}
            scripts = ['{"@context": "https://schema.org", "name": '] if node is None else [json.dumps(node)]
        p = page(types=("Product",), client=client, scripts=scripts,
                 vis=visible(text=visible()["text"] + [business, product_name]))
        try:
            r = sm.run(copy.deepcopy(p), generate_ratings=True)
        except ValueError:
            continue
        assert not any({"aggregateRating", "review"} & set(b) for b in r.blocks), (where, business, product_name)
        assert {x.reason for x in r.refusals if x.property in ("aggregateRating", "review")} <= {
            "rating_needs_person", "self_serving_review", "business_unverified", "identity_unverifiable"}
        blocks, _ = oracle.derive_generation(dict(copy.deepcopy(p), generate_ratings=True))
        assert not any({"aggregateRating", "review"} & set(b) for b in blocks), (where, business, product_name)


def test_h8_flag_on_writes_stars_only_without_a_business():
    r = one(types=("Product",))                           # one(): a ratings-ON product page with no client business
    assert "aggregateRating" in r.blocks[0] and "review" in r.blocks[0]
    r = one(types=("Product",), client={"business": biz()})
    assert "aggregateRating" not in r.blocks[0] and {("Product", "aggregateRating", "rating_needs_person", None),
                                                      ("Product", "review", "rating_needs_person", None)} <= refusals(r)


def test_h8_rating_paths_cover_top_level_nested_item_reviewed_and_untyped():
    doc = {"@type": "WebPage", "mainEntity": {"@type": "Product", "aggregateRating": {"ratingValue": "4"},
                                              "review": [{"@type": "Review"}, {}]},
           "about": {"@type": "AggregateRating", "itemReviewed": {"@type": "Product"}}}
    assert sm._rating_paths(doc) == [("about",), ("mainEntity", "aggregateRating"), ("mainEntity", "review", 0)]
