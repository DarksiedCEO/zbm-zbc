"""Independent oracle for the SEO-X3 schema pages: re-derives every block, refusal and validation row from the page.

It reads only the page record (client data, visible content model, requested types, statuses and the existing
scripts) and applies this module's own reading of the rules in ``schema_pages``' docstring. It shares nothing with the
generator or the agent beyond ``common``.
"""

from __future__ import annotations

import json
import math
import posixpath
from urllib.parse import urljoin, urlsplit, urlunsplit
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from . import common

ORG = {"Dentist", "Plumber", "HVACBusiness", "AutoRepair", "Restaurant", "InsuranceAgency", "LegalService",
       "HealthAndBeautyBusiness", "LocalBusiness"}
TYPES = ORG | {"Organization", "Product", "FAQPage", "BreadcrumbList"}
# the business families the validator and the identity rule recognise (this module's own copy of the list)
LOCAL_FAMILY = set("""LocalBusiness AnimalShelter ArchiveOrganization AutomotiveBusiness AutoBodyShop AutoDealer
AutoPartsStore AutoRental AutoRepair AutoWash GasStation MotorcycleDealer MotorcycleRepair ChildCare Dentist
DryCleaningOrLaundry EmergencyService FireStation Hospital PoliceStation EmploymentAgency EntertainmentBusiness
AdultEntertainment AmusementPark ArtGallery Casino ComedyClub MovieTheater NightClub FinancialService AccountingService
AutomatedTeller BankOrCreditUnion InsuranceAgency FoodEstablishment Bakery BarOrPub Brewery CafeOrCoffeeShop Distillery
FastFoodRestaurant IceCreamShop Restaurant Winery GovernmentOffice PostOffice HealthAndBeautyBusiness BeautySalon DaySpa
HairSalon HealthClub NailSalon TattooParlor HomeAndConstructionBusiness Electrician GeneralContractor HVACBusiness
HousePainter Locksmith MovingCompany Plumber RoofingContractor InternetCafe LegalService Attorney Notary Library
LodgingBusiness BedAndBreakfast Campground Hostel Hotel Motel Resort VacationRental MedicalBusiness MedicalClinic Optician
Pharmacy Physician ProfessionalService RadioStation RealEstateAgent RecyclingCenter SelfStorage ShoppingCenter
SportsActivityLocation BowlingAlley ExerciseGym GolfCourse PublicSwimmingPool SkiResort SportsClub StadiumOrArena
TennisComplex Store BikeStore BookStore ClothingStore ComputerStore ConvenienceStore DepartmentStore ElectronicsStore
Florist FurnitureStore GardenStore GroceryStore HardwareStore HobbyShop HomeGoodsStore JewelryStore LiquorStore
MensClothingStore MobilePhoneStore MovieRentalStore MusicStore OfficeEquipmentStore OutletStore PawnShop PetStore
ShoeStore SportingGoodsStore TireShop ToyStore WholesaleStore TelevisionStation TouristInformationCenter
TravelAgency""".split())
BUSINESS = LOCAL_FAMILY | set("""Organization Airline Consortium Cooperative Corporation EducationalOrganization
CollegeOrUniversity ElementarySchool HighSchool MiddleSchool Preschool School FundingScheme GovernmentOrganization
LibrarySystem MedicalOrganization DiagnosticLab VeterinaryCare NGO NewsMediaOrganization OnlineBusiness OnlineStore
PerformingGroup DanceGroup MusicGroup TheaterGroup PoliticalParty Project FundingAgency ResearchProject
ResearchOrganization SearchRescueOrganization SportsOrganization SportsTeam WorkersUnion""".split())
OTHER_KNOWN = set("""Product Offer AggregateOffer Review AggregateRating Rating Person Brand PostalAddress FAQPage Question
Answer BreadcrumbList ListItem WebPage WebSite ImageObject""".split())
CONTEXTS = {"https://schema.org", "https://schema.org/", "http://schema.org", "http://schema.org/"}
SOFT = {"unknown_type", "unknown_property", "page_content_unavailable", "case_differs", "value_needs_review",
        "unsupported_shape", "unsafe_text", "business_unverified", "identity_unverifiable", "cannot_verify",
        "rating_needs_person"}
NUM = re.compile(r"\d+(\.\d+)?")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
PROPS = {
    "org": {"@type", "@id", "name", "legalName", "alternateName", "address", "telephone", "url", "logo", "image",
            "sameAs", "description", "aggregateRating", "review"},
    "Product": {"@type", "@id", "name", "description", "image", "sku", "brand", "offers", "aggregateRating", "review"},
    "Offer": {"@type", "price", "priceCurrency"},
    "AggregateRating": {"@type", "ratingValue", "reviewCount", "ratingCount", "bestRating", "worstRating",
                        "itemReviewed"},
    "Review": {"@type", "author", "reviewRating", "reviewBody", "datePublished", "itemReviewed"},
    "Rating": {"@type", "ratingValue", "bestRating", "worstRating"},
    "author": {"@type", "@id", "name"}, "Brand": {"@type", "@id", "name"},
    "PostalAddress": {"@type", "streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry"},
    "FAQPage": {"@type", "@id", "mainEntity"}, "Question": {"@type", "name", "acceptedAnswer"},
    "Answer": {"@type", "text"}, "BreadcrumbList": {"@type", "@id", "itemListElement"},
    "ListItem": {"@type", "position", "name", "item"},
}


def expand(text: str) -> str:
    return text.replace("{SCHEMA_ORG_HTTPS}", "https://schema.org").replace("{SCHEMA_ORG_HTTP}", "http://schema.org")


def _n(text: str) -> str:
    """NFKC; only ASCII space, tab, LF and CR collapse."""
    return re.sub(r"[ \t\n\r]+", " ", unicodedata.normalize("NFKC", text)).strip(" ")


def _breaks(text: str) -> bool:
    t = text.lower()
    return "</script" in t or "<!--" in t or "-->" in t or "\u2028" in text or "\u2029" in text


