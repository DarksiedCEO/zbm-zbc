"""Round 27, items 39 to 41 (rt-gremlin): the two files of one begin agree about where Compliance ended; a pasted log line of the export is not printed; the side programs read as strictly as the runner. Synthetic data only."""
import contextlib
import io
import itertools
import json
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import capacity_report as cr  # noqa: E402
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402
import writer_binding as wb  # noqa: E402

CONTRADICT = "GUARD_AND_EXPORT_DISAGREE:place:READ_BOTH_AGAIN"
ENDED = ("CRASHED", "FAILED", "REMOVED")
WORDS = ("SUCCESS", "SLEEPING", "BUILDING", "DEPLOYING", "INITIALIZING", "QUEUED", "WAITING", "REMOVING", *ENDED, "SKIPPED", "NEEDS_APPROVAL")
PLACES = ("before the commissioning", "before its owner activation", "from its owner activation on")
LINE = "login failed for app password tiger seven"


def row(status, place):
    return {"deployment_status": status, "stopped_at": place}


class TwoFiles(r19f.Files):
    def given(self, step, ends, *rows):
        x = next(s for s in self.export["services"] if s["service"]["name"] == "compliance")["latestDeployment"]
        x["status"] = rows[0]["deployment_status"]
        x.pop("log_ends_at", None)
        if ends is not None:
            x["log_ends_at"] = ends
        return self.begin_step(step, self.ev({**self.guard, "compliance_deployments": list(rows)}), self.ev(self.export))

    def test_the_place_of_the_latest_deployment_in_both(self):
        for step in self.STEPS:
            for status in ENDED:
                for place, others in itertools.product(("config.load", "never started"), ((), (row("CRASHED", "config.load"),), (row("SKIPPED", "never started"),))):
                    if (status, place) == ("CRASHED", "never started"):
                        continue
                    self.at(step)
                    agree = place == "config.load" or any(r == row(status, "config.load") for r in others)
                    self.assertEqual(self.given(step, "config.load", row(status, place), *others), None if agree else CONTRADICT, (step, status, place, others))
                    if not agree:
                        self.assertOpen(step, True, status)
                        self.assertIsNone(self.given(step, "config.load", row(status, "config.load"), *others))
                    r19f.rs.restart(self)

    def test_the_refusal_names_both(self):
        guard = {"compliance_deployments": [row("FAILED", "never started"), row("CRASHED", "config.load")], "compliance_variable_names": [], "captured_at": "2026-12-24T01:00:00Z"}
        export = {"services": [{"service": {"name": "compliance"}, "latestDeployment": {"id": "x", "at": "2026-12-24T00:00:00Z", "status": "FAILED", "log_ends_at": "config.load"}, "variableNames": [], "stagedChanges": []}]}
        with self.assertRaises(sr.Refused) as no:
            sr.same_compliance(guard, export)
        self.assertEqual((str(no.exception), no.exception.more[0]["its_log_ends_at_in_the_export"], no.exception.more[0]["stopped_at_in_the_guard"]), (CONTRADICT, "config.load", ["never started"]))

    def test_a_pasted_log_line_is_never_printed(self):
        """Every status word, at every place of the run, at the freeze and at an export of a run."""
        n = {}
        for status, place, freezing in itertools.product(WORDS, PLACES, (True, False)):
            got = fp.compliance_unfit({"id": "x", "at": "2026-12-24T00:00:00Z", "status": status, "log_ends_at": LINE}, place, freezing)
            if got is not None:
                self.assertNotIn(LINE, json.dumps(got))
                if "a text of %d characters that is not shown" % len(LINE) in json.dumps(got):
                    n[got[0]] = n.get(got[0], 0) + 1
        self.assertEqual(n, {"place": 2 * 5, "both": 2 * 2})  # both (round 28): it runs (SUCCESS, SLEEPING) and the file says where its log ended
        for step in self.STEPS:
            self.at(step)
            got = self.given(step, LINE, row("CRASHED", "config.load"))
            self.assertTrue(got.startswith("COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD"), got)


class SidePrograms(unittest.TestCase):
    def file(self, data):
        f = Path(self.enterContext(tempfile.TemporaryDirectory())) / "x.json"
        f.write_bytes(data)
        return str(f)

    def test_capacity_report_names_the_mark(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cr.main([self.file(b'\xef\xbb\xbf{"measured_at": "2026-12-24T00:00:00Z"}')]), 2)
        said = json.loads(out.getvalue())
        self.assertEqual(said["refusal"], "EVIDENCE_HAS_A_BYTE_ORDER_MARK")
        self.assertIn("invisible mark", json.dumps(said["ways_out"]))

    def test_writer_binding_reads_like_the_freeze(self):
        for data, code in ((b'{"a": 1, "a": 2}', "INPUT_DUPLICATE_KEY"), (b'{"b": {"a": 1, "a": 1}}', "INPUT_DUPLICATE_KEY"), (b'{"a": NaN}', "INPUT_NON_FINITE_NUMBER"), (b'{"a": -Infinity}', "INPUT_NON_FINITE_NUMBER"),
                           (b'{"a": ', "INPUT_IS_NO_JSON"), (b'\xef\xbb\xbf{}', "INPUT_HAS_A_BYTE_ORDER_MARK"), (b"\xff", "INPUT_NOT_UTF8")):
            for what in ("original", "new_ids", "inventory"):
                with self.assertRaises(wb.Refused) as no:
                    wb.load(what, self.file(data))
                self.assertTrue(str(no.exception).startswith(code + ":" + what + ":"), (data, str(no.exception)))
                self.assertIsNotNone(wb.op.c.how_of(str(no.exception)))
        self.assertEqual(wb.load("original", self.file(b'{"a": 1}')), {"a": 1})


for _n in [n for n in dir(TwoFiles) if n.startswith("test") and n not in vars(TwoFiles)]:
    setattr(TwoFiles, _n, None)

if __name__ == "__main__":
    unittest.main()
