"""Lane P (fba-reimbursement-v1) input schema at its exact edges (zbm_schema/fba.py), Dec 11 2026.

eng-mutation-9's first run (GitHub 48297999797 at 3c25f95) found 25 of 40 sampled mutants of zbm_schema/fba.py alive
(0.375): every limit was tested only far from its edge (MUT-P-23..36). Each limit here is tested on both sides of
the edge, every default the spec names is pinned, and every model is shown immutable. A limit decides whether a file
is a 422, a partial report or read: the money rules depend on it (MUT-P-30 let a false P2 through).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

import api
from zbm_schema import fba as schema
from zbm_schema.fba import (
    FbaCheckCoverage,
    FbaCoverage,
    FbaReimbursementRules,
    FbaReport,
    FbaReportCounts,
    FbaReportHeader,
    FbaRow,
    RecordedValueBasis,
)

START, END = "2026-08-01T00:00:00Z", "2026-11-30T23:59:59Z"
ID_CELLS = ("record_id", "fnsku", "sku", "amazon_order_id", "original_reimbursement_id")
NUMBER_CELLS = ("quantity", "quantity_cash", "quantity_inventory", "amount")


def header(**kw) -> FbaReportHeader:
    return FbaReportHeader(**{"report": "refunds", "period_start": START, "period_end": END, "row_count": 0, **kw})


# ---- row and day limits -------------------------------------------------------------------------------------------

def test_the_row_cap_is_the_service_batch_cap():
    # The module says MAX_FBA_ROWS is api.MAX_BATCH_ITEMS (one request's rows, every report together); pinned (C5).
    assert schema.MAX_FBA_ROWS == api.MAX_BATCH_ITEMS == 1000


@pytest.mark.parametrize("count", [0, 1, schema.MAX_DECLARED_ROWS])
def test_a_header_may_declare_zero_up_to_the_cap(count):
    assert header(row_count=count).row_count == count


@pytest.mark.parametrize("count", [-1, schema.MAX_DECLARED_ROWS + 1])
def test_a_header_declaring_below_zero_or_above_the_cap_is_refused(count):
    with pytest.raises(ValidationError, match="row_count"):
        header(row_count=count)


def test_the_declared_row_cap_is_ten_million():
    assert schema.MAX_DECLARED_ROWS == 10_000_000


def test_a_period_must_end_after_it_starts():
    with pytest.raises(ValidationError, match="period_end must be after period_start"):
        header(period_end=START)
    with pytest.raises(ValidationError, match="period_end must be after period_start"):
        header(period_start=END, period_end=START)
    h = header(period_end="2026-08-01T00:00:00.000001Z")
    assert isinstance(h, FbaReportHeader) and h.period_end - h.period_start == timedelta(microseconds=1)
    assert h.report is FbaReport.REFUNDS and h.row_count == 0


# ---- cell limits ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("cells", "limit"), [
    (ID_CELLS, schema.ID_CELL_CHARS), (("date",), schema.DATE_CELL_CHARS), (NUMBER_CELLS, schema.NUMBER_CELL_CHARS),
    (("reason",), schema.REASON_CELL_CHARS), (("currency",), schema.CURRENCY_CELL_CHARS),
])
def test_every_cell_takes_its_limit_and_refuses_one_more(cells, limit):
    for cell in cells:
        assert getattr(FbaRow(report="refunds", **{cell: "A" * limit}), cell) == "A" * limit
        with pytest.raises(ValidationError, match=cell):
            FbaRow(report="refunds", **{cell: "A" * (limit + 1)})


def test_the_cell_limits_are_the_specs():
    assert (schema.ID_CELL_CHARS, schema.DATE_CELL_CHARS, schema.NUMBER_CELL_CHARS, schema.REASON_CELL_CHARS,
            schema.CURRENCY_CELL_CHARS) == (64, 40, 24, 40, 8)


@pytest.mark.parametrize("cell", ID_CELLS)
def test_an_id_cell_with_an_at_sign_is_refused_naming_the_cell_never_the_value(cell):
    with pytest.raises(ValidationError) as err:
        FbaRow(report="refunds", **{cell: "jane.doe@example.com"})
    assert f"{cell} must be an identifier, not an e-mail address" in str(err.value)
    assert "jane.doe" not in str(err.value).split("input_value")[0]


@pytest.mark.parametrize("cell", ID_CELLS)
def test_an_id_cell_without_an_at_sign_is_kept_as_written_and_absent_stays_absent(cell):
    assert getattr(FbaRow(report="refunds", **{cell: "TST-1.a_b"}), cell) == "TST-1.a_b"
    assert getattr(FbaRow(report="refunds"), cell) is None


# ---- rules: defaults and bounds -------------------------------------------------------------------------------------

def test_the_rule_defaults_are_the_specs():
    rules = FbaReimbursementRules()
    assert (rules.lost_wait_days, rules.refund_return_wait_days, rules.return_before_refund_days) == (30, 45, 30)
    assert rules.value_bases == [RecordedValueBasis.MANUFACTURING_COST, RecordedValueBasis.REPLACEMENT_COST]
    assert schema.MAX_RULE_DAYS == 3660


@pytest.mark.parametrize(("field", "lowest"), [
    ("lost_wait_days", 1), ("refund_return_wait_days", 1), ("return_before_refund_days", 0),
])
def test_every_waiting_period_takes_its_bounds_and_refuses_one_beyond(field, lowest):
    assert getattr(FbaReimbursementRules(**{field: lowest}), field) == lowest
    assert getattr(FbaReimbursementRules(**{field: schema.MAX_RULE_DAYS}), field) == schema.MAX_RULE_DAYS
    for bad in (lowest - 1, schema.MAX_RULE_DAYS + 1):
        with pytest.raises(ValidationError, match=field):
            FbaReimbursementRules(**{field: bad})


def test_value_bases_take_one_to_every_basis_and_refuse_none():
    assert FbaReimbursementRules(value_bases=["sale_price"]).value_bases == [RecordedValueBasis.SALE_PRICE]
    every = [b.value for b in RecordedValueBasis]
    assert len(FbaReimbursementRules(value_bases=every).value_bases) == len(every)
    with pytest.raises(ValidationError, match="value_bases"):
        FbaReimbursementRules(value_bases=[])


# ---- every model is immutable (a run can never change its own input or its coverage note) ---------------------------

def _models() -> list[tuple[object, str, object]]:
    check = FbaCheckCoverage(covered=True, why="x")
    counts = FbaReportCounts(declared=0, received=0, read=0, usable=True, why="x", period_start=None,
                             period_end=None, left_out={})
    return [
        (header(), "row_count", 5),
        (FbaRow(report="refunds"), "sku", "TST-B"),
        (FbaReimbursementRules(), "lost_wait_days", 1),
        (check, "covered", False),
        (counts, "read", 9),
        (FbaCoverage(agent_id="a", client_id="acme", covered=True, why="x", checks={"p": check},
                     reports={"r": counts}), "covered", False),
    ]


@pytest.mark.parametrize("index", range(6))
def test_every_lane_p_model_is_frozen(index):
    model, name, value = _models()[index]
    before = getattr(model, name)
    with pytest.raises(ValidationError, match="frozen"):
        setattr(model, name, value)
    assert getattr(model, name) == before