def _bad(text: str) -> bool:
    """Never written: breakouts, NFKC-unstable text, and controls, invisibles, separators or any space but U+0020."""
    if _breaks(text) or unicodedata.normalize("NFKC", text) != text:
        return True
    return any(c != " " and unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp", "Zs") for c in text)


def _client_seen(value, vis) -> str:
    return "unsafe_text" if _bad(value) else _text_seen(value, vis)


_PHONE_CHARS = re.compile(r"[0-9+().\- ]+")


def _pure_phone(text: str):
    """Ten digits of a phone written with only ASCII digits, spaces and + ( ) . -, else None."""
    if not _PHONE_CHARS.fullmatch(text):
        return None
    t = _ten(text)
    return t if t is not None and t[0] in "23456789" and t[3] in "23456789" else None


def _shown_phone(digits, vis):
    """The first shown run that is exactly this number, as shown."""
    for r in vis["text"]:
        if _pure_phone(_n(r)) == digits:
            return _n(r)
    return None


def _five(text) -> bool:
    return text is None or _dec(text) == Decimal(5)


def _text_seen(value, vis) -> str:
    if any(_n(r) == _n(value) for r in vis["text"]):
        return "ok"
    if any(_n(r).casefold() == _n(value).casefold() for r in vis["text"]):
        return "case_differs"
    return "not_on_page"


def _ten(text: str):
    d = "".join(c for c in text if c in "0123456789")
    d = d[1:] if len(d) == 11 and d[0] == "1" else d
    return d if len(d) == 10 else None


def _dec(x):
    try:
        return Decimal(x)
    except InvalidOperation:
        return None


def _review_seen(author, stars, body, date, vis, best=Decimal(5)) -> bool:
    """A shown review with these fields whose shown scale (5 unless it says otherwise) is ``best``."""
    return any(_n(v["author"]) == _n(author) and _dec(v["ratingValue"]) == _dec(stars)
               and (Decimal(5) if v.get("bestRating") is None else _dec(v["bestRating"])) == best
               and (body is None or _n(v["body"]) == _n(body)) and (date is None or v["datePublished"] == date)
               for v in vis["reviews"])


def _places(text: str) -> int:
    return len(text.split(".")[1]) if "." in text else 0


def _rating_fake(value: str, count, source, vis, check_page: bool) -> bool:
    v = Decimal(value)
    if not (Decimal(1) <= v <= Decimal(5)) or count < 1 or source != "customers":
        return True
    if not check_page:
        return False
    shown = [Decimal(r["ratingValue"]) for r in vis["reviews"]]
    if len(shown) > count:
        return True
    if shown and len(shown) == count:
        q = Decimal(1).scaleb(-_places(value))
        return (sum(shown) / len(shown)).quantize(q, rounding=ROUND_HALF_UP) != v
    return False


# -------------------------------------------------------------------------------------------- generation
def _ref(t, prop, reason, ref=None):
    return {"type": t, "property": prop, "reason": reason, "ref": ref}


def _business(t, biz, vis):
    out, refs, ok = {"@type": t}, [], True
    seen = _client_seen(biz["name"], vis)
    if seen == "ok":
        out["name"] = biz["name"]
    else:
        refs.append(_ref(t, "name", seen))
        ok = False
    parts = [("streetAddress", "street"), ("addressLocality", "locality"), ("addressRegion", "region"),
             ("postalCode", "postal_code")]
    states = [_client_seen(biz[f], vis) for _, f in parts]
    if all(x == "ok" for x in states):
        addr = {"@type": "PostalAddress", **{p: biz[f] for p, f in parts}}
        if biz["country"] is not None:
            c = _client_seen(biz["country"], vis)
            if c == "ok":
                addr["addressCountry"] = biz["country"]
            else:
                refs.append(_ref(t, "addressCountry", c))
        out["address"] = addr
    else:
        refs.append(_ref(t, "address", "unsafe_text" if "unsafe_text" in states else
                         "not_on_page" if "not_on_page" in states else "case_differs"))
        ok = ok and t == "Organization"
    if biz["telephone"] is not None:
        digits = _pure_phone(biz["telephone"])
        if digits is None:
            refs.append(_ref(t, "telephone", "invalid_client_value"))
        elif _shown_phone(digits, vis) is not None:
            out["telephone"] = _shown_phone(digits, vis)          # as the page shows it
        else:
            refs.append(_ref(t, "telephone", "not_on_page"))
    for prop, pool in (("url", "links"), ("logo", "images")):
        if biz[prop] is not None:
            if biz[prop] in vis[pool]:
                out[prop] = biz[prop]
            else:
                refs.append(_ref(t, prop, "not_on_page"))
    if t != "Organization" and biz["price_range"] is not None and not price_range_ok(biz["price_range"]):
        refs.append(_ref(t, "priceRange", "invalid_client_value"))
    elif t != "Organization" and biz["price_range"] is not None:
        seen = _client_seen(biz["price_range"], vis)
        if seen == "ok":
            out["priceRange"] = biz["price_range"]
        else:
            refs.append(_ref(t, "priceRange", seen))
    same = []
    for k, u in enumerate(biz["same_as"] or []):
        if u in vis["links"]:
            same.append(u)
        else:
            refs.append(_ref(t, "sameAs", "not_on_page", k))
    if same:
        out["sameAs"] = same
    if biz["rating"] is not None:
        refs.append(_ref(t, "aggregateRating", "self_serving_review"))
    if biz["reviews"]:
        refs.append(_ref(t, "review", "self_serving_review"))
    if not ok:
        return None, refs + [_ref(t, "*", "missing_required")]
    return out, refs


def _product(p, vis):
    T, out, refs = "Product", {"@type": "Product"}, []
    seen = _client_seen(p["name"], vis)
    if seen == "ok":
        out["name"] = p["name"]
    else:
        refs.append(_ref(T, "name", seen))
    for prop in ("description", "sku"):
        if p[prop] is not None:
            s = _client_seen(p[prop], vis)
            if s == "ok":
                out[prop] = p[prop]
            else:
                refs.append(_ref(T, prop, s))
    if p["image"] is not None:
        if p["image"] in vis["images"]:
            out["image"] = p["image"]
        else:
            refs.append(_ref(T, "image", "not_on_page"))
    if p["brand"] is not None:
        s = _client_seen(p["brand"], vis)
        if s == "ok":
            out["brand"] = {"@type": "Brand", "name": p["brand"]}
        else:
            refs.append(_ref(T, "brand", s))
    shown = [x["amount"] for x in vis["prices"] if _dec(x["amount"]) == Decimal(p["price"])
             and x["currency"] == p["currency"]]
    if shown:
        out["offers"] = {"@type": "Offer", "price": shown[0], "priceCurrency": p["currency"]}   # as shown
    else:
        refs.append(_ref(T, "offers", "not_on_page"))
    # round 9: rating generation is not available; every client rating and review is refused, none is written
    if p["rating"] is not None:
        refs.append(_ref(T, "aggregateRating", "ratings_generation_off"))
    if p["reviews"]:
        refs.append(_ref(T, "review", "ratings_generation_off"))
    if "name" not in out or "offers" not in out:
        return None, refs + [_ref(T, "*", "missing_required")]
    return out, refs


def _faq(faq, vis):
    kept, refs = [], []
    for k, qa in enumerate(faq):
        if any(_n(v["question"]) == _n(qa["question"]) and _n(v["answer"]) == _n(qa["answer"]) for v in vis["faq"]):
            kept.append({"@type": "Question", "name": qa["question"],
                         "acceptedAnswer": {"@type": "Answer", "text": qa["answer"]}})
        else:
            refs.append(_ref("FAQPage", "mainEntity", "not_on_page", k))
    if not kept:
        return None, refs + [_ref("FAQPage", "*", "missing_required")]
    return {"@type": "FAQPage", "mainEntity": kept}, refs


def _crumbs(trail, vis):
    shown = vis["breadcrumb"]
    if len(shown) != len(trail) or any(_n(a["name"]) != _n(b["name"]) or a["url"] != b["href"]
                                       for a, b in zip(trail, shown)):
        return None, [_ref("BreadcrumbList", "itemListElement", "not_on_page"),
                      _ref("BreadcrumbList", "*", "missing_required")]
    items = []
    for k, it in enumerate(trail):
        li = {"@type": "ListItem", "position": k + 1, "name": it["name"]}
        if it["url"] is not None:
            li["item"] = it["url"]
        items.append(li)
    return {"@type": "BreadcrumbList", "itemListElement": items}, []


def derive_generation(page: dict) -> tuple[list, list]:
    if page.get("generate_ratings") is True:     # round 9: not available in this release
        raise ValueError("rating generation is not available in this release; see ADR 0017 X3")
    blocks, refs = [], []
    for t in page["requested_types"]:
        if t not in TYPES:
            refs.append(_ref(t, "*", "unsupported_type"))
            continue
        if page["content_status"] != "ok":
            refs.append(_ref(t, "*", "page_content_unavailable"))
            continue
        if page["client_status"] != "ok":
            refs.append(_ref(t, "*", "client_data_unavailable"))
            continue
        c, vis = page["client"], page["visible"]
        src = {"Product": c["product"], "FAQPage": c["faq"], "BreadcrumbList": c["breadcrumb"]}.get(t, c["business"])
        if src is None:
            refs.append(_ref(t, "*", "no_client_data"))
            continue
        if t == "Product":
            b, r = _product(src, vis)
        elif t == "FAQPage":
            b, r = _faq(src, vis)
        elif t == "BreadcrumbList":
            b, r = _crumbs(src, vis)
        else:
            b, r = _business(t, src, vis)
        refs += r
        if b is not None:
            blocks.append(b)
    if blocks:                       # the self-check: the page's scripts plus the new blocks, judged together
        texts = list(page["existing_jsonld"]) + [json.dumps({"@context": "https://schema.org", **b}) for b in blocks]
        both = _ident(page, texts)
        kept = []
        for b, text in zip(blocks, texts[len(page["existing_jsonld"]):]):
            if check_script(text, page["visible"], both):
                refs.append(_ref(b["@type"], "*", "failed_self_check"))
            else:
                kept.append(b)
        blocks = kept
    refs.sort(key=lambda x: (x["type"], x["property"], -1 if x["ref"] is None else x["ref"], x["reason"]))
    return blocks, refs


# -------------------------------------------------------------------------------------------- validation
def _tlist(v):
    if type(v) is str:
        return [v]
    if type(v) is list and 0 < len(v) <= 16 and all(type(x) is str for x in v):    # round 12: at most 16 types
        return list(v)
    return []


def _ikey(v):
    return _n(v).casefold() if type(v) is str and _n(v) else None


def _oid(base, i):
    """This module's own reading of an @id: backslashes as slashes, joined to the page, then compared by host (lower
    case, no trailing dot, IDNA), port (defaults dropped), a dot-free path (posixpath), and query and fragment with
    unreserved escapes decoded."""
    i = i.replace("\\", "/")
    full = urljoin(base, i) if base else i
    try:
        s = urlsplit(full)
        host, port = (s.hostname or "").rstrip("."), s.port
    except ValueError:
        return full
    try:
        host = host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        host = host.lower()
    if port in (443, 80):
        port = None
    def unesc(t):
        return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16))
                      if re.fullmatch(r"[A-Za-z0-9._~-]", chr(int(m.group(1), 16))) else "%" + m.group(1).upper(), t)
    path = unesc(s.path)
    if path:
        p2 = posixpath.normpath(path)
        path = p2 + ("/" if path.endswith("/") and p2 != "/" else "")
    if s.netloc and not path:
        path = "/"
    return f"{s.scheme.lower()}|{host}|{port}|{path}|{unesc(s.query)}|{unesc(s.fragment)}"


