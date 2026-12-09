"""Lane J tester (eng-leak-6): adversarial tests of the refund-anomaly check (refund-anomalies-v1).

Thresholds are the documented defaults (docs/rr/refund-anomalies.md): R1 SKU >= 20 units, >= 5 refunded, baseline
>= 50 units; R3 code >= 20 orders, >= 5 refunded, baseline >= 50 orders; outlier = rate >= 3x baseline AND >= 10
points above it, compared as exact fractions; R2 allowance $90 + 12% of item value (re-pinned by eng-leak-15 in
AEGIS fix round 1; was max($50, 20%)); R4 refund >= max($25, 50% of item value) with no unit refunded, UNKNOWN with
no figure since AEGIS fix round 1 (was OBSERVED). Every case goes through the real HTTP app (the detect route, or
the whole /stores path). Fake data only.
"""

from __future__ import annotations

import json
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
from agents import refund_anomalies
from test_lane_j_support import AUTH, ROUTE, Seq, detect, line, node, order_no, run, stable
from zbm_schema.money import MAX_MONEY
from zbm_schema.refunds import OrderRefundRecord, RefundAnomalyRules

_N = [0]


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def rec(lines: list[tuple[str, int, int, str]], *, refunded: str = "0.00", status: str | None = None,
        codes: list[str] | None = None, placed: str = "2026-11-10T10:00:00Z", cancelled: bool = False,
        edited: bool = False, oid: str | None = None) -> dict:
    """One refund record as the detect route takes it; lines are (sku, quantity, current_quantity, unit price).
    Dec 9 2026 (eng-leak-38, ADR 0020 amendment): each line also carries the refund line money Shopify records when
    its units taken off are refunded (their price; $0.00 when nothing was refunded), as the refund read gives it."""
    _N[0] += 1
    if status is None:
        status = "partially_refunded" if Decimal(refunded) > 0 else "paid"
    paid_back = Decimal(refunded) > 0
    return {"order_id": oid or f"shopify-order-{10_000 + _N[0]}", "placed_at": placed, "financial_status": status,
            "cancelled": cancelled, "edited": edited, "refunded_usd": refunded, "lines_complete": True,
            "lines": [{"sku": s, "quantity": q, "current_quantity": c, "unit_price_usd": p,
                       "refunded_subtotal_usd": str(Decimal(p) * (q - c)) if paid_back else "0.00"}
                      for s, q, c, p in lines],
            "codes_complete": True, "codes": list(codes or []), "refund_lines_read": True}


def units(sku: str, sold: int, refunded: int, price: str = "10.00") -> list[dict]:
    """``sold`` one-unit orders of ``sku``; the first ``refunded`` of them refunded with the unit returned."""
    return [rec([(sku, 1, 0 if i < refunded else 1, price)], refunded=price if i < refunded else "0.00",
                status="refunded" if i < refunded else "paid") for i in range(sold)]


def code_orders(code: str, n: int, refunded: int, sku: str = "CODE-SKU") -> list[dict]:
    """``n`` orders with ``code``; the first ``refunded`` carry a $3.00 refund and keep their unit."""
    return [rec([(sku, 1, 1, "100.00")], refunded="3.00" if i < refunded else "0.00", codes=[code])
            for i in range(n)]


def rules_of(findings: list[dict]) -> list[str]:
    return sorted(f["methodology_id"] for f in findings)


# ---- R1: minimum-volume guard and outlier boundaries ---------------------------------------------------------

@pytest.mark.parametrize("sold,refunded,base,flag", [
    (20, 5, 50, True),        # exactly at every minimum
    (19, 5, 50, False),       # one unit short of the SKU minimum (rate is higher, still not flagged)
    (20, 4, 50, False),       # one refund short
    (20, 5, 49, False),       # baseline one unit short
])
def test_sku_minimum_volume_guard_at_exactly_the_threshold(client, sold, refunded, base, flag):
    recs = units("HOT", sold, refunded) + units("BASE", base, 0)
    found = [f for f in detect(client, recs) if f["methodology_id"] == "refund_sku_rate"]
    assert bool(found) is flag, found


