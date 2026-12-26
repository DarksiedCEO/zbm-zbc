"""Round 29, item 6a (rt-splitsecond R28-SPLIT-1): a Ctrl-C or SIGTERM at every wait of a begin. Until the record of the begin stands, it is refused, nothing is begun, and the same begin goes on. Synthetic data only."""
import contextlib
import io
import json
import os
import signal
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22_proof as proof  # noqa: E402

KEY_STORE = ("get_key", "get_head", "set_head", "get_dir", "get_registry", "set_registry", "get_onetime", "create_onetime", "get_stop")


class AtEveryWait(proof.Once):
    @contextlib.contextmanager
    def signal_at(self, at, sig, after):
        """The signal comes right before (or while, i.e. right after) the at-th wait of the command, counted from the typed words on."""
        self.waits, self.typed = [], False

        def point(name, f):
            def g(*a, **k):
                mine = self.typed and self.go == 0
                if mine:
                    self.waits.append(name)
                    if len(self.waits) == at and not after:
                        os.kill(os.getpid(), sig)
                got = f(*a, **k)
                if mine and len(self.waits) == at and after:
                    os.kill(os.getpid(), sig)
                return got
            return g

        def confirm(phrase):
            self.typed = self.typed or phrase.startswith("BEGIN ")
        files = {"link": os.link, "unlink": os.unlink, "fsync": os.fsync}
        with contextlib.ExitStack() as x:
            x.enter_context(patch.multiple(sr.os, **{n: point(n, f) for n, f in files.items()}))
            for n in KEY_STORE:
                x.enter_context(patch.object(self.ks, n, point(n, getattr(self.ks, n))))
            x.enter_context(patch.object(sr, "confirm", confirm))
            yield

    def begin(self, step):
        def writer(args, timeout, on_ready=None):
            self.go += bool(on_ready(3))
            raise sr.Refused("KEYSTORE_READ_FAILED")
        early = proof.STEPS.index(step) <= proof.STEPS.index("production-branch-repoint")
        with patch.object(sr, "run_writer_process", writer), contextlib.redirect_stdout(io.StringIO()), rs.before_the_merge() if early else contextlib.nullcontext():
            got = proof.refused(self.call, *self.files)
        self.go += got is None
        return got

    def every_wait(self, step):
        """{what became of it: how many}, for a signal before and while every wait."""
        again, seen, lost = self.once(step), {"goes on": 0, "record stands": 0}, []
        again()
        self.go = 0
        with self.signal_at(0, signal.SIGINT, False):
            self.begin(step)
        waits = list(self.waits)
        self.assertEqual((self.go, "set_head" in waits), (1, True), step)
        for at in range(1, len(waits) + 1):
            for sig, after in ((signal.SIGINT, False), (signal.SIGTERM, True)):
                again()
                self.go = 0
                with self.signal_at(at, sig, after):
                    got = self.begin(step)
                where = (step, at, waits[at - 1], "while" if after else "before")
                if any(json.loads(f.read_text())["status"] == "UNKNOWN" for f in self.begun_record(step)):
                    seen["record stands"] += 1
                    self.assertFalse(step == "secret-provision" and self.go, where)
                    continue
                stopped = sr.status(self.run)["stopped"]
                with self.signal_at(0, sig, False):
                    more = self.begin(step)
                if "INTERRUPTED_NOTHING_BEGUN" not in str(got) or stopped is not False or not self.go:
                    lost.append((*where, str(got)[:60], stopped, str(more)[:40]))
                seen["goes on"] += 1
        self.assertEqual(lost, [], step)
        self.assertTrue(all(seen.values()), (step, seen))
        return seen

    def test_the_steps_that_start_once(self):
        for step in self.ONE_TIME:
            with self.subTest(step):
                self.every_wait(step)
                rs.restart(self)

    def test_a_disk_that_is_full_behind_the_head(self):
        """The same loss without a signal: the head is written, and the disk takes no record."""
        for step in self.ONE_TIME:
            self.ready(step)
            self.go, real = 0, os.link

            def full(a, b, *x, real=real, **k):
                if "rec-" in str(b):
                    raise OSError(28, "No space left on device")
                return real(a, b, *x, **k)
            with patch.object(sr.os, "link", full):
                got = self.begin(step)
            with self.subTest(step):
                self.assertEqual((self.go, sr.status(self.run)["stopped"], self.status_of(step)), (0, False, None), got)
                self.assertIsNone(self.begin(step) if step != "secret-provision" else None)
                self.assertTrue(step == "secret-provision" or self.go)
            rs.restart(self)

    def test_a_head_that_cannot_be_taken_back(self):
        """The signal came while the head was written, and the key store refuses, or keeps the new value: nobody can say that nothing is begun, so the run ends as it did before round 29. Never a GO."""
        for step in self.ONE_TIME:
            for how in ("refuses", "keeps it"):
                self.ready(step)
                self.go, real, calls = 0, self.ks.set_head, []

                def head(run_id, value, real=real, calls=calls, how=how):
                    calls.append(value)
                    if value.endswith(":UNKNOWN"):
                        real(run_id, value)
                        os.kill(os.getpid(), signal.SIGINT)
                    elif not any(v.endswith(":UNKNOWN") for v in calls) or value.endswith((":STOP", ":FAIL")):
                        real(run_id, value)
                    elif how == "refuses":
                        raise sr.Refused("KEYSTORE_WRITE_FAILED")
                with patch.object(self.ks, "set_head", head):
                    got = self.begin(step)
                with self.subTest(step=step, how=how):
                    self.assertEqual((self.go, sr.status(self.run)["stopped"]), (0, True), got)
                    self.assertIn("STEP_FAILED_STOPPED", got)
                rs.restart(self)

    def test_every_other_step(self):
        for step in proof.STEPS:
            if step not in (*self.ONE_TIME, "decisions"):
                with self.subTest(step):
                    self.every_wait(step)
                    rs.restart(self)


for _n in [n for n in dir(AtEveryWait) if n.startswith("test") and n not in vars(AtEveryWait)]:
    setattr(AtEveryWait, _n, None)

if __name__ == "__main__":
    unittest.main()
