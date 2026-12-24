"""The private link (src/report_links.py) and the portal's one private route (src/report_desk.py)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[1] / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import link_tag  # noqa: E402
import report_desk as D  # noqa: E402
import report_links as RL  # noqa: E402
from kept_files import CannotSay, KeptFiles, Refusal  # noqa: E402

KEY = b"test-report-link-key-do-not-use-0123456789"
PORTAL = "test-portal-token-do-not-use-0123456789abc"
T0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
PAGE = b"<!doctype html>\nthe report"
SHA = hashlib.sha256(PAGE).hexdigest()
END = T0 + timedelta(days=30)


class Rig:
    def __init__(self, root):
        self.root, self.t, self.files = root, T0, None
        self.start()

    def start(self):
        if self.files:
            self.files.close()
        self.files = KeptFiles(self.root)
        self.links = RL.ReportLinks(self.files, KEY, now=lambda: self.t)
        return self


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path / "d")
    r.files.put("job-1", "report", PAGE)
    r.token = r.links.mint()
    yield r
    r.files.close()


def test_publish_open_and_the_same_again_over_a_restart(rig):
    first = rig.links.publish(rig.token, "job-1", SHA, END)
    assert rig.links.publish(rig.token, "job-1", SHA, END) == first
    rig.start()
    assert rig.links.publish(rig.token, "job-1", SHA, END) == first
    page, link = rig.links.open(rig.token)
    assert page == PAGE and link.opened == 1 and link.first_opened_at == "2026-12-24T12:00:00Z"
    rig.t += timedelta(hours=1)
    rig.links.open(rig.token)
    rig.links.open(rig.token, count=False)
    rig.start()
    (link,) = rig.links.status("job-1")
    assert (link.opened, link.first_opened_at, link.last_opened_at) == (2, "2026-12-24T12:00:00Z",
                                                                       "2026-12-24T13:00:00Z")


def test_the_token_is_nowhere_in_the_link_records(rig):
    rig.links.publish(rig.token, "job-1", SHA, END)
    rig.links.open(rig.token)
    for p in rig.root.rglob("*"):
        assert rig.token not in p.name and (p.is_dir() or rig.token.encode() not in p.read_bytes())
        assert p.stat().st_mode & 0o077 == 0


def test_a_link_ends_at_its_time_and_a_clock_that_runs_back_does_not_revive_it(rig):
    rig.links.publish(rig.token, "job-1", SHA, END)
    rig.t = END - timedelta(seconds=1)
    assert rig.links.open(rig.token)[0] == PAGE
    rig.t = END
    assert rig.links.open(rig.token).ended == "expired"
    rig.t = T0
    assert rig.links.open(rig.token).ended == "expired"
    assert rig.start().links.open(rig.token).ended == "expired"
    with pytest.raises(Refusal, match="ended"):
        rig.links.publish(rig.token, "job-1", SHA, END)


def test_the_latest_time_ever_seen_decides_also_for_a_link_nobody_opened(rig):
    rig.files.put("job-2", "report", PAGE)
    other = rig.links.mint()
    rig.links.publish(rig.token, "job-1", SHA, END)
    rig.links.publish(other, "job-2", SHA, END + timedelta(days=5))
    rig.t = END
    assert rig.links.open(other)[0] == PAGE                               # the only thing that happened at END
    rig.t = T0
    assert rig.links.open(rig.token).ended == "expired"
    rig.links.open(other)
    assert rig.links.status("job-2")[0].last_opened_at == "2027-01-23T12:00:00Z"


def test_revoke_works_at_once_and_for_good(rig):
    rig.links.publish(rig.token, "job-1", SHA, END)
    assert rig.links.revoke("job-1") is True and rig.links.revoke("job-1") is False
    assert rig.links.open(rig.token).ended == "revoked"
    assert rig.start().links.open(rig.token).ended == "revoked"
    with pytest.raises(Refusal, match="ended"):
        rig.links.publish(rig.token, "job-1", SHA, END)
    new = rig.links.mint()
    rig.links.publish(new, "job-1", SHA, END)
    assert rig.links.open(new)[0] == PAGE and rig.links.open(rig.token).ended == "revoked"


def test_revoking_one_job_leaves_another(rig):
    rig.files.put("job-2", "report", PAGE)
    other = rig.links.mint()
    rig.links.publish(rig.token, "job-1", SHA, END)
    rig.links.publish(other, "job-2", SHA, END)
    rig.links.revoke("job-1")
    assert rig.links.open(other)[0] == PAGE


def test_one_token_names_one_thing_and_a_job_has_one_live_link(rig):
    rig.links.publish(rig.token, "job-1", SHA, END)
    two = rig.files.put("job-1", "report", b"another version")
    for args in (("job-1", two, END), ("job-2", SHA, END), ("job-1", SHA, END + timedelta(days=1))):
        with pytest.raises(Refusal, match="already names"):
            rig.links.publish(rig.token, *args)
    with pytest.raises(Refusal, match="already has a live link"):
        rig.links.publish(rig.links.mint(), "job-1", two, END)


@pytest.mark.parametrize("sha, end, job", [
    (SHA, T0, "job-1"), (SHA, T0 + RL.MAX_LIFE + timedelta(seconds=1), "job-1"), ("0" * 64, END, "job-1"),
    (SHA, END, "job-2"), (SHA, END.replace(tzinfo=None), "job-1"), ("../x", END, "job-1")])
def test_publish_refuses_a_bad_end_and_a_report_that_is_not_kept(rig, sha, end, job):
    with pytest.raises(Refusal):
        rig.links.publish(rig.token, job, sha, end)
    assert rig.links.open(rig.token) is None


def test_only_tokens_of_this_key_count(rig):
    for bad in ("", "x", link_tag.mint(b"k" * 32), rig.token[:-1], rig.token + "A", None, "é" * 66):
        with pytest.raises(Refusal):
            rig.links.publish(bad, "job-1", SHA, END)
        assert rig.links.open(bad) is None
    with pytest.raises(ValueError):
        RL.ReportLinks(rig.files, b"short")


def test_forget_needs_an_ended_link_and_then_the_token_is_unknown(rig):
    rig.links.publish(rig.token, "job-1", SHA, END)
    with pytest.raises(Refusal):
        rig.links.forget("job-1")
    rig.links.revoke("job-1")
    assert rig.links.forget("job-1") == 1 and rig.links.open(rig.token) is None and rig.links.status("job-1") == []
    assert rig.start().links.open(rig.token) is None


def test_disk_trouble(rig, monkeypatch):
    def full(*a):
        raise OSError(28, "full")
    good = RL.write_private
    monkeypatch.setattr(RL, "write_private", full)
    with pytest.raises(CannotSay):
        rig.links.publish(rig.token, "job-1", SHA, END)
    assert rig.links.open(rig.token) is None                              # it never took effect
    monkeypatch.setattr(RL, "write_private", good)
    rig.links.publish(rig.token, "job-1", SHA, END)
    monkeypatch.setattr(RL, "write_private", full)
    with pytest.raises(CannotSay):                                        # the first opening must be on record
        rig.links.open(rig.token)
    with pytest.raises(CannotSay):
        rig.links.revoke("job-1")
    monkeypatch.setattr(RL, "write_private", good)
    rig.links.open(rig.token)
    monkeypatch.setattr(RL, "write_private", full)
    assert rig.links.open(rig.token)[0] == PAGE                           # a later one need not be
    rig.t = END
    with pytest.raises(CannotSay):                                        # but an ended link stays shut
        rig.links.open(rig.token)


def test_a_damaged_record_stops_the_start_and_a_half_written_one_does_not(rig):
    rig.links.publish(rig.token, "job-1", SHA, END)
    (rig.root / "links" / ".tmp-1234").write_bytes(b"{")
    rig.start()
    assert not list((rig.root / "links").glob(".tmp*"))
    (path,) = (rig.root / "links").iterdir()
    for bad in (b"", b"{}", b"[]", path.read_bytes().replace(b'"opened": 0', b'"opened": -1'),
                path.read_bytes().replace(b'"job-1"', b'"../x"')):
        path.write_bytes(bad)
        with pytest.raises(CannotSay, match="damaged"):
            rig.start()


def test_link_tag_is_the_file_legal_and_the_portal_hold():
    services = Path(__file__).resolve().parents[2]
    assert len({(services / s / "src" / "link_tag.py").read_bytes()
                for s in ("audit-py", "legal-py", "client-portal-py")}) == 1


# ---- the private route ------------------------------------------------------------------------------------

def ask(app, body=None, *, auth=f"Bearer {PORTAL}", method="POST", path=D.PATH, raw=None, hang=False):
    sent = []
    msgs = [{"type": "http.request", "body": raw if raw is not None else json.dumps(body).encode(), "more_body": hang}]

    async def receive():
        if msgs:
            return msgs.pop(0)
        await asyncio.sleep(3600)

    async def send(m):
        sent.append(m)
    headers = [(b"authorization", auth.encode("latin-1"))] if auth is not None else []
    asyncio.run(app({"type": "http", "method": method, "path": path, "headers": headers}, receive, send))
    return sent[0]["status"], dict(sent[0]["headers"]), sent[1]["body"]


def test_route_hands_out_the_exact_report(rig):
    rig.links.publish(rig.token, "job-1", SHA, END)
    app = D.ReportDesk(rig.links, PORTAL)
    status, headers, body = ask(app, {"token": rig.token, "opened": True})
    assert (status, body) == (200, PAGE) and headers[b"x-report-sha256"] == SHA.encode()
    assert headers[b"cache-control"] == b"no-store"
    ask(app, {"token": rig.token, "opened": False})
    assert rig.links.status("job-1")[0].opened == 1
    rig.links.revoke("job-1")
    assert ask(app, {"token": rig.token, "opened": True})[::2] == (404, b'{"final": true}')
    assert ask(app, {"token": rig.links.mint(), "opened": True})[::2] == (404, b'{"final": false}')


def test_route_refuses_everyone_else_and_every_other_request(rig, monkeypatch):
    app = D.ReportDesk(rig.links, PORTAL)
    ok = {"token": rig.token, "opened": True}
    for auth in (None, "", "Bearer ", PORTAL, f"Bearer {PORTAL}x", "Bearer é"):
        assert ask(app, ok, auth=auth)[0] == 401
    assert ask(app, ok, path="/audit/v1/jobs")[0] == 404 and ask(app, ok, method="GET")[0] == 405
    for bad in ({}, [], {"token": 1, "opened": True}, {"token": "x"}, {"token": "x", "opened": 1}, {**ok, "more": 1}):
        assert ask(app, bad)[0] == 422
    assert ask(app, raw=b"[" * 1000)[0] == 422 and ask(app, raw=b"x" * 2000)[0] == 422
    assert ask(app, raw=json.dumps(ok).encode() + b" " * D.MAX_BODY)[0] == 422
    monkeypatch.setattr(D, "BODY_TIMEOUT_S", 0.05)
    assert ask(app, ok, hang=True)[0] == 408
    with pytest.raises(ValueError):
        D.ReportDesk(rig.links, "short")


def test_route_says_503_and_logs_nothing_private(rig, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    rig.links.publish(rig.token, "job-1", SHA, END)
    app = D.ReportDesk(rig.links, PORTAL)
    rig.files.delete_job("job-1")
    assert ask(app, {"token": rig.token, "opened": True})[0] == 503
    monkeypatch.setattr(rig.links, "open", lambda *a, **k: 1 / 0)
    assert ask(app, {"token": rig.token, "opened": True})[0] == 503
    assert "ZeroDivisionError" in caplog.text
    assert rig.token not in caplog.text and PORTAL not in caplog.text and "job-1" not in caplog.text
