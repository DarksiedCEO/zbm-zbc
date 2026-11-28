"""
CI-1 — product-change watcher (MVP spec v0.1, Competitive Intelligence). One job: given the captured versions of
competitor pricing and changelog pages, report every real product change between consecutive readable versions and
stay silent on noise. Deterministic, standard library only; no network, no clock, no randomness. Nothing is fetched
here: the input is the page versions themselves. There is no live wiring (the Wave 1 fetcher is not connected).

Must-nevers, enforced per version before anything is diffed (a refused version is never diffed and never becomes the
baseline):
- never log in: a version captured logged in (``capture.authenticated`` not exactly False), an address holding
  "@", or a credential name (``CREDENTIAL_PARAMS``) as a query or fragment key (split on "&" and ";", each key
  percent-decoded, NFKC'd, stripped and casefolded, and every part of a ``a[b].c`` key checked) or as a key-like
  token (a name, optionally followed by ``[...]`` / ``.x`` parts, then "=" or ":") anywhere in the decoded, folded
  address, is ``refused``. So is a page whose raw HTML holds the word "password" ANYWHERE (as written and after
  repeated ``html.unescape``; NFKC, case, whitespace and format characters aside), found by a scan that does no tag
  parsing and runs before the page's parse, so neither malformed markup nor quoting can hide a login wall. A page
  that merely says "password" is refused too (a known over-block); an error in that scan counts as a wall;
- an address that is not strictly plain (a backslash, "@", whitespace, a control or non-ASCII character, not
  ``http(s)://`` with a host of letters-digits-hyphens labels and an optional port) is ``refused``: parsers disagree
  on which site such an address names;
- never break site terms / never fetch beyond robots rules: a version that carries a ``capture`` record must say
  exactly ``robots_allowed: True`` and ``terms_allowed: True``, or it is ``refused``. A version with no ``capture``
  record is accepted only as fixture data (the pool's fixture label and a strictly parsed ``.test``,
  ``example.com`` or ``*.example.com`` host); any other version without one is ``refused``.

What is read (the fixed form; anything else is not guessed at). The page must be ``<html>`` holding exactly a
``<head>`` and a ``<body>``. Directly inside ``<body>``:
- ``<section class="plan" data-plan="N">`` holding exactly ``<h3>N</h3>``, ``<span class="price">$P/mo</span>`` and
  ``<ul class="features">`` of ``<li>`` text items (P whole dollars; a negative P is read and reviewed);
- ``<article class="entry" data-type="ship|remove">`` holding exactly ``<time>YYYY-MM-DD</time>`` and
  ``<p>Shipped: F</p>`` / ``<p>Removed: F</p>`` (the word agreeing with ``data-type``);
- exactly one ``<p class="terms">`` of text.
A page with plans and no entries is a pricing page; entries and no plans, a changelog page.

Noise, ignored only in these exact forms: the ``csrf-token`` meta's content; the text of ``<h1 class="ab-headline">``
(text only); a ``<div class="cookie-banner">`` of text and plain ``<button>`` text; a ``<footer>`` whose text is
exactly ``Updated YYYY-MM-DD. Session N`` (N up to 12 digits); the order of the ``<q>`` quotes in
``<aside class="testimonials">``; ``utm_*``, ``gclid``, ``fbclid``, ``msclkid`` and ``dclid`` query parameters
and the order of query parameters in ``href``/``src``/``action`` links and in the page's own address; any ``nonce``
attribute; HTML comments and declarations; runs of ASCII whitespace.
Everything else on the page (tags, attributes, text, scripts and styles) is kept as the page's "rest".

Changes reported between a version and the last readable, unrefused version before it (in this order):
``new_plan``; per plan in page order ``price_change`` (from, to), ``new_feature`` and ``removed_feature`` (sorted);
``removed_plan``; changelog entries appended after the old list (``new_feature`` for "ship", ``removed_feature`` for
"remove"), or ``changelog_rewritten`` when the old entries are not the new list's start; ``terms_change`` (from, to).
Feature-list order is presentation and ignored.

The inverted default: a person checks (``needs_review``) whenever the watcher cannot be sure, and says why:
- a version that cannot be read in the fixed form (``changes`` empty; it never becomes the baseline);
- the page's rest changed (something outside the known sections and the listed noise);
- a changelog rewritten, or an existing entry's date changed;
- the page kind or address changed;
- a negative price;
- headline or cookie-banner text that mentions an amount or terms (a digit, "%", a currency sign, a character
  outside printable ASCII, or a word of ``NOISE_TERMS_WORDS``), on the baseline or whenever that set of texts
  changes;
- any plan, price, feature, entry or terms text holding a character outside printable ASCII (look-alike letters,
  invisible characters, other scripts, accented letters: all of them, on purpose).
Changes found alongside a review are still reported. The first readable, unrefused version of a page is its
baseline (status ``baseline``, or ``needs_review`` when a flag above applies to it).

Malformed input (not a list of snapshot objects with exactly the documented fields and types, a duplicate page
version, sizes past the bounds) raises ValueError and nothing else. The caller's input is never changed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from html import unescape
from typing import Optional
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

FIXTURE_LABEL = "FIXTURE DATA - synthetic, not a real business or person"
STATUSES = ("baseline", "no_change", "changed", "needs_review", "refused")

MAX_SNAPSHOTS = 10_000
MAX_HTML = 1_000_000
MAX_ID = 200
MAX_URL = 2_048
MAX_VERSION = 1_000_000
MAX_ELEMENTS = 5_000
MAX_DEPTH = 64
MAX_TEXT = 500
MAX_PLANS = 50
MAX_FEATURES = 200
MAX_ENTRIES = 2_000

SNAPSHOT_KEYS = frozenset({"fixture", "pool", "page_id", "url", "version", "html", "capture"})
REQUIRED_KEYS = frozenset({"page_id", "url", "version", "html"})
CAPTURE_KEYS = frozenset({"authenticated", "robots_allowed", "terms_allowed"})
TRACKING_PARAMS = frozenset({"gclid", "fbclid", "msclkid", "dclid"})
CREDENTIAL_PARAMS = frozenset({"token", "access_token", "auth", "auth_token", "password", "passwd", "pwd", "session",
                               "sessionid", "session_id", "sid", "key", "api_key", "apikey", "signature", "sig",
                               "jwt", "login", "user", "username", "phpsessid", "jsessionid"})
URL_ATTRS = frozenset({"href", "src", "action"})
VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})
SEMANTIC_CLASSES = frozenset({"plan", "entry", "terms", "price", "features"})

R_LOGGED_IN = "captured while logged in: the watcher never logs in"
R_ROBOTS = "the capture does not show robots rules allowed it: the watcher never fetches beyond robots rules"
R_TERMS = "the capture does not show the site's terms allowed it: the watcher never breaks site terms"
R_NO_CAPTURE = ("no capture record: only fixture data is accepted without one; a live version must show it was "
                "captured logged out, inside robots rules and site terms")
R_URL_CREDENTIALS = "the address carries credentials: the watcher never logs in"
R_LOGIN_WALL = "the page mentions a password (read as a login wall): the watcher never logs in"
R_URL_UNSAFE = ("the address is not a plain http(s) address with a letters-digits-hyphens host: the watcher cannot "
                "tell which site it names")
R_UNREADABLE = "the page cannot be read in the fixed form; a person checks"
R_REST = "something outside the known page sections changed; a person checks"
R_REWRITTEN = "the changelog's earlier entries changed; a person checks"
R_ENTRY_DATE = "an existing changelog entry's date changed; a person checks"
R_KIND = "the page changed between a pricing page and a changelog; a person checks"
R_ADDRESS = "the page's address changed; a person checks"
R_NEGATIVE = "a negative price; a person checks"
R_NON_ASCII = "page text holds a character outside printable ASCII; a person checks"
R_NOISE_CLAIM = "a headline or cookie banner mentions an amount or terms; a person checks"
NOISE_TERMS_WORDS = frozenset({"cancel", "cancellation", "contract", "agreement", "commitment", "month", "monthly",
                               "annual", "annually", "year", "yearly", "fee", "fees", "refund", "guarantee", "price",
                               "prices", "pricing", "cost", "free", "trial", "discount", "off", "save", "billed",
                               "billing", "plan", "plans", "upgrade", "terms", "renew", "renewal", "renews",
                               "deposit", "setup", "charge", "charged", "dollar", "dollars", "cent", "cents",
                               "buck", "bucks", "week", "weekly", "day", "daily", "zero", "one", "two", "three",
                               "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen",
                               "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty",
                               "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred",
                               "thousand", "million", "dozen", "half", "quarter"})

_FOOTER = re.compile(r"Updated \d{4}-\d{2}-\d{2}\. Session \d{1,12}")
_PRICE = re.compile(r"\$(-?)(\d{1,7})/mo")
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_ENTRY_TEXT = re.compile(r"(Shipped|Removed): (.+)")
_WS = re.compile(r"[ \t\n\r\f]+")
_URL = re.compile(r"(https?)://([^/?#]*)([^?#]*)(?:\?([^#]*))?(?:#(.*))?", re.IGNORECASE | re.DOTALL)
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_NETLOC = re.compile(rf"({_LABEL}(?:\.{_LABEL})*)\.?(?::\d{{1,5}})?", re.IGNORECASE)
_KEY_LIKE = re.compile(r"([a-z0-9_]+)((?:\[[^\]]*\]|\.[a-z0-9_]*)*)\s*[=:]")


@dataclass(frozen=True)
class VersionReport:
    page_id: str
    version: int
    status: str                      # one of STATUSES
    changes: tuple                   # meaningful changes (dicts), empty for baseline / no_change / refused
    reasons: tuple                   # why a person checks or why the version was refused; empty otherwise
    compared_to: Optional[int]       # the version diffed against, None for a baseline, unreadable or refused version


class _Unreadable(Exception):
    pass


# ---------------------------------------------------------------- input validation
def _text_field(snap: dict, key: str, limit: int) -> str:
    v = snap[key]
    if type(v) is not str or not v or len(v) > limit:
        raise ValueError(f"snapshot field {key!r} must be non-empty text of at most {limit} characters")
    return v


def _validate(snap: object) -> dict:
    if type(snap) is not dict:
        raise ValueError("each snapshot must be an object")
    for k in snap:
        if type(k) is not str:
            raise ValueError("snapshot keys must be text")
    keys = set(snap)
    if not REQUIRED_KEYS <= keys or not keys <= SNAPSHOT_KEYS:
        raise ValueError("a snapshot must hold page_id, url, version and html, and only the documented fields")
    page_id = _text_field(snap, "page_id", MAX_ID)
    if any(not (" " <= c <= "~") for c in page_id):
        raise ValueError("page_id must be printable ASCII")
    url = _text_field(snap, "url", MAX_URL)
    version = snap["version"]
    if type(version) is not int or not 0 <= version <= MAX_VERSION:
        raise ValueError("version must be a whole number (int) from 0 to 1,000,000")
    html = snap["html"]
    if type(html) is not str or len(html) > MAX_HTML:
        raise ValueError(f"html must be text of at most {MAX_HTML} characters")
    for k in ("fixture", "pool"):
        if k in snap and (type(snap[k]) is not str or len(snap[k]) > MAX_ID):
            raise ValueError(f"snapshot field {k!r} must be text")
    capture = snap.get("capture")
    if "capture" in snap:
        if type(capture) is not dict or set(capture) != CAPTURE_KEYS or \
                any(type(capture[k]) is not bool for k in CAPTURE_KEYS):
            raise ValueError("capture must be exactly {authenticated, robots_allowed, terms_allowed}, each true or false")
        capture = dict(capture)
    host, url_reasons = _read_url(url)
    return {"page_id": page_id, "url": url, "version": version, "html": html, "fixture": snap.get("fixture"),
            "capture": capture, "host": host, "url_reasons": url_reasons}


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip().casefold()


def _decoded(text: str) -> str:
    """Percent-decoded until it stops changing (at most 5 rounds), "+" read as a space, then NFKC and casefolded."""
    for _ in range(5):
        nxt = unquote(text.replace("+", " "))
        if nxt == text:
            break
        text = nxt
    return _fold(text)


def _read_url(url: str) -> tuple:
    """(host or None, refusal reasons). Strict on purpose (AEGIS CI-1 round 1): an address with a backslash, "@",
    whitespace, a control or non-ASCII character, or a host that is not plain letters-digits-hyphens labels is
    refused, since parsers disagree on which site it names. Credential names are looked for in the query AND the
    fragment, split on "&" and ";", each key percent-decoded, NFKC'd, stripped and casefolded, and anywhere in the
    decoded, folded address as a key-like token (a name followed by "=" or ":")."""
    reasons = []
    if "@" in url:
        reasons.append(R_URL_CREDENTIALS)
    m = _URL.fullmatch(url)
    n = _NETLOC.fullmatch(m.group(2)) if m else None
    if any(not (" " < c <= "~") or c in "\\@" for c in url) or not n:
        reasons.append(R_URL_UNSAFE)
    pieces = []
    if m:
        for part in (m.group(4), m.group(5)):
            if part:
                pieces += re.split(r"[&;]", part)
    keys = set()
    for p in pieces:                       # every part of "a[b].c" counts: token[]=, token.x=, a[token]= (round 2)
        keys |= {_fold(k) for k in re.split(r"[\[\].]", _decoded(p.split("=", 1)[0]))}
    tokens = set()
    for name, tail in _KEY_LIKE.findall(_decoded(url)):
        tokens |= {name} | set(re.split(r"[\[\].]", tail))
    if (keys | tokens) & CREDENTIAL_PARAMS and R_URL_CREDENTIALS not in reasons:
        reasons.append(R_URL_CREDENTIALS)
    host = n.group(1).lower() if n and R_URL_UNSAFE not in reasons else None
    return host, reasons


def _refusals(s: dict) -> list:
    """The must-nevers that can be judged before the page is read."""
    out = []
    cap = s["capture"]
    if cap is not None:
        if cap["authenticated"] is not False:
            out.append(R_LOGGED_IN)
        if cap["robots_allowed"] is not True:
            out.append(R_ROBOTS)
        if cap["terms_allowed"] is not True:
            out.append(R_TERMS)
    elif s["fixture"] != FIXTURE_LABEL or s["host"] is None or not (
            s["host"] == "example.com" or s["host"].endswith((".test", ".example.com"))):
        out.append(R_NO_CAPTURE)
    out += s["url_reasons"]
    if _password_field(s["html"]):
        out.append(R_LOGIN_WALL)
    return out


def _password_field(html: str) -> bool:
    """True when the word "password" appears ANYWHERE in the raw HTML (AEGIS CI-1 rounds 1-2: no tag-boundary
    parsing at all, since a quoted ">" or an iframe ``srcdoc`` hid the field from every tag scan). Checked as written
    and after each round of ``html.unescape`` until the text stops changing (at most 10 rounds), each time NFKC'd,
    casefolded, with whitespace and format (Cf) characters removed. A page that merely says "password" is refused too
    (a known over-block). An error in the scan counts as a login wall."""
    try:
        text = html
        for _ in range(10):
            folded = unicodedata.normalize("NFKC", text).casefold()
            if "password" in "".join(c for c in folded if not c.isspace() and unicodedata.category(c) != "Cf"):
                return True
            nxt = unescape(text)
            if nxt == text:
                return False
            text = nxt
        return True                          # still changing after 10 rounds: fail closed
    except Exception:
        return True


# ---------------------------------------------------------------- HTML into a tree
class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = ("#root", {}, [])
        self.stack = [self.root]
        self.count = 0

    def _element(self, tag: str, attrs: list) -> tuple:
        self.count += 1
        if self.count > MAX_ELEMENTS:
            raise _Unreadable("too many elements")
        d = {}
        for k, v in attrs:
            if k in d:
                raise _Unreadable("duplicate attribute")
            d[k] = "" if v is None else v
        el = (tag, d, [])
        self.stack[-1][2].append(el)
        return el

    def handle_starttag(self, tag, attrs):
        el = self._element(tag, attrs)
        if tag not in VOID:
            if len(self.stack) > MAX_DEPTH:
                raise _Unreadable("nested too deeply")
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        self._element(tag, attrs)

    def handle_endtag(self, tag):
        if tag in VOID:
            raise _Unreadable("end tag for a void element")
        if len(self.stack) < 2 or self.stack[-1][0] != tag:
            raise _Unreadable("mismatched end tag")
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1][2].append(data)

    # comments, declarations and processing instructions are not page content
    def handle_comment(self, data):
        pass

    def handle_decl(self, decl):
        pass

    def handle_pi(self, data):
        pass

    def unknown_decl(self, data):
        pass


def _tree(html: str) -> tuple:
    if any(0xD800 <= ord(c) <= 0xDFFF or c == "\x00" for c in html):
        raise _Unreadable("lone surrogate or NUL")
    t = _Tree()
    t.feed(html)
    t.close()
    if len(t.stack) != 1:
        raise _Unreadable("unclosed element")
    return t.root


# ---------------------------------------------------------------- reading the fixed form
def _ws(text: str) -> str:
    return _WS.sub(" ", text).strip(" ")


def _elements(children: list) -> list:
    """Child elements, refusing any non-whitespace text between them."""
    out = []
    for c in children:
        if isinstance(c, str):
            if _ws(c):
                raise _Unreadable("stray text")
        else:
            out.append(c)
    return out


def _only_text(el: tuple, flags: set) -> str:
    """The element's text; it must hold text only. Characters outside printable ASCII raise the review flag."""
    if any(not isinstance(c, str) for c in el[2]):
        raise _Unreadable("element inside a text field")
    raw = "".join(el[2])
    if any(not (" " <= c <= "~" or c in "\t\n\r\f") for c in raw):
        flags.add(R_NON_ASCII)
    text = _ws(raw)
    if not text or len(text) > MAX_TEXT:
        raise _Unreadable("empty or overlong text field")
    return text


