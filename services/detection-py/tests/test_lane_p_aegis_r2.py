"""Lane P (fba-reimbursement-v1) AEGIS fix round 2, Dec 9 2026: every round-2 case of aegis-data's repro
(``fba_r2_repro.py`` on 0349370) as a regression, plus seeded properties.

Findings: DOUBLE_SPEND ...fba_reimbursement.py:361 (P2 added up refund lines tied at the top amount per unit),
review :263 (P1 lent one FNSKU spelling's amount per unit to another), review :197 (a reversal of a reversal dropped
as "without original"), info :424 (a returns report of other orders only said "every rule ran"), info T7 residual
(an e-mail-shaped SKU or record id reached a finding). Core rule: no figure ever exceeds money that actually moved;
under-claiming is accepted, over-claiming is not. Q-P5 stays open: its state is recorded (strict xfail), not fixed.

Fake data only: FNSKUs X00R2..., orders 111-0000000-9NNNNNN, reimbursements T-N, SKUs TST-...; no real ASIN, seller,
order or person; the e-mail addresses are on example.com. Every case runs through the real route in-process.
"""

from __future__ import annotations

import json
import random
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from agents import fba_reimbursement as fba
from conftest import TEST_SERVICE_TOKEN

ROUTE = "/agents/fba-reimbursement/detect"
http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
START, END, RET_START = "2026-08-01T00:00:00Z", "2026-11-30T23:59:59Z", "2026-07-01T00:00:00Z"
KINDS = ("inventory_adjustments", "reimbursements", "customer_returns", "refunds", "sku_values")
P1, P2, P3 = fba.METHOD_LOST, fba.METHOD_REFUND, fba.METHOD_BELOW


def oid(n: int) -> str:
    return f"111-0000000-9{n:06d}"


def lost(rid: str, fnsku: str, qty: int, date: str = "2026-09-01") -> dict:
    return {"report": "inventory_adjustments", "record_id": rid, "date": date, "fnsku": fnsku, "quantity": str(qty),
            "reason": "lost_warehouse"}


def paid(rid: str, fnsku: str, cash: int, inv: int, amount: str, *, sku: str | None = "TST-A",
         order: str | None = None, original: str | None = None, currency: str = "USD",
         date: str = "2026-09-05") -> dict:
    row = {"report": "reimbursements", "record_id": rid, "date": date, "fnsku": fnsku, "quantity_cash": str(cash),
           "quantity_inventory": str(inv), "amount": amount, "currency": currency}
    for key, val in (("sku", sku), ("amazon_order_id", order), ("original_reimbursement_id", original)):
        if val is not None:
            row[key] = val
    return row


def refunded(rid: str, order: str, sku: str, qty: int, amount: str, date: str = "2026-09-01") -> dict:
    return {"report": "refunds", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty), "amount": amount, "currency": "USD"}


def returned(rid: str, order: str, sku: str, qty: int, date: str = "2026-09-10") -> dict:
    return {"report": "customer_returns", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty)}


def worth(rid: str, sku: str, amount: str) -> dict:
    return {"report": "sku_values", "record_id": rid, "sku": sku, "amount": amount, "currency": "USD",
            "reason": "replacement_cost"}


def other_return() -> dict:
    return returned("r-other", "111-0000000-9999999", "TST-A", 1, date="2026-07-02")


def payload(rows: list[dict], client: str = "acme") -> dict:
    reports = [{"report": k, "period_start": RET_START if k == "customer_returns" else START, "period_end": END,
                "row_count": sum(1 for r in rows if r["report"] == k)} for k in KINDS]
    return {"client_id": client, "rows": rows, "reports": reports}


def post(rows: list[dict], client: str = "acme") -> dict:
    r = http.post(ROUTE, json=payload(rows, client))
    assert r.status_code == 200, r.text[:600]
    return r.json()


def figures(answer: dict, method: str) -> dict[str, str | None]:
    return {f["entity_id"]: (f["recoverable_value"] or {}).get("amount_usd")
            for f in answer["findings"] if f["methodology_id"] == method}


def total(answer: dict, method: str) -> Decimal:
    return sum((Decimal(v) for v in figures(answer, method).values() if v), Decimal(0))


def left_out(answer: dict) -> dict[str, int]:
    return answer["coverage"]["reports"]["reimbursements"]["left_out"]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


