"""Round 20 (rt-counterfeit fsync_unseen.py: ten syncs could be deleted and every test stayed green): for every file a sitting writes, the
whole order of what makes it durable: the sync of its bytes, the link or rename to its name, the sync of its directory, and the writes to
the key store between them. A sync that is gone, or in another place, changes the list. Synthetic data only."""
import ast
import errno
import json
import os
import re
import stat
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import converged_values_readback as cv  # noqa: E402
import freeze_plan as fp  # noqa: E402
import provision_operator as po  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import writer_binding as wb  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402

HEX = re.compile(r"[0-9a-f]{16,64}")


class Base(r18.Base):
    def trace(self, act):
        """What act() did, in order: "sync <file or directory>", "link <from> <to>", "rename", "remove", and each write to the key store."""
        log, real = [], {"fsync": os.fsync, "link": os.link, "replace": os.replace, "unlink": os.unlink}

        def name(p):
            p = Path(os.path.realpath(p)) if not str(p).startswith("/proc") else Path(p)
            if p == self.run.resolve():
                return "run/"
            if p.name in (sr.REGISTRY_NAME, ".gate5-stops"):
                return {sr.REGISTRY_NAME: "registry/"}.get(p.name, "stops/")
            where = {self.run.name: "", sr.REGISTRY_NAME: "registry/", ".gate5-stops": "stops/"}.get(p.parent.name, "")
            n = HEX.sub("#", p.name)
            return where + n if p != self.root.resolve() else "root/"

        def fsync(fd):
            path = os.readlink("/proc/self/fd/%d" % fd)
            log.append("sync " + (name(path) if not stat.S_ISDIR(os.fstat(fd).st_mode) or Path(path) != self.outdir else "out/"))
            return real["fsync"](fd)

        def link(a, b, **k):
            log.append("link %s %s" % (name(a), name(b)))
            return real["link"](a, b, **k)

        def replace(a, b, **k):
            log.append("rename %s %s" % (name(a), name(b)))
            return real["replace"](a, b, **k)

        def unlink(a, **k):
            log.append("remove " + name(a))
            return real["unlink"](a, **k)

        def store(n):
            f = getattr(self.ks, n)
            return lambda *a: (log.append("key store: " + n), f(*a))[1]
        with rs.disk(fsync=fsync, link=link, replace=replace, unlink=unlink), patch.multiple(
                self.ks, **{n: store(n) for n in ("create_key", "set_head", "create_dir", "set_registry", "set_stop", "create_onetime")}):
            act()
        return log

    @property
    def outdir(self):
        d = (self.root / "out").resolve()
        d.mkdir(mode=0o700, exist_ok=True)
        return d

    def fresh(self, n):
        return self.outdir / n


CLAIM = ["sync registry/.tmp-#", "link registry/.tmp-# registry/#", "remove registry/.tmp-#", "sync registry/", "key store: set_registry"]


def record(n, claims=0):
    """Bytes and their name (round 22, R22-Q1), then the claims, then the head (the commit), then the record's name, then the directory."""
    return ["sync .new-#", "sync run/"] + claims * CLAIM + ["key store: set_head", "link .new-# rec-%04d.json" % n, "remove .new-#", "sync run/"]


MARKERS = ["sync root/", "sync stops/#", "sync stops/", "sync root/", "sync stops/run-UUID", "sync stops/"]


