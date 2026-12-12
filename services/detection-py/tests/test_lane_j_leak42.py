"""Lane J, Dec 11 2026 (eng-leak-42): AEGIS red team @105e253 (rt-mutagen p95, rt-gremlin p20, rt-counterfeit p61).

Pins the intended behaviour the surviving mutants could change, and the two Low fixes:
  p61: the RQ-4 disclosure on a SKU's finding states what order adjustments took off THAT SKU's lines (per line, the
       record's ``refund_adjustment_lines``), never the order's total; a SKU refunded in a refund with no adjustment
       is not told it had one. The switch-off methodology says adjustments are subtracted (approved RQ-4 consequence).
  p20: sums of adjustments / orders left out beyond the money range give that SKU no figure (said so), never a 422
       for the whole store; an order whose own sums are beyond the range has its refund lines marked unusable.
Every expected figure is worked by hand in the test's docstring. Fake data only: no network, no real store, no person.
"""

from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import api
from _store_fakes import money, with_refund_fields
from agents import refund_anomalies as ra
from request_limits import MIB
from store_connector import shopify_models as m
from store_connector.refunds import _usd_abs, translate_refunds
from store_connector.service import (CUSTOMER_MATCH_ENV, CUSTOMER_MATCH_KEY_ENV, REFUND_CHECKS_ENV,
                                     customer_match_key)
from test_lane_j_rq4_customer import (KEY, adjustments, amount, base, cust, gid_line, graphql_error, r1, refund,
                                      store)
from test_lane_j_support import AUTH, ROUTE, Seq, detect, line, node, sync_and_snapshot
from zbm_schema import MAX_MONEY
from zbm_schema.refunds import MAX_ADJUSTED_LINES, OrderRefundRecord

BIG = "999999999999999.99"


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def key(c: str) -> str:
    return "hmac-sha256-" + c * 64


def rec(oid: str, sku: str, *, hit: bool, price: str = "40.00", sub: str | None = None, adj: str | None = None,
        owner: str | None = None, qty: int = 1, extra_lines: list | None = None, read: bool = True,
        refunded: str | None = None, per_line: list | None = None) -> dict:
    """One record as the detect route takes it: ``qty`` units of ``sku``, all taken off when ``hit``."""
    sub = sub if sub is not None else ((str(Decimal(price) * qty) if hit else "0.00"))
    li = {"sku": sku, "quantity": qty, "current_quantity": 0 if hit else qty, "unit_price_usd": price}
    if read:
        li["refunded_subtotal_usd"] = sub
    r = {"order_id": oid, "placed_at": "2026-11-19T12:00:00+00:00",
         "financial_status": "refunded" if hit else "paid", "cancelled": False, "edited": False,
         "refunded_usd": refunded if refunded is not None else (sub if hit else "0.00"), "lines_complete": True,
         "lines": [li, *(extra_lines or [])], "codes_complete": True, "codes": [], "refund_lines_read": read}
    if adj is not None:
        r["refund_adjustments_usd"] = adj
    if per_line is not None:
        r["refund_adjustment_lines"] = per_line
    if owner is not None:
        r["customer_key"] = owner
    return r


def base_recs(n: int = 100, hits: int = 2) -> list[dict]:
    return [rec(f"b-{i:03d}", "BASE", hit=i < hits, price="20.00") for i in range(n)]


def parsed(nodes: list) -> list:
    return [m.OrderNodeRefunds.model_validate_json(json.dumps(with_refund_fields(x))) for x in nodes]


# ---- M041: an order adjustment that is not USD (or cannot be read) is never subtracted ----------------------------

def test_m041_adjustment_amount_gate():
    """``_usd_abs`` is the only door for an adjustment's money: USD whole cents only, absolute value; anything else
    None (a model built around the parser's pattern included: never an exception, never a guess)."""
    assert _usd_abs(m.MoneyV2(amount="-4.00", currencyCode="USD")) == Decimal("4.00")
    assert _usd_abs(m.MoneyV2(amount="4", currencyCode="USD")) == Decimal("4.00")
    assert _usd_abs(m.MoneyV2(amount="-4.00", currencyCode="CAD")) is None
    assert _usd_abs(m.MoneyV2(amount="4.001", currencyCode="USD")) is None
    assert _usd_abs(m.MoneyV2.model_construct(amount="four dollars", currencyCode="USD")) is None


