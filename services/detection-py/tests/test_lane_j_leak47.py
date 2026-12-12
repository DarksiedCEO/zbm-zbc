"""Lane J, Dec 11 2026 (eng-leak-47): AEGIS red team @bd3bd3e, fix round 4. Rules first (falcon doctrine).

  rt-mutagen (changed lines d8dbb47..bd3bd3e, agent 0.700): behaviour tests for the told-apart survivors.
       M013 :484 (the customer step must use the customer with the MOST refunded units even when a smaller refunder
       sorts first: a property test with rt-counterfeit's p100 oracle, its generator widened to such customers),
       M003 :451 (the 5-refund boundary), M007 :462 (beyond the range with a qualifying customer: no figure, never
       MoneyRangeError), M032/M033/M034/M035/M037 (the compact cause, pinned whole), M039 :619 (a cause of exactly
       960 characters keeps its full wording), connector M051 :266 (unrefunded unread orders are not 'refunded,
       lines not read').
  rt-gremlin p101: refund_adjustment_lines entry + the line's refunded_subtotal_usd is at most quantity x
       unit_price_usd (422 at the route). The connector never writes a list that breaks it (it records 'not
       recorded' instead), so the bound cannot refuse a genuine record whatever Shopify's subtotals are.
  rt-revenant p102: records the d8dbb47 connector wrote (an entry above the record's adjustments; an entry on a line
       with no refund) are accepted and read exactly as the current connector would have written them.
  rt-revenant p67 (and a genuine-connector case found this round): a record with no per-line amounts states no
       adjustment amount, one line or several ('not recorded').
Every expected figure is worked by hand in the test's docstring. Fake data only: no network, no real store, no person.
"""

from __future__ import annotations

import json
import random
import re
from collections import Counter
from decimal import Decimal
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

import api
from agents import refund_anomalies as ra
from store_connector.refunds import translate_refunds
from test_lane_j_leak44 import base_recs, key, li, parsed, rec, validated
from test_lane_j_rq4_customer import adjustments, amount, gid_line, r1, refund
from test_lane_j_support import AUTH, ROUTE, Seq, detect, line, node
from zbm_schema import MAX_MONEY
from zbm_schema.refunds import OrderRefundRecord

BIG = "999999999999999.99"


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _one(oid: str, sku: str, qty: int, hit: int, price: str, owner: str | None = None,
         sub: str | None = None) -> dict:
    """One single-line order: ``qty`` units of ``sku`` at ``price``, ``hit`` of them refunded (in full unless
    ``sub``)."""
    sub = f"{Decimal(price) * hit:.2f}" if sub is None else sub
    return rec(oid, [li(sku, qty, qty - hit, price, sub)], sub, owner=owner)


def _hot(raw: list[dict]) -> dict | None:
    """The HOT finding of the store ``raw`` + 100 BASE orders (rest of store 2 of 100), through ra.detect."""
    fs = [f for f in ra.detect(validated(raw + base_recs()), client_id="acme")
          if f.methodology_id == "refund_sku_rate" and f.entity_id == "HOT"]
    return fs[0] if fs else None


def _fig(f) -> Decimal:
    return f.recoverable_value.amount_usd if f is not None and f.recoverable_value is not None else Decimal(0)


# ---- M013: the largest refunding customer, wherever it sorts ------------------------------------------------------

def test_m013_largest_refunder_sorted_after_a_smaller_one_is_the_one_left_out():
    """p105 'largest_after_smaller_key': customers a (3 refunded), b (2), c (5), sorted a < b < c; 25 guest orders,
    5 refunded. HOT 15 of 35 at $40 vs 2/100. Without c (the most refunded units): 10 of 30, share
    (1/3 - 1/50)/(1/3) = 47/50, money $600 - $200 = $400 -> $376.00. Without a (the M013 mutant's pick, the scan
    stopping at b): 12 of 32, share 142/150, $480 -> $454.40, a RAISED figure. Switch off: 15/35, share
    1 - (1/50)/(3/7) = 143/150 x $600 = $572.00."""
    raw = [_one(f"a-{i}", "HOT", 1, 1, "40.00", key("a")) for i in range(3)]
    raw += [_one(f"b-{i}", "HOT", 1, 1, "40.00", key("b")) for i in range(2)]
    raw += [_one(f"c-{i}", "HOT", 1, 1, "40.00", key("c")) for i in range(5)]
    raw += [_one(f"g-{i:02d}", "HOT", 1, 1 if i < 5 else 0, "40.00") for i in range(25)]
    f = _hot(raw)
    assert _fig(f) == Decimal("376.00")
    assert "accounts for 5 of the 15 refunded units" in f.cause_description
    assert _fig(_hot([{k: v for k, v in r.items() if k != "customer_key"} for r in raw])) == Decimal("572.00")


def _strip(raw: list[dict]) -> list[dict]:
    return [{k: v for k, v in r.items() if k != "customer_key"} for r in raw]


def _hot_order(oid: str, qty: int, k: int, price: str, rng: random.Random, owner: str | None) -> dict:
    """p100's order shape: some refunds partial, some exchanges ($0.00 refunded with units off)."""
    if k and rng.random() < 0.3:
        sub = f"{(Decimal(price) * k * rng.choice([25, 50, 75, 100]) / 100).quantize(Decimal('0.01'))}"
    elif k and rng.random() < 0.1:
        sub = "0.00"
    else:
        sub = f"{Decimal(price) * k:.2f}"
    return rec(oid, [li("HOT", qty, qty - k, price, sub)], sub, owner=owner)


def _store(rng: random.Random) -> tuple[list[dict], dict[str, int]]:
    """p100's generator, widened (rt-mutagen M013): besides the customers tied on the most refunded units (>= 2) it
    adds customers with 2 .. max-1 refunded units (each a pattern on its own, never the largest), and every customer
    gets a random hex key, so the smaller refunders sort before, between and after the largest ones."""
    raw: list[dict] = []
    refunded: dict[str, int] = {}
    keys = rng.sample("0123456789abcdef", 16)
    nt = rng.choice([1, 2, 2, 3])
    top = rng.choice([3, 4, 5, 8])
    plan = [top] * nt + [rng.randint(2, top - 1) for _ in range(rng.choice([1, 1, 2, 3]))] + \
        [rng.choice([0, 1]) for _ in range(rng.choice([0, 1, 2]))]
    i = 0
    for c, units in zip(keys, plan):
        refunded[c] = units
        left = units
        while left:
            k = min(left, rng.choice([1, 2, units]))
            raw.append(_hot_order(f"h-{i:04d}", k + rng.choice([0, 0, 1, 3]), k,
                                  rng.choice(["40.00", "15.00", "99.99", "7.31"]), rng, key(c)))
            i += 1
            left -= k
        if units == 0:
            raw.append(_hot_order(f"h-{i:04d}", 2, 0, "40.00", rng, key(c)))
            i += 1
        for _ in range(rng.choice([0, 0, 1, 2, 6])):           # sold-only orders of the same customer
            raw.append(_hot_order(f"h-{i:04d}", rng.choice([1, 2, 5]), 0, "40.00", rng, key(c)))
            i += 1
    for _ in range(rng.choice([5, 10, 20, 40])):                # guests
        k = 1 if rng.random() < rng.choice([0.1, 0.3, 0.6]) else 0
        raw.append(_hot_order(f"h-{i:04d}", rng.choice([1, 1, 2]), k, rng.choice(["40.00", "15.00"]), rng, None))
        i += 1
    return raw, refunded


