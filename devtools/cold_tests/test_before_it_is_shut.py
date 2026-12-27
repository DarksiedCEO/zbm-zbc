"""Round 4. What can refuse between "all five are shut" and "all five are open" is asked before; what is refused then shuts nobody. And what is not right while the
business is open is told: a store that fills up, an application that is silent or damaged, why a backup was refused."""
import json
import os
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import application_watch
import backup_room
import cold_capture
import condition
import could_book
import owner_rearm
import recovery_service
import schedule_state
import self_open
import test_a_person_is_told as told
import test_every_shut_state as walk
from member_limits import limits
from owner_wire import MEMBERS, Refused

DAY = told.DAY
CONTACT = "_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST"


def fill(o, spare=0, what="bytes"):
    """The store grows to this much below its limit; negative: over it."""
    if what == "files":
        for i in range(len(list(o.source.iterdir())), 32 - spare):
            (o.source / ("f%d" % i)).write_text("x")
    else:
        (o.source / "log.jsonl").write_bytes(b"x" * (limits(o.member)["source"] - spare - sum(p.stat().st_size for p in o.source.iterdir() if p.name != "log.jsonl")))


def asked(o, says):
    o.says = says
    o.application.look()


# what is wrong with one service, and the word. Its application runs.
RUNNING = {
    "a link in the store": (lambda o: (o.source / "link").symlink_to("/etc/passwd"), "STRANGE_ENTRY_IN_THE_STORE"),
    "a pipe in the store": (lambda o: os.mkfifo(o.source / "pipe"), "STRANGE_ENTRY_IN_THE_STORE"),
    "no service token": (lambda o: [o.env.pop(k) for k in list(o.env) if k.endswith("_SERVICE_TOKEN")], "MEMBER_SERVICE_TOKEN_MISSING"),
    "it says that it is damaged": (lambda o: asked(o, (409, {"valid": False}) if o.member == "ledger" else (200, {"status": "ok", "log_write_fault": True})), "APPLICATION_SAYS_ITS_STORE_IS_DAMAGED_DEPLOY_IT_AGAIN_FIRST"),
    "it does not answer": (lambda o: (asked(o, "well"), setattr(o.application, "good", o.application.good - 60)), "APPLICATION_DOES_NOT_ANSWER_DEPLOY_IT_AGAIN_FIRST"),
    "in doubt": (lambda o: setattr(o, "fenced", True), "OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST"),
    "another control file": (lambda o: o.journal.path.write_bytes(b"{}"), "JOURNAL_DISK_MISMATCH"),
    "another last backup": (lambda o: o.journal.doc.update(last_success=walk.SUCCESS), "THE_VOLUMES_DO_NOT_FIT_TOGETHER" + CONTACT),
    "no room for control files": (lambda o: [(o.root / ("x%d" % i)).touch() for i in range(260)], "CONTROL_INODE_ENVELOPE"),
}
STOPPED = {
    "the store is empty": (lambda o: [p.unlink() for p in o.source.iterdir()], "ORIGINAL_STORE_MISSING_RESTORE_REQUIRED"),
    "somebody else holds the store": (lambda o: o.held.append(told_lock(o)), "ORIGINAL_PROCESS_GROUP_REMAINS"),
}


def told_lock(o):
    import fcntl
    import original_repair
    f = open(o.source / original_repair.LOCK[o.member])
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return f


