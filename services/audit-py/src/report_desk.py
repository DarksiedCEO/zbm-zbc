"""The one private route the client portal may ask: the report behind a link.

``POST /audit/v1/portal/reports/open`` ``{"token": "...", "opened": true}``, ``Authorization: Bearer <portal token>``
  200  the report's bytes (text/html), ``X-Report-SHA256``
  404  ``{"final": true}`` the link has ended and will not come back; ``{"final": false}`` unknown token
  503  cannot say now

It is an ASGI app without a framework, mounted in the audit job's process: whether a link is live is in the job's log,
and one process alone holds that log. It logs the route, the status and a fixed word: never a token, a client or any
content."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re

from links import CannotSay, Ended, ReportLinks
from net_portal import Knock

PATH = "/audit/v1/portal/reports/open"
MAX_BODY = 1024
BODY_TIMEOUT_S = 5.0
_SECRET = re.compile(r"[\x21-\x7e]{32,512}\Z")
log = logging.getLogger("audit.report_desk")


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(hashlib.sha256(a.encode("utf-8", "replace")).digest(),
                               hashlib.sha256(b.encode("utf-8", "replace")).digest())


def no(status: int, word: str, **more):
    return status, [], json.dumps(more or {"detail": word}).encode(), word


class ReportDesk:
    names = {PATH: "report_open"}  # for the log

    def __init__(self, links: ReportLinks, portal_token: str, knock: Knock | None = None):
        if not _SECRET.match(portal_token):
            raise ValueError("the portal's token must be 32 or more printable characters")
        self._links, self._token, self._knock = links, portal_token, knock

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                kind = (await receive())["type"]
                await send({"type": f"{kind}.complete"})
                if kind == "lifespan.shutdown":
                    return
        if scope["type"] != "http":
            return
        try:
            status, headers, body, word = await self._answer(scope, receive)
        except Exception as exc:  # noqa: BLE001 - only the type is logged, never input
            log.error("unhandled %s", type(exc).__name__)
            status, headers, body, word = 503, [], b'{"detail":"cannot say"}', "error"
        ctype = [] if any(k == b"content-type" for k, _ in headers) else [(b"content-type", b"application/json")]
        await send({"type": "http.response.start", "status": status,
                    "headers": headers + ctype + [(b"cache-control", b"no-store"),
                                                  (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
        log.info("%s %d %s", self.names.get(scope["path"], "other"), status, word)

    async def _body(self, receive) -> bytes | None:
        data = b""
        async with asyncio.timeout(BODY_TIMEOUT_S):
            while True:
                msg = await receive()
                if msg["type"] != "http.request":
                    return None
                data += msg.get("body") or b""
                if len(data) > MAX_BODY:
                    return None
                if not msg.get("more_body"):
                    return data

    def _refused(self, scope, path: str):
        """The answer to a caller who may not ask here, or None."""
        auth = [v.decode("latin-1") for k, v in scope["headers"] if k == b"authorization"]
        if len(auth) != 1 or not _same(auth[0], f"Bearer {self._token}"):
            return no(401, "unauthorized")
        if scope["path"] != path:
            return no(404, "no such route")
        return no(405, "method") if scope["method"] != "POST" else None

    async def _request(self, receive, **fields: type):
        """The body with exactly these fields, or the answer to give instead."""
        try:
            raw = await self._body(receive)
        except TimeoutError:
            return None, no(408, "slow body")
        try:
            req = json.loads(raw or b"")
            if set(req) != set(fields) or any(type(req[k]) is not t for k, t in fields.items()):
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            return None, no(422, "not a request")
        return req, None

    async def _answer(self, scope, receive):
        refused = self._refused(scope, PATH)
        if refused:
            return refused
        req, bad = await self._request(receive, token=str, opened=bool)
        if bad:
            return bad
        if self._knock is not None and self._knock.is_ours(req["token"]):    # our own test of the portal: nobody's link
            return no(404, "test", final=True)
        try:
            got = await asyncio.to_thread(self._links.open, req["token"], count=req["opened"])
        except CannotSay as exc:
            log.warning("cannot say: %s", exc)      # our own fixed words
            return no(503, "cannot say")
        if got is None:
            return no(404, "unknown", final=False)
        if isinstance(got, Ended):
            return no(404, "ended", final=True)
        page, sha256 = got
        return 200, [(b"content-type", b"text/html; charset=utf-8"),
                     (b"x-report-sha256", sha256.encode())], page, "open"
