"""The real mail client against its provider's answers (tests/mail_program.py), the client's messages, the notice after
seven days, and Andre's mails."""

import json
import re
from datetime import timedelta

import httpx
import mail_texts
import plain_words
import pytest
import states as st
from book import Book
from mail_program import KEY, REPLY, SENDER, MailProgram
from net_detection import WAIT
from net_mail import HttpMail
from errors import Refused, Unavailable
from ports import No, NotYet, Silent
from standins import Killed, World, correct, door, order, tap
from test_03_walks import STRAIGHT, at
from worker import sow_number

CLIENT, ANDRE_AT = "client@example.com", "andre@example.com"
PORTAL = "https://portal.example"


class MailWorld(World):
    """The whole job on the real mail client. ``andre``: his address."""

    def __init__(self, folder, andre=None):
        super().__init__(folder)
        self.post, self.andre = MailProgram(self.clock), andre

    def neighbours(self, near):
        client = HttpMail("https://mail.example", KEY, SENDER, PORTAL, REPLY, transport=self.post.transport())
        real = client.send

        def send(key, body):
            out = real(key, body)
            self.sent[key] = body  # the client has it: then he pays
            return out

        client.send = send
        object.__setattr__(near, "mail", client)
        return near


@pytest.fixture
def w(tmp_path):
    return MailWorld(tmp_path / "d")


@pytest.fixture
def a(tmp_path):
    return MailWorld(tmp_path / "d", ANDRE_AT)


def go(w, desk, hours, minutes=10):
    for _ in range(round(hours * 60 / minutes)):
        desk.tick()
        w.clock.advance(minutes=minutes)


def address(w, desk, job):
    return desk.worker._address(desk.book.jobs[job])


def token_of(mail, path="/report/"):
    return re.search(re.escape(PORTAL + path) + r"(\S+)", mail["text"]).group(1)


# ---- the client of the provider
def client(post):
    return HttpMail("https://mail.example", KEY, SENDER, PORTAL, REPLY, transport=post)


BODY = {
    "from": SENDER,
    "reply_to": REPLY,
    "to": CLIENT,
    "kind": "x",
    "subject": "s",
    "text": "t",
    "token": "never-in-the-mail",
}


def says(status, name="validation_error", **kw):
    kw = kw or {"json": {"statusCode": status, "name": name, "message": "words of theirs"}}
    return httpx.MockTransport(lambda req: httpx.Response(status, **kw))


@pytest.mark.parametrize(
    "status, name, kind, why",
    [
        (400, "validation_error", No, "MESSAGE_REFUSED"),
        (422, "invalid_to_address", No, "MESSAGE_REFUSED"),
        (451, "security_error", No, "MESSAGE_REFUSED"),
        (409, "invalid_idempotent_request", No, "KEY_USED"),
        (409, "concurrent_idempotent_requests", Silent, "MAIL_ANSWERS_409"),
        (401, "missing_api_key", Silent, "MAIL_ANSWERS_401"),
        (403, "validation_error", Silent, "MAIL_ANSWERS_403"),
        (404, "not_found", Silent, "MAIL_ANSWERS_404"),
        (429, "daily_quota_exceeded", Silent, "MAIL_ANSWERS_429"),
        (500, "application_error", Silent, "NO_ANSWER"),
        (302, "x", Silent, "NO_ANSWER"),
    ],
)
def test_each_answer_of_the_provider_has_one_meaning(status, name, kind, why):
    with pytest.raises(kind) as e:
        client(says(status, name)).send("k", BODY)
    assert type(e.value) is kind and e.value.code == why


@pytest.mark.parametrize("content", [b"", b"{}", b"[]", b'{"id": 5}', b'{"id": ""}', b'{"id": "a b"}', b"\xff"])
def test_a_yes_without_an_id_is_no_yes(content):
    with pytest.raises(Silent):
        client(says(200, content=content)).send("k", BODY)


def test_only_the_five_fields_go_out():
    seen = []

    def take(req):
        seen.append(req)
        return httpx.Response(200, json={"id": "msg-1"})

    assert client(httpx.MockTransport(take)).send("job:key", BODY) == {"message_id": "msg-1"}
    assert json.loads(seen[0].content) == {
        "from": SENDER,
        "reply_to": REPLY,
        "to": [CLIENT],
        "subject": "s",
        "text": "t",
    }
    assert seen[0].headers["idempotency-key"] == "job:key" and b"never-in-the-mail" not in seen[0].content


