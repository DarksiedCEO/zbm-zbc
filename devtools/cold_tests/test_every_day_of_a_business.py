"""Round 13. Any day of an ordinary business is the day of the disaster: with the real applications, a backup, all volumes lost, the role recover, open with new money held, and a day after it. What Stripe has and the
restored books lack is named, never refused. A day that is not here and that Finance itself takes for sound is a fault of the recovery, never a limit.

Set up like test_real_applications.py. Of each day: what happens before the backup, what after it, and what is missing then."""
import time
import unittest

import _runtime_path  # noqa: F401
import after_recovery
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
LEAVES, ARRIVES, FAILS, CANCELLED = at_stripe("leaves", 50000), at_stripe("arrives"), at_stripe("payout_fails"), at_stripe("payout_cancelled")
WAITS, ANOTHER = at_stripe("refund_waits", 10000), at_stripe("refund_waits", 20000)
PAID, NOT_PAID = at_stripe("refund_ends", True), at_stripe("refund_ends", False)
OUT, ON_WAY = ("payout", -50000), "in_transit"


def hand_then_event_then_reversed(t, r):
    """R41-NEM-1. A payout is booked by hand, its event comes after all, and the entry by hand is taken back exactly."""
    events = r.ask("stripe", "pays_out", r.clients[0].payment, 50000)
    entry = r.ask("finance", "corrects", *PAYOUT_BY_HAND)
    for e in events:
        r.deliver(e)
    r.ask("finance", "reverses", entry)


