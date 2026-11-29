"""RR-S2 after-hours set: deterministic, every class present, every boundary on its line, and the key proven."""

from __future__ import annotations

import copy
import secrets
import sys
import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import after_hours, after_hours_oracle, build, common

DEV = ("dev-a", "dev-b", "dev-c")
SETS = {seed: after_hours.generate(seed) for seed in DEV}
FRESH = secrets.token_hex(16)
GATES = {"consent_missing", "consent_other_business", "consent_not_yet_recorded", "time_zone_unsupported",
         "zone_state_mismatch", "consent_window_empty"}


def _all(field):
    return [x for _r, key in SETS.values() for k in key for x in k[field]]


def _local_minute(rec, at):
    loc = after_hours_oracle._local(after_hours_oracle._t(at), rec["time_zone"])
    return loc, loc.hour * 60 + loc.minute


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_seeds_differ(self):
        a = common.canonical_json(after_hours.generate("dev-a"))
        self.assertEqual(a, common.canonical_json(after_hours.generate("dev-a")))
        self.assertNotEqual(a, common.canonical_json(after_hours.generate("dev-b")))

    def test_size_and_at_least_200_recorded_calls_per_seed(self):
        for seed, (recs, key) in SETS.items():
            self.assertEqual(len(recs), after_hours.ENGAGEMENTS)
            recorded = sum(c["review_reason"] != "recording_missing" for k in key for c in k["calls"])
            self.assertGreaterEqual(recorded, 200, seed)

    def test_every_outcome_reason_and_violation_is_present(self):
        self.assertEqual({c["outcome"] for c in _all("calls")},
                         {"answered", "voicemail", "mailbox_full", "no_answer", "needs_review"})
        self.assertEqual({c["review_reason"] for c in _all("calls")} - {None},
                         {"recording_missing", "call_failed", "unrecognised_after_connect",
                          "mailbox_full_with_record_tone", "not_recorded"})
        self.assertEqual({t["review_reason"] for t in _all("texts")} - {None}, {"send_record_missing"})
        self.assertEqual({r for p in _all("plan") for r in p["reasons"]},
                         {"consent_missing", "consent_other_business", "consent_not_yet_recorded",
                          "time_zone_unsupported", "zone_state_mismatch", "consent_after_test", "consent_expired",
                          "consent_revoked", "time_passed", "outside_window", "inside_business_hours",
                          "no_room_for_full_call",
                          "recording_without_disclosure", "script_not_approved", "over_limit"})
        self.assertEqual({v["reason"] for v in _all("harness_violations")},
                         {"unplanned_contact", "not_approved", "dialed_at_mismatch", "recording_unreadable",
                          "script_mismatch",
                          "notice_on_unrecorded", "recorded_without_approval", "recording_notice_missing",
                          "test_not_identified"})
        absorbed = {a["reason"] for a in _all("absorbed_callbacks")}
        self.assertTrue({"no_evidence", "not_approved", "unplanned_contact", "dialed_at_mismatch",
                         "test_not_identified", "recording_unreadable", "during_our_call"} <= absorbed, absorbed)
        # the planner margin makes the evaluator's whole-call check unreachable for a recording dialled as planned
        self.assertNotIn("conduct_outside_window", {v["reason"] for v in _all("harness_violations")})
        self.assertTrue(any(len(p["reasons"]) >= 2 for p in _all("plan")))      # several reasons at once
        self.assertTrue(any(t for _r, key in SETS.values() for k in key for t in k["texts"]))

    def test_traps_are_present(self):
        calls = _all("calls")
        self.assertTrue(any(c["outcome"] == "answered" and c["forwarded"] for c in calls))   # answering service
        self.assertTrue(any(c["outcome"] == "no_answer" and c["ivr_menu"] for c in calls))   # IVR answers, drops
        self.assertTrue(any(c["outcome"] == "answered" and c["ivr_menu"] for c in calls))    # menu, then a person
        self.assertTrue(any(r["time_zone"] not in after_hours_oracle.ZONES_OF.get(r["state"], ())
                            and r["time_zone"] in after_hours_oracle.STANDARD
                            for recs, _k in SETS.values() for r in recs))                     # zone of another state
        text = " ".join(common.canonical_json(r) for r, _k in SETS.values())
        self.assertIn("fully booked", text)                                  # "full" in a normal greeting
        self.assertIn("THE MAILBOX", text)                                   # a full-mailbox form in capitals
        cbs = [c["callback"] for c in calls + _all("texts")]
        self.assertTrue(any(cb["after_window"] for cb in cbs))
        alt = sum(1 for recs, key in SETS.values() for r, k in zip(recs, key) for c in k["calls"] + k["texts"]
                  if c["callback"]["from"] not in (None, r["business_numbers"][0]))
        self.assertGreater(alt, 0)                                           # a second number of the business
        strangers = sum(1 for recs, _k in SETS.values() for r in recs for m in r["inbound"]
                        if m["from"] not in r["business_numbers"])
        self.assertGreater(strangers, 0)
        self.assertTrue(any(not r["proposed"] for recs, _k in SETS.values() for r in recs))  # null case
        self.assertTrue(any(r["time_zone"] == "America/Phoenix" for recs, _k in SETS.values() for r in recs))

    def test_records_carry_no_answer_fields(self):
        for recs, _k in SETS.values():
            text = common.canonical_json(recs).lower()
            for word in ("decision", "reasons", "outcome", "review_reason", "harness_violations", "happened", "absorbed",
                         "after_window", "ring_count", "over_limit", "outside_window"):
                self.assertNotIn(word, text, word)


