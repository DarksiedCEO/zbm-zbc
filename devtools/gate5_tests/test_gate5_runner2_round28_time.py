"""Round 28, items 8 to 11: which rule of time holds for which kind of run and step, the reserve before a step that starts once, and one voice of status, begin, close and PASS. Synthetic data only."""
import contextlib
import copy
import datetime as dt
import io
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round14 as r14  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

STEPS = seven.o22.STEPS
# minutes from the step to the close of schedule-activation, plus a third: written down here, by hand, from the upper times of the checklist (25 + 30 + 10, and 5 for the schedule)
RESERVE = {"secret-provision": 114, "compliance-commission": 94}


class Reserve(seven.Base):
    def now(self):
        sr._reset_snapshot()
        return sr.status(self.run)

    def due(self):
        return next(r["facts"]["first_due_utc_seconds"] for r in self.chain() if r["step"] == "closed-configuration" and r["status"] == "PASS")

    def left(self, minutes):
        """The clock stands so many minutes before the hour before the first due."""
        self.production.at = dt.datetime.fromtimestamp(self.due(), dt.timezone.utc) - dt.timedelta(minutes=60 + minutes)

    def test_the_reserve(self):
        for step, minutes in RESERVE.items():
            rs.restart(self)
            self.up_to(step)
            self.left(3 * minutes)
            line = self.now()["starts_only_once_and_may_begin_until"]
            self.assertEqual((line["step"], "time_is_short" in line), (step, False))
            self.assertIn("%d minutes are reserved" % minutes, line["why"])
            until = dt.datetime.fromtimestamp(self.due(), dt.timezone.utc) - dt.timedelta(minutes=60 + minutes)
            self.assertTrue(line["until"].startswith(until.strftime("%Y-%m-%dT%H:%M UTC (")), line)
            self.left(2 * minutes - 2)
            self.assertIn("less than twice", self.now()["starts_only_once_and_may_begin_until"]["time_is_short"])
            self.left(minutes - 1)
            held, before = len(getattr(self.ks, "onetime", {})), self.state()
            with self.subTest(step):
                self.assertEqual(self.now()["too_late"]["code"], "TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD")
                self.assertNotIn("starts_only_once_and_may_begin_until", self.now())
                self.assertEqual(self.begin(step, self.files(step)), "TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD")
                self.assertIn("ontact the coordinator", str(self.told))
                self.assertEqual((len(getattr(self.ks, "onetime", {})), self.state()), (held, before))
            rs.restart(self)
            self.up_to(step)
            self.left(minutes + 5)
            with self.subTest(step=step, what="just in time"):
                self.assertIsNone(self.begin(step, self.files(step)))
                self.assertIn("starts_only_once_and_may_begin_until", self.screen)

    def test_between_the_two(self):
        """The step before the second one: too late for it is too late for the run, and a refused close orders no deployment any more."""
        self.up_to("secret-commit")
        files = self.files("secret-commit")
        self.assertIsNone(self.begin("secret-commit", files))
        ev = self.close_file("secret-commit")
        early = copy.deepcopy(ev)
        early["committed_at"] = (dt.datetime.fromisoformat(self.production.at.isoformat())).strftime("%Y-%m-%dT%H:%M:%SZ")  # after the deployments: they do not run the change
        got, more = self.more("close", "secret-commit", "--result", "PASS", "--evidence", self.ev(early))
        self.assertIn("deploy", json.dumps(more))
        self.assertNotIn("too_late", json.dumps(more))
        self.left(RESERVE["compliance-commission"] - 1)
        got, more = self.more("close", "secret-commit", "--result", "PASS", "--evidence", self.ev(early))
        said = json.dumps(more)
        self.assertTrue(more[0]["too_late"] == self.now()["too_late"], got)
        self.assertIn("contact the coordinator", more[0]["how"])
        self.assertNotIn("deploy_once_more", said)
        self.assertNotIn("deploy each", said)

    def test_the_first_line_of_every_command(self):
        """Begin (accepted), close PASS and status of a lost run say the same thing, and nobody is told to perform actions."""
        self.up_to("ledger-switch")
        self.production.wait(hours=22)
        self.assertIsNone(self.begin("ledger-switch", self.files("ledger-switch")))
        late = self.now()["too_late"]
        self.assertEqual(self.screen.count(json.dumps(late["code"])), 2)  # above the typed words, and in the last line
        self.assertNotIn("perform actions, then close", self.screen)
        self.assertEqual(list(json.loads(self.screen[self.screen.index("{\n"):self.screen.index("\n}\n") + 2]))[0], "too_late")
        self.assertIsNone(self.close("ledger-switch", self.close_file("ledger-switch")))
        last = [x for x in self.screen.splitlines() if x.startswith("{") and '"PASS"' in x][-1]
        self.assertEqual(list(json.loads(last))[0], "too_late")


