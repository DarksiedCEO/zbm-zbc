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
from test_lane_p_rt_round import P1, P3, ROUTE, figures, http, left_out, lost, paid, payload, post, worth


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


# ---- below_recorded_value pins (remote mutation run 48937704081 on a533deb, lines 610/616/677/681) ------------------
# These pin disclosure counts and text (C5), never a figure: each mutant left the money unchanged.

@pytest.mark.parametrize(("cells", "reason"), [({"currency": "CAD"}, "reimbursement_not_usd"),
                                               ({"sku": None}, "reimbursement_without_sku")])
def test_a_lone_reimbursement_left_out_of_p3_is_counted_once_under_its_reason(on, cells, reason):
    # Mutants 610 (count only the second copy's reason), 677 and 681 (an empty or no reason) lost or renamed the count.
    answer = post([paid("T-1", "X00RT1", 2, 0, "18.00", **cells), worth("v-1", "TST-A", "14.00")])
    assert figures(answer, P3) == {}
    assert left_out(answer) == {reason: 1}


def test_a_lone_p3_finding_never_says_it_merged_possible_duplicates(on):
    # Mutant 616 (``len(members) >= 1``) told a lone payment's finding that "0 other ... rows" were merged.
    answer = post([paid("T-1", "X00RT1", 2, 0, "18.00"), worth("v-1", "TST-A", "14.00")])
    assert figures(answer, P3) == {"T-1": "10.00"}
    (f,) = [f for f in answer["findings"] if f["methodology_id"] == P3]
    assert "possible duplicates" not in f["cause_description"]
    assert left_out(answer) == {}


def test_merged_copies_keep_the_lowest_shortfall_not_the_lowest_amount_owed(on):
    # Mutant 610 (``om[0][0]`` -> ``om[0][1]``: pick the copy owed least) raised the figure: copy T-1B had 1 cash unit
    # and $16.00 taken back, so it is owed less ($14.00) but short more ($12.00) than T-1 ($28.00 owed, $10.00 short).
    # The rule is the lowest figure any copy supports (C8): $10.00 under T-1, in any row order.
    # Round 5 (canonical events + review R1): was {"T-1": "10.00"}. T-2 reverses the one payment (every copy), taking
    # $16.00 for 1 unit of a payment of $9.00 a unit: an inconsistent reversal, so the money is unknown and P3 gives
    # no figure, in any row order.
    t1 = paid("T-1", "X00RT1", 2, 0, "18.00")
    rows = [t1, dict(t1, record_id="T-1B"), paid("T-2", "X00RT1", 1, 0, "16.00", original="T-1B"),
            worth("v-1", "TST-A", "14.00")]
    assert figures(post(rows), P3) == {}
    assert figures(post(rows[::-1]), P3) == {}
    # Round 6: the reversal meets a merged payment, so it is ambiguous before it is judged inconsistent.
    assert left_out(post(rows))["reversal_merge_ambiguous"] == 1
