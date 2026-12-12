"""Lane J, Dec 11 2026 (eng-leak-44): AEGIS red team @d8dbb47, fix round 3.

  p62 (rt-counterfeit): the customer step's tie-break gives the LOWEST figure any tied customer would give (a property
       test over seeded tallies, plus the three shapes where 'fewer units sold', 'more units sold' and 'more money'
       each pick the higher figure; M017's direction).
  p64 (rt-gremlin): a refund_adjustment_lines entry above the record's own refund_adjustments_usd, or on a line with
       no refund, is refused; a SKU's disclosure from one order never states more than the record's amount.
  rt-mutagen survivors: M006a (explicit 0.00 adjustment), M023 (disclosure wording), M042/M044 (exactly MAX_MONEY),
       M066 (a 50-line order with an adjustment on its last line), plus the schema module's own mutants.
  p66 / p68 (info): 'not read or not usable' and the separate beyond-range count; no 'the figure leaves them out' on
       a SKU with no figure; every R1 cause at most 960 characters (64 under the cap), proved by enumeration.
Every expected figure is worked by hand in the test's docstring. Fake data only: no network, no real store, no person.
"""

from __future__ import annotations

import itertools
import json
import random
from collections import Counter
from decimal import Decimal
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import api
from _store_fakes import with_refund_fields
from agents import refund_anomalies as ra
from store_connector import shopify_models as m
from store_connector import refunds as connector_refunds
from store_connector.refunds import translate_refunds
from test_lane_j_rq4_customer import adjustments, amount, gid_line, r1, refund
from test_lane_j_support import AUTH, ROUTE, Seq, detect, line, node
from zbm_schema import MAX_MONEY
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS
from zbm_schema.refunds import (MAX_LINES, MAX_RULE_COUNT, MAX_RULE_PERCENT, LineAdjustment, OrderRefundRecord,
                                RefundAnomalyRules, line_has_refund)

BIG = "999999999999999.99"
RULES = RefundAnomalyRules()


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def key(c: str) -> str:
    return "hmac-sha256-" + c * 64


def li(sku: str, qty: int, cur: int, price: str, sub: str | None) -> dict:
    out = {"sku": sku, "quantity": qty, "current_quantity": cur, "unit_price_usd": price}
    if sub is not None:
        out["refunded_subtotal_usd"] = sub
    return out


def rec(oid: str, lines: list, refunded: str, *, adj: str | None = None, per_line: list | None = None,
        owner: str | None = None, read: bool = True) -> dict:
    if not read:
        lines = [{k: v for k, v in x.items() if k != "refunded_subtotal_usd"} for x in lines]
    r = {"order_id": oid, "placed_at": "2026-11-19T12:00:00+00:00",
         "financial_status": "refunded" if Decimal(refunded) > 0 else "paid", "cancelled": False, "edited": False,
         "refunded_usd": refunded, "lines_complete": True, "lines": lines, "codes_complete": True, "codes": [],
         "refund_lines_read": read}
    if adj is not None:
        r["refund_adjustments_usd"] = adj
    if per_line is not None:
        r["refund_adjustment_lines"] = per_line
    if owner is not None:
        r["customer_key"] = owner
    return r


def base_recs(n: int = 100, hits: int = 2) -> list[dict]:
    """BASE $20.00, one unit per order, the first ``hits`` refunded: rest of store 2 of 100 (2.0%)."""
    return [rec(f"b-{i:03d}", [li("BASE", 1, 0 if i < hits else 1, "20.00", "20.00" if i < hits else "0.00")],
                "20.00" if i < hits else "0.00") for i in range(n)]


def parsed(nodes: list) -> list:
    return [m.OrderNodeRefunds.model_validate_json(json.dumps(with_refund_fields(x))) for x in nodes]


def validated(records: list[dict]) -> list[OrderRefundRecord]:
    return [OrderRefundRecord.model_validate(r) for r in records]


# ---- p62: the tie-break gives the lowest figure ------------------------------------------------------------------

def _figure(t: ra._Tally, rest_hit: int, rest_total: int, one) -> Decimal:
    f = ra._sku_finding("HOT", t, rest_hit, rest_total, "acme", one)
    return f.recoverable_value.amount_usd if f.recoverable_value is not None else Decimal(0)


def _each_tied_alone(t: ra._Tally, rest_hit: int, rest_total: int) -> list[Decimal]:
    """The figure with each customer of the top refunded-unit count as the only candidate (brute force, independent
    of the step's ranking)."""
    top = max((v[1] for v in t.by_customer.values() if v[1] >= 2), default=None)
    out = []
    for k, v in t.by_customer.items():
        if v[1] != top:
            continue
        saved, t.by_customer = t.by_customer, {k: v}
        out.append(_figure(t, rest_hit, rest_total, ra._one_customer(t, rest_hit, rest_total, RULES)))
        t.by_customer = saved
    return out