CORP_WORDS = {"inc", "llc", "ltd", "co", "corp", "company", "group", "the"}
def _odd(s):
    """AEGIS X3 round 7: this oracle compares ASCII only. Any code point above 127 (after NFKC) is a name it will not
    compare."""
    return any(ord(c) > 127 for c in unicodedata.normalize("NFKC", s))


def _oforms(s):
    """The name's word lists: lower case, only [a-z0-9] and spaces kept (other characters dropped, and, as a second
    reading, made spaces), corporate words dropped (the full list when nothing else is left)."""
    if _odd(s):
        return []
    t = unicodedata.normalize("NFKC", s).lower()
    out = []
    for repl in ("", " "):
        words = re.sub(r"[^a-z0-9 ]", repl, t).split()
        kept = [w for w in words if w not in CORP_WORDS]
        if words:
            out.append(kept or words)
    return out


def _oraw(s):
    """The name's word lists as ``_oforms`` reads them, corporate words kept."""
    if _odd(s):
        return []
    t = unicodedata.normalize("NFKC", s).lower()
    return [w for w in (re.sub(r"[^a-z0-9 ]", repl, t).split() for repl in ("", " ")) if w]


def _ends_off(word):
    """AEGIS X3 round 8: a glued name, and every string left by cutting corporate words off its start or end (at
    least three characters stay)."""
    seen, todo = set(), [word]
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        for c in CORP_WORDS:
            if len(x) >= len(c) + 3 and x.startswith(c):
                todo.append(x[len(c):])
            if len(x) >= len(c) + 3 and x.endswith(c):
                todo.append(x[:-len(c)])
    return seen


