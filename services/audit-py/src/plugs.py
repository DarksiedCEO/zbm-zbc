"""The two audits behind one plug (D1 is open: which one is sold is Andre's decision). A job never changes from one to
the other."""

from __future__ import annotations

import json
from typing import Any

from datetime import timedelta

from net import numbers_only
from ports import NewTry, No, NotYet, Result, Silent, code


NOTHING = "NOTHING_TO_AUDIT"  # ``missing``: what the store has none of, so that a question of the report finds nothing
# the store itself cannot be audited, and nobody can change that: the order ends before the invoice
TOO_MUCH = frozenset(
    {
        "MORE_ORDERS_THAN_LIMIT",
        "MORE_POINTS_THAN_LIMIT",
        "MORE_TIME_THAN_LIMIT",
        "STORE_QUERY_TOO_COSTLY",
        "STORE_CURRENCY_UNSUPPORTED",
        NOTHING,
    }
)
# the client can give the right: he is reminded, and has his 14 days
RIGHT_IS_MISSING = frozenset({"STORE_SCOPE_MISSING", "PAYMENT_METHODS_REFUSED"})
# the checks a client buys, by detection's names: without one of them a paid scan becomes no report
AUDIT_CHECKS = frozenset({"discount-misuse-v1", "failed-payments-v1", "broken-store-flows-v1"})


def _text(body: Any, *names: str) -> list[str]:
    if not isinstance(body, dict):
        raise Silent("UNREADABLE")
    out = [body.get(n) for n in names]
    if not all(isinstance(v, str) and v for v in out):
        raise Silent("UNREADABLE")
    return out


def _connected(body: Any, client: str) -> bool:
    """detection answers ``connected: false`` for every trouble it has, with a reason. Only NOT_CONNECTED means that
    there
    is no connection; any other reason means that it cannot tell."""
    if _text(body, "client_id") != [client]:
        raise No("WRONG_CLIENT")
    if not isinstance(body.get("connected"), bool):
        raise Silent("UNREADABLE")
    if not body["connected"] and body.get("because") == "CONNECTIONS_NOT_CONFIGURED":
        raise Silent("CONNECTIONS_NOT_CONFIGURED")  # our own setup is missing: it says nothing about this client
    if not body["connected"] and body.get("reason") != "NOT_CONNECTED":
        raise Silent(code(body.get("reason")))
    return body["connected"]


def _by(who: str, fn: Any, *args: Any) -> Any:
    """Two services stand behind this plug: a silence has the name of the one that did not answer."""
    try:
        return fn(*args)
    except Silent as s:
        s.args = (s.code, who)
        raise


class StoreAudit:
    """detection-py reads the store (sync), orchestrator-go scans it. Neither has a key: each call is a new one."""

    repeatable = False

    def __init__(self, detection: Any, orchestrator: Any):
        self.detection, self.orchestrator = detection, orchestrator

    def check_access(self, client: str) -> bool:
        try:
            return _connected(_by("detection", self.detection.status, client), client)
        except Silent as s:
            if s.code == "CONNECTIONS_NOT_CONFIGURED":
                raise No(s.code) from None  # a hold: his days do not run, he is not reminded, and Andre is told
            raise

    def access_gone(self, client: str) -> bool:
        return not _connected(_by("detection", self.detection.status, client), client)

    def measure(self, client: str, limit: float | None = None) -> dict | None:
        """Before he pays: can this store be read at all? Only yes and no are an answer. ``limit``: seconds."""
        body = _by("detection", self.detection.measure, client, limit)
        if "client_id" in body and body["client_id"] != client:
            raise No("WRONG_CLIENT")
        (word,), orders = _text(body, "readable"), body.get("orders_in_window")
        why = code(body.get("reason"))
        if word == "unknown":
            raise NotYet(why, timedelta(hours=1))
        counted = type(orders) is int and orders >= 0
        if word not in ("yes", "no") or not (counted or (word == "no" and orders is None)):
            raise Silent("UNREADABLE")
        if word == "no" and why in RIGHT_IS_MISSING:
            raise NotYet(why, timedelta(hours=6))
        on = body.get("checks")
        named = isinstance(on, list) and all(isinstance(c, str) for c in on) and AUDIT_CHECKS <= set(on)
        if why == "AUDIT_CHECKS_OFF" or (word == "yes" and not named):
            raise NotYet("AUDIT_CHECKS_OFF", timedelta(hours=1))
        if word == "no" and why not in TOO_MUCH:
            raise No(why)  # not about the store itself: Andre decides, and nobody tells the client that it is his store
        takes = body.get("read_seconds")
        known = {"read_seconds": takes} if type(takes) is int and takes >= 0 else {}
        said = {"readable": word, "orders": orders, "reason": why if word == "no" else "", **known}
        if said["reason"] == NOTHING and isinstance(body.get("missing"), list):
            said["missing"] = [m for m in ("orders", "products", "menus") if m in body["missing"]]
        return said

    def ready(self, limit: float | None = None) -> list[str]:
        return _by("orchestrator", self.orchestrator.dry_run, limit)

    def run(self, client: str, job: str, try_no: int) -> Result:
        owner, ours = _text(_by("detection", self.detection.sync, client), "client_id", "snapshot_id")
        if owner != client:
            raise No("WRONG_CLIENT")
        data = _by("orchestrator", self.orchestrator.scan, client)
        try:
            scan = numbers_only(data)
        except (ValueError, TypeError):
            raise Silent("UNREADABLE") from None
        who, scan_id, snapshot = _text(scan, "client_id", "scan_id", "store_snapshot_id")
        if who != client:
            raise No("WRONG_CLIENT")
        if snapshot != ours:
            raise Silent("ANOTHER_SNAPSHOT")  # somebody else read the store in between: read it again
        if scan.get("tenant_defaulted") is not False or scan.get("non_live_data_source") is not False:
            raise No("NOT_A_STORES_DATA")
        chain = scan.get("ledger_verify")
        if not isinstance(chain, dict) or chain.get("valid") is not True:
            raise No("SCAN_NOT_ON_LEDGER")
        return Result(who, try_no, {"scan_id": scan_id, "snapshot_id": snapshot}, data)

    def document(self, client: str, result: bytes) -> bytes:
        return _by("detection", self.detection.report, client, result)


class SiteAudit:
    """seo-py: the same request id is the same audit. Andre starts the paid run and the render there."""

    repeatable = True

    def __init__(self, seo: Any):
        self.seo = seo

    def check_access(self, client: str) -> bool:
        return _connected(self.seo.domain(client), client)

    def access_gone(self, client: str) -> bool:
        return True  # a public site is read: there is no access to give back

    def measure(self, client: str, limit: float | None = None) -> dict | None:
        return None  # Andre starts each site audit himself

    def ready(self, limit: float | None = None) -> list[str]:
        return []  # as above: he sees whether it runs

    def run(self, client: str, job: str, try_no: int) -> Result:
        body = self.seo.audit(f"{job}:site:{try_no}", client)
        who, status, audit_id = _text(body, "client_id", "status", "audit_id")
        if who != client:
            raise No("WRONG_CLIENT")
        if status == "interrupted":
            raise NewTry()
        if status == "needs_andre":
            raise NotYet("NEEDS_ANDRE")
        if status == "running":
            raise NotYet("RUNNING", alert=False)
        if status != "completed":
            raise Silent("UNREADABLE")
        data = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        return Result(who, body.get("try_no", try_no), {"audit_id": audit_id}, data)

    def document(self, client: str, result: bytes) -> bytes:
        return self.seo.document(json.loads(result)["audit_id"])
