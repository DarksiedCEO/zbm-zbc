"""Lane P (fba-reimbursement-v1) round 6, Dec 12 2026: a reversal that meets a merge fails closed (coordinator:
STRUCTURAL).

Round 5 assumed every merge only lowers a figure ("raises count once, lowers count every copy"). A reversal turns that
around: it raises P1/P2 (units taken back) and lowers P3 (money taken back). Red team on 4b7188b
(/home/claude/aegis/rt-2026-12-11/lane-p-4b7188b):
  F1  a reversal of one of two alike payments was netted against the merged payment and so taken from EVERY copy in
      P1/P2: P1 $120.00 (at most $60.00 owed), $999,999,997.00 at scale (none owed), $150.00 through an A~B~C chain.
  F2  two separate alike reversals were netted once: P3 $140.00 (at most $70.00) and the inconsistent-reversal rule
      bypassed (P1 $120.00, P3 $70.00 where both must be unknown).
  F3  an exact copy of one reversal bridged two reversals by a transitive date merge: P3 $70.00 on units Amazon took
      back.
  I1  the docs said a merge never raises a figure.
Rules pinned here (written before the round 6 code; each fails on 4b7188b):
  * a canonical payment with any reversal, where the payment or any of its reversals is a merge of more than one row,
    is AMBIGUOUS: its money and units are unknown for every rule. It never contributes a figure: the FNSKUs, orders
    and the reimbursement it touches are not judged, counted ``reversal_merge_ambiguous`` and disclosed as PARTLY
    COVERED. A single-row payment with single-row reversals keeps the exact netting;
  * the rules receive only the canonical events, which hold no route to the raw rows (structural, not a spelling
    check);
  * the reversal walk's cost is bounded (cost pins).

Fake data only: FNSKUs X00..., SKUs SKU-..., order ids 11x-...
"""

from __future__ import annotations

import dataclasses
import inspect
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from agents import _fba_rows as rows_mod
from agents import fba_reimbursement as fba
from zbm_schema.fba import FbaReimbursementRules, FbaReportHeader, FbaRow

KINDS = ("inventory_adjustments", "reimbursements", "customer_returns", "refunds", "sku_values")
PS = datetime(2026, 1, 1, tzinfo=timezone.utc)
PE = datetime(2026, 11, 30, 23, 59, 59, tzinfo=timezone.utc)
P1, P2, P3 = fba.METHOD_LOST, fba.METHOD_REFUND, fba.METHOD_BELOW
AMBIGUOUS = "reversal_merge_ambiguous"


def run(rows):
    hs = [FbaReportHeader(report=k, period_start=PS, period_end=PE, row_count=sum(r["report"] == k for r in rows))
          for k in KINDS]
    return fba.detect([FbaRow(**r) for r in rows], client_id="client-rt", headers=hs, rules=FbaReimbursementRules())


def figures(findings, method):
    return {f.entity_id: (f.recoverable_value.amount_usd if f.recoverable_value else None)
            for f in findings if f.methodology_id == method}


def left_out(cov, report="reimbursements"):
    return dict(cov.reports[report].left_out)


def pay(rid, date, fnsku, cash, amount, sku=None, order=None, inv=0, of=None, cur="USD"):
    r = dict(report="reimbursements", record_id=rid, date=date, fnsku=fnsku, quantity_cash=str(cash),
             quantity_inventory=str(inv), amount=amount, currency=cur)
    for key, val in (("sku", sku), ("amazon_order_id", order), ("original_reimbursement_id", of)):
        if val:
            r[key] = val
    return r


def loss(rid, date, fnsku, q):
    return dict(report="inventory_adjustments", record_id=rid, date=date, fnsku=fnsku, quantity=str(q),
                reason="lost_warehouse")


def refund(rid, date, order, sku, q, amount):
    return dict(report="refunds", record_id=rid, date=date, amazon_order_id=order, sku=sku, quantity=str(q),
                amount=amount, currency="USD")


def ret(rid, date, order, sku, q):
    return dict(report="customer_returns", record_id=rid, date=date, amazon_order_id=order, sku=sku, quantity=str(q))


def value(rid, sku, amount):
    return dict(report="sku_values", record_id=rid, sku=sku, amount=amount, currency="USD",
                reason="manufacturing_cost")


def assert_partly(cov, method):
    assert cov.checks[method].covered and fba.AMBIGUOUS_NOTE in cov.checks[method].why
    assert cov.why.startswith("partly covered") and fba.AMBIGUOUS_NOTE in cov.why


