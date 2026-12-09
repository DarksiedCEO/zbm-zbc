"""Lane R: the margin-leaks check (docs/rr/margin-leaks.md). Builder's tests; fake data only, no network.

Path covered end to end: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/margin-leaks/detect (and the
order agents) -> /correlation/overlaps -> rr_report.build_report / render_markdown, with both switches on; and either
switch off, pinned byte for byte against what base 87e98a58 gives for the same fake store (MAIN_OFF_FINGERPRINT).

Re-pinning MAIN_OFF_FINGERPRINT (only if _margin_fixtures.planted_* change): extract base 87e98a58's
services/detection-py/src with ``git archive`` and run ``_margin_fixtures.off_fingerprint(tmpdir, StoreService,
service_kw={}, flag=False)`` with that src first on sys.path; never compute it from this lane's code."""

from __future__ import annotations

import hashlib
import json
import random
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _margin_fixtures import (MARGIN_SCOPES, PLANTED_EXPECTED, MarginShopify, alloc, app, clean_orders,
                              clean_variants, line, off_fingerprint, planted_orders, planted_variants, vnode)
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, MemoryLedger, conn, order, write_connections, write_secret
from agents import margin_leaks as ml
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_client as sc
from store_connector import shopify_models as m
from store_connector.config import margin_checks_enabled
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from zbm_schema import EvidenceClass, LeakCategory
from zbm_schema.margins import (MARGIN_CHECKS, MARGIN_GAP_SPECS, MARGIN_READ_STATS, MarginCountsError, MarginInput,
                                OrderLineCostRecord, VariantPriceRecord, check_margin_counts, line_shortfall,
                                margin_gaps)

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/margin-leaks/detect"
MAIN_ORDERS_QUERY_SHA256 = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"   # base 87e98a58
# off_fingerprint(..., flag=False) computed with base 87e98a58's src (see the module docstring), Dec 9 2026.
MAIN_OFF_FINGERPRINT = {
    "sync": "94def5bbaeeafbd0eff624896a3c2347e192fea6b6d7f071c69553cb0567e924",
    "snapshot": "d05f9da55059210a55b9e28fe3230f00e2b6b935c308cf123d5bca8094dfe99b",
    "status": "47c3ffc6fc61c5f97b9ce5e7b6a15cb3fbc039e27a9aea999ab7184e7acafc7f",
    "ledger": "bc4298b22823644507a3393edbb21637550c09fb11ed649329661f4255e8dd85",
    "queries": "0bf7b0335d22fc2e49c6f96ae1d4e4737447ad07490fcb0d88a995c2a2019fff",
}


def _v(n: int = 1, *, price: str = "10.00", cost: str | None = "12.00", compare: str | None = None,
       available: bool = True) -> VariantPriceRecord:
    return VariantPriceRecord(variant_id=f"shopify-variant-{n}", product_id=f"shopify-product-{n}",
                              available_for_sale=available, price_usd=Decimal(price),
                              compare_at_price_usd=Decimal(compare) if compare else None,
                              unit_cost_usd=Decimal(cost) if cost else None)


def _li(order_n: int = 1, pos: int = 0, *, units: int = 1, price: str = "10.00", disc: str = "0.00",
        cost: str = "12.00", variant: int = 1, floor: bool = False) -> OrderLineCostRecord:
    return OrderLineCostRecord(order_id=f"shopify-order-{order_n}", line_position=pos,
                               variant_id=f"shopify-variant-{variant}", units=units, unit_price_usd=Decimal(price),
                               line_discount_usd=Decimal(disc), unit_cost_usd=Decimal(cost),
                               order_discount_not_counted=floor)


# ---- the rules ---------------------------------------------------------------------------------------------------

def test_mr1_price_below_recorded_cost_has_no_figure_and_no_dollar_text():
    (f,) = ml.detect_variants([_v(price="10.00", cost="12.00")], client_id="acme")
    assert f.leak_category == LeakCategory.MARGIN_LEAK and f.methodology_id == "margin_below_cost"
    assert f.entity_type.value == "product_variant" and f.entity_id == "shopify-variant-1"
    assert f.evidence_class == EvidenceClass.UNKNOWN and f.recoverable_value is None
    assert "$" not in f.cause_description and "at least 16% below" in f.cause_description
    assert hallucination_check(f) is None and f.customer_id == "not-collected"


