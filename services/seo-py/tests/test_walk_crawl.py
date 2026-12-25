"""The whole chain with the real programs on loopback: Arachne crawls a made-up site, the crawl is sent, seo-py judges
it in its child process, and the client's document and annex are checked against what was planted (walk_sites.py) and
against what was never seen. What is real and what stands in: walk_house.py."""

from __future__ import annotations

import csv
import io
import json
import signal
import threading
import time
from pathlib import Path

import pytest

import crawl_report
from walk_house import House, Sender
from walk_sites import PATHS, faulty, healthy, html, sitemap

pytestmark = pytest.mark.local_http
TITLES = {name: words for name, (words, _do) in crawl_report.RULES.items()}


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    yield from _house(tmp_path_factory.mktemp("walk"))


@pytest.fixture
def house(tmp_path):
    """For the cases that stop seo-py or change it."""
    yield from _house(tmp_path)


def _house(folder: Path):
    h = House(folder)
    try:
        h.start()
        h.release()
        yield h
    finally:
        h.close()


class Outcome:
    """What the client gets, read as he would read it."""

    def __init__(self, house: House, sender: Sender, answer) -> None:
        assert answer.status_code == 200, answer.text
        got = answer.json()
        self.received = got["received"]
        check = house.did("GET", f"/tenants/{sender.tid}/checks/{self.received['check_id']}")
        self.states = {x["rule"]: x for x in check["result"]["rules"]}
        self.document = house.document(sender.tid, check["check_id"]).replace("` ", "").replace(" `", "")
        text = house.annex(sender.tid, sender.upload, len(check["result"]["annex"])).replace("\ufeff", "")
        rows = [r for r in csv.reader(io.StringIO(text)) if r[0] != "rule"]
        self.faults = {(r[0], r[2]) for r in rows if r[1] != "NOT JUDGED"}
        self.clean = self._part("Judged in full, and none found:")
        self.partly, self.unknown = self._part("PARTLY CHECKED."), self._part("NOT CHECKED. This")

    def _part(self, head: str) -> dict[str, str]:
        """Rule -> its line, of one list of the document."""
        section = self.document[:self.document.index("\n## Not checked")]
        if head not in section:
            return {}
        block = section[section.index(head):].split("\n\n")[1]
        lines = [x.removeprefix("- ") for x in block.splitlines()]
        return {name: x for name, words in TITLES.items() for x in lines if x.startswith(words.strip("`") + ":")}


def walk(house: House, tid: str, *more: str) -> Outcome:
    crawl, _state = house.crawled(house.crawling(tid, *more))
    sender = Sender(house, tid, crawl)
    return Outcome(house, sender, sender.all())


def every_rule_is_said_once(got: Outcome) -> None:
    found = {name for name, x in got.states.items() if x["found"]}
    parts = [found, set(got.clean), set(got.partly), set(got.unknown)]
    assert set.union(*parts) == set(TITLES) and sum(map(len, parts)) == len(TITLES)


# ------------------------------------------------------------------------------------------------ sound, and faulty

def test_a_healthy_site_is_accused_of_nothing(shared):
    shared.client("sound")
    healthy(shared.web, "sound.test")
    got = walk(shared, "sound")
    every_rule_is_said_once(got)
    assert not got.faults and not any(x["found"] for x in got.states.values())
    assert "No fault was found in what could be judged." in got.document
    assert got.clean["thin_page"].endswith(f"none in {len(PATHS)}.") and not got.unknown
    assert set(got.partly) == {"bot_content_differs"}                       # a sample of pages is looked at twice
    assert "its origin is not proved" not in got.document                    # both programs told the same ledger


def test_every_planted_fault_is_found_and_nothing_else(shared):
    shared.client("broken")
    wrong, looks = faulty(shared.web, "broken.test")
    got = walk(shared, "broken")
    every_rule_is_said_once(got)
    assert got.faults == wrong
    assert not looks & {address for _rule, address in got.faults}
    for rule, address in wrong:
        assert f"{TITLES[rule]}: 1 found." in got.document.replace("`", "") and address in got.document, rule
    refused = "the site refused our crawler (1)"                             # /members: nobody knows what it says
    assert not [name for name in got.clean if name in ("thin_page", "tel_dead", "title_multiple", "nap_mismatch")]
    assert refused in got.partly["title_multiple"] and refused in got.partly["nap_mismatch"]


# ------------------------------------------------------------------------------------------------ not seen is not clean

