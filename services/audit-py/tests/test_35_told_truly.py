"""What the red team of Dec 25 2026 broke in the desk's words and memory, each as a test: a sentence about money comes
from Finance at the moment it is said, a cause that comes back is a new cause, and a stop is one stop."""

import ast
import builtins
import hashlib
import importlib.util
import io
import json
import re
from contextlib import redirect_stdout
from datetime import timedelta
from pathlib import Path

import causes
import intake
import mail_texts
import money_line
import order_number
import plain_words
import pytest
import states as st
from book import Book
from net_detection import meaning
from ports import No, NotYet, Page, Silent
from standins import MARKED, order, tap
from test_03_walks import at
from test_18_mail import ANDRE_AT, MailWorld, go, told
from test_18_mail import causes as every_cause
from test_20_andre_desk import Desk, tool
from worker import ASK_CLIENT, CLIENTS_PART, sow_number

DAY = 24 * 60


@pytest.fixture
def a(tmp_path):
    return MailWorld(tmp_path / "d", ANDRE_AT)


def about(a, code):
    return [m for m in told(a) if f"[{code}" in m["text"]]


def client(a):
    return [m["subject"] for m in a.post.to(MARKED)]


def stopped(a, state="RELEASE"):
    desk, job = at(a, state)
    go(a, desk, 3)
    tap(desk, "stop", job, desk.book.jobs[job].n, reason="CLIENT_WITHDREW")
    return desk, job


def types(desk, monkeypatch, *argv, says=("yes",), call=None):
    """What he types at his tool, and what he reads."""
    d, answers, out = Desk(desk), list(says), io.StringIO()

    def ask(method, path, body):
        status, _, raw = d.ask(method, path, body)
        return status, raw

    monkeypatch.setattr(builtins, "input", lambda text="": answers.pop(0))
    monkeypatch.setattr(tool, "PAUSE_S", 0)
    with redirect_stdout(out):
        code = tool.main(list(argv), call or ask)
    return code, out.getvalue()


# ---- 2: one sentence about money, from Finance, now
CLAIMS = re.compile(
    r"\bcharged\b|\brefund|\bpaid\b|\bpay twice\b|money (is|stays|back|went|has|was|arrive)|money here|nothing is lost|"
    r"(get|gets) (a|another) mail|\bfree\b|for free|got his money",
    re.I,
)


def strings(name):
    tree = ast.parse(Path(plain_words.__file__).with_name(name).read_text())
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
    ]


def test_no_text_of_a_cause_an_act_or_a_state_speaks_of_money():
    said = [s for name in ("plain_words.py", "andre_desk.py") for s in strings(name) if " " in s]
    assert len(said) > 300 and [s for s in said if CLAIMS.search(s)] == []
    assert all(CLAIMS.search(s) for s in ("He was charged.", "Refund him.", "Nothing is lost.", "You get a mail."))


GOOD = {
    "invoice_id": "i", "status": "paid", "state": "here", "dispute": "none", "held": False, "page": "ended",
    "deliver_ok": True, "money_seen": True, "refunded": "0.00", "charged_back": "0.00",
    "second_payment_on_its_way": False,
}  # fmt: skip


@pytest.mark.parametrize(
    "more, word",
    [
        ({}, "REFUND"),
        ({"dispute": "open", "deliver_ok": False}, "DISPUTED"),
        ({"state": "disputed", "deliver_ok": False}, "DISPUTED"),
        ({"held": True, "deliver_ok": False}, "HELD"),
        ({"page": "being_paid"}, "SECOND"),
        ({"second_payment_on_its_way": True}, "SECOND"),
        ({"deliver_ok": False}, "NOT_CONFIRMED"),
        ({"state": "unclear", "deliver_ok": False}, "UNCLEAR"),
        ({"state": "gone", "refunded": "750.00"}, "ALL_BACK"),
        ({"state": "gone", "charged_back": "750.00"}, "CHARGED_BACK"),
        ({"state": "gone"}, "BANK_FAILED"),
        ({"state": "part"}, "REFUND_REST"),
        ({"state": "extra"}, "REFUND_ALL"),
        ({"state": "part", "dispute": "open"}, "DISPUTED"),
        ({"state": "extra", "held": True}, "HELD"),
        ({"state": "on_its_way"}, "ON_ITS_WAY"),
        ({"state": "none"}, "NOT_CONFIRMED"),
        ({"state": "none", "money_seen": False, "status": "void"}, "VOID"),
        ({"state": "none", "money_seen": False, "status": "draft"}, "DRAFT"),
        ({"state": "none", "money_seen": False, "status": "issued"}, "UNPAID"),
        ({"state": "none", "money_seen": False, "status": "issued", "page": "open"}, "UNPAID_PAGE_OPEN"),
    ],
)
def test_the_word_for_the_money(more, word):
    s = {**GOOD, **more}
    assert money_line.code(s, over=True, allowed=True) == word
    for over, allowed in ((True, False), (True, None), (False, True), (False, None)):  # nobody is told to refund then
        assert money_line.code(s, over=over, allowed=allowed) not in money_line.REFUNDS
    assert money_line.code(None, over=True, allowed=True) == "NOT_KNOWN"


def test_only_the_three_words_for_a_refund_say_refund_him():
    for word, said in money_line.SAYS.items():
        advice = re.search(r"(?<!not )\b[Rr]efund (him|that part)", said) is not None
        assert advice == (word in money_line.REFUNDS), word
        assert said.endswith(".") and not re.search(r"[A-Z]{2,}", said)


