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
        """Round 26: none of these forms is searched for what it says; a key that is seen only tells which file it is."""
        for before, mark, after in (("here is the guard", "", ""), ("Here's the guard", "", "That's it"), ("Here's the guard", "> ", "That's it"), ("Here's the guard", "AL> ", ""), ("Here's the guard", "AL> ", "That's it"),
                                    ("Here's the guard", "%d. ", "That's it"), ("Here's the guard", "<br>", "That's it"), ('he wrote "here', "> ", ""), ('he wrote "here', "AL> ", "")):
            text = "\n".join([before, *[(mark % i if "%" in mark else mark) + x for i, x in enumerate(GUARD.splitlines(), 1)], after])
            self.assertEqual(str(sr.guard_in_form(text.encode(), "compliance_guard")[1]), "EVIDENCE_MALFORMED", (before, mark, after))

    def test_the_checklist_says_both(self):
        text = " ".join(E.CHECKLIST.read_text().split())
        self.assertNotIn("hides nothing any more", text)
        self.assertIn("A quote too many or too few directly in front of the name hides nothing", text)
        self.assertIn("a plain refusal of a damaged guard does not say that Compliance is well", text)


if __name__ == "__main__":
    unittest.main()