def test_property_customer_step_figure_is_the_oracle_over_the_largest_refunders():
    """rt-counterfeit p100's oracle (it does not use _without or _figure_without): off = HOT's figure with every key
    stripped; for each customer C with the MOST refunded units of HOT (>= 2), f_C = HOT's figure with C's orders
    removed (C's orders hold only HOT lines, so the rest-of-store rate is unchanged); expected = min(off, min f_C).
    On 400 seeded stores the customer step equals it, is never above off and never above any f_C. The generator
    puts a smaller refunder before the largest one by key in most stores (counted: the M013 shape is exercised)."""
    rng = random.Random(4711)
    smaller_first = changes = 0
    for s in range(400):
        raw, refunded = _store(rng)
        most = max(refunded.values())
        top = sorted(c for c, u in refunded.items() if u == most)
        on, off = _fig(_hot(raw)), _fig(_hot(_strip(raw)))
        fc = {c: _fig(_hot(_strip([r for r in raw if r.get("customer_key") != key(c)]))) for c in top}
        expected = min([off, *fc.values()])
        assert on == expected and on <= off and all(on <= v for v in fc.values()), (s, on, off, fc)
        smaller = [c for c, u in refunded.items() if 2 <= u < most]
        if smaller and min(smaller) < min(top):
            smaller_first += 1
            pick = min(smaller)
            changes += _fig(_hot(_strip([r for r in raw if r.get("customer_key") != key(pick)]))) != expected
    assert smaller_first >= 150 and changes >= 50, (smaller_first, changes)


# ---- M003 / M007: the customer step's own boundaries ---------------------------------------------------------------

def test_m003_removal_leaving_exactly_the_minimum_refunded_units_keeps_the_figure():
    """Customer a: 3 orders, 2 refunded; 22 guest orders, 5 refunded. HOT 7 of 25 at $40 vs 2/100: off share 13/14 x
    $280 = $260.00. Without a: 5 of 22 refunded (exactly sku_min_units_refunded), still an outlier: share
    (5/22 - 1/50)/(5/22) = 228/250 x $200 = $182.40 (the M003 mutant '>' gives no figure)."""
    raw = [_one(f"k-{i}", "HOT", 1, 1 if i < 2 else 0, "40.00", key("a")) for i in range(3)]
    raw += [_one(f"g-{i:02d}", "HOT", 1, 1 if i < 5 else 0, "40.00") for i in range(22)]
    f = _hot(raw)
    assert _fig(f) == Decimal("182.40") and "the figure leaves them out" in f.cause_description


def test_removal_leaving_exactly_the_minimum_units_sold_keeps_the_figure():
    """Customer a: 5 orders, 2 refunded; 20 guest orders, 8 refunded. Without a: 8 of 20 (exactly sku_min_units_sold)
    -> share 0.95 x $320 = $304.00; off 10 of 25: 0.95 x $400 = $380.00."""
    raw = [_one(f"k-{i}", "HOT", 1, 1 if i < 2 else 0, "40.00", key("a")) for i in range(5)]
    raw += [_one(f"g-{i:02d}", "HOT", 1, 1 if i < 8 else 0, "40.00") for i in range(20)]
    assert _fig(_hot(raw)) == Decimal("304.00")


def test_m007_money_beyond_the_range_with_a_qualifying_customer_is_no_figure_not_an_error(client):
    """25 HOT orders at $200,000,000,000,000.00, 10 refunded (2 by customer a): the SKU's money ($2e15) is beyond the
    range. No figure, said so; the route answers 200 (the M007 mutant raises MoneyRangeError in _figure_without)."""
    p = "200000000000000.00"
    raw = [_one(f"k-{i}", "HOT", 1, 1, p, key("a")) for i in range(2)]
    raw += [_one(f"g-{i:02d}", "HOT", 1, 1 if i < 8 else 0, p) for i in range(23)]
    f = _hot(raw)
    assert f.recoverable_value is None and "beyond the money range" in f.cause_description
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": raw + base_recs()}, headers=AUTH)
    assert r.status_code == 200 and r1(r.json()["findings"], "HOT")["recoverable_value"] is None


def test_figure_without_is_zero_exactly_at_the_edges_of_the_money_range():
    """_figure_without: value 0 or beyond MAX_MONEY gives no figure; exactly MAX_MONEY gives one."""
    mx = Fraction(MAX_MONEY)
    assert ra._figure_without(ra._OneCustomer(2, True, Fraction(0), Fraction(1, 2))) == 0
    assert ra._figure_without(ra._OneCustomer(2, True, mx + Fraction(1, 100), Fraction(1, 2))) == 0
    assert ra._figure_without(ra._OneCustomer(2, False, Fraction(400), Fraction(1, 2))) == 0
    assert ra._figure_without(ra._OneCustomer(2, True, mx, Fraction(1, 2))) == Decimal("500000000000000.00")


# ---- M032 M033 M034 M035 M037: the compact cause, pinned whole -----------------------------------------------------

def _compact_tally(orders: int, left_out: bool) -> tuple[ra._Tally, ra._OneCustomer]:
    t = ra._Tally(total=10**9, hit=10**9 - 1, value=Fraction(12345), attributed_orders=orders,
                  adjustments_usd=Fraction(55), adjusted_orders=10**6, adjustments_unrecorded=10**6)
    if left_out:
        t.not_attributable = Counter({"refund_lines_not_read": 10**6, "line_refunds_above_order_refund": 10**6})
        t.not_attributable_usd = Fraction(987654321)
    return t, ra._OneCustomer(10**9 - 2, True, Fraction(12000), Fraction(1, 2))


COMPACT = ("SKU " + "S" * 64 + ": 999999999 of 1000000000 units refunded (100.0%); rest of store 0.0% (1 of "
           "1000000000). Est. $6000.00 above the rest-of-store rate. Refunded on {orders}: at most $12345.00 (price "
           "paid).{left} Kept fees or discrepancies off this SKU's lines on 1000000 orders: $55.00. On 1000000 more, "
           "not recorded. One customer (not named) has 999999998 of the 999999999 refunded units; the figure leaves "
           "them out. Assumes the rest-of-store rate; the cause is not in the order data.")
