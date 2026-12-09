"""Lane P (fba-reimbursement-v1) independent adversarial tests, tester eng-leak-22, Dec 9 2026.

Written from the spec (docs/rr/fba-reimbursement.md) and the builder's claims, not from the builder's tests, and run
through the real entrypoints: ``POST /agents/fba-reimbursement/detect`` (FastAPI app in-process), then
``rr_report.build_report`` / ``render_markdown`` and the ``devtools/rr_report.py --fba`` CLI.

Every identifier is invented (FNSKU X00TST..., orders 111-0000000-9NNNNNN, reimbursements T-NNNN, SKUs TST-...);
no real ASIN, FNSKU, seller id, order or person. Defects found are pinned as ``xfail(strict=True)`` with their id in
/home/claude/briefs/fba-findings.md (FBA-T<n>): each flips to XPASS, and fails strictly, once the defect is fixed.
"""

from __future__ import annotations

import json
import random
import runpy
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api
import rr_report
from agents import fba_reimbursement as fba
from conftest import TEST_SERVICE_TOKEN

ROUTE = "/agents/fba-reimbursement/detect"
AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
http = TestClient(api.app, headers=AUTH)
DEVTOOLS = Path(__file__).resolve().parents[1] / "devtools"
START = "2026-08-01T00:00:00Z"
END = "2026-11-30T23:59:59Z"
RET_START = "2026-07-01T00:00:00Z"
KINDS = ("inventory_adjustments", "reimbursements", "customer_returns", "refunds", "sku_values")
P1, P2, P3 = fba.METHOD_LOST, fba.METHOD_REFUND, fba.METHOD_BELOW


# ---- my own fake-file builders (not the builder's fixtures) ----------------------------------------------------

def oid(n: int) -> str:
    return f"111-0000000-9{n:06d}"


def lost(rid: str, date: str, fnsku: str, qty: int, reason: str = "lost_warehouse") -> dict:
    return {"report": "inventory_adjustments", "record_id": rid, "date": date, "fnsku": fnsku, "quantity": str(qty),
            "reason": reason}


def paid(rid: str, date: str, fnsku: str, cash: int, inv: int, amount: str, *, sku: str | None = "TST-A",
         order: str | None = None, original: str | None = None, currency: str = "USD") -> dict:
    row = {"report": "reimbursements", "record_id": rid, "date": date, "fnsku": fnsku, "quantity_cash": str(cash),
           "quantity_inventory": str(inv), "amount": amount, "currency": currency}
    for key, val in (("sku", sku), ("amazon_order_id", order), ("original_reimbursement_id", original)):
        if val is not None:
            row[key] = val
    return row


def refunded(rid: str, date: str, order: str, sku: str, qty: int, amount: str, currency: str = "USD") -> dict:
    return {"report": "refunds", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty), "amount": amount, "currency": currency}


def returned(rid: str, date: str, order: str, sku: str, qty: int) -> dict:
    return {"report": "customer_returns", "record_id": rid, "date": date, "amazon_order_id": order, "sku": sku,
            "quantity": str(qty)}


def worth(rid: str, sku: str, amount: str, basis: str = "replacement_cost") -> dict:
    return {"report": "sku_values", "record_id": rid, "sku": sku, "amount": amount, "currency": "USD",
            "reason": basis}


def headers(rows: list[dict], **over: dict) -> list[dict]:
    out = []
    for kind in KINDS:
        h = {"report": kind, "period_start": RET_START if kind == "customer_returns" else START, "period_end": END,
             "row_count": sum(1 for r in rows if r["report"] == kind)}
        h.update(over.get(kind, {}))
        out.append(h)
    return out


def payload(rows: list[dict], client: str = "acme", **over: dict) -> dict:
    return {"client_id": client, "rows": rows, "reports": headers(rows, **over)}


def post(body: dict) -> dict:
    r = http.post(ROUTE, json=body)
    assert r.status_code == 200, r.text[:600]
    return r.json()


def figures(answer: dict, method: str) -> dict[str, str | None]:
    return {f["entity_id"]: (f["recoverable_value"] or {}).get("amount_usd")
            for f in answer["findings"] if f["methodology_id"] == method}


