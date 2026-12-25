"""Round 22, rules 39, 41 and 47: the evidence table and the example files are what the real commands take; texts that name a time name the constant; the begin screen of a
step that starts only once says so. Synthetic data only."""
import contextlib
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import evidence_table as E  # noqa: E402
import freeze_plan as fp  # noqa: E402
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round19_ids as ids  # noqa: E402
import test_gate5_runner2_round21_claim as claim  # noqa: E402
import test_gate5_runner2_round22b_operator as operator  # noqa: E402
from table_pins import K  # noqa: E402

STEPS = [s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission"]
DOC = E.CHECKLIST.read_text()


def example(name):
    return json.loads((E.EXAMPLES / name).read_text())


class Examples(operator.Sitting):
    def test_the_real_commands_take_each_of_them(self):
        """A whole sitting by the runner's own commands: every file is the example, with the ids, digests and times of this sitting put in."""
        used = set()

        def the_example(step, slot, real):
            name = E.THE_EXPORT if "environment" in real else E.name_of(step, slot)
            used.add(name)
            if name == E.THE_EXPORT:  # its form; its names and settings are another state of production at every step
                self.assertEqual({k: type(v) for k, v in example(name).items()}, {k: type(v) for k, v in real.items()})
                return real
            return E.filled(example(name), real)
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in STEPS:
            files = [(o, the_example(step, "begin `%s`" % o, x)) for o, x in self.files(step)]
            self.assertIsNone(self.begin(step, files), step)
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, the_example(step, "close `--evidence`", self.close_file(step))), step)
        self.assertIn("SITTING1_COMPLETE", self.screen)
        self.assertEqual(used, {f.name for f in E.EXAMPLES.iterdir()} - {E.THE_WORDS, E.ADMISSION_CAPACITY})  # round 26: that one is a list of words, no evidence file
        self.assertEqual(len(used), 24)

    def test_the_full_export_is_a_baseline(self):
        """The example export itself, with its own ids, freezes as a plan."""
        frozen = fp.freeze(json.dumps(example(E.THE_EXPORT)), rs.reviewed_head())
        self.assertEqual(frozen["kind"], "sitting")


class Table(unittest.TestCase):
    def test_what_filled_puts_in(self):
        a, b, u = "0" * 63 + "1", "ab" * 32, "569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a"
        at, now = "2026-12-28T17:00:00.000000Z", "2027-01-02T03:04:05Z"
        self.assertEqual(E.filled({"x": a, "y": [at], "z": u, "w": "ledger", "e": E.SEE}, {"x": b, "y": [now], "z": "cd" * 20, "w": "seo", "e": {"environment": 1}}),
                         {"x": b, "y": [now], "z": u, "w": "ledger", "e": {"environment": 1}})
        for wrong in ({}, {"x": 1}, {"x": a, "y": 1}, [a], {"y": a}):
            with self.assertRaises(ValueError):
                E.filled({"x": a}, wrong)
        with self.assertRaises(ValueError):
            E.filled([a], [b, b])

    def test_the_rows_inside_a_file_have_their_keys(self):
        row = next(x for x in E.written().splitlines() if x.startswith("| secret-commit | begin `--evidence` |"))
        self.assertIn("`compliance_deployments` (a list; each row: `deployment_status`, `stopped_at`)", row)
        self.assertIn("`passes` (a list; each row: `existing_store`, `log_records`, `proposal_id`)", E.written())
        self.assertIn("`stores` (by owner: `available_bytes`, `source_bytes`, `source_files`)", E.written())
        for step in ("secret-commit", "compliance-commission"):
            self.assertIn("exactly deployment_status and stopped_at" if step != "secret-commit" else "exactly the keys deployment_status and stopped_at",
                          " ".join(sr.BY_NAME[step]["actions"]))


