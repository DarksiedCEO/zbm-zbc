"""Round 13. Any day of an ordinary business is the day of the disaster: with the real applications, a backup, all volumes lost, the role recover, open with new money held, and a day after it. What Stripe has and the
restored books lack is named, never refused. A day that is not here and that Finance itself takes for sound is a fault of the recovery, never a limit.

Set up like test_real_applications.py. Of each day: what happens before the backup, what after it, and what is missing then."""
import contextlib
import io
import json
import os
import re
import shutil
import signal
import threading
import time
import unittest
import unittest.mock
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import _runtime_path  # noqa: F401
import advice
import after_recovery
import backup_room
import cold_front
import condition
import coordinator
import last_good
import money_hold
import provider_recovery
import real_business
import recovery_books
import recovery_controller
import recovery_operator
import release
import repair_cli
import schedule_state
import self_open
import test_a_whole_role as whole
import test_real_applications as real
from cold_capture import SOURCE_FILES, sizes
from member_limits import limits
from owner_wire import MEMBERS, NoAnswer, Refused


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


def paid_order(t, r):
    """The invoice of an order (ordered), its page and the payment."""
    c = r.clients[0]
    c.invoice = r.ordered("order-42", c)
    c.session = r.page(c)
    and_paid(t, r)


def order_unheard(t, r):
    """An order after the backup, paid by card; nobody of us has heard of the money."""
    one = r.clients[0]
    one.invoice = r.ordered("order-42", one)
    one.session = r.page(one)
    one.payment = r.ask("stripe", "pays", one.session)["payment"]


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


HELD, NO_NEW_MONEY = (409, advice.NO_PAGE_YET), (503, money_hold.SENTENCE)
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
    # item 90: every kind of movement at Stripe, as it is missing
    "it came and went, and Stripe took a fee for that too": (1, 0, (debits,), (at_stripe("settles"), at_stripe("bounces", 400)), [("fee of charge", -500), ("fee of payment_failure_refund", -400)]),
    "it failed after the backup, with a fee": (1, 0, (debits, at_stripe("settles")), (at_stripe("bounces", 400),), [("payment_failure_refund", -120000), ("fee of payment_failure_refund", -400)]),
    "the tax on a fee of Stripe": (1, 0, (pays,), (MONTH, at_stripe("monthly_fee", 90, "tax_fee")), [("stripe_fee", -1000), ("tax_fee", -90)]),
    "a line of Stripe of another kind": (1, 0, (pays,), (at_stripe("monthly_fee", 250, "adjustment"),), [("adjustment", -250)]),
    "a dispute that came and was won after the backup": (1, 0, (pays,), (at_stripe("disputes", 30000), at_stripe("dispute_ends", True)), [("dispute", 0)]),
    "a dispute that came and was lost after the backup": (1, 0, (pays,), (at_stripe("disputes", 30000), at_stripe("dispute_ends", False)), [("adjustment", -30000), ("fee of adjustment", -1500)]),
    "a dispute that was won after the backup": (1, 0, (pays, at_stripe("disputes", 30000)), (at_stripe("dispute_ends", True),), [("adjustment", 30000), ("fee of adjustment", 1500)]),
    "paid, given back and disputed after the backup": (1, 0, (), (pays, at_stripe("refunds", 10000), at_stripe("disputes", 30000)), [("charge", 120000), ("fee of charge", -3510), ("refund", -10000), ("adjustment", -30000), ("fee of adjustment", -1500)]),
    "a payout that went and came back after the backup": (1, 0, (pays,), (PAYOUT, at_stripe("payout_fails")), []),
}