def total(answer: dict) -> Decimal:
    return sum((Decimal(f["recoverable_value"]["amount_usd"]) for f in answer["findings"]
                if f["recoverable_value"]), Decimal(0))


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fba.SWITCH_ENV, "1")


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv(fba.SWITCH_ENV, raising=False)


# ---- switch parity and customer columns --------------------------------------------------------------------------

CUSTOMER_KEYS = ["buyer_email", "buyer_name", "customer_comments", "ship_address", "phone"]


@pytest.mark.parametrize("state", ["on", "off"])
@pytest.mark.parametrize("key", CUSTOMER_KEYS)
@pytest.mark.parametrize("where", ["row", "header", "rules", "top"])
def test_customer_columns_are_refused_whatever_the_switch(monkeypatch, state, key, where):
    if state == "on":
        monkeypatch.setenv(fba.SWITCH_ENV, "1")
    else:
        monkeypatch.delenv(fba.SWITCH_ENV, raising=False)
    rows = [lost("a-1", "2026-09-01", "X00TST1", 1)]
    body = payload(rows)
    target = {"row": body["rows"][0], "header": body["reports"][0], "top": body}.get(where)
    if where == "rules":
        body["rules"] = {key: "x"}
    else:
        target[key] = "Jane Example"
    r = http.post(ROUTE, json=body)
    assert r.status_code == 422, r.text[:300]
    assert key in r.text and "Jane Example" not in r.text


@pytest.mark.parametrize("value", ["1 ", "01", "1\t", "TRUE", "on", "1.0"])
def test_switch_is_on_only_for_exactly_1(monkeypatch, value):
    monkeypatch.setenv(fba.SWITCH_ENV, value)
    rows = [lost("a-1", "2026-09-01", "X00TST1", 1)]
    answer = post(payload(rows))
    assert answer["findings"] == [] and answer["coverage"]["covered"] is False
    assert set(answer["coverage"]["checks"]) == {P1, P2, P3}
    assert all(not c["covered"] and "switched off" in c["why"] for c in answer["coverage"]["checks"].values())


def test_switch_parity_same_422s_and_same_answer_shape(monkeypatch):
    bad = payload([lost("a-1", "2026-09-01", "X00TST1", 1)])
    bad["reports"].append(dict(bad["reports"][0]))  # two headers for one report
    future = payload([])
    future["reports"][0]["period_end"] = "2099-01-01T00:00:00Z"
    good = payload([lost("a-1", "2026-09-01", "X00TST1", 1)])
    shapes = {}
    for state in ("0", "1"):
        monkeypatch.setenv(fba.SWITCH_ENV, state)
        assert http.post(ROUTE, json=bad).status_code == 422
        assert http.post(ROUTE, json=future).status_code == 422
        ans = post(good)
        shapes[state] = (sorted(ans), sorted(ans["coverage"]), sorted(ans["coverage"]["checks"]))
    assert shapes["0"] == shapes["1"]


def test_the_route_needs_the_token_in_both_states(monkeypatch):
    raw = TestClient(api.app)
    for state in ("0", "1"):
        monkeypatch.setenv(fba.SWITCH_ENV, state)
        assert raw.post(ROUTE, json=payload([])).status_code == 401


# ---- hidden failures must never show as covered ----------------------------------------------------------------

def test_rows_over_the_cap_are_a_422_never_a_silent_cut(on):
    rows = [lost(f"a-{i}", "2026-09-01", "X00TST1", 1, "other") for i in range(1001)]
    r = http.post(ROUTE, json=payload(rows))
    assert r.status_code == 422 and "rows" in r.text


def test_a_full_request_of_a_bigger_export_is_not_covered_and_says_so(on):
    rows = [lost(f"a-{i}", "2026-09-01", "X00TST1", 1) for i in range(1000)]
    answer = post(payload(rows, inventory_adjustments={"row_count": 4321}))
    assert answer["findings"] == []
    assert answer["coverage"]["checks"][P1]["covered"] is False
    assert "1000 inventory adjustments rows received of the 4321" in answer["coverage"]["checks"][P1]["why"]
    assert answer["coverage"]["reports"]["inventory_adjustments"]["usable"] is False


