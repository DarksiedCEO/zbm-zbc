"""RR-P1 fix-verifier pool: deterministic, the right classes and counts, and every answer proven by the oracle."""

from __future__ import annotations

import copy
import hashlib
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
        for kind, count, _r, _why in fix_verify.MASKED_KINDS:
            self.assertEqual(kinds[kind], count * len(fix_verify.TEL_MASKED), kind)
        per_cls = Counter((s["finding"]["leak_class"], k["result"]) for s, k in zip(SUBJ, KEY)
                          if k["kind"] != "class_not_of_detector")
        for cls in fix_verify.LEAK_CLASSES["RR-S3"]:
            self.assertGreaterEqual(per_cls[(cls, "VERIFIED")], 13, cls)
            self.assertGreaterEqual(per_cls[(cls, "FAILED")], 10, cls)
        contact = {s["finding"]["leak_class"] for s, k in zip(SUBJ, KEY) if k["kind"].startswith("consent_")}
        self.assertEqual(contact, {c for a in ("RR-S1", "RR-S2", "RR-S6") for c in fix_verify.LEAK_CLASSES[a]})
        self.assertEqual(set(kinds) - {k for k, *_ in fix_verify.S3_KINDS + fix_verify.MASKED_KINDS},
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
        # prior results in ``history`` are inputs, not this re-check's answer
        text = common.canonical_json([{k: v for k, v in s.items() if k != "history"} for s in SUBJ]).lower()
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
            elif k["kind"] == "consent_revoked_other_record":
                bad[i]["consents"] = [c for c in bad[i]["consents"] if c["revoked_day"] is None]
                hits["revoked"] += 1
            elif k["kind"] == "schedule_out_of_order":
                bad[i]["history"] = [{"recheck_id": "rchk-0000000000000000", "offset_days": 0, "result": "FAILED",
                                      "finding_id": s["finding"]["finding_id"]}]
                hits["schedule"] += 1
            elif k["kind"] == "masked_by_new_image":
                for r in bad[i]["recheck"]["renders"]:
                    for p in r.values():
                        p.update(phone_display="text", tel_link="ok")
                hits["masked"] += 1
            else:
                continue
            self.assertTrue(fix_verify_oracle.check(bad, KEY), (i, k["kind"]))
        self.assertEqual(set(hits), {"fixed", "version", "line", "revoked", "schedule", "masked"})


class Traps(unittest.TestCase):
    def test_the_certified_code_hash_is_the_detector_source(self):
        src = Path(__file__).resolve().parents[3] / "services" / "detection-py" / "src" / "agents" / "tap_to_call.py"
        real = hashlib.sha256(src.read_bytes()).hexdigest()
        self.assertEqual(fix_verify.S3_CODE_SHA256, real)
        self.assertEqual(fix_verify_oracle.CODE_SHA256["RR-S3"], real)
        verified_with_hash = [s for s, k in zip(SUBJ, KEY) if k["result"] == "VERIFIED"]
        self.assertTrue(verified_with_hash)
        self.assertTrue(all(s["finding"]["detector_code_sha256"] == real for s in verified_with_hash))
        self.assertTrue(all(s["finding"]["detector_code_sha256"] is not None for s, k in zip(SUBJ, KEY)
                            if k["kind"] != "code_hash_missing"))

    def test_masked_traps_fool_a_class_type_only_new_fault_rule(self):
        """AEGIS round 1 High: an image phone already on the page, spreading to every viewport, hides tel_*; a rule
        that compares fault types (not class and viewport pairs) and ignores the verdict would say VERIFIED."""
        fooled = 0
        for s, k in zip(SUBJ, KEY):
            if k["kind"].startswith("masked_"):
                self.assertIn(s["finding"]["leak_class"], fix_verify.TEL_MASKED)
                after = s["recheck"]["renders"][0]
                self.assertTrue(all(p["phone_display"] == "image" for p in after.values()))
                types_before = set(fix_verify_oracle._where(s["before"]))
                fooled += set(fix_verify_oracle._where(after)) <= types_before
        self.assertGreater(fooled, 0)
        self.assertEqual({s["finding"]["leak_class"] for s, k in zip(SUBJ, KEY) if k["kind"].startswith("masked_")},
                         set(fix_verify.TEL_MASKED))

    def test_preexisting_fault_spreads_to_new_viewports(self):
        n = 0
        for s, k in zip(SUBJ, KEY):
            if k["kind"] == "preexisting_fault_spread":
                before, after = (fix_verify_oracle._where(x) for x in (s["before"], s["recheck"]["renders"][0]))
                (c, vps), = after.items()
                self.assertTrue(before[c] < vps)
                n += 1
        self.assertEqual(n, 5)

    def test_schedule_history_paths(self):
        seen = Counter()
        for s, k in zip(SUBJ, KEY):
            h, off = s["history"], s["recheck"]["offset_days"]
            if k["kind"] == "schedule_out_of_order":
                self.assertIn(off, (7, 30))
                self.assertNotIn(0, [e["offset_days"] for e in h])
                seen["out"] += 1
            elif h is None:
                seen["none"] += 1
            elif off:
                self.assertIn(0, [e["offset_days"] for e in h])
                seen["kept"] += 1
        self.assertEqual(set(seen), {"out", "none", "kept"})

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
            if k["kind"] in ("other_check_version", "other_code_hash", "code_hash_missing"):
                fixed = copy.deepcopy(s)
                fixed["finding"]["detector_version"] = fix_verify.S3_VERSION
                fixed["finding"]["detector_code_sha256"] = fix_verify.S3_CODE_SHA256
                self.assertEqual(fix_verify_oracle.derive(fixed), ("VERIFIED", "fixed_on_replay"))

    def test_ids_from_the_public_key_predict_nothing(self):
        fresh = {k["recheck_id"] for k in fix_verify.generate(FRESH)[1]}
        self.assertFalse(fresh & {k["recheck_id"] for k in KEY})


def fix_verify_oracle_results():
    return ("VERIFIED", "FAILED", "INCONCLUSIVE")


if __name__ == "__main__":
    unittest.main()
