"""Round 19b: no test may leave anything of the process changed for the tests after it. In one process (how GitHub runs the suite) a
patch that stays started, such as a fake typed confirmation, silently weakens every later test. Importing this module (discovery
imports every *.py here; runner2_support imports it for a module run alone) makes unittest compare, after every single test, what
it found before that test, and after every class (its setUpClass and tearDownClass included) what was there when the first test began.
What is compared: every attribute, by identity, of each gate5 module and of the classes they define, of builtins and of the standard
modules tests patch (the list below, and every other module the tests' own sources patch: patched_by_the_tests); the contents of
the lists, dicts and sets a gate5 module holds; the same of runner2_support and oracle_facts (round 21); the standard streams, the whole environment, the current directory, the umask, the
signal handlers, the signal mask and the core-dump limit. A file that is dropped without being closed is a failure too. A
difference is a failure that names the test (or class) and what it changed; it is put back, so that no other test is blamed for it."""
import ast
import builtins
import contextlib
import importlib
import operator
import os
import resource
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from unittest import suite

GATE5 = str(Path(__file__).resolve().parents[2] / "deploy/gate5")
STANDARD = (builtins, os, os.path, shutil, signal, socket, subprocess, tempfile, time)
TESTS = Path(__file__).resolve().parent
HANDLED = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGALRM, signal.SIGCHLD, signal.SIGPIPE)
STREAMS = ("stdin", "stdout", "stderr", "argv", "exit", "excepthook", "getrecursionlimit", "dont_write_bytecode")
GONE = object()
OWN = {("tempfile", "_name_sequence"), ("builtins", "_")}  # assigned by the library itself at first use
tempfile.gettempdir()  # the same: tempfile.tempdir is set by the first call
HELD = ("runner2_support", "oracle_facts")  # round 21 (rt-counterfeit J29): what every test here builds on and expects
# Filled on purpose while tests run: these caches of the support module hold answers by what was asked, or the latest thing a test made.
FILLED = {("runner2_support", k) for k in ("_RAW_BASELINES", "_FROZEN", "_LAST_RUN", "_GIT_ANSWERS", "_PARSED", "_BEFORE", "_MERGE_FIXTURE")}
# The runner's own cache of the gate5 files, filled at the first read, emptied by _reset_snapshot: what it holds must be the file (snapshot_wrong).
SNAPSHOT = ("contents of sitting_runner", "_SNAP")
DROPPED = []  # what the interpreter could not raise: a file that was dropped open (one_test empties it)
_PATCHED = {}  # patched_by_the_tests(), once
_OWNERS = {}  # {name of a loaded module: {name: object}, empty when it is not compared}


def owners():
    """{name: object} whose attributes are compared: the gate5 modules loaded now, the classes they define, the standard ones."""
    if not _PATCHED:
        _PATCHED.update(patched_by_the_tests())
    out = {**_PATCHED, **{m.__name__: m for m in STANDARD}}
    for name in [n for n in list(sys.modules) if n not in _OWNERS]:
        m = sys.modules[name]
        file = getattr(m, "__file__", None)
        mine = file and (os.path.dirname(os.path.realpath(file)) == GATE5 and name != "__main__" or name in HELD)
        _OWNERS[name] = {name: m, **{name + "." + k: v for k, v in vars(m).items() if type(v) is type and v.__module__ == name}} if mine else {}
    for found in _OWNERS.values():
        out.update(found)
    return out


