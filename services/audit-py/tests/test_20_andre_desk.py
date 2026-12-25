"""Andre's private routes, and the command line tool that calls them, against the real desk (its neighbours are
stand-ins)."""

import asyncio
import json
import sys
from pathlib import Path

import plain_words
import pytest
from andre_desk import AndreDesk
from errors import Refused
from ledger import LedgerSilent
from standins import ANDRE, World, order, page, tokens
from test_03_walks import at, mails, run
from worker import sow_number
from wrong_tokens import ADDRESSES, WrongTokens

SERVICE = "s" * 40
sys.path.append(str(Path(__file__).resolve().parents[1] / "devtools"))
import andre as tool  # noqa: E402


class Desk:
    """The routes as a server would call them."""

    def __init__(self, desk):
        self.desk, self.app = desk, AndreDesk(desk, SERVICE)

    def ask(
        self, method, path, body=None, *, service=SERVICE, token=ANDRE, raw=None, more=(), peer="10.0.0.1", whole=False
    ):
        headers = [(b"authorization", f"Bearer {service}".encode())] if service else []
        headers += [(b"x-andre-approval-token", token.encode())] if token else []
        data = raw if raw is not None else b"" if body is None else json.dumps(body).encode()
        out = []

        async def receive():
            return {"type": "http.request", "body": data}

        async def send(message):
            out.append(message)

        scope = {
            "type": "http",
            "method": method,
            "path": path if whole else "/audit/v1/andre" + path,
            "headers": headers + list(more),
        }
        scope["client"] = (peer, 5) if peer else None
        asyncio.run(self.app(scope, receive, send))
        head = {k.decode(): v.decode() for k, v in out[0]["headers"]}
        return out[0]["status"], head, out[1]["body"]

    def json(self, *a, **kw):
        status, _, body = self.ask(*a, **kw)
        return status, json.loads(body)

    def order(self, number):
        status, said = self.json("GET", f"/orders/{number}")
        assert status == 200, said
        return said

    def act(self, number, act, request="request-1", **more):
        body = {**self.order(number)["acts"][act], "request_id": request, **more}
        return self.json("POST", f"/orders/{number}/acts", body)


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "d")


# ---- who may ask
@pytest.mark.parametrize(
    "how, status",
    [
        ({"service": None}, 401),
        ({"service": "x" * 40}, 401),
        ({"token": None}, 403),
        ({"token": ANDRE[:-1] + "x"}, 403),
        ({"token": SERVICE}, 403),
        ({"more": [(b"x-andre-approval-token", ANDRE.encode())]}, 403),
        ({"more": [(b"authorization", f"Bearer {SERVICE}".encode())]}, 401),
    ],
)
def test_nobody_but_andre_reads_or_does_anything(w, caplog, how, status):
    desk, job = at(w, "RELEASE")
    d, n = Desk(desk), sow_number(job)
    acts = d.order(n)["acts"]
    size = len(desk.log)
    with caplog.at_level("INFO"):
        for method, path, body in (
            ("GET", "/orders", None),
            ("GET", f"/orders/{n}", None),
            ("GET", f"/orders/{n}/report", None),
            ("POST", "/orders", order("order-0002")),
            ("POST", f"/orders/{n}/cancel", {}),
            ("POST", f"/orders/{n}/acts", {**acts["stop"], "request_id": "request-1"}),
        ):
            got, _, said = d.ask(method, path, body, **how)
            assert got == status and n.encode() not in said and b"shop-1" not in said
    assert len(desk.log) == size and ANDRE not in caplog.text and SERVICE not in caplog.text


# ---- the way of a report
def test_andre_reads_the_very_report_and_releases_it(w):
    desk, job = at(w, "RELEASE")
    run(w, desk)
    d, n = Desk(desk), sow_number(job)
    (row,) = d.json("GET", "/orders")[1]["orders"]
    assert row["order"] == n and row["needs_you"] and "ready for you to check" in row["waits"][0]["what"]
    status, head, html = d.ask("GET", f"/orders/{n}/report")
    assert (
        status == 200
        and head["content-type"].startswith("text/html")
        and "script" not in head["content-security-policy"]
    )
    j = desk.book.jobs[job]
    assert html == desk.near.files.get(job, "report", j.report_sha) and head["x-report-sha256"] == j.report_sha
    status, said = d.act(n, "release")
    assert status == 200 and said["ok"] and "gets it" in said["said"]
    run(w, desk)
    assert j.state == "DELIVERED" and len(mails(w, "report_is_ready")) == 1


