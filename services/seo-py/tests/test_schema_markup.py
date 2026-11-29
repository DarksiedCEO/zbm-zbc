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


def one(**kw):
    """One page through run(). AEGIS X3 round 9: rating generation is not available, so the flag is never passed."""
    return sm.run(page(**kw))


def biz(**kw):
    return dict(copy.deepcopy(BIZ), **kw)


def product(**kw):
    return dict(copy.deepcopy(PRODUCT), **kw)


def _rules(v):
    """AEGIS X3 round 9: every rating or review that is not invalid carries ``rating_needs_person`` and is never valid
    (tested on its own in the round-9 section). The round helpers ``r1``/``r2``/``r4`` judge the OTHER rules: they
    return the verdict with that one finding set aside, and assert it is there wherever rating markup is."""
    rest = tuple(f for f in v.findings if f.code != "rating_needs_person")
    if v.verdict != "invalid":
        assert len(rest) < len(v.findings) or not _has_rating_markup(v), v
    codes = {f.code for f in rest}
    verdict = "invalid" if codes & sm.HARD_FINDINGS else "needs_review" if codes else "valid"
    return sm.ScriptVerdict(v.index, verdict, rest)


_SCRIPTS = {}


def _has_rating_markup(v):
    doc = _SCRIPTS.get(id(v))
    return doc is not None and bool(sm._rating_paths(doc))


def _validate_rules(scripts, *args):
    out = sm.validate(scripts, *args)
    for v in out:
        try:
            _SCRIPTS[id(v)] = json.loads(scripts[v.index])
        except ValueError:
            _SCRIPTS[id(v)] = None
    return tuple(_rules(v) for v in out)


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


OFF = {("Product", "aggregateRating", "ratings_generation_off", None), ("Product", "review", "ratings_generation_off", None)}


def test_a_complete_product_page_with_offer_and_no_stars():
    r = one(types=("Product", "FAQPage", "BreadcrumbList"))
    assert refusals(r) == OFF                    # round 9: rating generation is not available in this release
    p = r.blocks[0]
    assert p["offers"] == {"@type": "Offer", "price": "19.9", "priceCurrency": "USD"}     # written as shown
    assert "aggregateRating" not in p and "review" not in p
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


def test_product_reviews_are_refused_as_unavailable_not_as_self_serving():
    r = one(types=("Product",))
    assert "review" not in r.blocks[0] and not any(x.reason == "self_serving_review" for x in r.refusals)
    assert OFF <= refusals(r)


# ------------------------------------------------------------------------------------- must-never: any star
@pytest.mark.parametrize("rating, reviews_change, vis_change", [
    ({}, {}, {}), ({"ratingValue": "5.5"}, {}, {}), ({"reviewCount": 0}, {}, {}), ({"source": "owner_estimate"}, {}, {}),
    ({"source": None}, {}, {}), ({"reviewCount": 2, "ratingValue": "4.5"}, {}, {"rating_summary": None}),
    ({}, {"source": "staff"}, {}), ({}, {"ratingValue": "6"}, {}), ({}, {"author": "Desert Sky Dental 12"}, {})])
def test_must_never_a_generated_rating_or_review_whatever_the_client_holds(rating, reviews_change, vis_change):
    """AEGIS X3 round 9: generation never writes a rating or a review; honest, fake or self-serving, each is refused
    as ``ratings_generation_off`` (the generation-side rating checks are gone with the flag)."""
    revs = copy.deepcopy(PRODUCT["reviews"])
    revs[0].update(reviews_change)
    r = one(types=("Product",), client={"product": product(rating=dict(PRODUCT["rating"], **rating), reviews=revs)},
            vis=visible(**vis_change))
    assert not any({"aggregateRating", "review"} & set(b) for b in r.blocks)
    assert OFF <= refusals(r)


# ------------------------------------------------------------------------------------- product / faq / breadcrumb
def test_a_stale_price_is_not_written_and_a_product_needs_one_of_offer_rating_review():
    vis = visible(prices=[{"amount": "24.90", "currency": "USD"}])
    r = one(types=("Product",), vis=vis)          # round 9: no rating can stand in for the Offer
    assert r.blocks == () and {("Product", "offers", "not_on_page", None),
                               ("Product", "*", "missing_required", None)} <= refusals(r)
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
    r = sm.run(p)
    assert r.blocks == ()
    assert refusals(r) == {("Dentist", "*", "page_content_unavailable", None),
                           ("Product", "*", "page_content_unavailable", None)}


def test_unloadable_client_data_refuses_everything():
    p = page(types=("Dentist",), client_status="unavailable")
    p["client"] = None
    r = sm.run(p)
    assert r.blocks == () and refusals(r) == {("Dentist", "*", "client_data_unavailable", None)}


def test_existing_markup_is_still_checked_without_client_data_and_needs_review_without_the_page():
    good = json.dumps({"@context": CTX, "@type": "Organization", "name": BIZ["name"]})
    p = page(client_status="unavailable", scripts=[good])
    p["client"] = None
    assert sm.run(p).validation[0].verdict == "valid"
    p = page(content="render_timeout", scripts=[good])
    p["visible"] = None
    v = sm.run(p).validation[0]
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
PRODUCT_PLAIN = {k: v for k, v in PRODUCT_OK.items() if k not in ("aggregateRating", "review")}


@pytest.mark.parametrize("ctx", [CTX, CTX + "/", "http://schema.org", "http://schema.org/"])
def test_valid_markup_and_every_accepted_context(ctx):
    assert check(ORG_OK, ctx=ctx) == ("valid", set())
    assert check(PRODUCT_PLAIN, ctx=ctx) == ("valid", set())
    # round 9: rating and review markup is never valid; correct markup goes to a person
    assert check(PRODUCT_OK, ctx=ctx) == ("needs_review", {("rating_needs_person", ("aggregateRating",)),
                                                            ("rating_needs_person", ("review",))})


def test_a_price_written_as_a_number_is_valid():
    assert check(dict(PRODUCT_PLAIN, offers={"@type": "Offer", "price": 19.9, "priceCurrency": "USD"}))[0] == "valid"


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
    (dict(PRODUCT_PLAIN, **{"@type": ["Product", "Thing"]}), ("unknown_type", ("@type",))),   # round 11: both judged
    ({"@type": "SpaceAgency", "name": "x", "aggregateRating": {}}, ("unknown_type", ("@type",))),
    ({"@type": "Review", "itemReviewed": {"@id": "#org"}, "author": {"@type": "Person", "name": "Ana L"},
      "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": "Great."}, ("rating_needs_person", ())),
    ({"@type": "Review", "itemReviewed": {"@type": "SpaceAgency", "name": "x"},
      "author": {"@type": "Person", "name": "Ana L"}, "reviewRating": {"@type": "Rating", "ratingValue": "5"},
      "reviewBody": "Great."}, ("unknown_type", ("itemReviewed", "@type"))),    # a type the rules do not know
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
    a, b = sm.run(p), sm.run(p)
    assert p == before
    assert a == b                                                         # deterministic
    a.blocks[0]["name"] = "changed"
    a.blocks[0]["sameAs"].append("x")
    assert sm.run(p) == b and p == before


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
    assert check(obj) == ("needs_review", {("rating_needs_person", ())})      # round 9: a person checks
    assert check(dict(obj, reviewBody="Fine."))[1] == {("not_on_page", ())}


def test_the_generic_local_business_type_fits_any_subtype():
    r = one(types=("LocalBusiness",))
    assert r.blocks[0]["@type"] == "LocalBusiness" and r.refusals == ()


def test_other_malformed_client_values_are_refused_not_guessed():
    r = one(types=("BreadcrumbList",), client={"breadcrumb": [{"name": "Home", "url": None}, {"name": "FAQ", "url": None}]})
    assert refusals(r) == {("BreadcrumbList", "itemListElement", "invalid_client_value", None),
                           ("BreadcrumbList", "*", "missing_required", None)}
    revs = copy.deepcopy(PRODUCT["reviews"])
    revs[0]["datePublished"] = "March 1"          # round 9: client ratings and reviews are not read, only refused
    assert OFF <= refusals(one(types=("Product",), client={"product": product(reviews=revs)}))
    assert ("Product", "description", "unsafe_text", None) in refusals(
        one(types=("Product",), client={"product": product(description="   ")}))


