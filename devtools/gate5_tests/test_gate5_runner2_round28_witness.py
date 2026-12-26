"""Round 28: what stands between the typed words and a one-time latch: the last look, and what production itself shows of the step. Synthetic data only."""
import contextlib
import copy
import inspect
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import credential_plan as cp  # noqa: E402
import freeze_plan as fp  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22_proof as proof  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402
import test_gate5_runner2_round27_rules as rules  # noqa: E402

ONE_TIME = rules.ONE_TIME


def ctrl_c():
    os.kill(os.getpid(), signal.SIGINT)


class TheLastLook(rules.RightBeforeTheLatch):
    """Items 38 to 40: for every one-time step, whatever happens while the search through the other directories runs is seen before the latch."""

    def during_the_search(self, step, happens):
        """The begin of the step; happens() while the last search runs: (screen of the refusal or None)."""
        real = sr.not_begun_elsewhere
        armed = []

        def search(run, name):
            real(run, name)
            if armed:
                happens()
        with patch.object(sr, "not_begun_elsewhere", search):
            return self.begun(lambda: armed.append(1))

    def test_what_happens_during_the_search(self):
        late = []
        for step in ONE_TIME:
            again = self.once(step)
            for what, code in (("nothing", None), ("signal", "INTERRUPTED_NOTHING_BEGUN"), ("latch", "RUN_STOPPED"), ("file", "RUN_STOPPED"), ("time", "FIRST_DUE_TOO_SOON")):
                again()
                run_id, self.go, held = json.loads((self.run / "manifest.json").read_text())["run_id"], 0, len(getattr(self.ks, "onetime", {}))
                late.clear()
                happens = {"nothing": lambda: None, "signal": ctrl_c, "latch": lambda i=run_id: self.ks.set_stop(i), "file": lambda: (self.run / "STOP").touch(), "time": lambda: late.append(1)}[what]
                with patch.object(sr, "lost_by_time", lambda run, now=None: "FIRST_DUE_TOO_SOON" if late else None):
                    screen = self.during_the_search(step, happens)
                with self.subTest(step=step, what=what):
                    self.assertEqual((self.go, len(getattr(self.ks, "onetime", {})) - held), (1, 1) if code is None else (0, 0), screen)
                    if code:
                        self.assertIn(code, screen)
                    if what == "signal":
                        self.assertIsNone(self.status_of(step))

    def test_a_signal_while_the_latch_is_written(self):
        """The keychain asks for its password, and Ctrl-C is pressed: the step is reserved, not begun, and this run can still begin it."""
        for step in ONE_TIME:
            self.ready(step)
            real = self.ks.create_onetime
            self.go = 0
            with patch.object(self.ks, "create_onetime", lambda lid, value: (real(lid, value), ctrl_c())):
                screen = self.begun(lambda: None)
            with self.subTest(step):
                self.assertEqual((self.go, self.status_of(step)), (0, None), screen)
                self.assertIn("INTERRUPTED_NOTHING_BEGUN", screen)
                self.assertIn("begin it again in THIS run", screen)
                self.assertIsNone(self.begun(lambda: None) if step != "secret-provision" else None)