def _plan(el: tuple, flags: set) -> tuple:
    tag, attrs, children = el
    if set(attrs) != {"class", "data-plan"}:
        raise _Unreadable("plan attributes")
    kids = _elements(children)
    if [(k[0], k[1]) for k in kids] != [("h3", {}), ("span", {"class": "price"}), ("ul", {"class": "features"})]:
        raise _Unreadable("plan shape")
    name = _only_text(kids[0], flags)
    if _ws(attrs["data-plan"]) != name:
        raise _Unreadable("plan name and heading differ")
    if any(not (" " <= c <= "~") for c in attrs["data-plan"]):
        flags.add(R_NON_ASCII)
    m = _PRICE.fullmatch(_only_text(kids[1], flags))
    if not m:
        raise _Unreadable("price form")
    price = int(m.group(2)) * (-1 if m.group(1) else 1)
    if price < 0:
        flags.add(R_NEGATIVE)
    feats = []
    for li in _elements(kids[2][2]):
        if li[0] != "li" or li[1]:
            raise _Unreadable("feature item")
        feats.append(_only_text(li, flags))
    if len(feats) > MAX_FEATURES or len(set(feats)) != len(feats):
        raise _Unreadable("duplicate or too many features")
    return name, price, frozenset(feats)


def _entry(el: tuple, flags: set) -> tuple:
    tag, attrs, children = el
    if set(attrs) != {"class", "data-type"} or attrs["data-type"] not in ("ship", "remove"):
        raise _Unreadable("entry attributes")
    kids = _elements(children)
    if [(k[0], k[1]) for k in kids] != [("time", {}), ("p", {})]:
        raise _Unreadable("entry shape")
    d = _DATE.fullmatch(_only_text(kids[0], flags))
    if not d:
        raise _Unreadable("entry date form")
    try:
        date(int(d.group(1)), int(d.group(2)), int(d.group(3)))
    except ValueError:
        raise _Unreadable("entry date") from None
    m = _ENTRY_TEXT.fullmatch(_only_text(kids[1], flags))
    if not m or (m.group(1) == "Shipped") != (attrs["data-type"] == "ship"):
        raise _Unreadable("entry text")
    return attrs["data-type"], m.group(2), d.group(0)


