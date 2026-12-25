"""What protects money never waits behind a store read (red team, SIP-1), and paid reads come to their end (SIP-2)."""

import threading
import time
from types import SimpleNamespace

import pytest
import serve
from standins import World, order, tap
from test_03_walks import at
from test_18_pay_link import ready


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "d")


def until(what, seconds=10.0):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end
        time.sleep(0.01)


def paid(w, desk, k):
    job = desk.take(order(f"order-1{k:03}", client=f"shop-1{k}"))
    w.walk(desk, job, to="AUDIT")
    return job


class Reads:
    """Every read of a store takes until the test says so, as twenty big ones do."""

    def __init__(self, desk):
        self.begun, self.go_on = [], threading.Event()
        plug = desk.near.audits["store_audit"]
        self.real = plug.detection.sync
        plug.detection.sync = self.sync

    def sync(self, client):
        self.begun.append(client)
        self.go_on.wait(30)
        return self.real(client)


@pytest.fixture
def running(w):
    """The desk's own server, with its threads, while many big reads are due and one of them runs."""
    made = []

    def start(desk):
        s = serve.Server(SimpleNamespace(desk=desk, close=lambda: None, portal=None), None, tick_s=0.02)
        reads = Reads(desk)
        desk.worker.next_look.clear()
        s.start()
        made.append((s, reads))
        until(lambda: reads.begun)
        return s, reads

    yield start
    for s, reads in made:
        reads.go_on.set()
        s.stop()


def order_with_an_open_page(w):
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    return desk, job


HOW = ["stop", "cancel", "switch", "fault", "day 14"]


@pytest.mark.parametrize("how", HOW)
def test_the_page_closes_at_once_while_twenty_big_reads_run(w, running, how):
    desk, job = order_with_an_open_page(w)
    for k in range(19):
        paid(w, desk, k)
    s, reads = running(desk)
    j, inv = desk.book.jobs[job], w.invoice(desk, job)
    at_, began = time.monotonic(), len(reads.begun)
    if how == "stop":
        tap(desk, "stop", job, j.n)
    elif how == "cancel":
        desk.cancel(job)
    elif how == "switch":
        w.killed_jobs.add(job)
    elif how == "fault":
        w.wrong_setup = ["LEDGER_REFUSED"]
        w.clock.advance(minutes=10, seconds=1)
    else:
        w.clock.advance(days=14)
        desk.journal.hear()
        desk.nudge(job)
    until(lambda: inv["page"] != "open")
    assert time.monotonic() - at_ < 5 and len(reads.begun) == began == 1  # the same long question still runs
    assert w.wrong == []


def test_one_order_is_never_in_both_lanes_and_everybody_gets_his_report(w, running):
    desk, job = order_with_an_open_page(w)
    jobs = [job, *(paid(w, desk, k) for k in range(5))]
    w.pay(w.invoice(desk, job))
    s, reads = running(desk)
    inside, twice, ask = set(), [], desk.near.finance.status

    def status(invoice):  # every look at a paid order asks this
        if invoice in inside:
            twice.append(invoice)
        inside.add(invoice)
        time.sleep(0.002)
        inside.discard(invoice)
        return ask(invoice)

    desk.near.finance.status = status
    reads.go_on.set()
    until(lambda: all(desk.book.jobs[x].state == "RELEASE" for x in jobs), 30)
    assert w.wrong == [] and twice == []
    assert desk.worker.errors == {} and desk.log.verify()


def test_the_hourly_question_of_a_held_payment_is_the_long_lanes(w):
    desk, job = order_with_an_open_page(w)
    long, _ = desk.beside()
    w.wrong_setup = ["LEDGER_REFUSED"]
    w.clock.advance(minutes=11)
    assert w.press(desk, job)[0] == "our_side"
    desk.tick()
    assert desk.book.jobs[job].hold_detail == "LEDGER_REFUSED"
    w.wrong_setup = []
    w.clock.advance(hours=1, minutes=1)
    asked = w.count["orchestrator.dry_run"]
    desk.tick()
    assert w.count["orchestrator.dry_run"] == asked and job in desk.worker.long_due
    long()
    desk.tick()
    assert w.count["orchestrator.dry_run"] == asked + 1 and desk.book.jobs[job].hold is None


def runs(desk, job):
    return {k: c.answer for k, c in desk.book.jobs[job].calls.items() if ":run" in k}


