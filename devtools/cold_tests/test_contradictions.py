"""D of round 9, item 8: what locks a recovery for good is a contradiction, marked where two proofs are compared. A missing answer is none. And Stripe is only read, patiently."""
import copy
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import application_watch
import owner
import provider_recovery
import recovery_controller
import telling
import test_money_recovery
import test_provider_recovery
from contradiction import marked
from owner_wire import Refused
from provider_recovery import Patient, ProviderInterval
from resend_receipts import ResendTransportProfile


class Stripe(test_provider_recovery.Port):
    """Its answers as they are, or with one thing changed: path of the answer, then the keys."""

    def __init__(self):
        super().__init__()
        self.changed, self.no = None, []

    def _call(self, method, path, query=None):
        if self.no:
            return self.no.pop(0)
        if path.startswith("/v1/checkout/sessions/"):
            out = {"id": "cs_test", "object": "checkout.session", "created": 90, "livemode": False, "payment_intent": "pi_test", "client_reference_id": "inv_test", "currency": "usd", "amount_total": 150000, "payment_status": "paid"}
        elif path.startswith("/v1/payment_intents/"):
            fee = {"currency": "usd", "amount": 150000, "fee": 4380, "net": 145620}
            out = {"id": "pi_test", "object": "payment_intent", "livemode": False, "status": "succeeded", "currency": "usd", "amount_received": 150000, "metadata": {"invoice_id": "inv_test"},
                   "latest_charge": {"livemode": False, "payment_intent": "pi_test", "currency": "usd", "amount": 150000, "amount_refunded": 50000, "balance_transaction": fee}}
        else:
            out = copy.deepcopy(super()._call(method, path, query)[2])
        if self.changed and path.startswith(self.changed[0]):
            at = out
            for k in self.changed[1][:-1]:
                at = at[k]
            at[self.changed[1][-1]] = self.changed[2]
        return "ok", 200, out


SCOPE = {"account": "acct_test", "invoice": "inv_test", "client": "client_test", "session": "cs_test", "payment_intent": "pi_test", "mode": "TEST"}


