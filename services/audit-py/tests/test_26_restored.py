"""The desk's disk is lost, and last night's comes back: nothing is sold, sent or run a second time without Andre, and
what cannot be found again is named to him."""

import copy
import shutil
from collections import Counter

import pytest
import restored
import states as st
from errors import BrokenLog, Refused
from standins import ANDRE, World, correct, order, private_texts, tap
from test_03_walks import at, mails, run
from test_18_mail import ANDRE_AT, MailWorld, go, told
from test_20_andre_desk import Desk, tool
from worker import sow_number

SET = "cold-" + "a" * 32
WAY = ["CONTRACT", "CLEARANCE", "ACCESS", "INVOICE", "PAYMENT", "AUDIT", "DOCUMENT", "RELEASE", "DELIVERY", "DELIVERED"]
LINKS = ("payment_page", "report_is_ready")


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "d")


def night(w):
    """What the backup holds: the folder, and the kept files of the stand-in."""
    copied = w.folder + "-night"
    shutil.rmtree(copied, ignore_errors=True)
    shutil.copytree(w.folder, copied)
    return copied, copy.deepcopy(w.kept)


def lose_the_disk(w, desk, saved, said=SET):
    """The disk is gone, and the backup is put in its place. Nothing else in the world changes."""
    if not desk.log.closed:
        desk.close()
    shutil.rmtree(w.folder)
    shutil.copytree(saved[0], w.folder)
    w.kept.clear()
    w.kept.update(copy.deepcopy(saved[1]))
    w.restored_from = said
    return w.desk()


def by_hand(w, desk, job, most=80):
    """Andre lets go on what holds; everybody else does his part."""
    for _ in range(most):
        j = desk.book.jobs[job]
        if j.state == "DELIVERED":
            return j
        w.walk(desk, job, to="DELIVERED", turns=6)
        if j.hold_detail in restored.WORDS and not j.asked_again:
            tap(desk, "continue", job, j.n)
    raise AssertionError((j.state, j.hold, j.hold_detail))


def done(w):
    """What must not happen twice."""
    kinds = Counter(b["kind"] for b in w.sent.values())
    return {**kinds, "runs": w.count.get("detection.sync", 0), "invoices": len(w.invoices)}


@pytest.mark.parametrize("later", range(1, 10))
@pytest.mark.parametrize("night_at", range(0, 9))
def test_from_every_night_to_every_morning(w, night_at, later):
    if later <= night_at:
        return
    desk, job = at(w, WAY[night_at])
    saved = night(w)
    w.walk(desk, job, to=WAY[later])
    before = done(w)
    desk = lose_the_disk(w, desk, saved)
    for _ in range(30):  # nobody taps anything
        w.clock.advance(hours=1)
        desk.tick()
    after = done(w)
    assert {k: after[k] for k, n in before.items() if n} == {k: n for k, n in before.items() if n}
    assert all(n <= 1 for n in after.values())  # what was not done yet is done once
    j = by_hand(w, desk, job)
    assert j.state == "DELIVERED" and w.wrong == [] and len(w.invoices) == 1
    assert w.states_of(desk, job)[-1] == "DELIVERED"
    end = done(w)
    assert end["report_is_ready"] <= 2 and end["runs"] <= 2
    desk.close()
    w.desk().close()  # the setting stays, the log fits, and nothing is handled a second time


@pytest.mark.parametrize("state", WAY[:9])
def test_without_the_word_restored_an_older_disk_is_refused_as_before(w, state):
    desk, job = at(w, state)
    saved = night(w)
    w.walk(desk, job, to=WAY[WAY.index(state) + 1])
    with pytest.raises(BrokenLog, match="THE_LEDGER_KNOWS_MORE_THAN_THIS_DISK"):
        lose_the_disk(w, desk, saved, said=None)


