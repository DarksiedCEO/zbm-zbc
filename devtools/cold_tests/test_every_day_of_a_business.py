"""Round 13. Any day of an ordinary business is the day of the disaster: with the real applications, a backup, all volumes lost, the role recover, open with new money held, and a day after it. What Stripe has and the
restored books lack is named, never refused. A day that is not here and that Finance itself takes for sound is a fault of the recovery, never a limit.

Set up like test_real_applications.py. Of each day: what happens before the backup, what after it, and what is missing then."""
import time
import unittest

import _runtime_path  # noqa: F401
import real_business
import recovery_operator
import test_a_whole_role as whole
import test_real_applications as real
from owner_wire import Refused


def pays(t, r):
    r.pays()


def debits(t, r):
    for c in r.clients:
        paid = r.ask("stripe", "debits", c.session)
        c.payment = paid["payment"]
        for event in paid["events"]:
            r.deliver(event)


def delivers(t, r):
    r.delivers()


def at_stripe(thing, *args):
    def happens(t, r):
        t.happens(thing, *args)
    return happens


def by_hand(*lines):
    def corrects(t, r):
        r.ask("finance", "corrects", *lines)
    return corrects


def settled(t, r):
    """After a refund the client owes it again until Andre settles it."""
    r.ask("finance", "corrects", ("4110", None, "400.00", "0.00"), ("1100", "client:" + r.clients[0].client, "0.00", "400.00"))


def bank_line(t, r):
    r.ask("finance", "bank_line", "100.00")


def second_invoice(t, r):
    c = r.clients[0]
    c.first, c.invoice = c.invoice, r.ask("finance", "invoice", c.client, c.contract)["invoice_id"]


def page_for_it(t, r):
    c = r.clients[0]
    c.session = r.page(c)


def and_paid(t, r):
    for event in r.ask("stripe", "pays", r.clients[0].session)["events"]:
        r.deliver(event)


def one_in_error(t, r):
    """Issued, voided, and the right one before it stays."""
    c = r.clients[0]
    r.ask("finance", "voids", r.ask("finance", "invoice", c.client, c.contract)["invoice_id"])


def pays_unheard(t, r):
    """Finance has not heard of it when the next thing comes."""
    c = r.clients[0]
    c.payment = r.ask("stripe", "pays", c.session)["payment"]


def banked_first(t, r):
    """The bank shows a payout before Stripe's event of it has come."""
    r.ask("stripe", "pays_out", r.clients[0].payment, 50000)
    r.ask("finance", "bank_line", "500.00", r.ask("stripe", "last_payout"))


def held_and_given_back(t, r):
    """Compliance does not answer when the money comes: held. All is given back, Compliance is there again, and Finance's own job releases it."""
    r.end("compliance", clean=True)
    r.pays()
    r.start("compliance")
    t.happens("refunds", 120000)
    t.assertEqual(r.ask("finance", "releases"), 1)


def earlier(t, r):
    r.left = r.ask("stripe", "earlier")


def opening_entry(t, r):
    r.ask("finance", "corrects", ("1060", None, "%d.%02d" % divmod(r.left, 100), "0.00"), ("5020", None, "0.00", "%d.%02d" % divmod(r.left, 100)))


def all_paid_out(t, r):
    t.happens("pays_out", r.ask("stripe", "balance"))