class Refusals(told.Sitting):
    def gates(self):
        return [o.front.opened for o in self.w.owners.values()]

    def looks(self, n=4):
        said = []
        for _ in range(n):
            said.append(self.look.look())
            if self.w.c.repair_worker:
                self.w.c.repair_worker.join(60)
        return said

    def test_every_one_of_them_shuts_nobody(self):
        """By itself and by a person: what was open stays open, and it is said which service and why."""
        for by in ("ITSELF", "PERSON"):
            for running, cases in ((True, RUNNING), (False, STOPPED)):
                for name, (harm, word) in cases.items():
                    with self.subTest(name, by=by):
                        w = self.begin()
                        w.deploy("seo", clean=True)  # an ordinary deployment: it would open again by itself
                        o = w.owners["finance" if running else "seo"]
                        o.held = []
                        harm(o)
                        before = self.gates()
                        self.assertEqual(before.count(True), 4)
                        if by == "ITSELF":
                            said = self.looks()
                            self.assertNotIn("FINE", said)
                            if name == "it does not answer":
                                word = "WAITS_FOR_AN_APPLICATION"
                            self.assertTrue(any(x.endswith(word) for x in said) or (getattr(w.c, "why_shut", None) or {}).get("reason") == word, (said, word))
                        else:
                            self.assertEqual(self.command(w), word)
                            self.assertEqual(w.c.why_shut["member"], o.member)
                        self.assertEqual(self.gates(), before)

    def test_a_store_over_its_limit_opens_and_a_person_is_told(self):
        """R32-NEM-1 and 2."""
        for what in ("bytes", "files"):
            for by in ("ITSELF", "PERSON"):
                with self.subTest(what, by=by):
                    w = self.begin()
                    fill(w.owners["finance"], -1, what)
                    self.go(2 * DAY, trigger=True)
                    self.assertEqual((len(w.b2), w.all_open()), (0, True))
                    m = self.taken("BACKUP_FAILED", "why: STORE_OVER_ITS_BACKUP_LIMIT, at finance")
                    self.assertEqual(len(m), 2)
                    self.assertIn("no more clients until the storage release is in; call the coordinator", m[0].text)
                    urgent = self.taken("URGENT STORAGE", "finance has used 10", "No backup of any service is possible now")
                    self.assertGreaterEqual(len(urgent), 2)
                    w.deploy("legal", clean=by == "ITSELF")
                    if by == "ITSELF":
                        self.assertIn("REOPENS", self.looks())
                    else:
                        self.assertTrue(self.operator(w))
                    self.assertTrue(w.all_open())
                    w.deploy("finance", clean=True)  # and the full one itself
                    self.assertIn("REOPENS", self.looks())
                    self.assertTrue(w.all_open())

    def test_no_mail_ever_says_that_nothing_is_to_be_done(self):
        w = self.begin()
        real = w.c.clients["legal"]
        w.c.clients["legal"] = NS(call=lambda p, b: {**real.call(p, b), "capacity_policy_sha256": "0" * 64})
        with patch("coordinator.configured", lambda: True), patch("could_book.configured", lambda: True):
            for m in MEMBERS:
                if m != "legal":
                    c = w.c.clients[m]
                    w.c.clients[m] = NS(call=lambda p, b, c=c: {**c.call(p, b), "capacity_policy_sha256": could_book.fingerprint()})
            self.go(DAY, trigger=True)
        self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE", "OWNER_CAPACITY_POLICY_MISMATCH, at legal", "The business is open", "give legal the same BACKUP_CAPACITY_POLICY")), 1)
        self.assertFalse([m.text for m in self.mails if "nothing" in m.text.lower()])

    def test_a_failed_upload_names_step_and_service(self):
        w = self.begin()
        w.owners["legal"].breaks = "upload"
        self.go(DAY, trigger=True)
        self.assertEqual(len(self.taken("BACKUP_FAILED", "at legal, at the step upload")), 1)

    def test_the_mail_and_the_look_use_the_same_numbers(self):
        """At every size: if the mail is quiet or only EARLY, the look takes it; if the look refuses, the mail says that no backup is possible."""
        w = self.begin()
        o = w.owners["finance"]
        for spare in (300_000, 260_000, 200_000, 90_000, 60_000, backup_room.ROOM + 1, backup_room.ROOM, backup_room.ROOM - 1, 1, 0, -1):
            fill(o, spare)
            try:
                backup_room.require(o)
                takes = True
            except Refused as exc:
                self.assertEqual(str(exc), "store over its backup limit")
                takes = False
            c = condition.Condition(w.c)
            c.measure(self.now)
            n = [x for x in c.notices({}, self.now) if x["member"] == "finance"]
            self.assertEqual(takes, spare >= backup_room.ROOM)
            self.assertEqual(takes, not n or n[0]["used"] <= n[0]["limit"], spare)
            percent = 100 * (limits("finance")["source"] - spare) // (limits("finance")["source"] - backup_room.ROOM)
            self.assertEqual([x["word"] for x in n], ["STORAGE_URGENT"] if percent >= 80 else ["STORAGE_HALF"] if percent >= 50 else [])

    def test_the_seal_and_a_restore_keep_the_limit(self):
        w = self.begin()
        o = w.owners["legal"]
        fill(o, -1)
        with self.assertRaisesRegex(ValueError, "over its backup limit"):
            cold_capture.source_inventory(o.source, "legal")
        self.assertEqual(len(cold_capture.stored(o.source)), 3)
        fill(w.owners["seo"], 0, "files")
        self.assertEqual(len(cold_capture.source_inventory(w.owners["seo"].source, "seo")), 32)
        fill(w.owners["seo"], -1, "files")
        with self.assertRaisesRegex(ValueError, "over its backup limit"):
            cold_capture.source_inventory(w.owners["seo"].source, "seo")


