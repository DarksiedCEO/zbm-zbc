"""One page's facts from its bytes. Pure and bounded; runs in the reader's child process (arachne.readers).

The certified parser (primitives.parse) keeps 2,000 links, ignores <base> and drops a link that is never closed: right
for a sample audit, not for a crawl that must miss nothing. JSON-LD stays with the certified rule table."""

from __future__ import annotations

import codecs
import hashlib
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from arachne.urls import BadUrl, absolute, parse
from primitives.parse import MAX_JSONLD_BLOCKS, MAX_JSONLD_BYTES, validate_jsonld

BLOCKS_MAX, OFFERS_MAX, NODES_MAX = 4_000, 200, 5_000
LINKS_MAX, IMAGES_MAX, ASSETS_MAX, SMALL_MAX, FORMS_MAX, FIELDS_MAX = 20_000, 5_000, 5_000, 1_000, 100, 100
TEXT_MAX, SHORT = 200_000, 500
BLOCKS = frozenset(
    "address article aside blockquote body br button caption dd details div dl dt fieldset figcaption figure "
    "footer form h1 h2 h3 h4 h5 h6 header hr html iframe img input label legend li main nav ol option p "
    "pre section select summary table tbody td textarea tfoot th thead title tr ul video".split())
INSIDE_A_BLOCK = frozenset("br iframe img input label option select textarea video".split())    # these do not end one
KINDS = {"li": "list_item", "td": "table_cell", "th": "table_cell", "button": "button", "dt": "list_item",
         "dd": "list_item"} | dict.fromkeys(("h1", "h2", "h3", "h4", "h5", "h6"), "heading")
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
CODE_MAX = 50_000
_TEXT_IN_CODE = re.compile(r"\"[^\"\\\n]*(?:\\.[^\"\\\n]*)*\"|'[^'\\\n]*(?:\\.[^'\\\n]*)*'")
PRICE = ("price", "pricecurrency")
STATES = ("A[LKZR]|C[AOT]|D[CE]|FL|GA|HI|I[DLNA]|K[SY]|LA|M[EDAINSOT]|N[EVHJMYCD]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[TA]|"
          "W[AVIY]")
POSTAL = rf",? (?:{STATES}),? \d{{5}}(?:-\d{{4}})?(?!\d)"
ADDRESS = re.compile(r"(?<![\d.$-])\d{1,6}[A-Za-z]?,? [A-Z0-9][^|<>]{3,90}?" + POSTAL)
TOWN = re.compile(r"[A-Z][A-Za-z .'-]{1,40}" + POSTAL)
COPYRIGHT = re.compile(r"(?:\u00a9|\(c\)|copyright)[\s\u00a9]*(?:\d{4}(?:\s*[-\u2013]\s*\d{4})?)?[\s,]*(?:by\s+)?"
                       r"([^.|\u00b7\u2022]{2,80})", re.I)
PHONE = re.compile(r"(?<![\d.\-/])(?:\+?1[ .\-]?)?(?:\(\d{3}\) ?|\d{3}[ .\-])\d{3}[ .\-]\d{4}(?![\d\-])")
ENCODINGS = frozenset("utf-8 utf-16-le utf-16-be utf-16 cp1250 cp1251 cp1252 cp1253 cp1254 cp1255 cp1256 cp1257 cp1258 "
                      "cp874 cp866 iso8859-2 iso8859-3 iso8859-4 iso8859-5 iso8859-6 iso8859-7 iso8859-8 iso8859-10 "
                      "iso8859-13 iso8859-14 iso8859-15 iso8859-16 koi8-r koi8-u mac-roman shift_jis cp932 euc_jp "
                      "iso2022_jp euc_kr cp949 gb2312 gbk gb18030 big5 big5hkscs".split())
