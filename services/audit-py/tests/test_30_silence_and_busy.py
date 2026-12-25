"""Silence is not a try, and "busy" has an end (red team, BLK-2 and BLK-4)."""

from datetime import timedelta

import pytest
from standins import World, order
from test_03_walks import at, run
from test_14_store_audit import StoreWorld

ASKS = {"detection": "detection.sync", "orchestrator": "orchestrator.scan"}


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "d")


def ticks(w, desk, n, **step):
    for _ in range(n):
        desk.tick()
        w.clock.advance(**step)


def told(desk, job, code):
    return [r for r in desk.log.records if r["kind"] == "alert" and (r["data"]["job"], r["data"]["code"]) == (job, code)]


@pytest.mark.parametrize("who", ASKS)
@pytest.mark.parametrize("minutes", [5, 10, 25, 50])
def test_a_short_outage_after_the_payment_ends_by_itself_and_andre_is_left_alone(w, who, minutes):
    desk, job = at(w, "AUDIT")
    w.always[ASKS[who]] = "silent"
    ticks(w, desk, minutes, minutes=1)
    w.always.clear()
    ticks(w, desk, 62, minutes=1)
    j = desk.book.jobs[job]
    assert (j.state, j.hold) == ("RELEASE", None)
    assert not told(desk, job, "PROVIDER_SILENT") and not told(desk, job, "PROVIDER_IS_BACK")


@pytest.mark.parametrize("who", ASKS)
@pytest.mark.parametrize("hours", [3, 60])
def test_a_long_one_is_told_by_its_name_with_growing_gaps_and_its_end_is_told_too(w, who, hours):
    desk, job = at(w, "AUDIT")
    before = w.count.get(ASKS[who], 0)
    w.always[ASKS[who]] = "silent"
    ticks(w, desk, 59, minutes=1)
    j = desk.book.jobs[job]
    assert not told(desk, job, "PROVIDER_SILENT") and w.count[ASKS[who]] - before == 4  # at 0, 1, 6 and 21 minutes
    ticks(w, desk, 60 * hours, minutes=1)
    assert w.count[ASKS[who]] - before <= 5 + hours
    assert 1 <= len(told(desk, job, "PROVIDER_SILENT")) <= 1 + hours // 20 and j.silent == who  # at most once a day
    assert desk._stands(job, "PROVIDER_SILENT") == (who.upper(),)
    w.always.clear()
    ticks(w, desk, 70, minutes=1)
    assert (j.state, j.hold, j.silent) == ("RELEASE", None, None) and len(told(desk, job, "PROVIDER_IS_BACK")) == 1
    w.walk(desk, job, to="DELIVERED")
    assert w.wrong == [] and j.state == "DELIVERED"


def test_an_answer_that_cannot_be_used_is_still_a_try(w):
    """The rule of three stands for what was done and is no result: each of them cost a read of the store."""
    desk, job = at(w, "AUDIT")
    w.other_sync = True
    w.faults["detection.sync"] = ["silent", "silent"]  # these two are none
    run(w, desk, times=30)
    j = desk.book.jobs[job]
    assert (j.hold, j.hold_detail) == ("AUDIT_CANNOT", "TOO_MANY_TRIES") and w.count["detection.sync"] == 5


def test_one_silent_service_is_asked_once_in_a_round_and_keeps_its_name(w):
    desk, one = at(w, "AUDIT")
    two = desk.take(order("order-0002", client="shop-2"))
    w.walk(desk, two, to="AUDIT")
    w.always["detection.sync"] = "silent"
    desk.worker.next_look.clear()
    before = w.count.get("detection.sync", 0)
    desk.tick()
    assert w.count["detection.sync"] == before + 1
    assert sorted(desk.worker.waits[j][0] for j in (one, two)) == ["detection", "detection"]


# ---- busy
BUSY = ["scan", "STORE_SYNC_IN_PROGRESS", "STORE_SYNC_CAPACITY"]


def busy(w, what):
    if what == "scan":
        w.orchestrator.busy = True
    else:
        w.detection.reason = what
    return "SCAN_IN_PROGRESS" if what == "scan" else what


def free(w):
    w.orchestrator.busy, w.detection.reason = False, None


def at_store(tmp_path, state):
    w = StoreWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to=state)
    return w, desk, job


@pytest.mark.parametrize("what", BUSY)
def test_a_paid_order_that_waits_its_turn_for_more_than_an_hour_is_told(tmp_path, what):
    w, desk, job = at_store(tmp_path, "AUDIT")
    word = busy(w, what)
    ticks(w, desk, 5, minutes=11)
    assert not told(desk, job, word)
    ticks(w, desk, 30, minutes=11)
    assert len(told(desk, job, word)) == 1 and word in desk.view(job)["waits_for"]
    free(w)
    w.walk(desk, job, to="DELIVERED")
    assert desk.book.jobs[job].state == "DELIVERED"


@pytest.mark.parametrize("what", BUSY[1:])
@pytest.mark.parametrize("state", ["ACCESS", "INVOICE"])
def test_an_order_does_not_run_out_because_we_are_busy(tmp_path, what, state):
    w, desk, job = at_store(tmp_path, "ACCESS")
    if state == "INVOICE":  # measured yes; the invoice waits for Legal until that yes is old
        w.faults["legal.accepted"] = ["silent"] * 6
        ticks(w, desk, 1, minutes=1)
    word = busy(w, what)
    w.connected["shop-1"] = True
    ticks(w, desk, 20 * 24, hours=1)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == (state, word) and desk.worker._age(j) < timedelta(hours=12)
    assert len(told(desk, job, word)) == 1
    assert not [b for b in w.sent.values() if b["kind"] in ("reminder_access", "store_cannot_be_audited")]
    free(w)
    w.walk(desk, job, to="DELIVERED")
    assert j.state == "DELIVERED"


def test_a_big_store_that_is_read_in_steps_is_not_busy(tmp_path):
    w, desk, job = at_store(tmp_path, "AUDIT")
    w.detection.reason = "STORE_READ_NOT_FINISHED"
    ticks(w, desk, 90, minutes=2)
    assert not told(desk, job, "STORE_READ_NOT_FINISHED")
