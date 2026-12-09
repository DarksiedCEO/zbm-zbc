"""Fake Amazon FBA export files for the Lane P tests (docs/rr/fba-reimbursement.md "Worked example").

Every identifier is invented: FNSKUs are X00FAKE..., orders 111-0000000-00000NN, reimbursement ids R-10NN, SKUs
FAKE-.... No real ASIN, seller id, order or person. ``planted()`` holds one case of each rule (figures worked by hand
in the spec); ``clean()`` holds the same kinds of rows with every unit and refund accounted for.
"""

from __future__ import annotations

START = "2026-08-01T00:00:00Z"
END = "2026-11-30T23:59:59Z"
RETURNS_START = "2026-07-01T00:00:00Z"


def adj(rid: str, date: str, fnsku: str, qty: int, reason: str, sku: str | None = "FAKE-MUG") -> dict:
    row = {"report": "inventory_adjustments", "record_id": rid, "date": date, "fnsku": fnsku, "quantity": str(qty),
           "reason": reason}
    if sku is not None:
        row["sku"] = sku
    return row


def reimb(rid: str, date: str, fnsku: str, sku: str | None, cash: int, inv: int, amount: str, *,
          order: str | None = None, reason: str = "lost_warehouse", original: str | None = None,
          currency: str = "USD") -> dict:
    row = {"report": "reimbursements", "record_id": rid, "date": date, "fnsku": fnsku, "quantity_cash": str(cash),
           "quantity_inventory": str(inv), "amount": amount, "currency": currency, "reason": reason}
    if sku is not None:
        row["sku"] = sku
    if order is not None:
        row["amazon_order_id"] = order
    if original is not None:
        row["original_reimbursement_id"] = original
    return row


def refund(rid: str, date: str, order: str, sku: str, qty: int, amount: str, currency: str = "USD") -> dict:
    return {"report": "refunds", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty), "amount": amount, "currency": currency}


def ret(rid: str, date: str, order: str, sku: str, qty: int) -> dict:
    return {"report": "customer_returns", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty)}


def value(rid: str, sku: str, amount: str, basis: str = "manufacturing_cost", currency: str = "USD") -> dict:
    return {"report": "sku_values", "record_id": rid, "sku": sku, "amount": amount, "currency": currency,
            "reason": basis}


def order_id(n: int) -> str:
    return f"111-0000000-{n:07d}"


def headers(rows: list[dict], **overrides: dict) -> list[dict]:
    """One header per report, declaring exactly the rows given (override any field per report by name)."""
    out = []
    for kind in ("inventory_adjustments", "reimbursements", "customer_returns", "refunds", "sku_values"):
        h = {"report": kind, "period_start": RETURNS_START if kind == "customer_returns" else START,
             "period_end": END, "row_count": sum(1 for r in rows if r["report"] == kind)}
        h.update(overrides.get(kind, {}))
        out.append(h)
    return out


