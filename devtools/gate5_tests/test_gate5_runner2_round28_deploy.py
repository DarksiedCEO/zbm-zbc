"""Round 28, item 51 (practice project, 2026-12-25): a Redeploy runs today's variables with the start command of the deployment it repeats, and no setting and no export shows that. So a change is brought alive by
Deploy of the staged change; a close whose step changed a start command asks for the one on the deployment's own page; a rollback first puts the variables back, then Deploy. Synthetic data only."""
import datetime as dt
import json
import re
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

OWNERS = ("ledger", "legal", "compliance", "finance", "seo")
ADMIN = ("backup-trigger", "coordinator", "observer")
CONVERGE, SCHEDULE = "closed-configuration", "schedule-activation"
CHANGES_A_COMMAND = {CONVERGE: "own_start_commands", "compliance-commission": "after_the_one_shot", SCHEDULE: "trigger_runs"}


def text_of(step):
    return " ".join(sr.BY_NAME[step]["actions"])


class Judged(ids.Walk):
    def judged(self, step, kind, change=lambda ev, run: None):
        ev, run, now = self.at(step, kind)
        change(ev, run)
        with rs.before_the_merge():
            try:
                return None, sr.verify_facts(kind, ev, run.d, self.frozen, step=step, ctx=run, now=now), ()
            except sr.Refused as e:
                return str(e), None, getattr(e, "more", ())


class TheAdminRoles(Judged):
    def row(self, change):
        return self.judged(CONVERGE, "staged", lambda ev, run: change(ev["own_start_commands"], ev))

    def test_the_honest_file_passes_and_says_what_was_read(self):
        no, (note, _), _ = self.row(lambda own, ev: None)
        self.assertIsNone(no)
        self.assertIn("the page of the newest deployment shows the plan's start command: " + ", ".join(ADMIN), note)

    def test_the_roles_are_those_whose_start_command_the_phase_stages(self):
        """The whole set: every start command that any phase of the plan stages belongs to a role that a close asks about."""
        staged = {}
        for p in sr.templates()["phases"]:
            for o in p.get("operations", ()):
                a = o["arguments"]
                if a.get("startCommand") is not None:
                    n = re.fullmatch(r"<service-id:(.+)>", a["serviceId"])[1]
                    staged.setdefault(p["name"], {})[n] = a["startCommand"]
        self.assertEqual(staged, {CONVERGE: dict(rs.ADMIN_COMMANDS)})
        self.assertEqual(sr.ADMIN_ROLES, rs.ADMIN_COMMANDS)

    def test_an_old_command_on_the_page_refuses_for_each(self):
        for n in ADMIN:
            for shown in (None, "", "python old.py", rs.ADMIN_COMMANDS[n] + " ", rs.ADMIN_COMMANDS[ADMIN[ADMIN.index(n) - 1]]):
                no, _, more = self.row(lambda own, ev, n=n, shown=shown: own["services"][n].update(start_command=shown))
                self.assertEqual(no, "START_COMMAND_NOT_THE_PLANS:" + n, shown)
                text = json.dumps(cp.screen(no, more))
                self.assertIn(rs.ADMIN_COMMANDS[n], text)
                self.assertIn("do not press Redeploy", text)

    def test_the_page_of_another_deployment_and_a_file_of_another_shape(self):
        for n in ADMIN:
            no, _, _ = self.row(lambda own, ev, n=n: own["services"][n].update(deployment_id=rs.deployment_id()))
            self.assertEqual(no, "START_COMMAND_OF_ANOTHER_DEPLOYMENT:" + n)
            for change in (lambda own, ev, n=n: own["services"].pop(n), lambda own, ev, n=n: own["services"][n].pop("start_command"), lambda own, ev, n=n: own["services"][n].update(more=1),
                           lambda own, ev, n=n: own["services"].update({n: None})):
                self.assertEqual(self.row(change)[0], "OWN_START_COMMANDS_SCHEMA")
        self.assertEqual(self.row(lambda own, ev: own.update(more=1))[0], "OWN_START_COMMANDS_SCHEMA")
        self.assertEqual(self.row(lambda own, ev: own["services"].update(legal={}))[0], "OWN_START_COMMANDS_SCHEMA")
        old = lambda own, ev: own.update(captured_at="2026-01-01T00:00:00Z")  # noqa: E731
        self.assertEqual(self.row(old)[0], "STAGED_NOT_FRESH")

    def test_no_role_is_told_to_redeploy_blindly(self):
        def judge(name):
            raise sr.Refused("NOT_DEPLOYED_SINCE:" + name + ":closed-configuration")
        with self.assertRaises(sr.Refused) as no:
            sr.for_each([*ADMIN, "legal"], judge, CONVERGE)
        said = {k: v for x in no.exception.more for k, v in x.items()}
        for n in ADMIN:
            self.assertIn("Deployments, View logs, Details, Configuration, Deploy, Start command", said[n])
            self.assertIn(rs.ADMIN_COMMANDS[n], said[n])
        self.assertNotIn("legal", said)