LEFT = (" 2000000 more orders not in any figure (refund lines above the order's refund: 1000000; refund lines not "
        "read or not usable: 1000000): $987654321.00 refunded (whole orders).")


@pytest.mark.parametrize("orders,word,left_out", [(1, "1 order", True), (2, "2 orders", True),
                                                  (1, "1 order", False)])
def test_compact_cause_is_pinned_word_for_word(orders, word, left_out):
    """The compact cause (used only past 960 characters): every count, the price-paid bound, the left-out orders'
    refund dollars, the adjustments and the customer step, in their compact wording. Figure: $12,000 x 1/2 =
    $6,000.00 (below the switch-off $12,345 x ~1 = $12,345.00)."""
    t, one = _compact_tally(orders, left_out)
    f = ra._sku_finding("S" * 64, t, 1, 10**9, "acme", one)
    assert f.recoverable_value.amount_usd == Decimal("6000.00")
    assert f.cause_description == COMPACT.format(orders=word, left=LEFT if left_out else "")


# ---- M039: exactly 960 characters ----------------------------------------------------------------------------------

def _soft_cap_tally() -> ra._Tally:
    """10 of 25 refunded at $40.00 ($400.00, figure 0.95 x $400 = $380.00), 7 orders left out (refund lines not read,
    $21.00), $55.00 of adjustments on 4 orders: with a 14-character SKU the full cause is exactly 960 characters."""
    return ra._Tally(total=25, hit=10, value=Fraction(400), attributed_orders=10,
                     not_attributable=Counter({"refund_lines_not_read": 7}), not_attributable_usd=Fraction(21),
                     adjustments_usd=Fraction(55), adjusted_orders=4)


def test_m039_a_cause_of_exactly_960_characters_keeps_its_full_wording():
    """Decided: CAUSE_SOFT_MAX_CHARS is 'at most' (960 is allowed, 64 under the 1,024 cap), so a full cause of 960
    characters is used as it is; one of 961 gets the compact form."""
    f960 = ra._sku_finding("S" * 14, _soft_cap_tally(), 2, 100, "acme")
    assert len(f960.cause_description) == ra.CAUSE_SOFT_MAX_CHARS == 960
    assert "units sold in the window were refunded" in f960.cause_description
    f961 = ra._sku_finding("S" * 15, _soft_cap_tally(), 2, 100, "acme")
    assert f961.cause_description == ra._compact_cause("S" * 15, _soft_cap_tally(), 2, 100, Decimal("380.00"), None)
    assert f960.recoverable_value.amount_usd == f961.recoverable_value.amount_usd == Decimal("380.00")


# ---- M051 (connector): what counts as 'refunded, refund lines not read' ---------------------------------------------

def test_m051_unrefunded_orders_with_unread_lines_are_not_counted_as_refunded_lines_not_read():
    """Three $0.00 orders whose line page was cut (refund lines not read) and one $40.00 refunded order with its line
    page cut: only the refunded one is counted."""
    seq = Seq()
    nodes = [node(seq(), [line("HOT", 1, "40.00")], refunded="0.00") for _ in range(3)]
    nodes.append(node(seq(), [line("HOT", 1, "40.00", kept=0)], refunded="40.00"))
    for nd in nodes:
        nd["lineItems"]["pageInfo"]["hasNextPage"] = True
    recs, counts = translate_refunds(parsed(nodes))
    assert [r.refund_lines_read for r in recs] == [False] * 4
    assert counts["orders_refunded"] == 1 and counts["orders_refunded_lines_not_read"] == 1


# ---- p101: the per-line bound ------------------------------------------------------------------------------------

def _p101_store(adj: str | None, per_line: list | None) -> list[dict]:
    """rt-gremlin's p101 store: 25 HOT($40)+COMP($10) orders; 10 refund both in one refund (nets 35 + 5)."""
    out = []
    for i in range(25):
        hit = i < 10
        out.append(rec(f"o-{i:02d}", [li("HOT", 1, 0 if hit else 1, "40.00", "35.00" if hit else "0.00"),
                                      li("COMP", 1, 0 if hit else 1, "10.00", "5.00" if hit else "0.00")],
                       "40.00" if hit else "0.00", adj=adj if hit else None, per_line=per_line if hit else None))
    return out + base_recs()


@pytest.mark.parametrize("adj,usd", [("999.00", "999.00"), (BIG, BIG), ("5.00", "5.01"), ("999.00", "5.01")])
def test_p101_forged_pair_states_no_amount_and_the_store_is_answered(client, adj, usd):
    """A forged entry (with or without a forged record total) above what the line could have borne: HOT's line is
    1 x $40.00 with $35.00 refunded on it, so at most $5.00 can have come off it. Round 5 (rt-revenant p106): never a
    422 for the batch; the order is 'not recorded' (no amount, never $9,990.00) and every figure is the honest
    store's (HOT $266.00, COMP $38.00). This closes the p101 repro only; p107 (a lifted price) is its own test."""
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": _p101_store(adj, [{"line": 0, "usd": usd}])},
                    headers=AUTH)
    assert r.status_code == 200
    hot = r1(r.json()["findings"], "HOT")
    assert amount(hot) == Decimal("266.00") and amount(r1(r.json()["findings"], "COMP")) == Decimal("38.00")
    assert "were taken off" not in hot["cause_description"] and "was not recorded" in hot["cause_description"]


def _adj_of(record: dict) -> tuple[dict, frozenset]:
    return ra._adjusted_by_sku(OrderRefundRecord.model_validate(record))


def test_p101_bound_is_inclusive_and_per_line():
    """$5.00 on HOT ($35.00 + $5.00 = 1 x $40.00) and $5.00 on COMP ($5.00 + $5.00 = 1 x $10.00): stated (each line at
    its value exactly); $5.01 on COMP: the order is 'not recorded'."""
    ok = _p101_store("5.00", [{"line": 0, "usd": "5.00"}, {"line": 1, "usd": "5.00"}])[0]
    assert _adj_of(ok) == ({"HOT": Fraction(5), "COMP": Fraction(5)}, frozenset())
    bad = _p101_store("5.00", [{"line": 0, "usd": "5.00"}, {"line": 1, "usd": "5.01"}])[0]
    assert _adj_of(bad) == ({}, frozenset({"HOT", "COMP"}))


def test_bound_uses_the_price_after_discounts():
    """rt-gremlin p107: the price the connector reads is the price after the line's discounts. 3 units at $10.00 with
    a $6.00 line discount ($24.00 paid), 2 refunded with $16.00 left on the line: at most $8.00 can have come off it,
    so $8.00 is stated and $8.01 makes the order 'not recorded' (the pre-discount $30.00 would have allowed $14.00)."""
    def r(usd: str) -> dict:
        return rec("o", [dict(li("D", 3, 1, "10.00", "16.00"), line_discount_usd="6.00")], "16.00", adj="20.00",
                   per_line=[{"line": 0, "usd": usd}])
    assert _adj_of(r("8.00")) == ({"D": Fraction(8)}, frozenset())
    assert _adj_of(r("8.01")) == ({}, frozenset({"D"})) == _adj_of(r("14.00"))


