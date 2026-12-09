"""Lane S: the inventory-leaks check (docs/rr/inventory-leaks.md). Builder's tests; fake data only, no network.

Path covered end to end: fake Shopify -> /stores/sync -> /stores/snapshot -> /agents/inventory-leaks/detect (and the
order agents) -> /correlation/overlaps -> rr_report.build_report / render_markdown, with both switches on; and either
switch off, pinned byte for byte against what base 87e98a58 gives for the same fake store (MAIN_OFF_FINGERPRINT).

Re-pinning MAIN_OFF_FINGERPRINT (only if _inventory_fixtures.planted_* change): extract base 87e98a58's
services/detection-py/src and tests/_store_fakes.py with ``git archive``, copy tests/_inventory_fixtures.py next to
them, and run ``_inventory_fixtures.off_fingerprint(tmpdir, StoreService, service_kw={}, flag=False)`` with that src
first on sys.path; never compute it from this lane's code."""

from __future__ import annotations

import hashlib
import itertools
import json
import random

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _inventory_fixtures import (INVENTORY_SCOPES, PLANTED_EXPECTED, InventoryShopify, clean_orders, clean_variants,
                                 line, many_orders_of, off_fingerprint, planted_orders, planted_variants, vnode)
from _store_fakes import NOW, TOKEN, TOKEN_B, AllowCompliance, Clock, MemoryLedger, conn, order, write_connections
from _store_fakes import write_secret
from agents import inventory_leaks as il
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check as hallucination_check
from store_connector import shopify_client as sc
from store_connector import shopify_models as m
from store_connector.config import inventory_checks_enabled
from store_connector.reasons import StoreError
from store_connector.service import StoreService
from zbm_schema import EvidenceClass, LeakCategory
from zbm_schema.inventory import (INV1, INV2, INV3, INVENTORY_CHECKS, INVENTORY_GAP_SPECS, INVENTORY_READ_STATS,
                                  MAX_ORDERS_NAMED, InventoryCountsError, InventoryInput, InventoryVariantRecord,
                                  Policy, canonical_numeric_id, check_inventory_counts, inventory_gaps,
                                  inventory_rules)
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS

AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/inventory-leaks/detect"
AGENT = il.AGENT_ID
MAIN_ORDERS_QUERY_SHA256 = "d0a898aaff1b13067939d71d7ffe3c996f1dbe45a26064d6ca606f415a7da7f4"   # base 87e98a58
# off_fingerprint(..., flag=False) computed with base 87e98a58's src (see the module docstring), Dec 9 2026.
MAIN_OFF_FINGERPRINT = {
    "sync": "4c621b52ee1f1e03120937032150dd33f7bb3aeed65567f3f15353950b61a7e4",
    "snapshot": "9134a295e80da15036f8da16f2bef65047ac619210f4e7e292d172aec9a219a1",
    "status": "535aa2a9f2b36b20154bc73c13a3c59e6c02692ab049c1d226bda75002411e52",
    "ledger": "bd98556f6a5eb55caa6d998e71aabcce8a07b8380b3568de0fecb992faeaa79f",
    "queries": "a694fbc23d2db8162943a523b9dc910524e07f46e7f0eaeb5a210946857a8940",
}
FAKE_EMAIL = "jane.doe.odd@example.com"


def _r(n: int = 1, *, online: bool = True, buyable: bool = False, policy: Policy = Policy.DENY,
       available: int | None = 0, incoming: int | None = 0, coll: bool = False, orders: int = 1,
       units: int | None = None, ids: list[int] | None = None) -> InventoryVariantRecord:
    ids = [5000 + i for i in range(1, min(orders, MAX_ORDERS_NAMED) + 1)] if ids is None else ids
    return InventoryVariantRecord(
        variant_id=f"shopify-variant-{n}", product_id=f"shopify-product-{n}", on_sale_online=online,
        available_for_sale=buyable, policy=policy, available=available, incoming=incoming, in_collection=coll,
        orders_in_window=orders, units_in_window=orders if units is None else units,
        order_ids=[f"shopify-order-{i}" for i in ids])


def _no_figure(f) -> None:
    assert f.evidence_class == EvidenceClass.UNKNOWN and f.recoverable_value is None
    assert "$" not in f.cause_description and hallucination_check(f) is None
    assert f.leak_category == LeakCategory.INVENTORY_LEAK and f.customer_id == "not-collected"
    assert len(f.cause_description) <= CAUSE_DESCRIPTION_MAX_CHARS


# ---- the rules ---------------------------------------------------------------------------------------------------

