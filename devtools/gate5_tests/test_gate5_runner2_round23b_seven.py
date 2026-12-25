"""Round 23, N14 (rt-revenant f1_old_deployments): the close of closed-configuration wants a new deployment of all seven services, listed as staged or
not. Whole sittings by the runner's own commands (honest_operator). Synthetic data only."""
import copy
import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402

SEVEN = ["backup-trigger", "compliance", "coordinator", "finance", "legal", "observer", "seo"]
CLOSED = "closed-configuration"
service = o22.service


class Base(o22.Sitting):
    def up_to(self, last):
        """Every step before `last` is PASS."""
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in o22.STEPS[:o22.STEPS.index(last)]:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step not in ("decisions", "secret-provision"):
                self.assertIsNone(self.close(step, self.close_file(step)), step)

    def more(self, *argv):
        """(the refusal, its lines) of a command."""
        with self.assertRaises(sr.Refused) as e:
            sr._reset_snapshot()
            sr.main([*argv, "--run", str(self.run), "--plan", str(self.plan)])
        return str(e.exception), getattr(e.exception, "more", ())


class AllSeven(Base):
    def test_the_close(self):
        self.up_to(CLOSED)
        files = self.files(CLOSED)
        old = files[0][1]
        self.assertIsNone(self.begin(CLOSED, files))
        screen = json.loads(self.screen[self.screen.index("{\n"):self.screen.index("\n}\n") + 2])
        self.assertEqual(screen["the_close_wants_a_new_deployment_of"], SEVEN)
        for words in ("no second commit", "may be CRASHED", "deploy it once more"):
            self.assertIn(words, screen["about_the_new_deployments"])
        must = json.loads(sorted(self.run.glob("rec-*.json"))[-1].read_text())["facts"]["converge_roles"]
        self.assertLess(set(must), set(SEVEN))
        ev = self.close_file(CLOSED)
        self.assertEqual(sorted(ev["staged_services"]), SEVEN)
        rest = [n for n in SEVEN if n not in must]
        # Railway deployed only the services with a difference; the others show the deployment of the begin export, or none. Listed or not: the same refusal, every one named with its reason
        was = {n: copy.deepcopy(service(old, n)["latestDeployment"]) for n in rest}
        self.assertTrue(any(was.values()) and not all(was.values()), was)
        for n in rest:
            self.production.services[n]["latestDeployment"] = copy.deepcopy(was[n])
            service(ev["converged_export"], n)["latestDeployment"] = copy.deepcopy(was[n])
        for listed in (must, SEVEN):
            got, more = self.more("close", CLOSED, "--result", "PASS", "--evidence", self.ev({**ev, "staged_services": listed}))
            self.assertTrue(got.startswith("NOT_DEPLOYED"), got)
            self.assertEqual(more[0]["deploy_once_more"], rest)
            self.assertEqual(more[0]["why"], {n: "NOT_DEPLOYED_SINCE" if was[n] else "NOT_DEPLOYED" for n in rest})
            self.assertIn("no second commit", more[0]["how"])
        # he deploys these once more, exports again, and closes with the time of the one commit
        self.production.deploy(*rest)
        again = self.close_file(CLOSED, again=True)
        self.assertEqual(again["committed_at"], ev["committed_at"])
        self.assertIsNone(self.close(CLOSED, {**again, "staged_services": must}))
        self.assertEqual(self.chain()[-1]["status"], "PASS")

    def test_compliance_stops_by_design(self):
        """A new deployment that crashed is one; an old one, or none, is not."""
        self.up_to(CLOSED)
        files = self.files(CLOSED)
        self.assertIsNone(self.begin(CLOSED, files))
        ev = self.close_file(CLOSED)
        self.assertEqual(service(ev["converged_export"], "compliance")["latestDeployment"]["status"], "CRASHED")
        for old in (None, service(files[0][1], "compliance")["latestDeployment"]):
            bad = copy.deepcopy(ev)
            service(bad["converged_export"], "compliance")["latestDeployment"] = copy.deepcopy(old)
            self.assertRegex(self.close(CLOSED, bad), "^(NOT_DEPLOYED(_SINCE)?|DEPLOYMENT_GONE):(closed-configuration:)?compliance")
        self.assertIsNone(self.close(CLOSED, ev))


for _c in (AllSeven, Base):
    for _n in [n for n in dir(_c) if n.startswith("test_") and n not in vars(_c)]:
        setattr(_c, _n, None)

if __name__ == "__main__":
    unittest.main()
