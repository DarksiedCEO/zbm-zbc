"""legal-py's and compliance-py's routes for this caller, as answers written down from their code (branch
claude/rr-finance-1-20261224 at 1596719f: ``service.accepted_documents``, ``service.activation_status`` behind
``api.generic_activation``, ``audit_desk_activation``). Pinned to the real apps in their own tests
(``test_audit_desk_client.py`` in legal-py and in compliance-py)."""

from __future__ import annotations

import json
import urllib.parse

import httpx
from ports import No, NotYet, Silent

SERVICE, CALLER = "test-office-service-token-do-not-use", "test-audit-desk-caller-token-do-not-use"
NOTHING = {"msa": None, "sows": [], "rules_pinned": True}
MSA_FIELDS = {"doc_id", "version", "doc_sha256", "acceptance_id", "accepted_at", "in_force"}
SOW_FIELDS = MSA_FIELDS | {"sow_number", "price", "currency", "msa_version"}
REFUSED = {
    "lane": "client",
    "decision": "REFUSE",
    "current": False,
    "ruling_id": None,
    "evaluated_at": None,
    "register_version": 1,
    "jurisdiction": None,
    "valid_until": None,
    "reasons": ["the client is not activated (the reasons go to Andre)"],
    "seed_pinned": True,
    "sanctions_grounded": None,
    "sanctions_ground": None,
    "rules_over": [],
    "rules_soon_over": [],
}
ALLOWED = {
    **REFUSED,
    "decision": "ALLOW",
    "current": True,
    "ruling_id": "cmp-rul-1",
    "evaluated_at": "2026-12-24T00:00:00Z",
    "jurisdiction": "US-CA",
    "valid_until": "2027-03-24",
    "reasons": [],
}
JUDGED = {"allowed": bool, "ruling_id": str, "superseded": bool}


class Office:
    """Both services over HTTP; what is true comes from the world's stand-ins (``legal``, ``compliance``)."""

    def __init__(self, legal, compliance, service=SERVICE, caller=CALLER):
        self.service, self.caller = service, caller
        self.legal, self.compliance, self.seen = legal, compliance, []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.seen.append((req.method, req.url.path))
        parts = [urllib.parse.unquote(p) for p in req.url.path.split("/")[1:]]
        header = "x-legal-caller-token" if parts[0] == "legal" else "x-compliance-caller-token"
        if req.headers.get("authorization") != f"Bearer {self.service}":
            return httpx.Response(401, json={"detail": "invalid token"})
        if req.headers.get(header) != self.caller:
            return httpx.Response(403, json={"detail": "caller token missing or not recognised"})
        try:
            return httpx.Response(200, json=self._answer(req, parts))
        except (Silent, NotYet):
            raise httpx.ReadTimeout("no answer") from None
        except No as n:
            return httpx.Response(409 if n.code == "REQUEST_ID_USED" else 422, json={"detail": "words"})

    def _answer(self, req: httpx.Request, parts: list[str]) -> dict:
        if req.method == "GET" and parts[:3] == ["legal", "v1", "clients"] and parts[4:] == ["accepted-documents"]:
            return {**NOTHING, **self.legal.accepted(parts[3])}
        if req.method == "GET" and parts[:4] == ["compliance", "v1", "audit-desk", "clients"]:
            said = self.compliance.read(parts[4])
            return {"client_id": parts[4], **(ALLOWED if said["decision"] == "ALLOW" else REFUSED)}
        assert (req.method, parts) == ("POST", ["compliance", "v1", "audit-desk", "activations"]), req.url.path
        body = json.loads(req.content)
        assert set(body) == {"request_id", "client_id", "facts"}
        if "sanctions_attestation_id" in body["facts"]:
            raise No("FACTS_REFUSED")
        said = self.compliance.request(body["request_id"], body["client_id"], body["facts"])
        return {"allowed": said["decision"] == "ALLOW", "ruling_id": "cmp-rul-1", "superseded": False, "unmet": []}
