"""The real press of the payment link and the measuring before it (``at_the_button.py``)."""

from datetime import timedelta

import pytest
from pay_link import DEADLINE
from standins import World
from test_18_pay_link import kinds, ready

NO = {"readable": "no", "reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 1001}


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


@pytest.mark.parametrize(
    "size, word",
    [
        (NO, "store_no"),
        ({**NO, "reason": "PAYMENT_METHODS_REFUSED"}, "store_right"),
        ({**NO, "reason": "AUDIT_CHECKS_OFF"}, "not_now"),
        (None, "not_now"),
    ],
)
def test_without_a_yes_of_the_store_no_page_is_asked_for(w, size, word):
    desk, job, _ = ready(w)
    w.clock.advance(days=1)
    if size is None:
        w.always["detection.measure"] = "silent"
    w.size = size or {}
    for _ in range(3):
        assert w.press(desk, job) == (word, None)
    desk.tick()
    assert "finance.page" not in w.count
    assert desk.view(job)["waits_for"]
    w.always.clear()
    w.size = {}
    w.clock.advance(minutes=11)
    assert w.press(desk, job)[0] == "page"
    w.walk(desk, job, to="DELIVERED")
    assert w.wrong == [] and desk.book.jobs[job].state == "DELIVERED"


def test_a_page_that_is_open_closes_when_the_store_is_refused_at_a_later_press(w):
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    w.clock.advance(hours=2)
    w.size = NO
    assert w.press(desk, job) == ("store_no", None)
    assert w.count["finance.close"] == 1 and len(kinds(desk, "money_seen")) == 0
    assert w.invoice(desk, job)["page"] == "ended"
    w.size = {}
    w.clock.advance(minutes=11)
    assert w.press(desk, job)[0] == "page"


def refused_later(w, close):
    """He has an open page; hours later he presses again, the store has grown, and closing the page goes as ``close``."""
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    w.clock.advance(hours=2)
    w.size = NO
    w.faults["finance.close"] = [close]
    return desk, job, w.press(desk, job)


def test_an_old_page_whose_closing_got_no_answer_is_closed_by_the_next_look(w):
    desk, job, said = refused_later(w, "silent")
    assert said == ("not_now", None) and w.invoice(desk, job)["page"] == "open"
    w.clock.advance(minutes=11)
    desk.tick()
    assert w.invoice(desk, job)["page"] == "ended" and "STORE_REFUSED_AT_PAYMENT" in desk.book.jobs[job].alerts


@pytest.mark.parametrize("state, word", [("paid", "received"), ("on its way", "on_its_way")])
def test_who_paid_on_the_old_page_in_the_last_moment_is_not_told_that_he_did_not(w, state, word):
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    w.clock.advance(hours=2)
    w.size, inv, close = NO, w.invoice(desk, job), desk.near.finance.close_pages

    def late(request_id, invoice_id):
        w.pay(inv) if state == "paid" else inv.update(page="being_paid")
        return close(request_id, invoice_id)

    desk.near.finance.close_pages = late
    assert w.press(desk, job) == (word, None)


def test_a_refused_store_does_not_put_off_the_last_day(w):
    """The look on day 14 comes on the minute, as without the refusal."""
    desk, job, _ = ready(w)
    w.size = NO
    w.clock.advance(minutes=11)
    assert w.press(desk, job) == ("store_no", None)
    for _ in range(20):
        desk.tick()
        w.clock.advance(hours=1)
    j = desk.book.jobs[job]
    w.clock.advance(minutes=(DEADLINE - desk.worker._age(j)) / timedelta(minutes=1) - 60)
    desk.tick()
    w.clock.advance(minutes=61)
    desk.tick()
    assert j.state != "PAYMENT"


@pytest.mark.parametrize("reason, word", [("PAYMENT_METHODS_REFUSED", "store_right"), ("AUDIT_CHECKS_OFF", "not_now")])
def test_what_can_pass_does_not_close_a_page_that_is_open(w, reason, word):
    """Only a store that cannot be audited at all does. A right can be given back, and our own setup is not his fault."""
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    w.clock.advance(hours=2)
    w.size = {**NO, "reason": reason}
    assert w.press(desk, job) == (word, None)
    w.clock.advance(minutes=11)
    desk.tick()
    assert w.invoice(desk, job)["page"] == "open" and "finance.close" not in w.count
