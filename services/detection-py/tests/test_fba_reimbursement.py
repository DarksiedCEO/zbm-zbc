"""Lane P: Amazon FBA reimbursements (docs/rr/fba-reimbursement.md). Builder's tests; fakes only, no Amazon call.

Every test goes through the real FastAPI route (POST /agents/fba-reimbursement/detect); the end-to-end tests carry
the answer on through rr_report and its CLI (devtools/rr_report.py --fba), on a scan of a fake connected store built
through the real /stores and agent routes (test_store_api_report.simulate_scan).
"""

from __future__ import annotations

import itertools
import json
import random
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from _fba_fixtures import adj, body, clean, order_id, planted, refund, reimb, ret, value
from agents import fba_reimbursement as fba
from conftest import TEST_SERVICE_TOKEN
from safety.hallucination_check import check_all
from zbm_schema import Finding
from zbm_schema.limits import CAUSE_DESCRIPTION_MAX_CHARS

ROUTE = "/agents/fba-reimbursement/detect"
AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
http = TestClient(api.app, headers=AUTH)
DEVTOOLS = Path(__file__).resolve().parents[1] / "devtools"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


def detect(payload: dict) -> dict:
    r = http.post(ROUTE, json=payload)
    assert r.status_code == 200, r.text[:600]
    return r.json()


def by_entity(answer: dict) -> dict[tuple[str, str], dict]:
    return {(f["entity_type"], f["entity_id"]): f for f in answer["findings"]}


def figure(f: dict) -> str | None:
    return f["recoverable_value"]["amount_usd"] if f["recoverable_value"] else None


# ---- the switch ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value_", [None, "", "0", "true", "yes", " 1"])
def test_switch_off_reads_nothing_and_says_not_covered(monkeypatch, value_):
    if value_ is None:
        monkeypatch.delenv(fba.SWITCH_ENV, raising=False)
    else:
        monkeypatch.setenv(fba.SWITCH_ENV, value_)
    answer = detect(body(planted()))
    cov = answer["coverage"]
    assert answer["findings"] == [] and cov["covered"] is False and cov["reports"] == {}
    assert "switched off" in cov["why"] and fba.SWITCH_ENV in cov["why"]
    assert set(cov["checks"]) == set(fba.NEEDS) and not any(c["covered"] for c in cov["checks"].values())


def test_route_needs_the_service_token(on):
    assert TestClient(api.app).post(ROUTE, json=body(planted())).status_code == 401


# ---- the planted file: every rule, figures worked by hand in the spec -------------------------------------------

def test_planted_file_finds_each_case_with_hand_worked_figures(on):
    answer = detect(body(planted()))
    found = by_entity(answer)
    assert {k: figure(f) for k, f in found.items()} == {
        ("fnsku", "X00FAKE001"): "15.00",              # 7 lost/damaged - 1 found - 4 reimbursed = 2 x $7.50
        ("fnsku", "X00FAKE003"): None,                 # never paid in cash: no documented unit amount
        ("fnsku", "X00FAKE005"): None,                 # the only reimbursement was reversed
        ("amazon_order", order_id(1)): "15.00",        # 2 refunded, 1 returned: $30.00 x 1/2
        ("amazon_order", order_id(4)): "15.00",        # MUG $15.00; CUP refunded $0.00 is listed, no money
        ("amazon_order", order_id(6)): None,           # $0.00 refunded: no figure
        ("reimbursement", "R-1001"): "3.00",           # 2 x $9.00 - $15.00
        ("reimbursement", "R-1002"): "1.00",           # exactly the $1.00 minimum
        ("reimbursement", "R-1007"): "5.00",           # $25.00 - $20.00
    }
    for f in answer["findings"]:
        assert f["agent_id"] == fba.AGENT_ID and f["leak_category"] == "fba_reimbursement"
        assert f["customer_id"] == "not-collected" and f["client_id"] == "acme"
        assert f["evidence_class"] == ("ESTIMATED" if f["recoverable_value"] else "UNKNOWN")
        if f["recoverable_value"]:
            assert f["recoverable_value"]["classification"] == "attributed"
            assert f["recoverable_value"]["confidence"] == "low"
    assert check_all([Finding.model_validate(f) for f in answer["findings"]]) == []
    cov = answer["coverage"]
    assert cov["covered"] is True and cov["why"] == "every rule ran"
    assert cov["reports"]["refunds"]["left_out"] == {"not_usd": 1}
    assert cov["reports"]["reimbursements"]["left_out"] == {"no_recorded_value": 1, "value_basis_not_compared": 1}


