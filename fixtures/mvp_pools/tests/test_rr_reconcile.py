"""RR-P2 store timelines: deterministic, every class present, the key proven by the independent oracle, every key
field and the subject tamper-checked, the rule lines generated on both sides, and no answer in visible fields."""

from __future__ import annotations

import copy
import re
import secrets
import sys
import unittest
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import build, common, rr_reconcile, rr_reconcile_oracle

DEV = ("dev-a", "dev-b", "dev-c")
FRESH = secrets.token_hex(16)
POOLS = {seed: rr_reconcile.generate(seed) for seed in DEV}
S, K = POOLS["dev-a"]


def _o(text):
    return date.fromisoformat(text).toordinal()


class Shape(unittest.TestCase):
    def test_same_seed_same_records(self):
        self.assertEqual(rr_reconcile.generate("dev-a"), (S, K))
        self.assertNotEqual(rr_reconcile.generate(FRESH)[0], S)

    def test_at_least_300_timelines_and_every_class(self):
        for seed, (stores, key) in POOLS.items():
            self.assertEqual(len(stores), rr_reconcile.STORES)
            self.assertGreaterEqual(len(stores), 300, seed)
            first_class = Counter(min(k["units"], key=lambda u: u["fix_ids"])["class"] for k in key)
            self.assertEqual(first_class, dict(rr_reconcile.CLASSES), seed)

    def test_every_answer_is_present(self):
        seen = Counter()
        for stores, key in POOLS.values():
            for k in key:
                for u in k["units"]:
                    seen[u["expect"], u["reason"], u["lift_kind"] if u["expect"] == "measurable" else None] += 1
        for want in (("measurable", None, "lift"), ("measurable", None, "null"), ("measurable", None, "faint"),
                     ("measurable", None, "decline"), ("not_reconciled", "not_verified", None),
                     ("refused", "overlap_unverified", None), ("unmeasured", "window_not_complete", None),
                     ("unmeasured", "no_same_season_control", None), ("unmeasured", "insufficient_data", None),
                     ("unmeasured", "control_collapsed", None), ("unmeasured", "prior_fix_ramping", None),
                     ("unmeasured", "weekday_imbalance", None), ("unmeasured", "sync_gaps", None)):
            self.assertGreater(seen[want], 0, want)
        self.assertGreaterEqual(sum(v for (e, _r, kind), v in seen.items() if kind == "null"), 300)
        self.assertGreaterEqual(sum(v for (e, _r, kind), v in seen.items() if kind == "lift"), 300)

    def test_both_controls_and_groups_are_used(self):
        kinds = Counter(u["control"]["kind"] for k in K for u in k["units"] if u["control"])
        self.assertGreater(kinds["segments"], 100)
        self.assertGreater(kinds["prior_year"], 20)
        self.assertGreater(sum(len(u["fix_ids"]) > 1 for k in K for u in k["units"]), 20)

    def test_values_stay_inside_the_fixture_safety_number_scan(self):
        """Revenue and truth stay under 10^9 (no 10-digit JSON number, so nothing reads as a phone or card)."""
        for stores, key in POOLS.values():
            self.assertLess(max(r["revenue_cents"] for s in stores for r in s["store"]["daily"]), 10 ** 9)
            self.assertLess(max(abs(u["true_recovered_cents"] or 0) for k in key for u in k["units"]), 10 ** 9)


