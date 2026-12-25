"""The store is measured once more when the client presses the payment button (``at_the_button.py``). The page and the
button come with the payment link; here the press is what that code does right before it asks Finance for a page."""

import at_the_button as button
import mail_texts
import pytest
from errors import LookAgain
from net_detection import HttpDetection
from plugs import StoreAudit
from ports import NotYet
from standins import World, correct, tap
from store_programs import KEY, KID
from test_03_walks import at, mails
from test_18_mail import MailWorld, go, told
from worker import Worker

NO = {"readable": "no", "reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 1001}


def press(desk, job):
    near, j = desk.near, desk.book.jobs[job]
    look = Worker(desk.journal, desk.book, near, desk.links, lambda _: False, desk.worker.set)
    look._words = j.words
    word = button.store_says(look, j)
    desk.nudge(job)
    return word


def asked(w):
    return w.count.get("detection.measure", 0)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "d")


@pytest.fixture
def pays(w):
    """The invoice was issued two days ago, and the client presses now."""
    desk, job = at(w, "PAYMENT")
    for _ in range(8):
        desk.tick()
        w.clock.advance(hours=6)
    return desk, job


def test_a_store_that_is_still_in_order_is_asked_once_for_many_presses(w, pays):
    before = asked(w)
    assert [press(*pays) for _ in range(5)] == [None] * 5 and asked(w) == before + 1
    w.clock.advance(minutes=11)
    assert press(*pays) is None and asked(w) == before + 2
    w.walk(*pays, to="DELIVERED")
    assert w.wrong == []


def test_a_yes_from_before_the_invoice_counts_when_it_is_fresh(w):
    desk, job = at(w, "INVOICE")
    desk.tick()
    w.invoice(desk, job)["status"] = "issued"
    desk.nudge(job)
    desk.tick()
    assert desk.book.jobs[job].state == "PAYMENT"
    before = asked(w)
    w.size = NO
    assert press(desk, job) is None and asked(w) == before


@pytest.mark.parametrize(
    "size, word, cause",
    [
        (NO, "store_no", "STORE_REFUSED_AT_PAYMENT"),
        ({**NO, "reason": "STORE_CURRENCY_UNSUPPORTED"}, "store_no", "STORE_REFUSED_AT_PAYMENT"),
        ({**NO, "reason": "STORE_SHOP_MISMATCH"}, "our_side", "STORE_REFUSED_AT_PAYMENT"),
        ({**NO, "reason": "PAYMENT_METHODS_REFUSED"}, "store_right", "PAYMENT_METHODS_REFUSED"),
        ({**NO, "reason": "AUDIT_CHECKS_OFF"}, "our_side", "AUDIT_CHECKS_OFF"),
        ({"checks": []}, "our_side", "AUDIT_CHECKS_OFF"),
        ({"readable": "unknown", "reason": "COUNT_NOT_EXACT"}, "not_now", "COUNT_NOT_EXACT"),
        ({"readable": "maybe"}, "not_now", "STORE_NOT_CHECKED_AT_PAYMENT"),
    ],
)
def test_without_a_yes_there_is_a_true_word_for_him_and_one_for_andre(w, pays, size, word, cause):
    desk, job = pays
    w.size = size
    assert press(desk, job) == word
    desk.tick()
    assert desk.view(job)["waits_for"] == [cause] and desk.book.jobs[job].state == "PAYMENT"
    w.size = {}
    w.clock.advance(minutes=11)
    assert press(desk, job) is None
    desk.tick()
    assert desk.view(job)["waits_for"] == []


def test_a_read_that_only_waits_for_its_turn_is_no_news_for_andre(w, pays):
    desk, job = pays
    plug = desk.near.audits["store_audit"]

    def busy(client, limit=None):
        raise NotYet("STORE_SYNC_CAPACITY", None, alert=False)

    plug.measure = busy
    assert press(desk, job) == "not_now"
    desk.tick()
    assert desk.view(job)["waits_for"] == []


def test_every_answer_counts_ten_minutes_and_a_silence_does_not(w, pays):
    desk, job = pays
    w.size, before = NO, asked(w)
    assert [press(desk, job) for _ in range(5)] == ["store_no"] * 5 and asked(w) == before + 1
    w.clock.advance(minutes=11)
    w.always["detection.measure"] = "silent"
    records = len(desk.log.records)
    assert [press(desk, job) for _ in range(5)] == ["not_now"] * 5 and asked(w) == before + 6
    assert len(desk.log.records) == records + 1  # one for all of them
    w.always.clear()
    w.size = {}
    assert press(desk, job) is None


