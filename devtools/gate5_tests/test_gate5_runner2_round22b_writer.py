"""Round 22, rules 30, 31 (the writer's half) and 36 (rt-blackout K15, K16; rt-puppeteer K22): one failed directory sync does not end the writer, nothing
replaces COMPLETE_HOLD once it is in the file, a last line nobody can read changes nothing, and a tool that gets no value gets no terminal either.
Synthetic data only."""
import ast
import contextlib
import errno
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import runner2_support  # noqa: E402,F401 - the leak guard
import provision_operator as po  # noqa: E402
from test_provision_operator import Fake  # noqa: E402

# What the writer writes in the fixture's production, in its order: every service that backs up gets the four backup names.
BACKUP = "BACKUP_B2_APPLICATION_KEY BACKUP_B2_KEY_ID BACKUP_COORD_TOKEN BACKUP_RESTIC_PASSWORD "
WRITTEN = tuple(s + "." + n for s, names in (
    ("backup-trigger", "BACKUP_COORD_TOKEN"), ("client-portal", "PORTAL_LEGAL_SERVICE_TOKEN PORTAL_LINK_TAG_KEY"),
    ("compliance", BACKUP + "COMPLIANCE_CALLER_TOKENS COMPLIANCE_LEGAL_TOKEN"), ("finance", BACKUP + "FIN_COMPLIANCE_TOKEN FIN_LEGAL_TOKEN"),
    ("ledger", BACKUP + "LEDGER_CALLERS"), ("legal", BACKUP + "LEGAL_CALLER_TOKENS LEGAL_COMPLIANCE_TOKEN"), ("observer", "BACKUP_COORD_TOKEN"),
    ("orchestrator", "DETECTION_SERVICE_TOKEN"), ("seo", BACKUP + "SEO_COMPLIANCE_TOKEN SEO_FINANCE_TOKEN"),
    ("stripe-gateway", "STRIPE_GATEWAY_FINANCE_TOKEN")) for n in names.split())
LAST = 2 * len(WRITTEN) + 2  # the directory syncs of a run without a fault: the first state, two for each write, the last one
EIO = OSError(errno.EIO, "x")


class Disk:
    """credential_plan.to_disk and time.sleep of the writer: the syncs it asks for, in order, and which of them fail."""

    def __init__(self, fails, waits=lambda s: None):
        self.asked, self.slept, self.fails, self.waits = [], [], fails, waits

    def to_disk(self, fd):
        kind = "directory" if os.path.isdir("/proc/self/fd/%d" % fd) else "file"
        self.asked.append(kind)
        if self.fails(kind, self.asked.count(kind), self):
            raise EIO

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.waits(seconds)

    def __enter__(self):
        self.held = [patch.object(po.c, "to_disk", self.to_disk), patch.object(po.time, "sleep", self.sleep)]
        for p in self.held:
            p.start()
        return self

    def __exit__(self, *e):
        for p in reversed(self.held):
            p.stop()


