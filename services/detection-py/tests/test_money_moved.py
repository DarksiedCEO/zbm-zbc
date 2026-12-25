"""Andre's standing rule, for every check of the scan at once: a dollar figure never exceeds money that moved.

One store holds the same purchase in every payment state. Each order is made here, so what its customer has paid so
far is known, and Shopify's fields do not say it. The store goes through the real path (fake Shopify -> POST
/stores/sync -> /stores/snapshot -> every detect route a scan calls for these records -> rr_report). Fake data only."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

import pytest

import rr_report
from conftest import TEST_SERVICE_TOKEN
import api
from _coupon_ledger import use_memory_claim_book
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, code_app, conn, money, order,
                          write_connections, write_secret)
from fastapi.testclient import TestClient
from store_connector.service import StoreService

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
STATES = ("PAID", "PARTIALLY_PAID", "PARTIALLY_REFUNDED", "REFUNDED", "AUTHORIZED", "PENDING", "EXPIRED", "VOIDED")
STACK = [("SAVE10", 10), ("VIP20", 20)]


class Store:
    """Orders and, per order id, the dollars its customer has paid so far (before refunds) and got back."""

    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.paid: dict[str, Decimal] = {}
        self.refunded: dict[str, Decimal] = {}

    def add(self, state: str, *, price: str = "100.00", codes: list | None = None, deposit: str = "1.00",
            refund: str = "30.00", days: float = 5) -> str:
        n = len(self.nodes) + 1
        codes = codes or []
        off = sum(((Decimal(price) * pct / 100).quantize(Decimal("0.01"), ROUND_HALF_UP) for _c, pct in codes),
                  Decimal(0))                                 # each code to the cent, as Shopify records it
        total = (Decimal(price) - off).quantize(Decimal("0.01"))
        paid = {"PAID": total, "PARTIALLY_REFUNDED": total, "REFUNDED": total,
                "PARTIALLY_PAID": Decimal(deposit)}.get(state, Decimal("0.00"))
        back = {"PARTIALLY_REFUNDED": Decimal(refund), "REFUNDED": total}.get(state, Decimal("0.00"))
        self.nodes.append(order(
            n, status=state, created=NOW - timedelta(days=days), refunded=str(back),
            lines=[{"sku": f"SKU-{n}", "quantity": 1, "originalUnitPriceSet": money(price)}],
            codes=[code_app(c, pct=float(p)) for c, p in codes]))
        oid = f"shopify-order-{5000 + n}"
        self.paid[oid], self.refunded[oid] = paid, back
        return oid


@pytest.fixture()
def scan(tmp_path, monkeypatch):
    use_memory_claim_book(monkeypatch, api)
    client = TestClient(api.app, headers=AUTH)

    def run(store: Store) -> dict:
        svc = StoreService(
            connections_file=write_connections(tmp_path, [conn("acme", "acme-store",
                                                               write_secret(tmp_path, "t.token", TOKEN))],
                                               name=f"c{random.random()}.json"),
            ledger=MemoryLedger(), transport=FakeShopify(orders=store.nodes).transport, monotonic=Clock().monotonic,
            sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(), payment_checks_enabled=True,
            refund_checks_enabled=True, coupon_checks_enabled=True)
        monkeypatch.setattr(api, "STORE", svc)
        assert client.post("/stores/sync", json={"client_id": "acme"}).status_code == 200
        snap = client.post("/stores/snapshot", json={"client_id": "acme"}).json()
        taken = snap["coverage"]["taken_at"]
        found: list[dict] = []
        for path, body in (("discount-misuse", {"orders": snap["orders"]}),
                           ("refund-anomalies", {"refunds": snap["refunds"]}),
                           ("failed-payments", {"payments": snap["payments"], "as_of": taken}),
                           ("coupon-leaks", {"coupon_uses": snap["coupon_uses"], "as_of": taken})):
            r = client.post(f"/agents/{path}/detect", json={"client_id": "acme", **body})
            assert r.status_code == 200, r.text
            found += r.json()["findings"]
        ran = [a for a, c in snap["coverage"]["agents"].items() if c["covered"]]
        return {"scan_id": "1" * 32, "client_id": "acme", "data_source": f"shopify:{snap['snapshot_id']}",
                "as_of": NOW.isoformat(), "findings": found, "overlapping_claims": {}, "agents_run": ran,
                "non_live_data_source": False, "ledger_events_created": 3, "ledger_verify": {"valid": True},
                "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}
    return run


def figures(result: dict) -> dict[tuple[str, str], Decimal]:
    return {(f["agent_id"], f["entity_id"]): Decimal(f["recoverable_value"]["amount_usd"])
            for f in result["findings"] if f["recoverable_value"]}


@pytest.mark.parametrize("state", STATES)
def test_no_check_puts_a_figure_on_an_order_above_what_its_customer_has_paid(scan, state):
    store = Store()
    store.add(state, codes=STACK)
    store.add(state)
    store.add(state, price="500.00", codes=[("BIG60", 60), ("MORE35", 35)])
    over = {k: (v, store.paid[k[1]]) for k, v in figures(scan(store)).items() if v > store.paid[k[1]]}
    assert not over, f"{state}: figure above the money paid: {over}"


@pytest.mark.parametrize("state", ["PARTIALLY_PAID", "AUTHORIZED", "PENDING", "EXPIRED", "VOIDED"])
def test_an_order_whose_money_did_not_fully_move_has_no_figure_and_is_counted_in_the_report(scan, state):
    store = Store()
    ids = {store.add(state, codes=STACK), store.add(state)}
    store.add("PAID", codes=STACK)
    result = scan(store)
    assert not ids & {entity for _a, entity in figures(result)}
    assert result["store_coverage"]["orders_without_figure"] == {state.lower(): 2}
    for rep in (rr_report.build_report(result), rr_report.first_report(result)):
        assert rep["orders_without_figure"] == {state.lower(): 2}
        assert "2 orders get no dollar figure in any check" in rr_report.render_markdown(rep)


def test_a_store_of_fully_paid_orders_has_no_such_count(scan):
    store = Store()
    store.add("PAID", codes=STACK)
    result = scan(store)
    assert figures(result) == {("discount-misuse-v1", "shopify-order-5001"): Decimal("10.00")}
    assert "orders_without_figure" not in result["store_coverage"]
    assert "orders_without_figure" not in rr_report.build_report(result)


def test_a_coupon_figure_never_exceeds_what_the_customers_of_its_orders_paid(scan):
    """A code used every other day, then five times a day; the burst is 90% off, partly paid, free, or paid in full."""
    for burst, state in ((90, "PAID"), (20, "PARTIALLY_PAID"), (100, "PAID"), (20, "PAID")):
        store = Store()
        for d in range(8, 43, 2):
            store.add("PAID", codes=[("LEAK", 20)], days=d)
        surge = [store.add(state, codes=[("LEAK", burst)], days=1 + i % 6 + i / 100) for i in range(30)]
        got = [v for (agent, _e), v in figures(scan(store)).items() if agent == "coupon-leaks-v1"]
        assert sum(got, Decimal(0)) <= sum(store.paid[o] for o in surge), (burst, state, got)
        if (burst, state) == (20, "PAID"):
            assert got and got[0] > 0                    # the control still has its figure
        if burst == 90:
            assert got and got[0] > 0                    # capped, not dropped


def test_a_capped_figure_says_so_and_a_free_order_has_none(scan):
    store = Store()
    capped = store.add("PAID", price="500.00", codes=[("BIG60", 60), ("MORE35", 35)])
    free = store.add("PAID", codes=[("ALL", 60), ("REST", 40)])
    by = {f["entity_id"]: f for f in scan(store)["findings"]}
    assert by[capped]["recoverable_value"]["amount_usd"] == "25.00" == str(store.paid[capped])
    assert "only $25.00, what the customer paid" in by[capped]["cause_description"]
    assert "175.00" not in by[capped]["cause_description"]
    assert by[free]["recoverable_value"] is None and by[free]["evidence_class"] == "UNKNOWN"
    assert "paid nothing for the items" in by[free]["cause_description"]


def test_a_refund_on_a_partly_paid_order_has_no_figure(scan):
    store = Store()
    oid = store.add("PARTIALLY_PAID", deposit="400.00")
    store.nodes[-1]["totalRefundedSet"] = money("350.00")
    found = [f for f in scan(store)["findings"] if f["agent_id"] == "refund-anomalies-v1"]
    assert [(f["entity_id"], f["recoverable_value"]) for f in found] == [(oid, None)]
    assert "$" not in found[0]["cause_description"]


def test_a_null_state_is_not_taken_for_paid():
    from zbm_schema.money_moved import no_figure_reason
    assert no_figure_reason(None) == no_figure_reason("") == no_figure_reason("UNKNOWN") is not None
    assert no_figure_reason("PAID") is no_figure_reason("partially_refunded", refund_bounded=True) is None


ALLOWED = {"paid", "completed"}
WORDS = ("partially_paid", "partially_refunded", "refunded", "authorized", "pending", "expired", "voided", "unknown",
         "none", "new_state", "paid_in_instalments", "unpaid", "paid2", "prepaid", "abandoned_cart", "cancelled")


def test_only_the_named_states_may_have_a_figure():
    from zbm_schema import money_moved as mm
    rnd = random.Random(1)
    made_up = {"".join(rnd.choices("abcdefghijklmnopqrstuvwxyz_", k=rnd.randint(1, 20))) for _ in range(500)}
    for word in {*WORDS, *made_up, "", " ", "$5.00 <b>", "PAİD", "pаid", "paid\n<i>", 7, True, None, ("paid",)}:
        if word not in ALLOWED:
            assert mm.no_figure_reason(word), word
            if mm.state_word(word) not in mm.REFUNDED_STATES:
                assert mm.no_figure_reason(word, refund_bounded=True), word
    assert mm.PAID_IN_FULL == ALLOWED and mm.REFUNDED_STATES == {"partially_refunded", "refunded"}


@pytest.mark.parametrize("word", WORDS)
def test_no_check_that_prices_an_order_gives_a_figure_in_any_other_state(word):
    """Each check is handed the word itself, past every reader that would refuse it (``model_construct`` skips
    validation), so the rule stands on its own. Each case has a control: the same order, paid, has a figure."""
    from agents import discount_misuse, failed_payments, refund_anomalies, shipping_fee_leaks
    from store_connector.coupons import _sole_code_amounts
    from zbm_schema import DiscountApplication, Order, OrderLineItem
    from zbm_schema.payments import AmountBasis, OrderPaymentState
    from zbm_schema.refunds import OrderRefundRecord, RefundLine
    from zbm_schema.shipping_fee import ShipFeeOrderRecord, ShippingCharge, ShippingFeeRules
    at = datetime(2026, 10, 19, tzinfo=timezone.utc)

    class Word(str):
        """A payment state as the records' enums behave: a text with a ``value``."""
        value = property(str)

    def made(model, status, **fields):
        return model.model_construct(order_id="o1", placed_at=at, **status, **fields)

    def priced(state: str) -> dict[str, bool]:
        def an_order(*codes):
            return made(Order, {"status": state}, customer_id="c", source_platform="shopify", affiliate=None,
                        line_items=[OrderLineItem(sku="A", unit_price_usd="100.00", quantity=1)],
                        discounts=[DiscountApplication(code=c, percent_off=p, recorded_usd=f"{p}.00")
                                   for c, p in codes])
        enum = {"financial_status": Word(state)}
        refund = made(OrderRefundRecord, enum, cancelled=False, edited=False, refunded_usd=Decimal("300.00"),
                      lines_complete=True, codes_complete=True, codes=[],
                      lines=[RefundLine(sku="A", quantity=1, current_quantity=0, unit_price_usd="100.00",
                                        line_discount_usd="0.00")])
        shipped = made(ShipFeeOrderRecord, enum, cancelled=False, edited=False,
                       refunded_usd=Decimal("0.00"), shipping_complete=True, total_shop_usd=Decimal("100.00"),
                       presentment_currency="USD", shipping_lines=[ShippingCharge(
                           code="std", original_usd="0.00", charged_usd="0.00")])
        payment = made(OrderPaymentState, enum, amount_basis=AmountBasis.EXACT,
                       merchandise_net_usd=Decimal("100.00"), same_items_paid_at=None, items_key=None, sku_keys=[],
                       shared_item_paid_at=None, customer_compared=None)
        rules = ShippingFeeRules(paid_rate_floors=[{"code": "std", "floor_usd": "7.99"}])

        def figure(findings) -> bool:
            return any(f.recoverable_value is not None for f in findings)
        try:
            failed = figure(failed_payments.detect([payment], client_id="acme", as_of=NOW))
        except KeyError:                                         # a word it has no text for: refused, no finding
            failed = False
        return {"stacked": figure(discount_misuse.detect([an_order(("A", 10), ("B", 20))], client_id="acme")),
                "coupon": bool(_sole_code_amounts([an_order(("A", 10))])),
                "refund": figure(refund_anomalies.detect([refund], client_id="acme")),
                "shipping": figure(shipping_fee_leaks.detect([shipped], client_id="acme", rules=rules)),
                "failed payment": failed}
    assert priced("paid") == {"stacked": True, "coupon": True, "refund": True, "shipping": True,
                              "failed payment": False}
    may = {"refund", "shipping"} if word in ("partially_refunded", "refunded") else set()     # they see the refund
    assert {k for k, v in priced(word).items() if v} == may