class ATimeFromAnEarlierFile(seven.Base):
    """Item 47 (rt-mutagen R27-MUT-5): the clock of the Mac is some seconds behind Railway's. The typed commit time is the creation time of a deployment that the file of the BEGIN showed and the file of the close does not show any more."""

    def test_at_the_close(self):
        for step in ("secret-commit", "compliance-commission"):
            with self.subTest(step):
                rs.restart(self)
                self.up_to(step)
                self.production.wait(minutes=3)
                self.production.deploy("ledger")
                files = self.files(step)
                export = next(x for _, x in files if "services" in x)
                made = seven.service(export, "ledger")["latestDeployment"]
                made["at"] = self.production.services["ledger"]["latestDeployment"]["at"] = old = export["captured_at"]
                self.clock_ahead = -30
                self.assertIsNone(self.begin(step, files))
                ev = self.close_file(step)
                self.assertNotIn(old, json.dumps(ev))
                got = self.close(step, {**ev, "committed_at": old})
                self.assertEqual(got, "COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT:ledger")
                self.assertIn("contact the coordinator", str(self.told))
                self.clock_ahead = 0


class OfAnAdmissionRun(r14.AdmissionSixHours):
    """NEM-2 and NEM-4: its own six hours, not the 3 h 30 of a sitting; and once they are over every command says so, not only the last step."""

    def at(self, hours, upto):
        out = io.StringIO()
        with self.shifted(hours), contextlib.redirect_stdout(out):
            sr._reset_snapshot()
            late = sr.status(self.d).get("too_late")
            try:
                got = sr.main(["begin", upto, "--run", str(self.d), "--plan", str(self.adm_plan)])
            except sr.Refused as e:
                got = str(e)
        return late, got, out.getvalue()

    def test_decisions(self):
        for hours, wanted in ((3.7, ""), (5.5, ""), (6.5, "ADMISSION_BASELINE_STALE")):
            with self.subTest(hours=hours):
                rs.restart(self)
                self.bound(upto="decisions")
                said, got, screen = self.at(hours, "decisions")
                self.assertEqual((said or {"code": ""})["code"].split(":")[0], wanted)
                self.assertNotIn("production-branch-repoint", str(got) + json.dumps(said))
                self.assertEqual("this_run_cannot_be_completed_any_more" in screen, bool(wanted), screen[-600:])

    def test_capacity(self):
        self.bound(upto="capacity")
        said, got, screen = self.at(6.5, "capacity")
        self.assertEqual((said["code"].split(":")[0], said["step"]), ("ADMISSION_BASELINE_STALE", "capacity"))
        self.assertIn("the last step (admission) will refuse", screen)
        self.assertNotIn("perform actions, then close", screen)


class AfterSittingOne(r11.Admission):
    """Items 48 and 33, in an admission run: what was deployed after sitting 1 ended is named and asked about; a file that says that Compliance runs and that its log ended is refused."""

    def close_baseline(self, export, says):
        asked, out = [], io.StringIO()

        def answer(phrase):
            asked.append(phrase)
            if phrase.startswith("NOTHING WAS DONE") and not says:
                raise sr.Refused("NOT_APPROVED")
        with patch.object(sr, "confirm", answer), contextlib.redirect_stdout(out):
            try:
                return sr.main(["close", "baseline", "--result", "PASS", "--evidence", self.ev(export), "--run", str(self.d), "--plan", str(self.adm_plan)]), out.getvalue(), asked
            except sr.Refused as e:
                return str(e), out.getvalue(), asked

    def test_a_rollback_after_it(self):
        self.bound()
        self.assertEqual(self.adm(self.d, self.adm_plan, "begin", "baseline"), 0)
        good = {**copy.deepcopy(self.post), "captured_at": rs.captured_at()}
        bad = copy.deepcopy(good)
        seven.service(bad, "compliance")["latestDeployment"] = {"id": "88888888-8888-4888-8888-888888888888", "at": good["captured_at"], "status": "SUCCESS", "log_ends_at": "config.load"}
        self.assertEqual(self.close_baseline(bad, True)[0], "COMPLIANCE_RUNS_AND_ITS_LOG_ENDS:ONE_OF_THE_TWO_IS_WRONG")
        rolled = copy.deepcopy(good)
        seven.service(rolled, "orchestrator")["latestDeployment"] = {"id": "99999999-9999-4999-8999-999999999999", "at": good["captured_at"], "status": "SUCCESS"}
        got, screen, asked = self.close_baseline(rolled, False)
        self.assertEqual(got, "HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR")
        self.assertIn("99999999-9999-4999-8999-999999999999", screen)
        got, screen, asked = self.close_baseline(good, True)
        self.assertEqual((got, sum([a.startswith("NOTHING WAS DONE") for a in asked])), (0, 1), screen[-500:])
        self.assertNotIn("no_step_of_this_run_explains", screen)