def test_inv1_out_of_stock_still_sold_or_in_a_collection():
    (f,) = il.detect([_r(available=0, orders=2, units=3)], client_id="acme")
    assert f.methodology_id == INV1 and f.entity_type.value == "product_variant"
    assert "cannot be bought now" in f.cause_description and "2 orders of the read window included it (3 units)" \
        in f.cause_description
    _no_figure(f)
    (g,) = il.detect([_r(available=-0, orders=0, coll=True)], client_id="acme")
    assert g.methodology_id == INV1 and "in a collection" in g.cause_description


@pytest.mark.parametrize("change", [{"online": False}, {"buyable": True}, {"available": 1}, {"available": None},
                                    {"orders": 0, "coll": False}])
def test_inv1_needs_every_condition(change):
    assert INV1 not in inventory_rules(_r(**{"available": 0, **change}))


def test_inv2_oversold_names_orders_newest_first_and_counts_the_rest():
    rec = _r(available=-4, buyable=True, orders=25, units=30, ids=list(range(5025, 5015, -1)))
    (f,) = il.detect([rec], client_id="acme")
    assert f.methodology_id == INV2
    assert "4 units more were sold than the store had while its policy denies selling past zero" in f.cause_description
    assert "newest first: shopify-order-5025, shopify-order-5024" in f.cause_description
    assert "shopify-order-5016 and 15 more." in f.cause_description
    assert "does not show which orders took them" in f.cause_description
    _no_figure(f)


def test_inv2_unknown_policy_is_not_read_as_continue_and_continue_or_zero_is_not_oversold():
    (f,) = il.detect([_r(available=-1, buyable=True, policy=Policy.UNKNOWN)], client_id="acme")
    assert f.methodology_id == INV2 and "is not a value this check knows" in f.cause_description
    assert INV2 not in inventory_rules(_r(available=-1, policy=Policy.CONTINUE, incoming=3))
    assert INV2 not in inventory_rules(_r(available=0, buyable=True))
    assert INV2 not in inventory_rules(_r(available=None, buyable=True))


def test_inv3_continue_with_nothing_on_the_way():
    (f,) = il.detect([_r(available=6, buyable=True, policy=Policy.CONTINUE, incoming=0, orders=0)], client_id="acme")
    assert f.methodology_id == INV3 and "keeps selling when out of stock" in f.cause_description
    _no_figure(f)
    for change in ({"incoming": None}, {"incoming": 1}, {"online": False}, {"policy": Policy.DENY},
                   {"policy": Policy.UNKNOWN}):
        assert INV3 not in inventory_rules(_r(**{"available": 6, "buyable": True, "policy": Policy.CONTINUE,
                                                 "orders": 0, **change}))


def test_a_variant_several_rules_name_is_one_finding():
    (f,) = il.detect([_r(available=-2, orders=1)], client_id="acme")
    assert f.methodology_id == "inv_oversold_and_out"
    (g,) = il.detect([_r(available=0, policy=Policy.CONTINUE, incoming=0)], client_id="acme")
    assert g.methodology_id == "inv_out_and_continue"
    assert set(il.METHODOLOGY) == set(il.METHODOLOGY_IDS) and set(INVENTORY_CHECKS) == {INV1, INV2, INV3}


def test_a_clean_variant_gives_nothing():
    assert il.detect([_r(available=5, buyable=True)], client_id="acme") == []


def test_no_finding_ever_carries_a_figure_random():
    rnd = random.Random(20261209)
    for _ in range(400):
        orders = rnd.choice([0, 1, 3, 40])
        rec = _r(n=rnd.randint(1, 10**6), online=rnd.random() < .7, buyable=rnd.random() < .5,
                 policy=rnd.choice(list(Policy)), available=rnd.choice([None, -10**9, -3, 0, 2, 10**9]),
                 incoming=rnd.choice([None, 0, 4]), coll=rnd.random() < .5, orders=orders,
                 units=orders * rnd.randint(1, 5))
        for f in il.detect([rec], client_id="acme"):
            _no_figure(f)


def test_the_longest_cause_fits_the_limit():
    big = 10**19
    rec = InventoryVariantRecord(
        variant_id=f"shopify-variant-{big}", product_id=f"shopify-product-{big}", on_sale_online=True,
        available_for_sale=False, policy=Policy.UNKNOWN, available=-10**9, incoming=0, in_collection=True,
        orders_in_window=10**6, units_in_window=10**15, order_ids=[f"shopify-order-{big + i}" for i in range(10)])
    for policy in Policy:
        for f in il.detect([rec.model_copy(update={"policy": policy})], client_id="acme"):
            _no_figure(f)