def test_a_mail_that_did_not_go_out_is_judged_again_and_the_refund_is_not_ordered_beside_a_dispute(a):
    desk, job = at(a, "RELEASE")
    go(a, desk, 3)
    a.post.always = "silent"
    tap(desk, "stop", job, desk.book.jobs[job].n, reason="CLIENT_WITHDREW")
    go(a, desk, 0.5, 5)
    first = desk.book.andre_mail
    assert first.items[0][1:4] == ["REFUND_IS_DUE", None, "REFUND"]
    a.invoice(desk, job)["dispute"] = "open"
    go(a, desk, 5)
    before = len(told(a))
    a.post.always = ""
    go(a, desk, 3)
    new = told(a)[before:]
    text = " ".join(m["text"] for m in new)
    assert new and "Refund him in Stripe" not in text and money_line.SAYS["DISPUTED"] in text
    assert all(first.n != int(m["key"].rsplit(":", 1)[1]) for m in new)  # other words never go out under the old key
    assert "FACTS_CHANGED" in [r["data"]["code"] for r in desk.log.records if r["kind"] == "andre_told"]
    a.invoice(desk, job)["dispute"] = "won"
    go(a, desk, 30)
    assert "Refund him in Stripe" in told(a)[-1]["text"]


def test_a_mail_whose_facts_are_the_same_keeps_its_key(a):
    desk, job = at(a, "RELEASE")
    a.post.faults = ["lost", "silent", "lost"]
    go(a, desk, 4)
    assert len(told(a)) == 1 and "FACTS_CHANGED" not in str(desk.log.records)


@pytest.mark.parametrize("code", ["NOT_CONNECTED", "STORE_SHOP_MISMATCH"])
def test_nobody_reads_of_a_client_who_paid_that_he_was_not_charged(a, monkeypatch, code):
    desk, job = at(a, "AUDIT")

    def refused(client):
        raise meaning(code)

    desk.near.audits["store_audit"].detection.sync = refused
    go(a, desk, 5)
    _, shown = types(desk, monkeypatch, "show", sow_number(job))
    for text in (told(a)[0]["text"], shown):
        assert money_line.SAYS["PAID"] in text and "charged" not in text


def test_finance_is_silent_when_the_mail_goes_and_it_says_so(a):
    desk, job = stopped(a)
    desk.tick()
    real = desk.near.finance.status

    def silent(invoice):
        raise Silent()

    desk.near.finance.status = silent
    a.clock.advance(minutes=1)
    assert desk.money(desk.book.jobs[job]) == "NOT_KNOWN"
    (row,) = Desk(desk).json("GET", "/orders")[1]["orders"]
    assert row["money"] == money_line.SAYS["NOT_KNOWN"] and "close" in row["acts"] and "sum" in row["acts"]["close"]
    desk.near.finance.status = real


def test_one_silence_of_finance_does_not_make_the_whole_list_wait(a):
    desk = a.desk()
    jobs = [desk.take(order(f"order-000{i}", client=f"shop-{i}")) for i in range(4)]
    for job in jobs:
        a.walk(desk, job, to="PAYMENT")
    asked = []

    def silent(invoice):
        asked.append(invoice)
        raise Silent()

    desk.near.finance.status = silent
    rows = Desk(desk).json("GET", "/orders")[1]["orders"]
    assert len(asked) == 1 and {r["money_code"] for r in rows} == {"NOT_KNOWN"}


# ---- 4: money that moves
def test_every_move_that_money_makes_is_told_and_the_list_is_the_tables(a):
    moves = {(s, e) for s, row in st.TABLE.items() for e in st.MONEY_EVENTS if isinstance(row[e], st.Move)}
    assert ("AUDIT", st.EV_CHARGED_BACK) in moves and ("REFUND_DUE", st.EV_ALL_BACK) in moves
    assert {st.EV_CHARGED_BACK, st.EV_ALL_BACK, st.EV_PART_BACK, st.EV_DISPUTE, st.EV_MONEY_HELD} == set(
        st.MONEY_EVENTS
    )


@pytest.mark.parametrize("how, code", [("charged_back", "CHARGED_BACK"), ("refunded", "ALL_MONEY_BACK")])
@pytest.mark.parametrize("state", ["AUDIT", "RELEASE"])
def test_money_that_goes_back_whole_is_told_once(a, state, how, code):
    desk, job = at(a, state)
    go(a, desk, 2)
    a.take_back(a.invoice(desk, job), how)
    go(a, desk, 10 * 24, 60)
    (mail,) = about(a, code)
    assert desk.book.jobs[job].state in ("CHARGED_BACK", "REFUNDED") and "nothing to refund" in mail["text"]


def test_a_dispute_that_is_lost_is_told_and_one_that_is_won_after_a_stop_too(a):
    desk, job = at(a, "AUDIT")
    a.invoice(desk, job)["dispute"] = "open"
    go(a, desk, 48, 60)
    assert len(about(a, "DISPUTE_OPEN")) == 1
    tap(desk, "stop", job, desk.book.jobs[job].n, reason="CLIENT_WITHDREW")
    go(a, desk, 48, 60)
    assert len(about(a, "NO_REFUND_NOW")) == 1 and not about(a, "REFUND_IS_DUE")
    a.invoice(desk, job)["dispute"] = "won"
    go(a, desk, 48, 60)
    assert len(about(a, "REFUND_IS_DUE")) == 1
    inv = a.invoice(desk, job)
    inv["dispute"] = "lost"
    a.take_back(inv, "charged_back")
    go(a, desk, 48, 60)
    assert len(about(a, "CHARGED_BACK")) == 1


