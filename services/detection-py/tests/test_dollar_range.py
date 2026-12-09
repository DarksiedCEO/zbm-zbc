"""RR-P3 dollar-range estimator: certification against the RR-P3 pool (fixtures/mvp_pools, 235 requests per seed), the
benchmark table's integrity, every must-never, the rule order, exact arithmetic, and hostile input. The pool is
imported from its generator; this test never imports the pool's oracle, and the agent is given only the request
(never the key)."""

import ast
import copy
import hashlib
import json
import re
import statistics
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

import pytest

from agents import dollar_range as dr

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
MODULE = Path(dr.__file__)
DEV = ("dev-a", "dev-b", "dev-c")
COMPARED = ("finding_id", "status", "reason", "missing_factors", "method", "low_usd", "high_usd", "unit", "sources",
            "wide_range")


def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import dollar_range as gen
    return gen


def num(lo, hi=None):
    return {"low": lo, "high": lo if hi is None else hi}


def req(cls="ah_no_answer", fnums=None, cnums=None, vertical="home_services", consented=True, extra=()):
    detector = dr.DETECTOR_OF[cls]
    if fnums is None:
        fnums = {"missed_after_hours_calls_per_month": num("30")} if cls == "ah_no_answer" else {}
    if cnums is None:
        cnums = {"average_job_value_usd": num("350")}
    return {"client": {"business_id": "svc-a", "vertical": vertical, "numbers_consented": consented,
                       "numbers": cnums},
            "findings": [{"finding_id": "fnd-a", "detector_id": detector, "leak_class": cls, "numbers": fnums},
                         *extra]}


def line(r, i=0):
    return dr.price(r)["lines"][i]


# ---------------------------------------------------------------- certification on the RR-P3 pool
def _grade(seed):
    subjects, key = _pool().generate(seed)
    by_id = {k["pricing_id"]: k for k in key}
    tally, mismatches, widths, uncited = Counter(), [], [], 0
    for s in subjects:
        report = dr.price(s["request"])
        k = by_id[s["pricing_id"]]
        assert len(report["lines"]) == len(k["lines"])
        for got, want, f in zip(report["lines"], k["lines"], s["request"]["findings"]):
            for field in COMPARED:
                if json.dumps(got[field]) != json.dumps(want[field]):
                    mismatches.append((s["pricing_id"], field, got[field], want[field]))
            if [a["id"] for a in got["assumptions"]] != want["assumption_ids"]:
                mismatches.append((s["pricing_id"], "assumptions"))
            if got["status"] != "priced":
                continue
            tally["priced"] += 1
            for x in got["factors"]:
                tally["numbers"] += 2
                ok = _resolves(s["request"], f, x)
                tally["cited"] += 2 * ok
                uncited += 2 * (not ok)
            lo, hi, truth = Fraction(got["low_usd"]), Fraction(got["high_usd"]), Fraction(want["true_loss_usd"])
            tally["covered"] += lo <= truth <= hi
            widths.append(hi / lo if lo > 0 else Fraction(10 ** 12))
    return tally, mismatches, widths, uncited


def _resolves(request, finding, x):
    """A factor's numbers trace to exactly one client number or one benchmark row, with the same values."""
    sid = x["source_id"]
    if sid.startswith("benchmark:"):
        row = dr.TABLE.get(sid[len("benchmark:"):])
        return x["source_kind"] == "benchmark" and row is not None and (x["low"], x["high"]) == (row["low"], row["high"])
    if sid == f"client:business:{x['name']}":
        given = request["client"]["numbers"].get(x["name"])
    elif sid == f"client:finding:{finding['finding_id']}:{x['name']}":
        given = finding["numbers"].get(x["name"])
    else:
        return False
    return x["source_kind"] == "client" and given == {"low": x["low"], "high": x["high"]}


