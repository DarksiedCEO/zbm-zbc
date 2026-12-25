"""A whole crawl comes in through the real app: whole or not at all, this client's site only, and nothing of a page is
left behind on any way out."""

from __future__ import annotations

import gzip
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

import crawl_contract
import svc_crawls
from crawl_support import (
    CRAWL, SITE, finish, here, links_of, open_crawl, opened, packed, page, piece, robots, sent, summary, upload,
)
from helpers import rid
from ledger import LedgerNotRecorded

MARK = "Mirabel Quist wrote this review"
SMALL = [page("/", ("/a", "/a")), page("/a", extract={"text": MARK, "links": []})]


@pytest.fixture
def o(hd):
    h = opened(hd)
    yield h
    h.svc.close()


def kept(h) -> str:
    """Everything this service keeps: its log and every file with a name in its data directory."""
    files = [p.read_bytes().decode("utf-8", "replace") for p in Path(h.settings.data_dir).rglob("*") if p.is_file()]
    return "".join(files) + str(list(h.svc.log.iter_records())) + str(h.ledger.events)


def view(h, uid: str) -> dict:
    return h.ok(h.get(f"/tenants/acme/crawls/{uid}"))


# ------------------------------------------------------------------------------------------------ whole or not at all

def test_a_whole_crawl_is_received_and_counted(o):
    pages = [*SMALL, page("/old", state="SKIPPED", reason="ROBOTS", status=None, extract=None, fetched_at=None),
             page("https://elsewhere.example.com/x", kind="CHECK", extract=None),
             page("/sitemap.xml", kind="SITEMAP", extract=None, anchored=False,
                  sitemap={"well_formed": True, "error": None})]
    pages[1]["fetched_at"] = "2026-09-20T10:00:00Z"
    pages[0]["new_field"] = 1
    got = o.ok(upload(o, pages))
    assert got["status"] == "received"
    assert got["received"].pop("check_id").startswith("seo-chk-")
    assert got["received"] == {"records": 5, "pages": 3, "links": 2, "robots": 1, "on_ledger": False,
                               "oldest_page": "2026-09-20T10:00:00Z", "unanchored": 1,
                               "unknown_fields": ["page.new_field"]}
    assert not o.svc.crawl_pieces and not o.svc.crawl_summaries
    again = o.restart()
    assert view(again, got["upload_id"])["status"] == "received"
    again.svc.close()


def refusal(h, code: str, pages: list, links: list | None = None, told: dict | None = None, status: int = 409):
    h.refused(upload(h, pages, links, told), status, code)
    last = h.ok(h.get("/tenants/acme/crawls"))[-1]
    assert (last["status"], last["reason"]) == ("ended", code)
    assert not h.svc.crawl_pieces and h.ledger.of_type("crawl_ended") and MARK not in kept(h)


@pytest.mark.parametrize("over", [{"pages": 1}, {"pages": 3}] + [
    {"records": {"pages": 2, "links": 2, "robots": 1} | {name: n}}
    for name in ("pages", "links", "robots") for n in (0, 9)])
def test_a_cut_export_is_refused(o, over):
    refusal(o, "CRAWL_INCOMPLETE_UPLOAD", SMALL, told=summary(SMALL) | over)


def test_the_ledger_is_asked_whether_the_crawl_took_place(o):
    told = summary(SMALL)
    ended = {"crawl_id": CRAWL, "state": "COMPLETE", "last_root": "a" * 64, "rows": 2, "requests": 3}
    o.ledger.record_event("arachne-end-1", "arachne", "crawl_finished", "arachne", CRAWL, ended, "ended")
    assert o.ok(upload(o, SMALL, told=told))["received"]["on_ledger"] is True
    assert o.ok(upload(o, SMALL, told=told | {"requests": 4}))["received"]["on_ledger"] is False


def test_a_crawl_made_for_another_tenant_opens_nothing(o):
    o.refused(open_crawl(o, summary(SMALL, tenant="globex")), 403, "CRAWL_OTHER_TENANT")
    assert not o.svc.crawls


@pytest.mark.parametrize("broken", [
    {"status": "200"}, {"in_sitemap": 1}, {"kind": "FILE"}, {"state": "LEASED"}, {"crawl_id": "c" + "1" * 24},
    {"key": SITE + "/"}, {"extract": {"text": MARK}}])
