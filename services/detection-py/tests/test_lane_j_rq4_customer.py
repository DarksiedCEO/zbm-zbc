"""Lane J, Dec 11 2026 (eng-leak-40): RQ-4 order adjustments and customer matching.

Andre-approved (ADR 0020 amendment, section "RQ-4" and section "Customer matching"; day brief Dec 11 2026):
  RQ-4: with RR_STORE_REFUND_CHECKS_ENABLED=1 the refund form also reads each refund's orderAdjustments (amount only),
        so a restocking fee or refund discrepancy the store kept is never credited to a SKU. Any GraphQL error or
        unknown shape -> the plain query, refund-anomalies-v1 NOT COVERED with the reason, never a figure.
  Customer: Order.customer.id ONLY, own switch RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED (default off), kept only as a
        keyed HMAC-SHA-256, used only for same-customer matching where it makes R1's figure more accurate (it can
        only lower or remove a figure). Switch off: request bodies, snapshot, status and ledger exactly as without it.
Every test drives a real entrypoint: the detect route, or fake Shopify -> /stores/sync -> /stores/snapshot -> the
route. Fake data only (no network, no real store, no person). Expected figures are worked by hand in each test.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import random
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import httpx
import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import (TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, cost, money,
                          write_connections, write_secret)
from agents import refund_anomalies as ra
from store_connector import shopify_models as m
from store_connector.config import Secret
from store_connector.refunds import COVERAGE_WHY, COVERAGE_WHY_CUSTOMER, CUSTOMER_DATA_NOTE, FIELDS_REFUSED_WHY
from store_connector.service import StoreService, customer_match_key
from test_lane_j_support import AGENT, AUTH, CENT, NOW, ROUTE, Seq, detect, line, node, sync_and_snapshot

# Test-only key (not a secret): customer matching needs >= 32 printable characters.
KEY = "fake-customer-match-key-for-tests-only-000"
MAIN_CUSTOMER_DATA = "none collected: no customer, name, email, phone, address or IP was requested"
CUSTOMER_DIGITS = "918273645"          # every fake customer gid is gid://shopify/Customer/918273645<nn>


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def q(d: Decimal) -> Decimal:
    return d.quantize(CENT, ROUND_HALF_UP)


def gid_line(n: int, i: int = 0) -> str:
    """The line item id with_refund_fields gives line ``i`` of fake order ``n`` (legacyResourceId 5000 + n)."""
    return f"gid://shopify/LineItem/{5000 + n}{i:02d}"


def cust(i: int) -> dict:
    return {"id": f"gid://shopify/Customer/{CUSTOMER_DIGITS}{i:02d}"}


def adjustments(*amounts: str, more: bool = False, cur: str = "USD") -> dict:
    return {"pageInfo": {"hasNextPage": more}, "nodes": [{"amountSet": money(a, cur)} for a in amounts]}


def refund(lines: list[tuple[str, str]], adj: dict | None = None, more_lines: bool = False) -> dict:
    """One Shopify refund: its refund lines (line item id, subtotal) and its order adjustments."""
    return {"refundLineItems": {"pageInfo": {"hasNextPage": more_lines},
                                "nodes": [{"lineItem": {"id": i}, "subtotalSet": money(s)} for i, s in lines]},
            "orderAdjustments": adj if adj is not None else adjustments()}


def store(tmp_path, monkeypatch, nodes: list, *, refunds_on: bool = True, key: str | None = None,
          script: list | None = None, client_id: str = "acme") -> StoreService:
    """A StoreService on a fake Shopify, installed as the app's STORE; ``key`` turns customer matching on."""
    fake = FakeShopify(shops={"acme-store": nodes}, tokens={"acme-store": TOKEN}, script=script)
    conns = [conn(client_id, "acme-store", write_secret(tmp_path, f"tok-{client_id}", TOKEN))]
    clock = Clock()
    svc = StoreService(connections_file=write_connections(tmp_path, conns), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=clock.monotonic, sleep=clock.sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), refund_checks_enabled=refunds_on,
                       **({"customer_match_key": Secret(key)} if key is not None else {}))
    svc.fake = fake
    monkeypatch.setattr(api, "STORE", svc)
    return svc


def base(seq: Seq, n: int = 100, hits: int = 2) -> list:
    """BASE $20.00, one unit per order; the first ``hits`` returned (the fake's default refund line: $20.00)."""
    return [node(seq(), [line("BASE", 1, "20.00", kept=0 if i < hits else 1)], refunded="20.00" if i < hits else "0.00")
            for i in range(n)]


def r1(findings: list[dict], sku: str) -> dict:
    (f,) = [f for f in findings if f["methodology_id"] == "refund_sku_rate" and f["entity_id"] == sku]
    return f


def amount(f: dict) -> Decimal | None:
    return Decimal(f["recoverable_value"]["amount_usd"]) if f["recoverable_value"] else None


def graphql_error(code: str, message: str = "refused") -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "application/json", "x-shopify-api-version": m.API_VERSION},
                          content=json.dumps({"errors": [{"message": message, "extensions": {"code": code}}],
                                              "extensions": cost()}).encode())


# ---- RQ-4: the query -------------------------------------------------------------------------------------------

def test_rq4_refund_form_reads_order_adjustment_amounts_only():
    """Each refund's orderAdjustments, amount only, page-capped; still no forbidden field; customer form separate."""
    sel = (f"orderAdjustments(first: {m.ORDER_ADJUSTMENTS_PER_REFUND}) {{ pageInfo {{ hasNextPage }} "
           "nodes { amountSet { shopMoney { amount currencyCode } } } }")
    assert m.ORDERS_QUERY_REFUNDS.count(sel) == 1 and "orderAdjustments" not in m.ORDERS_QUERY
    for word in ("reason", "kind", "taxAmountSet", "note", "transactions"):
        assert word not in m.ORDERS_QUERY_REFUNDS
    assert "customer" not in m.ORDERS_QUERY_REFUNDS
    # the customer form is the refund form plus customer { id }, nothing else
    assert m.ORDERS_QUERY_REFUNDS_CUSTOMER.replace(m.CUSTOMER_ID_SELECTION, "", 1) == m.ORDERS_QUERY_REFUNDS
    assert m.ORDERS_QUERY_REFUNDS_CUSTOMER.count("customer") == 1
    for field in m.FORBIDDEN_FIELDS:
        if field != "customer":
            assert f" {field} " not in m.ORDERS_QUERY_REFUNDS_CUSTOMER and f"{{{field} " not in \
                m.ORDERS_QUERY_REFUNDS_CUSTOMER


