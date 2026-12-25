"""
The link sources, each turned into a ``store.Batch``. Nothing is fetched here: the caller hands over records already on
disk. A record that cannot be read is counted under its reason in ``Batch.refused`` and never guessed at; an input whose
overall shape is wrong raises ValueError.

ARACHNE, input contract ``arachne-links/1``, confirmed by its engineer on Dec 24, 2026 (one JSON object per crawl):
  contract      "arachne-links/1"
  crawl_id      printable ASCII, at most 100 characters
  finished_at   time with an offset
  complete      false when the crawl stopped at a limit: a page that is absent then says nothing
  pages         list of {url, final_url, status, fetched_at, links_complete, links: [...]} and optionally
                snapshot_sha256, snapshot_ref, title, page_date, robots_meta (list of words), text, listings
                - url / final_url: absolute addresses, asked for and read after redirects
                - links_complete: true only when every link of the page is in the list
                - links: {href (absolute, already resolved), anchor, rel (list of words), place (store.PLACES)}
                - page_date: what the page says about itself, never the crawl's own date
                - listings: {name, street, city, state, zip, phone, website, status} blocks as read; status null means
                  that nobody read one, and an empty list does not mean that the page lists nobody
  target_checks list of {url, state, checked_at}; state: ok | not_found (404, 410) | no_such_host (the name does not
                resolve) | unclear (everything else: 403, 429, 5xx, timeouts, a redirect to a home page, robots)

COMMON CRAWL, its published record shapes:
  WAT  one JSON metadata record per captured page (Envelope / WARC-Header-Metadata / Payload-Metadata /
       HTTP-Response-Metadata / HTML-Metadata / Links with path, url, text)
  web graph, domain level: vertices "id <tab> reversed.domain [<tab> hosts]", edges "from-id <tab> to-id"

SEARCH CONSOLE, the owner's own CSV exports of the Links report: "Latest links" / "More sample links" (Linking page,
Last crawled) and "Top linking sites" (Site, Linking pages, Target pages). They name no target page and no anchor.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from collections.abc import Iterable
from datetime import date
from urllib.parse import urljoin

from marcus import text
from marcus.store import PLACES, Batch, Edge, PageText, Proof, Sighting, TargetCheck

ARACHNE_CONTRACT = "arachne-links/1"
ARACHNE, COMMON_CRAWL, WEB_GRAPH, SEARCH_CONSOLE = ("Arachne crawl", "Common Crawl pages", "Common Crawl web graph",
                                                    "Google Search Console export")
MAX_PAGES = 200_000
MAX_LINKS_A_PAGE = 20_000
MAX_LISTINGS_A_PAGE = 200
MAX_BODY = 200_000
MAX_GRAPH_LINES = 20_000_000
GSC_ROW_LIMIT = 100_000                # an export at or over this many rows may be cut short
_NAME = re.compile(r"[\x21-\x7e]{1,100}")
_SHA = re.compile(r"[0-9a-f]{64}")
_LISTING_FIELDS = ("name", "street", "city", "state", "zip", "phone", "website", "status")
_CHECK_STATES = ("ok", "not_found", "no_such_host", "unclear")


def _dataset(value: object) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ValueError("a crawl, release or export needs a plain name of at most 100 characters")
    return value


def _rows(value: object, what: str, most: int) -> list:
    if not isinstance(value, list) or len(value) > most:
        raise ValueError(f"{what} must be a list of at most {most} entries")
    return value


def _rel(value: object) -> frozenset[str] | None:
    """rel as a list of words or one attribute value; None when the source does not give it."""
    if isinstance(value, str):
        value = value.split()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    return frozenset(w for v in value for w in re.split(r"[\s,]+", v.lower()) if w)


def _maybe_text(value: object) -> text.Clean | None:
    return text.clean(value) if isinstance(value, str) else None


def arachne(crawl: object, as_of: date) -> Batch:
    if not isinstance(crawl, dict) or crawl.get("contract") != ARACHNE_CONTRACT:
        raise ValueError(f"not a crawl in the form {ARACHNE_CONTRACT}")
    dataset, finished = _dataset(crawl.get("crawl_id")), text.day_seen(crawl.get("finished_at"), as_of)
    if finished is None:
        raise ValueError("the crawl's end is missing, unreadable or after the day it is judged on")
    refused: Counter[str] = Counter()
    seen: list[Sighting] = []
    texts: list[PageText] = []
    read: dict[str, date] = {}
    domains: set[str] = set()
    for row in _rows(crawl.get("pages"), "pages", MAX_PAGES):
        row = row if isinstance(row, dict) else {}
        asked, page = text.address(row.get("url")), text.address(row.get("final_url"))
        fetched, links, status = text.day_seen(row.get("fetched_at"), finished), row.get("links"), row.get("status")
        if asked is None or page is None or fetched is None or type(status) is not int or not isinstance(links, list):
            refused["page record that cannot be read"] += 1
            continue
        if status in (404, 410):
            read[asked.key] = fetched                       # the page is gone, and its links with it
            continue
        if status != 200:
            refused["page that did not answer"] += 1
            continue
        sha = row.get("snapshot_sha256")
        proof = Proof(ARACHNE, dataset, fetched, sha if isinstance(sha, str) and _SHA.fullmatch(sha) else None,
                      text.clean(row.get("snapshot_ref")).text or None)
        title, claim = _maybe_text(row.get("title")), text.day(row.get("page_date"))
        page_rel = (_rel(row.get("robots_meta")) or frozenset()) & {"nofollow", "none"}
        targets: set[str] = set()
        for link in links[:MAX_LINKS_A_PAGE]:
            link = link if isinstance(link, dict) else {}
            target = text.address(link.get("href"))
            if target is None:
                refused["link address that is no public web page"] += 1
                continue
            rel, place = _rel(link.get("rel")), link.get("place")
            targets.add(target.domain)
            seen.append(Sighting(page, target, proof, _maybe_text(link.get("anchor")),
                                 (rel or frozenset()) | {"nofollow"} if page_rel else rel,
                                 place if isinstance(place, str) and place in PLACES else "unknown", title, claim))
        if len(links) > MAX_LINKS_A_PAGE:
            refused["links over the limit of one page"] += len(links) - MAX_LINKS_A_PAGE
        elif row.get("links_complete") is True:
            read[page.key] = read[asked.key] = fetched
        domains.add(page.domain)
        listings = row.get("listings")
        listings = listings[:MAX_LISTINGS_A_PAGE] if isinstance(listings, list) else []
        if title is not None or isinstance(row.get("text"), str) or listings:
            texts.append(PageText(page, title or text.Clean(""), text.clean(row.get("text") or "", MAX_BODY), proof,
                                  frozenset(targets), tuple({k: _listing_value(x.get(k)) for k in _LISTING_FIELDS}
                                                            for x in listings if isinstance(x, dict))))
    checks = []
    for row in _rows(crawl.get("target_checks", []), "target_checks", MAX_PAGES):
        row = row if isinstance(row, dict) else {}
        target, on = text.address(row.get("url")), text.day_seen(row.get("checked_at"), finished)
        if target is None or on is None or row.get("state") not in _CHECK_STATES:
            refused["target check that cannot be read"] += 1
            continue
        checks.append(TargetCheck(target, row["state"], Proof(ARACHNE, dataset, on)))
    return Batch(ARACHNE, dataset, finished, tuple(seen), pages_read=read, domains_read=frozenset(domains),
                 cut_short=crawl.get("complete") is False, checks=tuple(checks), texts=tuple(texts),
                 refused=dict(refused))


def _listing_value(value: object) -> object:
    return text.clean(value).text if isinstance(value, str) else value if type(value) is int else None


def common_crawl_pages(records: Iterable[object], dataset: str, as_of: date,
                       wanted: Iterable[str] | None = None) -> Batch:
    """WAT metadata records. ``wanted`` keeps only links to these domains (and what each page is, for its proof)."""
    dataset, keep = _dataset(dataset), None if wanted is None else frozenset(wanted)
    refused: Counter[str] = Counter()
    seen: list[Sighting] = []
    read: dict[str, date] = {}
    domains: set[str] = set()
    for n, record in enumerate(records):
        if n >= MAX_PAGES:
            raise ValueError("too many page records for one look")
        env = _dig(record, "Envelope")
        head = _dig(env, "WARC-Header-Metadata")
        http = _dig(env, "Payload-Metadata", "HTTP-Response-Metadata")
        html = _dig(http, "HTML-Metadata")
        page, on = text.address(head.get("WARC-Target-URI")), text.day_seen(head.get("WARC-Date"), as_of)
        links = html.get("Links", [])
        if page is None or on is None or not isinstance(links, list) or not html:
            refused["page record that cannot be read"] += 1
            continue
        if str(_dig(http, "Response-Message").get("Status")) != "200":
            refused["page that did not answer"] += 1
            continue
        top = _dig(html, "Head")
        title = _maybe_text(top.get("Title"))
        base = top.get("Base") if isinstance(top.get("Base"), str) else ""
        metas = top.get("Metas") if isinstance(top.get("Metas"), list) else []
        nofollow = any(isinstance(m, dict) and str(m.get("name")).lower() == "robots" and
                       (_rel(m.get("content")) or frozenset()) & {"nofollow", "none"} for m in metas)
        proof = Proof(COMMON_CRAWL, dataset, on, None, text.clean(head.get("WARC-Record-ID")).text or None)
        for link in links[:MAX_LINKS_A_PAGE]:
            link = link if isinstance(link, dict) else {}
            if link.get("path") != "A@/href":
                continue                                    # an image, a script, a style sheet: no link for a reader
            target = text.address(_joined(page.url, base, link.get("url")))
            if target is None:
                refused["link address that is no public web page"] += 1
            elif keep is None or target.domain in keep:
                seen.append(Sighting(page, target, proof, _maybe_text(link.get("text")),
                                     frozenset({"nofollow"}) if nofollow else _rel(link.get("rel")), "unknown", title))
        if len(links) <= MAX_LINKS_A_PAGE:
            read[page.key] = on
        domains.add(page.domain)
    if not read and not seen:
        raise ValueError("no readable page record in this look")
    last = max([*read.values(), *(s.proof.seen_on for s in seen)])
    return Batch(COMMON_CRAWL, dataset, last, tuple(seen), pages_read=read, domains_read=frozenset(domains),
                 refused=dict(refused))


def _dig(value: object, *keys: str) -> dict:
    for k in keys:
        value = value.get(k) if isinstance(value, dict) else None
    return value if isinstance(value, dict) else {}


def _joined(page: str, base: str, href: object) -> str | None:
    if not isinstance(href, str):
        return None
    try:
        return urljoin(urljoin(page, base), href.strip(" \t\r\n"))
    except ValueError:
        return None


def common_crawl_graph(vertices: Iterable[str], edges: Iterable[str], dataset: str, released: date,
                       wanted: Iterable[str]) -> Batch:
    """The domain-level web graph: which domains link to the ``wanted`` ones. The release day is all it can date."""
    dataset, keep = _dataset(dataset), frozenset(wanted)
    names: dict[str, str] = {}
    refused: Counter[str] = Counter()
    for n, line in enumerate(vertices):
        if n >= MAX_GRAPH_LINES:
            raise ValueError("the graph is too large for one look")
        parts = line.rstrip("\r\n").split("\t")
        host = ".".join(reversed(parts[1].split("."))) if len(parts) in (2, 3) and parts[0].isdecimal() else ""
        domain = text.domain_of(host)
        if domain is None or parts[0] in names:
            refused["graph line that cannot be read"] += 1
            continue
        names[parts[0]] = domain
    proof, pairs = Proof(WEB_GRAPH, dataset, released), set()
    for n, line in enumerate(edges):
        if n >= MAX_GRAPH_LINES:
            raise ValueError("the graph is too large for one look")
        parts = line.rstrip("\r\n").split("\t")
        if len(parts) != 2 or parts[0] not in names or parts[1] not in names:
            refused["graph line that cannot be read"] += 1
        elif names[parts[1]] in keep and names[parts[0]] != names[parts[1]]:
            pairs.add((names[parts[0]], names[parts[1]]))
    return Batch(WEB_GRAPH, dataset, released, edges=tuple(Edge(a, b, proof) for a, b in sorted(pairs)),
                 domains_read=frozenset(names.values()), refused=dict(refused))


def search_console(csv_text: str, client_domain: str, dataset: str, exported_on: date) -> Batch:
    dataset, client = _dataset(dataset), text.domain_of(client_domain)
    if client is None or not isinstance(csv_text, str):
        raise ValueError("a Search Console export needs the client's domain and the file's text")
    try:
        rows = list(csv.reader(io.StringIO(csv_text.removeprefix("\ufeff")), strict=True))
    except csv.Error as exc:
        raise ValueError("the export is not a readable CSV file") from exc
    head = tuple(c.strip().lower() for c in rows[0]) if rows else ()
    if head not in (("linking page", "last crawled"), ("linking page",), ("site", "linking pages", "target pages")):
        raise ValueError("not a links export of Search Console in a known form")
    refused: Counter[str] = Counter()
    found: dict[tuple[str, str], Edge] = {}
    for row in rows[1:]:
        if not row:
            continue
        page = text.address(row[0].strip()) if head[0] == "linking page" else None
        domain = page.domain if page else text.domain_of(row[0].strip()) if head[0] == "site" else None
        on = text.day_seen(row[1].strip(), exported_on) if len(head) == 2 and len(row) == 2 else exported_on
        if domain is None or on is None or len(row) != len(head):
            refused["export row that cannot be read"] += 1
        elif domain != client:
            found[(domain, page.key if page else "")] = Edge(domain, client, Proof(SEARCH_CONSOLE, dataset, on), page)
    return Batch(SEARCH_CONSOLE, dataset, exported_on, edges=tuple(found[k] for k in sorted(found)),
                 profile_of=client, cut_short=len(rows) - 1 >= GSC_ROW_LIMIT, refused=dict(refused))