def _url_value(v: str) -> str:
    """An address with tracking parameters dropped and the rest in a fixed order."""
    try:
        p = urlsplit(v)
        q = [(k, x) for k, x in parse_qsl(p.query, keep_blank_values=True)
             if not k.startswith("utm_") and k not in TRACKING_PARAMS]
        return urlunsplit((p.scheme, p.netloc, p.path, urlencode(sorted(q)), p.fragment))
    except ValueError:
        return v


def _attrs_key(attrs: dict) -> tuple:
    return tuple(sorted((k, _url_value(v) if k in URL_ATTRS else v) for k, v in attrs.items() if k != "nonce"))


def _is_noise(el: tuple) -> bool:
    tag, attrs, children = el
    texts = all(isinstance(c, str) for c in children)
    if tag == "meta":
        return set(attrs) == {"name", "content"} and attrs["name"] == "csrf-token"
    if tag == "h1":
        return attrs == {"class": "ab-headline"} and texts
    if tag == "div":
        return attrs == {"class": "cookie-banner"} and all(
            isinstance(c, str) or (c[0] == "button" and not c[1] and all(isinstance(x, str) for x in c[2]))
            for c in children)
    if tag == "footer":
        return not attrs and texts and bool(_FOOTER.fullmatch(_ws("".join(children))))
    return False