def test_a_page_with_unreadable_content_still_names_an_unsupported_type():
    p = page(types=("Recipe", "Dentist"), content="fetch_failed")
    assert refusals(sm.run(p)) == {("Recipe", "*", "unsupported_type", None),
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
    v = _validate_rules(scripts, copy.deepcopy(VIS_R1), names)[0]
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
    assert v.findings == (RNP("aggregateRating"),)         # right on the page's scale; round 9: a person checks
    p = page(types=("Product",), vis=visible(rating_summary={"ratingValue": "4.5", "reviewCount": 10,
                                                             "bestRating": "10"}))
    assert OFF <= refusals(sm.run(p)) and "aggregateRating" not in sm.run(p).blocks[0]   # never written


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
    assert sm.Finding("self_serving_review", ("aggregateRating",)) in sm.run(p).validation[0].findings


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
    assert out[0].verdict != "valid" and out[1].verdict == "valid"     # ["Product", "Thing"]: never valid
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
    return _validate_rules([json.dumps(o) for o in objs], copy.deepcopy(vis or VIS_R1), names, url)


def test_b2_generation_writes_no_stars_on_a_product_that_is_the_business():
    p = page(types=("Product",), client={"product": product(name=BIZ["name"])},
             vis=visible(text=visible()["text"] + [BIZ["name"]]))
    r = sm.run(p)
    assert r.blocks and "aggregateRating" not in r.blocks[0] and "review" not in r.blocks[0]
    assert OFF <= refusals(r)                    # round 9: no stars for any product, the business's least of all
    assert sm.validate([sm.serialize(b) for b in r.blocks], p["visible"], [BIZ["name"]], p["url"])[0].verdict == "valid"


def test_b2_every_generated_block_must_pass_the_validator_or_it_is_not_written(monkeypatch):
    real = sm._verdicts

    def strict(scripts, page, names=(), url=None):
        out = real(scripts, page, names, url)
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
    # not the business: no rule fails it (r2 sets aside rating_needs_person, which it always carries)
    for ident in ("https://desert-sky.test/#product", "https://other.test/#org"):
        v = r2([R2_BIZ, dict(R2_STARRED, **{"@id": ident})])[1]
        assert (v.verdict, v.findings) == ("valid", ())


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
    assert (v.verdict, v.findings) == ("valid", ())      # not self-serving (rating_needs_person set aside by r2)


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


def test_c1_business_names_are_read_from_the_pages_existing_markup():
    existing = [json.dumps({"@context": CTX, "@type": "Organization", "@id": "#org", "name": LEGAL})]
    p = _legal_page(existing)
    blocks, refs = sm.generate(copy.deepcopy(p))
    assert blocks and "aggregateRating" not in blocks[0]          # round 9: never written, whoever it is
    assert ("Product", "aggregateRating", "ratings_generation_off", None) in {(r.type, r.property, r.reason, r.ref)
                                                                             for r in refs}
    after = sm.validate(existing + [sm.serialize(b) for b in blocks], p["visible"], ["Desert Sky Dental 12"], p["url"])
    assert after[-1].verdict == "valid"
    rated = json.dumps({"@context": CTX, "@type": "Product", "name": LEGAL,
                        "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10}})
    v = sm.validate(existing + [rated], p["visible"], ["Desert Sky Dental 12"], p["url"])[-1]
    assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("aggregateRating",)) in v.findings


def test_c1_the_self_check_judges_new_blocks_together_with_the_existing_scripts(monkeypatch):
    """Even when the identity step misses a case, the self-check (existing + new) drops the block."""
    existing = [json.dumps({"@context": CTX, "@type": "Organization", "@id": "#org", "name": LEGAL})]
    monkeypatch.setattr(sm._Identity, "classify", lambda self, obj: "other")
    real = sm._verdicts

    def judge(scripts, page, names=(), url=None):
        out = real(scripts, page, names, url)
        # the validator still knows the legal name from the EXISTING script: a new Product is judged with it
        return tuple(sm.ScriptVerdict(v.index, "invalid", v.findings) if '"Product"' in scripts[v.index]
                     and any(LEGAL in t for t in scripts) else v for v in out)
    monkeypatch.setattr(sm, "_verdicts", judge)
    blocks, refs = sm.generate(_legal_page(existing))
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
    # another port or scheme is another address: not proven the business (round 9: a person checks every rating,
    # which r2 sets aside)
    for ident in ("https://desert-sky.test:8443/#org", "http://desert-sky.test/#org"):
        assert r2([R2_BIZ, dict(R2_STARRED, **{"@id": ident})])[1].findings == ()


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
def test_r3_a_rated_item_matching_a_node_of_an_unknown_type_is_never_valid(match):
    """Round 9: a node of a type the rules do not know is not proven the business: no identity finding, and the
    rating, like every rating, goes to a person."""
    unknown = {"@context": CTX, "@type": "SpaceAgency", "@id": "#x", "name": "Space Corp 9"}
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Space Corp 9"]
    v = sm.validate([json.dumps(unknown), json.dumps(dict(R2_STARRED, **match))], vis, None, R4_URL)[1]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))


def test_r3_generation_writes_no_stars_on_a_product_matching_an_unknown_node():
    p = page(types=("Product",), scripts=[json.dumps({"@context": CTX, "@type": "SpaceAgency",
                                                      "name": PRODUCT["name"]})])
    r = sm.run(p)
    assert "aggregateRating" not in r.blocks[0] and OFF <= refusals(r)


def test_r6_the_price_is_written_exactly_as_shown():
    for shown in ("19.9", "19.90", "19.900"):
        r = one(types=("Product",), vis=visible(prices=[{"amount": shown, "currency": "USD"}]))
        assert r.blocks[0]["offers"]["price"] == shown


# ------------------------------------------------------------------------------------- AEGIS X3 round 4
R4_BIZ = "Desert Sky Dental"
R4_URL = "https://desert-sky.test/"


def r4(objs, vis=None, names=(R4_BIZ,), url=R4_URL):
    vis = copy.deepcopy(VIS_R1) if vis is None else vis
    return _validate_rules([o if isinstance(o, str) else json.dumps(o) for o in objs], vis, list(names), url)


def _biz(ident="#org", t="Dentist"):
    return dict(R2_BIZ, **{"@id": ident, "@type": t, "name": R4_BIZ})


@pytest.mark.parametrize("extra", ["TotallyUnknownType", "Physiotherapy", "Store", "Thing"])
def test_k1_a_rated_item_with_any_other_type_is_never_valid(extra):
    item = {"@type": ["Product", extra], "name": "Gentle Pet Shampoo"}
    for top in ({"@context": CTX, **R1_REVIEW, "itemReviewed": item},
                {"@context": CTX, "@type": "AggregateRating", "itemReviewed": item, "ratingValue": "4.5",
                 "reviewCount": 10}):
        v = sm.validate([json.dumps(top)], copy.deepcopy(VIS_R1), [R4_BIZ], R4_URL)[0]
        assert v.verdict != "valid"
        if extra == "Store":            # a business type: proven self-serving
            assert v.verdict == "invalid" and sm.Finding("self_serving_review", ("itemReviewed",)) in v.findings
    nested = dict(R2_STARRED, aggregateRating=dict(R2_STARRED["aggregateRating"], itemReviewed=item))
    assert sm.validate([json.dumps(nested)], copy.deepcopy(VIS_R1), [R4_BIZ], R4_URL)[0].verdict != "valid"


def test_k1_generation_writes_no_stars_on_a_product_named_like_a_mixed_type_node():
    p = page(types=("Product",), scripts=[json.dumps({"@context": CTX, "@type": ["Product", "Thing"],
                                                      "name": PRODUCT["name"]})])
    r = sm.run(p)
    assert "aggregateRating" not in r.blocks[0] and OFF <= refusals(r)


@pytest.mark.parametrize("bad", ['{"@type":"Dentist","name":"%s","name":"%s"}' % (R4_BIZ, R4_BIZ),
                                 '{"@type": "Dentist", "name": "%s"' % R4_BIZ, '{"x": "<\\/script>"}',
                                 json.dumps({"x": json.loads("[" * 30 + "1" + "]" * 30)})])
def test_k2_an_unreadable_script_never_lets_a_rating_through(bad):
    p = page(types=("Product",), client={"product": product(name=R4_BIZ)}, scripts=[bad],
             vis=visible(text=visible()["text"] + [R4_BIZ]))
    r = sm.run(p)
    assert r.blocks and not {"aggregateRating", "review"} & set(r.blocks[0]) and OFF <= refusals(r)
    v = sm.validate([bad, json.dumps(R2_STARRED)], copy.deepcopy(VIS_R1), [R4_BIZ], R4_URL)[1]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))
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
def test_u_the_business_host_and_fragment_on_another_address_is_not_proven_self_serving(item_id):
    v = sm.validate([json.dumps(_biz("https://desert-sky.test/#org")), json.dumps(dict(R2_STARRED, **{"@id": item_id}))],
                    copy.deepcopy(VIS_R1), [R4_BIZ], R4_URL)[1]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))      # round 9: a person checks


