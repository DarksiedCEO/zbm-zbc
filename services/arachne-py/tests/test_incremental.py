"""The second crawl of a site: what is asked for again, what is not, and what is said to have changed."""

import json
import threading
import time

import pytest

from arachne import engine
from arachne.reader import Reader
from test_engine import HOME, link, prose

OLD = "2020-01-01"


@pytest.fixture
def twice(rig, site, tmp_path):
    def go(change=lambda: None, **config):
        first, state = rig.go(**config)
        assert state == "COMPLETE"
        site.seen.clear()
        change()
        second = rig.new(previous=first, **config)
        assert rig.crawl(second).run() == "COMPLETE"
        reader = Reader(tmp_path / "data", "acme")
        told = {c["url"].removeprefix(HOME): c for c in reader.changes(second)}
        reader.close()
        return first, second, told
    return go


def sitemap(site, dates):
    site["/sitemap.xml"] = "<urlset>" + "".join(
        f"<url><loc>{HOME}{p}</loc><lastmod>{d}</lastmod></url>" for p, d in dates.items()) + "</urlset>"


def many(site, n=40):
    site["/"] = link(*(f"/p{i}" for i in range(n)))
    for i in range(n):
        site[f"/p{i}"] = prose(i)
    sitemap(site, {f"/p{i}": OLD for i in range(n)})


def test_validators_spare_the_bodies_and_links_are_still_followed(twice, rig, site):
    def tagged(html, tag):
        return lambda h: (304, {}, "") if h.headers.get("If-None-Match") == tag else (200, {"ETag": tag}, html)

    def dated(html):
        full = (200, {"Last-Modified": "D"}, html)
        return lambda h: (304, {}, "") if h.headers.get("If-Modified-Since") == "D" else full
    site["/"], site["/a"], site["/b"] = tagged(link("/a", "/b"), '"1"'), tagged(prose(1), '"2"'), dated(link("/c"))
    site["/c"] = prose(3)
    first, second, told = twice()
    old, new = rig.rows(first), rig.rows(second)
    assert {p: r["outcome"] for p, r in new.items()} == {
        "/": "NOT_MODIFIED", "/a": "NOT_MODIFIED", "/b": "NOT_MODIFIED", "/c": "FETCHED"}
    assert new["/a"]["raw_sha"] == old["/a"]["raw_sha"] and new["/a"]["status"] == 200
    assert new["/a"]["fetched_at"] == old["/a"]["fetched_at"] < new["/a"]["checked_at"]
    assert {c["change"] for c in told.values()} == {"UNCHANGED"}


def test_a_sitemap_date_that_did_not_move_spares_the_request_but_a_sample_is_looked_at(twice, rig, site):
    many(site)
    _, second, told = twice()
    asked = [p for p in site.paths() if p != "/"]
    carried = [p for p, r in rig.rows(second).items() if r["outcome"] == "CARRIED"]
    assert len(asked) < 15 and len(asked) + len(carried) == 40
    assert len(told) == 41 and {c["change"] for c in told.values()} == {"UNCHANGED"}


def test_one_lie_of_the_sitemap_and_every_page_is_asked_for(twice, rig, site, monkeypatch):
    many(site)
    monkeypatch.setattr(engine, "SAMPLE", 3)

    def rewrite():
        for i in range(40):
            site[f"/p{i}"] = prose(100 + i)
    _, second, told = twice(rewrite)
    assert rig.store.crawl(second)["lastmod_trusted"] == 0
    assert set(site.counts().values()) == {1} and len(site.counts()) == 41
    assert all(told[f"/p{i}"]["change"] == "CHANGED" and "text" in told[f"/p{i}"]["fields"] for i in range(40))


@pytest.mark.parametrize("now, robots, outcome", [
    ("2020-01-02", "", "FETCHED"), ("tomorrow", "", "FETCHED"), (OLD, "User-agent: *\nDisallow: /p\n", None)])
def test_no_request_is_spared_on_a_new_date_or_against_robots(twice, rig, site, monkeypatch, now, robots, outcome):
    monkeypatch.setattr(engine, "SAMPLE", 10 ** 12)
    many(site, 5)

    def later():
        sitemap(site, {f"/p{i}": now for i in range(5)})
        site["/robots.txt"] = robots
    _, second, _ = twice(later)
    assert {r["outcome"] for p, r in rig.rows(second).items() if p != "/"} == {outcome}


def test_a_date_of_today_or_a_page_long_unseen_is_asked_for(twice, rig, site, monkeypatch):
    monkeypatch.setattr(engine, "SAMPLE", 10 ** 12)
    many(site, 3)
    sitemap(site, {f"/p{i}": time.strftime("%Y-%m-%d", time.gmtime()) for i in range(3)})
    twice()
    assert len(site.paths()) == 4
    many(site, 3)
    monkeypatch.setattr(engine, "CARRY_DAYS", 0)
    twice()
    assert len(site.paths()) == 4