def test_a_report_with_no_header_is_not_covered_even_with_rows(on):
    rows = [lost("a-1", "2026-09-01", "X00TST1", 2)]
    body = payload(rows)
    body["reports"] = [h for h in body["reports"] if h["report"] != "reimbursements"]
    answer = post(body)
    assert answer["findings"] == [] or all(f["methodology_id"] != P1 for f in answer["findings"])
    assert answer["coverage"]["checks"][P1]["covered"] is False
    assert answer["coverage"]["checks"][P3]["covered"] is False


def test_reports_whose_periods_do_not_overlap_judge_nothing(on):
    rows = [lost("a-1", "2026-08-05", "X00TST1", 2), refunded("f-1", "2026-08-05", oid(1), "TST-A", 1, "30.00")]
    answer = post(payload(rows, reimbursements={"period_start": "2026-10-01T00:00:00Z"},
                          inventory_adjustments={"period_end": "2026-09-30T23:59:59Z"},
                          refunds={"period_end": "2026-09-30T23:59:59Z"}))
    assert answer["findings"] == []
    assert answer["coverage"]["checks"][P1]["covered"] is False
    assert answer["coverage"]["checks"][P2]["covered"] is False
    assert answer["coverage"]["covered"] is True  # P3 still ran
    assert "partly covered" in answer["coverage"]["why"]


def test_a_date_only_row_before_a_pacific_period_start_makes_the_report_unusable(on):
    rows = [lost("a-1", "2026-08-01", "X00TST1", 1)]
    answer = post(payload(rows, inventory_adjustments={"period_start": "2026-08-01T07:00:00Z"}))
    cov = answer["coverage"]
    assert cov["checks"][P1]["covered"] is False and "row 0" in cov["checks"][P1]["why"]
    assert answer["findings"] == []


@pytest.mark.parametrize("cell,bad", [("amount", "1e3"), ("amount", "-5.00"), ("amount", "5.001"),
                                      ("amount", "١٥.00"), ("quantity_cash", "²"),
                                      ("quantity_cash", "+1"), ("date", "2026-09-01T00:00:00"),
                                      ("currency", "")])
def test_odd_cells_refuse_the_row_and_never_echo_it(on, cell, bad):
    row = paid("T-1", "2026-09-01", "X00TST1", 1, 0, "5.00")
    row[cell] = bad
    answer = post(payload([lost("a-1", "2026-09-01", "X00TST1", 2), row]))
    assert answer["coverage"]["reports"]["reimbursements"]["usable"] is False
    assert all(f["methodology_id"] not in (P1, P3) for f in answer["findings"])
    if bad:
        assert bad not in json.dumps(answer, ensure_ascii=False)


# ---- boundary dates ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("date,judged", [("2026-10-31T00:00:00Z", True), ("2026-10-31T00:00:01Z", False),
                                         ("2026-10-30T17:00:00-07:00", True), ("2026-10-30T17:00:01-07:00", False)])
def test_p1_exactly_30_days_before_a_midnight_end(on, date, judged):
    rows = [lost("a-1", date, "X00TST1", 1), paid("T-1", "2026-09-01", "X00TST9", 1, 0, "5.00")]
    answer = post(payload(rows, inventory_adjustments={"period_end": "2026-11-30T00:00:00Z"},
                          reimbursements={"period_end": "2026-11-30T00:00:00Z"}))
    assert ("X00TST1" in figures(answer, P1)) is judged


@pytest.mark.parametrize("date,judged", [("2026-10-16T00:00:00Z", True), ("2026-10-16T00:00:01Z", False)])
def test_p2_exactly_45_days_before_a_midnight_end(on, date, judged):
    rows = [refunded("f-1", date, oid(1), "TST-A", 1, "30.00")]
    ends = {k: {"period_end": "2026-11-30T00:00:00Z"} for k in ("refunds", "customer_returns", "reimbursements")}
    answer = post(payload(rows, **ends))
    assert (oid(1) in figures(answer, P2)) is judged


@pytest.mark.parametrize("date,judged", [("2026-07-31T00:00:00Z", True), ("2026-07-30T23:59:59Z", False)])
def test_p2_needs_the_returns_report_to_start_30_days_before_the_refund(on, date, judged):
    rows = [refunded("f-1", date, oid(1), "TST-A", 1, "30.00")]
    answer = post(payload(rows, refunds={"period_start": "2026-07-01T00:00:00Z"},
                          reimbursements={"period_start": "2026-07-01T00:00:00Z"}))
    assert (oid(1) in figures(answer, P2)) is judged


