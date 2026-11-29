"""
SEO-X3 — schema generator and validator (MVP spec v0.1). One job: write the JSON-LD a page supports from the client's
own structured data, and check JSON-LD a page already carries. Deterministic, standard library only, no network, no
clock; nothing is published from here (the blocks are a proposal that goes through SEO-X1's approval path).

Generation (``generate``). **Rating generation is OFF by default** (AEGIS X3 round 5): unless the caller passes
``generate_ratings=True``, no AggregateRating or Review is ever written: each one the client data holds for a
product is refused (``ratings_generation_off``), and a business's own rating and reviews are refused as
``self_serving_review`` whatever the flag (they are never written for a business); it stays off until a later review
signs it off. **With the flag on, stars are written only on a page with no business at all** (AEGIS X3 round 8,
lead ruling): when the client has business data, any existing node is business-ish (a business type, a type this
module does not know, or no readable type with a name or an @id), or an existing script cannot be read, every product
rating and review is refused (``rating_needs_person``; or the identity reason when ``_Identity.classify`` gives one):
in practice the flag writes ratings only on product pages with no client business and no business in the markup.
Every other type generates as described
below, and validation runs every rating check on existing markup either way. For each type the page template asks
for, in the order asked:
- Types with rules here: LocalBusiness and the subtypes in ``LOCAL_BUSINESS_TYPES``, Organization, Product (with its
  Offer, AggregateRating and Review), FAQPage and BreadcrumbList. Any other requested type is refused whole
  (``unsupported_type``); a type is never guessed.
- **A property is written only when its value is visibly on the page** (Google: do not mark up content that is not
  visible to readers). The visible content model is the only evidence. A text value is on the page when it equals one
  visible text run after NFKC and collapsing runs of ASCII space, tab, LF and CR (no other character counts as a
  space); a run equal only when letter case is ignored gives ``case_differs`` (not written; a person checks); a value
  shown only inside a longer run is not on the page (fail closed); a run holding a breakout or a character refused
  below (other than ASCII tab, LF and CR) is never evidence, while a run NFKC would change still counts after NFKC. A telephone is the same number when a run written only with
  ASCII digits, spaces and + ( ) . - holds the same ten North American digits, and what is written is that run's
  text exactly as shown, never the client's form; a client telephone with letters or other-script digits is
  ``invalid_client_value``. An image, logo, url or sameAs address must equal a visible image or link address exactly.
  An Offer needs a shown price with the same decimal amount and the same currency, and the price is written exactly
  as the page shows it ("49.9" stays "49.9"). A review (its stars on the scale
  the page shows: 5 unless the shown review names another ``bestRating``), an FAQ question with its answer, and the
  breadcrumb trail must each be shown whole; an AggregateRating is written only when the shown summary's scale is 5. Each value that is not shown is a refusal (``not_on_page``) naming the property
  (and ``ref``, its index in the client list, for sameAs, reviews and FAQ pairs).
- Required properties (our floor; see ADR 0017's dossier for which are Google's): LocalBusiness ``name`` and
  ``address`` (street, locality, region and postal code all shown; the country is added when shown); Organization
  ``name``; Product ``name`` plus at least one of ``offers``, ``review``, ``aggregateRating``; FAQPage at least one
  shown pair; BreadcrumbList the whole trail. A type missing one is not written: ``*`` / ``missing_required``.
- **Never review or rating markup on a LocalBusiness or Organization** (Google's self-serving review rule): when the
  client data holds a rating or reviews for the business they are refused (``self_serving_review``) even when shown,
  and a product that ``_Identity.classify`` calls the business (by the client's business name or any business name
  in the page's existing markup) gets no rating or review either (``self_serving_review``; ``business_unverified``
  when it matches a node of an unknown type).
- **When identity cannot be fully established, no rating is written** (AEGIS X3 rounds 4-5; with the flag on): if any
  existing script on the page cannot be read (unparseable, duplicate keys, a breakout, too deep or too large, a context
  object, a name in a form this module cannot read), a Product gets no AggregateRating and no Review
  (``identity_unverifiable``); a product that ``_Identity.classify`` calls unverified (a shared long word or two words
  in a row with the business, a match with an unknown node) gets none either (``business_unverified``). A client
  review whose author is the business (``_Identity.authored_by_business``) is refused (``self_serving_review``).
- **Every block is checked by ``validate`` before it is returned**, together with the page's existing scripts and the
  other new blocks, with the client's business name and the page URL; a block it does not call ``valid`` is not
  written (``*`` / ``failed_self_check``).
- **Never a fake rating or review.** A product rating is refused (``fake_rating``) when its value is outside 1..5, its
  count is below 1, its ``source`` is not exactly ``"customers"``, the page shows more reviews than it counts, or the
  page shows exactly its count of reviews and their mean, rounded half up to the rating's written decimals, is another
  value. A client review is refused (``fake_review``) when its ``source`` is not exactly ``"customer"`` or its stars
  are outside 1..5. A rating that passes the value, count and source tests but whose shown reviews' stars cannot all
  be read as numbers is refused (``cannot_verify``).
  Reviews shown on the page that are not in the client data are never written.
- A client value in the wrong format (a price that is not a plain decimal, a currency that is not three capital
  letters, a rating that is not a plain decimal, a review date that is not YYYY-MM-DD, a breadcrumb item other than the
  last without a link) is refused (``invalid_client_value``). A client text value that is empty, holds a control,
  format (invisible), surrogate, private-use, unassigned, line-separator or paragraph-separator character, any space
  but U+0020, or a listed invisible (``_INVISIBLES``: U+034F, variation selectors, U+2800, Hangul fillers, Khmer
  inherent vowels, Mongolian selectors), that NFKC would change, or that contains ``</script``, ``<!--`` or ``-->``
  (any case) is refused (``unsafe_text``): it is never written into markup. Blocks must be embedded only through
  ``serialize``, which escapes every "<", ">", "&", U+2028 and U+2029.
- A page whose content could not be read refuses every requested type that has rules here
  (``page_content_unavailable``); client data that could not be loaded refuses each of them
  (``client_data_unavailable``); a type whose client data is absent
  is refused (``no_client_data``). A LocalBusiness subtype (not LocalBusiness itself) asked for while the client's
  business type names another type is refused (``type_mismatch``).

Validation (``validate``): each existing script is parsed (duplicate keys, NaN and Infinity, and anything json cannot
read are ``unparseable_json``) and checked against the same rules: the context must be exactly ``https://schema.org``
or ``http://schema.org`` (a trailing slash allowed); required properties; value shapes (a price with no currency sign
and a "." decimal, a three-letter capital currency, ratings inside best/worst, positions 1..n in order, dates
YYYY-MM-DD); fake aggregate ratings; and every checked value against the visible page, recursively (what a rating
rates is checked like any Product). A script holding ``</script``, ``<!--``, ``-->``, U+2028 or U+2029 anywhere, raw
or escaped, is ``invalid`` (``script_breakout``) and nothing else is reported: the scan runs first, on the raw text
and on it with ``\\/`` and ``\\uXXXX`` escapes decoded, so it wins even when the script cannot be parsed or is too
deep. Self-serving (``invalid``, zero
tolerance): review or rating markup on a LocalBusiness or Organization; and any Review or AggregateRating, top-level
or nested, whose itemReviewed is the business: a listed business type (a list ``@type`` counts when any element is
one), the ``@id`` of a business object on the page, or the business's name. Identity is one function,
``_Identity`` (see its docstring), that generation and validation both call: business names and @ids come from the
client's business name and from every node of a ``BUSINESS_TYPES`` type at any depth (``@graph``, nested, ``brand``
and ``author`` included); @ids are resolved against the page URL and normalised (scheme and host lower-cased, default
port dropped, empty path "/"); a page URL of None or "" means a fragment-only @id also matches an absolute one with
the same fragment. The rated item ITSELF must not be the business: a Product carrying the business's name or @id
with a review or rating is self-serving, while a Product whose ``brand`` is the business may be rated. A rated item
whose own name or @id matches a node of a type in neither ``BUSINESS_TYPES`` nor ``KNOWN_OTHER_TYPES`` is
``business_unverified`` (``needs_review``, never ``valid``). ``BUSINESS_TYPES`` covers the schema.org LocalBusiness
families and Organization's other subtypes listed in the code; a business type outside that list is not recognised as
a business (its node is unknown, so a rated match is ``business_unverified``).
Since round 4, ``_Identity.classify`` (see its docstring for the order) also returns "unverifiable" when any script
on the page cannot be read, and "unverified" when the rated item has any type but ``Product`` (``["Product", X]`` is
not a plain product), when its @id has a business @id's host and fragment without matching it, or when its name shares
two consecutive words with a business or unknown name; every rating on such an item is ``needs_review``
(``identity_unverifiable`` / ``business_unverified``). @ids are compared after ``_norm_url`` (backslashes, dot
segments, IDN hosts to punycode, a trailing host dot, percent-encoded unreserved characters, case, default ports). A
Review written by the business (its author's own @id or exact name) is ``self_serving_review`` (``invalid``).
What a Review or AggregateRating rates must be a Product or the business: any other itemReviewed object is
``needs_review`` and a non-object one is ``invalid``. A Product needs at least one non-empty offers, review or
aggregateRating; an empty list there is ``invalid_value``. Rating consistency (AggregateRating): a review count above the rating
count is ``fake_rating``; the shown reviews must fit the review count, or the rating count when there is none (more
shown than counted, or all counted shown with another mean, is ``fake_rating``); the review count must be the shown review count, the rating count the shown rating count (the
shown review count when the page shows none), the bestRating the shown scale (5 when the page names none) and the
worstRating 1. Breadcrumbs must be the whole shown trail. Unknown types and properties, nested or not (an
AggregateOffer, say), are ``needs_review``, never ``invalid``: schema.org has far more than the rules here. A script
the checker cannot read without an error is ``needs_review`` (``unsupported_shape``); it never stops the page. A script nested deeper than ``MAX_DEPTH`` or holding more than ``MAX_NODES`` values is
``needs_review`` (``unsupported_shape``); nesting too deep for the JSON parser is ``unparseable_json``.
**No rating or review is ever ``valid`` on a page with a business** (AEGIS X3 round 8, lead ruling): with
``_Identity.business_page`` (the client's business, a business-ish node anywhere, or an unreadable script), every
AggregateRating or Review in a script that is not ``invalid`` (top-level, nested, untyped under aggregateRating,
review or reviews, or reached through itemReviewed; ``_rating_paths``) adds ``rating_needs_person``: proven
self-serving stays ``invalid``, anything else is ``needs_review`` at best; the name rules decide only which. ``valid``
rating markup is possible only on a page with no business at all.
Verdict: ``invalid`` when any hard finding, else ``needs_review`` when any review finding, else ``valid``.

Malformed input (a wrong type, an unknown key, a size over the bounds) raises ValueError and nothing else. The caller's
input is never changed; every block returned is a new object.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Optional

from urllib.parse import urljoin, urlsplit, urlunsplit

import nap

CONTEXT = "https://schema.org"
GOOD_CONTEXTS = frozenset({"https://schema.org", "https://schema.org/", "http://schema.org", "http://schema.org/"})
LOCAL_BUSINESS_TYPES = frozenset({"LocalBusiness", "Dentist", "Plumber", "HVACBusiness", "AutoRepair", "Restaurant",
                                  "InsuranceAgency", "LegalService", "HealthAndBeautyBusiness"})
ORGANIZATION_TYPES = LOCAL_BUSINESS_TYPES | {"Organization"}          # the business types generation writes
SUPPORTED_TYPES = ORGANIZATION_TYPES | {"Product", "FAQPage", "BreadcrumbList"}
# Every schema.org LocalBusiness and Organization subtype the validator and the identity rule recognise as a business
# (AEGIS X3 round 3): LocalBusiness and its subtype families (automotive, food, health and beauty, home and
# construction, legal, lodging, medical, sports, stores, ...), and Organization's other subtypes. A node of any type
# outside these and ``KNOWN_OTHER_TYPES`` is unknown: a rated item that matches one is ``business_unverified``.
LOCAL_BUSINESS_FAMILY = frozenset({
    "LocalBusiness", "AnimalShelter", "ArchiveOrganization", "AutomotiveBusiness", "AutoBodyShop", "AutoDealer",
    "AutoPartsStore", "AutoRental", "AutoRepair", "AutoWash", "GasStation", "MotorcycleDealer", "MotorcycleRepair",
    "ChildCare", "Dentist", "DryCleaningOrLaundry", "EmergencyService", "FireStation", "Hospital", "PoliceStation",
    "EmploymentAgency", "EntertainmentBusiness", "AdultEntertainment", "AmusementPark", "ArtGallery", "Casino",
    "ComedyClub", "MovieTheater", "NightClub", "FinancialService", "AccountingService", "AutomatedTeller",
    "BankOrCreditUnion", "InsuranceAgency", "FoodEstablishment", "Bakery", "BarOrPub", "Brewery", "CafeOrCoffeeShop",
    "Distillery", "FastFoodRestaurant", "IceCreamShop", "Restaurant", "Winery", "GovernmentOffice", "PostOffice",
    "HealthAndBeautyBusiness", "BeautySalon", "DaySpa", "HairSalon", "HealthClub", "NailSalon", "TattooParlor",
    "HomeAndConstructionBusiness", "Electrician", "GeneralContractor", "HVACBusiness", "HousePainter", "Locksmith",
    "MovingCompany", "Plumber", "RoofingContractor", "InternetCafe", "LegalService", "Attorney", "Notary", "Library",
    "LodgingBusiness", "BedAndBreakfast", "Campground", "Hostel", "Hotel", "Motel", "Resort", "VacationRental",
    "MedicalBusiness", "MedicalClinic", "Optician", "Pharmacy", "Physician", "ProfessionalService", "RadioStation",
    "RealEstateAgent", "RecyclingCenter", "SelfStorage", "ShoppingCenter", "SportsActivityLocation", "BowlingAlley",
    "ExerciseGym", "GolfCourse", "PublicSwimmingPool", "SkiResort", "SportsClub", "StadiumOrArena", "TennisComplex",
    "Store", "BikeStore", "BookStore", "ClothingStore", "ComputerStore", "ConvenienceStore", "DepartmentStore",
    "ElectronicsStore", "Florist", "FurnitureStore", "GardenStore", "GroceryStore", "HardwareStore", "HobbyShop",
    "HomeGoodsStore", "JewelryStore", "LiquorStore", "MensClothingStore", "MobilePhoneStore", "MovieRentalStore",
    "MusicStore", "OfficeEquipmentStore", "OutletStore", "PawnShop", "PetStore", "ShoeStore", "SportingGoodsStore",
    "TireShop", "ToyStore", "WholesaleStore", "TelevisionStation", "TouristInformationCenter", "TravelAgency"})
BUSINESS_TYPES = LOCAL_BUSINESS_FAMILY | frozenset({
    "Organization", "Airline", "Consortium", "Cooperative", "Corporation", "EducationalOrganization",
    "CollegeOrUniversity", "ElementarySchool", "HighSchool", "MiddleSchool", "Preschool", "School", "FundingScheme",
    "GovernmentOrganization", "LibrarySystem", "MedicalOrganization", "DiagnosticLab", "VeterinaryCare", "NGO",
    "NewsMediaOrganization", "OnlineBusiness", "OnlineStore", "PerformingGroup", "DanceGroup", "MusicGroup",
    "TheaterGroup", "PoliticalParty", "Project", "FundingAgency", "ResearchProject", "ResearchOrganization",
    "SearchRescueOrganization", "SportsOrganization", "SportsTeam", "WorkersUnion"})
KNOWN_OTHER_TYPES = frozenset({"Product", "Offer", "AggregateOffer", "Review", "AggregateRating", "Rating", "Person",
                               "Brand", "PostalAddress", "FAQPage", "Question", "Answer", "BreadcrumbList", "ListItem",
                               "WebPage", "WebSite", "ImageObject"})

REFUSAL_REASONS = frozenset({"not_on_page", "case_differs", "missing_required", "self_serving_review", "fake_rating",
                             "fake_review", "cannot_verify", "invalid_client_value", "unsafe_text", "unsupported_type",
                             "page_content_unavailable", "client_data_unavailable", "no_client_data",
                             "type_mismatch", "failed_self_check", "business_unverified", "identity_unverifiable",
                             "ratings_generation_off", "rating_needs_person"})
HARD_FINDINGS = frozenset({"unparseable_json", "bad_context", "missing_required", "invalid_value",
                           "self_serving_review", "not_on_page", "fake_rating", "script_breakout"})
REVIEW_FINDINGS = frozenset({"unknown_type", "unknown_property", "page_content_unavailable", "case_differs",
                             "value_needs_review", "unsupported_shape", "unsafe_text", "cannot_verify",
                             "business_unverified", "identity_unverifiable", "rating_needs_person"})
FAQ_ADVISORY = "faq_rich_results_limited_to_authoritative_government_and_health_sites"

# bounds: anything larger is malformed input (ValueError)
MAX_TYPES, MAX_ITEMS, MAX_TEXT, MAX_SCRIPTS, MAX_SCRIPT = 16, 5000, 10_000, 20, 100_000
MAX_DEPTH, MAX_NODES = 24, 20_000

PAGE_KEYS = frozenset({"page_id", "url", "requested_types", "content_status", "client_status", "client", "visible",
                       "existing_jsonld"})
CLIENT_KEYS = frozenset({"business", "product", "faq", "breadcrumb"})
BUSINESS_TEXT = ("type", "name", "street", "locality", "region", "postal_code", "country", "telephone", "url", "logo",
                 "price_range")
PRODUCT_TEXT = ("name", "description", "image", "sku", "brand", "price", "currency")
VISIBLE_KEYS = frozenset({"text", "images", "links", "prices", "reviews", "rating_summary", "faq", "breadcrumb"})

_PRICE = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_CURRENCY = re.compile(r"[A-Z]{3}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp", "Zs"})   # U+0020 itself is allowed
# invisible or blank characters outside those categories (AEGIS X3 round 1): combining grapheme joiner, variation
# selectors, braille blank, Hangul fillers, Khmer inherent vowels, Mongolian free variation selectors
_INVISIBLES = frozenset({"\u034f", "\u2800", "\u115f", "\u1160", "\u3164", "\uffa0", "\u17b4", "\u17b5"}
                        | {chr(c) for c in range(0xFE00, 0xFE10)} | {chr(c) for c in range(0xE0100, 0xE01F0)}
                        | {chr(c) for c in range(0x180B, 0x1810)})
_BREAKOUT = ("</script", "<!--", "-->")                 # would end or confuse an inline <script> block
_ASCII_SPACE = re.compile(r"[ \t\n\r]+")
_PHONE_TEXT = re.compile(r"[0-9+().\- ]+")


@dataclass(frozen=True)
class Refusal:
    type: str
    property: str        # "*" when the whole type is refused
    reason: str
    ref: Optional[int]   # index in the client list (sameAs, reviews, FAQ pairs), else None


@dataclass(frozen=True)
class Finding:
    code: str
    path: tuple          # keys and list indexes from the script's top object; () for the whole script


@dataclass(frozen=True)
class ScriptVerdict:
    index: int
    verdict: str         # "valid" / "invalid" / "needs_review"
    findings: tuple


@dataclass(frozen=True)
class PageResult:
    page_id: str
    blocks: tuple        # JSON-LD objects, each with "@context": "https://schema.org"; new objects every call
    refusals: tuple
    validation: tuple
    advisories: tuple


# ------------------------------------------------------------------------------------------------ input checks
def _fail(msg: str):
    raise ValueError(msg)


def _str(v, what: str, optional: bool = False, limit: int = MAX_TEXT) -> Optional[str]:
    if v is None and optional:
        return None
    if type(v) is not str or len(v) > limit:
        _fail(f"{what} must be text of at most {limit} characters")
    return v


def _int(v, what: str) -> int:
    if type(v) is not int or not -(10 ** 9) <= v <= 10 ** 9:
        _fail(f"{what} must be a whole number")
    return v


def _list(v, what: str, optional: bool = False) -> Optional[list]:
    if v is None and optional:
        return None
    if type(v) is not list or len(v) > MAX_ITEMS:
        _fail(f"{what} must be a list of at most {MAX_ITEMS} items")
    return v


def _obj(v, keys: frozenset, what: str, optional: bool = False) -> Optional[dict]:
    if v is None and optional:
        return None
    if type(v) is not dict:
        _fail(f"{what} must be an object")
    for k in v:
        if type(k) is not str or k not in keys:
            _fail(f"{what} has an unknown field")
    return v


def _read_review(r, what: str, with_source: bool) -> dict:
    """A client review (with ``source``) or a shown one (with an optional ``bestRating``, the scale it shows)."""
    keys = frozenset({"author", "ratingValue", "body", "datePublished"} | ({"source"} if with_source else {"bestRating"}))
    _obj(r, keys, what)
    out = {"author": _str(r.get("author"), what + " author"), "ratingValue": _str(r.get("ratingValue"), what + " rating"),
           "body": _str(r.get("body"), what + " body", optional=True),
           "datePublished": _str(r.get("datePublished"), what + " date", optional=True)}
    if with_source:
        out["source"] = _str(r.get("source"), what + " source", optional=True)
    else:
        out["bestRating"] = _str(r.get("bestRating"), what + " scale", optional=True)
    return out


def _read_rating(r, what: str, with_source: bool) -> Optional[dict]:
    """A client rating (with ``source``) or the shown summary (optional ``ratingCount`` and ``bestRating``)."""
    keys = frozenset({"ratingValue", "reviewCount"} | ({"source"} if with_source else {"ratingCount", "bestRating"}))
    if _obj(r, keys, what, optional=True) is None:
        return None
    out = {"ratingValue": _str(r.get("ratingValue"), what + " value"), "reviewCount": _int(r.get("reviewCount"),
                                                                                          what + " count")}
    if with_source:
        out["source"] = _str(r.get("source"), what + " source", optional=True)
    else:
        out["ratingCount"] = None if r.get("ratingCount") is None else _int(r.get("ratingCount"), what + " count")
        out["bestRating"] = _str(r.get("bestRating"), what + " scale", optional=True)
    return out


def _read_business(b) -> Optional[dict]:
    if _obj(b, frozenset(BUSINESS_TEXT) | {"same_as", "rating", "reviews"}, "the business", optional=True) is None:
        return None
    out = {k: _str(b.get(k), "business " + k, optional=True) for k in BUSINESS_TEXT}
    same = _list(b.get("same_as"), "business same_as", optional=True)
    out["same_as"] = None if same is None else [_str(u, "a sameAs address") for u in same]
    out["rating"] = _read_rating(b.get("rating"), "the business rating", True)
    revs = _list(b.get("reviews"), "business reviews", optional=True)
    out["reviews"] = None if revs is None else [_read_review(r, "a business review", True) for r in revs]
    return out


def _read_product(p) -> Optional[dict]:
    if _obj(p, frozenset(PRODUCT_TEXT) | {"rating", "reviews"}, "the product", optional=True) is None:
        return None
    out = {k: _str(p.get(k), "product " + k, optional=True) for k in PRODUCT_TEXT}
    out["rating"] = _read_rating(p.get("rating"), "the product rating", True)
    revs = _list(p.get("reviews"), "product reviews", optional=True)
    out["reviews"] = [] if revs is None else [_read_review(r, "a product review", True) for r in revs]
    return out


def _read_client(c) -> dict:
    _obj(c, CLIENT_KEYS, "the client data")
    faq = _list(c.get("faq"), "the FAQ", optional=True)
    crumbs = _list(c.get("breadcrumb"), "the breadcrumb", optional=True)
    return {
        "business": _read_business(c.get("business")),
        "product": _read_product(c.get("product")),
        "faq": None if faq is None else [
            {"question": _str(_obj(q, frozenset({"question", "answer"}), "an FAQ pair").get("question"), "a question"),
             "answer": _str(q.get("answer"), "an answer")} for q in faq],
        "breadcrumb": None if crumbs is None else [
            {"name": _str(_obj(x, frozenset({"name", "url"}), "a breadcrumb item").get("name"), "a breadcrumb name"),
             "url": _str(x.get("url"), "a breadcrumb url", optional=True)} for x in crumbs],
    }


def _read_visible(v) -> dict:
    _obj(v, VISIBLE_KEYS, "the visible content")
    out = {}
    for k in ("text", "images", "links"):
        out[k] = [_str(x, "a visible " + k + " entry") for x in (_list(v.get(k), "visible " + k, optional=True) or [])]
    out["prices"] = [{"amount": _str(_obj(x, frozenset({"amount", "currency"}), "a shown price").get("amount"),
                                     "a shown amount"),
                      "currency": _str(x.get("currency"), "a shown currency")}
                     for x in (_list(v.get("prices"), "visible prices", optional=True) or [])]
    out["reviews"] = [_read_review(r, "a shown review", False)
                      for r in (_list(v.get("reviews"), "visible reviews", optional=True) or [])]
    out["rating_summary"] = _read_rating(v.get("rating_summary"), "the shown rating summary", False)
    out["faq"] = [{"question": _str(_obj(q, frozenset({"question", "answer"}), "a shown FAQ pair").get("question"),
                                    "a shown question"), "answer": _str(q.get("answer"), "a shown answer")}
                  for q in (_list(v.get("faq"), "visible faq", optional=True) or [])]
    out["breadcrumb"] = [{"name": _str(_obj(x, frozenset({"name", "href"}), "a shown breadcrumb item").get("name"),
                                       "a shown breadcrumb name"),
                          "href": _str(x.get("href"), "a shown breadcrumb link", optional=True)}
                         for x in (_list(v.get("breadcrumb"), "visible breadcrumb", optional=True) or [])]
    return out


def _read_page(page) -> dict:
    _obj(page, PAGE_KEYS, "a page")
    missing = PAGE_KEYS - set(page)
    if missing:
        _fail("a page is missing " + ", ".join(sorted(missing)))
    types = _list(page["requested_types"], "requested_types")
    if len(types) > MAX_TYPES or len(set(_str(t, "a requested type", limit=64) for t in types)) != len(types):
        _fail(f"requested_types must be at most {MAX_TYPES} distinct type names")
    scripts = _list(page["existing_jsonld"], "existing_jsonld")
    if len(scripts) > MAX_SCRIPTS:
        _fail(f"at most {MAX_SCRIPTS} existing scripts")
    content_ok = _str(page["content_status"], "content_status", limit=64) == "ok"
    client_ok = _str(page["client_status"], "client_status", limit=64) == "ok"
    return {"page_id": _str(page["page_id"], "page_id", limit=256), "url": _str(page["url"], "url", limit=2048),
            "requested_types": list(types),
            "scripts": [_str(s, "an existing script", limit=MAX_SCRIPT) for s in scripts],
            # a status other than "ok" means that input is not read at all
            "visible": _read_visible(page["visible"]) if content_ok else None,
            "client": _read_client(page["client"]) if client_ok else None}


# ------------------------------------------------------------------------------------------------ the page evidence
def _norm(text: str) -> str:
    """NFKC, then runs of ASCII space, tab, LF and CR become one space (no other character is treated as a space)."""
    return _ASCII_SPACE.sub(" ", unicodedata.normalize("NFKC", text)).strip(" ")


def _bad_char(c: str, allow_ascii_space: bool) -> bool:
    if c == " " or (allow_ascii_space and c in "\t\n\r"):
        return False
    return unicodedata.category(c) in _UNSAFE_CATEGORIES or c in _INVISIBLES


def _breakout(text: str) -> bool:
    low = text.casefold()
    return any(b in low for b in _BREAKOUT) or "\u2028" in text or "\u2029" in text


def _unsafe(text: str) -> bool:
    """Never written: a control, format (invisible), surrogate, private-use, unassigned, line or paragraph separator,
    any space but U+0020 or a listed invisible; a value NFKC would change; or a script-tag breakout."""
    return any(_bad_char(c, False) for c in text) or unicodedata.normalize("NFKC", text) != text or _breakout(text)


def _phone_digits(text: str) -> Optional[str]:
    """Ten ASCII digits of a North American number written with only digits, spaces and + ( ) . -, else None."""
    if not _PHONE_TEXT.fullmatch(text):
        return None
    return nap.phone_key(text)


def _scale(text: Optional[str]) -> Optional[Decimal]:
    """The shown top of a rating scale: 5 when the page names none; None when it names one that cannot be read."""
    return Decimal(5) if text is None else _decimal(text)


class _Page:
    """What the reader sees, as lookup sets built once per page."""

    def __init__(self, vis: dict):
        # a run holding any character that is not shown as itself (or a breakout) is never evidence
        runs = [r for r in vis["text"] if not any(_bad_char(c, True) for c in r) and not _breakout(r)]
        self.runs = {_norm(r) for r in runs}
        self.folded = {_norm(r).casefold() for r in runs}
        self.phone_runs = {}          # ten digits -> the first run, as shown, that is only that phone number
        for r in runs:
            d = _phone_digits(_norm(r))
            if d is not None:
                self.phone_runs.setdefault(d, _norm(r))
        self.images, self.links = set(vis["images"]), set(vis["links"])
        self.prices = {(d, x["currency"]) for x in vis["prices"] for d in [_decimal(x["amount"])] if d is not None}
        self.price_text = {}             # (amount, currency) -> the first shown amount, exactly as shown
        for x in vis["prices"]:
            d = _decimal(x["amount"])
            if d is not None:
                self.price_text.setdefault((d, x["currency"]), x["amount"])
        self.reviews = vis["reviews"]
        self.shown_reviews = [(_norm(r["author"]), _decimal(r["ratingValue"]),
                               None if r["body"] is None else _norm(r["body"]), r["datePublished"],
                               _scale(r["bestRating"])) for r in vis["reviews"]]
        self.summary = vis["rating_summary"]
        self.faq = {(_norm(q["question"]), _norm(q["answer"])) for q in vis["faq"]}
        self.crumbs = [(_norm(x["name"]), x["href"]) for x in vis["breadcrumb"]]

    def text(self, value: str) -> str:
        """"ok", "case_differs" or "not_on_page"."""
        n = _norm(value)
        if n and n in self.runs:
            return "ok"
        return "case_differs" if n and n.casefold() in self.folded else "not_on_page"

    def phone(self, digits: str) -> Optional[str]:
        """The shown run that is exactly this number, as the page shows it, or None."""
        return self.phone_runs.get(digits)

    def review(self, author: str, stars: Decimal, body: Optional[str], date: Optional[str],
               best: Decimal = Decimal(5)) -> bool:
        """A shown review with this author, stars on the same scale, and the body and date when given."""
        a, b = _norm(author), None if body is None else _norm(body)
        return any(ra == a and rs == stars and rbest == best and (b is None or rb == b) and (date is None or rd == date)
                   for ra, rs, rb, rd, rbest in self.shown_reviews)

    def shown_stars(self) -> Optional[list]:
        """The stars of every shown review, or None when one cannot be read."""
        out = [_decimal(r["ratingValue"]) for r in self.reviews]
        return None if any(d is None for d in out) else out


def _decimal(text) -> Optional[Decimal]:
    if type(text) is not str or not text.isascii() or not _PRICE.fullmatch(text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:   # pragma: no cover - the pattern admits only plain decimals
        return None


def _places(text: str) -> int:
    return len(text.partition(".")[2])


def _rating_problem(value: Decimal, written: str, count: int, page: _Page, use_shown: bool,
                    worst: Decimal = Decimal(1), best: Decimal = Decimal(5)) -> Optional[str]:
    """None when the rating is honest; else "fake_rating" or "cannot_verify". The source rule is the caller's."""
    if not worst <= value <= best or count < 1:
        return "fake_rating"
    if not use_shown:
        return None
    stars = page.shown_stars()
    if stars is None:
        return "cannot_verify"
    if len(stars) > count:
        return "fake_rating"
    if stars and len(stars) == count:
        mean = (sum(stars) / Decimal(len(stars))).quantize(Decimal(1).scaleb(-_places(written)), rounding=ROUND_HALF_UP)
        if mean != value:
            return "fake_rating"
    return None


