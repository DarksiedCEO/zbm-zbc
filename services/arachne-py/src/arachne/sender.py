"""A finished crawl goes to seo-py, once: its summary, every record in numbered pieces, then "finish".

What is sent is packed first and kept until it has arrived, so that a repeated request is the same to the byte. Every
step begins by asking seo-py what it has of this crawl, and goes on from there: after a crash on either side, or an
answer that was lost, nothing is guessed. The requests' ids are made of the crawl, the try and the step.

Only a complete crawl of a client's own site is sent. A crawl of a competitor's site is not his, and seo-py would refuse
it. An upload for a client is opened by Andre, whose approval the crawler never holds: this module looks for it and
fills it. Sending is off until seo-py's address is given."""

from __future__ import annotations

import base64
import json
import sqlite3
import sys
import uuid
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from arachne import urls
from arachne.config import Config, permission
from arachne.control import Control
from arachne.reader import Reader
from arachne.record import Recorder, event_id
from arachne.seo_client import NoAnswer, Refusal, SeoClient
from arachne.store import TenantStore
from ledger import LedgerRecordError
from primitives import Killed

PIECE = 90_000                     # bytes, before base64: seo-py's limit
STREAMS = ("pages", "links", "robots")
TRIES = 6                          # uploads that were interrupted, before a person is asked
SOON, AGAIN, MUCH_LATER = 10.0, 60.0, 3600.0
STUCK = 86_400.0                   # so long without a step forward, and Andre hears of it
LOOK_AGAIN = frozenset({"CRAWL_OPEN", "CRAWL_NOT_FOUND", "CRAWL_NOT_OPEN", "CHUNK_SEQ", "REQUEST_ID_REUSED",
                        "ENTITY_VERSION_STALE", "TENANT_FINANCE_CLIENT_CHANGED"})    # the upload's state has the answer
ABOUT_THE_CRAWL = ("CRAWL_", "CHUNK_", "DOMAIN_")
OUR_OWN = ("KILLED_HERE", "STOPPING")
_NAMES = uuid.UUID("5b0f6c52-7f0e-5c55-9a43-3d0b8f8a2f11")
_FIT = "state='COMPLETE' AND urls_dropped=0 AND deleted IS NULL AND texts_dropped=0"

# code -> (what happened, what Andre can do)
WORDS = {
    "CRAWL_TOO_HEAVY": ("The site's crawl needs more memory or time to judge than the SEO service allows.",
                        "Nothing was judged. Ask the engineer to raise the limit or to crawl fewer pages."),
    "CRAWL_TOO_LARGE": ("The site has more pages than the SEO service takes in one crawl.",
                        "Nothing was judged. Ask the engineer to crawl fewer pages of it."),
    "CRAWL_TOO_OLD": ("The crawl is more than 30 days old, or its clock is wrong.", "Have the site crawled again."),
    "DOMAIN_NOT_AUTHORIZED": ("The site is not on this client's list at the SEO service.",
                              "Add the site to the client there, then send the crawl again."),
    "ANDRE_APPROVAL_REQUIRED": ("A client's crawl is only taken after you open the upload for it.",
                                "Open it in the dashboard with this crawl's summary. The rest happens by itself."),
    "COMPLIANCE_NOT_ACTIVATED": ("Compliance has not cleared this client.",
                                 "Clear the client at Compliance. The crawl is then sent by itself."),
    "TENANT_NOT_FOUND": ("The SEO service does not know this client.",
                         "Set the client up there. The crawl is then sent by itself."),
    "TENANT_FINANCE_CLIENT_UNBOUND": ("The SEO service does not know which Finance client this is.",
                                      "Bind the client there. The crawl is then sent by itself."),
    "STOPPED": ("Somebody stopped the upload at the SEO service.", "If that was a mistake, send the crawl again."),
    "INTERRUPTED_TOO_OFTEN": (f"The upload broke off {TRIES} times.",
                              "Ask the engineer to look at the SEO service, then send the crawl again."),
    "PAGES_DELETED": ("The crawl's pages were deleted before it could be sent.", "Have the site crawled again."),
    "NO_ANSWER": ("The SEO service has not answered for a day.",
                  "Ask the engineer to look at it. The crawl is kept and sent when it answers."),
}
KILLED = ("A stop switch is on at the SEO service.", "The crawl is kept and sent when the switch is lifted.")
CLOSED = ("The SEO service does not let the crawler in.",
          "Ask the engineer to check the crawler's access. The crawl is kept and sent when that works.")
