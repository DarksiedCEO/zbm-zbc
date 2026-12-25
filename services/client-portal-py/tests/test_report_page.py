"""``GET /report/{token}``: the client's report behind its private link. A fake of the audit service's one route."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from pathlib import Path

import httpx
import pytest

import render as V
from app import PortalApp
from helpers import ENV, FakeLegal, TOKEN, Clock, call, settings, tok, view
from report_client import MAX_REPORT, ReportClient, ReportUnavailable

KEY = "test-report-link-key-do-not-use-0123456789"
PORTAL_TOKEN = "test-audit-portal-token-do-not-use-01234567"
ON = {"PORTAL_REPORT_URL": "http://audit.railway.internal:8490", "PORTAL_REPORT_TOKEN": PORTAL_TOKEN,
      "PORTAL_REPORT_LINK_KEY": KEY}
LINK = tok("the report", KEY)
REAL_REPORT_SHA256 = "ca9ae455be0239969eb4a2e6b9b71379ca3ec4deaf8b2165e1f6be6a46ae5eab"
CSS = "p{color:#17242e}"
HTML = ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>Store audit</title>'
        f"<style>{CSS}</style></head><body><main><p>Two findings.</p></main></body></html>\n").encode()


class Desk:
    """The audit service's route: ``answers[token]`` is the page, or (status, body) for anything else."""

    def __init__(self):
        self.answers, self.asked, self.sha = {LINK: HTML}, [], None

    def __call__(self, req: httpx.Request) -> httpx.Response:
        assert req.method == "POST" and str(req.url) == ON["PORTAL_REPORT_URL"] + "/audit/v1/portal/reports/open"
        assert req.headers["authorization"] == f"Bearer {PORTAL_TOKEN}" and LINK not in str(req.url)
        body = json.loads(req.content)
        self.asked.append((body["token"], body["opened"]))
        got = self.answers.get(body["token"], (404, b'{"final": false}'))
        if isinstance(got, Exception):
            raise got
        if isinstance(got, tuple):
            return httpx.Response(got[0], content=got[1])
        return httpx.Response(200, content=got, headers={
            "content-type": "text/html; charset=utf-8", "x-report-sha256": self.sha or hashlib.sha256(got).hexdigest()})


def rig(**env):
    desk, legal, mono = Desk(), FakeLegal(views={TOKEN: view()}), Clock(1000.0)
    client = ReportClient(ON["PORTAL_REPORT_URL"], PORTAL_TOKEN, transport=httpx.MockTransport(desk))
    return PortalApp(settings(**{**ON, **env}), legal, clock=Clock(), monotonic=mono, reports=client), desk, legal, mono


def get(app, token=LINK, method="GET", **kw):
    return call(app, method, f"/report/{token}", **kw)