def _testimonials(el: tuple) -> Optional[tuple]:
    tag, attrs, children = el
    if tag != "aside" or attrs != {"class": "testimonials"}:
        return None
    quotes = []
    for c in children:
        if isinstance(c, str):
            if _ws(c):
                return None
        elif c[0] == "q" and not c[1] and all(isinstance(x, str) for x in c[2]):
            quotes.append(_ws("".join(c[2])))
        else:
            return None
    return ("testimonials", tuple(sorted(quotes)))


def _is_semantic(el: tuple) -> bool:
    return bool(set(el[1].get("class", "").split()) & SEMANTIC_CLASSES)


def _claims(text: str) -> bool:
    """Noise text that mentions an amount or terms: a digit, "%", a currency sign, a character outside printable
    ASCII, or a word of ``NOISE_TERMS_WORDS``."""
    if any(c.isdigit() or c == "%" or unicodedata.category(c) == "Sc" or not (" " <= c <= "~") for c in text):
        return True
    return bool(set(re.findall(r"[a-z]+", text.casefold())) & NOISE_TERMS_WORDS)


def _all_text(node) -> str:
    return node if isinstance(node, str) else " ".join(_all_text(c) for c in node[2])


def _rest(node, out: list, claims: set) -> None:
    """Everything that is not a known section or listed noise, as a flat list. A plan, entry or terms block anywhere
    but directly inside <body> is not read and makes the page unreadable (it could be hidden from visitors)."""
    if isinstance(node, str):
        t = _ws(node)
        if t:
            out.append(("text", t))
        return
    if _is_semantic(node):
        raise _Unreadable("a page section outside the body's top level")
    if _is_noise(node):
        if node[0] in ("h1", "div"):          # the A/B headline and the cookie banner (AEGIS CI-1 round 1)
            text = _ws(_all_text(node))
            if _claims(text):
                claims.add(text)
        return
    t = _testimonials(node)
    if t is not None:
        out.append(t)
        return
    out.append(("<", node[0], _attrs_key(node[1])))
    for c in node[2]:
        _rest(c, out, claims)
    out.append((">", node[0]))


