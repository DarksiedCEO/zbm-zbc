"""The evidence ledger over HTTP: ledger-rust ``POST /ledger/events`` and ``GET /ledger/entries`` (its ``server.rs``).

201: a new record, with the time the ledger wrote it. 200: it held the same record. 409: it holds another one under
this id, and only that means that this log cannot go on. A refused token, a refused department or a bad request (401,
403, 400) is a wrong setting: nothing was recorded, nothing is broken, and the job waits like for a ledger that does
not answer."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from clock import parse_iso
from ledger import ACTOR, DEPARTMENT, LedgerRefused, LedgerSilent
from net import MIB, Net
from ports import Silent

WRITE_S, READ_S = 10.0, 60.0
PAGE = 3000  # one page stays under the 4 MiB that the backup's relay lets through


class HttpLedger:
    def __init__(self, base_url: str, token: str, transport: httpx.BaseTransport | None = None):
        self._net = Net(base_url, {"Authorization": f"Bearer {token}"}, transport)
        self.why = ""  # the status of the last refusal that is a setting, for ``health``

    def close(self) -> None:
        self._net.close()

    def record(
        self, event_id: str, event_type: str, subject_id: str, payload_sha256: str, summary: str
    ) -> datetime | None:
        event = {
            "event_id": event_id,
            "department": DEPARTMENT,
            "event_type": event_type,
            "actor": ACTOR,
            "subject_id": subject_id,
            "payload_sha256": payload_sha256,
            "summary": summary,
        }
        try:
            a = self._net.ask("POST", "/ledger/events", body=event, limit=WRITE_S)
            if a.status == 409:
                raise LedgerRefused(event_id)
            if a.status not in (200, 201):
                self.why = f"LEDGER_ANSWERS_{a.status}"
                raise LedgerSilent()
            held = a.object()
            if any(held.get(k) != v for k, v in event.items()):
                raise LedgerSilent()  # not an answer to this question
            self.why = ""
            return parse_iso(held.get("recorded_at")) if a.status == 201 else None
        except (Silent, ValueError):
            raise LedgerSilent() from None

    def time(self) -> datetime | None:
        """The ``Date`` of an answer to a question about our own records that finds none. A refused token is silence."""
        query = f"?department={DEPARTMENT}&event_type=log_anchor&limit=1&after_seq={10**15}"
        try:
            a = self._net.ask("GET", "/ledger/entries" + query, limit=WRITE_S)
        except Silent:
            raise LedgerSilent() from None
        if a.status != 200:
            self.why = f"LEDGER_ANSWERS_{a.status}"
            raise LedgerSilent()
        try:
            at = parsedate_to_datetime(a.headers["Date"])
            return at.astimezone(timezone.utc) if at.tzinfo else None
        except (KeyError, ValueError):
            return None

    def entries(self) -> list[dict]:
        """Every log anchor of this department, page by page. A page that does not go on is no answer."""
        out: list[dict] = []
        after = ""
        try:
            while True:
                query = f"?department={DEPARTMENT}&event_type=log_anchor&limit={PAGE}{after}"
                a = self._net.ask("GET", "/ledger/entries" + query, limit=READ_S, max_bytes=16 * MIB)
                if a.status != 200:
                    self.why = f"LEDGER_ANSWERS_{a.status}"
                    raise LedgerSilent()
                page = a.json()
                if not isinstance(page, list):
                    raise LedgerSilent()
                for e in page:
                    seq, before = e["seq"], out[-1]["seq"] if out else -1
                    if type(seq) is not int or seq <= before or e["department"] != DEPARTMENT:
                        raise LedgerSilent()
                    out.append(
                        {k: e[k] for k in ("seq", "event_id", "event_type", "subject_id", "payload_sha256", "summary")}
                    )
                if len(page) < PAGE:
                    return out
                after = f"&after_seq={out[-1]['seq']}"
        except (Silent, KeyError, TypeError):
            raise LedgerSilent() from None