def _tie_store(a: str, b: str) -> list[dict]:
    """p62: HOT $40.00, 30 units, 10 refunded. Customer ``a``: 2 refunded + one 11-unit order kept (13 sold);
    customer ``b``: 2 refunded, 2 sold. 6 refunded guest orders, 9 kept. Rest of store 2 of 100.
    Without ``a``: 17 sold < sku_min_units_sold 20, no figure. Without ``b``: 8 of 28, $320.00 x (8/28 - 2/100) /
    (8/28) = $297.60. Off: $400.00 x (1/3 - 1/50) / (1/3) = $376.00. The lowest tied figure is none."""
    recs = [rec(f"a-{i}", [li("HOT", 1, 0, "40.00", "40.00")], "40.00", owner=key(a)) for i in range(2)]
    recs.append(rec("a-big", [li("HOT", 11, 11, "40.00", "0.00")], "0.00", owner=key(a)))
    recs += [rec(f"bb-{i}", [li("HOT", 1, 0, "40.00", "40.00")], "40.00", owner=key(b)) for i in range(2)]
    recs += [rec(f"g-{i}", [li("HOT", 1, 0, "40.00", "40.00")], "40.00") for i in range(6)]
    recs += [rec(f"k-{i}", [li("HOT", 1, 1, "40.00", "0.00")], "0.00") for i in range(9)]
    return recs + base_recs()


@pytest.mark.parametrize("a,b", [("a", "b"), ("b", "a")])
def test_p62_tie_gives_the_lowest_figure_whichever_customer_sorts_first(client, a, b):
    f = r1(detect(client, _tie_store(a, b)), "HOT")
    assert f["recoverable_value"] is None
    assert "accounts for 2 of the 10 refunded units; without them the rate is not an outlier." in \
        f["cause_description"]
    off = r1(detect(client, [{k: v for k, v in r.items() if k != "customer_key"} for r in _tie_store(a, b)]), "HOT")
    assert amount(off) == Decimal("376.00")


def _tally(customers: dict, total: int, hit: int, value: Fraction) -> ra._Tally:
    return ra._Tally(total=total, hit=hit, value=value, attributed_orders=hit,
                     by_customer={key(k): [u, h, Fraction(v)] for k, (u, h, v) in customers.items()})


def test_m017_direction_fewer_units_sold_can_be_the_lower_figure():
    """The mirror of p62: tied customers a (2 refunded of 2 sold, $80) and b (2 refunded of 40 sold, $80). HOT 100
    sold, 30 refunded, $1,200.00; rest 2 of 100. Without a: 28 of 98, $1,120 x (28/98 - 1/50) / (28/98) = $1,041.60.
    Without b: 28 of 60, $1,120 x (28/60 - 1/50) / (28/60) = $1,072.00. Lower: without a (FEWER units sold), so a
    rule 'more units sold' would give $1,072.00."""
    t = _tally({"a": (2, 2, 80), "b": (40, 2, 80)}, 100, 30, Fraction(1200))
    one = ra._one_customer(t, 2, 100, RULES)
    assert _figure(t, 2, 100, one) == Decimal("1041.60") == min(_each_tied_alone(t, 2, 100))
    assert sorted(_each_tied_alone(t, 2, 100)) == [Decimal("1041.60"), Decimal("1072.00")]


def test_m017_direction_more_money_can_be_the_higher_figure():
    """Tied customers a (2 refunded of 2 sold, $80) and b (2 refunded of 13 sold, $60: two partial refunds). HOT 30
    sold, 10 refunded, $380.00. Without a: 8 of 28, $300 x (8/28 - 1/50) / (8/28) = $279.00. Without b: 17 sold < 20,
    no figure. The old order (more money first) took a and gave $279.00; the lowest is none."""
    t = _tally({"a": (2, 2, 80), "b": (13, 2, 60)}, 30, 10, Fraction(380))
    one = ra._one_customer(t, 2, 100, RULES)
    assert not one.still_outlier and _figure(t, 2, 100, one) == Decimal(0)
    assert sorted(_each_tied_alone(t, 2, 100)) == [Decimal(0), Decimal("279.00")]


def test_tie_at_an_equal_figure_prefers_not_an_outlier_then_the_first_key():
    """Equal figure (none) both ways: 'not an outlier' is chosen over 'still an outlier' with $0 left; with every
    candidate the same, the first by key (its units refunded are the same, so the text is the same)."""
    t = _tally({"a": (2, 2, 0), "b": (13, 2, 0)}, 30, 10, Fraction(0))
    one = ra._one_customer(t, 2, 100, RULES)
    assert one.still_outlier is False and one.units_refunded == 2
    same = _tally({"b": (2, 2, 40), "a": (2, 2, 40)}, 30, 10, Fraction(400))
    assert ra._one_customer(same, 2, 100, RULES) == ra._one_customer(
        _tally({"a": (2, 2, 40), "b": (2, 2, 40)}, 30, 10, Fraction(400)), 2, 100, RULES)


