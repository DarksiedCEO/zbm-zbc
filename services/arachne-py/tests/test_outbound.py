import ast
import gzip
import threading
import time
from pathlib import Path

import pytest

from arachne.control import Control
from arachne.outbound import Loopback, Outbound, retry_after
from arachne.urls import parse
from primitives.fetch import PRODUCT_TOKEN

SRC = Path(__file__).resolve().parents[1] / "src/arachne"


@pytest.fixture
def door(tmp_path, site):
    return make(tmp_path, site)


def make(tmp_path, site, **kw):
    sites = {n: site.port for n in ("shop.test", "www.shop.test", "other.test")}
    return Outbound(Control(tmp_path), **{"min_delay": 0, "timeout_s": 1, "backoff": 0.02,
                                          "loopback": Loopback(sites), **kw})


def get(door, url, tries=40, **kw):
    sent = []

    def count(purpose):
        sent.append(purpose)
        return True
    for _ in range(tries):
        got = door.get(parse(url), tenant="acme", crawl="c1", count=count, wait_s=5, **kw)
        if got.state != "WAIT":
            break
        time.sleep(min(got.wait, 0.5))
    got.sent = sent
    return got


DOORS = {"outbound.py": "the web", "seo_client.py": "our own seo-py, at the one address the operator gave"}


def test_no_other_module_can_open_a_connection():
    network = {"socket", "ssl", "httpx", "httpcore", "http", "urllib.request", "asyncio", "ftplib", "requests"}
    for path in SRC.glob("*.py"):
        found = set()
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                found |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                found |= {node.module or ""} | {f"{node.module}.{a.name}" for a in node.names}
        opened = {f for f in found if f in network or f.split(".")[0] in network - {"http"} or "Fetcher" in f}
        assert not opened or path.name in DOORS, f"{path.name}: {opened}"


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost/", "http://[::1]/", "http://10.0.0.1/",
                                 "http://169.254.169.254/latest/meta-data/", "http://2130706433/",
                                 "http://[::ffff:127.0.0.1]/", "http://shop.test:8080/"])
@pytest.mark.parametrize("testing", [True, False])
def test_private_addresses_are_refused_with_and_without_the_test_setting(tmp_path, site, url, testing):
    door = make(tmp_path, site) if testing else Outbound(Control(tmp_path), timeout_s=1, backoff=0.02)
    got = get(door, url)
    assert got.state.removeprefix("ROBOTS_") in ("REFUSED_ADDRESS", "REFUSED_URL", "REFUSED_PORT") and site.seen == []


def test_without_the_test_setting_a_name_that_points_at_loopback_is_refused(tmp_path, site, monkeypatch):
    door = Outbound(Control(tmp_path), timeout_s=1, backoff=0.02)
    monkeypatch.setattr("primitives.fetch.socket.getaddrinfo", lambda h, p, **k: [(2, 1, 6, "", ("127.0.0.1", p))])
    assert get(door, "http://shop.test/").state == "ROBOTS_REFUSED_ADDRESS" and site.seen == []


def test_the_test_setting_takes_test_names_only(monkeypatch):
    for name in ("shop.com", "localhost", "test", "127.0.0.1"):
        with pytest.raises(ValueError):
            Loopback({name: 8000})
    monkeypatch.setattr("arachne.outbound.system_resolver", lambda host, port: ["93.184.216.34"])
    with pytest.raises(OSError, match="no names are looked up"):
        Loopback({"shop.test": 8000}).resolve("example.com", 80)


def test_the_full_speed_setting_is_for_test_sites_only(tmp_path):
    with pytest.raises(ValueError):
        Outbound(Control(tmp_path), min_delay=0.5)


def test_robots_is_read_first_and_once(door, site):
    site["/robots.txt"] = (200, {"Content-Type": "text/plain"}, "User-agent: *\nDisallow: /no\n")
    site["/yes"] = "yes"
    assert get(door, "http://shop.test/yes").body == b"yes"
    assert get(door, "http://shop.test/no").state == "BLOCKED_BY_ROBOTS"
    assert [p for _, p, _, _ in site.seen] == ["/robots.txt", "/yes"]
    assert all(PRODUCT_TOKEN in h["User-Agent"] for _, _, h, _ in site.seen)


def test_robots_that_changes_is_obeyed_after_its_term(tmp_path, site):
    door = make(tmp_path, site, robots_ttl=0.3)
    site["/robots.txt"] = "User-agent: *\nDisallow:\n"
    site["/a"] = "a"
    assert get(door, "http://shop.test/a").state == "OK"
    site["/robots.txt"] = "User-agent: *\nDisallow: /a\n"
    time.sleep(0.35)
    assert get(door, "http://shop.test/a").state == "BLOCKED_BY_ROBOTS"


@pytest.mark.parametrize("status, state", [(404, "OK"), (403, "OK"), (500, "ROBOTS_REFUSED"), (429, "ROBOTS_REFUSED"),
                                           (503, "ROBOTS_REFUSED")])
