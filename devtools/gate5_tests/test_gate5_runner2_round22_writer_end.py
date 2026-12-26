"""Round 22, item C (K15, K16, K23, K30; rules 28, 29, 31 (the runner's half), 32, 33, 34, 49, 50): the writer is judged by what its state file says once nothing of it is
left; the one-shot starts only with a Ledger that runs. Real processes, the real provision_operator.py with a stand-in `railway`. Synthetic data only."""
import collections
import contextlib
import errno
import hashlib
import io
import json
import os
import pty
import re
import signal
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import credential_plan as cp  # noqa: E402
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402
import test_gate5_runner2_round20_running as run20  # noqa: E402
import test_gate5_runner2_round21_looks as looks  # noqa: E402
import test_gate5_runner2_round22b_writer as lane  # noqa: E402
from table_pins import K  # noqa: E402
from test_credential_plan import fixture  # noqa: E402
from test_provision_operator import Fake  # noqa: E402

refused, STEPS = r18.refused, landed.STEPS

# A writer that speaks the runner's protocol and then ends as it is told: argv: mode, names (JSON), then the runner's own flags.
CHILD = r"""
import json, os, signal, subprocess, sys, time
a = sys.argv; mode, names = a[1], json.loads(a[2]); path = a[a.index('--state') + 1]
r, g = int(a[a.index('--ready-fd') + 1]), int(a[a.index('--go-fd') + 1])
def state(word, done):
    with open(path + '.new', 'w') as f: json.dump({'status': word, 'completed_names': done, 'attempted_name': None}, f)
    os.replace(path + '.new', path)
os.write(r, b'READY %d\n' % len(names))
with os.fdopen(g, 'rb') as asked:
    for line in asked:
        if line == b'GO\n': break
        os.write(r, b'HERE' + line[3:])
    else: raise SystemExit(2)
unfinished, _, how = mode.rpartition(' ')
state('UNKNOWN' if unfinished == 'not done,' else 'COMPLETE_HOLD', names[:-1] if unfinished == 'one short,' else names)
if unfinished == 'a child stays,': subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
if how == 'killed': os.kill(os.getpid(), signal.SIGKILL)
if how == 'hangs':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    while True: time.sleep(60)
sys.stdout.flush(); os._exit(int(how))
"""