@pytest.mark.parametrize("price,cost,text", [("0.00", "3.00", "at least 100%"), ("11.99", "12.00", "less than 1%"),
                                             ("6.00", "12.00", "at least 50%")])
def test_mr1_percent_is_rounded_down(price, cost, text):
    (f,) = ml.detect_variants([_v(price=price, cost=cost)], client_id="acme")
    assert text in f.cause_description


@pytest.mark.parametrize("price,cost", [("12.00", "12.00"), ("12.01", "12.00")])
def test_mr1_at_or_above_cost_is_not_a_finding(price, cost):
    assert ml.detect_variants([_v(price=price, cost=cost)], client_id="acme") == []


def test_mr1_without_a_recorded_cost_is_never_judged():
    assert ml.detect_variants([_v(price="0.00", cost=None)], client_id="acme") == []


def test_mr2_compare_at_below_price_and_both_rules_make_one_finding():
    (f,) = ml.detect_variants([_v(price="20.00", cost="8.00", compare="15.00")], client_id="acme")
    assert f.methodology_id == "margin_compare_at" and "wrong way round" in f.cause_description
    (g,) = ml.detect_variants([_v(price="5.00", cost="6.00", compare="4.00")], client_id="acme")
    assert g.methodology_id == "margin_cost_and_compare" and "compare-at" in g.cause_description
    assert "below the unit cost" in g.cause_description and hallucination_check(g) is None
    assert ml.detect_variants([_v(price="20.00", cost="8.00", compare="20.00")], client_id="acme") == []


def test_mr3_figure_is_cost_minus_paid_after_line_discounts():
    (f,) = ml.detect_order_lines([_li(units=2, price="30.00", disc="48.00", cost="10.00")], client_id="acme")
    assert f.entity_type.value == "order" and f.entity_id == "shopify-order-1"
    assert f.evidence_class == EvidenceClass.ESTIMATED and f.recoverable_value.amount_usd == Decimal("8.00")
    assert (f.recoverable_value.classification.value, f.recoverable_value.confidence.value) == ("attributed", "low")
    assert "Est. $8.00 below cost" in f.cause_description and "recorded in Shopify" in f.cause_description
    assert hallucination_check(f) is None and f.methodology_id == "margin_line_below_cost"


def test_mr3_lines_are_never_netted_and_the_order_sums_its_lines():
    lines = [_li(pos=0, units=1, price="5.00", cost="9.00"),            # 4.00 below
             _li(pos=1, units=1, price="50.00", cost="9.00"),           # 41.00 above: never offsets
             _li(pos=2, units=3, price="2.00", cost="3.00")]            # 3.00 below
    (f,) = ml.detect_order_lines(lines, client_id="acme")
    assert f.recoverable_value.amount_usd == Decimal("7.00")


def test_mr3_never_exceeds_the_recorded_cost_of_the_units():
    rec = _li(units=4, price="10.00", disc="40.00", cost="2.50")
    assert line_shortfall(rec) == Decimal("10.00")
    (f,) = ml.detect_order_lines([rec], client_id="acme")
    assert f.recoverable_value.amount_usd == Decimal("10.00")


def test_mr3_order_level_discount_is_never_counted_and_reads_as_a_floor():
    (f,) = ml.detect_order_lines([_li(price="5.00", cost="6.00", floor=True)], client_id="acme")
    assert f.recoverable_value.amount_usd == Decimal("1.00") and "the figure is a floor" in f.cause_description


def test_mr3_lines_at_or_above_cost_give_nothing():
    assert ml.detect_order_lines([_li(price="12.00", cost="12.00"), _li(2, price="13.00")], client_id="acme") == []