class KeyIsProven(unittest.TestCase):
    def test_dev_and_fresh_seeds_are_proven(self):
        for seed in (*DEV, FRESH, "rr-p2-extra"):
            stores, key = POOLS.get(seed) or rr_reconcile.generate(seed)
            self.assertEqual(rr_reconcile_oracle.check(stores, key), [], seed)

    def test_every_unit_field_is_tamper_checked(self):
        fields = ("fix_ids", "expect", "reason", "control", "pre_days", "post_days", "true_recovered_cents",
                  "lift_kind")
        swaps = {"expect": "measurable", "reason": "insufficient_data", "lift_kind": "faint"}
        for field in fields:
            caught = tried = 0
            for i, k in enumerate(K[:80]):
                for j, u in enumerate(k["units"]):
                    bad = copy.deepcopy(K)
                    v = bad[i]["units"][j][field]
                    if field == "fix_ids":
                        new = v[:-1] + ["fix-aaaaaaaaaaaaaaaa"]
                    elif field == "control":
                        new = {"kind": "prior_year"} if v and v["kind"] == "segments" else \
                            {"kind": "segments", "segments": [k["store_id"]]}
                    elif isinstance(v, int) and not isinstance(v, bool):
                        new = v + 1
                    elif v is None:
                        new = 0 if field in ("pre_days", "post_days", "true_recovered_cents") else "no_baseline"
                    else:
                        new = swaps[field] if swaps[field] != v else "null"
                    bad[i]["units"][j][field] = new
                    tried += 1
                    caught += bool(rr_reconcile_oracle.check([S[i]], [bad[i]]))
            self.assertEqual(caught, tried, field)

    def test_numbers_as_bools_and_dropped_or_added_units_are_caught(self):
        i = next(i for i, k in enumerate(K) if k["units"][0]["pre_days"] == 1 or k["units"][0]["pre_days"])
        bad = copy.deepcopy(K)
        bad[i]["units"][0]["pre_days"] = float(bad[i]["units"][0]["pre_days"])
        self.assertTrue(rr_reconcile_oracle.check(S, bad))
        bad = copy.deepcopy(K)
        bad[0]["units"].append(copy.deepcopy(bad[0]["units"][0]))
        self.assertTrue(rr_reconcile_oracle.check(S, bad))
        bad = copy.deepcopy(K)
        bad[0]["units"] = []
        self.assertTrue(rr_reconcile_oracle.check(S, bad))
        self.assertTrue(rr_reconcile_oracle.check(S, K[1:]))
        bad = copy.deepcopy(K)
        bad[0]["units"][0]["class"] = "not_a_class"
        self.assertTrue(rr_reconcile_oracle.check(S, bad))

    def test_planted_lift_is_checked(self):
        i, k = next((i, k) for i, k in enumerate(K) if any(u["true_recovered_cents"] for u in k["units"]))
        unit = next(u for u in k["units"] if u["true_recovered_cents"])
        fid = next(f for f in unit["fix_ids"] if f in k["planted_lift"])
        seg, by_day = next(iter(k["planted_lift"][fid].items()))
        day = sorted(by_day)[0]
        rec = next(s for s in S if s["store"]["store_id"] == k["store_id"])
        fixed_on = _o(next(f for f in rec["store"]["fixes"] if f["fix_id"] == fid)["fixed_on"])
        for mutate in ("bigger", "sign", "other_segment", "before_fix", "zero"):
            bad = copy.deepcopy(K)
            cells = bad[i]["planted_lift"][fid][seg]
            if mutate == "bigger":                  # every planted cell +1 cent: the truth moves
                for d in cells:
                    cells[d] += 1 if cells[d] > 0 else -1
            elif mutate == "sign":
                cells[day] = -cells[day]
            elif mutate == "other_segment":
                bad[i]["planted_lift"][fid]["seg-aaaaaaaaaaaaaaaa"] = {day: 5}
            elif mutate == "before_fix":
                cells[date.fromordinal(fixed_on - 1).isoformat()] = 5
            else:
                cells[day] = 0
            self.assertTrue(rr_reconcile_oracle.check(S, bad), mutate)

    def test_corrupted_subjects_are_caught(self):
        """Negative controls: the same key no longer fits once the subject data changes in a way the rules read."""
        def first(pred):
            return next(n for n, (s, k) in enumerate(zip(S, K)) if pred(s, k))
        # a measurable unit's fix loses its VERIFIED status
        n = first(lambda s, k: len(k["units"]) == 1 and k["units"][0]["expect"] == "measurable")
        bad = copy.deepcopy(S)
        bad[n]["store"]["fixes"][0]["verify_status"] = "FAILED"
        self.assertTrue(rr_reconcile_oracle.check(bad, K))
        # a measured post-day row marked as a partial sync
        bad = copy.deepcopy(S)
        k = K[n]
        u = k["units"][0]
        fix = bad[n]["store"]["fixes"][0]
        day = date.fromordinal(_o(fix["fixed_on"]) + 3).isoformat()
        row = next(r for r in bad[n]["store"]["daily"] if r["date"] == day and r["segment"] in fix["segments"])
        if row["complete"]:
            row["complete"] = False
            self.assertTrue(rr_reconcile_oracle.check(bad, K), u)
        # as_of moved back inside the post window
        bad = copy.deepcopy(S)
        bad[n]["as_of"] = date.fromordinal(_o(fix["fixed_on"]) + 10).isoformat()
        self.assertTrue(rr_reconcile_oracle.check(bad, K))
        # a promotion added on the treated segment across the whole post window
        bad = copy.deepcopy(S)
        bad[n]["store"]["promotions"].append({"promo_id": "promo-aaaaaaaaaaaaaaaa", "start": fix["fixed_on"],
                                              "end": date.fromordinal(_o(fix["fixed_on"]) + 27).isoformat(),
                                              "segments": list(fix["segments"])})
        self.assertTrue(rr_reconcile_oracle.check(bad, K))


