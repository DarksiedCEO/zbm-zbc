"""orchestrator-go ``POST /revenue-recovery/scan`` (its ``cmd/orchestrator/main.go``): the scan of the store that
detection holds. The answer's exact bytes are the result: the report is made from them.

It knows one credential, the operator's, which may ask for every client. Until it has one that is bound to a client,
this service holds that one, and asks only for the client of the job (NOTES.md). Its guard wants the address that the
public edge writes; this service does not write it itself, so it must be reached through the edge."""

from __future__ import annotations

import threading

import httpx

from net import MIB, Net
from net_detection import SOON, meaning, reason_of
from ports import No, NotYet, Silent

SCAN_S = 90.0  # it ends a scan itself after 60 s
RESULT_MAX = 20 * MIB  # what detection's report route and the kept files take


class HttpOrchestrator:
    def __init__(
        self,
        base_url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
        cut: threading.Event | None = None,
    ):
        self._net = Net(base_url, {"Authorization": f"Bearer {token}"}, transport, cut=cut)

    def close(self) -> None:
        self._net.close()

    def scan(self, client: str) -> bytes:
        path = "/revenue-recovery/scan?" + str(httpx.QueryParams({"client_id": client}))
        try:
            a = self._net.ask("POST", path, limit=SCAN_S, max_bytes=RESULT_MAX, reasons=True)
        except Silent as s:
            raise No("RESULT_TOO_LARGE") if s.code == "TOO_LONG" else s from None
        if a.status == 200:
            return a.body
        reason = reason_of(a, "reason")
        if a.status == 403 and reason == "FIXTURE_SCAN_DISABLED":
            raise No(reason)
        if reason and a.status in (409, 429, 503):  # detection's own word, passed on
            raise meaning(reason)
        if a.status == 409:
            raise NotYet("SCAN_IN_PROGRESS", SOON, alert=False)
        if a.status in (400, 422):
            raise No("SCAN_REFUSED")
        raise Silent("NO_ANSWER" if a.status >= 500 else f"ORCHESTRATOR_ANSWERS_{a.status}")
