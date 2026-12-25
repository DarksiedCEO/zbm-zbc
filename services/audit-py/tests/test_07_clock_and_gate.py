"""Round 2, causes 1 and 3 (PLAN-2): a time is used only while two sources agree, and one gate stands before every
record. The rows are those of the red team on 8eb72963; each test names its row."""

import os
import signal
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from clock import ClockUnsure, FixedClock, SystemClock, Timekeeper
from errors import BrokenLog, Refused, Unavailable
from standins import tap, START, Killed, World, order
from store import LOG_NAME, PENDING_NAME, StoreCorrupt
from test_03_walks import STRAIGHT, at, mails, run

JUMPS = [timedelta(days=365), timedelta(days=91), timedelta(days=-1), timedelta(minutes=-6), timedelta(minutes=6)]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


# ---- the keeper itself
def test_the_time_is_sure_only_while_both_agree():
    c = FixedClock(START)
    t = Timekeeper(c)
    assert not t.sure and t.stamp() is None  # nothing heard since the start
    with pytest.raises(ClockUnsure):
        t.now()
    t.heard(START, c.counted())
    c.advance(days=40)
    assert t.now() == START + timedelta(days=40)
    for wrong in (timedelta(minutes=6), timedelta(minutes=-6)):
        c.at += wrong
        assert not t.sure
        c.at -= wrong
        assert t.sure
    c.at -= timedelta(seconds=2)
    assert t.now() == c.at  # a small correction is the time


def test_a_slow_answer_does_not_say_what_time_it_is():
    c = FixedClock(START)
    t = Timekeeper(c)
    asked = c.counted()
    c.advance(seconds=61)
    t.heard(START, asked)
    assert not t.sure


def test_a_pause_the_counting_clock_missed_makes_the_time_unsure_until_the_ledger_is_heard(w):
    desk, job = at(w, "DELIVERED")
    w.clock.sleep(hours=8)
    assert desk.health()["why"] == "CLOCK_UNSURE"
    w.clock.advance(minutes=6)
    desk.tick()  # a beat brings the fresh time
    assert desk.health()["ok"] and desk.book.jobs[job].state == "DELIVERED"


def test_the_counting_clock_counts_while_the_machine_sleeps_where_it_can():
    c = SystemClock()
    if hasattr(time, "CLOCK_BOOTTIME"):
        assert abs(c.counted() - time.clock_gettime(time.CLOCK_BOOTTIME)) < 5
    a = c.counted()
    assert c.counted() >= a


# ---- A1, A12, A29: one wrong tick
@pytest.mark.parametrize("jump", JUMPS)
@pytest.mark.parametrize("state", ["CONTRACT", "PAYMENT", "RELEASE", "DELIVERY", "DELIVERED"])
def test_one_wrong_tick_changes_nothing_and_costs_no_time(w, state, jump):
    desk, job = at(w, state)
    if state == "PAYMENT":
        run(w, desk)
    right, calls, live = w.clock.at, dict(w.count), len(w.live)
    w.clock.at = right + jump
    desk.nudge(job)
    desk.tick()
    j = desk.book.jobs[job]
    assert j.state == state and desk.view(job)["waits_for"] == ["CLOCK_UNSURE"] and len(w.live) == live
    assert {k: v for k, v in w.count.items() if k != "ledger.record"} == {
        k: v for k, v in calls.items() if k != "ledger.record"
    }
    assert [r["at"] for r in desk.log.records if r["at"] and abs(_t(r["at"]) - w.clock.true) > timedelta(days=60)] == []
    w.clock.at = right
    desk.nudge(job)
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and w.wrong == [] and len(mails(w, "report_is_ready")) == 1


def _t(text):
    from clock import parse_iso

    return parse_iso(text)


def test_a_wrong_clock_for_a_month_alerts_once_and_ends_nothing(w):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    w.clock.at += timedelta(days=400)
    for _ in range(30):
        desk.tick()
        w.clock.advance(days=1)
    alerts = [r for r in desk.log.records if r["kind"] == "desk_alert"]
    assert desk.book.jobs[job].state == "PAYMENT" and len(alerts) == 1 and desk.health()["why"] == "CLOCK_UNSURE"
    w.clock.at = w.clock.true
    w.pay(w.invoice(desk, job))
    desk.tick()
    assert desk.book.jobs[job].state not in ("PAYMENT", "CLOSING")