def test_planted_texts_say_what_was_counted(on):
    found = by_entity(detect(body(planted())))
    lost = found[("fnsku", "X00FAKE001")]["cause_description"]
    assert "7 lost or damaged, 1 found again, 4 reimbursed" in lost and "$7.50 a unit" in lost
    order4 = found[("amazon_order", order_id(4))]["cause_description"]
    assert "SKU FAKE-CUP (0 returned, 0 reimbursed)" in order4 and "$15.00 of $15.00 refunded" in order4
    for key in (("fnsku", "X00FAKE003"), ("fnsku", "X00FAKE005"), ("amazon_order", order_id(6))):
        assert "$" not in found[key]["cause_description"]          # no figure, no dollar amount in the text
    below = found[("reimbursement", "R-1007")]["cause_description"]
    assert "recorded manufacturing cost is $25.00" in below and "$5.00" in below


def test_clean_file_has_no_finding_and_every_rule_ran(on):
    answer = detect(body(clean()))
    assert answer["findings"] == []
    assert answer["coverage"]["covered"] is True
    assert all(c["covered"] for c in answer["coverage"]["checks"].values())


def test_same_file_same_findings_whatever_the_row_order(on):
    rows = planted()
    first = detect(body(rows))
    shuffled = rows[:]
    random.Random(7).shuffle(shuffled)
    second = detect(body(shuffled))
    strip = [{k: v for k, v in f.items() if k != "detected_at"} for f in first["findings"]]
    assert sorted(strip, key=lambda f: f["finding_id"]) == sorted(
        ({k: v for k, v in f.items() if k != "detected_at"} for f in second["findings"]),
        key=lambda f: f["finding_id"])


# ---- an unreadable or partial file is NOT COVERED, never clean ------------------------------------------------

def test_a_file_cut_short_makes_its_rules_not_covered(on):
    answer = detect(body(planted(), refunds={"row_count": 8}))      # 7 refund rows sent, 8 declared
    checks = answer["coverage"]["checks"]
    assert checks["fba_refund_not_returned"] == {
        "covered": False, "why": "7 refunds rows received of the 8 the export declared"}
    assert checks["fba_lost_unreimbursed"]["covered"] and checks["fba_below_recorded_value"]["covered"]
    assert not any(f["entity_type"] == "amazon_order" for f in answer["findings"])
    assert answer["coverage"]["covered"] is True and answer["coverage"]["why"].startswith("partly covered: ")


def test_more_rows_than_one_request_holds_is_not_covered(on):
    rows = [refund(f"rf-{i}", "2026-09-01", order_id(100 + i), "FAKE-MUG", 1, "1.00") for i in range(1000)]
    answer = detect(body(rows, refunds={"row_count": 3000}))
    assert answer["coverage"]["checks"]["fba_refund_not_returned"] == {
        "covered": False, "why": "1000 refunds rows received of the 3000 the export declared"}
    assert answer["findings"] == []


