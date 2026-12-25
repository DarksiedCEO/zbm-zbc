"""Round 25 (rt-gremlin GREMLIN-1): a true row of the guard in other letters, or with a blank, is refused and corrected; it ends nothing. The real begin of both guarded steps."""
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402

WRONG, FATAL = "GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"


def row(status, place="config.load"):
    return {"deployment_status": status, "stopped_at": place}


class Spelling(r19f.Files):
    def given(self, step, *rows):
        return self.begin_step(step, self.ev({**self.guard, "compliance_deployments": list(rows)}), self.ev(self.export))

    def test_letters_and_blanks_end_nothing(self):
        for step in self.STEPS:
            self.at(step)
            for bad in (row("Crashed"), row("crashed"), row(" CRASHED"), row("CRASHED\n"), row("CRASHED", "Config.Load"), row("CRASHED", "config.load "), row("Deploying"), row("Removed", " CONFIG.LOAD")):
                for rows in ((bad,), (row("CRASHED"), bad)):
                    self.assertEqual(self.given(step, *rows), WRONG, (step, rows))
                    self.assertOpen(step, True, rows)
            self.assertIsNone(self.given(step, row("CRASHED")))  # the same run, the word corrected

    @rs.types_the_phrase()
    def test_a_fact_in_other_letters_is_the_same_fact(self):
        for step in self.STEPS:
            for bad in (row("Success"), row("success "), row("Sleeping", ""), row("Crashed", ""), row("Crashed", " "), row("crashed", "listener")):
                self.at(step)
                self.assertEqual(self.given(step, bad), FATAL, (step, bad))
                self.assertOpen(step, False, bad)

    def test_the_refusal_shows_the_word_and_the_right_one(self):
        self.at(self.STEPS[0])
        faults = sr.guard_faults({**self.guard, "compliance_deployments": [row("CRASHED"), row("Crashed", "config.load ")]}, frozenset())
        self.assertEqual([x["wrong"] for x in faults], ["row 2 of compliance_deployments, deployment_status", "row 2 of compliance_deployments, stopped_at"])
        self.assertEqual(faults[0]["your_word"], '"Crashed":NOT_OUR_WORDS')
        self.assertIn('exactly "CRASHED"', faults[0]["it_must_be"])
        self.assertIn('exactly "config.load"', faults[1]["it_must_be"])

    def test_in_a_damaged_file(self):
        for text, want in (('{"compliance_deployments": [{"deployment_status": "Crashed", "stopped_at": "Config.load "}], "x": ', None),
                           ('{"compliance_deployments": [{"deployment_status": "Crashed", "stopped_at": "Config.lo', None),
                           ('{"compliance_deployments": [{"deployment_status": "success", "stopped_at": "Config.load "}], "x": ', FATAL)):
            self.assertEqual(sr.guard_fatal_scan(text.encode()), want, text)


for _n in [n for n in dir(Spelling) if n.startswith("test") and n not in vars(Spelling)]:
    setattr(Spelling, _n, None)

if __name__ == "__main__":
    unittest.main()
