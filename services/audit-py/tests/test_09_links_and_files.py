"""Round 2, causes "two truths" and "said, not done" (PLAN-2, parts 2 and 5): the log alone says whether a link is live,
the disk is compared with the log, and a deed is on record only after a look from outside."""

import asyncio
import hashlib
import json
import logging
import shutil
import threading
from datetime import timedelta
from pathlib import Path

import pytest
import report_desk as D
import report_page
from errors import Unavailable
from kept_files import KeptFiles
from standins import World, correct, door, order, page, tap, tokens
from test_03_walks import STRAIGHT, at, mails, run
from test_06_real_parts import PORTAL, RealWorld

SERVICES = Path(__file__).resolve().parents[2]
PIN = "5bef16093d15fbc9274baa59ce26ad9bbfc3ca625886e99a4767eb5bd4da004a"


@pytest.fixture
def w(tmp_path):
    return World(tmp_path / "data")


@pytest.fixture
def real(tmp_path):
    w = RealWorld(tmp_path / "data")
    yield w
    w.close()


def delivered(w):
    desk, job = at(w, "DELIVERED")
    return desk, job, tokens(w)[-1]


# ---- a link is what the log says
def test_who_ends_a_link_and_it_ends_at_once(w):
    desk, job = at(w, "DELIVERY")
    w.faults["mail.send"] = ["lost"]
    desk.tick()
    token = tokens(w)[0]
    assert door(desk, token) == "live" and door(desk, "x" * 66) == "unknown"
    assert door(desk, desk.links.mint()) == "unknown"
    tap(desk, "stop", job, desk.book.jobs[job].n)
    assert door(desk, token) == "ended"  # before any look


def test_a30_a_stop_on_record_closes_the_link_also_when_nothing_can_be_written_any_more(w):
    desk, job = at(w, "DELIVERY")
    w.always["mail.send"] = "lost"
    desk.tick()
    token = tokens(w)[0]
    tap(desk, "stop", job, desk.book.jobs[job].n)
    w.always["ledger.record"] = "silent"
    for _ in range(48):
        desk.tick()
        w.clock.advance(hours=1)
        assert door(desk, token) == "ended"


@pytest.mark.parametrize("jump", [timedelta(days=365), timedelta(days=91), timedelta(days=-2)])
def test_a2_a22_a29_a_clock_jump_during_an_opening_ends_no_link(w, jump):
    desk, job, token = delivered(w)
    w.clock.at += jump
    assert door(desk, token) == "not now"
    desk.tick()
    w.clock.at = w.clock.true
    assert door(desk, token) == "live"
    desk.close()
    desk = w.desk()
    assert door(desk, token) == "live"
    other = desk.take(order("order-0002", client="shop-2"))
    w.walk(desk, other, to="DELIVERED")  # and every other job can still be delivered
    assert len(mails(w, "report_is_ready")) == 2


def test_g2_after_a_restart_with_a_silent_ledger_the_link_is_not_now_never_ended(w):
    desk, job, token = delivered(w)
    desk.close()
    w.always["ledger.record"] = "silent"
    desk = w.desk()
    assert door(desk, token) == "not now" and desk.health()["ok"] is False
    w.always.clear()
    desk.tick()
    assert door(desk, token) == "live"


def test_a_log_that_is_found_broken_or_not_checked_serves_nothing(w):
    desk, job, token = delivered(w)
    desk.journal.checked = False  # the time alone is still sure
    assert door(desk, token) == "not now"
    desk.journal.checked, desk.journal.broken = True, "THE_LEDGER_KNOWS_MORE_THAN_THIS_DISK"
    assert door(desk, token) == "not now"


def test_at_its_time_a_link_is_not_served_and_then_ends_by_a_record(w):
    desk, job, token = delivered(w)
    end = desk.book.jobs[job].link.expires_at
    w.clock.advance(seconds=(end - w.clock.now()).total_seconds())
    assert door(desk, token) == "not now"
    w.connected["shop-1"] = False
    run(w, desk, times=30)
    assert door(desk, token) == "ended" and desk.book.jobs[job].state == "DELIVERED"  # the files stay longer


