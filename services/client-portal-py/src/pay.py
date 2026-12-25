"""The payment link's pages (ADR 0056): ``/pay/{token}`` and ``/pay/back``. Everything about them is in this file.

- ``GET /pay/{token}``: a page of ours with one button. The audit service is asked only whether the link is live; it asks
  nobody for that. So a mail program that opens links starts nothing. The page names no client, no store and no price.
- ``POST /pay/{token}``: the button. The audit service asks Finance now and answers with Stripe's address, or with a word.
  The only place this ever redirects to is ``https://checkout.stripe.com/``.
- ``GET /pay/back``: where Stripe sends every client back to, paid or not. It has no token and claims nothing.

Every answer has ``Referrer-Policy: no-referrer``, so the token is in no Referer. Browsers then send ``Origin: null`` with
the button, so there is no Origin to compare: the 256-bit token in the path is what lets somebody press. A request that a
browser marks as coming from another site is refused.

A press can take a minute. Presses have threads of their own and a limit, so that a slow Finance never takes the acceptance
page's threads. "Not now" is a 503 in words of our own, and is never told as "ended"."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

import link_tag as LT
import render as V
from config import Settings
from ratelimit import Limiter

log = logging.getLogger("client_portal.pay")

LOOK, START = "/audit/v1/portal/payments/look", "/audit/v1/portal/payments/start"
BACK = "/pay/back"
PAY_RE = re.compile(r"^/pay/([^/]{1,200})$")
STRIPE = re.compile(r"https://checkout\.stripe\.com/[A-Za-z0-9/_.~%#=+-]{1,2000}")       # as Finance checks it
LOOK_S, START_S = 10.0, 60.0                    # the button waits for Finance's live answer at most this long
PRESSES, PER_LINK = 8, 2                        # at the same time: in all, and for one link
MAX_ANSWER = 4096


class PayUnavailable(Exception):
    """No answer that can be used. The text is one of our own fixed words."""


@dataclass(frozen=True)
class Answer:
    word: str                                   # live | page | received | on_its_way | part | disputed | ended | unknown
    url: str = ""                               # only with ``page``


class PayClient:
    """The audit service's two routes for the payment link."""

    def __init__(self, base_url: str, token: str, transport: httpx.BaseTransport | None = None,
                 look_s: float = LOOK_S, start_s: float = START_S):
        self._base, self._look_s, self._start_s = base_url.rstrip("/"), look_s, start_s
        self._client = httpx.Client(headers={"Authorization": f"Bearer {token}"}, transport=transport, timeout=look_s,
                                    follow_redirects=False, trust_env=False)

    def look(self, token: str, opened: bool) -> Answer:
        return self._ask(LOOK, {"token": token, "opened": opened}, self._look_s, ("live",))

    def start(self, token: str) -> Answer:
        return self._ask(START, {"token": token}, self._start_s, ("page", *SAID))

    def _ask(self, path: str, body: dict, limit: float, words: tuple[str, ...]) -> Answer:
        until = time.monotonic() + limit
        try:
            with self._client.stream("POST", self._base + path, json=body,
                                     timeout=httpx.Timeout(limit, connect=min(limit, 5.0))) as r:
                got = bytearray()
                for chunk in r.iter_bytes():
                    got += chunk
                    if len(got) > MAX_ANSWER or time.monotonic() > until:
                        raise PayUnavailable("the answer is too long")
        except httpx.HTTPError as exc:
            raise PayUnavailable(f"the audit service is unreachable ({type(exc).__name__})") from None
        try:
            doc = json.loads(bytes(got))
        except (ValueError, RecursionError):
            doc = None
        if r.status_code == 404 and doc in ({"final": True}, {"final": False}) and type(doc["final"]) is bool:
            return Answer("ended" if doc["final"] else "unknown")
        if r.status_code != 200 or not isinstance(doc, dict) or doc.get("answer") not in words:
            raise PayUnavailable(f"the audit service answered {r.status_code}")
        if doc["answer"] != "page":
            return Answer(doc["answer"])
        if not isinstance(doc.get("url"), str) or not STRIPE.fullmatch(doc["url"]):
            raise PayUnavailable("the payment page is not at Stripe's address")
        return Answer("page", doc["url"])


# --- the words ---------------------------------------------------------------------------------------------------

