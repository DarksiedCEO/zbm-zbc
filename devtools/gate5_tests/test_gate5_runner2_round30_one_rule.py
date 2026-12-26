"""Round 30, item 5 (rt-counterfeit R29-CF1, -2, -3): ONE rule for `it was deployed and it runs`, read from one full export at the close of every step that changes a service. The whole sitting by the runner's own commands, on the
model production; every row of these tables is written by hand. Synthetic data only."""
import copy
import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as cp  # noqa: E402
import honest_operator as h  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

FOUR = {"detection", "ledger", "orchestrator", "stripe-gateway"}
ADMIN = {"coordinator", "observer", "backup-trigger"}
OWNERS = ("ledger", "legal", "compliance", "finance", "seo")
# step -> the services that must show a NEW deployment at its close
CHANGED = {
    "production-branch-repoint": set(), "merge": set(), "new-resources": set(), "closed-configuration": ADMIN | {"legal", "finance", "seo", "compliance"},
    "secret-commit": ADMIN | {"legal", "finance", "seo", "compliance", "ledger"}, "compliance-commission": {"compliance"}, "ledger-switch": {"ledger", "compliance"},
    "routing": FOUR | {"legal", "finance", "seo", "compliance"}, "owner-limits": {"ledger", "legal", "finance", "seo"}, **{"owner-activation:" + o: {o} for o in OWNERS}, "control-activation": {"coordinator", "observer"},
    "crash-notification": {"backup-trigger"}, "schedule-activation": {"backup-trigger"}, "portal": {"client-portal"}}
# service -> the first step at whose close it must run; before it CRASHED may stand there
# By hand: the closes between which a program may have ended. Legal, Finance and SEO still run at closed-configuration (measured with the real programs): their new tokens come with secret-commit.
CANNOT_RUN = {"legal": ("secret-commit", "owner-activation:legal"), "finance": ("secret-commit", "owner-activation:finance"), "seo": ("secret-commit", "routing"),
              "compliance": ("production-branch-repoint", "owner-activation:compliance"), "coordinator": ("new-resources", "control-activation"), "observer": ("new-resources", "control-activation"),
              "backup-trigger": ("new-resources", "schedule-activation"), "client-portal": ("production-branch-repoint", "portal")}
HEALTH_CHECK = {"ledger", "legal", "finance", "seo"}
NOTHING_TO_CLOSE = {"secret-provision"}


def service(ev, name):
    return next(s for s in ev["services"] if s["service"]["name"] == name)


def may_end(name, step):
    return name in CANNOT_RUN and o22.STEPS.index(CANNOT_RUN[name][0]) <= o22.STEPS.index(step) < o22.STEPS.index(CANNOT_RUN[name][1])


