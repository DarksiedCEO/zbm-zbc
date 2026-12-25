"""One finished crawl as Arachne exports it (contract ``arachne.v2``): read, bounded, and shown to be whole. Pure.

A crawl is taken or refused as a whole. What is proved here: every record has the contract's fields and belongs to one
crawl of this client's registered site; none is missing, by the crawl's own counts; it ended recently. What is NOT
proved: that a page really said what its record says."""

from __future__ import annotations

import json
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import BinaryIO

from agents import host_of
from clock import parse_iso

VERSION = "arachne.v2"
UNPACKED_MAX = 200 * 1024 * 1024
LINE_MAX = 16 * 1024 * 1024
AGE_MAX = timedelta(days=30)
ENDED = ("COMPLETE", "BUDGET", "KILLED", "HOST_REFUSING")
NONE = type(None)
TEXT, MAYBE_TEXT, NUMBER, MAYBE_NUMBER = (str,), (str, NONE), (int, float), (int, float, NONE)
PAGE = {
    "v": TEXT, "crawl_id": TEXT, "url": TEXT, "key": TEXT, "kind": TEXT, "found_by": MAYBE_TEXT, "state": TEXT,
    "reason": MAYBE_TEXT, "status": (int, NONE), "outcome": MAYBE_TEXT, "fetched_at": MAYBE_TEXT,
    "checked_at": MAYBE_TEXT, "ttfb_ms": MAYBE_NUMBER, "ms": MAYBE_NUMBER, "wire_bytes": MAYBE_NUMBER,
    "headers": (dict,), "redirect_to": MAYBE_TEXT, "redirect_chain": (list,), "redirect_loop": (bool,),
    "depth": (int, NONE), "found_on": MAYBE_TEXT, "in_sitemap": (bool,), "lastmod": MAYBE_TEXT,
    "raw_sha256": MAYBE_TEXT, "rendered_sha256": MAYBE_TEXT, "render": TEXT, "soft_404": (bool,),
    "duplicate_of": MAYBE_TEXT, "extract": (dict, NONE), "rendered_extract": (dict, NONE), "second_look": (dict,),
    "sitemap": (dict, NONE), "anchored": (bool,),
}
LINK = {
    "v": TEXT, "crawl_id": TEXT, "from": TEXT, "to": TEXT, "to_key": TEXT, "text": MAYBE_TEXT, "alt": MAYBE_TEXT,
    "rel": (str, list, NONE), "nofollow": (bool,), "kind": TEXT, "place": TEXT, "internal": (bool,),
    "to_status": (int, NONE), "to_state": TEXT,
}
SUMMARY = {
    "v": TEXT, "crawl_id": TEXT, "seed": TEXT, "state": TEXT, "stopped_by": MAYBE_TEXT, "complete": (bool,),
    "finished_at": TEXT, "counts": (dict,), "pages": (int,), "skipped": (dict,), "failed": (dict,),
    "closed_patterns": (list,), "urls_dropped": (int,),
}
KINDS = ("PAGE", "CHECK", "SITEMAP", "PROBE")
STATES = ("DONE", "FAILED", "SKIPPED", "QUEUED")
NO_SECOND_LOOK = ("NO_CONSENT", "NOT_CHOSEN")


class CrawlRefused(ValueError):
    """The crawl is not taken. ``code`` is a reason from reasons.py; nothing of the input is quoted."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Received:
    records: int
    pages: int
    links: int
    oldest_page: str | None                 # when the oldest page body in the crawl was received
    unanchored: int                         # records whose batch is not on the evidence ledger
    unknown_fields: tuple[str, ...]         # allowed by the contract; named so that nobody misses them


def _fields(record: object, form: dict, unknown: set[str], what: str) -> dict:
    if type(record) is not dict:
        raise CrawlRefused("CRAWL_RECORD_INVALID")
    if any(name not in record or type(record[name]) not in types for name, types in form.items()):
        raise CrawlRefused("CRAWL_RECORD_INVALID")
    if record["v"] != VERSION:
        raise CrawlRefused("CRAWL_VERSION_UNSUPPORTED")
    for name in record.keys() - form.keys():
        if len(unknown) < 50:
            unknown.add(f"{what}.{name}"[:80])
    return record


def _site(host: str | None) -> str:
    return (host or "").removeprefix("www.")


def check_summary(summary: object, domains: tuple[str, ...], now: datetime) -> dict:
    """Before the first piece is taken: the crawl ended, recently, on this client's site."""
    s = _fields(summary, SUMMARY, set(), "summary")
    if s["state"] not in ENDED or any(type(n) is not int or n < 0 for n in (*s["counts"].values(), s["pages"])):
        raise CrawlRefused("CRAWL_RECORD_INVALID")
    try:
        age = now - parse_iso(s["finished_at"])
    except ValueError:
        raise CrawlRefused("CRAWL_RECORD_INVALID") from None
    if not timedelta(minutes=-5) <= age <= AGE_MAX:
        raise CrawlRefused("CRAWL_TOO_OLD")
    if _site(host_of(s["seed"])) not in {_site(d) for d in domains}:
        raise CrawlRefused("DOMAIN_NOT_AUTHORIZED")
    return s


