"""Lane J AEGIS fix round 4 (eng-leak-38, Dec 9 2026): per-line refund amounts and the order total.

Andre approved (voice, Dec 9 2026) the ADR 0020 amendment docs/adr/0020-amendment-2026-12-09-refund-lines-and-order-
total.md: with RR_STORE_REFUND_CHECKS_ENABLED=1 the orders are read with ORDERS_QUERY_REFUNDS (the order's
totalPriceSet and, per refund line, its line item id and subtotalSet), read-only, no new scope, no customer.

Regression tests for the AEGIS data round 3 evidence on cf1d924 (/home/claude/aegis/lane-j-cf1d924/aegis-data):
  P13 (High): R1 credited a SKU with other money on the same order whenever the order's whole refund landed in its
      price window: an exchange plus a shipping refund ($0.00 for HOT, $123.41 ESTIMATED), an exchange plus a goodwill
      credit, a restocking fee plus tax plus shipping (192 of 1,008 grid cases, $2,326.63 over-credit).
  P14: the strict round-3 rule hid 21.9% of the real R1 money on AEGIS's seeded fuzz ($357,952.22 of $1,638,141.59),
      disclosed only as counts.
  Q-J3 / RQ-2: a refund above the order total, measured by the builder on AEGIS's p2 / p10 grids (0 false flags of
      770 legitimate full refunds; all 540 real over-refunds found, $0.00 hidden).
Every test drives a real entrypoint (the detect route, or fake Shopify -> /stores/sync -> /stores/snapshot -> the
route). Fake data only: no network, no real store, no person. Expected figures are worked by hand in each test.
"""

from __future__ import annotations

import hashlib
import json
import random
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import httpx
import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import money
from store_connector import shopify_models as m
from store_connector.refunds import FIELDS_REFUSED_WHY
from test_lane_j_support import (AGENT, AUTH, CENT, ROUTE, Seq, detect, line, make_store, node, sync_and_snapshot)

PLACED = "2026-11-19T12:00:00+00:00"
# main 87e98a5 / Lane J base: the orders query the switch-off read sends (AEGIS p3 printed this digest for main)
MAIN_ORDERS_QUERY_SHA256 = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def rec(oid: str, lines: list[tuple], *, refunded: str, total: str | None = None, read: bool = True,
        status: str | None = None) -> dict:
    """A record as the refund read gives it. A line is (sku, quantity, current quantity, unit price, refund line
    subtotal); with ``read`` False no line carries its refund money."""
    if status is None:
        status = "partially_refunded" if Decimal(refunded) > 0 else "paid"
    out = []
    for sku, qty, cur, price, sub in lines:
        li = {"sku": sku, "quantity": qty, "current_quantity": cur, "unit_price_usd": price}
        if read:
            li["refunded_subtotal_usd"] = sub
        out.append(li)
    r = {"order_id": oid, "placed_at": PLACED, "financial_status": status, "cancelled": False, "edited": False,
         "refunded_usd": refunded, "lines_complete": True, "lines": out, "codes_complete": True, "codes": [],
         "refund_lines_read": read}
    if total is not None:
        r["order_total_usd"] = total
    return r


def base(n: int = 100, hits: int = 2, price: str = "20.00") -> list[dict]:
    return [rec(f"base-{i}", [("BASE", 1, 0 if i < hits else 1, price, price if i < hits else "0.00")],
                refunded=price if i < hits else "0.00") for i in range(n)]


def r1(findings: list[dict], sku: str) -> dict:
    (f,) = [f for f in findings if f["methodology_id"] == "refund_sku_rate" and f["entity_id"] == sku]
    return f


def amount(f: dict) -> Decimal | None:
    return Decimal(f["recoverable_value"]["amount_usd"]) if f["recoverable_value"] else None


def q(d: Decimal) -> Decimal:
    return d.quantize(CENT, ROUND_HALF_UP)


# ---- P13 (High): other money on the order is never the SKU's ---------------------------------------------------

