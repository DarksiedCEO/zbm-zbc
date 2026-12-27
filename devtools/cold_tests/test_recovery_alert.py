"""A recovery that is locked: said once by the recovery, durable at the observer, over when the coordinator is fine again."""
import tempfile
import time
import unittest
from pathlib import Path

import _runtime_path  # noqa: F401
from observer_control import Control
from owner_wire import Refused

FIRST = int(time.time()) + 7200
BODY = {"action": "recovery-locked", "run": "cold-" + "b" * 32, "identity": "c" * 64}
FINE = {"action": "state", "run": BODY["run"], "kind": "fine", "word": "FINE", "member": None, "command": None, "open": True, "opened": None, "notices": [], "refusal": None}


class RecoveryAlert(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "monitor.sqlite"

    def control(self):
        return Control(self.path, "a" * 64, first_due=FIRST, cadence=86400, grace=900)

    def keys(self, c):
        with c.store() as s:
            return [x["key"] for x in s.troubles(int(time.time()))]

    def test_durable_idempotent_and_over_when_it_is_fine(self):
        c = self.control()
        before = c.dispatch("/status", {"kind": "monitor_status"})
        one = c.dispatch("/submit", BODY)
        self.assertEqual((one, set(one)), (c.dispatch("/submit", BODY), {"event_id", "retained"}))
        c.close()
        c = self.control()
        self.assertEqual((before, self.keys(c)), (c.dispatch("/status", {"kind": "monitor_status"}), ["RECOVERY_LOCKED"]))
        start = c.dispatch("/submit", {"action": "state-begin"})["start"]
        c.dispatch("/submit", {**FINE, "start": start, "count": 1})
        self.assertEqual(self.keys(c), [])
        c.close()

    def test_fixed_shape(self):
        c = self.control()
        for bad in ({**BODY, "reason": "secret"}, {**BODY, "run": "bad"}, {**BODY, "identity": "bad"}):
            with self.assertRaises(Refused):
                c.dispatch("/submit", bad)
        self.assertEqual(self.keys(c), [])
        c.close()


if __name__ == "__main__":
    unittest.main()
