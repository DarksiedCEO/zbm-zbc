"""RR-S6 DM responsiveness set: deterministic, every class and trap present, boundaries on their line, and the key
proven by the independent oracle (and caught when tampered with, or when the oracle loses a rule)."""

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

from poolgen import build, common, dm_responsiveness, dm_responsiveness_oracle as oracle

DEV = ("dev-a", "dev-b", "dev-c")
SETS = {seed: dm_responsiveness.generate(seed) for seed in DEV}
FRESH = secrets.token_hex(16)


def _results():
    return [x for _r, key in SETS.values() for k in key for x in k["results"]]


def _rows():
    for recs, key in SETS.values():
        by = {k["business_id"]: k for k in key}
        for r in recs:
            yield r, by[r["business_id"]]


class Shape(unittest.TestCase):
    def test_same_seed_same_bytes_and_seeds_differ(self):
        a = common.canonical_json(dm_responsiveness.generate("dev-a"))
        self.assertEqual(a, common.canonical_json(dm_responsiveness.generate("dev-a")))
        self.assertNotEqual(a, common.canonical_json(dm_responsiveness.generate("dev-b")))

    def test_registered_and_pinned(self):
        names = {s for s, _k, _g in build.SETS} | {k for _s, k, _g in build.SETS}
        self.assertIn("dm_responsiveness_engagements.jsonl", names)
        self.assertIn("dm_responsiveness_answers.jsonl", names)
        for seed, files in build.load_seeds()["dev_seeds"].items():
            self.assertIn("dm_responsiveness_answers.jsonl", files, seed)

    def test_size_and_enough_scored_tests_per_seed(self):
        for seed, (recs, key) in SETS.items():
            self.assertEqual(len(recs), dm_responsiveness.ENGAGEMENTS)
            self.assertGreaterEqual(sum(x["status"] == "scored" for k in key for x in k["results"]), 200, seed)

    def test_every_status_reason_gate_violation_and_finding_is_present(self):
        res = _results()
        self.assertEqual({x["status"] for x in res}, {"scored", "unmeasured", "needs_review", "void", "incomplete"})
        self.assertEqual({x["reason"] for x in res} - {None},
                         {"duplicate_record", "record_missing", "channel_mismatch", "text_mismatch", "thread_missing",
                          "thread_unreadable", "thread_text_mismatch", "outbound_missing", "duplicate_send",
                          "message_edited", "sender_not_zbm", "clock_skew_too_large", "sent_off_schedule",
                          "unlabeled_message", "unknown_sender", "label_conflict", "observation_too_short",
                          "reply_attribution_ambiguous"})
        # an on-schedule send is inside a window by the planner's margin, so this reason is unit-tested only
        self.assertNotIn("sent_outside_consent", {x["reason"] for x in res})
        self.assertEqual({x["finding"] for x in res} - {None}, {"dm_slow", "dm_auto_reply_only", "dm_never"})
        self.assertEqual({x["outcome"] for x in res} - {None}, {"human_reply", "no_human_reply"})
        gates = {g for _r, k in _rows() for g in k["plan"]["refusals"]}
        self.assertEqual(gates, {"consent_missing", "consent_other_business", "consent_not_yet_recorded",
                                 "consent_expired", "consent_revoked", "time_zone_unsupported",
                                 "no_consented_channel", "consent_windows_empty", "test_limit_reached"})
        self.assertEqual({v["reason"] for _r, k in _rows() for v in k["violations"]},
                         {"unconsented_record", "unconsented_message", "unplanned_record", "unplanned_message"})
        self.assertTrue(any(k["plan"]["capped_by_limit"] for _r, k in _rows()))
        self.assertTrue(any(k["plan"]["unplaced_no_slot"] for _r, k in _rows()))
        self.assertEqual({t["kind"] for _r, k in _rows() for t in k["plan"]["tests"]},
                         {"business_hours", "after_hours"})
        self.assertEqual({t["channel"] for _r, k in _rows() for t in k["plan"]["tests"]},
                         {"instagram_dm", "facebook_message"})

    def test_traps_are_present(self):
        res = _results()
        scored = [x for x in res if x["status"] == "scored"]
        self.assertTrue(any(x["outcome"] == "human_reply" and x["auto_reply_seen"] for x in scored))  # auto, then human
        self.assertTrue(any(x["finding"] == "dm_auto_reply_only" for x in scored))                    # away only
        self.assertTrue(any(x["first_human_reply_seconds"] == 86400 and x["within_24h"] for x in scored))
        self.assertTrue(any(x["first_human_reply_seconds"] == 86401 and not x["within_24h"] for x in scored))
        self.assertTrue(any(abs(x["clock_skew_seconds"]) == 300 for x in scored))                     # skew on the line
        self.assertTrue(any(x["clock_skew_seconds"] for x in scored))
        self.assertTrue(any(x["reply_in_business_hours"] is True for x in scored))
        self.assertTrue(any(x["reply_in_business_hours"] is False for x in scored))
        langs = Counter(r["language"] for r, _k in _rows())
        self.assertGreater(langs["es"], 100)
        roles = Counter(m["role"] for r, _k in _rows() for t in r["threads"] for m in t["messages"])
        self.assertEqual(set(roles), {"zbm", "business_human", "business_auto_reply", "business_away_message",
                                      "meta_instant_reply", "meta_faq", "unlabeled"})
        self.assertTrue(any(r["consent"] is None for r, _k in _rows()))
        self.assertTrue(any(not k["plan"]["tests"] and not k["plan"]["refusals"] for _r, k in _rows()))  # no slot
        self.assertTrue(any(r["time_zone"] == "America/Phoenix" for r, _k in _rows()))

    def test_the_send_skew_and_export_lines_are_planted_on_the_line(self):
        """Each line is planted exactly on it and one second past it (read from the record, not the key)."""
        sends, skews, spans = set(), set(), set()
        for r, k in _rows():
            tests = {t["ref"]: t for t in k["plan"]["tests"]}
            threads = {t["channel"]: t for t in r["threads"]}
            for rec in r["records"]:
                t = tests.get(rec["ref"])
                th = threads.get(rec["channel"])
                if not t or not th or rec["channel"] != t["channel"]:
                    continue
                out = [m for m in th["messages"] if m["role"] == "zbm" and m["text"] == t["text"]]
                if len(out) != 1:
                    continue
                at = oracle._t(out[0]["at"])
                sends.add(int((at - oracle._t(t["at"])).total_seconds()))
                skews.add(abs(int((oracle._t(rec["sent_at"]) - at).total_seconds())))
                spans.add(int((oracle._t(th["exported_at"]) - at).total_seconds()))
        self.assertTrue({-1, 0, 900, 901} <= sends, sorted(sends)[:5])
        self.assertTrue({300, 301} <= skews)
        self.assertTrue({86399, 86400} <= spans)
        res = _results()
        self.assertTrue(any(x["reason"] == "observation_too_short" for x in res))

    def test_a_late_reply_crossing_into_the_next_test_is_credited_to_neither(self):
        """The reply lands within 15 minutes after the next test's outbound, with no reply to the earlier test before
        it: both tests are unmeasured (reply_attribution_ambiguous), never a fast reply to the later one."""
        hits = 0
        for r, k in _rows():
            res = {x["ref"]: x for x in k["results"]}
            texts = {t["text"]: t["ref"] for t in k["plan"]["tests"]}
            for th in r["threads"]:
                msgs = th["messages"]
                ours = [n for n, m in enumerate(msgs) if m["role"] == "zbm"]
                for a, b in zip(ours, ours[1:]):
                    ra, rb = texts.get(msgs[a]["text"]), texts.get(msgs[b]["text"])
                    if not ra or not rb:
                        continue
                    answered = any(m["role"] == "business_human" for m in msgs[a + 1:b])
                    tb = oracle._t(msgs[b]["at"])
                    late = [m for m in msgs[b + 1:] if m["role"] == "business_human"
                            and tb <= oracle._t(m["at"]) <= tb + timedelta(minutes=15)]
                    if late and not answered and res[ra]["reason"] == res[rb]["reason"] == \
                            "reply_attribution_ambiguous":
                        hits += 1
                    if late and not answered and res[rb]["status"] == "scored":
                        self.fail(f"{rb} credited with a reply that may answer {ra}")
        self.assertGreater(hits, 0)

    def test_the_key_never_credits_a_reply_after_consent_ends(self):
        """AEGIS round 1, ruling 1 (keyrevoke.py on inq-s6-zz9): every credited reply is strictly before expiry and
        revocation, on the DEV seeds, that seed and a fresh one."""
        seeds = dict(SETS)
        for extra in ("inq-s6-zz9", FRESH):
            seeds[extra] = dm_responsiveness.generate(extra)
        credited = 0
        for seed, (recs, key) in seeds.items():
            by = {k["business_id"]: k for k in key}
            for rec in recs:
                c = rec["consent"]
                lines = [oracle._t(c[f]) for f in ("expires_at", "revoked_at") if c and c.get(f)]
                for x in by[rec["business_id"]]["results"]:
                    if x["outcome"] != "human_reply" or not lines:
                        continue
                    credited += 1
                    reply = oracle._t(x["sent_at"]) + timedelta(seconds=x["first_human_reply_seconds"])
                    self.assertLess(reply, min(lines), (seed, rec["business_id"], x["ref"]))
            self.assertEqual(oracle.check(recs, key), [], seed)
        self.assertGreater(credited, 20)

    def test_tests_on_one_channel_are_planned_48_hours_apart(self):
        for _r, k in _rows():
            last = {}
            for t in k["plan"]["tests"]:
                if t["channel"] in last:
                    self.assertGreaterEqual(oracle._t(t["at"]) - last[t["channel"]], timedelta(hours=48, minutes=15))
                last[t["channel"]] = oracle._t(t["at"])

    def test_label_conflicts_are_planted_with_variants_and_from_the_configured_list(self):
        """A human label on an automated text: exact copies, case and spacing variants, and a configured text with
        no automated copy anywhere in the record."""
        exact = variant = configured_only = 0
        for r, k in _rows():
            auto = {m["text"] for t in r["threads"] for m in t["messages"] if m["role"] in oracle.MACHINE}
            folded = {oracle._same(x) for x in auto}
            for t in r["threads"]:
                for m in t["messages"]:
                    if m["role"] != "business_human":
                        continue
                    if m["text"] in auto:
                        exact += 1
                    elif oracle._same(m["text"]) in folded:
                        variant += 1
                    elif oracle._same(m["text"]) in {oracle._same(x) for x in r["automated_texts"]}:
                        configured_only += 1
        self.assertTrue(exact and variant and configured_only, (exact, variant, configured_only))
        self.assertTrue(any(not r["automated_texts"] for r, _k in _rows()))

    def test_dst_dates_drop_the_night_slot(self):
        """On the fall-back and spring-forward dates the 00:30-03:30 window's slot (01:52) is repeated or its send
        span reaches a skipped minute, so no test is ever planned there on those dates."""
        changes = {d for pair in dm_responsiveness.DST_DATES.values() for d in pair}
        exposed = 0
        for r, k in _rows():
            c = r["consent"]
            if not c or ["00:30", "03:30"] not in c["windows_local"] or r["time_zone"] not in oracle.STANDARD \
                    or r["time_zone"] in oracle.NO_DST:
                continue
            first = oracle._local(oracle._t(r["planned_at"]), r["time_zone"]).date()
            if any(first + timedelta(days=d) in changes for d in range(r["request"]["horizon_days"])):
                exposed += 1
            for t in k["plan"]["tests"]:
                self.assertFalse(t["local_time"][:10] in {d.isoformat() for d in changes}
                                 and "01:00" <= t["local_time"][11:] < "03:00", t)
        self.assertGreater(exposed, 10)

    def test_records_carry_no_answer_fields(self):
        for recs, _k in SETS.values():
            text = common.canonical_json(recs).lower()
            for word in ("status", "reason", "outcome", "finding", "refusals", "within_24h", "dm_slow", "dm_never",
                         "scored", "unmeasured", "needs_review", "violation", "capped_by_limit", "send_by"):
                self.assertNotIn(word, text, word)

    def test_every_record_is_labelled_fixture(self):
        for recs, _k in SETS.values():
            self.assertTrue(all(r["fixture"] == common.FIXTURE_LABEL for r in recs))


