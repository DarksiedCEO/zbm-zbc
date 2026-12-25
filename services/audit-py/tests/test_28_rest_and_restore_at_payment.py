"""Where the payment link meets the nightly rest and a restore: no page is opened or closed twice, days that stood still
stay so, and a door that is shut for the backup is nobody's fault."""

import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
import restored
import rounds as R
import serve
from net_portal import HttpPortal
from ports import Silent
from standins import KEY, World, correct, order, tap
from test_03_walks import at, mails, run
from test_18_pay_link import NOT_NOW, ready
from test_26_restored import by_hand, lose_the_disk, night
from test_27_the_night import wait_for


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def pages(w):
    return [i["pages"] for i in w.invoices.values()]


# ---- a restore
def test_a_page_opened_since_the_backup_is_the_one_he_gets_again(w):
    desk, job, _ = ready(w)
    saved = night(w)
    url = w.press(desk, job)[1]
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=3)
    assert w.press(desk, job) == ("page", url) and pages(w) == [1]
    w.walk(desk, job, to="DELIVERED")
    assert w.wrong == [] and desk.book.jobs[job].state == "DELIVERED"


def test_a_page_closed_since_the_backup_stays_closed_until_he_presses(w):
    desk, job, _ = ready(w)
    w.press(desk, job)
    saved = night(w)
    w.size = {"readable": "no", "reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 1001}
    w.clock.advance(minutes=11)
    assert w.press(desk, job) == ("store_no", None) and w.count["finance.close"] == 1
    w.size = {}
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=30)
    assert pages(w) == [1] and w.count["finance.close"] == 1 and w.invoice(desk, job)["page"] == "ended"
    assert w.press(desk, job)[0] == "page" and pages(w) == [2]


def test_a_page_that_was_replaced_since_the_backup_is_not_replaced_again(w):
    desk, job, old = ready(w)
    w.press(desk, job)
    saved = night(w)
    correct(desk, job, desk.book.jobs[job].n, "right@example.com", "ADDRESS_CORRECTED")
    run(w, desk, times=2)
    assert pages(w) == [2]
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=2)
    j = desk.book.jobs[job]
    assert j.hold_detail == restored.ACTS["address"]
    before = pages(w)
    assert desk.pay.start(old) == NOT_NOW  # the old address may be the wrong one: nothing opens on its link
    assert w.press(desk, job) == ("unknown", None)  # the link to the right one went with the disk
    correct(desk, job, j.n, "right@example.com", "ADDRESS_CORRECTED")
    run(w, desk, times=2)
    assert j.hold_detail == restored.MAIL and pages(w) == before  # he had that mail already
    tap(desk, "continue", job, j.n)
    run(w, desk, times=2)
    assert w.press(desk, job)[0] == "page" and pages(w)[0] <= before[0] + 1


@pytest.mark.parametrize("what", ["stop", "cancel"])
def test_nobody_pays_for_an_order_that_was_stopped_before_the_disk_was_lost(w, what):
    desk, job, _ = ready(w)
    w.press(desk, job)
    saved = night(w)
    if what == "stop":
        tap(desk, "stop", job, desk.book.jobs[job].n)
    else:
        desk.cancel(job)
    desk = lose_the_disk(w, desk, saved)  # the page is open: nobody had closed it yet
    assert w.press(desk, job) == NOT_NOW and pages(w) == [1]
    run(w, desk, times=3)
    assert w.invoice(desk, job)["page"] == "ended" and w.count["finance.close"] == 1
    assert w.press(desk, job) == NOT_NOW and pages(w) == [1]
    j = desk.book.jobs[job]
    assert j.hold_detail == restored.ACTS[what]
    tap(desk, "continue", job, j.n)
    run(w, desk, times=2)
    assert w.press(desk, job)[0] == "page"


def test_a_continue_for_another_hold_does_not_let_a_lost_mail_go_again(w):
    desk, job = at(w, "PAYMENT")
    saved = night(w)
    desk.tick()
    assert len(mails(w, "payment_page")) == 1
    desk = lose_the_disk(w, desk, saved)
    j = desk.book.jobs[job]
    w.wrong_setup = ["LEDGER_REFUSED"]
    desk.journal.commit("held", {"job": job, "code": "PAGE_REFUSED", "detail": "LEDGER_REFUSED"})
    desk.journal.commit("again", {"job": job})
    w.wrong_setup = []
    run(w, desk, times=2)
    assert j.hold_detail == restored.MAIL and len(mails(w, "payment_page")) == 1