# ---- F1: a reversal of one of two alike payments (rt-revenant merged_reversal.py) ------------------------------------

def _case1(b_date):
    return [loss("ADJ-1", "2026-03-01T10:00:00Z", "X00F1AAAA", 6),
            pay("RMB-A", "2026-03-10T08:00:00Z", "X00F1AAAA", 3, "90.00"),
            pay("RMB-B", b_date, "X00F1AAAA", 3, "90.00"),
            pay("RMB-BR", "2026-03-20T09:00:00Z", "X00F1AAAA", 2, "60.00", of="RMB-B")]


def test_f1_a_reversal_of_one_of_two_merged_payments_makes_the_fnsku_unjudged():
    findings, cov = run(_case1("2026-03-10T15:00:00Z"))
    assert figures(findings, P1) == {}                      # was $120.00; at most $60.00 is owed
    assert left_out(cov)[AMBIGUOUS] == 1
    assert_partly(cov, P1)


def test_f1_control_single_rows_keep_the_exact_netting():
    findings, cov = run(_case1("2026-03-12T15:00:00Z"))      # another UTC day: no merge
    assert figures(findings, P1) == {"X00F1AAAA": Decimal("60.00")}
    assert AMBIGUOUS not in left_out(cov) and fba.AMBIGUOUS_NOTE not in cov.why


def test_f1_a_merged_payment_of_another_fnsku_never_lends_its_reversal():
    rows = [loss("ADJ-2", "2026-03-01T10:00:00Z", "X00F1AAAA", 3),
            pay("RMB-C", "2026-03-10T08:00:00Z", "X00F1AAAA", 3, "90.00"),
            pay("RMB-D", "2026-03-10T15:00:00Z", "X00F1BBBB", 3, "90.00"),
            pay("RMB-DR", "2026-03-20T09:00:00Z", "X00F1BBBB", 2, "60.00", of="RMB-D")]
    findings, cov = run(rows)
    assert figures(findings, P1) == {}                       # was $60.00; nothing is owed
    assert_partly(cov, P1)


def test_f1_a_merged_payment_of_another_order_never_lends_its_reversal_to_p2():
    o1, o2 = "111-0000001-0000001", "111-0000002-0000002"
    rows = [refund("RF-1", "2026-03-01T10:00:00Z", o1, "SKU-F1", 3, "90.00"),
            ret("RT-0", "2026-03-02T10:00:00Z", "111-0000009-0000009", "SKU-OTHER", 1),
            pay("RMB-E", "2026-03-10T08:00:00Z", "X00F1AAAA", 3, "90.00", sku="SKU-F1", order=o1),
            pay("RMB-F", "2026-03-10T15:00:00Z", "X00F1AAAA", 3, "90.00", sku="SKU-F1", order=o2),
            pay("RMB-FR", "2026-03-20T09:00:00Z", "X00F1AAAA", 2, "60.00", of="RMB-F")]
    findings, cov = run(rows)
    assert figures(findings, P2) == {}                       # was $60.00; nothing is owed
    assert_partly(cov, P2)


def test_f1_scaled_never_claims():
    n, amt = 999999999, "999999999.00"
    rows = [loss("ADJ-4", "2026-03-01T10:00:00Z", "X00F1CCCC", n),
            pay("RMB-G", "2026-03-10T08:00:00Z", "X00F1CCCC", n, amt),
            pay("RMB-H", "2026-03-10T15:00:00Z", "X00F1CCCC", n, amt),
            pay("RMB-HR", "2026-03-20T09:00:00Z", "X00F1CCCC", n - 1, "999999998.00", of="RMB-H")]
    assert figures(run(rows)[0], P1) == {}                   # was $999,999,997.00


def test_f1_a_transitive_chain_never_claims():
    rows = [loss("ADJ-5", "2026-03-01T10:00:00Z", "X00F1DDDD", 6),
            pay("RMB-J", "2026-03-10", "X00F1DDDD", 3, "90.00"), pay("RMB-K", "2026-03-12", "X00F1DDDD", 3, "90.00"),
            pay("RMB-L", "2026-03-14", "X00F1DDDD", 3, "90.00"),
            pay("RMB-LR", "2026-03-30", "X00F1DDDD", 3, "90.00", of="RMB-L"),
            pay("RMB-M", "2026-02-01", "X00F1DDDD", 1, "30.00")]
    findings, cov = run(rows)
    assert figures(findings, P1) == {}                       # was $150.00 through A~B~C over 4 days
    assert left_out(cov)[AMBIGUOUS] == 1