def test_record_models_refuse_impossible_records():
    for bad in ({"ids": [5001, 5001], "orders": 2}, {"ids": [5001, 5002], "orders": 1}, {"orders": 1, "units": 0}):
        with pytest.raises(ValueError):
            _r(**bad)
    with pytest.raises(ValueError):
        InventoryInput(variants=[_r(1), _r(1)])
    for field, value in (("variant_id", "shopify-variant-01"), ("product_id", "shopify-product-0"),
                         ("policy", "deny"), ("available", 10**9 + 1), ("incoming", -1)):
        with pytest.raises(ValueError):
            InventoryVariantRecord.model_validate_json(json.dumps({**_r().model_dump(mode="json"), field: value}))
    assert canonical_numeric_id("0123") is None and canonical_numeric_id("0") is None
    assert canonical_numeric_id(123) is None and canonical_numeric_id("123") == "123"


# ---- the gap list ------------------------------------------------------------------------------------------------

def test_every_gap_names_only_real_checks():
    for gap in INVENTORY_GAP_SPECS.values():
        assert gap.kind in ("count", "reason") and gap.skips and set(gap.skips) <= set(INVENTORY_CHECKS)
    assert not set(INVENTORY_GAP_SPECS) & INVENTORY_READ_STATS


def test_gap_sentences_wrong_kinds_and_unknown_keys():
    assert inventory_gaps({"variants_policy_unknown": 2, "variants_truncated_by": None, "variants_read": 5}) == [
        "2 variants came back with a selling policy this version does not know, so they were not checked for "
        "selling past zero with no stock on the way (INV-3)"]
    assert inventory_gaps({"something_new": 3})[-1].startswith("1 other read gaps")
    for bad in ({"variants_bad_record": -1}, {"variants_bad_record": True}, {"variants_read": "5"},
                {"variants_truncated_by": " "}, {"read_failed": True}, {"orders_truncated_by": 1.5}):
        with pytest.raises(InventoryCountsError):
            inventory_gaps(bad)
    with pytest.raises(RuntimeError):
        check_inventory_counts({"not_classified": 0})


# ---- the connector: switches, scopes, records --------------------------------------------------------------------

def _service(tmp_path, orders: list, variants: list, *, env: bool = True, flag: bool = True, scopes=INVENTORY_SCOPES,
             fake=None, **fake_kw) -> tuple[StoreService, InventoryShopify]:
    fake = fake or InventoryShopify(orders=orders, variants=variants, scopes=scopes, **fake_kw)
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    if flag:
        c["inventory_reads"] = True
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), new_sync_id=lambda: "sync-1", inventory_checks_enabled=env)
    return svc, fake


def _snap(svc: StoreService, client_id: str = "acme") -> dict:
    return json.loads(svc.snapshot(client_id))


def test_main_orders_query_is_unchanged_and_no_query_asks_for_customer_data():
    assert hashlib.sha256(m.ORDERS_QUERY.encode()).hexdigest() == MAIN_ORDERS_QUERY_SHA256
    assert m.ORDERS_QUERY_INVENTORY == m.ORDERS_QUERY.replace("nodes { sku quantity ",
                                                              "nodes { sku quantity variant { legacyResourceId } ")
    for q in (m.ORDERS_QUERY_INVENTORY, m.INVENTORY_VARIANTS_QUERY):
        for forbidden in m.FORBIDDEN_FIELDS:
            assert f" {forbidden} " not in q and f"{{ {forbidden}" not in q, forbidden
    assert "mutation" not in m.INVENTORY_VARIANTS_QUERY.lower() and "$" not in m.INVENTORY_VARIANTS_QUERY.replace(
        "$first", "").replace("$after", "")


@pytest.mark.parametrize("env,flag", [(False, False), (False, True), (True, False)])
def test_either_switch_off_is_byte_identical_to_main(tmp_path, env, flag):
    assert off_fingerprint(tmp_path, StoreService, service_kw={"inventory_checks_enabled": env},
                           flag=flag) == MAIN_OFF_FINGERPRINT


def test_switch_off_sends_only_main_queries_and_status_has_no_inventory_key(tmp_path):
    svc, fake = _service(tmp_path, planted_orders(), planted_variants(), env=False, flag=True,
                         scopes=("read_orders",))
    svc.sync("acme")
    assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]
    assert fake.variant_queries == 0 and "inventory_checks" not in svc.status("acme")
    snap = _snap(svc)
    assert "inventory" not in snap and "inventory" not in snap["coverage"] and AGENT not in snap["coverage"]["agents"]


