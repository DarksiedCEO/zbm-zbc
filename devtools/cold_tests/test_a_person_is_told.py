"""The table in INTERFACE.md ("who is told what"): as long as something is not right a person is told at least once a day, and told means that the provider took the mail.

Red teams 30 and 31 found a silence in the alerts twice. So every state in which something is not right lasts seven days here, once with a provider that
answers and once with one that is away for the first day. The coordinator's looks, the observer, the rule and the outbox are the real ones; the clock and the provider are ours."""
import contextlib
import io
import json
import os
import sqlite3
import threading
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import admin_entrypoint
import owner_wire
import self_open
import telling
import test_every_shut_state as walk
import under_way
from capacity_policy import member as limits
from cold_alerts import Alerts
from five_owners import RUN
from owner_wire import MEMBERS, Refused
from resend_receipts import ResendTransportProfile

DAY, STEP = 86400, 900
FINE = {"action": "state", "run": RUN, "kind": "fine", "word": "FINE", "member": None, "command": None, "open": True, "opened": None, "notices": [], "refusal": None}


class Sitting(walk.Everything):
    """A business whose clock we turn. Its next due is two hours away."""

    def setUp(self):
        super().setUp()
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
        self.mails.append(NS(at=self.now, to=body["to"][0], subject=body["subject"], text=body["text"], key=request.idempotency_key, answer=answer))
        return {"outcome": answer, "provider_message_id": "id-%d" % len(self.mails)}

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
        return [m for m in self.mails if m.answer == "accepted" and m.to == to and all(x in m.subject + m.text for x in words)]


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
        for wrong in ({"kind": "good"}, {"word": "a value"}, {"member": "x"}, {"command": "a;b"}, {"open": 1}, {"opened": {"day": 1}}, {"run": "x"}, {"notices": [{"word": "NEW"}]}, {"limit": 10 ** 9}):
            with self.subTest(wrong):
                start = call("/submit", {"action": "state-begin"})["start"]
                self.assertEqual(call("/submit", {**FINE, "start": start, "count": 1, **wrong}), {"heard": True})
                self.assertEqual((self.standing()["way"]["word"], self.standing()["heard"]), ("PROGRAMS_OF_DIFFERENT_VERSIONS", self.now))
        for lost in ({"start": None}, {"count": "1"}):  # nobody knows which report it is
            with self.assertRaises(Refused):
                call("/submit", {**FINE, "start": start, "count": 2, **lost})
        self.assertEqual(call("/submit", {**FINE, "start": start, "count": 2, "more": 1}), {"heard": True})  # what is new is left aside
        self.assertIsNone(self.standing()["way"])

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

if __name__ == "__main__":
    unittest.main()