class TheApplication(told.Sitting):
    def test_what_counts_as_damaged(self):
        ok = {"status": "ok"}
        for member, code, v, bad in (
                ("ledger", 200, {"valid": True}, False), ("ledger", 409, {"valid": False}, True), ("ledger", 401, {"error": "x"}, None), ("ledger", 503, {}, None),
                ("finance", 200, ok, False), ("finance", 200, {**ok, "log_write_fault": True}, True), ("finance", 500, {}, None),
                ("legal", 200, {"status": "degraded"}, False), ("legal", 200, {"status": "closed"}, True),
                ("compliance", 503, {"status": "unhealthy"}, False), ("compliance", 503, {"status": "unhealthy", "log_write_fault": True}, True),
                ("seo", 200, {**ok, "integrity": {"ok": True, "problem": None}}, False),
                ("seo", 200, {"status": "degraded", "integrity": {"ok": False, "problem": "the ledger cannot be read"}}, False),
                ("seo", 200, {"status": "degraded", "integrity": {"ok": False, "problem": "not yet verified against the ledger"}}, False),
                ("seo", 200, {"status": "degraded", "integrity": {"ok": False, "problem": "local log line 4 has no matching anchor on the ledger"}}, True)):
            with self.subTest(member, v=v):
                o = NS(member=member, headers=lambda: {}, req=lambda *a: (code, v))
                if bad is None:
                    with self.assertRaises(ValueError):
                        application_watch.ask(o)
                else:
                    self.assertEqual(application_watch.ask(o), bad)

    def test_a_hanging_one_is_told_after_a_quarter_of_an_hour_and_nothing_is_shut(self):
        w = self.begin()
        o = w.owners["finance"]
        o.application = application_watch.Watch(o, clock=lambda: self.now)
        o.application.look()
        o.says = None
        step = lambda: o.application.look()  # noqa: E731
        self.go(600, each=step)
        self.assertEqual(self.taken("NO_ANSWER"), [])
        self.go(1800, each=step)
        self.assertEqual((len(self.taken("NO_ANSWER", "finance runs, but does not answer", "deploy finance again")), w.all_open()), (1, True))
        o.says = "well"
        self.go(1800, each=step)
        self.go(2 * DAY, each=step, trigger=True)
        self.assertEqual(len(self.taken("NO_ANSWER")), 1)

    def test_a_damaged_one_is_told_at_once_and_deploying_it_is_the_way_out(self):
        w = self.begin()
        o = w.owners["legal"]
        asked(o, (200, {"status": "ok", "log_write_fault": True}))
        self.look.look()
        self.tick()
        self.assertEqual((len(self.taken("DAMAGED", "the application of legal says", "deploy legal again, then repair reopen")), w.all_open()), (1, True))
        with self.assertRaisesRegex(Refused, "store is damaged"):
            w.deploy("legal", clean=True)  # no note of a clean stop
        w.deploy("legal")
        self.assertNotIn("REOPENS", [self.look.look() for _ in range(3)])
        self.assertEqual(sum(x.front.opened for x in w.owners.values()), 4)
        self.assertTrue(self.operator(w))
        self.assertTrue(w.all_open())

    def test_no_question_is_on_its_way_when_the_stop_begins(self):
        import threading
        o = NS(member="finance", phase="OPEN", child=object(), scheduler_control=None)
        began, go, ended = threading.Event(), threading.Event(), []

        def req(*a):
            began.set()
            go.wait(5)
            ended.append(1)
            return 200, {"status": "ok"}
        o.req = req
        w = application_watch.Watch(o)
        t = threading.Thread(target=w.look)
        t.start()
        began.wait(5)
        o.phase = "CLOSED"
        threading.Timer(.2, go.set).start()
        w.quiet()
        self.assertEqual(ended, [1])
        w.look()  # and none begins
        self.assertEqual((ended, w.says()), ([1], None))
        t.join()


    def test_an_answer_of_the_application_before_says_nothing_of_this_one(self):
        o = NS(member="finance", phase="OPEN", child="old", scheduler_control=None)
        w = application_watch.Watch(o)
        o.req = lambda *a: (200, {"status": "ok"})
        w.look()

        def slow(*a):
            o.child = "new"
            return 200, {"status": "ok", "log_write_fault": True}
        o.req = slow
        w.look()
        self.assertEqual((w.bad, w.says()), (False, None))


