"""What stays with today's audit when a whole crawl is judged: the faults ``crawl_rules`` leaves to it, read from the
crawl's records instead of ten named pages. Pure; the same form of answer as ``crawl_rules.judge``.

Two differences from the page audit, both against false alarms: an address that answered with an error or a redirect has
no title or description to complain about, and a page that is kept out of search needs no description. Nothing is
shortened here: every finding and every address is given, and the document decides what it shows."""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit

from agents import bots
from crawl_rules.site import FEW_WORDS, GONE, Desk, Page, Site, quote
from crawl_rules.types import Client, Finding, Looked, NotJudged, Record, Records, Result
from primitives import robots as robots_mod

VERSION = "seo-crawl-today/1"
HUGE_BYTES = 2_000_000
PACKED_UNSURE = 100_000                     # a compressed page this big on the wire may be over HUGE_BYTES unpacked
RULES: dict[str, tuple[str, str]] = {
    "server_error": ("Page that answers with a server error", "Ask the host or developer to repair it."),
    "robots_unreachable": ("robots.txt answers with an error", "Repair it: search engines may stop reading the site."),
    "robots_blocks_search": ("robots.txt shuts a search engine out of the home page",
                             "Allow the home page in robots.txt."),
    "robots_blocks_listed": ("Page in the sitemap that robots.txt forbids to Google",
                             "Allow it in robots.txt, or take it out of the sitemap."),
    "robots_sitemap_dead": ("Sitemap named in robots.txt that is gone", "Name the sitemap that exists."),
    "sitemap_unreadable": ("Sitemap that cannot be read", "Make the site write the sitemap anew."),
    "sitemap_bad_url": ("Address in the sitemap that is gone or redirects", "List only addresses of live pages."),
    "sitemap_noindex": ("Page in the sitemap that says noindex", "Take out the noindex, or the entry in the sitemap."),
    "redirect_chain": ("Address that redirects more than once", "Send it to the last address in one step."),
    "title_missing": ("Page without a title", "Give it a title that says what it offers."),
    "h1_missing": ("Page without a main heading", "Give it one main heading (h1) with words in it."),
    "description_missing": ("Page without a description", "Write one or two sentences that say what the page offers."),
    "huge_page": ("Page file that is very large", "Take embedded data out of the page file."),
    "schema_unparsable": ("Structured data that is not valid JSON", "Correct it or take it out."),
    "schema_no_name": ("Product in the markup without a name", "Add the product's name to the markup."),
}


class _Desk(Desk):
    """The rules package's desk with this module's words and without its limits."""

    def find(self, url: str, wrong: str, proof: Iterable[object], pages: Iterable[str] = ()) -> None:
        self.findings.append(Finding(self.rule, url, wrong, tuple(quote(p) for p in proof if p), RULES[self.rule][1],
                                     tuple(p for p in dict.fromkeys(pages) if p != url)))

    def close(self, *, complete: bool) -> tuple[list[Finding], list[NotJudged], Looked]:
        shown, rows, row = super().close(complete=complete)
        return self.findings, rows, Looked(row.rule, row.state, row.judged, row.not_judged, row.found, 0)


class _Robots:
    """The last robots.txt read of each origin of this site: its rules, or why there are none to go by. Sites that are
    only linked to have one too, and it is none of our business."""

    def __init__(self, records: Records, site: Site):
        own = {urlsplit(r["url"]).netloc for r in _pages(site)}
        self.last: dict[str, Record] = {r["origin"]: r for r in records if r["host"] in own}
        self.rules = {o: robots_mod.parse(r["text"] or "") for o, r in self.last.items()
                      if r["state"] == "ABSENT" or r["state"] == "READ" and not r["text_truncated"]}

    def forbids(self, token: str, url: str) -> bool | None:
        """None: not known."""
        parts = urlsplit(url)
        rules = self.rules.get(f"{parts.scheme}://{parts.netloc}")
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        return None if rules is None else not rules.allowed(token, path)


def _pages(site: Site) -> list[Record]:
    return [r for r in site.records if r["kind"] == "PAGE"]