def test_sku_zero_refund_baseline_is_not_a_division_by_zero(client):
    recs = units("HOT", 20, 5, price="12.34") + units("BASE", 50, 0)
    (f,) = detect(client, recs)
    assert f["methodology_id"] == "refund_sku_rate"
    assert f["recoverable_value"]["amount_usd"] == "61.70"          # (rate - 0) / rate = 1: all 5 x $12.34


def test_sku_outlier_exact_boundary_is_inclusive_and_exact(client):
    """6/40 = 15% vs 3/60 = 5%: exactly 3x and exactly 10 points. In binary floats 0.15 - 0.05 < 0.10 and
    0.15 / 0.05 < 3, so a float comparison misses this; the doc says exact fractions and 'at least'."""
    hit = units("HOT", 40, 6) + units("BASE", 60, 3)
    assert rules_of(detect(client, hit)) == ["refund_sku_rate"]
    miss = units("HOT", 40, 6) + units("BASE", 59, 3)              # 3/59: under 3x and under 10 points
    assert detect(client, miss) == []


def test_every_order_refunded_and_single_sku_store_give_nothing(client):
    assert [f for f in detect(client, units("A", 30, 30) + units("B", 60, 60))
            if f["methodology_id"] == "refund_sku_rate"] == []
    assert detect(client, units("ONLY", 100, 40)) == []               # no other unit: no baseline


def test_one_huge_refund_vs_many_small(client):
    """R1 counts units, not dollars: one $5,000 return among 40 units is not a rate anomaly; 20 small returns of
    $5 among 40 are."""
    recs = units("HUGE", 39, 0) + [rec([("HUGE", 1, 0, "5000.00")], refunded="5000.00", status="refunded")]
    recs += units("SMALL", 40, 20, price="5.00") + units("BASE", 200, 4)
    found = detect(client, recs)
    assert [(f["methodology_id"], f["entity_id"]) for f in found] == [("refund_sku_rate", "SMALL")]
    assert Decimal(found[0]["recoverable_value"]["amount_usd"]) <= Decimal("100.00")   # never above $5 x 20


# ---- R3: discount-code concentration ---------------------------------------------------------------------------

@pytest.mark.parametrize("n,refunded,base,flag", [(20, 5, 50, True), (19, 5, 50, False), (20, 4, 50, False),
                                                  (20, 5, 49, False)])
def test_code_minimum_volume_guard_at_exactly_the_threshold(client, n, refunded, base, flag):
    recs = code_orders("SAVE", n, refunded) + [rec([("B", 1, 1, "10.00")]) for _ in range(base)]
    found = [f for f in detect(client, recs) if f["methodology_id"] == "refund_code_rate"]
    assert bool(found) is flag
    for f in found:
        assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None


def test_code_case_variants_are_one_code_and_counted_once_per_order(client):
    variants = ["Spring50", "SPRING50", "spring50", "sPrInG50"]
    recs = [rec([("C", 1, 1, "100.00")], refunded="3.00" if i < 5 else "0.00",
                codes=[variants[i % 4], variants[(i + 1) % 4]]) for i in range(20)]
    recs += [rec([("B", 1, 1, "10.00")]) for _ in range(50)]
    found = [f for f in detect(client, recs) if f["methodology_id"] == "refund_code_rate"]
    assert len(found) == 1
    assert found[0]["entity_id"] == "spring50"


def test_two_spellings_of_one_code_on_one_order_do_not_make_a_false_positive(client):
    """Only 4 of 20 orders with the code are refunded (under the 5-refund minimum); listing the code twice, in two
    spellings, on those 4 orders must not count them twice."""
    recs = [rec([("C", 1, 1, "100.00")], refunded="3.00" if i < 4 else "0.00",
                codes=["SAVE", "save"] if i < 4 else ["SAVE"]) for i in range(20)]
    recs += [rec([("B", 1, 1, "10.00")]) for _ in range(60)]
    assert [f for f in detect(client, recs) if f["methodology_id"] == "refund_code_rate"] == []