# ---- money that moved: multi-unit, partial, currency, shipping ---------------------------------------------------

def test_multi_unit_order_values_only_the_units_left(on):
    rows = [refunded("f-1", "2026-09-01", oid(1), "TST-A", 3, "45.00"),
            returned("r-1", "2026-09-10", oid(1), "TST-A", 1),
            paid("T-1", "2026-09-20", "X00TST1", 1, 0, "12.00", order=oid(1))]
    answer = post(payload(rows))
    assert figures(answer, P2) == {oid(1): "15.00"}


def test_figures_never_exceed_the_refund_even_with_thirds(on):
    rows = [refunded("f-1", "2026-09-01", oid(1), "TST-A", 3, "10.00"),
            refunded("f-2", "2026-09-01", oid(1), "TST-B", 3, "0.02"),
            returned("r-1", "2026-09-10", oid(1), "TST-A", 1)]
    answer = post(payload(rows))
    assert figures(answer, P2) == {oid(1): "6.68"}  # 10.00 x 2/3 = 6.66 (down) + 0.02 x 3/3 = 0.02


def test_non_usd_refund_never_carries_money(on):
    rows = [refunded("f-1", "2026-09-01", oid(1), "TST-A", 1, "30.00", currency="CAD"),
            refunded("f-2", "2026-09-01", oid(2), "TST-A", 1, "30.00", currency="usd")]
    answer = post(payload(rows))
    assert figures(answer, P2) == {oid(2): "30.00"}
    assert answer["coverage"]["reports"]["refunds"]["left_out"] == {"not_usd": 1}


def test_p1_values_left_units_at_the_lowest_unit_amount_paid(on):
    rows = [lost("a-1", "2026-09-01", "X00TST1", 5), paid("T-1", "2026-09-05", "X00TST1", 1, 0, "11.00"),
            paid("T-2", "2026-09-06", "X00TST1", 3, 0, "10.00"), paid("T-3", "2026-09-07", "X00TST1", 1, 0, "99.00",
                                                                        currency="EUR")]
    answer = post(payload(rows))
    assert figures(answer, P1) == {}  # 5 lost - 5 reimbursed (EUR units still count)
    rows[0] = lost("a-1", "2026-09-01", "X00TST1", 7)
    answer = post(payload(rows))
    assert figures(answer, P1) == {"X00TST1": "6.66"}  # 2 x 3.33 (10.00 / 3 down), never 11.00 or 99.00


def test_p1_found_units_at_any_date_are_subtracted(on):
    rows = [lost("a-1", "2026-09-01", "X00TST1", 3), lost("a-2", "2026-11-25", "X00TST1", 1, "Found"),
            paid("T-1", "2026-09-05", "X00TST1", 1, 0, "8.00")]
    answer = post(payload(rows))
    assert figures(answer, P1) == {"X00TST1": "8.00"}  # 3 lost - 1 found (after the cutoff) - 1 paid = 1 x 8.00


def test_inventory_only_reimbursement_counts_against_p1_and_is_not_p3(on):
    rows = [lost("a-1", "2026-09-01", "X00TST1", 2), paid("T-1", "2026-09-05", "X00TST1", 0, 2, "0.00"),
            worth("v-1", "TST-A", "50.00")]
    answer = post(payload(rows))
    assert answer["findings"] == []


def test_p3_partial_reversal_is_net_and_exact(on):
    rows = [paid("T-1", "2026-09-01", "X00TST1", 3, 0, "30.00"),
            paid("T-2", "2026-09-10", "X00TST1", 1, 0, "10.00", original="T-1"),
            worth("v-1", "TST-A", "12.34")]
    answer = post(payload(rows))
    assert figures(answer, P3) == {"T-1": "4.68"}  # 2 x 12.34 - 20.00


def test_overlapping_exports_concatenated_count_each_record_once(on):
    one = [lost("a-1", "2026-09-01", "X00TST1", 3), paid("T-1", "2026-09-05", "X00TST1", 1, 0, "9.00"),
           refunded("f-1", "2026-09-01", oid(1), "TST-A", 1, "30.00")]
    single = post(payload(one))
    doubled = post(payload(one + one))  # the same records in two overlapping exports; header declares both
    assert {(f["methodology_id"], f["entity_id"]) for f in single["findings"]} == \
        {(f["methodology_id"], f["entity_id"]) for f in doubled["findings"]}
    assert total(single) == total(doubled) == Decimal("48.00")
    assert doubled["coverage"]["reports"]["inventory_adjustments"]["left_out"] == {"duplicate_row": 1}


