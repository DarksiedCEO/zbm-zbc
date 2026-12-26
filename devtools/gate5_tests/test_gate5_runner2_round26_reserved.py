"""Round 26, INQ-2, USURPER-1, CF4, BLACKOUT-6: what a refused command says that it did. A one-time latch and the claims of its evidence are written although no step was begun; another run is told who holds the step;
a disk that is gone for good does not hide that the step IS begun. Synthetic data only."""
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
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22_proof as proof  # noqa: E402


class Reserved(proof.Once):
    def refusal(self, *argv):
        with self.assertRaises(sr.Refused) as e, contextlib.redirect_stdout(io.StringIO()):
            self.call(*argv)
        return str(e.exception), {k: v for x in sr.credential_plan.screen(str(e.exception), e.exception.more, getattr(e.exception, "stands", None)) for k, v in x.items()}

    def writer(self, args, timeout, on_ready=None):
        on_ready(3)
        raise AssertionError("GO")

    def test_a_begin_that_took_the_latch_and_no_more(self):
        for step in self.ONE_TIME:
            for fails, lands in (("set_head", False), ("create_onetime", False), ("create_onetime", True)):
                with self.subTest(step=step, fails=fails, lands=lands):
                    self.ready(step)
                    real = getattr(self.ks, fails)

                    def refuses(*a, real=real, lands=lands):
                        if lands:
                            real(*a)
                        raise sr.Refused("KEYSTORE_WRITE_FAILED")
                    with patch.object(self.ks, fails, refuses), patch.object(sr, "run_writer_process", self.writer):
                        code, screen = self.refusal(*self.files)
                    self.assertEqual(code, "KEYSTORE_WRITE_FAILED")
                    self.assertIn("no step was begun or closed by it. But: it %s %s" % ("reserved" if fails == "set_head" else "may have reserved", step), screen["this_command"])
                    self.assertIn("begin it again in THIS run", screen["this_command"])
                    self.assertEqual("as used by this step" in screen["this_command"], fails == "set_head")
                    st = self.status()[1]
                    self.assertEqual(st.get("reserved_for_this_run", {}).get("steps"), [step] if fails == "set_head" or lands else None)
                    self.go = 0
                    self.act(step, self.files)
                    self.assertEqual(self.go, 1)
                    self.assertNotIn("reserved_for_this_run", self.status()[1])

    def test_a_plain_refusal_still_says_nothing(self):
        self.ready("compliance-commission")
        code, screen = self.refusal("begin", "compliance-commission")
        self.assertEqual(screen["this_command"], "it recorded nothing: no step was begun or closed by it", code)

    def test_another_run_is_told_who_holds_it(self):
        step = "compliance-commission"
        self.ready(step)
        name = sr.onetime_id(sr.Run(self.run, *sr.load_manifest(self.run), sr.load_chain(self.run, *sr.load_manifest(self.run))), step)
        other = self.root / "the-other-run"
        other.mkdir(mode=0o700)
        with contextlib.redirect_stdout(io.StringIO()):
            self.call("init", run=other)
        holder = json.loads((other / "manifest.json").read_text())["run_id"]
        self.ks.create_onetime(name, holder)
        code, screen = self.refusal(*self.files)
        self.assertEqual((code, screen["held_by_run"], screen["its_directory"]), ("ONE_TIME_STEP_ALREADY_STARTED", holder[:8], str(other)))
        self.assertIn("begin it there", screen["how"])
        self.assertNotIn("reserved_for_this_run", self.status()[1])

    def test_half_a_stop_is_not_called_a_stop(self):
        """Rt-mutagen R25-MUT-8: a PASS whose record cannot be linked, and then no STOP record either: what is not proven is not said."""
        step = "compliance-commission"
        self.ready(step)
        real = sr.link

        def link(a, b):
            if "rec-" in str(b):
                raise OSError(errno.EIO, "x")
            return real(a, b)
        with patch.object(sr, "link", link), patch.object(sr, "retry_wait", lambda s: True), patch.object(sr.Run, "_take_back", lambda run: False):  # round 29: nor can the head be taken back
            code, screen = self.refusal(*self.files)
        self.assertEqual([p.name for p in self.run.glob("rec-*.json") if '"STOP"' in p.read_text()], [])
        self.assertNotIn("this_command", screen, code)

    def test_the_disk_is_gone_for_good(self):
        """From right after the begin record on nothing answers: the step IS begun, and that is said."""
        step = "compliance-commission"
        self.ready(step)
        real, gone = sr.Run._commit, contextlib.ExitStack()

        def dead(*a, **k):
            raise OSError(errno.EIO, "x")

        def commit(run, tmp, r, *a):
            real(run, tmp, r, *a)
            if r["status"] == "UNKNOWN":
                for n in ("open", "listdir", "stat", "lstat", "fsync", "link"):
                    gone.enter_context(patch.object(os, n, dead))
        with gone, patch.object(sr.Run, "_commit", commit), patch.object(sr, "STOP_LOOK_PATIENCE_SECONDS", 0), patch.object(sr.Run, "SYNC_RETRY_SECONDS", ()), patch.object(rs, "ALONE", [False]), \
                self.assertRaises(sr.Refused) as e, contextlib.redirect_stdout(io.StringIO()):
            self.call(*self.files)
        self.assertTrue(str(e.exception).startswith("STEP_IS_BEGUN_THEN_"), str(e.exception))
        self.assertEqual(e.exception.stands, "begun")


for _n in [n for n in dir(Reserved) if n.startswith("test") and n not in vars(Reserved)]:
    setattr(Reserved, _n, None)

if __name__ == "__main__":
    unittest.main()