# ---- days that stood still
@pytest.mark.parametrize("fault", [False, True])
def test_the_days_between_the_backup_and_the_restore_do_not_count(w, fault):
    desk, job, _ = ready(w)
    j = desk.book.jobs[job]
    for _ in range(3 * 24):
        w.clock.advance(hours=1)
        desk.tick()
    age = desk.worker._age(j)
    saved = night(w)
    if fault:  # held for a fault of ours in all the time that is lost
        w.wrong_setup = ["LEDGER_REFUSED"]
        w.press(desk, job)
    for _ in range(12 * 24):
        w.clock.advance(hours=1)
        desk.tick()
    w.wrong_setup = []
    desk = lose_the_disk(w, desk, saved)
    j = desk.book.jobs[job]
    assert age - timedelta(days=1) <= desk.worker._age(j) <= age
    run(w, desk, times=5)
    assert j.state == "PAYMENT"
    desk.close()
    desk = w.desk()  # and it is in the log
    assert desk.worker._age(desk.book.jobs[job]) <= age + timedelta(hours=6)


def test_a_hold_that_stood_at_the_backup_is_not_counted_twice(w):
    desk, job, _ = ready(w)
    w.wrong_setup = ["LEDGER_REFUSED"]
    w.clock.advance(hours=5)
    w.press(desk, job)
    desk.tick()
    j = desk.book.jobs[job]
    assert j.hold
    age = desk.worker._age(j)
    saved = night(w)
    w.clock.advance(days=5)
    desk = lose_the_disk(w, desk, saved)
    j = desk.book.jobs[job]
    assert desk.worker._age(j) == age and j.held < timedelta(hours=1)


def test_the_keeping_days_go_on(w):
    desk, job = at(w, "DELIVERED")
    saved = night(w)
    w.clock.advance(days=91)
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=2)
    assert desk.book.jobs[job].trimmed and {k[1] for k in w.kept if k[0] == job} <= {"report"}


# ---- rest
def test_a_press_is_waited_for_and_none_begins_at_rest(w):
    desk, job, _ = ready(w)
    r = R.Rounds(lambda: None, 0.005, threading.Event())
    desk.pay.gate = r
    r.start()
    inside, go_on, got = threading.Event(), threading.Event(), []
    page = desk.near.finance.page

    def slow(*a):
        inside.set()
        go_on.wait(5)
        return page(*a)

    desk.near.finance.page = slow
    t = threading.Thread(target=lambda: got.append(w.press(desk, job)))
    t.start()
    inside.wait(5)
    assert r.pause_and_drain(0.05) is False
    assert w.press(desk, job) == NOT_NOW  # at once: it does not even wait for the lock
    go_on.set()
    assert r.pause_and_drain(5) is True
    t.join(5)
    assert got[0][0] == "page"
    r.resume()
    assert w.press(desk, job)[0] == "page"
    r.stop()
    assert r.ended(5)


def test_the_end_is_not_clean_while_a_press_still_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, "LAST_LOOK_S", 0.1)
    desk = World(tmp_path / "d").desk()
    s = serve.Server(SimpleNamespace(desk=desk, close=desk.close, portal=None), None, tick_s=0.01)
    s.start()
    assert s.scheduler.enter()
    s.stop()
    assert s.closed is False
    s.scheduler.leave()
    s.close()
    assert s.closed is True


def test_the_question_of_ten_minutes_is_not_asked_when_rest_is_wanted(w):
    desk, job, _ = ready(w)
    w.press(desk, job)
    desk.tick()
    w.clock.advance(minutes=11)
    asked = w.count.get("orchestrator.dry_run", 0)
    desk.worker.leaves = lambda: True
    desk.tick()
    assert w.count.get("orchestrator.dry_run", 0) == asked
    desk.worker.leaves = lambda: False
    desk.tick()
    assert w.count["orchestrator.dry_run"] == asked + 1


# ---- our own door
def test_a_door_that_is_shut_for_the_backup_is_no_fault_of_the_portal():
    from net_portal import Knock

    own = {"cross-origin-opener-policy": "same-origin", "x-robots-tag": "noindex"}

    def portal(request):
        return httpx.Response(200 if request.url.path == "/pay/back" else 503, headers=own)

    p = HttpPortal("https://portal.example.com", KEY, Knock(), httpx.MockTransport(portal))
    assert p.wrong() == ["PORTAL_CANNOT_ASK_THE_DESK"]
    p.heard = lambda: False
    with pytest.raises(Silent, match="PORTAL_ANSWERS_503"):
        p.wrong()


def test_the_desk_knows_when_its_door_may_be_shut(monkeypatch):
    monkeypatch.setattr(R, "SURE_TO_BE_HEARD_S", 0.05)
    r = R.Rounds(lambda: None, 0.005, threading.Event())
    assert r.heard() is False
    r.start()
    assert r.heard() is False
    wait_for(r.heard)
    r.pause_and_drain(1)
    time.sleep(0.06)
    assert r.heard() is False
    r.resume()
    assert r.heard() is False
    wait_for(r.heard)
    r.stop()
    assert r.heard() is False


def test_the_program_hands_all_of_it_out(tmp_path):
    desk = World(tmp_path / "d").desk()
    s = serve.Server(SimpleNamespace(desk=desk, close=desk.close, portal=None), None)
    assert desk.pay.gate is s.scheduler and desk.near.portal.heard == s.scheduler.heard
    assert desk.worker.leaves == s.scheduler.leaves and order() and by_hand