def text(body: str) -> tuple:
    return 200, {"Content-Type": "text/plain"}, body


def test_a_site_that_refuses_us_is_not_called_clean(shared):
    shared.client("wall")
    shared.web["wall.test", "*"] = 403, {}, "<title>Access denied</title>"
    got = walk(shared, "wall")
    every_rule_is_said_once(got)
    about_answers = {"server_error", "robots_unreachable", "robots_blocks_search", "redirect_chain", "huge_page"}
    assert set(got.clean) <= about_answers
    assert "could not read a single page" in got.document and "No fault was found" not in got.document
    assert "nothing of this kind" not in got.document


def test_a_site_that_shuts_everybody_out_by_robots_txt_is_not_called_clean(shared):
    shared.client("shut")
    healthy(shared.web, "shut.test")
    shared.web["shut.test", "/robots.txt"] = text("User-agent: *\nDisallow: /\n")
    got = walk(shared, "shut")
    every_rule_is_said_once(got)
    assert got.faults == {("robots_blocks_search", "http://shut.test/")}
    assert set(got.clean) == {"robots_unreachable"} and "could not read a single page" in got.document
    asked = [path for host, path in shared.web.asked if host == "shut.test"]
    assert set(asked) <= {"/robots.txt"}                                     # and we kept out


def test_a_site_whose_robots_txt_is_down_is_not_called_clean(shared):
    shared.client("down")
    healthy(shared.web, "down.test")
    shared.web["down.test", "/robots.txt"] = 503, {}, ""
    got = walk(shared, "down")
    every_rule_is_said_once(got)
    assert got.faults == {("robots_unreachable", "http://down.test/robots.txt")} and not got.clean


def test_a_site_that_refuses_most_pages_says_so_in_every_rule(shared):
    shared.client("half")
    healthy(shared.web, "half.test")
    for path in PATHS[1:]:
        shared.web["half.test", path] = 403, {}, "<title>No</title>"
    got = walk(shared, "half")
    every_rule_is_said_once(got)
    about_answers = {"server_error", "robots_unreachable", "robots_blocks_search", "robots_blocks_listed",
                     "redirect_loop", "robots_sitemap_dead", "sitemap_unreadable", "redirect_chain", "huge_page"}
    assert set(got.clean) <= about_answers and not got.faults
    assert f"refused at {len(PATHS) - 1} of them" in got.document


def test_a_crawl_that_stopped_at_its_limit_calls_nothing_clean_but_robots_txt(shared):
    shared.client("limit")
    healthy(shared.web, "limit.test")
    got = walk(shared, "limit", "--max-pages", "4")
    every_rule_is_said_once(got)
    assert set(got.clean) == {"robots_unreachable", "robots_blocks_search"} and not got.faults
    assert "stopped before the end, so the rest of the site is not known" in got.document


# ------------------------------------------------------------------------------------------------ cut off, two at once

def test_a_crawl_that_was_killed_goes_on_and_ends_as_if_nothing_had_happened(house):
    house.client("cut")
    wrong, _looks = faulty(house.web, "cut.test")
    house.web.hold = threading.Event()
    first = house.crawling("cut")
    until = time.monotonic() + 60
    while len(house.web.asked) <= 9 and time.monotonic() < until:
        time.sleep(0.05)
    first.send_signal(signal.SIGKILL)
    first.communicate()
    house.web.hold.set()
    house.web.hold = None
    crawl = _only_crawl(house, "cut")
    half = Sender(house, "cut", crawl)
    assert half.summary["state"] == "RUNNING" and half.opens().json()["detail"] == "CRAWL_RECORD_INVALID"
    again, state = house.crawled(house.crawling("cut", crawl=crawl))
    assert (again, state) == (crawl, "COMPLETE")
    sender = Sender(house, "cut", crawl)
    got = Outcome(house, sender, sender.all())
    assert got.faults == wrong


def _only_crawl(house: House, tid: str) -> str:
    """The number of the crawl that was cut off, as the evidence ledger knows it."""
    (one,) = {e["subject_id"] for e in house.near.events if e["event_type"] == "crawl_started"}
    return one