_META_CHARSET = re.compile(rb"<meta[^>]{0,300}?charset\s*=\s*[\"']?\s*([A-Za-z0-9_:.\-]{1,40})", re.I)
_CSS_TEXT = r""""(?:[^"\\\n]|\\.)*+"?|'(?:[^'\\\n]|\\.)*+'?"""
_CSS = re.compile(                     # comments, namespaces and texts are read so that nothing inside them counts
    rf"/\*.*?(?:\*/|\Z)|@namespace[^;]*+;?|@import\s*+(?P<sheet>{_CSS_TEXT})"
    rf"|(?<![\w-])url\(\s*+(?P<file>{_CSS_TEXT}|(?:[^\s\"'()\\]|\\[0-9a-f]{{1,6}}\s?|\\.)*+)\s*+(?:\)|\Z)"
    rf"|{_CSS_TEXT}", re.I | re.S)
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-f]{1,6})\s?|(.))", re.I | re.S)
_SRCSET = re.compile(r"[\s,]*+(\S++)((?:[^,(]|\([^)]*+\)?)*+)")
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


def _code_shape(code: str) -> str:
    """What a script is, not what it holds: the names in it, without its texts, numbers and how often they come."""
    bare = _TEXT_IN_CODE.sub(" ", code[:CODE_MAX])
    return hashlib.sha256(" ".join(sorted(set(re.findall(r"[A-Za-z_$][\w$]*", bare)))).encode()).hexdigest()[:16]


def _css_files(css: str) -> list[str]:
    """What a style sheet names by url() or @import, as written. A url(#name) is a part of the page itself."""
    def plain(m: re.Match) -> str:
        code = int(m.group(1), 16) if m.group(1) else None
        return m.group(2) if code is None else chr(code) if 0 < code < 0xD800 or 0xDFFF < code < 0x110000 else "\ufffd"
    found = (m.group("sheet") or m.group("file") for m in _CSS.finditer(css))
    texts = (f[1:].removesuffix(f[0]) if f[0] in "\"'" else f for f in found if f)
    return [_CSS_ESCAPE.sub(plain, t) for t in texts if not t.lstrip().startswith("#")]


