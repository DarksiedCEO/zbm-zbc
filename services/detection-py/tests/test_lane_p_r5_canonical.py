"""Lane P (fba-reimbursement-v1) round 5, Dec 11 2026: rules for the canonical event layer (coordinator: STRUCTURAL).

Red team on 7354ffd (/home/claude/aegis/rt-2026-12-11/lane-p-7354ffd/rt-revenant) found three money over-claims with
one root cause: the re-keyed-copy rule (C8) lived only inside P3, while netting, P1 and P2 counted every copy as its
own event.
  H1  a re-keyed copy of a fully reversed payment escaped the reversal; P1 took $30.00 a unit from it ($90.00 where
      Amazon kept $0.00; the same shape inside the schema's limits claimed $500,000,000,000.00).
  H2  a re-keyed copy of a reversal row was netted twice: P1 $80.00 (truth $40.00), P2 $50.00 (truth $25.00).
  H3  one event dated once with its UTC instant and once with its local calendar date counted twice: P3 $160.00
      (truth $80.00), P1 $105.00 (truth $45.00); three date conventions tripled P3.
Rules pinned here (written before the redesign; each fails on 7354ffd):
  * one canonical event layer (``_fba_rows.canonical_events``) runs once before any rule; rules never read raw rows;
  * every event kind is deduplicated by content (record id, order id and FNSKU are not part of a reimbursement's
    identity, as C8 approved); a reversal is attached to its canonical payment, so it reverses every copy of it;
  * dates that could be one instant under any UTC offset from -12h to +14h, where one is a date-only (or local)
    date, are one event: an accepted under-claim, never a double count;
  * an inconsistent reversal (more units, more money, or more money per unit than its payment had) never raises any
    figure;
  * finding ids come from content, so one loss sent in two requests gives one finding id;
  * the mutation survivors of the red-team triage (rt-mutagen) are pinned with their killing inputs.

Fake data only: FNSKUs X00..., SKUs RT-/TRI-..., order ids 11x-...
"""

from __future__ import annotations

import ast
import pathlib
import random
import signal
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from agents import _fba_rows as rows_mod
from agents import fba_reimbursement as fba
from zbm_schema.fba import FbaReimbursementRules, FbaReportHeader, FbaRow

SRC = pathlib.Path(fba.__file__).resolve().parent
KINDS = ("inventory_adjustments", "reimbursements", "customer_returns", "refunds", "sku_values")
PS = datetime(2026, 5, 1, tzinfo=timezone.utc)
PE = datetime(2026, 11, 30, 23, 59, 59, tzinfo=timezone.utc)
P1, P2, P3 = fba.METHOD_LOST, fba.METHOD_REFUND, fba.METHOD_BELOW
O1, O2 = "112-0000001-0000001", "112-0000002-0000002"


def run(rows: list[dict]):
    hs = [FbaReportHeader(report=k, period_start=PS, period_end=PE, row_count=sum(r["report"] == k for r in rows))
          for k in KINDS]
    return fba.detect([FbaRow(**r) for r in rows], client_id="client-rt", headers=hs, rules=FbaReimbursementRules())


def figures(findings, method) -> dict[str, Decimal | None]:
    return {f.entity_id: (f.recoverable_value.amount_usd if f.recoverable_value else None)
            for f in findings if f.methodology_id == method}


def total(findings, method) -> Decimal:
    return sum((v for v in figures(findings, method).values() if v), Decimal(0))


def cause(findings, method, entity) -> str:
    (f,) = [f for f in findings if f.methodology_id == method and f.entity_id == entity]
    return f.cause_description


def left_out(coverage, report="reimbursements") -> dict[str, int]:
    return dict(coverage.reports[report].left_out)


def pay(rid, date, fnsku, cash, amount, sku="RT-SKU", order=None, inv=0, of=None, cur="USD"):
    r = dict(report="reimbursements", record_id=rid, date=date, fnsku=fnsku, quantity_cash=str(cash),
             quantity_inventory=str(inv), amount=amount, currency=cur)
    if sku:
        r["sku"] = sku
    if order:
        r["amazon_order_id"] = order
    if of:
        r["original_reimbursement_id"] = of
    return r


def loss(rid, date, fnsku, q, kind="lost_warehouse"):
    return dict(report="inventory_adjustments", record_id=rid, date=date, fnsku=fnsku, quantity=str(q), reason=kind)


def found(rid, date, fnsku, q):
    return loss(rid, date, fnsku, q, kind="found")


def refund(rid, date, order, sku, q, amount):
    return dict(report="refunds", record_id=rid, date=date, amazon_order_id=order, sku=sku, quantity=str(q),
                amount=amount, currency="USD")


def back(rid, date, order, sku, q):
    return dict(report="customer_returns", record_id=rid, date=date, amazon_order_id=order, sku=sku, quantity=str(q))


def value(sku="RT-SKU", amount="50.00"):
    return dict(report="sku_values", record_id=f"SV-{sku}", sku=sku, amount=amount, currency="USD",
                reason="manufacturing_cost")


def shuffled(rows, seed):
    out = list(rows)
    random.Random(seed).shuffle(out)
    return out


# ---- H1: a re-keyed copy of a fully reversed payment never lends P1 an amount per unit ------------------------------

