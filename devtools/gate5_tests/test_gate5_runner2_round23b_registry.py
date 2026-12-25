"""Round 23, N18 (rt-blackout q3_registry_dir_sync) and N22 (rt-splitsecond race_first_claim): the very first claim of evidence on a Mac. Synthetic data only."""
import errno
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402

refused, STEPS = r18.refused, landed.STEPS
HOLDS = "import fcntl, os, sys, time\nfd = os.open(sys.argv[1], os.O_RDONLY)\nfcntl.flock(fd, fcntl.LOCK_EX)\nprint('locked', flush=True)\nsys.stdin.read()\n"


class First(landed.Landed):
    test_every_operator_step = test_decisions = None

    def setUp(self):
        super().setUp()
        self.reg = self.root / ".gate5-evidence-used"
        self.never()

    def never(self):
        shutil.rmtree(self.reg, ignore_errors=True)
        self.ks.registry.clear()

    def claim(self, n):
        return refused(sr.claim_evidence, "%064x" % n, "a-run", "merge", self.ks)

    def test_the_directory_that_holds_it_is_synced_before_the_anchor(self):
        """Also when another command made the directory and was killed right after it; later claims do not need it."""
        log, real, anchor = [], sr.credential_plan.to_disk, self.ks.set_registry
        inode = lambda fd: {os.stat(self.root).st_ino: "above", os.stat(self.reg).st_ino: "registry"}.get(os.fstat(fd).st_ino, "file")  # noqa: E731
        with patch.object(sr.credential_plan, "to_disk", lambda fd: (log.append(inode(fd)), real(fd))[1]), patch.object(self.ks, "set_registry", lambda *a: (log.append("ANCHOR"), anchor(*a))[1]):
            for made_before in (False, True):
                self.never()
                if made_before:
                    self.reg.mkdir(mode=0o700)
                log.clear()
                self.assertIsNone(self.claim(1))
                self.assertEqual(log, ["file", "registry", "above", "ANCHOR"])
            log.clear()
            self.assertIsNone(self.claim(2))
            self.assertEqual(log, ["file", "registry", "ANCHOR"])

    def test_a_disk_that_does_not_take_it(self):
        """Then the key store knows nothing of it; the same claim again."""
        real = sr.fsync_dir

        def fsync_dir(p):
            if Path(p) == self.root.resolve():
                raise OSError(errno.EIO, "x")
            return real(p)
        with patch.object(sr, "fsync_dir", fsync_dir), self.assertRaises(OSError):
            sr.claim_evidence("%064x" % 1, "a-run", "merge", self.ks)
        self.assertEqual(self.ks.registry, {})
        with patch.object(sr, "fsync_dir", fsync_dir):  # nor by the next look, which finishes a claim that was cut off
            self.assertIsNone(refused(sr.registry_check, self.ks))
        self.assertEqual(self.ks.registry, {})
        self.assertIsNone(refused(sr.registry_check, self.ks))
        self.assertEqual(len(self.ks.registry), 1)
        self.assertIsNone(self.claim(2))

    def test_the_first_claim_of_another_run_in_between(self):
        """It makes its whole claim after this command saw no registry: at the wait for the lock, and at every read of the key store."""
        lock = sr.RegistryLock.locked

        def another():
            with patch.object(sr.RegistryLock, "locked", staticmethod(lock)):
                hit.append(self.claim(7))
        for at in ("the lock", "the key store"):
            self.never()
            hit = []

            def locked(d, hit=hit):
                if not hit:
                    another()
                return lock(d)
            if at == "the lock":
                with patch.object(sr.RegistryLock, "locked", staticmethod(locked)):
                    self.assertIsNone(self.claim(1))
                self.assertEqual(hit, [None])
                self.assertEqual(len(list(self.reg.iterdir())), 2)
            else:  # it holds the lock now: the other run waits, and is told to come again
                real = self.ks.get_registry

                def get(i, real=real, hit=hit):
                    if not hit:
                        hit.append(None)
                        hit.append(self.claim(7))
                    return real(i)
                with patch.object(self.ks, "get_registry", get), patch.object(sr, "REGISTRY_LOCK_WAIT_SECONDS", 0.1):
                    self.assertIsNone(self.claim(1))
                self.assertEqual(hit[1], "EVIDENCE_REGISTRY_BUSY")
                self.assertIsNone(self.claim(7))
        self.assertIsNone(refused(sr.registry_check, self.ks))

    def test_one_that_was_moved_away_is_still_seen(self):
        self.assertIsNone(self.claim(1))
        self.reg.rename(self.root / "away")
        self.assertEqual(self.claim(2), "EVIDENCE_REGISTRY_MISSING")
        self.assertFalse(self.reg.exists())

    def test_somebody_holds_the_directory_above(self):
        """Never an endless wait, and nothing is left open or made."""
        p = subprocess.Popen([sys.executable, "-c", HOLDS, str(self.root)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            p.stdout.readline()
            with patch.object(sr, "REGISTRY_LOCK_WAIT_SECONDS", 0.1):
                self.assertEqual(self.claim(1), "EVIDENCE_REGISTRY_BUSY")
            self.assertFalse(self.reg.exists())
        finally:
            p.communicate(timeout=20)
        self.assertIsNone(self.claim(1))


if __name__ == "__main__":
    unittest.main()