def test_one_bad_record_refuses_the_crawl(o, broken):
    refusal(o, "CRAWL_RECORD_INVALID", [page("/"), page("/a") | broken], links=[])


def test_a_missing_field_and_another_version_refuse_the_crawl(o):
    less = page("/a")
    del less["anchored"]
    refusal(o, "CRAWL_RECORD_INVALID", [page("/"), less])
    refusal(o, "CRAWL_VERSION_UNSUPPORTED", [page("/"), page("/a", v="arachne.v3")])


@pytest.mark.parametrize("data", [b"not gzip", packed(SMALL)[:-9], packed(SMALL) + b"x", packed(SMALL) + packed(SMALL),
                                  gzip.compress(b"{broken\n"), gzip.compress(b'{"a": NaN}\n'),
                                  gzip.compress(b"[" * 100_000)])
def test_unreadable_pieces_refuse_the_crawl(o, data):
    uid = o.ok(open_crawl(o, summary(SMALL)), 201)["upload_id"]
    o.ok(piece(o, uid, 1, "pages", data))
    o.refused(finish(o, uid), 409, "CRAWL_PIECES_UNREADABLE")
    assert view(o, uid)["status"] == "ended" and not o.svc.crawl_pieces


# ------------------------------------------------------------------------------------------------ size and number

def test_a_small_file_that_unpacks_into_a_huge_one_is_stopped_early(o, monkeypatch):
    here(monkeypatch)
    monkeypatch.setattr(crawl_contract, "UNPACKED_MAX", 5 * 1024 * 1024)
    uid = o.ok(open_crawl(o, summary(SMALL)), 201)["upload_id"]
    o.ok(piece(o, uid, 1, "pages", gzip.compress(b"\n" * 60 * 1024 * 1024)))
    o.refused(finish(o, uid), 409, "CRAWL_TOO_LARGE")


def test_pages_and_packed_bytes_have_a_limit_and_nothing_is_cut(o, monkeypatch):
    monkeypatch.setattr(svc_crawls, "PAGES_MAX", 1)
    refusal(o, "CRAWL_TOO_LARGE", SMALL)
    monkeypatch.setattr(svc_crawls, "PACKED_MAX", 10)
    uid = o.ok(open_crawl(o, summary(SMALL)), 201)["upload_id"]
    o.refused(piece(o, uid, 1, "pages", packed(SMALL)), 409, "CRAWL_TOO_LARGE")
    assert view(o, uid)["status"] == "ended" and not o.svc.crawl_pieces


def test_one_open_upload_and_so_many_a_day(o, monkeypatch):
    monkeypatch.setattr(svc_crawls, "PER_DAY", 2)
    uid = sent(o, SMALL)
    o.refused(open_crawl(o, summary(SMALL)), 409, "CRAWL_OPEN")
    o.ok(finish(o, uid))
    o.ok(upload(o, SMALL))
    o.refused(open_crawl(o, summary(SMALL)), 429, "CRAWL_DAILY_LIMIT")
    o.clock.advance(days=1, seconds=1)
    o.ok(open_crawl(o, summary(SMALL)), 201)


def test_pieces_come_in_order_and_a_repeated_one_counts_once(o):
    uid = o.ok(open_crawl(o, summary(SMALL)), 201)["upload_id"]
    o.refused(piece(o, uid, 2, "pages", b"x"), 409, "CHUNK_SEQ")
    data, key = packed(SMALL), rid()
    for _ in range(2):
        assert o.ok(piece(o, uid, 1, "pages", data, request_id=key))["next_seq"] == 2
    o.ok(piece(o, uid, 2, "links", packed(links_of(SMALL))))
    o.ok(piece(o, uid, 3, "robots", packed([robots()])))
    assert o.ok(finish(o, uid))["received"]["records"] == 2


# ------------------------------------------------------------------------------------------------ whose, and when

@pytest.mark.parametrize("kind", ["PAGE", "SITEMAP", "PROBE"])
def test_a_page_of_another_site_refuses_the_crawl(o, kind):
    refusal(o, "DOMAIN_NOT_AUTHORIZED", [page("/"), page("https://globex.test/x", kind=kind)])


