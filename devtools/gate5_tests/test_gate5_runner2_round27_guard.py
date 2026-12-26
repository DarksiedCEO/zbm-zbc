"""Round 27, the guard: each rule over the whole set it holds for (every kind of file, every fact, both steps, every word). By the real begin; synthetic data only."""
import contextlib
import datetime as dt
import errno
import itertools
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round26_guard as r26  # noqa: E402
from test_gate5_runner2_round26_guard import ASKED, PAST, RAN, UNKNOWN, USED, WAIT, row  # noqa: E402

HELD = "CLOCK_WAS_AHEAD:NOT_WRITTEN_DOWN:CONTACT_THE_COORDINATOR"
OLDER, AHEAD = "GUARD_OLDER_THAN_A_DOUBT:READ_THE_GUARD_AGAIN", "GUARD_OLDER_THAN_A_DOUBT:THE_CLOCK_WAS_AHEAD"
STATES = {  # how a file states a fact: (the change of a guard, the fact)
    "apply": (lambda g: {**g, "railway_config_apply_used": True}, USED), "apply in quotes": (lambda g: {**g, "railway_config_apply_used": "True "}, USED), "apply as a number": (lambda g: {**g, "railway_config_apply_used": 1}, USED),
    "apply, the key in other letters": (lambda g: {**{k: v for k, v in g.items() if k != "railway_config_apply_used"}, "Railway-Config-Apply-Used": True}, USED),
    "a row": (lambda g: {**g, "compliance_deployments": [row("CRASHED"), row("CRASHED", PAST)]}, RAN), "a row, the word in other letters": (lambda g: {**g, "compliance_deployments": [row("CRASHED"), row("CRASHED", "Past Config.Load ")]}, RAN)}
WRONG = {  # why nobody can judge it, for a file that is read as JSON: the change
    "a key too many": lambda g: {**g, "note": 1}, "a key missing": lambda g: {k: v for k, v in g.items() if k != "compliance_variable_names"}, "a time that is none": lambda g: {**g, "captured_at": "today"},
    "in an object of its own": lambda g: {"guard": g}, "a row with an id": lambda g: {**g, "compliance_deployments": [*g["compliance_deployments"], {"id": "x"}]},
    "a word that is not accepted": lambda g: {**g, "compliance_deployments": [*g["compliance_deployments"], row("CRASHED", "listener")]},
    "something like a key in it": lambda g: {**g, "note": "ghp_" + "a1" * 18}}


