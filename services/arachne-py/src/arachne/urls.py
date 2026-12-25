"""URL identity: many spellings of one address, one key, decided before anything is fetched.

The key drops what never selects a page (fragment, default port, tracking and session parameters, parameter order,
escape spelling). It keeps what can: scheme, www, trailing slash, letter case of the path. Those variants are separate
pages to a search engine, and an audit has to see how the site answers each."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit

MAX_URL = 2048                     # the certified fetcher refuses longer ones
TRACKING = frozenset("gclid gbraid wbraid fbclid msclkid dclid yclid ttclid twclid igshid mc_cid mc_eid _ga _gl "
                     "srsltid li_fat_id".split())
SESSION = frozenset("phpsessid jsessionid sessionid session_id".split())
REPEATS_MAX = 3                    # a path segment seen more often than this is a loop of relative links
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})|%")
_IGNORED = re.compile(r"[\t\r\n]")
_SESSION_PATH = re.compile(r";(?:jsessionid|phpsessid)=[^/;?]*", re.I)
PARAMETERS_MAX = 3
_CODE = re.compile(r"(?=[^/]*\d)(?=[^/]*[A-Za-z])[A-Za-z0-9]{8,}")   # letters and digits mixed: made by a machine
_LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")


class BadUrl(ValueError):
    """Not an address a crawler can request."""


@dataclass(frozen=True)
class Url:
    url: str                       # what is requested
    key: str                       # what it is
    host: str
    gate: str                      # the host whose limits apply: www/apex, http/https are one server

    @property
    def path(self) -> str:
        return urlsplit(self.url).path


def _escapes(text: str, safe: str) -> str:
    def one(m: re.Match) -> str:
        if m.group(1) is None:
            return "%25"
        char = chr(int(m.group(1), 16))
        return char if char in _UNRESERVED else "%" + m.group(1).upper()
    return quote(_ESCAPE.sub(one, text), safe=safe + "%", errors="replace")


def _dots(path: str) -> str:
    out: list[str] = []
    parts = path.split("/")
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part == "..":
            if len(out) > 1:
                out.pop()
            if last:
                out.append("")
        elif part == ".":
            if last:
                out.append("")
        else:
            out.append(part)
    joined = "/".join(out)
    return joined if joined.startswith("/") else "/" + joined


def _dropped(pair: str) -> bool:
    name = pair.partition("=")[0].lower()
    return not pair or name.startswith(("utm_", "aspsessionid")) or name in TRACKING or name in SESSION


def gate_key(host: str) -> str:
    return host.removeprefix("www.")


def absolute(href: str, base: str | None = None) -> str:
    """The address as the page wrote it, joined to ``base`` the way a browser does."""
    text = _IGNORED.sub("", href).strip(" \x00\x0b\x0c")
    head = re.split(r"[?#]", text, maxsplit=1)[0]
    text = head.replace("\\", "/") + text[len(head):]
    try:
        return urljoin(base, text) if base else text
    except ValueError:
        raise BadUrl("unreadable") from None


def parse(href: str, base: str | None = None) -> Url:
    """The address ``href`` means on a page at ``base``. BadUrl for anything that is not a plain web address."""
    try:
        parts = urlsplit(absolute(href, base))
        port, name = parts.port, (parts.hostname or "").rstrip(".")
    except ValueError:
        raise BadUrl("unreadable") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise BadUrl("not a web address")
    if "@" in parts.netloc:
        raise BadUrl("credentials in the address")
    if ":" in name:
        host = f"[{name.lower()}]"
    else:
        try:
            host = name.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise BadUrl("host name") from None
        if not host or len(host) > 253 or not all(_LABEL.fullmatch(label) for label in host.split(".")):
            raise BadUrl("host name")
    netloc = host if port in (None, 443 if scheme == "https" else 80) else f"{host}:{port}"
    path = _dots(_escapes(_SESSION_PATH.sub("", parts.path) or "/", "/!$&'()*+,;=:@"))
    pairs = [p for p in _escapes(parts.query, "/?!$'()*+,;=:@&").split("&") if not _dropped(p)]
    origin = f"{scheme}://{netloc}{path}"
    url = origin + ("?" + "&".join(pairs) if pairs else "")
    if len(url) > MAX_URL:
        raise BadUrl("too long")
    ordered = sorted(pairs, key=lambda p: p.partition("=")[0])          # stable: a=2&a=1 keeps its order
    return Url(url, origin + ("?" + "&".join(ordered) if ordered else ""), host, gate_key(host))


def pattern(url: str) -> str:
    """The form an address shares with others made by the same rule: numbers and codes in the path are blanks, so is
    the last segment, and a parameter counts by its name alone. More than three parameters are one form: a filter that
    keeps adding names would otherwise never repeat."""
    parts = urlsplit(url)
    names = sorted({p.partition("=")[0] for p in parts.query.split("&") if p})
    segments = ["#" if _CODE.fullmatch(s) else re.sub(r"\d+", "N", s) for s in parts.path.split("/") if s]
    if names:
        return "/" + "/".join(segments) + "?" + ("&".join(names) if len(names) <= PARAMETERS_MAX else "+")
    return "/" + "/".join([*segments[:-1], "*"] if segments else [])


def repeats(path: str) -> bool:
    """/a/b/a/b/a/b/a/b: a relative link that keeps nesting into itself."""
    parts = [p for p in path.split("/") if p]
    return any(parts.count(p) > REPEATS_MAX for p in set(parts))


def in_scope(url: Url, hosts: list[str]) -> bool:
    return url.gate in {gate_key(h) for h in hosts}