def test_an_unreadable_row_makes_its_report_unusable_and_names_the_row_not_its_content(on):
    rows = planted()
    rows[0] = {**rows[0], "date": "2026-13-45"}
    rows[1] = {**rows[1], "quantity": "two"}
    answer = detect(body(rows))
    why = answer["coverage"]["checks"]["fba_lost_unreimbursed"]["why"]
    assert why == ("2 of 8 inventory adjustments rows could not be read (row 0: date is not a calendar date; "
                   "row 1: quantity is not a whole number of units)")
    assert "two" not in json.dumps(answer["coverage"])
    assert not any(f["entity_type"] == "fnsku" for f in answer["findings"])


@pytest.mark.parametrize("cell,bad,reason", [
    ("date", "2026-09-01T10:00:00", "date has no UTC offset"),
    ("date", "2026-07-15", "date is outside the report's period"),
    ("fnsku", "X00 FAKE", "fnsku is not an identifier"),
    ("quantity", "-3", "quantity is not a whole number of units"),
    ("quantity", "0", "quantity must be at least 1"),
    ("reason", "M", "reason is not lost_warehouse, damaged_warehouse, found or other"),
    ("amazon_order_id", "111-0000000-0000001", "cell amazon_order_id is not used by this report"),
])
def test_each_kind_of_unreadable_adjustment_row(on, cell, bad, reason):
    rows = planted()
    rows[0] = {**rows[0], cell: bad}
    cov = detect(body(rows))["coverage"]["reports"]["inventory_adjustments"]
    assert cov["usable"] is False and f"row 0: {reason}" in cov["why"]


def test_a_missing_report_header_is_not_covered(on):
    payload = body(planted())
    payload["reports"] = [h for h in payload["reports"] if h["report"] != "sku_values"]
    answer = detect(payload)
    assert answer["coverage"]["checks"]["fba_below_recorded_value"] == {
        "covered": False, "why": "3 sku values rows came without a report header"}
    assert not any(f["entity_type"] == "reimbursement" for f in answer["findings"])


def test_no_file_at_all_is_not_covered_never_clean(on):
    answer = detect({"client_id": "acme", "rows": []})
    cov = answer["coverage"]
    assert answer["findings"] == [] and cov["covered"] is False and cov["why"].startswith("no rule could run: ")
    assert all(not c["covered"] for c in cov["checks"].values())


def test_identical_duplicate_rows_count_once_and_conflicting_ones_make_the_report_unusable(on):
    rows = planted()
    dup = detect(body(rows + [rows[0]]))
    assert by_entity(dup)[("fnsku", "X00FAKE001")]["recoverable_value"]["amount_usd"] == "15.00"
    assert dup["coverage"]["reports"]["inventory_adjustments"]["left_out"] == {"duplicate_row": 1}
    conflict = detect(body(rows + [{**rows[0], "quantity": "50"}]))
    assert conflict["coverage"]["checks"]["fba_lost_unreimbursed"]["why"] == (
        "1 inventory adjustments record ids are used by two different rows")


def test_two_values_for_one_sku_make_the_value_report_unusable(on):
    rows = planted() + [value("v-99", "FAKE-MUG", "11.00")]
    assert not detect(body(rows))["coverage"]["checks"]["fba_below_recorded_value"]["covered"]


def test_files_shorter_than_the_waiting_period_are_not_covered(on):
    payload = body(planted(), inventory_adjustments={"period_start": "2026-11-15T00:00:00Z"})
    rows = [r for r in payload["rows"] if not (r["report"] == "inventory_adjustments" and r["date"] < "2026-11-15")]
    payload = body(rows, inventory_adjustments={"period_start": "2026-11-15T00:00:00Z"})
    why = detect(payload)["coverage"]["checks"]["fba_lost_unreimbursed"]["why"]
    assert why == "the files cover 15 days, less than the 30-day waiting period"


# ---- the envelope is strict: no customer field can enter -------------------------------------------------------

@pytest.mark.parametrize("extra", [{"customer_comments": "x"}, {"buyer_name": "x"}, {"product_name": "x"}])
def test_an_unknown_cell_is_refused_with_its_name(on, extra):
    rows = planted()
    rows[0] = {**rows[0], **extra}
    r = http.post(ROUTE, json=body(rows))
    assert r.status_code == 422
    (name,) = extra
    assert any(d["loc"] == ["body", "rows", 0, name] for d in r.json()["detail"])