class AfterARecovery(told.Sitting):
    def test_the_same_look_and_the_same_words_but_a_person_opens(self):
        """R32-NEM-3."""
        w = self.begin()
        self.look = self_open.SelfOpen(w.c, now=lambda: self.now, opens=False)
        self.go(DAY, trigger=True)
        self.assertEqual((len(w.b2), self.mails), (5, []))
        w.deploy("finance")
        self.go(3 * DAY)
        self.assertGreaterEqual(len(self.taken("LOCKED", "finance stays shut")), 3)
        self.assertTrue(self.operator(w))
        self.go(900)
        w.deploy("seo", clean=True)
        self.assertEqual({self.look.look() for _ in range(4)}, {"STAYS_SHUT_A_SERVICE_WAS_DEPLOYED_AGAIN"})
        self.assertEqual(sum(o.front.opened for o in w.owners.values()), 4)
        self.assertTrue(self.operator(w))
        w.c.save({**w.c.doc, "recovery_bootstrap": {"state": "RETAINED"}})  # as a recovery leaves its run
        self.mails.clear()
        self.go(900)
        self.assertEqual(self.mails, [])
        w.deploy("legal")
        self.go(DAY)
        self.assertGreaterEqual(len(self.taken("LOCKED", "legal stays shut", "repair reopen")), 1)
        self.assertTrue(self.operator(w))

    def test_the_service_uses_it(self):
        self.assertIn("SelfOpen(service.co,opens=False)", open(recovery_service.__file__).read())


