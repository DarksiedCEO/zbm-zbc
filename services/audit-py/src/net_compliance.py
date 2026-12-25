"""compliance-py's two routes for this caller. The request has the client judged again; only the read says what counts
(worker, ``_allowed``), so the request's own "allowed" is not looked at."""

from __future__ import annotations

import httpx

from net import Answer, Net
from ports import No, Silent

ASK_S, READ_S = 60.0, 15.0


def _yes(a: Answer) -> dict:
    if a.status != 200:
        raise Silent(f"COMPLIANCE_ANSWERS_{a.status}")
    return a.object()


class HttpCompliance:
    def __init__(self, base_url: str, token: str, caller: str, transport: httpx.BaseTransport | None = None):
        headers = {"Authorization": f"Bearer {token}", "X-Compliance-Caller-Token": caller}
        self._net = Net(base_url, headers, transport)

    def close(self) -> None:
        self._net.close()

    def request(self, request_id: str, client: str, facts: dict) -> dict:
        body = {"request_id": request_id, "client_id": client, "facts": facts}
        a = self._net.ask("POST", "/compliance/v1/audit-desk/activations", body=body, limit=ASK_S)
        if a.status == 409:
            raise No("REQUEST_ID_USED")  # other facts under the same id
        if a.status in (413, 422):
            raise No("FACTS_REFUSED")
        return _yes(a)

    def read(self, client: str) -> dict:
        return _yes(self._net.ask("GET", f"/compliance/v1/audit-desk/clients/{client}/activation", limit=READ_S))
