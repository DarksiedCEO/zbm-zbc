"""Lane N: the shipping-margin and FX check (docs/rr/shipping-and-fee-leaks.md). Builder's tests; fake data only, no
network.

End to end: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/shipping-fee-leaks/detect ->
rr_report.build_report / render_markdown, with the switch on; and the switch-off default, whose orders query must be
byte-identical to the one approved before this lane."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import _shipfee_fixtures as sfx
import api
import rr_report
from _store_fakes import (NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, write_connections,
                          write_secret)
from agents import shipping_fee_leaks as sf
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_models as m
from store_connector.reasons import StoreError
from store_connector.service import StoreService, shipping_fee_checks_enabled
from store_connector.shipping_fee import coverage_entry, translate_shipping_fee
from zbm_schema import EvidenceClass, LeakCategory, labels_exceed_evidence
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS
from zbm_schema.shipping_fee import OrderFinancialStatus, ShipFeeOrderRecord, ShippingCharge, ShippingFeeRules

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/shipping-fee-leaks/detect"
# SHA-256 of ORDERS_QUERY at base 87e98a58, before this lane: with the switch off the query must not change.
ORDERS_QUERY_SHA256_AT_BASE = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"
RULES = ShippingFeeRules.model_validate(sfx.RULES)


def _service(tmp_path, orders: list, *, enabled: bool, rules: dict | None = sfx.RULES,
             fake: FakeShopify | None = None) -> StoreService:
    fake = fake or FakeShopify(orders=orders)
    tok = write_secret(tmp_path, "t", TOKEN)
    entry = conn("acme", "acme-store", tok)
    if rules is not None:
        entry["shipping_fee_rules"] = rules
    svc = StoreService(connections_file=write_connections(tmp_path, [entry]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), shipping_fee_checks_enabled=enabled)
    svc.fake = fake
    return svc


LANE_N_FIELDS = ("presentmentCurrencyCode", "totalPriceSet", "shippingLines")


def _without_lane_n(raw: list) -> list:
    """The same fake nodes as today's query returns them (the switch-off answer)."""
    return [{k: v for k, v in n.items() if k not in LANE_N_FIELDS} for n in raw]


def _records(raw: list) -> list[ShipFeeOrderRecord]:
    nodes = [m.OrderNodeShipFee.model_validate_json(json.dumps(n)) for n in raw]
    return translate_shipping_fee(nodes)[0]


def _rec(oid: str = "o1", *, items: str = "80.00", discounts: str = "0.00", kept: str = "40.00", units: int = 2,
         kept_units: int = 1, refunded: str = "40.00", ship: tuple = (("free-over-75", "0.00", "0.00"),),
         status: str = "partially_refunded", cancelled: bool = False, edited: bool = False,
         presentment: tuple[str, str] | None = None, shop_total: str | None = None, days_ago: int = 1,
         shipping_complete: bool = True) -> ShipFeeOrderRecord:
    total = shop_total or items
    cur, amount = presentment or ("USD", total)
    return ShipFeeOrderRecord(
        order_id=oid, placed_at=NOW - timedelta(days=days_ago), financial_status=OrderFinancialStatus(status),
        cancelled=cancelled, edited=edited, refunded_usd=Decimal(refunded), lines_complete=True,
        item_value_usd=Decimal(items), line_discounts_usd=Decimal(discounts), kept_item_value_usd=Decimal(kept),
        units_ordered=units, units_kept=kept_units, shipping_complete=shipping_complete,
        shipping_lines=[ShippingCharge(code=c, original_usd=Decimal(o), charged_usd=Decimal(x)) for c, o, x in ship]
        if shipping_complete else [],
        presentment_currency=cur, total_shop_usd=Decimal(total), total_presentment=amount)


def _floor(oid: str, original: str, charged: str | None = None, code: str = "standard-ground") -> ShipFeeOrderRecord:
    return _rec(oid, items="40.00", kept="40.00", units=1, kept_units=1, refunded="0.00", status="paid",
                ship=((code, original, original if charged is None else charged),))


