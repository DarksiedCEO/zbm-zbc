"""One page's facts from its bytes. Pure and bounded; runs in the reader's child process (arachne.readers).

The certified parser (primitives.parse) keeps 2,000 links, ignores <base> and drops a link that is never closed: right
for a sample audit, not for a crawl that must miss nothing. JSON-LD stays with the certified rule table."""

from __future__ import annotations

import codecs
import hashlib
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from arachne.urls import BadUrl, absolute, parse
from primitives.parse import MAX_JSONLD_BLOCKS, MAX_JSONLD_BYTES, validate_jsonld

LINKS_MAX, IMAGES_MAX, SMALL_MAX, FORMS_MAX, FIELDS_MAX = 20_000, 5_000, 1_000, 100, 100
TEXT_MAX, SHORT = 200_000, 500
BLOCKS = frozenset(
    "address article aside blockquote body br button caption dd details div dl dt fieldset figcaption figure "
    "footer form h1 h2 h3 h4 h5 h6 header hr html iframe img input label legend li main nav ol option p "
    "pre section select summary table tbody td textarea tfoot th thead title tr ul video".split())
HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
SILENT = ("script", "style", "noscript", "template", "svg")
IN_HEAD = frozenset("html head title meta link script style noscript base template".split())
LANDMARKS = {"nav": "navigation", "header": "header", "footer": "footer", "aside": "sidebar", "main": "content",
             "article": "content"}
ROLES = {"navigation": "navigation", "banner": "header", "contentinfo": "footer", "complementary": "sidebar",
         "main": "content", "article": "content"}
VOID = frozenset("area base br col embed hr img input link meta source track wbr".split())
MICRODATA = ("name", "telephone", "streetaddress", "addresslocality", "addressregion", "postalcode", "address")
UNSAFE = re.compile(r"log-?out|sign-?out|delete|remove|unsubscribe|cancel|destroy|checkout|cart|purchase|order", re.I)
PHONE = re.compile(r"(?<![\d.\-/])(?:\+?1[ .\-]?)?(?:\(\d{3}\) ?|\d{3}[ .\-])\d{3}[ .\-]\d{4}(?![\d\-])")
ENCODINGS = frozenset("utf-8 utf-16-le utf-16-be utf-16 cp1250 cp1251 cp1252 cp1253 cp1254 cp1255 cp1256 cp1257 cp1258 "
                      "cp874 cp866 iso8859-2 iso8859-3 iso8859-4 iso8859-5 iso8859-6 iso8859-7 iso8859-8 iso8859-10 "
                      "iso8859-13 iso8859-14 iso8859-15 iso8859-16 koi8-r koi8-u mac-roman shift_jis cp932 euc_jp "
                      "iso2022_jp euc_kr cp949 gb2312 gbk gb18030 big5 big5hkscs".split())
_META_CHARSET = re.compile(rb"<meta[^>]{0,300}?charset\s*=\s*[\"']?\s*([A-Za-z0-9_:.\-]{1,40})", re.I)
_LINK_HEADER = re.compile(r"<([^<>]{1,2000})>([^<]{0,500})")


def _codec(label: str | None) -> str | None:
    """Only text encodings a browser knows. Python also has "encodings" that are programs (unicode_escape, zip)."""
    try:
        name = codecs.lookup((label or "").strip().strip("\"'")).name
    except (LookupError, ValueError):
        return None
    name = {"iso8859-1": "cp1252", "ascii": "cp1252"}.get(name, name)      # what browsers read under those names
    return name if name in ENCODINGS else None


def decode(body: bytes, content_type: str) -> tuple[str, str, str]:
    """(text, encoding, where the encoding was named)."""
    for mark, name in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                       (codecs.BOM_UTF16_BE, "utf-16-be")):
        if body.startswith(mark):
            return body[len(mark):].decode(name, errors="replace"), name, "bom"
    m = re.search(r"charset\s*=\s*([^;\s]+)", content_type, re.I)
    if m and (name := _codec(m.group(1))):
        return body.decode(name, errors="replace"), name, "header"
    m = _META_CHARSET.search(body[:4096])
    if m and (name := _codec(m.group(1).decode("ascii"))):
        name = "utf-8" if name.startswith("utf-16") else name              # it was readable as ASCII, so it is not
        return body.decode(name, errors="replace"), name, "meta"
    try:
        return body.decode("utf-8"), "utf-8", "default"
    except UnicodeDecodeError:
        return body.decode("cp1252", errors="replace"), "cp1252", "default"


