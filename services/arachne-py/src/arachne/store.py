"""The durable state of one tenant: crawls, their queue, and every stored answer, in one SQLite file.

A URL moves QUEUED -> LEASED -> FETCHED -> (RENDER) -> DONE, or ends FAILED or SKIPPED. Each move is one transaction
with what it produced, so a crash leaves either the state before or the state after. ``claim`` hands out a token; a
move made with an old token changes nothing and raises LostLease."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
import zlib
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from arachne.urls import Url, pattern

TENANT = re.compile(r"[a-z][a-z0-9-]{1,39}")               # seo-py's tenant ids
STATES = ("QUEUED", "LEASED", "FETCHED", "RENDER", "DONE", "FAILED", "SKIPPED")
SCHEMA = """
CREATE TABLE IF NOT EXISTS crawl(
  id TEXT PRIMARY KEY, seed TEXT NOT NULL, hosts TEXT NOT NULL, config TEXT NOT NULL, previous TEXT,
  state TEXT NOT NULL, stopped_by TEXT, created REAL NOT NULL, finished REAL, seconds REAL NOT NULL DEFAULT 0,
  requests INTEGER NOT NULL DEFAULT 0, purposes TEXT NOT NULL DEFAULT '{}', wire_bytes INTEGER NOT NULL DEFAULT 0,
  renders INTEGER NOT NULL DEFAULT 0, urls_dropped INTEGER NOT NULL DEFAULT 0, repeated INTEGER NOT NULL DEFAULT 0,
  strikes INTEGER NOT NULL DEFAULT 0, probe_sketch TEXT, soft_404 INTEGER NOT NULL DEFAULT 0,
  lastmod_trusted INTEGER, last_done INTEGER NOT NULL DEFAULT 0,
  deleted REAL, browsers INTEGER NOT NULL DEFAULT 0,
  texts_dropped INTEGER NOT NULL DEFAULT 0) STRICT;
CREATE TABLE IF NOT EXISTS url(
  crawl TEXT NOT NULL REFERENCES crawl(id), key TEXT NOT NULL, seq INTEGER NOT NULL, url TEXT NOT NULL,
  gate TEXT NOT NULL, kind TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, priority INTEGER NOT NULL,
  depth INTEGER, chain INTEGER NOT NULL DEFAULT 0, hops INTEGER NOT NULL DEFAULT 0, found_on TEXT, found_by TEXT,
  pattern TEXT NOT NULL DEFAULT '', bred INTEGER NOT NULL DEFAULT 0,
  in_sitemap INTEGER NOT NULL DEFAULT 0, lastmod TEXT, attempts INTEGER NOT NULL DEFAULT 0,
  read_attempts INTEGER NOT NULL DEFAULT 0, not_before REAL NOT NULL DEFAULT 0, token TEXT,
  sent INTEGER NOT NULL DEFAULT 0, forced INTEGER NOT NULL DEFAULT 0,
  status INTEGER, headers TEXT, ms INTEGER, ttfb_ms INTEGER, wire_bytes INTEGER,
  fetched_at REAL, outcome TEXT, redirect_to TEXT,
  raw_sha TEXT, rendered_sha TEXT, extract_sha TEXT, rendered_extract_sha TEXT, text_sha TEXT, skeleton TEXT,
  sketch TEXT, template TEXT, render TEXT, reach TEXT, second TEXT, sitemap TEXT,
  soft_404 INTEGER NOT NULL DEFAULT 0, checked_at REAL, links INTEGER,
  PRIMARY KEY(crawl, key)) STRICT, WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS url_queue ON url(crawl, state, gate, priority, seq);
