"""Falcon sweep fix C6-01 (class C6, cross-lane drift), Dec 11 2026.

Rule: a check that was not actually run is never reported as covered. The store's coverage note says which checks
the store's data feeds; the scan's ``agents_run`` (orchestrator-go ScanResult.AgentsRun, always sent) says which
checks ran. A covered check missing from ``agents_run`` is NOT COVERED in the report JSON and Markdown, never
"yes | 0". A scan without ``agents_run``, or with a malformed one, is refused (Andre, Dec 11 2026,
Q-SF1-1). Fake data only."""

from __future__ import annotations

import copy
import itertools
import json
import random

import pytest

import rr_report as R

COV_AGENTS = {"discount-misuse-v1": {"covered": True, "why": "read"},
              "abandoned-cart-coverage-v1": {"covered": False, "why": "no carts from this source"},
              "coupon-leaks-v1": {"covered": True, "why": "every code use read"},
              "revenue-anomalies-v1": {"covered": True, "why": "30 store days judged"}}


def scan(agents_run=("discount-misuse-v1", "abandoned-cart-coverage-v1"), agents=None, findings=()):
    cov = {"shop": "x", "taken_at": "2026-12-01T00:00:00Z", "api_version": "2026-10",
           "window": {"lookback_days": 30}, "counts": {}, "agents": copy.deepcopy(agents or COV_AGENTS)}
    s = {"scan_id": "1" * 32, "client_id": "c1", "data_source": "shopify:s1", "as_of": "2026-12-01T00:00:00Z",
         "findings": list(findings), "overlapping_claims": {}, "non_live_data_source": False,
         "ledger_verify": {"valid": True}, "ledger_events_created": 2, "ledger_events_already_present": 0,
         "store_snapshot_id": "s1", "store_coverage": cov}
    if agents_run is not None:
        s["agents_run"] = list(agents_run)
    return s


def rows(rep):
    return {a["agent_id"]: a for a in rep["agents"]}


def md_row(md, title):
    (line,) = [ln for ln in md.splitlines() if ln.startswith(f"| {title} |")]
    return line


def test_a_covered_check_the_scan_never_ran_is_not_covered_in_json_and_markdown():
    rep = R.build_report(scan())
    got = rows(rep)
    for a in ("coupon-leaks-v1", "revenue-anomalies-v1"):
        assert got[a]["covered"] is False and got[a]["why"] == R.NOT_RUN_WHY and got[a]["findings"] == 0
    md = R.render_markdown(rep)
    for title in ("Discount codes used far above their usual rate", "Revenue and order-volume anomalies"):
        line = md_row(md, title)
        assert "| yes |" not in line and "NOT COVERED — this scan did not run this check" in line
        assert line.endswith("| — | — | — | — |")             # no "0" findings claimed for a check that never looked


def test_a_check_that_ran_keeps_the_notes_answer():
    got = rows(R.build_report(scan(agents_run=list(COV_AGENTS))))
    assert {a: r["covered"] for a, r in got.items()} == {a: c["covered"] for a, c in COV_AGENTS.items()}
    assert got["abandoned-cart-coverage-v1"]["why"] == "no carts from this source"   # ran, still not covered


def test_a_check_not_covered_by_the_note_keeps_its_own_reason_even_if_not_run():
    got = rows(R.build_report(scan(agents_run=[])))
    assert got["abandoned-cart-coverage-v1"] == {**got["abandoned-cart-coverage-v1"], "covered": False,
                                                 "why": "no carts from this source"}


def test_not_run_checks_sort_with_the_other_not_covered_checks():
    order = [a["agent_id"] for a in R.build_report(scan())["agents"]]
    assert order.index("discount-misuse-v1") < min(order.index("coupon-leaks-v1"),
                                                   order.index("revenue-anomalies-v1"))


def test_when_every_covered_check_ran_the_report_follows_the_note_exactly():
    # parity: with the switches off every covered check runs, so the cross-check changes nothing; extra ids in
    # agents_run (checks with no coverage entry) change nothing either
    a = R.build_report(scan(agents_run=list(COV_AGENTS)))
    b = R.build_report(scan(agents_run=list(COV_AGENTS) + ["renewal-never-triggered-v1"]))
    assert a == b and R.render_markdown(a) == R.render_markdown(b)
    assert {r["agent_id"]: (r["covered"], r["why"]) for r in a["agents"]} == \
           {k: (v["covered"], v["why"]) for k, v in COV_AGENTS.items()}


def test_a_scan_without_agents_run_is_refused(tmp_path):
    # Andre, Dec 11 2026 15:46 (Q-SF1-1, decision record): agents_run is required on every scan; a scan without it is
    # never reported from the coverage note alone
    with pytest.raises(R.ReportInputError):
        R.build_report(scan(agents_run=None))
    f = tmp_path / "scan.json"
    f.write_text(json.dumps(scan(agents_run=None)), encoding="utf-8")
    with pytest.raises(R.ReportInputError):                      # the CLI path (devtools/rr_report.py) too
        R.report_from_file(str(f))


@pytest.mark.parametrize("bad", [None, "coupon-leaks-v1", {"coupon-leaks-v1": True}, ["discount-misuse-v1", 1],
                                 [None], 0, True])
def test_a_malformed_agents_run_is_refused(bad):
    s = scan()
    s["agents_run"] = bad
    with pytest.raises(R.ReportInputError):
        R.build_report(s)


def test_the_sweep_probe_markers_are_gone():
    md = R.render_markdown(R.build_report(scan()))
    assert "| Discount codes used far above their usual rate | yes | 0 |" not in md
    assert "| Revenue and order-volume anomalies | yes | 0 |" not in md


@pytest.mark.parametrize("seed", range(40))
def test_property_yes_only_for_a_check_both_covered_and_run(seed):
    rng = random.Random(seed)
    ids = list(R.AGENT_TITLES) + list(R.COUPON_AGENT_TITLES) + list(R.REVENUE_AGENT_TITLES)
    agents = {a: {"covered": rng.random() < 0.7, "why": f"why {a}"} for a in rng.sample(ids, rng.randint(1, len(ids)))}
    ran = [a for a in ids if rng.random() < 0.5]
    rep = R.build_report(scan(agents_run=ran, agents=agents))
    md = R.render_markdown(rep)
    for a, r in rows(rep).items():
        assert r["covered"] == (agents[a]["covered"] and a in ran)
        assert ("| yes |" in md_row(md, r["title"])) == r["covered"]


def test_exhaustive_small_grid():
    for cov_flag, did_run in itertools.product((True, False), repeat=2):
        rep = R.build_report(scan(agents_run=["coupon-leaks-v1"] if did_run else [],
                                  agents={"coupon-leaks-v1": {"covered": cov_flag, "why": "w"}}))
        assert rep["agents"][0]["covered"] is (cov_flag and did_run)
