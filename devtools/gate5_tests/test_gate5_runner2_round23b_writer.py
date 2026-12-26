"""Round 23, N17 (rt-blackout q1_ready_window): secret-provision is begun, and the project's one start is spent, only for a writer that lives and answers right before the
latch and right before its record. Real processes; the last class with the real provision_operator.py and a stand-in `railway`. Synthetic data only."""
import contextlib
import copy
import json
import os
import signal
import sys
import types
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import provision_operator as po  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402
import test_gate5_runner2_round22_writer_end as we  # noqa: E402

refused, STEPS, STEP = r18.refused, landed.STEPS, "secret-provision"
ENDED, SILENT = "WRITER_PREFLIGHT_NOTHING_BEGUN:IT_ENDED_BEFORE_ITS_START", "WRITER_PREFLIGHT_NOTHING_BEGUN:IT_DOES_NOT_ANSWER"

# argv: how many questions it answers, what it does then ("end", "hang", "stop": as Ctrl-Z does, "work"), the names it writes (JSON), then the runner's own flags.
CHILD = r"""
import json, os, signal, sys, time
a = sys.argv; answers, then, names = int(a[1]), a[2], json.loads(a[3]); path = a[a.index('--state') + 1]
r, g = int(a[a.index('--ready-fd') + 1]), int(a[a.index('--go-fd') + 1])
def line():
    got = b''
    while not got.endswith(b'\n'):
        c = os.read(g, 1)
        if not c: raise SystemExit(2)
        got += c
    return got
def turn():
    if then == 'end': raise SystemExit(2)
    if then == 'stop': os.kill(os.getpid(), signal.SIGSTOP)
    while then in ('hang', 'stop'): time.sleep(60)
os.write(r, b'READY %d\n' % len(names))
if not answers: turn()
asked = 0
while True:
    got = line()
    if not got.startswith(b'ASK '): break
    if then == 'late' and asked == answers: time.sleep(1.2)
    os.write(r, b'HERE' + got[3:]); asked += 1
    if asked == answers: turn()
if got != b'GO\n': raise SystemExit(2)
with open(path, 'x') as f: json.dump({'status': 'COMPLETE_HOLD', 'completed_names': names, 'attempted_name': None}, f)
"""


class Base(landed.Landed):
    test_every_operator_step = test_decisions = None

    def setUp(self):
        super().setUp()
        self.child = self.root / "child.py"
        self.child.write_text(CHILD)
        self.enterContext(patch.object(sr, "WRITER_GRACE_SECONDS", 0.2))
        self.enterContext(patch.object(sr, "WRITER_GONE_SECONDS", 0.5))
        self.enterContext(patch.object(sr, "writer_write_seconds", lambda n: 10.0))  # a rule that is missing fails here, it does not hang

    def ready(self):
        self.fresh_run()
        self.history(*STEPS[:STEPS.index(STEP)])

    def launch(self, answers, then):
        return patch.object(sr, "writer_argv", lambda run, b, s: [
            sys.executable, "-B", str(self.child), str(answers), then, json.dumps(T.WRITER_NAMES), "--state", str(run.d / "writer-state.json")])

    def begin(self, answers, then, *patches):
        with contextlib.ExitStack() as x:
            for p in (self.launch(answers, then), *patches):
                x.enter_context(p)
            return refused(self.call, *self.argv(STEP))

    def latch(self):
        run = sr.open_run(self.run, self.plan)[0]
        return sr.onetime_holder(run, STEP), run.m["run_id"]

    def assertNothingBegun(self, got, want):
        self.assertEqual(got, want)
        self.assertIsNone(self.status_of(STEP))
        self.assertFalse(sr.status(self.run)["stopped"])
        self.assertFalse((self.run / "writer-state.json").exists())