def _fx(oid: str, presentment: str, shop: str, cur: str = "CAD", day=sfx.DAY_CAD) -> ShipFeeOrderRecord:
    r = _rec(oid, items=shop, kept=shop, units=1, kept_units=1, refunded="0.00", status="paid", ship=(),
             presentment=(cur, presentment), shop_total=shop)
    return r.model_copy(update={"placed_at": day})


def _one(records, rules=RULES):
    (f,) = sf.detect(records, client_id="acme", rules=rules)
    assert hallucination_check(f) is None and labels_exceed_evidence(f.evidence_class, f.recoverable_value) is None
    assert f.leak_category == LeakCategory.SHIPPING_FEE_LEAK and f.customer_id == "not-collected"
    return f


# ---- the switch and the query ------------------------------------------------------------------------------

def test_orders_query_is_byte_identical_to_the_base():
    assert hashlib.sha256(m.ORDERS_QUERY.encode()).hexdigest() == ORDERS_QUERY_SHA256_AT_BASE


def test_shipping_fee_query_is_the_base_query_plus_three_selections_and_no_personal_field():
    q = m.ORDERS_QUERY_SHIPPING_FEE
    added = q.replace(m.ORDERS_QUERY.split("cancelledAt", 1)[0], "", 1)
    assert q.startswith(m.ORDERS_QUERY.split("nodes { legacyResourceId createdAt ", 1)[0])
    assert q.replace(m._SHIP_FEE_FIELDS, "", 1) == m.ORDERS_QUERY
    assert "presentmentCurrencyCode" in added and "shippingLines(first: 5)" in q and "totalPriceSet" in q
    words = set(re.findall(r"[A-Za-z_]+", q))
    assert not words & set(m.FORBIDDEN_FIELDS)
    for absent in ("transactions", "fees", "gateway", "title", "phone", "shippingAddress", "taxLines"):
        assert absent not in words


def test_switch_reads_exactly_one():
    assert shipping_fee_checks_enabled({"RR_STORE_SHIPPING_FEE_CHECKS_ENABLED": "1"})
    for v in ("", "0", "true", "yes", "11", " 2"):
        assert not shipping_fee_checks_enabled({"RR_STORE_SHIPPING_FEE_CHECKS_ENABLED": v})
    assert not shipping_fee_checks_enabled({})
    assert StoreService.from_env({})._ship_fee_enabled is False