# ------------------------------------------------------------------------------------------------ generation
class _Out:
    def __init__(self, t: str):
        self.t, self.refusals = t, []

    def refuse(self, prop: str, reason: str, ref: Optional[int] = None) -> None:
        self.refusals.append(Refusal(self.t, prop, reason, ref))

    def text(self, value: Optional[str], prop: str, page: _Page) -> bool:
        """True when ``value`` may be written; otherwise the refusal is recorded (nothing for an absent value)."""
        if value is None:
            return False
        if _unsafe(value) or not _norm(value):
            self.refuse(prop, "unsafe_text")
            return False
        seen = page.text(value)
        if seen != "ok":
            self.refuse(prop, seen)
            return False
        return True

    def address(self, value: Optional[str], prop: str, pool: set) -> bool:
        if value is None:
            return False
        if _unsafe(value) or not value:
            self.refuse(prop, "unsafe_text")
            return False
        if value not in pool:
            self.refuse(prop, "not_on_page")
            return False
        return True


def _business_block(t: str, biz: Optional[dict], page: _Page):
    out = _Out(t)
    if biz is None:
        out.refuse("*", "no_client_data")
        return None, out.refusals
    if t in LOCAL_BUSINESS_TYPES - {"LocalBusiness"} and biz["type"] is not None and biz["type"] != t:
        out.refuse("*", "type_mismatch")
        return None, out.refusals
    block = {"@context": CONTEXT, "@type": t}
    ok = out.text(biz["name"], "name", page)
    if biz["name"] is None:
        out.refuse("name", "no_client_data")
    if ok:
        block["name"] = biz["name"]
    parts = (("streetAddress", "street"), ("addressLocality", "locality"), ("addressRegion", "region"),
             ("postalCode", "postal_code"))
    values = [biz[f] for _, f in parts]
    if t == "Organization" and all(v is None for v in values):
        has_address = False                  # an Organization with no address on file: nothing to write
    elif any(v is None for v in values):
        out.refuse("address", "no_client_data")
        has_address = False
    elif any(_unsafe(v) or not _norm(v) for v in values):
        out.refuse("address", "unsafe_text")
        has_address = False
    else:
        seen = [page.text(v) for v in values]
        has_address = all(s == "ok" for s in seen)
        if not has_address:
            out.refuse("address", "not_on_page" if "not_on_page" in seen else "case_differs")
    if has_address:
        addr = {"@type": "PostalAddress"}
        addr.update({p: biz[f] for p, f in parts})
        if out.text(biz["country"], "addressCountry", page):
            addr["addressCountry"] = biz["country"]
        block["address"] = addr
    tel = biz["telephone"]
    if tel is not None:
        digits = _phone_digits(tel)
        if _unsafe(tel):
            out.refuse("telephone", "unsafe_text")
        elif digits is None:                 # letters, other-script digits, not a North American number
            out.refuse("telephone", "invalid_client_value")
        elif page.phone(digits) is not None:
            # the digits say it is the same number; what is written is the text exactly as the page shows it
            block["telephone"] = page.phone(digits)
        else:
            out.refuse("telephone", "not_on_page")
    if out.address(biz["url"], "url", page.links):
        block["url"] = biz["url"]
    if out.address(biz["logo"], "logo", page.images):
        block["logo"] = biz["logo"]
    if t != "Organization" and out.text(biz["price_range"], "priceRange", page):
        block["priceRange"] = biz["price_range"]
    same = []
    for k, u in enumerate(biz["same_as"] or ()):
        if _unsafe(u) or not u:
            out.refuse("sameAs", "unsafe_text", k)
        elif u in page.links:
            same.append(u)
        else:
            out.refuse("sameAs", "not_on_page", k)
    if same:
        block["sameAs"] = same
    # Google's self-serving review rule: never, even when the reviews are on the page
    if biz["rating"] is not None:
        out.refuse("aggregateRating", "self_serving_review")
    if biz["reviews"]:
        out.refuse("review", "self_serving_review")
    if not ok or (t != "Organization" and not has_address):
        out.refuse("*", "missing_required")
        return None, out.refusals
    return block, out.refusals