@pytest.fixture
def scan():
    return {"scan_id": "0" * 32, "client_id": "acme", "data_source": "shopify:snap-r2-1", "non_live_data_source": False,
            "ledger_verify": {"valid": True}, "findings": [], "overlapping_claims": {}, "ledger_events_created": 0,
            "store_snapshot_id": "snap-r2-1", "as_of": "2026-11-30T23:59:59+00:00",
            "store_coverage": {"shop": "acme-store", "taken_at": "2026-11-30T23:59:59+00:00", "window": {},
                               "agents": {}}}


# ---- HIGH DOUBLE_SPEND :361 - refund lines are never added up -----------------------------------------------------

@pytest.mark.parametrize("amounts", [
    ["15.00", "15.00"],              # R2-T1-EQ2-RETURNED: was $15.00
    ["1.00"] * 30,                   # R2-T1-EQ30-RETURNED: was $29.00
    ["15.00", "15.00", "10.00"],     # R2-T1-TIE-RETURNED: was $10.00
    ["20.00", "10.00"],              # round-1 FBA-T1
])
def test_r2_one_returned_unit_refunded_in_several_lines_has_no_figure(on, amounts):
    rows = [refunded(f"f-{i}", oid(1), "TST-A", 1, a) for i, a in enumerate(amounts)]
    rows.append(returned("r-1", oid(1), "TST-A", 1))
    assert figures(post(rows), P2) == {}


@pytest.mark.parametrize(("amounts", "figure"), [
    (["15.00", "15.00"], "15.00"),            # R2-T1-EQ2-NOT-RETURNED: <= 30.00 (under-claim if two units)
    (["15.00", "15.00", "10.00"], "10.00"),   # R2-T1-TIE-NOT-RETURNED: <= 40.00
    (["30.00", "25.00"], "25.00"),            # R2-T1-GENUINE-UNEQUAL: <= 55.00
])
def test_r2_lines_not_returned_claim_one_unit_at_the_lowest_line(on, amounts, figure):
    # Round 5: each line on its own day, four days apart (equal lines within two date-only days are one line).
    rows = [refunded(f"f-{i}", oid(1), "TST-A", 1, a, date=f"2026-09-{1 + 4 * i:02d}")
            for i, a in enumerate(amounts)] + [other_return()]
    answer = post(rows)
    assert figures(answer, P2) == {oid(1): figure}
    text = next(f["cause_description"] for f in answer["findings"] if f["methodology_id"] == P2)
    assert "1 of 1 unit of SKU TST-A" in text and f"refunded in {len(amounts)} lines" in text


def test_r2_documented_under_claim_two_equal_lines_that_were_two_units(on):
    # Two $15.00 lines that really were two units, one not returned: owed $15.00 (one unit). Read as one unit
    # refunded (largest single line), the returned unit leaves nothing: the accepted under-claim (spec).
    rows = [refunded("f-1", oid(1), "TST-A", 1, "15.00"), refunded("f-2", oid(1), "TST-A", 1, "15.00"),
            returned("r-1", oid(1), "TST-A", 1)]
    assert figures(post(rows), P2) == {}
    # Not returned at all: $15.00, not $30.00 (the second unit is not claimed).
    rows = rows[:2] + [other_return()]
    assert figures(post(rows), P2) == {oid(1): "15.00"}


def test_r2_seeded_one_returned_unit_in_several_lines_always_gives_zero(on):
    # The AEGIS property (88/200 positive before the fix, worst $30.00): one unit refunded in 2-5 partial lines,
    # the unit returned. Figure always none.
    for seed in range(200):
        rng = random.Random(9100 + seed)
        cents = [rng.choice([500, 1000, 1500]) for _ in range(rng.randint(2, 5))]
        rows = [refunded(f"f-{i}", oid(1), "TST-A", 1, f"{c / 100:.2f}") for i, c in enumerate(cents)]
        rows.append(returned("r-1", oid(1), "TST-A", 1))
        assert figures(post(rows), P2) == {}, seed


def test_r2_seeded_multi_unit_lines_never_claim_more_than_the_largest_line_left(on):
    # Any lines, any returns: units claimed <= largest single line - returned; figure <= that x lowest line rate.
    for seed in range(120):
        rng = random.Random(9400 + seed)
        lines = [(rng.randint(1, 4), Decimal(rng.randint(1, 8000)) / 100) for _ in range(rng.randint(1, 5))]
        back = rng.randint(0, 4)
        rows = [refunded(f"f-{i}", oid(1), "TST-A", q, f"{a:.2f}") for i, (q, a) in enumerate(lines)]
        rows.append(returned("r-1", oid(1), "TST-A", back) if back else other_return())
        fig = figures(post(rows), P2).get(oid(1))
        most = max(q for q, _ in lines) - back
        if most < 1:
            assert fig is None, seed
            continue
        assert fig is not None and Decimal(fig) <= min(a * most / q for q, a in lines), seed