# ---- RQ-4: the kept fee is never the SKU's (fake Shopify -> sync -> snapshot -> route) -------------------------

def _fee_store(seq: Seq, sign: str) -> list:
    """HOT $19.99: 10 of 25 returned with a 20% restocking fee kept. Shopify's refund line says the GROSS $19.99 and
    the fee is an order adjustment of $4.00 (``sign`` unverified, so both): money back 15.99, tax 7.25% on it 1.16,
    shipping 4.99 back too: refunded 22.14 on a 26.43 total (19.99 + 1.45 tax + 4.99)."""
    out = []
    for i in range(25):
        n = seq()
        if i < 10:
            out.append(node(n, [line("HOT", 1, "19.99", kept=0)], refunded="22.14",
                            extra={"totalPriceSet": money("26.43"),
                                   "refunds": [refund([(gid_line(n), "19.99")], adjustments(f"{sign}4.00"))]}))
        else:
            out.append(node(n, [line("HOT", 1, "19.99")]))
    return out + base(seq)


@pytest.mark.parametrize("sign", ["-", ""])
def test_rq4_e2e_restocking_fee_kept_is_not_credited_to_the_sku(client, tmp_path, monkeypatch, sign):
    """Worked: HOT 10/25 = 40% vs BASE 2/100 = 2%: share 0.95. Money back for HOT 10 x 15.99 = 159.90 -> est.
    151.91 (159.905 half-up). Before RQ-4 the gross 19.99 lines gave 199.90 -> 189.91: $38.00 above the money that
    moved. The $40.00 of adjustments taken off is disclosed."""
    seq = Seq()
    svc = store(tmp_path, monkeypatch, _fee_store(seq, sign))
    snap = sync_and_snapshot(client)
    assert {b["query"] for b in svc.fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY_REFUNDS}
    assert snap["coverage"]["agents"][AGENT]["covered"] is True
    hot = [r for r in snap["refunds"] if r["lines"][0]["sku"] == "HOT" and r["refunded_usd"] != "0.00"]
    assert len(hot) == 10 and all(r["refund_adjustments_usd"] == "4.00" for r in hot)
    assert all(r["lines"][0]["refunded_subtotal_usd"] == "15.99" for r in hot)
    f = r1(detect(client, snap["refunds"]), "HOT")
    assert amount(f) == Decimal("151.91") <= Decimal("159.90")
    assert "Order adjustments (fees or discrepancies kept) on 10 of these orders' refunds, $40.00" in \
        f["cause_description"]


def test_rq4_fee_grid_over_credit_is_zero_when_the_fee_is_an_adjustment(client, tmp_path, monkeypatch):
    """AEGIS P13 FEE+TAX+SHIP grid (14 prices x 3 fees x 3 taxes x 7 shippings = 882 orders: one read holds at most
    1,000; the full 1,008 runs in the scratch probe p13_fee_grid_rq4.py) with the refund line
    GROSS of the fee and the fee as an order adjustment: was $6,631.67 credited above the money back (eng-leak-38's
    residual). Read through the store path in one sync; each order's credited money (its line's refunded_subtotal_usd
    capped at the price paid) must be exactly the money back."""
    prices = ["4.99", "7.99", "9.99", "12.99", "14.99", "19.99", "24.99", "29.99", "39.99", "49.99", "79.99", "99.99",
              "149.99", "199.99"]
    seq, nodes, truth = Seq(), [], {}
    for p in prices:
        P = Decimal(p)
        for fee in ("0.10", "0.15", "0.20"):
            for tax in ("0", "7.25", "9.5"):
                for ship in ("4.99", "5.99", "7.99", "9.99", "12.99", "14.99", "24.99"):
                    n = seq()
                    back = q(P * (1 - Decimal(fee)))
                    refunded = back + q(back * Decimal(tax) / 100) + Decimal(ship)
                    total = P + q(P * Decimal(tax) / 100) + Decimal(ship)
                    nodes.append(node(n, [line("HOT", 1, p, kept=0)], refunded=str(refunded),
                                      extra={"totalPriceSet": money(str(total)),
                                             "refunds": [refund([(gid_line(n), p)], adjustments(f"-{P - back}"))]}))
                    truth[f"shopify-order-{5000 + n}"] = back
    from zbm_schema.refunds import OrderRefundRecord
    store(tmp_path, monkeypatch, nodes)
    snap = sync_and_snapshot(client)
    assert len(snap["refunds"]) == 882
    credited = {r["order_id"]: ra._attribute(OrderRefundRecord(**r)).value for r in snap["refunds"]}
    over = sum((max(Fraction(0), credited[k] - Fraction(v)) for k, v in truth.items()), Fraction(0))
    assert over == 0 and all(credited[k] == v for k, v in truth.items())