class Lines(unittest.TestCase):
    """Each rule line is generated on both sides: the post window ending the day before as_of (measurable) and on
    as_of (not complete); fixes 55 days apart (one unit) and 56 apart (two); 14 measured days (enough) and 13."""

    def test_rule_lines(self):
        seen = set()
        for stores, key in POOLS.values():
            for s, k in zip(stores, key):
                fixes = {f["fix_id"]: f for f in s["store"]["fixes"]}
                as_of = _o(s["as_of"])
                for u in k["units"]:
                    last = max(_o(fixes[f]["fixed_on"]) for f in u["fix_ids"])
                    if as_of == last + 28 and u["expect"] == "measurable":
                        seen.add("as_of on the line: measured")
                    if as_of == last + 27 and u["reason"] == "window_not_complete":
                        seen.add("as_of one short: not complete")
                    if len(u["fix_ids"]) == 2:
                        a, b = (_o(fixes[f]["fixed_on"]) for f in u["fix_ids"])
                        if abs(a - b) == 55:
                            seen.add("55 days apart: one unit")
                    if min(u["pre_days"] or 99, u["post_days"] or 99) == 14 and u["expect"] == "measurable":
                        seen.add("14 days: measured")
                    if min(u["pre_days"] or 99, u["post_days"] or 99) == 13 and u["reason"] == "insufficient_data":
                        seen.add("13 days: insufficient")
                same_seg = [f for f in s["store"]["fixes"]]
                for i, a in enumerate(same_seg):
                    for b in same_seg[i + 1:]:
                        if set(a["segments"]) & set(b["segments"]) and abs(_o(a["fixed_on"]) - _o(b["fixed_on"])) == 56:
                            if all(len(u["fix_ids"]) == 1 for u in k["units"]):
                                seen.add("56 days apart: two units")
        self.assertEqual(seen, {"as_of on the line: measured", "as_of one short: not complete",
                                "55 days apart: one unit", "56 days apart: two units", "14 days: measured",
                                "13 days: insufficient"})


