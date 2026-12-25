"""The one private route the client portal may ask: the report behind a link.

``POST /audit/v1/portal/reports/open`` ``{"token": "...", "opened": true}``, ``Authorization: Bearer <portal token>``
  200  the report's bytes (text/html), ``X-Report-SHA256``
  404  ``{"final": true}`` the link has ended and will not come back; ``{"final": false}`` unknown token
  503  cannot say now

It is an ASGI app without a framework, so the audit service can mount it. ``python3 -m report_desk`` runs it alone.
It logs the route, the status and a fixed word: never a token, a client or any content."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import sys

import link_tag
from kept_files import CannotSay, KeptFiles
from report_links import Link, ReportLinks

PATH = "/audit/v1/portal/reports/open"
MAX_BODY = 1024
BODY_TIMEOUT_S = 5.0
_SECRET = re.compile(r"[\x21-\x7e]{32,512}\Z")
log = logging.getLogger("audit.report_desk")


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(hashlib.sha256(a.encode("utf-8", "replace")).digest(),
                               hashlib.sha256(b.encode("utf-8", "replace")).digest())


class ReportDesk:
    def __init__(self, links: ReportLinks, portal_token: str):
        if not _SECRET.match(portal_token):
            raise ValueError("the portal's token must be 32 or more printable characters")
        self._links, self._token = links, portal_token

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
        log.info("report_open %d %s", status, word)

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

    async def _answer(self, scope, receive):
        def no(status: int, word: str, **more):
            return status, [], json.dumps(more or {"detail": word}).encode(), word

        auth = [v.decode("latin-1") for k, v in scope["headers"] if k == b"authorization"]
        if len(auth) != 1 or not _same(auth[0], f"Bearer {self._token}"):
            return no(401, "unauthorized")
        if scope["path"] != PATH:
            return no(404, "no such route")
        if scope["method"] != "POST":
            return no(405, "method")
        try:
            raw = await self._body(receive)
        except TimeoutError:
            return no(408, "slow body")
        try:
            req = json.loads(raw or b"")
            token, opened = req["token"], req["opened"]
            if set(req) != {"token", "opened"} or not isinstance(token, str) or not isinstance(opened, bool):
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            return no(422, "not a request")
        try:
            got = await asyncio.to_thread(self._links.open, token, count=opened)
        except CannotSay as exc:
            log.warning("cannot say: %s", exc)      # our own fixed words
            return no(503, "cannot say")
        if got is None:
            return no(404, "unknown", final=False)
        if isinstance(got, Link):
            return no(404, "ended", final=True)
        page, link = got
        return 200, [(b"content-type", b"text/html; charset=utf-8"),
                     (b"x-report-sha256", link.report_sha256.encode())], page, "open"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
                        stream=sys.stdout)
    env = {k: os.environ.get(k, "") for k in ("AUDIT_DATA_DIR", "AUDIT_PORTAL_TOKEN", "AUDIT_REPORT_LINK_KEY")}
    missing = [k for k, v in env.items() if not v or "{{" in v]
    if missing or env["AUDIT_PORTAL_TOKEN"] == env["AUDIT_REPORT_LINK_KEY"]:
        print(f"refusing to start: {', '.join(missing) or 'the token and the link key must differ'}"
              f"{' not set' if missing else ''}", file=sys.stderr)
        return 1
    try:
        port = int(os.environ.get("AUDIT_PORT", "8490"))
        key = env["AUDIT_REPORT_LINK_KEY"].encode("ascii")
        app = ReportDesk(ReportLinks(KeptFiles(env["AUDIT_DATA_DIR"]), key), env["AUDIT_PORTAL_TOKEN"])
    except (ValueError, CannotSay) as exc:
        print(f"refusing to start: {exc if isinstance(exc, CannotSay) else 'a setting is not valid'}", file=sys.stderr)
        return 1
    log.info("report links: format version %d, key id %s", link_tag.VERSION, link_tag.key_id(key))
    import uvicorn
    uvicorn.run(app, host=os.environ.get("AUDIT_BIND_ADDR", "127.0.0.1"), port=port, http="h11", access_log=False,
                server_header=False, proxy_headers=False, limit_concurrency=32, timeout_keep_alive=5,
                h11_max_incomplete_event_size=16 * 1024, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
