"""Many sites of many tenants, crawled on their schedule by one pool of workers.

A site is due every so many seconds. Its crawl is taken up where it stood after any stop; the next one starts only when
the last has ended, and continues from the last complete one. Workers take single steps, never whole crawls: the tenant
served longest ago comes first, then its site served longest ago, so fifty slow sites of one client hold up nobody."""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from arachne import retention, urls
from arachne.config import Config, permission
from arachne.engine import Crawl, open_stores
from arachne.evidence import Evidence
from arachne.outbound import Outbound
from arachne.sender import Sender
from arachne.seo_client import SeoClient
from arachne.store import TENANT, NotFound, TenantStore
from ledger import LedgerRecordError

SITES_MAX = 60                     # per tenant: about fifty competitors and the client's own
PERIOD_MIN = 3600
PURGE_EVERY_S = 3600.0
SEND_EVERY_S = 2.0
AGAIN_S = 60.0                     # a crawl held up by the ledger or a switch is looked at again after this long
HELD = ("KILLED", "WAITING_LEDGER")


@dataclass
class Running:
    tenant: str
    site: str
    crawl: Crawl
    ready_at: float = 0.0
    served: int = 0
    steps: int = 0                 # workers inside a step now
    ended: bool = False


@dataclass
class Schedule:
    """The sites of one tenant."""

    store: TenantStore
    clock: Callable[[], float] = field(default=time.time)

    def add(self, seed: str, every_s: int, hosts: tuple[str, ...] = (), first_at: float | None = None,
            **config: object) -> str:
        if every_s < PERIOD_MIN:
            raise ValueError("a site is crawled at most once an hour")
        url, settings = urls.parse(seed), Config(**config)
        if permission(settings, url, [url.host, *hosts]) is None:
            raise ValueError("no consent of its owner and no recorded basis for that site: it is not crawled")
        settings = settings.as_dict()
        with self.store.tx() as con:
            if con.execute("SELECT count(*) FROM site").fetchone()[0] >= SITES_MAX:
                raise ValueError(f"a tenant has at most {SITES_MAX} sites")
            if con.execute("SELECT 1 FROM site WHERE id=?", (url.gate,)).fetchone():
                raise ValueError("that site is on the schedule already")
            con.execute("INSERT INTO site(id, seed, hosts, config, every_s, next_at) VALUES(?,?,?,?,?,?)",
                        (url.gate, url.url, json.dumps([url.host, *hosts]), json.dumps(settings, sort_keys=True),
                         every_s, self.clock() if first_at is None else first_at))
        return url.gate

    def remove(self, site: str) -> None:
        """Off the schedule. A crawl that is under way ends at its next step; what was stored stays."""
        with self.store.tx() as con:
            if con.execute("DELETE FROM site WHERE id=?", (site,)).rowcount != 1:
                raise NotFound(site)

    def sites(self) -> list[dict]:
        return [dict(r) for r in self.store.all("SELECT * FROM site ORDER BY next_at, id")]

    def begin(self, site: str) -> str | None:
        """The crawl to work on now: the one that was interrupted, or a new one if the site is due."""
        with self.store.tx() as con:
            row = con.execute("SELECT * FROM site WHERE id=?", (site,)).fetchone()
            if row is None or (row["running"] is None and row["next_at"] > self.clock()):
                return None
            if row["running"] is not None:
                return row["running"]
            hosts, config = json.loads(row["hosts"]), json.loads(row["config"])
            crawl = self.store.create_crawl(urls.parse(row["seed"]), hosts, config, row["last_complete"])
            con.execute("UPDATE site SET running=? WHERE id=?", (crawl, site))
            return crawl

    def ended(self, site: str, crawl: str, state: str) -> None:
        """The next time is counted from the last planned one; times that passed meanwhile are not caught up on."""
        with self.store.tx() as con:
            row = con.execute("SELECT * FROM site WHERE id=? AND running=?", (site, crawl)).fetchone()
            if row is None:
                return
            missed = max(0, int((self.clock() - row["next_at"]) // row["every_s"]))
            whole = state == "COMPLETE" or (state == "BUDGET" and row["last_complete"] is None)
            con.execute("UPDATE site SET running=NULL, next_at=next_at+every_s*?,"
                        " last_complete=coalesce(?, last_complete) WHERE id=?",
                        (missed + 1, crawl if whole else None, site))


class Coordinator:
    """``evidence(store) -> Evidence | None``: None is for local test sites only."""

    def __init__(self, data_dir: Path, door: Callable[..., Outbound], read: Callable,
                 evidence: Callable[[TenantStore], Evidence | None], renderer: object | None = None,
                 crawls_max: int = 20, retention_days: int = retention.DAYS,
                 drop_texts_after: int | None = None, send_to: SeoClient | None = None,
                 clock: Callable[[], float] = time.time):
        self.dir, self.read, self.evidence, self.renderer = Path(data_dir), read, evidence, renderer
        self.lock_file, self.control = open_stores(self.dir)
        self.door, self.crawls_max, self.clock = door(self.control), crawls_max, clock
        self.retention_days, self.next_purge = retention.checked(retention_days), 0.0
        self.drop_texts_after = retention.checked_crawls(drop_texts_after)
        self.lock, self.stop = threading.RLock(), threading.Event()
        self.schedules: dict[str, Schedule] = {}
        self.running: dict[tuple[str, str], Running] = {}
        self.held: dict[tuple[str, str], float] = {}
        self.turn = 0
        self.last_turn: dict[str, int] = {}
        self.failures: list[BaseException] = []
        self.sender = send_to and Sender(self.dir, send_to, self.control, stopping=self.stop.is_set)
        self.look_for_tenants()

    def look_for_tenants(self) -> None:
        for folder in sorted((self.dir / "tenants").glob("*")):
            if folder.name not in self.schedules and TENANT.fullmatch(folder.name):
                self.tenant(folder.name)

    def tenant(self, name: str) -> Schedule:
        with self.lock:
            if name not in self.schedules:
                store = TenantStore(self.dir, name, self.clock)
                store.recover()
                self.schedules[name] = Schedule(store, self.clock)
            return self.schedules[name]

    def close(self) -> None:
        if self.renderer is not None:
            self.renderer.close()
        for schedule in self.schedules.values():
            schedule.store.close()
        self.control.close()
        self.lock_file.close()

    # ------------------------------------------------------------------------------------------------- choosing

    def admit(self) -> None:
        """Starts what is due while there is room: one site of each tenant in turn."""
        self.look_for_tenants()
        with self.lock:
            due = [[(name, s["id"]) for s in schedule.sites() if self._is_due(name, s)]
                   for name, schedule in self.schedules.items()]
            for rank in range(max(map(len, due), default=0)):
                for key in [sites[rank] for sites in due if rank < len(sites)]:
                    if len(self.running) >= self.crawls_max:
                        return
                    self._begin(*key)

    def _is_due(self, tenant: str, site: dict) -> bool:
        key, now = (tenant, site["id"]), self.clock()
        return (site["running"] is not None or site["next_at"] <= now) and key not in self.running \
            and self.held.get(key, 0) <= now

    def _begin(self, tenant: str, site: str) -> None:
        schedule = self.schedules[tenant]
        crawl = schedule.begin(site)
        if crawl is None:
            return
        work = Crawl(schedule.store, self.door, crawl, self.read, evidence=self.evidence(schedule.store),
                     renderer=self.renderer)
        work.start()
        self.held.pop((tenant, site), None)
        self.running[tenant, site] = Running(tenant, site, work)

    def pick(self) -> Running | None:
        with self.lock:
            now = time.monotonic()
            ready = [r for r in self.running.values() if not r.ended and r.ready_at <= now]
            if not ready:
                return None
            chosen = min(ready, key=lambda r: (self.last_turn.get(r.tenant, 0), r.served))
            self.turn += 1
            self.last_turn[chosen.tenant] = chosen.served = self.turn
            chosen.steps += 1
            return chosen

    def step(self) -> bool:
        """One worker, one step of one crawl. False when nothing is ready."""
        chosen = self.pick()
        if chosen is None:
            return False
        wait = chosen.crawl.step()
        with self.lock:
            chosen.steps -= 1
            if wait is None:
                chosen.ended = True
            elif wait > 0:
                chosen.ready_at = time.monotonic() + wait
            last = chosen.ended and chosen.steps == 0
        if last:                                       # nobody else is in it and nobody can enter it again
            self._finish(chosen)
        return True

    def _finish(self, done: Running) -> None:
        key, state = (done.tenant, done.site), done.crawl.end()
        with self.lock:
            if state in HELD:
                self.held[key] = self.clock() + AGAIN_S    # the same crawl goes on when the hold is over
            else:
                self.schedules[done.tenant].ended(done.site, done.crawl.id, state)
            del self.running[key]

    def _drop_removed(self) -> None:
        with self.lock:
            for key, r in list(self.running.items()):
                if all(s["id"] != r.site for s in self.schedules[r.tenant].sites()):
                    r.crawl.leave("REMOVED_FROM_SCHEDULE")

    def send(self) -> bool:
        """The next step of each tenant's oldest finished crawl on its way to seo-py. False when none is due."""
        busy = False
        for schedule in list(self.schedules.values()):
            if not self.stop.is_set():
                evidence = self.evidence(schedule.store)
                self.sender.recorder = evidence and evidence.recorder
                busy = self.sender.step(schedule.store) or busy
        return busy

    def purge(self) -> None:
        """Once an hour. Without the ledger nothing is deleted, and it is tried again."""
        if self.clock() < self.next_purge:
            return
        self.next_purge = self.clock() + PURGE_EVERY_S
        retention.forget_old_robots(self.control, self.retention_days)
        for schedule in list(self.schedules.values()):
            evidence = self.evidence(schedule.store)
            if evidence is not None:
                with contextlib.suppress(LedgerRecordError):
                    retention.purge(schedule.store, evidence.recorder, self.retention_days)
                    retention.drop_unseen_texts(schedule.store, evidence.recorder, self.drop_texts_after)

    # -------------------------------------------------------------------------------------------------- running

    def work(self, workers: int = 4, until: Callable[[], bool] = lambda: False) -> None:
        """Runs until ``stop`` is set or ``until()`` says so. What is under way then is taken up at the next start."""
        def loop(step: Callable[[], bool] = self.step, pause: float = 0.02) -> None:
            try:
                while not self.stop.is_set():
                    if not step():
                        self.stop.wait(pause)
            except BaseException as exc:               # a defect stops it all, loudly; the crawls keep their place
                self.failures.append(exc)
                self.stop.set()

        threads = [threading.Thread(target=loop, name=f"arachne-{i}") for i in range(workers)]
        if self.sender is not None:                    # a thread of its own: no page waits for seo-py
            threads.append(threading.Thread(target=loop, args=(self.send, SEND_EVERY_S), name="arachne-sender"))
        self.admit()
        for t in threads:
            t.start()
        last = time.monotonic()
        while not self.stop.wait(0.1) and not until():
            self.admit()
            self._drop_removed()
            self.purge()
            now = time.monotonic()
            with self.lock:
                for r in self.running.values():
                    r.crawl.store.bump(r.crawl.id, "seconds", now - last)
            last = now
        self.stop.set()
        for t in threads:
            t.join()
        if self.failures:
            raise self.failures[0]
