"""Round 2, cause 2 (PLAN-2, part 4): every act of Andre names what it is for. Rows A5, A7 and A28 of the red team."""

import pytest
from errors import Refused
from ledger import LedgerSilent
from standins import ANDRE, World, correct, tap
from test_03_walks import STRAIGHT, at, mails, run


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def screen(desk, job, what, **more):
    """An act as it leaves the screen now. Sent later, it is the same bytes."""
    seen = desk.view(job)
    act = {"what": what, "job": job, "move": seen["move"], "number": seen["next_act"], **more}
    if what in ("release", "reject"):
        act["sha256"] = seen["report_sha256"]
    if what == "continue":
        act["hold"] = seen["hold_number"]
    return lambda: desk.act(ANDRE, **act)


def test_a5_a_release_sent_again_after_a_reject_is_dead(w):
    desk, job = at(w, "RELEASE")
    release = screen(desk, job, "release")
    release()
    release()  # the last act once more: already recorded, no error
    screen(desk, job, "reject", reason="WRONG_NUMBERS")()
    with pytest.raises(Refused, match="OLD_ACT"):
        release()
    desk.tick()
    assert desk.book.jobs[job].rejects == 1 and w.live == []


ACTS = {
    "continue": lambda d, j: screen(d, j, "continue"),
    "release": lambda d, j: screen(d, j, "release"),
    "reject": lambda d, j: screen(d, j, "reject", reason="WRONG_NUMBERS"),
    "address": lambda d, j: _address(d, j),
}


def _address(desk, job):
    seen = desk.view(job)
    args = (ANDRE, job, seen["move"], f"new{seen['next_act']}@example.com", "TYPING_ERROR")
    return lambda: desk.correct_address(*args, number=seen["next_act"])


@pytest.mark.parametrize("first", [*ACTS])
@pytest.mark.parametrize("then", [*ACTS, "stop"])
@pytest.mark.parametrize("looked", [False, True])
def test_every_act_is_dead_after_every_later_act(w, first, then, looked):
    desk, job = at(w, "RELEASE")
    w.allow["shop-1"] = False  # a hold, so that there is something to continue
    desk.tick()
    old = ACTS[first](desk, job)
    old()
    (ACTS[then](desk, job) if then != "stop" else screen(desk, job, "stop"))()
    if looked:
        desk.tick()
    size = len(desk.log)
    with pytest.raises(Refused, match="OLD_ACT"):
        old()
    assert len(desk.log) == size


def test_a7_an_old_continue_is_not_for_a_later_refusal(w):
    desk, job = at(w, "DELIVERY")
    w.faults["mail.send"] = ["no FIRST", "no SECOND"]
    desk.tick()
    first = screen(desk, job, "continue")
    first()
    desk.tick()
    j = desk.book.jobs[job]
    assert j.hold_detail == "SECOND"
    first()  # its bytes again: it is the last act, already recorded
    run(w, desk, times=5)
    assert j.hold_detail == "SECOND" and w.count["mail.send"] == 3  # the page's mail and two tries
    with pytest.raises(Refused, match="ANOTHER_HOLD"):
        tap(desk, "continue", job, j.n, hold=j.hold_no - 1)


def test_a28_a_continue_during_the_look_is_not_thrown_away(w):
    desk, job = at(w, "DELIVERY")
    w.faults["mail.send"] = ["no ADDRESS_REFUSED"]
    desk.tick()
    w.clock.advance(hours=25)
    j, real = desk.book.jobs[job], desk.worker._alert

    def alert(jb, why):
        real(jb, why)
        desk.worker._alert = real
        tap(desk, "continue", job, j.n)

    desk.worker._alert = alert
    desk.tick()
    assert j.state == "DELIVERED"


def test_a_continue_dies_with_its_hold(w):
    desk, job = at(w, "DELIVERY")
    w.allow["shop-1"] = False
    desk.tick()
    tap(desk, "continue", job, desk.book.jobs[job].n)
    run(w, desk)
    w.allow["shop-1"] = True
    w.faults["mail.send"] = ["no ADDRESS_REFUSED"]
    run(w, desk, times=4)
    assert desk.book.jobs[job].hold_detail == "ADDRESS_REFUSED"  # the old continue opened no new try


@pytest.mark.parametrize("restart", [False, True])
def test_the_last_act_again_is_answered_also_after_the_move_and_a_restart(w, restart):
    desk, job = at(w, "PAYMENT")
    stop = {"what": "stop", "job": job, "move": desk.view(job)["move"], "number": 1}
    desk.act(ANDRE, **stop)
    desk.tick()
    if restart:
        desk.close()
        desk = w.desk()
    size = len(desk.log)
    desk.act(ANDRE, **stop)
    assert len(desk.log) == size and desk.book.jobs[job].state == "CLOSING"


def test_an_act_with_something_that_does_not_belong_to_it_is_refused(w):
    desk, job = at(w, "RELEASE")
    j = desk.book.jobs[job]
    for what, more in (("stop", {"sha256": j.report_sha}), ("release", {"sha256": j.report_sha, "hold": 3})):
        with pytest.raises(Refused, match="ACT_FORM"):
            tap(desk, what, job, j.n, **more)
    for number in (0, 2, True, None):
        with pytest.raises(Refused):
            tap(desk, "stop", job, j.n, number=number)
    correct(desk, job, j.n, "right@example.com", "TYPING_ERROR")
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


def test_a28_a_stop_between_the_last_look_and_the_link_stops_the_link(w):
    desk, job = at(w, "DELIVERY")
    real = desk.worker._last_look

    def last_look(j):
        real(j)
        desk.worker._last_look = real
        tap(desk, "stop", job, j.n)

    desk.worker._last_look = last_look
    desk.tick()
    assert desk.book.jobs[job].state == "REFUND_DUE" and w.live == []


@pytest.mark.parametrize("change", ["ALLOW", "money", "kill switch", "nothing"])
def test_a_link_that_went_live_late_on_an_old_yes_is_ended_and_never_sent(w, change):
    """The ledger is silent while the link is published; the gate changes; a later round completes the line."""
    desk, job = at(w, "DELIVERY")
    real = desk.journal.ledger.record

    def silent_for_the_link(event_id, event_type, subject, digest, summary):
        if summary.startswith("link_published"):
            w.tried.add(event_id)
            raise LedgerSilent()
        return real(event_id, event_type, subject, digest, summary)

    desk.journal.ledger.record = silent_for_the_link
    desk.tick()
    desk.journal.ledger.record = real
    assert b"link_published" in desk.log.read_pending() and w.live == []
    if change == "ALLOW":
        w.allow["shop-1"] = False
    elif change == "money":
        w.take_back(w.invoice(desk, job))
    elif change == "kill switch":
        w.killed_jobs.add(job)
    w.clock.advance(hours=1)
    desk.tick()
    late = desk.book.jobs[job].link
    assert w.late and w.wrong == [] and (late is None or late.ended or late.token_sha256 not in w.late)
    if change == "nothing":
        assert desk.book.jobs[job].state == "DELIVERED"
    else:
        assert mails(w, "report_is_ready") == []