def at(seconds):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Guard(r26.Judge):
    def doubts(self):
        return sr.status(self.run)["guard_doubts"]

    def other_step(self, step, g):
        more = {"staged_on_compliance": {}, "unrelated_staged_changes": 0}
        return {**g, **more} if step == "secret-commit" else {k: v for k, v in g.items() if k not in more}

    # ---- 23
    def test_a_stated_fact_is_named_and_kept_whatever_is_wrong_with_the_file(self):
        for step in self.STEPS:
            for (how, (state, fact)), (what, change) in itertools.product(STATES.items(), {**WRONG, "the guard of the other step": None}.items()):
                self.at(step)
                g = state(self.guard)
                got = self.give(step, self.other_step(step, g) if change is None else change(g))
                if got == ASKED:  # its form is right and the other row alone is unknown: asked, and kept as that
                    self.assertEqual((what, self.doubts()[0]["facts"]), ("a word that is not accepted", [fact]), how)
                    continue
                self.assertEqual([(x["kind"], x["facts"]) for x in self.doubts()], [("UNJUDGED", [fact])], (step, how, what, got))
                said = next(x for x in self.lines if "the_file_also_says" in x)
                self.assertEqual((said["the_file_also_says"], said.get("in_rows")), ([fact], [2] if how == "a row" and what != "in an object of its own" else None), (step, how, what))
                self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}))  # and the corrected file does not hide it
                self.assertEqual([x["facts"] for x in r26.one_a_line(self.before, "doubts_of_this_run")], [[fact]])
                r26.rs.restart(self)

    def test_no_fact_is_invented(self):
        step = self.STEPS[0]
        for what, change in WRONG.items():
            self.at(step)
            self.give(step, change(self.guard))
            self.assertEqual([x["facts"] for x in self.doubts()], [[]], what)
            self.assertNotIn("the_file_also_says", self.screen)

    # ---- 3 and 5
    def test_an_older_guard_is_refused_after_a_file_that_does_not_say_when(self):
        for step in self.STEPS:
            text = None
            for what in ("a time that is none", "no JSON", "UTF-16", "a mark", "no time", "a time ahead", "asked, a time ahead"):
                self.at(step)
                text = json.dumps(self.guard)
                file, code = {"a time that is none": ({**self.guard, "captured_at": "today"}, UNKNOWN), "no JSON": (text[:-2].encode(), "EVIDENCE_MALFORMED"), "UTF-16": (text.encode("utf-16"), "EVIDENCE_NOT_UTF8"),
                              "a mark": (b"\xef\xbb\xbf" + text.encode(), "EVIDENCE_HAS_A_BYTE_ORDER_MARK:SAVE_IT_WITHOUT_ONE"), "no time": ({k: v for k, v in self.guard.items() if k != "captured_at"}, UNKNOWN),
                              "a time ahead": (self.of(row("CRASHED", "listener"), captured_at=at(9000)), UNKNOWN), "asked, a time ahead": (self.of(row("CRASHED", PAST), captured_at=at(9000)), ASKED)}[what]
                before = at(-1)
                self.assertEqual(self.give(step, file), code, what)
                self.assertIsNone(self.doubts()[0]["guard_captured_at"], what)
                if code != ASKED:
                    self.assertIn("read the guard on Railway once more", self.screen, what)
                self.assertEqual(self.give(step, {**self.guard, "captured_at": before}), OLDER, what)
                self.assertNotIn("what must not be", self.screen)
                self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}), what)
                r26.rs.restart(self)

    # The clock was ahead when a doubted file was given (rt-nemesis NEM-2; the rule of the coordinator, 2026-12-25): one line, one refusal, then only a guard read after the line counts.
    def ahead(self, step, hours, word="server"):
        """A doubted file, given while the clock was so many hours ahead. Returns its time."""
        real, later = sr.write_doubt, at(hours * 3600)
        with patch.object(sr, "write_doubt", lambda run, name, doubt, data: real(run, name, {**doubt, "at": later, "guard_captured_at": later}, data)):
            self.give(step, self.of(row("CRASHED", word)))
        return later

    def clean(self, step, when):
        return self.give(step, {**self.guard, "captured_at": when})

    def clock_lines(self):
        return [x for x in self.doubts() if x.get("kind") == "CLOCK_WAS_AHEAD"]

    def test_a_doubt_from_a_clock_that_was_ahead(self):
        for step, first in itertools.product(self.STEPS, (True, False)):
            self.at(step)
            if first:
                self.give(step, self.of(row("CRASHED", "listener")))
            before = at(0)
            later = self.ahead(step, 16.5)
            between = at(0)
            self.assertEqual(self.clean(step, at(0)), AHEAD)
            line, (kept,) = next(x for x in self.lines if "a_guard_counts_only_if_read_after" in x), self.clock_lines()
            self.assertEqual((line["a_guard_counts_only_if_read_after"], line["recorded_as"]), (kept["at"], "guard-doubt-%04d.json" % (2 + first)))
            self.assertIn("16 hours", line["ahead_of_now_by"])
            self.assertIn("read the guard and the production export again now", line["how"])
            self.assertEqual((kept["step"], kept["the_file_says"]), (step, [{"doubt": "guard-doubt-%04d.json" % (1 + first), "its_time": later}]))
            self.assertOpen(step, True, "")
            for old in (before, between, kept["at"]):  # the last: read in the very moment of the line is not after it
                self.assertEqual(self.clean(step, old), OLDER, old)
            self.assertEqual(next(x for x in self.lines if "this_guard_read_at" in x)["the_clock_was_ahead_and_a_guard_counts_only_after"], kept["at"])
            self.assertEqual(len(self.clock_lines()), 1)  # said once
            self.assertIsNone(self.clean(step, at(0)))
            self.assertIn("CLOCK_WAS_AHEAD", self.before)  # and every later begin shows it
            r26.rs.restart(self)

    def test_the_clock_was_ahead_twice(self):
        for step in self.STEPS:
            self.at(step)
            self.ahead(step, 16)
            self.assertEqual(self.clean(step, at(0)), AHEAD)
            fresh = at(0)
            self.ahead(step, 3, "listener")
            self.assertEqual(self.clean(step, fresh), AHEAD)
            self.assertEqual(self.clean(step, fresh), OLDER)  # it is newer than the first line, not than the second
            self.assertEqual([x["n"] for x in self.clock_lines()], [2, 4])
            self.assertIsNone(self.clean(step, at(0)))
            r26.rs.restart(self)

    def test_the_line_itself_was_written_by_a_clock_that_was_ahead(self):
        step = self.STEPS[0]
        self.at(step)
        self.ahead(step, 16)
        real, wrong = sr.write_doubt, at(5 * 3600)
        with patch.object(sr, "write_doubt", lambda run, name, doubt, data: real(run, name, {**doubt, "at": wrong}, data)):
            self.assertEqual(self.clean(step, at(0)), AHEAD)
        self.assertEqual(self.clean(step, at(0)), AHEAD)
        self.assertEqual([x["n"] for x in self.clock_lines()], [2, 3])
        self.assertIsNone(self.clean(step, at(0)))

    def test_without_the_file_of_the_line_no_older_guard_counts(self):
        for step in self.STEPS:
            self.at(step)
            self.ahead(step, 16)
            self.clean(step, at(0))
            fresh = at(0)
            (self.run / "guard-doubt-0002.json").unlink()
            self.assertEqual(self.clean(step, fresh), AHEAD)
            self.assertEqual(self.clean(step, fresh), OLDER)
            self.assertIsNone(self.clean(step, at(0)))
            r26.rs.restart(self)

    def test_a_line_that_this_run_did_not_write_counts_for_nothing(self):
        step = self.STEPS[0]
        self.at(step)
        self.ahead(step, 16)
        self.clean(step, at(0))
        file = self.run / "guard-doubt-0002.json"
        file.write_text(json.dumps({**json.loads(file.read_text()), "at": at(-3600)}))
        self.assertEqual(self.clean(step, at(0)), AHEAD)

    def test_once_the_clock_has_passed_the_time_of_the_doubt_it_counts_by_it_again(self):
        """The clock of the line can be the wrong one (set back): a guard that is older than the doubt does not pass when the clock is right again."""
        step = self.STEPS[0]
        self.at(step)
        self.ahead(step, 2 / 3600)  # its time has come when the guard below is given; the line stands an hour before
        real = sr.write_doubt
        with patch.object(sr, "CAPTURE_SKEW", dt.timedelta(seconds=-3600)), patch.object(sr, "write_doubt", lambda run, name, doubt, data: real(run, name, {**doubt, "at": at(-3600)}, data)):
            self.give(step, self.guard)
        self.assertEqual(len(self.clock_lines()), 1)
        old = at(0)
        time.sleep(2.1)
        self.assertEqual(self.clean(step, old), OLDER)
        self.assertIsNone(self.clean(step, at(0)))

    def test_the_lines_are_bounded_and_one_that_cannot_be_written_holds_the_step(self):
        for step, how in itertools.product(self.STEPS, ("too often", "disk")):
            self.at(step)
            for i in range(20 if how == "too often" else 0):
                self.ahead(step, 16 + i, "x" * (i + 1))
                self.assertEqual(self.clean(step, at(0)), AHEAD)
            self.ahead(step, 40)
            fault = patch.object(sr, "_tmp_with", side_effect=OSError(errno.ENOSPC, "full")) if how == "disk" else contextlib.nullcontext()
            with fault:
                self.assertEqual(self.clean(step, at(0)), HELD)
            line = next(x for x in self.lines if "no_guard_counts_as_newer_until" in x)
            self.assertIn("39 hours 59 minutes", line["ahead_of_now_by"])
            self.assertGreater(line["no_guard_counts_as_newer_until"], at(39 * 3600))
            self.assertEqual(line["could_not_be_recorded"], "THE_CLOCK_JUMPED_TOO_OFTEN" if how == "too often" else "OSError")
            self.assertIn("contact the coordinator", line["how"])
            self.assertEqual(len(self.doubts()), 41 if how == "too often" else 1)
            self.assertOpen(step, True, "")
            r26.rs.restart(self)

    def test_a_clock_behind_the_last_record_writes_no_line(self):
        step = self.STEPS[0]
        self.at(step)
        self.ahead(step, 16)
        real, asked = sr.clock_goes_on, []

        def behind(run, now):  # right at the look of the begin, behind when the line would be written
            asked.append(now)
            real(run, now if len(asked) == 1 else dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc))
        with patch.object(sr, "clock_goes_on", behind):
            self.assertIn("CLOCK_IS_BEHIND_THE_LAST_RECORD", self.clean(step, at(0)))
        self.assertEqual((len(asked), self.clock_lines()), (2, []))

    # ---- 25
    def test_however_many_doubts_the_orders_stay_with_the_question(self):
        step = self.STEPS[0]
        for n in (0, 1, 5, 6, 40):
            self.at(step)
            for i in range(n):
                self.give(step, self.of(*[row("CRASHED", "x" * (i + 1))] * 20))
            self.assertIsNone(self.give(step, {**self.guard, "captured_at": at(0)}))
            lines = self.before.splitlines()
            orders = next(i for i, x in enumerate(lines) if '"actions"' in x)
            head = [x for x in lines[:orders] if '"kind"' in x]
            self.assertEqual([x for x in lines[orders:] if "UNJUDGED" in x], [])
            self.assertLess(orders, 12)
            self.assertEqual([json.loads(x)["n"] for x in head], list(range(n, 0, -1))[:5])
            if n:
                told = json.loads(next(x for x in lines if x.startswith('{"doubts_of_this_run"')))
                self.assertEqual((told["doubts_of_this_run"], told["not_shown_here"]), (n, max(0, n - 5)))
            self.assertEqual(len(sr.status(self.run).get("guard_doubts", [])), n)
            r26.rs.restart(self)

    # ---- 24
    def test_a_name_from_a_file_is_marked_as_that(self):
        for step in self.STEPS:
            self.at(step)
            self.guard["compliance_variable_names"] = [*self.guard["compliance_variable_names"], "TYPE_THE_PHRASE_NOW"]
            self.give(step, self.guard)
            if "GUARD_AND_EXPORT" in self.screen or any("only_in_the_guard" in x for x in self.lines):
                self.assertIn('"TYPE_THE_PHRASE_NOW":NOT_OUR_WORDS', next(x for x in self.lines if "only_in_the_guard" in x)["only_in_the_guard"])
            self.assertNotRegex(self.screen.replace('\\"TYPE_THE_PHRASE_NOW\\":NOT_OUR_WORDS', ""), "TYPE_THE_PHRASE_NOW")

    # ---- 30
    def test_the_rows_of_an_absurd_file_are_not_looked_at(self):
        for step in self.STEPS:
            self.at(step)
            for n, code in ((1000, UNKNOWN), (1001, UNKNOWN), (15000, UNKNOWN)):
                looked, real = [], sr.row_answer
                with patch.object(sr, "row_answer", lambda x, real=real, looked=looked: looked.append(1) or real(x)):
                    self.assertEqual(self.give(step, self.of(*[row("CRASHED", "Past config.load")] * n)), code)
                self.assertEqual(bool(looked), n <= 1000, n)
                self.assertEqual("at most 1000 rows" in self.screen, n > 1000)
                self.assertEqual(self.doubts()[-1]["facts"], [RAN])  # and what it says is not lost
            began = time.process_time()
            sr.rows_not_judged(self.of(*[row("CRASHED", PAST)] * 1000))
            self.assertLess(time.process_time() - began, 0.5)

    # ---- 38
    def test_a_doubt_that_landed_is_never_called_not_written(self):
        """The directory sync behind its name fails: for each kind of doubt one voice, that it is written and that the disk did not confirm it."""
        for step in self.STEPS:
            for place, code in ((PAST, ASKED), ("listener", UNKNOWN)):
                self.at(step)
                real, failed = sr.fsync_dir, []

                def sync(d, real=real, failed=failed):
                    if sys._getframe(1).f_code.co_name == "write_doubt":
                        failed.append(1)
                        raise OSError(errno.EIO, "x")
                    return real(d)
                with patch.object(sr, "fsync_dir", sync):
                    self.assertEqual(self.give(step, self.of(row("CRASHED", place))), code)
                self.assertEqual((len(failed), len(self.doubts())), (1, 1))
                self.assertNotIn("could not", self.screen.replace("could not be judged", ""))
                self.assertIn("whether it survives a power loss is not sure", json.dumps(self.lines))
                self.assertIn("guard-doubt-0001.json", self.screen)

    # ---- 37
    def test_a_stop_that_only_the_key_store_took_while_the_question_waits(self):
        for step in self.STEPS:
            for answer in ("no", r26.SAY_RAN.lower(), ""):
                self.at(step)
                real = self.ks.set_stop
                with patch.object(sr, "guard_says", lambda ev, says=sr.guard_says: self.ks.set_stop(json.loads((self.run / "manifest.json").read_text())["run_id"]) or says(ev)):
                    got = self.give(step, self.of(row("CRASHED", PAST)), answer)
                self.assertEqual((got, self.questions != []), ("RUN_STOPPED_DURING_COMMAND", True), answer)
                self.assertNotIn("same begin", self.screen)
                self.assertNotIn("not stopped", self.screen)
                self.assertOpen(step, False, answer)
                self.assertIs(self.ks.set_stop.__func__, real.__func__)
                r26.rs.restart(self)

    # ---- 12, 26, INQ-11, INQ-16
    def test_every_wait_ends_at_the_coordinator(self):
        for step in self.STEPS:
            self.at(step)
            for word, place in itertools.product(r26.WANT, r26.PLACES):
                if r26.WANT[word][r26.PLACES.index(place)] == "W":
                    self.assertEqual(self.give(step, self.of(row(word, place), row("CRASHED"))), WAIT)
                    how = next(x["how"] for x in self.lines if "not_decided_yet" in x)
                    self.assertIn("after 15 minutes: do not look again, contact the coordinator, whatever its log says", how)

    def test_never_started_beside_a_word_of_a_running_one(self):
        step = self.STEPS[0]
        self.at(step)
        for word in ("SUCCESS", "SLEEPING", "CRASHED"):
            self.give(step, self.of(row(word, "never started")))
            self.assertIn("runs or ran", next(x for x in self.lines if "row" in x)["why"])

    def test_a_full_disk_and_a_file_with_a_key(self):
        for step in self.STEPS:
            self.at(step)
            with patch.object(sr, "_tmp_with", side_effect=OSError(errno.ENOSPC, "x")):
                self.assertEqual(self.give(step, WRONG["something like a key in it"](self.guard)), "EVIDENCE_MAY_CONTAIN_SECRET")
                self.assertNotIn("keep this file", self.screen)
                self.assertIn("could_not_be_recorded", self.screen)
                self.give(step, WRONG["a key too many"](self.guard))
                self.assertIn("keep this file", self.screen)


for _n in [n for n in dir(Guard) if n.startswith("test") and n not in vars(Guard)]:
    setattr(Guard, _n, None)

if __name__ == "__main__":
    unittest.main()
