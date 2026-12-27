"""Round 30, option B, runner side: owner-activation and control-activation close on what the supervisors say in Railway's log (r30/INTERFACE.md), never on /health and never on a status word alone. The real lines of the real programs
are judged in test_gate5_runner2_round30_real.py. Synthetic data only."""
import copy
import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import credential_plan as cp  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

OWNERS = ("ledger", "legal", "compliance", "finance", "seo")
CONTROL = "control-activation"


def said(ev, service, number=-1, **words):
    """The file with other words in one line of a service."""
    ev = copy.deepcopy(ev)
    lines = ev["supervisor_logs"][service]["lines"]
    lines[number] = "ZBM_BACKUP " + json.dumps({**json.loads(lines[number].split(" ", 1)[1]), **words}, sort_keys=True)
    return ev


def more_lines(ev, service, *lines):
    ev = copy.deepcopy(ev)
    ev["supervisor_logs"][service]["lines"] += lines
    return ev


def only(ev, service, lines):
    ev = copy.deepcopy(ev)
    ev["supervisor_logs"][service]["lines"] = lines
    return ev


def interrupted(line):
    """What an owner says first when a write of the supervisor before it was cut off (cold/owner.py)."""
    x = json.loads(line.split(" ", 1)[1])
    return "ZBM_BACKUP " + json.dumps({"boot": x["boot"], "files": 1, "member": x["member"], "reason": "INTERRUPTED_WRITE_PUT_ASIDE", "who": "owner"}, sort_keys=True)


def observer(reason):
    return "ZBM_BACKUP " + json.dumps({"reason": reason, "who": "observer"}, sort_keys=True)


def told(event):
    """A mail that the provider took for both addresses."""
    return "ZBM_BACKUP " + json.dumps({"event": event, "primary": "ACCEPTED", "provider_message_ids": ["a", "b"], "reason": "ALERT", "secondary": "ACCEPTED", "who": "observer"}, sort_keys=True)


def over(event):
    return "ZBM_BACKUP " + json.dumps({"event": event, "reason": "OVER", "who": "observer"}, sort_keys=True)


class Base(seven.Base):
    def opened(self, step):
        self.up_to(step)
        self.assertIsNone(self.begin(step, self.files(step)))
        return self.close_file(step)

    def each(self, step, cases):
        """Every case is refused, records nothing and has a sentence."""
        before = self.state()
        for what, ev, code in cases:
            with self.subTest(step=step, what=what):
                got = str(self.close(step, ev))
                self.assertRegex(got, "^" + code + "$")
                self.assertIsNotNone(cp.how_of(got), got)
                self.assertEqual(self.state(), before)