@pytest.mark.parametrize("seed", DEV)
def test_certification_on_every_dev_seed(seed):
    tally, mismatches, widths, uncited = _grade(seed)
    assert mismatches == []
    assert tally["priced"] >= 150
    assert uncited == 0                                          # kill bar
    assert tally["cited"] == tally["numbers"]                    # 100%
    assert tally["covered"] / tally["priced"] >= Fraction(80, 100)
    assert statistics.median(widths) <= 4


def test_dev_seeds_together_meet_the_bars():
    total, cover, widths = 0, 0, []
    for seed in DEV:
        tally, mismatches, w, uncited = _grade(seed)
        assert not mismatches and not uncited
        total += tally["priced"]
        cover += tally["covered"]
        widths += w
    assert total == 570
    assert cover / total >= Fraction(80, 100)
    assert statistics.median(widths) <= 4


def test_agent_never_imports_the_oracle_or_reads_answers():
    tree = ast.parse(MODULE.read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
        {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert mods == {"__future__", "datetime", "hashlib", "json", "re", "fractions", "pathlib"}
    text = MODULE.read_text()
    for word in ("poolgen", "oracle", "true_loss", "planted", "answers"):
        assert word not in text


# ---------------------------------------------------------------- class names are the detectors' own
def test_class_names_are_the_detectors_own():
    from agents import (abandoned_cart_coverage, affiliate_coupon_extension, broken_store_flows,
                        contract_pricing_term_drift, coupon_leaks, cross_channel_attribution, discount_misuse,
                        failed_payments, fix_verifier, form_reply_tester, gbp_completeness, platform_integration,
                        refund_anomalies, renewal_never_triggered, revenue_anomalies, review_health,
                        server_side_attribution, shipping_fee_leaks, tap_to_call)
    from zbm_schema import LeakCategory
    assert set(dr.CLASSES["RR-S1"]) == set(form_reply_tester.CLASSES)
    assert set(dr.CLASSES["RR-S3"]) == set(tap_to_call.FAULTS)
    assert set(dr.CLASSES["RR-S4"]) == set(gbp_completeness.CLASSES)
    assert set(dr.CLASSES["RR-S5"]) == set(review_health.CLASSES)
    for det in ("RR-S1", "RR-S2", "RR-S3", "RR-S4", "RR-S5", "RR-S6"):
        assert set(dr.CLASSES[det]) == set(fix_verifier.LEAK_CLASSES[det])
    ecommerce = {m.AGENT_ID for m in (abandoned_cart_coverage, affiliate_coupon_extension, contract_pricing_term_drift,
                                      cross_channel_attribution, discount_misuse, platform_integration,
                                      renewal_never_triggered, server_side_attribution, broken_store_flows,
                                      refund_anomalies, coupon_leaks, revenue_anomalies, shipping_fee_leaks,
                                      failed_payments)}
    assert ecommerce == set(dr.CLASSES) - {"RR-S1", "RR-S2", "RR-S3", "RR-S4", "RR-S5", "RR-S6"}
    assert {c for d in ecommerce for c in dr.CLASSES[d]} == {c.value for c in LeakCategory}
    for d in ecommerce:
        assert len(dr.CLASSES[d]) == 1


# ---------------------------------------------------------------- the benchmark table
RAW = dr.TABLE_PATH.read_bytes()


def test_table_rows_are_complete_and_their_values_are_quoted():
    doc = json.loads(RAW)
    assert len(doc["rows"]) == 3
    for row in doc["rows"]:
        assert row["url"].startswith("https://")
        assert row["published"] <= row["retrieved"] == "2026-11-30"
        for end in ("low", "high"):
            token = row[end + "_from"]["token"]
            assert any(token in e for e in row["excerpts"])
    assert dr.TABLE_SHA256 == hashlib.sha256(RAW).hexdigest()
    assert dr.price(req())["benchmark_table_sha256"] == dr.TABLE_SHA256


def test_every_benchmark_wiring_points_at_a_row_of_the_right_kind():
    for (cls, factor), rid in dr.BENCHMARK.items():
        assert dr.FACTORS[factor] == (dr.TABLE[rid]["kind"], "business")
        assert factor in dr.MODEL_FACTORS[dr.MODELS[cls]]


def _table_with(edit):
    doc = json.loads(RAW)
    edit(doc)
    return json.dumps(doc).encode()


def _row(doc, rid):
    return next(r for r in doc["rows"] if r["id"] == rid)


@pytest.mark.parametrize("edit", [
    lambda d: _row(d, "servicetitan_call_booking_rate").update(low="0.29"),                  # value != token
    lambda d: _row(d, "servicetitan_call_booking_rate").update(high="0.39"),
    lambda d: _row(d, "callrail_missed_call_outcomes").update(high="0.58"),                  # one minus 42%: no rule
    lambda d: _row(d, "callrail_missed_call_outcomes")["high_from"].update(rule="one_minus"),
    lambda d: _row(d, "klaviyo_abandoned_cart_email_rpr")["high_from"].update(rule="one_minus"),
    lambda d: _row(d, "klaviyo_abandoned_cart_email_rpr")["low_from"].update(token="$6.70"),  # not in an excerpt
    lambda d: _row(d, "klaviyo_abandoned_cart_email_rpr")["low_from"].update(token="6.77"),   # not a usd token
    lambda d: _row(d, "servicetitan_call_booking_rate").update(excerpts=["Regional median booking rates vary."]),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(excerpts=["rates of 128% and 38%"]),  # 28% inside 128%
    lambda d: _row(d, "servicetitan_call_booking_rate").update(url="http://www.servicetitan.com/x"),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(published="2026-12-01"),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(published="2026-10-32"),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(published="2026-02-31"),     # not a calendar date
    lambda d: _row(d, "servicetitan_call_booking_rate").update(retrieved="2026-11-31"),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(published="2025-02-29"),     # not a leap year
    lambda d: _row(d, "servicetitan_call_booking_rate").update(retrieved="2026-10-21"),     # before published
    lambda d: _row(d, "servicetitan_call_booking_rate").update(verticals=["plumbing"]),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(verticals=[]),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(title=""),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(extra="x"),
    lambda d: _row(d, "servicetitan_call_booking_rate").pop("excerpts"),
    lambda d: _row(d, "servicetitan_call_booking_rate").update(low="0.38", high="0.28"),
    lambda d: d["rows"].append(copy.deepcopy(d["rows"][0])),                                  # duplicate id
    lambda d: d.update(rows=[]),
    lambda d: d.update(extra=1),
])
def test_a_malformed_table_is_refused(edit):
    with pytest.raises(ValueError):
        dr.load_table(_table_with(edit))


# A token that is only the leading or trailing part of a longer number in the excerpts is not a standalone token.
# Each case is caught by one guard of the pattern: "$1" in "$13.70" only by the no-digit-after lookahead, "$6" in
# "$6.77" and "$1" in "$1,370" only by the no-separator-then-digit lookahead, "28%" in "1,28%" only by the
# no-digit-comma lookbehind and "28%" in "128%" only by the no-digit lookbehind.
@pytest.mark.parametrize("rid,end,value,token,excerpts", [
    ("klaviyo_abandoned_cart_email_rpr", "low", "1", "$1", None),
    ("klaviyo_abandoned_cart_email_rpr", "low", "6", "$6", None),
    ("klaviyo_abandoned_cart_email_rpr", "low", "1", "$1", ["Flows earned $1,370 in a month."]),
    ("servicetitan_call_booking_rate", "low", "0.28", "28%", ["rates of 1,28% and 38%"]),
    ("servicetitan_call_booking_rate", "low", "0.28", "28%", ["rates of 128% and 38%"]),
])
def test_a_token_inside_a_longer_number_is_refused(rid, end, value, token, excerpts):
    def edit(d):
        row = _row(d, rid)
        row.update({end: value, end + "_from": {"token": token, "rule": "as_stated"}})
        if excerpts is not None:
            row["excerpts"] = row["excerpts"] + excerpts if rid.startswith("klaviyo") else excerpts
    with pytest.raises(ValueError):
        dr.load_table(_table_with(edit))


def test_a_standalone_token_next_to_punctuation_is_accepted():
    """The committed tokens sit next to "(", ")", ":" and a sentence end; those are not parts of a longer number."""
    def edit(d):
        row = _row(d, "klaviyo_abandoned_cart_email_rpr")
        row["excerpts"] = row["excerpts"] + ["Top flows earned $13.70, then $13.70. Then ($13.70)."]
    assert dr.load_table(_table_with(edit)).keys() == dr.TABLE.keys()


def test_load_table_and_price_raise_only_value_error(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("boom")
    monkeypatch.setattr(dr, "_end", boom)
    with pytest.raises(ValueError):
        dr.load_table(RAW)
    monkeypatch.setattr(dr, "_validate", boom)
    with pytest.raises(ValueError):
        dr.price(req())


def test_table_parsing_refuses_json_numbers_duplicate_keys_and_bad_bytes():
    with pytest.raises(ValueError):
        dr.load_table(RAW.replace(b'"low": "0.28"', b'"low": 0.28'))
    with pytest.raises(ValueError):
        dr.load_table(RAW.replace(b'"low": "0.28",', b'"low": "0.28", "low": "0.28",'))
    for bad in (b"\xff", b"[", b"[" * 100_000, "x".encode() * 300_000, "rows"):
        with pytest.raises(ValueError):
            dr.load_table(bad)
    assert dr.load_table(RAW).keys() == dr.TABLE.keys()


def test_a_wiring_to_a_missing_or_wrong_row_is_refused(monkeypatch):
    monkeypatch.setitem(dr.BENCHMARK, ("ah_no_answer", "average_job_value_usd"), "servicetitan_call_booking_rate")
    with pytest.raises(ValueError):
        dr._check_wiring(dr.TABLE)
    monkeypatch.delitem(dr.BENCHMARK, ("ah_no_answer", "average_job_value_usd"))
    monkeypatch.setitem(dr.BENCHMARK, ("ah_no_answer", "missed_call_lost_share"), "no_such_row")
    with pytest.raises(ValueError):
        dr._check_wiring(dr.TABLE)


# ---------------------------------------------------------------- must-nevers
def test_never_presents_a_benchmark_as_the_clients_own_data():
    got = line(req())
    kinds = {x["name"]: x["source_kind"] for x in got["factors"]}
    assert kinds == {"missed_after_hours_calls_per_month": "client", "missed_call_lost_share": "benchmark",
                     "call_booking_rate": "benchmark", "average_job_value_usd": "client"}
    assert got["method"] == "benchmark"
    lost = next(x for x in got["factors"] if x["name"] == "missed_call_lost_share")
    assert (lost["low"], lost["high"]) == ("0.21", "0.21")                    # a documented floor at both ends
    assert "floor" in dr.ASSUMPTIONS["benchmark:callrail_missed_call_outcomes"]
    for x in got["factors"]:
        assert x["source_id"].startswith("benchmark:" if x["source_kind"] == "benchmark" else "client:")
    # the client's own booking rate replaces the benchmark and is labelled the client's
    got = line(req(cnums={"average_job_value_usd": num("350"), "call_booking_rate": num("0.3"),
                          "missed_call_lost_share": num("0.25", "0.4")}))
    assert got["method"] == "client-data"
    assert all(x["source_kind"] == "client" for x in got["factors"])
    assert "benchmark:servicetitan_call_booking_rate" not in got["sources"]
    assert not any(a["id"].startswith("benchmark:") for a in got["assumptions"])


def test_method_is_client_data_only_when_every_factor_is_the_clients(monkeypatch):
    for s in _pool().generate("dev-b")[0]:
        for got in dr.price(s["request"])["lines"]:
            if got["status"] == "priced":
                client_only = all(x["source_kind"] == "client" for x in got["factors"])
                assert (got["method"] == "client-data") == client_only


def test_every_number_cites_its_source_on_the_pool():
    subjects, _key = _pool().generate("dev-c")
    for s in subjects:
        report = dr.price(s["request"])
        for got, f in zip(report["lines"], s["request"]["findings"]):
            assert got["sources"] == sorted({x["source_id"] for x in got["factors"]})
            for x in got["factors"]:
                assert _resolves(s["request"], f, x), (s["pricing_id"], x)
            for a in got["assumptions"]:
                assert re.search(r"[0-9]", a["text"]) is None      # no number hides in a sentence
                assert dr.ASSUMPTIONS[a["id"]] == a["text"]


def test_no_assumption_sentence_holds_a_number():
    for text in dr.ASSUMPTIONS.values():
        assert re.search(r"[0-9]", text) is None


def test_a_factor_without_a_source_is_never_priced():
    # other_service: CallRail applies, ServiceTitan does not, and no client booking rate is given
    got = line(req(vertical="other_service"))
    assert (got["status"], got["reason"], got["missing_factors"]) == \
        ("person_prices", "factor_without_source", ["call_booking_rate"])
    assert got["low_usd"] is got["high_usd"] is got["method"] is None and got["factors"] == []
    got = line(req(fnums={}, cnums={}))
    assert got["missing_factors"] == ["missed_after_hours_calls_per_month", "average_job_value_usd"]
    got = line(req("form_dead_endpoint", fnums={"lost_form_leads_per_month": num("10")}))
    assert got["missing_factors"] == ["lead_close_rate"]
    # a cart benchmark does not apply outside e-commerce
    got = line(req("abandoned_cart_coverage", fnums={"unrecovered_abandoned_carts_per_month": num("50")}, cnums={}))
    assert got["missing_factors"] == ["recovery_revenue_per_abandoned_cart_usd"]
    got = line(req("abandoned_cart_coverage", fnums={"unrecovered_abandoned_carts_per_month": num("50")}, cnums={},
                   vertical="ecommerce"))
    assert (got["status"], got["low_usd"], got["high_usd"]) == ("priced", "338.50", "685.00")


def test_other_service_uses_the_lost_share_benchmark_with_the_clients_booking_rate():
    got = line(req(vertical="other_service", cnums={"average_job_value_usd": num("350"),
                                                    "call_booking_rate": num("0.3")}))
    assert got["status"] == "priced" and got["method"] == "benchmark"
    assert got["sources"] == ["benchmark:callrail_missed_call_outcomes", "client:business:average_job_value_usd",
                              "client:business:call_booking_rate",
                              "client:finding:fnd-a:missed_after_hours_calls_per_month"]


@pytest.mark.parametrize("cls", sorted(c for c in dr.DETECTOR_OF if c not in dr.MODELS))
def test_a_class_with_no_loss_model_goes_to_a_person(cls):
    got = line(req(cls, fnums={}))
    assert (got["status"], got["reason"]) == ("person_prices", "no_loss_model")
    assert got["low_usd"] is None and got["factors"] == [] and got["sources"] == []
    assert [a["id"] for a in got["assumptions"]] == ["person:no_loss_model"]


@pytest.mark.parametrize("lo,hi,wide", [
    ("100", "1000", False),      # exactly ten times: not wider than 10x
    ("100", "1000.01", True),    # one cent more: flagged
    ("0", "0.01", True),         # a zero low end under a positive high end
    ("0", "0", False),           # nothing either way
    ("0.01", "0.1", False),
    ("0.01", "0.11", True),
])
def test_wide_range_line(lo, hi, wide):
    got = line(req("contract_pricing_term_drift", fnums={"minimum_shortfall_usd_per_month": num(lo, hi)}, cnums={},
                   vertical="ecommerce"))
    assert (got["low_usd"], got["high_usd"]) == (f"{Fraction(lo):.2f}", f"{Fraction(hi):.2f}")
    assert got["wide_range"] is wide
    assert ("range:wide" in [a["id"] for a in got["assumptions"]]) is wide


def test_the_wide_flag_is_set_on_every_pool_line_wider_than_ten_times():
    for seed in DEV:
        for s in _pool().generate(seed)[0]:
            for got in dr.price(s["request"])["lines"]:
                if got["status"] == "priced":
                    lo, hi = Fraction(got["low_usd"]), Fraction(got["high_usd"])
                    assert got["wide_range"] is ((lo == 0 and hi > 0) or (lo > 0 and hi > 10 * lo))


def test_the_wide_flag_is_judged_on_the_rounded_cents():
    """1-10 renewals x 0.67 x 0.5: exactly 0.335 to 3.35, a ratio of exactly 10. Shown, the low end rounds down to
    0.33 and the high end stays 3.35, which is wider than 10x: flagged."""
    got = line(req("renewal_never_triggered", fnums={"missed_renewals_per_month": num("1", "10"),
                                                     "plan_price_usd": num("0.67")},
                   cnums={"renewal_charge_success_share": num("0.5")}, vertical="ecommerce"))
    assert (got["low_usd"], got["high_usd"], got["wide_range"]) == ("0.33", "3.35", True)
    # 0.005 rounds down to 0.00 and 0.05 stays 0.05: a zero low end, flagged
    got = line(req("renewal_never_triggered", fnums={"missed_renewals_per_month": num("1"),
                                                     "plan_price_usd": num("0.01", "0.1")},
                   cnums={"renewal_charge_success_share": num("0.5")}, vertical="ecommerce"))
    assert (got["low_usd"], got["high_usd"], got["wide_range"]) == ("0.00", "0.05", True)


# ---------------------------------------------------------------- consent and rule order
def test_unconsented_numbers_are_never_used_and_no_benchmark_stands_in():
    got = line(req(consented=False))
    assert (got["status"], got["reason"]) == ("person_prices", "client_numbers_not_consented")
    assert got["factors"] == [] and got["low_usd"] is None
    # one business number without consent blocks every modelled finding, even one that does not use it
    extra = {"finding_id": "fnd-b", "detector_id": "abandoned-cart-coverage-v1",
             "leak_class": "abandoned_cart_coverage", "numbers": {}}
    r = req(fnums={}, cnums={"lead_close_rate": num("0.2")}, consented=False, extra=[extra])
    assert [x["reason"] for x in dr.price(r)["lines"]] == ["client_numbers_not_consented"] * 2


def test_no_numbers_without_consent_is_judged_on_the_factors():
    got = line(req("abandoned_cart_coverage", fnums={}, cnums={}, vertical="ecommerce", consented=False))
    assert (got["reason"], got["missing_factors"]) == ("factor_without_source",
                                                      ["unrecovered_abandoned_carts_per_month"])


def test_rule_order_no_model_before_consent_before_factors():
    assert line(req("review_burst", fnums={}, consented=False))["reason"] == "no_loss_model"
    assert line(req(vertical="other_service", consented=False))["reason"] == "client_numbers_not_consented"


# ---------------------------------------------------------------- arithmetic
def test_the_range_is_the_exact_product_rounded_outward():
    got = line(req(fnums={"missed_after_hours_calls_per_month": num("7")}, cnums={"average_job_value_usd":
                                                                                   num("333.33")}))
    lo = Fraction(7) * Fraction("0.21") * Fraction("0.28") * Fraction("333.33")
    hi = Fraction(7) * Fraction("0.21") * Fraction("0.38") * Fraction("333.33")
    assert Fraction(got["low_usd"]) <= lo < Fraction(got["low_usd"]) + Fraction(1, 100)
    assert Fraction(got["high_usd"]) - Fraction(1, 100) < hi <= Fraction(got["high_usd"])
    assert (got["low_usd"], got["high_usd"]) == ("137.19", "186.20")


def test_a_point_everywhere_gives_low_equal_high():
    got = line(req("discount_misuse", fnums={"stacked_orders_per_month": num("12"),
                                             "average_stack_excess_usd": num("4.5")}, cnums={}, vertical="ecommerce"))
    assert (got["low_usd"], got["high_usd"], got["method"], got["wide_range"]) == ("54.00", "54.00", "client-data",
                                                                                  False)


def test_large_inputs_stay_exact():
    got = line(req(fnums={"missed_after_hours_calls_per_month": num("1000000")},
                   cnums={"average_job_value_usd": num("10000000"), "missed_call_lost_share": num("1"),
                          "call_booking_rate": num("1")}))
    assert got["low_usd"] == got["high_usd"] == "10000000000000.00"


# ---------------------------------------------------------------- report shape, determinism, no mutation
def test_report_shape_order_and_no_external_calls():
    extra = [{"finding_id": f"fnd-{i}", "detector_id": "RR-S5", "leak_class": "review_burst", "numbers": {}}
             for i in range(3)]
    report = dr.price(req(extra=extra))
    assert set(report) == {"agent", "agent_id", "business_id", "vertical", "benchmark_table_sha256",
                           "external_calls", "lines"}
    assert report["external_calls"] == 0 and report["agent"] == "RR-P3"
    assert [x["finding_id"] for x in report["lines"]] == ["fnd-a", "fnd-0", "fnd-1", "fnd-2"]
    assert set(report["lines"][0]) == {"finding_id", "detector_id", "leak_class", "status", "reason",
                                       "missing_factors", "method", "low_usd", "high_usd", "unit", "factors",
                                       "sources", "assumptions", "wide_range"}
    assert report["lines"][0]["unit"] == "USD per month"


def test_input_is_never_changed_and_dict_order_does_not_matter():
    for s in _pool().generate("dev-a")[0][:60]:
        before = copy.deepcopy(s["request"])
        a = dr.price(s["request"])
        assert s["request"] == before
        flipped = copy.deepcopy(before)
        flipped["client"]["numbers"] = dict(reversed(list(flipped["client"]["numbers"].items())))
        for f in flipped["findings"]:
            f["numbers"] = dict(reversed(list(f["numbers"].items())))
        assert dr.price(flipped) == a


# ---------------------------------------------------------------- hostile input
class Str(str):
    pass


BAD_NUMBERS = ["３０", "30 ", " 30", "+30", "-1", "1e3", "30.0", "0x1e", "", "٣٠", "3​0", "1000001"]


@pytest.mark.parametrize("bad", BAD_NUMBERS + [30, True, None, Str("30"), ["30"]])
def test_a_bad_count_is_refused(bad):
    with pytest.raises(ValueError):
        dr.price(req(fnums={"missed_after_hours_calls_per_month": {"low": bad, "high": "30"}}))


@pytest.mark.parametrize("bad", ["1.0001", "0.12345", "2", ".5", "0.", "-0.1", "0,5", "1.5"])
def test_a_bad_share_is_refused(bad):
    with pytest.raises(ValueError):
        dr.price(req(cnums={"average_job_value_usd": num("350"), "call_booking_rate": num(bad)}))


@pytest.mark.parametrize("bad", ["1.234", "10000000.01", "$350", "350.5.0", "1,000", "350.00 ", "00.5", "012"])
def test_a_bad_usd_amount_is_refused(bad):
    with pytest.raises(ValueError):
        dr.price(req(cnums={"average_job_value_usd": num(bad)}))


@pytest.mark.parametrize("mutate", [
    lambda r: r.pop("client"),
    lambda r: r.update(extra=1),
    lambda r: r["client"].pop("numbers"),
    lambda r: r["client"].update(vertical="plumbing"),
    lambda r: r["client"].update(vertical=Str("home_services")),
    lambda r: r["client"].update(numbers_consented=1),
    lambda r: r["client"].update(numbers_consented="true"),
    lambda r: r["client"].update(business_id="svc-а"),          # Cyrillic a
    lambda r: r["client"].update(business_id="svc-a​"),    # zero-width space
    lambda r: r["client"].update(business_id="svc-a\n"),
    lambda r: r["client"].update(business_id=""),
    lambda r: r["client"].update(business_id="x" * 129),
    lambda r: r["client"].update(numbers=[]),
    lambda r: r["client"]["numbers"].update(missed_after_hours_calls_per_month=num("3")),   # finding-level factor
    lambda r: r["client"]["numbers"].update(no_such_factor=num("3")),
    lambda r: r["client"]["numbers"].update(average_job_value_usd={"low": "1", "high": "2", "mid": "1.5"}),
    lambda r: r["client"]["numbers"].update(average_job_value_usd=num("400", "300")),       # low above high
    lambda r: r["client"].update(numbers={f"f{i}": num("1") for i in range(33)}),
    lambda r: r["findings"][0]["numbers"].update(average_job_value_usd=num("3")),           # business-level factor
    lambda r: r["findings"][0]["numbers"].update(lost_form_leads_per_month=num("3")),       # not this model's
    lambda r: r["findings"][0].update(leak_class="ah_no_answr"),
    lambda r: r["findings"][0].update(leak_class="abandoned_cart"),
    lambda r: r["findings"][0].update(detector_id="RR-S3"),
    lambda r: r["findings"][0].update(finding_id="fnd a"),
    lambda r: r["findings"][0].pop("numbers"),
    lambda r: r["findings"].append(copy.deepcopy(r["findings"][0])),                       # duplicate id
    lambda r: r.update(findings=[]),
    lambda r: r.update(findings=r["findings"] * 65),
    lambda r: r.update(findings=tuple(r["findings"])),
    lambda r: r["findings"].__setitem__(0, "fnd-a"),
])
def test_malformed_requests_are_refused(mutate):
    r = req()
    mutate(r)
    with pytest.raises(ValueError):
        dr.price(r)


class Boom(str):
    __hash__ = str.__hash__

    def __eq__(self, other):
        raise RuntimeError("boom")


@pytest.mark.parametrize("keytype", [Str, Boom])
@pytest.mark.parametrize("level", ["request", "client", "finding", "finding_numbers", "number"])
def test_a_key_that_is_not_an_exact_str_is_refused(keytype, level):
    r = req()
    def rekey(d):
        return {keytype(k): v for k, v in d.items()}
    if level == "request":
        r = rekey(r)
    elif level == "client":
        r["client"] = rekey(r["client"])
    elif level == "finding":
        r["findings"][0] = rekey(r["findings"][0])
    elif level == "finding_numbers":
        r["findings"][0]["numbers"] = rekey(r["findings"][0]["numbers"])
    else:
        n = r["findings"][0]["numbers"]
        n["missed_after_hours_calls_per_month"] = rekey(n["missed_after_hours_calls_per_month"])
    with pytest.raises(ValueError):
        dr.price(r)


def test_numbers_on_a_class_with_no_model_are_refused():
    with pytest.raises(ValueError):
        dr.price(req("review_burst", fnums={"lost_form_leads_per_month": num("3")}))


def test_non_dict_and_cyclic_requests_raise_value_error_only():
    for bad in (None, [], "x", 1, True, Str("x")):
        with pytest.raises(ValueError):
            dr.price(bad)
    r = req()
    r["client"]["numbers"]["average_job_value_usd"]["low"] = r
    with pytest.raises(ValueError):
        dr.price(r)
    r = req()
    r["findings"][0]["numbers"] = r
    with pytest.raises(ValueError):
        dr.price(r)


def test_random_corruption_of_pool_requests_raises_only_value_error():
    """Each pool request, with one value somewhere replaced by a hostile one: a report or ValueError, nothing else."""
    hostile = [None, True, 0, -1, 1.5, "", "x", "３", [], {}, Str("30"), "​", 10 ** 30, {"low": "1"}]
    subjects = _pool().generate("dev-a")[0]
    n = 0

    def paths(obj, here=()):
        yield here
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield from paths(v, here + (k,))
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                yield from paths(v, here + (i,))
    for idx, s in enumerate(subjects[:40]):
        all_paths = [p for p in paths(s["request"]) if p]
        for j, p in enumerate(all_paths):
            r = copy.deepcopy(s["request"])
            target = r
            for step in p[:-1]:
                target = target[step]
            target[p[-1]] = hostile[(idx + j) % len(hostile)]
            try:
                dr.price(r)
            except ValueError:
                pass
            n += 1
    assert n > 500