def test_the_old_disk_that_comes_back_stops_and_stops_the_new_one(w, tmp_path):
    desk, job = at(w, "PAYMENT")
    saved = night(w)
    w.walk(desk, job, to="AUDIT")
    desk.close()
    old = tmp_path / "old"
    shutil.copytree(w.folder, old)
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=3)
    desk.close()
    here, w.folder, w.restored_from = w.folder, str(old), None
    with pytest.raises(BrokenLog, match="KNOWS_MORE"):
        w.desk()
    w.folder, w.restored_from = here, SET
    w.events["aj-log.zz.99"] = {**next(iter(w.events.values())), "event_id": "aj-log.zz.99"}  # it wrote one more
    with pytest.raises(BrokenLog, match="KNOWS_MORE"):
        w.desk()


def test_the_same_night_comes_back_twice(w):
    desk, job = at(w, "PAYMENT")
    saved = night(w)
    w.walk(desk, job, to="RELEASE")
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=5)
    desk = lose_the_disk(w, desk, saved)
    assert by_hand(w, desk, job).state == "DELIVERED" and w.wrong == [] and len(w.invoices) == 1


def test_a_night_after_a_restore_comes_back(w):
    desk, job = at(w, "ACCESS")
    first = night(w)
    w.walk(desk, job, to="PAYMENT")
    desk = lose_the_disk(w, desk, first)
    w.walk(desk, job, to="PAYMENT")
    second = night(w)
    w.walk(desk, job, to="AUDIT")
    desk = lose_the_disk(w, desk, second, said="cold-" + "b" * 32)
    assert by_hand(w, desk, job).state == "DELIVERED" and len(w.invoices) == 1 and w.wrong == []


@pytest.mark.parametrize("fault", ["lost", "silent"])
@pytest.mark.parametrize("nth", [0, 1, 2])
def test_a_ledger_that_fails_during_the_restore_is_asked_again(w, fault, nth):
    desk, job = at(w, "PAYMENT")
    saved = night(w)
    w.walk(desk, job, to="RELEASE")
    w.faults["ledger.record"] = [""] * nth + [fault]
    desk = lose_the_disk(w, desk, saved)
    for _ in range(3):
        desk.tick()
        w.clock.advance(minutes=5)
    assert desk.journal.checked and sum(r["kind"] == "restored" for r in desk.log.records) == 1
    assert by_hand(w, desk, job).state == "DELIVERED" and len(w.invoices) == 1 and w.wrong == []


def test_what_an_earlier_restore_handled_is_not_lost_again(w):
    desk, job = lost_order(w, "ACCESS")
    desk.take(order())
    w.walk(desk, job, to="ACCESS")
    desk = lose_the_disk(w, desk, night(w), said="cold-" + "b" * 32)
    assert desk.book.lost.orders == {} and desk.book.lost.calls == {}
    assert by_hand(w, desk, job).state == "DELIVERED"


def test_his_new_release_is_word_enough_for_a_new_link(w):
    desk, job = at(w, "RELEASE")
    saved = night(w)
    w.walk(desk, job, to="DELIVERED")
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=3)
    j = desk.book.jobs[job]
    assert j.state == "RELEASE" and len(mails(w, "report_is_ready")) == 1
    tap(desk, "release", job, j.n, sha256=j.report_sha)
    run(w, desk, times=2)
    assert j.state == "DELIVERED" and len(mails(w, "report_is_ready")) == 2


# ---- acts of Andre's and of the client's
@pytest.mark.parametrize("what", ["stop", "cancel", "address"])
def test_an_act_that_went_with_the_disk_holds_the_order_at_once(w, what):
    desk, job = at(w, "ACCESS")
    w.connected["shop-1"] = False
    saved = night(w)
    j = desk.book.jobs[job]
    if what == "stop":
        tap(desk, "stop", job, j.n, reason="CLIENT_IN_TROUBLE")
    elif what == "cancel":
        desk.cancel(job)
    else:
        correct(desk, job, j.n, "right@example.com", "ADDRESS_CORRECTED")
    desk = lose_the_disk(w, desk, saved)
    w.connected["shop-1"] = True
    run(w, desk, times=5)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == ("ACCESS", restored.ACTS[what]) and w.invoices == {}
    if what == "stop":
        tap(desk, "stop", job, j.n, reason="CLIENT_IN_TROUBLE")
        run(w, desk, times=2)
        assert j.state in ("CLOSING", "CLOSED_UNPAID")
        return
    if what == "address":
        correct(desk, job, j.n, "right@example.com", "ADDRESS_CORRECTED")
        assert not desk.book.lost.acts
        run(w, desk, times=2)
        assert j.state == "INVOICE" and j.hold is None
        return
    tap(desk, "continue", job, j.n)
    run(w, desk, times=2)
    assert j.state == "INVOICE" and j.hold is None