class EveryStep(seven.Base):
    def with_export(self, step, ev, change):
        """The files of a close whose export is changed: the nested one of the file, or the second file."""
        if step == "closed-configuration":
            ev = copy.deepcopy(ev)
            change(ev["converged_export"])
            return ev, None
        if step == "new-resources":
            ev = copy.deepcopy(ev)
            change(ev)
            return ev, None
        ex = copy.deepcopy(self.export_now)  # of this step, taken once: no time goes by between the cases
        change(ex)
        return ev, ex

    def walk(self, at_each):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in o22.STEPS:
            old = copy.deepcopy({n: e["latestDeployment"] for n, e in self.production.services.items()})
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step in h.CLOSED_BY_BEGIN or step in NOTHING_TO_CLOSE:
                continue
            ev = self.close_file(step)
            self.export_now = self.close_export()
            if step in CHANGED:
                at_each(step, ev, old)
            self.assertIsNone(self.close(step, ev), step)

    def refused(self, step, ev, change, code, name):
        ev, ex = self.with_export(step, ev, change)
        got = self.close(step, ev, export=ex)
        self.assertIsNotNone(got, (step, name))
        self.assertRegex(got, code, (step, name))
        self.assertIn(name, got)

    def test_a_changed_service_that_failed_or_was_not_deployed(self):
        cases = []

        def at_each(step, ev, old):
            for name in sorted(CHANGED[step]):
                ends = may_end(name, step)
                for word in ("FAILED", "SKIPPED", "REMOVED", "SLEEPING", "BUILDING", "CRASHED"):
                    if ends and word == "CRASHED" or ends and word == "FAILED" and name in HEALTH_CHECK or word == "CRASHED" and step == "crash-notification":
                        continue  # what may stand there: test_what_may_stand
                    with self.subTest(step=step, name=name, word=word):
                        code = "THE_EXPORT_SHOWS_NO_CRASH" if step == "crash-notification" else "^(SERVICE_NOT_RUNNING|SERVICE_NOT_RUNNING_YET|COMPLIANCE_[A-Z_]+)"
                        ev2, ex = self.with_export(step, ev, lambda e, name=name, word=word: service(e, name)["latestDeployment"].update(status=word))
                        got = self.close(step, ev2, export=ex)
                        self.assertRegex(str(got), code)
                        cases.append((step, name, word))
                typed = step in ("compliance-commission", "crash-notification", "schedule-activation", "control-activation") or step.startswith("owner-activation:") or step in ("secret-commit", "routing") and name in FOUR or step == "closed-configuration" and name in ADMIN
                with self.subTest(step=step, name=name, what="the deployment of before the step"):
                    self.refused(step, ev, lambda e, name=name: service(e, name).update(latestDeployment=copy.deepcopy(old[name])),
                                 "^(NOT_DEPLOYED|THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT)" if typed else "^NOT_DEPLOYED", name)
                    if not str(self.told).count("THE_EXPORT_SHOWS") and not typed:
                        self.assertIn("press Deploy for it", json.dumps(self.told))
                with self.subTest(step=step, name=name, what="none at all"):
                    self.refused(step, ev, lambda e, name=name: service(e, name).update(latestDeployment=None), "^(NOT_DEPLOYED|THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT|DEPLOYMENT_GONE)", name)
        self.walk(at_each)
        self.assertGreater(len(cases), 120)

    def test_what_may_stand(self):
        """The program of a service that cannot run yet ended by itself, and the sitting goes on to its end; the record says that it is no proof."""
        seen = set()

        def at_each(step, ev, old):
            for name, e in self.production.services.items():
                if may_end(name, step) and e["latestDeployment"] is not None and name != "client-portal":
                    e["latestDeployment"]["status"] = "CRASHED"
                    seen.add(name)
                elif e["latestDeployment"] is not None and not (step == "crash-notification" and name == "backup-trigger"):
                    e["latestDeployment"]["status"] = "SUCCESS"
            if step in ("closed-configuration", "new-resources"):
                for s in (ev["converged_export"] if step == "closed-configuration" else ev)["services"]:
                    s["latestDeployment"] = copy.deepcopy(self.production.services[s["service"]["name"]]["latestDeployment"])
        self.walk(at_each)
        self.assertEqual(seen, set(CANNOT_RUN) - {"client-portal"})
        said = [r["note"] for r in self.chain() if r["step"] == "secret-commit" and r["status"] == "PASS"][0]
        self.assertIn("coordinator (CRASHED, which is no proof that it works: it cannot run yet)", said)

    def test_a_service_the_step_did_not_change(self):
        """It is named; where the next step needs it, the close waits."""
        needed = {"production-branch-repoint": set(), "secret-commit": {"ledger"}}
        looked = []

        def at_each(step, ev, old):
            if step not in needed and step not in ("ledger-switch", "crash-notification"):
                return
            name, word = "detection", "CRASHED"
            if step == "crash-notification":
                name = "observer"  # schedule-activation needs it
                self.refused(step, ev, lambda e: service(e, name)["latestDeployment"].update(status=word), "^SERVICE_NOT_RUNNING", name)
            elif step == "ledger-switch":
                self.production.services[name]["latestDeployment"]["status"] = word
                looked.append(step)
        self.walk_until_refused(at_each)
        note = [r["note"] for r in self.chain() if r["step"] == "ledger-switch" and r["status"] == "PASS"][0]
        self.assertIn("LOOK at these, which this step did not change and which do not run: detection CRASHED", note)
        self.assertEqual(looked, ["ledger-switch"])

    def walk_until_refused(self, at_each):
        def each(step, ev, old):
            at_each(step, ev, old)
            if step == "routing":
                self.assertEqual(self.production.services["detection"]["latestDeployment"]["status"], "SUCCESS")  # deployed anew there
        self.walk(each)