class TheEntrance(told.Sitting):
    def test_the_last_word_says_how_it_stands(self):
        """Round 4, 1 and 8."""
        w = self.begin()
        real = w.c.clients["legal"]
        said = []
        with patch("coordinator.say", lambda who, **facts: said.append((facts["reason"], facts["open"]))):
            told.nobody_answers(self, "legal")
            self.look.look()
            w.c.clients["legal"] = real
            self.look.look()
            self.look.look()
        self.assertEqual(said, [("WAITS_FOR_AN_OWNER", True), ("FOUND_OPEN", True)])

    def test_a_started_that_comes_after_its_booking_was_taken_back(self):
        """Round 4, 11."""
        w = self.begin(due_in=-5)
        due, run = self.due(), w.c.doc["run"]
        w.c.observer.call("/submit", {"action": "started", "due": due, "run": run})
        self.assertEqual(w.observer.schedule.current()["phase"], "DISPATCHED")
        self.now += 61
        self.look.look()
        self.assertEqual(w.observer.schedule.current()["phase"], "GIVEN_UP")
        self.go(DAY, trigger=True)
        self.assertEqual((w.observer.schedule.current()["phase"], len(w.b2)), ("COMPLETE", 5))

    def test_a_late_started_and_a_clean_restart_at_once(self):
        w = self.begin(due_in=-5)
        self.look.look()
        w.c.observer.call("/submit", {"action": "started", "due": self.due(), "run": w.c.doc["run"]})
        w.deploy("seo", clean=True)
        said = []
        for _ in range(6):
            said.append(self.look.look())
            if w.c.repair_worker:
                w.c.repair_worker.join(60)
        self.assertTrue(w.all_open(), said)
        self.go(DAY, trigger=True)
        self.assertEqual(len(w.b2), 5)

    def test_only_the_last_answer_of_the_observer_is_lost(self):
        """Round 4, 20. Once: it is said again at once. For longer than it is asked: the look does it."""
        import owner_wire
        quick = NS(monotonic=lambda: time.monotonic() * 100, sleep=lambda s: time.sleep(s / 100))
        for arrives, times in ((True, 1), (False, 1), (True, 10 ** 6), (False, 10 ** 6)):
            with self.subTest(the_word_arrives=arrives, times=times), patch.object(owner_wire, "time", quick):
                w = self.begin(due_in=-5)
                real, lost = w.c.observer.call, []

                def call(path, body):
                    if body.get("action") == "complete" and len(lost) < times:
                        lost.append(real(path, body) if arrives else 1)
                        raise Refused("control outcome unavailable")
                    return real(path, body)
                w.c.observer.call = call
                w.due()
                self.assertEqual((w.c.doc["phase"], len(lost) > 1), ("OPEN", False) if times == 1 else ("RETIRED", True))
                once, times = times == 1, 0
                self.assertEqual([self.look.look() for _ in range(2)], ["FINE", "FINE"] if once else ["HAND_OVER_FINISHED", "FINE"])
                self.assertEqual(w.observer.schedule.current()["phase"], "COMPLETE")
                self.go(DAY, trigger=True)
                self.assertEqual((len(w.b2), w.all_open()), (10, True))