def _product_block(p: Optional[dict], page: _Page, identity: Optional["_Identity"] = None,
                   generate_ratings: bool = False):
    out = _Out("Product")
    if p is None:
        out.refuse("*", "no_client_data")
        return None, out.refusals
    block = {"@context": CONTEXT, "@type": "Product"}
    if p["name"] is None:
        out.refuse("name", "no_client_data")
    named = out.text(p["name"], "name", page)
    if named:
        block["name"] = p["name"]
    for prop in ("description", "sku"):
        if out.text(p[prop], prop, page):
            block[prop] = p[prop]
    if out.address(p["image"], "image", page.images):
        block["image"] = p["image"]
    if out.text(p["brand"], "brand", page):
        block["brand"] = {"@type": "Brand", "name": p["brand"]}
    if p["price"] is not None or p["currency"] is not None:
        price = _decimal(p["price"])
        if price is None or p["currency"] is None or not _CURRENCY.fullmatch(p["currency"]):
            out.refuse("offers", "invalid_client_value")
        elif (price, p["currency"]) in page.prices:
            # the amount decides it is the same price; what is written is the amount exactly as the page shows it
            block["offers"] = {"@type": "Offer", "price": page.price_text[(price, p["currency"])],
                               "priceCurrency": p["currency"]}
        else:
            out.refuse("offers", "not_on_page")
    # the same identity rule as validation: a product that is the business gets no stars (AEGIS X3 rounds 2-3)
    who = "other" if identity is None else identity.classify({"@type": "Product", "name": p["name"]})
    own = who != "other"
    own_reason = WHO_FINDING.get(who)
    r = p["rating"]
    if not generate_ratings:              # AEGIS X3 round 5: rating generation is off until it is signed off
        own, own_reason = True, "ratings_generation_off"
    elif not own and (identity is None or identity.business_page):
        # AEGIS X3 round 8 (lead ruling): with a business on the page, no rating is ever written; a person decides
        own, own_reason = True, "rating_needs_person"
    if r is not None and own:
        out.refuse("aggregateRating", own_reason)
    elif r is not None:
        value = _decimal(r["ratingValue"])
        if value is None:
            out.refuse("aggregateRating", "invalid_client_value")
        else:
            problem = _rating_problem(value, r["ratingValue"], r["reviewCount"], page, True)
            if r["source"] != "customers":
                problem = "fake_rating"
            s = page.summary
            if problem is not None:
                out.refuse("aggregateRating", problem)
            elif s is not None and _decimal(s["ratingValue"]) == value and s["reviewCount"] == r["reviewCount"] \
                    and _scale(s["bestRating"]) == Decimal(5):      # written without a scale, so it must be 1..5
                block["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": r["ratingValue"],
                                            "reviewCount": r["reviewCount"]}
            else:
                out.refuse("aggregateRating", "not_on_page")
    reviews = []
    if own and p["reviews"]:
        out.refuse("review", own_reason)
    for k, rv in enumerate([] if own else p["reviews"]):
        stars = _decimal(rv["ratingValue"])
        texts = [rv["author"]] + [x for x in (rv["body"], rv["datePublished"]) if x is not None]
        if any(_unsafe(x) for x in texts) or not _norm(rv["author"]):
            out.refuse("review", "unsafe_text", k)
        elif stars is None or (rv["datePublished"] is not None and not _DATE.fullmatch(rv["datePublished"])):
            out.refuse("review", "invalid_client_value", k)
        elif rv["source"] != "customer" or not Decimal(1) <= stars <= Decimal(5):
            out.refuse("review", "fake_review", k)
        elif identity is not None and identity.authored_by_business({"name": rv["author"]}):
            out.refuse("review", "self_serving_review", k)          # the business reviewing its own product
        elif page.review(rv["author"], stars, rv["body"], rv["datePublished"]):
            item = {"@type": "Review", "author": {"@type": "Person", "name": rv["author"]},
                    "reviewRating": {"@type": "Rating", "ratingValue": rv["ratingValue"]}}
            if rv["body"] is not None:
                item["reviewBody"] = rv["body"]
            if rv["datePublished"] is not None:
                item["datePublished"] = rv["datePublished"]
            reviews.append(item)
        else:
            out.refuse("review", "not_on_page", k)
    if reviews:
        block["review"] = reviews
    if not named or not {"offers", "aggregateRating", "review"} & set(block):
        out.refuse("*", "missing_required")
        return None, out.refusals
    return block, out.refusals


