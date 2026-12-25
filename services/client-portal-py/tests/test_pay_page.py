"""``/pay/{token}`` and ``/pay/back``: opening does nothing, one button, one place it can lead to."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from html.parser import HTMLParser

import httpx
import pay as P
import pytest
import render as V
from app import PortalApp
from helpers import ORIGIN, TOKEN, Clock, FakeLegal, call, settings, tok, view
from test_report_page import KEY, ON, PORTAL_TOKEN

LINK = tok("the payment", KEY)
URL = "https://checkout.stripe.com/c/pay/cs_test_a1B2#fidkdWxOYHwnPyd1"
SAME = {"origin": "null", "sec-fetch-site": "same-origin", "content-type": "application/x-www-form-urlencoded"}
BASE = ON["PORTAL_REPORT_URL"]


class Job:
    """The audit service's two routes."""

    def __init__(self):
        self.look, self.start, self.asked = (200, {"answer": "live"}), (200, {"answer": "page", "url": URL}), []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        assert req.method == "POST" and req.headers["authorization"] == f"Bearer {PORTAL_TOKEN}"
        assert LINK not in str(req.url)
        body, path = json.loads(req.content), str(req.url).removeprefix(BASE)
        self.asked.append((path, body))
        got = {P.LOOK: self.look, P.START: self.start}[path]
        if isinstance(got, Exception):
            raise got
        if callable(got):
            got = got()
        return httpx.Response(got[0], content=got[1] if isinstance(got[1], bytes) else json.dumps(got[1]).encode())

    @property
    def starts(self):
        return [b for p, b in self.asked if p == P.START]


def rig(**env):
    job, legal, mono = Job(), FakeLegal(views={TOKEN: view()}), Clock(1000.0)
    client = P.PayClient(BASE, PORTAL_TOKEN, transport=httpx.MockTransport(job))
    return PortalApp(settings(**{**ON, **env}), legal, clock=Clock(), monotonic=mono, pay=client), job, mono


def get(app, token=LINK, method="GET", **kw):
    return call(app, method, f"/pay/{token}", **kw)


def press(app, token=LINK, headers=None, **kw):
    return call(app, "POST", f"/pay/{token}", {**SAME, **(headers or {})}, **kw)


def test_opening_shows_the_button_and_starts_nothing():
    app, job, _ = rig(PORTAL_RATE_TOKEN_PER_HOUR="10000", PORTAL_RATE_IP_PER_MINUTE="10000",
                      PORTAL_RATE_LEGAL_PER_MINUTE="10000")
    for _ in range(1000):
        assert get(app).status == 200
    assert job.starts == [] and job.asked[0] == (P.LOOK, {"token": LINK, "opened": True})
    get(app, method="HEAD")
    assert job.asked[-1] == (P.LOOK, {"token": LINK, "opened": False})


def test_the_button_leads_to_stripe_and_no_address_of_ours_goes_along():
    app, job, _ = rig()
    r = press(app)
    assert (r.status, r.headers["location"], r.body) == (303, URL, b"")
    assert job.asked == [(P.START, {"token": LINK})]
    assert r.headers["referrer-policy"] == "no-referrer" and r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("url", [
    "https://checkout.stripe.com.evil.example/x", "https://checkout.stripe.com@evil.example/", "http://checkout.stripe.com/x",
    "https://evil.example/https://checkout.stripe.com/", "https://checkout.stripe.com/x\r\nset-cookie: a=b", "//x",
    "https://checkout.stripe.com/x\n", "https://checkout.stripe.com", "javascript:alert(1)", "", None, 1])
def test_it_leads_nowhere_else(url):
    app, job, _ = rig()
    job.start = (200, {"answer": "page", "url": url})
    r = press(app)
    assert r.status == 503 and "location" not in r.headers


@pytest.mark.parametrize("bad", [
    (503, {"detail": "not_now"}), (500, b""), (200, b"{}"), (200, b"[1]"), (200, b"x"), (200, {"answer": "ended"}), (302, b""),
    (401, b""), (404, b"no such route"), (404, {"final": 1}), (200, b" " * 5000), httpx.ConnectError("down"),
    httpx.ReadTimeout("slow"), ValueError("a mistake")])
def test_not_now_is_503_in_our_words_and_never_ended(bad):
    app, job, _ = rig()
    job.look = job.start = bad
    for r in (get(app), press(app)):
        assert r.status == 503 and r.headers["retry-after"] == "60" and r.headers["referrer-policy"] == "no-referrer"
        assert "cannot open the payment page right now" in r.text and "ended" not in r.text
        assert 'method="post"' in r.text                                        # press again
    job.start = (200, {"answer": "live"})                                      # the other route's word
    assert press(app).status == 503
    job.start = (200, {"answer": "page", "url": URL})
    assert press(app).status == 303


