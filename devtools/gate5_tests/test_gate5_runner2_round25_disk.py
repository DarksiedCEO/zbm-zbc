"""Round 25, second part: what a disk or a key store that does not answer may cost, and into which directory `stop` writes. The runner's own commands. Synthetic data only."""
import ast
import contextlib
import errno
import fcntl
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round19_stop as r19  # noqa: E402

refused = r18.refused


class NoAnswer(r18.Base):
    @contextlib.contextmanager
    def one_fails(self, at, seen):
        """Call number `at` of those that look at the run directory, or at something in it, gets no answer; every other one does."""
        run = str(self.run)

        def watched(name, real):
            def call(path, *a, **k):
                p = os.fspath(path) if not isinstance(path, int) else (run if path in sr._HELD_DIRS.get(sr.lock_of(run), ()) else "")
                if str(p).startswith(run):
                    seen.append(name)
                    if len(seen) == at:
                        raise OSError(errno.EIO, "x")
                return real(path, *a, **k)
            return call
        with rs.disk(open=watched("open", os.open), stat=watched("stat", os.stat), lstat=watched("lstat", os.lstat), listdir=watched("listdir", os.listdir)):
            yield

    def looks(self, act):
        seen = []
        with self.one_fails(None, seen):
            act()
        return len(seen)

    def test_one_look_without_an_answer_is_not_another_directory(self):
        """rt-blackout BLACKOUT-4."""
        def begin():
            return refused(self.call, "begin", "merge")
        self.new_run("baseline", "decisions", "production-branch-repoint")
        n, got = self.looks(begin), set()
        self.assertGreater(n, 20)
        for at in range(1, n + 1):
            self.new_run("baseline", "decisions", "production-branch-repoint")
            with self.one_fails(at, []):
                code = begin()
            got.add((code or "").split(":")[0])
            self.assertNotIn("ANOTHER", code or "", at)
            self.assertNotEqual((code or "").split(":")[0], "RUN_DIR_NOT_BOUND_TO_MANIFEST", at)
            self.assertIs(sr.status(self.run)["stopped"], False, (at, code))
        self.assertIn("RUN_DIR_UNREADABLE", got)

    def test_stop_always_asks(self):
        """rt-blackout BLACKOUT-5: whichever look gets no answer, the question is asked, and after the phrase the run is stopped."""
        def prepare():
            self.new_run("baseline", begun="decisions")
            (self.run / (".tmp-" + "a" * 32)).write_bytes((self.run / "manifest.json").read_bytes())  # something to clear away

        def stop():
            asked = []
            with patch.object(sr, "confirm", asked.append), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return refused(sr.main, ["stop", "--run", str(self.run)]), asked
        prepare()
        n = self.looks(stop)
        self.assertGreater(n, 20)
        for at in range(1, n + 1):
            prepare()
            with self.one_fails(at, []):
                code, asked = stop()
            self.assertEqual(len(asked), 1, (at, code))
            self.assertIs(sr.status(self.run)["stopped"], True, (at, code))
        prepare()
        self.assertEqual(stop()[0], None)
        self.assertEqual([p.name for p in self.run.iterdir() if p.name.startswith(".tmp-")], [])  # and it still clears away


class TwoDirectories(r18.Base):
    def test_stop_writes_only_where_it_asked(self):
        """rt-splitsecond S2: another command holds run A; while the question about A waits, A and B change places. B is never stopped, A is."""
        for moved in (False, True):
            self.new_run("baseline", begun="decisions")
            a, ks = self.run, self.ks
            self.run = a.with_name("other-" + a.name)
            self.run.mkdir(mode=0o700)
            rs.chain_pass(self.run, self.plan, "baseline")
            b, aside = self.run, a.with_name("aside")

            def swap(a=a, b=b, aside=aside):
                a.rename(aside)
                b.rename(a)
                aside.rename(b)
            fd = os.open(a, os.O_RDONLY | os.O_DIRECTORY)  # the other command: its lock, in no table of this process
            asked = []

            def ask(phrase, moved=moved, swap=swap):
                asked.append(phrase)
                if moved:
                    swap()
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                with patch.object(sr, "confirm", ask), patch.object(sr, "WRITER_LOCK_WAIT_SECONDS", 0.0), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    sr.main(["stop", "--run", str(a)])
            finally:
                os.close(fd)
            if moved:
                swap()
            ids = [json.loads((d / "manifest.json").read_text())["run_id"] for d in (a, b)]
            self.assertEqual(asked, ["STOP " + ids[0][:8]])
            self.assertEqual([sr.status(d)["stopped"] for d in (a, b)], [True, False], moved)
            self.assertEqual([(d / "STOP").exists() for d in (a, b)], [True, False], moved)
            self.assertEqual((ks.get_stop(ids[0]) is not None, ks.get_stop(ids[1])), (True, None))