def test_switch_off_sends_todays_query_and_keeps_the_snapshot_as_before(tmp_path):
    off = _service(tmp_path, _without_lane_n(sfx.planted()), enabled=False)
    off.sync("acme")
    assert {b["query"] for b in off.fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY}
    snap = json.loads(off.snapshot("acme"))
    assert set(snap) == {"client_id", "snapshot_id", "data_source", "orders", "coverage"}
    assert "shipping_fee" not in snap["coverage"] and sf.AGENT_ID not in snap["coverage"]["agents"]
    assert "shipping_fee_checks" not in off.status("acme")     # main's status keys (SN-4, AEGIS round 1)
    done = [e for e in off._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert "shipping_fee" not in done[0]["payload"]


def test_switch_off_snapshot_is_the_same_bytes_with_or_without_rules(tmp_path):
    raw = _without_lane_n(sfx.clean())
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    with_rules, without = _service(a, raw, enabled=False), _service(b, raw, enabled=False, rules=None)
    with_rules.sync("acme")
    without.sync("acme")
    assert with_rules.snapshot("acme") == without.snapshot("acme")


def test_switch_on_sends_the_shipping_fee_query_and_adds_records_rules_counts_and_coverage(tmp_path):
    on = _service(tmp_path, sfx.planted(), enabled=True)
    out = on.sync("acme")
    assert {b["query"] for b in on.fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY_SHIPPING_FEE}
    snap = json.loads(on.snapshot("acme"))
    assert out["snapshot_id"] == snap["snapshot_id"]
    assert snap["coverage"]["agents"][sf.AGENT_ID]["covered"] is True
    assert "transaction fees are not read" in snap["coverage"]["agents"][sf.AGENT_ID]["why"]
    counts = snap["coverage"]["shipping_fee"]
    assert counts["orders_checked"] == len(snap["shipping_fee"]) == len(sfx.planted()) - 1
    assert counts["left_out"] == {"test_order": 1} and counts["orders_shipping_incomplete"] == 1
    assert counts["orders_foreign_currency"] == 4
    assert ShippingFeeRules.model_validate(snap["shipping_fee_rules"]) == RULES
    assert on.status("acme")["shipping_fee_checks"] is True
    done = [e for e in on._ledger.events if e["event_type"] == "rr_store_read_completed"]
    assert done[0]["payload"]["shipping_fee"] == counts
    # the order agents' view is unchanged by the switch
    assert len(snap["orders"]) == json.loads(_off_snapshot(tmp_path))["coverage"]["counts"]["orders_analysed"]


def _off_snapshot(tmp_path) -> bytes:
    d = tmp_path / "off"
    d.mkdir()
    svc = _service(d, _without_lane_n(sfx.planted()), enabled=False)
    svc.sync("acme")
    return svc.snapshot("acme")


def test_switch_on_but_no_rule_configured_reads_and_serves_exactly_as_off(tmp_path):
    raw = _without_lane_n(sfx.planted())
    off_dir = tmp_path / "off"
    off_dir.mkdir()
    off = _service(off_dir, raw, enabled=False, rules=None)
    off.sync("acme")
    for i, rules in enumerate((None, {}, {"threshold_band_usd": "5.00", "fx_min_loss_bps": 50})):
        d = tmp_path / f"on{i}"
        d.mkdir()
        on = _service(d, raw, enabled=True, rules=rules)
        on.sync("acme")
        assert {b["query"] for b in on.fake.graphql_bodies} == {m.PREFLIGHT_QUERY, m.ORDERS_QUERY}, rules
        assert on.snapshot("acme") == off.snapshot("acme"), rules
        done = [e for e in on._ledger.events if e["event_type"] == "rr_store_read_completed"]
        assert "shipping_fee" not in done[0]["payload"]
    with pytest.raises(ValueError):
        coverage_entry(ShippingFeeRules())


def test_changing_the_rules_drops_the_snapshot_only_when_the_switch_is_on(tmp_path):
    cases = ((True, sfx.RULES, False), (True, None, False), (False, sfx.RULES, True), (False, None, True))
    for i, (enabled, before, kept) in enumerate(cases):
        d = tmp_path / str(i)
        d.mkdir()
        raw = sfx.planted() if enabled and before else _without_lane_n(sfx.planted())
        svc = _service(d, raw, enabled=enabled, rules=before)
        svc.sync("acme")
        tok = write_secret(d, "t", TOKEN)
        entry = conn("acme", "acme-store", tok)
        entry["shipping_fee_rules"] = {**sfx.RULES, "threshold_min_orders": 4}
        write_connections(d, [entry])
        if kept:
            assert svc.snapshot("acme")
        else:
            with pytest.raises(StoreError) as e:
                svc.snapshot("acme")
            assert e.value.code == "NOT_SYNCED"


def test_invalid_rules_in_the_connections_file_refuse_the_whole_file(tmp_path):
    for bad in ({**sfx.RULES, "fx_min_loss_bps": 0}, {**sfx.RULES, "unknown": 1},
                {**sfx.RULES, "paid_rate_floors": [{"code": "a", "floor_usd": "1.00"}] * 2},
                {**sfx.RULES, "fx_reference_rates": [{"currency": "USD", "date": "2026-10-20",
                                                      "usd_per_unit": "1.0"}]},
                {**sfx.RULES, "fx_reference_rates": [{"currency": "CAD", "date": "2026-02-30",
                                                      "usd_per_unit": "1.0"}]},
                {**sfx.RULES, "free_shipping_threshold_usd": 75}):
        svc = _service(tmp_path, [], enabled=True, rules=bad)
        with pytest.raises(StoreError) as e:
            svc.sync("acme")
        assert e.value.code == "STORE_CONFIG_INVALID", bad


def test_a_node_without_the_new_fields_or_with_an_unrequested_field_is_refused(tmp_path):
    for mutate in (lambda n: n.pop("shippingLines"),
                   lambda n: n["shippingLines"]["nodes"][0].update({"title": "Standard"}),
                   lambda n: n.update({"shippingAddress": {"zip": "00000"}}),
                   lambda n: n["totalPriceSet"].pop("presentmentMoney")):
        raw = sfx.planted()[:2]
        mutate(raw[0])
        d = tmp_path / str(id(mutate))
        d.mkdir()
        svc = _service(d, raw, enabled=True)
        with pytest.raises(StoreError) as e:
            svc.sync("acme")
        assert e.value.code == "STORE_RESPONSE_INVALID"


def test_translation_leaves_out_and_counts_what_it_cannot_read_exactly():
    raw = sfx.planted()[:3]
    raw[1]["shippingLines"]["nodes"][0]["originalPriceSet"] = {"shopMoney": {"amount": "1.001", "currencyCode": "USD"}}
    raw[2]["totalPriceSet"]["presentmentMoney"]["currencyCode"] = "EUR"
    dup = json.loads(json.dumps(raw[0]))
    nodes = [m.OrderNodeShipFee.model_validate_json(json.dumps(n)) for n in [*raw, dup]]
    recs, counts = translate_shipping_fee(nodes)
    assert [r.order_id for r in recs] == ["shopify-order-5101"]
    assert counts["left_out"] == {"duplicate_in_read": 1, "money_format_or_currency": 2}
    with pytest.raises(TypeError):
        translate_shipping_fee([m.OrderNode.model_validate_json(json.dumps(_without_lane_n(sfx.planted())[0]))])


def test_a_long_or_unprintable_rate_code_is_kept_as_empty_and_never_matches():
    raw = sfx.planted()[:1]
    raw[0]["shippingLines"]["nodes"][0]["code"] = "standard-ground\n"
    (r,) = _records(raw)
    assert r.shipping_lines[0].code == ""
    assert sf.detect([r], client_id="acme", rules=RULES) == []


# ---- SF-1 -------------------------------------------------------------------------------------------------

def test_sf1_below_floor_fires_at_floor_does_not():
    f = _one([_floor("o1", "4.99")])
    assert (f.methodology_id, f.evidence_class, f.recoverable_value.amount_usd) == (
        "ship_below_floor", EvidenceClass.ESTIMATED, Decimal("3.00"))
    assert (f.recoverable_value.classification.value, f.recoverable_value.confidence.value) == ("attributed", "medium")
    assert "'standard-ground'" in f.cause_description
    assert sf.detect([_floor("o2", "7.99")], client_id="acme", rules=RULES) == []
    assert sf.detect([_floor("o3", "7.98", code="other")], client_id="acme", rules=RULES) == []


def test_sf1_ignores_a_shipping_discount_cancelled_unpaid_and_incomplete_shipping():
    recs = [_floor("d", "9.99", "0.00"), _floor("c", "0.00").model_copy(update={"cancelled": True}),
            _floor("p", "0.00").model_copy(update={"financial_status": OrderFinancialStatus.PENDING}),
            _rec("i", shipping_complete=False, status="paid", refunded="0.00", kept="80.00", kept_units=2)]
    assert sf.detect(recs, client_id="acme", rules=RULES) == []
    assert sf.detect([_floor("o", "0.00")], client_id="acme", rules=ShippingFeeRules()) == []


def test_sf1_sums_lines_of_one_order():
    r = _rec("two", items="40.00", kept="40.00", units=1, kept_units=1, refunded="0.00", status="paid",
             ship=(("standard-ground", "1.00", "1.00"), ("standard-ground", "0.00", "0.00")))
    assert _one([r]).recoverable_value.amount_usd == Decimal("14.98")         # 6.99 + 7.99


# ---- SF-2 -------------------------------------------------------------------------------------------------

def _gamed(n: int, **kw) -> list[ShipFeeOrderRecord]:
    return [_rec(f"g{i}", **kw) for i in range(n)]


def test_sf2_needs_the_pattern_and_gives_the_standard_rate_as_an_estimate():
    assert sf.detect(_gamed(2), client_id="acme", rules=RULES) == []
    found = sf.detect(_gamed(3), client_id="acme", rules=RULES)
    assert len(found) == 3
    for f in found:
        assert (f.methodology_id, f.evidence_class, f.recoverable_value.amount_usd) == (
            "free_ship_threshold", EvidenceClass.ESTIMATED, Decimal("8.95"))
        assert "3 orders in this read" in f.cause_description and hallucination_check(f) is None


def test_sf2_waived_shipping_is_observed_and_no_standard_rate_is_unknown():
    waived = _gamed(3, ship=(("standard-ground", "7.99", "0.00"),))
    assert {(f.evidence_class, f.recoverable_value.amount_usd) for f in sf.detect(waived, client_id="acme",
                                                                                   rules=RULES)} == {
        (EvidenceClass.OBSERVED, Decimal("7.99"))}
    rules = RULES.model_copy(update={"standard_shipping_usd": None})
    for f in sf.detect(_gamed(3), client_id="acme", rules=rules):
        assert f.evidence_class == EvidenceClass.UNKNOWN and f.recoverable_value is None
        assert "$" not in f.cause_description and hallucination_check(f) is None


def test_sf2_band_edges_and_kept_value_edge():
    def run(**kw):
        return sf.detect(_gamed(3, **kw), client_id="acme", rules=RULES)
    assert len(run(items="75.00", kept="37.50")) == 3                      # subtotal exactly the threshold
    assert run(items="85.00", kept="42.50") == []                          # threshold + band is outside
    assert len(run(items="90.00", discounts="10.00", kept="45.00")) == 3   # subtotal after recorded discounts
    assert run(items="80.00", kept="75.00") == []                          # kept exactly the threshold: not below


def test_sf2_skips_edited_foreign_unrefunded_charged_and_fully_returned_orders():
    for kw in ({"edited": True}, {"refunded": "0.00"}, {"ship": (("free-over-75", "5.00", "5.00"),)},
               {"kept_units": 0, "kept": "0.00", "status": "refunded"}, {"ship": ()},
               {"presentment": ("CAD", "100.00")}):
        assert sf.detect(_gamed(3, **kw), client_id="acme", rules=RULES) == [], kw


# ---- SF-4 -------------------------------------------------------------------------------------------------

def test_sf4_loss_at_and_below_the_minimums():
    f = _one([_fx("x", "200.00", "140.00")])
    assert (f.methodology_id, f.evidence_class, f.recoverable_value.amount_usd) == (
        "fx_below_reference", EvidenceClass.ESTIMATED, Decimal("6.00"))
    assert "CAD" in f.cause_description and "0.73 USD" in f.cause_description
    assert sf.detect([_fx("y", "100.00", "72.01")], client_id="acme", rules=RULES) == []   # 0.99 < 1.00
    assert sf.detect([_fx("z", "100.00", "71.54")], client_id="acme", rules=RULES) == []   # 1.46 = 2.0%: not more
    assert len(sf.detect([_fx("v", "100.00", "71.53")], client_id="acme", rules=RULES)) == 1   # 1.47 > 2.0% (SN-2)
    assert sf.detect([_fx("w", "100.00", "71.55")], client_id="acme", rules=RULES) == []   # 1.45 < 2% of 73.00


def test_sf4_needs_a_rate_for_that_utc_day_and_never_fills_one_in():
    late = sfx.DAY_CAD.replace(hour=23, minute=59) + timedelta(minutes=2)     # next UTC day
    assert sf.detect([_fx("a", "200.00", "100.00", day=late)], client_id="acme", rules=RULES) == []
    assert sf.detect([_fx("b", "200.00", "100.00", cur="GBP")], client_id="acme", rules=RULES) == []


# ---- one finding per order, determinism, limits ------------------------------------------------------------

def test_one_finding_per_order_first_rule_with_a_figure_leads_and_names_the_other():
    r = _fx("both", "100.00", "100.00", cur="EUR", day=sfx.DAY_EUR).model_copy(update={"shipping_lines": [
        ShippingCharge(code="standard-ground", original_usd=Decimal("0.00"), charged_usd=Decimal("0.00"))]})
    f = _one([r])
    assert f.methodology_id == "ship_below_floor" and f.recoverable_value.amount_usd == Decimal("7.99")
    assert "also matched the currency-conversion rule" in f.cause_description
    assert "$8.00" not in f.cause_description


def test_detect_is_deterministic_and_refuses_two_records_for_one_order():
    recs = _records(sfx.planted())
    a = [f.model_dump(exclude={"detected_at"}) for f in sf.detect(recs, client_id="acme", rules=RULES)]
    b = [f.model_dump(exclude={"detected_at"}) for f in sf.detect(list(reversed(recs)) + recs[:3],
                                                                   client_id="acme", rules=RULES)]
    assert a == b
    with pytest.raises(ValueError):
        sf.detect([_floor("o", "1.00"), _floor("o", "2.00")], client_id="acme", rules=RULES)


def test_longest_causes_fit_the_finding_limit_and_huge_values_never_raise():
    code = "\U0001F600" * 64
    big = "999999999999.50"
    # each order keeps 0.01, so every figure is capped and its text carries the cap note (the longest text)
    usd = _rec("max-usd", items=big, kept="0.01", units=10**11, kept_units=1, refunded="999999999999.49",
               ship=((code, "0.00", "0.00"),) * 5)
    eur = _rec("max-eur", items=big, kept=big, units=10**11, kept_units=10**11, refunded="0.00", status="paid",
               ship=((code, "0.00", "0.00"),) * 5, presentment=("EUR", "9" * 9 + "." + "9" * 6),
               shop_total="0.01").model_copy(update={"placed_at": sfx.DAY_EUR})
    for standard in (None, "999999999999.99"):
        for floor in ("99999999999.99", "999999999999999.99"):
            rules = ShippingFeeRules(paid_rate_floors=[{"code": code, "floor_usd": floor}],
                                     fx_reference_rates=[{"currency": "EUR", "date": "2026-10-21",
                                                          "usd_per_unit": "999.9999999999"}],
                                     free_shipping_threshold_usd="999999999999.00", threshold_min_orders=1,
                                     standard_shipping_usd=standard)
            found = sf.detect([usd, eur], client_id="acme", rules=rules)
            assert {f.entity_id for f in found} <= {"max-usd", "max-eur"} and found
            for f in found:
                assert len(f.cause_description) <= CAUSE_DESCRIPTION_MAX_CHARS
                assert hallucination_check(f) is None
    huge = ShippingFeeRules(fx_reference_rates=[{"currency": "EUR", "date": "2026-10-21",
                                                 "usd_per_unit": "999999.9999999999"}])
    big_eur = eur.model_copy(update={"total_presentment": "1" * 15 + "." + "1" * 6})
    assert sf.detect([big_eur], client_id="acme", rules=huge) == []


# ---- the route ------------------------------------------------------------------------------------------------

@pytest.fixture()
def client():
    return TestClient(api.app)


def test_route_needs_auth_and_refuses_bad_input(client):
    rec = _floor("o1", "0.00").model_dump(mode="json")
    body = {"client_id": "acme", "shipping_fee": [rec], "rules": sfx.RULES}
    assert client.post(ROUTE, json=body).status_code == 401
    r = client.post(ROUTE, json=body, headers=AUTH)
    assert r.status_code == 200 and len(r.json()["findings"]) == 1
    assert client.post(ROUTE, json={"client_id": "acme", "shipping_fee": [rec]}, headers=AUTH).json() == {
        "findings": []}                                     # no rules: nothing configured, nothing found
    other = {**rec, "refunded_usd": "1.00"}
    for bad in ({**body, "client_id": "a|b"}, {**body, "shipping_fee": [rec, other]},
                {**body, "shipping_fee": [{**rec, "total_shop_usd": 5}]},
                {**body, "shipping_fee": [{**rec, "units_kept": 2}]},
                {**body, "shipping_fee": [{**rec, "shipping_complete": False}]},
                {**body, "shipping_fee": [{**rec, "total_presentment": "41.00"}]},
                {**body, "rules": {**sfx.RULES, "threshold_band_usd": "0.00"}},
                {**body, "rules": {**sfx.RULES, "extra": 1}}):
        r = client.post(ROUTE, json=bad, headers=AUTH)
        assert r.status_code == 422, (bad, r.text)
    assert len(client.post(ROUTE, json={**body, "shipping_fee": [rec, rec]}, headers=AUTH).json()["findings"]) == 1


# ---- end to end -----------------------------------------------------------------------------------------------

def _scan(client: TestClient, client_id: str) -> dict:
    """What a scan does with a snapshot carrying shipping-fee records (orchestrator-go's side is tested in
    store_shipping_fee_scan_test.go): the order agents on the orders, this agent on the records, then the report."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    r = client.post(ROUTE, json={"client_id": client_id, "shipping_fee": snap["shipping_fee"],
                                 "rules": snap["shipping_fee_rules"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    findings += r.json()["findings"]
    overlaps = {}
    if findings:
        overlaps = client.post("/correlation/overlaps", json={"findings": findings}, headers=AUTH).json()
    return {"scan_id": "1" * 32, "client_id": client_id, "data_source": f"shopify:{snap['snapshot_id']}",
            "as_of": NOW.isoformat(), "findings": findings, "overlapping_claims": overlaps,
            "non_live_data_source": False, "ledger_events_created": len(findings) + 2,
            "ledger_events_already_present": 0, "ledger_verify": {"valid": True},
            "store_snapshot_id": snap["snapshot_id"], "store_coverage": snap["coverage"],
            "agents_run": list(snap["coverage"]["agents"])}


def test_planted_store_end_to_end_finds_every_planted_case_with_evidence(client, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "STORE", _service(tmp_path, sfx.planted(), enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    mine = [f for f in scan["findings"] if f["agent_id"] == sf.AGENT_ID]
    got = {f["entity_id"]: (f["evidence_class"], (f["recoverable_value"] or {}).get("amount_usd"),
                            f["methodology_id"]) for f in mine}
    assert got == sfx.EXPECTED_PLANTED
    assert [f for f in scan["findings"] if f["agent_id"] != sf.AGENT_ID] == []
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == sf.AGENT_ID)
    assert row["covered"] and row["findings"] == 7
    assert row["observed_usd_in_window"] == "7.99" and row["estimated_usd_in_window"] == "42.88"
    assert not [p for p in rep["projections"] if p["agent_id"] == sf.AGENT_ID]
    md = rr_report.render_markdown(rep)
    assert "| Shipping and currency-conversion leaks | yes | 7 | $7.99 | est. $42.88 | — |" in md
    assert "### Shipping and currency-conversion leaks — order `shopify-order-5105`" in md
    assert "**$7.99** · evidence OBSERVED · labels observed/medium · quotable" in md
    checked = len(sfx.planted()) - 1                    # the test order is left out
    assert (f"The shipping and currency-conversion check read {checked} orders: {checked - 1} with shipping "
            f"(one has more shipping lines than a page), 4 paid in another currency. "
            f"Left out of it: 1 test order.") not in md
    assert (f"The shipping and currency-conversion check read {checked} orders: {checked - 1} with shipping, "
            f"4 paid in another currency. Left out of it: 1 test order.") in md


def test_clean_store_end_to_end_gives_zero_findings(client, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "STORE", _service(tmp_path, sfx.clean(), enabled=True))
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert scan["findings"] == []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Shipping and currency-conversion leaks | yes | 0 | — | — | — |" in md
    assert "No findings in the covered checks for this window." in md