def test_a_mail_whose_answer_is_not_known_is_andres(w):
    desk, job = at(w, "DELIVERY")
    saved = night(w)
    w.faults["mail.send"] = ["lost"]
    desk.tick()
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=5)
    assert desk.book.jobs[job].hold_detail == restored.MAIL and len(mails(w, "report_is_ready")) == 1


def test_a_reminder_that_went_out_does_not_go_out_again(w):
    desk, job = at(w, "ACCESS")
    w.connected["shop-1"] = False
    saved = night(w)
    for _ in range(5):
        w.clock.advance(days=1)
        desk.tick()
    n = len(mails(w, "reminder_access"))
    assert n == 2
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=5)
    assert len(mails(w, "reminder_access")) == n and desk.book.jobs[job].hold is None
    w.clock.advance(days=3)
    desk.tick()
    assert len(mails(w, "reminder_access")) == n  # the days between the backup and the restore stood still
    w.clock.advance(days=4)
    desk.tick()
    assert len(mails(w, "reminder_access")) == n + 1  # the next one has its own day


# ---- orders taken since
def lost_order(w, state):
    desk = w.desk()
    desk.tick()
    saved = night(w)
    job = desk.take(order())
    w.walk(desk, job, to=state)
    return lose_the_disk(w, desk, saved), job


@pytest.mark.parametrize("state", ["CONTRACT", "INVOICE", "PAYMENT", "AUDIT", "RELEASE", "DELIVERED"])
def test_a_lost_order_that_is_entered_again_goes_on_under_the_same_numbers(w, state):
    desk, job = lost_order(w, state)
    assert job not in desk.book.jobs and desk.book.lost.orders[job] == ["order-0001", "shop-1", state]
    before = done(w)
    with pytest.raises(Refused, match="CLIENT_HAS_A_LOST_ORDER"):
        desk.take(order("order-0002"))
    assert desk.take(order()) == job and desk.book.lost.orders == {}
    run(w, desk, times=40)
    after = done(w)
    assert after["invoices"] <= 1 and after["runs"] <= max(1, before["runs"])
    assert all(after.get(k, 0) <= max(1, before.get(k, 0)) for k in LINKS)
    assert by_hand(w, desk, job).state == "DELIVERED" and len(w.invoices) == 1 and w.wrong == []


def test_a_lost_order_is_settled_only_when_finance_is(w):
    desk, job = lost_order(w, "PAYMENT")
    d, number = Desk(desk), sow_number(job)
    (row,) = d.json("GET", "/orders")[1]["orders"]
    assert (
        row["order"] == number and row["order_id"] == "order-0001" and "waits for the client's payment" in row["stands"]
    )
    ask = {"act": "settled", "request_id": "request-1"}
    status, said = d.json("POST", f"/orders/{number}/acts", ask)
    assert status == 409 and "not void" in said["said"]
    (invoice,) = w.invoices.values()
    w.faults["finance.find"] = ["silent"]
    assert d.json("POST", f"/orders/{number}/acts", ask)[0] == 503
    invoice["status"] = "void"
    assert d.json("POST", f"/orders/{number}/acts", ask)[0] == 200
    assert d.json("GET", "/orders")[1]["orders"] == [] and desk.take(order("order-0002")) in desk.book.jobs
    desk.close()
    assert w.desk().book.lost.orders == {}