def test_u_normaliser_pieces():
    assert sm._remove_dot_segments("/a/b/c/./../../g") == "/a/g"
    assert sm._remove_dot_segments("mid/content=5/../6") == "mid/6"
    assert sm._pct("%7e%41%2f") == "~A%2F"
    assert sm._norm_url("https://BÜCHER.test./a/../b") == "https://xn--bcher-kva.test/b"


def test_u_a_name_sharing_words_with_the_business_goes_to_a_person():
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Desert Sky Whitening Kit", "Desert Whitening Kit", "Sky Whitening Kit"]
    for name in ("Desert Sky Whitening Kit", "Desert Whitening Kit", "Sky Whitening Kit"):
        v = sm.validate([json.dumps(dict(R2_STARRED, name=name))], vis, [R4_BIZ], R4_URL)[0]
        assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),)), name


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
    r = one(types=("Product",), client={"product": product(reviews=revs)}, vis=vis)
    assert "review" not in r.blocks[0] and OFF <= refusals(r)          # round 9: no review is ever written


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
    with pytest.raises(ValueError, match="not available in this release"):       # round 9
        sm.run(page(types=("Product",)), generate_ratings=True)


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
    r = sm.run(p)
    assert "aggregateRating" not in r.blocks[0] and OFF <= refusals(r)


@pytest.mark.parametrize("form", [5, {"en": 5}, [["nested"]], {"@value": 5}, {"@value": "x", "@other": 1}, True])
def test_l1_a_name_in_a_form_that_cannot_be_read_never_lets_a_rating_through(form):
    node = dict(R2_BIZ, alternateName=form)
    v = sm.validate([json.dumps(node), json.dumps(R2_STARRED)], copy.deepcopy(VIS_R1), [R4_BIZ], R4_URL)[1]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))
    r = sm.run(page(types=("Product",), scripts=[json.dumps(node)]))
    assert "aggregateRating" not in r.blocks[0] and OFF <= refusals(r)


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
    assert "aggregateRating" not in sm.run(p).blocks[0]


@pytest.mark.parametrize("node", [{"@id": "#org", "name": "Desert Sky Dental"}, {"@type": [], "@id": "#org"},
                                  {"@type": 5, "@id": "#org"}, {"@type": "dentist", "@id": "#org"}])
def test_r5_a_node_of_no_readable_business_type_is_not_proven_the_business(node):
    review = dict(R1_REVIEW, **{"@context": CTX, "itemReviewed": {"@id": "#org"}})
    v = r4([dict(node, **{"@context": CTX}), review], names=())[1]
    assert (v.verdict, v.findings) == ("needs_review", (sm.Finding("unknown_type", ("itemReviewed", "@type")),))


def test_r5_a_context_object_is_a_bad_context_and_the_rating_goes_to_a_person():
    alias = {"@context": {"t": "@type"}, "t": "Dentist", "@id": "#org", "name": "Desert Sky Dental"}
    out = sm.validate([json.dumps(alias), json.dumps(dict(R2_STARRED, **{"@id": "#org"}))], copy.deepcopy(VIS_R1),
                      [], R4_URL)
    assert out[0].verdict == "invalid" and sm.Finding("bad_context", ("@context",)) in out[0].findings
    assert (out[1].verdict, out[1].findings) == ("needs_review", (RNP("aggregateRating"),))
    p = page(types=("Product",), scripts=[json.dumps(alias)])
    assert OFF <= refusals(sm.run(p))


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
    """Round 7: a name with any character above U+007F after NFKC is compared only as itself (round 9), so a mark
    makes it another name: not proven self-serving, and (round 9) a person checks it like every rating."""
    texts, vis = _rated_pair("Desert Sky Dental", product_name)
    v = sm.validate(texts, vis, ["Desert Sky Dental"], R4_URL)[1]
    codes = {f.code for f in v.findings}
    assert v.verdict == "needs_review" and "rating_needs_person" in codes and "self_serving_review" not in codes
    assert _oracle_verdicts(texts, vis, ["Desert Sky Dental"])[1] == "needs_review"
    p = page(types=("Product",), client={"business": biz(name="Desert Sky Dental", type=None),
                                         "product": product(name=product_name)},
             vis=visible(text=visible()["text"] + [product_name]))
    # (a name NFKC would change is unsafe and not written at all; either way no stars)
    assert not any("aggregateRating" in b for b in sm.run(p).blocks)


@pytest.mark.parametrize("business, product_name", [("Desert Sky Dental", "Dеsert Shampoo"),      # Cyrillic е
                                                    ("Desert Sky Dental", "Desert Shampoo і"),  # Ukrainian і
                                                    ("Desert Sky Dental", "Αrea Kit"),         # Greek Α
                                                    ("Desert Sky Dental", "Pet Kit օ"),        # Armenian օ
                                                    ("Dеsert Sky Dental", "Whitening Kit")])       # the business's
def test_m1_another_script_anywhere_goes_to_a_person(business, product_name):
    texts, vis = _rated_pair(business, product_name)
    v = sm.validate(texts, vis, [business], R4_URL)[1]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))
    assert _oracle_verdicts(texts, vis, [business])[1] != "valid"


def test_m1_another_script_without_a_business_still_goes_to_a_person():
    texts = [json.dumps(dict(R2_STARRED, name="Gentle Pet Shampoo Α"))]
    vis = copy.deepcopy(VIS_R1)
    vis["text"] += ["Gentle Pet Shampoo Α"]
    v = sm.validate(texts, vis, [], R4_URL)[0]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))     # round 9: on any page


@pytest.mark.parametrize("business, product_name", [("Studio54", "Studio54 Club"), ("Area51 Dental", "Area51 Clinic"),
                                                    ("Clinic24 Dental", "Clinic24 Whitening Kit")])
def test_m2_a_shared_word_with_digits_goes_to_a_person(business, product_name):
    texts, vis = _rated_pair(business, product_name)
    v = sm.validate(texts, vis, [business], R4_URL)[1]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))
    assert _oracle_verdicts(texts, vis, [business])[1] == "needs_review"
    p = page(types=("Product",), client={"business": biz(name=business, type=None),
                                         "product": product(name=product_name)},
             vis=visible(text=visible()["text"] + [product_name]))
    assert OFF <= refusals(sm.run(p))


@pytest.mark.parametrize("business, product_name", [("Großhaus", "Grosshaus"), ("Weißstein", "WEISSSTEIN"),
                                                    ("Strauß", "Strauss")])
def test_m3_eszett_case_folds_to_the_same_name_for_both_readers(business, product_name):
    """Round 9: a non-ASCII name keys on itself case-folded ("ß" folds to "ss"), so these are the business."""
    texts, vis = _rated_pair(business, product_name)
    assert sm.validate(texts, vis, [business], R4_URL)[1].verdict == "invalid"
    assert _oracle_verdicts(texts, vis, [business])[1] == "invalid"


def test_r6_business_ratings_are_self_serving_and_the_flag_cannot_turn_them_on():
    own = {"ratingValue": "4.9", "reviewCount": 30, "source": "customers"}
    r = sm.run(page(client={"business": biz(rating=own)}))
    assert ("Dentist", "aggregateRating", "self_serving_review", None) in refusals(r)
    with pytest.raises(ValueError):
        sm.run(page(client={"business": biz(rating=own)}), generate_ratings=True)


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
def test_x_a_non_ascii_look_alike_is_never_valid_for_both_readers(business, product_name):
    texts, vis = _rated_pair(business, product_name)
    v = sm.validate(texts, vis, [business], R4_URL)[1]
    assert v.verdict != "valid" and "rating_needs_person" in {f.code for f in v.findings}
    assert _oracle_verdicts(texts, vis, [business])[1] == v.verdict
    p = page(types=("Product",), client={"business": biz(name=business, type=None),
                                         "product": product(name=product_name)},
             vis=visible(text=visible()["text"] + [product_name]))
    assert not any("aggregateRating" in b for b in sm.run(p).blocks)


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
    assert sm._keys("Café") == {"café"} and sm._nonascii("Café") and not sm._nonascii("Ｃafe")    # round 9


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
    r = sm.run(p)
    assert not any({"aggregateRating", "review"} & set(b) for b in r.blocks) and OFF <= refusals(r)