def test_envelope_errors_are_422(on):
    payload = body(planted())
    payload["reports"].append(dict(payload["reports"][0]))
    assert http.post(ROUTE, json=payload).status_code == 422                  # two headers for one report
    payload = body(planted(), refunds={"period_end": "2099-01-01T00:00:00Z"})
    assert http.post(ROUTE, json=payload).status_code == 422                  # a period that has not ended
    payload = body(planted(), refunds={"period_start": "2026-12-01T00:00:00Z"})
    assert http.post(ROUTE, json=payload).status_code == 422                  # end before start
    assert http.post(ROUTE, json={**body(planted()), "as_of": "2026-12-01"}).status_code == 422
    assert http.post(ROUTE, json={**body(planted()), "rules": {"lost_wait_days": 0}}).status_code == 422


# ---- rule edges ----------------------------------------------------------------------------------------------

def _lost_file(date: str, *extra: dict) -> dict:
    rows = [adj("adj-1", date, "X00FAKE001", 1, "lost_warehouse"),
            reimb("R-1", "2026-08-05", "X00FAKE009", "FAKE-MUG", 1, 0, "5.00"), *extra]
    return body(rows)


@pytest.mark.parametrize("date,judged", [("2026-10-31T23:59:59Z", True), ("2026-11-01T00:00:00Z", False),
                                         ("2026-08-01", True)])
def test_lost_wait_period_edges(on, date, judged):
    found = by_entity(detect(_lost_file(date)))
    assert (("fnsku", "X00FAKE001") in found) is judged


def test_lost_units_before_the_reimbursements_report_starts_are_not_judged(on):
    payload = _lost_file("2026-08-10")
    for h in payload["reports"]:
        if h["report"] == "reimbursements":
            h["period_start"] = "2026-08-11T00:00:00Z"
    payload["rows"][1]["date"] = "2026-08-12"
    assert detect(payload)["findings"] == []


def test_a_reversal_whose_original_is_not_in_the_file_is_counted_and_hides_nothing_it_should_not(on):
    rows = [adj("adj-1", "2026-09-01", "X00FAKE001", 2, "lost_warehouse"),
            reimb("R-1", "2026-09-10", "X00FAKE001", "FAKE-MUG", 1, 0, "6.00"),
            reimb("R-2", "2026-09-11", "X00FAKE001", "FAKE-MUG", 1, 0, "6.00", original="R-0")]
    answer = detect(body(rows))
    assert figure(by_entity(answer)[("fnsku", "X00FAKE001")]) == "6.00"                 # 1 unit left x $6.00
    assert answer["coverage"]["reports"]["reimbursements"]["left_out"] == {
        "no_recorded_value": 1, "reversal_without_original": 1}


def test_a_partial_reversal_keeps_the_rest(on):
    rows = [adj("adj-1", "2026-09-01", "X00FAKE001", 3, "lost_warehouse"),
            reimb("R-1", "2026-09-10", "X00FAKE001", "FAKE-MUG", 3, 0, "21.00"),
            reimb("R-2", "2026-09-20", "X00FAKE001", "FAKE-MUG", 1, 0, "7.00", original="R-1"),
            value("v-1", "FAKE-MUG", "10.00")]
    found = by_entity(detect(body(rows)))
    assert figure(found[("fnsku", "X00FAKE001")]) == "7.00"              # 1 unit back unpaid x $7.00 a unit
    assert figure(found[("reimbursement", "R-1")]) == "6.00"             # 2 x $10.00 - $14.00 kept


