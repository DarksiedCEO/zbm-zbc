"""Round 23, N25 (rt-nemesis clock_set_right): the clock was ahead while one command wrote its record, and is right again. Every later command told him to set the right clock; obeyed,
that made Railway's times older than his steps. Synthetic data only."""
import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as operator  # noqa: E402

U = dt.timezone.utc
WHICH = "CLOCK_IS_BEHIND_THE_LAST_RECORD:IF_THE_NETWORK_SAYS_THE_SAME_TIME_WAIT_AND_NEVER_SET_IT"
NOW = dt.datetime(2026, 12, 28, 17, 0, 0, 500000, tzinfo=U)


def said(last, limits=(), now=NOW):
    try:
        sr.clock_not_before(last, now, limits)
    except sr.Refused as e:
        return str(e), e.more
    return None


class AheadForOneCommand(operator.Sitting):
    def test_waiting_with_the_right_clock_goes_on(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        for step in ("baseline", "decisions", "production-branch-repoint"):
            self.assertIsNone(self.begin(step, self.files(step)), step)
            if step != "decisions":
                self.assertIsNone(self.close(step, self.close_file(step)), step)
        self.clock_ahead = 3 * 3600
        self.assertIsNone(self.begin("merge", self.files("merge")))
        self.clock_ahead = 0
        self.production.wait(minutes=5)
        self.assertEqual(self.state(), (7, False))
        heard, real = [], sr.refused_with
        with patch.object(sr, "refused_with", lambda code, more: (heard.append(more), real(code, more))[1]):
            self.assertEqual(self.close("merge", self.close_file("merge")), WHICH)
        rows = heard[-1]
        self.assertEqual(self.state(), (7, False))
        self.assertEqual(rows[-1], {"how": "then give the same command again"})
        self.assertEqual([r["if_you_wait"] for r in rows[3:-1]], ["closed-configuration must be closed within 6 hours of the last full comparison"])
        until = dt.datetime.fromisoformat(rows[2]["wait_until"]["utc"].replace("Z", "+00:00"))
        self.production.at = until
        self.assertIsNone(self.close("merge", self.close_file("merge", again=True)))
        self.assertIsNone(self.begin("new-resources", self.files("new-resources")))


class WhatItSays(unittest.TestCase):
    def test_the_network_decides_and_the_wait_has_an_end(self):
        code, rows = said(dt.datetime(2026, 12, 28, 20, 15, 12, 36000, tzinfo=U))
        self.assertEqual(code, WHICH)
        self.assertIn("compare the clock of this computer with https://time.gov or a phone", rows[0]["first"])
        self.assertEqual(rows[0]["last_record"], "2026-12-28T20:15:12.036000+00:00")
        self.assertIn("so that it shows the time of the network", rows[1]["if_they_differ"])
        self.assertIn("NEVER set it to another time than the network's", rows[2]["if_they_agree"])
        self.assertEqual(rows[2]["wait_until"], {"utc": "2026-12-28T20:15:13.000000Z", "america_los_angeles": "2026-12-28 12:15:13 PST"})
        self.assertIn("deploy once more (never the one-shot", rows[2]["afterwards"])
        self.assertNotIn("CUT", json.dumps(rows))
        self.assertIsNone(said(dt.datetime(2026, 12, 28, 20, 15, 12, 36000, tzinfo=U), now=dt.datetime(2026, 12, 28, 20, 15, 13, tzinfo=U)))

    def test_a_short_wait_says_the_same(self):
        for behind, code in ((0.5, "CLOCK_IS_BEHIND_THE_LAST_RECORD:WAIT_1_SECONDS_AND_TRY_AGAIN"), (120, "CLOCK_IS_BEHIND_THE_LAST_RECORD:WAIT_120_SECONDS_AND_TRY_AGAIN"),
                             (120.5, WHICH)):
            got, rows = said(NOW + dt.timedelta(seconds=behind))
            self.assertEqual((got, sorted(rows[2])), (code, ["afterwards", "if_they_agree", "wait_until"]))

    def test_what_the_wait_leaves_of_the_limits(self):
        last = dt.datetime(2026, 12, 28, 20, 0, tzinfo=U)  # the wait ends at 20:00:01
        for minutes, left in ((61, "60 minutes"), (1, "0 minutes")):
            self.assertEqual(said(last, [("x", last + dt.timedelta(minutes=minutes))])[1][3]["left_then"], left)
        for seconds in (1, 0, -3600):
            row = said(last, [("x", last + dt.timedelta(seconds=seconds))])[1][3]
            self.assertTrue(row["left_then"].startswith("none: this run cannot be completed. Do not set the clock"), row)

    def test_the_limits_of_a_run(self):
        due = dt.datetime(2026, 12, 29, 11, tzinfo=U)
        row = lambda step, status="PASS", **facts: {"step": step, "status": status, "at": NOW.isoformat(), "facts": facts}  # noqa: E731
        base, conf = row("baseline"), row("closed-configuration", first_due_utc_seconds=int(due.timestamp()))
        six, one = "closed-configuration must be closed within 6 hours of the last full comparison", "control-activation and schedule-activation must be closed one hour before the first due"

        def limits(kind, *chain):
            return sr.limits_of(type("R", (), {"m": {"kind": kind}, "chain": sr.Chain(list(chain), "0" * 64, False)})())
        ends, deadline = NOW + dt.timedelta(hours=6), dt.datetime(2026, 12, 29, 10, tzinfo=U)
        for kind, chain, want in (("sitting", (), []), ("sitting", (base,), [(six, ends)]), ("sitting", (base, conf), [(one, deadline)]), ("admission", (base,), []),
                                  ("sitting", (base, conf, row("control-activation")), [(one, deadline)]),
                                  ("sitting", (base, conf, row("control-activation"), row("schedule-activation", "UNKNOWN")), [(one, deadline)]),
                                  ("sitting", (base, conf, row("control-activation"), row("schedule-activation")), [])):
            self.assertEqual(limits(kind, *chain), want)


if __name__ == "__main__":
    unittest.main()
