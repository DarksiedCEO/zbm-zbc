"""Round 27: each rule over the whole set it holds for (every one-time step, every service, every run, every place), not over the one row the reporter showed. Synthetic data only."""
import contextlib
import errno
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import evidence_table as E  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round10 as r10  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round22_proof as proof  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402
from table_pins import K  # noqa: E402
from test_gate5_runner2_round26_latch import ITEMS  # noqa: E402

ONE_TIME = ("secret-provision", "compliance-commission")
SEVEN = ("backup-trigger", "compliance", "coordinator", "finance", "legal", "observer", "seo")


def screen_of(e):
    return " ".join([str(e), *[json.dumps(x) for x in sr.credential_plan.screen(str(e), getattr(e, "more", ()), getattr(e, "stands", None))]])


class RightBeforeTheLatch(proof.Once):
    """Items 4 and 34: what changed since the begin was checked is asked again before the latch is taken."""

    def begun(self, before):
        """The begin of the step; before(): what happens at the last moment before the latch. (screen of the refusal or None, whether GO was given)."""
        real, kept = sr.take_onetime, []

        def take(run, name):
            before()
            return real(run, name)

        def writer(args, timeout, on_ready=None):
            self.go += bool(on_ready(3))
            raise sr.Refused("KEYSTORE_READ_FAILED")
        with patch.object(sr, "take_onetime", take), patch.object(sr, "run_writer_process", writer), contextlib.redirect_stdout(io.StringIO()):
            try:
                self.call(*self.files)
                self.go += 1
            except sr.Refused as e:
                kept.append(screen_of(e))
        return kept[0] if kept else None

    def another_record(self, step):
        """Another run's record of the step, there since a moment ago."""
        (self.root / "another").mkdir(mode=0o700)
        (self.root / "another/rec-0009.json").write_text(json.dumps({"run_id": "33333333-3333-4333-8333-333333333333", "step": step, "status": "UNKNOWN"}))

    def test_a_stop_and_the_clock(self):
        late = []
        for step in ONE_TIME:
            again = self.once(step)
            for what in ("nothing", "latch", "file", "time", "another run"):
                again()
                self.go, run_id, held = 0, json.loads((self.run / "manifest.json").read_text())["run_id"], len(getattr(self.ks, "onetime", {}))
                late.clear()
                before = {"nothing": lambda: None, "latch": lambda i=run_id: self.ks.set_stop(i), "file": lambda: (self.run / "STOP").touch(), "time": lambda: late.append(1),
                          "another run": lambda step=step: self.another_record(step)}[what]
                with patch.object(sr, "lost_by_time", lambda run, now=None: "FIRST_DUE_TOO_SOON" if late else None):
                    screen = self.begun(before)
                with self.subTest(step=step, what=what):
                    self.assertEqual((self.go, len(getattr(self.ks, "onetime", {})) - held), (1, 1) if what == "nothing" else (0, 0), screen)
                    if what in ("latch", "file"):
                        self.assertIn("RUN_STOPPED", screen)
                    if what == "another run":
                        self.assertIn("ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY", screen)
                        shutil.rmtree(self.root / "another")
                    if what == "time":
                        self.assertIn("FIRST_DUE_TOO_SOON", screen)
                        self.assertIn("ontact the coordinator", screen)


    def test_a_latch_that_reads_back_empty(self):
        """Rt-mutagen R26-MUT-1: the key store says that it wrote, and the item is not there at the next look. No GO without a latch that was read."""
        for step in ONE_TIME:
            self.ready(step)
            self.go, held = 0, len(getattr(self.ks, "onetime", {}))
            with patch.object(self.ks, "create_onetime", lambda lid, value: None):
                screen = self.begun(lambda: None)
            self.assertEqual((self.go, len(getattr(self.ks, "onetime", {})), self.status_of(step)), (0, held, None), screen)
            self.assertIn("KEYSTORE_READ_FAILED", screen)
            self.assertIn("it may have reserved " + step, screen)

    def test_a_latch_that_was_lost_since_the_load(self):
        """Rt-mutagen (the second look for a lost latch): the run was loaded, and only then the key store lost the latch of a run that had begun the step; its claim is still in the record of used evidence."""
        for step in ONE_TIME:
            self.ready(step)
            self.go, held = 0, len(getattr(self.ks, "onetime", {}))
            screen = self.begun(lambda step=step: sr.claim_evidence(sr.sha(b"another run's evidence"), "33333333-3333-4333-8333-333333333333", step, self.ks))
            self.assertEqual((self.go, len(getattr(self.ks, "onetime", {})), self.status_of(step)), (0, held, None), screen)
            self.assertIn("ONE_TIME_LATCH_LOST:" + step, screen)
            self.assertIn("look on Railway, before anything else", screen)