class OldVolumes(told.Sitting):
    def test_one_service_older_than_the_last_reopening(self):
        """Round 4, 14: it had not restarted in between, so its boot is the one that run.json names."""
        import shutil
        for clean in (False, True):
            w = self.begin()
            w.deploy("seo")
            self.assertTrue(self.operator(w))
            shutil.copytree(w.owners["ledger"].root, w.base / "old")
            w.deploy("seo")
            self.assertTrue(self.operator(w))
            w.owners["ledger"].journal.close()
            old = w.owners["ledger"].journal
            old.close = lambda: None
            shutil.rmtree(w.owners["ledger"].root)
            shutil.copytree(w.base / "old", w.owners["ledger"].root)
            shutil.rmtree(w.base / "old")
            w.deploy("ledger")
            word = "THE_VOLUME_IS_NOT_OF_THE_LAST_REOPENING" + CONTACT
            self.assertEqual((self.command(w), w.c.why_shut["member"]), (word, "ledger"))
            self.assertEqual(sum(o.front.opened for o in w.owners.values()), 4)

    def test_a_reopening_that_broke_off_after_an_earlier_one_is_no_old_volume(self):
        w = self.begin()
        w.deploy("seo")
        self.assertTrue(self.operator(w))
        self.assertTrue(w.c.doc["number"])
        w.deploy("seo")
        w.owners["legal"].breaks = "start"
        self.assertNotEqual(w.reopen(), "OPENED")  # some have its name already, run.json has not
        w.owners["legal"].breaks = None
        w.deploy("legal")
        self.assertEqual(w.reopen(), "OPENED")
        self.assertTrue(w.all_open())

    def test_a_coordinator_older_than_a_failed_backup_names_no_command(self):
        """Round 4, 13."""
        import shutil
        w = self.begin(due_in=-5)
        shutil.copytree(w.c.root, w.base / "old")
        w.b2 = None
        w.due()
        w.end()
        shutil.rmtree(w.c.root)
        shutil.copytree(w.base / "old", w.c.root)
        w.c = None
        w.deploy()
        w.coordinate()
        self.assertEqual((self.command(w), self.printed), ("THE_VOLUMES_DO_NOT_FIT_TOGETHER" + CONTACT, []))
        self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
        self.look.look()
        self.tick()

    def test_a_late_command_of_an_older_run_begins_nothing(self):
        """Round 4, 16."""
        w = self.begin()
        runs = [w.c.doc["run"]]
        for _ in range(3):
            self.go(DAY, trigger=True)
            runs.append(w.c.doc["run"])
        for run in runs[:-1]:
            for action in ("start", "close", "stop", "seal", "upload", "cleanup", "retire"):
                o = w.owners["legal"]
                try:
                    o.call("/submit", {"member": "legal", "boot": o.boot, "run": run, "action": action, "operation": run + ":legal:" + action + ":2"})
                except Refused:
                    pass
        self.assertEqual((w.all_open(), w.owners["legal"].journal.doc["run"]), (True, None))
        self.go(DAY, trigger=True)
        self.assertEqual(len(w.b2), 20)

    def test_a_missed_day_of_an_early_draft(self):
        """Round 4, 15."""
        w = self.begin()
        db = w.observer.schedule.db
        db.execute("INSERT OR REPLACE INTO current(id,body) VALUES(1,?)", (schedule_state.canonical({"due": self.due(), "trigger_id": "x", "run": walk.RUN, "phase": "MISSED", "completion": None}).decode(),))
        self.start()
        self.go(DAY, trigger=True)
        self.assertEqual(len(w.b2), 5)


class AnyFileUnreadable(told.Sitting):
    def test_the_coordinator_starts_reports_and_a_person_opens(self):
        """Round 4, 19, for every file of its folder."""
        w = self.begin()
        self.go(DAY, trigger=True)
        w.deploy("seo", clean=True)
        self.assertTrue(self.operator(w))
        w.owners["seo"].breaks = "upload"
        self.go(DAY, trigger=True)
        w.owners["seo"].breaks = None
        self.assertTrue(self.operator(w))
        self.look.look()
        names = {p.name for p in w.c.root.glob("*.json")} - {"run.json"}
        self.assertLessEqual({"last-good.json", "ended-backups.json", "idle-rearm.json", "last-refusal.json"}, names)
        for name in sorted(names | {"self-open.json", "advance.json", "completion.json", "notifications/notification.json"}):
            for raw in (b"", b"{", b"[]", b"{}", b"\xff\x00"):
                with self.subTest(name, raw=raw):
                    path = w.c.root / name
                    path.parent.mkdir(exist_ok=True)
                    path.write_bytes(raw)
                    w.coordinate()
                    self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
                    self.now += 61
                    self.look.look()
                    self.assertEqual(w.observer.schedule.meta("state")["heard"], self.now)
                    self.assertTrue(self.operator(w))
                    self.assertTrue(w.all_open())
        self.go(DAY, trigger=True)
        self.assertEqual(w.observer.schedule.current()["phase"], "COMPLETE")


    def test_the_list_of_ended_backups(self):
        w = self.begin(due_in=-5)
        w.b2 = None
        w.due()
        (w.c.root / "ended-backups.json").write_bytes(b"{")
        self.assertEqual(self.command(w, "end-backup", w.c.doc["run"]), "DONE")
        self.assertTrue(self.operator(w))
        self.assertTrue(w.all_open())