@pytest.mark.parametrize("adj", [("CAD", ["-4.00"]), ("mixed", ["-1.00", "-4.00"])])
def test_m041_non_usd_adjustment_makes_the_orders_refund_lines_unusable(client, adj):
    """A refund line of $40.00 with a CAD 4.00 adjustment (alone, or beside a USD 1.00 one): nothing is taken off
    as if USD; the order's refund lines are not used (no money from it) and it is disclosed with its refund."""
    kind, amounts = adj
    nodes, seq = [], Seq()
    for i in range(25):
        n = seq()
        extra = {}
        if i < 10:
            adjs = {"pageInfo": {"hasNextPage": False},
                    "nodes": [{"amountSet": money(a, "CAD" if (kind == "CAD" or j == 1) else "USD")}
                              for j, a in enumerate(amounts)]}
            extra = {"refunds": [refund([(gid_line(n), "40.00")], adjs if i == 0 else None)]}
        nodes.append(node(n, [line("HOT", 1, "40.00", kept=0 if i < 10 else 1)],
                          refunded="40.00" if i < 10 else "0.00", extra=extra))
    records, counts = translate_refunds(parsed(nodes + base(seq)))
    first = records[0]
    assert first.order_id == "shopify-order-5001"
    assert first.refund_lines_read is False and first.refund_adjustments_usd is None
    assert first.refund_adjustment_lines is None and first.lines[0].refunded_subtotal_usd is None
    assert counts["orders_refunded_lines_not_read"] == 1 and counts["left_out"] == {}
    f = r1(detect(client, [r.snapshot_json() for r in records]), "HOT")
    # 9 orders at 40.00: 360 x 0.95 = 342.00; never 36.00 credited for the first (40 - "4.00")
    assert amount(f) == Decimal("342.00")
    assert "refund lines not read or not usable: 1" in f["cause_description"]
    assert "its refund totals $40.00" in f["cause_description"]
    assert "Order adjustments" not in f["cause_description"]


# ---- M063 / M065 / M066: refund form refused with customer matching on ----------------------------------------

def test_m065_refund_form_refused_with_customer_on_is_counted_not_crashed(client, tmp_path, monkeypatch):
    """Customer form ACCESS_DENIED, then the refund form ACCESS_DENIED: the sync answers (no IndexError), no record
    is kept, the counts say orders_checked 0, why the records were dropped, and why the keys were dropped (the
    customer form's own reason, which came first)."""
    seq = Seq()
    nodes = [node(seq(), [line("HOT", 1, "40.00", kept=0)], refunded="40.00", extra={"customer": cust(1)})]
    svc = store(tmp_path, monkeypatch, nodes, key=KEY,
                script=[None, graphql_error("ACCESS_DENIED"), graphql_error("ACCESS_DENIED")])
    snap = sync_and_snapshot(client)
    queries = [b["query"] for b in svc.fake.graphql_bodies]
    assert queries[1:4] == [m.ORDERS_QUERY_REFUNDS_CUSTOMER, m.ORDERS_QUERY_REFUNDS, m.ORDERS_QUERY]
    counts = snap["coverage"]["refunds"]
    assert counts["orders_checked"] == 0 and counts["records_dropped"] == "refund_fields_refused"
    assert counts["customer_match"] == {"keys_dropped": "customer_field_refused"}
    assert "refunds" not in snap and snap["coverage"]["agents"]["refund-anomalies-v1"]["covered"] is False


@pytest.mark.parametrize("customer_refused", [None, "customer_field_refused"])
def test_m066_keys_dropped_names_a_reason_whenever_records_are_dropped(customer_refused):
    """translate_refunds directly: the refund form refused (customer form still on, or refused first): keys_dropped
    is the customer form's reason when it has one, else the refund form's; never None, never a crash."""
    records, counts = translate_refunds([], refused="refund_query_too_costly",
                                        customer=(lambda gid: gid, customer_refused))
    assert records == []
    assert counts == {"orders_checked": 0, "records_dropped": "refund_query_too_costly",
                      "customer_match": {"keys_dropped": customer_refused or "refund_query_too_costly"}}
    assert translate_refunds([], refused="refund_fields_refused") == (
        [], {"orders_checked": 0, "records_dropped": "refund_fields_refused"})


