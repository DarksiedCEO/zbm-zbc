"""Lane P (fba-reimbursement-v1) red-team fix round on 91bf822, Dec 11 2026: rules written before the code change.

Evidence: /home/claude/aegis/rt-2026-12-11/lane-p-91bf822/ (fake data only).
  HIGH C2 (rt-gremlin g_overflow.py, CRASH_ON_INPUT): a header period in year 0001 made P1's
       ``end - timedelta(days=...)`` raise OverflowError, a 500. Header periods are bounded in the schema (422), and no
       date arithmetic in the lane can overflow even when the schema is bypassed.
  C8 (rt-revenant rekeyed_p3.py, REPLAY_ACCEPTED): one reimbursement re-sent under a second record id doubled P3
       ($10.00 -> $20.00); a loss re-keyed the same way doubled P1 (round 3 R2-DUP-REKEYED-ADJ). A row that can only
       ADD to a figure is counted once per identical content (every cell but the record id), the copy left out and
       counted as a possible duplicate; a row that can only SUBTRACT (found, returned, reimbursed units) still counts
       every time. Two payments that differ in any money-relevant cell still count separately.
  Info: a reversal taking back more than its original paid made P3 read "kept $0.00"; that money is now unknown.
  Review M16 / M17 (rt-mutagen): which refusal wins on a row with two bad cells; a 0-unit non-USD refund's count.

Fake data only: FNSKUs X00RT..., orders 111-0000000-6NNNNNN, SKUs TST-...
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import api
from agents import fba_reimbursement as fba
from agents._fba_rows import Refund, ReportRead, canonical_events
from conftest import TEST_SERVICE_TOKEN
from zbm_schema import fba as schema
from zbm_schema.fba import FbaReimbursementRules, FbaReport, FbaReportHeader, FbaRow

ROUTE = "/agents/fba-reimbursement/detect"
http = TestClient(api.app, headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}, raise_server_exceptions=False)
KINDS = tuple(k.value for k in FbaReport)
P1, P2, P3 = fba.METHOD_LOST, fba.METHOD_REFUND, fba.METHOD_BELOW
START, END, RET_START = "2026-08-01T00:00:00Z", "2026-11-30T23:59:59Z", "2026-07-01T00:00:00Z"
UTC = timezone.utc


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


def oid(n: int) -> str:
    return f"111-0000000-6{n:06d}"


def lost(rid: str, fnsku: str, qty: int, date: str = "2026-09-01", reason: str = "lost_warehouse") -> dict:
    return {"report": "inventory_adjustments", "record_id": rid, "date": date, "fnsku": fnsku, "quantity": str(qty),
            "reason": reason}


def paid(rid: str, fnsku: str, cash: int, inv: int, amount: str, *, sku: str | None = "TST-A",
         original: str | None = None, currency: str = "USD", date: str = "2026-09-01", **cells: str) -> dict:
    row = {"report": "reimbursements", "record_id": rid, "date": date, "fnsku": fnsku, "quantity_cash": str(cash),
           "quantity_inventory": str(inv), "amount": amount, "currency": currency, **cells}
    for key, val in (("sku", sku), ("original_reimbursement_id", original)):
        if val is not None:
            row[key] = val
    return row


def worth(rid: str, sku: str, amount: str, basis: str = "replacement_cost") -> dict:
    return {"report": "sku_values", "record_id": rid, "sku": sku, "amount": amount, "currency": "USD",
            "reason": basis}


def payload(rows: list[dict], start: str = START, end: str = END, ret_start: str = RET_START) -> dict:
    return {"client_id": "acme", "rows": rows,
            "reports": [{"report": k, "period_start": ret_start if k == "customer_returns" else start,
                         "period_end": end, "row_count": sum(1 for r in rows if r["report"] == k)} for k in KINDS]}


def post(rows: list[dict]) -> dict:
    r = http.post(ROUTE, json=payload(rows))
    assert r.status_code == 200, r.text[:600]
    return r.json()


def figures(answer: dict, method: str) -> dict[str, str | None]:
    return {f["entity_id"]: (f["recoverable_value"] or {}).get("amount_usd")
            for f in answer["findings"] if f["methodology_id"] == method}


def left_out(answer: dict, report: str = "reimbursements") -> dict[str, int]:
    return answer["coverage"]["reports"][report]["left_out"]


# ---- HIGH C2: header periods are bounded; no date arithmetic overflows into a 500 ------------------------------------

@pytest.mark.parametrize(("start", "end"), [
    ("0001-01-01T00:00:00Z", "0001-01-10T00:00:00Z"),            # rt-gremlin P1-cutoff-underflow
    ("0001-01-01T00:00:00+14:00", "2026-11-30T00:00:00Z"),       # rt-gremlin header-start-offset-edge
    ("1999-12-31T23:59:59.999999Z", END),
])
def test_c2_a_header_period_before_2000_is_a_422_never_a_500(on, start, end):
    rows = [lost("A-1", "X00RT1", 1, date="2026-09-05")]
    r = http.post(ROUTE, json=payload(rows, start, end, start))
    assert r.status_code == 422, (r.status_code, r.text[:300])
    assert "period_start must be on or after 2000-01-01" in r.text


def test_c2_the_schema_bounds_both_ends_of_a_period():
    earliest = schema.EARLIEST_PERIOD.isoformat()
    h = FbaReportHeader(report="refunds", period_start=earliest, period_end=END, row_count=0)
    assert h.period_start == datetime(2000, 1, 1, tzinfo=UTC)
    assert FbaReportHeader(report="refunds", period_start=START, period_end="2099-12-31T23:59:59Z", row_count=0)
    with pytest.raises(ValidationError, match="period_start must be on or after 2000-01-01"):
        FbaReportHeader(report="refunds", period_start="1999-12-31T23:59:59Z", period_end=END, row_count=0)
    with pytest.raises(ValidationError, match="period_end must be before 2100-01-01"):
        FbaReportHeader(report="refunds", period_start=START, period_end="2100-01-01T00:00:00Z", row_count=0)
    assert schema.EARLIEST_PERIOD == datetime(2000, 1, 1, tzinfo=UTC)
    assert schema.LATEST_PERIOD == datetime(2100, 1, 1, tzinfo=UTC)


def _raw_headers(start: datetime, end: datetime, ret_start: datetime | None = None) -> list[FbaReportHeader]:
    # Built WITHOUT validation: the defence behind the schema must hold for any datetime a header can carry.
    return [FbaReportHeader.model_construct(report=k, period_start=ret_start or start if k is FbaReport.CUSTOMER_RETURNS
                                            else start, period_end=end, row_count=0) for k in FbaReport]


@pytest.mark.parametrize(("start", "end", "ret_start", "p1_runs"), [
    (datetime(1, 1, 1, tzinfo=UTC), datetime(1, 1, 10, tzinfo=UTC), None, False),
    (datetime(9999, 12, 1, tzinfo=UTC), datetime(9999, 12, 31, 23, 59, tzinfo=UTC), None, False),
    # Years 1 to 9999 truly cover P1's 3660-day wait; P2's returns start + 3660 days leaves the calendar.
    (datetime(1, 1, 1, tzinfo=UTC), datetime(9999, 12, 31, 23, 59, tzinfo=UTC), datetime(9999, 12, 31, tzinfo=UTC),
     True),
])
def test_c2_date_arithmetic_never_overflows_even_behind_the_schema(start, end, ret_start, p1_runs):
    rules = FbaReimbursementRules(lost_wait_days=3660, refund_return_wait_days=3660, return_before_refund_days=3660)
    findings, coverage = fba.detect([], client_id="acme", headers=_raw_headers(start, end, ret_start), rules=rules)
    assert findings == []
    assert coverage.checks[P1].covered is p1_runs and coverage.checks[P2].covered is False


def test_c2_a_shift_off_the_calendar_is_none_never_an_error():
    low, high = datetime(1, 1, 2, tzinfo=UTC), datetime(9999, 12, 30, tzinfo=UTC)
    assert fba._shift(low, -5) is None and fba._shift(high, 5) is None
    assert fba._shift(low, 0) == low and fba._shift(high, -1) == high - timedelta(days=1)
    assert fba._shift(low, 1) == datetime(1, 1, 3, tzinfo=UTC)


# ---- C8: re-keyed rows never count twice towards a figure ------------------------------------------------------------

def test_c8_a_reimbursement_re_sent_under_another_id_is_one_p3_figure(on):
    # rt-revenant rekeyed_p3.py: was two findings totalling $20.00.
    t1 = paid("T-1", "X00RT1", 2, 0, "18.00")
    answer = post([t1, dict(t1, record_id="T-1B"), worth("v-1", "TST-A", "14.00")])
    assert figures(answer, P3) == {"T-1": "10.00"}
    assert left_out(answer) == {"possible_duplicate_reimbursement": 1}


def test_c8_a_re_keyed_copy_that_was_partly_reversed_gives_the_lower_figure(on):
    t1 = paid("T-1", "X00RT1", 2, 0, "18.00")
    rows = [t1, dict(t1, record_id="T-1B"), paid("T-2", "X00RT1", 1, 0, "9.00", original="T-1B"),
            worth("v-1", "TST-A", "14.00")]
    # One payment: T-2 reverses it (every copy): 1 x 14 - 9 = 5.00. Round 5: under the payment's lowest record id
    # (was under T-1B, the copy T-2 names).
    assert figures(post(rows), P3) == {"T-1": "5.00"}


# Round 5: the other date moved from 09-02 to 09-04 (date-only days within two days may be one day in two zones).
@pytest.mark.parametrize("change", [{"date": "2026-09-04"}, {"amount": "17.00"}, {"quantity_cash": "3"},
                                    {"sku": "TST-B"}], ids=["date", "amount", "cash", "sku"])
def test_c8_two_payments_that_differ_in_a_money_cell_both_count(on, change):
    # P3's figure reads the date (which payment), amount, cash units and SKU (whose recorded value): a difference in
    # any of them is a different payment, so both count. Review round 4 (coordinator decision Dec 11): the former
    # cases [change4] (amazon_order_id added) and [fnsku] (FNSKU re-spelled) moved to
    # test_c8_copies_that_differ_only_in_order_id_or_fnsku_are_one_p3_figure: P3's money never reads either cell, and
    # oracle2 mode B showed such re-keyed copies gave a second figure for one payment (1480 P3 over-claims).
    t1 = paid("T-1", "X00RT1", 2, 0, "18.00")
    answer = post([t1, dict(t1, record_id="T-1B", **change), worth("v-1", "TST-A", "14.00"),
                   worth("v-2", "TST-B", "14.00")])
    assert set(figures(answer, P3)) == {"T-1", "T-1B"} and figures(answer, P3)["T-1"] == "10.00"
    assert "possible_duplicate_reimbursement" not in left_out(answer)


@pytest.mark.parametrize("change", [{"amazon_order_id": oid(1)}, {"fnsku": "X00RT2"},
                                    {"fnsku": "X00RT2", "amazon_order_id": oid(2)}],
                         ids=["change4", "fnsku", "fnsku_and_order"])
def test_c8_copies_that_differ_only_in_order_id_or_fnsku_are_one_p3_figure(on, change):
    # Review round 4 (coordinator decision Dec 11, oracle2 mode B P3 1480): P3's money never reads the order id or the
    # FNSKU (the figure is value of the SKU x cash units kept - amount kept). A re-keyed copy that adds or changes
    # either cell (an export that fills the order in, a converter that re-spells the FNSKU) is the same money, so it
    # must not give a second figure. Was: two figures, $20.00 for one $10.00 shortfall (C8 over-claim). The price is
    # a disclosed under-claim: two genuinely separate payments alike in every cell P3 reads merge into one.
    t1 = paid("T-1", "X00RT1", 2, 0, "18.00")
    answer = post([t1, dict(t1, record_id="T-1B", **change), worth("v-1", "TST-A", "14.00")])
    assert figures(answer, P3) == {"T-1": "10.00"}
    assert left_out(answer) == {"possible_duplicate_reimbursement": 1}
    (f,) = [f for f in answer["findings"] if f["methodology_id"] == P3]
    # Round 5: the text names the span rule (was "on the same date ... and reversal").
    assert ("1 other reimbursement row(s) alike in SKU, units, amount and currency, dated on what may be the same "
            "day (record id, FNSKU, order id, reason and time of day not compared), are counted once, as possible "
            "duplicates.") in f["cause_description"]


def test_c8_two_real_payments_alike_in_every_money_cell_merge_disclosed_under_claim(on):
    # The accepted under-claim, pinned so the docs line stays true (C5): two separate orders, two FNSKUs, one SKU,
    # one day, one amount: one $10.00 figure, never $20.00; the second is counted as a possible duplicate.
    rows = [paid("T-1", "X00RT1", 2, 0, "18.00", amazon_order_id=oid(3)),
            paid("T-2", "X00RT9", 2, 0, "18.00", amazon_order_id=oid(4)), worth("v-1", "TST-A", "14.00")]
    answer = post(rows)
    assert figures(answer, P3) == {"T-1": "10.00"}
    assert left_out(answer) == {"possible_duplicate_reimbursement": 1}


def test_c8_merged_copies_with_different_fnsku_give_the_lowest_figure_whatever_the_row_order(on):
    # The copy whose reversal leaves the lower shortfall wins, under its own id, in any row order.
    t1 = paid("T-1", "X00RT1", 2, 0, "18.00")
    rows = [t1, dict(t1, record_id="T-1B", fnsku="x00rt1-b", amazon_order_id=oid(5)),
            paid("T-2", "X00RT1", 1, 0, "9.00", original="T-1B"), worth("v-1", "TST-A", "14.00")]
    # Round 5: T-2 reverses the one payment; the figure is under its lowest record id (was T-1B).
    assert figures(post(rows), P3) == {"T-1": "5.00"}
    assert figures(post(rows[::-1]), P3) == {"T-1": "5.00"}


def test_c8_a_loss_re_keyed_under_another_id_is_counted_once(on):
    answer = post([lost("a-1", "X00RT3", 2), lost("a-1b", "X00RT3", 2), paid("T-1", "X00RT3", 1, 0, "8.00")])
    assert figures(answer, P1) == {"X00RT3": "8.00"}                     # 2 lost - 1 reimbursed, never 3 x $8.00
    assert left_out(answer, "inventory_adjustments") == {"possible_duplicate_loss": 1}


def test_c8_two_losses_on_different_days_both_count(on):
    # Round 5: a-2 moved from 09-02 to 09-04 (date-only days within two days may be one day in two time zones).
    answer = post([lost("a-1", "X00RT3", 2), lost("a-2", "X00RT3", 2, date="2026-09-04"),
                   paid("T-1", "X00RT3", 1, 0, "8.00")])
    assert figures(answer, P1) == {"X00RT3": "24.00"}
    assert left_out(answer, "inventory_adjustments") == {}


def test_c8_rows_that_only_subtract_still_count_every_copy(on):
    # A re-keyed found record or reimbursement can only hide units: counting it twice can never raise a figure.
    found = [lost("a-1", "X00RT4", 4), lost("a-2", "X00RT4", 1, reason="found"),
             lost("a-2b", "X00RT4", 1, reason="found"), paid("T-1", "X00RT4", 1, 0, "5.00")]
    assert figures(post(found), P1) == {"X00RT4": "5.00"}       # 4 - 2 found - 1 reimbursed = 1 x $5.00
    t1 = paid("T-1", "X00RT5", 1, 0, "5.00")
    rows = [lost("a-1", "X00RT5", 3), t1, dict(t1, record_id="T-1B")]
    assert figures(post(rows), P1) == {"X00RT5": "5.00"}                # 3 - 2 reimbursed (both copies) = 1


# ---- Info: a reversal taking back more than its original makes the money unknown -------------------------------------

def test_a_reversal_larger_than_its_original_makes_the_money_unknown(on):
    rows = [lost("a-1", "X00RT6", 3), paid("T-1", "X00RT6", 2, 0, "10.00"),
            paid("T-2", "X00RT6", 1, 0, "15.00", original="T-1"), worth("v-1", "TST-A", "14.00")]
    answer = post(rows)
    assert figures(answer, P3) == {}                 # was $14.00: "kept $0.00 paid for 1 unit"
    assert left_out(answer) == {"reversal_exceeds_original": 1, "reimbursement_money_unknown": 1}
    (f,) = [f for f in answer["findings"] if f["methodology_id"] == P1]
    assert f["recoverable_value"] is None and "took back more than it paid" in f["cause_description"]
    assert "kept $0.00" not in json_text(answer)


def test_a_reversal_of_more_units_than_paid_also_makes_the_money_unknown(on):
    rows = [lost("a-1", "X00RT7", 3), paid("T-1", "X00RT7", 1, 1, "10.00"),
            paid("T-2", "X00RT7", 0, 2, "0.00", original="T-1"), worth("v-1", "TST-A", "14.00")]
    answer = post(rows)
    assert figures(answer, P3) == {} and figures(answer, P1) == {"X00RT7": None}
    assert left_out(answer)["reversal_exceeds_original"] == 1


def json_text(answer: dict) -> str:
    return " ".join(f["cause_description"] for f in answer["findings"])


# ---- Review M16 / M17 ------------------------------------------------------------------------------------------------

def test_m16_a_value_row_with_a_bad_basis_and_a_bad_amount_names_the_basis(on):
    answer = post([paid("T-1", "X00RT1", 1, 0, "5.00"), worth("v-1", "TST-A", "bad", basis="market_value")])
    assert answer["coverage"]["reports"]["sku_values"]["why"] == (
        "1 of 1 sku values rows could not be read (row 1: reason is not a recorded-value basis)")


def test_m17_a_zero_unit_refund_in_another_currency_is_counted_as_having_no_unit():
    header = FbaReportHeader(report="refunds", period_start=START, period_end=END, row_count=1)
    reads = {k: ReportRead(report=k, header=FbaReportHeader(report=k, period_start=RET_START if
                                                            k is FbaReport.CUSTOMER_RETURNS else START,
                                                            period_end=END, row_count=0)) for k in FbaReport}
    refund = Refund(record_id="f-1", at=datetime(2026, 9, 1, tzinfo=UTC), order_id=oid(1), sku="TST-A", quantity=0,
                    amount=Decimal("5.00"), usd=False, date_only=False)
    reads[FbaReport.REFUNDS] = ReportRead(report=FbaReport.REFUNDS, header=header, received=1, records=[refund])
    fba.refund_not_returned(reads, canonical_events(reads), "acme", FbaReimbursementRules())
    assert reads[FbaReport.REFUNDS].left_out == Counter({"refund_without_units": 1})


def test_a_row_reader_check_is_independent_of_cell_order():
    # The basis is read before the amount (M16): pinned at the reader too.
    from agents import _fba_rows
    with pytest.raises(_fba_rows.RowError, match="^reason is not a recorded-value basis$"):
        _fba_rows._sku_value(FbaRow(**worth("v-1", "TST-A", "bad", basis="market_value")))