def test_the_same_request_again_is_done_once_and_says_so_also_later_and_after_a_restart(w):
    desk, job = at(w, "RELEASE")
    d, n = Desk(desk), sow_number(job)
    body = {**d.order(n)["acts"]["reject"], "request_id": "request-1"}
    first = d.json("POST", f"/orders/{n}/acts", body)
    assert first[0] == 200 and first[1]["again"] is False
    desk.tick()
    w.walk(desk, job, to="RELEASE")
    desk.close()
    desk = w.desk()
    d = Desk(desk)
    size = len(desk.log)
    again = d.json("POST", f"/orders/{n}/acts", body)
    assert again[0] == 200 and again[1]["again"] is True and len(desk.log) == size and desk.book.jobs[job].rejects == 1
    other = d.json("POST", f"/orders/{n}/acts", {**d.order(n)["acts"]["stop"], "request_id": "request-1"})
    assert other[0] == 409 and other[1]["code"] == "REQUEST_ID_USED" and len(desk.log) == size


def test_an_act_whose_record_waits_for_the_ledger_is_done_once(w):
    desk, job = at(w, "RELEASE")
    d, n = Desk(desk), sow_number(job)
    body = {**d.order(n)["acts"]["stop"], "request_id": "request-1"}
    real = desk.journal.ledger.record

    def silent(*a):
        raise LedgerSilent()

    desk.journal.ledger.record = silent
    status, said = d.json("POST", f"/orders/{n}/acts", body)
    assert status == 503 and "never done twice" in said["said"]
    desk.journal.ledger.record = real
    status, said = d.json("POST", f"/orders/{n}/acts", body)
    assert status == 200 and said["again"] and sum(r["kind"] == "act" for r in desk.log.records) == 1


def test_an_old_screen_is_refused_in_words(w):
    desk, job = at(w, "RELEASE")
    d, n = Desk(desk), sow_number(job)
    old = {**d.order(n)["acts"]["release"], "request_id": "request-1"}
    assert d.act(n, "reject", "request-2")[0] == 200
    w.walk(desk, job, to="RELEASE")
    status, said = d.json("POST", f"/orders/{n}/acts", old)
    assert status == 409 and said["ok"] is False and said["said"] == Refused(said["code"]).sentence
    assert w.live == []


@pytest.mark.parametrize(
    "state, acts",
    [
        ("CONTRACT", {"stop", "address"}),
        ("PAYMENT", {"stop", "address"}),
        ("RELEASE", {"stop", "address", "release", "reject"}),
        ("DELIVERED", {"address"}),
        ("REFUND_DUE", {"close"}),
    ],
)
def test_only_what_is_possible_is_offered_and_all_of_it_is_taken(w, tmp_path, state, acts):
    def there(folder):
        v = World(folder)
        desk, job = at(v, "RELEASE" if state == "REFUND_DUE" else state)
        if state == "REFUND_DUE":
            Desk(desk).act(sow_number(job), "stop")
            desk.tick()
        return v, desk, job

    v, desk, job = there(tmp_path / "x")
    assert set(Desk(desk).order(sow_number(job))["acts"]) == acts
    for i, act in enumerate(sorted(acts)):
        v, desk, job = there(tmp_path / str(i))
        more = {"email": "right@example.com"} if act == "address" else {}
        more = {"reason": "CLIENT_AGREED", "sum": "750.00"} if act == "close" else more
        status, said = Desk(desk).act(sow_number(job), act, "request-9", **more)
        assert status == 200 and said["said"].endswith("."), (act, said)


