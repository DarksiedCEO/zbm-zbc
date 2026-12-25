"""The real ledger client against ledger-rust's answers (tests/ledger_program.py; devtools/live_run.py compares that
program with the real binary)."""

import json
from datetime import timedelta

import httpx
import pytest
from errors import BrokenLog
from ledger import LedgerRefused, LedgerSilent
from ledger_program import QUESTIONS, TOKEN, LedgerProgram, comparable, event
from net import Net
from net_ledger import HttpLedger
from ports import Silent
from standins import World, order
from test_03_walks import STRAIGHT


@pytest.fixture
def program():
    return LedgerProgram()


def client(program, token=TOKEN):
    return HttpLedger("http://ledger.example:8090", token, program.transport())


ARGS = ("aj-log.q.1", "log_anchor", "log:q", "a" * 64, "format #1")


def test_a_new_record_brings_the_ledgers_time_and_a_repeated_one_does_not(program):
    ledger = client(program)
    at = ledger.record(*ARGS)
    assert abs(at - program.now()) < timedelta(seconds=5) and at.tzinfo is not None
    assert ledger.record(*ARGS) is None and len(program.entries) == 1
    assert {k: program.entries[0][k] for k in event()} == event()


def test_another_record_under_the_same_id_is_the_only_refusal(program):
    ledger = client(program)
    ledger.record(*ARGS)
    with pytest.raises(LedgerRefused):
        ledger.record(*ARGS[:3], "b" * 64, ARGS[4])


@pytest.mark.parametrize("status", [400, 401, 403, 404, 408, 413, 429])
def test_a_wrong_setting_is_silence_with_a_word_and_never_breaks_the_log(status):
    answer = httpx.MockTransport(lambda req: httpx.Response(status, json={"error": "no"}))
    ledger = HttpLedger("http://ledger.example", TOKEN, answer)
    with pytest.raises(LedgerSilent):
        ledger.record(*ARGS)
    assert ledger.why == f"LEDGER_ANSWERS_{status}"
    with pytest.raises(LedgerSilent):
        ledger.entries()


BAD = {
    "500": httpx.Response(500, json={"error": "failed to persist event"}),
    "503": httpx.Response(503, json={"error": "ledger-rust is at its connection limit; retry shortly"}),
    "redirect": httpx.Response(307, headers={"location": "http://elsewhere.example"}),
    "no json": httpx.Response(201, content=b"<html>"),
    "a list": httpx.Response(201, json=[]),
    "another event": httpx.Response(201, json={**event(event_id="other"), "recorded_at": "2027-01-01T00:00:00Z"}),
    "no time": httpx.Response(201, json=event()),
    "a time without a zone": httpx.Response(201, json={**event(), "recorded_at": "2027-01-01T00:00:00"}),
    "too long": httpx.Response(201, content=b" " * (2 * 1024 * 1024)),
}


@pytest.mark.parametrize("bad", BAD)
def test_an_answer_that_is_none(bad):
    with pytest.raises(LedgerSilent):
        HttpLedger("http://ledger.example", TOKEN, httpx.MockTransport(lambda req: BAD[bad])).record(*ARGS)


@pytest.mark.parametrize("exc", [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError])
def test_no_connection_and_no_answer(exc):
    def fail(req):
        raise exc("http://ledger.example with a private word")

    with pytest.raises(LedgerSilent) as e:
        HttpLedger("http://ledger.example", TOKEN, httpx.MockTransport(fail)).record(*ARGS)
    assert "private" not in repr(e.value) and e.value.__cause__ is None


def test_all_pages_are_read_and_only_anchors(program, monkeypatch):
    monkeypatch.setattr("net_ledger.PAGE", 3)
    ledger = client(program)
    for i in range(8):
        ledger.record(f"aj-log.q.{i}", "log_anchor", "log:q", "a" * 64, "x")
        ledger.record(f"aj.aj-1.{i}", "audit_job_moved", "aj-1", "a" * 64, "x")
    assert [e["event_id"] for e in ledger.entries()] == [f"aj-log.q.{i}" for i in range(8)]


def test_a_page_that_goes_round_in_a_circle_is_no_answer(program, monkeypatch):
    monkeypatch.setattr("net_ledger.PAGE", 1)
    client(program).record(*ARGS)
    same = httpx.MockTransport(lambda req: httpx.Response(200, json=program.entries[:1]))
    with pytest.raises(LedgerSilent):
        HttpLedger("http://ledger.example", TOKEN, same).entries()