class RoundOneLines(unittest.TestCase):
    def test_control_lookback_line_on_both_sides(self):
        """A control's ramping fix 56 days before the span disqualifies it; 57 days does not."""
        seen = set()
        for stores, key in POOLS.values():
            for s, k in zip(stores, key):
                u = min(k["units"], key=lambda x: x["fix_ids"])
                if u["class"] != "ramp_control":
                    continue
                fixes = s["store"]["fixes"]
                by_id = {f["fix_id"]: f for f in fixes}
                for unit in k["units"]:
                    f = by_id[unit["fix_ids"][0]]
                    other = next(o for o in fixes if o["fix_id"] != f["fix_id"])
                    gap = _o(f["fixed_on"]) - 28 - _o(other["fixed_on"])
                    if gap == 56 and other["segments"][0] not in ((unit["control"] or {}).get("segments") or []):
                        seen.add("56: not a control")
                    if gap == 57 and other["segments"][0] in ((unit["control"] or {}).get("segments") or []):
                        seen.add("57: a control")
        self.assertEqual(seen, {"56: not a control", "57: a control"})

    def test_treated_segment_lookback_line_on_both_sides(self):
        """Round 2: an earlier fix on the SAME segment 84 days before (56 before the pre window) blocks the unit as
        prior_fix_ramping; 85 days does not."""
        seen = set()
        for stores, key in POOLS.values():
            for s, k in zip(stores, key):
                fixes = sorted(s["store"]["fixes"], key=lambda f: f["fixed_on"])
                if len(fixes) != 2 or fixes[0]["segments"] != fixes[1]["segments"]:
                    continue
                gap = _o(fixes[1]["fixed_on"]) - _o(fixes[0]["fixed_on"])
                later = next(u for u in k["units"] if u["fix_ids"] == [fixes[1]["fix_id"]] or
                             fixes[1]["fix_id"] in u["fix_ids"])
                if gap == 84 and later["reason"] == "prior_fix_ramping":
                    seen.add("84: blocked")
                if gap == 85 and later["reason"] != "prior_fix_ramping" and len(later["fix_ids"]) == 1:
                    seen.add("85: not blocked")
        self.assertEqual(seen, {"84: blocked", "85: not blocked"})

    def test_round_three_lines_on_both_sides(self):
        """Round 3: a promotion ending 14 days before the pre window (its buffer covers the first pre day) and 15 days
        before (clear); 2 gap days of one series in one window (allowed) and 3 (sync_gaps)."""
        seen = set()
        for stores, key in POOLS.values():
            for s, k in zip(stores, key):
                u = min(k["units"], key=lambda x: x["fix_ids"])
                fix = next(f for f in s["store"]["fixes"] if f["fix_id"] == u["fix_ids"][0])
                pre0 = _o(fix["fixed_on"]) - 28
                for pr in s["store"]["promotions"]:
                    if pr["segments"] == fix["segments"] and u["expect"] == "measurable":
                        if pre0 - _o(pr["end"]) == 14 and u["pre_days"] <= 27:
                            seen.add("buffer 14: first pre day excluded")
                        if pre0 - _o(pr["end"]) == 15:
                            seen.add("buffer 15: clear")
                if u["class"] == "missing_light":
                    rows = {(r["segment"], r["date"]): r for r in s["store"]["daily"]}
                    f = _o(fix["fixed_on"])
                    others = [g for g in s["store"]["segments"] if g not in fix["segments"]]

                    def gap(t):      # round 4: the union of series, zero-filled controls included
                        d = date.fromordinal(t).isoformat()
                        if any((g, d) not in rows or not rows[(g, d)]["complete"] for g in s["store"]["segments"]):
                            return True
                        return sum(rows[(g, d)]["revenue_cents"] for g in others) == 0

                    worst = max(sum(gap(t) for t in w) for w in (range(f - 28, f), range(f, f + 28)))
                    if worst == 2 and u["reason"] != "sync_gaps":
                        seen.add("2 gaps: allowed")
                    if worst == 3 and u["reason"] == "sync_gaps":
                        seen.add("3 gaps: sync_gaps")
        self.assertEqual(seen, {"buffer 14: first pre day excluded", "buffer 15: clear", "2 gaps: allowed",
                                "3 gaps: sync_gaps"})

    def test_round_four_lines_on_both_sides(self):
        """Round 4: a promotion starting 14 days after the post window's last day (its lead-in still covers it) or 15
        days after (clear), on measurable units; union gap days including a zero-filled control day, 2 and 3."""
        seen = set()
        for stores, key in POOLS.values():
            for s, k in zip(stores, key):
                u = min(k["units"], key=lambda x: x["fix_ids"])
                fix = next(f for f in s["store"]["fixes"] if f["fix_id"] == u["fix_ids"][0])
                post_end = _o(fix["fixed_on"]) + 27
                for pr in s["store"]["promotions"]:
                    if pr["segments"] == fix["segments"] and u["expect"] == "measurable":
                        if _o(pr["start"]) - post_end == 14 and u["post_days"] <= 27:
                            seen.add("lead-in 14: last post day excluded")
                        if _o(pr["start"]) - post_end == 15 and u["post_days"] == 28:
                            seen.add("lead-in 15: clear")
                if u["class"] == "missing_light":
                    rows = {(r["segment"], r["date"]): r for r in s["store"]["daily"]}
                    others = [g for g in s["store"]["segments"] if g not in fix["segments"]]
                    zero_days = {r["date"] for r in s["store"]["daily"] if r["segment"] in others
                                 and all(rows.get((g, r["date"]), {"revenue_cents": 1})["revenue_cents"] == 0
                                         for g in others)}
                    if zero_days and u["reason"] == "sync_gaps":
                        seen.add("zero-filled control in a sync_gaps unit")
                    if zero_days and u["reason"] != "sync_gaps":
                        seen.add("zero-filled control in an allowed unit")
        self.assertEqual(seen, {"lead-in 14: last post day excluded", "lead-in 15: clear",
                                "zero-filled control in a sync_gaps unit", "zero-filled control in an allowed unit"})

    def test_round_five_lines_on_both_sides(self):
        """Round 5: ONE series zero-filled (complete rows at 0 cents) on 2 days of one window (allowed) or 3
        (sync_gaps), the series being one control segment of two or more, or the treated segment. Read from the rows."""
        seen = set()
        for stores, key in POOLS.values():
            for s, k in zip(stores, key):
                u = min(k["units"], key=lambda x: x["fix_ids"])
                if u["class"] != "zero_series":
                    continue
                fix = next(f for f in s["store"]["fixes"] if f["fix_id"] == u["fix_ids"][0])
                f = _o(fix["fixed_on"])
                zero = [r for r in s["store"]["daily"] if r["complete"] is True and r["revenue_cents"] == 0]
                self.assertEqual(len({r["segment"] for r in zero}), 1)          # exactly one series
                seg = zero[0]["segment"]
                controls = [g for g in s["store"]["segments"] if g not in fix["segments"]]
                kind = "treated" if seg in fix["segments"] else "control" if len(controls) >= 2 else "only control"
                worst = max(sum(f0 <= _o(r["date"]) < f0 + 28 for r in zero) for f0 in (f - 28, f))
                self.assertEqual(worst, len(zero))                                # all in one window
                if worst == 2 and u["expect"] == "measurable":
                    self.assertEqual(u["pre_days"] + u["post_days"], 54)       # the two days are not measured
                    seen.add(f"{kind} 2: allowed")
                if worst == 3 and u["reason"] == "sync_gaps":
                    seen.add(f"{kind} 3: sync_gaps")
        self.assertEqual(seen, {"control 2: allowed", "control 3: sync_gaps", "treated 2: allowed",
                                "treated 3: sync_gaps"})

    def test_round_one_classes_present(self):
        names = Counter(min(k["units"], key=lambda u: u["fix_ids"])["class"] for k in K)
        for cls in ("heavy_tail_null", "heavy_tail_lift", "big_order_null", "big_order_lift", "ramp_control",
                    "near_zero_control"):
            self.assertGreater(names[cls], 0, cls)