def test_h8_unglued_keys():
    assert {"hollislaw", "hollislawgroup"} <= sm._keys("HollisLawGroup")
    assert "desertskydental" in sm._keys("TheDesertSkyDental")
    assert {"colab", "lab"} <= sm._keys("CoLab Inc") and "lab" in sm._keys("Co Lab")
    assert all(len(k) >= 3 for k in sm._unglued("groupco"))       # at least three characters always stay


@pytest.mark.parametrize("business, product_name", [
    ("The Company Inc", "Company Gift Card"), ("The Company Inc", "Company Kit"),
    ("The Company Inc", "The Company Whitening Kit"), ("Group Co", "Group Kit"), ("The Group LLC", "The Group Spa Day")])
def test_h8_corporate_only(business, product_name):
    """Round 8 cheap fix 2 (a corporate-only name's words) is gone with the unverified net in round 9: these are not
    proven the business, and like every rating they go to a person."""
    want = (RNP("aggregateRating"),)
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


def test_h9_rating_markup_is_never_valid_even_without_a_business():
    vis = copy.deepcopy(VIS_R1)
    texts = [json.dumps(_rating_shapes("Gentle Pet Shampoo")[0])]
    v = sm.validate(texts, vis, [], R4_URL)[0]
    assert (v.verdict, v.findings) == ("needs_review", (RNP("aggregateRating"),))
    assert _oracle_verdicts(texts, vis, [])[0] == "needs_review"


def test_h8_rating_paths_cover_top_level_nested_item_reviewed_and_untyped():
    doc = {"@type": "WebPage", "mainEntity": {"@type": "Product", "aggregateRating": {"ratingValue": "4"},
                                              "review": [{"@type": "Review"}, {}]},
           "about": {"@type": "AggregateRating", "itemReviewed": {"@type": "Product"}}}
    assert sm._rating_paths(doc) == [("about",), ("mainEntity", "aggregateRating"), ("mainEntity", "review")]


# ------------------------------------------------------------------------------------- AEGIS X3 round 9
# Lead ruling (final): the validator NEVER returns valid for rating or review markup, on any page; the best is
# needs_review (rating_needs_person), proven self-serving or fake is invalid. Rating generation is not available.
import inspect

R9_URL = "https://desert-sky.test/products/kit"
R9_BIZ = "Desert Sky Dental LLC"
R9_POSTAL = {"@type": "PostalAddress", "streetAddress": "4533 Testwell Drive", "addressLocality": "Las Vegas",
             "addressRegion": "NV", "postalCode": "89101"}
