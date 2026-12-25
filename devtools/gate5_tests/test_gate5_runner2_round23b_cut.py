"""Round 23, N2 (rt-puppeteer n3_cut): a refusal that is cut leaves no foreign word without its quotes: it is cut between whole labels, never inside one. Synthetic data only."""
import contextlib
import io
import random
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import credential_plan as cp  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402

ADVICE = "_USE_A_NEW_RUN_DIRECTORY"
MARKED = re.compile(r'"[^"]*"(\[CUT:\d+\])?:NOT_OUR_WORDS')


def quoted(word):
    """A word of somebody else's as a refusal shows it: written here by hand, not by the code."""
    return '"%s"%s:NOT_OUR_WORDS' % (word[:80], "[CUT:%d]" % len(word) if len(word) > 80 else "")


class Cut(unittest.TestCase):
    def test_between_whole_labels(self):
        labels = ["legal:names-extra:" + quoted(c * 12 + ADVICE) for c in "ABCDEF"]
        got = cp.shortened("CONVERGE_BEGIN_DRIFT:" + ";".join(labels), 300)
        head, _, tail = got.partition("...[CUT:")
        self.assertEqual(head, "CONVERGE_BEGIN_DRIFT:" + labels[0] + ";" + labels[1] + ";")
        self.assertEqual(tail.partition("]...")[2], labels[5])
        self.assertEqual(int(tail.partition("]")[0]), len(";".join(labels[2:5]) + ";"))

    def test_the_end_stays(self):
        """What to do stands at the end; a label longer than the end that is kept stays whole."""
        long = "legal:names-extra:" + quoted("STEP_0_HAS_FAILED_HERE_SO_THIS_RUN_IS_LOST_CLOSE_IT_AND" + ADVICE)
        for most in (200, 300):
            got = cp.shortened("X:" + ";".join([long] * 5) + ":READ_BOTH_AGAIN", most)
            self.assertTrue(got.endswith(long.partition(":names-extra:")[2] + ":READ_BOTH_AGAIN"), got)
            self.assertEqual(MARKED.sub("", got).count('"'), 0)

    def test_any_text(self):
        rng = random.Random(23)
        for _ in range(4000):
            words = [quoted("".join(rng.choice('ABC_ x;,:') for _ in range(rng.randrange(1, 120)))) for _ in range(rng.randrange(1, 12))]
            text = "CODE:" + rng.choice(",;").join(rng.choice(("legal:names-extra:", "")) + w for w in words) + rng.choice(("", ":READ_BOTH_AGAIN"))
            most = rng.choice((60, 80, 100, 200, 300))
            got = cp.shortened(text, most)
            self.assertLessEqual(len(got), most)
            self.assertNotIn('"', MARKED.sub("", got), (most, text))
            if len(text) > most:
                n, tail = int(got.split("...[CUT:")[-1].split("]")[0]), got.split("]...")[-1]
                self.assertEqual(got.split("...[CUT:")[0] + text[len(got.split("...[CUT:")[0]):][:n] + tail, text)

    def test_a_word_longer_than_everything(self):
        got = cp.shortened("CODE:" + quoted("A" * 79), 60)
        self.assertEqual(got, "CODE:...[CUT:95]...")


class TheRealRefusal(r13.LiveBase):
    def test_many_names_that_read_like_advice(self):
        """begin closed-configuration on an export with names nobody planned, as the program's last line prints it."""
        self.fresh_run()
        self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources")
        for n in (3, 5):
            for width in (25, 33, 39):
                e = rs.plan_export(self.frozen, captured=rs.captured_at())
                r13.svc(e, "legal")["variableNames"] += [chr(65 + i) * (width - len(ADVICE)) + ADVICE for i in range(n)]
                with patch.object(sr, "open_blockers", lambda n: []), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(sr.Refused) as c:
                    self.call("begin", "closed-configuration", "--evidence", self.ev(e))
                shown = cp.shortened(sr.safe_text(c.exception), 300)
                self.assertTrue(shown.startswith("CONVERGE_BEGIN_DRIFT:legal:names-extra:"), shown)
                self.assertTrue(shown.endswith(":NOT_OUR_WORDS"), shown)
                self.assertNotIn(ADVICE, MARKED.sub("", shown))
                self.assertNotIn('"', MARKED.sub("", shown))


for _n in [n for n in dir(TheRealRefusal) if n.startswith("test_") and n not in vars(TheRealRefusal)]:
    setattr(TheRealRefusal, _n, None)

if __name__ == "__main__":
    unittest.main()