def _clean(text: str, limit: int = SHORT) -> str:
    return " ".join(text.split())[:limit]


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.titles: list[str] = []
        self.metas: list[dict] = []
        self.rels: list[dict] = []
        self.links: list[dict] = []
        self.links_total = self.images_total = self.scripts = self.mailto = 0
        self.images: list[dict] = []
        self.headings: list[dict] = []
        self.forms: list[dict] = []
        self.assets: list[str] = []
        self.jsonld: list[str] = []
        self.jsonld_count = 0
        self.props: list[tuple[str, str]] = []
        self.base: str | None = None
        self.lang: str | None = None
        self.text: list[str] = []
        self.size = 0
        self.silent: list[str] = []
        self.skeleton: list[str] = []
        self.depth = 0
        self.body = False
        self.title: list[str] | None = None
        self.link: dict | None = None
        self.heading: dict | None = None
        self.form: dict | None = None
        self.prop: tuple[str, str, list[str]] | None = None
        self.ld: list[str] | None = None
        self.places: list[list] = []                   # [tag, place, how many of that tag are open inside]
        self.times: list[str] = []

    # -------------------------------------------------------------------------------------------- open and close

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a: dict[str, str | None] = {}
        for k, v in attrs:
            a.setdefault(k, v)                         # the first of a repeated attribute counts, as in a browser
        self.body = self.body or tag not in IN_HEAD
        if "template" in self.silent and tag != "template":
            return
        if tag in BLOCKS:
            self.handle_data(" ")
        self._enter(tag, a)
        if "svg" not in self.silent:
            self._skeleton(tag, a)
            handler = getattr(self, "open_" + tag, None)
            if handler:
                handler(a)
            elif tag in HEADINGS:
                self._close_heading()
                self.heading = {"level": int(tag[1]), "text": [], "alt": []}
        if tag in SILENT:
            self.silent.append(tag)
        name = (a.get("itemprop") or "").lower()
        if name in MICRODATA and len(self.props) < SMALL_MAX:
            if a.get("content") is not None:
                self.props.append((name, _clean(a["content"] or "")))
            elif self.prop is None and tag not in ("img", "meta", "link"):
                self.prop = (tag, name, [])

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        self.handle_starttag(tag, attrs)               # <a/> does not close itself in HTML; <svg/> does
        if tag == "svg":
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.places and self.places[-1][0] == tag:
            self.places[-1][2] -= 1
            if self.places[-1][2] == 0:
                self.places.pop()
        if tag in self.silent:
            del self.silent[self.silent.index(tag):]
        if tag in ("div", "main", "section", "article", "header", "footer", "nav", "ul", "table"):
            self.depth = max(0, self.depth - 1)
        if tag in BLOCKS:
            self.handle_data(" ")
        if self.prop is not None and tag == self.prop[0]:
            self.props.append((self.prop[1], _clean("".join(self.prop[2]))))
            self.prop = None
        if tag == "a":
            self._close_link()
        elif tag in HEADINGS:
            self._close_heading()
        elif tag == "title" and self.title is not None:
            self.titles.append(_clean("".join(self.title), 1000))
            self.title = None
        elif tag == "form":
            self.form = None
        elif tag == "script" and self.ld is not None:
            self.jsonld_count += 1
            if len(self.jsonld) < MAX_JSONLD_BLOCKS:
                self.jsonld.append("".join(self.ld)[:MAX_JSONLD_BYTES + 1])
            self.ld = None

    def handle_data(self, data: str) -> None:
        if self.ld is not None:
            self.ld.append(data)
        elif self.title is not None:
            self.title.append(data[:2000])
        elif not self.silent:
            if self.size < TEXT_MAX and self.body:
                self.text.append(data[:TEXT_MAX - self.size])
                self.size += len(data)
            for part in (self.link, self.heading):
                if part is not None:
                    part["text"].append(data[:SHORT])
            if self.prop is not None:
                self.prop[2].append(data[:SHORT])

    def finish(self) -> None:
        """What was never closed still counts: a browser shows it too."""
        self._close_link()
        self._close_heading()
        if self.title is not None:
            self.titles.append(_clean("".join(self.title), 1000))

    def _close_link(self) -> None:
        if self.link is not None and len(self.links) < LINKS_MAX:
            self.links.append(self.link)
        self.link = None

    def _close_heading(self) -> None:
        if self.heading is not None and len(self.headings) < SMALL_MAX:
            self.headings.append({"level": self.heading["level"], "text": _clean("".join(self.heading["text"])),
                                  "alt": _clean(" ".join(self.heading["alt"]))})
        self.heading = None

    def _enter(self, tag: str, a: dict) -> None:
        """Which part of the page this is, by its landmarks. No landmark, no guess."""
        if tag in VOID:
            return
        names = f"{a.get('id') or ''} {a.get('class') or ''}".lower()
        place = "comment" if "comment" in names else ROLES.get((a.get("role") or "").lower()) or LANDMARKS.get(tag)
        if place == "header" and any(p[1] == "content" for p in self.places):
            place = "content"                          # an article's own header is not the site's
        if place and len(self.places) < 200:
            self.places.append([tag, place, 1])
        elif self.places and self.places[-1][0] == tag:
            self.places[-1][2] += 1

    def open_time(self, a: dict) -> None:
        if a.get("datetime") and len(self.times) < 10:
            self.times.append(_clean(a["datetime"], 40))

    def _skeleton(self, tag: str, a: dict) -> None:
        """The page's frame, by which pages of one template are recognised: its outer boxes, not what fills them."""
        if tag in ("div", "main", "section", "article", "header", "footer", "nav", "ul", "table"):
            self.depth += 1
            if self.depth <= 3 and len(self.skeleton) < 60:
                mark = f"{tag}#{a.get('id') or ''}.{((a.get('class') or '').split() or [''])[0]}"
                mark = re.sub(r"\d+", "0", mark)[:80]
                if not self.skeleton or self.skeleton[-1] != mark:
                    self.skeleton.append(mark)

    # ----------------------------------------------------------------------------------------------- single tags

    def open_html(self, a: dict) -> None:
        self.lang = self.lang or _clean(a.get("lang") or "", 35) or None

    def open_base(self, a: dict) -> None:
        self.base = self.base or a.get("href")

    def open_title(self, a: dict) -> None:
        self.title = []

    def open_meta(self, a: dict) -> None:
        if len(self.metas) < SMALL_MAX:
            self.metas.append({k: (a.get(k) or "")[:2000] for k in ("name", "property", "http-equiv", "content")})

    def open_link(self, a: dict) -> None:
        rel = (a.get("rel") or "").lower().split()
        if len(self.rels) < SMALL_MAX:
            self.rels.append({"rel": rel, "href": a.get("href"), "hreflang": a.get("hreflang"), "body": self.body})
        if "stylesheet" in rel and a.get("href") and len(self.assets) < SMALL_MAX:
            self.assets.append(a["href"])

    def open_a(self, a: dict) -> None:
        self._close_link()                             # <a href=1>one<a href=2>two: the second closes the first
        if a.get("href") is not None:
            self._new_link(a["href"] or "", a, "a")

    def open_area(self, a: dict) -> None:
        if a.get("href") is not None:
            self._new_link(a["href"] or "", a, "area")
            self.link["alt"].append(a.get("alt") or "")
            self._close_link()

    def open_iframe(self, a: dict) -> None:
        if a.get("src"):
            kept, self.link = self.link, None
            self._new_link(a["src"], a, "iframe")
            self._close_link()
            self.link = kept

    def _new_link(self, href: str, a: dict, kind: str) -> None:
        self.links_total += 1
        self.link = {"href": href[:4000], "rel": _clean((a.get("rel") or "").lower(), 100), "kind": kind, "text": [],
                     "alt": [], "place": self.places[-1][1] if self.places else "unknown"}

    def open_img(self, a: dict) -> None:
        self.images_total += 1
        alt = _clean(a["alt"] or "") if "alt" in a else None
        if len(self.images) < IMAGES_MAX:
            self.images.append({"href": (a.get("src") or "")[:4000], "alt": alt})
        for part in (self.link, self.heading):
            if part is not None and alt:
                part["alt"].append(alt)

    def open_script(self, a: dict) -> None:
        kind = (a.get("type") or "").split(";")[0].strip().lower()
        if kind == "application/ld+json":
            self.ld = []
        elif kind in ("", "module", "text/javascript", "application/javascript"):
            self.scripts += 1
            if a.get("src") and len(self.assets) < SMALL_MAX:
                self.assets.append(a["src"])

    def open_form(self, a: dict) -> None:
        self.form = {"action": a.get("action"), "method": (a.get("method") or "get").strip().upper()[:10], "fields": [],
                     "password": False}
        if len(self.forms) < FORMS_MAX:
            self.forms.append(self.form)

    def _field(self, a: dict, kind: str) -> None:
        if self.form is not None and len(self.form["fields"]) < FIELDS_MAX:
            self.form["fields"].append({"name": _clean(a.get("name") or "", 100), "type": kind})
            self.form["password"] = self.form["password"] or kind == "password"

    def open_input(self, a: dict) -> None:
        self._field(a, _clean((a.get("type") or "text").lower(), 20))

    def open_select(self, a: dict) -> None:
        self._field(a, "select")

    def open_textarea(self, a: dict) -> None:
        self._field(a, "textarea")