class EveryDay(real.Books):
    happens, same_books = real.TheWalk.happens, real.TheWalk.same_books

    def opens(self, s):
        """From the opening on everybody comes to Finance through its real gate, with the rule of its owner (item 29)."""
        out, r = super().opens(s), self.w.real
        front = cold_front.Front({"finance": r.ports["finance"]})
        self.addCleanup(front.stop)
        front.decides = lambda *what: self.owners["finance"].front.decides(*what)
        self.owners["finance"].front.door = front
        front.open()
        r.doors["finance"] = front.ports["finance"]
        return out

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
                self.to_the_yes(s)

    def test_every_day_too_late_for_an_event(self):
        """The same days, but Stripe sends no event any more: every kind is booked by hand, as the line says, or by an event that brings it too."""
        for name, (clients, days, before, after, missing) in DAYS.items():
            if missing:
                with self.subTest(name), unittest.mock.patch.object(recovery_books, "AGAIN", 0):
                    self.doCleanups()
                    self.setUp()
                    self.lived(clients, days, before, after)
                    s = self.recovers()
                    self.opens(s)
                    self.to_the_yes(s, {"hand"})

    def test_every_account_that_is_named_is_taken_by_finance(self):
        """Every account that a line can name, of every kind, and every one that a text or the runbook names: both sides, at the real Finance. One of them was refused (2070), so nobody could follow the line."""
        r = self.w.real = real_business.Business(self.base / "real", 1, 0)
        self.addCleanup(r.end)
        r.everybody()
        r.begin()
        client = r.clients[0].client
        kinds = [{"what": what, "whose": "pi_1", "fee": fee, "type": kind} for what in {*(v[0] for v in recovery_books.KEYS.values()), recovery_books.OTHER} for fee in (False, True) for kind in (*recovery_books.TYPES, *recovery_books.FEES, "adjustment")]
        named = {recovery_books.other_side(m, {"pi_1": client}) for m in kinds} - {"the account that it belongs to"}
        self.assertEqual({n.split()[0] for n in named}, {"1010", "1100", "1300", "5020", "5030"})
        self.assertEqual(recovery_books.other_side(kinds[0] | {"what": recovery_books.PAID, "fee": False}, {}), "1100 client:" + advice.WHOSE)
        texts = [text for path in (schedule_state, recovery_books, advice, after_recovery, release) for text in re.findall(r"'[^'\n]*'", Path(path.__file__).read_text())] + [(_runtime_path.REPOSITORY / "docs/runbooks/cold-backup.md").read_text()]
        named |= {code for text in texts for code in re.findall(r"(?:debit|credit|account|against) (\d{4})\b", text)} - {"1060"}
        for one in sorted(named):
            code, _, whose = one.partition(" ")
            for up in (("7.00", "0.00"), ("0.00", "7.00")):
                with self.subTest(one, up=up):
                    self.assertTrue(r.ask("finance", "corrects", ("1060", None, *up), (code, whose or None, *up[::-1])))
        with self.assertRaisesRegex(real_business.No, "FIN-02"):  # this test sees a refusal
            r.ask("finance", "corrects", ("1060", None, "7.00", "0.00"), ("2070", None, "0.00", "7.00"))

    def test_the_entry_of_the_right_client(self):
        """R46-REV-2. Two clients, the same price, both payments too old for an event; the line of the second one is done first. Each gets his own money in the books, whatever he did wrong on the way. And what Finance says to the same name twice."""
        for wrong in (None, advice.NAME_OF_ANOTHER, advice.FITS_SEVERAL, advice.SUM_OF_ANOTHER):
            with self.subTest(wrong=wrong):
                self.doCleanups()
                self.setUp()
                self.lived(2, 0, (), (pays,))
                with unittest.mock.patch.object(recovery_books, "AGAIN", 0):
                    s, r = self.recovers(), self.w.real
                    self.opens(s)
                    c, ask = self.asks(s)
                    a, b = r.clients
                    lines = lambda: {m["do"].partition("client:")[2].split()[0]: m for m in ask("check")["report"]["missing"] if m["what"] == recovery_books.PAID and not m["fee"]}
                    rows = lines()
                    self.assertEqual(set(rows), {a.client, b.client})
                    name, up, down = rows[b.client]["request_id"], ("1200.00", "0.00"), ("0.00", "1200.00")
                    entry = [("1060", None, *up), ("1100", "client:" + (a if wrong else b).client, *down)]
                    if wrong == advice.FITS_SEVERAL:  # a fee is booked to no client, and he has given it a name of his own
                        name, entry = "fee-of-tuesday", [("5020", None, "35.10", "0.00"), ("1060", None, "0.00", "35.10")]
                    elif wrong == advice.SUM_OF_ANOTHER:
                        name, entry = "money-of-tuesday", [("1060", None, *up), ("4110", None, *down)]
                    status, first = r.ask("finance", "correction", name, entry)
                    self.assertEqual((status, rows[b.client]["request_id"]), (201, rows[b.client]["id"]))
                    self.assertEqual(r.ask("finance", "correction", name, entry), [201, first])  # once more, or somebody else with the same token: the same entry
                    for minutes, other, says in ((16, entry, "first used more than 15 minutes ago"), (0, [("1060", None, "1.00", "0.00"), ("1100", "client:" + b.client, "0.00", "1.00")], "already used with a different body")):
                        status, said = r.ask("finance", "correction", name, other, minutes)
                        self.assertEqual((status, says in said), (409, True), said)
                    got = ask("check")["report"]
                    if wrong:
                        row, = [m for m in got["missing"] if m["id"] == first]
                        self.assertIn({advice.NAME_OF_ANOTHER: f"credit 1100 client:{a.client} 1200.00, but the line whose name it carries is {name}: debit 1060 1200.00 and credit 1100 client:{b.client} 1200.00", advice.FITS_SEVERAL: "carries no name", advice.SUM_OF_ANOTHER: "only another line is missing"}[wrong], row["do"])
                        self.assertEqual({k: m["request_id"] for k, m in lines().items()}, {k: m["id"] + ("-2" if wrong == advice.NAME_OF_ANOTHER and k == b.client else "") for k, m in rows.items()})
                        self.assertEqual(sum(m["do"].startswith(advice.LOOK_FIRST.partition("%s")[0]) for m in got["missing"]), 1 if wrong == advice.NAME_OF_ANOTHER else 2)
                    else:
                        self.assertEqual(set(lines()), {a.client})
                    for _ in range(4):
                        got = ask("check")
                        for m in got["report"]["missing"]:
                            self.assertIn(self.does(m), ("hand", "back"))
                    self.assertEqual((got["report"]["missing"], got["report"]["disagree"], ask("yes", got["yes_to"])), ([], [], {"held": False}))
                self.same_books()
                self.assertEqual({x.client: self.balances_of_finance("client:" + x.client).get("1100") for x in (a, b)}, {a.client: 0, b.client: 0})

    def test_booked_by_hand_and_then_the_event_after_all(self):
        """It was too late for an event, so the payment is booked by hand on the account of the client. He is not asked again. Then somebody has the event sent all the same: nobody says that he has paid twice, the entry is named and taken back, and his invoice is paid."""
        def through_an_unknown_page(t, r):
            one = r.clients[0]
            one.session = r.page(one)
            pays_unheard(t, r)
        for name, before, after in (("a page that Finance knows", (), (pays_unheard,)), ("a page made after the backup", (second_invoice,), (through_an_unknown_page,))):
            with self.subTest(name):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, before, after)
                s, r = self.recovers(), self.w.real
                with unittest.mock.patch.object(recovery_books, "AGAIN", 0):
                    self.opens(s)
                    c, ask = self.to_the_yes(s, {"hand"})
                    invoice = r.clients[0].invoice
                    self.assertEqual(self.answers_for(invoice), [HELD] * 2)
                    for event in r.ask("stripe", "all_events"):
                        r.deliver(event)
                    got = ask("check")["report"]
                    entries = [d["whose"] for d in got["disagree"]]
                    self.assertEqual((got["surplus"], got["missing"], len(entries)), ([], [], 2))
                    self.assertNotIn("MONEY_BELONGS_TO_NO_INVOICE", [n["word"] for n in after_recovery.notices(c, {}, int(time.time()))])
                    for entry in entries:
                        r.ask("finance", "reverses", entry)
                    got = ask("check")["report"]
                self.assertEqual((got["disagree"], got["missing"], got["surplus"]), ([], [], []))
                known = not before
                self.assertEqual((r.ask("finance", "status_of", invoice), self.names(got)), ("paid", []) if known else ("issued", [("PAID_AND_UNAPPLIED", invoice)]))
                self.refused(ask, "page", invoice, "Finance shows it paid" if known else "are here already")
                self.same_books()

    def does(self, line):
        """Exactly what stands at a line, and nothing else. -> which way it was."""
        r, do = self.w.real, line["do"]
        sends = re.search(r"have Stripe send (the newest charge[.]dispute event|\S+) of (\S+) again", do)
        if sends:
            kind, whose = sends.groups()
            fits = [body for body in r.ask("stripe", "all_events") for e in [json.loads(body)] if whose in (e["data"]["object"]["id"], e["data"]["object"].get("payment_intent") if "dispute" not in e["type"] else None)
                    and (e["type"] == kind or kind.startswith("the newest") and e["type"].startswith("charge.dispute"))]
            self.assertTrue(fits, do)
            self.assertEqual(r.deliver(fits[-1]), 200)
            return "event"
        books = re.search(r"(debit|credit) 1060 (\S+?)(?: and (debit|credit) (the account that it belongs to|\d{4})(?: (client:\S+))? (\S+))?, with request_id (\S+) and the same in its notes, then recovery check", do)
        out = re.search(r"Take it back by a correction that reverses (\S+), then", do)
        if out:
            r.ask("finance", "reverses", out[1])
            return "back"
        if books:
            side, money, _, other, client, same, name = books.groups()
            self.assertEqual((same or money, name), (money, line["request_id"]))
            client = client and client.replace(advice.WHOSE, r.clients[0].client)  # the person has found it in the Dashboard
            both = (money, "0.00")[::1 if side == "debit" else -1]
            r.ask("finance", "corrects", ("1060", None, *both), (other if other and other.isdigit() else "5020", client, *both[::-1]), name)
            return "hand"
        self.assertIn("brings this too", do)
        return "event"

    def to_the_yes(self, s, ways={"hand", "event"}):
        """Line by line as it says, check, and again, until nothing is missing. Then the yes, and the books are those of Stripe."""
        c, ask = self.asks(s)
        for _ in range(6):
            got = ask("check")
            lines = got["report"]["missing"]
            if not lines:
                break
            self.assertLessEqual({self.does(m) for m in lines}, ways)
        self.assertEqual((got["check"]["missing"], got["check"]["disagree"]), (0, "none"), lines)
        self.assertEqual(ask("yes", got["yes_to"]), {"held": False})
        if not got["report"]["on_its_way"]:
            self.same_books()
        return c, ask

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

    def test_a_declined_card_and_then_another_one(self):
        """R42-SPL-1: Finance has heard of the first card, the backup is made, and he pays within the minute. The event of that is still to come, and books it once."""
        def declined(t, r):
            got = r.ask("stripe", "first_card_declined", r.clients[0].session)
            t.named = got["payment"]
            self.assertEqual([r.deliver(event) for event in got["events"]], [200])

        def pays_now(t, r):
            pays_unheard(t, r)
            self.assertEqual(r.clients[0].payment, t.named)
        self.lived(1, 0, (declined,), (pays_now,))
        s = self.recovers()
        self.assertEqual({m["by"] for m in self.opens(s)["missing"]}, {"event"})
        for event in self.w.real.ask("stripe", "all_events"):
            self.w.real.deliver(event)
        _, ask = self.asks(s)
        self.assertEqual(ask("check")["report"]["missing"], [])
        self.same_books()

    def names(self, report):
        return sorted((p["why"], p["invoice"]) for p in report["pages"])

    def answers_for(self, invoice):
        """What whoever asks for the page of this invoice hears, by the ordinary way: HELD, NO_NEW_MONEY, or False if nothing stands in the way (Finance has the word then). A page is only looked at, never made here."""
        out, t = [], self.w.real.tokens["finance"]
        for method in ("POST", "GET"):
            status, raw = self.w.real.route("finance", method, f"/fin/v1/invoices/{invoice}/stripe-checkout", {"Authorization": "Bearer " + t["service"], "X-FIN-Caller-Token": t["callers"]["onboarding"], "Content-Type": "application/json"}, "{}" if method == "POST" else None)
            out.append(HELD if (status, raw) == HELD else NO_NEW_MONEY if (status, raw) == NO_NEW_MONEY else False)
        return out

    def test_paid_through_a_page_that_finance_does_not_know(self):
        """R42-NEM-1. Two clients; the page of the first is made and paid after the backup. His money comes into the books, the yes is given, he is not asked again; the other one is, by a word. Given back in full, he can be asked anew."""
        def his_page(t, r):
            c = r.clients[0]
            c.session = r.page(c)
        self.lived(2, 0, (second_invoice,), (his_page, and_paid))
        s, r = self.recovers(), self.w.real
        first, other = r.clients[0].invoice, r.clients[1]
        report = self.opens(s)
        self.assertEqual((self.names(report), {m["by"] for m in report["missing"]}), ([("PAID_PAGE_UNKNOWN", first)], {"event"}))
        self.assertEqual((report["pages"][0]["client"], report["pages"][0]["cents"], self.answers_for(first), self.answers_for(other.invoice)), ("acme-1", 120000, [HELD] * 2, [HELD] * 2))
        c, ask = self.asks(s)
        with self.assertRaisesRegex(Refused, "still missing"):
            ask("yes", ask("check")["yes_to"])
        for event in r.ask("stripe", "all_events"):
            r.deliver(event)
        got = ask("check")
        self.assertEqual((got["check"]["missing"], self.names(got["report"])), (0, [("PAID_AND_UNAPPLIED", first)]))
        self.refused(ask, "page", other.invoice, advice.FIRST_THE_YES)
        self.assertEqual(ask("yes", got["yes_to"]), {"held": False})
        self.page_by_word(ask, other)
        self.refused(ask, "page", first, "1200.00 USD of 1200.00 USD are here already")
        self.assertEqual((self.answers_for(first), self.held()), ([HELD] * 2, False))
        self.shift += 86400
        self.a_day(c, 10)  # a backup, and a day later
        ask("check")
        self.assertEqual((self.answers_for(first), {n["word"]: n["what"] for n in after_recovery.notices(c, {}, int(time.time())) if n["word"] != "PAGES_CAN_STILL_BE_PAID"}),
                         ([HELD] * 2, {word: names for word, names in (("INVOICES_ARE_HELD", first + " acme-1 1200.00"), ("CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM", ",".join(sorted(f"{i} acme-{n} 1200.00" for n, i in ((1, first), (2, other.invoice)))))) }))
        payment = report["pages"][0]["payment"]
        for event in r.ask("stripe", "refunds", payment, 60000):
            r.deliver(event)
        self.assertEqual(self.names(ask("check")["report"]), [(recovery_books.LOOK, first)])  # a half of it is here: the numbers are said, and no advice
        self.refused(ask, "page", first, "600.00 USD of 1200.00 USD are here already")
        for event in r.ask("stripe", "refunds", payment, 60000):
            r.deliver(event)
        self.assertEqual((self.names(ask("check")["report"]), self.answers_for(first)), ([], [HELD] * 2))
        self.page_by_word(ask, r.clients[0])
        and_paid(self, r)
        self.assertEqual((ask("check")["report"]["missing"], self.names(ask("report")["report"])), ([], []))
        self.same_books()

    def test_a_page_that_finance_does_not_know_and_nobody_has_paid(self):
        """It can be paid for a day. It ends unpaid, or he pays."""
        for pays_it in (False, True):
            with self.subTest(pays_it):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, (pays, second_invoice), (page_for_it,))
                s, r = self.recovers(), self.w.real
                one = r.clients[0]
                self.assertEqual(self.names(self.opens(s)), [("OPEN_PAGE_UNKNOWN", one.invoice)])
                c, ask = self.asks(s)
                self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
                self.refused(ask, "page", one.invoice, "a page is not decided")
                self.refused(ask, "void", one.invoice, "a page is not decided", one.session)
                if pays_it:
                    and_paid(self, r)
                else:
                    r.ask("stripe", "expires", one.session)
                self.assertEqual(self.names(ask("check")["report"]), [("PAID_AND_UNAPPLIED", one.invoice)] if pays_it else [])
                if pays_it:
                    self.refused(ask, "page", one.invoice, "are here already")
                else:
                    self.page_by_word(ask, one)
                self.same_books()

    def test_a_page_that_finance_knows_holds_nobody(self):
        """Made before the backup, paid after it: its event settles the invoice. Two pages for one invoice: the old one ended when the new one was made."""
        self.lived(2, 0, (pays, second_invoice, page_for_it, page_for_it), (and_paid,))
        s, r = self.recovers(), self.w.real
        self.assertEqual(self.names(self.opens(s)), [])
        for event in r.ask("stripe", "all_events"):
            r.deliver(event)
        _, ask = self.asks(s)
        got = ask("check")
        self.assertEqual((got["check"]["missing"], got["report"]["pages"]), (0, []))
        self.same_books()

    def test_an_invoice_that_finance_does_not_know(self):
        """Made, approved and paid after the backup. Nobody knows for which work the money is: no page for anybody, until a person says whose it is. Then the new ones get theirs by themselves, and those of before by his word."""
        self.lived(2, 0, (pays,), (paid_order,))
        s, r = self.recovers(), self.w.real
        report = self.opens(s)
        lost, payment = r.clients[0].invoice, report["pages"][0]["payment"]
        self.assertEqual(self.names(report), [("PAID_INVOICE_UNKNOWN", lost)])
        self.assertTrue(all("have Stripe send" in m["do"] for m in report["missing"]), report["missing"])
        for event in r.ask("stripe", "all_events"):
            r.deliver(event)
        c, ask = self.asks(s)
        got = ask("check")
        self.assertEqual((got["check"]["missing"], self.names(got["report"])), (0, [("PAID_INVOICE_UNKNOWN", lost)]))
        self.assertEqual(ask("yes", got["yes_to"]), {"held": False})
        anew, less, theirs = r.ordered("typed-anew", r.clients[0]), r.ordered("typed-anew-2", r.clients[0], "1100.00"), r.clients[1]
        theirs.invoice = r.ordered("another-job", theirs)
        for invoice in (anew, less, theirs.invoice):
            self.assertEqual(self.answers_for(invoice), [HELD] * 2)
        # they are the ones to be contacted, by the look and not only by the next comparison (item 40)
        after_recovery.somebody_asked(c, self.owners["finance"].line.says())
        c.check_worker.join()
        told = {n["word"]: n for n in after_recovery.notices(c, {"finance": {"held_invoices": self.owners["finance"].line.says()}}, int(time.time()))}
        self.assertEqual(({p["invoice"] for p in ask("report")["report"]["asked"]}, told["A_PAYMENT_HAS_NO_INVOICE"]["used"]), ({anew, less, theirs.invoice}, 1))
        self.assertIn(less + " %s 1100.00" % r.clients[0].client, told["CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM"]["what"])
        for client in r.clients:  # the old order again, for whomever: its number is gone for good (item 106)
            self.gone_for_good("order-42", client)
        self.refused(ask, "page", less, advice.FIRST_SETTLED, payment)
        # one of the open ones is the same work: it is voided first, as what is shown says
        before = ask("settled", payment)["shown"]["before_a_void"]
        self.assertEqual((len(before["breaks"]), before), (1, ask("check")["report"]["before_a_void"]))

        def void():
            r.finance(f"/fin/v1/invoices/{anew}/void", content_sha256=r.ask("finance", "content_of", anew), reason="duplicate_invoice")
        with self.assertRaisesRegex(real_business.No, "409.*before any invoice void"):
            void()
        self.closes_the_breaks(before)  # item 61
        void()
        self.assertEqual((r.ask("finance", "status_of", anew), ask("check")["report"]["before_a_void"]), ("void", None))
        self.assertEqual(self.fresh(c), ([("PAID_INVOICE_UNKNOWN", lost, True)], True))  # a second disaster after that: nobody has the earlier report
        shown = self.word(ask, "settled", payment)
        self.assertEqual({i["invoice"] for i in shown["open_invoices"]}, {less, theirs.invoice})
        later = r.ordered("work-of-later", theirs)
        self.assertEqual([self.answers_for(i) for i in (less, theirs.invoice, later)], [[HELD] * 2, [HELD] * 2, [False] * 2])
        self.page_by_word(ask, theirs)
        and_paid(self, NS(clients=[theirs], ask=r.ask, deliver=r.deliver))
        self.shift += 86400
        self.a_day(c, 10)
        self.assertEqual((self.names(ask("check")["report"]), self.answers_for(later)), ([("PAID_INVOICE_UNKNOWN", lost)], [False] * 2))
        self.word(ask, "settled-undo", payment)
        self.assertEqual(self.answers_for(later), [HELD] * 2)
        # all of the money is back with him: that opens nothing by itself, and his word works all the same
        for event in r.ask("stripe", "refunds", payment, 120000):
            r.deliver(event)
        got = ask("check")
        self.assertEqual((self.names(got["report"]), got["report"]["shut"], self.answers_for(later)), ([], [payment], [HELD] * 2))
        self.assertEqual(self.word(ask, "settled", payment)["read"], advice.IT_IS_GONE)
        self.assertEqual([self.answers_for(i) for i in (later, r.ordered("of-tomorrow", theirs))], [[HELD] * 2, [False] * 2])
        self.gone_for_good("order-42", theirs)  # also now
        self.same_books()

    def gone_for_good(self, number, client):
        """The door refuses the order, and says what to do."""
        with self.assertRaisesRegex(real_business.No, "409.*Take a new number"):
            self.w.real.ordered(number, client)

    def fresh(self, c):
        """What a recovery finds without the report of this one. -> (its pages, whether every page is refused)."""
        got = recovery_controller.judged(c, provider_recovery.transport_from_key(c.stripe_key, "TEST"), after_recovery.scope(c.root), after_recovery.newer(c), time.time, "none")[1]
        return [(p["why"], p["invoice"], p["lost"]) for p in got["pages"]], bool(recovery_books.found(got)["shut"])

    def test_clients_whose_invoices_alternate(self):
        """Item 83. Each client has paid two invoices, and by their names they alternate: A, B, A. Until now every walk with two clients had one paid invoice of each in the backup, and a second one only when there was one client.
        So nobody was asked about twice with another one between, and that question had no answer."""
        def second_paid(t, r):
            for c in r.clients:
                c.first, c.invoice = c.invoice, r.ask("finance", "invoice", c.client, c.contract)["invoice_id"]
                c.session = r.page(c)
                for event in r.ask("stripe", "pays", c.session)["events"]:
                    r.deliver(event)
        for clients in (1, 2, 3, 8):  # 25 are more than the storage of a first client takes, in bytes of Finance and in files of Legal: they are asked in test_money_hold, by the same two programs
            with self.subTest(clients):
                for _ in range(1 if clients != 2 else 12):
                    self.doCleanups()
                    self.setUp()
                    self.lived(clients, 0, (pays, second_paid), ())
                    r = self.w.real
                    order = [who for _, who in sorted((i, c.client) for c in r.clients for i in (c.first, c.invoice))]
                    if any(who in order[n + 2:] and order[n + 1] != who for n, who in enumerate(order)) or clients == 1:
                        break
                else:
                    self.fail("they never alternated")
                s = self.recovers()
                report = self.opens(s)
                self.assertEqual((report["missing"], report["pages"], report["business"]["acceptances"]), ([], [], 2 * clients))
                self.same_books()

    def test_how_many_paid_invoices_fit(self):
        """Items 85 and 97, measured with the real programs. What fills Finance is the number of paid invoices, whoever they belong to: the first mail at about 10, over the limit at about 26. Legal has one more file for each client."""
        for clients, each, percent, word in ((4, 2, range(40, 50), None), (5, 2, range(50, 58), "STORAGE_HALF"), (12, 2, range(90, 101), "STORAGE_URGENT"), (13, 2, range(101, 110), "STORAGE_URGENT"), (1, 8, range(40, 50), None), (1, 10, range(50, 58), "STORAGE_HALF"), (1, 26, range(101, 110), "STORAGE_URGENT")):
            with self.subTest(clients=clients, each=each):
                r = real_business.Business(self.base / f"{clients}-{each}", clients, 0)
                try:
                    r.everybody()
                    r.begin()
                    r.pays()
                    for _ in range(each - 1):
                        for c in r.clients:
                            c.invoice = r.ask("finance", "invoice", c.client, c.contract)["invoice_id"]
                            c.session = r.page(c)
                        r.pays()
                    size, files = sizes(r.stores["finance"])
                    legal = sizes(r.stores["legal"])[1]
                finally:
                    r.end()
                row = [size, limits("finance")["source"] - backup_room.ROOM]
                self.assertIn(100 * row[0] // row[1], percent)
                said = backup_room.level("finance", {"bytes": row, "files": [files, SOURCE_FILES]})
                self.assertEqual((said and (said["word"], said["member"], said["what"]), legal), (word and (word, "finance", "bytes"), 9 + clients))

    def test_he_pays_twice(self):
        """Items 67 b and 75. The invoice is held, for a debit is under way; he pays it by bank as well. From then on he is named, and each step is what the report says at that moment, to the end: Finance's break is closed."""
        def order(t, r):
            r.clients[0].invoice = r.ordered("order-42", r.clients[0])

        def page_and_debit(t, r):
            one = r.clients[0]
            one.session = r.page(one)
            one.payment = r.ask("stripe", "debits", one.session)["payment"]
        self.lived(2, 0, (pays, order), (page_and_debit,))
        s, r = self.recovers(), self.w.real
        self.opens(s)
        one = r.clients[0]
        c, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        named = self.surplus_of(c, ask)
        self.assertEqual(named()[0], [])
        r.ask("finance", "bank_line", "1200.00", one.invoice, "b")
        rows, do = named()
        self.assertEqual((rows, "still under way" in do), ([(one.payment, one.client, 120000)], True))
        for event in r.ask("stripe", "settles", one.payment):
            r.deliver(event)
        self.assertEqual(named(), ([(one.payment, one.client, 120000)], self.twice(one, 1200)))
        for event in r.ask("stripe", "refunds", one.payment, 50000):  # not as it says, only a part: then the numbers are said, and no advice
            r.deliver(event)
        self.assertEqual((named(), self.adds_up(ask)), (([], None), (120000, 70000, 120000)))
        events = r.ask("stripe", "refunds", one.payment, 70000)
        got = ask("check")
        self.assertEqual((got["report"]["surplus"], got["report"]["pages"], got["check"]["missing"]), ([], [], 1))  # the first refund is booked, the last one is not: its line under missing comes first (item 105)
        for event in events:
            r.deliver(event)
        rows, do = named()
        self.assertEqual(rows, [(one.payment, one.client, 0)])
        self.closes_as_it_says(do)
        self.assertEqual(named()[0], [])
        for event in r.ask("stripe", "refund_fails", one.payment, 70000):  # and one of the two refunds fails after all: its break is closed, but the money is with us again (round 16, item 14)
            r.deliver(event)
        self.assertEqual((named(), self.adds_up(ask)), (([], None), (120000, 70000, 120000)))

    def twice(self, one, usd):
        return advice.ASK_COMPLIANCE % one.client + advice.PAID_TWICE % (usd, 0, one.payment)

    def adds_up(self, ask):
        """The one invoice whose money does not add up: (due, here by Stripe, by the bank)."""
        row, = ask("report")["report"]["pages"]
        self.assertEqual((row["why"], "Give nothing back" in row["do"]), (recovery_books.LOOK, True))
        return tuple(row["facts"][k] for k in ("due", "stripe", "bank"))

    def test_a_part_by_bank_and_the_whole_by_page(self):
        """Round 17, items 9 and 18. New business: Finance books a transfer of another sum to nobody. The numbers are said, whatever becomes of his debit, and no door stands before it (FINANCE-BEFORE-FIRST-CLIENT.md)."""
        for ends in ("bounces", "settles"):
            with self.subTest(ends):
                self.doCleanups()
                self.setUp()
                self.lived(2, 0, (pays,), ())
                s, r = self.recovers(), self.w.real
                self.opens(s)
                one = r.clients[0]
                c, ask = self.asks(s)
                self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
                one.invoice = r.ordered("order-42", one)
                one.session = r.page(one)
                one.payment = r.ask("stripe", "debits", one.session)["payment"]
                self.assertEqual((self.names(ask("check")["report"]), after_recovery.notices(c, {}, int(time.time()))), ([], []))  # the ordinary debit: quietly
                r.ask("finance", "bank_line", "500.00", one.invoice)
                self.assertEqual(self.names(ask("check")["report"]), [(recovery_books.WAITS_ON, one.invoice)])
                self.happens(ends)
                self.assertEqual((self.names(ask("check")["report"]), self.adds_up(ask), self.answers_for(one.invoice)), ([(recovery_books.LOOK, one.invoice)], (120000, 120000 if ends == "settles" else 0, 50000), [False] * 2))

    def one_client(self):
        """After a recovery and the yes: one client who has paid by card before the backup."""
        self.lived(1, 0, (pays,), ())
        s, r = self.recovers(), self.w.real
        self.opens(s)
        c, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        return r, r.clients[0], c, ask

    def test_what_finance_has_not_heard_holds_the_name(self):
        """Round 18, item 8. An old invoice, paid by card and by wire. The card payment goes back, and his word comes before Finance hears it: refused until it has heard, line by line; then it is open, all is here by wire, and there is no page either."""
        for how in ("a refund", "a dispute", "a pair that hides itself"):
            with self.subTest(how):
                self.doCleanups()
                self.setUp()
                r, one, c, ask = self.one_client()
                r.ask("finance", "bank_line", "1200.00", one.invoice)
                self.refused(ask, "page", one.invoice, "Finance shows it paid")
                if how == "a dispute":
                    self.happens("disputes")
                    self.refused(ask, "page", one.invoice, "Finance shows it paid")
                    events = r.ask("stripe", "dispute_ends", one.payment, False)
                else:
                    events = r.ask("stripe", "refunds", one.payment, 120000)
                    if "pair" in how:
                        events = [*events, *r.ask("stripe", "refund_fails", one.payment, 120000), *r.ask("stripe", "refunds", one.payment, 120000)]
                self.refused(ask, "page", one.invoice, "Finance shows it paid", *([] if "pair" in how else [advice.ITS_LINE_FIRST]))
                for event in events:
                    r.deliver(event)
                self.refused(ask, "page", one.invoice, "1200.00 USD are here already")
                self.assertEqual(self.answers_for(one.invoice), [HELD] * 2)

    def test_an_order_that_is_inside_finance(self):
        """Red test 16. The same work is ordered anew while the word is said, and Finance needs its time for it, for the Ledger is slow: the word waits until it is through, and then that invoice is one of before."""
        r, ask, (payment,), _ = self.two_lost("pays")
        finance, ledger, made = self.owners["finance"], r.on["ledger"].p.pid, []
        sha = ask("settled", payment)["sha256"]
        os.kill(ledger, signal.SIGSTOP)
        try:
            before = finance.front.passed
            order = threading.Thread(target=lambda: made.append(r.ordered("same-work-inside", r.clients[0])))
            order.start()
            self.soon(lambda: finance.front.passed > before, 10)
            threading.Timer(3, lambda: os.kill(ledger, signal.SIGCONT)).start()
            started = time.monotonic()
            ask("settled", payment, sha)
        finally:
            os.kill(ledger, signal.SIGCONT)
        order.join(30)
        self.assertGreater(time.monotonic() - started, 2)
        self.assertEqual((self.answers_for(made[0]), self.answers_for(r.ordered("work-of-later", r.clients[1]))), ([HELD] * 2, [False] * 2))

    def test_he_pays_twice_and_one_of_them_is_by_hand(self):
        """Item 110. Too late for an event: the payment is booked by hand, and the invoice is still open in Finance. Then he pays it by wire as well. He is named until the payment is back with him; the entries by hand are named by then, and taken back."""
        def page_and_paid(t, r):
            one = r.clients[0]
            one.session = r.page(one)
            pays_unheard(t, r)
        self.lived(1, 0, (second_invoice,), (page_and_paid,))
        s, r = self.recovers(), self.w.real
        one = r.clients[0]
        with unittest.mock.patch.object(recovery_books, "AGAIN", 0):
            self.opens(s)
            c, ask = self.to_the_yes(s, {"hand"})
            row = ask("report")["report"]["pages"][0]
            self.assertEqual((row["why"], "ask nobody for this money" in row["do"]), ("PAID_BY_HAND", True))
            named = self.surplus_of(c, ask)
            self.assertEqual(named()[0], [])
            r.ask("finance", "bank_line", "1200.00", one.invoice)
            self.assertEqual((named(), self.adds_up(ask)), (([], None), (120000, 120000, 120000)))  # Finance has no break of it: so no advice, and the numbers
            self.assertNotIn("nothing is to be done", ask("report")["next"])
            for event in r.ask("stripe", "refunds", one.payment, 120000):
                r.deliver(event)
            got = ask("check")["report"]
            entries = [d["whose"] for d in got["disagree"]]
            self.assertEqual((len(entries), "THE BOOKS AND STRIPE DISAGREE" in ask("report")["next"]), (2, True))
            for entry in entries:
                r.ask("finance", "reverses", entry)
            rows, do = named()  # Finance has booked the payment for no invoice, and the refund of it: its break is closed as ever
            self.assertEqual(rows, [(one.payment, one.client, 0)])
            self.closes_as_it_says(do)
            self.assertEqual(named()[0], [])
            self.assertEqual(r.ask("finance", "status_of", one.invoice), "paid")
        self.same_books()

    def test_he_pays_twice_and_nothing_is_by_hand(self):
        """Item 116. As above, but the event of the payment can still be sent, and nobody has booked anything by hand: that is not said either."""
        def page_and_paid(t, r):
            r.clients[0].session = r.page(r.clients[0])
            pays_unheard(t, r)
        self.lived(1, 0, (second_invoice,), (page_and_paid,))
        s, r = self.recovers(), self.w.real
        one = r.clients[0]
        self.opens(s)
        c, ask = self.asks(s)
        named = self.surplus_of(c, ask)
        r.ask("finance", "bank_line", "1200.00", one.invoice)
        got = ask("check")
        self.assertEqual(([(p["payment"], p["left"], p["do"]) for p in got["report"]["surplus"]], {m["payment"] for m in got["report"]["missing"]}), ([(one.payment, 120000, advice.PAID_TWICE_NOT_BOOKED)], {one.payment}))
        self.assertIn(advice.EACH_LINE, got["next"])
        for event in r.ask("stripe", "all_events"):
            r.deliver(event)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        self.assertEqual(named(), ([(one.payment, one.client, 120000)], self.twice(one, 1200)))
        for event in r.ask("stripe", "refunds", one.payment, 120000):
            r.deliver(event)
        self.closes_as_it_says(named()[1])
        self.assertEqual((named()[0], ask("report")["report"]["missing"]), ([], []))
        self.same_books()

    def surplus_of(self, c, ask):
        def named():
            got = ask("check")
            told = {n["word"]: n["what"] for n in after_recovery.notices(c, {}, int(time.time()))}
            rows = got["report"]["surplus"]
            first = advice.EACH_LINE if got["report"]["missing"] else "1 payments are for an invoice that is paid already"  # what is missing in the books comes first
            self.assertEqual(("MONEY_BELONGS_TO_NO_INVOICE" in told, first in got["next"]), (bool(rows),) * 2)
            return [(p["payment"], p["client"], p["left"]) for p in rows], rows[0]["do"] if rows else None
        return named

    def closes_as_it_says(self, do):
        r = self.w.real
        path, given = re.search("POST (/fin/v1/breaks/[^ /]+/resolution) with ({.*})", do).groups()
        t = r.tokens["finance"]
        status, raw = r.route("finance", "POST", path, {"Authorization": "Bearer " + t["service"], "X-Andre-Approval-Token": t["andre"], "Content-Type": "application/json"}, given.encode())
        self.assertEqual(status, 200, raw)

    def test_he_disputes_what_he_paid_twice(self):
        """Item 93. He does not wait for our refund: his bank takes the money back. Nothing is given back meanwhile; lost, it is with him, by one half refunded or not; won, the rest is given back after all."""
        for given_back, won in ((0, False), (50000, False), (0, True)):
            with self.subTest(given_back=given_back, won=won):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, (debits,), ())
                s, r = self.recovers(), self.w.real
                self.opens(s)
                one = r.clients[0]
                c, ask = self.asks(s)
                self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
                named, left = self.surplus_of(c, ask), 120000 - given_back
                r.ask("finance", "bank_line", "1200.00", one.invoice)
                self.happens("settles")
                if given_back:
                    self.happens("refunds", given_back)
                self.assertEqual(named(), ([], None) if given_back else ([(one.payment, one.client, left)], self.twice(one, 1200)))  # a part was given back already: the numbers, and no advice
                self.happens("disputes", left)
                self.assertEqual(named(), ([(one.payment, one.client, left)], advice.THE_BANK_DECIDES))
                events = r.ask("stripe", "dispute_ends", one.payment, won)
                if won:
                    self.assertEqual(named(), ([(one.payment, one.client, left)], advice.PAID_TWICE_NOT_BOOKED))
                    for event in events:
                        r.deliver(event)
                    self.assertEqual((named(), self.adds_up(ask)), (([], None), (120000, left, 120000)))  # it was disputed: whether Stripe gives it back nobody has tried
                    self.happens("refunds", left)
                else:
                    got = ask("check")["report"]
                    self.assertEqual((got["surplus"], got["pages"], len(got["missing"])), ([], [], 1))  # Finance has not heard how it ended: that line comes first
                    for event in events:
                        r.deliver(event)
                rows, do = named()
                self.assertEqual(rows, [(one.payment, one.client, 0)])
                self.closes_as_it_says(do)
                self.assertEqual(named()[0], [])
                self.same_books()

    def test_a_lost_page_runs_out_and_nobody_has_paid(self):
        """The one fact that opens by itself: Stripe says of exactly this page that it has run out unpaid."""
        def order_and_page(t, r):
            one = r.clients[0]
            one.invoice = r.ordered("order-42", one)
            one.session = r.page(one)
        self.lived(1, 0, (pays,), (order_and_page,))
        s, r = self.recovers(), self.w.real
        self.assertEqual(self.names(self.opens(s)), [("OPEN_PAGE_UNKNOWN", r.clients[0].invoice)])
        _, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        anew = r.ordered("typed-anew", r.clients[0])
        self.assertEqual(self.answers_for(anew), [HELD] * 2)
        r.ask("stripe", "expires", r.clients[0].session)
        self.assertEqual((ask("check")["report"]["shut"], self.answers_for(anew)), ([], [False] * 2))
        self.gone_for_good("order-42", r.clients[0])
        self.same_books()

    def test_a_lost_order_that_is_given_back_is_not_paid_twice(self):
        """Item 94. Finance does not know the invoice; its money goes back in full, by a refund or by a dispute that we lose. No word of an invoice that was paid with other money; and pages are made again when a person has said so."""
        for how in ((("refunds", 120000),), (("disputes",), ("dispute_ends", False))):
            with self.subTest(how):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, (pays,), (order_unheard,))
                s, r = self.recovers(), self.w.real
                self.opens(s)
                for event in r.ask("stripe", "all_events"):
                    r.deliver(event)
                c, ask = self.asks(s)
                self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
                for thing in how:
                    self.happens(*thing)
                got = ask("check")
                self.assertEqual((got["report"]["surplus"], got["report"]["pages"], [n["word"] for n in after_recovery.notices(c, {}, int(time.time()))]), ([], [], ["A_PAYMENT_HAS_NO_INVOICE"]))
                self.assertNotIn("nothing is to be done", got["next"])
                self.word(ask, "settled", r.clients[0].payment)
                got = ask("check")
                self.assertEqual((after_recovery.notices(c, {}, int(time.time())), "nothing is to be done" in got["next"]), ([], True))
                self.same_books()

    def test_the_number_of_a_lost_order_is_used_again(self):
        """Items 91, 103 and 106. After the loss the numbers begin again, and order-42 would be an order of ANOTHER client. It is refused, before the yes and after it, after the word, and after the money is back; so the money of the one never lands on the invoice of the
        other. Nobody knows whose the lost payment is: all that was made before the word waits for one of its own."""
        self.lived(2, 0, (), (order_unheard,))
        s, r = self.recovers(), self.w.real
        self.opens(s)
        one, other = r.clients
        with self.assertRaisesRegex(real_business.No, "503"):  # no order at all before the yes
            r.ordered("order-43", other)
        for event in r.ask("stripe", "all_events"):
            r.deliver(event)
        _, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        self.gone_for_good("order-42", other)
        anew, theirs = r.ordered("typed-anew", one), r.ordered("order-43", other)
        self.word(ask, "settled", one.payment)
        self.assertEqual([self.answers_for(n) for n in (anew, theirs, r.ordered("order-44", other))], [[HELD] * 2, [HELD] * 2, [False] * 2])
        self.gone_for_good("order-42", other)
        for event in r.ask("stripe", "refunds", one.payment, 120000):
            r.deliver(event)
        self.assertEqual(ask("check")["report"]["pages"], [])
        self.gone_for_good("order-42", other)

    def test_the_report_is_gone_after_the_yes(self):
        """Item 95. Both copies are torn, or away: one check makes it anew. What a person had said stands at the door, and is not lost with it."""
        for how in ("torn", "away"):
            with self.subTest(how):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, (pays,), (order_unheard,))
                s, r = self.recovers(), self.w.real
                until = self.opens(s)["books_until"]
                for event in r.ask("stripe", "all_events"):
                    r.deliver(event)
                c, ask = self.asks(s)
                self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
                payment = r.clients[0].payment
                self.word(ask, "settled", payment)
                later = r.ordered("work-of-later", r.clients[0])
                for name in recovery_controller.REPORTS:
                    (c.root / name).write_bytes(b'{"account"') if how == "torn" else (c.root / name).unlink()
                self.assertEqual((ask("report")["next"], self.answers_for(later)), (advice.REPORT_IS_GONE, [False] * 2))
                got = ask("check")
                self.assertEqual((got["check"]["state"], got["report"]["books_until"], [bool(p["settled"]) for p in got["report"]["pages"]], got["report"]["shut"]), ("COMPARED", until, [True], []))
                self.assertEqual(self.answers_for(later), [False] * 2)
                self.same_books()

    def test_killed_after_a_recovery(self):
        """With the real programs and the real Ledger, whose marks agree with the logs of the five: any one of them is killed after the recovery, a person reopens, and all are open. So it is after a backup, too."""
        self.lived(1, 0, (pays,), (REFUND,))
        s = self.recovers()
        self.opens(s)
        for m in ("legal", "ledger", "finance", "compliance", "seo"):
            with self.subTest(m):
                self.restarted([m], "1", clean=False)
                look = self_open.SelfOpen(s.co)
                self.assertEqual({look.look() for _ in range(3)}, {"STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER"})
                repair_cli.operator_reopen(self.client)
                self.soon(lambda look=look: look.look() == "FINE")
                self.assertEqual(self.gates(s.co), [True] * 6)
        self.shift += 86400
        self.a_day(s.co, 10)

    def two_lost(self, *how):
        """Orders of one client that were paid after the backup, each in its way. -> how to ask, their payments, and one typed anew for the same work."""
        def after(t, r):
            c, self.orders_lost = r.clients[0], []
            for n, way in enumerate(how):
                c.invoice = r.ordered("lost-%d" % n, c)
                c.session = r.page(c)
                got = r.ask("stripe", way, c.session)
                self.orders_lost.append(got["payment"])
        self.lived(2, 0, (pays,), (after,))
        s, r = self.recovers(), self.w.real
        self.opens(s)
        for event in r.ask("stripe", "all_events"):
            r.deliver(event)
        c, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        return r, ask, self.orders_lost, r.ordered("typed-twice", r.clients[0])

    def closes_the_breaks(self, before):
        """Exactly what the text says (item 61)."""
        r = self.w.real
        for name in before["breaks"]:
            path, given = re.search("POST (/fin/v1/breaks/<name>/resolution) with (\\{.*\\})", before["read"]).groups()
            t = r.tokens["finance"]
            status, raw = r.route("finance", "POST", path.replace("<name>", name), {"Authorization": "Bearer " + t["service"], "X-Andre-Approval-Token": t["andre"], "Content-Type": "application/json"}, given.replace("<name>", name).encode())
            self.assertEqual(status, 200, raw)

    def test_who_asked_cannot_be_read(self):
        """The table of item 82, its last reader. He was told that we contact him, and the list of it is broken: one mail names whoever has something to pay, for he may be the one."""
        r, ask, (payment,), twice = self.two_lost("pays")
        c = self.w.c
        self.assertEqual(self.answers_for(twice), [HELD] * 2)
        (self.owners["finance"].root / money_hold.ASKED).write_bytes(b"{")
        got = ask("check")["report"]
        self.assertEqual(([p["invoice"] for p in got["asked"]], got["asked_unread"]), ([twice], True))
        self.assertIn("WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ", [n["word"] for n in after_recovery.notices(c, {}, int(time.time()))])
        self.assertEqual(self.answers_for(twice), [HELD] * 2)  # he asks again: written down anew, and the broken one is kept beside
        got = ask("check")["report"]
        self.assertEqual(([p["invoice"] for p in got["asked"]], got["asked_unread"]), ([twice], False))

    def test_he_waits_for_our_word(self):
        """Item 99. He asked for his page and heard that we contact him. That is not "nothing is to be done", until he has it. And if the list is broken by then, that is told."""
        self.lived(1, 0, (pays, second_invoice), ())
        s, r = self.recovers(), self.w.real
        self.opens(s)
        one, (c, ask) = r.clients[0], self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        self.assertIn("nothing is to be done", ask("check")["next"])
        self.assertEqual(self.answers_for(one.invoice), [HELD] * 2)

        def told():
            got = ask("check")
            return got["next"], [(n["word"], n["what"]) for n in after_recovery.notices(c, {}, int(time.time()))]
        says, mails = told()
        self.assertEqual(([w for w, _ in mails], advice.THEY_WAIT % 1 in says, "nothing is to be done" in says), (["CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM"], True, False))
        self.word(ask, "page", one.invoice)
        one.session = r.page(one)
        self.assertEqual([w for w, _ in told()[1]], [])
        (self.owners["finance"].root / money_hold.ASKED).write_bytes(b"{")
        and_paid(self, r)
        says, mails = told()
        self.assertEqual((mails, advice.SOMEBODY_MAY_WAIT in says, "nothing is to be done" in says), ([("WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ", None)], True, False))
        schedule_state.notices(after_recovery.notices(c, {}, int(time.time())))
        (self.owners["finance"].root / money_hold.ASKED).unlink()
        self.assertIn("nothing is to be done", told()[0])

    def test_settled_and_then_booked(self):
        """Items 74 and 106. The debit arrives after a person has settled it. Finance books it to no invoice; nobody is told that anybody has paid twice, and it shuts nothing anew."""
        r, ask, (payment,), twice = self.two_lost("debits")
        self.word(ask, "settled", payment)
        later = r.ordered("work-of-later", r.clients[1])
        for event in r.ask("stripe", "settles", payment):
            r.deliver(event)
        got = ask("check")["report"]
        self.assertEqual((self.names(got), got["surplus"], got["missing"], got["shut"]), ([("PAID_INVOICE_UNKNOWN", r.clients[0].invoice)], [], [], []))
        self.assertEqual([self.answers_for(i) for i in (twice, later)], [[HELD] * 2, [False] * 2])
        self.same_books()

    def test_an_older_volume_of_the_coordinator_after_a_word_was_taken_back(self):
        """Items 121 and 123. A payment was settled, and that word taken back; then the coordinator is deployed on its volume of between the two. Whoever speaks to the door first, the look, the daily comparison or a person: it stays shut."""
        for who, hours in (("look", 0), ("watch", 25), ("check", 0), ("settled-undo", 0)):
            with self.subTest(who):
                self.doCleanups()
                self.setUp()
                r, ask, (payment,), twice = self.two_lost("debits")
                self.word(ask, "settled", payment)
                later = r.ordered("work-of-later", r.clients[1])
                self.assertEqual(self.answers_for(later), [False] * 2)
                recover, keep, s = self.base / "recover", self.base / "keep", self.s
                shutil.copytree(recover, keep)
                self.word(ask, "settled-undo", payment)
                self.assertEqual(self.answers_for(later), [HELD] * 2)
                close = s.close

                def put_back():
                    close()
                    for p in (p for p in recover.iterdir() if p.suffix != ".lock"):
                        shutil.rmtree(p) if p.is_dir() else p.unlink()
                    for p in (p for p in keep.iterdir() if p.suffix != ".lock"):
                        shutil.copytree(p, recover / p.name) if p.is_dir() else shutil.copy2(p, recover / p.name)
                s.close = put_back
                c = self.its_place(s, self.w.c, "recover")
                c.stripe_key = "_".join(("sk", "test", "x"))
                if who == "check":
                    ask("check")
                elif who == "settled-undo":
                    self.assertEqual(ask("settled-undo", payment)["already"], "already done")
                self.assertEqual(self.answers_for(later), [HELD] * 2)
                look = self_open.SelfOpen(c, now=lambda hours=hours: time.time() + hours * 3600)
                for _ in range(12):
                    look.look()
                    self.assertEqual(self.answers_for(later), [HELD] * 2)
                    time.sleep(.2)
                self.soon(lambda c=c: not after_recovery.under_way(c), 60)
                got = ask("check")["report"]
                self.assertEqual((got["shut"], [p["settled"] for p in got["pages"] if p["lost"]], self.answers_for(later)), ([payment], [None], [HELD] * 2))

    def test_the_door_is_silent_once_after_a_restart(self):
        """Item 124. Nothing was put back. Two lost payments are settled, one is refunded since; the coordinator is deployed again, its daily comparison is due, and Finance does not answer the first question. What the person said stands."""
        r, ask, payments, _ = self.two_lost("pays", "pays")
        for payment in payments:
            self.word(ask, "settled", payment)
        later = r.ordered("work-of-later", r.clients[1])
        for event in r.ask("stripe", "refunds", payments[1], 120000):
            r.deliver(event)
        c = self.its_place(self.s, self.w.c, "recover")
        c.stripe_key = "_".join(("sk", "test", "x"))
        real, silent = c.clients["finance"].call, iter((True,))

        def call(path, body):
            if body.get("action") == "money-line" and next(silent, False):
                raise NoAnswer("TimeoutError")
            return real(path, body)
        c.clients["finance"].call = call
        look = self_open.SelfOpen(c, now=lambda: time.time() + 25 * 3600)
        self.soon(lambda: look.look() == "FINE" and getattr(c, "door_told", None) and not after_recovery.under_way(c) and getattr(c, "compared_with", None), 60)
        got = after_recovery.report(c.root)
        self.assertEqual((next(silent, None), got.get("made_anew"), all(p["settled"] for p in got["pages"] if p["lost"]), got["shut"], self.answers_for(later)), (None, None, True, [], [False] * 2))

    def test_the_volume_of_the_coordinator_alone_is_lost(self):
        """Item 81. A coordinator on an empty volume opens no business that is there already, and so it makes no backup: the volumes do not fit, and the mail says whom to call. What Finance's door holds stays as it is. The way on is the
        recovery, and the catalog of the last backup has the list."""
        r, ask, (payment,), twice = self.two_lost("debits")
        one = r.clients[0]
        self.backup()
        before = self.owners["finance"].line.record()
        self.ends(self.s)
        self.s = None
        shutil.rmtree(self.base / "recover")
        c = self.w.c = coordinator.Coordinator(self.base / "recover", whole.TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        with contextlib.suppress(Refused):
            c.begin(False)
        look = self_open.SelfOpen(c)
        for _ in range(3):
            look.look()
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(Refused, "THE_VOLUMES_DO_NOT_FIT_TOGETHER_CONTACT_THE_COORDINATOR"):
                repair_cli.operator_reopen(self.client)
        look.look()
        self.assertEqual((c.front.opened, self.owners["finance"].line.record(), self.told()["trouble"]["command"]), (False, before, advice.NEW_COORDINATOR))
        letter = next(x for x in self.observer.schedule.troubles(int(time.time()) + 3600) if x["error"] == "LOCKED")["lines"]
        self.assertIn(advice.IF_NEITHER, letter)
        self.assertNotIn(advice.PUT_BACK, letter)
        report, c, ask = self.lost_again(backup=False)
        self.assertEqual([(p["why"], p["invoice"], p["lost"]) for p in report["pages"]], [("PAID_INVOICE_UNKNOWN", one.invoice, True)])
        self.assertEqual((report["numbers"], self.answers_for(twice)), ([one.invoice], [HELD] * 2))

    def test_the_right_volumes_are_back_or_gone_for_good(self):
        """Item 57. An older volume of one service, of two, of the Ledger with one: refused, however often it is tried, and one mail. Way 1: the right ones are put back after the refused tries, and all open. Way 2, the mail's own words: they are gone, the recovery from the
        backup, to the open end."""
        for who in (("finance",), ("finance", "seo"), ("ledger", "finance")):
            for way in (1, 2):
                with self.subTest(who, way=way):
                    self.doCleanups()
                    self.setUp()
                    self.lived(1, 0, (pays,), (MONTH,))
                    s, r = self.recovers(), self.w.real
                    self.s = s
                    self.opens(s)
                    look = self_open.SelfOpen(s.co)
                    self.assertEqual(look.look(), "FINE")

                    def swap(names, kept, put):
                        for m in names:
                            self.gone(self.owners[m])
                            r.end(m, clean=True)
                            shutil.copytree(self.owners[m].source, self.base / kept / m)
                            shutil.rmtree(self.owners[m].source)
                            shutil.copytree(self.base / put / m, self.owners[m].source)
                        for m in names:
                            self.owners[m] = self.deploy(m)
                    for m in who:
                        shutil.copytree(self.owners[m].source, self.base / "older" / m)
                    for _ in range(3):  # the work of a day: Finance and SEO write, and with them the Ledger. One line alone could also be a write that was cut off, and has another text (BEHIND)
                        FEE(self, r)
                    r.delivers()
                    for _ in range(3):  # the memory takes an end that has stood for four seconds
                        self.assertEqual(look.look(), "FINE")
                        time.sleep(4.5)
                    swap(who, "right", "older")
                    for _ in range(2):
                        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(Refused, "OLDER_THAN"):
                            repair_cli.operator_reopen(self.client)
                        for _ in range(3):
                            look.look()
                    told = self.told()["trouble"]
                    self.assertEqual((told["member"], told["command"]), (",".join(m for m in MEMBERS if m in who), advice.OLDER % {"who": ", ".join(m for m in MEMBERS if m in who)}))
                    if way == 1:
                        swap(who, "wrong", "right")
                        for _ in range(3):
                            if look.look() == "FINE":
                                break
                            with contextlib.suppress(Refused), contextlib.redirect_stdout(io.StringIO()):
                                repair_cli.operator_reopen(self.client)
                        self.assertEqual((look.look(), self.gates(s.co)), ("FINE", [True] * 6))
                    else:
                        report, c, ask = self.lost_again(backup=False)
                        self.assertEqual(self.gates(c), [True] * 6)

    def test_both_copies_of_the_memory_are_bad_and_one_is_shut(self):
        """Item 98. The right volume is there, and still nothing opens, for nobody can say that it is the right one. One mail with one way: the recovery from the backup. It ends open."""
        self.lived(1, 0, (pays,), (REFUND,))
        s, r = self.recovers(), self.w.real
        self.opens(s)
        look = self_open.SelfOpen(s.co)
        self.assertEqual({look.look() for _ in range(3)}, {"FINE"})
        for name in (condition.LOG_ENDS, condition.SECOND):
            (s.co.root / name).write_bytes(b"{")
        self.restarted(["legal"], "1", clean=False)
        word = "WHAT_WAS_SEEN_ON_THE_VOLUMES_CANNOT_BE_READ"
        for _ in range(2):
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(Refused, word):
                repair_cli.operator_reopen(self.client)
            for _ in range(3):
                look.look()
        told = self.told()
        self.assertEqual((told["trouble"]["word"], told["trouble"]["command"], [n["word"] for n in look.notices if "VOLUMES" in n["word"]]), (word, advice.MEMORY_GONE, []))
        letter = next(x for x in self.observer.schedule.troubles(int(time.time()) + 3600) if x["error"] == "LOCKED")["lines"]
        self.assertIn(advice.IF_NEITHER, letter)
        self.assertIn(advice.ONCE_MORE + advice.MEMORY_GONE, str(letter))
        self.assertNotIn(advice.PUT_BACK, letter)
        self.s = s
        report, c, ask = self.lost_again()
        self.assertEqual(self.gates(c), [True] * 6)

    def test_all_volumes_are_lost_and_only_the_mail_is_in_hand(self):
        """Item 101. What a person really has: the line of the last mail BACKUP DONE; or, if a volume of one of the five is left, the file on it. He pastes it, and the recovery opens from exactly that backup.
        Item 115: a volume that was lost sixty hours after its last backup. He is told how old it is before anything is begun, and has to name it."""
        for hand in ("the mail", "the volume of legal", "an old volume"):
            with self.subTest(hand):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, (pays,), (REFUND,))
                if hand == "the mail":
                    self.observer.dispatch("/submit", {"action": "last-good", "good": {"made": int(time.time()), "locator": self.copies[3], "full": ["finance", "bytes", 24, 100]}})
                    letter = next(x for x in self.observer.schedule.troubles(int(time.time())) if x["error"] == "BACKUP DONE")["lines"]
                    line = next(x for x in letter if x.startswith('"selection":'))
                else:
                    last_good.remember(self.base, self.copies[3], time.time() - (60 * 3600 if hand == "an old volume" else 0))
                    line = '"selection":' + json.dumps(json.loads((self.base / last_good.THREE).read_bytes())[0])
                s = self.role()
                raw = '{"kind":"recover",%s,"scope":%s}' % (line, json.dumps(whole.SCOPE))
                if hand == "an old volume":
                    with self.assertRaisesRegex(Refused, "older than two days") as no:
                        recovery_operator.request_from_text(raw)
                    self.assertIn("60 hours old", no.exception.says)
                    raw = raw[:-1] + re.search(',"older":"[^"]*"', no.exception.says)[0] + "}"
                pasted = recovery_operator.request_from_text(raw)[0]
                with unittest.mock.patch.object(whole, "ORDER", pasted):
                    self.order()
                    for _ in range(2):
                        s.announce(NS(call=self.observer.dispatch))
                    self.assertFalse(s.is_open())  # it is said before anything opens
                    first = [x["lines"] for x in self.observer.schedule.troubles(int(time.time())) if x["error"] == "RECOVERY HAS BEGUN"]
                    self.assertEqual([x[0].split(" UTC, ")[1] for x in first], ["%d hours old. What was written since is not in it" % (60 if hand == "an old volume" else 0)])
                    self.soon(lambda: not s.worker.is_alive(), 200)
                self.assertEqual([m["type"] for m in self.opens(s)["missing"]], ["refund"])

    def test_all_lost_again_before_the_next_backup(self):
        """The table of readers, last line: coordinator and Finance are lost together. That is a recovery from the backup of before, whose catalog knows nothing of the first one. What was made again since is not in it, so it is lost by the plain fact."""
        r, ask, (payment,), twice = self.two_lost("debits")
        one = NS(**vars(r.clients[0]))
        self.word(ask, "settled", payment)
        self.word(ask, "page", twice)
        r.page(NS(**{**vars(one), "invoice": twice}))
        report, c, ask = self.lost_again(backup=False)
        self.assertEqual([(p["why"], p["invoice"], p["lost"]) for p in report["pages"]], [("OPEN_PAGE_UNKNOWN", twice, True), ("PAID_INVOICE_UNKNOWN", one.invoice, True)])
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        self.assertEqual((report["numbers"], self.answers_for(r.ordered("their-next", r.clients[1]))), (sorted([twice, one.invoice]), [HELD] * 2))
        for number in ("typed-twice", "lost-0"):
            self.gone_for_good(number, one)

    def lost_again(self, backup=True):
        """A backup, and all is lost, also the volume of the coordinator with every report. -> what the next recovery opens with, and how to ask it."""
        self.shift += 86400
        if backup:
            self.backup()
        self.disaster()
        if self.s is not None:
            self.ends(self.s)
        self.s = None
        shutil.rmtree(self.base / "recover")
        self.w.b2.clear()
        s = self.recovers()
        report = self.opens(s)
        return report, *self.asks(s)

    def test_three_losses(self):
        """Items 59, 68, 70 and 106. Each recovery finds the lost page again from the books and Stripe alone, and the number stays refused; what was typed anew is in the later backups, and is from before."""
        def lost_debit(t, r):
            c = r.clients[0]
            c.invoice = r.ordered("order-42", c)
            c.session = r.page(c)
            c.payment = r.ask("stripe", "debits", c.session)["payment"]
        self.lived(2, 0, (pays,), (lost_debit,))
        s, r = self.recovers(), self.w.real
        self.opens(s)
        c, ask = self.asks(s)
        one = r.clients[0]
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        anew = r.ordered("typed-anew", one)
        for _ in range(2):
            report, c, ask = self.lost_again()
            self.assertEqual(([(p["why"], p["invoice"], p["lost"]) for p in report["pages"]], report["numbers"]), ([("PAID_INVOICE_UNKNOWN", one.invoice, True)], [one.invoice]))
            self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
            self.assertEqual(self.answers_for(anew), [HELD] * 2)
            self.gone_for_good("order-42", r.clients[1])
            self.word(ask, "settled", one.payment)  # in the next life it is asked again
            self.assertEqual(self.answers_for(anew), [HELD] * 2)
        self.word(ask, "page", anew)

    def test_a_held_invoice_is_voided_and_ordered_anew(self):
        """Item 59. The backup has the invoice; its page and the debit came after it. Finance would let a person void it before the event comes: the door does not, and his word for it is refused, too. Were it voided all the same, the money has no home, and there is no page for
        anybody until he has said whose it is."""
        def order(t, r):
            r.clients[0].invoice = r.ordered("order-42", r.clients[0])

        def page_and_debit(t, r):
            one = r.clients[0]
            one.session = r.page(one)
            one.payment = r.ask("stripe", "debits", one.session)["payment"]
        self.lived(2, 0, (pays, order), (page_and_debit,))
        s, r = self.recovers(), self.w.real
        one = r.clients[0]
        self.assertEqual([(p["why"], p["lost"]) for p in self.opens(s)["pages"]], [("PAID_PAGE_UNKNOWN", False)])
        c, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})

        def voids(name=one.invoice):
            r.finance(f"/fin/v1/invoices/{name}/void", content_sha256=r.ask("finance", "content_of", name), reason="duplicate_invoice")
        with self.assertRaisesRegex(real_business.No, "409.*recovery void"):
            voids()
        self.refused(ask, "void", one.invoice, "not decided: wait")
        first = r.ordered("typed-first", one)
        self.assertEqual(r.ask("finance", "status_of", one.invoice), "issued")
        # item 100: the new one is to be voided, and what stands before that is named too
        for event in r.ask("stripe", "all_events"):  # Finance hears of the page that it does not know, and opens its break
            r.deliver(event)
        with self.assertRaisesRegex(real_business.No, "409.*before any invoice void"):
            voids(first)
        self.closes_the_breaks(ask("check")["report"]["before_a_void"])
        voids(first)
        self.assertIsNone(ask("check")["report"]["before_a_void"])
        door = r.doors.pop("finance")  # past the door
        voids()
        r.doors["finance"] = door
        anew = r.ordered("typed-anew", one)
        self.assertEqual(self.answers_for(anew), [False] * 2)
        self.assertEqual([(p["why"], p["lost"]) for p in ask("check")["report"]["pages"]], [("PAID_PAGE_UNKNOWN", True)])
        self.assertEqual((self.answers_for(anew), self.fresh(c)), ([HELD] * 2, ([("PAID_PAGE_UNKNOWN", one.invoice, True)], True)))
        self.word(ask, "settled", one.payment)  # a person knows what it is, and still has to look at what was typed anew
        one.invoice = anew
        self.page_by_word(ask, one)

    def word(self, ask, what, name):
        """A person reads what is shown and says it. -> what was shown."""
        shown = ask(what, name)
        self.assertEqual((shown["state"], ask(what, name, shown["sha256"])["state"]), ("SHOWN", "DONE"))
        return shown["shown"]

    def buys(self, r, number):
        """A media buy of the first client, and its invoice."""
        one, start = r.clients[0], date.today() + timedelta(days=30)
        got = r.finance("/fin/v1/media-buys", request_id=number, client_id=one.client, media_type="out_of_home", vendor_ref="vendor-billboard-co", description="Digital billboard, four weeks", flight_start=str(start), flight_end=str(start + timedelta(days=28)),
                        media_cost="1000.00", display="breakout", legal_ref=one.contract)
        one.buy, one.invoice = got["media_buy"]["buy_id"], got["invoice"]["invoice_id"]
        r.finance(f"/fin/v1/invoices/{one.invoice}/decision", content_sha256=got["invoice"]["content_sha256"], decision="approve")

    def test_a_media_buy(self):
        """Items 64, 69 and 106 at the real Finance. The buy was made before the backup, its page and the debit after it: neither the void of its invoice nor the cancel of the buy goes through, also by a word. Another buy was made after the backup: its number is refused too."""
        def debit(t, r):
            one = r.clients[0]
            one.session = r.page(one)
            one.payment = r.ask("stripe", "debits", one.session)["payment"]

        def after(t, r):
            debit(t, r)
            t.kept = [r.clients[0].buy, r.clients[0].invoice, r.clients[0].payment]
            self.buys(r, "buy-2")
            debit(t, r)
        self.lived(1, 0, (pays, lambda t, r: self.buys(r, "buy-1")), (after,))
        s, r = self.recovers(), self.w.real
        self.assertEqual(self.names(self.opens(s)), sorted([("PAID_PAGE_UNKNOWN", self.kept[1]), ("PAID_INVOICE_UNKNOWN", r.clients[0].invoice)]))
        _, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        buy, invoice, _ = self.kept
        for path, body in ((f"/fin/v1/invoices/{invoice}/void", {"content_sha256": r.ask("finance", "content_of", invoice), "reason": "duplicate_invoice"}), (f"/fin/v1/media-buys/{buy}/cancel", {})):
            with self.assertRaisesRegex(real_business.No, "409.*recovery void"):
                r.finance(path, **body)
        self.refused(ask, "void", invoice, "not decided: wait")
        with self.assertRaisesRegex(real_business.No, "409.*Take a new number"):
            self.buys(r, "buy-2")
        self.buys(r, "buy-3")
        self.assertEqual(self.answers_for(r.clients[0].invoice), [HELD] * 2)

    def test_money_of_a_void_invoice(self):
        """Round 18, item 12. A media buy is paid, given back and cancelled, which ends its invoice in a void; then the refund fails. The money is with us and is his: the report says what to give back, and when that is done nothing is said any more."""
        self.lived(1, 0, (pays, lambda t, r: self.buys(r, "buy-1")), ())
        s, r = self.recovers(), self.w.real
        self.opens(s)
        one = r.clients[0]
        c, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        self.page_by_word(ask, one)
        paid = r.ask("stripe", "debits", one.session)
        one.payment = paid["payment"]
        for event in (*paid["events"], *r.ask("stripe", "settles", one.payment)):
            r.deliver(event)
        for event in r.ask("stripe", "refunds", one.payment, 115000):
            r.deliver(event)
        got = ask("check")["report"]
        self.assertEqual((got["pages"], got["missing"], r.ask("finance", "status_of", one.invoice)), ([], [], "issued"))
        self.word(ask, "void", one.invoice)
        r.finance(f"/fin/v1/media-buys/{one.buy}/cancel")
        self.assertEqual((r.ask("finance", "status_of", one.invoice), ask("check")["report"]["surplus"]), ("void", []))
        for event in r.ask("stripe", "refund_fails", one.payment, 115000):
            r.deliver(event)
        got = ask("check")
        row, = got["report"]["surplus"]
        self.assertEqual((row["do"], row["left"]), (advice.ASK_COMPLIANCE % one.client + advice.MONEY_OF_A_VOID % (1150, 0, one.payment), 115000))
        self.assertEqual([n["word"] for n in after_recovery.about_names(c, {}) if n["word"].startswith("MONEY")], ["MONEY_BELONGS_TO_NO_INVOICE"])
        for event in r.ask("stripe", "refunds", one.payment, 115000):  # as he is told
            r.deliver(event)
        self.assertEqual((ask("check")["report"]["surplus"], [n for n in after_recovery.about_names(c, {}) if n["word"].startswith("MONEY")]), ([], []))

    def test_a_refund_that_failed_after_the_backup(self):
        """Round 16, item 12. Paid by debit, given back in full, backed up; then the refund fails at Stripe, and the money is with us again. Finance shows the invoice open, and does not even take the event for a media buy. Nobody is asked for it again
        until the money is back with him or the invoice is paid."""
        def order(t, r):
            one = r.clients[0]
            if self.kind == "media":
                start = date.today() + timedelta(days=30)
                got = r.finance("/fin/v1/media-buys", request_id="buy-1", client_id=one.client, media_type="out_of_home", vendor_ref="vendor-billboard-co", description="Digital billboard, four weeks", flight_start=str(start), flight_end=str(start + timedelta(days=28)),
                                media_cost="1000.00", display="breakout", legal_ref=one.contract)["invoice"]
                one.invoice = got["invoice_id"]
                r.finance(f"/fin/v1/invoices/{one.invoice}/decision", content_sha256=got["content_sha256"], decision="approve")
            one.session = r.page(one)
            one.payment, self.cents = r.ask("stripe", "debits", one.session)["payment"], r.ask("stripe", "public", one.session)["amount_total"]
            for e in r.ask("stripe", "settles", one.payment) + r.ask("stripe", "refunds", one.payment, self.cents):
                r.deliver(e)

        def fails(t, r):
            r.ask("stripe", "refund_fails", r.clients[0].payment, self.cents)
        for self.kind, before in (("media", (pays, order)), ("service", (pays, second_invoice, order))):
            with self.subTest(self.kind):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, before, (fails,))
                s, r = self.recovers(), self.w.real
                one = r.clients[0]
                self.assertEqual(self.names(self.opens(s)), [("PAID_AND_OPEN_AGAIN", one.invoice)])
                c, ask = self.asks(s)
                self.refused(ask, "page", one.invoice, advice.FIRST_THE_YES)
                for e in r.ask("stripe", "refunds", one.payment, self.cents):  # given back once more, and this time it stays
                    r.deliver(e)
                self.assertEqual(self.names(ask("check")["report"]), [])

    def test_the_first_refund_fails_after_he_has_paid_again(self):
        """Round 16, item 16. Paid by our page, given back, paid again by bank or by a second page; then the first refund fails, and the report says to give that back once more. Finance opens the invoice for that, although the second payment stands: he is
        not asked again, nobody is sent to give the good payment back, and it holds up nothing."""
        def back(t, r):
            one = r.clients[0]
            for e in r.ask("stripe", "settles", one.payment) + r.ask("stripe", "refunds", one.payment, 120000):
                r.deliver(e)

        def again(t, r):
            one = r.clients[0]
            one.first = one.payment
            if self.by == "bank":
                r.ask("finance", "bank_line", "1200.00", one.invoice)
            else:
                one.session = r.page(one)
                debits(t, r)
                for e in r.ask("stripe", "settles", one.payment):
                    r.deliver(e)
        for self.by in ("bank", "page"):
            with self.subTest(self.by):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, (debits, back, again), ())
                s, r = self.recovers(), self.w.real
                self.opens(s)
                one = r.clients[0]
                c, ask = self.asks(s)
                self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
                for e in r.ask("stripe", "refund_fails", one.first, 120000):
                    r.deliver(e)
                got = ask("check")["report"]
                self.assertEqual((got["surplus"], self.names(got)), ([], [(recovery_books.LOOK, one.invoice)]))  # both are matched by Finance, or its break of the failed refund is open: no program says which one goes back
                for e in r.ask("stripe", "refunds", one.first, 120000):  # the coordinator of this project has looked at it
                    r.deliver(e)
                self.assertEqual((r.ask("finance", "status_of", one.invoice), self.answers_for(one.invoice)), ("issued", [HELD] * 2))  # before anybody compares again (item 22)
                got = ask("check")
                for m in got["report"]["missing"]:  # Finance knows a refund of this payment up to this sum already, and does not book another one by itself
                    self.assertEqual(self.does(m), "hand")
                got = ask("check")
                self.assertEqual((r.ask("finance", "status_of", one.invoice), self.names(got["report"]), got["report"]["surplus"], got["report"]["missing"]), ("issued", [(recovery_books.LOOK, one.invoice)], [], []))  # what is due is here; and Finance's break of the refund that failed is open
                self.assertEqual(self.adds_up(ask), (120000, *((0, 120000) if self.by == "bank" else (120000, 0))))
                self.assertIn(advice.THEY_WAIT % 1, got["next"])  # he has asked for his page above, and was told that we contact him
                money = [n for n in after_recovery.notices(c, {}, int(time.time())) if n["word"] in ("INVOICES_ARE_HELD", "INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP")]
                self.assertEqual([(n["word"], n["what"]) for n in money], [("INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP", one.invoice + " acme-1 1200.00")])
                self.refused(ask, "page", one.invoice, "1200.00 USD of 1200.00 USD are here already")  # the row names him, and nobody asks him a second time
                self.assertEqual((self.answers_for(one.invoice), self.answers_for(r.ordered("other-work", one))), ([HELD] * 2, [False] * 2))
                self.same_books()

    def test_a_dispute_that_was_lost_and_is_won_after_the_backup(self):
        """Round 16, item 13. Finance has closed it and refuses every event of it. So it is booked by hand at once, against what the loss was booked to; then nothing is missing, 1300 is empty and the client owes nothing for it. The invoice is open again
        in Finance and the money is with us: nobody asks him for it."""
        def lost(t, r):
            p = r.clients[0].payment
            for e in r.ask("stripe", "disputes", p) + r.ask("stripe", "dispute_ends", p, False):
                self.assertEqual(r.deliver(e), 200)
        self.lived(1, 0, (pays, lost), (lambda t, r: r.ask("stripe", "dispute_ends", r.clients[0].payment, True),))
        s, r = self.recovers(), self.w.real
        one = r.clients[0]
        self.assertEqual(self.names(self.opens(s)), [("PAID_AND_SHOWN_OPEN", one.invoice)])
        c, ask = self.asks(s)
        rows = ask("check")["report"]["missing"]
        self.assertEqual({m["by"] for m in rows}, {"hand"})
        for m in rows:
            self.assertTrue(m["do"].startswith(advice.LOST_FOR_GOOD), m["do"])
            self.does(m)
        got = ask("check")
        self.assertEqual((got["report"]["missing"], got["report"]["disagree"], self.names(got["report"]), advice.NOTHING_TO_DO in got["report"]["pages"][0]["do"]), ([], [], [("PAID_AND_SHOWN_OPEN", one.invoice)], True))
        self.assertEqual(ask("yes", got["yes_to"]), {"held": False})
        self.assertEqual(self.answers_for(one.invoice), [HELD] * 2)
        balances = self.balances_of_finance()
        self.assertEqual((balances["1300"], balances["1060"]), (0, got["report"]["stripe_balance_cents"]))

    def test_a_second_payment_whose_dispute_was_lost_and_then_won(self):
        """Round 17, items 10 and 23. Paid by wire, and then by our page, which Finance books on 2070; he disputes the second, we lose, and after the backup we win. Each step as it says, to the end: he has his money back, and no account stays wrong."""
        def twice(t, r):
            one = r.clients[0]
            r.ask("finance", "bank_line", "1200.00", one.invoice, "b")
            for e in r.ask("stripe", "settles", one.payment) + r.ask("stripe", "disputes", one.payment) + r.ask("stripe", "dispute_ends", one.payment, False):
                self.assertEqual(r.deliver(e), 200)
        self.lived(1, 0, (debits, twice), (lambda t, r: r.ask("stripe", "dispute_ends", r.clients[0].payment, True),))
        s, r = self.recovers(), self.w.real
        one = r.clients[0]
        self.opens(s)
        c, ask = self.asks(s)
        rows = ask("check")["report"]["missing"]
        self.assertEqual([m["by"] for m in rows], ["hand"] * 2)
        for m in rows:
            loss = re.search("its entry of the loss, ([^ ,]+), by an exact reversal", m["do"])
            self.assertEqual(bool(loss), not m["fee"])
            if loss:
                r.ask("finance", "reverses", loss[1])
                m, = [n for n in ask("check")["report"]["missing"] if not n["fee"]]  # he was interrupted: the step that he has made is not said again (item 26)
                self.assertNotIn("reversal", m["do"])
            self.assertEqual(self.does(m), "hand")
        got = ask("check")
        self.assertEqual((got["report"]["missing"], got["report"]["disagree"], self.names(got["report"])), ([], [], [(recovery_books.LOOK, one.invoice)]))  # it was disputed: whether Stripe gives such a payment back nobody has tried
        self.assertEqual({k: got["report"]["pages"][0]["facts"][k] for k in ("due", "stripe", "bank")}, {"due": 120000, "stripe": 120000, "bank": 120000})
        self.assertEqual(ask("yes", got["yes_to"]), {"held": False})
        self.happens("refunds", 120000)
        got = ask("check")
        row, = got["report"]["pages"]
        self.assertEqual((got["report"]["missing"], got["report"]["surplus"], row["why"], {k: row["facts"][k] for k in ("due", "stripe", "bank")}, len(row["facts"]["breaks"])), ([], [], recovery_books.LOOK, {"due": 120000, "stripe": 0, "bank": 120000}, 2))  # Finance has it as lost and as given back, and says in a break of its own that this is more than he paid
        balances = self.balances_of_finance()
        self.assertEqual([balances.get(n, 0) for n in ("1100", "1300", "2070")] + [balances["1060"]], [0, 0, 0, got["report"]["stripe_balance_cents"]])
        self.same_books()

    def balances_of_finance(self, whose=None):
        r, out = self.w.real, {}
        t = r.tokens["finance"]
        journal = json.loads(r.route("finance", "GET", "/fin/v1/journal/zbm/entries", {"Authorization": "Bearer " + t["service"], "X-Andre-Approval-Token": t["andre"], "X-FIN-Caller-Token": t["callers"]["onboarding"]})[1])["entries"]
        for e in journal:
            for x in e["lines"]:
                if whose and x.get("subledger") != whose:
                    continue
                out[x["account"]] = out.get(x["account"], 0) + recovery_books.cents(x["debit"]) - recovery_books.cents(x["credit"])
        return out

    def test_a_held_draft_is_not_rejected(self):
        """Round 16, item 5. The backup holds a draft; it was approved, got its page and was paid after that. Finance would let a person reject it, and the same work would be charged again under a new number."""
        def draft(t, r):
            one = r.clients[0]
            if self.kind == "media":
                start = date.today() + timedelta(days=30)
                self.draft = r.finance("/fin/v1/media-buys", request_id="buy-1", client_id=one.client, media_type="out_of_home", vendor_ref="vendor-billboard-co", description="Digital billboard, four weeks", flight_start=str(start), flight_end=str(start + timedelta(days=28)),
                                       media_cost="1000.00", display="breakout", legal_ref=one.contract)["invoice"]
            else:
                self.draft = r.finance("/fin/v1/invoices", "onboarding", request_id="order-42", entity="zbm", client_id=one.client, kind="service", lines=[{"line_code": "seo_audit_services", "quantity": 1, "unit_price": "1200.00"}], payment_methods=["ach", "card"], legal_ref=one.contract)["invoice"]
            one.invoice = self.draft["invoice_id"]

        def approved_and_paid(t, r):
            r.finance(f"/fin/v1/invoices/{self.draft['invoice_id']}/decision", content_sha256=self.draft["content_sha256"], decision="approve")
            r.clients[0].session = r.page(r.clients[0])
            r.clients[0].payment = r.ask("stripe", "debits", r.clients[0].session)["payment"]
            r.ask("stripe", "settles", r.clients[0].payment)
        for self.kind in ("media", "service"):
            with self.subTest(self.kind):
                self.doCleanups()
                self.setUp()
                self.lived(1, 0, (pays, draft), (approved_and_paid,))
                s, r = self.recovers(), self.w.real
                one = r.clients[0]
                self.assertEqual(self.names(self.opens(s)), [("PAID_PAGE_UNKNOWN", one.invoice)])
                for event in r.ask("stripe", "all_events"):
                    r.deliver(event)
                c, ask = self.asks(s)
                self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})

                def rejects():
                    return r.finance(f"/fin/v1/invoices/{one.invoice}/decision", content_sha256=self.draft["content_sha256"], decision="reject")["invoice"]["status"]
                self.refused(ask, "void", one.invoice, "are here already")
                with self.assertRaisesRegex(real_business.No, "409.*recovery void"):
                    rejects()
                for event in r.ask("stripe", "refunds", one.payment, r.ask("stripe", "public", one.session)["amount_total"]):
                    r.deliver(event)
                self.assertEqual(self.names(ask("check")["report"]), [])
                self.word(ask, "void", one.invoice)
                self.assertEqual(rejects(), "void")

    def test_a_lost_invoice_whose_payment_is_still_on_its_way(self):
        """Item 106. The old order given again is refused; the debit arrives and is booked to no invoice, like a card payment; refunded in full, all is free, and the work gets a new number."""
        def lost_debit(t, r):
            c = r.clients[0]
            c.invoice = r.ordered("order-42", c)
            c.session = r.page(c)
            c.payment = r.ask("stripe", "debits", c.session)["payment"]
        self.lived(2, 0, (pays,), (lost_debit,))
        s, r = self.recovers(), self.w.real
        report, one = self.opens(s), r.clients[0]
        self.assertEqual((self.names(report), report["missing"]), ([("PAID_INVOICE_UNKNOWN", one.invoice)], []))
        self.assertIn("the number of this invoice is never used again", report["pages"][0]["do"])
        c, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        self.gone_for_good("order-42", one)
        self.refused(ask, "page", one.invoice, "does not know this invoice")
        anew = r.ordered("typed-anew", one)
        self.assertEqual((self.fresh(c), self.answers_for(anew)), (([("PAID_INVOICE_UNKNOWN", one.invoice, True)], True), [HELD] * 2))
        for event in r.ask("stripe", "settles", one.payment):
            r.deliver(event)
        self.assertEqual((self.names(ask("check")["report"]), self.answers_for(anew)), ([("PAID_INVOICE_UNKNOWN", one.invoice)], [HELD] * 2))
        for event in r.ask("stripe", "refunds", one.payment, 120000):
            r.deliver(event)
        self.assertEqual((self.names(ask("check")["report"]), self.answers_for(anew)), ([], [HELD] * 2))
        self.word(ask, "settled", one.payment)
        self.assertEqual(self.answers_for(r.ordered("work-of-later", one)), [False] * 2)
        self.gone_for_good("order-42", one)
        self.same_books()

    def test_a_page_from_before_that_can_still_be_paid(self):
        """Answer C: it is named in the report, in the mail and before the yes, and refuses nothing."""
        self.lived(2, 0, (pays, second_invoice, page_for_it), (lambda t, r: paid_order(t, NS(clients=r.clients[1:], ask=r.ask, deliver=r.deliver, ordered=r.ordered, page=r.page)),))
        s, r = self.recovers(), self.w.real
        report = self.opens(s)
        self.assertEqual([(p["invoice"], p["cents"]) for p in report["open_pages"]], [(r.clients[0].invoice, 120000)])
        for event in r.ask("stripe", "all_events"):
            r.deliver(event)
        c, ask = self.asks(s)
        got = ask("check")
        self.assertIn("1 pages from before the disaster can still be paid", got["next"])
        self.assertEqual(ask("yes", got["yes_to"]), {"held": False})
        self.assertIn("PAGES_CAN_STILL_BE_PAID", [n["word"] for n in after_recovery.notices(c, {}, int(time.time()))])

    def test_paid_too_long_ago_and_booked_by_hand(self):
        """No event brings it any more. The books are right, and the invoice stays open at Finance for ever."""
        self.lived(1, 40, (pays_unheard,), ())
        s, r = self.recovers(), self.w.real
        self.assertEqual({m["by"] for m in self.opens(s)["missing"]}, {"hand"})
        client = "client:" + r.clients[0].client
        r.ask("finance", "corrects", ("1060", None, "1200.00", "0.00"), ("1100", client, "0.00", "1200.00"), ("5020", None, "35.10", "0.00"), ("1060", None, "0.00", "35.10"))
        _, ask = self.asks(s)
        got = ask("check")
        self.assertEqual((got["check"]["missing"], self.names(got["report"])), (0, [("PAID_BY_HAND", r.clients[0].invoice)]))
        self.assertEqual((ask("yes", got["yes_to"]), self.answers_for(r.clients[0].invoice)), ({"held": False}, [HELD] * 2))

    def test_booked_by_hand_and_given_back_later(self):
        """Seed 2083 of the red team: no event brings the payment, it is booked by hand, and then the client is given his money back. Finance reads the whole payment and has it twice. The comparison names the entry; taken back, all is right."""
        self.lived(1, 40, (pays_unheard,), ())
        s, r = self.recovers(), self.w.real
        missing = self.opens(s)["missing"]
        self.assertTrue(all("Finance books this too" in m["do"] for m in missing), missing)
        entry = r.ask("finance", "corrects", ("1060", None, "1200.00", "0.00"), ("1100", "client:" + r.clients[0].client, "0.00", "1200.00"), ("5020", None, "35.10", "0.00"), ("1060", None, "0.00", "35.10"))
        _, ask = self.asks(s)
        got = ask("check")
        self.assertEqual((got["check"]["missing"], [h["may_come_later"] for h in got["report"]["by_hand"]]), (0, [True]))
        self.assertEqual(ask("yes", got["yes_to"]), {"held": False})
        REFUND(self, r)
        got = ask("check")
        self.assertEqual({d["whose"] for d in got["report"]["disagree"]}, {entry})
        r.ask("finance", "reverses", entry)
        got = ask("check")
        self.assertEqual((got["report"]["missing"], got["report"]["disagree"], got["report"]["explained"]["difference_cents"]), ([], [], 0))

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
        door = lambda method, path: self.owners["finance"].front.decides(method, path, b'{"request_id": "x"}', [])  # noqa: E731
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
        self.assertEqual((door("POST", "/fin/v1/invoices"), self.held(), ask("report")["next"].partition(" last")[0]), (False, False, "new money is not held. nothing is to be done."))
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

    def refused(self, ask, what, name, *why):
        """His word is not taken, and all the reasons are said."""
        with self.assertRaises(Refused) as no:
            ask(what, name)
        for x in why:
            self.assertIn(x, str(no.exception))

    def page_by_word(self, ask, one):
        """One word, one page, over the whole sum; and then the word is used up."""
        r = self.w.real
        self.assertEqual(self.answers_for(one.invoice), [HELD] * 2)
        shown = self.word(ask, "page", one.invoice)
        one.session = r.page(one)
        self.assertEqual((r.ask("stripe", "public", one.session)["amount_total"], self.answers_for(one.invoice)), (shown["cents"], [HELD] * 2))
        return shown

    def test_a_part_by_bank_is_given_back_and_then_he_gets_his_page(self):
        """Red test 37. Finance books a transfer of another sum to nobody. As long as it is here there is no page, also not by his word; he does what the refusal says, and the same word gives the page over the whole sum."""
        self.lived(1, 0, (pays, second_invoice), ())
        s, r = self.recovers(), self.w.real
        self.opens(s)
        one, (c, ask) = r.clients[0], self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        shown = ask("page", one.invoice)
        r.ask("finance", "bank_line", "500.00", one.invoice)
        self.refused(ask, "page", one.invoice, "500.00 USD of 1200.00 USD are here already")
        with self.assertRaises(Refused):
            ask("page", one.invoice, shown["sha256"])
        self.assertEqual(self.answers_for(one.invoice), [HELD] * 2)
        with self.assertRaises(Refused) as no:
            ask("page", one.invoice)
        entry = re.search("reverses_entry_id ([^ ,.;]+)", str(no.exception))[1]
        r.ask("finance", "reverses", entry)
        self.page_by_word(ask, one)
        and_paid(self, r)
        self.assertEqual((ask("check")["report"]["missing"], r.ask("finance", "status_of", one.invoice)), ([], "paid"))
        self.same_books()

    def test_what_was_made_before_waits_for_a_word_and_new_business_does_not(self):
        """Red tests 8, 9, 10, 20 and 30 at the real Finance. An issued invoice and a draft of before: page, void, rejection and cancel only by a word; the approval of the draft needs none, and it stays one of before. What is ordered after the yes needs none at all. After a second
        loss all of that is from before."""
        def draft(t, r):
            one = r.clients[0]
            t.draft = r.finance("/fin/v1/invoices", "onboarding", request_id="order-41", entity="zbm", client_id=one.client, kind="service", lines=[{"line_code": "seo_audit_services", "quantity": 1, "unit_price": "1200.00"}], payment_methods=["ach", "card"], legal_ref=one.contract)["invoice"]
            self.buys(r, "buy-1")
            t.old = r.ask("finance", "invoice", r.clients[1].client, r.clients[1].contract)["invoice_id"]
        self.lived(2, 0, (pays, draft), ())
        s, r = self.recovers(), self.w.real
        self.opens(s)
        one, two = r.clients
        buy, of_buy, old = one.buy, one.invoice, self.old
        c, ask = self.asks(s)
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})

        def ends(invoice, how):
            """The three ways that end in a void."""
            content = {"content_sha256": r.ask("finance", "content_of", invoice)}
            return {"void": lambda: r.finance(f"/fin/v1/invoices/{invoice}/void", reason="duplicate_invoice", **content), "reject": lambda: r.finance(f"/fin/v1/invoices/{invoice}/decision", decision="reject", **content),
                    "cancel": lambda: r.finance(f"/fin/v1/media-buys/{buy}/cancel")}[how]
        name = self.draft["invoice_id"]
        for invoice, how in ((old, "void"), (name, "reject"), (of_buy, "void"), (of_buy, "cancel")):
            with self.subTest(how), self.assertRaisesRegex(real_business.No, "409.*recovery void"):
                ends(invoice, how)()
        r.finance(f"/fin/v1/invoices/{name}/decision", content_sha256=self.draft["content_sha256"], decision="approve")
        self.assertEqual((r.ask("finance", "status_of", name), [self.answers_for(n) for n in (old, name, of_buy)]), ("issued", [[HELD] * 2] * 3))
        # one word, one page; its answer may be lost: the same open page is handed out by the next word, and no second one is made
        one.invoice, two.invoice = name, old
        self.page_by_word(ask, one)
        first = one.session
        self.page_by_word(ask, one)
        self.assertEqual(one.session, first)
        self.refused(ask, "void", name, first)
        self.word(ask, "void", of_buy)
        ends(of_buy, "cancel")()
        self.word(ask, "void", old)
        with self.assertRaisesRegex(real_business.No, "409"):  # the word was for a void, and not for a page
            r.page(two)
        ends(old, "void")()
        self.assertEqual([r.ask("finance", "status_of", n) for n in (of_buy, old)], ["void"] * 2)
        # new business, by itself
        fresh, other = r.ordered("order-50", one), r.ordered("order-51", two)
        self.assertEqual([self.answers_for(n) for n in (fresh, other)], [[False] * 2] * 2)
        two.invoice = other
        two.session = r.page(two)
        ends(fresh, "void")()
        report, c, ask = self.lost_again()
        self.assertEqual(ask("yes", ask("check")["yes_to"]), {"held": False})
        self.assertEqual(self.answers_for(other), [HELD] * 2)
        self.assertEqual(self.answers_for(r.ordered("order-52", one)), [False] * 2)

    def test_two_payments_without_an_invoice(self):
        """Item 84. Nobody knows whose they were. Each has a word of its own, and until the last one there is no page for anybody; a refund that fails after that asks nobody anew, for the payment is settled."""
        r, ask, (first, second), twice = self.two_lost("pays", "pays")
        report = ask("report")["report"]
        self.assertTrue(all(p["client"] is None and advice.NO_PAGE_AT_ALL in p["do"] for p in report["pages"]))
        self.word(ask, "settled", second)
        between = r.ordered("between-them", r.clients[1])
        self.assertEqual([self.answers_for(i) for i in (twice, between)], [[HELD] * 2] * 2)
        self.word(ask, "settled", first)
        later = r.ordered("their-next", r.clients[1])
        self.assertEqual([self.answers_for(i) for i in (twice, between, later)], [[HELD] * 2, [HELD] * 2, [False] * 2])
        do = [p["do"] for p in ask("report")["report"]["pages"]]  # item 111
        self.assertTrue(all(advice.NO_PAGE_AT_ALL not in x and x.endswith(advice.IS_SETTLED) for x in do), do)
        for event in (*r.ask("stripe", "refunds", first, 120000), *r.ask("stripe", "refund_fails", first, 120000)):
            r.deliver(event)
        self.assertEqual((ask("check")["report"]["shut"], self.answers_for(later)), ([], [False] * 2))

    def test_the_same_work_is_voided_as_it_says(self):
        """Item 80. Settled, and Finance has heard of the lost page: it refuses every void until its break is closed. What is shown says so, and what it says ends with the void."""
        r, ask, (payment,), twice = self.two_lost("pays")
        self.word(ask, "settled", payment)
        before = ask("check")["report"]["before_a_void"]

        def void():
            r.finance(f"/fin/v1/invoices/{twice}/void", content_sha256=r.ask("finance", "content_of", twice), reason="duplicate_invoice")
        with self.assertRaisesRegex(real_business.No, "409.*recovery void"):
            void()
        self.word(ask, "void", twice)
        with self.assertRaisesRegex(real_business.No, "409.*before any invoice void"):
            void()
        shown = ask("void", twice)["shown"]
        self.assertIn("Finance said 409", shown["last"])
        self.closes_the_breaks(before)
        self.word(ask, "void", twice)
        void()
        got = ask("check")
        self.assertEqual((r.ask("finance", "status_of", twice), got["report"]["before_a_void"], "nothing is to be done" in got["next"]), ("void", None, True))


if __name__ == "__main__":
    unittest.main()