def _model(root: tuple) -> tuple:
    flags: set = set()
    claims: set = set()
    top = _elements(root[2])
    if len(top) != 1 or top[0][0] != "html":
        raise _Unreadable("root")
    hb = _elements(top[0][2])
    if [e[0] for e in hb] != ["head", "body"]:
        raise _Unreadable("head and body")
    rest: list = [("html", _attrs_key(top[0][1])), ("head", _attrs_key(hb[0][1])), ("body", _attrs_key(hb[1][1]))]
    for c in hb[0][2]:
        _rest(c, rest, claims)
    plans, entries, terms = [], [], []
    for c in hb[1][2]:
        if not isinstance(c, str) and c[0] == "section" and c[1].get("class") == "plan":
            plans.append(_plan(c, flags))
        elif not isinstance(c, str) and c[0] == "article" and c[1].get("class") == "entry":
            entries.append(_entry(c, flags))
        elif not isinstance(c, str) and c[0] == "p" and c[1] == {"class": "terms"}:
            terms.append(_only_text(c, flags))
        else:
            _rest(c, rest, claims)
    if len(terms) != 1 or len(plans) > MAX_PLANS or len(entries) > MAX_ENTRIES:
        raise _Unreadable("terms count or sizes")
    if len({p[0] for p in plans}) != len(plans):
        raise _Unreadable("duplicate plan")
    if bool(plans) == bool(entries):
        raise _Unreadable("neither or both of plans and entries")
    model = {"kind": "pricing" if plans else "changelog",
             "plans": [(n, p, f) for n, p, f in plans], "entries": entries, "terms": terms[0], "rest": rest,
             "noise_claims": tuple(sorted(claims))}
    return model, flags