def test_rq4_adjustment_on_a_refund_without_lines_does_not_touch_any_sku(client):
    """A refund with no refund line (shipping only) and an adjustment: no SKU line is reduced, nothing disclosed.
    Worked through the route with records: HOT lines read at 40.00 each, 10/25 vs 2/100 -> 400 x 0.95 = 380.00."""
    from store_connector.refunds import translate_refunds
    seq = Seq()
    nodes = []
    for i in range(25):
        n = seq()
        refunds = ([refund([(gid_line(n), "40.00")]), refund([], adjustments("-7.50"))] if i < 10 else [])
        nodes.append(node(n, [line("HOT", 1, "40.00", kept=0 if i < 10 else 1)], refunded="40.00" if i < 10 else "0.00",
                          extra={"refunds": refunds}))
    from _store_fakes import with_refund_fields
    parsed = [m.OrderNodeRefunds.model_validate_json(json.dumps(with_refund_fields(x))) for x in nodes + base(seq)]
    records, _ = translate_refunds(parsed)
    assert all(r.refund_adjustments_usd is None for r in records)
    f = r1(detect(TestClient(api.app), [r.snapshot_json() for r in records]), "HOT")
    assert amount(f) == Decimal("380.00") and "Order adjustments" not in f["cause_description"]


def test_rq4_two_skus_on_one_refund_each_bear_the_whole_adjustment(client):
    """One refund returns an A ($30) and a B ($50) with a $10.00 adjustment: which line it belongs to is unknown, so
    both lines are reduced by all of it (A 20.00, B 40.00): never above what moved, under by $10.00 at most."""
    from _store_fakes import with_refund_fields
    from store_connector.refunds import translate_refunds
    n = 1
    nd = node(n, [line("A", 1, "30.00", kept=0), line("B", 1, "50.00", kept=0)], refunded="70.00",
              extra={"refunds": [refund([(gid_line(n, 0), "30.00"), (gid_line(n, 1), "50.00")], adjustments("10.00"))]})
    (rec,), _ = translate_refunds([m.OrderNodeRefunds.model_validate_json(json.dumps(with_refund_fields(nd)))])
    assert [li.refunded_subtotal_usd for li in rec.lines] == [Decimal("20.00"), Decimal("40.00")]
    assert rec.refund_adjustments_usd == Decimal("10.00")
    assert ra._attribute(rec).value == 60 <= 70


@pytest.mark.parametrize("bad", ["page_cut", "not_usd", "sub_cent"])
def test_rq4_adjustments_that_cannot_all_be_used_give_no_money_and_are_disclosed(client, tmp_path, monkeypatch, bad):
    """An adjustment page cut, a non-USD adjustment, or an amount below a cent: the order's refund lines are not
    used (never a partial deduction); R1 gives the order no money and names it as 'refund lines not read'."""
    seq = Seq()
    adj = {"page_cut": adjustments("-4.00", more=True), "not_usd": adjustments("-4.00", cur="CAD"),
           "sub_cent": adjustments("-4.001")}[bad]
    nodes = []
    for i in range(25):
        n = seq()
        extra = {"refunds": [refund([(gid_line(n), "40.00")], adj if i == 0 else None)]} if i < 10 else {}
        nodes.append(node(n, [line("HOT", 1, "40.00", kept=0 if i < 10 else 1)], refunded="40.00" if i < 10 else "0.00",
                          extra=extra))
    store(tmp_path, monkeypatch, nodes + base(seq))
    snap = sync_and_snapshot(client)
    assert snap["coverage"]["refunds"]["orders_refunded_lines_not_read"] == 1
    f = r1(detect(client, snap["refunds"]), "HOT")
    # 9 orders read at 40.00: 360 x 0.95 = 342.00; the tenth disclosed with its 40.00 refund
    assert amount(f) == Decimal("342.00")
    assert "refund lines not read or not usable: 1" in f["cause_description"]
    assert "its refund totals $40.00" in f["cause_description"]


def test_rq4_unknown_field_falls_back_to_the_plain_query_not_covered(client, tmp_path, monkeypatch):
    """Shopify does not know orderAdjustments (GraphQL error): the page is asked again with ORDERS_QUERY, no refund
    record is kept, the check is NOT COVERED with refund_fields_refused: never a figure."""
    seq = Seq()
    svc = store(tmp_path, monkeypatch, _fee_store(seq, "-"),
                script=[None, graphql_error("undefinedField",
                                            "Field 'orderAdjustments' doesn't exist on type 'Refund'")])
    snap = sync_and_snapshot(client)
    queries = [b["query"] for b in svc.fake.graphql_bodies]
    assert queries[:3] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY_REFUNDS, m.ORDERS_QUERY]
    assert set(queries[3:]) <= {m.ORDERS_QUERY}
    assert snap["coverage"]["agents"][AGENT] == {"covered": False, "why": FIELDS_REFUSED_WHY}
    assert snap["coverage"]["refunds"]["records_dropped"] == "refund_fields_refused" and "refunds" not in snap
    assert detect(client, snap.get("refunds") or []) == []


def test_rq4_unknown_shape_falls_back_not_covered(client, tmp_path, monkeypatch):
    """orderAdjustments answered as a plain list (not the connection asked for): refund_fields_unparsed."""
    seq = Seq()
    nodes = _fee_store(seq, "-")
    nodes[0]["refunds"][0]["orderAdjustments"] = [{"amountSet": money("-4.00")}]
    store(tmp_path, monkeypatch, nodes)
    snap = sync_and_snapshot(client)
    assert snap["coverage"]["agents"][AGENT]["covered"] is False
    assert snap["coverage"]["refunds"]["records_dropped"] == "refund_fields_unparsed" and "refunds" not in snap


# ---- customer matching: configuration --------------------------------------------------------------------------