def test_code_on_every_order_has_no_baseline(client):
    assert detect(client, code_orders("ALL", 80, 40)) == []


# ---- R2: refund above item value -------------------------------------------------------------------------------

@pytest.mark.parametrize("price,refunded,figure", [
    ("30.00", "123.60", None),         # exactly item value + $90 + 12%: not above (re-pinned, AEGIS round 1)
    ("30.00", "123.61", "0.01"),
    ("1000.00", "1210.00", None),      # exactly item value + $90 + 12%
    ("1000.00", "1210.01", "0.01"),
    ("0.00", "90.00", None),           # free item, $90 refund: inside the allowance
])
def test_over_refund_allowance_edges(client, price, refunded, figure):
    found = detect(client, [rec([("X", 1, 0, price)], refunded=refunded, status="refunded")])
    if figure is None:
        assert found == []
    else:
        (f,) = found
        assert f["methodology_id"] == "refund_over_items" and f["recoverable_value"]["amount_usd"] == figure


def test_refund_far_larger_than_the_order_is_flagged_once(client):
    r = rec([("X", 2, 0, "10.00")], refunded="5000.00", status="refunded")
    (f,) = detect(client, [r])
    assert f["methodology_id"] == "refund_over_items" and f["entity_id"] == r["order_id"]
    assert f["recoverable_value"]["amount_usd"] == "4887.60"         # 5000 - 20 - (90 + 2.40), AEGIS round 1


def test_huge_amounts_never_500_and_stay_in_the_money_range(client):
    big = "999999999999999.99"
    recs = [rec([("X", 1, 0, "1.00")], refunded=big, status="refunded")]
    recs += [rec([("WHALE", 10**9, 10**9 - 1, "999999999999.99")], refunded="999999999999.99")
             for _ in range(20)]
    recs += units("BASE", 50, 0)
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": recs}, headers=AUTH)
    assert r.status_code in (200, 422), r.text
    if r.status_code == 200:
        for f in r.json()["findings"]:
            if f["recoverable_value"]:
                assert Decimal(f["recoverable_value"]["amount_usd"]) <= MAX_MONEY


# ---- R4: refund with no unit refunded --------------------------------------------------------------------------

@pytest.mark.parametrize("price,refunded,flag", [
    ("40.00", "7.99", False),          # a shipping refund on a $40 order
    ("50.00", "24.99", False),         # one cent under the $25 floor
    ("200.00", "99.99", False),        # one cent under half the item value
    ("200.00", "100.00", True),        # exactly half: flagged (at least)
    ("100.00", "202.00", True),        # exactly items + $90 + 12% allowance: not R2, so R4 still applies
])
def test_refund_with_no_unit_refunded_edges(client, price, refunded, flag):
    found = detect(client, [rec([("X", 1, 1, price)], refunded=refunded)])
    assert bool(found) is flag
    for f in found:      # re-pinned, AEGIS round 1 item 2: UNKNOWN, no figure (was OBSERVED, the refunded total)
        assert f["methodology_id"] == "refund_no_units" and f["evidence_class"] == "UNKNOWN"
        assert f["recoverable_value"] is None


def test_cancelled_and_edited_orders_are_not_called_kept_item_refunds(client):
    recs = [rec([("X", 1, 1, "100.00")], refunded="100.00", status="refunded", cancelled=True),
            rec([("X", 2, 1, "100.00")], refunded="0.00", edited=True)]
    assert detect(client, recs) == []


def test_units_removed_by_cancel_edit_or_void_are_not_refund_rate(client):
    """Cancelling, editing or voiding an order also lowers current_quantity; none of that is a refund pattern."""
    recs = units("BASE", 60, 0)
    recs += [rec([("HOT", 1, 0, "10.00")], refunded="10.00", status="refunded", cancelled=True) for _ in range(10)]
    recs += [rec([("HOT", 1, 0, "10.00")], edited=True) for _ in range(10)]
    recs += [rec([("HOT", 1, 0, "10.00")], status="voided") for _ in range(10)]
    recs += [rec([("HOT", 1, 1, "10.00")]) for _ in range(10)]
    assert detect(client, recs) == []


