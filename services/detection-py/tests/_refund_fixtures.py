"""Fake Shopify order nodes for the refund-anomaly check (docs/rr/refund-anomalies.md). Fake data only: no customer,
no name, no contact detail; order ids are 5000 + n as in _store_fakes.

``planted()`` is a store with planted anomalies (four flagged since AEGIS round 1) and a set of near misses;
``clean()`` is a store with ordinary refunds only. ``EXPECTED_PLANTED`` is worked out by hand in docs/rr/refund-anomalies.md ("Worked example"), not by
running the detector. tests/fixtures/refund_anomalies_{planted,clean}.json are these lists written out (a test keeps
them in step) for the tester's own runs.

Run ``python3 tests/_refund_fixtures.py`` from the service directory to rewrite the JSON files.
"""

from __future__ import annotations

import json
from pathlib import Path

from _store_fakes import code_app, money, order

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _line(sku: str, qty: int, price: str, current: int | None = None) -> dict:
    return {"sku": sku, "quantity": qty, "currentQuantity": qty if current is None else current,
            "originalUnitPriceSet": money(price)}


class _Store:
    """Numbers orders 1, 2, 3, ... in the order they are added (created one hour apart, newest first)."""

    def __init__(self) -> None:
        self.nodes: list[dict] = []

    def add(self, **kw) -> int:
        n = len(self.nodes) + 1
        self.nodes.append(order(n, **kw))
        return n

    def many(self, count: int, refunded: int, *, sku: str, qty: int, price: str, refund_units: int,
             refund_amount: str, codes: list | None = None) -> None:
        """``count`` orders of one line; the first ``refunded`` of them have ``refund_units`` units refunded."""
        for i in range(count):
            hit = i < refunded
            current = qty - refund_units if hit else qty
            status = ("REFUNDED" if current == 0 else "PARTIALLY_REFUNDED") if hit else "PAID"
            self.add(lines=[_line(sku, qty, price, current)], status=status,
                     refunded=refund_amount if hit else "0.00", codes=codes)


def _common(s: _Store, *, lamp_refunds: int, code_refunds: int) -> None:
    s.many(100, 2, sku="MUG-01", qty=1, price="20.00", refund_units=1, refund_amount="20.00")
    s.many(25, lamp_refunds, sku="LAMP-9", qty=1, price="80.00", refund_units=1, refund_amount="80.00")
    s.many(20, code_refunds, sku="SOCK-3", qty=4, price="5.00", refund_units=1, refund_amount="4.50",
           codes=[code_app("SPRING50", pct=10)])
    # near misses: a shipping-size refund with no unit refunded (under the R4 share), a refund inside the R2
    # allowance, an edited order with units removed, a test order and a non-USD order with large refunds
    s.add(lines=[_line("PLATE-4", 2, "50.00")], status="PARTIALLY_REFUNDED", refunded="10.00")
    s.add(lines=[_line("BOWL-6", 1, "100.00", 0)], status="REFUNDED", refunded="150.00")
    s.add(lines=[_line("VASE-8", 3, "10.00", 1)], status="PAID", edited=True)
    s.add(lines=[_line("TEST-0", 1, "10.00")], status="REFUNDED", refunded="999.00", test=True)
    s.add(lines=[_line("CAD-1", 1, "10.00")], status="REFUNDED", refunded="999.00",
          extra={"currencyCode": "CAD"})


def planted() -> list[dict]:
    """Planted anomalies (EXPECTED_PLANTED) among ordinary orders and near misses."""
    s = _Store()
    _common(s, lamp_refunds=10, code_refunds=10)
    s.add(lines=[_line("GIFT-BOX", 1, "40.00", 0)], status="REFUNDED", refunded="140.00")
    s.add(lines=[_line("CANDLE-5", 1, "30.00", 0)], status="REFUNDED", refunded="120.00", cancelled=True)
    s.add(lines=[_line("CHAIR-7", 1, "200.00")], status="PARTIALLY_REFUNDED", refunded="150.00")
    # near misses: three units all refunded (under the R1 minimum volume); a large refund on an order whose line
    # items did not fit one page (no item value, so no R2)
    s.add(lines=[_line("RARE-1", 3, "10.00", 0)], status="REFUNDED", refunded="30.00")
    s.add(lines=[_line("BULK-2", 1, "10.00", 0)], status="REFUNDED", refunded="500.00", more_lines=True)
    return s.nodes


def clean() -> list[dict]:
    """Ordinary refunds only: every rate near the store's own, every refund within its order's value."""
    s = _Store()
    _common(s, lamp_refunds=2, code_refunds=2)
    s.add(lines=[_line("CHAIR-7", 1, "200.00", 0)], status="REFUNDED", refunded="200.00")
    s.add(lines=[_line("GIFT-BOX", 2, "40.00", 1)], status="PARTIALLY_REFUNDED", refunded="40.00")
    return s.nodes


# order ids: 5000 + position in planted(): MUG 1-100, LAMP 101-125, SOCK 126-145, PLATE 146, BOWL 147, VASE 148,
# TEST 149, CAD 150, GIFT 151, CANDLE 152, CHAIR 153, RARE 154, BULK 155
EXPECTED_PLANTED = {
    "LAMP-9": {"entity_type": "sku", "evidence_class": "ESTIMATED", "amount_usd": "619.15",
               "methodology_id": "refund_sku_rate"},
    "spring50": {"entity_type": "discount_code", "evidence_class": "UNKNOWN", "amount_usd": None,
                 "methodology_id": "refund_code_rate"},
    # AEGIS round 1: R2 allowance $90 + 12% ($140.00 - $40.00 - $94.80); CANDLE-5 (5152: $120.00 on $30.00, under
    # $123.60) is no longer flagged; R4 is UNKNOWN with no figure (the shipping charge is not read).
    "shopify-order-5151": {"entity_type": "order", "evidence_class": "ESTIMATED", "amount_usd": "5.20",
                           "methodology_id": "refund_over_items"},
    "shopify-order-5153": {"entity_type": "order", "evidence_class": "UNKNOWN", "amount_usd": None,
                           "methodology_id": "refund_no_units"},
}


def write_json() -> None:
    """Write the two fixture files (sorted keys, two-space indent, trailing newline)."""
    for name, nodes, expected in (("refund_anomalies_planted.json", planted(), EXPECTED_PLANTED),
                                  ("refund_anomalies_clean.json", clean(), {})):
        doc = {"note": "Fake Shopify order nodes (Lane J, docs/rr/refund-anomalies.md); no real data.",
               "orders": nodes, "expected_findings": expected}
        (FIXTURES / name).write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    write_json()
