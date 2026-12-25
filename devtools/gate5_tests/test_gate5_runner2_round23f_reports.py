"""Round 23, N30 (rt-counterfeit survivors.diff): reporting rules that could be taken out with the modules he chose green. Synthetic data only."""
import contextlib
import io
import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_running as run20  # noqa: E402
import test_gate5_runner2_round22_writer_end as writer_end  # noqa: E402

refused = r18.refused


class StatusOfAnAdmissionRun(r11.Admission):
    def test_a_manifest_that_is_not_proven_names_no_sitting_1(self):
        """What such a file names is not even asked: a stop of the run it names would be said of this one."""
        self.bound(upto="capacity")
        asked, real = [], sr.sitting1_binding
        f = self.d / "manifest.json"
        true = f.read_bytes()
        m = json.loads(true)
        with patch.object(sr, "sitting1_binding", lambda *a: (asked.append(a), real(*a))[1]):
            self.assertEqual((sr.status(self.d)["sitting1"], len(asked)), ("VALID", 1))
            f.write_bytes(sr.canonical({**m, "sitting1": {**m["sitting1"], "run_dir": str(self.root / "another")}}))
            st = sr.status(self.d)
            self.assertEqual((st["sitting1"], st["stopped"], st["stop_held_by"], len(asked)), ("NOT_READ", "UNKNOWN", [], 1))
            f.write_bytes(true)
            self.assertEqual((sr.status(self.d)["sitting1"], sr.status(self.d)["stopped"]), ("VALID", False))

    def test_a_sitting_1_that_changed_leaves_it_unknown(self):
        """Not stopped, and not "stopped: false" either: every begin and close refuses SITTING1_CHANGED."""
        self.bound(upto="capacity")
        real = sr._sitting1_read

        def read(d1, target):
            b = real(d1, target)
            return (dict(b[0], head_seq=b[0]["head_seq"] + 1), *b[1:])
        with patch.object(sr, "_sitting1_read", read):
            st = sr.status(self.d)
            self.assertEqual((st["sitting1"], st["stopped"], st["stop_held_by"]), ("BINDING_BROKEN:SITTING1_CHANGED", "UNKNOWN", []))
            self.assertEqual(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"), "SITTING1_CHANGED")
        self.assertIs(sr.status(self.d)["stopped"], False)


class StopWhereNoRunIs(r18.Base):
    def stop(self, d):
        """(the refusal or None, what was asked, the last line)."""
        asked, out = [], io.StringIO()
        with patch.object(sr, "confirm", asked.append), contextlib.redirect_stdout(out):
            no = refused(sr.main, ["stop", "--run", str(d)])
        lines = out.getvalue().splitlines()
        return no, asked, json.loads(lines[-1]) if lines else None

    def test_an_empty_directory(self):
        """A wrong path that exists: nothing says that a run was ever here, so nothing is asked and nothing is called stopped."""
        d = self.root / "never-a-run"
        d.mkdir(mode=0o700)
        self.assertEqual(self.stop(d), ("RUN_NOT_INITIALISED", [], None))
        self.assertEqual((list(d.iterdir()), rs.stop_marker(self.root, d).exists()), ([], False))
        gone = self.root / "no-such-directory"
        self.assertEqual(self.stop(gone), ("RUN_DIR_MODE_0700", [], None))
        self.assertEqual((gone.exists(), rs.stop_marker(self.root, gone).exists()), (False, False))

    def test_an_empty_directory_another_command_holds(self):
        """The way past the lock asks the owners; nobody owns it, so nothing is asked either."""
        d = self.root / "held"
        d.mkdir(mode=0o700)
        with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.0), sr.RunLock(d):
            self.assertEqual(self.stop(d), ("RUN_LOCKED", [], None))
        self.assertFalse(rs.stop_marker(self.root, d).exists())

    def test_a_directory_that_is_gone(self):
        """The marker and the latch hold it; no STOP file is claimed where there is no directory for it."""
        self.new_run("baseline")
        shutil.rmtree(self.run)
        no, asked, last = self.stop(self.run)
        self.assertEqual((no, len(asked), last["run"], last["held_by"]), (None, 1, "STOPPED", ["MARKER", "KEY_STORE"]))
        self.assertFalse(self.run.exists())


class TheLedgerOfTheOneShot(run20.Base):
    def test_one_that_was_never_deployed(self):
        """round22_writer_end shows one that is gone since the run saw it (judge_deployments says that). The run may never have seen one: the one-shot, which can be spent only once, asks it."""
        ev, run, now = self.at("compliance-commission", "commission_export")
        run20.svc(ev, "ledger")["latestDeployment"] = None
        real = sr.newest_seen
        with patch.object(sr, "newest_seen", lambda r, n: None if n == "ledger" else real(r, n)):
            self.assertEqual(self.verify("compliance-commission", "commission_export", ev, run, now), "DEPLOYMENT_GONE:ledger")


class SomethingIsLeft(writer_end.HowItEnds):
    def test_after_a_timeout(self):
        """The writer is killed for its time and its file says COMPLETE_HOLD: PASS only if nothing of its group is left that could still write."""
        for gone, end in ((True, (None, "PASS", False)), (False, ("FAIL", True))):
            asked = []
            got = self.run_it("hangs", patch.object(sr, "group_gone", lambda pid, gone=gone, asked=asked: (asked.append(pid), gone)[1]))
            self.assertEqual((got[-len(end):], len(asked)), (end, 1), got)


for _n in [n for n in dir(writer_end.HowItEnds) if n.startswith("test")]:
    setattr(SomethingIsLeft, _n, None)


if __name__ == "__main__":
    unittest.main()
