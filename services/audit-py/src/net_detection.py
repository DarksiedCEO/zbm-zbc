"""detection-py (its ``api.py``): is the store connected, read the store, make the client's report. Every request is
signed for this one caller (ADR 0055, ``svc_identity.py`` there), so detection must run with service identity
``dual`` or ``on``. A key proves only who asks: which routes that is, detection decides.

Every reason that detection can give is in exactly one of three groups. Any other word is no answer, never a no."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx

from net import MIB, Answer, Net
from ports import No, NotYet, Page, Silent, code

SCHEME, AUDIENCE, CALLER = "ZBM-SVCID-HMAC-SHA256-v1", "detection-py", "audit_desk"
STATUS_S, SYNC_S, REPORT_S, MEASURE_S = (
    15.0,
    240.0,
    120.0,
    60.0,
)  # detection ends a read of the store itself after 120 s
PAGE_MAX = 20 * MIB
_KID, _KEY = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z"), re.compile(r"[0-9a-f]{64}\Z")

NEXT, SOON, HOUR, LONG = timedelta(minutes=2), timedelta(minutes=10), timedelta(hours=1), timedelta(hours=6)
# somebody has to do something first, or another read has to end: asked again after this time, for as long as it takes
WAIT = {
    "STORE_READ_NOT_FINISHED": NEXT,  # a big store: the read goes on where it was at the next question
    "STORE_SYNC_IN_PROGRESS": SOON,
    "STORE_SYNC_CAPACITY": SOON,
    "STORE_READS_DISABLED": HOUR,  # the kill switch
    "AUDIT_CHECKS_OFF": HOUR,  # a check of the audit was switched off after the client had paid
    "CONNECTIONS_NOT_CONFIGURED": HOUR,  # detection says it as a reason too, not only as "because"
    "NOT_CONNECTED": HOUR,
    "COMPLIANCE_NOT_ACTIVATED": HOUR,
    "STORE_CONFIG_INVALID": HOUR,
    "STORE_CREDENTIAL_UNREADABLE": HOUR,
    "STORE_BUDGET_EXHAUSTED": LONG,  # it counts by the UTC day
    # each of these used one of the few reads of the day
    "STORE_AUTH_REFUSED": LONG,
    "STORE_SHOP_UNAVAILABLE": LONG,
    "STORE_SCOPE_MISSING": LONG,
    "STORE_TOKEN_HAS_WRITE_SCOPE": LONG,
    "STORE_TOKEN_EXCESS_SCOPE": LONG,
}
OUR_FAULT = "CONNECTIONS_NOT_CONFIGURED"  # "because" of a NOT_CONNECTED: the client can do nothing about it
QUIET = frozenset(
    {"STORE_READ_NOT_FINISHED", "STORE_SYNC_IN_PROGRESS", "STORE_SYNC_CAPACITY"}
)  # they end by themselves: no word to Andre
# the same question gets the same answer: Andre decides
NO = frozenset(
    {
        "STORE_CURRENCY_UNSUPPORTED",
        "STORE_SHOP_MISMATCH",
        "STORE_QUERY_TOO_COSTLY",
        "STORE_COST_BUDGET_EXHAUSTED",
        "STORE_SNAPSHOT_TOO_LARGE",
        "STORE_API_VERSION_MISMATCH",
    }
)
SILENT = frozenset(
    {
        "LEDGER_UNAVAILABLE",
        "LEDGER_COMPLETION_UNRECORDED",
        "COMPLIANCE_UNAVAILABLE",
        "NOT_SYNCED",
        "SNAPSHOT_STALE",
        "STORE_UNAVAILABLE",
        "STORE_DEADLINE_EXCEEDED",
        "STORE_THROTTLED",
        "STORE_RESPONSE_INVALID",
        "STORE_REGISTRATION_CHANGED",
    }
)


def meaning(reason: str) -> No | NotYet | Silent:
    if reason in WAIT:
        return NotYet(reason, WAIT[reason], alert=reason not in QUIET)
    return No(reason) if reason in NO else Silent(reason)


def reason_of(a: Answer, *path: str, any_word: bool = False) -> str | None:
    """The reason word at this place of a refusal, or None. ``any_word``: also one that is not written as our codes."""
    try:
        got: Any = a.json()
    except Silent:
        return None
    for name in path:
        got = got.get(name) if isinstance(got, dict) else None
    return got if isinstance(got, str) and (any_word or code(got) == got) else None


def _seconds_left(a: Answer) -> int | None:
    """What detection says that is left of a read that goes on; None: it does not know, or says nothing of the kind."""
    got: Any = a.json()
    for name in ("detail", "progress", "seconds_left"):
        got = got.get(name) if isinstance(got, dict) else None
    return got if type(got) is int and got >= 0 else None


class HttpDetection:
    def __init__(
        self,
        base_url: str,
        kid: str,
        key: str,
        transport: httpx.BaseTransport | None = None,
        now: Callable[[], float] = time.time,
        cut: threading.Event | None = None,
    ):
        if not _KID.match(kid) or not _KEY.match(key):
            raise ValueError("detection's key id or key has a wrong form")
        secret = bytes.fromhex(key)

        def sign(method: str, path: str, data: bytes) -> dict[str, str]:
            at, nonce = str(int(now())), secrets.token_hex(16)
            digest = hashlib.sha256(data).hexdigest()
            text = "\n".join((SCHEME, AUDIENCE, CALLER, kid, at, nonce, method, path, digest))
            return {
                "X-ZBM-Caller": CALLER,
                "X-ZBM-Key-Id": kid,
                "X-ZBM-Timestamp": at,
                "X-ZBM-Nonce": nonce,
                "X-ZBM-Signature": "v1=" + hmac.new(secret, text.encode(), hashlib.sha256).hexdigest(),
            }

        self._net = Net(base_url, {}, transport, sign, cut)

    def close(self) -> None:
        self._net.close()

    def _ask(self, method: str, path: str, *, limit: float, **more: Any) -> Answer:
        a = self._net.ask(method, path, limit=limit, reasons=True, **more)
        if a.status == 200:
            return a
        if a.status == 413:
            raise No("RESULT_TOO_LARGE")
        reason = reason_of(a, "detail", "reason")
        if reason == "NOT_CONNECTED" and reason_of(a, "detail", "because") == OUR_FAULT:
            raise NotYet(OUR_FAULT, HOUR)
        if reason and a.status not in (401, 403):
            said = meaning(reason)
            if isinstance(said, NotYet):
                said.seconds_left = _seconds_left(a)
            raise said
        raise Silent("NO_ANSWER" if a.status >= 500 else f"DETECTION_ANSWERS_{a.status}")

    def status(self, client: str) -> dict:
        return self._ask("GET", f"/stores/{client}/status", limit=STATUS_S).object()

    def sync(self, client: str) -> dict:
        return self._ask("POST", "/stores/sync", body={"client_id": client}, limit=SYNC_S).object()

    def measure(self, client: str, limit: float | None = None) -> dict:
        """How many orders the store has in the window, and whether a read of it can come to an end."""
        body = self._ask("POST", "/stores/measure", body={"client_id": client}, limit=limit or MEASURE_S).object()
        if body.get("readable") != "unknown":
            return body
        # not known: the reason says who has to do what, so it is what Andre reads and what the view shows
        why = OUR_FAULT if body.get("because") == OUR_FAULT else code(body.get("reason"))
        said = NotYet(why, HOUR) if why == OUR_FAULT or why in NO else meaning(why)
        known = why == OUR_FAULT or why in WAIT or why in NO or why in SILENT
        raise said if known else NotYet(why, HOUR)

    def report(self, client: str, result: bytes) -> bytes:
        body = {
            "client_id": client,
            "result_b64": base64.b64encode(result).decode(),
            "result_sha256": hashlib.sha256(result).hexdigest(),
        }
        try:
            a = self._ask("POST", "/revenue-recovery/report", body=body, limit=REPORT_S, max_bytes=PAGE_MAX)
        except Silent as s:
            if s.code in ("REPORT_REFUSED", "RESULT_HASH_MISMATCH", "RESULT_NOT_READABLE"):
                raise No(s.code) from None  # final for these bytes
            raise
        if hashlib.sha256(a.body).hexdigest() != a.headers.get("X-Report-SHA256"):
            raise Silent("UNREADABLE")
        page, said = Page(a.body), a.headers.get("X-Report-Complete")
        page.complete = said if said in ("yes", "partly", "no") else None
        return page
