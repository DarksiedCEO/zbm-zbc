import sqlite3

import pytest

from arachne.store import Found, LostLease, NotFound, StorageFull, TenantStore
from arachne.urls import parse

U = "http://shop.test/"


def start(store, *paths, **kw):
    crawl = store.create_crawl(parse(U), ["shop.test"], {})
    store.add(crawl, [Found(parse(U + p), depth=1, **kw) for p in paths])
    return crawl


def claim(store, crawl, pages=100):
    return store.claim(crawl, "shop.test", pages)


def test_each_address_is_handed_out_once_in_click_order(store):
    crawl = start(store, "a", "b", "a?utm_source=x", "a#y")
    got = []
    while (row := claim(store, crawl)) is not None:
        got.append(row["url"])
    assert got == [U, U + "a", U + "b"]


def test_a_result_with_an_old_token_is_not_written(store):
    crawl = start(store)
    old = claim(store, crawl)
    store.release(old)
    new = claim(store, crawl)
    with pytest.raises(LostLease):
        store.fetched(old, b"stale", status=200)
    assert store.one("SELECT count(*) FROM blob")[0] == 0, "the body went back with the state"
    store.fetched(new, b"fresh", status=200)
    with pytest.raises(LostLease):
        store.fetched(new, b"again", status=200)


def test_links_and_state_are_one_commit(store):
    crawl = start(store)
    row = claim(store, crawl)
    store.fetched(row, b"x", status=200)

    def links():
        yield Found(parse(U + "one"), depth=1)
        raise RuntimeError("the process dies between two links")
    with pytest.raises(RuntimeError):
        store.done(row, found=links())
    assert store.row(crawl, U)["state"] == "FETCHED" and store.row(crawl, U + "one") is None


def test_after_a_restart_a_stored_page_is_not_requested_again(tmp_path):
    first = TenantStore(tmp_path, "acme")
    crawl = start(first, "a", "b")
    stored, sent, unsent = (claim(first, crawl) for _ in range(3))
    first.fetched(stored, b"body", status=200)
    first.count_request(crawl, "page", 10, sent["key"])
    first.close()
    second = TenantStore(tmp_path, "acme")
    assert second.recover() == 2
    assert second.crawl(crawl)["repeated"] == 1
    assert {claim(second, crawl)["key"] for _ in range(2)} == {sent["key"], unsent["key"]}
    assert claim(second, crawl) is None
    assert second.take_unread(crawl, "FETCHED")["key"] == stored["key"]
    second.close()


def test_the_read_try_is_counted_before_the_read(store):
    crawl = start(store)
    row = claim(store, crawl)
    store.fetched(row, b"x", status=200)
    assert [store.take_unread(crawl, "FETCHED")["read_attempts"] for _ in range(3)] == [1, 2, 3]
    assert store.take_unread(crawl, "FETCHED", busy=[row["key"]]) is None


def test_the_request_budget_is_exact(store):
    crawl = start(store)
    assert [store.count_request(crawl, "page", 2) for _ in range(3)] == [True, True, False]
    assert store.crawl(crawl)["requests"] == 2


def test_the_page_budget_counts_what_is_in_flight(store):
    crawl = start(store, "a", "b")
    assert claim(store, crawl, 2) and claim(store, crawl, 2) and claim(store, crawl, 2) is None
    assert claim(store, crawl, 3) is not None


def test_addresses_past_the_cap_are_counted_not_forgotten(store):
    crawl = store.create_crawl(parse(U), ["shop.test"], {})
    store.add(crawl, [Found(parse(f"{U}{i}"), depth=1) for i in range(10)], max_urls=4)
    assert store.count(crawl, "QUEUED") == 4 and store.crawl(crawl)["urls_dropped"] == 7


def test_an_ordinary_link_frees_an_address_a_trap_found_first(store):
    crawl = start(store, "a", skip="TRAP_CHAIN")
    store.add(crawl, [Found(parse(U + "a"), depth=1)])
    assert store.row(crawl, U + "a")["state"] == "QUEUED"


def test_a_page_ruled_out_by_robots_stays_ruled_out(store):
    crawl = start(store, "a", skip="ROBOTS")
    store.add(crawl, [Found(parse(U + "a"), depth=1)])
    assert store.row(crawl, U + "a")["state"] == "SKIPPED"


def test_a_wait_keeps_the_row_back_and_an_unsent_try_is_free(tmp_path):
    now = [1000.0]
    store = TenantStore(tmp_path, "acme", clock=lambda: now[0])
    crawl = start(store)
    store.release(claim(store, crawl), wait=5)
    assert claim(store, crawl) is None
    now[0] += 5
    row = claim(store, crawl)
    assert row["attempts"] == 2
    store.release(row, counted=False)
    assert claim(store, crawl)["attempts"] == 2
    store.close()


def test_tenants_have_separate_files_and_ids_do_not_cross(tmp_path):
    a, b = TenantStore(tmp_path, "acme"), TenantStore(tmp_path, "zeta")
    crawl = start(a)
    with pytest.raises(NotFound):
        b.crawl(crawl)
    a.put(b"secret")
    assert b.one("SELECT count(*) FROM blob")[0] == 0
    for bad in ("../acme", "Acme", "", "a/b", "."):
        with pytest.raises(ValueError):
            TenantStore(tmp_path, bad)
    a.close()
    b.close()


def test_a_body_that_was_altered_is_not_returned(store):
    import zlib
    sha = store.put(b"true")
    store.con.execute("UPDATE blob SET z=? WHERE sha=?", (zlib.compress(b"false"), sha))
    with pytest.raises(RuntimeError):
        store.get(sha)


def test_the_storage_cap_stops_before_it_writes(tmp_path):
    store = TenantStore(tmp_path, "acme", max_bytes=1)
    with pytest.raises(StorageFull):
        store.put(b"x")
    store.close()


def test_hosts_with_work_are_listed_once_each(store):
    crawl = start(store, "a", "b")
    store.add(crawl, [Found(parse("http://x.test/"), kind="CHECK"), Found(parse("http://b.test/"), kind="CHECK")])
    assert list(store.gates(crawl)) == ["b.test", "shop.test", "x.test"]


def test_commits_reach_the_disk(store):
    assert store.one("PRAGMA synchronous")[0] == 2 and store.one("PRAGMA journal_mode")[0] == "wal"
    assert isinstance(store.con, sqlite3.Connection)
