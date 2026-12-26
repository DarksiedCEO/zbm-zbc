"""Round 22, rule 58: rules that could be taken out of the runner with every test green (found by the attackers of round 22). Each has its test here; the two that
matter most are first: a service that sleeps, and a `stop` that could write nothing. Synthetic data only."""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import signal
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402
import test_gate5_runner2_round20_running as run20  # noqa: E402
import test_gate5_runner2_round21_claim as r21  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402

refused, REPOINT = r18.refused, "production-branch-repoint"
FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
LAST_LOOK = "EVIDENCE_CHANGED_AT_CONFIRMATION"


class Sleeping(run20.Base):
    def test_only_where_app_sleeping_is_on(self):
        """K39a: SLEEPING at the begin of the repoint is a deployment that runs only for a service whose plan has app sleeping on."""
        for name in FOUR:
            for on in (True, False, None):
                ev, run, now = self.at(REPOINT, "images_before")
                ev["services"][name]["deployment_status"] = "SLEEPING"
                with patch.dict(self.frozen["preserve"][name], deploy={} if on is None else {"sleepApplication": on}):
                    self.assertEqual(self.verify(REPOINT, "images_before", ev, run, now),
                                     None if on else "IMAGES_BEFORE_NOT_RUNNING:" + name + ":SLEEPING:TAKE_THE_ROW_OF_THE_DEPLOYMENT_THAT_RUNS", (name, on))


class NothingWritten(r18.Base):
    def test_a_stop_that_holds_nowhere_is_not_called_a_stop(self):
        """K39b: the key is gone, the disk takes no file, the key store takes no latch: the command refuses, and says that nothing holds the stop."""
        self.new_run("baseline", "decisions")
        real, tried, out = os.open, [], io.StringIO()

        def full(p, flags, *a, **k):
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT) and "lock" not in str(p):
                tried.append(str(p))
                raise OSError(28, "No space left on device")
            return real(p, flags, *a, **k)
        stop = ["stop", "--run", str(self.run), "--plan", str(self.plan)]
        with patch.object(self.ks, "get_key", side_effect=sr.Refused("KEYSTORE_ITEM_MISSING")):
            with patch.object(self.ks, "set_stop", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")), patch.object(sr.os, "open", full), contextlib.redirect_stdout(out):
                self.assertEqual(refused(sr.main, stop), "STOP_NOT_WRITTEN:NOTHING_DURABLE_TREAT_RUN_AS_STOPPED")
            self.assertTrue(tried)
            self.assertNotIn('"run": "STOP', out.getvalue())
            with patch.object(sr.os, "open", full), contextlib.redirect_stdout(out):  # the latch alone is enough
                self.assertEqual(sr.main(stop), 3)
            self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["held_by"], ["KEY_STORE"])


