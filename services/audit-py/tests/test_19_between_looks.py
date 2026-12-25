"""What happens between a moment that ends something and the look that acts on it. The clock judges the moment, never
whether the next look has run (life 3244 of the payment-link engineer)."""

import ast
from datetime import timedelta
from pathlib import Path

import desk as desk_module
import plain_words
import pytest
from errors import FounderRefused, Refused, Unavailable
from standins import World, correct, door, tap, tokens
from test_03_walks import at, mails, run

NEW = "right@example.com"


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "d")


def later(w, desk, **time):
    """Time passes and nobody looks at the job; the ledger is heard, so the clock is sure."""
    w.clock.advance(**time)
    desk.journal.hear()


def test_3244_a_correction_after_the_keeping_day_is_refused_before_the_next_look_too(w):
    desk, job = at(w, "DELIVERED")
    j = desk.book.jobs[job]
    later(w, desk, days=90, minutes=1)
    assert not j.trimmed and j.state == "DELIVERED"  # nobody has looked yet
    kept = set(w.kept)
    with pytest.raises(Refused, match="FILES_ARE_DELETED") as e:
        correct(desk, job, j.n, NEW, "TYPING_ERROR")
    assert "deleted after 90 days" in e.value.sentence and "nothing can be sent any more" in e.value.sentence
    assert set(w.kept) == kept and j.addresses == 0  # the new address was not even stored
    w.connected["shop-1"] = False
    run(w, desk, times=4)
    assert j.state == "DONE" and j.hold is None and len(mails(w, "report_is_ready")) == 1


@pytest.mark.parametrize("before", [1, 60 * 24])
def test_a_correction_in_time_is_honoured_also_when_the_next_look_comes_after_the_day(w, before):
    desk, job = at(w, "DELIVERED")
    j = desk.book.jobs[job]
    later(w, desk, days=90, minutes=-before)
    correct(desk, job, j.n, NEW, "TYPING_ERROR")
    later(w, desk, minutes=before + 60)
    run(w, desk, times=4)
    assert j.state == "DELIVERED" and [m["to"] for m in mails(w, "report_is_ready")][1:] == [NEW]
    assert door(desk, tokens(w)[-1]) == "live"


def test_a_correction_that_is_written_across_the_moment_is_whole_or_refused(w):
    """The new address is stored a moment before the day, and the record would come after it."""
    desk, job = at(w, "DELIVERED")
    j = desk.book.jobs[job]
    later(w, desk, days=90, minutes=-1)
    put = desk.near.files.put

    def slow(job_, kind, data):
        out = put(job_, kind, data)
        w.clock.advance(minutes=2)
        return out

    desk.near.files.put = slow
    with pytest.raises(Refused, match="FILES_ARE_DELETED"):
        correct(desk, job, j.n, NEW, "TYPING_ERROR")
    desk.near.files.put = put
    w.connected["shop-1"] = False
    run(w, desk, times=4)
    assert j.state == "DONE" and not [k for k in w.kept if k[1] == "contact"]


def test_without_a_sure_time_nobody_knows_whether_the_files_are_still_there(w):
    desk, job = at(w, "DELIVERED")
    w.clock.at += timedelta(days=400)
    with pytest.raises(Unavailable, match="CLOCK_UNSURE"):
        correct(desk, job, desk.book.jobs[job].n, NEW, "TYPING_ERROR")


@pytest.mark.parametrize("state", ["CONTRACT", "ACCESS"])
def test_a_correction_after_the_fourteen_days_is_refused_before_the_order_closes(w, state):
    desk, job = at(w, state)
    j = desk.book.jobs[job]
    later(w, desk, days=14, minutes=1)
    with pytest.raises(Refused, match="ORDER_IS_OVER") as e:
        correct(desk, job, j.n, NEW, "TYPING_ERROR")
    assert "14 days" in e.value.sentence
    run(w, desk, times=3)
    assert j.state in ("CLOSING", "CLOSED_UNPAID")


def test_in_payment_the_fourteen_days_are_finances_to_judge(w):
    """A bank payment on its way keeps the order open after day 14, so the clock alone does not refuse there."""
    desk, job = at(w, "PAYMENT")
    j = desk.book.jobs[job]
    later(w, desk, days=14, minutes=1)
    correct(desk, job, j.n, NEW, "TYPING_ERROR")
    run(w, desk, times=3)
    assert j.state in ("CLOSING", "CLOSED_UNPAID") and j.hold is None


