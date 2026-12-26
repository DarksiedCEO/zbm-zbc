"""Round 18, class B (brief gate5-runner2-round18.md): a STOP is durable at the moment it is seen. One primitive
(stop_sighted) looks and marks; these tests fail when any other code looks, and check, for every command, that a STOP
seen once keeps the run stopped after its file is deleted, whatever the lock, the key store or a kill do. Synthetic data only."""
import ast
import collections
import contextlib
import errno
import fcntl
import io
import json
import os
import subprocess
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
from table_pins import K  # noqa: E402

refused = r13.refused
SAYS_NOTHING = "NOTHING_DURABLE_TREAT_RUN_AS_STOPPED"


def uses(tree, pick):
    """Counter of (what pick() names, qualified enclosing function) over every non-docstring node."""
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef))
            and n.body and isinstance(n.body[0], ast.Expr)}
    out = collections.Counter()

    def walk(node, where):
        for c in ast.iter_child_nodes(node):
            what = None if id(c) in docs else pick(c)
            if what is not None:
                out[(what, ".".join(where))] += 1
            walk(c, where + (c.name,) if isinstance(c, (ast.FunctionDef, ast.ClassDef)) else where)
    walk(tree, ())
    return dict(out)


class OnePrimitive(unittest.TestCase):
    TREE = ast.parse((GATE5 / "sitting_runner.py").read_text())

    def test_every_stop_literal_and_path(self):
        def pick(n):
            if isinstance(n, ast.Constant) and type(n.value) is str and (n.value == "STOP" or "gate5-stops" in n.value):
                return "literal"
            return n.id if isinstance(n, ast.Name) and n.id in ("STOP_FILE", "STOP_MARKERS") else None
        self.assertEqual(uses(self.TREE, pick), {
            # the file and the marker: looked at in stop_sighted only; write_stop only creates
            ("STOP_FILE", "stop_sighted"): 2, ("STOP_MARKERS", "stop_sighted"): 1, ("STOP_MARKERS", "marks_of_two"): 1, ("STOP_FILE", "write_stop"): 1, ("STOP_FILE", "left_the_question"): 1, ("STOP_MARKERS", "left_the_question"): 1,  # only named, where no owner is proven
             # the file: in the run's directory and at its path
            ("STOP_MARKERS", "run_dir"): 1, ("STOP_MARKERS", "not_begun_elsewhere"): 1,  # its own files are no trace of a step; what lies below it is searched
            ("STOP_FILE", ""): 1, ("STOP_MARKERS", ""): 1,
            # module level: RUN_DIR_FIXED (the allowed name), the two names above, the record status list
            ("literal", ""): 4,
            # the record status or the key-store value 'STOP', never a path
            ("literal", "MacKeychain.set_stop"): 1, ("literal", "Run._anchor"): 1, ("literal", "Run._append"): 1,
            ("literal", "Run._commit"): 1, ("literal", "Run.append"): 2, ("literal", "chain_state"): 1,
            ("literal", "halt"): 1, ("literal", "_key_store_first"): 1, ("literal", "own_end"): 1, ("literal", "Run._write"): 1, ("literal", "latch_read"): 1, ("literal", "_load_chain"): 3, ("literal", "read_record"): 1,
            ("literal", "revoke_due"): 1, ("literal", "why_stopped"): 2, ("literal", "trace_in"): 1})

    def test_every_file_system_question(self):
        """Any other way to look (exists, stat, a directory listing...) is a new entry here."""
        asks = {"lexists", "exists", "is_file", "is_dir", "is_symlink", "lstat", "stat", "listdir", "scandir", "iterdir",
                "glob", "rglob", "walk", "access", "samestat", "readlink"}
        got = uses(self.TREE, lambda n: n.attr if isinstance(n, ast.Attribute) and n.attr in asks else None)
        self.assertEqual({k[0] + ":" + k[1]: n for k, n in got.items()}, FILE_QUESTIONS)

    def test_every_child_process(self):
        """Class D item 4: a tool's answer is read in run_tool only (it checks the exit status); the writer is the one
        Popen. The writer's own CLI wrapper and the values readback have one site each."""
        def pick(n):
            return n.attr if isinstance(n, ast.Attribute) and n.attr in (
                "run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput", "system", "popen",
                "posix_spawn", "fork", "execv", "spawnv") and getattr(n.value, "id", "") in ("subprocess", "os") else None
        got = {}
        for f in sorted(GATE5.glob("*.py")):
            u = uses(ast.parse(f.read_text()), pick)
            if u:
                got[f.name] = u
        self.assertEqual(got, CHILD_PROCESSES)

    def test_the_exit_status_is_checked(self):
        for rc, ok, answer in ((0, (0,), True), (1, (0,), False), (1, (0, 1), True), (128, (0, 1), False), (-9, (0, 1), False)):
            with patch.object(sr.subprocess, "run", return_value=subprocess.CompletedProcess([], rc, b"x", b"")):
                got = refused(sr.run_tool, ["t"], "CODE", ok)
            self.assertEqual(got, None if answer else "CODE", (rc, ok))
        with patch.object(sr.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"x", b"warning")):
            self.assertEqual(refused(sr.run_tool, ["t"], "CODE", quiet=True), "CODE")
            self.assertIsNone(refused(sr.run_tool, ["t"], "CODE"))