@pytest.mark.parametrize("state,to", [("CONTRACT", "CLOSING"), ("RELEASE", "REFUND_DUE"), ("DELIVERY", "REFUND_DUE")])
def test_a_stop_needs_no_time(w, state, to):
    desk, job = at(w, state)
    w.clock.at += timedelta(days=400)
    tap(desk, "stop", job, desk.book.jobs[job].n)
    desk.tick()
    j = desk.book.jobs[job]
    assert j.state == to and [r for r in desk.log.records if r["kind"] == "act"][-1]["at"] is None
    w.clock.at = w.clock.true
    run(w, desk, times=2)
    assert j.since is not None and j.since >= START  # counted from the first sure record after it


def test_a6_two_seconds_back_before_the_link(w):
    desk, job = at(w, "DELIVERY")
    w.clock.at -= timedelta(seconds=2)
    desk.tick()
    assert desk.book.jobs[job].state == "DELIVERED" and desk.book.jobs[job].hold is None


# ---- G2: a start while the ledger is silent
def test_a_start_with_a_silent_ledger_does_nothing_says_so_and_goes_on_by_itself(w):
    desk, job = at(w, "DELIVERY")
    desk.close()
    w.always["ledger.record"] = "silent"
    before = {k: v for k, v in w.count.items() if k != "ledger.record"}
    desk = w.desk()
    for _ in range(5):
        desk.tick()
        w.clock.advance(hours=1)
    assert (desk.health()["ok"], desk.health()["why"]) == (False, "NOT_CHECKED_YET")
    assert {k: v for k, v in w.count.items() if k != "ledger.record"} == before
    with pytest.raises(Unavailable):
        tap(desk, "stop", job, desk.book.jobs[job].n)
    with pytest.raises(Unavailable):
        desk.take(order("order-0002", client="shop-2"))
    w.always.clear()
    desk.tick()
    assert desk.health()["ok"] and desk.book.jobs[job].state == "DELIVERED"


def test_an_old_disk_that_starts_with_a_silent_ledger_is_found_out_when_it_answers(w, tmp_path):
    import shutil

    desk, job = at(w, "CONTRACT")
    shutil.copytree(w.folder, tmp_path / "old")
    w.walk(desk, job, to="ACCESS")
    desk.close()
    shutil.rmtree(w.folder)
    shutil.copytree(tmp_path / "old", w.folder)
    w.always["ledger.record"] = "silent"
    desk = w.desk()
    desk.tick()
    w.always.clear()
    with pytest.raises(BrokenLog, match="KNOWS_MORE"):
        desk.tick()
    assert desk.health()["ok"] is False


# ---- the format
def test_a_log_of_the_first_round_is_refused(w):
    from store import RecordLog

    Path(w.folder).mkdir()
    log = RecordLog(w.folder)
    log.append("job_taken", "2027-01-04T09:00:00Z", {"job": "aj-1"})
    with pytest.raises(BrokenLog, match="LOG_FORMAT_UNKNOWN"):
        w.desk()


def test_two_new_logs_are_never_the_same_log(tmp_path):
    a, b = World(tmp_path / "a"), World(tmp_path / "b")
    assert a.desk().log.epoch != b.desk().log.epoch


# ---- A31: a crash in the middle of a line
def _torn(w, cut):
    """The process dies after ``cut`` bytes of the next log line."""
    desk, job = at(w, "AUDIT")
    log = Path(w.folder, LOG_NAME)
    w.point = lambda name: None
    real = desk.log.append_prepared

    def die(rec, line):
        with open(log, "ab") as fh:
            fh.write((line + b"\n")[:cut])
        raise Killed("torn")

    desk.log.append_prepared = die
    with pytest.raises(Killed):
        desk.tick()
    desk.log.append_prepared = real
    desk.close()
    return job, log


@pytest.mark.parametrize("cut", [1, 100, -1])
def test_a31_a_torn_line_is_completed_from_the_line_set_aside(w, cut):
    job, log = _torn(w, cut)
    raw = log.read_bytes()
    tail = raw[raw.rfind(b"\n") + 1 :]
    desk = w.desk()
    (side,) = Path(w.folder).glob("*.torn-*")
    assert side.read_bytes() == tail and desk.log.verify() and not Path(w.folder, PENDING_NAME).exists()
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


@pytest.mark.parametrize("how", ["other bytes", "no line aside", "damaged before", "line of another place"])
def test_a31_any_other_torn_end_still_refuses(w, how):
    _, log = _torn(w, 50)
    raw, pending = log.read_bytes(), Path(w.folder, PENDING_NAME)
    if how == "other bytes":
        log.write_bytes(raw[:-1] + b"#")
    elif how == "no line aside":
        pending.unlink()
    elif how == "damaged before":
        log.write_bytes(raw.replace(b"CONTRACT", b"CONTRACX", 1))
    else:
        first = raw.split(b"\n")[0]
        pending.write_bytes(first)
        log.write_bytes(raw[: raw.rfind(b"\n") + 1] + first[:40])
    left = log.read_bytes()
    with pytest.raises(StoreCorrupt):
        w.desk()
    assert log.read_bytes() == left  # nothing was cut


