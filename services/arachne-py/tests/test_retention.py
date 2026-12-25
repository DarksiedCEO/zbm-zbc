"""Pages go when their time is over; hashes, roots and counts stay."""

import json
import threading
import time

import pytest

from arachne import coordinator
from arachne.config import Config
from arachne.coordinator import Coordinator, Schedule
from arachne.engine import Crawl
from arachne.evidence import Evidence
from arachne.reader import Deleted, Reader
from arachne.retention import DAY, drop_unseen_texts, forget_old_robots, purge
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


def on_disk(tmp_path, what):
    what = what.encode() if isinstance(what, str) else what
    return any(what in f.read_bytes() for f in (tmp_path / "data").rglob("crawl.db*"))


def packed(store, crawl, url):
    """The page as it lies on the disk: compressed, so its words would not be found there."""
    return store.one("SELECT z FROM blob WHERE sha=?", store.row(crawl, url)["raw_sha"])["z"]


def test_after_its_time_a_site_is_gone_and_its_hashes_still_give_the_roots(old, tmp_path):
    store, book, now, (first, second, other) = old
    assert purge(store, Recorder(book)) == []
    now[0] += 89 * DAY
    page = packed(store, first, f"{HOME}/{SECRET}")
    with store.tx() as con:                            # what the site answers to an address that cannot exist
        con.execute("UPDATE crawl SET probe_sketch=? WHERE id=?", (SECRET, first))
    assert purge(store, Recorder(book)) == [] and on_disk(tmp_path, SECRET) and on_disk(tmp_path, page)
    with store.tx() as con:
        con.execute("UPDATE crawl SET finished=? WHERE id=?", (now[0], other))
    now[0] += 2 * DAY
    told, = purge(store, Recorder(book))
    assert told["crawls"] == [first, second] and told["rows"] == 10 and told["bodies"] > 3 and told["bytes"] > 0
    assert book.of("pages_deleted") == [told] and SECRET not in json.dumps(told) and "shop.test" not in json.dumps(told)
    assert not on_disk(tmp_path, SECRET) and not on_disk(tmp_path, page), "overwritten, in the file and in its log"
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


# ------------------------------------------------------------------------------- texts not seen for some crawls

@pytest.fixture
def weekly(rig, site, tmp_path):
    """Four complete crawls. /gone holds the secret in the first only; /a never changes; / changes every time."""
    book, crawls = Ledger(), []

    def crawl(**config):
        previous = crawls[-1] if crawls else None
        c = rig.new(previous=previous, **config)
        crawls.append(c)
        return rig.crawl(c, evidence=Evidence(rig.store, Recorder(book))).run()
    site["/a"], site["/gone"] = prose(1), f"<title>{SECRET}</title>" + prose(2)
    for n in range(4):
        site["/"] = f"<h1>week {n}</h1>" + link("/a", *(["/gone"] if n == 0 else []))
        assert crawl() == "COMPLETE"
    return rig.store, book, crawls, crawl


def test_a_text_unseen_for_the_last_crawls_goes_and_one_still_seen_stays(weekly, tmp_path):
    store, book, crawls, _ = weekly
    assert drop_unseen_texts(store, Recorder(book), None) == [] == drop_unseen_texts(store, Recorder(book), 4)
    page = packed(store, crawls[0], HOME + "/gone")
    assert on_disk(tmp_path, page)
    told, = drop_unseen_texts(store, Recorder(book), 2)
    assert told["crawls"] == [crawls[1], crawls[0]] and book.of("texts_dropped") == [told]
    assert not on_disk(tmp_path, page) and "shop.test" not in json.dumps(told)
    reader = Reader(tmp_path / "data", "acme")
    assert all(reader.verify(c) == [] for c in crawls)
    old = reader.page(crawls[0], HOME + "/gone")
    assert old["text_dropped"] and old["extract"] is None and old["raw_sha256"] and not old["absence_judgeable"]
    same = reader.page(crawls[0], HOME + "/a")
    assert not same["text_dropped"] and same["extract"]["words"] == 60 and reader.raw(crawls[0], HOME + "/a")
    for ask in (lambda: reader.raw(crawls[0], HOME + "/gone"), lambda: list(reader.links(crawls[0])),
                lambda: reader.links_feed(crawls[0])):
        with pytest.raises(Deleted):
            ask()
    changes = {c["url"].removeprefix(HOME): c["change"] for c in reader.changes(crawls[2])}
    assert changes == {"/": "UNSEEN", "/a": "UNCHANGED"}
    assert {c["change"] for c in reader.changes(crawls[3])} == {"CHANGED", "UNCHANGED"}
    assert reader.summary(crawls[0])["texts_dropped"] == 2 and reader.summary(crawls[0])["records"]["links"] is None
    assert reader.summary(crawls[3])["texts_dropped"] == 0
    reader.close()
    assert drop_unseen_texts(store, Recorder(book), 2) == [], "once"