def _p104_nodes(seq: Seq) -> dict[str, dict]:
    """rt-gremlin's p104 connector shapes (fake Shopify orders)."""
    def mk(lines, refunded, refunds):
        n = seq()
        return node(n, lines, refunded=refunded, extra={"refunds": refunds(n)})
    return {
        "one_refund_two_lines_fee": mk([line("HOT", 1, "40.00", kept=0), line("COMP", 1, "10.00", kept=0)], "45.00",
                                       lambda n: [refund([(gid_line(n, 0), "40.00"), (gid_line(n, 1), "10.00")],
                                                         adjustments("-5.00"))]),
        "one_refund_one_line_fee": mk([line("HOT", 1, "40.00", kept=0), line("COMP", 1, "10.00")], "35.00",
                                      lambda n: [refund([(gid_line(n, 0), "40.00")], adjustments("-5.00"))]),
        "two_refunds_each_fee": mk([line("HOT", 1, "40.00", kept=0), line("COMP", 1, "10.00", kept=0)], "40.00",
                                   lambda n: [refund([(gid_line(n, 0), "40.00")], adjustments("-5.00")),
                                              refund([(gid_line(n, 1), "10.00")], adjustments("-5.00"))]),
        "three_lines_one_fee": mk([line("A", 1, "20.00", kept=0), line("B", 1, "20.00", kept=0),
                                   line("C", 1, "20.00", kept=0)], "58.00",
                                  lambda n: [refund([(gid_line(n, i), "20.00") for i in range(3)],
                                                    adjustments("-2.00"))]),
        "fee_bigger_than_line": mk([line("HOT", 1, "40.00"), line("COMP", 1, "40.00", kept=0)], "38.00",
                                   lambda n: [refund([(gid_line(n, 0), "3.00"), (gid_line(n, 1), "40.00")],
                                                     adjustments("-5.00"))]),
        "line_named_twice": mk([line("HOT", 2, "20.00", kept=0)], "35.00",
                               lambda n: [refund([(gid_line(n), "20.00"), (gid_line(n), "20.00")],
                                                 adjustments("-5.00"))]),
    }


def test_p104_every_connector_shape_is_kept_with_its_per_line_amounts():
    """The connector writes each p104 shape, the schema accepts it, and the per-line amounts are the ones the
    adjustment floor let each line bear (unchanged from bd3bd3e)."""
    shapes = _p104_nodes(Seq())
    recs, counts = translate_refunds(parsed(list(shapes.values())))
    assert counts["left_out"] == {} and len(recs) == len(shapes)
    got = {name: None if r.refund_adjustment_lines is None
           else [(a.line, str(a.usd)) for a in r.refund_adjustment_lines] for name, r in zip(shapes, recs)}
    assert got == {"one_refund_two_lines_fee": [(0, "5.00"), (1, "5.00")], "one_refund_one_line_fee": [(0, "5.00")],
                   "two_refunds_each_fee": [(0, "5.00"), (1, "5.00")],
                   "three_lines_one_fee": [(0, "2.00"), (1, "2.00"), (2, "2.00")],
                   "fee_bigger_than_line": None, "line_named_twice": [(0, "5.00")]}


def _random_node(rng: random.Random, n: int) -> dict:
    """A random fake Shopify order with refunds: 1-5 lines, 0-3 refunds, each naming random lines (a line can be
    named twice), subtotals from $0.00 up to ABOVE the line's value (so the test does not depend on Shopify keeping
    a refund line within it), random adjustments from $0.00 to $60.00."""
    lines = []
    for _ in range(rng.randint(1, 5)):
        q = rng.randint(1, 4)
        lines.append(line(rng.choice(["HOT", "COMP", "X", ""]), q, rng.choice(["40.00", "10.00", "7.31", "0.50"]),
                          kept=rng.randint(0, q)))
    refunds = []
    for _ in range(rng.choice([0, 1, 1, 2, 3])):
        rl = []
        for _ in range(rng.randint(0, 3)):
            i = rng.randrange(len(lines))
            value = Decimal(lines[i]["originalUnitPriceSet"]["shopMoney"]["amount"]) * lines[i]["quantity"]
            rl.append((gid_line(n, i), f"{value * rng.choice([0, 25, 50, 100, 100, 150]) / 100:.2f}"))
        adj = [f"-{rng.choice([0, 1, 2, 5, 15, 60])}.00" for _ in range(rng.choice([0, 0, 1, 2]))]
        refunds.append(refund(rl, adjustments(*adj)))
    return node(n, lines, refunded=f"{rng.randint(0, 20000) / 100:.2f}", extra={"refunds": refunds})


def test_property_the_connector_never_writes_a_record_the_per_line_bound_refuses():
    """1,500 random orders through the connector: no order is refused by the schema (left_out empty), every
    recorded entry is within its line's value, and an order whose raw refund lines exceed a line's value is kept
    with its per-line amounts 'not recorded' (the generator makes some: counted)."""
    rng = random.Random(1101)
    seq = Seq()
    nodes = [_random_node(rng, seq()) for _ in range(1500)]
    recs, counts = translate_refunds(parsed(nodes))
    assert counts["left_out"] == {} and len(recs) == 1500
    recorded = unrecorded = 0
    for r in recs:
        if r.refund_adjustment_lines is not None:
            recorded += 1
            for a in r.refund_adjustment_lines:
                ln = r.lines[a.line]
                assert a.usd + ln.refunded_subtotal_usd <= ln.net_value_usd
        elif r.refund_adjustments_usd:
            unrecorded += 1
        OrderRefundRecord.model_validate(r.snapshot_json())          # the snapshot form round-trips
    assert recorded >= 150 and unrecorded >= 300, (recorded, unrecorded)       # seeded: 199 and 399


def test_connector_records_not_recorded_when_a_refund_line_exceeds_the_lines_value():
    """A refund line of $50.00 on a 1 x $40.00 line with a $5.00 adjustment (a subtotal above the line's value, which
    a Shopify docs check would have to rule out): $45.00 left on the line, $5.00 off, and $45.00 + $5.00 > $40.00.
    The connector keeps the order with the amount 'not recorded' instead of writing a record the schema refuses."""
    seq = Seq()
    n = seq()
    nd = node(n, [line("HOT", 1, "40.00", kept=0)], refunded="45.00",
              extra={"refunds": [refund([(gid_line(n), "50.00")], adjustments("-5.00"))]})
    (r,), counts = translate_refunds(parsed([nd]))
    assert counts["left_out"] == {} and r.refund_lines_read
    assert r.refund_adjustments_usd == Decimal("5.00") and r.refund_adjustment_lines is None
    assert ra._adjusted_by_sku(r) == ({}, frozenset({"HOT"}))


