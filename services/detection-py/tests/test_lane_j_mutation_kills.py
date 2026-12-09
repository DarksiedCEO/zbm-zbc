"""Lane J mutation kills (eng-leak-25, Dec 9 2026): tests only, no production change (Lane J is at its AEGIS cap).

Targets the 13 survivors of GitHub Actions run 48278761926 on agents/refund_anomalies.py at cf1d924
(docs/rr/mutation-lane-j.md on claude/rr-mutation-2-20261209; MUT-J-01..13 in the refund findings brief).
Every test drives the real route ``POST /agents/refund-anomalies/detect`` with fake records (or, for the report
test, fake Shopify -> /stores/sync -> /stores/snapshot -> the route -> rr_report). Expected figures are worked
from the rule text in docs/rr/refund-anomalies.md, not read back from the detector.

Equivalent mutants (no test can kill them; argued here so the next run can list them as such):
  MUT-J-07 line 258  ``Fraction(0)`` -> ``Fraction(1)`` on a refund_below_price attribution: ``_sku_tallies`` reads
           ``reason`` first and never reads ``value`` of an attribution that has a reason; ``_attribute`` has no
           other caller.
  MUT-J-09 line 274  ``quantity <= 0`` -> ``quantity <= -1``: quantity is ``ge=0``, so only quantity-0 lines change
           path; such a line adds 0 to every total (units off = 0 - 0) and at most creates an empty tally, which
           ``sku_min_units_sold >= 1`` always skips; ``_attribute`` never puts a 0-unit line in ``off``.
  MUT-J-12 line 324  ``0 < t.value`` -> ``-1 < t.value``: credited money is never negative; at 0 the mutant computes
           min(0.00, 0.00) = 0, the same amount, and the same no-figure branch follows.

A correct test that fails on the lane head is a strict xfail naming the bug (no production code is changed here).
Fake data only: no network, no real store, no person.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Any

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from test_lane_j_support import (AGENT, AUTH, CENT, ROUTE, Seq, line, make_store, node, scan_from,
                                 sync_and_snapshot)

PLACED = "2026-11-19T12:00:00+00:00"
Record = dict[str, Any]


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def rec(oid: str, lines: list[tuple[str, int, int, str]] | list[tuple[str, int, int, str, str]], *,
        refunded: str = "0.00", status: str | None = None) -> Record:
    """One refund record as the snapshot carries it. A line is (sku, quantity, current quantity, unit price[,
    line discount]). Status follows the refund unless given."""
    out_lines = []
    for spec in lines:
        sku, qty, cur, price = spec[:4]
        entry = {"sku": sku, "quantity": qty, "current_quantity": cur, "unit_price_usd": price}
        if len(spec) == 5:
            entry["line_discount_usd"] = spec[4]
        out_lines.append(entry)
    if status is None:
        status = "partially_refunded" if Decimal(refunded) > 0 else "paid"
    return {"order_id": oid, "placed_at": PLACED, "financial_status": status, "cancelled": False, "edited": False,
            "refunded_usd": refunded, "lines_complete": True, "lines": out_lines, "codes_complete": True,
            "codes": []}


def base(count: int = 100, hits: int = 10) -> list[Record]:
    """``count`` one-unit BASE orders at $10.00; the first ``hits`` fully refunded (unit returned)."""
    return [rec(f"b{i}", [("BASE", 1, 0 if i < hits else 1, "10.00")], refunded="10.00" if i < hits else "0.00")
            for i in range(count)]


def hot(sku: str = "HOT", *, orders: int = 30, hits: int = 12, price: str = "40.00",
        refunded: str | None = None, extra: list[tuple[str, int, int, str]] | None = None,
        lead: list[tuple[str, int, int, str]] | None = None) -> list[Record]:
    """``orders`` one-unit orders of ``sku``; the first ``hits`` have the unit taken off and ``refunded`` (default the
    price) refunded. ``lead`` lines come before the SKU's line, ``extra`` lines after it (on every order)."""
    out = []
    for i in range(orders):
        hit = i < hits
        lines = [*(lead or []), (sku, 1, 0 if hit else 1, price), *(extra or [])]
        out.append(rec(f"{sku.lower()[:8]}{i}", lines, refunded=(refunded or price) if hit else "0.00"))
    return out