def unpacked(packed: BinaryIO, budget: list[int]) -> Iterator[dict]:
    """The JSON lines of one gzip stream. ``budget`` holds the bytes that may still come out of it, shared by the
    streams of one crawl, and is counted while unpacking, so a small file cannot unpack into a full memory."""
    unzip, rest = zlib.decompressobj(wbits=31), b""
    try:
        while not unzip.eof:
            data = unzip.unconsumed_tail or packed.read(65536)
            if not data:
                raise CrawlRefused("CRAWL_PIECES_UNREADABLE")
            out = unzip.decompress(data, 1024 * 1024)
            budget[0] -= len(out)
            if budget[0] < 0 or len(rest) > LINE_MAX:
                raise CrawlRefused("CRAWL_TOO_LARGE")
            *lines, rest = (rest + out).split(b"\n")
            yield from (_json(line) for line in lines if line)
        if unzip.unused_data or packed.read(1):
            raise CrawlRefused("CRAWL_PIECES_UNREADABLE")
    except zlib.error:
        raise CrawlRefused("CRAWL_PIECES_UNREADABLE") from None
    if rest:
        yield _json(rest)


def _json(line: bytes) -> dict:
    def not_json(_text: str):
        raise ValueError("a number JSON does not have")
    try:
        return json.loads(line, parse_constant=not_json)
    except (ValueError, RecursionError):
        raise CrawlRefused("CRAWL_PIECES_UNREADABLE") from None


def check_records(pages: Iterable[dict], links: Iterable[dict], summary: dict, domains: tuple[str, ...],
                  pages_max: int) -> Received:
    """Every record once. Nothing is kept but counts, so a large crawl costs no memory here."""
    sites, unknown = {_site(d) for d in domains}, set()
    keys, links_due = set(), {}
    done = looks = unanchored = page_records = 0
    oldest = None
    for r in pages:
        _fields(r, PAGE, unknown, "page")
        if r["crawl_id"] != summary["crawl_id"] or r["kind"] not in KINDS or r["state"] not in STATES \
                or r["key"] in keys:
            raise CrawlRefused("CRAWL_RECORD_INVALID")
        keys.add(r["key"])
        if r["kind"] != "CHECK" and _site(host_of(r["url"])) not in sites:
            raise CrawlRefused("DOMAIN_NOT_AUTHORIZED")
        looks += r["second_look"].get("state") != "NOT_CHECKED" or r["second_look"].get("why") not in NO_SECOND_LOOK
        unanchored += r["state"] in ("DONE", "FAILED") and not r["anchored"]
        if r["kind"] == "PAGE":
            page_records += 1
            if page_records > pages_max:
                raise CrawlRefused("CRAWL_TOO_LARGE")
            done += r["state"] == "DONE"
            if r["fetched_at"] is not None:
                oldest = min(oldest or r["fetched_at"], r["fetched_at"])
            links_due[r["url"]] = _links_of(r["rendered_extract"] or r["extract"])
    received = 0
    for r in links:
        _fields(r, LINK, unknown, "link")
        if r["crawl_id"] != summary["crawl_id"]:
            raise CrawlRefused("CRAWL_RECORD_INVALID")
        received += 1
        if links_due.get(r["from"], 0) == 0:
            raise CrawlRefused("CRAWL_INCOMPLETE_UPLOAD")
        links_due[r["from"]] -= 1
    # the crawl's own counts take in the second looks, which the records show inside the page they belong to
    if done != summary["pages"] or len(keys) + looks != sum(summary["counts"].values()) or any(links_due.values()):
        raise CrawlRefused("CRAWL_INCOMPLETE_UPLOAD")
    return Received(len(keys), page_records, received, oldest, unanchored, tuple(sorted(unknown)))


def _links_of(extract: dict | None) -> int:
    links = [] if extract is None else extract.get("links")
    if type(links) is not list:
        raise CrawlRefused("CRAWL_RECORD_INVALID")
    return len(links)