def test_mr3_names_three_lines_and_sums_the_rest():
    lines = [_li(pos=i, price="1.00", cost="2.00", variant=i + 1) for i in range(6)]
    (f,) = ml.detect_order_lines(lines, client_id="acme")
    assert f.recoverable_value.amount_usd == Decimal("6.00")
    assert "3 more lines ($3.00 below cost)" in f.cause_description
    assert hallucination_check(f) is None


def test_mr3_longest_cause_fits_the_limit_and_an_out_of_range_sum_is_refused():
    top = [_li(pos=i, units=1, price="0.00", cost="999999999999999.99", variant=10**19 + i) for i in range(2)]
    with pytest.raises(ValueError):                                     # the order's sum leaves the money range
        ml.detect_order_lines(top, client_id="acme")
    lines = [_li(pos=i, units=1, price="0.00", cost="199999999999999.99", variant=10**19 + i) for i in range(5)]
    (f,) = ml.detect_order_lines(lines, client_id="acme")
    assert len(f.cause_description) <= 1024 and hallucination_check(f) is None


def test_no_figure_ever_exceeds_the_recorded_cost_or_the_shortfall_random():
    rnd = random.Random(20261209)
    for _ in range(300):
        lines = []
        for pos in range(rnd.randint(1, 6)):
            units, price = rnd.randint(1, 5), Decimal(rnd.randint(0, 5000)) / 100
            disc = min(Decimal(rnd.randint(0, 5000)) / 100, price * units)
            lines.append(_li(pos=pos, units=units, price=str(price), disc=str(disc),
                             cost=str(Decimal(rnd.randint(0, 5000)) / 100)))
        out = ml.detect_order_lines(lines, client_id="acme")
        cost = sum(r.unit_cost_usd * r.units for r in lines)
        want = sum(max(r.unit_cost_usd * r.units - (r.unit_price_usd * r.units - r.line_discount_usd), 0)
                   for r in lines)
        got = out[0].recoverable_value.amount_usd if out else Decimal("0")
        assert got == want and got <= cost
        assert all(hallucination_check(f) is None for f in out)


def test_findings_are_deterministic_and_input_order_free_per_order():
    lines = [_li(1, 0, price="1.00"), _li(2, 0, price="2.00"), _li(1, 1, price="3.00", variant=2)]
    a = [f.model_dump(exclude={"detected_at"}) for f in ml.detect_order_lines(lines, client_id="acme")]
    b = [f.model_dump(exclude={"detected_at"}) for f in ml.detect_order_lines(lines, client_id="acme")]
    assert a == b
    one = ml.detect_order_lines([lines[2], lines[0]], client_id="acme")[0]
    assert one.model_dump(exclude={"detected_at"}) == a[0]


def test_record_models_refuse_impossible_lines_and_duplicates():
    with pytest.raises(ValueError):
        _li(price="10.00", disc="10.01")
    with pytest.raises(ValueError):
        _li(units=0)
    with pytest.raises(ValueError):
        OrderLineCostRecord.model_validate({**_li().model_dump(mode="json"), "variant_id": "shopify-variant-01"})
    with pytest.raises(ValueError):
        MarginInput(variants=[_v(1), _v(1)], order_lines=[])
    with pytest.raises(ValueError):
        MarginInput(variants=[], order_lines=[_li(), _li()])


# ---- the gap list ------------------------------------------------------------------------------------------------

def test_every_gap_names_only_real_checks_and_the_agent_methodologies_match():
    assert set(MARGIN_CHECKS) == {ml.MR1, ml.MR2, ml.MR3}
    for gap in MARGIN_GAP_SPECS.values():
        assert gap.kind in ("count", "reason") and gap.skips and set(gap.skips) <= set(MARGIN_CHECKS)
    assert not set(MARGIN_GAP_SPECS) & MARGIN_READ_STATS


def test_gap_sentences_wrong_kinds_and_unknown_keys():
    assert margin_gaps({"variants_cost_missing": 2, "variants_truncated_by": None, "variants_read": 5}) == [
        "2 variants on sale online have no unit cost recorded in Shopify, so they were not checked for a price below "
        "the recorded unit cost (MR-1)"]
    assert margin_gaps({"something_new": 3})[-1].startswith("1 other read gaps")
    for bad in ({"variants_cost_missing": -1}, {"variants_cost_missing": True}, {"variants_read": "5"},
                {"variants_truncated_by": " "}, {"read_failed": True}):
        with pytest.raises(MarginCountsError):
            margin_gaps(bad)
    with pytest.raises(RuntimeError):
        check_margin_counts({"not_classified": 0})


