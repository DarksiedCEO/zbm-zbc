"""A finished crawl reaches seo-py once: through crashes, lost answers and restarts on both sides.

Each test runs against the stand-in, and against the real program where there is one (seo_rig.program_source)."""

import gzip
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout

import pytest

import seo_rig
from arachne import __main__ as cli
from arachne import retention, sender
from arachne.reader import Reader
from arachne.record import Recorder
from arachne.sender import Sender
from arachne.seo_client import SeoClient
from test_engine import prose, small_site
from test_evidence import Ledger

ENV = {"ARACHNE_SEO_TOKEN": seo_rig.TOKEN, "ARACHNE_SEO_CALLER_TOKEN": seo_rig.AGENT}
CONSENT = {"site": "shop.test", "reference": "test-1", "recorded_at": "2026-01-01T00:00:00Z"}
BASIS = CONSENT | {"listed_by": "test", "terms_read_at": "2026-01-01T00:00:00Z"}


@pytest.fixture(params=["stand-in", *(["program"] if seo_rig.program_source() else [])])
def seo(request, tmp_path):
    s = (seo_rig.StandIn if request.param == "stand-in" else seo_rig.Program)(tmp_path / "seo")
    yield s
    s.close()


@pytest.fixture
def wire(seo):
    w = seo_rig.Wire(seo)
    yield w
    w.close()


@pytest.fixture
def send(rig, wire, tmp_path, monkeypatch):
    """``send(crawl)``: the crawl's line after one go. ``send.sender``, ``send.told()``."""
    monkeypatch.setattr(sender, "PIECE", 400)
    s = Sender(tmp_path / "data", SeoClient.from_env(wire.url, ENV), rig.control)

    def go(crawl):
        s.queue(rig.store)
        return dict(s.send(rig.store, crawl))
    go.sender, go.told = s, lambda: [n["code"] for n in rig.store.all("SELECT code FROM notice ORDER BY at")]
    return go


def crawled(rig, site, n=6, **config):
    small_site(site, n)
    return rig.go(**config)[0]


def until_received(send, crawl, goes=8):
    for _ in range(goes):
        if (row := send(crawl))["state"] == "RECEIVED":
            return row
    raise AssertionError(row)


def received(wire):
    return [u for u in wire.uploads() if u["status"] == "received"]


def test_a_crawl_arrives_whole_and_only_once(rig, site, send, wire, tmp_path):
    crawl = crawled(rig, site)
    row = send(crawl)
    up, = wire.uploads()
    assert (row["state"], row["upload"], row["check_id"]) == ("RECEIVED", up["upload_id"], up["received"]["check_id"])
    reader = Reader(tmp_path / "data", "acme")
    records = reader.summary(crawl)["records"]
    reader.close()
    assert up["crawl_id"] == crawl and up["next_seq"] - 1 == row["pieces"] > 3
    assert [up["received"][k] for k in ("links", "robots")] == [records["links"], records["robots"]]
    seen = list(wire.seen)
    assert send.sender.step(rig.store) is False and wire.seen == seen, "nothing is left to do"
    assert rig.store.one("SELECT count(*) FROM parcel")[0] == 0 and row["summary"] is None, "no second copy stays"


@pytest.mark.parametrize("fault, nth", [("piece packed", 2), ("packed", 1), ("open answered", 1), ("opened", 1),
                                        ("piece sent", 1), ("piece sent", 3), ("finished", 1), ("told", 1)])
def test_a_sender_that_is_killed_anywhere_sends_the_crawl_once(rig, site, send, wire, tmp_path, fault, nth):
    crawl = crawled(rig, site)
    rig.close()
    run = [sys.executable, "-B", seo_rig.__file__, str(tmp_path / "data"), wire.url, crawl]
    env = {"PATH": os.environ["PATH"], **ENV}
    dead = subprocess.run([*run, fault, str(nth)], env=env, capture_output=True, text=True)
    assert dead.returncode == -9, dead.stderr
    again = subprocess.run([*run, "none", "1"], env=env, capture_output=True, text=True)
    assert again.stdout.strip() == "RECEIVED", again.stderr
    up, = wire.uploads()
    assert up["status"] == "received"