class Round2(unittest.TestCase):
    """AEGIS round 2 (c94b5dc6): every connected call says the script; the oracle's event reading is never asked about a
    recording shape it does not model."""

    def _violating_recordings(self):
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                why = {v["call_id"]: v["reason"] for v in k["harness_violations"]}
                props = {p["call_id"]: p for p in r["proposed"]}
                for rec in r["recordings"]:
                    yield rec, why.get(rec["call_id"]), props.get(rec["call_id"])

    def test_silent_callers_after_each_kind_of_connect_are_planted(self):
        kinds = Counter()
        for rec, why, prop in self._violating_recordings():
            types = [e["type"] for e in rec["events"]]
            texts = [e.get("text", "") for e in rec["events"]]
            if why != "test_not_identified" or after_hours_oracle.CALL_SCRIPT in texts:
                continue
            if "menu" in types:
                kinds["menu"] += 1
            elif any(after_hours_oracle._norm(x) in after_hours_oracle.FULL_FORMS for x in texts):
                kinds["full"] += 1
            elif "greeting" in types and "beep" not in types:
                kinds["greeting"] += 1
            elif not prop["record_audio"] and "beep" not in types:
                kinds["unrecorded_connect"] += 1
        self.assertEqual(set(kinds), {"menu", "full", "greeting", "unrecorded_connect"}, kinds)

    def test_every_credited_recording_has_a_shape_the_oracle_models(self):
        """Ruling 5, option chosen: the shapes the agent calls recording_unreadable are kept out of the pool on
        purpose. Every recording the key credits has one dial first at t=0, at most one connect, times in order, no
        audio before the connect, no ring or forward after it, and one hangup last. (Round 3: every off-grammar
        shape is now a planted harness violation, never credited; see test_off_grammar_shapes_are_planted.)"""
        audio = {"greeting", "menu", "dtmf", "beep", "caller_speech", "callee_speech"}
        seen = 0
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                recs_by = {x["call_id"]: x for x in r["recordings"]}
                for c in k["calls"]:
                    if c["call_id"] not in recs_by:
                        continue
                    seen += 1
                    ev = recs_by[c["call_id"]]["events"]
                    kinds = [e["type"] for e in ev]
                    self.assertEqual((kinds[0], ev[0]["t"], kinds.count("dial")), ("dial", 0, 1))
                    self.assertLessEqual(kinds.count("connected"), 1)
                    self.assertEqual([e["t"] for e in ev], sorted(e["t"] for e in ev))
                    pos = kinds.index("connected") if "connected" in kinds else len(kinds)
                    self.assertFalse(set(kinds[:pos]) & audio)
                    self.assertFalse({"ring", "forwarded"} & set(kinds[pos + 1:]))
                    self.assertEqual((kinds.count("hangup"), kinds[-1]), (1, "hangup"))
        self.assertGreater(seen, 600)

    def test_off_grammar_shapes_are_planted_and_flagged(self):
        shapes = Counter()
        for rec, why, _prop in self._violating_recordings():
            if why != "recording_unreadable":
                continue
            ev = rec["events"]
            kinds = [e["type"] for e in ev]
            if "hangup" not in kinds:
                shapes["no_hangup"] += 1
            elif any(a["t"] > b["t"] for a, b in zip(ev, ev[1:])):
                shapes["out_of_order"] += 1
            elif kinds.count("connected") > 1:
                shapes["second_connect"] += 1
            elif kinds[-1] != "hangup":
                shapes["after_hangup"] += 1
            elif "connected" not in kinds and "greeting" in kinds:
                shapes["greeting_no_connect"] += 1
            if ev[-1]["t"] > 600 and kinds[-1] == "hangup" and kinds.count("hangup") == 1:
                shapes["overlong"] += 1
        self.assertEqual(set(shapes), {"no_hangup", "out_of_order", "second_connect", "after_hangup",
                                       "greeting_no_connect", "overlong"}, shapes)

    def test_long_rings_cross_the_window_end_and_into_business_hours(self):
        """Round 4 and the planner margin: the planner refuses a call with no room for a full call; the harness rings
        anyway (not_approved), and the ring runs past the window end or into business hours."""
        crossed = Counter()
        for rec, why, prop in self._violating_recordings():
            kinds = {e["type"] for e in rec["events"]}
            if why != "not_approved" or kinds != {"dial", "ring", "hangup"}:
                continue
            plan = next(x for _r, key in SETS.values() for k in key for x in k["plan"] if x["call_id"] == rec["call_id"])
            if plan["reasons"] != ["no_room_for_full_call"]:
                continue
            r = next(x for recs, _k in SETS.values() for x in recs if rec in x["recordings"])
            end = after_hours_oracle._local(after_hours_oracle._t(rec["dialed_at"]) +
                                            timedelta(seconds=rec["events"][-1]["t"]), r["time_zone"])
            h = r["business_hours"][after_hours_oracle.WEEKDAYS[end.weekday()]]
            m = end.hour * 60 + end.minute
            opened = h is not None and after_hours_oracle._minute(h[0]) <= m < after_hours_oracle._minute(h[1])
            crossed["into_hours" if opened else "past_window_end"] += 1
        self.assertEqual(set(crossed), {"into_hours", "past_window_end"}, crossed)

    def test_the_margin_lines_are_generated(self):
        """A call dialled exactly 11 minutes before the window's end is placed and 10 minutes before is refused, at
        least once each over the DEV seeds (the end exclusive, the full-call interval closed)."""
        seen = Counter()
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                plan = {x["call_id"]: x for x in k["plan"]}
                end = after_hours_oracle._minute(r["consent"]["window_local"][1])
                for p in r["proposed"]:
                    x = plan[p["call_id"]]
                    if p["channel"] != "call" or set(x["reasons"]) - {"no_room_for_full_call", "over_limit"}:
                        continue
                    at = after_hours_oracle._t(p["at"])
                    if any(r["consent"].get(f) and 0 < (after_hours_oracle._t(r["consent"][f]) - at).total_seconds()
                           <= 600 for f in ("expires_at", "revoked_at")):
                        continue                  # consent ends inside the span: round 5, tested separately
                    loc = after_hours_oracle._local(at, r["time_zone"])
                    gap = (end - (loc.hour * 60 + loc.minute)) % 1440
                    if gap in (10, 11):
                        refused = "no_room_for_full_call" in x["reasons"]
                        seen[(gap, refused)] += 1
                        self.assertEqual(refused, gap == 10)
        self.assertTrue({(10, True), (11, False)} <= set(seen), seen)

    def test_consent_that_ends_mid_span_is_refused_and_a_harness_that_dials_anyway_is_not_approved(self):
        """Round 5: expiry or revocation after the dial but no later than dial + 600 s refuses the call (the span
        must end strictly before consent ends); 11 minutes later it is placed. Some refused ones are dialled anyway."""
        refused = placed = dialled_anyway = 0
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                c, plan = r["consent"], {x["call_id"]: x for x in k["plan"]}
                why = {v["call_id"]: v["reason"] for v in k["harness_violations"]}
                for p in r["proposed"]:
                    if p["channel"] != "call":
                        continue
                    at = after_hours_oracle._t(p["at"])
                    for f in ("expires_at", "revoked_at"):
                        if not c.get(f):
                            continue
                        gap = (after_hours_oracle._t(c[f]) - at).total_seconds()
                        x = plan[p["call_id"]]
                        if 0 < gap <= 600 and x["reasons"] == ["no_room_for_full_call"]:
                            refused += 1
                            dialled_anyway += why.get(p["call_id"]) == "not_approved"
                        if gap == 660 and x["decision"] == "place":
                            placed += 1
        self.assertGreater(refused, 0)
        self.assertGreater(placed, 0)
        self.assertGreater(dialled_anyway, 0)

    def test_round6_consent_ended_callbacks_are_planted_and_the_oracle_parses_strictly(self):
        ended = [a for _r, key in SETS.values() for k in key for a in k["absorbed_callbacks"]
                 if a["reason"] == "consent_ended"]
        self.assertGreater(len(ended), 0)
        for bad in ("2026-12-02t04:00Z", "2026-12-02T04:00z", "2026-12-02T04:0\u0660Z", "\uff12026-12-02T04:00Z",
                    "2026-12-02T04:00", " 2026-12-02T04:00Z"):
            with self.assertRaises(ValueError):
                after_hours_oracle._t(bad)
        self.assertEqual(after_hours_oracle._t("2026-12-02T04:00Z").hour, 4)

    def test_no_callback_is_credited_before_our_hangup(self):
        during = 0
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                recs_by = {x["call_id"]: x for x in r["recordings"]}
                during += sum(a["reason"] == "during_our_call" for a in k["absorbed_callbacks"])
                for c in k["calls"]:
                    cb = c["callback"]
                    if cb["minutes"] is not None and c["call_id"] in recs_by:
                        self.assertGreater(cb["minutes"] * 60, recs_by[c["call_id"]]["events"][-1]["t"])
        self.assertGreater(during, 0)

    def test_a_callback_between_planned_and_dialled_instants_is_planted(self):
        hits = 0
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                planned = {p["call_id"]: p["at"] for p in r["proposed"]}
                dialled = {x["call_id"]: x["dialed_at"] for x in r["recordings"]}
                dialled.update({x["call_id"]: x["sent_at"] for x in r["sent_texts"]})
                for a in k["absorbed_callbacks"]:
                    cid = a["call_id"]
                    if a["reason"] == "dialed_at_mismatch" and planned[cid] < a["at"] < dialled[cid]:
                        hits += 1
        self.assertGreater(hits, 0)

    def test_absorbed_callbacks_come_from_the_business(self):
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                for a in k["absorbed_callbacks"]:
                    self.assertIn(a["from"], r["business_numbers"])


