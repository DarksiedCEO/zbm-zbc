"""Round 22, rule 46 (K24): main_merge_commit is the commit that brought the lane's content: its tree is the reviewed head's and its first parent's is
not. A revert on main and a second squash, which our checklist asks for, pass. Synthetic data only."""
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support  # noqa: E402,F401 - the leak guard
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round19_rules as r19  # noqa: E402

NOT_IT = "MERGE_COMMIT_CHANGED_NOTHING:GIVE_THE_COMMIT_THAT_BROUGHT_THE_LANE"


class TheCommitThatBroughtIt(r19.Git):
    def setUp(self):
        super().setUp()
        self.lane, self.before = (self.git("rev-parse", c + "^{tree}") for c in (self.reviewed, self.base))

    def commit(self, tree, *parents):
        return self.git("commit-tree", tree, *[x for p in parents for x in ("-p", p)], "-m", "m")

    def judged(self, commit, tip=None):
        self.main_is(tip or commit)
        return r13.refused(sr.merge_commit_check, commit, self.reviewed, self.base)

    def test_a_commit_after_the_merge_that_changed_nothing(self):
        squash = self.commit(self.lane, self.base)
        empty = self.commit(self.lane, squash)
        twice = self.commit(self.lane, empty)
        for wrong in (empty, twice):
            self.assertEqual(self.judged(wrong, twice), NOT_IT)
        self.assertIsNone(self.judged(squash, twice))
        true_merge = self.commit(self.lane, self.base, self.reviewed)
        self.assertIsNone(self.judged(true_merge))

    def test_revert_and_second_squash(self):
        """Both squashes brought the content; the revert between them did not. What our checklist tells the operator to do passes."""
        first = self.commit(self.lane, self.base)
        reverted = self.commit(self.before, first)
        second = self.commit(self.lane, reverted)
        self.assertIsNone(self.judged(second))
        self.assertIsNone(self.judged(first, second))
        self.assertEqual(self.judged(reverted, second), "MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD")
        self.assertEqual(self.judged(self.commit(self.lane, second)), NOT_IT)

    def test_a_revert_of_the_revert(self):
        """It brings the content back, as a second squash does: git cannot tell them apart, and the note claims no more than what was asked."""
        back = self.commit(self.lane, self.commit(self.before, self.commit(self.lane, self.base)))
        self.assertIsNone(self.judged(back))
        self.assertIn("its tree is exactly the pinned reviewed head's and its first parent's is not", sr.merge_commit_check(back, self.reviewed, self.base))

    def test_the_planned_merge(self):
        """The rehearsal's stand-in for the squash that does not exist yet passes the same check."""
        planned = sr.PlannedMerge(self.reviewed)
        self.assertIsNone(r13.refused(sr.merge_commit_check, "f" * 40, self.reviewed, self.base, planned))


for _n in [n for n in dir(r19.Git) if n.startswith("test")]:
    setattr(TheCommitThatBroughtIt, _n, None)
del _n


if __name__ == "__main__":
    unittest.main()