PAYOUT_BY_HAND = (("1010", None, "500.00", "0.00"), ("1060", None, "0.00", "500.00"))
# R41-REV-1, REV-2: name: (clients, before the backup, after it, what is missing, [(type, state, Stripe's part minus that of the books)] on its way, how it ends after the yes, one after the other)
ON_ITS_WAY = {
    "a payout made before the backup arrives": (1, (pays, LEAVES), (), [], [("payout", ON_WAY, -50000)], (ARRIVES,)),
    "it fails": (1, (pays, LEAVES), (), [], [("payout", ON_WAY, -50000)], (FAILS,)),
    "it is cancelled": (1, (pays, LEAVES), (), [], [("payout", ON_WAY, -50000)], (CANCELLED,)),
    "a payout made after the backup arrives, with two clients": (2, (pays,), (LEAVES,), [], [("payout", ON_WAY, -50000)], (ARRIVES,)),
    "it fails, with two clients": (2, (pays,), (LEAVES,), [], [("payout", ON_WAY, -50000)], (FAILS,)),
    "it is cancelled, with two clients": (2, (pays,), (LEAVES,), [], [("payout", ON_WAY, -50000)], (CANCELLED,)),
    "it arrived and nobody heard of it": (1, (pays, LEAVES), (ARRIVES,), [OUT], [], ()),
    "it failed and nobody heard of it": (1, (pays, LEAVES), (FAILS,), [], [], ()),
    "one that is on its way, and one that came back": (1, (pays, PAYOUT, FAILS, LEAVES), (), [], [("payout", ON_WAY, -50000)], (ARRIVES,)),
    "a refund that waits and is paid": (1, (pays, WAITS), (), [], [("refund", "pending", 10000)], (PAID,)),
    "a refund that waits and fails": (1, (pays, WAITS), (), [], [("refund", "pending", 10000)], (NOT_PAID,)),
    "two refunds wait, and Finance has heard of one": (1, (pays, WAITS), (ANOTHER,), [], [("refund", "pending", 10000), ("refund", "pending", 0)], (PAID, NOT_PAID)),
    "two wait, nobody heard of the second, and both fail": (1, (pays, WAITS), (ANOTHER,), [], [("refund", "pending", 10000), ("refund", "pending", 0)], (NOT_PAID, NOT_PAID)),
    "a refund that waited has failed and nobody heard of it": (1, (pays, WAITS), (NOT_PAID,), [("refund that failed before it was paid", 10000)], [], ()),
}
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
    happens, same_books = real.TheWalk.happens, real.TheWalk.same_books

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

    def asks(self, s):
        c = self.its_place(s, s.co, "recover")
        c.stripe_key = "_".join(("sk", "test", "x"))
        return c, lambda *words: recovery_operator.ask(self.client, words, sleep=lambda n: time.sleep(.05))

    def test_what_is_on_its_way(self):
        """It refuses no yes, nothing is to be booked for it, and however it ends the books are those of Stripe."""
        for name, (clients, before, after, missing, ways, ends) in ON_ITS_WAY.items():
            with self.subTest(name):
                self.doCleanups()
                self.setUp()
                self.lived(clients, 0, before, after)
                s = self.recovers()
                report, r = self.opens(s), self.w.real
                self.assertEqual(([(m["type"], m["cents"]) for m in report["missing"]], [(w["type"], w["state"], w["differs"]) for w in report["on_its_way"]], report["disagree"]), (missing, ways, []))
                self.assertTrue(all(w["do"].startswith("wait, and book nothing") for w in report["on_its_way"]))
                c, ask = self.asks(s)
                if missing:
                    self.assertTrue(all(m["by"] == "event" for m in report["missing"]))
                    for event in r.ask("stripe", "all_events"):
                        r.deliver(event)
                got = ask("check")
                self.assertEqual((got["check"]["missing"], got["check"]["disagree"], ask("yes", got["yes_to"])), (0, "none", {"held": False}))
                for end in ends:
                    end(self, r)
                self.same_books()
                got = ask("check")["report"]  # and so says the watch after the yes
                self.assertEqual((got["missing"], got["disagree"], got["on_its_way"], got["explained"]["difference_cents"]), ([], [], [], 0))
                self.sound(r)

    def test_an_entry_and_its_reversal(self):
        """R41-NEM-1: they hide no payout that is missing, and lock no sound books."""
        self.lived(1, 0, (pays, hand_then_event_then_reversed), (PAYOUT,))
        s = self.recovers()
        report = self.opens(s)
        self.assertEqual(([(m["type"], m["cents"], m["by"]) for m in report["missing"]], report["disagree"], report["by_hand"]), ([("payout", -50000, "event")], [], []))
        _, ask = self.asks(s)
        with self.assertRaisesRegex(Refused, "still missing"):
            ask("yes", ask("check")["yes_to"])

    def test_by_hand_and_then_its_event(self):
        """R41-NEM-3: somebody books by hand against the advice, says yes, and Stripe's event comes after all. It is told, nobody is shut, and a reversal ends it."""
        self.lived(1, 0, (pays,), (PAYOUT,))
        s = self.recovers()
        do, r = self.opens(s)["missing"][0]["do"], self.w.real
        self.assertEqual(("Book nothing by hand" in do, "correction" in do), (True, False))
        entry = r.ask("finance", "corrects", *PAYOUT_BY_HAND)
        c, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        for event in r.ask("stripe", "all_events"):
            r.deliver(event)
        now = int(time.time()) + after_recovery.DAY + 60
        for at in (now, now + after_recovery.TWICE + 1):
            after_recovery.watch(c, at)
            c.check_worker.join()
        self.assertEqual([(n["word"], n["used"]) for n in after_recovery.notices(c, {}, at)], [("BOOKS_AND_STRIPE_DIFFER", 1)])
        self.assertEqual((self.gates(c), self.held()), ([True] * 6, False))
        r.ask("finance", "reverses", entry)
        got = ask("check")
        self.assertEqual((got["check"]["missing"], got["check"]["disagree"], after_recovery.notices(c, {}, at)), (0, "none", []))
        self.same_books()

    def test_by_hand_while_it_is_on_its_way(self):
        self.lived(1, 0, (pays, LEAVES), ())
        s = self.recovers()
        self.opens(s)
        r = self.w.real
        entry = r.ask("finance", "corrects", *PAYOUT_BY_HAND)
        _, ask = self.asks(s)
        got = ask("check")
        self.assertEqual([(m["type"], m["id"]) for m in got["report"]["missing"]], [("by hand, and on its way", entry)])
        with self.assertRaisesRegex(Refused, "still missing"):
            ask("yes", got["yes_to"])
        r.ask("finance", "reverses", entry)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        ARRIVES(self, r)
        self.same_books()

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
        self.assertEqual((door("POST", "/fin/v1/invoices"), self.held(), ask("report")["next"]), (False, False, "new money is not held. nothing is to be done"))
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
