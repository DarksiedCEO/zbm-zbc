"""Round 25, what `status` says and what a command does come from one rule. Whole sittings by the runner's own commands (honest_operator). Synthetic data only."""
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as c  # noqa: E402
import honest_operator  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402



class TooLate(seven.Base):
    """rt-nemesis NEM-3: after the deadline status asked for the actions and the close forbade them."""

    def now(self):
        sr._reset_snapshot()
        return sr.status(self.run)

    def walk(self, step, hours, code):
        self.up_to(step)
        self.assertNotIn("too_late", self.now())
        self.assertIsNone(self.begin(step, self.files(step)))
        st = self.now()
        self.assertIn("perform the actions that are not done yet", st["open_step"]["next"])
        self.assertTrue(st["open_step"]["actions"])
        self.assertNotIn("too_late", st)
        ev = self.close_file(step)
        self.production.wait(hours=hours)
        st = self.now()
        self.assertEqual((st["stopped"], st["too_late"]["step"], st["too_late"]["code"], st["open_step"]["actions"]), (False, step, code, []))
        self.assertNotIn("perform the actions", st["open_step"]["next"])
        self.assertIn("do none of the actions that are not done yet", st["open_step"]["next"])
        self.assertIn("oordinator", st["open_step"]["next"])
        self.assertEqual(self.close(step, ev), code)

    def test_the_first_due(self):
        self.walk("control-activation", 17, "FIRST_DUE_IN_PAST")

    def test_the_six_hours(self):
        self.walk("closed-configuration", 7, "BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY")

    def test_before_the_step_is_begun(self):
        step = "control-activation"
        self.up_to(step)
        self.production.wait(hours=17)
        st = self.now()
        self.assertEqual((st["too_late"]["step"], st["too_late"]["code"]), (step, "FIRST_DUE_IN_PAST"))
        self.assertNotIn("open_step", st)
        self.assertEqual(self.begin(step, self.files(step)), "FIRST_DUE_IN_PAST")


class FromTheList(seven.Base):
    """rt-nemesis NEM-2: committed_at taken from the list of deployments ended in orders to deploy healthy services again."""

    def newest(self):
        return max(e["latestDeployment"]["at"] for e in self.production.services.values() if e["latestDeployment"])

    def test_a_whole_sitting(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        refused, shown = [], []
        for step in o22.STEPS:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step in honest_operator.CLOSED_BY_BEGIN:
                continue
            ev = self.close_file(step)
            if "committed_at" in ev:
                if step != "secret-commit":  # there is nothing to commit there in this walk
                    got, more = self.more("close", step, "--result", "PASS", "--evidence", self.ev({k: v for k, v in ev.items() if k != "committed_at"}))
                    self.assertEqual(got, "COMMITTED_AT_REQUIRED")
                    self.assertIn("Never take it from the list of deployments", more[-1]["how"])
                    self.assertEqual(c.with_how(got, more), more)  # no second sentence that says the opposite
                if step in ("closed-configuration", "secret-commit", "routing"):  # their files show deployments
                    before = self.state()
                    got, more = self.more("close", step, "--result", "PASS", "--evidence", self.ev({**ev, "committed_at": self.newest()}))
                    self.assertTrue(got.startswith("COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:"), (step, got))
                    self.assertIn("Do not deploy anything for this", more[0]["how"])
                    self.assertNotIn("deploy_once_more", str(more))
                    self.assertEqual(self.state(), before)
                    refused.append(step)
                else:
                    shown.append(step)
            self.assertIsNone(self.close(step, ev), step)
            self.assertEqual("look_at_committed_at" in self.screen, step in shown, step)
        self.assertEqual(len(refused), 3)
        self.assertEqual(shown, ["compliance-commission", *("owner-activation:" + o for o in ("ledger", "legal", "compliance", "finance", "seo")), "control-activation", "portal"])

    def test_capacity_says_why(self):
        """Where no file shows a deployment it cannot be refused at the close; at capacity the true reason comes first."""
        self.up_to("control-activation")
        step = "control-activation"
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        self.assertIsNone(self.close(step, {**ev, "committed_at": self.production.services["observer"]["latestDeployment"]["at"]}))
        for s in o22.STEPS[o22.STEPS.index(step) + 1:o22.STEPS.index("capacity")]:
            self.assertIsNone(self.begin(s, self.files(s)), s)
            self.assertIsNone(self.close(s, self.close_file(s)), s)
        self.assertIsNone(self.begin("capacity", self.files("capacity")))
        got, more = self.more("close", "capacity", "--result", "PASS", "--evidence", self.ev(self.close_file("capacity")))
        self.assertTrue(got.startswith("NOT_DEPLOYED_SINCE:control-activation:"), got)
        self.assertEqual(more[0]["committed_at_was_the_time_of_the_deployment_itself"]["observer"], step)


if __name__ == "__main__":
    unittest.main()
