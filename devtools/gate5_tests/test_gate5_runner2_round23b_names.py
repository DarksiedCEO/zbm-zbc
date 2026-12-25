"""Round 23, N8 (rt-inquisitor p53_which_file): every kind of damage to a run names the file, or the item of the key store, at `status` and at every command. Synthetic data only."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402

RECORD, MANIFEST = "rec-0002.json", "manifest.json"
KEY, HEAD, ANCHOR = "the key of this run", "the chain head of this run", "the anchor of this directory"


class Names(r18.Base):
    def link(self, f):
        f.rename(self.root / "kept")
        f.symlink_to(self.root / "kept")

    def damage(self, what):
        r, m, ks = self.run / RECORD, self.run / MANIFEST, self.ks
        {"record cut": lambda: r.write_bytes(b"{"), "record gone": r.unlink, "record empty": lambda: r.write_bytes(b""), "record grown": lambda: r.write_bytes(r.read_bytes() + b" " * 2 ** 24),
         "record a directory": lambda: (r.unlink(), r.mkdir()), "record a link": lambda: self.link(r), "manifest a link": lambda: self.link(m),
         "manifest grown": lambda: m.write_bytes(m.read_bytes() + b" " * 2 ** 24), "manifest gone": m.unlink, "the key gone": ks.keys.clear, "the head gone": ks.heads.clear,
         "the anchor gone": ks.dirs.clear, "all three gone": lambda: (ks.keys.clear(), ks.heads.clear(), ks.dirs.clear())}[what]()

    def test_each(self):
        for how, word, name in (
                ("record cut", "file", RECORD), ("record gone", "file", RECORD), ("record empty", "file", RECORD), ("record grown", "file", RECORD), ("record a directory", "file", RECORD),
                ("record a link", "could_not_be_read", RECORD), ("manifest a link", "could_not_be_read", MANIFEST), ("manifest grown", "file", MANIFEST), ("manifest gone", "file", MANIFEST),
                ("the key gone", "not_in_the_key_store", [KEY]), ("the head gone", "not_in_the_key_store", [HEAD]), ("the anchor gone", "not_in_the_key_store", [ANCHOR]),
                ("all three gone", "not_in_the_key_store", [ANCHOR, KEY, HEAD])):
            with self.subTest(how):
                rs.restart(self)
                self.new_run("baseline", "decisions", "production-branch-repoint")
                self.damage(how)
                st = sr.status(self.run)
                self.assertEqual(st["stopped"], "UNKNOWN")
                self.assertIn(name, [x.get(word) for x in st["repair"]])
                for argv in (["begin", "merge"], ["close", "merge", "--result", "PASS"]):
                    with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(sr.Refused) as e:
                        self.call(*argv)
                    self.assertIn(name, [x.get(word) for x in e.exception.more], argv)
                self.assertNotIn("kept", json.dumps(st))
                self.assertFalse(self.stop_file.exists())

    def test_the_run_goes_on_when_the_link_is_the_file_again(self):
        self.new_run("baseline", "decisions", "production-branch-repoint")
        f = self.run / RECORD
        self.link(f)
        self.assertEqual(sr.status(self.run)["chain"], "INVALID:RECORD_UNREADABLE")
        f.unlink()
        (self.root / "kept").rename(f)
        self.assertEqual((sr.status(self.run)["chain"], sr.status(self.run)["stopped"]), ("VALID", False))


if __name__ == "__main__":
    unittest.main()