class TheTrigger(told.TheSecondVoice):
    def test_the_coordinator_was_cut_off_right_after_booking(self):
        """Round 4, 12: nothing blocks this due, so the trigger asks again."""
        for comes_back in (True, False):
            with self.subTest(comes_back=comes_back):
                w = self.begin(due_in=0)
                w.c.bind_schedule(self.due())
                real, asked = w.c.catalog_status, []

                def status(path, body):
                    asked.append(path)
                    if comes_back and len(asked) == 5:
                        self.assertEqual(self.look.look(), "BOOKING_TAKEN_BACK")
                    return real(path, body)
                w.c.catalog_status = status
                self.assertEqual(self.trigger(), (0, 30) if comes_back else (3, 615))
                self.assertEqual(len(w.b2), 5 if comes_back else 0)

    def test_a_look_between_the_booking_and_its_thread(self):
        """Round 4, 10."""
        import threading
        import scheduled_trigger
        w = self.begin(due_in=0)
        w.owners["seo"].front.opened = True
        booked, go, said = threading.Event(), threading.Event(), []
        real = w.c.bind_schedule

        def bind(due):
            v = real(due)
            booked.set()
            go.wait(5)
            return v
        w.c.bind_schedule = bind
        t = threading.Thread(target=lambda: scheduled_trigger.control(w.c, "/submit", {"kind": "scheduled_backup", "due": self.due_}))
        self.due_ = self.due()
        t.start()
        booked.wait(5)
        look = threading.Thread(target=lambda: said.append(self.look.look()))
        look.start()
        time.sleep(.2)
        self.assertEqual(said, [])
        go.set()
        t.join()
        look.join(10)
        w.c.scheduled_worker.join()
        self.assertIn(said[0], ("BUSY", "SETTLES", "FINE"))

    def test_a_due_further_ahead_than_a_day(self):
        self.begin(due_in=2 * DAY - 60)
        self.assertEqual(self.trigger()[0], 0)  # before a first backup it may be tomorrow's
        w = self.begin(due_in=0)
        self.assertEqual(self.trigger()[0], 0)
        v = w.observer.schedule.current()
        with patch.object(w.observer.schedule, "monitoring", lambda: {"state": "ARMED", "expected_due": v["due"] + 3 * DAY}):
            self.assertEqual(self.trigger()[0], 3)
        self.begin(due_in=DAY - 60)
        self.assertEqual(self.trigger()[0], 0)

    def test_a_limit_that_recover_could_not_open(self):
        """Round 4, 7."""
        import admin_entrypoint
        sizes = {m: 2097152 if m in ("ledger", "compliance") else 524288 for m in MEMBERS}
        env = {"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": "a" * 64, "BACKUP_RESTIC_PASSWORD": "p" * 40, "BACKUP_B2_KEY_ID": "k" * 25, "BACKUP_B2_APPLICATION_KEY": "s" * 31}
        for more, word in ((0, None), (1, "A_BACKUP_LIMIT_IS_HIGHER_THAN_RECOVER_CAN_OPEN")):
            env["BACKUP_CAPACITY_POLICY"] = json.dumps({"version": 1, "sources": {**sizes, "legal": sizes["legal"] + more}})
            try:
                admin_entrypoint.configuration(env, ["coordinator"])
                said = None
            except admin_entrypoint.Refused as exc:
                said = admin_entrypoint.__dict__.get("word", __import__("supervisor_log").word)(exc)
            self.assertEqual(said, word)

    def test_every_way_to_start_an_application_starts_the_question(self):
        """The rehearsal found it: the image does not start its supervisors through owner.main."""
        import inspect
        import owner
        self.assertIn("self.application.start()", inspect.getsource(owner.Owner.start))
        w = application_watch.Watch(NS(phase="CLOSED", child=None))
        w.start()
        first = w.thread
        w.start()
        self.assertIs(w.thread, first)