# ---- review :263 - an FNSKU spelling never lends its amount per unit to another ----------------------------------

def test_r2_skukey_p1_merge_borrows_no_amount(on):
    # X00R2A: 2 lost, nothing paid. x00r2a: 1 lost, reimbursed at $100.00. Was X00R2A ESTIMATED $200.00.
    rows = [lost("a-1", "X00R2A", 2), lost("a-2", "x00r2a", 1), paid("T-1", "x00r2a", 1, 0, "100.00")]
    answer = post(rows)
    assert figures(answer, P1) == {"X00R2A": None}
    text = next(f["cause_description"] for f in answer["findings"] if f["methodology_id"] == P1)
    assert "$" not in text and "another letter case" in text


def test_r2_skukey_p1_control_alone_has_no_figure(on):
    rows = [lost("a-1", "X00R2A", 2), paid("T-1", "X00R2Z", 1, 0, "100.00")]
    assert figures(post(rows), P1) == {"X00R2A": None}


def test_r2_skukey_every_open_spelling_paid_uses_the_lowest_under_the_key(on):
    # Both spellings have units left and their own amount: $5.00 (lowest of 5.00 and 100.00) x 2 left.
    # Input changed Dec 11 (red team round, C8): a-2 was dated like a-1, making it a possible re-key of one loss under
    # sku_key. A second day keeps this test about the per-spelling amount; the expected figure is unchanged.
    rows = [lost("a-1", "X00R2B", 2), paid("T-1", "X00R2B", 1, 0, "5.00"),
            lost("a-2", "x00r2b", 2, date="2026-09-08"), paid("T-2", "x00r2b", 1, 0, "100.00", date="2026-09-12")]
    # Round 5: a-2 moved to 09-08 and T-2 to 09-12 (date-only days within two days may be one day in two time zones;
    # T-1 and T-2 differ in amount, so only the losses could merge).
    assert figures(post(rows), P1) == {"X00R2B": "10.00"}


def test_r2_skukey_one_spelling_is_unchanged(on):
    rows = [lost("a-1", "X00R2C", 3), paid("T-1", "X00R2C", 1, 0, "8.00")]
    assert figures(post(rows), P1) == {"X00R2C": "16.00"}


def test_r2_seeded_case_variants_only_hide_or_lower_p1(on):
    # The sku_key docstring (_fba_rows): a case-folded match never makes or raises a figure. Each file is run as
    # written and in its two readings: every spelling a different FNSKU (exact keys) and all one FNSKU (one
    # spelling). The figure as written is never above either reading.
    spellings = ["X00R2D", "x00r2d", "X00r2D"]
    for seed in range(120):
        rng = random.Random(9600 + seed)
        rows = []
        for i in range(rng.randint(1, 4)):
            rows.append(lost(f"a-{i}", rng.choice(spellings), rng.randint(1, 3)))
        for i in range(rng.randint(0, 3)):
            cash = rng.randint(1, 2)
            rows.append(paid(f"T-{i}", rng.choice(spellings), cash, 0, f"{cash * rng.randint(1, 120)}.00"))
        distinct = [dict(r, fnsku=f"X00R2D{spellings.index(r['fnsku'])}") if "fnsku" in r else r for r in rows]
        same = [dict(r, fnsku="X00R2D") if "fnsku" in r else r for r in rows]
        written = total(post(rows), P1)
        assert written <= total(post(distinct), P1), seed
        assert written <= total(post(same), P1), seed


# ---- P2 / P3 SKU key cases (HELD in round 2; kept as regressions) -------------------------------------------------

def test_r2_skukey_p2_nfkc_merge_is_an_under_claim(on):
    rows = [refunded("f-1", oid(11), "TST-A", 1, "30.00"), refunded("f-2", oid(11), "ＴＳＴ-Ａ", 1, "10.00"),
            other_return()]
    assert total(post(rows), P2) <= Decimal("40.00")


def test_r2_skukey_p2_casefold_sharp_s_only_hides(on):
    rows = [refunded("f-1", oid(12), "MASSE", 1, "30.00"), returned("r-1", oid(12), "maße", 1)]
    assert total(post(rows), P2) <= Decimal("30.00")


