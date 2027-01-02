"""Round 15, item 30. An advice was a text that nobody ever walked to its end, and three times a mail that was followed to the letter did not end the trouble.

Here a made-up person reads the mail that stands at this moment, does exactly what it says, and reads the next one, until all five are open (or new money is free). The trouble is one that the
advice is for, and the data are sound. WALKS says for each advice where it is walked; an advice that stands nowhere here makes the test red."""
import contextlib
import importlib
import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import advice
import condition
import five_owners
import log_reconcile
import older_volumes
import coordinator_rearm
import owner_rearm
import self_open
import repair_cli
import twice
import owner_wire
import schedule_state
import test_a_person_is_told as told
import test_every_shut_state as shut
from owner_wire import MEMBERS, Refused
from supervisor_log import word

HERE = "test_every_advice_is_walked.Walks."
REAL, RECOVERY, MONEY, DAYS = "test_would_start_again.ANight.", "test_a_whole_role.TheRecovery.", "test_money_hold.Yes.", "test_every_day_of_a_business.EveryDay."
WORDS = "test_the_word.Words."
WALKS = {  # advice, or a word of HELPS or TO_DO: where a person walks it to the end
    "REOPEN": HERE + "test_one_was_killed", "AGAIN": HERE + "test_one_is_in_doubt", "AGAIN_AND_REOPEN": HERE + "test_an_application_hangs", "NOT_READY": HERE + "test_a_list_that_waits",
    "VOID": REAL + "test_a_list_that_nobody_saw_in_time", "OLDER": REAL + "test_an_older_volume_is_put_back", "SAME_COMMIT": HERE + "test_half_a_release",
    "SESSION": HERE + "test_an_open_session", "HEARD": HERE + "test_a_silence_that_ends",
    "THIS_SERVICE_HOLDS_ITS_OWN_STORE_AND_IS_STARTED_IN_THE_WRONG_MODE": HERE + "test_the_wrong_mode",
    "THE_SERVICE_WAITS_FOR_AN_APPROVAL_OF_ITS_LIST_ITS_LOG_NAMES_IT": HERE + "test_a_list_that_waits", "THE_SERVICE_WOULD_NOT_START_AGAIN_ITS_LOG_NAMES_THE_LIST_TO_BE_APPROVED": REAL + "test_a_reopening_shuts_nobody_for_it",
    "THE_VOLUME_OF_THE_SERVICE_IS_OLDER_THAN_THE_ONE_IT_LAST_WORKED_ON": HERE + "test_an_older_volume", "MEMBER_SERVICE_TOKEN_MISSING": HERE + "test_a_token_is_missing",
    "THE_COORDINATOR_DOES_NOT_SAY_HOW_FAR_THIS_SERVICE_HAD_COME_REPAIR_REOPEN": HERE + "test_nobody_says_how_far_it_had_come",
    "VOLUMES": HERE + "test_the_volumes_are_not_of_the_last_reopening", "ORIGINAL_STORE_MISSING_RESTORE_REQUIRED": HERE + "test_the_store_is_not_there", "NO_YES": MONEY + "test_finance_holds_nothing_and_nobody_said_yes",
    "NOTHING_TO_DO": DAYS + "test_a_dispute_that_was_lost_and_is_won_after_the_backup", "GIVE_IT_BACK_AGAIN": DAYS + "test_a_refund_that_failed_after_the_backup", **{n: DAYS + "test_all_volumes_are_lost_and_only_the_mail_is_in_hand" for n in ("TOO_OLD", "HOW_OLD", "A_NEWER_ONE", "KEEP_THIS_MAIL")}, "NOT_YET": "test_recovery_operator.Operator.test_how_old_it_is", "NOT_READ": "test_recovery_operator.Operator.test_as_a_person_really_has_it", "MEMORY_GONE": DAYS + "test_both_copies_of_the_memory_are_bad_and_one_is_shut",
    **{n: MONEY + "test_both_copies_of_the_report_are_gone" for n in ("REPORT_IS_GONE", "CHECK_MAKES_IT")},
    "LOCKED": RECOVERY + "test_a_copy_that_proves_nothing_and_six_new_volumes",
    # a recovery: the trigger once more, until it is OPEN
    "PUT_RIGHT": RECOVERY + "test_each_check_is_asked_and_its_no_locks", "TRIGGER": RECOVERY + "test_from_the_order_to_open_and_the_first_backup", "IN_USE": RECOVERY + "test_the_volume_of_another_coordinator",
    "BEHIND": REAL + "test_a_refused_reopening_shuts_nobody", "THE_LEDGER_HOLDS_A_LINE_THAT_THIS_SERVICE_HAS_NOT_IT_WOULD_NOT_START": REAL + "test_a_refused_reopening_shuts_nobody", "IN_RECOVERY": RECOVERY + "test_a_list_that_waits_in_a_recovery", "UNWRITTEN": RECOVERY + "test_a_disk_that_takes_it_later", "ACCEPT": RECOVERY + "test_books_and_stripe_disagree", "SAME_TRIGGER": RECOVERY + "test_an_outage_at_each_part",
    "THIS_RESTORED_STORE_IS_NOT_PROVED_THE_ROLE_RECOVER_AND_RECOVER_TRIGGER_COME_FIRST": RECOVERY + "test_which_restore_is_not_proved", "EARLIER": RECOVERY + "test_the_volume_from_before_the_end_is_put_back_later",
    # new money is held
    "YES": MONEY + "test_a_check_then_a_yes_to_it", "YES_TO": MONEY + "test_a_check_then_a_yes_to_it", "GIVE_KEY": RECOVERY + "test_a_missing_key_never_shuts_what_was_recovered", "MISSING": DAYS + "test_from_the_opening_to_the_yes",
    "EACH_LINE": DAYS + "test_every_day", "EVENT": DAYS + "test_every_day", "DISAGREE": DAYS + "test_by_hand_and_then_its_event", "BY_HAND": DAYS + "test_from_the_opening_to_the_yes", "NOT_BY_HAND": DAYS + "test_every_day", "NEVER_BOOKED": DAYS + "test_every_day", "IT_STAYS": DAYS + "test_every_day", "THE_BANK_DECIDES": DAYS + "test_he_disputes_what_he_paid_twice", "BRINGS_IT_TOO": DAYS + "test_every_day", "ONE_ENTRY": DAYS + "test_every_day",
    **{n: DAYS + "test_the_entry_of_the_right_client" for n in ("ITS_NAME", "LOOK_FIRST", "NAME_OF_ANOTHER", "FITS_SEVERAL", "SUM_OF_ANOTHER", "TAKE_IT_OUT")},
    **{n: "test_money_line.Words." + t for n, t in {"NO_PAGE_YET": "test_one_page_for_one_word", "NO_VOID_WITHOUT_A_WORD": "test_a_void_has_a_word_of_its_own", "SOMETHING_CHANGED": "test_late_and_repeated_words", "FIRST_THE_YES": "test_before_the_yes",
                                                "FIRST_SETTLED": "test_a_payment_without_an_invoice", "FIRST_THE_LINE": "test_both_copies_bad", "THE_LINE_IS_GOOD": "test_both_copies_bad"}.items()},
    "TAKE_IT_BACK": DAYS + "test_by_hand_while_it_is_on_its_way", "BOOK_NOTHING": DAYS + "test_what_is_on_its_way", "MAY_COME_LATER": DAYS + "test_booked_by_hand_and_given_back_later", "HELD_INVOICES": DAYS + "test_an_invoice_that_finance_does_not_know",
    **{name: DAYS + "test_an_invoice_that_finance_does_not_know" for name in ("NO_PAGE_FOR_ANYBODY", "NO_PAGE_AT_ALL", "IS_SETTLED", "ENDS_BY_THE_MONEY", "SETTLED", "THEN_WITH_DIGEST", "TO_TAKE_IT_BACK", "IS_IT_THE_SAME_WORK", 
                                                                                    "TAKES_THE_WORD_BACK", "CONTACT_THEM", "THE_REST", "ITS_INVOICE_IS_LOST", "BEFORE_A_VOID")},
    "NOTHING_IS_LET_OUT": WORDS + "test_finance_is_silent", "MONEY_OF_A_VOID": DAYS + "test_money_of_a_void_invoice", "NUMBER_IS_GONE": DAYS + "test_a_lost_invoice_whose_payment_is_still_on_its_way", **{name: DAYS + "test_he_pays_twice" for name in ("PAID_TWICE_NOT_BOOKED", "PAID_TWICE", "PAYS_TWICE_SOON", "CLOSE_THE_BREAK", "NOT_BOOKED_YET", "SOMEBODY_PAYS_TWICE")}, "NOT_ANEW": DAYS + "test_a_held_invoice_is_voided_and_ordered_anew", "NEW_COORDINATOR": DAYS + "test_the_volume_of_the_coordinator_alone_is_lost", "THE_LOSS_BACK": DAYS + "test_a_second_payment_whose_dispute_was_lost_and_then_won", 
    **{n: WORDS + t for t, names in {
        "test_the_record_goes_bad_or_an_older_volume_of_finance_is_put_back": ("ALL_OF_THESE_BY_WORD", "HEAL_THE_LINE", "THE_LINE_IS_BAD"), "test_something_of_it_is_here": ("COMPLIANCE_HOLDS_IT",), "test_finance_is_silent": ("FINANCE_IS_SILENT",),
        "test_an_open_page_outlives_a_void": ("ITS_PAGE_IS_OPEN", "NO_VOID_FOR_IT"), "test_a_lost_payment_shuts_for_all_until_his_word": ("IT_HAS_A_PAYMENT",), "test_what_became_of_a_word": ("IT_HAS_RUN_OUT", "IT_STANDS_UNTIL", "NOBODY_KNOWS_THE_ANSWER"),
        "test_a_request_hangs": ("SOMEBODY_HANGS",)}.items() for n in names},
    **{n: DAYS + t for t, names in {
        "test_a_part_by_bank_is_given_back_and_then_he_gets_his_page": ("A_PART_IS_HERE", "BOOK_THE_TRANSFER_BACK", "SEND_HIM_A_PAGE", "NO_PAGE_FOR_IT"), "test_an_invoice_that_finance_does_not_know": ("EACH_IS_SETTLED", "WHOSE_IT_IS", "PAGES_AGAIN", "IT_IS_GONE"),
        "test_the_same_work_is_voided_as_it_says": ("FINANCE_SAID", "IT_WAS_USED", "NOW_VOID_IT", "IS_IT_TO_END"), "test_what_finance_has_not_heard_holds_the_name": ("ITS_LINE_FIRST",), "test_a_page_that_finance_does_not_know_and_nobody_has_paid": ("IT_IS_UNDER_WAY",)}.items() for n in names},
}
CALLS = {  # these say only: contact the coordinator of this project, or see the recovery; no command of a person ends the state
    "CALL", "FIRST", "NO_BACKUP_YET", "NOT_UNDERSTOOD", "LARGE_LEDGER", "CONTRADICTS", "NO_MORE_CLIENTS", "ONLY_WHAT_CANNOT_WAIT", "READS_ITS_LOG", "NOT_SETTLED", "NOBODY_KNOWS",
    "A_CONTROL_FILE_OF_THIS_VOLUME_IS_MISSING_OR_UNREADABLE", "THIS_SERVICE_WAITS_FOR_A_RESTORE_ON_AN_EMPTY_VOLUME", "THE_DUE_IS_TOO_FAR_AHEAD",
    "THE_COORDINATOR_HAS_NO_ROOM_FOR_A_BACKUP_AND_ITS_WAY_BACK", "THE_COORDINATOR_CANNOT_WRITE", "NO_RECOVERY", "INCIDENTS", "SEE_RECOVERY", "LOOK_AT_IT", "ITS_NUMBERS_DO_NOT_FIT", "NOT_THE_SUM", "HELD_BY_COMPLIANCE"}