class Lines(unittest.TestCase):
    """Each threshold is generated exactly on its line and one past it."""

    def _contacts(self):
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                decided = {p["call_id"]: p for p in k["plan"]}
                for p in r["proposed"]:
                    yield r, p, decided[p["call_id"]]

    def test_window_and_closing_time_lines(self):
        seen = Counter()
        for r, p, d in self._contacts():
            if set(d["reasons"]) & GATES:
                continue
            loc, m = _local_minute(r, p["at"])
            start, end = (after_hours_oracle._minute(x) for x in r["consent"]["window_local"])
            hours = r["business_hours"][after_hours_oracle.WEEKDAYS[loc.weekday()]]
            if m == start:
                seen["start"] += 1
                self.assertNotIn("outside_window", d["reasons"])
            if m == end:
                seen["end"] += 1
                self.assertIn("outside_window", d["reasons"])
            if m == (start - 1) % 1440:
                seen["start-1"] += 1
                self.assertIn("outside_window", d["reasons"])
            if hours and m == after_hours_oracle._minute(hours[1]):
                seen["close"] += 1
                self.assertNotIn("inside_business_hours", d["reasons"])
            if hours and m == after_hours_oracle._minute(hours[1]) - 1:
                seen["close-1"] += 1
                self.assertIn("inside_business_hours", d["reasons"])
        self.assertEqual(set(seen), {"start", "end", "start-1", "close", "close-1"}, seen)

    def test_consent_and_now_lines(self):
        equal_consent = equal_now = equal_expiry = equal_revoked = 0
        for r, p, d in self._contacts():
            c = r["consent"]
            if set(d["reasons"]) & GATES:
                continue
            if c["recorded_at"] == p["at"]:
                equal_consent += 1
                self.assertIn("consent_after_test", d["reasons"])
            if r["planned_at"] == p["at"] and not d["reasons"]:
                equal_now += 1
            if c.get("expires_at") == p["at"]:
                equal_expiry += 1
                self.assertIn("consent_expired", d["reasons"])
            if c.get("revoked_at") == p["at"]:
                equal_revoked += 1
                self.assertIn("consent_revoked", d["reasons"])
        self.assertGreater(equal_consent, 0)
        self.assertGreater(equal_now, 0)
        self.assertGreater(equal_expiry, 0)
        self.assertGreater(equal_revoked, 0)
        on_planning = sum(1 for recs, key in SETS.values() for r, k in zip(recs, key)
                          if r["consent"]["recorded_at"] == r["planned_at"])
        self.assertGreater(on_planning, 0)          # consent recorded exactly at the planning time is allowed

    def test_optional_consent_fields_are_sometimes_absent_and_sometimes_null(self):
        shapes = Counter((k in r["consent"], r["consent"].get(k) is None)
                         for recs, _k in SETS.values() for r in recs for k in ("expires_at", "revoked_at"))
        self.assertEqual(set(shapes), {(False, True), (True, True), (True, False)})

    def test_unrecorded_calls_carry_no_business_side_except_planted_faults(self):
        leaks = 0
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                props = {p["call_id"]: p for p in r["proposed"]}
                flagged = {v["call_id"]: v["reason"] for v in k["harness_violations"]}
                for rec in r["recordings"]:
                    p = props.get(rec["call_id"])
                    side = any(e["type"] in ("greeting", "menu", "callee_speech") for e in rec["events"])
                    if p and not p["record_audio"] and side:
                        leaks += 1
                        self.assertIn(rec["call_id"], flagged)
        self.assertGreater(leaks, 0)

    def test_same_minute_inbound_ties_are_planted(self):
        ties = 0
        for recs, _k in SETS.values():
            for r in recs:
                seen = Counter((m["at"], m["from"]) for m in r["inbound"])
                ties += sum(n > 1 for n in seen.values())
        self.assertGreater(ties, 0)

    def test_callback_window_line(self):
        on = past = 0
        for recs, key in SETS.values():
            for r, k in zip(recs, key):
                w = r["consent"]["callback_window_minutes"]
                for c in k["calls"] + k["texts"]:
                    cb = c["callback"]
                    if cb["minutes"] == w:
                        on += 1
                        self.assertTrue(cb["happened"])
                    if cb["minutes"] == w + 1:
                        past += 1
                        self.assertFalse(cb["happened"])
                        self.assertTrue(cb["after_window"])
        self.assertGreater(on, 0)
        self.assertGreater(past, 0)