def test_switch_on_requires_both_scopes_and_still_refuses_write_and_excess(tmp_path):
    for scopes, code in ((("read_orders",), "STORE_SCOPE_MISSING"),
                         (("read_orders", "read_inventory"), "STORE_SCOPE_MISSING"),
                         ((*INVENTORY_SCOPES, "write_inventory"), "STORE_TOKEN_HAS_WRITE_SCOPE"),
                         ((*INVENTORY_SCOPES, "read_customers"), "STORE_TOKEN_EXCESS_SCOPE")):
        svc, fake = _service(tmp_path, planted_orders(), planted_variants(), scopes=scopes)
        with pytest.raises(StoreError) as e:
            svc.sync("acme")
        assert e.value.code == code
        assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY]     # no order was read
    for extra in ("read_products", "read_inventory"):
        with pytest.raises(StoreError) as e:
            sc.check_scopes({"read_orders", extra})
        assert e.value.code == "STORE_TOKEN_EXCESS_SCOPE"                            # off: exactly as on main


def test_switch_reads_from_the_environment():
    assert inventory_checks_enabled({"RR_STORE_INVENTORY_CHECKS_ENABLED": "1"})
    for v in ("", "0", "true", "yes", " 2", "11"):
        assert not inventory_checks_enabled({"RR_STORE_INVENTORY_CHECKS_ENABLED": v})
    assert not inventory_checks_enabled({})
    assert not StoreService.from_env({})._inventory_enabled
    assert StoreService.from_env({"RR_STORE_INVENTORY_CHECKS_ENABLED": "1"})._inventory_enabled


PLANTED_COUNTS = {"lines_no_variant": 1, "lines_read": 9, "lines_variant_unreadable": 1, "orders_out_of_scope": 2,
                  "orders_read": 9, "orders_truncated_by": None, "variant_records": 6, "variants_incoming_unread": 1,
                  "variants_judged": 13, "variants_offered_online": 12, "variants_policy_unknown": 1,
                  "variants_quantity_missing": 1, "variants_read": 14, "variants_tracked": 13,
                  "variants_truncated_by": None, "variants_untracked": 1}


def test_switch_on_builds_records_counts_coverage_and_ledger(tmp_path):
    svc, fake = _service(tmp_path, planted_orders(), planted_variants())
    out = svc.sync("acme")
    assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY_INVENTORY,
                                                         m.INVENTORY_VARIANTS_QUERY]
    snap = _snap(svc)
    recs = {r["variant_id"]: r for r in snap["inventory"]["variants"]}
    assert set(recs) == set(PLANTED_EXPECTED)
    assert recs["shopify-variant-9002"]["order_ids"] == ["shopify-order-5002", "shopify-order-5003",
                                                         "shopify-order-5009"]
    assert (recs["shopify-variant-9002"]["orders_in_window"], recs["shopify-variant-9002"]["units_in_window"]) == (3, 7)
    assert recs["shopify-variant-9001"]["units_in_window"] == 2          # order 5008's odd line is not counted
    assert snap["coverage"]["inventory"] == PLANTED_COUNTS
    row = snap["coverage"]["agents"][AGENT]
    assert row["covered"] is True and "Not checked" in row["why"] and "menu links are not read" in row["why"]
    done = [e for e in svc._ledger.events if e["event_type"] == "rr_store_read_completed"][0]
    assert done["payload"]["inventory"] == PLANTED_COUNTS and out["snapshot_id"] == snap["snapshot_id"]
    assert svc.status("acme")["inventory_checks"] is True
    for key in ("customer", "email", "sku", "SKU-", "onlineStoreUrl", "example.com", "gid://", "Collection"):
        assert key not in json.dumps(snap["inventory"])               # no store text, no URL kept


def test_order_ids_are_the_newest_ten(tmp_path):
    svc, _ = _service(tmp_path, many_orders_of(9002, 14), planted_variants())
    svc.sync("acme")
    rec = next(r for r in _snap(svc)["inventory"]["variants"] if r["variant_id"] == "shopify-variant-9002")
    assert rec["orders_in_window"] == 14 and rec["order_ids"] == [f"shopify-order-{5000 + i}" for i in range(1, 11)]


# ---- one odd record never fails the sync -------------------------------------------------------------------------

def _odd_variants() -> list:
    good = vnode(9001, 8001, available=0)
    extra = {**vnode(9021, 8021, available=-1), "customer": {"email": FAKE_EMAIL}}
    string_qty = {**vnode(9022, 8022), "inventoryQuantity": "-7"}
    missing = vnode(9023, 8023)
    del missing["inventoryItem"]
    lower = {**vnode(9024, 8024), "inventoryPolicy": f"deny {FAKE_EMAIL}"}
    lead_zero = vnode(9025, 8025, available=-2)
    lead_zero["legacyResourceId"] = "09025"
    huge = {**vnode(9026, 8026), "inventoryQuantity": 10**12}
    return [good, extra, string_qty, missing, lower, lead_zero, huge, FAKE_EMAIL, None, [1, 2]]


