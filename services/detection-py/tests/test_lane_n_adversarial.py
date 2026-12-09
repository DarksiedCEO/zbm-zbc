"""Lane N tester (eng-leak-12): adversarial cases for the shipping-margin and FX checks, from the spec.

Most cases go through the real detect route (POST /agents/shipping-fee-leaks/detect) with hand-built records, the
way orchestrator-go forwards a snapshot's records; the Shopify-side money cases go through /stores/sync. Expected
figures are worked out by hand. Fake data only.
"""

from __future__ import annotations

import json
import random
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import api
from _store_fakes import money
from conftest import TEST_SERVICE_TOKEN
from test_lane_n_e2e import AGENT, AUTH, RULES, node, planted_nodes, scan
from test_lane_n_e2e import client, make_store  # noqa: F401  (fixtures)

DETECT = "/agents/shipping-fee-leaks/detect"
T0 = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)
assert AUTH == {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}


def rec(n: int, *, status: str = "paid", cancelled: bool = False, edited: bool = False, refunded: str = "0.00",
        items: str = "20.00", discounts: str = "0.00", kept: str | None = None, units: int = 1,
        kept_units: int | None = None, ship: list | None = None, ship_complete: bool = True,
        lines_complete: bool = True, cur: str = "USD", presentment: str | None = None, total: str | None = None,
        placed: datetime | str = T0) -> dict:
    """A shipping-fee record as the snapshot carries it. ``ship``: (code, pre-discount, charged) per line."""
    ship = [("std", "6.50", "6.50")] if ship is None else ship
    total = total if total is not None else "26.50"
    return {
        "order_id": f"shopify-order-{n}", "placed_at": placed if isinstance(placed, str) else placed.isoformat(),
        "financial_status": status, "cancelled": cancelled, "edited": edited, "refunded_usd": refunded,
        "lines_complete": lines_complete, "item_value_usd": items, "line_discounts_usd": discounts,
        "kept_item_value_usd": kept if kept is not None else items, "units_ordered": units,
        "units_kept": units if kept_units is None else kept_units, "shipping_complete": ship_complete,
        "shipping_lines": [{"code": c, "original_usd": o, "charged_usd": d} for c, o, d in ship],
        "presentment_currency": cur, "total_shop_usd": total,
        "total_presentment": presentment if presentment is not None else total,
    }


def gamed_rec(n: int, *, s: str = "55.00", kept: str = "27.50", discounts: str = "0.00", ship=("std", "6.50", "0.00"),
              **kw) -> dict:
    items = str(Decimal(s) + Decimal(discounts))
    base = {"status": "partially_refunded", "refunded": "10.00", "units": 2, "kept_units": 1, "items": items,
            "discounts": discounts, "kept": kept, "ship": [ship] if ship else [], "total": s}
    base.update(kw)
    return rec(n, **base)


@pytest.fixture
def api_client():
    return TestClient(api.app)


def detect(c: TestClient, records: list, rules: dict | None = RULES, raw: bytes | None = None):
    body = {"client_id": "acme", "shipping_fee": records}
    if rules is not None:
        body["rules"] = rules
    if raw is not None:
        return c.post(DETECT, content=raw, headers={**AUTH, "content-type": "application/json"})
    return c.post(DETECT, json=body, headers=AUTH)


def found(c: TestClient, records: list, rules: dict | None = RULES) -> dict:
    r = detect(c, records, rules)
    assert r.status_code == 200, r.text
    out = {}
    for f in r.json()["findings"]:
        assert f["agent_id"] == AGENT
        assert f["entity_id"] not in out
        rv = f["recoverable_value"]
        out[f["entity_id"]] = (f["methodology_id"], f["evidence_class"], rv["amount_usd"] if rv else None)
    return out


def oid(n: int) -> str:
    return f"shopify-order-{n}"


# ---- SF-2: threshold edges, the order exactly at the threshold, the pattern gate -------------------------------------

