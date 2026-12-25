"""Round 23, after N11: no text says that a stop holds before a layer that holds it is written; the last line and the exit status of `stop` say the same; and a stop that no place
kept brings no word but that. Every path of `stop`, and of every command that meets a stop. Synthetic data only."""
import contextlib
import errno
import io
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402

STEP = "production-branch-repoint"
BEFORE = landed.STEPS[:landed.STEPS.index(STEP)]
HOLDS = re.compile(r"STOPPED\b|STOPPING\b|\bholds\b|\bheld_by\b|\b(is|are) stopped\b|\bis put beside\b|\"stopped\": true", re.I)
AGAIN = re.compile(r"give `?stop`? again|until it answers 0|RUN_STOP_COMMAND_FIRST")
SILENT = ("get_dir", "get_head", "get_key", "get_stop")
KEPT = "this_run_is_stopped_but_no_place_kept_it"


class Screen(io.TextIOBase):
    def __init__(self, log):
        self.log = log

    def write(self, text):
        self.log.append(("says", text))
        return len(text)


class Order(r18.Base):
    def setUp(self):
        super().setUp()
        self.log = []

    def runs(self, *argv, confirm=lambda phrase: None):
        """(exit status or the refusal, the log of what was said and what was written, in order)."""
        self.log, log = [], []
        self.log = log

        def noted(what, real):
            def call(*a, **k):
                got = real(*a, **k)
                if got is not False:
                    log.append(("wrote", what))
                return got
            return call
        with patch.object(sr, "_mark_stop", noted("marker", sr._mark_stop)), patch.object(sr, "write_stop", noted("file", sr.write_stop)), \
                patch.object(self.ks, "set_stop", noted("latch", self.ks.set_stop)), patch.object(sr, "confirm", confirm), \
                contextlib.redirect_stdout(Screen(log)), contextlib.redirect_stderr(Screen(log)):
            sr._reset_snapshot()
            try:
                return sr.main([str(x) for x in argv]), log
            except sr.Refused as e:
                log.append(("says", str(e) + "\n" + "\n".join(json.dumps(x) for x in getattr(e, "more", ()))))
                return e, log

    def stop(self, **k):
        return self.runs("stop", "--run", self.run, **k)

    def assertOrder(self, log, what):
        said = next((i for i, (k, x) in enumerate(log) if k == "says" and HOLDS.search(x)), None)
        wrote = next((i for i, (k, _) in enumerate(log) if k == "wrote"), None)
        self.assertIsNotNone(said, (what, log))
        self.assertIsNotNone(wrote, (what, log))
        self.assertLess(wrote, said, (what, log[said]))

    def lines(self, log):
        return [json.loads(x) for x in "".join(x for k, x in log if k == "says").splitlines() if x.startswith("{")]

    def silent(self, call):
        return patch.object(self.ks, call, side_effect=sr.Refused("KEYSTORE_READ_FAILED"))

    @contextlib.contextmanager
    def nothing_takes_it(self, head=True):
        real, down = os.open, sr.Refused("KEYSTORE_WRITE_FAILED")

        def no(path, flags, *a, **k):
            if ".gate5-stops" in str(path) or (str(path).endswith("STOP") and flags & os.O_CREAT):
                raise OSError(errno.ENOSPC, "x")
            return real(path, flags, *a, **k)
        with rs.disk(open=no), patch.object(self.ks, "set_stop", side_effect=down), (patch.object(self.ks, "set_head", side_effect=down) if head else contextlib.nullcontext()), patch.object(sr, "retry_wait", lambda s: False):
            yield

    def way(self, what):
        """The run in the state `what` names, as a context."""
        if what == "a record is gone":
            (self.run / "rec-0002.json").unlink()
        if what == "its STOP file":
            self.stop_file.touch()
        if what == "another command holds it":
            return sr.RunLock(self.run)
        return self.silent(what) if what in SILENT else contextlib.nullcontext()

    def test_every_path_of_stop(self):
        """The last line says what the exit status says: 0 STOPPED, 3 STOPPING (or that no run is proven, when the key store did not even say whose directory it is)."""
        for what, status, word in (("an open step", 0, "STOPPED"), ("a record is gone", 3, "STOPPED"), ("its STOP file", 0, "STOPPED"), ("another command holds it", 3, "STOPPING"),
                                   ("get_dir", 3, "NO_RUN_IS_PROVEN_TO_BE_STOPPED"), ("get_head", 3, "STOPPING"), ("get_key", 3, "STOPPING"), ("get_stop", 3, "STOPPING")):
            with self.subTest(what):
                rs.restart(self)
                self.new_run(*BEFORE, begun=STEP)
                with self.way(what):
                    rc, log = self.stop()
                self.assertOrder(log, what)
                last = self.lines(log)[-1]
                self.assertEqual((rc, last["run"]), (status, word))
                if what.startswith("get_"):
                    self.assertTrue(last["held_by"])
                    self.assertIn("unlock the keychain", last["next"])
                    self.assertIn("until it answers 0", last["next"])

    def test_nothing_is_promised_before_the_phrase(self):
        """Nobody types it: not one word that a stop holds, and nothing was written."""
        def no(phrase):
            raise sr.Refused("NOT_APPROVED")
        for what in ("another command holds it", "get_dir", "get_head", "get_key", "get_stop"):
            with self.subTest(what):
                rs.restart(self)
                self.new_run(*BEFORE, begun=STEP)
                with self.way(what):
                    got, log = self.stop(confirm=no)
                self.assertEqual(str(got), "NOT_APPROVED")
                log = [(k, x.replace("whether one holds could not be read now", "")) for k, x in log]  # round 26: the key store was asked and gave no answer: said, and no stop is claimed
                self.assertEqual([x for k, x in log if k == "wrote" or HOLDS.search(x) or AGAIN.search(x)], [], what)

    def test_nothing_takes_it(self):
        """The key store is silent (or refuses only to write), the disk refuses the marker and the file: the one word is that no place kept it."""
        for what in ("writes only", "the latch only", *SILENT):
            with self.subTest(what):
                rs.restart(self)
                self.new_run(*BEFORE, begun=STEP)
                with self.nothing_takes_it(what != "the latch only"), self.silent(what) if what in SILENT else contextlib.nullcontext():
                    got, log = self.stop()
                self.assertIsInstance(got, sr.Refused, what)
                said = "".join(x for k, x in log if k == "says")
                self.assertIn(KEPT, said)
                self.assertIsNone(AGAIN.search(said), (what, said))
                before = said[:said.index(KEPT)]
                self.assertIsNone(re.search(r"\bholds\b|held_by|\"run\": ", before), (what, before))

    def test_the_other_commands(self):
        for what in ("status", "begin", "close", "a typed FAIL"):
            with self.subTest(what):
                rs.restart(self)
                self.new_run(*BEFORE, begun=STEP)
                f = self.root / "ev.json"
                f.write_text("{}")
                if what != "a typed FAIL":
                    self.stop_file.touch()
                _, log = self.runs(*{"status": ("status", "--run", self.run), "begin": ("begin", STEP, "--run", self.run, "--plan", self.plan, "--evidence", f),
                                     "close": ("close", STEP, "--result", "PASS", "--evidence", f, "--run", self.run, "--plan", self.plan),
                                     "a typed FAIL": ("close", STEP, "--result", "FAIL", "--run", self.run, "--plan", self.plan)}[what])
                if what == "a typed FAIL":  # it says FAIL, and nothing of a stop before it is written
                    first = next(i for i, (k, _) in enumerate(log) if k == "wrote")
                    self.assertEqual([x for k, x in log[:first] if HOLDS.search(x)], [])
                else:
                    self.assertOrder(log, what)


for _n in [n for n in dir(Order) if n.startswith("test_") and n not in vars(Order)]:
    setattr(Order, _n, None)

if __name__ == "__main__":
    unittest.main()