class EveryBegin(seven.Base):
    """The same look in every other begin: a Ctrl-C that waits right before the record leaves the step open and the run alive."""

    def test_every_other_step(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        asked = []
        for step in seven.o22.STEPS:
            if step in ONE_TIME:
                self.assertIsNone(self.begin(step, self.files(step)), step)
            else:
                files, real = self.files(step), sr.last_look

                def look(run, name, real=real):
                    if isinstance(run.d, Path):  # not the rehearsal that a begin runs
                        ctrl_c()
                        asked.append(name)
                    return real(run, name)
                with patch.object(sr, "last_look", look):
                    self.assertEqual(self.begin(step, files), "INTERRUPTED_NOTHING_BEGUN", step)
                self.assertIsNone(self.begin(step, files), step)
            if step not in ("decisions", "secret-provision"):
                self.assertIsNone(self.close(step, self.close_file(step)), step)
        self.assertEqual(asked, [s for s in seven.o22.STEPS if s not in ONE_TIME])


def with_name(export, service, name):
    x = copy.deepcopy(export)
    of = seven.service(x, service)
    of["variableNames"] = sorted({*of["variableNames"], name})
    return x


CODE = "THIS_STEP_WAS_STARTED_BEFORE:PRODUCTION_SHOWS_IT"


class TheWitness(seven.Base):
    """Items 13b, 17, 18: production itself says whether a one-time step was started, and only by a name ON ITS SERVICE."""

    def with_export(self, files, change):
        return [(o, change(x) if "services" in x else x) for o, x in files]

    def test_the_first_write(self):
        """Whatever the writer finds: its first write is the witness. A name that sorts before it would take the witness away without a word."""
        first = min(cp.REQUIRED - cp.FORBIDDEN)
        self.assertEqual(first, ("backup-trigger", "BACKUP_COORD_TOKEN"))
        self.assertEqual(cp.WITNESS, {"secret-provision": ("backup-trigger", "BACKUP_COORD_TOKEN"), "compliance-commission": ("compliance", "LEDGER_SERVICE_URL")})
        self.assertTrue(("coordinator", "BACKUP_COORD_TOKEN") in cp.GENERATED)  # never there before the writer, so always written
        self.assertTrue(first in cp.DIRECT[("coordinator", "BACKUP_COORD_TOKEN")])
        self.assertIn("for (s,n),value in sorted(changes.items()):", (GATE5 / "provision_operator.py").read_text())

    def test_the_one_shot_refuses_without_its_name(self):
        """Run as it is, with everything but the name: it refuses before it touches the store."""
        store = self.root / "store"
        store.mkdir(mode=0o700)
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "LEDGER_SERVICE_TOKEN": "synthetic-" * 4}
        got = subprocess.run([sys.executable, "-B", str(GATE5 / "compliance_commission.py"), "--store", str(store.resolve()), "--execute", "--ledger-phase", "legacy-pre-supervisor", "--confirm-empty-store",
                              "--confirm-ingress-closed"], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((got.returncode, got.stdout, list(store.iterdir())), (2, "", []), got.stderr)

    def test_an_honest_first_sitting(self):
        """The names of production of Dec 22: nothing of either witness stands on its service, though the same names or others of the plan stand elsewhere."""
        live = rs._LIVE_NAMES
        export = {"services": [{"service": {"name": n}, "variableNames": names, "config": {"source": {"repo": "x"} if n == "ledger" else None}} for n, names in live.items()]}
        self.assertEqual([cp.witness_in(export, step) for step in ONE_TIME], [None, None])
        self.assertEqual(sorted(n for n, names in live.items() if "LEDGER_SERVICE_URL" in names), ["finance", "legal", "orchestrator", "seo"])
        self.assertTrue({("finance", "FIN_CALLER_TOKENS"), ("ledger", "LEDGER_CALLERS"), ("legal", "LEDGER_SERVICE_TOKEN")} <= {(s, n) for s, names in live.items() for n in names} & cp.REQUIRED)

    def test_the_freeze(self):
        """A plan frozen after the step would take the name for what always stood there: refused for either name, on its service only."""
        ok = lambda x: fp.freeze(json.dumps(x), rs.reviewed_head())  # noqa: E731
        base = self.baseline
        ok(base)
        for step, service, name in (("secret-provision", "backup-trigger", "BACKUP_COORD_TOKEN"), ("compliance-commission", "compliance", "LEDGER_SERVICE_URL")):
            with self.subTest(step), self.assertRaises(fp.Refused) as e:
                ok(with_name(base, service, name))
            self.assertEqual(str(e.exception), CODE + ":" + step)
            self.assertIn("contact the coordinator", json.dumps(e.exception.more))

    def test_both_begins_after_every_later_step(self):
        """Everything this Mac remembers is from right before the step: the run, the key store, the record of used evidence, the plan. An honest fresh export of production as every later step leaves it."""
        for step in ONE_TIME:
            with self.subTest(step):
                rs.restart(self)
                self.up_to(step)
                files, target = self.files(step), sr.plan_target(self.frozen)
                seen = []
                self.assertIsNone(self.begin(step, files))
                if step != "secret-provision":
                    seen.append(("begun", self.production.export(self.chain())))
                    self.assertIsNone(self.close(step, self.close_file(step)), step)
                for later in seven.o22.STEPS[seven.o22.STEPS.index(step) + 1:]:
                    seen.append((later, self.production.export(self.chain())))
                    if later == "backup-proof":
                        break
                    self.assertIsNone(self.begin(later, self.files(later)), later)
                    self.assertIsNone(self.close(later, self.close_file(later)), later)
                self.assertGreater(len(seen), 8)
                for after, export in seen:
                    if after == "begun":  # GO given, nothing committed yet: production is as it was
                        continue
                    with self.subTest(after=after), self.assertRaises(sr.Refused) as e:
                        sr.shows_it_ran(step, export, target)
                    self.assertEqual(str(e.exception), CODE + ":" + step)
                    self.assertIn("put nothing back", json.dumps(e.exception.more))

    def test_a_mac_that_remembers_nothing(self):
        """Coordinator's addition A, by the real begin: the plan, the run directory, the key store and the record of used evidence are all from right before the step. Production is as ledger-switch, and as the last step, left it.
        With the clock put back too, so that no rule of time answers first, it is the witness that refuses; by the true clock it is refused as well. No latch is taken either way."""
        last = "schedule-removal"
        for step in ONE_TIME:
            rs.restart(self)
            self.up_to(step)
            files, then = self.files(step), self.production.at
            kept = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
            items = {k: copy.deepcopy(v) for k, v in vars(self.ks).items() if type(v) is dict}
            self.assertIsNone(self.begin(step, files))
            exports = []
            for s in seven.o22.STEPS[seven.o22.STEPS.index(step):seven.o22.STEPS.index(last) + 1]:
                if s != step:
                    self.assertIsNone(self.begin(s, self.files(s)), s)
                if s != "secret-provision":
                    self.assertIsNone(self.close(s, self.close_file(s)), s)
                if s in ("ledger-switch", last):
                    exports.append((s, self.production.export(self.chain())))
            late = self.production.at
            self.assertEqual(len(exports), 2)
            for after, export in exports:
                for clock in ("then", "now"):
                    for p in [p for p in self.root.rglob("*") if p.is_file()]:
                        p.unlink()
                    for p, data in kept.items():
                        (self.root / p).parent.mkdir(parents=True, exist_ok=True)
                        (self.root / p).write_bytes(data)
                        os.chmod(self.root / p, 0o600)
                    for k in [k for k, v in vars(self.ks).items() if type(v) is dict]:
                        vars(self.ks)[k].clear()
                        vars(self.ks)[k].update(copy.deepcopy(items.get(k, {})))
                    self.production.at = then if clock == "then" else late
                    shown = {**copy.deepcopy(export), "captured_at": sr.stamp(self.production.at)}
                    with self.subTest(step=step, after=after, clock=clock):
                        sr._reset_snapshot()
                        self.assertEqual((sr.status(self.run)["stopped"], len(self.ks.onetime)), (False, len(items.get("onetime", {}))))  # nothing on this Mac speaks against it
                        got = self.begin(step, [(o, shown if "services" in x else x) for o, x in files])
                        self.assertTrue(got and (clock == "now" or got == CODE + ":" + step), got)
                        self.assertEqual(len(self.ks.onetime), len(items.get("onetime", {})))
                self.production.at = late

    def test_the_begin_itself(self):
        """The real begin with such an export: refused by the witness before anything else is said of it, nothing taken, and the honest file still passes."""
        for step in ONE_TIME:
            rs.restart(self)
            self.up_to(step)
            files, held = self.files(step), len(getattr(self.ks, "onetime", {}))
            with self.subTest(step):
                self.assertEqual(self.begin(step, self.with_export(files, lambda x: with_name(x, *cp.WITNESS[step]))), CODE + ":" + step)
                other = next(s for s in ("finance", "legal") if s != cp.WITNESS[step][0])
                self.assertNotIn(CODE, self.begin(step, self.with_export(files, lambda x: with_name(x, other, cp.WITNESS[step][1]))) or "") if step == "secret-provision" else None
                self.assertEqual(len(getattr(self.ks, "onetime", {})), held)
                self.assertIsNone(self.begin(step, files))


class MadeByNobody(seven.Base):
    """Item 48 (rt-counterfeit R27-CF1): a rollback or a redeploy by hand between two steps. The next file that shows the service names it, and only a typed yes goes on. An honest sitting is never asked about one."""

    def says_no(self):
        real = self.types_the_phrase

        def answer(phrase):
            if phrase.startswith("NOTHING WAS DONE BY HAND"):
                raise sr.Refused("NOT_APPROVED")
            return real(phrase)
        return patch.object(sr, "confirm", answer)

    def test_between_two_steps(self):
        #     by hand before this step, the service, the step whose file shows it, at its begin
        for before, service, asked_at, begin in (("secret-provision", "seo", "secret-provision", True), ("secret-commit", "ledger", "secret-commit", True), ("owner-limits", "orchestrator", "capacity", False)):
            with self.subTest(service):
                rs.restart(self)
                self.up_to(before)
                self.production.deploy(service)
                its = self.production.services[service]["latestDeployment"]["id"]
                for step in seven.o22.STEPS[seven.o22.STEPS.index(before):seven.o22.STEPS.index(asked_at)]:
                    self.assertIsNone(self.begin(step, self.files(step)), step)
                    self.assertIsNone(self.close(step, self.close_file(step)), step)
                files = self.files(asked_at)
                if not begin:
                    self.assertIsNone(self.begin(asked_at, files))
                    ev = self.close_file(asked_at)
                act = (lambda files=files: self.begin(asked_at, files)) if begin else (lambda: self.close(asked_at, ev))
                self.assertNotIn("no_step_of_this_run_explains", self.screen)
                with self.says_no():
                    self.assertEqual(act(), "HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR")
                self.assertIn("no_step_of_this_run_explains", self.screen)
                self.assertIn(its, self.screen)
                kept = json.loads(sorted(self.run.glob("guard-doubt-*.json"))[-1].read_text())
                self.assertEqual((kept["kind"], kept["step"], [x["deployment"] for x in kept["the_file_says"]]), ("HAND_DEPLOYMENT", asked_at, [its]))
                self.assertEqual(self.chain()[-1]["status"], "PASS" if begin else "UNKNOWN")
                self.assertIsNone(act())  # every one was asked for: he types the words

    def test_the_rule_comes_before_the_question(self):
        """A deployment nobody knows that is OLDER than the one seen last: refused by the one rule of deployments; no question can let it pass."""
        self.up_to("secret-provision")
        files = self.files("secret-provision")
        its = seven.service(next(x for _, x in files if "services" in x), "seo")["latestDeployment"]
        its.update(id="99999999-9999-4999-8999-999999999999", at="2026-01-01T00:00:00.000000Z")
        self.assertEqual(self.begin("secret-provision", files), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:seo")
        self.assertNotIn("no_step_of_this_run_explains", self.screen)

    def test_while_a_step_is_open_that_does_not_deploy_it(self):
        """By hand, in the middle of owner-limits: that step deploys its owners, and orchestrator is none of them."""
        self.up_to("owner-limits")
        self.assertIsNone(self.begin("owner-limits", self.files("owner-limits")))
        self.production.deploy("orchestrator")
        its = self.production.services["orchestrator"]["latestDeployment"]["id"]
        self.assertIsNone(self.close("owner-limits", self.close_file("owner-limits")))
        for step in seven.o22.STEPS[seven.o22.STEPS.index("owner-limits") + 1:seven.o22.STEPS.index("capacity")]:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            self.assertIsNone(self.close(step, self.close_file(step)), step)
        self.assertIsNone(self.begin("capacity", self.files("capacity")))
        ev = self.close_file("capacity")
        with self.says_no():
            self.assertEqual(self.close("capacity", ev), "HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR")
        named = next(json.loads(x) for x in self.screen.splitlines() if x.startswith('{"no_step_of_this_run_explains'))
        self.assertEqual([x["deployment"] for x in named["no_step_of_this_run_explains_these_deployments"]], [its])

    def test_an_honest_sitting(self):
        self.up_to("capacity")
        self.assertIsNone(self.begin("capacity", self.files("capacity")))
        self.assertIsNone(self.close("capacity", self.close_file("capacity")))
        self.assertNotIn("no_step_of_this_run_explains", self.screen)


class WhatElseIsHere(seven.Base):
    """Item 13a: only a file whose NAME is never the runner's may be deleted; everything else is left where it is."""

    def test_every_kind_of_name(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for names, may in (((".DS_Store",), True), ((".localized",), True), ((".DS_Store", ".localized"), True), ((".DS_Store", "rec-0003 2.json"), False), (("writer-state 2.json",), False), (("notes.txt",), False),
                           ((".tmp-" + "0" * 32,), False)):
            for n in names:
                (self.run / n).write_bytes(b"x")
            for step in ("baseline",):
                got, more = self.more("begin", step)
                said = json.dumps(more)
                with self.subTest(names):
                    self.assertEqual(got, "RUN_DIR_UNEXPECTED_ENTRY")
                    self.assertEqual("Delete exactly this" in said, may, said)
                    self.assertEqual("take nothing away" in said, not may, said)
                    self.assertNotIn("ove it out", said)
                    self.assertEqual([n for n in names if n in said], list(names) if may else [])
            for n in names:
                (self.run / n).unlink()


class EveryTrace(proof.Once):
    """Items 5, 14, 18, 23: run A was given GO for the step; the key store and the record of used evidence are both from before it. Whatever of A still stands below the private root keeps run B out; and a damaged record that
    cannot be the step's own keeps nobody out."""

    def its(self, d, step):
        return next(f for f in sorted(d.glob("rec-*.json")) if json.loads(f.read_text())["step"] == step)

    def traces(self, step):
        root, ext = self.root, self.root.parent / (self.root.name + "-ext")
        ext.mkdir(exist_ok=True)
        self.addCleanup(shutil.rmtree, ext, True)

        def gone(d):
            self.its(d, step).unlink()

        def to(rel):
            def f(d):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                d.rename(root / rel)
            return f

        def named(new):
            def f(d):
                b = self.its(d, step)
                b.rename(b.with_name(new(b.name)))
            return f

        def link(d):
            shutil.move(str(d), str(ext / "run-a"))
            (root / "run-a-link").symlink_to(ext / "run-a")

        def later(d):
            b = self.its(d, step)
            r = json.loads(b.read_text())
            (d / "rec-0040.json").write_text(json.dumps({**r, "seq": 40, "step": proof.STEPS[proof.STEPS.index(step) + 1]}))
            b.unlink()

        def aside(d):
            gone(d)
            shutil.copytree(root / ".gate5-evidence-used", root / "evidence-of-today")

        def finding(kind):
            def f(d):
                gone(d)
                (d / "guard-doubt-0001.json").write_text(json.dumps({"step": step, "kind": kind}))
            return f

        def writer(d):
            gone(d)
            (d / "writer-state.json").write_bytes(b"")
        def ended(status):
            def f(d):
                b = self.its(d, step)
                b.write_text(json.dumps({**json.loads(b.read_text()), "status": status}))
            return f
        cut = lambda d: self.its(d, step).write_bytes(b"{")  # noqa: E731
        early = lambda d: (gone(d), (d / "rec-0001.json").write_bytes(b""), self.damage_all_but_the_step(d, step))  # noqa: E731
        return {"as it is": (lambda d: None, 1), "renamed": (to("zz old"), 1), "below a name of ours": (to("backup/.gate5-stops/run"), 1), "below the record of used evidence": (to(".gate5-evidence-used-old/run"), 1), "a link": (link, 1),
                "a copy's name": (named(lambda n: n.replace(".json", " 2.json")), 1), "another ending": (named(lambda n: n + ".bak"), 1), "capitals": (named(str.upper), 1), "a later step": (later, 1),
                "the evidence set aside": (aside, 1), "the finding of its close": (finding("HAND_DEPLOYMENT"), 1), "cut": (cut, 1), "only its PASS": (ended("PASS"), 1), "only its FAIL": (ended("FAIL"), 1), "the writer's state": (writer, int(step == "secret-provision")),
                "a doubt before its begin": (finding("ASKED"), 0), "every earlier record damaged": (early, 0), "nothing at all": (shutil.rmtree, 0)}

    def damage_all_but_the_step(self, d, step):
        for f in d.glob("rec-*.json"):
            f.write_bytes(b"")

    def test_every_trace(self):
        for step in ONE_TIME:
            for what in self.traces(step):
                self.ready(step)
                first, self.go = self.run, 0
                self.act(step, self.files)
                self.assertEqual(self.go, 1)
                lay, keeps_out = self.traces(step)[what]
                lay(first)
                self.ks.onetime.clear()
                rs.fresh_registry(self.ks, self.root)
                self.run = self.root / "run-b"
                self.run.mkdir(mode=0o700)
                self.history(*proof.STEPS[:proof.STEPS.index(step)])
                self.go, files = 0, self.argv(step)
                got = str(self.act(step, files))
                with self.subTest(step=step, what=what):
                    self.assertEqual(self.go, 1 - keeps_out, got)
                rs.restart(self)


class BeforeWhatCannotBeUndone(proof.Once):
    """Item 49 (rt-counterfeit R27-CF3): three rules that could be taken out unseen. The first (a PASS or a FAIL alone) is a row of EveryTrace."""

    def test_the_repoint_looks_too(self):
        for step in ONE_TIME:
            self.ready("production-branch-repoint")
            there = self.root / "another"
            there.mkdir(mode=0o700)
            (there / "rec-0099.json").write_text(json.dumps({"run_id": "33333333-3333-4333-8333-333333333333", "step": step, "status": "PASS"}))
            with self.subTest(step):
                self.assertEqual(proof.refused(self.call, *self.files), "ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY")
                self.assertIsNone(self.status_of("production-branch-repoint"))
            shutil.rmtree(there)
            rs.restart(self)

    def test_a_signal_at_the_begin_record(self):
        """SIGTERM or Ctrl-C while the record of the begin is written: the record stands, and the writer gets no GO."""
        for sig in (signal.SIGINT, signal.SIGTERM):
            self.ready("secret-provision")
            real, go = sr.Run.append, []

            def append(run, name, status, *a, real=real, sig=sig, **k):
                got = real(run, name, status, *a, **k)
                if (name, status) == ("secret-provision", "UNKNOWN"):
                    os.kill(os.getpid(), sig)
                return got

            def writer(args, timeout, on_ready=None, go=go):
                go.append(on_ready(3))
            with patch.object(sr.Run, "append", append), patch.object(sr, "run_writer_process", writer), contextlib.redirect_stdout(io.StringIO()), self.subTest(sig):
                self.assertIn("Interrupted", str(proof.refused(self.call, *self.files)))
                self.assertEqual((go, self.status_of("secret-provision")), ([], "FAIL"))
            rs.restart(self)


class BetweenLatchAndGo(proof.Once):
    """Item 52: an error that nobody foresaw, at every place of the program that is called between the latch and GO (each pair of calling line and called function, once). Never a GO behind it; and as long as the head has not moved, the step is not used up: the same begin goes on."""

    def walk(self, at, writes):
        """The begin; the call at this place after the latch ends in an error (None: none does). Returns (its refusal or None, the places reached, in their order)."""
        real, reached, self.failed = self.ks.create_onetime, [], False

        def profile(frame, event, arg):
            if frame.f_code.co_qualname == "Command.__exit__":  # the command ends: what it leaves behind, the system takes back with the process
                sys.setprofile(None)
            elif event == "call" and Path(frame.f_code.co_filename).parent == GATE5 and frame.f_code.co_name not in ("g", "__exit__"):  # the release of a lock: this test is one process; a command ends, and the system releases it
                place = (frame.f_back.f_code.co_name, frame.f_back.f_lineno, frame.f_code.co_name)
                reached.append(place)
                if place == at:
                    sys.setprofile(None)
                    self.failed = True
                    raise RuntimeError("nobody foresaw it")

        def create(lid, value):
            real(lid, value)
            sys.setprofile(profile)

        def writer(args, timeout, on_ready=None):
            self.go += bool(on_ready(writes))
            sys.setprofile(None)
            raise proof.Dead
        try:
            with patch.object(self.ks, "create_onetime", create), patch.object(sr, "run_writer_process", writer), contextlib.redirect_stdout(io.StringIO()):
                had = self.go
                try:
                    got = proof.refused(self.call, *self.files)
                except RuntimeError as e:  # in the frame of the command itself: main() says `unexpected`
                    got = str(e)
            got = None if self.go > had else got  # the writer got its GO; what follows is not the question here
            self.go += got is None and self.go == had
        finally:
            sys.setprofile(None)
        return got, list(dict.fromkeys(reached))

    def test_every_call(self):
        for step in ONE_TIME:
            again = self.once(step)
            forms = (0, 3, 65) if step == "secret-provision" else (None,)
            for writes in forms:  # the honest way with every form: nothing fails, and one GO
                again()
                self.go = 0
                got, places = self.walk(None, writes)
                self.assertEqual((got, self.go), (None, 1), (step, writes))
                self.assertLessEqual({"need_the_latch", "append", "read_record", "_commit", *(["still_here", "stop_seen", "ask_the_latch"] if writes is not None else [])}, {n for _, _, n in places})
            seen = {"goes on": 0, "ended": 0}
            for at in places:
                again()
                self.go, heads = 0, dict(self.before["heads"])
                got, _ = self.walk(at, forms[-1])
                if not self.failed:  # reached the first time only (a file this suite keeps parsed)
                    self.assertIsNone(got)
                    continue
                moved = self.ks.heads != heads
                with self.subTest(step=step, at=at):
                    self.assertTrue(got is not None and self.go == 0 or bool(self.begun_record(step)), got)
                    self.assertFalse(step == "secret-provision" and self.go, got)
                    if not moved:
                        seen["goes on"] += 1
                        self.assertEqual((self.go, self.status_of(step), sr.status(self.run)["stopped"]), (0, None, False), got)
                        self.assertEqual((self.walk(None, forms[-1])[0], self.go), (None, 1))
                    else:
                        seen["ended"] += 1
                        given = self.go
                        self.walk(None, forms[-1])
                        self.assertEqual(self.go, given)
            self.assertTrue(all(seen.values()), seen)

    def test_the_directory_changes_during_the_last_look(self):
        """What round 28 broke for a day: the look for a stop takes time, so the place of the run is looked at behind it."""
        for asked in ("ask_the_latch", "stop_seen"):
            self.ready("secret-provision")
            self.go, begun = 0, []

            def swap():
                if self.begun_record("secret-provision") and not begun:
                    begun.append(1)
                    self.run.rename(self.root / "aside")
                    self.run.mkdir(mode=0o700)
            real_latch, real_stop = sr.Run.ask_the_latch, sr.stop_seen

            def latch(run, real=real_latch, asked=asked):
                got = real(run)
                if asked == "ask_the_latch" and "on_ready" in {f.function for f in inspect.stack()[1:4]}:
                    swap()
                return got

            def stop(run, name, where, *a, real=real_stop, asked=asked, **k):
                got = real(run, name, where, *a, **k)
                if asked == "stop_seen" and where == "STOP_SEEN_BEFORE_GO":
                    swap()
                return got
            with patch.object(sr.Run, "ask_the_latch", latch), patch.object(sr, "stop_seen", stop):
                got = self.act("secret-provision", self.files)
            with self.subTest(asked):
                self.assertEqual((begun, self.go), ([1], 0), got)
            shutil.rmtree(self.run)
            (self.root / "aside").rename(self.run)
            rs.restart(self)


class HeldByOne(proof.Once):
    """Items 2, 19 and 22: a step that a run reserved and did not begin; what its own copy, its own directory under another name and a silent key store make of it."""

    def cut_off(self, step):
        self.ready(step)
        self.go = 0

        def refuses(*a):
            raise sr.Refused("KEYSTORE_WRITE_FAILED")

        def writer(args, timeout, on_ready=None):
            on_ready(3)
        with patch.object(self.ks, "set_head", refuses), patch.object(sr, "run_writer_process", writer), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(proof.refused(self.call, *self.files), "KEYSTORE_WRITE_FAILED")
        self.assertEqual(self.reserved()["can_begin_here"], True)

    def reserved(self):
        sr._reset_snapshot()
        return sr.status(self.run)["reserved_for_this_run"]

    def test_a_copy_of_itself(self):
        """The same prepared bytes in a copy say nothing new: status and begin both let it begin. A copy that knows more than the run: both refuse, and it is called a copy."""
        for step in ONE_TIME:
            self.cut_off(step)
            copy_ = self.root / "copy-of-it"
            shutil.copytree(self.run, copy_)
            with self.subTest(step=step, copy="the same"):
                self.assertEqual(self.reserved()["can_begin_here"], True)
                sr.not_begun_elsewhere(sr.open_run(self.run, self.plan)[0], step)
            seq = sr.first_record_of(step)
            m = json.loads((copy_ / "manifest.json").read_text())
            (copy_ / ("rec-%04d.json" % seq)).write_text(json.dumps({"run_id": m["run_id"], "step": step, "status": "UNKNOWN"}))
            with self.subTest(step=step, copy="knows more"):
                self.assertEqual(self.reserved()["can_begin_here"], False)
                with self.assertRaises(sr.Refused) as e:
                    sr.not_begun_elsewhere(sr.open_run(self.run, self.plan)[0], step)
                self.assertIn("a copy of the directory of this very run", json.dumps(e.exception.more))
            (copy_ / ("rec-%04d.json" % seq)).write_bytes(b"")
            with self.subTest(step=step, copy="damaged"):
                self.assertEqual(self.reserved()["can_begin_here"], "NOT_KNOWN")
                self.assertIn("speaks against its begin, or gave no answer", self.reserved()["what_it_means"])
            shutil.rmtree(copy_)
            rs.restart(self)

    def test_its_own_directory_under_another_name(self):
        for step in ONE_TIME:
            self.cut_off(step)
            its = json.loads((self.run / "manifest.json").read_text())["run_id"]
            self.assertEqual(sr.directories_of(its), (self.run.resolve(), True, [], []))
            shutil.copytree(self.run, self.root / "a-copy")
            moved = self.root / "moved"
            self.run.rename(moved)
            with self.subTest(step):
                self.assertEqual(sr.directories_of(its), (moved.resolve(), False, [str((self.root / "a-copy").resolve())], []))
                with self.assertRaises(sr.Refused) as e:
                    sr.need_the_latch(step, its, "33333333-3333-4333-8333-333333333333")
                said = json.dumps(e.exception.more)
                self.assertIn("It is no copy", said)
                self.assertIn(str(moved), said)

                def silent(*a):
                    raise sr.Refused("KEYSTORE_READ_FAILED")
                with patch.object(self.ks, "get_dir", silent), patch.object(self.ks, "get_key", silent):
                    own, _, copies, unknown = sr.directories_of(its)
                self.assertEqual((own, copies, len(unknown)), (None, [], 2))
            moved.rename(self.run)
            shutil.rmtree(self.root / "a-copy")
            rs.restart(self)


for _c in (TheLastLook, EveryTrace, BeforeWhatCannotBeUndone, BetweenLatchAndGo, HeldByOne):  # inherited helpers only: the tests of their bases run in their own modules
    for _n in [n for n in dir(_c) if n.startswith("test") and n not in vars(_c)]:
        setattr(_c, _n, None)

if __name__ == "__main__":
    unittest.main()
