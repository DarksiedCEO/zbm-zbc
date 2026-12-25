"""Round 26, rt-blackout BLACKOUT-1: a file that could not be read is neither foreign nor missing. The bytes that prove that a one-time step was cut off, and not begun, survive every failed look at them, and the
same command then begins the step. Synthetic data only."""
import errno
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round23b_once as b_once  # noqa: E402


class Unread(b_once.PutBack):
    def test_one_look_without_an_answer(self):
        """Each open, fstat and read of the prepared bytes in the next begin, once: no answer. Nothing is lost by it, nobody is told of a loss, and the next begin gives GO, once."""
        for step in self.ONE_TIME:
            self.ready(step)
            self.go = 0
            self.cut_off(step, self.files)
            kept, clock = (self.look(), {p.name: p.read_bytes() for p in sr.registry_dir().iterdir()}), self.clock[0]
            self.assertTrue([n for n in kept[0][0] if sr.PREPARED.fullmatch(n)])
            for call in ("open", "fstat", "read"):
                at = hit = 1
                while hit:
                    self.back(kept[0])
                    for p in sr.registry_dir().iterdir():
                        p.unlink() if p.name not in kept[1] else None
                    self.clock[0], self.go = clock, 0
                    got, hit = self.with_one_failure(step, call, at)
                    if hit and not self.go:
                        with self.subTest(step=step, call=call, at=at):
                            self.assertNotIn("RECORD_IS_GONE", str(got))
                            self.assertNotIn("RECORD_IS_GONE", self.status()[1]["registry"])
                            self.assertIn(self.act(step, self.files), (None, "dead"))
                            self.assertEqual(self.go, 1)
                    at += 1
                self.assertGreater(at, 2, call)

    def with_one_failure(self, step, call, at):
        """(what the begin says, whether the at-th such call was reached)."""
        fds, n, real = set(), [0], {"open": os.open, "fstat": os.fstat, "read": os.read, "close": os.close}

        def fails():
            n[0] += 1
            if n[0] == at:
                raise OSError(errno.EIO, "x")

        def opened(p, *a, **k):
            ours = ".new-" in str(p) and not a[0] & os.O_CREAT
            if ours and call == "open":
                fails()
            fd = real["open"](p, *a, **k)
            if ours:
                fds.add(fd)
            return fd

        def asked(name):
            def f(fd, *a):
                if fd in fds and call == name:
                    fails()
                return real[name](fd, *a)
            return f

        def close(fd):
            fds.discard(fd)
            return real["close"](fd)
        with patch.multiple(sr.os, open=opened, fstat=asked("fstat"), read=asked("read"), close=close):
            got = self.act(step, self.files)
        return got, n[0] >= at

    def test_a_link_and_a_foreign_file_stay(self):
        """What is not proven to be the runner's own is not removed either."""
        step = self.ONE_TIME[0]
        self.ready(step)
        self.go = 0
        for name, make in ((".new-" + "a" * 32, lambda p: p.write_text("{}")), (".new-" + "b" * 32, lambda p: p.symlink_to("nowhere")), (".new-" + "c" * 32, lambda p: p.write_text(json.dumps({"step": step, "status": "UNKNOWN"})))):
            make(self.run / name)
        self.act(step, self.files)
        self.assertEqual(self.go, 1)
        self.assertEqual(sorted(n for n in os.listdir(self.run) if n.startswith(".new-")), [".new-" + x * 32 for x in "abc"])


for _n in [n for n in dir(Unread) if n.startswith("test") and n not in vars(Unread)]:
    setattr(Unread, _n, None)

if __name__ == "__main__":
    unittest.main()
