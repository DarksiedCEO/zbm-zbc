"""Round 21, item C (J1, J8, J18): the admission run judges the deployments of an export as the sitting does: whose they are, not gone, not older,
running. After a real sitting 1; the real commands. Synthetic data only."""
import ast
import copy
import datetime as dt
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import evidence_table as E  # noqa: E402
import test_gate5_runner2_round19_end as end  # noqa: E402
import test_gate5_runner2_round20_running as run20  # noqa: E402

refused, svc = end.refused, end.svc
STATUS, SAID = run20.STATUS, run20.SAID
TWELVE = sorted(run20.LAST)


class Admission(end.Admission):
    """The two exports of an admission run: the one its plan is frozen from and the one of its baseline."""

    def left(self, name):
        return svc(self.end, name)["latestDeployment"]

    def new(self, status="SUCCESS"):
        return {"id": str(uuid.uuid4()), "at": sr.stamp(dt.datetime.now(dt.timezone.utc)), "status": status}

    def shows(self, **deployments):
        return self.production(*[end.put(n.replace("_", "-"), "latestDeployment", d) for n, d in deployments.items()])

    def both(self, export, code):
        """The refusal at the freeze, and at the baseline of a run whose plan was frozen from good production."""
        self.assertEqual(self.freeze(export())[0], code)
        self.assertFalse(self.adm_plan.exists())
        self.assertEqual(self.close_baseline(self.d, export())[0], code)

    def setUp(self):
        super().setUp()
        self.assertIsNone(self.freeze(self.production())[0])
        self.d, self.good_plan = self.begun(), self.adm_plan

    def close_baseline(self, d, b):
        self.adm_plan = self.good_plan
        return super().close_baseline(d, b)

    def test_every_status_of_every_service(self):
        for name in TWELVE:
            for status, what in STATUS.items():
                want = SAID[what]
                if name not in ("ledger", "backup-trigger") and status not in ("SUCCESS", "CRASHED", "BUILDING", "SLEEPING"):
                    continue
                if want:
                    self.both(lambda: self.shows(**{name.replace("-", "_"): {**self.left(name), "status": status}}), want % (name, status))
        self.assertIsNone(self.freeze(self.production())[0])
        self.assertIsNone(self.close_baseline(self.d, self.production())[0])

    def test_all_twelve_down(self):
        """rt-revenant: the admission run was completed with every service crashed."""
        down = {n.replace("-", "_"): {**self.left(n), "status": "CRASHED"} for n in TWELVE}
        self.both(lambda: self.shows(**down), SAID["down"] % ("detection", "CRASHED"))

    def test_asleep_only_where_it_is_on(self):
        self.both(lambda: self.shows(seo={**self.left("seo"), "status": "SLEEPING"}), SAID["down"] % ("seo", "SLEEPING"))

    def test_whose_deployment_it_is(self):
        """J18: another service's id, an id of something else, the own id with another creation time, one id twice."""
        t = self.frozen["target"]
        other = {"id": self.left("ledger")["id"], "at": self.left("detection")["at"], "status": "SUCCESS"}
        for deployment, code in ((other, None), ({**self.left("detection"), "id": t["services"]["legal"]}, "READBACK_DEPLOYMENT_IDS_NOT_DISTINCT"),
                                 ({**self.left("detection"), "id": t["project_id"]}, "READBACK_DEPLOYMENT_IDS_NOT_DISTINCT"),
                                 ({**self.left("detection"), "at": "2026-12-01T00:00:00Z"}, "DEPLOYMENT_CREATED_AT_CHANGED:detection")):
            if code is None:
                self.both(lambda d=deployment: self.shows(detection=d), "READBACK_DEPLOYMENT_IDS_NOT_DISTINCT")
                self.both(lambda d=deployment: self.shows(detection=d, ledger=self.new()), "READBACK_ID_OF_OTHER_SERVICE:detection:ledger")
            else:
                self.both(lambda d=deployment: self.shows(detection=d), code)

    def test_gone_and_older(self):
        self.both(lambda: self.shows(seo=None), "DEPLOYMENT_GONE:seo")
        self.both(lambda: self.shows(seo={"id": str(uuid.uuid4()), "at": "2026-12-01T00:00:00Z", "status": "SUCCESS"}), "DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST:seo")

    def test_the_way_out_is_a_redeploy_and_a_new_export(self):
        """At the baseline of the run no new freeze is needed: the plan compares content, not deployments. Then the run goes to its end."""
        self.assertEqual(self.close_baseline(self.d, self.shows(ledger={**self.left("ledger"), "status": "CRASHED"}))[0], SAID["down"] % ("ledger", "CRASHED"))
        new = self.new()
        got, said = self.close_baseline(self.d, self.production(lambda b: end.put("ledger", "latestDeployment", {**new, "at": b["captured_at"]})(b)))
        self.assertIsNone(got)
        self.assertIn("deployment since sitting 1: ledger %s SUCCESS, was %s SUCCESS" % (new["id"], self.left("ledger")["id"]), said)
        self.assertIn("redeployed since the freeze: ledger", said)

    def test_the_change_of_a_status_is_named(self):
        """Two words that both mean running, where app sleeping is on: named, not refused."""
        now, was = ({"id": "i", "at": "2026-12-01T00:00:00Z", "status": s} for s in ("SLEEPING", "SUCCESS"))
        state = sr.chain_facts(sr.open_run(self.run, self.plan)[0].chain, "capacity")["end_state"]
        a, b = copy.deepcopy(state), copy.deepcopy(state)
        a["deployments"]["seo"], b["deployments"]["seo"] = now, was
        self.assertEqual(sr.changes_since(a, b), ["deployment since sitting 1: seo i SLEEPING, was i SUCCESS"])

    def test_the_keys_of_the_later_steps(self):
        """J8: what the table of the checklist says about the admission run is what its real commands take."""
        rows = {r.split(" | ")[0][2:]: r.split(" | ")[2].rstrip(" |") for r in E.written().splitlines() if "(admission run)" in r}
        self.assertIsNone(self.close_baseline(self.d, self.production())[0])
        call = lambda *a: refused(self.call, *a, run=self.d, plan=self.adm_plan)  # noqa: E731
        with patch.object(sr, "confirm_decisions", lambda rows: {r["id"]: sr.decision_fp(r) for r in sr.decisions_obj()[1]}), patch.object(sr, "open_blockers", lambda n: []):
            self.assertIsNone(call("begin", "decisions"))
        self.assertIsNone(call("begin", "capacity"))
        capacity = {"measured_at": rs.captured_at(), "stores": end.STORES}
        self.assertEqual(call("close", "capacity", "--result", "PASS", "--evidence", self.ev({**capacity, "end_state_export": self.production()})), "CAPACITY_SCHEMA")
        for k in capacity:
            self.assertIsNotNone(call("close", "capacity", "--result", "PASS", "--evidence", self.ev({x: y for x, y in capacity.items() if x != k})))
        self.assertIsNone(call("close", "capacity", "--result", "PASS", "--evidence", self.ev(capacity)))
        self.assertIsNone(call("begin", "admission"))
        good = rs.att("admission", self.d)
        for k in good:
            self.assertIsNotNone(call("close", "admission", "--result", "PASS", "--evidence", self.ev({x: y for x, y in good.items() if x != k})))
        self.assertIsNone(call("close", "admission", "--result", "PASS", "--evidence", self.ev(good)))
        self.assertEqual(rows, {"baseline (admission run)": E.EXPORT, "capacity (admission run)": E.keys(capacity), "admission (admission run)": E.keys(good)})
        self.assertEqual(sr.status(self.d)["run"], "ADMISSION_RUN_COMPLETE")