def test_the_report_is_served_byte_for_byte_under_strict_headers():
    app, desk, legal, _ = rig()
    r = get(app)
    assert r.status == 200 and r.body == HTML and desk.asked == [(LINK, True)] and legal.resolves == []
    h = r.headers
    style = base64.b64encode(hashlib.sha256(CSS.encode()).digest()).decode()
    assert h["content-security-policy"] == (f"default-src 'none'; style-src 'sha256-{style}'; img-src 'none'; "
                                            "form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
    assert h["cache-control"] == "no-store" and h["referrer-policy"] == "no-referrer"
    assert h["x-robots-tag"] == "noindex, nofollow" and h["x-content-type-options"] == "nosniff"
    assert h["content-type"] == "text/html; charset=utf-8"


def test_a_real_report_is_served_byte_for_byte():
    """The committed bytes of a report detection-py rendered from a made-up store. detection-py's
    test_rr_report_delivery_e2e.py checks that it still renders exactly these."""
    page = (Path(__file__).parent / "fixtures" / "report.html").read_bytes()
    assert hashlib.sha256(page).hexdigest() == REAL_REPORT_SHA256
    app, desk, *_ = rig()
    desk.answers[LINK], desk.sha = page, REAL_REPORT_SHA256
    r = get(app)
    assert r.status == 200 and r.body == page and b"The short answer" in r.body
    style = page[page.index(b"<style>") + 7:page.index(b"</style>")]
    assert base64.b64encode(hashlib.sha256(style).digest()).decode() in r.headers["content-security-policy"]


def test_no_security_header_is_sent_twice():
    app, *_ = rig()
    import asyncio
    sent = []

    async def go():
        async def send(m):
            sent.append(m)

        async def receive():
            return {"type": "http.request", "body": b""}
        await app({"type": "http", "method": "GET", "path": f"/report/{LINK}", "query_string": b"", "headers": [],
                   "client": ("203.0.113.7", 1)}, receive, send)
    asyncio.run(go())
    names = [k for k, _ in sent[0]["headers"]]
    assert len(names) == len(set(names))


def test_a_look_without_the_page_is_not_counted_as_opened():
    app, desk, *_ = rig()
    r = get(app, method="HEAD")
    assert r.status == 200 and r.body == b"" and desk.asked == [(LINK, False)]


def test_every_link_that_does_not_open_gives_the_same_page():
    app, desk, *_ = rig()
    ended, unknown = tok("ended", KEY), tok("unknown", KEY)
    desk.answers[ended] = (404, b'{"final": true}')
    pages = {(r.status, r.body) for r in (get(app, t) for t in (
        ended, unknown, "x", "A" * 66, tok("the report", "another-key-another-key-another-key-0"), TOKEN))}
    assert pages == {(404, V.REPORT_GONE.html().encode())}
    assert [t for t, _ in desk.asked] == [ended, unknown]                      # a forged link asks nobody


def test_an_ended_link_is_not_asked_again_for_a_while_and_an_unknown_one_is():
    app, desk, _, mono = rig()
    desk.answers[LINK] = (404, b'{"final": true}')
    get(app), get(app)
    assert len(desk.asked) == 1
    mono.t += 901
    get(app)
    assert len(desk.asked) == 2
    unknown = tok("not yet", KEY)
    get(app, unknown)
    desk.answers[unknown] = HTML                                               # published in between
    assert get(app, unknown).status == 200


def test_a_revoked_link_closes_at_the_next_request():
    app, desk, *_ = rig()
    assert get(app).status == 200
    desk.answers[LINK] = (404, b'{"final": true}')
    assert get(app).status == 404


@pytest.mark.parametrize("bad", [
    HTML.replace(b"Two", b"<script>x</script>"), HTML.replace(b"<p>", b'<p><img src="https://x.example/a.png">'),
    HTML.replace(b"<p>", b"<style>p{}</style><p>"), HTML.replace(b"<p>", b'<STYLE media="x">p{}</STYLE><p>'),
    HTML.replace(b"<p>", b'<a href="https://x.example">'), HTML.replace(b"<p>", b"<svg/onload=x>"),
    HTML.replace(b"<title>", b'<meta http-equiv="refresh" content="0;url=https://x.example"><title>'),
    # L17: the words the old check looked for, put into another attribute, or the tag's end hidden in one
    HTML.replace(b"<title>", b'<meta http-equiv="refresh" content="0;url=https://x.example" '
                             b"name='http-equiv=\"Content-Security-Policy\"'><title>"),
    HTML.replace(b"<title>", b'<meta name=">" http-equiv="refresh" content="0;url=https://x.example"><title>'),
    HTML.replace(b"<title>", b'<META HTTP-EQUIV=refresh CONTENT="0;url=https://x.example"><title>'),
    HTML.replace(b"<title>", b'<meta name="referrer" content="unsafe-url"><title>'),
    HTML.replace(b"<p>", b'<p onclick="x()">'), HTML.replace(b"<p>", b'<p style="position:fixed">'),
    HTML.replace(b"<p>", b'<p class="soft" id="x">'), HTML.replace(b"<p>", b"<p >"), HTML.replace(b"<p>", b"<P>"),
    HTML.replace(b"<p>", b"<!-- x --><p>"), HTML.replace(b"<p>", b"<p"), HTML.replace(b"<p>", b"<p><![CDATA["),
    HTML.replace(b"</html>", b'</html><p class="other">'), HTML.replace(b"</style>", b"</style ><p>"),
    HTML.replace(b"</title>", b'</title><base href="https://x.example">'),
    HTML.replace(b'lang="en"', b'lang="en" manifest="x"'),
    b"hello", b"", HTML + b" " * MAX_REPORT, (200, b"{}"), (500, b""), (401, b""), (302, b""),
    httpx.ConnectError("down"), httpx.ReadTimeout("slow")])
def test_anything_that_is_not_our_report_is_never_shown(bad):
    app, desk, *_ = rig()
    desk.answers[LINK] = bad
    r = get(app)
    assert r.status == 503 and r.body == V.REPORT_UNAVAILABLE.html().encode() and r.headers["retry-after"] == "60"
    desk.answers[LINK] = HTML
    assert get(app).status == 200                                              # and it is asked again


@pytest.mark.parametrize("sha", ["0" * 64, "", "x"])
def test_a_report_that_does_not_match_its_hash_is_never_shown(sha):
    app, desk, *_ = rig()
    desk.sha = sha or " "
    assert get(app).status == 503


CSP = ("default-src 'none'; style-src 'sha256-" + "A" * 43 + "='; base-uri 'none'; form-action 'none'").encode()


def _with_policy(policy: bytes) -> bytes:
    return HTML.replace(b"<title>", b'<meta http-equiv="Content-Security-Policy" content="' + policy + b'"><title>')


@pytest.mark.parametrize("strict, loose", [
    (b"default-src 'none'", b"default-src *"), (b"base-uri 'none'", b"base-uri *"),
    (b"form-action 'none'", b"form-action *"), (b"'sha256-", b"'unsafe-inline' 'sha256-"),
    (b"form-action 'none'", b"form-action 'none'; img-src *")])
def test_a_page_with_a_looser_policy_of_its_own_is_never_shown(strict, loose):
    app, desk, *_ = rig()
    desk.answers[LINK] = _with_policy(CSP)
    assert get(app).status == 200                       # ours passes, so it is the looser word that is refused
    app, desk, *_ = rig()
    desk.answers[LINK] = _with_policy(CSP.replace(strict, loose))
    assert strict in CSP and get(app).status == 503


def test_words_in_the_report_that_look_like_tags_do_not_block_it():
    app, desk, *_ = rig()
    desk.answers[LINK] = HTML.replace(b"Two", b"&lt;script&gt; http-equiv=refresh &lt;style&gt; Two")
    assert get(app).status == 200


def test_only_get_and_head():
    app, desk, *_ = rig()
    r = get(app, method="POST")
    assert r.status == 405 and r.headers["allow"] == "GET, HEAD" and desk.asked == []


def test_limits_per_address_per_link_and_in_all():
    app, desk, *_ = rig(PORTAL_RATE_IP_PER_MINUTE="2")
    assert [get(app).status for _ in range(3)] == [200, 200, 429]
    app, desk, *_ = rig(PORTAL_RATE_TOKEN_PER_HOUR="2")
    assert [get(app, client=(f"203.0.113.{i}", 1)).status for i in range(3)] == [200, 200, 429]
    app, desk, legal, _ = rig(PORTAL_RATE_LEGAL_PER_MINUTE="1")
    desk.answers[tok("b", KEY)] = HTML
    assert [get(app, t).status for t in (LINK, tok("b", KEY))] == [200, 429]
    assert call(app, "GET", f"/accept/{TOKEN}").status == 200                  # the acceptance page has its own ceiling


def test_nothing_private_is_logged(caplog):
    caplog.set_level(logging.DEBUG)
    app, desk, *_ = rig(PORTAL_RATE_TOKEN_PER_HOUR="1")
    get(app), get(app)
    desk.answers[tok("b", KEY)] = HTML.replace(b"Two", b"<script>pat@example.com</script>")
    get(app, tok("b", KEY))
    assert "report 200" in caplog.text.replace("GET ", "") and "rate-limited" in caplog.text
    for secret in (LINK, tok("b", KEY), PORTAL_TOKEN, "203.0.113.7", "pat@example.com", "Two findings"):
        assert secret not in caplog.text


def test_without_its_settings_the_page_does_not_exist():
    legal = FakeLegal()
    app = PortalApp(settings(), legal, reports=ReportClient("http://127.0.0.1:1", PORTAL_TOKEN))
    r = call(app, "GET", f"/report/{LINK}")
    assert r.status == 404 and r.body == V.NOT_FOUND.html().encode() and legal.resolves == []


@pytest.mark.parametrize("over, says", [
    ({"PORTAL_REPORT_URL": ""}, "PORTAL_REPORT_URL not set"),
    ({"PORTAL_REPORT_TOKEN": ""}, "PORTAL_REPORT_TOKEN not set"),
    ({"PORTAL_REPORT_LINK_KEY": ""}, "PORTAL_REPORT_LINK_KEY not set"),
    ({"PORTAL_REPORT_LINK_KEY": ENV["PORTAL_LINK_TAG_KEY"]}, "must differ"),
    ({"PORTAL_REPORT_TOKEN": KEY}, "must differ"), ({"PORTAL_REPORT_TOKEN": "short"}, "PORTAL_REPORT_TOKEN must be"),
    ({"PORTAL_REPORT_URL": "http://audit.example.com"}, "PORTAL_REPORT_URL: plain http"),
    ({"PORTAL_REPORT_LINK_KEY": "${{audit.KEY}}" + "x" * 32}, "unresolved Railway reference")])
def test_half_or_wrong_settings_refuse_the_start(over, says):
    with pytest.raises(RuntimeError, match=says.replace("(", r"\(")) as exc:
        settings(**{**ON, **over})
    assert KEY not in str(exc.value) and PORTAL_TOKEN not in str(exc.value)
    assert KEY not in repr(settings(**ON)) and PORTAL_TOKEN not in repr(settings(**ON))


def test_the_page_check_is_the_file_the_audit_service_holds():
    """The same pin stands in audit-py's test_09_links_and_files.py: a change in one service alone fails in both."""
    services = Path(__file__).resolve().parents[2]
    bodies = [(services / s / "src" / "report_page.py").read_bytes() for s in ("client-portal-py", "audit-py")]
    pin = "5bef16093d15fbc9274baa59ce26ad9bbfc3ca625886e99a4767eb5bd4da004a"
    assert [hashlib.sha256(b).hexdigest() for b in bodies] == [pin, pin]


def test_an_answer_that_drips_ends_at_the_limit_for_the_whole_answer():
    """Red team A35: each read alone is quick, the answer never ends."""
    class Drip(httpx.SyncByteStream):
        def __iter__(self):
            while True:
                time.sleep(0.02)
                yield b"x"
    client = ReportClient("http://audit.example", PORTAL_TOKEN, timeout=0.3, transport=httpx.MockTransport(
        lambda req: httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, stream=Drip())))
    began = time.monotonic()
    with pytest.raises(ReportUnavailable, match="too long"):
        client.open(LINK, True)
    assert time.monotonic() - began < 3