# ---- F2: two separate alike reversals (rt-gremlin reversal_copies.py) ----------------------------------------------

def _p3_rows(r2_date):
    return [value("VAL-1", "SKU-F2", "100.00"),
            pay("RMB-P", "2026-03-10T08:00:00Z", "X00F2AAAA", 3, "90.00", sku="SKU-F2"),
            pay("RMB-R1", "2026-03-20T08:00:00Z", "X00F2AAAA", 1, "30.00", sku="SKU-F2", of="RMB-P"),
            pay("RMB-R2", r2_date, "X00F2AAAA", 1, "30.00", sku="SKU-F2", of="RMB-P")]


def _over_rows(r2_date):
    return [value("VAL-2", "SKU-F2B", "100.00"), loss("ADJ-1", "2026-03-01T10:00:00Z", "X00F2BBBB", 5),
            pay("RMB-Q", "2026-03-10T08:00:00Z", "X00F2BBBB", 3, "90.00", sku="SKU-F2B"),
            pay("RMB-S1", "2026-03-20T08:00:00Z", "X00F2BBBB", 2, "60.00", sku="SKU-F2B", of="RMB-Q"),
            pay("RMB-S2", r2_date, "X00F2BBBB", 2, "60.00", sku="SKU-F2B", of="RMB-Q")]


def test_f2_two_alike_reversals_on_one_day_make_p3_unknown():
    findings, cov = run(_p3_rows("2026-03-20T17:00:00Z"))
    assert figures(findings, P3) == {}                       # was $140.00; at most $70.00
    assert left_out(cov) == {AMBIGUOUS: 1, "possible_duplicate_reversal": 1}
    assert_partly(cov, P3)
    assert figures(run(_p3_rows("2026-03-22T17:00:00Z"))[0], P3) == {"RMB-P": Decimal("70.00")}


def test_f2_alike_over_taking_reversals_never_bypass_the_fail_closed_rule():
    findings, cov = run(_over_rows("2026-03-20T17:00:00Z"))
    assert figures(findings, P1) == {} and figures(findings, P3) == {}     # were P1 $120.00, P3 $70.00
    control, ccov = run(_over_rows("2026-03-22T17:00:00Z"))
    assert figures(control, P1) == {"X00F2BBBB": None} and figures(control, P3) == {}
    assert left_out(ccov)["reversal_exceeds_original"] == 1


# ---- F3: a copy bridges two reversals (rt-gremlin bridge_copy.py) ----------------------------------------------------

BRIDGE = [value("VAL-1", "SKU-BR", "100.00"),
          pay("RMB-P", "2026-03-10T08:00:00Z", "X00BRIDGE", 2, "60.00", sku="SKU-BR"),
          pay("RMB-R1", "2026-03-20T20:00:00Z", "X00BRIDGE", 1, "30.00", sku="SKU-BR", of="RMB-P"),
          pay("RMB-R2", "2026-03-21T15:00:00Z", "X00BRIDGE", 1, "30.00", sku="SKU-BR", of="RMB-P")]


@pytest.mark.parametrize("date", ["2026-03-20T10:30:00-09:30", "2026-03-21", "2026-03-21T09:45:00+13:45"])
def test_f3_a_copy_that_bridges_two_reversals_never_raises_p3(date):
    assert figures(run(BRIDGE)[0], P3) == {}
    findings, cov = run(BRIDGE + [pay("RMB-R1-COPY", date, "X00BRIDGE", 1, "30.00", sku="SKU-BR", of="RMB-P")])
    assert figures(findings, P3) == {}                       # was $70.00 for units Amazon took back
    assert left_out(cov)[AMBIGUOUS] == 1


# ---- I1: a merge never raises a figure (rt-inquisitor merge_raises.py), now true -----------------------------------

def test_merging_never_raises_p1_or_p3():
    p1 = {d: figures(run(_case1(d))[0], P1).get("X00F1AAAA") for d in ("2026-03-12T15:00:00Z", "2026-03-10T15:00:00Z")}
    p3 = {d: figures(run(_p3_rows(d))[0], P3).get("RMB-P") for d in ("2026-03-22T17:00:00Z", "2026-03-20T17:00:00Z")}
    assert p1["2026-03-10T15:00:00Z"] is None and p3["2026-03-20T17:00:00Z"] is None


