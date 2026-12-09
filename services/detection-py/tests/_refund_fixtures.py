"""Fake Shopify order nodes for the refund-anomaly check (docs/rr/refund-anomalies.md). Fake data only: no customer,
no name, no contact detail; order ids are 5000 + n as in _store_fakes.

``planted()`` is a store with planted anomalies (four flagged since AEGIS round 1) and a set of near misses;
``clean()`` is a store with ordinary refunds only. ``EXPECTED_PLANTED`` is worked out by hand in
docs/rr/refund-anomalies.md ("Worked example"), not by running the detector.
tests/fixtures/refund_anomalies_{planted,clean}.json are these lists written out (a test keeps them in step) for the
tester's own runs.

Run ``python3 tests/_refund_fixtures.py`` from the service directory to rewrite the JSON files.
"""

from __future__ import annotations

import json
from pathlib import Path

from decimal import ROUND_HALF_UP, Decimal

from _store_fakes import code_app, money, order
from zbm_schema.refunds import OrderRefundRecord


def with_refund_lines(r: OrderRefundRecord, subtotals: dict[int, str] | None = None) -> OrderRefundRecord:
    """The record as the refund form of the read gives it (ADR 0020 amendment, Dec 9 2026): refund lines read, each
    line's refunded subtotal from ``subtotals`` (line index -> amount) or, by default, what Shopify records when the
    units taken off are refunded: their net paid price (half-up to the cent), $0 on lines with none taken off and
    on an order with nothing refunded."""
    lines = []
    for i, li in enumerate(r.lines):
        if subtotals is not None:
            sub = Decimal(subtotals.get(i, "0.00"))
        elif r.refunded_usd > 0 and li.quantity > 0 and li.units_refunded_or_removed > 0:
            sub = (li.net_value_usd * li.units_refunded_or_removed / li.quantity).quantize(Decimal("0.01"),
                                                                                         ROUND_HALF_UP)
        else:
            sub = Decimal("0.00")
        lines.append(li.model_copy(update={"refunded_subtotal_usd": sub}))
    return OrderRefundRecord.model_validate({**r.model_dump(), "lines": [li.model_dump() for li in lines],
                                             "refund_lines_read": True})

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _line(sku: str, qty: int, price: str, current: int | None = None) -> dict:
    return {"sku": sku, "quantity": qty, "currentQuantity": qty if current is None else current,
            "originalUnitPriceSet": money(price)}


class _Store:
    """Numbers orders 1, 2, 3, ... in the order they are added (created one hour apart, newest first)."""

    def __init__(self) -> None:
        self.nodes: list[dict] = []

    def add(self, *, total: str | None = None, **kw) -> int:
        """One order. Its ``totalPriceSet`` (read only by the refund form of the query, ADR 0020 amendment of Dec 9
        2026) is ``total`` or, by default, the lines' net value plus 8.25% tax plus $5.99 shipping."""
        n = len(self.nodes) + 1
        node = order(n, **kw)
        if total is None:
            net = sum((Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]) * li["quantity"]
                       - sum((Decimal(a["allocatedAmountSet"]["shopMoney"]["amount"])
                              for a in li["discountAllocations"]), Decimal("0"))
                       for li in node["lineItems"]["nodes"]), Decimal("0.00"))
            total = str((net * Decimal("1.0825")).quantize(Decimal("0.01"), ROUND_HALF_UP) + Decimal("5.99"))
        node["totalPriceSet"] = money(total, node["currencyCode"])
        self.nodes.append(node)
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
    # (the BOWL-6 order's total includes $41.75 freight and tax: the refund equals the total, not above it)
    s.add(lines=[_line("BOWL-6", 1, "100.00", 0)], status="REFUNDED", refunded="150.00", total="150.00")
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
    # items did not fit one page (no item value; its $600.00 total is above the refund, so no R2)
    s.add(lines=[_line("RARE-1", 3, "10.00", 0)], status="REFUNDED", refunded="30.00")
    s.add(lines=[_line("BULK-2", 1, "10.00", 0)], status="REFUNDED", refunded="500.00", more_lines=True,
          total="600.00")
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
    # AEGIS round 1: R4 is UNKNOWN with no figure (the shipping charge is not read).
    # Dec 9 2026 (Q-J3 / RQ-2, order total read): R2 is refund - order total, exact. GIFT-BOX 5151: $140.00 - $49.29
    # ($40.00 + $3.30 tax + $5.99 shipping) = $90.71 (the $90 + 12% allowance rule gave $5.20). CANDLE-5 5152
    # (cancelled): $120.00 - $38.47 ($30.00 + $2.48 + $5.99) = $81.53 (the allowance rule hid it).
    "shopify-order-5151": {"entity_type": "order", "evidence_class": "ESTIMATED", "amount_usd": "90.71",
                           "methodology_id": "refund_over_total"},
    "shopify-order-5152": {"entity_type": "order", "evidence_class": "ESTIMATED", "amount_usd": "81.53",
                           "methodology_id": "refund_over_total"},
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
