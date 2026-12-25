"""One step of a crawl, and the loop that takes steps. The step picks work in this order: an answer that is stored but
not read, then a new address whose host is free. What a step learns is committed before the next request goes out."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import threading
import time
import zlib
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from arachne import urls, words
from arachne.config import Config, permission
from arachne.control import Control
from arachne.outbound import READABLE, Answer, Outbound
from arachne.readers import ReaderFailed
from arachne.renderer import Reach, Rendered, RenderFailed
from arachne.sitemaps import read_sitemap
from arachne.store import Found, LostLease, StorageFull, TenantStore, canonical
from arachne.urls import BadUrl, Url
from ledger import LedgerRecordError
from primitives import Killed, diff

HARD_MAX = 8                       # refusals in a row before the crawl leaves the host alone
SOFT_MAX = 100
READ_TRIES = 2
SAMPLES = 2                        # pages of a template that are rendered to find out whether it has to be
THIN = 200                         # characters of a page's own text; with less, and hardly a link of its own ...
OWN_LINKS = 3                      # ... a page with scripts is hollow: it may be waiting for them
LOOKS_FIRST, LOOKS_MAX, LOOK_ONE_IN = 2, 10, 20        # second looks per template: the first, at most, and the draw
JS_TEXT_RATIO = 0.5                # the certified threshold (seo-py primitives/render.py)
RETRY = ("TIMEOUT", "CONNECT_FAILED", "PROTOCOL_ERROR", "DNS_FAILED")
TRANSIENT_STATUS = (429, 500, 502, 503, 504)
SITEMAP_TYPES = (*READABLE, "application/gzip", "application/x-gzip", "application/octet-stream")
CARRY_DAYS = 30                    # a page is fetched at least this often, whatever its sitemap says
SAMPLE = 10                        # one in this many pages that a sitemap calls unchanged is looked at all the same
ENDED = ("REFUSED", "COMPLETE", "BUDGET", "KILLED", "HOST_REFUSING", "WAITING_LEDGER")


class Busy(RuntimeError):
    """Another process works in this data directory."""


class DataDir:
    """One crawling process per directory; everything found leased at the start then belonged to a dead one."""

    def __init__(self, path: Path):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.fd = os.open(path / ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self.fd)
            raise Busy(f"{path} is in use by another Arachne process") from None

    def close(self) -> None:
        os.close(self.fd)


def nothing(_: str) -> None:
    """The fault points of the crash tests do nothing in real use."""


class Crawl:
    """One crawl being worked on. ``read(url, body, headers)`` gives a stored page's extract, or None."""

    def __init__(self, store: TenantStore, door: Outbound, crawl: str, read: Callable, *,
                 evidence: object | None = None, renderer: object | None = None,
                 fault: Callable[[str], None] = nothing):
        self.store, self.door, self.id, self.read = store, door, crawl, read
        self.evidence, self.renderer, self.fault = evidence, renderer, fault
        row = store.crawl(crawl)
        if row["deleted"] is not None or row["texts_dropped"]:
            raise ValueError("pages of this crawl were deleted; start a new one")
        self.config = Config(**json.loads(row["config"]))
        self.hosts = json.loads(row["hosts"])
        self.seed = urls.parse(row["seed"])
        self.previous = row["previous"]
        self.permitted = permission(self.config, self.seed, self.hosts) is not None
        consent = self.config.own_site_consent
        self.own_site = consent is not None and urls.gate_key(consent["site"]) == self.seed.gate
        pace = self.config.agreed_pace
        self.pace = pace["delay_ms"] / 1000 if pace and urls.gate_key(pace["site"]) == self.seed.gate else None
        self.reading: set[str] = set()
        self.lock = threading.Lock()
        self.probed = self.rendering = False
        self.noted: dict[str, float] = {}              # origin -> the reading of its robots.txt that is on record
        self.turn = ""                 # the host asked last: the next look starts behind it

    # ---------------------------------------------------------------------------------------------------- start

    def start(self) -> None:
        """Before the first request; again after a stop, when limits were raised or a switch was lifted."""
        state = self.store.crawl(self.id)["state"]
        if state == "COMPLETE":
            return None
        if not self.permitted:
            return self._stop("REFUSED", "NO_BASIS")   # neither the owner's consent nor a recorded basis
        if self.evidence is not None:
            try:
                self.evidence.started(self.id)         # recorded first; if it cannot be, nothing is sent
            except LedgerRecordError:
                return self._stop("WAITING_LEDGER", "ledger")
        if state == "NEW":
            root = self.seed.url[:self.seed.url.index("/", 8)]
            self.door.control.forget_robots(root)      # each crawl reads the rules as they are now
            check = urls.parse(f"{root}/arachne-check-{self.id[1:17]}")
            with self.store.tx():
                self.store.add(self.id, [Found(check, kind="PROBE", found_by="probe"),
                                         Found(urls.parse(root + "/sitemap.xml"), kind="SITEMAP", found_by="sitemap")])
                self.store.set_state(self.id, "RUNNING")
        else:
            self.store.set_state(self.id, "RUNNING")

    # ----------------------------------------------------------------------------------------------------- step

    def step(self) -> float | None:
        """0: did something. More: nothing to do for that many seconds. None: this crawl has stopped or is complete."""
        with self.store.turns.working():
            return self._step()

    def _step(self) -> float | None:
        row = self.store.crawl(self.id)
        if not self.permitted:
            return self._stop("REFUSED", "NO_BASIS")
        if row["state"] in ENDED:                      # what is already here is still read; nothing more is asked for
            return 0.0 if row["state"] in ("BUDGET", "HOST_REFUSING") and self._work_on_stored(("FETCHED",)) else None
        try:
            self.door.control.check(tenant=self.store.tenant, crawl=self.id, host=self.seed.gate)
        except Killed as killed:
            return self._stop("KILLED", killed.code)
        for limit, used in (("max_seconds", row["seconds"]), ("max_wire_bytes", row["wire_bytes"])):
            if used >= getattr(self.config, limit):
                return self._stop("BUDGET", limit)
        try:
            if self._work_on_stored():
                return 0.0
            if self.store.crawl(self.id)["state"] in ENDED:
                return None                            # stopped by what was just worked on
            if self.evidence is not None and not self.evidence.may_go_on(self.id):
                return self._stop("WAITING_LEDGER", "ledger")
            return self._work_on_new()
        except LostLease:
            return 0.0
        except StorageFull:
            return self._stop("BUDGET", "storage")

    def _stop(self, state: str, why: str | None) -> None:
        self.store.set_state(self.id, state, why)

    def leave(self, why: str) -> None:
        """Ended from outside. What is stored stays; nothing more is asked for."""
        if self.store.crawl(self.id)["state"] not in ENDED:
            self._stop("KILLED", why)

    def end(self) -> str:
        """After the last step. A crawl that was stopped tells the ledger how far it came; if the ledger is away, those
        rows stay marked as not recorded until the crawl goes on."""
        if self.renderer is not None:
            self.renderer.leave(self.id)
        state = self.store.crawl(self.id)["state"]
        if self.evidence is not None and state in ("BUDGET", "HOST_REFUSING", "KILLED"):
            self.evidence.finish(self.id, state)
        return state

    def _work_on_stored(self, states: tuple[str, ...] = ("RENDER", "FETCHED")) -> bool:
        for state in states:
            work = self._render if state == "RENDER" else self._read
            with self.lock:
                if state == "RENDER" and self.rendering:
                    continue
                row = self.store.take_unread(self.id, state, self.reading)
                if row is None:
                    continue
                self.reading.add(row["key"])
                self.rendering = self.rendering or state == "RENDER"
            try:
                self.fault("before_read")
                work(row)
                self.fault("after_read")
                return True
            finally:
                with self.lock:
                    self.reading.discard(row["key"])
                    self.rendering = self.rendering and state != "RENDER"
        return False

    def _work_on_new(self) -> float | None:
        wait = 0.5
        for gate in [*self.store.gates(self.id, self.turn), *self.store.gates(self.id)]:
            if (ahead := self.door.reserve(gate, self._pace(gate))) > 0:
                wait = min(wait, ahead)
                continue
            row = self.store.claim(self.id, gate, self.config.max_pages if self._probed() else 0)
            if row is None:
                self.door.control.give_back(gate)
                continue
            self.turn = gate
            self.fault("claimed")
            self._fetch(row)
            return 0.0
        return self._nothing_to_take(wait)

    def _pace(self, gate: str) -> float | None:
        return self.pace if gate == self.seed.gate else None

    def _probed(self) -> bool:
        """Pages wait for the probe and the sitemaps: what the site answers to an address that cannot exist, and what it
        says has not changed, is known before they are judged."""
        self.probed = self.probed or self.store.one(
            "SELECT 1 FROM url WHERE crawl=? AND kind IN ('PROBE','SITEMAP')"
            " AND state IN ('QUEUED','LEASED','FETCHED') LIMIT 1",
            self.id) is None
        return self.probed

    def _nothing_to_take(self, wait: float) -> float | None:
        left = self.store.unfinished(self.id)
        if not left:
            return self._complete()
        if set(left) != {"QUEUED"}:
            return 0.05
        due = self.store.next_due(self.id) or 0.0
        if self.store.pages(self.id) >= self.config.max_pages and not self._other_than_pages():
            return self._stop("BUDGET", "max_pages")
        return max(0.005, min(wait, 0.5, max(0.0, due - self.store.clock()) or wait))

    def _other_than_pages(self) -> bool:
        return self.store.one("SELECT 1 FROM url WHERE crawl=? AND state='QUEUED' AND kind<>'PAGE' LIMIT 1",
                              self.id) is not None

    def _complete(self) -> None:
        with self.lock:
            if self.store.crawl(self.id)["state"] != "RUNNING":
                return None                            # another worker saw the end first
            self._settle_depths()
            if self.evidence is not None and not self.evidence.finish(self.id, "COMPLETE"):
                return self._stop("WAITING_LEDGER", "ledger")
            return self._stop("COMPLETE", None)

    def _settle_depths(self) -> None:
        """Clicks from the seed over all links read: a page can be found by a long way before the short one is. A
        redirect is no click. A page no click leads to has no depth."""
        pages = self.store.all("SELECT key, redirect_to, extract_sha, rendered_extract_sha FROM url WHERE crawl=?"
                               " AND kind='PAGE'", self.id)
        rows = {r["key"]: r for r in pages}
        depth, todo = {self.seed.key: 0}, deque([self.seed.key])
        while todo:
            key = todo.popleft()
            steps, cost = self._steps(rows[key])
            for to in steps:
                if to in rows and depth.get(to, 1 << 30) > depth[key] + cost:
                    depth[to] = depth[key] + cost
                    todo.append(to) if cost else todo.appendleft(to)
        with self.store.tx() as con:
            con.executemany("UPDATE url SET depth=? WHERE crawl=? AND key=?",
                            [(depth.get(key), self.id, key) for key in rows])

    def _steps(self, row: sqlite3.Row) -> tuple[set[str], int]:
        if row["redirect_to"]:
            hrefs, cost = [row["redirect_to"]], 0
        else:
            shas = {row["extract_sha"], row["rendered_extract_sha"]} - {None}
            hrefs, cost = [k["url"] for s in shas for k in json.loads(self.store.get(s))["links"]], 1
        keys = set()
        for href in hrefs:
            try:
                keys.add(urls.parse(href).key)
            except BadUrl:
                continue
        return keys, cost

    # ---------------------------------------------------------------------------------------------------- fetch

    def _count(self, row: sqlite3.Row | None = None) -> Callable[[str], bool]:
        def count(purpose: str) -> bool:
            key = row["key"] if row is not None and purpose != "robots" else None
            return self.store.count_request(self.id, purpose, self.config.max_requests, key)
        return count

    def _fetch(self, row: sqlite3.Row) -> None:
        kind, url = row["kind"], urls.parse(row["url"])
        before = self._before(row)
        if before is not None and self._may_carry(row, before, url):
            self.door.control.give_back(url.gate)
            return self._take_over(row, before, "CARRIED")
        validators = self._validators(before)
        got = self.door.get(
            url, tenant=self.store.tenant, crawl=self.id, count=self._count(row), purpose=kind.lower(), reserved=True,
            readable={"CHECK": ("no body is read",), "SITEMAP": SITEMAP_TYPES}.get(kind, READABLE),
            validators=validators, delay=self._pace(url.gate), ua="human" if kind == "LOOK" else "bot",
            max_bytes=self.config.sitemap_bytes if kind == "SITEMAP" else self.config.page_bytes)
        self.store.bump(self.id, "wire_bytes", got.wire_bytes)
        self._note_robots(url)
        self.fault("answered")
        if got.state == "OK" and got.status == 304 and validators:
            self._take_over(row, before, "NOT_MODIFIED", ms=got.ms, ttfb_ms=got.ttfb_ms, wire_bytes=got.wire_bytes)
        else:
            self._settle(row, url, got)
        self.fault("stored")

    def _note_robots(self, url: Url) -> None:
        read = self.door.control.robots(url.url[:url.url.index("/", 8)])
        if read is not None and self.noted.get(read["origin"]) != read["fetched_at"]:
            self.store.note_robots(self.id, read)
            self.noted[read["origin"]] = read["fetched_at"]

    # ------------------------------------------------------------------------------------------ what is unchanged

    def _before(self, row: sqlite3.Row) -> sqlite3.Row | None:
        """The same page in the crawl before, if its bytes are here."""
        if self.previous is None or row["kind"] != "PAGE":
            return None
        old = self.store.row(self.previous, row["key"])
        good = old is not None and old["state"] == "DONE" and old["status"] == 200 and self.store.has(old["raw_sha"])
        return old if good else None

    @staticmethod
    def _validators(before: sqlite3.Row | None) -> dict | None:
        if before is None:
            return None
        kept = json.loads(before["headers"])
        names = (("etag", "If-None-Match"), ("last-modified", "If-Modified-Since"))
        return {ask: kept[name] for name, ask in names if kept.get(name)} or None

    def _said_unchanged(self, row: sqlite3.Row, before: sqlite3.Row) -> bool:
        """The sitemap gives the date it gave last time, and that day was over when the page was fetched."""
        said = row["lastmod"] or ""
        try:
            day = datetime.fromisoformat(said.replace("Z", "+00:00"))
        except ValueError:
            return False
        end = (day if day.tzinfo else day.replace(tzinfo=UTC)).timestamp() + (86_400 if len(said) <= 10 else 0)
        fresh = self.store.clock() - before["fetched_at"] < CARRY_DAYS * 86_400
        return said == before["lastmod"] and end <= before["fetched_at"] and fresh

    def _may_carry(self, row: sqlite3.Row, before: sqlite3.Row, url: Url) -> bool:
        if row["forced"] or self.store.crawl(self.id)["lastmod_trusted"] == 0 or not self._said_unchanged(row, before):
            return False
        sampled = zlib.crc32((self.id + row["key"]).encode()) % SAMPLE == 0
        return not sampled and self.door.open_to_us(url) is True

    def _take_over(self, row: sqlite3.Row, before: sqlite3.Row, outcome: str, **facts: object) -> None:
        """The stored bytes stand for this crawl too, and are read again like any page: today's rules, today's links."""
        self.store.fetched(row, None, status=200, headers=before["headers"], raw_sha=before["raw_sha"],
                           fetched_at=before["fetched_at"], checked_at=self.store.clock(), outcome=outcome, **facts)

    def _hold_the_sitemap_to_its_word(self, row: sqlite3.Row, text_sha: str) -> None:
        """A page called unchanged was looked at. If its text is another, no page is taken over on that word."""
        before = self._before(row)
        if row["outcome"] == "FETCHED" and not row["forced"] and before is not None and before["text_sha"] != text_sha \
                and self._said_unchanged(row, before):
            self.store.ask_again(self.id)

    def _settle(self, row: sqlite3.Row, url: Url, got: Answer) -> None:
        """What this answer, or the lack of one, does to the row."""
        if got.state in ("WAIT", "KILLED"):
            sent = got.state == "KILLED" and got.ttfb_ms is not None
            return self.store.release(row, got.wait, counted=sent)
        if got.state == "BUDGET":
            self.store.release(row, counted=False)
            return self._stop("BUDGET", "max_requests")
        if got.state == "BLOCKED_BY_ROBOTS":
            return self.store.skipped(row, "ROBOTS")
        facts = {"status": got.status, "headers": json.dumps(got.headers, sort_keys=True), "ms": got.ms,
                 "ttfb_ms": got.ttfb_ms, "wire_bytes": got.wire_bytes}
        facts["fetched_at"] = facts["checked_at"] = self.store.clock()
        if got.state.startswith("ROBOTS_"):
            if self._host_is_ours(url):
                self.store.release(row, counted=False)
                return self._stop("HOST_REFUSING", got.state)
            return self.store.failed(row, got.state.removeprefix("ROBOTS_"))
        again = got.state in RETRY or got.status in TRANSIENT_STATUS
        if again and row["attempts"] < self.config.tries:
            self.store.release(row)
            return self._refusing(url)
        if got.state != "OK":
            self.store.failed(row, got.state, **facts)
            return self._refusing(url)
        target = self._target(url, got)
        if target is not None and target.key == row["key"] and target.url != row["url"] \
                and row["attempts"] < self.config.tries:
            return self.store.release(row, url=target.url)         # another spelling of itself: that one is asked for
        self.store.fetched(row, got.body if got.status != 304 else None, outcome="FETCHED",
                           redirect_to=target.url if target else got.redirect_to, **facts)

    def _host_is_ours(self, url: Url) -> bool:
        return url.gate == self.seed.gate

    def _refusing(self, url: Url) -> None:
        host = self.door.control.host(url.gate)
        if self._host_is_ours(url) and host and (host["hard"] >= HARD_MAX or host["strikes"] >= SOFT_MAX):
            self._stop("HOST_REFUSING", "back-off")

    @staticmethod
    def _target(url: Url, got: Answer) -> Url | None:
        if got.redirect_to is None:
            return None
        try:
            return urls.parse(got.redirect_to, url.url)
        except BadUrl:
            return None

    # ----------------------------------------------------------------------------------------------------- read

    def _read(self, row: sqlite3.Row) -> None:
        c = self.config
        if row["read_attempts"] > READ_TRIES:
            return self.store.failed(row, "READER_FAILED", frm="FETCHED")
        if row["kind"] == "LOOK" and (row["redirect_to"] is not None or row["raw_sha"] is None):
            return self._compare(row, None)
        if row["redirect_to"] is not None:
            return self.store.done(row, found=self._from_redirect(row), max_urls=c.max_urls)
        ok = row["status"] == 200 and row["raw_sha"] is not None
        if row["kind"] == "SITEMAP":
            return self._read_sitemap(row, self.store.get(row["raw_sha"]) if ok else None)
        if row["kind"] == "CHECK" or row["raw_sha"] is None:
            return self.store.done(row)
        try:
            extract = self.read(row["url"], self.store.get(row["raw_sha"]), json.loads(row["headers"]))
        except ReaderFailed:
            return None                                # still FETCHED; the try is counted
        if row["kind"] == "LOOK":
            return self._compare(row, extract)
        if extract is None:
            return self.store.done(row)
        if row["kind"] != "PROBE" and row["status"] == 200 and self._wants_render(row, extract):
            return None
        plain = self._not_needed(row, extract) if self.config.render and row["kind"] == "PAGE" else {}
        return self._settled(row, extract, {"extract_sha": self.store.put(canonical(extract)), **plain}, "FETCHED")

    def _settled(self, row: sqlite3.Row, extract: dict, facts: dict, frm: str) -> None:
        """The page as it will be reported: judged, its links queued, the row done."""
        c, text = self.config, extract["text"]
        sketch = words.sketch(text)
        facts = {"links": len(extract["links"])} | facts
        facts |= {"text_sha": extract["text_sha256"], "skeleton": words.skeleton(text), "sketch": json.dumps(sketch)}
        if row["kind"] == "PROBE":
            return self._read_probe(row, extract, sketch, facts)
        facts["soft_404"] = int(self._is_soft_404(row, extract, sketch))
        self._hold_the_sitemap_to_its_word(row, facts["text_sha"])
        found = [] if facts["soft_404"] or not 200 <= row["status"] < 300 else self._links(row, extract, sketch, facts)
        return self.store.done(row, frm, found + self._second_look(row, extract, facts), c.max_urls, **facts)

    # ------------------------------------------------------------------------------------------------- rendering

    def _wants_render(self, row: sqlite3.Row, extract: dict) -> bool:
        """Hands the page to the renderer, or not, by what is known of its template. Without scripts there is nothing
        a browser could add."""
        if not self.config.render or extract["scripts"] == 0:
            return False
        name = self._template(row, extract)
        with self.store.tx():
            texts, links = _parts(extract)
            self.store.learn(self.id, name, [*texts, *links])
            if self._template_is_plain(name, extract):
                return False
            self.store.to_render(row, extract_sha=self.store.put(canonical(extract)), template=name)
        return True

    @staticmethod
    def _template(row: sqlite3.Row, extract: dict) -> str:
        path = [p for p in urls.parse(row["url"]).path.split("/") if p]
        # the scripts belong to it: a page with one more than its sisters has to be looked at by itself
        form = [path[0] if len(path) > 1 else "", extract["skeleton"], extract["script_shape"]]
        return hashlib.sha256(canonical(form)).hexdigest()[:24]

    def _not_needed(self, row: sqlite3.Row, extract: dict) -> dict:
        """Not rendered, because its template's samples showed nothing more. If a sample lacked something we refused to
        load, that verdict is not worth more than the sample, and the page says so."""
        t = self.store.template(self.id, self._template(row, extract)) if extract["scripts"] else None
        limited = t is not None and t["limited"] > 0
        note = {"refused": [], "refused_total": 0, "content_may_be_missing": True, "basis": "SAMPLES"}
        return {"render": "NOT_NEEDED"} | ({"reach": json.dumps(note, sort_keys=True)} if limited else {})

    def _template_is_plain(self, name: str, raw: dict) -> bool:
        """Enough pages of it were rendered, and none showed more than its source did. A hollow page is rendered all the
        same: one with a full menu and an empty middle."""
        t = self.store.template(self.id, name)
        text, links = self._own(t, raw)
        return t["needed"] == 0 and t["judged"] >= SAMPLES and not (text < THIN and links < OWN_LINKS)

    @staticmethod
    def _own(t: sqlite3.Row, extract: dict) -> tuple[int, int]:
        """Characters and links of this page that most pages of its template do not have."""
        count = json.loads(t["parts"])

        def own(part: str) -> bool:
            return count.get(part, 0) * 2 <= max(t["seen"], 2)
        texts, links = _parts(extract)
        return sum(size for part, size in texts.items() if own(part)), sum(map(own, links))

    def _render(self, row: sqlite3.Row) -> None:
        """One page at a time: what a sample shows is known before the next page of its template is decided on."""
        raw = json.loads(self.store.get(row["extract_sha"]))
        if self._template_is_plain(row["template"], raw):
            return self._settled(row, raw, self._not_needed(row, raw), "RENDER")
        before = self._before(row)
        if row["outcome"] == "CARRIED" and before is not None and self.store.has(before["rendered_sha"]):
            return self._rendered(row, raw, self.store.get(before["rendered_sha"]), None,
                                  json.loads(before["reach"] or "null"))
        if row["read_attempts"] > READ_TRIES or self.renderer is None:
            return self._settled(row, raw, {"render": "FAILED"}, "RENDER")
        if self.store.crawl(self.id)["renders"] >= self.config.max_renders:
            return self._stop("BUDGET", "max_renders")
        self.store.bump(self.id, "renders", 1)
        started = self.renderer.started
        try:
            out = self._ask_browser(row, raw["script_hosts"])
        except Killed as killed:
            return self._stop("KILLED", killed.code)
        except RenderFailed as exc:                    # the row stays; after its last try it is settled without
            return self._stop("BUDGET", "max_requests") if str(exc) == "BUDGET" else None
        finally:
            self.store.bump(self.id, "browsers", self.renderer.started - started)
        return self._rendered(row, raw, out.html, out.wants_to_go, out.note())

    def _ask_browser(self, row: sqlite3.Row, named: list[str]) -> Rendered:
        """Every sub-request goes through the door, under this crawl's budget; a script is fetched once a crawl.
        ``named``: hosts that the HTML the server sent names as the source of a script."""
        spent = json.loads(self.store.crawl(self.id)["purposes"]).get("render_foreign", 0)
        reach = Reach(tuple(self.hosts), frozenset(named), frozenset(self.config.render_data_hosts),
                      frozenset(self.config.render_script_hosts), max(0, self.config.max_foreign_scripts - spent))

        def fetch(url: Url, extra: dict, script: bool, wait_s: float) -> Answer:
            kept = self.store.asset(self.id, url.key) if script else None
            if kept is not None:
                return Answer("OK", kept["status"], json.loads(kept["headers"]), self.store.get(kept["sha"]))
            got = self.door.get(url, tenant=self.store.tenant, crawl=self.id, count=self._count(),
                                purpose="render" if urls.in_scope(url, self.hosts) else "render_foreign",
                                readable=None, validators=extra, max_bytes=self.config.page_bytes, accept="*/*",
                                render=True, wait_s=wait_s, delay=self._pace(url.gate))
            self.store.bump(self.id, "wire_bytes", got.wire_bytes)
            self._note_robots(url)
            if got.state == "BUDGET":
                raise RenderFailed("BUDGET")
            if script and got.state == "OK" and got.redirect_to is None and got.status == 200:
                self.store.keep_asset(self.id, url.key, got.status, json.dumps(got.headers), got.body or b"")
            return got

        def guard() -> None:
            self.door.control.check(tenant=self.store.tenant, crawl=self.id, host=self.seed.gate, render=True)
        body, headers = self.store.get(row["raw_sha"]), json.loads(row["headers"])
        return self.renderer.render(row["url"], body, headers, fetch, guard, self.config.page_bytes,
                                    self.config.render_seconds, reach, self.id, self.config.render_isolation)

    def _rendered(self, row: sqlite3.Row, raw: dict, html: bytes, wants_to_go: str | None,
                  note: dict | None) -> None:
        headers = json.loads(row["headers"]) | {"content-type": "text/html; charset=utf-8"}
        try:
            seen = self.read(row["url"], html, headers)
        except ReaderFailed:
            return None
        if wants_to_go is not None:
            seen["links"].append({"url": wants_to_go, "text": "", "alt": "", "rel": "", "nofollow": False,
                                  "kind": "refresh", "place": "unknown"})
        needed = _only_rendered(raw, seen, self._own(self.store.template(self.id, row["template"]), raw)[0])
        with self.store.tx():
            self.store.judge(self.id, row["template"], needed, bool(note and note["content_may_be_missing"]))
            facts = {"links": len(seen["links"]), "render": "NEEDED_OK" if needed else "SAMPLED_SAME",
                     "rendered_sha": self.store.put(html), "rendered_extract_sha": self.store.put(canonical(seen)),
                     "reach": json.dumps(note, sort_keys=True) if note else None}
            self._settled(row, seen if needed else raw, facts, "RENDER")

    # ----------------------------------------------------------------------------------------------- second look

    def _second_look(self, row: sqlite3.Row, extract: dict, facts: dict) -> list[Found]:
        """The same page as a plain browser is served it: on the client's own site, with his consent on record. Not
        every page: of each template the first two met, then one in twenty, at most ten. Which ones is drawn from the
        crawl's random number, so a site cannot know."""
        if row["status"] != 200:
            return []
        name = facts["template"] = row["template"] or self._template(row, extract)
        with self.store.tx():                          # looked up and counted in one: never one too many
            if not self.own_site or not self._choose(row, self.store.template(self.id, name)):
                return []
            self.store.chosen(self.id, name)
        page = urls.parse(row["url"])
        return [Found(Url(page.url, page.key + "#look", page.host, page.gate), kind="LOOK", found_on=row["url"])]

    def _choose(self, row: sqlite3.Row, t: sqlite3.Row) -> bool:
        chosen = self.store.one("SELECT sum(looks) FROM template WHERE crawl=?", self.id)[0]
        drawn = zlib.crc32((self.id + "look" + row["key"]).encode()) % LOOK_ONE_IN == 0
        return chosen < self.config.second_look_pages and t["looks"] < LOOKS_MAX and (t["looks"] < LOOKS_FIRST or drawn)

    def _compare(self, row: sqlite3.Row, extract: dict | None) -> None:
        page = self.store.row(self.id, row["key"].removesuffix("#look"))
        told = {"state": "FAILED", "signals": [], "status": row["status"], "main_text": None}
        if page is not None and page["extract_sha"] and row["status"] not in TRANSIENT_STATUS:
            ours, theirs = (SimpleNamespace(state="OK", status=r["status"], final_url=r["redirect_to"])
                            for r in (page, row))
            source = json.loads(self.store.get(page["extract_sha"]))
            result = diff.access_diff(ours, theirs, source, extract)
            told |= {"state": "DIFFERENT" if result["signals"] else "SAME", "signals": result["signals"]}
            if extract is not None and row["status"] == page["status"]:
                told["main_text"] = words.main_text(source, extract)
        return self.store.done(row, second=json.dumps(told))

    def _read_probe(self, row: sqlite3.Row, extract: dict, sketch: list[str], facts: dict) -> None:
        with self.store.tx() as con:
            if row["status"] == 200:
                con.execute("UPDATE crawl SET soft_404=1, probe_sketch=? WHERE id=?",
                            (json.dumps({"title": extract["title"], "sketch": sketch}), self.id))
            self.store.done(row, **facts)

    def _is_soft_404(self, row: sqlite3.Row, extract: dict, sketch: list[str]) -> bool:
        """The page is what this site answers to an address that cannot exist."""
        probe = self.store.crawl(self.id)["probe_sketch"]
        if row["status"] != 200 or probe is None or row["key"] == self.seed.key:
            return False
        probe = json.loads(probe)
        return extract["title"] == probe["title"] and words.alike(sketch, probe["sketch"])

    def _from_redirect(self, row: sqlite3.Row) -> list[Found]:
        if row["kind"] == "PROBE":
            return []
        try:
            target = urls.parse(row["redirect_to"])
        except BadUrl:
            return []
        inside = urls.in_scope(target, self.hosts)
        if not inside and row["kind"] != "CHECK" and not self.config.check_external:
            return []
        return [Found(target, kind=row["kind"] if inside else "CHECK", depth=row["depth"], chain=row["chain"],
                      hops=row["hops"] + 1, found_on=row["url"], found_by="redirect",
                      skip="HOPS" if row["hops"] >= self.config.max_hops else None)]

    # ---------------------------------------------------------------------------------------------------- links

    def _links(self, row: sqlite3.Row, extract: dict, sketch: list[str], facts: dict) -> list[Found]:
        """Every address this page gives, with the reason for the ones that will not be asked for."""
        depth, out = (row["depth"] or 0) + 1, {}
        served = self._addresses_in_source(row, facts)

        def add(href: str, by: str, outside: bool, kind: str = "PAGE") -> None:
            try:
                url = urls.parse(href)
            except BadUrl:
                return
            inside = urls.in_scope(url, self.hosts)
            if url.key in out or not (inside or outside):
                return
            if not inside and served is not None and url.key not in served:
                skip = "SCRIPT_ONLY"                   # a page's script does not send us to other people's sites
            else:
                skip = None if not inside else "DEPTH" if depth > self.config.max_depth else \
                    "TRAP_REPEAT" if urls.repeats(url.path) else None
            out[url.key] = Found(url, kind=kind if inside else "CHECK", found_by=by, skip=skip, found_on=row["url"],
                                 depth=depth)

        for link in extract["links"]:
            add(link["url"], "link", self.config.check_external)
        for href in extract["canonicals"]:
            add(href, "canonical", True)
        for alternate in extract["hreflang"]:
            add(alternate["href"], "hreflang", True)
        for form in extract["forms"]:
            if form["check"]["state"] == "TO_CHECK":
                add(form["action"], "form", False, "CHECK")
        if self.config.check_assets:
            for href in [*extract["assets"], *(i["url"] for i in extract["images"])]:
                add(href, "asset", self.config.check_external, "CHECK")
        return self._without_traps(row, list(out.values()), sketch, facts["skeleton"])

    def _addresses_in_source(self, row: sqlite3.Row, facts: dict) -> set[str] | None:
        """Keys of all addresses the server's own HTML gives, when the page is read as rendered; None when it is not."""
        if facts.get("render") != "NEEDED_OK":
            return None
        raw = json.loads(self.store.get(row["extract_sha"]))
        hrefs = [*(k["url"] for k in raw["links"]), *raw["canonicals"], *(h["href"] for h in raw["hreflang"]),
                 *raw["assets"], *(i["url"] for i in raw["images"])]
        return {urls.parse(h).key for h in hrefs}

    def _line(self, row: sqlite3.Row) -> list[sqlite3.Row]:
        """This page and the three it was found through."""
        line = [row]
        while len(line) < 4 and line[-1]["found_on"]:
            up = self.store.row(self.id, urls.parse(line[-1]["found_on"]).key)
            if up is None:
                break
            line.append(up)
        return line

    def _without_traps(self, row: sqlite3.Row, found: list[Found], sketch: list[str], skeleton: str) -> list[Found]:
        """Marks what a site without end would have us ask for next.

        A catalogue is told from a trap by what else its pages do: they lead to pages of other patterns, or to pages
        known from elsewhere, because the set is finite. Pages that only ever lead to new ones of their own kind are a
        trap, whatever they are called and whatever they say. The other two rules find it sooner when the pages are also
        copies: of the page before, or word for word of many. Neither holds for a page that leads somewhere else."""
        line = self._line(row)
        kin, passed = {r["pattern"] for r in line}, {r["key"] for r in line}
        names = {f.url.key: urls.pattern(f.url.key) for f in found}
        known = {f.url.key for f in found if self.store.row(self.id, f.url.key) is not None}
        own = {k for k, name in names.items() if name in kin}
        new = {f.url.key for f in found if f.kind == "PAGE" and f.skip is None} - known
        others = bool(new - own)
        parent = line[1]["sketch"] if len(line) > 1 else None
        copy = not others and parent is not None and words.alike(sketch, json.loads(parent))
        chain = row["chain"] + 1 if copy else 0
        same = self.store.one("SELECT count(*) FROM url WHERE crawl=? AND skeleton=?", self.id, skeleton)[0]
        trap = None if others else "TRAP_CHAIN" if chain >= self.config.chain_max \
            else "TRAP_SAME" if same >= self.config.same_max else None
        if new & own and len(line) > 1:
            elsewhere = [f.url.key for f in found if f.kind == "PAGE" and f.url.key in known - passed]
            self.store.note_pattern(self.id, row["pattern"], others, elsewhere, self.config.pattern_samples)
        shut = self.store.closed(self.id)
        out = []
        for f in found:
            key, page = f.url.key, f.kind == "PAGE"
            left = trap or ("TRAP_PATTERN" if key in own and names[key] in shut else None)
            out.append(replace(f, chain=chain, bred=page and key in own, skip=f.skip or (left if page else None)))
        return out

    # ------------------------------------------------------------------------------------------------- sitemaps

    def _read_sitemap(self, row: sqlite3.Row, body: bytes | None) -> None:
        found = self._declared_sitemaps(row)
        if body is None:
            return self.store.done(row, found=found)
        result = read_sitemap(body, self.config.sitemap_bytes)
        room = self.config.max_sitemaps - self.store.one(
            "SELECT count(*) FROM url WHERE crawl=? AND kind='SITEMAP'", self.id)[0]
        for href in result.children[:max(0, room)]:
            found += self._one(href, row["url"], kind="SITEMAP", hops=row["hops"] + 1)
        for href, lastmod in result.pages:
            found += self._one(href, row["url"], in_sitemap=True, lastmod=lastmod)
        with self.store.tx():
            self.store.done(row, found=found, max_urls=self.config.max_urls, sitemap=json.dumps(result.facts()))

    def _declared_sitemaps(self, row: sqlite3.Row) -> list[Found]:
        rules = self.door.rules(self.seed.url[:self.seed.url.index("/", 8)])
        names = rules.sitemaps[:self.config.max_sitemaps] if rules and row["hops"] == 0 else ()
        return [f for href in names for f in self._one(href, None, kind="SITEMAP", hops=0, anywhere=True)]

    def _one(self, href: str, on: str | None, *, anywhere: bool = False, **kw: object) -> list[Found]:
        try:
            url = urls.parse(href, on)
        except BadUrl:
            return []
        if not anywhere and not urls.in_scope(url, self.hosts):
            return []
        return [Found(url, found_on=on, found_by="sitemap", **kw)]

    # ------------------------------------------------------------------------------------------------------ run

    def run(self, workers: int = 2) -> str:
        """Work until this crawl stops, with this many threads. The coordinator uses ``step`` instead."""
        self.start()
        failures: list[BaseException] = []

        def loop() -> None:
            try:
                while not failures and (wait := self.step()) is not None:
                    if wait:
                        time.sleep(wait)
            except BaseException as exc:               # one worker's defect ends the run, loudly
                failures.append(exc)

        threads = [threading.Thread(target=loop, name=f"arachne-{i}") for i in range(workers)]
        for t in threads:
            t.start()
        last = time.monotonic()
        while any(t.is_alive() for t in threads):
            threads[0].join(0.2) if threads[0].is_alive() else time.sleep(0.05)
            now = time.monotonic()
            self.store.bump(self.id, "seconds", now - last)
            last = now
        if failures:
            raise failures[0]
        return self.end()


