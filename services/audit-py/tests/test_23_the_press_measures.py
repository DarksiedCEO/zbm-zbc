"""The real press of the payment link and the measuring before it (``at_the_button.py``)."""

from datetime import timedelta

import at_the_button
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
        ({**NO, "reason": "AUDIT_CHECKS_OFF"}, "our_side"),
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


FAULTS = [
    ({**NO, "reason": "PAYMENT_METHODS_REFUSED"}, [], "store_right", "PAYMENT_METHODS_REFUSED"),
    ({**NO, "reason": "AUDIT_CHECKS_OFF"}, [], "our_side", "AUDIT_CHECKS_OFF"),
    ({**NO, "reason": "STORE_SHOP_MISMATCH"}, [], "our_side", "STORE_REFUSED_AT_PAYMENT"),
    ({}, ["DETECTION_REFUSED", "LEDGER_REFUSED"], "our_side", "LEDGER_REFUSED"),
]


@pytest.mark.parametrize("close", ["", "silent"])
@pytest.mark.parametrize("size, wrong, word, cause", FAULTS)
def test_nobody_can_pay_for_an_audit_we_cannot_run_now(w, size, wrong, word, cause, close):
    """Also on the page of an earlier press, also when its closing got no answer at once and a silence came after it."""
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    w.clock.advance(hours=2)
    w.size, w.wrong_setup, w.faults["finance.close"] = size, wrong, [close]
    assert w.press(desk, job) == ("not_now" if close else word, None)
    if close:
        w.clock.advance(minutes=11)
        w.always["detection.measure"] = w.always["orchestrator.dry_run"] = "silent"
        w.faults["finance.close"] = ["silent"]
        assert w.press(desk, job) == ("not_now", None) and w.invoice(desk, job)["page"] == "open"
        w.always.clear()
        w.clock.advance(minutes=11)
        desk.tick()
    assert w.invoice(desk, job)["page"] == "ended"
    if not close:
        desk.tick()
        assert cause in desk.book.jobs[job].alerts
    w.size, w.wrong_setup = {}, []  # cured
    w.clock.advance(minutes=11)
    assert w.press(desk, job)[0] == "page" and w.invoice(desk, job)["page"] == "open"
    w.walk(desk, job, to="DELIVERED")
    assert w.wrong == [] and desk.book.jobs[job].state == "DELIVERED"


@pytest.mark.parametrize("how", ["no measure", "no dry run", "the ledger is silent to it", "not exact"])
def test_a_silence_is_no_known_fault_and_closes_nothing(w, how):
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    w.clock.advance(hours=2)
    if how == "the ledger is silent to it":
        w.wrong_setup = ["LEDGER_SILENT"]
    elif how == "not exact":
        w.size = {"readable": "unknown", "reason": "COUNT_NOT_EXACT"}
    else:
        w.always["detection.measure" if how == "no measure" else "orchestrator.dry_run"] = "silent"
    assert w.press(desk, job) == ("not_now", None)
    w.clock.advance(minutes=11)
    desk.tick()
    assert w.invoice(desk, job)["page"] == "open" and "finance.close" not in w.count


def test_a_rule_of_ours_that_is_over_closes_the_page_and_says_that_it_is_our_side(w):
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    read = desk.near.compliance.read
    desk.near.compliance.read = lambda c: {**read(c), "decision": "REFUSE", "rules_over": ["US-OFAC-04"]}
    assert w.press(desk, job) == ("our_side", None) and w.invoice(desk, job)["page"] == "ended"
    desk.near.compliance.read = read
    assert w.press(desk, job)[0] == "page"


@pytest.mark.parametrize("size, wrong, word, cause", FAULTS)
def test_a_payment_on_its_way_is_told_whatever_is_wrong(w, size, wrong, word, cause):
    desk, job, _ = ready(w)
    assert w.press(desk, job)[0] == "page"
    w.clock.advance(hours=2)
    w.size, w.wrong_setup = size, wrong
    w.invoice(desk, job)["page"] = "being_paid"
    assert w.press(desk, job) == ("on_its_way", None) and "finance.close" not in w.count


@pytest.mark.parametrize("took, left", [(0.4, 19.6), (15.0, 5.0), (19.5, None)])
def test_dry_run_and_measure_share_the_twenty_seconds(w, monkeypatch, took, left):
    desk, job, _ = ready(w)
    w.clock.advance(days=1)
    now, limits, plug = [100.0], [], desk.near.audits["store_audit"]
    monkeypatch.setattr(at_the_button.time, "monotonic", lambda: now[0])

    def ready_(limit=None):
        limits.append(limit)
        now[0] += took
        return []

    def measure(client, limit=None):
        limits.append(round(limit, 1))
        return {"readable": "yes", "orders": 5, "reason": ""}

    monkeypatch.setattr(plug, "ready", ready_)
    monkeypatch.setattr(plug, "measure", measure)
    assert w.press(desk, job)[0] == ("page" if left else "not_now")
    assert limits == [20.0, *([left] if left else [])]