H1 = [loss("L1", "2026-07-01T10:00:00Z", "X00RTP1", 6),
      pay("R1", "2026-07-05T10:00:00Z", "X00RTP1", 3, "90.00", sku="RT-SKU-P1"),
      pay("V1", "2026-07-15T10:00:00Z", "X00RTP1", 3, "90.00", sku="RT-SKU-P1", of="R1"),
      pay("R1-K", "2026-07-05T10:00:00Z", "X00RTP1", 3, "90.00", sku="RT-SKU-P1")]


@pytest.mark.parametrize("seed", range(4))
def test_h1_a_copy_of_a_fully_reversed_payment_gives_p1_no_figure(seed):
    # Round 6 (red team F1-F3, fail closed): a reversal meets a merged payment: the FNSKU is not judged (was a
    # finding with no figure).
    findings, cov = run(shuffled(H1, seed))
    assert figures(findings, P1) == {}
    assert left_out(cov)["possible_duplicate_reimbursement"] == 1 and left_out(cov)["reversal_merge_ambiguous"] == 1


def test_h1_scaled_to_the_schema_limits_still_gives_no_figure():
    big = [loss("L1", "2026-07-01T10:00:00Z", "X00RTP1", 200000000),
           pay("R1", "2026-07-05T10:00:00Z", "X00RTP1", 100000000, "500000000000.00", sku="RT-SKU-P1"),
           pay("V1", "2026-07-15T10:00:00Z", "X00RTP1", 100000000, "500000000000.00", sku="RT-SKU-P1", of="R1"),
           pay("R1-K", "2026-07-05T10:00:00Z", "X00RTP1", 100000000, "500000000000.00", sku="RT-SKU-P1")]
    assert figures(run(big)[0], P1) == {}  # round 6: not judged (reversal meets a merge)


# ---- reversal of any copy -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("named", ["R1", "R1-K", "R1-L"])
def test_a_reversal_of_any_copy_reverses_the_one_payment(named):
    # One payment written three times (re-keyed, an order id added, the FNSKU re-cased): the reversal names one copy.
    rows = [loss("L1", "2026-07-01T10:00:00Z", "X00RC", 3),
            pay("R1", "2026-07-05T10:00:00Z", "X00RC", 3, "30.00"),
            pay("R1-K", "2026-07-05T18:00:00Z", "X00RC", 3, "30.00", order=O2),
            pay("R1-L", "2026-07-05", "x00rc", 3, "30.00"),
            pay("V1", "2026-07-20T10:00:00Z", "X00RC", 3, "30.00", of=named), value()]
    findings, cov = run(rows)
    # Round 6 (red team F1-F3, fail closed): the reversal meets a merged payment: never a figure, the FNSKU not judged.
    assert figures(findings, P1) == {}
    assert figures(findings, P3) == {} and left_out(cov)["reversal_merge_ambiguous"] == 1


@pytest.mark.parametrize("named", ["R1", "R1-K"])
def test_a_partial_reversal_of_any_copy_gives_one_p3_figure_net_of_it(named):
    rows = [pay("R1", "2026-07-05T10:00:00Z", "X00RC", 3, "30.00"),
            pay("R1-K", "2026-07-05T10:00:00Z", "X00RC", 3, "30.00", order=O1),
            pay("V1", "2026-07-20T10:00:00Z", "X00RC", 1, "10.00", of=named), value(amount="15.00")]
    # Round 6 (red team F1-F3, fail closed): was {"R1": "10.00"}. The rows may be one payment or two
    # (twins), and the reversal took back from one of them: unknown, no figure.
    assert figures(run(rows)[0], P3) == {}


# ---- H2: a reversal row written twice is netted once -----------------------------------------------------------------

H2 = [loss("L1", "2026-07-01T10:00:00Z", "X00RTP2", 5),
      pay("R1", "2026-07-05T10:00:00Z", "X00RTP2", 4, "80.00", sku="RT-SKU-P2"),
      pay("V1", "2026-07-20T10:00:00Z", "X00RTP2", 2, "40.00", sku="RT-SKU-P2", of="R1"),
      pay("R2", "2026-07-06T10:00:00Z", "X00RTP2", 1, "20.00", sku="RT-SKU-P2"),
      refund("D1", "2026-07-10T10:00:00Z", O1, "RT-SKU-R", 2, "50.00"),
      pay("R3", "2026-07-12T10:00:00Z", "X00RTR", 2, "50.00", sku="RT-SKU-R", order=O1),
      pay("V3", "2026-07-25T10:00:00Z", "X00RTR", 1, "25.00", sku="RT-SKU-R", order=O1, of="R3")]
H2_COPIES = [dict(H2[2], record_id="V1-K"), dict(H2[6], record_id="V3-K")]


@pytest.mark.parametrize("seed", range(4))
def test_h2_a_reversal_copy_is_netted_once(seed):
    # Round 6 (red team F1-F3, fail closed): was P1 $40.00 and P2 $25.00. Two alike reversal rows may be
    # one reversal or two (F2): unknown, so neither the FNSKU nor the order is judged (never $80.00 / $50.00).
    findings, cov = run(shuffled(H2 + H2_COPIES, seed))
    assert figures(findings, P1) == {}
    assert figures(findings, P2) == {}
    assert left_out(cov)["possible_duplicate_reversal"] == 2 and left_out(cov)["reversal_merge_ambiguous"] == 2