@pytest.mark.parametrize("s,discounts,kept,fires", [
    ("50.00", "0.00", "25.00", True),       # exactly at the threshold: threshold <= S
    ("59.99", "0.00", "29.99", True),       # just inside the band
    ("60.00", "0.00", "30.00", False),      # threshold + band: outside (S < threshold + band)
    ("49.99", "0.00", "24.99", False),      # under the threshold at checkout: free shipping was not earned by it
    ("52.00", "10.00", "31.00", True),      # S is net of Shopify's recorded line discounts (62.00 - 10.00)
    ("55.00", "0.00", "50.00", False),      # kept exactly at the threshold: not below it
    ("55.00", "0.00", "49.99", True),       # kept one cent below
])
def test_sf2_threshold_edges(api_client, s, discounts, kept, fires):
    recs = [gamed_rec(n, s=s, discounts=discounts, kept=kept) for n in (1, 2, 3)]
    got = found(api_client, recs)
    if fires:
        assert got == {oid(n): ("free_ship_threshold", "OBSERVED", "6.50") for n in (1, 2, 3)}
    else:
        assert got == {}


def test_sf2_order_exactly_at_threshold_without_refund_is_not_flagged(api_client):
    recs = [gamed_rec(n, s="50.00", kept="50.00", kept_units=2, status="paid", refunded="0.00") for n in (1, 2, 3)]
    assert found(api_client, recs) == {}


def test_sf2_pattern_gate(api_client):
    two = [gamed_rec(n) for n in (1, 2)]
    assert found(api_client, two) == {}
    assert found(api_client, two, {**RULES, "threshold_min_orders": 2}) == {
        oid(1): ("free_ship_threshold", "OBSERVED", "6.50"), oid(2): ("free_ship_threshold", "OBSERVED", "6.50")}
    # orders that do not qualify do not count toward the pattern
    noise = [gamed_rec(3, s="70.00", kept="35.00"), gamed_rec(4, status="paid", cancelled=True)]
    assert found(api_client, two + noise) == {}


def test_sf2_figure_by_kind_of_free_shipping(api_client):
    recs = [gamed_rec(1, ship=("std", "6.50", "0.00")),            # a discount waived 6.50: OBSERVED 6.50
            gamed_rec(2, ship=("free", "0.00", "0.00")),           # zero-priced rate: ESTIMATED standard 5.95
            gamed_rec(3, ship=("free", "0.00", "0.00"))]
    got = found(api_client, recs)
    assert got[oid(1)] == ("free_ship_threshold", "OBSERVED", "6.50")
    assert got[oid(2)] == ("free_ship_threshold", "ESTIMATED", "5.95")
    no_std = {k: v for k, v in RULES.items() if k != "standard_shipping_usd"}
    got = found(api_client, recs, no_std)
    assert got[oid(2)] == ("free_ship_threshold", "UNKNOWN", None)
    assert got[oid(1)] == ("free_ship_threshold", "OBSERVED", "6.50")


@pytest.mark.parametrize("change", [
    {"edited": True}, {"cur": "GBP", "presentment": "44.00"}, {"ship": None}, {"ship_complete": False, "ship": None},
    {"lines_complete": False, "items": "0.00", "kept": "0.00", "units": 0, "kept_units": 0, "discounts": "0.00"},
    {"status": "pending"}, {"status": "voided"}, {"cancelled": True},
])
def test_sf2_skips(api_client, change):
    """Edited, foreign-currency, no shipping (pickup/digital), incomplete, not-captured and cancelled orders."""
    recs = [gamed_rec(1, **change), gamed_rec(2), gamed_rec(3)]
    got = found(api_client, recs)
    assert oid(1) not in got
    assert oid(2) not in got     # with order 1 out, the pattern of 3 is not met


def test_shipping_only_partial_refund_is_not_threshold_gaming(api_client):
    """Shipping refunded, every unit kept: no unit was returned, so the threshold was never gamed."""
    recs = [gamed_rec(n, kept="55.00", kept_units=2, refunded="6.50", ship=("std", "6.50", "6.50"))
            for n in (1, 2, 3)]
    assert found(api_client, recs) == {}


# ---- SF-1: floor edges, discounts, pickup and digital ----------------------------------------------------------------