def test_order_reimbursement_without_a_sku_counts_against_every_sku_of_the_order(on):
    rows = [refund("rf-1", "2026-09-01", order_id(1), "FAKE-MUG", 1, "10.00"),
            refund("rf-2", "2026-09-01", order_id(1), "FAKE-CUP", 1, "10.00"),
            reimb("R-1", "2026-09-10", "X00FAKE001", None, 1, 0, "10.00", order=order_id(1),
                  reason="customer_return")]
    assert detect(body(rows))["findings"] == []


def test_sale_price_is_compared_only_when_the_rules_ask(on):
    payload = body(planted())
    payload["rules"] = {"value_bases": ["sale_price"]}
    found = by_entity(detect(payload))
    assert figure(found[("reimbursement", "R-1008")]) == "3.00"           # $6.00 - $3.00
    assert ("reimbursement", "R-1001") not in found


def test_a_sku_that_is_not_an_identifier_is_shown_as_a_digest(on):
    rows = [refund("rf-1", "2026-09-01", order_id(1), "$99.99 [x](https://example.com)", 1, "10.00")]
    (f,) = detect(body(rows))["findings"]
    assert "example.com" not in f["cause_description"] and "$99.99" not in f["cause_description"]
    assert "sha256-" in f["cause_description"] and figure(f) == "10.00"


def test_the_longest_texts_still_fit(on):
    long_id = "A" * 64
    rows = [refund(f"rf-{i}", "2026-09-01", "B" * 64, f"S{i}" + "x" * 60, 999_999_999, "999999999999.99")
            for i in range(10)]
    rows += [adj("a" * 64, "2026-09-01", long_id, 999_999_999, "lost_warehouse"),
             reimb("R" * 64, "2026-09-02", "C" * 64, "y" * 64, 999_999_999, 0, "999999999999999.99"),
             value("v-1", "y" * 64, "999999999999999.99")]
    for f in detect(body(rows))["findings"]:
        assert len(f["cause_description"]) <= CAUSE_DESCRIPTION_MAX_CHARS


# ---- money: figures never above money that moved, units never claimed twice -----------------------------------

def _random_file(rng: random.Random) -> list[dict]:
    rows, fnskus, skus = [], [f"X00FAKE{i:03d}" for i in range(4)], ["FAKE-A", "FAKE-B", "FAKE-C"]
    for i in range(rng.randint(0, 25)):
        rows.append(adj(f"adj-{i}", f"2026-{rng.choice(['08', '09', '10', '11'])}-{rng.randint(1, 28):02d}",
                        rng.choice(fnskus), rng.randint(1, 5), rng.choice(["lost_warehouse", "damaged_warehouse",
                                                                          "found", "other"])))
    for i in range(rng.randint(0, 15)):
        cash = rng.randint(0, 3)
        rows.append(reimb(f"R-{i}", f"2026-{rng.choice(['08', '09', '10'])}-{rng.randint(1, 28):02d}",
                          rng.choice(fnskus), rng.choice(skus), cash, rng.randint(0 if cash else 1, 2),
                          f"{rng.randint(1, 4000) / 100 * cash:.2f}" if cash else "0.00",
                          order=rng.choice([None, order_id(rng.randint(1, 6))])))
    for i in range(rng.randint(0, 15)):
        rows.append(refund(f"rf-{i}", f"2026-{rng.choice(['08', '09', '10'])}-{rng.randint(1, 28):02d}",
                           order_id(rng.randint(1, 6)), rng.choice(skus), rng.randint(1, 3),
                           f"{rng.randint(0, 6000) / 100:.2f}"))
    for i in range(rng.randint(0, 10)):
        rows.append(ret(f"rt-{i}", f"2026-{rng.choice(['08', '09', '10'])}-{rng.randint(1, 28):02d}",
                        order_id(rng.randint(1, 6)), rng.choice(skus), rng.randint(1, 2)))
    for i, sku in enumerate(skus):
        rows.append(value(f"v-{i}", sku, f"{rng.randint(100, 3000) / 100:.2f}"))
    return rows