class EveryFile(Base):
    maxDiff = None

    def uuid(self, log):
        return [re.sub(r"run-[#0-9a-f-]+$", "run-UUID", x) if "stops/run-" in x else x for x in log]

    def test_the_manifest(self):
        self.new_run()
        self.assertEqual(self.trace(lambda: self.call("init")), [
            "key store: create_key", "sync .tmp-#", "key store: set_head", "key store: create_dir", "link .tmp-# manifest.json", "sync run/", "remove .tmp-#",
            "sync .new-#", "link .new-# plan.json", "remove .new-#", "sync run/", "sync run/"])  # round 22: its own copy of the plan, after all the rest

    def test_the_records_and_the_claims(self):
        commands = self.commands()
        prepare, act = commands["begin"]
        prepare()
        self.assertEqual(self.trace(act), record(7))
        prepare, act = commands["close PASS"]
        prepare()
        n = len(list(self.run.glob("rec-*.json"))) + 1
        self.assertEqual(self.trace(act), record(n, claims=1))

    def test_a_stop(self):
        """The markers and the STOP file first, then the latch, then the records."""
        prepare, act = self.commands()["close FAIL"]
        prepare()
        n = len(list(self.run.glob("rec-*.json"))) + 1
        log = self.uuid(self.trace(act))
        self.assertEqual(log[:len(MARKERS)], MARKERS)
        rest = log[log.index("sync STOP"):]
        self.assertEqual(rest, ["sync STOP", "sync run/", "key store: set_stop", *record(n), *record(n + 1), *MARKERS])  # and the last look

    def test_a_stop_the_key_store_does_not_take(self):
        """Its record is written all the same (it loads as stopped), and durable; `stop` anchors it and leaves the directory synced."""
        prepare, act = self.commands()["close FAIL"]
        prepare()
        n = len(list(self.run.glob("rec-*.json"))) + 1
        with patch.object(sr.Run, "ANCHOR_RETRY_SECONDS", ()), patch.object(sr, "retry_wait", lambda s: True), patch.object(
                self.ks, "set_head", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
            log = self.uuid(self.trace(act))
        at = log.index("key store: set_stop") + 1
        self.assertEqual(log[at:at + 6], ["sync .new-#", "sync run/", "key store: set_head", "link .new-# rec-%04d.json" % n, "sync run/", "remove .new-#"])
        log = self.uuid(self.trace(lambda: sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])))
        head = log.index("key store: set_head")  # the record that is there gets its anchor before anything else is written
        self.assertEqual({x for x in log[:head] if not x.startswith("sync ")}, set())
        self.assertIn("sync run/", log[log.index("remove .new-#") + 2:])

    def test_the_binding(self):
        paths = [self.outdir / n for n in ("a", "b", "c")]
        for p in paths:
            p.write_text("{}")
        private = self.root / ".codex/private"
        private.mkdir(parents=True, exist_ok=True)
        with patch.object(Path, "home", lambda: self.root), patch.object(wb, "build", lambda *a: {"services": {}}), patch.object(
                wb, "print", lambda *a: None, create=True):
            self.assertEqual(self.trace(lambda: wb.main([*map(str, paths), str(private / "binding.json")])), ["sync .tmp-binding-#", "link .tmp-binding-# binding.json", "remove .tmp-binding-#", "sync private"])

    def test_a_marker_that_exists_is_synced_again(self):
        self.new_run()
        self.stop_file.touch()
        sr.stop_sighted(self.run, "x")
        self.assertEqual(self.trace(lambda: sr.stop_sighted(self.run, "x")), ["sync root/", "sync stops/#", "sync stops/"])

    def test_a_prepared_file_a_crash_left(self):
        """Its removal by the next command is no evidence, so nothing waits for it: only that the command goes on is asked."""
        self.new_run("baseline")
        (self.run / (".new-" + "a" * 32)).write_bytes((self.run / "rec-0001.json").read_bytes())  # this run's own, and needed by nobody
        (self.run / (".new-" + "b" * 32)).write_text("{")  # round 26: not proven to be the runner's: it stays
        log = self.trace(lambda: self.call("begin", "decisions"))
        self.assertEqual(log[0], "remove .new-#")
        self.assertEqual([p.name for p in self.run.iterdir() if p.name.startswith(".")], [".new-" + "b" * 32])

    def test_the_writers_state_file(self):
        f = self.fresh("writer-state.json")
        for _ in range(2):  # new, and over an earlier one
            self.assertEqual(self.trace(lambda: po.checkpoint(f, {"a": 1})), ["sync .tmp-writer-#", "rename .tmp-writer-# writer-state.json", "sync out/"])

    def test_the_frozen_plan(self):
        base = self.fresh("baseline.json")
        base.write_text(json.dumps(self.baseline))
        log = []
        with patch.object(Path, "home", lambda: self.root), patch.object(fp, "print", lambda *a, **k: None, create=True):
            private = self.root / ".codex/private"
            private.mkdir(parents=True, exist_ok=True)
            os.chmod(private, 0o700)
            self.private = private.resolve()
            with patch.object(fp, "freeze", lambda *a, **k: self.frozen), patch.object(sr, "rehearse_at_freeze", lambda *a, **k: None):
                log = self.trace(lambda: fp.main([str(base), str(private / "plan.json"), "--reviewed-head", "a" * 40]))
        self.assertEqual([re.sub(r"\.tmp-\S+", ".tmp", x) for x in log], ["sync .tmp", "link .tmp plan.json", "remove .tmp", "sync private"])

    def test_the_converged_values(self):
        with patch.object(cv, "PRIVATE_ROOT", self.root):
            log = self.trace(lambda: cv.write_private(self.fresh("values.json"), {"a": 1}))
        self.assertEqual(log, ["sync .tmp-converged-#", "link .tmp-converged-# values.json", "remove .tmp-converged-#", "sync out/"])

    def test_every_sync_of_the_sitting_is_one_of_these(self):
        """A new place that syncs is a new file: it needs its own list here."""
        got = {}
        for f in ("sitting_runner.py", "provision_operator.py", "freeze_plan.py", "converged_values_readback.py", "writer_binding.py", "capacity_report.py",
                  "credential_plan.py", "phase_templates.py"):
            for fn in ast.walk(ast.parse((GATE5 / f).read_text())):
                if isinstance(fn, ast.FunctionDef):
                    n = sum(isinstance(x, ast.Call) and getattr(x.func, "attr", getattr(x.func, "id", "")) in ("fsync", "to_disk", "fsync_dir") for x in ast.walk(fn))
                    if n:
                        got[f + ":" + fn.name] = n
        self.assertEqual(got, SYNCS)

    def test_one_function_syncs(self):
        """os.fsync alone leaves the data in the cache of a Mac's drive: nothing but credential_plan.to_disk calls it."""
        for f in sorted(GATE5.glob("*.py")):
            text = f.read_text()
            calls = [x.lineno for x in ast.walk(ast.parse(text)) if isinstance(x, ast.Attribute) and x.attr in ("fsync", "fdatasync", "sync", "F_FULLFSYNC")]
            self.assertEqual(len(calls), {"credential_plan.py": 1, "report_cli.py": 1, "report_delivery.py": 1}.get(f.name, 0), f.name)
        # report_cli and report_delivery send SEO reports: no step of a sitting runs them


