"""SEO-X2 rank-tracker pool: deterministic, every class planted, and the planted key proven by the independent oracle."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import build, rank_serps, rank_serps_oracle

SEED = "dev-a"
TASKS, KEY, CLASSES = rank_serps.generate_with_classes(SEED)
FRESH = secrets.token_hex(16)


def _tampered(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 1
    if isinstance(value, str):
        return value + "-tampered"
    if isinstance(value, list):
        return value[:-1] if value else ["tampered"]
    if isinstance(value, dict):
        return {**value, "tampered": True}
    return "tampered"


class Determinism(unittest.TestCase):
    def test_same_seed_same_pool(self):
        self.assertEqual(rank_serps.generate(SEED), (TASKS, KEY))

    def test_other_seed_other_pool(self):
        self.assertNotEqual(rank_serps.generate("dev-b")[0], TASKS)

    def test_registered_in_build(self):
        names = {s for s, _k, _g in build.SETS} | {k for _s, k, _g in build.SETS}
        self.assertIn("seo_x2_rank_tasks.jsonl", names)
        self.assertIn("seo_x2_answers.jsonl", names)


class Counts(unittest.TestCase):
    def test_class_counts(self):
        self.assertEqual(Counter(CLASSES.values()), Counter(rank_serps.CLASSES))
        self.assertEqual(len(TASKS), sum(rank_serps.CLASSES.values()))

    def test_at_least_1000_keyword_location_pairs(self):
        pairs = {(t["request"]["keyword"], t["request"]["location_code"]) for t in TASKS}
        self.assertGreaterEqual(len(pairs), 1000)

    def test_every_status_and_reason_is_present(self):
        self.assertEqual({k["status"] for k in KEY},
                         {"measured", "not_ranked", "volatile", "unconfirmed", "unmeasured"})
        reasons = {r for k in KEY for r in k["reasons"]}
        self.assertEqual(reasons, set(rank_serps.CLASS_FAULT.values()) | {"no_match_rule", "match_rule_ambiguous"})

    def test_traps_land_where_planted(self):
        kb = {k["task_id"]: k for k in KEY}
        by = {}
        for tid, cls in CLASSES.items():
            by.setdefault(cls, []).append(kb[tid])
        self.assertTrue(all(k["lookalike_hosts"] for k in by["trap_lookalike_above"] + by["trap_lookalike_only"]))
        self.assertTrue(all(k["status"] == "not_ranked" for k in by["trap_lookalike_only"]))
        self.assertTrue(all(k["features"]["paid"]["client"] for k in by["trap_ads_and_organic"]))
        self.assertTrue(all(k["features"]["local_pack"]["client"] for k in by["trap_map_pack"]))
        # the client in the ads or the map pack, and not in organic: never given a position
        self.assertTrue(any(k["status"] == "not_ranked" for k in by["trap_ads_and_organic"]))
        self.assertTrue(any(k["status"] == "not_ranked" for k in by["trap_map_pack"]))
        self.assertTrue(any(len(k["all_positions"]) == 2 for k in by["trap_duplicate_query"]))
        self.assertTrue(all(k["status"] == "measured" for k in by["trap_idn"] + by["trap_www_case_dot"]
                            + by["trap_did_you_mean"] + by["trap_subdomain_domain_scope"]))
        self.assertTrue(all(k["status"] == "unmeasured" for k in by["target_no_rule"] + by["target_ambiguous"]))
        self.assertTrue(all(k["status"] == "unconfirmed" for k in by["fail_one_pull"]))
        self.assertTrue(all(k["status"] == "volatile" for k in by["volatile_far"] + by["volatile_ranked_vs_not"]))

    def test_every_lookalike_kind_and_feature_is_generated(self):
        hosts = [h for k in KEY for h in k["lookalike_hosts"]]
        self.assertTrue(any(h.startswith("xn--") for h in hosts))
        self.assertTrue(any("0" in h or "1" in h for h in hosts))
        feats = Counter(f for k in KEY if k["features"] for f, v in k["features"].items() if v["client"])
        self.assertEqual(set(feats), set(rank_serps.FEATURES))

    def test_both_devices_languages_and_location_tiers(self):
        self.assertEqual({t["request"]["device"] for t in TASKS}, {"desktop", "mobile"})
        self.assertEqual({t["request"]["language_code"] for t in TASKS}, {"en", "es"})
        self.assertEqual({t["request"]["location_code"] for t in TASKS}, {c for c, _ in rank_serps.LOCATIONS})


class KeyIsProven(unittest.TestCase):
    def test_oracle_agrees_on_every_dev_seed_and_a_fresh_one(self):
        for seed in ("dev-a", "dev-b", "dev-c", FRESH):
            with self.subTest(seed=seed):
                self.assertEqual(rank_serps_oracle.check(*rank_serps.generate(seed)), [])

    def test_every_field_change_is_caught(self):
        seen = set()
        for i, row in enumerate(KEY):
            for field in row:
                sig = (field, repr(type(row[field])), CLASSES[row["task_id"]])
                if sig in seen:
                    continue
                seen.add(sig)
                bad = copy.deepcopy(row)
                bad[field] = _tampered(row[field])
                with self.subTest(row=i, field=field):
                    # one task and its tampered row: the oracle re-derives every field of every row the same way
                    self.assertEqual(rank_serps_oracle.check([TASKS[i]], [row]), [])
                    self.assertTrue(rank_serps_oracle.check([TASKS[i]], [bad]), f"changing {field} went unnoticed")

    def test_a_yes_no_answer_stored_as_a_number_is_caught(self):
        i = next(n for n, k in enumerate(KEY) if k["features"] and k["features"]["paid"]["client"] is True)
        bad = copy.deepcopy(KEY[i])
        bad["features"]["paid"]["client"] = 1
        self.assertTrue(rank_serps_oracle.check([TASKS[i]], [bad]))

    def test_extra_and_missing_rows_are_caught(self):
        self.assertTrue(rank_serps_oracle.check(TASKS, KEY + [copy.deepcopy(KEY[0])]))
        self.assertTrue(rank_serps_oracle.check(TASKS, KEY[1:]))

    def test_negative_controls_corrupting_the_subject_are_caught(self):
        kb = {k["task_id"]: k for k in KEY}
        measured = [t for t in TASKS if kb[t["task_id"]]["status"] == "measured"][:30]

        def corrupt(fn):
            bad = copy.deepcopy(TASKS)
            ids = {t["task_id"] for t in measured}
            for t in bad:
                if t["task_id"] in ids:
                    fn(t)
            return len(rank_serps_oracle.check(bad, KEY))

        def wrong_device(t):
            t["pulls"][1]["tasks"][0]["data"]["device"] = "tablet"

        def lose_a_result(t):
            r = t["pulls"][0]["tasks"][0]["result"][0]
            r["items_count"] += 1

        def drop_rule(t):
            t["target"] = None

        def client_becomes_ad(t):
            for it in t["pulls"][0]["tasks"][0]["result"][0]["items"]:
                if it["type"] == "organic" and it["rank_group"] == kb[t["task_id"]]["position"]:
                    it["type"] = "paid"

        for fn in (wrong_device, lose_a_result, drop_rule, client_becomes_ad):
            with self.subTest(corruption=fn.__name__):
                self.assertEqual(corrupt(fn), len(measured))


class HeldOutSecrecy(unittest.TestCase):
    def test_fresh_ids_share_nothing_with_dev(self):
        fresh_tasks, fresh_key = rank_serps.generate(FRESH)
        self.assertFalse({k["task_id"] for k in KEY} & {k["task_id"] for k in fresh_key})
        pulls = {p["tasks"][0]["id"] for t in fresh_tasks for p in t["pulls"]
                 if isinstance(p, dict) and isinstance(p.get("tasks"), list) and p["tasks"]}
        self.assertTrue(pulls)
        text = build.render(FRESH)["seo_x2_rank_tasks.jsonl"]
        self.assertNotIn(FRESH, text)
        self.assertNotIn(FRESH[:8], text)

    def test_position_in_the_file_does_not_give_the_status(self):
        b = rank_serps.generate(FRESH)[1]
        agree = sum(x["status"] == y["status"] for x, y in zip(KEY, b)) / len(KEY)
        self.assertLess(agree, 0.6)

    def test_visible_fields_carry_no_class(self):
        for t in TASKS[:200]:
            self.assertEqual(set(t), {"fixture", "pool", "task_id", "request", "target", "pulls"})
            self.assertTrue(t["task_id"].startswith("rank-") and t["task_id"][5:].isalpha())


if __name__ == "__main__":
    unittest.main()
