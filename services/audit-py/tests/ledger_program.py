"""ledger-rust in Python, as far as this service asks it: the rules, answers and field names of ``src/event.rs`` and
``src/bin/server.rs``. ``QUESTIONS`` is what both must answer alike: the tests ask this program,
``devtools/live_run.py`` asks the real binary too and compares, field by field."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from email.utils import format_datetime

import httpx

TOKEN = "test-ledger-token-of-the-audit-desk-do-not-use"
FIELDS = ("event_id", "department", "event_type", "actor", "subject_id", "payload_sha256", "summary")
_ID, _SLUG = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z"), re.compile(r"[a-z0-9_]{1,64}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")


class LedgerProgram:
    def __init__(self, now=lambda: datetime.now(timezone.utc)):
        self.entries: list[dict] = []
        self.now = now
        self.says_time = True
        self.lose = 0  # so many answers are lost after the record is made

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        status, body = self.answer(req.method, req.url.path, req.url.query.decode(), req.headers, req.content)
        if self.lose:
            self.lose -= 1
            raise httpx.ReadTimeout("the answer is lost")
        when = {"Date": format_datetime(self.now(), usegmt=True)} if self.says_time else {}
        return httpx.Response(status, json=body, headers=when)

    def answer(self, method, path, query, headers, content):
        if headers.get("authorization") != f"Bearer {TOKEN}":
            return 401, {"error": "missing, malformed, or invalid Authorization header (expected: Bearer <token>)"}
        if (method, path) == ("POST", "/ledger/events") and not query:
            return self._event(content)
        if (method, path) == ("GET", "/ledger/entries"):
            return self._entries(query)
        return 404, {"error": "not found"}

    def _event(self, content):
        try:
            e = json.loads(content)
        except ValueError:
            return 400, {"error": "invalid event"}
        fine = (
            isinstance(e, dict)
            and set(e) == set(FIELDS)
            and all(isinstance(v, str) for v in e.values())
            and _ID.match(e["event_id"])
            and _ID.match(e["subject_id"])
            and all(_SLUG.match(e[k]) for k in ("department", "event_type", "actor"))
            and _SHA.match(e["payload_sha256"])
            and 1 <= len(e["summary"]) <= 280
            and not re.search(r"[\x00-\x1f\x7f-\x9f]", e["summary"])
        )
        if not fine:
            return 400, {"error": "invalid event"}
        if e["department"] != "audit_desk":
            return 403, {"error": "may not write events for this department"}
        held = next((x for x in self.entries if x["event_id"] == e["event_id"]), None)
        if held:
            if {k: held[k] for k in FIELDS} != e:
                return 409, {"error": "is already recorded with different content", "event_id": e["event_id"]}
            return 200, held
        prev = self.entries[-1]["hash"] if self.entries else "0" * 64
        at = self.now().isoformat(timespec="microseconds").replace("+00:00", "123Z")  # chrono writes nanoseconds
        new = {"kind": "event", "seq": len(self.entries), **e, "recorded_at": at, "prev_hash": prev}
        new["hash"] = hashlib.sha256(json.dumps(new, sort_keys=True).encode()).hexdigest()
        self.entries.append(new)
        return 201, new

    def _entries(self, query):
        want = {"limit": "1000"}
        for pair in query.split("&") if query else []:
            k, _, v = pair.partition("=")
            slug = k in ("department", "event_type") and _SLUG.match(v)
            if not (slug or (k in ("after_seq", "limit") and v.isdigit())) or (
                k == "limit" and not 0 < int(v) <= 10_000
            ):
                return 400, {"error": "bad query"}
            want[k] = v
        if want.get("department", "audit_desk") != "audit_desk":
            return 403, {"error": "may not read this department"}
        out = [
            e
            for e in self.entries
            if e["seq"] > int(want.get("after_seq", "-1"))
            and want.get("event_type", e["event_type"]) == e["event_type"]
        ]
        return 200, out[: int(want["limit"])] if query else out


def event(**more) -> dict:
    return {
        "event_id": "aj-log.q.1",
        "department": "audit_desk",
        "event_type": "log_anchor",
        "actor": "audit_desk",
        "subject_id": "log:q",
        "payload_sha256": "a" * 64,
        "summary": "format #1",
        **more,
    }


AUTH = {"Authorization": f"Bearer {TOKEN}"}
# (method, path with query, headers, body): asked in this order of a new ledger
QUESTIONS = [
    ("POST", "/ledger/events", AUTH, event()),
    ("POST", "/ledger/events", AUTH, event()),
    ("POST", "/ledger/events", AUTH, event(summary="another")),
    ("POST", "/ledger/events", AUTH, event(event_id="aj-log.q.2", summary="beat #2")),
    ("POST", "/ledger/events", AUTH, event(event_id="aj.aj-1.1", event_type="audit_job_moved", summary="a to b")),
    ("POST", "/ledger/events", {}, event(event_id="aj-log.q.3")),
    ("POST", "/ledger/events", {"Authorization": "Bearer " + "x" * 40}, event(event_id="aj-log.q.3")),
    ("POST", "/ledger/events", AUTH, event(department="finance", event_id="aj-log.q.3")),
    ("POST", "/ledger/events", AUTH, event(event_id="a b")),
    ("POST", "/ledger/events", AUTH, event(event_id="x" * 129)),
    ("POST", "/ledger/events", AUTH, event(payload_sha256="A" * 64)),
    ("POST", "/ledger/events", AUTH, event(summary="")),
    ("POST", "/ledger/events", AUTH, event(summary="a\nb")),
    ("POST", "/ledger/events", AUTH, {**event(), "more": 1}),
    ("GET", "/ledger/entries?department=audit_desk&event_type=log_anchor&limit=5000", AUTH, None),
    ("GET", "/ledger/entries?department=audit_desk&event_type=log_anchor&limit=1", AUTH, None),
    ("GET", "/ledger/entries?department=audit_desk&event_type=log_anchor&limit=1&after_seq=0", AUTH, None),
    ("GET", "/ledger/entries?department=audit_desk&event_type=log_anchor&limit=5&after_seq=99", AUTH, None),
    ("GET", "/ledger/entries", AUTH, None),
    ("GET", "/ledger/entries?department=finance", AUTH, None),
    ("GET", "/ledger/entries?limit=0", AUTH, None),
    ("GET", "/ledger/entries?limit=10001", AUTH, None),
    ("GET", "/ledger/entries?nonsense=1", AUTH, None),
    ("GET", "/ledger/entries", {}, None),
    ("GET", "/ledger/events", AUTH, None),
]


def comparable(status: int, body) -> tuple:
    """An answer without what must differ from run to run (time, hashes) and without the words of an error."""
    if status >= 400:
        return status, sorted(body)
    strip = ("recorded_at", "hash", "prev_hash")
    rows = body if isinstance(body, list) else [body]
    cut = [{**{k: v for k, v in e.items() if k not in strip}, "has": sorted(set(strip) & set(e))} for e in rows]
    return status, cut if isinstance(body, list) else cut[0]