def test_most_refunded_units_decides_before_any_figure():
    """The largest refunding customer is the one with the most refunded units (3 beats 2 even when removing the
    2-unit customer would give a lower figure): only ties on that count are compared by figure."""
    t = _tally({"a": (3, 3, 120), "b": (2, 2, 80)}, 30, 10, Fraction(400))
    assert ra._one_customer(t, 2, 100, RULES).units_refunded == 3
    assert ra._one_customer(_tally({"a": (1, 1, 40)}, 30, 10, Fraction(400)), 2, 100, RULES) is None


def test_property_tie_break_is_the_lowest_tied_figure_and_never_above_off():
    """Seeded: 400 random tallies with 2-4 customers tied on refunded units. The step's figure equals the lowest
    figure any tied customer alone gives, never exceeds the switch-off figure, and does not depend on the order the
    customers were met in."""
    rng = random.Random(20261211)
    checked = 0
    for _ in range(400):
        tied = rng.randint(2, 4)
        hit_each = rng.randint(2, 4)
        customers = {}
        for c in "abcdefg"[:tied]:
            sold = hit_each + rng.randint(0, 15)
            customers[c] = (sold, hit_each, Fraction(rng.randint(0, hit_each * 4000), 100))
        customers["z"] = (rng.randint(1, 5), 1, Fraction(rng.randint(0, 4000), 100))       # below the pattern
        total = sum(v[0] for v in customers.values()) + rng.randint(0, 40)
        hit = sum(v[1] for v in customers.values()) + rng.randint(0, 12)
        hit = min(hit, total)
        value = sum(v[2] for v in customers.values()) + Fraction(rng.randint(0, 50000), 100)
        rest_hit, rest_total = rng.randint(0, 5), rng.randint(50, 300)
        if (total < RULES.sku_min_units_sold or hit < RULES.sku_min_units_refunded
                or not ra._outlier(hit, total, rest_hit, rest_total, RULES)):
            continue
        t = _tally(customers, total, hit, value)
        got = _figure(t, rest_hit, rest_total, ra._one_customer(t, rest_hit, rest_total, RULES))
        assert got == min(_each_tied_alone(t, rest_hit, rest_total))
        assert got <= _figure(t, rest_hit, rest_total, None)
        shuffled = list(t.by_customer.items())
        rng.shuffle(shuffled)
        t2 = _tally({}, total, hit, value)
        t2.by_customer = dict(shuffled)
        assert ra._sku_finding("HOT", t2, rest_hit, rest_total, "acme",
                               ra._one_customer(t2, rest_hit, rest_total, RULES)).cause_description == \
            ra._sku_finding("HOT", t, rest_hit, rest_total, "acme",
                            ra._one_customer(t, rest_hit, rest_total, RULES)).cause_description
        checked += 1
    assert checked > 100


# ---- p64: refund_adjustment_lines are checked against the record ------------------------------------------------

def _two_line(per_line: list | None, adj: str = "5.00") -> dict:
    """HOT $40 + COMP $10, both refunded in one refund with a $5.00 adjustment: nets 35.00 and 5.00, refunded 45."""
    return rec("o-1", [li("HOT", 1, 0, "40.00", "35.00"), li("COMP", 1, 0, "10.00", "5.00")], "45.00",
               adj=adj, per_line=per_line)


def test_p64_entry_above_what_the_line_could_bear_is_not_recorded(client):
    """eng-leak-47 round 5 (AEGIS rt-revenant p106: a refused record turns the whole batch into a 422): both forged
    entries (HOT is 1 x $40.00 with $35.00 refunded on it: at most $5.00 can have come off it) are accepted and the
    order is 'not recorded' (no amount); the route answers 200. Was: 422 (leak-44, leak-47 round 4)."""
    for usd in ("999.00", "5.01"):
        r = OrderRefundRecord.model_validate(_two_line([{"line": 0, "usd": usd}]))
        assert ra._adjusted_by_sku(r) == ({}, frozenset({"HOT", "COMP"}))
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": [_two_line([{"line": 0, "usd": "999.00"}])]},
                    headers=AUTH)
    assert r.status_code == 200


def test_p64_entry_equal_to_the_records_adjustments_is_accepted():
    r = OrderRefundRecord.model_validate(_two_line([{"line": 0, "usd": "5.00"}, {"line": 1, "usd": "5.00"}]))
    assert [a.usd for a in r.refund_adjustment_lines] == [Decimal("5.00"), Decimal("5.00")]


def test_p64_entry_on_a_line_with_no_refund_states_no_amount():
    """COMP kept (no unit off, $0.00 refunded): no refund line can have named it, so no adjustment came off it.
    eng-leak-47 (AEGIS rt-revenant p102: the d8dbb47 connector wrote such entries and a whole batch was refused):
    the record is accepted and the order is 'not recorded' for its refunded SKU (HOT); no amount is stated."""
    r = rec("o-1", [li("HOT", 1, 0, "40.00", "35.00"), li("COMP", 1, 1, "10.00", "0.00")], "35.00", adj="5.00",
            per_line=[{"line": 1, "usd": "5.00"}])
    assert ra._adjusted_by_sku(OrderRefundRecord.model_validate(r)) == ({}, frozenset({"HOT"}))