def test_seeded_grid_figures_never_exceed_the_money_that_moved(on):
    for seed in range(120):
        rows = _random_file(random.Random(seed))
        answer = detect(body(rows))
        refunded = {}
        for r in rows:
            if r["report"] == "refunds":
                refunded[r["amazon_order_id"]] = refunded.get(r["amazon_order_id"], Decimal(0)) + Decimal(r["amount"])
        paid = {r["record_id"]: r for r in rows if r["report"] == "reimbursements"}
        values = {r["sku"]: Decimal(r["amount"]) for r in rows if r["report"] == "sku_values"}
        for f in answer["findings"]:
            amount = Decimal(figure(f)) if f["recoverable_value"] else None
            if f["entity_type"] == "amazon_order" and amount is not None:
                assert amount <= refunded[f["entity_id"]], (seed, f)
            if f["entity_type"] == "reimbursement":
                r = paid[f["entity_id"]]
                assert amount == values[r["sku"]] * int(r["quantity_cash"]) - Decimal(r["amount"]), (seed, f)
            if f["entity_type"] == "fnsku" and amount is not None:
                per_unit = [Decimal(r["amount"]) / int(r["quantity_cash"]) for r in paid.values()
                            if r["fnsku"] == f["entity_id"] and int(r["quantity_cash"]) > 0]
                assert amount <= min(per_unit) * _lost_units(rows, f["entity_id"]), (seed, f)
        assert check_all([Finding.model_validate(f) for f in answer["findings"]]) == []


def _lost_units(rows: list[dict], fnsku: str) -> int:
    return sum(int(r["quantity"]) for r in rows if r["report"] == "inventory_adjustments" and r["fnsku"] == fnsku
               and r["reason"] in ("lost_warehouse", "damaged_warehouse"))


def test_units_claimed_by_p1_and_p3_never_overlap(on):
    """P1 claims only units with no reimbursement; P3 only units with one. For each FNSKU, the units P1 claims plus
    every unit reimbursed never exceed the units lost or damaged (so no unit is in both)."""
    for seed in range(120):
        rows = _random_file(random.Random(1000 + seed))
        for f in detect(body(rows))["findings"]:
            if f["entity_type"] != "fnsku":
                continue
            claimed = int(f["cause_description"].split(" ", 1)[0])
            reimbursed = sum(int(r["quantity_cash"]) + int(r["quantity_inventory"]) for r in rows
                             if r["report"] == "reimbursements" and r["fnsku"] == f["entity_id"])
            assert claimed + reimbursed <= _lost_units(rows, f["entity_id"]), seed


# ---- end to end: store scan + FBA route -> rr_report -> CLI ------------------------------------------------------

import test_store_api_report as store_tests  # noqa: E402  (a fake connected store, the real /stores routes)

store = store_tests.store
simulate_scan = store_tests.simulate_scan


@pytest.fixture
def scan(store):  # noqa: F811  (the pytest fixture of that name)
    store.fake.shops["acme-store"] = []
    assert http.post("/stores/sync", json={"client_id": "acme"}).status_code == 200
    return simulate_scan(http, "acme")