ENDS_AT = {"CONTRACT": 14, "ACCESS": 14, "PAYMENT": 14, "DELIVERED": 90}


@pytest.mark.parametrize("state", ENDS_AT)
@pytest.mark.parametrize("what", ["stop", "continue", "release", "reject", "seen", "cancel", "address"])
def test_no_word_between_the_moment_and_the_look_leaves_a_job_that_hangs(w, state, what):
    """Accepted or refused: afterwards the job ends by itself, with no hold and with nothing sent on deleted files."""
    desk, job = at(w, state)
    j = desk.book.jobs[job]
    later(w, desk, days=ENDS_AT[state], minutes=1)
    try:
        if what == "cancel":
            desk.cancel(job)
        elif what == "address":
            correct(desk, job, j.n, NEW, "TYPING_ERROR")
        else:
            more = {"sha256": j.report_sha} if what in ("release", "reject") else {}
            more |= {"finding": 1} if what == "seen" else {"hold": 1} if what == "continue" else {}
            tap(desk, what, job, j.n, reason="A_GOOD_REASON", **more)
    except Refused as e:
        assert e.sentence.endswith(".")
    sent = len(w.sent)
    for _ in range(200):
        if j.at_rest:
            break
        w.people(desk, job)
        w.clock.advance(hours=30)
        desk.tick()
    assert j.at_rest and j.hold is None and w.wrong == [] and len(w.sent) == sent
    assert j.state == ("DONE" if state == "DELIVERED" else "CLOSED_UNPAID" if what != "stop" else j.state)


def test_every_refusal_of_the_desk_has_a_sentence_for_andre():
    codes = set()
    for n in ast.walk(ast.parse(Path(desk_module.__file__).read_text())):
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "Refused":
            codes |= {a.value for a in n.args if isinstance(a, ast.Constant)}
    assert FounderRefused("ANDRE_NOT_CONFIGURED").sentence != FounderRefused("ANDRE_APPROVAL_INVALID").sentence
    assert len(codes) > 18 and codes <= set(plain_words.REFUSED)
    assert all(s.endswith(".") and "_" not in s for s in plain_words.REFUSED.values())
    assert Refused("SOMETHING_NEW").sentence.endswith(".")


def test_an_end_that_had_no_sure_time_gets_one_within_the_hour_and_the_files_go(w):
    """Lives 3230, 3378, 3394 and 3406. Nothing else is written on an idle desk, so the date would never come."""
    desk, job = at(w, "CONTRACT")
    j = desk.book.jobs[job]
    tap(desk, "stop", job, j.n)
    w.connected["shop-1"] = True  # so that it stays in CLOSING until he closes it himself
    desk.tick()
    assert j.state == "CLOSING"
    w.clock.at += timedelta(days=400)
    tap(desk, "stop", job, j.n, reason="CLOSE_IT")
    desk.tick()
    assert (j.state, j.since) == ("CLOSED_BY_ANDRE", None)
    w.clock.at = w.clock.true
    desk.nudge(job)  # a look before the date is there
    desk.tick()
    for _ in range(12):
        w.clock.advance(minutes=10)
        desk.tick()
        assert desk.health()["errors"] == {}
    assert j.since is not None and w.clock.now() - j.since < timedelta(hours=2)


def test_an_invoice_that_can_still_be_paid_after_andre_closed_the_order_is_told_and_then_put_to_rest(w):
    """Life 3394: the kill switch hid it in CLOSING, he closed the order himself, and the client could still pay."""
    desk, job = at(w, "PAYMENT")
    j = desk.book.jobs[job]
    w.killed_jobs.add(job)
    for reason in ("A_GOOD_REASON", "CLOSE_IT"):
        tap(desk, "stop", job, j.n, reason=reason)
        desk.tick()
    assert j.state == "CLOSED_BY_ANDRE"
    run(w, desk, minutes=60 * 24, times=3)
    assert "INVOICE_IS_TO_BE_VOIDED" in desk.view(job)["waits_for"] and "INVOICE_IS_TO_BE_VOIDED" in j.alerts
    w.invoice(desk, job).update(status="void", page="ended")
    w.connected["shop-1"] = False
    run(w, desk, minutes=60 * 24, times=100)
    assert j.at_rest and desk.view(job)["waits_for"] == []