@pytest.mark.parametrize(
    "more",
    [
        {"key": ""},
        {"sender": "audit@example.com"},
        {"sender": "A <a@b.example>\r\nBcc: x"},
        {"reply_to": ""},
        {"reply_to": "nobody"},
        {"portal_origin": "http://portal.example"},
        {"portal_origin": PORTAL + "/"},
    ],
)
def test_a_wrong_setting_refuses_the_start(more):
    good = {"key": KEY, "sender": SENDER, "portal_origin": PORTAL, "reply_to": REPLY}
    HttpMail("https://mail.example", **good)
    with pytest.raises(ValueError):
        HttpMail("https://mail.example", **{**good, **more})


# ---- the words
def test_every_kind_the_job_sends_has_its_words_and_no_other():
    import inspect

    import pay_link
    import worker

    source = inspect.getsource(worker) + inspect.getsource(pay_link)
    sent = {"payment_page", "reminder_payment"} & set(
        re.findall(r'_mail\(look, j, [^,]+(?:\[-1\])?, "([a-z_]+)"', source)
    )
    assert sent == {"payment_page", "reminder_payment"}
    sent |= set(re.findall(r'self\._mail\(\s*j,\s*[^,]+,\s*"([a-z_]+)"', source)) - {"reminder_"}
    sent |= set(re.findall(r'"(reminder_[a-z]+)"', source))
    sent |= set(worker.ASK_CLIENT.values())
    assert sent == set(mail_texts.CLIENT)
    for kind in mail_texts.CLIENT:
        said = mail_texts.compose(kind, {"token": "T0K"}, PORTAL, 30)
        assert ("T0K" in said["text"]) == (kind in mail_texts.PATHS) and "{" not in said["text"]
        assert "T0K" not in said["subject"] and len(said["subject"]) < 70


# ---- the job on the real client
def test_the_whole_job_sends_each_message_once_and_its_link_opens_the_report(w):
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="DELIVERED")
    to = address(w, desk, job)
    (mail,) = w.post.to(to, "report is ready")
    assert door(desk, token_of(mail)) == "live" and "30 days" in mail["text"]
    assert len({m["key"] for m in w.post.mails}) == len(w.post.mails) and w.wrong == []


@pytest.mark.parametrize("faults", [["lost"], ["lost", "lost", "silent", "lost"], ["silent"], ["403"], ["429", "lost"]])
def test_a_provider_that_may_have_taken_it_is_asked_again_with_the_same_bytes(w, faults):
    desk, job = at(w, "DELIVERY")
    w.post.faults = list(faults)
    go(w, desk, 6)
    assert desk.book.jobs[job].state == "DELIVERED" and len(w.post.to(address(w, desk, job), "report is ready")) == 1


def test_a_new_version_with_other_words_or_another_sender_sends_the_saved_message(w, monkeypatch):
    desk, job = at(w, "DELIVERY")
    w.post.faults = ["lost"]
    desk.tick()
    desk.close()
    monkeypatch.setitem(mail_texts.CLIENT, "report_is_ready", ("New words", "{link} {days}"))
    monkeypatch.setattr("test_18_mail.SENDER", "Another <other@example.com>")
    desk = w.desk()
    go(w, desk, 2)
    assert desk.book.jobs[job].state == "DELIVERED"
    assert [m["subject"] for m in w.post.mails if "/report/" in m["text"]] == ["Your audit report is ready"]


def test_after_a_day_without_an_answer_nobody_knows_and_andre_decides(w):
    desk, job = at(w, "DELIVERY")
    w.post.faults = ["lost"]
    w.post.always = "silent"
    go(w, desk, 30)
    j = desk.book.jobs[job]
    assert (j.state, j.hold_detail) == ("DELIVERY", "OUTCOME_UNKNOWN") and len(w.post.mails) >= 1
    old = token_of(w.post.to(address(w, desk, job), "report is ready")[0])
    w.post.always = ""
    tap(desk, "continue", job, j.n)
    go(w, desk, 2)
    new = token_of(w.post.to(address(w, desk, job), "report is ready")[-1])
    assert j.state == "DELIVERED" and new != old and (door(desk, old), door(desk, new)) == ("ended", "live")


