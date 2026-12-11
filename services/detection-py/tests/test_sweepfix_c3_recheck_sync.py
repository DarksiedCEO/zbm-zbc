"""Falcon sweep fix C3-03 (class C3, unbounded wait), Dec 11 2026.

Rules for RecheckService._sync (the read of every rr_recheck ledger entry not read yet):
- no process-wide lock is held across a ledger read: one slow read never serialises every other re-check;
- the loop is bounded by an overall deadline and a page cap; past either it refuses (503 LEDGER_UNAVAILABLE) and keeps
  the progress it made, so the next request continues from the cursor;
- concurrent readers stay correct: entries another reader already applied are skipped only as the leading run of the
  page, in increasing seq order, decided under the index lock; anything else still goes through apply_entry and its
  seq-order check (an out-of-order entry still fails closed).
Real entries come from the ledger-rust stand-in (tests/_ledger_standin.py) over the HttpLedger api.py builds."""

from __future__ import annotations

import math
import random
import threading
import time

import pytest

import rr_recheck
from _ledger_standin import StandinLedger
from _recheck_fx import S1_TAKEN, finding_json, fix, request, snapshot
from store_connector.config import Secret
from store_connector.ledger import HttpLedger
from test_rr_recheck_restart import FIXED, run, service


@pytest.fixture()
def led():
    s = StandinLedger()
    yield s
    s.stop()


def _populate(led, n):
    svc = service(led)
    f = finding_json()
    for i in range(n):
        assert run(svc, request(f, fix(f), snapshot(f"snap-c3-{i}", S1_TAKEN, FIXED)))[0] == 200
    return HttpLedger(led.url, Secret(open(led.token_file).read()), department=rr_recheck.DEPARTMENT) \
        .read_events(None, 1000)


class Scripted:
    """A ledger client whose read_events runs ``hook(after, limit)`` and returns its page."""

    def __init__(self, hook):
        self.hook, self.reads = hook, []

    def read_events(self, after, limit):
        self.reads.append(after)
        return self.hook(after, limit)

    def record(self, *a, **k):              # never reached here
        raise AssertionError("no write in these tests")


class CursorOnlyIndex(rr_recheck.rl.Index):
    """An index that accepts any increasing seq (the loop bounds are the subject, not the entry codec)."""

    def apply_entry(self, entry):
        self.cursor = entry["seq"]


def _code(fn):
    with pytest.raises(rr_recheck.RecheckError) as e:
        fn()
    return e.value.http_status, e.value.reason


# ---------------------------------------------------------------- no global lock across the read
def test_a_slow_ledger_read_does_not_hold_every_other_sync():
    release, entered = threading.Event(), threading.Event()

    def hook(after, limit):
        if not entered.is_set():
            entered.set()
            release.wait(10)                # the first reader is stuck in its read
        return []

    svc = rr_recheck.RecheckService(ledger=Scripted(hook))
    a = threading.Thread(target=svc._sync, daemon=True)
    a.start()
    assert entered.wait(5)
    done = threading.Event()
    b = threading.Thread(target=lambda: (svc._sync(), done.set()), daemon=True)
    b.start()
    try:
        assert done.wait(3), "the second sync waited for the first one's ledger read (global lock held across I/O)"
    finally:
        release.set()
        a.join(5)
        b.join(5)


