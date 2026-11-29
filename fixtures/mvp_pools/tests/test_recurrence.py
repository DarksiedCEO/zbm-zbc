"""RR-P4 recurrence timelines: determinism, class counts, every trap present, and the key proven by the oracle."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import common, recurrence, recurrence_oracle

SEEDS = ("dev-a", "dev-b", "dev-c")
FRESH = secrets.token_hex(16)
SUBJECTS, KEY = recurrence.generate("dev-a")


def _t(text):
    return datetime.strptime(text, recurrence.ISO).replace(tzinfo=timezone.utc)


def _tampered(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, str):
        return value + "-tampered"
    if isinstance(value, list):
        return value[:-1] if value else ["tampered"]
    return "tampered"           # None and anything else


class Determinism(unittest.TestCase):
    def test_same_seed_same_pool(self):
        self.assertEqual(recurrence.generate("dev-a"), recurrence.generate("dev-a"))

    def test_different_seed_different_pool(self):
        self.assertNotEqual(recurrence.generate("dev-a"), recurrence.generate("dev-b"))

    def test_fresh_seed_shares_no_ids_with_the_dev_key(self):
        def ids(subjects):
            return ({t["timeline_id"] for t in subjects} | {f["fix_id"] for t in subjects for f in t["fixes"]}
                    | {f["business_id"] for t in subjects for f in t["fixes"]})
        self.assertFalse(ids(SUBJECTS) & ids(recurrence.generate(FRESH)[0]))


class Counts(unittest.TestCase):
    def test_at_least_100_timelines_and_every_scenario(self):
        for seed in SEEDS:
            subjects, key = recurrence.generate(seed)
            self.assertGreaterEqual(len(subjects), 100)
            per = Counter(v["scenario"] for k in key for v in k["planted"].values())
            self.assertEqual(set(per), set(recurrence.SCENARIOS), seed)
            self.assertGreaterEqual(min(per.values()), 10, (seed, per))

    def test_every_outcome_and_reason_is_present(self):
        for seed in SEEDS:
            reasons, kinds = Counter(), Counter()
            for k in recurrence.generate(seed)[1]:
                for rep in k["runs"]:
                    reasons.update(u["reason"] for u in rep["unchecked"])
                    for f in ("still_fixed", "recurred", "not_yet_due", "newly_found", "unscanned"):
                        kinds[f] += len(rep[f])
                    kinds["skipped"] += not rep["ran"]
                    kinds["known_fix"] += sum(f["known_fix_id"] is not None for f in rep["newly_found"])
            self.assertEqual(set(reasons), {"run_skipped", "no_consent", "detector_unavailable", "missing_data",
                                            "rate_limited", "fetch_failed", "not_fully_rendered",
                                            "masked_by_image_phone", "no_evidence"}, seed)
            self.assertTrue(all(kinds[f] > 0 for f in ("still_fixed", "recurred", "not_yet_due", "newly_found",
                                                       "unscanned", "skipped", "known_fix")), (seed, kinds))


class Traps(unittest.TestCase):
    """The traps the RR-P4 brief names, each planted and answered the right way in the key."""

    def _each(self, scenario):
        for k in KEY:
            for fid, lab in k["planted"].items():
                if lab["scenario"] == scenario:
                    yield k, fid, lab

    def test_every_planted_recurrence_is_flagged_at_the_next_run(self):
        flagged = in_skip = 0
        for seed in SEEDS:
            for k in recurrence.generate(seed)[1]:
                for fid, lab in k["planted"].items():
                    if "onset_slot" not in lab:
                        continue
                    runs, m = k["runs"], lab["onset_slot"]
                    nxt = next((j for j in range(m, len(runs)) if runs[j]["ran"]), None)
                    if nxt is None:
                        continue            # skipped last month: no later run exists (the slot is unchecked)
                    self.assertIn(fid, [r["fix_id"] for r in runs[nxt]["recurred"]], (seed, fid))
                    flagged += 1
                    in_skip += not runs[m]["ran"]
        self.assertGreater(flagged, 250)
        self.assertGreater(in_skip, 20)         # recurrence during a skipped month, caught by the next run

    def test_theme_update_app_reinstall_staff_edit_recur(self):
        for sc in ("theme_update", "app_reinstall", "staff_edit", "ac_app_reinstall", "ac_staff_edit"):
            hits = sum(any(fid in [r["fix_id"] for r in rep["recurred"]] for rep in k["runs"])
                       for k, fid, _ in self._each(sc))
            self.assertGreater(hits, 5, sc)

    def test_flaky_page_is_not_a_recurrence(self):
        """A failed first render with a clean retry is still fixed, never recurred and never unchecked."""
        subjects = {t["timeline_id"]: t for t in SUBJECTS}
        seen = 0
        for k, fid, _ in self._each("flaky_ok"):
            fix = next(f for f in subjects[k["timeline_id"]]["fixes"] if f["fix_id"] == fid)
            for run in subjects[k["timeline_id"]]["runs"]:
                e = next((e for e in run["data"] if e["business_id"] == fix["business_id"]), None)
                atts = e and e["payload"].get("attempts")
                if atts and len(atts) == 2 and None in atts[0].values() and None not in atts[1].values():
                    rep = next(r for r in k["runs"] if r["slot"] == run["slot"])
                    if fid not in [r["fix_id"] for r in rep["recurred"]]:
                        self.assertIn(fid, rep["still_fixed"])
                        seen += 1
        self.assertGreater(seen, 5)

    def test_skipped_month_is_unchecked_never_still_fixed(self):
        skipped = 0
        for k in KEY:
            for rep in k["runs"]:
                if not rep["ran"]:
                    skipped += 1
                    self.assertEqual(rep["still_fixed"], [])
                    self.assertEqual({u["reason"] for u in rep["unchecked"]} - {"run_skipped"}, set())
                    self.assertGreater(_t(rep["detected_at"]), _t(rep["slot"]))
        self.assertGreater(skipped, 10)

    def test_consent_revoked_is_unchecked_with_its_reason(self):
        hits = 0
        for k, fid, _ in self._each("consent_revoked"):
            for rep in k["runs"]:
                self.assertNotIn(fid, rep["still_fixed"])
                hits += any(u == {"fix_id": fid, "reason": "no_consent"} for u in rep["unchecked"])
        self.assertGreater(hits, 10)

    def test_revoked_exactly_at_the_run_is_generated(self):
        edges = 0
        for seed in SEEDS:
            for t in recurrence.generate(seed)[0]:
                runs = {r["run_at"] for r in t["runs"]}
                contact = {f["business_id"] for f in t["fixes"] if f["detector"] in recurrence.CONTACT}
                edges += sum(c["revoked_at"] in runs for c in t["consents"] if c["business_id"] in contact)
        self.assertGreater(edges, 3)

    def test_fix_verified_exactly_at_a_slot_is_not_yet_due_there(self):
        edges = 0
        for t, k in zip(SUBJECTS, KEY):
            for f in t["fixes"]:
                for rep in k["runs"]:
                    if rep["slot"] == f["verified_at"]:
                        self.assertIn(f["fix_id"], rep["not_yet_due"])
                        edges += 1
        self.assertGreater(edges, 0)

    def test_tap_target_line_is_generated_on_both_sides(self):
        px = Counter(p["call_button_px"] for t in SUBJECTS for r in t["runs"] for e in r["data"]
                     for a in e["payload"].get("attempts", []) for p in a.values() if p is not None)
        self.assertGreater(px[23], 0)
        self.assertGreater(px[24], 0)

    def test_every_alert_deadline_is_detection_plus_24h(self):
        for k in KEY:
            for rep in k["runs"]:
                self.assertEqual(_t(rep["alert_deadline"]) - _t(rep["detected_at"]), timedelta(hours=24))


class KeyProven(unittest.TestCase):
    def test_dev_and_fresh_seeds_are_proven(self):
        for seed in (*SEEDS, FRESH):
            self.assertEqual(recurrence_oracle.check(*recurrence.generate(seed)), [], seed)

    def test_every_field_change_is_caught(self):
        """Change every field of every report row (and the first entry of each list of rows) of 40 timelines, one at
        a time, and require the oracle to notice. Each check runs on the one timeline, so the sweep stays fast."""
        tried = Counter()
        for t, k in list(zip(SUBJECTS, KEY))[:40]:
            for j, rep in enumerate(k["runs"]):
                for field, value in rep.items():
                    bad = copy.deepcopy(k)
                    bad["runs"][j][field] = _tampered(value)
                    self.assertNotEqual(recurrence_oracle.check([t], [bad]), [], (field, value))
                    tried[field] += 1
                    if isinstance(value, list) and value and isinstance(value[0], dict):
                        for sub in value[0]:
                            bad = copy.deepcopy(k)
                            bad["runs"][j][field][0][sub] = _tampered(value[0][sub])
                            self.assertNotEqual(recurrence_oracle.check([t], [bad]), [], (field, sub))
                            tried[f"{field}.{sub}"] += 1
        for name in ("still_fixed", "recurred.evidence", "unchecked.reason", "newly_found.known_fix_id",
                     "newly_found.evidence", "unscanned.reason", "detected_at", "ran", "not_yet_due"):
            self.assertGreater(tried[name], 0, name)

    def test_a_yes_no_stored_as_a_number_is_caught(self):
        bad = copy.deepcopy(KEY)
        bad[0]["runs"][0]["ran"] = int(bad[0]["runs"][0]["ran"])
        self.assertNotEqual(recurrence_oracle.check(SUBJECTS, bad), [])

    def test_extra_and_missing_rows_are_caught(self):
        self.assertNotEqual(recurrence_oracle.check(SUBJECTS, KEY[1:]), [])
        self.assertNotEqual(recurrence_oracle.check(SUBJECTS, KEY + KEY[:1]), [])

    def test_corrupted_data_is_caught(self):
        """Negative controls: change the subject (a fault reappears, a run vanishes) and the old key is wrong."""
        subjects = copy.deepcopy(SUBJECTS)
        t = next(t for t, k in zip(subjects, KEY) if any(r["still_fixed"] for r in k["runs"]))
        t["runs"].pop()
        self.assertNotEqual(recurrence_oracle.check(subjects, KEY), [])
        subjects = copy.deepcopy(SUBJECTS)
        hit = False
        for t, k in zip(subjects, KEY):
            fixes = {f["business_id"]: f for f in t["fixes"] if f["detector"] == recurrence.S3}
            for r in t["runs"]:
                for e in r["data"]:
                    f = fixes.get(e["business_id"])
                    if f and "attempts" in e["payload"] and f["key"] == "tap_target_small":
                        for a in e["payload"]["attempts"]:
                            for p in a.values():
                                if p is not None:
                                    p["call_button_px"] = 10
                        hit = True
        self.assertTrue(hit)
        self.assertNotEqual(recurrence_oracle.check(subjects, KEY), [])

    def test_the_subject_carries_no_answer_words(self):
        text = "".join(common.canonical_json(t) for t in SUBJECTS).lower()
        for word in ("planted", "scenario", "onset", "recurred", "still_fixed", "theme_update", "staff_edit",
                     "app_reinstall", "flaky"):
            self.assertNotIn(word, text, word)

    def test_every_record_is_labelled_fixture(self):
        self.assertTrue(all(t["fixture"] == common.FIXTURE_LABEL for t in SUBJECTS))


if __name__ == "__main__":
    unittest.main()