def planted() -> list[dict]:
    """One case of each rule (the spec's worked example)."""
    return [
        # P1: X00FAKE001 lost 5 + damaged 2, found 1, reimbursed 4 (R-1001..R-1003): 2 left at $7.50 = $15.00.
        adj("adj-01", "2026-09-01", "X00FAKE001", 5, "Lost_Warehouse"),
        adj("adj-02", "2026-09-15", "X00FAKE001", 2, "damaged-warehouse"),
        adj("adj-03", "2026-10-01", "X00FAKE001", 1, "found"),
        adj("adj-04", "2026-09-02", "X00FAKE001", 10, "other"),
        # Inside the 30-day wait (after 2026-10-31): not judged.
        adj("adj-05", "2026-11-10", "X00FAKE002", 3, "lost_warehouse"),
        # No reimbursement at all for this FNSKU: a finding with no figure.
        adj("adj-06", "2026-08-20", "X00FAKE003", 4, "lost_warehouse", sku=None),
        # Fully reimbursed: nothing.
        adj("adj-07", "2026-09-05", "X00FAKE004", 2, "lost_warehouse"),
        # Reimbursed, then the reimbursement reversed: 1 left, no cash kept, so no figure.
        adj("adj-08", "2026-09-10", "X00FAKE005", 1, "lost_warehouse"),
        reimb("R-1001", "2026-09-20", "X00FAKE001", "FAKE-MUG", 2, 0, "15.00"),
        reimb("R-1002", "2026-09-25", "X00FAKE001", "FAKE-MUG", 1, 0, "8.00"),
        reimb("R-1003", "2026-09-26", "X00FAKE001", "FAKE-MUG", 0, 1, "0.00"),
        reimb("R-1004", "2026-09-28", "X00FAKE004", "FAKE-MUG", 2, 0, "20.00"),
        reimb("R-1005", "2026-09-20", "X00FAKE005", "FAKE-MUG", 1, 0, "9.00"),
        reimb("R-1006", "2026-10-05", "X00FAKE005", "FAKE-MUG", 1, 0, "9.00", original="R-1005",
              reason="reimbursement_reversal"),
        # P2 order 2 is reimbursed by this row; P3 finds it $5.00 below the BOWL's recorded value.
        reimb("R-1007", "2026-09-30", "X00FAKE006", "FAKE-BOWL", 1, 0, "20.00", order=order_id(2),
              reason="customer_return"),
        # Recorded value on a sale-price basis: not compared by default.
        reimb("R-1008", "2026-10-02", "X00FAKE007", "FAKE-CUP", 1, 0, "3.00"),
        # No recorded value for this SKU.
        reimb("R-1009", "2026-10-03", "X00FAKE008", "FAKE-PLATE", 1, 0, "4.00"),
        # P2
        refund("rf-01", "2026-09-01", order_id(1), "FAKE-MUG", 2, "30.00"),
        refund("rf-02", "2026-09-05", order_id(2), "FAKE-BOWL", 1, "22.50"),
        refund("rf-03", "2026-10-25", order_id(3), "FAKE-MUG", 1, "15.00"),
        refund("rf-04", "2026-09-20", order_id(4), "FAKE-MUG", 1, "15.00"),
        refund("rf-05", "2026-09-20", order_id(4), "FAKE-CUP", 1, "0.00"),
        refund("rf-06", "2026-09-08", order_id(5), "FAKE-MUG", 1, "14.00", currency="GBP"),
        refund("rf-07", "2026-08-15", order_id(6), "FAKE-CUP", 1, "0.00"),
        ret("rt-01", "2026-09-10", order_id(1), "FAKE-MUG", 1),
        ret("rt-02", "2026-09-12", order_id(9), "FAKE-MUG", 1),
        # P3 values
        value("v-01", "FAKE-MUG", "9.00"),
        value("v-02", "FAKE-BOWL", "25.00"),
        value("v-03", "FAKE-CUP", "6.00", basis="sale_price"),
    ]


def clean() -> list[dict]:
    """Every loss found or reimbursed at or above its value, every refund returned or reimbursed."""
    return [
        adj("adj-11", "2026-09-01", "X00FAKE011", 3, "lost_warehouse"),
        adj("adj-12", "2026-09-20", "X00FAKE011", 1, "found"),
        adj("adj-13", "2026-09-02", "X00FAKE012", 1, "damaged_warehouse"),
        reimb("R-1101", "2026-09-25", "X00FAKE011", "FAKE-MUG", 2, 0, "18.00"),
        reimb("R-1102", "2026-09-25", "X00FAKE012", "FAKE-MUG", 0, 1, "0.00"),
        reimb("R-1103", "2026-09-30", "X00FAKE013", "FAKE-BOWL", 1, 0, "25.00", order=order_id(12),
              reason="customer_return"),
        refund("rf-11", "2026-09-01", order_id(11), "FAKE-MUG", 2, "30.00"),
        refund("rf-12", "2026-09-05", order_id(12), "FAKE-BOWL", 1, "22.50"),
        ret("rt-11", "2026-08-25", order_id(11), "FAKE-MUG", 2),
        value("v-11", "FAKE-MUG", "9.00"),
        value("v-12", "FAKE-BOWL", "25.00"),
    ]


def body(rows: list[dict], client_id: str = "acme", **header_overrides: dict) -> dict:
    """A request body for POST /agents/fba-reimbursement/detect."""
    return {"client_id": client_id, "rows": rows, "reports": headers(rows, **header_overrides)}
