"""Fixtures for the Revenue Recovery re-check (Lane C): a store whose abandoned-cart recovery flow is broken (a broken
store flow: carts abandoned at checkout and no recovery e-mail or text ever fires), a finding the REAL detector writes
on the before snapshot, a dry-run fix record a person applied, and later snapshots. Fake data only: example ids, no
person, no real store. No clock: every time is fixed."""

from __future__ import annotations

import copy
import hashlib
from datetime import date, timedelta

from agents import abandoned_cart_coverage

CLIENT = "client-rc-demo"
OTHER_CLIENT = "client-rc-other"
APPLIED_AT = "2026-03-06T10:00:00Z"
BEFORE_TAKEN = "2026-03-01T12:00:00Z"
S1_TAKEN = "2026-04-10T12:00:00Z"
S2_TAKEN = "2026-05-15T12:00:00Z"
PLAN = ["Turn on the abandoned-checkout e-mail flow in the store admin (send after 1 hour).",
        "Send one test checkout and confirm the recovery e-mail arrives."]


def order(oid: str, placed: str, status: str, *, attempted: bool = False, price: str = "48.00",
          qty: int = 1) -> dict:
    """One store order in the store connector's Order shape (zbm_schema.Order)."""
    return {"order_id": oid, "customer_id": f"cust-{oid}", "placed_at": placed, "status": status,
            "line_items": [{"sku": "SKU-CAT-TREE", "unit_price_usd": price, "quantity": qty}],
            "discounts": [], "affiliate": None, "source_platform": "shopify", "recovery_attempted": attempted}


BEFORE_ORDERS = [
    order("ord-1001", "2026-02-20T09:00:00Z", "completed"),
    order("ord-1002", "2026-02-22T18:30:00Z", "abandoned_cart", price="64.50"),
    order("ord-1003", "2026-02-25T11:15:00Z", "abandoned_cart", price="23.99", qty=2),
]
RECOVERED_CART = order("ord-2001", "2026-04-01T08:00:00Z", "abandoned_cart", attempted=True, price="80.00")
POST_COMPLETED = order("ord-2002", "2026-04-02T14:00:00Z", "completed", price="31.25")
UNRECOVERED_CART = order("ord-3001", "2026-05-01T20:00:00Z", "abandoned_cart", price="55.10")
FRESH_UNRECOVERED_CART = order("ord-3002", "2026-05-15T02:00:00Z", "abandoned_cart", price="19.00")


def finding_json(client_id: str = CLIENT) -> dict:
    """The finding the real abandoned-cart detector writes on the before snapshot (ord-1002)."""
    from zbm_schema import Order
    found = abandoned_cart_coverage.detect([Order.model_validate(o) for o in BEFORE_ORDERS], client_id=client_id)
    first = next(f for f in found if f.entity_id == "ord-1002")
    return first.model_dump(mode="json")


def fix(finding: dict, *, fix_id: str = "fix-cart-flow-1", **over) -> dict:
    """A dry-run fix plan a person applied by hand."""
    rec = {"fix_id": fix_id, "finding_id": finding["finding_id"], "mode": "dry_run", "plan_steps": list(PLAN),
           "applied_by_human": True, "applied_by": "op-0001", "applied_at": APPLIED_AT}
    rec.update(over)
    return rec


def snapshot(snapshot_id: str, taken_at: str, orders: list) -> dict:
    """A later store snapshot (its own copy of the orders: a test may change it)."""
    return {"snapshot_id": snapshot_id, "taken_at": taken_at, "orders": copy.deepcopy(list(orders))}


def request(finding: dict, fix_rec: dict, snap: dict, **extra) -> dict:
    """A full re-check request body."""
    return {"client_id": finding["client_id"], "finding": finding, "fix": fix_rec, "snapshot": snap, **extra}


PRICING = {"vertical": "ecommerce", "numbers_consented": True, "business_numbers": [],
           "finding_numbers": [{"name": "unrecovered_abandoned_carts_per_month", "low": "40", "high": "60"}]}

# Daily revenue for RR-P2: segments web (the fix's), retail and wholesale (untouched controls), 130 days from D0,
# the fix live on D0 + 60 (= the applied day, 2026-03-06) with a 30% lift on web. The snapshot (2026-05-15) is the
# day after the last row, so the 28-day post window is over.
D0 = date(2026, 1, 5)
FIX_DAY = 60
DAYS = 130


def _wiggle(seg: str, day: int, amp: int) -> int:
    h = hashlib.sha256(f"rc|{seg}|{day}".encode()).digest()
    return int.from_bytes(h[:4], "big") % (2 * amp + 1) - amp


def revenue(lift_per_mille: int = 300) -> dict:
    """RR-P2's store record minus this fix, as the re-check request carries it."""
    base = {"web": 100_000, "retail": 120_000, "wholesale": 140_000}
    rows = []
    for seg, b in base.items():
        for t in range(DAYS):
            cf = b * (1000 + _wiggle(seg, t, 80)) // 1000
            rev = cf + (cf * lift_per_mille // 1000 if seg == "web" and t >= FIX_DAY else 0)
            rows.append({"segment": seg, "date": (D0 + timedelta(days=t)).isoformat(), "revenue_cents": rev,
                         "orders": rev // 5000, "complete": True})
    return {"segments": list(base), "fix_segments": ["web"], "daily": rows, "other_fixes": [], "promotions": []}