class FullSync(unittest.TestCase):
    """credential_plan.to_disk on a platform with F_FULLFSYNC (macOS), played here, and on one without."""

    def sync(self, full, refuses=None, fsync=None):
        """(what was called, the OSError that came out)"""
        cp, calls = sr.credential_plan, []

        def fcntl_(fd, cmd):
            calls.append(("fcntl", fd, cmd))
            if refuses:
                raise OSError(refuses, "x")
            return 0

        def fsync_(fd):
            calls.append(("fsync", fd))
            if fsync:
                raise OSError(fsync, "x")
        fake = types.SimpleNamespace(fcntl=fcntl_, **({"F_FULLFSYNC": 51} if full else {}))
        with patch.object(cp, "fcntl", fake), patch.object(cp.os, "fsync", fsync_):
            try:
                cp.to_disk(7)
            except OSError as e:
                return calls, e.errno
        return calls, None

    def test_the_full_sync_where_there_is_one(self):
        self.assertEqual(self.sync(True), ([("fcntl", 7, 51)], None))
        self.assertEqual(self.sync(False), ([("fsync", 7)], None))

    def test_a_file_system_without_it_gets_the_plain_sync(self):
        for e in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOTTY, errno.EINVAL, errno.ENOSYS):
            self.assertEqual(self.sync(True, e), ([("fcntl", 7, 51), ("fsync", 7)], None))
        self.assertEqual(self.sync(True, errno.ENOTSUP, errno.EIO)[1], errno.EIO)

    def test_an_error_of_the_disk_is_an_error(self):
        for e in (errno.EIO, errno.ENOSPC, errno.EBADF):
            self.assertEqual(self.sync(True, e), ([("fcntl", 7, 51)], e))
            self.assertEqual(self.sync(False, None, e)[1], e)

    def test_every_module_has_the_same_one(self):
        """The runner's, the freeze's and the writer's are one object; the helper scripts load the file next to them."""
        self.assertIs(sr.freeze_plan.credential_plan, sr.credential_plan)
        self.assertIs(sr.provision_operator.c, sr.credential_plan)
        self.assertEqual({Path(m.__file__).resolve() for m in (sr.credential_plan, fp.credential_plan, po.c, wb.op.c, cv._load("credential_plan"))}, {GATE5 / "credential_plan.py"})


SYNCS = {
    "credential_plan.py:to_disk": 1,
    "sitting_runner.py:fsync_dir": 2, "sitting_runner.py:keep_plan": 1, "sitting_runner.py:not_confirmed": 1, "sitting_runner.py:write_new": 2, "sitting_runner.py:write_doubt": 1, "sitting_runner.py:_tmp_with": 1, "sitting_runner.py:_mark_stop": 3,
    "sitting_runner.py:create_manifest": 1, "sitting_runner.py:_sync_record": 1, "sitting_runner.py:_commit": 1, "sitting_runner.py:claim_held": 1, "sitting_runner.py:anchor_registry": 1,
    "sitting_runner.py:_stop": 1, "sitting_runner.py:writer_state_to_disk": 2, "sitting_runner.py:_write": 1, "provision_operator.py:checkpoint": 2, "freeze_plan.py:write_once": 2, "converged_values_readback.py:write_private": 2}  # freeze_plan.write_once: the plan and, since round 23 (N19), the binding


if __name__ == "__main__":
    unittest.main()