def test_the_www_twin_is_the_same_site_and_a_subdomain_is_not(o):
    o.ok(upload(o, [page("https://www.acme.test/")], told=summary([page()], seed="https://www.acme.test/")))
    o.refused(open_crawl(o, summary([page()], seed="https://shop.acme.test/")), 403, "DOMAIN_NOT_AUTHORIZED")


@pytest.mark.parametrize(("over", "code"), [
    ({"finished_at": "2026-09-09T17:59:59Z"}, "CRAWL_TOO_OLD"),
    ({"finished_at": "2026-10-09T19:00:00Z"}, "CRAWL_TOO_OLD"),
    ({"finished_at": "yesterday"}, "CRAWL_RECORD_INVALID"), ({"state": "RUNNING"}, "CRAWL_RECORD_INVALID"),
    ({"counts": {"DONE": -1}}, "CRAWL_RECORD_INVALID"), ({"v": "arachne.v1"}, "CRAWL_VERSION_UNSUPPORTED")])
def test_a_summary_that_is_old_unfinished_or_wrong_opens_nothing(o, over, code):
    o.refused(open_crawl(o, summary(SMALL, **over)), 422, code)
    assert not o.svc.crawls and not o.svc.crawl_pieces


def test_the_gates_of_every_check_hold_here_too(o, h):
    h.refused(open_crawl(h, summary(SMALL), tid="zbm", andre=False), 403, "KILLED_CAPABILITY")
    o.refused(open_crawl(o, summary(SMALL), andre=False), 403, "ANDRE_APPROVAL_REQUIRED")
    o.ports.compliance.refuse.add("fc-acme")
    o.refused(open_crawl(o, summary(SMALL)), 409, "COMPLIANCE_NOT_ACTIVATED")
    o.refused(open_crawl(o, summary(SMALL), andre=False, caller="hub"), 403, "CALLER_NOT_ALLOWED")
    assert not o.svc.crawls


def test_one_clients_upload_does_not_exist_for_another(o):
    uid = sent(o, SMALL)
    for answer in (o.get(f"/tenants/globex/crawls/{uid}"), finish(o, uid, tid="globex"),
                   finish(o, uid, tid="globex", step="stop"), piece(o, uid, 3, "pages", b"x", tid="globex")):
        o.refused(answer, 404, "CRAWL_NOT_FOUND")
    assert o.ok(o.get("/tenants/globex/crawls")) == [] and view(o, uid)["status"] == "open"


# ------------------------------------------------------------------------------------------------ nothing left behind

def gone(h, uid: str, files: list) -> None:
    assert all(f.closed for f in files) and not h.svc.crawl_pieces and not h.svc.crawl_summaries
    assert MARK not in kept(h)
    if not h.svc.closed:
        assert view(h, uid)["status"] in ("ended", "interrupted")


def waiting(h) -> tuple[str, list]:
    uid = sent(h, SMALL)
    assert MARK not in kept(h)                      # it waits, and still no named file holds it
    return uid, list(h.svc.crawl_pieces[uid].files.values())


def test_a_stop_drops_the_pieces_even_behind_a_shut_door(o):
    uid, files = waiting(o)
    o.ok(finish(o, uid, step="stop"))
    gone(o, uid, files)
    o.refused(finish(o, uid), 409, "CRAWL_NOT_OPEN")


@pytest.mark.parametrize("switch", ["global", "write", "tenant:acme", "capability:checks"])
@pytest.mark.parametrize("ledger_down", [False, True])
def test_a_stop_switch_drops_them_at_once_recorded_or_not(o, switch, ledger_down):
    uid, files = waiting(o)
    o.ledger.fail = ledger_down
    o.ok(o.switch(switch))
    gone(o, uid, files)


def test_another_tenants_switch_leaves_them(o):
    uid, _files = waiting(o)
    o.ok(o.switch("tenant:globex"))
    assert o.ok(finish(o, uid))["status"] == "received"


def test_shutdown_drops_them_and_the_restart_says_interrupted(o):
    uid, files = waiting(o)
    again = o.restart()
    assert all(f.closed for f in files) and view(again, uid)["status"] == "interrupted"
    again.refused(finish(again, uid), 409, "CRAWL_NOT_OPEN")
    again.ok(upload(again, SMALL))
    again.svc.close()


