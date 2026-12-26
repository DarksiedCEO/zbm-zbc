"""Round 28, C1 and C2 (D11 as Andre approved it on 2026-12-25; practice project: a Redeploy runs the start command of the deployment it repeats): the start command back to none is deployed too, and the close of
compliance-commission asks for that deployment. No sentence sends the operator to a blind redeploy of Compliance. Synthetic data only."""
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as cp  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as r2  # noqa: E402
import test_gate5_runner2_round19_ids as ids  # noqa: E402

STEP = "compliance-commission"
NOTHING, AGAIN, ELSEWHERE = "COMMISSION_NOTHING_DEPLOYED_AFTER_THE_ONE_SHOT", "COMMISSION_ONE_SHOT_WOULD_RUN_AGAIN", "COMMISSION_COMPLIANCE_ENDED_ELSEWHERE"


class TheSecondDeployment(ids.Walk):
    def judged(self, change=lambda row, ev, run: None):
        ev, run, now = self.at(STEP, "commission")
        change(ev["after_the_one_shot"], ev, run)
        with rs.before_the_merge():
            try:
                return None, sr.verify_facts("commission", ev, run.d, self.frozen, step=STEP, ctx=run, now=now), ()
            except sr.Refused as e:
                return str(e), None, e.more if hasattr(e, "more") else ()

    def test_the_honest_one_passes_and_is_recorded(self):
        no, (note, facts), _ = self.judged()
        self.assertIsNone(no)
        ev = self.at(STEP, "commission")[0]
        row = ev["after_the_one_shot"]
        self.assertIn("the start command back to none is deployed: Compliance ends at config.load again", note)
        self.assertEqual(facts["ids"], {"deployment": {"compliance": [row["deployment_id"], row["deployment_created_at"]]}})
        self.assertGreater(row["deployment_created_at"], ev["committed_at"])

    def test_the_one_shot_or_an_older_deployment_in_its_place(self):
        def seen(row, ev, run):  # the newest deployment of Compliance that the run knows: the one of before the step
            row.update(zip(("deployment_id", "deployment_created_at"), self.last(run, "compliance")[-1][1:], strict=True))

        def before_the_commit(row, ev, run):  # the one-shot's own deployment: made in this step, before its last commit
            row["deployment_created_at"] = (dt.datetime.fromisoformat(ev["committed_at"].replace("Z", "+00:00")) - dt.timedelta(milliseconds=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        def before_the_begin(row, ev, run):
            row["deployment_created_at"] = (self.begun(run, STEP) - dt.timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        for change in (seen, before_the_commit, before_the_begin):
            no, _, more = self.judged(change)
            self.assertEqual(no, NOTHING, change.__name__)
            text = json.dumps(cp.screen(no, more))
            self.assertIn("do not redeploy and do not restart Compliance", text)
            self.assertNotIn("once more", text)
            self.assertIn("Press Deploy", text)

    def test_what_it_runs_and_where_it_ended(self):
        for change, code in (({"start_command": "python compliance_commission.py"}, AGAIN), ({"start_command": ""}, AGAIN), ({"log_ends_at": "COMPLIANCE_COMMISSION_REFUSED; retain"}, AGAIN), ({"log_ends_at": "past config.load"}, ELSEWHERE),
                             ({"log_ends_at": None}, ELSEWHERE), ({"log_ends_at": "never started"}, ELSEWHERE), ({"deployment_id": "x"}, "READBACK_DEPLOYMENT_ID:compliance"), ({"deployment_created_at": "today"}, "DEPLOYMENT_CREATED_AT_INVALID:compliance"),
                             ({"more": 1}, "COMMISSION_SCHEMA")):
            no, _, more = self.judged(lambda row, ev, run, change=change: row.update(change))
            self.assertEqual(no, code, change)
            if code in (AGAIN, ELSEWHERE):
                self.assertIn("contact the coordinator", json.dumps(cp.screen(no, more)))
        for key in ("deployment_id", "deployment_created_at", "start_command", "log_ends_at", "captured_at"):
            self.assertEqual(self.judged(lambda row, ev, run, key=key: row.pop(key))[0], "COMMISSION_SCHEMA", key)
        ev, run, now = self.at(STEP, "commission")
        self.assertEqual(self.judged(lambda row, ev, run: row.update(captured_at=(now - dt.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")))[0].split(":")[0], "DEPLOYMENT_CREATED_AFTER_READBACK")

    def test_the_identity_of_an_id_of_another_place(self):
        run = self.at(STEP, "commission")[1]
        no = self.judged(lambda row, ev, r: row.update(deployment_id=run.m["target"]["project_id"]))[0]
        self.assertTrue(no.startswith("ID_IS_A_PROJECT_ID"), no)


class TheClose(r2.Base):
    def test_the_close_asks_for_it(self):
        """What the output alone proved before: the settings say none, and the newest deployment is still the one-shot."""
        whole = {**r2.commission(), "committed_at": rs.captured_at()}
        for change, code in (({}, NOTHING), ({"after_the_one_shot": {}}, None)):
            f = self.ev({**whole, **change})
            try:
                sr.load_evidence_full(f, STEP)
                got = None
            except sr.Refused as e:
                got = str(e)
            self.assertEqual(got, code)
        self.assertIn("Redeploy would run it again", cp.how_of(NOTHING))


class NoBlindRedeploy(unittest.TestCase):
    def said(self, *names):
        def judge(name):
            raise sr.Refused("SERVICE_NOT_RUNNING:" + name + ":CRASHED:REDEPLOY_AND_EXPORT_AGAIN")
        with self.assertRaises(sr.Refused) as no:
            sr.for_each(names, judge)
        return no.exception.more

    def test_whoever_is_told_to_deploy_compliance_is_told_to_look_first(self):
        self.assertFalse([x for x in self.said("legal", "seo") if "compliance" in x])
        line = next(x for x in self.said("compliance", "legal") if "compliance" in x)["compliance"]
        self.assertIn("Deployments, View logs, Details, Configuration, Deploy, Start command", line)
        self.assertIn("do not redeploy and do not restart it, contact the coordinator", line)

    def test_the_orders_of_the_step(self):
        actions = " ".join(sr.BY_NAME[STEP]["actions"])
        for words in ("press Deploy for the staged one-shot", "Do not press Redeploy or Restart", "Then stage the start command back to none and press Deploy for that as well (D11)", "the settings of the service do not"):
            self.assertIn(words, actions)
        self.assertNotIn("without deploying", actions)
        self.assertIn("Never Redeploy or Restart Compliance while its newest deployment is the one-shot", sr.next_of(STEP, None))
        self.assertIn("the settings go on showing the new ones", sr.NOTHING_BY_HAND)

    def test_the_decision_and_the_gate_say_the_same(self):
        decisions = (TESTS.parents[1] / "deploy/gate5/open_decisions.json").read_text()
        d11 = decisions[decisions.index('"D11-commission-mechanism"'):decisions.index('"D12-sitting-date"')]
        for words in ('"decided_by": "Andre, 2026-12-25;', "never by Redeploy", "stage the start command back to none and DEPLOY that change too", "its log ending at config.load"):
            self.assertIn(words, d11)
        self.assertIn("'staged changes; stage the start command back to none and Deploy that too: Compliance then ends at '", (TESTS.parents[1] / "deploy/gate5/phase_templates.py").read_text())


for _n in [n for n in dir(TheSecondDeployment) if n.startswith("test_") and n not in vars(TheSecondDeployment)]:
    setattr(TheSecondDeployment, _n, None)

if __name__ == "__main__":
    unittest.main()
