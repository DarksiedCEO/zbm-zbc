"""Lane B: the pure plan builder (rr_fix.plan) on hand-built catalogs. No routes, no store, no ledger."""

from __future__ import annotations

import copy

import pytest

from agents import broken_store_flows as bsf
from rr_fix import plan as P
from zbm_schema.catalog import CatalogMenuItem, CatalogProduct, CatalogVariant, StoreCatalog

CLIENT = "acme"


def _catalog(status: str = "DRAFT", published: bool = False, link: bool = True) -> StoreCatalog:
    product = CatalogProduct(product_id="shopify-product-1", handle="mug", status=status,
                             online_store_published=published, variants_complete=True,
                             variants=[CatalogVariant(variant_id="shopify-variant-11", available_for_sale=True,
                                                      price_usd="10.00", inventory_policy="DENY")])
    items = [CatalogMenuItem(menu_item_id="shopify-menu-item-5", menu_handle="main-menu", title="Mug",
                             type="PRODUCT", depth=1, target_id="shopify-product-1")] if link else []
    return StoreCatalog(products_complete=True, collections_complete=True, menus_complete=True,
                        products=[product], collections=[], menu_items=items)


def _finding(catalog: StoreCatalog):
    (f,) = bsf.detect([catalog], client_id=CLIENT)
    return f


def test_same_inputs_same_plan():
    cat = _catalog()
    a = P.build_fix_plan(_finding(cat), cat, {"s1": "set_status_active"})
    b = P.build_fix_plan(_finding(cat), cat.model_copy(), {"s1": "set_status_active"})
    assert a == b and P.is_sealed(a) and a["plan_id"] == "rrfp1-" + a["plan_sha256"][:40]


def test_any_edit_breaks_the_seal():
    cat = _catalog()
    plan = P.build_fix_plan(_finding(cat), cat, {"s1": "set_status_active"})
    for path in (("executes",), ("steps", 0, "changes", 0, "proposed_value"), ("snapshot", "sha256")):
        bad = copy.deepcopy(plan)
        node = bad
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = "tampered" if path[-1] != "executes" else True
        assert not P.is_sealed(bad)


def test_undo_is_the_exact_reverse_newest_first_and_is_itself_sealed():
    cat = _catalog()
    fwd = P.build_fix_plan(_finding(cat), cat, {"s1": "set_status_active"})
    undo = P.build_undo_plan(fwd)
    fwd_changes = fwd["steps"][0]["changes"]
    undo_changes = undo["steps"][0]["changes"]
    assert [(c["field"], c["current_value"], c["proposed_value"]) for c in undo_changes] == \
        [(c["field"], c["proposed_value"], c["current_value"]) for c in reversed(fwd_changes)]
    assert P.is_sealed(undo) and undo["parent_plan_id"] == fwd["plan_id"] and undo["approvable"]
    product = next(o for o in undo["snapshot"]["objects"] if o["object_type"] == "product")["state"]
    assert product["status"] == "ACTIVE" and product["online_store_published"] is True
    before = next(o for o in fwd["snapshot"]["objects"] if o["object_type"] == "product")["state"]
    assert before["status"] == "DRAFT"                              # the forward snapshot is not mutated


def test_a_decision_plan_has_no_undo_and_is_not_approvable():
    cat = _catalog()
    plan = P.build_fix_plan(_finding(cat), cat, {})
    assert not plan["approvable"] and P.change_steps(plan) == []
    with pytest.raises(ValueError):
        P.build_undo_plan(plan)


def test_published_product_status_change_does_not_add_a_publish():
    cat = _catalog(status="ARCHIVED", published=True)
    plan = P.build_fix_plan(_finding(cat), cat, {"s1": "set_status_unlisted"})
    assert [(c["field"], c["proposed_value"]) for c in plan["steps"][0]["changes"]] == [("status", "UNLISTED")]


def test_staleness_compares_only_the_changed_fields():
    cat = _catalog()
    plan = P.build_fix_plan(_finding(cat), cat, {"s1": "set_status_active"})
    assert P.stale_changes(plan, cat) == []
    moved = _catalog(status="ARCHIVED")
    assert P.stale_changes(plan, moved) == ["shopify-product-1"]
    gone = StoreCatalog(products_complete=True, collections_complete=True, menus_complete=True, products=[],
                        collections=[], menu_items=[])
    assert P.stale_changes(plan, gone) == ["shopify-product-1", "shopify-product-1"]


def test_a_finding_from_another_detector_is_refused():
    cat = _catalog()
    other = _finding(cat).model_copy(update={"agent_id": "discount-misuse-v1"})
    with pytest.raises(P.PlanInputError) as e:
        P.build_fix_plan(other, cat, {})
    assert e.value.code == "FINDING_NOT_IN_SNAPSHOT"


def test_operations_hints_say_which_names_are_verified():
    assert {k: v["verified"] for k, v in P.OPERATIONS.items()} == {
        "publish_product": True, "unpublish_product": True, "set_product_status": False,
        "set_variant_inventory_policy": False}
    assert all(P.REVERSE_ACTION[P.REVERSE_ACTION[a]] == a for a in P.OPERATIONS)