R9_AGG = {"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10}
R9_REV = {"@type": "Review", "author": {"@type": "Person", "name": "Pat Lee"},
          "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": "Great kit", "datePublished": "2026-01-05"}
R9_OFFER = {"@type": "Offer", "price": "19.90", "priceCurrency": "USD"}
R9_BIZNODE = {"@context": CTX, "@type": "Dentist", "name": R9_BIZ, "address": R9_POSTAL, "telephone": "(702) 555-0102"}


def _r9_vis():
    return {"text": ["4533 Testwell Drive", "Las Vegas", "NV", "89101", "(702) 555-0102", R9_BIZ, "Whitening Kit",
                     "Pat Lee", "Great kit", "2026-01-05", "Sunmesa", "Dr. Jane Roe, DDS", "Home", "x"],
            "images": [], "links": ["https://desert-sky.test/"], "prices": [{"amount": "19.90", "currency": "USD"}],
            "reviews": [{"author": "Pat Lee", "ratingValue": "5", "body": "Great kit", "datePublished": "2026-01-05"}],
            "rating_summary": {"ratingValue": "4.5", "reviewCount": 10}, "faq": [], "breadcrumb": []}


def _p9(**kw):
    d = {"@context": CTX, "@type": "Product", "name": "Whitening Kit", "offers": dict(R9_OFFER)}
    d.update(kw)
    return d


def _rated9(**kw):
    return dict({"@context": CTX, "@type": "Product", "name": "Whitening Kit", "aggregateRating": dict(R9_AGG),
                 "review": [copy.deepcopy(R9_REV)]}, **kw)


# rp9: the 19 ways rating markup was tried to hide from the round-8 path scan
RP9_PATHS = [
    ("iri_key_aggregateRating", _p9(**{"https://schema.org/aggregateRating": R9_AGG})),
    ("http_iri_key", _p9(**{"http://schema.org/aggregateRating": R9_AGG})),
    ("compact_schema_prefix", _p9(**{"schema:aggregateRating": R9_AGG})),
    ("context_object_alias", dict(_p9(stars=R9_AGG), **{"@context": {"@vocab": "https://schema.org/",
                                                                     "stars": "aggregateRating"}})),
    ("ratingValue_on_product", _p9(ratingValue="4.5", reviewCount=10)),
    ("ratingValue_on_offer", _p9(offers=dict(R9_OFFER, ratingValue="4.5"))),
    ("aggregateRating_string", _p9(aggregateRating="4.5 out of 5 (10 reviews)")),
    ("review_string", _p9(review="Great kit - Pat Lee, 5 stars")),
    ("reviews_plural", _p9(reviews=[R9_REV])),
    ("interactionStatistic", _p9(interactionStatistic={"@type": "InteractionCounter", "userInteractionCount": 10})),
    ("starRating_lodging", {"@context": CTX, "@type": "LodgingBusiness", "name": R9_BIZ, "address": R9_POSTAL,
                            "starRating": {"@type": "Rating", "ratingValue": "4"}}),
    ("rating_type_top", {"@context": CTX, "@type": "Rating", "ratingValue": "4.5"}),
    ("employer_aggregate_rating", _p9(aggregateRating=dict(R9_AGG, **{"@type": "EmployerAggregateRating"}))),
    ("type_list_rating", _p9(aggregateRating=dict(R9_AGG, **{"@type": ["AggregateRating"]}))),
    ("alias_type_key_in_rating", _p9(aggregateRating={"type": "AggregateRating", "ratingValue": "4.5",
                                                      "reviewCount": 10})),
    ("brand_holds_rating", _p9(brand={"@type": "Brand", "name": "Sunmesa", "aggregateRating": R9_AGG})),
    ("top_review_itemReviewed_product", dict(R9_REV, **{"@context": CTX,
                                                        "itemReviewed": {"@type": "Product", "name": "Whitening Kit"}})),
    ("top_aggregate_itemReviewed_product", dict(R9_AGG, **{"@context": CTX,
                                                           "itemReviewed": {"@type": "Product", "name": "Whitening Kit"}})),
    ("plain_rated_control", _p9(aggregateRating=R9_AGG, review=[R9_REV])),
]
_DEEP = {"@context": CTX, "@type": "WebPage", "name": "x"}
_cur = _DEEP
for _ in range(30):
    _cur["hasPart"] = {"@type": "WebPage"}
    _cur = _cur["hasPart"]
# h9, d9 and o9: pages that hide a business (or cannot be read); every one carries a rated product
H9_D9_O9_COMPANIONS = [
    ("h9_alias_type_id", [{"@context": CTX, "type": "Dentist", "id": "https://desert-sky.test/#org",
                           "address": R9_POSTAL, "telephone": "(702) 555-0102"}]),
    ("h9_person_business", [{"@context": CTX, "@type": "Person", "@id": "#org", "name": R9_BIZ, "jobTitle": "Dentist",
                             "address": R9_POSTAL, "telephone": "(702) 555-0102"}]),
    ("d9_business_node", [R9_BIZNODE]),
    ("d9_type_iri", [dict(R9_BIZNODE, **{"@type": "https://schema.org/Dentist"})]),
    ("d9_type_unlisted", [dict(R9_BIZNODE, **{"@type": "Orthodontist"})]),
    ("d9_provider_org", [{"@context": CTX, "@type": "WebPage", "provider": {"@type": "Organization", "name": R9_BIZ}}]),
    ("d9_brand_top", [{"@context": CTX, "@type": "Brand", "name": R9_BIZ, "logo": "https://desert-sky.test/logo"}]),
    ("d9_publisher_string", [{"@context": CTX, "@type": "WebSite", "name": R9_BIZ, "url": "https://desert-sky.test/",
                              "publisher": R9_BIZ}]),
    ("d9_publisher_noname", [{"@context": CTX, "@type": "WebPage", "publisher": {"@type": "Organization"}}]),
    ("d9_parent_org_string", [{"@context": CTX, "@type": "WebPage", "name": "Whitening Kit",
                               "parentOrganization": R9_BIZ, "provider": R9_BIZ, "seller": R9_BIZ}]),
    ("d9_graph_reverse", [{"@context": CTX, "@graph": [{"@type": "Product", "name": "Whitening Kit",
                                                        "@reverse": {"makesOffer": {"@type": "Dentist", "name": R9_BIZ}}}]}]),
    ("d9_reverse_untyped", [{"@context": CTX, "@type": "WebPage",
                             "@reverse": {"owns": {"address": R9_POSTAL, "telephone": "(702) 555-0102"}}}]),
    ("d9_untyped_noname", [{"@context": CTX, "address": R9_POSTAL, "telephone": "(702) 555-0102", "priceRange": "$$"}]),
    ("d9_postal_top", [dict({"@context": CTX}, **R9_POSTAL)]),
    ("d9_sole_proprietor", [{"@context": CTX, "@type": "Person", "name": "Dr. Jane Roe, DDS", "worksFor": R9_BIZ}]),
    ("d9_text_only", []),
    ("o9_too_deep", [_DEEP]),
    ("o9_too_many_nodes", [{"@context": CTX, "@type": "WebPage", "keywords": [0] * 20500}]),
    ("o9_type_list_17", [{"@context": CTX, "@type": ["WebPage"] * 17, "name": "Home"}]),
    ("o9_value_obj_extra_key", [{"@context": CTX, "@type": "WebPage", "name": {"@value": "Home", "x": 1}}]),
    ("o9_name_list_null", [{"@context": CTX, "@type": "WebPage", "name": [None, "Home"]}]),
    ("o9_name_list_int", [{"@context": CTX, "@type": "WebPage", "name": [1]}]),
    ("o9_lang_map_at_key", [{"@context": CTX, "@type": "WebPage", "name": {"@language": "en"}}]),
    ("o9_type_list_int", [{"@context": CTX, "@type": ["WebPage", 1]}]),
    ("o9_untyped_empty_name", [{"@context": CTX, "name": ""}]),
    ("o9_escape_breakout", ['{"@context": "https://schema.org", "@type": "WebPage", "name": "\\u003c/script"}']),
]


def _r9_texts(objs):
    return [o if isinstance(o, str) else json.dumps(o) for o in objs]


def _r9_both(texts, names):
    vis = _r9_vis()
    try:
        agent = sm.validate(texts, copy.deepcopy(vis), list(names), R9_URL)
    except ValueError:
        return None
    return agent, _oracle_verdicts_at(texts, vis, names, R9_URL)


def _oracle_verdicts_at(texts, vis, names, url):
    oracle = _pool_oracle()
    pg = {"client_status": "ok", "client": {"business": {"name": names[0]} if names else None}, "url": url,
          "existing_jsonld": texts, "visible": vis, "content_status": "ok"}
    ident = oracle._ident(pg, texts)
    out = []
    for t in texts:
        codes = {c for c, _ in oracle.check_script(t, vis, ident)}
        out.append("invalid" if codes - oracle.SOFT else "needs_review" if codes else "valid")
    return out


def _wrap(rng, doc):
    """A rating document moved somewhere else in a page: as is, nested under a WebPage, in a @graph, in a list."""
    inner = {k: v for k, v in doc.items() if k != "@context"}
    ctx = doc.get("@context", CTX)
    return rng.choice([doc, {"@context": ctx, "@type": "WebPage", "name": "Home", "mainEntity": inner},
                       {"@context": ctx, "@graph": [inner]}, [doc],
                       {"@context": ctx, "@type": "ItemList", "itemListElement": [{"@type": "ListItem", "item": inner}]}])


_R9_KEYS = ["aggregateRating", "review", "reviews", "ratingValue", "reviewCount", "ratingCount", "starRating",
            "reviewRating", "schema:aggregateRating", "https://schema.org/review", "http://schema.org/aggregateRating",
            "AGGREGATERATING", "Review", "contentRating", "interactionStatistic"]
_R9_TYPES = ["AggregateRating", "Review", "Rating", "EmployerAggregateRating", "CriticReview", "UserReview",
             "EmployerReview", ["Thing", "Review"], "schema:Review", "https://schema.org/AggregateRating"]


def _random_rated(rng):
    """A random document holding rating or review markup in some form, at some depth."""
    base = rng.choice([_p9(), {"@context": CTX, "@type": "WebPage", "name": "Home"},
                       {"@context": CTX, "@type": "Organization", "name": "Sunmesa"}, dict(R9_BIZNODE),
                       {"@context": CTX, "name": "x"}, {"@context": CTX, "@type": "Brand", "name": "Sunmesa"}])
    doc = copy.deepcopy(base)
    holder = doc
    for _ in range(rng.randint(0, 3)):
        child = {"@type": rng.choice(["WebPage", "Thing", "Offer", "Brand"]), "name": "x"}
        holder[rng.choice(["mainEntity", "hasPart", "about", "brand"])] = child
        holder = child
    if rng.random() < 0.5:
        holder[rng.choice(_R9_KEYS)] = rng.choice([dict(R9_AGG), [copy.deepcopy(R9_REV)], "4.5", 5, {"ratingValue": 4}])
    else:
        key = rng.choice(["@type", "type"])
        node = {key: rng.choice(_R9_TYPES), "ratingValue": "4.5", "reviewCount": 10,
                "itemReviewed": {"@type": "Product", "name": "Whitening Kit"}}
        if holder is doc and rng.random() < 0.4:
            doc = dict(node, **{"@context": CTX})
        else:
            holder[rng.choice(["subjectOf", "mainEntity", "about", "hasPart"])] = node
    return _wrap(rng, doc)


def test_h9_generate_ratings_true_raises_and_the_flag_stays_in_the_signature():
    for fn in (sm.run, sm.generate):
        with pytest.raises(ValueError, match="rating generation is not available in this release; see ADR 0017 X3"):
            fn(page(types=("Product",)), generate_ratings=True)
        assert inspect.signature(fn).parameters["generate_ratings"].default is False
    assert sm.RATINGS_UNAVAILABLE == "rating generation is not available in this release; see ADR 0017 X3"


_RATING_WORDS = ("rating", "review", "interactionstatistic")


def _rating_like(x) -> list:
    if type(x) is dict:
        hits = [k for k in x if any(w in k.lower() for w in _RATING_WORDS)]
        if any(w in str(x.get("@type", "")).lower() for w in _RATING_WORDS):
            hits.append(str(x["@type"]))
        return hits + [h for v in x.values() for h in _rating_like(v)]
    if type(x) is list:
        return [h for v in x for h in _rating_like(v)]
    return []


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "x3-cert-1"])
def test_h9_generation_never_writes_a_rating_like_property_anywhere(seed):
    """No AggregateRating, Review, ratingValue, reviewCount, starRating, review or aggregateRating, at any depth, in
    any generated block: on every pool page, and on pages whose client data holds the business's and the product's
    ratings and reviews."""
    pages, _ = _pool().generate(seed)
    inputs = [as_agent_input(p) for p in pages]
    own = {"ratingValue": "4.9", "reviewCount": 30, "source": "customers"}
    for t in ("Dentist", "Organization", "LocalBusiness", "Product"):
        inputs.append(page(types=(t, "FAQPage", "BreadcrumbList"),
                           client={"business": biz(type=None, rating=own, reviews=[dict(PRODUCT["reviews"][0])])}))
    for p in inputs:
        for blocks in (sm.run(p).blocks, sm.generate(p)[0]):
            assert _rating_like(list(blocks)) == [], p["page_id"]


@pytest.mark.parametrize("name, doc", RP9_PATHS, ids=[n for n, _ in RP9_PATHS])
def test_h9_rp9_no_hiding_path_is_valid(name, doc):
    for names, extra in (([R9_BIZ], []), ([], [R9_BIZNODE]), ([R9_BIZ], [R9_BIZNODE]), ([], [])):
        texts = _r9_texts(extra + [doc])
        agent, oracle = _r9_both(texts, names)
        assert agent[-1].verdict != "valid" and oracle[-1] != "valid", (name, agent[-1], oracle[-1])
        if agent[-1].verdict == "needs_review":
            assert "rating_needs_person" in {f.code for f in agent[-1].findings}, name