# ---- p102: records the d8dbb47 connector wrote ----------------------------------------------------------------------

# Verbatim (minus the per-record customer_key null) what d8dbb47's connector wrote for rt-revenant's two shapes.
OLD_RECORDS = [
    {"order_id": "shopify-order-5001", "placed_at": "2026-11-19T12:00:00Z", "financial_status": "partially_refunded",
     "cancelled": False, "edited": False, "refunded_usd": "35.00", "lines_complete": True,
     "lines": [{"sku": "HOT", "quantity": 2, "current_quantity": 0, "unit_price_usd": "20.00",
                "line_discount_usd": "0.00", "refunded_subtotal_usd": "30.00"}],
     "codes_complete": True, "codes": [], "refund_lines_read": True, "order_total_usd": "40.00",
     "refund_adjustments_usd": "5.00", "refund_adjustment_lines": [{"line": 0, "usd": "10.00"}]},
    {"order_id": "shopify-order-5002", "placed_at": "2026-11-19T12:00:00Z", "financial_status": "paid",
     "cancelled": False, "edited": False, "refunded_usd": "0.00", "lines_complete": True,
     "lines": [{"sku": "HOT", "quantity": 1, "current_quantity": 1, "unit_price_usd": "40.00",
                "line_discount_usd": "0.00", "refunded_subtotal_usd": "0.00"}],
     "codes_complete": True, "codes": [], "refund_lines_read": True, "order_total_usd": "40.00",
     "refund_adjustments_usd": "5.00", "refund_adjustment_lines": [{"line": 0, "usd": "3.00"}]},
]


def _p102_new_records() -> list[OrderRefundRecord]:
    """The same two Shopify shapes through THIS connector (orders 5001 and 5002)."""
    seq = Seq()
    n1 = seq()
    a = node(n1, [line("HOT", 2, "20.00", kept=0)], refunded="35.00",
             extra={"refunds": [refund([(gid_line(n1), "20.00"), (gid_line(n1), "20.00")], adjustments("-5.00"))]})
    n2 = seq()
    b = node(n2, [line("HOT", 1, "40.00")], refunded="0.00",
             extra={"refunds": [refund([(gid_line(n2), "3.00")], adjustments("-5.00"))]})
    recs, counts = translate_refunds(parsed([a, b]))
    assert counts["left_out"] == {}
    return recs


def test_p102_old_connector_records_are_accepted_and_read_as_this_connector_writes_them(client):
    """rt-revenant p102: the 25-order HOT store (10 refunded at $40) + 100 BASE + the two d8dbb47 records. 200 (was 422
    for the whole batch), and the findings are identical to the same store with this connector's records for the
    same Shopify data: the $10.00 entry on adjustments of $5.00 is read as $5.00 (the record's amount), and the
    entry on the kept, unrefunded line states nothing."""
    store = [_one(f"o-{i:02d}", "HOT", 1, 1 if i < 10 else 0, "40.00") for i in range(25)] + base_recs()
    r_old = client.post(ROUTE, json={"client_id": "acme", "refunds": store + OLD_RECORDS}, headers=AUTH)
    assert r_old.status_code == 200, r_old.text[:300]
    new = [x.snapshot_json() for x in _p102_new_records()]
    r_new = client.post(ROUTE, json={"client_id": "acme", "refunds": store + new}, headers=AUTH)
    assert r_new.status_code == 200
    def strip(fs: list[dict]) -> list[str]:
        return sorted(json.dumps({k: v for k, v in f.items() if k != "detected_at"}, sort_keys=True) for f in fs)
    assert strip(r_old.json()["findings"]) == strip(r_new.json()["findings"])
    hot = r1(r_old.json()["findings"], "HOT")
    assert "on 1 of these orders' refunds, $5.00, were taken off" in hot["cause_description"]
    assert "$10.00" not in hot["cause_description"] and "$8.00" not in hot["cause_description"]


def test_entry_on_a_line_with_no_refund_makes_the_order_not_recorded():
    """A record (d8dbb47 shape) naming COMP, which was kept with $0.00 refunded: which line bore the adjustment is
    then unknown, so the order's refunded SKUs are 'not recorded' and no amount is stated for any of them."""
    r = OrderRefundRecord.model_validate(rec("o-1", [li("HOT", 1, 0, "40.00", "35.00"),
                                                     li("COMP", 1, 1, "10.00", "0.00")],
                                             "35.00", adj="5.00", per_line=[{"line": 1, "usd": "5.00"}]))
    assert ra._adjusted_by_sku(r) == ({}, frozenset({"HOT"}))


def test_entry_above_the_records_adjustments_is_read_as_the_records_amount():
    r = OrderRefundRecord.model_validate(rec("o-1", [li("HOT", 2, 0, "20.00", "30.00")], "35.00", adj="5.00",
                                             per_line=[{"line": 0, "usd": "10.00"}]))
    assert ra._adjusted_by_sku(r) == ({"HOT": Fraction(5)}, frozenset())


# ---- p67 and the genuine single-line case: no per-line amounts, no amount stated -------------------------------------

def test_p67_legacy_single_line_record_states_no_adjustment_amount(client):
    """rt-revenant p67: 25 HOT orders, 1 x $50.00, 10 refunded with $40.00 on the line and refund_adjustments_usd
    $15.00, no per-line list (a 105e253 record). Shopify truth: $10.00 came off the line, not $15.00, and the record
    cannot tell. No amount is stated ('not recorded'); the figure is unchanged: 10/25 vs 2/100, 0.95 x $400 = $380."""
    raw = [rec(f"o-{i:02d}", [li("HOT", 1, 0 if i < 10 else 1, "50.00", "40.00" if i < 10 else "0.00")],
               "40.00" if i < 10 else "0.00", adj="15.00" if i < 10 else None) for i in range(25)]
    f = r1(detect(client, raw + base_recs()), "HOT")
    assert amount(f) == Decimal("380.00")
    assert ("On 10 more of these orders, order adjustments came off refund lines; how much came off this SKU's lines "
            "was not recorded.") in f["cause_description"]
    assert "$150.00" not in f["cause_description"] and "were taken off" not in f["cause_description"]


