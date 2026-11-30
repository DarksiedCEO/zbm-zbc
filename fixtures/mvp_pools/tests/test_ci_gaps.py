"""CI-2 gap corpus: determinism, every class planted on every seed, the key proven by the independent oracle (DEV
seeds and a fresh seed), tampering caught, and an oracle with one rule removed disagreeing with the key."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import ci_gaps, ci_gaps_oracle, common

SUBJECTS, KEY = ci_gaps.generate("dev-a")
FRESH = secrets.token_hex(16)


def _rows(key):
    return [r for k in key for r in k["rows"]]


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_seed_changes_everything(self):
        self.assertEqual(common.canonical_json(ci_gaps.generate("dev-a")), common.canonical_json((SUBJECTS, KEY)))
        self.assertNotEqual(common.canonical_json(ci_gaps.generate(FRESH)[0]), common.canonical_json(SUBJECTS))

    def test_sizes_and_class_counts(self):
        want = dict(ci_gaps.CLASSES)
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            subjects, key = ci_gaps.generate(seed)
            self.assertEqual(Counter(k["class"] for k in key), want, seed)
            self.assertGreaterEqual(len(_rows(key)), 50, seed)      # the spec's 50-case graded set

    def test_every_decision_and_every_change_type_is_graded(self):
        self.assertEqual({r["decision"] for r in _rows(KEY)}, {"propose", "no_gap", "andre_decides"})
        types = {c["type"] for s in SUBJECTS for c in s["report"]["changes"]}
        self.assertEqual(types, {"new_feature", "removed_feature", "price_change", "new_plan", "removed_plan",
                                 "terms_change", "changelog_rewritten"})

    def test_every_record_is_fixture_data_on_fictional_hosts(self):
        for s in SUBJECTS:
            self.assertEqual(s["fixture"], common.FIXTURE_LABEL)
            if s["page"]:
                host = s["page"]["url"].split("/")[2].split("@")[-1].split("?")[0].split("\\")[0].split(":")[0]
                self.assertTrue(common.is_fixture_domain(host), host)

    def test_every_bar_is_proposed_somewhere_across_the_dev_seeds(self):
        bars = {r["bar_id"] for seed in ("dev-a", "dev-b", "dev-c")
                for r in _rows(ci_gaps.generate(seed)[1]) if r["decision"] == "propose"}
        self.assertGreaterEqual(len(bars), 8)

    def test_only_changelog_ships_are_proposed_and_once_per_report(self):
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            subjects, key = ci_gaps.generate(seed)
            for s, k in zip(subjects, key):
                changes = s["report"]["changes"]
                seen = set()
                for r in k["rows"]:
                    if r["decision"] != "propose":
                        continue
                    c = changes[int(r["change_id"].rsplit("#", 1)[1])]
                    self.assertEqual((c["type"], "plan" in c), ("new_feature", False), k["class"])
                    self.assertNotIn(c["feature"], seen)
                    seen.add(c["feature"])
                    self.assertFalse(any(x["type"] == "removed_feature" and x["feature"] == c["feature"]
                                         for x in changes))

    def test_the_drafted_out_of_lane_list_never_yields_no_gap_for_a_new_feature(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            subjects, key = ci_gaps.generate(seed)
            for s, k in zip(subjects, key):
                for r in k["rows"]:
                    c = s["report"]["changes"][int(r["change_id"].rsplit("#", 1)[1])]
                    if c["type"] == "new_feature" and c["feature"] in ci_gaps.OUT_OF_LANE:
                        self.assertEqual(r["decision"], "andre_decides")

    def test_a_propose_row_always_carries_its_evidence(self):
        for r in _rows(KEY):
            if r["decision"] == "propose":
                self.assertTrue(r["evidence_url"] and r["change_id"] and r["agent"] and r["bar_id"])


class KeyProven(unittest.TestCase):
    def test_dev_seeds_and_a_fresh_seed_are_proven(self):
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            self.assertEqual(ci_gaps_oracle.check(*ci_gaps.generate(seed)), [], seed)

    def test_every_row_field_change_is_caught(self):
        for ki, k in enumerate(KEY):
            for ri, row in enumerate(k["rows"]):
                for field in row:
                    bad = copy.deepcopy(KEY)
                    v = bad[ki]["rows"][ri][field]
                    bad[ki]["rows"][ri][field] = "tampered" if v is None else None
                    self.assertTrue(ci_gaps_oracle.check(SUBJECTS, bad), (k["class"], field))

    def test_a_missing_extra_or_mislabelled_case_is_caught(self):
        self.assertTrue(ci_gaps_oracle.check(SUBJECTS, KEY[1:]))
        bad = copy.deepcopy(KEY)
        bad[0]["rows"].append(dict(bad[0]["rows"][0]) if bad[0]["rows"] else {"change_id": "x"})
        self.assertTrue(ci_gaps_oracle.check(SUBJECTS, bad))
        bad = copy.deepcopy(SUBJECTS)
        bad[0]["fixture"] = "real"
        self.assertTrue(ci_gaps_oracle.check(bad, KEY))

    def test_the_oracle_holds_the_same_lanes_as_the_generator(self):
        gen = {f: (b, a, frozenset(c)) for b, (a, c, fs) in ci_gaps.BARS.items() for f in fs}
        self.assertEqual(gen, ci_gaps_oracle._LANES)
        self.assertEqual(frozenset(ci_gaps.OUT_OF_LANE), ci_gaps_oracle._OTHER)


class NegativeControls(unittest.TestCase):
    """A corrupted case, or an oracle with one rule removed, must disagree with the planted key."""

    def _flip(self, cls, edit):
        i = next(i for i, k in enumerate(KEY) if k["class"] == cls)
        bad = copy.deepcopy(SUBJECTS)
        edit(bad[i])
        self.assertTrue(ci_gaps_oracle.check(bad, KEY), cls)

    def test_corrupted_cases_are_caught(self):
        self._flip("in_lane_changelog", lambda s: s["report"].update(status="needs_review", reasons=["r"]))
        self._flip("price_rise", lambda s: s["report"]["changes"][0].update(to=1))
        self._flip("out_of_lane", lambda s: s["page"].update(url="https://fixture@x.test/"))
        self._flip("unknown_competitor", lambda s: s["page"].update(competitor="Yext"))

    def test_an_oracle_that_ignores_ci1_review_disagrees(self):
        real = ci_gaps_oracle.call

        def loose(report, page, i, change):
            return real(dict(report, status="changed"), page, i, change)
        with mock.patch.object(ci_gaps_oracle, "call", loose):
            self.assertTrue(ci_gaps_oracle.check(SUBJECTS, KEY))

    def test_an_oracle_that_folds_the_case_of_a_feature_or_a_competitor_disagrees(self):
        folded = dict(ci_gaps_oracle._LANES)
        folded.update({f.lower(): v for f, v in ci_gaps_oracle._LANES.items()})
        folded.update({f.upper(): v for f, v in ci_gaps_oracle._LANES.items()})
        folded.update({f + " Pro": v for f, v in ci_gaps_oracle._LANES.items()})
        folded.update({"New " + f: v for f, v in ci_gaps_oracle._LANES.items()})
        with mock.patch.object(ci_gaps_oracle, "_LANES", folded):
            self.assertTrue(ci_gaps_oracle.check(SUBJECTS, KEY))
        known = ci_gaps_oracle._KNOWN | {c.lower() for c in ci_gaps_oracle._KNOWN} | \
            {c.upper() for c in ci_gaps_oracle._KNOWN}
        with mock.patch.object(ci_gaps_oracle, "_KNOWN", known):
            self.assertTrue(ci_gaps_oracle.check(SUBJECTS, KEY))

    def test_an_oracle_that_proposes_any_beat_ship_disagrees(self):
        real = ci_gaps_oracle.call

        def eager(report, page, i, change):        # drops the plan, move and repeat checks
            if change["type"] == "new_feature":
                change = {"type": "new_feature", "feature": change["feature"]}
                report = dict(report, changes=[change])
                i = 0
            out = real(report, page, i, change)
            return dict(out, change_id=f"{report['page_id']}/v{report['version']}#{i}")
        with mock.patch.object(ci_gaps_oracle, "call", eager):
            self.assertTrue(ci_gaps_oracle.check(SUBJECTS, KEY))

    def test_an_oracle_that_trusts_the_out_of_lane_draft_disagrees(self):
        real = ci_gaps_oracle.call

        def trusting(report, page, i, change):
            out = real(report, page, i, change)
            if change["type"] == "new_feature" and change["feature"] in ci_gaps_oracle._OTHER and \
                    out["evidence_url"] and out["competitor"] in ci_gaps_oracle._KNOWN:
                out = dict(out, decision="no_gap")
            return out
        with mock.patch.object(ci_gaps_oracle, "call", trusting):
            self.assertTrue(ci_gaps_oracle.check(SUBJECTS, KEY))

    def test_an_oracle_that_accepts_any_address_disagrees(self):
        with mock.patch.object(ci_gaps_oracle, "evidence", lambda u: u):
            self.assertTrue(ci_gaps_oracle.check(SUBJECTS, KEY))


if __name__ == "__main__":
    unittest.main()