STANDS = ("A crawl has not come through to the SEO service for a day.",
          "Ask the engineer to look at the code. The crawl is kept and sent when that works.")
OTHER = ("The SEO service did not take the crawl.", "Ask the engineer to look at the code.")


class Later(Exception):
    """Nothing was decided; the same crawl is looked at again after ``wait`` seconds."""

    def __init__(self, code: str, wait: float):
        super().__init__(code)
        self.code, self.wait = code, wait


class Closed(Later):
    """No crawl of this tenant would be taken now. The crawl waits, and a person hears of it."""


class Refused(Exception):
    """This crawl is not taken."""


def why_not(store: TenantStore, crawl: str) -> str | None:
    """Why this crawl is not one to send, or None."""
    row = store.crawl(crawl)
    config, hosts = Config(**json.loads(row["config"])), json.loads(row["hosts"])
    if permission(config, urls.parse(row["seed"]), hosts) not in ("OWN_SITE", "LOCAL_TEST"):
        return "NOT_THE_CLIENTS_SITE"
    if row["deleted"] is not None or row["texts_dropped"]:
        return "PAGES_DELETED"
    return None if row["state"] == "COMPLETE" and row["urls_dropped"] == 0 else "CRAWL_NOT_COMPLETE"


def pieces(records: Iterable[dict]) -> Iterator[bytes]:
    """The records as lines of one gzip stream without a date, cut to size."""
    pack, held = zlib.compressobj(6, zlib.DEFLATED, 31), bytearray()
    for record in records:
        held += pack.compress(json.dumps(record).encode() + b"\n")
        while len(held) >= PIECE:
            yield bytes(held[:PIECE])
            del held[:PIECE]
    held += pack.flush()
    for at in range(0, len(held), PIECE):
        yield bytes(held[at:at + PIECE])


