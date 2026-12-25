"""The desk comes to rest for the nightly backup, proves its store and begins again."""

import threading
import time

import httpx
import integrity
import pytest
from kept_files import CannotSay, KeptFiles
from net import Net
from ports import Silent
from rounds import Rounds
from standins import World, order
from test_03_walks import at
from test_06_real_parts import RealWorld
from test_20_andre_desk import Desk
from test_21_server_start import good, wrong


def wait_for(what, seconds=5.0):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end
        time.sleep(0.005)


def rounds(tick, **kw):
    return Rounds(tick, 0.005, threading.Event(), **kw)


# ---- rest
def test_at_rest_nothing_begins_and_the_look_that_runs_comes_to_its_end():
    inside, go_on, n = threading.Event(), threading.Event(), []

    def tick():
        n.append(1)
        inside.set()
        go_on.wait(5)

    r = rounds(tick)
    r.start()
    inside.wait(5)
    assert r.pause_and_drain(0.05) is False and r.backup_state()["ready_for_backup"] is False
    assert r.leaves() and r._cut.is_set()
    with pytest.raises(RuntimeError):
        r.resume()
    go_on.set()
    assert r.pause_and_drain(5) is True
    state, count = r.backup_state(), len(n)
    assert state == {"pause_requested": True, "inflight_ticks": 0, "thread_alive": True, "ready_for_backup": True}
    time.sleep(0.05)
    assert len(n) == count
    r.resume()
    assert not r._cut.is_set() and not r.leaves()
    wait_for(lambda: len(n) > count)
    r.stop()
    r._thread.join(5)
    assert not r.alive() and r.backup_state()["ready_for_backup"] is False
    with pytest.raises(RuntimeError):
        r.resume()


def test_started_at_rest_it_waits_for_the_word(tmp_path):
    n = []
    r = rounds(lambda: n.append(1), resting=True)
    r.start()
    time.sleep(0.05)
    assert n == [] and r.pause_and_drain(1)
    r.resume()
    wait_for(lambda: n)
    r.stop()
    r._thread.join(5)


def test_a_round_ends_after_the_look_that_runs(tmp_path):
    w = World(tmp_path / "d")
    desk = w.desk()
    for i in range(4):
        desk.take(order(f"order-{i:04}", client=f"shop-{i}"))
    looked = []
    look = desk.worker.look
    desk.worker.look = lambda job: looked.append(job) or look(job)
    desk.worker.leaves = lambda: len(looked) >= 1
    desk.tick()
    assert len(looked) == 1
    desk.worker.leaves = lambda: False
    desk.tick()
    assert set(looked) == set(desk.book.jobs)


# ---- a long question is cut
class Slow(httpx.BaseTransport):
    def __init__(self):
        self.asked, self.answer = threading.Event(), threading.Event()

    def handle_request(self, request):
        self.asked.set()
        self.answer.wait(5)
        return httpx.Response(200, json={"a": 1})


def test_a_long_question_is_not_waited_for_once_it_is_cut():
    cut, line = threading.Event(), Slow()
    net = Net("https://x.example", {}, line, cut=cut)
    got = []

    def ask():
        try:
            got.append(net.ask("POST", "/x", limit=200, body={}))
        except Silent as s:
            got.append(s.code)

    t = threading.Thread(target=ask)
    t.start()
    line.asked.wait(5)
    began = time.monotonic()
    cut.set()
    t.join(5)
    assert got == ["CUT_SHORT"] and time.monotonic() - began < 2
    line.asked.clear()
    ask()
    assert got[1] == "CUT_SHORT" and not line.asked.is_set()  # nothing new is asked either
    line.answer.set()
    cut.clear()
    ask()
    assert got[2].json() == {"a": 1}


def test_a_refusal_of_the_line_is_the_same_with_and_without_the_cut():
    def broken(request):
        raise httpx.ConnectError("no")

    for cut in (None, threading.Event()):
        with pytest.raises(Silent, match="NO_ANSWER"):
            Net("https://x.example", {}, httpx.MockTransport(broken), cut=cut).ask("GET", "/x", limit=5)