def test_p13_e2e_exchange_plus_shipping_refund_gives_hot_no_money(client):
    """AEGIS P13 (b): HOT $12.99; 10 of 25 HOT orders exchanged ($0 for HOT) with a $13.99 shipping refund. Round 3
    said HOT ESTIMATED $123.41 on $0.00 of HOT money. The refund lines carry nothing for HOT, so: no figure, and the
    text says no money was refunded for these units."""
    recs = [rec(f"hot-{i}", [("HOT", 1, 0 if i < 10 else 1, "12.99", "0.00")], refunded="13.99" if i < 10 else "0.00")
            for i in range(25)] + base()
    f = r1(detect(client, recs), "HOT")
    assert f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None
    assert "No money was refunded for these units" in f["cause_description"] and "$" not in f["cause_description"]


@pytest.mark.parametrize("price", ["4.99", "12.99", "19.99", "49.99", "99.99", "199.99"])
@pytest.mark.parametrize("extra", ["4.99", "9.99", "14.99", "24.99"])
def test_p13_grid_exchange_plus_shipping_or_goodwill_credits_nothing(client, price, extra):
    """P13 grids EXCH+SHIP / EXCH+GOODWILL: whatever the other money, HOT's credited money is its refund lines' $0."""
    hot = [rec(f"h{i}", [("HOT", 1, 0 if i < 10 else 1, price, "0.00"), ("KEPT", 1, 1, "60.00", "0.00")],
               refunded=extra if i < 10 else "0.00") for i in range(25)]
    f = r1(detect(client, hot + base()), "HOT")
    assert f["recoverable_value"] is None, f["cause_description"]


@pytest.mark.parametrize("fee", ["0.10", "0.15", "0.20"])
@pytest.mark.parametrize("tax", ["0", "7.25", "9.5"])
@pytest.mark.parametrize("ship", ["4.99", "24.99"])
def test_p13_grid_restocking_fee_tax_and_shipping_credit_only_the_money_back(client, fee, tax, ship):
    """P13 grid FEE+TAX+SHIP: HOT $19.99 returned with a restocking fee; the refund line says the money back for the
    unit (P x (1 - fee), half-up), the order refund adds its tax and the shipping. Round 3 credited $19.99 in 192 of
    1,008 cases. Now HOT's money is exactly the refund lines': 10 x back, x share (10/25 vs 2/100: 0.95)."""
    P = Decimal("19.99")
    back = q(P * (1 - Decimal(fee)))
    refunded = back + q(back * Decimal(tax) / 100) + Decimal(ship)
    hot = [rec(f"h{i}", [("HOT", 1, 0 if i < 10 else 1, "19.99", str(back) if i < 10 else "0.00")],
               refunded=str(refunded) if i < 10 else "0.00") for i in range(25)]
    f = r1(detect(client, hot + base()), "HOT")
    expected = min(q(Decimal(10) * back * Decimal("0.95")), Decimal(10) * back)
    assert amount(f) == expected <= Decimal(10) * back
    assert "never shipping, tax or fees" in f["cause_description"]


def test_p13_e2e_through_the_store_path_with_shopify_refund_lines(client, tmp_path, monkeypatch):
    """The same exchange + shipping store, read from fake Shopify with the refund form: the HOT orders have no
    refund line (the $13.99 went back as shipping), the BASE returns have one each. Snapshot -> route: HOT no
    figure; the switch-on read sent ORDERS_QUERY_REFUNDS only."""
    seq = Seq()
    nodes = [node(seq(), [line("HOT", 1, "12.99", kept=0 if i < 10 else 1)], refunded="13.99" if i < 10 else "0.00",
                  extra={"refunds": [{"refundLineItems": {"pageInfo": {"hasNextPage": False}, "nodes": []}}]
                         if i < 10 else []}) for i in range(25)]
    nodes += [node(seq(), [line("BASE", 1, "20.00", kept=0 if i < 2 else 1)], refunded="20.00" if i < 2 else "0.00")
              for i in range(100)]
    svc = make_store(tmp_path, monkeypatch, nodes)
    snap = sync_and_snapshot(client)
    assert {b["query"] for b in svc.fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY_REFUNDS}
    assert snap["coverage"]["agents"][AGENT]["covered"] is True
    hot = [r for r in snap["refunds"] if r["lines"][0]["sku"] == "HOT" and r["refunded_usd"] != "0.00"]
    assert len(hot) == 10 and all(r["refund_lines_read"] and r["lines"][0]["refunded_subtotal_usd"] == "0.00"
                                  for r in hot)
    f = r1(detect(client, snap["refunds"]), "HOT")
    assert f["recoverable_value"] is None and "No money was refunded for these units" in f["cause_description"]