def _answered(site: Site, desk: Desk) -> list[Record]:
    """Page addresses that gave any answer; the others are not judged."""
    for r in _pages(site):
        if r["state"] == "FAILED" and r["reason"] != "TOO_LARGE":
            desk.skip(r["url"], "the page did not answer")
        elif r["state"] == "QUEUED":
            desk.skip(r["url"], "the crawl did not reach the page")
    return [r for r in _pages(site) if r["state"] == "DONE" and r["status"] is not None]


def server_error(site: Site, desk: Desk) -> None:
    for r in _answered(site, desk):
        desk.saw(r["url"])
        if r["status"] >= 500:
            desk.find(r["url"], f"The server answers with error {r['status']}.", [], site.linking.get(r["key"], ()))


def redirect_chain(site: Site, desk: Desk) -> None:
    for r in _answered(site, desk):
        desk.saw(r["url"])
        if len(r["redirect_chain"]) > 1 and not r["redirect_loop"] and r["found_by"] != "redirect":
            desk.find(r["url"], f"It takes {len(r['redirect_chain'])} redirects to reach the page.",
                      r["redirect_chain"], site.linking.get(r["key"], ()))


def robots_unreachable(site: Site, desk: Desk, robots: _Robots) -> None:
    for r in robots.last.values():
        if r["state"] == "REFUSED" and r["status"] != 429:
            desk.saw(r["url"])
            desk.find(r["url"], f"robots.txt answers with error {r['status']}.", [])
        elif r["state"] in ("READ", "ABSENT"):
            desk.saw(r["url"])
        else:
            desk.skip(r["url"], "robots.txt gave us no answer")
    if not robots.last:
        desk.skip("robots.txt", "the crawl holds no record of robots.txt")


def robots_blocks_search(site: Site, desk: Desk, robots: _Robots) -> None:
    home = site.summary["seed"]
    for token in bots.SEARCH_TOKENS:
        match robots.forbids(token, home):
            case None:
                desk.skip(home, "the rules of robots.txt were not read in full")
            case forbidden:
                desk.saw(home)
                if forbidden:
                    desk.find(home, f"robots.txt forbids the home page to {token}.", [token])


def robots_blocks_listed(site: Site, desk: Desk, robots: _Robots) -> None:
    for r in _pages(site):
        if not r["in_sitemap"]:
            continue
        match robots.forbids("Googlebot", r["url"]):
            case None:
                desk.skip(r["url"], "the rules of robots.txt were not read in full")
            case forbidden:
                desk.saw(r["url"])
                if forbidden:
                    desk.find(r["url"], "The sitemap lists the page, and robots.txt forbids it to Google.", [])


def _sitemaps(site: Site, desk: Desk) -> list[Record]:
    files = [r for r in site.records if r["kind"] == "SITEMAP"]
    for r in files:
        if r["state"] != "DONE" or r["status"] not in (200, 304, *GONE):
            desk.skip(r["url"], "the sitemap gave us no usable answer")
    return [r for r in files if r["state"] == "DONE"]


def robots_sitemap_dead(site: Site, desk: Desk, robots: _Robots) -> None:
    named = {u for rules in robots.rules.values() for u in rules.sitemaps}
    for origin in robots.last.keys() - robots.rules.keys():
        desk.skip(f"{origin}/robots.txt", "the rules of robots.txt were not read in full")
    for r in _sitemaps(site, desk):
        if r["url"] in named:
            desk.saw(r["url"])
            if r["status"] in GONE:
                desk.find(r["url"], f"robots.txt names this sitemap, and it answers {r['status']}.", [])


def sitemap_unreadable(site: Site, desk: Desk) -> None:
    for r in _sitemaps(site, desk):
        if r["status"] not in (200, 304) or r["sitemap"] is None:
            continue
        desk.saw(r["url"])
        if not r["sitemap"]["well_formed"]:
            desk.find(r["url"], "The file is not well-formed, so nothing after the fault is read.",
                      [r["sitemap"]["error"]])


def sitemap_bad_url(site: Site, desk: Desk) -> None:
    for r in _answered(site, desk):
        if not r["in_sitemap"] or r["status"] >= 500:              # an error of the server is its own rule
            continue
        if r["status"] in GONE or r["redirect_to"]:
            desk.saw(r["url"])
            desk.find(r["url"], f"The sitemap lists it, and it answers {r['status']}.", [r["redirect_to"]])
        elif r["status"] in (200, 304):
            desk.saw(r["url"])
        else:
            desk.skip(r["url"], "the site refused our crawler")