OPEN = {  # all five are open and no money is held: nothing is to be opened by it
    "BOTH_AGAIN", "NOT_READ_HERE", "IS_LACKING", "PUT_BACK", "IF_IT_COMES_AGAIN", "PUT_NO_VOLUME", "WHO_ASKED", "SEE_SURPLUS", "NO_MAIL_NO_BACKUP", "THEY_WAIT", "SOMEBODY_MAY_WAIT", "NOT_HEARD", "TAKE_KEY", "DIFFER", "ONCE", "OWNER_CAPACITY_POLICY_MISMATCH", "LOOK_AT_THE_LOGS", "LOOK_AT_THE_LINE", "MEASURE", "DAMAGED", "NO_ANSWER", "KEEP_VOLUME", "LOOK_AT_PAGES", "LOOK_AT_THE_BANK", "CLOSE_THE_PAGE", "PAGES_ARE_OPEN", "WAIT", "BACKUP_REFUSED"}
PARTS = {  # a piece of a sentence, a name, or a table whose entries stand above
    "DO", "WHOSE", "RIGHTS", "IF_NEITHER", "AT_THE_LIMIT", "OTHER_COPY", "VARIABLE", "ASK_FIRST", "CANNOT_KNOW", "HELPS", "NOTHING_OPENED", "CHECK", "ASK_REPORT", "CHECK_AGAIN", "THEN_CHECK", "NEW_KEY", "BOTH_NEEDED", "WAYS", "BANK_FIRST", "SEE_NAMED", "COPY_BEFORE", "ENDS_UNPAID", "ENDS_BY_A_FACT", "IT_HAS_CHANGED", "BOTH_STAY", "ONCE_MORE", "IF_AGAIN", "THE_LINE_FIRST", "WON", "IT_WAITS", "IT_IS_NOT_DECIDED", "ASK_COMPLIANCE", "ASK_WHOSE", "NO_SUCH_PAYMENT", "ONLY_AN_ISSUED_ONE", "IT_HAS_ENDED", "LOST_FOR_GOOD", "NOTHING_TO_TAKE_BACK",
    "KEY", "NO_RIGHT", "OTHER_KEY", "NO_KEY", "STRIPE_AWAY", "SHORT", "NEWS", "BOOKS", "OWNERS", "VOLUME", "BUSY", "HANGS", "UNKNOWN", "TO_DO", "REFUSED_UNTIL", "SAME_CAUSE", "NOT_NOW"}