def test_an_unknown_word_is_counted_and_named_in_both_reports(scan):
    from types import SimpleNamespace as Node

    import rr_report_html
    from _report_html_fx import refit
    from zbm_schema.account import QUESTIONS, opened
    from zbm_schema.money_moved import orders_without_figure
    counts = orders_without_figure([Node(legacyResourceId="1", test=False, cancelledAt=None,
                                         displayFinancialStatus="NEW_STATE")])
    assert counts == {"new_state": 1}
    store = Store()
    store.add("PAID", codes=STACK)
    result = scan(store)
    result["store_coverage"]["orders_without_figure"] = counts
    refit(result, [opened(q, read=1).close(found=0).model_dump(mode="json") for q, spec in QUESTIONS.items()
                   if spec.check in result["agents_run"]])
    want = "1 new state (a payment state we do not know, so it is not known that money moved)"
    assert want in rr_report.render_markdown(rr_report.build_report(result))
    assert want in rr_report_html.render_html(result).decode()


def test_the_store_reader_refuses_an_unknown_word_before_any_check(scan):
    """store_connector/shopify_models.py FinancialStatus is a closed list, so the whole read fails. The rule does not
    rely on it (the tests above)."""
    store = Store()
    store.add("PAID")
    store.nodes[0]["displayFinancialStatus"] = "NEW_STATE"
    with pytest.raises(AssertionError):                          # the helper expects 200 from /stores/sync
        scan(store)