def test_each_kind_of_change_and_what_could_not_be_seen(twice, site):
    names = ("/same", "/title", "/gone", "/moved", "/unlinked", "/down")
    site["/"] = link(*names, "/noise")
    for i, p in enumerate(names):
        site[p] = f"<title>{p}</title>" + prose(i)
    site["/noise"] = "<title>n</title><!-- 1 -->" + prose(9)

    def change():
        site["/"] = link("/same", "/title", "/gone", "/moved", "/down", "/noise", "/new")
        site["/title"] = "<title>other</title>" + prose(1)
        site["/gone"] = (410, {}, "")
        site["/moved"] = (301, {"Location": "/same"}, "")
        site["/down"] = (503, {}, "")
        site["/noise"] = "<title>n</title><!-- 2 -->" + prose(9)
        site["/new"] = "x"
    _, _, told = twice(change)
    assert {p: c["change"] for p, c in told.items()} == {
        "/": "CHANGED", "/same": "UNCHANGED", "/title": "CHANGED", "/gone": "GONE", "/moved": "STATUS",
        "/unlinked": "REMOVED", "/down": "UNSEEN", "/noise": "UNCHANGED", "/new": "NEW"}
    assert told["/title"]["fields"] == ["title"] and told["/new"]["certain"] is True


def test_after_an_incomplete_crawl_nothing_is_said_to_be_removed_or_surely_new(rig, site, tmp_path):
    many(site, 10)
    site["/p9"], site["/deep"] = link("/deep"), "x"
    first, state = rig.go(max_pages=5)
    assert state == "BUDGET"
    second = rig.new(previous=first)
    rig.crawl(second).run()
    sitemap(site, {})                                  # nothing is spared: the third crawl really ends early
    third = rig.new(previous=second, max_pages=3)
    rig.crawl(third).run()
    reader = Reader(tmp_path / "data", "acme")
    assert not any(c["certain"] for c in reader.changes(second) if c["change"] == "NEW")
    told = {c["url"].removeprefix(HOME): c["change"] for c in reader.changes(third)}
    assert rig.store.row(third, HOME + "/deep") is None and told["/deep"] == "UNSEEN"
    assert "REMOVED" not in told.values()
    assert reader.summary(third)["complete"] is False
    reader.close()


# --------------------------------------------------------------------------------------- what the owner agreed to

def word(name="shop.test", **more):
    return {"site": name, "reference": "consent-0001", "recorded_at": "2026-12-24T00:00:00Z", **more}


def test_a_page_that_is_different_for_a_browser(rig, site, tmp_path):
    site["/"] = link("/a", "/x/b")
    site["/a"] = prose(1)
    site["/x/b"] = lambda h: "<title>For bots</title>" + prose(2) if "ZBM" in h.headers["User-Agent"] else prose(3)
    crawl, _ = rig.go(own_site_consent=word())
    reader = Reader(tmp_path / "data", "acme")
    looks = {p: reader.page(crawl, HOME + p)["second_look"] for p in ("/", "/a", "/x/b")}
    assert {p: v["state"] for p, v in looks.items()} == {"/": "SAME", "/a": "SAME", "/x/b": "DIFFERENT"}
    assert "title" in {s["signal"] for s in looks["/x/b"]["signals"]}
    agents = {h["User-Agent"] for *_, h, _ in site.seen}
    assert len(agents) == 2 and not any(b in a.lower() for a in agents for b in ("googlebot", "bingbot"))
    assert len([r for r in reader.pages(crawl) if r["kind"] == "PAGE"]) == 3
    reader.close()


def test_the_main_text_a_browser_gets_is_set_beside_ours(rig, site, tmp_path):
    def served(ours, theirs):
        return lambda h: ours if "ZBM" in h.headers["User-Agent"] else theirs
    menu = "<nav>Menu</nav>"
    site["/"] = menu + "<main>" + prose(0) + link("/x/swap", "/y/z/nav", "/z/z/z/wall") + "</main>"
    site["/x/swap"] = served(f"{menu}<main id=a><p>Hats from 49 dollars today</p></main>",
                             f"{menu}<main id=a><p>Hats from 39 dollars today</p></main>")
    site["/y/z/nav"] = served(f"{menu}<main id=b>{prose(2)}</main>", f"<nav>Other</nav><main id=b>{prose(2)}</main>")
    site["/z/z/z/wall"] = served(f"<main id=c>{prose(3)}</main>", (403, {}, "<main id=c>Go away</main>"))
    crawl, _ = rig.go(own_site_consent=word())
    reader = Reader(tmp_path / "data", "acme")
    looks = {p["url"].removeprefix(HOME): p["second_look"] for p in reader.pages(crawl) if p["kind"] == "PAGE"}
    reader.close()
    swap = looks["/x/swap"]
    assert swap["state"] == "SAME" and swap["main_text"] == {
        "differs": True, "basis": "LANDMARK", "words_crawler": 5, "words_browser": 5, "similarity": 0.8,
        "only_crawler": ["Hats from 49 dollars today"], "only_browser": ["Hats from 39 dollars today"]}
    assert looks["/"]["main_text"]["differs"] is False and looks["/y/z/nav"]["main_text"]["differs"] is False
    assert looks["/z/z/z/wall"]["state"] == "DIFFERENT" and looks["/z/z/z/wall"]["main_text"] is None