# ---- 9: one stop, and the act that closes
def test_the_same_stop_twice_is_one_stop_and_the_refund_is_told(a, monkeypatch):
    desk, job = at(a, "RELEASE")
    n = sow_number(job)
    go(a, desk, 1)
    a.always["ledger.record"] = "silent"
    _, first = types(desk, monkeypatch, "stop", n, "client", "asks")
    assert "never done twice" in first
    a.always.clear()
    go(a, desk, 1)
    code, second = types(desk, monkeypatch, "stop", n, "client", "asks")
    assert code == 0 and "This was done before" in second
    acts = [r for r in desk.log.records if r["kind"] == "act"]
    assert len(acts) == 1 and desk.book.jobs[job].state == "REFUND_DUE"
    code, third = types(desk, monkeypatch, "stop", n, "client", "asks")
    assert code == 1 and "not possible" in third
    status, said = Desk(desk).json(
        "POST",
        f"/orders/{n}/acts",
        {"act": "stop", "move": desk.book.jobs[job].n, "number": 2, "request_id": "another-1"},
    )
    assert status == 409 and "stopped already" in said["said"]
    go(a, desk, 60 * 24, 60)
    assert len(about(a, "REFUND_IS_DUE")) == 1 and desk.book.jobs[job].state == "REFUND_DUE"


def test_closing_with_money_here_needs_a_reason_and_the_price(a, monkeypatch):
    desk, job = stopped(a)
    desk.tick()
    d, n = Desk(desk), sow_number(job)
    assert set(d.order(n)["acts"]) == {"close"}
    for more, code in (
        ({}, "REASON_NEEDED"),
        ({"reason": "CLIENT_AGREED"}, "SUM_NEEDED"),
        ({"reason": "CLIENT_AGREED", "sum": "75.00"}, "SUM_NEEDED"),
    ):
        status, said = d.act(n, "close", "request-7", **more)
        assert status == 409 and said["code"] == code and desk.book.jobs[job].state == "REFUND_DUE"
    code, text = types(desk, monkeypatch, "close", n, "client", "agreed", says=("750.00", "yes"))
    assert code == 0 and "Nothing was given back by that" in text
    desk.tick()
    assert desk.book.jobs[job].state == "CLOSED_BY_ANDRE"
    assert "750" not in json.dumps([r["data"] for r in desk.log.records if r["kind"] == "act"])
    assert [e for s, row in st.TABLE.items() for e in row if row[e] == st.Move("CLOSED_BY_ANDRE")] == ["close"] * 2


@pytest.mark.parametrize("finance", ["", "silent"])
def test_closing_without_money_needs_no_price_unless_finance_is_silent(a, finance):
    desk, job = at(a, "PAYMENT")
    desk.tick()
    a.always["finance.close"] = "silent"
    tap(desk, "stop", job, desk.book.jobs[job].n)
    a.press(desk, job)
    desk.tick()
    a.always["finance.status"] = finance
    acts = Desk(desk).order(sow_number(job))["acts"]
    assert ("sum" in acts["close"]) == bool(finance)


# ---- 33: the order of events is the order of the records
def test_a_cancel_that_was_written_down_before_the_payment_sends_the_money_back(a):
    desk, job = at(a, "PAYMENT")
    go(a, desk, 1)
    assert a.press(desk, job)[0] == "page"
    desk.cancel(job)
    a.pay(a.invoice(desk, job))  # before the worker looks again
    go(a, desk, 3)
    j = desk.book.jobs[job]
    assert j.state == "REFUND_DUE" and "detection.sync" not in a.count and not about(a, "CLIENT_CANCELS")
    assert about(a, "REFUND_IS_DUE") and client(a)[-1] == "Your audit is stopped"


def test_a_cancel_after_the_payment_is_andres_to_decide(a):
    desk, job = at(a, "AUDIT")
    desk.cancel(job)
    go(a, desk, 3)
    assert desk.book.jobs[job].state not in ("CLOSING", "REFUND_DUE") and len(about(a, "CLIENT_CANCELS")) == 1


# ---- 10: a cause that comes back
def test_the_second_report_of_the_same_day_is_told(a, monkeypatch):
    desk, job = at(a, "RELEASE")
    go(a, desk, 1)
    old = desk.book.jobs[job].report_sha
    assert Desk(desk).act(sow_number(job), "reject")[0] == 200
    go(a, desk, 24)
    assert desk.book.jobs[job].report_sha != old and len(about(a, "REPORT_NEEDS_ANDRE")) == 2


def test_a_refund_that_was_put_off_for_an_hour_is_told_again_also_after_a_restart(a):
    desk, job = stopped(a)
    go(a, desk, 2)
    a.allow["shop-1"] = False
    desk.nudge(job)
    go(a, desk, 2)
    last = told(a)[-1]["text"]
    assert "NO_REFUND_NOW" in last and money_line.SAYS["NOT_ALLOWED"] in last and "dispute" not in last
    desk.close()
    desk = a.desk()
    a.allow["shop-1"] = a.judged["shop-1"] = True
    go(a, desk, 24)
    assert len(about(a, "REFUND_IS_DUE")) == 2


def test_a_corrected_address_that_is_refused_as_well_is_told_the_same_day(a):
    desk, job = at(a, "DELIVERY")
    real = desk.near.mail.send

    def send(key, body):
        if body["to"] != ANDRE_AT:
            raise No("MESSAGE_REFUSED")
        return real(key, body)

    desk.near.mail.send = send
    go(a, desk, 2)
    assert Desk(desk).act(sow_number(job), "address", email="other@example.com")[0] == 200
    go(a, desk, 3)
    assert len(about(a, "DELIVERY_REFUSED")) == 2


