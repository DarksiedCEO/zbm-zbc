import zlib

import pytest

from arachne import evidence
from arachne.evidence import Evidence, root_of
from arachne.reader import Reader
from arachne.record import Recorder
from arachne.store import leaf_of
from ledger import LedgerNotRecorded
from test_engine import small_site


class Ledger:
    """Keeps what it is told; the same id with other content is refused, as ledger-rust does."""

    def __init__(self):
        self.events, self.down = {}, False

    def record_event(self, event_id, department, event_type, actor, subject_id, payload, summary):
        if self.down:
            raise LedgerNotRecorded("down")
        assert department == "arachne" and event_id.startswith("arachne-") and actor == "arachne"
        assert self.events.setdefault(event_id, (event_type, payload)) == (event_type, payload)

    def of(self, kind):
        return [p for t, p in self.events.values() if t == kind]


@pytest.fixture
def book(monkeypatch):
    monkeypatch.setattr(evidence, "RETRY_S", 0.0)
    return Ledger()


def run(rig, book, crawl, batch=5):
    return rig.crawl(crawl, evidence=Evidence(rig.store, Recorder(book), batch)).run()


def test_a_crawl_is_a_handful_of_records_and_every_page_is_in_one(rig, site, book, tmp_path):
    small_site(site)
    crawl = rig.new()
    assert run(rig, book, crawl) == "COMPLETE"
    batches = book.of("crawl_batch")
    assert [(b["first"], b["last"]) for b in batches] == [(1, 5), (6, 10), (11, 15), (16, 17)]
    assert len(book.of("crawl_started")) == len(book.of("crawl_finished")) == 1
    end = book.of("crawl_finished")[0]
    assert end["last_root"] == batches[-1]["root"]
    reader = Reader(tmp_path / "data", "acme")
    told = reader.summary(crawl)
    assert (told["tenant"], told["last_root"], told["rows"]) == ("acme", end["last_root"], end["rows"])
    assert reader.verify(crawl) == [] and all(p["anchored"] for p in reader.pages(crawl))
    reader.close()


def test_no_record_no_request(rig, site, book):
    small_site(site)
    crawl, book.down = rig.new(), True
    assert run(rig, book, crawl) == "WAITING_LEDGER" and site.seen == []
    book.down = False
    assert run(rig, book, crawl) == "COMPLETE"


def test_a_ledger_that_goes_away_stops_the_crawl_after_two_batches_and_nothing_is_lost(rig, site, book, tmp_path):
    small_site(site, 40)
    crawl = rig.new()
    page = site.pages["shop.test", "/p0"]

    def fall(_):
        book.down = True
        return page
    site["/p0"] = fall
    assert run(rig, book, crawl) == "WAITING_LEDGER"
    assert 10 < len(site.seen) < 30
    reader = Reader(tmp_path / "data", "acme")
    assert not all(p["anchored"] for p in reader.pages(crawl) if p["state"] == "DONE")
    reader.close()
    site["/p0"], book.down = page, False
    assert run(rig, book, crawl) == "COMPLETE" and set(site.counts().values()) == {1}
    assert sum(b["last"] - b["first"] + 1 for b in book.of("crawl_batch")) == rig.store.crawl(crawl)["last_done"]


@pytest.mark.parametrize("harm", [
    "UPDATE url SET status=200 WHERE key LIKE '%missing'", "DELETE FROM leaf WHERE seq=3",
    "UPDATE leaf SET hash=(SELECT hash FROM leaf WHERE seq=4) WHERE seq=3", "DELETE FROM batch WHERE no=2",
    "UPDATE url SET raw_sha=(SELECT raw_sha FROM url WHERE key LIKE '%p1') WHERE key LIKE '%p2'",
    "DELETE FROM blob WHERE sha=(SELECT raw_sha FROM url WHERE key LIKE '%p2')", "UPDATE robots SET status=200",
    "UPDATE batch SET previous_root=root WHERE no=2",
    "altered body"])
def test_a_store_that_was_changed_afterwards_is_found_out(rig, site, book, tmp_path, harm):
    small_site(site)
    crawl = rig.new()
    run(rig, book, crawl)
    args = ()
    if harm == "altered body":
        harm = "UPDATE blob SET z=? WHERE sha=(SELECT raw_sha FROM url WHERE key LIKE '%p2')"
        args = (zlib.compress(b"x"),)
    with rig.store.tx() as con:
        assert con.execute(harm, args).rowcount == 1
    reader = Reader(tmp_path / "data", "acme")
    assert reader.verify(crawl)
    reader.close()


def test_a_row_changed_together_with_its_hash_is_found_out_by_the_root(rig, site, book, tmp_path):
    small_site(site)
    crawl = rig.new()
    run(rig, book, crawl)
    with rig.store.tx() as con:
        con.execute("UPDATE url SET status=200 WHERE key LIKE '%missing'")
        row = con.execute("SELECT * FROM url WHERE key LIKE '%missing'").fetchone()
        con.execute("UPDATE leaf SET hash=? WHERE key=?", (leaf_of(row), row["key"]))
    reader = Reader(tmp_path / "data", "acme")
    fault, = reader.verify(crawl)
    assert fault.startswith("batch ")
    reader.close()


def test_the_end_is_not_told_while_a_batch_is_missing(rig, site, book):
    small_site(site)
    tell = book.record_event

    def no_batches(**event):
        if event["event_type"] == "crawl_batch":
            raise LedgerNotRecorded("not this one")
        tell(**event)
    book.record_event = no_batches
    crawl = rig.new()
    assert run(rig, book, crawl, batch=100) == "WAITING_LEDGER" and book.of("crawl_finished") == []


def test_a_stopped_crawl_says_how_far_it_came(rig, site, book):
    small_site(site)
    crawl = rig.new(max_pages=4)
    assert run(rig, book, crawl) == "BUDGET"
    assert [e["state"] for e in book.of("crawl_finished")] == ["BUDGET"]


def test_what_an_owner_agreed_to_is_told_at_the_start(rig, site, book):
    small_site(site, 2)
    word = {"site": "shop.test", "reference": "consent-0001", "recorded_at": "2026-12-24T00:00:00Z"}
    run(rig, book, rig.new(own_site_consent=word))
    assert book.of("crawl_started")[0]["agreements"] == {
        "own_site_consent": word, "site_basis": None, "agreed_pace": None}


def test_roots_tell_order_number_and_predecessor_apart():
    a, b, c, zero = "1" * 64, "2" * 64, "3" * 64, "0" * 64
    roots = [root_of(x, p) for x, p in (([a, b, c], zero), ([b, a, c], zero), ([a, b], zero), ([a, b, c, c], zero),
                                        ([a, b, c], a), ([], zero), ([a], zero))]
    assert len(set(roots)) == len(roots)