class OneOwner(Base):
    def test_every_other_log_is_refused(self):
        for owner in ("ledger", "seo"):  # the two evidence kinds
            rs.restart(self)
            step = "owner-activation:" + owner
            ev = self.opened(step)
            line = ev["supervisor_logs"][owner]["lines"][0]
            refused = "ZBM_BACKUP " + json.dumps({"member": owner, "phase": "REFUSED", "reason": "UNKNOWN_BACKUP_SETTING", "who": "owner"}, sort_keys=True)
            others = "legal" if owner != "legal" else "ledger"
            self.each(step, [
                ("it was up before with an application", said(ev, owner, fenced=True, phase="RECOVERY_REQUIRED", reason="EARLIER_RUN"), "OWNER_NOT_CLOSED_AND_NEW:" + owner),
                ("fenced", said(ev, owner, fenced=True), "OWNER_NOT_CLOSED_AND_NEW:" + owner),
                ("cleanly stopped before", said(ev, owner, reason="EARLIER_RUN_LEFT_IN_ORDER"), "OWNER_NOT_CLOSED_AND_NEW:" + owner),
                ("open already", more_lines(ev, owner, line.replace('"CLOSED"', '"OPEN"').replace('"NEW"', '"PUBLISH"')), "OWNER_NOT_CLOSED_AND_NEW:" + owner),
                ("it refused to start", only(ev, owner, [refused]), "SUPERVISOR_DID_NOT_START:" + owner),
                ("it refused to start after a good line", more_lines(ev, owner, refused), "SUPERVISOR_DID_NOT_START:" + owner),
                ("the log of another owner", said(ev, owner, member=others), "SUPERVISOR_LOG_OF_ANOTHER:" + owner),
                ("the log of the coordinator", only(ev, owner, ['ZBM_BACKUP {"member": null, "open": true, "phase": "OPEN", "reason": "OPENED", "run": "cold-' + "0" * 32 + '", "who": "coordinator"}']), "SUPERVISOR_LOG_LINE:" + owner),
                ("half a line", only(ev, owner, [line[:-9]]), "SUPERVISOR_LOG_LINE:" + owner),
                ("another line of the log", only(ev, owner, ["maintenance launcher: cold owner refused"]), "SUPERVISOR_LOG_LINE:" + owner),
                ("no line", only(ev, owner, []), "SUPERVISOR_LOG_ROW:" + owner),
                ("a log that ends before its state", more_lines(ev, owner, interrupted(line)), "OWNER_NOT_CLOSED_AND_NEW:" + owner),
                ("an interrupted write over a used store", only(ev, owner, [interrupted(line), line.replace('"NEW"', '"EARLIER_RUN"')]), "OWNER_NOT_CLOSED_AND_NEW:" + owner),
                ("fenced as a word", said(ev, owner, fenced="false"), "SUPERVISOR_LOG_ROW:" + owner),
                ("a row for another service", {**ev, "supervisor_logs": {others: ev["supervisor_logs"][owner]}}, "SUPERVISOR_LOG_SERVICES"),
                ("the log of an older deployment", {**ev, "supervisor_logs": {owner: {**ev["supervisor_logs"][owner], "deployment_id": "00000000-0000-4000-8000-00000000abcd"}}}, "THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT:" + owner),
            ])
            self.assertIsNone(self.close(step, only(ev, owner, [ev["supervisor_logs"][owner]["deployment_created_at"] + "  " + x + " " for x in (interrupted(line), line)])))  # as Railway's page shows it, with its time before it
            record = self.chain()[-1]
            boot = json.loads(line.split(" ", 1)[1])["boot"]
            self.assertEqual(record["facts"]["boots"], {owner: boot})
            self.assertIn("CLOSED, not fenced, NEW", record["note"])

    def test_no_close_takes_the_old_form(self):
        """native_health "healthy" cannot be true before control-activation, and /health 200 says only that the supervisor lives."""
        for owner in OWNERS:
            rs.restart(self)
            step = "owner-activation:" + owner
            ev = self.opened(step)
            old = {k: v for k, v in ev.items() if k != "supervisor_logs"} | {"native_health": "healthy", "control_authentication": "PASS"} | ({"seo_capabilities_by_env": sorted(sr.SEO_KILLED)} if owner == "seo" else {})
            self.each(step, [("the old form", old, "STAGED_SCHEMA"), ("both", {**ev, **old}, "STAGED_SCHEMA")])
            self.assertIsNone(self.close(step, ev))

    def test_a_supervisor_that_did_not_start_is_deployed_again(self):
        step = "owner-activation:legal"
        self.opened(step)
        self.production.wait(seconds=30)
        self.production.deploy("legal")
        self.assertIsNone(self.close(step, self.close_file(step, again=True)))