def test_tax_shipping_and_unnamed_lines_are_never_credited_and_each_line_is_capped_at_its_price(client):
    """A refund line saying more than the units taken off were paid is capped at what they were paid; an unnamed
    (blank SKU) line's money is no SKU's; the order's credits never exceed its refund."""
    hot = [rec(f"h{i}", [("HOT", 1, 0 if i < 10 else 1, "40.00", "55.00" if i < 10 else "0.00"),
                         ("", 1, 0 if i < 10 else 1, "30.00", "30.00" if i < 10 else "0.00")],
               refunded="99.99" if i < 10 else "0.00") for i in range(25)]
    recs = hot + base()
    f = r1(detect(client, recs), "HOT")
    # HOT: min($55.00, $40.00) = $40.00 per order. Rest of store: the 25 unnamed units (10 off) + BASE 100 (2 off)
    # = 12 of 125 (9.6%) vs 10 of 25 (40%): share (0.4 - 0.096) / 0.4 = 0.76, so $400.00 x 0.76 = $304.00
    assert amount(f) == Decimal("304.00")
    assert ": $400.00." in f["cause_description"]


def test_line_refunds_above_the_order_refund_split_over_two_skus_give_no_money_and_are_disclosed(client):
    """Two SKUs' refund lines say $50.00 each but the order refunded $90.00: which got less cannot be told, so
    neither is credited; with a figure from other orders the disclosure states the left-out refund totals."""
    a = [rec(f"a{i}", [("A", 1, 0 if i < 10 else 1, "50.00", "50.00" if i < 10 else "0.00")],
             refunded="50.00" if i < 10 else "0.00") for i in range(25)]
    pair = [rec(f"p{i}", [("A", 1, 0, "50.00", "50.00"), ("B", 1, 0, "50.00", "50.00")], refunded="90.00")
            for i in range(3)]
    f = r1(detect(client, a + pair + base(200, 2)), "A")
    assert amount(f) is not None
    assert "3 orders with this SKU's units taken off are not in any figure" in f["cause_description"]
    assert "refund lines above the order's refund: 3" in f["cause_description"]
    assert "their refunds total $270.00" in f["cause_description"]


# ---- P14: hidden money, before vs after -------------------------------------------------------------------------

def _fuzz_store(rng: random.Random, missing: float, mrng: random.Random) -> tuple[list[dict], dict]:
    """AEGIS p8/p14's generator shape (smaller): known truth per SKU; extra money (shipping, goodwill, tax) on the
    order's refund but never on a refund line; ``missing`` share of orders without refund lines."""
    skus = [f"S{i}" for i in range(rng.randint(3, 5))]
    hot = rng.sample(skus, rng.randint(1, 2))
    recs, truth = [], {s: Decimal(0) for s in skus}
    for n in range(rng.randint(120, 220)):
        lines, back = [], Decimal(0)
        read = mrng.random() >= missing
        for s in rng.sample(skus, rng.randint(1, min(3, len(skus)))):
            qn = rng.randint(1, 3)
            price = (Decimal(rng.randint(100, 20000)) / 100).quantize(CENT)
            k = sum(1 for _ in range(qn) if rng.random() < (0.35 if s in hot else 0.03))
            sub = Decimal("0.00")
            if k and rng.random() < 0.75:
                sub = price * k
                back += sub
                truth[s] += sub
            lines.append((s, qn, qn - k, str(price), str(sub.quantize(CENT))))
        extra = (Decimal(rng.randint(0, 2500)) / 100 if rng.random() < 0.2 else Decimal(0)).quantize(CENT)
        if back and rng.random() < 0.5:
            extra += q(back * Decimal(rng.choice(["0", "0.0725", "0.095"])))
        refunded = (back + extra).quantize(CENT)
        recs.append(rec(f"o{n}", lines, refunded=str(refunded), read=read))
    return recs, truth