def test_the_second_look_is_a_sample_of_every_template_and_says_how_far_it_reaches(rig, site, tmp_path):
    site["/"] = link(*(f"/p/{i}" for i in range(40)), "/about")
    for i in range(40):
        site[f"/p/{i}"] = f"<main class=post>{prose(i)}</main>"
    site["/about"] = f"<div id=about>{prose(99)}</div>"
    crawl, _ = rig.go(own_site_consent=word())
    reader = Reader(tmp_path / "data", "acme")
    states = {p["url"].removeprefix(HOME): p["second_look"] for p in reader.pages(crawl) if p["kind"] == "PAGE"}
    told = reader.summary(crawl)["second_look"]
    reader.close()
    looked = [p for p, s in states.items() if s["state"] == "SAME"]
    assert {"/", "/about"} <= set(looked) and 4 <= len(looked) <= 12     # two of /p at least: the first two read
    assert all(s["why"] == "NOT_CHOSEN" for p, s in states.items() if p not in looked)
    assert told == {"templates": 3, "templates_chosen": 3, "pages_chosen": len(looked), "pages_looked_at": len(looked)}


@pytest.mark.parametrize("one_in, looked", [(10 ** 12, 2), (1, 10)])
def test_how_the_sample_is_drawn(rig, site, monkeypatch, one_in, looked):
    """The first two of a template, then by the draw, and never more than ten."""
    monkeypatch.setattr(engine, "LOOK_ONE_IN", one_in)
    site["/"] = "<header>x</header>" + link(*(f"/p/{i}" for i in range(20)))
    for i in range(20):
        site[f"/p/{i}"] = f"<main class=post>{prose(i)}</main>"
    crawl, _ = rig.go(own_site_consent=word())
    assert sum(k.startswith("/p/") for k in rig.rows(crawl, "LOOK")) == looked


def test_two_workers_never_choose_one_page_too_many(rig, monkeypatch):
    monkeypatch.setattr(engine, "LOOK_ONE_IN", 10 ** 12)
    c = rig.crawl(rig.new(own_site_consent=word()))
    row, chosen = {"status": 200, "template": "t", "key": "k", "url": HOME + "/"}, []
    real = c._choose

    def slow(*args):
        answer = real(*args)
        time.sleep(0.02)
        return answer
    c._choose = slow
    workers = [threading.Thread(target=lambda: chosen.extend(c._second_look(row, {}, {}))) for _ in range(6)]
    [w.start() for w in workers]
    [w.join() for w in workers]
    assert len(chosen) == engine.LOOKS_FIRST


@pytest.mark.parametrize("given", [None, word("other.test")])
def test_without_the_owners_consent_nobody_pretends_to_be_a_browser(rig, site, tmp_path, given):
    site["/"] = prose(1)
    crawl, _ = rig.go(own_site_consent=given)
    assert all("ZBM" in h["User-Agent"] for *_, h, _ in site.seen)
    reader = Reader(tmp_path / "data", "acme")
    assert reader.page(crawl, HOME + "/")["second_look"]["state"] == "NOT_CHECKED"
    reader.close()


def test_an_agreement_without_its_particulars_is_none(rig):
    for bad in ({}, {"site": "shop.test"}, word() | {"reference": ""}, word() | {"recorded_at": "today"},
                word(delay_ms=100)):
        with pytest.raises(ValueError):
            rig.new(own_site_consent=bad)
    for bad in (word(), word(delay_ms=99), word(delay_ms=0.5), word(delay_ms=True)):
        with pytest.raises(ValueError):
            rig.new(agreed_pace=bad)
    assert json.loads(rig.store.crawl(rig.new(own_site_consent=word()))["config"])["own_site_consent"] == word()


@pytest.mark.parametrize("name, robots, asked, slowest", [
    ("shop.test", "", 0.1, 0.1), ("other.test", "", 0.5, 0.5),
    ("shop.test", "User-agent: *\nCrawl-delay: 0.6\n", 0.1, 0.6)])
def test_an_agreed_pace_is_for_that_site_and_never_beats_its_crawl_delay(tmp_path, site, name, robots, asked, slowest):
    from rig import Rig
    site["/robots.txt"], site["/"], site["/a"] = robots, link("/a"), "x"
    rig = Rig(tmp_path / "slow", {"shop.test": site.port}, delay=0.5)
    delays, reserve = set(), rig.control.reserve

    def noted(gate, delay, hold):
        delays.add(delay)
        return reserve(gate, delay, hold)
    rig.control.reserve = noted
    rig.go(agreed_pace=word(name, delay_ms=100))
    rig.close()
    times = [t for *_, t in site.seen]
    assert delays == {asked} and len(times) == 5
    assert min(b - a for a, b in zip(times, times[1:])) >= slowest - 0.01