def _faq_block(faq: Optional[list], page: _Page):
    out = _Out("FAQPage")
    if faq is None:
        out.refuse("*", "no_client_data")
        return None, out.refusals
    items = []
    for k, qa in enumerate(faq):
        q, a = qa["question"], qa["answer"]
        if _unsafe(q) or _unsafe(a) or not _norm(q) or not _norm(a):
            out.refuse("mainEntity", "unsafe_text", k)
        elif (_norm(q), _norm(a)) in page.faq:
            items.append({"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}})
        else:
            out.refuse("mainEntity", "not_on_page", k)
    if not items:
        out.refuse("*", "missing_required")
        return None, out.refusals
    return {"@context": CONTEXT, "@type": "FAQPage", "mainEntity": items}, out.refusals


def _breadcrumb_block(trail: Optional[list], page: _Page):
    out = _Out("BreadcrumbList")
    if trail is None:
        out.refuse("*", "no_client_data")
        return None, out.refusals
    if not trail or any(x["url"] is None for x in trail[:-1]):
        out.refuse("itemListElement", "invalid_client_value")
    elif any(_unsafe(x["name"]) or not _norm(x["name"]) or (x["url"] is not None and _unsafe(x["url"]))
             for x in trail):
        out.refuse("itemListElement", "unsafe_text")
    elif [(_norm(x["name"]), x["url"]) for x in trail] != page.crumbs:
        out.refuse("itemListElement", "not_on_page")
    else:
        items = []
        for k, x in enumerate(trail, 1):
            li = {"@type": "ListItem", "position": k, "name": x["name"]}
            if x["url"] is not None:
                li["item"] = x["url"]
            items.append(li)
        return {"@context": CONTEXT, "@type": "BreadcrumbList", "itemListElement": items}, out.refusals
    out.refuse("*", "missing_required")
    return None, out.refusals


def _existing_docs(scripts: list) -> list:
    """Each script parsed, or ``_UNREADABLE`` when it cannot be read (unparseable, duplicate keys, a breakout, too deep
    or too large): its names and @ids are unknown, so identity on the page cannot be fully established."""
    docs = []
    for text in scripts:
        try:
            decoded = _U_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text.replace("\\/", "/"))
            if _breakout(text) or _breakout(decoded):
                docs.append(_UNREADABLE)
                continue
            doc = _try_parse(text)
            if doc is None:
                docs.append(_UNREADABLE)
                continue
            _measure(doc)
            docs.append(doc)
        except Exception:                # never abort the page for one hostile script
            docs.append(_UNREADABLE)
    return docs


def _client_names(p: dict) -> list:
    biz = (p["client"] or {}).get("business")
    return [biz["name"]] if biz is not None and biz["name"] is not None else []


def _client_business(p: dict) -> bool:
    return (p["client"] or {}).get("business") is not None


_RATING_TYPES = frozenset({"AggregateRating", "Review"})
_RATING_KEYS = ("aggregateRating", "review", "reviews")


def _rating_paths(doc) -> list:
    """AEGIS X3 round 8: every rating or review in a document, at any depth: a node typed AggregateRating or Review,
    and every non-empty value (each item of a list) under aggregateRating, review or reviews, typed or not."""
    out, stack = set(), [(doc, ())]
    while stack:
        x, path = stack.pop()
        if type(x) is list:
            stack += [(v, path + (k,)) for k, v in enumerate(x)]
            continue
        if type(x) is not dict:
            continue
        if set(_types(x.get("@type")) or ()) & _RATING_TYPES:
            out.add(path)
        for key in _RATING_KEYS:
            v = x.get(key)
            if type(v) is list:
                out |= {path + (key, k) for k, e in enumerate(v) if e not in (None, "", [], {})}
            elif v not in (None, "", [], {}):
                out.add(path + (key,))
        stack += [(v, path + (k,)) for k, v in x.items()]
    return sorted(out, key=lambda p: json.dumps(list(p)))


def _generate(p: dict, generate_ratings: bool = False) -> tuple:
    blocks, refusals = [], []
    page = _Page(p["visible"]) if p["visible"] is not None else None
    try:
        identity = _Identity(_client_names(p), _existing_docs(p["scripts"]), p["url"] or None, _client_business(p))
    except Exception:
        identity = _Identity(_client_names(p), [], p["url"] or None, True)
    for t in p["requested_types"]:
        if t not in SUPPORTED_TYPES:
            refusals.append(Refusal(t, "*", "unsupported_type", None))
        elif page is None:
            refusals.append(Refusal(t, "*", "page_content_unavailable", None))
        elif p["client"] is None:
            refusals.append(Refusal(t, "*", "client_data_unavailable", None))
        else:
            c = p["client"]
            if t == "Product":
                block, refs = _product_block(c["product"], page, identity, generate_ratings)
            elif t == "FAQPage":
                block, refs = _faq_block(c["faq"], page)
            elif t == "BreadcrumbList":
                block, refs = _breadcrumb_block(c["breadcrumb"], page)
            else:
                block, refs = _business_block(t, c["business"], page)
            refusals += refs
            if block is not None:
                blocks.append(block)
    if blocks:
        # every block is checked by this module's own validator together with the page's existing scripts, as the
        # page will carry them, with the same names and page URL; a block it does not call valid is never written
        # (AEGIS X3 rounds 2-3)
        verdicts = _verdicts(list(p["scripts"]) + [json.dumps(b) for b in blocks], page, _client_names(p), p["url"],
                             _client_business(p))
        for b, v in zip(list(blocks), verdicts[len(p["scripts"]):]):
            if v.verdict != "valid":
                blocks.remove(b)
                refusals.append(Refusal(b["@type"], "*", "failed_self_check", None))
    refusals.sort(key=lambda r: (r.type, r.property, -1 if r.ref is None else r.ref, r.reason))
    return tuple(blocks), tuple(refusals)


# ------------------------------------------------------------------------------------------------ validation
_KNOWN = {
    "business": frozenset({"@context", "@type", "@id", "name", "legalName", "alternateName", "address", "telephone",
                           "url", "logo", "image", "sameAs", "description", "aggregateRating", "review"}),
    "Product": frozenset({"@type", "@id", "name", "description", "image", "sku", "brand", "offers",
                          "aggregateRating", "review"}),
    "Offer": frozenset({"@type", "price", "priceCurrency"}),
    "AggregateRating": frozenset({"@type", "ratingValue", "reviewCount", "ratingCount", "bestRating", "worstRating",
                                  "itemReviewed"}),
    "Review": frozenset({"@type", "author", "reviewRating", "reviewBody", "datePublished", "itemReviewed"}),
    "Rating": frozenset({"@type", "ratingValue", "bestRating", "worstRating"}),
    "Person": frozenset({"@type", "@id", "name"}),
    "Brand": frozenset({"@type", "@id", "name"}),
    "PostalAddress": frozenset({"@type", "streetAddress", "addressLocality", "addressRegion", "postalCode",
                                "addressCountry"}),
    "FAQPage": frozenset({"@context", "@type", "@id", "mainEntity"}),
    "Question": frozenset({"@type", "name", "acceptedAnswer"}),
    "Answer": frozenset({"@type", "text"}),
    "BreadcrumbList": frozenset({"@context", "@type", "@id", "itemListElement"}),
    "ListItem": frozenset({"@type", "position", "name", "item"}),
}


class _Shape(Exception):
    """The parsed script is deeper or larger than the bounds."""


def _parse(text: str):
    def pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key")
        return dict(items)

    def constant(_name):
        raise ValueError("NaN and Infinity are not JSON")

    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


def _measure(doc) -> None:
    stack, nodes = [(doc, 1)], 0
    while stack:
        x, depth = stack.pop()
        nodes += 1
        if depth > MAX_DEPTH or nodes > MAX_NODES:
            raise _Shape()
        if type(x) is dict:
            stack += [(v, depth + 1) for v in x.values()]
        elif type(x) is list:
            stack += [(v, depth + 1) for v in x]


def _number(v) -> tuple:
    """(Decimal, written form) for a JSON number or a plain decimal string, else (None, None)."""
    if type(v) is int:
        return Decimal(v), str(v)
    if type(v) is float:
        if not math.isfinite(v):
            return None, None
        return Decimal(repr(v)), repr(v)
    d = _decimal(v)
    return (d, v) if d is not None else (None, None)


def _types(v) -> Optional[tuple]:
    """``@type`` as a tuple of names: a string or a non-empty list of strings; None for anything else."""
    if type(v) is str:
        return (v,)
    if type(v) is list and 0 < len(v) <= MAX_TYPES and all(type(x) is str for x in v):
        return tuple(v)
    return None


def _name_key(name) -> Optional[str]:
    if type(name) is not str or not _norm(name):
        return None
    return _norm(name).casefold()


_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_PCT = re.compile(r"%([0-9A-Fa-f]{2})")


def _pct(text: str) -> str:
    """Percent-encoded unreserved characters decoded (RFC 3986 6.2.2.2); other escapes upper-cased."""
    def one(m):
        c = chr(int(m.group(1), 16))
        return c if c in _UNRESERVED else "%" + m.group(1).upper()
    return _PCT.sub(one, text)


def _remove_dot_segments(path: str) -> str:
    """RFC 3986 section 5.2.4."""
    out, rest = [], path
    while rest:
        if rest.startswith("../"):
            rest = rest[3:]
        elif rest.startswith("./"):
            rest = rest[2:]
        elif rest.startswith("/./"):
            rest = rest[2:]
        elif rest == "/.":
            rest = "/"
        elif rest.startswith("/../"):
            rest = rest[3:]
            if out:
                out.pop()
        elif rest == "/..":
            rest = "/"
            if out:
                out.pop()
        elif rest in (".", ".."):
            rest = ""
        else:
            k = rest.find("/", 1)
            seg, rest = (rest, "") if k < 0 else (rest[:k], rest[k:])
            out.append(seg)
    return "".join(out)


def _norm_url(url: str) -> str:
    """One form for one address (AEGIS X3 rounds 3-4): a backslash read as "/", as browsers do; scheme lower-cased;
    host lower-cased, without a trailing dot, and an IDN host in punycode; the default port (:443 for https, :80 for
    http) dropped; dot segments removed; percent-encoded unreserved characters decoded in path, query and fragment;
    an empty path made "/". An address without a scheme and host is only percent- and dot-normalised; an address
    that cannot be read stays as written."""
    url = url.replace("\\", "/")
    try:
        parts = urlsplit(url)
        if not parts.scheme or not parts.netloc:
            return urlunsplit(("", "", _remove_dot_segments(_pct(parts.path)), _pct(parts.query), _pct(parts.fragment)))
        scheme, host, port = parts.scheme.lower(), (parts.hostname or "").rstrip("."), parts.port
        try:
            host = host.encode("idna").decode("ascii")
        except (UnicodeError, ValueError):
            pass
    except ValueError:
        return url
    netloc = host.lower() + ("" if port is None or (scheme, port) in (("https", 443), ("http", 80)) else f":{port}")
    if "@" in parts.netloc:
        netloc = parts.netloc.rpartition("@")[0] + "@" + netloc
    return urlunsplit((scheme, netloc, _remove_dot_segments(_pct(parts.path)) or "/", _pct(parts.query),
                       _pct(parts.fragment)))


def _host_fragment(url: str) -> Optional[tuple]:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return (parts.netloc, parts.fragment) if parts.netloc and parts.fragment else None


NAME_FIELDS = ("name", "legalName", "alternateName")
_CORPORATE = frozenset({"inc", "llc", "ltd", "co", "corp", "company", "group", "the"})
STOPWORDS = _CORPORATE | frozenset({"and", "for", "with", "from", "your", "our", "this", "that", "https", "http",
                                    "www", "test"})


class _Unreadable(Exception):
    """A name-ish field in a form this module cannot read."""


def _read_names(value) -> list:
    """Every name a JSON-LD name-ish value holds: a string, a list of strings, {"@value": ...}, a list of @value
    objects, or a language map ({"en": "...", "es": [...]}); anything else raises ``_Unreadable``."""
    if value is None:
        return []
    if type(value) is str:
        return [value]
    if type(value) is list:
        out = []
        for v in value:
            out += _read_names(v) if type(v) is not list else _bad_name()
        return out
    if type(value) is dict:
        if "@value" in value:
            if type(value["@value"]) is not str or set(value) - {"@value", "@language", "@direction", "@type"}:
                _bad_name()
            return [value["@value"]]
        out = []
        for lang, v in value.items():           # a language map: every value a string or a list of strings
            if type(lang) is not str or lang.startswith("@") or not (type(v) is str or (
                    type(v) is list and all(type(x) is str for x in v))):
                _bad_name()
            out += [v] if type(v) is str else list(v)
        return out
    return _bad_name()


def _bad_name():
    raise _Unreadable()


_ASCII_PUNCT = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def _nonascii(text) -> bool:
    """AEGIS X3 round 7 (lead decision): identity is compared in ASCII only. A name holding ANY character above
    U+007F after NFKC (an accent, a mark, a dotless i, a small capital, a stroke letter, a Unicode hyphen or dot,
    another script) is not compared: with a business on the page it is ``business_unverified`` (a person checks)."""
    return type(text) is str and any(ord(c) > 127 for c in unicodedata.normalize("NFKC", text))


def _raw_word_forms(name) -> list:
    """An ASCII name's words two ways, corporate words kept: every ASCII punctuation mark a word break, and every one
    removed ("Gr-oup" is "group"). Empty for a name that is not ASCII after NFKC."""
    if type(name) is not str or _nonascii(name):
        return []
    text = unicodedata.normalize("NFKC", name).lower()
    out = []
    for joiner in (" ", ""):
        words = "".join(joiner if c in _ASCII_PUNCT else c for c in text).split()
        if words:
            out.append(words)
    return out


def _word_forms(name) -> list:
    """``_raw_word_forms`` with corporate words (inc, llc, ltd, co, corp, company, group, the) dropped after splitting,
    or the full word list when nothing else is left ("The Company Inc")."""
    return [[w for w in words if w not in _CORPORATE] or words for words in _raw_word_forms(name)]


def _unglued(text: str) -> set:
    """AEGIS X3 round 8: a glued name with corporate words stripped from either end, as often as they appear, in every
    order ("hollislawgroup" is also "hollislaw", "thedesertskydental" is also "desertskydental", "colabinc" is also
    "colab" and "lab"); at least three characters always stay."""
    out, edge = {text}, {text}
    while edge:
        nxt = set()
        for t in edge:
            for c in _CORPORATE:
                if len(t) - len(c) >= 3:
                    nxt |= {t[len(c):]} if t.startswith(c) else set()
                    nxt |= {t[:-len(c)]} if t.endswith(c) else set()
        edge = nxt - out
        out |= nxt
    return out


def _biz_key(name) -> Optional[str]:
    forms = _word_forms(name)
    return " ".join(forms[0]) if forms else None


def _keys(name) -> set:
    """A name's keys, in both word forms: spaced, and with the spaces removed ("DesertSky" = "Desert Sky"); the
    unspaced key also with corporate words stripped from the ends of the glued form (round 8, ``_unglued``)."""
    out = set()
    for words in _word_forms(name):
        out |= {" ".join(words)} | _unglued("".join(words))
    for words in _raw_word_forms(name):
        out |= _unglued("".join(words))
    return out - {""}


def _tokens(name) -> list:
    return [tuple(w) for w in _word_forms(name)]


def _words_of(text, least: int) -> set:
    return {w for words in _word_forms(text) for w in words
            if len(w) >= least and w.isalnum() and any(c.isalpha() for c in w) and w not in STOPWORDS}


def _long_words(text) -> set:
    """Every word of four characters or more (letters and digits, at least one letter: "Studio54", not a ZIP code) in
    a string, stopwords aside."""
    return _words_of(text, 4)


def _name_words(name) -> set:
    """The words a business NAME adds to the word net: its long words; and, when it has at most one long word that is
    not a corporate word ("ABC Dental", "ABC Co"), also its words of two characters or more; for a name made only of
    corporate words ("The Company Inc"), all of its words."""
    long = _long_words(name)
    if len(long) > 1:
        return long
    return long | _words_of(name, 2)


def _corporate_only_words(name) -> set:
    """The words of a business name made only of corporate words ("The Company Inc"), else nothing."""
    forms = _word_forms(name)
    if forms and all(w in _CORPORATE for w in forms[0]):
        return {w for words in forms for w in words if len(w) >= 2}
    return set()


def _shares_run(a: tuple, b: tuple) -> bool:
    """Two names share a run of two or more consecutive words."""
    pairs = {a[k:k + 2] for k in range(len(a) - 1)}
    return any(b[k:k + 2] in pairs for k in range(len(b) - 1))


def _node_strings(node) -> list:
    """Every string value anywhere in a node (keys starting with "@" aside, "@id" kept)."""
    out, stack = [], [node]
    while stack:
        x = stack.pop()
        if type(x) is dict:
            for k, v in x.items():
                if not (type(k) is str and k.startswith("@") and k != "@id"):
                    stack.append(v)
        elif type(x) is list:
            stack += x
        elif type(x) is str:
            out.append(x)
    return out


_UNREADABLE = object()                  # an existing script whose content the identity rule cannot read
PRODUCT_TYPES = frozenset({"Product"})  # a rated item is a plain product only when every one of its types is here


class _Identity:
    """THE identity rule, the one function generation and validation both call (AEGIS X3 rounds 3-4). The rule since
    round 4: **when identity cannot be fully established, no rating is written and any rating needs review.**

    Business-ish nodes: every node at any depth of any readable script on the page (``@graph``, nested, ``brand`` and
    ``author`` included) whose type is a business type (``BUSINESS_TYPES``), plus the client's business name; nodes of a
    type in neither ``BUSINESS_TYPES`` nor ``KNOWN_OTHER_TYPES`` are kept apart as unknown. @ids are resolved against
    the page URL and normalised (``_norm_url``); with no page URL (None or ""), a fragment-only @id also matches an
    absolute one with the same fragment.

    Names (AEGIS X3 round 5) are read from ``name``, ``legalName`` and ``alternateName`` in every JSON-LD form: a
    string, a list of strings, {"@value": ...}, a list of @value objects, or a language map; any other form makes the
    page unverifiable. Names are compared in ASCII only (AEGIS X3 round 7): ``_keys`` lower-cases an ASCII name, reads it
    two ways (every ASCII punctuation mark a word break, and every one removed), drops corporate words after splitting
    (keeping the full name when nothing else is left), and keys it spaced and unspaced. A node with a name or @id whose type is missing,
    empty, unreadable or not a known type is unknown; a context object anywhere makes the page unverifiable (it could
    alias @type, name or @id). Every string of a business or unknown node feeds the word net.

    ``classify`` judges a rated item by ITSELF, in this order:
    - "self": it has a business type, or its own @id is a business @id, or one of its names has a business name's key;
    - "unverifiable": an existing script on the page could not be read (unparseable, duplicate keys, a breakout, too
      deep or too large, a context object, a name-ish field in another form), so names or @ids may be hidden;
    - "unverified": its own name is in a form that cannot be read; any of its types is not ``Product``; or its own @id
      or name matches an unknown node; or its @id has the host and fragment of a business or unknown @id without
      matching it; or, when the page or client has a business, any of its names, any string of a business-ish node or
      the client's name holds a character above U+007F after NFKC (``_nonascii``); or one of its names has the key of
      any string of a business-ish node, or shares a word of the word net (words of four or more letters and digits
      with a letter, ``STOPWORDS`` aside, from every such string; and every word of two or more characters of a
      business name that has no longer word) or a run of two words with any such string or the client's name;
    - "other": none of these. A Product whose brand is the business is not the business (own-brand products may be
      rated), as long as its own name shares no long word or two-word run with the business's strings.

    ``authored_by_business`` says whether a review's author is the business (by its own @id or exact name).

    ``business_page`` (round 8): the client has business data, any node is business-ish, or the page cannot be fully
    read. With it, no rating is valid or written; ``classify`` then only decides invalid (self) vs needs_review.
    Known limits of ``classify`` (round 8, disclosed): ASCII look-alikes and leetspeak ("D3sert", "Surnrnit"),
    abbreviations ("DSD", "Dntl"), plurals, typos, split words, domain names, camelCase inside a longer name and "and"
    for "&" reach "other"; they are safe because every such rating is ``rating_needs_person`` on a business page."""

    def __init__(self, names, docs, base_url: Optional[str] = None, client_business: bool = False):
        self.base = _norm_url(base_url) if base_url else None
        self.names = set().union(*(_keys(n) for n in names)) if names else set()
        self.ids, self.fragments, self.unknown_names, self.unknown_ids = set(), set(), set(), set()
        self.unreadable = any(d is _UNREADABLE for d in docs)
        self.raw_names = [n for n in names if type(n) is str]
        self.strings = list(self.raw_names)    # every string of every business-ish node, and the client's names
        self.has_business = bool(self.raw_names)
        # AEGIS X3 round 8 (lead ruling): a business is on the page when the client has business data, any node is
        # business-ish (a business type, any type this module does not know, or no readable type with a name or an
        # @id), or a script cannot be read (a business may be hidden in it)
        self.business_page = self.has_business or client_business
        stack = [d for d in docs if d is not None and d is not _UNREADABLE]
        while stack:
            x = stack.pop()
            if type(x) is list:
                stack += x
                continue
            if type(x) is not dict:
                continue
            if "@context" in x and type(x["@context"]) is not str:
                self.unreadable = True           # a context object can alias @type, name or @id: not read here
            raw_type = x.get("@type")
            ts = set(_types(raw_type) or ())
            ident = x.get("@id") if type(x.get("@id")) is str and x["@id"] else None
            try:
                found = [n for f in NAME_FIELDS for n in _read_names(x.get(f))]
            except _Unreadable:
                self.unreadable = True           # a name in a form this module cannot read: identity not established
                found = []
            business = bool(ts & BUSINESS_TYPES)
            # a node whose type is missing, empty, unreadable or not a known non-business type is unknown
            unknown = not business and (ts - KNOWN_OTHER_TYPES or (not ts and (found or ident is not None)))
            if raw_type is not None and _types(raw_type) is None:
                unknown = not business
            if business or unknown:
                self.business_page = True
                names_to, ids_to = (self.names, self.ids) if business else (self.unknown_names, self.unknown_ids)
                for n in found:
                    names_to |= _keys(n)
                    self.raw_names.append(n)
                if ident is not None:
                    ids_to.add(self.resolve(ident))
                    if business:
                        self.fragments.add(self.fragment(ident))
                self.has_business = self.has_business or business or bool(found) or ident is not None
                self.strings += _node_strings(x)   # every string of a business-ish node feeds the nets
            stack += list(x.values())
        self.fragments.discard(None)
        self.host_fragments = {hf for hf in map(_host_fragment, self.ids | self.unknown_ids) if hf}
        self.words = set().union(*map(_long_words, self.strings)) if self.strings else set()
        self.corporate_words = set()
        for n in self.raw_names:                   # short business names: their short words count too
            self.words |= _name_words(n)
            self.corporate_words |= _corporate_only_words(n)
        self.string_keys = set().union(*map(_keys, self.strings)) if self.strings else set()
        self.name_tokens = [t for n in self.strings for t in _tokens(n)]
        self.nonascii = any(_nonascii(s) for s in self.strings)
        self.business_page = self.business_page or self.unreadable

    def resolve(self, ident: str) -> str:
        if self.base is None:
            return _norm_url(ident)
        try:
            return _norm_url(urljoin(self.base, ident.replace("\\", "/")))
        except ValueError:
            return ident

    @staticmethod
    def fragment(ident: str) -> Optional[str]:
        return _pct(ident.partition("#")[2]) or None if "#" in ident else None

    def _same(self, ident, ids: set) -> bool:
        if type(ident) is not str or not ident:
            return False
        if self.resolve(ident) in ids:
            return True
        # no page URL to resolve against: "#org" and ".../#org" are taken as one node (fails toward self-serving)
        return ids is self.ids and self.base is None and self.fragment(ident) in self.fragments and (
            ident.startswith("#") or any(i.startswith("#") for i in self.ids))

    def classify(self, obj: dict) -> str:
        ts = set(_types(obj.get("@type")) or ())
        ident = obj.get("@id")
        try:
            names = [n for f in NAME_FIELDS for n in _read_names(obj.get(f))]
        except _Unreadable:
            names, unread = [], True
        else:
            unread = False
        keys = set().union(*(_keys(n) for n in names)) if names else set()
        if ts & BUSINESS_TYPES or self._same(ident, self.ids) or keys & self.names:
            return "self"
        if self.unreadable:
            return "unverifiable"
        if unread or ts - PRODUCT_TYPES or self._same(ident, self.unknown_ids) or keys & self.unknown_names:
            return "unverified"
        if self.has_business and (self.nonascii or any(_nonascii(n) for n in names)):
            return "unverified"           # identity is compared in ASCII only: anything else goes to a person
        if type(ident) is str and ident and _host_fragment(self.resolve(ident)) in self.host_fragments:
            return "unverified"           # the business's host and fragment, another path: a person checks
        if keys & self.string_keys:       # the same as any string of a business-ish node
            return "unverified"
        for n in names:                   # any shared word of the net, or two shared words in a row
            if _words_of(n, 2) & self.words or any(_shares_run(t, b) for t in _tokens(n) for b in self.name_tokens) \
                    or {w for f in _raw_word_forms(n) for w in f} & self.corporate_words:
                return "unverified"
        return "other"

    def authored_by_business(self, author) -> bool:
        if type(author) is not dict:
            return False
        try:
            names = _read_names(author.get("name"))
        except _Unreadable:
            return True                   # cannot tell who wrote it: fails toward self-serving
        return self._same(author.get("@id"), self.ids) or any(_keys(n) & self.names for n in names)


WHO_FINDING = {"self": "self_serving_review", "unverified": "business_unverified",
               "unverifiable": "identity_unverifiable"}


class _Validator:
    def __init__(self, page: Optional[_Page], identity: _Identity):
        self.page, self.identity, self.found = page, identity, []

    def note(self, code: str, path: tuple) -> None:
        self.found.append(Finding(code, path))

    def known(self, obj: dict, kind: str, path: tuple, extra: frozenset = frozenset()) -> None:
        for k in obj:
            if k not in _KNOWN[kind] | extra:
                self.note("unknown_property", path + (k,))

    def type_ok(self, obj: dict, allowed: frozenset, path: tuple) -> bool:
        """False when the object names no type the rules here expect: ``unknown_type`` (a person checks; it is never
        ``invalid`` for a type the rules do not know, such as an AggregateOffer) and its own checks are skipped."""
        if "@type" not in obj:
            self.note("value_needs_review", path + ("@type",))
            return True
        if not set(_types(obj["@type"]) or ()) & allowed:
            self.note("unknown_type", path + ("@type",))
            return False
        return True

    def good_text(self, obj, key, path: tuple, required: bool = False) -> Optional[str]:
        """The value when it is usable text; findings for a missing, malformed or unsafe value."""
        if key not in obj:
            if required:
                self.note("missing_required", path + (key,))
            return None
        v = obj[key]
        if type(v) is not str or not _norm(v):
            self.note("invalid_value", path + (key,))
            return None
        if _unsafe(v):
            self.note("unsafe_text", path + (key,))
            return None
        return v

    def shown_text(self, obj: dict, key: str, path: tuple, required: bool = False) -> None:
        v = self.good_text(obj, key, path, required)
        if v is not None and self.page is not None:
            seen = self.page.text(v)
            if seen != "ok":
                self.note(seen, path + (key,))

    def shown_address(self, obj, key, pool_name: str, path: tuple) -> None:
        v = obj[key]
        if type(v) is not str or not v:
            self.note("invalid_value", path + (key,))
        elif _unsafe(v):
            self.note("unsafe_text", path + (key,))
        elif self.page is not None and v not in getattr(self.page, pool_name):
            self.note("not_on_page", path + (key,))

    def bounds(self, obj: dict, path: tuple) -> tuple:
        best, worst, ok = Decimal(5), Decimal(1), True
        for key in ("bestRating", "worstRating"):
            if key in obj:
                d, _ = _number(obj[key])
                if d is None:
                    self.note("invalid_value", path + (key,))
                    ok = False
                elif key == "bestRating":
                    best = d
                else:
                    worst = d
        return ok, best, worst

    def subject(self, item, path: tuple) -> str:
        """What a Review or AggregateRating rates: "self" (the business: self-serving, nothing else is checked),
        "product" (checked like any Product, every value against the page) or "other"."""
        if type(item) is not dict:
            self.note("invalid_value", path)              # a bare reference: what is rated is unknown
            return "other"
        who = self.identity.classify(item)
        if who != "other":                   # self-serving, or identity not established: never valid
            self.note(WHO_FINDING[who], path)
            return "self"
        if "Product" in (_types(item.get("@type")) or ()):
            self.product(item, path, as_item=True)
            return "product"
        # anything else could be the business under another name (an unlisted Organization subtype, an @id this
        # page does not define): a person checks, it is never "valid"
        self.note("unknown_type", path + ("@type",))
        return "other"

    # -------------------------------------------------------------------------------------------- per type
    def business(self, obj: dict, t: str) -> None:
        local = t in LOCAL_BUSINESS_FAMILY           # address and price range belong to a local business
        self.known(obj, "business", (), frozenset({"priceRange"}) if local else frozenset())
        self.shown_text(obj, "name", (), required=True)
        if "address" in obj:
            a = obj["address"]
            if type(a) is not dict:
                self.note("invalid_value", ("address",))
            elif self.type_ok(a, frozenset({"PostalAddress"}), ("address",)):
                self.known(a, "PostalAddress", ("address",))
                for part in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry"):
                    self.shown_text(a, part, ("address",))
        elif local:
            self.note("missing_required", ("address",))
        if "telephone" in obj:
            v = obj["telephone"]
            digits = _phone_digits(v) if type(v) is str else None
            if digits is None:                 # letters, other-script digits, not a North American number
                self.note("invalid_value", ("telephone",))
            elif self.page is not None and self.page.phone(digits) is None:
                self.note("not_on_page", ("telephone",))
        for key, pool in (("url", "links"), ("logo", "images"), ("image", "images")):
            if key in obj:
                self.shown_address(obj, key, pool, ())
        self.shown_text(obj, "description", ())
        if local:
            self.shown_text(obj, "priceRange", ())
        if "sameAs" in obj:
            same = obj["sameAs"]
            if type(same) is list:
                for k in range(len(same)):
                    self.shown_address(same, k, "links", ("sameAs",))
            else:
                self.shown_address(obj, "sameAs", "links", ())
        for key in ("aggregateRating", "review"):
            if key in obj:                   # Google's self-serving review rule
                self.note("self_serving_review", (key,))

    def offer(self, o, path: tuple) -> None:
        if type(o) is not dict:
            self.note("invalid_value", path)
            return
        if not self.type_ok(o, frozenset({"Offer"}), path):
            return
        self.known(o, "Offer", path)
        price = currency = None
        if "price" not in o:
            self.note("missing_required", path + ("price",))
        else:
            price, _ = _number(o["price"])
            if price is None:
                self.note("invalid_value", path + ("price",))
        if "priceCurrency" not in o:
            self.note("missing_required", path + ("priceCurrency",))
        elif type(o["priceCurrency"]) is not str or not _CURRENCY.fullmatch(o["priceCurrency"]):
            self.note("invalid_value", path + ("priceCurrency",))
        else:
            currency = o["priceCurrency"]
        if price is not None and currency is not None and self.page is not None \
                and (price, currency) not in self.page.prices:
            self.note("not_on_page", path + ("price",))

    def aggregate(self, o, path: tuple, top: bool = False) -> None:
        if type(o) is not dict:
            self.note("invalid_value", path)
            return
        if not self.type_ok(o, frozenset({"AggregateRating"}), path):
            return
        if "itemReviewed" in o:
            if self.subject(o["itemReviewed"], path + ("itemReviewed",)) == "self":
                return
        elif top:
            self.note("missing_required", path + ("itemReviewed",))
        self.known(o, "AggregateRating", path, frozenset({"@context"}) if top else frozenset())
        ok, best, worst = self.bounds(o, path)
        value = written = None
        if "ratingValue" not in o:
            self.note("missing_required", path + ("ratingValue",))
            ok = False
        else:
            value, written = _number(o["ratingValue"])
            if value is None:
                self.note("invalid_value", path + ("ratingValue",))
                ok = False
        counts = {}
        for key in ("reviewCount", "ratingCount"):
            if key in o:
                v = o[key]
                if type(v) is int and v >= 0:
                    counts[key] = v
                elif type(v) is str and v.isascii() and v.isdigit() and len(v) <= 12:
                    counts[key] = int(v)
                else:
                    self.note("invalid_value", path + (key,))
                    ok = False
        if "reviewCount" not in o and "ratingCount" not in o:
            self.note("missing_required", path + ("reviewCount",))
            ok = False
        if not ok:
            return
        rc, tc = counts.get("reviewCount"), counts.get("ratingCount")
        count = rc if rc is not None else tc
        # more written reviews than ratings is impossible: every review carries a rating
        if not worst <= value <= best or count < 1 or (rc is not None and tc is not None and rc > tc):
            self.note("fake_rating", path)
            return
        if self.page is None:
            return
        if count is not None:               # either count: the shown reviews must fit it (AEGIS X3 round 2)
            problem = _rating_problem(value, written, count, self.page, True, worst, best)
            if problem is not None:
                self.note(problem, path)
                return
        s = self.page.summary
        if s is None or _decimal(s["ratingValue"]) != value:
            self.note("not_on_page", path)
            return
        if rc is not None and rc != s["reviewCount"]:
            self.note("not_on_page", path + ("reviewCount",))
        shown_ratings = s["ratingCount"] if s["ratingCount"] is not None else s["reviewCount"]
        if tc is not None and tc != shown_ratings:
            self.note("not_on_page", path + ("ratingCount",))
        if best != _scale(s["bestRating"]):         # the scale the page shows (5 when it names none)
            self.note("not_on_page", path + ("bestRating",))
        if worst != Decimal(1):
            self.note("not_on_page", path + ("worstRating",))

    def review(self, o, path: tuple, top: bool = False) -> None:
        if type(o) is not dict:
            self.note("invalid_value", path)
            return
        if not self.type_ok(o, frozenset({"Review"}), path):
            return
        if "itemReviewed" in o:
            if self.subject(o["itemReviewed"], path + ("itemReviewed",)) == "self":
                return
        elif top:
            self.note("missing_required", path + ("itemReviewed",))
        if self.identity.authored_by_business(o.get("author")):
            self.note("self_serving_review", path + ("author",))    # the business reviewing itself or its products
            return
        self.known(o, "Review", path, frozenset({"@context"}) if top else frozenset())
        author = stars = None
        best = worst = None
        if "author" not in o:
            self.note("missing_required", path + ("author",))
        elif type(o["author"]) is not dict:
            self.note("value_needs_review", path + ("author",))
        elif self.type_ok(o["author"], frozenset({"Person", "Organization"}), path + ("author",)):
            self.known(o["author"], "Person", path + ("author",))
            author = self.good_text(o["author"], "name", path + ("author",), required=True)
        rp = path + ("reviewRating",)
        if "reviewRating" not in o:
            self.note("missing_required", rp)
        elif type(o["reviewRating"]) is not dict:
            self.note("invalid_value", rp)
        elif self.type_ok(o["reviewRating"], frozenset({"Rating"}), rp):
            rating = o["reviewRating"]
            self.known(rating, "Rating", rp)
            ok, best, worst = self.bounds(rating, rp)
            if "ratingValue" not in rating:
                self.note("missing_required", rp + ("ratingValue",))
            else:
                d, _ = _number(rating["ratingValue"])
                if d is None or (ok and not worst <= d <= best):
                    self.note("invalid_value", rp + ("ratingValue",))
                elif ok:
                    stars = d
        body = date = None
        body_ok = date_ok = True
        if "reviewBody" in o:
            body = self.good_text(o, "reviewBody", path)
            body_ok = body is not None
        if "datePublished" in o:
            date = o["datePublished"]
            if type(date) is not str or not _DATE.fullmatch(date):
                self.note("invalid_value", path + ("datePublished",))
                date_ok = False
        # the stars must be the shown stars on the shown scale: 3 of 5 shown is never 3 of 3
        if author is not None and stars is not None and body_ok and date_ok and self.page is not None \
                and not (worst == Decimal(1) and self.page.review(author, stars, body, date, best)):
            self.note("not_on_page", path)

    def product(self, obj: dict, path: tuple = (), as_item: bool = False) -> None:
        """A Product, top-level or as what a rating rates (then the one-of rule does not apply)."""
        self.known(obj, "Product", path, frozenset() if path else frozenset({"@context"}))
        self.shown_text(obj, "name", path, required=True)
        self.shown_text(obj, "description", path)
        self.shown_text(obj, "sku", path)
        if "image" in obj:
            self.shown_address(obj, "image", "images", path)
        if "brand" in obj:
            b = obj["brand"]
            if type(b) is not dict:
                self.note("value_needs_review", path + ("brand",))
            elif self.type_ok(b, frozenset({"Brand", "Organization"}), path + ("brand",)):
                self.known(b, "Brand", path + ("brand",))
                self.shown_text(b, "name", path + ("brand",), required=True)
        who = self.identity.classify(obj)          # the business marked up as a Product to get stars
        counted = False
        for key in ("offers", "review", "aggregateRating"):
            if key not in obj:
                continue
            v = obj[key]
            if key != "offers" and who != "other":
                self.note(WHO_FINDING[who], path + (key,))
                counted = True
                continue
            if type(v) is list and key != "aggregateRating":
                if not v:                                 # an empty list is not an Offer or a Review
                    self.note("invalid_value", path + (key,))
                    continue
                for k, x in enumerate(v):
                    (self.offer if key == "offers" else self.review)(x, path + (key, k))
            else:
                {"offers": self.offer, "review": self.review, "aggregateRating": self.aggregate}[key](v, path + (key,))
            counted = counted or (type(v) in (dict, list) and bool(v))
        if not counted and not as_item:
            self.note("missing_required", path + ("offers|review|aggregateRating",))

    def faq(self, obj: dict) -> None:
        self.known(obj, "FAQPage", ())
        if "mainEntity" not in obj:
            self.note("missing_required", ("mainEntity",))
            return
        me = obj["mainEntity"]
        if type(me) is list:
            if not me:
                self.note("invalid_value", ("mainEntity",))
            entries = [(("mainEntity", k), q) for k, q in enumerate(me)]
        else:
            entries = [(("mainEntity",), me)]
        for path, q in entries:
            if type(q) is not dict:
                self.note("invalid_value", path)
                continue
            if not self.type_ok(q, frozenset({"Question"}), path):
                continue
            self.known(q, "Question", path)
            question = self.good_text(q, "name", path, required=True)
            answer = None
            ap = path + ("acceptedAnswer",)
            if "acceptedAnswer" not in q:
                self.note("missing_required", ap)
            elif type(q["acceptedAnswer"]) is not dict:
                self.note("invalid_value", ap)
            elif self.type_ok(q["acceptedAnswer"], frozenset({"Answer"}), ap):
                self.known(q["acceptedAnswer"], "Answer", ap)
                answer = self.good_text(q["acceptedAnswer"], "text", ap, required=True)
            if question is not None and answer is not None and self.page is not None \
                    and (_norm(question), _norm(answer)) not in self.page.faq:
                self.note("not_on_page", path)

    def breadcrumb(self, obj: dict) -> None:
        self.known(obj, "BreadcrumbList", ())
        if "itemListElement" not in obj:
            self.note("missing_required", ("itemListElement",))
            return
        items = obj["itemListElement"]
        if type(items) is not list or not items:
            self.note("invalid_value", ("itemListElement",))
            return
        for k, li in enumerate(items):
            path = ("itemListElement", k)
            if type(li) is not dict:
                self.note("invalid_value", path)
                continue
            if not self.type_ok(li, frozenset({"ListItem"}), path):
                continue
            self.known(li, "ListItem", path)
            if "position" not in li:
                self.note("missing_required", path + ("position",))
            elif type(li["position"]) is not int or li["position"] != k + 1:
                self.note("invalid_value", path + ("position",))
            name = self.good_text(li, "name", path, required=True)
            item, item_ok = None, True
            if "item" in li:
                item = li["item"]
                if type(item) is not str or not item:
                    self.note("invalid_value", path + ("item",))
                    item_ok = False
                elif _unsafe(item):
                    self.note("unsafe_text", path + ("item",))
                    item_ok = False
            elif k != len(items) - 1:
                self.note("missing_required", path + ("item",))
                item_ok = False
            if name is not None and item_ok and self.page is not None:
                shown = self.page.crumbs
                if k >= len(shown) or shown[k] != (_norm(name), item):
                    self.note("not_on_page", path)
        if self.page is not None and len(items) != len(self.page.crumbs):
            self.note("not_on_page", ("itemListElement",))     # the whole shown trail, as generation writes it


def _strings(doc):
    stack = [doc]
    while stack:
        x = stack.pop()
        if type(x) is dict:
            for k, v in x.items():
                yield k
                stack.append(v)
        elif type(x) is list:
            stack += x
        elif type(x) is str:
            yield x


def _try_parse(text: str):
    try:
        return _parse(text)
    except (ValueError, RecursionError):
        return None


_U_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _check_script(text: str, page: Optional[_Page], identity: _Identity) -> tuple:
    # the breakout scan comes first, on the raw text and on its \u escapes decoded, so it wins over every other
    # finding (a script too deep to measure or to parse included)
    decoded = _U_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text.replace("\\/", "/"))
    if _breakout(text) or _breakout(decoded):
        return (Finding("script_breakout", ()),)
    try:
        doc = _parse(text)
    except (ValueError, RecursionError):
        return (Finding("unparseable_json", ()),)
    if any(_breakout(s) for s in _strings(doc)):     # any other escape form, read as JSON
        return (Finding("script_breakout", ()),)
    v = _Validator(page, identity)
    if page is None:
        v.note("page_content_unavailable", ())
    try:
        _measure(doc)
    except _Shape:
        v.note("unsupported_shape", ())
        return tuple(v.found)
    if type(doc) is not dict or "@graph" in doc:
        v.note("unsupported_shape", ())
        return tuple(v.found)
    ctx = doc.get("@context")
    if type(ctx) is not str or ctx not in GOOD_CONTEXTS:
        v.note("bad_context", ("@context",))
    ts = _types(doc.get("@type"))
    org = [t for t in ts or () if t in BUSINESS_TYPES]
    if org:                              # a list @type counts as a business when any element is one
        v.business(doc, org[0])
    elif ts == ("Product",):
        v.product(doc)
    elif ts == ("FAQPage",):
        v.faq(doc)
    elif ts == ("BreadcrumbList",):
        v.breadcrumb(doc)
    elif ts == ("Review",):
        v.review(doc, (), top=True)
    elif ts == ("AggregateRating",):
        v.aggregate(doc, (), top=True)
    else:
        v.note("unknown_type", ("@type",))
    return tuple(v.found)


