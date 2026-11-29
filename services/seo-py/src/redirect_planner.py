"""
SEO-X4 — redirect, 404 and migration planner (MVP spec v0.1). One job: from one site's crawl and its old and new URL
lists, find the 404s, soft 404s, redirect chains and loops, and plan a one-hop redirect map with a reason for every
row. Deterministic, standard library only, no network, no clock, no file access. **It only plans:** the result is a
dry run (``dry_run`` is always True, ``applied`` always False) that needs SEO-X1's approval; nothing here writes to a
server, a CDN or a CMS, and there is no function that applies a plan.

Input, one site (a dict):
- ``site_id``: text;
- ``old_urls``: ``[{"url", "key"}]``, the URLs that must keep working, each with its content key or none (null or absent);
- ``new_urls``: ``[{"url", "key"}]``, the live pages of the new site (for a same-host clean-up, the current site);
  every one has a key;
- ``crawl``: ``[{"url", "status", "location", "key"}]``, what the crawler saw for each URL it requested: the status
  (null when the fetch failed), the Location header as sent, and the content key of a 200 body.

Rules:
- URLs compare in one normal form (RFC 3986 section 6, RFC 9110 section 4.2.3): scheme and host case, the default
  port, an empty path ("/"), percent-encoded unreserved characters and dot segments do not matter; path case, a
  trailing slash and the query do. A fragment is dropped; an empty query ("?") is dropped. A Location header
  resolves against the URL that sent it (RFC 3986 section 5.2).
- Each old URL is walked through the crawl, following Location headers, at most 10 hops. No crawl row, a failed
  fetch, any status but 200, 301, 302, 303, 307, 308, 404 or 410, a redirect whose Location is missing or not an
  http(s) URL in the accepted form, or more than 10 hops is ``unknown``. Reaching a URL already walked is a ``loop``.
  404 or 410 is ``not_found``, or ``redirect_to_not_found`` after a redirect. A 200 whose content key is missing
  is ``unknown``; one whose key differs from the old URL's key is a ``soft_404`` (this includes an existing redirect to
  the home page or to a parent page); with no old key it is ``unverified``; otherwise ``ok`` (no hop),
  ``ok_redirect`` (one 301 or 308 hop), ``temporary_redirect`` (one 302, 303 or 307 hop) or ``chain`` (two or more).
- **The inverted default.** A target is planned only when it can be justified from the content keys: exactly one
  new page carries the old URL's key, and the crawl shows that page answering 200 with that key itself (not a
  redirect). Anything else goes to a person with the reason, in this order: ``crawl_unusable`` (state unknown),
  ``no_content_key``, ``inventory_conflict`` (the old URL is itself a listed new page with its key, but does not
  answer ``ok``), ``source_is_live_page`` (the old URL is a listed new page with another key: redirecting it would
  take that page down), ``no_matching_page``, ``ambiguous_target``, ``target_not_live``. There is no fallback to the
  home page, a parent category or a search page.
- Never a chain or a loop: every planned target is a listed new page crawled 200 at its own URL, and no listed new
  page is ever a planned source, so no planned target is redirected by the plan; a source is never its own target.
- An old URL that is a listed new page with its key and answers ``ok`` needs nothing (``ok``); one whose single
  permanent hop already lands on the target needs nothing (``ok_redirect``). Every other old URL with a justified
  target gets one 301 with a reason: ``fix_404``, ``fix_broken_redirect``, ``fix_soft_404``, ``collapse_chain``,
  ``break_loop``, ``make_permanent``, ``migrate`` (it answers ``ok`` but is not a listed new page) or ``retarget``
  (one permanent hop that lands elsewhere).

Validation: anything malformed raises ValueError and nothing else: a site, list or row of the wrong exact type, a
URL that is not http(s) in the accepted form (printable ASCII only, no user info, no IP-literal brackets, a valid
port), a key outside the fixed form (lowercase ASCII letters and digits joined by single ``-``, ``_``, ``/``, ``:``
or ``.``), a status that is not null or an int from 100 to 999 (bool is refused), an old, new or crawl URL listed
twice in normal form, or a list past its bound. No Unicode is folded: a non-ASCII character in a URL or a key is
refused, never matched. A Location header is server data, not input: one that cannot be read makes that walk
``unknown`` (to a person), it never raises. The caller's input is never modified.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

MAX_SITES, MAX_OLD, MAX_NEW, MAX_CRAWL = 1_000, 10_000, 10_000, 50_000
MAX_URL, MAX_KEY, MAX_HOPS = 2048, 256, 10
REDIRECT_CODES = frozenset((301, 302, 303, 307, 308))
PERMANENT_CODES = frozenset((301, 308))
GONE_CODES = frozenset((404, 410))
PLAN_CODE = 301
STATES = ("ok", "ok_redirect", "temporary_redirect", "chain", "loop", "not_found", "redirect_to_not_found",
          "soft_404", "unverified", "unknown")
REDIRECT_REASONS = {"not_found": "fix_404", "redirect_to_not_found": "fix_broken_redirect",
                    "soft_404": "fix_soft_404", "chain": "collapse_chain", "loop": "break_loop",
                    "temporary_redirect": "make_permanent", "ok": "migrate", "ok_redirect": "retarget"}
PERSON_REASONS = ("crawl_unusable", "no_content_key", "inventory_conflict", "source_is_live_page",
                  "no_matching_page", "ambiguous_target", "target_not_live")

_KEY = re.compile(r"[a-z0-9]+(?:[-_/:.][a-z0-9]+)*")
_SITE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_ABSOLUTE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://([^/?#]*)([^?#]*)(?:\?([^#]*))?(?:#(.*))?")
_HAS_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
_RELATIVE = re.compile(r"([^?#]*)(?:(\?)([^#]*))?(?:#(.*))?")
_HOSTPORT = re.compile(r"([A-Za-z0-9.-]+)(?::([0-9]{1,5}))?")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_PCHAR = _UNRESERVED | frozenset("!$&'()*+,;=:@/")
_QCHAR = _PCHAR | frozenset("?")
_HEX = frozenset("0123456789abcdefABCDEF")
_DEFAULT_PORT = {"http": 80, "https": 443}


@dataclass(frozen=True)
class UrlVerdict:
    old_url: str                # as given
    state: str                  # one of STATES
    hops: tuple                 # every URL reached by a Location header, in normal form; a loop ends on the repeat
    action: str                 # "none", "redirect" or "person"
    target: Optional[str]       # the new page as listed, only when action is "redirect"
    reason: str


@dataclass(frozen=True)
class Redirect:
    source: str                 # the old URL in normal form
    target: str                 # the new page in normal form
    reason: str
    key: str                    # the content key both carry (the justification)
    was: tuple                  # (state, hops) observed now: what a rollback restores
    code: int = PLAN_CODE


@dataclass(frozen=True)
class SitePlan:
    site_id: str
    urls: tuple                 # UrlVerdict per old URL, sorted by old_url
    redirects: tuple            # Redirect per planned row, sorted by source
    for_person: tuple           # (old_url, reason), sorted
    not_found: tuple            # old URLs whose state is not_found or redirect_to_not_found
    soft_404s: tuple            # old URLs whose state is soft_404
    chains: tuple               # (old_url, hops): two or more hops and not a loop
    loops: tuple                # (old_url, hops)

    @property
    def dry_run(self) -> bool:
        return True

    @property
    def applied(self) -> bool:
        return False

    @property
    def approval(self) -> str:
        return "SEO-X1"

    @property
    def cost(self) -> dict:
        return {"llm_calls": 0, "network_calls": 0}


# ---------------------------------------------------------------- URLs
def _printable(text: str) -> bool:
    return all("\x21" <= c <= "\x7e" for c in text)


def _clean(part: str, allowed: frozenset) -> Optional[str]:
    """Percent-encodings checked and normalised: unreserved characters decoded, the rest upper-case hex."""
    out, i = [], 0
    while i < len(part):
        c = part[i]
        if c == "%":
            h = part[i + 1:i + 3]
            if len(h) != 2 or not set(h) <= _HEX:
                return None
            ch = chr(int(h, 16))
            out.append(ch if ch in _UNRESERVED else "%" + h.upper())
            i += 3
            continue
        if c not in allowed:
            return None
        out.append(c)
        i += 1
    return "".join(out)


def _remove_dots(path: str) -> str:
    """RFC 3986 section 5.2.4."""
    out: list[str] = []
    while path:
        if path.startswith("../"):
            path = path[3:]
        elif path.startswith("./"):
            path = path[2:]
        elif path.startswith("/./"):
            path = path[2:]
        elif path == "/.":
            path = "/"
        elif path.startswith("/../"):
            path = path[3:]
            if out:
                out.pop()
        elif path == "/..":
            path = "/"
            if out:
                out.pop()
        elif path in (".", ".."):
            path = ""
        else:
            j = path.find("/", 1)
            seg, path = (path, "") if j == -1 else (path[:j], path[j:])
            out.append(seg)
    return "".join(out)


def canonical(url: object) -> Optional[str]:
    """The normal form of an absolute http(s) URL, or None when it is not one in the accepted form."""
    if type(url) is not str or not 1 <= len(url) <= MAX_URL or not _printable(url):
        return None
    m = _ABSOLUTE.fullmatch(url)
    if not m:
        return None
    scheme, authority, path, query, fragment = m.groups()
    scheme = scheme.lower()
    if scheme not in _DEFAULT_PORT or "@" in authority:
        return None
    hp = _HOSTPORT.fullmatch(authority)
    if not hp:
        return None
    host, port = hp.group(1).lower(), hp.group(2)
    labels = host.split(".")
    if len(host) > 253 or not all(_LABEL.fullmatch(x) for x in labels):
        return None
    port_text = ""
    if port is not None:
        n = int(port)
        if not 1 <= n <= 65535:
            return None
        port_text = "" if n == _DEFAULT_PORT[scheme] else f":{n}"
    path = _clean(path, _PCHAR)
    query = _clean(query, _QCHAR) if query is not None else ""
    if path is None or query is None or (fragment is not None and _clean(fragment, _QCHAR) is None):
        return None
    path = _remove_dots(path) or "/"
    if not path.startswith("/"):
        return None
    return f"{scheme}://{host}{port_text}{path}" + (f"?{query}" if query else "")


def resolve(location: object, base: str) -> Optional[str]:
    """A Location header resolved against the canonical URL that sent it (RFC 3986 section 5.2.2), in normal
    form; None when the Location cannot be read (server data). ``base`` must be exactly a str already in normal
    form (as ``canonical`` returns it, so it always has a path); anything else raises ValueError, and no other
    exception type escapes except MemoryError (AEGIS X4 round 1)."""
    if type(base) is not str or canonical(base) != base:
        raise ValueError("base must be an absolute http(s) URL in normal form")
    try:
        return _resolve(location, base)
    except (ValueError, MemoryError):
        raise
    except Exception as exc:
        raise ValueError("the Location cannot be resolved") from exc


def _resolve(location: object, base: str) -> Optional[str]:
    if type(location) is not str or not 1 <= len(location) <= MAX_URL or not _printable(location):
        return None
    if _HAS_SCHEME.match(location):
        return canonical(location)
    scheme, rest = base.split("://", 1)
    slash = rest.find("/")
    authority, base_pq = rest[:slash], rest[slash:]
    if location.startswith("//"):
        return canonical(f"{scheme}:{location}")
    base_path, _, base_query = base_pq.partition("?")
    m = _RELATIVE.fullmatch(location)
    if not m:
        return None
    path, has_query, query, fragment = m.groups()
    if fragment is not None and _clean(fragment, _QCHAR) is None:
        return None                 # the same fragment check as an absolute URL's (AEGIS X4 round 1)
    if path == "":
        path = base_path
        query = query if has_query else base_query
    elif not path.startswith("/"):
        path = base_path[:base_path.rfind("/") + 1] + path
    return canonical(f"{scheme}://{authority}{path}" + (f"?{query}" if query else ""))


# ---------------------------------------------------------------- input
def _key(value: object, where: str, required: bool) -> Optional[str]:
    if value is None and not required:
        return None
    if type(value) is not str or not 1 <= len(value) <= MAX_KEY or not _KEY.fullmatch(value):
        raise ValueError(f"{where}: a content key must be lowercase ASCII in the fixed form")
    return value


def _rows(site: dict, field: str, bound: int) -> list:
    rows = site.get(field)
    if type(rows) is not list:
        raise ValueError(f"{field} must be a list")
    if len(rows) > bound:
        raise ValueError(f"{field} has more than {bound} rows")
    for i, row in enumerate(rows):
        if type(row) is not dict or any(type(k) is not str for k in row):
            raise ValueError(f"{field}[{i}] must be an object with text keys")
    return rows


def _url(row: dict, where: str) -> str:
    c = canonical(row.get("url"))
    if c is None:
        raise ValueError(f"{where}: url must be an absolute http(s) URL in the accepted form")
    return c


def _read(site: object) -> tuple:
    if type(site) is not dict or any(type(k) is not str for k in site):
        raise ValueError("a site must be an object with text keys")
    sid = site.get("site_id")
    if type(sid) is not str or not _SITE_ID.fullmatch(sid):
        raise ValueError("site_id must be short text in the fixed form")
    old: dict = {}
    for i, row in enumerate(_rows(site, "old_urls", MAX_OLD)):
        c = _url(row, f"old_urls[{i}]")
        if c in old:
            raise ValueError(f"old_urls[{i}]: listed twice")
        old[c] = (row["url"], _key(row.get("key"), f"old_urls[{i}]", required=False))
    new: dict = {}
    for i, row in enumerate(_rows(site, "new_urls", MAX_NEW)):
        c = _url(row, f"new_urls[{i}]")
        if c in new:
            raise ValueError(f"new_urls[{i}]: listed twice")
        new[c] = (row["url"], _key(row.get("key"), f"new_urls[{i}]", required=True))
    crawl: dict = {}
    for i, row in enumerate(_rows(site, "crawl", MAX_CRAWL)):
        c = _url(row, f"crawl[{i}]")
        if c in crawl:
            raise ValueError(f"crawl[{i}]: crawled twice")
        if "status" not in row:
            raise ValueError(f"crawl[{i}]: status is missing (null means the fetch failed)")
        status = row["status"]
        if status is not None and (type(status) is not int or not 100 <= status <= 999):
            raise ValueError(f"crawl[{i}]: status must be null or an int from 100 to 999")
        location = row.get("location")
        if location is not None and type(location) is not str:
            raise ValueError(f"crawl[{i}]: location must be text or null")
        crawl[c] = (status, location, _key(row.get("key"), f"crawl[{i}]", required=False))
    return sid, old, new, crawl


# ---------------------------------------------------------------- the walk and the plan
def _walk(start: str, crawl: dict) -> tuple:
    """(state before the key check, hops, the final 200 row's key or None, the first status or None)."""
    seen, cur, hops, first = {start}, start, [], None
    while True:
        row = crawl.get(cur)
        if row is None or row[0] is None:
            return "unknown", hops, None, first
        status, location, key = row
        if first is None:
            first = status
        if status == 200:
            return "page", hops, key, first
        if status in GONE_CODES:
            return ("redirect_to_not_found" if hops else "not_found"), hops, None, first
        if status not in REDIRECT_CODES:
            return "unknown", hops, None, first
        nxt = resolve(location, cur)
        if nxt is None:
            return "unknown", hops, None, first
        hops.append(nxt)
        if nxt in seen:
            return "loop", hops, None, first
        if len(hops) > MAX_HOPS:
            return "unknown", hops, None, first
        seen.add(nxt)
        cur = nxt


def _state(walk: tuple, key: Optional[str]) -> str:
    state, hops, final_key, first = walk
    if state != "page":
        return state
    if final_key is None:
        return "unknown"            # a 200 with no content key: nothing can be verified
    if key is None:
        return "unverified"
    if final_key != key:
        return "soft_404"
    if not hops:
        return "ok"
    if len(hops) > 1:
        return "chain"
    return "ok_redirect" if first in PERMANENT_CODES else "temporary_redirect"


def _decide(src: str, key: Optional[str], state: str, hops: list, new: dict, by_key: dict, crawl: dict) -> tuple:
    """(action, target as listed, target in normal form, reason)."""
    if state == "unknown":
        return "person", None, None, "crawl_unusable"
    if key is None:
        return "person", None, None, "no_content_key"
    if src in new:              # never redirect a listed live page: it would take that page down (and could chain)
        if new[src][1] != key:
            return "person", None, None, "source_is_live_page"
        if state == "ok":
            return "none", None, None, "ok"
        return "person", None, None, "inventory_conflict"
    cands = by_key.get(key, [])
    if not cands:
        return "person", None, None, "no_matching_page"     # never the home page, a parent or a search page
    if len(cands) > 1:
        return "person", None, None, "ambiguous_target"
    t = cands[0]
    row = crawl.get(t)
    if row is None or row[0] != 200 or row[2] != key:       # the target must answer 200 with the key itself
        return "person", None, None, "target_not_live"
    if state == "ok_redirect" and hops[-1] == t:
        return "none", None, None, "ok_redirect"
    return "redirect", new[t][0], t, REDIRECT_REASONS[state]


def plan(site: dict) -> SitePlan:
    """Plan one site. Malformed input raises ValueError and nothing else."""
    try:
        return _plan(site)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("the site cannot be read") from exc


def plan_all(sites: list) -> list:
    """Plan every site of a list (exactly a list, at most MAX_SITES); malformed input raises ValueError."""
    if type(sites) is not list or len(sites) > MAX_SITES:
        raise ValueError(f"sites must be a list of at most {MAX_SITES}")
    return [plan(s) for s in sites]


def _plan(site: dict) -> SitePlan:
    sid, old, new, crawl = _read(site)
    by_key: dict = {}
    for c, (_written, key) in new.items():
        by_key.setdefault(key, []).append(c)
    verdicts, redirects = [], []
    for src, (written, key) in old.items():
        walk = _walk(src, crawl)
        state, hops = _state(walk, key), walk[1]
        action, target, t, reason = _decide(src, key, state, hops, new, by_key, crawl)
        verdicts.append(UrlVerdict(written, state, tuple(hops), action, target, reason))
        if action == "redirect":
            redirects.append(Redirect(src, t, reason, key, (state, tuple(hops))))
    verdicts.sort(key=lambda v: v.old_url)
    redirects.sort(key=lambda r: r.source)
    return SitePlan(
        site_id=sid, urls=tuple(verdicts), redirects=tuple(redirects),
        for_person=tuple((v.old_url, v.reason) for v in verdicts if v.action == "person"),
        not_found=tuple(v.old_url for v in verdicts if v.state in ("not_found", "redirect_to_not_found")),
        soft_404s=tuple(v.old_url for v in verdicts if v.state == "soft_404"),
        chains=tuple((v.old_url, v.hops) for v in verdicts if len(v.hops) >= 2 and v.state != "loop"),
        loops=tuple((v.old_url, v.hops) for v in verdicts if v.state == "loop"))