def test_received_on_its_way_and_ended():
    app, job, _ = rig()
    for answer, title in (("received", "We have received your payment"), ("on_its_way", "Your payment is on its way")):
        job.start = (200, {"answer": answer})
        r = press(app)
        assert r.status == 200 and f"<h1>{title}</h1>" in r.text and "<form" not in r.text
    for answer, title in (("part", "Part of your payment is with us"),
                          ("disputed", "There is an open question about your payment")):
        job.start = (200, {"answer": answer})
        r = press(app)
        assert r.status == 200 and f"<h1>{title}</h1>" in r.text and "Please reply to the email" in r.text
        assert "again" not in r.text and "have received" not in r.text and "<form" not in r.text
    pages = set()
    for final in (True, False):
        job.look = job.start = (404, {"final": final})
        pages |= {(r.status, r.body) for r in (get(app), press(app))}
    asked = len(job.asked)
    pages |= {(r.status, r.body) for t in ("x", "A" * 66, TOKEN, tok("the payment", "another-key" * 4))
              for r in (get(app, t), press(app, t))}
    assert pages == {(404, P.ENDED.html().encode())} and len(job.asked) == asked  # a forged link asks nobody


def test_a_store_that_was_refused_at_the_button_gets_no_payment_page_and_a_true_word():
    app, job, _ = rig()
    for answer, title, does in (("store_no", "We cannot audit your store", "reply to the email"),
                                ("site_no", "We cannot audit your site", "reply to the email"),
                                ("site_right", "We cannot read your site at the moment", "after about ten minutes"),
                                ("store_right", "We cannot read your store at the moment", "use the link in our email"),
                                ("our_side", "The payment page is closed for the moment", "Something on our side")):
        job.start = (200, {"answer": answer})
        r = press(app)
        assert r.status == 200 and f"<h1>{title}</h1>" in r.text and does in " ".join(r.text.split())
        assert "this attempt has not charged you" in " ".join(r.text.split()) and "<form" not in r.text


def test_the_neutral_page_claims_nothing_and_asks_nobody():
    app, job, _ = rig()
    r = call(app, "GET", "/pay/back")
    assert r.status == 200 and job.asked == [] and "We will write to you." in r.text
    assert not re.search(r"paid|payment|received|cancel|thank", r.text, re.IGNORECASE)
    assert call(app, "POST", "/pay/back").status == 405 and call(app, "PUT", f"/pay/{LINK}").status == 405


def every_page(app, job):
    out = [get(app), call(app, "GET", "/pay/back"), press(app, headers={"sec-fetch-site": "cross-site"})]
    for answer in P.SAID:
        job.start = (200, {"answer": answer})
        out.append(press(app))
    job.start = job.look = (404, {"final": True})
    out.append(get(app))
    job.start = (503, b"")
    return [*out, press(app)]