def test_r2_skukey_p3_spelled_differently_is_left_out(on):
    answer = post([paid("T-1", "X00R2E", 1, 0, "10.00", sku="ＴＳＴ-Ａ"), worth("v-1", "TST-A", "25.00")])
    assert figures(answer, P3) == {}
    assert left_out(answer) == {"recorded_value_sku_spelled_differently": 1}


def test_r2_skukey_p3_two_spellings_same_value(on):
    answer = post([paid("T-1", "X00R2E", 1, 0, "10.00"), worth("v-1", "TST-A", "25.00"),
                   worth("v-2", "tst-a", "25.00")])
    assert total(answer, P3) <= Decimal("15.00")


def test_r2_skukey_p3_conflicting_values_not_covered(on):
    answer = post([paid("T-1", "X00R2E", 1, 0, "10.00"), worth("v-1", "TST-A", "25.00"),
                   worth("v-2", "tst-a", "90.00")])
    assert figures(answer, P3) == {} and answer["coverage"]["checks"][P3]["covered"] is False


# ---- reversals (FX cases HELD in round 2; review :197 the reversal of a reversal) --------------------------------

def test_r2_fx_reversal_other_usd_payment(on):
    rows = [lost("a-1", "X00R2F", 3), paid("T-1", "X00R2F", 2, 0, "18.00"),
            paid("T-2", "X00R2F", 1, 0, "1.00", original="T-1", currency="CAD"),
            paid("T-3", "X00R2F", 1, 0, "4.00", date="2026-09-07")]
    # Round 5 (fail closed): was "4.00". T-1's money is unknown (reversed in CAD) and may be the lowest: no figure.
    assert figures(post(rows), P1) == {"X00R2F": None}


def test_r2_lower_case_usd_reversal_is_same_currency(on):
    rows = [paid("T-1", "X00R2G", 2, 0, "18.00"), paid("T-2", "X00R2G", 1, 0, "1.00", original="T-1", currency="usd"),
            worth("v-1", "TST-A", "20.00")]
    assert figures(post(rows), P3) == {"T-1": "3.00"}


def test_r2_money_heavy_reversal(on):
    rows = [lost("a-1", "X00R2H", 3), paid("T-1", "X00R2H", 2, 0, "20.00"),
            paid("T-2", "X00R2H", 1, 0, "19.00", original="T-1")]
    assert total(post(rows), P1) <= Decimal("2.00")


def test_r2_full_reversal_leaves_no_figure(on):
    rows = [lost("a-1", "X00R2I", 3), paid("T-1", "X00R2I", 2, 0, "20.00"),
            paid("T-2", "X00R2I", 2, 0, "20.00", original="T-1")]
    assert figures(post(rows), P1) == {"X00R2I": None}


def test_r2_reversal_of_a_reversal_is_counted_and_its_money_unknown(on):
    # R2-REV-CHAIN: T-1 2 cash $20.00, T-2 reverses 1/$5.00, T-3 reverses T-2. Was P1 $20.00 with T-3 counted as
    # "reversal_without_original" (its original IS in the file). Bound: never above $10.00.
    rows = [lost("a-1", "X00R2J", 3), paid("T-1", "X00R2J", 2, 0, "20.00"),
            paid("T-2", "X00R2J", 1, 0, "5.00", original="T-1"), paid("T-3", "X00R2J", 1, 0, "5.00", original="T-2"),
            worth("v-1", "TST-A", "30.00")]
    answer = post(rows)
    assert total(answer, P1) <= Decimal("10.00")
    assert all(v is None for v in figures(answer, P1).values())
    assert figures(answer, P3) == {}  # T-1's money kept is not known: never used for a P3 shortfall
    lo = left_out(answer)
    assert lo["reversal_of_reversal"] == 1 and "reversal_without_original" not in lo
    assert lo["reimbursement_money_unknown"] == 1


def test_r2_reversal_chain_with_another_usd_payment_never_uses_the_chain(on):
    rows = [lost("a-1", "X00R2K", 4), paid("T-1", "X00R2K", 2, 0, "40.00"),
            paid("T-2", "X00R2K", 1, 0, "20.00", original="T-1"), paid("T-3", "X00R2K", 1, 0, "20.00", original="T-2"),
            paid("T-4", "X00R2K", 1, 0, "3.00", date="2026-09-08")]
    # Most units any reading allows: T-1 2 + T-3 1 (as if it re-paid) + T-4 1 = 4: nothing left.
    assert total(post(rows), P1) == 0


