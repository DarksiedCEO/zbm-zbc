"""Lane C tester (eng-recheck-2): the ONE place that knows the re-check route and wire shape.

Tests were first written from the Lane C spec before the builder's code existed; after merging the builder's branch
this adapter was rewritten to its contract (``POST /revenue-recovery/recheck``, rr_recheck.RecheckRequest). The
fixture data here is the tester's own (ids, prices, times); only the wire shape follows the builder.

Wiring under test: TestClient -> api.app (body-limit middleware, bearer auth, JSON parsing) ->
rr_recheck.RecheckService -> RR-P4 replay of the real abandoned-cart detector, RR-P3, RR-P2 -> the REAL
``store_connector.ledger.HttpLedger`` client (event contract check, payload hash, retry) -> an in-process fake ledger
server (httpx.MockTransport) that answers like the evidence ledger: same event id + same payload hash is an identical
200, a different hash is 409.

Spec (as briefed): after a dry-run fix (a change plan recorded as applied by a human, with a timestamp) the re-check
takes (finding_id, fix record, later snapshot) and returns fixed / not fixed / recurred, plus recovered-dollar
figures per evidence class (OBSERVED / ESTIMATED / UNKNOWN). Money is Decimal, never float, never summed across
classes. Idempotent on (finding_id, fix_id, snapshot_id). Reachable from a real HTTP entrypoint, deny by default.

This module holds no tests.
"""

from __future__ import annotations

import copy
import json
import re
import threading
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import api
import rr_recheck
from agents import abandoned_cart_coverage
from conftest import TEST_SERVICE_TOKEN
from store_connector.config import Secret
from store_connector.ledger import HttpLedger
from zbm_schema import Order

ROUTE = "/revenue-recovery/recheck"
SPEC_CLASSES = ("OBSERVED", "ESTIMATED", "UNKNOWN")
WIRE = re.compile(r"^(0|[1-9][0-9]{0,14})\.[0-9]{2}$", re.ASCII)
TENANT = "client-lc-tester"
OTHER_TENANT = "client-lc-intruder"

FIX_AT = "2026-07-03T09:30:00Z"
S1_AT = "2026-08-12T12:00:00Z"      # first later snapshot
S2_AT = "2026-09-14T12:00:00Z"      # second later snapshot


def order(oid: str, placed: str, status: str, *, attempted: bool = False, price: Any = "37.40", qty: int = 1,
          **extra: Any) -> dict:
    """One order in zbm_schema.Order wire shape. Fake data only."""
    rec = {"order_id": oid, "customer_id": f"c-{oid}", "placed_at": placed, "status": status,
           "line_items": [{"sku": "SKU-LC-1", "unit_price_usd": price, "quantity": qty}], "discounts": [],
           "affiliate": None, "source_platform": "shopify", "recovery_attempted": attempted}
    rec.update(extra)
    return rec


BEFORE = [order("lc-0001", "2026-06-10T10:00:00Z", "completed"),
          order("lc-0002", "2026-06-15T19:00:00Z", "abandoned_cart", price="71.20"),
          order("lc-0003", "2026-06-20T08:45:00Z", "abandoned_cart", price="12.05", qty=3)]
RECOVERED = order("lc-1001", "2026-08-01T07:00:00Z", "abandoned_cart", attempted=True, price="66.60")
SOLD = order("lc-1002", "2026-08-02T15:00:00Z", "completed", price="18.75")
LOST = order("lc-2001", "2026-08-05T21:00:00Z", "abandoned_cart", price="29.99")
LOST_LATER = order("lc-3001", "2026-09-10T21:00:00Z", "abandoned_cart", price="44.44")

ORDERS_FIXED = BEFORE + [RECOVERED, SOLD]
ORDERS_NOT_FIXED = BEFORE + [LOST]
ORDERS_RECURRED = BEFORE + [RECOVERED, SOLD, LOST_LATER]

PRICING = {"vertical": "ecommerce", "numbers_consented": True, "business_numbers": [],
           "finding_numbers": [{"name": "unrecovered_abandoned_carts_per_month", "low": "30", "high": "45"}]}


def finding(client_id: str = TENANT) -> dict:
    """The finding the REAL abandoned-cart detector writes on BEFORE (cart lc-0002)."""
    found = abandoned_cart_coverage.detect([Order.model_validate(o) for o in BEFORE], client_id=client_id)
    return next(f for f in found if f.entity_id == "lc-0002").model_dump(mode="json")


