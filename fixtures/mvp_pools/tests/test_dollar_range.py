"""RR-P3 dollar-range requests: determinism, sizes, every class, status and reason planted, the benchmark copy equal to
the committed table, the key proven by the independent oracle (DEV seeds and a fresh seed), every key field and the
subject tamper-checked, oracle mutants caught, and no answer in visible fields."""

from __future__ import annotations

import copy
import json
import re
import secrets
import sys
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import common, dollar_range, dollar_range_oracle

DEV = ("dev-a", "dev-b", "dev-c")
FRESH = secrets.token_hex(16)
POOLS = {seed: dollar_range.generate(seed) for seed in DEV}
S, K = POOLS["dev-a"]
TABLE = Path(__file__).resolve().parents[3] / "services" / "detection-py" / "src" / "agents" / "rr_p3_benchmarks.json"
MONEY = re.compile(r"(0|[1-9][0-9]{0,3})\.[0-9]{2}")


def _lines(key):
    return [line for k in key for line in k["lines"]]


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_seed_changes_everything(self):
        self.assertEqual(common.canonical_json(dollar_range.generate("dev-a")), common.canonical_json((S, K)))
        self.assertNotEqual(common.canonical_json(dollar_range.generate(FRESH)[1]), common.canonical_json(K))

    def test_at_least_150_cases_service_and_ecommerce(self):
        for seed, (subjects, key) in POOLS.items():
            self.assertEqual(len(subjects), dollar_range.CASES)
            lines = _lines(key)
            priced = [x for x in lines if x["status"] == "priced"]
            self.assertGreaterEqual(len(priced), 150, seed)
            verticals = {s["request"]["client"]["vertical"] for s in subjects}
            self.assertEqual(verticals, {"home_services", "other_service", "ecommerce"})
            by_case = {k["pricing_id"]: k for k in key}
            ecom = sum(x["status"] == "priced" for s in subjects for x in by_case[s["pricing_id"]]["lines"]
                       if s["request"]["client"]["vertical"] == "ecommerce")
            self.assertGreaterEqual(ecom, 50, seed)
            self.assertGreaterEqual(len(priced) - ecom, 100, seed)

    def test_every_class_status_reason_and_method_is_planted(self):
        for seed, (_subjects, key) in POOLS.items():
            lines = _lines(key)
            self.assertEqual(Counter(k["lines"][0]["class"] for k in key), dict(dollar_range.CLASSES), seed)
            seen = Counter((x["status"], x["reason"], x["method"], x["wide_range"]) for x in lines)
            for want in (("priced", None, "benchmark", False), ("priced", None, "client-data", False),
                         ("priced", None, "benchmark", True), ("priced", None, "client-data", True),
                         ("person_prices", "no_loss_model", None, False),
                         ("person_prices", "client_numbers_not_consented", None, False),
                         ("person_prices", "factor_without_source", None, False)):
                self.assertGreater(seen[want], 0, (seed, want))
            planted = Counter(x["planted"] for x in lines if x["status"] == "priced")
            self.assertGreaterEqual(planted["bench_outlier"], 10, seed)
            self.assertGreaterEqual(planted["client_misestimate"], 5, seed)
            self.assertTrue(any(x["low_usd"] == "0.00" and x["wide_range"] for x in lines), seed)
            for rid in dollar_range.BENCH:
                self.assertTrue(any("benchmark:" + rid in x["sources"] for x in lines), (seed, rid))

    def test_every_record_is_fixture_data_and_carries_no_answer(self):
        answer_words = {"status", "reason", "planted", "true_loss_usd", "true_factors", "method", "low_usd",
                        "high_usd", "class", "sources", "wide_range"}

        def keys(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield k
                    yield from keys(v)
            elif isinstance(obj, list):
                for v in obj:
                    yield from keys(v)
        for s in S:
            self.assertEqual(s["fixture"], common.FIXTURE_LABEL)
            self.assertEqual(set(s), {"fixture", "pool", "pricing_id", "request"})
            self.assertFalse(answer_words & set(keys(s["request"])), s["pricing_id"])
            self.assertIsNone(re.search(r"[0-9]", s["pricing_id"]))

    def test_money_strings_stay_short(self):
        """Every dollar string in the key has at most four digits before the point (under 10,000 USD a month)."""
        for _subjects, key in POOLS.values():
            for x in _lines(key):
                for v in (x["low_usd"], x["high_usd"], x["true_loss_usd"]):
                    if v is not None:
                        self.assertIsNotNone(MONEY.fullmatch(v), v)

    def test_benchmark_copy_equals_the_committed_table(self):
        doc = json.loads(TABLE.read_text(encoding="utf-8"))
        rows = {r["id"]: (r["low"], r["high"], r["kind"], tuple(r["verticals"])) for r in doc["rows"]}
        self.assertEqual(rows, dollar_range.BENCH)
        oracle_rows = {rid: (str(lo), str(hi), set(v)) for rid, (lo, hi, v) in dollar_range_oracle.ROWS.items()}
        self.assertEqual(oracle_rows, {rid: (lo, hi, set(v)) for rid, (lo, hi, _k, v) in rows.items()})


class KeyProven(unittest.TestCase):
    def test_dev_and_fresh_seeds_are_proven(self):
        for seed in (*DEV, FRESH, "rr-p3-extra"):
            subjects, key = POOLS.get(seed) or dollar_range.generate(seed)
            self.assertEqual(dollar_range_oracle.check(subjects, key), [], seed)

    def test_every_line_field_is_tamper_checked(self):
        swaps = {"status": "priced", "reason": "no_loss_model", "method": "client-data", "unit": "USD per year",
                 "wide_range": None, "planted": "inside"}
        lines = [(i, j) for i, k in enumerate(K) for j in range(len(k["lines"]))]
        for i, j in lines[::5]:
            line = K[i]["lines"][j]
            for field in ("status", "reason", "missing_factors", "method", "low_usd", "high_usd", "unit", "sources",
                          "wide_range", "assumption_ids", "true_loss_usd", "true_factors", "planted", "finding_id"):
                bad = copy.deepcopy(K[i])
                v = line[field]
                if field in swaps and v != swaps[field]:
                    new = swaps[field]
                elif isinstance(v, bool):
                    new = not v
                elif isinstance(v, list):
                    new = v[:-1] if v else ["tampered"]
                elif isinstance(v, dict):
                    new = {n: "0.0001" for n in v} if v else {"tampered": "1"}
                elif isinstance(v, str):
                    new = v + "1" if field != "planted" else "bench_outlier"
                else:
                    new = "0.01"
                bad["lines"][j][field] = new
                with self.subTest(case=i, line=j, field=field):
                    self.assertTrue(dollar_range_oracle.check([S[i]], [bad]))

    def test_a_dropped_or_extra_line_or_key_field_is_caught(self):
        bad = copy.deepcopy(K[0])
        bad["lines"].append(copy.deepcopy(bad["lines"][0]))
        self.assertTrue(dollar_range_oracle.check([S[0]], [bad]))
        bad = copy.deepcopy(K[0])
        bad["lines"][0]["leak"] = "x"
        self.assertTrue(dollar_range_oracle.check([S[0]], [bad]))
        self.assertTrue(dollar_range_oracle.check(S[:2], K[1::-1]))

    def test_subject_tampering_is_caught(self):
        priced = [i for i, k in enumerate(K) if any(x["status"] == "priced" for x in k["lines"])]
        caught = Counter()
        for i in priced[:40]:
            s = S[i]
            mutants = {}
            m = copy.deepcopy(s)
            m["request"]["client"]["numbers_consented"] = False
            if m["request"]["client"]["numbers"] or any(f["numbers"] for f in m["request"]["findings"]):
                mutants["consent"] = m
            if any(src.startswith("benchmark:") for x in K[i]["lines"] for src in x["sources"]):
                m = copy.deepcopy(s)     # a benchmark-priced line: the vertical decides whether the row applies
                m["request"]["client"]["vertical"] = "other_service" if m["request"]["client"]["vertical"] != \
                    "other_service" else "ecommerce"
                mutants["vertical"] = m
            m = copy.deepcopy(s)
            nums = m["request"]["findings"][0]["numbers"]
            if nums:
                name = sorted(nums)[0]
                nums[name]["high"] = str(Decimal(nums[name]["high"]) + 1)
                mutants["number"] = m
            for what, mut in mutants.items():
                if dollar_range_oracle.check([mut], [K[i]]):
                    caught[what] += 1
                else:
                    caught[what, "missed"] += 1
        self.assertEqual(sum(v for k, v in caught.items() if isinstance(k, tuple)), 0, caught)
        self.assertGreater(caught["consent"], 20)
        self.assertGreater(caught["number"], 20)
        self.assertGreater(caught["vertical"], 0)

    def test_oracle_mutants_are_caught(self):
        """Each mutant of the oracle's own rules must make it report mismatches against the planted key on dev-a."""
        rows = dict(dollar_range_oracle.ROWS)
        rows["servicetitan_call_booking_rate"] = (Decimal("0.28"), Decimal("0.38"),
                                                  {"home_services", "other_service"})
        with mock.patch.object(dollar_range_oracle, "ROWS", rows):
            self.assertTrue(dollar_range_oracle.check(S, K))
        with mock.patch.object(dollar_range_oracle, "_round_up", dollar_range_oracle._round_down):
            self.assertTrue(dollar_range_oracle.check(S, K))
        real = dollar_range_oracle._model
        with mock.patch.object(dollar_range_oracle, "_model",
                               lambda c: None if c == "ah_voicemail_full" else real(c)):
            self.assertTrue(dollar_range_oracle.check(S, K))


if __name__ == "__main__":
    unittest.main()
