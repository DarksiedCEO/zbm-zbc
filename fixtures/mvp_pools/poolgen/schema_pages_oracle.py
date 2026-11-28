"""Independent oracle for the SEO-X3 schema pages: re-derives every block, refusal and validation row from the page.

It reads only the page record (client data, visible content model, requested types, statuses and the existing
scripts) and applies this module's own reading of the rules in ``schema_pages``' docstring. It shares nothing with the
generator or the agent beyond ``common``.
"""

from __future__ import annotations

import json
import math
from urllib.parse import urljoin
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from . import common

ORG = {"Dentist", "Plumber", "HVACBusiness", "AutoRepair", "Restaurant", "InsuranceAgency", "LegalService",
       "HealthAndBeautyBusiness", "LocalBusiness"}
TYPES = ORG | {"Organization", "Product", "FAQPage", "BreadcrumbList"}
CONTEXTS = {"https://schema.org", "https://schema.org/", "http://schema.org", "http://schema.org/"}
SOFT = {"unknown_type", "unknown_property", "page_content_unavailable", "case_differs", "value_needs_review",
        "unsupported_shape"}
NUM = re.compile(r"\d+(\.\d+)?")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
PROPS = {
    "org": {"@type", "@id", "name", "address", "telephone", "url", "logo", "image", "sameAs", "description",
            "aggregateRating", "review"},
    "Product": {"@type", "@id", "name", "description", "image", "sku", "brand", "offers", "aggregateRating", "review"},
    "Offer": {"@type", "price", "priceCurrency"},
    "AggregateRating": {"@type", "ratingValue", "reviewCount", "ratingCount", "bestRating", "worstRating",
                        "itemReviewed"},
    "Review": {"@type", "author", "reviewRating", "reviewBody", "datePublished", "itemReviewed"},
    "Rating": {"@type", "ratingValue", "bestRating", "worstRating"},
    "author": {"@type", "name"}, "Brand": {"@type", "name"},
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
    if t != "Organization" and biz["price_range"] is not None:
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


def _product(p, vis, biz_name=None):
    T, out, refs = "Product", {"@type": "Product"}, []
    own = biz_name is not None and _ikey(p["name"]) == _ikey(biz_name)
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
    if any(_dec(x["amount"]) == Decimal(p["price"]) and x["currency"] == p["currency"] for x in vis["prices"]):
        out["offers"] = {"@type": "Offer", "price": p["price"], "priceCurrency": p["currency"]}
    else:
        refs.append(_ref(T, "offers", "not_on_page"))
    r = p["rating"]
    if r is not None and own:
        refs.append(_ref(T, "aggregateRating", "self_serving_review"))
    elif r is not None:
        sm = vis["rating_summary"]
        if _rating_fake(r["ratingValue"], r["reviewCount"], r["source"], vis, True):
            refs.append(_ref(T, "aggregateRating", "fake_rating"))
        elif sm is not None and Decimal(sm["ratingValue"]) == Decimal(r["ratingValue"]) \
                and sm["reviewCount"] == r["reviewCount"] and _five(sm.get("bestRating")):
            out["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": r["ratingValue"],
                                      "reviewCount": r["reviewCount"]}
        else:
            refs.append(_ref(T, "aggregateRating", "not_on_page"))
    revs = []
    if own and p["reviews"]:
        refs.append(_ref(T, "review", "self_serving_review"))
    for k, rv in enumerate([] if own else p["reviews"] or []):
        if rv["source"] != "customer" or not (Decimal(1) <= Decimal(rv["ratingValue"]) <= Decimal(5)):
            refs.append(_ref(T, "review", "fake_review", k))
        elif _review_seen(rv["author"], rv["ratingValue"], rv["body"], rv["datePublished"], vis):
            revs.append({"@type": "Review", "author": {"@type": "Person", "name": rv["author"]},
                         "reviewRating": {"@type": "Rating", "ratingValue": rv["ratingValue"]},
                         "reviewBody": rv["body"], "datePublished": rv["datePublished"]})
        else:
            refs.append(_ref(T, "review", "not_on_page", k))
    if revs:
        out["review"] = revs
    if "name" not in out or not ({"offers", "aggregateRating", "review"} & set(out)):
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
            b, r = _product(src, vis, (c["business"] or {}).get("name"))
        elif t == "FAQPage":
            b, r = _faq(src, vis)
        elif t == "BreadcrumbList":
            b, r = _crumbs(src, vis)
        else:
            b, r = _business(t, src, vis)
        refs += r
        if b is not None:
            blocks.append(b)
    refs.sort(key=lambda x: (x["type"], x["property"], -1 if x["ref"] is None else x["ref"], x["reason"]))
    return blocks, refs


# -------------------------------------------------------------------------------------------- validation
def _tlist(v):
    if type(v) is str:
        return [v]
    if type(v) is list and v and all(type(x) is str for x in v):
        return list(v)
    return []


def _ikey(v):
    return _n(v).casefold() if type(v) is str and _n(v) else None


class _Checker:
    def __init__(self, vis, names, ids, base=None):
        self.vis, self.out, self.names, self.ids, self.base = vis, [], names, ids, base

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
        if not set(_tlist(obj["@type"])) & set(want):
            self.add("unknown_type", path + ["@type"])
            return False
        return True

    def is_biz(self, obj) -> bool:
        return bool(set(_tlist(obj.get("@type"))) & (ORG | {"Organization"})) or \
            (type(obj.get("@id")) is str and obj["@id"] and _resolve(self.base, obj["@id"]) in self.ids) or \
            _ikey(obj.get("name")) in self.names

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
        if self.is_biz(item):
            self.add("self_serving_review", path)
            return "self"
        if "Product" in _tlist(item.get("@type")):
            self.product(item, path, as_item=True)
            return "product"
        self.add("unknown_type", path + ["@type"])
        return "other"

    def org(self, obj, path, top_type):
        self.props(obj, PROPS["org"] | {"@context"} | ({"priceRange"} if top_type != "Organization" else set()), path)
        self.text(obj, "name", path, required=True)
        if "address" in obj:
            a = obj["address"]
            if type(a) is not dict:
                self.add("invalid_value", path + ["address"])
            elif self.typed(a, {"PostalAddress"}, path + ["address"]):
                self.props(a, PROPS["PostalAddress"], path + ["address"])
                for part in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry"):
                    self.text(a, part, path + ["address"])
        elif top_type != "Organization":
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
        if top_type != "Organization":
            self.text(obj, "priceRange", path)
        if "sameAs" in obj:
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
        own = self.is_biz(obj)
        counted = False
        for key in ("offers", "review", "aggregateRating"):
            if key not in obj:
                continue
            v = obj[key]
            if own and key != "offers":
                self.add("self_serving_review", path + [key])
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


def _resolve(base, ident):
    return urljoin(base, ident) if base else ident


def check_script(text: str, vis, names=frozenset(), ids=frozenset(), base=None) -> list[tuple]:
    raw = expand(text)
    if _breaks(raw) or _breaks(re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), raw)):
        return [("script_breakout", [])]
    doc = _load(text)
    if doc is None:
        return [("unparseable_json", [])]
    if any(_breaks(s) for s in _all_strings(doc)):
        return [("script_breakout", [])]
    c = _Checker(vis, set(names), set(ids), base)
    if vis is None:
        c.add("page_content_unavailable", [])
    if type(doc) is not dict or "@graph" in doc:
        c.add("unsupported_shape", [])
        return c.out
    if doc.get("@context") not in CONTEXTS:
        c.add("bad_context", ["@context"])
    ts = _tlist(doc.get("@type"))
    orgs = [t for t in ts if t in ORG | {"Organization"}]
    if orgs:
        c.org(doc, [], orgs[0])
    elif ts == ["Product"]:
        c.product(doc, [])
    elif ts == ["FAQPage"]:
        c.faq(doc, [])
    elif ts == ["BreadcrumbList"]:
        c.crumbs(doc, [])
    elif ts == ["Review"]:
        c.review(doc, [], top=True)
    elif ts == ["AggregateRating"]:
        c.aggregate(doc, [], top=True)
    else:
        c.add("unknown_type", ["@type"])
    return c.out


def derive_validation(page: dict) -> list[dict]:
    names, ids = set(), set()
    client = page["client"]
    if page["client_status"] == "ok" and client and client["business"] and _ikey(client["business"].get("name")):
        names.add(_ikey(client["business"]["name"]))
    def visit(x):                    # every business node, at any depth, but not a brand or an author
        if type(x) is list:
            for v in x:
                visit(v)
        elif type(x) is dict:
            if set(_tlist(x.get("@type"))) & (ORG | {"Organization"}):
                if _ikey(x.get("name")):
                    names.add(_ikey(x["name"]))
                if type(x.get("@id")) is str and x["@id"]:
                    ids.add(_resolve(page["url"], x["@id"]))
            for k, v in x.items():
                if k not in ("brand", "author"):
                    visit(v)
    for text in page["existing_jsonld"]:
        visit(_load(text))
    rows = []
    for k, text in enumerate(page["existing_jsonld"]):
        f = check_script(text, page["visible"], names, ids, page["url"])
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
