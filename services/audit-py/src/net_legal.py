"""legal-py ``GET /legal/v1/clients/{client_id}/accepted-documents``: what the client accepted and still counts as
evidence. A read. The job judges the answer; nothing here is a yes or a no."""

from __future__ import annotations

import httpx

from net import Net
from ports import Silent

READ_S = 15.0


class HttpLegal:
    def __init__(self, base_url: str, token: str, caller: str, transport: httpx.BaseTransport | None = None):
        headers = {"Authorization": f"Bearer {token}", "X-LEGAL-Caller-Token": caller}
        self._net = Net(base_url, headers, transport)

    def close(self) -> None:
        self._net.close()

    def accepted(self, client: str) -> dict:
        a = self._net.ask("GET", f"/legal/v1/clients/{client}/accepted-documents", limit=READ_S)
        if a.status != 200:  # a refused token or name is a wrong setting: it says nothing about the contract
            raise Silent(f"LEGAL_ANSWERS_{a.status}")
        return a.object()
