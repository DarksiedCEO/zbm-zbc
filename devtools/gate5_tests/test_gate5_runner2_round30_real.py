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
HEALTH, FIRST = "native health is asked, and it answers 503", "coordinator must run first, and it cannot"
KNOWN = sorted([  # what is wrong today; each needs a decision (r30/ACTIVATION.md)
    *[["owner-activation:" + n, what] for n in OWNERS for what in (HEALTH, FIRST)],
    *[["owner-activation:" + n, "the supervisor refuses to start"] for n in ("legal", "compliance", "finance")],
    ["control-activation", "coordinator refuses to start"], ["control-activation", "observer refuses to start"], ["control-activation", "the coordinator does not open the five: ledger KeyError"], ["control-activation", "a second try stays up, says 200 and opens nothing"],
    ["after control-activation", "seo deployed once more: the front is shut for good"], ["after control-activation", "coordinator deployed once more: the front is shut for good"],
    *[["owner-limits", n + " does not run"] for n in ("legal", "finance")]])


class RealPrograms(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        why = rp.can_run()
        if why is not None and os.environ.get("GITHUB_ACTIONS") != "true":
            raise unittest.SkipTest("the real programs did not run: " + why)
        assert why is None, why
        done = subprocess.run([*rp.as_root(), "unshare", "--net", "--mount", sys.executable, "-B", str(TESTS / "real_programs.py"), "walk", json.dumps(TODAY)], capture_output=True, text=True, timeout=1200)
        assert done.returncode == 0, done.stderr[-3000:]
        cls.said = json.loads(done.stdout.splitlines()[-1])
        cls.seen = {(a, b): v for a, b, v in cls.said["seen"]}

    def of(self, step):
        return {b: v for (a, b), v in self.seen.items() if a == step}

    def test_the_plan_asks_for_nothing_else_that_the_programs_do_not_do(self):
        self.assertEqual(sorted(self.said["found"]), KNOWN)
        self.assertEqual(sorted(self.said["repaired"]), [["compliance", "without COMPLIANCE_ONBOARDING_CALLER_TOKEN"], ["coordinator", "with RAILWAY_RUN_UID=0"], ["finance", "without FIN_ONBOARDING_CALLER_TOKEN"], ["ledger", "with LEDGER_SERVICE_TOKEN"],
                                                         ["legal", "without LEGAL_ONBOARDING_CALLER_TOKEN"], ["observer", "with RAILWAY_RUN_UID=0"]])

    def test_what_runs_before_the_activations(self):
        self.assertEqual(self.of("today"), {n: 200 for n in ("ledger", "legal", "finance", "seo")})
        self.assertEqual(self.of("closed-configuration"), {"legal": 200, "finance": 200, "seo": 200, "compliance": "ended 1", "coordinator": "ended 2", "observer": "ended 2", "backup-trigger": "ended 2"})
        self.assertEqual(self.of("compliance-commission"), {"one-shot": [0, True], "compliance": "ended 1"})
        self.assertEqual((self.seen["secret-commit", "ledger"], self.seen["ledger-switch", "ledger"], self.seen["routing", "ledger"]), (200, 200, 200))

    def test_a_supervisor_can_be_asked_and_the_coordinator_opens_all_five(self):
        for n in OWNERS:
            self.assertEqual(self.seen["owner-activation:" + n, "supervisor"], {"member": n, "phase": "CLOSED", "fenced": False})
        self.assertEqual(self.of("control-activation"), {"opened after the control files were taken away": True, "the stores kept every file": True, "health": dict.fromkeys(OWNERS, 200),
                                                         "D16": [200, ["audit", "fetch", "render", "ai_probe"]], "observer": "ARMED"})

    def test_the_trigger_and_a_backup_as_far_as_it_goes_without_b2(self):
        self.assertEqual((self.seen["crash-notification", "backup-trigger"], self.seen["schedule-activation", "backup-trigger"]), (2, 0))
        said, trouble = self.of("backup-proof"), self.said["trouble"]
        if self.the_known_race(trouble):
            print("KNOWN (guard race, r30/REAL-PROGRAMS.md): this backup left all five shut", file=sys.stderr)
            self.assertEqual((said["sealed, then stopped at"], said["after it"]), ([sorted(OWNERS), "capture"], dict.fromkeys(OWNERS, 503)))
            return
        self.assertEqual(said, {"trigger": 0, "shut for the copy": sorted(OWNERS), "sealed, then stopped at": [sorted(OWNERS), "upload"], "after it": dict.fromkeys(OWNERS, 200)}, json.dumps(trouble, indent=1))

    @staticmethod
    def the_known_race(trouble):
        """One restart is pending, and its owner says nothing of a failure: the coordinator gave up, not the owner."""
        waits = trouble.get("not done", [])
        return len(waits) == 1 and waits[0].endswith(":restart:1 PENDING") and all(trouble[n]["failure"] is None and trouble[n]["fenced"] is False for n in OWNERS)


class TheGuardRace(unittest.TestCase):
    def test_a_restart_during_a_status_is_still_refused(self):
        """Known and not repaired: in 2 of about 20 backups the coordinator gave up here and left the business shut (`repair resume-originals` opens it). Red when the image is repaired: then take the_known_race out as well."""
        done = subprocess.run([sys.executable, "-B", str(TESTS / "real_programs.py"), "guard-race"], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "refused: no stopped guard"), done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
