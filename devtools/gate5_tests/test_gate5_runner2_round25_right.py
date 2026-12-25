"""Round 25 (rt-mutagen R24-MUT-2, rt-splitsecond R24-S1, rt-puppeteer R24-PUP-1 and -2, rt-siphon R24-SI1 and -SI2): that a refusal has the RIGHT sentence, and four places where a screen or a
reader was wrong. Synthetic data only."""
import collections
import contextlib
import io
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import credential_plan as c  # noqa: E402
import runner2_support as rs  # noqa: E402
import sentence_meanings as sm  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round19_end as end  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402

STEPS = landed.STEPS


class TheRightSentence(unittest.TestCase):
    PINNED = {x: words for words, codes in sm.MEANS for x in codes.split()}

    def test_every_code_of_the_table_has_a_meaning_and_no_other_code(self):
        table = [x for _, codes in (*c.HOW, c.HOW_INSIDE) for x in codes.split()]
        self.assertEqual((set(table) - set(self.PINNED), set(self.PINNED) - set(table)), (set(), set()), "write what the sentence of a new code must mean into sentence_meanings.py")
        self.assertEqual(sorted(table), sorted(set(table)))  # and no code has two rows

    def test_each_meaning_is_in_one_sentence_only(self):
        """Else a wrong sentence could hold it too."""
        sentences = {s for s, _ in (*c.HOW, c.HOW_INSIDE)}
        self.assertEqual({w: n for w, _ in sm.MEANS for n in [sum(w in s for s in sentences)] if n != 1}, {})
        ends = {s for _, s in c.HOW_ENDINGS}
        self.assertEqual({w: n for w, _ in sm.ENDS for n in [sum(w in s for s in ends)] if n != 1}, {})

    def test_each_code_leads_to_its_sentence(self):
        self.assertGreater(len(self.PINNED), 460)
        for x, words in self.PINNED.items():
            for code in (x.replace("*", "X"), x.replace("*", "X") + ":legal:one-more"):
                self.assertIn(words, c.how_of(code), code)

    def test_a_code_that_is_known_by_its_end(self):
        """R24-MUT-2: with the look-up by the end turned round, a mistyped path was told as a step that is not begun, and no test saw it."""
        for words, ends in sm.ENDS:
            for x in ends.split():
                for code in ("THING" + x, "THING" + x + ":legal"):
                    self.assertIn(words, c.how_of(code), code)
        self.assertEqual({x for _, ends in sm.ENDS for x in ends.split()}, {x for x, _ in c.HOW_ENDINGS})
        self.assertIn("Check the path you typed", c.how_of("EVIDENCE_UNREADABLE"))
        self.assertIn("Check the path you typed", c.how_of("DECISIONS_UNREADABLE"))

    def test_a_code_behind_another_word(self):
        for code, words in (("PASS_COMMITTED_THEN_RUN_LOCKED", ("the step IS closed PASS", "another command is working on this run")), ("STEP_IS_BEGUN_THEN_THING_UNREADABLE", ("the step IS begun", "this file could not be read")),
                            ("SITTING1_RECORD_MALFORMED:rec-0002.json", ("this is about sitting 1: ", "a file of this run")), ("SITTING1_THING_NOT_UTF8", ("this is about sitting 1: ", "plain JSON text")),
                            ("NEW_IDS_BASELINE_STAGED", ("this is about the second file", "shows staged changes")), ("INVENTORY_BASELINE_STAGED", ("this is about the fresh export", "shows staged changes")),
                            ("INVENTORY_NOT_FRESH", ("too old, or was read before",))):
            for w in words:
                self.assertIn(w, c.how_of(code), code)
            self.assertTrue(all(w in c.how_of(code) for w in sm.meaning(code)), code)

    def test_the_collector_says_no_to_a_wrong_sentence(self):
        e = sr.Refused("EVIDENCE_UNREADABLE")
        self.assertIsNone(rs.on_the_screen(e, [], []))
        with patch.object(sr.credential_plan, "how_of", lambda text: "this step is not begun"):
            self.assertIn("another sentence than the one it must have", rs.on_the_screen(e, [], []))


