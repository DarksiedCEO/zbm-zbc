"""The process that judges a crawl: what it may use, what it is given, and that nothing it does stops the service."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import crawl_judge
from crawl_support import finish, opened, page, sent, upload

SMALL = [page("/", ("/a",)), page("/a")]


@pytest.fixture
def o(hd):
    h = opened(hd)
    yield h
    h.svc.close()


@pytest.fixture
def children(monkeypatch) -> list:
    """The processes that were started, with their environment as it was then."""
    seen, real = [], crawl_judge.apart

    def watched(files, job, started):
        def told(child):
            until = time.monotonic() + 60                       # before that it is still a copy of this process
            while b"crawl_judge.py" not in Path(f"/proc/{child.pid}/cmdline").read_bytes() and time.monotonic() < until:
                time.sleep(0.01)
            seen.append((child, Path(f"/proc/{child.pid}/environ").read_bytes()))
            started(child)
        return real(files, job, told)
    monkeypatch.setattr(crawl_judge, "apart", watched)
    return seen


def large(n: int) -> dict:
    """A page of 10 MB. Reading alone has to hold it, before any rule runs."""
    p = page(f"/large-{n}")
    p["extract"]["blocks"] = [p["extract"]["blocks"][0] | {"text": "w" * 10_000_000}]
    return p


def ended(h, uid: str, reason: str) -> None:
    got = next(c for c in h.ok(h.get("/tenants/acme/crawls")) if c["upload_id"] == uid)
    assert (got["status"], got["reason"]) == ("ended", reason)
    assert not (h.svc.annexes.root / uid).exists() and not h.svc.crawl_children and not h.svc.checks
    assert h.ok(upload(h, SMALL))["status"] == "received"                      # and the next one is judged


def test_a_crawl_that_needs_too_much_memory_is_refused_and_the_service_goes_on(o, monkeypatch):
    """The bound itself, whatever the rules need: 190 MB of text cannot be held within 180 MB. A small crawl can."""
    uid = sent(o, [large(n) for n in range(19)])
    with monkeypatch.context() as m:
        m.setattr(crawl_judge, "MEMORY_MAX", 180_000_000)
        o.refused(finish(o, uid), 409, "CRAWL_TOO_HEAVY")
        ended(o, uid, "CRAWL_TOO_HEAVY")


def test_the_real_limit_is_put_on_the_child(o, monkeypatch):
    """Read from the system while the child waits for its job."""
    def limit(child) -> int:
        line = next(x for x in Path(f"/proc/{child.pid}/limits").read_text().splitlines() if "address space" in x)
        return int(soft) if (soft := line.split()[3]) != "unlimited" else -1
    seen, real = [], crawl_judge.apart

    def watched(files, job, started):
        def told(child):
            until = time.monotonic() + 60
            while limit(child) != crawl_judge.MEMORY_MAX and time.monotonic() < until:
                time.sleep(0.05)
            seen.append(limit(child))
            started(child)
        return real(files, job, told)
    monkeypatch.setattr(crawl_judge, "apart", watched)
    o.ok(upload(o, SMALL))
    assert seen == [1024 ** 3]


def test_a_crawl_that_takes_too_long_is_refused(o, monkeypatch, children):
    uid = sent(o, SMALL)
    with monkeypatch.context() as m:
        m.setattr(crawl_judge, "SECONDS_MAX", 0.01)
        o.refused(finish(o, uid), 409, "CRAWL_TOO_HEAVY")
    assert children[0][0].returncode == -9
    ended(o, uid, "CRAWL_TOO_HEAVY")


def test_a_child_that_the_system_ends_is_a_refusal(o, monkeypatch):
    uid, real = sent(o, SMALL), crawl_judge.apart
    with monkeypatch.context() as m:
        m.setattr(crawl_judge, "apart", lambda files, job, _started: real(files, job, lambda child: child.kill()))
        o.refused(finish(o, uid), 409, "CRAWL_TOO_HEAVY")
    ended(o, uid, "CRAWL_TOO_HEAVY")


def test_a_second_crawl_is_told_to_come_back_and_loses_nothing(o):
    uid, request = sent(o, SMALL), "11111111-1111-4111-8111-111111111111"
    with o.svc.crawl_judging:                                                   # another client's crawl is judged now
        o.refused(finish(o, uid, request_id=request), 503, "CRAWL_JUDGE_BUSY")
        assert o.ok(o.get(f"/tenants/acme/crawls/{uid}"))["status"] == "open"
    assert o.ok(finish(o, uid, request_id=request))["status"] == "received"


@pytest.mark.parametrize("stop", ["switch", "close"])
def test_a_stop_ends_the_child_at_once(o, monkeypatch, children, stop):
    uid, real = sent(o, SMALL), o.svc._crawl_on_ledger

    def meanwhile(told):
        o.ok(o.switch("tenant:acme")) if stop == "switch" else o.svc.close()
        return False if stop == "close" else real(told)
    monkeypatch.setattr(o.svc, "_crawl_on_ledger", meanwhile)
    assert finish(o, uid).status_code in (403, 503)
    assert children[0][0].returncode == -9 and not o.svc.checks
    assert not (o.svc.annexes.root / uid).exists() and not o.svc.crawl_judging.locked()


def test_the_child_gets_no_setting_or_token(o, monkeypatch, children):
    monkeypatch.setenv("SEO_SERVICE_TOKEN", "synthetic-secret")
    o.ok(upload(o, SMALL))
    names = {x.split(b"=")[0] for x in children[0][1].split(b"\0") if x}
    assert names == {b"PATH", b"MALLOC_ARENA_MAX"}


def test_the_child_ends_with_the_service():
    ends, held = os.pipe()
    with open(os.devnull, "rb") as none:
        child = subprocess.Popen(
            [sys.executable, "-B", "-s", crawl_judge.__file__, str(crawl_judge.MEMORY_MAX), str(ends),
             *[str(none.fileno())] * 3], stdin=subprocess.PIPE, stdout=subprocess.PIPE, pass_fds=(ends, none.fileno()))
        os.close(ends)
        with child:
            try:
                with pytest.raises(subprocess.TimeoutExpired):
                    child.wait(3)                                               # it waits for its job
                os.close(held)                          # as when the service is killed
                assert child.wait(60) == 1
            finally:
                child.kill()


def test_a_fault_of_ours_is_an_error_and_names_only_the_place(o, monkeypatch):
    uid = sent(o, SMALL)
    with monkeypatch.context() as m:
        m.setattr(crawl_judge, "STREAMS", ("pages", "links"))                   # the child is given one file too few
        assert finish(o, uid).status_code == 500
    assert not o.svc.crawl_judging.locked() and not o.svc.checks


def test_an_annex_folder_that_cannot_be_made_is_the_stores_fault(o):
    uid = sent(o, SMALL)
    o.svc.annexes.root.parent.mkdir(exist_ok=True)
    o.svc.annexes.root.write_text("a file where the folder should be")
    o.refused(finish(o, uid), 503, "STORE_UNAVAILABLE")
