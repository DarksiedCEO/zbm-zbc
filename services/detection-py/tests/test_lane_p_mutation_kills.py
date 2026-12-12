"""Lane P (fba-reimbursement-v1) behaviour kills for mutants the Lane P tests let live, Dec 11 2026.

Each test names the survivor it kills (eng-mutation-9's MUT-P-nn ids from GitHub run 48297999797 at 3c25f95, or the
line of the seed-1 sample on this branch) and pins the behaviour, not the wording for its own sake: a boundary that
decides whether a rule runs, a count a client report shows, a reason that tells a merchant which row to fix, a loop
that must judge every entity. Fake data only (FNSKUs X00MK..., orders 111-0000000-7NNNNNN, SKUs TST-...).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api
from agents import fba_reimbursement as fba
from conftest import TEST_SERVICE_TOKEN

ROUTE = "/agents/fba-reimbursement/detect"
http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
KINDS = ("inventory_adjustments", "reimbursements", "customer_returns", "refunds", "sku_values")
P1, P2, P3 = fba.METHOD_LOST, fba.METHOD_REFUND, fba.METHOD_BELOW
START, END, RET_START = "2026-08-01T00:00:00Z", "2026-11-30T23:59:59Z", "2026-07-01T00:00:00Z"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


def oid(n: int) -> str:
    return f"111-0000000-7{n:06d}"


def lost(rid: str, fnsku: str, qty: int, date: str = "2026-09-01") -> dict:
    return {"report": "inventory_adjustments", "record_id": rid, "date": date, "fnsku": fnsku, "quantity": str(qty),
            "reason": "lost_warehouse"}


def paid(rid: str, fnsku: str, cash: int, inv: int, amount: str, *, sku: str | None = "TST-A",
         original: str | None = None, currency: str = "USD", date: str = "2026-09-05") -> dict:
    row = {"report": "reimbursements", "record_id": rid, "date": date, "fnsku": fnsku, "quantity_cash": str(cash),
           "quantity_inventory": str(inv), "amount": amount, "currency": currency}
    for key, val in (("sku", sku), ("original_reimbursement_id", original)):
        if val is not None:
            row[key] = val
    return row


def refunded(rid: str, order: str, sku: str, qty: int, amount: str, date: str = "2026-09-01") -> dict:
    return {"report": "refunds", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty), "amount": amount, "currency": "USD"}


def returned(rid: str, order: str, sku: str, date: str = "2026-09-10", **cells: str) -> dict:
    return {"report": "customer_returns", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": "1", **cells}


def worth(rid: str, sku: str, amount: str, currency: str = "USD") -> dict:
    return {"report": "sku_values", "record_id": rid, "sku": sku, "amount": amount, "currency": currency,
            "reason": "replacement_cost"}


def post(rows: list[dict], periods: dict | None = None, counts: dict | None = None) -> dict:
    reports = []
    for k in KINDS:
        start, end = (periods or {}).get(k, (RET_START if k == "customer_returns" else START, END))
        n = (counts or {}).get(k, sum(1 for r in rows if r["report"] == k))
        reports.append({"report": k, "period_start": start, "period_end": end, "row_count": n})
    r = http.post(ROUTE, json={"client_id": "acme", "rows": rows, "reports": reports})
    assert r.status_code == 200, r.text[:600]
    return r.json()


def figures(answer: dict, method: str) -> dict[str, str | None]:
    return {f["entity_id"]: (f["recoverable_value"] or {}).get("amount_usd")
            for f in answer["findings"] if f["methodology_id"] == method}


def finding(answer: dict, method: str) -> dict:
    (f,) = [f for f in answer["findings"] if f["methodology_id"] == method]
    return f


# ---- report reading: reasons and counts a merchant acts on -------------------------------------------------------

def test_refusal_reasons_show_the_first_three_rows_and_count_the_rest(on):
    # _fba_rows MAX_REASONS_SHOWN 3 (MUT-P-20/-21).
    rows = [refunded(f"f-{i}", oid(i), "TST-A", 1, "bad") for i in range(5)]
    why = post(rows)["coverage"]["reports"]["refunds"]["why"]
    reason = "amount is not an amount with at most two decimals"
    assert why == (f"5 of 5 refunds rows could not be read (row 0: {reason}; row 1: {reason}; row 2: {reason}; "
                   f"and 2 more)")


def test_exactly_three_refusals_are_all_shown_with_no_more_note(on):
    rows = [refunded(f"f-{i}", oid(i), "TST-A", 1, "bad") for i in range(3)]
    why = post(rows)["coverage"]["reports"]["refunds"]["why"]
    assert why.count("row ") == 3 and "more" not in why


def test_a_usable_report_says_every_row_was_read_and_a_short_one_says_how_short(on):
    # _fba_rows ReportRead.why (MUT-P-22 and the received != declared branch).
    answer = post([refunded("f-1", oid(1), "TST-A", 1, "30.00")], counts={"refunds": 3})
    reports = answer["coverage"]["reports"]
    assert reports["refunds"]["why"] == "1 refunds rows received of the 3 the export declared"
    assert reports["refunds"]["usable"] is False
    assert reports["customer_returns"]["why"] == "customer returns: all 0 rows read"


@pytest.mark.parametrize(("cells", "reason"), [
    ({"quantity": "0"}, "quantity must be at least 1"),                              # MUT-P-15
    ({"quantity": "1", "fnsku": "X00 bad"}, "fnsku is not an identifier"),           # MUT-P-16
])
def test_a_return_row_with_no_unit_or_a_bad_fnsku_is_refused(on, cells, reason):
    answer = post([refunded("f-1", oid(1), "TST-A", 1, "30.00"), returned("r-1", oid(1), "TST-A", **cells)])
    assert answer["coverage"]["reports"]["customer_returns"]["why"] == (
        f"1 of 1 customer returns rows could not be read (row 1: {reason})")
    assert answer["coverage"]["checks"][P2]["covered"] is False and answer["findings"] == []


@pytest.mark.parametrize(("cash", "inv", "read"), [(0, 0, False), (0, 1, True), (1, 0, True)])
def test_a_reimbursement_must_reimburse_at_least_one_unit(on, cash, inv, read):
    # MUT-P-13 / MUT-P-14 (_fba_rows cash + inventory < 1, and its raise): a 0/0 row says nothing was reimbursed.
    answer = post([lost("a-1", "X00MK1", 1), paid("T-1", "X00MK1", cash, inv, "0.00")])
    reimb = answer["coverage"]["reports"]["reimbursements"]
    assert reimb["usable"] is read
    if not read:
        assert reimb["why"] == "1 of 1 reimbursements rows could not be read (row 1: no unit reimbursed)"
        assert answer["coverage"]["checks"][P1]["covered"] is False and answer["findings"] == []


@pytest.mark.parametrize(("value", "read"), [("0.00", False), ("0.01", True), ("1.00", True)])
def test_a_recorded_value_must_be_above_zero(on, value, read):
    # MUT-P-19 (value <= 0 -> < 0) and the 0 -> 1 constant: a cent is a recorded value, $0.00 is not.
    answer = post([paid("T-1", "X00MK1", 1, 0, "0.00"), worth("v-1", "TST-A", value)])
    values = answer["coverage"]["reports"]["sku_values"]
    assert values["usable"] is read
    if not read:
        assert values["why"] == "1 of 1 sku values rows could not be read (row 1: recorded value must be above zero)"
    else:
        assert figures(answer, P3) == ({"T-1": "1.00"} if value == "1.00" else {})


@pytest.mark.parametrize(("date", "reason"), [
    ("2026-02-30", "date is not a calendar date"),
    ("2026-09-01T10:00:00", "date has no UTC offset"),
    ("2026-07-15", "date is outside the report's period"),
])
def test_a_bad_date_is_refused_naming_why(on, date, reason):
    answer = post([lost("a-1", "X00MK1", 1, date=date)])
    assert answer["coverage"]["reports"]["inventory_adjustments"]["why"] == (
        f"1 of 1 inventory adjustments rows could not be read (row 0: {reason})")


def test_two_different_values_for_one_sku_make_the_value_report_unusable(on):
    answer = post([paid("T-1", "X00MK1", 1, 0, "5.00"), worth("v-1", "TST-A", "9.00"), worth("v-2", "tst-a", "8.00")])
    values = answer["coverage"]["reports"]["sku_values"]
    assert values["usable"] is False and values["why"] == "1 sku values record ids are used by two different rows"
    assert answer["coverage"]["checks"][P3]["covered"] is False


def test_a_repeated_reimbursement_row_is_counted_once_and_named(on):
    rows = [lost("a-1", "X00MK1", 3), paid("T-1", "X00MK1", 1, 0, "7.00")]
    answer = post(rows + [rows[1]])
    assert answer["coverage"]["reports"]["reimbursements"]["left_out"] == {"duplicate_row": 1, "no_recorded_value": 1}
    assert figures(answer, P1) == {"X00MK1": "14.00"}                  # 2 left x $7.00


# ---- P1 ------------------------------------------------------------------------------------------------------------

def test_p1_one_cash_unit_kept_gives_its_amount(on):
    # cash_unit_amount bounds (157: cash < 1, quantity_cash < 1).
    answer = post([lost("a-1", "X00MK1", 2), paid("T-1", "X00MK1", 1, 0, "7.00")])
    assert figures(answer, P1) == {"X00MK1": "7.00"}


def test_p1_a_reimbursement_whose_cash_units_were_all_taken_back_lends_no_unit_amount(on):
    # cash_unit_amount 157 (self.cash < 1 -> < 0): Amazon kept $15.00 but no cash unit, so no amount per unit is
    # documented; never $10.00 a unit from the original, never a division by zero.
    rows = [lost("a-1", "X00MK1", 2), paid("T-1", "X00MK1", 2, 0, "20.00"),
            paid("T-2", "X00MK1", 2, 0, "5.00", original="T-1")]
    f = finding(post(rows), P1)
    assert f["recoverable_value"] is None and f["entity_id"] == "X00MK1"
    assert "2 lost or damaged, 0 found again, 0 reimbursed" in f["cause_description"]


def test_p1_judges_every_fnsku_after_one_with_nothing_left(on):
    # The P1 loop's "nothing left" continue (-> break dropped every later FNSKU).
    rows = [lost("a-1", "X00MK1", 1), paid("T-1", "X00MK1", 1, 0, "5.00"),
            lost("a-2", "X00MK2", 2), paid("T-2", "X00MK2", 1, 0, "6.00", sku="TST-B")]
    assert figures(post(rows), P1) == {"X00MK2": "6.00"}


def test_p1_a_zero_dollar_cash_payment_says_no_cash_was_paid(on):
    # MUT-P-03: _exact_unit's flag is False when every spelling has its own amount; the text must not blame a spelling.
    f = finding(post([lost("a-1", "X00MK1", 2), paid("T-1", "X00MK1", 1, 0, "0.00")]), P1)
    assert f["recoverable_value"] is None
    assert f["cause_description"].endswith("No dollar figure: Amazon paid no cash for this FNSKU in the file.")


def test_p1_money_unknown_after_a_foreign_reversal_says_so(on):
    rows = [lost("a-1", "X00MK1", 3), paid("T-1", "X00MK1", 2, 0, "18.00"),
            paid("T-2", "X00MK1", 1, 0, "1000.00", original="T-1", currency="JPY")]
    f = finding(post(rows), P1)
    assert f["recoverable_value"] is None and "reversed in another currency" in f["cause_description"]


def test_p1_files_covering_exactly_the_waiting_period_are_judged(on):
    # MUT-P-04 (cutoff < start -> <=): 30 days of files and a 30-day wait leave one judged instant.
    periods = {"inventory_adjustments": (START, "2026-08-31T00:00:00Z"),
               "reimbursements": (START, "2026-08-31T00:00:00Z")}
    answer = post([lost("a-1", "X00MK1", 1, date=START), paid("T-1", "X00MK1", 1, 0, "4.00", date="2026-08-02")],
                  periods)
    p1 = answer["coverage"]["checks"][P1]
    assert p1["covered"] is True and p1["why"].startswith("judged units lost or damaged from 2026-08-01 to 2026-08-01")


def test_reversal_counts_are_named_once_each(on):
    # 232 / 237: reversal_without_original and reversal_of_reversal are counted one per row.
    rows = [lost("a-1", "X00MK1", 1), paid("T-1", "X00MK1", 2, 0, "10.00"),
            paid("T-2", "X00MK1", 1, 0, "5.00", original="T-1"), paid("T-3", "X00MK1", 1, 0, "5.00", original="T-2"),
            paid("T-4", "X00MK1", 1, 0, "5.00", original="T-404")]
    left_out = post(rows)["coverage"]["reports"]["reimbursements"]["left_out"]
    assert left_out["reversal_of_reversal"] == 1 and left_out["reversal_without_original"] == 1


# ---- P2 ------------------------------------------------------------------------------------------------------------

def test_p2_files_covering_exactly_both_windows_are_judged(on):
    # MUT-P-05: returns start 30 days before refunds start; files end 45 days after: one judged instant.
    end = "2026-09-15T00:00:00Z"
    periods = {k: (START, end) for k in KINDS}
    periods["customer_returns"] = ("2026-07-02T00:00:00Z", end)
    answer = post([refunded("f-1", oid(1), "TST-A", 1, "30.00", date=START)], periods)
    assert answer["coverage"]["checks"][P2]["covered"] is True
    assert figures(answer, P2) == {oid(1): "30.00"}


def test_p2_lists_three_skus_and_counts_the_rest(on):
    rows = [refunded(f"f-{i}", oid(1), f"TST-{c}", 1, "10.00") for i, c in enumerate("ABCDE")]
    f = finding(post(rows), P2)
    assert f["cause_description"].count("of SKU TST-") == 3 and "; and 2 more SKUs." in f["cause_description"]
    assert f["recoverable_value"]["amount_usd"] == "50.00"


def test_p2_a_zero_dollar_sku_beside_a_paid_one_shows_no_money_for_it(on):
    f = finding(post([refunded("f-1", oid(1), "TST-A", 1, "15.00"), refunded("f-2", oid(1), "TST-B", 1, "0.00")]), P2)
    assert "of SKU TST-A (0 returned, 0 reimbursed; $15.00 of $15.00 refunded)" in f["cause_description"]
    assert "of SKU TST-B (0 returned, 0 reimbursed)" in f["cause_description"]


def test_p2_one_refund_line_is_not_described_as_several(on):
    f = finding(post([refunded("f-1", oid(1), "TST-A", 2, "30.00")]), P2)
    assert "refunded in" not in f["cause_description"]
    # Round 5: f-2 dated 09-05 (equal lines within two date-only days are one line).
    f2 = finding(post([refunded("f-1", oid(1), "TST-A", 1, "15.00"),
                       refunded("f-2", oid(1), "TST-A", 1, "15.00", date="2026-09-05")]), P2)
    assert ", refunded in 2 lines, counted as the largest single line" in f2["cause_description"]


# ---- P3 ------------------------------------------------------------------------------------------------------------

def test_p3_one_reimbursement_beyond_the_money_range_does_not_stop_the_rest(on):
    # MUT-P-10 (continue -> break): the beyond-range one is counted; every later one is still judged.
    rows = [paid("T-1", "X00MK1", 2, 0, "1.00"), worth("v-1", "TST-A", "999999999999999.99"),
            paid("T-2", "X00MK2", 1, 0, "3.00", sku="TST-B"), worth("v-2", "TST-B", "10.00")]
    answer = post(rows)
    assert figures(answer, P3) == {"T-2": "7.00"}
    assert answer["coverage"]["reports"]["reimbursements"]["left_out"] == {"beyond_money_range": 1}


def test_p3_a_recorded_value_in_another_currency_is_counted_as_such(on):
    answer = post([paid("T-1", "X00MK1", 1, 0, "3.00"), worth("v-1", "TST-A", "10.00", currency="EUR")])
    assert figures(answer, P3) == {}
    assert answer["coverage"]["reports"]["reimbursements"]["left_out"] == {"recorded_value_not_usd": 1}


def test_p2_money_at_exactly_the_ceiling_still_names_the_principal_refunded(on):
    # MUT-P-06 (p.money <= MAX_MONEY -> <): a refund of exactly the money ceiling is still in range.
    f = finding(post([refunded("f-1", oid(1), "TST-A", 2, "999999999999999.99")]), P2)
    assert f["recoverable_value"]["amount_usd"] == "999999999999999.99"
    assert "; $999999999999999.99 of $999999999999999.99 refunded)" in f["cause_description"]


def test_p2_a_zero_dollar_refund_says_no_principal_was_refunded(on):
    # MUT-P-07 (total <= 0 -> <= -1): a $0.00 refund is "no principal", never "beyond the money range".
    f = finding(post([refunded("f-1", oid(1), "TST-A", 1, "0.00")]), P2)
    assert f["recoverable_value"] is None
    assert f["cause_description"].endswith("No dollar figure: no principal refunded for these units is in the file.")