def test_what_a_missing_or_failing_robots_file_means(tmp_path, site, status, state):
    door = make(tmp_path, site)
    site["/robots.txt"] = (status, {}, "")
    site["/a"] = "a"
    assert get(door, "http://shop.test/a").state == state
    assert site.paths() == (["/a"] if state == "OK" else [])


def test_robots_behind_a_redirect_is_read_and_into_a_private_address_is_not(tmp_path, site):
    door = make(tmp_path, site)
    site["/robots.txt"] = (301, {"Location": "http://www.shop.test/robots.txt"}, "")
    site["www.shop.test", "/robots.txt"] = "User-agent: *\nDisallow: /a\n"
    assert get(door, "http://shop.test/a").state == "BLOCKED_BY_ROBOTS"
    site["other.test", "/robots.txt"] = (302, {"Location": "http://169.254.169.254/robots.txt"}, "")
    assert get(door, "http://other.test/a").state == "ROBOTS_REFUSED_ADDRESS"


def test_one_request_at_a_time_per_host_whatever_the_number_of_workers(tmp_path, site):
    door = make(tmp_path, site)

    def slow(_):
        time.sleep(0.03)
        return "x"
    site["*"] = slow
    site["www.shop.test", "*"] = slow
    names = [f"http://{h}/{i}" for i in range(4) for h in ("shop.test", "www.shop.test")]
    threads = [threading.Thread(target=get, args=(door, u, 200)) for u in names]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(site.paths()) + len(site.paths("www.shop.test")) == 8 and site.most_open == 1


def test_crawl_delay_sets_the_pace_across_a_restart(tmp_path, site):
    site["/robots.txt"] = "User-agent: *\nCrawl-delay: 0.4\n"
    site["*"] = "x"
    door = make(tmp_path, site)
    for i in range(2):
        get(door, f"http://shop.test/{i}")
    door.control.close()
    get(make(tmp_path, site), "http://shop.test/2")
    times = [t for *_, t in site.seen]
    assert len(times) == 4 and min(b - a for a, b in zip(times, times[1:])) >= 0.39


def test_back_off_doubles_and_ends_with_the_first_good_answer(tmp_path):
    now = [100.0]
    c = Control(tmp_path, clock=lambda: now[0])
    waits = []
    for _ in range(4):
        assert c.reserve("h", 1, 10) == 0
        c.finish("h", 1, "hard", 5)
        waits.append(c.reserve("h", 1, 10))
        now[0] += waits[-1]
    assert waits == [5, 10, 20, 40]
    assert c.reserve("h", 1, 10) == 0
    c.finish("h", 1, "ok", 5)
    assert c.reserve("h", 1, 10) == 1 and c.host("h")["hard"] == 0
    c.close()


def test_a_page_that_always_fails_does_not_silence_the_host(tmp_path):
    now = [100.0]
    c = Control(tmp_path, clock=lambda: now[0])
    for _ in range(30):
        assert c.reserve("h", 1, 10) == 0
        c.finish("h", 1, "soft", 5)
        assert (wait := c.reserve("h", 1, 10)) <= 40
        now[0] += wait
    assert c.host("h")["hard"] == 0
    c.close()


def test_a_busy_host_is_not_handed_out_and_a_clock_set_back_does_not_freeze_it(tmp_path):
    now = [100_000.0]
    c = Control(tmp_path, clock=lambda: now[0])
    assert c.reserve("h", 1, 10) == 0 and c.reserve("h", 1, 10) > 0
    now[0] += 11
    assert c.reserve("h", 1, 10) == 0, "a holder that died gives its turn back in time"
    c.finish("h", 1, "ok", 5)
    now[0] -= 95_000
    assert c.reserve("h", 1, 10) == 0
    c.close()


def test_the_sites_own_delay_holds_even_when_the_one_who_asked_last_died(tmp_path):
    now = [100_000.0]
    c = Control(tmp_path, clock=lambda: now[0])
    c.set_delay("h", 60)
    now[0] += 60
    assert c.reserve("h", 1, 10) == 0
    now[0] += 11                                       # its turn has run out, and it never said how it went
    assert c.reserve("h", 1, 10) == 49
    c.close()


def test_retry_after_is_obeyed_in_both_forms(door, site):
    assert retry_after("7", 0) == 7 and retry_after("Thu, 01 Jan 1970 00:01:00 GMT", 10) == 50
    assert retry_after("soon", 0) is None and retry_after("-3", 0) is None and retry_after("9" * 40, 0) == 999999999
    site["/a"] = (503, {"Retry-After": "120"}, "")
    assert get(door, "http://shop.test/a").status == 503
    assert door.reserve("shop.test") > 110


@pytest.mark.parametrize("scope, key", [("all", ""), ("fetch", ""), ("tenant", "acme"), ("crawl", "c1"),
                                        ("host", "shop.test")])
def test_each_switch_stops_the_request_before_it_is_sent(door, site, scope, key):
    door.control.kill(scope, key)
    got = get(door, "http://shop.test/")
    assert got.state == "KILLED" and site.seen == [] and got.sent == [], "nor is one counted that was not sent"
    door.control.lift(scope, key)
    assert get(door, "http://shop.test/").state == "OK"


