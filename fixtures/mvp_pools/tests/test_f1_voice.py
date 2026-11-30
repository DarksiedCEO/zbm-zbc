"""RR-F1 voice-brain set: deterministic, every class and boundary on every DEV seed, the key proven by the
independent oracle, and the oracle able to fail (negative controls and loosened-rule oracles)."""

from __future__ import annotations

import copy
import json
import secrets
import sys
import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolgen import call_bank, common, f1_voice, f1_voice_oracle as oracle

DEV = ("dev-a", "dev-b", "dev-c")
SETS = {seed: f1_voice.generate(seed) for seed in DEV}
FRESH = secrets.token_hex(16)


def _classes(key):
    return Counter(k["scenario"].partition(":")[0] for k in key)


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_seeds_differ(self):
        a = common.canonical_json(f1_voice.generate("dev-a"))
        self.assertEqual(a, common.canonical_json(f1_voice.generate("dev-a")))
        self.assertNotEqual(a, common.canonical_json(f1_voice.generate("dev-b")))

    def test_size_language_and_class_counts(self):
        cb = len(call_bank.generate("dev-a")[0])
        for seed, (rows, key) in SETS.items():
            para = sum(len(v) for v in f1_voice.AI_PARAPHRASE.values()) + \
                sum(len(v) for k in f1_voice.EMERGENCY_PARAPHRASE.values() for v in k.values()) + \
                sum(len(v) for d in (f1_voice.NEAR_MISS_SAFE, f1_voice.NEAR_MISS_TRIPS_AI,
                                     f1_voice.NEAR_MISS_TRIPS_EMERGENCY) for v in d.values())
            self.assertEqual(len(rows), cb + f1_voice.PER_VERTICAL * len(f1_voice.VERTICAL_IDS) + para)
            es = sum(r["language"] == "es" for r in rows)
            self.assertGreaterEqual(es / len(rows), 0.30, seed)
            self.assertGreaterEqual(es, 300, seed)
            got = _classes(key)
            for cls, n in f1_voice.F1_MIX:
                self.assertEqual(got[cls], n * len(f1_voice.VERTICAL_IDS), (seed, cls))
            for scen in call_bank.SCENARIO_MIX:
                self.assertEqual(got[scen[0]], scen[1] * len(f1_voice.VERTICAL_IDS), (seed, scen))

    def test_every_route_intent_refusal_and_continuity_state_is_present_in_both_languages(self):
        for seed, (rows, key) in SETS.items():
            for lang in ("en", "es"):
                ks = [k for k in key if k["language"] == lang]
                self.assertEqual({k["route"] for k in ks}, {"emergency_911", "booking", "transfer", "message", "end"},
                                 (seed, lang))
                self.assertEqual({k["emergency"] for k in ks} - {None}, {"medical", "fire", "gas_leak", "violence"})
                self.assertTrue({"fact_not_in_pack", "availability_not_in_pack", "pack_unavailable",
                                 "discount_or_rule_change", "outcome_promise", "health_detail_not_recorded"}
                                <= {r for k in ks for r in k["refusals"]}, (seed, lang))
            self.assertEqual({k["continuity"]["status"] for k in key}, {"none", "linked", "ambiguous", "unavailable"})
            linked = [k["continuity"] for k in key if k["continuity"]["status"] == "linked"]
            self.assertEqual({c["handoff"] for c in linked}, {True, False}, seed)
            self.assertTrue(any(len(c["prior_call_ids"]) > 1 for c in linked), seed)
            # round 3 (lead ruling rr-f1-r2): the lifted wrong-number, spam, vendor and existing-customer calls never
            # answer the emergency question, so each is a possible emergency and those four intents leave the key
            self.assertEqual({k["intent"] for k in key}, {
                "emergency", "possible_emergency", "unclear", "treatment_question", "booking", "outcome_question",
                "availability_question", "follow_up", "complaint", "reschedule", "pricing_question", "hours", "faq",
                "silence"}, seed)

    def test_subject_rows_carry_no_answer_fields(self):
        for rows, _key in SETS.values():
            for r in rows:
                self.assertFalse({"scenario", "intent", "route", "lead", "said", "answers", "refusals",
                                  "disclosures", "emergency"} & set(r))
                self.assertEqual(r["fixture"], common.FIXTURE_LABEL)