def _srcset_files(value: str) -> list[str]:
    """The addresses of a srcset, without their sizes; one that ends with a comma has none."""
    out, at = [], 0
    while m := _SRCSET.match(value, at):
        bare = m.group(1).rstrip(",")
        out.append(bare)
        at = m.end() if bare == m.group(1) else m.end(1)
    return out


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
        self.assets: dict[str, None] = {}
        self.assets_total = 0
        self.style: list[str] | None = None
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
        self.form_ids: dict[str, dict] = {}
        self.buttons: list[tuple[str, bool]] = []      # those that name their form
        self.prop: tuple[str, str, list[str]] | None = None
        self.ld: list[str] | None = None
        self.places: list[list] = []                   # [tag, place, how many of that tag are open inside]
        self.times: list[str] = []
        self.script_sources: list[str] = []
        self.code: list[str] | None = None             # the inline script that is open
        self.code_shapes: set[str] = set()
        self.blocks: list[dict] = []
        self.now: list[str] = []                       # the text of the block that is open
        self.kinds: list[str] = []                     # list item, cell, heading ... that is open, innermost last
        self.path: list[tuple[int, str]] = []          # the headings this place stands under
        self.tables: list[list[int]] = []              # row and column of each open table
        self.prices: list[tuple[str, str]] = []

    # -------------------------------------------------------------------------------------------- open and close

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a: dict[str, str | None] = {}
        for k, v in attrs:
            a.setdefault(k, v)                         # the first of a repeated attribute counts, as in a browser
        self.body = self.body or tag not in IN_HEAD
        if "template" in self.silent and tag != "template":
            return
        if a.get("style"):
            self._files(_css_files(a["style"]))
        if tag in ("img", "source") and a.get("srcset"):
            self._files(_srcset_files(a["srcset"]))
        if tag == "style" and (a.get("type") or "text/css").strip().lower() == "text/css":
            self.style = []
        if tag in BLOCKS:
            self.handle_data(" ")
            if tag not in INSIDE_A_BLOCK:
                self._block()
        self._table(tag)
        self._enter(tag, a)
        if "svg" not in self.silent:
            self._skeleton(tag, a)
            handler = getattr(self, "open_" + tag, None)
            if handler:
                handler(a)
            elif tag in HEADINGS:
                self._close_heading()
                self.heading = {"level": int(tag[1]), "text": [], "alt": []}
        if tag in KINDS and len(self.kinds) < 200:
            self.kinds.append(tag)
        if tag in SILENT:
            self.silent.append(tag)
        if (a.get("itemprop") or "").lower() in PRICE and a.get("content") and len(self.prices) < OFFERS_MAX:
            self.prices.append((a["itemprop"].lower(), _clean(a["content"], 60)))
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

    def _files(self, named: list[str]) -> None:
        for href in named:
            if href.strip() and not href.lstrip()[:5].lower() == "data:" and href not in self.assets:
                self.assets_total += 1
                if len(self.assets) < ASSETS_MAX:
                    self.assets[href] = None

    def _table(self, tag: str) -> None:
        if tag == "table" and len(self.tables) < 20:
            self.tables.append([0, 0])
        elif self.tables and tag == "tr":
            self.tables[-1] = [self.tables[-1][0] + 1, 0]
        elif self.tables and tag in ("td", "th"):
            self.tables[-1][1] += 1

    def _block(self) -> None:
        """Ends the open block: its text, what it is, the headings it stands under, the part of the page it is in."""
        text, self.now = _clean("".join(self.now), 5_000), []
        if not text or len(self.blocks) >= BLOCKS_MAX:
            return
        kind = KINDS[self.kinds[-1]] if self.kinds else "text"
        cell = self.tables[-1] if self.tables and kind == "table_cell" else [None, None]
        self.blocks.append({"kind": kind, "heading_path": [t for _, t in self.path], "row": cell[0], "column": cell[1],
                            "place": self.places[-1][1] if self.places else "unknown", "text": text})
        if kind == "heading":
            level = int(self.kinds[-1][1])
            self.path = [*[p for p in self.path if p[0] < level], (level, text[:200])]

    def handle_endtag(self, tag: str) -> None:
        if tag in BLOCKS and tag not in INSIDE_A_BLOCK and not self.silent:
            self._block()
        if tag in self.kinds:
            del self.kinds[len(self.kinds) - 1 - self.kinds[::-1].index(tag):]
        if tag == "table" and self.tables:
            self.tables.pop()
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
        elif tag == "style":
            self._style_ends()
        elif tag == "script" and self.code is not None:
            self.code_shapes.add(_code_shape("".join(self.code)))
            self.code = None
        elif tag == "script" and self.ld is not None:
            self.jsonld_count += 1
            if len(self.jsonld) < MAX_JSONLD_BLOCKS:
                self.jsonld.append("".join(self.ld)[:MAX_JSONLD_BYTES + 1])
            self.ld = None

    def handle_data(self, data: str) -> None:
        if self.ld is not None:
            self.ld.append(data)
        elif self.style is not None and self.silent[-1:] == ["style"]:
            self.style.append(data)
        elif self.code is not None:
            self.code.append(data[:CODE_MAX])
        elif self.title is not None:
            self.title.append(data[:2000])
        elif not self.silent:
            if self.size < TEXT_MAX and self.body:
                self.now.append(data[:TEXT_MAX - self.size])
                self.text.append(data[:TEXT_MAX - self.size])
                self.size += len(data)
            for part in (self.link, self.heading):
                if part is not None:
                    part["text"].append(data[:SHORT])
            if self.prop is not None:
                self.prop[2].append(data[:SHORT])

    def finish(self) -> None:
        """What was never closed still counts: a browser shows it too."""
        for name, disabled in self.buttons:
            self._count_button(self.form_ids.get(name), disabled)
        self._style_ends()
        self._block()
        self._close_link()
        self._close_heading()
        if self.title is not None:
            self.titles.append(_clean("".join(self.title), 1000))

    def _style_ends(self) -> None:
        if self.style is not None:
            self._files(_css_files("".join(self.style)))
        self.style = None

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
        if a.get("href") and ("modulepreload" in rel or "preload" in rel and (a.get("as") or "").lower() == "script"):
            self.script_sources.append(a["href"][:4000])
        if "stylesheet" in rel and a.get("href"):
            self._files([a["href"]])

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
            if a.get("src"):
                self.script_sources.append(a["src"][:4000])
            else:
                self.code = []
            if a.get("src"):
                self._files([a["src"]])

    def open_form(self, a: dict) -> None:
        self.form = {"action": a.get("action"), "method": (a.get("method") or "get").strip().upper()[:10], "fields": [],
                     "password": False, "submit_buttons": 0, "submit_buttons_disabled": 0,
                     "onsubmit": _clean(a["onsubmit"] or "") if "onsubmit" in a else None}
        if len(self.forms) < FORMS_MAX:
            self.forms.append(self.form)
            if a.get("id"):
                self.form_ids.setdefault(a["id"], self.form)

    def _submits(self, a: dict) -> None:
        """A button that submits: of the form it stands in, or of the one it names, wherever that is on the page."""
        if a.get("form") is None:
            self._count_button(self.form, "disabled" in a)
        elif len(self.buttons) < SMALL_MAX:
            self.buttons.append((a["form"], "disabled" in a))

    @staticmethod
    def _count_button(form: dict | None, disabled: bool) -> None:
        if form is not None:
            form["submit_buttons"] += 1
            form["submit_buttons_disabled"] += disabled

    def open_button(self, a: dict) -> None:
        if (a.get("type") or "submit").strip().lower() not in ("button", "reset"):     # anything else means submit
            self._submits(a)

    def _field(self, a: dict, kind: str) -> None:
        if self.form is not None and len(self.form["fields"]) < FIELDS_MAX:
            self.form["fields"].append({"name": _clean(a.get("name") or "", 100), "type": kind})
            self.form["password"] = self.form["password"] or kind == "password"

    def open_input(self, a: dict) -> None:
        kind = _clean((a.get("type") or "text").lower(), 20)
        self._field(a, kind)
        if kind in ("submit", "image"):
            self._submits(a)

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
            tels.append({"href": href[:200], "number": number[:1] + number[1:].replace("+", ""), "text": text,
                         "place": raw["place"]})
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