class WhoMayBeginIt(proof.Once):
    """Items 7, 10, 15 and 20: a step that one run holds and never began. What that run, `stop` and every other run are told."""

    def cut_off(self, step):
        """The begin that took the latch and no more."""
        def refuses(*a):
            raise sr.Refused("KEYSTORE_WRITE_FAILED")

        def writer(args, timeout, on_ready=None):
            on_ready(3)
        with patch.object(self.ks, "set_head", refuses), patch.object(sr, "run_writer_process", writer), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(proof.refused(self.call, *self.files), "KEYSTORE_WRITE_FAILED")

    def another(self, step, n):
        """What another run is told that begins the same step."""
        first, self.run = self.run, self.root / ("run-b-%s-%d" % (step, n))
        self.run.mkdir(mode=0o700)
        try:
            self.history(*proof.STEPS[:proof.STEPS.index(step)])
            files = self.argv(step)
            with self.assertRaises(sr.Refused) as e, contextlib.redirect_stdout(io.StringIO()):
                self.call(*files)
        finally:
            shutil.rmtree(self.run)
            self.run = first
        self.assertEqual(str(e.exception), "ONE_TIME_STEP_ALREADY_STARTED")
        return next(x for x in e.exception.more if "held_by_run" in x)

    def test_what_each_is_told(self):
        n = itertools.count()
        for step in ONE_TIME:
            for state in ("open", "late", "stopped"):
                self.ready(step)
                self.cut_off(step)
                copy = self.root / "a-copy"
                shutil.copytree(self.run, copy)
                its = json.loads((self.run / "manifest.json").read_text())["run_id"]
                patches = patch.object(sr, "lost_by_time", lambda run, now=None, its=its: "FIRST_DUE_IN_PAST" if run.m["run_id"] == its else None) if state == "late" else contextlib.nullcontext()
                out = io.StringIO()
                if state == "stopped":
                    with patch.object(sr, "confirm", lambda p: None), contextlib.redirect_stdout(out):
                        self.assertEqual(sr.main(["stop", "--run", str(self.run)]), 0)
                with patches:
                    own = self.status()[1]
                    # only the other run's look at this one is under test: its own begin is not late
                    with patch.object(sr, "step_in_time", lambda *a: None):
                        told = self.another(step, next(n))
                held = own["reserved_for_this_run"]
                with self.subTest(step=step, state=state):
                    self.assertEqual((held["steps"], held["can_begin_here"]), ([step], state == "open"))
                    self.assertEqual(told["its_directory"], str(self.run))  # not the copy, whose name comes first
                    self.assertEqual(told["copies_of_it"], [str(copy)])
                    self.assertIn(held["what_it_means"], told["how"])
                    self.assertEqual("So begin it there" in told["how"], state == "open")
                    if state != "open":
                        for text in (held["what_it_means"], told["how"], *([out.getvalue()] if state == "stopped" else [])):
                            self.assertIn("the step can never begin here, and no other run can begin it either", text)
                            self.assertIn("contact the coordinator", text)
                shutil.rmtree(copy)

    def test_only_a_copy_is_left(self):
        for step in ONE_TIME:
            self.ready(step)
            self.cut_off(step)
            copy = self.root / "a-copy"
            shutil.copytree(self.run, copy)
            with tempfile.TemporaryDirectory() as away:
                self.run.rename(Path(away) / "run")
                self.run.mkdir(mode=0o700)  # an empty one at its place
                own, _, others, _ = sr.directories_of(json.loads((copy / "manifest.json").read_text())["run_id"])
                self.assertEqual((own, others), (None, [str(copy)]))
                self.run.rmdir()
                (Path(away) / "run").rename(self.run)
            shutil.rmtree(copy)