# ---- is the store whole?
def real(tmp_path, state="RELEASE"):
    w = RealWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to=state)
    return w, desk, job


def test_a_whole_store_is_green_and_asking_changes_nothing(tmp_path):
    w, desk, _ = real(tmp_path)
    lines, events = len(desk.log), len(w.events)
    said = integrity.check(desk)
    assert said["status"] == "green" and said["problems"] == [] and said["files"] > 3
    assert (len(desk.log), len(w.events)) == (lines, events)
    w.close()


@pytest.mark.parametrize(
    "what", ["log", "report changed", "order gone", "ledger more", "ledger less", "silent", "pending"]
)
def test_a_store_that_is_not_whole_is_red(tmp_path, what):
    from pathlib import Path

    w, desk, job = real(tmp_path)
    j, folder = desk.book.jobs[job], Path(w.folder)
    if what == "log":
        path = folder / "audit_log.jsonl"
        path.write_bytes(path.read_bytes()[:-3] + b"}}\n")
    elif what == "report changed":
        (folder / "jobs" / job / "report" / j.report_sha).write_bytes(b"other")
    elif what == "order gone":
        (folder / "jobs" / job / "order" / j.order_sha).unlink()
    elif what == "ledger more":
        w.events["aj-log.zz.9"] = {**next(iter(w.events.values())), "event_id": "aj-log.zz.9"}
    elif what == "ledger less":
        w.events.popitem()
    elif what == "silent":
        w.always["ledger.record"] = "silent"
    else:
        (folder / "pending.line").write_bytes(b"{}")
    word = {
        "log": "LOG_NOT_WHOLE",
        "report changed": "FILES_NOT_WHOLE",
        "order gone": "FILES_NOT_WHOLE",
        "ledger more": "THE_LEDGER_KNOWS_MORE_THAN_THIS_DISK",
        "ledger less": "THE_LEDGER_DOES_NOT_KNOW_THIS_LOG",
        "silent": "LEDGER_SILENT",
        "pending": "A_LINE_IS_NOT_FINISHED",
    }[what]
    said = integrity.check(desk)
    assert said["status"] == "red" and word in said["problems"], said


def test_the_check_needs_both_tokens(tmp_path):
    desk, _ = at(World(tmp_path / "d"), "ACCESS")
    d = Desk(desk)
    path = "/audit/v1/integrity"
    status, _, body = d.ask("GET", path, whole=True)
    assert status == 200 and b'"files"' in body
    assert d.ask("GET", path, whole=True, token=None)[0] == 403
    assert d.ask("GET", path, whole=True, service=None)[0] == 401
    assert d.ask("POST", path, {}, whole=True)[0] == 405


# ---- size
def test_the_folder_never_outgrows_what_the_backup_takes(tmp_path):
    k = KeptFiles(tmp_path / "k", max_total_bytes=100, max_files=3)
    first = k.put("aj-1", "order", b"a" * 40)
    k.put("aj-1", "request", b"b" * 40)
    with pytest.raises(CannotSay, match="limit"):
        k.put("aj-1", "report", b"c" * 40)
    k.put("aj-2", "order", b"d")
    with pytest.raises(CannotSay, match="as many files"):
        k.put("aj-2", "request", b"e")
    assert k.put("aj-1", "order", b"a" * 40) == first  # the same again is no new file
    k.delete_job("aj-1")
    k.put("aj-2", "request", b"e")
    k.close()


def test_the_two_new_settings(tmp_path):
    import config

    env = good(tmp_path)
    c = config.load(env)
    assert (c.restored_from, c.store_mb) == (None, None)
    c = config.load({**env, "AUDIT_RESTORED_SET": "cold-" + "0a" * 16, "AUDIT_STORE_MB": "6"})
    assert (c.restored_from, c.store_mb) == ("cold-" + "0a" * 16, 6)
    for name, value in (("AUDIT_RESTORED_SET", "yes"), ("AUDIT_STORE_MB", "0"), ("AUDIT_STORE_MB", "many")):
        (said,) = wrong({**env, name: value})
        assert said.startswith(name + " is wrong")