def test_continue_and_seen(w):
    desk, job = at(w, "DELIVERY")
    d, n = Desk(desk), sow_number(job)
    w.always["mail.send"] = "no ADDRESS_REFUSED"
    run(w, desk)
    said = d.order(n)
    assert set(said["acts"]) == {"stop", "address", "continue"} and said["needs_you"]
    w.always.clear()
    assert d.act(n, "continue")[0] == 200
    run(w, desk)
    assert desk.book.jobs[job].state == "DELIVERED"
    v = World(Path(w.folder).parent / "seen")
    desk, job = at(v, "RELEASE")
    d, n, j = Desk(desk), sow_number(job), desk.book.jobs[job]
    v.take_back(v.invoice(desk, job))
    run(v, desk, times=3)
    v.invoice(desk, job)["says"] = {"settled": False, "state": "here", "money_seen": True, "deliver_ok": False}
    run(v, desk, minutes=60 * 24, times=3)
    assert j.ended and set(d.order(n)["acts"]) == {"seen"}
    assert d.act(n, "seen")[0] == 200 and j.finding is None


def test_a_corrected_address_stands_in_no_log_line_and_in_no_answer(w, caplog):
    desk, job = at(w, "DELIVERED")
    d, n = Desk(desk), sow_number(job)
    with caplog.at_level("DEBUG"):
        status, said = d.act(n, "address", email="right@example.com", reason="TYPING_ERROR")
        assert d.act(n, "address", "request-2", email="no address")[0] == 422
    assert status == 200
    text = json.dumps(said) + caplog.text + Path(w.folder, "audit_log.jsonl").read_text() + repr(w.events)
    assert "right@example.com" not in text
    run(w, desk, times=2)
    assert mails(w, "report_is_ready")[-1]["to"] == "right@example.com" and len(tokens(w)) == 2


# ---- form
@pytest.mark.parametrize(
    "change",
    [
        {"act": "refund"},
        {"act": None},
        {"move": "7"},
        {"move": None},
        {"more": 1},
        {"request_id": None},
        {"request_id": "a b"},
        {"request_id": 7},
        {"reason": "private words of his"},
        {"sha256": 5},
        {"hold": 1},
        {"email": "x@example.com"},
    ],
)
def test_a_request_with_a_wrong_form_changes_nothing(w, change):
    desk, job = at(w, "RELEASE")
    d, n = Desk(desk), sow_number(job)
    body = {**d.order(n)["acts"]["release"], "request_id": "request-1", **change}
    size = len(desk.log)
    status, said = d.json("POST", f"/orders/{n}/acts", body)
    assert status in (409, 422) and said["said"].endswith(".") and len(desk.log) == size


@pytest.mark.parametrize("raw", [b"", b"[]", b"null", b"{", b"\xff", b'{"a":' * 5000, b" " * 70_000])
def test_a_body_that_is_none(w, raw):
    desk, job = at(w, "RELEASE")
    for path in (f"/orders/{sow_number(job)}/acts", "/orders"):
        status, said = Desk(desk).json("POST", path, raw=raw)
        assert status in (413, 422) and said["ok"] is False


@pytest.mark.parametrize(
    "method, path, status",
    [
        ("GET", "/orders/AJ-000000000000", 404),
        ("GET", "/orders/x", 404),
        ("GET", "/nothing", 404),
        ("DELETE", "/orders", 405),
        ("GET", "/orders/AJ-000000000000/acts", 405),
        ("POST", "/orders/AJ-000000000000/report", 405),
    ],
)
def test_a_wrong_path_or_method(w, method, path, status):
    desk = w.desk()
    got, _, _ = Desk(desk).ask(method, path)
    assert got == status


def test_an_order_is_taken_once_and_a_refused_one_says_why(w):
    d = Desk(w.desk())
    status, said = d.json("POST", "/orders", order())
    assert status == 200 and said["order"].startswith("AJ-")
    assert d.json("POST", "/orders", order())[1]["order"] == said["order"] and len(d.desk.book.jobs) == 1
    status, no = d.json("POST", "/orders", order("order-0002"))
    assert status == 409 and "open order" in no["said"]
    assert d.json("POST", f"/orders/{said['order']}/cancel", {})[0] == 200
    d.desk.tick()
    assert next(iter(d.desk.book.jobs.values())).cancelled


