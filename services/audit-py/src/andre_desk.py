"""Andre's private routes at the audit desk, until the admin console has its screens (ADR 0056, "Andre's acts").

Every one needs this service's token (``Authorization: Bearer``) and Andre's own (``X-Andre-Approval-Token``), as at
Finance. Paths under ``/audit/v1/andre``; ``{n}`` is the order number, for example AJ-1F2E3D4C5B6A.
  GET  /orders              every order that is not finished: those that need him first
  GET  /orders/{n}          one order: where it stands, what it waits for, and ``acts``: what he can do now, each with
                            the fields to send, so an act always names the screen it was decided on
  GET  /orders/{n}/report   the report as the client would get it (``X-Report-SHA256``)
  POST /orders/{n}/acts     one of ``acts`` with ``request_id``, and ``reason`` or ``email`` where they belong
  POST /orders              a new order; the same one again is the same order
An order that went with a disk (``restored.py``) is in the list too; its one act is ``settled``.
  GET  /audit/v1/integrity  beside them, with the same two tokens: is this store whole? (``integrity.py``)
  POST /orders/{n}/cancel   the client's wish, taken down by Andre

The same ``request_id`` with the same content is done once, at any later time (``again: true``); with other content it
is refused. After ten wrong tokens in a quarter of an hour an address gets 429 until that time is over, also with the
right ones (``wrong_tokens.py``). Every answer has ``said``: a sentence for him. 503 means "not certain": the same
request may be sent again.
The log has the route and the status: never a token, a client, an address or a word of a body."""

from __future__ import annotations

import asyncio
import json
import logging
import re

import integrity
import plain_words as words
import states as st
from book import Job
from clock import iso
from desk import AuditDesk
from errors import AuditError, FounderRefused, Refused, Unavailable
from ports import No, Silent
from report_desk import _SECRET, _same
from worker import sow_number
from wrong_tokens import WrongTokens