@pytest.mark.parametrize("orig,charged,want", [
    ("6.50", "6.50", None), ("6.49", "6.49", "0.01"), ("0.00", "0.00", "6.50"), ("6.51", "6.51", None),
    ("6.50", "0.00", None),        # build: a shipping discount on a correctly priced rate is a promotion (SN-3)
    ("3.00", "0.00", "3.50"),      # mispriced AND discounted: the pre-discount price is what is compared
])
def test_sf1_floor_edges(api_client, orig, charged, want):
    got = found(api_client, [rec(1, ship=[("std", orig, charged)])])
    assert got == ({oid(1): ("ship_below_floor", "ESTIMATED", want)} if want else {})


@pytest.mark.xfail(strict=True, reason="SN-3 in shipfee-findings.md (question): the spec flags shipping CHARGED "
                   "below the floor or zero on a paid-shipping order; the build compares the pre-discount price "
                   "only, so a paid rate charged 0.00 by a discount is never flagged by SF-1 outside the SF-2 pattern")
def test_sf1_paid_rate_charged_zero_by_a_discount_is_flagged_per_spec(api_client):
    got = found(api_client, [rec(1, ship=[("std", "6.50", "0.00")])])
    assert oid(1) in got


def test_sf1_lines_add_per_order_and_unlisted_codes_ignored(api_client):
    got = found(api_client, [rec(1, ship=[("std", "1.00", "1.00"), ("exp", "0.00", "0.00"), ("other", "0.00", "0.00"),
                                          ("", "0.00", "0.00")])])
    assert got == {oid(1): ("ship_below_floor", "ESTIMATED", "20.50")}      # 5.50 + 15.00


def test_sf1_evidence_names_only_the_lines_below_their_floor(api_client):
    """A line exactly at its floor is not below it and must not be cited as evidence."""
    r = detect(api_client, [rec(1, ship=[("std", "6.50", "6.50"), ("exp", "10.00", "10.00")])])
    (f,) = r.json()["findings"]
    assert f["recoverable_value"]["amount_usd"] == "5.00"
    assert "'exp'" in f["cause_description"] and "'std'" not in f["cause_description"]


@pytest.mark.parametrize("r", [
    rec(1, ship=[]),                                              # local pickup / digital: no shipping line
    rec(1, ship=[("digital", "0.00", "0.00")]),                   # a zero rate not on the paid list
    rec(1, ship=[], ship_complete=False),                         # more shipping lines than a page: not judged
    rec(1, ship=[("STD", "0.00", "0.00")]),                       # codes match exactly
])
def test_sf1_pickup_digital_and_unknown(api_client, r):
    assert found(api_client, [r]) == {}


# ---- SF-4: currencies, missing and zero rates, the UTC day, rounding -------------------------------------------------

GBP = {"currency": "GBP", "date": "2026-10-20", "usd_per_unit": "1.2500"}


@pytest.mark.parametrize("cur,presentment,total,want", [
    ("USD", "26.50", "26.50", None),            # shop and presentment currency match: never an FX finding
    ("GBP", "40.00", "49.01", None),            # 0.99
    ("GBP", "40.00", "48.99", "1.01"),          # just over both thresholds
    ("GBP", "400.00", "490.01", None),          # 9.99 but 199.8 bps
    ("GBP", "33.33", "40.00", "1.66"),          # 33.33 x 1.25 = 41.6625 -> 41.66 half-up; 41.66 - 40.00
    ("GBP", "100.00", "130.00", None),          # a gain is never a negative figure
])
def test_sf4_edges(api_client, cur, presentment, total, want):
    got = found(api_client, [rec(1, ship=[], cur=cur, presentment=presentment, total=total)])
    assert got == ({oid(1): ("fx_below_reference", "ESTIMATED", want)} if want else {})


@pytest.mark.xfail(strict=True, reason="SN-2 in shipfee-findings.md: the spec says the FX spread must lose MORE THAN "
                   "the threshold; the build fires AT the threshold (loss exactly 1.00 and exactly 200 bps)")
def test_sf4_loss_exactly_at_both_thresholds_is_not_more_than_them(api_client):
    got = found(api_client, [rec(1, ship=[], cur="GBP", presentment="40.00", total="49.00")])
    assert got == {}