def test_every_state_and_every_act_has_words_for_him():
    import states as st

    assert set(plain_words.STATES) == {*st.STATES, *st.ENDS}
    assert set(plain_words.DONE) == {"stop", "stop_paid", "continue", "release", "reject", "seen", "address"}
    for text in [*plain_words.STATES.values(), *plain_words.DONE.values(), plain_words.NOT_SURE]:
        assert "_" not in text and not any(word.isupper() and len(word) > 3 for word in text.split())


# ---- the tool
@pytest.fixture
def cli(monkeypatch, capsys):
    """The tool, with its web call replaced by a call of the routes."""

    def go(d, *words, answers=()):
        asked = iter(answers)

        def call(method, path, body):
            status, _, said = d.ask(method, path, body)
            return status, said

        monkeypatch.setattr("builtins.input", lambda text="": print(text) or next(asked))
        code = tool.main(list(words), call=call)
        return code, capsys.readouterr().out

    return go


def test_the_tool_lists_reads_releases_and_asks_before_it_does_anything(w, cli, tmp_path):
    desk, job = at(w, "RELEASE")
    run(w, desk)
    d, n = Desk(desk), sow_number(job)
    code, text = cli(d, "list")
    assert code == 0 and n in text and "ready for you to check" in text
    out = tmp_path / "r.html"
    code, text = cli(d, "report", n, "--out", str(out))
    assert code == 0 and out.read_bytes() == desk.near.files.get(job, "report", desk.book.jobs[job].report_sha)
    size = len(desk.log)
    assert cli(d, "release", n, answers=["no"])[0] == 1 and len(desk.log) == size
    code, text = cli(d, "release", n, answers=["yes"])
    assert code == 0 and "gets it" in text and desk.book.jobs[job].act.what == "release"
    code, text = cli(d, "release", n, answers=["yes"])
    assert code == 1 and "not possible" in text


def test_the_tool_tries_a_lost_answer_again_with_the_same_id(w, monkeypatch, capsys):
    desk, job = at(w, "RELEASE")
    d, n, sent = Desk(desk), sow_number(job), []

    def call(method, path, body):
        status, _, said = d.ask(method, path, body)
        if method == "POST":
            sent.append(body["request_id"])
            if len(sent) < 3:
                raise tool.NoAnswer("no answer")
        return status, said

    monkeypatch.setattr("builtins.input", lambda text="": "yes")
    monkeypatch.setattr(tool, "PAUSE_S", 0)
    assert tool.main(["stop", n, "client", "asked"], call=call) == 0
    acts = [r["data"] for r in desk.log.records if r["kind"] == "act"]
    assert len(sent) == 3 and len(set(sent)) == 1 and len(acts) == 1 and acts[0]["reason"] == "CLIENT_ASKED"