@pytest.mark.parametrize("fault", ["lost", "unheard"])
@pytest.mark.parametrize("step, nth", [("look", 1), ("open", 1), ("pieces", 1), ("pieces", 3), ("finish", 1)])
def test_a_request_or_an_answer_that_is_lost(rig, site, send, wire, fault, step, nth):
    crawl = crawled(rig, site)
    wire.broken = lambda s, n: fault if (s, n) == (step, nth) else None
    first = send(crawl)
    assert (first["state"], first["code"]) == ("WAITING", "NO_ANSWER") and first["next_at"] > rig.store.clock() + 50
    until_received(send, crawl)
    assert len(wire.uploads()) == 1 and send.told() == []


def test_a_busy_judge_gets_the_same_request_again_a_minute_later(rig, site, send, wire):
    crawl = crawled(rig, site)
    wire.broken = lambda s, n: (503, "CRAWL_JUDGE_BUSY") if s == "finish" and n <= 2 else None
    first = send(crawl)
    assert first["code"] == "CRAWL_JUDGE_BUSY" and 55 < first["next_at"] - rig.store.clock() <= 60
    assert send.sender.step(rig.store) is False, "not before the minute is over"
    pieces = wire.seen.count("pieces")
    until_received(send, crawl)
    assert wire.seen.count("pieces") == pieces and wire.seen.count("finish") == 3 and len(wire.uploads()) == 1


def test_a_seo_service_that_restarts_gets_all_of_it_again(rig, site, seo, send, wire):
    crawl = crawled(rig, site)
    wire.broken = lambda s, n: "lost" if s == "pieces" and n > 3 else None
    send(crawl)
    seo.restart()
    wire.broken = lambda s, n: None
    row = until_received(send, crawl)
    assert [u["status"] for u in wire.uploads()] == ["interrupted", "received"] and row["attempt"] == 2


@pytest.mark.parametrize("step", ["open", "pieces", "finish"])
def test_a_ledger_that_is_away_costs_a_try_and_not_the_crawl(rig, site, seo, send, wire, step):
    crawl = crawled(rig, site)

    def fall(s, n):
        seo.down = seo.down or (s == step and n == 1)
    wire.broken = fall
    first = send(crawl)
    assert (first["state"], first["code"]) == ("WAITING", "LEDGER_UNAVAILABLE")
    wire.broken, seo.down = lambda s, n: None, False
    until_received(send, crawl)
    assert len(received(wire)) == 1 and send.told() == []


def test_a_refusal_ends_it_and_is_told_once_in_plain_words(rig, site, send, wire, capsys):
    crawl = crawled(rig, site)
    wire.broken = lambda s, n: (409, "CRAWL_TOO_HEAVY") if s == "finish" else None
    row = send(crawl)
    assert (row["state"], row["code"]) == ("REFUSED", "CRAWL_TOO_HEAVY") and send.told() == ["CRAWL_TOO_HEAVY"]
    seen = len(wire.seen)
    assert send.sender.step(rig.store) is False and len(wire.seen) == seen
    said = capsys.readouterr().err
    assert said.count("for Andre") == 1 and "more memory or time to judge" in said and seo_rig.TOKEN not in said
    assert rig.store.one("SELECT count(*) FROM parcel")[0] == 0


def test_the_refusal_is_found_when_its_answer_was_lost(rig, site, seo, send, wire):
    """An upload with a record too few: refused at the end, and the word for it does not arrive."""
    crawl = crawled(rig, site)
    send.sender.queue(rig.store)
    told = json.loads(send.sender.row(rig.store, crawl)["summary"])
    told["records"]["links"] += 1
    send.sender._set(rig.store, crawl, summary=json.dumps(told))
    wire.broken = lambda s, n: "unheard" if s == "finish" else None
    assert send(crawl)["code"] == "NO_ANSWER"
    assert send(crawl)["code"] == "CRAWL_INCOMPLETE_UPLOAD" and send.told() == ["CRAWL_INCOMPLETE_UPLOAD"]