class AllOpen(Base):
    def test_every_other_state_is_refused(self):
        ev = self.opened(CONTROL)
        due = sr.chain_facts(self.chain(), "closed-configuration")["first_due_utc_seconds"]
        alert = json.loads(ev["supervisor_logs"]["observer"]["lines"][-1].split(" ", 1)[1])
        self.each(CONTROL, [
            ("it waits", said(ev, "coordinator", open=False, phase="INITIALIZING", reason="FIRST_START"), "COORDINATOR_NOT_OPEN"),
            ("open is said, the phase is another", said(ev, "coordinator", phase="INITIALIZING"), "COORDINATOR_NOT_OPEN"),
            ("the phase is OPEN, its gate is shut", said(ev, "coordinator", open=False, reason="STAYS_SHUT_TOO_OFTEN"), "COORDINATOR_NOT_OPEN"),
            *[(o + " is shut", said(ev, o, phase="CLOSED", reason="NEW"), "OWNER_NOT_OPEN:" + o) for o in OWNERS],
            ("open and fenced", said(ev, "finance", fenced=True), "OWNER_NOT_OPEN:finance"),
            ("no log of an owner", {**ev, "supervisor_logs": {k: v for k, v in ev["supervisor_logs"].items() if k != "seo"}}, "SUPERVISOR_LOG_SERVICES"),
            ("the observer is not armed", only(ev, "observer", ev["supervisor_logs"]["observer"]["lines"][1:]), "SUPERVISOR_LOG_ORDER:observer"),
            ("armed for the next day", said(ev, "observer", 0, expected_due=due + 86400), "OBSERVER_ARMED_FOR_ANOTHER_DUE"),
            ("no test alert", only(ev, "observer", ev["supervisor_logs"]["observer"]["lines"][:1]), "TEST_ALERT_NOT_ACCEPTED"),
            ("one of the two mails", said(ev, "observer", secondary="UNKNOWN"), "TEST_ALERT_NOT_ACCEPTED"),
            ("a real alert is no test", said(ev, "observer", event="0" * 16), "THE_OBSERVER_TOLD_A_TROUBLE:UNKNOWN"),
            ("the receipt of another mail", said(ev, "observer", provider_message_ids=["another", "one"]), "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"),
            ("the receipt inside a word", said(ev, "observer", provider_message_ids=alert["provider_message_ids"][0] + "x"), "ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT"),
            ("it cannot send any more", more_lines(ev, "observer", observer("ALERTS_REFUSED_CONTROL_OUTCOME_UNAVAILABLE")), "OBSERVER_CANNOT_TELL"),
            ("a backup broke off", more_lines(ev, "coordinator", 'ZBM_BACKUP {"command": "repair end-backup cold-%s", "member": null, "open": false, "phase": "FAILED", "reason": "STAYS_SHUT_RUN_NOT_IDLE", "run": "cold-%s", "who": "coordinator"}' % ("0" * 32, "0" * 32)),
             "COORDINATOR_NOT_OPEN"),
            ("a write of the coordinator was cut off", more_lines(ev, "coordinator", 'ZBM_BACKUP {"member": null, "open": false, "phase": "OPEN", "reason": "INTERRUPTED_WRITE_PUT_ASIDE", "run": "cold-%s", "who": "coordinator"}' % ("0" * 32)),
             "COORDINATOR_NOT_OPEN"),
            ("the coordinator answers 503", {**ev, "through_the_coordinator": 503}, "COORDINATOR_DOES_NOT_ANSWER"),
            ("true is no 200", {**ev, "through_the_coordinator": True}, "COORDINATOR_DOES_NOT_ANSWER"),
            ("SEO could fetch", {**ev, "seo_capabilities_by_env": ["audit", "render", "ai_probe"]}, "SEO_KILL_SWITCH_NOT_ENGAGED"),
            ("the old form", {**{k: v for k, v in ev.items() if k not in ("supervisor_logs", "through_the_coordinator", "seo_capabilities_by_env")}, "control_health": "healthy", "control_authentication": "PASS"}, "STAGED_SCHEMA"),
        ])
        lines = ev["supervisor_logs"]["observer"]["lines"]
        good = only(said(ev, "coordinator", reason="FOUND_OPEN"), "observer", [lines[0], observer("ALERTS_REFUSED_UNEXPECTED"), observer("ALERTS_GO_ON"), *lines[1:]])
        good = only(good, "coordinator", ['ZBM_BACKUP {"command": "repair end-backup cold-%s", "member": null, "open": false, "phase": "FAILED", "reason": "STAYS_SHUT_RUN_NOT_IDLE", "run": "cold-%s", "who": "coordinator"}' % ("0" * 32, "0" * 32),
                                          *good["supervisor_logs"]["coordinator"]["lines"]])
        self.assertIsNone(self.close(CONTROL, good))  # deployed once more while all five were open; what was wrong before it, and is over, does not count
        self.assertEqual(set(self.chain()[-1]["facts"]["boots"]), set(OWNERS))
        self.assertNotIn("started again since", self.chain()[-1]["note"])

    def test_the_way_out_that_the_step_names(self):
        """The first start stopped at a fenced Ledger: that owner is deployed again, then the coordinator. The runner asks no question about it, and says it in the record."""
        self.opened(CONTROL)
        self.production.wait(seconds=30)
        self.production.deploy("ledger")
        self.production.deploy("coordinator")
        self.assertIsNone(self.close(CONTROL, said(self.close_file(CONTROL, again=True), "ledger", boot="f" * 32)))
        self.assertNotIn("no_step_of_this_run_explains", self.screen)
        self.assertIn("started again since their activation: ledger", self.chain()[-1]["note"])