def test_sf4_rounding_half_up_at_the_cent(api_client):
    rules = {**RULES, "fx_reference_rates": [{"currency": "GBP", "date": "2026-10-20", "usd_per_unit": "1.2345"}]}
    # 33.30 x 1.2345 = 41.10885 -> 41.11; loss 1.11 (270 bps)
    got = found(api_client, [rec(1, ship=[], cur="GBP", presentment="33.30", total="40.00")], rules)
    assert got == {oid(1): ("fx_below_reference", "ESTIMATED", "1.11")}
    # 10.10 x 1.2345 = 12.46845 -> 12.47 (half-up), loss 2.47 against 10.00
    got = found(api_client, [rec(1, ship=[], cur="GBP", presentment="10.10", total="10.00")], rules)
    assert got == {oid(1): ("fx_below_reference", "ESTIMATED", "2.47")}


def test_sf4_zero_decimal_currency(api_client):
    rules = {**RULES, "fx_reference_rates": [{"currency": "JPY", "date": "2026-10-20", "usd_per_unit": "0.0067"}]}
    got = found(api_client, [rec(1, ship=[], cur="JPY", presentment="15000", total="95.00")], rules)
    assert got == {oid(1): ("fx_below_reference", "ESTIMATED", "5.50")}      # 100.50 - 95.00


def test_sf4_uses_the_orders_utc_date(api_client):
    late_la = "2026-10-20T20:30:00-08:00"       # 2026-10-21 04:30 UTC: no GBP rate that day
    early_paris = "2026-10-21T00:30:00+02:00"   # 2026-10-20 22:30 UTC: the 10-20 rate applies
    recs = [rec(1, ship=[], cur="GBP", presentment="100.00", total="120.00", placed=late_la),
            rec(2, ship=[], cur="GBP", presentment="100.00", total="120.00", placed=early_paris)]
    assert found(api_client, recs) == {oid(2): ("fx_below_reference", "ESTIMATED", "5.00")}


def test_sf4_missing_rate_never_filled_from_a_nearby_day(api_client):
    recs = [rec(1, ship=[], cur="GBP", presentment="100.00", total="100.00", placed=T0 + timedelta(days=1)),
            rec(2, ship=[], cur="GBP", presentment="100.00", total="100.00", placed=T0 - timedelta(days=1)),
            rec(3, ship=[], cur="CAD", presentment="100.00", total="10.00")]
    assert found(api_client, recs) == {}


@pytest.mark.parametrize("rate", ["0", "0.0", "0.0000", "-1.25", "NaN", "Infinity", "1e3", "", " 1.25"])
def test_sf4_zero_negative_or_malformed_rate_is_refused_not_a_500(api_client, rate):
    rules = {**RULES, "fx_reference_rates": [{**GBP, "usd_per_unit": rate}]}
    r = detect(api_client, [rec(1, ship=[], cur="GBP", presentment="100.00", total="10.00")], rules)
    assert r.status_code == 422, (rate, r.status_code, r.text[:300])


def test_sf4_rate_as_json_number_is_refused(api_client):
    rules = {**RULES, "fx_reference_rates": [{**GBP, "usd_per_unit": 1.25}]}
    r = detect(api_client, [rec(1, ship=[], cur="GBP", presentment="100.00", total="10.00")], rules)
    assert r.status_code == 422


def test_usd_presentment_that_disagrees_with_the_shop_total_is_refused(api_client):
    r = detect(api_client, [rec(1, cur="USD", presentment="30.00", total="26.50")])
    assert r.status_code == 422


# ---- money: negative, float, NaN, huge at the route ------------------------------------------------------------------

@pytest.mark.parametrize("field,value", [
    ("refunded_usd", "-1.00"), ("item_value_usd", "-0.01"), ("total_shop_usd", "NaN"),
    ("total_shop_usd", "Infinity"), ("refunded_usd", 1.5), ("item_value_usd", 20),
    ("total_shop_usd", "1000000000000000.00"), ("total_presentment", "-5.00"), ("total_presentment", "1e5"),
    ("total_presentment", "NaN"), ("units_ordered", -1), ("units_ordered", 10**12),
])
def test_bad_record_money_is_refused_not_a_500(api_client, field, value):
    r = rec(1)
    r[field] = value
    resp = detect(api_client, [r])
    assert resp.status_code == 422, (field, value, resp.status_code, resp.text[:300])


