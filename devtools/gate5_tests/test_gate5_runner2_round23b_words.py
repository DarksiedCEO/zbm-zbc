"""Round 23, N6, N7 and N3 (rt-inquisitor p52_old_text and p54_every_fact, rt-puppeteer n4_quoted_guards): sentences of the checklist that were not true any more.
Each sentence stands beside what the commands do. Synthetic data only."""
import contextlib
import io
import json
import re
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round19_files as files  # noqa: E402
import test_gate5_runner2_round22_state as state  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402

CHECKLIST = " ".join((TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md").read_text().split())
# every fact of a sitting's records that has no line will_be_recorded
NO_LINE = {"evidence_parts", "binding_sha256", "writer_state_sha256", "decisions_sha256", "decisions", "founder_typed_fp", "custody_confirmed", "services", "volumes", "end_state",
           "planned_writes", "completed_names"}


class OldSentences(state.StopAlwaysWorks):
    def says(self, new, *old):
        self.assertIn(new, CHECKLIST)
        for x in old:
            self.assertNotIn(x, CHECKLIST)

    def test_stop_answers_0(self):
        self.new_run("baseline", begun="decisions")
        with patch.object(sr, "confirm", lambda p: None), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sr.main(["stop", "--run", str(self.run)]), 0)
        self.assertIs(self.status()[1]["stopped"], True)
        self.says("it exits 0 when the run is stopped and nothing is left to write", "it exits 2 (stopped)")

    def test_a_leftover_of_the_writer(self):
        self.new_run("baseline")
        (self.run / (".tmp-writer-" + "0" * 16)).write_bytes(b"x")
        code, s = self.status()
        self.assertEqual((code, s["stopped"], s["chain"]), (0, False, "VALID"))
        self.says("it stops and refuses nothing: leave it where it is", "the run then loads as stopped (`UNCOMMITTED_TAIL`", "instead loads as stopped")
        self.assertNotIn("load as stopped", (TESTS.parents[1] / "deploy/gate5/provision_operator.py").read_text())

    def test_the_latch_of_a_busy_run(self):
        self.new_run("baseline")
        with sr.RunLock(self.run), patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.2):
            code, s = self.status()
        self.assertEqual((code, s["chain"], s["stop_latch"]), (3, "BUSY", "NOT_SET"))
        self.says("A busy run's latch is asked for like any other", "or the run is busy: the key store was not asked")

    def test_the_last_record_deleted(self):
        self.new_run("baseline")
        last = sorted(self.run.glob("rec-*"))[-1]
        data = last.read_bytes()
        last.unlink()
        code, s = self.status()
        self.assertEqual((code, s["stopped"], s["chain"]), (2, "UNKNOWN", "INVALID:RECORD_MISSING"))
        last.write_bytes(data)
        last.chmod(0o600)
        self.assertEqual(self.status()[1]["chain"], "VALID")
        self.says("until the exact file is back", "deleting the last record leaves the run STOPPED")


