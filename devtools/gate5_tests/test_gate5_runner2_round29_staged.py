"""Round 29, item 2 (rt-inquisitor R28-INQ-1): the begin of compliance-commission is asked while the one-shot is staged, and the button Deploy commits everything that is staged. No refusal of that begin may order a deploy before
the staged changes are discarded. Synthetic data only."""
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as cp  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_planfix_rules as pr  # noqa: E402

sr = pr.sr
STEP = "compliance-commission"
DEPLOY = re.compile("deploy", re.I)


def said(error):
    return cp.screen(str(error), getattr(error, "more", ()), getattr(error, "stands", None))


class NoDeployWhileTheOneShotIsStaged(pr.Base):
    def refusal(self, change):
        ex, guard = rs.commission_export(self.frozen, self.run), {**pr.good_commission_guard(), "compliance_variable_names": rs.guard_names(self.run, self.frozen)}
        change({s["service"]["name"]: s for s in ex["services"]}, guard)
        with patch.object(sr, "open_blockers", lambda name: []), self.assertRaises(sr.Refused) as no:
            self.call("begin", STEP, "--run", str(self.run), "--plan", str(self.plan), "--production-export", self.evidence(ex), "--evidence", self.evidence(guard))
        self.assertIsNone(sr.record(self.run, STEP))
        return no.exception

    def held_back(self, lines, what):
        self.assertEqual(list(lines[0]), ["before_anything_else"], what)
        self.assertTrue(lines[0]["before_anything_else"].startswith("the one-shot may be staged on Compliance now: the button Deploy would start it"))
        self.assertIn("discard the staged changes first", lines[0]["before_anything_else"])
        for line in lines[1:]:
            for key, text in line.items():
                if key in ("how", "next", "deploy_once_more", "wait_for", "first") and type(text) is str and DEPLOY.search(text):
                    self.assertTrue(text.startswith("only after you discarded the staged changes"), (what, key, text))

    def test_the_two_refusals_of_the_finding_and_an_exchanged_file(self):
        self.pass_steps("production-branch-repoint", "secret-provision", "secret-commit")

        def pull_failed(by, guard):
            by["compliance"]["latestDeployment"]["status"] = "FAILED"
            guard["compliance_deployments"][0].update(deployment_status="FAILED", stopped_at="never started")

        def ledger_down(by, guard):
            by["ledger"]["latestDeployment"]["status"] = "CRASHED"

        def nothing_staged(by, guard):
            guard["staged_on_compliance"] = {}

        for change, code in ((pull_failed, "COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD"), (ledger_down, "SERVICE_NOT_RUNNING:ledger"), (nothing_staged, "COMMISSION_LEDGER_URL_NOT_STAGED")):
            no = self.refusal(change)
            self.assertTrue(str(no).startswith(code), str(no))
            self.held_back(said(no), code)

    def test_every_refusal_the_programs_have_a_sentence_for(self):
        """Every code with a sentence, and lines of its own with an order: they all leave this begin through one place. Another step's begin says what it said before."""
        codes = sorted({c.rstrip("*") for _, many in (*cp.HOW, cp.HOW_INSIDE) for c in many.split()})
        self.assertGreater(len(codes), 300)
        deploys = 0
        for code in codes:
            for more in ((), ({"how": "deploy it once more"},), ({"deploy_once_more": ["ledger"], "why": "x"},)):
                for step in (STEP, "ledger-switch"):
                    def refuse(*a, **k):
                        raise sr.refused_with(code, list(more))
                    with patch.object(sr, "_begin", refuse), patch.object(sr, "Command", NoFrame), self.assertRaises(sr.Refused) as no:
                        sr.begin(None, step, None)
                    lines = said(no.exception)
                    if step == STEP and not code.startswith(("STEP_ALREADY_BEGUN_NO_RETRY", *sr.LANDED.values())):  # begun: round 30
                        self.held_back(lines, code)
                        deploys += bool(DEPLOY.search(json.dumps(lines[1:])))
                    else:
                        self.assertEqual(lines, cp.screen(code, list(more)))
        self.assertGreater(deploys, 300)

    def test_the_actions_name_the_ledger_before_anything_is_staged(self):
        actions = sr.actions_of(STEP, "sitting")
        first = next(i for i, a in enumerate(actions) if "redeploy its CURRENT" in a)
        self.assertEqual(first, 0)
        self.assertTrue(actions[0].startswith("First of all, while nothing is staged"))
        self.assertTrue(actions[1].startswith("Before begin, staged only"))


class NoFrame:
    def __init__(self, *a):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


if __name__ == "__main__":
    unittest.main()
