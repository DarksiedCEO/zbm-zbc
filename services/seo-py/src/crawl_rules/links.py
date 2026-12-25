"""Rules on addresses: links, files, redirects, pages nobody links to, slow answers, a second look."""

from __future__ import annotations

import re
from collections.abc import Callable
from statistics import median
from urllib.parse import urlsplit

from crawl_rules.listed import forbidden, why_forbidden
from crawl_rules.site import FEW_WORDS, GONE, Desk, Site, by_template, grouped
from crawl_rules.types import Record

SLOW_MS = 1800
UNCLEAR = "the address gave no clear answer"
PICTURE = re.compile(r"\.(?:png|jpe?g|gif|webp|avif|svg|ico|bmp)$", re.I)  # a page works without it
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


def _all_files(site: Site, desk: Desk) -> None:
    for p in site.pages:
        if p.x.get("assets_total", 0) > len(p.x["assets"]):
            desk.skip(p.url, "the page names more files than were kept")


def broken_asset(site: Site, desk: Desk) -> None:
    site.unread(desk)
    _all_files(site, desk)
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
    _all_files(site, desk)
    used = grouped((u, p.url) for p in site.pages for u in p.x["assets"] if not PICTURE.search(urlsplit(u).path))
    for url, pages in used.items():
        r, parts = site.at.get(url), urlsplit(url)
        if r is None or r["state"] == "QUEUED":
            desk.skip(url, "the file was not asked in this crawl")
            continue
        desk.saw(url)
        own = any(urlsplit(p).netloc == parts.netloc for p in pages)
        stops, rule = forbidden(site, r)
        if stops and own and not any(w in parts.path.lower() for w in BACKSTAGE):
            desk.find(url, "robots.txt forbids crawlers a file that pages need to look and work as they should.",
                      [why_forbidden(rule), f"used on {pages[0]}"], pages)


def _kept(x: Record) -> int:
    """Every link of a page that the record accounts for: the total counts mail, phone and script links too."""
    return len(x["links"]) + len(x["tel"]) + x["mailto_count"] + x["links_other"] + x["links_unreadable"]


def orphan_page(site: Site, desk: Desk) -> None:
    site.unread(desk)
    if any(p.x["links_total"] > _kept(p.x) for p in site.pages):
        doubt = "a page has more links than were kept"
    elif any(p.cut for p in site.pages):
        doubt = "a page could not be read whole, and it may hold more links"
    elif any(p.scripts_unread for p in site.pages):
        doubt = "scripts were not run, and they may add links"
    else:
        doubt = site.gaps[0] if site.gaps else ""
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


ALIKE = 0.6  # share of words in common below which two main texts are more than one page with a changing line
WHY = {"NO_CONSENT": "the second look needs the owner's consent", "NOT_CHOSEN": "the page was not chosen for a second look",
       "NOT_REACHED": "the crawl did not reach the second look"}
SEEN: dict[str, Callable[[Record], str]] = {
    "status": lambda s: f"answer {s.get('bot')} for our crawler, {s.get('human')} for a browser",
    "text_length": lambda s: f"{s.get('bot')} characters of text for our crawler, {s.get('human')} for a browser"}


def bot_content_differs(site: Site, desk: Desk) -> None:
    site.unread(desk)
    desk.skip("", "pages made only for Google cannot be seen, because our crawler says who it is")  # so never NONE_FOUND
    found = []
    for p in site.pages:
        look = p.r["second_look"] or {"state": "NOT_CHECKED", "why": "NOT_CHOSEN"}
        if look["state"] in ("SAME", "DIFFERENT"):
            desk.saw(p.url)
            text = look.get("main_text")  # SAME says nothing about the words; and a date or a counter differs every time
            if look["state"] == "SAME" and text and text["differs"] and text["similarity"] < ALIKE \
                    and max(text["words_crawler"], text["words_browser"]) >= FEW_WORDS:
                ours, theirs = ((text[k] or ["(nothing)"])[0] for k in ("only_crawler", "only_browser"))
                found.append((("main text",), (p.url, [f"{text['similarity']:.0%} of the words are the same",
                                                       f"for our crawler: {ours}", f"for a browser: {theirs}"])))
            if look["state"] == "DIFFERENT":
                names = tuple(sorted({s["signal"] for s in look["signals"]}))
                found.append((names, (p.url, [SEEN.get(s["signal"], lambda s: f"different: {s['signal']}")(s)
                                              for s in look["signals"]])))
        elif look["state"] == "FAILED":
            desk.skip(p.url, "the second look was not read to its end" if look.get("why") == "NOT_READ_WHOLE" else "the second look got no answer")
        else:
            desk.skip(p.url, WHY.get(look.get("why", ""), "the page was not looked at twice"))
    for hits in grouped(found).values():
        for many in ([hits] if len(hits) >= 5 else [[h] for h in hits]):  # the same difference on many pages is one cause
            url, proof = many[0]
            desk.find(url, "A browser is served another page than our crawler, which says who it is.", proof, [u for u, _ in many])


# --- the server and its addresses -------------------------------------------------------------------------------------

HUGE_BYTES = 2_000_000
PACKED_MOST = 20  # no HTML shrinks to less than a twentieth
TRAPS = ("TRAP_REPEAT", "TRAP_CHAIN", "TRAP_SAME", "TRAP_PATTERN")