class TheRepoint(r21.Commands):
    def test_a_time_with_other_decimals_is_the_same_time(self):
        """Asked about nothing: the file of the close shows the creation time to the second, the file of the begin with decimals."""
        base = self.seen_at_baseline
        at = base["ledger"]["deployment_created_at"]
        self.assertIn(".", at)
        self.assertIsNone(self.begin(base))
        self.assertIsNone(self.finish({**base, "ledger": {**base["ledger"], "deployment_created_at": at[:19] + "Z"}}))
        self.assertEqual(self.asked, [])

    def test_a_time_that_an_earlier_record_contradicts(self):
        """K41: the begin named another deployment; the close names the baseline's, with another creation time: that is on the list the operator confirms."""
        base = self.seen_at_baseline
        at = base["ledger"]["deployment_created_at"]
        other = r21.stamp(r21.when(at) + dt.timedelta(seconds=70))
        self.assertIsNone(self.begin({**base, "ledger": r21.made("ledger", 2)}))
        before = {**base, "ledger": {**base["ledger"], "deployment_created_at": other}}
        self.assertIsNone(self.finish(before, {**before, "ledger": r21.made("ledger", 0)}))
        rows = self.record()["facts"]["images_replaced"]["ledger"]["differs"]
        self.assertIn({"field": "deployment_created_at", "earlier": at, "source": "baseline", "now": other}, rows)

    def test_the_record_holds_what_ran_before(self):
        base = self.seen_at_baseline
        self.assertIsNone(self.begin(base))
        self.assertIsNone(self.finish(base, {**base, "ledger": r21.made("ledger", 0)}))
        self.assertEqual(self.record()["facts"]["images_before"], base)

    def test_a_signal_at_the_question(self):
        """K40: Ctrl-C, a closed terminal or a kill is seen while the question waits, not after its answer. Both forms of the question."""
        for given, form in ((r21.made("ledger", 2), "REPLACE"), (r21.made("ledger", 2, "9" * 64), "look")):
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                self.new_run("baseline", "decisions")
                base = {n: {"deployment_commit": rs.PRODUCTION, "image_sha256": rs.IMAGES[n], "deployment_id": i, "deployment_created_at": at}
                        for n, (i, at) in rs.running(self.frozen).items()}
                self.assertIsNone(self.begin({**base, "ledger": given}))
                went_on = []

                def answer(prompt, right, sig=sig, went_on=went_on):
                    os.kill(os.getpid(), sig)
                    went_on.append(prompt)
                    return right
                self.answer = answer
                self.assertIsNotNone(self.finish(base))
                self.assertEqual(([a.split()[0] for a in self.asked], went_on), ([form], []), sig)
                self.assertIs(sr.status(self.run)["stopped"], True)

    def test_what_changed_while_the_close_was_confirmed(self):
        """The facts are judged again after the last answer; others than those that were shown refuse, and the step stays open."""
        base, real, n = self.seen_at_baseline, sr.verify_close, []
        self.assertIsNone(self.begin(base))

        def changed(*a):
            note, facts = real(*a)
            if a[0] != "repoint":  # its export (round 30)
                return note, facts
            n.append(1)
            return note, {**facts, "images": {**facts["images"], "ledger": "9" * 64}} if len(n) == 2 else facts
        with patch.object(sr, "verify_close", changed):
            self.assertEqual(self.finish(base), LAST_LOOK)
        self.assertEqual((len(n), self.status_of(REPOINT), sr.status(self.run)["stopped"]), (2, "UNKNOWN", False))
        self.assertIsNone(self.finish(base))


class TheSecondFile(r19f.Files):
    test_all_nine_pairs = test_the_one_file_step = test_the_fatal_rule_of_a_well_formed_guard = test_no_word_exempts_a_file = None

    def test_a_key_of_the_guard_in_the_export(self):
        for step in self.STEPS:
            self.at(step)
            mixed = {**self.export, "note": [{"Compliance_Deployments": []}]}
            self.assertEqual(self.begin_step(step, self.ev(self.guard), self.ev(mixed)),
                             "THE_EXPORT_FILE_IS_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_EXPORT_WITH_--production-export", step)
            self.assertOpen(step, True, step)
            self.assertIsNone(self.begin_step(step, self.ev(self.guard), self.ev(self.export)), step)