def test_genuine_single_line_order_without_per_line_amounts_states_nothing_for_it(client):
    """Found this round on bd3bd3e's own connector output: 10 orders with a $3.00 refund line on a kept unit and a
    $5.00 adjustment ($0.00 refunded, no unit off; the connector writes no per-line list). bd3bd3e stated '$50.00
    ... taken off their refund lines' on HOT. Now nothing is stated for them (no refunded line, so not even 'not
    recorded'), and HOT's figure is unchanged: 10 of 35 at $40 vs 2/100, share 0.93 x $400 = $372.00."""
    seq = Seq()
    nodes = []
    for i in range(25):
        n = seq()
        hit = i < 10
        nodes.append(node(n, [line("HOT", 1, "40.00", kept=0 if hit else 1)], refunded="40.00" if hit else "0.00",
                          extra={"refunds": [refund([(gid_line(n), "40.00")])]} if hit else {}))
    for _ in range(10):
        n = seq()
        nodes.append(node(n, [line("HOT", 1, "40.00")], refunded="0.00",
                          extra={"refunds": [refund([(gid_line(n), "3.00")], adjustments("-5.00"))]}))
    recs, _ = translate_refunds(parsed(nodes))
    assert sum(1 for r in recs if r.refund_adjustments_usd and r.refund_adjustment_lines is None) == 10
    f = r1(detect(client, [r.snapshot_json() for r in recs] + base_recs()), "HOT")
    assert amount(f) == Decimal("372.00")
    assert "adjustment" not in f["cause_description"].lower()


# ---- C8: no stated adjustment above what could have come off the SKU's lines ---------------------------------------

STATED = re.compile(r"on (\d+) of these orders' refunds, \$([0-9.]+), were taken off"
                    r"|lines on (\d+) orders: \$([0-9.]+)")


def test_property_stated_adjustments_never_exceed_what_the_lines_could_bear(client):
    """300 seeded stores of schema-legal records with forged adjustment fields (any record total, entries anywhere
    within the per-line bound, legacy records with no list): when the route answers 200, each SKU's stated
    adjustment amount is at most the sum, over its orders, of min(the record's adjustments, the money its own
    refunded lines could have borne: quantity x unit price - refunded subtotal, the order's refund total). Figures
    never depend on them: the same store with every adjustment field removed gives the same findings (methodology,
    entity, figure)."""
    rng = random.Random(6767)
    checked = figures_compared = 0
    for s in range(300):
        raw, bound = [], Counter()
        for i in range(30):
            lines = []
            for sku in rng.sample(["HOT", "COMP", "X"], rng.randint(1, 3)):
                q = rng.randint(1, 3)
                k = rng.randint(0, q) if rng.random() < 0.6 else 0
                price = rng.choice(["40.00", "10.00", "3.33"])
                sub = f"{Decimal(price) * k * rng.choice([0, 50, 100]) / 100:.2f}"
                lines.append(li(sku, q, q - k, price, sub))
            refunded = f"{sum(Decimal(x['refunded_subtotal_usd']) for x in lines):.2f}"
            adj = per_line = None
            if rng.random() < 0.6:
                adj = rng.choice(["0.01", "5.00", "40.00", "999.00", BIG])
                if rng.random() < 0.8:
                    per_line = []
                    for j, x in enumerate(lines):
                        room = Decimal(x["unit_price_usd"]) * x["quantity"] - Decimal(x["refunded_subtotal_usd"])
                        if room > 0 and rng.random() < 0.6:
                            usd = min(room, Decimal(rng.choice(["0.01", "5.00", BIG])))
                            per_line.append({"line": j, "usd": f"{usd:.2f}"})
                    per_line = per_line[:4]
            r = rec(f"o-{i:02d}", lines, refunded, adj=adj, per_line=per_line)
            raw.append(r)
            if adj is not None and per_line is not None:
                for sku in {x["sku"] for x in lines}:
                    room = sum(Decimal(x["unit_price_usd"]) * x["quantity"] - Decimal(x["refunded_subtotal_usd"])
                               for x in lines if x["sku"] == sku)
                    bound[sku] += min(Decimal(adj), room, Decimal(refunded))
        resp = client.post(ROUTE, json={"client_id": "acme", "refunds": raw + base_recs()}, headers=AUTH)
        assert resp.status_code == 200, (s, resp.text[:200])
        bare = [{k: v for k, v in r.items() if k not in ("refund_adjustments_usd", "refund_adjustment_lines")}
                for r in raw]
        plain = client.post(ROUTE, json={"client_id": "acme", "refunds": bare + base_recs()}, headers=AUTH)
        assert plain.status_code == 200, (s, plain.text[:200])

        def figures(rs):
            return sorted((f["methodology_id"], f["entity_id"], json.dumps(f.get("recoverable_value"), sort_keys=True))
                          for f in rs.json()["findings"])
        assert figures(resp) == figures(plain), s
        figures_compared += 1
        for f in resp.json()["findings"]:
            if f["methodology_id"] != "refund_sku_rate":
                continue
            for m in STATED.finditer(f["cause_description"]):
                usd = Decimal(m.group(2) or m.group(4))
                assert usd <= bound[f["entity_id"]], (s, f["entity_id"], usd, bound[f["entity_id"]])
                checked += 1
    assert checked >= 60, checked                                          # seeded: 75 (round 5 caps)
    assert figures_compared == 300, figures_compared


# ---- changed-line census survivors (remote run 48897748890 @a9baa17) ---------------------------------------------

def test_census_bound_counts_a_zero_refunded_subtotal_as_zero_not_minus_one():
    """Census survivor (`or 0` -> `or (-1)`: a $0.00 subtotal is falsy), now in the agent's per-line rule. A 1 x $10.00
    line with its unit off and $0.00 left on it (the order's $20.00 refund is elsewhere, so the refund-total cap does
    not hide the line rule: round-5 census survivor at _entry_within_line): an entry of $10.00 is stated, $10.01 is
    'not recorded' (the mutant would state up to $11.00)."""
    def r(usd: str) -> dict:
        return rec("o", [li("Z", 1, 0, "10.00", "0.00")], "20.00", adj="20.00", per_line=[{"line": 0, "usd": usd}])
    assert _adj_of(r("10.00")) == ({"Z": Fraction(10)}, frozenset())
    assert _adj_of(r("10.01")) == ({}, frozenset({"Z"}))


def test_census_a_figure_under_a_dollar_still_says_the_figure_leaves_the_customer_out():
    """Agent :582 survivor (`amount > 0` -> `> 1`). 10 of 25 refunded vs 2/100, $1.00 credited: share 0.95 -> $0.95.
    One customer with 2 of the 10, still an outlier, $0.95 without them: the finding carries $0.95 and says the
    figure leaves them out (never 'still an outlier', which is the no-figure wording)."""
    t = ra._Tally(total=25, hit=10, value=Fraction(1), attributed_orders=10)
    one = ra._OneCustomer(2, True, Fraction(1), Fraction(19, 20))
    f = ra._sku_finding("HOT", t, 2, 100, "acme", one)
    assert f.recoverable_value.amount_usd == Decimal("0.95")
    assert "accounts for 2 of the 10 refunded units; the figure leaves them out." in f.cause_description


# ---- round 5 (AEGIS @fdb03a6): p106 earlier-connector records, p107 price lift, the only remaining 422s ------------