@pytest.mark.parametrize("days", [1, 28])
def test_one_unbroken_silence_is_one_mail(a, days):
    desk, job = at(a, "PAYMENT")
    go(a, desk, 5)
    a.always["finance.status"] = "silent"
    before = len(told(a))
    go(a, desk, days * 24, 30)
    assert len(told(a)) - before == 1


def test_a_cause_stands_in_the_log_until_a_look_that_came_to_its_end_misses_it():
    book = Book()

    def rec(seq, kind, **data):
        book.apply({"seq": seq, "kind": kind, "at": "2027-01-04T09:00:00Z", "data": data})

    rec(1, "job_taken", job="aj-1", order_id="o", client="c", product="store_audit", order_sha256="f")
    j = book.jobs["aj-1"]
    rec(2, "alert", job="aj-1", code="X", day="2027-01-04", of="1")
    assert j.stands == {"X": "1"}
    rec(3, "cleared", job="aj-1", codes=["X"])
    assert j.stands == {}
    rec(4, "held", job="aj-1", code="H", detail="D")
    rec(5, "alert", job="aj-1", code="H", day="2027-01-04", of="")
    rec(6, "lifted", job="aj-1")
    assert j.stands == {}


# ---- 6: an order that is over
def test_an_order_that_is_over_is_said_to_be_over(a):
    desk, job = at(a, "PAYMENT")
    tap(desk, "stop", job, desk.book.jobs[job].n)
    a.walk(desk, job, to="CLOSED_UNPAID")
    d, n, size = Desk(desk), sow_number(job), len(desk.log)
    for status, said in (
        d.json("POST", "/orders", order()),
        d.json("POST", f"/orders/{n}/cancel", {}),
        d.json("POST", f"/orders/{n}/acts", {"act": "stop", "move": 9, "number": 9, "request_id": "request-1"}),
    ):
        assert said["ok"] is False and said["said"].startswith("This order is finished: closed before the audit began.")
        assert "taken." not in said["said"] and "written down" not in said["said"]
    assert len(desk.log) == size and not desk.book.jobs[job].cancelled


def test_what_the_routes_say_is_what_the_journal_holds(a):
    desk = a.desk()
    d = Desk(desk)
    _, said = d.json("POST", "/orders", order())
    n = said["order"]
    assert said["said"] == f"The order is taken. Its number is {n}."
    assert "was here already" in d.json("POST", "/orders", order())[1]["said"]
    assert d.json("POST", f"/orders/{n}/cancel", {})[1]["said"].startswith(
        "The client's wish to cancel is written down."
    )
    assert "written down before" in d.json("POST", f"/orders/{n}/cancel", {})[1]["said"]


# ---- 7: nothing is dropped
def test_every_cause_of_the_desk_reaches_him_also_one_without_words(a):
    desk = a.desk()
    for code in ("ANOTHER_NOBODY_KNOWS", "SOMETHING_NOBODY_KNOWS"):
        desk.worker._desk_alert(code)
        desk.worker._desk_alert(code)
    go(a, desk, 2)
    text = " ".join(m["text"] for m in told(a))
    assert "[ANOTHER_NOBODY_KNOWS]" in text and "[SOMETHING_NOBODY_KNOWS]" in text and desk.book.owed == {}


def test_every_cause_that_an_order_can_have_is_told_when_it_is_found(a):
    desk, job = at(a, "RELEASE")
    go(a, desk, 2)
    known = sorted(every_cause() - {"OUR_RULE_IS_OVER", "OUR_RULE_ENDS_SOON"})
    j = desk.book.jobs[job]
    for code in known:
        j.stands[code], desk.worker.waits[job] = "", [code]
        assert desk._stands(job, code), code
        text = mail_texts.for_andre([["AJ-1", *desk._facts(job, code)]])["text"]
        assert f"[{code}" in text and "The money: " in text


def test_the_disk_that_lets_nothing_go_is_one_mail_and_a_new_one_when_it_comes_back(a):
    desk, job = at(a, "RELEASE")
    real = desk.near.files.jobs

    def silent():
        raise Silent()

    for _ in range(2):
        desk.near.files.jobs = silent
        go(a, desk, 48, 60)
        desk.near.files.jobs = real
        go(a, desk, 3, 60)
    assert len(about(a, "FILES_NOT_DELETED")) == 2


# ---- 8: offers and promises are those of the state
def test_a_held_order_is_not_said_to_close_on_day_14(a):
    for held, word in ((False, plain_words.CLOSES), (True, plain_words.STAYS)):
        assert plain_words.plain("STORE_REFUSED_AT_PAYMENT", None, not held).otherwise == word
    desk, job = at(a, "ACCESS")
    j = desk.book.jobs[job]
    assert desk.worker.days_run(j)
    j.hold = "KILL_SWITCH"
    assert not desk.worker.days_run(j)


def test_after_the_delivery_a_cancel_offers_no_stop(a):
    desk, job = at(a, "DELIVERED")
    desk.cancel(job)
    go(a, desk, 3)
    (mail,) = about(a, "CLIENT_CANCELS")
    assert "stop the order" not in mail["text"] and "Answer him" in mail["text"]


def test_the_report_link_says_how_long_it_works_from_now_on(a):
    desk, job = at(a, "DELIVERY")
    a.faults["files.put"] = ["", "silent"]  # the link is live, and its mail waits
    desk.tick()
    a.invoice(desk, job)["dispute"] = "open"
    go(a, desk, 25 * 24, 60)
    a.invoice(desk, job)["dispute"] = "won"
    desk.nudge(job)
    go(a, desk, 2)
    (mail,) = a.post.to(MARKED, "report is ready")
    days = int(re.search(r"works for (\d+) days", mail["text"])[1])
    assert days <= 5 and (desk.book.jobs[job].link.expires_at - a.clock.true).days + 1 >= days
    assert "one day." in mail_texts.compose("report_is_ready", {"token": "t", "days": 1}, "", 30)["text"]