class Contradictions(unittest.TestCase):
    def setUp(self):
        self.slept = []
        self.clock = NS(sleep=self.slept.append, time=lambda: 0, monotonic=lambda: 0)

    def ends(self, stripe, spoil=lambda snapshot: None):
        """The reads and the comparison of a recovery. -> None, or what ended it."""
        v = test_provider_recovery.Tests().make(Patient(stripe, 0))
        inventory = v.inventory()
        snapshot = test_money_recovery.fixture()
        spoil(snapshot)
        try:
            with patch.object(provider_recovery, "time", self.clock):
                v.reconcile(inventory, snapshot)
        except ValueError as exc:
            return exc

    def test_the_money(self):
        self.assertIsNone(self.ends(Stripe()))
        event = ("data", 0)
        for path, keys, value in (("/v1/checkout", ("amount_total",), 1), ("/v1/checkout", ("livemode",), True), ("/v1/payment", ("amount_received",), 1), ("/v1/payment", ("metadata",), {}),
                                  ("/v1/payment", ("latest_charge", "amount_refunded"), 150001), ("/v1/payment", ("latest_charge", "balance_transaction", "net"), 1), ("/v1/payment", ("latest_charge", "amount_refunded"), 25000), ("/v1/payment", ("latest_charge", "balance_transaction", "fee"), 4381)):
            with self.subTest(keys, value=value):
                stripe = Stripe()
                stripe.changed = (path, keys, value)
                self.assertTrue(marked(self.ends(stripe)))
        for spoil in (lambda s: s["ledger_events"][0].update(payload_sha256="a" * 64), lambda s: s["journal"]["entries"][-1]["lines"][0].update(debit="251.00"), lambda s: s["invoice"].update(status="issued"), lambda s: s["invoice"].update(currency="EUR"), lambda s: s["journal"].update(entries=[])):
            self.assertTrue(marked(self.ends(Stripe(), spoil)))
        for path, keys, value in (("/v1/account", ("id",), "acct_other"), ("/v1/events", (*event, "livemode"), True), ("/v1/events", (*event, "data", "object", "payment_intent"), "pi_other")):
            stripe = Stripe()
            stripe.changed = (path, keys, value)
            with self.subTest(keys), self.assertRaises(provider_recovery.Refused) as no:
                self.ends(stripe)
            self.assertTrue(marked(no.exception))

    def test_what_is_only_missing(self):
        for path, keys, value, word in (("/v1/checkout", ("payment_status",), "unpaid", "not paid at Stripe"), ("/v1/payment", ("status",), "requires_payment_method", "did not succeed at Stripe")):
            stripe = Stripe()  # R39-REV-2: nobody has paid it, so nothing is held against anybody
            stripe.changed = (path, keys, value)
            no = self.ends(stripe)
            self.assertEqual((marked(no), word in str(no)), (False, True))
        stripe = Stripe()
        stripe.changed = ("/v1/payment", ("latest_charge", "balance_transaction"), None)
        self.assertEqual([marked(self.ends(stripe)), str(self.ends(stripe))], [False, "provider fee not known yet"])
        gone = self.ends(Stripe(), lambda s: s.update(finance_log=b'{"data":{"ops":[]}}\n'))
        self.assertEqual((marked(gone), str(gone)), (False, "fresh signed delivery not committed"))
        v = test_provider_recovery.Tests().make(Patient(Stripe(), 0))
        with self.assertRaisesRegex(provider_recovery.Refused, "inventory changed") as no:  # another payment event has come in meanwhile: the next try sees it
            v.reconcile({**v.inventory(), "events": {}}, test_money_recovery.fixture())
        self.assertFalse(marked(no.exception))

    def test_what_is_fixed(self):
        """Only what Stripe has confirmed: another account, or a list that does not fit, is no word about the payment."""
        for changed, fixed in ((("/v1/payment", ("latest_charge", "amount_refunded"), 60000), provider_recovery.PAYMENT), (("/v1/account", ("id",), "acct_other"), ())):
            stripe = Stripe()
            v = test_provider_recovery.Tests().make(Patient(stripe, 0))
            inventory = v.inventory()
            stripe.changed = changed

            def differs(changed=changed, v=v, inventory=inventory):
                with patch.object(provider_recovery, "time", self.clock), patch.object(ProviderInterval, "inventory", lambda self, real=ProviderInterval.inventory: inventory if self is not v else real(self)):
                    v.reconcile(inventory, test_money_recovery.fixture())
            with self.subTest(changed), self.assertRaises(ValueError) as no:
                differs()
            self.assertEqual((marked(no.exception), no.exception.fixed), (True, fixed))

    def test_a_refund_that_comes_in_meanwhile(self):
        """Its event is newer than the list that was asked at the beginning. The next try has it."""
        stripe = Stripe()
        v = test_provider_recovery.Tests().make(Patient(stripe, 0))
        inventory, real = v.inventory(), stripe._call
        stripe.changed = ("/v1/payment", ("latest_charge", "amount_refunded"), 60000)

        def call(method, path, query=None):
            kind, status, out = real(method, path, query)
            if path == "/v1/events" and dict(query)["created[lte]"] != "110":
                out["data"].insert(0, {**out["data"][0], "id": "evt_two", "created": 5000})
            return kind, status, out
        stripe._call = call
        with patch.object(provider_recovery, "time", NS(sleep=self.slept.append, time=lambda: 6000, monotonic=lambda: 0)), self.assertRaisesRegex(provider_recovery.Refused, "inventory changed") as no:
            v.reconcile(inventory, test_money_recovery.fixture())
        self.assertFalse(marked(no.exception))

    def test_a_difference_has_to_stand(self):
        """R38-SPL-1. Whatever moves at Stripe within the pause, also only the event list, is a delay. What stays the same is a contradiction, and only then."""
        moves = {"the event comes": lambda s: setattr(s, "late", True), "the refund grows": lambda s: setattr(s, "changed", ("/v1/payment", ("latest_charge", "amount_refunded"), 70000)),
                 "it fits again": lambda s: setattr(s, "changed", None), "another difference": lambda s: setattr(s, "changed", ("/v1/checkout", ("payment_status",), "unpaid")), "nothing": lambda s: None}
        for what, move in moves.items():
            with self.subTest(what):
                stripe, slept = Stripe(), []
                stripe.late, real = False, stripe._call
                v = test_provider_recovery.Tests().make(Patient(stripe, 0))
                inventory = v.inventory()
                stripe.changed = ("/v1/payment", ("latest_charge", "amount_refunded"), 60000)

                def call(method, path, query=None, stripe=stripe, real=real):
                    kind, status, out = real(method, path, query)
                    if path == "/v1/events" and stripe.late and dict(query)["created[lte]"] != "110":
                        out["data"].insert(0, {**out["data"][0], "id": "evt_two", "created": 5000})
                    return kind, status, out
                stripe._call = call
                clock = NS(sleep=lambda n, move=move, stripe=stripe, slept=slept: (slept.append(n), move(stripe)), time=lambda: 6000, monotonic=lambda: 0)
                with patch.object(provider_recovery, "time", clock), self.assertRaises(ValueError) as no:
                    v.reconcile(inventory, test_money_recovery.fixture())
                self.assertEqual((slept, marked(no.exception)), ([60], what == "nothing"), no.exception)

    def test_the_session(self):
        for changed, wanted in ((None, None), (("/v1/checkout", ("client_reference_id",), "inv_other"), True), (("/v1/checkout", ("livemode",), True), True)):
            stripe = Stripe()
            stripe.changed = changed
            if wanted is None:
                recovery_controller.provider_scope(stripe, SCOPE, 111)
                continue
            with self.assertRaises(ValueError) as no:
                recovery_controller.provider_scope(stripe, SCOPE, 111)
            self.assertEqual(marked(no.exception), wanted)

    def test_what_an_application_proves(self):
        """The real check of the service. Finance, Legal and Compliance are red also if they could only not read the Ledger."""
        broken, unread = {"integrity": {"ok": False, "problem": "local log line 3 is damaged"}, "ledger_valid": True}, {"integrity": {"ok": False, "problem": "the Ledger could not be read"}, "ledger_valid": False}
        for m, code, answer, wanted in (("ledger", 409, {"valid": False}, True), ("ledger", 503, {"valid": False}, False), ("ledger", 200, {}, False), ("seo", 200, broken, True), ("seo", 200, unread, False), ("finance", 200, {"status": "red", "problems": ["GET /ledger/verify could not be read"]}, False), ("legal", 500, {}, False)):
            with self.subTest(m, code=code, answer=answer):
                o = NS(member=m, headers=dict, ready=lambda: None, req=lambda *a, code=code, answer=answer: (code, answer), took={}, child=NS(pid=7))
                with self.assertRaisesRegex(Refused, "actual integrity refusal") as no:
                    owner.Owner.effect(o, "verify", "cold-" + "a" * 32)
                self.assertEqual(marked(no.exception), wanted)
        self.assertFalse(application_watch.certain(None))