def test_the_first_opening_is_recorded_once_and_a_silent_ledger_does_not_close_the_door(w):
    desk, job, token = delivered(w)
    w.always["ledger.record"] = "silent"
    assert isinstance(desk.links.open(token), tuple)
    desk.tick()
    w.always.clear()
    for _ in range(3):
        desk.links.open(token)
        desk.tick()
    assert [r["kind"] for r in desk.log.records].count("link_opened") == 1 and desk.book.jobs[job].link.opened


def test_the_log_and_the_ledger_never_hold_a_token(w):
    desk, job, token = delivered(w)
    text = Path(w.folder, "audit_log.jsonl").read_text() + repr(w.events)
    assert token not in text and hashlib.sha256(token.encode()).hexdigest() in text


# ---- A3, A23: nothing else to restore
def test_a3_a_backup_of_everything_but_the_log_opens_nothing(real, tmp_path):
    desk, job = at(real, "DELIVERY")
    real.always["mail.send"] = "lost"
    desk.tick()
    token = tokens(real)[0]
    assert real.open(token)[0] == 200
    shutil.copytree(Path(real.folder, "jobs"), tmp_path / "old")
    real.take_back(real.invoice(desk, job), "charged_back")
    real.clock.advance(hours=2)
    desk.tick()
    real.close()
    shutil.rmtree(Path(real.folder, "jobs"))
    shutil.copytree(tmp_path / "old", Path(real.folder, "jobs"))
    real.desk()
    assert real.open(token) == (404, b'{"final": true}')
    assert not Path(real.folder, "links").exists()


# ---- A8, A18, A34: files
def test_a8_files_of_a_wiped_job_that_come_back_are_gone_after_the_next_start(real, tmp_path):
    desk, job = at(real, "RELEASE")
    shutil.copytree(Path(real.folder, "jobs", job), tmp_path / "old")
    real.walk(desk, job)
    real.close()
    shutil.copytree(tmp_path / "old", Path(real.folder, "jobs", job))
    desk = real.desk()
    desk.tick()
    assert not Path(real.folder, "jobs", job).exists() and "WIPED_FILES_CAME_BACK" in desk.book.desk_alerts


@pytest.mark.parametrize("which", range(0, 12, 2))
def test_a18_wiped_is_written_only_when_nothing_is_left(real, monkeypatch, which):
    """One unlink fails once. The job is not "wiped" while a file is there, also under a temporary name."""
    import os

    desk, job = at(real, "DELIVERED")
    unlink, seen = os.unlink, []

    def once(path, *a, **k):
        if len(str(path)) == 64:
            seen.append(path)
            if len(seen) == which + 1:
                raise OSError(5, "input/output error")
        return unlink(path, *a, **k)

    monkeypatch.setattr(os, "unlink", once)
    kinds = []
    for _ in range(60):
        desk.tick()
        real.people(desk, job)
        left = [p for p in Path(real.folder, "jobs").rglob("*") if p.is_file()]
        kinds.append((desk.book.jobs[job].wiped, bool(left)))
        real.clock.advance(days=5)
    assert (True, True) not in kinds and kinds[-1] == (True, False)


def test_a34_an_order_that_was_kept_and_then_not_taken_is_gone_after_an_hour(w):
    desk = w.desk()
    write = desk.log.write_pending

    def full(line):
        from store import StoreWriteError

        raise StoreWriteError("no space left")

    desk.log.write_pending = full
    with pytest.raises(Unavailable):
        desk.take(order())
    desk.log.write_pending = write
    assert w.kept
    run(w, desk, times=1)
    assert w.kept
    run(w, desk, times=2)
    assert w.kept == {}
    assert desk.take(order()) and w.kept  # and the order can come again


def test_the_tidying_never_touches_a_job_that_is_not_wiped(w):
    desk, job = at(w, "RELEASE")
    before = dict(w.kept)
    run(w, desk, times=30)
    assert w.kept == before


# ---- done means looked at
def test_a13_a32_a_link_that_ended_before_its_mail_gets_a_new_one(w):
    """Money in dispute for 91 days, the notice not yet accepted, then all is well again."""
    desk, job = at(w, "DELIVERY")
    w.faults["mail.send"] = ["silent"]
    desk.tick()
    first = desk.book.jobs[job].link.token_sha256
    w.invoice(desk, job)["dispute"] = "open"
    run(w, desk, minutes=60 * 24, times=91)
    w.invoice(desk, job)["dispute"] = "won"
    w.walk(desk, job, to="DELIVERED")
    (mail,) = mails(w, "report_is_ready")
    assert door(desk, mail["token"]) == "live" and desk.book.jobs[job].link.token_sha256 != first


