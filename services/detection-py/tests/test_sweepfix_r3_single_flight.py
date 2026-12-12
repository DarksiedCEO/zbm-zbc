"""Falcon sweep fixes, round 3 (Dec 11 2026): rt-siphon on 7506c76 and rt-gremlin info.

C3 (rt-siphon, Medium): with the global lock gone, K overlapping cold-start re-check syncs each read every ledger page
(K=40, 120 pages: 4,800 reads). Rule: overlapping syncs share ONE in-flight read sequence (single-flight):
- total ledger reads for K overlapping syncs stay about one reader's, never K times it;
- barrier: a sync returns only on a flight whose final read was issued after the sync started, so it sees every
  entry written before it started (a sync arriving during the final read reads again);
- no lock is held across a read; a sync waiting on a flight is bounded by its own deadline (503, progress kept);
- the flight's error reaches every sync sharing it, each with its own message tail; a crashed flight never wedges
  later syncs.

C2 (rt-gremlin, Info): a huge int for a seconds setting is a ValueError, never an OverflowError.
Fakes and loopback only."""

from __future__ import annotations

import threading
import time

import pytest

import rr_recheck
from store_connector.compliance import HttpCompliance
from store_connector.config import Secret
from store_connector.ledger import LedgerUnreadable
from test_sweepfix_c3_recheck_sync import CursorOnlyIndex


class Counting:
    """A ledger of ``total`` entries with seqs 0..total-1; every read sleeps ``pause`` and is counted."""

    def __init__(self, total, pause=0.0):
        self.total, self.pause, self.reads, self.lock = total, pause, 0, threading.Lock()

    def read_events(self, after, limit):
        with self.lock:
            self.reads += 1
            total = self.total
        time.sleep(self.pause)
        start = 0 if after is None else after + 1
        return [{"seq": s} for s in range(start, min(total, start + limit))]

    def record(self, *a, **k):
        raise AssertionError("no writes")


def _run_all(svc, k):
    out, start = [], threading.Barrier(k)

    def one():
        start.wait(5)
        try:
            svc._sync()
            out.append("ok")
        except rr_recheck.RecheckError as e:
            out.append(e.reason)

    ths = [threading.Thread(target=one) for _ in range(k)]
    for t in ths:
        t.start()
    for t in ths:
        t.join(30)
    return out


@pytest.mark.parametrize("k", [2, 10, 40])
def test_overlapping_cold_syncs_share_one_read_sequence(monkeypatch, k):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 5)
    pages = 20
    led = Counting(pages * 5 + 1, pause=0.005)
    svc = rr_recheck.RecheckService(ledger=led)
    svc._index = CursorOnlyIndex()
    out = _run_all(svc, k)
    assert out == ["ok"] * k and svc._index.cursor == pages * 5
    one_reader = pages + 1
    assert led.reads <= 2 * one_reader, f"{led.reads} ledger reads for {k} syncs (one reader needs {one_reader})"


def test_a_sync_arriving_during_the_final_read_reads_again_and_sees_later_entries(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 5)
    led = Counting(3)
    svc = rr_recheck.RecheckService(ledger=led)
    svc._index = CursorOnlyIndex()
    waiting, late_done = threading.Event(), threading.Event()
    orig_await = svc._await_flight

    def watched(fl, timeout):
        waiting.set()
        return orig_await(fl, timeout)

    svc._await_flight = watched
    orig_read = led.read_events
    late = []

    def read(after, limit):
        page = orig_read(after, limit)        # the leader's final (short) read is issued here
        if not late:
            late.append(threading.Thread(target=lambda: (svc._sync(), late_done.set()), daemon=True))
            late[0].start()                   # a sync arrives while that read is in flight ...
            assert waiting.wait(5)
            with led.lock:
                led.total = 5                 # ... after two more entries were written
        return page

    led.read_events = read
    svc._sync()
    assert late_done.wait(5)
    assert svc._index.cursor == 4             # the late sync read again: it saw the entries written before it began
    assert led.reads == 2


def test_a_sync_waiting_on_a_stuck_flight_is_bounded_by_its_own_deadline():
    release, entered = threading.Event(), threading.Event()

    def read(after, limit):
        entered.set()
        release.wait(10)
        return []

    led = type("L", (), {"read_events": staticmethod(read), "record": None})()
    svc = rr_recheck.RecheckService(ledger=led, sync_deadline_s=0.5)
    a = threading.Thread(target=svc._sync, daemon=True)
    a.start()
    assert entered.wait(5)
    t0 = time.monotonic()
    with pytest.raises(rr_recheck.RecheckError) as e:
        svc._sync()
    took = time.monotonic() - t0
    release.set()
    a.join(5)
    assert (e.value.http_status, e.value.reason) == (503, "LEDGER_UNAVAILABLE")
    assert "progress is kept" in e.value.message and took < 0.5 + 1.0


