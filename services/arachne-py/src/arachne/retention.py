"""Old pages are deleted: so many days after the last crawl of a site, everything read from it goes, in all its crawls.

What stays is what the evidence ledger's roots were made of: the hash of every row, the batches, and the crawl's own
line with its counts. The ledger is told first, in counts and one digest over the deleted bodies; if it cannot be told,
nothing is deleted. Run it only under the data directory's lock."""

from __future__ import annotations

import hashlib
import json

from arachne import urls
from arachne.control import Control
from arachne.record import Recorder, event_id
from arachne.store import TenantStore

DAYS = 90
DAY = 86_400
_LAST = ("SELECT max(c.created, coalesce(c.finished, 0),"
         " coalesce((SELECT max(checked_at) FROM url WHERE crawl=c.id), 0),"
         " coalesce((SELECT max(fetched_at) FROM robots WHERE crawl=c.id), 0)) FROM crawl c WHERE c.id=?")
_COLUMNS = ("raw_sha", "rendered_sha", "extract_sha", "rendered_extract_sha")
_USED = " UNION ".join([*(f"SELECT {c} FROM url WHERE {c} IS NOT NULL" for c in _COLUMNS),
                        "SELECT sha FROM robots WHERE sha IS NOT NULL", "SELECT sha FROM asset"])


def checked(days: int) -> int:
    if type(days) is not int or not 1 <= days <= 3650:
        raise ValueError("retention must be a whole number of days from 1 to 3650")
    return days


def _due(store: TenantStore, days: int) -> dict[str, list[str]]:
    """site -> its crawls that still hold pages, for sites not crawled for ``days``."""
    sites: dict[str, list[str]] = {}
    for row in store.all("SELECT id, seed FROM crawl WHERE deleted IS NULL ORDER BY created, id"):
        sites.setdefault(urls.parse(row["seed"]).gate, []).append(row["id"])
    before = store.clock() - days * DAY
    running = {r["running"] for r in store.all("SELECT running FROM site WHERE running IS NOT NULL")}
    return {site: crawls for site, crawls in sites.items()
            if not running & set(crawls) and max(store.one(_LAST, c)[0] for c in crawls) < before}


def purge(store: TenantStore, recorder: Recorder, days: int = DAYS) -> list[dict]:
    """Deletes what is due and returns what was told to the ledger. Raises LedgerRecordError when that was not possible;
    the site it was about is then untouched."""
    return [_delete(store, recorder, site, crawls, days) for site, crawls in _due(store, checked(days)).items()]


def _delete(store: TenantStore, recorder: Recorder, site: str, crawls: list[str], days: int) -> dict:
    with store.tx() as con:
        marks = ",".join("?" * len(crawls))
        rows = con.execute(f"SELECT count(*) FROM url WHERE crawl IN ({marks})", crawls).fetchone()[0]
        for table in ("url", "robots", "asset", "template", "pattern", "echo"):
            con.execute(f"DELETE FROM {table} WHERE crawl IN ({marks})", crawls)
        gone = con.execute(f"SELECT sha, size FROM blob WHERE sha NOT IN ({_USED}) ORDER BY sha").fetchall()
        told = {"site_sha256": hashlib.sha256(site.encode()).hexdigest(), "crawls": crawls, "rows": rows,
                "bodies": len(gone), "bytes": sum(r["size"] for r in gone), "days": days,
                "bodies_digest": hashlib.sha256("".join(r["sha"] for r in gone).encode()).hexdigest()}
        con.executemany("DELETE FROM blob WHERE sha=?", [(r["sha"],) for r in gone])
        for leaf in con.execute(f"SELECT crawl, seq, key FROM leaf WHERE crawl IN ({marks})", crawls).fetchall():
            con.execute("UPDATE leaf SET key=? WHERE crawl=? AND seq=?",
                        (hashlib.sha256(leaf["key"].encode()).hexdigest(), leaf["crawl"], leaf["seq"]))
        now = store.clock()
        con.execute(f"UPDATE crawl SET deleted=?, probe_sketch=NULL WHERE id IN ({marks})", (now, *crawls))
        con.execute("INSERT INTO deletion VALUES(?,?,?,?,?,?,?)",
                    (now, told["site_sha256"], len(crawls), rows, told["bodies"], told["bytes"], told["bodies_digest"]))
        summary = f"{rows} rows and {told['bodies']} bodies of {len(crawls)} crawls deleted after {days} days"
        # inside the transaction: refused by the ledger, everything above is undone
        recorder.record(event_id("pagesdeleted", told), "pages_deleted", "arachne", crawls[-1], told, summary)
    store.one("PRAGMA wal_checkpoint(TRUNCATE)")
    return json.loads(json.dumps(told))


def forget_old_robots(control: Control, days: int = DAYS) -> None:
    """The shared copies of robots.txt files, which are read again after an hour anyway."""
    with control.tx() as con:
        con.execute("DELETE FROM robots WHERE fetched_at<?", (control.clock() - checked(days) * DAY,))