@dataclass
class Sender:
    """Used by one thread at a time."""

    dir: Path
    client: SeoClient
    control: Control
    recorder: Recorder | None = None                       # None is for local test sites only
    stopping: Callable[[], bool] = lambda: False
    fault: Callable[[str], None] = lambda point: None      # the crash tests' hook

    # -------------------------------------------------------------------------------------------- what to send

    def queue(self, store: TenantStore) -> None:
        """Finds complete crawls that were never packed. The crawl table is the queue: nothing has to be remembered at
        the moment a crawl ends. Of a site met for the first time only the newest crawl goes, then every one after."""
        known = {r["crawl"]: r["created"] for r in store.all(
            "SELECT d.crawl, c.created FROM delivery d JOIN crawl c ON c.id=d.crawl")}
        sites: dict[str, list[sqlite3.Row]] = {}
        for row in store.all(f"SELECT id, seed, created FROM crawl WHERE {_FIT} ORDER BY created, id"):
            if why_not(store, row["id"]) is None:
                sites.setdefault(urls.parse(row["seed"]).gate, []).append(row)
        for rows in sites.values():
            first = min((r["created"] for r in rows if r["id"] in known), default=rows[-1]["created"])
            for row in rows:
                if row["id"] not in known and row["created"] >= first:
                    self.pack(store, row["id"])

    def pack(self, store: TenantStore, crawl: str) -> None:
        """Written piece by piece; the line in ``delivery`` comes last and says that all of them are there."""
        with store.tx() as con:
            con.execute("DELETE FROM parcel WHERE crawl=?", (crawl,))
        seq = 0
        with store.turns.working():                        # nothing is deleted while it is read
            reader = Reader(self.dir, store.tenant)
            try:
                for stream in STREAMS:
                    for data in pieces(getattr(reader, stream)(crawl)):
                        seq += 1
                        with store.tx() as con:
                            con.execute("INSERT INTO parcel VALUES(?,?,?,?)", (crawl, seq, stream, data))
                        self.fault("piece packed")
                summary = json.dumps(reader.summary(crawl))
            finally:
                reader.close()
            with store.tx() as con:
                con.execute("INSERT INTO delivery(crawl, state, pieces, summary, since) VALUES(?,'WAITING',?,?,?)"
                            " ON CONFLICT(crawl) DO UPDATE SET state='WAITING', pieces=excluded.pieces, upload=NULL,"
                            " summary=excluded.summary, since=excluded.since, code=NULL, next_at=0, tries=0,"
                            " stuck=NULL, attempt=attempt+1", (crawl, seq, summary, store.clock()))
        self.fault("packed")

    # ------------------------------------------------------------------------------------------------- sending

    def step(self, store: TenantStore) -> bool:
        """The oldest crawl of this tenant that waits, if its time has come: seo-py takes one at a time."""
        self._record_notices(store)
        self.queue(store)
        row = store.one("SELECT d.* FROM delivery d JOIN crawl c ON c.id=d.crawl WHERE d.state='WAITING'"
                        " ORDER BY c.created, c.id LIMIT 1")
        if row is None or 0 < row["next_at"] - store.clock() <= MUCH_LATER:    # further only if the clock was set back
            return False
        self.send(store, row["crawl"])
        return True

    def send(self, store: TenantStore, crawl: str) -> sqlite3.Row:
        """As far as it goes now, and what came of it. Once it has ended, nothing changes it any more."""
        if self.row(store, crawl)["state"] != "WAITING":
            return self.row(store, crawl)
        try:
            check = self._send(store, crawl)
        except Refused as refused:
            self._end(store, crawl, "REFUSED", str(refused))
        except Later as later:
            now = store.clock()
            stuck = None if later.code in OUR_OWN else self.row(store, crawl)["stuck"] or now
            with store.tx():
                self._set(store, crawl, code=later.code, next_at=now + later.wait, stuck=stuck)
                if isinstance(later, Closed) or stuck is not None and now - stuck >= STUCK:
                    self._tell(store, crawl, later.code, f"door {later.code}",
                               CLOSED if isinstance(later, Closed) else STANDS)
        else:
            self._end(store, crawl, "RECEIVED", None, check)
        self.fault("told")
        self._record_notices(store)
        return self.row(store, crawl)

    @staticmethod
    def row(store: TenantStore, crawl: str) -> sqlite3.Row | None:
        return store.one("SELECT * FROM delivery WHERE crawl=?", crawl)

    def _send(self, store: TenantStore, crawl: str) -> str | None:
        """The check that seo-py made of it. Raises Later or Refused."""
        mine = self.row(store, crawl)
        self._look_out(store, crawl)
        if store.one("SELECT count(*) FROM parcel WHERE crawl=?", crawl)[0] != mine["pieces"]:
            raise Refused("PAGES_DELETED")
        view = self._found(store, mine) or self._open(store, mine)
        if view["status"] == "received":
            return _check_of(view)
        upload = view["upload_id"]
        self._set(store, crawl, upload=upload)
        self.fault("opened")
        for part in store.all("SELECT seq, stream FROM parcel WHERE crawl=? AND seq>=? ORDER BY seq", crawl,
                              view["next_seq"]):
            self._look_out(store, crawl)
            data = store.one("SELECT data FROM parcel WHERE crawl=? AND seq=?", crawl, part["seq"])
            if data is None:
                raise Later("PAGES_DELETED", SOON)
            self._ask(store, f"/{upload}/pieces", {
                "request_id": _id(crawl, upload, part["seq"]), "seq": part["seq"], "stream": part["stream"],
                "data_b64": base64.b64encode(data["data"]).decode()})
            self._set(store, crawl, stuck=None)
            self.fault("piece sent")
        view = self._ask(store, f"/{upload}/finish", {"request_id": _id(crawl, upload, "finish")})
        self.fault("finished")
        if view["status"] != "received":
            raise Later("NO_ANSWER", SOON)
        return _check_of(view)

    def _found(self, store: TenantStore, mine: sqlite3.Row) -> dict | None:
        """What seo-py has of this crawl already: the upload to go on with, or None when a new one is needed."""
        views = [v for v in self._ask(store) if v["crawl_id"] == mine["crawl"]]
        for view in views:
            if view["status"] == "received":
                return view
        for view in views:
            if view["status"] == "finishing":
                raise Later("FINISHING", SOON)
            if view["status"] == "open":                   # ours, or one that Andre opened and nobody has begun to fill
                if view["upload_id"] == mine["upload"] or view["next_seq"] == 1:
                    return view
                raise Later("CRAWL_OPEN", AGAIN)
        before = next((v for v in views if v["upload_id"] == mine["upload"]), None)
        if before is not None and before["status"] == "ended":
            raise Refused(before.get("reason") or "STOPPED")
        if mine["upload"] is not None:                     # interrupted, or seo-py no longer knows it
            self._try_anew(store, mine)
        return None

    def _open(self, store: TenantStore, mine: sqlite3.Row) -> dict:
        crawl = mine["crawl"]
        attempt = self.row(store, crawl)["attempt"]
        try:
            view = self._ask(store, "", {"request_id": _id(crawl, "open", attempt),
                                         "summary": json.loads(mine["summary"])})
        except Later as later:
            if later.code == "REQUEST_ID_REUSED":          # this data directory was put back to an older state
                self._try_anew(store, mine)
            raise
        self.fault("open answered")
        if view["status"] not in ("open", "received"):     # opened before a crash, and gone since
            self._try_anew(store, mine)
            raise Later("INTERRUPTED", SOON)
        self._set(store, crawl, stuck=None)
        return view

    def _try_anew(self, store: TenantStore, mine: sqlite3.Row) -> None:
        if mine["tries"] + 1 >= TRIES:
            raise Refused("INTERRUPTED_TOO_OFTEN")
        self._set(store, mine["crawl"], upload=None, attempt=mine["attempt"] + 1, tries=mine["tries"] + 1)

    def _look_out(self, store: TenantStore, crawl: str) -> None:
        if self.stopping():
            raise Later("STOPPING", 0)
        try:
            self.control.check(tenant=store.tenant, crawl=crawl)
        except Killed:
            raise Later("KILLED_HERE", AGAIN) from None

    def _ask(self, store: TenantStore, path: str | None = None, body: dict | None = None):
        """One request, and what its answer means for this crawl."""
        try:
            got = self.client.uploads(store.tenant) if body is None else self.client.post(store.tenant, path, body)
        except NoAnswer:
            raise Later("NO_ANSWER", AGAIN) from None
        except Refusal as no:
            if no.status == 429:
                raise Later(no.code, MUCH_LATER) from None
            if no.status >= 500 or no.code in LOOK_AGAIN:
                raise Later(no.code, AGAIN) from None
            if no.code.startswith(ABOUT_THE_CRAWL) or no.status in (400, 413, 422):
                raise Refused(no.code) from None
            raise Closed(no.code, MUCH_LATER) from None
        return got

    # -------------------------------------------------------------------------------------------- keeping books

    @staticmethod
    def _set(store: TenantStore, crawl: str, **values: object) -> None:
        with store.tx() as con:
            con.execute(f"UPDATE delivery SET {', '.join(f'{k}=?' for k in values)} WHERE crawl=?",
                        (*values.values(), crawl))

    def _end(self, store: TenantStore, crawl: str, state: str, code: str | None, check: str | None = None) -> None:
        """The end and the word to Andre are one commit; the packed copy goes with it."""
        with store.tx() as con:
            self._set(store, crawl, state=state, code=code, check_id=check, summary=None, ended=store.clock())
            con.execute("DELETE FROM parcel WHERE crawl=?", (crawl,))
            if state == "RECEIVED":                        # the door is open: closed again, it is told again
                con.execute("UPDATE notice SET key='was '||key||' '||rowid WHERE key LIKE 'door %'")
            if code is not None:
                attempt = self.row(store, crawl)["attempt"]
                self._tell(store, crawl, code, f"crawl {crawl} {attempt}", OTHER)

    def _tell(self, store: TenantStore, crawl: str, code: str, key: str, words: tuple[str, str]) -> None:
        """Once for each cause: a closed door is one cause for all crawls behind it, until one has gone through."""
        happened, do = WORDS.get(code, KILLED if code.startswith("KILLED_") else words)
        text = f"{happened} {do}"
        with store.tx() as con:
            new = con.execute("INSERT OR IGNORE INTO notice(key, at, crawl, code, text) VALUES(?,?,?,?,?)",
                              (key, store.clock(), crawl, code, text)).rowcount
        if new:
            print(f"for Andre, client {store.tenant}: {text} [{code}]", file=sys.stderr, flush=True)

    def _record_notices(self, store: TenantStore) -> None:
        """On the evidence ledger too. Without it they wait here, and are recorded when it is back."""
        if self.recorder is None:
            return
        for n in store.all("SELECT * FROM notice WHERE recorded=0 ORDER BY at"):
            told = {"crawl_id": n["crawl"], "code": n["code"], "text": n["text"], "at": n["at"]}
            try:
                self.recorder.record(event_id("notice", told), "crawl_not_sent", "arachne", n["crawl"], told,
                                     f"[{n['code']}] {n['text']}")
            except LedgerRecordError:
                return
            with store.tx() as con:
                con.execute("UPDATE notice SET recorded=1 WHERE key=?", (n["key"],))


def _id(*parts: object) -> str:
    """The same step of the same try has the same request id, on every machine and after every crash."""
    return str(uuid.uuid5(_NAMES, "\n".join(map(str, parts))))


def _check_of(view: dict) -> str | None:
    return (view.get("received") or {}).get("check_id")
