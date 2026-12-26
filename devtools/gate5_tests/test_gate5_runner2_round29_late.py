"""Round 29, items 1, 3 and 8: a finding of a begin is no trace of the step; the whole way back behind ledger-switch; the look at the disk right before the latch; who may deploy what in which step. Synthetic data only."""
import json
import shutil
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

ONCE = ("secret-provision", "compliance-commission")
OWNERS = ["owner-activation:" + o for o in ("ledger", "legal", "compliance", "finance", "seo")]
FOUR = {"detection", "ledger", "orchestrator", "stripe-gateway"}


class AFinding(seven.Base):
    def says_no(self, act):
        real = self.types_the_phrase

        def no(phrase):
            if phrase.startswith("NOTHING WAS DONE BY HAND"):
                raise sr.Refused("NOT_APPROVED")
            return real(phrase)
        with patch.object(sr, "confirm", no):
            return act()

    def finding(self):
        f = max(self.run.glob("guard-doubt-*.json"))
        return f, json.loads(f.read_text())

    def traces(self, step):
        """What the directory of this run says of the step."""
        return sr.begun_there(self.run, sorted(p.name for p in self.run.iterdir()), step, sr.load_manifest(self.run)[0]["target"])[0]

    def test_of_a_begin_and_of_a_close(self):
        for step in ONCE:
            with self.subTest(step):
                rs.restart(self)
                self.up_to(step)
                self.production.deploy("seo")
                self.assertTrue(self.says_no(lambda s=step: self.begin(s, self.files(s))).startswith("HAND_DEPLOYMENT"))
                f, r = self.finding()
                self.assertEqual((r["kind"], r["the_step_was"], self.traces(step)), ("HAND_DEPLOYMENT", "not begun", None))
                shown, = sr.status(self.run)["guard_doubts"]
                self.assertNotIn("not_proven", shown)
                old = {k: v for k, v in r.items() if k != "the_step_was"}  # a finding that does not say when it was asked keeps another run out
                f.write_text(json.dumps(old))
                self.assertEqual(self.traces(step), "begun")
                f.write_text(json.dumps({**r, "the_step_was": "begun"}))
                self.assertEqual(self.traces(step), "begun")

    def test_with_the_latch_of_this_run_it_is_a_trace(self):
        for step in ONCE:
            with self.subTest(step):
                rs.restart(self)
                self.up_to(step)
                run = sr.open_run(self.run, self.plan)[0]
                self.ks.create_onetime(sr.onetime_id(run, step), run.m["run_id"])
                self.production.deploy("seo")
                self.assertTrue(self.says_no(lambda s=step: self.begin(s, self.files(s))).startswith("HAND_DEPLOYMENT"))
                self.assertEqual((self.finding()[1]["the_step_was"], self.traces(step)), ("begun", "begun"))

    def test_of_a_close_of_an_ordinary_step(self):
        step = "ledger-switch"
        self.up_to(step)
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        self.assertTrue(self.says_no(lambda: self.close(step, ev)).startswith("HAND_DEPLOYMENT"))
        self.assertEqual(self.finding()[1]["the_step_was"], "begun")

    def test_the_next_run_of_a_begin_that_was_never_begun(self):
        """The case of the finding: run A is over, its step was never begun: another directory asks and nothing keeps it out."""
        step = ONCE[0]
        self.up_to(step)
        self.production.deploy("seo")
        self.says_no(lambda: self.begin(step, self.files(step)))
        run = sr.open_run(self.run, self.plan)[0]
        away = self.root / "of-another-run"
        away.mkdir(mode=0o700)
        other = types.SimpleNamespace(d=away, m={**run.m, "run_id": "0" * 32}, ks=self.ks)
        self.assertIsNone(sr.not_begun_elsewhere(other, step))
        f = self.finding()[0]
        f.write_text(json.dumps({**json.loads(f.read_text()), "the_step_was": "begun"}))
        with self.assertRaises(sr.Refused) as no:
            sr.not_begun_elsewhere(other, step)
        self.assertEqual(str(no.exception), "ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY")
        shutil.rmtree(away)