class Drift(ids.Walk):
    def test_the_files_are_as_the_tool_writes_them_now(self):
        seen = ids.walk(E.A_DAY)[1]
        self.assertEqual(E.examples(seen, K.sitting_runner.STEPS), {f.name: json.loads(f.read_text()) for f in E.EXAMPLES.iterdir()})


class OnlyOnce(operator.Sitting):
    def test_the_screen_of_every_begin(self):
        """K25: compliance-commission's took the latch for good and did not say so."""
        said = {}
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in STEPS[:STEPS.index("ledger-switch") + 1]:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            said[step] = "this step can be begun only once for this project, in this run or any other" in self.screen
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, self.close_file(step)), step)
        self.assertEqual({s for s, x in said.items() if x}, {"secret-provision", "compliance-commission"})
        self.assertEqual(set(K.sitting_runner.ONE_TIME_STEPS), {"secret-provision", "compliance-commission"})


class ThePathOfTheLedger(claim.Commands):
    def test_what_to_do_at_the_begin_and_at_the_close(self):
        """K9: at the close the plan's path was there at the begin; the way on is to put it back, and it is one."""
        def how(act):
            with patch.object(sr, "refused_with", lambda code, more: heard.append(more[0]["how"]) or real(code, more)):
                heard = []
                self.assertEqual(act(), "LEDGER_LOG_PATH_NOT_THE_PLANS")
            return heard[0]
        real, truth = sr.refused_with, self.seen_at_baseline
        first = how(lambda: self.begin(truth, "/data/x"))
        self.assertIn("the sitting cannot go on", first)
        self.assertNotIn("Put the path back", first)
        self.assertIsNone(self.begin(truth))
        then = how(lambda: self.finish(truth, change=lambda ev: ev["ledger"].update(ledger_log_path="/data/x")))
        self.assertIn("Put the path back to the one ledger-switch will set", then)
        self.assertNotIn("cannot go on", then)
        self.assertEqual(self.status_of("production-branch-repoint"), "UNKNOWN")
        self.assertIsNone(self.finish(truth))


for _n in [n for n in dir(claim.Commands) if n.startswith("test")]:
    setattr(ThePathOfTheLedger, _n, None)


class Times(unittest.TestCase):
    def test_the_checklist_names_the_total_of_a_halt(self):
        text = re.search(r"A STOP/FAIL anchor is retried\s+while the (\d+) seconds of the halt last", DOC)
        self.assertEqual(int(text.group(1)), K.sitting_runner.HALT_DEADLINE_SECONDS)
        self.assertNotRegex(DOC, r"about\s+8 s\b")

    def test_before_a_record_the_screen_says_that_macos_may_ask(self):
        """K12: with the keychain's own class; its tool answers from memory."""
        for status, says in (("UNKNOWN", True), ("PASS", True), ("STOP", False), ("FAIL", False)):
            run, wrote = object.__new__(sr.Run), []
            run.ks, run.m = sr.MacKeychain(), {"run_id": "12345678-1234-4234-8234-123456789012"}
            err = io.StringIO()

            def tool(args, code, **k):
                wrote.append(err.getvalue())
                return 0, b""
            with patch.object(sr, "run_tool", tool), contextlib.redirect_stderr(err):
                run._anchor(3, "ab" * 32, status)
            self.assertEqual(len(wrote), 1)
            self.assertEqual("macOS may ask for the keychain password now. There are 20 seconds for it" in wrote[0], says, status)
            self.assertEqual("give the same command again" in wrote[0], says)

    def test_nobody_to_say_it_to(self):
        class Gone(io.StringIO):
            def write(self, x):
                raise BrokenPipeError
        run = object.__new__(sr.Run)
        run.ks, run.m = sr.MacKeychain(), {"run_id": "12345678-1234-4234-8234-123456789012"}
        with patch.object(sr, "run_tool", lambda *a, **k: (0, b"")), patch.object(sys, "stderr", Gone()):
            run._anchor(3, "ab" * 32, "PASS")


if __name__ == "__main__":
    unittest.main()