def test_the_program_answers_every_question_of_the_live_run():
    """The answers written down here are what devtools/live_run.py also wants from the real binary."""
    p = LedgerProgram()
    got = []
    for method, path, headers, body in QUESTIONS:
        r = p(httpx.Request(method, "http://x" + path, headers=headers, content=json.dumps(body) if body else None))
        got.append(comparable(r.status_code, r.json()))
    assert [s for s, _ in got] == [
        201,
        200,
        409,
        201,
        201,
        401,
        401,
        403,
        *[400] * 6,
        *[200] * 5,
        403,
        *[400] * 3,
        401,
        404,
    ]
    assert [len(b) for s, b in got if s == 200 and isinstance(b, list)] == [2, 1, 1, 0, 3]


class HttpWorld(World):
    """The whole job on the real client."""

    def __init__(self, folder):
        super().__init__(folder)
        self.program = LedgerProgram(lambda: self.clock.true)

    def ledger(self):
        return client(self.program)


def test_the_whole_job_over_the_real_client_with_restarts_and_lost_answers(tmp_path):
    w = HttpWorld(tmp_path / "data")
    desk = w.desk()
    job = desk.take(order())
    for n in range(400):
        if desk.book.jobs[job].at_rest:
            break
        if n % 7 == 3:
            w.program.lose = 1
        if n % 11 == 5:
            desk.close()
            desk = w.desk()
        desk.tick()
        w.people(desk, job)
        w.clock.advance(hours=1 if desk.book.jobs[job].state != "DELIVERED" else 24 * 20)
    assert w.states_of(desk, job) == STRAIGHT and desk.book.jobs[job].at_rest
    anchors = [e for e in w.program.entries if e["event_type"] == "log_anchor"]
    assert len(anchors) == len(desk.log)
    desk.close()
    w.program.entries.pop()
    with pytest.raises(BrokenLog):
        w.desk()


def test_a_refused_token_shows_in_health_and_heals(tmp_path):
    w = HttpWorld(tmp_path / "data")
    w.ledger = lambda: client(w.program, "x" * 40)
    desk = w.desk()
    desk.tick()
    assert desk.health()["ok"] is False and desk.health()["ledger"] == "LEDGER_ANSWERS_401"


# ---- net.py
def test_the_limit_counts_for_the_whole_answer():
    import time

    class Drip(httpx.SyncByteStream):
        def __iter__(self):
            while True:
                time.sleep(0.02)
                yield b"x"

    net = Net("http://x.example", {}, httpx.MockTransport(lambda req: httpx.Response(200, stream=Drip())))
    began = time.monotonic()
    with pytest.raises(Silent):
        net.ask("GET", "/", limit=0.2)
    assert time.monotonic() - began < 2


@pytest.mark.parametrize("url,headers", [("ftp://x", {}), ("", {}), ("http://x", {"Authorization": ""})])
def test_a_wrong_setting_refuses_the_start(url, headers):
    with pytest.raises(ValueError):
        Net(url, headers)


def test_the_connection_has_a_time_limit_of_its_own_and_each_question_sets_its_own():
    seen = []

    def answer(req):
        seen.append(req.extensions["timeout"])
        return httpx.Response(200, json={})

    net = Net("http://ledger.example", {}, httpx.MockTransport(answer))
    assert net._client.timeout == httpx.Timeout(10.0)
    net.ask("GET", "/x", limit=3.0)
    assert set(seen[0].values()) == {3.0}


def test_no_proxy_of_the_environment_sees_a_neighbours_token(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(name, "http://proxy.example:3128")
    assert Net("http://ledger.example", {})._client._mounts == {}


def test_the_time_is_read_without_a_record(program):
    ledger = client(program)
    ledger.record(*ARGS)
    assert abs(ledger.time() - program.now()) < timedelta(seconds=5) and len(program.entries) == 1
    program.says_time = False
    assert ledger.time() is None


def test_a_refused_token_or_a_date_that_is_none_is_not_a_time(program):
    with pytest.raises(LedgerSilent):
        client(program, token="x" * 40).time()
    for word in ("", "yesterday", "Thu, 99 Dec 2026 00:00:00 GMT", "Thu, 24 Dec 2026 00:00:00"):
        said = httpx.MockTransport(lambda req, word=word: httpx.Response(200, json=[], headers={"Date": word}))
        assert HttpLedger("http://ledger.example", TOKEN, said).time() is None


@pytest.mark.parametrize("token", ["", " "])
def test_an_empty_token_refuses_the_start(token):
    with pytest.raises(ValueError, match="empty"):
        HttpLedger("http://ledger.example", token)
