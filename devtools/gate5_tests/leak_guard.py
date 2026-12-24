"""Round 19b: no test may leave anything of the process changed for the tests after it. In one process (how GitHub runs the suite) a
patch that stays started, such as a fake typed confirmation, silently weakens every later test. Importing this module (discovery
imports every *.py here; runner2_support imports it for a module run alone) makes unittest compare, after every single test, what
it found before that test, and after every class (its setUpClass and tearDownClass included) what was there when the first test began.
What is compared: every attribute, by identity, of each gate5 module and of the classes they define, of builtins and of the standard
modules tests patch; the standard streams, the whole environment, the current directory, the umask and the signal handlers. A
difference is a failure that names the test (or class) and what it changed; it is put back, so that no other test is blamed for it."""
import builtins
import operator
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import suite

GATE5 = str(Path(__file__).resolve().parents[2] / "deploy/gate5")
STANDARD = (builtins, os, os.path, shutil, signal, socket, subprocess, tempfile, time)
HANDLED = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGALRM, signal.SIGCHLD, signal.SIGPIPE)
STREAMS = ("stdin", "stdout", "stderr", "argv", "exit", "excepthook", "getrecursionlimit", "dont_write_bytecode")
GONE = object()
OWN = {("tempfile", "_name_sequence"), ("builtins", "_")}  # assigned by the library itself at first use
tempfile.gettempdir()  # the same: tempfile.tempdir is set by the first call
# A leak in a main test, which only Andre can let us edit: put back like any other, not reported. {test: exactly what it leaves}
KNOWN = {"test_sitting_runner.Runner.test_writer_step_argv_and_proof": {("sitting_runner", "KEYSTORE"), ("sitting_runner", "PRIVATE_ROOT")}}
_OWNERS = {}  # {name of a loaded module: {name: object}, empty when it is not compared}


def owners():
    """{name: object} whose attributes are compared: the gate5 modules loaded now, the classes they define, the standard ones."""
    out = {m.__name__: m for m in STANDARD}
    for name in [n for n in list(sys.modules) if n not in _OWNERS]:
        m = sys.modules[name]
        file = getattr(m, "__file__", None)
        mine = file and os.path.dirname(os.path.realpath(file)) == GATE5 and name != "__main__"
        _OWNERS[name] = {name: m, **{name + "." + k: v for k, v in vars(m).items() if type(v) is type and v.__module__ == name}} if mine else {}
    for found in _OWNERS.values():
        out.update(found)
    return out


def process():
    mask = os.umask(0o077)
    os.umask(mask)
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = "(gone)"
    return {"cwd": cwd, "umask": mask}


def state():
    """{owner: {attribute: value}} of everything that is compared."""
    out = {n: dict(vars(o)) for n, o in owners().items()}
    out["sys"] = {k: getattr(sys, k) for k in STREAMS}
    out["environment"] = dict(os.environ)
    out["process"] = process()
    out["signal handler"] = {s.name: signal.getsignal(s) for s in HANDLED}
    return out


def same(a, b):
    return a is b or (type(a) in (str, int) and type(a) is type(b) and a == b)


def changed(before, after):
    """[(owner, attribute)] that differ. An owner that was not loaded before (a module imported by the test) is no change."""
    out = []
    for n, was in before.items():
        now = after.get(n, {})
        if was.keys() == now.keys() and all(map(operator.is_, was.values(), map(now.__getitem__, was))):
            continue  # quick: nearly always
        out += [(n, k) for k in {**was, **now} if not same(was.get(k, GONE), now.get(k, GONE)) and (n, k) not in OWN
                and (n == "builtins" or not (k.startswith("__") and k.endswith("__")))]
    return sorted(out)


def put_back(before, keys):
    named = owners()
    for owner, k in keys:
        v = before[owner].get(k, GONE)
        if owner == "environment":
            os.environ.pop(k, None) if v is GONE else os.environ.__setitem__(k, v)
        elif (owner, k) == ("process", "cwd"):
            os.chdir(v)
        elif (owner, k) == ("process", "umask"):
            os.umask(v)
        elif owner == "signal handler":
            signal.signal(getattr(signal, k), v)
        else:
            o = sys if owner == "sys" else named[owner]
            delattr(o, k) if v is GONE else setattr(o, k, v)


def text(keys):
    return "left changed for the tests after it: " + ", ".join("%s.%s" % k for k in keys)


class Guard:
    """The two places unittest is watched at, and the state at the first test."""
    first = None
    run, class_done = unittest.TestCase.run, suite.TestSuite._tearDownPreviousClass

    def one_test(self, case, result=None):
        if result is None:
            return Guard.run(case)  # a test run by hand without a result makes its own
        before = state()
        try:
            return Guard.run(case, result)
        finally:
            keys = changed(before, state())
            if keys:
                put_back(before, keys)
            if keys and set(keys) != KNOWN.get(case.id()):
                result.addFailure(case, (AssertionError, AssertionError(case.id() + " " + text(keys)), None))

    def one_class(self, tests, test, result):
        if Guard.first is None:
            Guard.first = state()
        previous = getattr(result, "_previousTestClass", None)
        Guard.class_done(tests, test, result)
        if previous is not None and previous is not type(test):
            now = state()
            Guard.first = {**now, **Guard.first}  # a module loaded since then: as it is now
            keys = changed(Guard.first, now)
            if keys:
                put_back(Guard.first, keys)
                name = previous.__module__ + "." + previous.__qualname__
                result.addError(suite._ErrorHolder(name), (AssertionError, AssertionError(name + " " + text(keys)), None))


def install():
    if getattr(unittest.TestCase.run, "leak_guard", False):
        return
    guard = Guard()

    def run(self, result=None):
        return guard.one_test(self, result)

    def _tearDownPreviousClass(self, test, result):
        return guard.one_class(self, test, result)
    run.leak_guard = True
    unittest.TestCase.run, suite.TestSuite._tearDownPreviousClass = run, _tearDownPreviousClass


install()