def test_a_merged_payment_without_reversals_still_merges():
    # No reversal: copies merge as in round 5 (P3 once; every copy subtracts its units).
    rows = [value("VAL-1", "SKU-M", "50.00"), loss("L", "2026-03-01T10:00:00Z", "X00M", 4),
            pay("R1", "2026-03-10T08:00:00Z", "X00M", 1, "10.00", sku="SKU-M"),
            pay("R1-K", "2026-03-10", "X00M", 1, "10.00", sku="SKU-M")]
    findings, cov = run(rows)
    assert figures(findings, P3) == {"R1": Decimal("40.00")}
    assert figures(findings, P1) == {"X00M": Decimal("20.00")}       # 4 lost - 1 - 1 (each copy subtracts)
    assert AMBIGUOUS not in left_out(cov)


def test_a_reversal_naming_a_copy_of_a_merged_payment_is_ambiguous():
    rows = [loss("L1", "2026-03-01T10:00:00Z", "X00RC", 3), pay("R1", "2026-03-05T10:00:00Z", "X00RC", 3, "30.00"),
            pay("R1-K", "2026-03-05", "X00RC", 3, "30.00"),
            pay("V1", "2026-03-20T10:00:00Z", "X00RC", 1, "10.00", of="R1-K")]
    findings, cov = run(rows)
    assert figures(findings, P1) == {} and figures(findings, P3) == {}
    assert left_out(cov)[AMBIGUOUS] == 1


def test_an_ambiguous_payment_never_settles_or_prices_another_fnsku_it_does_not_touch():
    rows = [loss("L1", "2026-03-01T10:00:00Z", "X00OK", 3), pay("R9", "2026-02-05T10:00:00Z", "X00OK", 1, "7.00"),
            *_case1("2026-03-10T15:00:00Z")]
    findings, _ = run(rows)
    assert figures(findings, P1) == {"X00OK": Decimal("14.00")}


# ---- structural guard: the rules receive only canonical events, with no route to raw rows --------------------------

RULE_FUNCTIONS = (fba.lost_unreimbursed, fba.refund_not_returned, fba.below_recorded_value)


def test_every_rule_takes_only_the_canonical_events():
    for rule in RULE_FUNCTIONS:
        params = list(inspect.signature(rule).parameters)
        assert params == ["events", "client_id", "rules"], (rule.__name__, params)


def _reachable(obj, seen=None):
    seen = set() if seen is None else seen
    if id(obj) in seen or isinstance(obj, (str, int, Decimal, datetime, bool, type(None))):
        return
    seen.add(id(obj))
    yield obj
    if isinstance(obj, dict):
        children = [*obj.keys(), *obj.values()]
    elif isinstance(obj, (list, tuple, set, frozenset)):
        children = list(obj)
    elif dataclasses.is_dataclass(obj):
        children = [getattr(obj, f.name) for f in dataclasses.fields(obj)]
    elif hasattr(obj, "__dict__"):
        children = list(vars(obj).values())
    else:
        children = []
    for child in children:
        yield from _reachable(child, seen)


def test_the_canonical_events_hold_no_route_to_the_raw_rows():
    rows = [*_case1("2026-03-10T15:00:00Z"), *_p3_rows("2026-03-22T17:00:00Z"),
            refund("RF-1", "2026-03-01T10:00:00Z", "111-0000001-0000001", "SKU-F1", 3, "90.00")]
    hs = [FbaReportHeader(report=k, period_start=PS, period_end=PE, row_count=sum(r["report"] == k for r in rows))
          for k in KINDS]
    reads = rows_mod.read_reports([FbaRow(**r) for r in rows], hs)
    events = rows_mod.canonical_events(reads)
    found = list(_reachable(events))
    assert not any(isinstance(o, rows_mod.ReportRead) for o in found)
    assert not any(o is r.records or o is r for r in reads.values() for o in found)
    assert not any(hasattr(o, "records") for o in found)


def test_rules_run_on_canonical_events_built_without_any_read():
    # The rules need nothing but the events: built by hand here, with no ReportRead anywhere.
    header = {k: FbaReportHeader(report=k, period_start=PS, period_end=PE, row_count=0) for k in KINDS}
    reports = {r: rows_mod.ReportView(usable=True, why="ok", header=header[r.value], left_out=Counter())
               for r in rows_mod.FbaReport}
    events = rows_mod.Events(reports=reports)
    for rule in RULE_FUNCTIONS:
        result = rule(events, "acme", FbaReimbursementRules())
        assert result.findings == [] and result.coverage.covered


def test_the_rules_module_never_names_the_raw_reader_types():
    source = inspect.getsource(fba)
    assert "ReportRead" not in source and ".records" not in source
    detect_src = inspect.getsource(fba.detect)
    assert source.count("read_reports(") == detect_src.count("read_reports(") == 1