def test_h2_a_reversal_copy_naming_another_copy_of_the_payment_is_still_one_reversal():
    rows = H2 + [dict(H2[1], record_id="R1-K"), dict(H2[2], record_id="V1-K", original_reimbursement_id="R1-K"),
                 value("RT-SKU-P2", "30.00")]
    findings, cov = run(rows)
    # Round 6 (red team F1-F3, fail closed): was {"R1": "20.00"}, which picked the "one reversal" reading
    # (red team F2). Read as two reversals, R1 kept nothing and nothing is short. Unknown: no figure.
    assert "R1" not in figures(findings, P3)
    assert left_out(cov)["possible_duplicate_reversal"] == 1 and left_out(cov)["reversal_merge_ambiguous"] == 1
    assert figures(findings, P1) == {}


def test_reversal_copy_netting_gives_p3_the_net_of_one_reversal():
    rows = [pay("R1", "2026-07-05T10:00:00Z", "X00RN", 4, "40.00"),
            pay("V1", "2026-07-20T10:00:00Z", "X00RN", 1, "10.00", of="R1"),
            pay("V1-K", "2026-07-20", "X00RN", 1, "10.00", of="R1"), value(amount="15.00")]
    # Round 6 (red team F1-F3, fail closed): was {"R1": "15.00"}. V1 and V1-K may be one
    # reversal ($15.00 owed) or two ($10.00 owed); no reading is picked: unknown, no figure.
    assert figures(run(rows)[0], P3) == {}


# ---- H3: a date-only (local) copy of one event is the same event ----------------------------------------------------

def _h3_rows():
    vals = [value("RT-SKU-U")]
    p3_utc = pay("R1", "2026-08-31T03:00:00Z", "X00RTU", 2, "20.00", sku="RT-SKU-U")
    lost = [loss("L1", "2026-08-31T03:00:00Z", "X00RTU2", 4), pay("R9", "2026-07-01T10:00:00Z", "X00RTU2", 1, "15.00")]
    local = [dict(p3_utc, record_id="R1-K", date="2026-08-30"), dict(lost[0], record_id="L1-K", date="2026-08-30")]
    return vals + [p3_utc] + lost, local


def test_h3_a_local_date_copy_counts_once_in_p3_and_p1():
    canon, local = _h3_rows()
    one, two = run(canon)[0], run(canon + local)[0]
    assert total(one, P3) == Decimal("80.00") and figures(one, P1) == {"X00RTU2": Decimal("45.00")}
    assert total(two, P3) == Decimal("80.00")
    assert figures(two, P1) == {"X00RTU2": Decimal("45.00")}


def test_h3_three_date_conventions_count_once():
    p3b = pay("R2", "2026-08-31T10:30:00Z", "X00RTU", 2, "20.00", sku="RT-SKU-U")
    three = [value("RT-SKU-U"), p3b, dict(p3b, record_id="R2-K1", date="2026-08-30"),
             dict(p3b, record_id="R2-K2", date="2026-09-01")]
    assert total(run(three)[0], P3) == Decimal("80.00")


def test_h3_a_local_offset_copy_counts_once():
    # 2026-08-30T20:00:00-07:00 is the instant 2026-08-31T03:00Z; written as the wall clock with +14:00 it is another
    # instant (2026-08-30T06:00Z) that a UTC-offset mix-up could produce: still one event.
    rows = [value(), pay("R1", "2026-08-31T03:00:00Z", "X00TZ", 2, "20.00"),
            pay("R1-K", "2026-08-30T20:00:00+14:00", "X00TZ", 2, "20.00")]
    assert total(run(rows)[0], P3) == Decimal("80.00")


def test_two_utc_instants_on_different_utc_dates_stay_two_events():
    # Exact UTC instants on two UTC dates are not ambiguous: two real payments, two figures.
    rows = [value(), pay("R1", "2026-08-30T23:59:59Z", "X00TZ", 2, "20.00"),
            pay("R2", "2026-08-31T00:00:00Z", "X00TZ", 2, "20.00")]
    assert figures(run(rows)[0], P3) == {"R1": Decimal("80.00"), "R2": Decimal("80.00")}


@pytest.mark.parametrize(("other", "merged"), [
    ("2026-08-28T23:59:59Z", False),
    ("2026-08-29T00:00:00Z", True),      # 2026-08-30 00:00 at +14:00 is 2026-08-29T10:00Z, inside the UTC day 08-29
    ("2026-08-31T23:59:59Z", True),      # 2026-08-31 00:00 at -12:00 is 2026-08-31T12:00Z, inside the UTC day 08-31
    ("2026-09-01T00:00:00Z", False),
])
def test_a_date_only_day_spans_every_offset_from_minus_12_to_plus_14_hours(other, merged):
    # A UTC row stands for its whole UTC calendar date (the C8 rule for UTC copies); a date-only day D could be any
    # instant from D 00:00 at +14:00 to D+1 00:00 at -12:00. They are one event when those overlap.
    rows = [value(), pay("R1", "2026-08-30", "X00TZ", 2, "20.00"), pay("R2", other, "X00TZ", 2, "20.00")]
    got = figures(run(rows)[0], P3)
    assert len(got) == (1 if merged else 2), got


def test_the_same_record_id_with_other_date_text_stays_a_conflict():
    canon, _ = _h3_rows()
    findings, cov = run(canon + [dict(canon[1], date="2026-08-30")])
    assert not cov.checks[P3].covered and not cov.checks[P1].covered
    assert figures(findings, P3) == {}


# ---- inconsistent reversals never raise any figure (review R1) -------------------------------------------------------