# ---- the connector: switches, scopes, records --------------------------------------------------------------------

def _service(tmp_path, orders: list, variants: list, *, env: bool, flag: bool, scopes=MARGIN_SCOPES, fake=None,
             **fake_kw) -> tuple[StoreService, MarginShopify]:
    fake = fake or MarginShopify(orders=orders, variants=variants, scopes=scopes, **fake_kw)
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    if flag:
        c["margin_reads"] = True
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), new_sync_id=lambda: "sync-1", margin_checks_enabled=env)
    return svc, fake


def _snap(svc: StoreService) -> dict:
    return json.loads(svc.snapshot("acme"))


def test_main_orders_query_is_unchanged_and_no_query_asks_for_customer_data():
    assert hashlib.sha256(m.ORDERS_QUERY.encode()).hexdigest() == MAIN_ORDERS_QUERY_SHA256
    assert m.ORDERS_QUERY_MARGINS != m.ORDERS_QUERY and "variant { legacyResourceId }" in m.ORDERS_QUERY_MARGINS
    for q in (m.ORDERS_QUERY_MARGINS, m.MARGIN_VARIANTS_QUERY):
        for forbidden in m.FORBIDDEN_FIELDS:
            assert f" {forbidden} " not in q and f"{{ {forbidden}" not in q, forbidden


@pytest.mark.parametrize("env,flag", [(False, False), (False, True), (True, False)])
def test_either_switch_off_is_byte_identical_to_main(tmp_path, env, flag):
    assert off_fingerprint(tmp_path, StoreService, service_kw={"margin_checks_enabled": env},
                           flag=flag) == MAIN_OFF_FINGERPRINT


def test_switch_off_sends_only_main_queries_and_status_has_no_margin_key(tmp_path):
    svc, fake = _service(tmp_path, planted_orders(), planted_variants(), env=False, flag=True,
                         scopes=("read_orders",))
    svc.sync("acme")
    assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY, m.ORDERS_QUERY]
    assert fake.variant_queries == 0 and "margin_checks" not in svc.status("acme")
    snap = _snap(svc)
    assert "margins" not in snap and "margins" not in snap["coverage"]
    assert ml.AGENT_ID not in snap["coverage"]["agents"]


def test_switch_on_requires_both_scopes_and_still_refuses_write_and_excess(tmp_path):
    for scopes, code in ((("read_orders",), "STORE_SCOPE_MISSING"),
                         (("read_orders", "read_products"), "STORE_SCOPE_MISSING"),
                         ((*MARGIN_SCOPES, "write_products"), "STORE_TOKEN_HAS_WRITE_SCOPE"),
                         ((*MARGIN_SCOPES, "read_customers"), "STORE_TOKEN_EXCESS_SCOPE")):
        svc, fake = _service(tmp_path, planted_orders(), planted_variants(), env=True, flag=True, scopes=scopes)
        with pytest.raises(StoreError) as e:
            svc.sync("acme")
        assert e.value.code == code
        assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY]     # no order was read
    for extra in ("read_products", "read_inventory"):
        with pytest.raises(StoreError) as e:
            sc.check_scopes({"read_orders", extra})
        assert e.value.code == "STORE_TOKEN_EXCESS_SCOPE"                            # off: exactly as on main


def test_switch_reads_from_the_environment():
    assert margin_checks_enabled({"RR_STORE_MARGIN_CHECKS_ENABLED": "1"})
    for v in ("", "0", "true", "yes", " 2"):
        assert not margin_checks_enabled({"RR_STORE_MARGIN_CHECKS_ENABLED": v})
    assert not margin_checks_enabled({})
    assert not StoreService.from_env({})._margins_enabled
    assert StoreService.from_env({"RR_STORE_MARGIN_CHECKS_ENABLED": "1"})._margins_enabled