for _n in [n for n in dir(end.Admission) if n.startswith("test") and n not in vars(Admission)]:
    setattr(Admission, _n, None)
del _n


class OneJudgement(unittest.TestCase):
    def test_no_other_function_compares_deployments(self):
        """Who asks whether a deployment is older, gone or running: a second copy of the rule is a new name here."""
        tree = ast.parse((TESTS.parents[1] / "deploy/gate5/sitting_runner.py").read_text())
        got = {}
        for f in tree.body:
            if isinstance(f, ast.FunctionDef):
                for n in ast.walk(f):
                    if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("not_older", "runs_now", "judge_deployments", "known_before"):
                        got.setdefault(n.func.id, set()).add(f.name)
        # commission_export_check asks it of the Ledger alone, before the one-shot: the other services need not run yet, so judge_deployments does not fit.
        self.assertEqual(got, {"not_older": {"deployment_rule", "judge_deployments"}, "runs_now": {"judge_deployments", "runs_the_plan", "commission_export_check"},
                               "judge_deployments": {"verify_facts", "since_sitting1"}, "known_before": {"verify_facts", "since_sitting1", "_begin", "deployed_by_nobody", "export_first", "deployed_and_running"}})  # _begin: how many deployments of Compliance the run knows (round 23, N15)
        # Round 28: export_first asks only at which place of the run Compliance stands. deployed_by_nobody asks who made a new deployment, never whether it is older, gone or running: it refuses nothing and lets nothing pass,
        # its answer is a question to a person, asked after verify_facts has judged the same file (round28_witness.MadeByNobody.test_the_rule_comes_before_the_question).
        nobody = next(f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "deployed_by_nobody")
        self.assertEqual([n for n in ast.walk(nobody) if isinstance(n, ast.Raise) or isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("need", "refused_with", "Refused")], [])


if __name__ == "__main__":
    unittest.main()
