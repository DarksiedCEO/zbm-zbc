"""Lane H unit tests: generator repairs, the grader's refusals, and the report's re-check section refusals. The
end-to-end path is tests/test_rr_integration_e2e.py."""

from __future__ import annotations

import copy
import json

import pytest

import rr_report
from sandbox_store import generator as gen
from sandbox_store.grade import GradeInputError, expectations, grade


@pytest.fixture(scope="module")
def planted():
    g = gen.generate(gen.GeneratorConfig(seed=7))
    return json.loads(g.store_json), json.loads(g.manifest_json), g


def test_no_repairs_keeps_the_exact_bytes_and_manifest_has_no_repairs_key(planted):
    _store, manifest, g = planted
    again = gen.generate(gen.GeneratorConfig(seed=7, repairs=()))
    assert again == g
    assert "repairs" not in manifest["config"]


@pytest.mark.parametrize("leak_index", range(9))
def test_a_repair_changes_only_its_own_objects(planted, leak_index):
    store, manifest, g = planted
    leak = manifest["leaks"][leak_index]
    rep = gen.generate(gen.GeneratorConfig(seed=7, repairs=(leak["leak_id"],)))
    fixed, fixed_manifest = json.loads(rep.store_json), json.loads(rep.manifest_json)
    assert rep.history_json == g.history_json and rep.orders_json == g.orders_json
    assert fixed_manifest["config"]["repairs"] == [leak["leak_id"]]
    assert fixed_manifest["leaks"] == manifest["leaks"] and fixed_manifest["controls"] == manifest["controls"]
    own = {e["id"] for e in leak["entities"]}
    changed = {p["id"] for p, q in zip(store["products"], fixed["products"]) if p != q}
    changed |= {c["id"] for c, d in zip(store["collections"], fixed["collections"]) if c != d}
    assert changed <= own
    if leak["subtype"] == "menu_item_to_deleted_product":
        assert store["menus"] != fixed["menus"]
    else:
        assert store["menus"] == fixed["menus"]
    assert changed or store["menus"] != fixed["menus"]
    assert len(store["products"]) == len(fixed["products"])


@pytest.mark.parametrize("repairs", [("L999",), ("bogus",), ("L001", "L001"), ["L001"], (1,)])
def test_bad_repairs_are_refused(repairs):
    with pytest.raises(gen.ConfigError):
        gen.generate(gen.GeneratorConfig(seed=7, repairs=repairs))


def test_grader_refuses_a_manifest_it_cannot_grade(planted):
    _store, manifest, _g = planted
    with pytest.raises(GradeInputError):
        expectations({**manifest, "leak_family": "other"})
    odd = copy.deepcopy(manifest)
    odd["leaks"][0]["subtype"] = "something_new"
    with pytest.raises(GradeInputError):
        grade(odd, [])
    bad_repair = copy.deepcopy(manifest)
    bad_repair["config"]["repairs"] = ["L077"]
    with pytest.raises(GradeInputError):
        grade(bad_repair, [])


def test_grader_on_no_findings_misses_every_detectable_leak(planted):
    _store, manifest, _g = planted
    result = grade(manifest, [])
    assert not result.exact and len(result.missed) == 6 and len(result.expected_misses) == 3


# ---------------------------------------------------------------- report re-check section
def _result(**over) -> dict:
    r = {"recheck_id": "rrc-1", "client_id": "fake-client-1", "finding_id": "rrf1-" + "a" * 40,
         "fix_id": "fix-1", "snapshot_id": "snap-1", "detector_id": "broken-store-flows-v1", "status": "fixed",
         "reason": "leak_absent_catalog_read_whole", "recurred_after_snapshot_id": None,
         "snapshot": {"taken_at": "2026-12-03T12:00:00+00:00"},
         "fix": {"mode": "dry_run", "applied_by_human": True, "applied_by": "op-1",
                 "applied_at": "2026-12-02T08:00:00+00:00"},
         "recovered": {
             "OBSERVED": {"evidence_class": "OBSERVED", "figure": None, "reason": "no_observed_recovery_record"},
             "ESTIMATED": {"evidence_class": "ESTIMATED", "reason": "priced_before_fix",
                           "figure": {"low_usd": "10.00", "high_usd": "25.50", "unit": "USD per month"}},
             "MODELED": {"evidence_class": "MODELED", "figure": None, "reason": "no_daily_revenue"},
             "UNKNOWN": {"evidence_class": "UNKNOWN", "figure": None, "reason": "x",
                         "classes": ["OBSERVED", "MODELED"]}}}
    r.update(over)
    return r


def test_recheck_rows_keep_each_class_apart_and_render_without_a_total():
    rows = rr_report.build_rechecks([_result()], "fake-client-1")
    assert [e["evidence_class"] for e in rows[0]["recovered"]] == ["OBSERVED", "ESTIMATED", "MODELED", "UNKNOWN"]
    md = "\n".join(rr_report._recheck_lines(rows))
    assert "| ESTIMATED | est. $10.00 to $25.50 (USD per month) | priced\\_before\\_fix |" in md
    assert "total" not in md.lower().replace("there is no total", "")


@pytest.mark.parametrize("bad", [
    _result(client_id="someone-else"),
    _result(status="done"),
    _result(total="35.50"),
    _result(fix={"mode": "live", "applied_by_human": True, "applied_by": "op-1", "applied_at": "x"}),
    _result(fix={"mode": "dry_run", "applied_by_human": False, "applied_by": "op-1", "applied_at": "x"}),
])
def test_recheck_rows_refuse_bad_results(bad):
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_rechecks([bad], "fake-client-1")


@pytest.mark.parametrize("cls,figure", [
    ("UNKNOWN", {"low_usd": "1.00", "high_usd": "2.00", "unit": "u"}),
    ("ESTIMATED", {"low_usd": "3.00", "high_usd": "2.00", "unit": "u"}),
    ("ESTIMATED", {"low_usd": "1.005", "high_usd": "2.00", "unit": "u"}),
    ("ESTIMATED", {"low_usd": 1, "high_usd": "2.00", "unit": "u"}),
    ("MODELED", {"low_usd": "-1.00", "high_usd": "2.00", "unit": "u"}),
])
def test_recheck_rows_refuse_bad_figures(cls, figure):
    r = _result()
    r["recovered"][cls] = {**r["recovered"][cls], "figure": figure}
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_rechecks([r], "fake-client-1")


def test_recheck_rows_refuse_a_mislabelled_class():
    r = _result()
    r["recovered"]["OBSERVED"] = {**r["recovered"]["MODELED"]}
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_rechecks([r], "fake-client-1")
