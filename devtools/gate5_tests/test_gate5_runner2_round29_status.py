"""Round 29, item 7 (rt-counterfeit R28-CF1, 3, 4): a step that failed does not pass. Every close that shows a deployment is given every status of Railway for every service it shows: whole sitting, the runner's own commands.
Synthetic data only."""
import copy
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
MOVING, NEVER = ("BUILDING", "DEPLOYING", "INITIALIZING", "QUEUED", "WAITING", "REMOVING"), ("FAILED", "SKIPPED", "REMOVED", "NEEDS_APPROVAL")
WHERE = {  # by hand: what the close file of each step shows
    "production-branch-repoint": FOUR, "merge": FOUR, "new-resources": FOUR, "closed-configuration": (*FOUR, "coordinator", "observer", "backup-trigger", "legal", "finance", "seo"), "secret-commit": FOUR,
    "ledger-switch": ("ledger",), "routing": FOUR, "owner-limits": ("ledger",), "schedule-activation": ("backup-trigger",), "capacity": (*FOUR, *seven.SEVEN, "client-portal")}
WITHOUT_SECRETS = ("coordinator", "observer", "backup-trigger")  # at closed-configuration the writer has not run


def put(step, ev, name, word):
    """Round 30: the word stands in the export of the close, in its own file or inside the evidence."""
    ev, export = copy.deepcopy(ev)
    seven.service(export or (ev if step == "new-resources" else ev["converged_export" if step == "closed-configuration" else "end_state_export"]), name)["latestDeployment"]["status"] = word
    return ev, export


class EveryClose(seven.Base):
    def test_every_status_of_every_service_at_every_close(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        asked = []
        for step in o22.STEPS:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step in h.CLOSED_BY_BEGIN:
                continue
            good = self.close_file(step), None
            good = (good[0], self.close_export() if step in rs.TWO_FILES else None)
            for name in WHERE.get(step, ()):
                for word in (*NEVER, "CRASHED", MOVING[len(asked) % len(MOVING)], "EXPLODED"):
                    if step == "closed-configuration" and name in WITHOUT_SECRETS and word == "CRASHED":
                        continue  # test_a_role_without_its_secrets_may_have_ended
                    with self.subTest(step=step, service=name, status=word):
                        ev, export = put(step, good, name, word)
                        got = self.close(step, ev, export=export) or "PASS"
                        want = "DEPLOYMENT_STATUS_NOT_KNOWN:" if word == "EXPLODED" else "SERVICE_NOT_RUNNING_YET:" + name if word in MOVING else "SERVICE_NOT_RUNNING:" + name
                        if name == "compliance":
                            want = ("SERVICE_NOT_RUNNING", "COMPLIANCE_", "DEPLOYMENT_STATUS_NOT_KNOWN:")
                        self.assertTrue(got.startswith(want), got)
                        asked.append((step, name))
            self.assertIsNone(self.close(step, self.close_file(step, again=True) if step in WHERE else good[0]), step)
        self.assertEqual({s for s, _ in asked}, set(WHERE))
        self.assertEqual(sorted(set(asked)), sorted((s, n) for s, names in WHERE.items() for n in names))

    def test_a_role_without_its_secrets_may_have_ended(self):
        step = "closed-configuration"
        self.up_to(step)
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        for name in WITHOUT_SECRETS:
            ev, _ = put(step, (ev, None), name, "CRASHED")
            self.assertNotIn("BACKUP_COORD_TOKEN", seven.service(ev["converged_export"], name)["variableNames"])
        for name in ("legal", "finance", "seo"):  # round 30: measured with the real programs: they run until secret-commit, also those with a health check
            for word in ("CRASHED", "FAILED"):
                self.assertEqual(self.close(step, put(step, (ev, None), name, word)[0]), "SERVICE_NOT_RUNNING:%s:%s:REDEPLOY_AND_EXPORT_AGAIN" % (name, word))
        self.assertIsNone(self.close(step, ev))
        note = self.chain()[-1]["note"]
        self.assertEqual(note.count("which is no proof that it works: it cannot run yet"), 4, note)


if __name__ == "__main__":
    unittest.main()
