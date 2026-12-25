"""Round 23, N4 (rt-inquisitor p51_stop_again, rt-splitsecond race_stop_again) and N11 (rt-siphon stop_slow): what `stop` answers. 0: stopped, nothing left to write, whichever
command wrote it. 3: it holds, give it again. Synthetic data only."""
import contextlib
import io
import json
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

refused, STEP = r18.refused, "backup-proof"
BEFORE = landed.STEPS[:landed.STEPS.index(STEP)]


class Answers(r18.Base):
    def stop(self):
        """(exit status, what was typed, the lines it printed)."""
        typed, out = [], io.StringIO()
        with patch.object(sr, "confirm", typed.append), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            sr._reset_snapshot()
            rc = sr.main(["stop", "--run", str(self.run)])
        return rc, len(typed), [json.loads(x) for x in out.getvalue().splitlines()]

    def files(self):
        return {p.name: p.read_bytes() for p in self.run.iterdir()}

    def test_again_after_a_stop(self):
        self.new_run(*BEFORE, begun=STEP)
        self.assertEqual(self.stop()[:2], (0, 1))
        before = self.files(), json.dumps(vars(self.ks), default=str)
        for _ in range(3):
            rc, typed, said = self.stop()
            self.assertEqual((rc, typed, said[-1]["run"]), (0, 0, "STOPPED"))
            self.assertIn("nothing_left_to_write", said[-1])
        self.assertEqual((self.files(), json.dumps(vars(self.ks), default=str)), before)

    def test_the_other_command_wrote_the_records(self):
        """3 beside a close that waits at its question; the close ends the run; the same `stop` answers 0, not a refusal."""
        self.new_run(*BEFORE, begun=STEP)
        first = []

        def confirm(phrase):
            first.append(self.stop()[0])
        with patch.object(sr, "confirm", confirm):
            self.assertIsNotNone(refused(self.close, STEP, rs.att(STEP)))
        self.assertEqual((first, self.status_of(STEP)), ([3], "FAIL"))
        self.assertEqual([self.stop()[0] for _ in range(3)], [0, 0, 0])

    def test_something_is_left(self):
        """The records are missing: it asks, writes it, and answers 0; only then nothing is left."""
        self.new_run(*BEFORE, begun=STEP)
        self.stop_file.touch()
        self.assertTrue(sr.status(self.run)["stopped"])  # by its file, the marker and the latch; no record yet
        rc, typed, said = self.stop()
        self.assertEqual((rc, typed, self.status_of(STEP)), (0, 1, "FAIL"))
        self.assertNotIn("nothing_left_to_write", said[-1])
        self.assertIn("nothing_left_to_write", self.stop()[2][-1])

    def test_a_key_store_that_is_too_slow(self):
        """The load gets no answer in time: the stop holds, 3, and the second `stop` writes the records."""
        for call in ("get_dir", "get_head", "get_key"):
            with self.subTest(call):
                rs.restart(self)
                self.new_run(*BEFORE, begun=STEP)
                n = len(self.files())
                with patch.object(self.ks, call, side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
                    rc, typed, said = self.stop()
                self.assertEqual((rc, typed), (3, 1))
                self.assertIn("give `stop` again until it answers 0", said[-1]["next"])  # said when the stop is written, not before
                self.assertEqual((self.status_of(STEP), sr.status(self.run)["stopped"]), ("UNKNOWN", True))
                self.assertLessEqual(len(self.files()), n + 1)  # the STOP file
                self.assertEqual(self.stop()[0], 0)
                self.assertEqual(self.status_of(STEP), "FAIL")
                self.assertEqual(self.stop()[:2], (0, 0))

    def test_a_run_whose_files_are_gone(self):
        """No record can be written while they are gone: 3, always the same; with the file back, 0 (round 26)."""
        self.new_run(*BEFORE, begun=STEP)
        rec = self.run / "rec-0002.json"
        kept = rec.read_bytes()
        rec.unlink()
        self.assertEqual((self.stop()[0], self.stop()[0]), (3, 3))
        rec.write_bytes(kept)
        self.assertEqual(self.stop()[0], 0)


if __name__ == "__main__":
    unittest.main()