# ---- disjoint units across P1 / P2 / P3 --------------------------------------------------------------------------

def test_one_order_reimbursement_with_sku_splits_units_between_p2_and_p3(on):
    rows = [refunded("f-1", "2026-09-01", oid(1), "TST-A", 2, "60.00"),
            paid("T-1", "2026-09-20", "X00TST1", 1, 0, "5.00", order=oid(1)),
            worth("v-1", "TST-A", "20.00")]
    answer = post(payload(rows))
    assert figures(answer, P2) == {oid(1): "30.00"} and figures(answer, P3) == {"T-1": "15.00"}
    assert total(answer) <= Decimal("60.00")


def _grid_file(rng: random.Random) -> list[dict]:
    rows: list[dict] = []
    fnskus = [f"X00TSTG{i}" for i in range(3)]
    skus = ["TST-A", "TST-B"]
    n = 0
    for f in fnskus:
        for _ in range(rng.randint(0, 3)):
            n += 1
            rows.append(lost(f"a-{n}", f"2026-{rng.choice(['08', '09', '10'])}-1{rng.randint(0, 9)}", f,
                             rng.randint(1, 4), rng.choice(["lost_warehouse", "damaged_warehouse", "found", "other"])))
    ids = []
    for _ in range(rng.randint(0, 5)):
        n += 1
        cash, inv = rng.randint(0, 3), rng.randint(0, 2)
        if cash + inv == 0:
            cash = 1
        amt = f"{rng.randint(0, 4000) / 100:.2f}" if cash else "0.00"
        rid = f"T-{n}"
        rows.append(paid(rid, "2026-09-1" + str(rng.randint(0, 9)), rng.choice(fnskus), cash, inv, amt,
                         sku=rng.choice(skus + [None]), order=rng.choice([None, oid(1), oid(2)])))
        ids.append((rid, cash, inv, amt))
    if ids and rng.random() < 0.5:
        rid, cash, inv, amt = rng.choice(ids)
        n += 1
        c = rng.randint(0, cash)
        i = rng.randint(0, inv) if c == 0 else 0
        if c + i == 0:
            c = cash or 0
            i = 0 if c else max(inv, 1)
        rows.append(paid(f"T-{n}", "2026-10-20", "X00TSTG0", c, i, f"{Decimal(amt) / 2:.2f}" if c else "0.00",
                         original=rid))
    for o in (1, 2, 3):
        for s in skus:
            if rng.random() < 0.6:
                n += 1
                rows.append(refunded(f"f-{n}", "2026-09-0" + str(rng.randint(1, 9)), oid(o), s, rng.randint(1, 3),
                                     f"{rng.randint(0, 9000) / 100:.2f}"))
            if rng.random() < 0.3:
                n += 1
                rows.append(returned(f"r-{n}", "2026-09-2" + str(rng.randint(0, 9)), oid(o), s, rng.randint(1, 2)))
    rows += [worth("v-1", "TST-A", f"{rng.randint(1, 3000) / 100:.2f}"), worth("v-2", "TST-B", "7.77")]
    return rows


def test_seeded_grid_money_bounds_and_unit_bounds(on):
    for seed in range(120):
        rows = _grid_file(random.Random(9000 + seed))
        answer = post(payload(rows))
        refunds_by_order: dict[str, Decimal] = {}
        for r in rows:
            if r["report"] == "refunds":
                refunds_by_order[r["amazon_order_id"]] = refunds_by_order.get(r["amazon_order_id"], Decimal(0)) \
                    + Decimal(r["amount"])
        for order, fig in figures(answer, P2).items():
            assert fig is None or Decimal(fig) <= refunds_by_order[order], (seed, order)
        lost_units = {}
        for r in rows:
            if r["report"] == "inventory_adjustments" and r["reason"] in ("lost_warehouse", "damaged_warehouse"):
                lost_units[r["fnsku"]] = lost_units.get(r["fnsku"], 0) + int(r["quantity"])
        max_paid = max([Decimal(r["amount"]) for r in rows if r["report"] == "reimbursements"] or [Decimal(0)])
        for f in answer["findings"]:
            v = f["recoverable_value"]
            assert (v is None) == (f["evidence_class"] == "UNKNOWN"), seed
            assert f["evidence_class"] in ("ESTIMATED", "UNKNOWN")
            if f["methodology_id"] == P1 and v:
                assert Decimal(v["amount_usd"]) <= lost_units[f["entity_id"]] * max_paid, seed
        assert len({f["finding_id"] for f in answer["findings"]}) == len(answer["findings"])


