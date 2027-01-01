"""The table in INTERFACE.md ("who is told what"): as long as something is not right a person is told at least once a day, and told means that the provider took the mail.

Red teams 30 and 31 found a silence in the alerts twice. So every state in which something is not right lasts seven days here, once with a provider that
answers and once with one that is away for the first day. The coordinator's looks, the observer, the rule and the outbox are the real ones; the clock and the provider are ours."""
import contextlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import _runtime_path  # noqa: F401
import admin_entrypoint
import advice
import b2_catalog
import five_owners
import last_good
import packaged_restore
import recovery_operator
import recovery_service
import schedule_state
import owner
import owner_wire
import self_open
import supervisor_log
import telling
import test_every_shut_state as walk
import under_way
from capacity_policy import member as limits
from cold_alerts import Alerts
from five_owners import RUN
from owner_wire import MEMBERS, Refused, canonical
from resend_receipts import ResendTransportProfile

DAY, STEP = 86400, 900
FINE = {"action": "state", "run": RUN, "kind": "fine", "word": "FINE", "member": None, "command": None, "open": True, "opened": None, "notices": [], "refusal": None}


class Sitting(walk.Everything):
    """A business whose clock we turn. Its next due is two hours away."""

    def setUp(self):
        super().setUp()
        self.nights = []  # the mails BACKUP DONE (item 101), one for each address and good backup. ``mails`` are all others: that something is not right, or was
        self.now, self.mails, self.away, self.answer = 1_900_000_000 // DAY * DAY + 40_000, [], False, "accepted"
        clock = NS(time=lambda: self.now, monotonic=time.monotonic, sleep=lambda s: None)
        self.enterContext(patch("coordinator.time", NS(time=time.time, monotonic=lambda: time.monotonic() * 50, sleep=lambda s: time.sleep(s / 50))))  # who does not answer is waited for in quick time
        for module in ("observer_control", "scheduled_trigger", "could_book"):
            self.enterContext(patch(module + ".time", clock))

    def begin(self, due_in=7200, rule=False):
        if due_in > 2 * DAY and not rule:  # a test that wants weeks without a due: the rule about a due that is too far ahead is not its matter
            for module in ("could_book", "observer_control"):
                self.enterContext(patch(module + ".AHEAD", 10 ** 8))
        w = self.world(first_due=self.now + due_in)
        w.b2, self.w = {}, w
        self.start()
        self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
        self.mails.clear()
        return w

    def start(self):
        """The observer program starts: nothing but its volume is left from before."""
        self.alerts = Alerts(self.w.observer, self.w.base / "outbox", ResendTransportProfile("zbm-backup-alert", "1", "backup@zbestmedia.com"), self.send)
        self.addCleanup(self.alerts.teller.close)
        for db in (self.alerts.teller.outbox.db, self.w.observer.schedule.db):
            db.execute("PRAGMA synchronous=OFF")  # a test of the rule, not of the disk

    def send(self, request, now):
        body, answer = json.loads(request.body), "uncertain" if self.away else self.answer
        (self.nights if body["subject"] == "ZBM backup: BACKUP DONE" else self.mails).append(NS(at=self.now, to=body["to"][0], subject=body["subject"], text=body["text"], key=request.idempotency_key, answer=answer))
        return {"outcome": answer, "provider_message_id": "id-%d" % (len(self.mails) + len(self.nights))}

    def tick(self, n=12):
        for _ in range(n):
            if self.alerts.tick(datetime.fromtimestamp(self.now, timezone.utc)) is None:
                break

    def go(self, seconds, coordinator=True, trigger=False, each=None):
        end, step = self.now + seconds, min(STEP, seconds)
        while self.now < end:
            before = self.now
            self.now += step
            if each:
                each()
            if coordinator:
                self.look.look()
            due = self.due()
            if trigger and before < due <= self.now:
                self.w.due()
            self.tick()

    def due(self):
        with self.w.observer.store() as s:
            s.observe(self.now)
            return s.monitoring()["expected_due"]

    def taken(self, *words, to=telling.ADDRESSES[0]):
        return [m for m in (self.nights if words[:1] == ("BACKUP DONE",) else self.mails) if m.answer == "accepted" and m.to == to and all(x in m.subject + m.text for x in words)]


def killed(s):
    s.w.deploy("ledger")


def a_reopening_breaks(s):
    walk.killed(s.w)
    walk.a_reopening_breaks(s.w)


def too_often(s):
    walk.cleanly_stopped(s.w)
    walk.it_opened_by_itself_too_often(s.w)


def a_failed_backup(s):
    s.w.b2 = None
    s.w.due()


def a_failed_backup_and_a_shut_service(s):
    a_failed_backup(s)
    s.w.deploy("seo")


def nobody_answers(s, name="finance"):
    s.w.c.clients[name] = NS(call=lambda *a: (_ for _ in ()).throw(Refused("control outcome unavailable")))


def restarts_without_end(s):
    s.each = lambda: s.w.deploy("seo", clean=False) or setattr(s.look, "seen", None)
    s.strange = patch.object(self_open, "ask_all", lambda *a: None)
    s.strange.start()


FULL = {m: {"manifest": {"files": dict.fromkeys(range(32))}, "repository_files": {"x": {"bytes": limits(m)["repository"]}}} for m in MEMBERS}  # the largest that each service may have


def runs(s, phase, seals=None):
    """A backup is under way and has come that far."""
    s.w.c.scheduled_worker, s.w.c.doc = NS(is_alive=lambda: True), dict(s.w.c.doc, phase=phase, seals=seals or {})


def busy_and_shut(s):
    s.w.c.front.close()
    runs(s, "SEALING")


def a_backup_that_hangs(s):
    runs(s, "UPLOADING", FULL)
    s.w.c.observer.call("/submit", {"action": "started", "due": s.due(), "run": s.w.c.doc["run"]})


def archive_full(s):
    s.w.c.observer.call("/submit", {"action": "archive-full", "member": "legal", "identity": "1" * 64})


def recovery_locked(s):
    s.w.c.observer.call("/submit", {"action": "recovery-locked", "run": RUN, "identity": "1" * 64})


def the_locator_is_lost(s):
    s.w.due()
    (s.w.c.root / "last-good.json").unlink()