# ---------------------------------------------------------------- the bounds
def test_an_endless_ledger_is_refused_at_the_page_cap_and_progress_is_kept(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    svc = rr_recheck.RecheckService(ledger=Scripted(lambda after, limit: [{"seq": 0 if after is None else after + 1}]),
                                    max_sync_pages=5)
    svc._index = CursorOnlyIndex()
    assert _code(svc._sync) == (503, "LEDGER_UNAVAILABLE")
    assert len(svc.ledger.reads) == 5 and svc._index.cursor == 4
    assert _code(svc._sync) == (503, "LEDGER_UNAVAILABLE")
    assert svc.ledger.reads[5] == 4 and svc._index.cursor == 9      # continued from the cursor, not from the start


def test_an_endless_ledger_is_refused_at_the_overall_deadline(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    now = [0.0]

    def hook(after, limit):
        now[0] += 1.0                         # each read takes one fake second
        return [{"seq": 0 if after is None else after + 1}]

    svc = rr_recheck.RecheckService(ledger=Scripted(hook), sync_deadline_s=3.5, max_sync_pages=10_000,
                                    monotonic=lambda: now[0])
    svc._index = CursorOnlyIndex()
    status, reason = _code(svc._sync)
    assert (status, reason) == (503, "LEDGER_UNAVAILABLE")
    assert len(svc.ledger.reads) == 4 and now[0] == 4.0


def test_the_refusal_after_a_write_says_the_write_may_be_recorded(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    svc = rr_recheck.RecheckService(ledger=Scripted(lambda after, limit: [{"seq": 0 if after is None else after + 1}]),
                                    max_sync_pages=2)
    svc._index = CursorOnlyIndex()
    with pytest.raises(rr_recheck.RecheckError) as e:
        svc._sync(after_write=True)
    assert "may be recorded" in e.value.detail()["message"]
    with pytest.raises(rr_recheck.RecheckError) as e:
        svc._sync()
    assert "nothing was stored" in e.value.detail()["message"]


def test_a_short_last_page_returns_even_at_the_deadline(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 2)
    now = [0.0]

    def hook(after, limit):
        now[0] += 10.0
        return [{"seq": 0}] if after is None else []

    svc = rr_recheck.RecheckService(ledger=Scripted(hook), sync_deadline_s=1.0, monotonic=lambda: now[0])
    svc._index = CursorOnlyIndex()
    svc._sync()                               # one short page: everything was read, so it is not a refusal
    assert svc._index.cursor == 0


def test_exactly_the_page_cap_of_full_pages_then_a_short_one_is_refused_not_read(monkeypatch):
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    svc = rr_recheck.RecheckService(ledger=Scripted(lambda after, limit: [] if after == 2 else
                                                    [{"seq": 0 if after is None else after + 1}]), max_sync_pages=3)
    svc._index = CursorOnlyIndex()
    assert _code(svc._sync) == (503, "LEDGER_UNAVAILABLE")          # 3 full pages: the cap, the 4th is not read
    assert len(svc.ledger.reads) == 3
    svc._sync()                                                       # the next request finishes from the cursor
    assert svc.ledger.reads[3] == 2


@pytest.mark.parametrize("field,bad", [("sync_deadline_s", 0), ("sync_deadline_s", -1.0), ("sync_deadline_s", math.nan),
                                       ("sync_deadline_s", math.inf), ("sync_deadline_s", True),
                                       ("max_sync_pages", 0), ("max_sync_pages", 1.5), ("max_sync_pages", True)])
def test_invalid_bounds_are_refused_at_construction(field, bad):
    with pytest.raises(ValueError):
        rr_recheck.RecheckService(ledger=Scripted(lambda a, l: []), **{field: bad})


def test_the_default_bounds_are_finite_and_cover_a_full_store():
    svc = rr_recheck.RecheckService(ledger=Scripted(lambda a, l: []))
    assert 0 < svc.sync_deadline_s <= 60 and math.isfinite(svc.sync_deadline_s)
    # Every record of a full store (result, a supersede per later re-check, a void marker) fits in one call's pages.
    assert svc.max_sync_pages * rr_recheck.READ_PAGE >= 2 * rr_recheck.MAX_RECORDS


# ---------------------------------------------------------------- concurrent readers stay correct
def _other_reader_applies(svc, entries):
    with svc._lock:
        for e in entries:
            svc._index.apply_entry(e)


def test_entries_another_reader_applied_meanwhile_are_skipped_as_a_leading_run(led):
    es = _populate(led, 4)
    svc = None

    def hook(after, limit):
        if after is None:
            _other_reader_applies(svc, es[:2])       # another reader got there between our read and our apply
            return list(es)
        return []

    svc = rr_recheck.RecheckService(ledger=Scripted(hook))
    svc._sync()
    assert svc._index.cursor == es[-1]["seq"] and len(svc._index.records) == 4


@pytest.mark.parametrize("page", [lambda es: [es[0], es[1], es[2], es[1]],     # out of order after the run
                                  lambda es: [es[1], es[0], es[2]],            # the run itself goes backwards
                                  lambda es: [es[0], es[1], es[1], es[2]],     # the run repeats a seq
                                  lambda es: [dict(es[0], seq=str(es[0]["seq"])), es[2]]])   # a seq not an int
def test_out_of_order_entries_still_fail_closed_when_another_reader_moved(led, page):
    es = _populate(led, 3)
    svc = None

    def hook(after, limit):
        if after is None:
            _other_reader_applies(svc, es[:2])
            return page(es)
        return []

    svc = rr_recheck.RecheckService(ledger=Scripted(hook))
    assert _code(svc._sync) == (503, "LEDGER_STATE_UNREADABLE")


def test_without_another_reader_a_repeated_entry_still_fails_closed(led):
    es = _populate(led, 2)
    svc = rr_recheck.RecheckService(ledger=Scripted(lambda after, limit: [es[0], es[0]] if after is None else []))
    assert _code(svc._sync) == (503, "LEDGER_STATE_UNREADABLE")


@pytest.mark.parametrize("seed", range(6))
def test_many_concurrent_syncs_over_small_pages_agree_with_one_reader(led, monkeypatch, seed):
    es = _populate(led, 5)
    monkeypatch.setattr(rr_recheck, "READ_PAGE", 1)
    rng = random.Random(seed)
    base = HttpLedger(led.url, Secret(open(led.token_file).read()), department=rr_recheck.DEPARTMENT)
    jitter = threading.Lock()

    class Jitter(HttpLedger):
        def read_events(self, after, limit):
            page = base.read_events(after, limit)
            with jitter:
                pause = rng.random() * 0.01
            time.sleep(pause)                         # reorder the readers between their read and their apply
            return page

    svc = rr_recheck.RecheckService(ledger=Jitter(led.url, Secret(open(led.token_file).read()),
                                                  department=rr_recheck.DEPARTMENT))
    errors = []

    def go():
        try:
            svc._sync()
        except Exception as e:  # noqa: BLE001 - collected for the assertion
            errors.append(e)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    one = service(led)
    one._sync()
    assert svc._index.cursor == one._index.cursor == es[-1]["seq"]
    assert sorted(svc._index.records) == sorted(one._index.records)
    assert {k: (r.facts, [v.decision() for v in r.versions], r.void) for k, r in svc._index.records.items()} == \
           {k: (r.facts, [v.decision() for v in r.versions], r.void) for k, r in one._index.records.items()}
