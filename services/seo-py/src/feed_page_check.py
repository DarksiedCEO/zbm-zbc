"""
SEO-C2 — feed-vs-page consistency checker (MVP spec draft v0.1). One job: before a product feed is submitted, check
that each feed item's price, availability, title and image agree with its live product page, and say for each field
``match``, ``mismatch`` or ``needs_review`` (a person checks), with a reason code and the evidence used.
Deterministic, standard library only, pure functions: no network, no clock (``checked_at`` is an input), no
randomness. Nothing is fetched here; the input is the feed item plus the page snapshot the fetcher captured. There is
no live wiring.

The inverted default: whenever the checker cannot be sure, the answer is ``needs_review``, never ``match``.

Input, one pair (exact types; anything else is malformed and raises ValueError):
- ``pair_id`` (text), ``checked_at`` (ISO 8601 ``YYYY-MM-DDTHH:MM:SS`` with ``Z`` or ``+HH:MM``/``+HHMM``),
  optional ``fixture`` and ``pool`` (text, ignored);
- ``feed_item``: ``id`` (non-empty text without control characters), ``title``, ``price``, ``availability``,
  ``image_link``, ``link`` (text), and optional ``sale_price`` and ``sale_price_effective_date`` (text or None);
- ``page``: None (no snapshot), or ``url``, ``locale``, ``tax_display`` (text); ``truncated`` (bool); ``title``,
  ``image_url``, ``og_image``, ``was_price_text``, ``availability_text`` (text or None); ``price_texts`` (list of
  text); ``structured_data`` (list of ``{"format", "text"}``); ``variants`` (list of ``{"variant_id", "sku",
  "label", "price_texts", "availability_text", "image_url"}``; ``variant_id`` and ``sku`` without control
  characters).

Money is exact integer minor units (cents) built from the ASCII digit strings; no Decimal, float or arithmetic
context is used anywhere, so a caller's decimal context cannot change an answer. An amount is read only with at most
``MAX_WHOLE_DIGITS`` (15) integer digits and at most two fraction digits once trailing zeros are dropped; anything
longer is unreadable (feed: ``feed_price_unreadable``; page text: ``page_price_unreadable``; JSON-LD:
``structured_data_ambiguous``), never rounded. Control characters (Unicode category Cc: U+0000-U+001F, U+007F,
U+0080-U+009F) are never read as whitespace: in a title they give ``title_control_characters``, in a price text
``page_price_unreadable``, in an availability text ``page_availability_unknown`` or ``feed_availability_unknown``,
in a variant label no label match, and in an id a ValueError.

Rules, in this order (the first that applies decides the field):
1. Every field ``needs_review``, for the whole pair: no page (``page_missing``); the capture marked truncated
   (``page_truncated``); any JSON-LD block that does not parse as JSON (cut off, NaN/Infinity, a duplicate key, too
   deep) (``structured_data_unreadable``); a page with variants where no variant's ``variant_id`` or ``sku`` equals
   the feed ``id`` exactly (``variant_not_found``), or more than one variant does (``variant_ambiguous``). Variants are
   matched by id or SKU only, never by position; a matched variant supplies the price texts, the availability text
   and (when it has one) the image. The page-level buy box (``price_texts``, ``availability_text``) belongs to the
   default variant and is not read on a page with variants.
2. Price. Expected: the feed's ``sale_price`` when it is given and its ``sale_price_effective_date`` window
   ``start/end`` holds ``checked_at`` (start inclusive, end exclusive; no window means the sale price applies), else
   the regular ``price``. Feed prices are read only as ``<digits>[.<1-2 digits>] <code>`` with a code in
   ``CURRENCIES``.
   ``needs_review`` for: a feed price, sale price or window that cannot be read (or a sale in another currency, or a
   window whose start is not before its end) (``feed_price_unreadable``); no price text (``page_value_missing``);
   more than one price text, such as single and bundle (``multiple_prices``); a tax-inclusive display
   (``tax_inclusive``) or a ``tax_display`` other than ``not_shown``/``excluded``/``included``
   (``tax_display_unknown``); a structured-data block in a format other than JSON-LD, which is not read
   (``structured_data_unread``); a page locale outside ``LOCALES`` (``locale_unknown``); a price text outside the
   fixed money forms of the page's locale (``page_price_unreadable``); a bare ``$`` on a page whose locale has no
   dollar (``currency_ambiguous``); structured data that cannot be read as one Product offer for this item
   (``structured_data_ambiguous``); a JSON-LD offer whose price or currency disagrees with the visible price
   (``structured_data_conflict``); a bare ``$`` read as the locale's dollar that is not the feed's currency
   (``currency_inferred``). ``mismatch`` for an explicit other currency (``currency_differs``) or another amount
   (``price_differs``). Formatting is not a mismatch: ``$1,299.00`` and ``1299.00 USD`` agree on an en-US page, and
   comma decimals are read in de-DE and fr-FR.
3. Availability, on Merchant Center's four values (``in_stock``, ``out_of_stock``, ``preorder``, ``backorder``; the
   feed may write ``in stock``/``out of stock``, case aside). ``needs_review`` for: a feed value outside them
   (``feed_availability_unknown``); no page text (``page_value_missing``); a non-JSON-LD block
   (``structured_data_unread``); a page text outside ``PAGE_AVAILABILITY`` and the form ``only N left``
   (``page_availability_unknown``); an offer availability that cannot be read (``structured_data_ambiguous``) or that
   disagrees with the text (``structured_data_conflict``). ``mismatch`` when they differ (``availability_differs``):
   out of stock on the page while in stock in the feed is one.
4. Title, NFKC'd, casefolded, whitespace runs collapsed. ``needs_review`` for no or blank page title
   (``page_value_missing``) or a blank feed title (``feed_value_missing``), then for a control character in either
   (``title_control_characters``). Equal is a ``match`` (``equal``); so is the page title plus the matched variant's
   label after " ", " - " or ", " (``variant_label``). Otherwise ``needs_review`` when either title
   holds a character outside printable ASCII (``title_unsure_characters``), when only punctuation differs
   (``title_punctuation``), or when one title's words are a prefix of the other's (``title_partial``); else
   ``mismatch`` (``title_differs``).
5. Image: the matched variant's image, else the main image, else og:image (``page_value_missing`` when none). Both
   addresses must be strictly plain (``http``/``https`` lowercase, a lowercase letters-digits-hyphens host, no port,
   user, fragment, whitespace, backslash or non-ASCII, a path) or ``needs_review`` (``image_url_unreadable``); a
   query key that appears more than once in either address is ``needs_review`` (``image_query_repeated``).
   ``needs_review`` when the scheme or host differs (``image_host_differs``), when the paths differ only by a size
   token ``_<W>x<H>`` at the end (``image_size_path``), or when the other query parameters differ
   (``image_query_differs``); ``mismatch`` when the paths differ otherwise (``image_differs``); else ``match``.
   A ``SIZE_PARAMS`` parameter is ignored only when its value is ASCII digits, optionally ``x`` and more digits
   (``width=800``, ``size=600x600``); any other value (``size=large``, ``width=auto``) is part of the address.

JSON-LD is read only in one canonical shape (AEGIS round 2 ruling, the inverted default). When the page has any
JSON-LD block and the set of all its JSON-LD documents is not exactly this shape, price and availability are
``structured_data_ambiguous`` (title and image are unaffected):
- each document is one object, or a non-empty list of objects;
- exactly one node across all documents has ``@type`` exactly the text ``"Product"``; its keys are only from
  ``PRODUCT_KEYS``; its values are text, except ``image`` (text or a list of text), ``brand`` (text or an object with
  only ``name`` text and an optional ``@type`` of ``Brand`` or ``Organization``) and ``offers``;
- every other node has ``@type`` exactly one of ``IGNORED_TYPES`` and, at every depth inside it: keys that are short
  ASCII names (``[A-Za-z][A-Za-z0-9]{0,39}``) containing neither "offer" nor "price" (case aside), or ``@type`` text
  of that form naming neither a product nor an offer, and no other ``@`` key;
- ``@context`` only on a top-level node and exactly ``"https://schema.org"`` or ``"http://schema.org"``;
- no ``@id`` anywhere (refused on the Product too: no reference or merging is ever followed), no ``@graph``, no key
  with ``:`` or ``/``, no key starting with ``@`` other than ``@context`` and ``@type`` where allowed;
- ``offers`` absent, one object or a list of objects, each with ``@type`` exactly the text ``"Offer"``, keys only
  from ``OFFER_KEYS`` (so no ``priceSpecification``, ``lowPrice``, nested ``offers`` or ``AggregateOffer``), text
  values, except ``price`` (text or a JSON number, read from its source text) and ``seller`` (an object with only
  ``name`` text and an optional ``@type`` of ``Organization`` or ``Person``).
In the canonical shape, an offer is left out of the candidates only when it is positively another item: its ``sku``
equals, byte for byte, the SKU of a different variant listed on this page and is not the matched variant's own SKU.
Every other offer is a candidate (no sku, an empty sku, the feed id, the item's own sku, a look-alike or any unknown
sku). Exactly one candidate is the item's offer; zero or two or more candidates are ambiguous for price and
availability (AEGIS round 4). On a page without variants every offer is a candidate, so more than one offer is
ambiguous. ``"offers": null`` is not canonical; no ``offers`` key, or an empty list, means nothing to cross-check.
Then, for price only: an offer price that is not plain ASCII digits with an optional "." fraction (no sign, no
exponent: ``12e3`` is ambiguous) and an unlisted ``priceCurrency`` are ambiguous; ``priceValidUntil`` is not judged.
For availability only: an offer availability that is not a listed schema.org name (bare or as a schema.org URL) is
ambiguous.

Malformed input (not the documented shape and exact types, strings with lone surrogates, sizes past the bounds,
duplicate pair ids in ``check``) raises ValueError and nothing else. Any other exception raised while judging a pair
is turned into ValueError (the pair is refused); no known input reaches that net, and a test reaches it by making the
judge raise. The caller's input is never changed.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

VERSION = "feed-page-check-1"
FIELDS = ("availability", "image", "price", "title")
VERDICTS = ("match", "mismatch", "needs_review")

MAX_PAIRS = 20_000
MAX_TEXT = 2_000
MAX_URL = 4_096
MAX_LD_TEXT = 200_000
MAX_BLOCKS = 20
MAX_PRICE_TEXTS = 20
MAX_VARIANTS = 500

# Locale -> (group separator, decimal separator, the currency a bare "$" means there or None).
LOCALES = {
    "en-US": (",", ".", "USD"), "en-CA": (",", ".", "CAD"), "en-AU": (",", ".", "AUD"), "en-GB": (",", ".", None),
    "de-DE": (".", ",", None), "fr-FR": (" ", ",", None),
}
# A minimal ISO 4217 list (two-decimal currencies only). services/seo-py/src/schema_markup.py is not on main yet, so
# this module keeps its own; a code outside it cannot be read.
CURRENCIES = frozenset({"USD", "CAD", "AUD", "NZD", "GBP", "EUR", "CHF", "MXN"})
PREFIX_SYMBOLS = {"US$": "USD", "CA$": "CAD", "A$": "AUD", "€": "EUR", "£": "GBP"}   # explicit
SUFFIX_SYMBOLS = {"€": "EUR"}                                                             # "1.299,00 €"
AVAILABILITY = ("in_stock", "out_of_stock", "preorder", "backorder")
PAGE_AVAILABILITY = {
    "in stock": "in_stock", "available": "in_stock", "ready to ship": "in_stock",
    "out of stock": "out_of_stock", "sold out": "out_of_stock", "currently unavailable": "out_of_stock",
    "unavailable": "out_of_stock",
    "pre-order": "preorder", "preorder": "preorder", "available for pre-order": "preorder",
    "backorder": "backorder", "on backorder": "backorder", "backordered": "backorder",
}
LOW_STOCK = re.compile(r"only [1-9][0-9]{0,2} left")
LD_AVAILABILITY = {"InStock": "in_stock", "OutOfStock": "out_of_stock", "SoldOut": "out_of_stock",
                   "PreOrder": "preorder", "BackOrder": "backorder"}
LD_PREFIXES = ("https://schema.org/", "http://schema.org/")
CANON_CONTEXTS = frozenset({"https://schema.org", "http://schema.org"})
IGNORED_TYPES = frozenset({"BreadcrumbList", "Organization", "WebSite", "WebPage"})
PRODUCT_KEYS = frozenset({"@context", "@type", "name", "description", "sku", "gtin", "gtin8", "gtin12", "gtin13",
                          "gtin14", "mpn", "image", "url", "color", "size", "material", "category", "brand", "offers"})
OFFER_KEYS = frozenset({"@type", "price", "priceCurrency", "availability", "sku", "url", "itemCondition",
                        "priceValidUntil", "seller"})
_LD_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,39}")
SIZE_PARAMS = frozenset({"width", "height", "w", "h", "size"})
TAX_DISPLAYS = ("not_shown", "excluded", "included")
TITLE_SEPARATORS = (" ", " - ", ", ")

PAIR_KEYS = frozenset({"pair_id", "checked_at", "feed_item", "page"})
PAIR_OPTIONAL = frozenset({"fixture", "pool"})
FEED_KEYS = frozenset({"id", "title", "price", "availability", "image_link", "link"})
FEED_OPTIONAL = frozenset({"sale_price", "sale_price_effective_date"})
PAGE_KEYS = frozenset({"url", "locale", "truncated", "title", "image_url", "og_image", "tax_display", "was_price_text",
                       "price_texts", "availability_text", "structured_data", "variants"})
VARIANT_KEYS = frozenset({"variant_id", "sku", "label", "price_texts", "availability_text", "image_url"})
BLOCK_KEYS = frozenset({"format", "text"})

_TIME = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(Z|[+-][0-9]{2}:?[0-9]{2})")
_FEED_MONEY = re.compile(r"([0-9]+)(?:\.([0-9]{1,2}))? ([A-Z]{3})")
_LD_PRICE = re.compile(r"([0-9]+)(?:\.([0-9]+))?")
MAX_WHOLE_DIGITS = 15            # an amount with more integer digits is not read (needs review)
_SIZE_VALUE = re.compile(r"[0-9]+(?:x[0-9]+)?")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*")
_URL = re.compile(r"(https?)://([^/?#]+)(/[^?#]*)(?:\?([^#]*))?")
_SIZE_TOKEN = re.compile(r"_[0-9]{1,4}x[0-9]{0,4}$")
_TOKENS = re.compile(r"[0-9a-z]+")


@dataclass(frozen=True)
class FieldVerdict:
    field: str
    verdict: str                     # match / mismatch / needs_review
    reason: str
    feed_value: Optional[str]        # the feed text the verdict used
    page_value: Optional[str]        # the page text the verdict used (None when there was none)
    evidence: tuple = ()             # (name, value) text pairs: what was read and how


@dataclass(frozen=True)
class PairReport:
    pair_id: str
    matched_variant: Optional[str]   # the matched variant's ``variant_id``; None without variants or without a match
    fields: tuple                    # one FieldVerdict per FIELDS entry, in that order

    def verdicts(self) -> dict:
        return {f.field: f.verdict for f in self.fields}

    def reasons(self) -> dict:
        return {f.field: f.reason for f in self.fields}


# ---------------------------------------------------------------- validation
def _text(value: object, what: str, limit: int = MAX_TEXT, *, optional: bool = False) -> Optional[str]:
    if value is None and optional:
        return None
    if type(value) is not str:
        raise ValueError(f"{what} must be text")
    if len(value) > limit:
        raise ValueError(f"{what} is too long")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{what} holds a lone surrogate") from None
    return value


def _keys(obj: object, what: str, required: frozenset, optional: frozenset = frozenset()) -> dict:
    if type(obj) is not dict:
        raise ValueError(f"{what} must be an object")
    keys = set(obj)
    if not required <= keys or not keys <= required | optional:
        raise ValueError(f"{what} must have exactly the documented fields")
    return obj


def _text_list(value: object, what: str, limit: int) -> tuple:
    if type(value) is not list or len(value) > limit:
        raise ValueError(f"{what} must be a list of at most {limit} texts")
    return tuple(_text(v, what) for v in value)


def _read_pair(pair: object) -> dict:
    _keys(pair, "a pair", PAIR_KEYS, PAIR_OPTIONAL)
    pair_id = _text(pair["pair_id"], "pair_id", 128)
    if not pair_id or not all(" " < c < "\x7f" for c in pair_id):
        raise ValueError("pair_id must be printable ASCII without spaces")
    for k in PAIR_OPTIONAL & set(pair):
        _text(pair[k], k)
    checked_at = _instant(_text(pair["checked_at"], "checked_at", 64))
    if checked_at is None:
        raise ValueError("checked_at must be an ISO 8601 time with a UTC offset")
    feed = _keys(pair["feed_item"], "feed_item", FEED_KEYS, FEED_OPTIONAL)
    f = {k: _text(feed[k], f"feed_item.{k}", MAX_URL if k in ("image_link", "link") else MAX_TEXT) for k in FEED_KEYS}
    for k in FEED_OPTIONAL:
        f[k] = _text(feed.get(k), f"feed_item.{k}", optional=True)
    if not f["id"] or _has_control(f["id"]):
        raise ValueError("feed_item.id must be non-empty text without control characters")
    return {"pair_id": pair_id, "checked_at": checked_at, "feed": f, "page": _read_page(pair["page"])}


def _read_page(page: object) -> Optional[dict]:
    if page is None:
        return None
    _keys(page, "page", PAGE_KEYS)
    if type(page["truncated"]) is not bool:
        raise ValueError("page.truncated must be true or false")
    p = {"truncated": page["truncated"]}
    for k in ("url", "locale", "tax_display"):
        p[k] = _text(page[k], f"page.{k}", MAX_URL)
    for k in ("title", "image_url", "og_image", "was_price_text", "availability_text"):
        p[k] = _text(page[k], f"page.{k}", MAX_URL, optional=True)
    p["price_texts"] = _text_list(page["price_texts"], "page.price_texts", MAX_PRICE_TEXTS)
    blocks = page["structured_data"]
    if type(blocks) is not list or len(blocks) > MAX_BLOCKS:
        raise ValueError(f"page.structured_data must be a list of at most {MAX_BLOCKS} blocks")
    p["structured_data"] = tuple(
        (_text(_keys(b, "a structured-data block", BLOCK_KEYS)["format"], "format"),
         _text(b["text"], "structured-data text", MAX_LD_TEXT)) for b in blocks)
    variants = page["variants"]
    if type(variants) is not list or len(variants) > MAX_VARIANTS:
        raise ValueError(f"page.variants must be a list of at most {MAX_VARIANTS} variants")
    for v in variants:
        for k in ("variant_id", "sku"):
            if type(v) is dict and type(v.get(k)) is str and _has_control(v[k]):
                raise ValueError(f"variant {k} must not hold control characters")
    p["variants"] = tuple({
        "variant_id": _text(_keys(v, "a variant", VARIANT_KEYS)["variant_id"], "variant_id"),
        "sku": _text(v["sku"], "sku"), "label": _text(v["label"], "label"),
        "price_texts": _text_list(v["price_texts"], "variant price_texts", MAX_PRICE_TEXTS),
        "availability_text": _text(v["availability_text"], "variant availability_text", optional=True),
        "image_url": _text(v["image_url"], "variant image_url", MAX_URL, optional=True)} for v in variants)
    return p


# ---------------------------------------------------------------- readers (None / a reason: cannot be read)
def _instant(text: str) -> Optional[datetime]:
    m = _TIME.fullmatch(text)
    if not m:
        return None
    y, mo, d, h, mi, s, z = m.groups()
    try:
        if z == "Z":
            tz = timezone.utc
        else:
            digits = z[1:].replace(":", "")
            tz = timezone((1 if z[0] == "+" else -1) * timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
        return datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), tzinfo=tz)
    except ValueError:
        return None


def _cents(whole: str, frac: Optional[str]) -> Optional[int]:
    """Exact minor units (cents) from ASCII digit strings: no Decimal, no float, no context. None past the bounds:
    more than MAX_WHOLE_DIGITS integer digits, or more than two fraction digits once trailing zeros are dropped."""
    frac = (frac or "").rstrip("0")
    if not whole or len(whole) > MAX_WHOLE_DIGITS or len(frac) > 2:
        return None
    return int(whole) * 100 + int(frac.ljust(2, "0"))


def _money(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _has_control(text: str) -> bool:
    """C0 and C1 control characters and DEL (Unicode category Cc): never read as whitespace."""
    return any(unicodedata.category(c) == "Cc" for c in text)


def _feed_money(text: Optional[str]) -> Optional[tuple]:
    m = _FEED_MONEY.fullmatch(text) if text is not None else None
    if not m or m.group(3) not in CURRENCIES:
        return None
    whole, frac, cur = m.groups()
    cents = _cents(whole, frac)
    return None if cents is None else (cents, cur)


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _page_money(text: str, locale: str):
    """(amount, currency, explicit) or a reason code."""
    group, dec, dollar = LOCALES[locale]
    if _has_control(text):
        return "page_price_unreadable"
    t = _clean(text)
    if any(not (" " <= c < "\x7f") and c not in PREFIX_SYMBOLS and c not in SUFFIX_SYMBOLS for c in t):
        return "page_price_unreadable"
    g, d = re.escape(group), re.escape(dec)
    m = re.fullmatch(rf"(US\$|CA\$|A\$|\$|€|£)?(?:([A-Z]{{3}}) )?([0-9]{{1,3}}(?:{g}[0-9]{{3}})+|[0-9]+)"
                     rf"(?:{d}([0-9]{{2}}))?(?: ([A-Z]{{3}}|€))?", t)
    if not m:
        return "page_price_unreadable"
    sym, before, whole, frac, after = m.groups()
    marks = [x for x in (sym, before, after) if x]
    if len(marks) != 1:
        return "page_price_unreadable"
    amount = _cents(whole.replace(group, ""), frac)
    if amount is None:
        return "page_price_unreadable"
    if sym == "$":
        return (amount, dollar, False) if dollar else "currency_ambiguous"
    if sym:
        return amount, PREFIX_SYMBOLS[sym], True
    if after in SUFFIX_SYMBOLS:
        return amount, SUFFIX_SYMBOLS[after], True
    code = before or after
    return (amount, code, True) if code in CURRENCIES else "page_price_unreadable"


def _sale_on(feed: dict, at: datetime):
    """True / False, or None when the sale price or its window cannot be read."""
    if feed["sale_price"] is None:
        return False
    window = feed["sale_price_effective_date"]
    if window is None:
        return True
    parts = window.split("/")
    if len(parts) != 2:
        return None
    start, end = _instant(parts[0]), _instant(parts[1])
    if start is None or end is None or not start < end:
        return None
    return start <= at < end


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _no_constant(name):
    raise ValueError(f"{name} is not a JSON number")


class _Num(str):
    """A JSON number kept as its exact source text (never converted to float or Decimal)."""


def _parse_ld(text: str):
    try:
        return True, json.loads(text, parse_float=_Num, parse_int=_Num, parse_constant=_no_constant,
                                object_pairs_hook=_no_duplicates)
    except (ValueError, RecursionError):
        return False, None


# ---------------------------------------------------------------- JSON-LD: canonical shape only (AEGIS round 2 ruling)
def _is_text(x) -> bool:
    return type(x) is str


def _plain_object(x, keys: frozenset, types: frozenset) -> bool:
    """An object with only ``keys``; an optional ``@type`` that is exactly one of ``types``; text values only."""
    if type(x) is not dict or not set(x) <= keys | {"@type"}:
        return False
    if "@type" in x and not (type(x["@type"]) is str and x["@type"] in types):
        return False
    return all(_is_text(v) for k, v in x.items())


def _ignored_ok(x, top: bool = True) -> bool:
    """An ignored node (or anything inside one): short ASCII keys only, ``@type`` text that names no product or
    offer, ``@context`` only on the top-level node and exactly a CANON_CONTEXTS string, no offer- or price-like key,
    no other ``@`` key. Iterative over the inside; the document is already bounded by MAX_LD_TEXT."""
    stack = [(x, top)]
    while stack:
        node, is_top = stack.pop()
        if type(node) is list:
            stack.extend((v, False) for v in node)
            continue
        if type(node) is not dict:
            continue
        for k, v in node.items():
            if k == "@context" and is_top:
                if not (type(v) is str and v in CANON_CONTEXTS):
                    return False
                continue
            if k == "@type":
                if type(v) is not str or not _LD_NAME.fullmatch(v) or "product" in v.casefold() \
                        or "offer" in v.casefold():
                    return False
                continue
            if not (type(k) is str and _LD_NAME.fullmatch(k)) or "offer" in k.casefold() or "price" in k.casefold():
                return False
            stack.append((v, False))
    return True


def _product_ok(node: dict) -> bool:
    if not set(node) <= PRODUCT_KEYS or node.get("@type") != "Product" or type(node["@type"]) is not str:
        return False
    if "@context" in node and not (type(node["@context"]) is str and node["@context"] in CANON_CONTEXTS):
        return False
    for k, v in node.items():
        if k in ("@type", "@context", "offers"):
            continue
        if k == "image":
            if not (_is_text(v) or (type(v) is list and all(_is_text(i) for i in v))):
                return False
        elif k == "brand":
            if not (_is_text(v) or _plain_object(v, frozenset({"name"}), frozenset({"Brand", "Organization"}))):
                return False
        elif not _is_text(v):
            return False
    return True


def _offer_ok(o) -> bool:
    if type(o) is not dict or not set(o) <= OFFER_KEYS or type(o.get("@type")) is not str or o["@type"] != "Offer":
        return False
    for k, v in o.items():
        if k == "price":
            if type(v) not in (str, _Num):
                return False
        elif k == "seller":
            if not _plain_object(v, frozenset({"name"}), frozenset({"Organization", "Person"})):
                return False
        elif not _is_text(v):
            return False
    return True


def _canonical(docs: list):
    """(product, offers) when every JSON-LD document is in the canonical shape, else None. The shape: each document
    is one object or a list of objects; exactly one node across all of them is a Product (``@type`` exactly the text
    "Product", keys from PRODUCT_KEYS); every other node's ``@type`` is exactly one of IGNORED_TYPES and the node
    passes ``_ignored_ok``; ``@context`` only on top-level nodes and exactly a CANON_CONTEXTS string; no ``@id``,
    ``@graph`` or other ``@`` key anywhere; ``offers`` absent, one Offer or a list of Offers (``@type`` exactly the
    text "Offer", keys from OFFER_KEYS, text values, ``price`` text or a JSON number, ``seller`` a plain object)."""
    nodes = []
    for doc in docs:
        items = doc if type(doc) is list else [doc]
        if not items or any(type(n) is not dict for n in items):
            return None
        nodes += items
    products = [n for n in nodes if n.get("@type") == "Product" and type(n.get("@type")) is str]
    if len(products) != 1 or not _product_ok(products[0]):
        return None
    for n in nodes:
        if n is not products[0] and not (type(n.get("@type")) is str and n["@type"] in IGNORED_TYPES
                                         and _ignored_ok(n)):
            return None
    if "offers" in products[0] and products[0]["offers"] is None:
        return None                              # "offers": null is not the canonical shape (AEGIS round 4)
    offers = products[0].get("offers")
    offers = [] if offers is None else (offers if type(offers) is list else [offers])
    if not all(_offer_ok(o) for o in offers):
        return None
    return products[0], offers


def _ld_offer(docs: list, other_skus: frozenset):
    """('none', None) / ('ambiguous', None) / ('offer', offer) for the item's offer in the JSON-LD documents.

    The inverted default (AEGIS round 4 ruling): an offer is left out only when it is positively another item, that
    is its ``sku`` is, byte for byte, in ``other_skus`` (the SKUs of the page's other variants, minus the matched
    variant's own SKU). Every other offer is a candidate: no sku, an empty sku, the feed id, the
    item's own sku, a look-alike, any unknown sku. Exactly one candidate is read; zero or several are ambiguous. On a
    page without variants nothing is left out, so more than one offer is ambiguous."""
    if not docs:
        return "none", None
    shape = _canonical(docs)
    if shape is None:
        return "ambiguous", None
    _product, offers = shape
    if not offers:
        return "none", None
    candidates = [o for o in offers if not ("sku" in o and o["sku"] in other_skus)]
    return ("offer", candidates[0]) if len(candidates) == 1 else ("ambiguous", None)


def _ld_price(offer: dict):
    """(cents or None, currency or None) or 'ambiguous' (price not strict digits, an unlisted currency)."""
    price, cur = offer.get("price"), offer.get("priceCurrency")
    amount = None
    if price is not None:
        m = _LD_PRICE.fullmatch(price)
        amount = _cents(*m.groups()) if m else None
        if amount is None:
            return "ambiguous"
    if cur is not None and cur not in CURRENCIES:
        return "ambiguous"
    return amount, cur


def _ld_availability(offer: dict):
    value = offer.get("availability")
    if value is None:
        return None
    if type(value) is not str:
        return "ambiguous"
    for prefix in LD_PREFIXES:
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    return LD_AVAILABILITY.get(value, "ambiguous")


def _url(text: str):
    """(scheme, host, path, the query parameters that are not numeric size parameters, sorted), None when the
    address is not strictly plain, or "repeated" when a query key appears more than once."""
    if not text or any(not (" " < c < "\x7f") or c in "\\@" for c in text):
        return None
    m = _URL.fullmatch(text)
    if not m or not _HOST.fullmatch(m.group(2)):
        return None
    scheme, host, path, query = m.groups()
    params, seen = [], set()
    for part in (query or "").split("&"):
        if part:
            k, _, v = part.partition("=")
            if k in seen:
                return "repeated"
            seen.add(k)
            if not (k in SIZE_PARAMS and _SIZE_VALUE.fullmatch(v)):    # a size word is part of the identity
                params.append((k, v))
    return scheme, host, path, sorted(params)


def _ws(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _ascii(text: str) -> bool:
    return all(" " <= c < "\x7f" for c in text)


# ---------------------------------------------------------------- judging
def _v(field, verdict, reason, feed_value, page_value, *evidence) -> FieldVerdict:
    return FieldVerdict(field, verdict, reason, feed_value, page_value, tuple(evidence))


def _judge(p: dict) -> PairReport:
    feed, page = p["feed"], p["page"]
    every = None
    docs = []
    if page is None:
        every = "page_missing"
    elif page["truncated"]:
        every = "page_truncated"
    else:
        for fmt, text in page["structured_data"]:
            if fmt == "json-ld":
                ok, doc = _parse_ld(text)
                if not ok:
                    every = "structured_data_unreadable"
                    break
                docs.append(doc)
    variant = None
    if every is None and page["variants"]:
        hits = [v for v in page["variants"] if feed["id"] in (v["variant_id"], v["sku"])]
        if not hits:
            every = "variant_not_found"
        elif len(hits) > 1:
            every = "variant_ambiguous"
        else:
            variant = hits[0]
    if every is not None:
        return PairReport(p["pair_id"], None, tuple(
            _v(f, "needs_review", every, None, None, ("why", every)) for f in FIELDS))
    unread = any(fmt != "json-ld" for fmt, _ in page["structured_data"])
    src = variant if variant is not None else page
    others = frozenset(v["sku"] for v in page["variants"] if v is not variant)
    if variant is not None:
        others -= {variant["sku"]}     # (another variant whose sku is the feed id never gets here: variant_ambiguous)
    state, offer = _ld_offer(docs, others)
    where = ("source", f"variant {variant['variant_id']}" if variant else "page")
    out = {"price": _price(p, feed, page, src, state, offer, unread, where),
           "availability": _availability(feed, src, state, offer, unread, where),
           "title": _title(feed, page, variant),
           "image": _image(feed, page, variant)}
    return PairReport(p["pair_id"], variant["variant_id"] if variant else None, tuple(out[f] for f in FIELDS))


def _price(p, feed, page, src, state, offer, unread, where) -> FieldVerdict:
    def v(verdict, reason, page_value=None, *ev):
        return _v("price", verdict, reason, feed["price"], page_value, where, *ev)

    regular = _feed_money(feed["price"])
    sale = _feed_money(feed["sale_price"]) if feed["sale_price"] is not None else None
    on = _sale_on(feed, p["checked_at"])
    if regular is None or on is None or (feed["sale_price"] is not None and (sale is None or sale[1] != regular[1])):
        return v("needs_review", "feed_price_unreadable")
    want, cur = (sale if on else regular)
    expected = ("expected", f"{_money(want)} {cur} ({'sale price, window holds checked_at' if on else 'regular price'})")
    texts = src["price_texts"]
    if not texts:
        return v("needs_review", "page_value_missing", None, expected)
    if len(texts) > 1:
        return v("needs_review", "multiple_prices", " | ".join(texts), expected)
    text = texts[0]
    if page["tax_display"] not in TAX_DISPLAYS:
        return v("needs_review", "tax_display_unknown", text, expected)
    if page["tax_display"] == "included":
        return v("needs_review", "tax_inclusive", text, expected)
    if unread:
        return v("needs_review", "structured_data_unread", text, expected)
    if page["locale"] not in LOCALES:
        return v("needs_review", "locale_unknown", text, expected)
    got = _page_money(text, page["locale"])
    if type(got) is str:
        return v("needs_review", got, text, expected, ("locale", page["locale"]))
    amount, pcur, explicit = got
    read = ("page_price", f"{_money(amount)} {pcur} ({'explicit' if explicit else 'bare $ read by locale ' + page['locale']})")
    if state == "ambiguous":
        return v("needs_review", "structured_data_ambiguous", text, expected, read)
    if state == "offer":
        ld = _ld_price(offer)
        if ld == "ambiguous":
            return v("needs_review", "structured_data_ambiguous", text, expected, read)
        lamount, lcur = ld
        if (lamount is not None and lamount != amount) or (lcur is not None and lcur != pcur):
            return v("needs_review", "structured_data_conflict", text, expected, read,
                     ("structured_price", f"{'-' if lamount is None else _money(lamount)} {lcur or '-'}"))
    if pcur != cur:
        if explicit:
            return v("mismatch", "currency_differs", text, expected, read)
        return v("needs_review", "currency_inferred", text, expected, read)
    if amount != want:
        return v("mismatch", "price_differs", text, expected, read)
    return v("match", "equal", text, expected, read)


def _availability(feed, src, state, offer, unread, where) -> FieldVerdict:
    fv = "_".join(feed["availability"].casefold().split())
    text = src["availability_text"]

    def v(verdict, reason, *ev):
        return _v("availability", verdict, reason, feed["availability"], text, where, *ev)

    if fv not in AVAILABILITY or _has_control(feed["availability"]):
        return v("needs_review", "feed_availability_unknown")
    if text is None:
        return v("needs_review", "page_value_missing")
    if unread:
        return v("needs_review", "structured_data_unread")
    t = _ws(text)
    pv = None if _has_control(text) else (
        PAGE_AVAILABILITY.get(t) or ("in_stock" if LOW_STOCK.fullmatch(t) else None))
    if pv is None:
        return v("needs_review", "page_availability_unknown")
    read = ("page_availability", pv)
    if state == "ambiguous":
        return v("needs_review", "structured_data_ambiguous", read)
    if state == "offer":
        ld = _ld_availability(offer)
        if ld == "ambiguous":
            return v("needs_review", "structured_data_ambiguous", read)
        if ld is not None and ld != pv:
            return v("needs_review", "structured_data_conflict", read, ("structured_availability", ld))
    if pv != fv:
        return v("mismatch", "availability_differs", read, ("feed_availability", fv))
    return v("match", "equal", read)


def _title(feed, page, variant) -> FieldVerdict:
    ft, pt = feed["title"], page["title"]

    def v(verdict, reason, *ev):
        return _v("title", verdict, reason, ft, pt, *ev)

    if pt is None or not _ws(pt):
        return v("needs_review", "page_value_missing")
    if not _ws(ft):
        return v("needs_review", "feed_value_missing")
    if _has_control(ft) or _has_control(pt):
        return v("needs_review", "title_control_characters")
    f, p = _ws(ft), _ws(pt)
    if f == p:
        return v("match", "equal")
    if variant is not None:
        label = _ws(variant["label"])
        if label and not _has_control(variant["label"]) and f in tuple(p + sep + label for sep in TITLE_SEPARATORS):
            return v("match", "variant_label", ("variant_label", variant["label"]))
    if not _ascii(f) or not _ascii(p):
        return v("needs_review", "title_unsure_characters")
    fw, pw = _TOKENS.findall(f), _TOKENS.findall(p)
    if fw == pw:
        return v("needs_review", "title_punctuation")
    short, long_ = sorted((fw, pw), key=len)
    if short and long_[: len(short)] == short:
        return v("needs_review", "title_partial")
    return v("mismatch", "title_differs")


def _image(feed, page, variant) -> FieldVerdict:
    if variant is not None and variant["image_url"] is not None:
        url, source = variant["image_url"], "variant image"
    elif page["image_url"] is not None:
        url, source = page["image_url"], "main image"
    else:
        url, source = page["og_image"], "og:image"

    def v(verdict, reason, *ev):
        return _v("image", verdict, reason, feed["image_link"], url, ("source", source), *ev)

    if url is None:
        return v("needs_review", "page_value_missing")
    a, b = _url(feed["image_link"]), _url(url)
    if a is None or b is None:
        return v("needs_review", "image_url_unreadable")
    if a == "repeated" or b == "repeated":
        return v("needs_review", "image_query_repeated")
    if a[:2] != b[:2]:
        return v("needs_review", "image_host_differs")
    if a[2] != b[2]:
        if _SIZE_TOKEN.sub("", a[2]) == _SIZE_TOKEN.sub("", b[2]):
            return v("needs_review", "image_size_path")
        return v("mismatch", "image_differs")
    if a[3] != b[3]:
        return v("needs_review", "image_query_differs")
    return v("match", "equal")


# ---------------------------------------------------------------- public
def check_pair(pair: dict) -> PairReport:
    """Judge one feed item against its page snapshot. Malformed input raises ValueError and nothing else."""
    try:
        return _judge(_read_pair(pair))
    except ValueError:
        raise
    except Exception as exc:        # anything unforeseen in a hostile pair is a refusal, never another error
        raise ValueError("the pair cannot be read") from exc


def check(pairs: list) -> list[PairReport]:
    """Judge every pair, in input order. Duplicate pair ids, or more than MAX_PAIRS pairs, raise ValueError."""
    if type(pairs) is not list or len(pairs) > MAX_PAIRS:
        raise ValueError(f"pairs must be a list of at most {MAX_PAIRS} pairs")
    out = [check_pair(x) for x in pairs]
    ids = [r.pair_id for r in out]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate pair_id")
    return out
