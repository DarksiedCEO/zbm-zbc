"""Rules on addresses: links, files, redirects, pages nobody links to, slow answers, a second look."""

from __future__ import annotations

from collections.abc import Callable
from statistics import median
from urllib.parse import urlsplit

from crawl_rules.site import GONE, Desk, Site, grouped
from crawl_rules.types import Record

SLOW_MS = 1800
UNCLEAR = "the address gave no clear answer"
BACKSTAGE = ("cart", "checkout", "admin", "analytics", "tracking", "stats", "pixel")


def _gone(site: Site, desk: Desk, *, internal: bool) -> None:
    for key, links in grouped((k["to_key"], k) for k in site.links if k["internal"] is internal).items():
        url, status = links[0]["to"], links[0]["to_status"]
        end = site.end_of(key) if status and 300 <= status < 400 else None
        last = end["status"] if end else status
        if last in GONE:
            desk.saw(url)
            pages = [k["from"] for k in links]
            via = f"it redirects to {end['url']}" if end else ""
            desk.find(url, f"The page is gone (it answers {last}), and {_count(pages)} still to it.",
                      [f"{url} answers {status}", via, f"linked from {pages[0]}"], pages)
        elif last is not None and last < 400 and links[0]["to_state"] == "DONE":
            desk.saw(url)
        elif links[0]["to_state"] == "SKIPPED":
            continue  # forbidden by robots.txt, or part of an endless list: nothing to say, on purpose
        elif links[0]["to_state"] == "NOT_CHECKED":
            desk.skip(url, "the address was not asked in this crawl")
        else:
            desk.skip(url, UNCLEAR)


def _count(pages: list[str]) -> str:
    n = len(set(pages))
    return "1 page links" if n == 1 else f"{n} pages link"


def broken_link(site: Site, desk: Desk) -> None:
    site.unread(desk)
    _gone(site, desk, internal=True)


def broken_external_link(site: Site, desk: Desk) -> None:
    site.unread(desk)
    _gone(site, desk, internal=False)


def redirect_loop(site: Site, desk: Desk) -> None:
    loops: dict[frozenset[str], tuple[list[Record], list[Record]]] = {}  # loop -> (its steps, the addresses that lead in)
    for r in site.records:
        if r["kind"] == "PAGE" and r["state"] == "SKIPPED" and r["reason"] == "HOPS":
            desk.skip(r["url"], "too many redirects to follow to the end")
        if r["kind"] != "PAGE" or r["state"] != "DONE" or not r["redirect_to"]:
            continue
        path: dict[str, Record] = {}
        here: Record | None = r
        while here is not None and here["key"] not in path and here["redirect_to"]:
            path[here["key"]] = here
            here = site.at.get(here["redirect_to"])
        if here is None or here["key"] not in path:
            desk.saw(r["url"])
            continue
        steps = list(path.values())[list(path).index(here["key"]):]
        if any("set-cookie" in s["headers"] for s in steps):
            desk.skip(r["url"], "the redirect sets a cookie, which a visitor's browser would send back")
            continue
        desk.saw(r["url"])
        loops.setdefault(frozenset(s["key"] for s in steps), (steps, []))[1].append(r)
    for steps, entries in loops.values():
        first = next((r["url"] for r in entries if site.linking.get(r["key"])), steps[0]["url"])
        urls = [s["url"] for s in steps]
        desk.find(first, "The address redirects in a circle and never shows a page.", [" -> ".join([*urls, urls[0]])],
                  [p for r in entries for p in site.linking.get(r["key"], ())])


def broken_asset(site: Site, desk: Desk) -> None:
    site.unread(desk)
    used = grouped((u, p.url) for p in site.pages for u in dict.fromkeys([*p.x["assets"], *(i["url"] for i in p.x["images"])]))
    for url, pages in used.items():
        r = site.at.get(url)
        if r is None or r["state"] == "QUEUED":
            desk.skip(url, "the file was not asked in this crawl")
        elif r["state"] == "SKIPPED":
            continue
        elif r["status"] in GONE:
            desk.saw(url)
            n = len(set(pages))
            desk.find(url, f"The file is gone (it answers {r['status']}), and {n} {'page needs' if n == 1 else 'pages need'} it.",
                      [f"{url} answers {r['status']}", f"used on {pages[0]}"], pages)
        elif r["state"] == "DONE" and (r["status"] or 999) < 400:
            desk.saw(url)
        else:
            desk.skip(url, UNCLEAR)


