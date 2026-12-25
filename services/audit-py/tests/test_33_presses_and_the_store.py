"""Who presses often does not use up the questions about his own store (red team, SIP-3)."""

import pytest
from ports import Silent
from standins import World
from test_18_pay_link import ready


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "d")


def limited(w, desk, a_day=24):
    """Detection's own rule: so many measures of a store in a UTC day."""
    from net_detection import meaning

    det, asked = desk.near.audits["store_audit"].detection, []
    real = det.measure

    def measure(client, limit=None):
        day = w.clock.now().date()
        if sum(d == day for d in asked) >= a_day:
            raise meaning("STORE_BUDGET_EXHAUSTED")
        asked.append(day)
        return real(client, limit)

    det.measure = measure
    return asked


@pytest.mark.parametrize("every_s", [5, 90, 660])
def test_a_client_who_presses_all_day_always_gets_his_page(w, every_s):
    desk, job, _ = ready(w)
    asked = limited(w, desk)
    for _ in range(24 * 3600 // max(every_s, 60)):
        assert w.press(desk, job)[0] == "page"
        w.clock.advance(seconds=max(every_s, 60))
    assert max(asked.count(d) for d in set(asked)) <= 16
    assert "STORE_BUDGET_EXHAUSTED" not in desk.book.jobs[job].alerts


def test_while_the_store_is_silent_presses_use_up_little_too(w):
    desk, job, _ = ready(w)
    det, asked = desk.near.audits["store_audit"].detection, []

    def measure(client, limit=None):
        asked.append(client)
        raise Silent("STORE_UNAVAILABLE")

    real, det.measure = det.measure, measure
    w.clock.advance(minutes=11)
    for _ in range(300):
        assert w.press(desk, job)[0] == "not_now"
        w.clock.advance(seconds=90)
    assert len(asked) <= 10
    det.measure = real
    w.clock.advance(hours=3)
    assert w.press(desk, job)[0] == "page"


def test_a_fault_of_ours_is_seen_at_a_press_that_does_not_ask_the_store(w):
    desk, job, _ = ready(w)
    asked = limited(w, desk)
    for _ in range(12):
        w.press(desk, job)
        w.clock.advance(minutes=11)
    n = len(asked)
    w.wrong_setup = ["LEDGER_REFUSED"]
    w.clock.advance(minutes=11)
    assert w.press(desk, job)[0] == "our_side" and len(asked) == n


def test_questions_that_others_used_up_do_not_shut_him_out_for_the_day(w):
    desk, job, _ = ready(w)
    limited(w, desk, a_day=0)
    w.clock.advance(minutes=11)
    assert w.press(desk, job)[0] == "page"  # the store was measured today, and nothing else is wrong
    w.clock.advance(days=1)
    assert w.press(desk, job)[0] == "our_side"  # nobody has seen the store for a day


def test_a_no_is_not_kept_longer_than_the_questions_make_it(w):
    desk, job, _ = ready(w)
    w.clock.advance(minutes=11)
    w.size = {"readable": "no", "reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 2000}
    for _ in range(12):
        assert w.press(desk, job)[0] == "store_no"
        w.clock.advance(minutes=11)
    w.size = {}
    assert w.press(desk, job)[0] == "store_no"  # not asked again yet
    w.clock.advance(hours=3)
    assert w.press(desk, job)[0] == "page"


def test_a_yes_before_the_last_no_opens_nothing_when_the_questions_are_used_up(w):
    desk, job, _ = ready(w)  # measured yes on the way here
    w.clock.advance(minutes=11)
    w.size = {"readable": "no", "reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 2000}
    assert w.press(desk, job)[0] == "store_no"
    limited(w, desk, a_day=0)
    w.clock.advance(minutes=11)
    assert w.press(desk, job)[0] == "our_side" and "finance.page" not in w.count
