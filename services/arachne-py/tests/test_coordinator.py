import json
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import pytest

import seo_rig
from arachne import coordinator
from arachne.coordinator import Coordinator
from arachne.outbound import Loopback, Outbound
from arachne.readers import Reader as PageReader
from arachne.seo_client import SeoClient
from arachne.store import NotFound
from arachne.record import Recorder
from test_engine import link, prose
from test_evidence import Ledger

NAMES = [f"s{i}.test" for i in range(6)]
HOUR = 3600


@pytest.fixture
def pool(tmp_path, site):
    now = [1_000_000.0]
    made, reader = [], PageReader()

    def make(evidence=lambda store: None, **kw):
        local = Loopback(dict.fromkeys(NAMES, site.port))

        def door(control):
            return Outbound(control, min_delay=0, timeout_s=2, backoff=0.01, loopback=local)
        c = Coordinator(tmp_path / "data", door, reader, evidence, clock=lambda: now[0] + time.monotonic(), **kw)
        made.append(c)
        return c
    for n in NAMES:
        for i in range(8):
            site[n, f"/{i or ''}"] = prose(f"{n}{i}") + link(*(f"/{k}" for k in range(1, 8)))
    make.now = now
    yield make
    for c in made:
        c.close()
    reader.close()


def idle(c):
    return lambda: not c.running and all(s["next_at"] > c.clock() and s["running"] is None
                                         for q in c.schedules.values() for s in q.sites())


def asked(site):
    return Counter(h for h, p, _, _ in site.seen if p.strip("/").isdecimal() or p == "/")


def test_every_due_site_of_every_tenant_is_crawled_once_and_not_before_it_is_due(pool, site):
    c = pool()
    for i, name in enumerate(NAMES):
        c.tenant("acme" if i % 2 else "zeta").add(f"http://{name}/", HOUR)
    c.tenant("acme").add("http://later.test/", HOUR, first_at=c.clock() + 999)
    c.work(3, until=lambda: not c.running)
    assert asked(site) == dict.fromkeys(NAMES, 8)
    sites = {s["id"]: s for q in c.schedules.values() for s in q.sites()}
    assert sites["later.test"]["last_complete"] is None
    assert all(sites[n]["last_complete"] and sites[n]["running"] is None for n in NAMES)


def test_the_second_time_continues_from_the_first_and_missed_times_are_not_made_up_for(pool, site):
    c = pool()
    q = c.tenant("acme")
    q.add(f"http://{NAMES[0]}/", HOUR)
    c.work(2, until=idle(c))
    first, planned = q.sites()[0]["last_complete"], q.sites()[0]["next_at"]
    pool.now[0] += 5.5 * HOUR
    c.stop.clear()
    c.work(2, until=idle(c))
    again = q.sites()[0]
    assert q.store.crawl(again["last_complete"])["previous"] == first
    assert asked(site)[NAMES[0]] == 16, "once, not five times"
    assert again["next_at"] == planned + 5 * HOUR > c.clock()


def test_a_client_with_many_sites_does_not_hold_up_one_with_a_single_site(pool):
    c = pool(crawls_max=6)
    for name in NAMES[:5]:
        c.tenant("big").add(f"http://{name}/", HOUR)
    c.tenant("small").add(f"http://{NAMES[5]}/", HOUR)
    c.admit()
    turns = []
    for _ in range(12):
        r = c.pick()
        turns.append(r.tenant)
        r.steps -= 1
    assert turns == ["big", "small"] * 6
    served = Counter()
    for _ in range(20):
        r = c.pick()
        served[r.site] += 1
        r.steps -= 1
    assert served[NAMES[5]] == 10 and all(served[n] == 2 for n in NAMES[:5])


def test_room_is_shared_between_tenants_when_there_is_not_enough(pool):
    c = pool(crawls_max=2)
    for name in NAMES[:5]:
        c.tenant("big").add(f"http://{name}/", HOUR)
    c.tenant("small").add(f"http://{NAMES[5]}/", HOUR)
    c.admit()
    assert {t for t, _ in c.running} == {"big", "small"}


def test_a_ledger_that_is_away_holds_the_crawl_and_the_same_one_goes_on(pool, site, monkeypatch):
    from arachne.evidence import Evidence
    monkeypatch.setattr(coordinator, "AGAIN_S", 0.2)
    book = Ledger()
    book.down = True
    c = pool(evidence=lambda store: Evidence(store, Recorder(book)))
    q = c.tenant("acme")
    q.add(f"http://{NAMES[0]}/", HOUR)
    end = time.monotonic() + 1
    c.work(1, until=lambda: time.monotonic() > end)
    held = q.sites()[0]["running"]
    assert held and site.seen == []
    book.down = False
    c.stop.clear()
    c.work(1, until=idle(c))
    assert q.sites()[0]["last_complete"] == held and asked(site)[NAMES[0]] == 8


