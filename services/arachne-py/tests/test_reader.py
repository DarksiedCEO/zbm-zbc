"""The contract, field by field, and that one tenant cannot read another's."""

import gzip
import io
import json
import re
import sqlite3
import time
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from arachne import __main__ as cli
from arachne.reader import Reader
from arachne.store import NotFound, TenantStore
from test_engine import HOME, link, prose

CONTRACT = (Path(__file__).resolve().parents[1] / "docs/contract-v2.md").read_text()


@pytest.fixture
def told(rig, site, tmp_path):
    site["/robots.txt"] = "User-agent: *\nDisallow: /secret\n"
    site["/sitemap.xml"] = f"<urlset><url><loc>{HOME}/secret</loc></url><url><loc>{HOME}/orphan</loc></url></urlset>"
    nav = link("/a", "/twin", "/r1", "/l1", "/broken", "/late", "http://other.test/ok", "http://other.test/no",
               "http://nowhere.test/", "http://10.0.0.1/")
    site["/"] = ("<title>Home</title><h1>x</h1><form action=/s></form><form method=post action=/p></form>"
                 f"<form action=http://other.test/s></form><nav>{nav}</nav>")
    site["/a"] = site["/twin"] = prose(1)
    site["/late"] = link("/deep")
    site["/deep"] = link("/deeper")
    site["/deeper"] = site["/orphan"] = prose(3)
    site["/r1"], site["/r2"] = (301, {"Location": "/r2"}, ""), (302, {"Location": "/a"}, "")
    site["/l1"], site["/l2"] = (302, {"Location": "/l2"}, ""), (302, {"Location": "/l1"}, "")
    site["other.test", "/ok"] = "x"
    crawl, state = rig.go(check_external=True)
    assert state == "COMPLETE"
    reader = Reader(tmp_path / "data", "acme")
    yield reader, crawl
    reader.close()


def test_every_field_of_a_record_is_in_the_contract_and_the_other_way_round(told):
    reader, crawl = told
    page = reader.page(crawl, HOME + "/")
    table = CONTRACT.split("## `page` record")[1].split("## `extract`")[0]
    named = {n for row in re.findall(r"^\| (.+?) \|", table, re.M) for n in re.findall(r"`(\w+)`", row)}
    assert set(page) == named
    extract = CONTRACT.split("## `extract`")[1].split("**Targets")[0]
    assert set(page["extract"]) <= set(re.findall(r"`(\w+)`", extract))


def test_a_page_and_its_place_in_the_site(told):
    reader, crawl = told
    pages = {p["url"].removeprefix(HOME): p for p in reader.pages(crawl)}
    assert {p: pages[p]["depth"] for p in ("/", "/a", "/deep", "/deeper", "/r2", "/orphan")} == {
        "/": 0, "/a": 1, "/deep": 2, "/deeper": 3, "/r2": 1, "/orphan": None}
    assert pages["/twin"]["duplicate_of"] == HOME + "/a" and pages["/a"]["duplicate_of"] is None
    assert pages["/r1"]["redirect_chain"] == [HOME + "/r2", HOME + "/a"] and not pages["/r1"]["redirect_loop"]
    assert pages["/l1"]["redirect_loop"] and pages["/orphan"]["found_by"] == "sitemap"
    assert (pages["/secret"]["reason"], pages["/secret"]["in_sitemap"]) == ("ROBOTS", True)
    assert [f["check"] for f in pages["/"]["extract"]["forms"]] == [
        {"state": "CHECKED", "status": 404}, {"state": "NOT_CHECKED", "why": "POST"},
        {"state": "NOT_CHECKED", "why": "OTHER_HOST"}]
    assert pages["/sitemap.xml"]["sitemap"]["well_formed"] is True
    assert reader.raw(crawl, HOME + "/a") == prose(1).encode() and reader.rendered(crawl, HOME + "/a") is None