def test_a_site_that_is_not_the_clients_at_the_seo_service_is_refused(rig, site, seo, send):
    crawl = crawled(rig, site)
    if isinstance(seo, seo_rig.StandIn):
        seo.domains = ("else.test",)
    else:
        seo.set_domains("else.test")
    assert send(crawl)["code"] == "DOMAIN_NOT_AUTHORIZED" and send.told() == ["DOMAIN_NOT_AUTHORIZED"]


def test_a_closed_door_keeps_every_crawl_and_is_told_once(rig, site, send, wire):
    first = crawled(rig, site)
    good, send.sender.client = send.sender.client, SeoClient(wire.url, "x" * 40, seo_rig.AGENT)
    assert send(first)["state"] == "WAITING"
    second = crawled(rig, site)
    assert send(second)["code"] == "HTTP_401" and send(first)["code"] == "HTTP_401" and send.told() == ["HTTP_401"]
    send.sender.client = good
    assert send(first)["state"] == send(second)["state"] == "RECEIVED"
    send.sender.client = SeoClient(wire.url, "x" * 40, seo_rig.AGENT)
    send(crawled(rig, site))
    assert send.told() == ["HTTP_401"] * 2, "it had been open in between"


def test_a_clients_crawl_waits_for_the_upload_that_andre_opens(rig, site, seo, send, wire):
    crawl = crawled(rig, site)
    wire.broken = lambda s, n: (403, "ANDRE_APPROVAL_REQUIRED") if s == "open" else None
    assert send(crawl)["code"] == "ANDRE_APPROVAL_REQUIRED" and send.told() == ["ANDRE_APPROVAL_REQUIRED"]
    summary = json.loads(send.sender.row(rig.store, crawl)["summary"])
    his = SeoClient(seo.url, seo_rig.TOKEN, seo_rig.DASHBOARD).post(
        "acme", "", {"request_id": "00000000-0000-4000-8000-000000000001", "summary": summary})
    row = send(crawl)
    assert (row["state"], row["upload"]) == ("RECEIVED", his["upload_id"]) and len(wire.uploads()) == 1


def test_an_upload_that_somebody_else_is_filling_is_left_alone(rig, site, seo, send, wire):
    crawl = crawled(rig, site)
    send.sender.queue(rig.store)
    other = SeoClient(seo.url, seo_rig.TOKEN, seo_rig.DASHBOARD)
    rid = "00000000-0000-4000-8000-00000000000"
    up = other.post("acme", "", {"request_id": rid + "1", "summary": json.loads(
        send.sender.row(rig.store, crawl)["summary"])})["upload_id"]
    other.post("acme", f"/{up}/pieces", {"request_id": rid + "2", "seq": 1, "stream": "pages", "data_b64": "AAAA"})
    assert send(crawl)["code"] == "CRAWL_OPEN" and wire.seen == ["look"]


def test_a_crawl_already_received_is_not_sent_again_by_a_data_directory_that_forgot(rig, site, send, wire):
    crawl = crawled(rig, site)
    check = send(crawl)["check_id"]
    with rig.store.tx() as con:
        con.execute("DELETE FROM delivery")
    assert send(crawl)["check_id"] == check and wire.seen.count("open") == 1 and len(wire.uploads()) == 1


@pytest.mark.parametrize("seo", ["stand-in"], indirect=True)      # the program takes four uploads a day
def test_an_upload_that_always_breaks_off_ends_with_a_word_to_andre(rig, site, seo, send, wire):
    crawl = crawled(rig, site)
    wire.broken = lambda s, n: (503, "STORE_UNAVAILABLE") if s == "finish" and seo.restart() is None else None
    for _ in range(20):
        row = send(crawl)
    assert row["code"] == "INTERRUPTED_TOO_OFTEN" and send.told() == ["INTERRUPTED_TOO_OFTEN"]
    assert len(wire.uploads()) == sender.TRIES