# rt-revenant p106: what the bd3bd3e connector wrote (verbatim, minus customer_key null; the d8dbb47 connector wrote the
# same) for three Shopify shapes whose refund lines on one line sum above its value: a $50.00 refund line on a 1 x
# $40.00 line ($5.00 adjustment); the line named again in a second refund; 3 x $3.33 refunded as three $3.34 lines.
P106_RECORDS = [
 {
  "order_id": "shopify-order-5001",
  "placed_at": "2026-11-19T12:00:00Z",
  "financial_status": "refunded",
  "cancelled": False,
  "edited": False,
  "refunded_usd": "45.00",
  "lines_complete": True,
  "lines": [
   {
    "sku": "HOT",
    "quantity": 1,
    "current_quantity": 0,
    "unit_price_usd": "40.00",
    "line_discount_usd": "0.00",
    "refunded_subtotal_usd": "45.00"
   }
  ],
  "codes_complete": True,
  "codes": [],
  "refund_lines_read": True,
  "order_total_usd": "40.00",
  "refund_adjustments_usd": "5.00",
  "refund_adjustment_lines": [
   {
    "line": 0,
    "usd": "5.00"
   }
  ]
 },
 {
  "order_id": "shopify-order-5002",
  "placed_at": "2026-11-19T12:00:00Z",
  "financial_status": "refunded",
  "cancelled": False,
  "edited": False,
  "refunded_usd": "75.00",
  "lines_complete": True,
  "lines": [
   {
    "sku": "HOT",
    "quantity": 1,
    "current_quantity": 0,
    "unit_price_usd": "40.00",
    "line_discount_usd": "0.00",
    "refunded_subtotal_usd": "75.00"
   }
  ],
  "codes_complete": True,
  "codes": [],
  "refund_lines_read": True,
  "order_total_usd": "40.00",
  "refund_adjustments_usd": "5.00",
  "refund_adjustment_lines": [
   {
    "line": 0,
    "usd": "5.00"
   }
  ]
 },
 {
  "order_id": "shopify-order-5003",
  "placed_at": "2026-11-19T12:00:00Z",
  "financial_status": "partially_refunded",
  "cancelled": False,
  "edited": False,
  "refunded_usd": "9.02",
  "lines_complete": True,
  "lines": [
   {
    "sku": "HOT",
    "quantity": 3,
    "current_quantity": 0,
    "unit_price_usd": "3.33",
    "line_discount_usd": "0.00",
    "refunded_subtotal_usd": "9.02"
   }
  ],
  "codes_complete": True,
  "codes": [],
  "refund_lines_read": True,
  "order_total_usd": "9.99",
  "refund_adjustments_usd": "1.00",
  "refund_adjustment_lines": [
   {
    "line": 0,
    "usd": "1.00"
   }
  ]
 }
]


def _p106_nodes() -> list[dict]:
    """The same three Shopify shapes, for THIS connector (orders 5001-5003)."""
    seq = Seq()
    n1 = seq()
    s1 = node(n1, [line("HOT", 1, "40.00", kept=0)], refunded="45.00",
              extra={"refunds": [refund([(gid_line(n1), "50.00")], adjustments("-5.00"))]})
    n2 = seq()
    s2 = node(n2, [line("HOT", 1, "40.00", kept=0)], refunded="75.00",
              extra={"refunds": [refund([(gid_line(n2), "40.00")], adjustments("-5.00")),
                                 refund([(gid_line(n2), "40.00")], adjustments())]})
    n3 = seq()
    s3 = node(n3, [line("HOT", 3, "3.33", kept=0)], refunded="9.02",
              extra={"refunds": [refund([(gid_line(n3), "3.34")], adjustments("-1.00")),
                                 refund([(gid_line(n3), "3.34")], adjustments()),
                                 refund([(gid_line(n3), "3.34")], adjustments())]})
    return [s1, s2, s3]


def _findings_digest(client, records: list[dict]) -> tuple[int, list[str]]:
    store = [_one(f"o-{i:02d}", "HOT", 1, 1 if i < 10 else 0, "40.00") for i in range(25)] + base_recs()
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": store + records}, headers=AUTH)
    fs = r.json().get("findings", []) if r.status_code == 200 else []
    return r.status_code, sorted(json.dumps({k: v for k, v in f.items() if k != "detected_at"}, sort_keys=True)
                                 for f in fs)


def test_p106_earlier_connector_records_above_a_lines_value_are_read_as_this_connector_writes_them(client):
    """Each record alone and all three with the 125-order store: 200 (was a 422 for the whole batch), and findings
    byte-identical to the same Shopify data written by this connector (no per-line list: 'not recorded')."""
    recs, counts = translate_refunds(parsed(_p106_nodes()))
    assert counts["left_out"] == {} and [r.refund_adjustment_lines for r in recs] == [None, None, None]
    new = [r.snapshot_json() for r in recs]
    for old_part, new_part in [([x], [y]) for x, y in zip(P106_RECORDS, new)] + [(P106_RECORDS, new)]:
        st_old, d_old = _findings_digest(client, old_part)
        st_new, d_new = _findings_digest(client, new_part)
        assert st_old == st_new == 200 and d_old == d_new


def _p107_store(price: str, adj: str | None = None, usd: str | None = None) -> list[dict]:
    """rt-gremlin p107: the p101 store with the 10 hit orders' HOT unit price lifted (a field R1's figure does not
    use: credit = min(refunded subtotal, net price x units off), and the subtotal stays $35.00)."""
    out = []
    for i in range(25):
        hit = i < 10
        p = price if hit else "40.00"
        out.append(rec(f"o-{i:02d}", [li("HOT", 1, 0 if hit else 1, p, "35.00" if hit else "0.00"),
                                      li("COMP", 1, 0 if hit else 1, "10.00", "5.00" if hit else "0.00")],
                       "40.00" if hit else "0.00", adj=adj if hit else None,
                       per_line=[{"line": 0, "usd": usd}] if hit and usd else None))
    return out + base_recs()


@pytest.mark.parametrize("price,adj,usd,stated", [
    ("99999.00", "9999.00", "9999.00", None),                              # lift_9999: was $99,990.00 stated
    ("10000000000000.00", "9999999999965.00", "9999999999965.00", None),   # lift_trillion
    ("99999.00", "5.00", "9999.00", "$50.00"),                             # lift_entry_only: the record's $5.00 x 10
])
def test_p107_a_lifted_price_never_states_more_than_the_orders_refunds(client, price, adj, usd, stated):
    """Each hit order refunded $40.00 ($400.00 in all). The SKU's amount from one order is capped at that order's
    refund total: above it the order is 'not recorded'. Every finding equals the honest store's (same price $40.00,
    no adjustment fields), figures included."""
    def key(fs):
        return sorted((f["methodology_id"], f["entity_id"], (f.get("recoverable_value") or {}).get("amount_usd"))
                      for f in fs)
    ref = client.post(ROUTE, json={"client_id": "acme", "refunds": _p107_store("40.00")}, headers=AUTH).json()
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": _p107_store(price, adj, usd)}, headers=AUTH)
    assert r.status_code == 200 and key(r.json()["findings"]) == key(ref["findings"])
    text = r1(r.json()["findings"], "HOT")["cause_description"]
    if stated is None:
        assert "were taken off" not in text and "was not recorded" in text
    else:
        assert f"on 10 of these orders' refunds, {stated}, were taken off" in text


