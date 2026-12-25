"""A known fault of ours while he could pay: his days and the reminders stand still, and one question in ten minutes for
all open pages together finds it also when nobody presses (``at_the_button.Watch``)."""

from datetime import timedelta

import pytest
from standins import World, order, tap
from test_18_pay_link import ready
from test_23_the_press_measures import FAULTS

OURS = [f for f in FAULTS if f[2] == "our_side"]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def fault(w, size, wrong):
    w.size, w.wrong_setup = size, wrong


def reminders(w):
    return sum(b["kind"] == "reminder_payment" for b in w.sent.values())


def ticks(w, desk, n, **step):
    for _ in range(n):
        desk.tick()
        w.clock.advance(**step)


def asked(w):
    return w.count.get("orchestrator.dry_run", 0)


@pytest.mark.parametrize("size, wrong, word, cause", OURS)
def test_his_days_and_the_reminders_stand_still_until_our_fault_is_mended(w, size, wrong, word, cause):
    desk, job, _ = ready(w)
    j = desk.book.jobs[job]
    fault(w, size, wrong)
    w.clock.advance(minutes=11)
    assert w.press(desk, job) == (word, None)
    ticks(w, desk, 20 * 24, hours=1)
    assert j.state == "PAYMENT" and reminders(w) == 0 and desk.worker._age(j) < timedelta(hours=2)
    told = [r["data"]["code"] for r in desk.log.records if r["kind"] == "alert"]
    assert told.count(cause) == 1 and "PAGE_REFUSED" not in told
    fault(w, {}, [])  # mended, and nobody presses
    ticks(w, desk, 3, hours=1)
    assert j.hold is None
    ticks(w, desk, 26, hours=1)
    assert reminders(w) == 1  # day 1 has come
    assert w.press(desk, job)[0] == "page"
    w.walk(desk, job, to="DELIVERED")
    assert w.wrong == [] and j.state == "DELIVERED"


def test_what_is_not_our_fault_stops_no_day(w):
    desk, job, _ = ready(w)
    fault(w, {"readable": "no", "reason": "PAYMENT_METHODS_REFUSED", "orders_in_window": None}, [])
    w.clock.advance(minutes=11)
    assert w.press(desk, job) == ("store_right", None)
    ticks(w, desk, 15 * 24, hours=1)
    assert reminders(w) == 3 and desk.book.jobs[job].state != "PAYMENT"


def test_continue_asks_at_once(w):
    desk, job, _ = ready(w)
    fault(w, {}, ["DETECTION_REFUSED"])
    w.clock.advance(minutes=11)
    w.press(desk, job)
    desk.tick()
    j = desk.book.jobs[job]
    assert j.hold_detail == "DETECTION_REFUSED"
    fault(w, {}, [])
    w.clock.advance(minutes=1)
    tap(desk, "continue", job, j.n)
    desk.tick()
    assert j.hold is None and j.state == "PAYMENT"


def two_pages(w):
    """Two clients, each with a page that is open."""
    desk, one, _ = ready(w)
    two = desk.take(order(order_id="order-0002", client_id="shop-2"))
    w.walk(desk, two, to="PAYMENT")
    desk.tick()
    for job in (one, two):
        assert w.press(desk, job)[0] == "page"
    return desk, one, two


def test_one_question_in_ten_minutes_for_all_pages_and_a_fault_closes_them_all(w):
    desk, *jobs = two_pages(w)
    desk.tick()
    before, measured = asked(w), w.count["detection.measure"]
    ticks(w, desk, 60, minutes=1)
    assert 5 <= asked(w) - before <= 7 and w.count["detection.measure"] == measured
    fault(w, {}, ["LEDGER_REFUSED"])
    ticks(w, desk, 12, minutes=1)
    for job in jobs:
        assert w.invoice(desk, job)["page"] == "ended" and desk.book.jobs[job].hold_detail == "LEDGER_REFUSED"
    assert w.count["detection.measure"] == measured
    before = asked(w)
    ticks(w, desk, 30, minutes=1)
    assert asked(w) == before  # no page is open any more


@pytest.mark.parametrize("how", ["silent", "LEDGER_SILENT"])
def test_a_silence_closes_no_page(w, how):
    desk, *jobs = two_pages(w)
    if how == "silent":
        w.always["orchestrator.dry_run"] = "silent"
    else:
        w.wrong_setup = [how]
    ticks(w, desk, 40, minutes=1)
    assert all(w.invoice(desk, job)["page"] == "open" and desk.book.jobs[job].hold is None for job in jobs)


def test_open_pages_are_known_again_after_a_restart(w):
    desk, *jobs = two_pages(w)
    desk.close()
    desk = w.desk()
    fault(w, {}, ["DETECTION_REFUSED"])
    ticks(w, desk, 14, minutes=1)
    assert all(w.invoice(desk, job)["page"] == "ended" for job in jobs)


def test_a_yes_that_a_press_got_later_stands(w):
    desk, one, _ = two_pages(w)
    w.clock.advance(minutes=11)
    fault(w, {}, ["DETECTION_REFUSED"])
    desk.worker.watch.tick(desk.worker)
    fault(w, {}, [])
    w.clock.advance(minutes=1)
    assert w.press(desk, one)[0] == "page"
    desk.tick()
    assert w.invoice(desk, one)["page"] == "open" and desk.book.jobs[one].hold is None


def test_who_is_paying_when_the_fault_is_found_is_neither_closed_nor_held(w):
    desk, one, two = two_pages(w)
    w.invoice(desk, one)["page"] = "being_paid"
    fault(w, {}, ["DETECTION_REFUSED"])
    ticks(w, desk, 14, minutes=1)
    assert w.invoice(desk, one)["page"] == "being_paid" and desk.book.jobs[one].hold is None
    assert w.invoice(desk, two)["page"] == "ended"
    fault(w, {}, [])
    w.clock.advance(minutes=30)
    w.invoice(desk, one)["page"] = "ended"  # his payment failed: an old finding does not count now
    desk.worker.stir(one)
    desk.tick()
    assert desk.book.jobs[one].hold is None


def test_a_site_audit_asks_nothing(w):
    desk = w.desk()
    job = desk.take(order(product="site_audit"))
    w.walk(desk, job, to="PAYMENT")
    desk.tick()
    assert w.press(desk, job)[0] == "page"
    ticks(w, desk, 30, minutes=1)
    assert asked(w) == 0


def test_every_fault_that_the_press_found_is_told_also_when_no_page_was_open(w):
    desk, job, _ = ready(w)
    fault(w, {}, ["DETECTION_REFUSED", "LEDGER_REFUSED"])
    w.clock.advance(minutes=11)
    assert w.press(desk, job) == ("our_side", None)
    desk.tick()
    assert {"DETECTION_REFUSED", "LEDGER_REFUSED"} <= set(desk.book.jobs[job].alerts)


def test_a_fault_of_the_scanner_does_not_close_the_page_of_a_site_audit(w):
    desk, store, _ = ready(w)
    site = desk.take(order(order_id="order-0002", client_id="shop-2", product="site_audit"))
    w.walk(desk, site, to="PAYMENT")
    desk.tick()
    for job in (store, site):
        assert w.press(desk, job)[0] == "page"
    fault(w, {}, ["DETECTION_REFUSED"])
    ticks(w, desk, 14, minutes=1)
    assert [w.invoice(desk, job)["page"] for job in (store, site)] == ["ended", "open"]
    assert desk.book.jobs[site].hold is None