def test_a_seo_service_that_is_silent_for_a_day_is_told_once(rig, site, send, wire, monkeypatch):
    crawl, now = crawled(rig, site), [rig.store.clock()]
    monkeypatch.setattr(rig.store, "clock", lambda: now[0])
    wire.broken = lambda s, n: "lost"
    for _ in range(3):
        assert send(crawl)["code"] == "NO_ANSWER" and send.told() == []
        now[0] += 11 * 3600
    for _ in range(3):
        send(crawl)
        now[0] += 86_400
    assert send.told() == ["NO_ANSWER"]


def test_a_stop_switch_here_holds_it_without_a_word(rig, site, send, wire):
    crawl = crawled(rig, site)
    rig.control.kill("tenant", "acme")
    assert send(crawl)["code"] == "KILLED_HERE" and wire.seen == [] and send.told() == []
    rig.control.lift("tenant", "acme")
    assert send(crawl)["state"] == "RECEIVED"


def test_only_complete_crawls_of_the_clients_own_site_are_sent(rig, site, send):
    small_site(site)
    cut, _ = rig.go(max_pages=3)
    dropped, _ = rig.go(max_urls=4)
    theirs, _ = rig.go(site_basis=BASIS)
    assert [rig.store.crawl(c)["state"] for c in (cut, dropped, theirs)] == ["BUDGET", "COMPLETE", "COMPLETE"]
    send.sender.queue(rig.store)
    assert rig.store.all("SELECT * FROM delivery") == []
    old, _ = rig.go(own_site_consent=CONSENT)
    newest, _ = rig.go(own_site_consent=CONSENT)
    send.sender.queue(rig.store)
    assert [r["crawl"] for r in rig.store.all("SELECT crawl FROM delivery")] == [newest], "not all of the past"
    later = [rig.go(own_site_consent=CONSENT)[0] for _ in range(2)]
    send.sender.queue(rig.store)
    assert {r["crawl"] for r in rig.store.all("SELECT crawl FROM delivery")} == {newest, *later}
    assert sender.why_not(rig.store, cut) == sender.why_not(rig.store, dropped) == "CRAWL_NOT_COMPLETE"
    assert sender.why_not(rig.store, theirs) == "NOT_THE_CLIENTS_SITE"


def test_pages_that_are_deleted_first_take_the_packed_copy_with_them(rig, site, send, monkeypatch):
    crawl, book = crawled(rig, site), Ledger()
    send.sender.queue(rig.store)
    soon = rig.store.clock() + 91 * 86_400
    monkeypatch.setattr(rig.store, "clock", lambda: soon)
    assert retention.purge(rig.store, Recorder(book))
    assert rig.store.one("SELECT count(*) FROM parcel")[0] == 0
    send.sender.recorder = Recorder(book)
    row = send.sender.send(rig.store, crawl)
    assert row["code"] == "PAGES_DELETED" and send.told() == ["PAGES_DELETED"]
    note, = book.of("crawl_not_sent")
    assert note["crawl_id"] == crawl and "deleted before it could be sent" in note["text"]


def test_texts_that_are_dropped_do_not_stay_behind_in_the_packed_copy(rig, site, send):
    first = crawled(rig, site)
    send.sender.queue(rig.store)
    for i in range(2):
        site["/p0"] = "<title>new</title>" + prose(f"new{i}")
        rig.go()
    told, = retention.drop_unseen_texts(rig.store, Recorder(Ledger()), 2)
    assert told["bodies"] > 0 and rig.store.one("SELECT count(*) FROM parcel WHERE crawl=?", first)[0] == 0
    assert send.sender.send(rig.store, first)["code"] == "PAGES_DELETED"


def test_a_word_to_andre_that_the_ledger_did_not_take_is_recorded_later(rig, site, send, wire):
    crawl, book = crawled(rig, site), Ledger()
    send.sender.recorder, book.down = Recorder(book), True
    wire.broken = lambda s, n: (422, "CRAWL_TOO_OLD") if s == "open" else None
    send(crawl)
    assert book.of("crawl_not_sent") == []
    book.down = False
    send.sender.step(rig.store)
    send.sender.step(rig.store)
    assert [n["code"] for n in book.of("crawl_not_sent")] == ["CRAWL_TOO_OLD"]