# ---------------------------------------------------------------------------------------------------- the extract

def _web(base: str, href: str | None) -> str | None:
    """The address as written, made absolute (its query untouched: the record shows what the page says)."""
    try:
        parse(href or "", base)
        return absolute(href or "", base).split("#", 1)[0]
    except BadUrl:
        return None


def _links(page: _Page, base: str) -> tuple[list[dict], list[dict], int, int, int]:
    links, tels, mails, unreadable, other = [], [], 0, 0, 0
    for raw in page.links:
        href, text = raw["href"].strip(), _clean("".join(raw["text"]), 300)
        scheme = href.split(":", 1)[0].lower() if ":" in href else ""
        if scheme == "tel":
            number = re.sub(r"[^\d+]", "", href[4:].split(";")[0])
            tels.append({"href": href[:200], "number": number[:1] + number[1:].replace("+", ""), "text": text})
        elif scheme in ("mailto", "sms", "javascript", "data", "about", "blob", "whatsapp", "fax", "callto"):
            mails += scheme == "mailto"
            other += scheme != "mailto"
        elif (url := _web(base, href)) is None:
            unreadable += 1
        else:
            links.append({"url": url, "text": text, "alt": _clean(" ".join(raw["alt"]), 300), "rel": raw["rel"],
                          "nofollow": "nofollow" in raw["rel"].split(), "kind": raw["kind"], "place": raw["place"]})
    return links, tels, mails, unreadable, other


