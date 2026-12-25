"""Round 23, N16 (rt-revenant f4_go_twice): a one-time step gets GO once, also when the run directory and the keychain are put back from a backup made between two tries.
Every claim of such a step needs the prepared bytes that made it, and every try makes a claim of its own. Synthetic data only."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22_proof as proof  # noqa: E402

GONE = proof.GONE


class PutBack(proof.Once):
    def look(self):
        return {p.name: p.read_bytes() for p in self.run.iterdir() if p.is_file()}, self.items()

    def back(self, backup):
        for p in self.run.iterdir():
            p.unlink()
        for name, data in backup[0].items():
            (self.run / name).write_bytes(data)
            os.chmod(self.run / name, 0o600)
        self.put_items(backup[1])

    def cut_off(self, step, files):
        with patch.object(self.ks, "set_head", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
            self.assertEqual(self.act(step, files), "KEYSTORE_WRITE_FAILED")

    def claims(self, step):
        return sum(step in p.read_text() for p in (self.root / ".gate5-evidence-used").iterdir())

    def test_a_backup_between_two_tries(self):
        """The second try with newer files, and with the very same ones."""
        for step in self.ONE_TIME:
            for second in ("newer files", "the same files"):
                with self.subTest(step=step, second=second):
                    self.ready(step)
                    self.go = 0
                    self.cut_off(step, self.files)
                    backup, before = self.look(), self.claims(step)
                    self.act(step, self.files if second == "the same files" else self.argv(step))
                    self.assertEqual(self.go, 1)
                    self.assertGreater(self.claims(step), before)  # the try left a trace of its own
                    self.back(backup)
                    for files in (self.files, self.argv(step)):
                        self.assertRegex(self.act(step, files), "^(%s%s|EVIDENCE_REGISTRY_MISSING)$" % (GONE, step))
                    self.assertEqual(self.go, 1)

    def test_any_number_of_tries_that_were_cut_off(self):
        """The honest way: nothing was started, all their bytes are there, and the next begin goes on; then none of the bytes is left."""
        for step in self.ONE_TIME:
            self.ready(step)
            self.go = 0
            for files in (self.files, self.files, self.argv(step), self.files):
                self.cut_off(step, files)
                self.assertEqual(self.status()[1]["stopped"], False)
            self.assertEqual(self.act(step, self.argv(step)) in (None, "dead"), True)
            self.assertEqual(self.go, 1)
            self.assertEqual([p.name for p in self.run.iterdir() if ".new-" in p.name], [])

    def test_bytes_of_one_try_taken_away(self):
        """One of two tries has lost its bytes: whether that one was cut off or got GO nobody can say any more."""
        for step in self.ONE_TIME:
            self.ready(step)
            self.go = 0
            self.cut_off(step, self.files)
            first = {p.name for p in self.run.iterdir() if ".new-" in p.name}
            self.cut_off(step, self.files)
            second = {p.name for p in self.run.iterdir() if ".new-" in p.name} - first
            self.assertEqual((len(first), len(second)), (1, 1))
            (self.run / second.pop()).unlink()
            self.assertEqual((self.act(step, self.files), self.go), (GONE + step, 0))


for _n in [n for n in dir(PutBack) if n.startswith("test_") and n not in vars(PutBack)]:
    setattr(PutBack, _n, None)

if __name__ == "__main__":
    unittest.main()