class FatalWordsInAnExport(seven.Base):
    """Item 32: at every step that takes an export before the commissioning, in the file of its begin or of its close: written down and asked back; an export from before the doubt does not clear it, a newer one does."""

    def marked(self, x):
        x = copy.deepcopy(x)
        for e in [y for y in [x, *x.values()] if isinstance(y, dict) and "authority" in y and "services" in y]:
            of = seven.service(e, "compliance")
            of["latestDeployment"] = {**(of["latestDeployment"] or {"id": "88888888-8888-4888-8888-888888888888", "at": e["captured_at"], "status": "CRASHED"}), "log_ends_at": "Past config.load"}
        return x

    def test_every_such_step(self):
        for step, at_begin in (("baseline", False), ("new-resources", False), ("closed-configuration", True), ("closed-configuration", False), ("secret-provision", True), ("secret-commit", True), ("compliance-commission", True)):
            with self.subTest(step=step, at_begin=at_begin):
                rs.restart(self)
                self.up_to(step)
                files = self.files(step)
                if not at_begin:
                    self.assertIsNone(self.begin(step, files))
                    good = self.close_file(step)
                    act = lambda x, step=step: self.close(step, x)  # noqa: E731
                    bad = self.marked(good)
                    self.assertNotEqual(bad, good)
                else:
                    good = files
                    act = lambda x, step=step: self.begin(step, x)  # noqa: E731
                    bad = [(o, self.marked(x) if "services" in x else x) for o, x in files]
                held = len(getattr(self.ks, "onetime", {}))
                with patch.object(sr, "ask", lambda prompt: "no"):
                    self.assertEqual(act(bad), "THE_EXPORT_SAYS_WHAT_MUST_NOT_BE:NOTHING_ENDED")
                self.assertIn("the_export_says_what_must_not_be", self.screen)
                self.assertEqual(len(list(self.run.glob("guard-doubt-*.json"))), 1)
                sr._reset_snapshot()
                self.assertTrue(sr.status(self.run)["guard_doubts"])
                self.assertRegex(act(good) or "", "^(EXPORT|GUARD)_OLDER_THAN_A_DOUBT")
                self.assertEqual((len(getattr(self.ks, "onetime", {})), sr.status(self.run)["stopped"]), (held, False))
                self.production.wait(minutes=1)
                self.assertIsNone(act(self.close_file(step, again=True) if not at_begin else self.files(step)))


class OnceMore(seven.Base):
    def test_room_on_the_disk(self):
        """Item 29: less than 100 MB free: nothing is taken, for both steps."""
        for step in RESERVE:
            rs.restart(self)
            self.up_to(step)
            files, held, real = self.files(step), len(getattr(self.ks, "onetime", {})), os.statvfs
            for blocks, code in ((99_999_999, "TOO_LITTLE_ROOM_ON_THE_DISK"), (100_000_000, None)):
                with patch.object(sr.os, "statvfs", lambda d, blocks=blocks: types.SimpleNamespace(f_bavail=blocks, f_frsize=1)), self.subTest(step=step, free=blocks):
                    self.assertEqual(self.begin(step, files), code)
                self.assertEqual(len(getattr(self.ks, "onetime", {})) - held, int(code is None))
            self.assertIsNotNone(real)

    def test_a_lost_latch_is_not_written_in_silence(self):
        """Item 6."""
        self.up_to("compliance-commission")
        self.assertIsNone(self.begin("compliance-commission", self.files("compliance-commission")))
        self.assertNotIn("the_key_store_had_lost", self.screen)
        ev, had = self.close_file("compliance-commission"), dict(self.ks.onetime)
        self.ks.onetime.clear()
        self.assertIsNone(self.close("compliance-commission", ev))
        self.assertEqual(self.screen.count("the_key_store_had_lost"), 2)  # both steps were begun by this run
        self.assertEqual(self.ks.onetime, had)


class WhichRuleHolds(unittest.TestCase):
    def test_the_table(self):
        """Every rule, every kind of run, every step: it holds for exactly these, and for no step of the other kind."""
        self.assertEqual(sr.CLOCK_RULES, {
            "sitting": {"baseline for the repoint": ("baseline", "decisions", "production-branch-repoint"), "six hours": ("closed-configuration",), "first due": ("control-activation", "schedule-activation"),
                        "reserve": ("secret-provision", "compliance-commission")},
            "admission": {"baseline for the repoint": (), "six hours": ("admission",), "first due": (), "reserve": ()}})


for _n in [n for n in dir(r14.AdmissionSixHours) if n.startswith("test")]:  # they run in their own module
    setattr(OfAnAdmissionRun, _n, None)

if __name__ == "__main__":
    unittest.main()