@pytest.mark.parametrize("missing", [0.0, 0.25])
def test_p14_fuzz_never_over_credits_and_hides_only_orders_without_refund_lines(client, missing):
    """Seeded fuzz through the route: every R1 figure <= the money truly refunded for that SKU's units (over-credit
    $0); with every refund line read nothing is hidden beyond cent rounding (round 3 hid 21.9% on AEGIS's fuzz);
    with a quarter of the orders unread the hidden money is disclosed in dollars on each figure."""
    rng, mrng = random.Random(20261209), random.Random(7)
    over = hidden = Decimal(0)
    disclosed = figures = 0
    for _ in range(60):
        recs, truth = _fuzz_store(rng, missing, mrng)
        for f in detect(client, recs):
            if f["methodology_id"] != "refund_sku_rate":
                continue
            sku = f["entity_id"]
            fig = amount(f) or Decimal(0)
            over += max(fig - truth[sku], Decimal(0))
            # the ideal: the true money x (rate - base) / rate, from the finding's own rates
            hit, tot = (int(x) for x in f["cause_description"].split(": ", 1)[1].split(" units")[0].split(" of "))
            rest = f["cause_description"].split("unit the store sold (")[1].split(")")[0]
            rhit, rtot = (int(x) for x in rest.split(" of "))
            rate, b = Fraction(hit, tot), Fraction(rhit, rtot)
            exact = Fraction(truth[sku]) * (rate - b) / rate
            ideal = q(Decimal(exact.numerator) / Decimal(exact.denominator))
            figures += 1
            hidden += max(ideal - fig, Decimal(0))
            disclosed += "their refunds total $" in f["cause_description"] or "its refund totals $" in f[
                "cause_description"]
    assert over == 0 and figures >= 40
    if missing == 0:
        assert hidden <= CENT * figures                    # at most a cent of rounding per figure
    else:
        assert hidden > 0 and disclosed > 0


# ---- Q-J3 / RQ-2: refund above the order total --------------------------------------------------------------------

def _one(items: Decimal, refunded: Decimal, total: Decimal) -> dict:
    return rec("o1", [("X", 1, 0, str(items), str(items))], refunded=str(refunded), total=str(total),
               status="refunded")


def test_rq2_legitimate_full_refunds_up_to_89_99_shipping_and_11_5_tax_are_never_flagged(client):
    """AEGIS p2's 770 legitimate full refunds (items + shipping + tax back): 0 flags (the $90 + 12% rule also gave 0,
    at the cost of hiding $27,720.00 of real over-refunds on p10)."""
    items = ["10.00", "25.00", "40.00", "50.00", "75.00", "100.00", "150.00", "200.00", "250.00", "300.00", "400.00",
             "500.00", "750.00", "1000.00"]
    ship = ["0.00", "4.99", "7.99", "9.99", "14.99", "19.99", "24.99", "29.99", "34.99", "49.99", "89.99"]
    body = []
    for v in items:
        for s in ship:
            for t in ["0", "7.25", "9.5", "10.25", "11.5"]:
                legit = Decimal(v) + Decimal(s) + q(Decimal(v) * Decimal(t) / 100)
                body.append(_one(Decimal(v), legit, legit) | {"order_id": f"o-{v}-{s}-{t}"})
    assert len(body) == 770
    assert [f for f in detect(client, body) if f["entity_type"] == "order"] == []


def test_rq2_every_real_over_refund_is_found_at_exactly_its_size(client):
    """AEGIS p10's 540 real over-refunds on top of a legitimate full refund (including a duplicate full refund):
    with the total read all are flagged and the figure is exactly the over-refund ($48,183.51 found, $0.00 hidden;
    the allowance rule found 145 and $20,463.51)."""
    body, real = [], Decimal(0)
    for it in ["10.00", "25.00", "50.00", "75.00", "100.00", "150.00", "250.00", "500.00", "1000.00"]:
        for sh in ["0.00", "5.99", "9.99", "14.99"]:
            for tx in ["0", "7.25", "9.5"]:
                items = Decimal(it)
                legit = items + Decimal(sh) + q(items * Decimal(tx) / 100)
                for xs in ["10.00", "25.00", "50.00", "100.00", "DUP"]:
                    x = legit if xs == "DUP" else Decimal(xs)
                    real += x
                    body.append(_one(items, legit + x, legit) | {"order_id": f"o-{it}-{sh}-{tx}-{xs}"})
    found = [f for f in detect(client, body) if f["entity_type"] == "order"]
    assert len(body) == len(found) == 540
    assert {f["methodology_id"] for f in found} == {"refund_over_total"}
    assert sum(amount(f) for f in found) == real == Decimal("48183.51")


