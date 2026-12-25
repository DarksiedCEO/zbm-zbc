"""Round 2, money after the end and the keeping time (PLAN-2 part 6, condition G3). Rows A4, A11 and A15."""

import pytest
import states as st
from errors import Refused
from settings import Settings
from standins import World, door, tap, tokens
from test_03_walks import at, run

DAY = 60 * 24


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


def kinds(w, job):
    return sorted({k[1] for k in w.kept if k[0] == job})


def ended(w, how):
    """A job at one of its ends, long before its keeping day."""
    if how == "CLOSED_UNPAID":
        desk, job = at(w, "PAYMENT")
        run(w, desk)
        tap(desk, "stop", job, desk.book.jobs[job].n)
    else:
        desk, job = at(w, "RELEASE")
        if how == "CLOSED_BY_ANDRE":
            tap(desk, "stop", job, desk.book.jobs[job].n)
            desk.tick()
            tap(desk, "close", job, desk.book.jobs[job].n, reason="MONEY_MAY_NOT_GO_BACK")
        else:
            w.take_back(w.invoice(desk, job), "refunded" if how == "REFUNDED" else "charged_back")
    desk.tick()
    w.people(desk, job)
    run(w, desk, times=2)
    assert desk.book.jobs[job].state == how, desk.book.jobs[job].state
    return desk, job


# ---- A4: no end on a word that is not on the list
@pytest.mark.parametrize("word", ["on_its_way", "unclear", "part", "here", "extra", "disputed", "gone"])
def test_a4_closing_ends_on_no_other_word_than_none(w, word):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    tap(desk, "stop", job, desk.book.jobs[job].n)
    desk.tick()
    inv = w.invoice(desk, job)
    inv.update(status="void", page="ended", says={"state": word, "deliver_ok": False})
    w.connected["shop-1"] = False
    run(w, desk, minutes=DAY, times=3)
    j = desk.book.jobs[job]
    wanted = {"on_its_way": ("CLOSING",), "unclear": ("CLOSING",), "gone": ("CHARGED_BACK",)}
    assert j.state in wanted.get(word, ("REFUND_DUE",))
    assert {"on_its_way": "MONEY_ON_ITS_WAY", "unclear": "MONEY_UNCLEAR"}.get(word, "CONTRACT_IS_AWAITED") in j.alerts


# ---- A11: money that moves after an end reaches Andre
@pytest.mark.parametrize("day", [1, 80, 89, 120])
@pytest.mark.parametrize("how", ["REFUNDED", "CHARGED_BACK", "CLOSED_UNPAID", "CLOSED_BY_ANDRE"])
def test_a11_money_that_comes_back_after_an_end_is_told_until_andre_has_seen_it(w, how, day):
    desk, job = ended(w, how)
    inv, j = w.invoice(desk, job), desk.book.jobs[job]
    inv["says"] = {"settled": False}
    run(w, desk, minutes=DAY, times=day)
    assert j.finding is None and "MONEY_MOVED_AFTER_THE_END" not in j.alerts
    word = "gone" if how == "CLOSED_BY_ANDRE" else "here"
    inv["says"] = {"settled": True, "state": word, "money_seen": True, "deliver_ok": False}
    run(w, desk, minutes=DAY, times=4)
    told = [r for r in desk.log.records if r["kind"] == "alert" and r["data"]["code"] == "MONEY_MOVED_AFTER_THE_END"]
    assert len(told) == 1 and "MONEY_MOVED_AFTER_THE_END" in desk.view(job)["waits_for"]
    assert j.state == how and desk.view(job)["finding"] == j.finding and not j.at_rest
    with pytest.raises(Refused, match="ANOTHER_FINDING"):
        tap(desk, "seen", job, j.n, finding=j.finding - 1)
    tap(desk, "seen", job, j.n)
    run(w, desk, minutes=DAY, times=100)
    assert j.finding is None and j.at_rest and j.wiped