def _okey(s):
    f = _oforms(s)
    return " ".join(f[0]) if f else ""


def _okeys(s):
    """Whole keys, spaced and joined, of both readings; joined ones also with corporate words cut off the ends."""
    if _odd(s):                       # round 9: a non-ASCII name keys only on itself (NFKC, casefold, spaces)
        return {" ".join(unicodedata.normalize("NFKC", s).casefold().split())} - {""}
    out = {" ".join(w) for w in _oforms(s)}
    for w in _oforms(s) + _oraw(s):
        out |= _ends_off("".join(w))
    return out - {""}


def _all_text(node):
    """Every string anywhere in a node: this oracle reads each one as a name the business may go by."""
    if type(node) is dict:
        return [s for k, v in node.items() if k not in ("@type", "@context") for s in _all_text(v)]
    if type(node) is list:
        return [s for v in node for s in _all_text(v)]
    return [node] if type(node) is str else []


def _name_list(v):
    """The names one name-ish value holds, or None when its form is not one JSON-LD allows here."""
    if v is None:
        return []
    if type(v) is str:
        return [v]
    if type(v) is list:
        got = [_name_list(x) if type(x) in (str, dict) else None for x in v]
        return None if any(g is None for g in got) else [n for g in got for n in g]
    if type(v) is dict:
        if "@value" in v:
            return [v["@value"]] if type(v["@value"]) is str else None
        vals = list(v.values())
        if all(type(x) is str or (type(x) is list and all(type(y) is str for y in x)) for x in vals) and \
                not any(k.startswith("@") for k in v):
            return [y for x in vals for y in ([x] if type(x) is str else x)]
    return None


def _otypes(x):
    """A node's types: @type, or schema.org's alias "type" when there is no @type."""
    return set(_tlist(x["@type"] if "@type" in x else x.get("type")))


def _oident(x):
    v = x["@id"] if "@id" in x else x.get("id")
    return v if type(v) is str and v else None


class Ident:
    """This oracle's invalid classifier, written apart from the agent's (AEGIS X3 round 9: identity is only the rule
    that says why rating markup is self-serving; no rating is ever valid and none is generated). Business: the
    client's business name, and every node anywhere with a BUSINESS type (from @type or its alias "type"); every
    string in a business-typed node counts as a name it goes by. A rated item is "self" when it has a business type,
    or its name or @id (or "id") equals (by this module's key) a business string or @id or the client's name;
    otherwise "other"."""

    def __init__(self, client_names, docs, base, unreadable=False):
        self.base = base
        self.biz_keys, self.biz_ids = set(), set()
        for n in client_names:
            self.biz_keys |= _okeys(n)
        todo = [d for d in docs if d is not None]
        while todo:
            x = todo.pop()
            if type(x) is list:
                todo += x
                continue
            if type(x) is not dict:
                continue
            if _otypes(x) & BUSINESS:
                for t in _all_text(x):
                    self.biz_keys |= _okeys(t)
                i = _oident(x)
                if i:
                    self.biz_ids.add(_oid(base, i))
            todo += list(x.values())

    def _frag_only_match(self, i):
        """No page URL: "#org" and an absolute ".../#org" are one node."""
        if self.base or "#" not in i:
            return False
        f = i.split("#", 1)[1]
        return bool(f) and any(k.endswith("|" + f) for k in self.biz_ids) and (
            i.startswith("#") or any(k.split("|")[1] == "" for k in self.biz_ids))

    def who(self, obj):
        names = []
        for f in ("name", "legalName", "alternateName"):
            names += _name_list(obj.get(f)) or []
        keys = set().union(*map(_okeys, names)) if names else set()
        i = _oident(obj)
        key = _oid(self.base, i) if i else None
        if _otypes(obj) & BUSINESS or keys & self.biz_keys or (key and (key in self.biz_ids or self._frag_only_match(i))):
            return "self"
        return "other"

    def wrote(self, author):
        """A review written by the business itself."""
        if type(author) is not dict:
            return False
        got = _name_list(author.get("name"))
        if got is None:
            return True
        i = _oident(author)
        return any(_okeys(n) & self.biz_keys for n in got) or bool(i and (_oid(self.base, i) in self.biz_ids or
                                                                          self._frag_only_match(i)))