@pytest.mark.parametrize("reason", ["STORE_SHOP_MISMATCH", "PAYMENT_METHODS_REFUSED"])
def test_a_no_of_any_kind_is_not_asked_again_at_each_press(w, pays, reason):
    desk, job = pays
    w.size, before = {**NO, "reason": reason}, asked(w)
    assert len({press(desk, job) for _ in range(5)}) == 1 and asked(w) == before + 1


def test_after_a_clear_no_nobody_asks_him_for_money_until_a_press_finds_a_yes(w, pays):
    desk, job = pays
    w.size = NO
    press(desk, job)
    correct(desk, job, desk.book.jobs[job].n, "right@example.com", "ADDRESS_CORRECTED")
    pages = len(mails(w, "payment_page"))
    for _ in range(12):
        desk.tick()
        w.clock.advance(hours=6)
    assert len(mails(w, "payment_page")) == pages
    w.size = {}
    assert press(desk, job) is None
    desk.tick()
    assert len(mails(w, "payment_page")) == pages + 1


def test_the_order_ends_on_day_14_or_when_andre_stops_it(w, pays):
    desk, job = pays
    w.size = NO
    press(desk, job)
    for _ in range(13 * 4):
        desk.tick()
        w.clock.advance(hours=6)
    assert desk.book.jobs[job].state != "PAYMENT" and w.live == []


def test_andre_hears_of_it_once_and_which_no_it_was(tmp_path):
    a = MailWorld(tmp_path / "d", "andre@example.com")
    desk, job = at(a, "PAYMENT")
    go(a, desk, 48, 60)
    a.size = NO
    for _ in range(3):
        press(desk, job)
        go(a, desk, 24, 60)
    (mail,) = [m for m in told(a) if "STORE_REFUSED_AT_PAYMENT" in m["text"]]
    assert "Stop the order and void its invoice" in mail["text"] and "MORE_ORDERS_THAN_LIMIT]" in mail["text"]
    assert mail_texts.for_andre([["AJ-1", "STORE_REFUSED_AT_PAYMENT", None]])["text"]


def test_a_passing_trouble_leaves_andres_list_after_a_day(w, pays):
    desk, job = pays
    w.size = {"readable": "unknown", "reason": "COUNT_NOT_EXACT"}
    press(desk, job)
    desk.tick()
    assert desk.view(job)["waits_for"] == ["COUNT_NOT_EXACT"]
    w.clock.advance(hours=25)
    desk.tick()
    assert desk.view(job)["waits_for"] == []


@pytest.mark.parametrize("silent", [False, True])
def test_a_stop_that_comes_during_the_question_wins(w, pays, silent):
    desk, job = pays
    look = desk.near.audits["store_audit"].measure

    def meanwhile(client, limit=None):
        tap(desk, "stop", job, desk.book.jobs[job].n)
        return look(client, limit)

    if silent:  # the second silence writes nothing, so nothing but the look itself can notice the stop
        w.always["detection.measure"] = "silent"
        press(desk, job)
    desk.near.audits["store_audit"].measure = meanwhile
    with pytest.raises(LookAgain):
        press(desk, job)
    desk.tick()
    assert desk.book.jobs[job].state != "PAYMENT"


def test_the_answer_is_known_after_a_restart(w, pays):
    desk, job = pays
    w.size = NO
    press(desk, job)
    before = asked(w)
    desk.close()
    desk = w.desk()
    assert press(desk, job) == "store_no" and asked(w) == before


def test_a_site_audit_has_nothing_to_measure(w):
    desk, job = at(w, "PAYMENT", product="site_audit")
    records = len(desk.log.records)
    assert press(desk, job) is None and len(desk.log.records) == records


def test_the_client_waits_twenty_seconds_and_no_longer(monkeypatch):
    d, limits = HttpDetection("https://detection.example", KID, KEY), []

    def ask(method, path, *, limit, **more):
        limits.append(limit)
        raise NotYet("STORE_READS_DISABLED")

    monkeypatch.setattr(d, "_ask", ask)
    for more in ((), (button.LIMIT_S,)):
        with pytest.raises(NotYet):
            StoreAudit(d, None).measure("shop-1", *more)
    assert limits == [60.0, 20.0]
