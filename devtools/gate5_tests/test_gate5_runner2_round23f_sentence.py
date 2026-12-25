"""Round 23, N3 (rt-puppeteer): the checklist said that a quote too many or too few "hides nothing any more". What the reader of a damaged guard sees, and what it does not, form by form.
Synthetic data only."""
import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import evidence_table as E  # noqa: E402
import sitting_runner as sr  # noqa: E402

GUARD = json.dumps({"railway_config_apply_used": True, "compliance_deployments": [{"deployment_status": "SUCCESS", "stopped_at": "listener"}]}, indent=2)


class WhatIsHidden(unittest.TestCase):
    def test_form_by_form(self):
        def scan(before, mark, after=""):
            return sr.guard_fatal_scan("\n".join([before, *[(mark % i if "%" in mark else mark) + x for i, x in enumerate(GUARD.splitlines(), 1)], after]).encode())
        for before, mark, after, seen in (("here is the guard", "", "", True), ("Here's the guard", "", "That's it", True), ("Here's the guard", "> ", "That's it", True), ("Here's the guard", "AL> ", "", True),
                                          ("Here's the guard", "AL> ", "That's it", False), ("Here's the guard", "%d. ", "That's it", False), ("Here's the guard", "<br>", "That's it", False),
                                          ('he wrote "here', "> ", "", True), ('he wrote "here', "AL> ", "", False)):
            self.assertEqual(scan(before, mark, after), "RAILWAY_CONFIG_APPLY_USED" if seen else None, (before, mark, after))
        self.assertIsNone(sr.guard_fatal_scan(GUARD.replace('"', "\u201d").encode()))

    def test_the_checklist_says_both(self):
        text = " ".join(E.CHECKLIST.read_text().split())
        self.assertNotIn("hides nothing any more", text)
        self.assertIn("A quote too many or too few directly in front of the name hides nothing", text)
        self.assertIn("a plain refusal of a damaged guard does not say that Compliance is well", text)


if __name__ == "__main__":
    unittest.main()