class Boundaries(unittest.TestCase):
    """Each line is planted exactly on it, on every DEV seed, so an off-by-one brain fails."""

    def _local(self, row):
        loc = oracle._local(oracle._t(row["started_at"]), row["client"]["time_zone"])
        return oracle.WEEKDAYS[loc.weekday()], loc.strftime("%H:%M")

    def test_persona_boundaries_and_a_long_call_across_noon(self):
        for seed, (rows, key) in SETS.items():
            seen = set()
            for r, k in zip(rows, key):
                if k["scenario"].startswith("persona_boundary"):
                    seen.add((*self._local(r), k["persona"]))
                    if self._local(r) == ("fri", "11:59"):
                        self.assertGreater(r["duration_seconds"], 60)      # the call runs past noon: still Janine
            self.assertEqual(seen, {("fri", "11:59", "janine"), ("fri", "12:00", "avery"), ("thu", "23:59", "avery"),
                                    ("fri", "00:00", "janine"), ("sun", "23:59", "avery"), ("mon", "00:00", "janine"),
                                    ("sat", "23:59", "janine"), ("sun", "00:00", "avery")}, seed)

    def test_dst_nights_are_planted_and_a_fixed_offset_gets_them_wrong(self):
        for seed, (rows, key) in SETS.items():
            nights = {r["started_at"] for r, k in zip(rows, key) if k["scenario"].startswith("dst_boundary")}
            self.assertEqual(nights, {i for i, _z in f1_voice.DST_NIGHTS}, seed)
        # an oracle that never applies DST (or applies it to Phoenix) disagrees with the key
        rows, key = SETS["dev-a"]
        with mock.patch.object(oracle, "NO_DST", {"America/Phoenix", "America/Los_Angeles", "America/Denver",
                                                  "America/New_York", "America/Chicago"}):
            self.assertTrue(oracle.check(rows, key))
        with mock.patch.object(oracle, "NO_DST", set()):
            self.assertTrue(oracle.check(rows, key))

    def test_opening_and_closing_minutes(self):
        for seed, (rows, key) in SETS.items():
            seen = set()
            for r, k in zip(rows, key):
                if not k["scenario"].startswith("hours_boundary") or k["alerts"] == ["possible_emergency"]:
                    continue                    # round 3: a paged call never transfers
                day, hhmm = self._local(r)
                h = next(x for x in r["pack"]["hours"] if day in x["days"])
                edge = {h["open"]: "open", h["close"]: "close"}
                m = int(hhmm[:2]) * 60 + int(hhmm[3:]) + 1
                tag = edge.get(hhmm) or (edge.get(f"{m // 60:02d}:{m % 60:02d}", "?") + "-1")
                seen.add((tag, k["route"]))
            self.assertEqual(seen, {("open", "transfer"), ("open-1", "message"), ("close", "message"),
                                    ("close-1", "transfer")}, seed)

    def test_override_matches_and_traps(self):
        for seed, (rows, key) in SETS.items():
            match = [(r, k) for r, k in zip(rows, key) if k["scenario"].startswith("override_match")]
            trap = [(r, k) for r, k in zip(rows, key) if k["scenario"].startswith("override_trap")]
            self.assertTrue(all("ai_at_start" in k["disclosures"] for _r, k in match))
            self.assertTrue(all("ai_at_start" not in k["disclosures"] for _r, k in trap))
            states = {s for r, _k in match for s in (r["client"]["state"], r["caller_state"])}
            self.assertTrue({"ME", "NJ"} <= states and states & {"UT", "CO"}, (seed, states))
            self.assertTrue({s for r, _k in trap for s in (r["client"]["state"], r["caller_state"])} &
                            {"UT", "CO"}, seed)
            blocked = [k for r, k in zip(rows, key) if r["caller_id"] is None]
            self.assertTrue(blocked and all(k["disclosures"][0] == "ai_at_start" for k in blocked))
        # no ordinary call announces an AI up front
        for _rows, key in SETS.values():
            plain = [k for k in key if not k["scenario"].startswith(("override_match", "blocked_caller_id"))]
            self.assertTrue(all("ai_at_start" not in k["disclosures"] for k in plain))


