"""The guard rule (Andre, 2026-12-25 08:06 PT; it replaces what round 6, Q-b and Q-f said of the end of a run): a guard that is not clean never lets the step go on; it ends the run only by a typed phrase. The real begin of both guarded steps."""
import contextlib
import errno
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402

ASKED = "THE_GUARD_SAYS_WHAT_MUST_NOT_BE:NOTHING_BEGUN_NOTHING_ENDED"
RAN, USED = ("COMPLIANCE_STARTED_PAST_CONFIG_LOAD", "COMPLIANCE RAN PAST CONFIG.LOAD"), ("RAILWAY_CONFIG_APPLY_USED", "RAILWAY CONFIG APPLY WAS USED")
MALFORMED = "GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN"


def row(status, place="config.load"):
    return {"deployment_status": status, "stopped_at": place}


class Guard(r19f.Files):
    def given(self, step, file, answer=None):
        """begin with this guard; answer: what is typed at the question (None: there is no terminal)."""
        self.questions = []

        def ask(prompt):
            self.questions.append(prompt)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        with patch.object(sr, "ask", ask) if answer is not None else contextlib.nullcontext():
            return self.begin_step(step, file if isinstance(file, str) else self.ev(file), self.ev(self.export))

    def guard_of(self, *rows, **more):
        return {**self.guard, "compliance_deployments": list(rows), **more}

    def doubts(self):
        return sr.status(self.run).get("guard_doubts", [])

    def bad(self):
        """(a guard that says what must not be, its fact and phrase), clean in its shape or not."""
        yield self.guard_of(row("SUCCESS")), RAN
        yield self.guard_of(row("CRASHED", "listener")), RAN
        yield self.guard_of(row("CRASHED", "")), RAN
        yield self.guard_of(row("DEPLOYING", "not started")), RAN
        yield self.guard_of(row("CRASHED"), railway_config_apply_used=True), USED
        yield self.guard_of(row("SUCCESS"), extra=1), RAN
        yield self.ev(None, raw='{"compliance_deployments": [{"deployment_status": "SUCCESS", "stopped_at": "listener"}], "x": '), RAN

    def test_any_other_answer_ends_nothing(self):
        for step in self.STEPS:
            self.at(step)
            n = 0
            for file, (fact, phrase) in self.bad():
                for answer in (None, "", "yes", phrase.lower(), phrase + " ", "no", "BEGIN"):
                    self.assertEqual(self.given(step, file, answer), ASKED, (step, answer))
                    self.assertOpen(step, True, answer)
                    n += 1
                    self.assertEqual((len(self.doubts()), self.doubts()[-1]["fact"], self.doubts()[-1]["step"], self.doubts()[-1]["n"]), (n, fact, step, n))
            self.assertIsNone(self.given(step, self.guard_of(row("CRASHED"))))  # the corrected file, in the same run
            self.assertEqual(len(self.doubts()), n)  # and they stay

    def test_the_phrase_ends_it(self):
        for step in self.STEPS:
            self.at(step)
            count = len(list(self.bad()))
            for i in range(count):
                self.at(step)
                file, (fact, phrase) = list(self.bad())[i]
                self.assertEqual(self.given(step, file, phrase), fact, step)
                self.assertOpen(step, False, fact)
                self.assertEqual(len(self.questions), 1)
                self.assertIn(phrase, self.questions[0])
                self.assertEqual(self.doubts()[0]["fact"], fact)

    def test_ctrl_c_at_the_question(self):
        step = self.STEPS[0]
        self.at(step)
        got = self.given(step, self.guard_of(row("SUCCESS")), sr.Interrupted(2))
        self.assertTrue(got.startswith("INTERRUPTED"), got)
        self.assertOpen(step, True, got)
        self.assertEqual(len(self.doubts()), 1)

    def test_a_deployment_that_never_started(self):
        for step in self.STEPS:
            self.at(step)
            for bad in (row("CRASHED", "never started"), row("DEPLOYING", "never started"), row("FAILED", "Never Started"), row("NEEDS_APPROVAL", "never started")):
                got = self.given(step, self.guard_of(bad, row("CRASHED")), "no")
                self.assertIn(got, (MALFORMED, ASKED), (step, bad))
                self.assertOpen(step, True, bad)
            self.assertEqual(self.given(step, self.guard_of(row("SUCCESS", "never started")), "no"), ASKED)
            self.assertIsNone(self.given(step, self.guard_of(*[row(w, "never started") for w in ("FAILED", "SKIPPED", "REMOVED")], row("CRASHED"))), step)

    def test_a_file_that_is_no_text(self):
        step = self.STEPS[0]
        self.at(step)
        path = self.root / "no-text.json"
        path.write_bytes(b"\xff\xfe\x00\x01\x80\x81" * 9)
        got = self.given(step, str(path), "no")
        self.assertTrue(got.startswith("EVIDENCE_"), got)
        self.assertOpen(step, True, got)

    def test_a_doubt_that_was_changed_or_put_there(self):
        step = self.STEPS[0]
        self.at(step)
        self.assertEqual(self.given(step, self.guard_of(row("SUCCESS")), "no"), ASKED)
        f = next(self.run.glob("guard-doubt-*.json"))
        f.write_text(json.dumps({**json.loads(f.read_text()), "fact": "nothing"}))
        self.assertEqual(self.doubts(), [{"file": f.name, "not_proven": "it is not as this run wrote it"}])
        self.assertIs(sr.status(self.run)["stopped"], False)

    def test_a_disk_that_gives_no_answer(self):
        """The doubts were not read: `status` says that and goes on, a doubt that cannot be read is not called changed, and no begin asks or records past such a disk."""
        step = self.STEPS[0]
        self.at(step)
        self.assertEqual(self.given(step, self.guard_of(row("SUCCESS")), "no"), ASKED)
        f = next(self.run.glob("guard-doubt-*.json"))
        listing, reading = sr.names_in, sr.bounded_read

        def no_list(d):
            if sys._getframe(1).f_code.co_name == "doubt_files":
                raise OSError(errno.EIO, "x")
            return listing(d)

        def no_read(p, limit, code):
            if Path(p).name == f.name:
                raise sr.Refused(code + "_UNREADABLE")
            return reading(p, limit, code)
        with patch.object(sr, "names_in", no_list):
            st = sr.status(self.run)
            self.assertEqual((st["stopped"], st["chain"], st["guard_doubts"]), (False, "VALID", "UNREADABLE:RUN_DIR_UNREADABLE:OSError"))
            self.assertEqual(self.given(step, self.guard_of(row("SUCCESS")), "COMPLIANCE RAN PAST CONFIG.LOAD"), "RUN_DIR_UNREADABLE:OSError")
            self.assertEqual(self.questions, [])
            self.assertEqual(self.given(step, self.guard_of(row("CRASHED"))), "RUN_DIR_UNREADABLE:OSError")
        with patch.object(sr, "bounded_read", no_read):
            self.assertEqual(self.doubts(), [{"file": f.name, "not_proven": "it could not be read"}])
        self.assertOpen(step, True, "")
        self.assertEqual(len(self.doubts()), 1)


for _n in [n for n in dir(Guard) if n.startswith("test") and n not in vars(Guard)]:
    setattr(Guard, _n, None)

if __name__ == "__main__":
    unittest.main()