def test_an_upload_nobody_finishes_is_dropped_by_itself(o, monkeypatch):
    monkeypatch.setattr(svc_crawls, "WAIT_S", 0.5)
    uid = o.ok(open_crawl(o, summary(SMALL)), 201)["upload_id"]
    waited = o.svc.crawl_pieces[uid]
    waited.timer.join(10)
    gone(o, uid, list(waited.files.values()))


def test_a_full_disk_drops_them(o):
    uid, files = waiting(o)
    with open("/dev/full", "wb", buffering=0) as full:           # a real "no space left on device"
        o.svc.crawl_pieces[uid].files["pages"] = full
        o.refused(piece(o, uid, 4, "pages", b"more"), 503, "STORE_UNAVAILABLE")
        assert files[1].closed and files[2].closed
    files[0].close()
    gone(o, uid, files)


def test_a_disk_too_full_to_begin_opens_nothing(o, monkeypatch):
    made = []

    def second_fails(**_kw):
        if made:
            raise OSError(28, "no space")
        made.append(open(os.devnull, "wb"))
        return made[0]
    monkeypatch.setattr(svc_crawls.tempfile, "TemporaryFile", second_fails)
    o.refused(open_crawl(o, summary(SMALL)), 503, "STORE_UNAVAILABLE")
    assert made[0].closed and not o.svc.crawls


@pytest.mark.parametrize("step", ["piece", "finish"])
def test_a_ledger_that_fails_drops_them(o, step):
    uid, files = waiting(o)
    o.ledger.fail = True
    assert (piece(o, uid, 4, "pages", b"x") if step == "piece" else finish(o, uid)).status_code == 503
    o.ledger.fail = False
    o.svc.verify_integrity(force=True, always=True)
    gone(o, uid, files)


def test_a_reader_that_breaks_drops_them(o, monkeypatch):
    uid, files = waiting(o)

    def broken(*_a):
        raise RuntimeError
    here(monkeypatch)
    monkeypatch.setattr(crawl_contract, "check_records", broken)
    assert finish(o, uid).status_code == 500
    gone(o, uid, files)


KILLED = """
import sys, time
from pathlib import Path
sys.path[:0] = [{src!r}, {tests!r}]
from crawl_support import opened, sent
from helpers import Harness
from test_crawl_upload import SMALL
h = opened(Harness(Path({tmp!r}), data_dir={data!r}))
print(sent(h, SMALL), flush=True)
time.sleep(600)
"""


def test_a_killed_process_leaves_nothing(tmp_path):
    tests, data = Path(__file__).parent, tmp_path / "data"
    code = KILLED.format(src=str(tests.parent / "src"), tests=str(tests), tmp=str(tmp_path), data=str(data))
    child = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().startswith("seo-crl-")
        held = [os.readlink(p) for p in Path(f"/proc/{child.pid}/fd").iterdir()]
        assert sum(x.startswith(str(data)) and x.endswith("(deleted)") for x in held) == 3       # they do wait here
        child.send_signal(signal.SIGKILL)
    finally:
        child.kill()
        child.wait(30)
        child.stdout.close()
    left = {p.name: p.read_bytes() for p in data.rglob("*") if p.is_file()}
    assert left and all(MARK.encode() not in body and packed(SMALL)[:40] not in body for body in left.values())
    assert not [name for name in left if name.startswith("tmp")]


def test_nothing_of_a_page_reaches_the_log_or_the_ledger(o):
    o.ok(upload(o, SMALL))
    text = kept(o)
    assert MARK not in text and "Synthetic text" not in text and CRAWL in text


def test_an_unrecorded_opening_leaves_no_file(o, monkeypatch):
    made = []
    real = svc_crawls.Pieces

    def seen(*a):
        made.append(real(*a))
        return made[-1]
    monkeypatch.setattr(svc_crawls, "Pieces", seen)

    def refuse(*_a, **_k):
        raise LedgerNotRecorded("down")
    monkeypatch.setattr(o.ledger, "record_event", refuse)
    assert open_crawl(o, summary(SMALL)).status_code == 503
    assert all(f.closed for f in made[0].files.values()) and not o.svc.crawls