# ---- 11, 12: the client who paid
@pytest.mark.parametrize("code", sorted(CLIENTS_PART - {"PAYMENT_METHODS_REFUSED"}))
def test_who_can_end_the_wait_reads_how_and_is_reminded(a, code):
    desk, job = at(a, "AUDIT")
    plug = desk.near.audits["store_audit"].detection
    real = plug.sync

    def refused(client):
        raise meaning(code)

    plug.sync = refused
    go(a, desk, 32 * 24, 60)
    subject = mail_texts.CLIENT[ASK_CLIENT[code]][0]
    assert client(a).count(subject) == 5 and "Your audit takes longer than usual" not in client(a)
    text = a.post.to(MARKED, subject)[0]["text"]
    assert "nothing you need to do" not in text and "Your payment has arrived" in text
    assert len(about(a, code)) == 1 and len(about(a, "AUDIT_TAKES_LONG")) == 1
    plug.sync = real
    go(a, desk, 24)
    assert desk.book.jobs[job].state == "RELEASE" and client(a)[-1] == "Your audit takes longer than usual"


def test_the_lists_of_what_only_the_client_can_do_are_one():
    assert set(ASK_CLIENT) == CLIENTS_PART


def test_a_client_who_paid_while_andre_stopped_hears_of_the_stop_and_of_his_money_once(a):
    desk, job = at(a, "PAYMENT")
    go(a, desk, 1)
    assert a.press(desk, job)[0] == "page"
    tap(desk, "stop", job, desk.book.jobs[job].n)
    a.pay(a.invoice(desk, job))
    go(a, desk, 10 * 24, 60)
    assert client(a).count("Your audit is stopped") == 1


@pytest.mark.parametrize("why", ["dispute", "held", "allow"])
def test_the_client_is_promised_no_money_that_andre_may_not_send(a, why):
    desk, job = at(a, "RELEASE")
    if why == "allow":
        a.allow["shop-1"] = False
    else:
        a.invoice(desk, job)[why] = "open" if why == "dispute" else True
    tap(desk, "stop", job, desk.book.jobs[job].n)
    go(a, desk, 48, 60)
    assert "Your audit is stopped" not in client(a)


# ---- 13: the link once more
def test_andre_can_give_the_link_again_until_the_files_go(a):
    from test_18_mail import token_of

    desk, job = at(a, "DELIVERED")
    d, n = Desk(desk), sow_number(job)
    assert "link" not in d.order(n)["acts"]
    go(a, desk, 31 * 24, 60)
    old = token_of(a.post.to(MARKED, "report is ready")[-1])
    status, said = d.act(n, "link")
    assert status == 200 and "new link" in said["said"]
    go(a, desk, 2)
    new = token_of(a.post.to(MARKED, "report is ready")[-1])
    assert new != old and isinstance(desk.links.open(new, count=False), tuple)
    assert "link" not in d.order(n)["acts"] and desk._detail(desk.book.jobs[job], "CLIENT_CANCELS") == "DELIVERED"
    j = desk.book.jobs[job]
    first = a.clock.true
    go(a, desk, 40 * 24, 60)
    assert d.act(n, "link", "request-2")[0] == 200
    go(a, desk, 2)
    assert abs(j.link.expires_at - (j.kept_since + timedelta(days=90))) < timedelta(hours=1)  # as long as it is kept
    go(a, desk, 19 * 24, 60)
    assert "link" not in d.order(n)["acts"] and j.trimmed and a.clock.true - first < timedelta(days=62)


# ---- 21, 31: the report he read, and what it says of itself
def reports(a, word):
    desk, job = at(a, "DOCUMENT")
    plug = desk.near.audits["store_audit"]
    real = plug.document

    def document(client, result):
        page = Page(real(client, result))
        page.complete = word
        return page

    plug.document = document
    a.walk(desk, job, to="RELEASE")
    go(a, desk, 2)
    return desk, job


@pytest.mark.parametrize(
    "word, text",
    [("yes", "could judge everything"), ("partly", "could judge only a part"), ("no", "could judge nothing")],
)
def test_the_reports_own_word_reaches_him_before_he_releases(a, monkeypatch, word, text):
    desk, job = reports(a, word)
    n = sow_number(job)
    assert text in about(a, "REPORT_NEEDS_ANDRE")[0]["text"]
    shown = types(desk, monkeypatch, "show", n)[1]
    assert "The report says of itself that it " + text in shown
    acts = Desk(desk).order(n)["acts"]
    assert ("release" in acts, "release_empty" in acts) == (word != "no", word == "no")


def test_a_report_that_judged_nothing_goes_out_only_by_an_act_of_its_own(a, monkeypatch, tmp_path):
    desk, job = reports(a, "no")
    n, j = sow_number(job), desk.book.jobs[job]
    base = {"act": "release", "move": j.n, "number": 1, "sha256": j.report_sha, "request_id": "request-1"}
    status, said = Desk(desk).json("POST", f"/orders/{n}/acts", base)
    assert status == 409 and said["code"] == "REPORT_JUDGED_NOTHING" and j.act is None
    assert types(desk, monkeypatch, "report", n, "--out", str(tmp_path / "r"))[0] == 0
    code, text = types(desk, monkeypatch, "release", n)
    assert code == 1 and "release_empty" in text and j.act is None
    assert types(desk, monkeypatch, "release_empty", n)[0] == 0 and j.act.what == "release"