def _form(raw: dict, base: str) -> dict:
    action = (raw["action"] or "").strip()
    scheme = action.split(":", 1)[0].lower() if ":" in action.split("/", 1)[0] else ""
    url = _web(base, action)
    if not action or action.startswith("#"):
        kind, action = "same_page", base
    elif scheme in ("javascript", "mailto"):
        kind = scheme
    elif url is None:
        kind = "other"
    else:
        kind, action = "http", url
    why = "NOT_HTTP" if kind not in ("http", "same_page") else "POST" if raw["method"] != "GET" else \
        "UNSAFE_NAME" if UNSAFE.search(urlsplit(action).path + "?" + urlsplit(action).query) else None
    return {**raw, "action": action[:2000], "action_kind": kind,
            "check": {"state": "NOT_CHECKED", "why": why} if why else {"state": "TO_CHECK"}}


def _link_header(value: str, base: str) -> list[dict]:
    out = []
    for href, params in _LINK_HEADER.findall(value):
        rel = re.search(r"rel\s*=\s*\"?([^\";,]+)", params, re.I)
        lang = re.search(r"hreflang\s*=\s*\"?([^\";,]+)", params, re.I)
        out.append({"rel": rel.group(1).lower().split() if rel else [], "href": href, "body": False,
                    "hreflang": lang.group(1) if lang else None})
    return out


def _nap(page: _Page, jsonld: list[dict], tels: list[dict], text: str) -> dict:
    phones, addresses, names = {}, {}, {}
    for block in jsonld:
        for node in block["nodes"]:
            p = node["props"]
            place = ", ".join(p[k] for k in ("street_address", "locality", "region", "postal_code") if p[k])
            for into, value in ((phones, p["telephone"]), (addresses, place), (names, p["name"])):
                if value:
                    into.setdefault(value, "jsonld")
    for tel in tels:
        if tel["number"]:
            phones.setdefault(tel["number"], "tel")
    parts = {}
    for name, value in page.props:
        if value and name in ("telephone", "name"):
            (phones if name == "telephone" else names).setdefault(value, "microdata")
        elif value:
            parts.setdefault(name, value)
    if place := ", ".join(parts[k] for k in MICRODATA[2:6] if k in parts) or parts.get("address"):
        addresses.setdefault(place, "microdata")
    for number in PHONE.findall(text)[:50]:
        phones.setdefault(number, "text")
    return {k: [{"value": v, "source": s} for v, s in list(found.items())[:50]]
            for k, found in (("phones", phones), ("addresses", addresses), ("names", names))}


