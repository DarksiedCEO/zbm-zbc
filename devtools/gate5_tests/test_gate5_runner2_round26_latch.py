"""Round 26, rt-splitsecond R25-S1, S2, S3: a `stop` that only the key store took (the disk had no room) reaches the command that is running; a begin that such a stop cut off is not called begun; and a second
`stop`, left at its question, names the first. Synthetic data only."""
import contextlib
import errno
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
import test_gate5_runner2_round22_proof as proof  # noqa: E402

ITEMS = ("get_key", "get_head", "get_dir", "get_stop", "get_registry", "get_onetime", "set_head", "set_registry", "create_onetime")


@contextlib.contextmanager
def stop_at(ks, run_id, at, stop_file=None):
    """Before the at-th call of the key store another process sets the latch, and nothing on the disk; or puts a STOP file there, and nothing in the key store. Yields the names of the calls."""
    names = []

    def step(name, real):
        def call(*a, **k):
            names.append(name)
            if len(names) == at:
                ks.set_stop(run_id) if stop_file is None else stop_file.touch()
            return real(*a, **k)
        return call
    with patch.multiple(ks, **{n: step(n, getattr(ks, n)) for n in ITEMS}):
        yield names


class TheRunningCommand(proof.Once):
    def test_a_begin_of_a_one_time_step(self):
        """At every call of the key store: no GO and no go-ahead unless the stop came after the last look before it; the run is stopped, and a step that was cut off is not called begun."""
        for step in self.ONE_TIME:
            again, at, looks = self.once(step), 0, None
            while looks is None or at < looks:
                again()
                self.go, self.asked, at = 0, None, at + 1
                with stop_at(self.ks, json.loads((self.run / "manifest.json").read_text())["run_id"], at) as names:
                    got = self.begun(step, names)
                looks = len(names)
                if at > looks:  # it came after everything
                    break
                with self.subTest(step=step, at=at, of=looks):
                    last = max(i + 1 for i, n in enumerate(names[:self.asked]) if n == "get_stop")
                    self.assertEqual(self.go, int(at > last), (got, names))
                    st = self.status()[1]
                    self.assertEqual((st["stopped"], "RECORD_IS_GONE" in st["registry"]), (True, False), (got, st["registry"]))
            self.assertGreater(looks, 15)

    def test_a_stop_file_at_every_call(self):
        """R25-S2: whenever the STOP file lands, a one-time step that has no record is not called begun, and nobody is sent to look for a loss."""
        for step in self.ONE_TIME:
            again, at, looks = self.once(step), 0, None
            while looks is None or at < looks:
                again()
                self.go, self.asked, at = 0, None, at + 1
                with stop_at(self.ks, None, at, self.run / "STOP") as names:
                    got = self.begun(step, names)
                looks = len(names)
                if at > looks:
                    break
                with self.subTest(step=step, at=at, of=looks):
                    st = self.status()[1]
                    self.assertEqual((st["stopped"], st["registry"]), (True, "VALID"), (got, st))
            self.assertGreater(looks, 15)

    def begun(self, step, names):
        """The begin as it is, halts included. self.asked: how many calls there were when the writer got its GO (None: there was none)."""
        def writer(args, timeout, on_ready=None):
            if on_ready(3):
                self.go, self.asked = 1, len(names)
            raise sr.Refused("KEYSTORE_READ_FAILED")
        with patch.object(sr, "run_writer_process", writer), contextlib.redirect_stdout(io.StringIO()):
            got = proof.refused(self.call, *self.files)
        if got is None:
            self.go = 1
        return got


class AClose(r4.Base):
    def test_no_pass_after_it(self):
        for at in range(1, 200):
            run = self.root / ("run-%d" % at)
            run.mkdir(mode=0o700)
            self.call("init", run=run)
            self.call("begin", "baseline", run=run)
            rid = json.loads((run / "manifest.json").read_text())["run_id"]
            with stop_at(self.ks, rid, at) as names:
                got = proof.refused(self.close, "baseline", self.baseline, run=run)
            if at > len(names):
                break
            last = max(i + 1 for i, n in enumerate(names) if n == "get_stop")
            self.assertEqual(got is None, at > last, (at, got, names))
            self.assertIs(sr.status(run)["stopped"], True, (at, got, names))
            if got is not None:
                self.assertNotEqual(self.status_of("baseline", run=run), "PASS", (at, got))
        self.assertGreater(at, 10)


class TheOtherTerminal(r4.Base):
    def stops(self, answer, full):
        """`stop` beside a command that holds the run; full: the disk takes no new file."""
        real, out = os.open, io.StringIO()

        def no_room(p, flags, *a, **k):
            if flags & os.O_CREAT:
                raise OSError(errno.ENOSPC, "x")
            return real(p, flags, *a, **k)
        with patch.object(sr, "_stop", side_effect=sr.Refused("RUN_LOCKED")), patch.object(sr, "confirm", answer), contextlib.redirect_stdout(out), \
                patch.object(os, "open", no_room) if full else contextlib.nullcontext():
            try:
                return sr.main(["stop", "--run", str(self.run)]), out.getvalue()
            except sr.Refused as e:
                return str(e), json.dumps(sr.credential_plan.screen(str(e), getattr(e, "more", ())))

    def test_only_the_key_store_took_it(self):
        def no(p):
            raise sr.Refused("NOT_APPROVED")
        self.history("baseline", "decisions")
        self.assertEqual(self.stops(no, True)[0], "NOT_APPROVED")  # control: nobody stopped it
        rc, said = self.stops(lambda p: None, True)
        last = json.loads(said.strip().splitlines()[-1])
        self.assertEqual((rc, last["held_by"], self.on_disk()), (3, ["KEY_STORE"], []))
        self.assertIn("press Ctrl-C in its own terminal", last["the_disk_did_not_take_it"])
        got, screen = self.stops(no, True)
        self.assertEqual(got, "THE_EARLIER_STOP_HOLDS:NOT")
        self.assertIn("KEY_STORE", screen)

    def test_the_disk_took_it(self):
        self.history("baseline", "decisions")
        rc, said = self.stops(lambda p: None, False)
        self.assertEqual(rc, 3)
        self.assertNotIn("the_disk_did_not_take_it", said)

    def on_disk(self):
        marks = self.root / ".gate5-stops"
        return [*([p.name for p in marks.iterdir()] if marks.is_dir() else []), *[p.name for p in self.run.iterdir() if p.name == "STOP"]]


for _n in [n for n in dir(TheRunningCommand) if n.startswith("test") and n not in vars(TheRunningCommand)]:
    setattr(TheRunningCommand, _n, None)

if __name__ == "__main__":
    unittest.main()
