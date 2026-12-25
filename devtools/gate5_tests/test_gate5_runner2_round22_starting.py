"""Round 22, rule 57 (Q-f, approved by Andre 2026-12-24 07:09 PT, exactly this scope): a guard whose only fault is a Compliance deployment that is still starting
(BUILDING, DEPLOYING, INITIALIZING, QUEUED, WAITING) refuses plainly. Round 26 (one table; test_gate5_runner2_round26_guard has it whole): so do REMOVING, SUCCESS and SLEEPING, which may
still change by themselves; a word that says nothing with its place is a wrong form. Every word at both guarded steps through the real begin command. Synthetic data only."""
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402

PLAIN, FATAL = "COMPLIANCE_IS_STILL_STARTING:WAIT_AND_READ_THE_GUARD_AGAIN", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"
WRONG = "GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN"  # Q-b: plain
WORDS = {  # every word of Railway's list
    "BUILDING": PLAIN, "DEPLOYING": PLAIN, "INITIALIZING": PLAIN, "QUEUED": PLAIN, "WAITING": PLAIN,
    "SUCCESS": PLAIN, "SLEEPING": PLAIN, "SKIPPED": WRONG, "NEEDS_APPROVAL": WRONG, "REMOVING": PLAIN,
    "CRASHED": None, "FAILED": None, "REMOVED": None}
CRASHED, RUNS = {"deployment_status": "CRASHED", "stopped_at": "config.load"}, {"deployment_status": "SUCCESS", "stopped_at": "past config.load"}


class Starting(r19f.Files):
    def given(self, step, rows, **more):
        return self.begin_step(step, self.ev({**self.guard, "compliance_deployments": rows, **more}), self.ev(self.export))

    @rs.types_the_phrase()
    def test_every_word_at_both_steps(self):
        for step in self.STEPS:
            self.at(step)
            for word, want in WORDS.items():
                for where in ("", "config.load"):
                    row = {"deployment_status": word, "stopped_at": where}
                    if want is None and where == "":  # it stopped, and not at config.load
                        want_here = WRONG
                    elif want is None:
                        continue  # the honest guard: below
                    else:
                        want_here = want
                    for rows in ([row], [CRASHED, row], [row, CRASHED], [row, RUNS]):
                        code = FATAL if RUNS in rows else want_here
                        self.assertEqual(self.given(step, rows), code, (step, rows))
                        self.assertOpen(step, code != FATAL, (step, rows))
                        if code == FATAL:
                            self.at(step)
            self.assertEqual(self.given(step, [{"deployment_status": "BUILDING", "stopped_at": ""}]), PLAIN)
            self.assertIsNone(self.given(step, [CRASHED]))  # the same run: the guard read again begins the step
            self.assertEqual(self.status_of(step), "UNKNOWN")

    @rs.types_the_phrase()
    def test_another_fault_in_the_same_guard(self):
        for step in self.STEPS:
            for word in [w for w, want in WORDS.items() if want == PLAIN]:
                row = {"deployment_status": word, "stopped_at": ""}
                for rows, more, code in (([row], {"railway_config_apply_used": True}, "RAILWAY_CONFIG_APPLY_USED"), ([row], {"extra": 1}, WRONG),
                                         ([row], {"captured_at": "2026-02-30T00:00:00Z"}, WRONG), ([{**row, "stopped_at": "listener"}], {}, WRONG), ([{**row, "stopped_at": "past config.load"}], {}, FATAL)):
                    self.at(step)
                    self.assertEqual(self.given(step, rows, **more), code)
                    self.assertOpen(step, code == WRONG, (step, word, code))


for _n in [n for n in dir(Starting) if n.startswith("test") and n not in vars(Starting)]:
    setattr(Starting, _n, None)

if __name__ == "__main__":
    unittest.main()