def test_a_refused_address_holds_and_a_corrected_one_gets_a_link_of_its_own(w):
    desk, job = at(w, "DELIVERY")
    wrong = address(w, desk, job)
    w.post.refuses.add(wrong)
    go(w, desk, 2)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == ("DELIVERY", "DELIVERY_REFUSED", "MESSAGE_REFUSED")
    correct(desk, job, j.n, "right@example.com", "TYPING_ERROR")
    tap(desk, "continue", job, j.n) if j.hold else None
    go(w, desk, 2)
    assert j.state == "DELIVERED" and w.post.to(wrong, "report is ready") == []
    assert len(w.post.to("right@example.com", "report is ready")) == 1


@pytest.mark.parametrize("when", ["before the call", "while the answer is out"])
def test_an_address_that_changes_between_the_look_and_the_send(w, when):
    """Before the call: the old address gets nothing. While it is out: that mail is gone, but its link is dead."""
    desk, job = at(w, "DELIVERY")
    j, old = desk.book.jobs[job], address(w, desk, job)
    mail, done = desk.near.mail, []

    def change():
        if not done:
            done.append(1)
            correct(desk, job, j.n, "right@example.com", "TYPING_ERROR")

    if when == "before the call":
        write = desk.worker.write

        def early(kind, job_, **more):
            write(kind, job_, **more)
            if kind == "intended" and "mail-report" in more["key"]:
                change()

        desk.worker.write = early
    else:
        real = mail.send

        def late(key, body):
            try:
                return real(key, body)
            finally:
                if "/report/" in body["text"]:
                    change()

        mail.send = late
    go(w, desk, 3)
    assert done and j.state == "DELIVERED"
    first = w.post.to(old, "report is ready")
    assert len(first) == (0 if when == "before the call" else 1)
    assert all(door(desk, token_of(m)) == "ended" for m in first)
    (right,) = w.post.to("right@example.com", "report is ready")
    assert door(desk, token_of(right)) == "live"


@pytest.mark.parametrize("where", ["before the call", "after the call"])
def test_a_crash_between_the_record_and_the_send_or_its_answer_makes_one_mail(w, where):
    desk, job = at(w, "DELIVERY")
    real = desk.near.mail.send

    class Dead(BaseException): ...

    def die(key, body):
        if where == "after the call":
            real(key, body)
        raise Dead()

    desk.near.mail.send = die
    with pytest.raises(Dead):
        desk.tick()
    desk.close()
    desk = w.desk()
    go(w, desk, 2)
    assert desk.book.jobs[job].state == "DELIVERED" and len(w.post.to(address(w, desk, job), "report is ready")) == 1


# ---- seven days after the payment
def paid_and_waiting(w, state="RELEASE", product="store_audit"):
    desk, job = at(w, state, product)
    return desk, job, address(w, desk, job)


@pytest.mark.parametrize(
    "state, product", [("AUDIT", "site_audit"), ("DOCUMENT", "site_audit"), ("RELEASE", "store_audit")]
)
def test_a_client_who_waits_a_week_after_paying_hears_it_once(w, state, product):
    desk, job, to = paid_and_waiting(w, state, product)
    paid = desk.book.jobs[job].paid_at
    while w.clock.now() < paid + timedelta(days=6, hours=23):
        go(w, desk, 1)
    assert w.post.to(to, "takes longer") == []
    go(w, desk, 30 * 24, 60)
    assert len(w.post.to(to, "takes longer")) == 1 and desk.book.jobs[job].state == state
    w.walk(desk, job, to="DELIVERED")
    assert len(w.post.to(to, "takes longer")) == 1 and desk.book.jobs[job].state == "DELIVERED"


def test_a_report_in_time_brings_no_notice(w):
    desk, job = at(w, "DELIVERED")
    go(w, desk, 20 * 24, 60)
    assert w.post.to(address(w, desk, job), "takes longer") == []


@pytest.mark.parametrize("why", ["dispute", "held", "kill", "allow", "stop", "cancel"])
def test_no_notice_while_a_gate_is_closed_or_the_client_wants_out(w, why):
    desk, job, to = paid_and_waiting(w)
    inv = w.invoice(desk, job)
    if why == "dispute":
        inv["dispute"] = "open"
    elif why == "held":
        inv["held"] = True
    elif why == "kill":
        w.killed_jobs.add(job)
    elif why == "allow":
        w.allow["shop-1"] = False
    elif why == "cancel":
        desk.cancel(job)
    else:
        tap(desk, "stop", job, desk.book.jobs[job].n)
    go(w, desk, 10 * 24, 60)
    assert w.post.to(to, "takes longer") == []