def test_rq2_rule_text_edges_edits_and_the_allowance_fallback(client):
    """Refund equal to the total: not flagged; one cent above: $0.01. An edited order: not judged. No total read:
    the $90 + 12% allowance rule as before ($200.00 on $30.00 of items: $76.40)."""
    at = _one(Decimal("30.00"), Decimal("38.47"), Decimal("38.47"))
    above = _one(Decimal("30.00"), Decimal("38.48"), Decimal("38.47")) | {"order_id": "o2"}
    edited = _one(Decimal("30.00"), Decimal("500.00"), Decimal("38.47")) | {"order_id": "o3", "edited": True}
    fallback = rec("o4", [("X", 1, 0, "30.00", "30.00")], refunded="200.00", status="refunded")
    found = {f["entity_id"]: f for f in detect(client, [at, above, edited, fallback]) if f["entity_type"] == "order"}
    assert set(found) == {"o2", "o4"}
    assert found["o2"]["methodology_id"] == "refund_over_total" and amount(found["o2"]) == Decimal("0.01")
    assert "$38.48 was refunded on an order whose total" in found["o2"]["cause_description"]
    assert found["o4"]["methodology_id"] == "refund_over_items" and amount(found["o4"]) == Decimal("76.40")


def test_r1_and_r2_on_one_order_never_exceed_its_refund(client):
    """An order refunded $150.00 on a $40.00 total with a $40.00 HOT refund line: R2 counts $110.00 above the total,
    R1 credits at most the remaining $40.00, so the two never count more than the $150.00 that moved."""
    hot = [rec(f"h{i}", [("HOT", 1, 0 if i < 10 else 1, "40.00", "40.00" if i < 10 else "0.00")],
               refunded="150.00" if i < 10 else "0.00", total="40.00") for i in range(25)]
    found = detect(client, hot + base())
    total = sum((amount(f) or Decimal(0)) for f in found)
    assert total <= Decimal("1500.00") + Decimal("40.00")
    assert sum(amount(f) for f in found if f["methodology_id"] == "refund_over_total") == Decimal("1100.00")
    assert amount(r1(found, "HOT")) == Decimal("380.00")          # 10 x $40.00 x 0.95


# ---- the read: the refund form, its fallback, and switch-off parity -------------------------------------------

def test_switch_off_sends_main_s_query_and_switch_on_sends_the_refund_form_only(client, tmp_path, monkeypatch):
    assert hashlib.sha256(m.ORDERS_QUERY.encode()).hexdigest() == MAIN_ORDERS_QUERY_SHA256
    for field in m.FORBIDDEN_FIELDS:
        assert f" {field} " not in m.ORDERS_QUERY_REFUNDS and f"{{{field} " not in m.ORDERS_QUERY_REFUNDS
    seq = Seq()
    nodes = [node(seq(), [line("A", 1, "10.00", kept=0)], refunded="10.00"), node(seq(), [line("B", 1, "5.00")])]
    (tmp_path / "off").mkdir()
    off_svc = make_store(tmp_path / "off", monkeypatch, nodes, enabled=False)
    off = sync_and_snapshot(client)
    assert [b["query"] for b in off_svc.fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]
    (tmp_path / "on").mkdir()
    on_svc = make_store(tmp_path / "on", monkeypatch, nodes, enabled=True)
    on = sync_and_snapshot(client)
    assert [b["query"] for b in on_svc.fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY_REFUNDS]
    assert on["orders"] == off["orders"] and on["coverage"]["counts"] == off["coverage"]["counts"]
    (a, b) = sorted(on["refunds"], key=lambda r: r["order_id"])
    assert a["order_total_usd"] == "10.00" and a["lines"][0]["refunded_subtotal_usd"] == "10.00"
    assert b["refund_lines_read"] is True and b["lines"][0]["refunded_subtotal_usd"] == "0.00"