class WhatNow(seven.Base):
    """Item 6: one answer to what may be done next, at every step that can be open when the run can no longer be completed."""

    def test_every_open_step(self):
        steps = o22.STEPS[o22.STEPS.index("closed-configuration") + 1:o22.STEPS.index("schedule-activation")]
        self.assertGreater(len(steps), 10)
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in o22.STEPS[:o22.STEPS.index("schedule-activation")]:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step in steps and step != "secret-provision":
                st = sr.status(self.run)
                self.assertTrue(st["open_step"]["actions"], step)
                self.assertNotIn("too_late", st, step)
                late = sr.first_due_ahead
                with patch.object(sr, "first_due_ahead", side_effect=sr.Refused("FIRST_DUE_IN_PAST:x")):
                    st = sr.status(self.run)
                self.assertIs(sr.first_due_ahead, late)
                with self.subTest(step=step):
                    self.assertEqual(st["open_step"]["actions"], [])
                    self.assertIn("do none of the actions", st["open_step"]["next"])
                    self.assertIn(st["too_late"]["how"], st["open_step"]["next"])
                    self.assertEqual((st["open_step"]["step"], st["too_late"]["step"]), (step, step))
            if step not in ("decisions", "secret-provision"):
                self.assertIsNone(self.close(step, self.close_file(step)), step)

    def test_an_old_baseline_before_the_repoint(self):
        """R26-INQ-14: with `decisions` next, status said nothing and begin let him type every fingerprint."""
        self.up_to("decisions")
        self.production.wait(hours=4)
        self.assertEqual(sr.status(self.run)["too_late"]["code"], sr.BASELINE_TOO_OLD)
        self.assertEqual(self.begin("decisions", self.files("decisions")), sr.BASELINE_TOO_OLD)