def _verdicts(scripts: list, page: Optional[_Page], business_names=(), page_url: Optional[str] = None,
              client_business: bool = False) -> tuple:
    docs = _existing_docs(scripts)
    page_url = page_url or None          # "" is no page URL
    try:
        identity = _Identity(business_names, docs, page_url, client_business)
    except Exception:                    # a hostile document cannot stop the page: names only, and a business assumed
        identity = _Identity(business_names, [], page_url, True)
    out = []
    for k, text in enumerate(scripts):
        try:
            found = _check_script(text, page, identity)
        except Exception:                # one script the checker cannot read: a person checks; the page goes on
            found = (Finding("unsupported_shape", ()),)
        if identity.business_page and not {f.code for f in found} & HARD_FINDINGS and docs[k] is not _UNREADABLE:
            # AEGIS X3 round 8 (lead ruling): with a business on the page, no rating or review is ever called valid;
            # one that is not proven self-serving or otherwise invalid goes to a person
            try:
                found = tuple(found) + tuple(Finding("rating_needs_person", q) for q in _rating_paths(docs[k]))
            except Exception:
                found = tuple(found) + (Finding("unsupported_shape", ()),)
        found = sorted(found, key=lambda f: (f.code, json.dumps(list(f.path), sort_keys=True, ensure_ascii=False,
                                                                 separators=(",", ":"))))
        codes = {f.code for f in found}
        verdict = "invalid" if codes & HARD_FINDINGS else "needs_review" if codes else "valid"
        out.append(ScriptVerdict(k, verdict, tuple(found)))
    return tuple(out)