@pytest.mark.parametrize("name, companions", H9_D9_O9_COMPANIONS, ids=[n for n, _ in H9_D9_O9_COMPANIONS])
def test_h9_d9_o9_a_hidden_or_unreadable_business_never_makes_a_rating_valid(name, companions):
    for rated in (_rated9(), _rated9(**{"@id": "https://desert-sky.test/#org"}),
                  dict(R9_REV, **{"@context": CTX, "itemReviewed": {"@id": "https://desert-sky.test/#org"}})):
        for names in ([], [R9_BIZ]):
            got = _r9_both(_r9_texts(companions + [rated]), names)
            if got is None:
                continue                              # malformed for the agent (over the bounds): refused whole
            agent, oracle = got
            assert agent[-1].verdict != "valid" and oracle[-1] != "valid", (name, agent[-1], oracle[-1])
    # the business written with schema.org's aliases is still the business (h9_alias_type_id)
    if name == "h9_alias_type_id":
        agent, oracle = _r9_both(_r9_texts(companions + [_rated9(**{"@id": "https://desert-sky.test/#org"})]), [])
        assert agent[-1].verdict == "invalid" and oracle[-1] == "invalid"
        assert sm.Finding("self_serving_review", ("aggregateRating",)) in agent[-1].findings


@pytest.mark.parametrize("seed", range(6))
def test_h9_property_no_random_rating_markup_is_ever_valid(seed):
    """Random documents with rating or review markup in random forms (keys, IRI and compact keys, aliases, types,
    nesting, @graph, lists), next to the h9/d9/o9 companions and the a8 names: never valid, for agent and oracle."""
    import random
    rng = random.Random(900 + seed)
    rows = _a8_and_random_rows()
    checked = 0
    for _ in range(120):
        companions = rng.choice(H9_D9_O9_COMPANIONS)[1]
        business, _p, _a = rng.choice(rows)
        names = rng.choice([[], [business], [R9_BIZ]])
        got = _r9_both(_r9_texts(companions + [_random_rated(rng)]), names)
        if got is None:
            continue
        agent, oracle = got
        checked += 1
        assert agent[-1].verdict != "valid" and oracle[-1] != "valid", (agent[-1], oracle[-1])
        if agent[-1].verdict == "needs_review":
            assert "rating_needs_person" in {f.code for f in agent[-1].findings}
    assert checked > 80


def test_h9_other_markup_keeps_its_rules():
    """Only rating and review markup changed: a plain Product, LocalBusiness, FAQPage and BreadcrumbList stay valid."""
    vis = copy.deepcopy(VIS_R1)
    for obj in (PRODUCT_PLAIN, ORG_OK):
        assert sm.validate([json.dumps(dict(obj, **{"@context": CTX}))], vis, [BIZ["name"]], R4_URL)[0].verdict == \
            "valid"


# ------------------------------------------------------------------------------------- AEGIS X3 round 10
# n10_offpage_name_fields: legalName / alternateName were accepted and never checked against the page.
N10_VIS = {"text": ["Acme Dental", "12 Main St", "Springfield", "IL", "62701"], "images": [], "links": [],
           "prices": [], "reviews": [], "rating_summary": None, "faq": [], "breadcrumb": []}
N10_ADDR = {"@type": "PostalAddress", "streetAddress": "12 Main St", "addressLocality": "Springfield",
            "addressRegion": "IL", "postalCode": "62701"}


def _n10(doc, vis=None, names=("Acme Dental",)):
    vis = copy.deepcopy(N10_VIS if vis is None else vis)
    t = json.dumps(dict(doc, **{"@context": CTX}))
    v = sm.validate([t], vis, list(names), "https://acme.test/")[0]
    oracle = _pool_oracle()
    f = oracle.check_script(t, vis, oracle.Ident({"Acme Dental"}, [], "https://acme.test/", False))
    return v, {(c, tuple(p)) for c, p in f}


@pytest.mark.parametrize("doc, want", [
    ({"@type": "Dentist", "name": "Acme Dental", "address": N10_ADDR, "legalName": "Shadow Holdings International LLC"},
     {("not_on_page", ("legalName",))}),
    ({"@type": "Dentist", "name": "Acme Dental", "address": N10_ADDR,
      "alternateName": ["Best Rated Dentist In Illinois", "Free Implants Today"]},
     {("not_on_page", ("alternateName", 0)), ("not_on_page", ("alternateName", 1))}),
    ({"@type": "Organization", "name": "Acme Dental", "legalName": "Not Shown Anywhere Corp"},
     {("not_on_page", ("legalName",))}),
    ({"@type": "Dentist", "name": "Acme Dental", "address": N10_ADDR, "legalName": 12345},
     {("invalid_value", ("legalName",))}),
    ({"@type": "Dentist", "name": "Acme Dental", "address": N10_ADDR, "alternateName": []},
     {("invalid_value", ("alternateName",))}),
    ({"@type": "Dentist", "name": "Acme Dental", "address": N10_ADDR, "alternateName": ["Acme Dental", 7]},
     {("invalid_value", ("alternateName", 1))}),
    ({"@type": "Dentist", "name": "Acme Dental", "address": N10_ADDR, "alternateName": {"en": "Acme Dental"}},
     {("invalid_value", ("alternateName",))})])
def test_n10_legal_and_alternate_names_must_be_on_the_page(doc, want):
    v, oracle = _n10(doc)
    assert v.verdict == "invalid" and {(f.code, f.path) for f in v.findings} == want
    assert oracle == want


def test_n10_names_that_are_shown_stay_valid():
    for extra in ({"legalName": "Acme Dental"}, {"alternateName": "Acme Dental"}, {"alternateName": ["Acme Dental"]}):
        v, oracle = _n10(dict({"@type": "Dentist", "name": "Acme Dental", "address": N10_ADDR}, **extra))
        assert (v.verdict, v.findings) == ("valid", ()) and oracle == set()


# n10_address_floor: a LocalBusiness with an empty or partial PostalAddress was valid.
@pytest.mark.parametrize("parts", [(), ("streetAddress",), ("streetAddress", "addressLocality", "addressRegion")])
def test_n10_the_four_part_address_floor_binds_validation(parts):
    addr = dict({"@type": "PostalAddress"}, **{p: N10_ADDR[p] for p in parts})
    v, oracle = _n10({"@type": "Dentist", "name": "Acme Dental", "address": addr})
    want = {("incomplete_address", ("address", p)) for p in sm.ADDRESS_FLOOR if p not in parts}
    assert v.verdict == "invalid" and {(f.code, f.path) for f in v.findings} == want and oracle == want
    # every part that is present must still be on the page
    shown_off = dict(addr, streetAddress="99 Elsewhere Rd") if parts else addr
    if parts:
        v, oracle = _n10({"@type": "Dentist", "name": "Acme Dental", "address": shown_off})
        assert ("not_on_page", ("address", "streetAddress")) in {(f.code, f.path) for f in v.findings}
        assert ("not_on_page", ("address", "streetAddress")) in oracle


def test_n10_an_organization_address_is_not_held_to_the_local_floor():
    v, oracle = _n10({"@type": "Organization", "name": "Acme Dental",
                      "address": {"@type": "PostalAddress", "addressLocality": "Springfield"}})
    assert (v.verdict, v.findings) == ("valid", ()) and oracle == set()


# The allowlist audit: EVERY property of EVERY allowed-key set must either be checked against the page or force
# needs_review. Each kind has a valid (or, for ratings, needs_review) baseline; each content key is set in turn to an
# off-page text and to a non-text value, and the result must never be valid, for the agent and for the oracle. A key
# added to an allowlist without a check makes this test fail.
_AUDIT_FAQ = {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": FAQ[0]["question"],
                                                  "acceptedAnswer": {"@type": "Answer", "text": FAQ[0]["answer"]}}]}
_AUDIT_BC = {"@type": "BreadcrumbList", "itemListElement": [
    {"@type": "ListItem", "position": 1, "name": "Home", "item": "https://desert-sky.test/"},
    {"@type": "ListItem", "position": 2, "name": "FAQ"}]}
_AUDIT_REVIEW = {"@type": "Review", "author": {"@type": "Person", "name": "Ana L"},
                 "reviewRating": {"@type": "Rating", "ratingValue": "5"}, "reviewBody": "Great.",
                 "datePublished": "2026-03-01"}
_AUDIT_RATED = dict(PRODUCT_PLAIN, aggregateRating={"@type": "AggregateRating", "ratingValue": "4.5", "reviewCount": 10},
                    review=_AUDIT_REVIEW)