class Traps(unittest.TestCase):
    def test_seasonality_would_pass_for_recovery_without_a_control(self):
        """On seasonal null stores a plain before/after comparison of the treated segment shows a large change that
        is all season: the trap bites, so an agent that skipped the control would claim recovery."""
        jumps = []
        for s, k in zip(S, K):
            u = k["units"][0]
            if u["class"] != "seasonal_null":
                continue
            fix = s["store"]["fixes"][0]
            f = _o(fix["fixed_on"])
            rows = [r for r in s["store"]["daily"] if r["segment"] in fix["segments"]]
            pre = sum(r["revenue_cents"] for r in rows if f - 28 <= _o(r["date"]) < f)
            post = sum(r["revenue_cents"] for r in rows if f <= _o(r["date"]) < f + 28)
            jumps.append(post / pre)
        self.assertEqual(len(jumps), 25)
        self.assertTrue(all(j > 1.15 for j in jumps), sorted(jumps))      # every one: +15% or more, all season

    def test_contaminated_controls_and_prior_year_history_from_another_season(self):
        reasons = Counter(u["reason"] for k in K for u in k["units"]
                          if u["class"] in ("contaminated_control", "no_same_season"))
        self.assertGreater(reasons["no_same_season_control"], 15)
        self.assertGreater(sum(1 for s, k in zip(S, K) if k["units"][0]["class"] == "no_same_season"
                               and min(_o(r["date"]) for r in s["store"]["daily"])
                               < min(_o(f["fixed_on"]) for f in s["store"]["fixes"]) - 60), 0)


class NoAnswerInVisibleFields(unittest.TestCase):
    def test_subjects_carry_no_answer_words_and_ids_have_no_digits(self):
        text = "".join(common.canonical_json(s) for s in S).lower()
        for word in ("planted", "expect", "lift", "true_recovered", "class", "null", "seasonal"):
            self.assertNotIn(word, text, word)
        ids = re.findall(r'"(?:store_id|fix_id|promo_id)":"([^"]+)"', text)
        self.assertTrue(ids)
        for value in ids:
            self.assertRegex(value, r"^(?:store|fix|promo)-[a-p]{16}$")

    def test_fresh_seed_shares_no_ids_and_order_carries_no_class(self):
        fs, fk = rr_reconcile.generate(FRESH)
        self.assertFalse({s["store"]["store_id"] for s in S} & {s["store"]["store_id"] for s in fs})
        same = sum(a["units"][0]["class"] == b["units"][0]["class"] for a, b in zip(K, fk)) / len(K)
        self.assertLess(same, 0.5)

    def test_registered_and_pinned(self):
        self.assertIn("rr_p2_stores.jsonl", build.render("dev-a"))
        for seed, pins in build.load_seeds()["dev_seeds"].items():
            self.assertIn("rr_p2_stores.jsonl", pins)
            self.assertIn("rr_p2_answers.jsonl", pins)


if __name__ == "__main__":
    unittest.main()