def test_two_clients_at_once_get_each_his_own(house):
    for tid in ("left", "right"):
        house.client(tid)
    wrong, _looks = faulty(house.web, "left.test")
    healthy(house.web, "right.test")
    runs = {tid: house.crawling(tid) for tid in ("left", "right")}
    senders = {tid: Sender(house, tid, house.crawled(run)[0]) for tid, run in runs.items()}
    for s in senders.values():
        assert s.opens().status_code == 201
        s.pieces()
    answers, gate = {}, threading.Barrier(2)

    def finish(tid: str) -> None:
        gate.wait()
        answers[tid] = senders[tid].finish()
    both = [threading.Thread(target=finish, args=(tid,)) for tid in senders]
    for t in both:
        t.start()
    for t in both:
        t.join(300)
    left, right = (Outcome(house, senders[tid], answers[tid]) for tid in ("left", "right"))
    assert sum(s.busy > 0 for s in senders.values()) == 1                    # one was told to come back, and did
    assert left.faults == wrong and not right.faults
    assert "right.test" not in left.document and "left.test" not in right.document
    other = house.ask("GET", f"/tenants/right/crawls/{senders['left'].upload}/annex/1", andre=True)
    assert other.status_code == 404


# ------------------------------------------------------------------------------------------------ seo-py fails

def test_seo_py_killed_while_it_judges_leaves_nothing_and_a_new_upload_ends_well(house):
    house.client("again")
    wrong, _looks = faulty(house.web, "again.test")
    crawl, _state = house.crawled(house.crawling("again"))
    sender = Sender(house, "again", crawl)
    assert sender.opens().status_code == 201
    sender.pieces()
    lost = threading.Thread(target=_swallow, args=(sender.finish,))
    lost.start()
    child = _child_of(house)
    house.kill()
    lost.join(60)
    until = time.monotonic() + 30
    while _alive(child) and time.monotonic() < until:
        time.sleep(0.05)
    assert not _alive(child)                                                 # the judging child went with the service
    house.start()
    seen = house.did("GET", f"/tenants/again/crawls/{sender.upload}")
    assert seen["status"] == "interrupted" and not house.did("GET", "/tenants/again/checks")
    assert not list((house.folder / "seo").rglob("*.csv.gz"))
    second = Sender(house, "again", crawl)
    assert Outcome(house, second, second.all()).faults == wrong
    assert len(house.did("GET", "/tenants/again/checks")) == 1


def _swallow(act) -> None:
    try:
        act()
    except Exception as exc:
        assert "Transport" in "".join(c.__name__ for c in type(exc).__mro__), exc


def _child_of(house: House) -> int:
    until = time.monotonic() + 60
    while time.monotonic() < until:
        for stat in Path("/proc").glob("[0-9]*/stat"):
            if _parent(stat) == house.program.pid:
                return int(stat.parent.name)
    raise AssertionError("no child judged the crawl")


def _parent(stat: Path) -> int | None:
    try:
        return int(stat.read_text().rsplit(")", 1)[1].split()[1])
    except OSError:
        return None                                                          # it ended while we looked


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def test_a_crawl_too_heavy_is_refused_and_the_next_client_is_served(house):
    """The bound is lowered so that a small site can pass it: 150 pages with 192,000 wide letters each hold 115 MB."""
    house.kill()
    house.start(memory=80_000_000)
    for tid in ("heavy", "light"):
        house.client(tid)
    healthy(house.web, "light.test")
    paths = [f"/long-{n}" for n in range(150)]
    house.web["heavy.test", "/"] = html("/", 0, body="".join(f'<a href="{p}">{p}</a> ' for p in paths))
    for n, path in enumerate(paths):
        house.web["heavy.test", path] = html(path, n, body=f"<p>\U0001f600{'w' * 4_800}</p>" * 40)
    house.web["heavy.test", "/sitemap.xml"] = sitemap("heavy.test", paths)
    crawl, state = house.crawled(house.crawling("heavy"))
    sender = Sender(house, "heavy", crawl)
    r = sender.all()
    assert state == "COMPLETE" and (r.status_code, r.json()["detail"]) == (409, "CRAWL_TOO_HEAVY")
    seen = house.did("GET", f"/tenants/heavy/crawls/{sender.upload}")
    assert (seen["status"], seen["reason"]) == ("ended", "CRAWL_TOO_HEAVY")
    assert not house.did("GET", "/tenants/heavy/checks")                    # no half document
    assert not walk(house, "light").faults


def test_no_page_text_reaches_the_ledger_or_the_logs_of_seo_py(shared):
    held = json.dumps(shared.near.events) + (shared.folder / "seo.log").read_text()
    for private in ("times before", "Riverside", "303-555", "100 Example Street"):
        assert private not in held, private
    assert "crawl_received" in held