def test_links_know_what_their_target_answered(told):
    reader, crawl = told
    links = {k["to"]: k for k in reader.links(crawl) if k["from"] == HOME + "/"}
    assert all(k["in_source"] for k in links.values())
    assert (links[HOME + "/broken"]["to_status"], links[HOME + "/broken"]["internal"]) == (404, True)
    assert links["http://nowhere.test/"]["to_state"] == "FAILED"


def test_the_feed_for_marcus(told):
    reader, crawl = told
    feed = reader.links_feed(crawl)
    assert (feed["contract"], feed["complete"]) == ("arachne-links/1", True)
    pages = {p["url"].removeprefix(HOME): p for p in feed["pages"]}
    assert pages["/r1"]["final_url"] == HOME + "/a" and "/l1" not in pages and "/secret" not in pages
    assert pages["/"]["links_complete"] and {k["place"] for k in pages["/"]["links"]} == {"navigation"}
    assert pages["/broken"]["status"] == 404 and type(pages["/broken"]["status"]) is int
    assert {c["url"]: c["state"] for c in feed["target_checks"]} == {
        "http://other.test/ok": "ok", "http://other.test/no": "not_found", "http://nowhere.test/": "no_such_host",
        "http://10.0.0.1/": "unclear"}


def test_a_page_with_more_links_than_are_kept_does_not_claim_to_be_complete(rig, site, tmp_path):
    site["/"] = "".join(f"<a href='http://x{i}.test/'>x</a>" for i in range(20_001))
    crawl, _ = rig.go()
    reader = Reader(tmp_path / "data", "acme")
    assert reader.links_feed(crawl)["pages"][0]["links_complete"] is False
    reader.close()


def test_the_summary_counts_what_was_spent(told):
    reader, crawl = told
    s = reader.summary(crawl)
    assert s["complete"] and s["requests"] == sum(s["requests_by_purpose"].values())
    assert s["failed"] == {"DNS_FAILED": 1, "REFUSED_ADDRESS": 1} and s["skipped"] == {"ROBOTS": 1}
    assert s["per_1000_pages"]["requests"] > 1000


def test_the_summary_says_how_long_each_export_is(told):
    reader, crawl = told
    want = reader.summary(crawl)["records"]
    assert want == {n: len(list(getattr(reader, n)(crawl))) for n in ("pages", "links", "changes", "robots")}
    assert want["links"] > 5 and want["robots"] == 4


def test_robots_txt_as_the_crawl_went_by_it(rig, site, tmp_path, monkeypatch):
    from arachne import reader as module
    monkeypatch.setattr(module, "ROBOTS_TEXT_MAX", 30)
    text = "\ufeffUser-agent: *\nDisallow: /caf\u00e9\n# " + "x" * 50
    site["/robots.txt"] = (301, {"Location": "http://www.shop.test/robots.txt"}, "")
    site["www.shop.test", "/robots.txt"] = text
    site["other.test", "/robots.txt"] = (503, {}, "busy")
    site["/"] = link("http://other.test/x", "http://nowhere.test/")
    crawl, _ = rig.go(check_external=True)
    reader = Reader(tmp_path / "data", "acme")
    got = {r["host"]: r for r in reader.robots(crawl)}
    assert {h: (r["state"], r["status"], r["text"] and len(r["text"])) for h, r in got.items()} == {
        "shop.test": ("READ", 200, 30), "other.test": ("REFUSED", 503, None),
        "nowhere.test": ("DNS_FAILED", None, None)}
    ours = got["shop.test"]
    assert (ours["url"], ours["final_url"]) == (HOME + "/robots.txt", "http://www.shop.test/robots.txt")
    assert ours["text_truncated"] and ours["text_length"] == len(text) - 1 and text[1:].startswith(ours["text"])
    assert ours["fetched_at"].endswith("Z") and not got["other.test"]["text_truncated"]
    section = CONTRACT.split("## `robots` record")[1].split("## `summary`")[0]
    assert set(ours) == set(re.findall(r"\w+", section.split("{", 1)[1].split("}")[0]))
    reader.close()


