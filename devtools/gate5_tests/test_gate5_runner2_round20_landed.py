"""Round 20 (coordinator, 2026-12-23): the phase between the landed UNKNOWN of a begin and what the operator sees. For EVERY step, with each
fault once and for good: the run is not stopped, the refusal says that the step is begun, `status` shows its actions again and the step
is closed as ever. For the writer: what stands between the record and GO, and what each of them leaves. Synthetic data only."""
import contextlib
import errno
import json
import os
import sys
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
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
from table_pins import K  # noqa: E402

refused = r13.refused
STEPS = [s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission"]
BY_NAME = {s["name"]: s for s in K.sitting_runner.STEPS}
WAY = {"the_step_is_begun": "do not begin it again: status --run <run> shows its actions and what comes next"}


class Landed(r4.Base):
    """The faults start with the record on disk."""
    FAULTS = ("key store does not answer", "key store takes no write", "no answer to a look for STOP", "output gone", "disk full")

    made = (None, None)  # the step before which the run stands, and what puts it back there

    def setUp(self):
        super().setUp()
        self.enterContext(rs.parsed_once())
        for p in (patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "STOP_LOOK_PATIENCE_SECONDS", 0.05),
                  patch.object(sr, "WRITER_STOP_POLL_SECONDS", 0.01), patch.object(sr, "retry_wait", lambda s: True)):
            p.start()
            self.addCleanup(p.stop)

    def argv(self, step):
        """What the operator types for this begin, as the walk of a whole sitting does."""
        pre = {"secret-provision": lambda: rs.inventory_export(self.frozen), "secret-commit": T.guard, "compliance-commission": T.commission_guard}
        more = ["--evidence", self.ev(pre[step]())] if step in pre else []
        if step == "secret-provision":
            b = self.root / "binding.json"
            b.write_text(json.dumps(rs.binding_for(self.baseline)))
            more += ["--binding", str(b)]
        return ["begin", step, *more]

    @contextlib.contextmanager
    def fault(self, kind, lasting, status="UNKNOWN"):
        """In place from the moment the record with `status` is linked."""
        on, left = [], [None if lasting else 1]

        def due():
            if not on or left[0] == 0:
                return False
            left[0] = left[0] and left[0] - 1
            return True
        real = {"link": os.link, "lstat": os.lstat, "open": os.open}

        def link(a, b, **k):
            if kind == "disk full" and due():
                raise OSError(errno.ENOSPC, "x")
            data = Path(a).read_bytes()
            real["link"](a, b, **k)
            if os.path.basename(b).startswith("rec-") and b'"status":"' + status.encode() + b'"' in data:
                on.append(1)

        def lstat(p, *a, **k):
            if kind == "no answer to a look for STOP" and os.path.basename(os.fspath(p)) == "STOP" and due():
                raise OSError(errno.EIO, "x")
            return real["lstat"](p, *a, **k)

        def opened(p, flags, *a, **k):
            if kind == "disk full" and flags & os.O_CREAT and str(self.root) in str(p) and due():
                raise OSError(errno.ENOSPC, "x")
            return real["open"](p, flags, *a, **k)

        def show(*a, **k):
            if kind == "output gone" and due():
                raise BrokenPipeError(errno.EPIPE, "x")

        def store(name, code, names):
            f = getattr(self.ks, name)

            def call(*a):
                if kind == names and due():
                    raise sr.Refused(code)
                return f(*a)
            return patch.object(self.ks, name, call)
        with contextlib.ExitStack() as x:
            for n in ("get_head", "get_stop", "get_registry", "get_key", "get_dir"):
                x.enter_context(store(n, "KEYSTORE_READ_FAILED", "key store does not answer"))
            for n in ("set_head", "set_stop", "set_registry"):
                x.enter_context(store(n, "KEYSTORE_WRITE_FAILED", "key store takes no write"))
            x.enter_context(rs.disk(link=link, lstat=lstat, open=opened))
            x.enter_context(patch.object(sr, "print", show, create=True))
            if not lasting:  # one fault: how long the next look takes on a busy machine must not decide
                x.enter_context(patch.object(sr, "STOP_LOOK_PATIENCE_SECONDS", 600))
            yield on

    def say(self, step, kind, lasting):
        """(refusal or None, what it adds) of a begin whose fault starts when its record has landed."""
        if self.made[0] != step:
            self.made = step, rs.once_made(self, lambda: (self.fresh_run(), self.history(*STEPS[:STEPS.index(step)])))
        self.made[1]()
        argv = self.argv(step)
        with self.fault(kind, lasting) as on, rs.before_the_merge() if step == "production-branch-repoint" else contextlib.nullcontext(), \
                patch.object(sr, "run_writer_process", self.writer):
            try:
                self.call(*argv)
                got = None, ()
            except sr.Refused as e:
                got = str(e), e.more if hasattr(e, "more") else ()
        self.assertTrue(on, step)
        return got

    def writer(self, args, timeout, on_ready=None):
        on_ready(len(T.WRITER_NAMES))
        (self.run / "writer-state.json").write_text(json.dumps({"status": "COMPLETE_HOLD", "completed_names": T.WRITER_NAMES, "attempted_name": None}))
        return types.SimpleNamespace(returncode=0)

    def fresh_run(self):
        rs.restart(self)

    def test_every_operator_step(self):
        """begin's own part ends with the record; nothing after it can end the run, and nothing of the step is hidden."""
        n = 0
        for step in STEPS:
            if step in ("decisions", "secret-provision"):
                continue
            for kind in self.FAULTS:
                for lasting in (False, True):
                    with self.subTest(step=step, kind=kind, lasting=lasting):
                        got, more = self.say(step, kind, lasting)
                        if got is not None:
                            self.assertTrue(got.startswith("STEP_IS_BEGUN_THEN_"), got)
                            self.assertIn(WAY, more)
                        st = sr.status(self.run)
                        self.assertEqual((st["stopped"], self.status_of(step)), (False, "UNKNOWN"))
                        if step == "compliance-commission":  # round 21: and more (round21_texts.Advice)
                            st["open_step"]["next"] = st["open_step"]["next"].split(". If the one-shot")[0]
                        self.assertEqual(st["open_step"], {"step": step, "actions": BY_NAME[step]["actions"], "rollback": BY_NAME[step]["rollback"],
                                                           "next": "perform the actions that are not done yet, then close with evidence",
                                                           **({"before_you_commit": sr.NO_COMMIT_HERE if step == "secret-commit" else sr.NOTE_THE_TIME + ("" if step in ("compliance-commission", "portal") else sr.TIME_FOR_EACH)} if step in rs.COMMITTED else {})})
                        n += 1
        self.assertEqual(n, 22 * 10)

    def test_decisions(self):
        """The PASS is written by the same command: a fault leaves the step open, and closing it asks for the fingerprints again."""
        for kind in self.FAULTS:
            for lasting in (False, True):
                with self.subTest(kind=kind, lasting=lasting):
                    self.say("decisions", kind, lasting)
                    st = sr.status(self.run)
                    if st["stopped"]:  # a disk that is full between the head and the record of the PASS: uncertain (R4-Q6 a)
                        self.assertEqual(kind, "disk full")
                    elif self.status_of("decisions") == "UNKNOWN":
                        self.assertEqual(st["open_step"]["next"], "close decisions --result PASS (it asks for the fingerprints again)")
                        self.assertIsNone(refused(self.call, "close", "decisions", "--result", "PASS"))
                    self.assertIn(self.status_of("decisions"), ("PASS",) if not st["stopped"] else ("UNKNOWN", "FAIL"))


