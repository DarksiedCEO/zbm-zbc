"""Red team 30, R30-REV-1, 2, 3 and 5: a kill in the write of any control file, any number of reopenings that break off, and an old command sent once more."""
import os
import signal
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

import _runtime_path  # noqa: F401
import leftover
import left_in_order as note
import metadata_retirement
import owner_rearm
import owner_state
import self_open
from five_owners import RUN, InAWorld, Owner
from owner_wire import MEMBERS, Refused, decode


class AKill(InAWorld):
    def killed(self, work, n, moment):
        """work in a process of its own that dies at the n-th write of a control file: before its first byte, or before the file is published. False if there are fewer writes."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            pid = os.fork()
        if pid == 0:
            code = 9
            try:
                seen, real = [], os.open if moment == "open" else os.replace

                def dies(first, *more, **kw):
                    if str(first).endswith(".tmp") and leftover.FOLDER not in str(first) and (moment == "replace" or more and more[0] & os.O_CREAT):
                        seen.append(1)
                        if len(seen) == n:
                            if moment == "open":
                                real(first, *more, **kw)
                            os.kill(os.getpid(), signal.SIGKILL)
                    return real(first, *more, **kw)
                if moment == "open":
                    os.open = dies
                else:
                    os.replace = dies
                work()
                code = 0
            finally:
                os._exit(code)
        status = os.waitpid(pid, 0)[1]
        self.assertTrue(os.WIFSIGNALED(status) or os.WEXITSTATUS(status) == 0, "the work itself broke")
        return os.WIFSIGNALED(status)

    def test_at_every_write_of_a_reopening(self):
        seen = set()
        for moment in ("open", "replace"):
            for n in range(1, 200):
                w = self.world()
                w.deploy("seo")
                if not self.killed(lambda w=w: self.assertEqual(w.reopen(), "OPENED"), n, moment):
                    break
                left = w.files("*.tmp")
                self.assertEqual(len(left), 1)
                seen.add(left[0])
                w.deploy()
                self.assertFalse(w.coordinate(), left)  # nothing opens by itself
                with patch.object(self_open, "begin", lambda c, by, left=left: self.fail(left)):
                    look = self_open.SelfOpen(w.c)
                    self.assertTrue(all(x.startswith("STAYS_SHUT_") for x in (look.look(), look.look())), left)
                self.assertEqual((w.reopen(), w.all_open(), w.files("*.tmp")), ("OPENED", True, ["%s/leftovers/1-%s" % tuple(left[0].rsplit("/", 1))]), left)
                self.assertEqual(w.coordinate(), True)  # and the doubt is over
                w.deploy(clean=True)
                self.assertEqual(w.reopen("ITSELF"), "OPENED")
            self.assertGreater(n, 60)
        wanted = {"coordinator/idle-rearm.json.tmp", "coordinator/run-before-rearm.json.tmp", "coordinator/run.tmp"}
        self.assertEqual(seen, wanted | {m + "/control/" + f for m in MEMBERS for f in ("idle-rearm.json.tmp", "owner-state.tmp", "journal-before-rearm.json.tmp")})

    def test_at_the_write_of_the_note_and_of_the_automatic_opening(self):
        for moment in ("open", "replace"):
            w = self.world()
            self.assertTrue(self.killed(lambda w=w: note.leave(w.owners["seo"], 5), 1, moment))
            w.deploy("seo")
            self.assertEqual((w.owners["seo"].left_in_order(), w.owners["seo"].journal.leftovers, w.reopen("ITSELF"), w.reopen()), (None, 1, "owner was not left in order", "OPENED"))
            w.deploy("seo", clean=True)
            look = self_open.SelfOpen(w.c)
            look.look()
            self.assertTrue(self.killed(look.look, 1, moment))
            self.assertIn("coordinator/self-open.json.tmp", w.files("*.tmp"))
            self.assertFalse(w.coordinate())
            self.assertEqual(self_open.SelfOpen(w.c).look(), "STAYS_SHUT_INTERRUPTED_WRITE")
            self.assertEqual((w.reopen("ITSELF"), w.reopen(), w.all_open()), ("interrupted write", "OPENED", True))

    def test_a_leftover_makes_an_older_note_worthless(self):
        w = self.world()
        w.deploy("seo", clean=True)
        self.assertIsNotNone(w.owners["seo"].left_in_order())
        (w.owners["seo"].root / "idle-rearm.json.tmp").write_text("{")
        w.deploy("seo")
        self.assertIsNone(w.owners["seo"].left_in_order())

    def test_at_the_write_of_a_run(self):
        w = self.world()
        for moment in ("open", "replace"):
            self.assertTrue(self.killed(lambda: w.c.update(schedule={"due": 1}), 1, moment))
            self.assertEqual((w.coordinate(), w.c.found_open()), (False, "INTERRUPTED_WRITE"))
            self.assertEqual((w.coordinate(), w.reopen(), w.coordinate()), (False, "OPENED", True))

    def test_at_the_first_write_of_a_service(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertTrue(self.killed(lambda: owner_state.Journal(root / "owner-state.json", "seo", "1" * 32), 1, "replace"))
            j = owner_state.Journal(root / "owner-state.json", "seo", "2" * 32)
            j.close()
            self.assertEqual((j.recovered, j.doc["boot"], j.leftovers), (False, "2" * 32, 1))


class EveryControlFile(unittest.TestCase):
    def test_in_every_folder_with_its_content(self):
        with tempfile.TemporaryDirectory() as d:
            root, order = Path(d), []
            names = ("advance.json.tmp", "completion.json.tmp", "notifications/notification.tmp", "incident-archive/slot-0.json.tmp", "repairs/x/repair.tmp", "typed-repair-original.tmp", "catalog-" + RUN + ".json.tmp")
            for n in names:
                (root / n).parent.mkdir(parents=True, exist_ok=True)
                (root / n).write_text(n)
            self.assertEqual(leftover.sweep(root, lambda found: order.append(len(found))), len(names))
            self.assertEqual((order, sorted(p.parent.name for p in root.rglob("*.tmp"))), ([len(names)], ["leftovers"] * leftover.KEPT))
            for p in (root / "leftovers").iterdir():
                self.assertEqual(p.read_text().rsplit("/", 1)[-1], p.name.split("-", 1)[1])
            self.assertEqual((leftover.sweep(root, lambda found: order.append(0)), len(order)), (0, 1))

    def test_a_failed_write_in_a_living_process(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x.json"
            metadata_retirement.save(path, {"a": 1})
            with patch.object(os, "fsync", side_effect=OSError(28, "full")), self.assertRaises(OSError):
                metadata_retirement.save(path, {"a": 2})
            self.assertEqual(decode(path.read_bytes()), {"a": 1})
            metadata_retirement.save(path, {"b": 3})
            self.assertEqual((decode(path.read_bytes()), decode((Path(d) / "leftovers/1-x.json.tmp").read_bytes())), ({"b": 3}, {"a": 2}))

    def test_what_is_no_file_is_not_touched(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.tmp").mkdir()
            with self.assertRaises(Refused):
                leftover.aside(Path(d) / "x.tmp")
            (Path(d) / "away").write_text("1")
            (Path(d) / "y.tmp").symlink_to(Path(d) / "away")
            self.assertTrue(leftover.aside(Path(d) / "y.tmp"))
            self.assertEqual((Path(d) / "away").read_text(), "1")


class ManyThatBreakOff(InAWorld):
    def test_any_number_of_them_ends_with_one_that_opens(self):
        for breaks in ("start", "strange"):
            w = self.world()
            w.deploy("ledger")
            w.owners["ledger"].breaks = "start"
            self.assertNotEqual(w.reopen(), "OPENED")
            for i in range(6):
                w.deploy(*(MEMBERS if i % 2 else ("ledger",)))
                w.owners["ledger"].breaks = breaks

                def strange(w=w):
                    if w.owners["ledger"].breaks == "strange":
                        raise Refused("another process in its container; end the open ssh session or deploy it again")
                with patch.object(owner_rearm, "require_fresh_namespace", strange):
                    self.assertNotEqual(w.reopen(), "OPENED")
            w.deploy()
            self.assertEqual((w.reopen(), w.all_open()), ("OPENED", True))

    def test_an_old_volume_is_still_refused(self):
        w = self.world()
        old = (w.owners["seo"].root / "owner-state.json").read_bytes()
        for _ in range(2):
            w.deploy("seo", clean=True)
            self.assertEqual(w.reopen(), "OPENED")
        w.owners["seo"].journal.close()
        (w.owners["seo"].root / "owner-state.json").write_bytes(old)
        w.owners["seo"] = Owner(w, "seo")
        self.assertEqual((w.reopen(), w.reopen("ITSELF")), ("the volume is not of the last reopening; contact the coordinator of this project first",) * 2)


class AnOldCommand(InAWorld):
    def test_after_a_reopening_only_the_new_run_begins(self):
        w = self.world()
        w.deploy("seo", clean=True)
        self.assertEqual(w.reopen("ITSELF"), "OPENED")
        j = w.owners["ledger"].journal  # it did not restart: its boot is the old one
        for action in ("start", "publish", "close"):
            with self.assertRaisesRegex(Refused, "different run cannot replace history"):
                j.begin(RUN, RUN + ":ledger:" + action + ":1", action)
        run = w.c.doc["run"]
        self.assertNotEqual(run, RUN)
        self.assertTrue(j.begin(run, run + ":ledger:close:1", "close"))


if __name__ == "__main__":
    unittest.main()