def test_switch_on_builds_records_counts_coverage_and_ledger(tmp_path):
    svc, fake = _service(tmp_path, planted_orders(), planted_variants(), env=True, flag=True)
    out = svc.sync("acme")
    assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY_MARGINS,
                                                         m.ORDERS_QUERY_MARGINS, m.MARGIN_VARIANTS_QUERY]
    snap = _snap(svc)
    assert [v["variant_id"] for v in snap["margins"]["variants"]] == [
        "shopify-variant-9001", "shopify-variant-9002", "shopify-variant-9003", "shopify-variant-9007"]
    assert [(li["order_id"], li["line_position"]) for li in snap["margins"]["order_lines"]] == [
        ("shopify-order-5001", 0), ("shopify-order-5002", 0), ("shopify-order-5003", 0), ("shopify-order-5012", 0),
        ("shopify-order-5014", 0)]
    c = snap["coverage"]["margins"]
    assert c == {"lines_checked": 6, "lines_cost_missing": 1, "lines_cost_unusable": 1, "line_records": 5,
                 "lines_no_variant": 1, "lines_units_removed": 1, "lines_variant_not_read": 1,
                 "lines_with_order_discount_not_counted": 1, "orders_checked": 10, "orders_edited": 1,
                 "orders_out_of_scope": 2, "orders_partially_refunded": 1, "orders_read": 15,
                 "orders_refund_recorded": 1, "variant_records": 4, "variants_cost_missing": 1,
                 "variants_checked": 8, "variants_checked_against_cost": 6,
                 "variants_cost_unusable": 1, "variants_offered_online": 8, "variants_read": 10,
                 "variants_truncated_by": None, "variants_with_cost": 8}
    assert snap["coverage"]["agents"][ml.AGENT_ID]["covered"] is True
    assert "Not checked" in snap["coverage"]["agents"][ml.AGENT_ID]["why"]
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"][0]
    assert done["payload"]["margins"] == c and out["snapshot_id"] == snap["snapshot_id"]
    assert svc.status("acme")["margin_checks"] is True
    for key in ("customer", "email", "sku", "SKU-", "onlineStoreUrl", "example.com"):
        assert key not in str(snap["margins"])                      # no store text, no URL kept


def test_a_failed_variant_read_is_not_covered_but_the_orders_still_sync(tmp_path):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), env=True, flag=True,
                      variant_errors=["ACCESS_DENIED"])
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["margins"] == {"variants": [], "order_lines": []}
    assert snap["coverage"]["margins"] == {"read_failed": "STORE_AUTH_REFUSED"}
    row = snap["coverage"]["agents"][ml.AGENT_ID]
    assert row["covered"] is False and "no margin check ran" in row["why"]
    assert len(snap["orders"]) > 0


def test_a_truncated_variant_read_is_not_covered(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MAX_MARGIN_VARIANTS", 4)
    monkeypatch.setattr(m, "MARGIN_VARIANTS_PAGE_SIZE", 2)
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), env=True, flag=True)
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["coverage"]["margins"]["variants_truncated_by"] == "max_variants"
    assert snap["coverage"]["margins"]["variants_read"] == 4
    assert snap["coverage"]["agents"][ml.AGENT_ID]["covered"] is False


def test_records_over_the_cap_are_counted_whole_orders_only(tmp_path, monkeypatch):
    import store_connector.margins as sm
    monkeypatch.setattr(sm, "MAX_LINE_RECORDS", 2)
    monkeypatch.setattr(sm, "MAX_VARIANT_RECORDS", 1)
    orders = [order(1, lines=[line(9001, 1, "10.00"), line(9003, 1, "5.00")]), order(2, lines=[line(9001, 1, "10.00")])]
    svc, _ = _service(tmp_path, orders, planted_variants(), env=True, flag=True)
    svc.sync("acme")
    c = _snap(svc)["coverage"]["margins"]
    assert c["line_records"] == 2 and c["line_records_over_cap"] == 1
    assert c["variant_records"] == 1 and c["variant_records_over_cap"] == 3