def test_a31_a_real_process_killed_in_the_middle_of_a_write(w):
    desk, job = at(w, "AUDIT")
    desk.close()
    pid = os.fork()
    if pid == 0:
        desk = w.desk()
        real = os.pwrite

        def half(fd, data, off):
            real(fd, data[:100], off)
            os.kill(os.getpid(), signal.SIGKILL)

        os.pwrite = half
        desk.tick()
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == -signal.SIGKILL
    with pytest.raises(BrokenLog):  # the child's own start wrote records on ITS ledger, which died with it
        w.desk()
    assert list(Path(w.folder).glob("*.torn-*"))


# ---- A25 to A28: two threads
def _thread(fn):
    out = []

    def go():
        try:
            out.append(("ok", fn()))
        except BaseException as exc:  # noqa: BLE001 - the test looks at it
            out.append((type(exc).__name__, str(exc)))

    t = threading.Thread(target=go)
    t.start()
    return t, out


@pytest.mark.parametrize("silent", [False, True])
def test_a25_a_stop_set_aside_by_a_silent_ledger_stops_the_move(w, silent):
    desk, job = at(w, "RELEASE")
    j = desk.book.jobs[job]
    tap(desk, "release", job, j.n, sha256=j.report_sha)
    real = desk.near.compliance.read

    def read(client):
        desk.near.compliance.read = real
        if silent:
            w.faults["ledger.record"] = ["silent"]
        t, _ = _thread(lambda: tap(desk, "stop", job, j.n))
        t.join()
        return real(client)

    desk.near.compliance.read = read
    desk.tick()
    assert w.states_of(desk, job)[-1] == "REFUND_DUE" and w.live == []


def test_a26_a_stop_during_a_silent_call_does_not_wait_for_the_next_try(w):
    desk, job = at(w, "DELIVERY")
    j = desk.book.jobs[job]
    for _ in range(4):  # the wait has grown to an hour
        w.faults["mail.send"] = ["silent"]
        desk.nudge(job)
        desk.tick()
    real = desk.near.mail.send

    def send(key, body):
        desk.near.mail.send = real
        tap(desk, "stop", job, j.n)
        w.faults["mail.send"] = ["silent"]
        return real(key, body)

    desk.near.mail.send = send
    desk.nudge(job)
    desk.tick()
    assert j.state == "REFUND_DUE" and j.stopped and not j.link_lives


def test_a27_close_waits_for_the_record_that_is_being_written(w):
    desk, job = at(w, "CONTRACT")
    real, inside, go = desk.log.write_pending, threading.Event(), threading.Event()

    def slow(line):
        inside.set()
        go.wait(5)
        real(line)

    desk.log.write_pending = slow
    writer, wrote = _thread(lambda: desk.cancel(job))
    assert inside.wait(5)
    closer, _ = _thread(desk.close)
    closer.join(0.2)
    assert closer.is_alive()
    go.set()
    writer.join(5)
    closer.join(5)
    assert wrote[0][0] == "ok" and not Path(w.folder, PENDING_NAME).exists()
    new = w.desk()
    assert new.book.jobs[job].cancelled
    with pytest.raises((Unavailable, Refused)):
        desk.cancel(job) or tap(desk, "stop", job, 1)
    new.tick()
    new.close()
    w.desk().close()


def test_a28_health_and_view_answer_while_orders_come_in(w):
    desk = w.desk()
    stop = threading.Event()
    wrong = []

    def ask():
        while not stop.is_set():
            try:
                desk.health()
            except RuntimeError as exc:
                wrong.append(str(exc))

    t, _ = _thread(ask)
    for i in range(19):
        desk.take(order(f"order-1{i:03}", client=f"shop-x{i}"))
    stop.set()
    t.join(5)
    assert wrong == []


@pytest.mark.parametrize("says_time, most", [(True, 1), (False, 26)])
def test_the_ledger_is_heard_hourly_and_a_record_is_made_only_when_it_does_not_say_the_time(w, says_time, most):
    w.says_time = says_time
    desk = w.desk()
    for _ in range(24 * 6):
        desk.tick()
        w.clock.advance(minutes=10)
    beats = [r for r in desk.log.records if r["kind"] == "beat"]
    assert 23 <= w.heard <= 26 and desk.health()["ok"] and most - 3 <= len(beats) <= most
