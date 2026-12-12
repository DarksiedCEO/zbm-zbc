"""Lane L tester (eng-leak-11): coupon-leaks-v1 never counts dollars discount-misuse-v1 already counts (spec).

A store whose surge orders stack a second code trips discount-misuse-v1 on those orders; coupon-leaks-v1 must count
them as uses but take its dollars only from orders where the code was the ONLY discount. Through the real HTTP app.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from test_lane_l_e2e import _scan, _sync_and_snapshot
from test_lane_l_support import Nodes, at, flat, floor_figure, pct


@pytest.fixture(autouse=True)
def _coupon_claim_ledger(monkeypatch):
    """docs/rr/coupon-leaks.md section 9: the route reports only through the claim book; one in-memory ledger."""
    from _coupon_ledger import use_memory_claim_book
    return use_memory_claim_book(monkeypatch, api)


AGENT = "coupon-leaks-v1"


def _store(sole_in_surge: int, stacked_in_surge: int) -> tuple[list[dict], set[str]]:
    """STACKY: 6 sole uses on days 10..35 (first day 35), then a 7-day surge on days 0..6 (before noon on day 0)."""
    nb = Nodes()
    for day in (35, 30, 25, 20, 15, 10):
        nb.add(at(day, hour=9), [pct("STACKY")])
    stacked: set[str] = set()
    for i in range(sole_in_surge + stacked_in_surge):
        when = at(i % 7, hour=1 + (i // 7) % 10, minute=i % 60)
        if i < stacked_in_surge:
            node = nb.add(when, [pct("STACKY"), flat("PLUS10", "10.00")])
            stacked.add(f"shopify-order-{node['legacyResourceId']}")
        else:
            nb.add(when, [pct("STACKY")])
    return nb.newest_first(), stacked


def test_stacked_surge_orders_give_their_dollars_to_discount_misuse_only(monkeypatch, tmp_path):
    client = TestClient(api.app)
    nodes, stacked = _store(sole_in_surge=10, stacked_in_surge=20)
    snap = _sync_and_snapshot(client, monkeypatch, tmp_path, nodes, enabled=True)
    scan = _scan(client, snap)
    misuse = [f for f in scan["findings"] if f["agent_id"] == "discount-misuse-v1"]
    coupon = [f for f in scan["findings"] if f["agent_id"] == AGENT]
    assert {f["entity_id"] for f in misuse} == stacked and all(f["recoverable_value"] for f in misuse)
    assert len(coupon) == 1 and "redeemed 30 times" in coupon[0]["cause_description"]
    # k = 30, b = 6, d = 29 (days 7..35). Only the 10 sole orders ($20.00 recorded each) carry dollars.
    want = floor_figure([Decimal("20.00")] * 10, 30, 6, 29)
    assert coupon[0]["recoverable_value"]["amount_usd"] == str(want)
    # Had the 20 stacked orders' recorded $20.00 been added, the figure would be three times larger.
    assert floor_figure([Decimal("20.00")] * 30, 30, 6, 29) != want
    # The records the figure came from never name an order discount-misuse-v1 flagged.
    sole_ids = {r["order_id"] for r in snap["coupon_uses"] if r["sole_code_discount_usd"] is not None}
    assert not sole_ids & stacked
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert row["estimated_usd_in_window"] == str(want)


def test_a_surge_made_only_of_stacked_orders_has_no_coupon_figure(monkeypatch, tmp_path):
    client = TestClient(api.app)
    nodes, stacked = _store(sole_in_surge=0, stacked_in_surge=30)
    snap = _sync_and_snapshot(client, monkeypatch, tmp_path, nodes, enabled=True)
    scan = _scan(client, snap)
    misuse = [f for f in scan["findings"] if f["agent_id"] == "discount-misuse-v1"]
    (coupon,) = [f for f in scan["findings"] if f["agent_id"] == AGENT]
    assert {f["entity_id"] for f in misuse} == stacked
    assert coupon["recoverable_value"] is None and coupon["evidence_class"] == "UNKNOWN"
    assert "$" not in coupon["cause_description"]
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "Discount codes used far above their usual rate | yes | 1 | — | — |" in md