class Alive(Base):
    """The rule: dead or silent before the record, nothing is begun and the same command is given again."""

    def test_before_the_latch(self):
        for then, want in (("end", ENDED), ("hang", SILENT), ("stop", SILENT)):
            with self.subTest(then):
                self.ready()
                with patch.object(sr, "WRITER_ANSWER_SECONDS", 0.5):
                    self.assertNothingBegun(self.begin(0, then), want)
                self.assertIsNone(self.latch()[0])
                self.assertIsNone(self.begin(-1, "work"))
                self.assertEqual(self.status_of(STEP), "PASS")

    def test_before_the_record(self):
        """The latch is taken and holds this run's id: this run begins again, no other can."""
        for then, want in (("end", ENDED), ("hang", SILENT), ("stop", SILENT)):
            with self.subTest(then):
                self.ready()
                for answers in (1, 0):  # the second time the latch is there: one question is left, the one right before the record
                    with patch.object(sr, "WRITER_ANSWER_SECONDS", 1.5):
                        self.assertNothingBegun(self.begin(answers, then), want)
                    self.assertEqual(*self.latch())
                self.assertIsNone(self.begin(-1, "work"))
                self.assertEqual(self.status_of(STEP), "PASS")

    def test_an_answer_that_comes_too_late(self):
        """It answers after the time is over: the refusal stands, and the writer finds its pipe closed."""
        for answers in (0, 1):
            with self.subTest(answers):
                self.ready()
                left = []
                with patch.object(sr, "WRITER_ANSWER_SECONDS", 0.6), patch.object(sr, "_kill_group", left.append):
                    self.assertNothingBegun(self.begin(answers, "late"), SILENT)
                self.assertNotEqual(left[0].wait(20), 0)
                self.assertFalse((self.run / "writer-state.json").exists())
                self.assertIsNone(self.begin(-1, "work"))

    def test_a_late_answer_is_none_to_the_next_question(self):
        ready_r, ready_w = os.pipe()
        go_r, go_w = os.pipe()
        for fd in (ready_r, ready_w, go_r, go_w):
            self.addCleanup(os.close, fd)
        q = sr.WriterQuestion(types.SimpleNamespace(poll=lambda: None), ready_r, go_w)
        with patch.object(sr, "WRITER_ANSWER_SECONDS", 0.05):
            self.assertEqual(refused(q.ask), SILENT)
        os.write(ready_w, b"HERE 1\n")
        self.assertEqual(refused(q.ask), "WRITER_READY_INVALID")
        self.assertEqual(os.read(go_r, 99), b"ASK 1\nASK 2\n")

    def test_it_answers_and_ends_before_go(self):
        """The one way that stays (lost-run list, row 3): the record is in place. FAIL and STOP, no value written, the latch stays."""
        self.ready()
        self.begin(2, "end")
        self.assertEqual((self.status_of(STEP), sr.status(self.run)["stopped"], (self.run / "writer-state.json").exists()), ("FAIL", True, False))
        self.assertEqual(list(self.ks.onetime.values()), [json.loads((self.run / "manifest.json").read_text())["run_id"]])

    def test_the_head_written_again_changes_nothing(self):
        """It fails before it lands, or lands and says it failed, or the runner is killed right after it: the head is the same, the run goes on."""
        class Killed(BaseException):
            pass
        for how in ("before", "landed", "killed"):
            with self.subTest(how):
                self.ready()
                real, was, n = self.ks.set_head, copy.deepcopy(self.ks.heads), []

                def write(*a, how=how, real=real, n=n):
                    n.append(a)
                    if how != "before":
                        real(*a)
                    raise Killed if how == "killed" else sr.Refused("KEYSTORE_WRITE_FAILED")
                if how == "killed":
                    with self.assertRaises(Killed):
                        self.begin(-1, "work", patch.object(self.ks, "set_head", write), patch.object(sr, "halt", side_effect=Killed))
                else:
                    self.assertNothingBegun(self.begin(-1, "work", patch.object(self.ks, "set_head", write)), "KEYSTORE_WRITE_FAILED")
                self.assertEqual((len(n), self.ks.heads), (1, was))
                self.assertFalse(sr.status(self.run)["stopped"])
                self.assertIsNone(self.begin(-1, "work"))

    def test_it_ends_while_the_keychain_asks(self):
        """A question stands at any write before the record's own: the writer is killed meanwhile. The look comes after it."""
        pids, popen = [], sr.subprocess.Popen

        def started(*a, **k):
            p = popen(*a, **k)
            if k.get("preexec_fn"):
                pids.append(p)
            return p
        for name in ("create_onetime", "set_registry", "set_head"):
            with self.subTest(name):
                self.ready()
                pids.clear()
                real, hit = getattr(self.ks, name), []

                def asks(*a, real=real, hit=hit):
                    if pids and not hit:
                        hit.append(1)
                        os.kill(pids[0].pid, 9)
                        os.waitid(os.P_PID, pids[0].pid, os.WEXITED | os.WNOWAIT)
                    return real(*a)
                got = self.begin(-1, "work", patch.object(self.ks, name, asks), patch.object(sr.subprocess, "Popen", started))
                self.assertNothingBegun(got, ENDED)
                self.assertEqual(hit, [1])
                self.assertIsNone(self.begin(-1, "work"))

    def test_nothing_is_asked_between_the_look_and_what_it_is_for(self):
        """By the calls themselves: the last answer, then the latch; the head once more with the value it has, the last answer, then the record's head."""
        self.ready()
        calls, looks = [], sr.writer_lives

        def seen(name, real):
            return lambda *a: (calls.append((name, a[-1])), real(*a))[1]
        with contextlib.ExitStack() as x:
            for name in ("get_head", "get_stop", "get_registry", "get_key", "get_dir", "get_onetime", "set_head", "set_stop", "set_registry", "create_onetime"):
                x.enter_context(patch.object(self.ks, name, seen(name, getattr(self.ks, name))))
            x.enter_context(patch.object(sr, "writer_lives", lambda: (looks(), calls.append(("answer", None)))[0]))
            self.assertIsNone(self.begin(-1, "work"))
        at = [i for i, (n, _) in enumerate(calls) if n == "answer"][:2]
        self.assertEqual([(calls[i - 1][0], calls[i + 1][0]) for i in at], [("get_stop", "create_onetime"), ("set_head", "set_head")])  # round 28: the stop is asked behind the latch itself (last_look)
        old, new = calls[at[1] - 1][1], calls[at[1] + 1][1]
        self.assertEqual((int(new.split(":")[0]) - int(old.split(":")[0]), "PASS" in old, "UNKNOWN" in new), (1, True, True))

    def test_a_key_store_that_takes_no_head_before_the_look(self):
        """The question is refused, or its time is over: nothing is begun, the same command again."""
        self.ready()
        self.assertNothingBegun(self.begin(-1, "work", patch.object(self.ks, "set_head", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED"))), "KEYSTORE_WRITE_FAILED")
        self.assertIsNone(self.begin(-1, "work"))

    def test_the_words(self):
        self.ready()
        with self.launch(0, "end"), self.assertRaises(sr.Refused) as e:
            self.call(*self.argv(STEP))
        said = json.dumps(getattr(e.exception, "more", ()))
        for words in ("no value was written", "the same command again", "in this run"):
            self.assertIn(words, said)

    def test_an_answer_that_is_none(self):
        self.ready()
        self.child.write_text(CHILD.replace("b'HERE' + got[3:]", "b'HERE 9\\n'"))
        self.assertNothingBegun(self.begin(-1, "work"), "WRITER_READY_INVALID")


class TheRealWriter(we.TheRealWriter):
    """The real provision_operator.py answers, and writes nothing for a question."""

    def test_it_answers(self):
        asked, real = [], sr.writer_lives

        def lives():
            real()
            asked.append((self.sets(), self.status_of(STEP), (self.run / "writer-state.json").exists()))
        self.assertEqual(self.begin(self.ready(), patch.object(sr, "writer_lives", lives)), (None, "PASS", False))
        self.assertEqual(asked, [(0, None, False)] * 2)

    def test_stopped_and_awake_again_after_the_refusal(self):
        """Ctrl-Z at READY; the runner refuses. Played: its signals do not end the writer. It wakes up, finds its pipe closed and writes nothing."""
        argv, pids, real = self.ready(), [], sr.WriterQuestion.ask

        def ask(q):
            pids.append(q.p)
            os.kill(q.p.pid, signal.SIGSTOP)
            return real(q)
        got = self.begin(argv, patch.object(sr.WriterQuestion, "ask", ask), patch.object(sr, "_kill_group", lambda p: None),
                         patch.object(sr, "WRITER_ANSWER_SECONDS", 0.5), patch.object(sr, "WRITER_GONE_SECONDS", 0.1))
        self.assertEqual(got, (SILENT, None, False))
        self.assertIsNone(pids[0].poll())
        os.kill(pids[0].pid, signal.SIGCONT)
        self.assertEqual(pids[0].wait(30), 2)
        self.assertEqual((self.sets(), (self.run / "writer-state.json").exists()), (0, False))

    def test_what_it_takes_for_go(self):
        """It is asked any number of times; only the line GO starts it; the end of the pipe or any other line does not."""
        for lines, starts, said in ((b"GO\n", True, b""), (b"ASK 1\nASK 2\nGO\n", True, b"HERE 1\nHERE 2\n"), (b"ASK 1\n", False, b"HERE 1\n"), (b"", False, b""), (b"GO", False, b""),
                                    (b"GO \n", False, b""), (b"ASK 1\nASKGO\n", False, b"HERE 1\n"), (b"\nGO\n", False, b""), (b"ASK 2\nGO\n", False, b""),
                                    (b"ASK 1\nASK 1\nGO\n", False, b"HERE 1\n"), (b"ASK\nGO\n", False, b""), (b"ASK 1 GO\nGO\n", False, b""), (b"x" * 40, False, b"")):
            with self.subTest(lines):
                ready_r, ready_w = os.pipe()
                go_r, go_w = os.pipe()
                self.addCleanup(os.close, ready_r)
                os.write(go_w, lines)
                os.close(go_w)
                state, started = self.root / "state-of-this-case.json", []
                state.unlink(missing_ok=True)
                with patch.object(po, "validate", lambda b: None), patch.object(po, "preflight", lambda *a, **k: ({}, {})), \
                        patch.object(po, "write_phase", lambda *a: started.append(1)), contextlib.suppress(po.Refused):
                    po.execute_latched({}, str(state), None, None, None, None, ready_fd=ready_w, go_fd=go_r)
                if not starts:
                    for fd in (ready_w, go_r):
                        with contextlib.suppress(OSError):
                            os.close(fd)
                self.assertEqual((bool(started), state.exists()), (starts, starts))
                self.assertEqual(os.read(ready_r, 200), b"READY 0\n" + said)

    def test_what_the_program_says_after_it_wrote(self):
        """Round 26 (rt-mutagen R25-MUT-1): the program itself, with a railway that fails after three values. What stands on the terminal, not an attribute: never that it wrote nothing."""
        argv = self.ready()
        tool, real = self.box / "bin/railway", self.box / "real-railway"
        tool.rename(real)
        tool.write_text("#!%s -B\nimport os, sys\nn = open(%r).read().count('set a value')\nif 'set' in sys.argv and n >= 3: sys.exit(1)\nos.execv(%r, [%r] + sys.argv[1:])\n" % (
            sys.executable, str(self.box / "stdin"), str(real), str(real)))
        tool.chmod(0o755)
        with tempfile.TemporaryFile() as err:
            old = os.dup(2)
            os.dup2(err.fileno(), 2)
            try:
                self.begin(argv)
            finally:
                os.dup2(old, 2)
                os.close(old)
            err.seek(0)
            text = err.read().decode(errors="replace")
        self.assertEqual((self.sets(), (self.run / "writer-state.json").exists()), (3, True))
        self.assertNotIn("wrote nothing", text)
        self.assertIn("do not start the writer again", text)

    def test_only_an_end_before_go_says_that_nothing_was_written(self):
        """Round 25 (rt-nemesis NEM-4): what the program's last block looks at. After GO, whatever fails, it never says that nothing was written."""
        for lines, preflight, write, before in ((b"GO\n", None, OSError("x"), False), (b"GO\n", None, KeyboardInterrupt(), False), (b"", None, None, True), (b"GO\n", ValueError("x"), None, True),
                                                (b"GO\n", KeyboardInterrupt(), None, True)):
            with self.subTest(lines=lines, preflight=preflight, write=write):
                ready_r, ready_w = os.pipe()
                go_r, go_w = os.pipe()
                os.write(go_w, lines)
                os.close(go_w)
                state = self.root / "state-of-this-case.json"
                state.unlink(missing_ok=True)
                with patch.object(po, "validate", lambda b: None), patch.object(po, "preflight", side_effect=preflight, return_value=({}, {})), patch.object(po, "write_phase", side_effect=write), \
                        self.assertRaises(BaseException) as e:
                    po.execute_latched({}, str(state), None, None, None, None, ready_fd=ready_w, go_fd=go_r)
                self.assertIs(getattr(e.exception, "before_go", False), before)
                for fd in (ready_r, ready_w, go_r):
                    with contextlib.suppress(OSError):
                        os.close(fd)


for _n in [n for n in dir(TheRealWriter) if n.startswith("test_") and n not in vars(TheRealWriter)]:
    setattr(TheRealWriter, _n, None)  # only this module's own tests, not those of the class it is made from

if __name__ == "__main__":
    unittest.main()
