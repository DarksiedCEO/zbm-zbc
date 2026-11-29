"""RR-S6 DM responsiveness set: deterministic, every class and trap present, boundaries on their line, and the key
proven by the independent oracle (and caught when tampered with, or when the oracle loses a rule)."""

from __future__ import annotations

import copy
import secrets
import sys
import unicodedata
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
                          "reply_attribution_ambiguous", "later_test_on_thread"})
        # an on-schedule send is inside a window by the planner's margin, so this reason is unit-tested only
        self.assertNotIn("sent_outside_consent", {x["reason"] for x in res})
        self.assertEqual({x["finding"] for x in res} - {None}, {"dm_slow", "dm_auto_reply_only", "dm_never"})
        self.assertEqual({x["outcome"] for x in res} - {None}, {"human_reply", "no_human_reply"})
        gates = {g for _r, k in _rows() for g in k["plan"]["refusals"]}
        self.assertEqual(gates, {"consent_missing", "consent_other_business", "consent_not_yet_recorded",
                                 "consent_expired", "consent_revoked", "time_zone_unsupported",
                                 "no_consented_channel", "consent_windows_empty", "test_limit_reached"})
        self.assertEqual({v["reason"] for _r, k in _rows() for v in k["violations"]},
                         {"unconsented_record", "unconsented_message", "unplanned_record", "unplanned_message",
                          "unlabeled_message", "unknown_sender", "label_conflict"})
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
        it: the earlier test is unmeasured (reply_attribution_ambiguous) and the later one is a later test on the
        thread (later_test_on_thread), never a fast reply to the later one."""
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
                    if late and not answered and res[ra]["reason"] == "reply_attribution_ambiguous" and \
                            res[rb]["reason"] == "later_test_on_thread":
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

    def test_punctuation_emoticon_and_quote_variants_are_planted_against_configured_and_exported_texts(self):
        """AEGIS round 2, ruling 3: human-labelled copies of an automated text that differ in more than case and
        spacing (punctuation dropped or added, ASCII emoticons, quotes, two words run together) are planted against
        both a configured text and an exported automated message, and each is a label conflict. Emoji, variation
        selectors, curly quotes and invisible characters cannot be in the pool (its fixture scan allows printable
        ASCII and the Spanish letters only); the agent's unit tests carry them."""
        def old(text):                          # round 1's normal form: case and whitespace only
            return " ".join(unicodedata.normalize("NFKC", text).casefold().split())
        seen = Counter()
        for r, k in _rows():
            res = {x["ref"]: x for x in k["results"]}
            texts = {t["text"]: t["ref"] for t in k["plan"]["tests"]}
            exported = {oracle._same(m["text"]): m["text"] for t in r["threads"] for m in t["messages"]
                        if m["role"] in oracle.MACHINE}
            configured = {oracle._same(x): x for x in r["automated_texts"]}
            for th in r["threads"]:
                ref = None
                for m in th["messages"]:
                    if m["role"] == "zbm":
                        ref = texts.get(m["text"])
                        continue
                    if m["role"] != "business_human":
                        continue
                    sk = oracle._same(m["text"])
                    for where, table in (("exported", exported), ("configured", configured)):
                        if sk in table and old(m["text"]) != old(table[sk]):
                            seen[where] += 1
                            if ref and res[ref]["status"] == "scored":
                                self.fail(f"{ref}: a variant of an automated text was credited as human")
        self.assertTrue(seen["exported"] and seen["configured"], seen)

    def test_a_follow_up_after_an_answered_test_is_credited_to_neither_test(self):
        """AEGIS round 2, ruling 2 (followup.py): the business answers a test, then follows that conversation up
        just after the next test went out. The follow-up is never credited to the later test, which is a later
        test on the thread (AEGIS round 3: later_test_on_thread)."""
        hits = 0
        for r, k in _rows():
            res = {x["ref"]: x for x in k["results"]}
            texts = {t["text"]: t["ref"] for t in k["plan"]["tests"]}
            for th in r["threads"]:
                msgs = th["messages"]
                for n, m in enumerate(msgs):
                    if m["text"] not in {x[0] for x in dm_responsiveness.FOLLOW_UPS.values()}:
                        continue
                    ours = [j for j in range(n) if msgs[j]["role"] == "zbm"]
                    later = texts.get(msgs[ours[-1]]["text"])
                    answered = any(msgs[j]["role"] == "business_human" for j in range(ours[-2] + 1, ours[-1]))
                    self.assertTrue(answered and later)
                    self.assertNotEqual(res[later]["outcome"], "human_reply", later)
                    hits += res[later]["reason"] == "later_test_on_thread"
        self.assertGreater(hits, 10)

    def test_only_the_first_zbm_message_on_a_thread_is_ever_scored(self):
        """AEGIS round 3 (t2bias.py, t2active.py): a verified test with any ZBM message before it on its thread is
        unmeasured later_test_on_thread, whether or not a reply follows, so no outcome and no finding (dm_never
        included) ever comes from a later test, and a business's findings come only from first tests. Checked on
        the DEV seeds and a fresh seed, from the records (the thread order), not from the generator's plants."""
        later = Counter()
        for seed in DEV + (FRESH,):
            recs, key = SETS.get(seed) or dm_responsiveness.generate(seed)
            by = {k["business_id"]: k for k in key}
            for r in recs:
                k = by[r["business_id"]]
                res = {x["ref"]: x for x in k["results"]}
                first_refs = set()
                for th in r["threads"]:
                    msgs = th["messages"]
                    zbm = [n for n, m in enumerate(msgs) if m["role"] == "zbm"]
                    for t in k["plan"]["tests"]:
                        if t["channel"] != th["channel"]:
                            continue
                        exact = [n for n in zbm if msgs[n]["text"] == t["text"]]
                        if len(exact) != 1:
                            continue
                        x = res[t["ref"]]
                        if exact[0] == zbm[0]:
                            first_refs.add(t["ref"])
                            continue
                        self.assertNotEqual(x["status"], "scored", (seed, t["ref"]))
                        self.assertIsNone(x["finding"], (seed, t["ref"]))
                        if x["reason"] == "later_test_on_thread":
                            replied = any(m["role"] == "business_human" for m in msgs[exact[0] + 1:])
                            later["replied" if replied else "silent"] += 1
                scored = [x for x in k["results"] if x["status"] == "scored"]
                self.assertTrue(all(x["ref"] in first_refs for x in scored), (seed, r["business_id"]))
                self.assertEqual({x["finding"] for x in k["results"]} - {None},
                                 {x["finding"] for x in scored if x["ref"] in first_refs} - {None})
        self.assertTrue(later["replied"] > 50 and later["silent"] > 50, later)

    def test_a_message_after_the_next_send_never_leaves_a_first_silence_scored(self):
        """AEGIS round 4 (hidden.py): a first test with no reply in its observation, then after the next ZBM message
        an unlabeled message, a label conflict or a stranger's message. Each case is planted after a verified later
        test (which then goes to a person) and after a send that is not verified (no test walks it); the first test
        is never scored and the message is a review row. Read from the records, on the DEV seeds and a fresh seed."""
        seen = Counter()
        for seed in DEV + (FRESH,):
            recs, key = SETS.get(seed) or dm_responsiveness.generate(seed)
            by = {k["business_id"]: k for k in key}
            for r in recs:
                k = by[r["business_id"]]
                res = {x["ref"]: x for x in k["results"]}
                texts = {t["text"]: t["ref"] for t in k["plan"]["tests"]}
                flags = {v["item"]: v["reason"] for v in k["violations"]}
                canned = {oracle._same(x) for x in r["automated_texts"]} | {
                    oracle._same(m["text"]) for t in r["threads"] for m in t["messages"] if m["role"] in oracle.MACHINE}
                for th in r["threads"]:
                    msgs = th["messages"]
                    zbm = [n for n, m in enumerate(msgs) if m["role"] == "zbm"]
                    if len(zbm) < 2 or texts.get(msgs[zbm[0]]["text"]) is None:
                        continue
                    first = res[texts[msgs[zbm[0]]["text"]]]
                    if first["reason"] != "reply_attribution_ambiguous" or any(
                            m["role"] == "business_human" for m in msgs[zbm[0] + 1:zbm[1]]):
                        continue
                    nxt = texts.get(msgs[zbm[1]]["text"])
                    walked = nxt is not None and res[nxt]["status"] == "needs_review"
                    for n in range(zbm[1] + 1, zbm[2] if len(zbm) > 2 else len(msgs)):
                        m = msgs[n]
                        kind = ("unlabeled" if m["role"] == "unlabeled" else "stranger"
                                if m["sender"] != r["handles"][th["channel"]] else "conflict"
                                if m["role"] == "business_human" and oracle._same(m["text"]) in canned else None)
                        if kind is None:
                            continue
                        self.assertIn(f"message:{th['channel']}:{n}", flags, (seed, r["business_id"]))
                        seen[(kind, "later_test" if walked else "unwalked")] += 1
        for kind in ("unlabeled", "stranger", "conflict"):
            for where in ("later_test", "unwalked"):
                self.assertGreater(seen[(kind, where)], 0, (kind, where, seen))

    def test_a_business_message_in_the_hour_before_a_first_test_is_planted_on_the_line(self):
        """AEGIS round 2, ruling 2: a business message 3,600 s before the first ZBM message on a thread makes a
        reply to it ambiguous; one 3,601 s before does not."""
        seen = Counter()
        for r, k in _rows():
            res = {x["ref"]: x for x in k["results"]}
            texts = {t["text"]: t["ref"] for t in k["plan"]["tests"]}
            for th in r["threads"]:
                msgs = th["messages"]
                first = next((j for j, m in enumerate(msgs) if m["role"] == "zbm"), None)
                if not first or texts.get(msgs[first]["text"]) is None:
                    continue
                ref = texts[msgs[first]["text"]]
                gap = (oracle._t(msgs[first]["at"]) - oracle._t(msgs[first - 1]["at"])).total_seconds()
                replied = any(m["role"] == "business_human" for m in msgs[first + 1:])
                if gap == 3600 and replied and res[ref]["reason"] == "reply_attribution_ambiguous":
                    seen["on_line"] += 1
                if gap == 3601 and res[ref]["outcome"] == "human_reply":
                    seen["past_line"] += 1
                if gap <= 3600:
                    self.assertNotEqual(res[ref]["outcome"], "human_reply", ref)
        self.assertTrue(seen["on_line"] and seen["past_line"], seen)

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

    def test_an_oracle_with_round_1s_normal_form_disagrees_with_the_key(self):
        def round_1(text):
            return " ".join(unicodedata.normalize("NFKC", text).casefold().split())
        self.assertTrue(self._mutant_disagrees("_same", round_1))

    def test_an_oracle_without_the_later_test_rule_or_the_hour_before_rule_disagrees_with_the_key(self):
        """The round 3 later-test rule (off, or applied only when a reply follows, as in round 2), the round 4
        late-message rule (narrowed back to plain replies) and the round 2 hour-before rule, each removed from the
        oracle on its own, are caught by the key."""
        import inspect
        src = inspect.getsource(oracle._score)
        later = '    if any(msgs[k]["role"] == "zbm" for k in range(n)):\n'
        hour = ('        if any(msgs[k]["role"] != "zbm" and at - _t(msgs[k]["at"]) <= timedelta(hours=1) '
                'for k in range(n)):')
        late = '    if any(m["role"] != "zbm" and not machine(m) and stop <= _t(m["at"]) < edge for m in later):'
        late_reply_only = ('    if any(m["role"] == "business_human" and m["sender"] == rec["handles"][ch] and '
                           '_same(m["text"]) not in canned and stop <= _t(m["at"]) < edge for m in later):')
        for old, new in ((later, '    if False:\n'), (late, late_reply_only),
                         (later, '    if any(msgs[k]["role"] == "zbm" for k in range(n)) and any(\n'
                                 '            m["role"] == "business_human" for m in msgs[n + 1:]):\n'),
                         (hour, '        if False:')):
            ns = dict(vars(oracle))
            exec(compile(src.replace(old, new, 1), "<mutant>", "exec"), ns)
            self.assertNotEqual(src, src.replace(old, new, 1))
            self.assertTrue(self._mutant_disagrees("_score", ns["_score"]), old)

    def test_an_oracle_without_the_review_rows_disagrees_with_the_key(self):
        """AEGIS round 4: every unlabeled, stranger or label-conflict message on a readable thread is a review row."""
        import inspect
        src = inspect.getsource(oracle.derive)
        old = '            flags.append({"item": f"message:{ch}:{n}", "reason": why})'
        self.assertEqual(src.count(old), 1)
        ns = dict(vars(oracle))
        exec(compile(src.replace(old, "            pass"), "<mutant>", "exec"), ns)
        self.assertTrue(self._mutant_disagrees("derive", ns["derive"]))

    def test_an_oracle_without_the_skew_limit_disagrees_with_the_key(self):
        self.assertTrue(self._mutant_disagrees("SKEW_LIMIT", 10 ** 6))


if __name__ == "__main__":
    unittest.main()
