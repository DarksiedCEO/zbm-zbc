"""Lane C tester (eng-recheck-2): the ONE place that knows the re-check route and wire shape.

Written from the Lane C spec before the builder's code existed. The spec fixes the behaviour, not the wire names, so
every test goes through this adapter: ``scenario(...)`` builds a request body, ``post(...)`` sends it through the real
FastAPI app with the repo's normal bearer auth, and ``recovered(...)`` reads the per-class figures back. When the
builder's contract is known, only this file is adapted; the assertions in the test_lane_c_* files are not.

Spec (as briefed): after a dry-run fix (a change plan recorded as applied by a human, with a timestamp) the re-check
takes (finding_id, fix record, later snapshot) and returns fixed / not fixed / recurred, plus recovered-dollar
figures per evidence class (OBSERVED / ESTIMATED / UNKNOWN). Money is Decimal, never float, never summed across
classes. Idempotent on (finding_id, fix_id, snapshot_id). Reachable from a real HTTP entrypoint, deny by default.

This module holds no tests.
"""

from __future__ import annotations

import copy
import re
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from api import app
from conftest import TEST_SERVICE_TOKEN
from _fx import TENANT

ROUTE = "/recheck"
CLASSES = ("OBSERVED", "ESTIMATED", "UNKNOWN")
WIRE = re.compile(r"^(0|[1-9][0-9]{0,14})\.[0-9]{2}$", re.ASCII)
OTHER_TENANT = "client-other-tenant"

auth = TestClient(app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
anon = TestClient(app)
wrong = TestClient(app, headers={"Authorization": "Bearer not-the-real-token"})

FIX_AT = "2026-11-01T12:00:00Z"
SNAP_AT = "2026-11-15T12:00:00Z"


def scenario(kind: str = "fixed", *, finding_id: str = "rrf1-" + "a" * 40, fix_id: str = "fix-0001",
             snapshot_id: str = "snap-0001", client_id: str = TENANT, before: dict[str, Any] | None = None,
             after: dict[str, Any] | None = None, fix_at: str = FIX_AT, snap_at: str = SNAP_AT,
             currency: str = "USD", snap_currency: str | None = None) -> dict[str, Any]:
    """A request body for one re-check. ``kind`` is fixed / not_fixed / recurred; ``before`` and ``after`` are the
    per-class leak amounts at the finding and at the later snapshot (wire strings unless a test overrides them)."""
    before = before if before is not None else {"OBSERVED": "120.00", "ESTIMATED": "45.50", "UNKNOWN": None}
    if after is None:
        after = {"OBSERVED": "0.00", "ESTIMATED": "0.00", "UNKNOWN": None} if kind == "fixed" else copy.deepcopy(before)
    return {
        "client_id": client_id,
        "finding_id": finding_id,
        "finding": {"currency": currency, "leak_by_class": before},
        "fix": {"fix_id": fix_id, "dry_run": True, "applied_by": "human:operator-01", "applied_at": fix_at,
                "plan": {"plan_id": "plan-0001", "steps": ["restore discount cap"]}},
        "snapshot": {"snapshot_id": snapshot_id, "taken_at": snap_at, "currency": snap_currency or currency,
                     "leak_by_class": after, "leak_present": kind != "fixed",
                     "previously_fixed": kind == "recurred"},
    }


def post(body: dict[str, Any], client: TestClient = auth):
    """Send one re-check through the real app."""
    return client.post(ROUTE, json=body)


def status_of(resp_json: dict[str, Any]) -> str:
    """The outcome, normalised to fixed / not_fixed / recurred."""
    return str(resp_json["status"]).lower().replace(" ", "_").replace("-", "_")


def recovered(resp_json: dict[str, Any]) -> dict[str, Any]:
    """The per-class recovered figures, keyed OBSERVED / ESTIMATED / UNKNOWN (raw wire values)."""
    return resp_json["recovered_by_class"]


def as_decimal(value: Any) -> Decimal | None:
    """A wire money value as Decimal; asserts it is a canonical string, never a JSON number."""
    if value is None:
        return None
    assert isinstance(value, str), f"money on the wire must be a string, got {type(value).__name__}: {value!r}"
    assert WIRE.fullmatch(value), f"money {value!r} is not canonical two-decimal wire form"
    return Decimal(value)
