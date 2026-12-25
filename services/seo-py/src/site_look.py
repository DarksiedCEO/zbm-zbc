"""Before a site audit is sold: did the client show that the site is his, and would our crawler get in? A handful of
requests with the service's own fetcher; robots.txt is honoured. Pure but for the fetcher that is given in.

Three answers, never two: ``yes``, ``no`` with a reason that is about the site, ``unknown`` for everything else."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from primitives import Killed
from primitives.fetch import PRODUCT_TOKEN
from primitives.robots import Robots

PROOF_PATH = "/.well-known/zbm-site-check.txt"
PROOF_MAX = 4096
SITEMAPS_MAX = 9                    # one index and eight files, or what robots.txt names
_LOC = re.compile(rb"<(?:[a-z0-9]{1,20}:)?loc>\s*(?:<!\[CDATA\[)?\s*(https?://[^<\]\s]{1,2048})", re.I)
_INDEX = re.compile(rb"<(?:[a-z0-9]{1,20}:)?sitemapindex[\s>]", re.I)


def proof_line(secret: bytes, client: str, host: str) -> str:
    """The same for the same client and site, and nobody can make it for another one."""
    text = f"site-check\n{client}\n{host}".encode()
    return "zbm-site-check=" + hmac.new(secret, text, hashlib.sha256).hexdigest()[:40]


def same_site(host: str | None, other: str) -> bool:
    return (host or "").lower().removeprefix("www.") == other.removeprefix("www.")


def _get(fetcher: Any, url: str, guard: Callable, **more: Any):
    got = fetcher.fetch(url, guard=guard, **more)
    if got.state == "KILLED":
        raise Killed(got.detail or "KILLED")
    return got


def proven(fetcher: Any, site: str, line: str, guard: Callable) -> bool:
    """The file is on the site itself: one that another host answers after a redirect proves nothing."""
    got = _get(fetcher, site + PROOF_PATH, guard, honor_robots=False)
    if not got.ok or got.status != 200 or len(got.body or b"") > PROOF_MAX \
            or not same_site(urlsplit(got.final_url).hostname, urlsplit(site).hostname or ""):
        return False
    return any(hmac.compare_digest(x.strip().encode(), line.encode()) for x in got.text().splitlines())


def look(fetcher: Any, site: str, guard: Callable, pages_max: int) -> dict:
    """{readable, reason, pages}. ``pages``: how many the sitemap names, None when it does not say."""
    def says(word: str, why: str | None = None, pages: int | None = None) -> dict:
        return {"readable": word, "reason": why, "pages": pages}
    host = urlsplit(site).hostname or ""
    robots = fetcher.robots(site, guard=guard)
    if robots["fetch"]["state"] == "KILLED":
        raise Killed(robots["fetch"]["detail"] or "KILLED")
    rules: Robots | None = robots["parsed"]
    if rules is None and not robots["default_allow"]:
        return says("unknown", "SITE_DOES_NOT_ANSWER")
    if rules is not None and not rules.decide(PRODUCT_TOKEN, "/")["allowed"]:
        return says("no", "SITE_ROBOTS_KEEPS_US_OUT")
    home = _get(fetcher, site + "/", guard)
    if home.state == "TOO_LARGE":
        return says("unknown", "SITE_DOES_NOT_ANSWER")
    if not home.ok or home.status is None or home.status >= 500 or home.status in (404, 410):
        return says("unknown", "SITE_DOES_NOT_ANSWER")
    if not same_site(urlsplit(home.final_url).hostname, host):
        return says("no", "SITE_LEADS_ELSEWHERE")
    if home.status >= 400:
        return says("no", "SITE_REFUSES_US")
    pages = _named(fetcher, site, host, rules, guard, pages_max)
    return says("no", "SITE_TOO_LARGE", pages) if pages is not None and pages > pages_max else says("yes", None, pages)


def _named(fetcher: Any, site: str, host: str, rules: Robots | None, guard: Callable, pages_max: int) -> int | None:
    waiting = [u for u in (rules.sitemaps if rules else []) if same_site(_host(u), host)] or [site + "/sitemap.xml"]
    seen: set[str] = set()
    pages: set[bytes] = set()
    said = False
    while waiting and len(seen) < SITEMAPS_MAX and len(pages) <= pages_max:
        url = waiting.pop(0)
        if url in seen:
            continue
        seen.add(url)
        got = _get(fetcher, url, guard)
        if got.state == "TOO_LARGE":                        # a list of that size names more than we read
            return pages_max + 1
        if not got.ok or got.status != 200 or got.body is None:
            continue
        found = _LOC.findall(got.body)
        said = said or bool(found)
        if _INDEX.search(got.body):
            waiting += [u for x in found if same_site(_host(u := x.decode("ascii", "replace")), host)]
        else:
            pages.update(found)
    if waiting and len(pages) <= pages_max and len(seen) >= SITEMAPS_MAX:
        return None                                         # more lists than we ask for: not known
    return len(pages) if said else None


def _host(url: str) -> str | None:
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None