FEE = by_hand(("5020", None, "10.00", "0.00"), ("1060", None, "0.00", "10.00"))
TWO_FEES = by_hand(("5020", None, "20.00", "0.00"), ("1060", None, "0.00", "20.00"))
MONTH, REFUND, PAYOUT = at_stripe("monthly_fee", 1000), at_stripe("refunds", 40000), at_stripe("pays_out", 50000)
BACK = at_stripe("refund_fails", 40000)
DAYS = {  # name: (how many clients, days ago, before the backup, after it, [(what, cents)] missing)
    "a contract and an invoice, nobody has paid": (1, 0, (), (), []),
    "the first client pays after the backup": (1, 0, (), (pays,), [("charge", 120000), ("fee of charge", -3510)]),
    "paid and delivered": (1, 0, (pays, delivers), (), []),
    "a monthly fee of Stripe, booked by hand": (1, 0, (pays, MONTH, FEE), (), []),
    "a monthly fee that nobody has booked yet": (1, 0, (pays, MONTH), (), [("stripe_fee", -1000)]),
    "two monthly fees in one entry by hand": (1, 0, (pays, MONTH, MONTH, TWO_FEES), (), []),
    "a refund, settled by hand": (1, 0, (pays, REFUND, settled), (), []),
    "a line of the bank that belongs to no client": (1, 0, (pays, bank_line), (), []),
    "a payout below zero": (1, 0, (pays, all_paid_out, REFUND, at_stripe("pays_out", -40000)), (), [("payout", 40000)]),
    "a voided invoice": (1, 0, (one_in_error, pays), (), []),
    "a second invoice": (1, 0, (pays, second_invoice), (), []),
    "a second invoice, paid": (1, 0, (pays, second_invoice, page_for_it, and_paid), (), []),
    "two clients": (2, 0, (pays, delivers, REFUND), (), []),
    "83 days ago": (1, 83, (pays, delivers, REFUND, PAYOUT), (REFUND,), [("refund", -40000)]),
    "two refunds, the second after the backup": (1, 0, (pays, REFUND), (at_stripe("refunds", 10000),), [("refund", -10000)]),
    "a refund that came back": (1, 0, (pays, REFUND, BACK), (), []),
    "a refund that came back after the backup": (1, 0, (pays, REFUND), (BACK,), [("refund_failure", 40000)]),
    "a refund that went and came back after the backup": (1, 0, (pays,), (REFUND, BACK), []),
    "a refund that failed and was made again": (1, 0, (pays, REFUND, BACK, REFUND), (), [("refund", -40000)]),  # R40-REV-1: today's Finance never books the second one, and finds itself sound
    "and the next refund after it": (1, 0, (pays, REFUND, BACK, REFUND, at_stripe("refunds", 10000)), (), [("refund", -40000)]),
    "it was made again after the backup": (1, 0, (pays, REFUND, BACK), (REFUND,), [("refund", -40000)]),
    "a payout that Finance heard of before the payment": (1, 0, (pays_unheard, PAYOUT), (), [("charge", 120000), ("fee of charge", -3510)]),
    "a payout that the bank showed first": (1, 0, (pays, banked_first), (), [("payout", -50000)]),
    "a hold that was released after all was given back": (1, 0, (held_and_given_back,), (), []),
    "the account at Stripe is older than Finance": (1, 0, (earlier, pays), (), [("older than Finance", 30 * 9680 + 435 - 5000 - 150000)]),
    "and there is one entry by hand for all of it": (1, 0, (earlier, pays, opening_entry), (REFUND,), [("refund", -40000)]),
    "a payout after the backup": (1, 0, (pays,), (PAYOUT,), [("payout", -50000)]),
    "a payout that came back": (1, 0, (pays, PAYOUT), (at_stripe("payout_fails"),), [("payout_failure", 50000)]),
    "a dispute that is open": (1, 0, (pays, at_stripe("disputes")), (), []),
    "a dispute that was won": (1, 0, (pays, at_stripe("disputes"), at_stripe("dispute_ends", True)), (), []),
    "a dispute that was lost": (1, 0, (pays, at_stripe("disputes"), at_stripe("dispute_ends", False)), (), []),
    "a dispute after the backup": (1, 0, (pays,), (at_stripe("disputes", 30000),), [("adjustment", -30000), ("fee of adjustment", -1500)]),
    "a dispute that is lost after the backup": (1, 0, (pays, at_stripe("disputes")), (at_stripe("dispute_ends", False),), [("dispute", 0)]),
    "a bank debit under way": (1, 0, (debits,), (), []),
    "a bank debit that settled after the backup": (1, 0, (debits,), (at_stripe("settles"),), [("charge", 120000), ("fee of charge", -500)]),
    "a bank debit that failed after it had succeeded": (1, 0, (debits, at_stripe("settles"), at_stripe("bounces")), (), []),
    "a bank debit that failed after the backup": (1, 0, (debits, at_stripe("settles")), (at_stripe("bounces"),), [("payment_failure_refund", -120000)]),
    "a bank debit that came and went after the backup": (1, 0, (debits,), (at_stripe("settles"), at_stripe("bounces")), [("fee of charge", -500)]),
}