def _without(rows, rid):
    return [r for r in rows if r["record_id"] != rid]


INCONSISTENT = {
    # Reversals that take back more money per unit ($19.00 and $15.00 against $10.00 paid), more cash or inventory
    # units, or more money than their payment had.
    "per_unit": [loss("L", "2026-07-01T10:00:00Z", "X1", 5), pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
                 pay("V1", "2026-07-15T10:00:00Z", "X1", 1, "19.00", of="R1"),
                 refund("D1", "2026-07-10T10:00:00Z", O1, "RT-SKU", 2, "40.00"),
                 pay("R3", "2026-07-12T10:00:00Z", "X3", 2, "20.00", order=O1),
                 pay("V3", "2026-07-25T10:00:00Z", "X3", 1, "15.00", order=O1, of="R3"), value(amount="18.00")],
    "units": [loss("L", "2026-07-01T10:00:00Z", "X1", 5), pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "10.00"),
              pay("V1", "2026-07-15T10:00:00Z", "X1", 2, "10.00", of="R1"),
              refund("D1", "2026-07-10T10:00:00Z", O1, "RT-SKU", 2, "40.00"),
              pay("R3", "2026-07-12T10:00:00Z", "X3", 1, "10.00", order=O1),
              pay("V3", "2026-07-25T10:00:00Z", "X3", 3, "10.00", order=O1, of="R3"), value()],
    "inventory": [loss("L", "2026-07-01T10:00:00Z", "X1", 5), pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
                  pay("V1", "2026-07-15T10:00:00Z", "X1", 0, "0.00", inv=1, of="R1"), value()],
    "money": [loss("L", "2026-07-01T10:00:00Z", "X1", 5), pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
              pay("V1", "2026-07-15T10:00:00Z", "X1", 1, "20.50", of="R1"), value()],
}


def _figures_by_entity(findings):
    return {(f.methodology_id, f.entity_id): (f.recoverable_value.amount_usd if f.recoverable_value else Decimal(0))
            for f in findings}


@pytest.mark.parametrize("case", sorted(INCONSISTENT))
def test_an_inconsistent_reversal_never_raises_any_figure(case):
    rows = INCONSISTENT[case]
    for rid in ("V1", "V3"):
        if not any(r["record_id"] == rid for r in rows):
            continue
        with_it, without_it = _figures_by_entity(run(rows)[0]), _figures_by_entity(run(_without(rows, rid))[0])
        for key, amount in with_it.items():
            assert amount <= without_it.get(key, Decimal(0)), (case, rid, key, amount, without_it)


def test_a_reversal_taking_more_money_per_unit_than_paid_makes_the_money_unknown():
    findings, cov = run(INCONSISTENT["per_unit"])
    # Netted naively, R1 would keep 1 unit for $1.00: P3 1 x $18.00 - $1.00 = $17.00, above the $16.00 without it.
    assert P3 not in {f.methodology_id for f in findings if f.entity_id == "R1"}
    assert left_out(cov)["reversal_exceeds_original"] == 2
    assert left_out(cov)["reimbursement_money_unknown"] == 2
    assert figures(findings, P1) == {"X1": None}         # an unknown payment of the FNSKU: no lowest amount
    # P2: units of the order counted as if the inconsistent reversal were absent: 2 refunded, 2 reimbursed, none left.
    assert figures(findings, P2) == {}


@pytest.mark.parametrize(("taken", "p3"), [("10.00", Decimal("40.00")), ("10.01", None)])
def test_the_per_unit_edge_is_exactly_what_the_payment_paid(taken, p3):
    rows = [pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
            pay("V1", "2026-07-15T10:00:00Z", "X1", 1, taken, of="R1"), value()]
    assert figures(run(rows)[0], P3).get("R1") == p3


@pytest.mark.parametrize(("taken", "p3"), [("20.00", None), ("19.99", None), ("20.01", None)])
def test_a_reversal_taking_all_the_money_for_some_units_is_never_a_figure(taken, p3):
    rows = [pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
            pay("V1", "2026-07-15T10:00:00Z", "X1", 1, taken, of="R1"), value()]
    assert figures(run(rows)[0], P3).get("R1") == p3


def test_inconsistent_reversals_never_raise_a_figure_across_random_files():
    rng = random.Random(5)
    for seed in range(300):
        rows = [value(), loss("L", "2026-07-01T10:00:00Z", "X1", rng.randint(1, 8)),
                refund("D1", "2026-07-10T10:00:00Z", O1, "RT-SKU", rng.randint(1, 3), "45.00")]
        for i in range(rng.randint(1, 3)):
            c = rng.randint(1, 4)
            rows.append(pay(f"R{i}", "2026-07-05T10:00:00Z", "X1", c, f"{c * rng.randint(5, 60)}.00",
                            order=rng.choice([None, O1])))
        base = _figures_by_entity(run(rows)[0])
        target = rng.choice([r for r in rows if r["record_id"].startswith("R")])
        c = int(target["quantity_cash"])
        rev = pay("V", "2026-07-20T10:00:00Z", "X1", rng.randint(1, c + 2),
                  str(min(Decimal(target["amount"]), Decimal(rng.randint(1, 9999)) / 100 * c)), of=target["record_id"])
        got = _figures_by_entity(run(rows + [rev])[0])
        paid_per_unit = Decimal(target["amount"]) / c
        taken_per_unit = Decimal(rev["amount"]) / int(rev["quantity_cash"])
        if int(rev["quantity_cash"]) > c or taken_per_unit > paid_per_unit:
            for key, amount in got.items():
                assert amount <= base.get(key, Decimal(0)), (seed, key, amount, base)