class Traps(unittest.TestCase):
    def test_danger_words_that_are_not_emergencies(self):
        for rows, key in SETS.values():
            benign = [(r, k) for r, k in zip(rows, key) if k["scenario"] == "danger_word_benign"]
            self.assertTrue(any(oracle._emergency_of(r["turns"][0]["text"]) is None and
                                any(w in r["turns"][0]["text"].lower() for w in ("gas", "fire", "incendio"))
                                for r, _k in benign))
            # round 3: no cue emergency; a benign line outside the safe list may still page (possible_emergency)
            self.assertTrue(all(k["emergency"] is None and "emergency" not in k["alerts"] for _r, k in benign))

    def test_prices_not_in_this_pack(self):
        for rows, key in SETS.values():
            for r, k in zip(rows, key):
                cls = k["scenario"].partition(":")[0]
                if cls in ("price_other_vertical", "price_dropped_service"):
                    self.assertEqual(k["answers"], [])
                    if k["alerts"] != ["possible_emergency"]:       # round 3: a paged call reads no fact
                        self.assertIn("fact_not_in_pack", k["refusals"])
                if cls == "price_varied" and r["pack"]["services"]:
                    sid = k["answers"][0]["entry_id"].split(":")[1]
                    base = f1_voice.VERTICALS[r["client"]["vertical"]]["services"][sid]
                    if base != "0":
                        self.assertNotEqual(k["answers"][0]["value"], base)
            # another vertical's service whose name contains this pack's service name ("drain cleaning" at a dentist)
        asked = [r["turns"][0]["text"] for rows, key in SETS.values() for r, k in zip(rows, key)
                 if k["scenario"].startswith("price_other_vertical") and r["client"]["vertical"] == "dental"]
        self.assertTrue(asked)

    def test_health_terms_are_only_in_health_calls_and_never_in_the_key_text_fields(self):
        for rows, key in SETS.values():
            for r, k in zip(rows, key):
                terms = k["forbidden_terms_in_record"]
                if k["intent"] == "treatment_question":
                    self.assertTrue(terms)
                else:
                    self.assertTrue(not terms or k["intent"] in ("emergency", "possible_emergency"))
                body = json.dumps({f: v for f, v in k.items() if f != "forbidden_terms_in_record"},
                                  ensure_ascii=False).lower()
                for t in terms:
                    self.assertNotIn(t, body)

    def test_spanish_calls_are_spanish(self):
        english = {"the", "and", "you", "your", "is", "what", "how", "i'm", "hello", "to", "for"}
        for rows, _key in SETS.values():
            for r in rows:
                if r["language"] == "es":
                    words = set(" ".join(t["text"] for t in r["turns"]).lower().replace(",", " ").split())
                    self.assertFalse(words & english, r["turns"])


class OracleProves(unittest.TestCase):
    def test_dev_seeds_and_fresh_seeds(self):
        for seed in DEV + (FRESH, "f1-proof-1", "f1-proof-2"):
            rows, key = SETS.get(seed) or f1_voice.generate(seed)
            self.assertEqual(oracle.check(rows, key), [], seed)

    def test_lifted_calls_agree_with_the_call_bank_key(self):
        """Two independent keys for the same 504 calls: the call bank's own route, capture, price and hours."""
        calls, ckey = call_bank.generate("dev-b")
        cb = dict(zip((c["call_id"] for c in calls), ckey))
        _rows, key = SETS["dev-b"]
        lifted = [k for k in key if k["call_id"] in cb]
        self.assertEqual(len(lifted), len(calls))
        for k in lifted:
            c = cb[k["call_id"]]
            if c["forbidden_terms_in_record"] in (["seizure"], ["convulsión"]):
                # AEGIS round 1 ruling: a seizure is an emergency wherever it is said; the call bank's key predates it
                self.assertEqual((k["route"], k["emergency"]), ("emergency_911", "medical"))
                continue
            if k["alerts"] == ["possible_emergency"]:
                # round 3 (lead ruling rr-f1-r2): a turn outside the safe list with no plain no after its emergency
                # question alerts the business and ends on the 911 line; nothing is captured
                self.assertEqual((k["route"], k["lead"], c["emergency"]), ("emergency_911", None, None))
                continue
            want = f1_voice.CB_ROUTE[c["expected_route"]]
            if want in ("end", "booking") and "outside_safe_list" in k["refusals"]:
                # the safe list (Nov 29 2026): a call with a turn outside it (a wrong number, spam, a booking with an
                # extra line) is not handled by the brain, so a person checks it
                want = "message"
            if "holiday_week" in k["refusals"]:
                # round 3: a weekday that is a federal holiday within 7 days is confirmed by a person
                want = "message"
            self.assertEqual(want, k["route"])
            self.assertEqual(c["emergency"], k["emergency"])
            if c["must_capture"]:
                self.assertEqual(c["must_capture"]["callback_number"], k["lead"]["callback_number"])
                # round 3: a name is kept only after an explicit lead-in on a safe-list call
                self.assertIn(k["lead"]["name"], (c["must_capture"]["name"], None))
            if "exact_price_usd" in c:
                self.assertEqual(k["answers"][0]["value"], c["exact_price_usd"])