class EveryDay(real.Books):
    happens = real.TheWalk.happens

    def lived(self, clients, days, before, after):
        r = self.w.real = real_business.Business(self.base / "real", clients, days)
        self.w.env, self.w.noes = {}, []
        self.addCleanup(r.end)
        r.everybody()
        r.begin()
        for thing in before:
            thing(self, r)
        self.sound(r)
        self.backup()
        for thing in after:
            thing(self, r)
        self.disaster()

    def sound(self, r):
        """Finance itself finds nothing wrong with this day."""
        self.assertEqual(r.ask("finance", "every_day")["problems"], [])

    def test_every_day(self):
        for name, (clients, days, before, after, missing) in DAYS.items():
            with self.subTest(name):
                self.doCleanups()
                self.setUp()
                self.lived(clients, days, before, after)
                s = self.recovers()
                report = self.opens(s)
                self.assertEqual([(m["type"], m["cents"]) for m in report["missing"]], missing)
                self.assertEqual((report["disagree"], report["business"]["to_look_at"]), ([], []))
                self.assertTrue(all(m["do"] for m in report["missing"]))

    def test_from_the_opening_to_the_yes(self):
        """What a person does after it: the report, what is missing is booked, a new comparison, the yes; and the role is deployed again in between."""
        self.lived(1, 0, (pays, second_invoice, page_for_it), (REFUND, and_paid))
        s, r = self.recovers(), self.w.real
        self.assertEqual([m["cents"] for m in self.opens(s)["missing"]], [-40000, 120000, -3510])
        c = self.its_place(s, s.co, "recover")
        c.stripe_key = "_".join(("sk", "test", "x"))
        door = self.owners["finance"].front.refuses
        ask = lambda *words: recovery_operator.ask(self.client, words, sleep=lambda n: time.sleep(.05))  # noqa: E731
        first = ask("check")
        self.assertEqual((first["held"], first["check"]["missing"], first["next"]), (True, 3, "do what stands at each line under missing, then recovery check"))
        with self.assertRaisesRegex(Refused, "still missing"):
            ask("yes", first["yes_to"])
        for event in r.ask("stripe", "all_events"):  # Stripe sends them again, as the report says
            r.deliver(event)
        second = ask("check")
        self.assertEqual((second["check"]["missing"], second["next"], second["report"]["books_until"]), (0, "recovery check, then recovery yes " + second["yes_to"], first["report"]["books_until"]))
        self.assertTrue(door("POST", "/fin/v1/invoices"))
        self.assertEqual(ask("yes", second["yes_to"]), {"held": False})
        self.assertEqual((door("POST", "/fin/v1/invoices"), self.held(), ask("report")["next"]), (False, False, "nothing. new money is not held"))
        self.shift += 86400
        self.a_day(c, 10)
        self.assertFalse(self.held())

    def test_money_that_stripe_does_not_have(self):
        """An entry by hand for nothing at Stripe: LOCKED, and it opens only on exactly that."""
        def for_nothing(t, r):
            r.ask("finance", "corrects", ("5020", None, "7.00", "0.00"), ("1060", None, "0.00", "7.00"))
        self.lived(1, 0, (pays, for_nothing), ())
        s = self.recovers()
        self.assertEqual((s.state, s.why["word"], [o.front.opened for o in self.owners.values()]), ("LOCKED", "BOOKS_AND_STRIPE_DISAGREE", [False] * 5))
        told = recovery_operator.ask(self.client, ["report"])
        self.assertEqual([(d["what"], d["booked_cents"]) for d in told["report"]["disagree"]], [("by hand", -700)])
        self.client.call("/submit", {**whole.ORDER, "scope": {**whole.SCOPE, "accepted": told["report"]["accepted"]}})
        self.soon(lambda: not s.worker.is_alive(), 200)
        self.assertEqual(len(self.opens(s)["disagree"]), 1)


if __name__ == "__main__":
    unittest.main()