def test_a_robots_txt_that_changes_during_the_crawl_leaves_two_records(rig, site, tmp_path):
    rig.door.robots_ttl = 0.3
    site["/robots.txt"] = "User-agent: *\nDisallow: /b\n"
    site["/"] = link("/a")

    def slow(_):
        site["/robots.txt"] = "User-agent: *\nDisallow: /c\n"
        time.sleep(0.4)
        return link("/b", "/c")
    site["/a"], site["/b"] = slow, "b"
    crawl, _ = rig.go()
    reader = Reader(tmp_path / "data", "acme")
    versions = ["/c" in r["text"] for r in reader.robots(crawl)]
    assert versions[0] is False and versions[-1] is True and versions == sorted(versions)
    assert "/b" in site.paths() and "/c" not in site.paths()
    reader.close()


def test_the_fields_that_were_there_before_are_still_there(told):
    """What d5a9fe2c gave, by name: readers were written against it."""
    reader, crawl = told
    assert OLD_SUMMARY <= set(reader.summary(crawl))
    assert OLD_PAGE <= set(reader.page(crawl, HOME + "/"))


OLD_SUMMARY = set("""
v crawl_id previous_crawl_id seed state stopped_by complete created_at finished_at counts pages
skipped failed closed_patterns urls_dropped requests requests_by_purpose wire_bytes renders repeated_after_crash
soft_404_site lastmod_trusted per_1000_pages""".split())
OLD_PAGE = set("""v crawl_id url key kind state reason status outcome fetched_at checked_at ttfb_ms ms wire_bytes
headers redirect_to redirect_chain redirect_loop depth found_on found_by in_sitemap lastmod raw_sha256 rendered_sha256
render soft_404 duplicate_of extract rendered_extract second_look sitemap anchored""".split())


def test_a_reader_sees_one_tenant_and_changes_nothing(told, tmp_path):
    reader, crawl = told
    TenantStore(tmp_path / "data", "zeta").close()
    other = Reader(tmp_path / "data", "zeta")
    for ask in (other.summary, other.links_feed, other.verify, lambda c: list(other.pages(c)),
                lambda c: list(other.links(c)), lambda c: list(other.changes(c)), lambda c: list(other.robots(c)),
                lambda c: other.raw(c, HOME + "/")):
        with pytest.raises(NotFound):
            ask(crawl)
    other.close()
    with pytest.raises(NotFound):
        Reader(tmp_path / "data", "nobody")
    with pytest.raises(sqlite3.OperationalError):
        reader.store.con.execute("DELETE FROM url")