def test_an_audit_on_hold_is_the_very_case_for_the_notice(w):
    desk, job, to = paid_and_waiting(w, "AUDIT")
    w.always["detection.sync"] = "no STORE_CURRENCY_UNSUPPORTED"
    go(w, desk, 8 * 24, 60)
    assert desk.book.jobs[job].hold == "AUDIT_CANNOT" and len(w.post.to(to, "takes longer")) == 1


@pytest.mark.parametrize("fault, mails", [("silent", 0), ("403", 0), ("lost", 1)])
def test_a_trouble_with_the_notice_never_keeps_the_audit_waiting(w, fault, mails):
    desk, job, to = paid_and_waiting(w, "AUDIT", "site_audit")
    go(w, desk, 6 * 24 + 20, 60)
    w.post.always = fault
    go(w, desk, 12, 60)
    w.site_started.add("shop-1")
    w.rendered.add("shop-1")
    desk.nudge(job)
    go(w, desk, 3)
    j = desk.book.jobs[job]
    assert j.state == "RELEASE" and j.hold is None
    w.post.always = ""
    go(w, desk, 5 * 24, 60)
    assert len(w.post.to(to, "takes longer")) == mails


# ---- Andre
def told(a):
    return a.post.to(ANDRE_AT)


def test_andre_hears_of_a_cause_once_with_what_ends_it(a):
    desk, job = at(a, "RELEASE")
    go(a, desk, 20 * 24, 60)
    mine = [m for m in told(a) if "REPORT_NEEDS_ANDRE" in m["text"]]
    assert len(mine) == 1 and sow_number(job) in mine[0]["text"] and "release it or reject it" in mine[0]["text"]
    assert mine[0]["subject"].startswith("A report is ready for you to check") and desk.view(job)["waits_for"] == [
        "REPORT_NEEDS_ANDRE"
    ]


def test_checks_switched_off_after_the_payment_are_told_to_andre_once_and_to_the_client_never(a):
    desk, job = at(a, "AUDIT")
    read, asked = desk.near.audits["store_audit"].detection, []
    real = read.sync

    def off(client):
        asked.append(1)
        raise NotYet("AUDIT_CHECKS_OFF", WAIT["AUDIT_CHECKS_OFF"])

    read.sync, before = off, len(a.post.to(CLIENT))
    go(a, desk, 3 * 24)
    j = desk.book.jobs[job]
    assert (j.state, j.hold) == ("AUDIT", None) and 70 <= len(asked) <= 73  # once an hour
    mine = [m for m in told(a) if "AUDIT_CHECKS_OFF" in m["text"]]
    assert len(mine) == 1 and "who has paid waits for his report" in mine[0]["text"]
    assert len(a.post.to(CLIENT)) == before
    read.sync = real
    a.clock.advance(hours=1)
    a.walk(desk, job, to="DELIVERED")
    assert j.state == "DELIVERED"


def test_his_mail_holds_nothing_private(a):
    desk, job = at(a, "RELEASE")
    go(a, desk, 5)
    text = " ".join(m["subject"] + m["text"] for m in told(a))
    to = address(a, desk, job)
    assert told(a) and not any(x in text for x in (to, "shop-1", "750", PORTAL, "order-0001"))


def test_what_comes_within_the_hour_is_one_mail(a):
    desk = a.desk()
    jobs = [desk.take(order(f"order-{i:04}", client=f"shop-{i}")) for i in range(8)]
    go(a, desk, 3)
    mine = [m for m in told(a) if "CONTRACT_IS_AWAITED" in m["text"]]
    assert (
        len(mine) == 1
        and all(sow_number(job) in mine[0]["text"] for job in jobs)
        and "(and 7 more)" in mine[0]["subject"]
    )


def test_a_cause_that_is_gone_before_its_mail_is_not_told_and_one_that_happened_once_is(a):
    desk = a.desk()
    job = desk.take(order())
    a.post.always = "silent"
    desk.tick()  # CONTRACT_IS_AWAITED: its mail is begun and does not go out
    a.post.always = ""
    go(a, desk, 2)
    before = len(told(a))
    a.accept(desk, job)
    a.allow["shop-1"] = a.connected["shop-1"] = True
    a.size = {"readable": "no", "orders_in_window": 1001, "reason": "MORE_ORDERS_THAN_LIMIT"}
    desk.nudge(job)
    go(a, desk, 3)
    assert desk.book.jobs[job].state in ("CLOSING", "CLOSED_UNPAID")
    assert ["STORE_CANNOT_BE_READ" in m["text"] for m in told(a)[before:]].count(True) == 1