class HowItEnds(landed.Landed):
    """Rules 28 and 29: real processes, the runner's own launch and wait."""
    test_every_operator_step = test_decisions = None

    def setUp(self):
        super().setUp()
        self.child = self.root / "child.py"
        self.child.write_text(CHILD)
        self.enterContext(patch.object(sr, "writer_write_seconds", lambda n: 1.0))
        self.enterContext(patch.object(sr, "WRITER_GRACE_SECONDS", 0.2))
        self.enterContext(patch.object(sr, "WRITER_GONE_SECONDS", 0.5))

    def run_it(self, mode, *patches):
        self.fresh_run()
        self.history(*STEPS[:STEPS.index("secret-provision")])
        args = lambda run, b, s: [sys.executable, "-B", str(self.child), mode, json.dumps(T.WRITER_NAMES), "--state", str(run.d / "writer-state.json")]  # noqa: E731
        with contextlib.ExitStack() as x:
            for p in (patch.object(sr, "writer_argv", args), *patches):
                x.enter_context(p)
            got = refused(self.call, *self.argv("secret-provision"))
        return got, self.status_of("secret-provision"), sr.status(self.run)["stopped"]

    def test_the_file_decides(self):
        for how in ("0", "1", "120", "killed", "hangs"):
            with self.subTest(how):
                self.assertEqual(self.run_it(how), (None, "PASS", False))
                if how != "0":
                    for unfinished in ("not done,", "one short,"):
                        got = self.run_it(unfinished + " " + how)
                        self.assertEqual(got[1:], ("FAIL", True), (unfinished, how, got))
        self.assertEqual(self.run_it("not done, 0")[1:], ("FAIL", True))

    def test_something_of_the_writer_is_left(self):
        """Then the file may still change: today's rule (FAIL + STOP) unless the writer ended with 0."""
        for how, status in (("1", "FAIL"), ("0", "PASS")):
            self.assertEqual(self.run_it("a child stays, " + how)[1], status, how)

    def test_the_file_changes_between_the_two_reads(self):
        real, n = sr.writer_result, []

        def once_more(run, d):
            note, names, digest = real(run, d)
            n.append(1)
            return note, names, digest + str(len(n))
        self.assertEqual(self.run_it("1", patch.object(sr, "writer_result", once_more))[1:], ("FAIL", True))
        self.assertGreaterEqual(len(n), 2)

    def test_a_stop_or_a_signal_ends_it_all_the_same(self):
        """Rule 29 (Andre's rule): also when the file says COMPLETE_HOLD."""
        real = sr.StopWatch.look

        def lands(what):
            def look(watch):
                if (self.run / "writer-state.json").exists() and not hit:
                    hit.append(1)
                    (self.run / "STOP").touch() if what == "STOP" else os.kill(os.getpid(), signal.SIGTERM)
                return real(watch)
            return patch.object(sr.StopWatch, "look", look)
        for what in ("STOP", "a signal"):
            hit = []
            got = self.run_it("hangs", lands(what))
            self.assertEqual((got[1:], hit), (("FAIL", True), [1]), (what, got))
            self.assertRegex(got[0], "STOP" if what == "STOP" else "Interrupted")
            self.assertNotIn("Error", got[0])

    def test_a_stop_that_was_seen_once(self):
        """Rule 29: the STOP file is seen while the writer runs, no marker can be written, and the file is gone again: what was seen ends the step."""
        real = sr.StopWatch.look

        def look(watch):
            if (self.run / "writer-state.json").exists() and not hit:
                hit.append(1)
                (self.run / "STOP").touch()
                with patch.object(sr, "_mark_stop", lambda *a: False):
                    try:
                        return real(watch)
                    finally:
                        (self.run / "STOP").unlink()
            return real(watch)
        hit = []
        got = self.run_it("hangs", patch.object(sr.StopWatch, "look", look))
        self.assertEqual((got[1:], hit), (("FAIL", True), [1]), got)
        self.assertNotIn("Error", got[0])

    def test_whether_a_group_is_gone(self):
        answers = iter([None, PermissionError, None, ProcessLookupError])

        def killpg(pid, sig):
            self.assertEqual((pid, sig), (77, 0))
            a = next(answers)
            if a:
                raise a
        with patch.object(sr.os, "killpg", killpg):
            self.assertIs(sr.group_gone(77), True)
        with patch.object(sr.os, "killpg", side_effect=PermissionError):
            self.assertIs(sr.group_gone(77), False)


