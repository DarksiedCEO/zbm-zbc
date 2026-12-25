"""What changed between two crawls of a site. "We could not look" is never reported as a change."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator

from arachne.store import TenantStore
from primitives import diff

TRANSIENT = (429, 500, 502, 503, 504)
MORE = ("description", "hreflang", "x_robots", "tel", "forms", "images", "nap", "lang")
_KEYS = "SELECT key, min(seq) AS seq FROM url WHERE crawl IN (?,?) AND kind='PAGE' GROUP BY key ORDER BY seq, key"


def fingerprint(extract: dict) -> dict:
    """The certified fields over the whole text, and the ones only Arachne reads."""
    out = diff.fingerprint({**extract, "text_sample": extract["text"]})
    return out | {k: diff._h(extract.get(k)) for k in MORE}


def _seen(row: sqlite3.Row | None) -> bool:
    return row is not None and row["state"] == "DONE" and row["status"] not in TRANSIENT


def _print_of(store: TenantStore, row: sqlite3.Row) -> dict | None:
    sha = row["rendered_extract_sha"] or row["extract_sha"]
    return fingerprint(json.loads(store.get(sha))) if sha else None


def _judge(store: TenantStore, old: sqlite3.Row | None, new: sqlite3.Row | None, whole: bool) -> tuple[str, list[str]]:
    if old is not None and not _seen(old):
        return "UNSEEN", []
    if new is None:
        return ("REMOVED" if whole else "UNSEEN"), []
    if not _seen(new):
        return "UNSEEN", []
    if old is None:
        return "NEW", []
    if old["status"] // 100 == 2 and new["status"] in (404, 410):
        return "GONE", []
    if old["status"] != new["status"]:
        return "STATUS", ["status"]
    if old["redirect_to"] != new["redirect_to"]:
        return "CHANGED", ["redirect_to"]
    if (old["raw_sha"], old["rendered_sha"]) == (new["raw_sha"], new["rendered_sha"]):
        return "UNCHANGED", []
    told = diff.change_detect(_print_of(store, old), _print_of(store, new), "OK")
    if told["state"] in ("CHANGED", "UNCHANGED"):
        return told["state"], told["changed_fields"]
    return "CHANGED", ["body"]                         # one of the two is not a page of text


def count(store: TenantStore, crawl: str) -> int:
    """How many records ``changes`` gives."""
    before = store.crawl(crawl)["previous"]
    return 0 if before is None else store.one(f"SELECT count(*) FROM ({_KEYS})", crawl, before)[0]


def changes(store: TenantStore, crawl: str) -> Iterator[dict]:
    now = store.crawl(crawl)
    if now["previous"] is None:
        return
    before = store.crawl(now["previous"])
    certain, whole = (c["state"] == "COMPLETE" and c["urls_dropped"] == 0 for c in (before, now))
    for key in [r["key"] for r in store.all(_KEYS, crawl, before["id"])]:
        old, new = store.row(before["id"], key), store.row(crawl, key)
        change, fields = _judge(store, old, new, whole)
        yield {"crawl_id": crawl, "previous_crawl_id": before["id"], "url": (new or old)["url"], "change": change,
               "certain": change != "NEW" or certain, "fields": fields,
               "before_status": old["status"] if old else None, "after_status": new["status"] if new else None}