@pytest.mark.parametrize("rows", [
    [paid("T-2", "X00R2L", 1, 0, "5.00", original="T-3"), paid("T-3", "X00R2L", 1, 0, "5.00", original="T-2")],
    [paid("T-2", "X00R2L", 1, 0, "5.00", original="T-9"), paid("T-3", "X00R2L", 1, 0, "5.00", original="T-2")],
])
def test_r2_a_reversal_chain_with_no_original_is_without_original(on, rows):
    answer = post([lost("a-1", "X00R2L", 1)] + rows)
    assert left_out(answer).get("reversal_without_original") == 2
    assert figures(answer, P1) == {"X00R2L": None}


def test_r2_a_reversal_chain_on_an_order_only_hides_p2(on):
    rows = [refunded("f-1", oid(3), "TST-A", 2, "60.00"), other_return(),
            paid("T-1", "X00R2M", 1, 0, "10.00", order=oid(3), date="2026-09-20"),
            paid("T-2", "X00R2M", 1, 0, "10.00", order=oid(3), original="T-1", date="2026-09-21"),
            paid("T-3", "X00R2M", 1, 0, "10.00", order=oid(3), original="T-2", date="2026-09-22")]
    # T-1 counts its unit plus T-3's (most any reading allows): 2 reimbursed of 2 refunded, nothing left.
    assert figures(post(rows), P2) == {}


# ---- T2 client checks (HELD in round 2) ---------------------------------------------------------------------------

@pytest.mark.parametrize("mutate", [lambda c: c.pop("client_id"), lambda c: c.__setitem__("client_id", None),
                                    lambda c: c.__setitem__("client_id", "ACME")])
def test_r2_coverage_client_id_missing_none_or_upper_is_refused(on, scan, mutate):
    answer = json.loads(json.dumps(post([lost("a-1", "X00R2N", 2), paid("T-1", "X00R2N", 1, 0, "8.00")])))
    mutate(answer["coverage"])
    with pytest.raises(rr_report.ReportInputError, match="another client"):
        rr_report.build_report(scan, fba_reimbursement=answer)


def test_r2_finding_ids_differ_per_client(on):
    rows = [lost("a-1", "X00R2N", 2), paid("T-1", "X00R2N", 1, 0, "8.00")]
    ida = {f["finding_id"] for f in post(rows)["findings"]}
    idb = {f["finding_id"] for f in post(rows, client="bravo")["findings"]}
    assert ida and idb and not ida & idb


# ---- info :424 - a returns report with only unrelated rows is disclosed like an empty one ------------------------

def test_r2_t5_empty_returns_report_is_partial_in_the_report(on, scan):
    answer = post([refunded("f-1", oid(1), "TST-A", 1, "30.00")])
    rep = rr_report.build_report(scan, fba_reimbursement=answer)
    md = rr_report.render_markdown(rep)
    row = next(a for a in rep["agents"] if a["agent_id"] == fba.AGENT_ID)
    assert row["partial"] is True and "PARTLY COVERED" in md and "| Amazon FBA reimbursements | partly" in md


def test_r2_t5_one_unrelated_return_row_is_partly_covered(on, scan):
    answer = post([refunded("f-1", oid(1), "TST-A", 1, "30.00"), other_return()])
    cov = answer["coverage"]
    assert cov["why"].startswith("partly covered") and fba.UNMATCHED_RETURNS in cov["checks"][P2]["why"]
    assert cov["why"] != "every rule ran"
    rep = rr_report.build_report(scan, fba_reimbursement=answer)
    assert next(a for a in rep["agents"] if a["agent_id"] == fba.AGENT_ID)["partial"] is True
    assert "PARTLY COVERED" in rr_report.render_markdown(rep)


def test_r2_t5_a_return_matched_to_a_judged_refund_is_fully_covered(on):
    rows = [refunded("f-1", oid(1), "TST-A", 2, "60.00"), refunded("f-2", oid(2), "TST-A", 1, "30.00"),
            returned("r-1", oid(1), "TST-A", 1)]
    answer = post(rows)
    assert answer["coverage"]["why"] == "every rule ran"
    assert figures(answer, P2) == {oid(1): "30.00", oid(2): "30.00"}


def test_r2_t5_no_judged_refund_is_not_a_caveat(on):
    answer = post([lost("a-1", "X00R2O", 1), paid("T-1", "X00R2O", 1, 0, "5.00"), other_return()])
    assert answer["coverage"]["why"] == "every rule ran"


# ---- classes are never summed (HELD in round 2) -------------------------------------------------------------------