PREFIX, INTEGRITY = "/audit/v1/andre", "/audit/v1/integrity"
MAX_BODY = 64 * 1024
BODY_TIMEOUT_S = 5.0
FIELDS = {"request_id", "act", "move", "number", "sha256", "hold", "finding", "reason", "email"}
_ORDER = re.compile(r"/orders/(AJ-[0-9A-F]{12})(/report|/acts|/cancel)?\Z")
PAGE_HEADERS = [
    (b"content-type", b"text/html; charset=utf-8"),
    (b"content-security-policy", b"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; sandbox"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-content-type-options", b"nosniff"),
]
log = logging.getLogger("audit.andre_desk")


class _Answer(Exception):
    def __init__(self, status: int, said: str, code: str):
        self.status, self.body = status, {"ok": False, "said": said, "code": code}
        self.headers: list[tuple[bytes, bytes]] = []


class AndreDesk:
    def __init__(self, desk: AuditDesk, service_token: str):
        if not _SECRET.match(service_token):
            raise ValueError("the service token must be 32 or more printable characters")
        self.desk, self._token = desk, service_token
        self.wrong = WrongTokens()

    async def __call__(self, scope, receive, send) -> None:
        route, headers = "none", [(b"content-type", b"application/json")]
        try:
            self._may_ask(scope)
            route, run = self._route(scope["method"], scope["path"].removeprefix(PREFIX), await self._body(receive))
            status, out = 200, await asyncio.to_thread(run)  # it may wait for the ledger or the disk
        except _Answer as a:
            status, out = a.status, a.body
            headers += a.headers
        except FounderRefused as e:
            status, out = 403, {"ok": False, "said": e.sentence, "code": e.reason}
        except Refused as e:
            status = {"NO_SUCH_JOB": 404, "ACT_FORM": 422, "ADDRESS_FORM": 422, "ORDER_FORM": 422}.get(e.reason, 409)
            out = {"ok": False, "said": e.sentence, "code": e.reason}
        except (AuditError, No, Silent) as e:  # the ledger, the disk or the clock; a broken log too
            status, out = 503, {"ok": False, "said": words.NOT_SURE, "code": getattr(e, "reason", None) or e.code}
        except Exception as e:  # noqa: BLE001 - only the type is logged, never input
            log.error("unhandled %s", type(e).__name__)
            status, out = 503, {"ok": False, "said": words.NOT_SURE, "code": "ERROR"}
        if isinstance(out, tuple):
            data, sha256 = out
            headers = [*PAGE_HEADERS, (b"x-report-sha256", sha256.encode())]
        else:
            data = json.dumps(out).encode()
        headers += [(b"cache-control", b"no-store"), (b"content-length", str(len(data)).encode())]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": data})
        log.info("andre %s %d", route, status)

    # ---- who, what
    def _may_ask(self, scope) -> None:
        peer = scope.get("client")
        address = peer[0] if peer else "unknown"
        wait = self.wrong.wait(address)
        if wait:
            minutes = -(-wait // 60)
            time_ = "one minute" if minutes == 1 else f"{minutes} minutes"
            a = _Answer(429, words.TOO_MANY_WRONG.format(time=time_), "TOO_MANY_WRONG_TOKENS")
            a.headers = [(b"retry-after", str(wait).encode())]
            raise a
        try:
            self._who(scope["headers"])
        except (_Answer, FounderRefused):
            if self.wrong.wrong(address):
                log.warning("too many wrong tokens from one address: it has to wait")
            raise

    def _who(self, headers: list) -> None:
        def one(name: bytes) -> str | None:
            found = [v.decode("latin-1") for k, v in headers if k == name]
            return found[0] if len(found) == 1 else None  # twice is as good as never

        if not _same(one(b"authorization") or "", f"Bearer {self._token}"):
            raise _Answer(401, "The desk does not know this caller. Nothing was done.", "UNAUTHORIZED")
        self.desk.founder.verify(one(b"x-andre-approval-token"))

    async def _body(self, receive) -> bytes:
        data = b""
        try:
            async with asyncio.timeout(BODY_TIMEOUT_S):
                while True:
                    msg = await receive()
                    data += msg.get("body") or b""
                    if len(data) > MAX_BODY:
                        raise _Answer(413, "This is too long. Nothing was done.", "TOO_LONG")
                    if msg["type"] != "http.request" or not msg.get("more_body"):
                        return data
        except TimeoutError:
            raise _Answer(408, "The request did not arrive whole. Nothing was done.", "SLOW_BODY") from None

    def _route(self, method: str, path: str, raw: bytes):
        if path == INTEGRITY:
            if method != "GET":
                raise _Answer(405, "This is not possible here.", "METHOD")
            return "integrity", lambda: integrity.check(self.desk)
        if path == "/orders":
            if method == "GET":
                return "list", self._list
            if method == "POST":
                return "order", lambda: self._take(_object(raw, "ORDER_FORM"))
            raise _Answer(405, "This is not possible here.", "METHOD")
        m = _ORDER.match(path)
        if not m:
            raise _Answer(404, words.refusal("NO_SUCH_JOB"), "NO_SUCH_JOB")
        number, what = m[1], (m[2] or "/show")[1:]
        if method != ("POST" if what in ("acts", "cancel") else "GET"):
            raise _Answer(405, "This is not possible here.", "METHOD")
        if number not in map(sow_number, self.desk.book.jobs) and (gone := self._gone(number)):
            if what == "show":
                return what, lambda: self._show_lost(gone)
            if what == "acts":
                return what, lambda: self._settle(gone, _object(raw, "ACT_FORM"))
        run = {
            "show": lambda: self._show(self._find(number)),
            "report": lambda: self._report(self._find(number)),
            "acts": lambda: self._act(self._find(number), _object(raw, "ACT_FORM")),
            "cancel": lambda: self._cancel(self._find(number)),
        }[what]
        return what, run

    def _find(self, number: str) -> Job:
        for j in list(self.desk.book.jobs.values()):
            if sow_number(j.id) == number:
                return j
        raise Refused("NO_SUCH_JOB")

    def _gone(self, number: str) -> str | None:
        return next((job for job in list(self.desk.book.lost.orders) if sow_number(job) == number), None)

    # ---- reads
    def _list(self) -> dict:
        rows = [self._show(j) for j in list(self.desk.book.jobs.values()) if not j.at_rest]
        rows += [self._show_lost(job) for job in list(self.desk.book.lost.orders)]
        return {"ok": True, "orders": sorted(rows, key=lambda r: (not r["needs_you"], r["since"] or ""))}

    def _show(self, j: Job) -> dict:
        view = self.desk.view(j.id)
        waits = []
        also = [c for c in view["waits_for"] if not j.hold or c != j.hold_detail]  # the hold says that one already
        for cause in dict.fromkeys([*([j.hold] if j.hold else []), *also]):
            w = words.plain(cause, j.hold_detail if cause == j.hold else None)
            waits.append(
                {"what": w.subject, "happened": w.happened, "do": w.do, "otherwise": w.otherwise, "code": cause}
            )
        return {
            "ok": True,
            "order": sow_number(j.id),
            "client": j.client,
            "product": j.product,
            "stands": words.STATES[j.state],
            "state": j.state,
            "since": iso(j.since) if j.since else None,
            "needs_you": any(w["code"] not in words.NO_STEP for w in waits),
            "waits": waits,
            "acts": self._possible(j),
        }

    def _show_lost(self, job: str) -> dict:
        order_id, client, state = self.desk.book.lost.orders[job]
        w = words.plain("ORDER_LOST", words.STATES[state])
        return {
            "ok": True,
            "order": sow_number(job),
            "client": client,
            "order_id": order_id,  # the same one brings the order back
            "stands": "went with the disk; it had come to this point: " + words.STATES[state],
            "state": "LOST",
            "since": None,
            "needs_you": True,
            "waits": [
                {"what": w.subject, "happened": w.happened, "do": w.do, "otherwise": w.otherwise, "code": "ORDER_LOST"}
            ],
            "acts": {"settled": {"act": "settled"}},
        }

    def _settle(self, job: str, body: dict) -> dict:
        if set(body) != {"act", "request_id"} or body["act"] != "settled":
            raise Refused("ACT_FORM")
        again = self.desk.settle_lost(self.desk.founder.token, job)
        said = words.DONE_BEFORE if again else words.SETTLED
        return {"ok": True, "again": again, "said": said, "order": sow_number(job)}

    def _possible(self, j: Job) -> dict[str, dict]:
        """What the desk would take now. It judges each act again when it comes."""
        base = {"move": j.n, "number": j.acts + 1}
        out: dict[str, dict] = {}
        if j.finding is not None:
            out["seen"] = {"act": "seen", **base, "finding": j.finding}
        if j.ended:
            return out
        if j.hold is not None:
            out["continue"] = {"act": "continue", **base, "hold": j.hold_no}
        if j.act and j.act.what == "stop":
            return out
        if not isinstance(st.outcome(j.state, st.EV_STOP), st.Refuse):
            out["stop"] = {"act": "stop", **base, "reason": "ANDRE_STOPS_IT"}
        if j.state == st.RELEASE and j.report_sha and not j.act:
            out["release"] = {"act": "release", **base, "sha256": j.report_sha}
            if j.rejects < 2:
                out["reject"] = {"act": "reject", **base, "sha256": j.report_sha}
        if not isinstance(st.outcome(j.state, st.EV_ADDRESS), st.Refuse) and not j.stopped and self._in_time(j):
            out["address"] = {"act": "address", **base, "reason": "ADDRESS_CORRECTED"}
        return out

    def _in_time(self, j: Job) -> bool:
        try:
            self.desk.not_over(j)
        except (Refused, Unavailable):
            return False
        return True

    def _report(self, j: Job) -> tuple[bytes, str]:
        if not j.report_sha or j.wiped:
            raise Refused("NO_REPORT")
        return self.desk.near.files.get(j.id, "report", j.report_sha), j.report_sha

    # ---- what changes something
    def _act(self, j: Job, body: dict) -> dict:
        if (
            not set(body) <= FIELDS
            or not isinstance(body.get("request_id"), str)
            or not isinstance(body.get("act"), str)
        ):
            raise Refused("ACT_FORM")
        request, what = body.pop("request_id"), body.pop("act")
        move, number = body.pop("move", None), body.pop("number", None)
        paid = j.money_seen
        token = self.desk.founder.token  # it was compared above; the desk compares again
        if what == "address":
            if set(body) - {"email", "reason"}:
                raise Refused("ACT_FORM")
            email, reason = body.get("email"), body.get("reason", "ADDRESS_CORRECTED")
            again = self.desk.correct_address(token, j.id, move, email, reason, number=number, request=request)
        else:
            if "email" in body or not all(isinstance(body.get(k, ""), str) for k in ("sha256", "reason")):
                raise Refused("ACT_FORM")
            again = self.desk.act(token, what, j.id, move, number=number, request=request, **body)
        said = words.DONE["stop_paid" if what == "stop" and paid else what]
        return {"ok": True, "again": again, "said": words.DONE_BEFORE if again else said, "order": sow_number(j.id)}

    def _take(self, order: dict) -> dict:
        number = sow_number(self.desk.take(order))
        return {"ok": True, "said": f"The order is taken. Its number is {number}.", "order": number}

    def _cancel(self, j: Job) -> dict:
        self.desk.cancel(j.id)
        return {"ok": True, "said": "The client's wish to cancel is written down.", "order": sow_number(j.id)}


def _object(raw: bytes, code: str) -> dict:
    try:
        got = json.loads(raw)
    except (ValueError, RecursionError):
        raise Refused(code) from None
    if not isinstance(got, dict):
        raise Refused(code)
    return got