def _page(title: str, *paragraphs: str, token: str = "", button: str = "", after: tuple[str, ...] = ()) -> V.Page:
    pg = V.Page(title)
    pg.add("<main>", None)
    pg.p("Z Best Media", "meta")
    pg.h1(title)
    for text in paragraphs:
        pg.p(text)
    if token:
        pg.add(f'<form method="post" action="/pay/{V.e(token)}"><p><button type="submit">{V.e(button)}</button></p></form>',
               button)
    for text in after:
        pg.p(text)
    pg.add("</main>", None)
    return pg


REPLY = "Questions? Reply to the email that brought you here."


def button_page(token: str) -> V.Page:
    return _page(
        "Go to your payment page",
        "Opening this page has not started a payment. The button takes you to Stripe, the company that handles our "
        "payments. There you see the amount before you decide to pay.",
        "You enter your card or bank details at Stripe only. We do not see them.",
        token=token, button="Continue to Stripe",
        after=("It can take up to a minute to open. The payment page's address begins with https://checkout.stripe.com/.",
               "Not now? Close this page and use the link in our email another time. It works for about two weeks after our "
               "first email, unless we send you a newer one.", REPLY))


def not_now_page(token: str) -> V.Page:
    return _page(
        "We cannot open the payment page right now",
        "This attempt has not charged you. Please wait a minute, then try again.",
        token=token, button="Try again",
        after=("If this goes on, reply to the email that brought you here.",))


ENDED = _page(
    "This payment link cannot be used",
    "It may have ended, or been replaced by a newer link. If you have already paid, there is nothing you need to do here.",
    "If you still want to pay, reply to the email that brought you here and we will help you.")
RECEIVED = _page("We have received your payment", "You do not need to pay again. We will write to you.", REPLY)
ON_ITS_WAY = _page("Your payment is on its way",
                   "A bank payment can take a few business days. You do not need to pay again. We will write to you.", REPLY)
PART = _page("Part of your payment is with us",
             "It does not cover the whole amount. This page cannot take the rest.",
             "Please reply to the email that brought you here, and we will sort it out with you.")
DISPUTED = _page("There is an open question about your payment",
                 "Until it is settled, nothing can be paid through this link.",
                 "Please reply to the email that brought you here, and we will sort it out with you.")
STORE_NO = _page("We cannot audit your store",
                 "We checked your store again before the payment. It is too large for this audit, or it does not sell in US "
                 "dollars. So we did not open a payment page, and this attempt has not charged you.",
                 "Please reply to the email that brought you here, and we will sort it out with you.")
STORE_RIGHT = _page("We cannot read your store at the moment",
                    "Before a payment we check that we can read your store. The connection or one of its read permissions is "
                    "missing now. So we did not open a payment page, and this attempt has not charged you.",
                    "Please check in your store's settings that our access is still there, then use the link in our email "
                    "again after about ten minutes. If you need help, reply to that email.")
SITE_NO = _page("We cannot audit your site",
                "We looked at your site again before the payment. It has more pages than this audit covers. So we did not open "
                "a payment page, and this attempt has not charged you.",
                "Please reply to the email that brought you here, and we will sort it out with you.")
SITE_RIGHT = _page("We cannot read your site at the moment",
                   "Before a payment we check that we can read your site. It did not answer us, or it turned our crawler away. "
                   "So we did not open a payment page, and this attempt has not charged you.",
                   "Please ask the person who looks after your site to let our crawler in, then use the link in our email "
                   "again after about ten minutes. If you need help, reply to that email.")
OUR_SIDE = _page("The payment page is closed for the moment",
                 "Something on our side is not ready, and we take no payment before it is. You did nothing wrong, and this "
                 "attempt has not charged you.",
                 "We have been told. Please use the link in our email again in a few hours.", REPLY)
SAID = {"received": RECEIVED, "on_its_way": ON_ITS_WAY, "part": PART, "disputed": DISPUTED, "store_no": STORE_NO,
        "store_right": STORE_RIGHT, "site_no": SITE_NO, "site_right": SITE_RIGHT, "our_side": OUR_SIDE}
BACK_PAGE = _page("You can close this page", "We will write to you.")
REFUSED = _page("This page did not open the payment page",
                "The request did not come from our own page. Open the link in our email and press the button there.")
WAIT = _page("Too many requests", "Please wait a while, then open the link in our email again.")


# --- the routes --------------------------------------------------------------------------------------------------