class TheDisk(seven.Base):
    def test_a_disk_that_fills_only_right_before_the_latch(self):
        for step in ONCE:
            with self.subTest(step):
                rs.restart(self)
                self.up_to(step)
                files, held = self.files(step), len(getattr(self.ks, "onetime", {}))

                def disk(d):
                    late = sys._getframe(2).f_code.co_name == "take_onetime"
                    return types.SimpleNamespace(f_bavail=1000 if late else 10 ** 12, f_frsize=1)
                with patch.object(sr.os, "statvfs", disk):
                    self.assertEqual(self.begin(step, files), "TOO_LITTLE_ROOM_ON_THE_DISK")
                self.assertEqual(len(getattr(self.ks, "onetime", {})), held)
                self.assertIsNone(sr.record(self.run, step))
                if step != ONCE[0]:  # the stand-in of the writer has put its names into the model of production already
                    self.assertIsNone(self.begin(step, files))


class WhoMayDeploy(seven.Base):
    def test_every_step(self):
        """By hand, from the actions of each step: a deployment of another service while it is open is one that nobody can explain."""
        seven_roles = set(seven.SEVEN)
        routed = {"detection", "orchestrator", "stripe-gateway", "ledger", "compliance", "finance", "legal", "seo"}
        want = {"production-branch-repoint": FOUR, "closed-configuration": seven_roles, "compliance-commission": {"compliance", "ledger"}, "ledger-switch": {"ledger", "compliance"}, "routing": routed,
                "owner-limits": {"ledger", "legal", "finance", "seo"}, **{o: {o.split(":")[1]} for o in OWNERS}, "control-activation": {"coordinator", "observer", *(o.split(":")[1] for o in OWNERS)}, "crash-notification": {"backup-trigger"},
                "schedule-activation": {"backup-trigger"}, "portal": {"client-portal"}}
        self.up_to("secret-commit")
        run = sr.open_run(self.run, self.plan)[0]
        written = {n.split(".")[0] for r in self.chain() if (r["step"], r["status"]) == ("secret-provision", "PASS") for n in r["facts"]["completed_names"]}
        want["secret-commit"], want["capacity"] = written, FOUR | seven_roles | {"client-portal"}
        for step in o22.STEPS:
            self.assertEqual(set(sr.may_deploy(self.frozen, run, step)), want.get(step, set()), step)


class NothingToDeploy(seven.Base):
    def test_the_begin_says_it_before_the_phrase(self):
        """A service that never had a deployment and shows no difference is named; one with a deployment or with a difference is not."""
        step = "closed-configuration"
        for change, want in ((None, ["backup-trigger", "coordinator", "observer"]), ("a name is missing", ["coordinator", "observer"]), ("deployed", ["backup-trigger", "coordinator"])):
            with self.subTest(change):
                rs.restart(self)
                self.up_to(step)
                files = self.files(step)
                row = {n: seven.service(files[0][1], n) for n in ("backup-trigger", "coordinator", "observer")}
                model = [x + ":names-missing:BACKUP_LAUNCH_ENABLED" for x in ("backup-trigger",) if change == "a name is missing"]
                for n, x in row.items():
                    x["latestDeployment"] = {"id": "x"} if change == "deployed" and n == "observer" else None
                others = [x for x in files[0][1]["services"] if x["service"]["name"] not in row]
                for x in others:
                    x["latestDeployment"] = {"id": "x"}
                self.assertEqual(sr.never_deployed_and_equal(files[0][1], model), want)

    def test_on_the_screen(self):
        step = "closed-configuration"
        self.up_to(step)
        with patch.object(sr, "never_deployed_and_equal", lambda ev, diffs: ["coordinator"]):
            self.assertIsNone(self.begin(step, self.files(step)))
        self.assertIn('"may_have_nothing_to_deploy": ["coordinator"]', self.screen)
        self.assertIn("BEFORE you type the phrase, nothing is begun yet", self.screen)


class TheWayBack(unittest.TestCase):
    def test_every_step(self):
        behind = ["routing", "owner-limits", *OWNERS]
        for step in o22.STEPS:
            said = sr.way_back(step)
            self.assertTrue(said["rollback"], step)
            if step in behind:
                self.assertEqual([x["step"] for x in said["the_whole_way_back"]], [*reversed(behind[:behind.index(step) + 1]), "ledger-switch"])
                self.assertIn("press Rollback on the recorded legacy Ledger deployment", said["the_whole_way_back"][-1]["rollback"])
                self.assertIn("do that one at once", said["about_the_way_back"])
                self.assertIn("Nobody has tried yet whether the old image starts on a volume that the new one has used", said["about_the_way_back"])
            elif o22.STEPS.index(step) > o22.STEPS.index("ledger-switch"):
                self.assertIn("Contact the coordinator", said["further_back"])
            else:
                self.assertEqual(list(said), ["rollback"], step)


if __name__ == "__main__":
    unittest.main()