def test_the_quick_lane_leaves_no_half_question_behind(w):
    desk, job = at(w, "AUDIT")
    long, _ = desk.beside()
    w.killed_jobs.add(job)
    desk.tick()  # waiting for the long lane or not: the switch is seen here
    assert desk.book.jobs[job].hold == "KILL_SWITCH"
    w.killed_jobs.clear()
    desk.nudge(job)
    desk.worker.long_due[job] = (-1, False)  # as when a word came in since: the quick lane looks itself
    desk.tick()
    assert runs(desk, job) == {} and job in desk.worker.long_due
    long()
    desk.tick()
    long()
    assert desk.book.jobs[job].state in ("DOCUMENT", "RELEASE")


def test_the_switch_is_seen_while_an_order_waits_for_the_long_lane(w):
    desk, job = at(w, "AUDIT")
    desk.beside()
    desk.tick()
    assert job in desk.worker.long_due
    w.killed_jobs.add(job)
    desk.tick()
    assert desk.book.jobs[job].hold == "KILL_SWITCH"


def test_an_order_in_which_something_happens_goes_before_all_that_are_left(w):
    desk = w.desk()
    jobs = [desk.take(order(f"order-2{k:03}", client=f"shop-2{k}")) for k in range(6)]
    desk.worker.first.clear()
    left = desk.worker._in_order()
    begun = next(left)
    last = [x for x in jobs if x != begun][-1]
    desk.nudge(last)
    assert next(left) == last
    assert sorted([begun, last, *left]) == sorted(jobs)  # nobody twice, nobody forgotten


def test_the_quick_lane_does_not_wait_for_an_order_that_is_in_another(w):
    desk, job = order_with_an_open_page(w)
    desk.beside()
    desk.nudge(job)
    inside, out = threading.Event(), threading.Event()

    def somebody():
        with desk.book.lock_of(job):
            inside.set()
            out.wait(10)

    t = threading.Thread(target=somebody)
    t.start()
    inside.wait(5)
    asked, at_ = w.count["finance.status"], time.monotonic()
    desk.tick()
    took = time.monotonic() - at_
    out.set()
    t.join(5)
    assert took < 2 and w.count["finance.status"] == asked
    desk.tick()
    assert w.count["finance.status"] > asked  # at the next round


def test_a_word_for_an_order_whose_own_read_runs_is_taken_right_after_it(w, running):
    desk, job = at(w, "AUDIT")
    s, reads = running(desk)
    tap(desk, "stop", job, desk.book.jobs[job].n)
    time.sleep(0.2)
    assert desk.book.jobs[job].state == "AUDIT"
    reads.go_on.set()
    until(lambda: desk.book.jobs[job].state == "REFUND_DUE")


def test_health_sees_each_lane(w):
    desk, job = at(w, "AUDIT")
    long, watch = desk.beside()
    for f in (desk.tick, long, watch):
        f()
    w.clock.advance(minutes=9)
    desk.journal.hear()
    assert desk.worker.standing() is None
    w.clock.advance(minutes=2)
    desk.tick()
    watch()
    assert desk.worker.standing() == "WORKER_STANDS"  # the long lane did not come back
    long()
    assert desk.worker.standing() is None


def test_an_order_that_waits_for_the_long_lane_is_not_overdue_and_not_asked_twice(w):
    desk, job = at(w, "AUDIT")
    desk.beside()
    w.clock.advance(hours=1)
    desk.tick()
    asked = dict(w.count)
    for _ in range(9):
        desk.tick()
    assert w.count == asked and job in desk.worker.long_due
    w.clock.advance(minutes=5)
    desk.tick()
    desk.worker.next_look[job] = 0.0
    for lane in desk.worker.lanes:  # the long one comes back, from another order
        lane.moved = desk.journal.time.counted()
    assert desk.worker.standing() is None


# ---- paid reads come to their end
def big(w, desk, steps):
    """Stores that need so many steps each; detection drops a read that nobody went on with for twelve hours."""
    from net_detection import meaning

    plug, real = desk.near.audits["store_audit"], desk.near.audits["store_audit"].detection.sync
    done, began, order_of = {}, {}, []

    def sync(client):
        now = w.clock.passed
        if client in began and now - began[client] > 12 * 3600:
            done.pop(client, None)
            began.pop(client)
        began.setdefault(client, now)
        w.clock.advance(minutes=2)
        done[client] = done.get(client, 0) + 1
        order_of.append(client)
        if done[client] < steps:
            raise meaning("STORE_READ_NOT_FINISHED")
        return real(client)

    plug.detection.sync = sync
    return order_of


