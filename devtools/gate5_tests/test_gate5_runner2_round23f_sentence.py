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
        def scan(words, mark):
            return sr.guard_fatal_scan("\n".join([words, *[(mark % i if "%" in mark else mark) + x for i, x in enumerate(GUARD.splitlines(), 1)]]).encode())
        for words, mark, seen in (("here is Andre's guard", "", True), ("here is Andre's guard", "AL> ", True), ("here is Andre's guard", "%d. ", True), ('he wrote "here', "", True), ('he wrote "here', "> ", True),
                                  ('he wrote "here', "AL> ", False), ('he wrote "here', "%d. ", False)):
            self.assertEqual(scan(words, mark), "RAILWAY_CONFIG_APPLY_USED" if seen else None, (words, mark))
        self.assertIsNone(sr.guard_fatal_scan(GUARD.replace('"', "\u201d").encode()))

    def test_the_checklist_says_both(self):
        text = " ".join(E.CHECKLIST.read_text().split())
        self.assertNotIn("hides nothing any more", text)
        self.assertIn("one quote too many or too few outside a key and its value does not hide that key", text)
        self.assertIn("(a sender's initials, line numbers): such a file is only refused as a damaged one", text)
        self.assertIn("a plain refusal does not say that the guard is good", text)


if __name__ == "__main__":
    unittest.main()
