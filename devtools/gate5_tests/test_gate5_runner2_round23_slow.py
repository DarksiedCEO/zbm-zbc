"""Round 23 (N29): a slow machine turns no walk red, and costs an operator nothing. The machine here loses 5 seconds at every command, between the making of a file and its use:
a whole sitting takes minutes longer than the 20 seconds the fixtures' times are ahead. The runner's rules of freshness are its own. Synthetic data only."""
import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402


class SlowMachine(T.WholeSittingWiring):
    SECONDS = 5
    test_init_twice_refuses = None

    def setUp(self):
        lost, real = [0], dt.datetime

        class Clock(real):
            @classmethod
            def now(cls, tz=None):
                return real.now(tz) + dt.timedelta(seconds=lost[0])
        self.lost = lost
        self.enterContext(patch.object(dt, "datetime", Clock))
        super().setUp()

    def call(self, *a, **k):
        self.lost[0] += self.SECONDS
        return super().call(*a, **k)

    def test_full_run(self):
        super().test_full_run()
        self.assertGreater(self.lost[0], 200)


class TakenAgain(r19f.Files):
    def test_a_guard_that_grew_too_old_is_read_again_and_nothing_is_lost(self):
        for step in self.STEPS:
            self.at(step)
            before = len(list(self.run.glob("rec-*.json")))
            old = {**self.guard, "captured_at": rs.captured_at(-31 * 60)}
            self.assertEqual(self.begin_step(step, self.ev(old), self.ev(self.export)), "GUARD_NOT_FRESH")
            self.assertEqual((sr.status(self.run)["stopped"], self.status_of(step), len(list(self.run.glob("rec-*.json")))), (False, None, before))
            self.assertIsNone(self.begin_step(step, self.ev(self.guard), self.ev(self.export)))


for _n in [n for n in dir(TakenAgain) if n.startswith("test_") and n not in vars(TakenAgain)]:
    setattr(TakenAgain, _n, None)
del _n

if __name__ == "__main__":
    unittest.main()