# ---- M086: the customer-matching key's length boundary -----------------------------------------------------------

def test_m086_a_32_character_key_is_accepted_and_31_refused():
    env = {CUSTOMER_MATCH_ENV: "1", REFUND_CHECKS_ENV: "1"}
    assert customer_match_key({**env, CUSTOMER_MATCH_KEY_ENV: "k" * 31 + "x"}).reveal() == "k" * 31 + "x"
    with pytest.raises(ValueError):
        customer_match_key({**env, CUSTOMER_MATCH_KEY_ENV: "k" * 31})


# ---- M119 / M120: when the customer form is given up for cost --------------------------------------------------

def test_m119_m120_customer_form_is_kept_while_halving_and_dropped_only_at_one_order(client, tmp_path, monkeypatch):
    """MAX_COST_EXCEEDED at 10, 5 and 2 orders a page, then answered at 1: the customer form is kept (page size
    halves 10 -> 5 -> 2 -> 1), every record of a customer carries a key, and the refund form is never given up."""
    seq = Seq()
    nodes = [node(seq(), [line("HOT", 1, "40.00")], extra={"customer": cust(i) if i < 3 else None}) for i in range(4)]
    svc = store(tmp_path, monkeypatch, nodes, key=KEY, script=[None] + [graphql_error("MAX_COST_EXCEEDED")] * 3)
    snap = sync_and_snapshot(client)
    sent = svc.fake.graphql_bodies[1:]
    assert {b["query"] for b in sent} == {m.ORDERS_QUERY_REFUNDS_CUSTOMER}
    assert [b["variables"]["first"] for b in sent[:4]] == [10, 5, 2, 1]
    assert snap["coverage"]["refunds"]["customer_match"] == {"orders_with_customer": 3, "orders_without_customer": 1}
    assert sum(1 for r in snap["refunds"] if "customer_key" in r) == 3


# ---- M133 and the new per-line field: the schema's refusals ------------------------------------------------------

def test_m133_adjustments_without_refund_lines_read_are_refused(client):
    r = rec("o-1", "HOT", hit=True, read=False, refunded="40.00", adj="4.00")
    with pytest.raises(ValidationError, match="refund_adjustments_usd is given only with refund_lines_read"):
        OrderRefundRecord.model_validate(r)
    resp = client.post(ROUTE, json={"client_id": "acme", "refunds": [r]}, headers=AUTH)
    assert resp.status_code == 422


@pytest.mark.parametrize("per_line,adj,why", [
    ([{"line": 0, "usd": "4.00"}], None, "given only with refund_adjustments_usd"),
    ([{"line": 1, "usd": "4.00"}], "4.00", "distinct indexes"),
    ([{"line": 0, "usd": "4.00"}, {"line": 0, "usd": "1.00"}], "4.00", "distinct indexes"),
    ([{"line": 0, "usd": "0.00"}], "4.00", "above 0.00"),
])
def test_per_line_adjustments_are_checked(per_line, adj, why):
    r = rec("o-1", "HOT", hit=True, sub="36.00", refunded="36.00", adj=adj, per_line=per_line)
    with pytest.raises(ValidationError, match=why):
        OrderRefundRecord.model_validate(r)


def test_per_line_adjustments_are_bounded_and_the_route_stays_at_its_approved_limit():
    """The list holds at most MAX_ADJUSTED_LINES (4) lines: more would raise the detect route's body limit above the
    40 MiB approved on Dec 9."""
    assert MAX_ADJUSTED_LINES == 4
    assert api.ROUTE_BODY_LIMITS["/agents/refund-anomalies/detect"] == 40 * MIB
    lines = [{"sku": f"S{i}", "quantity": 1, "current_quantity": 0, "unit_price_usd": "10.00",
              "refunded_subtotal_usd": "9.00"} for i in range(5)]
    r = rec("o-1", "HOT", hit=True, extra_lines=lines, adj="1.00",
            per_line=[{"line": i, "usd": "1.00"} for i in range(5)])
    with pytest.raises(ValidationError):
        OrderRefundRecord.model_validate(r)