@pytest.mark.parametrize("fault", ["lost", "silent", "403"])
def test_a_mail_to_andre_whose_answer_is_lost_goes_out_once(a, fault):
    a.post.faults = [fault] * 3
    desk = a.desk()
    desk.take(order())
    go(a, desk, 5)
    assert len(told(a)) == 1 and desk.health()["ok"]


@pytest.mark.parametrize("where", ["before the call", "after the call"])
def test_a_crash_between_andres_record_and_his_mail(a, where):
    desk = a.desk()
    desk.take(order())
    real = desk.near.mail.send

    class Dead(BaseException): ...

    def die(key, body):
        if where == "after the call":
            real(key, body)
        raise Dead()

    desk.near.mail.send = die
    with pytest.raises(Dead):
        desk.tick()
    desk.close()
    desk = a.desk()
    go(a, desk, 5)
    assert len(told(a)) == 1 and desk.book.owed == {}


def test_a_provider_that_is_silent_for_two_days_turns_health_red_and_then_he_is_told(a):
    desk = a.desk()
    desk.take(order())
    a.post.always = "silent"
    go(a, desk, 23)
    assert desk.health()["ok"]
    go(a, desk, 25)
    assert desk.health()["why"] == "ANDRE_IS_NOT_TOLD" and desk.health()["restart"] is False
    a.post.always = ""
    go(a, desk, 3)
    assert len(told(a)) == 1 and desk.health()["ok"]


def test_a_refused_address_of_his_is_not_asked_every_minute_and_shows(a):
    a.post.refuses.add(ANDRE_AT)
    desk = a.desk()
    desk.take(order())
    n = len(desk.log)
    go(a, desk, 48)
    assert desk.health()["why"] == "ANDRE_IS_NOT_TOLD" and len(desk.log) - n <= 2 * 9 + 6


def test_without_his_address_he_is_told_nothing_and_health_says_so(w):
    desk, job = at(w, "RELEASE")
    go(w, desk, 5)
    assert desk.health()["tells_andre"] is False and w.post.to(ANDRE_AT) == [] and desk.book.owed


def test_a_cause_that_comes_back_is_told_again(a):
    desk, job = at(a, "RELEASE")
    a.invoice(desk, job)["held"] = True
    go(a, desk, 30)
    a.invoice(desk, job)["held"] = False
    desk.nudge(job)
    go(a, desk, 30)
    a.invoice(desk, job)["held"] = True
    desk.nudge(job)
    go(a, desk, 30)
    assert sum("MONEY_HELD" in m["text"] for m in told(a)) == 2


def test_what_his_mails_cost_in_the_ledger(a):
    desk = a.desk()
    job = desk.take(order())
    for _ in range(60):
        go(a, desk, 1)
        a.people(desk, job)
    assert desk.book.jobs[job].state == "DELIVERED"
    mails = [r for r in desk.log.records if r["kind"] in ("andre_mail", "andre_told")]
    assert len(mails) == 2 * len(told(a)) <= 12
    n = len(desk.log)
    go(a, desk, 48)
    assert len(desk.log) == n


def causes():
    """Every word of our own that can become an alert, read from the source and from the tables."""
    import ast
    from pathlib import Path

    import before_money
    import net_detection
    import net_finance
    import our_rules
    import ports
    import stop_switch
    import without_ledger
    import worker

    found = {o.code for row in st.TABLE.values() for o in row.values() if isinstance(o, st.Hold)}
    stays = set()
    for name in ("worker", "pay_link", "desk", "at_the_button"):
        path = Path(worker.__file__).with_name(name + ".py")
        for node in ast.walk(ast.parse(path.read_text())) if path.exists() else ():
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("_alert", "_desk_alert"):
                found |= {
                    n.value
                    for a in node.args
                    for n in ast.walk(a)
                    if isinstance(n, ast.Constant) and n.value != "later"
                }
            if isinstance(node, ast.Yield) and isinstance(node.value, (ast.Tuple, ast.IfExp)):
                stays |= {n.value for n in ast.walk(node.value) if isinstance(n, ast.Constant)}
    told = {"stop", "reject", "NEW_ADDRESS", "DEADLINE", "MONEY_ARRIVED", "PAID", "ISSUED"}
    found |= {w for w in stays if isinstance(w, str) and w.isupper()} - told
    found = (
        {w for w in found if w.isupper()} | net_finance.ANDRE | ports.SCAN_SETUP | before_money.WRONG
    )  # not a compared word like "none"
    return (
        found
        | (set(net_detection.WAIT) - net_detection.QUIET)
        | {
            net_detection.OUR_FAULT,
            "COUNT_NOT_EXACT",
            our_rules.IS_OVER,
            our_rules.ENDS_SOON,
        }
        | {worker.LOOK_FAILS, worker.BACK, worker.QUEUE_IS_LONG, worker.NOT_YET_HIS_TURN, stop_switch.UNREADABLE}
        | worker.BUSY
        | set(without_ledger.CAUSES)
        | set(without_ledger.OVER.values())
    )