class WriterGo(Landed):
    """Between the record and GO: a look for STOP, one line of output, one write to the pipe. The preflight, the spawn, the check of the
    head, the one-time latch and the settle time come before the record."""

    test_every_operator_step = test_decisions = None

    def test_what_each_fault_leaves(self):
        for kind in self.FAULTS:
            for lasting in (False, True):
                with self.subTest(kind=kind, lasting=lasting):
                    got, _ = self.say("secret-provision", kind, lasting)
                    st = sr.status(self.run)
                    released = (self.run / "writer-state.json").exists()
                    if kind == "no answer to a look for STOP" and lasting:  # no GO without a look: nothing written, and the step cannot start again
                        self.assertEqual((released, st["stopped"], self.status_of("secret-provision")), (False, False, "UNKNOWN"))
                        self.assertTrue(got.startswith("STEP_IS_BEGUN_THEN_STOP_FILE_UNREADABLE"), got)
                        self.assertIn("cannot tell whether the writer was released", st["open_step"]["next"])
                        continue
                    if kind == "key store does not answer" and lasting:  # round 26 (R25-S1): the latch is a place of the stop like the file: no GO without that look either (lost-run list, row 3)
                        self.assertEqual((released, st["stopped"], self.status_of("secret-provision")), (False, False, "UNKNOWN"))
                        self.assertTrue(got.startswith("STEP_IS_BEGUN_THEN_KEYSTORE_READ_FAILED"), got)
                        continue
                    self.assertTrue(released)  # the writer ran to its end
                    if st["stopped"]:
                        self.assertEqual(kind, "disk full")
                    elif self.status_of("secret-provision") == "UNKNOWN":
                        self.assertIn("the writer ran", st["open_step"]["next"])
                        self.assertIsNone(refused(self.call, "close", "secret-provision", "--result", "PASS"))
                    self.assertIn(self.status_of("secret-provision"), ("PASS",) if not st["stopped"] else ("UNKNOWN", "FAIL"))

    def test_a_look_that_gets_no_answer_is_repeated(self):
        """Only that answer, and only for STOP_LOOK_PATIENCE_SECONDS; a stop that is seen counts at once."""
        for answers, want, looks in ((["STOP_FILE_UNREADABLE"] * 2 + [None], None, 3), (["RUN_STOPPED"], "RUN_STOPPED", 1), (["STOP_FILE_UNREADABLE"] * 999, "STOP_FILE_UNREADABLE", None)):
            left = iter(answers)
            n = []

            def look(left=left, n=n):
                n.append(1)
                code = next(left)
                if code:
                    raise sr.Refused(sr.STOP_UNREADABLE if code == "STOP_FILE_UNREADABLE" else code)
            with patch.object(sr, "WRITER_STOP_POLL_SECONDS", 0.001):
                got = refused(sr.look_patiently, look)
            self.assertEqual(got and got.split(":")[0], want)
            self.assertIn(len(n), (looks,) if looks else range(3, 999))

    def test_what_stands_between_the_record_and_go(self):
        """The order in on_ready, by its own calls: nothing that can fail without anyone's doing was added after the record."""
        order = []

        def seen(name, real):
            return lambda *a, **k: (order.append(name), real(*a, **k))[1]
        with patch.object(sr, "launch_guard", seen("launch_guard", sr.launch_guard)), patch.object(sr, "take_onetime", seen("take_onetime", sr.take_onetime)), \
                patch.object(sr, "stop_seen", seen("stop_seen", sr.stop_seen)), patch.object(sr, "show", seen("show", sr.show)), \
                patch.object(sr.Run, "append", seen("record", sr.Run.append)):
            self.fresh_run()
            self.history(*STEPS[:STEPS.index("secret-provision")])
            order.clear()
            with patch.object(sr, "run_writer_process", lambda args, timeout, on_ready=None: (order.append("READY"), on_ready(1), order.append("GO"),
                                                                                              types.SimpleNamespace(returncode=3))[-1]):
                self.call(*self.argv("secret-provision"))
        at = order.index("READY")
        self.assertEqual([x for x in order[at:order.index("GO") + 1]], ["READY", "launch_guard", "stop_seen", "take_onetime", "stop_seen", "record", "stop_seen", "stop_seen", "show", "GO"])


if __name__ == "__main__":
    unittest.main()