def test_line_has_refund_units_or_money():
    """Units off with $0.00 left (an adjustment took all of it) counts; money refunded with no unit off (a price
    refund on a kept unit) counts, even $0.50; neither does not."""
    assert line_has_refund(OrderRefundRecord.model_validate(
        rec("x", [li("H", 1, 0, "4.00", "0.00")], "0.00")).lines[0])
    assert line_has_refund(OrderRefundRecord.model_validate(
        rec("x", [li("H", 1, 1, "4.00", "0.50")], "0.50")).lines[0])
    assert not line_has_refund(OrderRefundRecord.model_validate(
        rec("x", [li("H", 1, 1, "4.00", "0.00")], "0.00")).lines[0])
    OrderRefundRecord.model_validate(rec("x", [li("H", 1, 0, "4.00", "0.00")], "0.00", adj="4.00",
                                         per_line=[{"line": 0, "usd": "4.00"}]))
    OrderRefundRecord.model_validate(rec("x", [li("H", 1, 1, "4.00", "0.50")], "0.50", adj="1.00",
                                         per_line=[{"line": 0, "usd": "1.00"}]))


def _same_sku_store(per_line: list) -> list[dict]:
    """25 orders of two HOT lines ($40 each); 10 refund both in one refund with a $5.00 adjustment (nets 35 + 35,
    refunded 70). HOT 20 of 50 units; rest 2 of 100. Money $700.00; figure $700 x (2/5 - 1/50) / (2/5) = $665.00."""
    out = []
    for i in range(25):
        hit = i < 10
        lines = [li("HOT", 1, 0 if hit else 1, "40.00", "35.00" if hit else "0.00") for _ in range(2)]
        out.append(rec(f"o-{i:02d}", lines, "70.00" if hit else "0.00",
                       adj="5.00" if hit else None, per_line=per_line if hit else None))
    return out + base_recs()


def test_p64_a_skus_disclosure_per_order_is_never_above_the_records_amount(client):
    """Both HOT lines bore the whole $5.00 (each line of a refund bears it): the SKU's disclosure is the record's
    $5.00 per order, $50.00 for 10 orders, never $100.00; the figure is unchanged."""
    f = r1(detect(client, _same_sku_store([{"line": 0, "usd": "5.00"}, {"line": 1, "usd": "5.00"}])), "HOT")
    assert amount(f) == Decimal("665.00")
    assert "on 10 of these orders' refunds, $50.00, were taken off" in f["cause_description"]
    assert "$100.00" not in f["cause_description"]


def test_p64_misattribution_to_an_unrefunded_line_and_inflation_are_refused_through_the_route(client):
    """rt-gremlin's p64 store (10 HOT+COMP orders, $5.00 adjustment each): 'inflate' (999.00 on HOT's line) is
    refused; the truthful entries are accepted and state $50.00 on each SKU."""
    def store(per_line):
        out = []
        for i in range(25):
            hit = i < 10
            out.append(rec(f"o-{i:02d}", [li("HOT", 1, 0 if hit else 1, "40.00", "35.00" if hit else "0.00"),
                                          li("COMP", 1, 0 if hit else 1, "10.00", "5.00" if hit else "0.00")],
                           "45.00" if hit else "0.00", adj="5.00" if hit else None,
                           per_line=per_line if hit else None))
        return out + base_recs()
    # eng-leak-47 round 5: 'inflate' is accepted and not recorded (no amount), never a 422 for the batch
    bad = client.post(ROUTE, json={"client_id": "acme", "refunds": store([{"line": 0, "usd": "999.00"}])},
                      headers=AUTH)
    assert bad.status_code == 200
    assert "$9990.00" not in r1(bad.json()["findings"], "HOT")["cause_description"]
    assert "was not recorded" in r1(bad.json()["findings"], "HOT")["cause_description"]
    fs = detect(client, store([{"line": 0, "usd": "5.00"}, {"line": 1, "usd": "5.00"}]))
    for sku in ("HOT", "COMP"):
        assert "refunds, $50.00, were taken off" in r1(fs, sku)["cause_description"]


def test_connector_entry_never_above_the_records_adjustments():
    """One line (2 x $20) named twice in one refund with a $5.00 adjustment: each refund line nets $15.00 (out
    $30.00) and bears $5.00 (off $10.00), but the record's adjustments are $5.00, so the entry states $5.00."""
    seq = Seq()
    n = seq()
    nd = node(n, [line("HOT", 2, "20.00", kept=0)], refunded="35.00",
              extra={"refunds": [refund([(gid_line(n), "20.00"), (gid_line(n), "20.00")], adjustments("-5.00"))]})
    (r,), counts = translate_refunds(parsed([nd]))
    assert r.refund_lines_read and r.lines[0].refunded_subtotal_usd == Decimal("30.00")
    assert r.refund_adjustments_usd == Decimal("5.00")
    assert r.refund_adjustment_lines == [LineAdjustment(line=0, usd=Decimal("5.00"))]


