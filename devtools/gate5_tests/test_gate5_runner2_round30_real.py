"""Round 30, item 2: the plan against the programs that really run (real_programs.py). Red when a step asks for something the programs do not do, and red when one of the known differences is gone: then take it out of KNOWN here.
On GitHub it must run; elsewhere it says why it cannot. Synthetic values only, no network but its own."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
import real_programs as rp  # noqa: E402

# The names of variables that these services had on 2026-12-22 (names only; the values are invented).
TODAY = {
    "ledger": ["LEDGER_BIND_ADDR", "LEDGER_CALLERS", "LEDGER_LOG_PATH", "PORT", "RAILWAY_RUN_UID"],
    "legal": ["LEDGER_SERVICE_TOKEN", "LEDGER_SERVICE_URL", "LEGAL_ANDRE_APPROVAL_TOKEN", "LEGAL_BIND_ADDR", "LEGAL_CALLER_TOKENS", "LEGAL_DATA_DIR", "LEGAL_ONBOARDING_CALLER_TOKEN", "LEGAL_SERVICE_TOKEN", "PORT",
              "RAILWAY_RUN_UID"],
    "compliance": ["COMPLIANCE_DATA_DIR", "PORT", "RAILWAY_RUN_UID"],
    "finance": ["FINANCE_DATA_DIR", "FIN_ANDRE_APPROVAL_TOKEN", "FIN_BIND_ADDR", "FIN_CALLER_TOKENS", "FIN_DATA_DIR", "FIN_LEGAL_CALLER_TOKEN", "FIN_LEGAL_TOKEN", "FIN_LEGAL_URL", "FIN_ONBOARDING_CALLER_TOKEN",
                "FIN_SERVICE_TOKEN", "FIN_STRIPE_CANCEL_URL", "FIN_STRIPE_INCOMING", "FIN_STRIPE_LIVE", "FIN_STRIPE_SECRET_KEY", "FIN_STRIPE_SUCCESS_URL", "FIN_STRIPE_WEBHOOK_SECRET", "LEDGER_SERVICE_TOKEN",
                "LEDGER_SERVICE_URL", "PORT", "RAILWAY_RUN_UID"],
    "seo": ["LEDGER_SERVICE_TOKEN", "LEDGER_SERVICE_URL", "PORT", "RAILWAY_RUN_UID", "SEO_ANDRE_APPROVAL_TOKEN", "SEO_BIND_ADDR", "SEO_CALLER_TOKENS", "SEO_DATA_DIR", "SEO_FINANCE_CALLER_TOKEN", "SEO_FINANCE_TOKEN",
            "SEO_FINANCE_URL", "SEO_KILLED_CAPABILITIES", "SEO_LOG_HASH_KEY", "SEO_SERVICE_TOKEN"]}
OWNERS = ("ledger", "legal", "compliance", "finance", "seo")
KNOWN = [["control-activation", "the coordinator does not open the five: ledger Refused"]]  # what is wrong today: it needs a decision (r30/TEXTS-B.md, part 1)


class RealPrograms(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        why = rp.can_run()
        if why is not None and os.environ.get("GITHUB_ACTIONS") != "true":
            raise unittest.SkipTest("the real programs did not run: " + why)
        assert why is None, why
        done = subprocess.run([*rp.as_root(), "unshare", "--net", "--mount", sys.executable, "-B", str(TESTS / "real_programs.py"), "walk", json.dumps(TODAY)], capture_output=True, text=True, timeout=1200)
        assert done.returncode == 0, done.stderr if len(done.stderr) < 40000 else done.stderr[:20000] + "\n[...]\n" + done.stderr[-20000:]
        print(*[x for x in done.stderr.splitlines() if x.startswith("answers under load")], file=sys.stderr)
        cls.said = json.loads(done.stdout.splitlines()[-1])
        cls.seen = {(a, b): v for a, b, v in cls.said["seen"]}

    def of(self, step):
        return {b: v for (a, b), v in self.seen.items() if a == step}

    def test_the_plan_asks_for_nothing_else_that_the_programs_do_not_do(self):
        self.assertEqual(sorted(self.said["found"]), KNOWN)
        self.assertEqual(sorted(self.said["repaired"]), [["ledger", "with LEDGER_SERVICE_TOKEN"]])

    def test_what_runs_before_the_activations(self):
        self.assertEqual(self.of("today"), {n: 200 for n in ("ledger", "legal", "finance", "seo")})
        self.assertEqual(self.of("closed-configuration"), {"legal": 200, "finance": 200, "seo": 200, "compliance": "ended 1", "coordinator": "ended 2", "observer": "ended 2", "backup-trigger": "ended 2"})
        self.assertEqual(self.of("compliance-commission"), {"one-shot": [0, True], "compliance": "ended 1"})
        self.assertEqual((self.seen["secret-commit", "ledger"], self.seen["ledger-switch", "ledger"], self.seen["routing", "ledger"]), (200, 200, 200))

    def test_a_supervisor_can_be_asked_and_the_coordinator_opens_all_five(self):
        for n in OWNERS:
            self.assertEqual(self.seen["owner-activation:" + n, "supervisor"], {"member": n, "phase": "CLOSED", "fenced": False})
            self.assertEqual((self.seen["owner-activation:" + n, n], self.seen["owner-activation:" + n, "again"]), (200, 200))
        self.assertEqual(self.of("control-activation"), {
            "a second try while the Ledger is fenced": [2, "OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST"], "opened after the Ledger and the coordinator were deployed again": True, "the coordinator says": "OPENED",
            "the stores kept every file": True, "health": dict.fromkeys(OWNERS, 200), "each owner says": dict.fromkeys(OWNERS, "PUBLISH"), "the coordinator's own health": True,
            "D16": [200, ["audit", "fetch", "render", "ai_probe"]], "observer": "ARMED", "test alert": [3, "UNKNOWN"], "the runner, without a delivery": "TEST_ALERT_NOT_ACCEPTED"})

    def test_only_coordinator_and_observer_keep_root(self):
        self.assertEqual(self.of("who runs"), {"coordinator": 0, "observer": 0, "backup-trigger": 10001})

    def test_restarts_heal(self):
        self.assertEqual(self.of("after control-activation"), {
            "coordinator deployed once more": ["FOUND_OPEN", 200], **{"seo deployed once more, " + turn: [1, True] for turn in ("once", "twice", "three times")},
            "seo deployed once more, four times": [[1, False], 503, [0, True, "OPENED"]], "ledger killed": [[1, False], "EARLIER_RUN", [0, True, "OPENED"]],
            "the runner: coordinator deployed once more": ["open", "FOUND_OPEN", "PUBLISH"], "the runner: opened by itself": ["open", "OPENED", "EARLIER_RUN_LEFT_IN_ORDER", "PUBLISH"],
            "the runner: too often": ["COORDINATOR_NOT_OPEN", "STAYS_SHUT_TOO_OFTEN"], "the runner: ledger killed": ["COORDINATOR_NOT_OPEN", "STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER"],
            "the runner: opened by a person": ["open", "OPENED", "EARLIER_RUN", "EARLIER_RUN_LEFT_IN_ORDER", "PUBLISH"]})

    def test_a_full_store_and_a_hanging_application(self):
        self.assertEqual(self.of("a full store and a hanging application"), {
            "forty seconds of callers: many answers, all good, and no application is called damaged or silent": [True, True, []], "finance over its limit, legal deployed once more": [1, True], "the observer tells": True, "finance itself deployed once more": [1, True],
            "finance hangs": [True, 4], "it hangs, and legal is deployed once more": [1, 3], "it answers again": [True, "OPENED"]})

    def test_the_trigger_and_a_backup_as_far_as_it_goes_without_b2(self):
        self.assertEqual((self.seen["crash-notification", "backup-trigger"], self.seen["schedule-activation", "backup-trigger"]), (2, 0))
        said, trouble = self.of("backup-proof"), self.said["trouble"]
        whole = {"trigger": 0, "shut for the copy": sorted(OWNERS), "sealed, then stopped at": [sorted(OWNERS), "upload"], "after it": dict.fromkeys(OWNERS, 200)}
        self.assertEqual(said, whole, json.dumps(trouble, indent=1))
        self.assertEqual(self.of("a backup after it"), whole, json.dumps(trouble, indent=1))

    def test_one_command_opens_after_everything_that_shuts(self):
        self.assertEqual(self.of("after a failed backup"), {
            "seo killed": [1, False], "reopen names what comes first": [2, True, 4], "end-backup": [[0, "BACKUP_ENDED_COPY_IN_DOUBT"], 4], "then reopen": [0, True, "OPENED"],
            "ledger killed": [1, False], "the observer tells": True, "the due comes": [None, None], "reopened": [0, True, "OPENED"], "it was open all the time, and one log is turned over": [1500, True], "seo has printed more than the old limit, and its logs are bounded": 0})


class TheGuardRace(unittest.TestCase):
    def test_a_restart_waits_for_the_answer_to_a_status(self):
        """In the images of f5fa44b6 the status was refused here, and 2 of about 20 backups left the business shut (r30/REAL-PROGRAMS.md)."""
        done = subprocess.run([sys.executable, "-B", str(TESTS / "real_programs.py"), "guard-race"], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "answered, and the guard is back: True"), done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
