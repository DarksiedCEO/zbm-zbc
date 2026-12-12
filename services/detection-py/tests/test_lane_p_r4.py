"""Lane P (fba-reimbursement-v1) review round 4, Dec 11 2026: pins for the round 3 conservative-direction survivors.

Mutation run 48924632582 on eaf85ae left four mutants alive in ``lost_unreimbursed`` (lines 361 and 377 there):
  361 ``len(members) > 1`` -> ``>= 1`` and ``1`` -> ``0``: a loss that is alone in its group also adds its spelling to
      the spellings that must have their own cash amount per unit;
  377 ``... > 0`` -> ``>= 0`` and ``0`` -> ``(-1)``: a spelling whose own units are exactly settled is still "open".
Each can only turn a figure into "no figure" (hide money, never add it), so they were conservative-direction. This
test pins the exact figure so all four now fail: spelling X00RT8 lost 1 unit, settled by an inventory reimbursement
(no cash amount of its own); spelling x00rt8 lost 2, one paid in cash at $8.00. Under the one FNSKU key 1 unit is
left, and only x00rt8 has units left, with its own $8.00 a unit: $8.00. Each mutant also demands a cash amount for
X00RT8 and so drops the figure.

Fake data only: FNSKUs X00RT..., SKUs TST-...
"""

from __future__ import annotations

import pytest

from agents import fba_reimbursement as fba
from test_lane_p_rt_round import P1, ROUTE, figures, http, lost, paid, payload, post


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


def test_a_settled_spelling_never_withholds_the_figure_of_the_spelling_with_units_left(on):
    rows = [lost("a-1", "X00RT8", 1), paid("T-1", "X00RT8", 0, 1, "0.00"),
            lost("a-2", "x00rt8", 2, date="2026-09-03"), paid("T-2", "x00rt8", 1, 0, "8.00")]
    assert figures(post(rows), P1) == {"X00RT8": "8.00"}
    # Row order never matters.
    assert figures(post(rows[::-1]), P1) == {"X00RT8": "8.00"}


def test_a_padded_currency_cell_past_its_limit_is_a_422_never_a_500(on):
    # Review round 4: oracle2 mode A padded a currency cell to "    USD\t\t" (9 characters; the limit of 8 is checked
    # before trimming) in 17 of 20,000 seeds and counted the schema's refusal as a detector crash. At the API it is a
    # 422 naming the cell, never a 500, so the round 4 oracle (oracle2_r4.py) counts it as refused input (C2).
    rows = [paid("T-1", "X00RT1", 1, 0, "8.00", currency="    USD\t\t")]
    r = http.post(ROUTE, json=payload(rows))
    assert r.status_code == 422, r.text[:300]
    assert "currency" in r.text
    ok = http.post(ROUTE, json=payload([paid("T-1", "X00RT1", 1, 0, "8.00", currency="  USD\t")]))
    assert ok.status_code == 200, ok.text[:300]