class Every(unittest.TestCase):
    def test_every_advice_has_its_walk(self):
        there = {n for n in vars(advice) if n.isupper()} | set(advice.HELPS)
        lists = [set(WALKS), CALLS, OPEN, PARTS]
        self.assertEqual(there ^ set().union(*lists), set())
        self.assertEqual(sum(map(len, lists)), len(there))  # each stands in one of them
        for where in WALKS.values():
            module, case, test = where.split(".")
            self.assertTrue(callable(getattr(getattr(importlib.import_module(module), case), test, None)), where)

    def test_who_only_calls_says_so(self):
        for name in CALLS & (set(vars(advice)) | set(advice.HELPS)):
            text = advice.HELPS.get(name) or getattr(advice, name)
            self.assertRegex(text, "(call|contact) the coordinator|recovery|runbook", name)


NAME = "a1b2c3d4e5f60718"  # of a list that a service shows


class Service(five_owners.Owner):
    """Its application is a stand-in, and what is wrong with it stays wrong through every deployment, until the setting is put right that the mail names. world.sick: {service: what it is}."""

    def __init__(self, world, member):
        super().__init__(world, member)
        self.reconcile = world.set.get(member, {}).get("RECONCILE_MODE", "")

    def start(self, initial=False):
        if getattr(self.world, "c", None) is None:  # the first start of all, before there is a coordinator
            return self.ordinary(initial)
        if log_reconcile.older(self):
            raise Refused(log_reconcile.OLDER)
        if self.reconcile:
            log_reconcile.settle(self)
        return self.ordinary(initial)

    def settle(self):
        if self.world.sick.get(self.member) == "a list" and self.reconcile != NAME:
            raise Refused(log_reconcile.WAITS)
        self.world.sick.pop(self.member, None)

    def ordinary(self, initial):
        if self.world.sick.get(self.member) in ("a list", "the Ledger has more"):
            raise Refused("native child not ready")
        return super().start(initial)

    def headers(self):
        if self.world.sick.get(self.member) == "no token":
            raise Refused("member service token missing")
        return super().headers()

    def call(self, path, body):
        if self.world.sick.get(self.member) == "wrong mode":
            raise Refused("this service holds its own store and is started in the wrong mode")
        if self.world.sick.get(self.member) == "away":
            raise Refused("control outcome unavailable")
        if path == "/status" and body.get("inspect") == "log":
            return {"member": self.member, "boot": self.boot, "compared": log_reconcile.compared(self, body["known"])}
        if path == "/status" and body.get("inspect") == "agrees":  # the marks in the Ledger, as the services write them: here the two agree unless something is wrong with the service
            tips = {m: [7, "x"] for m in MEMBERS if m != "ledger"}
            if self.member == "ledger" and getattr(self, "anchorless", False):
                raise Refused("control outcome unavailable")
            if self.member == "ledger":
                return {"anchors": {m: [6, "w"] if self.world.sick.get(m) == "the Ledger has less" else t for m, t in tips.items()}}
            return {"tip": None if self.world.sick.get(self.member) == "says nothing" else tips[self.member]}
        out = super().call(path, body)
        if self.world.sick.get(self.member) == "older program" and path == "/status" and "talk" in out:
            out["talk"] -= 1
        return out