# ------------------------------------------------------------------------------------------------ public
def _guard(fn, *args):
    try:
        return fn(*args)
    except ValueError:
        raise
    except Exception as exc:       # anything hostile in the input is malformed input, and only that
        raise ValueError("the input cannot be read") from exc


def _flag(generate_ratings) -> bool:
    if type(generate_ratings) is not bool:
        _fail("generate_ratings must be True or False")
    return generate_ratings


def generate(page: dict, generate_ratings: bool = False) -> tuple:
    """(blocks, refusals) for one page. See the module docstring for the rules. AggregateRating and Review are written
    only with ``generate_ratings=True``: rating generation is OFF by default until a later review signs it off."""
    return _guard(lambda: _generate(_read_page(page), _flag(generate_ratings)))


def validate(scripts: list, visible: Optional[dict], business_names: Optional[list] = None,
             page_url: Optional[str] = None) -> tuple:
    """A ScriptVerdict per script, checked against ``visible`` (None: the page content could not be read).
    ``business_names``: the client business's names, so a rating of the business under any type is self-serving.
    ``page_url``: the page's address, against which every @id is resolved."""
    def go():
        if type(_list(scripts, "scripts")) is not list or len(scripts) > MAX_SCRIPTS:
            _fail(f"at most {MAX_SCRIPTS} scripts")
        texts = [_str(s, "a script", limit=MAX_SCRIPT) for s in scripts]
        names = [_str(n, "a business name") for n in (_list(business_names, "business_names", optional=True) or [])]
        url = _str(page_url, "page_url", optional=True, limit=2048)
        page = None if visible is None else _Page(_read_visible(visible))
        return _verdicts(texts, page, names, url)
    return _guard(go)


