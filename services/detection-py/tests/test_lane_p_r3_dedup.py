"""Lane P (fba-reimbursement-v1) review round 3 on e20166e, Dec 11 2026: rules written with the fix.

  P1 order (fba_reimbursement.py:347, 354-355): two same-day loss rows X00ORD / x00ord gave $8.00 in one row order and
     no figure in the other (82 of 3000 shuffles). The copy kept is chosen by a total order of its cells and record id,
     and every spelling in a duplicate group must have its own cash amount, so row order never changes the answer.
  C8 over-claims: P1 grouped on the optional SKU (adding it to one copy gave $24.00 for $8.00); P1 and P3 compared the
     exact instant although the doc says "same date". Both now compare the UTC calendar date; P1 no longer compares SKU.
  Mutants D07 / G12 (raw SKU / FNSKU in a key), key-cell mutants, O01, W04, H03.

Fake data only: FNSKUs X00R3..., orders 111-0000000-6NNNNNN, SKUs TST-...
"""

from __future__ import annotations

import random

import pytest

from agents import fba_reimbursement as fba
from test_lane_p_rt_round import P1, P2, P3, figures, http, left_out, lost, oid, paid, payload, post, worth

ROUTE = "/agents/fba-reimbursement/detect"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


def adj(rid: str, fnsku: str, qty: int, date: str = "2026-09-01", **cells: str) -> dict:
    return dict(lost(rid, fnsku, qty, date=date), **cells)


def stable(answer: dict) -> list[tuple]:
    """Everything a row order could change: per finding its method, entity, figure and text; and the coverage."""
    found = sorted((f["methodology_id"], f["entity_id"], (f["recoverable_value"] or {}).get("amount_usd"),
                    f["cause_description"]) for f in answer["findings"])
    return [tuple(found), repr(answer["coverage"])]


# ---- P1 order: the answer never depends on row order -----------------------------------------------------------------

ORD_ROWS = [adj("a-1", "X00ORD", 2), adj("a-2", "x00ord", 2), paid("T-1", "X00ORD", 1, 0, "8.00")]


def test_p1_same_day_mixed_spelling_losses_count_once(on):
    answer = post(ORD_ROWS)
    assert left_out(answer, "inventory_adjustments") == {"possible_duplicate_loss": 1}
    # x00ord (in the duplicate group) has no own cash amount: no figure is lent from X00ORD. Never $8.00 x 3.
    assert figures(answer, P1) == {"X00ORD": None}


def test_p1_shuffled_input_gives_the_identical_answer(on):
    rng = random.Random(20261211)
    rows = ORD_ROWS + [adj("a-3", "X00R3B", 1), adj("a-4", "x00r3b", 1, date="2026-09-01T18:00:00Z"),
                       paid("T-2", "X00R3B", 1, 0, "4.00"), paid("T-3", "x00r3b", 1, 0, "6.00"),
                       adj("a-5", "X00R3B", 2)]
    want = stable(post(rows))
    for _ in range(40):
        rows = rows[:]
        rng.shuffle(rows)
        assert stable(post(rows)) == want


def test_p1_both_spellings_with_their_own_cash_give_the_lowest_figure_either_order(on):
    rows = [adj("a-1", "X00R3C", 3), adj("a-2", "x00r3c", 3), paid("T-1", "X00R3C", 1, 0, "8.00"),
            paid("T-2", "x00r3c", 1, 0, "5.00")]
    for order in (rows, rows[::-1]):
        assert figures(post(order), P1) == {"X00R3C": "5.00"}        # 3 lost once - 2 reimbursed = 1 x $5.00


# ---- C8: optional cells and time of day never split a duplicate group ------------------------------------------------

@pytest.mark.parametrize("second", [
    {"sku": "TST-A"},                                   # optional SKU added on one copy only (was $24.00)
    {"sku": "tst-b"},                                   # D07: a different SKU is never compared by P1
    {"date": "2026-09-01T17:30:00Z"},                   # same date, another time of day (was $24.00)
    {"date": "2026-09-01T23:59:59Z", "sku": "TST-Z"},
])
def test_c8_p1_same_date_copy_differing_only_in_unread_cells_counts_once(on, second):
    first = adj("a-1", "X00R3D", 2, sku="TST-A") if "sku" in second and second["sku"] != "TST-A" else adj(
        "a-1", "X00R3D", 2)
    answer = post([first, dict(adj("a-1b", "X00R3D", 2), **second), paid("T-1", "X00R3D", 1, 0, "8.00")])
    assert figures(answer, P1) == {"X00R3D": "8.00"}                    # 2 lost - 1 reimbursed, never 3 x $8.00
    assert left_out(answer, "inventory_adjustments") == {"possible_duplicate_loss": 1}


