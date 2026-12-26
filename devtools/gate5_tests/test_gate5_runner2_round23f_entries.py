"""Round 23, N21 (rt-gremlin zone.py): one character was taken for the B2 key id and for the B2 application key, in the step that starts once; and two equal entries do not show a cut
copy. The sample key is made up, the key id is an example of Backblaze's API documents. Synthetic data only."""
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import credential_plan as cp  # noqa: E402
import provision_operator as po  # noqa: E402

KEY_ID, APP_KEY = ("coordinator", "BACKUP_B2_KEY_ID"), ("coordinator", "BACKUP_B2_APPLICATION_KEY")


def taken(slot, value):
    try:
        return cp.check_entry(slot, value) == value
    except cp.Refused:
        return False


class Floors(unittest.TestCase):
    def test_the_lengths(self):
        for slot, floor in ((KEY_ID, 10), (APP_KEY, 20), (("ledger", KEY_ID[1]), 10), (("seo", APP_KEY[1]), 20)):
            self.assertEqual([taken(slot, "K" * n) for n in (1, floor - 1, floor, 25, 27, 31, 64)], [False, False] + [True] * 5, slot)
        self.assertTrue(taken(KEY_ID, "a1b2c3d4e5f6"))  # the account id may stand in for the master key's id: 12 characters in their example
        self.assertTrue(taken(KEY_ID, "00512f95cf4dcf0000000004z"))
        self.assertTrue(taken(APP_KEY, "Sample-" * 3 + "Sample"))


class TheCount(unittest.TestCase):
    def ask(self, *typed, label="coordinator.BACKUP_B2_KEY_ID (new)", role=KEY_ID):
        """(the value or None, the screen in its order: prompts and lines)."""
        screen, left = io.StringIO(), list(typed)

        def getpass(prompt):
            screen.write("? " + prompt + "\n")
            return left.pop(0)
        with patch.object(po.sys.stdin, "isatty", return_value=True), patch.object(po.getpass, "getpass", getpass), contextlib.redirect_stderr(screen):
            try:
                got = po.entry_value(po.hidden, label, role)
            except po.Refused:
                got = None
        self.assertEqual(left, [])
        return got, screen.getvalue().splitlines()

    def test_it_stands_between_the_two_entries(self):
        value = "00512f95cf4dcf0000000004z"
        got, lines = self.ask(value, value)
        self.assertEqual((got, len(lines)), (value, 3))
        self.assertTrue(lines[1].startswith("25 characters were read. Compare this number with the length"), lines)
        self.assertIn("press Enter at the next prompt without typing anything. This entry then does not count, and the next line says what comes", lines[1])
        self.assertNotIn(value, "".join(lines))

    def test_what_it_says_to_do_works(self):
        """One hidden character too many: he leaves the second entry empty and is asked again, twice at most."""
        value = "00512f95cf4dcf0000000004z"
        got, lines = self.ask(value + "\u200b", "", value, value)
        self.assertEqual(got, value)
        self.assertEqual([x.split(" ")[0] for x in lines if "were read" in x], ["26", "25"])
        self.assertEqual(self.ask("x", "x", "x", "x", "x", "x")[0], None)


if __name__ == "__main__":
    unittest.main()
