"""Lane H seam B->C (AEGIS Inquisitor r3, lane-h 8bff96a, Dec 9 2026): ``recheck_fix.plan_steps`` fits Lane C.

Lane C's ``FixRecord.plan_steps`` takes at most 32 lines of at most 500 characters (rr_recheck.MAX_PLAN_STEPS). Lane B
wrote one line per change, so an ``allow_backorder`` plan for a sold-out product with 33..50 variants (the catalog
allows 50) gave 33..50 lines and its applied fix could never be re-checked (422). Now a product's variant changes are
one line with the variant count, so the line count follows the plan's shape, never the variant count.

Through the real routes (test_rr_fix_e2e's World: Lane A's FakeShopify, the planted catalog). Fake data only.

Fix round 6 (Dec 11 2026, AEGIS rt-counterfeit info): the bound is no longer checked against Lane B's own copy of
Lane C's numbers. Where Lane C is on the build (the Lane H merge), every record is validated by Lane C's own
``rr_recheck.FixRecord`` and Lane B's constants must equal Lane C's (``MAX_PLAN_STEPS``, ``MAX_PLAN_STEP_CHARS``);
on Lane B's branch alone those checks are skipped, by name. The 500-character check is now one that can fail: a line
must be complete (never cut by ``human_steps``), contract docs/rr/contracts/b-to-c-fixrecord.md.
"""

from __future__ import annotations

import copy

import pytest
from test_rr_fix_e2e import World

from rr_fix import plan as P
from zbm_schema.catalog import MAX_VARIANTS_PER_PRODUCT

PRODUCT = "shopify-product-1002"           # planted BSF-3: every variant sold out, inventory policy DENY


def _lane_c():
    """Lane C's module, or a skip naming why (Lane C is merged on the Lane H integration branch, not on Lane B's)."""
    return pytest.importorskip("rr_recheck",
                               reason="Lane C (rr_recheck) is not on this branch: runs on the Lane H merge")


def _lane_c_accepts(fix: dict) -> None:
    rr_recheck = _lane_c()
    assert (P.RECHECK_MAX_PLAN_STEPS, P.RECHECK_MAX_PLAN_STEP_CHARS) == (rr_recheck.MAX_PLAN_STEPS,
                                                                        rr_recheck.MAX_PLAN_STEP_CHARS)
    rec = rr_recheck.FixRecord.model_validate(fix)
    assert list(rec.plan_steps) == fix["plan_steps"] and rec.applied_by_human is True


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
    (line,) = fix["plan_steps"]                                       # one line, whatever the variant count
    assert line.endswith(")") and len(line) <= P.RECHECK_MAX_PLAN_STEP_CHARS          # complete, never cut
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
                assert 1 <= len(lines) <= 2 and all(x.endswith(")") for x in lines)        # complete, never cut
                assert all(len(x) <= P.RECHECK_MAX_PLAN_STEP_CHARS for x in lines)
            seen += 1
    assert seen >= 3


@pytest.mark.parametrize("n", [1, 33, MAX_VARIANTS_PER_PRODUCT])
def test_lane_c_s_own_fix_record_accepts_the_applied_answer(tmp_path, monkeypatch, n):
    """On the Lane H merge: Lane C's FixRecord validator, not a copy of its numbers."""
    _lane_c()
    world = World(tmp_path, monkeypatch)
    _variants(world, n)
    plan = world.plan(world.findings()[PRODUCT]["finding_id"], {"s1": "allow_backorder"})["plan"]
    world.approve(plan)
    _lane_c_accepts(world.applied(plan)["recheck_fix"])


def test_lane_c_s_own_fix_record_refuses_what_lane_b_must_never_send():
    """The check above can fail: Lane C's validator refuses 33 lines, a 501-character line and a non-human fix."""
    rr_recheck = _lane_c()
    good = {"fix_id": "rrfp1-" + "a" * 40, "finding_id": "rrf1-" + "b" * 40, "mode": "dry_run",
            "plan_steps": ["s1 x: product p (op)"], "applied_by_human": True, "applied_by": "op-damon",
            "applied_at": "2026-10-24T12:00:00Z"}
    rr_recheck.FixRecord.model_validate(good)
    for bad in ({"plan_steps": ["x"] * (rr_recheck.MAX_PLAN_STEPS + 1)},
                {"plan_steps": ["x" * (rr_recheck.MAX_PLAN_STEP_CHARS + 1)]}, {"applied_by_human": False}):
        with pytest.raises(ValueError):
            rr_recheck.FixRecord.model_validate({**good, **bad})