def test_every_page_is_strict_readable_and_names_nobody():
    class Look(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tags, self.attrs = [], []

        def handle_starttag(self, tag, attrs):
            self.tags.append(tag)
            self.attrs += attrs

    app, job, _ = rig()
    pages = every_page(app, job)
    assert [r.status for r in pages] == [200, 200, 403, *[200] * len(P.SAID), 404, 503]
    for r in pages:
        h, look = r.headers, Look()
        look.feed(r.text)
        assert h["content-security-policy"] == (
            f"default-src 'none'; style-src '{V.CSS_HASH}'; img-src 'none'; form-action 'self' "
            "https://checkout.stripe.com; base-uri 'none'; frame-ancestors 'none'")
        assert h["referrer-policy"] == "no-referrer" and h["cache-control"] == "no-store"
        assert h["x-robots-tag"] == "noindex, nofollow" and h["x-frame-options"] == "DENY"
        assert look.tags.count("h1") == look.tags.count("main") == look.tags.count("title") == 1
        assert ("lang", "en") in look.attrs and ("name", "viewport") in look.attrs
        assert not {"script", "img", "a", "iframe", "link", "input"} & set(look.tags)
        assert look.tags.count("button") == look.tags.count("form") <= 1
        about_a_store = r.text in (P.STORE_NO.html(), P.STORE_RIGHT.html())      # only these four say what was ordered,
        about_a_site = r.text in (P.SITE_NO.html(), P.SITE_RIGHT.html())         # each in its own words
        others = () if about_a_store else ("store",) if about_a_site else ("store", "audit")
        for word in ("Acme", "shop", "$", "USD", "hurry", "last chance", "today", *others):
            assert word not in re.sub(r"<style>.*?</style>", "", r.text)


def test_a_press_from_another_site_is_refused_and_an_old_browser_is_not():
    app, job, _ = rig()
    for site in ("cross-site", "same-site", "x"):
        assert press(app, headers={"sec-fetch-site": site}).status == 403
    assert job.asked == []
    assert call(app, "POST", f"/pay/{LINK}").status == 303 and press(app, headers={"origin": ORIGIN}).status == 303
    assert press(app, body=b"x" * 9000).status == 413


def test_limits_per_address_per_link_and_in_all():
    def turns(app, n):
        return [get(app, client=(f"203.0.113.{i}", 1)).status for i in range(n)]
    app, job, _ = rig(PORTAL_RATE_IP_PER_MINUTE="2")
    assert [get(app).status, press(app).status, get(app).status] == [200, 303, 429]
    app, job, mono = rig(PORTAL_RATE_TOKEN_PER_HOUR="2")
    assert turns(app, 5) == [200] * 5 and len(job.asked) == 2                   # over the limit the job is not asked
    assert [press(app, client=("203.0.113.9", 1)).status for _ in range(3)] == [303, 303, 429]     # a limit of its own
    mono.t += 3601
    asked = len(job.asked)
    assert turns(app, 1) == [200] and len(job.asked) == asked + 1
    app, job, _ = rig(PORTAL_RATE_LEGAL_PER_MINUTE="1")
    assert turns(app, 2) == [200, 429] and call(app, "GET", f"/accept/{TOKEN}").status == 200


def test_a_scanner_that_opens_one_link_200_times_turns_no_client_away():
    app, job, _ = rig()                                                        # the limits as they are by default
    pages = {(r.status, r.body) for r in (get(app, client=(f"198.51.{i // 100}.{i % 100}", 1)) for i in range(200))}
    assert len(pages) == 1 and len(job.asked) == settings(**ON).token_per_hour and job.starts == []
    r = get(app)
    assert r.status == 200 and "Continue to Stripe" in r.text and press(app).headers["location"] == URL


def test_over_the_limit_an_ended_link_shows_the_button_and_the_press_says_ended():
    app, job, _ = rig(PORTAL_RATE_TOKEN_PER_HOUR="2")
    job.look = job.start = (404, {"final": True})
    assert [get(app).status for _ in range(3)] == [404, 404, 200]
    r = press(app)
    assert r.status == 404 and r.body == P.ENDED.html().encode()


def test_slow_presses_do_not_pile_up_and_do_not_block_the_other_pages():
    app, job, _ = rig(PORTAL_RATE_IP_PER_MINUTE="1000")
    go = threading.Event()
    job.start = lambda: (go.wait(10), (200, {"answer": "received"}))[1]
    links = [tok(f"pay {i}", KEY) for i in range(5)]

    async def one(token, method="POST"):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(m):
            sent.append(m)
        path = token if token.startswith("/") else f"/pay/{token}"
        await app({"type": "http", "method": method, "path": path, "headers": [], "client": ("203.0.113.7", 1)},
                  receive, send)
        return sent[0]["status"]

    async def main():
        slow = [asyncio.create_task(one(t)) for t in [links[0], links[0]]]
        for _ in range(20):
            await asyncio.sleep(0)
        assert await asyncio.wait_for(one(links[0]), 5) == 503                  # one link takes two places, no more
        slow += [asyncio.create_task(one(t)) for t in [*links[1:4], *links[1:4]]]
        for _ in range(20):
            await asyncio.sleep(0)
        assert app.pay.pressing.total() == P.PRESSES
        assert await asyncio.wait_for(one(links[0]), 5) == 503 and await asyncio.wait_for(one(links[4]), 5) == 503
        assert await asyncio.wait_for(one(f"/accept/{TOKEN}", "GET"), 5) == 200
        go.set()
        assert await asyncio.gather(*slow) == [200] * 8
        assert not app.pay.pressing and await one(links[4]) == 200
    asyncio.run(main())


def test_an_answer_that_drips_ends_at_the_limit_for_the_whole_answer():
    class Drip(httpx.SyncByteStream):
        def __iter__(self):
            while True:
                time.sleep(0.02)
                yield b" "
    client = P.PayClient(BASE, PORTAL_TOKEN, start_s=0.3, transport=httpx.MockTransport(
        lambda req: httpx.Response(200, stream=Drip())))
    began = time.monotonic()
    with pytest.raises(P.PayUnavailable):
        client.start(LINK)
    assert time.monotonic() - began < 3


def test_nothing_private_is_logged(caplog):
    caplog.set_level(logging.DEBUG)
    app, job, _ = rig()
    every_page(app, job)
    job.look = (200, {"answer": LINK})
    get(app)
    assert "pay_post 503" in caplog.text and "pay_get 200" in caplog.text
    for secret in (LINK, PORTAL_TOKEN, "203.0.113.7", "checkout.stripe"):
        assert secret not in caplog.text


def test_without_its_settings_the_pages_do_not_exist():
    app = PortalApp(settings(), FakeLegal(), pay=P.PayClient("http://127.0.0.1:1", PORTAL_TOKEN))
    for path in (f"/pay/{LINK}", "/pay/back"):
        r = call(app, "GET", path)
        assert r.status == 404 and r.body == V.NOT_FOUND.html().encode()
