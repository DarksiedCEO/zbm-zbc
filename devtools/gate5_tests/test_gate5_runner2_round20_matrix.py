"""Round 20 (REDESIGN of what may end a run): every command, with one fault at every point where it can meet it, once and for good:
the key store (reads, writes), the registry's lock, a file that cannot be read, a disk that takes no write, an output that is gone, a
signal. EXPECTED holds, for each command and fault, every outcome that may follow: is the run stopped, what is recorded for the
step, and what the same command says when the fault is over. A fault that is no cause of ENDS never stops a run. Synthetic data only."""
import collections
import contextlib
import errno
import io
import os
import signal
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402

refused = r18.refused
READS = ("get_key", "get_head", "get_dir", "get_registry", "get_stop", "get_onetime")
WRITES = ("create_key", "set_head", "create_dir", "set_registry", "set_stop", "create_onetime")


class Fault:
    """Fails (or acts) at call number `at` of the calls it watches; with `lasting`, at every later one too."""
    def __init__(self, at, lasting):
        self.at, self.lasting, self.n = at, lasting, 0

    def due(self):
        self.n += 1
        return self.at is not None and (self.n == self.at or (self.lasting and self.n > self.at))


class Ended(BaseException):
    pass


class Faults(r18.Base):
    """name -> a context manager that puts the fault in place."""

    def key_store(self, names, code):
        @contextlib.contextmanager
        def put(fault):
            with contextlib.ExitStack() as x:
                for n in names:
                    real = getattr(self.ks, n)

                    def call(*a, real=real):
                        if fault.due():
                            raise sr.Refused(code)
                        return real(*a)
                    x.enter_context(patch.object(self.ks, n, call))
                yield
        return put

    @contextlib.contextmanager
    def lock(self, fault):
        real = sr.RegistryLock.__enter__

        def enter(lock):
            if fault.due():
                raise sr.Refused("EVIDENCE_REGISTRY_BUSY")
            return real(lock)
        with patch.object(sr.RegistryLock, "__enter__", enter):
            yield

    def own(self, path):
        """A file of the run, the registry or the markers (not the plan, the code or this test's own)."""
        path = os.fspath(path) if not isinstance(path, int) else ""
        return any(path.startswith(str(self.root / n)) for n in ("run", sr.REGISTRY_NAME, ".gate5-stops"))

    @contextlib.contextmanager
    def reading(self, fault):
        real = os.open

        def call(path, flags, *a, **k):
            if self.own(path) and not flags & (os.O_CREAT | os.O_DIRECTORY) and fault.due():
                raise OSError(errno.EIO, "x")
            return real(path, flags, *a, **k)
        with rs.disk(open=call):
            yield

    @contextlib.contextmanager
    def writing(self, fault):
        opened, fsync, link = os.open, os.fsync, os.link

        def full():
            if fault.due():
                raise OSError(errno.ENOSPC, "x")

        def o(path, flags, *a, **k):
            if self.own(path) and flags & os.O_CREAT:
                full()
            return opened(path, flags, *a, **k)

        def f(fd):
            full()
            return fsync(fd)

        def ln(a, b, **k):
            full()
            return link(a, b, **k)
        with rs.disk(open=o), patch.object(sr.os, "fsync", f), rs.disk(link=ln):
            yield

    @contextlib.contextmanager
    def output(self, fault):
        def call(*a, **k):
            if fault.due():
                raise BrokenPipeError(errno.EPIPE, "x")
        with patch.object(sr, "print", call, create=True):
            yield

    @contextlib.contextmanager
    def signals(self, fault):
        real = sr.need

        def need(ok, code):
            if fault.due():
                os.kill(os.getpid(), signal.SIGTERM)
            return real(ok, code)

        def ended(signum, frame):  # outside the runner's trap a signal ends the process, as it does without this test
            raise Ended()
        before = signal.signal(signal.SIGTERM, ended)
        try:
            with patch.object(sr, "need", need), contextlib.suppress(Ended):
                yield
        finally:
            signal.signal(signal.SIGTERM, before)

    def faults(self):
        return {"key store does not answer": self.key_store(READS, "KEYSTORE_READ_FAILED"), "key store takes no write": self.key_store(WRITES, "KEYSTORE_WRITE_FAILED"),
                "registry busy": self.lock, "file unreadable": self.reading, "disk full": self.writing, "output gone": self.output, "signal": self.signals}


