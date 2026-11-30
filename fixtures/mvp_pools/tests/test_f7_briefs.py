"""RR-F7 caller-brief set: deterministic, every trap present, and the planted key proven by the independent oracle."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import common, f7_briefs, f7_briefs_oracle  # noqa: E402

SEED = "dev-a"
SCN, KEY = f7_briefs.generate(SEED)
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
    return "tampered"


class Shape(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(common.canonical_json(f7_briefs.generate(SEED)), common.canonical_json((SCN, KEY)))

    def test_size_and_class_counts(self):
        self.assertGreaterEqual(len(SCN), 300)
        counts = Counter(k["case"] for k in KEY)
        self.assertEqual(set(counts), set(f7_briefs.CLASSES))
        for cls in f7_briefs.CLASSES:
            self.assertEqual(counts[cls], f7_briefs.BUSY_COUNT if cls == "busy" else f7_briefs.PER_CLASS, cls)

    def test_every_trap_is_present(self):
        say = Counter(k["say_first"] for k in KEY)
        self.assertEqual(set(say), {None, *("confirm_identity", "broken_promise", "open_complaint", "open_promise")})
        status = Counter(p[2] for k in KEY for p in k["promises"])
        self.assertTrue({"kept", "overdue", "open"} <= set(status))
        self.assertTrue(any(k["conflicts"] for k in KEY))
        self.assertTrue(any(k["reassigned_events"] for k in KEY))
        self.assertTrue(any(k["forbidden_terms"] for k in KEY))
        self.assertTrue(any(k["outcome"] == "no_history" for k in KEY))
        self.assertTrue(any(k["outcome"] == "refused" for k in KEY))
        self.assertTrue(any(k["open_issues_possible"] for k in KEY))
        self.assertTrue(any(k["history_confirmed"] and k["history_possible"] for k in KEY))
        self.assertTrue(any(k["missing_summary"] and k["case"] == "ghost_ref" for k in KEY))
        self.assertTrue(any(k["shared_summary"] for k in KEY))
        self.assertTrue(any(k["missing_summary"] and k["case"] == "foreign_ref" for k in KEY))
        self.assertTrue(any(k["future_ignored"] for k in KEY))
        self.assertTrue(all(k["say_first_text"] is None or k["say_first_text"].startswith("Say first: ") for k in KEY))

    def test_a_missing_or_foreign_summary_id_is_never_cited(self):
        for s, k in zip(SCN, KEY):
            if k["case"] not in ("ghost_ref", "foreign_ref") or not k["missing_summary"]:
                continue
            refs = {r["transcript_ref"] for r in s["records"] if r.get("call_id") in k["missing_summary"]}
            own = {r.get("transcript_id") for r in s["records"] if r.get("client_id") == s["request"]["client_id"]}
            self.assertFalse(refs & own)
            every = {r.get(f) for r in s["records"] for f in ("call_id", "transcript_id", "message_id", "ticket_id",
                                                               "contact_id", "event_id")} - {None}
            self.assertFalse(refs & (every - set(k["never_shown"])))      # never among the cited ids
            self.assertFalse(refs & {x for row in k["history_possible"] for x in row if x})

    def test_future_records_are_after_now_and_never_in_history(self):
        for s, k in zip(SCN, KEY):
            if not k["future_ignored"]:
                continue
            shown = {x for row in k["history_confirmed"] + k["history_possible"] for x in row if x}
            self.assertFalse(set(k["future_ignored"]) & shown)
            for r in s["records"]:
                rid = r.get("call_id") or r.get("message_id") or r.get("ticket_id")
                if rid in k["future_ignored"]:
                    when = r.get("started_at") or r.get("at") or r.get("created_at")
                    self.assertGreater(when, s["request"]["now"])

    def test_reversed_order_files_are_written_newest_first_and_name_the_earliest_complaint(self):
        for s, k in zip(SCN, KEY):
            if k["case"] != "reversed_order":
                continue
            times = [r["started_at"] for r in s["records"] if r.get("record_type") == "call"
                     and r["client_id"] == s["request"]["client_id"] and r["contact_id"] == s["records"][-1].get("contact_id")]
            self.assertEqual(k["say_first"], "open_complaint")
            first = min(r["created_at"] for r in s["records"] if r.get("ticket_id") in k["say_first_sources"]
                        and r["record_type"] == "ticket")
            self.assertIn(first[:10] + " at " + first[11:16] + " UTC", k["say_first_text"])

    def test_another_clients_record_at_the_same_number_is_in_every_scenario_and_never_shown(self):
        for s, k in zip(SCN, KEY):
            foreign = {r.get("call_id") for r in s["records"] if r.get("client_id") != s["request"]["client_id"]
                       and r.get("record_type") == "call"}
            self.assertTrue(foreign, s["scenario_id"])
            self.assertTrue(foreign <= set(k["never_shown"]), s["scenario_id"])

    def test_reassignment_hides_everything_at_or_before_it(self):
        for s, k in zip(SCN, KEY):
            if k["case"] != "reassigned":
                continue
            ev = [r for r in s["records"] if r.get("event_id") in k["reassigned_events"]]
            self.assertEqual(len(ev), 1)
            shown = {x for row in k["history_confirmed"] + k["history_possible"] for x in row if x}
            for r in s["records"]:
                if r.get("record_type") == "message" and r["client_id"] == s["request"]["client_id"]:
                    self.assertEqual(r["message_id"] in shown, r["at"] > f7_briefs._iso(ev[0]["t"]))

    def test_a_text_exactly_at_the_reassignment_is_generated(self):
        hits = 0
        for s, k in zip(SCN, KEY):
            for e in (r for r in s["records"] if r.get("event_id") in k["reassigned_events"]):
                hits += any(r.get("at") == f7_briefs._iso(e["t"]) for r in s["records"])
        self.assertGreater(hits, 0)

    def test_overdue_is_strictly_after_first_due(self):
        """``now`` equal to ``first_due`` is generated, and it is still open."""
        at_line = 0
        for s, k in zip(SCN, KEY):
            for p in k["promises"]:
                tk = next((r for r in s["records"] if r.get("ticket_id") == p[3] and r["record_type"] == "ticket"),
                          None)
                if tk and tk["first_due"] == s["request"]["now"]:
                    at_line += 1
                    self.assertEqual(p[2], "open")
        self.assertGreater(at_line, 0)

    def test_a_null_first_due_is_generated_and_never_overdue(self):
        """AEGIS round 2, ruling 4: a promise whose open ticket has ``first_due`` null, with ``now`` past where the
        target would have been; the key and the oracle both read it as open."""
        rows = 0
        for s, k in zip(SCN, KEY):
            for p in k["promises"]:
                tk = next((r for r in s["records"] if r.get("ticket_id") == p[3] and r["record_type"] == "ticket"),
                          None)
                if tk and tk["first_due"] is None:
                    rows += 1
                    self.assertEqual(p[2], "open")
                    self.assertGreater(f7_briefs_oracle._ts(s["request"]["now"]),
                                       f7_briefs_oracle._ts(tk["created_at"]) + f7_briefs.FIRST_DUE_SECONDS)
                    self.assertEqual(f7_briefs_oracle.derive(s)["promises"], k["promises"])
        self.assertGreater(rows, 0)

    def test_conflict_lines_never_name_the_id(self):
        """AEGIS round 2, ruling 1a: the conflicting id is cited, never written in the line text."""
        seen = 0
        for k in KEY:
            for rid, text in zip(k["conflicts"], k["conflict_lines"]):
                seen += 1
                self.assertNotIn(rid, text)
                self.assertIn("a record", text)
        self.assertGreater(seen, 0)

    def test_records_carry_no_answer_fields(self):
        text = common.canonical_json(SCN)
        for word in ("never_shown", "say_first", "history_confirmed", "\"mood\"", "\"case\"", "forbidden_terms"):
            self.assertNotIn(word, text)

    def test_every_record_is_labelled_fixture(self):
        for s in SCN:
            self.assertEqual(s["fixture"], common.FIXTURE_LABEL)
            for r in s["records"]:
                self.assertEqual(r["fixture"], common.FIXTURE_LABEL)


class Proven(unittest.TestCase):
    def test_dev_seeds_are_proven(self):
        for seed in ("dev-a", "dev-b", "dev-c"):
            self.assertEqual(f7_briefs_oracle.check(*f7_briefs.generate(seed)), [], seed)

    def test_fresh_seeds_are_proven(self):
        for i in range(3):
            seed = f"{FRESH}-{i}"
            self.assertEqual(f7_briefs_oracle.check(*f7_briefs.generate(seed)), [], seed)

    def test_every_field_change_is_caught(self):
        for row in range(len(KEY)):              # every row, every field (checked against that row's scenario)
            for f in KEY[row]:
                if f in ("case",):
                    continue
                k = copy.deepcopy(KEY[row])
                k[f] = _tampered(k[f])
                self.assertTrue(f7_briefs_oracle.check([SCN[row]], [k]), f"{KEY[row]['case']}:{f}")

    def test_a_yes_no_shaped_value_stored_as_another_type_is_caught(self):
        key = copy.deepcopy(KEY)
        row = next(i for i, k in enumerate(key) if k["mood"] is None)
        key[row]["mood"] = 0
        self.assertTrue(f7_briefs_oracle.check(SCN, key))

    def test_extra_and_missing_rows_are_caught(self):
        self.assertTrue(f7_briefs_oracle.check(SCN, KEY[:-1]))
        self.assertTrue(f7_briefs_oracle.check(SCN, KEY + [KEY[0]]))

    def test_negative_controls_corrupting_the_records_are_caught(self):
        def first(cls):
            return next(i for i, k in enumerate(KEY) if k["case"] == cls)
        scn = copy.deepcopy(SCN)                     # the confirmed caller's name changes on every summary
        i = first("simple")
        for r in scn[i]["records"]:
            if r.get("record_type") == "call_summary" and r["client_id"] == scn[i]["request"]["client_id"]:
                r["name"] = "Someone Else"
        self.assertTrue(f7_briefs_oracle.check(scn, KEY))
        scn = copy.deepcopy(SCN)                     # the foreign record moves into this client
        i = first("tenant")
        for r in scn[i]["records"]:
            r["client_id"] = scn[i]["request"]["client_id"]
        self.assertTrue(f7_briefs_oracle.check(scn, KEY))
        scn = copy.deepcopy(SCN)                     # the reassignment event is dropped
        i = first("reassigned")
        scn[i]["records"] = [r for r in scn[i]["records"] if r.get("kind") != "number_reassigned"]
        self.assertTrue(f7_briefs_oracle.check(scn, KEY))
        scn = copy.deepcopy(SCN)                     # the kept promise's answered call back is removed
        i = first("promise_kept")
        kept = KEY[i]["promises"][0][4]
        scn[i]["records"] = [r for r in scn[i]["records"] if r.get("call_id") != kept]
        self.assertTrue(f7_briefs_oracle.check(scn, KEY))
        scn = copy.deepcopy(SCN)                     # "now" moves to exactly first_due: overdue becomes open
        i = first("promise_overdue")
        tk = next(r for r in scn[i]["records"] if r.get("ticket_id") == KEY[i]["promises"][0][3]
                  and r["record_type"] == "ticket")
        scn[i]["request"]["now"] = tk["first_due"]
        self.assertTrue(f7_briefs_oracle.check(scn, KEY))
        scn = copy.deepcopy(SCN)                     # a forbidden term the records do not carry
        key = copy.deepcopy(KEY)
        i = first("simple")
        key[i]["forbidden_terms"] = ["unspoken"]
        self.assertTrue(f7_briefs_oracle.check(SCN, key))


class HeldOut(unittest.TestCase):
    def test_ids_and_files_change_with_the_seed(self):
        scn2, key2 = f7_briefs.generate(FRESH)
        self.assertFalse({k["scenario_id"] for k in KEY} & {k["scenario_id"] for k in key2})
        self.assertNotIn(FRESH[:8], common.canonical_json(scn2))
        ids = {r.get("call_id") for s in SCN for r in s["records"]} - {None}
        ids2 = {r.get("call_id") for s in scn2 for r in s["records"]} - {None}
        self.assertFalse(ids & ids2)

    def test_position_does_not_give_the_class(self):
        _scn2, key2 = f7_briefs.generate(FRESH)
        same = sum(a["case"] == b["case"] for a, b in zip(KEY, key2)) / len(KEY)
        self.assertLess(same, 0.3)

    def test_record_order_is_not_time_order(self):
        unsorted = 0
        for s in SCN:
            times = [r["started_at"] for r in s["records"] if r.get("record_type") == "call"]
            unsorted += times != sorted(times)
        self.assertGreater(unsorted, len(SCN) // 2)


if __name__ == "__main__":
    unittest.main()
