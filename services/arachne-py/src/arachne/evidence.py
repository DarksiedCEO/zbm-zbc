"""The evidence ledger, without a call per page. Every finished row leaves a hash in an append-only table; each batch
of hashes becomes one root, chained to the root before, and only the root goes to the ledger. Changing, removing or
reordering a stored page afterwards no longer gives the recorded root."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time

from arachne.record import Recorder, event_id
from arachne.store import TenantStore, leaf_of, robots_key, robots_leaf
from ledger import LedgerRecordError

BATCH = 500
OPEN_MAX = 2                       # batches the ledger does not have yet, before the crawl waits for it
RETRY_S = 5.0
GENESIS = "0" * 64
ACTOR = "arachne"
_LEAVES = "SELECT hash FROM leaf WHERE crawl=? AND seq BETWEEN ? AND ? ORDER BY seq"
_ROWS = ("SELECT u.*, (SELECT hash FROM leaf l WHERE l.crawl=u.crawl AND l.key=u.key ORDER BY seq DESC LIMIT 1)"
         " AS recorded FROM url u WHERE u.crawl=? AND u.state IN ('DONE','FAILED')")


def root_of(leaves: list[str], previous: str) -> str:
    """Merkle root (leaf and node hashes told apart by a prefix), bound to the root before it."""
    level = [hashlib.sha256(b"\0" + bytes.fromhex(x)).digest() for x in leaves]
    while len(level) > 1:
        pairs = [level[i:i + 2] for i in range(0, len(level), 2)]
        level = [hashlib.sha256(b"\1" + b"".join(p)).digest() if len(p) == 2 else p[0] for p in pairs]
    return hashlib.sha256(b"\2" + bytes.fromhex(previous) + (level[0] if level else b"")).hexdigest()


class Evidence:
    def __init__(self, store: TenantStore, recorder: Recorder, batch: int = BATCH):
        self.store, self.recorder, self.batch = store, recorder, batch
        self.lock, self.next_try = threading.Lock(), 0.0

    def started(self, crawl: str) -> None:
        """Raises LedgerRecordError when it is not recorded; the caller then sends nothing. Limits raised or a consent
        added later make another record, because the configuration is part of the identity."""
        row = self.store.crawl(crawl)
        told = {"crawl_id": crawl, "seed_sha256": hashlib.sha256(row["seed"].encode()).hexdigest(),
                "config_sha256": hashlib.sha256(row["config"].encode()).hexdigest(), "previous": row["previous"],
                "agreements": {k: json.loads(row["config"]).get(k) for k in ("own_site_consent", "site_basis",
                                                                              "agreed_pace")}}
        self.recorder.record(event_id("crawlstart", told), "crawl_started", ACTOR, crawl, told,
                             f"crawl {crawl} started")

    def may_go_on(self, crawl: str) -> bool:
        """Closes full batches, tells the ledger, and says whether more may be fetched."""
        with self.lock:
            while self._waiting(crawl) >= self.batch:
                self._close(crawl, self.batch)
            self._send(crawl)
            return len(self._open(crawl)) <= OPEN_MAX

    def finish(self, crawl: str, state: str) -> bool:
        """The rest of the pages, then the end of the crawl. True when the ledger has all of it."""
        with self.lock:
            while (left := self._waiting(crawl)) > 0:
                self._close(crawl, min(left, self.batch))
            self.next_try = 0.0
            self._send(crawl)
            if self._open(crawl):
                return False
            row, last = self.store.crawl(crawl), self._last(crawl)
            told = {"crawl_id": crawl, "state": state, "last_root": last["root"] if last else GENESIS,
                    "rows": last["last"] if last else 0, "requests": row["requests"]}
            summary = f"crawl {crawl} {state.lower()}: {told['rows']} rows, {row['requests']} requests"
            try:
                self.recorder.record(event_id("crawlend", told), "crawl_finished", ACTOR, crawl, told, summary)
            except LedgerRecordError:
                return False
            return True

    def _last(self, crawl: str) -> sqlite3.Row | None:
        return self.store.one("SELECT * FROM batch WHERE crawl=? ORDER BY no DESC LIMIT 1", crawl)

    def _open(self, crawl: str) -> list[sqlite3.Row]:
        return self.store.all("SELECT * FROM batch WHERE crawl=? AND anchored=0 ORDER BY no", crawl)

    def _waiting(self, crawl: str) -> int:
        last = self._last(crawl)
        return self.store.crawl(crawl)["last_done"] - (last["last"] if last else 0)

    def _close(self, crawl: str, size: int) -> None:
        last = self._last(crawl)
        no, first, before = (last["no"] + 1, last["last"] + 1, last["root"]) if last else (1, 1, GENESIS)
        leaves = [r["hash"] for r in self.store.all(_LEAVES, crawl, first, first + size - 1)]
        with self.store.tx() as con:
            con.execute("INSERT INTO batch VALUES(?,?,?,?,?,?,0)",
                        (crawl, no, first, first + size - 1, root_of(leaves, before), before))

    def _send(self, crawl: str) -> None:
        if time.monotonic() < self.next_try:
            return
        for b in self._open(crawl):
            told = {k: b[k] for k in ("crawl", "no", "first", "last", "root", "previous_root")}
            try:
                self.recorder.record(event_id("crawlbatch", crawl, b["no"]), "crawl_batch", ACTOR, crawl, told,
                                     f"crawl {crawl} rows {b['first']} to {b['last']}: root {b['root']}")
            except LedgerRecordError:
                self.next_try = time.monotonic() + RETRY_S
                return
            with self.store.tx() as con:
                con.execute("UPDATE batch SET anchored=1 WHERE crawl=? AND no=?", (crawl, b["no"]))


def problems(store: TenantStore, crawl: str) -> list[str]:
    """What no longer agrees with the roots kept here: an empty list, or one line per fault. That these are the roots
    the ledger holds is for the ledger's reader to compare."""
    out, before, end = [], GENESIS, 0
    for b in store.all("SELECT * FROM batch WHERE crawl=? ORDER BY no", crawl):
        leaves = [r["hash"] for r in store.all(_LEAVES, crawl, b["first"], b["last"])]
        whole = b["first"] == end + 1 and len(leaves) == b["last"] - end and b["previous_root"] == before
        if not whole or root_of(leaves, before) != b["root"]:
            out.append(f"batch {b['no']}: the stored rows do not give its root")
        before, end = b["root"], b["last"]
    rows, shas = store.all(_ROWS, crawl), set()
    for row in rows:
        shas |= {row[c] for c in ("raw_sha", "rendered_sha", "extract_sha", "rendered_extract_sha")} - {None}
        if row["recorded"] != leaf_of(row):
            out.append(f"{row['key']}: the row was changed")
    for row in store.all("SELECT * FROM robots WHERE crawl=?", crawl):
        shas |= {row["sha"]} - {None}
        told = store.one("SELECT hash FROM leaf WHERE crawl=? AND key=?", crawl, robots_key(row))
        if told is None or told["hash"] != robots_leaf(row):
            out.append(f"{robots_key(row)}: the row was changed")
    for group in store.all("SELECT DISTINCT digest FROM dropped"):
        listed = "".join(r["sha"] for r in store.all("SELECT sha FROM dropped WHERE digest=? ORDER BY sha",
                                                     group["digest"]))
        if hashlib.sha256(listed.encode()).hexdigest() != group["digest"]:
            out.append(f"dropped texts {group['digest']}: the list was changed")
    dropped = {r["sha"] for r in store.all("SELECT sha FROM dropped")}
    for sha in sorted(shas):
        if sha in dropped and not store.has(sha):
            continue                                   # told to the ledger as texts_dropped, under this digest
        try:
            store.get(sha)
        except Exception as exc:                       # missing, unreadable or altered: one kind of fault here
            out.append(f"body {sha}: {type(exc).__name__}")
    return out