def test_kill_switch_during_the_variant_read_stops_the_whole_sync(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "MARGIN_VARIANTS_PAGE_SIZE", 2)
    kill = tmp_path / "KILL"

    def on_variants(fake):
        kill.write_text("x")

    fake = MarginShopify(orders=planted_orders(), variants=planted_variants())
    original = fake._page

    def page(key, nodes, v):
        if key == "productVariants":
            on_variants(fake)
        return original(key, nodes, v)

    fake._page = page
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    c["margin_reads"] = True
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       kill_file=str(kill), transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(), margin_checks_enabled=True)
    with pytest.raises(StoreError) as e:
        svc.sync("acme")
    assert e.value.code == "STORE_READS_DISABLED"
    assert svc.status("acme")["snapshot_id"] is None


def test_turning_the_connection_flag_off_drops_the_held_snapshot(tmp_path):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), env=True, flag=True)
    svc.sync("acme")
    assert svc.status("acme")["snapshot_id"]
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    write_connections(tmp_path, [c])
    assert svc.status("acme")["snapshot_id"] is None
    with pytest.raises(StoreError) as e:
        svc.snapshot("acme")
    assert e.value.code == "NOT_SYNCED"


def test_line_discount_mapping_shipping_and_unmatched_allocations_are_not_checked(tmp_path):
    orders = [order(1, codes=[app(0, sel="ALL", amount="1.00", target="SHIPPING_LINE")],
                    lines=[line(9001, 1, "10.00", allocations=[alloc(0, "1.00")])]),
              order(2, lines=[line(9001, 1, "10.00", allocations=[alloc(7, "1.00")])]),
              order(3, codes=[app(0, sel="ENTITLED", amount="20.00")],
                    lines=[line(9001, 1, "10.00", allocations=[alloc(0, "20.00")])])]
    svc, _ = _service(tmp_path, orders, planted_variants(), env=True, flag=True)
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["coverage"]["margins"]["lines_discount_unreadable"] == 3 and snap["margins"]["order_lines"] == []


def test_unknown_product_status_and_blank_url_are_not_on_sale_online(tmp_path):
    variants = [vnode(9001, 8001, price="1.00", cost_amount="2.00", status="SOMETHING_NEW"),
                {**vnode(9002, 8002, price="1.00", cost_amount="2.00"),
                 "product": {"legacyResourceId": "8002", "status": "ACTIVE", "onlineStoreUrl": "  "}}]
    svc, _ = _service(tmp_path, [], variants, env=True, flag=True)
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["margins"]["variants"] == [] and snap["coverage"]["margins"]["variants_offered_online"] == 0


# ---- end to end through the real routes ---------------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api.app)