def robots_blocks_asset(site: Site, desk: Desk) -> None:
    site.unread(desk)
    used = grouped((u, p.url) for p in site.pages for u in p.x["assets"])
    for url, pages in used.items():
        r, parts = site.at.get(url), urlsplit(url)
        if r is None or r["state"] == "QUEUED":
            desk.skip(url, "the file was not asked in this crawl")
            continue
        desk.saw(url)
        own = any(urlsplit(p).netloc == parts.netloc for p in pages)
        if r["state"] == "SKIPPED" and r["reason"] == "ROBOTS" and own and not any(w in parts.path.lower() for w in BACKSTAGE):
            desk.find(url, "robots.txt forbids crawlers a file that pages need to look and work as they should.",
                      ["robots.txt forbids it to our crawler; check the rules for Googlebot as well", f"used on {pages[0]}"], pages)


def _kept(x: Record) -> int:
    """Every link of a page that the record accounts for: the total counts mail, phone and script links too."""
    return len(x["links"]) + len(x["tel"]) + x["mailto_count"] + x["links_other"] + x["links_unreadable"]


def orphan_page(site: Site, desk: Desk) -> None:
    site.unread(desk)
    whole = site.summary["complete"]
    if any(p.x["links_total"] > _kept(p.x) for p in site.pages):
        doubt = "a page has more links than were kept"
    elif any(p.scripts_unread for p in site.pages):
        doubt = "scripts were not run, and they may add links"
    else:
        doubt = "" if whole else "the crawl was stopped before the end"
    linked: set[str] = set()
    for key, pages in site.linking.items():
        end = site.end_of(key)
        target = end["key"] if end else key
        if any((site.at[p]["key"] if p in site.at else p) not in (key, target) for p in pages):
            linked |= {key, target}
    for p in site.content:
        if not p.r["in_sitemap"] or p.r["depth"] == 0:
            continue
        if p.r["key"] in linked:
            desk.saw(p.url)
        elif doubt:
            desk.skip(p.url, doubt)
        else:
            desk.saw(p.url)
            desk.find(p.url, "The page is in the sitemap, but no other page links to it.",
                      [f"none of {len(site.pages)} pages read links to it"])


def slow_page(site: Site, desk: Desk) -> None:
    site.unread(desk)
    timed = [(p.url, p.r["ttfb_ms"]) for p in site.pages if p.r["outcome"] == "FETCHED" and p.r["ttfb_ms"] is not None]
    for p in site.pages:
        if p.r["outcome"] != "FETCHED":
            desk.skip(p.url, "the page was not sent again, so there is no time to judge")
    for url, _ in timed:
        desk.saw(url)
    slow = sorted(((ms, url) for url, ms in timed if ms > SLOW_MS), reverse=True)
    if len(timed) >= 5 and median(ms for _, ms in timed) > SLOW_MS:
        desk.find(site.summary["seed"], "The server was slow to answer for most pages during this crawl.",
                  [f"{len(slow)} of {len(timed)} pages took longer than 1.8 seconds to begin", f"slowest: {_seconds(slow[0][0])}"],
                  [url for _, url in slow])
        return
    for ms, url in slow:
        desk.find(url, f"The server took {_seconds(ms)} to begin its answer, while the site's middle page took "
                       f"{_seconds(median(m for _, m in timed))}.", [f"{_seconds(ms)}, measured once"])


def _seconds(ms: float) -> str:
    return f"{ms / 1000:.1f} seconds"


WHY = {"NO_CONSENT": "the second look needs the owner's consent", "NOT_CHOSEN": "the page was not chosen for a second look",
       "NOT_REACHED": "the crawl did not reach the second look"}
SEEN: dict[str, Callable[[Record], str]] = {
    "status": lambda s: f"answer {s.get('bot')} for our crawler, {s.get('human')} for a browser",
    "text_length": lambda s: f"{s.get('bot')} characters of text for our crawler, {s.get('human')} for a browser"}


def bot_content_differs(site: Site, desk: Desk) -> None:
    site.unread(desk)
    found = []
    for p in site.pages:
        look = p.r["second_look"] or {"state": "NOT_CHECKED", "why": "NOT_CHOSEN"}
        if look["state"] in ("SAME", "DIFFERENT"):
            desk.saw(p.url)
            if look["state"] == "DIFFERENT":
                names = tuple(sorted({s["signal"] for s in look["signals"]}))
                found.append((names, (p.url, [SEEN.get(s["signal"], lambda s: f"different: {s['signal']}")(s)
                                              for s in look["signals"]])))
        elif look["state"] == "FAILED":
            desk.skip(p.url, "the second look got no answer")
        else:
            desk.skip(p.url, WHY.get(look.get("why", ""), "the page was not looked at twice"))
    for hits in grouped(found).values():
        for many in ([hits] if len(hits) >= 5 else [[h] for h in hits]):  # the same difference on many pages is one cause
            url, proof = many[0]
            desk.find(url, "A browser is served another page than our crawler, which says who it is.", proof, [u for u, _ in many])
