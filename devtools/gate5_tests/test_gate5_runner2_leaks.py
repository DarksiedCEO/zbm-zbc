"""Round 19b: leak_guard notices every kind of thing a test can leave behind and names the test; fixtures are made anew inside a test in
one way only. The leaking tests below are planted: they run in a suite of their own, against a result of their own."""
import ast
import builtins
import getpass
import os
import resource
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import leak_guard  # noqa: E402
import provision_operator as po  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402

LEFT = {  # what a test leaves -> (how, the name the guard gives it)
    "a fake confirmation": (lambda: patch.object(sr, "confirm", lambda phrase: None).start(), "sitting_runner.confirm"),
    "a key store": (lambda: patch.object(sr, "KEYSTORE", object()).start(), "sitting_runner.KEYSTORE"),
    "a constant of a class": (lambda: patch.object(sr.Run, "ANCHOR_RETRY_SECONDS", ()).start(), "sitting_runner.Run.ANCHOR_RETRY_SECONDS"),
    "another module's function": (lambda: patch.object(fp, "check_decisions", None).start(), "freeze_plan.check_decisions"),
    "a new name": (lambda: setattr(sr, "planted_name", 1), "sitting_runner.planted_name"),
    "input()": (lambda: patch.object(builtins, "input", lambda *a: "").start(), "builtins.input"),
    "standard input": (lambda: patch.object(sys, "stdin", None).start(), "sys.stdin"),
    "the environment, a new name": (lambda: os.environ.__setitem__("G5_PLANTED", "1"), "environment.G5_PLANTED"),
    "the environment, HOME": (lambda: os.environ.__setitem__("HOME", "/nowhere"), "environment.HOME"),
    "the environment, a name gone": (lambda: os.environ.pop("PATH"), "environment.PATH"),
    "the directory": (lambda: os.chdir("/"), "process.cwd"),
    "the umask": (lambda: os.umask(0o123), "process.umask"),
    "a signal handler": (lambda: signal.signal(signal.SIGTERM, lambda *a: None), "signal handler.SIGTERM"),
    "the time": (lambda: patch.object(sr.dt, "datetime", None).start(), "datetime.datetime"),
    "a password prompt": (lambda: patch.object(getpass, "getpass", None).start(), "getpass.getpass"),
    "a limit function": (lambda: patch.object(resource, "setrlimit", None).start(), "resource.setrlimit"),
    "a method of Path": (lambda: patch.object(Path, "home", None).start(), "Path.home"),
    "a blocked signal": (lambda: signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGUSR1]), "process.signal mask"),
    "the core-dump limit": (lambda: resource.setrlimit(resource.RLIMIT_CORE, (resource.getrlimit(resource.RLIMIT_CORE)[0] + 1 & 1, resource.getrlimit(
        resource.RLIMIT_CORE)[1])), "process.core-dump limit"),
    "a flag in a list": (lambda: po.STOPPING.__setitem__(0, True), "contents of provision_operator.STOPPING"),
    "an entry of a table": (lambda: sr.ENDS.__setitem__("x", ()), "contents of sitting_runner.ENDS"),
    "an entry of a table gone": (lambda: sr.STATE_STOPS.pop("KEYSTORE_"), "contents of sitting_runner.STATE_STOPS"),
    "a longer list": (lambda: sr.STEPS.append({}), "contents of sitting_runner.STEPS"),
    "subprocess.run": (lambda: patch.object(subprocess, "run", None).start(), "subprocess.run")}


def outcome(*cases):
    result = unittest.TestResult()
    # The planted classes must not be compared with the state this test itself is in: only what they change counts.
    with patch.object(leak_guard.Guard, "first", None):
        unittest.TestSuite(cases).run(result)
    return [(str(t.id()), text.strip().splitlines()[-1]) for t, text in result.failures + result.errors], result.testsRun


def planted(how, where):
    """A TestCase class with a leak in the test, in setUp, in a clean-up, or in setUpClass; its second test is innocent."""
    class Planted(unittest.TestCase):
        @classmethod
        def setUpClass(cls):
            how() if where == "setUpClass" else None

        def setUp(self):
            if self._testMethodName == "test_1":
                how() if where == "setUp" else None
                self.addCleanup(how) if where == "clean-up" else None

        def test_1(self):
            how() if where == "test" else None

        def test_2(self):
            pass
    return Planted


