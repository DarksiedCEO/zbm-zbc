"""The payment link: one link of ours, four mails, and a payment page only when the client presses the button."""

import asyncio
import json
import logging
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pay_desk as D
import pay_link as P
import pytest
from clock import parse_iso
from errors import Unavailable
from ports import No
from standins import Killed, World, correct, door, order, pay_tokens, tap, tokens
from test_03_walks import at, mails, run
from test_06_real_parts import PORTAL, RealWorld

DAY = 60 * 24
RIGHT = "right@example.com"
ENDED, NOT_NOW = ("ended", None), ("not_now", None)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def ready(w):
    """In PAYMENT, the first mail is out."""
    desk, job = at(w, "PAYMENT")
    desk.tick()
    return desk, job, pay_tokens(w)[-1]


def pay_mails(w):
    return mails(w, "payment_page") + mails(w, "reminder_payment")


def kinds(desk, kind):
    return [r for r in desk.log.records if r["kind"] == kind]


# ---- the mails
def test_14_days_unpaid_give_four_mails_with_one_link_and_no_page(w):
    desk, job = at(w, "PAYMENT")
    sent = []
    for hour in range(14 * 24 + 48):
        before = len(pay_mails(w))
        desk.tick()
        sent += [hour // 24] * (len(pay_mails(w)) - before)
        w.clock.advance(hours=1)
    assert sent == [0, 1, 3, 7] and len(pay_tokens(w)) == 1 and len(mails(w, "payment_page")) == 1
    assert "finance.page" not in w.count and desk.book.jobs[job].state == "CLOSING"
    assert desk.pay.look(pay_tokens(w)[0]) == "ended"


def test_after_days_without_a_worker_only_the_newest_reminder_goes_out(w):
    desk, job, _ = ready(w)
    w.clock.advance(days=8)
    run(w, desk, times=3)
    assert len(pay_mails(w)) == 2


def test_continue_sends_no_mail_a_second_time(w):
    desk, job, _ = ready(w)
    w.clock.advance(days=3, hours=1)
    run(w, desk, times=2)
    w.faults["finance.page"] = ["no REFUSED_THERE"]
    assert w.press(desk, job) == NOT_NOW
    desk.tick()
    assert desk.book.jobs[job].hold == "PAGE_REFUSED" and len(pay_mails(w)) == 2
    tap(desk, "continue", job, desk.book.jobs[job].n)
    run(w, desk, times=3)
    assert len(pay_mails(w)) == 2 and w.press(desk, job)[0] == "page"


def test_a_refused_reminder_does_not_hold_the_job_and_the_next_one_goes_out(w):
    desk, job, _ = ready(w)
    w.faults["mail.send"] = ["no MAILBOX_FULL"]
    w.clock.advance(days=1)
    run(w, desk, times=2)
    j = desk.book.jobs[job]
    assert j.hold is None and "REMINDER_NOT_SENT" in j.alerts and w.press(desk, job)[0] == "page"
    w.clock.advance(days=2)
    run(w, desk, times=2)
    assert len(mails(w, "reminder_payment")) == 1


def test_a_new_address_gets_one_first_mail_and_only_the_days_that_are_left(w):
    desk, job, old = ready(w)
    w.clock.advance(days=4)
    desk.tick()
    correct(desk, job, desk.book.jobs[job].n, RIGHT, "TYPING_ERROR")
    assert desk.pay.look(old) == "ended" and desk.pay.start(old) == ENDED  # at once, before any look
    run(w, desk, minutes=DAY, times=8)
    assert [(b["to"], b["kind"]) for b in pay_mails(w) if b["to"] == RIGHT] == [
        (RIGHT, "payment_page"),
        (RIGHT, "reminder_payment"),
    ]
    assert len(pay_tokens(w)) == 2 and "finance.replace" not in w.count  # no page was ever opened


def test_the_old_link_leads_nowhere_beside_the_new_one_and_does_not_say_who_has_paid(w):
    desk, job, old = ready(w)
    correct(desk, job, desk.book.jobs[job].n, RIGHT, "TYPING_ERROR")
    desk.tick()
    new, asked = pay_tokens(w)[-1], w.count["finance.status"]
    assert new != old and desk.pay.look(new) == "live" and desk.pay.look(old) == "ended"
    assert desk.pay.start(old) == ENDED and w.count["finance.status"] == asked
    w.pay(w.invoice(desk, job))
    assert desk.pay.start(new) == ("received", None) and desk.pay.start(old) == ENDED


# ---- opening does nothing
def test_a_mail_scanner_that_opens_the_link_1000_times_asks_nobody(w):
    desk, job, token = ready(w)
    before, size = dict(w.count), len(desk.log)
    assert {desk.pay.look(token) for _ in range(1000)} == {"live"}
    assert w.count == before and len(desk.log) == size
    run(w, desk, times=3)
    assert len(kinds(desk, "pay_opened")) == 1 and "finance.page" not in w.count
    assert desk.view(job)["payment"] == {"link_sent": True, "opened": True, "page_started": False}


def test_a_look_without_the_page_is_not_counted(w):
    desk, job, token = ready(w)
    assert desk.pay.look(token, count=False) == "live"
    run(w, desk)
    assert kinds(desk, "pay_opened") == []


def test_a_payment_link_opens_no_report_and_a_report_link_no_payment(w):
    desk, job, token = ready(w)
    assert door(desk, token) == "unknown"
    w.walk(desk, job, to="DELIVERED")
    report = tokens(w)[0]
    assert desk.pay.look(report) == "unknown" and desk.pay.start(report) == ("unknown", None)
    for junk in ("", "x" * 66, "\u00e9" * 66, desk.links.mint()):
        assert desk.pay.look(junk) == "unknown" and desk.pay.start(junk) == ("unknown", None)


# ---- the button
def test_50_presses_at_once_give_one_page(w):
    desk, job, token = ready(w)
    with ThreadPoolExecutor(50) as pool:
        got = list(pool.map(lambda _: desk.pay.start(token), range(50)))
    assert len(set(got)) == 1 and got[0][0] == "page" and w.invoice(desk, job)["pages"] == 1
    assert len([r for r in kinds(desk, "intended") if r["data"]["key"].startswith("PAYMENT:0:page")]) == 1


def test_finance_is_asked_at_every_press(w):
    desk, job, token = ready(w)
    for n in range(1, 4):
        before = w.count["finance.status"]
        assert desk.pay.start(token)[0] == "page"
        assert w.count["finance.status"] == before + 1 and w.count["finance.page"] == n
    w.always["finance.status"] = "silent"
    assert desk.pay.start(token) == NOT_NOW and w.count["finance.page"] == 3


def test_the_number_of_the_request_goes_up_only_when_the_page_has_ended(w, monkeypatch):
    desk, job, token = ready(w)
    asked, page = [], desk.near.finance.page
    monkeypatch.setattr(desk.near.finance, "page", lambda rid, inv: asked.append(rid) or page(rid, inv))
    w.faults["finance.page"] = ["silent", "lost"]
    assert [desk.pay.start(token)[0] for _ in range(4)] == ["not_now", "not_now", "page", "page"]
    w.invoice(desk, job)["page"] = "none"  # odd, and no reason for another number
    desk.pay.start(token)
    w.invoice(desk, job)["page"] = "ended"
    desk.pay.start(token), desk.pay.start(token)
    assert [a.removeprefix(job + ":PAYMENT:0:") for a in asked] == ["page0"] * 5 + ["page1"] * 2


SAYS = {
    "received": [
        {"state": "here", "money_seen": True},
        {"state": "extra", "money_seen": True},
    ],
    "part": [{"state": "part", "money_seen": True}],
    "disputed": [{"state": "disputed", "dispute": "open", "money_seen": True}],
    "on_its_way": [{"state": "on_its_way"}, {"page": "being_paid"}],
    "ended": [{"state": "gone", "money_seen": True}, {"money_seen": True}],
    "not_now": [{"state": "unclear"}, {"held": True}, {"dispute": "open"}, {"status": "void"}, {"status": "draft"}],
}


@pytest.mark.parametrize("word,says", [(k, s) for k, v in SAYS.items() for s in v])
def test_any_word_of_finance_but_none_gives_no_page(w, word, says):
    desk, job, token = ready(w)
    w.invoice(desk, job)["says"] = {"deliver_ok": False, **says}
    assert desk.pay.start(token) == (word, None) and "finance.page" not in w.count


def minutes_until_found(w, desk, job):
    """The clock goes on minute by minute; the service ticks each time."""
    for minute in range(0, 12 * 60):
        desk.tick()
        if desk.book.jobs[job].state != "PAYMENT":
            return minute
        w.clock.advance(minutes=1)
    raise AssertionError("not found in 12 hours")


def quiet(w, desk, days):
    for _ in range(round(days * 24 * 6)):
        desk.tick()
        w.clock.advance(minutes=10)


def test_after_a_press_on_day_5_a_payment_20_minutes_later_is_found_within_10_minutes(w):
    """A look is seldom after days in which nothing happened. The press comes from another thread, as in the server."""
    desk, job, token = ready(w)
    quiet(w, desk, 5)
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(desk.pay.start, token).result()[0] == "page"
    quiet(w, desk, 20 / DAY)
    w.pay(w.invoice(desk, job))
    assert minutes_until_found(w, desk, job) <= 10


@pytest.mark.parametrize("says", [{"state": "on_its_way"}, {"state": "part", "money_seen": True}])
def test_other_words_about_money_bring_frequent_looks_too(w, says):
    desk, job, token = ready(w)
    quiet(w, desk, 5)
    w.invoice(desk, job)["says"] = {"deliver_ok": False, **says}
    desk.pay.start(token)
    quiet(w, desk, 20 / DAY)
    w.invoice(desk, job)["says"] = {}
    w.pay(w.invoice(desk, job))
    at_most = 60 if desk.book.jobs[job].hold else 10  # a job on hold is looked at once an hour
    assert minutes_until_found(w, desk, job) <= at_most


def test_opening_the_link_brings_no_look(w):
    """A mail scanner opens it too, and each look is a question to Finance."""
    desk, job, token = ready(w)
    quiet(w, desk, 5)
    before = w.count["finance.status"]
    for _ in range(18):
        desk.pay.look(token)
        quiet(w, desk, 10 / DAY)
    assert w.count["finance.status"] <= before + 1


# ---- no money for an order that is over: an open page is closed
def opened(w, day=0.0):
    desk, job, token = ready(w)
    quiet(w, desk, day)
    assert desk.pay.start(token)[0] == "page"
    desk.tick()
    return desk, job, token


OVER = {
    "stop": lambda w, desk, job: tap(desk, "stop", job, desk.book.jobs[job].n),
    "cancel": lambda w, desk, job: desk.cancel(job),
    "late": lambda w, desk, job: w.clock.advance(days=14),
    "kill": lambda w, desk, job: w.killed_jobs.add(job),
    "no ALLOW": lambda w, desk, job: (w.allow.update({"shop-1": False}), desk.nudge(job)),
}
ENDS_JOB = ("stop", "cancel", "late")


def closes(desk):
    return [r["data"] for r in desk.log.records if ":close" in r["data"].get("key", "")]


@pytest.mark.parametrize("why", OVER)
def test_an_open_page_is_closed_at_the_next_tick(w, why):
    desk, job, token = opened(w)
    OVER[why](w, desk, job)
    desk.tick()
    assert w.invoice(desk, job)["page"] == "ended" and w.count["finance.close"] == 1
    asked, answered = closes(desk)
    assert answered["answer"] == "yes" and answered["facts"] == {"pages": "closed"}
    run(w, desk, times=5)
    assert w.count["finance.close"] == 1 and desk.pay.start(token)[1] is None  # nothing is open: nobody is asked again
    j = desk.book.jobs[job]
    assert j.state == ("CLOSING" if why in ENDS_JOB else "PAYMENT")


@pytest.mark.parametrize("why", OVER)
def test_a_payment_in_the_moment_before_the_close(w, why):
    desk, job, token = opened(w)
    real = desk.near.finance.close_pages

    def close(rid, inv):
        w.pay(w.invoice(desk, job))
        return real(rid, inv)

    desk.near.finance.close_pages = close
    OVER[why](w, desk, job)
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert closes(desk)[-1]["facts"] == {"pages": "paid"} and j.money_seen and w.live == []
    assert "detection.sync" not in w.count
    if why in ENDS_JOB:
        assert j.state == "REFUND_DUE" and "REFUND_IS_DUE" in j.alerts
        w.take_back(w.invoice(desk, job))
        run(w, desk, times=3)
        assert j.state == "REFUNDED"
    else:
        assert (j.state, j.hold) == ("PAYMENT", "KILL_SWITCH" if why == "kill" else "NOT_ALLOWED")


def test_what_the_close_changed_is_acted_on_in_the_same_round(w):
    desk, job, token = opened(w)
    w.connected["shop-1"] = False
    desk.cancel(job)
    desk.tick()
    assert desk.book.jobs[job].state == "CLOSED_UNPAID" and desk.book.jobs[job].alerts.get("PAGE_NOT_CLOSED") is None


def test_a_bank_payment_under_way_at_the_close_is_waited_for(w):
    desk, job, token = opened(w)
    real = desk.near.finance.close_pages

    def close(rid, inv):
        w.invoice(desk, job)["page"] = "being_paid"
        return real(rid, inv)

    desk.near.finance.close_pages = close
    desk.cancel(job)
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert closes(desk)[-1]["facts"] == {"pages": "being_paid"} and w.count["finance.close"] == 1
    assert j.state == "CLOSING" and desk.view(job)["waits_for"] == ["MONEY_ON_ITS_WAY"]


@pytest.mark.parametrize("why", OVER)
@pytest.mark.parametrize("answer", ["silent", "lost"])
def test_not_sure_is_asked_again_and_never_read_as_closed(w, why, answer):
    desk, job, token = opened(w)
    w.always["finance.close"] = answer
    OVER[why](w, desk, job)
    run(w, desk, times=4)
    j = desk.book.jobs[job]
    if answer == "silent":  # nothing happened there: the page is still open
        assert w.count["finance.close"] >= 4 and w.invoice(desk, job)["page"] == "open"
        assert len(closes(desk)) == 1 and desk.view(job)["waits_for"] == ["finance"]
        assert j.state == ("CLOSING" if why in ENDS_JOB else "PAYMENT") and "PROVIDER_SILENT" in j.alerts
        w.always.clear()
        run(w, desk, times=2)
        assert len({c["key"] for c in closes(desk)}) == 1 and closes(desk)[-1]["answer"] == "yes"
    assert w.invoice(desk, job)["page"] == "ended"


def test_an_answer_that_is_no_known_word_is_not_sure(w):
    desk, job, token = opened(w)
    for body in ({}, {"pages": "unsure"}, {"pages": True}, [], None):
        desk.near.finance.close_pages = lambda rid, inv, body=body: body
        desk.cancel(job)
        run(w, desk)
        assert [c.get("answer") for c in closes(desk)] == [None] and desk.view(job)["waits_for"] == ["finance"]


def test_a_refused_close_is_told_and_asked_again_after_an_hour(w):
    desk, job, token = opened(w)
    w.always["finance.close"] = "no NO_SUCH_CALL"
    tap(desk, "stop", job, desk.book.jobs[job].n)
    for _ in range(6):
        desk.tick()
        desk.nudge(job)
    j = desk.book.jobs[job]
    assert w.count["finance.close"] == 1 and j.state == "CLOSING" and "PAGE_NOT_CLOSED" in j.alerts
    assert "PAGE_NOT_CLOSED" in desk.view(job)["waits_for"]
    run(w, desk, times=2)
    assert w.count["finance.close"] == 2
    w.always.clear()
    run(w, desk, times=2)
    assert w.invoice(desk, job)["page"] == "ended"


def test_a_second_stop_while_the_close_is_not_sure_ends_the_job_and_the_page_is_closed_all_the_same(w):
    desk, job, token = opened(w)
    w.always["finance.close"] = "silent"
    tap(desk, "stop", job, desk.book.jobs[job].n)
    desk.tick()
    tap(desk, "stop", job, desk.book.jobs[job].n, reason="I_TAKE_IT_ON_ME")
    desk.tick()
    assert desk.book.jobs[job].state == "CLOSED_BY_ANDRE" and w.invoice(desk, job)["page"] == "open"
    w.always.clear()
    run(w, desk, times=2)
    assert w.invoice(desk, job)["page"] == "ended"


def test_a_press_at_the_same_time_as_the_stop(w):
    """Finance is at work on the page when Andre stops. Nobody gets the page, and it is closed."""
    desk, job, token = ready(w)
    at_work, go, real = threading.Event(), threading.Event(), desk.near.finance.page

    def page(rid, inv):
        out = real(rid, inv)
        at_work.set()
        go.wait(10)
        return out

    desk.near.finance.page = page
    with ThreadPoolExecutor(2) as pool:
        press = pool.submit(desk.pay.start, token)
        assert at_work.wait(10)
        tap(desk, "stop", job, desk.book.jobs[job].n)
        tick = pool.submit(desk.tick)
        go.set()
        assert press.result(20) == ENDED
        tick.result(20)
    run(w, desk, times=2)
    assert w.invoice(desk, job)["page"] == "ended" and w.count["finance.close"] == 1 and w.wrong == []


def test_the_kill_switch_during_a_press_hands_out_no_page(w):
    desk, job, token = ready(w)
    during(desk, "page", lambda: w.killed_jobs.add(job))
    assert desk.pay.start(token) == NOT_NOW
    desk.tick()
    assert w.invoice(desk, job)["page"] == "ended"


@pytest.mark.parametrize("why", ["kill", "no ALLOW"])
def test_after_the_switch_is_set_back_the_same_link_gives_a_new_page_and_a_second_close_closes_it(w, why):
    desk, job, token = opened(w)
    for n in (1, 2):
        OVER[why](w, desk, job)
        desk.tick()
        assert w.invoice(desk, job)["page"] == "ended" and w.count["finance.close"] == n
        w.killed_jobs.clear()
        w.allow["shop-1"] = True
        run(w, desk, times=2)
        assert desk.pay.start(token)[0] == "page" and w.invoice(desk, job)["pages"] == n + 1
    assert len({c["key"] for c in closes(desk)}) == 2 and len(pay_mails(w)) == 1
    w.walk(desk, job, to="DELIVERED")
    assert w.wrong == []


def test_the_kill_switch_and_the_deadline_do_not_wait_for_a_seldom_look(w):
    desk, job, token = opened(w)
    quiet(w, desk, 0.9)  # looks are hourly now
    w.killed_jobs.add(job)
    desk.tick()
    assert w.invoice(desk, job)["page"] == "ended"
    w.killed_jobs.clear()
    desk.tick()
    j = desk.book.jobs[job]
    assert j.hold is None
    quiet(w, desk, 12.95)
    assert desk.pay.start(token)[0] == "page" and j.state == "PAYMENT"  # asked for on the last day
    late = None
    for minute in range(0, 6 * 60):
        desk.tick()
        if w.invoice(desk, job)["page"] == "ended":
            late = minute
            break
        w.clock.advance(minutes=1)
    (since,) = [parse_iso(r["at"]) for r in kinds(desk, "moved") if r["data"]["to"] == "PAYMENT"]
    held = [parse_iso(r["at"]) for r in desk.log.records if r["kind"] in ("held", "lifted")][-2:]
    age = w.clock.now() - since - (held[1] - held[0])
    assert late and timedelta(days=14) <= age <= timedelta(days=14, minutes=2)


@pytest.mark.parametrize("why", ENDS_JOB)
def test_a_closed_unpaid_job_ends_although_finance_voids_no_invoice_that_had_a_page(w, why):
    """finance-py test_invoice_void.py, test_any_checkout_history_refuses. The job does not wait for ever; what is left,
    and for whom, stands in the view, also after a restart, until a look sees the void."""
    desk, job, token = opened(w)
    OVER[why](w, desk, job)
    w.connected["shop-1"] = False
    run(w, desk, times=2)
    assert desk.book.jobs[job].state == "CLOSED_UNPAID" and w.invoice(desk, job)["status"] == "issued"
    desk.close()
    desk = w.desk()
    left = desk.view(job)["left"]
    assert list(left) == ["INVOICE_STAYS_ISSUED"] and left["INVOICE_STAYS_ISSUED"]["who"] == "Andre"
    assert desk.take(order("order-0002"))  # and the client may order again
    w.invoice(desk, job)["status"] = "void"
    run(w, desk, minutes=DAY, times=2)
    assert desk.view(job)["left"] == {} and len(kinds(desk, "invoice_void")) == 1


def test_an_invoice_that_never_had_a_page_is_still_waited_for(w):
    desk, job, token = ready(w)
    w.connected["shop-1"] = False
    desk.cancel(job)
    run(w, desk, times=5)
    assert desk.view(job)["waits_for"] == ["INVOICE_IS_TO_BE_VOIDED"] and "finance.close" not in w.count
    assert list(desk.view(job)["left"]) == ["INVOICE_STAYS_ISSUED"]
    w.invoice(desk, job)["status"] = "void"
    run(w, desk, times=8)
    assert desk.book.jobs[job].state == "CLOSED_UNPAID" and desk.view(job)["left"] == {}


def test_money_after_the_job_closed_itself_is_told_to_andre(w):
    desk, job, token = opened(w)
    desk.cancel(job)
    w.connected["shop-1"] = False
    run(w, desk, times=2)
    assert desk.book.jobs[job].state == "CLOSED_UNPAID"
    w.pay(w.invoice(desk, job))
    quiet(w, desk, 2.1)
    j = desk.book.jobs[job]
    assert j.finding and "MONEY_MOVED_AFTER_THE_END" in j.alerts


def stopping(w, why):
    """The page is open, then the order is over; a restart after every kill, until nothing is open any more."""
    for _ in range(12):
        desk = None
        try:
            desk = w.desk()
            job = desk.take(order())
            j = desk.book.jobs[job]
            if not w.over:
                w.walk(desk, job, to="PAYMENT")
                desk.tick()
                assert w.press(desk, job)[0] == "page"
                w.start, w.over = len(w.points), True
            if why == "kill" or (why == "stop" and not j.stopped) or (why == "cancel" and not j.cancelled):
                OVER[why](w, desk, job)
            for _ in range(4):
                desk.tick()
                w.clock.advance(minutes=61)
            if w.invoice(desk, job)["page"] == "ended":
                return desk, job
        except (Killed, Unavailable):
            pass
        finally:
            if desk:
                desk.close()
    raise AssertionError("still open")


@pytest.mark.parametrize("why", ["stop", "cancel", "kill"])
def test_killed_at_every_point_of_the_close(tmp_path, why):
    plain = World(tmp_path / "plain")
    plain.over = False
    stopping(plain, why)
    names = plain.points[plain.start :]
    assert "before finance.close" in names and "after finance.close" in names
    for i in range(1, len(names) + 1):
        w = World(tmp_path / str(i))
        w.over, w.arm = False, i
        desk, job = armed(w, why)
        where = f"{i}: {names[i - 1]}"
        assert w.invoice(desk, job)["pages"] == 1 and w.wrong == [] and w.count["finance.close"] <= 2, where
        assert len({c["key"] for c in closes(desk)}) == 1, where


def armed(w, why):
    """``stopping`` with the kill at the ``w.arm``-th point after the order is over."""
    point = w.point

    def count(name):
        if w.over and w.kill_at is None and w.arm:
            w.kill_at, w.arm = w.start + w.arm, 0
        point(name)

    w.point = count
    return stopping(w, why)


def test_never_a_page_after_money_was_seen_whatever_finance_says_later(w):
    desk, job, token = ready(w)
    w.invoice(desk, job)["says"] = {"state": "here", "money_seen": True, "deliver_ok": False}
    assert desk.pay.start(token) == ("received", None)
    del w.invoice(desk, job)["says"]  # it forgets
    assert desk.pay.start(token) == ENDED and desk.pay.look(token) == "ended"
    run(w, desk, minutes=DAY, times=20)
    assert "finance.page" not in w.count and len(pay_mails(w)) == 1


def test_the_link_after_the_payment(w):
    desk, job, token = ready(w)
    w.walk(desk, job, to="RELEASE")
    assert desk.pay.look(token) == "ended" and desk.pay.start(token) == ("received", None)
    w.take_back(w.invoice(desk, job))
    assert desk.pay.start(token) == ENDED  # what Finance says now, not what the job has on record
    w.walk(desk, job)
    asked = w.count["finance.status"]
    assert desk.pay.start(token) == ENDED and w.count["finance.status"] == asked


@pytest.mark.parametrize(
    "trouble",
    [
        lambda w, job: w.killed_jobs.add(job),
        lambda w, job: w.allow.update({"shop-1": False}),
        lambda w, job: w.always.update({"compliance.read": "silent"}),
        lambda w, job: w.always.update({"ledger.record": "silent"}),
        lambda w, job: setattr(w.clock, "at", w.clock.at.replace(year=2031)),
        lambda w, job: w.clock.advance(days=14),
    ],
)
def test_a_gate_that_does_not_say_yes_is_not_now_and_the_link_stays(w, trouble):
    desk, job, token = ready(w)
    trouble(w, job)
    assert desk.pay.start(token) == NOT_NOW and "finance.page" not in w.count
    assert desk.pay.look(token) == "live"


def test_a_client_who_has_paid_hears_so_also_while_compliance_is_silent(w):
    desk, job, token = ready(w)
    w.pay(w.invoice(desk, job))
    w.always["compliance.read"] = "silent"
    assert desk.pay.start(token) == ("received", None)


def test_a_log_that_is_not_checked_says_not_now(w):
    desk, job, token = ready(w)
    desk.close()
    w.always["ledger.record"] = "silent"
    desk = w.desk()
    assert desk.pay.look(token) == "not_now" and desk.pay.start(token) == NOT_NOW
    w.always.clear()
    desk.tick()
    assert desk.pay.look(token) == "live" and desk.pay.start(token)[0] == "page"


# ---- something comes in during the call
def during(desk, name, then):
    """``then`` happens while Finance works on the page, after its effect."""
    real = getattr(desk.near.finance, name)

    def slow(rid, inv):
        setattr(desk.near.finance, name, real)
        out = real(rid, inv)
        then()
        return out

    setattr(desk.near.finance, name, slow)


@pytest.mark.parametrize("what", ["stop", "cancel", "address"])
def test_a_word_that_comes_in_during_the_call_ends_the_link_and_no_page_is_handed_out(w, what):
    desk, job, token = ready(w)
    n = desk.book.jobs[job].n
    then = {
        "stop": lambda: tap(desk, "stop", job, n),
        "cancel": lambda: desk.cancel(job),
        "address": lambda: correct(desk, job, n, RIGHT, "TYPING_ERROR"),
    }[what]
    during(desk, "page", then)
    assert desk.pay.start(token) == ENDED and desk.pay.look(token) == "ended"
    run(w, desk, times=2)
    if what == "address":  # the page that nobody saw is closed before the right address gets its mail
        assert w.count["finance.replace"] == 1 and pay_mails(w)[-1]["to"] == RIGHT
        assert desk.pay.start(pay_tokens(w)[-1])[0] == "page" and w.invoice(desk, job)["pages"] == 2
    else:
        assert desk.book.jobs[job].state == "CLOSING" and len(pay_mails(w)) == 1


def test_a_stop_before_the_call_means_no_call(w):
    desk, job, token = ready(w)
    real = desk.near.finance.status

    def status(inv):
        desk.near.finance.status = real
        out = real(inv)
        tap(desk, "stop", job, desk.book.jobs[job].n)
        return out

    desk.near.finance.status = status
    assert desk.pay.start(token) == ENDED and "finance.page" not in w.count


def test_a_payment_that_lands_during_the_call(w):
    """Finance compares under its own lock and refuses: no page. The next press, and the worker, see the money."""
    desk, job, token = ready(w)
    real = desk.near.finance.page

    def page(rid, inv):
        desk.near.finance.page = real
        w.pay(w.invoice(desk, job))
        raise No("CONFLICT")

    desk.near.finance.page = page
    assert desk.pay.start(token) == NOT_NOW and desk.pay.start(token) == ("received", None)
    desk.tick()
    assert desk.book.jobs[job].state != "PAYMENT" and w.wrong == []


def test_a_page_that_is_open_and_then_refused_reaches_andre(w):
    desk, job, token = ready(w)
    assert desk.pay.start(token)[0] == "page"
    w.faults["finance.page"] = ["no LEGAL_NOT_CURRENT"]
    assert desk.pay.start(token) == NOT_NOW
    desk.tick()
    j = desk.book.jobs[job]
    assert (j.hold, j.hold_detail) == ("PAGE_REFUSED", "LEGAL_NOT_CURRENT")
    asked = w.count["finance.page"]
    assert desk.pay.start(token) == NOT_NOW and w.count["finance.page"] == asked  # it stands
    tap(desk, "continue", job, j.n)
    assert desk.pay.start(token)[0] == "page"  # also before the worker's next look
    run(w, desk, times=2)
    assert j.hold is None and len(pay_mails(w)) == 1


# ---- the worker and the button at the same time
def test_a_press_waits_for_a_look_and_a_look_does_not_wait_long_for_a_press(w, monkeypatch):
    desk, job, token = ready(w)
    monkeypatch.setattr(P, "PRESS_WAITS", 0.05)
    monkeypatch.setattr(P, "LOOK_WAITS", 0.05)
    with desk.book.lock_of(job):
        assert desk.pay.start(token) == NOT_NOW
        desk.nudge(job)
        looks = w.count["finance.status"]
        desk.tick()
        assert w.count["finance.status"] == looks and desk.health()["ok"]
    w.clock.advance(minutes=1)
    desk.tick()
    assert w.count["finance.status"] == looks + 1 and desk.pay.start(token)[0] == "page"


def test_presses_beside_a_running_worker(w):
    desk, job, token = ready(w)
    done, wrong, said = threading.Event(), [], Counter()

    def work():
        while not done.is_set():
            try:
                desk.nudge(job)
                desk.tick()
            except BaseException as exc:  # noqa: BLE001 - the test looks at it
                wrong.append(repr(exc))
                return

    t = threading.Thread(target=work)
    t.start()
    try:
        for i in range(60):
            if i == 40:
                w.pay(w.invoice(desk, job))
            said[desk.pay.start(token)[0]] += 1
    finally:
        done.set()
        t.join(30)
    assert wrong == [] and w.wrong == [] and desk.health()["errors"] == {} and desk.log.verify()
    assert said == {"page": 40, "received": 20} and w.invoice(desk, job)["pages"] == 1


# ---- the process dies
def paying(w):
    """From the order to AUDIT, with a wrong address corrected after the first page; a restart after every kill."""
    for _ in range(12):
        desk = None
        try:
            desk = w.desk()
            job = desk.take(order())
            j = desk.book.jobs[job]
            w.walk(desk, job, to="PAYMENT") if j.n < 5 else None
            w.start = w.start or len(w.points)
            for _ in range(6):
                if j.state != "PAYMENT":
                    return desk, job
                desk.tick()
                if w.press(desk, job)[0] == "page":
                    if j.addresses:
                        w.pay(w.invoice(desk, job))
                    else:
                        correct(desk, job, j.n, RIGHT, "TYPING_ERROR")
                w.clock.advance(minutes=61)
        except (Killed, Unavailable):
            pass
        finally:
            if desk:
                desk.close()
    raise AssertionError("never paid")


def test_killed_at_every_point_of_the_payment(tmp_path):
    plain = World(tmp_path / "plain")
    plain.start = 0
    paying(plain)
    assert len(plain.points) > plain.start + 60
    for i in range(plain.start + 1, len(plain.points) + 1):
        w = World(tmp_path / str(i))
        w.start, w.kill_at = 0, i
        desk, job = paying(w)
        where = f"{i}: {plain.points[i - 1]}"
        assert w.wrong == [] and w.invoice(desk, job)["pages"] == 2 and len(w.invoices) == 1, where
        assert len(pay_mails(w)) == 2 and pay_mails(w)[1]["to"] == RIGHT, where
        assert [desk.pay.look(t) for t in pay_tokens(w)] == ["ended"] * 2, where


def test_neither_log_nor_ledger_holds_a_token_or_the_address_of_a_page(w):
    desk, job, token = ready(w)
    word, url = desk.pay.start(token)
    text = Path(w.folder, "audit_log.jsonl").read_text() + repr(w.events)
    assert token not in text and "checkout.stripe" not in text and url not in repr(w.kept)
    w.walk(desk, job)
    assert w.kept == {} and desk.pay.start(token) == ENDED  # the files are gone, the end is on record


# ---- the portal's two private routes
@pytest.fixture
def real(tmp_path):
    w = RealWorld(tmp_path / "data")
    yield w
    w.close()


def ask(app, path, body, auth=f"Bearer {PORTAL}", method="POST"):
    sent = []

    async def go():
        async def receive():
            return {"type": "http.request", "body": json.dumps(body).encode()}

        async def send(m):
            sent.append(m)

        headers = [(b"authorization", auth.encode())]
        await app({"type": "http", "method": method, "path": path, "headers": headers}, receive, send)

    asyncio.run(go())
    assert dict(sent[0]["headers"])[b"cache-control"] == b"no-store"
    return sent[0]["status"], json.loads(sent[1]["body"])


def test_the_routes_answer(real, caplog):
    caplog.set_level(logging.DEBUG)
    desk, job, token = ready(real)
    app, look = real.office.portal, {"token": token, "opened": True}
    assert ask(app, D.LOOK, look) == (200, {"answer": "live"})
    status, body = ask(app, D.START, {"token": token})
    assert status == 200 and body == {"answer": "page", "url": f"https://checkout.stripe.com/c/pay/{'inv-1'}/1"}
    real.always["finance.status"] = "silent"
    assert ask(app, D.START, {"token": token}) == (503, {"detail": "not_now"})
    real.always.clear()
    real.pay(real.invoice(desk, job))
    assert ask(app, D.START, {"token": token}) == (200, {"answer": "received"})
    assert ask(app, D.LOOK, look) == (404, {"final": True})
    assert ask(app, D.START, {"token": "x"}) == (404, {"final": False})
    for path, bad in ((D.LOOK, {"token": token}), (D.START, look), (D.START, {"token": 1}), (D.START, [])):
        assert ask(app, path, bad)[0] == 422
    assert ask(app, D.START, {"token": token}, auth="Bearer x")[0] == 401
    assert ask(app, D.START, {"token": token}, method="GET")[0] == 405
    assert "pay_start 200 page" in caplog.text and "pay_look 200 live" in caplog.text
    for secret in (token, PORTAL, "checkout.stripe", job):
        assert secret not in caplog.text


def test_slow_presses_never_block_the_other_routes(real, monkeypatch):
    desk, job, token = ready(real)
    app, go = real.office.portal, threading.Event()
    monkeypatch.setattr(desk.pay, "start", lambda t: (go.wait(10), ("received", None))[1])

    async def main():
        presses = [asyncio.create_task(app._press(token)) for _ in range(D.AT_ONCE)]
        await asyncio.sleep(0)
        assert await app._press(token) == NOT_NOW  # one too many: at once
        assert await asyncio.wait_for(asyncio.to_thread(desk.pay.look, token), 5) == "live"
        go.set()
        assert await asyncio.gather(*presses) == [("received", None)] * D.AT_ONCE
        assert (await app._press(token))[0] == "received"  # and there is room again

    asyncio.run(main())


def test_a_job_that_ended_while_the_time_was_not_sure_is_looked_at_when_it_is_sure_again(w):
    """Found by a random life: Andre's stop needs no time, so the end has none until the next record. The look that came
    first, with the clock right again, broke."""
    desk, job, token = ready(w)
    w.clock.at += timedelta(days=400)
    for reason in ("A_GOOD_REASON", "I_TAKE_IT_ON_ME"):
        tap(desk, "stop", job, desk.book.jobs[job].n, reason=reason)
        desk.worker.look(job)
    j = desk.book.jobs[job]
    assert j.state == "CLOSED_BY_ANDRE" and j.since is None
    w.clock.at = w.clock.true
    desk.nudge(job)
    desk.worker.look(job)
    assert desk.worker.next_look[job] - desk.worker.time.counted() <= DAY * 60