CREATE INDEX IF NOT EXISTS url_kind ON url(crawl, kind, state);
CREATE INDEX IF NOT EXISTS url_text ON url(crawl, text_sha);
CREATE INDEX IF NOT EXISTS url_skeleton ON url(crawl, skeleton);
CREATE TABLE IF NOT EXISTS blob(sha TEXT PRIMARY KEY, size INTEGER NOT NULL, z BLOB NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS template(
  crawl TEXT NOT NULL, id TEXT NOT NULL, judged INTEGER NOT NULL DEFAULT 0, limited INTEGER NOT NULL DEFAULT 0,
  needed INTEGER NOT NULL DEFAULT 0, looks INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0,
  parts TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(crawl, id)) STRICT;
CREATE TABLE IF NOT EXISTS pattern(
  crawl TEXT NOT NULL, name TEXT NOT NULL, dry INTEGER NOT NULL DEFAULT 0, wet INTEGER NOT NULL DEFAULT 0,
  closed INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(crawl, name)) STRICT;
CREATE TABLE IF NOT EXISTS robots(
  crawl TEXT NOT NULL, origin TEXT NOT NULL, fetched_at REAL NOT NULL, url TEXT NOT NULL, state TEXT NOT NULL,
  status INTEGER, sha TEXT, PRIMARY KEY(crawl, origin, fetched_at)) STRICT;
CREATE TABLE IF NOT EXISTS dropped(
  digest TEXT NOT NULL, sha TEXT NOT NULL, PRIMARY KEY(digest, sha)) STRICT, WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS dropped_sha ON dropped(sha);
CREATE TABLE IF NOT EXISTS deletion(
  at REAL NOT NULL, site TEXT NOT NULL, crawls INTEGER NOT NULL, rows INTEGER NOT NULL, bodies INTEGER NOT NULL,
  bytes INTEGER NOT NULL, digest TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS site(
  id TEXT PRIMARY KEY, seed TEXT NOT NULL, hosts TEXT NOT NULL, config TEXT NOT NULL, every_s INTEGER NOT NULL,
  next_at REAL NOT NULL, running TEXT, last_complete TEXT) STRICT;
CREATE TABLE IF NOT EXISTS echo(
  crawl TEXT NOT NULL, name TEXT NOT NULL, key TEXT NOT NULL, PRIMARY KEY(crawl, name, key)) STRICT, WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS url_pattern ON url(crawl, pattern, state);
CREATE TABLE IF NOT EXISTS asset(
  crawl TEXT NOT NULL, key TEXT NOT NULL, status INTEGER NOT NULL, headers TEXT NOT NULL, sha TEXT NOT NULL,
  PRIMARY KEY(crawl, key)) STRICT;
CREATE TABLE IF NOT EXISTS delivery(
  crawl TEXT PRIMARY KEY REFERENCES crawl(id), state TEXT NOT NULL, pieces INTEGER NOT NULL, summary TEXT,
  attempt INTEGER NOT NULL DEFAULT 1, tries INTEGER NOT NULL DEFAULT 0, upload TEXT, next_at REAL NOT NULL DEFAULT 0,
  code TEXT, since REAL NOT NULL, stuck REAL, ended REAL, check_id TEXT) STRICT;
CREATE TABLE IF NOT EXISTS parcel(
  crawl TEXT NOT NULL, seq INTEGER NOT NULL, stream TEXT NOT NULL, data BLOB NOT NULL,
  PRIMARY KEY(crawl, seq)) STRICT;
CREATE TABLE IF NOT EXISTS notice(
  key TEXT PRIMARY KEY, at REAL NOT NULL, crawl TEXT NOT NULL, code TEXT NOT NULL, text TEXT NOT NULL,
  recorded INTEGER NOT NULL DEFAULT 0) STRICT;
CREATE TABLE IF NOT EXISTS leaf(
  crawl TEXT NOT NULL, seq INTEGER NOT NULL, key TEXT NOT NULL, hash TEXT NOT NULL, PRIMARY KEY(crawl, seq)) STRICT;
CREATE INDEX IF NOT EXISTS leaf_key ON leaf(crawl, key, seq);
CREATE TABLE IF NOT EXISTS batch(
  crawl TEXT NOT NULL, no INTEGER NOT NULL, first INTEGER NOT NULL, last INTEGER NOT NULL, root TEXT NOT NULL,
  previous_root TEXT NOT NULL, anchored INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(crawl, no)) STRICT;
"""
CHECK_PRIORITY = 100_000           # external links and assets wait for the pages
SITEMAP_ONLY = 50_000              # listed but not (yet) linked: after everything reachable by clicks
TEMPLATE_PAGES, TEMPLATE_PARTS = 30, 3_000
BRED = 60_000                      # found only through pages of its own address pattern
_LEAF = ("url", "kind", "state", "reason", "status", "outcome", "fetched_at", "redirect_to", "raw_sha", "rendered_sha",
         "extract_sha", "rendered_extract_sha", "checked_at", "reach")
_RESULT = frozenset("status headers ms ttfb_ms second sitemap wire_bytes fetched_at outcome redirect_to raw_sha "
                    "rendered_sha extract_sha rendered_extract_sha text_sha skeleton sketch template render "
                    "soft_404 reason checked_at links reach".split())


class LostLease(RuntimeError):
    """Another claim owns the row now; this worker's result is not written."""


class NotFound(LookupError):
    pass


class StorageFull(RuntimeError):
    pass


class Turns:
    """Many may work at once; one that deletes is alone. A step stores a body first and refers to it in a later commit:
    between the two, a deletion would take the body for one that nobody needs."""

    def __init__(self) -> None:
        self.change, self.working_now, self.alone_wanted = threading.Condition(), 0, 0

    @contextmanager
    def working(self) -> Iterator[None]:
        with self.change:
            self.change.wait_for(lambda: self.alone_wanted == 0)
            self.working_now += 1
        try:
            yield
        finally:
            with self.change:
                self.working_now -= 1
                self.change.notify_all()

    @contextmanager
    def alone(self) -> Iterator[None]:
        with self.change:
            self.alone_wanted += 1                     # from here on nobody new begins
            try:
                self.change.wait_for(lambda: self.working_now == 0)
                yield
            finally:
                self.alone_wanted -= 1
                self.change.notify_all()


@dataclass(frozen=True)
class Found:
    """One discovered address."""

    url: Url
    kind: str = "PAGE"
    depth: int | None = None
    chain: int = 0
    hops: int = 0
    found_on: str | None = None
    found_by: str = "link"
    lastmod: str | None = None
    in_sitemap: bool = False
    bred: bool = False             # found on a page of its own pattern, or on one that such a page led to
    skip: str | None = None        # known and counted, never requested

    @property
    def priority(self) -> int:
        if self.kind in ("SITEMAP", "PROBE"):
            return -1
        if self.kind in ("CHECK", "LOOK"):
            return CHECK_PRIORITY
        if self.bred and not self.in_sitemap:          # what may be a trap comes after all that is vouched for
            return BRED + (self.depth or 0)
        return SITEMAP_ONLY if self.depth is None else self.depth


def canonical(obj: object) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def robots_leaf(row: sqlite3.Row | dict) -> str:
    names = ("origin", "fetched_at", "url", "state", "status", "sha")
    return hashlib.sha256(canonical({k: row[k] for k in names})).hexdigest()


def robots_key(row: sqlite3.Row | dict) -> str:
    return f"robots.txt {row['origin']} {row['fetched_at']}"


def leaf_of(row: sqlite3.Row | dict) -> str:
    return hashlib.sha256(canonical({k: row[k] for k in _LEAF})).hexdigest()


def open_db(path: Path, schema: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=FULL")         # a commit is on the disk before the next request goes out
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA secure_delete=ON")         # from the first write: an updated row leaves its old text behind too
    con.executescript(schema)
    return con


class Db:
    """One connection behind one lock: SQLite has one writer anyway."""

    def __init__(self, path: Path, schema: str):
        self.con = open_db(path, schema)
        self.lock = threading.RLock()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self.lock:
            if self.con.in_transaction:            # joined to the caller's transaction
                yield self.con
                return
            self.con.execute("BEGIN IMMEDIATE")
            try:
                yield self.con
            except BaseException:
                self.con.execute("ROLLBACK")
                raise
            self.con.execute("COMMIT")

    def all(self, sql: str, *args: object) -> list[sqlite3.Row]:
        with self.lock:
            return self.con.execute(sql, args).fetchall()

    def one(self, sql: str, *args: object) -> sqlite3.Row | None:
        with self.lock:
            return self.con.execute(sql, args).fetchone()

    def close(self) -> None:
        with self.lock:
            self.con.close()


class TenantStore(Db):
    def __init__(self, data_dir: Path, tenant: str, clock: Callable[[], float] = time.time,
                 max_bytes: int = 20 * 1024 ** 3):
        if not TENANT.fullmatch(tenant):
            raise ValueError("tenant id")
        folder = Path(data_dir) / "tenants" / tenant
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        super().__init__(folder / "crawl.db", SCHEMA)
        self.tenant, self.clock, self.max_bytes = tenant, clock, max_bytes
        self.turns = Turns()

    # ------------------------------------------------------------------------------------------------- crawls

    def create_crawl(self, seed: Url, hosts: list[str], config: dict, previous: str | None = None) -> str:
        crawl = "c" + secrets.token_hex(12)
        with self.tx() as con:
            if previous is not None and self.crawl(previous)["deleted"] is not None:
                previous = None                        # its pages are gone: there is nothing to compare with
            con.execute("INSERT INTO crawl(id, seed, hosts, config, previous, state, created) VALUES(?,?,?,?,?,?,?)",
                        (crawl, seed.url, json.dumps(hosts), json.dumps(config, sort_keys=True), previous, "NEW",
                         self.clock()))
            self.add(crawl, [Found(seed, depth=0, found_by="seed")])
        return crawl

    def crawl(self, crawl: str) -> sqlite3.Row:
        row = self.one("SELECT * FROM crawl WHERE id=?", crawl)
        if row is None:
            raise NotFound("no such crawl for this tenant")
        return row

    def set_state(self, crawl: str, state: str, stopped_by: str | None = None) -> None:
        finished = self.clock() if state in ("COMPLETE", "BUDGET", "KILLED", "HOST_REFUSING", "REFUSED") else None
        with self.tx() as con:
            con.execute("UPDATE crawl SET state=?, stopped_by=?, finished=? WHERE id=?",
                        (state, stopped_by, finished, crawl))

    def count_request(self, crawl: str, purpose: str, limit: int, key: str | None = None) -> bool:
        """Written before the request goes out. False: the budget is used up and nothing may be sent."""
        with self.tx() as con:
            row = self.crawl(crawl)
            if row["requests"] >= limit:
                return False
            purposes = json.loads(row["purposes"])
            purposes[purpose] = purposes.get(purpose, 0) + 1
            con.execute("UPDATE crawl SET requests=requests+1, purposes=? WHERE id=?", (json.dumps(purposes), crawl))
            if key is not None:
                con.execute("UPDATE url SET sent=1 WHERE crawl=? AND key=?", (crawl, key))
        return True

    def bump(self, crawl: str, column: str, by: float) -> None:
        if column not in ("wire_bytes", "renders", "browsers", "seconds", "strikes"):
            raise ValueError(column)
        with self.tx() as con:
            con.execute(f"UPDATE crawl SET {column}={column}+? WHERE id=?", (by, crawl))

    # -------------------------------------------------------------------------------------------------- queue

    def add(self, crawl: str, found: Iterable[Found], max_urls: int = 1_000_000) -> int:
        """Queue new addresses; an address already known keeps its state. Past ``max_urls`` they are counted as
        dropped, and the crawl can then never call itself complete."""
        new = dropped = 0
        with self.tx() as con:
            count = con.execute("SELECT count(*) FROM url WHERE crawl=?", (crawl,)).fetchone()[0]
            for f in found:
                old = con.execute("SELECT kind, state, depth, reason FROM url WHERE crawl=? AND key=?",
                                  (crawl, f.url.key)).fetchone()
                if old is not None:
                    self._seen_again(con, crawl, f, old)
                elif count >= max_urls:
                    dropped += 1
                else:
                    con.execute(
                        "INSERT INTO url(crawl, key, seq, url, gate, kind, state, reason, priority, depth, chain, hops,"
                        " found_on, found_by, in_sitemap, lastmod, pattern, bred)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (crawl, f.url.key, count, f.url.url, f.url.gate, f.kind, "SKIPPED" if f.skip else "QUEUED",
                         f.skip, f.priority, f.depth, f.chain, f.hops, f.found_on, f.found_by, f.in_sitemap, f.lastmod,
                         pattern(f.url.key), f.bred))
                    count += 1
                    new += 1
            if dropped:
                con.execute("UPDATE crawl SET urls_dropped=urls_dropped+? WHERE id=?", (dropped, crawl))
        return new

    def _seen_again(self, con: sqlite3.Connection, crawl: str, f: Found, old: sqlite3.Row) -> None:
        where = (crawl, f.url.key)
        if f.in_sitemap:
            con.execute("UPDATE url SET in_sitemap=1, lastmod=coalesce(?, lastmod) WHERE crawl=? AND key=?",
                        (f.lastmod, *where))
        if f.depth is not None and (old["depth"] is None or f.depth < old["depth"]):
            con.execute("UPDATE url SET depth=?, priority=min(priority, ?), found_on=coalesce(found_on, ?)"
                        " WHERE crawl=? AND key=?", (f.depth, f.priority, f.found_on, *where))
        if not f.bred:                             # an ordinary page vouches for it
            con.execute("UPDATE url SET bred=0, priority=? WHERE crawl=? AND key=? AND bred=1", (f.priority, *where))
        if f.kind == "PAGE" and old["kind"] == "CHECK" and old["state"] == "QUEUED":
            con.execute("UPDATE url SET kind='PAGE', priority=? WHERE crawl=? AND key=?", (f.priority, *where))
        trap = old["state"] == "SKIPPED" and old["reason"] != "ROBOTS"
        if trap and f.skip is None:                # a trap led here first, an ordinary page links to it too
            con.execute("UPDATE url SET state='QUEUED', reason=NULL, chain=?, priority=?, depth=?, found_on=?"
                        " WHERE crawl=? AND key=?", (f.chain, f.priority, f.depth, f.found_on, *where))

    def note_pattern(self, crawl: str, name: str, others: bool, known: list[str], samples: int) -> None:
        """A page of this pattern led to new ones of it. It was dry if it led to nothing else: to no new page of another
        pattern, and to no page known from elsewhere that this pattern had not yet led to. When enough were read and
        nine in ten were dry, the pattern is closed: its own offspring is no longer asked for."""
        with self.tx() as con:
            echoes = con.executemany("INSERT OR IGNORE INTO echo VALUES(?,?,?)",
                                     [(crawl, name, key) for key in known]).rowcount
            dry = not others and echoes <= 0
            con.execute("INSERT OR IGNORE INTO pattern(crawl, name) VALUES(?,?)", (crawl, name))
            con.execute("UPDATE pattern SET dry=dry+?, wet=wet+? WHERE crawl=? AND name=?",
                        (int(dry), int(not dry), crawl, name))
            shut = con.execute("UPDATE pattern SET closed=1 WHERE crawl=? AND name=? AND closed=0 AND dry>=? AND"
                               " dry>=9*wet", (crawl, name, samples)).rowcount
            if shut:
                con.execute("UPDATE url SET state='SKIPPED', reason='TRAP_PATTERN' WHERE crawl=? AND pattern=?"
                            " AND bred=1 AND state='QUEUED' AND in_sitemap=0", (crawl, name))

    def closed(self, crawl: str) -> set[str]:
        return {r["name"] for r in self.all("SELECT name FROM pattern WHERE crawl=? AND closed=1", crawl)}

    def gates(self, crawl: str, after: str = "") -> Iterator[str]:
        """Hosts with something queued, each once, by index jumps (never a scan of the queue)."""
        while (row := self.one("SELECT gate FROM url WHERE crawl=? AND state='QUEUED' AND gate>? ORDER BY gate LIMIT 1",
                               crawl, after)) is not None:
            after = row["gate"]
            yield after

    def claim(self, crawl: str, gate: str, max_pages: int) -> sqlite3.Row | None:
        now, token = self.clock(), secrets.token_hex(16)
        with self.tx() as con:
            full = self.pages(crawl) >= max_pages
            row = con.execute("SELECT key FROM url INDEXED BY url_queue WHERE crawl=? AND state='QUEUED' AND gate=?"
                              " AND not_before<=? AND (kind<>'PAGE' OR ?=0) ORDER BY priority, seq LIMIT 1",
                              (crawl, gate, now, full)).fetchone()
            if row is None:
                return None
            con.execute("UPDATE url SET state='LEASED', token=?, sent=0, attempts=attempts+1 WHERE crawl=? AND key=?",
                        (token, crawl, row["key"]))
            return con.execute("SELECT * FROM url WHERE crawl=? AND key=?", (crawl, row["key"])).fetchone()

    def pages(self, crawl: str) -> int:
        """Page addresses taken from the queue (in flight, answered or failed)."""
        return self.one("SELECT count(*) FROM url WHERE crawl=? AND kind='PAGE' AND state IN"
                        " ('LEASED','FETCHED','RENDER','DONE','FAILED') AND coalesce(outcome,'')<>'CARRIED'", crawl)[0]

    def _move(self, row: sqlite3.Row, to: str, fields: dict, frm: str) -> None:
        if not _RESULT.issuperset(fields):
            raise ValueError("unknown column")
        sets = "".join(f", {k}=?" for k in fields)
        with self.tx() as con:
            done = con.execute(f"UPDATE url SET state=?{sets} WHERE crawl=? AND key=? AND token=? AND state=?",
                               (to, *fields.values(), row["crawl"], row["key"], row["token"], frm)).rowcount
            if done != 1:
                raise LostLease(row["key"])
            if to in ("DONE", "FAILED"):
                self._finish(con, row["crawl"], row["key"])

    def note_robots(self, crawl: str, read: sqlite3.Row) -> None:
        """The robots.txt this crawl is going by, as received; a later reading is a row of its own. It is part of the
        crawl's evidence like a page."""
        with self.tx() as con:
            where = (crawl, read["origin"], read["fetched_at"])
            if con.execute("SELECT 1 FROM robots WHERE crawl=? AND origin=? AND fetched_at=?", where).fetchone():
                return
            sha = self.put(read["text"].encode()) if read["state"] == "READ" else None
            con.execute("INSERT INTO robots VALUES(?,?,?,?,?,?,?)",
                        (*where, read["url"], read["state"], read["status"], sha))
            row = con.execute("SELECT * FROM robots WHERE crawl=? AND origin=? AND fetched_at=?", where).fetchone()
            self._leaf(con, crawl, robots_key(row), robots_leaf(row))

    @staticmethod
    def _leaf(con: sqlite3.Connection, crawl: str, key: str, value: str) -> None:
        con.execute("UPDATE crawl SET last_done=last_done+1 WHERE id=?", (crawl,))
        con.execute("INSERT INTO leaf SELECT id, last_done, ?, ? FROM crawl WHERE id=?", (key, value, crawl))

    def _finish(self, con: sqlite3.Connection, crawl: str, key: str) -> None:
        row = con.execute("SELECT * FROM url WHERE crawl=? AND key=?", (crawl, key)).fetchone()
        self._leaf(con, crawl, key, leaf_of(row))
        con.execute("UPDATE url SET token=NULL WHERE crawl=? AND key=?", (crawl, key))

    def fetched(self, row: sqlite3.Row, body: bytes | None, **fields: object) -> None:
        """The answer and the state, in one commit. From here on the page is never requested again."""
        with self.tx():
            if body is not None:
                fields["raw_sha"] = self.put(body)
            self._move(row, "FETCHED", fields, "LEASED")

    def to_render(self, row: sqlite3.Row, **fields: object) -> None:
        with self.tx() as con:
            con.execute("UPDATE url SET read_attempts=0 WHERE crawl=? AND key=?", (row["crawl"], row["key"]))
            self._move(row, "RENDER", fields, "FETCHED")

    def template(self, crawl: str, name: str) -> sqlite3.Row:
        with self.tx() as con:
            con.execute("INSERT OR IGNORE INTO template(crawl, id) VALUES(?,?)", (crawl, name))
            return con.execute("SELECT * FROM template WHERE crawl=? AND id=?", (crawl, name)).fetchone()

    def judge(self, crawl: str, name: str, needed: bool, limited: bool) -> None:
        with self.tx() as con:
            con.execute("UPDATE template SET judged=judged+1, needed=needed+?, limited=limited+?"
                        " WHERE crawl=? AND id=?",
                        (int(needed), int(limited), crawl, name))

    def learn(self, crawl: str, name: str, parts: list[str]) -> None:
        """Counts what a page of this template is made of; what most of them have is the template's own."""
        with self.tx() as con:
            t = self.template(crawl, name)
            if t["seen"] >= TEMPLATE_PAGES:
                return
            count = json.loads(t["parts"])
            for part in parts:
                if part in count or len(count) < TEMPLATE_PARTS:
                    count[part] = count.get(part, 0) + 1
            con.execute("UPDATE template SET seen=seen+1, parts=? WHERE crawl=? AND id=?",
                        (json.dumps(count), crawl, name))

    def chosen(self, crawl: str, name: str) -> None:
        with self.tx() as con:
            con.execute("UPDATE template SET looks=looks+1 WHERE crawl=? AND id=?", (crawl, name))

    def asset(self, crawl: str, key: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM asset WHERE crawl=? AND key=?", crawl, key)

    def keep_asset(self, crawl: str, key: str, status: int, headers: str, body: bytes) -> None:
        with self.tx() as con:
            con.execute("INSERT OR REPLACE INTO asset VALUES(?,?,?,?,?)", (crawl, key, status, headers, self.put(body)))

    def done(self, row: sqlite3.Row, frm: str = "FETCHED", found: Iterable[Found] = (), max_urls: int = 1_000_000,
             **fields: object) -> None:
        with self.tx():
            self.add(row["crawl"], found, max_urls)
            self._move(row, "DONE", fields, frm)

    def failed(self, row: sqlite3.Row, reason: str, frm: str = "LEASED", **fields: object) -> None:
        self._move(row, "FAILED", {"reason": reason, **fields}, frm)

    def skipped(self, row: sqlite3.Row, reason: str) -> None:
        self._move(row, "SKIPPED", {"reason": reason}, "LEASED")

    def release(self, row: sqlite3.Row, wait: float = 0, counted: bool = True, url: str | None = None) -> None:
        """Back to the queue. ``counted=False``: nothing was sent, so the try does not count."""
        with self.tx() as con:
            done = con.execute(
                "UPDATE url SET state='QUEUED', token=NULL, not_before=?, attempts=attempts-?, url=coalesce(?, url)"
                " WHERE crawl=? AND key=? AND token=? AND state='LEASED'",
                (self.clock() + wait, 0 if counted else 1, url, row["crawl"], row["key"], row["token"])).rowcount
            if done != 1:
                raise LostLease(row["key"])

    def take_unread(self, crawl: str, state: str, busy: Iterable[str] = ()) -> sqlite3.Row | None:
        """A stored answer that still has to be read (or rendered). The try is counted first: an answer that kills
        its reader is met again after the restart, and must not kill every process that follows."""
        taken = set(busy)
        with self.tx() as con:
            for row in con.execute("SELECT key FROM url WHERE crawl=? AND state=? LIMIT ?",
                                   (crawl, state, len(taken) + 1)).fetchall():
                if row["key"] not in taken:
                    con.execute("UPDATE url SET read_attempts=read_attempts+1 WHERE crawl=? AND key=?",
                                (crawl, row["key"]))
                    return con.execute("SELECT * FROM url WHERE crawl=? AND key=?", (crawl, row["key"])).fetchone()
        return None

    def ask_again(self, crawl: str) -> int:
        """Pages taken over on the word of a sitemap that turned out not to tell the truth."""
        with self.tx() as con:
            con.execute("UPDATE crawl SET lastmod_trusted=0 WHERE id=?", (crawl,))
            return con.execute("UPDATE url SET state='QUEUED', outcome=NULL, attempts=0, read_attempts=0, forced=1"
                               " WHERE crawl=? AND outcome='CARRIED' AND state IN ('DONE','FETCHED','RENDER')",
                               (crawl,)).rowcount

    def recover(self) -> int:
        """At start, under the data directory's lock: every lease belongs to a process that is gone. A request that
        had been sent is the one thing that is asked for a second time, and it is counted."""
        with self.tx() as con:
            con.execute("UPDATE crawl SET repeated=repeated+(SELECT count(*) FROM url WHERE crawl=crawl.id"
                        " AND state='LEASED' AND sent=1)")
            return con.execute("UPDATE url SET state='QUEUED', token=NULL WHERE state='LEASED'").rowcount

    def next_due(self, crawl: str) -> float | None:
        return self.one("SELECT min(not_before) FROM url WHERE crawl=? AND state='QUEUED'", crawl)[0]

    def unfinished(self, crawl: str) -> dict[str, int]:
        """Rows by state, in one reading: counted one state after another, a row on the move would be missed."""
        return {r["state"]: r["n"] for r in self.all(
            "SELECT state, count(*) AS n FROM url WHERE crawl=? AND state IN ('QUEUED','LEASED','FETCHED','RENDER')"
            " GROUP BY state", crawl)}

    def count(self, crawl: str, state: str) -> int:
        return self.one("SELECT count(*) FROM url WHERE crawl=? AND state=?", crawl, state)[0]

    def row(self, crawl: str, key: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM url WHERE crawl=? AND key=?", crawl, key)

    # -------------------------------------------------------------------------------------------------- blobs

    def put(self, body: bytes) -> str:
        sha = hashlib.sha256(body).hexdigest()
        with self.tx() as con:
            if con.execute("SELECT 1 FROM blob WHERE sha=?", (sha,)).fetchone() is None:
                pages, free, size = (con.execute(f"PRAGMA {p}").fetchone()[0]
                                     for p in ("page_count", "freelist_count", "page_size"))
                if (pages - free) * size > self.max_bytes:
                    raise StorageFull("the tenant's storage cap is reached")
                con.execute("INSERT INTO blob VALUES(?,?,?)", (sha, len(body), zlib.compress(body, 6)))
        return sha

    def has(self, sha: str | None) -> bool:
        return sha is not None and self.one("SELECT 1 FROM blob WHERE sha=?", sha) is not None

    def get(self, sha: str) -> bytes:
        row = self.one("SELECT z FROM blob WHERE sha=?", sha)
        if row is None:
            raise NotFound("no such stored body")
        body = zlib.decompress(row["z"])
        if hashlib.sha256(body).hexdigest() != sha:
            raise RuntimeError("a stored body does not match its hash")
        return body