def _plain_json(x) -> None:
    """Only what JSON writes back as itself: dicts with str keys, lists, str, int, finite float, bool and None."""
    stack, nodes = [(x, 1)], 0
    while stack:
        v, depth = stack.pop()
        nodes += 1
        if depth > MAX_DEPTH or nodes > MAX_NODES:
            _fail("the block is too deep or too large")
        if type(v) is dict:
            if any(type(k) is not str for k in v):
                _fail("every key must be text")
            stack += [(y, depth + 1) for y in v.values()]
        elif type(v) is list:
            stack += [(y, depth + 1) for y in v]
        elif type(v) is float:
            if not math.isfinite(v):
                _fail("NaN and Infinity are not JSON")
        elif type(v) not in (str, int, bool) and v is not None:
            _fail("a value JSON cannot write back as itself")


def _same_json(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if type(a) is dict:
        return a.keys() == b.keys() and all(_same_json(a[k], b[k]) for k in a)
    if type(a) is list:
        return len(a) == len(b) and all(_same_json(x, y) for x, y in zip(a, b))
    return a == b


def serialize(block: dict) -> str:
    """The one safe way to put a block inside ``<script type="application/ld+json">``: JSON with every "<", ">",
    "&", U+2028, U+2029 and lone surrogate written as a \\u escape, so no value can end or comment out the script
    tag. Callers must embed blocks only through this function. Refuses (ValueError) anything that would not read back
    as itself through ``json.loads``: non-str keys, tuples, sets, bytes, Decimals, NaN and Infinity."""
    def go():
        if type(block) is not dict:
            _fail("a block must be an object")
        _plain_json(block)
        text = json.dumps(block, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        text = "".join(f"\\u{ord(c):04x}" if c in "<>&\u2028\u2029" or unicodedata.category(c) == "Cs" else c
                       for c in text)
        if not _same_json(json.loads(text), block):
            _fail("the block does not round-trip through JSON")
        return text
    return _guard(go)


def run(page: dict, generate_ratings: bool = False) -> PageResult:
    """Generation and validation for one page (``generate_ratings`` as for ``generate``; validation always runs every
    rating check on the existing markup)."""
    def go():
        p = _read_page(page)
        blocks, refusals = _generate(p, _flag(generate_ratings))
        validation = _verdicts(p["scripts"], None if p["visible"] is None else _Page(p["visible"]), _client_names(p),
                               p["url"], _client_business(p))
        advisories = (FAQ_ADVISORY,) if any(b["@type"] == "FAQPage" for b in blocks) else ()
        return PageResult(p["page_id"], blocks, refusals, validation, advisories)
    return _guard(go)
