"""Lane H seam B->C (AEGIS Inquisitor r3, lane-h 8bff96a, Dec 9 2026): ``recheck_fix.plan_steps`` fits Lane C.

Lane C's ``FixRecord.plan_steps`` takes at most 32 lines of at most 500 characters (rr_recheck.MAX_PLAN_STEPS). Lane B
wrote one line per change, so an ``allow_backorder`` plan for a sold-out product with 33..50 variants (the catalog
allows 50) gave 33..50 lines and its applied fix could never be re-checked (422). Now a product's variant changes are
one line with the variant count, so the line count follows the plan's shape, never the variant count.

Through the real routes (test_rr_fix_e2e's World: Lane A's FakeShopify, the planted catalog). Fake data only.
"""

from __future__ import annotations

import copy

import pytest
from test_rr_fix_e2e import World

from rr_fix import plan as P
from zbm_schema.catalog import MAX_VARIANTS_PER_PRODUCT

PRODUCT = "shopify-product-1002"           # planted BSF-3: every variant sold out, inventory policy DENY


def _variants(world: World, n: int) -> None:
    p = world.product("1002")
    base = p["variants"]["nodes"][0]
    nodes = []
    for i in range(n):
        v = copy.deepcopy(base)
        v["legacyResourceId"] = str(9_290_000 + i)
        nodes.append(v)
    p["variants"]["nodes"] = nodes
    world.sync()


@pytest.mark.parametrize("n", [1, 2, 32, 33, 40, MAX_VARIANTS_PER_PRODUCT])
def test_an_applied_backorder_plan_for_any_variant_count_gives_recheck_steps_lane_c_takes(tmp_path, monkeypatch, n):
    world = World(tmp_path, monkeypatch)
    _variants(world, n)
    f = world.findings()[PRODUCT]
    plan = world.plan(f["finding_id"], {"s1": "allow_backorder"})["plan"]
    (step,) = P.change_steps(plan)
    assert len(step["changes"]) == n                                  # the plan itself still lists every variant
    world.approve(plan)
    fix = world.applied(plan)["recheck_fix"]
    assert len(fix["plan_steps"]) == 1 <= P.RECHECK_MAX_PLAN_STEPS == 32
    (line,) = fix["plan_steps"]
    assert len(line) <= 500
    assert line == (f"s1 {step['idempotency_key']}: product_variant x{n} of product {PRODUCT} inventory_policy "
                    '"DENY" -> "CONTINUE" (productVariantsBulkUpdate, operation name unverified)')
    undo = P.build_undo_plan(plan)
    assert P.human_steps(undo) == [line.replace(step["idempotency_key"], P.change_steps(undo)[0]["idempotency_key"])
                                   .replace('"DENY" -> "CONTINUE"', '"CONTINUE" -> "DENY"')]


def test_every_option_of_every_planted_finding_stays_within_lane_cs_bound(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    _variants(world, MAX_VARIANTS_PER_PRODUCT)
    seen = 0
    for f in world.findings().values():
        decision = world.plan(f["finding_id"])["plan"]
        for option in decision["steps"][0]["options"]:
            if not option["automatable"]:
                continue
            plan = world.plan(f["finding_id"], {"s1": option["option_id"]})["plan"]
            for p in (plan, P.build_undo_plan(plan)):
                lines = P.human_steps(p)
                assert 1 <= len(lines) <= 2 and all(0 < len(x) <= 500 for x in lines)
            seen += 1
    assert seen >= 3