class ClocksThatWereAhead(told.TheSecondVoice):
    def test_a_clean_restart_right_after_the_clock_is_right_again(self):
        w = self.begin()
        self.go(DAY, trigger=True)
        right = self.now
        self.now += 5 * DAY
        w.due()
        self.now = right + 60
        w.deploy("seo", clean=True)
        self.assertEqual(w.reopen("ITSELF"), "OPENED")
        self.assertTrue(w.all_open())

    def test_a_due_in_the_first_minutes_after_the_clock_is_right_again(self):
        for comes in (True, False):
            with self.subTest(the_trigger_comes=comes):
                w = self.begin()
                self.go(DAY, trigger=True)
                self.now += 7200 - 600  # ten minutes before the next due
                due = self.due()
                self.assertEqual(due - self.now, 600)
                self.now += 5 * DAY
                w.due()
                self.now -= 5 * DAY
                self.mails.clear()
                self.now += 601
                self.assertEqual(self.due(), due)
                n = len(w.b2)
                if comes:
                    self.assertEqual(self.trigger()[0], 0)
                    self.assertEqual(len(w.b2), n + 5)
                self.now += 901
                self.look.look()
                self.tick()
                self.assertEqual(len(self.taken("no complete backup for the due of")), 0 if comes else 1)

    def test_the_place_of_the_newest_good_backup_counts(self):
        import last_good
        import tempfile
        from pathlib import Path

        def doc(run, due):
            return {"run": run, "schedule": {"due": due}, "phase": "COMPLETE", "catalog_proof": {"locator": run, "catalog_sha256": "a", "catalog_snapshot": "b"}}
        with tempfile.TemporaryDirectory() as d, patch.object(last_good, "time", NS(time=lambda: 10 * DAY)):
            for run, due, kept in (("one", 9 * DAY, "one"), ("ahead", 15 * DAY, "ahead"), ("two", 10 * DAY, "two"), ("late", 8 * DAY, "two")):
                last_good.keep(Path(d), doc(run, due))
                self.assertEqual(last_good.load(d)["run"], kept)

    def test_no_day_is_silent_afterwards(self):
        """Round 4, 18 (R32-BLA-1): one backup is made while every clock stands days ahead."""
        for ahead in (1, 2, 5, 30):
            for taken in (True, False):
                with self.subTest(ahead=ahead, taken=taken):
                    w = self.begin()
                    self.go(DAY, trigger=True)
                    right, keep = self.now, w.b2
                    self.now += ahead * DAY
                    if not taken:
                        w.b2 = None
                    self.go(1800, trigger=True)
                    w.due()
                    w.b2, self.now = keep, right + 1800
                    self.go(900)
                    if not taken:
                        self.assertTrue(self.operator(w))
                    self.assertTrue(w.all_open())
                    for day in range(min(ahead, 6) + 1):
                        n, m = len({r for r, _ in w.b2}), len(self.mails)
                        self.go(DAY, trigger=True)
                        self.assertTrue(len({r for r, _ in w.b2}) > n or len(self.mails) > m, day)
                        self.assertTrue(w.all_open())
                    w.deploy("seo", clean=True)
                    self.assertTrue(self.operator(w))


for cls in (Refusals, TheApplication, AfterARecovery, TheEntrance, OldVolumes, AnyFileUnreadable, TheTrigger, ClocksThatWereAhead):
    for base in cls.__mro__[1:]:
        for name in vars(base):
            if name.startswith("test_") and name not in vars(cls):
                setattr(cls, name, None)
del cls, base, name

if __name__ == "__main__":
    unittest.main()
