"""detection-py and orchestrator-go in Python, as far as this service asks them. The answers are written down from
their code: ``api.py`` (store routes, report), ``store_connector/reasons.py`` and ``svc_identity.py``;
``cmd/orchestrator/main.go`` and ``internal/orchestrator``. Pinned to the real programs in detection-py's tests
(``tests/test_audit_desk_client.py``: its real app) and by ``devtools/joint_audit.py`` there (both real programs)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.parse

import httpx

KID, KEY, OPERATOR = "audit-a", "5a" * 32, "test-operator-token-do-not-use-0123456789abcd"
# every code of detection's store_connector/reasons.py with its status
# STORE_READ_NOT_FINISHED and POST /stores/measure: the coordinator's text of Dec 24 2026, not built there yet
AHEAD = {"STORE_READ_NOT_FINISHED", "AUDIT_CHECKS_OFF", "CONNECTIONS_NOT_CONFIGURED"}
REASONS = {
    "STORE_READ_NOT_FINISHED": 409,
    "NOT_CONNECTED": 409,
    "STORE_READS_DISABLED": 503,
    "STORE_CONFIG_INVALID": 503,
    "STORE_CREDENTIAL_UNREADABLE": 503,
    "CONNECTIONS_NOT_CONFIGURED": 503,
    "AUDIT_CHECKS_OFF": 503,
    "STORE_BUDGET_EXHAUSTED": 429,
    "STORE_SYNC_IN_PROGRESS": 409,
    "STORE_SYNC_CAPACITY": 429,
    "LEDGER_UNAVAILABLE": 503,
    "NOT_SYNCED": 409,
    "SNAPSHOT_STALE": 409,
    "COMPLIANCE_NOT_ACTIVATED": 409,
    "COMPLIANCE_UNAVAILABLE": 503,
    "STORE_UNAVAILABLE": 502,
    "STORE_DEADLINE_EXCEEDED": 502,
    "STORE_AUTH_REFUSED": 502,
    "STORE_SHOP_UNAVAILABLE": 502,
    "STORE_THROTTLED": 502,
    "STORE_QUERY_TOO_COSTLY": 502,
    "STORE_RESPONSE_INVALID": 502,
    "STORE_API_VERSION_MISMATCH": 502,
    "STORE_SHOP_MISMATCH": 502,
    "STORE_TOKEN_HAS_WRITE_SCOPE": 422,
    "STORE_TOKEN_EXCESS_SCOPE": 422,
    "STORE_SCOPE_MISSING": 422,
    "STORE_CURRENCY_UNSUPPORTED": 422,
    "STORE_COST_BUDGET_EXHAUSTED": 502,
    "STORE_SNAPSHOT_TOO_LARGE": 502,
    "STORE_REGISTRATION_CHANGED": 409,
    "AUDIT_CHECKS_OFF": 503,
    "CONNECTIONS_NOT_CONFIGURED": 503,
    "LEDGER_COMPLETION_UNRECORDED": 503,
}
STATUS_FIELDS = {
    "client_id": str,
    "data_source": str,
    "kill_switch": bool,
    "connected": bool,
    "reason": (str, type(None)),
}
SCAN_FIELDS = {
    "client_id": str,
    "scan_id": str,
    "tenant_defaulted": bool,
    "data_source": str,
    "non_live_data_source": bool,
    "store_snapshot_id": str,
    "findings": list,
    "ledger_verify": dict,
}


def refusal(reason: str) -> dict:
    return {"detail": {"reason": reason, "message": "fixed words"}}


class DetectionProgram:
    def __init__(self, render=lambda raw: b"<!doctype html><p>report</p>"):
        self.stores: dict[str, str | None] = {}  # client -> its held snapshot
        self.reason: str | None = None  # the trouble it has now
        self.syncs, self.render, self.seen = 0, render, []
        self.nonces: set[str] = set()
        self.size: dict = {}
        self.because: str | None = None  # beside NOT_CONNECTED

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.seen.append((req.method, req.url.raw_path.decode()))
        h = req.headers
        text = "\n".join(
            [
                "ZBM-SVCID-HMAC-SHA256-v1",
                "detection-py",
                h.get("x-zbm-caller", ""),
                h.get("x-zbm-key-id", ""),
                h.get("x-zbm-timestamp", ""),
                h.get("x-zbm-nonce", ""),
                req.method,
                req.url.raw_path.decode(),
                hashlib.sha256(req.content).hexdigest(),
            ]
        )
        want = "v1=" + hmac.new(bytes.fromhex(KEY), text.encode(), hashlib.sha256).hexdigest()
        nonce, at = h.get("x-zbm-nonce", ""), h.get("x-zbm-timestamp", "0")
        fresh = nonce not in self.nonces and abs(time.time() - int(at)) <= 120
        self.nonces.add(nonce)
        if h.get("x-zbm-caller") != "audit_desk" or h.get("x-zbm-signature") != want or not fresh:
            return httpx.Response(401, json={"detail": "invalid service credential"})
        path = req.url.path
        if req.method == "GET" and path.startswith("/stores/") and path.endswith("/status"):
            return httpx.Response(200, json=self.status(urllib.parse.unquote(path.split("/")[2])))
        body = json.loads(req.content)
        if (req.method, path) == ("POST", "/stores/sync"):
            return self.sync(body["client_id"])
        if (req.method, path) == ("POST", "/stores/measure"):
            none = {"orders_in_window": None, "exact": False, "limit": None, "read_seconds": None, "steps": None}
            why = self.reason or (None if body["client_id"] in self.stores else "NOT_CONNECTED")
            if why:  # always 200: a store that cannot be asked is "unknown", with the reason
                word = "no" if why in ("STORE_CURRENCY_UNSUPPORTED", "STORE_SHOP_MISMATCH") else "unknown"
                more = {"because": self.because} if self.because else {}
                return httpx.Response(
                    200, json={"client_id": body["client_id"], **none, "readable": word, "reason": why, **more}
                )
            said = {
                "client_id": body["client_id"],
                "orders_in_window": 120,
                "exact": True,
                "limit": 1000,
                "checks": ["discount-misuse-v1", "failed-payments-v1", "broken-store-flows-v1"],
                "readable": "yes",
                "reason": None,
            }
            return httpx.Response(200, json={**said, "read_seconds": 9, "steps": 1, **self.size})
        if (req.method, path) == ("POST", "/revenue-recovery/report"):
            return self.report(body)
        return httpx.Response(403, json={"detail": "caller not allowed for this route"})

    def status(self, client: str) -> dict:
        out = {"client_id": client, "data_source": "shopify", "kill_switch": self.reason == "STORE_READS_DISABLED"}
        why = "STORE_CONFIG_INVALID" if self.reason == "STORE_CONFIG_INVALID" else None
        if why or client not in self.stores:
            more = {"because": self.because} if self.because and not why else {}
            return {**out, "connected": False, "reason": why or "NOT_CONNECTED", **more}
        return {**out, "connected": True, "reason": None, "snapshot_id": self.stores[client]}

    def sync(self, client: str) -> httpx.Response:
        why = self.reason or (None if client in self.stores else "NOT_CONNECTED")
        if why:
            said = refusal(why)
            if self.because and why == "NOT_CONNECTED":
                said["detail"]["because"] = self.because
            return httpx.Response(REASONS[why], json=said)
        self.syncs += 1
        self.stores[client] = f"snap-{self.syncs}"
        return httpx.Response(200, json={"client_id": client, "sync_id": "s", "snapshot_id": self.stores[client]})

    def report(self, body: dict) -> httpx.Response:
        raw = base64.b64decode(body["result_b64"], validate=True)
        if hashlib.sha256(raw).hexdigest() != body["result_sha256"]:
            return httpx.Response(422, json=refusal("RESULT_HASH_MISMATCH"))
        scan = json.loads(raw)
        if scan["client_id"] != body["client_id"] or scan["ledger_verify"].get("valid") is not True:
            return httpx.Response(422, json=refusal("REPORT_REFUSED"))
        page = self.render(raw)
        more = {"X-Report-SHA256": hashlib.sha256(page).hexdigest(), "Content-Type": "text/html; charset=utf-8"}
        return httpx.Response(200, content=page, headers=more)


class OrchestratorProgram:
    def __init__(self, detection: DetectionProgram):
        self.detection, self.scans, self.busy, self.more = detection, 0, False, {}
        self.dry_runs, self.wrong, self.dry_run_on = 0, [], True
        self.by_the_edge, self.token = True, OPERATOR

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if not self.by_the_edge:
            return httpx.Response(403, json={"error": "client address could not be determined"})
        if req.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"error": "invalid token"})
        if (req.method, req.url.raw_path) == ("POST", b"/revenue-recovery/dry-run"):
            if not self.dry_run_on:
                return httpx.Response(403, json={"error": "the dry run is switched off", "reason": "DRY_RUN_OFF"})
            self.dry_runs += 1
            return httpx.Response(200, json={"ready": not self.wrong, "wrong": self.wrong})
        query = dict(urllib.parse.parse_qsl(req.url.query.decode(), strict_parsing=True))
        if (req.method, req.url.path, set(query)) != ("POST", "/revenue-recovery/scan", {"client_id"}):
            return httpx.Response(400, json={"error": "only client_id and as_of may be given, once each"})
        if self.busy:
            return httpx.Response(409, json={"error": "a scan is already running"}, headers={"Retry-After": "5"})
        client = query["client_id"]
        why = self.detection.reason or (None if client in self.detection.stores else "NOT_CONNECTED")
        if not why and not self.detection.stores[client]:
            why = "NOT_SYNCED"
        if why:  # detection's own reason; every status but 503 and 429 becomes 409
            status = REASONS[why] if REASONS[why] in (503, 429) else 409
            return httpx.Response(status, json={"error": "no store data to scan", "reason": why})
        self.scans += 1
        scan = {
            "scan_id": f"scan-{self.scans}",
            "client_id": client,
            "tenant_defaulted": False,
            "data_source": "shopify",
            "as_of": "2026-12-24T00:00:00Z",
            "findings": [{"dollars": "12.00", "who": "Marked Name"}],
            "non_live_data_source": False,
            "store_snapshot_id": self.detection.stores[client],
            "ledger_verify": {"valid": True, "entries": 3},
            **self.more,
        }
        return httpx.Response(200, content=json.dumps(scan).encode() + b"\n")