def test_the_mail_is_sent_only_when_its_own_link_opens(w):
    desk, job = at(w, "DELIVERY")
    files, get = desk.near.files, desk.near.files.get
    files.get = lambda j, kind, sha: b"other bytes" if kind == "report" else get(j, kind, sha)
    run(w, desk, times=2)
    assert mails(w, "report_is_ready") == [] and desk.book.jobs[job].hold_detail == "PAGE_NOT_SHOWABLE"
    files.get = get
    tap(desk, "continue", job, desk.book.jobs[job].n)
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


BAD = {
    "script": page("x").replace(b"<main>", b"<main><script>1</script>"),
    "image": page("x").replace(b"<main>", b'<main><img src="https://example.com/x">'),
    "two styles": page("x").replace(b"</head>", b"<style>p{}</style></head>"),
    "refresh": page("x").replace(b"</head>", b'<meta http-equiv="refresh" content="0"></head>'),
    "refresh behind a name": page("x").replace(
        b"</head>", b'<meta http-equiv="refresh" content="0" name=\'http-equiv="Content-Security-Policy"\'></head>'
    ),
    "refresh behind a bracket": page("x").replace(b"</head>", b'<meta name=">" http-equiv="refresh" content="0"></head>'),
    "no page": b"%PDF-1.7",
    "empty": b"",
    "too large": page("x" * report_page.MAX_REPORT),
}


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("product", ["store_audit", "site_audit"])
def test_a21_a_page_the_portal_would_refuse_never_becomes_a_report(w, product, bad):
    desk, job = at(w, "DOCUMENT", product)
    plug = desk.near.audits[product]
    good, plug.document = plug.document, lambda client, result: BAD[bad]
    run(w, desk, times=2)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail, j.report_sha) == ("DOCUMENT", "REPORT_REFUSED", "PAGE_NOT_SHOWABLE", None)
    plug.document = good
    tap(desk, "continue", job, j.n)
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT


def test_a_real_report_of_detection_is_a_page_we_deliver():
    real = (SERVICES / "client-portal-py" / "tests" / "fixtures" / "report.html").read_bytes()
    report_page.check(real, hashlib.sha256(real).hexdigest())


def test_the_page_check_is_the_file_the_portal_holds():
    """G6: the pin fails when one of the two is changed, and also when both are."""
    bodies = [(SERVICES / s / "src" / "report_page.py").read_bytes() for s in ("audit-py", "client-portal-py")]
    assert [hashlib.sha256(b).hexdigest() for b in bodies] == [PIN, PIN]


def test_link_tag_is_the_file_legal_and_the_portal_hold():
    held = {(SERVICES / s / "src" / "link_tag.py").read_bytes() for s in ("audit-py", "legal-py", "client-portal-py")}
    assert len(held) == 1


# ---- the portal's one route
def ask(app, body=None, *, auth=f"Bearer {PORTAL}", method="POST", path=D.PATH, raw=None, hang=False):
    sent = []
    first = raw if raw is not None else json.dumps(body).encode()
    msgs = [{"type": "http.request", "body": first, "more_body": hang}]

    async def receive():
        if msgs:
            return msgs.pop(0)
        await asyncio.sleep(3600)

    async def send(m):
        sent.append(m)

    headers = [(b"authorization", auth.encode("latin-1"))] if auth is not None else []
    asyncio.run(app({"type": "http", "method": method, "path": path, "headers": headers}, receive, send))
    return sent[0]["status"], dict(sent[0]["headers"]), sent[1]["body"]


def test_the_route_hands_out_the_exact_report(real):
    desk, job, token = delivered(real)
    j, app = desk.book.jobs[job], real.office.portal
    status, headers, body = ask(app, {"token": token, "opened": True})
    assert (status, body) == (200, desk.near.files.get(job, "report", j.report_sha))
    assert headers[b"x-report-sha256"] == j.report_sha.encode() and headers[b"cache-control"] == b"no-store"
    correct(desk, job, j.n, "right@example.com", "TYPING_ERROR")
    assert ask(app, {"token": token, "opened": True})[::2] == (404, b'{"final": true}')
    assert ask(app, {"token": desk.links.mint(), "opened": True})[::2] == (404, b'{"final": false}')