# what happens; the words that the mail must have; whether the coordinator still looks; whether the daily trigger comes; how long it may take to be told
TABLE = (
    (killed, ("LOCKED", "ledger stays shut", "OWNER_WAS_NOT_LEFT_IN_ORDER", "what to do: repair reopen"), True, True, 0),
    (a_reopening_breaks, ("LOCKED", "legal stays shut", "NATIVE_CHILD_NOT_READY", "set its RECONCILE_MODE variable to 1"), True, True, 0),
    (too_often, ("LOCKED", "TOO_OFTEN", "what to do: repair reopen"), True, True, 0),
    (a_failed_backup_and_a_shut_service, ("LOCKED", "seo stays shut", "what to do: repair end-backup cold-", ", then repair reopen"), True, True, 0),
    (nobody_answers, ("LOCKED", "finance stays shut", "OWNER_DOES_NOT_ANSWER", "deploy finance again"), True, True, 900),
    (restarts_without_end, ("NOT_SETTLED",), True, True, 900),
    (busy_and_shut, ("NOT_SETTLED", "BACKUP_HAS_ALL_SHUT", "none of the five"), True, True, under_way.shut() + under_way.LATE),
    (a_backup_that_hangs, ("NOT_SETTLED", "BACKUP_COPIES"), True, False, under_way.copies(FULL) + under_way.LATE),
    (killed, ("NOT_HEARD", "Nobody knows"), False, False, 900),
    (a_failed_backup, ("no ", "what to do: repair end-backup cold-", ", then repair reopen"), True, True, 0),
    (lambda s: None, ("MISSING_TRIGGER", "no complete backup for the due of"), True, False, 7200 + 900),
    (a_backup_that_hangs, ("OVERDUE", "has not ended"), True, False, max(7200 + 900, under_way.copies(FULL) + under_way.LATE)),
    (archive_full, ("ARCHIVE_FULL", "legal"), True, False, 0),
    (the_locator_is_lost, ("LOCATOR", "The business is open"), True, False, 0),
)