def _read_page(html: str) -> tuple:
    """(model or None, review flags). The login wall is judged earlier, by ``_password_field``."""
    try:
        root = _tree(html)
    except Exception:
        return None, set()
    try:
        model, flags = _model(root)
    except Exception:
        return None, set()
    return model, flags


# ---------------------------------------------------------------- diffing two readable versions
def _diff(old: dict, new: dict) -> tuple:
    changes, reasons = [], set()
    old_plans = {n: (p, f) for n, p, f in old["plans"]}
    new_names = {n for n, _, _ in new["plans"]}
    for name, price, feats in new["plans"]:
        if name not in old_plans:
            changes.append({"type": "new_plan", "plan": name})
            continue
        p0, f0 = old_plans[name]
        if p0 != price:
            changes.append({"type": "price_change", "plan": name, "from": p0, "to": price})
        changes += [{"type": "new_feature", "plan": name, "feature": f} for f in sorted(feats - f0)]
        changes += [{"type": "removed_feature", "plan": name, "feature": f} for f in sorted(f0 - feats)]
    changes += [{"type": "removed_plan", "plan": n} for n, _, _ in old["plans"] if n not in new_names]
    oe, ne = old["entries"], new["entries"]
    if [(t, f) for t, f, _ in ne[:len(oe)]] == [(t, f) for t, f, _ in oe]:
        if [d for _, _, d in ne[:len(oe)]] != [d for _, _, d in oe]:
            reasons.add(R_ENTRY_DATE)
        for t, f, _ in ne[len(oe):]:
            changes.append({"type": "new_feature" if t == "ship" else "removed_feature", "feature": f})
    else:
        changes.append({"type": "changelog_rewritten"})
        reasons.add(R_REWRITTEN)
    if old["terms"] != new["terms"]:
        changes.append({"type": "terms_change", "from": old["terms"], "to": new["terms"]})
    if old["rest"] != new["rest"]:
        reasons.add(R_REST)
    if old["kind"] != new["kind"]:
        reasons.add(R_KIND)
    if old["noise_claims"] != new["noise_claims"]:
        reasons.add(R_NOISE_CLAIM)
    return changes, reasons