@pytest.mark.parametrize("env,ok", [
    ({}, None),
    ({"RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED": "0", "RR_STORE_CUSTOMER_MATCH_KEY": KEY}, None),
    ({"RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED": "true", "RR_STORE_REFUND_CHECKS_ENABLED": "1",
      "RR_STORE_CUSTOMER_MATCH_KEY": KEY}, None),
    ({"RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED": "1", "RR_STORE_REFUND_CHECKS_ENABLED": "1",
      "RR_STORE_CUSTOMER_MATCH_KEY": KEY}, KEY),
    ({"RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED": "1", "RR_STORE_CUSTOMER_MATCH_KEY": KEY}, ValueError),
    ({"RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED": "1", "RR_STORE_REFUND_CHECKS_ENABLED": "1"}, ValueError),
    ({"RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED": "1", "RR_STORE_REFUND_CHECKS_ENABLED": "1",
      "RR_STORE_CUSTOMER_MATCH_KEY": "x" * 31}, ValueError),
    ({"RR_STORE_REFUND_CUSTOMER_MATCH_ENABLED": "1", "RR_STORE_REFUND_CHECKS_ENABLED": "1",
      "RR_STORE_CUSTOMER_MATCH_KEY": " " + KEY}, ValueError),
])
def test_customer_switch_defaults_off_and_refuses_half_configured(env, ok):
    if ok is ValueError:
        with pytest.raises(ValueError) as e:
            customer_match_key(env)
        assert KEY not in str(e.value)                          # the key is never printed
        return
    got = customer_match_key(env)
    assert (got.reveal() if got is not None else None) == ok
    if got is not None:
        assert KEY not in repr(got)


def test_customer_switch_needs_the_refund_switch_in_the_constructor():
    with pytest.raises(ValueError):
        StoreService(refund_checks_enabled=False, customer_match_key=Secret(KEY))


# ---- customer matching: switch off is exactly as without it ----------------------------------------------------

def test_customer_switch_off_sends_and_keeps_nothing_about_a_customer(client, tmp_path, monkeypatch):
    """Off (refund switch on): the requests are the refund form only, and no customer field, key, count or note is
    in the snapshot, the status or the ledger, even though the fake store has customers on its orders."""
    seq = Seq()
    nodes = [node(seq(), [line("HOT", 1, "40.00", kept=0 if i < 10 else 1)], refunded="40.00" if i < 10 else "0.00",
                  extra={"customer": cust(i % 3)}) for i in range(25)] + base(seq)
    svc = store(tmp_path, monkeypatch, nodes)
    snap = sync_and_snapshot(client)
    assert {b["query"] for b in svc.fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY_REFUNDS}
    raw = json.dumps(snap)
    for word in ("customer_key", "customer_match", CUSTOMER_DIGITS, "Customer/"):
        assert word not in raw
    assert snap["coverage"]["customer_data"] == MAIN_CUSTOMER_DATA
    assert snap["coverage"]["agents"][AGENT]["why"] == COVERAGE_WHY
    assert "refund_customer_match" not in svc.status("acme")
    assert "customer" not in json.dumps(svc._ledger.events)
    for rec in snap["refunds"]:
        assert set(rec) == {"order_id", "placed_at", "financial_status", "cancelled", "edited", "refunded_usd",
                            "lines_complete", "lines", "codes_complete", "codes", "refund_lines_read",
                            "order_total_usd"}


def test_both_switches_off_send_main_orders_query_only(client, tmp_path, monkeypatch):
    seq = Seq()
    svc = store(tmp_path, monkeypatch, [node(seq(), [line("A", 1, "10.00")], extra={"customer": cust(1)})],
                refunds_on=False)
    snap = sync_and_snapshot(client)
    assert [b["query"] for b in svc.fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]
    assert "refunds" not in snap and CUSTOMER_DIGITS not in json.dumps(snap)


# ---- customer matching: on --------------------------------------------------------------------------------------

def _hot_with_customers(seq: Seq, owners: list) -> list:
    """HOT $40.00, 25 one-unit orders, the first 10 returned in full; ``owners[i]`` is order i's customer index or
    None (a guest)."""
    return [node(seq(), [line("HOT", 1, "40.00", kept=0 if i < 10 else 1)], refunded="40.00" if i < 10 else "0.00",
                 extra={"customer": cust(owners[i]) if owners[i] is not None else None}) for i in range(25)]


def test_customer_on_reads_the_id_only_and_keeps_a_keyed_hash(client, tmp_path, monkeypatch):
    seq = Seq()
    owners = [1, 1, 2] + [None] * 22
    svc = store(tmp_path, monkeypatch, _hot_with_customers(seq, owners) + base(seq), key=KEY)
    snap = sync_and_snapshot(client)
    assert {b["query"] for b in svc.fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY_REFUNDS_CUSTOMER}
    recs = {r["order_id"]: r for r in snap["refunds"]}

    def expected(i: int) -> str:
        msg = b"\x1f".join([b"rr-customer-v1", b"acme", b"acme-store", cust(i)["id"].encode()])
        return "hmac-sha256-" + hmac.new(KEY.encode(), msg, hashlib.sha256).hexdigest()

    first = recs["shopify-order-5001"]["customer_key"]
    assert first == recs["shopify-order-5002"]["customer_key"] == expected(1) != expected(2)
    assert recs["shopify-order-5003"]["customer_key"] == expected(2)
    assert "customer_key" not in recs["shopify-order-5004"]                  # a guest: nothing to match
    other_key = "hmac-sha256-" + hmac.new(b"another-fake-key-for-tests-only-0000", b"x", hashlib.sha256).hexdigest()
    assert first != other_key
    raw = json.dumps(snap)
    assert CUSTOMER_DIGITS not in raw and "Customer/" not in raw
    assert snap["coverage"]["customer_data"] == CUSTOMER_DATA_NOTE
    assert snap["coverage"]["agents"][AGENT] == {"covered": True, "why": COVERAGE_WHY_CUSTOMER}
    assert snap["coverage"]["refunds"]["customer_match"] == {"orders_with_customer": 3, "orders_without_customer": 122}
    assert svc.status("acme")["refund_customer_match"] is True
    ledger = json.dumps(svc._ledger.events)
    assert CUSTOMER_DIGITS not in ledger and "hmac-sha256-" not in ledger and KEY not in ledger
    findings = detect(client, snap["refunds"])
    out = json.dumps(findings)
    assert "hmac-sha256-" not in out and CUSTOMER_DIGITS not in out


