"""Builders for the Marcus tests: small crawls in the ``arachne-links/1`` form and Common Crawl shaped records made by
hand. All names are ``.test`` / ``example`` inventions; nothing was downloaded."""

from __future__ import annotations

from datetime import date

from marcus import sources
from marcus.store import LinkStore

DAY = date(2026, 12, 20)
CLIENT, A, B, C = "desert-sky.test", "rival-a.test", "rival-b.test", "rival-c.test"
SHA = "ab" * 32


def link(href, anchor="Rival", rel=(), place="content"):
    return {"href": href, "anchor": anchor, "rel": list(rel), "place": place}


def page(url, *links, on="2026-12-19", status=200, **kw):
    return {"url": url, "final_url": url, "status": status, "fetched_at": f"{on}T08:00:00Z", "links_complete": True,
            "links": list(links), "snapshot_sha256": SHA, "title": "A page", **kw}


def crawl(*pages, on="2026-12-20", crawl_id=None, checks=()):
    return {"contract": "arachne-links/1", "crawl_id": crawl_id or f"crawl-{on}", "finished_at": f"{on}T09:00:00Z",
            "pages": list(pages), "target_checks": list(checks)}


def look(*pages, as_of=DAY, **kw):
    return sources.arachne(crawl(*pages, **kw), as_of)


def store(*batches, as_of=DAY):
    s = LinkStore(as_of)
    for b in batches:
        s.add(b)
    return s


def wat(url, *links, on="2026-11-15", status="200", title="A page", **head):
    return {"Container": {"Filename": "sample.warc.gz"}, "Envelope": {
        "WARC-Header-Metadata": {"WARC-Type": "response", "WARC-Target-URI": url, "WARC-Date": f"{on}T01:02:03Z",
                                 "WARC-Record-ID": "<urn:uuid:00000000-0000-0000-0000-000000000001>"},
        "Payload-Metadata": {"HTTP-Response-Metadata": {
            "Response-Message": {"Status": status}, "HTML-Metadata": {"Head": {"Title": title, **head},
                                                                       "Links": list(links)}}}}}