# ---- injection into the client's Markdown report -----------------------------------------------------------------

import test_store_api_report as store_tests  # noqa: E402  (fake connected store, the real /stores routes)

store = store_tests.store


@pytest.fixture
def scan(store):  # noqa: F811
    store.fake.shops["acme-store"] = []
    assert http.post("/stores/sync", json={"client_id": "acme"}).status_code == 200
    return store_tests.simulate_scan(http, "acme")


def test_link_and_formula_cells_never_become_markdown_links_or_formulas(on, scan, tmp_path):
    evil_order = "https://evil.example/pay"
    rows = [refunded("f-1", "2026-09-01", evil_order, "=HYPERLINK(\"https://evil.example\";\"x\")", 1, "30.00"),
            refunded("f-2", "2026-09-01", oid(2), "[click](https://evil.example)", 1, "20.00"),
            paid("T-1", "2026-09-01", "X00TST1", 1, 0, "5.00", sku="<img src=x onerror=alert(1)>"),
            worth("v-1", "<img src=x onerror=alert(1)>", "20.00")]
    answer = post(payload(rows))
    assert set(figures(answer, P2)) == {evil_order, oid(2)}
    (tmp_path / "scan.json").write_text(json.dumps(scan))
    (tmp_path / "fba.json").write_text(json.dumps(answer))
    out = tmp_path / "out.md"
    argv = ["rr_report.py", str(tmp_path / "scan.json"), "--md", str(out), "--fba", str(tmp_path / "fba.json")]
    old = sys.argv
    try:
        sys.argv = argv
        with pytest.raises(SystemExit) as ex:
            runpy.run_path(str(DEVTOOLS / "rr_report.py"), run_name="__main__")
    finally:
        sys.argv = old
    assert ex.value.code in (0, None)
    md = out.read_text()
    assert "=HYPERLINK" not in md and "<img" not in md and "](https://evil" not in md
    for line in md.splitlines():
        if "evil.example" in line:
            # only ever inside a code span: no bare autolink
            stripped = line
            for span in ("`" + evil_order + "`", "` " + evil_order + " `"):
                stripped = stripped.replace(span, "")
            assert "evil.example" not in stripped, line


def test_report_totals_match_the_route_and_are_not_added_to_other_classes(on, scan):
    rows = [lost("a-1", "2026-09-01", "X00TST1", 3), paid("T-1", "2026-09-05", "X00TST1", 1, 0, "9.00"),
            refunded("f-1", "2026-09-01", oid(1), "TST-A", 1, "30.00"), worth("v-1", "TST-A", "10.00")]
    answer = post(payload(rows))
    rep = rr_report.build_report(scan, fba_reimbursement=answer)
    row = next(a for a in rep["agents"] if a["agent_id"] == fba.AGENT_ID)
    assert Decimal(row["estimated_usd_in_window"]) == total(answer) == Decimal("49.00")  # 18 + 30 + 1
    assert row["observed_usd_in_window"] is None and row["modeled_usd_in_window"] is None
    assert not any(p["agent_id"] == fba.AGENT_ID for p in rep["projections"])


# ---- defects found (pinned; see /home/claude/briefs/fba-findings.md) ---------------------------------------------

@pytest.mark.xfail(strict=True, reason="FBA-T1 High: two partial refund lines of ONE unit count as two refunded units")
def test_fba_t1_partial_refund_in_two_lines_of_one_returned_unit_is_not_a_leak(on):
    rows = [refunded("f-1", "2026-09-01", oid(1), "TST-A", 1, "20.00"),
            refunded("f-2", "2026-09-03", oid(1), "TST-A", 1, "10.00"),
            returned("r-1", "2026-09-05", oid(1), "TST-A", 1)]
    answer = post(payload(rows))
    assert figures(answer, P2) == {}  # actual: {oid(1): "15.00"}