def test_customer_key_is_scoped_to_the_client():
    from store_connector.refunds import customer_key
    a = customer_key(KEY.encode(), "acme", "acme-store.myshopify.com", cust(1)["id"])
    b = customer_key(KEY.encode(), "other", "acme-store.myshopify.com", cust(1)["id"])
    c = customer_key(b"a-different-fake-test-key-00000000000", "acme", "acme-store.myshopify.com", cust(1)["id"])
    assert len({a, b, c}) == 3


def test_one_customer_bulk_return_removes_the_figure(client, tmp_path, monkeypatch):
    """One customer returned 8 of HOT's 10 refunded units. Off: 10/25 vs 2/100 -> 400.00 x 0.95 = est. 380.00. On:
    without that customer HOT is 2 refunded of 17 (under the 5-refund minimum): not an outlier, so no figure. The text
    gives counts only: no key, no name, no amount."""
    owners = [7] * 8 + [None] * 17
    seq = Seq()
    off_nodes = _hot_with_customers(seq, owners) + base(seq)
    store(tmp_path, monkeypatch, off_nodes)
    off = r1(detect(client, sync_and_snapshot(client)["refunds"]), "HOT")
    assert amount(off) == Decimal("380.00")
    store(tmp_path, monkeypatch, off_nodes, key=KEY)
    on = r1(detect(client, sync_and_snapshot(client)["refunds"]), "HOT")
    assert on["recoverable_value"] is None and on["evidence_class"] == "UNKNOWN"
    assert "accounts for 8 of the 10 refunded units; without them the rate is not an outlier." in \
        on["cause_description"]
    assert "$" not in on["cause_description"] and "hmac" not in on["cause_description"]
    assert "gives no figure of a cent" not in on["cause_description"]                 # mutant 495
    assert on["methodology"] == ra.METHODOLOGY_SKU_NO_FIGURE_CUSTOMER


def test_one_customer_two_returns_lowers_the_figure(client, tmp_path, monkeypatch):
    """Customer 7 returned 2 of the 10; the other 8 by 8 different customers. Without customer 7: 8 of 23 vs 2/100,
    share = 1 - (1/50)/(8/23) = 377/400; money 8 x 40.00 = 320.00 -> est. 301.60 (off: 380.00). min = 301.60."""
    owners = [7, 7] + list(range(10, 18)) + [None] * 15
    seq = Seq()
    nodes = _hot_with_customers(seq, owners) + base(seq)
    store(tmp_path, monkeypatch, nodes, key=KEY)
    f = r1(detect(client, sync_and_snapshot(client)["refunds"]), "HOT")
    assert amount(f) == Decimal("301.60")
    assert "accounts for 2 of the 10 refunded units; the figure leaves them out." in f["cause_description"]
    assert f["methodology"] == ra.METHODOLOGY_SKU_CUSTOMER


def test_guests_are_never_matched_to_each_other(client, tmp_path, monkeypatch):
    """Every order a guest (customer null): nothing to match, the figure is the switch-off figure, 380.00."""
    seq = Seq()
    store(tmp_path, monkeypatch, _hot_with_customers(seq, [None] * 25) + base(seq), key=KEY)
    f = r1(detect(client, sync_and_snapshot(client)["refunds"]), "HOT")
    assert amount(f) == Decimal("380.00") and "One customer" not in f["cause_description"]
    assert f["methodology"] == ra.METHODOLOGY_SKU


@pytest.mark.parametrize("how", ["denied", "denied_on_page_2", "unparsed", "too_costly"])
def test_customer_form_refused_falls_back_to_the_refund_form_without_keys(client, tmp_path, monkeypatch, how):
    """The customer field denied (ACCESS_DENIED), answered with a field never asked for (an email), or too costly at
    one order a page: the same page is read with the refund form; the check stays covered with main's note, no record
    carries a key (not even those of pages read with the customer form before the refusal: never a partial match),
    the count says why, and the findings are exactly the switch-off findings."""
    owners = [7] * 8 + [None] * 17
    seq = Seq()
    nodes = _hot_with_customers(seq, owners) + base(seq)
    if how == "unparsed":
        nodes[0]["customer"] = {**cust(7), "email": "someone@example.com"}
    script = {"denied": [None, graphql_error("ACCESS_DENIED")], "unparsed": None,
              "denied_on_page_2": [None, None, graphql_error("ACCESS_DENIED")],
              "too_costly": [None] + [graphql_error("MAX_COST_EXCEEDED")] * 4}[how]
    svc = store(tmp_path, monkeypatch, nodes, key=KEY, script=script)
    snap = sync_and_snapshot(client)
    queries = [b["query"] for b in svc.fake.graphql_bodies]
    assert queries[1] == m.ORDERS_QUERY_REFUNDS_CUSTOMER and queries[-1] == m.ORDERS_QUERY_REFUNDS
    if how == "denied_on_page_2":
        assert queries[2] == m.ORDERS_QUERY_REFUNDS_CUSTOMER and queries[3] == m.ORDERS_QUERY_REFUNDS
    assert m.ORDERS_QUERY not in queries
    reason = {"denied": "customer_field_refused", "unparsed": "customer_field_unparsed",
              "denied_on_page_2": "customer_field_refused",
              "too_costly": "customer_query_too_costly"}[how]
    assert snap["coverage"]["refunds"]["customer_match"] == {"keys_dropped": reason}
    assert snap["coverage"]["agents"][AGENT] == {"covered": True, "why": COVERAGE_WHY}
    raw = json.dumps(snap)
    assert "customer_key" not in raw and "someone@example.com" not in raw and CUSTOMER_DIGITS not in raw
    on = detect(client, snap["refunds"])
    store(tmp_path, monkeypatch, nodes)
    off = detect(client, sync_and_snapshot(client)["refunds"])
    strip = lambda fs: sorted((f["entity_id"], f["recoverable_value"], f["cause_description"]) for f in fs)  # noqa: E731
    assert strip(on) == strip(off)


