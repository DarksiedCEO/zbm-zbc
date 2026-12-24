"""Gate 5 sitting runner, round 11b (eng-gate5-runner2, Dec 22 2026): PENDING items A and B of
/home/claude/briefs/gate5-runner2-round11.md, approved by Andre (typed, 2026-12-22 00:02 PT, "Yes"; coordinator
message round 11b).

A. Sitting 1 runs in one session: D12's resolution text replaced; the BASELINE_STALE advice no longer offers a fresh-run
   recovery; the control/schedule-activation deadline (first due minus 60 min) is printed at the closed-configuration
   PASS and in status.
B. Each admission run's admission attestation names that run (admission_run_id), so a marker burned in one admission
   run (rt-nemesis business-logic-abuse:1542) never blocks another.

Claims, worded exactly: the tests in this file fail or error on 2ea91538 (round 11), EXCEPT the tests whose names start
with `test_positive_control_` (they pass there too). Per-test results:
/home/claude/notes/gate5-runner2/r11/round11b-tests-on-2ea91538.log. Offline and synthetic only.
"""

import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
sys.path.insert(0, str(REPO / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round10 as r10  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
from runner2_support import att  # noqa: E402
from test_gate5_runner2_round3 import first_due, staged  # noqa: E402
from test_gate5_runner2_round9 import live  # noqa: E402

U = dt.timezone.utc
D12_TEXT = (
    "Sitting 1 runs in one continuous session, starting in the morning, from baseline through schedule-activation, "
    "with short breaks only. There is no part 1 and no later session. First due: the observer arms "
    "BACKUP_FIRST_DUE_UTC_SECONDS at its first start and refuses any later change, so the value is chosen at "
    "closed-configuration: 11:00 UTC on the calendar day after the America/Los_Angeles date of the "
    "closed-configuration close. The runner accepts exactly that value there and records it; schedule-activation must "
    "read back the recorded value. Control-activation and schedule-activation must finish by 02:00 PST (03:00 PDT) on "
    "the next Los Angeles morning.")


def d12(obj):
    return next(r for r in obj["decisions"] if r["id"] == "D12-sitting-date")


class OneSession(r11.Admission):

    def test_d12_text_is_the_approved_text(self):
        old = {"id": "D12-sitting-date", "status": "RESOLVED", "blocks": ["schedule-activation"],
               "question": "Sitting date. The first-due timestamp is derived from it (11:00 UTC the day after the "
                           "America/Los_Angeles completion date) and must be in the future."}  # as at 5fde0065
        new = d12(live())
        self.assertEqual(new["resolution"], D12_TEXT)
        self.assertEqual(new["decided_by"], "Andre, 2026-11-18; updated Andre 2026-12-22")
        self.assertEqual({k: new[k] for k in ("id", "status", "question", "blocks")},
                         {k: old[k] for k in ("id", "status", "question", "blocks")})

    def test_baseline_stale_advice_offers_no_fresh_run(self):
        text = " ".join(sr.BY_NAME["closed-configuration"]["actions"])
        self.assertNotIn("start a fresh run", text)
        self.assertIn("NO fresh-run recovery", text)
        self.assertIn("contact the coordinator", text)

    def test_deadline_is_one_hour_before_the_first_due(self):
        winter = sr.first_due_for(dt.datetime(2026, 12, 21, 17, tzinfo=U))  # 09:00 PST close
        self.assertEqual(sr.first_due_deadline(winter),
                         {"utc": "2026-12-22T10:00:00Z", "america_los_angeles": "2026-12-22 02:00 PST"})
        summer = sr.first_due_for(dt.datetime(2026, 7, 1, 16, tzinfo=U))  # 09:00 PDT close
        self.assertEqual(sr.first_due_deadline(summer),
                         {"utc": "2026-07-02T10:00:00Z", "america_los_angeles": "2026-07-02 03:00 PDT"})

    def test_closed_configuration_pass_and_status_print_the_deadline(self):
        self.begin_open("closed-configuration")
        self.out.truncate(0)
        self.out.seek(0)
        from runner2_support import closed_configuration_close
        self.assertEqual(self.close("closed-configuration", closed_configuration_close(self.frozen, first_due())), 0)
        at = dt.datetime.fromtimestamp(first_due() - 3600, dt.timezone.utc)  # one hour before; the literals are pinned above
        want = {"utc": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "america_los_angeles": at.astimezone(__import__("zoneinfo").ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d %H:%M %Z")}
        last = json.loads(self.out.getvalue().strip().splitlines()[-1])
        self.assertEqual(last["control_schedule_activation_deadline"], want)
        self.assertEqual(sr.status(self.run)["control_schedule_activation_deadline"], want)

    def test_positive_control_no_deadline_before_closed_configuration(self):
        """Positive control (holds on 2ea91538 too)."""
        self.history("baseline")
        self.assertNotIn("control_schedule_activation_deadline", sr.status(self.run))


class AdmissionRunIdentity(r11.Admission):
    """rt-nemesis business-logic-abuse:1542: one key-store outage while the admission attestation was claimed left a
    marker that refused every later admission run's attestation (EVIDENCE_ALREADY_USED)."""

    def to_admission(self):
        self.bound(upto="admission")
        self.adm(self.d, self.adm_plan, "begin", "admission")

    def test_attestation_must_name_this_admission_run(self):
        self.to_admission()
        self.assertExact("ADMISSION_RUN_ID_REQUIRED", self.adm, self.d, self.adm_plan, "close", "admission",
                         "--result", "PASS", "--evidence", self.ev(att("admission")))
        other = dict(att("admission"), admission_run_id=sr.load_manifest(self.run)[0]["run_id"])
        self.assertExact("ADMISSION_RUN_ID_NOT_THIS_RUN", self.adm, self.d, self.adm_plan, "close", "admission",
                         "--result", "PASS", "--evidence", self.ev(other))
        self.assertEqual(self.adm(self.d, self.adm_plan, "close", "admission", "--result", "PASS", "--evidence",
                                  self.ev(att("admission", self.d))), 0)

    def test_a_burned_marker_in_one_admission_run_does_not_block_the_next(self):
        self.to_admission()
        d1 = self.d
        real, calls = self.ks.set_registry, []

        def outage(rid, value):  # the key store refuses the registry anchor once, after the PASS commit
            calls.append(rid)
            if len(calls) == 1:
                raise sr.Refused("KEYSTORE_WRITE_FAILED")
            return real(rid, value)
        with patch.object(self.ks, "set_registry", outage):
            self.assertRefusedIn("KEYSTORE_WRITE_FAILED", self.adm, d1, self.adm_plan, "close",
                                 "admission", "--result", "PASS", "--evidence", self.ev(att("admission", d1)))
        self.assertEqual(sr.record(d1, "admission")["status"], "UNKNOWN")  # round 20: refused before the commit
        d2 = self.adm_dir()  # a new admission run on the same complete, unstopped sitting 1
        self.assertEqual(self.init_adm(self.adm_plan, d2, self.run), 0)
        with patch.object(sr, "open_blockers", lambda n: []):
            r11.chain_pass(d2, self.adm_plan, "baseline", "decisions", "capacity")
            self.adm(d2, self.adm_plan, "begin", "admission")
            self.assertEqual(self.adm(d2, self.adm_plan, "close", "admission", "--result", "PASS", "--evidence",
                                      self.ev(att("admission", d2))), 0)
        self.assertEqual(sr.status(d2)["run"], "ADMISSION_RUN_COMPLETE")

    def test_begin_admission_prints_the_run_id(self):
        self.bound(upto="admission")
        self.out.truncate(0)
        self.out.seek(0)
        self.adm(self.d, self.adm_plan, "begin", "admission")
        shown = json.loads(self.out.getvalue().split('\n{"step": "admission", "status": "UNKNOWN"')[0])
        self.assertEqual(shown["admission_run_id"], sr.load_manifest(self.d)[0]["run_id"])


if __name__ == "__main__":
    unittest.main()