class PatientReads(unittest.TestCase):
    """R37-BLA-1: each of the reads of a recovery without an answer, one after the other."""

    def test_a_read_without_an_answer_is_asked_again(self):
        slept = []
        clock = NS(monotonic=lambda: sum(slept), sleep=slept.append, time=lambda: 0)
        for no in (("error", "timeout", None), ("http", 500, None), ("http", 503, {}), ("http", 429, {})):
            with self.subTest(no), patch.object(provider_recovery, "time", clock):
                slept.clear()
                stripe = Stripe()
                stripe.no = [no] * 5
                self.assertEqual(Patient(stripe)._call("GET", "/v1/account")[0], "ok")
                self.assertEqual(len(slept), 5)
                stripe.no = [no] * 10 ** 4
                self.assertEqual(Patient(stripe)._call("GET", "/v1/account"), no)  # and that has an end
                self.assertLess(sum(slept), 330)

    def test_every_read_of_a_recovery_is_patient(self):
        with patch.object(provider_recovery, "time", NS(monotonic=lambda: 0, sleep=lambda s: None, time=lambda: 0)):
            stripe = Stripe()
            real, tried = stripe._call, {}

            def call(method, path, query=None):
                self.assertEqual(method, "GET")
                tried[path] = tried.get(path, 0) + 1
                return ("error", "timeout", None) if tried[path] % 2 else real(method, path, query)
            stripe._call = call
            v = recovery_controller.provider_scope(stripe, SCOPE, 111)
            self.assertEqual(v.reconcile(v.inventory(), test_money_recovery.fixture())["state"], "RECONCILED_CLOSED")
            self.assertEqual({p: n % 2 for p, n in tried.items()}, dict.fromkeys(tried, 0))

    def test_a_clear_no_is_not_asked_again_and_nothing_is_ever_sent(self):
        for no in (("http", 401, {}), ("http", 404, None)):
            stripe = Stripe()
            stripe.no = [no, no]
            self.assertEqual((Patient(stripe)._call("GET", "/x"), len(stripe.no)), (no, 1))
        for method in ("POST", "DELETE"):
            stripe = Stripe()
            with self.assertRaises(provider_recovery.Refused):
                Patient(stripe)._call(method, "/v1/account")
            self.assertEqual(stripe.calls, [])
        self.assertIsInstance(recovery_controller.provider_scope(Stripe(), SCOPE, 111).port, Patient)
        self.assertIs(type(recovery_controller.provider_scope(Stripe(), SCOPE, 111)), ProviderInterval)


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