def test_detect_route_refuses_a_customer_key_that_is_not_the_keyed_hash(client):
    rec = {"order_id": "o-1", "placed_at": "2026-11-19T12:00:00+00:00", "financial_status": "paid", "cancelled": False,
           "edited": False, "refunded_usd": "0.00", "lines_complete": True, "lines": [], "codes_complete": True,
           "codes": []}
    for bad in ("gid://shopify/Customer/1", "someone@example.com", "hmac-sha256-" + "g" * 64, "hmac-sha256-ab"):
        r = client.post(ROUTE, json={"client_id": "acme", "refunds": [{**rec, "customer_key": bad}]}, headers=AUTH)
        assert r.status_code == 422, bad
        assert bad not in r.text


# ---- bounds --------------------------------------------------------------------------------------------------------

def test_worst_case_cause_fits_with_every_disclosure(client):
    """A 64-character SKU with every disclosure at once (both reasons not attributable, adjustments, the customer
    step): the cause stays under the 1,024-character limit and the route answers."""
    sku = "S" * 64
    recs = []
    key = "hmac-sha256-" + "a" * 64

    def rec(i, *, read=True, adj=None, refunded="999999.99", sub="999999.99", owner=None, lines=None):
        r = {"order_id": f"o-{i}", "placed_at": "2026-11-19T12:00:00+00:00", "financial_status": "refunded",
             "cancelled": False, "edited": False, "refunded_usd": refunded, "lines_complete": True,
             "lines": lines or [{"sku": sku, "quantity": 1, "current_quantity": 0, "unit_price_usd": "999999.99",
                                 **({"refunded_subtotal_usd": sub} if read else {})}],
             "codes_complete": True, "codes": [], "refund_lines_read": read}
        if adj:
            r["refund_adjustments_usd"] = adj
        if owner:
            r["customer_key"] = owner
        return r
    for i in range(30):
        # eng-leak-47: a record without per-line amounts states none (AEGIS rt-revenant p67), so each carries its
        # entry: the $999.99 adjustment came off the line, leaving $999,000.00 on it (entry + that = the line's
        # value, the per-line bound). The assertions are unchanged.
        r = rec(i, adj="999.99", sub="999000.00", owner=key if i < 3 else None)
        r["refund_adjustment_lines"] = [{"line": 0, "usd": "999.99"}]
        recs.append(r)
    recs.append(rec(100, read=False))
    two = [{"sku": sku, "quantity": 1, "current_quantity": 0, "unit_price_usd": "10.00",
            "refunded_subtotal_usd": "10.00"},
           {"sku": "OTHER", "quantity": 1, "current_quantity": 0, "unit_price_usd": "10.00",
            "refunded_subtotal_usd": "10.00"}]
    recs.append(rec(101, refunded="5.00", lines=two))
    recs += [rec(200 + i, refunded="0.00", sub="0.00",
                 lines=[{"sku": "BASE", "quantity": 1, "current_quantity": 1, "unit_price_usd": "1.00",
                         "refunded_subtotal_usd": "0.00"}]) for i in range(100)]
    (f,) = [x for x in detect(client, recs) if x["entity_id"] == sku]
    assert f["recoverable_value"] is not None
    for part in ("refund lines not read or not usable: 1", "refund lines above the order's refund: 1",
                 "discrepancies", "One customer"):
        assert part in f["cause_description"], part
    assert len(f["cause_description"]) <= 1024


@pytest.mark.parametrize("still", [True, False])
def test_extreme_cause_length_with_every_disclosure_fits(still):
    """Counts near the quantity bound, every dollar at MAX_MONEY, a 64-character SKU, both not-attributable reasons,
    adjustments and the customer step: the compact wording keeps every figure and disclosure under 1,024."""
    from collections import Counter
    from zbm_schema import MAX_MONEY
    t = ra._Tally(total=10**9, hit=10**9 - 1, value=Fraction(MAX_MONEY), attributed_orders=10**6,
                  not_attributable=Counter({"refund_lines_not_read": 10**6, "line_refunds_above_order_refund": 10**6}),
                  not_attributable_usd=Fraction(MAX_MONEY), adjustments_usd=Fraction(MAX_MONEY), adjusted_orders=10**6)
    f = ra._sku_finding("S" * 64, t, 1, 10**9, "acme", ra._OneCustomer(10**9 - 1, still, Fraction(MAX_MONEY),
                                                                      Fraction(1, 2)))
    assert len(f.cause_description) <= 1024
    assert "One customer" in f.cause_description and "not in any figure" in f.cause_description
    if still:
        assert "Kept fees or discrepancies off this SKU's lines on 1000000 orders: $999999999999999.99." \
            in f.cause_description


