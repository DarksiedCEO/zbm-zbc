"""Rules on what the sitemap and robots.txt tell search engines."""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urljoin, urlsplit

from crawl_rules.site import GONE, Desk, Site, by_template, grouped
from crawl_rules.types import Record

GOOGLE = "Googlebot"


def _listed(site: Site) -> Iterable[Record]:
    return (r for r in site.records if r["kind"] == "PAGE" and r["in_sitemap"])


def path_of(url: str) -> str:
    parts = urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def sitemap_noindex(site: Site, desk: Desk) -> None:
    site.unread(desk)
    listed = [p for p in site.pages if p.r["in_sitemap"]]
    for p in listed:
        desk.saw(p.url)
    for many in by_template([p for p in listed if p.noindex], len(listed)):
        where = "in a header of its answer" if "NOINDEX_HEADER" in many[0].x["index_blockers"] else "in the page"
        desk.find(many[0].url, "The sitemap offers the page to search engines, and the page asks them to leave it out.",
                  [f"noindex stands {where}", "listed in the sitemap"], [p.url for p in many])


def sitemap_bad_url(site: Site, desk: Desk) -> None:
    found = []
    for r in _listed(site):
        if r["state"] == "SKIPPED":
            continue
        if r["state"] == "DONE" and (r["status"] in GONE or r["redirect_to"]):
            desk.saw(r["url"])
            a, b = urlsplit(r["url"]), urlsplit(r["redirect_to"] or "")
            setting = bool(r["redirect_to"]) and path_of(r["url"]).rstrip("/") == path_of(r["redirect_to"]).rstrip("/")
            found.append(((a.scheme, a.netloc, b.scheme, b.netloc) if setting else r["url"], r))  # http or www: one setting
        elif r["state"] == "DONE" and r["status"] in (200, 304):
            desk.saw(r["url"])
        else:
            desk.skip(r["url"], "the address gave no clear answer")
    for hits in grouped(found).values():
        r = hits[0]
        says = f"redirects to {r['redirect_to']}" if r["redirect_to"] else f"answers {r['status']}"
        desk.find(r["url"], "The sitemap should list live pages only, and this address is none.", [f"{r['url']} {says}"],
                  [x["url"] for x in hits])


def sitemap_unreadable(site: Site, desk: Desk) -> None:
    for r in site.records:
        if r["kind"] != "SITEMAP" or r["status"] in GONE:
            continue
        told = r["sitemap"]
        if r["state"] != "DONE" or r["status"] != 200 or not told:
            desk.skip(r["url"], "the sitemap file gave no clear answer")
            continue
        desk.saw(r["url"])
        if not told["well_formed"]:
            desk.find(r["url"], "The sitemap file has a mistake in its form, so search engines may read it in part or not at all.",
                      [str(told["error"] or "not well-formed")])


def robots_sitemap_dead(site: Site, desk: Desk) -> None:
    if site.rules is None:
        desk.skip(site.summary["seed"], "robots.txt was not handed over or could not be read")
        return
    for name in dict.fromkeys(site.rules.sitemaps):
        url = urljoin(site.summary["seed"], name)
        end = site.end_of(url)
        if end is None or end["status"] not in (*GONE, 200):
            desk.skip(url, "the sitemap that robots.txt names gave no clear answer")
            continue
        desk.saw(url)
        if end["status"] in GONE:
            desk.find(url, "robots.txt sends search engines to a sitemap that is not there.",
                      [f"Sitemap: {name}", f"it answers {end['status']}"])


def forbidden(site: Site, record: Record) -> tuple[bool, str]:
    """Whether search engines may not read an address, and the rule. By Googlebot's rules when robots.txt is at hand and the
    address is on the site itself; else by what our own crawler was told."""
    own = urlsplit(record["url"]).netloc == urlsplit(site.summary["seed"]).netloc
    if site.rules is not None and own:
        told = site.rules.decide(GOOGLE, path_of(record["url"]))
        return not told["allowed"], str(told["rule"] or "")
    return record["state"] == "SKIPPED" and record["reason"] == "ROBOTS", ""


def why_forbidden(rule: str) -> str:
    return f"robots.txt: {rule}" if rule else "robots.txt forbids it to our crawler; check the rules for Googlebot as well"


def robots_blocks_listed(site: Site, desk: Desk) -> None:
    found = []
    for r in _listed(site):
        desk.saw(r["url"])
        stops, rule = forbidden(site, r)
        if stops:
            found.append((rule or r["url"], (r["url"], rule)))
    for hits in grouped(found).values():  # one rule that forbids many listed pages is one cause
        url, rule = hits[0]
        desk.find(url, "The sitemap offers the page to search engines, and robots.txt forbids them to read it.",
                  [why_forbidden(rule), "listed in the sitemap"], [u for u, _ in hits])