FILE_QUESTIONS = {
    "exists:keystore": 1, "is_dir:code_entries": 1, "is_file:code_entries": 1, "is_symlink:code_entries": 1, "lexists:": 1, "listdir:": 1,
    "listdir:claims_as_they_stand": 1, "listdir:every_directory": 1, "listdir:marks_of_two": 1, "listdir:names_in": 2,
    "listdir:registry_state": 1, "listdir:runs_below": 1, "lstat:_there_by_path": 1, "lstat:exists": 1, "lstat:is_kind": 1,
    "lstat:no_file_there": 1, "lstat:same_file": 2, "samestat:same_file": 1, "samestat:still_here": 1, "scandir:code_entries": 1,
    "stat:": 1, "stat:_load_chain": 1, "stat:bound_here": 1, "stat:create_manifest": 1, "stat:is_kind": 1, "stat:own_run": 1,
    "stat:owners": 1, "stat:run_dir": 1, "stat:saved_at": 1, "stat:still_here": 2, "walk:image_source_files": 1}
CHILD_PROCESSES = {
    "sitting_runner.py": {("run", "run_tool"): 1, ("Popen", "run_writer_process"): 1},
    "provision_operator.py": {("run", "CLI.call"): 1, ("run", "openssl"): 1},  # each checks returncode itself
    "report_transport.py": {("Popen", "_exchange"): 1}}  # not part of a sitting