class Proof(unittest.TestCase):
    def test_the_oracle_proves_the_key_on_dev_and_fresh_seeds(self):
        for seed in DEV + (FRESH,):
            recs, key = SETS.get(seed) or dm_responsiveness.generate(seed)
            with self.subTest(seed=seed):
                self.assertEqual(oracle.check(recs, key), [])

    def test_every_key_field_change_and_row_change_is_caught(self):
        recs, key = SETS["dev-a"]
        seen = set()

        def walk(obj, path):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    yield from walk(v, path + (k,))
            elif isinstance(obj, list) and obj and isinstance(obj[0], dict):
                yield from walk(obj[0], path + (0,))
            else:
                yield path, obj

        for i, row in enumerate(key):
            for path, value in walk(row, ()):
                sig = (tuple(p if isinstance(p, str) else "#" for p in path), type(value).__name__)
                if sig in seen:
                    continue
                seen.add(sig)
                bad = copy.deepcopy(key)
                target = bad[i]
                for p in path[:-1]:
                    target = target[p]
                v = target[path[-1]]
                target[path[-1]] = (not v if isinstance(v, bool) else v + 1 if isinstance(v, int) else
                                    v + "-x" if isinstance(v, str) else (v[:-1] if v else ["x"]) if isinstance(v, list)
                                    else "x")
                with self.subTest(path=path):
                    self.assertTrue(oracle.check(recs, bad), path)
        self.assertGreater(len(seen), 25)
        self.assertTrue(oracle.check(recs, key + [copy.deepcopy(key[0])]))
        self.assertTrue(oracle.check(recs, key[1:]))

    def test_a_yes_no_answer_stored_as_a_number_is_caught(self):
        recs, key = SETS["dev-a"]
        i, j = next((i, j) for i, k in enumerate(key) for j, x in enumerate(k["results"])
                    if x["status"] == "scored")
        bad = copy.deepcopy(key)
        bad[i]["results"][j]["within_24h"] = int(bad[i]["results"][j]["within_24h"])
        self.assertTrue(oracle.check(recs, bad))

    def _mutant_disagrees(self, target, replacement):
        recs, key = SETS["dev-a"]
        with mock.patch.object(oracle, target, replacement):
            return bool(oracle.check(recs, key))

    def test_an_oracle_without_dst_disagrees_with_the_key(self):
        def no_dst(utc, zone):
            return utc + timedelta(hours=oracle.STANDARD[zone])
        self.assertTrue(self._mutant_disagrees("_local", no_dst))

    def test_an_oracle_that_gives_phoenix_dst_disagrees_with_the_key(self):
        real = oracle._local
        self.assertTrue(self._mutant_disagrees("NO_DST", set()) or
                        self._mutant_disagrees("_local", lambda u, z: real(u, "America/Denver" if z ==
                                                                          "America/Phoenix" else z)))

    def test_an_oracle_that_takes_any_local_time_disagrees_with_the_key(self):
        real = oracle._local

        def first_hit(local, zone):
            for h in range(-12, -2):
                if real(local - timedelta(hours=h), zone) == local:
                    return local - timedelta(hours=h)
            return local - timedelta(hours=oracle.STANDARD[zone])     # a skipped time: a guess, not None
        self.assertTrue(self._mutant_disagrees("_inverse", first_hit))

    def test_an_oracle_that_counts_automated_replies_as_human_disagrees_with_the_key(self):
        self.assertTrue(self._mutant_disagrees("MACHINE", set()))

    def test_an_oracle_that_compares_texts_exactly_disagrees_with_the_key(self):
        self.assertTrue(self._mutant_disagrees("_same", lambda text: text))

    def test_an_oracle_without_the_skew_limit_disagrees_with_the_key(self):
        self.assertTrue(self._mutant_disagrees("SKEW_LIMIT", 10 ** 6))


if __name__ == "__main__":
    unittest.main()