@pytest.mark.parametrize(("second", "units"), [
    ({"date": "2026-09-04"}, 3),                        # D03: another date (round 5: 3 days on, see the span rule)
    ({"quantity": "3"}, 4),                             # D05: other units
    ({"reason": "damaged_warehouse"}, 3),               # D08: other kind
    ({"fnsku": "X00R3F"}, None),                        # D04: other FNSKU
])
def test_c8_p1_key_cells_that_remain_still_split(on, second, units):
    answer = post([adj("a-1", "X00R3E", 2), dict(adj("a-1b", "X00R3E", 2), **second),
                   paid("T-1", "X00R3E", 1, 0, "8.00")])
    assert left_out(answer, "inventory_adjustments") == {}
    if units is None:
        assert figures(answer, P1) == {"X00R3E": "8.00", "X00R3F": None}
    else:
        assert figures(answer, P1) == {"X00R3E": f"{8 * units}.00"}


def test_c8_p1_a_late_utc_offset_is_another_utc_date(on):
    # Round 5 (red team H3, canonical events): was "two dates, both count, $8.00". 2026-09-01T20:00-08:00 is 2026-09-02
    # UTC, but a local date-time next to a date-only 2026-09-01 may be the same event written in two time zones: one
    # loss (an accepted under-claim), so 1 lost - 1 reimbursed leaves nothing. Exact UTC instants on two UTC dates
    # still count twice (test_lane_p_r5_canonical.py::test_two_utc_instants_on_different_utc_dates_stay_two_events).
    answer = post([adj("a-1", "X00R3G", 1), adj("a-2", "X00R3G", 1, date="2026-09-01T20:00:00-08:00"),
                   paid("T-1", "X00R3G", 1, 0, "8.00")])
    assert figures(answer, P1) == {}
    assert left_out(answer, "inventory_adjustments") == {"possible_duplicate_loss": 1}


def test_c8_p3_same_date_another_time_of_day_counts_once(on):
    t1 = paid("T-1", "X00R3H", 2, 0, "18.00")
    answer = post([t1, dict(t1, record_id="T-1B", date="2026-09-01T21:15:00Z"), worth("v-1", "TST-A", "14.00")])
    assert figures(answer, P3) == {"T-1": "10.00"}
    assert left_out(answer) == {"possible_duplicate_reimbursement": 1}


@pytest.mark.parametrize("change", [{"fnsku": "x00r3h"}, {"sku": "tst-a"}])
def test_c8_p3_a_copy_spelled_in_another_case_counts_once(on, change):
    # G12: FNSKU (and SKU) are compared under sku_key; a case change never adds a second figure.
    t1 = paid("T-1", "X00R3H", 2, 0, "18.00")
    answer = post([t1, dict(t1, record_id="T-1B", **change), worth("v-1", "TST-A", "14.00")])
    assert set(figures(answer, P3)) <= {"T-1", "T-1B"} and len(figures(answer, P3)) <= 1
    assert sum(float(v or 0) for v in figures(answer, P3).values()) <= 10.00
    assert left_out(answer).get("possible_duplicate_reimbursement") == 1


@pytest.mark.parametrize("change", [{"quantity_inventory": "1"}, {"currency": "CAD"}, {"sku": "TST-B"},
                                    {"original_reimbursement_id": "T-0"}])
def test_c8_p3_other_key_cells_still_split(on, change):
    t0 = paid("T-0", "X00R3J", 1, 0, "1.00", date="2026-08-20")
    t1 = paid("T-1", "X00R3J", 2, 0, "18.00")
    rows = [t0, t1, dict(t1, record_id="T-1B", **change), worth("v-1", "TST-A", "14.00"),
            worth("v-2", "TST-B", "14.00")]
    assert "possible_duplicate_reimbursement" not in left_out(post(rows))


# ---- Coverage mutants: O01, W04, H03 ---------------------------------------------------------------------------------

def test_o01_cash_units_reversed_beyond_the_original_make_the_money_unknown(on):
    # 1 cash unit paid $10.00; a reversal takes back 2 cash units but only $5.00: units over-reversed, money unknown.
    rows = [paid("T-1", "X00R3K", 1, 0, "10.00"), paid("T-2", "X00R3K", 2, 0, "5.00", original="T-1"),
            worth("v-1", "TST-A", "30.00")]
    answer = post(rows)
    assert figures(answer, P3) == {}
    assert left_out(answer) == {"reversal_exceeds_original": 1, "reimbursement_money_unknown": 1}


