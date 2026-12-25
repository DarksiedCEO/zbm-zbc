"""What other departments read: the contract in docs/contract-v2.md. One tenant per Reader; nothing here can write."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from arachne import CONTRACT, evidence, urls, watcher
from arachne.config import Config, permission
from arachne.store import NotFound, TenantStore

CHAIN_MAX = 20
FEED = "arachne-links/1"
ROBOTS_TEXT_MAX = 100_000
_CHECKS = ("SELECT * FROM url WHERE crawl=? AND kind='CHECK' AND found_by IN ('link','redirect')"
           " AND state IN ('DONE','FAILED') ORDER BY seq")
_ANCHORED = ("SELECT 1 FROM leaf l JOIN batch b ON b.crawl=l.crawl AND l.seq BETWEEN b.first AND b.last WHERE l.crawl=?"
             " AND l.key=? AND b.anchored=1 AND l.seq=(SELECT max(seq) FROM leaf WHERE crawl=l.crawl AND key=l.key)")


def _time(at: float | None) -> str | None:
    return None if at is None else datetime.fromtimestamp(at, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _json(text: str | None) -> object:
    return None if text is None else json.loads(text)


class Deleted(NotFound):
    """The pages of this crawl were deleted when their time was over; its line and its hashes are still here."""


class Reader:
    def __init__(self, data_dir: str | Path, tenant: str):
        if not (Path(data_dir) / "tenants" / tenant / "crawl.db").is_file():
            raise NotFound("nothing was crawled for this tenant")
        self.store = TenantStore(Path(data_dir), tenant)
        self.store.con.execute("PRAGMA query_only=ON")

    def close(self) -> None:
        self.store.close()

    # ------------------------------------------------------------------------------------------------- summaries

    def crawls(self) -> list[dict]:
        return [self.summary(r["id"]) for r in self.store.all("SELECT id FROM crawl ORDER BY created, id")]

    def _held(self, crawl: str) -> sqlite3.Row:
        """The crawl, if its pages are here."""
        row = self.store.crawl(crawl)
        if row["deleted"] is not None:
            raise Deleted("the pages of this crawl were deleted")
        return row

    def _whole(self, crawl: str) -> sqlite3.Row:
        """The crawl, if none of its page texts was dropped: a list made from the rest would look complete."""
        row = self._held(crawl)
        if row["texts_dropped"]:
            raise Deleted("page texts of this crawl were dropped")
        return row

    def _text(self, sha: str) -> bytes:
        if not self.store.has(sha) and self.store.one("SELECT 1 FROM dropped WHERE sha=?", sha):
            raise Deleted("this page text was dropped")
        return self.store.get(sha)

    def _by_reason(self, crawl: str, state: str) -> dict:
        return {r[0]: r[1] for r in self.store.all(
            "SELECT reason, count(*) FROM url WHERE crawl=? AND state=? GROUP BY reason", crawl, state)}

    def _closed(self, crawl: str) -> list[dict]:
        """Address patterns that led only to more of themselves: how many were read and how many left alone."""
        return [{"pattern": name, "read": self._of(crawl, name, "DONE"), "left_out": self._of(crawl, name, "SKIPPED")}
                for name in sorted(self.store.closed(crawl))]

    def _of(self, crawl: str, name: str, state: str) -> int:
        return self.store.one("SELECT count(*) FROM url WHERE crawl=? AND pattern=? AND state=?", crawl, name, state)[0]

    def summary(self, crawl: str) -> dict:
        c = self.store.crawl(crawl)
        gone = c["deleted"] is not None
        states = self.store.all("SELECT state, count(*) FROM url WHERE crawl=? GROUP BY state", crawl)
        pages = self.store.one("SELECT count(*) FROM url WHERE crawl=? AND kind='PAGE' AND state='DONE'", crawl)[0]
        last = self.store.one("SELECT root FROM batch WHERE crawl=? ORDER BY no DESC LIMIT 1", crawl)
        costs = ("requests", "wire_bytes", "renders", "seconds")
        config, hosts = Config(**json.loads(c["config"])), json.loads(c["hosts"])
        out = {
            "v": CONTRACT, "crawl_id": crawl, "previous_crawl_id": c["previous"], "seed": c["seed"],
            "tenant": self.store.tenant, "last_root": last["root"] if last else None, "rows": c["last_done"],
            "records": self._records(crawl),
            "state": c["state"], "stopped_by": c["stopped_by"],
            "complete": self._complete(c),
            "created_at": _time(c["created"]),
            "finished_at": _time(c["finished"]), "counts": {r[0]: r[1] for r in states}, "pages": pages,
            "skipped": self._by_reason(crawl, "SKIPPED"), "failed": self._by_reason(crawl, "FAILED"),
            "closed_patterns": self._closed(crawl), "urls_dropped": c["urls_dropped"], "requests": c["requests"],
            "requests_by_purpose": json.loads(c["purposes"]), "wire_bytes": c["wire_bytes"], "renders": c["renders"],
            "repeated_after_crash": c["repeated"], "soft_404_site": bool(c["soft_404"]),
            "lastmod_trusted": None if c["lastmod_trusted"] is None else bool(c["lastmod_trusted"]),
            "per_1000_pages": {k: round(c[k] * 1000 / pages, 2) if pages else None for k in costs},
            "second_look": self._looks(crawl), "render_starts": c["browsers"],
            "basis": permission(config, urls.parse(c["seed"]), hosts),
            "pages_deleted_at": _time(c["deleted"]), "texts_dropped": c["texts_dropped"]}
        nothing = ("counts", "pages", "skipped", "failed", "closed_patterns", "records", "per_1000_pages",
                   "second_look")
        return out | dict.fromkeys(nothing) if gone else out       # "none here" must not read as "none found"

    def _records(self, crawl: str) -> dict:
        """How many records each export of this crawl has now: a file with fewer lines was cut."""
        def number(sql: str) -> int:
            return self.store.one(sql, crawl)[0]
        links = number("SELECT coalesce(sum(links), 0) FROM url WHERE crawl=? AND kind='PAGE'"
                       " AND extract_sha IS NOT NULL")
        return {"pages": number("SELECT count(*) FROM url WHERE crawl=? AND kind<>'LOOK'"),
                "links": None if self.store.crawl(crawl)["texts_dropped"] else links,
                "changes": watcher.count(self.store, crawl),
                "robots": number("SELECT count(*) FROM robots WHERE crawl=?")}

    def robots(self, crawl: str) -> Iterator[dict]:
        """Each robots.txt this crawl went by, in the order they were read."""
        self._held(crawl)
        for r in self.store.all("SELECT * FROM robots WHERE crawl=? ORDER BY fetched_at, origin", crawl):
            text = self.store.get(r["sha"]).decode() if r["sha"] else None
            yield {"v": CONTRACT, "crawl_id": crawl, "origin": r["origin"], "host": urlsplit(r["origin"]).netloc,
                   "url": r["origin"] + "/robots.txt", "final_url": r["url"], "status": r["status"],
                   "state": r["state"], "fetched_at": _time(r["fetched_at"]), "text": text and text[:ROBOTS_TEXT_MAX],
                   "text_length": None if text is None else len(text), "text_sha256": r["sha"],
                   "text_truncated": text is not None and len(text) > ROBOTS_TEXT_MAX}

    def _looks(self, crawl: str) -> dict:
        """How far a "none found" of the second look reaches: so many pages, of so many of the site's templates."""
        kinds = self.store.one("SELECT count(*), sum(looks>0) FROM template WHERE crawl=?", crawl)
        pages = self.store.one("SELECT count(*), sum(state='DONE') FROM url WHERE crawl=? AND kind='LOOK'", crawl)
        return {"templates": kinds[0], "templates_chosen": kinds[1] or 0, "pages_chosen": pages[0],
                "pages_looked_at": pages[1] or 0}

    @staticmethod
    def _complete(c: sqlite3.Row) -> bool:
        return c["state"] == "COMPLETE" and c["urls_dropped"] == 0

    # ----------------------------------------------------------------------------------------------------- pages

    def pages(self, crawl: str) -> Iterator[dict]:
        c = self._held(crawl)
        for r in self.store.all("SELECT key FROM url WHERE crawl=? AND kind<>'LOOK' ORDER BY seq", crawl):
            yield self._record(c, self.store.row(crawl, r["key"]))

    def page(self, crawl: str, url: str) -> dict:
        return self._record(self._held(crawl), self._row(crawl, url))

    def _row(self, crawl: str, url: str) -> sqlite3.Row:
        self._held(crawl)
        row = self.store.row(crawl, urls.parse(url).key)
        if row is None:
            raise NotFound("this crawl does not know that address")
        return row

    def _record(self, c: sqlite3.Row, r: sqlite3.Row) -> dict:
        chain, loop = self._chain(r)
        extract = self._extract(c, r["extract_sha"])
        return {
            "v": CONTRACT, "crawl_id": c["id"], "url": r["url"], "key": r["key"], "kind": r["kind"],
            "state": r["state"] if r["state"] in ("DONE", "FAILED", "SKIPPED") else "QUEUED",
            "reason": r["reason"], "status": r["status"], "outcome": r["outcome"], "fetched_at": _time(r["fetched_at"]),
            "checked_at": _time(r["checked_at"]), "ttfb_ms": r["ttfb_ms"], "ms": r["ms"], "wire_bytes": r["wire_bytes"],
            "body_bytes": self._size(r["raw_sha"]),
            "headers": _json(r["headers"]) or {}, "redirect_to": r["redirect_to"], "redirect_chain": chain,
            "redirect_loop": loop, "depth": r["depth"], "found_on": r["found_on"], "found_by": r["found_by"],
            "in_sitemap": bool(r["in_sitemap"]), "lastmod": r["lastmod"], "raw_sha256": r["raw_sha"],
            "rendered_sha256": r["rendered_sha"], "render": r["render"] or "NOT_RUN", "soft_404": bool(r["soft_404"]),
            "render_reach": _json(r["reach"]), "absence_judgeable": self._absence(r, extract),
            "duplicate_of": self._twin(r) if extract and extract["text"] else None, "extract": extract,
            "rendered_extract": self._extract(c, r["rendered_extract_sha"]), "second_look": self._second(c, r),
            "text_dropped": bool(c["texts_dropped"] and r["extract_sha"] and not self.store.has(r["extract_sha"])),
            "sitemap": _json(r["sitemap"]), "anchored": self.store.one(_ANCHORED, c["id"], r["key"]) is not None}

    @staticmethod
    def _absence(r: sqlite3.Row, extract: dict | None) -> bool:
        """May a reader say "this page has no such thing"? Not when scripts it has were not run, or ran without
        something we refused to load: then the answer is "not judged"."""
        if extract is None:
            return False
        if r["reach"] and json.loads(r["reach"])["content_may_be_missing"]:
            return False
        return extract["scripts"] == 0 or r["render"] in ("NOT_NEEDED", "NEEDED_OK", "SAMPLED_SAME")

    def _size(self, sha: str | None) -> int | None:
        row = None if sha is None else self.store.one("SELECT size FROM blob WHERE sha=?", sha)
        return row["size"] if row else None

    def _twin(self, r: sqlite3.Row) -> str | None:
        first = self.store.one("SELECT url FROM url WHERE crawl=? AND text_sha=? AND kind='PAGE' AND status=200"
                               " ORDER BY seq LIMIT 1", r["crawl"], r["text_sha"])
        return first["url"] if first and first["url"] != r["url"] and r["status"] == 200 else None

    def _chain(self, row: sqlite3.Row) -> tuple[list[str], bool]:
        out, seen, crawl = [], {row["key"]}, row["crawl"]
        while row is not None and row["redirect_to"] and len(out) < CHAIN_MAX:
            out.append(row["redirect_to"])
            try:
                key = urls.parse(row["redirect_to"]).key
            except urls.BadUrl:
                break
            if key in seen:
                return out, True
            seen.add(key)
            row = self.store.row(crawl, key)
        return out, False

    def _extract(self, c: sqlite3.Row, sha: str | None) -> dict | None:
        if sha is None or (c["texts_dropped"] and not self.store.has(sha)):
            return None
        extract = json.loads(self.store.get(sha))
        for ours in ("skeleton", "script_shape"):
            extract.pop(ours)
        for form in extract["forms"]:
            if form["check"]["state"] == "TO_CHECK":
                form["check"] = self._form(c, form["action"])
        return extract

    def _form(self, c: sqlite3.Row, action: str) -> dict:
        target = urls.parse(action)
        if not urls.in_scope(target, json.loads(c["hosts"])):
            return {"state": "NOT_CHECKED", "why": "OTHER_HOST"}
        row = self.store.row(c["id"], target.key)
        if row is None or row["state"] != "DONE":
            return {"state": "NOT_CHECKED", "why": "NOT_REACHED"}
        return {"state": "CHECKED", "status": row["status"]}

    def _second(self, c: sqlite3.Row, r: sqlite3.Row) -> dict:
        look = self.store.row(c["id"], r["key"] + "#look")
        if look is not None and look["second"]:
            return json.loads(look["second"])
        if look is not None and look["state"] == "FAILED":
            return {"state": "FAILED", "signals": [], "status": look["status"], "main_text": None}
        consent = json.loads(c["config"]).get("own_site_consent")
        why = "NO_CONSENT" if consent is None else "NOT_REACHED" if look is not None else "NOT_CHOSEN"
        return {"state": "NOT_CHECKED", "signals": [], "status": None, "why": why, "main_text": None}

    def raw(self, crawl: str, url: str) -> bytes:
        sha = self._row(crawl, url)["raw_sha"]
        if sha is None:
            raise NotFound("no body is stored for that address")
        return self._text(sha)

    def rendered(self, crawl: str, url: str) -> bytes | None:
        sha = self._row(crawl, url)["rendered_sha"]
        return None if sha is None else self._text(sha)

    # ------------------------------------------------------------------------------------ links, changes, evidence

    def links(self, crawl: str) -> Iterator[dict]:
        hosts = json.loads(self._whole(crawl)["hosts"])
        for r in self.store.all("SELECT url, extract_sha, rendered_extract_sha AS r FROM url WHERE crawl=? AND"
                                " kind='PAGE' AND extract_sha IS NOT NULL ORDER BY seq", crawl):
            source = {k["url"] for k in json.loads(self.store.get(r["extract_sha"]))["links"]}
            for link in json.loads(self.store.get(r["r"] or r["extract_sha"]))["links"]:
                target = urls.parse(link["url"])
                row = self.store.row(crawl, target.key)
                yield {"v": CONTRACT, "crawl_id": crawl, "from": r["url"], "to": link["url"], "to_key": target.key,
                       **{k: link[k] for k in ("text", "alt", "rel", "nofollow", "kind", "place")},
                       "in_source": link["url"] in source,
                       "internal": urls.in_scope(target, hosts), "to_status": row["status"] if row else None,
                       "to_state": row["state"] if row else "NOT_CHECKED"}

    def changes(self, crawl: str) -> Iterator[dict]:
        self._held(crawl)
        for change in watcher.changes(self.store, crawl):
            yield {"v": CONTRACT, **change}

    def verify(self, crawl: str) -> list[str]:
        """Empty when every stored row and body still gives the roots that were told to the ledger."""
        self.store.crawl(crawl)
        return evidence.problems(self.store, crawl)

    def notices(self) -> Iterator[dict]:
        """What Andre was told about crawls that did not arrive at seo-py."""
        for n in self.store.all("SELECT * FROM notice ORDER BY at, rowid"):
            yield {"at": _time(n["at"]), "crawl_id": n["crawl"], "code": n["code"], "text": n["text"]}

    # ---------------------------------------------------------------------------------------------- Marcus' form

    def links_feed(self, crawl: str) -> dict:
        c = self._whole(crawl)
        if c["finished"] is None:
            raise NotFound("this crawl has not ended")
        asked = (r for r in self.pages(crawl) if r["kind"] == "PAGE" and r["state"] == "DONE")
        ends = ((r, self._end_of(c, r)) for r in asked)
        checks = [{"url": r["url"], "state": self._check_state(crawl, r), "checked_at": _time(r["checked_at"])}
                  for r in self.store.all(_CHECKS, crawl)]
        return {"contract": FEED, "crawl_id": crawl, "finished_at": _time(c["finished"]), "complete": self._complete(c),
                "pages": [_feed_page(record, end) for record, end in ends if end is not None], "target_checks": checks}

    def _end_of(self, c: sqlite3.Row, record: dict) -> dict | None:
        if not record["redirect_to"]:
            return record
        try:
            row = self.store.row(c["id"], urls.parse(record["redirect_chain"][-1]).key)
        except urls.BadUrl:
            return None
        good = row is not None and row["state"] == "DONE" and row["kind"] == "PAGE" and not record["redirect_loop"]
        return self._record(c, row) if good and not row["redirect_to"] else None

    def _check_state(self, crawl: str, row: sqlite3.Row) -> str:
        if row["state"] == "FAILED":
            return "no_such_host" if row["reason"] == "DNS_FAILED" else "unclear"
        if row["status"] in (404, 410):
            return "not_found"
        chain, loop = self._chain(row)
        if not chain:
            return "ok" if row["status"] // 100 == 2 else "unclear"
        try:
            end = self.store.row(crawl, urls.parse(chain[-1]).key)
        except urls.BadUrl:
            end = None
        good = end is not None and end["state"] == "DONE" and end["status"] // 100 == 2 and not loop
        return "ok" if good and urlsplit(chain[-1]).path not in ("", "/") else "unclear"