class NoStop(state.StopAlwaysWorks):
    """N9 (rt-inquisitor p55_stop_always): the six pairs of faults in which `stop` stops nothing. No other command goes on; with one of the two mended it works."""
    def stop(self):
        with patch.object(sr, "confirm", lambda p: None), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            sr._reset_snapshot()
            try:
                return sr.main(["stop", "--run", str(self.run)])
            except sr.Refused as e:
                return str(e)

    def test_the_pairs(self):
        away, other = self.root / "away", self.root / "other"
        put = {"away": (lambda: self.run.rename(away), lambda: away.rename(self.run)), "mode": (lambda: self.run.chmod(0o755), lambda: self.run.chmod(0o700)),
               "another": (lambda: (self.run.rename(away), self.run.mkdir(mode=0o700)), lambda: (self.run.rename(other), away.rename(self.run))),
               "manifest": (lambda: (self.run / "manifest.json").rename(other), lambda: other.rename(self.run / "manifest.json"))}
        for store, what, code in (("silent", "away", "RUN_DIR_MISSING:AND_THE_KEY_STORE_GAVE_NO_ANSWER"), ("silent", "mode", "RUN_DIR_MODE_0700"), ("reset", "away", "RUN_DIR_MODE_0700"), ("reset", "mode", "RUN_DIR_MODE_0700"),
                                  ("reset", "another", "RUN_NOT_INITIALISED"), ("reset", "manifest", "RUN_DIR_NOT_EMPTY")):
            with self.subTest(store + ", " + what):
                for p in (away, other):
                    shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
                self.new_run("baseline", begun="decisions")
                do, undo = put[what]
                do()
                items = {k: dict(getattr(self.ks, k)) for k in ("keys", "heads", "dirs")}
                with contextlib.ExitStack() as faults:
                    for n in ("get_dir", "get_key", "get_head", "get_stop", "set_stop", "set_head") if store == "silent" else ():
                        faults.enter_context(patch.object(self.ks, n, side_effect=sr.Refused("KEYSTORE_READ_FAILED")))
                    for k in items if store == "reset" else ():
                        getattr(self.ks, k).clear()
                    self.assertEqual(self.stop(), code)
                    self.assertFalse(rs.stop_marker(self.root, self.run).exists())
                    self.assertIsNotNone(refused(self.call, "begin", "merge"))
                    undo()
                    self.assertEqual(self.stop(), 3)  # it holds; the records follow when the key store answers
                self.assertTrue(rs.stop_marker(self.root, self.run).exists())
        self.assertIn("**When `stop` cannot work**", CHECKLIST)
        for x in ("RUN_DIR_MODE_0700", "RUN_NOT_INITIALISED", "RUN_DIR_NOT_EMPTY", "RUN_DIR_MISSING:AND_THE_KEY_STORE_GAVE_NO_ANSWER", "Unlock the keychain"):
            self.assertIn(x, CHECKLIST[CHECKLIST.index("**When `stop` cannot work**"):][:1300])


class EveryFact(o22.Sitting):
    def test_the_exceptions_are_named(self):
        """A whole sitting: each fact of each record has its line on the screen of the command that wrote it, or is one the checklist names."""
        self.enterContext(rs.parsed_once())
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        silent, seen = set(), 0

        def look():
            nonlocal seen
            lines = {x["will_be_recorded"]: x["value"] for x in (json.loads(y) for y in self.screen.splitlines() if y.startswith('{"will_be_recorded"'))}
            chain = self.chain()
            for r in chain[seen:]:
                facts = json.loads(json.dumps(r["facts"] or {}))
                silent.update(set(facts) - set(lines))
                self.assertEqual({k: v for k, v in facts.items() if k in lines}, {k: v for k, v in lines.items() if k in facts}, r["step"])
            seen = len(chain)
        for step in o22.STEPS:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            look()
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, self.close_file(step)), step)
                look()
        self.assertEqual(silent, NO_LINE)
        sentence = CHECKLIST[CHECKLIST.index("The record also holds these, which get no such line"):]
        sentence = sentence[:sentence.index("Every note then says who vouches")]
        self.assertEqual(set(re.findall("`([a-z0-9_]+)`", sentence)), NO_LINE)
        self.assertNotIn("every fact the record will hold", CHECKLIST)


class WordsBeforeAKey(files.Files):
    def test_a_plain_refusal_says_nothing_about_compliance(self):
        """A damaged guard that states a fatal fact behind a sender's initials: refused, nothing begun, and the run is not ended: the checklist says so."""
        self.at("secret-commit")
        bad = {**self.guard, "railway_config_apply_used": True}
        text = "Here's the guard:\n" + "\n".join("AL> " + x for x in json.dumps(bad, indent=2, sort_keys=True).split("\n")) + "\nThat's all.\n"
        f = self.root / "quoted.json"
        f.write_text(text)
        with self.assertRaisesRegex(sr.Refused, "^EVIDENCE_MALFORMED"):
            self.call("begin", "secret-commit", "--evidence", str(f))
        self.assertIs(sr.status(self.run)["stopped"], False)
        self.assertIn("a plain refusal of a damaged guard does not say that Compliance is well", CHECKLIST)
        self.assertNotIn("hides nothing any more", CHECKLIST)


refused = state.refused
for _c in (OldSentences, NoStop, EveryFact, WordsBeforeAKey):
    for _n in [n for n in dir(_c) if n.startswith("test_") and n not in vars(_c)]:
        setattr(_c, _n, None)

if __name__ == "__main__":
    unittest.main()
