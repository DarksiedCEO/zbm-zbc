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
from ports import SCAN_SETUP, SCAN_SILENT, No, NotYet, Silent

SCAN_S = 90.0  # it ends a scan itself after 60 s
DRY_RUN_S = 30.0  # it ends a dry run itself after 20 s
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

    def dry_run(self, limit: float | None = None) -> list[str]:
        """Would a scan run through now, whoever's store it is? It asks its own ledger and detection as in a scan,
        reads no store and writes nothing. ``[]`` is the only yes."""
        a = self._net.ask("POST", "/revenue-recovery/dry-run", limit=limit or DRY_RUN_S)
        if a.status == 401:
            return ["ORCHESTRATOR_REFUSED"]
        older = a.status == 404 and a.body.strip() == b"404 page not found"  # Go's own; the host in front says it otherwise
        if older or (a.status == 403 and reason_of(a, "reason") == "DRY_RUN_OFF"):
            return ["DRY_RUN_OFF"]
        if a.status == 403:  # its guard, the only one there that says so without a reason
            return ["ORCHESTRATOR_NOT_BY_THE_EDGE"]
        if a.status != 200:
            raise Silent(f"ORCHESTRATOR_ANSWERS_{a.status}")
        body = a.object()
        wrong = body.get("wrong")
        known = isinstance(wrong, list) and all(isinstance(w, str) and w in {*SCAN_SETUP, *SCAN_SILENT} for w in wrong)
        if not known or body.get("ready") is not (not wrong):
            raise Silent("UNREADABLE")
        return wrong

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
