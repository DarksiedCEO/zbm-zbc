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
    def test_a_word_in_other_letters_is_no_word(self):
        """Round 26: every word is typed exactly, the one of the fact too: the refusal shows it."""
        for step in self.STEPS:
            self.at(step)
            for bad in (row("Success"), row("success "), row("Sleeping", ""), row("Crashed", ""), row("Crashed", " "), row("crashed", "listener"), row("CRASHED", "Past config.load")):
                self.assertEqual(self.given(step, bad), WRONG, (step, bad))
                self.assertOpen(step, True, bad)
            self.assertEqual(self.given(step, row("crashed", "past config.load")), FATAL)
            self.assertOpen(step, False, step)

    def test_the_refusal_shows_the_word_and_the_right_one(self):
        self.at(self.STEPS[0])
        with self.assertRaises(sr.Refused) as no:
            sr.guard_fatal_first({**self.guard, "compliance_deployments": [row("CRASHED"), row("Crashed"), row("CRASHED", "config.load ")]})
        rows = [x for x in no.exception.more if "row" in x]
        self.assertEqual([x["row"] for x in rows], [2, 3])
        self.assertEqual(rows[0]["your_word"], '"Crashed":NOT_OUR_WORDS')
        self.assertIn('exactly "CRASHED"', rows[0]["it_must_be"])
        self.assertIn('exactly "config.load"', rows[1]["it_must_be"])

for _n in [n for n in dir(Spelling) if n.startswith("test") and n not in vars(Spelling)]:
    setattr(Spelling, _n, None)

if __name__ == "__main__":
    unittest.main()
