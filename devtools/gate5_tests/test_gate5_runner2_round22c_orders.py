"""Round 22, rule 40 (K7, K31): the orders in which a person really works through closed-configuration and control-activation, as whole sittings by the runner's own
commands up to the end of capacity, without one redeploy; and one refusal that names every service when the time given is not the truth. Synthetic data only."""
import contextlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import honest_operator as h  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402

CONVERGE, CONTROL = "closed-configuration", "control-activation"
SEVEN = ["backup-trigger", "compliance", "coordinator", "finance", "legal", "observer", "seo"]
ONCE, EACH = "one commit, then one deployment after the other", "commit and deploy one service, look at it, then the next one"


class Orders(o22.Sitting):
    def worked(self, step, way, backwards=False):
        """The step's file as production shows it after its services were committed and deployed in this way; self.commits: the true time of each."""
        production, self.commits = self.production, {}
        with production.making(self.chain()) as r:
            deploy = r.redeploy

            def one_by_one(names):
                for n in sorted(names, reverse=backwards):
                    if way == EACH or not self.commits:
                        r.now += h.dt.timedelta(minutes=1)
                        at = h.sr.stamp(r.now)
                    self.commits[n] = at
                    r.now += h.dt.timedelta(minutes=2)
                    deploy([n])
            with patch.object(r, "redeploy", one_by_one):
                ev = r.close_evidence(step)
        ev["committed_at"] = self.commits if way == EACH else at_most(self.commits)
        self.read_then = self.log_read(ev)  # as close_file: the log of the coordinator is read after the export
        return ev

    def sitting(self, ways, backwards=False):
        """To the PASS of capacity. No file is read twice and nothing is deployed once more: any refusal fails."""
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        with patch.object(self.production, "deploy", side_effect=AssertionError("a redeploy")):
            for step in o22.STEPS:
                self.assertIsNone(self.begin(step, self.files(step)), step)
                if step not in h.CLOSED_BY_BEGIN:
                    ev = self.worked(step, ways[step], backwards) if step in ways else self.close_file(step)
                    self.assertIsNone(self.close(step, ev), step)
        self.assertIn("SITTING1_COMPLETE", self.screen)

    def test_one_commit_for_all(self):
        self.sitting({CONVERGE: ONCE, CONTROL: ONCE})

    def test_service_by_service(self):
        self.sitting({CONVERGE: EACH, CONTROL: EACH})

    def test_service_by_service_the_other_way_round(self):
        self.sitting({CONVERGE: EACH, CONTROL: EACH}, backwards=True)

    def test_the_last_commit_given_for_all(self):
        """Committed service by service, and one time given: the refusal names every service at once, and says what to write instead; that passes."""
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in o22.STEPS[:o22.STEPS.index(CONVERGE)]:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIsNone(self.close(step, self.close_file(step)), step)
        self.assertIsNone(self.begin(CONVERGE, self.files(CONVERGE)))
        ev = self.worked(CONVERGE, EACH)
        self.assertEqual(sorted(self.commits), SEVEN)
        with contextlib.redirect_stdout(None), self.assertRaises(h.sr.Refused) as c:
            h.sr.main(["close", CONVERGE, "--result", "PASS", "--evidence", self.ev({**ev, "committed_at": at_most(self.commits)}), "--run", str(self.run), "--plan", str(self.plan)])
        self.assertEqual((str(c.exception), c.exception.more[0]["deploy_once_more"]), ("NOT_DEPLOYED_SINCE:closed-configuration:backup-trigger", SEVEN[:-1]))
        self.assertIn("committed_at = {service: time}", c.exception.more[0]["how"])
        self.assertIsNone(self.close(CONVERGE, ev))


def at_most(times):
    return max(times.values())


class TheText(unittest.TestCase):
    def test_the_step_names_both_ways(self):
        text = " ".join(next(s for s in h.sr.STEPS if s["name"] == CONTROL)["actions"])
        self.assertIn("commit both once without deploying, then deploy the coordinator, look at its log, then the observer with its alerts", text)
        self.assertIn("commit and deploy the coordinator, look at its log, then commit and deploy the observer with its alerts, and give committed_at for each", text)


if __name__ == "__main__":
    unittest.main()