# ---- M006: an explicit 0.00 adjustment is not an adjustment -------------------------------------------------------

def test_m006_explicit_zero_adjustment_with_nothing_refunded_says_exchanges(client):
    """HOT at $0.00: 10 of 25 units taken off, nothing refunded, each record saying refund_adjustments_usd 0.00.
    No money: the text is the exchange/removal one, never 'after the order adjustments'."""
    recs = [rec(f"h-{i:02d}", "HOT", hit=i < 10, price="0.00", adj="0.00" if i < 10 else None) for i in range(25)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert f["recoverable_value"] is None
    assert "No money was refunded for these units (exchanges or removals)." in f["cause_description"]
    assert "order adjustments" not in f["cause_description"].lower()


def test_m006_explicit_zero_adjustment_with_money_is_not_disclosed(client):
    """HOT $40.00, 10 of 25 refunded in full with refund_adjustments_usd 0.00: 400 x 0.95 = 380.00, no adjustment
    sentence."""
    recs = [rec(f"h-{i:02d}", "HOT", hit=i < 10, adj="0.00" if i < 10 else None) for i in range(25)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert amount(f) == Decimal("380.00") and "adjustments" not in f["cause_description"]


# ---- M013 / M014 / M015 / M017 / M020 / M032: the same-customer step -------------------------------------------

def test_m013_m014_customers_with_one_refunded_unit_each_are_not_a_pattern(client):
    """Every HOT order has its own customer; each refunded one unit. No customer has two, so the step does not
    apply: the switch-off figure 380.00 and method, no 'One customer' sentence."""
    recs = [rec(f"h-{i:02d}", "HOT", hit=i < 10, owner="hmac-sha256-" + format(i, "064x")) for i in range(25)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert amount(f) == Decimal("380.00")
    assert "One customer" not in f["cause_description"] and f["methodology"] == ra.METHODOLOGY_SKU


def test_m015_tie_on_units_and_money_leaves_out_the_customer_with_fewer_units_sold(client):
    """A (key a...): 10 one-unit HOT orders, 2 returned ($80). B (key b...): 2 orders, both returned ($80). Guests:
    6 returned, 12 kept. HOT 10 of 30 vs 2/100: share 47/50, $400 -> 376.00. Tie on units (2) and money ($80):
    the lower figure is without B (fewer units sold): 8 of 28, share 93/100, $320 -> 297.60 (without A it would be
    8 of 20 -> 304.00, the first key's)."""
    recs = [rec(f"a-{i}", "HOT", hit=i < 2, owner=key("a")) for i in range(10)]
    recs += [rec(f"b-{i}", "HOT", hit=True, owner=key("b")) for i in range(2)]
    recs += [rec(f"g-{i:02d}", "HOT", hit=i < 6) for i in range(18)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert amount(f) == Decimal("297.60")
    assert "accounts for 2 of the 10 refunded units; the figure leaves them out." in f["cause_description"]


@pytest.mark.parametrize("rich", ["a", "b"])
def test_m017_tie_on_units_leaves_out_the_customer_with_more_money(client, rich):
    """Two customers each returned 2 one-unit HOT orders: one at $40.00 ($80), the other at $20.00 ($40); guests 6
    returned at $40 and 15 kept. HOT 10 of 25, $360 x 0.95 = 342.00. Without the $80 customer: 8 of 23, share
    377/400, $280 -> 263.90 (without the $40 one: $320 -> 301.60). Either key order."""
    poor = "b" if rich == "a" else "a"
    recs = [rec(f"r-{i}", "HOT", hit=True, owner=key(rich)) for i in range(2)]
    recs += [rec(f"p-{i}", "HOT", hit=True, price="20.00", owner=key(poor)) for i in range(2)]
    recs += [rec(f"g-{i:02d}", "HOT", hit=i < 6) for i in range(21)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert amount(f) == Decimal("263.90")


def test_m020_without_the_customer_volumes_alone_do_not_make_an_outlier(client):
    """HOT 60 units, 12 returned ($480): 20% vs 2%: outlier, 480 x 0.9 = 432.00 without matching. Customer C
    returned 7. Without C: 5 of 53 = 9.4%: volumes pass (53 >= 20, 5 >= 5) and the ratio (4.7x >= 3x), but the gap
    is 7.4 points (< 10): not an outlier, so no figure."""
    recs = [rec(f"c-{i}", "HOT", hit=True, owner=key("c")) for i in range(7)]
    recs += [rec(f"g-{i:02d}", "HOT", hit=i < 5) for i in range(53)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert f["recoverable_value"] is None
    assert "accounts for 7 of the 12 refunded units; without them the rate is not an outlier." in \
        f["cause_description"]


def test_m032_without_customer_money_of_a_dollar_or_less_still_gives_a_figure(client):
    """HOT at $0.10: 10 of 25 returned ($1.00): 1.00 x 0.95 = 0.95. Customer K returned 2. Without K: 8 of 23, share
    377/400, $0.80 -> 0.754 -> 0.75 (half-up; never above 0.80). min(0.95, 0.75) = 0.75."""
    recs = [rec(f"k-{i}", "HOT", hit=True, price="0.10", owner=key("d")) for i in range(2)]
    recs += [rec(f"g-{i:02d}", "HOT", hit=i < 8, price="0.10") for i in range(23)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert amount(f) == Decimal("0.75")


# ---- p61: the adjustment disclosure is per SKU, per line ----------------------------------------------------------

def _two_sku_store(seq: Seq, refunds_of, hot: str, comp: str, refunded: str) -> list:
    nodes = []
    for i in range(25):
        n = seq()
        hit = i < 10
        nodes.append(node(n, [line("HOT", 1, hot, kept=0 if hit else 1), line("COMP", 1, comp, kept=0 if hit else 1)],
                          refunded=refunded if hit else "0.00", extra={"refunds": refunds_of(n)} if hit else {}))
    return nodes + base(seq)


def test_p61_sku_in_a_refund_without_adjustment_is_not_told_it_had_one(client, tmp_path, monkeypatch):
    """(AEGIS D2) COMP $10 returned in refund 1 with a $15 adjustment; HOT $40 returned in refund 2 with none. HOT:
    10 of 25 vs 12/125 = 9.6%: share 0.76, $400 -> 304.00, no adjustment sentence. COMP: its $10 line floored at
    $0.00, so the adjustment took $10.00 off it per order ($100.00 for 10, never the $150.00 of adjustments): no
    money left, said so."""
    seq = Seq()
    nodes = _two_sku_store(seq, lambda n: [refund([(gid_line(n, 1), "10.00")], adjustments("-15.00")),
                                           refund([(gid_line(n, 0), "40.00")])], "40.00", "10.00", "40.00")
    store(tmp_path, monkeypatch, nodes)
    snap = sync_and_snapshot(client)
    hit = [r for r in snap["refunds"] if r["refunded_usd"] != "0.00" and r["lines"][0]["sku"] == "HOT"]
    assert all(r["refund_adjustments_usd"] == "15.00" for r in hit)
    assert all(r["refund_adjustment_lines"] == [{"line": 1, "usd": "10.00"}] for r in hit)
    fs = detect(client, snap["refunds"])
    hot, comp = r1(fs, "HOT"), r1(fs, "COMP")
    assert amount(hot) == Decimal("304.00")
    assert "adjustment" not in hot["cause_description"]
    assert comp["recoverable_value"] is None
    assert "After the order adjustments on their refunds" in comp["cause_description"]


def test_p61_two_lines_in_one_adjusted_refund_each_state_their_own_deduction(client, tmp_path, monkeypatch):
    """(AEGIS D1) One refund returns HOT $60 and COMP $60 with a $10 adjustment: each line bears all of it (50.00
    each; 100.00 of the 100.00 refunded). Each SKU: 10 of 25 vs 9.6%: 500 x 0.76 = 380.00, and its disclosure says
    $100.00 came off ITS lines (10 orders x $10), the amount the figure was built from."""
    seq = Seq()
    nodes = _two_sku_store(seq, lambda n: [refund([(gid_line(n, 0), "60.00"), (gid_line(n, 1), "60.00")],
                                                  adjustments("-10.00"))], "60.00", "60.00", "100.00")
    store(tmp_path, monkeypatch, nodes)
    fs = detect(client, sync_and_snapshot(client)["refunds"])
    for sku in ("HOT", "COMP"):
        f = r1(fs, sku)
        assert amount(f) == Decimal("380.00")
        assert ("Order adjustments (fees or discrepancies kept) on 10 of these orders' refunds, $100.00, were taken "
                "off their refund lines first. That is the amount off this SKU's lines") in f["cause_description"]


def test_p61_connector_records_what_each_line_actually_bore():
    """One order, three lines: refund 1 returns A ($30) and B ($5) with an $8 adjustment; refund 2 returns C ($20)
    with none. A bears 8.00 (22.00 left), B bears 5.00 (floored at 0.00), C bears nothing. The order's total
    adjustment stays 8.00."""
    nd = node(1, [line("A", 1, "30.00", kept=0), line("B", 1, "5.00", kept=0), line("C", 1, "20.00", kept=0)],
              refunded="47.00", extra={"refunds": [
                  refund([(gid_line(1, 0), "30.00"), (gid_line(1, 1), "5.00")], adjustments("-8.00")),
                  refund([(gid_line(1, 2), "20.00")])]})
    (r,), _ = translate_refunds(parsed([nd]))
    assert [li.refunded_subtotal_usd for li in r.lines] == [Decimal("22.00"), Decimal("0.00"), Decimal("20.00")]
    assert r.refund_adjustments_usd == Decimal("8.00")
    assert [(a.line, a.usd) for a in r.refund_adjustment_lines] == [(0, Decimal("8.00")), (1, Decimal("5.00"))]
    assert ra._adjusted_by_sku(r) == ({"A": Fraction(8), "B": Fraction(5)}, frozenset())


def test_p61_more_adjusted_lines_than_the_list_holds_are_not_recorded_and_said_so(client):
    """Five lines in one adjusted refund: the per-line list (4 at most) is not kept, so no SKU is given an amount;
    four lines: kept."""
    def order_with(k: int) -> dict:
        return node(1, [line(f"S{i}", 1, "10.00", kept=0) for i in range(k)], refunded=f"{10 * k - 1}.00",
                    extra={"refunds": [refund([(gid_line(1, i), "10.00") for i in range(k)], adjustments("-1.00"))]})
    (five,), _ = translate_refunds(parsed([order_with(5)]))
    assert five.refund_adjustments_usd == Decimal("1.00") and five.refund_adjustment_lines is None
    assert ra._adjusted_by_sku(five) == ({}, frozenset({"S0", "S1", "S2", "S3", "S4"}))
    (four,), _ = translate_refunds(parsed([order_with(4)]))
    assert [(a.line, a.usd) for a in four.refund_adjustment_lines] == [(i, Decimal("1.00")) for i in range(4)]


def test_p61_adjustment_that_took_nothing_off_any_line_is_recorded_as_none_taken(client):
    """A refund line of $0.00 (a goodwill-style line) with a $5.00 adjustment: the order's total says 5.00, the
    per-line list is empty (nothing came off any line), so no SKU is told of an adjustment."""
    nd = node(1, [line("HOT", 1, "40.00", kept=0)], refunded="35.00",
              extra={"refunds": [refund([(gid_line(1, 0), "0.00")], adjustments("-5.00")),
                                 refund([(gid_line(1, 0), "35.00")])]})
    (r,), _ = translate_refunds(parsed([nd]))
    assert r.refund_adjustments_usd == Decimal("5.00") and r.refund_adjustment_lines == []
    assert r.snapshot_json()["refund_adjustment_lines"] == []
    assert ra._adjusted_by_sku(r) == ({}, frozenset())


def test_p61_record_without_per_line_amounts_and_several_lines_states_no_amount(client):
    """A record with an order-level adjustment, two lines and no per-line list (as before the field): which line
    bore it is unknown, so HOT's finding says how many orders, and no amount. HOT 10 of 25 vs 2/125 (BASE and the
    kept Y lines): share 0.96, $400 -> 384.00."""
    y = {"sku": "Y", "quantity": 1, "current_quantity": 1, "unit_price_usd": "1.00", "refunded_subtotal_usd": "0.00"}
    recs = [rec(f"h-{i:02d}", "HOT", hit=i < 10, adj="1.00" if i < 10 else None, extra_lines=[y],
                refunded="41.00" if i < 10 else None) for i in range(25)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert amount(f) == Decimal("384.00")
    assert ("On 10 more of these orders, order adjustments came off refund lines; how much came off this SKU's lines "
            "was not recorded.") in f["cause_description"]
    assert "$1.00" not in f["cause_description"] and "$10.00" not in f["cause_description"]


def test_p61_unrecorded_adjustments_with_no_money_left_never_say_nothing_was_refunded(client):
    """As above but every HOT refund line is $0.00 after the adjustment: no figure, and the text names the
    adjustments as a possible reason, never 'no money was refunded'."""
    y = {"sku": "Y", "quantity": 1, "current_quantity": 1, "unit_price_usd": "1.00", "refunded_subtotal_usd": "0.00"}
    recs = [rec(f"h-{i:02d}", "HOT", hit=i < 10, sub="0.00", adj="40.00" if i < 10 else None, extra_lines=[y],
                refunded="40.00" if i < 10 else None) for i in range(25)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert f["recoverable_value"] is None
    assert "order adjustments taken off them; how much they took was not recorded" in f["cause_description"]
    assert "No money was refunded" not in f["cause_description"]


def test_p61_compact_wording_keeps_both_adjustment_disclosures_under_the_limit():
    t = ra._Tally(total=10**9, hit=10**9 - 1, value=Fraction(MAX_MONEY), attributed_orders=10**6,
                  not_attributable=Counter({"refund_lines_not_read": 10**6, "line_refunds_above_order_refund": 10**6}),
                  not_attributable_usd=Fraction(MAX_MONEY), adjustments_usd=Fraction(MAX_MONEY), adjusted_orders=10**6,
                  adjustments_unrecorded=10**6)
    f = ra._sku_finding("S" * 64, t, 1, 10**9, "acme", ra._OneCustomer(10**9 - 1, True, Fraction(MAX_MONEY),
                                                                      Fraction(1, 2)))
    assert len(f.cause_description) <= 1024 and f.recoverable_value is not None
    # compact wording changed in leak-44 (64-character margin under the cap); the same counts and dollars
    assert "Kept fees or discrepancies off this SKU's lines on 1000000 orders: $999999999999999.99." \
        in f.cause_description
    assert "On 1000000 more, not recorded." in f.cause_description


def test_p61_switch_off_methodology_says_adjustments_are_subtracted(client):
    """The R1 method text used with customer matching off states that the refunds' order adjustments are taken off
    the refund lines (RQ-4 does so in that mode too)."""
    assert "less the refunds' order adjustments" in ra.METHODOLOGY_SKU
    assert "order adjustments took it" in ra.METHODOLOGY_SKU_NO_FIGURE
    recs = [rec(f"h-{i:02d}", "HOT", hit=i < 10, sub="36.00" if i < 10 else None, adj="4.00" if i < 10 else None,
                refunded="40.00" if i < 10 else None) for i in range(25)]
    f = r1(detect(client, recs + base_recs()), "HOT")
    assert f["methodology"] == ra.METHODOLOGY_SKU and amount(f) == Decimal("342.00")   # 360 x 0.95


@pytest.mark.parametrize("on", [False, True])
def test_per_line_field_absent_without_adjustments(client, tmp_path, monkeypatch, on):
    """Switch off, or on with no adjustment in the store: no record carries refund_adjustment_lines (snapshot as
    before the field)."""
    seq = Seq()
    store(tmp_path, monkeypatch, [node(seq(), [line("HOT", 1, "40.00", kept=0)], refunded="40.00")] + base(seq, 5),
          refunds_on=on)
    snap = sync_and_snapshot(client)
    assert "refund_adjustment_lines" not in json.dumps(snap)


# ---- p20: sums beyond the money range degrade one SKU / one order, never the store -------------------------------

def test_p20_two_maximum_adjustments_on_one_sku_degrade_that_sku_not_the_store(client):
    """Two HOT orders each with a schema-legal adjustment of 999,999,999,999,999.99: their sum is beyond the money
    range. The route answers 200; HOT has no figure and says why; BASE's records still count.
    eng-leak-47: a record with no per-line list states no amount (AEGIS rt-revenant p67), so each of the two
    orders now carries its per-line entry (a 1 x $999,999,999,999,999.99 HOT line, all of it taken by the
    adjustment, $0.00 left: within the per-line bound); the assertions are unchanged."""
    # eng-leak-47 round 5: a SKU's amount from one order is at most the order's refund total (AEGIS p107), so the two
    # orders' refund totals are the maximum too (the adjustment kept and the money given back; no R2: below the
    # item value plus the allowance).
    recs = [rec(f"h-{i:02d}", "HOT", hit=i < 10, price=BIG if i < 2 else "40.00", sub="0.00" if i < 2 else None,
                adj=BIG if i < 2 else None, per_line=[{"line": 0, "usd": BIG}] if i < 2 else None,
                refunded=BIG if i < 2 else None)
            for i in range(25)]
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": recs + base_recs()}, headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    f = r1(r.json()["findings"], "HOT")
    assert f["recoverable_value"] is None and f["evidence_class"] == "UNKNOWN"
    assert "is beyond the money range, so it cannot be stated." in f["cause_description"]


def test_p20_orders_left_out_summing_beyond_the_range_degrade_that_sku(client):
    """Two HOT orders whose refund lines were not read, each with a refund of 999,999,999,999,999.99: the left-out
    sum cannot be stated. HOT: no figure, the left-out count and the reason; the route answers 200."""
    recs = [rec(f"h-{i:02d}", "HOT", hit=i < 10, read=i >= 2, refunded=BIG if i < 2 else None) for i in range(25)]
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": recs + base_recs()}, headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    f = r1(r.json()["findings"], "HOT")
    assert f["recoverable_value"] is None
    assert "refund lines not read or not usable: 2" in f["cause_description"]
    assert "beyond the money range" in f["cause_description"] and BIG not in f["cause_description"]


def test_p20_value_beyond_the_range_is_not_called_below_a_cent():
    t = ra._Tally(total=25, hit=10, value=Fraction(MAX_MONEY) + 1, attributed_orders=10)
    f = ra._sku_finding("HOT", t, 2, 100, "acme")
    assert f.recoverable_value is None
    assert "below one cent" not in f.cause_description and "beyond the money range" in f.cause_description


@pytest.mark.parametrize("shape", ["adjustments", "line_sums"])
def test_p20_order_sums_beyond_the_range_make_its_refund_lines_unusable_not_the_order_refused(shape):
    """One order: two maximum adjustments on one refund, or two maximum refund lines on one line. The sum cannot be
    held, so the order's refund lines are unusable (no money from it, disclosed), and the order is still counted
    (never left out as schema_refused)."""
    if shape == "adjustments":
        refunds = [refund([(gid_line(1), "40.00")], adjustments(f"-{BIG}", f"-{BIG}"))]
    else:
        refunds = [refund([(gid_line(1), BIG)]), refund([(gid_line(1), BIG)])]
    nd = node(1, [line("HOT", 1, "40.00", kept=0)], refunded="40.00", extra={"refunds": refunds})
    (r,), counts = translate_refunds(parsed([nd]))
    assert r.refund_lines_read is False and r.refund_adjustments_usd is None
    # leak-44 (AEGIS rt-counterfeit p66): read but beyond the range is counted apart from 'not read'
    assert counts["left_out"] == {} and counts["orders_refunded_lines_not_read"] == 0
    assert counts["orders_refunded_lines_beyond_range"] == 1