class PayPages:
    def __init__(self, app, settings: Settings, client: PayClient, monotonic: Callable[[], float]):
        self.app, self.s, self.client = app, settings, client
        # a scanner that opens the link does not use up the button's own limit, nor the other pages' calls
        self.by_link = {"look": Limiter(settings.token_per_hour, 3600, max_keys=5_000, clock=monotonic),
                        "press": Limiter(settings.token_per_hour, 3600, max_keys=5_000, clock=monotonic)}
        self.calls = Limiter(settings.legal_per_minute, 60, clock=monotonic)
        self.pressing: Counter[str] = Counter()                   # used on the server's one loop only
        self.threads = ThreadPoolExecutor(PRESSES, thread_name_prefix="pay")

    def _answer(self, status: int, page: V.Page, *extra: tuple[bytes, bytes]):
        csp = (b"content-security-policy",
               (f"default-src 'none'; style-src '{V.CSS_HASH}'; img-src 'none'; form-action 'self' "
                "https://checkout.stripe.com; base-uri 'none'; frame-ancestors 'none'").encode("ascii"))
        return self.app._page(status, page, [csp, (b"referrer-policy", b"no-referrer"), *extra])

    async def handle(self, scope, receive, method: str, path: str):
        if path == BACK:
            if method not in ("GET", "HEAD"):
                return self._method(b"GET, HEAD", "pay_back")
            return ("pay_back", *self._answer(200, BACK_PAGE))
        found = PAY_RE.match(path)
        if not found:
            return ("pay", *self._answer(404, ENDED))
        if method not in ("GET", "HEAD", "POST"):
            return self._method(b"GET, HEAD, POST", "pay")
        token, press = found.group(1), method == "POST"
        name = "pay_post" if press else "pay_get"
        if not LT.valid(token, self.s.report_link_key):           # a forged link asks nobody and counts for nobody
            return (name, *self._answer(404, ENDED))
        try:
            limited = self._limited(scope, token, "press" if press else "look")
            if limited:
                return (name, *limited)
            return (name, *(await self._press(scope, receive, token) if press else await self._look(method, token)))
        except PayUnavailable as exc:
            log.warning("%s: %s", name, exc)                      # our own fixed words
        except Exception as exc:  # noqa: BLE001 - only the type is logged; the general page would be another's words
            log.error("%s: unhandled %s", name, type(exc).__name__)
        return (name, *self._answer(503, not_now_page(token), (b"retry-after", b"60")))

    @staticmethod
    def _method(allow: bytes, name: str):
        return name, 405, [(b"allow", allow), (b"referrer-policy", b"no-referrer")], b""

    def _limited(self, scope, token: str, what: str):
        """As the report page: the address, the link, the ceiling, and only then the audit service. One thing differs: a
        link that was opened too often still shows its button, without asking. A scanner must not turn the client away; the
        page is the same for every link, and the press checks everything."""
        for limiter, key in ((self.app.by_ip, self.app.ip_key(scope)), (self.by_link[what], self.app.link_key(token)),
                             (self.calls, "global")):
            ok, retry = limiter.hit(key)
            if not ok and limiter is self.by_link["look"]:
                return self._answer(200, button_page(token))
            if not ok:
                return self._answer(429, WAIT, (b"retry-after", str(retry).encode()))
        return None

    async def _look(self, method: str, token: str):
        got = await asyncio.to_thread(self.client.look, token, method == "GET")
        return self._answer(200, button_page(token)) if got.word == "live" else self._answer(404, ENDED)

    async def _press(self, scope, receive, token: str):
        if (self.app._header(scope, b"sec-fetch-site") or "same-origin") not in ("same-origin", "none"):
            return self._answer(403, REFUSED)
        if await self.app._read_body(scope, receive) is None:      # the form is empty: whatever came is not read
            return self._answer(413, REFUSED)
        key = self.app.link_key(token)
        if self.pressing[key] >= PER_LINK or self.pressing.total() >= PRESSES:
            raise PayUnavailable("too many presses at once")
        self.pressing[key] += 1
        work = asyncio.get_running_loop().run_in_executor(self.threads, self.client.start, token)
        work.add_done_callback(lambda done: self._over(key, done))     # also when the client did not wait
        got = await asyncio.shield(work)
        if got.word == "page":
            return 303, [(b"location", got.url.encode("ascii")), (b"referrer-policy", b"no-referrer")], b""
        page = SAID.get(got.word)
        return self._answer(200, page) if page else self._answer(404, ENDED)

    def _over(self, key: str, done: asyncio.Future) -> None:
        self.pressing[key] -= 1
        if not self.pressing[key]:
            del self.pressing[key]
        if not done.cancelled():
            done.exception()                                      # read here, so that asyncio does not log it


__all__ = ["PayClient", "PayPages"]
