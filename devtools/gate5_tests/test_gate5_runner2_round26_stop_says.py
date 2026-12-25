"""Round 26, INQ-3, INQ-4, BLACKOUT-2, 3, 8: `status` says why a run was stopped from what is on the disk now, and that there is no STOP record only when every record was read; `stop` answers 0 only when the stop
and its records stand, and 2 only when it stopped nothing. Synthetic data only."""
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
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402

NONE = "the run has no STOP record"


class Base(r4.Base):
    def setUp(self):
        super().setUp()
        self.history("baseline", "decisions", "production-branch-repoint")
        self.call("begin", "merge")

    def stop(self):
        """(exit status, what it printed, the refusal or None) of the real program."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                return sr.main(["stop", "--run", str(self.run)]), out.getvalue(), None
            except sr.Refused as e:
                return e.exit, out.getvalue(), e

    def stands(self):
        states = [s for _, s in rs.records_of(self.run)]
        return "STOP" in states and states[-1] == "FAIL"

    def because(self):
        return sr.status(self.run)["stopped_because"]


class WhyStopped(Base):
    def test_one_record_is_damaged_or_gives_no_answer(self):
        self.assertEqual(self.stop()[0], 0)
        rec, real = self.run / "rec-0002.json", os.open
        whole = rec.read_bytes()

        def no_answer(p, *a, **k):
            if str(p).endswith("rec-0002.json"):
                raise OSError(errno.EIO, "x")
            return real(p, *a, **k)
        for how in ("torn", "gone", "unread"):
            rec.write_bytes(whole[:-5]) if how == "torn" else rec.unlink() if how == "gone" else rec.write_bytes(whole)
            with patch.object(os, "open", no_answer) if how == "unread" else contextlib.nullcontext(), self.subTest(how):
                self.assertIn("the typed `stop` (STOP_COMMAND)", self.because())
                self.assertNotIn(NONE, self.because())

    def test_no_word_of_a_missing_record_unless_all_were_read(self):
        self.ks.set_stop(json.loads((self.run / "manifest.json").read_text())["run_id"])
        self.assertIn(NONE, self.because())  # read, and there is none
        real = os.open

        def no_answer(p, *a, **k):
            if "rec-" in str(p):
                raise OSError(errno.EIO, "x")
            return real(p, *a, **k)
        with patch.object(os, "open", no_answer):
            self.assertIn("could not be read", self.because())
            self.assertNotIn(NONE, self.because())
        with patch.object(self.ks, "get_key", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
            self.assertIn("could not be read", self.because())
        with sr.RunLock(self.run), patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0):
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(1) as other:
                st = other.submit(sr.status, self.run).result()
        self.assertEqual((st["chain"], st["stopped"]), ("BUSY", True))
        self.assertIn("another command holds the run", st["stopped_because"])

    def test_doubts_that_nobody_can_judge_are_named(self):
        (self.run / "guard-doubt-0001.json").write_text("{}")
        with patch.object(self.ks, "get_key", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
            self.assertIn("UNREADABLE:guard-doubt-0001.json", sr.status(self.run)["guard_doubts"])


class Exits(Base):
    def test_one_failure_anywhere(self):
        """One EIO at each call to the disk of a whole `stop`: 0 only when STOP and FAIL are on the disk; 2 only when nothing holds."""
        again, seen, real = rs.once_made(self, lambda: None), {}, {"open": os.open, "listdir": os.listdir, "stat": os.stat, "lstat": os.lstat, "link": os.link, "fsync": os.fsync, "read": os.read, "write": os.write}
        for name, call in real.items():
            at = reached = 1
            while reached >= at:
                again()
                n = [0]

                def once(*a, n=n, at=at, call=call, **k):
                    if sys._getframe(1).f_code.co_filename.endswith(("sitting_runner.py", "credential_plan.py")):
                        n[0] += 1
                        if n[0] == at:
                            raise OSError(errno.EIO, "x")
                    return call(*a, **k)
                with patch.object(os, name, once):
                    rc, said, refusal = self.stop()
                reached = n[0]
                if reached >= at:
                    holds = sr.status(self.run)["stopped"] is True
                    with self.subTest(call=name, at=at, rc=rc, refusal=str(refusal)):
                        self.assertEqual((rc == 0) <= self.stands(), True)
                        self.assertEqual((rc == 2) <= (not holds), True)
                        self.assertTrue(rc != 3 or holds)
                        if rc != 2:
                            again_rc = self.stop()[0]
                            self.assertEqual((again_rc, self.stands()), (0, True))
                    seen[rc] = seen.get(rc, 0) + 1
                at += 1
        self.assertGreater(seen.get(3, 0), 5, seen)
        self.assertGreater(sum(seen.values()), 60, seen)

    def test_the_window_is_gone(self):
        with patch("builtins.print", side_effect=OSError(errno.EIO, "x")):
            rc, _, e = self.stop()
        self.assertEqual((rc, str(e).split(":")[0], self.stands()), (3, "CANNOT_PRINT", True))
        self.assertEqual(self.stop()[0], 0)

    def test_the_exit_of_the_program(self):
        text = Path(sr.__file__).read_text()
        self.assertEqual(len(re.findall(r"raise SystemExit\(e\.exit\)", text)), 1)
        self.assertEqual(sr.Refused("X").exit, 2)

    def test_damage(self):
        """A run whose files are gone is stopped, and the records cannot be written: 3, and what to do is said; not `again until it answers 0`."""
        (self.run / "rec-0002.json").unlink()
        rc, said, e = self.stop()
        self.assertEqual((rc, e), (3, None))
        last = json.loads(said.strip().splitlines()[-1])
        self.assertEqual(last["run"], "STOPPED")
        self.assertIn("changes nothing until then", last["next"])
        self.assertIs(sr.status(self.run)["stopped"], True)


if __name__ == "__main__":
    unittest.main()
