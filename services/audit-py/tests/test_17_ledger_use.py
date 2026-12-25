"""How much one client and one idle day write into the evidence ledger, and how often a neighbour is asked (finding CAP
of Dec 24 2026: the ledger's backup has a size limit, and all departments share it). The clock moves in steps of ten
minutes, as the service ticks at least that often. Before this change: 239 records and 705 questions to Finance up to
the delivery, then 24 records and 144 questions a day; 24 records on a day without a client."""

import pytest
from errors import Refused, Unavailable
from ledger import LedgerSilent
from standins import World, order
from test_03_walks import at

DAY = 24 * 60


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "d")


def pass_time(w, desk, days, minutes=10):
    for _ in range(round(days * DAY / minutes)):
        w.clock.advance(minutes=minutes)
        desk.tick()
        assert desk.health()["ok"], desk.health()


def used(w):
    return len(w.events), w.count.get("finance.status", 0)


def slow_client(w):
    """The contract after a day, the access after two more, Andre a quarter of a day, the payment after three days."""
    desk = w.desk()
    job = desk.take(order())
    w.allow["shop-1"] = True
    for days in (1, 2, 0.25, 3, 1):
        pass_time(w, desk, days)
        w.people(desk, job)
        desk.nudge(job)  # the portal, or Andre's screen, says that something happened
    pass_time(w, desk, 0.5)
    assert desk.book.jobs[job].state == "DELIVERED"
    w.connected["shop-1"] = False
    return desk, job


def test_one_client_from_the_order_to_the_end_of_keeping(w):
    desk, job = slow_client(w)
    records, asked = used(w)
    assert records <= 60 and asked <= 120, (records, asked)
    pass_time(w, desk, 89)
    kept = used(w)
    assert kept[0] - records <= 2 and kept[1] - asked <= 91, (kept, records, asked)
    pass_time(w, desk, 3)
    j = desk.book.jobs[job]
    assert j.state == "DONE" and j.at_rest and len(w.events) <= 72, len(w.events)
    end = used(w)
    pass_time(w, desk, 5)
    assert used(w) == end


def test_an_idle_day_writes_nothing_and_the_time_stays_sure(w):
    desk = w.desk()
    n = len(w.events)
    pass_time(w, desk, 30)
    assert len(w.events) == n and desk.worker.time.sure and 700 <= w.heard <= 725


@pytest.mark.parametrize("state", ["CONTRACT", "ACCESS", "INVOICE", "PAYMENT", "RELEASE"])
def test_a_week_of_waiting_writes_at_most_one_record_a_day_and_the_steps_of_a_reminder(w, state):
    desk, job = at(w, state)
    before = used(w)
    pass_time(w, desk, 7)
    now = used(w)
    assert now[0] - before[0] <= 7 + 12 and now[1] - before[1] <= 70, (before, now)


def test_orders_that_are_refused_all_day_costs_a_few_records_a_day(w):
    desk, job = at(w, "PAYMENT")
    n = len(w.events)
    for i in range(3 * 144):
        if desk.book.jobs[job].open:
            with pytest.raises(Refused):
                desk.take(order(f"order-{1000 + i}"))
        w.clock.advance(minutes=10)
        desk.tick()
    refused = [r for r in desk.log.records if r["kind"] in ("orders_refused", "desk_alert")]
    # the payment link and its mails of day 0, 1 and 3 are this client's own: one record, and two for each mail
    link = [r for r in desk.log.records if r["kind"] == "pay_link" or ":mail-pay" in r["data"].get("key", "")]
    assert len(link) == 1 + 3 * 2
    assert 12 <= len(refused) <= 3 * 4 + 5 and len(w.events) - n - len(link) <= 3 * 4 + 5


def test_a_nudge_brings_the_look_at_once_and_a_few_hours_of_often(w):
    desk, job = at(w, "PAYMENT")
    pass_time(w, desk, 5)
    w.pay(w.invoice(desk, job))
    desk.nudge(job)
    desk.tick()
    assert desk.book.jobs[job].state != "PAYMENT"


def test_without_a_nudge_a_payment_is_found_within_six_hours(w):
    desk, job = at(w, "PAYMENT")
    pass_time(w, desk, 5)
    w.pay(w.invoice(desk, job))
    pass_time(w, desk, 0.25)
    assert desk.book.jobs[job].state != "PAYMENT"


def test_the_files_go_on_their_day_and_not_a_day_later(w):
    desk, job = at(w, "DELIVERED")
    w.connected["shop-1"] = False
    pass_time(w, desk, 89.9)
    j = desk.book.jobs[job]
    assert not j.trimmed
    pass_time(w, desk, 0.15)
    assert j.trimmed


def test_a_ledger_that_can_be_read_and_takes_no_record_turns_health_red_while_a_job_is_at_work(w):
    desk, job = at(w, "PAYMENT")
    pass_time(w, desk, 2)

    def refuse(*a):
        raise LedgerSilent()

    desk.journal.ledger.record = refuse
    red = None
    for i in range(6 * 30):
        w.clock.advance(minutes=10)
        desk.tick()
        if red is None and not desk.health()["ok"]:
            red = i / 6
    assert red is not None and red <= 26, red


def test_a_disk_that_takes_no_line_turns_health_red_on_an_idle_day_too(w):
    desk = w.desk()
    pass_time(w, desk, 1)

    def full(line):
        from store import StoreWriteError

        raise StoreWriteError("full")

    desk.log.write_pending = full
    for _ in range(18):
        w.clock.advance(minutes=10)
        desk.tick()
    assert desk.health()["why"] == "NOTHING_LANDS"
    with pytest.raises(Unavailable):
        desk.take(order())


def test_the_files_go_on_their_minute_also_when_the_daily_look_falls_at_another_hour(w):
    desk, job = at(w, "DELIVERED")
    w.connected["shop-1"] = False
    j = desk.book.jobs[job]
    pass_time(w, desk, 5.5)
    desk.nudge(job)  # from now on the daily look falls half a day beside the keeping day
    pass_time(w, desk, 84.45)
    assert not j.trimmed
    pass_time(w, desk, 0.07)
    assert j.trimmed