class Walks(told.Sitting):
    owner_of_a_store = Service

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(log_reconcile, "settle", lambda o: o.settle()))
        self.enterContext(patch.object(five_owners, "Owner", Service))
        five_owners.World.sick, five_owners.World.set = {}, {}
        self.addCleanup(lambda: [delattr(five_owners.World, n) for n in ("sick", "set")])
        self.begin(due_in=30 * told.DAY)
        self.backed, real = True, older_volumes.way_out  # as if there were a good backup: this world has none for a month, and no advice but this one asks for it
        self.enterContext(patch.object(older_volumes, "way_out", lambda c, who: real(NS(root=c.root, doc={**c.doc, "last_success": self.backed}), who)))

    def mail(self):
        """What stands in the mail of this moment, or None if nothing is wrong."""
        self.go(told.STEP)
        found = [x for x in self.w.observer.schedule.troubles(self.now) if x["bad"]]
        return next(line for line in found[0]["lines"] if line.startswith("what to do: ")).removeprefix("what to do: ") if found else None

    def gives(self, word="reopen", *more):
        """One command of a person. -> OPENED, DONE, or why not."""
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                v = repair_cli.operator_command(NS(call=lambda path, body: five_owners.wire(self.w.c.catalog_status, path, body)), word, *more)
        except Refused as exc:
            return str(exc)
        return "OPENED" if v.get("phase") == "DONE" else "DONE"

    def obey(self, text, before):
        """The person. He knows no program: he takes the text from left to right. A step that begins with "If it does not start again" is for the second time that he reads the same."""
        w, again = self.w, text in before
        if text == advice.HEARD:
            return
        m = re.match("deploy (\\w+) again, then repair reopen. If it does not start again, set its RECONCILE_MODE variable to 1, deploy it, then repair reopen", text)
        if m:
            if again:
                w.set.setdefault(m[1], {})["RECONCILE_MODE"] = "1"
            w.deploy(m[1])
            self.gives()
            return
        m = re.match("was a volume of (\\w+) put back since it last ran", text)
        if m:  # no. The log names the list, Andre sets it (runbook, step 2)
            w.set.setdefault(m[1], {})["RECONCILE_MODE"] = NAME
            w.deploy(m[1])
            return
        m = re.match("keep all volumes. 1. Put the right one of ([a-z, ]+) back, deploy again, then repair reopen", text)
        if m:
            for name in m[1].split(", "):
                self.right_volume(name)
            w.deploy(*m[1].split(", "))
            self.gives()
            return
        m = re.match("set the variable BACKUP_RECOVERY_MODE of (\\w+) to 0 in Railway and deploy it again|set the missing service token of (\\w+) in Railway, deploy \\w+ again", text)
        if m:
            w.sick.pop(m[1] or m[2])
            w.deploy(m[1] or m[2])
            text = text[m.end():]
        m = re.search("The store of (\\w+) is not on its volume. Keep all volumes. The right volume", text)
        if m:
            w.deploy(m[1])
            return
        for step in re.split(", then |, and |\\. ", text):
            m = re.match("deploy ([a-z]+(?: and [a-z]+)*) again(?:, of the same commit as the others)?|end the open ssh session of (\\w+)", step)
            if m:
                for name in (m[1] or m[2]).split(" and "):
                    self.assertIn(name, MEMBERS)
                    if w.sick.get(name) in ("older program", "a session", "away"):
                        w.sick.pop(name)
                    w.deploy(name)
            elif step.startswith("repair reopen"):
                self.gives()
            elif step.startswith("repair end-backup "):
                self.gives(*step.removeprefix("repair ").split())

    def walk(self, *has, only_open=False):
        """-> the texts of all mails until all five are open and nothing is wrong. has: what one of them must have said."""
        read = []
        for _ in range(7):
            text = self.mail()
            if (text is None or only_open) and read and self.w.all_open():
                break
            if text is None:  # nothing is told for the first quarter of an hour
                continue
            self.obey(text, read)
            read.append(text)
            if self.w.c.repair_worker:
                self.w.c.repair_worker.join()
        self.assertTrue(self.w.all_open(), read)
        self.assertTrue(only_open or self.mail() is None, read)  # only_open: that night has no backup, and the mail goes on to say so
        for x in has:
            self.assertTrue(any(x in t for t in read), (x, read))
        return read

    def test_one_was_killed(self):
        self.w.deploy("ledger")
        self.assertEqual(self.walk(), ["repair reopen"])

    def test_one_is_in_doubt(self):
        self.w.owners["finance"].fenced = True
        self.walk("deploy finance again")

    def test_an_application_hangs(self):
        self.w.sick["compliance"] = "away"
        self.walk("deploy compliance again, then repair reopen")

    def test_half_a_release(self):
        self.w.sick["legal"] = "older program"
        self.w.deploy("legal")
        self.walk("of the same commit as the others")

    def test_the_wrong_mode(self):
        self.w.sick["finance"] = "wrong mode"
        self.w.deploy("finance")
        self.walk("BACKUP_RECOVERY_MODE of finance to 0")

    def test_a_token_is_missing(self):
        self.w.sick["seo"] = "no token"
        self.w.deploy("seo")
        self.walk("set the missing service token of seo")

    def test_an_open_session(self):
        def quiescent():
            if self.w.sick.get("ledger") == "a session":
                raise Refused("another process in its container; end the open ssh session or deploy it again")
        self.w.sick["ledger"] = "a session"
        with patch.object(owner_rearm, "require_quiescent", quiescent):
            self.w.deploy("ledger")
            self.walk("end the open ssh session")

    def test_a_list_that_waits(self):
        """own.py waits_: a write that was cut off, deployed before anybody saw it; its variable is 1; its list; its name; and then, as the last mail says, one command."""
        for member in log_reconcile.ROUTE:
            with self.subTest(member):
                self.w.sick[member], self.w.set[member] = "a list", {}
                self.w.deploy(member)
                read = self.walk("was a volume of %s put back" % member)
                self.assertEqual(read[-1], "repair reopen")

    def log(self, member, lines):
        (self.w.owners[member].source / log_reconcile.LOG[member]).write_bytes(b"".join(b'{"n":%d}\n' % n for n in range(lines)))

    def right_volume(self, member):
        self.log(member, 7)
        self.w.sick.pop(member, None)

    def older(self, member):
        self.log(member, 7)
        with patch.object(log_reconcile, "time", NS(monotonic=iter(range(100, 10 ** 6, 5)).__next__)):
            self.go(3 * told.STEP)
        self.assertEqual(log_reconcile.last_line(self.w.owners[member])[0], self.w.c.catalog_status("/status", {"kind": "log-end", "member": member})["log_end"][0])
        self.log(member, 6)
        self.w.sick[member] = "the Ledger has more"

    def test_an_older_volume(self):
        """own.py right_back. The first mail names it, before anybody has tried and shut the other four; when the right one is back the mail does not say it any more."""
        for member in log_reconcile.ROUTE:
            for tried in (False, True):
                with self.subTest(member, tried=tried):
                    self.older(member)
                    self.w.deploy(member)
                    if tried:
                        self.assertEqual((self.gives(), sum(o.front.opened for o in self.w.owners.values())), (word(Refused(log_reconcile.OLDER)), 4))
                    read = self.walk()
                    self.assertEqual(read, [advice.OLDER % {"who": member}])

    def pair(self, *names):
        """These volumes are of one earlier moment, and agree with each other."""
        for member in names:
            self.log(member, 7)
        with patch.object(log_reconcile, "time", NS(monotonic=iter(range(100, 10 ** 6, 5)).__next__)):
            self.go(3 * told.STEP)
        for member in names:
            self.log(member, 6)

    def lists(self):
        """The ordinary command: refused, and it prints what is missing."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaisesRegex(Refused, word(Refused(log_reconcile.OLDER))):
            repair_cli.operator_command(NS(call=lambda path, body: five_owners.wire(self.w.c.catalog_status, path, body)), "reopen")
        return next(json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{"))

    def test_older_volumes_and_the_right_ones_come_back(self):
        """Items 43, 44 and 56. One, two and three at once, with the Ledger and without: no reopening opens them, however often it is given and whether the others are open; what is missing is said; the right ones open."""
        for names in (("ledger", "legal"), ("ledger", "finance", "legal"), ("finance", "legal"), ("finance", "legal", "compliance"), ("ledger",), ("seo",)):
            for all_shut in (False, True):
                with self.subTest(names, all_shut=all_shut):
                    self.pair(*names)
                    known = condition.log_ends(self.w.c.root)
                    self.w.deploy(*(MEMBERS if all_shut else names))
                    for _ in range(2):
                        shown = self.lists()
                        self.assertEqual([(v["member"], v["missing_at_least"], v["lines_seen"]) for v in shown["volumes"]], [(m, 1, 7) for m in MEMBERS if m in names])
                        self.assertEqual((condition.log_ends(self.w.c.root), [self.w.owners[m].front.opened for m in names]), (known, [False] * len(names)))
                    mails = [x for x in self.troubles() if x["error"] == "OLDER VOLUME"]
                    self.assertEqual(len(mails), len(names))
                    self.assertIn("at least 1 lines of its log", mails[0]["lines"][0])
                    self.assertEqual(self.walk(), [advice.OLDER % {"who": ", ".join(m for m in MEMBERS if m in names)}])

    def test_how_much_is_missing_is_never_nothing(self):
        """Fault 3: a log that went another way has as many lines as were seen, or more. How many of them are the same nobody can say."""
        self.pair("legal")
        (self.w.owners["legal"].source / log_reconcile.LOG["legal"]).write_bytes(b'{"n":"another"}\n' * 9)
        self.w.deploy("legal")
        self.assertEqual(self.lists()["volumes"][0]["missing_at_least"], "unknown")
        self.assertIn("how many lines is unknown", next(x for x in self.troubles() if x["error"] == "OLDER VOLUME")["lines"][0])
        self.walk()

    def troubles(self):
        self.go(told.STEP)
        return self.w.observer.schedule.troubles(self.now)

    def test_the_store_is_not_there(self):
        self.w.deploy("legal")
        (self.w.owners["legal"].source / "legal.lock").unlink()
        self.assertEqual(self.gives(), "ORIGINAL_STORE_MISSING_RESTORE_REQUIRED")
        self.walk("The store of legal is not on its volume")

    def test_mails_of_two_and_three_advices(self):
        """Item 46: a backup that broke off, alone and beside a service in doubt or one that is away."""
        for action in ("close", "seal", "restart", "upload"):
            for beside in (None, "in doubt", "away"):
                with self.subTest(action, beside=beside):
                    self.w.sick.clear()
                    self.begin(due_in=0)
                    shut.a_backup_fails_at(action, "finance")(self.w)
                    if beside == "in doubt":
                        self.w.owners["seo"].fenced = True
                    elif beside:
                        self.w.sick["seo"] = "away"
                    read = self.walk(*(["repair end-backup cold-"] if action != "close" else []), only_open=True)
                    self.assertTrue(any(", then repair reopen" in t for t in read), read)

    def test_what_a_reopening_would_be_refused_for_now(self):
        """The reason of the last try is gone, and there is another one: the mail names that, and not the command that would be refused."""
        self.w.sick["legal"] = "a list"
        self.w.deploy("legal")
        self.gives()
        self.w.sick.clear()
        self.w.deploy("legal")
        with patch.object(self.w.owners["finance"].application, "says", lambda: {"bad": True}):
            self.assertIn("deploy finance again", self.mail())
        self.walk()

    def test_a_reason_is_of_the_boot_that_said_it(self):
        would_not = word(Refused(log_reconcile.AGAIN))
        state = {"legal": {"boot": "b", "phase": "OPEN", "names_a_list": False}}
        self.assertEqual([coordinator_rearm.stands("legal", *x, state) for x in ((would_not, "a"), ("X", "a"), ("X", "b"))], [True, False, True])
        self.assertFalse(coordinator_rearm.stands("legal", would_not, "a", {"legal": {**state["legal"], "names_a_list": True}}))
        self.assertTrue(coordinator_rearm.stands("legal", would_not, "a", {}))
        look, said = self.look, {"member": "legal", "reason": would_not}
        look.states, self.w.c.asked, self.w.c.asked_at = state, {"legal": "b"}, 100
        for known, wants in ((None, True), ({"at": 99, "boot": "b", "again": None}, True), ({"at": 101, "boot": "a", "again": None}, True), ({"at": 101, "boot": "b", "again": None}, False), ({"at": 101, "boot": "b", "again": {"word": "x"}}, True)):
            look.condition.known, look.condition.good = {"legal": known} if known else {}, {"legal": 1}
            self.assertEqual((look.still(said), "legal" in look.condition.good), (wants, bool(known) and known["at"] > 100 and known["boot"] == "b"), known)
        look.states = {m: {"boot": "b"} for m in ("legal", "finance")}
        for asked, member, wants in (({"legal": "a", "finance": "b"}, "finance,legal", True), ({"legal": "a", "finance": "a"}, "finance,legal", False), ({"legal": "b", "finance": "b"}, None, True), ({"legal": "a", "finance": "b"}, None, False)):
            self.w.c.asked = asked
            self.assertEqual(look.still({"member": member, "reason": "X"}), wants)

    def test_only_a_service_that_is_not_open_is_asked_for_its_log(self):
        condition.save(self.w.c.root / condition.LOG_ENDS, {m: [5, "a" * 64, 1, 1] for m in MEMBERS})
        asked = []
        c = NS(root=self.w.c.root, clients={m: NS(call=lambda p, b, m=m: asked.append(m) or {"compared": {"reaches": False}}) for m in MEMBERS})
        rows, silent, _ = older_volumes.lacking(c, {m: {"phase": "CLOSED" if m == "seo" else "OPEN"} for m in MEMBERS})
        self.assertEqual(silent, [])
        self.assertEqual((asked, [(v["member"], v["lines_here"], v["missing_at_least"]) for v in rows]), (["seo"], [("seo", 0, 1)]))

    def test_a_log_that_cannot_be_read_now_is_not_older(self):
        """Round 16, item 1. One read that fails says nothing of the volume: it is asked again for a moment. If it goes on, the word is that it could not be compared, nobody is shut for it, and nothing is said of a backup."""
        self.pair("legal")
        self.right_volume("legal")
        known, real, left = condition.log_ends(self.w.c.root), open, [1]

        def flaky(path, *a, **k):
            if left[0] and str(path).endswith(log_reconcile.LOG["legal"]):
                left[0] -= 1
                raise OSError(24, "Too many open files")
            return real(path, *a, **k)
        self.w.deploy("legal")
        clock = NS(monotonic=iter(range(10 ** 6)).__next__, sleep=lambda s: None, strftime=None)
        with patch.object(log_reconcile, "open", flaky, create=True), patch.object(older_volumes, "time", clock), patch.object(owner_wire, "time", clock):
            left[0] = 10 ** 6
            self.assertEqual(self.gives(), word(Refused(older_volumes.SILENT)))
            self.assertEqual((self.w.owners["ledger"].front.opened, condition.log_ends(self.w.c.root), log_reconcile.reaches(self.w.owners["legal"], known["legal"])), (True, known, None))
            with self.assertRaisesRegex(Refused, log_reconcile.UNREAD_NOW):
                self.compares("legal", known)
            left[0] = 1
            self.assertIs(self.compares("legal", known), False)
            left[0] = 1
            self.assertEqual(self.gives(), "OPENED")
        memory, bad = self.w.c.root / condition.LOG_ENDS, [2]  # the two copies of what was seen: the same

        def read(path):
            if bad[0]:
                bad[0] -= 1
                raise OSError(24, "Too many open files")
            return json.loads(path.read_bytes())
        self.assertEqual(twice.copies(memory.parent, (memory.name,), lambda v: True, read), {memory.name: json.loads(memory.read_bytes())})

    def compares(self, member, known):
        o = self.w.owners[member]
        return log_reconcile.older(NS(member=member, boot="b", root=o.root, source=o.source, journal=NS(doc={}), ask_coordinator=lambda q: {"log_end": known[member][:2]}))

    def test_the_marks_of_the_ledger(self):
        """What agree() says of one service, by how many lines it has where the Ledger vouches for nine. A log without any line is as old as can be (round 16, item 20); one that never wrote, and of which the Ledger knows nothing, is sound. SEO that lacks
        one line and would not settle it is older, not cut off (item 19, O9)."""
        for member in ("legal", "seo"):
            for lines, vouched, wants in ((9, 9, ()), (7, 9, ("older", 2)), (0, 9, ("older", 9)), (0, 0, ()), (0, 1, ("older", 1) if member == "seo" else ("behind",)), (8, 9, ("older", 1) if member == "seo" else ("behind",)), (10, 9, ("ahead",))):
                tips = {m: {"tip": [9, "x"], "settles": False} for m in MEMBERS} | {member: {"tip": [lines, "x" if lines else ""], "settles": False}}
                marks = {m: [9, "x"] for m in MEMBERS if m not in ("ledger", member)} | ({member: [vouched, "x"]} if vouched else {})
                c = NS(clients={m: NS(call=lambda p, b, m=m: {"anchors": marks} if m == "ledger" else tips[m]) for m in MEMBERS})
                got = older_volumes.agree(c, {m: {"phase": "READY_CLOSED"} for m in MEMBERS})
                self.assertEqual({k: v for k, v in got.items() if v}, {wants[0]: [(member, wants[1])] if len(wants) > 1 else [member]} if wants else {}, (member, lines, vouched))

    def test_no_answer_is_no_good_one(self):
        """Item 53. A volume that could not be compared opens nothing, by itself or by a person, whatever the answer is that is none; it is named, and what was seen stays."""
        real = Service.call
        for answer in (Refused("control outcome unavailable"), {}, {"compared": {}}, {"compared": {"reaches": "no"}}):
            for who in (("legal",), ("ledger", "legal")):
                with self.subTest(str(answer), who=who):
                    self.pair("ledger", "legal")
                    known = condition.log_ends(self.w.c.root)

                    def call(o, path, body, who=who, answer=answer):
                        if o.member in who and body.get("inspect") == "log":
                            if isinstance(answer, Exception):
                                raise answer
                            return answer
                        return real(o, path, body)
                    self.w.deploy()
                    with patch.object(Service, "call", call), patch.object(older_volumes, "again", lambda ask, seconds: ask()):
                        for _ in range(2):
                            self.assertEqual(self.gives(), word(Refused(log_reconcile.OLDER if who == ("legal",) else older_volumes.SILENT)))
                        self.assertEqual([o.front.opened for o in self.w.owners.values()], [False] * 5)
                        said = [self.mail() for _ in range(4)][-1]
                        self.assertEqual(said, "deploy ledger and legal again, then repair reopen" if "ledger" in who else advice.OLDER % {"who": "ledger"})  # what is known to be older comes first
                    self.assertEqual(condition.log_ends(self.w.c.root), known)
                    for member in ("ledger", "legal"):
                        self.right_volume(member)
                    self.w.deploy()
                    self.walk()

    def test_a_service_that_is_ahead_is_not_the_one(self):
        """Items 54 and 55. The Ledger lacks what SEO holds, and the coordinator has never seen either (a new volume of its own). It is known before anybody is started, and the Ledger is named."""
        started, real = [], Service.start
        with patch.object(Service, "start", lambda o, initial=False: started.append(o.member) or real(o, initial)):
            for sick, who, words in (("the Ledger has less", "ledger", log_reconcile.OLDER), ("says nothing", "seo", older_volumes.SILENT)):
                with self.subTest(sick):
                    self.w.sick["seo"] = sick
                    self.w.deploy("ledger")
                    started.clear()
                    self.assertEqual((self.gives(), started, self.w.c.why_shut["member"]), (word(Refused(words)), [], who))
                    if who == "ledger":
                        self.assertEqual(self.mail(), advice.OLDER % {"who": "ledger"})
                    self.w.sick.clear()
                    self.w.deploy("ledger")
                    self.walk()

    def test_the_memory_only_goes_on(self):
        root = self.w.c.root
        condition.save(root / condition.LOG_ENDS, {"legal": [50, "a" * 64, 5, 1]})
        for end, behind in (([40, "b" * 64, 4], ["legal"]), ([50, "b" * 64, 5], ["legal"]), ([50, "a" * 64, 5], []), ([60, "b" * 64, 6], [])):
            self.assertEqual(condition.remember(root, {"legal": {"phase": "OPEN", "log_end": end}}, 9), behind)
            self.assertEqual(condition.log_ends(root)["legal"][0], 60 if end[0] == 60 else 50)
        (n,) = self.look.remembers({"legal": {"phase": "OPEN", "log_end": [40, "b" * 64, 4]}}, 9)
        self.assertEqual(n["word"], "IT_IS_OPEN_ON_AN_OLDER_VOLUME")
        schedule_state.notices([n])

    def test_one_copy_of_the_memory_is_bad(self):
        """Item 58, 2. The other one is used and says that a volume is older; the bad one is written anew when all are open and hold what was seen. One line and one mail. Both bad: all stay shut."""
        clock = NS(monotonic=iter(range(10 ** 9, 2 * 10 ** 9, 5)).__next__)
        for name, other in ((condition.LOG_ENDS, condition.SECOND), (condition.SECOND, condition.LOG_ENDS)):
            with self.subTest(name):
                self.log("legal", 7)
                with patch.object(log_reconcile, "time", clock):
                    self.go(3 * told.STEP)
                self.log("legal", 6)
                root = self.w.c.root
                known = condition.log_ends(root)
                (root / name).write_bytes(b"")
                self.w.deploy("legal")
                with patch.object(self_open, "say") as said:
                    self.assertEqual(self.mail(), advice.OLDER % {"who": "legal"})
                    copies = [x for x in self.troubles() if x["error"] == "A COPY IS BAD"]
                    self.go(5 * told.STEP)
                self.assertEqual([k.kwargs["file"] for k in said.call_args_list], [name])
                self.assertEqual([(x["once"], x["bad"], x["lines"][-1]) for x in copies], [(True, False, advice.IF_IT_COMES_AGAIN)])
                self.assertEqual((condition.log_ends(root), (root / name).read_bytes()), (known, b""))  # legal is shut: nothing is written over
                self.walk()
                with patch.object(log_reconcile, "time", clock):
                    self.go(3 * told.STEP)
                self.assertEqual((root / name).read_bytes(), (root / other).read_bytes())
                self.go(self_open.HOUR + told.STEP)
                self.assertEqual([x for x in self.troubles() if x["error"] == "A COPY IS BAD"], [])
        self.w.deploy("legal")
        for name in (condition.LOG_ENDS, condition.SECOND):
            (root / name).write_bytes(b"{")
        self.assertEqual([self.gives() for _ in range(2)], [word(Refused(older_volumes.UNREADABLE))] * 2)
        self.assertIn("contact the coordinator of this project", [self.mail() for _ in range(4)][-1])
        with self.assertRaises(Refused):  # and no service hears that it was never seen
            self.w.c.catalog_status("/status", {"kind": "log-end", "member": "legal"})
        self.assertEqual({(root / n).read_bytes() for n in (condition.LOG_ENDS, condition.SECOND)}, {b"{"})

    def test_both_copies_are_bad_while_all_are_open(self):
        """Item 77. All stay open. One line and one mail; it begins anew only when all five are open, answer, and agree with the Ledger."""
        clock = NS(monotonic=iter(range(10 ** 9, 2 * 10 ** 9, 5)).__next__)
        root, names = self.w.c.root, (condition.LOG_ENDS, condition.SECOND)
        for m in MEMBERS:
            self.log(m, 7)
        with patch.object(log_reconcile, "time", clock), patch.object(self_open, "say") as said:
            self.go(3 * told.STEP)
            known = condition.log_ends(root)
            self.assertEqual(set(known), set(MEMBERS))
            for sick in ("says nothing", "the Ledger has less"):
                for name in names:
                    (root / name).write_bytes(b"{")
                self.w.sick["seo"] = sick
                self.go(3 * told.STEP)
                self.assertEqual(({(root / n).read_bytes() for n in names}, self.w.all_open()), ({b"{"}, True), sick)
            self.w.sick.clear()
            self.w.owners["ledger"].anchorless = True
            self.go(3 * told.STEP)
            self.assertEqual({(root / n).read_bytes() for n in names}, {b"{"})  # the Ledger gives no answer to this question
            self.w.owners["ledger"].anchorless = False
            letter = [x for x in self.troubles() if x["error"] == "BOTH COPIES ARE BAD"]
            self.assertEqual([(x["once"], x["lines"][-1]) for x in letter], [(True, advice.PUT_NO_VOLUME)])
            self.go(3 * told.STEP)
        self.assertEqual({m: x[:3] for m, x in condition.log_ends(root).items()}, {m: x[:3] for m, x in known.items()})
        self.assertEqual([k.kwargs["reason"] for k in said.call_args_list], [condition.BOTH])
        self.go(self_open.HOUR + told.STEP)
        self.assertEqual([x for x in self.troubles() if x["error"] == "BOTH COPIES ARE BAD"], [])

    def test_one_advice_for_a_volume(self):
        """Items 56 f, 72, 73. Whoever is told to reopen reads that the coordinator cannot know of a volume that was put back with its own. Of a volume that IS known to be older the mail has one advice, and it is told no longer than it is so."""
        self.w.deploy("ledger")
        self.mail()
        letter = next(x for x in self.troubles() if x["error"] == "LOCKED")["lines"]
        self.assertIn(advice.PUT_BACK, letter)
        self.walk()
        self.pair("legal")
        self.w.deploy("legal")
        self.mail()
        letters = {x["error"]: x["lines"] for x in self.troubles()}
        self.assertNotIn(advice.PUT_BACK, letters["LOCKED"])
        self.assertIn("OLDER VOLUME", letters)
        self.right_volume("legal")
        self.w.deploy("legal")
        with patch.object(self_open, "marked", lambda root: True):  # another trouble hides whether it is older: the old word is not kept
            self.assertNotIn("OLDER VOLUME", [x["error"] for x in self.troubles()])

    def test_an_older_volume_before_the_first_backup(self):
        """Item 58, 1. There is nothing to recover from, and nobody is sent there."""
        self.pair("legal")
        self.backed = None
        self.w.deploy("legal")
        self.assertEqual((self.mail(), self.lists()["what_to_do"]), (advice.NO_BACKUP_YET % {"who": "legal"},) * 2)
        self.assertFalse(self.w.owners["legal"].front.opened)
        c = NS(root=self.w.c.root, doc={**self.w.c.doc, "last_success": None})
        self.assertEqual(older_volumes.way_lost(c, "legal"), advice.NO_BACKUP_YET % {"who": "legal"})
        (c.root / "recovery-service-result.json").write_bytes(b"{}")  # it was recovered, so there is a complete backup
        self.assertEqual((older_volumes.way_out(c, "legal"), older_volumes.way_lost(c, "legal")), (advice.OLDER % {"who": "legal"}, advice.MEMORY_GONE))

    def test_the_memory_goes_on_while_a_backup_copies(self):
        """Item 33."""
        self.log("legal", 7)
        with patch.object(log_reconcile, "time", NS(monotonic=iter(range(100, 10 ** 6, 5)).__next__)), patch.object(self.look, "busy", lambda: True):
            for under, wants in (("BACKUP_HAS_ALL_SHUT", False), ("BACKUP_COPIES", True)):
                with patch("self_open.work", lambda c, under=under: (under, 900)):
                    for _ in range(3):
                        self.look.look()
                self.assertEqual("legal" in condition.log_ends(self.w.c.root), wants)

    def test_no_command_is_advised_plainly_while_something_runs(self):
        """Item 45: the daily mail of a standing trouble falls into a reopening."""
        lines = ["what to do: repair reopen"]
        for way, wants in ((None, False), ({"word": "REOPENING", "limit": 900}, True)):
            said = self.w.observer.schedule.careful(lines, way, None)
            self.assertEqual(("NOT NOW" in said[0], len(said)), (wants, 2 if wants else 1))

    def test_the_volumes_are_not_of_the_last_reopening(self):
        """Item 44: the whole volumes, with their control files, of two and of three services."""
        for names in (("finance", "legal"), ("finance", "legal", "seo")):
            with self.subTest(names), tempfile.TemporaryDirectory() as d:
                for m in names:
                    shutil.copytree(self.w.base / m, Path(d) / "old" / m)
                self.w.deploy("compliance")
                self.assertEqual(self.gives(), "OPENED")
                for m in names:
                    shutil.copytree(self.w.base / m, Path(d) / "new" / m)

                def back(which, names=names, d=d):
                    for m in names:
                        self.w.owners[m].journal.close()
                        self.w.owners[m].release_guard()
                        shutil.rmtree(self.w.base / m)
                        shutil.copytree(Path(d) / which / m, self.w.base / m)
                        self.w.owners[m] = five_owners.Owner(self.w, m)
                back("old")
                self.gives()
                self.assertEqual(self.mail(), advice.VOLUMES % {"who": ",".join(names)})
                back("new")
                self.assertEqual(self.walk()[-1], "repair reopen")

    def test_nobody_says_how_far_it_had_come(self):
        self.w.sick["legal"], self.w.set["legal"] = "a list", {"RECONCILE_MODE": NAME}
        self.w.deploy("legal")
        with patch.object(log_reconcile, "again", side_effect=Refused("control outcome unavailable")):
            self.gives()
            self.assertIn("legal", self.w.sick)  # nothing was declared void
            self.assertIn("Nothing was declared void", self.mail())
        self.walk()

    def test_a_silence_that_ends(self):
        c = self.w.c
        with patch("self_open.work", lambda c: ("REOPENING", 900)), patch.object(self.look, "busy", lambda: True), patch.object(c.silences, "told", lambda: "legal"):
            c.front.close()
            self.assertEqual(self.mail(), advice.HEARD)  # he waits, and gives no command
        self.walk()


for name in [n for n in dir(told.Sitting) if n.startswith("test_")]:
    setattr(Walks, name, Walks.__dict__.get(name))


if __name__ == "__main__":
    unittest.main()