class TypedTimes(seven.Base):
    """Item 18: whichever service a time was typed for, and whichever service's deployment it is the time of."""

    def test_every_pair(self):
        for step, services in (("closed-configuration", SEVEN), ("routing", None)):
            rs.restart(self)
            self.up_to(step)
            self.assertIsNone(self.begin(step, self.files(step)))
            ev = self.close_file(step)
            staged = sorted(ev["staged_services"])
            self.assertTrue(services is None or staged == sorted(services))
            made = {n: at for role, n, _, at in sr.shown_ids_of(K.sitting_runner.BY_NAME[step]["evidence"], ev) if role == "deployment"}
            own = {n: ev["committed_at"] for n in staged} if type(ev["committed_at"]) is str else dict(ev["committed_at"])
            pairs = 0
            for typed_for, deployed in itertools.product(staged, sorted(made)):
                if sr.canonical_instant(made[deployed]) <= sr.canonical_instant(own[typed_for]):
                    continue  # it was made before this commit: the file refuses it for that
                pairs += 1
                got = self.close(step, {**ev, "committed_at": {**own, typed_for: made[deployed]}})
                with self.subTest(step=step, typed_for=typed_for, deployed=deployed):
                    self.assertRegex(got or "", "^COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:")
            self.assertGreaterEqual(pairs, len(staged) ** 2 // 2)
            self.assertIsNone(self.close(step, ev))


class AtCapacity(unittest.TestCase):
    """Item 18 at the end: the deployment the time was copied from can be gone from the export by then; the run was shown it."""

    def test_every_service_that_the_run_was_shown(self):
        at = "2026-12-28T18:%02d:00.412000Z"
        names = ("orchestrator", "detection", "seo")
        ev = {"services": [{"service": {"name": n}, "latestDeployment": {"at": at % (50 + i)}} for i, n in enumerate(names)]}
        for typed_for, copied_from in itertools.product(names, names):
            for typed in (at % names.index(copied_from), (at % names.index(copied_from))[:19] + "Z", at % 40):
                ids = {"deployment": {n: ["00000000-0000-4000-8000-00000000000%d" % i, at % i] for i, n in enumerate(names)}}
                chain = [{"step": "routing", "status": "UNKNOWN", "at": at % 30, "facts": {"ids": ids}},
                         {"step": "routing", "status": "PASS", "at": at % 45, "facts": {"committed_at": typed, "committed_at_by_service": {typed_for: typed}}}]
                got = sr.begin_if_copied(ev, types.SimpleNamespace(m=None, chain=chain), "routing", typed_for)
                self.assertEqual(got is not None, typed != at % 40, (typed_for, copied_from, typed))


class HowItMustLook(unittest.TestCase):
    """Item 19: every service at every place of the run."""

    def test_every_service_at_every_place(self):
        def at(step, kind="sitting"):
            return types.SimpleNamespace(m={"kind": kind}, chain=[{"step": step}])
        for step, ends in (("baseline", True), ("closed-configuration", True), ("secret-commit", True), ("compliance-commission", True), ("owner-activation:legal", True), ("owner-activation:compliance", False),
                           ("capacity", False)):
            for name in (*SEVEN, "ledger", "client-portal"):
                said = sr.as_it_must_look((name, "legal"), at(step))
                with self.subTest(step=step, name=name):
                    self.assertEqual("ended at config.load" in said, name == "compliance" and ends)
                    self.assertRegex(said, "legal[a-z, -]* run|legal runs")
                    if name != "compliance":
                        self.assertIn(name, said)
        self.assertNotIn("config.load", sr.as_it_must_look(("compliance", "legal"), at("baseline", "admission")))


class NothingAtThePath(proof.Once):
    """Item 21: nothing is there and the key store is silent: every command says both."""

    def test_every_command(self):
        self.ready(ONE_TIME[0])
        gone = str(self.root / "gone")

        def silent(*a):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        for argv in (["stop", "--run", gone], ["status", "--run", gone], ["init", "--run", gone, "--plan", str(self.plan)], ["begin", "baseline", "--run", gone, "--plan", str(self.plan)],
                     ["close", "baseline", "--result", "PASS", "--run", gone, "--plan", str(self.plan)]):
            for answers in (True, False):
                with patch.object(self.ks, "get_dir", self.ks.get_dir if answers else silent), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(sr.Refused) as e:
                    sr.main(argv)
                text = screen_of(e.exception)
                with self.subTest(command=argv[0], answers=answers):
                    self.assertEqual("the keychain gave no answer" in text, not answers, text)
                    self.assertEqual("letter by letter" in text, answers)


class OwnFiles(proof.Once):
    """Item 22: whatever file of the runner is given as evidence, nobody is told to delete it."""

    def test_each_of_them(self):
        self.ready(ONE_TIME[0])
        self.go = 0
        self.act(None, self.files)
        with patch.object(sr, "confirm", lambda p: None), contextlib.redirect_stdout(io.StringIO()):
            sr.main(["stop", "--run", str(self.run)])
        marks = [*(self.root / sr.STOP_MARKERS).iterdir()]
        files = [self.plan, self.run / "manifest.json", self.run / "STOP", *sorted(self.run.glob("rec-*.json")), *sr.registry_dir().iterdir(), *marks]
        self.assertGreater(len(files), 8)
        self.assertTrue(marks)
        for f in files:
            with self.subTest(file=f.parent.name + "/" + f.name[:12]), self.assertRaises(sr.Refused) as e:
                sr.load_evidence(str(f))
            self.assertEqual(str(e.exception), "THIS_IS_A_FILE_OF_THE_RUNNER")
            self.assertIn("do not delete or change it", screen_of(e.exception))


class SittingOne(r11.Admission):
    """Item 27: a stop of sitting 1 that only the key store took, at every call of the key store of every command of an admission run."""

    def swept(self, prepare, act):
        """At each call: the command refuses, or the stop came after its last look for a stop."""
        prepare = rs.once_made(self, prepare, lambda: [self.d, self.run])
        at, looks, held = 0, None, 0
        while looks is None or at < looks:
            prepare()
            first = json.loads((self.run / "manifest.json").read_text())["run_id"]
            at, names, asked = at + 1, [], []

            def step(name, real, at=at, names=names, asked=asked, first=first):
                def call(*a, **k):
                    names.append(name)
                    if len(names) == at:
                        self.ks.set_stop(first)
                    if name == "get_stop" and a[0] == first:
                        asked.append(len(names))
                    return real(*a, **k)
                return call
            with patch.multiple(self.ks, **{n: step(n, getattr(self.ks, n)) for n in ITEMS}), contextlib.redirect_stdout(io.StringIO()):
                refusal = proof.refused(act)
            looks = len(names)
            if at > looks:
                self.assertIsNone(refusal)
                break
            with self.subTest(at=at, of=looks):
                self.assertEqual(refusal is None, at > asked[-1], (refusal, asked, names[at - 1:]))
            held += refusal is not None
        self.assertGreater(held, 10)
        self.assertEqual(asked[-1], looks)  # the last thing a command does before it speaks

    def test_every_moment(self):
        def capacity():
            return self.ev({"measured_at": rs.captured_at(), "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}})
        files = {"baseline": lambda: self.ev({**self.post, "captured_at": r11.at(0)}), "capacity": capacity, "admission": lambda: self.ev(r10.att("admission", self.d))}

        def anew(step, begun):
            def prepare():
                self.bound(upto=step)
                if begun:
                    self.adm(self.d, self.adm_plan, "begin", step)
            return prepare

        def not_yet():
            self.adm_plan, self.post = self.admission_plan(self.complete_sitting1())
            self.d = self.adm_dir()
        with contextlib.redirect_stdout(io.StringIO()):
            self.swept(not_yet, lambda: self.init_adm(self.adm_plan, self.d, self.run))
        for step, file in files.items():
            for begun in (False, True):
                rs.restart(self)
                with contextlib.redirect_stdout(io.StringIO()), self.subTest(step=step, close=begun):
                    self.swept(anew(step, begun), (lambda step=step, file=file: self.adm(self.d, self.adm_plan, "close", step, "--result", "PASS", "--evidence", file())) if begun else
                               (lambda step=step: self.adm(self.d, self.adm_plan, "begin", step)))

    def test_a_stop_at_the_record_and_silence_after_it(self):
        """The look right after the record is no luxury: at the last one the key store may be silent."""
        self.bound(upto="capacity")
        first, head = json.loads((self.run / "manifest.json").read_text())["run_id"], self.ks.set_head

        def set_head(run_id, value):
            head(run_id, value)
            if ":UNKNOWN" in value:
                self.ks.set_stop(first)

        def silent(command, run):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        with patch.object(self.ks, "set_head", set_head), patch.object(sr.Command, "look_at_sitting1", silent), contextlib.redirect_stdout(io.StringIO()):
            self.assertRegex(proof.refused(self.adm, self.d, self.adm_plan, "begin", "capacity"), "^SITTING1_STOPPED")
        self.assertEqual((sr.status(self.d)["stopped"], sr.record(self.d, "capacity")["status"]), (True, "FAIL"))

    def test_its_doubts_when_another_directory_stands_there(self):
        """Item 29."""
        self.bound()
        away = self.run.with_name("away")
        self.run.rename(away)
        for there in (None, "empty", "copy"):
            if there == "empty":
                self.run.mkdir(mode=0o700)
            elif there == "copy":
                self.run.rmdir()
                shutil.copytree(away, self.run)
            with self.subTest(there=there):
                self.assertRegex(json.dumps(sr.status(self.d)["guard_doubts"]), "not_read.*UNREADABLE")
        shutil.rmtree(self.run)
        away.rename(self.run)
        self.assertNotIn("guard_doubts", sr.status(self.d))


class FullDisk(proof.Once):
    """Item 31: the record that cannot be written because the disk is full: the disk is named, by the stop of a person and by the one the runner decides."""

    def test_the_sentence(self):
        for step in ONE_TIME[:1]:
            self.ready(step)
        real = sr.link

        def link(a, b):
            if "rec-" in str(b):
                raise OSError(errno.ENOSPC, "x")
            return real(a, b)
        with patch.object(sr, "link", link), patch.object(sr, "confirm", lambda p: None), patch.object(sr, "retry_wait", lambda s: True), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(sr.Refused) as e:
            sr.main(["stop", "--run", str(self.run)])
        text = screen_of(e.exception)
        self.assertIn("_RECORD_UNWRITTEN:OSError", text)
        self.assertIn("Make room on this Mac", text)
        self.assertIn("the stop holds already", text)
        self.assertIs(self.status()[1]["stopped"], True)


class WindowGone(proof.Once):
    """Rt-mutagen R26-MUT-10: the window is gone after the typed phrase of a stop whose records cannot be written. The stop holds, so the exit status is 3 and not 2 ("stopped nothing")."""

    def test_after_the_phrase(self):
        for gone in ("manifest.json", "rec-0001.json"):
            self.ready(ONE_TIME[0])
            (self.run / gone).unlink()
            typed, show = [], sr.show

            def shows(text, typed=typed, show=show):
                if typed:
                    raise sr.Refused("CANNOT_PRINT:BrokenPipeError")
                show(text)
            with patch.object(sr, "show", shows), patch.object(sr, "confirm", typed.append), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(sr.Refused) as e:
                sr.main(["stop", "--run", str(self.run)])
            with self.subTest(gone=gone):
                self.assertEqual(len(typed), 1)
                self.assertTrue(str(e.exception).startswith("CANNOT_PRINT"), str(e.exception))
                self.assertEqual(e.exception.exit, 3)
                self.assertTrue(rs.stop_marker(self.root, self.run).exists() or self.ks.get_stop(json.loads((self.run / "manifest.json").read_text())["run_id"]) == "STOP")


class KeyGone(proof.Once):
    """Item 16: proven absent is not "no answer"."""

    def test_after_a_reset_of_the_keychain(self):
        self.ready(ONE_TIME[0])
        with patch.object(sr, "confirm", lambda p: None), contextlib.redirect_stdout(io.StringIO()):
            sr.main(["stop", "--run", str(self.run)])
        self.assertIn("the typed `stop`", self.status()[1]["stopped_because"])
        items = self.items()
        rid = json.loads((self.run / "manifest.json").read_text())["run_id"]
        self.ks.keys.pop(rid)
        said = self.status()[1]["stopped_because"]
        self.assertIn("the key of this run is not in the keychain any more", said)
        self.assertNotIn("again", said.replace("Asking again changes nothing", ""))
        self.put_items(items)

        def silent(*a):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        with patch.object(self.ks, "get_key", silent):
            self.assertIn("Give `status` again", self.status()[1]["stopped_because"])


class Loading(unittest.TestCase):
    """Item 13: the program itself, in a directory of its own, while it loads. INQ-13: a wrong launch has its line too."""

    def run_it(self, change, flags=("-I", "-B", "-P")):
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(GATE5, Path(d) / "deploy/gate5", ignore=shutil.ignore_patterns("__pycache__"))
            change(Path(d) / "deploy/gate5")
            r = subprocess.run([sys.executable, *flags, str(Path(d) / "deploy/gate5/sitting_runner.py"), "status", "--run", "/x"], capture_output=True, text=True, timeout=60, env={"HOME": d, "PATH": os.environ["PATH"]})
        lines = r.stderr.splitlines()
        self.assertNotIn("Traceback", r.stderr)
        return r.returncode, json.loads(lines[-2])["how"], lines[-1]

    def test_each_file_missing_or_interrupted(self):
        for name in ("credential_plan", "phase_templates", "freeze_plan", "capacity_report", "provision_operator"):
            rc, how, last = self.run_it(lambda d, name=name: (d / (name + ".py")).unlink())
            self.assertEqual((rc, last), (2, "SITTING_REFUSED: CODE_FILE_MISSING:" + name))
            self.assertIn("is not there", how)
            rc, how, last = self.run_it(lambda d, name=name: (d / (name + ".py")).write_text("raise KeyboardInterrupt\n"))
            self.assertEqual((rc, last), (2, "SITTING_REFUSED: INTERRUPTED_WHILE_THE_PROGRAM_LOADED"))
            self.assertIn("give the same command again", how)
            rc, how, last = self.run_it(lambda d, name=name: (d / (name + ".py")).write_text("(\n"))
            self.assertIn("not as it was reviewed", how)

    def test_a_wrong_launch(self):
        rc, how, last = self.run_it(lambda d: None, flags=("-B",))
        self.assertEqual(rc, 2)
        self.assertIn("LAUNCH_NOT_ISOLATED", last)
        self.assertIn("nothing was done", how)


class Descriptors(unittest.TestCase):
    """Item 35: every descriptor of the writer's two pipes is closed once, however the writer ends."""

    WRITER = "import os,sys\na=sys.argv\nw=int(a[a.index('--ready-fd')+1])\nif a[1]=='dies': sys.exit(3)\nos.write(w,b'READY 1\\n')\nos.read(int(a[a.index('--go-fd')+1]),9)\nsys.exit(0)\n"

    def test_once_each(self):
        for how in ("ends", "dies", "refused"):
            opened, closed, pipe, close = [], [], os.pipe, os.close

            def pipes(opened=opened, pipe=pipe):
                opened.extend(pipe())
                return opened[-2:]

            def closes(fd, closed=closed, close=close):
                closed.append(fd)
                close(fd)  # a number that is not open raises
            with tempfile.TemporaryDirectory() as d, patch.object(sr.os, "pipe", pipes), patch.object(sr.os, "close", closes), contextlib.suppress(sr.Refused):
                with patch.object(sr.subprocess, "Popen", self.popen(pipe, close)):
                    sr.run_writer_process([sys.executable, "-I", "-c", self.WRITER, how, "--state", str(Path(d).resolve() / "s")], timeout=20, on_ready=lambda n, how=how: how != "refused", write_seconds=lambda n: 20)
            self.assertEqual(sorted(x for x in closed if x in opened[:4]), sorted(opened[:4]), how)

    @staticmethod
    def popen(pipe, close):
        """The real Popen, with the real pipe and close for its own use."""
        real = subprocess.Popen

        def start(*a, **k):
            with patch.object(os, "pipe", pipe), patch.object(os, "close", close):
                return real(*a, **k)
        return start


class Copies(unittest.TestCase):
    """Coordinator, 2026-12-25: the copy after every step. The reminder, the order in the checklist and the page name each other."""
    DOCS = TESTS.parents[1] / "docs/deploy"

    def test_the_command_as_it_stands(self):
        """Round 28 (rt-counterfeit R27-CF5): run here as the checklist has it (on a Mac: dry run). A damaged copy, a run directory typed with a "/", one without used evidence, and a disk that does not take it all."""
        text = (self.DOCS / "gate5-sitting-checklist.md").read_text()
        order = text[text.index('  R="$(cd '):].split("```")[0].replace("<step>", "baseline")
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        used, run, copies = home / ".codex/private/.gate5-evidence-used", home / ".codex/private/run", home / "disk"
        run.mkdir(parents=True)
        for n in ("manifest.json", "rec-0001.json"):
            (run / n).write_bytes(b"x" * 9000)
        bad = home / "bin"
        bad.mkdir()
        (bad / "cp").write_text('#!/bin/sh\n/bin/cp "$@"\nfor f in "$COPIES"/*/run/manifest.json; do echo cut > "$f"; done\nexit 0\n')  # it says that all went well
        (bad / "cp").chmod(0o755)
        for slash, evidence, path, good in (("", True, "", True), ("/", True, "", True), ("//", True, "", True), ("/.", True, "", True), ("", False, "", True), ("", True, str(bad) + ":", False)):
            shutil.rmtree(copies, True)
            shutil.rmtree(used, True)
            if evidence:
                used.mkdir()
                (used / ("a" * 64)).write_text("{}")
            got = subprocess.run(["bash", "-c", order], env={"HOME": str(home), "RUN": str(run) + slash, "COPIES": str(copies), "PATH": path + os.environ["PATH"]}, capture_output=True, text=True, timeout=30)
            with self.subTest(slash=slash, evidence=evidence, good=good):
                self.assertEqual(got.stdout.splitlines()[-1], "COPY IS GOOD" if good else "NO GOOD COPY", got)
                self.assertEqual(sorted(p.name for p in next(copies.iterdir()).iterdir()), [".gate5-evidence-used", "run"] if evidence else ["run"])

    def test_they_name_each_other(self):
        text = (self.DOCS / "gate5-sitting-checklist.md").read_text()
        self.assertIn("The copy after every step", sr.COPY_NOW)
        order = text[text.index("**The copy after every step**"):][:1800]
        self.assertIn('cp -Rp "$R" "$C"/', order)
        self.assertIn("must NOT be below `~/.codex/private`", order)
        for where in (order, sr.NOTHING_BACK, sr.reservation_says(True, None)):
            self.assertIn("docs/deploy/gate5-coordinator-page.md", where)
        page = (self.DOCS / "gate5-coordinator-page.md").read_text()
        self.assertIn("The copy after every step", page)
        for word in ("ONE_TIME_LATCH_LOST", "KEYSTORE_ITEM_MISSING", "EVIDENCE_REGISTRY_", "RUN_DIR_NOT_BOUND_TO_MANIFEST", "reserved_for_this_run", "too_late", "WRITER_STATE_"):
            self.assertIn(word, page)

    def test_the_command(self):
        """As it stands in the checklist, in a real shell, with a home and a disk of its own; also where no evidence was used yet."""
        text = (self.DOCS / "gate5-sitting-checklist.md").read_text()
        line = text[text.index('  R="$(cd '):].split("```")[0].replace("<step>", "merge")
        for used in (True, False):
            with tempfile.TemporaryDirectory() as home:
                private, run = Path(home) / ".codex/private", Path(home) / ".codex/private/run 1"
                run.mkdir(parents=True)
                (run / "rec-0001.json").write_text("{}")
                if used:
                    (private / ".gate5-evidence-used").mkdir()
                    (private / ".gate5-evidence-used/x").write_text("y")
                r = subprocess.run(["bash", "-c", line], env={"HOME": home, "PATH": os.environ["PATH"], "RUN": str(run), "COPIES": home + "/disk 2"}, capture_output=True, text=True, timeout=30)
                self.assertEqual((r.stdout, r.stderr), ("COPY IS GOOD\n", ""))
                copy, = (Path(home) / "disk 2").iterdir()
                self.assertRegex(copy.name, r"^[0-9]{8}-[0-9]{6}-merge$")
                self.assertEqual(sorted(str(p.relative_to(copy)) for p in copy.rglob("*") if p.is_file()), [*([".gate5-evidence-used/x"] if used else []), "run 1/rec-0001.json"])


class Example(unittest.TestCase):
    def test_the_keys_of_capacity(self):
        for kind, name in (("sitting", "capacity.close.json"), ("admission", "admission.capacity.close.json")):
            self.assertEqual(sorted(json.loads((E.EXAMPLES / name).read_text())), sorted(sr.CAPACITY_CLOSE[kind]))
            said = " ".join(sr.begin_screen("capacity", kind, "x", None)["actions"])
            for key in sr.CAPACITY_CLOSE[kind]:
                self.assertIn(key, said)
        self.assertRegex(said, re.compile("exactly measured_at and stores"))


for _c in (RightBeforeTheLatch, WhoMayBeginIt, WhatNow, TypedTimes, NothingAtThePath, OwnFiles, SittingOne, FullDisk, WindowGone, KeyGone):  # not the tests of the classes they are made from
    for _n in [n for n in dir(_c) if n.startswith("test") and n not in vars(_c)]:
        setattr(_c, _n, None)
del _c, _n

if __name__ == "__main__":
    unittest.main()