# command -> (what is recorded for its step before it, after it, what the command says when it is given again after it was done)
DONE = {"init": (None, None, "RUN_ALREADY_INITIALISED"), "first begin": (None, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY"),
        "begin": (None, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY"), "close PASS": ("UNKNOWN", "PASS", "STEP_NOT_OPEN"),
        "close FAIL": ("UNKNOWN", "FAIL", "STEP_NOT_OPEN"), "stop": ("UNKNOWN", "FAIL", "NOTHING_TO_ANCHOR")}
STEP = {"init": "baseline", "first begin": "baseline", "begin": "merge", "close PASS": "backup-proof", "close FAIL": "backup-proof", "stop": "backup-proof"}

# (stopped, the step now, the same command again: "done" or its refusal, the step after that). Stopped only: a typed FAIL or a STOP file
# (close FAIL, stop), a signal in a begun step or inside the write of a record, and a disk that failed after the head of a record was
# written (RECORD_UNCERTAIN). Never: a key store, a lock, a file or an output that gave no answer, and (round 21) an init that stopped half way.
EXPECTED = {
    ("init", "key store does not answer"): [(False, None, "RUN_ALREADY_INITIALISED", None), (False, None, "done", None)],
    ("init", "key store takes no write"): [(False, None, "done", None)],
    ("init", "registry busy"): [(False, None, "done", None)],
    ("init", "file unreadable"): [(False, None, "RUN_ALREADY_INITIALISED", None)],
    ("init", "disk full"): [("UNKNOWN", None, "INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY", None), (False, None, "RUN_ALREADY_INITIALISED", None),
        (False, None, "done", None)],
    ("init", "output gone"): [(False, None, "RUN_ALREADY_INITIALISED", None)],
    ("init", "signal"): [(False, None, "RUN_ALREADY_INITIALISED", None), (False, None, "done", None)],
    ("first begin", "key store does not answer"): [(False, None, "done", "UNKNOWN")],
    ("first begin", "key store takes no write"): [(False, None, "done", "UNKNOWN")],
    ("first begin", "registry busy"): [(False, None, "done", "UNKNOWN")],
    ("first begin", "file unreadable"): [(False, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY", "UNKNOWN")],
    ("first begin", "disk full"): [("UNKNOWN", None, "INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY", None),
        (False, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY", "UNKNOWN"), (False, None, "done", "UNKNOWN"), (True, None, "RUN_STOPPED", None)],
    ("first begin", "output gone"): [(False, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY", "UNKNOWN"), (False, None, "done", "UNKNOWN")],
    ("first begin", "signal"): [(False, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY", "UNKNOWN"), (False, None, "done", "UNKNOWN"),
        (True, "FAIL", "RUN_STOPPED", "FAIL"), (True, None, "RUN_STOPPED", None)],
    ("begin", "key store does not answer"): [(False, None, "done", "UNKNOWN")],
    ("begin", "key store takes no write"): [(False, None, "done", "UNKNOWN")],
    ("begin", "registry busy"): [(False, None, "done", "UNKNOWN")],
    ("begin", "file unreadable"): [(False, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY", "UNKNOWN"), (False, None, "done", "UNKNOWN")],
    ("begin", "disk full"): [(False, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY", "UNKNOWN"), (False, None, "done", "UNKNOWN"),
        (True, None, "RUN_STOPPED", None)],
    ("begin", "output gone"): [(False, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY", "UNKNOWN"), (False, None, "done", "UNKNOWN")],
    ("begin", "signal"): [(False, "UNKNOWN", "STEP_ALREADY_BEGUN_NO_RETRY", "UNKNOWN"), (False, None, "done", "UNKNOWN"),
        (True, "FAIL", "RUN_STOPPED", "FAIL"), (True, None, "RUN_STOPPED", None)],
    ("close PASS", "key store does not answer"): [(False, "UNKNOWN", "done", "PASS")],
    ("close PASS", "key store takes no write"): [(False, "UNKNOWN", "done", "PASS")],
    ("close PASS", "registry busy"): [(False, "UNKNOWN", "done", "PASS")],
    ("close PASS", "file unreadable"): [(False, "PASS", "STEP_NOT_OPEN", "PASS"), (False, "UNKNOWN", "done", "PASS")],
    ("close PASS", "disk full"): [(False, "PASS", "STEP_NOT_OPEN", "PASS"), (False, "UNKNOWN", "done", "PASS"),
        (True, "FAIL", "STEP_NOT_OPEN", "FAIL"), (True, "UNKNOWN", "RUN_STOPPED", "FAIL")],
    ("close PASS", "output gone"): [(False, "PASS", "STEP_NOT_OPEN", "PASS"), (False, "UNKNOWN", "done", "PASS")],
    ("close PASS", "signal"): [(False, "PASS", "STEP_NOT_OPEN", "PASS"), (False, "UNKNOWN", "done", "PASS"), (True, "FAIL", "STEP_NOT_OPEN", "FAIL")],
    ("close FAIL", "key store does not answer"): [(False, "UNKNOWN", "done", "FAIL")],
    ("close FAIL", "key store takes no write"): [(True, "FAIL", "STEP_NOT_OPEN", "FAIL"),
        (True, "FAIL", "STOP_NOT_ANCHORED:RUN_STOP_COMMAND_FIRST", "FAIL"), (True, "UNKNOWN", "STOP_NOT_ANCHORED:RUN_STOP_COMMAND_FIRST", "UNKNOWN")],
    ("close FAIL", "registry busy"): [(False, "UNKNOWN", "done", "FAIL")],
    ("close FAIL", "file unreadable"): [(False, "UNKNOWN", "done", "FAIL"), (True, "FAIL", "STEP_NOT_OPEN", "FAIL")],
    ("close FAIL", "disk full"): [(True, "FAIL", "STEP_NOT_OPEN", "FAIL"), (True, "UNKNOWN", "done", "FAIL")],
    ("close FAIL", "output gone"): [(True, "FAIL", "STEP_NOT_OPEN", "FAIL")],
    ("close FAIL", "signal"): [(False, "UNKNOWN", "done", "FAIL"), (True, "FAIL", "STEP_NOT_OPEN", "FAIL")],
    ("stop", "key store does not answer"): [(True, "FAIL", "NOTHING_TO_ANCHOR", "FAIL"), (True, "UNKNOWN", "done", "FAIL")],
    ("stop", "key store takes no write"): [(True, "FAIL", "NOTHING_TO_ANCHOR", "FAIL"), (True, "FAIL", "done", "FAIL"),
        (True, "UNKNOWN", "done", "FAIL")],
    ("stop", "registry busy"): [(True, "FAIL", "NOTHING_TO_ANCHOR", "FAIL")],
    ("stop", "file unreadable"): [(True, "FAIL", "NOTHING_TO_ANCHOR", "FAIL"), (True, "UNKNOWN", "done", "FAIL")],
    ("stop", "disk full"): [(True, "FAIL", "NOTHING_TO_ANCHOR", "FAIL"), (True, "UNKNOWN", "done", "FAIL")],
    ("stop", "output gone"): [(True, "FAIL", "NOTHING_TO_ANCHOR", "FAIL")],
    ("stop", "signal"): [(True, "FAIL", "NOTHING_TO_ANCHOR", "FAIL"), (True, "UNKNOWN", "done", "FAIL")],}


class Matrix(Faults):
    maxDiff = None

    def setUp(self):
        super().setUp()
        self.enterContext(rs.parsed_once())

    def outcome(self, name, act):
        """(stopped, the step's status, what the same command says now)."""
        st = self.status()[1]
        step = next((x["status"] for x in st["steps"] if x["step"] == STEP[name]), None)
        again = act()
        after = next((x["status"] for x in self.status()[1]["steps"] if x["step"] == STEP[name]), None)
        return st["stopped"], None if step == "NOT_STARTED" else step, "done" if again is None else again, None if after == "NOT_STARTED" else after

    def points(self, total):
        """Every point up to 40 of them; of more (signals), a spread of about 20 with the last five (and see walk)."""
        return range(1, total + 1) if total <= 40 else sorted({*range(1, 4), *range(total - 4, total + 1), *range(1, total, max(1, total // 12))})

    def walk(self):
        got, runs = collections.defaultdict(set), 0
        commands = {n: c for n, c in self.commands().items() if n in DONE}
        opened, typed = commands["stop"]
        commands["stop"] = (lambda: (opened(), self.stop_file.touch()), typed)  # `stop` finishes a stop somebody made
        with patch.object(sr.Run, "ANCHOR_RETRY_SECONDS", (0.0,)), patch.object(sr, "retry_wait", lambda s: True), \
                contextlib.redirect_stderr(io.StringIO()):
            for name, (prepare, act) in commands.items():
                prepare = rs.once_made(self, prepare)
                for fault, put in self.faults().items():
                    prepare()
                    count = Fault(None, False)
                    with put(count):
                        act()
                    for lasting in (False, True) if fault != "signal" else (False,):
                        seen = {}

                        def tried(at):
                            if at not in seen:
                                prepare()  # noqa: B023
                                with put(Fault(at, lasting)):  # noqa: B023
                                    act()  # noqa: B023
                                seen[at] = self.outcome(name, act)  # noqa: B023
                            return seen[at]
                        points = list(self.points(count.n))
                        for at in points:
                            tried(at)
                        between = list(zip(points, points[1:]))
                        while between:  # two outcomes at two points: halve, down to neighbours, so that a short phase between them is not missed
                            a, b = between.pop()
                            if b - a > 1 and tried(a) != tried(b):
                                between += [(a, (a + b) // 2), ((a + b) // 2, b)]
                        for outcome in seen.values():
                            got[name, fault].add(outcome)
                        runs += len(seen)
        return {k: sorted(v, key=str) for k, v in got.items()}, runs

    def test_every_command_with_every_fault_at_every_point(self):
        got, runs = self.walk()
        self.assertEqual(got, EXPECTED)
        self.assertGreater(runs, 500)


if __name__ == "__main__":
    unittest.main()
