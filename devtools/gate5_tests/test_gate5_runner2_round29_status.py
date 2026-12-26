"""Round 29, item 7 (rt-counterfeit R28-CF1, 3, 4): a step that failed does not pass. Every close that shows a deployment is given every status of Railway for every service it shows: whole sitting, the runner's own commands.
Synthetic data only."""
import copy
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as cp  # noqa: E402
import honest_operator as h  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
MOVING, NEVER = ("BUILDING", "DEPLOYING", "INITIALIZING", "QUEUED", "WAITING", "REMOVING"), ("FAILED", "SKIPPED", "REMOVED", "NEEDS_APPROVAL")
WHERE = {  # by hand: what the close file of each step shows
    "production-branch-repoint": FOUR, "merge": FOUR, "new-resources": FOUR, "closed-configuration": (*FOUR, "coordinator", "observer", "backup-trigger", "legal", "finance", "seo"), "secret-commit": FOUR,
    "ledger-switch": ("ledger",), "routing": FOUR, "owner-limits": ("ledger",), "schedule-activation": ("backup-trigger",), "capacity": (*FOUR, *seven.SEVEN, "client-portal")}
WITHOUT_SECRETS = ("coordinator", "observer", "backup-trigger")  # at closed-configuration the writer has not run
WITH_A_HEALTH_CHECK = ("legal", "finance", "seo")


def put(step, ev, name, word):
    ev = copy.deepcopy(ev)
    if step in ("ledger-switch", "owner-limits"):
        ev["ledger_deployment_status"] = word
    elif step == "schedule-activation":
        ev["trigger_runs"]["deployment_status"] = word
    elif step in ("new-resources", "closed-configuration", "capacity"):
        export = ev if step == "new-resources" else ev["converged_export" if step == "closed-configuration" else "end_state_export"]
        seven.service(export, name)["latestDeployment"]["status"] = word
    else:
        ev["services"][name]["deployment_status"] = word
    return ev


class EveryClose(seven.Base):
    def test_every_status_of_every_service_at_every_close(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        asked = []
        for step in o22.STEPS:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step in h.CLOSED_BY_BEGIN:
                continue
            good = self.close_file(step)
            for name in WHERE.get(step, ()):
                for word in (*NEVER, "CRASHED", MOVING[len(asked) % len(MOVING)], "EXPLODED"):
                    if step == "closed-configuration" and name not in FOUR and word == "CRASHED" or name in WITH_A_HEALTH_CHECK and step == "closed-configuration" and word == "FAILED":
                        continue  # test_a_role_without_its_secrets_may_have_ended
                    with self.subTest(step=step, service=name, status=word):
                        got = self.close(step, put(step, good, name, word)) or "PASS"
                        want = "DEPLOYMENT_STATUS_NOT_KNOWN:" if word == "EXPLODED" else "SERVICE_NOT_RUNNING_YET:" + name if word in MOVING else "SERVICE_NOT_RUNNING:" + name
                        if name == "compliance":
                            want = ("SERVICE_NOT_RUNNING", "COMPLIANCE_", "DEPLOYMENT_STATUS_NOT_KNOWN:")
                        self.assertTrue(got.startswith(want), got)
                        asked.append((step, name))
            self.assertIsNone(self.close(step, self.close_file(step, again=True) if step in WHERE else good), step)
        self.assertEqual({s for s, _ in asked}, set(WHERE))
        self.assertEqual(sorted(set(asked)), sorted((s, n) for s, names in WHERE.items() for n in names))

    def test_a_role_without_its_secrets_may_have_ended(self):
        step = "closed-configuration"
        self.up_to(step)
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        for name in WITHOUT_SECRETS + WITH_A_HEALTH_CHECK:
            ev = put(step, ev, name, "CRASHED" if name in WITHOUT_SECRETS else "FAILED")
            row = seven.service(ev["converged_export"], name)
            self.assertNotIn("BACKUP_COORD_TOKEN", row["variableNames"])
        checked = [n for n in WITH_A_HEALTH_CHECK if seven.service(ev["converged_export"], n)["config"]["deploy"].get("healthcheckPath")]
        got = self.close(step, ev)
        if checked == list(WITH_A_HEALTH_CHECK):
            self.assertIsNone(got)
        else:  # a service without a health check that FAILED never ran
            self.assertTrue((got or "").startswith("SERVICE_NOT_RUNNING:"), got)
            for name in set(WITH_A_HEALTH_CHECK) - set(checked):
                ev = put(step, ev, name, "CRASHED")
            self.assertIsNone(self.close(step, ev))
        note = self.chain()[-1]["note"]
        self.assertEqual(note.count("which is no proof that it works: its secrets are not there yet"), 7, note)  # and Compliance, by its own table

    def test_a_role_with_all_its_secrets_must_run(self):
        self.up_to("closed-configuration")
        self.assertIsNone(self.begin("closed-configuration", self.files("closed-configuration")))
        export = self.close_file("closed-configuration")["converged_export"]
        for name in WITHOUT_SECRETS + WITH_A_HEALTH_CHECK:
            row = seven.service(export, name)
            row["latestDeployment"]["status"] = "CRASHED"
            self.assertIn("no proof that it works", sr.started_as_far_as_it_can(export, name))
            row["variableNames"] = sorted({*row["variableNames"], *[n for s, n in cp.REQUIRED if s == name]})
            with self.assertRaises(sr.Refused) as no:
                sr.started_as_far_as_it_can(export, name)
            self.assertEqual(str(no.exception), "SERVICE_NOT_RUNNING:%s:CRASHED:REDEPLOY_AND_EXPORT_AGAIN" % name)


if __name__ == "__main__":
    unittest.main()