def test_the_count_counts_once_and_only_orders_a_check_looks_at():
    from types import SimpleNamespace as Node

    from zbm_schema.money_moved import orders_without_figure
    node = Node(legacyResourceId="1", test=False, cancelledAt=None, displayFinancialStatus="PENDING")
    others = [Node(**{**vars(node), "legacyResourceId": str(i), **kw}) for i, kw in enumerate(
        ({"test": True}, {"cancelledAt": NOW}, {"displayFinancialStatus": "PAID"}, {"displayFinancialStatus": None},
         {"displayFinancialStatus": "REFUNDED"}, {"displayFinancialStatus": "PARTIALLY_REFUNDED"}),
        start=2)]
    assert orders_without_figure([node, node, *others]) == {"pending": 1, "unknown": 1}


@pytest.mark.parametrize("bad", [None, [], {}, {"pending": 0}, {"pending": True}, {"pending": "2"}, {"paid": 1},
                                 {"refunded": 1}, {"$5.00 <b>": 1}, {"Pending": 1}])
def test_a_count_that_is_not_readable_refuses_the_report(scan, bad):
    store = Store()
    store.add("PENDING")
    result = scan(store)
    result["store_coverage"]["orders_without_figure"] = bad
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(result)


def test_every_agent_that_prices_an_order_asks_the_one_rule():
    """A new check cannot price an order without the rule: each agent that builds a figure imports it, or is listed
    here with why it does not have to."""
    from pathlib import Path
    bounded_elsewhere = {
        "coupon_leaks.py": "its amounts come from store_connector/coupons.py, which asks the rule",
        "affiliate_coupon_extension.py": "no store read feeds it: translate always sets affiliate to None",
        "contract_pricing_term_drift.py": "prices contract lines, not orders; no store read feeds it",
        "renewal_never_triggered.py": "prices subscriptions, not orders; no store read feeds it",
    }
    src = Path(__file__).resolve().parents[1] / "src"
    pricing = {p.name for p in (src / "agents").glob("*.py") if "LabeledValue(" in p.read_text(encoding="utf-8")}
    asks = {p for p in pricing if "money_moved import" in (src / "agents" / p).read_text(encoding="utf-8")}
    assert pricing - asks == set(bounded_elsewhere)
    assert "money_moved import" in (src / "store_connector" / "coupons.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("seed", range(25))
def test_random_stores_never_break_the_rule(scan, seed):
    rnd = random.Random(seed)
    store = Store()
    for _ in range(60):
        codes = rnd.sample([("A", 10), ("B", 35), ("C", 60), ("D", 5), ("E", 90)], rnd.randint(0, 2))
        if sum(p for _c, p in codes) > 100:
            codes = codes[:1]
        price = f"{rnd.randint(5, 900)}.{rnd.randint(0, 99):02d}"
        store.add(rnd.choice(STATES), price=price, codes=codes, deposit=f"0.{rnd.randint(1, 99):02d}",
                  refund=f"{rnd.randint(0, 4)}.{rnd.randint(1, 99):02d}", days=rnd.randint(1, 50))
    result = scan(store)
    for (agent, entity), amount in figures(result).items():
        if entity in store.paid:
            assert amount <= store.paid[entity], (agent, entity)
            if agent == "refund-anomalies-v1":
                assert amount <= store.refunded[entity]
        elif agent == "refund-anomalies-v1":
            assert amount <= sum(store.refunded.values())
        else:
            assert amount <= sum(store.paid.values())
