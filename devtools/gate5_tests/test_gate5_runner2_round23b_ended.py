"""Round 23, after N15 (tools/probe_building.py): a deployment of Compliance that is still starting is made known by no file: replaced before it stopped, no row of the guard could be
written for it. Whole sittings by the runner's own commands (honest_operator). Synthetic data only."""
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round22b_operator as o22  # noqa: E402
import test_gate5_runner2_round23b_seven as seven  # noqa: E402

STARTING = ("BUILDING", "DEPLOYING", "INITIALIZING", "QUEUED", "WAITING", "REMOVING")
CLOSED, COMMIT = "closed-configuration", "secret-commit"
CLOSES = {"new-resources": None, CLOSED: "converged_export", "capacity": "end_state_export"}  # every close that takes an export
service, CHECKLIST = o22.service, " ".join((TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md").read_text().split())


class NotEnded(seven.Base):
    def shows(self, export, word):
        service(export, "compliance")["latestDeployment"]["status"] = word

    def test_every_word_at_the_close(self):
        self.up_to(CLOSED)
        self.assertIsNone(self.begin(CLOSED, self.files(CLOSED)))
        ev = self.close_file(CLOSED)
        for word in STARTING:
            self.shows(ev["converged_export"], word)
            before = self.state()
            got, more = self.more("close", CLOSED, "--result", "PASS", "--evidence", self.ev(ev))
            self.assertEqual(got, "COMPLIANCE_HAS_NOT_ENDED_ITS_START:%s:WAIT_AND_EXPORT_AGAIN" % word)
            self.assertEqual(self.state(), before)
            self.assertEqual(more[0]["wait_for"], ["compliance"])
            for x in ("nothing is recorded", "minutes, not hours", "config.load", "export again"):
                self.assertIn(x, more[0]["how"])
        for word in ("FAILED", "REMOVED"):  # these are at their end
            rs.restart(self)
            self.up_to(CLOSED)
            self.assertIsNone(self.begin(CLOSED, self.files(CLOSED)))
            ev = self.close_file(CLOSED)
            self.shows(ev["converged_export"], word)
            self.assertIsNone(self.close(CLOSED, ev), word)

    def test_every_other_file_with_an_export(self):
        """At each begin and close of a sitting that takes a full export: refused, nothing recorded, and the same file with the end of the start passes."""
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        asked = []

        def once_more(step, export, send):
            ld = service(export, "compliance")["latestDeployment"]
            if ld is None:
                return
            real, ld["status"], before = ld["status"], "DEPLOYING", self.state()
            self.assertIn("NOT_ENDED_ITS_START" if step != "capacity" else "SERVICE_NOT_RUNNING_YET:compliance", send(), step)
            self.assertEqual(self.state(), before, step)
            ld["status"] = real
            asked.append(step)
        for step in o22.STEPS:
            files = self.files(step)
            for _, x in files:
                if "environment" in x:
                    once_more(step, x, lambda f=files, s=step: self.begin(s, f))
            self.assertIsNone(self.begin(step, files), step)
            if step not in ("decisions", "secret-provision"):
                ev = self.close_file(step)
                if step in CLOSES:
                    once_more(step, ev if CLOSES[step] is None else ev[CLOSES[step]], lambda e=ev, s=step: self.close(s, e))
                self.assertIsNone(self.close(step, ev), step)
        self.assertLessEqual({CLOSED, "secret-provision", COMMIT, "compliance-commission", "capacity"}, set(asked))

    def test_what_to_do_when_a_log_ends_in_the_build(self):
        """The refusal and the checklist lead nobody into a row that ends the run."""
        self.up_to(COMMIT)
        self.production.deploy("compliance")
        (_, guard), (_, export) = self.files(COMMIT)
        short = {**guard, "compliance_deployments": guard["compliance_deployments"][:1]}
        got, more = self.more("begin", COMMIT, "--evidence", self.ev(short), "--production-export", self.ev(export))
        self.assertIn("GUARD_HAS_FEWER_ROWS", got)
        for text in (more[-1]["how"], CHECKLIST.replace("`", "").replace("*", "")):
            self.assertIn("ends in the build, or nobody knows where it stopped: give no guard, type nothing, leave the step as it is and contact the coordinator", text)
            self.assertNotIn("stopped_at where its log ends", text)
        self.assertIs(self.state()[1], False)


for _n in [n for n in dir(NotEnded) if n.startswith("test_") and n not in vars(NotEnded)]:
    setattr(NotEnded, _n, None)

if __name__ == "__main__":
    unittest.main()