def test_the_tool_shows_a_lost_order_and_settles_it(w, monkeypatch, capsys):
    desk, job = lost_order(w, "CONTRACT")
    d = Desk(desk)

    def call(method, path, body):
        status, _, raw = d.ask(method, path, body)
        return status, raw

    assert tool.main(["list"], call) == 0
    out = capsys.readouterr().out
    assert sow_number(job) in out and "order-0001" in out and "settled" in out
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert tool.main(["settled", sow_number(job)], call) == 0 and desk.book.lost.orders == {}


# ---- the ledger came back from the same night
@pytest.mark.parametrize("state", ["PAYMENT", "AUDIT"])
def test_when_the_ledger_is_as_old_every_open_order_is_in_doubt(w, state):
    desk, job = at(w, "INVOICE" if state == "PAYMENT" else "PAYMENT")
    saved, events = night(w), copy.deepcopy(w.events)
    w.walk(desk, job, to="RELEASE")
    before = done(w)
    w.events.clear()
    w.events.update(events)
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=30)
    assert done(w) == before and desk.book.jobs[job].hold_detail == restored.MAYBE_RUN
    by_hand(w, desk, job)
    assert w.wrong == [] and len(w.invoices) == 1


def test_when_the_ledger_is_as_old_a_mail_that_is_due_is_andres(w):
    desk, job = at(w, "PAYMENT")
    saved, events = night(w), copy.deepcopy(w.events)
    desk.tick()
    assert len(mails(w, "payment_page")) == 1
    w.events.clear()
    w.events.update(events)
    desk = lose_the_disk(w, desk, saved)
    run(w, desk, times=30)
    assert len(mails(w, "payment_page")) == 1 and desk.book.jobs[job].hold_detail == restored.MAYBE_MAIL


def test_a_payment_of_before_the_restore_that_settles_later_brings_no_second_audit(w):
    """The capacity engineer's whole loss in rooms: Finance hears of the payment again only after the desk's
    first look."""
    desk, job = at(w, "PAYMENT")
    desk.tick()
    saved, events, invoices = night(w), copy.deepcopy(w.events), copy.deepcopy(w.invoices)
    w.walk(desk, job, to="RELEASE")
    before = w.count["detection.sync"]
    paid = copy.deepcopy(w.invoices)
    w.events.clear()
    w.events.update(events)
    w.invoices.clear()
    w.invoices.update(invoices)
    desk = lose_the_disk(w, desk, saved)
    w.sent.clear()  # so that the mail in doubt is not what holds it
    desk.book.lost.doubt.clear()
    run(w, desk, times=3)
    assert desk.book.jobs[job].state == "PAYMENT" and desk.book.lost.maybe_run == {job}
    w.invoices.update(paid)  # the bank debit settles
    run(w, desk, times=30)
    j = desk.book.jobs[job]
    assert w.count["detection.sync"] == before and (j.state, j.hold_detail) == ("AUDIT", restored.MAYBE_RUN)
    tap(desk, "continue", job, j.n)
    run(w, desk, times=3)
    assert w.count["detection.sync"] == before + 1 and desk.book.lost.maybe_run == set()


def test_when_the_ledger_is_of_the_same_night_he_is_told_that_orders_may_be_missing(tmp_path):
    a = MailWorld(tmp_path / "d", ANDRE_AT)
    desk, job = at(a, "PAYMENT")
    saved, events = night(a), copy.deepcopy(a.events)
    desk.take(order("order-0002", client="shop-2"))
    a.events.clear()
    a.events.update(events)
    desk = lose_the_disk(a, desk, saved)
    run(a, desk, times=3)
    assert desk.book.lost.orders == {}  # nobody here knows of it
    text = " ".join(m["text"] for m in told(a))
    assert "[RESTORED, SAME_NIGHT]" in text and "Compare Stripe and your mails" in text


