"""Round 23, p5 (rt-blackout, p5_outage_then_damage): a stop that neither the disk nor the key store takes. Every refusal that says NOTHING_DURABLE tells the person in words that no place
kept the stop, that no further command may be given on this run, and to call the coordinator: whoever raises it. While the run's key is missing nothing is known and nothing begins.
Real commands, synthetic data."""
import ast
import contextlib
import errno
import io
import json
import os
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
import test_gate5_runner2_round20_ends as ends  # noqa: E402

NOWHERE = "NOTHING_DURABLE_TREAT_RUN_AS_STOPPED"
SENTENCE = {"this_run_is_stopped_but_no_place_kept_it": "neither the disk nor the key store took this stop, so a later command may not know of it. Give no further command on this run, whatever "
            "else this refusal says: not now, not after a restart, and not when the disk or the keychain works again. Call the coordinator"}
# every place that can say it, and the refusal by which the test below reaches it
CALLERS = {"Command.__enter__": 1, "Command.__exit__": 1, "halt": 2, "open_run": 1, "sitting1_is_stopped": 1, "stop_seen": 1, "stop_seen_unbound": 1, "stop_without_the_records": 1}


def refusal(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            fn(*a, **k)
        except sr.Refused as e:
            return e
    return None


class KeptNowhere(r18.Base):
    def setUp(self):
        super().setUp()
        for p in (patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "retry_wait", lambda s: False), patch.object(sr, "confirm", lambda phrase: None)):
            self.enterContext(p)

    @contextlib.contextmanager
    def outage(self, *, head=True, stop_file=True, syncs=False):
        """No marker can be made (or, with syncs, one that is there cannot be put on the disk) and the latch is refused; head: the head too; stop_file: no STOP file either."""
        real, down = os.open, sr.Refused("KEYSTORE_WRITE_FAILED")

        def no(path, flags, *a, **k):
            if (".gate5-stops" in str(path) and not syncs) or (stop_file and str(path).endswith("STOP") and flags & os.O_CREAT):
                raise OSError(errno.ENOSPC, "x")
            return real(path, flags, *a, **k)
        with contextlib.ExitStack() as x:
            x.enter_context(rs.disk(open=no))
            x.enter_context(patch.object(self.ks, "set_stop", side_effect=down))
            if head:
                x.enter_context(patch.object(self.ks, "set_head", side_effect=down))
            if syncs:
                x.enter_context(patch.object(sr, "_mark_stop", lambda *a: False))
            yield

    def ways(self):
        """caller -> (prepare, the outage, the command)"""
        stop, fail = (lambda: sr.main(["stop", "--run", str(self.run)])), (lambda: self.call("close", "decisions", "--result", "FAIL"))

        def begun():
            self.new_run("baseline", begun="decisions")

        def with_file(prepare=begun):
            prepare()
            self.stop_file.touch()

        def damaged():
            begun()
            with self.outage():
                refusal(stop)  # its STOP record is there
            f = self.run / "rec-0002.json"
            f.write_bytes(f.read_bytes()[:40])

        def marked():
            begun()
            sr.stop_sighted(self.run, "x", decided="STOP_COMMAND")

        def no_key():
            begun()
            self.ks.keys.clear()
        return {("halt", "STOP_RECORD_UNWRITTEN"): (begun, {}, stop), ("halt", "STOP_NOT_LATCHED"): (begun, {"head": False}, fail),
                ("open_run", "RECORD_MALFORMED"): (damaged, {}, fail), ("stop_seen", "RUN_STOPPED"): (marked, {"head": False, "stop_file": False, "syncs": True}, lambda: self.call("begin", "production-branch-repoint")),
                ("stop_seen_unbound", "USE_A_NEW_RUN_DIRECTORY"): (lambda: with_file(self.new_run), {}, lambda: self.call("init")),
                ("__enter__", "RUN_LOCKED"): (with_file, {}, self.locked), ("__exit__", "UNKNOWN_STEP"): (with_file, {}, lambda: self.call("begin", "no-such-step")),
                ("sitting1_is_stopped", "SITTING1_STOPPED"): (with_file, {}, lambda: sr.sitting1_seen_stopped(self.run)),
                ("stop_without_the_records", "STOP_NOT_WRITTEN"): (no_key, {}, stop)}

    def locked(self):
        with sr.RunLock(self.run), patch.object(sr, "WRITER_LOCK_WAIT_SECONDS", 0.0):
            self.call("begin", "merge")

    def test_every_caller_says_it_in_words(self):
        real, reached = sr.undurable, set()

        def undurable(*a):
            got = real(*a)
            if got:
                reached.add(sys._getframe(1).f_code.co_name)
            return got
        for (caller, word), (prepare, outage, act) in self.ways().items():
            with self.subTest(caller=caller, word=word):
                prepare()
                reached.clear()
                with patch.object(sr, "undurable", undurable), self.outage(**outage):
                    e = refusal(act)
                self.assertIsNotNone(e)
                self.assertIn(word, str(e))
                self.assertEqual(str(e).count(NOWHERE), 1, str(e))
                self.assertIn(caller, reached, str(e))
                self.assertEqual([x for x in e.more if x == SENTENCE], [SENTENCE])
                self.assertEqual(e.more[-1], SENTENCE)
        self.assertEqual({c for c, _ in self.ways()}, {c.split(".")[-1] for c in CALLERS})

    def test_the_callers_are_these_and_each_raises_it(self):
        """A new place that says it is on the list, and says it in a refusal: the line is added by the class, so none can miss it."""
        got, inside = {}, set()
        for n, where in ends.nodes():
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "undurable":
                got[where] = got.get(where, 0) + 1
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("Refused", "refused_with", "need"):
                inside |= {(where, ast.unparse(x)) for x in ast.walk(n) if isinstance(x, ast.Call) and getattr(x.func, "id", "") == "undurable"}
                inside |= {(where, x.id) for x in ast.walk(n) if isinstance(x, ast.Name) and x.id == "left" and where in CALLERS}
        self.assertEqual(got, CALLERS)
        self.assertEqual({where for where, _ in inside}, set(CALLERS))
        self.assertIn(("Command.__exit__", "left"), inside)

    def test_not_said_of_anything_else(self):
        self.new_run("baseline", begun="decisions")
        e = refusal(self.call, "begin", "merge")
        self.assertEqual((str(e), [x for x in e.more if x == SENTENCE]), ("PREVIOUS_STEP_NOT_PASS", []))
        wrapped = sr.refused_with("X:" + NOWHERE, [{"a": 1}])
        self.assertEqual(sr.refused_with("SITTING1_" + str(wrapped), wrapped.more).more, [{"a": 1}, SENTENCE])

    def test_the_key_of_the_run_is_gone_after_it(self):
        """The declared limit, up to where it holds: only the record in the run directory has the stop, and the run's key is missing. Nothing is known, nothing begins, no `stop` says 0."""
        for ending in ("stop", "close FAIL"):
            self.new_run("baseline", begun="decisions")
            run_id = json.loads((self.run / "manifest.json").read_text())["run_id"]
            stop = lambda: sr.main(["stop", "--run", str(self.run)])  # noqa: E731
            with self.outage():
                e = refusal(stop if ending == "stop" else lambda: self.call("close", "decisions", "--result", "FAIL"))
                self.assertIn(SENTENCE, e.more)
                self.assertFalse(self.stop_file.exists() or (self.root / ".gate5-stops").exists() and list((self.root / ".gate5-stops").iterdir()))
                key = self.ks.keys.pop(run_id)
                for _ in range(2):
                    rc, st = self.status()
                    self.assertEqual((rc, st["stopped"], st["chain"]), (2, "UNKNOWN", "INVALID:KEYSTORE_ITEM_MISSING"))
                    e = refusal(stop)
                    self.assertEqual((str(e), e.more), ("STOP_NOT_WRITTEN:" + NOWHERE, [SENTENCE]))
                    for argv in (("begin", "decisions"), ("begin", "production-branch-repoint"), ("close", "decisions", "--result", "PASS"), ("close", "decisions", "--result", "FAIL"), ("init",)):
                        self.assertIsNotNone(refusal(self.call, *argv), argv)
                self.ks.keys[run_id] = key
                self.assertIs(self.status()[1]["stopped"], True)  # the record is still there: known again


if __name__ == "__main__":
    unittest.main()