def patched_by_the_tests():
    """Every module or class of the standard library the sources here name as the object of a patch: patch.object(datetime, ...),
    patch.object(sr.dt, "datetime", ...), patch.object(Path, ...), patch("a.b"). Derived, so that a new one is compared from its first use."""
    out, mine = {}, {p.stem for p in Path(GATE5).glob("*.py")}
    for f in sorted(TESTS.glob("*.py")):
        tree, names = ast.parse(f.read_text()), {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                names.update({a.asname or a.name.split(".")[0]: (a.name if a.asname else a.name.split(".")[0], None) for a in n.names})
            elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
                names.update({a.asname or a.name: (n.module, a.name) for a in n.names})
        for n in ast.walk(tree):
            if not (isinstance(n, ast.Call) and n.args and ast.unparse(n.func) in ("patch.object", "mock.patch.object", "patch.multiple", "setattr", "patch")):
                continue
            chain, e = [], n.args[0]
            if isinstance(e, ast.Constant) and type(e.value) is str and "." in e.value:
                first, *chain = e.value.split(".")[:-1]
                target = (first, None)
            else:
                while isinstance(e, ast.Attribute):
                    chain.insert(0, e.attr)
                    e = e.value
                target = names.get(getattr(e, "id", None))
            if target is None:
                continue
            obj = _find(target, chain)
            home = getattr(obj, "__module__", None) if isinstance(obj, type) else getattr(obj, "__name__", None)
            if home and home.split(".")[0] in sys.stdlib_module_names and home.split(".")[0] not in mine:
                out[obj.__module__ + "." + obj.__qualname__ if isinstance(obj, type) else home] = obj
    return out


def _find(target, chain):
    """The object a dotted name means, or None. A module of the tests counts only when it is loaded already."""
    module, name = target
    if module not in sys.modules and module.split(".")[0] not in sys.stdlib_module_names and not os.path.exists(os.path.join(GATE5, module + ".py")):
        return None
    obj = sys.modules.get(module) or importlib.import_module(module)
    for k in ([name] if name else []) + chain:
        obj = getattr(obj, k, None)
    return obj if isinstance(obj, (type, type(sys))) else None


def contents():
    """{module: {name: a copy of the list, dict or set it holds}} of the gate5 modules: a change in place keeps the object."""
    return {n: {k: _frozen(v) for k, v in vars(m).items() if type(v) in (list, dict, set, bytearray) and not k.startswith("__") and (n, k) not in FILLED}
            for n, m in ((n, sys.modules[n]) for n, found in _OWNERS.items() if found)}


def _frozen(v):
    """Two levels are enough for what these modules hold (a list of one flag, a dict of tuples); deeper values by identity."""
    if type(v) is dict:
        return {k: _frozen(x) if type(x) in (list, set) else x for k, x in v.items()}
    return tuple(v) if type(v) in (list, bytearray) else frozenset(v)


def process():
    mask = os.umask(0o077)
    os.umask(mask)
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = "(gone)"
    return {"cwd": cwd, "umask": mask, "signal mask": frozenset(signal.pthread_sigmask(signal.SIG_BLOCK, [])), "core-dump limit": resource.getrlimit(resource.RLIMIT_CORE)}


def state():
    """{owner: {attribute: value}} of everything that is compared."""
    out = {n: dict(vars(o)) for n, o in owners().items()}
    out["sys"] = {k: getattr(sys, k) for k in STREAMS}
    out["environment"] = dict(os.environ)
    out["process"] = process()
    out.update({"contents of " + n: c for n, c in contents().items()})
    out["signal handler"] = {s.name: signal.getsignal(s) for s in HANDLED}
    return out


def same(a, b):
    return a is b or (type(a) in (str, int) and type(a) is type(b) and a == b)


def equal(owner, a, b):
    """Contents, the mask and a limit are copies: compared by value."""
    return same(a, b) or ((owner.startswith("contents of ") or owner == "process") and type(a) is type(b) and a == b)


def snapshot_wrong(was, now):
    """The paths whose kept bytes were changed, or are not those of the file there. An emptied cache, or a file of a test that is gone, is no leak."""
    def on_disk(p):
        try:
            return Path(p).read_bytes()
        except OSError:
            return None
    return [p for p, x in now.items() if (p in was and x != was[p] and x != on_disk(p)) or (p not in was and on_disk(p) not in (None, x))]


def changed(before, after):
    """[(owner, attribute)] that differ. An owner that was not loaded before (a module imported by the test) is no change."""
    out = []
    for n, was in before.items():
        now = after.get(n, {})
        if was.keys() == now.keys() and all(map(operator.is_, was.values(), map(now.__getitem__, was))):
            continue  # quick: nearly always
        out += [(n, k) for k in {**was, **now} if (snapshot_wrong(was.get(k, {}), now.get(k, {})) if (n, k) == SNAPSHOT else not equal(n, was.get(k, GONE), now.get(k, GONE))) and (n, k) not in OWN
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
        elif (owner, k) == ("process", "signal mask"):
            signal.pthread_sigmask(signal.SIG_SETMASK, v)
        elif (owner, k) == ("process", "core-dump limit"):
            with contextlib.suppress(ValueError, OSError):  # a lowered hard limit cannot be raised again: said, not mended
                resource.setrlimit(resource.RLIMIT_CORE, v)
        elif (owner, k) == SNAPSHOT:
            sys.modules["sitting_runner"]._reset_snapshot()
        elif owner.startswith("contents of "):
            held = getattr(sys.modules[owner[len("contents of "):]], k, None)
            if v is not GONE and type(held) in (list, bytearray):
                held[:] = v
            elif v is not GONE and held is not None:
                held.clear()
                held.update({x: list(y) if type(y) is tuple and type(held.get(x)) is list else y for x, y in v.items()} if type(held) is dict else v)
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
        del DROPPED[:]
        # The runner resets the filters before a run; an unclosed file becomes an error, which a destructor hands to the hook.
        warnings.filterwarnings("error", "unclosed", ResourceWarning)
        try:
            return Guard.run(case, result)
        finally:
            if DROPPED:
                result.addFailure(case, (AssertionError, AssertionError(case.id() + " dropped without closing: " + "; ".join(DROPPED)), None))
                del DROPPED[:]
            keys = changed(before, state())
            if keys:
                put_back(before, keys)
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


def _not_raised(what):
    if isinstance(what.exc_value, ResourceWarning):
        DROPPED.append(str(what.exc_value))
    else:
        sys.__unraisablehook__(what)


def install():
    if getattr(unittest.TestCase.run, "leak_guard", False):
        return
    sys.unraisablehook = _not_raised
    guard = Guard()

    def run(self, result=None):
        return guard.one_test(self, result)

    def _tearDownPreviousClass(self, test, result):
        return guard.one_class(self, test, result)
    run.leak_guard = True
    unittest.TestCase.run, suite.TestSuite._tearDownPreviousClass = run, _tearDownPreviousClass


install()