def test_nineteen_big_stores_are_all_read_who_paid_first_before_the_others(w):
    desk = w.desk()
    jobs = []
    for k in range(19):
        jobs.append(paid(w, desk, k))
        w.clock.advance(minutes=1)
    order_of = big(w, desk, 45)  # an hour and a half each, one after the other; more than a day in turn for all
    desk.worker.next_look.clear()
    for _ in range(3 * 24 * 60 * 6):
        desk.tick()
        w.clock.advance(seconds=10)
        if all(desk.book.jobs[x].state != "AUDIT" for x in jobs):
            break
    assert all(desk.book.jobs[x].state == "RELEASE" for x in jobs) and len(order_of) == 19 * 45  # none began anew
    first = list(dict.fromkeys(order_of))
    assert first == [f"shop-1{k}" for k in range(19)]


def test_who_waits_for_something_else_keeps_nobody_waiting(w):
    desk = w.desk()
    jobs = [paid(w, desk, k) for k in range(4)]
    plug = desk.near.audits["store_audit"]
    real = plug.detection.sync

    def sync(client):
        from ports import Silent

        if client in ("shop-10", "shop-11"):
            raise Silent("STORE_UNAVAILABLE")
        return real(client)

    plug.detection.sync = sync
    desk.worker.next_look.clear()
    for _ in range(30):
        desk.tick()
        w.clock.advance(minutes=3)
    assert [desk.book.jobs[x].state for x in jobs] == ["AUDIT", "AUDIT", "RELEASE", "RELEASE"]


def test_a_read_that_was_begun_and_then_held_keeps_nobody_waiting_and_goes_on_later(w):
    desk = w.desk()
    jobs = [paid(w, desk, k) for k in range(4)]
    order_of = big(w, desk, 4)
    desk.worker.next_look.clear()
    desk.tick()
    assert order_of == ["shop-10", "shop-11"]
    w.killed_jobs.update(jobs[:2])
    for _ in range(3):
        w.clock.advance(minutes=3)
        for x in jobs:
            desk.nudge(x)
        desk.tick()
    assert set(order_of[2:]) == {"shop-12", "shop-13"}
    w.killed_jobs.clear()
    for _ in range(2):  # in the first round the holds end, in no fixed order
        del order_of[:]
        w.clock.advance(minutes=3)
        for x in jobs:
            desk.nudge(x)
        desk.tick()
    assert set(order_of) <= {"shop-10", "shop-11"} and order_of  # four are begun: the two who paid first
    for _ in range(40):
        w.clock.advance(minutes=3)
        desk.tick()
    assert {desk.book.jobs[x].state for x in jobs} == {"RELEASE"}


def test_the_view_says_that_earlier_reads_come_first(w):
    desk = w.desk()
    jobs = [paid(w, desk, k) for k in range(3)]
    big(w, desk, 5)
    desk.worker.next_look.clear()
    desk.tick()
    assert desk.view(jobs[2])["waits_for"] == ["EARLIER_READS_FIRST"]
    assert "EARLIER_READS_FIRST" not in desk.book.jobs[jobs[2]].alerts


def test_andre_hears_before_when_a_read_cannot_end_within_a_day(w):
    from net_detection import meaning

    desk = w.desk()
    w.size = {"read_seconds": 9 * 3600}
    jobs = []
    for k in range(4):
        jobs.append(paid(w, desk, k))
        w.clock.advance(minutes=1)
    plug = desk.near.audits["store_audit"]

    def sync(client):
        said = meaning("STORE_READ_NOT_FINISHED")
        said.seconds_left = 9 * 3600
        raise said

    plug.detection.sync = sync
    desk.worker.next_look.clear()
    desk.tick()
    told = [("AUDIT_QUEUE_IS_LONG" in desk.book.jobs[x].alerts) for x in jobs]
    assert told == [False, False, True, True]  # 9, 18, 27 and 36 hours


def test_what_detection_says_is_left_comes_with_the_wait():
    import httpx
    from net_detection import HttpDetection
    from ports import NotYet

    for progress, left in (({"seconds_left": 840}, 840), ({"seconds_left": None}, None), ({"seconds_left": True}, None),
                           ({"seconds_left": -1}, None), ("much", None)):  # fmt: skip
        detail = {"reason": "STORE_READ_NOT_FINISHED", "progress": progress}
        there = httpx.MockTransport(lambda r, d=detail: httpx.Response(409, json={"detail": d}))
        with pytest.raises(NotYet) as said:
            HttpDetection("http://detection:8000", "k1", "ab" * 32, there).sync("shop-1")
        assert said.value.seconds_left == left
