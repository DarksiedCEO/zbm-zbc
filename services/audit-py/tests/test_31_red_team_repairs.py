"""What the red team found on the whole chain (Blackout, Revenant, Splitsecond, Labyrinth, Gremlin), as tests."""

import json
import threading
from datetime import timedelta
from pathlib import Path

import at_the_button
import httpx
import pay_link
import pytest
import serve
from errors import Unavailable
from kept_files import CannotSay, KeptFiles, Refusal
from local_parts import LocalFiles
from net import Net
from ports import NotYet, Silent
from standins import World, order, pay_tokens, tap
from test_03_walks import at
from worker import sow_number


@pytest.fixture
def w(tmp_path):
    out = World(tmp_path / "d")
    out.andre = "andre@example.com"
    return out


def ticks(w, desk, n, **step):
    for _ in range(n):
        desk.tick()
        w.clock.advance(**step)


def once(obj, name, then):
    """The next call of this name does its work, and then this happens before its answer is there."""
    real = getattr(obj, name)

    def call(*a, **k):
        setattr(obj, name, real)
        out = real(*a, **k)
        then()
        return out

    setattr(obj, name, call)


def to_andre(w):
    return [k for k in w.sent if k.startswith("andre:")]


# ---- ready right before every try of a draft (REV-2)
def test_a_draft_that_was_not_taken_is_tried_again_only_on_a_yes_of_now(w):
    desk, job = at(w, "INVOICE")
    w.always["finance.draft"] = "silent"
    desk.tick()
    j, measured = desk.book.jobs[job], w.count["detection.measure"]
    w.wrong_setup, w.wrong_portal = ["LEDGER_REFUSED"], ["PORTAL_PAGES_OFF"]
    ticks(w, desk, 72, hours=1)
    w.always.clear()
    ticks(w, desk, 5, hours=1)
    assert w.invoices == {} and j.hold_detail == "LEDGER_REFUSED" and "PORTAL_PAGES_OFF" in j.alerts
    w.wrong_setup, w.wrong_portal = [], []
    w.size = {"readable": "no", "reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 99999}
    ticks(w, desk, 3, hours=1)
    assert w.invoices == {} and w.count["detection.measure"] == measured + 1 and j.state != "PAYMENT"


def test_an_invoice_that_exists_is_found_and_needs_no_new_yes(w):
    desk, job = at(w, "INVOICE")
    w.faults["finance.draft"] = ["lost"]
    desk.tick()
    assert len(w.invoices) == 1
    w.wrong_setup, asked = ["LEDGER_REFUSED"], w.count["orchestrator.dry_run"]
    ticks(w, desk, 3, minutes=10)
    j = desk.book.jobs[job]
    assert j.invoice == "inv-1" and w.count["finance.draft"] == 1 and w.count["orchestrator.dry_run"] == asked


# ---- the ledger is silent, and Andre hears it (BLK-5)
@pytest.mark.parametrize("how, code", [("ledger", "LEDGER_SILENT"), ("clock", "CLOCK_UNSURE")])
def test_andre_hears_that_nothing_can_be_written_down_and_when_it_is_over(w, monkeypatch, how, code):
    desk, job = at(w, "AUDIT")
    ticks(w, desk, 3, minutes=1)
    before, said = len(to_andre(w)), []
    real = desk.near.mail.compose
    monkeypatch.setattr(desk.near.mail, "compose", lambda kind, d: said.append(d) or real(kind, d))
    if how == "ledger":
        w.always["ledger.record"] = w.always["ledger.time"] = "silent"
    else:
        w.ledger_off = timedelta(minutes=6)
        w.clock.advance(hours=1, minutes=1)
    ticks(w, desk, 72 * 6, minutes=10)
    assert len(to_andre(w)) == before + 1 and said[-1] == {"items": [[None, code, None]]}
    w.always.clear()
    w.ledger_off = timedelta(0)
    ticks(w, desk, 20, minutes=10)
    assert desk.book.jobs[job].state != "AUDIT"
    if how == "ledger":
        over = [r["data"] for r in desk.log.records if r["kind"] == "desk_alert" and r["data"]["code"] == "LEDGER_IS_BACK"]
        assert len(over) == 1 and over[0]["hours"] > 60
        assert any([None, "LEDGER_IS_BACK", None] in [i[:3] for i in d["items"]] for d in said if "items" in d)


def test_a_short_silence_of_the_ledger_is_no_mail_and_a_restart_repeats_the_same_key(w):
    desk, job = at(w, "AUDIT")
    ticks(w, desk, 3, minutes=1)
    before = to_andre(w)
    w.always["ledger.record"] = w.always["ledger.time"] = "silent"
    ticks(w, desk, 50, minutes=1)
    assert to_andre(w) == before
    ticks(w, desk, 90, minutes=1)
    first = set(to_andre(w)) - set(before)
    desk.close()
    w.always["ledger.entries"] = "silent"
    desk = w.desk()
    ticks(w, desk, 80, minutes=1)
    assert len(first) == 1 and set(to_andre(w)) - set(before) == first


# ---- the emergency switch (LAB-1, SPL-3)
@pytest.fixture
def switch(w):
    real = serve.stopped_by_file(str(w.folder))

    class Real:
        def __contains__(self, job):
            return real(job)

        holds, trouble = real.holds, real.trouble

    w.killed_jobs, w.switch = Real(), real
    return real


SPELLED = [
    lambda n: n + "\n",
    lambda n: n.lower(),
    lambda n: "\ufeff" + n + "\r\n",
    lambda n: f" {n}, ",
    lambda n: n.replace("-", ""),
    lambda n: n.replace("-", "\u2013") + ";",
]


@pytest.mark.parametrize("spell", SPELLED)
def test_the_switch_reads_an_order_number_however_it_is_written(w, switch, spell):
    desk, job = at(w, "PAYMENT")
    other = desk.take(order("order-0002", client="shop-2"))
    switch.orders = lambda: list(desk.book.jobs)
    Path(w.folder, serve.STOP_FILE).write_bytes(spell(sow_number(job)).encode())
    assert switch(job) and not switch(other) and switch.trouble() is None
    desk._killed = switch
    assert desk.view(job)["stop_switch"] == "THIS_ORDER" and desk.view(other)["stop_switch"] is None


@pytest.mark.parametrize(
    "raw", [b"AJ-0123456789AB\n", b"%s asked by phone", b"%s\nAJ-0123456789AB", b"\xff\xfeA\x00J\x00", b"all", b"*" * 70000]
)
def test_a_word_that_is_no_order_of_ours_stops_everything_and_is_told(w, switch, raw):
    desk, job = at(w, "PAYMENT")
    desk.tick()  # the payment mail is out
    switch.orders = lambda: list(desk.book.jobs)
    desk._killed = desk.worker.killed = switch
    Path(w.folder, serve.STOP_FILE).write_bytes(raw.replace(b"%s", sow_number(job).encode()))
    ticks(w, desk, 3, minutes=11)
    assert switch(job) and w.press(desk, job) == ("not_now", None) and "finance.page" not in w.count
    assert desk.view(job)["stop_switch"] == "STOP_FILE_NOT_UNDERSTOOD"
    assert desk.health()["why"] == "STOP_FILE_NOT_UNDERSTOOD" and not desk.health()["ok"]
    assert [r for r in desk.log.records if r["kind"] == "desk_alert" and r["data"]["code"] == "STOP_FILE_NOT_UNDERSTOOD"]
    assert desk._stands(None, "STOP_FILE_NOT_UNDERSTOOD") == (None,)
    Path(w.folder, serve.STOP_FILE).unlink()
    ticks(w, desk, 1, minutes=61)
    desk.tick()
    assert desk.health()["ok"] and w.press(desk, job)[0] == "page"


def test_an_empty_file_stops_everything_and_is_understood(w, switch):
    desk, job = at(w, "PAYMENT")
    Path(w.folder, serve.STOP_FILE).write_text(" \n")
    assert switch.holds(job) == "EVERY_ORDER" and switch.trouble() is None


EFFECTS = {
    "AUDIT": ("detection.sync", "orchestrator.scan"),
    "PAYMENT": ("mail.send",),
    "INVOICE": ("finance.draft", "detection.measure"),
    "ACCESS": ("detection.measure",),
}


@pytest.mark.parametrize("state", EFFECTS)
def test_a_switch_that_is_set_during_a_look_stops_its_effect(w, state):
    """Set while Compliance is answering: nothing goes out in that look any more."""
    w.andre = None  # his own mails are no effect of the order
    desk, job = at(w, state)
    w.connected["shop-1"], seen = True, []

    def on():
        w.killed_jobs.add(job)
        seen.append(dict(w.count))

    once(desk.near.compliance, "read", on)
    desk.nudge(job)
    desk.tick()
    j = desk.book.jobs[job]
    assert seen and [w.count.get(n, 0) - seen[0].get(n, 0) for n in EFFECTS[state]] == [0] * len(EFFECTS[state])
    assert (j.state, j.hold) == (state, "KILL_SWITCH")
    w.killed_jobs.clear()
    w.walk(desk, job, to="DELIVERED")
    assert w.wrong == [] and j.state == "DELIVERED" and len(w.invoices) == 1


def test_a_store_is_not_measured_at_a_press_when_the_switch_was_set_meanwhile(w):
    desk, job = at(w, "PAYMENT")
    desk.tick()
    w.clock.advance(hours=1)
    before = w.count["detection.measure"]
    once(desk.near.audits["store_audit"], "ready", lambda: w.killed_jobs.add(job))
    assert w.press(desk, job) == ("not_now", None)
    assert w.count["detection.measure"] == before and "finance.page" not in w.count


# ---- day 14 is judged again right before the page (SPL-4)
@pytest.mark.parametrize("slow", ["measure", "page"])
def test_no_page_after_the_fourteenth_day_however_long_the_answers_take(w, slow):
    desk, job = at(w, "PAYMENT")
    desk.tick()
    j = desk.book.jobs[job]
    w.clock.advance(seconds=(pay_link.DEADLINE - desk.worker._age(j)).total_seconds() - 5)
    desk.journal.hear()
    where = desk.near.audits["store_audit"] if slow == "measure" else desk.near.finance
    once(where, slow, lambda: w.clock.advance(seconds=20))
    assert desk.pay.start(pay_tokens(w)[-1]) == ("not_now", None)
    assert ("finance.page" in w.count) == (slow == "page")
    desk.tick()
    assert j.state == "CLOSING" and all(i["page"] != "open" for i in w.invoices.values())


# ---- the tidying and an order that is being taken (SPL-2)
def real_files(w, desk, folder):
    kept = KeptFiles(str(folder))
    object.__setattr__(desk.near, "files", LocalFiles(kept, CannotSay, Refusal))
    return kept


def test_the_tidying_never_deletes_the_file_of_an_order_that_is_being_taken(w, tmp_path):
    """Its folder is known from an earlier try and is over an hour old; the order comes again in the very moment."""
    w.always |= {"ledger.entries": "silent", "ledger.record": "silent"}
    desk = w.desk()
    kept = real_files(w, desk, tmp_path / "files")
    with pytest.raises(Unavailable):
        desk.take(order())
    w.always.clear()
    desk.tick()
    w.clock.advance(minutes=61)
    desk.journal.commit("beat", {})
    listed, taken, got = threading.Event(), threading.Event(), []
    jobs = desk.near.files.jobs

    def slow():
        out = jobs()
        listed.set()  # the tidying has seen the folder, and no job knows it
        taken.wait(0.3)
        return out

    desk.near.files.jobs = slow
    t = threading.Thread(target=desk.worker._tidy)
    t.start()
    listed.wait(5)
    got.append(desk.take(order()))
    taken.set()
    t.join(10)
    assert kept.left(got[0]) and desk.book.jobs[got[0]].state == "TAKEN"
    w.walk(desk, got[0], to="CONTRACT")
    assert desk.book.jobs[got[0]].state == "CONTRACT"
    kept.close()


def test_what_is_known_when_the_lock_is_held_is_not_deleted(w):
    """Between "no job knows this folder" and the deletion the order was taken."""
    desk = w.desk()
    job = desk.take(order())
    desk.worker._strange[job] = 0.0  # as the tidying saw it a moment before
    desk.worker._delete_strange(job)
    assert any(k[0] == job for k in w.kept)


def test_a_folder_that_nobody_knows_still_goes_after_an_hour(w):
    desk, job = at(w, "ACCESS")
    w.kept[("aj-" + "9" * 32, "order", "0" * 64)] = b"x"
    ticks(w, desk, 14, minutes=10)
    assert {k[0] for k in w.kept} == {job}


def test_a_job_without_its_order_file_is_a_hold_that_is_told(w):
    desk = w.desk()
    job = desk.take(order())
    w.kept.clear()
    ticks(w, desk, 3, minutes=11)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == ("TAKEN", "ORDER_FILE_GONE", "FILE_GONE") and "ORDER_FILE_GONE" in j.alerts
    tap(desk, "stop", job, j.n)
    desk.tick()
    assert j.state != "TAKEN"


# ---- numbers that are none, and an error that repeats (GRE-3)
@pytest.mark.parametrize("raw", [b'{"a": NaN}', b'{"a": [Infinity]}', b'{"a": -Infinity}', b'{"a": 1e999}', b'{"a": -1.5E+400}'])
def test_an_answer_with_a_number_that_is_none_cannot_be_read(raw):
    a = Net("http://x.example", {}, httpx.MockTransport(lambda r: httpx.Response(200, content=raw))).ask("GET", "/", limit=5)
    with pytest.raises(Silent, match="UNREADABLE"):
        a.object()


def test_ordinary_numbers_are_read_as_before():
    raw = b'{"a": 1.50, "b": 12345678901234567890, "c": 1e3, "d": "NaN"}'
    a = Net("http://x.example", {}, httpx.MockTransport(lambda r: httpx.Response(200, content=raw))).ask("GET", "/", limit=5)
    assert a.object() == json.loads(raw)


def test_a_scan_with_such_a_number_is_no_result(w):
    desk, job = at(w, "AUDIT")
    plug = desk.near.audits["store_audit"]
    real = plug.orchestrator.scan
    plug.orchestrator.scan = lambda c: real(c).replace(b'"12.00"', b"1e999")
    desk.tick()
    assert desk.book.jobs[job].result_sha is None


@pytest.mark.parametrize("error", [ValueError, ZeroDivisionError, KeyError])
def test_an_error_that_repeats_in_one_order_is_a_hold_that_is_told_and_ends_by_itself(w, error):
    desk, job = at(w, "CLEARANCE")
    two = desk.take(order("order-0002", client="shop-2"))
    real, broken = desk.near.compliance.read, [True]

    def read(client):
        if broken[0] and client == "shop-1":
            raise error("private words")
        return real(client)

    desk.near.compliance.read = read
    j = desk.book.jobs[job]
    ticks(w, desk, 2, minutes=61)
    assert j.hold != "LOOK_FAILS"
    ticks(w, desk, 20 * 24, hours=1)
    assert (j.hold, j.hold_detail) == ("LOOK_FAILS", error.__name__.upper()) and "LOOK_FAILS" in j.alerts
    assert "LOOK_FAILS" in desk.view(job)["waits_for"] and "private words" not in json.dumps(desk.log.records)
    assert sum(r["kind"] == "held" and r["data"]["code"] == "LOOK_FAILS" for r in desk.log.records) == 1
    assert desk.book.jobs[two].state != "TAKEN"  # the others go on
    broken[0] = False
    w.walk(desk, job, to="DELIVERED")
    assert j.state == "DELIVERED"


def test_one_error_alone_is_no_hold(w):
    desk, job = at(w, "CLEARANCE")
    real, n = desk.near.compliance.read, []

    def read(client):
        n.append(1)
        if len(n) in (1, 2, 4, 5):
            raise ValueError
        return real(client)

    desk.near.compliance.read = read
    ticks(w, desk, 6, minutes=61)
    assert "LOOK_FAILS" not in desk.book.jobs[job].alerts


# ---- busy at the button (BLK-4)
def test_a_client_who_presses_while_we_are_busy_does_not_lose_his_days(w):
    desk, job = at(w, "PAYMENT")
    desk.tick()
    w.clock.advance(hours=1)
    plug = desk.near.audits["store_audit"]
    real = plug.measure

    def busy(client, limit=None):
        raise NotYet("STORE_SYNC_CAPACITY", timedelta(minutes=10), alert=False)

    plug.measure = busy
    assert w.press(desk, job) == ("not_now", None)
    ticks(w, desk, 20 * 24, hours=1)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == ("PAYMENT", "STORE_SYNC_CAPACITY") and j.alerts.get("STORE_SYNC_CAPACITY")
    plug.measure = real
    ticks(w, desk, 3, hours=1)
    assert j.hold is None and w.press(desk, job)[0] == "page"
    assert at_the_button.busy_too_long([], w.clock.now()) is False


def test_the_mail_without_a_record_waits_an_hour_from_the_first_failure():
    from without_ledger import WithoutLedger

    class M:
        sent = []

        def compose(self, kind, data):
            return {"subject": "s", "text": "t"}

        def send(self, key, body):
            self.sent.append(key)

    alone = WithoutLedger(M(), "andre@example.com")
    for at_ in (100.0, 1000.0, 3699.0):
        alone.tick("LEDGER_SILENT", at_, "main:7")
    assert M.sent == []
    for at_ in (3700.0, 3760.0, 90000.0):
        alone.tick("LEDGER_SILENT", at_, "main:7")
    assert M.sent == ["andre:main:7:ledger-silent"]
    assert alone.tick(None, 97300.0, "main:7") == {"code": "LEDGER_IS_BACK", "hours": 27.0}