def fix(fnd: dict, *, fix_id: str = "fix-lc-1", applied_at: str = FIX_AT, **over: Any) -> dict:
    """A dry-run plan a person applied by hand."""
    rec = {"fix_id": fix_id, "finding_id": fnd["finding_id"], "mode": "dry_run",
           "plan_steps": ["Enable the abandoned-checkout e-mail in the store admin."],
           "applied_by_human": True, "applied_by": "op-lc-07", "applied_at": applied_at}
    rec.update(over)
    return rec


def scenario(kind: str = "fixed", *, fix_id: str = "fix-lc-1", snapshot_id: str | None = None,
             client_id: str = TENANT, taken_at: str = S1_AT, applied_at: str = FIX_AT,
             orders: list | None = None, pricing: dict | None | str = "default", **extra: Any) -> dict:
    """A request body. ``kind``: fixed / not_fixed (leak present at S1) / recurred_second (leak back at S2)."""
    if orders is None:
        orders = {"fixed": ORDERS_FIXED, "not_fixed": ORDERS_NOT_FIXED, "recurred_second": ORDERS_RECURRED}[kind]
    if kind == "recurred_second" and taken_at == S1_AT:
        taken_at = S2_AT
    fnd = finding(client_id)
    body = {"client_id": client_id, "finding": fnd, "fix": fix(fnd, fix_id=fix_id, applied_at=applied_at),
            "snapshot": {"snapshot_id": snapshot_id or f"snap-{kind}-{fix_id}", "taken_at": taken_at,
                         "orders": copy.deepcopy(orders)}}
    if pricing == "default":
        body["pricing"] = copy.deepcopy(PRICING)
    elif pricing is not None:
        body["pricing"] = pricing
    body.update(extra)
    return body


# ------------------------------------------------------------------ fake ledger server + service wiring
class FakeLedgerServer:
    """Answers POST /ledger/events like the evidence ledger: idempotent on event_id, 409 on a changed payload hash.
    ``down`` makes it answer 503 (the client retries once, then fails closed)."""

    def __init__(self) -> None:
        self.events: dict[str, dict] = {}
        self.posts = 0
        self.down = False
        self._lock = threading.Lock()

    def handler(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            self.posts += 1
            if self.down:
                return httpx.Response(503)
            if request.headers.get("authorization") != "Bearer ledger-test-token":
                return httpx.Response(401)
            body = json.loads(request.content)
            prior = self.events.get(body["event_id"])
            if prior is not None and prior["payload_sha256"] != body["payload_sha256"]:
                return httpx.Response(409)
            self.events[body["event_id"]] = body
            return httpx.Response(200 if prior else 201, json={"ok": True})


@pytest.fixture
def ledger(monkeypatch) -> FakeLedgerServer:
    """A fresh service per test, wired to the real HttpLedger client and a fake ledger server."""
    server = FakeLedgerServer()
    client = HttpLedger("http://ledger.example.com", Secret("ledger-test-token"), timeout=2.0,
                        transport=httpx.MockTransport(server.handler), department=rr_recheck.DEPARTMENT)
    monkeypatch.setattr(api, "RECHECK", rr_recheck.RecheckService(ledger=client))
    return server


auth = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
anon = TestClient(api.app)
wrong = TestClient(api.app, headers={"Authorization": "Bearer not-the-real-token"})


def post(body: dict[str, Any], client: TestClient = auth) -> httpx.Response:
    """Send one re-check through the real app."""
    return client.post(ROUTE, json=body)


def status_of(resp_json: dict[str, Any]) -> str:
    """The outcome: fixed / not_fixed / recurred / inconclusive."""
    return resp_json["status"]


def recovered(resp_json: dict[str, Any]) -> dict[str, Any]:
    """The per-class entries, keyed by evidence class."""
    return resp_json["recovered"]


def figures(resp_json: dict[str, Any]) -> dict[str, Any]:
    """Class -> figure (None when the class gives no dollar figure)."""
    return {cls: entry["figure"] for cls, entry in recovered(resp_json).items()}


def as_decimal(value: Any) -> Decimal | None:
    """A wire money value as Decimal; asserts it is a canonical string, never a JSON number."""
    if value is None:
        return None
    assert isinstance(value, str), f"money on the wire must be a string, got {type(value).__name__}: {value!r}"
    assert WIRE.fullmatch(value), f"money {value!r} is not canonical two-decimal wire form"
    return Decimal(value)
