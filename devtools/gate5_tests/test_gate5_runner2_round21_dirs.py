"""Round 21, item E (rt-labyrinth swapped_dir, rt-inquisitor p23, rt-blackout p4): damage means THIS run's records. A directory that is not
the run's, whatever it holds, is a plain refusal and leaves no mark; the original, put back, goes on. Synthetic data only."""
import contextlib
import io
import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402

refused = r18.refused
BACK = "RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR"
HALF = "INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY"
BEFORE = ("baseline", "decisions", "production-branch-repoint", "merge", "new-resources", "closed-configuration")


class Swapped(r18.Base):
    def setUp(self):
        super().setUp()
        self.new_run(*BEFORE[:3], begun="merge")
        self.enterContext(patch.object(sr, "open_blockers", lambda n: []))
        self.aside = self.root / "aside"

    def older_backup(self):
        """The records of the run as they were some steps ago."""
        shutil.copytree(self.aside, self.run)
        for f in sorted(self.run.glob("rec-*.json"))[-2:]:
            f.unlink()

    def current_backup(self):
        shutil.copytree(self.aside, self.run)

    def other_runs(self):
        """Another run's whole directory."""
        here, self.run = self.run, self.root / ("other-" + uuid.uuid4().hex)
        self.run.mkdir(mode=0o700)
        self.history("baseline")
        self.run.rename(here)
        self.run = here

    def empty(self):
        self.run.mkdir(mode=0o700)

    def foreign(self):
        self.empty()
        (self.run / ".DS_Store").touch()

    def with_a_leftover(self):
        self.empty()
        (self.run / (".tmp-" + "0" * 32)).touch()

    WAYS = {"empty": empty, "foreign file": foreign, "a crash leftover": with_a_leftover, "older backup": older_backup, "current backup": current_backup, "another run": other_runs}

    def commands(self):
        stop = ["stop", "--run", str(self.run), "--plan", str(self.plan)]
        return {"status": lambda: (self.status()[1]["chain"].removeprefix("INVALID:"), self.status()[1]["stopped"])[0],
                "init": lambda: refused(self.call, "init"), "begin": lambda: refused(self.call, "begin", "merge"),
                "close": lambda: refused(self.call, "close", "merge", "--result", "PASS"),
                "close FAIL": lambda: refused(self.call, "close", "merge", "--result", "FAIL"), "stop": lambda: self.typed(False, stop)}

    def typed(self, right, argv):
        with patch.object(sr, "confirm", (lambda p: None) if right else lambda p: sr.need(False, BACK)), contextlib.redirect_stdout(io.StringIO()):
            return refused(sr.main, argv)

    def test_every_way_with_every_command_and_then_the_original(self, ways=36):
        """After the repoint, with merge begun: each other directory in the run's place, seen by each command."""
        n = 0
        for way, make in self.WAYS.items():
            for command in self.commands():
                with self.subTest(way=way, command=command):
                    self.run.rename(self.aside)
                    make(self)
                    self.assertEqual(self.commands()[command](), BACK)
                    self.assertFalse(rs.stop_marker(self.root, self.run).exists())
                    shutil.rmtree(self.run)
                    self.aside.rename(self.run)
                    rc, st = self.status()
                    self.assertEqual((rc, st["stopped"], st["chain"]), (0, False, "VALID"))
                    n += 1
        self.assertEqual(n, ways)
        import test_gate5_runner2 as T
        self.assertIsNone(refused(self.close, "merge", rs.merge_evidence(T.readback())))  # the honest close, after all of it

    def test_the_typed_stop_stops_the_run_whose_place_it_is(self):
        """Round 22 (K10): the run is known by its place; the other directory gets no STOP file."""
        for make in (Swapped.empty, Swapped.current_backup, Swapped.other_runs):
            rs.restart(self)
            self.run.rename(self.aside)
            make(self)
            self.assertIsNone(self.typed(True, ["stop", "--run", str(self.run)]))
            self.assertFalse(self.stop_file.exists())
            shutil.rmtree(self.run)
            self.aside.rename(self.run)
            self.assertIs(self.status()[1]["stopped"], True)
            self.assertEqual(refused(self.call, "close", "merge", "--result", "PASS"), "RUN_STOPPED")

    def test_while_another_directory_is_there_status_does_not_know(self):
        self.run.rename(self.aside)
        self.empty()
        rc, st = self.status()
        self.assertEqual((rc, st["stopped"], st["steps"][0]["status"]), (2, "UNKNOWN", "NOT_STARTED"))

    def test_a_stop_file_counts_wherever_it_is(self):
        """It cannot be told from a person's stop."""
        self.run.rename(self.aside)
        self.empty()
        self.stop_file.touch()
        self.assertIs(self.status()[1]["stopped"], True)
        shutil.rmtree(self.run)
        self.aside.rename(self.run)
        self.assertEqual(refused(self.call, "close", "merge", "--result", "PASS"), "RUN_STOPPED")

    def test_a_run_directory_that_was_emptied_is_no_other_answer(self):
        """The manifest and every record deleted in the run's own directory: nothing goes on, nothing is marked: it cannot be told from another one."""
        kept = {f.name: f.read_bytes() for f in self.run.iterdir()}
        for f in self.run.iterdir():
            f.unlink()
        self.assertEqual(refused(self.call, "begin", "merge"), "MANIFEST_MISSING")  # round 22: the key store knows the directory by its inode
        for n, data in kept.items():
            (self.run / n).write_bytes(data)
        self.assertEqual(self.status()[0], 0)


