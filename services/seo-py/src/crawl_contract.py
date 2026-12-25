"""One finished crawl as Arachne exports it (contract ``arachne.v2``): read, bounded, and shown to be whole. Pure.

A crawl is taken or refused as a whole. What is proved here: every record has the contract's fields and belongs to one
crawl of this client's registered site; none is missing, by the crawl's own counts; it ended recently. What is NOT
proved: that a page really said what its record says."""

from __future__ import annotations

import json
import sys
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import BinaryIO

from agents import host_of
from clock import parse_iso
from crawl_rules import READS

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
ROBOTS = {
    "v": TEXT, "crawl_id": TEXT, "origin": TEXT, "host": TEXT, "url": TEXT, "final_url": MAYBE_TEXT,
    "status": (int, NONE), "state": TEXT, "fetched_at": MAYBE_TEXT, "text": MAYBE_TEXT, "text_length": (int, NONE),
    "text_sha256": MAYBE_TEXT, "text_truncated": (bool,),
}
SUMMARY = {
    "v": TEXT, "crawl_id": TEXT, "tenant": TEXT, "last_root": MAYBE_TEXT, "rows": (int,), "requests": (int,),
    "records": (dict,), "soft_404_site": (bool,), "seed": TEXT, "state": TEXT, "stopped_by": MAYBE_TEXT,
    "complete": (bool,),
    "finished_at": TEXT, "counts": (dict,), "pages": (int,), "skipped": (dict,), "failed": (dict,),
    "closed_patterns": (list,), "urls_dropped": (int,),
}
EXTRACT_READ = {p.split(".")[2].removesuffix("[]") for own in READS.values() for p in own
                if p.startswith("page.extract.")} | {"jsonld", "headings", "titles", "descriptions", "index_blockers",
                                                     "mailto_count", "links_other"}
PAGE_LINK_READ = tuple(sorted({p.split(".")[3] for own in READS.values() for p in own
                               if p.startswith("page.extract.links[].")}))
LINK_READ = tuple(sorted({p.split(".")[1].removesuffix("[]") for own in READS.values() for p in own
                          if p.startswith("link.")}))
KINDS = ("PAGE", "CHECK", "SITEMAP", "PROBE")
STATES = ("DONE", "FAILED", "SKIPPED", "QUEUED")
STREAMS = ("pages", "links", "robots")      # what is sent, beside the summary
GENESIS = "0" * 64                          # the ledger's word for "no batch at all"


class CrawlRefused(ValueError):
    """The crawl is not taken. ``code`` is a reason from reasons.py, ``why`` is for the log; neither quotes the input."""

    def __init__(self, code: str, why: str = ""):
        super().__init__(code)
        self.code, self.why = code, why


@dataclass(frozen=True)
class Received:
    records: int
    pages: int
    links: int
    robots: int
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
    numbers = [*s["counts"].values(), s["pages"], *(s["records"].get(name) for name in STREAMS)]
    if s["state"] not in ENDED or any(type(n) is not int or n < 0 for n in numbers):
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


def end_on_ledger(summary: dict) -> dict:
    """What Arachne told the evidence ledger when this crawl ended, rebuilt from the summary: the payload of its
    ``crawl_finished`` event. If the ledger holds it, the summary is the one of a crawl that took place."""
    return {"crawl_id": summary["crawl_id"], "state": summary["state"], "last_root": summary["last_root"] or GENESIS,
            "rows": summary["rows"], "requests": summary["requests"]}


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


def slim(record: dict) -> dict:
    """Only what a judge reads, so that a large crawl fits into memory."""
    for name in ("extract", "rendered_extract"):
        if record[name] is not None:
            record[name] = {k: v for k, v in record[name].items() if k in EXTRACT_READ}
            record[name]["links"] = [_named(x, PAGE_LINK_READ) for x in record[name]["links"]]
    return record


def slim_link(record: dict) -> dict:
    return _named(record, LINK_READ)


def _named(record: dict, names: tuple[str, ...]) -> dict:
    """The named fields only; an address that comes back a hundred thousand times is held once."""
    return {k: sys.intern(record[k]) if type(record[k]) is str else record[k] for k in names if k in record}


def _json(line: bytes) -> dict:
    def not_json(_text: str):
        raise ValueError("a number JSON does not have")
    try:
        return json.loads(line, parse_constant=not_json)
    except (ValueError, RecursionError):
        raise CrawlRefused("CRAWL_PIECES_UNREADABLE") from None


def check_records(pages: Iterable[dict], links: Iterable[dict], robots: Iterable[dict], summary: dict,
                  domains: tuple[str, ...], pages_max: int) -> Received:
    """Every record once. Nothing is kept but counts, so a large crawl costs no memory here."""
    sites, unknown = {_site(d) for d in domains}, set()
    keys: set[str] = set()
    done = unanchored = page_records = 0
    oldest = None
    for r in pages:
        _fields(r, PAGE, unknown, "page")
        if r["crawl_id"] != summary["crawl_id"] or r["kind"] not in KINDS or r["state"] not in STATES \
                or r["key"] in keys or any(x is not None and type(x.get("links")) is not list
                                           for x in (r["extract"], r["rendered_extract"])):
            raise CrawlRefused("CRAWL_RECORD_INVALID")
        keys.add(r["key"])
        if r["kind"] != "CHECK" and _site(host_of(r["url"])) not in sites:
            raise CrawlRefused("DOMAIN_NOT_AUTHORIZED")
        unanchored += r["state"] in ("DONE", "FAILED") and not r["anchored"]
        if r["kind"] == "PAGE":
            page_records += 1
            if page_records > pages_max:
                raise CrawlRefused("CRAWL_TOO_LARGE")
            done += r["state"] == "DONE"
            if r["fetched_at"] is not None:
                oldest = min(oldest or r["fetched_at"], r["fetched_at"])
    got = {"pages": len(keys)}
    for name, stream, form in (("links", links, LINK), ("robots", robots, ROBOTS)):
        got[name] = 0
        for r in stream:
            if _fields(r, form, unknown, {"links": "link"}.get(name, name))["crawl_id"] != summary["crawl_id"]:
                raise CrawlRefused("CRAWL_RECORD_INVALID")
            got[name] += 1
    if done != summary["pages"] or any(got[name] != summary["records"][name] for name in STREAMS):
        raise CrawlRefused("CRAWL_INCOMPLETE_UPLOAD")
    return Received(len(keys), page_records, got["links"], got["robots"], oldest, unanchored, tuple(sorted(unknown)))