def test_the_route_refuses_everyone_else_and_every_other_request(real, monkeypatch):
    desk, job, token = delivered(real)
    app, ok = real.office.portal, {"token": token, "opened": True}
    for auth in (None, "", "Bearer ", PORTAL, f"Bearer {PORTAL}x", "Bearer \u00e9"):
        assert ask(app, ok, auth=auth)[0] == 401
    assert ask(app, ok, path="/audit/v1/jobs")[0] == 404 and ask(app, ok, method="GET")[0] == 405
    for bad in ({}, [], {"token": 1, "opened": True}, {"token": "x"}, {"token": "x", "opened": 1}, {**ok, "more": 1}):
        assert ask(app, bad)[0] == 422
    assert ask(app, raw=b"[" * 1000)[0] == 422 and ask(app, raw=json.dumps(ok).encode() + b" " * D.MAX_BODY)[0] == 422
    monkeypatch.setattr(D, "BODY_TIMEOUT_S", 0.05)
    assert ask(app, ok, hang=True)[0] == 408
    with pytest.raises(ValueError):
        D.ReportDesk(desk.links, "short")


def test_the_route_says_503_and_logs_nothing_private(real, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    desk, job, token = delivered(real)
    app = real.office.portal
    shutil.rmtree(Path(real.folder, "jobs", job, "report"))
    assert ask(app, {"token": token, "opened": True})[0] == 503
    monkeypatch.setattr(desk.links, "open", lambda *a, **k: 1 / 0)
    assert ask(app, {"token": token, "opened": True})[0] == 503
    assert "ZeroDivisionError" in caplog.text
    assert token not in caplog.text and PORTAL not in caplog.text and job not in caplog.text


def test_a_link_that_ends_while_its_file_is_read_is_not_served(w):
    desk, job = at(w, "DELIVERY")
    w.always["mail.send"] = "lost"
    desk.tick()
    token, get = tokens(w)[0], desk.near.files.get

    def slow(j, kind, sha):
        t = threading.Thread(target=lambda: tap(desk, "stop", job, desk.book.jobs[job].n))
        t.start()
        t.join()
        return get(j, kind, sha)

    desk.near.files.get = slow
    assert door(desk, token) == "ended"


def test_a_folder_whose_deletion_did_not_finish_is_still_named(tmp_path, monkeypatch):
    files = KeptFiles(tmp_path / "d")
    files.put("job-1", "report", b"x")
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(OSError(5, "io")))
    with pytest.raises(Exception, match="being deleted"):
        files.delete_job("job-1")
    assert files.jobs() == {"job-1"} and files.get("job-1", "report", hashlib.sha256(b"x").hexdigest()) is None
    monkeypatch.undo()
    assert files.delete_job("job-1") is True and files.jobs() == set()
    files.close()


@pytest.mark.parametrize("name,state", [("trim_job", "DELIVERED"), ("delete_job", "DELIVERED")])
def test_a_delete_that_only_says_it_is_done_is_not_believed(w, name, state):
    desk, job = at(w, state)
    w.connected["shop-1"] = False
    real = getattr(desk.near.files, name)
    setattr(desk.near.files, name, lambda *a: None)
    run(w, desk, minutes=60 * 24, times=100)
    j = desk.book.jobs[job]
    assert not (j.trimmed if name == "trim_job" else j.wiped) and j.silent == "files"
    setattr(desk.near.files, name, real)
    run(w, desk, minutes=60 * 24, times=5)
    assert j.wiped and w.kept == {}


def test_a_link_lives_thirty_days_ends_on_its_minute_and_the_files_stay(real):
    desk, job = at(real, "DELIVERED")
    (token,) = tokens(real)
    end = desk.book.jobs[job].link.expires_at
    assert timedelta(days=29, hours=23) < end - real.clock.now() <= timedelta(days=30)
    while real.clock.now() < end - timedelta(minutes=10):
        real.clock.advance(minutes=10)
        desk.tick()
    assert real.open(token)[0] == 200
    real.clock.advance(minutes=20)
    desk.tick()
    assert real.open(token) == (404, b'{"final": true}')
    j = desk.book.jobs[job]
    assert j.state == "DELIVERED" and not j.trimmed and len(tokens(real)) == 1
    assert desk.near.files.get(job, "report", j.report_sha)