def test_he_releases_the_report_that_he_saved_and_no_other(a, monkeypatch, tmp_path):
    desk, job = at(a, "RELEASE")
    n, out = sow_number(job), tmp_path / "r.html"
    code, text = types(desk, monkeypatch, "release", n)
    assert code == 1 and "You have not saved it yet" in text
    types(desk, monkeypatch, "report", n, "--out", str(out))
    types(desk, monkeypatch, "reject", n)
    go(a, desk, 12, 60)
    code, text = types(desk, monkeypatch, "release", n)
    assert code == 1 and "another one than the report you saved" in text and desk.book.jobs[job].act is None
    types(desk, monkeypatch, "report", n, "--out", str(out))
    assert types(desk, monkeypatch, "release", n)[0] == 0
    assert desk.book.jobs[job].act.sha256 == hashlib.sha256(out.read_bytes()).hexdigest()


# ---- 14, 42: his tool
def test_a_reason_that_is_too_short_is_said_to_be_so(a, monkeypatch):
    desk, job = at(a, "PAYMENT")
    size = len(desk.log)
    code, text = types(desk, monkeypatch, "stop", sow_number(job), "no")
    assert code == 1 and "at least three letters" in text and len(desk.log) == size


@pytest.mark.parametrize("answer", [b"<html>502</html>", b"[]", b"", b"null", b'{"said": 5}'])
def test_an_answer_that_is_not_the_desks_ends_no_command_in_a_traceback(a, monkeypatch, tmp_path, answer):
    desk, job = at(a, "RELEASE")
    n = sow_number(job)
    for argv in (["list"], ["show", n], ["report", n, "--out", str(tmp_path / "x")], ["stop", n, "asked"]):
        code, text = types(desk, monkeypatch, *argv, call=lambda *a: (502, answer))
        assert code == 1 and "not from the desk" in text

    def silent(*a):
        raise tool.NoAnswer("The desk does not answer.")

    assert types(desk, monkeypatch, "report", n, call=silent)[0] == 1
    assert "cannot be read" in types(desk, monkeypatch, "new", str(tmp_path / "none"))[1]


def test_an_act_that_the_desk_did_and_a_host_in_between_answered_is_not_done_twice(a, monkeypatch):
    desk, job = at(a, "RELEASE")
    d, n = Desk(desk), sow_number(job)

    def between(method, path, body):
        status, _, raw = d.ask(method, path, body)
        return (502, b"<html>") if path.endswith("/acts") else (status, raw)

    code, text = types(desk, monkeypatch, "stop", n, "client", "asks", call=between)
    assert code == 1 and "not certain" in text and desk.book.jobs[job].stopped
    code, text = types(desk, monkeypatch, "stop", n, "client", "asks")
    assert code == 0 and "goes out again" in text and "This was done before" in text
    assert len([r for r in desk.log.records if r["kind"] == "act"]) == 1


def test_his_tool_keeps_no_address(a, monkeypatch, tmp_path):
    desk, job = at(a, "RELEASE")
    n = sow_number(job)

    def silent(method, path, body):
        status, _, raw = Desk(desk).ask(method, path, None) if method == "GET" else (0, 0, 0)
        if method == "GET":
            return status, raw
        raise tool.NoAnswer("no")

    types(desk, monkeypatch, "address", n, says=("right@example.com", "yes"), call=silent)
    kept = tmp_path / "andre-remembers.json"
    assert "request_id" in kept.read_text() and "right@" not in kept.read_text() and kept.stat().st_mode & 0o77 == 0
    code, _ = types(desk, monkeypatch, "address", n, says=("right@example.com", "yes"))
    assert code == 0 and json.loads(kept.read_text())["open"] == {}


# ---- 25: health
def test_health_says_who_is_silent_while_an_order_waits_for_it(a):
    from types import SimpleNamespace

    from serve import Server

    desk, job = at(a, "PAYMENT")
    server = Server(SimpleNamespace(desk=desk, portal=None, close=lambda: None), None)
    server.scheduler.alive = lambda: True
    desk._main = desk.worker  # one thread does everything here
    desk.worker.lanes.clear()
    a.always["finance.status"] = "silent"
    go(a, desk, 0.8)
    assert server.health()[1]["ok"]
    go(a, desk, 3)
    status, out = server.health()
    assert (status, out["ok"], out["code"], out["silent"], out["restart"]) == (
        200, False, "A_SERVICE_IS_SILENT", ["finance"], False,
    )  # fmt: skip
    a.always.clear()
    go(a, desk, 7)
    assert server.health()[1]["ok"] and "silent" not in server.health()[1]


# ---- 29, 30: order numbers
@pytest.mark.parametrize("spell", [str.lower, lambda n: f" {n}\n", lambda n: n.replace("-", "\uff0d")])
def test_an_order_number_is_read_as_people_write_it(a, spell):
    desk = a.desk()
    job = desk.take(order())
    n = sow_number(job)
    assert order_number.read(spell(n)) == n
    a.accept(desk, job)
    real = desk.near.legal.accepted

    def accepted(who):
        said = json.loads(json.dumps(real(who)))
        for s in said["sows"]:
            s["sow_number"] = spell(s["sow_number"])
        return said

    desk.near.legal.accepted = accepted
    a.walk(desk, job, to="CLEARANCE")
    assert desk.book.jobs[job].state == "CLEARANCE"


@pytest.mark.parametrize("bad", [None, 5, "", "AJ-1", "AJ-" + "G" * 12, "AJ-" + "A" * 13, "x" * 10_000])
def test_what_is_no_order_number(bad):
    assert order_number.read(bad) is None