def test_odd_variants_are_counted_never_echoed_and_the_sync_keeps_going(tmp_path):
    svc, _ = _service(tmp_path, planted_orders(), _odd_variants())
    out = svc.sync("acme")
    snap = _snap(svc)
    c = snap["coverage"]["inventory"]
    assert c["variants_read"] == 10 and c["variants_bad_record"] == 9 and c["variants_judged"] == 1
    assert [r["variant_id"] for r in snap["inventory"]["variants"]] == ["shopify-variant-9001"]
    assert snap["coverage"]["agents"][AGENT]["covered"] is True and len(snap["orders"]) > 0
    everything = svc.snapshot("acme").decode() + json.dumps(svc._ledger.events) + json.dumps(out) \
        + json.dumps(svc.status("acme"))
    assert FAKE_EMAIL not in everything and "-7" not in json.dumps(c)


@pytest.mark.parametrize("raw", ["__missing__", {"legacyResourceId": 9001}, {"legacyResourceId": "9001", "x": 1},
                                 {"legacyResourceId": FAKE_EMAIL}, [{"legacyResourceId": "9001"}], "9001",
                                 {"legacyResourceId": "1" * 21}])
def test_an_odd_line_variant_costs_only_that_line(tmp_path, raw):
    li = line(9001, 1)
    if raw == "__missing__":
        del li["variant"]                    # never read as null (MRG-T2): unreadable, not "no variant"
    else:
        li["variant"] = raw
    orders = [order(1, lines=[li]), order(2, lines=[line(9001, 2)])]
    svc, _ = _service(tmp_path, orders, planted_variants())
    svc.sync("acme")
    snap = _snap(svc)
    c = snap["coverage"]["inventory"]
    assert c["lines_variant_unreadable"] == 1 and c["lines_no_variant"] == 0 and len(snap["orders"]) == 2
    rec = next(r for r in snap["inventory"]["variants"] if r["variant_id"] == "shopify-variant-9001")
    assert rec["order_ids"] == ["shopify-order-5002"] and rec["units_in_window"] == 2
    assert FAKE_EMAIL not in svc.snapshot("acme").decode()
    assert "a variant we could not read" in " ".join(inventory_gaps(c))


@pytest.mark.parametrize("page", [None, {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": "x"},
                                  {"pageInfo": {"hasNextPage": False}, "nodes": [], "extra": FAKE_EMAIL},
                                  {"nodes": []}])
def test_a_malformed_variants_page_is_not_covered_and_the_orders_still_sync(tmp_path, page):
    svc, fake = _service(tmp_path, planted_orders(), planted_variants())
    fake.variant_pages = lambda i, v: page
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["inventory"] == {"variants": []}
    assert snap["coverage"]["inventory"] == {"read_failed": "STORE_RESPONSE_INVALID"}
    assert snap["coverage"]["agents"][AGENT]["covered"] is False and len(snap["orders"]) == 6
    assert FAKE_EMAIL not in svc.snapshot("acme").decode()


@pytest.mark.parametrize("code,reason", [("ACCESS_DENIED", "STORE_AUTH_REFUSED"),
                                         ("SOMETHING_ELSE", "STORE_RESPONSE_INVALID")])
def test_a_failed_variant_read_is_not_covered_but_the_orders_still_sync(tmp_path, code, reason):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), variant_errors=[code])
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["inventory"] == {"variants": []} and snap["coverage"]["inventory"] == {"read_failed": reason}
    row = snap["coverage"]["agents"][AGENT]
    assert row["covered"] is False and "no inventory check ran" in row["why"] and len(snap["orders"]) == 6


def test_a_failure_on_page_two_keeps_nothing_from_page_one(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "INVENTORY_VARIANTS_PAGE_SIZE", 5)
    svc, fake = _service(tmp_path, planted_orders(), planted_variants())
    first = fake._page

    def pages(i, v):
        if i == 0:
            return json.loads(first("productVariants", planted_variants(), v).content)["data"]["productVariants"]
        return {"pageInfo": {"hasNextPage": False, "endCursor": None}}
    fake.variant_pages = pages
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["inventory"] == {"variants": []} and snap["coverage"]["agents"][AGENT]["covered"] is False


def test_a_truncated_variant_read_is_not_covered(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "MAX_INVENTORY_VARIANTS", 4)
    monkeypatch.setattr(m, "INVENTORY_VARIANTS_PAGE_SIZE", 2)
    svc, _ = _service(tmp_path, planted_orders(), planted_variants())
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["coverage"]["inventory"]["variants_truncated_by"] == "max_variants"
    assert snap["coverage"]["inventory"]["variants_read"] == 4
    assert snap["coverage"]["agents"][AGENT]["covered"] is False