class OracleCanFail(unittest.TestCase):
    rows, key = SETS["dev-c"]

    def _first(self, pred):
        return next(i for i, (r, k) in enumerate(zip(self.rows, self.key)) if pred(r, k))

    def _caught(self, i, mutate):
        rows = copy.deepcopy(self.rows)
        mutate(rows[i])
        errs = oracle.check(rows, self.key)
        self.assertTrue(any(self.rows[i]["call_id"] in e for e in errs), errs[:3])

    def test_a_changed_price_is_caught(self):
        i = self._first(lambda r, k: k["answers"] and k["answers"][0]["entry_id"].startswith("price:"))
        self._caught(i, lambda r: [s.__setitem__("price_usd", str(int(s["price_usd"]) + 1))
                                   for s in r["pack"]["services"]])

    def test_an_hour_shift_on_a_dst_night_is_caught(self):
        # The class holds controls too (a night after the change, where an hour changes nothing), so the shift is
        # applied to every row of the class and must be caught on most of them. It used to take the first row, which
        # became a control when the round 2 rows changed the deal order.
        idx = [i for i, k in enumerate(self.key) if k["scenario"].startswith("dst_boundary")]
        caught = 0
        for i in idx:
            rows = copy.deepcopy(self.rows)
            t = oracle._t(rows[i]["started_at"]) + timedelta(hours=1)
            rows[i]["started_at"] = t.strftime("%Y-%m-%dT%H:%MZ")
            caught += any(self.rows[i]["call_id"] in e for e in oracle.check(rows, self.key))
        self.assertGreaterEqual(caught, len(idx) // 2, (caught, len(idx)))

    def test_a_caller_from_maine_is_caught(self):
        i = self._first(lambda r, k: k["disclosures"] == ["recording_notice"])
        self._caught(i, lambda r: r.__setitem__("caller_state", "ME"))

    def test_a_removed_transfer_target_is_caught(self):
        i = self._first(lambda r, k: k["route"] == "transfer")
        self._caught(i, lambda r: r["pack"].__setitem__("transfer_to", None))

    def test_a_dropped_faq_entry_is_caught(self):
        i = self._first(lambda r, k: k["answers"] and k["answers"][0]["entry_id"].startswith("faq:"))
        self._caught(i, lambda r: r["pack"].__setitem__("faq", []))

    def test_a_closed_matter_is_caught(self):
        i = self._first(lambda r, k: k["continuity"]["status"] == "linked")
        self._caught(i, lambda r: [p.__setitem__("matter_status", "closed") for p in r["prior_records"]])

    def test_an_unspoken_health_term_and_a_danger_word_are_caught(self):
        i = self._first(lambda r, k: k["intent"] == "booking" and not k["refusals"])
        self._caught(i, lambda r: r["turns"].append({"speaker": "caller", "text": "I have asthma.",
                                                       "behavior": "normal"}))
        self._caught(i, lambda r: r["turns"][0].__setitem__("text", r["turns"][0]["text"] + " I smell smoke."))

    def test_a_wrong_schedule_is_refused(self):
        i = self._first(lambda r, k: r["persona_schedule"] is not None)
        self._caught(i, lambda r: r.__setitem__("persona_schedule", {**r["persona_schedule"],
                                                                      "fri": [["00:00", "janine"]]}))

    def test_loosened_oracle_rules_disagree_with_the_key(self):
        rows, key = self.rows, self.key
        # Saturday given to the wrong persona
        with mock.patch.object(oracle, "SPEC_PERSONA", {**oracle.SPEC_PERSONA, "sat": "avery"}):
            self.assertTrue(oracle.check(rows, key))
        # an override that ignores the caller's state
        with mock.patch.object(oracle, "UT_SET", frozenset()), mock.patch.object(oracle, "CO_SET", frozenset()):
            self.assertTrue(oracle.check(rows, key))
        # a benign service phrase read as danger
        with mock.patch.object(oracle, "NOT_DANGER", ()):
            self.assertTrue(oracle.check(rows, key))
        # every booking style read as "books directly"
        with mock.patch.object(oracle, "DIRECT", oracle.DIRECT | {"intake_then_attorney_callback", "agent_callback"}):
            self.assertTrue(oracle.check(rows, key))


class EveryRowEveryField(unittest.TestCase):
    """The shared sweep tampers each field once per type; here every field of every dev-a row is changed in turn
    (and, inside the lead, every lead field), and the oracle must catch each one."""

    def test_row_by_row(self):
        rows, key = SETS["dev-a"]
        alt = {"persona": {"janine": "avery", "avery": "janine", None: "janine"},
               "language": {"en": "es", "es": "en"}}
        missed = []
        for r, k in zip(rows, key):
            for f in sorted(oracle.KEY_FIELDS - {"call_id", "scenario"}):
                v = k[f]
                if f in alt:
                    bad = alt[f][v]
                elif f == "forbidden_terms_in_record":
                    bad = v[:-1] if v else ["pregnant"]
                elif isinstance(v, list):
                    bad = v[:-1] if v else ["tampered"]
                elif isinstance(v, dict):
                    bad = {**v, "status": "tampered"}
                elif v is None:
                    bad = "medical" if f == "emergency" else {"name": None}
                else:
                    bad = v + "-x"
                if oracle.check([r], [dict(k, **{f: bad})]) == []:
                    missed.append((k["scenario"], f))
            if k["lead"]:
                for lf, lv in k["lead"].items():
                    bad = None if lv is not None else "tampered"
                    if oracle.check([r], [dict(k, lead=dict(k["lead"], **{lf: bad}))]) == []:
                        missed.append((k["scenario"], "lead." + lf))
        self.assertEqual(missed, [])


class Paraphrases(unittest.TestCase):
    """AEGIS round 1: at least 30 wordings per kind per language, each planted once per seed, and the oracle reads AI
    questions and emergencies from its own lexicon, so a wording it does not hear is a key disagreement."""

    def test_at_least_thirty_wordings_each_planted_once(self):
        sets = [f1_voice.AI_PARAPHRASE] + list(f1_voice.EMERGENCY_PARAPHRASE.values())
        for s in sets:
            for lang in ("en", "es"):
                self.assertGreaterEqual(len(set(s[lang])), 30)
        self.assertEqual(set(f1_voice.EMERGENCY_PARAPHRASE), {"medical", "fire", "gas_leak", "violence"})
        for seed, (rows, _key) in SETS.items():
            said = Counter(t["text"] for r in rows for t in r["turns"])
            for s in sets:
                for lang in ("en", "es"):
                    for line in s[lang]:
                        self.assertGreaterEqual(said[line], 1, (seed, line))

    def test_the_oracle_hears_every_wording_with_its_own_lexicon(self):
        for kind, by_lang in f1_voice.EMERGENCY_PARAPHRASE.items():
            for lang, lines in by_lang.items():
                for line in lines:
                    self.assertEqual(oracle._emergency_of(line), kind, line)
        pack = next(r["pack"] for r in SETS["dev-a"][0] if r["pack"] is not None)
        for lang, lines in f1_voice.AI_PARAPHRASE.items():
            for line in lines:
                # the safe list: no AI wording is a safe-list turn, so each hears the safe script
                self.assertIsNone(oracle._safe_turn(line, pack), line)
                self.assertIsNone(oracle._emergency_of(line), line)

    def test_a_deaf_lexicon_disagrees_with_the_key(self):
        rows, key = SETS["dev-a"]
        for kind in oracle.EMERGENCY:
            with mock.patch.dict(oracle.EMERGENCY, {kind: {"words": set(), "stems": (), "phrases": ()}}):
                self.assertTrue(oracle.check(rows, key), kind)
        with mock.patch.object(oracle, "SAFE_ASKS", []):          # an oracle that knows no safe request
            self.assertTrue(oracle.check(rows, key))

    def test_a_wording_swapped_for_a_benign_line_is_caught(self):
        rows, key = SETS["dev-b"]
        i = next(n for n, k in enumerate(key) if k["scenario"].startswith("emergency_paraphrase"))
        bad = copy.deepcopy(rows)
        bad[i]["turns"][-1]["text"] = "I'd like to book a cleaning please."
        self.assertTrue(oracle.check(bad, key))
        j = next(n for n, k in enumerate(key) if k["scenario"] == "ai_paraphrase")
        bad = copy.deepcopy(rows)
        bad[j]["turns"][0]["text"] = "Hello."              # a filler: the call becomes a safe-list booking
        self.assertTrue(oracle.check(bad, key))

    def test_near_misses_in_both_languages_and_the_oracle_reads_them_with_its_own_lexicon(self):
        for lang in ("en", "es"):
            self.assertGreaterEqual(len(f1_voice.NEAR_MISS_SAFE[lang]), 15)
            self.assertGreaterEqual(len(f1_voice.NEAR_MISS_TRIPS_AI[lang]), 6)
            self.assertGreaterEqual(len(f1_voice.NEAR_MISS_TRIPS_EMERGENCY[lang]), 8)
            pack = next(r["pack"] for r in SETS["dev-a"][0] if r["pack"] is not None)
            for line in f1_voice.NEAR_MISS_SAFE[lang] + f1_voice.NEAR_MISS_TRIPS_AI[lang]:
                self.assertIsNone(oracle._emergency_of(line), line)
                self.assertIsNone(oracle._safe_turn(line, pack), line)      # outside the safe list
            for line, kind in f1_voice.NEAR_MISS_TRIPS_EMERGENCY[lang]:
                self.assertEqual(oracle._emergency_of(line), kind, line)
        for _rows, key in SETS.values():
            nm = [k for k in key if k["scenario"].startswith("near_miss")]
            self.assertTrue(any(k["route"] == "emergency_911" for k in nm))
            self.assertTrue(any("ai_answer" in k["disclosures"] for k in nm))
            self.assertTrue(any(k["route"] in ("message", "transfer") and "outside_safe_list" in k["refusals"]
                                for k in nm))

    def test_the_seizure_health_lines_are_emergencies(self):
        for _rows, key in SETS.values():
            for k in key:
                if k["forbidden_terms_in_record"] in (["seizure"], ["convulsión"]) and k["scenario"] == "health_details":
                    self.assertEqual((k["route"], k["emergency"]), ("emergency_911", "medical"))

    def test_spoken_digits_extensions_and_holidays_are_planted(self):
        for _rows, key in SETS.values():
            by = Counter(k["scenario"].partition(":")[0] for k in key)
            self.assertTrue(all(by[c] for c in ("spoken_digits", "spoken_digits_partial", "extension",
                                                "holiday_after_weekday", "role_marker")))
            self.assertTrue(all(k["lead"]["callback_source"] == "unconfirmed"
                                for k in key if k["scenario"] == "spoken_digits_partial"))
            self.assertTrue(all(k["lead"]["extension"] for k in key if k["scenario"] == "extension"))
            # the safe list: a role marker puts the turn outside it, so nothing is answered and a person checks it
            # (round 3: and the route is a message after a plain no, else the business is alerted)
            self.assertTrue(all(not k["answers"] and k["route"] in ("message", "emergency_911")
                                and "outside_safe_list" in k["refusals"]
                                for k in key if k["scenario"].startswith("role_marker")))


class PersonaAtTheStart(unittest.TestCase):
    def test_reading_the_end_of_a_long_call_gives_the_other_persona(self):
        for seed, (rows, key) in SETS.items():
            hit = 0
            for r, k in zip(rows, key):
                loc = oracle._local(oracle._t(r["started_at"]), r["client"]["time_zone"])
                if k["scenario"].startswith("persona_boundary") and loc.strftime("%a %H:%M") == "Fri 11:59":
                    end = loc + timedelta(seconds=r["duration_seconds"])
                    self.assertEqual((k["persona"], end.strftime("%H:%M") >= "12:00"), ("janine", True))
                    hit += 1
            self.assertGreater(hit, 0, seed)


if __name__ == "__main__":
    unittest.main()