class TheTable(Sitting):
    def test_every_state_for_seven_days(self):
        for away in (False, True):
            for happens, words, coordinator, trigger, late in TABLE:
                with self.subTest(words[0] + " " + words[1 % len(words)], away=away):
                    self.each, self.strange = None, None
                    w = self.begin(due_in=0 if happens in (a_failed_backup, a_failed_backup_and_a_shut_service, the_locator_is_lost) else 7200)
                    happens(self)
                    began, self.away = self.now, away
                    if away:
                        self.go(DAY, coordinator, trigger, self.each)
                        self.assertEqual(self.taken(), [])
                        began, self.away = max(self.now, began + late), False
                    else:
                        began += late
                    self.go(7 * DAY, coordinator, trigger, self.each)
                    for address in telling.ADDRESSES:
                        times = [m.at for m in self.taken(*words, to=address)]
                        self.assertTrue(times, (address, sorted({m.subject for m in self.mails})))
                        self.assertLessEqual(times[0] - began, 1800 + STEP)  # at once; after an absence at the next try
                        self.assertLessEqual(max(b - a for a, b in zip(times, [*times[1:], self.now])), DAY + STEP)
                        self.assertLessEqual(len(times), 9)  # and no flood
                    self.assertEqual(w.observer.closed, False)
                    if self.strange:
                        self.strange.stop()

    def test_a_recovery_that_is_locked(self):
        self.begin()
        recovery_locked(self)
        self.go(3 * DAY, coordinator=False)
        self.assertGreaterEqual(len(self.taken("a recovery was refused")), 3)

    def test_nothing_is_told_when_all_is_well(self):
        self.begin()
        self.go(5 * DAY, trigger=True)
        self.assertEqual((self.mails, len(self.w.b2)), ([], 25))
        self.assertEqual({a: len({m.text for m in self.nights if m.to == a}) for a in telling.ADDRESSES}, dict.fromkeys(telling.ADDRESSES, len(self.nights) // 2))
        self.assertIn(len(self.nights), (8, 10))

    def test_the_first_quarter_of_an_hour_is_quiet_whoever_starts_first(self):
        self.begin(due_in=30 * DAY)
        self.go(840, coordinator=False)
        self.assertEqual(self.mails, [])
        self.go(1200)
        self.assertEqual(self.mails, [])

    def test_one_failure_does_not_hide_the_next_day(self):
        """R31-NEM-1 and R31-REV-3: thirty days, a failed due that blocks, one mail."""
        self.begin(due_in=0)
        a_failed_backup(self)
        self.go(30 * DAY, trigger=True)
        self.assertEqual(len(self.taken("ZBM backup: BACKUP_FAILED")), 1)
        state = self.taken("ZBM backup: NO_BACKUP_POSSIBLE", "A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS", "The business is open", "what to do: repair end-backup cold-", ", then repair reopen")
        self.assertGreaterEqual(len({m.at // DAY for m in state}), 30)
        self.assertLessEqual(len(self.taken()), 32)  # one a day, not two
        self.assertTrue(all(m.text.count("what to do:") == 1 for m in self.mails))
        self.w.b2 = {}
        self.assertTrue(self.operator(self.w))
        n = len(self.mails)
        self.go(2 * DAY, trigger=True)
        self.assertLessEqual(len(self.mails) - n, 2)
        self.assertEqual(len({r for r, _ in self.w.b2}), 2)

    def test_a_due_that_a_person_ended_is_still_a_day_without_a_backup(self):
        self.begin(due_in=0)
        self.away = True
        a_failed_backup(self)
        self.go(STEP)
        self.assertTrue(self.operator(self.w))
        self.away = False
        self.go(7200)
        self.assertEqual(len(self.taken("BACKUP_FAILED", "last complete backup: none yet")), 1)

    def test_the_day_after_an_ended_one_is_missing_and_not_failed(self):
        self.begin(due_in=0)
        a_failed_backup(self)
        self.assertTrue(self.operator(self.w))
        self.go(DAY + STEP)  # and nobody begins the next one
        self.assertEqual([m.subject.split(": ")[1] for m in self.taken("no complete backup")], ["BACKUP_FAILED", "MISSING_TRIGGER"])
        self.assertEqual(len(self.taken("MISSING_TRIGGER", "None was begun")), 1)

    def test_full_slots_are_no_trouble_any_more_after_a_good_backup(self):
        self.begin()
        archive_full(self)
        self.go(DAY, trigger=True)  # the good backup is in this day
        self.assertEqual(len(self.taken("ARCHIVE_FULL")), 1)
        self.go(3 * DAY, trigger=True)
        self.assertEqual(len(self.taken("ARCHIVE_FULL")), 1)

    def test_an_unended_backup_hides_no_second_outage(self):
        """R31-REV-2: the word was the same, the service another one."""
        self.begin(due_in=0)
        a_failed_backup(self)
        for name in ("seo", "ledger"):
            real = self.w.c.clients[name]
            nobody_answers(self, name)
            self.go(3600)
            self.assertEqual(len(self.taken("LOCKED", name + " stays shut")), 1)
            self.w.c.clients[name] = real
            self.go(2 * DAY, trigger=True)

    def test_four_repairs_in_the_morning_and_a_killed_service_in_the_evening(self):
        """R31-NEM-2 (a)."""
        self.begin(due_in=20 * 3600)
        for _ in range(4):
            a_reopening_breaks(self)
            self.go(600)
        self.assertEqual(len(self.taken("LOCKED")), 1)  # one trouble
        self.w.deploy("legal")
        self.assertEqual(self.w.reopen(), "OPENED")
        self.go(6 * 3600)
        killed(self)
        self.go(STEP)
        self.assertEqual(len(self.taken("ledger stays shut")), 1)

    def test_only_the_same_thing_is_held_back_and_the_last_mail_says_so(self):
        self.begin(due_in=30 * DAY)
        start = self.now
        while self.now < start + 2 * DAY:
            killed(self)
            self.go(600)
            self.assertEqual(self.w.reopen(), "OPENED")
            self.go(600)
        mails = self.taken("ledger stays shut")
        self.assertEqual([m.at - start < DAY for m in mails].count(True), telling.MOST)
        self.assertEqual(["To spare you a flood" in m.text for m in mails[:4]], [False, False, False, True])
        self.assertGreaterEqual(len(mails), 6)
        self.w.deploy("seo")
        self.go(600)
        self.assertEqual(len(self.taken("seo stays shut")), 1)

    def test_openings_by_itself_are_told_once_a_day(self):
        """R31-NEM-6."""
        self.begin(due_in=30 * DAY)
        self.now = self.now // DAY * DAY + 1000

        def restarts():
            self.w.deploy("seo", clean=True)
            for _ in range(2):
                self.look.look()
            self.w.c.repair_worker.join()
        for _ in range(12):
            restarts()
            self.go(5000)
        self.go(2 * DAY)
        told = self.taken("OPENED_BY_ITSELF")
        self.assertEqual((len(told), "opened again by themselves, 12 times" in told[0].text), (1, True))


class TheMail(Sitting):
    def test_the_same_key_until_there_is_a_yes(self):
        self.begin(due_in=30 * DAY)
        killed(self)
        self.away = True
        self.go(22 * 3600)
        first = [m for m in self.mails if m.to == telling.ADDRESSES[0]]
        self.assertEqual(len({m.key for m in first}), 1)
        self.assertLess(len(first), 60)
        self.go(3 * 3600)  # the provider forgets a key after a day: then a new mail, not silence
        self.assertEqual(len({m.key for m in self.mails if m.to == telling.ADDRESSES[0]}), 2)
        self.away = False
        self.go(3600)
        self.assertEqual(len(self.taken("ledger")), 1)

    def test_a_cut_in_the_middle_of_a_send_gives_no_second_mail(self):
        self.begin(due_in=30 * DAY)
        killed(self)
        self.look.look()

        class Cut(BaseException):
            pass
        real, sent = self.send, []

        def cut(request, now):
            sent.append(request.idempotency_key)
            raise Cut
        self.alerts.teller.send = cut
        with contextlib.suppress(Cut):
            self.tick()
        self.alerts.teller.close()
        self.start()
        self.assertEqual(self.alerts.teller.send, real)
        self.go(120)
        self.assertEqual({m.key for m in self.taken("ledger")}, set(sent))

    def test_the_two_addresses_count_separately(self):
        self.begin(due_in=30 * DAY)
        killed(self)
        real = self.alerts.teller.send
        self.alerts.teller.send = lambda r, now: real(r, now) if telling.ADDRESSES[1].encode() in r.body else {"outcome": "failed"}
        self.go(3600)
        self.assertEqual(len(self.taken("ledger", to=telling.ADDRESSES[1])), 1)
        self.alerts.teller.send = real
        self.go(3600)
        self.assertEqual([len(self.taken("ledger", to=a)) for a in telling.ADDRESSES], [1, 1])

    def test_a_clock_that_steps_silences_nothing(self):
        for step in (-20 * DAY, 20 * DAY):
            self.begin(due_in=60 * DAY)
            killed(self)
            self.go(STEP)
            self.assertEqual(len(self.taken("ledger")), 1)
            self.now += step
            self.go(2 * DAY)
            self.assertGreaterEqual(len(self.taken("ledger")), 3)

    def test_a_clock_that_was_wrong_moves_no_due(self):
        """The observer's clock stands some days off for a while. Afterwards every day has its backup, and a day without one is told."""
        for days in (1, 3, 20, -3):
            for comes in (True, False):  # does the daily trigger come afterwards?
                with self.subTest(days=days, comes=comes):
                    self.begin()
                    self.go(DAY, trigger=True)  # one good backup
                    right, due = self.now, self.due()
                    self.now += days * DAY + 3000
                    self.go(3 * STEP if days > 0 else STEP)  # too far back for longer: test_too_far_back_is_loud
                    self.now = right
                    self.assertEqual(self.due(), due)
                    self.mails.clear()
                    runs = []
                    for _ in range(3):
                        before = self.w.observer.schedule.current()["run"]
                        self.go(DAY, trigger=comes)
                        runs.append(self.w.observer.schedule.current()["run"] != before)
                    self.assertEqual(runs, [comes] * 3)
                    self.assertEqual(len(self.taken("no complete backup for the due of")), 0 if comes else 3)

    def test_too_far_back_is_loud(self):
        """Half an hour or more: nobody can tell it from a clock that was ahead before. One mail too many, never a day too few."""
        self.begin()
        self.go(DAY, trigger=True)
        right = self.now
        self.now -= 3 * DAY
        self.go(4 * STEP)
        self.now = right
        self.mails.clear()
        self.go(3 * DAY, trigger=True)
        self.assertEqual(len(self.w.b2), 20)
        self.assertLessEqual(len(self.taken("no complete backup for the due of")), 1)

    def test_over_is_over(self):
        self.begin(due_in=30 * DAY)
        self.away = True
        killed(self)
        self.go(3600)
        self.assertEqual(self.w.reopen(), "OPENED")
        self.away = False
        self.go(DAY)
        self.assertEqual(self.taken(), [])

    def test_the_outbox_is_bounded(self):
        self.begin(due_in=0)
        a_failed_backup(self)
        self.go(200 * DAY // 4, trigger=True)
        self.assertLess(len(self.alerts.teller.outbox.rows()), 12)


class TheReport(Sitting):
    def standing(self):
        with self.w.observer.store() as s:
            return s.meta("state")

    def test_an_old_late_or_repeated_one_changes_nothing(self):
        self.begin()
        call = self.w.c.observer.call
        first = call("/submit", {"action": "state-begin"})["start"]
        shut = {**FINE, "kind": "shut", "word": "TOO_OFTEN", "open": False}
        self.assertEqual(call("/submit", {**shut, "start": first, "count": 5}), {"heard": True})
        for old in ({**FINE, "start": first, "count": 5}, {**FINE, "start": first, "count": 4}, {**FINE, "start": first - 1, "count": 99}, {**FINE, "start": first + 1, "count": 9}):
            self.assertEqual((call("/submit", old), self.standing()["trouble"]["word"]), ({"heard": False}, "TOO_OFTEN"))
        second = call("/submit", {"action": "state-begin"})["start"]  # the coordinator restarts, perhaps with an older clock
        self.now -= 5000
        self.assertEqual(call("/submit", {**FINE, "start": first, "count": 6}), {"heard": False})
        self.assertEqual((call("/submit", {**FINE, "start": second, "count": 1}), self.standing()["trouble"]), ({"heard": True}, None))
        call("/submit", {"action": "state-begin"})  # an old packet of a start comes once more: the next look asks for a new number
        self.look.look()
        self.now += 61
        self.look.look()
        self.assertEqual(self.standing()["heard"], self.now)

    def test_it_clears_no_due_and_ends_nothing_that_is_on_the_way(self):
        self.begin(due_in=0)
        a_failed_backup(self)
        call = self.w.c.observer.call
        before = call("/status", {"kind": "monitor_status"})
        start = call("/submit", {"action": "state-begin"})["start"]
        call("/submit", {**FINE, "start": start, "count": 1})
        self.assertEqual(call("/status", {"kind": "monitor_status"}), before)
        call("/submit", {**FINE, "kind": "shut", "word": "TOO_OFTEN", "start": start, "count": 2})
        call("/submit", {**FINE, "kind": "way", "word": "BUSY", "start": start, "count": 3})
        self.assertEqual(self.standing()["trouble"]["word"], "TOO_OFTEN")

    def test_its_shape(self):
        self.begin()
        call = self.w.c.observer.call
        for wrong in ({"kind": "good"}, {"open": 1}, {"run": "x"}, {"limit": 10 ** 9}):
            with self.subTest(wrong):
                start = call("/submit", {"action": "state-begin"})["start"]
                self.assertEqual(call("/submit", {**FINE, "start": start, "count": 1, **wrong}), {"heard": True})
                self.assertEqual((self.standing()["way"]["word"], self.standing()["heard"]), ("PROGRAMS_OF_DIFFERENT_VERSIONS", self.now))
        for lost in ({"start": None}, {"count": "1"}):  # nobody knows which report it is
            with self.assertRaises(Refused):
                call("/submit", {**FINE, "start": start, "count": 2, **lost})
        self.assertEqual(call("/submit", {**FINE, "start": start, "count": 2, "more": 1}), {"heard": True})  # what is new is left aside
        self.assertIsNone(self.standing()["way"])

    def test_one_bad_part_costs_only_itself(self):
        """Item 42: a line with a strange letter silenced the whole report, and after a quarter of an hour the mail spoke of other versions. The rest is told at once, and what was not understood is named."""
        shut = {**FINE, "kind": "shut", "word": "TOO_OFTEN", "member": "legal", "command": "deploy legal again", "open": False}
        well, held = {"word": "THE_DAILY_LOOK_FAILS", "member": "coordinator", "what": None, "used": 0, "limit": 0}, {"word": "INVOICES_ARE_HELD", "member": "finance", "what": "fin-inv-1 a,b", "used": 1, "limit": 0}
        said = ("LOCKED", "legal stays shut: TOO_OFTEN", "what to do: deploy legal again")
        for wrong, name, words in (({"notices": [well, held]}, "invoices are held", said), ({"notices": [well, held, 7, {"word": "0"}]}, "invoices are held", said), ({"notices": "x"}, "notices", said), ({"notices": [well] * 40}, "more notices than fit", said),
                                   ({"refusal": {"due": 1}}, "refusal", said), ({"opened": {"day": 1}}, "opened", said), ({"member": "x"}, "member", ("LOCKED", "TOO_OFTEN", "deploy legal again")),
                                   ({"command": "a;b"}, "command", ("LOCKED", "legal stays shut", "What the coordinator advises could not be read here")), ({"word": "a value"}, "word", ("LOCKED", "legal stays shut: ITS_REASON_WAS_NOT_UNDERSTOOD", "deploy legal again"))):
            with self.subTest(wrong):
                self.begin(due_in=5 * DAY)
                call = self.w.c.observer.call
                start = call("/submit", {"action": "state-begin"})["start"]
                self.assertEqual(call("/submit", {**shut, "start": start, "count": 1, **wrong}), {"heard": True})
                self.tick()
                self.assertEqual((len(self.taken(*words)), len(self.taken("A PART WAS NOT UNDERSTOOD", "first: " + name, "deploy the observer and the coordinator again"))), (1, 1), [m.text for m in self.mails])
                self.assertEqual(len(self.taken("A LOOK FAILS")), 1 if well in list(wrong.get("notices", ())) else 0)
                self.assertEqual(self.standing()["way"], None)

    def test_every_notice_is_a_mail(self):
        """Round 18, item 13. Each notice that the coordinator can raise, in each of its kinds, is a mail that is really made, with a subject of its own and what is to be done. The observer and its outbox are the real ones."""
        held, digest = "fin-inv-" + "A" * 26 + " acme 1200.00", "a" * 64
        rows = {
            "STORAGE_HALF": ("STORAGE", "no more clients|coordinator", [("bytes", 60, 100)]), "STORAGE_URGENT": ("URGENT STORAGE", "what to do", [("bytes", 90, 100)]), "START_AT_RISK": ("START AT RISK", "what to do", [("bytes", 90, 100)]), "STORAGE_NOT_MEASURED": ("STORAGE", "what to do", [(None, 0, 0)]),
            "WOULD_NOT_START_AGAIN": ("WOULD NOT START AGAIN", "what to do", [(None, 0, 0), ("a" * 16, 1, 0)]), "NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN": ("NOBODY KNOWS", "what to do", [(None, 0, 0)]),
            "NEW_MONEY_IS_HELD": ("NEW MONEY IS", "recovery check|recovery yes|recovery report|BACKUP_RECOVERY_STRIPE_KEY", [(digest, 0, 0), (digest, 2, 0), (digest, 0, 1), (None, 0, 0), (None, 0, 2)]), "NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE": ("NEW MONEY IS HELD", "what to do", [(None, 2, 0)]),
            "BOOKS_AND_STRIPE_DIFFER": ("BOOKS AND STRIPE DIFFER", "what to do", [(None, 1, 0), (None, 1, 1)]), "NOBODY_COMPARES_BOOKS_AND_STRIPE": ("NOBODY COMPARES", "BACKUP_RECOVERY_STRIPE_KEY", [(None, 3, 0)]), "BOOKS_AND_STRIPE_ARE_NOT_COMPARED": ("BOOKS NOT COMPARED", "what to do", [(advice.KEY, 31, 0)]),
            "THE_WATCH_AFTER_THE_RECOVERY_IS_OVER": ("RECOVERY IS OVER", "what to do", [(None, 0, 0)]), "INVOICES_ARE_HELD": ("INVOICES ARE HELD", "what to do", [(held, 1, 0), (held, 1, 1), (held, 1, 2)]), "INVOICES_MAY_BE_FOR_THE_SAME_WORK": ("THE SAME WORK", "recovery release", [(held, 1, 0)]),
            "MONEY_BELONGS_TO_NO_INVOICE": ("PAID TWICE", "what to do", [(held, 1, 0)]), "INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP": ("LOOK AT THESE INVOICES", "recovery report|recovery release", [(held, 1, 0)]),
            "THE_SECOND_LOOK_IS_WAITED_FOR": ("NO PAYMENT PAGES", "recovery settled-undo|recovery check|BACKUP_RECOVERY_STRIPE_KEY", [(None, 0, 0), (advice.OWNERS, 0, 0), (None, 0, 1), (advice.NO_KEY, 0, 1)]), "A_PAYMENT_IS_SETTLED_BY_A_PERSON": ("SETTLED BY YOUR WORD", "recovery settled-undo", [(held, 1, 0)]),
            "CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM": ("CONTACT THESE CLIENTS", "what to do", [(held, 1, 0), (held, 1, 1)]), "WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ": ("WHO WAITS FOR US", "what to do", [(held, 1, 0), (None, 0, 0)]), "PAGES_CAN_STILL_BE_PAID": ("PAGES ARE OPEN", "what to do", [(held, 1, 1_900_000_000)]),
            "A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD": ("A PART WAS NOT UNDERSTOOD", "what to do", [("notices", 1, 0)]), "IT_IS_OPEN_ON_AN_OLDER_VOLUME": ("OLDER VOLUME", "what to do", [(None, 0, 0)]), "A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT": ("OLDER VOLUME", "what to do", [(None, 3, 1_900_000_000)]),
            "NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES": ("BOTH COPIES ARE BAD", "put|volume", [(None, 0, 0)]), "ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ": ("A COPY IS BAD", "again", [(None, 0, 0)]), "ONE_COPY_OF_THE_REPORT_COULD_NOT_BE_READ": ("A COPY IS BAD", "recovery check", [(None, 0, 0)]),
            "THE_DAILY_LOOK_FAILS": ("A LOOK FAILS", "what to do", [(None, 0, 0)]), "APPLICATION_SAYS_ITS_STORE_IS_DAMAGED": ("DAMAGED", "what to do", [(None, 0, 0)]), "APPLICATION_DOES_NOT_ANSWER": ("NO_ANSWER|NO ANSWER", "what to do", [(None, 0, 0)])}
        self.assertEqual(set(rows), set(schedule_state.NOTICES))
        reports, texts = [], {}  # as many in one report as have subjects of their own
        for word, (subject, way, kinds) in rows.items():
            for kind in kinds:
                place = next((x for x in reports if not {re.sub("^URGENT |^START AT RISK", "", subject)} & {re.sub("^URGENT |^START AT RISK", "", rows[w][0]) for w, _ in x}), None)
                place.append((word, kind)) if place is not None else reports.append([(word, kind)])
        for report in reports:
            self.begin(due_in=5 * DAY)
            call = self.w.c.observer.call
            start = call("/submit", {"action": "state-begin"})["start"]
            call("/submit", {**FINE, "start": start, "count": 1, "notices": [{"word": word, "member": "finance", "what": what, "used": used, "limit": limit} for word, (what, used, limit) in report]})
            self.tick(4 * len(report) + 4)
            for word, (what, _, limit) in report:
                subject, way, _ = rows[word]
                with self.subTest(word, what=what, limit=limit):
                    got = [m for m in self.mails if re.search("ZBM backup: (finance: )?(%s)" % subject, m.subject) and re.search(way, m.text)]
                    self.assertEqual(len({m.to for m in got}), len(telling.ADDRESSES), [m.subject for m in self.mails])
                    if what in schedule_state.TO_DO:  # the cause has a way on of its own
                        self.assertIn(schedule_state.TO_DO[what][:60], got[0].text)
                    texts.setdefault(word, set()).add(got[0].text)
        self.assertEqual({w: len(x) for w, x in texts.items()}, {w: len(kinds) for w, (_, _, kinds) in rows.items()})  # each kind says something else
        self.assertLess(len(reports), 12)

    def test_a_log_or_a_memory_that_cannot_be_read(self):
        """Round 17, items 4 and 7. The harmless step comes first, for the disk may only not have answered for a moment; and the same mail says the way that ends if it did not help."""
        for word, command, words in ((schedule_state.NOT_COMPARED, "deploy legal again, then " + advice.REOPEN, ("what to do: deploy legal again, then repair reopen", advice.IF_AGAIN)),
                                     ("WHAT_WAS_SEEN_ON_THE_VOLUMES_CANNOT_BE_READ", advice.MEMORY_GONE, ("what to do: first deploy the coordinator again, then repair reopen", "If it says the same after that: " + advice.MEMORY_GONE, advice.IF_NEITHER))):
            self.assertIn(word, supervisor_log.WORDS)
            self.begin(due_in=5 * DAY)
            call = self.w.c.observer.call
            start = call("/submit", {"action": "state-begin"})["start"]
            self.assertEqual(call("/submit", {**FINE, "kind": "shut", "word": word, "member": "legal", "command": command, "open": False, "start": start, "count": 1}), {"heard": True})
            self.tick()
            self.assertEqual(len(self.taken("LOCKED", *words)), 1, [m.text for m in self.mails])

    def test_a_coordinator_of_another_version(self):
        """R37-REV-3: it reports, so NOT_HEARD never comes; after 15 minutes the mail says what cannot be judged. One from before the limits: its backup is no hanging one."""
        for change, minutes, words in (({"kind": "strange"}, 30, ("NOT_SETTLED", "PROGRAMS_OF_DIFFERENT_VERSIONS", "deploy the observer and the coordinator again, of the same commit")), ({"kind": "way", "word": "BUSY"}, 200, ()), ({"kind": "way", "word": "BUSY"}, 260, ("NOT_SETTLED", "BUSY"))):
            with self.subTest(change, minutes=minutes):
                self.begin(due_in=5 * DAY)
                call = self.w.c.observer.call
                start = call("/submit", {"action": "state-begin"})["start"]
                for n in range(minutes):
                    self.now += 60
                    call("/submit", {**FINE, **change, "start": start, "count": n + 1})
                    self.tick()
                self.assertEqual(sorted({m.subject for m in self.mails}), ["ZBM backup: NOT_SETTLED"] if words else [])
                self.assertTrue(not words or self.taken(*words))


class TheSecondVoice(Sitting):
    """If the observer or the coordinator is gone, backup-trigger ends with a failure every day, and the platform tells that."""

    def trigger(self):
        w, waited = self.w, []

        class Client:
            def __init__(self, *a):
                pass

            def call(self, path, body):
                if w.c is None:
                    raise Refused("control outcome unavailable")
                try:
                    return walk.wire(w.c.catalog_status, path, body)
                finally:
                    worker = getattr(w.c, "scheduled_worker", None)
                    if worker and path == "/submit":
                        worker.join()

        def sleep(seconds):
            waited.append(seconds)
        clock = NS(time=lambda: self.now, monotonic=lambda: sum(waited), sleep=sleep)
        with patch.object(owner_wire, "Client", Client), patch.object(admin_entrypoint, "time", clock), contextlib.redirect_stderr(io.StringIO()):
            try:
                return admin_entrypoint.main({"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": "c" * 64}, ["trigger"]), sum(waited)
            except Refused:
                return 2, sum(waited)

    def days(self, n=3):
        out = []
        for _ in range(n):
            out.append(self.trigger())
            self.now += DAY
        return out

    def test_the_observer_is_gone(self):
        self.begin(due_in=0)
        self.w.c.observer = NS(member="observer", call=lambda *a: (_ for _ in ()).throw(Refused("control outcome unavailable")))
        self.assertEqual(self.days(), [(2, 615)] * 3)

    def test_the_coordinator_is_gone(self):
        self.begin(due_in=0)
        c, self.w.c = self.w.c, None
        self.assertEqual(self.days(), [(2, 615)] * 3)
        self.w.c = c

    def test_a_blocked_due_is_no_success_and_a_repeated_trigger_does_nothing_new(self):
        self.begin(due_in=0)
        self.w.b2 = None
        self.assertEqual(self.trigger(), (0, 0))
        self.go(3 * STEP)
        doc, mails = dict(self.w.c.doc), len(self.mails)
        self.assertEqual([self.trigger() for _ in range(20)], [(3, 0)] * 20)
        self.go(STEP)
        self.assertEqual((self.w.c.doc, len(self.mails)), (doc, mails))

    def test_a_good_day(self):
        self.begin(due_in=0)
        self.assertEqual(self.days(), [(0, 0)] * 3)
        self.assertEqual(len(self.w.b2), 15)


class TheProgram(Sitting):
    def test_a_full_or_broken_database_is_said_every_minute_and_ends_the_program(self):
        w = self.begin()
        out, waited = io.StringIO(), []

        class Stop:
            def set(self):
                pass

            def wait(self, seconds):
                waited.append(seconds)
                return len(waited) > 2000
        alerts = NS(tick=lambda now: (_ for _ in ()).throw(sqlite3.OperationalError("database or disk is full")))
        server = NS(serve_forever=lambda: None, shutdown=lambda: None, server_close=lambda: None)
        control = NS(dispatch=w.observer.dispatch, server=lambda: server, close=lambda: None)
        clock = NS(time=lambda: self.now, monotonic=lambda: float(sum(waited)), sleep=lambda s: None)
        env = {"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": "c" * 64, "BACKUP_FIRST_DUE_UTC_SECONDS": "1900000000"}
        with patch("observer_control.Control", lambda *a, **kw: control), patch("cold_alerts.Alerts", lambda *a: alerts), patch("monitor_sender.Sender.from_environment", lambda env: NS(profile=None)), \
                patch.object(admin_entrypoint, "volume", lambda: w.base), patch.object(admin_entrypoint, "time", clock), patch.object(admin_entrypoint, "threading", NS(Event=Stop, Thread=threading.Thread)), patch.object(admin_entrypoint.signal, "signal", lambda *a: None), \
                patch.object(os, "getuid", lambda: 0), contextlib.redirect_stdout(out), self.assertRaises(sqlite3.OperationalError):
            admin_entrypoint.main(env, ["observer"])
        self.assertLessEqual(sum(waited), 602)
        self.assertEqual(out.getvalue().count("ALERTS_REFUSED_UNEXPECTED"), 11 - 1)


for name in [n for n in dir(walk.Everything) if n.startswith("test_")]:
    setattr(Sitting, name, None)


class WhereItIs(Sitting):
    """Item 101. The place of the last good backup is on all six volumes and in one mail after each good backup, so that a loss of everything leaves it in hand."""

    def pasted(self, mail):
        """What a person copies: the one line, into the request of the recovery."""
        line = next(x for x in mail.text.splitlines() if x.startswith('"selection":'))
        request = '{"kind":"recover",%s,"scope":{"account":"acct_x","mode":"LIVE","accepted":"none"}}' % line
        return recovery_operator.request_from_text(request, recovery_operator.made(json.loads("{%s}" % line)["selection"]["cutoff_utc"]))[0]["selection"]

    def test_five_good_nights(self):
        w, places = self.begin(), []
        for _ in range(5):
            self.go(DAY, trigger=True)
            places.insert(0, last_good.load(w.c.root)["locator"])
        self.assertEqual(len({p["set_id"] for p in places}), 5)
        for root in (w.c.root, *(o.root for o in w.owners.values())):
            self.assertEqual([x["locator"] for x in last_good.three(root)], places[:3], root)
        self.go(DAY // 2)
        for address in telling.ADDRESSES:
            mails = self.taken("BACKUP DONE", to=address)
            sent = [self.pasted(m)["locator"]["set_id"] for m in mails]
            self.assertEqual((len(set(sent)), sent[-5:]), (len(sent), [p["set_id"] for p in reversed(places)]))  # each once
        self.assertEqual(packaged_restore.selection(self.pasted(mails[-1])), places[0])  # as the recovery reads it
        self.assertIn(advice.NO_MAIL_NO_BACKUP, mails[-1].text)
        self.assertRegex(mails[-1].text, "The fullest store: [a-z]+ has used [0-9]+ % of what a backup allows")
        for secret in ("p" * 40, "s" * 31, "k" * 25, five_owners.TOKEN):
            self.assertNotIn(secret, mails[-1].text)

    def test_a_night_without_a_good_one(self):
        w = self.begin()
        self.go(DAY, trigger=True)
        before = [len(self.taken("BACKUP DONE")), last_good.three(w.c.root)]
        self.assertEqual([len(x) for x in (before[1],)], [min(3, before[0])])
        w.b2 = None
        self.go(2 * DAY, trigger=True)
        self.assertEqual([len(self.taken("BACKUP DONE")), last_good.three(w.c.root)], before)

    def test_an_observer_that_does_not_know_it(self):
        """An older image: it refuses the message, the reports go on, and it is asked again every hour, not at each look."""
        w = self.begin()
        real, asked = w.observer.dispatch, []

        def older(path, body):
            if body.get("action") == "last-good":
                asked.append(self.now)
                raise Refused("fixed observer request")
            return real(path, body)
        w.observer.dispatch = older
        self.go(DAY, trigger=True)
        self.assertTrue(1 < len(asked) <= 26, len(asked))
        self.assertEqual((self.taken("BACKUP DONE"), self.taken("requires attention")), ([], []))
        w.observer.dispatch = real
        self.go(2 * 3600)
        self.assertEqual(len(self.taken("BACKUP DONE")), 1)

    def test_what_is_no_place(self):
        """The mail and the volumes hold only what a recovery would take."""
        bad = [{**PLACE, k: v} for k in PLACE for v in ("", None, 5, PLACE[k] + "x")] + [{k: v for k, v in PLACE.items() if k != x} for x in PLACE] + [{**PLACE, "more": 1}, None, []]
        w = self.begin()
        for more in ({"made": None}, {"made": -1}, {"made": "1"}, {"full": []}, {"full": ["x", "bytes", 1, 2]}, {"full": ["legal", "Bytes!", 1, 2]}, {"full": ["legal", "bytes", 1, 0]}, {"due": 1}):
            with self.assertRaises(Refused):
                w.observer.dispatch("/submit", {"action": "last-good", "good": {"made": 1, "locator": PLACE, "full": None, **more}})
        with self.assertRaises(Refused):
            w.observer.dispatch("/submit", {"action": "last-good", "good": {"made": 1, "locator": PLACE, "full": None}, "more": 1})
        for v in (PLACE, *bad):
            try:
                takes = bool(packaged_restore.selection({"locator": v, "cutoff_utc": "2026-12-01T00:00:00Z"}))
            except Exception:  # noqa: BLE001
                takes = False
            self.assertEqual((last_good.locates(v), takes), (v is PLACE,) * 2, v)
            if v is not PLACE:
                with self.assertRaises(Refused):
                    w.observer.dispatch("/submit", {"action": "last-good", "good": {"made": 1, "locator": v, "full": None}})

    def test_an_older_volume_names_its_old_one_again(self):
        """Item 117. The last mail that a person has must be of the newest backup. One that is older than a day when it is named gets no mail; one of now does, and says of when it is."""
        w = self.begin()
        self.go(DAY, trigger=True)
        before = len(self.taken("BACKUP DONE"))
        for n, (age, more) in enumerate(((2 * DAY, 0), (DAY + 60, 0), (3 * 3600, 1))):
            made = int(self.now) - age
            w.observer.dispatch("/submit", {"action": "last-good", "good": {"made": made, "locator": {**PLACE, "snapshot": str(n) * 64, **(run := {"set_id": "cold-" + str(n) * 32, "repository": b2_catalog.CATBASE + "cold-" + str(n) * 32})}, "full": None}})
            self.go(60)
            mails = self.taken("BACKUP DONE")
            self.assertEqual(len(mails), before + more, age)
            if more:
                self.assertIn("The backup of " + telling.when(made) + " is complete", mails[-1].text)
                self.assertEqual((self.pasted(mails[-1])["locator"]["set_id"], recovery_operator.made(self.pasted(mails[-1])["cutoff_utc"])), (run["set_id"], made))

    def test_a_service_says_when_it_was_sealed(self):
        """Not when its copy was put away, which can be hours later: what was written between the two is not in it."""
        root = self.begin().c.root
        with patch("owner.Client", lambda *a: NS(call=lambda *b: {"locator": PLACE})):
            owner.Owner.cleaned(NS(root=root, token="x", made=1_700_000_000), NS(cleanup=lambda upload, proof: None), None, RUN)
        self.assertEqual(last_good.three(root)[0], last_good.entry(1_700_000_000, PLACE))
        newer = {**PLACE, "snapshot": "7" * 64}  # and the coordinator says the due of it, not the time at which it writes this down (item 19, G4)
        last_good.keep(root, {"run": "x", "schedule": {"due": 1_800_000_000}, "phase": "COMPLETE", "catalog_proof": {"locator": newer, "catalog_sha256": "a", "catalog_snapshot": "b"}})
        self.assertEqual(last_good.three(root)[0], last_good.entry(1_800_000_000, newer))

    def test_it_is_news_once_and_for_two_days(self):
        """A mail that could not go out at once still goes out after a restart of the coordinator, which names its backup again; and it is no news for ever."""
        w, good, now = self.begin(), {"made": 1_800_000_000, "locator": PLACE, "full": ["legal", "files", 3, 4]}, 1_800_000_000 + 3 * 3600
        for heard in (now, now + 26 * 3600):
            w.observer.schedule.good(good, heard)
            row = next(x for x in w.observer.schedule.troubles(heard) if x["error"] == "BACKUP DONE")
            self.assertIn("The fullest store: legal has used 75 % of what a backup allows (files, 3 of 4).", row["lines"])
        self.assertFalse([x for x in w.observer.schedule.troubles(now + 2 * DAY) if x["error"] == "BACKUP DONE"])

    def test_the_fullest_is_named(self):
        said = []
        c = NS(root=self.begin().c.root, observer=NS(call=lambda path, body: said.append(body["good"]["full"]) or {"heard": True}))
        self.go(DAY, trigger=True)
        me = NS(c=c, where=None, where_at=-9999, condition=NS(sizes={"legal": {"bytes": (1, 100), "files": (30, 40)}, "seo": {"bytes": (70, 100), "seconds": (99, 100)}, "coordinator": {"files": (9, 9)}}))
        self_open.SelfOpen.says_where(me, 1)
        self.assertEqual(said, [["legal", "files", 30, 40]])

    def test_a_recovery_has_begun(self):
        """Item 115. The first mail of a recovery says of when its backup is, once for each."""
        w = self.begin()
        made = int(self.now) - 31 * 3600
        for _ in range(3):
            self.assertEqual(w.observer.dispatch("/submit", {"action": "recovery-begun", "run": PLACE["set_id"], "made": made}), {"heard": True})
            self.go(600)
        for address in telling.ADDRESSES:
            mails = self.taken("RECOVERY HAS BEGUN", to=address)
            self.assertEqual(len(mails), 1)
            self.assertIn(advice.HOW_OLD % (telling.when(made), "31 hours old"), mails[0].text)
        schedule, now = w.observer.schedule, 2_000_000_000
        for heard in (now, now + DAY):  # its age is that of the first time
            schedule.begun("cold-" + "b" * 32, now - 3600, heard)
        self.assertIn(advice.HOW_OLD % (telling.when(now - 3600), "1 hours old"), str(schedule.troubles(now + DAY)))
        self.assertNotIn("RECOVERY HAS BEGUN", str(schedule.troubles(now + 2 * DAY)))
        with self.assertRaises(Refused):
            w.observer.dispatch("/submit", {"action": "recovery-begun", "run": PLACE["set_id"], "made": made, "more": 1})
        for bad in ({"run": "x", "made": made}, {"run": PLACE["set_id"], "made": None}):
            with self.assertRaises(Refused):
                w.observer.dispatch("/submit", {"action": "recovery-begun", **bad})

    def test_the_role_sends_it_before_how_it_stands(self):
        asked, looks = [], iter((False, True))
        service = NS(state="CHECKS", why=None, value={"selection": last_good.entry(5, PLACE)}, heard=None, lock=threading.RLock(), is_open=lambda: False, stands=lambda: {"word": "RECOVERY_CHECKS", "notices": []}, dispatch=None, worker=None, close=lambda: None)
        announce = recovery_service.Service.announce
        service.announce = lambda observer: announce(service, observer)
        server = NS(serve_forever=lambda: None, shutdown=lambda: None, server_close=lambda: None)
        client = NS(call=lambda path, body: asked.append(body["action"]) or ({"start": 1} if body["action"] == "state-begin" else {"heard": True}))
        with patch.object(os, "geteuid", lambda: 0), patch.object(recovery_service, "Service", lambda *a: service), patch.object(recovery_service, "Server", lambda *a: server), patch("recovery_gateway.server", lambda *a: server), \
                patch.object(recovery_service, "Client", lambda *a: client), patch.object(recovery_service, "signal", NS(SIGTERM=1, SIGINT=2, signal=lambda *a: None)), \
                patch.object(recovery_service, "threading", NS(Thread=threading.Thread, Event=lambda: NS(wait=lambda s: next(looks), set=None))):
            self.assertEqual(recovery_service.run({"token": "c" * 64}), 0)
        self.assertEqual((asked[0], service.heard), ("recovery-begun", PLACE["set_id"]))
        service.heard, calls = None, []
        for state, answer in (("LOCKED", {"heard": True}), ("CHECKS", Refused("away")), ("CHECKS", {"heard": True}), ("CHECKS", {"heard": True})):  # asked again until it is heard, then never again
            service.state = state
            announce(service, NS(call=Mock(side_effect=lambda path, body, answer=answer: calls.append(state) or (_ for _ in ()).throw(answer) if isinstance(answer, Exception) else calls.append(state) or answer)))
        self.assertEqual(calls, ["CHECKS", "CHECKS"])

    def test_the_three_are_torn_or_the_disk_is_full(self):
        root = self.begin().c.root
        for raw in (b"{", b"{}", b'[{"at":1,"locator":{}}]', canonical([{**last_good.entry(1, PLACE), "cutoff_utc": "2026-12-01T00:00:00Z"}])):
            (root / last_good.THREE).write_bytes(raw)
            self.assertEqual(last_good.three(root), [])
            last_good.remember(root, PLACE, 7)
            self.assertEqual(last_good.three(root), [last_good.entry(7, PLACE)])
        with patch.object(last_good, "save", side_effect=OSError(28, "full")):
            last_good.remember(root, {**PLACE, "snapshot": "6" * 64})  # a backup does not fail for it


PLACE = {"schema": "b2-catalog-locator-v1", "set_id": "cold-" + "a" * 32, "repository": b2_catalog.CATBASE + "cold-" + "a" * 32, **{k: "5" * 64 for k in ("snapshot", "catalog_sha256", "members_sha256", "seals_sha256")}}
for name in [n for n in dir(Sitting) if n.startswith("test_")]:
    setattr(WhereItIs, name, None)


if __name__ == "__main__":
    unittest.main()
