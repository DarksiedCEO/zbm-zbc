"""Round 25, what `status` says and what a command does come from one rule. Whole sittings by the runner's own commands (honest_operator). Synthetic data only."""
import copy
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as c  # noqa: E402
import honest_operator  # noqa: E402
import runner2_support as rs  # noqa: E402
from table_pins import K  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402


REAL_WRITER = sr.run_writer_process


class TooLate(seven.Base):
    """rt-nemesis NEM-3: after the deadline status asked for the actions and the close forbade them."""

    def now(self):
        sr._reset_snapshot()
        return sr.status(self.run)

    def walk(self, step, hours, code):
        self.up_to(step)
        self.assertNotIn("too_late", self.now())
        self.assertIsNone(self.begin(step, self.files(step)))
        st = self.now()
        self.assertIn("perform the actions that are not done yet", st["open_step"]["next"])
        self.assertTrue(st["open_step"]["actions"])
        self.assertNotIn("too_late", st)
        ev = self.close_file(step)
        self.production.wait(hours=hours)
        st = self.now()
        self.assertEqual((st["stopped"], st["too_late"]["step"], st["too_late"]["code"], st["open_step"]["actions"]), (False, step, code, []))
        self.assertNotIn("perform the actions", st["open_step"]["next"])
        self.assertIn("do none of the actions that are not done yet", st["open_step"]["next"])
        self.assertIn("oordinator", st["open_step"]["next"])
        self.assertEqual(self.close(step, ev), code)

    def test_the_first_due(self):
        self.walk("control-activation", 17, "FIRST_DUE_IN_PAST")

    def test_a_run_that_can_no_longer_be_completed(self):
        """Round 26, rt-nemesis NEM-4: 22 hours after closed-configuration no step that starts once is begun any more, status says so before every step, and the begin of any other step warns."""
        for step in ("secret-provision", "compliance-commission"):
            rs.restart(self)
            self.up_to(step)
            self.assertNotIn("too_late", self.now())
            before = self.state()
            self.production.wait(hours=22)
            self.assertEqual((self.now()["too_late"]["code"], self.now()["too_late"]["step"]), ("FIRST_DUE_IN_PAST", step))
            self.assertEqual((self.begin(step, self.files(step)), self.state()), ("FIRST_DUE_IN_PAST", before))
            self.assertIn("do not begin this step", str(self.told))
            self.assertIn("ontact the coordinator", str(self.told))
        rs.restart(self)
        self.up_to("ledger-switch")
        self.production.wait(hours=22)
        self.assertIsNone(self.begin("ledger-switch", self.files("ledger-switch")))
        self.assertIn("this_run_cannot_be_completed_any_more", self.screen)
        self.assertIn("this_run_cannot_be_completed_any_more", self.now()["too_late"])
        self.assertEqual(self.now()["open_step"]["actions"], [])  # round 27: one voice

    def test_the_six_hours(self):
        self.walk("closed-configuration", 7, "BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY")

    def test_before_the_step_is_begun(self):
        step = "control-activation"
        self.up_to(step)
        self.production.wait(hours=17)
        st = self.now()
        self.assertEqual((st["too_late"]["step"], st["too_late"]["code"]), (step, "FIRST_DUE_IN_PAST"))
        self.assertNotIn("open_step", st)
        self.assertEqual(self.begin(step, self.files(step)), "FIRST_DUE_IN_PAST")