def _ident(page, texts):
    names = set()
    client = page["client"]
    if page["client_status"] == "ok" and client and client["business"] and type(client["business"].get("name")) is str:
        names.add(client["business"]["name"])
    docs, unreadable = [], False
    for t in texts:
        raw = expand(t)
        d = _load(t)
        if d is None or _breaks(raw) or _breaks(re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)),
                                                        raw.replace("\\/", "/"))):
            unreadable = True
        else:
            docs.append(d)
    return Ident(names, docs, page["url"] or None, unreadable)


WHO = {"self": "self_serving_review"}


class _Checker:
    def __init__(self, vis, ident):
        self.vis, self.out, self.ident = vis, [], ident

    def add(self, code, path):
        self.out.append((code, list(path)))

    def props(self, obj, allowed, path):
        for k in obj:
            if k not in allowed:
                self.add("unknown_property", path + [k])

    def typed(self, obj, want, path) -> bool:
        if "@type" not in obj:
            self.add("value_needs_review", path + ["@type"])
            return True
        listed = set(_tlist(obj["@type"]))
        if not listed & set(want):
            self.add("unknown_type", path + ["@type"])
            return False
        if listed - set(want):                    # round 11: every listed type must belong here
            self.add("unknown_type", path + ["@type"])
        return True


    def text(self, obj, key, path, required=False, seen=True):
        """True when the value is good text that is on the page (or the page cannot be read)."""
        if key not in obj:
            if required:
                self.add("missing_required", path + [key])
            return False
        v = obj[key]
        if type(v) is not str or not _n(v):
            self.add("invalid_value", path + [key])
            return False
        if _bad(v):
            self.add("unsafe_text", path + [key])
            return False
        if seen and self.vis is not None:
            s = _text_seen(v, self.vis)
            if s != "ok":
                self.add(s, path + [key])
                return False
        return True

    def link(self, obj, key, pool, path, many=False):
        for k in (sorted(obj) if many else [key] if key in obj else []):
            v = obj[k]
            if type(v) is not str or not v:
                self.add("invalid_value", path + [k])
            elif _bad(v):
                self.add("unsafe_text", path + [k])
            elif self.vis is not None and v not in self.vis[pool]:
                self.add("not_on_page", path + [k])

    @staticmethod
    def number(v):
        if type(v) is int or (type(v) is float and math.isfinite(v)):
            return Decimal(repr(v)), repr(v)
        if type(v) is str and NUM.fullmatch(v):
            return Decimal(v), v
        return None, None

    def rated(self, item, path) -> str:
        """What a rating rates: "self" (self-serving; stop), "product" or "other"."""
        if type(item) is not dict:
            self.add("invalid_value", path)
            return "other"
        w = self.ident.who(item)
        if w != "other":
            self.add(WHO[w], path)
            return "self"
        if "Product" in _tlist(item.get("@type")):
            if len(set(_tlist(item.get("@type")))) > 1:
                self.add("unknown_type", path + ["@type"])
            self.product(item, path, as_item=True)
            return "product"
        self.add("unknown_type", path + ["@type"])
        return "other"

    def org(self, obj, path, top_type, local=None):
        local = top_type in LOCAL_FAMILY if local is None else local
        self.props(obj, PROPS["org"] | {"@context"} | ({"priceRange"} if local else set()), path)
        self.text(obj, "name", path, required=True)
        self.text(obj, "legalName", path)            # round 10: every name it goes by must be shown
        alt = obj.get("alternateName")
        if type(alt) is list:
            if not alt:
                self.add("invalid_value", path + ["alternateName"])
            for i, x in enumerate(alt):
                self.text({i: x}, i, path + ["alternateName"])
        elif "alternateName" in obj:
            self.text(obj, "alternateName", path)
        if "address" in obj:
            a = obj["address"]
            if type(a) is not dict:
                self.add("invalid_value", path + ["address"])
            elif self.typed(a, {"PostalAddress"}, path + ["address"]):
                self.props(a, PROPS["PostalAddress"], path + ["address"])
                if local:                              # round 10: street, locality, region and postal code
                    for part in ("streetAddress", "addressLocality", "addressRegion", "postalCode"):
                        if part not in a:
                            self.add("incomplete_address", path + ["address", part])
                for part in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry"):
                    self.text(a, part, path + ["address"])
        elif local:
            self.add("missing_required", path + ["address"])
        if "telephone" in obj:
            v = obj["telephone"]
            d = _pure_phone(v) if type(v) is str else None
            if d is None:
                self.add("invalid_value", path + ["telephone"])
            elif self.vis is not None and _shown_phone(d, self.vis) is None:
                self.add("not_on_page", path + ["telephone"])
        self.link(obj, "url", "links", path)
        self.link(obj, "logo", "images", path)
        self.link(obj, "image", "images", path)
        self.text(obj, "description", path)
        if local:
            if "priceRange" in obj and not price_range_ok(obj["priceRange"]):
                self.add("invalid_value", path + ["priceRange"])
            else:
                self.text(obj, "priceRange", path)
        if "sameAs" in obj and obj["sameAs"] == []:
            self.add("invalid_value", path + ["sameAs"])
        elif "sameAs" in obj:
            v = obj["sameAs"]
            if type(v) is list:
                self.link(dict(enumerate(v)), None, "links", path + ["sameAs"], many=True)
            else:
                self.link(obj, "sameAs", "links", path)
        for k in ("aggregateRating", "review"):
            if k in obj:
                self.add("self_serving_review", path + [k])

    def offer(self, o, path):
        if type(o) is not dict:
            self.add("invalid_value", path)
            return
        if not self.typed(o, {"Offer"}, path):
            return
        self.props(o, PROPS["Offer"], path)
        good = True
        price = cur = None
        if "price" not in o:
            self.add("missing_required", path + ["price"])
            good = False
        else:
            price, _ = self.number(o["price"])
            if price is None:
                self.add("invalid_value", path + ["price"])
                good = False
        if "priceCurrency" not in o:
            self.add("missing_required", path + ["priceCurrency"])
            good = False
        elif type(o["priceCurrency"]) is not str or not re.fullmatch(r"[A-Z]{3}", o["priceCurrency"]):
            self.add("invalid_value", path + ["priceCurrency"])
            good = False
        else:
            cur = o["priceCurrency"]
        if good and self.vis is not None and not any(_dec(x["amount"]) == price and x["currency"] == cur
                                                     for x in self.vis["prices"]):
            self.add("not_on_page", path + ["price"])

    def bounds(self, o, path):
        best, worst, ok = Decimal(5), Decimal(1), True
        for k in ("bestRating", "worstRating"):
            if k in o:
                d, _ = self.number(o[k])
                if d is None:
                    self.add("invalid_value", path + [k])
                    ok = False
                elif k == "bestRating":
                    best = d
                else:
                    worst = d
        return ok, best, worst

    def aggregate(self, o, path, top=False):
        if type(o) is not dict:
            self.add("invalid_value", path)
            return
        if not self.typed(o, {"AggregateRating"}, path):
            return
        if "itemReviewed" in o:
            if self.rated(o["itemReviewed"], path + ["itemReviewed"]) == "self":
                return
        elif top:
            self.add("missing_required", path + ["itemReviewed"])
        self.props(o, PROPS["AggregateRating"] | ({"@context"} if top else set()), path)
        ok, best, worst = self.bounds(o, path)
        value = text = None
        if "ratingValue" not in o:
            self.add("missing_required", path + ["ratingValue"])
            ok = False
        else:
            value, text = self.number(o["ratingValue"])
            if value is None:
                self.add("invalid_value", path + ["ratingValue"])
                ok = False
        counts = {}
        for k in ("reviewCount", "ratingCount"):
            if k in o:
                v = o[k]
                if type(v) is int and v >= 0:
                    counts[k] = v
                elif type(v) is str and v.isascii() and v.isdigit():
                    counts[k] = int(v)
                else:
                    self.add("invalid_value", path + [k])
                    ok = False
        if "reviewCount" not in o and "ratingCount" not in o:
            self.add("missing_required", path + ["reviewCount"])
            ok = False
        if not ok:
            return
        rc, tc = counts.get("reviewCount"), counts.get("ratingCount")
        count = rc if rc is not None else tc
        fake = not (worst <= value <= best) or count < 1 or (rc is not None and tc is not None and rc > tc)
        if not fake and self.vis is not None:          # either count: the shown reviews must fit it
            shown = [Decimal(r["ratingValue"]) for r in self.vis["reviews"]]
            if len(shown) > count:
                fake = True
            elif shown and len(shown) == count:
                q = Decimal(1).scaleb(-_places(text))
                fake = (sum(shown) / len(shown)).quantize(q, rounding=ROUND_HALF_UP) != value
        if fake:
            self.add("fake_rating", path)
            return
        if self.vis is None:
            return
        sm = self.vis["rating_summary"]
        if sm is None or Decimal(sm["ratingValue"]) != value:
            self.add("not_on_page", path)
            return
        if rc is not None and rc != sm["reviewCount"]:
            self.add("not_on_page", path + ["reviewCount"])
        if tc is not None and tc != (sm.get("ratingCount") if sm.get("ratingCount") is not None else sm["reviewCount"]):
            self.add("not_on_page", path + ["ratingCount"])
        if best != (Decimal(5) if sm.get("bestRating") is None else _dec(sm["bestRating"])):
            self.add("not_on_page", path + ["bestRating"])
        if worst != 1:
            self.add("not_on_page", path + ["worstRating"])

    def review(self, o, path, top=False):
        if type(o) is not dict:
            self.add("invalid_value", path)
            return
        if not self.typed(o, {"Review"}, path):
            return
        if "itemReviewed" in o:
            if self.rated(o["itemReviewed"], path + ["itemReviewed"]) == "self":
                return
        elif top:
            self.add("missing_required", path + ["itemReviewed"])
        if self.ident.wrote(o.get("author")):
            self.add("self_serving_review", path + ["author"])
            return
        self.props(o, PROPS["Review"] | ({"@context"} if top else set()), path)
        author = stars = best = worst = None
        if "author" not in o:
            self.add("missing_required", path + ["author"])
        elif type(o["author"]) is not dict:
            self.add("value_needs_review", path + ["author"])
        elif self.typed(o["author"], {"Person", "Organization"}, path + ["author"]):
            self.props(o["author"], PROPS["author"], path + ["author"])
            if self.text(o["author"], "name", path + ["author"], required=True, seen=False):
                author = o["author"]["name"]
        if "reviewRating" not in o:
            self.add("missing_required", path + ["reviewRating"])
        elif type(o["reviewRating"]) is not dict:
            self.add("invalid_value", path + ["reviewRating"])
        elif self.typed(o["reviewRating"], {"Rating"}, path + ["reviewRating"]):
            rr, rp = o["reviewRating"], path + ["reviewRating"]
            self.props(rr, PROPS["Rating"], rp)
            ok, best, worst = self.bounds(rr, rp)
            if "ratingValue" not in rr:
                self.add("missing_required", rp + ["ratingValue"])
            else:
                d, _ = self.number(rr["ratingValue"])
                if d is None or (ok and not (worst <= d <= best)):
                    self.add("invalid_value", rp + ["ratingValue"])
                elif ok:
                    stars = d
        body_ok = "reviewBody" not in o or self.text(o, "reviewBody", path, seen=False)
        date_ok = True
        if "datePublished" in o and (type(o["datePublished"]) is not str or not DATE.fullmatch(o["datePublished"])):
            self.add("invalid_value", path + ["datePublished"])
            date_ok = False
        if body_ok and date_ok and self.vis is not None and author is not None and stars is not None and not \
                (worst == 1 and _review_seen(author, stars, o.get("reviewBody"), o.get("datePublished"), self.vis,
                                             best)):
            self.add("not_on_page", path)

    def product(self, obj, path, as_item=False):
        self.props(obj, PROPS["Product"] | (set() if path else {"@context"}), path)
        self.text(obj, "name", path, required=True)
        self.text(obj, "description", path)
        self.text(obj, "sku", path)
        self.link(obj, "image", "images", path)
        if "brand" in obj:
            b = obj["brand"]
            if type(b) is not dict:
                self.add("value_needs_review", path + ["brand"])
            elif self.typed(b, {"Brand", "Organization"}, path + ["brand"]):
                self.props(b, PROPS["Brand"], path + ["brand"])
                self.text(b, "name", path + ["brand"], required=True)
        w = self.ident.who(obj)
        counted = False
        for key in ("offers", "review", "aggregateRating"):
            if key not in obj:
                continue
            v = obj[key]
            if w != "other" and key != "offers":
                self.add(WHO[w], path + [key])
                counted = True
                continue
            if key == "aggregateRating":
                self.aggregate(v, path + [key])
            elif type(v) is list:
                if not v:
                    self.add("invalid_value", path + [key])
                    continue
                for k, x in enumerate(v):
                    (self.offer if key == "offers" else self.review)(x, path + [key, k])
            else:
                (self.offer if key == "offers" else self.review)(v, path + [key])
            if type(v) in (dict, list) and v:
                counted = True
        if not counted and not as_item:
            self.add("missing_required", path + ["offers|review|aggregateRating"])

    def faq(self, obj, path):
        self.props(obj, PROPS["FAQPage"] | {"@context"}, path)
        if "mainEntity" not in obj:
            self.add("missing_required", path + ["mainEntity"])
            return
        me = obj["mainEntity"]
        items = [(path + ["mainEntity", k], q) for k, q in enumerate(me)] if type(me) is list else \
            [(path + ["mainEntity"], me)]
        if not items:
            self.add("invalid_value", path + ["mainEntity"])
        for p, q in items:
            if type(q) is not dict:
                self.add("invalid_value", p)
                continue
            if not self.typed(q, {"Question"}, p):
                continue
            self.props(q, PROPS["Question"], p)
            good = self.text(q, "name", p, required=True, seen=False)
            a = q.get("acceptedAnswer")
            if "acceptedAnswer" not in q:
                self.add("missing_required", p + ["acceptedAnswer"])
                good = False
            elif type(a) is not dict:
                self.add("invalid_value", p + ["acceptedAnswer"])
                good = False
            elif self.typed(a, {"Answer"}, p + ["acceptedAnswer"]):
                self.props(a, PROPS["Answer"], p + ["acceptedAnswer"])
                good = self.text(a, "text", p + ["acceptedAnswer"], required=True, seen=False) and good
            else:
                good = False
            if good and self.vis is not None and not any(
                    _n(v["question"]) == _n(q["name"]) and _n(v["answer"]) == _n(a["text"]) for v in self.vis["faq"]):
                self.add("not_on_page", p)

    def crumbs(self, obj, path):
        self.props(obj, PROPS["BreadcrumbList"] | {"@context"}, path)
        if "itemListElement" not in obj:
            self.add("missing_required", path + ["itemListElement"])
            return
        items = obj["itemListElement"]
        if type(items) is not list or not items:
            self.add("invalid_value", path + ["itemListElement"])
            return
        for k, li in enumerate(items):
            p = path + ["itemListElement", k]
            if type(li) is not dict:
                self.add("invalid_value", p)
                continue
            if not self.typed(li, {"ListItem"}, p):
                continue
            self.props(li, PROPS["ListItem"], p)
            if "position" not in li:
                self.add("missing_required", p + ["position"])
            elif type(li["position"]) is not int or li["position"] != k + 1:
                self.add("invalid_value", p + ["position"])
            good = self.text(li, "name", p, required=True, seen=False)
            if "item" in li:
                if type(li["item"]) is not str or not li["item"]:
                    self.add("invalid_value", p + ["item"])
                    good = False
                elif _bad(li["item"]):
                    self.add("unsafe_text", p + ["item"])
                    good = False
            elif k != len(items) - 1:
                self.add("missing_required", p + ["item"])
                good = False
            if good and self.vis is not None:
                shown = self.vis["breadcrumb"]
                if k >= len(shown) or _n(shown[k]["name"]) != _n(li["name"]) or shown[k]["href"] != li.get("item"):
                    self.add("not_on_page", p)
        if self.vis is not None and len(items) != len(self.vis["breadcrumb"]):
            self.add("not_on_page", path + ["itemListElement"])


