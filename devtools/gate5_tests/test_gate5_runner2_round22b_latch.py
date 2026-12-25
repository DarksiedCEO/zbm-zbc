"""Round 22, rule 51 (owed from round 21): two real processes, each a run of its own, begin the same one-time step at the same time, 50 times. One of them starts a
writer; the other begins nothing, is not stopped, and says why. One key store of files for both, whose create is atomic, as the keychain's is.
In 30 of the 50 both are held until each has seen the latch free, the order that lets a runner without the read-back start two writers; in 15 of
those the key store does not report that the create failed. Synthetic data only."""
import collections
import contextlib
import io
import json
import multiprocessing
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402

STEP = "secret-provision"
BEFORE = landed.STEPS[:landed.STEPS.index(STEP)]
FREE, HELD, HELD_AND_SILENT = "free", "held", "held, and a failed create is not reported"
TRIALS = [FREE] * 20 + [HELD] * 15 + [HELD_AND_SILENT] * 15


class KeyStore(rs.FileKeyStore):
    """What one of the two processes uses."""

    def __init__(self, d, how, both):
        super().__init__(d)
        self.how, self.both, self.waited = how, both, False

    def create_onetime(self, i, v):
        if self.how != FREE:
            with contextlib.suppress(threading.BrokenBarrierError):  # the other one is not coming: go on alone
                self.both.wait(20)
                self.waited = True
        try:
            super().create_onetime(i, v)
        except sr.Refused:
            if self.how != HELD_AND_SILENT:
                raise


class TwoProcessesAtTheLatch(r18.Base):
    argv = landed.Landed.argv

    def writer(self, args, timeout, on_ready=None):
        """A writer that says READY, and works only when it is told GO."""
        run = Path(args[args.index("--state") + 1]).parent
        self.assertIs(on_ready(len(T.WRITER_NAMES)), True)
        (run / "writer-state.json").write_text(json.dumps({"status": "COMPLETE_HOLD", "completed_names": T.WRITER_NAMES, "attempted_name": None}))
        return types.SimpleNamespace(returncode=0)

    def places(self):
        return [*(run for run, _ in self.runs), self.ks.d, self.root / sr.REGISTRY_NAME, self.root / sr.STOP_MARKERS]

    def files(self):
        return {p: {f.name: f.read_bytes() for f in p.iterdir()} if p.exists() else {} for p in self.places()}

    def put_back(self, was):
        """Both runs, the key store, the registry and the markers as they were. The directories stay: a run is bound to its inode."""
        for p, files in was.items():
            for f in p.iterdir() if p.exists() else ():
                if f.name not in files or f.read_bytes() != files[f.name]:
                    f.unlink()
            for n, data in files.items():
                if not (p / n).exists():
                    (p / n).write_bytes(data)
                    (p / n).chmod(0o600)

    def begin(self, i, how, start, both, answers):
        """One process: the whole begin, by the real command."""
        run, argv = self.runs[i]
        store = KeyStore(self.ks.d, how, both)
        with patch.object(sr, "KEYSTORE", store), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            start.wait(60)
            answers.put((i, r18.refused(self.call, *argv, run=run), store.waited))

    def test_one_starts_and_the_other_begins_nothing(self):
        self.ks = rs.FileKeyStore(self.root / "ks")
        for p in (patch.object(sr, "KEYSTORE", self.ks), patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", self.writer)):
            self.enterContext(p)
        self.runs = []
        for _ in range(2):
            self.new_run(*BEFORE)
            self.runs.append((self.run, self.argv(STEP)))
        was, seen = self.files(), collections.Counter()
        context = multiprocessing.get_context("fork")
        for how in TRIALS:
            self.put_back(was)
            start, both, answers = context.Barrier(2), context.Barrier(2), context.SimpleQueue()
            ps = [context.Process(target=self.begin, args=(i, how, start, both, answers)) for i in (0, 1)]
            for p in ps:
                p.start()
            for p in ps:
                p.join(120)
            self.assertEqual([p.exitcode for p in ps], [0, 0], how)
            got = dict((i, (code, waited)) for i, code, waited in (answers.get() for _ in ps))
            answers.close()
            with self.subTest(how=how, got=got):
                self.assertEqual([code for code, _ in got.values()].count(None), 1)
                won = next(i for i, (code, _) in got.items() if code is None)
                (a, _), (b, _) = self.runs[won], self.runs[1 - won]
                self.assertEqual([p.read_text() for p in self.ks.d.glob("once.*")], [json.loads((a / "manifest.json").read_text())["run_id"]])
                self.assertEqual([self.status_of(STEP, run=r) for r in (a, b)], ["PASS", None])
                self.assertEqual([(r / "writer-state.json").exists() for r in (a, b)], [True, False])
                self.assertEqual([sr.status(r)["stopped"] for r in (a, b)], [False, False])
                self.assertIn(got[1 - won][0], {FREE: ("ONE_TIME_STEP_ALREADY_STARTED", "KEYSTORE_WRITE_FAILED", "ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY"), HELD: ("KEYSTORE_WRITE_FAILED",),
                                                # round 27: the third: the other one took the latch and wrote its record between this one's two looks
                                                HELD_AND_SILENT: ("ONE_TIME_STEP_ALREADY_STARTED",)}[how])
                self.assertEqual([waited for _, waited in got.values()], [how != FREE] * 2)
            seen[how, won] += 1
        self.assertEqual(sum(seen.values()), 50)
        self.assertEqual({how for how, _ in seen}, {FREE, HELD, HELD_AND_SILENT})


if __name__ == "__main__":
    unittest.main()
