"""Round 23, after N15 (tools/probe_building.py): a deployment of Compliance that is still starting is made known by no file: replaced before it stopped, no row of the guard could be
written for it. Whole sittings by the runner's own commands (honest_operator). Synthetic data only."""
import json
import sys
import types
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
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
            for x in ("minutes, not hours", "config.load", "export again"):
                self.assertIn(x, more[0]["how"])
        for word, more in (("CRASHED", {}), ("REMOVED", {"log_ends_at": "config.load"})):
            rs.restart(self)
            self.up_to(CLOSED)
            self.assertIsNone(self.begin(CLOSED, self.files(CLOSED)))
            ev = self.close_file(CLOSED)
            self.shows(ev["converged_export"], word)
            service(ev["converged_export"], "compliance")["latestDeployment"].update(more)
            self.assertIsNone(self.close(CLOSED, ev), word)

    def test_failed(self):
        """Taken only when the file says that its log ends at config.load: whichever word Railway uses for that, the sitting goes on; and one that never started is not made known."""
        self.up_to(CLOSED)
        self.assertIsNone(self.begin(CLOSED, self.files(CLOSED)))
        ev = self.close_file(CLOSED)
        ld = service(ev["converged_export"], "compliance")["latestDeployment"]
        ld["status"], before = "FAILED", self.state()
        for word in ("REMOVED", "SKIPPED", "NEEDS_APPROVAL"):
            ld["status"] = word
            self.assertEqual((self.close(CLOSED, ev), self.state()), ("COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:%s:LOOK_AT_ITS_LOG" % word, before))
        ld["status"] = "FAILED"
        for place in (None, "the image pull", "listening", "CONFIG.LOAD"):
            ld.pop("log_ends_at", None)
            if place is not None:
                ld["log_ends_at"] = place
            got, more = self.more("close", CLOSED, "--result", "PASS", "--evidence", self.ev(ev))
            self.assertEqual((got, self.state()), ("COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:FAILED:LOOK_AT_ITS_LOG", before), place)
            self.assertEqual((more[0]["compliance_deployment"], more[0]["your_file_says_its_log_ends_at"]), (ld["id"], place and "a text of %d characters that is not shown" % len(place)))  # round 27: a pasted log line is not printed
            for x in ("deploy Compliance once more", '"log_ends_at": "config.load"', "contact the coordinator"):
                self.assertIn(x, more[0]["how"])
        ld["status"] = "CRASHED"  # any other place, whatever the word
        ld["log_ends_at"] = "listening"
        self.assertIn("DID_NOT_STOP_AT_CONFIG_LOAD:CRASHED", self.close(CLOSED, ev))
        ld["status"], ld["log_ends_at"] = "FAILED", "config.load"
        self.assertIsNone(self.close(CLOSED, ev))

    def test_an_image_that_was_not_pulled(self):
        """The case the run was lost by: it never started, he deploys it once more, and the guard has no row for the first."""
        self.up_to(CLOSED)
        self.assertIsNone(self.begin(CLOSED, self.files(CLOSED)))
        ev = self.close_file(CLOSED)
        ld = service(ev["converged_export"], "compliance")["latestDeployment"]
        ld["status"], first = "FAILED", ld["id"]
        self.assertIn("LOOK_AT_ITS_LOG", self.close(CLOSED, ev))
        self.production.deploy("compliance")
        self.assertIsNone(self.close(CLOSED, self.close_file(CLOSED, again=True)))
        self.assertIsNone(self.begin("secret-provision", self.files("secret-provision")))
        files = self.files(COMMIT)
        self.assertNotIn(first, json.dumps(self.chain()))
        self.assertIsNone(self.begin(COMMIT, files))

    def test_the_freeze(self):
        """What the plan is frozen from is known from the first step on: the same rule; and the key has its place on Compliance alone."""
        text = (TESTS.parents[1] / "docs/deploy/gate5-examples/full-export.json").read_text()

        def freeze(word, name="compliance", **more):
            b = json.loads(text)
            service(b, name)["latestDeployment"] = {"id": "00000000-0000-4000-8000-00000000ffff", "at": b["captured_at"], "status": word, **more}
            try:
                fp.freeze(json.dumps(b), rs.reviewed_head())
            except fp.Refused as e:
                return str(e), getattr(e, "more", ())
            return None
        for word in STARTING:
            got, more = freeze(word)
            self.assertEqual((got, more[0]["wait_for"]), ("COMPLIANCE_HAS_NOT_ENDED_ITS_START:%s:WAIT_AND_EXPORT_AGAIN" % word, ["compliance"]))
        for word in ("FAILED", "REMOVED", "SKIPPED", "NEEDS_APPROVAL"):
            got, more = freeze(word)
            self.assertEqual(got, "COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:%s:LOOK_AT_ITS_LOG" % word)
            self.assertIn("eploy Compliance once more before you freeze; it must end at config.load", more[0]["how"])
            self.assertEqual((freeze(word, log_ends_at="config.load") or (None,))[0], None if word in ("FAILED", "REMOVED") else got)  # round 25: the guard takes no row SKIPPED
        for word in ("SUCCESS", "SLEEPING"):  # round 25 (CF1): it is up, so it went past config.load; a log_ends_at beside it changes nothing
            for more in ({}, {"log_ends_at": "config.load"}):
                got, lines = freeze(word, **more)
                self.assertEqual((got, lines[0]["status"]), ("COMPLIANCE_RUNS_BEFORE_COMMISSIONING:WAIT_AND_EXPORT_AGAIN", word))
                self.assertIn("do not freeze; do not stop, delete or deploy anything, and contact the coordinator", lines[0]["how"])
        self.assertIn("### Days before the freeze: Compliance", CHECKLIST)
        self.assertEqual(freeze("FAILED", log_ends_at="the image pull")[0], "COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD:FAILED:LOOK_AT_ITS_LOG")
        for kept in (freeze("CRASHED"), freeze("CRASHED", log_ends_at="config.load"), freeze("FAILED", "finance")):
            self.assertIsNone(kept)
        self.assertEqual(freeze("FAILED", "finance", log_ends_at="config.load")[0], "BASELINE_VALUE:latestDeployment")
        self.assertEqual(freeze("FAILED", log_ends_at=7)[0], "BASELINE_VALUE:latestDeployment.log_ends_at")

    def test_a_new_deployment_before_the_freeze_changes_nothing_else(self):
        """The checklist sends the operator there: the plan is the same but for that deployment and the digest of the export."""
        text = (TESTS.parents[1] / "docs/deploy/gate5-examples/full-export.json").read_text()
        b = json.loads(text)
        ld = service(b, "compliance")["latestDeployment"]
        ld.update(status="REMOVED", log_ends_at="config.load")
        one = fp.freeze(json.dumps(b), rs.reviewed_head())
        del ld["log_ends_at"]
        ld.update(id="00000000-0000-4000-8000-00000000ffff", at=b["captured_at"], status="CRASHED")
        two = fp.freeze(json.dumps(b), rs.reviewed_head())
        self.assertEqual({k for k in {**one, **two} if one.get(k) != two.get(k)}, {"baseline_sha256", "seen_at_freeze"})
        self.assertEqual([n for n in one["seen_at_freeze"] if one["seen_at_freeze"][n] != two["seen_at_freeze"][n]], ["compliance"])

    def test_from_the_commissioning_on(self):
        """No guard is asked for any more: only one that is still starting waits, and before its owner activation one that is up."""
        ld = {"id": "a", "at": "2026-12-28T17:00:00.000000Z"}
        commissioned, active = "before its owner activation", "from its owner activation on"
        self.assertIsNone(fp.compliance_unfit({**ld, "status": "FAILED"}, commissioned))
        self.assertEqual(fp.compliance_unfit({**ld, "status": "SUCCESS"}, commissioned)[0], "runs")
        self.assertIsNone(fp.compliance_unfit({**ld, "status": "SUCCESS"}, active))
        run = lambda *steps, kind="sitting": sr.compliance_place(types.SimpleNamespace(chain=[{"step": s} for s in steps]), {"kind": kind})  # noqa: E731
        self.assertEqual(run("init", COMMIT), "before the commissioning")
        self.assertEqual(run(COMMIT, "compliance-commission", "routing"), commissioned)
        self.assertEqual(run("compliance-commission", "owner-activation:compliance"), active)
        self.assertEqual(run("x", kind="admission"), active)
        self.assertIsNone(fp.compliance_unfit(None))
        self.assertEqual(fp.compliance_unfit({**ld, "status": "DEPLOYING"}, active)[0], "wait")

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
            for word in ("SUCCESS", "SLEEPING") if step != "capacity" else ():  # round 25 (CF1, REV-3): the one-time writer never starts on an export that shows it up
                ld["status"] = word
                self.assertIn("COMPLIANCE_RUNS_BEFORE_COMMISSIONING", send(), step)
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
            self.assertIn("nds elsewhere, or nobody knows where it stopped: give no guard, type nothing, leave the step as it is and contact the coordinator", text)
            self.assertIn("never started", text)
            self.assertNotIn("stopped_at where its log ends", text)
        self.assertIs(self.state()[1], False)


for _n in [n for n in dir(NotEnded) if n.startswith("test_") and n not in vars(NotEnded)]:
    setattr(NotEnded, _n, None)

if __name__ == "__main__":
    unittest.main()