# ---- money and hostile bodies at the route ---------------------------------------------------------------------

@pytest.mark.parametrize("raw", ['"NaN"', '"Infinity"', '"-1.00"', '"12.345"', '1e400', 'NaN', '-5',
                                 '"1000000000000000.00"', '"1e3"', '0.1', '"0x10"', 'true', '[]'])
def test_hostile_refund_amounts_are_422_never_500(client, raw):
    body = json.dumps({"client_id": "acme", "refunds": [rec([("X", 1, 0, "10.00")], refunded="1.00")]})
    body = body.replace('"refunded_usd": "1.00"', f'"refunded_usd": {raw}')
    r = client.post(ROUTE, content=body, headers={**AUTH, "content-type": "application/json"})
    assert r.status_code == 422, (raw, r.status_code, r.text[:300])


def test_float_amount_that_is_exact_is_either_refused_or_read_exactly(client):
    body = {"client_id": "acme", "refunds": [rec([("X", 1, 0, "10.00")], refunded="1.00")]}
    body["refunds"][0]["refunded_usd"] = 5000.5
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code in (200, 422)
    if r.status_code == 200:
        (f,) = r.json()["findings"]
        assert f["recoverable_value"]["amount_usd"] == "4940.50"


@pytest.mark.parametrize("field,value", [("quantity", -1), ("current_quantity", 2), ("quantity", 1.5),
                                         ("unit_price_usd", "-10.00"), ("quantity", 10**10)])
def test_hostile_lines_are_422(client, field, value):
    r0 = rec([("X", 1, 0, "10.00")], refunded="10.00")
    r0["lines"][0][field] = value
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": [r0]}, headers=AUTH)
    assert r.status_code == 422, r.text[:300]


def test_batch_limit_and_duplicates(client):
    one = rec([("X", 1, 1, "10.00")])
    many = [rec([("X", 1, 1, "10.00")]) for _ in range(1000)]
    assert client.post(ROUTE, json={"client_id": "acme", "refunds": many}, headers=AUTH).status_code == 200
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": many + [one]}, headers=AUTH)
    assert r.status_code in (413, 422)
    conflicting = {**one, "refunded_usd": "9.00"}
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": [one, conflicting]}, headers=AUTH)
    assert r.status_code == 422


def test_an_exact_duplicate_record_does_not_change_any_rate(client):
    """A record sent twice must not count twice: here the duplicates would push HOT from 4/20 refunded (under the
    5-refund minimum) to 8/24."""
    hot = units("HOT", 20, 4)
    recs = hot + units("BASE", 50, 0)
    assert detect(client, recs) == []
    assert detect(client, recs + hot[:4]) == []


# ---- time zones, DST and re-runs -------------------------------------------------------------------------------

def _shift(stamp: str, offset_h: int) -> str:
    d = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return d.astimezone(timezone(timedelta(hours=offset_h))).isoformat()


def test_findings_do_not_depend_on_the_offset_a_time_is_written_in(client):
    """The same instants written in UTC, in Pacific daylight / standard time around the Nov 1 2026 fall-back, and
    in +05:30 / +14:00 give the same findings (the check has no clock window of its own)."""
    base = units("HOT", 20, 5) + units("BASE", 50, 0) + code_orders("SAVE", 20, 8)
    base += [rec([("X", 1, 1, "200.00")], refunded="150.00")]
    dst = ["2026-11-01T08:30:00Z", "2026-11-01T09:30:00Z", "2026-11-01T06:59:59Z", "2026-11-01T10:00:00Z"]
    for i, r in enumerate(base):
        r["placed_at"] = dst[i % len(dst)]
    want = stable(detect(client, base))
    assert len(want) == 3
    for off in (-7, -8, 5, 14):
        shifted = [{**r, "placed_at": _shift(r["placed_at"], off)} for r in base]
        if off == 5:
            shifted = [{**r, "placed_at": datetime.fromisoformat(r["placed_at"]).astimezone(
                timezone(timedelta(hours=5, minutes=30))).isoformat()} for r in base]
        assert stable(detect(client, shifted)) == want, off