def _nap(page: _Page, jsonld: list[dict], tels: list[dict], site_names: list[str]) -> dict:
    """Every name, address and phone number as it stands on the page, with where it stands. Which one is right, and
    whether two that differ are the same business, is for the reader of the record."""
    out: dict[str, dict[tuple[str, str, str], None]] = {"phones": {}, "addresses": {}, "names": {}}

    def add(into: str, value: str | None, source: str, place: str = "unknown") -> None:
        if value and len(out[into]) < 100:
            out[into].setdefault((_clean(value, 200), source, place))
    for block in jsonld:
        for node in block["nodes"]:
            p = node["props"]
            place = ", ".join(p[k] for k in ("street_address", "locality", "region", "postal_code") if p[k])
            add("phones", p["telephone"], "jsonld", "structured_data")
            add("addresses", place, "jsonld", "structured_data")
            add("names", p["name"], "jsonld", "structured_data")
    for tel in tels:
        add("phones", tel["number"], "tel", tel["place"])
    parts: dict[str, str] = {}
    for name, value in page.props:
        if name in ("telephone", "name"):
            add("phones" if name == "telephone" else "names", value, "microdata")
        elif value:
            parts.setdefault(name, value)
    add("addresses", ", ".join(parts[k] for k in MICRODATA[2:6] if k in parts) or parts.get("address"), "microdata")
    for name in site_names:
        add("names", name, "site_name")
    before = ""
    for block in page.blocks:
        text, where = block["text"], block["place"]
        for number in PHONE.findall(text)[:20]:
            add("phones", number, "text", where)
        if m := COPYRIGHT.search(text):
            add("names", re.split(r"\s+all rights", m.group(1), flags=re.I)[0].strip(" ,-"), "copyright", where)
        found = [(m.start(), m.group()) for m in ADDRESS.finditer(text)][:20]
        if not found and TOWN.match(text) and re.match(r"\d{1,6}[A-Za-z]? [A-Z]", before):
            found = [(0, f"{before}, {TOWN.match(text).group()}")]             # street and town in lines of their own
            before = ""
        for at, address in found:
            add("addresses", address, "text", where)
            named = text[:at].strip(" ,:|-") or before
            if 1 < len(named) <= 80 and not re.search(r"\d{3}", named):
                add("names", named, "beside_address", where)
        before = text
    return {k: [{"value": v, "source": s, "place": p} for v, s, p in found] for k, found in out.items()}