@pytest.mark.parametrize("value", ["-1.00", "NaN", 0.1, "1000000000000000.00"])
def test_bad_shipping_line_money_is_refused(api_client, value):
    r = rec(1, ship=[("std", "1.00", "1.00")])
    r["shipping_lines"][0]["original_usd"] = value
    assert detect(api_client, [r]).status_code == 422


def test_json_nan_literal_body_is_refused(api_client):
    body = json.dumps({"client_id": "acme", "shipping_fee": [rec(1)], "rules": RULES}).replace('"26.50"', "NaN", 1)
    assert "NaN" in body
    assert detect(api_client, [], raw=body.encode()).status_code == 422


@pytest.mark.parametrize("rules_change", [
    {"free_shipping_threshold_usd": "-50.00"}, {"free_shipping_threshold_usd": "0.00"},
    {"free_shipping_threshold_usd": 50.0}, {"threshold_band_usd": "NaN"}, {"fx_min_loss_bps": 0},
    {"fx_min_loss_bps": 10_001}, {"threshold_min_orders": 0},
    {"paid_rate_floors": [{"code": "std", "floor_usd": "0.00"}]},
    {"paid_rate_floors": [{"code": "std", "floor_usd": "1.00"}, {"code": "std", "floor_usd": "2.00"}]},
    {"gateway_min_volume_usd": "1000.00"},       # SF-3 is not built: its knobs are refused, never silently ignored
])
def test_bad_rules_are_refused(api_client, rules_change):
    assert detect(api_client, [rec(1)], {**RULES, **rules_change}).status_code == 422


def test_huge_but_valid_amounts_stay_exact(api_client):
    big = "999999999999999.99"
    rules = {**RULES, "paid_rate_floors": [{"code": "std", "floor_usd": big}]}
    got = found(api_client, [rec(1, ship=[("std", "0.01", "0.01")])], rules)
    assert got == {oid(1): ("ship_below_floor", "ESTIMATED", "999999999999999.98")}
    got = found(api_client, [rec(1, ship=[("std", "0.00", "0.00")] * 5)], rules)
    assert set(got) == set() or got[oid(1)][2] in (None, "999999999999999.99"), got    # never over MAX_MONEY


# ---- order, repetition, duplicates ----------------------------------------------------------------------------------

def _mixed() -> list:
    return ([gamed_rec(n) for n in (1, 2, 3)] + [rec(4, ship=[("std", "0.00", "0.00")])]
            + [rec(5, ship=[], cur="GBP", presentment="100.00", total="120.00")]
            + [rec(n) for n in range(6, 40)])


def test_shuffled_order_and_reruns_give_identical_findings(api_client):
    base = detect(api_client, _mixed()).json()["findings"]
    assert len(base) == 5

    def canon(fs):
        return sorted(json.dumps({k: v for k, v in f.items() if k != "detected_at"}, sort_keys=True) for f in fs)
    for seed in range(5):
        recs = _mixed()
        random.Random(seed).shuffle(recs)
        assert canon(detect(api_client, recs).json()["findings"]) == canon(base), seed
    assert canon(detect(api_client, _mixed()).json()["findings"]) == canon(base)


def test_same_record_twice_counts_once_and_two_records_one_id_are_refused(api_client):
    recs = [gamed_rec(1), gamed_rec(1), gamed_rec(2)]
    assert found(api_client, recs) == {}          # only 2 distinct orders: the pattern of 3 is not met
    other = gamed_rec(1, s="56.00")
    assert detect(api_client, [gamed_rec(1), other]).status_code == 422


