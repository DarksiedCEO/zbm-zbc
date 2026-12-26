"""Red team 30, R30-NEM-3 and 5: every event has its own mail, a mail of one event never stands for another, and room is made only by what is over."""
import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _runtime_path  # noqa: F401
import schedule_state
from cold_alerts import Alerts
from observer_control import Control
from owner_wire import Refused
from resend_receipts import ResendTransportProfile

RUN, NOW, DUE = "cold-" + "a" * 32, datetime(2033, 1, 1, tzinfo=timezone.utc), 1_900_000_000


class Observer(unittest.TestCase):
    def setUp(self):
        self.d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.said = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.said))
        self.c = Control(self.d / "monitor.sqlite", "a" * 64, first_due=DUE, cadence=86400, grace=900)
        self.addCleanup(self.c.close)
        self.mails, self.now, self.answer = [], NOW, "accepted"

        def send(request, now):
            self.mails.append(json.loads(request.body))
            return {"outcome": self.answer, "provider_message_id": "id-%d" % len(self.mails)}
        self.alerts = Alerts(self.c, self.d / "outbox", ResendTransportProfile("zbm-backup-alert", "1", "backup@zbestmedia.com"), send)

    def ticks(self, n=4):
        for _ in range(n):
            self.now += timedelta(seconds=1)
            self.alerts.tick(self.now)

    def locked(self, i):
        return self.c.dispatch("/submit", {"action": "recovery-locked", "run": RUN, "identity": "%064x" % i})

    def delivery(self):
        with self.c.store() as s:
            return {(e["body"]["event"]["error"], e["body"]["event"]["trigger_id"]): e["delivery"] for e in s.pending(include_terminal=True)}

    def test_a_failed_backup_after_a_shut_business_of_the_same_run(self):
        self.now = datetime.fromtimestamp(DUE, timezone.utc)
        self.locked(1)
        self.ticks()
        self.assertEqual(len(self.mails), 2)
        for action in ("started", "failed"):
            self.c.dispatch("/submit", {"action": action, "due": DUE, "run": RUN})
        self.ticks()
        self.assertEqual((len(self.mails), sorted(self.delivery().values())), (4, ["ACCEPTED"] * 2))
        self.locked(2)
        self.ticks()
        self.locked(2)
        self.ticks()
        self.assertEqual(len(self.mails), 6)
        self.assertEqual(len({m["text"] for m in self.mails}), 3)

    def test_the_mail_names_the_service(self):
        self.now = datetime.fromtimestamp(DUE, timezone.utc)
        body = {"action": "recovery-locked", "run": RUN, "identity": "1" * 64, "member": "finance", "word": "NATIVE_CHILD_NOT_READY"}
        for wrong in ({"member": "x"}, {"word": "a value"}, {"word": "A" * 61}):
            with self.assertRaises(Refused):
                self.c.dispatch("/submit", {**body, **wrong})
        self.c.dispatch("/submit", body)
        self.ticks()
        self.assertIn("phase: finance:NATIVE_CHILD_NOT_READY:", self.mails[0]["text"])

    def test_what_is_not_sent_is_not_called_accepted(self):
        self.answer = "failed"
        self.now = datetime.fromtimestamp(DUE, timezone.utc)
        self.locked(1)
        for _ in range(400):
            self.ticks(1)
        self.assertEqual(list(self.delivery().values()), ["FAILED"])

    def test_the_oldest_that_is_over_makes_room(self):
        self.now = datetime.fromtimestamp(DUE - 10_000, timezone.utc)
        self.c.dispatch("/submit", {"action": "test-alert", "number": 1})
        for i in range(schedule_state.MAX_EVENTS + 20):
            self.locked(i)
            self.ticks(3)
        kept = self.delivery()
        self.assertEqual((len(kept), len(self.mails)), (schedule_state.MAX_EVENTS, 2 * (schedule_state.MAX_EVENTS + 21)))
        self.assertIn(("TEST", "test-0001"), kept)
        self.assertNotIn(("RECOVERY_LOCKED", "recovery-%064x" % 0), kept)

    def test_with_sixty_four_unsent_ones_a_backup_can_still_be_announced(self):
        for i in range(schedule_state.MAX_EVENTS):
            self.locked(i)
        with self.assertRaises(Refused):
            self.locked(99)
        self.assertEqual(self.c.dispatch("/submit", {"action": "started", "due": DUE, "run": RUN})["phase"], "DISPATCHED")

    def test_a_missed_due_is_told_once_and_the_next_one_counts(self):
        with self.c.store() as s:
            for day in range(3):
                for late in (0, 899, 900, 5000, 86399):
                    s.observe(DUE + day * 86400 + late)
                self.assertEqual(s.monitoring()["expected_due"], DUE + day * 86400)
            self.assertEqual([e["body"]["event"]["due"] for e in sorted(s.pending(), key=lambda e: e["body"]["event"]["due"])], [DUE + d * 86400 for d in range(3)])
            s.bind(DUE + 2 * 86400, RUN)
            s.dispatched(DUE + 2 * 86400, RUN)

    def test_a_backup_that_is_given_up_is_told_and_the_next_due_is_free(self):
        self.c.dispatch("/submit", {"action": "started", "due": DUE, "run": RUN})
        body = {"action": "given-up", "due": DUE, "run": RUN}
        self.assertEqual((self.c.dispatch("/submit", body)["phase"], self.c.dispatch("/submit", body)["phase"]), ("GIVEN_UP", "GIVEN_UP"))
        self.assertEqual(list(self.delivery()), [("BACKUP_FAILED", "scheduled-%d" % DUE)])
        for wrong in ({"due": DUE + 86400}, {"run": "cold-" + "b" * 32}):
            with self.assertRaises(Refused):
                self.c.dispatch("/submit", {**body, **wrong})
        self.assertEqual(self.c.dispatch("/submit", {"action": "started", "due": DUE + 86400, "run": RUN})["phase"], "DISPATCHED")


if __name__ == "__main__":
    unittest.main()