def test_the_cost_budget_spent_by_the_orders_read_is_not_covered(tmp_path):
    fake = InventoryShopify(orders=planted_orders(), variants=planted_variants())
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN), max_cost_points=1000)
    c["inventory_reads"] = True
    original = fake._page

    def costly(key, nodes, v):
        resp = original(key, nodes, v)
        body = json.loads(resp.content)
        body["extensions"]["cost"]["actualQueryCost"] = 1000
        return fake.json(body)
    fake._page = costly
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), inventory_checks_enabled=True)
    svc.sync("acme")
    snap = _snap(svc)
    assert snap["coverage"]["inventory"]["variants_truncated_by"] == "cost_budget"
    assert snap["coverage"]["agents"][AGENT]["covered"] is False and fake.variant_queries == 0


def test_a_store_with_nothing_judged_is_not_covered_never_clean(tmp_path):
    variants = [vnode(9001 + i, 8001, available=-1, tracked=False) for i in range(3)]
    svc, _ = _service(tmp_path, planted_orders(), variants)
    svc.sync("acme")
    snap = _snap(svc)
    row = snap["coverage"]["agents"][AGENT]
    assert row["covered"] is False and "no variant with tracked stock could be judged" in row["why"]
    svc2, _ = _service(tmp_path, [], [])
    svc2.sync("acme")
    assert _snap(svc2)["coverage"]["agents"][AGENT]["covered"] is False


def test_records_over_the_cap_are_counted(tmp_path, monkeypatch):
    import store_connector.inventory as si
    monkeypatch.setattr(si, "MAX_INVENTORY_RECORDS", 2)
    svc, _ = _service(tmp_path, planted_orders(), planted_variants())
    svc.sync("acme")
    c = _snap(svc)["coverage"]["inventory"]
    assert c["variant_records"] == 2 and c["variant_records_over_cap"] == 4


def test_orders_cut_short_and_lines_over_cap_are_gaps(tmp_path):
    orders = [order(i, more_lines=(i == 1), lines=[line(9002, 1)]) for i in range(1, 6)]
    fake = InventoryShopify(orders=orders, variants=planted_variants())
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN), max_orders=3)
    c["inventory_reads"] = True
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), inventory_checks_enabled=True)
    svc.sync("acme")
    c = _snap(svc)["coverage"]["inventory"]
    assert c["orders_truncated_by"] == "max_orders" and c["orders_lines_over_cap"] == 1
    gaps = " ".join(inventory_gaps(c))
    assert "the orders read stopped before the start of the window" in gaps and "more lines than one page" in gaps


def test_kill_switch_during_the_variant_read_stops_the_whole_sync(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "INVENTORY_VARIANTS_PAGE_SIZE", 2)
    kill = tmp_path / "KILL"
    fake = InventoryShopify(orders=planted_orders(), variants=planted_variants())
    original = fake._page

    def page(key, nodes, v):
        if key == "productVariants":
            kill.write_text("x")
        return original(key, nodes, v)
    fake._page = page
    c = conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))
    c["inventory_reads"] = True
    svc = StoreService(connections_file=write_connections(tmp_path, [c]), ledger=MemoryLedger(), kill_file=str(kill),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), inventory_checks_enabled=True)
    with pytest.raises(StoreError) as e:
        svc.sync("acme")
    assert e.value.code == "STORE_READS_DISABLED" and svc.status("acme")["snapshot_id"] is None


def test_turning_the_connection_flag_off_drops_the_held_snapshot(tmp_path):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants())
    svc.sync("acme")
    assert svc.status("acme")["snapshot_id"]
    write_connections(tmp_path, [conn("acme", "acme-store", write_secret(tmp_path, "t", TOKEN))])
    assert svc.status("acme")["snapshot_id"] is None
    with pytest.raises(StoreError) as e:
        svc.snapshot("acme")
    assert e.value.code == "NOT_SYNCED"


# ---- end to end through the real routes ---------------------------------------------------------------------------

@pytest.fixture
def client():
    return TestClient(api.app)