def _offers(page: _Page) -> list[dict]:
    """What the page's structured data says something costs, in its own spelling: the page's claim, not a price."""
    out: list[dict] = []

    def text(v: object) -> str | None:
        return _clean(v, 300) if isinstance(v, str) else None
    for block in page.jsonld:
        try:
            todo = [(json.loads(block, parse_float=str, parse_int=str), None)]
        except (ValueError, RecursionError):
            continue
        seen = 0
        while todo and seen < NODES_MAX and len(out) < OFFERS_MAX:
            node, item = todo.pop(0)
            seen += 1
            if isinstance(node, list):
                todo = [*((x, item) for x in node[:500]), *todo]
            elif isinstance(node, dict):
                spec = node.get("priceSpecification")
                spec = spec[0] if isinstance(spec, list) and spec else spec
                spec = spec if isinstance(spec, dict) else {}
                named = {k: text(node.get(k)) or text(spec.get(k)) for k in ("price", "lowPrice", "highPrice")}
                if any(named.values()):
                    out.append({"item": item, "name": text(node.get("name")), **named, "source": "jsonld",
                                "currency": text(node.get("priceCurrency")) or text(spec.get("priceCurrency")),
                                "period": text(spec.get("unitText")) or text(spec.get("billingDuration")),
                                "availability": text(node.get("availability"))})
                inner = [(v, text(node.get("name")) or item) for k, v in node.items() if isinstance(v, (dict, list))
                         and k != "priceSpecification"]
                todo = [*inner, *todo]
    currency = next((v for k, v in page.prices if k == "pricecurrency"), None)
    out += [{"item": None, "name": None, "price": v, "lowPrice": None, "highPrice": None, "currency": currency,
             "period": None, "availability": None, "source": "microdata"} for k, v in page.prices if k == "price"]
    return out[:OFFERS_MAX]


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
        "script_hosts": sorted({parse(u).host for h in page.script_sources[:SMALL_MAX] if (u := _web(base, h))})[:100],
        "assets": list(dict.fromkeys(u for h in page.assets if (u := _web(base, h)))),
        "assets_total": page.assets_total,
        "forms": [_form(f, base) for f in page.forms], "jsonld": jsonld, "jsonld_raw_count": page.jsonld_count,
        "nap": _nap(page, jsonld, tels, metas.get("og:site_name", [])[:3]), "offers": _offers(page),
        "blocks": page.blocks, "meta_refresh": refresh, "viewport": "viewport" in metas,
        "page_date": next((_clean(d, 40) for d in [*metas.get("article:published_time", []), *page.times] if d), None),
        "text": text, "text_length": len(text), "words": len(text.split()),
        "text_sha256": hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest(), "encoding": encoding,
        "encoding_source": source, "replaced_chars": html.count("\ufffd"), "indexable": not blockers,
        "index_blockers": blockers, "errors": errors, "skeleton": page.skeleton,
        "script_shape": sorted({re.sub(r"\d+", "0", h.split("?")[0]) for h in page.script_sources} | page.code_shapes),
    }

