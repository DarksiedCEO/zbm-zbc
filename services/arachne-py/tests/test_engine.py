import json
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from rig import Rig

HOME = "http://shop.test"


def link(*paths):
    return "".join(f'<a href="{p}">to {p}</a>' for p in paths)


def prose(seed, n=60):
    r = random.Random(seed)
    return "<p>" + " ".join("".join(r.choices("abcdefghij", k=6)) for _ in range(n)) + "</p>"


def small_site(site, n=12):
    site["/"] = link(*(f"/p{i}" for i in range(n // 2)))
    for i in range(n):
        site[f"/p{i}"] = f"<title>{i}</title>" + prose(i) + link("/", f"/p{(i + 1) % n}", "/missing")


def test_every_page_once_and_the_missing_one_too(rig, site):
    small_site(site)
    crawl, state = rig.go(workers=4)
    rows = rig.rows(crawl)
    assert state == "COMPLETE" and set(rows) == {"/", "/missing", *(f"/p{i}" for i in range(12))}
    assert set(site.counts().values()) == {1} and site.most_open == 1
    assert rows["/missing"]["status"] == 404 and all(r["state"] == "DONE" for r in rows.values())
    assert rows["/p0"]["found_on"] == HOME + "/" and rows["/p0"]["found_by"] == "link"


def test_spellings_are_one_request_and_no_fragment_or_tracking_is_sent(rig, site):
    site["/"] = link("/a", "/a#x", "/a?utm_source=n", "/b/../a", "/a?y=1&x=2", "/a?x=2&y=1")
    site["/a"] = "x"
    rig.go()
    assert site.counts() == {"/": 1, "/a": 1, "/a?y=1&x=2": 1}


def test_other_sites_are_left_alone_unless_their_status_is_wanted(rig, site):
    site["/"] = link("http://other.test/x", "http://sub.shop.test/")
    site["other.test", "/x"] = link("/y")
    rig.go()
    assert site.paths("other.test") == []
    crawl, _ = rig.go(check_external=True)
    assert site.paths("other.test") == ["/x"], "its status is read, its links are not followed"
    assert rig.store.row(crawl, "http://other.test/x")["status"] == 200


def test_redirects_are_steps_of_their_own_and_a_loop_ends(rig, site):
    site["/"] = link("/a", "/l1", "/out", "/priv")
    site["/a"] = (301, {"Location": "/b"}, "")
    site["/b"] = "end"
    site["/l1"], site["/l2"] = (302, {"Location": "/l2"}, ""), (302, {"Location": "/l1"}, "")
    site["/out"] = (302, {"Location": "http://other.test/"}, "")
    site["/priv"] = (302, {"Location": "http://10.0.0.1/"}, "")
    crawl, state = rig.go()
    rows = rig.rows(crawl)
    assert state == "COMPLETE" and set(site.counts().values()) == {1} and site.paths("other.test") == []
    assert rows["/a"]["redirect_to"] == HOME + "/b" and rows["/b"]["found_by"] == "redirect"
    assert rows["/priv"]["redirect_to"] == "http://10.0.0.1/"


def test_a_redirect_chain_without_end_is_cut(rig, site):
    site["/"] = link("/r/0")
    for i in range(20):
        site[f"/r/{i}"] = (302, {"Location": f"/r/{i + 1}"}, "")
    crawl, state = rig.go(max_hops=5)
    assert state == "COMPLETE" and len(site.paths()) == 7
    assert rig.rows(crawl)["/r/6"]["reason"] == "HOPS"


def test_a_redirect_to_another_spelling_of_the_same_address_is_not_lost(rig, site):
    site["/"] = link("/a?y=1&x=2")
    site["/a"] = lambda h: "<title>got it</title>" if h.path == "/a?x=2&y=1" else (301, {"Location": "/a?x=2&y=1"}, "")
    crawl, _ = rig.go()
    row = rig.rows(crawl)["/a?x=2&y=1"]
    assert row["status"] == 200 and row["redirect_to"] is None


def test_robots_and_a_forbidden_page_that_the_sitemap_lists(rig, site):
    site["/robots.txt"] = "User-agent: *\nDisallow: /no\nSitemap: http://shop.test/map.xml\n"
    site["/map.xml"] = f"<urlset><url><loc>{HOME}/no</loc></url><url><loc>{HOME}/yes</loc></url></urlset>"
    site["/"] = site["/yes"] = link("/no")
    crawl, _ = rig.go()
    rows = rig.rows(crawl)
    assert "/no" not in site.paths()
    assert (rows["/no"]["state"], rows["/no"]["reason"], rows["/no"]["in_sitemap"]) == ("SKIPPED", "ROBOTS", 1)
    assert rows["/yes"]["found_by"] == "sitemap"


def test_a_sitemap_that_is_not_well_formed_says_so_and_still_helps(rig, site):
    site["/sitemap.xml"] = f"<urlset><url><loc>{HOME}/a</loc></url><url><loc>{HOME}/b</urlset>"
    site["/"] = "x"
    crawl, _ = rig.go()
    told = json.loads(rig.rows(crawl, "SITEMAP")["/sitemap.xml"]["sitemap"])
    assert not told["well_formed"] and "mismatched tag" in told["error"] and "/a" in rig.rows(crawl)


def test_a_failing_page_is_tried_again_and_its_last_answer_is_kept(rig, site):
    site["/"] = link("/bad", "/once")
    site["/bad"] = (500, {}, "oops")
    seen = []
    site["/once"] = lambda h: (503, {}, "") if not seen.append(1) and len(seen) == 1 else "fine"
    crawl, state = rig.go(tries=3)
    rows = rig.rows(crawl)
    assert state == "COMPLETE" and site.counts()["/bad"] == 3 and rows["/bad"]["status"] == 500
    assert rows["/once"]["status"] == 200 and site.counts()["/once"] == 2


def test_a_host_that_keeps_refusing_is_left_alone_and_nothing_is_lost(rig, site):
    site["/"] = link(*(f"/p{i}" for i in range(40)))
    site["/robots.txt"], site["/sitemap.xml"] = "", (404, {}, "")
    site["*"] = (429, {}, "")
    crawl, state = rig.go()
    assert state == "HOST_REFUSING" and len(site.paths()) < 20
    assert rig.store.count(crawl, "QUEUED") >= 20
    site["*"] = "x"
    assert rig.crawl(crawl).run() == "COMPLETE" and rig.store.count(crawl, "QUEUED") == 0


@pytest.mark.parametrize("limit, value", [("max_requests", 9), ("max_pages", 6), ("max_wire_bytes", 2000)])
def test_a_budget_stops_it_and_a_larger_one_goes_on_where_it_stopped(rig, site, limit, value):
    small_site(site)
    crawl, state = rig.go(**{limit: value})
    assert state == "BUDGET" and rig.store.crawl(crawl)["stopped_by"] == limit
    if limit == "max_requests":
        assert len(site.seen) == 9
    if limit == "max_pages":
        assert len(site.paths()) == 6
    with rig.store.tx() as con:
        con.execute("UPDATE crawl SET config='{}' WHERE id=?", (crawl,))
    assert rig.crawl(crawl).run() == "COMPLETE" and set(site.counts().values()) == {1} and len(site.counts()) == 14


def test_a_kill_switch_stops_the_crawl_and_lifting_it_goes_on(rig, site):
    small_site(site)
    crawl = rig.new()
    pages = dict(site.pages)

    def pull(h):
        rig.control.kill("crawl", crawl)
        return pages["shop.test", "/p1"]
    site["/p1"] = pull
    assert rig.crawl(crawl).run() == "KILLED"
    before = len(site.seen)
    assert rig.crawl(crawl).run() == "KILLED" and len(site.seen) == before
    rig.control.lift("crawl", crawl)
    site["/p1"] = pages["shop.test", "/p1"]
    assert rig.crawl(crawl).run() == "COMPLETE" and len(rig.rows(crawl)) == 14


# -------------------------------------------------------------------------------------------------------- traps

def test_a_calendar_without_end_stops_and_the_shop_is_still_whole(rig, site):
    def calendar(h):
        n = int(h.path.split("=")[1])
        return "<h1>Calendar of events for our shop</h1><p>Month " + str(n) + link(f"/cal?m={n + 1}", f"/cal?m={n + 2}")
    site["/"] = link("/cal?m=1", "/p0")
    site["/cal"] = calendar
    for i in range(80):
        site[f"/p{i}"] = prose(i) + link(f"/p{i + 1}" if i < 79 else "/")
    crawl, state = rig.go(chain_max=20)
    rows = rig.rows(crawl)
    assert state == "COMPLETE" and sum(p.startswith("/cal") for p in site.paths()) <= 45
    assert all(f"/p{i}" in site.paths() for i in range(80)), "a long chain of different pages is not a trap"
    assert any(r["reason"] == "TRAP_CHAIN" for r in rows.values())


def test_a_trap_that_branches_is_cut_by_the_number_of_copies(rig, site):
    site["/"] = link("/t/1")
    site["*"] = lambda h: "<p>the same five words again and again " + link(
        *(f"/t/{int(h.path[3:]) * 10 + d}" for d in range(10))) if h.path.startswith("/t/") else (404, {}, "")
    crawl, state = rig.go(same_max=30, pattern_samples=10 ** 6, max_pages=400)
    assert state == "COMPLETE" and len(site.paths()) < 330
    assert "TRAP_SAME" in {r["reason"] for r in rig.rows(crawl).values()}


def test_pages_with_the_same_words_are_followed_as_long_as_they_lead_somewhere_else(rig, site):
    names = [f"{a}{b}" for a in "abcd" for b in "efgh"]
    site["/"] = link("/list?page=0")
    for i, name in enumerate(names):
        site[f"/list?page={i}"] = (f"<p>this is page {i} of the list of all our things</p><a href=/{name}/x>open</a>"
                                   f"<a href='/list?page={min(i + 1, len(names) - 1)}'>next</a>")
        site[f"/{name}/x"] = prose(i)
    _, state = rig.go(same_max=3)
    assert state == "COMPLETE" and all(f"/{name}/x" in site.paths() for name in names)


def test_a_site_of_exactly_as_many_pages_as_allowed_is_complete(rig, site):
    site["/"] = link("/a")
    site["/a"] = lambda h: (time.sleep(0.5), "x")[1]
    crawl, state = rig.go(workers=3, max_pages=2)
    assert state == "COMPLETE" and rig.rows(crawl)["/a"]["status"] == 200


def test_a_relative_link_that_nests_into_itself(rig, site):
    site["*"] = lambda h: prose(h.path) + link("a/b/") if not h.path.endswith((".txt", ".xml")) else (404, {}, "")
    crawl, state = rig.go()
    assert state == "COMPLETE" and len(site.paths()) == 4
    assert "TRAP_REPEAT" in {r["reason"] for r in rig.rows(crawl).values()}


def test_a_site_that_answers_200_for_everything(rig, site):
    site["*"] = "<title>Oops</title><p>we could not find what you were looking for" + link("deep/x/")
    site["/robots.txt"], site["/sitemap.xml"] = "", (404, {}, "")
    site["/"] = "<title>Shop</title>" + prose(1) + link("/real", "/gone", "/help")
    site["/real"] = "<title>Real</title>" + prose(2)
    site["/help"] = "<title>Help</title><p>we could not find what you were looking for"
    crawl, state = rig.go()
    rows = rig.rows(crawl)
    assert state == "COMPLETE" and rig.store.crawl(crawl)["soft_404"] == 1
    assert {p: r["soft_404"] for p, r in rows.items()} == {"/": 0, "/real": 0, "/gone": 1, "/help": 0}


def test_pages_are_judged_only_after_the_probe_is_read(rig, site):
    site["*"] = "<title>Oops</title><p>we could not find what you were looking for"
    site["/robots.txt"], site["/"] = "", "<title>Shop</title>" + link("/gone")
    c = rig.crawl(rig.new())

    def slow(url, body, headers):
        time.sleep(0.4 if "/arachne-check-" in url else 0)
        return rig.reader(url, body, headers)
    c.read = slow
    c.run(4)
    assert rig.rows(c.id)["/gone"]["soft_404"] == 1


def test_a_row_on_the_move_is_not_taken_for_the_end(rig, site):
    c = rig.crawl(rig.new())
    c.start()
    real = rig.store.unfinished

    def moving(crawl):
        seen = real(crawl)
        with rig.store.tx() as con:
            con.execute("UPDATE url SET state='LEASED' WHERE crawl=?", (crawl,))
        return seen
    rig.store.unfinished = moving
    assert c._nothing_to_take(0.1) is not None and rig.store.crawl(c.id)["state"] == "RUNNING"


def test_more_addresses_than_allowed_are_counted_as_dropped(rig, site):
    site["/"] = link(*(f"/{i}" for i in range(5000)))
    crawl, state = rig.go(max_urls=20, max_pages=5)
    assert state == "BUDGET" and rig.store.crawl(crawl)["urls_dropped"] == 5000 - 17


def test_a_page_that_kills_its_reader_twice_is_given_up_and_the_rest_goes_on(rig, site):
    from arachne.readers import ReaderFailed
    small_site(site, 4)
    good = rig.reader

    def read(url, body, headers):
        if url.endswith("/p1"):
            raise ReaderFailed("x")
        return good(url, body, headers)
    crawl = rig.new()
    c = rig.crawl(crawl)
    c.read = read
    assert c.run() == "COMPLETE"
    assert rig.rows(crawl)["/p1"]["reason"] == "READER_FAILED" and set(site.counts().values()) == {1}


def test_targets_of_canonical_hreflang_and_forms_get_a_record(rig, site):
    site["/"] = ("<head><link rel=canonical href=/canon><link rel=alternate hreflang=de href=http://other.test/de></head>"
                 "<form action=/search><input name=q></form><form method=post action=/post></form>"
                 "<form action=/logout></form><form action=http://other.test/s></form>")
    site["/search"] = "<a href=/hidden>x</a>"
    crawl, _ = rig.go()
    found = {r["url"]: (r["kind"], r["found_by"], r["status"]) for r in
             rig.store.all("SELECT * FROM url WHERE crawl=? AND kind IN ('PAGE','CHECK')", crawl)}
    assert found == {HOME + "/": ("PAGE", "seed", 200), HOME + "/canon": ("PAGE", "canonical", 404),
                     HOME + "/search": ("CHECK", "form", 200), "http://other.test/de": ("CHECK", "hreflang", 404)}
    assert all(h.get("Content-Length") is None for *_, h, _ in site.seen), "nothing is ever sent"


def test_one_data_directory_has_one_process(rig, tmp_path):
    from arachne.engine import Busy
    with pytest.raises(Busy):
        Rig(tmp_path / "data", {})


def test_a_defect_in_one_worker_ends_the_run_loudly(rig, site):
    small_site(site)
    c = rig.crawl(rig.new())

    def broken(*_):
        raise KeyError("defect")
    c.read = broken
    with pytest.raises(KeyError):
        c.run(3)
    assert threading.active_count() < 10


# -------------------------------------------------------------------------------------------------------- crashes

@pytest.mark.parametrize("fault, again", [
    ("claimed", 0), ("answered", 1), ("stored", 0), ("before_read", 0), ("after_read", 0)])
def test_killed_anywhere_nothing_is_lost_and_only_an_unstored_answer_is_asked_for_again(tmp_path, site, fault, again):
    small_site(site)
    sites, data = {"shop.test": site.port}, tmp_path / "data"
    rig = Rig(data, sites)
    crawl = rig.new()
    rig.close()
    for nth in (2, 5):
        victim = [sys.executable, "-B", str(Path(__file__).with_name("rig.py")), str(data), json.dumps(sites), crawl]
        died = subprocess.run([*victim, fault, str(nth)], capture_output=True, timeout=60)
        assert died.returncode == -9, died.stderr.decode()
    rig = Rig(data, sites)
    assert rig.crawl(crawl).run() == "COMPLETE"
    assert len(rig.rows(crawl)) == 14 and all(r["state"] == "DONE" for r in rig.rows(crawl).values())
    everything = [p for _, p, _, _ in site.seen if p != "/robots.txt"]
    repeats = len(everything) - len(set(everything))
    assert repeats == rig.store.crawl(crawl)["repeated"] == 2 * again
    rig.close()


def test_killed_at_random_moments(tmp_path, site):
    small_site(site, 40)
    sites, data = {"shop.test": site.port}, tmp_path / "data"
    rig = Rig(data, sites)
    crawl = rig.new()
    rig.close()
    r = random.Random(7)
    for _ in range(4):
        child = subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("rig.py")), str(data),
                                  json.dumps(sites), crawl, "-", "1"], stdout=subprocess.DEVNULL)
        before, end = len(site.seen), time.monotonic() + 20
        while len(site.seen) < before + r.randint(2, 9) and time.monotonic() < end and child.poll() is None:
            time.sleep(0.002)
        child.kill()
        child.wait()
    rig = Rig(data, sites)
    assert rig.crawl(crawl).run() == "COMPLETE" and len(rig.rows(crawl)) == 42
    everything = [p for _, p, _, _ in site.seen if p != "/robots.txt"]
    assert len(everything) - len(set(everything)) <= rig.store.crawl(crawl)["repeated"] <= 4
    rig.close()
