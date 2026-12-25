"""Round 23, N26 (rt-nemesis time_per_service): the screens of compliance-commission and portal offered committed_at as {service: time}, which their closes refuse; the refusal of capacity
spoke of "this step's close file", which was closed long before. Synthetic data only."""
import json
import sys
import unittest
import unittest.mock
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import evidence_table as E  # noqa: E402
import honest_operator as h  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as operator  # noqa: E402

FORM = "{service: time}"
ONE_TIME_ONLY = ("compliance-commission", "portal")
EACH = ("closed-configuration", "secret-commit", "routing", "owner-activation:ledger", "owner-activation:legal", "owner-activation:compliance", "owner-activation:finance",
        "owner-activation:seo", "control-activation")
STEPS = operator.STEPS


class WhatIsOffered(operator.Sitting):
    def test_every_form_a_screen_offers_is_taken_by_the_close(self):
        """A whole sitting: where the begin or status offers a time for each service, a file with one closes the step; where it is not offered, it is refused in words that fit."""
        offered, taken, how, real = [], [], {}, sr.refused_with

        def heard(code, more):
            if code == "COMMITTED_AT_SERVICES":
                how[step] = more
            return real(code, more)
        self.begin_a_sitting()
        self.enterContext(unittest.mock.patch.object(sr, "refused_with", heard))
        self.assertIsNone(self.command("init"))
        for step in STEPS:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if any(FORM in x for x in self.screen.splitlines() if '"before_you_commit"' in x):
                offered.append(step)
            if step in h.CLOSED_BY_BEGIN:
                continue
            self.assertEqual(FORM in sr.status(self.run)["open_step"].get("before_you_commit", ""), step in EACH and step != "secret-commit", step)
            ev = self.close_file(step)
            if step in ONE_TIME_ONLY + EACH and "committed_at" in ev:
                who = ev.get("staged_services") or ["client-portal" if step == "portal" else "compliance"]
                no = self.close(step, {**ev, "committed_at": dict.fromkeys(who, ev["committed_at"])})
                if no is None:
                    taken.append(step)
                    continue
                self.assertEqual((step in ONE_TIME_ONLY, no), (True, "COMMITTED_AT_SERVICES"), step)
            self.assertIsNone(self.close(step, ev), step)
        self.assertIn("SITTING1_COMPLETE", self.screen)
        self.assertEqual(how, {s: [{"how": "this step takes one time, not one for each service: the time just before its last commit"}] for s in ONE_TIME_ONLY})
        self.assertEqual(sorted(set(taken) | {"secret-commit"}), sorted(EACH))
        self.assertEqual(sorted(set(offered) | {"secret-commit"}), sorted(EACH))


class TheList(unittest.TestCase):
    def test_it_is_the_steps_whose_file_lists_the_services(self):
        """By the example files, which the real commands take."""
        lists = [s for s in (*EACH, *ONE_TIME_ONLY) if "staged_services" in json.loads((E.EXAMPLES / E.name_of(s, "close `--evidence`")).read_text())]
        self.assertEqual(lists, list(EACH))
        self.assertEqual(sr.TIME_FOR_EACH_STEPS, EACH)
        self.assertEqual(sorted(sr.COMMITTED_STEPS), sorted(EACH + ONE_TIME_ONLY))

    def test_what_a_refusal_over_deployments_says(self):
        def judge(name):
            raise sr.Refused("NOT_DEPLOYED_SINCE:x:" + name)
        for closing, says in ((None, False), ("portal", False), ("compliance-commission", False), ("merge", False), ("closed-configuration", True), ("routing", True)):
            with self.assertRaises(sr.Refused) as c:
                sr.for_each(["seo"], judge, closing)
            how = c.exception.more[0]["how"]
            self.assertEqual((FORM in how, "close file" in how), (says, says), closing)
            self.assertIn("deploy each of these once more", how)

    def test_who_names_its_step(self):
        """Capacity and the exports of a begin judge steps that are closed: they name none."""
        named = {}

        def seen(names, judge, closing=None):
            who = sys._getframe(1).f_code.co_name
            named[who] = closing
            if who == "judge_deployments":
                raise InterruptedError
            return []
        with unittest.mock.patch.object(sr, "for_each", seen):
            with unittest.mock.patch.object(sr, "ids_are_what_they_say", lambda *a: None):
                sr.deployments_rule(None, "routing", {}, None)
            with self.assertRaises(InterruptedError):  # what it does after for_each is not asked here
                sr.judge_deployments({"services": []}, None, {"kind": "sitting"})
            with unittest.mock.patch.object(sr, "last_changes", lambda *a: {}), unittest.mock.patch.object(sr, "health_read_before", lambda *a: ""):
                sr.runs_the_plan({"services": []}, {}, None)
        self.assertEqual(named, {"deployments_rule": "routing", "judge_deployments": None, "runs_the_plan": None})


if __name__ == "__main__":
    unittest.main()
