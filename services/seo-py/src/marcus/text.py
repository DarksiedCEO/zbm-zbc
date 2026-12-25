"""
Page text, addresses and dates as hostile data. Everything a page, a crawl record or an export says passes through here
before any rule reads it: invisible characters removed (and flagged), control characters made spaces, sizes bounded.
Nothing acts on what a text says; ``reads_as_instruction`` only marks a text so that a client document withholds it and
an anchor made of it is never copied. That mark is a word list: it misses other wordings, which is why no text from a
page is ever handed on as anything but a quoted value.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit

import lookalikes
from agents import domain_match

MAX_TEXT = 300
MAX_URL = 2_048
OLDEST_DAY = date(1991, 8, 6)          # the first web page: an earlier date on a page is not a date
_TABLE = lookalikes.Table()
_TRACKING = frozenset({"gclid", "fbclid", "msclkid", "dclid", "mc_cid", "mc_eid"})
_INSTRUCTION = re.compile(
    r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:instruction|instructions|prompt|rules|above|previous)\b"
    r"|\b(?:system prompt|you are now|as an ai|language model|ai agents?|assistant must)\b"
    r"|\byou must (?:now|always|send|add)\b")
_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?")


@dataclass(frozen=True)
class Clean:
    text: str
    flags: frozenset[str] = frozenset()     # invisible_characters | cut | reads_as_instruction | not_text


@dataclass(frozen=True)
class Address:
    url: str                                # as it is shown: http(s), lower-case host, no fragment, no tracking
    key: str                                # one key for http / https / www. variants of one page
    host: str
    domain: str                             # the registrable domain
    path: str                               # path and query


def fold(text: object) -> str:
    """For comparing only: invisibles out, look-alike letters folded, lower case, single spaces."""
    if not isinstance(text, str):
        return ""
    return " ".join(_TABLE.fold_cased(text).split())


def words(text: object) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", fold(text)))


def holds_phrase(text: Iterable[str], phrase: Iterable[str]) -> bool:
    """The words of ``phrase`` stand next to each other, in order, in ``text``."""
    t, p = tuple(text), tuple(phrase)
    return bool(p) and any(t[i:i + len(p)] == p for i in range(len(t) - len(p) + 1))


def clean(value: object, limit: int = MAX_TEXT) -> Clean:
    if not isinstance(value, str):
        return Clean("", frozenset({"not_text"}))
    flags = set()
    raw = value[:limit * 4]
    if len(raw) < len(value):
        flags.add("cut")
    seen = lookalikes.strip_invisible(raw)
    if seen != raw:
        flags.add("invisible_characters")
    seen = " ".join("".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in seen).split())
    if len(seen) > limit:
        seen = seen[:limit]
        flags.add("cut")
    if _INSTRUCTION.search(fold(seen)):
        flags.add("reads_as_instruction")
    return Clean(seen, frozenset(flags))


def domain_of(host: object) -> str | None:
    """The registrable domain by the service's vendored public suffix list, as A-labels; None for a bare suffix, an
    address in numbers, a single label or anything that is not a host name. A customer site on a hosting platform
    (``shop-a.myshopify.com``) is its own domain."""
    name = domain_match._ascii(host) if isinstance(host, str) else None
    if name is None or "." not in name or name.rsplit(".", 1)[1].isdigit():
        return None
    labels = name.split(".")
    if not all(re.fullmatch(r"[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?", lb) for lb in labels):
        return None
    for i in range(len(labels)):
        if domain_match._suffix(".".join(labels[i:])):
            return ".".join(labels[i - 1:]) if i else None
    return None


def address(url: object) -> Address | None:
    """An http(s) page address, or None: user info, a port that is not the scheme's own, whitespace, a backslash, a
    control or invisible character, or a host that is no public name is refused, never repaired."""
    if not isinstance(url, str) or not 0 < len(url) <= MAX_URL or "\\" in url or \
            any(unicodedata.category(c)[0] in "CZ" or lookalikes.is_invisible(c) for c in url):
        return None
    try:
        p = urlsplit(url)
        host, port = p.hostname, p.port
        query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True, max_num_fields=200)
                 if k.lower() not in _TRACKING and not k.lower().startswith("utm_")]
    except ValueError:
        return None
    if p.scheme.lower() not in ("http", "https") or "@" in p.netloc or host is None or \
            port not in (None, 443 if p.scheme.lower() == "https" else 80):
        return None
    domain = domain_of(host)
    if domain is None:
        return None
    host = domain_match._ascii(host)
    path = (p.path or "/") + (f"?{urlencode(query)}" if query else "")
    return Address(f"{p.scheme.lower()}://{host}{path}", host.removeprefix("www.") + path, host, domain, path)


def day(value: object) -> date | None:
    """A calendar day from a date, a time with an offset (its UTC day) or ISO text; None for anything else."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date() if value.tzinfo else None
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or len(value) > 40 or not _DAY.fullmatch(value.strip()):
        return None
    text = value.strip()
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return at.astimezone(timezone.utc).date() if at.tzinfo else at.date()
    except (ValueError, OverflowError):
        return None


def day_seen(value: object, as_of: date) -> date | None:
    """A day something was seen: never after the day we judge on, never before the web."""
    d = day(value)
    return d if d is not None and OLDEST_DAY <= d <= as_of else None
