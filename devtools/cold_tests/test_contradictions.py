"""Stripe is only read, patiently: a missing answer is no contradiction (round 9, item 8). And the mails of one day."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import provider_recovery
import recovery_controller
import telling
import test_recovery_books
from provider_recovery import Patient
from resend_receipts import ResendTransportProfile


class Stripe:
    """no: what it answers first."""

    def __init__(self, *no):
        self.no, self.calls = list(no), []

    def _call(self, method, path, query=None):
        self.calls.append((method, path))
        return self.no.pop(0) if self.no else ("ok", 200, {})


class PatientReads(unittest.TestCase):
    """R37-BLA-1: each of the reads of a recovery without an answer, one after the other."""

    def test_a_read_without_an_answer_is_asked_again(self):
        slept = []
        clock = NS(monotonic=lambda: sum(slept), sleep=slept.append, time=lambda: 0)
        for no in (("error", "timeout", None), ("http", 500, None), ("http", 503, {}), ("http", 429, {})):
            with self.subTest(no), patch.object(provider_recovery, "time", clock):
                slept.clear()
                self.assertEqual(Patient(Stripe(*[no] * 5))._call("GET", "/v1/account")[0], "ok")
                self.assertEqual(len(slept), 5)
                self.assertEqual(Patient(Stripe(*[no] * 10 ** 4))._call("GET", "/v1/account"), no)  # and that has an end
                self.assertLess(sum(slept), 330)

    def test_every_read_of_a_recovery_is_patient(self):
        x, tried = test_recovery_books.Company(1), {}

        def call(method, path, query=None):
            tried[path] = tried.get(path, 0) + 1
            return ("error", "timeout", None) if tried[path] % 2 else x.call(method, path, query)
        with patch.object(provider_recovery, "time", NS(monotonic=lambda: 0, sleep=lambda s: None, time=lambda: 0)):
            read = recovery_controller.account(NS(_call=call), {"account": "acct_x", "mode": "TEST"})
        self.assertEqual((len(read.lines), {p: n % 2 for p, n in tried.items()}), (1, dict.fromkeys(tried, 0)))
        self.assertEqual(set(tried), {"/v1/" + p for p in ("account", "balance", "balance_transactions", "charges", "refunds", "disputes", "payouts", "checkout/sessions", "payment_intents")})

    def test_a_clear_no_is_not_asked_again_and_nothing_is_ever_sent(self):
        for no in (("http", 401, {}), ("http", 404, None)):
            stripe = Stripe(no, no)
            self.assertEqual((Patient(stripe)._call("GET", "/x"), len(stripe.no)), (no, 1))
        for method in ("POST", "DELETE"):
            stripe = Stripe()
            with self.assertRaises(provider_recovery.Refused):
                Patient(stripe)._call(method, "/v1/account")
            self.assertEqual(stripe.calls, [])


class TheDailyMail(unittest.TestCase):
    def test_the_answers_of_both_addresses_are_of_the_same_day(self):
        """R37-CF5: the next day's first mail does not count together with yesterday's second."""
        start, sent = datetime(2026, 12, 1, tzinfo=timezone.utc), []

        def send(request, now):
            sent.append(request)
            return {"outcome": "accepted", "provider_message_id": "id-%d" % len(sent)}
        trouble = [{"key": "SHUT:X:all", "epoch": 1, "error": "LOCKED", "lines": ["x"], "once": False, "bad": True}]
        t = telling.Teller(Path(self.enterContext(tempfile.TemporaryDirectory())), ResendTransportProfile("zbm-backup-alert", "1", "backup@zbestmedia.com"), send)
        self.addCleanup(t.close)
        t.lines = lambda troubles: None
        for day in range(3):
            for n in (1, 2):
                with patch.object(telling, "say") as say:
                    t.tick(trouble, start + timedelta(days=day, seconds=n))
                self.assertEqual((len(sent), say.called), (2 * day + n, n == 2), (day, n))
                self.assertEqual(t.delivery("SHUT:X:all"), "ACCEPTED" if n == 2 else "PENDING")


if __name__ == "__main__":
    unittest.main()
