"""Lane P round 5, end to end: POST /agents/fba-reimbursement/detect -> canonical events -> P1-P3 -> rr_report.

One file holds all three red-team shapes of 7354ffd (H1 copy of a fully reversed payment, H2 copy of a reversal,
H3 local date-only copy), sent through the real FastAPI app with the switch on, then attached to a store scan and
rendered. Fake data only.
"""

from __future__ import annotations

from decimal import Decimal

import rr_report
from agents import fba_reimbursement as fba
from test_fba_reimbursement import scan, store  # noqa: F401  (pytest fixtures: a fake connected store and its scan)
from test_lane_p_rt_round import P1, P2, P3, figures, left_out, lost, on, paid, post, worth  # noqa: F401

O1 = "112-0000001-0000001"


def _rows() -> list[dict]:
    h1 = [lost("L1", "X00E1", 6, date="2026-08-05T10:00:00Z"),
          paid("R1", "X00E1", 3, 0, "90.00", sku="E2E-1", date="2026-08-06T10:00:00Z"),
          paid("V1", "X00E1", 3, 0, "90.00", sku="E2E-1", original="R1", date="2026-08-16T10:00:00Z"),
          paid("R1-K", "X00E1", 3, 0, "90.00", sku="E2E-1", date="2026-08-06")]
    h2 = [lost("L2", "X00E2", 5, date="2026-08-05T10:00:00Z"),
          paid("R2", "X00E2", 4, 0, "80.00", date="2026-08-06T10:00:00Z"),
          paid("V2", "X00E2", 2, 0, "40.00", original="R2", date="2026-08-20T10:00:00Z"),
          paid("V2-K", "X00E2", 2, 0, "40.00", original="R2", date="2026-08-20"),
          paid("R3", "X00E2", 1, 0, "20.00", date="2026-08-07T10:00:00Z"),
          {"report": "refunds", "record_id": "D1", "date": "2026-08-10T10:00:00Z", "amazon_order_id": O1,
           "sku": "E2E-R", "quantity": "2", "amount": "50.00", "currency": "USD"},
          paid("R4", "X00E3", 2, 0, "50.00", sku="E2E-R", amazon_order_id=O1, date="2026-08-12T10:00:00Z"),
          paid("V4", "X00E3", 1, 0, "25.00", sku="E2E-R", amazon_order_id=O1, original="R4",
               date="2026-08-25T10:00:00Z"),
          paid("V4-K", "X00E3", 1, 0, "25.00", sku="E2E-R", amazon_order_id=O1, original="R4", date="2026-08-25")]
    h3 = [worth("SV-U", "E2E-U", "50.00", basis="manufacturing_cost"),
          paid("R5", "X00E4", 2, 0, "20.00", sku="E2E-U", date="2026-08-31T03:00:00Z"),
          paid("R5-K", "X00E4", 2, 0, "20.00", sku="E2E-U", date="2026-08-30")]
    return h1 + h2 + h3


def test_route_to_report_counts_every_copy_once(on, scan):  # noqa: F811
    answer = post(_rows())
    assert figures(answer, P1) == {"X00E1": None, "X00E2": "40.00"}      # H1: no figure; H2: never $80.00
    assert figures(answer, P2) == {O1: "25.00"}                          # H2: never $50.00
    assert figures(answer, P3) == {"R5": "80.00"}                        # H3: never $160.00
    lo = left_out(answer)
    assert lo["possible_duplicate_reimbursement"] == 2 and lo["possible_duplicate_reversal"] == 2
    assert answer["coverage"]["covered"] is True
    rep = rr_report.build_report(scan, fba_reimbursement=answer)
    row = next(a for a in rep["agents"] if a["agent_id"] == fba.AGENT_ID)
    assert row["estimated_usd_in_window"] == "145.00" and row["findings_without_figure"] == 1
    md = rr_report.render_markdown(rep)
    assert "est. $145.00" in md and "possible duplicate reversal" in md
    # The same file in another row order gives the same answer.
    again = post(_rows()[::-1])
    assert sorted((f["finding_id"], (f["recoverable_value"] or {}).get("amount_usd")) for f in again["findings"]) == \
        sorted((f["finding_id"], (f["recoverable_value"] or {}).get("amount_usd")) for f in answer["findings"])
    assert Decimal(row["estimated_usd_in_window"]) == sum(
        Decimal(f["recoverable_value"]["amount_usd"]) for f in answer["findings"] if f["recoverable_value"])