class TheGuard(unittest.TestCase):
    def test_every_kind_of_leak_is_named_once_and_put_back(self):
        before = leak_guard.state()
        for what, (how, name) in LEFT.items():
            for where in ("test", "setUp", "clean-up", "setUpClass"):
                cls = planted(how, where)
                bad, n = outcome(cls("test_1"), cls("test_2"))
                self.assertEqual((len(bad), n), (1, 2), (what, where, bad))
                self.assertIn("Planted" if where == "setUpClass" else "Planted.test_1", bad[0][0])
                self.assertIn("left changed for the tests after it: ", bad[0][1])
                self.assertIn(name, bad[0][1])
                self.assertEqual(leak_guard.changed(before, leak_guard.state()), [], (what, where))

    def test_a_file_dropped_open_is_a_failure(self):
        class Drops(unittest.TestCase):
            def test_1(self):
                open(__file__)  # noqa: SIM115

            def test_2(self):
                with open(__file__):
                    pass
        bad, n = outcome(Drops("test_1"), Drops("test_2"))
        self.assertEqual((len(bad), n), (1, 2), bad)
        self.assertIn("test_1 dropped without closing: unclosed file", bad[0][1])

    def test_no_source_here_opens_a_file_it_does_not_close(self):
        """Every open() stands in a `with`. (The main tests keep theirs: none has one outside.)"""
        found = []
        for f in sorted([*TESTS.glob("*.py"), *(TESTS.parents[1] / "deploy/gate5").glob("*.py")]):
            tree = ast.parse(f.read_text())
            held = {id(i.context_expr) for n in ast.walk(tree) if isinstance(n, ast.With) for i in n.items}
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and id(n) not in held and (getattr(n.func, "id", "") == "open" or getattr(n.func, "attr", "") in ("fdopen", "makefile") or (
                        getattr(n.func, "attr", "") == "open" and ast.unparse(n.func.value) not in ("os", "sr.os"))):
                    found.append("%s:%s" % (f.name, ast.unparse(n)))
        self.assertEqual(found, ["test_gate5_runner2_leaks.py:open(__file__)"])  # the planted one above

    def test_what_is_patched_is_watched(self):
        """The owners come from the sources: a test that patches a new standard module makes the guard compare it."""
        watched = set(leak_guard.patched_by_the_tests())
        self.assertLessEqual({"datetime", "getpass", "resource", "builtins", "os", "subprocess", "time"}, watched)
        self.assertTrue(any(n.endswith(".Path") for n in watched), watched)
        self.assertLessEqual(watched, set(leak_guard.owners()))

    def test_what_is_put_back_in_time_is_no_leak(self):
        class Clean(unittest.TestCase):
            def test_1(self):
                p = patch.object(sr, "confirm", None)
                p.start()
                self.addCleanup(p.stop)
                with patch.dict(os.environ, {"HOME": "/x", "G5_PLANTED": "1"}):
                    pass
        self.assertEqual(outcome(Clean("test_1")), ([], 1))

    def test_only_a_main_test_is_excused(self):
        """One leak, in a main test (a patch started over setUp's, stopped after tearDown): the exact names, nothing else."""
        self.assertEqual(leak_guard.KNOWN, {"test_sitting_runner.Runner.test_writer_step_argv_and_proof":
                                            {("sitting_runner", "KEYSTORE"), ("sitting_runner", "PRIVATE_ROOT")}})
        cls = planted(lambda: (LEFT["a key store"][0](), LEFT["a fake confirmation"][0]()), "test")
        before = leak_guard.state()
        for known, bad in (({("sitting_runner", "KEYSTORE")}, 1), ({("sitting_runner", "KEYSTORE"), ("sitting_runner", "confirm")}, 0)):
            with patch.dict(leak_guard.KNOWN, {cls("test_1").id(): known}):
                self.assertEqual(len(outcome(cls("test_1"))[0]), bad)
            self.assertEqual(leak_guard.changed(before, leak_guard.state()), [])

    def test_it_watches_this_very_run(self):
        self.assertTrue(unittest.TestCase.run.leak_guard)
        self.assertIs(type(leak_guard.Guard.first), dict)  # taken before the first class of the run
        self.assertEqual({"sitting_runner", "freeze_plan", "sitting_runner.Run", "sitting_runner.RunLock", "builtins"} - set(leak_guard.owners()), set())


class TheSettleWindow(r4.Base):
    """The other tests patch the 0.3 s pause before the writer down (runner2_support.fixture_patches): here it is the real one."""

    def test_a_stop_that_lands_in_the_real_pause_is_seen(self):
        self.history(*r4.before("secret-provision"))
        run = sr.open_run(self.run, self.plan)[0]
        run.append("secret-provision", "UNKNOWN")
        slept = []

        def pause(seconds):
            slept.append(seconds)
            (self.run / "STOP").touch()
        settle = next(p for p in self.patches if p.attribute == "WRITER_SETTLE_SECONDS").temp_original  # the module's own value
        with patch.object(sr, "WRITER_SETTLE_SECONDS", settle), patch.object(sr.time, "sleep", pause), \
                self.assertRaises(sr.Refused) as got:
            sr.launch_guard(run)
        self.assertEqual((slept, str(got.exception)), ([0.3], "RUN_STOPPED_BEFORE_WRITER"))


class OneWayToStartAgain(unittest.TestCase):
    BY_HAND = {"setUp", "tearDown", "doCleanups", "setUpClass", "tearDownClass", "doClassCleanups"}
    # The first is a main test's: binding_test's fixture, whose setUp reads files and starts nothing. The others are the one way.
    ALLOWED = {("test_provision_composition.py", "fixture.setUp"), ("runner2_support.py", "case.tearDown"),
               ("runner2_support.py", "case.doCleanups"), ("runner2_support.py", "case.setUp")}

    def test_no_fixture_method_is_called_by_hand(self):
        found = set()
        for f in sorted(TESTS.glob("*.py")):
            for n in ast.walk(ast.parse(f.read_text())):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in self.BY_HAND and ast.unparse(n.func.value) != "super()":
                    found.add((f.name, ast.unparse(n.func)))
        self.assertEqual(found, self.ALLOWED)


if __name__ == "__main__":
    unittest.main()