def _scan(client: TestClient, client_id: str) -> dict:
    """What a scan does with a snapshot that carries inventory records (orchestrator-go does the same: see
    docs/rr/wiring-lane-s.md): the order agents on the orders, this agent on the inventory, correlation, report."""
    r = client.post("/stores/snapshot", json={"client_id": client_id}, headers=AUTH)
    assert r.status_code == 200, r.text
    snap = r.json()
    findings = []
    for path in ("/agents/affiliate-coupon-extension/detect", "/agents/discount-misuse/detect",
                 "/agents/abandoned-cart-coverage/detect"):
        r = client.post(path, json={"client_id": client_id, "orders": snap["orders"]}, headers=AUTH)
        assert r.status_code == 200, r.text
        findings += r.json()["findings"]
    if "inventory" in snap:
        r = client.post(ROUTE, json={"client_id": client_id, "inventory": snap["inventory"]}, headers=AUTH)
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
    svc, _ = _service(tmp_path, planted_orders(), planted_variants())
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    mine = [f for f in scan["findings"] if f["agent_id"] == AGENT]
    assert {f["entity_id"]: f["methodology_id"] for f in mine} == PLANTED_EXPECTED
    assert all(f["evidence_class"] == "UNKNOWN" and f["recoverable_value"] is None for f in mine)
    rep = rr_report.build_report(scan)
    row = next(a for a in rep["agents"] if a["agent_id"] == AGENT)
    assert row["covered"] and row["findings"] == 6 and row["findings_without_figure"] == 6
    assert (row["observed_usd_in_window"], row["estimated_usd_in_window"], row["modeled_usd_in_window"]) == (None,) * 3
    assert not [p for p in rep["projections"] if p["agent_id"] == AGENT]
    md = rr_report.render_markdown(rep)
    assert "| Stock-outs and overselling | yes | 6 | — | — | — |" in md
    assert "### Stock-outs and overselling — product variant `shopify-variant-9002`" in md
    section = md.split("### Stock-outs and overselling — product variant `shopify-variant-9002`")[1].split("###")[0]
    assert "**no dollar figure** · evidence UNKNOWN" in section and "shopify-order-5009" in section
    assert ("- Stock read for the inventory check: 14 variants (12 on sale online, 13 with tracked stock, 13 judged; "
            "1 without tracked stock are out of scope); 9 orders and 9 order lines read") in md
    assert "- Not checked (inventory check): " in md
    assert "1 variants came back with a selling policy this version does not know" in md
    assert "1 order lines came back with a variant we could not read" in md


def test_clean_store_end_to_end_gives_zero_findings_and_no_gap(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, clean_orders(), clean_variants())
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    scan = _scan(client, "acme")
    assert scan["findings"] == []
    md = rr_report.render_markdown(rr_report.build_report(scan))
    assert "| Stock-outs and overselling | yes | 0 | — | — | — |" in md and "Not checked" not in md


def test_failed_variant_read_end_to_end_is_not_covered_never_clean(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), variant_errors=["ACCESS_DENIED"])
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    md = rr_report.render_markdown(rr_report.build_report(_scan(client, "acme")))
    assert "| Stock-outs and overselling | NOT COVERED — the variant and stock read could not be completed" in md
    assert "the variant and stock read stopped before it finished" in md


def test_switch_off_end_to_end_the_report_has_no_inventory_row(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants(), env=False, scopes=("read_orders",))
    monkeypatch.setattr(api, "STORE", svc)
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    rep = rr_report.build_report(_scan(client, "acme"))
    assert "inventory_counts" not in rep
    md = rr_report.render_markdown(rep)
    assert "Stock-outs" not in md and "inventory" not in md.lower()


def test_report_refuses_wrong_counts_and_any_inventory_figure(tmp_path, client, monkeypatch):
    svc, _ = _service(tmp_path, planted_orders(), planted_variants())
    monkeypatch.setattr(api, "STORE", svc)
    client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    scan = _scan(client, "acme")
    bad = json.loads(json.dumps(scan))
    bad["store_coverage"]["inventory"]["variants_bad_record"] = -1
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(bad)
    bad["store_coverage"]["inventory"] = ["not", "an", "object"]
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(bad)
    tampered = json.loads(json.dumps(scan))
    f = next(x for x in tampered["findings"] if x["agent_id"] == AGENT)
    f["recoverable_value"] = {"amount_usd": "999999.99", "classification": "attributed", "confidence": "low"}
    f["evidence_class"] = "ESTIMATED"
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(tampered)


def test_two_clients_on_one_service_are_isolated(tmp_path, client, monkeypatch):
    fake = InventoryShopify(shops={"acme-store": planted_orders(), "bravo-store": clean_orders()},
                            orders=None, variants={"acme-store": planted_variants(), "bravo-store": clean_variants()},
                            tokens={"acme-store": TOKEN, "bravo-store": TOKEN_B})
    a = conn("acme", "acme-store", write_secret(tmp_path, "ta", TOKEN))
    a["inventory_reads"] = True
    b = conn("bravo", "bravo-store", write_secret(tmp_path, "tb", TOKEN_B))
    svc = StoreService(connections_file=write_connections(tmp_path, [a, b]), ledger=MemoryLedger(),
                       transport=fake.transport, monotonic=Clock().monotonic, sleep=Clock().sleep, now=lambda: NOW,
                       compliance=AllowCompliance(), inventory_checks_enabled=True)
    fake.scopes = list(INVENTORY_SCOPES)
    svc.sync("acme")
    n = len(fake.graphql_bodies)
    fake.scopes = ["read_orders"]
    svc.sync("bravo")
    assert [x["query"] for x in fake.graphql_bodies[n:]] == [m.PREFLIGHT_QUERY, m.ORDERS_QUERY]
    assert "inventory" not in _snap(svc, "bravo") and "inventory_checks" not in svc.status("bravo")
    monkeypatch.setattr(api, "STORE", svc)
    acme = _scan(client, "acme")
    assert {f["client_id"] for f in acme["findings"] if f["agent_id"] == AGENT} == {"acme"}
    bravo = _scan(client, "bravo")
    bravo["findings"] = [f for f in acme["findings"] if f["agent_id"] == AGENT]
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(bravo)