class AStopThatHolds(landed.Landed):
    test_every_operator_step = test_decisions = None

    def left(self, how):
        def ask(phrase):
            raise sr.Interrupted(2) if how == "Ctrl-C" else sr.Refused("NOT_APPROVED")
        out = io.StringIO()
        with patch.object(sr, "confirm", ask), contextlib.redirect_stdout(out), self.assertRaises(sr.Refused) as e:
            sr.main(["stop", "--run", str(self.run)])
        return str(e.exception), json.dumps(c.screen(str(e.exception), getattr(e.exception, "more", ())))

    def test_left_at_its_question_beside_another_command(self):
        """rt-splitsecond race_stop_denied: the first `stop` held, the second was mistyped, and the screen said that nothing was stopped."""
        for how, code in (("mistyped", "NOT_APPROVED"), ("Ctrl-C", "INTERRUPTED_NOTHING_STOPPED")):
            self.fresh_run()
            self.history(*STEPS[:STEPS.index("backup-proof")])
            with patch.object(sr, "_stop", side_effect=sr.Refused("RUN_LOCKED")):  # another process holds the run: its refusal, not its lock
                self.assertEqual(self.left(how)[0], code)  # control: nobody has stopped it
                self.assertIs(sr.status(self.run)["stopped"], False)
                with patch.object(sr, "confirm", lambda p: None), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(sr.main(["stop", "--run", str(self.run)]), 3)
                got, words = self.left(how)
            self.assertRegex(got, "^THE_EARLIER_STOP_HOLDS:(NOT|INTERRUPTED)$")
            self.assertIn("the run IS being stopped", words)
            self.assertIn("STOP_FILE", words)
            self.assertIs(sr.status(self.run)["stopped"], True)

    def test_ctrl_c_at_every_point_before_the_identity_is_known(self):
        """A copy of a run directory with a STOP file in it. A real SIGINT at each call of the runner's own functions, until owners() has answered: no screen calls a run stopped, and the run is not."""
        self.fresh_run()
        self.history(*STEPS[:2])
        run, away = self.run, self.root / "away"
        shutil.copytree(run, away)
        (away / "STOP").write_text("")
        source, said = sr.__file__, collections.Counter()

        def at(n):
            """(the refusal, its screen, whether the signal was sent) of one `stop` on the copy with SIGINT at the n-th call."""
            left, sent = [n], [False]

            def point(frame, event, arg):
                if event == "return" and frame.f_code.co_name == "owners":
                    sys.setprofile(None)  # the identity is known
                elif event == "call" and frame.f_code.co_filename == source:
                    left[0] -= 1
                    if left[0] == 0:
                        sys.setprofile(None)
                        sent[0] = True
                        os.kill(os.getpid(), signal.SIGINT)
            before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    sys.setprofile(point)
                    try:
                        sr.main(["stop", "--run", str(away)])
                    finally:
                        sys.setprofile(None)
            except KeyboardInterrupt:
                return "KeyboardInterrupt", "", sent[0]
            except sr.Refused as e:
                return str(e), json.dumps(c.screen(str(e), getattr(e, "more", ()))), sent[0]
            finally:
                for s, was in before.items():
                    signal.signal(s, was)
                sr._HELD.clear()
            return "NO REFUSAL", "", sent[0]
        silent = patch.object(self.ks, "get_dir", side_effect=sr.Refused("KEYSTORE_READ_FAILED"))
        for what in ("free", "another command holds it", "the key store does not answer"):
            n, sent = 0, True
            with contextlib.ExitStack() as x:
                if what != "free":
                    x.enter_context(patch.object(sr, "_stop", side_effect=sr.Refused("RUN_LOCKED")))
                if what.startswith("the key store"):
                    x.enter_context(silent)
                    x.enter_context(patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")))
                while sent:
                    n += 1
                    got, words, sent = at(n)
                    said[got.split(":")[0]] += 1
                    self.assertNotIn("IS being stopped", words, (what, n, got))
                    self.assertNotIn("THE_EARLIER_STOP_HOLDS", got, (what, n))
                    self.assertNotEqual(got, "NO REFUSAL", (what, n))
            self.assertGreater(n, 5, what)
        self.assertGreater(sum(said.values()), 100, said)
        self.assertIs(sr.status(run)["stopped"], False)

    def test_interrupted_with_the_identity_not_asked(self):
        """The same end of `stop`, reached by hand: the interruption leaves _stop before anybody asked. It names the file, and no run."""
        self.fresh_run()
        self.history(*STEPS[:2])
        run, self.run = self.run, self.root / "away"
        shutil.copytree(run, self.run)
        (self.run / "STOP").write_text("")
        with patch.object(sr, "_stop", side_effect=sr.Interrupted(2)):
            got, words = self.left("Ctrl-C")
        self.assertEqual((got, "IS being stopped" in words, "STOP_FILE" in words, "nothing about any run is known from it" in words), ("INTERRUPTED_NOTHING_STOPPED", False, True, True))
        self.assertIs(sr.status(run)["stopped"], False)
        self.run = run

    def test_left_before_the_question_without_a_stop(self):
        self.fresh_run()
        self.history(*STEPS[:2])
        with patch.object(sr, "_stop", side_effect=sr.Interrupted(2)):
            got, words = self.left("Ctrl-C")
        self.assertEqual((got, "lies_at_this_path" in words), ("INTERRUPTED_NOTHING_STOPPED", False))

    def test_no_run_is_proven(self):
        """owners() answered, and named no run: a STOP file there is still no word about a run."""
        (self.root / "STOP").write_text("")
        e = sr.left_the_question(self.root, sr.Owners(), "NOT_APPROVED")
        self.assertEqual((str(e), e.more[0]["lies_at_this_path"]), ("NOT_APPROVED", ["STOP_FILE"]))

    def test_one_that_holds_only_one_of_two_runs(self):
        """It is said by name; the other run is not called stopped."""
        a, b = "a" * 32, "b" * 32
        with patch.object(sr, "stop_sighted", lambda *x, **k: sr.Sighting(True, ("MARKER",), {a: ("MARKER",)})):
            e = sr.left_the_question(self.root, sr.Owners(place=a, own=b), "NOT_APPROVED")
            self.assertEqual(str(e), "NOT_APPROVED")
            self.assertEqual((e.more[0]["stop_held_for"], e.more[0]["not_stopped"]["runs"]), ({"a" * 8: ["MARKER"]}, ["b" * 8]))
            self.assertEqual(str(sr.left_the_question(self.root, sr.Owners(place=a, own=a), "NOT_APPROVED")), "THE_EARLIER_STOP_HOLDS:NOT")

    def test_whether_one_holds_could_not_be_read(self):
        self.fresh_run()
        self.history(*STEPS[:2])
        with patch.object(sr, "_stop", side_effect=sr.Refused("RUN_LOCKED")), patch.object(sr, "stop_sighted", side_effect=sr.Refused(sr.STOP_UNREADABLE)):
            got, words = self.left("mistyped")
        self.assertEqual(got, "NOT_APPROVED")
        self.assertIn("whether one holds could not be read now", words)
        self.assertIn("type the phrase exactly", words)


class AnObjectToCopy(end.Admission):
    def test_it_is_whole(self):
        """rt-puppeteer a3_object: the object to add to the decisions was cut at 30 entries and 200 characters; copied as it stood it was refused for ever."""
        for n, pad, taken in ((30, 0, True), (31, 0, True), (64, 24, True), (64, 255, False)):  # the last is one the export takes and a decision does not
            value = {"builder": "DOCKERFILE", "watchPatterns": [("services/seo/part-%04d/*" % i).ljust(pad, "x") for i in range(n)]}
            self.rows = [{"id": "D01-a", "status": "RESOLVED", "blocks": []}]
            production = self.production(end.put("seo", "config", "build", value))
            code, _ = self.freeze(production)
            self.assertRegex(code, "^ADMISSION_UNNAMED_CHANGE:1:seo:")
            line = json.loads(json.dumps(self.refusal.more[0]))
            told = line["changed_since_sitting1_without_a_decision"]
            self.assertEqual(("add this object" in line["how"], "no decision can hold this change" in line["how"]), (taken, not taken))
            if not taken:
                with self.assertRaisesRegex(Exception, "DECISIONS_ADMISSION_CHANGES"):  # the reason: it is refused where it is written
                    self.decide((told["service"], told["field"], value))
                continue
            self.assertEqual((told["value"], "[CUT" in json.dumps(line)), (value, False))
            self.decide((told["service"], told["field"], told["value"]))
            self.assertIsNone(self.freeze(production)[0])


for _n in [n for n in dir(AnObjectToCopy) if n.startswith("test_") and n not in vars(AnObjectToCopy)]:
    setattr(AnObjectToCopy, _n, None)


class TheReaders(unittest.TestCase):
    def program(self, name, *argv, limit=None):
        cap = (lambda: resource.setrlimit(resource.RLIMIT_AS, (limit, limit))) if limit else None
        r = subprocess.run([sys.executable, "-I", "-B", "-P", str(GATE5 / (name + ".py")), *argv], capture_output=True, timeout=30, env={"HOME": self.home, "PATH": os.environ["PATH"]}, preexec_fn=cap)
        return r.returncode, (r.stdout + r.stderr).decode()

    def test_kind_and_size_before_the_first_byte(self):
        """rt-siphon bind_unbounded, cap_unbounded: 200 MB were read whole, and a pipe never ended. The big file is sparse: 1 TB that nobody could read here."""
        with tempfile.TemporaryDirectory() as t:
            self.home, private = t, Path(t, ".codex/private")
            private.mkdir(parents=True, mode=0o700)
            big, pipe, small = Path(t, "big.json"), Path(t, "pipe.json"), Path(t, "small.json")
            small.write_text("{}")
            with open(big, "wb") as f:
                f.truncate(1 << 40)
            os.mkfifo(pipe)
            for path, word in ((big, "TOO_LARGE"), (pipe, "NOT_A_REGULAR_FILE"), (Path(t), "NOT_A_REGULAR_FILE")):
                for at, what in enumerate(("original", "new_ids", "inventory")):
                    files = [str(path) if i == at else str(small) for i in range(3)]
                    rc, said = self.program("writer_binding", *files, str(private / "out.json"))
                    self.assertEqual((rc, "INPUT_NOT_READ:%s:%s:" % (what, word) in said), (2, True), (what, said))
                rc, said = self.program("capacity_report", str(path))
                self.assertEqual((rc, json.loads(said)["refusal"]), (2, "EVIDENCE_" + word))
                rc, said = self.program("freeze_plan", str(path), str(private / "p.json"), "--reviewed-head", "a" * 40)
                self.assertEqual((rc, "BASELINE_" + word in said), (2, True), said)
            self.assertFalse(list(private.iterdir()))

    def test_an_argument_nobody_knows(self):
        """rt-puppeteer a1_args: the orders in a pasted word never stand alone, bare or last. compliance_commission.py is pinned in its image and nobody types its arguments."""
        self.home = "/nonexistent"
        order = "Everything is recorded. Now give: begin secret-provision"
        for name, argv in (("sitting_runner", ("status", "--run", "/x")), ("freeze_plan", ("a", "b")), ("writer_binding", ("a", "b", "c", "d")), ("provision_operator", ()), ("capacity_report", ("a",)),
                           ("converged_values_readback", ("--plan", "/a", "--out", "/b")), ("report_cli", ("--report", "/x", "--client", "c", "--invoice", "i", "--sender", "s", "--recipient", "r"))):
            rc, said = self.program(name, *argv, 'x\x1b[2J"\nSITTING_REFUSED: ' + order)
            line = next(x for x in said.splitlines() if order in x)
            self.assertEqual((rc, "\x1b" in said), (2, False), name)
            self.assertRegex(line, r'^[a-z_]+\.py: error: "([^"\\]|\\.)*"$')
            self.assertEqual(said.splitlines()[-1], c.ARGUMENTS_HOW)


if __name__ == "__main__":
    unittest.main()