def test_the_flights_error_reaches_every_sharer_with_its_own_tail():
    # Edited (rt-blackout int7 Q-SF4-2, Dec 12 2026; for red-team review): a sharer with at least one page read
    # (PAGE_READ_S, 10 s, for a ledger client that states none) left now retries once in a new flight. The sync
    # deadline here is 5 s, so the sharer has less than a page read left and still gets the flight's own error, and
    # the ledger is read exactly once (test_recheck_flight_deadline.py covers the retry).
    waiting = threading.Event()
    reads = []

    def read(after, limit):
        reads.append(after)
        assert waiting.wait(5)                # the second sync has joined the flight
        raise LedgerUnreadable("down")

    led = type("L", (), {"read_events": staticmethod(read), "record": None})()
    svc = rr_recheck.RecheckService(ledger=led, sync_deadline_s=5.0)
    assert svc.sync_deadline_s < rr_recheck.PAGE_READ_S
    orig_await = svc._await_flight

    def watched(fl, timeout):
        waiting.set()
        return orig_await(fl, timeout)

    svc._await_flight = watched
    got = {}

    def leader():
        try:
            svc._sync()
        except rr_recheck.RecheckError as e:
            got["leader"] = e

    a = threading.Thread(target=leader, daemon=True)
    a.start()
    time.sleep(0.05)
    with pytest.raises(rr_recheck.RecheckError) as e:
        svc._sync(after_write=True)
    a.join(5)
    assert (got["leader"].http_status, got["leader"].reason) == (503, "LEDGER_UNAVAILABLE")
    assert "nothing was stored" in got["leader"].message
    assert (e.value.http_status, e.value.reason) == (503, "LEDGER_UNAVAILABLE")
    assert e.value.message.startswith("the evidence ledger could not be read; ")
    assert "may be recorded" in e.value.message
    assert len(reads) == 1, "the sharer read the ledger itself instead of sharing the flight's error"


def test_a_crashed_flight_never_wedges_later_syncs():
    calls = []

    def read(after, limit):
        calls.append(after)
        if len(calls) == 1:
            raise RuntimeError("a bug in the ledger client")
        return []

    led = type("L", (), {"read_events": staticmethod(read), "record": None})()
    svc = rr_recheck.RecheckService(ledger=led)
    with pytest.raises(RuntimeError):
        svc._sync()
    svc._sync()                               # the next sync leads a new flight
    assert calls == [None, None] and svc._flight is None


def test_a_sharer_of_a_crashed_flight_is_refused_not_answered():
    waiting = threading.Event()

    def read(after, limit):
        assert waiting.wait(5)
        raise RuntimeError("a bug in the ledger client")

    led = type("L", (), {"read_events": staticmethod(read), "record": None})()
    svc = rr_recheck.RecheckService(ledger=led)
    orig_await = svc._await_flight
    svc._await_flight = lambda fl, timeout: (waiting.set(), orig_await(fl, timeout))[1]
    a = threading.Thread(target=lambda: pytest.raises(RuntimeError, svc._sync), daemon=True)
    a.start()
    time.sleep(0.05)
    with pytest.raises(rr_recheck.RecheckError) as e:
        svc._sync(after_write=True)
    a.join(5)
    assert (e.value.http_status, e.value.reason) == (503, "LEDGER_UNAVAILABLE")
    assert e.value.message == ("the evidence ledger could not be read; the re-check may be recorded; no result is "
                               "given, retry the same request")


def test_a_sync_that_arrived_before_the_final_read_returns_without_reading_again(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 5)
    led = Counting(7)                          # one full page, then a short one
    svc = rr_recheck.RecheckService(ledger=led)
    svc._index = CursorOnlyIndex()
    waiting, done = threading.Event(), threading.Event()
    orig_await = svc._await_flight
    svc._await_flight = lambda fl, timeout: (waiting.set(), orig_await(fl, timeout))[1]
    orig_read = led.read_events

    def read(after, limit):
        if after is None:                      # the leader's first read: a second sync joins before the final one
            threading.Thread(target=lambda: (svc._sync(), done.set()), daemon=True).start()
            assert waiting.wait(5)
        return orig_read(after, limit)

    led.read_events = read
    svc._sync()
    assert done.wait(5)
    assert led.reads == 2 and svc._index.cursor == 6     # the final read was issued after it arrived: shared, no 3rd


def test_the_flight_is_cleared_after_success():
    svc = rr_recheck.RecheckService(ledger=Counting(0))
    svc._index = CursorOnlyIndex()
    svc._sync()
    assert svc._flight is None


# ---------------------------------------------------------------- C2: huge ints
@pytest.mark.parametrize("huge", [10 ** 400, -(10 ** 400)], ids=["plus", "minus"])
def test_a_huge_int_deadline_is_a_value_error(huge):
    with pytest.raises(ValueError):
        rr_recheck.RecheckService(ledger=Counting(0), sync_deadline_s=huge)
    with pytest.raises(ValueError):
        HttpCompliance("http://127.0.0.1:9", Secret("s" * 40), Secret("c" * 40), timeout_s=huge)
    with pytest.raises(ValueError):
        HttpCompliance("http://127.0.0.1:9", Secret("s" * 40), Secret("c" * 40), deadline_s=huge)


def test_a_large_but_finite_deadline_is_still_accepted():
    assert rr_recheck.RecheckService(ledger=Counting(0), sync_deadline_s=10 ** 6).sync_deadline_s == 10 ** 6
    c = HttpCompliance("http://127.0.0.1:9", Secret("s" * 40), Secret("c" * 40), timeout_s=10 ** 6)
    assert c._deadline == 2 * 10 ** 6