def test_idempotent_resync_same_snapshot_same_findings(client, make_store):  # noqa: F811
    svc = make_store(planted_nodes())
    a = scan(client)
    b = scan(client)
    assert a["store_snapshot_id"] == b["store_snapshot_id"]
    assert sorted(f["finding_id"] for f in a["findings"]) == sorted(f["finding_id"] for f in b["findings"])
    nodes = svc.fake.shops["acme-store"]
    random.Random(7).shuffle(nodes)
    c = scan(client)
    assert sorted(f["finding_id"] for f in c["findings"]) == sorted(f["finding_id"] for f in a["findings"])


# ---- Shopify-side money through /stores/sync ------------------------------------------------------------------------

def _sync(client, svc) -> tuple[int, dict]:  # noqa: F811
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    return r.status_code, r.json()


@pytest.mark.parametrize("mutate,reason", [
    (lambda n: n["shippingLines"]["nodes"][0].update(originalPriceSet=money("0.00", "CAD")),
     "money_format_or_currency"),                                   # a fee in another currency
    (lambda n: n["totalPriceSet"]["presentmentMoney"].update(currencyCode="EUR"), "money_format_or_currency"),
    (lambda n: n["shippingLines"]["nodes"][0].update(originalPriceSet=money("-5.00")), None),
    (lambda n: n["totalPriceSet"]["presentmentMoney"].update(amount="-1.00"), None),
    (lambda n: n["lineItems"]["nodes"][0].update(quantity=2, currentQuantity=2, originalUnitPriceSet=money(
        "999999999999999.99")), "money_out_of_range"),        # 2 x the largest amount: beyond the money range
])
def test_odd_shopify_money_is_left_out_never_found(client, make_store, mutate, reason):  # noqa: F811
    bad = node(1, ship=[("std", "0.00", "0.00")])
    mutate(bad)
    svc = make_store([bad, node(2, ship=[("std", "0.00", "0.00")])])
    status, body = _sync(client, svc)
    assert status == 200, body
    snap = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH).json()
    ids = {r["order_id"] for r in snap["shipping_fee"]}
    assert "shopify-order-5001" not in ids and "shopify-order-5002" in ids
    if reason:
        assert snap["coverage"]["shipping_fee"]["left_out"].get(reason) == 1
    findings = scan(client)["findings"]
    assert {f["entity_id"] for f in findings} == {"shopify-order-5002"}


@pytest.mark.parametrize("bad", [5.0, "NaN", "Infinity", "1e3", None])
def test_shopify_money_not_a_decimal_string_refuses_the_read(client, make_store, bad):  # noqa: F811
    n = node(1)
    n["shippingLines"]["nodes"][0]["originalPriceSet"]["shopMoney"]["amount"] = bad
    svc = make_store([n])
    status, body = _sync(client, svc)
    assert status == 502 and body["detail"]["reason"] == "STORE_RESPONSE_INVALID", body


# ---- scale ----------------------------------------------------------------------------------------------------------

def test_route_refuses_more_records_than_one_snapshot_holds(api_client):
    recs = [rec(n) for n in range(1, 1002)]
    r = detect(api_client, recs)
    assert r.status_code in (413, 422), r.status_code


def test_100k_orders_bounded_time_and_memory():
    from agents import shipping_fee_leaks
    from zbm_schema.shipping_fee import ShipFeeOrderRecord, ShippingFeeRules
    rules = ShippingFeeRules.model_validate_json(json.dumps(RULES))
    proto = [gamed_rec(0), rec(0, ship=[("std", "0.00", "0.00")]),
             rec(0, ship=[], cur="GBP", presentment="100.00", total="120.00"), rec(0)]
    records = []
    for i in range(100_000):
        d = dict(proto[i % 4])
        d["order_id"] = oid(i + 1)
        records.append(ShipFeeOrderRecord.model_validate(d))
    tracemalloc.start()
    t = time.perf_counter()
    out = shipping_fee_leaks.detect(records, client_id="acme", rules=rules)
    elapsed = time.perf_counter() - t
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert len(out) == 75_000          # every gamed, below-floor and FX order; the plain ones are clean
    assert elapsed < 90, elapsed                     # measured ~22 s traced on the 2-core build box (linear)
    assert peak < 512 * 1024 * 1024, peak            # measured ~175 MiB peak inside detect