def test_w04_returns_report_starting_late_leaves_p2_not_covered(on):
    # Files end 2026-11-30; the 45-day wait puts the refund cutoff at 2026-10-16. Returns start 2026-10-01, so a refund
    # must be on or after 2026-10-31 (30 days later): the window is empty, never COVERED.
    rows = [{"report": "refunds", "record_id": "rf-1", "date": "2026-09-01", "amazon_order_id": oid(1),
             "sku": "TST-A", "quantity": "1", "amount": "20.00", "currency": "USD"}]
    r = http.post(ROUTE, json=payload(rows, ret_start="2026-10-01T00:00:00Z"))
    assert r.status_code == 200, r.text[:300]
    check = r.json()["coverage"]["checks"][P2]
    assert check["covered"] is False and "after the returns report starts" in check["why"]
    assert figures(r.json(), P2) == {}


def test_h03_a_zero_shortfall_is_never_a_finding_even_with_a_zero_minimum(on):
    rows = [paid("T-1", "X00R3L", 2, 0, "28.00"), worth("v-1", "TST-A", "14.00")]       # 2 x 14 - 28 = 0.00
    body = payload(rows)
    body["rules"] = {"min_shortfall_usd": "0.00"}
    r = http.post(ROUTE, json=body)
    assert r.status_code == 200, r.text[:300]
    assert figures(r.json(), P3) == {}
    rows[0] = paid("T-1", "X00R3L", 2, 0, "27.99")                                       # 0.01 short: a finding
    body = payload(rows)
    body["rules"] = {"min_shortfall_usd": "0.00"}
    assert figures(http.post(ROUTE, json=body).json(), P3) == {"T-1": "0.01"}


def test_o01_an_inventory_only_over_reversal_is_not_counted_as_cash_money_unknown(on):
    # No cash was ever paid: P3 has nothing to compare, so only the over-reversal is counted (mutant 649 `> 0`).
    rows = [paid("T-1", "X00R3M", 0, 1, "0.00"), paid("T-2", "X00R3M", 0, 2, "0.00", original="T-1"),
            worth("v-1", "TST-A", "30.00")]
    answer = post(rows)
    assert figures(answer, P3) == {}
    assert left_out(answer) == {"reversal_exceeds_original": 1}


# ---- C8 oracle plants for the duplicate rule (red team: the sequence oracle never generated a re-keyed copy) ---------

def _rekey(rng: random.Random, row: dict, n: int) -> dict:
    """A re-keyed copy: new record id, same UTC date at another time of day; a loss may gain or lose its SKU."""
    cp = dict(row, record_id=f"{row['record_id']}-K{n}")
    cp["date"] = row["date"].strip()[:10] + f"T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:00Z"
    if row["report"] == "inventory_adjustments" and rng.random() < .5:
        if "sku" in cp:
            cp.pop("sku")
        else:
            cp["sku"] = "TST-Z"
    return cp


@pytest.mark.parametrize("seed", range(40))
def test_c8_re_keyed_copies_never_raise_a_figure_above_the_originals_money(seed):
    import test_lane_p_money_rules as m
    rng = random.Random(seed)
    for start, end in m.windows():
        rows = m.scan_rows(m.world(seed), start, end)
        copies, origin = [], {}
        for r in rows:
            reversal = r.get("original_reimbursement_id")
            referenced = any(x.get("original_reimbursement_id") == r["record_id"] for x in rows)
            if r["report"] == "inventory_adjustments" or (r["report"] == "reimbursements" and not reversal
                                                         and not referenced):
                for n in range(rng.choice([0, 0, 1, 2])):
                    cp = _rekey(rng, r, n)
                    copies.append(cp)
                    origin[cp["record_id"]] = r["record_id"]
        findings, _coverage = m.run(rows + copies, start, end)
        renamed = []
        for f in findings:
            if f.entity_id in origin:
                f = f.model_copy(update={"entity_id": origin[f.entity_id]})
            renamed.append(f)
        assert m.check_scan(rows, renamed) == [], (start, copies)
        p3 = [f.entity_id for f in renamed if f.methodology_id == P3 and f.recoverable_value is not None]
        assert len(p3) == len(set(p3)), "one payment re-keyed gave two P3 figures"