# ---- page split: one loss in two requests gives one finding id -------------------------------------------------------

def test_one_loss_sent_in_two_requests_gives_one_finding_id():
    common = [loss("L1", "2026-07-01T10:00:00Z", "X00PG", 6), value("ORD-1", "30.00")]
    page1 = common + [pay("R1", "2026-07-05T10:00:00Z", "X00PG", 1, "10.00", sku="ORD-1")]
    page2 = common + [pay("R2", "2026-07-09T10:00:00Z", "X00PG", 4, "40.00", sku="ORD-1")]
    ids1 = {(f.methodology_id, f.entity_id): f.finding_id for f in run(page1)[0]}
    ids2 = {(f.methodology_id, f.entity_id): f.finding_id for f in run(page2)[0]}
    assert ids1[(P1, "X00PG")] == ids2[(P1, "X00PG")]


def test_one_payment_and_its_copy_in_two_requests_give_one_p3_finding_id():
    # The P3 entity is the lowest record id among a payment's copies; a page that holds both copies and a page that
    # holds only the lower-id copy name the same payment.
    r1 = pay("R1", "2026-07-05T10:00:00Z", "X00PG", 1, "10.00")
    page1 = [value(), r1, dict(r1, record_id="R1-K", date="2026-07-05")]
    page2 = [value(), r1]
    a = [f.finding_id for f in run(page1)[0] if f.methodology_id == P3]
    b = [f.finding_id for f in run(page2)[0] if f.methodology_id == P3]
    assert a == b and len(a) == 1


# ---- raw-row guard: one canonical layer, rules read only canonical events --------------------------------------------

def _tree(name):
    return ast.parse((SRC / name).read_text(encoding="utf-8"))


def test_no_rule_reads_raw_rows():
    tree = _tree("fba_reimbursement.py")
    raw = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "records"]
    assert raw == [], f"fba_reimbursement.py reads raw records at lines {raw}"
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert "canonical_events" in names and "read_reports" in names
    # Exactly one owner of deduplication and netting: none of the per-rule helpers survive in the rules module.
    defined = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    assert not defined & {"_payment_content", "_loss_content", "net_reimbursements", "_root", "NetReimbursement"}


def test_only_the_reader_and_the_canonical_layer_touch_raw_records():
    tree = _tree("_fba_rows.py")
    owners = set()
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        if any(isinstance(n, ast.Attribute) and n.attr == "records" for n in ast.walk(fn)):
            owners.add(fn.name)
    assert owners <= {"read_reports", "_sku_value_conflicts", "canonical_events"}, owners
    assert "canonical_events" in owners


def test_detect_builds_the_canonical_events_once(monkeypatch):
    calls = []
    real = rows_mod.canonical_events

    def spy(reads):
        calls.append(1)
        return real(reads)

    monkeypatch.setattr(fba, "canonical_events", spy)
    run(H2)
    assert calls == [1]


# ---- red-team triage survivors (rt-mutagen, run 48937704081), pinned with their killing inputs ---------------------

def _alarm(seconds):
    def boom(*_):
        raise TimeoutError("hang")
    signal.signal(signal.SIGALRM, boom)
    signal.alarm(seconds)


@pytest.mark.parametrize("loop", [
    [pay("A", "2026-07-05T10:00:00Z", "X1", 1, "1.00", of="B"),
     pay("B", "2026-07-05T10:00:00Z", "X1", 1, "1.00", of="A"),
     pay("V", "2026-07-05T10:00:00Z", "X1", 1, "1.00", of="A")],
    [pay("A", "2026-07-05T10:00:00Z", "X1", 1, "1.00", of="A"),
     pay("V", "2026-07-06T10:00:00Z", "X1", 1, "1.00", of="A"),
     pay("W", "2026-07-07T10:00:00Z", "X1", 1, "1.00", of="V")],
])
def test_a_reversal_loop_ends_and_counts_every_row_as_without_original(loop):
    # :215 ``seen.add`` deleted: a 2-cycle hung. The walk is bounded and guards cycles.
    rows = [pay("R0", "2026-07-05T10:00:00Z", "X1", 1, "10.00", sku="TRI-1"), *[dict(r, sku="TRI-1") for r in loop],
            value("TRI-1")]
    _alarm(20)
    try:
        findings, cov = run(rows)
    finally:
        signal.alarm(0)
    assert figures(findings, P3) == {"R0": Decimal("40.00")}
    assert left_out(cov)["reversal_without_original"] == 3


def test_a_long_reversal_chain_is_walked_to_its_end():
    chain = [pay("R0", "2026-07-05T10:00:00Z", "X1", 1, "10.00")]
    chain += [pay(f"V{i}", "2026-07-06T10:00:00Z", "X1", 1, "1.00", of="R0" if i == 0 else f"V{i - 1}")
              for i in range(400)]
    _alarm(20)
    try:
        _, cov = run(chain)
    finally:
        signal.alarm(0)
    assert left_out(cov)["reversal_of_reversal"] == 399
    assert "reversal_without_original" not in left_out(cov)