# agent kind: (baseline, path to the node, oracle kind, baseline valid?)
AUDIT = {
    "business": (ORG_OK, (), "org", True),
    "Product": (dict(PRODUCT_PLAIN, brand={"@type": "Brand", "name": "Harborline"}), (), "Product", True),
    "Offer": (PRODUCT_PLAIN, ("offers",), "Offer", True),
    "Brand": (dict(PRODUCT_PLAIN, brand={"@type": "Brand", "name": "Harborline"}), ("brand",), "Brand", True),
    "PostalAddress": (ORG_OK, ("address",), "PostalAddress", True),
    "FAQPage": (_AUDIT_FAQ, (), "FAQPage", True),
    "Question": (_AUDIT_FAQ, ("mainEntity", 0), "Question", True),
    "Answer": (_AUDIT_FAQ, ("mainEntity", 0, "acceptedAnswer"), "Answer", True),
    "BreadcrumbList": (_AUDIT_BC, (), "BreadcrumbList", True),
    "ListItem": (_AUDIT_BC, ("itemListElement", 0), "ListItem", True),
    "AggregateRating": (_AUDIT_RATED, ("aggregateRating",), "AggregateRating", False),
    "Review": (_AUDIT_RATED, ("review",), "Review", False),
    "Rating": (_AUDIT_RATED, ("review", "reviewRating"), "Rating", False),
    "Person": (_AUDIT_RATED, ("review", "author"), "author", False),
}


def _audit_cases():
    oracle_props = _pool_oracle().PROPS
    for kind, (base, path, okind, _) in AUDIT.items():
        keys = set(sm._KNOWN[kind]) | (set(sm._LOCAL_EXTRA) if kind == "business" else set())
        keys |= set(oracle_props[okind]) | ({"priceRange"} if okind == "org" else set())
        for key in sorted(keys - sm.NOT_CONTENT):
            yield kind, key


def test_n10_every_allowlist_kind_has_an_audit_baseline():
    assert set(AUDIT) == set(sm._KNOWN)
    assert {okind for _, _, okind, _ in AUDIT.values()} == set(_pool_oracle().PROPS)


@pytest.mark.parametrize("kind, key", list(_audit_cases()))
def test_n10_every_allowed_property_is_checked_or_needs_review(kind, key):
    base, path, _, base_valid = AUDIT[kind]
    vis = visible()
    oracle = _pool_oracle()
    for target in (base, copy.deepcopy(base)):
        text = json.dumps(dict(target, **{"@context": CTX}))
        v = sm.validate([text], copy.deepcopy(vis), [], R4_URL)[0]
        assert (v.verdict == "valid") == base_valid, (kind, v)      # the baseline itself is right
        break
    for value in ("Zq Offpage Value 77", 12345):
        doc = copy.deepcopy(base)
        node = doc
        for p in path:
            node = node[p]
        node[key] = value
        text = json.dumps(dict(doc, **{"@context": CTX}))
        v = sm.validate([text], copy.deepcopy(vis), [], R4_URL)[0]
        assert v.verdict != "valid", (kind, key, value, v)
        f = oracle.check_script(text, copy.deepcopy(vis), oracle.Ident(set(), [], R4_URL, False))
        assert f, (kind, key, value, "oracle valid")


# ------------------------------------------------------------------------------------- AEGIS X3 round 11
# Every listed @type is judged, top level and nested: the rules of every listed type apply, any listed type that is
# unknown or not allowed in that position is needs_review, a LocalBusiness type anywhere in the list brings the
# four-part floor, Product brings Product's requirements, and the verdict is the strictest across them.
N11_VIS = {"text": ["Acme Dental", "12 Main St", "Springfield", "IL", "62701", "Gentle Pet Shampoo", "Harborline",
                    "$$"],
           "images": [], "links": ["https://acme.test/"], "prices": [{"amount": "19.90", "currency": "USD"}],
           "reviews": [], "rating_summary": None, "faq": [{"question": "Open Sunday?", "answer": "No."}],
           "breadcrumb": [{"name": "Home", "href": "https://acme.test/"}]}
N11_ADDR = {"@type": "PostalAddress", "streetAddress": "12 Main St", "addressLocality": "Springfield",
            "addressRegion": "IL", "postalCode": "62701"}
N11_OFFER = {"@type": "Offer", "price": "19.90", "priceCurrency": "USD"}


def _n11(doc):
    vis = copy.deepcopy(N11_VIS)
    t = json.dumps(dict(doc, **{"@context": CTX}))
    v = sm.validate([t], vis, ["Acme Dental"], "https://acme.test/")[0]
    oracle = _pool_oracle()
    f = oracle.check_script(t, copy.deepcopy(vis), oracle.Ident({"Acme Dental"}, [], "https://acme.test/", False))
    return v, {(c, tuple(p)) for c, p in f}


@pytest.mark.parametrize("doc, want", [
    # n11_type_order_floor: Organization listed first no longer skips the local floor
    ({"@type": ["Dentist", "Organization"], "name": "Acme Dental"}, {("missing_required", ("address",))}),
    ({"@type": ["Organization", "Dentist"], "name": "Acme Dental"}, {("missing_required", ("address",))}),
    ({"@type": ["Organization", "Dentist"], "name": "Acme Dental",
      "address": {"@type": "PostalAddress", "streetAddress": "12 Main St"}},
     {("incomplete_address", ("address", p)) for p in ("addressLocality", "addressRegion", "postalCode")}),
    ({"@type": ["Corporation", "Plumber"], "name": "Acme Dental", "address": {"@type": "PostalAddress"}},
     {("incomplete_address", ("address", p)) for p in sm.ADDRESS_FLOOR}),
    # n11_multitype_unknown: a second type is judged, never ignored
    ({"@type": ["Dentist", "Product"], "name": "Acme Dental", "address": N11_ADDR},
     {("missing_required", ("offers|review|aggregateRating",))}),
])
def test_n11_every_listed_type_is_judged_invalid(doc, want):
    v, oracle = _n11(doc)
    assert v.verdict == "invalid" and {(f.code, f.path) for f in v.findings} == want and oracle == want


@pytest.mark.parametrize("doc, path", [
    ({"@type": ["Dentist", "Recipe"], "name": "Acme Dental", "address": N11_ADDR}, ("@type",)),
    ({"@type": "Dentist", "name": "Acme Dental", "address": dict(N11_ADDR, **{"@type": ["PostalAddress", "Recipe"]})},
     ("address", "@type")),
    ({"@type": "Product", "name": "Gentle Pet Shampoo", "offers": dict(N11_OFFER, **{"@type": ["Offer", "AggregateOffer"]})},
     ("offers", "@type")),
    ({"@type": "Product", "name": "Gentle Pet Shampoo", "offers": N11_OFFER,
      "brand": {"@type": ["Brand", "Recipe"], "name": "Harborline"}}, ("brand", "@type")),
    ({"@type": "FAQPage", "mainEntity": [{"@type": ["Question", "Recipe"], "name": "Open Sunday?",
                                          "acceptedAnswer": {"@type": "Answer", "text": "No."}}]}, ("mainEntity", 0, "@type")),
    ({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": "Open Sunday?",
                                          "acceptedAnswer": {"@type": ["Answer", "Recipe"], "text": "No."}}]},
     ("mainEntity", 0, "acceptedAnswer", "@type")),
    ({"@type": "BreadcrumbList", "itemListElement": [
        {"@type": ["ListItem", "Recipe"], "position": 1, "name": "Home", "item": "https://acme.test/"}]},
     ("itemListElement", 0, "@type")),
    ({"@type": ["BreadcrumbList", "Recipe"], "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Home", "item": "https://acme.test/"}]}, ("@type",)),
    ({"@type": ["Product", "Offer"], "name": "Gentle Pet Shampoo", "offers": N11_OFFER}, ("@type",)),  # not at top
])
def test_n11_an_unknown_or_misplaced_listed_type_needs_review(doc, path):
    v, oracle = _n11(doc)
    want = {("unknown_type", path)}
    assert (v.verdict, {(f.code, f.path) for f in v.findings}) == ("needs_review", want) and oracle == want
    single = json.loads(json.dumps(doc))             # the same node with its known type alone is valid
    node = single
    for p in path[:-1]:
        node = node[p]
    node["@type"] = node["@type"][0]                 # every case lists its known type first
    v, oracle = _n11(single)
    assert (v.verdict, v.findings) == ("valid", ()) and oracle == set()


def test_n11_a_property_must_be_allowed_by_at_least_one_listed_type():
    doc = {"@type": ["Dentist", "Product"], "name": "Acme Dental", "address": N11_ADDR, "offers": N11_OFFER}
    v, oracle = _n11(doc)                 # address (business) and offers (Product): each allowed by one type
    assert (v.verdict, v.findings) == ("valid", ()) and oracle == set()
    v, oracle = _n11(dict(doc, slogan="Smiles"))
    assert {(f.code, f.path) for f in v.findings} == {("unknown_property", ("slogan",))} == oracle