def server_error(site: Site, desk: Desk) -> None:
    hits, asked = [], 0
    for r in site.records:
        if r["kind"] != "PAGE" or r["state"] == "SKIPPED":
            continue
        if r["state"] == "QUEUED":
            desk.skip(r["url"], "the crawl did not reach the page")
        elif r["state"] == "FAILED" and (r["status"] or 0) < 500:
            desk.skip(r["url"], "the page did not answer")
        else:
            desk.saw(r["url"])
            asked += 1
            if r["status"] >= 500:
                hits.append(r)
    for many in by_template(hits, asked):
        r = many[0]
        linked = [p for x in many for p in site.linking.get(x["key"], ())]
        wrong = f"The server answers {r['status']} instead of the page." if len(many) == 1 else \
            f"The server failed on {len(many)} of {asked} pages during this crawl."
        desk.find(r["url"], wrong, [*(f"{x['url']} answers {x['status']}" for x in many[:3]),
                                    f"linked from {linked[0]}" if linked else ""],
                  linked if len(many) == 1 else [x["url"] for x in many])


def _path(site: Site, r: Record) -> tuple[list[Record], Record | None]:
    """The redirects from an address on, and the record after them: one of the steps again when they run in a circle, None
    when nobody asked for it."""
    steps: list[Record] = []
    here: Record | None = r
    while here is not None and here["redirect_to"] and all(here is not s for s in steps):
        steps.append(here)
        here = site.at.get(here["redirect_to"])
    return steps, here


def _same_place(a: str, b: str) -> bool:
    """Whether two addresses differ in http, www or a last slash only."""
    def bare(url: str) -> tuple[str, str, str]:
        parts = urlsplit(url)
        return parts.netloc.lower().removeprefix("www."), parts.path.rstrip("/"), parts.query
    return bare(a) == bare(b)


def redirect_chain(site: Site, desk: Desk) -> None:
    targets = {site.at[r["redirect_to"]]["key"] for r in site.records if r["redirect_to"] in site.at}
    found = []
    for r in site.records:
        if r["kind"] != "PAGE" or r["state"] != "DONE" or not r["redirect_to"]:
            continue
        steps, end = _path(site, r)
        if end is not None and end["redirect_to"]:
            continue  # a circle: redirect_loop speaks of it
        if end is None or end["state"] != "DONE":
            desk.skip(r["url"], "the end of the redirects is not known")
            continue
        desk.saw(r["url"])
        if not site.linking.get(r["key"]) and r["depth"] != 0:
            continue  # no visitor starts here: the rules on the sitemap, canonicals and versions speak of the address
        if len(steps) >= 2 and r["key"] not in targets and end["status"] == 200:
            urls = [*(s["url"] for s in steps), end["url"]]
            found.append((("a setting", len(steps)) if _same_place(urls[0], urls[-1]) else r["url"], (r, urls)))
    for hits in grouped(found).values():
        r, urls = hits[0]
        desk.find(r["url"], f"{len(urls) - 1} redirects follow one another before a page shows. Each one costs time.",
                  [" -> ".join(urls)], [x["url"] for x, _ in hits] if len(hits) > 1 else site.linking.get(r["key"], []))


def crawl_trap(site: Site, desk: Desk) -> None:
    if site.pages:
        desk.saw(site.summary["seed"])
    skipped = [r for r in site.records if r["kind"] == "PAGE" and r["state"] == "SKIPPED" and r["reason"] in TRAPS]
    for folder, left in grouped((_folder(r["url"]), r) for r in skipped).items():
        read = [r for r in site.records if r["kind"] == "PAGE" and r["state"] == "DONE" and _folder(r["url"]) == folder]
        first = min([*read, *left], key=lambda r: (r["depth"] if r["depth"] is not None else 99, len(r["url"]), r["url"]))
        desk.find(first["url"], "Links here lead to ever new addresses with nothing new on them. Search engines lose their time "
                                "in it instead of reading your pages.",
                  [f"{len(read)} addresses read, {len(left)} more left out", *(r["url"] for r in left[:3])],
                  site.linking.get(first["key"], []))


def _folder(url: str) -> str:
    """Everything up to the first folder, or the page itself: endless addresses grow behind it."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/{parts.path.lstrip('/').partition('/')[0]}"


def huge_page(site: Site, desk: Desk) -> None:
    hits: list[tuple[str, str]] = []
    for r in site.records:
        if r["kind"] != "PAGE" or r["state"] == "SKIPPED":
            continue
        if r["state"] == "FAILED" and r["reason"] == "TOO_LARGE":
            desk.saw(r["url"])
            hits.append((r["url"], "more than our crawler reads of one page"))
        elif r["state"] == "DONE" and r["extract"]:
            whole = r.get("body_bytes")  # unpacked; older records have the size on the wire alone
            packed = whole is None and r["headers"].get("content-encoding", "identity") != "identity"
            size = r["wire_bytes"] or 0 if whole is None else whole
            if packed and size <= HUGE_BYTES < size * PACKED_MOST:
                desk.skip(r["url"], "the page came packed, and its full size was not kept")
                continue
            desk.saw(r["url"])
            if size > HUGE_BYTES:
                hits.append((r["url"], f"{size / 1e6:.1f} million bytes{' even when packed' if packed else ''}"))
        elif r["state"] != "DONE":
            desk.skip(r["url"], "the page did not answer" if r["state"] == "FAILED" else "the crawl did not reach the page")
    for many in by_template(hits, len(site.pages)):
        desk.find(many[0][0], "The HTML alone is larger than 2 million bytes. Search engines may stop reading before its end.",
                  [many[0][1]], [u for u, _ in many])