def _feed_page(asked: dict, end: dict) -> dict:
    out = {"url": asked["url"], "final_url": end["url"], "status": end["status"], "fetched_at": end["fetched_at"],
           "snapshot_sha256": end["raw_sha256"], "snapshot_ref": f"arachne:{asked['crawl_id']}",
           "links_complete": False, "links": [], "title": None,
           "page_date": None, "robots_meta": [], "text": None, "listings": []}
    e = end["rendered_extract"] or end["extract"]
    if e is None:
        return out
    lacking = end["render_reach"] is not None and end["render_reach"]["content_may_be_missing"]
    kept = len(e["links"]) + e["links_unreadable"] + e["links_other"] + e["mailto_count"] + len(e["tel"])
    return out | {
        "links_complete": not e["errors"] and end["render"] != "FAILED" and not lacking and e["links_total"] <= kept,
        "links": [{"href": k["url"], "anchor": k["text"] or k["alt"], "rel": k["rel"].split(), "place": k["place"]}
                  for k in e["links"]],
        "title": e["title"], "page_date": e["page_date"], "text": e["text"], "listings": _listings(e),
        "robots_meta": sorted({*e["robots_meta"].get("robots", []), *e["x_robots"]})}


def _listings(extract: dict) -> list[dict]:
    """Businesses the page describes in JSON-LD with an address."""
    nodes = [node["props"] for block in extract["jsonld"] for node in block["nodes"]]
    return [{"name": p["name"], "street": p["street_address"], "city": p["locality"], "state": p["region"],
             "zip": p["postal_code"], "phone": p["telephone"], "website": p["url"], "status": None}
            for p in nodes if p["street_address"] or p["postal_code"]]