def _no_dup(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _bad_constant(_name):
    raise ValueError("not JSON")


def _load(text):
    try:
        return json.loads(expand(text), object_pairs_hook=_no_dup, parse_constant=_bad_constant)
    except (ValueError, RecursionError):
        return None


def _all_strings(x):
    if type(x) is dict:
        return [s for k, v in x.items() for s in [k] + _all_strings(v)]
    if type(x) is list:
        return [s for v in x for s in _all_strings(v)]
    return [x] if type(x) is str else []


STAR_WORDS = ("rating", "review", "interactionstatistic", "interactioncounter")


def _starry(t):
    return type(t) is str and any(w in t.lower() for w in STAR_WORDS)


def _stars(x, path):
    """AEGIS X3 round 9: the topmost places rating or review markup sits: a node typed (by @type, or "type") with a
    rating or review word; a key holding one; an @context holding one anywhere."""
    if type(x) is list:
        return [q for i, v in enumerate(x) for q in _stars(v, path + [i])]
    if type(x) is not dict:
        return []
    t = x["@type"] if "@type" in x else x.get("type")
    if any(_starry(y) for y in ([t] if type(t) is str else t if type(t) is list else [])):
        return [path]
    found = []
    for k, v in x.items():
        if k == "@context":
            if any(_starry(y) for y in _all_strings(v)):
                found.append(path + [k])
        elif _starry(k):
            found.append(path + [k])
        else:
            found += _stars(v, path + [k])
    return found


def check_script(text: str, vis, ident=None) -> list[tuple]:
    ident = ident if ident is not None else Ident(set(), [], None, False)
    out = _check_one(text, vis, ident)
    if not {c for c, _ in out} - SOFT:            # round 9: never valid, on any page
        doc = _load(text)
        if doc is not None:
            out = out + [("rating_needs_person", p) for p in _stars(doc, [])]
    return out


def price_range_ok(v):
    """Round 11: "$".."$$$$", or two amounts joined by a dash with a currency ("$" before either or both amounts, or
    a three-letter code before the first or after the last)."""
    if type(v) is not str:
        return False
    v = v.strip()
    if v and set(v) == {"$"}:
        return len(v) <= 4
    amt = r"[0-9]+(\.[0-9][0-9]?)?"            # round 12: ASCII digits only
    dash = r" ?[-\u2013] ?"
    m = re.fullmatch(r"(\$|([A-Z]{3}) ?)" + amt + dash + r"\$?" + amt, v)
    if m:
        return m.group(2) is None or m.group(2) in CURRENCIES
    m = re.fullmatch(amt + dash + amt + r" ?([A-Z]{3})", v)
    return bool(m) and m.group(m.lastindex) in CURRENCIES


CURRENCIES = set("""AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD
CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP
GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW
KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN
NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL
SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS VED VES
VND VUV WST XAF XAG XAU XBA XBB XBC XBD XCD XDR XOF XPD XPF XPT XSU XTS XUA XXX YER ZAR ZMW ZWG ZWL""".split())


HIDDEN = {0xAD, 0x34F, 0x61C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0} | set(range(0x180B, 0x1810)) | \
    set(range(0xFE00, 0xFE10)) | set(range(0x2060, 0x2070)) | set(range(0xE0000, 0xE1000))


def _seen_id(i):
    """Round 12: what is left of an @id once format and default-ignorable characters and outer spaces are gone."""
    return "".join(ch for ch in i if ord(ch) not in HIDDEN and unicodedata.category(ch) != "Cf").strip()


def _bad_ids(x, path, c):
    """Round 11: any @id that is not non-empty text."""
    if type(x) is list:
        for i, y in enumerate(x):
            _bad_ids(y, path + [i], c)
    elif type(x) is dict:
        if "@id" in x and not (type(x["@id"]) is str and _seen_id(x["@id"])):
            c.add("invalid_value", path + ["@id"])
        for k, y in x.items():
            if k != "@context":
                _bad_ids(y, path + [k], c)


def _check_one(text: str, vis, ident) -> list[tuple]:
    raw = expand(text)
    if _breaks(raw) or _breaks(re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)),
                                      raw.replace("\\/", "/"))):
        return [("script_breakout", [])]
    doc = _load(text)
    if doc is None:
        return [("unparseable_json", [])]
    if any(_breaks(s) for s in _all_strings(doc)):
        return [("script_breakout", [])]
    c = _Checker(vis, ident if ident is not None else Ident(set(), [], None, False))
    if vis is None:
        c.add("page_content_unavailable", [])
    if type(doc) is not dict or "@graph" in doc:
        c.add("unsupported_shape", [])
        return c.out
    if type(doc.get("@context")) is not str or doc["@context"] not in CONTEXTS:
        c.add("bad_context", ["@context"])
    _bad_ids(doc, [], c)
    # round 11: every listed type's rules; one with no rules here (or no type) is unknown
    ts = _tlist(doc.get("@type"))
    orgs = [t for t in ts if t in BUSINESS]
    runs = {"Product": lambda: c.product(doc, []), "FAQPage": lambda: c.faq(doc, []),
            "BreadcrumbList": lambda: c.crumbs(doc, []), "Review": lambda: c.review(doc, [], top=True),
            "AggregateRating": lambda: c.aggregate(doc, [], top=True)}
    ok_keys = set()
    if orgs:
        loc = any(t in LOCAL_FAMILY for t in orgs)
        c.org(doc, [], orgs[0], loc)
        ok_keys |= PROPS["org"] | {"@context"} | ({"priceRange"} if loc else set())
    for t in runs:
        if t in ts:
            runs[t]()
            ok_keys |= PROPS[t] | {"@context"}
    out = [x for x in c.out if x != ("unknown_type", ["@type"])]
    if not ts or any(t not in BUSINESS and t not in runs for t in ts):
        out.append(("unknown_type", ["@type"]))
    if (1 if orgs else 0) + sum(t in runs for t in ts) > 1:
        out = [x for x in out if not (x[0] == "unknown_property" and len(x[1]) == 1 and x[1][0] in ok_keys)]
    once = []
    for x in out:
        if x not in once:
            once.append(x)
    return once


