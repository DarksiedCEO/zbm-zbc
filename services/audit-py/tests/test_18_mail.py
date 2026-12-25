"""The real mail client against its provider's answers (tests/mail_program.py), the client's messages, the notice after
seven days, and Andre's mails."""

import json
import re
from datetime import timedelta

import httpx
import mail_texts
import pytest
import states as st
from mail_program import KEY, SENDER, MailProgram
from net_mail import HttpMail
from errors import Unavailable
from ports import No, Silent
from standins import Killed, World, correct, door, order, tap
from test_03_walks import STRAIGHT, at

CLIENT, ANDRE_AT = "client@example.com", "andre@example.com"
PORTAL = "https://portal.example"


class MailWorld(World):
    """The whole job on the real mail client. ``andre``: his address."""

    def __init__(self, folder, andre=None):
        super().__init__(folder)
        self.post, self.andre = MailProgram(self.clock), andre

    def neighbours(self, near):
        client = HttpMail("https://mail.example", KEY, SENDER, PORTAL, transport=self.post.transport())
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
    return HttpMail("https://mail.example", KEY, SENDER, PORTAL, transport=post)


BODY = {"from": SENDER, "to": CLIENT, "kind": "x", "subject": "s", "text": "t", "token": "never-in-the-mail"}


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


def test_only_the_four_fields_go_out():
    seen = []

    def take(req):
        seen.append(req)
        return httpx.Response(200, json={"id": "msg-1"})

    assert client(httpx.MockTransport(take)).send("job:key", BODY) == {"message_id": "msg-1"}
    assert json.loads(seen[0].content) == {"from": SENDER, "to": [CLIENT], "subject": "s", "text": "t"}
    assert seen[0].headers["idempotency-key"] == "job:key" and b"never-in-the-mail" not in seen[0].content


@pytest.mark.parametrize(
    "more",
    [
        {"key": ""},
        {"sender": "audit@example.com"},
        {"sender": "A <a@b.example>\r\nBcc: x"},
        {"portal_origin": "http://portal.example"},
        {"portal_origin": PORTAL + "/"},
    ],
)
def test_a_wrong_setting_refuses_the_start(more):
    good = {"key": KEY, "sender": SENDER, "portal_origin": PORTAL}
    HttpMail("https://mail.example", **good)
    with pytest.raises(ValueError):
        HttpMail("https://mail.example", **{**good, **more})


# ---- the words
def test_every_kind_the_job_sends_has_its_words_and_no_other():
    import inspect

    import worker

    source = inspect.getsource(worker)
    sent = set(re.findall(r'self\._mail\(\s*j,\s*[^,]+,\s*"([a-z_]+)"', source)) - {"reminder_"}
    sent |= {"reminder_" + s.lower() for s in worker.REMIND}
    assert sent <= set(mail_texts.CLIENT) and set(mail_texts.CLIENT) - sent <= {"reminder_payment"}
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
    assert len(mine) == 1 and job in mine[0]["text"] and "releases or rejects" in mine[0]["text"]
    assert "stop" in mine[0]["text"] and desk.view(job)["waits_for"] == ["REPORT_NEEDS_ANDRE"]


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
    assert len(mine) == 1 and all(job in mine[0]["text"] for job in jobs) and "8 things" in mine[0]["subject"]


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
    a.size = {"readable": "no", "orders_in_window": 5000, "reason": "STORE_TOO_LARGE"}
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


def test_every_text_of_a_state_is_reachable():
    for state in st.STATES:
        assert mail_texts.for_andre([["aj-1", "KILL_SWITCH", state]])["text"]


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
    assert "PROVIDER_SILENT" in mail["text"] and job in mail["text"]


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
