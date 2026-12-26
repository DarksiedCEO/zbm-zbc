"""Round 26, the single findings: LAB-1 (two ids exchanged in a readback), LAB-4 (sitting 1 in other letters), REV-3 (one export for two runs), GREMLIN-2 (a file of the runner given as evidence), GREMLIN-4 (a mistyped
directory, another encoding), INQ-6 (capacity_report reads what the runner reads), INQ-9 (a baseline that is too old), BLACKOUT-4, 7 (a program file that gives no answer). Synthetic data only."""
import contextlib
import copy
import errno
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

c = sr.credential_plan


def refusal(f, *a, **k):
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            f(*a, **k)
    except sr.Refused as e:
        return str(e), " ".join(json.dumps(x) for x in c.screen(str(e), e.more, getattr(e, "stands", None)))
    return None, ""


class Files(r4.Base):
    def test_a_file_of_the_runner_given_as_evidence(self):
        self.history("baseline", "decisions", "production-branch-repoint")
        self.call("begin", "merge")
        for path in (self.plan, self.run / "manifest.json", self.run / "rec-0001.json"):
            code, screen = refusal(self.call, "close", "merge", "--result", "PASS", "--evidence", str(path))
            self.assertEqual(code, "THIS_IS_A_FILE_OF_THE_RUNNER", path.name)
            self.assertIn("do not delete or change it", screen)
            self.assertNotIn("delete the old file", screen)

    def test_nothing_is_at_the_path(self):
        self.history("baseline")
        typo = Path(str(self.run) + "x")
        for command in (["stop"], ["status"], ["begin", "decisions", "--plan", str(self.plan)]):
            code, screen = refusal(sr.main, [*command, "--run", str(typo)])
            self.assertEqual(code, "RUN_DIR_MODE_0700")
            self.assertIn("there is nothing at this path", screen)
            self.assertIn('"runs_beside_it": ["\\"%s\\"' % self.run.name, screen)
        typo.mkdir(mode=0o700)
        code, screen = refusal(sr.main, ["stop", "--run", str(typo)])
        self.assertEqual(code, "RUN_NOT_INITIALISED")
        self.assertIn('"runs_beside_it": ["\\"%s\\"' % self.run.name, screen)
        self.assertNotIn("Give init first", screen)

    def test_another_encoding(self):
        self.history("baseline", "decisions", "production-branch-repoint")
        self.call("begin", "merge")
        f = self.root / "x.json"
        f.write_bytes(json.dumps({"x": "read \u2013 today"}, ensure_ascii=False).encode("cp1252"))
        code, screen = refusal(self.call, "close", "merge", "--result", "PASS", "--evidence", str(f))
        self.assertEqual(code, "EVIDENCE_NOT_UTF8")
        self.assertIn("save it as plain UTF-8 text", screen)

    def test_what_was_read_in_a_log_makes_no_other_export(self):
        a = {"services": [{"service": {"name": "compliance"}, "latestDeployment": {"id": "x", "status": "FAILED"}}], "captured_at": "2026-12-28T10:00:00Z"}
        b = copy.deepcopy(a)
        b["services"][0]["latestDeployment"]["log_ends_at"] = "config.load"
        self.assertEqual(sr.evidence_identity(a), sr.evidence_identity(b))
        b["services"][0]["latestDeployment"]["status"] = "CRASHED"
        self.assertNotEqual(sr.evidence_identity(a), sr.evidence_identity(b))

    def test_a_marker_that_gives_no_answer(self):
        self.history("baseline")
        with sr.RegistryLock():
            sr.claim_held("f" * 64, "1" * 32, "merge", self.ks)
        real = os.open

        def no(p, *a, **k):
            if ".gate5-evidence-used/" in str(p):
                raise OSError(errno.EIO, "x")
            return real(p, *a, **k)
        with patch.object(os, "open", no):
            code, screen = refusal(self.call, "begin", "decisions")
        self.assertTrue(code.startswith("EVIDENCE_REGISTRY_UNREADABLE"), code)
        self.assertNotIn("Check the path you typed", screen)


class TwoRows(seven.Base):
    def exchanged(self):
        self.up_to("routing")
        self.assertIsNone(self.begin("routing", self.files("routing")))
        good = self.close_file("routing")
        ev = copy.deepcopy(good)
        a, b = ev["services"]["detection"], ev["services"]["orchestrator"]
        for k in ("deployment_id", "deployment_created_at"):
            a[k], b[k] = b[k], a[k]
        return good, ev

    def test_two_ids_exchanged_in_a_readback(self):
        """The readback of routing had detection and orchestrator exchanged. Round 30: the export of the same close says so, and the right file passes; until then it was found at the end of the sitting."""
        good, ev = self.exchanged()
        self.assertEqual(self.close("routing", ev), "THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT:detection")
        self.assertIn("make both files new", c.how_of("THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT:detection"))
        self.assertIsNone(self.close("routing", good))

    def test_should_such_a_record_stand_all_the_same(self):
        """The next export names both ways, and the second one is followed to its end."""
        _, ev = self.exchanged()
        real = sr.with_its_evidence

        def unasked(*a):
            run = real(*a)
            run.rows = []
            return run
        with patch.object(sr, "both", lambda facts, of_the_export: facts), patch.object(sr, "with_its_evidence", unasked):
            self.assertIsNone(self.close("routing", ev))
        self.assertIsNone(self.begin("owner-limits", self.files("owner-limits")))
        got = self.close("owner-limits", self.close_file("owner-limits"))
        self.assertTrue(got.startswith("READBACK_ID_OF_OTHER_SERVICE:"), got)
        how = self.told[0]["how"]
        self.assertEqual(self.told[0]["recorded_by"], "routing")
        self.assertIn("Deploy detection and orchestrator once more" if got.split(":")[1] == "detection" else "Deploy orchestrator and detection once more", how)
        for n in ("detection", "orchestrator"):
            self.production.deploy(n)
        self.assertIsNone(self.close("owner-limits", self.close_file("owner-limits", again=True)))