class TheFilter(unittest.TestCase):
    def test_only_the_two_numbers_pass(self):
        boot, twice = "ab" * 16, "ab" * 32
        good = 'ZBM_BACKUP {"boot": "%s", "run": "cold-%s"}' % (boot, boot)

        def scan(obj):
            sr.secret_scan(json.dumps(obj), obj)
        scan({"lines": [good]})
        scan({"lines": ['ZBM_BACKUP {"command": "repair end-backup cold-%s"}' % boot]})
        for bad in ({"lines": ['ZBM_BACKUP {"command": "repair end-backup %s"}' % boot]}, {"lines": ['ZBM_BACKUP {"command": "repair reopen cold-%s"}' % boot]}, {"lines": [good.replace("boot", "token")]}, {"lines": [good.replace(boot, twice)]}, {"lines": [boot]}, {"lines": [good + " " + boot]}, {"note": good}, {"lines": ['"boot": "%s"' % boot]},
                    {"lines": [good.replace(boot, boot.upper())]}):
            with self.subTest(bad=bad), self.assertRaisesRegex(sr.Refused, "MAY_CONTAIN_SECRET"):
                scan(bad)


class TheScreens(unittest.TestCase):
    def test_what_must_run_first(self):
        for i, o in enumerate(OWNERS):
            self.assertEqual(sr.MUST_RUN_FIRST["owner-activation:" + o][0], OWNERS[:i])
        self.assertEqual(sr.MUST_RUN_FIRST[CONTROL][0], OWNERS)

    def test_the_actions(self):
        for step in (*["owner-activation:" + o for o in OWNERS], CONTROL):
            text = " ".join(sr.BY_NAME[step]["actions"])
            self.assertNotRegex(text, "native.health|control authentication|control_health")
            self.assertIn("every line with ZBM_BACKUP in the log of that deployment, from its start on, the oldest first, each copied whole", text)
        for o, words in (("ledger", "It serves again"), ("legal", "until routing and ledger-switch"), ("compliance", "until routing and ledger-switch"), ("finance", "until routing and ledger-switch"), ("seo", "It serves again")):
            self.assertIn(words, sr.BY_NAME["owner-activation:" + o]["rollback"])

    def test_the_way_out_of_a_shut_business(self):
        """One command, everywhere the same (r30/INTERFACE.md, part 4); the end of a broken backup is never ordered without the coordinator."""
        for text in (" ".join(sr.BY_NAME[CONTROL]["actions"]), sr.THREE_AN_HOUR, sr.MUST_RUN_FIRST["backup-proof"][1], sr.MUST_RUN_FIRST["capacity"][1]):
            self.assertIn("repair reopen", text)
            self.assertIn("comes_first with a command: a backup had broken off; contact the coordinator of this project before you give that one", text)
            self.assertNotRegex(text, "resume-(originals|sealed)|rearm-idle")
        for step in ("schedule-activation", "backup-proof"):
            self.assertIn("ten minutes", " ".join((*sr.BY_NAME[step]["actions"], sr.MUST_RUN_FIRST[step][1])))

    def test_an_owner_deployed_once_more_shuts_all_five(self):
        def judge(name):
            raise sr.Refused("SERVICE_NOT_RUNNING:" + name)
        for name, told in (("seo", True), ("detection", False)):
            with self.assertRaises(sr.Refused) as e:
                sr.for_each([name], judge)
            self.assertEqual(any("three times an hour" in str(x) for x in e.exception.more), told, name)


class ThePin(unittest.TestCase):
    def test_the_way_of_the_tests_goes_with_the_new_images(self):
        """When the pin of the runner names this tree (the images are built), the test-only digest in runner2_support.py is taken out, and this test with it."""
        self.assertNotEqual(rs.REAL_IMAGE_PIN, rs.pin_of_this_tree())


if __name__ == "__main__":
    unittest.main()