def _refresh(metas: list[dict], header: str, base: str) -> dict | None:
    values = [m["content"] for m in metas if m["http-equiv"].lower() == "refresh"] + [header]
    for value in values:
        if m := re.match(r"\s*(\d{1,9})(?:\.\d*)?\s*(?:[;,]\s*(?:url\s*=)?\s*[\"']?([^\"']*))?", value, re.I):
            return {"seconds": int(m.group(1)), "url": _web(base, m.group(2)) if m.group(2) else None}
    return None


def extract(body: bytes, url: str, headers: dict) -> dict:
    content_type = headers.get("content-type", "")
    html, encoding, source = decode(body, content_type)
    page, errors = _Page(), []
    try:
        page.feed(html)
        page.close()
    except (AssertionError, ValueError, RecursionError) as exc:            # kept: what was read up to there
        errors.append(type(exc).__name__)
    page.finish()
    base = _web(url, page.base) or url
    links, tels, mails, unreadable, other = _links(page, base)
    rels = page.rels + _link_header(headers.get("link", ""), url)
    declared = [(r, _web(base, r["href"])) for r in rels if "canonical" in r["rel"]]
    canonicals = list(dict.fromkeys(u for r, u in declared if u and not r["body"]))
    metas = {}
    for m in page.metas:
        metas.setdefault((m["name"] or m["property"]).lower(), []).append(m["content"])
    robots = {name: sorted({d.strip().lower() for c in metas[name] for d in c.split(",") if d.strip()})
              for name in ("robots", "googlebot", "bingbot", "gptbot", "claudebot", "perplexitybot") if name in metas}
    x_robots = [d.strip().lower() for d in headers.get("x-robots-tag", "").split(",") if d.strip()]
    refresh = _refresh(page.metas, headers.get("refresh", ""), base)
    if refresh and refresh["url"]:
        links.append({"url": refresh["url"], "text": "", "alt": "", "rel": "", "nofollow": False, "kind": "refresh",
                      "place": "unknown"})
    text = " ".join("".join(page.text).split())
    jsonld = [validate_jsonld(block) for block in page.jsonld]
    blockers = []
    if {"noindex", "none"} & {*robots.get("robots", []), *robots.get("googlebot", [])}:
        blockers.append("NOINDEX_META")
    if any(d.split(":")[-1].strip() in ("noindex", "none") and d.split(":")[0] in (d, "googlebot") for d in x_robots):
        blockers.append("NOINDEX_HEADER")
    if canonicals and parse(url).key not in {parse(c).key for c in canonicals}:
        blockers.append("CANONICAL_ELSEWHERE")
    descriptions = [_clean(d, 2000) for d in metas.get("description", [])]
    return {
        "title": page.titles[0] if page.titles else None, "titles": page.titles[:20],
        "description": descriptions[0] if descriptions else None, "descriptions": descriptions[:20], "lang": page.lang,
        "robots_meta": robots, "x_robots": x_robots, "canonicals": canonicals[:50],
        "canonicals_invalid": sum(u is None for _, u in declared),
        "canonicals_in_body": sum(u is not None and r["body"] for r, u in declared),
        "hreflang": [{"hreflang": _clean(r["hreflang"], 35), "href": u} for r in rels if "alternate" in r["rel"]
                     and r["hreflang"] and (u := _web(base, r["href"]))][:500],
        "headings": page.headings, "links": links, "links_total": page.links_total, "links_unreadable": unreadable,
        "links_other": other,
        "tel": tels[:SMALL_MAX], "mailto_count": mails,
        "images": [{"url": u, "alt": i["alt"]} for i in page.images if (u := _web(base, i["href"])) and i["href"]],
        "images_total": page.images_total, "scripts": page.scripts,
        "assets": list(dict.fromkeys(u for h in page.assets if (u := _web(base, h)))),
        "forms": [_form(f, base) for f in page.forms], "jsonld": jsonld, "jsonld_raw_count": page.jsonld_count,
        "nap": _nap(page, jsonld, tels, text), "meta_refresh": refresh, "viewport": "viewport" in metas,
        "page_date": next((_clean(d, 40) for d in [*metas.get("article:published_time", []), *page.times] if d), None),
        "text": text, "text_length": len(text), "words": len(text.split()),
        "text_sha256": hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest(), "encoding": encoding,
        "encoding_source": source, "replaced_chars": html.count("\ufffd"), "indexable": not blockers,
        "index_blockers": blockers, "errors": errors, "skeleton": page.skeleton,
    }