def test_end_to_end_route_to_report(on, scan, tmp_path):
    answer = detect(body(planted()))
    (tmp_path / "scan.json").write_text(json.dumps(scan))
    (tmp_path / "fba.json").write_text(json.dumps(answer))
    rep, md = rr_report.report_from_file(str(tmp_path / "scan.json"), str(tmp_path / "fba.json"))
    row = next(a for a in rep["agents"] if a["agent_id"] == fba.AGENT_ID)
    assert row["covered"] and not row["partial"] and row["findings"] == 9
    assert row["estimated_usd_in_window"] == "54.00" and row["observed_usd_in_window"] is None
    assert row["findings_without_figure"] == 3
    assert not any(p["agent_id"] == fba.AGENT_ID for p in rep["projections"])
    fba_rows = [r for r in rep["findings"] if r["agent_id"] == fba.AGENT_ID]
    assert all(r["on_ledger"] is False and r["quotable"] is False for r in fba_rows)
    assert rep["evidence_counts"]["ESTIMATED"] >= 6 and rep["evidence_counts"]["UNKNOWN"] >= 3
    assert "| Amazon FBA reimbursements | yes | 9 | — | est. $54.00 | — |" in md
    assert "### Amazon FBA reimbursements — FNSKU `X00FAKE001`" in md
    assert f"### Amazon FBA reimbursements — Amazon order `{order_id(1)}`" in md
    assert "### Amazon FBA reimbursements — Amazon reimbursement `R-1007`" in md
    assert md.count("- From the Amazon files you exported; not on ZBM's evidence ledger.") == 9
    assert "they are not on the ledger" in md.lower() or "They are not on the ledger" in md
    assert "refunds: 7 of 7 rows read, 7 declared" in md and "left out: 1 not usd" in md


def test_end_to_end_partial_file_shows_not_covered_in_the_report(on, scan):
    answer = detect(body(planted(), customer_returns={"row_count": 5}))
    rep = rr_report.build_report(scan, fba_reimbursement=answer)
    md = rr_report.render_markdown(rep)
    row = next(a for a in rep["agents"] if a["agent_id"] == fba.AGENT_ID)
    assert row["partial"] is True
    assert "| Amazon FBA reimbursements | partly — partly covered: P2 refunds" in md
    assert ("| Refunded units neither returned nor reimbursed | NOT COVERED — 2 customer returns rows received of "
            "the 5 the export declared |") in md
    assert "customer returns: 2 of 2 rows read, 5 declared" in md and "NOT USED" in md


def test_end_to_end_switch_off_shows_not_covered(monkeypatch, scan):
    monkeypatch.delenv(fba.SWITCH_ENV, raising=False)
    rep = rr_report.build_report(scan, fba_reimbursement=detect(body(planted())))
    md = rr_report.render_markdown(rep)
    assert "| Amazon FBA reimbursements | NOT COVERED — the FBA reimbursement check is switched off" in md


def test_report_without_the_fba_answer_is_unchanged(scan):
    assert rr_report.build_report(scan) == rr_report.build_report(scan, fba_reimbursement=None)
    assert "fba_reimbursement" not in rr_report.build_report(scan)
    assert "Amazon" not in rr_report.render_markdown(rr_report.build_report(scan))


def test_cli_attaches_the_fba_answer(on, scan, tmp_path):
    import runpy

    (tmp_path / "scan.json").write_text(json.dumps(scan))
    (tmp_path / "fba.json").write_text(json.dumps(detect(body(planted()))))
    out = tmp_path / "out.md"
    argv = ["rr_report.py", str(tmp_path / "scan.json"), "--md", str(out), "--fba", str(tmp_path / "fba.json")]
    old = sys.argv
    sys.argv = argv
    try:
        with pytest.raises(SystemExit) as done:
            runpy.run_path(str(DEVTOOLS / "rr_report.py"), run_name="__main__")
    finally:
        sys.argv = old
    assert done.value.code == 0
    assert "| Amazon FBA reimbursements | yes | 9 |" in out.read_text()


@pytest.mark.parametrize("break_it,reason", [
    (lambda a: a["findings"][0].update(client_id="other"), "another client"),
    (lambda a: a["findings"][0].update(evidence_class="OBSERVED"), "evidence class"),
    (lambda a: a["findings"][0].update(agent_id="discount-misuse-v1"), "another agent"),
    (lambda a: a["coverage"]["checks"]["fba_lost_unreimbursed"].update(covered=False), "not mark covered"),
    (lambda a: a["coverage"]["checks"].pop("fba_below_recorded_value"), "three rules"),
    (lambda a: a["coverage"].update(covered=False), "disagrees"),
    (lambda a: a["findings"].append(dict(a["findings"][0])), "listed twice"),
    (lambda a: a["coverage"].update(agent_id="x"), "not an answer"),
])
def test_report_refuses_an_inconsistent_fba_answer(on, scan, break_it, reason):
    answer = detect(body(planted()))
    answer["findings"].sort(key=lambda f: (f["entity_type"] != "fnsku", f["finding_id"]))
    break_it(answer)
    with pytest.raises(rr_report.ReportInputError, match=reason):
        rr_report.build_report(scan, fba_reimbursement=answer)