def test_deep_chains_count_the_most_units_any_reading_allows():
    # :260 survivors (max(.., 0) -> max(.., -1) raised P1 $90.00 -> $100.00). A chain is not interpreted: its money is
    # unknown (no P1 figure for the FNSKU), and its units are the original's plus every row further down the chain.
    deep_inventory_zero = [loss("L", "2026-07-01T10:00:00Z", "X1", 10),
                           pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
                           pay("V1", "2026-07-05T10:00:00Z", "X1", 1, "10.00", of="R1"),
                           pay("V2", "2026-07-05T10:00:00Z", "X1", 1, "10.00", of="V1"),
                           pay("R2", "2026-07-06T10:00:00Z", "X1", 1, "10.00"), value()]
    deep_negative = [loss("L", "2026-07-01T10:00:00Z", "X1", 10),
                     pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "10.00", inv=1),
                     pay("V1", "2026-07-05T10:00:00Z", "X1", 3, "10.00", inv=3, of="R1"),
                     pay("V1b", "2026-07-05T10:00:00Z", "X1", 1, "0.00", of="R1"),
                     pay("V2", "2026-07-05T10:00:00Z", "X1", 1, "0.00", of="V1b"),
                     pay("R2", "2026-07-06T10:00:00Z", "X1", 1, "10.00"), value()]
    for rows, reimbursed in ((deep_inventory_zero, 4), (deep_negative, 4)):
        findings, cov = run(rows)
        assert figures(findings, P1) == {"X1": None}
        assert f"{10 - reimbursed} units of FNSKU X1" in cause(findings, P1, "X1")
        assert f"{reimbursed} reimbursed for this FNSKU" in cause(findings, P1, "X1")
        assert figures(findings, P3) == {"R2": Decimal("40.00")}
        assert left_out(cov)["reversal_of_reversal"] == 1


@pytest.mark.parametrize(("rows", "left", "reimbursed"), [
    # :277 survivors: a reversal taking more cash or inventory units than paid. Units count as if it were absent.
    ([loss("L", "2026-07-01T10:00:00Z", "X1", 5), pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "10.00"),
      pay("V1", "2026-07-15T10:00:00Z", "X1", 2, "10.00", of="R1"), pay("R2", "2026-07-06T10:00:00Z", "X1", 1, "10.00"),
      value()], 3, 2),
    ([loss("L", "2026-07-01T10:00:00Z", "X1", 5), pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
      pay("V1", "2026-07-15T10:00:00Z", "X1", 0, "0.00", inv=1, of="R1"),
      pay("R2", "2026-07-06T10:00:00Z", "X1", 1, "10.00"), value()], 2, 3),
])
def test_a_reversal_taking_more_units_than_paid_counts_units_as_if_absent(rows, left, reimbursed):
    findings, cov = run(rows)
    assert figures(findings, P1) == {"X1": None}
    assert f"{_unit_text(left)} of FNSKU X1" in cause(findings, P1, "X1")
    assert f"{reimbursed} reimbursed for this FNSKU" in cause(findings, P1, "X1")
    assert left_out(cov)["reversal_exceeds_original"] == 1
    assert figures(findings, P3) == {"R2": Decimal("40.00")}


def _unit_text(n):
    return f"{n} unit" if n == 1 else f"{n} units"


def test_a_reversal_taking_more_money_than_paid_is_never_a_p3_figure():
    # :272 survivor (``amount < 0`` -> ``< -1``): $0.50 over made P3 claim $50.00.
    findings, cov = run([pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
                         pay("V1", "2026-07-15T10:00:00Z", "X1", 1, "20.50", of="R1"), value()])
    assert figures(findings, P3) == {}
    assert left_out(cov) == {"reimbursement_money_unknown": 1, "reversal_exceeds_original": 1}


def test_p1_keeps_a_figure_of_exactly_the_money_bound():
    # :400 survivor (``>`` -> ``>=``) dropped exactly MAX_MONEY.
    findings, _ = run([loss("L", "2026-07-01T10:00:00Z", "X1", 2),
                       pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "999999999999999.99"), value()])
    assert figures(findings, P1) == {"X1": Decimal("999999999999999.99")}


def test_a_reimbursement_for_another_order_never_hides_p2():
    # :501 survivor (and -> or) let a reimbursement of another order settle this order's refund.
    findings, _ = run([refund("D1", "2026-07-10T10:00:00Z", O1, "TRI-1", 1, "30.00"),
                       pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "5.00", sku="TRI-1", order=O2), value("TRI-1")])
    assert figures(findings, P2) == {O1: Decimal("30.00")}
    assert figures(findings, P3) == {"R1": Decimal("45.00")}


# ---- copies of every subtracting kind only ever hide; copies of adding kinds count once ----------------------------

def test_copies_of_founds_and_returns_still_subtract_and_copies_of_refunds_add_once():
    rows = [loss("L", "2026-07-01T10:00:00Z", "X1", 4), found("F1", "2026-07-03T10:00:00Z", "X1", 1),
            found("F1-K", "2026-07-03", "x1", 1), pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "10.00"),
            refund("D1", "2026-07-10T10:00:00Z", O1, "RT-SKU", 3, "60.00"),
            refund("D1-K", "2026-07-10", O1, "rt-sku", 3, "60.00"),
            back("T1", "2026-07-12T10:00:00Z", O1, "RT-SKU", 1), back("T1-K", "2026-07-12", O1, "RT-SKU", 1)]
    findings, cov = run(rows)
    # P1: 4 lost - 2 found (copies subtract) - 1 reimbursed = 1 x $10.00.
    assert figures(findings, P1) == {"X1": Decimal("10.00")}
    # P2: 3 refunded (copies are one line) - 2 returned (copies subtract) = 1 x $20.00.
    assert figures(findings, P2) == {O1: Decimal("20.00")}
    assert left_out(cov, "refunds")["possible_duplicate_refund"] == 1
    # The event is named by its lowest-record-id copy (D1, "RT-SKU"), never another copy's spelling (mutant 420).
    assert "of SKU RT-SKU (" in cause(findings, P2, O1)