class Base(r4.Base):
    def new_run(self, *history, begun=None):
        self.run = self.root / ("run-" + uuid.uuid4().hex[:8])
        self.run.mkdir(mode=0o700)
        rs.fresh_registry(self.ks, self.root)  # an attestation has the same bytes in every run: not "already used" here
        if history:
            self.history(*history)
        if begun:
            rs.chain_begin(self.run, self.plan, begun)

    @property
    def stop_file(self):
        return self.run / "STOP"

    def status(self):
        """(exit status, printed object) of the real status command."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = sr.main(["status", "--run", str(self.run)])
        return rc, json.loads(out.getvalue())

    def commands(self):
        """name -> (prepare, act). Each act is one command as the operator runs it; its refusal text or None."""
        ev = lambda: rs.att("backup-proof")  # noqa: E731
        names = [s["name"] for s in K.sitting_runner.STEPS]
        prior = names[:names.index("backup-proof")]

        def mistyped(act):
            def go():
                with patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")):
                    return refused(act)
            return go
        begin = lambda: self.call("begin", "merge")  # noqa: E731
        close = lambda: self.close("backup-proof", ev())  # noqa: E731
        stop = lambda: sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])  # noqa: E731
        bound = lambda: self.new_run("baseline", "decisions", "production-branch-repoint")  # noqa: E731
        opened = lambda: self.new_run(*prior, begun="backup-proof")  # noqa: E731
        return {
            "init": (self.new_run, lambda: refused(self.call, "init")),
            "first begin": (self.new_run, lambda: refused(self.call, "begin", "baseline")),
            "begin": (bound, lambda: refused(begin)), "begin mistyped": (bound, mistyped(begin)),
            "close PASS": (opened, lambda: refused(close)), "close PASS mistyped": (opened, mistyped(close)),
            "close FAIL": (opened, lambda: refused(self.close, "backup-proof", result="FAIL")),
            "close FAIL mistyped": (opened, mistyped(lambda: self.close("backup-proof", result="FAIL"))),
            "stop": (opened, lambda: refused(stop)), "stop mistyped": (opened, mistyped(stop))}

    def assertStaysStopped(self, note):
        """The STOP file is gone: status and every later command still say stopped."""
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.stop_file)
        with rs.parsed_once():
            self.later_commands(note)

    def later_commands(self, note):
        rc, st = self.status()
        self.assertEqual((rc, st["stopped"]), (2, True), note)
        self.assertNotEqual(st["chain"], "INVALID", note)  # round 18b
        for act in (("init",), ("begin", "baseline"), ("begin", "merge"), ("begin", "capacity"), ("begin", "schedule-removal")):
            self.assertIsNotNone(refused(self.call, *act), (note, act))
        with contextlib.suppress(sr.Refused):
            self.close("backup-proof", rs.att("backup-proof"))
        steps = {x["step"]: x["status"] for x in self.status()[1]["steps"]}
        self.assertNotEqual(steps["backup-proof"], "PASS", note)


class SeenOnce(Base):
    def test_at_every_point_of_every_command(self):
        """A STOP file created at a check of the runner (sampled over all of them) and deleted when the command ends."""
        real, checked = sr.need, 0
        for name, (prepare, act) in self.commands().items():
            prepare = rs.once_made(self, prepare)
            prepare()
            n = [0]

            def count(ok, code):
                n[0] += 1
                return real(ok, code)
            with patch.object(sr, "need", count):
                act()
            total = n[0]
            self.assertGreater(total, 2, name)
            for k in sorted(set(range(1, total + 1, max(1, total // 12))) | {total - 1, total}):
                prepare()
                n[0] = 0

                def stopping(ok, code, k=k):
                    n[0] += 1
                    if n[0] == k:
                        self.stop_file.touch()
                    return real(ok, code)
                with patch.object(sr, "need", stopping):
                    act()
                self.assertGreaterEqual(n[0], k, name)
                checked += 1
                self.assertStaysStopped((name, k, total))
        self.assertGreater(checked, 100)

    def test_status_makes_it_durable_without_lock_or_manifest(self):
        for bound, held in ((True, True), (True, False), (False, True), (False, False)):
            with self.subTest(bound=bound, held=held):
                self.new_run(*(("baseline",) if bound else ()))
                self.stop_file.touch()
                fd = os.open(self.run, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    if held:
                        fcntl.flock(fd, fcntl.LOCK_EX)
                    with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.0):
                        rc, st = self.status()
                finally:
                    os.close(fd)
                self.assertEqual((rc, st["stopped"], st["stop_held_by"]), (2, True, ["STOP_FILE", *(["MARKER", "KEY_STORE"] if bound else ["MARKER_OF_THIS_PATH"])]))
                self.assertEqual(st["chain"] == "BUSY", held)
                self.assertTrue(rs.stop_marker(self.root, self.run).exists())
                self.assertStaysStopped((bound, held))

    def test_a_refusal_because_the_run_is_locked_still_keeps_it(self):
        for argv in (("begin", "merge"), ("close", "baseline", "--result", "FAIL"), ("init",)):
            self.new_run("baseline")
            self.stop_file.touch()
            fd = os.open(self.run, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                with patch.object(sr, "WRITER_LOCK_WAIT_SECONDS", 0.0):
                    self.assertEqual(refused(self.call, *argv), "RUN_LOCKED")
            finally:
                os.close(fd)
            self.assertStaysStopped(argv)

    def test_an_unexpected_error_does_not_skip_it(self):
        for error in (BrokenPipeError(32, "x"), MemoryError(), KeyError("k"), sr.Interrupted(15)):
            self.new_run("baseline", "decisions", "production-branch-repoint")

            def confirm(phrase, error=error):
                self.stop_file.touch()
                raise error
            with patch.object(sr, "confirm", confirm):
                self.assertIn("RUN_STOPPED", refused(self.call, "begin", "merge"))
            self.assertStaysStopped(repr(error))

    def test_only_enoent_means_absent(self):
        """Round 20: any other error is no answer. The command refuses and says that it does not know; status says UNKNOWN. A stop that
        another place shows counts at once, and one behind the place that could not be read is found when it can."""
        real = os.lstat
        for code in (errno.EIO, errno.EACCES, errno.ELOOP, errno.ESTALE, errno.ENOTDIR, errno.ENOENT):
            for name in ("STOP", None):
                self.new_run("baseline", "decisions", "production-branch-repoint")
                markers = {rs.stop_marker(self.root, self.run, by_id=b).name for b in (False, True)}

                def lstat(p, *a, **k):
                    if os.path.basename(os.fspath(p)) in ({name} if name else markers):  # noqa: B023
                        raise OSError(code, "x")  # noqa: B023
                    return real(p, *a, **k)
                with self.subTest(code=code, name=name or "marker"), rs.disk(lstat=lstat):
                    rc, st = self.status()
                    self.assertEqual((rc, st["stopped"]), (0, False) if code == errno.ENOENT else (2, "UNKNOWN"))
                    got = refused(self.call, "begin", "merge")
                    self.assertEqual(got, None if code == errno.ENOENT else "STOP_FILE_UNREADABLE:NOT_KNOWN_WHETHER_STOPPED_TRY_AGAIN")
                    self.assertFalse(any(rs.stop_marker(self.root, self.run, by_id=b).exists() for b in (False, True)))
                    if code != errno.ENOENT and name is None:  # the STOP file can be seen: that is an answer
                        self.stop_file.touch()
                        self.assertIn("RUN_STOPPED", refused(self.call, "begin", "merge"))
                        self.stop_file.unlink()
                if code != errno.ENOENT:
                    if name:  # nothing was forgotten or made up: with an answer again, a STOP file stops and its absence does not
                        self.assertEqual(self.status()[1]["stopped"], False)
                        self.stop_file.touch()
                    self.assertEqual(refused(self.call, "begin", "merge"), "RUN_STOPPED")


class Killed(Base):
    """SIGKILL: the child process is gone the instant the marker is on disk (nothing later ran: no latch, no record)."""

    def child(self, act, patches=()):
        pid = os.fork()
        if pid == 0:
            try:
                real = sr._mark_stop

                def mark(*a):
                    real(*a)
                    os.kill(os.getpid(), 9)
                with patch.object(sr, "_mark_stop", mark), contextlib.redirect_stdout(io.StringIO()):
                    act()
            finally:
                os._exit(0)
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])

    def test_a_stop_that_was_seen(self):
        for name, (prepare, act) in {**self.commands(), "status": (lambda: self.new_run("baseline"), self.status)}.items():
            with self.subTest(name):
                prepare()
                self.stop_file.touch()
                self.assertEqual(self.child(act), -9)
                self.assertStaysStopped(name)

    def test_a_fail_or_stop_that_was_typed(self):
        for name in ("close FAIL", "stop"):
            prepare, act = self.commands()[name]
            with self.subTest(name):
                prepare()
                if name == "stop":  # the stop command needs something to finish: a latch without its records
                    self.ks.set_stop(json.loads((self.run / "manifest.json").read_text())["run_id"])
                asked = []

                def killed_after_typing():
                    with patch.object(sr, "confirm", asked.append):
                        act()  # noqa: B023
                self.assertEqual(self.child(killed_after_typing), -9)
                self.assertStaysStopped(name)


class KeyStoreDown(Base):
    def marker(self):
        return rs.stop_marker(self.root, self.run)

    def test_nothing_is_asked_of_the_key_store_before_the_marker(self):
        """Every key-store write of a halting command, and every one of its reads after the decision, finds the marker."""
        self.new_run("baseline", "decisions", "production-branch-repoint", begun="merge")
        seen = []
        for op in ("set_stop", "set_head"):
            real = self.ks.__class__.__dict__.get(op) or getattr(self.ks, op).__func__
            self.addCleanup(setattr, self.ks, op, getattr(self.ks, op))
            setattr(self.ks, op, lambda *a, real=real, op=op: (seen.append((op, self.marker().exists(), self.stop_file.exists())),
                                                              real(self.ks, *a))[1])
        self.close("merge", result="FAIL")
        self.assertEqual({x[0] for x in seen}, {"set_stop", "set_head"})
        self.assertTrue(all(x[1] and x[2] for x in seen), seen)

    def test_a_key_store_that_refuses(self):
        for name, (prepare, act) in self.commands().items():
            if name in ("init", "first begin"):
                continue
            with self.subTest(name):
                prepare()
                self.stop_file.touch()
                self.ks.faults = ["fail"] * 500
                with patch.object(self.ks, "set_stop", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
                    self.assertIsNotNone(act())
                self.ks.faults = []
                self.assertStaysStopped(name)

    def test_a_hung_keychain_has_one_deadline(self):
        clock, asked = [1000.0], []

        def hang(args, timeout, **kw):
            asked.append(timeout)
            clock[0] += timeout
            raise subprocess.TimeoutExpired(args, timeout)
        self.new_run("baseline", "decisions", "production-branch-repoint", begun="merge")
        run = sr.open_run(self.run, self.plan)[0]
        run.ks = sr.MacKeychain()
        with patch.object(sr.subprocess, "run", hang), patch.object(sr.time, "monotonic", lambda: clock[0]), \
                patch.object(sr.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)), \
                patch.object(sr.Run, "ANCHOR_RETRY_SECONDS", (0.2, 0.5, 1.0, 2.0, 4.0)):
            self.assertIn("STEP_FAILED_STOPPED:merge", refused(sr.halt, run, "merge", "OPERATOR_FAIL"))
        self.assertLessEqual(clock[0] - 1000.0, 30.0)
        self.assertGreaterEqual(len(asked), 1)
        self.assertStaysStopped("hung")

    def test_a_key_store_wait_ends_at_the_deadline(self):
        with patch.object(sr.time, "sleep") as slept:
            self.assertTrue(sr.retry_wait(0.1))
            with sr.key_store_deadline(5):
                self.assertTrue(sr.retry_wait(1))
                self.assertFalse(sr.retry_wait(6))
                with sr.key_store_deadline(100):  # nesting never extends it
                    self.assertFalse(sr.retry_wait(6))
                with sr.key_store_deadline(0):
                    self.assertEqual(refused(sr.run_tool, ["true"], "CODE"), "CODE")
            self.assertTrue(sr.retry_wait(6))
        self.assertEqual(slept.call_count, 3)

    def test_the_tries_of_the_latch_and_of_an_anchor(self):
        """Tried again while there is time (one failure, then success); once only when the deadline is over; never waits past it."""
        self.new_run("baseline")
        run = sr.open_run(self.run, self.plan)[0]
        for tries in (lambda: sr.latch_stop(run), lambda: refused(run._anchor, 9, "0" * 64, "STOP") is None):
            for budget, failures, ok, calls in ((60, 1, True, 2), (0, 9, False, 1), (60, 9, False, 4)):
                n = []

                def write(*a):
                    n.append(a)
                    if len(n) <= failures:  # noqa: B023
                        raise sr.Refused("KEYSTORE_WRITE_FAILED")
                with self.subTest(budget=budget, failures=failures), patch.object(self.ks, "set_stop", write), \
                        patch.object(self.ks, "set_head", write), patch.object(sr.time, "sleep"), \
                        patch.object(sr.Run, "ANCHOR_RETRY_SECONDS", (0.2, 0.5, 1.0)), sr.key_store_deadline(budget):
                    self.assertEqual(tries(), ok)
                self.assertEqual(len(n), calls)

    def test_no_tool_is_started_after_the_deadline(self):
        with patch.object(sr.subprocess, "run", side_effect=AssertionError("started")), sr.key_store_deadline(0):
            self.assertEqual(refused(sr.run_tool, ["true"], "CODE"), "CODE")

    def test_keychain_bytes_never_escape(self):
        for out in (b"\xff\xfe\n", b"\x00\n", "clé".encode()):
            with patch.object(sr.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, out, b"")):
                self.assertIs(type(sr.MacKeychain().get_stop(str(uuid.uuid4()))), str)
                self.assertEqual(refused(sr.MacKeychain().get_key, str(uuid.uuid4())), "KEYSTORE_KEY_INVALID")


class Layers(Base):
    """The second and third layer, after a sighting or a kill left only some of them."""

    def layers(self):
        run = sr.open_run(self.run, self.plan, stopping=True)[0]
        return run.latched, run.chain.stop_recorded, "UNKNOWN" in [r["status"] for r in run.chain][-1:]

    def test_whatever_is_missing_is_completed_by_the_next_command_or_by_stop(self):
        """Start from a stop of which only the named layers exist; afterwards all exist."""
        for have in (("marker",), ("latch",), ("latch", "record"), ("record",), ("marker", "latch"), ("marker", "record")):
            for finish in ("command", "stop"):
                with self.subTest(have=have, finish=finish):
                    self.new_run("baseline", "decisions", "production-branch-repoint", begun="merge")
                    run = sr.open_run(self.run, self.plan)[0]
                    if "record" in have:
                        run.append("merge", "STOP", note="x")
                    if "latch" in have:
                        self.ks.set_stop(run.m["run_id"])
                    if "marker" in have:
                        sr.stop_sighted(self.run, "x", decided="STOP_COMMAND")
                    if finish == "stop":
                        self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 0)
                    elif have != ("record",):  # a chained STOP alone is durable; `stop` finishes it
                        self.assertEqual(refused(self.call, "close", "merge", "--result", "PASS"), "RUN_STOPPED")
                    else:
                        continue
                    self.assertEqual(self.layers()[:2], (True, True))
                    self.assertEqual(self.status_of("merge"), "FAIL")
                    self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 0)  # round 23 (N4): nothing is left to write
                    self.assertEqual(refused(self.call, "begin", "new-resources"), "RUN_STOPPED")

    def test_a_complete_stop_keeps_the_commands_own_refusal(self):
        self.new_run("baseline", "decisions", "production-branch-repoint")
        self.stop_file.touch()
        self.assertEqual(refused(self.call, "begin", "merge"), "RUN_STOPPED")
        self.assertEqual(refused(self.call, "begin", "no-such-step"), "UNKNOWN_STEP")  # not hidden by the exit check
        os.unlink(self.stop_file)
        before = sorted(p.name for p in self.run.iterdir())
        for _ in range(2):
            refused(self.call, "begin", "merge")
        self.assertEqual(sorted(p.name for p in self.run.iterdir()), before)  # no second record, no new STOP file

    def test_a_lost_latch_is_set_again(self):
        self.new_run("baseline", "decisions", "production-branch-repoint")
        self.stop_file.touch()
        refused(self.call, "begin", "merge")
        rid = json.loads((self.run / "manifest.json").read_text())["run_id"]
        del self.ks.stops[rid]
        refused(self.call, "begin", "merge")
        self.assertEqual(self.ks.stops[rid], "STOP")
        del self.ks.stops[rid]  # and by the stop command, with everything else complete (round 22: by its first look)
        self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 0)  # round 23 (N4): nothing is left to write
        self.assertEqual(self.ks.stops[rid], "STOP")

    def test_a_typed_fail_or_stop_is_marked_before_halt_even_starts(self):
        for name in ("close FAIL", "stop"):
            prepare, act = self.commands()[name]
            prepare()
            if name == "stop":
                self.ks.set_stop(json.loads((self.run / "manifest.json").read_text())["run_id"])
            marker = rs.stop_marker(self.root, self.run)
            seen = []

            def killed(*a, **k):
                seen.append(marker.exists())  # noqa: B023
                raise sr.Refused("KILLED_HERE")
            with patch.object(sr, "halt", killed):
                act()
            self.assertEqual(seen[:1], [True], name)

    def test_a_second_revoke_adds_nothing(self):
        self.new_run("baseline", "decisions")
        run = sr.open_run(self.run, self.plan)[0]
        for _ in range(2):
            sr.halt(run, "decisions", "STOP_COMMAND", revoke=True)
        self.assertEqual([r["status"] for r in run.chain if r["step"] == "decisions"], ["UNKNOWN", "PASS", "STOP", "FAIL"])
        self.assertEqual(sr.status(self.run)["chain"], "VALID")

    def test_a_chained_stop_alone_is_completed_by_the_next_command(self):
        self.new_run("baseline", "decisions", "production-branch-repoint", begun="merge")
        run = sr.open_run(self.run, self.plan)[0]
        run.append("merge", "STOP", note="x")
        self.assertEqual(refused(self.call, "close", "merge", "--result", "PASS"), "RUN_STOPPED")
        self.assertEqual(self.status_of("merge"), "FAIL")
        self.assertEqual(self.ks.get_stop(run.m["run_id"]), "STOP")

    def test_a_revoke_fails_that_step_only(self):
        self.new_run("baseline", "decisions", "production-branch-repoint")
        run = sr.open_run(self.run, self.plan)[0]
        sr.halt(run, "production-branch-repoint", "STOP_COMMAND", revoke=True)
        self.assertEqual([(r["step"], r["status"]) for r in run.chain][-2:],
                         [("production-branch-repoint", "STOP"), ("production-branch-repoint", "FAIL")])
        self.assertEqual((self.status_of("baseline"), self.status_of("decisions")), ("PASS", "PASS"))

    def test_a_writer_state_that_is_a_dangling_link_is_not_an_absent_one(self):
        self.new_run("baseline")
        self.assertEqual(refused(sr.writer_state_check, self.run), "WRITER_STATE_MISSING")
        os.symlink("nowhere", self.run / "writer-state.json")
        self.assertEqual(refused(sr.writer_state_check, self.run), "WRITER_STATE_UNREADABLE")

    def test_an_admission_run_sees_a_stop_of_sitting_1_in_every_form(self):
        target = self.frozen["target"]
        new = {"services": {n: target["services"][n] for n in ("backup-trigger", "client-portal", "compliance", "coordinator", "observer")},
               "volumes": {n: target["volumes"][n] for n in ("compliance", "coordinator", "observer")}}
        steps = [s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission"]

        def latch(run_id):
            self.ks.set_stop(run_id)

        def lands_during_the_read(run_id):
            real = sr.load_chain

            def load(*a, **k):
                self.stop_file.touch()
                return real(*a, **k)
            p = patch.object(sr, "load_chain", load)
            p.start()
            self.addCleanup(p.stop)
        for form in (None, latch, lambda r: self.stop_file.touch(), lands_during_the_read):
            self.new_run(*steps)
            run = sr.open_run(self.run, self.plan)[0]
            for r in run.chain:
                if r["step"] == "new-resources" and r["status"] == "PASS":
                    r["facts"] = new
            with patch.object(sr, "chain_facts", lambda chain, n: {**new, "end_state": dict.fromkeys(("services", "volumes", "env", "deployments"))}):
                if form is not None:
                    form(run.m["run_id"])
                self.assertEqual(refused(sr.sitting1_binding, str(self.run), run.m["target"]), form and "SITTING1_STOPPED")


class NothingDurable(Base):
    """The marker cannot be written: every command says so, every time, and exits non-zero."""

    @contextlib.contextmanager
    def disk(self, code=errno.ENOSPC):
        real = os.open

        def no(path, flags, *a, **k):
            if ".gate5-stops" in str(path):
                raise OSError(code, "x")
            return real(path, flags, *a, **k)
        with rs.disk(open=no):
            yield

    def test_said_every_time(self):
        self.new_run("baseline", "decisions", "production-branch-repoint", begun="merge")
        self.stop_file.touch()
        self.ks.faults = ["fail"] * 500
        with self.disk(), patch.object(self.ks, "set_stop", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
            for again in range(2):
                rc, st = self.status()
                self.assertEqual((rc, st["stopped"], st["stop_held_by"]), (2, True, ["STOP_FILE", *(["CHAIN"] if again else []), SAYS_NOTHING]))
                for argv in (("begin", "merge"), ("close", "merge", "--result", "FAIL"), ("begin", "decisions"),
                             ("close", "merge", "--result", "PASS"), ("begin", "no-such-step")):
                    self.assertIn(SAYS_NOTHING, refused(self.call, *argv) or "", argv)
                self.assertIn(SAYS_NOTHING, refused(sr.main, ["stop", "--run", str(self.run), "--plan", str(self.plan)]))
            message = refused(self.call, "begin", "merge")
            self.assertEqual(message.count(SAYS_NOTHING), 1)
        self.new_run()
        self.stop_file.touch()
        with self.disk():
            self.assertEqual(self.status()[1]["stop_held_by"], ["STOP_FILE", SAYS_NOTHING])
            self.assertEqual(refused(self.call, "init"), "RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY:" + SAYS_NOTHING)  # once
            self.assertEqual(refused(self.call, "begin", "no-such-step"), "UNKNOWN_STEP:" + SAYS_NOTHING)
            with patch.object(sr, "open_run", side_effect=BrokenPipeError(32, "x")):
                self.assertEqual(refused(self.call, "init"), "RUN_STOPPED:" + SAYS_NOTHING)

    def test_a_locked_run_says_it_too(self):
        self.new_run("baseline")
        self.stop_file.touch()
        fd = os.open(self.run, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with self.disk(), patch.object(sr, "WRITER_LOCK_WAIT_SECONDS", 0.0), patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.0):
            self.assertEqual(refused(self.call, "begin", "merge"), "RUN_LOCKED:" + SAYS_NOTHING)
            with patch.object(self.ks, "set_stop", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
                rc, st = self.status()
            self.assertEqual((rc, st["chain"], st["stop_held_by"]), (2, "BUSY", ["STOP_FILE", SAYS_NOTHING]))
            self.assertEqual(self.status()[1]["stop_held_by"], ["STOP_FILE", "KEY_STORE"])  # round 19: asked for without the lock too

    def test_not_said_when_the_key_store_holds_it(self):
        self.new_run("baseline", "decisions", "production-branch-repoint", begun="merge")
        self.stop_file.touch()
        with self.disk():
            self.assertEqual(refused(self.call, "begin", "merge"), "RUN_STOPPED")
            self.assertEqual(self.status()[1]["stop_held_by"], ["STOP_FILE", "CHAIN", "KEY_STORE"])
        self.assertStaysStopped("latched")

    def test_the_operators_own_file_is_not_the_runners_write(self):
        self.new_run("baseline")
        self.stop_file.touch()
        self.assertFalse(sr.write_stop(self.run, "baseline", "x"))
        os.unlink(self.stop_file)
        self.assertTrue(sr.write_stop(self.run, "baseline", "x"))

    def test_a_marker_left_unsynced_is_synced_by_the_next_sighting(self):
        self.new_run("baseline")
        marker = rs.stop_marker(self.root, self.run)
        marker.parent.mkdir(mode=0o700)
        marker.touch()
        named = rs.stop_marker(self.root, self.run, by_id=True)
        synced, real = [], os.fsync
        with patch.object(sr.os, "fsync", lambda fd: (synced.append(os.fstat(fd).st_ino), real(fd))[1]):
            self.assertTrue(sr.stop_sighted(self.run, "x", who=sr.Owners(named.name[4:], named.name[4:])).durable)
        self.assertEqual({marker.stat().st_ino, named.stat().st_ino, marker.parent.stat().st_ino, self.root.resolve().stat().st_ino}, set(synced))
        with patch.object(sr.os, "fsync", side_effect=OSError(errno.EIO, "x")):
            self.assertFalse(sr.stop_sighted(self.run, "x").durable)


class OneTimeLatch(Base):
    STEP = "compliance-commission"

    def opened(self):
        names = [s["name"] for s in K.sitting_runner.STEPS]
        self.new_run(*names[:names.index(self.STEP)], begun=self.STEP)
        m = json.loads((self.run / "manifest.json").read_text())
        return m["run_id"]

    def lid(self):
        import hashlib
        t = json.loads((self.run / "manifest.json").read_text())["target"]
        return hashlib.sha256((self.STEP + ":" + t["project_id"] + ":" + t["environment_id"]).encode()).hexdigest()

    def test_the_latch_comes_before_the_record_and_is_this_runs_to_reuse(self):
        """Killed right after the latch, right before it, or at the record: no other run ever begins; this run can."""
        names = [s["name"] for s in K.sitting_runner.STEPS]
        prior = names[:names.index(self.STEP)]
        begin = lambda: refused(self.call, "begin", self.STEP, "--evidence", self.ev(T.commission_guard()))  # noqa: E731

        class Killed(BaseException):
            pass

        def after_latch(*a, **k):
            raise Killed
        self.new_run(*prior)
        first = self.run
        rid = json.loads((self.run / "manifest.json").read_text())["run_id"]
        with patch.object(sr.Run, "append", after_latch), patch.object(sr, "open_blockers", lambda n: []), self.assertRaises(Killed):
            self.call("begin", self.STEP, "--evidence", self.ev(T.commission_guard()))
        self.assertEqual(self.ks.onetime[self.lid()], rid)
        self.assertIsNone(self.status_of(self.STEP))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.new_run(*prior)  # another run for the same production, before the first is ever loaded again
            self.assertEqual(begin(), "ONE_TIME_STEP_ALREADY_STARTED")
            self.assertEqual(self.ks.onetime[self.lid()], rid)
            self.run = first
            t = self.ks.onetime  # the fixture's stand-in history gave the second run the EARLIER one-time step's latch
            for k in t:
                t[k] = rid
            self.assertIsNone(begin())
        self.assertEqual((self.status_of(self.STEP), self.ks.onetime[self.lid()]), ("UNKNOWN", rid))
        self.assertEqual(begin(), "STEP_ALREADY_BEGUN_NO_RETRY")

    def test_a_latch_taken_by_another_run_in_the_meantime_refuses(self):
        """E.g. while the writer's preflight ran: the last look is the one that counts, and nothing is overwritten."""
        names = [s["name"] for s in K.sitting_runner.STEPS]
        self.new_run(*names[:names.index(self.STEP)])
        run = sr.open_run(self.run, self.plan)[0]
        self.assertIsNone(refused(sr.onetime_free, run, self.STEP))
        self.ks.onetime[self.lid()] = other = str(uuid.uuid4())
        self.assertEqual(refused(sr.take_onetime, run, self.STEP), "ONE_TIME_STEP_ALREADY_STARTED")
        self.assertEqual(self.ks.onetime[self.lid()], other)

    def test_a_latch_that_cannot_be_written_begins_nothing(self):
        names = [s["name"] for s in K.sitting_runner.STEPS]
        self.new_run(*names[:names.index(self.STEP)])
        real = self.ks.create_onetime

        def lands_but_reports_failure(lid, value):
            real(lid, value)
            raise sr.Refused("KEYSTORE_WRITE_FAILED")
        with patch.object(sr, "open_blockers", lambda n: []):
            with patch.object(self.ks, "create_onetime", lands_but_reports_failure):
                self.assertEqual(refused(self.call, "begin", self.STEP, "--evidence", self.ev(T.commission_guard())), "KEYSTORE_WRITE_FAILED")
            self.assertIsNone(self.status_of(self.STEP))
            self.assertFalse(sr.status(self.run)["stopped"])
            self.assertIsNone(refused(self.call, "begin", self.STEP, "--evidence", self.ev(T.commission_guard())))

    def test_a_lost_latch_is_written_by_the_next_command(self):
        for act in (("begin", "merge"), ("close", self.STEP, "--result", "PASS"), ("begin", "ledger-switch")):
            rid = self.opened()
            del self.ks.onetime[self.lid()]
            refused(self.call, *act)
            self.assertEqual(self.ks.onetime[self.lid()], rid)

    def test_a_latch_of_another_run_refuses_and_is_kept(self):
        self.opened()
        self.ks.onetime[self.lid()] = other = str(uuid.uuid4())
        want = "ONE_TIME_LATCH_HELD_BY_ANOTHER_RUN:" + self.STEP
        self.assertEqual(refused(self.call, "begin", "ledger-switch"), want)
        self.assertEqual(refused(self.call, "close", self.STEP, "--result", "PASS"), want)
        self.assertEqual(self.ks.onetime[self.lid()], other)
        self.stop_file.touch()  # and `stop` still works
        self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 0)
        self.assertEqual(self.ks.onetime[self.lid()], other)

    def test_a_step_that_was_never_begun_or_failed_writes_none(self):
        self.opened()
        self.close(self.STEP, result="FAIL")
        del self.ks.onetime[self.lid()]
        refused(self.call, "begin", "ledger-switch")
        self.assertNotIn(self.lid(), self.ks.onetime)
        self.new_run("baseline")
        refused(self.call, "begin", "decisions")
        self.assertNotIn(self.lid(), self.ks.onetime)


if __name__ == "__main__":
    unittest.main()