def test_a_paper_that_names_an_order_nobody_has_is_told(a):
    desk = a.desk()
    job = desk.take(order())
    a.accept(desk, job)
    real = desk.near.legal.accepted

    def accepted(who):
        said = json.loads(json.dumps(real(who)))
        for s in said["sows"]:
            s["sow_number"] = "AJ-000000000000"
        return said

    desk.near.legal.accepted = accepted
    go(a, desk, 48, 60)
    assert desk.book.jobs[job].state == "CONTRACT" and len(about(a, "PAPER_NAMES_NO_ORDER")) == 1


def test_an_order_whose_number_is_taken_is_refused(a):
    d = Desk(a.desk())
    one, two = "order-000651524", "order-014414505"  # their SHA-256 begin with the same 48 bits
    assert d.json("POST", "/orders", order(one, client="shop-1"))[0] == 200
    status, said = d.json("POST", "/orders", order(two, client="shop-2"))
    assert status == 409 and said["code"] == "ORDER_NUMBER_USED" and len(d.desk.book.jobs) == 1


# ---- 40, 41, 43: what comes in
@pytest.mark.parametrize("text", ["1e999", "-1e999", "NaN", "Infinity", '{"a": 1, "a": 2}'])
def test_an_order_with_no_number_or_a_name_twice_is_refused_at_the_door(a, text):
    desk = a.desk()
    raw = json.dumps(order()).replace('"country": "US"', '"country": "US", "more": ' + text)
    assert text in raw
    status, said = Desk(desk).json("POST", "/orders", raw=raw.encode())
    assert status == 422 and said["code"] == "ORDER_FORM" and desk.book.jobs == {}
    if text != '{"a": 1, "a": 2}':
        with pytest.raises(Exception, match="ORDER_FORM"):
            desk.take(order(facts={**order()["facts"], "more": float(text)}))


HIDDEN = [chr(c) for c in (0x202A, 0x200B, 0, 0x7F, 0xA0, 0xFEFF)]


@pytest.mark.parametrize(
    "bad",
    [
        *[c + "owner@example.com" for c in HIDDEN], *["owner@exam" + c + "ple.com" for c in HIDDEN],
        "\u043ewner@example.com", "owner@ex\u0430mple.com", "owner@example", "owner@.com", "owner@-a.com", ".a@b.com",
        "a..b@c.com", "a@b@c.com", "a b@c.com", "owner@example.com\n", "a" * 65 + "@b.com", "a@" + "b" * 64 + ".com",
        "a@" + "b.c" * 100, "<a@b.com>", "a@b.com,c@d.com", "a@1.2.3.4", None, 5,
    ],
)  # fmt: skip
def test_an_address_that_is_none(a, bad):
    assert not intake.is_address(bad)
    status, _ = Desk(a.desk()).json("POST", "/orders", order(contact={"email": bad}))
    assert status in (409, 422)


@pytest.mark.parametrize(
    "good", ["owner@example.com", "a.b+c@sub.example.co.uk", "x@xn--bcher-kva.example", "o'n@a.io"]
)
def test_an_address_that_is_one(good):
    assert intake.is_address(good)


def test_a_client_id_is_one_for_every_service():
    """The rule is compared with each service's own text, so a stricter one there breaks this test."""
    services = Path(plain_words.__file__).parents[2]
    ids = ["shop-1", "Acme.LLC_2", "a", "a" * 64, "10.0.0", "v1.2.3.400", "1234.1.1.1"]
    bad = [
        "fixture-pool",
        "Fixture-Pool",
        "10.0.0.1",
        "shop-10.0.0.1",
        "ip-10-0-0-1",
        ".a",
        "a/b",
        "a:b",
        "a b",
        "",
        "a" * 65,
    ]
    assert all(map(intake.is_client, ids)) and not any(map(intake.is_client, bad))
    spec = importlib.util.spec_from_file_location("legal_textguard", services / "legal-py/src/textguard.py")
    legal = importlib.util.module_from_spec(spec)  # Legal's own function
    spec.loader.exec_module(legal)
    rules = {
        "finance-py/src/models.py": r'CLIENT_ID_RE = re\.compile\(r"(.*?)"\)',
        "compliance-py/src/api.py": r're\.fullmatch\(r"(.*?)", client_id\)',
        "orchestrator-go/internal/orchestrator/ledger_record.go": r"clientIDRE = regexp\.MustCompile\(`(.*?)`\)",
    }
    for path, where in rules.items():
        rule = re.compile(re.search(where, (services / path).read_text())[1])
        assert all(rule.fullmatch(i) for i in ids), path
    assert not any(legal.ip_in(i) for i in ids) and all(legal.ip_in(i) for i in bad[2:5])


# ---- the store that has nothing to judge (point 20)
def test_a_store_with_nothing_to_judge_is_closed_with_true_words(a):
    desk, job = at(a, "ACCESS")
    a.size, a.connected["shop-1"] = {"readable": "no", "reason": "NOTHING_TO_AUDIT", "orders_in_window": 0}, True
    a.size["missing"] = ["menus", "orders", "a sentence of somebody"]
    go(a, desk, 3)
    assert desk.book.jobs[job].state in ("CLOSING", "CLOSED_UNPAID") and a.invoices == {}
    assert client(a)[-1] == "We cannot audit your store yet"
    mail = a.post.to(MARKED)[-1]["text"]
    assert "we found no orders of the last 60 days, and we found no links in your menus." in mail
    assert "products" not in mail and "somebody" not in mail
    text = about(a, "STORE_CANNOT_BE_READ")[0]["text"]
    assert "nothing that we could judge" in text and "NOTHING_TO_AUDIT: no orders, menus]" in text
    assert money_line.SAYS["NO_INVOICE"] in text