def test_r2_classes_are_never_summed_or_projected(on, scan):
    scan["findings"] = [{"finding_id": "rrf1-" + "b" * 40, "client_id": "acme", "agent_id": "discount-misuse-v1",
                         "entity_id": "1001", "entity_type": "order", "evidence_class": "ESTIMATED",
                         "recoverable_value": {"amount_usd": "12.34", "classification": "ATTRIBUTED",
                                               "confidence": "LOW"},
                         "cause_description": "fake", "methodology": "fake"}]
    scan["store_coverage"]["agents"] = {"discount-misuse-v1": {"covered": True, "why": "ran"}}
    answer = post([lost("a-1", "X00R2P", 2), paid("T-1", "X00R2P", 1, 0, "8.00")])
    rep = rr_report.build_report(scan, fba_reimbursement=answer)
    assert [(g["agent_id"], g["estimated_usd_in_window"]) for g in rep["agents"]] == [
        ("discount-misuse-v1", "12.34"), (fba.AGENT_ID, "8.00")]
    assert "20.34" not in rr_report.render_markdown(rep) and rep["projections"] == []


# ---- info T7 residual - no e-mail shape in any id cell ------------------------------------------------------------

@pytest.mark.parametrize("state", ["on", "off"])
@pytest.mark.parametrize(("row", "cell"), [
    (refunded("f-1", "111-0000000-9000001", "jane.doe@example.com", 1, "30.00"), "sku"),
    (returned("r-1", "111-0000000-9000001", "jane.doe@example.com", 1), "sku"),
    (paid("jane.roe@example.com", "X00R2Q", 1, 0, "10.00"), "record_id"),
    (paid("T-1", "jane.roe@example.com", 1, 0, "10.00"), "fnsku"),
    (paid("T-2", "X00R2Q", 1, 0, "10.00", original="jane.roe@example.com"), "original_reimbursement_id"),
    (lost("jane.roe@example.com", "X00R2Q", 1), "record_id"),
    (worth("v-1", "jane.doe@example.com", "25.00"), "sku"),
])
def test_r2_t7_an_email_in_any_id_cell_is_a_422_naming_the_field_never_echoed(monkeypatch, state, row, cell):
    if state == "on":
        monkeypatch.setenv(fba.SWITCH_ENV, "1")
    else:
        monkeypatch.delenv(fba.SWITCH_ENV, raising=False)
    r = http.post(ROUTE, json=payload([row]))
    assert r.status_code == 422
    assert "jane." not in r.text and "example.com" not in r.text
    assert [e["loc"] for e in r.json()["detail"]] == [["body", "rows", 0, cell]]


def test_r2_t7_the_aegis_file_is_refused_on_both_cells(on):
    rows = [refunded("f-1", oid(1), "jane.doe@example.com", 1, "30.00"), other_return(),
            paid("jane.roe@example.com", "X00R2R", 1, 0, "10.00"), worth("v-1", "TST-A", "25.00")]
    r = http.post(ROUTE, json=payload(rows))
    assert r.status_code == 422 and "jane." not in r.text
    assert [e["loc"] for e in r.json()["detail"]] == [["body", "rows", 0, "sku"], ["body", "rows", 2, "record_id"]]


def test_r2_t7_ids_without_at_still_pass(on):
    rows = [refunded("f-1", oid(1), "TST-A.b_c:d/e+f#1", 1, "30.00"), other_return()]
    assert set(figures(post(rows), P2)) == {oid(1)}


# ---- recorded open states (not fixed this round) ------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="Q-P5 open (founder question): P1 $7.00 + P2 $30.00 where the lost unit may "
                                       "be the refunded unit; state recorded in AEGIS round 2, unchanged")
def test_r2_q_p5_state_recorded(on):
    rows = [lost("a-1", "X00R2S", 2), paid("T-1", "X00R2S", 1, 0, "7.00"),
            refunded("f-1", oid(1), "TST-A", 1, "30.00"), other_return()]
    answer = post(rows)
    assert total(answer, P1) + total(answer, P2) <= Decimal("30.00")


# Flipped Dec 11 (red team round on 91bf822, C8): was a strict xfail recording that one loss re-keyed under two record
# ids was counted twice. Loss rows alike in every cell but the record id now count once; the assertion is unchanged.
def test_r2_rekeyed_duplicate_adjustment_state_recorded(on):
    rows = [lost("a-1", "X00R2T", 2), lost("a-1b", "X00R2T", 2), paid("T-1", "X00R2T", 1, 0, "8.00")]
    assert total(post(rows), P1) <= Decimal("8.00")
