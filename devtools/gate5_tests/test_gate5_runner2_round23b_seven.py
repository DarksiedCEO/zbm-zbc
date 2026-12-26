"""Round 23, N14 (rt-revenant f1_old_deployments) and N15 (f2_guard_rows): the close of closed-configuration wants a new deployment of all seven services, listed as staged or
not; the guard has a row for every deployment of Compliance the run knows. Whole sittings by the runner's own commands (honest_operator). Synthetic data only."""
import copy
import json
import sys
import types
import unittest
import uuid
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402

SEVEN = ["backup-trigger", "compliance", "coordinator", "finance", "legal", "observer", "seo"]
CLOSED, COMMIT, SHOT = "closed-configuration", "secret-commit", "compliance-commission"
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
        for words in ("no second commit", "may be CRASHED", "a Redeploy repeats the start command that this page shows", "contact the coordinator, he says which staged change you press Deploy for"):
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


class EveryRow(Base):
    def known(self, export):
        """The ids of Compliance's deployments in the records of the run and the plan, read from the files, and in this export."""
        ids = {json.loads(self.plan.read_text())["seen_at_freeze"].get("compliance", [None])[0]}
        for r in self.chain():
            ids.add((((r["facts"] or {}).get("ids") or {}).get("deployment") or {}).get("compliance", [None])[0])
        return {i for i in ids | {(service(export, "compliance")["latestDeployment"] or {}).get("id")} if i}

    def test_both_begins(self):
        for step in (COMMIT, SHOT):
            with self.subTest(step):
                rs.restart(self)
                self.up_to(step)
                self.production.deploy("compliance")  # Railway, by itself or after the commit
                (_, guard), (_, export) = self.files(step)
                n = len(self.known(export))
                self.assertGreaterEqual(n, 2)
                self.assertGreaterEqual(len(guard["compliance_deployments"]), n)
                newest = guard["compliance_deployments"][0]
                for rows in range(1, n):
                    short = {**guard, "compliance_deployments": [newest] * rows}
                    got, more = self.more("begin", step, "--evidence", self.ev(short), "--production-export", self.ev(export))
                    self.assertEqual(got, "GUARD_HAS_FEWER_ROWS_THAN_COMPLIANCE_HAS_DEPLOYMENTS:%d_OF_%d" % (rows, n))
                    rows_named = [x for x in more[:-1] if "before_anything_else" not in x]  # round 29: the first line of the begin with the one-shot staged
                    self.assertEqual({x["compliance_deployment"] for x in rows_named}, self.known(export))
                    self.assertIn("REMOVED", more[-1]["how"])
                    self.assertEqual((self.state()[1], step in {r["step"] for r in self.chain()}), (False, False))
                gone = {"deployment_status": "REMOVED", "stopped_at": "config.load"}  # one that Railway does not list any more
                self.assertIsNone(self.begin(step, [("--evidence", {**guard, "compliance_deployments": [newest] + [gone] * (n - 1)}), ("--production-export", export)]))

    def test_an_id_of_a_refused_file_does_not_count(self):
        """An export that is refused shows a deployment nobody knows: the next, right pair needs no row for it."""
        self.up_to(COMMIT)
        (_, guard), (_, export) = self.files(COMMIT)
        n = len(self.known(export))
        exact = {**guard, "compliance_deployments": guard["compliance_deployments"][:1] + [{"deployment_status": "REMOVED", "stopped_at": "config.load"}] * (n - 1)}
        bad = copy.deepcopy(export)
        service(bad, "compliance")["latestDeployment"].update(id=str(uuid.uuid4()))
        service(bad, "legal")["variableNames"].append("NOT_PLANNED")
        self.assertIsNotNone(self.begin(COMMIT, [("--evidence", exact), ("--production-export", bad)]))
        self.assertIsNone(self.begin(COMMIT, [("--evidence", exact), ("--production-export", export)]))

    def test_none_where_none_is_known(self):
        guard, export = {"compliance_deployments": []}, {"services": [{"service": {"name": "compliance"}, "latestDeployment": None}]}
        run = types.SimpleNamespace(m=None, chain=[])
        self.assertIsNone(sr.every_compliance_row(guard, export, run))
        export["services"][0]["latestDeployment"] = {"id": "A", "at": "2026-12-01T00:00:00.000000Z", "status": "CRASHED"}
        with self.assertRaisesRegex(sr.Refused, ":0_OF_1$"):
            sr.every_compliance_row(guard, export, run)


for _c in (AllSeven, EveryRow, Base):
    for _n in [n for n in dir(_c) if n.startswith("test_") and n not in vars(_c)]:
        setattr(_c, _n, None)
del _c

if __name__ == "__main__":
    unittest.main()