def test_the_tool_takes_no_token_on_its_command_line_and_says_what_is_missing(monkeypatch, capsys):
    for name in ("AUDIT_DESK_URL", "AUDIT_SERVICE_TOKEN", "AUDIT_ANDRE_APPROVAL_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert tool.main(["list"]) == 2
    text = capsys.readouterr().out
    assert "AUDIT_DESK_URL" in text and "AUDIT_ANDRE_APPROVAL_TOKEN" in text
    with pytest.raises(SystemExit):
        tool.main(["list", "--token", "x"])


def test_the_report_is_shown_in_a_page_that_can_do_nothing(w):
    assert b"<script" not in page("x")
    desk, job = at(w, "RELEASE")
    _, head, _ = Desk(desk).ask("GET", f"/orders/{sow_number(job)}/report")
    assert head["cache-control"] == "no-store" and head["referrer-policy"] == "no-referrer"


def test_a_request_repeated_after_a_later_act_still_says_that_it_was_done(w):
    desk, job = at(w, "RELEASE")
    d, n = Desk(desk), sow_number(job)
    first = {**d.order(n)["acts"]["address"], "request_id": "request-1", "email": "right@example.com"}
    assert d.json("POST", f"/orders/{n}/acts", first)[1]["again"] is False
    assert d.act(n, "stop", "request-2")[0] == 200
    size = len(desk.log)
    status, said = d.json("POST", f"/orders/{n}/acts", first)
    assert status == 200 and said["again"] is True and len(desk.log) == size


def test_a_report_can_be_rejected_twice_and_then_it_is_not_offered(w):
    desk, job = at(w, "RELEASE")
    d, n = Desk(desk), sow_number(job)
    for i in range(2):
        assert d.act(n, "reject", f"request-{i}")[0] == 200
        desk.tick()
        w.walk(desk, job, to="RELEASE")
        run(w, desk)
    assert desk.book.jobs[job].rejects == 2 and set(d.order(n)["acts"]) == {"stop", "address", "release"}


def test_a_body_that_is_too_long_is_not_read_to_its_end(w):
    desk, job = at(w, "RELEASE")
    app, sent, out = AndreDesk(desk, SERVICE), [], []

    async def receive():
        sent.append(1)
        return {"type": "http.request", "body": b" " * 10_000, "more_body": len(sent) < 1000}

    async def send(message):
        out.append(message)

    headers = [(b"authorization", f"Bearer {SERVICE}".encode()), (b"x-andre-approval-token", ANDRE.encode())]
    path = f"/audit/v1/andre/orders/{sow_number(job)}/acts"
    asyncio.run(app({"type": "http", "method": "POST", "path": path, "headers": headers}, receive, send))
    assert out[0]["status"] == 413 and len(sent) == 7


# ---- wrong tokens
@pytest.fixture
def d(w):
    desk, _ = at(w, "RELEASE")
    d = Desk(desk)
    d.now = 1000.0
    d.app.wrong = WrongTokens(lambda: d.now)
    return d


def guess(d, n, **how):
    return [d.ask("GET", "/orders", **({"token": "x" * 40} | how))[0] for _ in range(n)]


def test_after_ten_wrong_tokens_an_address_waits_also_with_the_right_ones(d, caplog):
    caplog.set_level("INFO")
    assert guess(d, 9) == [403] * 9 and d.ask("GET", "/orders")[0] == 200  # nine are a bad day
    assert guess(d, 1, service="y" * 40) == [401]
    status, head, body = d.ask("GET", "/orders")
    said = json.loads(body)
    assert (status, head["retry-after"], said["code"]) == (429, "900", "TOO_MANY_WRONG_TOKENS")
    assert "Wait 15 minutes" in said["said"] and "orders" not in said
    d.now += 899.5
    assert "Wait one minute," in d.json("GET", "/orders")[1]["said"]
    d.now += 0.5
    assert guess(d, 9) == [403] * 9 and d.ask("GET", "/orders")[0] == 200
    text = caplog.text
    assert text.count("too many wrong tokens") == 1 and "10.0.0.1" not in text and "xxxx" not in text


def test_somebody_elses_guesses_do_not_lock_andre_out(d):
    assert guess(d, 30, peer="10.0.0.9")[-1] == 429
    assert guess(d, 30, peer=None)[-1] == 429
    assert d.ask("GET", "/orders")[0] == 200


def test_old_wrong_tokens_do_not_add_up(d):
    for _ in range(5):
        assert guess(d, 9) == [403] * 9
        d.now += 900
    assert d.ask("GET", "/orders")[0] == 200
    assert guess(d, 12)[-2:] == [429, 429]  # and a new row of them counts from its own beginning


def test_the_list_of_addresses_does_not_grow_without_end(d):
    for k in range(ADDRESSES + 50):
        d.app.wrong.wrong(f"10.1.{k // 250}.{k % 250}")
    assert len(d.app.wrong._seen) == ADDRESSES


def test_an_act_from_a_waiting_address_does_nothing(d):
    number = d.json("GET", "/orders")[1]["orders"][0]["order"]
    body = {**d.order(number)["acts"]["stop"], "request_id": "request-9"}
    guess(d, 10)
    records = len(d.desk.log.records)
    assert d.ask("POST", f"/orders/{number}/acts", body)[0] == 429 and len(d.desk.log.records) == records


def test_the_tool_says_how_long_to_wait(d, capsys):
    guess(d, 10)

    def call(method, path, body):
        status, _, raw = d.ask(method, path, body)
        return status, raw

    assert tool.main(["list"], call) == 1 and "Wait 15 minutes" in capsys.readouterr().out