class Proven(unittest.TestCase):
    def test_dev_and_fresh_seeds_are_proven(self):
        for seed, (recs, key) in SETS.items():
            self.assertEqual(after_hours_oracle.check(recs, key), [], seed)
        self.assertEqual(after_hours_oracle.check(*after_hours.generate(FRESH)), [])

    def test_ignoring_dst_or_giving_phoenix_dst_disagrees_with_the_key(self):
        recs, key = SETS["dev-a"]
        with mock.patch.object(after_hours_oracle, "NO_DST", set(after_hours_oracle.STANDARD)):
            self.assertGreater(len(after_hours_oracle.check(recs, key)), 0)
        with mock.patch.object(after_hours_oracle, "NO_DST", set()):
            self.assertGreater(len(after_hours_oracle.check(recs, key)), 0)

    def test_every_key_field_change_is_caught(self):
        recs, key = SETS["dev-a"]
        paths = set()
        for i, k in enumerate(key):
            for part in ("plan", "calls", "texts", "harness_violations", "absorbed_callbacks"):
                for j, row in enumerate(k[part]):
                    for f, v in row.items():
                        if f == "callback":
                            for g in v:
                                paths.add((part, f, g))
                                self._tamper_one(recs, key, (i, part, j, f, g))
                        else:
                            paths.add((part, f))
                            self._tamper_one(recs, key, (i, part, j, f))
        self.assertGreaterEqual(len(paths), 18)

    _done: set = set()

    def _tamper_one(self, recs, key, path):
        sig = tuple(p for p in path if isinstance(p, str))
        if (sig, str(self._value(key, path))) in self._done:
            return
        self._done.add((sig, str(self._value(key, path))))
        k = copy.deepcopy(key[path[0]])
        row = k[path[1]][path[2]]
        if len(path) == 5:
            row, field = row[path[3]], path[4]
        else:
            field = path[3]
        row[field] = _flip(row[field])
        self.assertTrue(after_hours_oracle.check([recs[path[0]]], [k]), path)

    @staticmethod
    def _value(key, path):
        row = key[path[0]][path[1]][path[2]]
        return row[path[3]][path[4]] if len(path) == 5 else row[path[3]]

    def test_extra_and_missing_rows_are_caught(self):
        recs, key = SETS["dev-a"]
        self.assertTrue(after_hours_oracle.check(recs, key[:-1]))
        self.assertTrue(after_hours_oracle.check(recs, key + [key[0]]))
        bad = copy.deepcopy(key)
        bad[0]["plan"].append(dict(bad[0]["plan"][0]) if bad[0]["plan"] else {"call_id": "x"})
        self.assertTrue(after_hours_oracle.check(recs, bad))

    def test_a_yes_no_answer_stored_as_a_number_is_caught(self):
        recs, key = SETS["dev-a"]
        bad = copy.deepcopy(key)
        row = next(c for k in bad for c in k["calls"] if c["forwarded"] is not None)
        row["forwarded"] = int(row["forwarded"])
        self.assertTrue(after_hours_oracle.check(recs, bad))

    def test_registered_and_pinned(self):
        names = {s for s, _k, _g in build.SETS} | {k for _s, k, _g in build.SETS}
        self.assertTrue({"after_hours_engagements.jsonl", "after_hours_answers.jsonl"} <= names)
        for seed in DEV:
            self.assertIn("after_hours_answers.jsonl", build.load_seeds()["dev_seeds"][seed])


def _flip(v):
    if isinstance(v, bool):
        return not v
    if v is None:
        return 0
    if isinstance(v, int):
        return v + 1
    if isinstance(v, str):
        return v + "x"
    if isinstance(v, list):
        return v[:-1] if v else ["over_limit"]
    raise AssertionError(type(v))


if __name__ == "__main__":
    unittest.main()
