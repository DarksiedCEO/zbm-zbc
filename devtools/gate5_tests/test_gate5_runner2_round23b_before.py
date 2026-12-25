"""Round 23, N27 (rt-counterfeit early_change): what ran before the repoint is what was there when the file of the begin was read, not when BEGIN was typed. By the real
commands. Synthetic data only."""
import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round21_claim as claim  # noqa: E402

FOUR, LATE = claim.FOUR, "BEFORE_WAS_MADE_AFTER_THE_BEGIN:"


class Before(claim.Commands):
    def begun_with(self, *changed, same=False, ahead=0):
        """The file of the begin is read (30 s ago); then something deploys these services; then BEGIN is typed. (what the file says, what runs at the begin)"""
        self.new_run("baseline", "decisions")
        self.railway.clear()
        old = {n: {**self.seen_at_baseline[n], **dict(zip(("deployment_id", "deployment_created_at"), rs.running(self.frozen)[n], strict=True))} for n in FOUR}
        new, asked, read = dict(old), self.typed, dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=ahead)

        def typed(prompt):
            if '"BEGIN ' in prompt:
                new.update({n: claim.made(n, 0, old[n]["image_sha256"] if same else "%064x" % (0xabc + i)) for i, n in enumerate(changed)})
            return asked(prompt)
        with patch.object(sr, "ask", typed), patch.object(rs, "captured_at", lambda *a, **k: sr.stamp(read)):
            self.assertIsNone(self.begin(old))
        begun = json.loads(sorted(self.run.glob("rec-*.json"))[-1].read_text())
        self.assertEqual((begun["step"], begun["status"]), (claim.REPOINT, "UNKNOWN"))
        for n in changed:  # the rule of round 22 alone would take it: it was there at the record
            self.assertLess(claim.when(new[n]["deployment_created_at"]), claim.when(begun["at"]))
            self.assertEqual(claim.when(new[n]["deployment_created_at"]) > claim.when(begun["facts"]["images_captured_at"]), not ahead)
        return old, new

    def test_the_change_was_made_before_begin_was_typed(self):
        for changed in (["ledger"], FOUR):
            with self.subTest(changed):
                old, new = self.begun_with(*changed)
                first = sorted(changed)[0]
                self.assertEqual(self.finish(new), LATE + first)
                self.assertEqual(self.finish(old, new), "REPOINT_IMAGE_CHANGED:" + first)
                self.assertEqual((self.asked, self.status_of(claim.REPOINT), sr.status(self.run)["stopped"]), ([], "UNKNOWN", False))
                back = {**new, **{n: claim.made(n, 0, old[n]["image_sha256"]) for n in changed}}  # the way back: the earlier deployment, redeployed
                self.assertIsNone(self.finish(old, back))
                self.merge(back)

    def test_railway_deployed_the_same_image_by_itself(self):
        """No dead end: the truth of the file is `before`, what runs now is another deployment of the same image."""
        old, new = self.begun_with("ledger", same=True)
        with self.assertRaises(sr.Refused) as e:
            ev = self.evidence_of(new)
            self.close(claim.REPOINT, ev)
        self.assertEqual(str(e.exception), LATE + "ledger")
        said = e.exception.more[0]
        self.assertEqual(said["in_that_file"]["deployment_id"], old["ledger"]["deployment_id"])
        self.assertIn("also if the new one ran by the time you typed BEGIN", said["how"])
        self.assertIsNone(self.finish(old, new))
        self.assertEqual(self.asked, [])

    def evidence_of(self, rows):
        ev = claim.T.repoint(self.frozen)
        for n in FOUR:
            ev["services"][n].update(rows[n], before=rows[n])
        return ev

    def test_the_clock_of_the_mac_is_ahead(self):
        """The file is stamped up to 60 seconds after the change; what runs is not what it named: the change is not taken for a wrong copy."""
        for ahead in (20, 55):
            old, new = self.begun_with("ledger", ahead=ahead)
            self.assertEqual(self.finish(new), LATE + "ledger", ahead)
            self.assertEqual(self.asked, [])

    def test_a_wrong_copy_in_the_file_is_still_a_question(self):
        """The file gave another deployment of the Ledger; the true one was there when it was read: it is asked, not refused."""
        truth = {**self.seen_at_baseline, "ledger": claim.made("ledger", 9)}
        self.assertIsNone(self.begin({**truth, "ledger": claim.made("ledger", 6)}))
        self.assertIsNone(self.finish(truth))
        self.assertNotEqual(self.asked, [])


for _n in [n for n in dir(Before) if n.startswith("test_") and n not in vars(Before)]:
    setattr(Before, _n, None)

if __name__ == "__main__":
    unittest.main()