def test_switches_of_others_do_not_stop_it_and_a_file_or_an_unreadable_table_does(door, site):
    for scope, key in (("tenant", "zeta"), ("crawl", "c2"), ("host", "other.test"), ("render", "")):
        door.control.kill(scope, key)
    assert get(door, "http://shop.test/").state == "OK"
    door.control.kill_file.touch()
    assert get(door, "http://shop.test/").state == "KILLED"
    door.control.kill_file.unlink()
    door.control.con.execute("DROP TABLE kill")
    assert get(door, "http://shop.test/").state == "KILLED"


def test_a_switch_stops_a_body_that_is_still_coming(tmp_path, site):
    door = make(tmp_path, site, timeout_s=20)

    def drip(h):
        h.send_response(200)
        h.end_headers()
        door.control.kill("all")
        for _ in range(2000):
            h.wfile.write(b"x")
            h.wfile.flush()
            time.sleep(0.01)
    site["/robots.txt"] = ""
    site["/a"] = drip
    assert get(door, "http://shop.test/a").state == "KILLED"


def test_hostile_answers_are_bounded(door, site):
    bomb = gzip.compress(b"0" * 30_000_000)

    def endless(h):
        h.send_response(200)
        h.end_headers()
        while True:
            h.wfile.write(b"x" * 65536)

    def trickle(h):
        h.send_response(200)
        h.end_headers()
        for _ in range(100):
            h.wfile.write(b"x")
            h.wfile.flush()
            time.sleep(0.1)
    site["/bomb"] = (200, {"Content-Encoding": "gzip"}, bomb)
    site["/endless"], site["/trickle"] = endless, trickle
    site["/stacked"] = (200, {"Content-Encoding": "gzip, gzip"}, gzip.compress(gzip.compress(b"x")))
    site["/broken"] = (200, {"Content-Encoding": "gzip"}, b"\x1f\x8bnonsense")
    states = {p: get(door, "http://shop.test" + p, max_bytes=100_000) for p in
              ("/bomb", "/endless", "/trickle", "/stacked", "/broken")}
    assert {p: a.state for p, a in states.items()} == {
        "/bomb": "TOO_LARGE", "/endless": "TOO_LARGE", "/trickle": "TIMEOUT", "/stacked": "UNSUPPORTED_ENCODING",
        "/broken": "PROTOCOL_ERROR"}
    assert all(a.status == 200 and a.body is None for a in states.values())


def test_a_redirect_is_handed_back_not_followed(door, site):
    site["/a"] = (301, {"Location": "http://169.254.169.254/x"}, "")
    got = get(door, "http://shop.test/a")
    assert (got.state, got.status, got.redirect_to) == ("OK", 301, "http://169.254.169.254/x")
    site["/b"] = (302, {"Location": "javascript:alert(1)"}, "")
    got = get(door, "http://shop.test/b")
    assert (got.state, got.status, got.headers["location"]) == ("OK", 302, "javascript:alert(1)")


def test_the_target_of_a_redirect_is_not_asked_for(door, site):
    site["/a"], site["/b"] = (301, {"Location": "/b"}, ""), "b"
    assert get(door, "http://shop.test/a").redirect_to == "http://shop.test/b" and site.paths() == ["/a"]


def test_a_body_nobody_reads_stays_on_the_server(door, site):
    site["/film"] = (200, {"Content-Type": "video/mp4"}, b"x" * 2_000_000)
    got = get(door, "http://shop.test/film")
    assert (got.state, got.status, got.wire_bytes, got.body) == ("OK", 200, 0, b"")
    assert got.headers["content-length"] == "2000000"


def test_validators_are_sent_and_304_comes_back(door, site):
    site["/a"] = lambda h: (304, {}, "") if h.headers["If-None-Match"] == '"7"' else (200, {"ETag": '"7"'}, "a")
    assert get(door, "http://shop.test/a").headers["etag"] == '"7"'
    assert get(door, "http://shop.test/a", validators={"If-None-Match": '"7"'}).status == 304


def test_first_byte_and_last_byte_are_timed_apart(door, site):
    def slow_body(h):
        h.send_response(200)
        h.send_header("Content-Length", "2")
        h.end_headers()
        h.wfile.write(b"a")
        h.wfile.flush()
        time.sleep(0.3)
        h.wfile.write(b"b")
    site["/a"] = slow_body
    got = get(door, "http://shop.test/a")
    assert got.ms - got.ttfb_ms >= 250


def test_budget_for_robots_but_none_for_the_page(door, site):
    for _ in range(2):
        got = door.get(parse("http://shop.test/"), tenant="acme", crawl="c1", count=lambda p: p == "robots", wait_s=1)
    assert got.state == "BUDGET" and [p for _, p, _, _ in site.seen] == ["/robots.txt"]


def test_no_budget_no_request(door, site):
    got = door.get(parse("http://shop.test/"), tenant="acme", crawl="c1", count=lambda _: False, wait_s=1)
    assert got.state == "BUDGET" and site.seen == [] and door.reserve("shop.test") == 0