# ---------------------------------------------------------------- the watcher
def watch(snapshots: list) -> list:
    """Report every version of every page in ``snapshots`` (sorted by page_id, then version)."""
    try:
        return _watch(snapshots)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("the snapshots cannot be read") from exc


def _watch(snapshots: list) -> list:
    if type(snapshots) is not list:
        raise ValueError("snapshots must be a list")
    if len(snapshots) > MAX_SNAPSHOTS:
        raise ValueError(f"at most {MAX_SNAPSHOTS} snapshots per call")
    snaps = [_validate(s) for s in snapshots]
    seen = set()
    for s in snaps:
        k = (s["page_id"], s["version"])
        if k in seen:
            raise ValueError("a page version appears twice")
        seen.add(k)
    snaps.sort(key=lambda s: (s["page_id"], s["version"]))
    reports, last = [], {}            # page_id -> (version, url, model) of the last readable, unrefused version
    for s in snaps:
        reports.append(_one(s, last))
    return reports


def _one(s: dict, last: dict) -> VersionReport:
    pid, v = s["page_id"], s["version"]
    refused = _refusals(s)
    if refused:
        return VersionReport(pid, v, "refused", (), tuple(refused), None)
    model, flags = _read_page(s["html"])
    if model is None:
        return VersionReport(pid, v, "needs_review", (), (R_UNREADABLE,), None)
    prev = last.get(pid)
    last[pid] = (v, s["url"], model)
    reasons = set(flags)
    if prev is None:
        if model["noise_claims"]:
            reasons.add(R_NOISE_CLAIM)
        return VersionReport(pid, v, "needs_review" if reasons else "baseline", (), _ordered(reasons), None)
    changes, more = _diff(prev[2], model)
    reasons |= more
    if _url_value(prev[1]) != _url_value(s["url"]):
        reasons.add(R_ADDRESS)
    status = "needs_review" if reasons else "changed" if changes else "no_change"
    return VersionReport(pid, v, status, tuple(changes), _ordered(reasons), prev[0])


_REASON_ORDER = (R_UNREADABLE, R_REST, R_REWRITTEN, R_ENTRY_DATE, R_KIND, R_ADDRESS, R_NEGATIVE, R_NON_ASCII,
                 R_NOISE_CLAIM)


def _ordered(reasons: set) -> tuple:
    return tuple(r for r in _REASON_ORDER if r in reasons)