def _read(site: Site, desk: Desk) -> list[Page]:
    site.unread(desk)
    for r in _pages(site):
        if r["state"] == "DONE" and (r["status"] in (401, 403, 429)):
            desk.skip(r["url"], "the site refused our crawler")
    pages = [p for p in site.pages if p.url not in site.notices]
    for p in pages:
        desk.saw(p.url)
    return pages


def sitemap_noindex(site: Site, desk: Desk) -> None:
    for p in _read(site, desk):
        if p.r["in_sitemap"] and p.noindex:
            desk.find(p.url, "The sitemap asks search engines to come, and the page sends them away.",
                      [b.replace("_", " ").lower() for b in p.x["index_blockers"]])


def _lacks(site: Site, desk: Desk, has, wrong: str, *, indexed: bool = False) -> None:
    for p in _read(site, desk):
        if has(p.x) or indexed and p.noindex:
            continue
        if p.scripts_unread and sum(len(t.split()) for t in p.main) < FEW_WORDS:
            desk.judged.discard(p.url)
            desk.skip(p.url, "a script fills the page, and scripts were not run")
        else:
            desk.find(p.url, wrong, [])


def title_missing(site: Site, desk: Desk) -> None:
    _lacks(site, desk, lambda x: any(t.strip() for t in x["titles"]), "The page has no title.")


def h1_missing(site: Site, desk: Desk) -> None:
    def has(x: Record) -> bool:
        return any(h["level"] == 1 and (h["text"] or h["alt"] or "").strip() for h in x["headings"])
    _lacks(site, desk, has, "The page has no main heading that a machine can read.")


def description_missing(site: Site, desk: Desk) -> None:
    _lacks(site, desk, lambda x: any(d.strip() for d in x["descriptions"]), "The page has no description.",
           indexed=True)


def huge_page(site: Site, desk: Desk) -> None:
    for r in _pages(site):
        if r["state"] == "FAILED" and r["reason"] == "TOO_LARGE":
            desk.saw(r["url"])
            desk.find(r["url"], "The page file is larger than our crawler reads.", [])
    for r in _answered(site, desk):
        size = r["wire_bytes"] or 0
        if size > HUGE_BYTES:
            desk.saw(r["url"])
            desk.find(r["url"], f"The page file has {round(size):,} bytes.", [])
        elif size > PACKED_UNSURE and r["headers"].get("content-encoding"):
            desk.skip(r["url"], "only the packed size of the page is known")
        else:
            desk.saw(r["url"])


def schema_unparsable(site: Site, desk: Desk) -> None:
    for p in _read(site, desk):
        if bad := sum(not b["valid_json"] for b in p.x["jsonld"]):
            desk.find(p.url, f"{bad} of {len(p.x['jsonld'])} blocks of structured data cannot be read.", [])


def schema_no_name(site: Site, desk: Desk) -> None:
    for p in _read(site, desk):
        if any(i["code"] == "REQUIRED_MISSING" and i.get("type") == "Product" and i.get("property") == "name"
               for b in p.x["jsonld"] for n in b["nodes"] for i in n["issues"]):
            desk.find(p.url, "The markup describes a product and does not say what it is called.", [])


# known from one file, however far the crawl came
ONE_ANSWER = ("robots_unreachable", "robots_blocks_search")
ROBOTS_RULES = ("robots_unreachable", "robots_blocks_search", "robots_blocks_listed", "robots_sitemap_dead")


def judge(pages: Records, links: Records, robots: Records, summary: Record) -> Result:
    site = Site(list(pages), list(links), summary, Client())
    rules = _Robots(robots, site)
    findings: list[Finding] = []
    not_judged: list[NotJudged] = []
    looked: list[Looked] = []
    for name in RULES:
        desk = _Desk(name)
        globals()[name](site, desk, *([rules] if name in ROBOTS_RULES else []))
        found, rows, row = desk.close(complete=summary["complete"] or name in ONE_ANSWER)
        findings += found
        not_judged += rows
        looked.append(row)
    return Result(VERSION, tuple(findings), tuple(not_judged), tuple(looked))