def test_an_order_with_nothing_due_is_not_in_doubt_for_ever(w):
    desk, job = at(w, "ACCESS")
    w.connected["shop-1"] = False
    desk = lose_the_disk(w, desk, night(w))
    assert desk.book.lost.doubt == {job}
    run(w, desk)
    assert desk.book.lost.doubt == set()
    w.connected["shop-1"] = True
    w.walk(desk, job, to="DELIVERED")
    assert w.states_of(desk, job)[-1] == "DELIVERED"


def test_a_text_that_cannot_be_read_puts_every_open_order_in_doubt(w):
    desk, job = at(w, "PAYMENT")
    saved = night(w)
    w.walk(desk, job, to="AUDIT")
    for e in w.events.values():
        if e["summary"].startswith("moved"):
            e["summary"] = e["summary"].split(" aj-")[0]
    desk = lose_the_disk(w, desk, saved)
    assert desk.book.lost.doubt == {job}


# ---- what Andre reads, and what the ledger's text holds
def test_andre_reads_of_the_restore_and_of_each_lost_order_once(tmp_path):
    a = MailWorld(tmp_path / "d", ANDRE_AT)
    desk, job = at(a, "PAYMENT")
    desk.tick()
    saved = night(a)
    other = desk.take(order("order-0002", client="shop-2"))
    old = len(told(a))
    go(a, desk, 3)  # a mail to him goes out, under the number that the restored desk uses next
    assert len(told(a)) > old
    a.walk(desk, job, to="RELEASE")
    before = len(told(a))
    desk = lose_the_disk(a, desk, saved)
    go(a, desk, 72, 60)
    new = " ".join(m["subject"] + m["text"] for m in told(a)[before:])
    assert new.count("[RESTORED]") == 1 and new.count("[ORDER_LOST") == 1 and sow_number(other) in new
    assert "this point: waits for the client to accept" in new and "shop-2" not in new and "order-0002" not in new


def test_the_ledgers_text_names_orders_calls_and_acts_and_nothing_private(w):
    desk, job = at(w, "RELEASE")
    correct(desk, job, desk.book.jobs[job].n, "right@example.com", "ADDRESS_CORRECTED")
    w.walk(desk, job, to="DELIVERED")
    texts = [e["summary"] for e in w.events.values()]
    assert any(t.endswith(f"{job} order-0001 shop-1") for t in texts) and any("mail-report1" in t for t in texts)
    assert max(map(len, texts)) <= 280 and "right@example.com" not in repr(texts)
    assert [p for p in [ANDRE, *private_texts(w)] if p in repr(texts)] == []


def test_a_restore_that_is_named_wrongly_does_not_help_a_foreign_disk(w, tmp_path):
    desk, _ = at(w, "ACCESS")
    desk.close()
    other = World(tmp_path / "e")
    other.events, other.restored_from = w.events, SET
    foreign, _ = at_own(tmp_path)
    foreign.close()
    shutil.rmtree(w.folder)
    shutil.copytree(tmp_path / "f", w.folder)
    w.restored_from = SET
    with pytest.raises(BrokenLog):
        w.desk()


def at_own(tmp_path):
    return at(World(tmp_path / "f"), "ACCESS")


def test_a_reminder_to_pay_brings_no_new_link():
    from types import SimpleNamespace

    seen = restored.Lost()
    seen.calls["aj-1"] = {f"PAYMENT mail-pay{d}": "yes" for d in (0, 3)} | {"PAYMENT mail-pay7": ""}
    j = SimpleNamespace(id="aj-1", key=lambda name: f"PAYMENT:2:{name}")
    said = [restored.stands_in_the_way(seen, j, f"mail-pay{d}-to1") for d in (0, 1, 3, 7)]
    assert said == [restored.MAIL, None, restored.SEEN, restored.MAIL]


def test_every_word_has_plain_words_and_every_state_has_one():
    import plain_words

    assert all(plain_words.plain(c) is not plain_words.UNKNOWN for c in (*restored.WORDS, "RESTORED", "ORDER_LOST"))
    assert set(plain_words.STATES) >= set(st.STATES) | set(st.ENDS)