def say(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = cli.main([str(a) for a in argv])
    return code, out.getvalue()


def test_the_command_line_crawls_a_test_site_and_exports_it(site, tmp_path):
    site["/"], site["/a"] = link("/a"), prose(1)
    base = ("--data", tmp_path / "d", "--tenant", "acme")
    ask = ("crawl", *base, "--seed", HOME + "/", "--loopback-test", f"shop.test={site.port}", "--delay", 0)
    code, out = say(*ask)
    crawl = json.loads(out)["crawl_id"]
    assert code == 0 and json.loads(out)["state"] == "COMPLETE"
    code, out = say("export", *base, "--crawl", crawl, "--what", "pages")
    pages = [json.loads(line) for line in out.splitlines()]
    assert [p["url"] for p in pages if p["kind"] == "PAGE"] == [HOME + "/", HOME + "/a"]
    assert say("verify", *base, "--crawl", crawl)[0] == 0
    assert say("kill", "--data", tmp_path / "d", "--scope", "all")[0] == 0
    code, out = say(*ask)
    assert code == 3 and json.loads(out)["state"] == "KILLED"


def test_the_schedule_from_the_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LEDGER_SERVICE_URL", raising=False)
    base = ("--data", tmp_path / "d", "--tenant", "acme")
    code, out = say("site-add", *base, "--seed", HOME + "/", "--every-hours", 24, "--config", '{"max_pages": 9}')
    site = json.loads(out)
    assert code == 0 and (site["id"], site["every_s"]) == ("shop.test", 86400) and '"max_pages": 9' in site["config"]
    assert say("site-remove", *base, "--site", "shop.test") == (0, "")
    assert say("run", "--data", tmp_path / "d")[0] == 2 and "ledger" in capsys.readouterr().err


def test_a_real_crawl_without_the_ledger_is_refused_before_anything_is_opened(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LEDGER_SERVICE_URL", raising=False)
    code, _ = say("crawl", "--data", tmp_path / "d", "--tenant", "acme", "--seed", "http://example.com/")
    assert code == 2 and "ledger" in capsys.readouterr().err and not (tmp_path / "d").exists()


def test_files_named_in_styles_and_srcset_are_asked_for_like_any_other_file(rig, site, tmp_path):
    site["/robots.txt"] = (200, {"Content-Type": "text/plain"}, "User-agent: *\nDisallow: /private/\n")
    site["/"] = ("<style>@import '/gone.css'; p{background:url(/private/x.png)}</style>"
                 "<img src=/a.png srcset='/b.png 2x'><p style='background:url(http://other.test/c.png)'>x")
    site["/a.png"] = site["/b.png"] = (200, {"Content-Type": "image/png"}, "x")
    crawl, _ = rig.go(check_assets=True)
    rows = rig.rows(crawl, "CHECK")
    assert {k: (r["state"], r["status"], r["reason"]) for k, r in rows.items()} == {
        "/gone.css": ("DONE", 404, None), "/private/x.png": ("SKIPPED", None, "ROBOTS"),
        "/a.png": ("DONE", 200, None), "/b.png": ("DONE", 200, None)}
    assert site.paths("other.test") == [] and "/private/x.png" not in site.paths()
    crawl, _ = rig.go()
    assert rig.rows(crawl, "CHECK") == {}, "only when it is asked for"
    crawl, _ = rig.go(check_assets=True, max_requests=4)
    assert rig.store.crawl(crawl)["requests"] <= 4


def test_an_address_with_and_without_its_last_slash_is_two_records(rig, site, tmp_path):
    site["/"] = '<a href="/x">1</a><a href="/x/">2</a><a href="/y">3</a><a href="/y/">4</a>'
    site["/x"] = site["/x/"] = "<title>One</title><p>The same words on both of them.</p>"
    site["/y"] = (301, {"Location": "/y/"}, "")
    site["/y/"] = "<title>Two</title><p>Something else.</p>"
    crawl, _ = rig.go()
    reader = Reader(tmp_path / "data", "acme")
    pages = {p["url"].removeprefix("http://shop.test"): p for p in reader.pages(crawl) if p["kind"] == "PAGE"}
    assert [(u, pages[u]["status"]) for u in ("/x", "/x/", "/y", "/y/")] == [
        ("/x", 200), ("/x/", 200), ("/y", 301), ("/y/", 200)]
    first, second = pages["/x"], pages["/x/"]
    assert first["key"] != second["key"] and (first["duplicate_of"], second["duplicate_of"]) == (None, first["url"])
    reader.close()


def test_the_size_of_a_page_is_told_unpacked(rig, site, tmp_path):
    big = "<title>Big</title>" + "<p>the same words again and again</p>" * 20_000
    site["/"] = (200, {"Content-Encoding": "gzip"}, gzip.compress(big.encode()))
    crawl, _ = rig.go()
    reader = Reader(tmp_path / "data", "acme")
    page = reader.page(crawl, "http://shop.test/")
    assert page["body_bytes"] == len(big) and page["wire_bytes"] < len(big) / 50
    site["/"] = (301, {"Location": "/gone"}, "")
    crawl, _ = rig.go()
    assert [p["body_bytes"] for p in reader.pages(crawl) if p["url"].endswith((".test/"))] == [None]
    reader.close()