def detect(client: TestClient, records: list[Record], rules: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    body: dict[str, Any] = {"client_id": "acme", "refunds": records}
    if rules is not None:
        body["rules"] = rules
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    findings = r.json()["findings"]
    assert {f["agent_id"] for f in findings} <= {AGENT}
    return findings


def by_rule(findings: list[dict[str, Any]], rule: str) -> list[dict[str, Any]]:
    return [f for f in findings if f["methodology_id"] == rule]


def one_sku(findings: list[dict[str, Any]], sku: str) -> dict[str, Any]:
    (f,) = [f for f in by_rule(findings, "refund_sku_rate") if f"SKU {sku}:" in f["cause_description"]]
    return f


def r1_figure(value: Fraction, hit: int, total: int, rest_hit: int, rest_total: int) -> Decimal:
    """The doc's R1 figure: value x (rate - base) / rate, half-up to the cent, never above value rounded down."""
    rate, rest = Fraction(hit, total), Fraction(rest_hit, rest_total)
    exact = value * (rate - rest) / rate

    def dec(x: Fraction) -> Decimal:
        return Decimal(x.numerator) / Decimal(x.denominator)
    return min(dec(exact).quantize(CENT, ROUND_HALF_UP), dec(value).quantize(CENT, ROUND_DOWN))


def amount(f: dict[str, Any]) -> Decimal | None:
    rv = f["recoverable_value"]
    return None if rv is None else Decimal(rv["amount_usd"])


# ---- MUT-J-01 (line 117): an identifier of exactly ID_MAX_CHARS is kept as the entity id ---------------------

def test_sku_of_exactly_the_id_limit_is_its_own_entity_id(client: TestClient) -> None:
    sku = "SKU-" + "X" * 60
    assert len(sku) == 64                                    # zbm_schema.limits.ID_MAX_CHARS
    f = one_sku(detect(client, hot(sku) + base()), sku)
    assert f["entity_id"] == sku


# ---- MUT-J-02 (line 125): the percent text in R1 and R3 findings ----------------------------------------------

def test_r1_cause_states_both_rates_as_percent_with_one_decimal(client: TestClient) -> None:
    f = one_sku(detect(client, hot() + base()), "HOT")
    assert f["cause_description"].startswith(
        "SKU HOT: 12 of 30 units sold in the window were refunded (40.0%), against 10.0% for every other unit the "
        "store sold (10 of 100).")


def test_percent_text_rounds_half_up(client: TestClient) -> None:
    # rest of store 5 of 80 = 6.25% exactly: one decimal half-up is 6.3%
    f = one_sku(detect(client, hot() + base(80, 5)), "HOT")
    assert "(40.0%), against 6.3% for every other unit" in f["cause_description"]


# ---- MUT-J-03 (line 145): the rate-ratio boundary --------------------------------------------------------------

def _ratio_store(hit: int) -> list[Record]:
    """HOT: one order of 1000 units, ``hit`` of them taken off (exchange, nothing refunded); rest 10 of 100."""
    return [rec("ratio", [("HOT", 1000, 1000 - hit, "1.00")])] + base()


def test_rate_exactly_at_the_ratio_is_flagged_and_just_below_is_not(client: TestClient) -> None:
    # rate 300/1000 = 3.00x of 10% (gap 20 points): flagged; 298/1000 = 2.98x: not (x101 would make it 3.0098x)
    (f,) = by_rule(detect(client, _ratio_store(300)), "refund_sku_rate")
    assert "SKU HOT: 300 of 1000" in f["cause_description"]
    assert by_rule(detect(client, _ratio_store(298)), "refund_sku_rate") == []


# ---- MUT-J-04 (line 182): R4 on an order whose items are worth more than $0 and at most $1 ---------------------

def test_r4_flags_an_order_with_items_worth_one_dollar(client: TestClient) -> None:
    # $25.00 refunded, unit kept, items $1.00: under R2 ($1.00 + $90.12), at the R4 minimum ($25.00)
    (f,) = detect(client, [rec("tiny", [("PIN", 1, 1, "1.00")], refunded="25.00")])
    assert f["methodology_id"] == "refund_no_units" and f["entity_id"] == "tiny"
    assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None


def test_r4_skips_an_order_with_free_items(client: TestClient) -> None:
    assert detect(client, [rec("free", [("PIN", 1, 1, "0.00")], refunded="25.00")]) == []


# ---- MUT-J-05 (line 246): an untouched line of another SKU does not make the order ambiguous -------------------

def test_untouched_line_of_another_sku_keeps_the_order_attributable(client: TestClient) -> None:
    records = hot(extra=[("SIDE", 1, 1, "5.00")]) + base()
    f = one_sku(detect(client, records), "HOT")
    # rest of store: SIDE 30 units (none off) + BASE 10 of 100
    assert amount(f) == r1_figure(Fraction(12 * 40), 12, 30, 10, 130)
    assert "on the 12 orders where only this SKU's units were taken off" in f["cause_description"]
    assert "not in any figure" not in f["cause_description"]


# ---- MUT-J-06 (line 255): units paid more than $0 and at most $1 are not "free units" -------------------------

def test_one_dollar_units_are_credited_not_counted_as_free(client: TestClient) -> None:
    f = one_sku(detect(client, hot(price="1.00") + base()), "HOT")
    assert amount(f) == r1_figure(Fraction(12), 12, 30, 10, 100) == Decimal("9.00")
    assert "free units" not in f["cause_description"]


def test_one_cent_units_are_credited(client: TestClient) -> None:
    f = one_sku(detect(client, hot(price="0.01") + base()), "HOT")
    assert amount(f) == Decimal("0.09")                      # $0.12 x 0.75, half-up; under $0.12 rounded down
    assert f["evidence_class"] == "ESTIMATED"


# ---- MUT-J-08 (line 261): the tax-share edge of the attribution -----------------------------------------------

def test_refund_exactly_at_price_plus_tax_share_is_attributed_and_a_cent_more_is_not(client: TestClient) -> None:
    # 11 orders refunded $112.00 on a $100.00 unit (exactly +12%): credited $100.00 each; 1 at $112.01: not
    records = hot(price="100.00", hits=11, refunded="112.00")
    records[11] = rec("over", [("HOT", 1, 0, "100.00")], refunded="112.01")
    f = one_sku(detect(client, records + base()), "HOT")
    assert amount(f) == r1_figure(Fraction(1100), 12, 30, 10, 100) == Decimal("825.00")
    assert "on the 11 orders" in f["cause_description"]
    assert "refund above their price plus tax: 1" in f["cause_description"]


# ---- MUT-J-10 (line 275): a zero-quantity line is skipped, not the end of the order ---------------------------

def test_zero_quantity_line_before_the_sku_line_is_skipped(client: TestClient) -> None:
    records = hot(lead=[("GHOST", 0, 0, "5.00")]) + base()
    findings = detect(client, records)
    f = one_sku(findings, "HOT")
    assert amount(f) == r1_figure(Fraction(480), 12, 30, 10, 100)
    assert "12 of 30 units" in f["cause_description"]
    assert not [g for g in findings if "GHOST" in g["cause_description"]]


# ---- MUT-J-11 (line 289): exchanges ($0 credited) are not counted as attributed orders ------------------------

def test_exchanges_are_not_counted_among_the_attributed_orders(client: TestClient) -> None:
    records = hot(hits=15)
    for i in range(12, 15):                                  # units taken off, nothing refunded: exchanges
        records[i] = rec(f"exch{i}", [("HOT", 1, 0, "40.00")])
    f = one_sku(detect(client, records + base()), "HOT")
    assert amount(f) == r1_figure(Fraction(480), 15, 30, 10, 100)
    assert "on the 12 orders where only this SKU's units were taken off" in f["cause_description"]
    assert "$480.00." in f["cause_description"]


# ---- MUT-J-13 (line 329): a figure of more than $0 and at most $1 is a figure ---------------------------------

def test_sku_figure_under_one_dollar_is_estimated_with_its_figure(client: TestClient) -> None:
    f = one_sku(detect(client, hot(price="0.05") + base()), "HOT")
    assert amount(f) == r1_figure(Fraction(60, 100), 12, 30, 10, 100) == Decimal("0.45")
    assert f["evidence_class"] == "ESTIMATED"
    assert "Est. $0.45 of the refunds" in f["cause_description"]
    assert "No dollar figure" not in f["cause_description"]


def test_sku_figure_of_exactly_one_dollar_is_estimated(client: TestClient) -> None:
    # 12 refunds of $0.10 = $1.20 credited; rest of store 10 of 150 (1/15): share (2/5 - 1/15) / (2/5) = 5/6
    f = one_sku(detect(client, hot(price="0.10") + base(150, 10)), "HOT")
    assert amount(f) == r1_figure(Fraction(120, 100), 12, 30, 10, 150) == Decimal("1.00")
    assert f["evidence_class"] == "ESTIMATED"


def test_sub_dollar_figure_end_to_end_through_the_snapshot_and_report(client: TestClient, tmp_path,
                                                                      monkeypatch) -> None:
    seq = Seq()
    nodes = []
    for i in range(30):
        hit = i < 12
        nodes.append(node(seq(), [line("PENNY", 1, "0.05", kept=0 if hit else 1)], refunded="0.05" if hit else "0.00"))
    for i in range(100):
        hit = i < 10
        nodes.append(node(seq(), [line("BASE", 1, "10.00", kept=0 if hit else 1)],
                          refunded="10.00" if hit else "0.00"))
    make_store(tmp_path, monkeypatch, nodes)
    snap = sync_and_snapshot(client)
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": snap["refunds"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    findings = r.json()["findings"]
    (f,) = findings
    assert f["evidence_class"] == "ESTIMATED" and amount(f) == Decimal("0.45")
    assert "(40.0%), against 10.0%" in f["cause_description"]
    rep = rr_report.build_report(scan_from(client, snap, findings))
    (row,) = [a for a in rep["agents"] if a["agent_id"] == AGENT]
    assert row["estimated_usd_in_window"] == "0.45" and row["findings_without_figure"] == 0
    assert "est. $0.45" in rr_report.render_markdown(rep)


# ---- Found while killing MUT-J-13: credited money under a cent is called "no money refunded" -------------------

@pytest.mark.xfail(strict=True, reason=(
    "MUT-J-BUG-1 (Low): R1 credits $0.009 to a SKU (a $0.01 refund on 5 units whose net paid price is $0.0018 each);"
    " the figure is capped at the credited money rounded down ($0.00), so the finding takes the no-figure branch and"
    " its text says 'No money was refunded for these units (exchanges or removals).' Money was refunded and"
    " credited; docs/rr/refund-anomalies.md R1 says the no-figure text says which case applies."))
def test_credited_money_under_a_cent_is_not_described_as_nothing_refunded(client: TestClient) -> None:
    # 50 units at $0.01 less a $0.41 line discount: $0.0018 net each; 5 taken off, $0.01 refunded (within +12%)
    records = [rec("dust", [("DUST", 50, 45, "0.01", "0.41")], refunded="0.01")] + base(100, 0)
    f = one_sku(detect(client, records), "DUST")
    assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
    assert "No money was refunded" not in f["cause_description"]