def test_every_cause_that_can_be_owed_has_plain_words():
    known = causes()
    assert len(known) > 50 and {c for c in known if plain_words.plain(c) is plain_words.UNKNOWN} == set()


def test_the_plain_words_are_plain():
    for key, w in {**plain_words.WORDS, "UNKNOWN": plain_words.UNKNOWN}.items():
        for text in w:
            assert text and not re.search(r"[A-Z]{2,}_|[A-Z]{5,}|`", text), (key, text)
        assert not w.subject.endswith(".") and len(w.subject) <= 90, key
        assert all(t.endswith(".") for t in w[1:]), key
        assert w.happened.count(". ") <= 2 and w.do.count(". ") <= 1, key


def test_where_there_is_no_button_the_mail_says_so():
    def text(*items):
        return mail_texts.for_andre([list(i) for i in items])["text"]

    assert plain_words.NO_BUTTON in text(("AJ-1", "REPORT_NEEDS_ANDRE", None))
    assert plain_words.NO_BUTTON not in text(("AJ-1", "REFUND_IS_DUE", None))
    assert plain_words.NO_BUTTON not in text(("AJ-1", "STORE_CANNOT_BE_READ", "STORE_CURRENCY_UNSUPPORTED"))
    assert plain_words.NO_BUTTON in text(("AJ-1", "REFUND_IS_DUE", None), ("AJ-2", "INVOICE_NEEDS_ANDRE", None))


@pytest.mark.parametrize(
    "size, subject",
    [
        ({"reason": "STORE_CURRENCY_UNSUPPORTED", "orders_in_window": None}, "does not sell in US dollars"),
        ({"reason": "MORE_ORDERS_THAN_LIMIT", "orders_in_window": 1001}, "is too large"),
    ],
)
def test_andre_reads_why_a_store_cannot_be_read(a, size, subject):
    desk, job = at(a, "ACCESS")
    a.size, a.connected["shop-1"] = {"readable": "no", **size}, True
    go(a, desk, 3)
    (mail,) = [m for m in told(a) if "[STORE_CANNOT_BE_READ" in m["text"]]
    words = plain_words.WORDS["STORE_CANNOT_BE_READ/" + size["reason"]]
    assert subject in words.subject and words.subject in mail["text"]
    assert "nothing was charged" in mail["text"] and size["reason"] + "]" in mail["text"]


def test_no_mail_carries_stripes_address():
    with pytest.raises(KeyError):
        mail_texts.compose("payment_page", {"url": "https://stripe.example/x"}, PORTAL, 30)


# ---- what the mutants found untested
def test_a_cause_that_came_and_went_within_the_hour_is_not_told(a):
    desk = a.desk()
    job = desk.take(order())
    desk.tick()  # the first mail goes out; the next one waits an hour
    a.accept(desk, job)
    a.allow["shop-1"] = a.connected["shop-1"] = True
    for _ in range(3):
        desk.nudge(job)
        desk.tick()
    assert "INVOICE_NEEDS_ANDRE" in desk.book.jobs[job].alerts
    a.invoice(desk, job)["status"] = "issued"
    desk.nudge(job)
    go(a, desk, 5)
    assert not any("INVOICE_NEEDS_ANDRE" in m["text"] for m in told(a))