def test_statement_cap_uses_the_order_total_when_read():
    """A $40.00 line refunded with $35.00 left and a $5.00 adjustment: stated. The same record whose order total
    reads $4.99 (below the $5.00 kept): 'not recorded'. Exactly $5.00: stated."""
    def r(total: str | None) -> dict:
        x = rec("o", [li("H", 1, 0, "40.00", "35.00")], "35.00", adj="5.00", per_line=[{"line": 0, "usd": "5.00"}])
        if total is not None:
            x["order_total_usd"] = total
        return x
    assert _adj_of(r(None)) == ({"H": Fraction(5)}, frozenset()) == _adj_of(r("5.00"))
    assert _adj_of(r("4.99")) == ({}, frozenset({"H"}))


def test_statement_cap_uses_the_refund_total_and_a_fee_above_it_is_not_recorded():
    """The refund-total cap is not a truth bound: a $30.00 fee on a $40.00 refund line leaves $10.00 given back and
    $30.00 kept (the record says so truthfully). Such an order is 'not recorded' (no amount), never a clamped $10.00.
    Exactly at the refund total ($10.00 kept on $10.00 back): stated."""
    honest = rec("o", [li("H", 1, 0, "40.00", "10.00")], "10.00", adj="30.00", per_line=[{"line": 0, "usd": "30.00"}])
    assert _adj_of(honest) == ({}, frozenset({"H"}))
    edge = rec("o", [li("H", 1, 0, "40.00", "30.00")], "10.00", adj="10.00", per_line=[{"line": 0, "usd": "10.00"}])
    assert _adj_of(edge) == ({"H": Fraction(10)}, frozenset())


def _structural(kind: str) -> dict:
    r = rec("o", [li("H", 1, 0, "40.00", "35.00"), li("C", 1, 0, "10.00", "5.00")], "40.00", adj="5.00",
            per_line=[{"line": 0, "usd": "5.00"}, {"line": 1, "usd": "5.00"}])
    if kind == "list_without_adjustments":
        del r["refund_adjustments_usd"]
    elif kind == "adjustments_without_refund_lines_read":
        r = rec("o", [li("H", 1, 0, "40.00", None)], "40.00", adj="5.00", read=False)
    elif kind == "index_past_lines":
        r["refund_adjustment_lines"] = [{"line": 2, "usd": "5.00"}]
    elif kind == "indexes_not_ascending":
        r["refund_adjustment_lines"] = [{"line": 1, "usd": "5.00"}, {"line": 0, "usd": "5.00"}]
    elif kind == "index_twice":
        r["refund_adjustment_lines"] = [{"line": 0, "usd": "5.00"}, {"line": 0, "usd": "5.00"}]
    elif kind == "amount_zero":
        r["refund_adjustment_lines"] = [{"line": 0, "usd": "0.00"}]
    elif kind == "more_than_four":
        r["lines"] = [li(f"S{i}", 1, 0, "10.00", "5.00") for i in range(5)]
        r["refund_adjustment_lines"] = [{"line": i, "usd": "5.00"} for i in range(5)]
    return r


@pytest.mark.parametrize("kind", ["list_without_adjustments", "adjustments_without_refund_lines_read",
                                  "index_past_lines", "indexes_not_ascending", "index_twice", "amount_zero",
                                  "more_than_four"])
def test_the_only_422s_are_shapes_no_connector_version_wrote(client, kind):
    """Every connector version that wrote refund_adjustment_lines (f1a450d, d8dbb47, bd3bd3e, leak-47) wrote
    ascending distinct indexes of the order's lines, amounts above $0.00, at most 4 entries, only with
    refund_adjustments_usd, which needs refund_lines_read. A record outside that is refused (422); every value
    question is the agent's ('not recorded'), so no record any connector wrote turns the batch into a 422."""
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": [_structural(kind)]}, headers=AUTH)
    assert r.status_code == 422
    assert client.post(ROUTE, json={"client_id": "acme", "refunds": [_structural("valid")]},
                       headers=AUTH).status_code == 200


def test_census_a_refund_under_a_dollar_with_unread_lines_is_counted():
    """Round-5 census (connector `r.refunded_usd > 0` -> `> 1`, not run there: shard 9 failed): a $0.50 refunded
    order whose line page was cut is 'refunded, refund lines not read' like a $40.00 one."""
    seq = Seq()
    nodes = [node(seq(), [line("HOT", 1, "40.00", kept=0)], refunded="0.50"),
             node(seq(), [line("HOT", 1, "40.00")], refunded="0.00")]
    for nd in nodes:
        nd["lineItems"]["pageInfo"]["hasNextPage"] = True
    _recs, counts = translate_refunds(parsed(nodes))
    assert counts["orders_refunded"] == 1 and counts["orders_refunded_lines_not_read"] == 1


# ---- round 6: pin the connector's post-discount over-value rule (AEGIS rt-mutagen H07 @4859976) -------------------

def test_connector_over_value_rule_uses_the_price_after_discounts():
    """store_connector/refunds.py: an entry plus what stayed on its line must be within the line's value AFTER its
    discounts (net_value_usd), not the price before them (H07: `.net_value_usd` -> `.value_usd`). 3 x $10.00 with a
    $6.00 line discount ($24.00 paid); 2 units refunded with a $27.00 refund line and a $5.00 order adjustment: $22.00
    stayed on the line and $5.00 came off it; 22 + 5 = 27 > $24.00 (but <= $30.00 before the discount), so the
    connector writes no per-line list (not recorded) and keeps the record's total. A $3.00 adjustment (22 + 3 = 25,
    still > 24) is also not recorded; a $2.00 one on a $24.00 refund line (22 + 2 = 24) is written."""
    from _store_fakes import allocation

    def translate(refund_line: str, adj: str, refunded: str):
        seq = Seq()
        n = seq()
        ln = line("HOT", 3, "10.00", kept=1)
        ln["discountAllocations"] = [allocation(0, "6.00")]
        nd = node(n, [ln], refunded=refunded,
                  extra={"refunds": [refund([(gid_line(n), refund_line)], adjustments(f"-{adj}"))]})
        (r,), _ = translate_refunds(parsed([nd]))
        return r.snapshot_json()

    j = translate("27.00", "5.00", "22.00")
    assert j["refund_adjustments_usd"] == "5.00"
    assert j.get("refund_adjustment_lines") is None
    assert translate("25.00", "3.00", "22.00").get("refund_adjustment_lines") is None
    ok = translate("24.00", "2.00", "22.00")
    assert ok["refund_adjustment_lines"] == [{"line": 0, "usd": "2.00"}]
