"""The log and the ledger: a line is on the ledger before it is in the log; a line set aside is completed, never lost,
never doubled. Acceptance test 13 (two processes, an old disk) is here too."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from errors import BrokenLog, Unavailable
from book import Book
from standins import START, FixedClock, World, order
from store import LOG_NAME, PENDING_NAME, DataDirBusy, StoreCorrupt

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def lines(w):
    return Path(w.folder, LOG_NAME).read_bytes().splitlines() if Path(w.folder, LOG_NAME).exists() else []


def test_a_silent_ledger_stops_everything_and_the_line_is_completed_later(w):
    desk = w.desk()
    w.faults["ledger.record"] = ["silent"]
    with pytest.raises(Unavailable):
        desk.take(order())
    assert lines(w) == [] and desk.book.jobs == {}
    job = desk.take(order())
    assert list(desk.book.jobs) == [job] and len(lines(w)) == 1 and not Path(w.folder, PENDING_NAME).exists()


def test_the_line_is_on_the_disk_before_the_ledger_hears_of_it(w, _fsync_is_counted):
    desk = w.desk()
    seen = []
    real = desk.journal.ledger.record
    desk.journal.ledger.record = lambda *a: (
        seen.append((len(_fsync_is_counted), Path(w.folder, PENDING_NAME).exists())),
        real(*a),
    )
    desk.take(order())
    assert seen == [(2, True)] and len(_fsync_is_counted) == 3  # file and folder first, then the log line


def test_a_lost_answer_of_the_ledger_changes_nothing(w):
    desk = w.desk()
    job = desk.take(order())
    w.faults["ledger.record"] = ["lost", "lost", "lost"]
    for _ in range(6):
        desk.tick()
        w.clock.advance(minutes=2)
    assert desk.book.jobs[job].state == "CONTRACT" and desk.health()["ok"]
    assert [e for e in w.events if e.startswith("aj.")] == [f"aj.{job}.1"]
    desk.close()
    w.desk().close()


def test_every_line_has_its_anchor_and_every_move_its_event(w):
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job)
    anchors = [e for e in w.events.values() if e["event_type"] == "log_anchor"]
    assert len(anchors) == len(lines(w))
    moves = [e for e in w.events if e.startswith(f"aj.{job}.")]
    assert len(moves) == desk.book.jobs[job].n


def test_the_state_after_a_restart_is_the_state_before_it(w):
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="RELEASE")
    before = desk.book.jobs
    desk.close()
    desk = w.desk()
    assert desk.book.jobs == before


@pytest.mark.parametrize("cut", ["last line gone", "log gone", "older copy", "changed line"])
def test_13_a_log_behind_or_beside_the_ledger_does_not_start(w, tmp_path, cut):
    desk = w.desk()
    job = desk.take(order())
    desk.tick()
    old = tmp_path / "old"
    shutil.copytree(w.folder, old)
    w.walk(desk, job, to="INVOICE")
    desk.close()
    log = Path(w.folder, LOG_NAME)
    raw = log.read_bytes()
    if cut == "last line gone":
        log.write_bytes(raw[: raw[:-1].rindex(b"\n") + 1])
    elif cut == "log gone":
        log.unlink()
    elif cut == "older copy":
        shutil.rmtree(w.folder)
        shutil.copytree(old, w.folder)
    else:
        log.write_bytes(raw.replace(b"CONTRACT", b"CONTRACX", 1))
    with pytest.raises((BrokenLog, StoreCorrupt), match="chain|hash" if cut == "changed line" else "KNOWS_MORE"):
        w.desk()
    log.write_bytes(raw)  # the newer disk back in its place: it starts, the lock was given back
    w.desk().close()


def test_13_an_old_disk_that_would_write_its_own_next_line_is_stopped_by_the_ledger(w, tmp_path):
    """The old disk also has a line set aside. Its seq is taken on the ledger, by another line."""
    desk = w.desk()
    job = desk.take(order())
    old = tmp_path / "old"
    w.faults["ledger.record"] = ["silent"]
    desk.tick()
    shutil.copytree(w.folder, old)
    pending = (old / PENDING_NAME).read_bytes()
    w.clock.advance(minutes=5)
    w.walk(desk, job, to="INVOICE")
    desk.close()
    shutil.rmtree(w.folder)
    shutil.copytree(old, w.folder)
    Path(w.folder, PENDING_NAME).write_bytes(pending)
    with pytest.raises(BrokenLog):
        w.desk()


def test_13_a_log_the_ledger_has_never_seen_does_not_start(w):
    desk = w.desk()
    desk.take(order())
    desk.close()
    w.events.clear()
    with pytest.raises(BrokenLog):
        w.desk()


def test_13_a_second_process_does_not_start(w):
    desk = w.desk()
    with pytest.raises(DataDirBusy):
        w.desk()
    child = "import sys; sys.path.insert(0, sys.argv[1]); from store import DataDirLock; DataDirLock(sys.argv[2])"
    run = subprocess.run([sys.executable, "-B", "-c", child, SRC, w.folder], capture_output=True, text=True, timeout=60)
    assert run.returncode != 0 and "DataDirBusy" in run.stderr
    desk.close()
    w.desk().close()


def test_a_clock_that_runs_back_writes_no_earlier_time(w):
    desk = w.desk()
    job = desk.take(order())
    w.clock.advance(days=2)
    desk.tick()
    w.clock.at = START
    w.accept(desk, job)
    desk.nudge(job)
    desk.tick()
    times = [r["at"] for r in desk.log.records]
    assert times == sorted(times) and desk.book.jobs[job].state == "CLEARANCE"
    assert isinstance(w.clock, FixedClock) and os.path.exists(w.folder)


def test_a_second_record_first_completes_the_one_that_was_set_aside(w):
    desk = w.desk()
    job = desk.take(order())
    w.faults["ledger.record"] = ["", "lost"]
    move = {"job": job, "n": 1, "from": "TAKEN", "to": "CONTRACT", "event": "yes", "why": "X", "proof": "0"}
    with pytest.raises(Unavailable):
        desk.journal.commit("moved", "2027-01-04T09:00:00Z", move)
    desk.journal.commit("cancel", "2027-01-04T09:00:00Z", {"job": job})
    assert [r["kind"] for r in desk.log.records] == ["job_taken", "moved", "cancel"]
    assert desk.book.jobs[job].state == "CONTRACT" and desk.book.jobs[job].cancelled


@pytest.mark.parametrize("line", [b"not json", b"{}", b"[]"])
def test_a_line_set_aside_that_is_not_ours_stops_the_start(w, line):
    desk = w.desk()
    desk.take(order())
    desk.close()
    Path(w.folder, PENDING_NAME).write_bytes(line)
    with pytest.raises(BrokenLog, match="DOES_NOT_FIT"):
        w.desk()


def test_a_line_set_aside_for_another_place_in_the_log_stops_the_start(w):
    desk = w.desk()
    desk.take(order())
    first = lines(w)[0]
    desk.tick()
    desk.close()
    Path(w.folder, PENDING_NAME).write_bytes(first)
    with pytest.raises(BrokenLog, match="DOES_NOT_FIT"):
        w.desk()
    assert first == lines(w)[0]


@pytest.mark.parametrize("change", [{"to": "DELIVERY"}, {"from": "CONTRACT", "to": "CLEARANCE"}, {"n": 2}])
def test_a_move_that_is_not_in_the_table_is_never_applied(w, change):
    desk = w.desk()
    job = desk.take(order())
    book = Book()
    book.apply(desk.log.records[0])
    move = {"job": job, "n": 1, "from": "TAKEN", "to": "CONTRACT", **change}
    with pytest.raises(BrokenLog, match="MOVE_NOT_ALLOWED"):
        book.apply({"kind": "moved", "at": "2027-01-04T09:00:00Z", "data": move})
    assert book.jobs[job].state == "TAKEN"