def test_report_refuses_the_fba_check_listed_twice(on, scan):
    scan["store_coverage"]["agents"][fba.AGENT_ID] = {"covered": True, "why": "x"}
    with pytest.raises(rr_report.ReportInputError, match="already lists"):
        rr_report.build_report(scan, fba_reimbursement=detect(body(planted())))


def test_body_of_the_largest_legal_request_is_within_the_route_limit():
    assert api.ROUTE_BODY_LIMITS[ROUTE] <= api.MAX_BODY_BYTES == 35 * 1024 * 1024
    assert list(itertools.islice(api.FbaReimbursementRequest.model_fields, 2)) == ["client_id", "rows"]


def test_worst_case_legal_body_with_the_switch_on_is_read_and_not_covered(on):
    from test_body_limits import worst_body

    raw = worst_body("rows")
    r = http.post(ROUTE, content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == 200, r.text[:300]
    answer = r.json()
    assert answer["findings"] == [] and answer["coverage"]["covered"] is False
    assert answer["coverage"]["reports"]["inventory_adjustments"]["received"] == 1000


def test_amounts_beyond_the_money_range_never_fail_the_request_and_are_disclosed(on):
    big = "999999999999999.99"
    rows = [refund("rf-1", "2026-09-01", order_id(1), "FAKE-MUG", 2, big),
            # Round 5 (canonical events): rf-2 moved from 09-02 to 09-05. Date-only days within two days of each
            # other may be one day in two time zones, so two equal lines then are one refund line.
            refund("rf-2", "2026-09-05", order_id(1), "FAKE-MUG", 2, big),
            # AEGIS round 2 (DOUBLE_SPEND fba_reimbursement.py:361): two refund lines of one SKU are never added up
            # (they may be partials of the same units): 2 units refunded (the largest single line), 1 returned.
            # Was "3 returned, 1 of 4 left", which assumed the summing reading the file cannot prove.
            ret("rt-1", "2026-09-03", order_id(1), "FAKE-MUG", 1),
            refund("rf-3", "2026-09-01", order_id(2), "FAKE-MUG", 1, big),
            refund("rf-4", "2026-09-01", order_id(2), "FAKE-CUP", 1, big),
            adj("adj-1", "2026-09-01", "X00FAKE001", 999_999_999, "lost_warehouse"),
            reimb("R-1", "2026-09-02", "X00FAKE001", "FAKE-MUG", 1, 0, big),
            reimb("R-2", "2026-09-02", "X00FAKE002", "FAKE-MUG", 999_999_999, 0, "1.00"),
            value("v-1", "FAKE-MUG", big)]
    answer = detect(body(rows))
    found = by_entity(answer)
    one = found[("amazon_order", order_id(1))]                  # 1 of 2 left: half of one line at the bound
    assert figure(one) == "499999999999999.99" and "$499999999999999.99 refunded for them" in one["cause_description"]
    two = found[("amazon_order", order_id(2))]                  # two SKUs at the bound: the sum is out of range
    assert figure(two) is None and "beyond the money range" in two["cause_description"]
    lost = found[("fnsku", "X00FAKE001")]
    assert figure(lost) is None and "beyond the money range" in lost["cause_description"]
    assert answer["coverage"]["reports"]["reimbursements"]["left_out"] == {"beyond_money_range": 1}
    assert check_all([Finding.model_validate(f) for f in answer["findings"]]) == []