class ToTheDisk(landed.Landed):
    """Rule 31, the runner's half: the file and its directory are synced before the PASS."""
    test_every_operator_step = test_decisions = None

    def test_before_the_pass(self):
        self.history(*STEPS[:STEPS.index("secret-provision")])
        argv, synced, real, records = self.argv("secret-provision"), [], sr.credential_plan.to_disk, []

        def to_disk(fd):
            synced.append(os.path.basename(os.readlink("/proc/self/fd/%d" % fd)) if Path("/proc/self/fd").exists() else "?")
            return real(fd)
        with patch.object(sr, "run_writer_process", self.writer), patch.object(sr.credential_plan, "to_disk", to_disk), \
                patch.object(self.ks, "set_head", lambda *a, f=self.ks.set_head: (records.append(len(synced)), f(*a))[1]):
            self.assertIsNone(refused(self.call, *argv))
        before_pass = synced[records[0]:records[1]]
        self.assertEqual(before_pass.count("writer-state.json"), 1)
        self.assertIn(self.run.name, before_pass[before_pass.index("writer-state.json") + 1:][:1])

    def test_a_disk_that_does_not_take_it(self):
        for name in ("writer-state.json", "the directory"):
            self.fresh_run()
            self.history(*STEPS[:STEPS.index("secret-provision")])
            real, real_dir = sr.credential_plan.to_disk, sr.fsync_dir

            def to_disk(fd, real=real):
                if os.fstat(fd).st_ino == (self.run / "writer-state.json").stat().st_ino:
                    raise OSError(errno.EIO, "x")
                return real(fd)

            def fsync_dir(p, real_dir=real_dir):
                if sys._getframe(1).f_code.co_name == "writer_state_to_disk":
                    raise OSError(errno.EIO, "x")
                return real_dir(p)

            def writer(args, timeout, on_ready=None):
                out = self.writer(args, timeout, on_ready)
                x.enter_context(patch.object(sr.credential_plan, "to_disk", to_disk) if name == "writer-state.json" else patch.object(sr, "fsync_dir", fsync_dir))  # noqa: B023
                return out
            with contextlib.ExitStack() as x, patch.object(sr, "run_writer_process", writer):
                self.assertEqual(refused(self.call, *self.argv("secret-provision")), "STEP_IS_BEGUN_THEN_WRITER_STATE_NOT_ON_DISK:OSError:TRY_AGAIN")
            self.assertEqual((self.status_of("secret-provision"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
            self.assertIsNone(refused(self.call, "close", "secret-provision", "--result", "PASS"))


class Advice(landed.Landed):
    """Rule 32 (K23): a damaged state file is not one that cannot be read now."""
    test_every_operator_step = test_decisions = None

    def test_the_words(self):
        self.history(*STEPS[:STEPS.index("secret-provision")])
        rs.chain_begin(self.run, self.plan, "secret-provision")
        f = self.run / "writer-state.json"
        for raw in (b"", b"{", b'{"status": "COMP', b"\xff\xfe", b"[]", b'{"status": 1, "status": 2}'):
            f.write_bytes(raw)
            said = sr.status(self.run)["open_step"]["next"]
            self.assertIn("is damaged: it does not say what the writer did", said, raw)
            self.assertIn("contact the coordinator before you close", said)  # round 27: he may still have the exact file
            self.assertNotIn("give status again", said)
        with patch.object(sr, "bounded_read", side_effect=sr.Refused("WRITER_STATE_UNREADABLE")):
            self.assertEqual(sr.writer_word([], self.run), "")
        self.assertIn("give status again", sr.next_of("secret-provision", ""))


class WhatMustRun(run20.Base):
    """Rule 33 (K30)."""

    def test_the_one_shot_needs_the_ledger(self):
        step, kind, n = "compliance-commission", "commission_export", 0
        for name in ("ledger", "legal"):  # the control: a service it does not need
            for word, how in run20.STATUS.items():
                ev, run, now = self.at(step, kind)
                run20.svc(ev, name)["latestDeployment"]["status"] = word
                want = None if name == "legal" or how is None else run20.SAID[how] % (name, word)
                self.assertEqual(self.verify(step, kind, ev, run, now), want, (name, word))
                n += want is not None
        self.assertGreater(n, 10)
        ev, run, now = self.at(step, kind)
        self.assertEqual(self.verify(step, kind, self.deploy(ev, "ledger", None), run, now), "DEPLOYMENT_GONE:ledger")

    def test_every_step_has_its_row(self):
        table = K.sitting_runner.MUST_RUN_FIRST
        self.assertEqual(set(table), {s["name"] for s in K.sitting_runner.STEPS})
        twelve = set(run20.LAST)
        for step, (services, more) in table.items():
            self.assertLessEqual(set(services), twelve, step)
            screen = sr.begin_screen(step, "sitting", "x", None)
            self.assertEqual((screen.get("these_must_run_before_you_act", []), screen.get("about_the_services", "")), (list(services), more), step)
        self.assertEqual(set(table["compliance-commission"][0]), {"ledger"})
        self.assertIn("look at the health of the ledger right before you commit", table["compliance-commission"][1])
        self.assertEqual(set(table["capacity"][0]), twelve)
        self.assertEqual(set(table["production-branch-repoint"][0]), {"detection", "ledger", "orchestrator", "stripe-gateway"})


class NamesThatWereThere(landed.Landed):
    """Rule 34: a name the inventory showed was not created by the writer; the maps of callers it rewrites by design."""
    test_every_operator_step = test_decisions = None

    def test_a_state_file_that_claims_them(self):
        for name, ok in (("legal.LEGAL_LINK_TAG_KEY", True), ("ledger.LEDGER_CALLERS", True), ("orchestrator.LEDGER_SERVICE_TOKEN", False)):
            self.fresh_run()
            self.history(*STEPS[:STEPS.index("secret-provision")])

            def writer(args, timeout, on_ready=None, name=name):
                on_ready(1)
                (self.run / "writer-state.json").write_text(json.dumps({"status": "COMPLETE_HOLD", "completed_names": [name], "attempted_name": None}))
                return types.SimpleNamespace(returncode=0)
            with patch.object(sr, "run_writer_process", writer):
                got = refused(self.call, *self.argv("secret-provision"))
            self.assertEqual(got, None if ok else "STEP_IS_BEGUN_THEN_WRITER_NAMES_THAT_WERE_THERE_BEFORE:" + name)
            self.assertEqual(self.status_of("secret-provision"), "PASS" if ok else "UNKNOWN")


class TheRealWriter(landed.Landed):
    """Rule 49: the real begin command, the real launch, the real provision_operator.py in its own process, a `railway` that keeps its variables in files."""
    test_every_operator_step = test_decisions = None

    def ready(self):
        rs.restart(self)
        f, b = rs.adopt_fake_names(self, Fake()), rs.binding_for(self.baseline)
        for s, r in f.binding["services"].items():
            r["id"] = b["services"][s]["id"]
            f.data[s].update(RAILWAY_SERVICE_ID=r["id"])
        f.binding.update({k: b[k] for k in ("project_id", "environment_id", "project_name", "environment_name")})
        self.box = Path(os.path.realpath(self.root / "tool"))
        (self.box / "bin").mkdir(parents=True, exist_ok=True)
        tool = self.box / "bin/railway"
        tool.write_text(lane.RAILWAY % (sys.executable, str(self.box)))
        tool.chmod(0o755)
        for s, r in f.binding["services"].items():
            (self.box / r["id"]).write_text(json.dumps(f.data[s]))
        (self.box / "stdin").write_text("")
        self.binding = self.root / "binding.json"
        self.binding.write_text(json.dumps(f.binding))
        self.history(*STEPS[:STEPS.index("secret-provision")])
        return ["begin", "secret-provision", "--binding", str(self.binding), "--evidence", self.ev(rs.inventory_export(self.frozen, f.binding))]

    def sets(self):
        return (self.box / "stdin").read_text().count("set a value")

    def begin(self, argv, *patches):
        with contextlib.ExitStack() as x:
            for p in (patch.dict(os.environ, PATH=str(self.box / "bin") + ":/usr/bin:/bin"), *patches):
                x.enter_context(p)
            return refused(self.call, *argv), self.status_of("secret-provision"), sr.status(self.run)["stopped"]

    def test_the_whole_way(self):
        """J28: as many names as it announced; the PASS has them, and none that was there but the callers' maps."""
        got = self.begin(self.ready())
        self.assertEqual(got, (None, "PASS", False))
        begun, passed = (json.loads(f.read_text())["facts"] for f in sorted(self.run.glob("rec-*.json"))[-2:])
        self.assertTrue(self.sets() == begun["planned_writes"] == len(passed["completed_names"]) > 20)

    def test_one_failed_sync_and_one_failed_look(self):
        """J13: the directory sync of the begin record fails once; J14: one look at the state file gets no answer: it is asked again; two: the close by hand passes."""
        real, left = sr.fsync_dir, [1]

        def fsync_dir(p):
            if Path(p) == self.run and left[0] and self.status_of("secret-provision") == "UNKNOWN":
                left[0] -= 1
                raise OSError(errno.EIO, "x")
            return real(p)
        self.assertEqual(self.begin(self.ready(), patch.object(sr, "fsync_dir", fsync_dir)), (None, "PASS", False))
        self.assertEqual(left, [0])
        look = sr.exists
        for fails, want in ((1, (None, "PASS", False)), (2, ("STEP_IS_BEGUN_THEN_WRITER_STATE_UNREADABLE", "UNKNOWN", False))):
            n = []

            def exists(p, n=n, fails=fails):
                if Path(p).name == "writer-state.json" and self.status_of("secret-provision") == "UNKNOWN" and len(n) < fails:
                    n.append(1)
                    raise OSError(errno.EIO, "x")
                return look(p)
            self.assertEqual(self.begin(self.ready(), patch.object(sr, "exists", exists)), want)
        self.assertIsNone(refused(self.call, "close", "secret-provision", "--result", "PASS"))

    def test_killed_after_its_last_word_and_before_it(self):
        """K15, K16: the whole group is killed (SIGKILL) once COMPLETE_HOLD is in the file: PASS; after the third value: FAIL + STOP."""
        def killer(ready):
            real = sr.StopWatch.look

            def look(watch):
                f = self.run / "writer-state.json"
                with contextlib.suppress(OSError, ValueError):
                    if not hit and ready(json.loads(f.read_text())):
                        hit.append(self.sets())
                        os.killpg(pid[0], signal.SIGKILL)
                return real(watch)
            popen = sr.subprocess.Popen
            return (patch.object(sr.StopWatch, "look", look), patch.object(sr.subprocess, "Popen", lambda *a, **k: (lambda p: (pid.append(p.pid), p)[1])(popen(*a, **k))))
        for ready, want in ((lambda s: s["status"] == "COMPLETE_HOLD", ("PASS", False)), (lambda s: len(s["completed_names"]) >= 3, ("FAIL", True))):
            hit, pid = [], []
            slow = contextlib.nullcontext() if want[0] == "FAIL" else patch.object(sr, "_wait_ready", self.lingering(sr._wait_ready))
            got = self.begin(self.ready(), *killer(ready), slow)
            self.assertEqual(got[1:], want, (got, hit))

    def lingering(self, wait):
        """The writer is found dead, not ended: its exit status is that of the kill, whatever moment it had reached."""
        def f(p, *a, **k):
            rc = wait(p, *a, **k)
            return -signal.SIGKILL if rc == 0 else rc
        return f

    def test_a_second_start_writes_nothing(self):
        """The coordinator's condition 3: the runner's own rules switched off, its record and the key store put back: after a whole and after a half-finished run the real
        writer refuses in its preflight: names it wrote are there, and its binding does not list them."""
        for stop_after in (None, 1, 12):
            argv = self.ready()
            before = {k: json.loads(json.dumps(v)) for k, v in vars(self.ks).items() if type(v) is dict and k != "keys"}
            used = self.root / sr.REGISTRY_NAME
            claimed = {f.name for f in used.iterdir()} if used.is_dir() else set()
            real, look = sr.run_writer_process, sr.StopWatch.look

            def killed(args, timeout, on_ready=None):
                with contextlib.suppress(sr.Refused):
                    real(args, timeout, on_ready)
                raise SystemExit(9)

            def enough(watch, stop_after=stop_after):
                sr.need(stop_after is None or self.sets() < stop_after, "ENOUGH")
                return look(watch)
            with contextlib.suppress(SystemExit):
                self.begin(argv, patch.object(sr, "run_writer_process", killed), patch.object(sr.StopWatch, "look", enough), patch.object(sr, "halt", side_effect=SystemExit(9)))
            n = self.sets()
            self.assertGreaterEqual(n, stop_after or 20)
            for k, v in vars(self.ks).items():
                if type(v) is dict and k != "keys":
                    v.clear()
                    v.update(before.get(k, {}))
            for f in [*self.run.glob("rec-*.json")]:
                if json.loads(f.read_text())["step"] == "secret-provision":
                    f.unlink()
            (self.run / "writer-state.json").unlink()
            for f in [f for f in used.iterdir() if f.name not in claimed]:  # the registry of used evidence too (round 25: a one-time try claims its own bytes beside its files)
                f.unlink()
            with contextlib.redirect_stderr(io.StringIO()):
                got = self.begin(argv, patch.object(sr, "onetime_not_lost", lambda *a, **k: None))
            self.assertRegex(got[0], "^WRITER_PREFLIGHT_NOTHING_BEGUN:")
            self.assertEqual(self.sets(), n)


class OnTheNamesOfProduction(TheRealWriter):
    """Rule 34 where the sitting meets it: the real writer on the names production really has (the pull of 2026-12-22): 20 of the 81 slots of the credential plan are there, four of them
    maps of callers; one is sealed. A refusal here would sit on a step that starts only once."""
    test_the_whole_way = test_one_failed_sync_and_one_failed_look = test_killed_after_its_last_word_and_before_it = test_a_second_start_writes_nothing = None
    SEALED = ("legal", "LEGAL_SERVICE_TOKEN")

    def ready(self):
        rs.restart(self)
        self.baseline, _ = rs.live_shape_export("sitting", captured=rs.captured_at(40))
        self.frozen = fp.freeze(json.dumps(self.baseline), rs.reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))
        b, inv = rs.binding_for(self.baseline), {k: c._value for k, c in fixture().items() if c._value is not None}
        value = lambda slot: inv[slot if slot in inv else cp.role_of(slot)]  # noqa: E731
        have = {(s, n) for s, r in b["services"].items() for n in r["names"]}
        self.there = have & cp.REQUIRED
        grants = {hashlib.sha256(value(role).encode()).hexdigest(): cp.grant(*to) for role, to in cp.LEDGER.items() if role in self.there}
        inv[cp.LEDGER_MAP] = json.dumps(grants)
        self.values, plan = {s + "." + n: value((s, n)) for s, n in cp.REQUIRED if (s, n) in inv or cp.role_of((s, n)) in inv}, rs.plan_values(1798023600)
        self.box = Path(os.path.realpath(self.root / "tool"))
        (self.box / "bin").mkdir(parents=True, exist_ok=True)
        tool = self.box / "bin/railway"
        tool.write_text(lane.RAILWAY % (sys.executable, str(self.box)))
        tool.chmod(0o755)
        for s, r in b["services"].items():
            data = {"RAILWAY_PROJECT_ID": b["project_id"], "RAILWAY_ENVIRONMENT_ID": b["environment_id"], "RAILWAY_PROJECT_NAME": b["project_name"],
                    "RAILWAY_ENVIRONMENT_NAME": b["environment_name"], "RAILWAY_SERVICE_ID": r["id"], "RAILWAY_SERVICE_NAME": s}
            data.update({n: self.values[s + "." + n] if (s, n) in self.there else plan.get(s, {}).get(n, "0" if n == "BACKUP_LAUNCH_ENABLED" else "set") for n in r["names"] if (s, n) != self.SEALED})
            (self.box / r["id"]).write_text(json.dumps(data))
        (self.box / "stdin").write_text("")
        self.binding = self.root / "binding.json"
        self.binding.write_text(json.dumps(b))
        self.history(*STEPS[:STEPS.index("secret-provision")])
        return ["begin", "secret-provision", "--binding", str(self.binding), "--evidence", self.ev(rs.inventory_export(self.frozen, b))]

    @contextlib.contextmanager
    def operator(self):
        """A terminal for the writer, and somebody who types what it asks for."""
        ours, theirs = pty.openpty()
        kept, self.asked, seen = (os.dup(0), os.dup(2)), [], [""]

        def types():
            with contextlib.suppress(OSError):
                while True:
                    seen[0] += os.read(ours, 4096).decode()
                    for label in re.findall(r"([a-z-]+\.[A-Z0-9_]+) (?:existing value|NEW value from the password manager)(?: repeat)? \(hidden\): ", seen[0]):
                        self.asked.append(label)
                        seen[0] = ""
                        os.write(ours, (self.values[label] + "\n").encode())
        sys.stderr.flush()
        os.dup2(theirs, 0)
        os.dup2(theirs, 2)
        t = threading.Thread(target=types, daemon=True)
        t.start()
        try:
            yield
        finally:
            os.dup2(kept[0], 0)
            os.dup2(kept[1], 2)
            for fd in (*kept, theirs):
                os.close(fd)
            t.join(5)
            os.close(ours)

    def test_production(self):
        argv = self.ready()
        maps = {*cp.CALLERS, cp.LEDGER_MAP}
        self.assertEqual((len(self.there), len(cp.REQUIRED), len(self.there & maps), self.SEALED in self.there), (20, 81, 4, True))
        got = self.begin(argv, self.operator(), patch.object(sys, "stdin", io.StringIO()))
        self.assertEqual(got, (None, "PASS", False), self.asked)
        self.assertEqual(sorted(set(self.asked)), sorted(x for x in self.asked[::2]))  # each asked twice
        self.assertEqual(set(self.asked), {"legal.LEGAL_SERVICE_TOKEN", "coordinator.BACKUP_B2_APPLICATION_KEY", "coordinator.BACKUP_B2_KEY_ID", "coordinator.BACKUP_RESTIC_PASSWORD",
                                           "observer.BACKUP_RESEND_API_KEY"})  # the sealed one, and the four a person enters
        begun, passed = (json.loads(f.read_text())["facts"] for f in sorted(self.run.glob("rec-*.json"))[-2:])
        self.assertTrue(self.sets() == begun["planned_writes"] == len(passed["completed_names"]) > 40)
        self.assertEqual({x for x in passed["completed_names"] if tuple(x.split(".")) in self.there} - {".".join(m) for m in maps}, set())


class TheCloseOfTheOneShot(looks.OneFault):
    """Rule 50: one failure at every call to the disk and the key store during the close of compliance-commission: it ends nothing before the record is announced, and the
    same close passes afterwards."""
    test_secret_provision = test_compliance_commission = None

    def begin(self, step, at):
        if self.made[0] != step:
            def make():
                self.fresh_run()
                self.history(*STEPS[:STEPS.index(step)])
                rs.chain_begin(self.run, self.plan, step)
            self.made = step, rs.once_made(self, make)
        self.made[1]()
        now = sr.stamp(sr.dt.datetime.now(sr.dt.timezone.utc))
        after = sr.stamp(sr.dt.datetime.now(sr.dt.timezone.utc))  # round 28 (D11): the deployment that empties the start command
        self.file = self.ev({**T.commission(), "committed_at": now, "start_command_captured_at": after, "after_the_one_shot": {
            "deployment_id": rs.deployment_id(), "deployment_created_at": after, "start_command": None, "log_ends_at": "config.load", "captured_at": after}})
        with self.one(at) as seen:
            real = sr.open_run  # armed from the start of the close, not from a record
            with patch.object(sr, "open_run", real):
                self.arm()
                self.got = refused(self.call, "close", step, "--result", "PASS", "--evidence", self.file)
        return seen

    @contextlib.contextmanager
    def one(self, at):
        link = {}

        def disk(f, **calls):
            link.update(calls)
            return f(**calls)
        with patch.object(rs, "disk", lambda f=rs.disk, **calls: disk(f, **calls)), super().one(at) as seen:
            def arm():
                probe = self.root / "armed"
                probe.write_text('"status":"UNKNOWN"')
                (self.root / "armed2").unlink(missing_ok=True)
                link["link"](str(probe), str(self.root / "armed2"))
            self.arm = arm
            yield seen

    def test_the_close(self):
        step = "compliance-commission"
        total = self.begin(step, None)["n"]
        self.assertIsNone(self.got)
        ends = collections.Counter()
        for at in range(1, total + 1):
            where = self.begin(step, at)["where"]
            self.assertIsNotNone(where, at)
            if sr.status(self.run)["stopped"] is not False:
                ends[where] += 1
            elif self.status_of(step) != "PASS":
                self.assertIsNone(refused(self.call, "close", step, "--result", "PASS", "--evidence", self.file), where)
        self.assertGreater(total, 45)
        self.assertEqual(dict(ends), {"link rec": 1})  # between the head of the PASS and its file: on the lost-run list


if __name__ == "__main__":
    unittest.main()