# ---- cost pins for the reversal walk (round 5 survivors _fba_rows:492 or->and, :494 seen.add deleted) ----------------

class CountingDict(dict):
    lookups = 0

    def get(self, key, default=None):
        CountingDict.lookups += 1
        return super().get(key, default)


def _rev(rid, of):
    return rows_mod.Reimbursement(record_id=rid, at=PS, fnsku="X1", sku=None, order_id=None, reason=None,
                                  quantity_cash=1, quantity_inventory=0, amount=Decimal("1.00"), usd=True,
                                  original_id=of, currency="USD", date_only=False)


def test_a_reversal_loop_is_left_after_one_turn():
    # A 2-cycle A <-> B among 1,000 rows: the walk from V stops at the first row it has seen (3 lookups), never after
    # walking the bound of 1,000 rows.
    records = [_rev("A", "B"), _rev("B", "A"), _rev("V", "A")] + [_rev(f"P{i}", None) for i in range(997)]
    by_id = CountingDict({r.record_id: r for r in records})
    CountingDict.lookups = 0
    assert rows_mod._resolve(records[2], by_id) == (None, 3)
    assert CountingDict.lookups <= 4


def test_a_long_loop_costs_one_lookup_per_row():
    n = 300
    records = [_rev(f"A{i}", f"A{(i + 1) % n}") for i in range(n)]
    by_id = CountingDict({r.record_id: r for r in records})
    CountingDict.lookups = 0
    assert rows_mod._resolve(records[0], by_id)[0] is None
    assert CountingDict.lookups <= n + 1


# ---- each rule says PARTLY only when an entity of its own was left unjudged ------------------------------------------

def test_the_partly_note_is_given_only_by_the_rules_that_left_an_entity_unjudged():
    findings, cov = run(_case1("2026-03-10T15:00:00Z"))       # a loss, no refund, no recorded value
    assert fba.AMBIGUOUS_NOTE in cov.checks[P1].why
    assert fba.AMBIGUOUS_NOTE not in cov.checks[P2].why       # the payments name no order
    assert fba.AMBIGUOUS_NOTE in cov.checks[P3].why           # the reimbursement itself is not judged
    _, cov2 = run(_p3_rows("2026-03-20T17:00:00Z"))           # no loss of that FNSKU: P1 left nothing unjudged
    assert fba.AMBIGUOUS_NOTE not in cov2.checks[P1].why and fba.AMBIGUOUS_NOTE in cov2.checks[P3].why


def test_a_reversal_of_a_reversal_of_a_merged_payment_is_ambiguous():
    rows = [loss("L1", "2026-03-01T10:00:00Z", "X00DD", 4), pay("R1", "2026-03-05T10:00:00Z", "X00DD", 2, "20.00"),
            pay("R1-K", "2026-03-05", "X00DD", 2, "20.00"),
            pay("V1", "2026-03-20T10:00:00Z", "X00DD", 1, "10.00", of="R1"),
            pay("V2", "2026-03-25T10:00:00Z", "X00DD", 1, "10.00", of="V1")]
    findings, cov = run(rows)
    assert figures(findings, P1) == {} and left_out(cov)[AMBIGUOUS] == 1


def test_an_unjudged_order_never_stops_p2_for_the_orders_after_it():
    # Mutation 48955675798 survivor (fba_reimbursement.py:438, continue -> break): the unjudged pair sorts first.
    o1, o2 = "111-0000001-0000001", "111-0000002-0000002"
    rows = [refund("RF-1", "2026-03-01T10:00:00Z", o1, "SKU-F1", 3, "90.00"),
            refund("RF-2", "2026-03-01T10:00:00Z", o2, "SKU-F1", 1, "20.00"),
            ret("RT-0", "2026-03-02T10:00:00Z", "111-0000009-0000009", "SKU-OTHER", 1),
            pay("RMB-E", "2026-03-10T08:00:00Z", "X00F1AAAA", 3, "90.00", sku="SKU-F1", order=o1),
            pay("RMB-F", "2026-03-10T15:00:00Z", "X00F1AAAA", 3, "90.00", sku="SKU-F1", order=o1),
            pay("RMB-FR", "2026-03-20T09:00:00Z", "X00F1AAAA", 2, "60.00", of="RMB-F")]
    findings, cov = run(rows)
    assert figures(findings, P2) == {o2: Decimal("20.00")}
    assert_partly(cov, P2)