class Init(r18.Base):
    def test_a_leftover_name_of_the_manifest_is_no_lost_write(self):
        for errors in (1, 2, 5):
            with self.subTest(errors=errors):
                self.new_run()
                real, left = os.unlink, [errors]

                def unlink(p, *a, real=real, left=left, **k):
                    if ".tmp-" in str(p) and left[0]:
                        left[0] -= 1
                        raise OSError(5, "x")
                    return real(p, *a, **k)
                with rs.disk(unlink=unlink):
                    self.assertIsNone(refused(self.call, "init"))
                self.assertEqual((self.status()[0], self.status()[1]["chain"]), (0, "VALID"))
                self.assertIsNone(refused(self.call, "begin", "baseline"))

    def test_another_leftover_still_is(self):
        self.new_run("baseline")
        (self.run / (".tmp-" + "0" * 32)).write_text("x")
        self.assertEqual((self.status()[1]["chain"], self.status()[1]["stopped"]), ("INVALID:RUN_DIR_UNEXPECTED_ENTRY", "UNKNOWN"))

    def test_an_init_that_stopped_half_way(self):
        self.new_run()
        with patch.object(sr.os, "link", side_effect=OSError(28, "x")):
            self.assertEqual(refused(self.call, "init"), HALF + ":OSError")
        for argv in (("init",), ("begin", "baseline")):
            self.assertEqual(refused(self.call, *argv), HALF)
        self.assertFalse(rs.stop_marker(self.root, self.run).exists())


class SittingOne(r11.Admission):
    def test_its_directory_replaced_for_a_while(self):
        """An admission run that meets another directory in sitting 1's place refuses, and goes on with the original."""
        self.run = self.root / "one"
        self.run.mkdir(mode=0o700)
        ids = self.complete_sitting1()
        one = self.run
        plan, _ = self.admission_plan(ids)
        d = self.adm_dir()
        self.init_adm(plan, d, one)
        for fill in (lambda: None, lambda: shutil.copytree(self.root / "aside", one, dirs_exist_ok=True)):
            one.rename(self.root / "aside")
            one.mkdir(mode=0o700)
            fill()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(refused(self.call, "begin", "baseline", run=d, plan=plan), "SITTING1_" + BACK)
            shutil.rmtree(one)
            (self.root / "aside").rename(one)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual((sr.status(d)["stopped"], sr.status(d)["sitting1"]), (False, "VALID"))
        self.assertIsNone(refused(self.call, "begin", "baseline", run=d, plan=plan))


if __name__ == "__main__":
    unittest.main()