@pytest.mark.xfail(strict=True, reason="FBA-T2 Medium: a clean FBA answer of another client attaches to the report")
def test_fba_t2_another_clients_clean_answer_is_refused_by_the_report(on, scan):
    other = post(payload([lost("a-1", "2026-09-01", "X00TST1", 1), paid("T-1", "2026-09-02", "X00TST1", 1, 0,
                                                                         "5.00")], client="bravo"))
    assert other["findings"] == [] and other["coverage"]["covered"] is True
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan, fba_reimbursement=other)


@pytest.mark.xfail(strict=True, reason="FBA-T3 Medium: a reversal in another currency is subtracted from USD money")
def test_fba_t3_reversal_in_another_currency_never_makes_a_usd_shortfall(on):
    rows = [paid("T-1", "2026-09-01", "X00TST1", 2, 0, "18.00"),
            paid("T-2", "2026-09-10", "X00TST1", 1, 0, "1000.00", original="T-1", currency="JPY"),
            worth("v-1", "TST-A", "9.00")]
    answer = post(payload(rows))
    assert figures(answer, P3) == {}  # actual: {"T-1": "9.00"} (USD 18.00 - JPY 1000 clamped to 0)


@pytest.mark.xfail(strict=True, reason="FBA-T4 Medium: a units-only reversal doubles the P1 unit amount")
def test_fba_t4_p1_unit_amount_never_above_what_amazon_paid_per_unit(on):
    rows = [lost("a-1", "2026-09-01", "X00TST1", 3), paid("T-1", "2026-09-05", "X00TST1", 2, 0, "15.00"),
            paid("T-2", "2026-09-10", "X00TST1", 1, 0, "0.00", original="T-1")]
    answer = post(payload(rows))
    assert Decimal(figures(answer, P1)["X00TST1"]) <= Decimal("15.00")  # actual 30.00 (2 x $15.00 net per unit)


@pytest.mark.xfail(strict=True, reason="FBA-T5 Medium: an empty returns report makes every refund a covered leak")
def test_fba_t5_an_empty_returns_report_is_disclosed(on):
    rows = [refunded("f-1", "2026-09-01", oid(1), "TST-A", 1, "30.00")]
    answer = post(payload(rows))
    why = answer["coverage"]["checks"][P2]["why"] + answer["coverage"]["reports"]["customer_returns"]["why"]
    assert "no row" in why or "empty" in why or answer["coverage"]["checks"][P2]["covered"] is False


@pytest.mark.xfail(strict=True, reason="Q-P5 known: one unit lost in the returns flow is claimed by P1 and P2")
def test_qp5_a_unit_lost_in_the_returns_flow_is_claimed_once(on):
    rows = [lost("a-1", "2026-09-01", "X00TST1", 2), paid("T-1", "2026-09-05", "X00TST1", 1, 0, "7.00"),
            refunded("f-1", "2026-09-01", oid(1), "TST-A", 1, "30.00")]
    answer = post(payload(rows))
    # Same physical unit (returned by the customer, lost at the warehouse): at most the refund moved.
    assert total(answer) <= Decimal("30.00")  # actual 37.00 (P1 7.00 + P2 30.00)


@pytest.mark.xfail(strict=True, reason="FBA-T6 Low: SKU text compared case- and form-sensitively between reports")
def test_fba_t6_a_return_under_the_same_sku_in_another_case_is_matched(on):
    rows = [refunded("f-1", "2026-09-01", oid(1), "TST-A", 1, "30.00"),
            returned("r-1", "2026-09-05", oid(1), "tst-a", 1)]
    answer = post(payload(rows))
    assert figures(answer, P2) == {}  # actual: {oid(1): "30.00"}


@pytest.mark.xfail(strict=True, reason="FBA-T7 Low: an e-mail address passes as an order id into the report")
def test_fba_t7_an_email_shaped_identifier_is_refused(on):
    rows = [refunded("f-1", "2026-09-01", "jane.doe@example.com", "TST-A", 1, "30.00")]
    answer = post(payload(rows))
    assert "jane.doe@example.com" not in json.dumps(answer)