def test_what_happened_once_is_never_a_state():
    assert not causes.ONCE & causes.OF_THE_STATE and causes.EVENTS <= causes.ONCE


def test_a_wait_that_goes_on_by_itself_is_no_cause(a):
    desk, job = at(a, "AUDIT")

    def busy(client):
        raise NotYet("STORE_SYNC_IN_PROGRESS", meaning("STORE_SYNC_IN_PROGRESS").wait, alert=False)

    desk.near.audits["store_audit"].detection.sync = busy
    before = len(desk.log.records)
    go(a, desk, 0.8)  # for an hour: then it has lasted too long, and is told
    assert not [r for r in desk.log.records[before:] if r["kind"] in ("alert", "cleared")]


# ---- what the mutants found untested
def test_before_each_try_the_order_is_looked_at_also_when_its_next_look_is_far_away(a):
    desk, job = at(a, "RELEASE")
    a.post.always = "silent"
    go(a, desk, 0.2, 5)
    assert desk.book.andre_mail.items[0][1] == "REPORT_NEEDS_ANDRE"
    a.invoice(desk, job)["dispute"] = "open"
    desk.worker.next_look[job] = desk.worker.time.counted() + 10 * 3600
    a.post.always = ""
    before = len(told(a))
    go(a, desk, 0.5, 5)
    (mail,) = told(a)[before:]
    assert "[DISPUTE_OPEN]" in mail["text"] and "REPORT_NEEDS_ANDRE" not in mail["text"]


def test_a_status_of_a_minute_ago_is_no_answer_for_now(a):
    desk, job = stopped(a)
    desk.tick()
    j = desk.book.jobs[job]
    assert desk.worker.money_now(j) == "REFUND"
    a.invoice(desk, job)["dispute"] = "open"
    a.clock.advance(minutes=1)
    assert desk.worker.money_now(j) == "DISPUTED"


def test_a_second_movement_of_the_same_kind_is_told_too(a):
    desk, job = at(a, "RELEASE")
    for n, amount in enumerate(("75.00", "100.00")):
        a.take_back(a.invoice(desk, job), amount=amount)
        desk.nudge(job)
        go(a, desk, 26, 60)
        assert len(about(a, "PARTLY_TAKEN_BACK")) == n + 1


def test_a_report_that_waited_behind_a_dispute_is_not_told_as_a_new_one(a):
    desk, job = at(a, "RELEASE")
    go(a, desk, 2)
    for word in ("open", "won"):
        a.invoice(desk, job)["dispute"] = word
        desk.nudge(job)
        go(a, desk, 26, 60)
    assert len(about(a, "REPORT_NEEDS_ANDRE")) == 1 and desk.view(job)["waits_for"] == ["REPORT_NEEDS_ANDRE"]


def test_a_cancel_after_the_money_was_seen_is_a_wish_also_before_the_audit_begins(a):
    desk, job = at(a, "PAYMENT")
    go(a, desk, 1)
    a.press(desk, job)
    a.pay(a.invoice(desk, job))
    a.invoice(desk, job)["page"] = "being_paid"  # a second one is on its way, so the audit waits
    go(a, desk, 0.5)
    j = desk.book.jobs[job]
    assert j.money_seen and j.state == "PAYMENT"
    desk.cancel(job)
    go(a, desk, 2)
    assert j.state == "PAYMENT" and len(about(a, "CLIENT_CANCELS")) == 1


def test_a_link_for_the_last_day_is_not_offered(a):
    desk, job = at(a, "DELIVERED")
    j = desk.book.jobs[job]
    a.clock.advance(days=87)
    desk.tick()
    assert desk.link_is_over(j) and "link" in Desk(desk).order(sow_number(job))["acts"]
    a.clock.advance(days=2)
    desk.tick()
    assert not j.trimmed and "link" not in Desk(desk).order(sow_number(job))["acts"]


@pytest.mark.parametrize("text", ["1e999", "[NaN]", '{"a": -Infinity}', '{"a": {"b": 1, "b": 1}}'])
def test_json_is_read_as_one_thing_or_not_at_all(text):
    with pytest.raises(ValueError):
        intake.read_json(text)
    assert intake.read_json('{"a": [1, 2.5, 1e3]}') == {"a": [1, 2.5, 1000.0]}


@pytest.mark.parametrize(
    "reason, word",
    [
        ("STORE_TOKEN_HAS_WRITE_SCOPE", "store_extra"),
        ("STORE_TOKEN_EXCESS_SCOPE", "store_extra"),
        ("STORE_SCOPE_MISSING", "store_right"),
    ],
)
def test_a_right_too_many_at_the_button_is_not_told_as_one_too_few(a, reason, word):
    desk, job = at(a, "PAYMENT")
    go(a, desk, 1)
    a.size = {"readable": "unknown", "reason": reason, "orders_in_window": None}
    assert a.press(desk, job) == (word, None)


def test_a_store_that_became_empty_is_told_as_that_at_the_button_too(a):
    desk, job = at(a, "PAYMENT")
    go(a, desk, 1)
    a.size = {"readable": "no", "reason": "NOTHING_TO_AUDIT", "orders_in_window": 0, "missing": ["orders"]}
    assert a.press(desk, job) == ("store_no", None)
    go(a, desk, 2)
    (mail,) = about(a, "STORE_REFUSED_AT_PAYMENT")
    assert "NOTHING_TO_AUDIT" in mail["text"] and a.invoice(desk, job)["pages"] == 0