def test_the_command_sends_goes_on_and_says_how_it_ended(rig, site, wire, tmp_path, monkeypatch):
    crawl = crawled(rig, site)
    cut, _ = rig.go(max_pages=2)
    rig.close()
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)

    def command(crawl, *more):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["send", "--data", str(tmp_path / "data"), "--tenant", "acme", "--crawl", crawl, "--to",
                             wire.url, *more])
        return code, json.loads(out.getvalue().splitlines()[-1])
    assert command(cut) == (3, {"upload_id": None, "status": "refused", "reason": "CRAWL_NOT_COMPLETE",
                                "check_id": None})
    wire.broken = lambda s, n: (403, "DOMAIN_NOT_AUTHORIZED") if s == "open" and n == 1 else \
        (503, "CRAWL_JUDGE_BUSY") if s == "finish" and n == 1 else None
    assert command(crawl)[0] == 3 and command(crawl)[1]["reason"] == "DOMAIN_NOT_AUTHORIZED"
    assert wire.seen.count("open") == 1, "refused for good"
    out = io.StringIO()
    with redirect_stdout(out):
        assert cli.main(["notices", "--data", str(tmp_path / "data"), "--tenant", "acme"]) == 0
    assert [json.loads(x)["code"] for x in out.getvalue().splitlines()] == ["DOMAIN_NOT_AUTHORIZED"]
    code, told = command(crawl, "--again")
    assert (code, told["status"], told["reason"]) == (4, "waiting", "CRAWL_JUDGE_BUSY")
    code, told = command(crawl)
    assert (code, told["status"], told["reason"]) == (0, "received", None) and told["check_id"]
    assert command(crawl, "--again") == (0, told) and len(wire.uploads()) == 1


@pytest.mark.parametrize("address", ["http://seo.example.com", "https://u:p@seo.example.com", "ftp://127.0.0.1",
                                     "http://127.0.0.1:80/?x=1", "http://8.8.8.8", ""])
def test_the_tokens_go_nowhere_in_the_clear(address):
    with pytest.raises(ValueError) as told:
        SeoClient(address, "a" * 40, "b" * 40)
    assert "a" * 40 not in str(told.value)


def test_tokens_that_are_missing_or_the_same_are_refused():
    SeoClient("https://seo.example.com", "a" * 40, "b" * 40)
    SeoClient("http://seo-py.railway.internal:8500", "a" * 40, "b" * 40)
    for pair in (("", ""), ("a" * 40, ""), ("a" * 40, "a" * 40), ("a" * 40, "b" * 31), ("a" * 40, "b" * 39 + "\n")):
        with pytest.raises(ValueError):
            SeoClient("https://seo.example.com", *pair)


def test_a_redirect_is_not_followed_and_nonsense_is_no_answer(rig, site, send, wire, monkeypatch):
    crawl = crawled(rig, site)
    for answer, state, code in (((302, "x"), "WAITING", "HTTP_302"), ((200, "x"), "WAITING", "NO_ANSWER"),
                                ((413, "x"), "REFUSED", "HTTP_413")):
        wire.broken = lambda s, n, answer=answer: answer
        row = send(crawl)
        assert (row["state"], row["code"]) == (state, code)


def test_every_code_has_words_that_say_what_to_do():
    for happened, do in [*sender.WORDS.values(), sender.KILLED, sender.CLOSED, sender.STANDS, sender.OTHER]:
        assert happened.endswith(".") and do.endswith(".") and len(happened + do) < 250
        assert not {"HTTP", "503", "ledger", "gzip"} & set((happened + do).split())


def test_the_same_records_are_the_same_bytes_and_come_out_whole():
    records = [{"n": i, "t": prose(i)} for i in range(40)]
    first, second = (list(sender.pieces(iter(records))) for _ in range(2))
    assert first == second and all(0 < len(p) <= sender.PIECE for p in first)
    assert [json.loads(x) for x in gzip.decompress(b"".join(first)).splitlines()] == records
    assert gzip.decompress(b"".join(sender.pieces([]))) == b""