@pytest.mark.parametrize("ident", [{"x": 1}, True, ["#org"], 5, "", "  "])
def test_n11_an_id_that_is_not_non_empty_text_is_invalid(ident):
    for doc in ({"@type": "Dentist", "name": "Acme Dental", "address": N11_ADDR, "@id": ident},
                {"@type": "Product", "name": "Gentle Pet Shampoo", "offers": dict(N11_OFFER, **{"@id": ident})}):
        v, oracle = _n11(doc)
        path = ("@id",) if doc["@type"] == "Dentist" else ("offers", "@id")
        assert v.verdict == "invalid" and sm.Finding("invalid_value", path) in v.findings
        assert ("invalid_value", path) in oracle


def test_n11_an_empty_same_as_is_invalid():
    v, oracle = _n11({"@type": "Dentist", "name": "Acme Dental", "address": N11_ADDR, "sameAs": []})
    assert {(f.code, f.path) for f in v.findings} == {("invalid_value", ("sameAs",))} == oracle


@pytest.mark.parametrize("value, ok", [("$", True), ("$$", True), ("$$$$", True), ("$10-$50", True),
                                       ("USD 10-50", True), ("10-50 USD", True), ("$$$$$", False),
                                       ("5 stars", False), ("Top rated", False), ("10-50", False), ("4.8/5", False)])
def test_n11_a_price_range_is_a_price_range(value, ok):
    vis = copy.deepcopy(N11_VIS)
    vis["text"].append(value)
    t = json.dumps({"@context": CTX, "@type": "Dentist", "name": "Acme Dental", "address": N11_ADDR, "priceRange": value})
    v = sm.validate([t], vis, ["Acme Dental"], "https://acme.test/")[0]
    oracle = _pool_oracle()
    f = oracle.check_script(t, vis, oracle.Ident({"Acme Dental"}, [], "https://acme.test/", False))
    assert (v.verdict == "valid") == ok and (not f) == ok
    if not ok:
        assert v.findings == (sm.Finding("invalid_value", ("priceRange",)),)
    # generation: a client price range that is not one is refused, shown or not
    p = page(client={"business": biz(price_range=value)}, vis=visible(text=visible()["text"] + [value]))
    r = sm.run(p)
    assert ("priceRange" in r.blocks[0]) == ok
    assert (("Dentist", "priceRange", "invalid_client_value", None) in refusals(r)) == (not ok)


def test_n11_shown_rating_like_free_text_is_not_rating_markup():
    """Ruling: plain text shown on the page (a description, a brand, an FAQ answer) is not rating markup and may be
    written; only priceRange is held to a price-range form."""
    words = "Rated 5 stars by our customers"
    p = page(types=("Dentist", "FAQPage"), client={"faq": [{"question": FAQ[0]["question"], "answer": words}]},
             vis=visible(text=visible()["text"] + [words],
                         faq=[{"question": FAQ[0]["question"], "answer": words}]))
    r = sm.run(p)
    faq = [b for b in r.blocks if b["@type"] == "FAQPage"][0]
    assert faq["mainEntity"][0]["acceptedAnswer"]["text"] == words
    assert not [x for x in r.refusals if x.type == "FAQPage"]


# ------------------------------------------------------------------------------------- AEGIS X3 round 12
@pytest.mark.parametrize("n", [16, 17, 32])
def test_n12_an_over_long_type_list_is_unknown_for_both_readers(n):
    """n12_type_bound_oracle_laxer: an @type list longer than MAX_TYPES (16) is not read, by the agent or the oracle:
    unknown_type (needs_review); 16 types are read as usual."""
    for doc, path in (({"@type": ["Dentist"] * n, "name": "Acme Dental", "address": N11_ADDR}, ("@type",)),
                      ({"@type": "Product", "name": "Gentle Pet Shampoo",
                        "offers": dict(N11_OFFER, **{"@type": ["Offer"] * n})}, ("offers", "@type")),
                      ({"@type": "Dentist", "name": "Acme Dental",
                        "address": dict(N11_ADDR, **{"@type": ["PostalAddress"] * n})}, ("address", "@type"))):
        v, oracle = _n11(doc)
        if n <= sm.MAX_TYPES:
            assert (v.verdict, v.findings) == ("valid", ()) and oracle == set()
        else:
            assert v.verdict == "needs_review" and sm.Finding("unknown_type", path) in v.findings
            assert ("unknown_type", path) in oracle and not {c for c, _ in oracle} - _pool_oracle().SOFT
    assert sm.MAX_TYPES == 16


@pytest.mark.parametrize("value, ok", [("USD 10-50", True), ("10-50 EUR", True), ("CAD 10.50-20", True),
                                       ("MXN 100-500", True), ("GBP 5-9", True), ("$10-$50", True),
                                       ("$١٠-$٥٠", False), ("$１０-$50", False),
                                       ("QQQ 10-50", False), ("10-50 ABC", False), ("€10-€50", False),
                                       ("£10-50", False), ("$1,000-$2,000", False), ("$10 to $50", False)])
def test_n12_a_price_range_uses_ascii_digits_and_an_iso_4217_code(value, ok):
    assert {"USD", "CAD", "MXN", "EUR", "GBP"} <= sm.ISO_4217 and len(sm.ISO_4217) > 150
    assert bool(sm._PRICE_RANGE.fullmatch(value)) == ok
    assert _pool_oracle().price_range_ok(value) == ok


@pytest.mark.parametrize("ident", ["​", "⁠", "️", "­", " ​ ", "‎‏", "͏",
                                   "\U000e0041", "᠋"])
def test_n12_an_id_of_only_invisible_characters_is_empty(ident):
    v, oracle = _n11({"@type": "Dentist", "name": "Acme Dental", "address": N11_ADDR, "@id": ident})
    assert v.verdict == "invalid" and sm.Finding("invalid_value", ("@id",)) in v.findings
    assert ("invalid_value", ("@id",)) in oracle


def test_n12_a_visible_id_with_an_invisible_character_is_still_an_id():
    v, oracle = _n11({"@type": "Dentist", "name": "Acme Dental", "address": N11_ADDR, "@id": "#org​"})
    assert sm.Finding("invalid_value", ("@id",)) not in v.findings and ("invalid_value", ("@id",)) not in oracle


# ------------------------------------------------------------------------------------- AEGIS X3 round 13
# An @id counts only with a visible ASCII character (U+0021..U+007E) once surrounding whitespace is stripped; nothing
# invisible is listed one by one any more (n13_fff0_id: U+FFF0..U+FFF8 are default-ignorable and unassigned).
@pytest.mark.parametrize("ident", list("\ufff0\ufff1\ufff2\ufff3\ufff4\ufff5\ufff6\ufff7\ufff8") +
                         ["⠀", "￼", "́", "​", "­", "⠀⠀", " ́ ", "　",
                          # round 14: ASCII controls and DEL sit outside [!-~]
                          "\x00", "\x01", "\x1f", "\x7f"])
def test_n13_an_id_without_a_visible_ascii_character_is_invalid(ident):
    v, oracle = _n11({"@type": "Dentist", "name": "Acme Dental", "address": N11_ADDR, "@id": ident})
    assert v.verdict == "invalid" and sm.Finding("invalid_value", ("@id",)) in v.findings
    assert ("invalid_value", ("@id",)) in oracle


@pytest.mark.parametrize("ident", ["#acme", "https://acme.test/#org", "  #acme  ", "#"])
def test_n13_a_visible_id_is_valid(ident):
    v, oracle = _n11({"@type": "Dentist", "name": "Acme Dental", "address": N11_ADDR, "@id": ident})
    assert (v.verdict, v.findings) == ("valid", ()) and oracle == set()


@pytest.mark.parametrize("value, ok", [("XCG 10-50", True), ("10-50 XCG", True), ("$50-$10", False),
                                       ("USD 50-10", False), ("20.5-20.25 USD", False), ("$10-$10", True),
                                       ("$1.2.3-$4", False),
                                       # round 14: amounts compare as numbers, not as text or as floats
                                       ("$9-$10", True), ("$10-$9", False),
                                       ("$12345678901234567890-$12345678901234567891", True),
                                       ("$12345678901234567891-$12345678901234567890", False)])
def test_n13_price_range_codes_and_order(value, ok):
    assert "XCG" in sm.ISO_4217 and "XCG" in _pool_oracle().CURRENCIES
    assert bool(sm._PRICE_RANGE.fullmatch(value)) == ok
    assert _pool_oracle().price_range_ok(value) == ok