# ---- span edges, window edges and consistent reversals (pins for the canonical layer's own boundaries) ---------------

@pytest.mark.parametrize(("other", "merged"), [
    # A local date-time W at +01:00 may be W read in any offset: from W-14h. 2026-08-30 (date-only) may end as late as
    # 2026-08-31T12:00Z (-12:00). They touch at 2026-09-01T02:00+01:00 (W-14h = 2026-08-31T12:00Z).
    ("2026-09-01T01:59:59+01:00", True),
    ("2026-09-01T02:00:00+01:00", False),
    # A local date-time may be as early as W+12h; 2026-08-30 may start as early as 2026-08-29T10:00Z (+14:00).
    ("2026-08-28T22:00:01-01:00", True),
    ("2026-08-28T22:00:00-01:00", False),
])
def test_a_local_date_time_spans_its_wall_clock_in_every_offset(other, merged):
    rows = [value(), pay("R1", "2026-08-30", "X00TZ", 2, "20.00"), pay("R2", other, "X00TZ", 2, "20.00")]
    got = figures(run(rows)[0], P3)
    assert len(got) == (1 if merged else 2), got


def test_a_copy_inside_the_window_never_pulls_its_event_into_p1():
    # The loss is dated after the P1 cutoff (2026-10-31T23:59:59Z); its date-only copy reads as 2026-10-31 00:00Z.
    rows = [loss("L1", "2026-11-01T02:00:00Z", "X00W", 2), loss("L1-K", "2026-10-31", "X00W", 2)]
    assert figures(run(rows)[0], P1) == {}
    assert figures(run(rows[:1] + [dict(rows[1], date="2026-10-28")])[0], P1) == {"X00W": None}


def test_a_copy_inside_the_window_never_pulls_its_refund_into_p2():
    # The refund is dated after the P2 cutoff (2026-10-16T23:59:59Z); its date-only copy reads as 2026-10-16 00:00Z.
    rows = [refund("D1", "2026-10-17T02:00:00Z", O1, "RT-SKU", 1, "30.00"),
            refund("D1-K", "2026-10-16", O1, "RT-SKU", 1, "30.00")]
    assert figures(run(rows)[0], P2) == {}


def test_a_reversal_of_every_unit_and_all_the_money_is_consistent():
    # R1 fully reversed, exactly: no unit kept, so it documents no amount per unit; R2's $10.00 prices the 2 left.
    rows = [loss("L", "2026-07-01T10:00:00Z", "X1", 3), pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "20.00"),
            pay("V1", "2026-07-15T10:00:00Z", "X1", 2, "20.00", of="R1"),
            pay("R2", "2026-07-06T10:00:00Z", "X1", 1, "10.00")]
    findings, cov = run(rows)
    assert figures(findings, P1) == {"X1": Decimal("20.00")}
    assert "reversal_exceeds_original" not in left_out(cov)


def test_a_reversal_of_every_inventory_unit_is_consistent():
    rows = [loss("L", "2026-07-01T10:00:00Z", "X1", 3), pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "10.00", inv=1),
            pay("V1", "2026-07-15T10:00:00Z", "X1", 0, "0.00", inv=1, of="R1")]
    assert figures(run(rows)[0], P1) == {"X1": Decimal("20.00")}


def test_a_reversal_in_another_currency_is_never_judged_inconsistent_by_its_amount():
    # 50.00 CAD against $18.00: amounts in two currencies are not compared. Units are netted (1 kept), money unknown.
    rows = [loss("L", "2026-07-01T10:00:00Z", "X1", 3), pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "18.00"),
            pay("V1", "2026-07-15T10:00:00Z", "X1", 1, "50.00", of="R1", cur="CAD")]
    findings, cov = run(rows)
    assert left_out(cov)["reversal_currency_differs"] == 1 and "reversal_exceeds_original" not in left_out(cov)
    assert "2 units of FNSKU X1" in cause(findings, P1, "X1") and figures(findings, P1) == {"X1": None}


def test_an_inventory_only_payment_with_unknown_money_never_withholds_p1():
    # Round 6 (fail closed; red-team oracle_r5 mode C seed 2778): was $20.00 from R2. An inconsistent reversal of an
    # inventory-only payment now also makes the FNSKU's lowest amount unknown: no figure. (The name is kept so the
    # history stays readable; the rule it pinned is reversed.)
    rows = [loss("L", "2026-07-01T10:00:00Z", "X1", 4), pay("R1", "2026-07-05T10:00:00Z", "X1", 0, "0.00", inv=1),
            pay("V1", "2026-07-15T10:00:00Z", "X1", 0, "0.00", inv=2, of="R1"),
            pay("R2", "2026-07-06T10:00:00Z", "X1", 1, "10.00")]
    findings, cov = run(rows)
    assert figures(findings, P1) == {"X1": None}
    assert left_out(cov)["reversal_exceeds_original"] == 1