def test_seeded_fuzz_figures_never_above_the_money_back(client, tmp_path, monkeypatch):
    """Seeded store: 6 SKUs, 400 orders, one or two lines, some returned with a fee kept (refund line gross, the fee as
    an adjustment of either sign), some exchanged ($0 line), shipping and tax refunded on top, customers repeating or
    guests. Truth per SKU = the money given back for its units. Every R1 figure <= its SKU's truth, with customer
    matching off and on; on is never above off; and all figures <= the money refunded."""
    rng = random.Random(20261211)
    skus = {"A1": "19.99", "B2": "49.99", "C3": "9.99", "D4": "120.00", "E5": "35.00", "F6": "15.00"}
    rates = {"A1": 0.45, "B2": 0.08, "C3": 0.05, "D4": 0.35, "E5": 0.06, "F6": 0.04}
    seq, nodes, refunded_all = Seq(), [], Decimal(0)
    for _ in range(400):
        n = seq()
        picks = rng.sample(sorted(skus), rng.choice([1, 1, 2]))
        lines, rls, adj_total, refunded = [], [], Decimal(0), Decimal(0)
        for i, sku in enumerate(picks):
            P = Decimal(skus[sku])
            back_unit = rng.random() < rates[sku]
            lines.append(line(sku, 1, skus[sku], kept=0 if back_unit else 1))
            if back_unit:
                kind = rng.choice(["full", "fee", "fee", "exchange"])
                if kind == "exchange":
                    rls.append((gid_line(n, i), "0.00"))
                    continue
                fee = q(P * Decimal(rng.choice(["0.10", "0.15", "0.20"]))) if kind == "fee" else Decimal(0)
                rls.append((gid_line(n, i), str(P)))
                adj_total += fee
                refunded += P - fee
        if rls:
            refunded += q(refunded * Decimal("0.0825")) + Decimal(rng.choice(["0.00", "4.99", "9.99"]))
        sign = rng.choice(["-", ""])
        extra = {"refunds": [refund(rls, adjustments(f"{sign}{adj_total}") if adj_total else None)] if rls else [],
                 "customer": cust(rng.randrange(8)) if rng.random() < 0.6 else None}
        refunded_all += refunded
        nodes.append(node(n, lines, refunded=str(refunded), extra=extra))
    store(tmp_path, monkeypatch, nodes)
    off = detect(client, sync_and_snapshot(client)["refunds"])
    store(tmp_path, monkeypatch, nodes, key=KEY)
    on = detect(client, sync_and_snapshot(client)["refunds"])
    figures = {}
    for name, fs in (("off", off), ("on", on)):
        r1s = [f for f in fs if f["methodology_id"] == "refund_sku_rate"]
        assert r1s, name
        for f in r1s:
            a = amount(f) or Decimal(0)
            figures[(name, f["entity_id"])] = a
        total = sum((amount(f) or Decimal(0) for f in fs), Decimal(0))
        assert total <= refunded_all, name
    for (name, sku), a in figures.items():
        assert a <= figures.get(("off", sku), a), (name, sku)
    assert any(a > 0 for a in figures.values())
    for (name, sku), a in figures.items():
        bound = _money_back_bound(nodes, sku)
        assert a <= bound, (name, sku, a, bound)


def _money_back_bound(nodes: list, sku: str) -> Decimal:
    """Money given back for ``sku``'s units, worst case for a two-line refund with a fee: the fee charged to the
    other line (so this SKU's line keeps its whole money back). An upper bound of what moved for the SKU."""
    out = Decimal(0)
    for nd in nodes:
        for rf in nd.get("refunds", []):
            adj = sum((abs(Decimal(a["amountSet"]["shopMoney"]["amount"])) for a in rf["orderAdjustments"]["nodes"]),
                      Decimal(0))
            for rl in rf["refundLineItems"]["nodes"]:
                idx = int(rl["lineItem"]["id"][-2:])
                if nd["lineItems"]["nodes"][idx]["sku"] != sku:
                    continue
                sub = Decimal(rl["subtotalSet"]["shopMoney"]["amount"])
                # the fee is on one line only: if it is on another line, this line's money back is the whole subtotal
                others = len(rf["refundLineItems"]["nodes"]) > 1
                out += sub if others else max(sub - adj, Decimal(0))
    return out


# ---- mutation kills (GitHub run 48825643149, seed 1, cap 40; worked by hand) ---------------------------------------

def _r(oid: str, sku: str, qty: int, cur: int, price: str, sub: str, *, key: str | None = None,
       adj: str | None = None, codes: list | None = None, cancelled: bool = False) -> dict:
    refunded = Decimal(sub) + (Decimal(adj) if adj else 0) if qty != cur else Decimal("0.00")
    rec = {"order_id": oid, "placed_at": "2026-11-19T12:00:00+00:00",
           "financial_status": "partially_refunded" if refunded > 0 else "paid", "cancelled": cancelled,
           "edited": False, "refunded_usd": str(refunded), "lines_complete": True,
           "lines": [{"sku": sku, "quantity": qty, "current_quantity": cur, "unit_price_usd": price,
                      "refunded_subtotal_usd": sub}],
           "codes_complete": True, "codes": codes or [], "refund_lines_read": True}
    if adj:
        rec["refund_adjustments_usd"] = adj
    if key:
        rec["customer_key"] = "hmac-sha256-" + key * 64
    return rec


def _base_recs(n: int = 100, hits: int = 2) -> list[dict]:
    return [_r(f"b-{i}", "BASE", 1, 0 if i < hits else 1, "20.00", "20.00" if i < hits else "0.00") for i in range(n)]


def test_kill_top_customer_is_chosen_by_refunded_units_and_named_by_them(client):
    """Mutants 419 / 431. Customer a: one order of 10 HOT, 2 returned ($80.00). Customer b: three 2-unit orders, one
    returned each (6 units, 3 refunded, $120.00). Guests: 5 returned, 12 kept. HOT 10 of 33 vs 2/100: share 467/500,
    $400.00 -> 373.60. Top = b (3 refunded > 2). Without b: 7 of 27, share 323/350, $280.00 -> 258.40 (without a it
    would be 8 of 23 -> 301.60). Text: 3 of the 10 (b's units, 6, would be wrong)."""
    recs = [_r("a-1", "HOT", 10, 8, "40.00", "80.00", key="a")]
    recs += [_r(f"bb-{i}", "HOT", 2, 1, "40.00", "40.00", key="b") for i in range(3)]
    recs += [_r(f"g-{i}", "HOT", 1, 0, "40.00", "40.00") for i in range(5)]
    recs += [_r(f"k-{i}", "HOT", 1, 1, "40.00", "0.00") for i in range(12)]
    f = r1(detect(client, recs + _base_recs()), "HOT")
    assert amount(f) == Decimal("258.40")
    assert "accounts for 3 of the 10 refunded units; the figure leaves them out." in f["cause_description"]