def derive_validation(page: dict) -> list[dict]:
    ident = _ident(page, page["existing_jsonld"])
    rows = []
    for k, text in enumerate(page["existing_jsonld"]):
        f = check_script(text, page["visible"], ident)
        codes = {x for x, _ in f}
        rows.append({"index": k, "verdict": "invalid" if codes - SOFT else "needs_review" if codes else "valid",
                     "findings": sorted(({"code": x, "path": p} for x, p in f),
                                        key=lambda r: (r["code"], common.canonical_json(r["path"])))})
    return rows


def check(pages: list[dict], key: list[dict]) -> list[str]:
    errors: list[str] = []
    if sorted(p["page_id"] for p in pages) != sorted(k["page_id"] for k in key) or \
            len({k["page_id"] for k in key}) != len(key):
        errors.append("X3: answer rows do not match the pages one to one")
    by_id = {k["page_id"]: k for k in key}
    for p in pages:
        k = by_id.get(p["page_id"])
        if k is None:
            continue
        blocks, refusals = derive_generation(p)
        want = {"page_id": p["page_id"], "case": k.get("case"), "blocks": blocks, "refusals": refusals,
                "validation": derive_validation(p)}
        if common.differs(k, want):
            errors.append(f"X3 {p['page_id']}: key differs from the page ({k.get('case')})")
    return errors