def test_an_ended_job_is_asked_once_a_day_and_at_rest_never(w):
    desk, job = ended(w, "REFUNDED")
    w.invoice(desk, job)["says"] = {"settled": False}
    before = w.count["finance.status"]
    run(w, desk, minutes=60, times=24 * 10)
    assert 9 <= w.count["finance.status"] - before <= 11
    del w.invoice(desk, job)["says"]
    run(w, desk, minutes=DAY, times=100)
    assert desk.book.jobs[job].at_rest
    before = w.count["finance.status"]
    run(w, desk, minutes=DAY, times=20)
    assert w.count["finance.status"] == before


@pytest.mark.parametrize("says", [{}, {"settled": None}, {"settled": "true"}, {"settled": 1}])
def test_settled_is_only_the_word_true(w, says):
    desk, job = ended(w, "REFUNDED")
    real = w.finance_says
    w.finance_says = lambda i: {**{k: v for k, v in real(i).items() if k != "settled"}, **says}
    run(w, desk, minutes=DAY, times=120)
    assert not desk.book.jobs[job].at_rest and desk.book.jobs[job].wiped  # nothing was released: nothing to prove


# ---- A15: what Andre is told to refund
@pytest.mark.parametrize(
    "change,allow,told",
    [
        ({}, True, "REFUND_IS_DUE"),
        ({}, False, "NO_REFUND_NOW"),
        ({"held": True}, True, "NO_REFUND_NOW"),
        ({"dispute": "open"}, True, "NO_REFUND_NOW"),
        ({"says": {"deliver_ok": False}}, True, "NO_REFUND_NOW"),
        ({"says": {"state": "on_its_way", "deliver_ok": False}}, True, "NO_REFUND_NOW"),
        ({"refunded": "10.00", "taken_back": "part"}, True, "REFUND_IS_DUE"),
        ({"refunded": "10.00", "taken_back": "part", "dispute": "open"}, True, "NO_REFUND_NOW"),
    ],
)
def test_a15_a_refund_is_advised_only_when_the_money_is_free(w, change, allow, told):
    desk, job = at(w, "RELEASE")
    w.invoice(desk, job).update(change)
    w.allow["shop-1"] = allow
    tap(desk, "stop", job, desk.book.jobs[job].n)
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert j.state == "REFUND_DUE" and {"REFUND_IS_DUE", "NO_REFUND_NOW"} & set(j.alerts) == {told}


# ---- G3: what is kept, and how long
def test_g3_on_the_keeping_day_all_goes_but_the_report_and_later_the_report_too(w):
    desk, job = at(w, "DELIVERED")
    j, inv = desk.book.jobs[job], w.invoice(desk, job)
    inv["dispute"] = "open"
    w.connected["shop-1"] = False
    run(w, desk, minutes=DAY, times=29)
    assert door(desk, tokens(w)[0]) == "live"
    run(w, desk, minutes=DAY, times=60)
    assert "order" in kinds(w, job) and "report" in kinds(w, job) and door(desk, tokens(w)[0]) == "ended"
    run(w, desk, minutes=DAY, times=3)
    assert kinds(w, job) == ["report"] and j.state == "DELIVERED" and door(desk, tokens(w)[0]) != "live"
    run(w, desk, minutes=DAY, times=60)
    assert kinds(w, job) == ["report"]
    inv["dispute"] = "won"
    run(w, desk, minutes=DAY, times=3)
    assert kinds(w, job) == [] and j.at_rest


@pytest.mark.parametrize("finance", ["never settled", "silent", "disputed"])
def test_g3_the_last_day_comes_whatever_finance_says_and_andre_is_told_before(w, finance):
    desk, job = at(w, "DELIVERED")
    j, inv = desk.book.jobs[job], w.invoice(desk, job)
    w.connected["shop-1"] = False
    if finance == "disputed":
        inv["dispute"] = "open"
    elif finance == "silent":
        run(w, desk)
        w.always["finance.status"] = "silent"
    else:
        inv["says"] = {"settled": False}
    seen = []
    for day in range(200):
        desk.tick()
        seen.append(("LAST_DAY_NEAR" in j.alerts, bool(kinds(w, job))))
        w.clock.advance(days=1)
    warned, gone = seen.index((True, True)), seen.index((True, False))
    assert 165 <= warned <= 168 and 179 <= gone <= 182 and not any(kept for _, kept in seen[gone:])