class InProcess(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "writer-state.json"
        self.err = self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def go(self, f=None):
        """The writer's result, or None for a refusal."""
        f = f or Fake()
        try:
            return po.execute(f.binding, self.path, f.read, f.write, f.prompt, f.generate)
        except po.Refused:
            return None

    def state(self):
        return json.loads(self.path.read_text())


class DirectorySync(InProcess):
    def test_one_to_three_failures_at_any_checkpoint(self):
        with Disk(lambda *a: False) as d:
            self.assertEqual(self.go()["written_names"], WRITTEN)
        self.assertEqual(d.asked.count("directory"), LAST)
        self.path.unlink()
        for at in range(1, LAST + 1):
            for failures in (1, 3):
                with self.subTest(at=at, failures=failures):
                    with Disk(lambda kind, n, d, at=at, k=failures: kind == "directory" and at <= n < at + k) as d:
                        self.assertEqual(self.go(), {"status": "COMPLETE_HOLD", "written_names": WRITTEN})
                    self.assertEqual(d.slept, [0.5, 1.0, 2.0][:failures])
                    self.assertEqual((self.state()["status"], self.err.getvalue()), ("COMPLETE_HOLD", ""))
                    self.path.unlink()

    def test_a_directory_that_does_not_open_is_tried_again_too(self):
        real, seen = os.open, []

        def opened(p, flags, *a, **k):
            if flags & os.O_DIRECTORY:
                seen.append(1)
                if len(seen) in (1, 2):
                    raise EIO
            return real(p, flags, *a, **k)
        with Disk(lambda *a: False) as d, patch.object(os, "open", opened):
            self.assertEqual(self.go()["status"], "COMPLETE_HOLD")
        self.assertEqual(d.slept, [0.5, 1.0])

    def test_four_failures_before_a_write_and_nothing_is_written(self):
        for at, status, writes in ((1, "REFUSED_NO_WRITES", 0), (2, "UNKNOWN", 0), (3, "UNKNOWN", 1)):
            with self.subTest(at=at):
                f = Fake()
                with Disk(lambda kind, n, d, at=at: kind == "directory" and at <= n < at + 4) as d:
                    self.assertIsNone(self.go(f))
                self.assertEqual((d.slept, self.state()["status"], len(f.writes)), ([0.5, 1.0, 2.0], status, writes))
                self.path.unlink()

    def test_the_sync_of_the_file_is_not_repeated(self):
        """After a failed one a second may answer "good" for bytes that never reached the disk."""
        f = Fake()
        with Disk(lambda kind, n, d: kind == "file" and n == 2) as d:
            self.assertIsNone(self.go(f))
        self.assertEqual((d.slept, f.writes, self.state()["status"]), ([], [], "UNKNOWN"))

    def test_a_stop_ends_the_wait(self):
        """The handler raises in the middle of a pause: no more tries, no write."""
        def stops(seconds):
            if seconds == 1.0:
                raise po.Interrupted(signal.SIGTERM)
        f = Fake()
        with Disk(lambda kind, n, d: kind == "directory" and 2 <= n < 4, stops) as d:
            self.assertIsNone(self.go(f))
        self.assertEqual((d.slept, f.writes, self.state()["status"]), ([0.5, 1.0], [], "UNKNOWN"))


class NothingReplacesTheEnd(InProcess):
    def test_the_directory_of_the_last_state_never_syncs(self):
        with Disk(lambda kind, n, d: kind == "directory" and n >= LAST) as d:
            self.assertEqual(self.go(), {"status": "COMPLETE_HOLD", "written_names": WRITTEN})
        self.assertEqual((d.slept, d.asked.count("directory")), ([0.5, 1.0, 2.0], LAST + 3))
        self.assertEqual(self.state(), {"status": "COMPLETE_HOLD", "completed_names": list(WRITTEN), "attempted_name": None})
        self.assertEqual(self.err.getvalue(), "provisioning: every write is done and COMPLETE_HOLD is in the state file; this disk did not confirm the sync "
                                              "of its directory.\n")

    def test_a_signal_after_the_last_state(self):
        """It ends the writer (Andre's rule: a stop is a stop), and the file still says what was done."""

        def stops(seconds):
            raise po.Interrupted(signal.SIGTERM)
        with Disk(lambda kind, n, d: kind == "directory" and n == LAST, stops):
            self.assertIsNone(self.go())
        self.assertEqual((self.state()["status"], self.state()["completed_names"]), ("COMPLETE_HOLD", list(WRITTEN)))

    def test_the_last_state_that_did_not_get_into_the_file(self):
        """Its bytes did not reach the disk: the file is not complete and says so."""
        with Disk(lambda kind, n, d: kind == "file" and n == LAST):
            self.assertIsNone(self.go())
        self.assertEqual((self.state()["status"], self.state()["completed_names"]), ("UNKNOWN", list(WRITTEN)))

    def test_a_file_that_cannot_be_read_back_is_left_alone(self):
        real = os.open

        def opened(p, flags, *a, **k):
            if os.fspath(p) == str(self.path) and not flags & os.O_CREAT:
                raise EIO
            return real(p, flags, *a, **k)
        with Disk(lambda kind, n, d: kind == "directory" and n >= LAST), patch.object(os, "open", opened):
            self.assertIsNone(self.go())  # it cannot say that it is done
        self.assertEqual(self.state()["status"], "COMPLETE_HOLD")

    def test_what_the_file_holds(self):
        state = {"status": "COMPLETE_HOLD", "completed_names": ["a.B"], "attempted_name": None}
        self.assertIsNone(po.saved(self.path, state))
        po.checkpoint(self.path, state)
        self.assertIs(po.saved(self.path, state), True)
        self.assertIs(po.saved(self.path, {**state, "status": "UNKNOWN"}), False)
        self.path.write_bytes(self.path.read_bytes() + b" ")
        self.assertIs(po.saved(self.path, state), False)

    def test_any_other_end_is_written_as_before(self):
        for state, want in (({"status": "IN_PROGRESS", "completed_names": ["a.B"], "attempted_name": None}, "UNKNOWN"),
                            ({"status": "UNKNOWN", "completed_names": [], "attempted_name": "a.B"}, "UNKNOWN"),
                            ({"status": "PREFLIGHT", "completed_names": [], "attempted_name": None}, "REFUSED_NO_WRITES")):
            po.checkpoint(self.path, state)
            po.record_the_end(self.path, dict(state))
            self.assertEqual(self.state()["status"], want)


# A `railway` that keeps its variables in files; it says what its standard input is. No sh: the writer's environment is closed.
RAILWAY = """#!%s -ISB
import json, os, sys
d = %r
a = sys.argv[1:]
null = os.fstat(0).st_rdev == os.stat("/dev/null").st_rdev
def note():  # a set is noted when its value is in the file: a count of sets is a count of writes, also when the tool is killed
    with open(d + "/stdin", "a") as f:
        f.write("%%s %%s\\n" %% (a[1] if a[0] == "variable" else a[0], "null" if null else "a terminal" if os.isatty(0) else "a value"))
if a == ["--version"]:
    note(); print("railway 5.71.0"); raise SystemExit
at = d + "/" + a[a.index("--service") + 1]
with open(at) as f:
    have = json.load(f)
if a[1] == "list":
    note(); print(json.dumps(have)); raise SystemExit
have[a[a.index("--stdin") - 1]] = sys.stdin.read()
with open(at + ".new", "w") as f:
    json.dump(have, f)
os.replace(at + ".new", at)
note()
"""


# The same program and the same exit, with the tool's answers from memory: for the tests that ask only how the process ends.
IN_MEMORY = """
import json, sys
sys.path.insert(0, %r)
import provision_operator as po
data = json.loads(open(%r).read())
po.CLI.version = lambda self: None
po.CLI.read = lambda self, s: dict(data[s])
po.CLI.write = lambda self, s, n, v: data[s].update({n: v})
raise SystemExit(po.main())
"""


class RealProcess(unittest.TestCase):
    """The real writer in its own process, with a stand-in `railway` and the runner's two pipes."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.f = Fake()
        (self.root / "bin").mkdir()
        tool = self.root / "bin/railway"
        tool.write_text(RAILWAY % (sys.executable, str(self.root)))
        tool.chmod(0o755)
        ids = {s: r["id"] for s, r in self.f.binding["services"].items()}
        for s, data in self.f.data.items():
            (self.root / ids[s]).write_text(json.dumps(data))
        self.binding = self.root / "binding.json"
        self.binding.write_text(json.dumps(self.f.binding))

    def writer(self, stdin=subprocess.DEVNULL, start=("-I", "-B", str(GATE5 / "provision_operator.py")), **streams):
        ready, tell = os.pipe()
        go, say = os.pipe()
        sha = po.hashlib.sha256(self.binding.read_bytes()).hexdigest()
        flags = ["--confirm-" + x for x in ("exclusive-sitting", "production-branch-pinned", "manual-sealing", "presence-manifest-current")]
        p = subprocess.Popen([sys.executable, *start, "--apply", "--binding", str(self.binding), "--binding-sha256", sha,
                              "--state", str(self.root / "writer-state.json"), "--ready-fd", str(tell), "--go-fd", str(go), *flags],
                             pass_fds=(tell, go), stdin=stdin, env={"PATH": str(self.root / "bin") + ":/usr/bin:/bin", "HOME": str(self.root)}, **streams)
        os.close(tell)
        os.close(go)
        with open(ready, "rb") as r:
            line = r.readline()
        with contextlib.suppress(BrokenPipeError):
            os.write(say, b"GO\n")
        os.close(say)
        code = p.wait(120)
        return line, code, json.loads((self.root / "writer-state.json").read_text())

    def test_a_last_line_nobody_can_read(self):
        (self.root / "data.json").write_text(json.dumps(self.f.data))
        start = "-B", "-c", IN_MEMORY % (str(GATE5), str(self.root / "data.json"))
        for name in ("a full disk", "a reader that is gone", "a closed stream"):
            with self.subTest(name):
                with contextlib.ExitStack() as x:
                    if name == "a full disk":
                        full = os.open("/dev/full", os.O_WRONLY)
                        x.callback(os.close, full)
                        out = {"stdout": full}
                    elif name == "a reader that is gone":
                        r, w = os.pipe()
                        os.close(r)
                        x.callback(os.close, w)
                        out = {"stdout": w}
                    else:
                        out = {"preexec_fn": lambda: os.close(1)}
                    line, code, state = self.writer(start=start, stderr=subprocess.DEVNULL, **out)
                (self.root / "writer-state.json").unlink()
                self.assertRegex(line, rb"\AREADY %d\n\Z" % len(WRITTEN))
                self.assertEqual((code, state["status"], len(state["completed_names"])), (0, "COMPLETE_HOLD", len(WRITTEN)))

    def test_no_tool_gets_the_terminal(self):
        """The writer's own standard input is a terminal, as in a sitting: `railway` sees /dev/null, or the value it is given."""
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        _, code, state = self.writer(stdin=slave, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertEqual((code, state["status"]), (0, "COMPLETE_HOLD"))
        seen = [x.split(" ", 1) for x in (self.root / "stdin").read_text().splitlines()]
        self.assertEqual({tuple(x) for x in seen}, {("--version", "null"), ("list", "null"), ("set", "a value")})
        self.assertEqual(sum(x[0] == "set" for x in seen), len(WRITTEN))


def tool_calls(source):
    """[(line, how it gives the standard input)] of every start of a process in a program: the names of its keywords, a ** opened by hand."""
    tree, out = ast.parse(source), []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and ast.unparse(n.func.value) == "subprocess" and n.func.attr in (
                "run", "Popen", "call", "check_call", "check_output"):
            given = {k.arg for k in n.keywords} | {ast.unparse(k.value) for k in n.keywords if k.arg is None}
            out.append((n.lineno, sorted(given & {"stdin", "input", "given"})))
    return out


class EveryTool(unittest.TestCase):
    # Every program of a sitting that may start a process, and how many starts it has. Round 22: the runner and the freeze belong here too, one line each.
    STARTS = {"provision_operator.py": 2, "converged_values_readback.py": 0, "writer_binding.py": 0, "binding_proposal.py": 0, "capacity_report.py": 0,
              "credential_plan.py": 0, "provisioning_session.py": 0, "freeze_plan.py": 0, "sitting_runner.py": 2}
    NEEDS_THE_TERMINAL = {"sitting_runner.py": 1}  # the writer: it asks the operator for GO and for the values

    def test_every_start_says_what_its_standard_input_is(self):
        for f, n in self.STARTS.items():
            calls = tool_calls((GATE5 / f).read_text())
            self.assertEqual((f, len(calls)), (f, n))
            self.assertEqual(len([line for line, given in calls if not given]), self.NEEDS_THE_TERMINAL.get(f, 0), f)

    def test_the_check_sees_a_start_that_does_not(self):
        self.assertEqual(tool_calls("subprocess.run(a, timeout=1)\nsubprocess.Popen(a, stdin=x)\nsubprocess.run(a, **more)"), [(1, []), (2, ["stdin"]), (3, [])])

    def test_openssl(self):
        got = {}

        def run(args, **k):
            got.update(k)
            return subprocess.CompletedProcess(args, 0, "a" * 64 + "\n", "")
        with patch.object(po.subprocess, "run", run):
            self.assertEqual(po.openssl(), "a" * 64)
        self.assertEqual(got["stdin"], subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