def _graphql_error(code: str | None, message: str = "Field 'refunds' doesn't exist on type 'Order'"):
    def step(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["query"] == m.ORDERS_QUERY_REFUNDS
        err = {"message": message, **({"extensions": {"code": code}} if code else {})}
        return httpx.Response(200, content=json.dumps({"errors": [err]}).encode(),
                              headers={"content-type": "application/json", "x-shopify-api-version": m.API_VERSION})
    return step


def _unparsed(request: httpx.Request) -> httpx.Response:
    """A shape the refund-form model does not accept (refunds as a connection, not a list)."""
    body = json.loads(request.content)
    assert body["query"] == m.ORDERS_QUERY_REFUNDS
    n = node(1, [line("A", 1, "10.00", kept=0)], refunded="10.00")
    n |= {"totalPriceSet": money("10.00"), "refunds": {"nodes": []}}
    n["lineItems"]["nodes"][0]["id"] = "gid://shopify/LineItem/1"
    return httpx.Response(200, content=json.dumps({"data": {"orders": {"pageInfo": {"hasNextPage": False,
                                                                                    "endCursor": None},
                                                                       "nodes": [n]}}}).encode(),
                          headers={"content-type": "application/json", "x-shopify-api-version": m.API_VERSION})


@pytest.mark.parametrize("step,reason", [
    (_graphql_error("undefinedField"), "refund_fields_refused"),
    (_graphql_error(None), "refund_fields_refused"),
    (_graphql_error("ACCESS_DENIED", "Access denied for refunds field."), "refund_fields_refused"),
    (_unparsed, "refund_fields_unparsed"),
])
def test_a_wrong_or_refused_refund_field_makes_the_check_not_covered_never_a_figure(client, tmp_path, monkeypatch,
                                                                                    step, reason):
    """The field names are UNVERIFIED (no web access Dec 9 2026). If Shopify refuses the refund form, or answers in
    a shape its model does not take, the page is asked again with ORDERS_QUERY: the sync succeeds, the order
    agents' view is exactly the switch-off one, no refund record is kept and the check is NOT COVERED with why."""
    seq = Seq()
    nodes = [node(seq(), [line("A", 1, "10.00", kept=0)], refunded="10.00"), node(seq(), [line("B", 1, "5.00")])]
    (tmp_path / "off").mkdir()
    make_store(tmp_path / "off", monkeypatch, nodes, enabled=False)
    off = sync_and_snapshot(client)
    (tmp_path / "on").mkdir()
    svc = make_store(tmp_path / "on", monkeypatch, nodes, enabled=True)
    svc.fake.script = [None, step]          # preflight as usual, then the refund-form page answered by ``step``
    on = sync_and_snapshot(client)
    assert [b["query"] for b in svc.fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY_REFUNDS,
                                                             m.ORDERS_QUERY]
    assert on["orders"] == off["orders"] and "refunds" not in on
    assert on["coverage"]["agents"][AGENT] == {"covered": False, "why": FIELDS_REFUSED_WHY}
    assert on["coverage"]["refunds"]["records_dropped"] == reason
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["refunds"]["records_dropped"] == reason


def test_refund_form_too_costly_even_one_order_at_a_time_falls_back_instead_of_failing(client, tmp_path,
                                                                                      monkeypatch):
    def costly(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["query"] == m.ORDERS_QUERY_REFUNDS
        return httpx.Response(200, content=json.dumps({"errors": [{"message": "too costly", "extensions": {
            "code": "MAX_COST_EXCEEDED"}}]}).encode(),
                              headers={"content-type": "application/json", "x-shopify-api-version": m.API_VERSION})
    seq = Seq()
    svc = make_store(tmp_path, monkeypatch, [node(seq(), [line("A", 1, "10.00")])], enabled=True)
    svc.fake.script = [None] + [costly] * 4            # page sizes 10, 5, 2 and 1 refused: the form is given up
    snap = sync_and_snapshot(client)
    assert svc.fake.graphql_bodies[-1]["query"] == m.ORDERS_QUERY and len(snap["orders"]) == 1
    assert snap["coverage"]["refunds"]["records_dropped"] == "refund_query_too_costly"
    assert snap["coverage"]["agents"][AGENT]["covered"] is False


def _with_refunds(n: dict, refunds: list) -> dict:
    return n | {"refunds": refunds}


def _rl(n: dict, i: int, amount: str, cur: str = "USD") -> dict:
    return {"lineItem": {"id": f"gid://shopify/LineItem/{n['legacyResourceId']}{i:02d}"}, "subtotalSet": money(amount,
                                                                                                             cur)}


def test_refund_lines_that_cannot_all_be_used_leave_the_order_unread_never_a_partial_sum(client, tmp_path,
                                                                                        monkeypatch):
    """Per order: a refund line naming a line item the order does not list, a refund line in another currency, a
    cut refund line page, or as many refunds as the page holds (the list may be cut): refund_lines_read false, so
    R1 takes no money from it. A good order next to them is read."""
    seq = Seq()
    good = node(seq(), [line("A", 2, "10.00", kept=1)], refunded="10.00")
    good = _with_refunds(good, [{"refundLineItems": {"pageInfo": {"hasNextPage": False}, "nodes": [_rl(good, 0,
                                                                                                         "10.00")]}}])
    ghost = node(seq(), [line("A", 2, "10.00", kept=1)], refunded="10.00")
    ghost = _with_refunds(ghost, [{"refundLineItems": {"pageInfo": {"hasNextPage": False}, "nodes": [
        {"lineItem": {"id": "gid://shopify/LineItem/999"}, "subtotalSet": money("10.00")}]}}])
    cad = node(seq(), [line("A", 2, "10.00", kept=1)], refunded="10.00")
    cad = _with_refunds(cad, [{"refundLineItems": {"pageInfo": {"hasNextPage": False}, "nodes": [_rl(cad, 0, "10.00",
                                                                                                      "CAD")]}}])
    cut = node(seq(), [line("A", 2, "10.00", kept=1)], refunded="10.00")
    cut = _with_refunds(cut, [{"refundLineItems": {"pageInfo": {"hasNextPage": True}, "nodes": [_rl(cut, 0,
                                                                                                     "10.00")]}}])
    many = node(seq(), [line("A", 2, "10.00", kept=1)], refunded="10.00")
    many = _with_refunds(many, [{"refundLineItems": {"pageInfo": {"hasNextPage": False}, "nodes": []}}]
                         * m.REFUNDS_PER_ORDER)
    make_store(tmp_path, monkeypatch, [good, ghost, cad, cut, many])
    snap = sync_and_snapshot(client)
    read = {r["order_id"]: r["refund_lines_read"] for r in snap["refunds"]}
    assert read == {"shopify-order-5001": True, "shopify-order-5002": False, "shopify-order-5003": False,
                    "shopify-order-5004": False, "shopify-order-5005": False}
    assert snap["coverage"]["refunds"]["orders_refunded_lines_not_read"] == 4
    for r in snap["refunds"]:
        if not r["refund_lines_read"]:
            assert all("refunded_subtotal_usd" not in li or li["refunded_subtotal_usd"] is None for li in r["lines"])


def test_route_refuses_records_whose_refund_line_flags_disagree(client):
    half = rec("o1", [("A", 1, 0, "10.00", "10.00")], refunded="10.00")
    half["refund_lines_read"] = False
    r = client.post(ROUTE, json={"client_id": "acme", "refunds": [half]}, headers=AUTH)
    assert r.status_code == 422
    missing = rec("o1", [("A", 1, 0, "10.00", "10.00")], refunded="10.00", read=False)
    missing["refund_lines_read"] = True
    assert client.post(ROUTE, json={"client_id": "acme", "refunds": [missing]}, headers=AUTH).status_code == 422
    for bad in ("-1.00", "1e3", 10.0):
        r2 = rec("o1", [("A", 1, 0, "10.00", "10.00")], refunded="10.00", total="5.00")
        r2["order_total_usd"] = bad
        assert client.post(ROUTE, json={"client_id": "acme", "refunds": [r2]}, headers=AUTH).status_code == 422