def _scan(client: TestClient, client_id: str) -> dict:
    """What a scan does with a snapshot that carries margin records (orchestrator-go does the same: see
    docs/rr/wiring-lane-r.md): the order agents on the orders, this agent on the margins, correlation, report."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    if "margins" in snap:
        r = client.post(ROUTE, json={"client_id": client_id, "margins": snap["margins"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "1" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"]}


def test_planted_store_end_to_end_finds_every_planted_case(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), env=True, flag=True)
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    mine = [f for f in scan["findings"] if f["agent_id"] == ml.AGENT_ID]
    got = {f["entity_id"]: (f["evidence_class"], (f["recoverable_value"] or {}).get("amount_usd"),
                            f["methodology_id"]) for f in mine}
    assert got == PLANTED_EXPECTED
    assert all(f["leak_category"] == "margin_leak" for f in mine)
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == ml.AGENT_ID)
    assert row["covered"] and row["findings"] == 9 and row["observed_usd_in_window"] is None
    assert row["estimated_usd_in_window"] == "21.01" and row["findings_without_figure"] == 4
    assert not [p for p in rep["projections"] if p["agent_id"] == ml.AGENT_ID]
    assert rep["overlapping_entities"] == ["shopify-order-5003"]          # discount-misuse names it too
    md = rr_report.render_markdown(rep)
    assert "| Prices and sales below cost | yes | 9 | — | est. $21.01 | — |" in md
    assert "### Prices and sales below cost — product variant `shopify-variant-9001`" in md
    assert "### Prices and sales below cost — order `shopify-order-5001`" in md
    assert "**est. $8.00** · evidence ESTIMATED · labels attributed/low" in md
    section = md.split("### Prices and sales below cost — order `shopify-order-5003`")[1].split("###")[0]
    assert "Also flagged by another check: do not add the two figures together." in section
    assert "the figure is a floor" in section
    assert ("- Prices and costs read for the margin check: 10 variants (8 on sale online, 8 with a unit cost "
            "recorded); 15 orders read, 10 checked line by line (6 lines)") in md
    assert "- Not checked (margin check): " in md and "1 partly refunded orders were left out" in md
    assert "1 order lines are for a variant the read did not return" in md
    assert "$21.01" not in md.split("## Findings")[1]          # the column total is never a headline figure


def test_clean_store_end_to_end_gives_zero_findings_and_no_gap(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, clean_orders(), clean_variants(), env=True, flag=True)
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert scan["findings"] == []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Prices and sales below cost | yes | 0 | — | — | — |" in md
    assert "No findings in the covered checks for this window." in md and "Not checked" not in md


def test_failed_variant_read_end_to_end_is_not_covered_never_clean(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), env=True, flag=True,
                      variant_errors=["ACCESS_DENIED"])
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    md = rr_report.render_markdown(rr_report.build_report(_scan(client, "acme")))
    assert "| Prices and sales below cost | NOT COVERED — the variant and cost read could not be completed" in md
    assert "the variant and cost read stopped before it finished" in md


def test_switch_off_end_to_end_the_report_has_no_margin_row(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), env=False, flag=True, scopes=("read_orders",))
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    rep = rr_report.build_report(_scan(client, "acme"))
    assert "margin_counts" not in rep
    md = rr_report.render_markdown(rep)
    assert "below cost" not in md and "margin" not in md.lower()


def test_report_refuses_margin_counts_of_the_wrong_kind(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), env=True, flag=True)
    monkeypatch.setattr(api, "STORE", svc)
    client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    scan = _scan(client, "acme")
    scan["store_coverage"]["margins"]["lines_cost_missing"] = -1
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan)
    scan["store_coverage"]["margins"] = ["not", "an", "object"]
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan)


# ---- the route ---------------------------------------------------------------------------------------------------

def _body(variants=(), lines=()) -> dict:
    return {"client_id": "acme", "margins": {"variants": [v.model_dump(mode="json") for v in variants],
                                             "order_lines": [li.model_dump(mode="json") for li in lines]}}


def test_route_needs_auth_and_refuses_bad_input(client):
    assert client.post(ROUTE, json=_body([_v()])).status_code == 401
    bad = _body([_v()])
    bad["margins"]["variants"][0]["price_usd"] = json.loads("10")           # money must be a JSON string
    assert client.post(ROUTE, json=bad, headers=AUTH).status_code == 422
    extra = {**_body(), "extra": 1}
    assert client.post(ROUTE, json=extra, headers=AUTH).status_code == 422
    over = _body(lines=[_li()])
    over["margins"]["order_lines"][0]["line_discount_usd"] = "10.01"
    assert client.post(ROUTE, json=over, headers=AUTH).status_code == 422
    assert client.post(ROUTE, json=_body([_v(1), _v(1)]), headers=AUTH).status_code == 422


def test_route_gives_variant_and_order_findings(client):
    r = client.post(ROUTE, json=_body([_v(1), _v(2, price="20.00", cost="1.00")],
                                      [_li(7, 0, price="5.00"), _li(7, 1, price="6.00", variant=2)]), headers=AUTH)
    assert r.status_code == 200, r.text
    fs = r.json()["findings"]
    assert [(f["entity_type"], f["entity_id"]) for f in fs] == [("product_variant", "shopify-variant-1"),
                                                                ("order", "shopify-order-7")]
    assert fs[1]["recoverable_value"]["amount_usd"] == "13.00"
