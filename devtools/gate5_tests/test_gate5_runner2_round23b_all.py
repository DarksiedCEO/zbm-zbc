"""Round 23, N5 (rt-inquisitor p56_all_services): a refusal because of the deployments names every service it is true of. Synthetic data only."""
import copy
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round20_running as run20  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

FOUR = ["detection", "ledger", "orchestrator", "stripe-gateway"]


class Judged(run20.Base):
    def more(self, step, kind, ev, run, now):
        with self.assertRaises(sr.Refused) as e:
            sr.verify_facts(kind, ev, run.d, self.frozen, step=step, ctx=run, now=now)
        return str(e.exception), e.exception.more

    def test_services_that_are_down_or_still_start(self):
        """At the end of the sitting: three are down, one starts, one runs none, one was not deployed again: one refusal, each with its reason."""
        ev, run, now = self.at("capacity", "capacity")
        for n, word in (("finance", "CRASHED"), ("legal", "FAILED"), ("seo", "REMOVED"), ("observer", "DEPLOYING")):
            run20.svc(ev["end_state_export"], n)["latestDeployment"]["status"] = word
        run20.svc(ev["end_state_export"], "coordinator")["latestDeployment"] = None
        run20.svc(ev["end_state_export"], "ledger")["latestDeployment"]["at"] = "2026-01-01T00:00:00.000000Z"
        code, (deploy, five, page, wait) = self.more("capacity", "capacity", ev, run, now)
        self.assertIn("three times an hour", five["the_five_owners"])  # option B
        # Round 28, item 51: a Redeploy repeats the start command of the old deployment, so an admin role has a line of its own.
        self.assertEqual(list(page), ["coordinator"])
        self.assertIn("first open its newest deployment", page["coordinator"])
        self.assertIn("no Redeploy, contact the coordinator", page["coordinator"])
        self.assertEqual(code, "NOT_DEPLOYED:coordinator:control-activation")
        self.assertEqual(deploy["why"], {"coordinator": "NOT_DEPLOYED", "finance": "SERVICE_NOT_RUNNING", "ledger": "NOT_DEPLOYED_SINCE", "legal": "SERVICE_NOT_RUNNING", "seo": "SERVICE_NOT_RUNNING"})
        self.assertEqual((deploy["deploy_once_more"], wait["wait_for"]), (["coordinator", "finance", "ledger", "legal", "seo"], ["observer"]))

    def test_only_one_that_starts(self):
        ev, run, now = self.at("capacity", "capacity")
        run20.svc(ev["end_state_export"], "observer")["latestDeployment"]["status"] = "DEPLOYING"
        code, more = self.more("capacity", "capacity", ev, run, now)
        self.assertEqual((code, len(more), more[0]["wait_for"]), ("SERVICE_NOT_RUNNING_YET:observer:DEPLOYING:WAIT_AND_EXPORT_AGAIN", 1, ["observer"]))

    def test_an_export_with_older_ones(self):
        """The first export of a step that shows two services rolled back and one that is gone."""
        ev, run, now = self.at("secret-provision", "inventory")
        want = {}
        for n, how in (("legal", "older"), ("seo", "seen before"), ("finance", "gone")):
            seen = sr.deployments_seen(sr.known_before(self.frozen, run))[n]
            s = run20.svc(ev, n)
            if how == "gone":
                s["latestDeployment"], want[n] = None, "DEPLOYMENT_GONE"
            elif how == "older":
                s["latestDeployment"].update(id="0b0b0b0b-0b0b-4b0b-8b0b-0b0b0b0b0b0b", at="2026-01-01T00:00:00.000000Z")
                want[n] = "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST"
            else:
                s["latestDeployment"].update(id=seen[0][0], at=seen[0][1])
                want[n] = "DEPLOYMENT_NOT_THE_ONE_SEEN_LAST"
        _, more = self.more("secret-provision", "inventory", ev, run, now)
        self.assertEqual(more[0]["why"], want)


class Routing(seven.Base):
    def test_nobody_deployed_anything(self):
        self.up_to("routing")
        kept = {n: (r["id"], r["at"]) for n, r in self.production.running(FOUR).items()}
        self.assertIsNone(self.begin("routing", self.files("routing")))
        ev = copy.deepcopy(self.close_file("routing"))
        for n, (i, at) in kept.items():
            ev["services"][n].update(deployment_id=i, deployment_created_at=at)
        code, more = self.more("close", "routing", "--result", "PASS", "--evidence", self.ev(ev))
        self.assertTrue(code.startswith("READBACK_REPLAYED:detection:"), code)
        self.assertEqual(more[0]["why"], dict.fromkeys(FOUR, "READBACK_REPLAYED"))  # round 30: the export of ledger-switch's close showed the Ledger's too
        self.assertIsNone(self.close("routing", self.close_file("routing", again=True)))


for _c in (Judged, Routing):
    for _n in [n for n in dir(_c) if n.startswith("test_") and n not in vars(_c)]:
        setattr(_c, _n, None)
del _c

if __name__ == "__main__":
    unittest.main()