class FromTheList(seven.Base):
    """rt-nemesis NEM-2: committed_at taken from the list of deployments ended in orders to deploy healthy services again."""

    def second_file(self, step):
        """Round 30: production as the close shows it, for the closes that take it beside their own file."""
        return ["--production-export", self.ev(self.close_export())] if step in rs.TWO_FILES else []

    def newest(self):
        return max(e["latestDeployment"]["at"] for e in self.production.services.values() if e["latestDeployment"])

    def test_a_whole_sitting(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        refused, shown, unseen = [], [], {}
        for step in o22.STEPS:
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step in honest_operator.CLOSED_BY_BEGIN:
                continue
            ev = self.close_file(step)
            if "committed_at" in ev:
                if step != "secret-commit":  # there is nothing to commit there in this walk
                    got, more = self.more("close", step, "--result", "PASS", "--evidence", self.ev({k: v for k, v in ev.items() if k != "committed_at"}))
                    self.assertEqual(got, "COMMITTED_AT_REQUIRED")
                    self.assertIn("Never take it from the list of deployments", more[-1]["how"])
                    self.assertEqual(c.with_how(got, more), more)  # no second sentence that says the opposite
                # Round 30: every close shows the deployments of its step.
                before = self.state()
                got, more = self.more("close", step, "--result", "PASS", "--evidence", self.ev({**ev, "committed_at": self.newest()}), *self.second_file(step))
                if step == "compliance-commission":  # its readback asks for the order first
                    self.assertEqual(got, "COMMITTED_AT_AFTER_THE_READBACK")
                else:
                    self.assertTrue(got.startswith("COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:"), (step, got))
                    self.assertIn("Do not deploy anything for this", more[0]["how"])
                self.assertNotIn("deploy_once_more", str(more))
                self.assertEqual(self.state(), before)
                refused.append(step)
                shown.append(step)  # round 27 (rt-counterfeit R26-CF2): at every close with a commit, also where the file shows some deployments
            self.assertIsNone(self.close(step, ev), step)
            self.assertEqual("look_at_committed_at" in self.screen, step in shown, step)
            self.assertIn("The copy after every step", self.screen.splitlines()[-1], step)  # round 27: the last line of every PASS
            if step in shown:
                line = next(json.loads(x) for x in self.screen.splitlines() if x.startswith('{"look_at_committed_at"'))
                unseen[step] = line.get("this_file_shows_no_deployment_of", [])
        self.assertEqual(refused, shown)
        self.assertEqual(shown, list(K.sitting_runner.COMMITTED_STEPS))
        # Round 30: before, eleven closes passed without showing a deployment of what they changed. The client portal has no source, and so no deployment, before its own step.
        self.assertEqual({k: v for k, v in unseen.items() if v}, {"secret-commit": ["client-portal"]})

    def walk_with(self, times, before=lambda: None, refused=None):
        """A sitting whose control-activation gives committed_at = times(its close file); begun capacity and its close file come back. refused: since round 30 the close of the step itself refuses these times;
        then the true time is given."""
        step = "control-activation"
        self.up_to(step)
        self.assertIsNone(self.begin(step, self.files(step)))
        before()
        ev = self.close_file(step)
        typed = {**ev, "committed_at": times(ev)}
        if refused is not None:
            known = self.state()
            self.assertRegex(str(self.close(step, typed)), refused)
            self.assertEqual(self.state(), known)
            typed = ev
        self.assertIsNone(self.close(step, typed))
        for s in o22.STEPS[o22.STEPS.index(step) + 1:o22.STEPS.index("capacity")]:
            self.assertIsNone(self.begin(s, self.files(s)), s)
            self.assertIsNone(self.close(s, self.close_file(s)), s)
        self.assertIsNone(self.begin("capacity", self.files("capacity")))
        return self.close_file("capacity")

    def at(self, name):
        return self.production.services[name]["latestDeployment"]["at"]

    def test_capacity_orders_no_deployment_for_a_copied_time(self):
        """Coordinator, 2026-12-25: where the export shows the creation times, those count. Copied as the list shows it, in whole seconds. Copied exactly: round 30, refused by the close of the step itself."""
        self.walk_with(lambda ev: max(self.at("coordinator"), self.at("observer")), refused="^COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:")
        for copy_of in (lambda ev: self.at("coordinator")[:19] + "Z",):
            rs.restart(self)
            ev = self.walk_with(copy_of)
            self.assertIsNone(self.close("capacity", ev))
            self.assertNotIn("deploy_once_more", self.screen)
            for text in (self.screen, self.chain()[-1]["note"]):  # round 26 (CF1): on the screen and in the record, whichever of the two it was
                self.assertRegex(text, "LOOK at [a-z, ]*coordinator[a-z, ]* of control-activation")

    def test_a_deployment_of_before_the_commit(self):
        """Round 26, rt-counterfeit CF1: the observer was deployed after the begin and before the commit, and its time was copied: exactly, in whole seconds, or for itself alone. Never a silent PASS."""
        step, own = "control-activation", {}

        def early():
            began = next(r["at"] for r in self.chain() if (r["step"], r["status"]) == (step, "UNKNOWN"))
            return sr.stamp(dt.datetime.fromisoformat(began) + dt.timedelta(seconds=3))[:19] + ".412000Z"

        def typed(how):
            def times(ev):
                own["at"], true = early(), ev["committed_at"]
                self.assertLess(own["at"], true)
                self.production.services["observer"]["latestDeployment"].update(id="00000000-0000-4000-8000-00000000abcd", at=own["at"])
                ev["supervisor_logs"]["observer"].update(deployment_id="00000000-0000-4000-8000-00000000abcd", deployment_created_at=own["at"])  # option B: its log is that deployment's
                return {"true": true, "exact": own["at"], "second": own["at"][:19] + "Z", "each": {"coordinator": true, "observer": own["at"][:19] + "Z"}}[how]
            return times
        # Round 30: the close of the step shows the deployment, so it refuses there; only a copy in whole seconds, which can be an honest commit, comes to the end of the sitting.
        for how, want in (("true", "^NOT_DEPLOYED_SINCE:control-activation:observer$"), ("exact", "^COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:observer$"), ("second", None), ("each", None)):
            rs.restart(self)
            if want is not None:
                self.up_to(step)
                self.assertIsNone(self.begin(step, self.files(step)))
                ev = self.close_file(step)
                known = self.state()
                self.assertRegex(str(self.close(step, {**ev, "committed_at": typed(how)(ev)})), want, how)
                self.assertEqual(self.state(), known, how)
                continue
            ev = self.walk_with(typed(how))
            self.assertIsNone(self.close("capacity", ev), how)
            for text in (self.screen, self.chain()[-1]["note"]):
                self.assertRegex(text, "LOOK at [a-z, ]*observer of control-activation", how)
            self.assertIn("rolled back", self.screen)

    def test_a_time_for_each_service(self):
        """Round 26 (rt-mutagen R25-MUT-2, MUT-6): one time for each service. Round 27 (rt-labyrinth R26-LAB-1): a time that is the one of ANY service's deployment is a copy, for whichever service it was typed: it counts for nothing, and the service it was typed for is to be looked at."""
        step = "control-activation"
        for which in ("another's", "its own"):
            rs.restart(self)
            self.up_to(step)
            self.assertIsNone(self.begin(step, self.files(step)))
            self.close_file(step)  # committed, and both deployed
            self.production.wait(seconds=30)
            self.production.deploy("observer")  # Railway deploys the observer once more
            ev = self.close_file(step, again=True)
            one, two = self.at("coordinator"), self.at("observer")
            self.assertLess(one, two)
            before = sr.stamp(dt.datetime.fromisoformat(two) - dt.timedelta(seconds=1))
            typed = {"coordinator": two if which == "another's" else one, "observer": before}
            self.assertRegex(str(self.close(step, {**ev, "committed_at": typed})), "^COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:", which)  # round 30: at the close of the step
            self.assertIsNone(self.close(step, ev if which == "another's" else {**ev, "committed_at": {**typed, "coordinator": one[:19] + "Z"}}), which)
            for s in o22.STEPS[o22.STEPS.index(step) + 1:o22.STEPS.index("capacity")]:
                self.assertIsNone(self.begin(s, self.files(s)), s)
                self.assertIsNone(self.close(s, self.close_file(s)), s)
            self.assertIsNone(self.begin("capacity", self.files("capacity")))
            self.assertIsNone(self.close("capacity", self.close_file("capacity")))
            if which == "its own":
                self.assertRegex(self.screen, "LOOK at coordinator of control-activation")

    def test_the_same_second_is_asked_at_the_close(self):
        """CF2: where the close file shows the deployment, an exact copy refuses; the same second may be an honest commit: the services are named before the question."""
        step = "closed-configuration"
        self.up_to(step)
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        at = o22.service(ev["converged_export"], "legal")["latestDeployment"]["at"]
        self.assertIsNone(self.close(step, {**ev, "committed_at": at[:19] + "Z"} if at[20:26] != "000000" else ev))
        self.assertIn("in_the_same_second_railway_made_the_deployment_of", self.screen)
        self.assertIn("legal", self.screen.split("in_the_same_second_railway_made_the_deployment_of")[1][:200])
        self.assertIn("rolled back", self.screen)

    def test_the_comparison(self):
        for given, made, want in (("2026-12-28T10:00:05Z", "2026-12-28T10:00:05.000000Z", "exact"), ("2026-12-28T02:00:05-08:00", "2026-12-28T10:00:05.412000Z", "second"),
                                  ("2026-12-28T10:00:05.100000Z", "2026-12-28T10:00:05.412000Z", None), ("2026-12-28T10:00:05.412Z", "2026-12-28T10:00:05Z", "second"),
                                  ("2026-12-28T10:00:06Z", "2026-12-28T10:00:05.999000Z", None)):
            self.assertEqual(sr.same_moment(given, made), want, (given, made))

    def test_the_operator_is_told_what_the_runner_cannot_know(self):
        ev = self.walk_with(lambda ev: max(self.at("coordinator"), self.at("observer"))[:19] + "Z")
        self.assertIsNone(self.close("capacity", ev))
        self.assertIn("LOOK at ", self.screen)
        self.assertIn("of control-activation: committed_at of this step is the time of a deployment, to the second", self.screen)
        self.assertIn("deploy only that one once more", self.screen)

    def test_a_deployment_of_before_the_step_still_refuses(self):
        """The begin of the step stays the limit, whatever committed_at says."""
        ev = self.walk_with(lambda ev: self.at("observer")[:19] + "Z")
        old = copy.deepcopy(ev)
        began = next(r["at"] for r in self.chain() if (r["step"], r["status"]) == ("control-activation", "UNKNOWN"))
        o22.service(old["end_state_export"], "coordinator")["latestDeployment"].update(id="00000000-0000-4000-8000-00000000abcd", at=sr.canonical_instant(began))
        got, _ = self.more("close", "capacity", "--result", "PASS", "--evidence", self.ev(old))
        self.assertEqual(got, "NOT_DEPLOYED_SINCE:control-activation:coordinator")

    def test_a_time_that_nothing_shows_is_no_copy(self):
        """A later committed_at that is no deployment's time still counts as the commit: nothing here says that it is wrong. Round 30: said at the close of the step, no longer at the end of the sitting."""
        self.walk_with(lambda ev: sr.stamp(dt.datetime.fromisoformat(self.at("observer")) + dt.timedelta(seconds=5)), refused="^(NOT_DEPLOYED_SINCE:control-activation:|COMMITTED_AT_)")


class Orders(seven.Base):
    """rt-inquisitor INQ-1, INQ-2, INQ-3 and rt-nemesis NEM-4: what the screen orders is followed to its end."""

    def test_a_volume_is_never_enlarged(self):
        """On the lost-run list: nothing is ended by it, and the step cannot be closed."""
        self.up_to("capacity")
        self.assertIsNone(self.begin("capacity", self.files("capacity")))
        ev = self.close_file("capacity")
        ev["stores"]["legal"]["available_bytes"] = 1000
        got, more = self.more("close", "capacity", "--result", "PASS", "--evidence", self.ev(ev))
        self.assertEqual(got, "CAPACITY_HOLD:legal:NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP")
        self.assertIn("do NOT enlarge the volume", str(more))
        self.assertNotIn("close again", str(more))
        self.assertIn("call the coordinator", str(more))
        self.assertIs(self.state()[1], False)
        self.production.rehearsal.state["volumes"]["legal"]["sizeMB"] = 10000  # why: whoever does it all the same
        self.assertEqual(self.close("capacity", self.close_file("capacity", again=True)), "VOLUME_FACTS:legal")

    def test_a_close_after_midnight(self):
        self.enterContext(rs.parsed_once())
        self.begin_a_sitting(at=dt.datetime(2026, 12, 29, 6, 0, tzinfo=dt.timezone.utc))
        self.assertIsNone(self.command("init"))
        step = "closed-configuration"
        for s in o22.STEPS[:o22.STEPS.index(step)]:
            self.assertIsNone(self.begin(s, self.files(s)), s)
            if s != "decisions":
                self.assertIsNone(self.close(s, self.close_file(s)), s)
        midnight = dt.datetime(2026, 12, 29, 8, 0, tzinfo=dt.timezone.utc)
        self.production.wait(seconds=(midnight - self.production.at).total_seconds() - 600)
        self.assertIsNone(self.begin(step, self.files(step)))
        self.assertIn('"BACKUP_FIRST_DUE_UTC_SECONDS_of_observer": 1798542000', self.screen)  # 2026-12-29T11:00Z
        self.assertIn('"right_if_you_close_before": "2026-12-29T00:00:00-08:00"', self.screen)
        ev = self.close_file(step)
        self.assertEqual(ev["backup_first_due_utc_seconds"], 1798542000)
        self.production.wait(minutes=12)
        got, more = self.more("close", step, "--result", "PASS", "--evidence", self.ev(ev))
        self.assertEqual((got, more[0]["it_must_be"]), ("FIRST_DUE_INVALID", 1798628400))
        self.assertIn("set BACKUP_FIRST_DUE_UTC_SECONDS=1798628400 on observer, commit, deploy observer", more[0]["how"])
        got, more = self.more("close", step, "--result", "PASS", "--evidence", self.ev({**ev, "backup_first_due_utc_seconds": 1798628400}))  # only the file
        self.assertEqual((got, more[0]["it_must_be"]), ("CONVERGE_FIRST_DUE_NOT_READ_BACK", "1798628400"))
        self.assertIn("exporting again does not help", more[0]["how"])
        self.assertIn("set BACKUP_FIRST_DUE_UTC_SECONDS=1798628400 on observer", more[0]["how"])
        at = sr.stamp(self.production.at)  # as it says
        self.production.wait(seconds=5)
        self.production.deploy("observer")
        new = self.close_file(step, again=True)
        times = {n: at if n == "observer" else ev["committed_at"] for n in new["staged_services"]}
        self.assertIsNone(self.close(step, {**new, "committed_at": times}))

    def staged(self, export, names, live):
        """The export with these names staged; live: also live already."""
        out = copy.deepcopy(export)
        for x in names:
            s = o22.service(out, x.split(".")[0])
            s["staged"], s["stagedChanges"] = True, sorted({*s["stagedChanges"], x.split(".")[1]})
            if not live:
                s["variableNames"] = [v for v in s["variableNames"] if v != x.split(".")[1]]
        out["environment"]["staged"] = bool(names)
        return out

    def test_nothing_is_staged_over_what_the_writer_wrote(self):
        step = "secret-commit"
        self.up_to(step)
        written = sorted(sr.chain_facts(self.chain(), "secret-provision")["completed_names"])
        live, rest = [x for x in written if x.startswith("compliance.")], [x for x in written if not x.startswith("compliance.")]
        self.assertGreater(len(live), 3)
        (_, guard), (_, export) = self.files(step)

        def begin_with(e):
            code, lines = self.more("begin", step, "--evidence", self.ev(guard), "--production-export", self.ev(e))
            self.assertEqual(lines[0], {"before_anything_else": sr.NAMES_ARE_STAGED})  # round 30: first of all that nothing staged may be deployed or discarded
            return code, lines[1:]
        before = self.state()
        got, more = begin_with(self.staged(export, rest, False))  # a part was committed
        self.assertTrue(got.startswith("SECRET_COMMIT_STAGED_INCOMPLETE:"), got)
        self.assertEqual(({x.split(".")[0] for x in more[0]["live_already"]}, more[0]["neither_staged_nor_live"]), ({"compliance"}, []))
        self.assertTrue(more[0]["how"].startswith("stage nothing"))
        self.assertNotIn("Stage the ones that are missing", str(c.with_how(got, more)))
        got, more = begin_with(self.staged(self.staged(export, rest, False), written, True))  # he staged over the live ones
        self.assertTrue(got.startswith("SECRET_COMMIT_STAGED_OVER_LIVE:"), got)
        self.assertEqual({x.split(".")[0] for x in more[0]["staged_again_although_live"]}, {"compliance"})
        got, more = begin_with(self.staged(export, written, True))
        self.assertTrue(got.startswith("SECRET_COMMIT_STAGED_OVER_LIVE:"), got)
        self.assertEqual(self.state(), before)
        files = self.files(step)
        self.assertIsNone(self.begin(step, files))  # the rest committed, nothing staged

    def test_the_changes_of_the_step_itself_are_still_staged(self):
        step = "closed-configuration"
        self.up_to(step)
        self.assertIsNone(self.begin(step, self.files(step)))
        ev = self.close_file(step)
        for change in (lambda b: self.staged(b, ["observer.BACKUP_ALERTS_ENABLED"], True), lambda b: {**b, "environment": {**b["environment"], "staged": True}}):
            got, more = self.more("close", step, "--result", "PASS", "--evidence", self.ev({**ev, "converged_export": change(copy.deepcopy(ev["converged_export"]))}))
            self.assertIn(got, ("BASELINE_STAGED", "STAGED_CHANGES_PRESENT"))
            self.assertIn("if they are the changes of this step, they must be committed", more[0]["how"])
        self.assertIsNone(self.close(step, ev))

    def test_the_writer_that_ends_before_its_release(self):
        """The real writer process and a railway that is not signed in: the writer and the runner give the same order."""
        step = "secret-provision"
        self.up_to(step)
        files = self.files(step)
        with tempfile.TemporaryDirectory() as b, tempfile.TemporaryFile() as err:
            tool = Path(b, "railway")
            tool.write_text("#!/bin/sh\nexit 1\n")
            tool.chmod(0o755)
            old = os.dup(2)
            os.dup2(err.fileno(), 2)
            try:
                with patch.object(sr, "run_writer_process", REAL_WRITER), patch.dict(os.environ, {"PATH": b + ":" + os.environ["PATH"]}):
                    got = self.begin(step, files)
            finally:
                os.dup2(old, 2)
                os.close(old)
            err.seek(0)
            said = err.read().decode()
        self.assertTrue(got.startswith("WRITER_PREFLIGHT_NOTHING_BEGUN"), got)
        self.assertIn("it wrote nothing and left no state file", said)
        self.assertNotIn("do not start the writer again", said)
        self.assertEqual([r for r in self.chain() if r["step"] == step], [])


if __name__ == "__main__":
    unittest.main()
