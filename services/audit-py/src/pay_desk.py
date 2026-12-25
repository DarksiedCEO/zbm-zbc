"""The portal's private routes for the payment link, beside the report's one (``report_desk.py``: who may ask, limits, log).

``POST /audit/v1/portal/payments/look``  ``{"token": "...", "opened": true}``  does the link still work? Asks no neighbour
  200  ``{"answer": "live"}``
``POST /audit/v1/portal/payments/start`` ``{"token": "..."}``  the client pressed the button
  200  ``{"answer": "page", "url": "https://checkout.stripe.com/..."}``, or ``{"answer": WORD}``:
       ``received``, ``on_its_way``, ``part`` (not all of it is here), ``disputed``
Both:
  404  ``{"final": true}`` the link has ended and will not come back; ``{"final": false}`` unknown token
  503  not now: ask again, with the same token. Never means "ended"

A press can take a minute, because Finance asks Stripe. So presses have threads of their own, and no more than ``AT_ONCE``
of them: the report page and the look never wait for one. The page's address is in the answer only, never in a log."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pay_link as P
from links import ReportLinks
from net_portal import Knock
from report_desk import PATH, ReportDesk, no

LOOK, START = "/audit/v1/portal/payments/look", "/audit/v1/portal/payments/start"
AT_ONCE = 8


class PortalDesk(ReportDesk):
    names = {PATH: "report_open", LOOK: "pay_look", START: "pay_start"}

    def __init__(self, links: ReportLinks, pay: P.PayLinks, portal_token: str, knock: Knock | None = None):
        super().__init__(links, portal_token, knock)
        self._pay, self._pressing = pay, 0  # counted on the server's one loop
        self._threads = ThreadPoolExecutor(AT_ONCE, thread_name_prefix="pay")

    async def _answer(self, scope, receive):
        path = scope["path"]
        if path not in (LOOK, START):
            return await super()._answer(scope, receive)
        refused = self._refused(scope, path)
        if refused:
            return refused
        fields = {"token": str, "opened": bool} if path == LOOK else {"token": str}
        req, bad = await self._request(receive, **fields)
        if bad:
            return bad
        if self._knock is not None and self._knock.is_ours(req["token"]):  # our own test of the portal: nobody's link
            return no(404, "test", final=True)
        if path == LOOK:
            word, url = await asyncio.to_thread(self._pay.look, req["token"], count=req["opened"]), None
        else:
            word, url = await self._press(req["token"])
        if word in (P.ENDED, P.UNKNOWN):
            return no(404, word, final=word == P.ENDED)
        if word == P.NOT_NOW:
            return no(503, word)
        return no(200, word, answer=word, **({"url": url} if url else {}))

    async def _press(self, token: str) -> tuple[P.Word, str | None]:
        if self._pressing >= AT_ONCE:
            return P.NOT_NOW, None
        self._pressing += 1
        # counted down when the thread is done, also when the portal has stopped waiting
        work = asyncio.get_running_loop().run_in_executor(self._threads, self._pay.start, token)
        work.add_done_callback(self._done)
        return await asyncio.shield(work)

    def _done(self, work: asyncio.Future) -> None:
        self._pressing -= 1
        if not work.cancelled():
            work.exception()  # read, so that asyncio logs nothing of it by itself