class TheTrigger(Judged):
    def row(self, change):
        return self.judged(SCHEDULE, "schedule", lambda ev, run: change(ev["trigger_runs"], ev, run))

    def test_the_honest_file_passes_and_the_deployment_is_recorded(self):
        no, (note, facts), _ = self.row(lambda row, ev, run: None)
        ev = self.at(SCHEDULE, "schedule")[0]
        row, logs = ev["trigger_runs"], ev["supervisor_logs"]
        self.assertIsNone(no)
        self.assertIn("deployed after that readback", note)
        self.assertEqual(facts["ids"], {"deployment": {"backup-trigger": [row["deployment_id"], row["deployment_created_at"]],
                                                         **{n: [logs[n]["deployment_id"], logs[n]["deployment_created_at"]] for n in ("coordinator", "observer")}}})  # both logs since round 34

    def test_the_crashed_one_or_one_of_before_the_readback(self):
        def crashed(row, ev, run):
            row.update(zip(("deployment_id", "deployment_created_at"), self.last(run, "backup-trigger")[-1][1:], strict=True))

        def before(row, ev, run):  # new, after the begin, but the readback came later
            row["deployment_created_at"] = ev["captured_at"]
        for change in (crashed, before):
            no, _, more = self.row(change)
            self.assertEqual(no, "TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK", change.__name__)
            self.assertIn("Press Deploy for the staged changes", json.dumps(cp.screen(no, more)))

    def test_the_command_of_the_crash_and_other_shapes(self):
        for change, code in (({"start_command": "false"}, "START_COMMAND_NOT_THE_PLANS:backup-trigger"), ({"start_command": None}, "START_COMMAND_NOT_THE_PLANS:backup-trigger"), ({"more": 1}, "TRIGGER_RUNS_SCHEMA"),
                             ({"deployment_id": "x"}, "READBACK_DEPLOYMENT_ID:backup-trigger"), ({"deployment_created_at": "today"}, "DEPLOYMENT_CREATED_AT_INVALID:backup-trigger")):
            self.assertEqual(self.row(lambda row, ev, run, change=change: row.update(change))[0], code)
        for key in ("deployment_id", "deployment_created_at", "start_command", "captured_at"):
            self.assertEqual(self.row(lambda row, ev, run, key=key: row.pop(key))[0], "TRIGGER_RUNS_SCHEMA", key)
        now = self.at(SCHEDULE, "schedule")[2]
        late = (now + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        self.assertEqual(self.row(lambda row, ev, run: row.update(captured_at=late))[0], "SCHEDULE_NOT_FRESH")


class TheCloseAsks(r2.Base):
    def test_without_the_page_no_close(self):
        read = {"cron": "0 11 * * *", "trigger_launch_enabled": "1", "first_due_utc_seconds": 1, "captured_at": rs.captured_at()}
        for step, whole, code in ((CONVERGE, {"converged_export": {}, "committed_at": rs.captured_at()}, "OWN_START_COMMANDS_NOT_SHOWN"), (SCHEDULE, read, "TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK")):
            for more, want in (({}, code), ({CHANGES_A_COMMAND[step]: {}}, None if step != SCHEDULE else "COORDINATOR_LOG_NOT_SHOWN"),
                               ({CHANGES_A_COMMAND[step]: {}, "supervisor_logs": {}}, None)):
                try:
                    sr.load_evidence_full(self.ev({**whole, **more}), step)
                    got = None
                except sr.Refused as e:
                    got = str(e)
                self.assertEqual(got, want)


class TheOrders(unittest.TestCase):
    """Every step, not the ones somebody named."""
    # Why the word stands there: only variables changed, or nothing at all (the repeated deployment is the wanted one), or the word is forbidden there.
    REDEPLOY = {"production-branch-repoint": "source branch only, same image", "merge": "nothing changed", "secret-commit": "variables only", "routing": "variables only (D07); the Ledger's newest is the owner image",
                "control-activation": "a statement", "crash-notification": "only if nothing was changed", "capacity": "looks at the command first", CONVERGE: "forbidden", "compliance-commission": "D06, and forbidden", "baseline": "a check",
                "ledger-switch": "forbidden", "owner-limits": "a reason", SCHEDULE: "forbidden", **{"owner-activation:" + o: "forbidden" for o in OWNERS}}

    def test_every_order_that_says_redeploy_is_known(self):
        found = {s["name"] for s in sr.STEPS if re.search("redeploy", " ".join((*s["actions"], s["rollback"])), re.I)}
        self.assertEqual(found, set(self.REDEPLOY))

    def test_the_steps_that_change_more_than_variables_deploy_the_staged_change(self):
        by_phase = {p["name"]: p for p in sr.templates()["phases"]}
        for name, p in by_phase.items():
            if not any(o["tool"] in ("update_service", "connect_service_source") for o in p.get("operations", ())) or name not in sr.BY_NAME or name in ("production-branch-repoint", "portal"):  # source branch only; a first deployment
                continue
            self.assertRegex(text_of(name), r"press Deploy for (the|these) staged", name)
            self.assertIn("press Deploy", sr.BY_NAME[name]["rollback"], name)
        self.assertLessEqual({CONVERGE, "ledger-switch", "owner-limits", SCHEDULE}, set(by_phase))

    def test_a_rollback_puts_back_first_and_deploys_then(self):
        for name in (CONVERGE, "owner-limits", "control-activation", "crash-notification", SCHEDULE, *("owner-activation:" + o for o in OWNERS)):
            text = sr.BY_NAME[name]["rollback"]
            back, deploy = re.search(r"back to the old side|[Ss]tage |put back", text), text.find("press Deploy")
            self.assertTrue(back and back.start() < deploy, name)

    def test_the_ledgers_way_back_is_railways_rollback_first(self):
        """Item 53 (practice project, line 10): the button brings the old variables and the old start command back at once, without a build; the settings go on showing the new ones."""
        text = sr.BY_NAME["ledger-switch"]["rollback"]
        order = [text.find(x) for x in ("press Rollback on the recorded legacy Ledger deployment", "open the new deployment on its own page", "it answers", "Until you put them back, the settings go on showing the new values",
                                        "Then put everything back to the old side of the kept staged diff", "commit that without deploying (Alt + Deploy)", "Only if Railway offers no Rollback for that deployment", "then press Deploy")]
        self.assertNotIn(-1, order)
        self.assertEqual(order, sorted(order))
        self.assertEqual(text.count("press Deploy"), 1)  # the second way only
        self.assertIn("Never Redeploy", text)

    def test_the_button_is_ordered_nowhere_else(self):
        """The others: no service waits for them, their old deployment does not exist (admin roles), or it must keep the new variables (secret-commit)."""
        self.assertEqual({s["name"] for s in sr.STEPS if re.search(r"press Rollback", " ".join((*s["actions"], s["rollback"])))}, {"ledger-switch"})

    def test_the_ledgers_rollback_names_every_variable_the_step_sets(self):
        phase = next(p for p in sr.templates()["phases"] if p["name"] == "ledger-switch")
        text = sr.BY_NAME["ledger-switch"]["rollback"]
        names = [v for o in phase["operations"] if o["tool"] == "set_variables" for v in o["arguments"]["variables"]]
        self.assertIn("PORT", names)
        for v in names:
            self.assertIn("every BACKUP_ variable" if v.startswith("BACKUP_") else v, text)
        for v in (n for o in phase["operations"] if o["tool"] == "delete_variables" for n in o["arguments"]["names"]):
            self.assertIn(v, text)

    def test_what_routing_says_of_the_ledger_and_the_begin_screen_of_the_admin_roles(self):
        self.assertIn("If it is an older one, press nothing", text_of("routing"))
        for n in ADMIN:
            self.assertIn(n, sr.ALL_NEW)
        self.assertIn("never Redeploy a deployment that does not show their start command", sr.ALL_NEW)
        self.assertNotIn("then deploy it once more yourself", sr.ALL_NEW)


if __name__ == "__main__":
    unittest.main()