def test_one_site_that_refuses_does_not_stop_the_others(pool, site):
    c = pool()
    site[NAMES[0], "/robots.txt"] = (503, {}, "")
    for name in NAMES[:3]:
        c.tenant("acme").add(f"http://{name}/", HOUR)
    c.work(2, until=idle(c))
    rows = {s["id"]: s for s in c.tenant("acme").sites()}
    assert rows[NAMES[0]]["last_complete"] is None and asked(site) == {NAMES[1]: 8, NAMES[2]: 8}


def test_a_site_taken_off_the_schedule_is_left(pool, site):
    c = pool()
    q = c.tenant("acme")
    q.add(f"http://{NAMES[0]}/", HOUR)
    site[NAMES[0], "/"] = lambda h: (time.sleep(1), "x" + link("/1"))[1]
    c.admit()
    crawl = q.sites()[0]["running"]
    q.remove(NAMES[0])
    c.work(1, until=lambda: not c.running)
    assert q.store.crawl(crawl)["stopped_by"] == "REMOVED_FROM_SCHEDULE" and asked(site)[NAMES[0]] <= 1
    with pytest.raises(NotFound):
        q.remove(NAMES[0])


def test_what_a_schedule_refuses(pool, monkeypatch):
    monkeypatch.setattr(coordinator, "SITES_MAX", 2)
    q = pool().tenant("acme")
    with pytest.raises(ValueError):
        q.add("http://a.test/", 60)
    with pytest.raises(ValueError):
        q.add("http://a.test/", HOUR, max_pages=0)
    q.add("http://a.test/", HOUR)
    with pytest.raises(ValueError):
        q.add("https://www.a.test/x", HOUR)
    q.add("http://b.test/", HOUR)
    with pytest.raises(ValueError):
        q.add("http://c.test/", HOUR)


VICTIM = """
import json, sys
sys.path[:0] = json.loads(sys.argv[1])
from pathlib import Path
from arachne.coordinator import Coordinator
from arachne.outbound import Loopback, Outbound
from arachne.readers import Reader
sites = json.loads(sys.argv[3])
door = lambda control: Outbound(control, min_delay=0, timeout_s=2, backoff=0.01, loopback=Loopback(sites))
Coordinator(Path(sys.argv[2]), door, Reader(), lambda store: None).work(3)
"""


def test_a_coordinator_that_is_killed_takes_every_crawl_up_where_it_stood(tmp_path, site):
    src, data = str(Path(__file__).resolve().parents[1] / "src"), tmp_path / "data"
    sites = dict.fromkeys(NAMES, site.port)

    def make():
        return Coordinator(data, lambda control: Outbound(control, min_delay=0, timeout_s=2, backoff=0.01,
                                                          loopback=Loopback(sites)), reader, lambda store: None)
    for n in NAMES:
        for i in range(8):
            site[n, f"/{i or ''}"] = prose(f"{n}{i}") + link(*(f"/{k}" for k in range(1, 8)))
    reader = PageReader()
    first = make()
    for i, n in enumerate(NAMES):
        first.tenant("acme" if i % 2 else "zeta").add(f"http://{n}/", HOUR)
    first.close()
    child = subprocess.Popen([sys.executable, "-B", "-c", VICTIM, json.dumps([src]), str(data), json.dumps(sites)])
    end = time.monotonic() + 60
    while sum(asked(site).values()) < 20 and time.monotonic() < end:
        time.sleep(0.005)
    child.kill()
    child.wait()
    second = make()
    second.work(3, until=lambda: not second.running)
    repeated = sum(q.store.one("SELECT sum(repeated) FROM crawl")[0] for q in second.schedules.values())
    counts = asked(site)
    assert set(counts) == set(NAMES) and sum(counts.values()) <= 48 + repeated and repeated <= 3
    assert all(s["last_complete"] for q in second.schedules.values() for s in q.sites())
    second.close()
    reader.close()


def test_a_finished_crawl_goes_to_the_seo_service_and_no_page_waits_for_it(pool, site, tmp_path):
    seo = seo_rig.StandIn(tmp_path)
    seo.domains, crawled = NAMES[:2], threading.Event()
    wire = seo_rig.Wire(seo)
    wire.broken = lambda step, nth: None if crawled.wait(30) else "lost"
    c = pool(send_to=SeoClient(wire.url, seo_rig.TOKEN, seo_rig.AGENT))
    for name in NAMES[:2]:
        c.tenant("acme").add(f"http://{name}/", HOUR)

    def until():
        if idle(c)():
            crawled.set()                                  # seo-py had not answered once until here
        return sum(u["status"] == "received" for u in seo.uploads.values()) == 2
    c.work(2, until=until)
    done = {s["last_complete"] for s in c.schedules["acme"].sites()}
    assert {u["crawl_id"] for u in seo.uploads.values()} == done and len(seo.uploads) == 2
    wire.close()
    seo.close()


def test_nothing_is_sent_unless_an_address_is_given(pool, site):
    c = pool()
    c.tenant("acme").add(f"http://{NAMES[0]}/", HOUR)
    c.work(2, until=idle(c))
    assert c.sender is None and c.schedules["acme"].store.all("SELECT * FROM delivery") == []