def test_replay_gives_the_same_snapshot_and_finding_ids(tmp_path, client, monkeypatch):
    ids = []
    for i in range(2):
        (tmp_path / f"r{i}").mkdir()
        svc, _ = _service(tmp_path / f"r{i}", planted_orders(), planted_variants())
        monkeypatch.setattr(api, "STORE", svc)
        client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
        scan = _scan(client, "acme")
        ids.append((scan["store_snapshot_id"], sorted((f["finding_id"], f["methodology_id"], f["cause_description"])
                                                      for f in scan["findings"])))
    assert ids[0] == ids[1]
    snap = json.loads(svc.snapshot("acme"))
    want = None
    for perm in itertools.islice(itertools.permutations(snap["inventory"]["variants"]), 6):
        r = client.post(ROUTE, json={"client_id": "acme", "inventory": {"variants": list(perm)}}, headers=AUTH)
        got = sorted((f["finding_id"], f["cause_description"]) for f in r.json()["findings"])
        want = want or got
        assert got == want


def test_correlation_marks_a_variant_another_check_also_names(client):
    mine = il.detect([_r(available=0)], client_id="acme")[0].model_dump(mode="json")
    other = {**mine, "agent_id": "broken-store-flows-v1"}
    from zbm_schema import compute_finding_id
    other["finding_id"] = compute_finding_id("acme", "broken-store-flows-v1", "product_variant", mine["entity_id"],
                                             None)
    r = client.post("/correlation/overlaps", json={"findings": [mine, other]}, headers=AUTH)
    assert r.status_code == 200 and list(r.json()) == [f"acme|product_variant|{mine['entity_id']}"]


# ---- the route ---------------------------------------------------------------------------------------------------

def _body(records=()) -> dict:
    return {"client_id": "acme", "inventory": {"variants": [r.model_dump(mode="json") for r in records]}}


def test_route_needs_auth_and_refuses_bad_input(client):
    assert client.post(ROUTE, json=_body([_r()])).status_code == 401
    for path, value in ((("available",), "-1"), (("policy",), "deny"), (("on_sale_online",), "true"),
                        (("order_ids",), ["shopify-order-1"] * 2), (("customer_email",), FAKE_EMAIL)):
        bad = _body([_r()])
        bad["inventory"]["variants"][0][path[0]] = value
        r = client.post(ROUTE, json=bad, headers=AUTH)
        assert r.status_code == 422 and FAKE_EMAIL not in r.text
    assert client.post(ROUTE, json={**_body(), "extra": 1}, headers=AUTH).status_code == 422
    assert client.post(ROUTE, json=_body([_r(1), _r(1)]), headers=AUTH).status_code == 422
    over = _body([_r(i) for i in range(1, 1002)])
    assert client.post(ROUTE, json=over, headers=AUTH).status_code == 422


def test_route_gives_one_finding_per_variant(client):
    r = client.post(ROUTE, json=_body([_r(1), _r(2, available=-1, buyable=True), _r(3, available=9, buyable=True)]),
                    headers=AUTH)
    assert r.status_code == 200, r.text
    fs = r.json()["findings"]
    assert [(f["entity_type"], f["entity_id"], f["methodology_id"]) for f in fs] == [
        ("product_variant", "shopify-variant-1", INV1), ("product_variant", "shopify-variant-2", INV2)]


def test_switch_off_with_the_inventory_scopes_still_granted_is_refused_as_on_main(tmp_path):
    """Runbook step 2 (docs/rr/wiring-lane-s.md): either switch off, a token still holding the inventory scopes is
    refused exactly as main refuses it, before any order is read."""
    for env, flag in ((False, True), (True, False)):
        svc, fake = _service(tmp_path, planted_orders(), planted_variants(), env=env, flag=flag)
        with pytest.raises(StoreError) as e:
            svc.sync("acme")
        assert e.value.code == "STORE_TOKEN_EXCESS_SCOPE"
        assert [b["query"] for b in fake.graphql_bodies] == [m.PREFLIGHT_QUERY]
