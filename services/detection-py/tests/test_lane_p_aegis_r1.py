"""Lane P (fba-reimbursement-v1) AEGIS fix round 1, Dec 9 2026: one test per fix and its boundary.

Findings (AEGIS aegis-data on d471a39): FBA-T1 (refund lines double counted), FBA-T3 + FBA-T4 + NEW-1 (reversal
money netted across currencies / a reversal raising P1's unit amount), NEW-7 + FBA-T6 (SKU text matched differently
between rules), FBA-T2 (another client's clean answer on a report), FBA-T5 (empty returns report shown as "every rule
ran"), FBA-T7 (an e-mail address as an order id). Core rule: no figure ever exceeds money that actually moved.

Fake data only: FNSKUs X00R1..., orders 111-0000000-8NNNNNN, reimbursements T-N, SKUs TST-...; no real ASIN, seller,
order or person; the e-mail address is on example.com. Every case runs through the real route in-process.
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
OTHER_ORDER_RETURN = "111-0000000-8999999"  # a return on another order: the returns report is not empty


def oid(n: int) -> str:
    return f"111-0000000-8{n:06d}"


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
    return returned("r-other", OTHER_ORDER_RETURN, "TST-Z", 1, date="2026-07-02")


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


def cause(answer: dict, method: str, entity: str) -> str:
    return next(f["cause_description"] for f in answer["findings"]
                if f["methodology_id"] == method and f["entity_id"] == entity)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


# ---- FBA-T1: refunded units are never counted twice -------------------------------------------------------------

def test_t1_a_partial_refund_line_adds_no_unit_and_the_figure_uses_the_lowest_line_amount(on):
    # 2 units refunded in full ($20.00 each), then $5.00 more on one of them; 1 returned: 1 unit left, and the money
    # for it is at least $5.00 whichever unit it is (never 50.00 x 1/3 or x 1/2).
    rows = [refunded("f-1", oid(1), "TST-A", 2, "40.00"), refunded("f-2", oid(1), "TST-A", 1, "5.00"),
            returned("r-1", oid(1), "TST-A", 1)]
    answer = post(rows)
    assert figures(answer, P2) == {oid(1): "5.00"}
    text = cause(answer, P2, oid(1))
    assert "1 of 2 units of SKU TST-A" in text and "refunded in 2 lines whose amounts per unit differ" in text


def test_t1_two_unequal_lines_of_one_unit_not_returned_claim_at_most_the_lower_line(on):
    rows = [refunded("f-1", oid(1), "TST-A", 1, "20.00"), refunded("f-2", oid(1), "TST-A", 1, "10.00"), other_return()]
    assert figures(post(rows), P2) == {oid(1): "10.00"}  # 1 unit; never 30.00 x 2/2 counted as two units


def test_t1_equal_lines_are_never_added_up(on):
    # Changed in AEGIS round 2 (DOUBLE_SPEND fba_reimbursement.py:361): this test used to lock in $15.00 on a unit
    # that was refunded in two equal $15.00 parts and RETURNED ($0 owed). Units refunded are now the largest single
    # line's (1), so the returned unit leaves nothing.
    rows = [refunded("f-1", oid(1), "TST-A", 1, "15.00"), refunded("f-2", oid(1), "TST-A", 1, "15.00"),
            returned("r-1", oid(1), "TST-A", 1)]
    assert figures(post(rows), P2) == {}


def test_t1_a_single_line_keeps_its_exact_share(on):
    rows = [refunded("f-1", oid(1), "TST-A", 3, "10.00"), returned("r-1", oid(1), "TST-A", 1)]
    assert figures(post(rows), P2) == {oid(1): "6.66"}  # 10.00 x 2/3 rounded down, as before the fix


def test_t1_seeded_multi_line_refunds_never_claim_more_than_the_lowest_line_rate(on):
    for seed in range(150):
        rng = random.Random(7100 + seed)
        rows = [other_return()]
        lines = []
        for n in range(rng.randint(1, 4)):
            qty = rng.randint(1, 3)
            amount = Decimal(rng.randint(0, 6000)) / 100
            lines.append((qty, amount))
            rows.append(refunded(f"f-{n}", oid(1), "TST-A", qty, f"{amount:.2f}"))
        back = rng.randint(0, 3)
        if back:
            rows.append(returned("r-1", oid(1), "TST-A", back))
        answer = post(rows)
        fig = figures(answer, P2).get(oid(1))
        if fig is None:
            continue
        most_left = max(sum(q for q, _ in lines) - back, 0)  # even if every line were a different unit
        lowest_line_money = min(a * most_left / q for q, a in lines)  # the lowest amount per unit x units
        assert Decimal(fig) <= sum(a for _, a in lines), seed
        assert Decimal(fig) <= lowest_line_money, seed


# ---- FBA-T3 + FBA-T4 + NEW-1: reversal money is never netted across currencies or used to raise a unit amount --

def test_t3_a_reversal_in_another_currency_makes_the_money_unknown_and_says_why(on):
    rows = [paid("T-1", "X00R1A", 2, 0, "18.00"), paid("T-2", "X00R1A", 1, 0, "1000.00", original="T-1",
                                                       currency="JPY"), worth("v-1", "TST-A", "9.00")]
    answer = post(rows)
    assert figures(answer, P3) == {}
    assert answer["coverage"]["reports"]["reimbursements"]["left_out"] == {
        "reversal_currency_differs": 1, "reimbursement_money_unknown": 1}


def test_t3_two_non_usd_currencies_are_never_netted_either(on):
    # CAD original, JPY reversal: both "not USD", still two currencies: counted, never subtracted.
    rows = [paid("T-1", "X00R1A", 2, 0, "18.00", currency="CAD"),
            paid("T-2", "X00R1A", 1, 0, "5.00", original="T-1", currency="JPY")]
    answer = post(rows)
    assert answer["coverage"]["reports"]["reimbursements"]["left_out"]["reversal_currency_differs"] == 1


def test_t3_a_same_currency_reversal_is_still_netted_exactly(on):
    rows = [paid("T-1", "X00R1A", 3, 0, "30.00"), paid("T-2", "X00R1A", 1, 0, "10.00", original="T-1", currency="usd"),
            worth("v-1", "TST-A", "12.34")]
    assert figures(post(rows), P3) == {"T-1": "4.68"}  # 2 x 12.34 - 20.00


def test_new1_a_small_foreign_reversal_never_raises_the_p1_unit_amount(on):
    rows = [lost("a-1", "X00R1B", 3), paid("T-1", "X00R1B", 2, 0, "18.00"),
            paid("T-2", "X00R1B", 1, 0, "1.00", original="T-1", currency="CAD")]
    answer = post(rows)
    assert figures(answer, P1) == {"X00R1B": None}  # was 34.00 (17.00 a unit); money kept is not known
    text = cause(answer, P1, "X00R1B")
    assert "reversed in another currency" in text and "$" not in text


def test_new1_another_known_usd_payment_still_gives_the_unit_amount(on):
    rows = [lost("a-1", "X00R1B", 4), paid("T-1", "X00R1B", 2, 0, "18.00"),
            paid("T-2", "X00R1B", 1, 0, "1.00", original="T-1", currency="CAD"),
            paid("T-3", "X00R1B", 1, 0, "12.00", date="2026-09-06")]
    # 4 lost - 1 (T-1 net) - 1 (T-3) = 2 left. Round 5 (fail closed): was $24.00 from T-3's $12.00. T-1's money is
    # unknown (reversed in CAD) and T-1 may have been the lowest payment, so the lowest amount per unit is unknown:
    # no figure, never T-1's 17.00 either.
    assert figures(post(rows), P1) == {"X00R1B": None}
    assert "is not known" in cause(post(rows), P1, "X00R1B")


@pytest.mark.parametrize(("reversal_cash", "reversal_amount", "unit"), [
    (1, "0.00", "7.50"),   # units-only reversal (T4): 15.00/2 before, 15.00/1 after -> the lower, 7.50
    (1, "7.50", "7.50"),   # proportional reversal: unchanged
    # Round 5 (review R1, fail closed): was "5.00". Taking more money per unit than paid ($10.00 against $7.50) is an
    # inconsistent reversal: units count as if it were absent and the money is unknown, so no figure.
    (1, "10.00", None),
])
def test_t4_p1_unit_amount_is_the_lower_of_before_and_after_reversal(on, reversal_cash, reversal_amount, unit):
    rows = [lost("a-1", "X00R1C", 3), paid("T-1", "X00R1C", 2, 0, "15.00"),
            paid("T-2", "X00R1C", reversal_cash, 0, reversal_amount, original="T-1")]
    left = 3 - (2 - reversal_cash)
    assert figures(post(rows), P1) == {"X00R1C": f"{Decimal(unit) * left:.2f}" if unit else None}


# ---- NEW-7 + FBA-T6: one SKU key in every rule; P2 and P3 never claim one unit ----------------------------------

def test_new7_a_reimbursement_in_another_case_is_subtracted_by_p2_and_claimed_once(on):
    rows = [refunded("f-1", oid(1), "TST-A", 1, "30.00"), other_return(),
            paid("T-1", "X00R1D", 1, 0, "10.00", sku="tst-a", order=oid(1), date="2026-09-20"),
            worth("v-1", "tst-a", "25.00")]
    answer = post(rows)
    assert figures(answer, P2) == {} and figures(answer, P3) == {"T-1": "15.00"}  # was P2 30.00 + P3 15.00


def test_new7_a_recorded_value_spelled_differently_is_never_used_for_a_figure(on):
    rows = [paid("T-1", "X00R1D", 1, 0, "10.00", sku="tst-a"), worth("v-1", "TST-A", "25.00")]
    answer = post(rows)
    assert figures(answer, P3) == {}
    assert answer["coverage"]["reports"]["reimbursements"]["left_out"] == {"recorded_value_sku_spelled_differently": 1}


def test_new7_two_values_for_one_sku_key_make_p3_not_covered(on):
    rows = [paid("T-1", "X00R1D", 1, 0, "10.00"), worth("v-1", "TST-A", "25.00"), worth("v-2", "tst-a", "30.00")]
    answer = post(rows)
    assert answer["coverage"]["checks"][P3]["covered"] is False and figures(answer, P3) == {}


def test_new7_fnsku_case_is_one_key_for_p1_so_p1_and_p3_never_share_a_unit(on):
    rows = [lost("a-1", "X00R1E", 1), paid("T-1", "x00r1e", 1, 0, "10.00"), worth("v-1", "TST-A", "25.00")]
    answer = post(rows)
    assert figures(answer, P1) == {} and figures(answer, P3) == {"T-1": "15.00"}


def test_new7_fnsku_spellings_merge_and_the_finding_names_the_first_spelling(on):
    # Changed in AEGIS round 2 (review fba_reimbursement.py:263): was "8.00". The unit left is x00r1e's (X00R1E's
    # one lost unit is reimbursed); Amazon paid nothing for x00r1e, and X00R1E's $8.00 is never lent to it.
    # Input changed Dec 11 (red team round, C8): a-2 was dated like a-1; two losses alike in every cell but the record
    # id (spelling under sku_key) are now one possible re-keyed loss. A second day keeps this test about spellings.
    # Round 5: a-2 moved from 09-02 to 09-05 (date-only days within two days may be one day in two time zones).
    rows = [lost("a-1", "X00R1E", 1), lost("a-2", "x00r1e", 1, date="2026-09-05"), paid("T-1", "X00R1E", 1, 0, "8.00")]
    answer = post(rows)
    assert figures(answer, P1) == {"X00R1E": None}
    assert "another letter case" in cause(answer, P1, "X00R1E")


def test_t6_full_width_and_case_variants_of_a_sku_are_one_key(on):
    rows = [refunded("f-1", oid(1), "TST-A", 1, "30.00"), returned("r-1", oid(1), "ｔｓｔ－ａ", 1)]  # NFKC + casefold
    assert figures(post(rows), P2) == {}


def test_new7_seeded_case_variants_keep_p2_and_p3_disjoint(on):
    spellings = ["TST-A", "tst-a", "Tst-A", "TST-a", "ＴＳＴ-Ａ"]
    for seed in range(80):
        rng = random.Random(7300 + seed)
        units, reimbursed = rng.randint(1, 3), rng.randint(0, 3)
        rows = [refunded("f-1", oid(1), rng.choice(spellings), units, f"{30 * units}.00"), other_return(),
                worth("v-1", "TST-A", "25.00")]
        if reimbursed:
            rows.append(paid("T-1", "X00R1F", reimbursed, 0, f"{10 * reimbursed}.00", sku=rng.choice(spellings),
                             order=oid(1), date="2026-09-20"))
        answer = post(rows)
        p2_units = max(units - reimbursed, 0)
        assert figures(answer, P2) == ({oid(1): f"{30 * p2_units}.00"} if p2_units else {}), seed
        # Every P2 figure is for units with no reimbursement; P3 only for reimbursed units: never above the refund.
        claimed = sum(Decimal(v) for v in figures(answer, P2).values() if v) + \
            sum(Decimal(v) for v in figures(answer, P3).values() if v)
        assert claimed <= 30 * units, seed


# ---- FBA-T2: the coverage note carries the client; the report refuses another client's answer ------------------

@pytest.fixture
def scan():
    return {"scan_id": "0" * 32, "client_id": "acme", "data_source": "shopify:snap-r1-1", "non_live_data_source": False,
            "ledger_verify": {"valid": True}, "findings": [], "overlapping_claims": {}, "ledger_events_created": 0,
            "store_snapshot_id": "snap-r1-1", "as_of": "2026-11-30T23:59:59+00:00",
            "store_coverage": {"shop": "acme-store", "taken_at": "2026-11-30T23:59:59+00:00", "window": {},
                               "agents": {}}}


def test_t2_the_coverage_note_names_the_client_in_both_switch_states(monkeypatch):
    monkeypatch.delenv(fba.SWITCH_ENV, raising=False)
    assert post([], client="bravo")["coverage"]["client_id"] == "bravo"
    monkeypatch.setenv(fba.SWITCH_ENV, "1")
    assert post([], client="bravo")["coverage"]["client_id"] == "bravo"


def test_t2_a_clean_answer_of_another_client_is_refused(on, scan):
    with pytest.raises(rr_report.ReportInputError, match="another client"):
        rr_report.build_report(scan, fba_reimbursement=post([], client="bravo"))


def test_t2_an_answer_without_a_client_is_refused_and_the_same_client_is_accepted(on, scan):
    answer = post([], client="acme")
    rep = rr_report.build_report(scan, fba_reimbursement=answer)
    assert any(a["agent_id"] == fba.AGENT_ID for a in rep["agents"])
    del answer["coverage"]["client_id"]
    with pytest.raises(rr_report.ReportInputError, match="another client"):
        rr_report.build_report(scan, fba_reimbursement=answer)


# ---- FBA-T5: an empty returns report is disclosed, never "every rule ran" ----------------------------------------

def test_t5_an_empty_returns_report_makes_p2_partly_covered_in_the_note_and_the_report(on, scan):
    answer = post([refunded("f-1", oid(1), "TST-A", 1, "30.00")])
    cov = answer["coverage"]
    assert cov["checks"][P2]["covered"] is True and "PARTLY COVERED" in cov["checks"][P2]["why"]
    assert cov["why"].startswith("partly covered") and "holds no row" in cov["why"]
    row = next(a for a in rr_report.build_report(scan, fba_reimbursement=answer)["agents"]
               if a["agent_id"] == fba.AGENT_ID)
    assert row["partial"] is True


def test_t5_an_empty_returns_report_with_no_refund_judged_is_not_a_caveat(on):
    answer = post([lost("a-1", "X00R1G", 1), paid("T-1", "X00R1G", 1, 0, "5.00")])
    assert answer["coverage"]["why"] == "every rule ran"


def test_t5_one_return_row_of_another_order_is_also_partly_covered(on):
    # Changed in AEGIS round 2 (info fba_reimbursement.py:424, T5 bypass): was "every rule ran". A returns report
    # whose only row is for another order says no more about the judged refund than an empty one: disclosed alike.
    answer = post([refunded("f-1", oid(1), "TST-A", 1, "30.00"), other_return()])
    assert answer["coverage"]["why"].startswith("partly covered") and figures(answer, P2) == {oid(1): "30.00"}
    assert fba.UNMATCHED_RETURNS in answer["coverage"]["checks"][P2]["why"]


# ---- FBA-T7: an e-mail address as an order id is a 422 naming the field, never echoing it -------------------------

@pytest.mark.parametrize("state", ["on", "off"])
@pytest.mark.parametrize("row", [
    refunded("f-1", "jane.doe@example.com", "TST-A", 1, "30.00"),
    returned("r-1", "jane.doe@example.com", "TST-A", 1),
    paid("T-1", "X00R1H", 1, 0, "5.00", order="jane.doe@example.com"),
])
def test_t7_an_email_as_order_id_is_a_422_naming_the_field(monkeypatch, state, row):
    if state == "on":
        monkeypatch.setenv(fba.SWITCH_ENV, "1")
    else:
        monkeypatch.delenv(fba.SWITCH_ENV, raising=False)
    r = http.post(ROUTE, json=payload([row]))
    assert r.status_code == 422
    assert "jane.doe" not in r.text and "example.com" not in r.text
    assert [e["loc"] for e in r.json()["detail"]] == [["body", "rows", 0, "amazon_order_id"]]


def test_t7_a_plain_order_id_and_other_identifier_shapes_still_pass(on):
    for order in (oid(1), "https://evil.example/pay"):  # not an e-mail: the row is read as before
        answer = post([refunded("f-1", order, "TST-A", 1, "30.00"), other_return()])
        assert set(figures(answer, P2)) == {order}
    assert "jane" not in json.dumps(answer)
