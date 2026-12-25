"""Pages go when their time is over; hashes, roots and counts stay."""

import json
import time

import pytest

from arachne import coordinator
from arachne.config import Config
from arachne.coordinator import Coordinator, Schedule
from arachne.engine import Crawl
from arachne.evidence import Evidence
from arachne.reader import Deleted, Reader
from arachne.retention import DAY, forget_old_robots, purge
from arachne.store import TenantStore
from arachne.urls import parse
from arachne.record import Recorder
from ledger import LedgerRecordError
from test_engine import HOME, link, prose
from test_evidence import Ledger

SECRET = "zanzibarquartz"


@pytest.fixture
def old(rig, site, tmp_path):
    """Two crawls of one site and one of another that shares a page with it, all on the ledger."""
    book, now = Ledger(), [2_000_000_000.0]
    began = time.monotonic()
    rig.store.clock = rig.control.clock = lambda: now[0] + time.monotonic() - began
    site["/robots.txt"] = f"User-agent: *\n# {SECRET}\n"
    site["/"] = link("/a", f"/{SECRET}")
    site["/a"] = site["other.test", "/"] = prose(1)
    site[f"/{SECRET}"] = f"<title>{SECRET}</title>"

    def crawl(seed=HOME + "/", hosts=("shop.test",), previous=None):
        c = rig.new(seed, hosts, previous)
        assert rig.crawl(c, evidence=Evidence(rig.store, Recorder(book), 3)).run() == "COMPLETE"
        return c
    first = crawl()
    return rig.store, book, now, [first, crawl(previous=first), crawl("http://other.test/", ("other.test",))]


def on_disk(tmp_path, text):
    return any(text.encode() in f.read_bytes() for f in (tmp_path / "data").rglob("crawl.db*"))


def test_after_its_time_a_site_is_gone_and_its_hashes_still_give_the_roots(old, tmp_path):
    store, book, now, (first, second, other) = old
    assert purge(store, Recorder(book)) == []
    now[0] += 89 * DAY
    assert purge(store, Recorder(book)) == [] and on_disk(tmp_path, SECRET)
    with store.tx() as con:
        con.execute("UPDATE crawl SET finished=? WHERE id=?", (now[0], other))
    now[0] += 2 * DAY
    told, = purge(store, Recorder(book))
    assert told["crawls"] == [first, second] and told["rows"] == 10 and told["bodies"] > 3 and told["bytes"] > 0
    assert book.of("pages_deleted") == [told] and SECRET not in json.dumps(told) and "shop.test" not in json.dumps(told)
    assert not on_disk(tmp_path, SECRET), "overwritten, in the file and in its log"
    reader = Reader(tmp_path / "data", "acme")
    assert reader.verify(first) == reader.verify(second) == reader.verify(other) == []
    assert reader.raw(other, "http://other.test/") == prose(1).encode(), "a body another site still needs stays"
    summary = reader.summary(second)
    assert summary["pages_deleted_at"] and summary["pages"] is None and summary["records"] is None
    assert summary["last_root"] == book.of("crawl_finished")[1]["last_root"] and summary["requests"] > 3
    for ask in (reader.pages, reader.links, reader.changes, reader.robots):
        with pytest.raises(Deleted):
            list(ask(second))
    with pytest.raises(Deleted):
        reader.links_feed(second)
    reader.close()
    assert purge(store, Recorder(book)) == [], "once"


def test_one_late_crawl_keeps_the_whole_site(old):
    store, book, now, (_, second, _) = old
    now[0] += 91 * DAY
    with store.tx() as con:
        con.execute("UPDATE crawl SET finished=? WHERE id=?", (now[0] - DAY, second))
    assert [t["crawls"] for t in purge(store, Recorder(book))] == [[old[3][2]]]


def test_a_site_under_way_is_not_touched(old):
    store, book, now, (first, _, other) = old
    Schedule(store, store.clock).add(HOME + "/", 3600)
    with store.tx() as con:
        con.execute("UPDATE site SET running=?", (first,))
    now[0] += 200 * DAY
    assert [t["crawls"] for t in purge(store, Recorder(book))] == [[other]]


def test_no_ledger_no_deletion(old, tmp_path):
    store, book, now, _ = old
    now[0] += 91 * DAY
    book.down = True
    with pytest.raises(LedgerRecordError):
        purge(store, Recorder(book))
    assert on_disk(tmp_path, SECRET) and store.one("SELECT count(*) FROM crawl WHERE deleted IS NOT NULL")[0] == 0
    book.down = False
    assert len(purge(store, Recorder(book))) == 2


def test_the_next_crawl_starts_afresh_and_claims_no_changes(old, rig, tmp_path):
    store, book, now, (_, second, _) = old
    now[0] += 91 * DAY
    purge(store, Recorder(book))
    third = store.create_crawl(parse(HOME + "/"), ["shop.test"], Config().as_dict(), second)
    assert store.crawl(third)["previous"] is None
    with pytest.raises(ValueError):
        Crawl(store, rig.door, second, None)


def test_deleted_pages_make_room_under_the_storage_cap(old):
    store, book, now, _ = old
    blob = bytes(range(256)) * 40
    store.max_bytes = store.one("PRAGMA page_count")[0] * store.one("PRAGMA page_size")[0] - 1
    now[0] += 91 * DAY
    purge(store, Recorder(book))
    assert store.put(blob)


@pytest.mark.parametrize("days", [0, -1, 1.5, True, 3651])
def test_what_is_no_retention_time(old, days):
    with pytest.raises(ValueError):
        purge(old[0], Recorder(old[1]), days)


def test_shared_copies_of_robots_files_go_too(old, rig):
    now = old[2]
    now[0] += 91 * DAY
    forget_old_robots(rig.control)
    assert rig.control.robots(HOME) is None


def test_the_schedule_does_it_by_itself(tmp_path, monkeypatch):
    seen, book = [], Ledger()
    monkeypatch.setattr(coordinator.retention, "purge", lambda store, recorder, days: seen.append((store.tenant, days)))
    now = [1e9]
    c = Coordinator(tmp_path, lambda control: None, None, lambda s: Evidence(s, Recorder(book)), retention_days=30,
                    clock=lambda: now[0])
    c.tenant("acme")
    c.purge()
    c.purge()
    now[0] += 3601
    c.purge()
    assert seen == [("acme", 30)] * 2
    c.close()


def test_a_tenant_that_was_never_crawled_has_nothing_to_delete(tmp_path):
    store = TenantStore(tmp_path, "acme")
    assert purge(store, Recorder(Ledger())) == []
    store.close()