def _parts(extract: dict) -> tuple[dict[str, int], set[str]]:
    """What a page is made of, for comparing it with its sisters: blocks of text with their length, and links."""
    def mark(kind: str, text: str) -> str:
        return kind + hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=6).hexdigest()
    return ({mark("t", b["text"]): len(b["text"]) for b in extract["blocks"]},
            {mark("l", k["url"]) for k in extract["links"]})


def _only_rendered(raw: dict, seen: dict, own: int) -> bool:
    """Something a search engine needs is on the page only after its scripts ran. ``own``: the characters of the source
    that are not its template's. Text counts when it is much, or more than the page had of its own."""
    texts = {b["text"] for b in raw["blocks"]}
    added = sum(len(b["text"]) for b in seen["blocks"] if b["text"] not in texts)
    if added >= THIN or (added >= 20 and added > own):
        return True

    def h1(e: dict) -> bool:
        return any(h["level"] == 1 and (h["text"] or h["alt"]) for h in e["headings"])

    def links(e: dict) -> set[str]:
        return {k["url"] for k in e["links"]}
    return (bool(seen["title"]) and seen["title"] != raw["title"] or h1(seen) and not h1(raw)
            or bool(set(seen["canonicals"]) - set(raw["canonicals"])) or bool(links(seen) - links(raw))
            or seen["jsonld_raw_count"] > raw["jsonld_raw_count"]
            or raw["text_length"] < JS_TEXT_RATIO * seen["text_length"])


def open_stores(data_dir: Path) -> tuple[DataDir, Control]:
    lock = DataDir(data_dir)
    control = Control(data_dir)
    control.recover()
    return lock, control