def test_crawls_that_did_not_finish_do_not_count_as_having_looked(weekly):
    store, book, crawls, crawl = weekly
    for _ in range(3):
        assert crawl(max_pages=1) == "BUDGET"
    told, = drop_unseen_texts(store, Recorder(book), 3)
    assert told["crawls"] == [crawls[0]]


def test_a_dropped_text_that_comes_back_is_stored_again(weekly, site, tmp_path):
    store, book, crawls, crawl = weekly
    drop_unseen_texts(store, Recorder(book), 2)
    site["/"] = link("/gone")
    assert crawl() == "COMPLETE"
    reader = Reader(tmp_path / "data", "acme")
    assert SECRET in reader.page(crawls[-1], HOME + "/gone")["extract"]["title"] and reader.verify(crawls[-1]) == []
    reader.close()


def test_no_ledger_no_drop_and_a_forged_list_is_found_out(weekly, tmp_path):
    store, book, crawls, _ = weekly
    page, book.down = packed(store, crawls[0], HOME + "/gone"), True
    with pytest.raises(LedgerRecordError):
        drop_unseen_texts(store, Recorder(book), 2)
    assert on_disk(tmp_path, page) and store.has(store.row(crawls[0], HOME + "/gone")["raw_sha"])
    assert store.crawl(crawls[0])["texts_dropped"] == 0
    book.down = False
    drop_unseen_texts(store, Recorder(book), 2)
    kept = store.row(crawls[3], HOME + "/a")["raw_sha"]
    with store.tx() as con:                            # someone removes a text and excuses it with the list
        con.execute("DELETE FROM blob WHERE sha=?", (kept,))
        con.execute("INSERT INTO dropped SELECT digest, ? FROM dropped LIMIT 1", (kept,))
    reader = Reader(tmp_path / "data", "acme")
    assert any("the list was changed" in fault for fault in reader.verify(crawls[3]))
    reader.close()


def test_a_crawl_that_lost_texts_is_not_taken_up_again_and_not_built_on(weekly, rig, site):
    store, book, crawls, _ = weekly
    drop_unseen_texts(store, Recorder(book), 2)
    with pytest.raises(ValueError):
        Crawl(store, rig.door, crawls[0], None)
    tag = {"ETag": '"1"'}
    site["/gone"] = lambda h: (304, {}, "") if h.headers.get("If-None-Match") else (200, tag, "back again")
    with store.tx() as con:                            # the old answer had a validator, and its text is gone
        con.execute("UPDATE url SET headers=? WHERE crawl=? AND key=?", (json.dumps({"etag": '"1"'}), crawls[0],
                                                                         HOME + "/gone"))
    site["/"] = link("/a", "/gone")
    again = rig.new(previous=crawls[0])
    assert rig.crawl(again).run() == "COMPLETE" and rig.rows(again)["/gone"]["outcome"] == "FETCHED"


@pytest.mark.parametrize("crawls", [0, 1, True, 2.0, 1001])
def test_what_is_no_number_of_crawls(old, crawls):
    with pytest.raises(ValueError):
        drop_unseen_texts(old[0], Recorder(old[1]), crawls)


def test_a_deletion_waits_for_the_steps_under_way_and_no_new_one_begins_meanwhile(old):
    """A step stores a body and refers to it in a later commit; the deletion must not fall between the two."""
    store, book, now, _ = old
    now[0] += 91 * DAY
    done, stored = [], threading.Event()

    def step():
        with store.turns.working():
            sha = store.put(b"a body nobody refers to yet")
            stored.set()
            while not store.turns.alone_wanted:
                time.sleep(0.001)
            later.start()
            time.sleep(0.05)
            done.append(("first", store.has(sha)))

    def next_step():
        with store.turns.working():
            done.append(("next", store.one("SELECT count(*) FROM deletion")[0]))
    first, later = threading.Thread(target=step), threading.Thread(target=next_step)
    first.start()
    stored.wait()
    purge(store, Recorder(book))
    first.join()
    later.join()
    assert done == [("first", True), ("next", 2)]


def test_every_step_of_a_crawl_takes_its_turn(rig, site):
    site["/"] = "x"
    c = rig.crawl(rig.new())
    seen = []
    c._step = lambda: seen.append(rig.store.turns.working_now)
    c.step()
    assert seen == [1] and rig.store.turns.working_now == 0
