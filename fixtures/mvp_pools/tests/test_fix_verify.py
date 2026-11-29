"""RR-P1 fix-verifier pool: deterministic, the right classes and counts, and every answer proven by the oracle."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import common, fix_verify, fix_verify_oracle, pool_b

DEV = ("dev-a", "dev-b", "dev-c")
SUBJ, KEY = fix_verify.generate("dev-a")
FRESH = secrets.token_hex(16)


class Shape(unittest.TestCase):
    def test_deterministic(self):
        a, b = fix_verify.generate("dev-b"), fix_verify.generate("dev-b")
        self.assertEqual(common.canonical_json(a), common.canonical_json(b))
        self.assertNotEqual(common.canonical_json(a), common.canonical_json(fix_verify.generate("dev-c")))

    def test_at_least_200_pairs_and_class_counts(self):
        self.assertGreaterEqual(len(SUBJ), 200)
        kinds = Counter(k["kind"] for k in KEY)
        for kind, count, _r, _why in fix_verify.S3_KINDS:
            self.assertEqual(kinds[kind], count * 5, kind)
        per_cls = Counter((s["finding"]["leak_class"], k["result"]) for s, k in zip(SUBJ, KEY)
                          if k["kind"] != "class_not_of_detector")
        for cls in fix_verify.LEAK_CLASSES["RR-S3"]:
            self.assertGreaterEqual(per_cls[(cls, "VERIFIED")], 14, cls)
            self.assertGreaterEqual(per_cls[(cls, "FAILED")], 10, cls)
        contact = {s["finding"]["leak_class"] for s, k in zip(SUBJ, KEY) if k["kind"].startswith("consent_")}
        self.assertEqual(contact, {c for a in ("RR-S1", "RR-S2", "RR-S6") for c in fix_verify.LEAK_CLASSES[a]})
        self.assertEqual(set(kinds) - {k for k, *_ in fix_verify.S3_KINDS},
                         {k for k, _ in fix_verify.CONSENT_KINDS} | {"class_not_of_detector"})
        wrong = {s["finding"]["detector_id"] for s, k in zip(SUBJ, KEY) if k["kind"] == "class_not_of_detector"}
        self.assertEqual(wrong, set(fix_verify.LEAK_CLASSES))

    def test_class_lists_equal_pool_b(self):
        self.assertEqual({a: set(c) for a, c in fix_verify.LEAK_CLASSES.items()},
                         {a: set(c) for a, c in pool_b.LEAK_CLASSES.items()})
        self.assertEqual(fix_verify.CONTACT_TYPE, pool_b.CONTACT_AGENTS)
        self.assertEqual(fix_verify_oracle.CLASS_AGENT, pool_b.CLASS_TO_AGENT)

    def test_every_offset_is_used(self):
        self.assertEqual({s["recheck"]["offset_days"] for s in SUBJ}, {0, 7, 30})

    def test_world_carries_no_answer_words(self):
        text = common.canonical_json(SUBJ).lower()
        for word in ("verified", "inconclusive", "\"failed\"", "\"kind\"", "planted", "fixed_on_replay", "partial"):
            self.assertFalse(word in text, word)


class Proven(unittest.TestCase):
    def test_oracle_agrees_on_dev_and_fresh_seeds(self):
        for seed in DEV + (FRESH,):
            self.assertEqual(fix_verify_oracle.check(*fix_verify.generate(seed)), [], seed)

    def test_every_key_field_change_is_caught(self):
        for i, row in enumerate(KEY):
            for field in ("result", "reason", "recheck_id"):
                bad = copy.deepcopy(KEY)
                bad[i][field] = row[field] + "-tampered"
                self.assertTrue(fix_verify_oracle.check(SUBJ, bad), (i, field))
            bad = copy.deepcopy(KEY)
            bad[i]["kind"] = 1
            self.assertTrue(fix_verify_oracle.check(SUBJ, bad))

    def test_a_swapped_result_is_caught_row_by_row(self):
        for i, row in enumerate(KEY):
            for other in fix_verify_oracle_results():
                if other != row["result"]:
                    bad = copy.deepcopy(KEY)
                    bad[i]["result"] = other
                    self.assertTrue(fix_verify_oracle.check(SUBJ, bad), (i, other))

    def test_extra_and_missing_rows_are_caught(self):
        self.assertTrue(fix_verify_oracle.check(SUBJ, KEY + [copy.deepcopy(KEY[0])]))
        self.assertTrue(fix_verify_oracle.check(SUBJ, KEY[1:]))

    def test_corrupted_subjects_are_caught(self):
        """Negative controls: a fixed page that regains its fault, a version, a consent made valid."""
        hits = Counter()
        for i, (s, k) in enumerate(zip(SUBJ, KEY)):
            bad = copy.deepcopy(SUBJ)
            if k["kind"] == "fixed":
                vp = next(iter(bad[i]["recheck"]["renders"][0]))
                for r in bad[i]["recheck"]["renders"]:
                    r[vp] = dict(r[vp], tel_link="malformed", phone_display="text", call_button_px=10,
                                 popup_covers_call_button=True)
                hits["fixed"] += 1
            elif k["kind"] == "other_check_version":
                bad[i]["finding"]["detector_version"] = fix_verify.S3_VERSION
                hits["version"] += 1
            elif k["kind"] == "consent_expired_on_line":
                for c in bad[i]["consents"]:
                    c["expires_day"] += 1
                hits["line"] += 1
            else:
                continue
            self.assertTrue(fix_verify_oracle.check(bad, KEY), (i, k["kind"]))
        self.assertEqual(set(hits), {"fixed", "version", "line"})


class Traps(unittest.TestCase):
    def test_consent_expiry_is_generated_on_its_line(self):
        on_line = 0
        for s, k in zip(SUBJ, KEY):
            if k["kind"] == "consent_expired_on_line":
                day = s["recheck"]["fix_day"] + s["recheck"]["offset_days"]
                mine = [c for c in s["consents"] if c["type"] == fix_verify.CONTACT_TYPE[s["finding"]["detector_id"]]]
                self.assertEqual([c["expires_day"] for c in mine], [day])
                on_line += 1
        self.assertGreater(on_line, 0)

    def test_day_30_trap_was_valid_at_day_7(self):
        for s, k in zip(SUBJ, KEY):
            if k["kind"] == "consent_expired_by_day_30":
                c = next(c for c in s["consents"]
                         if c["type"] == fix_verify.CONTACT_TYPE[s["finding"]["detector_id"]])
                self.assertEqual(s["recheck"]["offset_days"], 30)
                self.assertGreater(c["expires_day"], s["recheck"]["fix_day"] + 7)

    def test_version_and_code_hash_traps_would_verify_without_the_identity_gate(self):
        """The trap is real: with the identity fields put right, the oracle says VERIFIED."""
        for s, k in zip(SUBJ, KEY):
            if k["kind"] in ("other_check_version", "other_code_hash"):
                fixed = copy.deepcopy(s)
                fixed["finding"]["detector_version"] = fix_verify.S3_VERSION
                fixed["finding"]["detector_code_sha256"] = None
                self.assertEqual(fix_verify_oracle.derive(fixed), ("VERIFIED", "fixed_on_replay"))

    def test_ids_from_the_public_key_predict_nothing(self):
        fresh = {k["recheck_id"] for k in fix_verify.generate(FRESH)[1]}
        self.assertFalse(fresh & {k["recheck_id"] for k in KEY})


def fix_verify_oracle_results():
    return ("VERIFIED", "FAILED", "INCONCLUSIVE")


if __name__ == "__main__":
    unittest.main()