class TheTables(unittest.TestCase):
    def test_every_step_that_changes_a_service_has_a_row(self):
        self.assertEqual(set(sr.NEW_DEPLOYMENT), set(CHANGED))
        self.assertLessEqual(set(sr.STEP_CHANGES), set(sr.NEW_DEPLOYMENT))
        phases = {p["name"].replace("new-empty-resources", "new-resources") for p in sr.templates()["phases"] if p.get("operations")}
        self.assertLessEqual(phases, {s.partition(":")[0] for s in CHANGED})  # a new phase with operations needs a row
        self.assertEqual(set(rs.TWO_FILES), set(CHANGED) - {"new-resources", "closed-configuration"})
        self.assertEqual(set(sr.CLOSE_TAKES_AN_EXPORT), set(rs.TWO_FILES))
        self.assertEqual(sr.CANNOT_RUN, CANNOT_RUN)

    def test_the_three_that_run_at_closed_configuration(self):
        """Measured with the real programs: ended there, they have failed; ended after secret-commit, it is as the plan wants it."""
        for name in ("legal", "finance", "seo"):
            self.assertEqual([may_end(name, step) for step in ("production-branch-repoint", "merge", "closed-configuration", "secret-commit")], [False, False, False, True], name)

    def test_the_sentences(self):
        for code, words in (("CLOSE_EXPORT_REQUIRED", "--production-export"), ("THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT:legal", "copied right"), ("THE_EXPORT_SHOWS_NO_CRASH:backup-trigger:SUCCESS", "crash")):
            self.assertIn(words, cp.how_of(code) or "", code)


class TheSecondFile(seven.Base):
    def test_missing_old_foreign_or_used(self):
        step = "owner-limits"
        self.up_to(step)
        before = self.close_export()
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        self.assertEqual(self.command("close", step, "--result", "PASS", "--evidence", self.given(ev)), "CLOSE_EXPORT_REQUIRED")
        self.assertEqual(self.close(step, ev, export=before), "CLOSE_EXPORT_NOT_FRESH")
        staged = self.close_export()
        service(staged, "legal")["stagedChanges"] = ["PORT"]
        self.assertRegex(self.close(step, ev, export=staged), "STAGED")
        other = self.close_export()
        service(other, "legal")["service"]["id"] = rs.deployment_id()
        self.assertRegex(self.close(step, ev, export=other), "NOT_PLAN_TARGET|SERVICE")
        ex = self.close_export()
        self.assertIsNone(self.close(step, ev, export=ex))
        shown = {n: i for r in self.chain() if (r["step"], r["status"]) == (step, "PASS") for n, (i, _) in r["facts"]["ids"]["deployment"].items()}
        self.assertEqual(shown, {s["service"]["name"]: s["latestDeployment"]["id"] for s in ex["services"] if s["latestDeployment"]})
        nxt = "owner-activation:ledger"
        self.assertIsNone(self.begin(nxt, self.files(nxt)))
        self.assertIsNotNone(self.close(nxt, self.close_file(nxt), export=ex))

    def test_the_begin_says_it(self):
        step = "owner-limits"
        self.up_to(step)
        self.assertNotIn("the_close_takes_two_files", self.screen)
        self.assertIsNone(self.begin(step, self.files(step)))
        self.assertIn("the_close_takes_two_files", self.screen)


if __name__ == "__main__":
    unittest.main()
