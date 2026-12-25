"""A small finished crawl in Arachne's contract form, and its upload. Everything synthetic."""

from __future__ import annotations

import base64
import gzip
import io
import json

import crawl_judge
import crawl_records
from checks_support import opened  # noqa: F401  (tests take both from here)
from helpers import Harness, rid

CRAWL = "c" + "0" * 24
SITE = "https://acme.test"


def here(monkeypatch) -> None:
    """Judge in this process, so that a test can change a limit or break a part of it."""
    monkeypatch.setattr(crawl_judge, "apart", lambda files, job, _started: crawl_judge.judge(files, job))


def page(path: str = "/", links: tuple = (), **over) -> dict:
    url = path if "://" in path else SITE + path
    words = " ".join(f"{path.strip('/') or 'home'}{n}" for n in range(80))
    clean = crawl_records.page("/", 1, body=[words], x={
        "titles": [f"Title of {path}"], "descriptions": [f"About {path}"], "text": "Synthetic text",
        "links": [{"url": SITE + x} for x in links], "links_total": len(links), "mailto_count": 0, "links_other": 0})
    extract = clean["extract"]
    if over.get("extract"):
        over["extract"] = extract | over["extract"]
    return {"v": "arachne.v2", "crawl_id": CRAWL, "url": url, "key": url, "kind": "PAGE", "found_by": "link",
            "state": "DONE", "reason": None, "status": 200, "outcome": "FETCHED", "fetched_at": "2026-10-08T10:00:00Z",
            "checked_at": "2026-10-08T10:00:00Z", "ttfb_ms": 20, "ms": 30, "wire_bytes": 900, "headers": {},
            "redirect_to": None, "redirect_chain": [], "redirect_loop": False, "depth": 1, "found_on": None,
            "in_sitemap": True, "lastmod": None, "raw_sha256": "0" * 64, "rendered_sha256": None,
            "render": "NOT_NEEDED", "soft_404": False, "duplicate_of": None, "extract": extract,
            "rendered_extract": None, "second_look": {"state": "NOT_CHECKED", "signals": [], "status": None,
                                                      "why": "NO_CONSENT"}, "sitemap": None, "anchored": True} | over


def links_of(pages: list) -> list:
    status = {p["url"]: p["status"] for p in pages}
    return [{"v": "arachne.v2", "crawl_id": CRAWL, "from": p["url"], "to": x["url"], "to_key": x["url"], "text": "x",
             "alt": None, "rel": None, "nofollow": False, "kind": "a", "place": "content", "internal": True,
             "to_status": status.get(x["url"], 200), "to_state": "DONE"}
            for p in pages if p["kind"] == "PAGE" and (p["rendered_extract"] or p["extract"])
            for x in (p["rendered_extract"] or p["extract"]).get("links", ())]


def robots(text: str | None = "User-agent: *\nDisallow: /admin/\n", **over) -> dict:
    return {"v": "arachne.v2", "crawl_id": CRAWL, "origin": SITE, "host": "acme.test", "url": SITE + "/robots.txt",
            "final_url": SITE + "/robots.txt", "status": 200, "state": "READ", "fetched_at": "2026-10-08T09:00:00Z",
            "text": text, "text_length": text and len(text), "text_sha256": None, "text_truncated": False} | over


def summary(pages: list, **over) -> dict:
    counts: dict = {}
    for p in pages:
        counts[p["state"]] = counts.get(p["state"], 0) + 1
    return {"v": "arachne.v2", "crawl_id": CRAWL, "seed": SITE + "/", "state": "COMPLETE", "stopped_by": None,
            "complete": True, "finished_at": "2026-10-08T11:00:00Z", "counts": counts,
            "pages": sum(p["kind"] == "PAGE" and p["state"] == "DONE" for p in pages), "skipped": {}, "failed": {},
            "closed_patterns": [], "urls_dropped": 0, "tenant": "acme", "last_root": "a" * 64, "rows": len(pages),
            "requests": len(pages) + 1, "soft_404_site": False,
            "records": {"pages": len(pages), "links": len(links_of(pages)), "changes": 0, "robots": 1}} | over


def packed(records: list) -> bytes:
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb") as f:
        f.writelines(json.dumps(r).encode() + b"\n" for r in records)
    return out.getvalue()


def open_crawl(h: Harness, told: dict, tid: str = "acme", andre: bool = True, caller: str = "dashboard"):
    return h.post(f"/tenants/{tid}/crawls", {"request_id": rid(), "summary": told}, andre=andre, caller=caller)


def piece(h: Harness, uid: str, seq: int, stream: str, data: bytes, tid: str = "acme", request_id: str | None = None):
    return h.post(f"/tenants/{tid}/crawls/{uid}/pieces", {
        "request_id": request_id or rid(), "seq": seq, "stream": stream, "data_b64": base64.b64encode(data).decode()})


def finish(h: Harness, uid: str, tid: str = "acme", step: str = "finish", request_id: str | None = None):
    return h.post(f"/tenants/{tid}/crawls/{uid}/{step}", {"request_id": request_id or rid()})


def sent(h: Harness, pages: list, links: list | None = None, told: dict | None = None) -> str:
    """Opened, and every piece sent: only finish is missing."""
    uid = h.ok(open_crawl(h, told or summary(pages)), 201)["upload_id"]
    streams = (("pages", pages), ("links", links_of(pages) if links is None else links), ("robots", [robots()]))
    parts = [(name, data[i:i + 80_000]) for name, records in streams for data in [packed(records)]
             for i in range(0, len(data), 80_000)]
    for seq, (name, part) in enumerate(parts, 1):
        h.ok(piece(h, uid, seq, name, part))
    return uid


def upload(h: Harness, pages: list, links: list | None = None, told: dict | None = None):
    return finish(h, sent(h, pages, links, told))