class TheTwoTables(unittest.TestCase):
    """The merge of two lanes left `opened` with another key than every reader: the directory it held open was found by nobody."""

    def test_only_these_functions_touch_them_and_with_one_key(self):
        tree, uses, keys = ast.parse((TESTS.parents[1] / "deploy/gate5/sitting_runner.py").read_text()), {}, []

        def walk(node, where):
            for n in ast.iter_child_nodes(node):
                if isinstance(n, ast.Name) and n.id in ("_HELD_DIRS", "_BOUND") and where:
                    uses.setdefault(where, set()).add(n.id)
                if isinstance(n, ast.Subscript) and getattr(n.value, "id", "") in ("_HELD_DIRS", "_BOUND"):
                    keys.append(n.slice)
                if isinstance(n, ast.Call) and getattr(getattr(n.func, "value", None), "id", "") in ("_HELD_DIRS", "_BOUND"):
                    keys.append(n.args[0])
                if isinstance(n, ast.Compare) and getattr(n.comparators[0], "id", "") in ("_HELD_DIRS", "_BOUND"):
                    keys.append(n.left)
                walk(n, n.name if isinstance(n, (ast.FunctionDef, ast.ClassDef)) else where)
        walk(tree, "")
        self.assertEqual(uses, {"holds": {"_HELD_DIRS"}, "hold": {"_HELD_DIRS"}, "held": {"_HELD_DIRS"}, "inside": {"_HELD_DIRS"}, "let_go": {"_HELD_DIRS", "_BOUND"}, "prove_bound": {"_BOUND"},
                                "proven_bound": {"_BOUND"}})
        self.assertGreater(len(keys), 7)
        self.assertEqual([ast.unparse(k) for k in keys if not (isinstance(k, ast.Call) and getattr(k.func, "id", "") == "lock_of")], [])

    def test_what_is_held_open_is_found(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "run"
            d.mkdir()
            with sr.opened(d):
                self.assertTrue(sr.holds(d))
                self.assertIs(type(sr.held(d)), int)
                d.rename(Path(t) / "moved")
                d.mkdir()
                self.assertTrue(sr.write_stop(d, "stop", "x"))
            self.assertEqual([(Path(t) / n / "STOP").exists() for n in ("moved", "run")], [True, False])
            self.assertFalse(sr.holds(d))


class Name(r18.Base):
    def test_a_name_that_no_later_command_could_read(self):
        """rt-puppeteer PUP-3."""
        for bad in ("\u200b", "\u00ad", "\ufeff", "\u2060", "\u200e"):
            self.run = self.root / ("run" + bad + "1")
            self.run.mkdir(mode=0o700)
            for act in (("init",), ("begin", "baseline")):
                before = (dict(self.ks.keys), dict(self.ks.dirs))
                self.assertEqual(refused(self.call, *act), "RUN_DIR_NAME_CANNOT_BE_READ_AGAIN", (ascii(bad), act))
                self.assertEqual((list(self.run.iterdir()), dict(self.ks.keys), dict(self.ks.dirs)), ([], *before))
        for good in ("plain", "r\u00e9union"):
            self.run = self.root / good
            self.run.mkdir(mode=0o700)
            self.assertIsNone(refused(self.call, "init"), good)
            self.assertIs(sr.status(self.run)["stopped"], False)


class SilentKeyStore(r19.SittingOne):
    def test_no_answer_about_the_latch_of_sitting_1_ends_nothing(self):
        """rt-mutagen m477: each question about sitting 1's latch once without an answer: a plain refusal; the same command again goes on."""
        self.bound(upto="capacity")
        rid, real = json.loads((self.run / "manifest.json").read_text())["run_id"], self.ks.get_stop
        said = []
        for at in range(1, 4):
            n = [0]

            def get_stop(r, at=at, n=n):
                n[0] += r == rid
                if r == rid and n[0] == at:
                    raise sr.Refused("KEYSTORE_READ_FAILED")
                return real(r)
            with patch.object(self.ks, "get_stop", get_stop), patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")):
                said.append(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"))
            self.assertEqual([sr.status(d)["stopped"] for d in (self.d, self.run)], [False, False], (at, said))
            self.assertIsNone(real(rid))
        self.assertIn("KEYSTORE_READ_FAILED", " ".join(said))
        self.assertNotIn("STOPPED", " ".join(said))
        self.assertIsNone(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"))

    def test_an_anchor_that_is_none(self):
        """rt-mutagen m349: a value that is no anchor of a directory, once: nothing is closed on it; then the same command passes."""
        self.new_run = lambda *h, begun=None: r18.Base.new_run(self, *h, begun=begun)
        self.new_run("baseline", begun="decisions")
        real, n = self.ks.get_dir, [0]

        def get_dir(i):
            v = real(i)
            n[0] += v is not None
            return v[:-1] + "z" if v is not None and n[0] == 1 else v
        with patch.object(self.ks, "get_dir", get_dir):
            self.assertEqual(refused(self.call, "close", "decisions", "--result", "PASS"), "RUN_DIR_ANCHOR_INVALID")
        self.assertEqual((self.status_of("decisions"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
        self.assertIsNone(refused(self.call, "close", "decisions", "--result", "PASS"))


for _n in [n for n in dir(SilentKeyStore) if n.startswith("test") and n not in vars(SilentKeyStore)]:
    setattr(SilentKeyStore, _n, None)

if __name__ == "__main__":
    unittest.main()