def test_his_mail_that_was_taken_before_with_other_words_is_told(a, monkeypatch):
    desk = a.desk()
    desk.take(order())
    a.post.faults = ["lost"]
    desk.tick()
    monkeypatch.setattr(mail_texts, "NO_BUTTON", "Other words.")
    go(a, desk, 5)
    assert len(told(a)) == 1 and desk.book.owed == {} and desk.health()["ok"]


def test_after_a_day_his_mail_gets_a_new_number_and_never_an_old_key(a):
    desk = a.desk()
    desk.take(order())
    a.post.faults, a.post.always = ["lost"], "silent"
    go(a, desk, 26)
    a.post.always = ""
    go(a, desk, 3)
    said = [r["data"]["code"] for r in desk.log.records if r["kind"] == "andre_told"]
    assert "OUTCOME_UNKNOWN" in said and len({m["key"] for m in told(a)}) == len(told(a)) == 2


def test_a_cause_that_comes_again_while_its_mail_is_out_is_owed_again():
    book = Book()

    def rec(seq, kind, **data):
        book.apply({"seq": seq, "kind": kind, "at": "2027-01-04T09:00:00Z", "data": data})

    rec(1, "desk_alert", code="ORDERS_REFUSED", day="2027-01-04")
    rec(2, "andre_mail", n=1, items=[[None, "ORDERS_REFUSED", None]])
    rec(3, "desk_alert", code="ORDERS_REFUSED", day="2027-01-05")
    rec(4, "andre_told", n=1, told=True, code="")
    assert list(book.owed) == [(None, "ORDERS_REFUSED")]
    rec(5, "andre_mail", n=2, items=[[None, "ORDERS_REFUSED", None]])
    rec(6, "andre_told", n=2, told=True, code="")
    assert book.owed == {}


def test_a_life_with_every_fault_of_the_mail_ends_straight(w):
    w.post.faults = ["silent", "lost", "429", "lost", "503", "lost", "403", "lost"] * 2
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and len(w.post.mails) == len({m["key"] for m in w.post.mails})


def test_andre_hears_that_a_service_is_silent_and_which_job_waits_for_it(a):
    desk = a.desk()
    job = desk.take(order())
    a.always["legal.accepted"] = "silent"
    go(a, desk, 4)
    (mail,) = told(a)
    assert "[PROVIDER_SILENT, LEGAL]" in mail["text"] and sow_number(job) in mail["text"]


def test_killed_at_every_write_he_is_told_once(tmp_path):
    def life(w):
        desk = None
        for _ in range(6):
            try:
                desk = w.desk()
                desk.take(order())
                go(w, desk, 3)
                return desk
            except (Killed, Unavailable):
                pass
            finally:
                if desk:
                    desk.close()
        raise AssertionError("never came through")

    plain = MailWorld(tmp_path / "plain", ANDRE_AT)
    life(plain)
    assert len(told(plain)) == 1
    for i in range(1, len(plain.points) + 1):
        w = MailWorld(tmp_path / str(i), ANDRE_AT)
        w.kill_at = i
        desk = life(w)
        assert len(told(w)) == 1 and desk.book.owed == {}, plain.points[i - 1]


def test_the_page_for_andre_holds_every_text():
    import sys
    from pathlib import Path

    sys.path.append(str(Path(mail_texts.__file__).parents[1] / "devtools"))
    import mail_texts_page

    page = mail_texts_page.page()
    assert set(mail_texts_page.WHEN) == set(mail_texts.CLIENT) and all(
        w.happened in page for w in plain_words.WORDS.values()
    )
    assert all(subject in page for subject, _ in mail_texts.CLIENT.values()) and "{" not in page


def test_refused_orders_belong_to_no_job_and_are_told_too(a):
    desk = a.desk()
    desk.take(order())
    with pytest.raises(Refused):
        desk.take(order("order-0002"))
    go(a, desk, 3)
    (mail,) = [m for m in told(a) if "[ORDERS_REFUSED]" in m["text"]]
    assert "New audit orders were refused" in mail["text"]


def test_andre_reads_the_cause_of_a_hold_and_not_only_its_name(a):
    desk, job = at(a, "ACCESS")
    a.connected["shop-1"], a.size = True, {"readable": "no", "reason": "STORE_SHOP_MISMATCH", "orders_in_window": None}
    go(a, desk, 3)
    (mail,) = [m for m in told(a) if "ACCESS_REFUSED" in m["text"]]
    assert "A key opens another shop than the client's" in mail["text"] and "STORE_SHOP_MISMATCH]" in mail["text"]