def test_kill_a_small_adjustment_is_still_disclosed(client):
    """Mutant 466: ten returned HOT orders, each $39.95 back on its refund line after a $0.05 adjustment: $0.50 in
    all, disclosed. Figure: 10 x 39.95 = 399.50 x 0.95 = 379.525 -> 379.53."""
    recs = [_r(f"h-{i}", "HOT", 1, 0 if i < 10 else 1, "40.00", "39.95" if i < 10 else "0.00",
               adj="0.05" if i < 10 else None) for i in range(25)]
    for r in recs[:10]:                 # eng-leak-47 (p67): the per-line entry ($0.05 off the line); same asserts
        r["refund_adjustment_lines"] = [{"line": 0, "usd": "0.05"}]
    f = r1(detect(client, recs + _base_recs()), "HOT")
    assert amount(f) == Decimal("379.53")
    assert "on 10 of these orders' refunds, $0.50, were taken off their refund lines first." in f["cause_description"]


def test_kill_adjustments_that_take_all_the_money_are_named(client):
    """Mutant 497: every returned HOT unit's refund line is $0.00 after a $40.00 adjustment: no money to credit, and
    the text says the adjustments took it (not 'no money was refunded')."""
    recs = [_r(f"h-{i}", "HOT", 1, 0 if i < 10 else 1, "40.00", "0.00", adj="40.00" if i < 10 else None)
            for i in range(25)]
    for r in recs[:10]:                 # eng-leak-47 (p67): the per-line entry ($40.00 off the line); same asserts
        r["refund_adjustment_lines"] = [{"line": 0, "usd": "40.00"}]
    f = r1(detect(client, recs + _base_recs()), "HOT")
    assert f["recoverable_value"] is None
    assert "After the order adjustments on their refunds" in f["cause_description"]
    assert "No money was refunded" not in f["cause_description"] and "$" not in f["cause_description"]


def test_kill_long_sku_entity_id_is_a_40_hex_hash(client):
    """Mutant 155: a SKU that is not a valid identifier gets 'sha256-' + the first 40 hex of its SHA-256."""
    sku = "HOT SKU with spaces"
    recs = [_r(f"h-{i}", sku, 1, 0 if i < 10 else 1, "40.00", "40.00" if i < 10 else "0.00") for i in range(25)]
    (f,) = [x for x in detect(client, recs + _base_recs()) if x["methodology_id"] == "refund_sku_rate"]
    assert f["entity_id"] == "sha256-" + hashlib.sha256(sku.encode()).hexdigest()[:40]


def test_kill_r3_skips_cancelled_orders_and_checks_every_code(client):
    """Mutants 545 / 566. Code CXL is only on 20 cancelled, refunded orders: not counted, no finding. Code AAA (3
    orders) is under the minimum; ABC (20 orders, 5 refunded: 25% vs 12 of 123 = 9.8%, under 3x) is not an outlier;
    ZZZ (20 orders, 10 refunded) is flagged: 50% vs 7 of 123 without it (BASE 2, ABC 5)."""
    recs = [_r(f"c-{i}", "CUP", 1, 0, "10.00", "10.00", codes=["CXL"], cancelled=True) for i in range(20)]
    recs += [_r(f"a-{i}", "CUP", 1, 1, "10.00", "0.00", codes=["AAA"]) for i in range(3)]
    recs += [_r(f"ab-{i}", "CUP", 1, 0 if i < 5 else 1, "10.00", "10.00" if i < 5 else "0.00", codes=["ABC"])
             for i in range(20)]
    recs += [_r(f"z-{i}", "CUP", 1, 0 if i < 10 else 1, "10.00", "10.00" if i < 10 else "0.00", codes=["ZZZ"])
             for i in range(20)]
    codes = [x for x in detect(client, recs + _base_recs()) if x["methodology_id"] == "refund_code_rate"]
    assert [x["entity_id"] for x in codes] == ["zzz"]
    assert "10 of 20 paid orders with it" in codes[0]["cause_description"]
    assert "(7 of 123)" in codes[0]["cause_description"]


def test_kill_customer_step_with_nothing_refunded_says_so(client):
    """Mutant 497 (``t.value > 0`` on the customer branch). HOT: 10 of 25 units taken off, every one an exchange
    ($0.00 on its refund line); customer c has 2 of them, and without c HOT is still an outlier (8 of 23). No money
    to credit: the text says no money was refunded, not that the customer step removed the figure."""
    recs = [_r(f"h-{i}", "HOT", 1, 0 if i < 10 else 1, "40.00", "0.00", key="c" if i < 2 else None)
            for i in range(25)]
    f = r1(detect(client, recs + _base_recs()), "HOT")
    assert f["recoverable_value"] is None
    assert "No money was refunded for these units" in f["cause_description"]
    assert "Without that customer" not in f["cause_description"]
    # leak-44 (AEGIS rt-counterfeit p66): no figure, so never 'the figure leaves them out'
    assert "accounts for 2 of the 10 refunded units; without them the rate is still an outlier." \
        in f["cause_description"]


def test_kill_coverage_counts_of_the_refund_read(client, tmp_path, monkeypatch):
    """store_connector/refunds.py survivors 234-238: the coverage note's counts, one order of each kind. A $0.50
    refund still counts as refunded (not only refunds above $1)."""
    seq = Seq()
    nodes = [node(seq(), [line("A", 1, "0.50", kept=0)], refunded="0.50"),
             node(seq(), [line("A", 1, "10.00")], cancelled=True),
             node(seq(), [line("A", 1, "10.00")], edited=True),
             node(seq(), [line("A", 1, "10.00")],
                  extra={"discountApplications": {"pageInfo": {"hasNextPage": True}, "nodes": []}}),
             node(seq(), [line("A", 1, "10.00")])]
    store(tmp_path, monkeypatch, nodes)
    counts = sync_and_snapshot(client)["coverage"]["refunds"]
    assert {k: counts[k] for k in ("orders_checked", "orders_refunded", "orders_cancelled", "orders_edited",
                                   "orders_codes_incomplete", "orders_lines_incomplete")} == {
        "orders_checked": 5, "orders_refunded": 1, "orders_cancelled": 1, "orders_edited": 1,
        "orders_codes_incomplete": 1, "orders_lines_incomplete": 0}