def test_naive_time_is_refused(client):
    r0 = rec([("X", 1, 0, "10.00")], refunded="10.00", placed="2026-11-01T01:30:00")
    assert client.post(ROUTE, json={"client_id": "acme", "refunds": [r0]}, headers=AUTH).status_code == 422


# ---- the store path: currency, test orders, bad Shopify money --------------------------------------------------

def test_other_currencies_and_test_orders_never_reach_a_dollar_figure(client, tmp_path, monkeypatch):
    seq = Seq()
    nodes = []
    for _ in range(30):                                           # a SKU spike made only of test orders
        nodes.append(node(seq(), [line("TST", 1, "40.00", kept=0)], refunded="40.00", test=True))
    for _ in range(60):
        nodes.append(node(seq(), [line("BASE", 1, "40.00")]))
    eur_order = seq()
    nodes.append(node(eur_order, [line("X", 1, "10.00", kept=0, cur="EUR")], refunded="900.00",
                      extra={"currencyCode": "EUR"}))
    eur_refund = seq()                                            # a USD order whose refund is in EUR
    nodes.append(node(eur_refund, [line("X", 1, "10.00", kept=0)], refunded="900.00",
                      extra={"totalRefundedSet": {"shopMoney": {"amount": "900.00", "currencyCode": "EUR"}}}))
    eur_line = seq()                                              # a USD order with one EUR-priced line
    nodes.append(node(eur_line, [line("X", 1, "10.00", kept=0), line("Y", 1, "10.00", cur="EUR")],
                      refunded="900.00"))
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    assert findings == []
    left = snap["coverage"]["refunds"]["left_out"]
    assert left.get("test_order") == 30
    assert sum(left.values()) == 33
    ids = {r["order_id"] for r in snap["refunds"]}
    for n in (eur_order, eur_refund, eur_line):
        assert f"shopify-order-{5000 + n}" not in ids


@pytest.mark.parametrize("amount", ["-50.00", "12.345", "999999999999999.99"])
def test_bad_or_extreme_shopify_refund_amounts_never_break_the_read(client, tmp_path, monkeypatch, amount):
    seq = Seq()
    nodes = [node(seq(), [line("BASE", 1, "40.00")]) for _ in range(10)]
    odd = seq()
    nodes.append(node(odd, [line("X", 1, "10.00", kept=0)], refunded=amount, status="REFUNDED"))
    snap, findings = run(client, tmp_path, monkeypatch, nodes)
    for f in findings:
        assert order_no(f) == odd
        assert f["recoverable_value"] is None or Decimal(f["recoverable_value"]["amount_usd"]) <= MAX_MONEY
    if amount.startswith("-") or len(amount.split(".")[1]) > 2:
        assert findings == [] and f"shopify-order-{5000 + odd}" not in {r["order_id"] for r in snap["refunds"]}


# ---- scale ---------------------------------------------------------------------------------------------------

def test_100k_records_bounded_time_and_memory():
    """The agent itself (the route takes at most 1,000 records a request; the snapshot at most 1,000 orders) on
    100,000 records: a few seconds, linear memory. A quadratic baseline (re-summing the store per SKU or per code)
    would take minutes here."""
    recs = []
    for i in range(100_000):
        sku = f"SKU-{i % 5000}"
        refunded = i % 37 == 0
        recs.append(OrderRefundRecord.model_validate(rec(
            [(sku, 1, 0 if refunded else 1, "10.00")], refunded="10.00" if refunded else "0.00",
            codes=[f"CODE{i % 3000}"], oid=f"shopify-order-{i + 1}")))
    tracemalloc.start()
    t0 = time.perf_counter()
    out = refund_anomalies.detect(recs, client_id="acme", rules=RefundAnomalyRules())
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert elapsed < 30, elapsed
    assert peak < 200 * 1024 * 1024, peak
    assert isinstance(out, list)