def test_every_copy_of_a_payment_subtracts_under_its_own_order():
    # The copy with no order id comes first (lowest record id); the copy naming the order still settles its refund.
    rows = [refund("D1", "2026-07-10T10:00:00Z", O1, "RT-SKU", 2, "40.00"),
            pay("R1", "2026-07-12T10:00:00Z", "X1", 2, "20.00"),
            pay("R1-K", "2026-07-12T10:00:00Z", "X1", 2, "20.00", order=O1)]
    assert figures(run(rows)[0], P2) == {}


# ---- pins for survivors of remote mutation run 48946331916 (b114788) -------------------------------------------------

def test_a_utc_row_stands_for_its_whole_utc_day_to_the_microsecond():
    # span(): a UTC row covers [00:00:00.000000, next 00:00) of its UTC date. The local -10:00 wall clock
    # 2026-08-31T12:00:00.000001 read at -12:00 is 2026-09-01T00:00:00.000001Z, one microsecond into that day.
    rows = [value(), pay("R1", "2026-09-01T10:00:00Z", "X00TZ", 2, "20.00"),
            pay("R2", "2026-08-31T12:00:00.000001-10:00", "X00TZ", 2, "20.00")]
    assert len(figures(run(rows)[0], P3)) == 1
    rows[2] = dict(rows[2], date="2026-08-31T12:00:00-10:00")       # ends exactly at 2026-09-01T00:00Z: two events
    assert len(figures(run(rows)[0], P3)) == 2


def test_p3_findings_come_in_record_id_order_of_their_payments():
    rows = [value(), pay("A1", "2026-07-05T10:00:00Z", "X1", 1, "10.00"), pay("Z1", "2026-07-05", "X1", 1, "10.00"),
            pay("M1", "2026-07-20T10:00:00Z", "X1", 1, "11.00")]
    assert [f.entity_id for f in run(rows)[0] if f.methodology_id == P3] == ["A1", "M1"]


def test_a_cash_unit_fully_reversed_in_another_currency_is_counted_once_as_money_unknown():
    findings, cov = run([pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "10.00"),
                         pay("V1", "2026-07-15T10:00:00Z", "X1", 1, "5.00", of="R1", cur="CAD"), value()])
    assert figures(findings, P3) == {}
    assert left_out(cov) == {"reversal_currency_differs": 1, "reimbursement_money_unknown": 1}


def test_a_payment_with_no_recorded_value_is_counted_under_that_reason():
    findings, cov = run([pay("R1", "2026-07-05T10:00:00Z", "X1", 1, "10.00", sku="NO-VALUE"), value()])
    assert figures(findings, P3) == {} and left_out(cov) == {"no_recorded_value": 1}


def test_p1_keeps_a_figure_below_one_dollar_a_unit():
    findings, _ = run([loss("L", "2026-07-01T10:00:00Z", "X1", 3), pay("R1", "2026-07-05T10:00:00Z", "X1", 2, "1.00")])
    assert figures(findings, P1) == {"X1": Decimal("0.50")}


def test_p2_names_a_share_below_one_dollar():
    findings, _ = run([refund("D1", "2026-07-10T10:00:00Z", O1, "RT-SKU", 1, "0.50")])
    assert figures(findings, P2) == {O1: Decimal("0.50")}
    assert "$0.50 of $0.50 refunded" in cause(findings, P2, O1)


def test_p2_lists_exactly_three_skus_without_a_more_note():
    rows = [refund(f"D{i}", "2026-07-10T10:00:00Z", O1, f"RT-SKU-{i}", 1, "5.00") for i in range(3)]
    text = cause(run(rows)[0], P2, O1)
    assert "more SKUs" not in text and "RT-SKU-2" in text
    text4 = cause(run(rows + [refund("D3", "2026-07-10T10:00:00Z", O1, "RT-SKU-3", 1, "5.00")])[0], P2, O1)
    assert "; and 1 more SKUs" in text4


def test_a_sku_that_is_not_an_identifier_is_shown_as_its_16_hex_digest():
    import hashlib
    sku = "RT SKU <b>"
    digest = "sha256-" + hashlib.sha256(sku.encode()).hexdigest()[:16]
    text = cause(run([refund("D1", "2026-07-10T10:00:00Z", O1, sku, 1, "5.00")])[0], P2, O1)
    assert f"SKU {digest} (" in text and sku not in text


def test_a_date_that_is_not_iso_8601_makes_the_row_unreadable_never_a_crash():
    rows = [loss("L", "2026-07-01T10:00:00Z", "X1", 1), loss("L2", "the first of July", "X1", 1)]
    _, cov = run(rows)
    assert cov.reports["inventory_adjustments"].why == (
        "1 of 2 inventory adjustments rows could not be read (row 1: date is not ISO 8601)")


def test_a_row_dated_exactly_at_the_period_end_is_read():
    _, cov = run([loss("L", "2026-11-30T23:59:59Z", "X1", 1)])
    assert cov.reports["inventory_adjustments"].usable


def test_every_row_outside_the_period_is_counted():
    _, cov = run([loss("L1", "2026-12-01T00:00:00Z", "X1", 1), loss("L2", "2026-12-02T00:00:00Z", "X1", 1)])
    assert cov.reports["inventory_adjustments"].why.startswith("2 of 2 inventory adjustments rows could not be read")