class Clock(unittest.TestCase):
    def test_the_sentence_of_a_baseline_that_is_too_old(self):
        how = c.how_of(sr.BASELINE_TOO_OLD)
        self.assertIn("a run takes only one", how)
        self.assertNotIn("Correct that first", how)

    def test_the_repoint(self):
        now = sr.dt.datetime(2026, 12, 28, 12, 0, tzinfo=sr.dt.timezone.utc)
        for minutes, ok in ((209, True), (211, False)):
            with patch.object(sr, "last_full_comparison", lambda run, m=minutes: now - sr.dt.timedelta(minutes=m)):
                self.assertIs(sr.baseline_young_enough(None, now), ok)


class TooOld(seven.Base):
    def test_status_says_it(self):
        self.up_to("production-branch-repoint")
        self.assertNotIn("too_late", sr.status(self.run))
        self.production.wait(hours=4)
        sr._reset_snapshot()
        self.assertEqual(sr.status(self.run)["too_late"]["code"], "NOT_READY:production-branch-repoint:BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD")


class SittingOne(unittest.TestCase):
    def test_other_letters(self):
        """The same directory in other letters (a Mac takes both): what stands in the way is said."""
        given = {"binding": {"run_dir": "/p/Run", "run_id": "i"}, "end_state": {}}
        for planned, words in (({**given, "binding": {**given["binding"], "run_dir": "/p/run"}}, "written in another way"), ({**given, "end_state": {"x": 1}}, None)):
            frozen = {"kind": "admission", "sitting1": planned}
            with tempfile.TemporaryDirectory() as d, patch.multiple(sr, open_run=lambda *a, **k: (None, frozen, "s", {}), plan_pinned=lambda f: None, sitting1_for_plan=lambda *a: given, plan_target=lambda f: {},
                                                                    Command=lambda d, n: contextlib.nullcontext([])):
                code, screen = refusal(sr.init, Path(d), "plan", "/p/Run")
            self.assertEqual((code, "written in another way" in screen), ("SITTING1_NOT_THE_PLANS", words is not None))


class Programs(unittest.TestCase):
    def run_it(self, name, *argv, spoil=None):
        """The program beside copies of its files; spoil: the file that cannot be read (a folder stands in its place)."""
        with tempfile.TemporaryDirectory() as d:
            for f in GATE5.glob("*.py"):
                if f.name != spoil:
                    (Path(d) / f.name).write_bytes(f.read_bytes())
            if spoil:
                (Path(d) / spoil).mkdir()
            return subprocess.run([sys.executable, "-I", "-B", "-P", str(Path(d) / name), *argv], capture_output=True, text=True, check=False, env={"HOME": d, "PATH": "/usr/bin:/bin"})

    def test_no_traceback_without_the_sentences(self):
        for name, argv in (("capacity_report.py", ["x"]), ("converged_values_readback.py", ["--plan", "x", "--out", "y"])):
            p = self.run_it(name, *argv, spoil="credential_plan.py")
            self.assertEqual((p.returncode, "Traceback" in p.stderr + p.stdout), (2, False), name)
            self.assertIn("give the same command again", p.stderr + p.stdout)

    def test_the_runner_without_one_of_its_files(self):
        p = self.run_it("sitting_runner.py", "status", "--run", "/x", spoil="freeze_plan.py")
        self.assertEqual((p.returncode, "Traceback" in p.stderr), (2, False))
        self.assertIn('{"how": ', p.stderr)

    def test_capacity_report_reads_what_the_runner_reads(self):
        good = {"measured_at": "2026-12-28T10:00:00Z"}
        with tempfile.TemporaryDirectory() as d:
            f, link = Path(d) / "m.json", Path(d) / "link.json"
            link.symlink_to(f)
            for data, path in ((json.dumps(good).encode("utf-16"), f), (json.dumps(good).encode(), link), (json.dumps(good).encode("utf-16-le"), f)):
                f.write_bytes(data)
                runner = refusal(sr.load_evidence_full, path)[0]
                with self.assertRaises(ValueError) as e:
                    sr.capacity_report.measurement(path)
                self.assertEqual(str(e.exception).split(":")[0], runner.split(":")[0], data[:4])
            f.write_bytes(b"\xef\xbb\xbf" + json.dumps(good).encode())  # a mark: both name it (round 27)
            self.assertIn("invisible mark", str(refusal(sr.load_evidence_full, f)))
            with self.assertRaisesRegex(ValueError, "^EVIDENCE_HAS_A_BYTE_ORDER_MARK$"):
                sr.capacity_report.measurement(f)
            f.write_bytes(json.dumps(good).encode())
            self.assertEqual(sr.capacity_report.measurement(f), good)


for _c in (TwoRows, TooOld):
    for _n in [n for n in dir(_c) if n.startswith("test") and n not in vars(_c)]:
        setattr(_c, _n, None)

if __name__ == "__main__":
    unittest.main()