class Walks(o22.Sitting):
    def walk(self, stop_before=None):
        """The honest sitting up to that step (None: to its end)."""
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        self.go_on(o22.STEPS[0], stop_before)

    def go_on(self, first, stop_before=None):
        for step in o22.STEPS[o22.STEPS.index(first):]:
            if step == stop_before:
                return
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, self.close_file(step)), step)

    def nothing(self, before):
        self.assertEqual(self.state(), before)

    def test_a_run_directory_through_a_symlink(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        link = self.root / "link"
        link.symlink_to(self.run)
        self.assertEqual(self.command("begin", "baseline", run=link), "RUN_DIR_MODE_0700")
        self.assertIsNone(self.begin("baseline", self.files("baseline")))

    def test_a_binding_file_that_is_a_symlink(self):
        self.walk(h.WRITER)
        (self.root / "binding.json").symlink_to(self.root / "the-real-one.json")
        files, before = self.files(h.WRITER), self.state()
        self.assertEqual(self.begin(h.WRITER, files), "BINDING_MUST_BE_PRIVATE")
        self.assertTrue((self.root / "the-real-one.json").exists())
        self.nothing(before)
        (self.root / "binding.json").unlink()
        self.assertIsNone(self.begin(h.WRITER, files))

    def test_the_second_file_is_fresh_at_both_looks(self):
        """The export of a guarded begin: read after the last record, and still fresh when the begin is confirmed, however new the guard is."""
        first = o22.STEPS[0]
        for step, code in (("secret-commit", "SECRET_COMMIT_EXPORT_NOT_FRESH"), ("compliance-commission", "COMMISSION_EXPORT_NOT_FRESH")):
            if first == o22.STEPS[0]:
                self.walk(step)
            else:
                self.go_on(first, step)
            (_, _), (option, export) = self.files(step)
            before = self.state()
            old = {**export, "captured_at": h.moved(self.chain()[-1]["at"], -1)}
            guard = self.files(step)[0]
            self.assertEqual(self.begin(step, [guard, (option, old)]), code)
            self.production.wait(minutes=20)
            guard = self.files(step)[0]
            with patch.object(sr, "confirm", lambda phrase: self.production.wait(minutes=9)):
                self.assertEqual(self.begin(step, [guard, (option, export)]), code)
            self.assertIn('"will_be_recorded"', self.screen)  # it was fresh when it was first read
            self.nothing(before)
            first = step

    def test_each_of_the_two_places_that_ask_when_the_export_was_taken(self):
        self.walk("compliance-commission")
        (_, _), (_, export) = self.files("compliance-commission")
        chain = self.chain()
        run = types.SimpleNamespace(chain=chain, m=json.loads((self.run / "manifest.json").read_text()))
        now = dt.datetime.now(dt.timezone.utc)
        old = {**export, "captured_at": h.moved(chain[-1]["at"], -1)}
        for ev, want in ((export, None), (old, "COMMISSION_EXPORT_NOT_FRESH")):
            self.assertEqual(refused(sr.commission_export_check, ev, self.frozen, run, now), want)
            self.assertEqual(refused(sr.capture_gate, "commission_export", ev, run, "compliance-commission", now), want)

    def status_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sr.main(["status", "--run", str(self.run)])
        return code, json.loads(out.getvalue())

    def test_a_run_is_complete_only_when_everything_was_read(self):
        self.walk()
        self.assertEqual([self.status_command()[0], self.status_command()[1].get("run")], [0, "SITTING1_COMPLETE"])
        for what, answer, code, stopped in (("registry_check", "EVIDENCE_REGISTRY_BUSY", 3, False), ("registry_check", "EVIDENCE_REGISTRY_UNREADABLE", 2, "UNKNOWN"),
                                            ("latches", "KEYSTORE_READ_FAILED", 2, "UNKNOWN")):
            with patch.object(sr, what, side_effect=sr.Refused(answer)):
                got, said = self.status_command()
            self.assertEqual((got, said["stopped"], said["chain"], "run" in said), (code, stopped, "VALID", False), answer)


class Pieces(unittest.TestCase):
    def test_a_directory_of_the_image_that_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            dirs = ("deploy/docker/maintenance/cold", "services/compliance-py/src")
            for x in dirs:
                (root / x).mkdir(parents=True)
                (root / x / "a.py").write_text("")
            with patch.object(sr, "REPO_ROOT", root), patch.object(sr, "IMAGE_SOURCE_DIRS", dirs):
                self.assertIsNone(refused(sr.image_source_files))
                (root / dirs[1] / "a.py").unlink()
                (root / dirs[1]).rmdir()
                self.assertEqual(refused(sr.image_source_files), "IMAGE_SOURCE_MISSING:services/compliance-py/src")

    def test_the_commit_of_one_step_is_not_that_of_another(self):
        """The close being checked is of routing: its commit says nothing about since when ledger-switch can run."""
        row = lambda step, at: {"step": step, "status": "UNKNOWN", "at": at, "facts": None, "note": None, "evidence_sha256": None}  # noqa: E731
        run = types.SimpleNamespace(chain=[row("ledger-switch", "2026-12-24T01:00:00Z"), row("routing", "2026-12-24T02:00:00Z")], committed=("routing", "2026-12-24T03:00:00Z", {}))
        self.assertEqual([sr.changed_at(run, s, "ledger") for s in ("ledger-switch", "routing")], ["2026-12-24T01:00:00Z", "2026-12-24T03:00:00Z"])


class TheRehearsal(run20.Base):
    def test_the_two_files_of_a_begin_are_compared_there_too(self):
        """K42: a guard and an export that disagree stop the rehearsal at the step where the real begin would refuse."""
        real = sr.Rehearsal.guard

        def another(me):
            g = real(me)
            return {**g, "compliance_variable_names": g["compliance_variable_names"][1:]}
        with rs.before_the_merge(), patch.object(sr.Rehearsal, "guard", another):
            got = refused(sr.rehearse, copy.deepcopy(self.frozen), git=sr.PlannedMerge(rs.reviewed_head()))
        self.assertRegex(got, "^NOT_READY:secret-commit:GUARD_AND_EXPORT_DISAGREE:names")


if __name__ == "__main__":
    unittest.main()