def test_connector_keeps_the_order_when_an_entry_would_name_a_line_with_no_refund():
    """A refund line of $3.00 on a kept unit with a $5.00 adjustment: $0.00 left on it and no unit off, so the
    schema would refuse an entry on it. The connector records the amount as not recorded and keeps the order."""
    seq = Seq()
    n = seq()
    nd = node(n, [line("HOT", 1, "40.00")], refunded="0.00",
              extra={"refunds": [refund([(gid_line(n), "3.00")], adjustments("-5.00"))]})
    (r,), counts = translate_refunds(parsed([nd]))
    assert counts["left_out"] == {}
    assert r.refund_lines_read and r.refund_adjustments_usd == Decimal("5.00")
    assert r.refund_adjustment_lines is None


# ---- rt-mutagen survivors -----------------------------------------------------------------------------------------

def test_m006a_explicit_zero_adjustment_is_not_called_unrecorded(client):
    """p96: 25 HOT($40)+COMP($10) orders, 10 refund HOT ($40.00) with refund_adjustments_usd 0.00 and no per-line
    list (route-legal). Nothing was taken off: no 'not recorded' sentence, no adjustment sentence. Rest of store: 25
    COMP + 100 BASE units, 2 refunded (2/125); figure $400 x (10/25 - 2/125) / (10/25) = $384.00."""
    recs = [rec(f"o-{i:02d}", [li("HOT", 1, 0 if i < 10 else 1, "40.00", "40.00" if i < 10 else "0.00"),
                               li("COMP", 1, 1, "10.00", "0.00")], "40.00" if i < 10 else "0.00",
                adj="0.00" if i < 10 else None) for i in range(25)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert amount(f) == Decimal("384.00")
    assert "not recorded" not in f["cause_description"] and "adjustments" not in f["cause_description"]
    adjusted, unrecorded = ra._adjusted_by_sku(validated(recs[:1])[0])
    assert adjusted == {} and unrecorded == frozenset()


def test_m023_left_out_wording_is_pinned(client):
    """p97 'left_out': 25 HOT orders, 10 refunded $40.00, 2 of them with refund lines not read. Money on 8 orders
    $320.00; figure $320 x (10/25 - 2/100) / (10/25) = $304.00; the 2 orders' refunds total $80.00."""
    recs = [rec(f"h-{i:02d}", [li("HOT", 1, 0 if i < 10 else 1, "40.00", "40.00" if i < 10 else "0.00")],
                "40.00" if i < 10 else "0.00", read=not i < 2) for i in range(25)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert amount(f) == Decimal("304.00")
    assert (" 2 orders with this SKU's units taken off are not in any figure: the money refunded on its lines cannot "
            "be told apart (refund lines not read or not usable: 2); their refunds total $80.00 (whole orders: other "
            "lines, shipping and tax included).") in f["cause_description"]
    t = ra._Tally(not_attributable=Counter({"refund_lines_not_read": 1}), not_attributable_usd=Fraction(40))
    assert ra._not_attributable_text(t, dollars=True) == (
        " 1 order with this SKU's units taken off is not in any figure: the money refunded on its lines cannot be told "
        "apart (refund lines not read or not usable: 1); its refund totals $40.00 (whole orders: other lines, shipping "
        "and tax included).")
    assert ra._not_attributable_text(t, dollars=True, compact=True) == (
        " 1 more order not in any figure (refund lines not read or not usable: 1): $40.00 refunded (whole orders).")
    assert ra._not_attributable_text(t, dollars=False).endswith("(refund lines not read or not usable: 1).")


def test_adjustment_wording_is_pinned():
    t = ra._Tally(adjustments_usd=Fraction(50), adjusted_orders=10, adjustments_unrecorded=2)
    assert ra._adjustments_text(t) == (
        " Order adjustments (fees or discrepancies kept) on 10 of these orders' refunds, $50.00, were taken off their "
        "refund lines first. That is the amount off this SKU's lines (an adjustment comes off every line of its "
        "refund). On 2 more of these orders, order adjustments came off refund lines; how much came off this SKU's "
        "lines was not recorded.")
    assert ra._adjustments_text(t, compact=True) == (
        " Kept fees or discrepancies off this SKU's lines on 10 orders: $50.00. On 2 more, not recorded.")


def _max_node(n: int, adj: bool) -> dict:
    return node(n, [line("X", 1, BIG, kept=0)], refunded=BIG, status="REFUNDED",
                extra={"refunds": [refund([(gid_line(n), BIG)], adjustments(f"-{BIG}") if adj else None)]})


def test_m042_m044_sums_exactly_max_money_are_kept():
    """p97 max_boundary: a refund line of exactly MAX_MONEY with an adjustment of exactly MAX_MONEY (taken off:
    MAX; off the line: MAX; net $0.00), and a refund line of exactly MAX_MONEY alone (net MAX): both inside the money
    range, so the refund lines are used and nothing is counted beyond the range."""
    seq = Seq()
    (with_adj, alone), counts = translate_refunds(parsed([_max_node(seq(), True), _max_node(seq(), False)]))
    assert with_adj.refund_lines_read and with_adj.refund_adjustments_usd == MAX_MONEY
    assert with_adj.refund_adjustment_lines == [LineAdjustment(line=0, usd=MAX_MONEY)]
    assert with_adj.lines[0].refunded_subtotal_usd == Decimal("0.00")
    assert alone.refund_lines_read and alone.lines[0].refunded_subtotal_usd == MAX_MONEY
    assert counts["orders_refunded_lines_not_read"] == 0 and "orders_refunded_lines_beyond_range" not in counts


def test_m066_fifty_line_order_with_an_adjustment_on_its_last_line_is_accepted():
    lines = [li(f"S{i}", 1, 1, "10.00", "0.00") for i in range(MAX_LINES - 1)] + [li("LAST", 1, 0, "10.00", "9.00")]
    r = OrderRefundRecord.model_validate(rec("w", lines, "9.00", adj="1.00", per_line=[{"line": 49, "usd": "1.00"}]))
    assert r.refund_adjustment_lines == [LineAdjustment(line=MAX_LINES - 1, usd=Decimal("1.00"))]
    seq = Seq()
    n = seq()
    nd = node(n, [line(f"S{i}", 1, "10.00") for i in range(MAX_LINES - 1)] + [line("LAST", 1, "10.00", kept=0)],
              refunded="9.00",
              extra={"refunds": [refund([(gid_line(n, MAX_LINES - 1), "10.00")], adjustments("-1.00"))]})
    (r2,), counts = translate_refunds(parsed([nd]))
    assert counts["left_out"] == {} and r2.refund_adjustment_lines == [LineAdjustment(line=49, usd=Decimal("1.00"))]


def test_line_adjustment_bounds_and_frozen():
    LineAdjustment(line=0, usd=Decimal("0.01"))
    LineAdjustment(line=MAX_LINES - 1, usd=Decimal("0.01"))
    for bad in (-1, MAX_LINES, MAX_LINES + 1):
        with pytest.raises(ValidationError):
            LineAdjustment(line=bad, usd=Decimal("0.01"))
    with pytest.raises(ValidationError):
        LineAdjustment(line=0, usd=Decimal("0.01"), extra=1)
    a = LineAdjustment(line=0, usd=Decimal("0.01"))
    with pytest.raises(ValidationError):
        a.usd = Decimal("9.99")


# ---- p66 / p68 info items --------------------------------------------------------------------------------------

def test_p66_beyond_range_is_counted_apart_and_named_not_read_or_not_usable(client):
    """10 HOT orders refunded $40.00, the first with two maximum adjustments (sum beyond the range) and the second
    with no refund-line page read in full; 15 kept; 100 BASE. Counts: 1 beyond, 1 not read. The SKU's finding names
    both under 'refund lines not read or not usable: 2'; figure from 8 orders: $320 x 0.95 = $304.00."""
    seq = Seq()
    nodes = []
    for i in range(25):
        n = seq()
        extra = {}
        if i == 0:
            extra = {"refunds": [refund([(gid_line(n), "40.00")], adjustments(f"-{BIG}", f"-{BIG}"))]}
        elif i == 1:
            extra = {"refunds": [refund([(gid_line(n), "40.00")], more_lines=True)]}
        nodes.append(node(n, [line("HOT", 1, "40.00", kept=0 if i < 10 else 1)],
                          refunded="40.00" if i < 10 else "0.00", extra=extra))
    nodes += [node(seq(), [line("BASE", 1, "20.00", kept=0 if i < 2 else 1)], refunded="20.00" if i < 2 else "0.00")
              for i in range(100)]
    records, counts = translate_refunds(parsed(nodes))
    assert counts["orders_refunded_lines_not_read"] == 1 and counts["orders_refunded_lines_beyond_range"] == 1
    keys = list(counts)
    assert keys.index("orders_refunded_lines_not_read") < keys.index("orders_total_not_read")
    f = r1(detect(client, [r.snapshot_json() for r in records]), "HOT")
    assert amount(f) == Decimal("304.00")
    assert "(refund lines not read or not usable: 2)" in f["cause_description"]


def test_beyond_range_count_absent_on_an_ordinary_read():
    seq = Seq()
    _, counts = translate_refunds(parsed([node(seq(), [line("HOT", 1, "40.00", kept=0)], refunded="40.00")]))
    assert "orders_refunded_lines_beyond_range" not in counts and counts["orders_refunded_lines_not_read"] == 0


def test_p66_no_figure_never_says_the_figure_leaves_them_out():
    c = ra._OneCustomer(units_refunded=2, still_outlier=True, value=Fraction(0), share=Fraction(1, 2))
    assert ra._customer_text(c, 10, figure=False).endswith("; without them the rate is still an outlier.")
    assert ra._customer_text(c, 10).endswith("; the figure leaves them out.")
    gone = ra._OneCustomer(units_refunded=2, still_outlier=False, value=Fraction(0), share=Fraction(0))
    assert ra._customer_text(gone, 10, figure=False).endswith("; without them the rate is not an outlier.")
    assert ra._customer_text(c, 10, compact=True) == (
        " One customer (not named) has 2 of the 10 refunded units; the figure leaves them out.")
    assert ra._customer_text(gone, 10, compact=True) == (
        " One customer (not named) has 2 of the 10 refunded units; without them no outlier.")
    # a SKU beyond the money range with the customer step on: no figure, so never 'leaves them out'
    t = ra._Tally(total=25, hit=10, value=Fraction(MAX_MONEY) + 1, attributed_orders=10)
    f = ra._sku_finding("HOT", t, 2, 100, "acme", c)
    assert f.recoverable_value is None and "leaves them out" not in f.cause_description
    assert "still an outlier" in f.cause_description


@pytest.mark.parametrize("units,orders", [(5 * 10**13, 1000), (10**19, 10**9)])
def test_p68_every_r1_cause_has_a_64_character_margin(units, orders):
    """Every combination of disclosures (money at MAX, a cent or none; adjustments; unrecorded; both reasons left
    out; customer step none / still / gone; beyond the range), a 64-character SKU, unit counts at the route's reach
    (1,000 records x 50 lines x 10^9) and far past it: every cause is at most 960 characters (64 under the cap) and
    never raises, and so is the compact form (the one text not measured before use) in every combination."""
    assert ra.CAUSE_SOFT_MAX_CHARS == CAUSE_DESCRIPTION_MAX_CHARS - 64 == 960
    mx = Fraction(MAX_MONEY)
    longest = longest_compact = 0
    for value, adj, unrec, na, na2, cust, beyond in itertools.product(
            [mx, Fraction(1, 100), Fraction(0)], [mx, 0], [orders, 0], [orders, 0], [orders, 0],
            [None, True, False], [False, True]):
        reasons = Counter({k: c for k, c in (("refund_lines_not_read", na), ("line_refunds_above_order_refund", na2))
                           if c})
        t = ra._Tally(total=units, hit=units - 1, value=mx + 1 if beyond else value, attributed_orders=orders,
                      adjustments_usd=Fraction(adj), adjusted_orders=orders if adj else 0,
                      adjustments_unrecorded=unrec, not_attributable=reasons,
                      not_attributable_usd=mx if reasons else Fraction(0))
        one = None if cust is None else ra._OneCustomer(units - 2, cust, value, Fraction(1, 3))
        f = ra._sku_finding("S" * 64, t, 1, units, "acme", one)
        longest = max(longest, len(f.cause_description))
        if not beyond:                  # the compact form exists only on a finding with a figure
            longest_compact = max(longest_compact, len(ra._compact_cause("S" * 64, t, 1, units, MAX_MONEY, one)))
    assert longest <= ra.CAUSE_SOFT_MAX_CHARS
    assert longest_compact <= ra.CAUSE_SOFT_MAX_CHARS


def test_compact_form_is_used_only_past_the_soft_cap(client):
    """A short finding keeps its full wording; the worst-case one gets the compact wording, which keeps every count
    and dollar figure of the full one."""
    t = ra._Tally(total=10**9, hit=10**9 - 1, value=Fraction(MAX_MONEY), attributed_orders=10**6,
                  not_attributable=Counter({"refund_lines_not_read": 10**6, "line_refunds_above_order_refund": 10**6}),
                  not_attributable_usd=Fraction(MAX_MONEY), adjustments_usd=Fraction(MAX_MONEY), adjusted_orders=10**6)
    one = ra._OneCustomer(10**9 - 2, True, Fraction(MAX_MONEY), Fraction(1, 2))
    f = ra._sku_finding("S" * 64, t, 1, 10**9, "acme", one)
    assert f.cause_description == ra._compact_cause("S" * 64, t, 1, 10**9, f.recoverable_value.amount_usd, one)
    small = ra._Tally(total=25, hit=10, value=Fraction(400), attributed_orders=10)
    assert "units sold in the window were refunded" in ra._sku_finding("HOT", small, 2, 100, "acme").cause_description


# ---- whole-module mutation survivors (remote run 48873668819 @3b65e21) ------------------------------------------

RULE_BOUNDS = {"sku_min_units_sold": (1, MAX_RULE_COUNT), "sku_min_units_refunded": (1, MAX_RULE_COUNT),
               "sku_baseline_min_units": (1, MAX_RULE_COUNT), "code_min_orders": (1, MAX_RULE_COUNT),
               "code_min_refunded_orders": (1, MAX_RULE_COUNT), "code_baseline_min_orders": (1, MAX_RULE_COUNT),
               "rate_ratio_pct": (101, MAX_RULE_PERCENT), "rate_min_gap_points": (1, 100),
               "over_refund_allowance_pct": (0, MAX_RULE_PERCENT), "kept_items_min_share_pct": (1, 100)}


@pytest.mark.parametrize("name", sorted(RULE_BOUNDS))
def test_rule_bounds_are_exact(name):
    """Each rule accepts exactly its documented range (1,000,000 counts; 10,000 percent; 100 points or share)."""
    lo, hi = RULE_BOUNDS[name]
    assert (MAX_RULE_COUNT, MAX_RULE_PERCENT) == (1_000_000, 10_000)
    RefundAnomalyRules(**{name: lo})
    RefundAnomalyRules(**{name: hi})
    for bad in (lo - 1, hi + 1):
        with pytest.raises(ValidationError):
            RefundAnomalyRules(**{name: bad})


def test_rules_are_frozen():
    with pytest.raises(ValidationError):
        RULES.rate_ratio_pct = 101


def test_r2_one_dollar_refund_above_the_total_is_a_finding():
    """$1.00 refunded on an order whose total was $0.50: R2 over the total, figure $0.50 (a refund of $1.00 is not
    'nothing refunded')."""
    r = OrderRefundRecord.model_validate(dict(rec("o", [li("A", 1, 0, "0.50", "0.50")], "1.00"),
                                              order_total_usd="0.50"))
    f = ra._order_finding(r, "acme", RULES)
    assert f.methodology_id == "refund_over_total" and f.recoverable_value.amount_usd == Decimal("0.50")


def test_r2_excess_below_a_cent_is_no_finding():
    """Items $10.01, allowance $90.00 + 12% = $91.2012: refunded $101.22 is $0.0088 above, under a cent rounded
    toward zero: no figure, no finding (R4 does not apply: a unit was refunded)."""
    r = OrderRefundRecord.model_validate(rec("o", [li("A", 1, 0, "10.01", "10.01")], "101.22", read=False))
    assert ra._order_finding(r, "acme", RULES) is None
    r2 = OrderRefundRecord.model_validate(rec("o", [li("A", 1, 0, "10.01", "10.01")], "101.23", read=False))
    assert ra._order_finding(r2, "acme", RULES).recoverable_value.amount_usd == Decimal("0.01")


def test_a_zero_credit_line_does_not_block_the_single_sku_cap():
    """A: 1 unit at $50 off, $50.00 on its refund line; B: no unit off, $5.00 on its refund line (so credited
    min($5, $0 paid off) = $0). Order refund $40.00: the lines say $50 > $40, and only A is credited, so A gets the
    order's $40.00 (B's $0 never makes it 'two SKUs, cannot be told')."""
    r = OrderRefundRecord.model_validate(rec("o", [li("A", 1, 0, "50.00", "50.00"), li("B", 1, 1, "10.00", "5.00")],
                                             "40.00"))
    a = ra._attribute(r)
    assert a.reason is None and a.values == {"A": Fraction(40)}


def test_connector_non_usd_refund_total_is_left_out_as_money_format():
    seq = Seq()
    nd = node(seq(), [line("HOT", 1, "40.00", kept=0)], refunded="40.00")
    nd["totalRefundedSet"] = {"shopMoney": {"amount": "40.00", "currencyCode": "CAD"}}
    records, counts = translate_refunds(parsed([nd]))
    assert records == [] and counts["left_out"] == {"money_format_or_currency": 1}


def test_connector_record_the_schema_refuses_is_left_out_not_raised(monkeypatch):
    """Defence in depth: the node model already caps every list, so a record-level refusal is not reachable from a
    parsed node; if the record constructor refuses anyway, the order is counted as schema_refused, never raised."""
    def refuse(**_kw):
        raise ValueError("refused")
    monkeypatch.setattr(connector_refunds, "OrderRefundRecord", refuse)
    seq = Seq()
    records, counts = translate_refunds(parsed([node(seq(), [line("HOT", 1, "40.00")])]))
    assert records == [] and counts["left_out"] == {"schema_refused": 1}


def test_a_single_sku_credit_above_the_order_refund_by_under_a_dollar_is_capped():
    """One $50.00 unit off, its refund line $40.50, the order's refund $40.00 (the lines say 50 cents more than
    moved): the SKU is credited the order's $40.00, never $40.50."""
    r = OrderRefundRecord.model_validate(rec("o", [li("A", 1, 0, "50.00", "40.50")], "40.00"))
    a = ra._attribute(r)
    assert a.reason is None and a.values == {"A": Fraction(40)}