def test_g3_a_new_money_movement_moves_the_last_day(w):
    desk, job = at(w, "DELIVERED")
    inv = w.invoice(desk, job)
    w.connected["shop-1"] = False
    inv["says"] = {"settled": False}
    run(w, desk, minutes=DAY, times=100)
    inv.update(refunded="10.00", taken_back="part")
    run(w, desk, minutes=DAY, times=170)
    assert kinds(w, job) == ["report"]
    run(w, desk, minutes=DAY, times=15)
    assert kinds(w, job) == []


def test_nothing_private_about_the_money_is_in_the_log(w):
    from pathlib import Path

    desk, job = at(w, "RELEASE")
    w.invoice(desk, job).update(refunded="123.45", taken_back="part")
    run(w, desk)
    text = Path(w.folder, "audit_log.jsonl").read_text() + repr(w.events)
    assert "123.45" not in text and '"word":"part/none/free"' in text


def test_the_settings_have_limits():
    assert (Settings().link_days, Settings().keep_days, Settings().last_days) == (30, 90, 180)
    with pytest.raises(ValueError, match="link_days"):
        Settings(link_days=31, keep_days=30)
    for bad in ({"keep_days": 0}, {"keep_days": 91}, {"last_days": 30}, {"last_days": 9999}, {"keep_days": "90"}):
        with pytest.raises(ValueError):
            Settings(**bad)


def test_a_shorter_keeping_time_is_kept_to(tmp_path):
    w = World(tmp_path / "data", Settings(link_days=10, keep_days=10))
    desk, job = at(w, "DELIVERED")
    w.connected["shop-1"] = False
    assert (desk.book.jobs[job].link.expires_at - w.clock.now()).days <= 10
    run(w, desk, minutes=DAY, times=12)
    assert desk.book.jobs[job].state == "DONE" and kinds(w, job) == []
    assert st.DONE == "DONE"


@pytest.mark.parametrize("state", ["PAYMENT", "AUDIT", "RELEASE", "DELIVERY"])
def test_a_debit_the_bank_took_back_holds_the_job_and_is_no_refund(w, state):
    """Finance: ``gone`` with nothing refunded and nothing charged back. He never paid; Andre decides."""
    desk, job = at(w, state)
    inv, j = w.invoice(desk, job), desk.book.jobs[job]
    inv["says"] = {"state": "gone", "deliver_ok": False, "money_seen": True}
    run(w, desk, times=3)
    assert (j.state, j.hold, j.hold_detail) == (state, "PARTLY_TAKEN_BACK", "BANK_TOOK_IT_BACK") and w.live == []
    tap(desk, "stop", job, j.n)
    run(w, desk, times=2)
    assert j.state == "CHARGED_BACK" and "REFUND_IS_DUE" not in j.alerts


def test_money_that_arrives_on_a_void_invoice_is_to_be_refunded(w):
    desk, job = at(w, "PAYMENT")
    run(w, desk)
    tap(desk, "stop", job, desk.book.jobs[job].n)
    desk.tick()
    w.invoice(desk, job).update(status="void", page="ended", says={"state": "here", "deliver_ok": False})
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert j.state == "REFUND_DUE" and "REFUND_IS_DUE" in j.alerts


def test_the_money_is_watched_after_the_files_are_gone(w):
    """A card payment settles after about 18 months. The files go on the last day, the watching goes on."""
    desk, job = at(w, "DELIVERED")
    j, inv = desk.book.jobs[job], w.invoice(desk, job)
    w.connected["shop-1"] = False
    inv["says"] = {"settled": False}
    run(w, desk, minutes=DAY, times=300)
    assert j.wiped and not j.at_rest and j.state == "DONE"
    inv["says"] = {"settled": False, "state": "disputed", "dispute": "open", "deliver_ok": False}
    run(w, desk, minutes=DAY, times=2)
    assert "MONEY_MOVED_AFTER_THE_END" in j.alerts
    tap(desk, "seen", job, j.n)
    inv["says"] = {"settled": True}
    run(w, desk, minutes=DAY, times=2)
    assert j.finding is not None  # it moved once more
    tap(desk, "seen", job, j.n)
    run(w, desk, minutes=DAY, times=2)
    assert j.at_rest
