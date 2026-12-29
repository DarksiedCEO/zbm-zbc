"""Round 5, cause C: a fixed limit or a single question on the way of a start, a stop or a check. It is asked before anybody is shut, and a person is told in time."""
import contextlib
import errno
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import application_watch
import b2_adapter as b2
import b2_catalog
import backup_room
import bounded_process
import cold_capture
import condition
import coordinator_rearm as rearm
import dependency_relay
import distributed_transfer
import five_owners
import given_up
import last_good
import member_restore
import metadata_retirement
import owner_wire
import remote_restore
import schedule_state
import scheduled_trigger
import scheduler_channel
import self_open
import telling
import test_a_person_is_told as told
import under_way
from test_child_log import Folder
from five_owners import TOKEN
from member_limits import limits
from owner_wire import MEMBERS, Refused

DAY = told.DAY
LARGER = "THE_LEDGER_IS_TOO_LARGE_FOR_A_START_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST"


class Sitting(told.Sitting):
    def gates(self):
        return [o.front.opened for o in self.w.owners.values()]

    def ledger(self, size):
        """A Ledger of this size: a file with a hole."""
        with open(self.w.owners["ledger"].source / "store", "wb") as f:
            f.truncate(size)


class TheWholeLedger(Sitting):
    """R33-NEM-1: every application reads all of it at its start, through the relay."""

    def test_a_person_is_told_from_the_half_and_a_reopening_that_would_fail_shuts_nobody(self):
        limit = dependency_relay.MAX_LEDGER * 4 // 5
        for size, word, opens in ((limit // 2 - 10_000, None, True), (limit // 2 + 10_000, "START_AT_RISK", True), (limit, "START_AT_RISK:URGENT", True), (limit + 100, "START_AT_RISK:FULL", False)):
            with self.subTest(size=size):
                w = self.begin()
                self.ledger(size)
                self.look.look()
                self.tick()
                mail = self.taken("START AT RISK", "ledger has used", "bytes that every service reads at its start", "deploy only what cannot wait")
                self.assertEqual(len(mail), 1 if word else 0)
                with w.observer.store() as s:
                    self.assertEqual([x["epoch"] for x in s.troubles(self.now) if x["key"] == "START:ledger"], [word] if word else [])
                w.deploy("finance")
                before = self.gates()
                self.assertEqual(self.command(w), "OPENED" if opens else LARGER)
                self.assertEqual(self.gates(), [True] * 5 if opens else before)
                if not opens:
                    self.mails.clear()
                    self.go(DAY)
                    self.assertEqual((len(self.taken("LOCKED", "ledger stays shut: " + LARGER)), len(self.taken("START AT RISK", "call the coordinator of this project"))), (1, 1))

    def test_no_refusal_is_cut_off_on_the_wire(self):
        """What a service refuses arrives as a text of at most 100 letters; a longer one would lose its word."""
        import ast
        import supervisor_log
        texts = [n.value for n in ast.walk(ast.parse(Path(supervisor_log.__file__).read_text())) if isinstance(n, ast.Constant) and isinstance(n.value, str) and not n.value.startswith('"""')]
        self.assertGreater(len(texts), 100)
        self.assertEqual([t for t in texts if len(t) > 100 and "\n" not in t], [])

    def test_the_seconds_of_the_last_start(self):
        """The longest that a start and its check took, against what they may take."""
        w = self.begin()
        for took, word in (({"start": 17}, None), ({"start": 17.2}, "seconds to start, 18 of 35"), ({"start": 3, "check": 16}, "seconds to check, 16 of 30")):
            w.owners["compliance"].took = took
            c = condition.Condition(w.c)
            c.measure(self.now)
            n = [x for x in c.notices({}, self.now) if x["word"] == "START_AT_RISK"]
            self.assertEqual(["%s, %d of %d" % (x["what"], x["used"], x["limit"]) for x in n], [word] if word else [])

    def test_no_matter_of_the_backup(self):
        """The look before a backup asks only what a backup needs; the mail about a start comes from the half on."""
        w = self.begin()
        w.owners["ledger"].took = {"start": 34, "check": 29}
        backup_room.require(w.owners["ledger"])


class ItsOwnTimetable(Sitting):
    """R33-NEM-5: Compliance is at work by its own timetable, for longer than a stop waits."""

    def works(self, member="compliance"):
        o = self.w.owners[member]
        self.busy_until = None
        o.scheduler_control = NS(working=lambda limit: self.busy_until is None or time.monotonic() < self.busy_until, command=lambda c: None, close=lambda: None)
        o.application.look()

    def test_by_itself_it_waits(self):
        w = self.begin()
        self.works()
        w.deploy("seo", clean=True)
        self.assertEqual({self.look.look() for _ in range(4)}, {"WAITS_FOR_AN_APPLICATION"})
        self.assertEqual(self.look.about, "compliance")
        self.assertEqual(self.gates().count(True), 4)
        self.busy_until = 0
        w.owners["compliance"].application.look()
        self.assertEqual([self.look.look(), self.look.look()], ["SETTLES", "REOPENS"])
        w.c.repair_worker.join()
        self.assertTrue(w.all_open())

    def test_a_person_is_served_as_soon_as_it_ends(self):
        w = self.begin()
        self.works()
        w.deploy("seo")
        self.busy_until = time.monotonic() + 1
        t = threading.Timer(1.2, w.owners["compliance"].application.look)  # its supervisor asks again
        t.start()
        self.addCleanup(t.join)
        self.assertEqual(self.command(w), "OPENED")
        self.assertGreater(time.monotonic(), self.busy_until)
        self.assertTrue(w.all_open())

    def test_one_that_does_not_end_is_named(self):
        w = self.begin()
        self.works()
        w.deploy("seo")
        before, clock = self.gates(), [0.0]
        with patch("coordinator_rearm.time", NS(time=time.time, monotonic=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))):
            self.assertEqual(w.reopen(), condition.WORKING)
        self.assertEqual((w.c.about, self.gates()), ("compliance", before))
        self.assertGreaterEqual(clock[0], 480)

    def test_it_began_after_the_first_question(self):
        """The service itself is asked last, when all the others have said yes."""
        w = self.begin()
        w.deploy("seo")
        real, before = w.c.clients["compliance"].call, self.gates()

        def call(path, body):
            if path == "/rearm-check":
                self.works()
            return real(path, body)
        w.c.clients["compliance"].call = call
        self.assertEqual(w.reopen(), condition.WORKING)
        self.assertEqual(self.gates(), before)

    def test_no_backup_is_booked_meanwhile_and_it_is_told_if_it_never_ends(self):
        w = self.begin(due_in=60)
        self.works()
        self.now += 60
        self.assertEqual((w.due(), scheduled_trigger.refusal(w.c)["member"]), ("no backup can begin now", "compliance"))
        self.assertIsNone(w.c.doc.get("schedule"))
        self.go(3600)
        self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE", "ITS_SCHEDULED_WORK_IS_UNDER_WAY, at compliance", "The business is open")), 1)
        self.busy_until = 0
        w.owners["compliance"].application.look()
        self.assertEqual(w.due(), "ACCEPTED")
        self.look.look()
        self.assertTrue(w.c.doc["last_success"])

    def test_a_run_that_began_after_the_last_answer_holds_the_backup_up_and_shuts_nobody(self):
        """The last question before the shutting is asked anew: a backup waits for the end of the run, with all five open."""
        w = self.begin(due_in=60)
        self.now += 60
        o, gates, calls = w.owners["compliance"], [], []
        real = w.c.clients["compliance"].call

        def call(path, body):
            if body.get("inspect") == "capacity":
                calls.append(1)
                if len(calls) <= 3:
                    gates.append(self.gates())
                    raise Refused(condition.WORKING)
            return real(path, body)
        w.c.clients["compliance"].call = call
        self.assertEqual(w.due(), "ACCEPTED")
        self.assertEqual((len(calls), gates, w.all_open(), w.c.doc["phase"]), (4, [[True] * 5] * 3, True, "OPEN"))
        self.assertTrue(w.c.doc["last_success"])
        self.assertFalse(o.fenced)

    def test_no_clear_answer_just_before_shuts_nobody(self):
        """At the last question before a reopening and before a backup: a run is under way, or nobody can say."""
        for answer in (True, None):
            with self.subTest(answer=answer):
                w = self.begin()
                o = w.owners["compliance"]
                o.application.look()
                o.scheduler_control = NS(working=lambda limit, answer=answer: answer, command=lambda c: None, close=lambda: None)
                self.assertFalse(o.application.says()["working"])  # what is remembered knows nothing of it
                self.assertEqual(w.reopen(), condition.WORKING)
                self.assertEqual((w.c.about, self.gates()), ("compliance", [True] * 5))
                with self.assertRaisesRegex(Refused, condition.WORKING):
                    w.c.clients["compliance"].call("/status", {"member": "compliance", "boot": o.boot, "inspect": "capacity", "talk": owner_wire.TALK})
                o.scheduler_control.working = lambda limit: False
                o.application.look()
                self.assertEqual(w.reopen(), "OPENED")

    def test_by_itself_it_never_waits_in_the_middle(self):
        w = self.begin()
        self.works()
        w.deploy("seo", clean=True)
        with patch("coordinator_rearm.time", NS(time=time.time, monotonic=time.monotonic, sleep=lambda s: self.fail("it waits"))):
            self.assertEqual(w.reopen("ITSELF"), condition.WORKING)

    def test_its_timetable_is_paused_before_it_is_stopped(self):
        w = self.begin()
        o, asked = w.owners["compliance"], []
        real = o.stop

        def command(c):
            asked.append(c)
            if self.broken:
                raise scheduler_channel.Refused("scheduler outcome unknown")
        o.scheduler_control = NS(working=lambda limit: False, command=command, close=lambda: None)
        o.stop = lambda *a, **k: asked.append("stop") or real(*a, **k)
        self.broken = False
        self.assertEqual(w.reopen(), "OPENED")
        self.assertEqual(asked[:2], ["pause", "stop"])
        self.broken = True
        self.assertNotEqual(w.reopen(), "OPENED")
        self.assertEqual(w.c.about, "compliance")
        self.assertEqual(rearm.before(w.c)["broke"], {"member": "compliance", "reason": "SCHEDULED_WORK_DID_NOT_END_DEPLOY_IT_AGAIN_FIRST"})

    def test_a_service_that_is_deployed_while_the_backup_waits(self):
        """R34-SPL-2: after a wait all five are asked anew. The day is lost, and nobody is shut by the backup."""
        for who in ("ledger", "finance", "legal", "seo"):
            with self.subTest(who):
                w = self.begin(due_in=60)
                self.now += 60
                real, waited = w.c.clients["compliance"].call, []

                def call(path, body):
                    if body.get("inspect") == "capacity" and not waited:
                        waited.append(1)
                        w.deploy(who, clean=True)
                        raise Refused(condition.WORKING)
                    return real(path, body)
                w.c.clients["compliance"].call = call
                self.assertEqual(w.due(), "ACCEPTED")
                self.assertEqual((self.gates().count(True), w.c.doc["phase"], w.c.doc.get("schedule")), (4, "OPEN", None))
                for _ in range(3):
                    self.look.look()
                w.c.repair_worker.join()
                self.assertTrue(w.all_open())

    def test_one_lost_answer_before_a_backup_costs_no_day(self):
        for who in ("ledger", "seo"):
            w = self.begin(due_in=60)
            self.now += 60
            real, lost = w.c.clients[who].call, []

            def call(path, body, real=real, lost=lost):
                if body.get("inspect") == "capacity" and not lost:
                    lost.append(1)
                    raise Refused("control outcome unavailable")
                return real(path, body)
            w.c.clients[who].call = call
            self.assertEqual(w.due(), "ACCEPTED")
            self.assertTrue(lost and w.c.doc["last_success"] and w.all_open())

    def test_a_lost_answer_after_a_long_wait_costs_no_day(self):
        """R35-NEM-3: the minute for lost answers begins with the first lost one, and an answer ends it."""
        for story, good in ((["w"] * 100 + ["l"] * 20, True), (["l"] * 20 + ["w"] * 5 + ["l"] * 20, True), (["l"] * 40, False), (["w"] * 300, False)):
            w = self.begin(due_in=60)
            self.now += 60
            clock, real, left = [0.0], w.c.clients["ledger"].call, list(story)

            def call(path, body):
                if body.get("inspect") == "capacity" and left:
                    raise Refused(condition.WORKING if left.pop(0) == "w" else "control outcome unavailable")
                return real(path, body)
            w.c.clients["ledger"] = NS(call=call)
            with patch("coordinator.time", NS(time=time.time, monotonic=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))):
                self.assertEqual(w.due(), "ACCEPTED")
            self.assertEqual((bool(w.c.doc.get("last_success")), w.all_open()), (good, True), len(story))

    def test_a_run_that_never_ends_and_what_helps(self):
        """R34-NEM-2."""
        w = self.begin(due_in=3600)
        self.works()
        self.go(DAY)
        self.assertTrue(self.taken("NO_BACKUP_POSSIBLE", "ITS_SCHEDULED_WORK_IS_UNDER_WAY, at compliance", "deploy compliance again, then repair reopen"))
        w.deploy("seo", clean=True)
        self.mails.clear()
        self.go(DAY)
        self.assertTrue(self.taken("NOT_SETTLED", "WAITS_FOR_AN_APPLICATION", "deploy compliance again, then repair reopen"))

    def test_two_services_away_take_no_longer_than_one(self):
        """The trigger waits 8 s for its answer; the control question of a service that is away takes 3."""
        w = self.begin(due_in=60)
        self.now += 60

        def away(path, body):
            time.sleep(.5)
            raise Refused("control outcome unavailable")
        for m in ("ledger", "seo", "legal"):
            w.c.clients[m] = NS(call=away)
        began = time.monotonic()
        self.assertEqual(w.due(), "control outcome unavailable")
        self.assertLess(time.monotonic() - began, 1)
        self.assertEqual((scheduled_trigger.refusal(w.c)["member"], w.c.doc.get("schedule")), ("ledger", None))


class Timetable:
    """Compliance's own scheduler, as slow as the test wants. The channel, its child and the watch are the real ones."""

    def __init__(self, test):
        self.slow, self.runs, self.paused, self.never = 0, 0, False, threading.Event()
        a, b = socket.socketpair()
        self.child = scheduler_channel.Child(b, self, "owner-1", "a" * 32)
        self.child.start()
        self.parent = scheduler_channel.Parent(a, "owner-1", "a" * 32)
        test.addCleanup(self.end)

    def end(self):
        self.never.set()
        self.parent.close()
        self.child.close()

    def backup_state(self):
        if self.slow:
            self.never.wait(self.slow)
        return {"pause_requested": self.paused, "inflight_ticks": self.runs, "thread_alive": True, "ready_for_backup": self.paused and not self.runs}

    def pause_and_drain(self, seconds):
        self.paused = True
        return not self.runs

    def resume(self):
        self.paused = False


class OnlyALook(unittest.TestCase):
    """The question whether a run is under way: whatever becomes of it, nothing is fenced, no status waits, and the pause works as soon as the scheduler is well."""

    def owner(self, t):
        o = NS(member="compliance", phase="OPEN", child=object(), scheduler_control=t.parent, headers=dict, req=lambda *a: (200, {"status": "ok"}))
        o.application = application_watch.Watch(o)
        o.application.look()
        return o

    def test_it_answers_after_1_10_and_40_seconds_and_never(self):
        for slow, looks in ((1, 1), (10, 3), (40, 12), (None, 3)):
            with self.subTest(slow=slow):
                t = Timetable(self)
                o = self.owner(t)
                t.slow = slow or 3600
                began, longest, said = time.monotonic(), 0, []
                ended = threading.Event()

                def status():
                    nonlocal longest
                    while not ended.is_set():
                        a = time.monotonic()
                        said.append(o.application.says())
                        longest = max(longest, time.monotonic() - a)
                        time.sleep(.02)
                s = threading.Thread(target=status)
                s.start()
                for _ in range(looks):
                    a = time.monotonic()
                    fresh = o.application.works(condition.NOW)
                    self.assertLess(time.monotonic() - a, 1)
                    self.assertIsNone(fresh)
                    o.application.look()
                    time.sleep(.2)
                ended.set()
                s.join()
                self.assertFalse(t.parent.fenced)
                self.assertLess(longest, .5)
                if slow:  # well again: the late answer comes, is thrown away, and the pause is clear
                    t.slow = 0
                    time.sleep(max(0, began + slow + .5 - time.monotonic()))
                    self.assertTrue(t.parent.command("pause")["ready_for_backup"])
                    t.parent.command("resume")
                    self.assertIs(t.parent.working(1), False)
                    t.runs = 1
                    self.assertIs(t.parent.working(1), True)

    def test_a_pause_that_comes_while_the_look_waits(self):
        """The answer to the look arrives in the middle of the pause and is not taken for its own."""
        t = Timetable(self)
        t.slow, t.runs = 2, 1
        self.assertIsNone(t.parent.working(.1))
        t.runs = 0
        self.assertTrue(t.parent.command("pause")["ready_for_backup"])
        self.assertIsNone(t.parent.asked)

    def test_a_late_answer_says_nothing_about_now(self):
        t = Timetable(self)
        t.slow, t.runs = .6, 1
        self.assertIsNone(t.parent.working(.1))
        time.sleep(.8)
        t.slow = t.runs = 0
        self.assertIs(t.parent.working(1), False)

    def test_an_answer_that_comes_in_pieces(self):
        a, b = socket.socketpair()
        p = scheduler_channel.Parent(a, "owner-1", "a" * 32, timeout=2)
        self.addCleanup(p.close)
        self.addCleanup(b.close)
        self.assertIsNone(p.working(.1))
        first = scheduler_channel.receive(b)
        state = {"pause_requested": False, "inflight_ticks": 1, "thread_alive": True, "ready_for_backup": False}
        raw = json.dumps({"request": first, "ok": True, "state": state}).encode() + b"\n"
        b.sendall(raw[:40])
        self.assertIsNone(p.working(.1))
        self.assertEqual((p.asked, p.rest), (first, raw[:40]))
        b.sendall(raw[40:])

        def answers():
            r = scheduler_channel.receive(b)
            scheduler_channel.send(b, {"request": r, "ok": True, "state": {"pause_requested": True, "inflight_ticks": 0, "thread_alive": True, "ready_for_backup": True}})
        t = threading.Thread(target=answers)
        t.start()
        p.command("pause")
        t.join()

    def test_a_child_that_never_reads_is_asked_once(self):
        a, b = socket.socketpair()
        p = scheduler_channel.Parent(a, "owner-1", "a" * 32)
        self.addCleanup(p.close)
        self.addCleanup(b.close)
        for _ in range(50):
            self.assertIsNone(p.working(.001))
        b.setblocking(False)
        self.assertEqual(b.recv(65536).count(b"\n"), 1)

    def test_nonsense_is_left_for_the_pause_which_refuses(self):
        for raw in (b"{}\n", b"nonsense\n", b'{"request":null,"ok":true,"state":{}}\n', b"x" * 3000):
            with self.subTest(raw[:20]):
                a, b = socket.socketpair()
                p = scheduler_channel.Parent(a, "owner-1", "a" * 32, timeout=1)
                self.addCleanup(b.close)
                b.sendall(raw)
                self.assertIsNone(p.working(.2))
                self.assertFalse(p.fenced)
                with self.assertRaises(scheduler_channel.Refused):
                    p.command("pause")
                self.assertTrue(p.fenced)
                self.assertIsNone(p.working(.2))
                p.close()


class ItsTimetableIsSilent(Sitting):
    def test_it_is_waited_for_and_then_named(self):
        """Three quarters of a minute without a word about it: nothing is shut, nothing is booked, and a person hears which service to deploy."""
        w = self.begin(due_in=60)
        o, clock = w.owners["compliance"], [0.0]
        o.application = application_watch.Watch(o, clock=lambda: clock[0])
        o.scheduler_control = NS(working=lambda limit: True, command=lambda c: None, close=lambda: None)
        o.application.look()
        o.scheduler_control.working = lambda limit: None  # it falls silent in the middle of a run
        self.assertEqual(w.reopen("ITSELF"), condition.WORKING)  # not known yet: try again
        clock[0] = 60
        o.application.look()
        self.assertEqual(o.application.says(), {"silent": 0, "bad": False, "working": True, "unheard": 60})
        self.assertEqual(w.reopen(), condition.TIMETABLE)
        self.assertEqual((w.c.about, self.gates()), ("compliance", [True] * 5))
        self.now += 60
        w.due()
        self.assertIsNone(w.c.doc.get("schedule"))
        self.go(3600)
        self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE", "ITS_TIMETABLE_DOES_NOT_ANSWER, at compliance", "deploy compliance again")), 1)
        w.deploy("seo", clean=True)
        self.assertEqual({self.look.look() for _ in range(3)}, {"WAITS_FOR_AN_APPLICATION"})
        self.assertEqual(self.gates().count(True), 4)


class WhoIsSilent(Sitting):
    def test_seo_waits_for_the_ledger(self):
        """R33-BLA-2: its state waits for a lock that it holds while it reads a hanging Ledger."""
        w = self.begin()
        clock = [0.0]
        for o in w.owners.values():
            o.application = application_watch.Watch(o, clock=lambda: clock[0])
            o.application.look()
        seo, asked = w.owners["seo"], []

        def req(path, headers=None):
            asked.append(path)
            if path != "/seo/v1/pricing":
                raise TimeoutError
            return 200, {}
        seo.req, w.owners["ledger"].says = req, None
        for _ in range(10):
            clock[0] += 15
            for o in w.owners.values():
                o.application.look()
        states = {m: o.view() for m, o in w.owners.items()}
        self.assertEqual((states["seo"]["application"]["silent"], states["ledger"]["application"]["silent"]), (0, 150))
        self.assertEqual(set(asked), {"/seo/v1/pricing", "/seo/v1/status"})
        self.assertEqual(condition.silent(states), ["ledger"])
        seo.req = lambda path, headers=None: (_ for _ in ()).throw(TimeoutError())  # now it hangs itself, and the Ledger too
        clock[0] += 60
        for o in w.owners.values():
            o.application.look()
        states = {m: o.view() for m, o in w.owners.items()}
        self.assertEqual(condition.silent(states), ["ledger"])
        w.owners["ledger"].says = "well"
        w.owners["ledger"].application.look()
        self.assertEqual(condition.silent({m: o.view() for m, o in w.owners.items()}), ["seo"])

    def test_one_that_does_not_answer_hides_no_other(self):
        """R33-NEM-2: what a service says of itself is told, whoever else is gone."""
        w = self.begin()
        o = w.owners["legal"]
        o.says = (200, {"status": "ok", "log_write_fault": True})
        o.application.look()
        told.nobody_answers(self, "finance")
        self.go(DAY)
        self.assertEqual(len(self.taken("DAMAGED", "the application of legal")), 1)
        self.assertEqual(len(self.taken("LOCKED", "finance stays shut", "OWNER_DOES_NOT_ANSWER")), 1)

    def test_the_words_about_a_damaged_store(self):
        """R33-NEM-3."""
        w = self.begin()
        o = w.owners["legal"]
        o.says = (200, {"status": "ok", "log_write_fault": True})
        o.application.look()
        self.look.look()
        self.tick()
        self.assertEqual(len(self.taken("DAMAGED", "for that all five are shut", "contact the coordinator of this project first")), 1)


class TheirOwnQuestion(Folder):
    def test_it_leaves_no_line_unless_the_answer_is_strange(self):
        """R33-NEM-4: four questions a minute would push an application's own error out of its log within a day."""
        own = "".join('INFO:     127.0.0.1:%d - "GET %s HTTP/1.1" 200 OK\n' % (40000 + i, p) for i, p in enumerate(("/health", "/seo/v1/status", "/seo/v1/pricing", "/ledger/verify")))
        kept = ('INFO:     127.0.0.1:1 - "GET /health HTTP/1.1" 503 Service Unavailable\nINFO:     10.0.0.7:1 - "GET /health HTTP/1.1" 200 OK\n'
                'INFO:     127.0.0.1:1 - "GET /ledger/entries HTTP/1.1" 200 OK\nINFO:     127.0.0.1:1 - "POST /health HTTP/1.1" 200 OK\nTraceback: it broke\n')
        for pieces in (None, 7, 1000):
            self.log((own + kept + own * 50).encode(), pieces)
            self.assertEqual((self.d / "child-1.log").read_text(), kept)
        self.log((own * 6000 + kept + own * 6000 + "last words, no end").encode())
        self.assertEqual((self.d / "child-1.log").read_text(), kept + "last words, no end")
        self.assertFalse((self.d / "child-1.old.log").exists())

    def test_a_long_line_holds_nobody_up(self):
        """R34-NEM-3, BLA-4: 64,000 digits took 36 s."""
        for text in (b"1" * 64000, b"127.0.0.1:" * 6400, b'127.0.0.1:1 - "GET /health' * 2500):
            began = time.monotonic()
            self.log(text + b"\nend\n")
            self.assertLess(time.monotonic() - began, 1)
            self.assertTrue((self.d / "child-1.log").read_bytes().endswith(text + b"\nend\n"))


class ASlowBackup(Sitting):
    def test_it_is_not_called_overdue_and_a_hanging_one_is_told_the_same_day(self):
        """Each part of it has its own time, from its own beginning; the longest parts one after the other are told by nobody."""
        self.begin(due_in=60)
        self.now += 60
        told.a_backup_that_hangs(self)
        for phase, seals, seconds in (("OPEN", None, 1000), ("SEALING", None, 2300), ("UPLOADING", told.FULL, under_way.copies(told.FULL))):
            told.runs(self, phase, seals)
            self.w.c.front.opened = phase != "SEALING"
            for _ in range(seconds // 100):
                self.now += 100
                self.look.look()
                self.tick()
        self.assertEqual(self.mails, [])
        self.go(1800)
        self.assertEqual((len(self.taken("OVERDUE")), len(self.taken("NOT_SETTLED", "BACKUP_COPIES"))), (1, 1))

    def test_what_follows_a_long_work_has_its_own_time(self):
        self.begin(due_in=5 * DAY)
        told.runs(self, "UPLOADING", told.FULL)
        self.go(5000)
        self.w.c.scheduled_worker, self.look.judge = None, lambda: "SETTLES"
        self.go(800)
        self.assertEqual(self.mails, [])
        self.go(1800)
        self.assertEqual(len(self.taken("NOT_SETTLED", "SETTLES")), 1)

    def test_one_lost_answer_during_a_copy_is_told_to_nobody(self):
        w = self.begin(due_in=5 * DAY)
        told.runs(self, "UPLOADING", told.FULL)
        real = w.c.clients["seo"]
        for n in range(30):
            w.c.clients["seo"] = NS(call=lambda *a: (_ for _ in ()).throw(owner_wire.NoAnswer("x"))) if n % 5 == 0 else real
            self.now += 5
            self.look.look()
            self.tick()
        self.assertEqual(self.mails, [])

    def test_a_service_that_falls_while_the_others_are_copied_is_named(self):
        """R36-NEM-3."""
        w = self.begin(due_in=60)
        self.now += 60
        told.a_backup_that_hangs(self)
        for fallen in (False, True):
            w.owners["finance"].fenced = fallen
            for _ in range(20):
                self.now += 5
                self.look.look()
                self.tick()
            self.assertEqual(len(self.mails) > 0, fallen)
        m = self.taken("LOCKED", "finance does not answer or is shut, while BACKUP_COPIES is under way", "wait until that has ended")
        self.assertEqual(len(m), 1)
        self.assertNotIn("deploy", m[0].text)


class WhatHappensIfThePersonObeys(Sitting):
    """R36-NEM-1. No mail advises a deployment while something is under way that it breaks, and every one that advises it says when not."""

    def every_mail(self, w, limit):
        """All troubles that there can be, as the observer words them."""
        s, now = w.observer.schedule, self.now
        s.observe(now)
        kinds = [{"word": n, "member": "coordinator" if what == "list of the copies" else "legal", "what": what, "used": 99, "limit": 100, "since": 1} for n in schedule_state.NOTICES for what in ("bytes", "seconds to copy", "list of the copies")]
        state = dict(schedule_state.NOBODY, heard=now, run=told.RUN, open=True, start=1, count=1)
        way = {"since": now if limit == "inside" else 1, "word": "REOPENING" if limit else "SETTLES", "open": True, "member": None, "limit": 900 if limit else None}
        helps = [h % {"who": "legal"} for h in self_open.HELPS.values()]
        for command in (None, "repair reopen", "deploy legal again, then repair reopen", "end the open ssh session of legal or deploy it again, then repair reopen", "give recover-trigger. Do not deploy this role again after that", "repair end-backup " + told.RUN + ", then repair reopen", *helps):
            for more in ({"trouble": {"word": "X", "member": "legal", "since": 1}}, {"blocked": {"word": "X", "member": "legal", "since": 1}}, *({"notices": {"k": k}} for k in kinds)):
                s.remember("state", dict(state, command=command, way=way, **more))
                for s.quiet in (0, 10 ** 6):
                    yield from s.troubles(now)
        s.quiet = 0

    def test_it(self):
        w = self.begin()
        for limit in (None, "inside", "over"):
            seen = set()
            for x in self.every_mail(w, limit):
                text = "\n".join(x["lines"])
                seen.add(x["key"].split(":")[0])
                if x["key"] == "NOT_HEARD":
                    self.assertIn("If it runs, leave it alone", text)
                elif "deploy" in text:
                    self.assertIn("NOT NOW" if limit else "Before you deploy anything: repair inspect", text, x)
                if x["key"].startswith("NOT_SETTLED:REOPENING"):
                    self.assertNotIn("deploy", text)
            self.assertTrue({"SHUT", "STORAGE", "START", "NOT_HEARD"} <= seen, seen)
            self.assertEqual("NOT_SETTLED" in seen, limit != "inside")

    def test_every_command_that_is_named_is_taken_where_it_is_said_to_be_typed(self):
        """The whole line of each mail, with the environment of that container; and nothing that looks like a command is left without its line."""
        import admin_entrypoint
        w = self.begin()
        common = {"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": TOKEN}
        inside = {"coordinator": {**common, "BACKUP_RESTIC_PASSWORD": "p", "BACKUP_B2_KEY_ID": "k", "BACKUP_B2_APPLICATION_KEY": "a", "BACKUP_CAPACITY_POLICY": "{}"},
                  "observer": {**common, "BACKUP_FIRST_DUE_UTC_SECONDS": "1", "BACKUP_RESEND_API_KEY": "r", "BACKUP_ALERTS_ENABLED": "1", "BACKUP_ALERT_FROM": "backup@zbestmedia.com"}}
        typed = set()
        for limit in (None, "inside", "over"):
            for x in self.every_mail(w, limit):
                lines = [line for line in x["lines"] if line.startswith("/opt/")]
                text = " ".join(line for line in x["lines"] if not line.startswith("/opt/"))
                named = {"repair " + c for c in re.findall(r"(?<!a )\brepair ((?:[a-z]+-)?[a-z]+(?: cold-[0-9a-f]{32})?)", text)} | {"recovery " + c for c in re.findall(r"\brecovery (report|check)\b", text)}
                self.assertEqual({line.split("admin_launcher.py ")[1] for line in lines}, named, x["lines"])
                self.assertEqual(bool(named), "to be typed in the container of the coordinator:" in x["lines"])
                typed |= {tuple(line.split()) for line in lines}
        self.assertEqual({t[4:6] for t in typed}, {("repair", c) for c in admin_entrypoint.OPENS} | {("recovery", "report"), ("recovery", "check")})
        words = " ".join([*self_open.HELPS.values(), given_up.command({"run": told.RUN})])  # what the look says in the log
        self.assertLessEqual(set(re.findall(r"\brepair ([a-z-]+)", words)), admin_entrypoint.OPENS)
        for line in typed:
            self.assertEqual(line[:4], ("/opt/venv/bin/python", "-I", "-B", "/opt/zbm-maintenance/admin_launcher.py"))
            for where, env in inside.items():
                with self.subTest(line[4:], where=where):
                    self.assertEqual(admin_entrypoint.configuration(env, list(line[4:]))["token"], TOKEN)
        out = io.StringIO()
        with patch.object(owner_wire, "Client", lambda *a: NS(call=lambda path, body: five_owners.wire(w.c.catalog_status, path, body))), contextlib.redirect_stdout(out):
            before = (w.c.root / "run.json").read_bytes()
            self.assertEqual(admin_entrypoint.main(inside["coordinator"], ["repair", "inspect"]), 0)
            told.runs(self, "UPLOADING", told.FULL)
            self.assertEqual(admin_entrypoint.main(inside["observer"], ["repair", "inspect"]), 0)
        self.assertEqual([(json.loads(x)["under_way"] or {}).get("word") for x in out.getvalue().splitlines()], [None, "BACKUP_COPIES"])
        self.assertEqual((w.c.root / "run.json").read_bytes(), before)

    def test_a_whole_recovery(self):
        """From the role that waits for its trigger over the longest recovery: one mail that says what is to be given, and none while it works."""
        import recovery_service
        from standing import Standing
        w = self.begin(due_in=5 * DAY)
        s = recovery_service.Service.__new__(recovery_service.Service)
        s.lock, s.co, s.state, s.why, s.tries = threading.RLock(), None, "WAIT", None, 0
        s.found_out = None
        s.worker, s.proved = NS(is_alive=lambda: True), False
        says = Standing(w.c.observer)

        def lasts(seconds):
            for _ in range(seconds // 60):
                self.now += 60
                says.say(s.stands(), self.now)
                self.tick()
        lasts(1500)
        self.assertEqual(len(self.taken("RECOVERY_WAIT", "give recover-trigger. Do not deploy this role again after that")), 1)
        self.assertFalse([m for m in self.mails if "repair " in m.text and "RECOVERY_WAIT" in m.text])  # it answers none of them yet
        self.mails.clear()
        s.state = "RUNNING"
        lasts(recovery_service.WHOLE)
        self.assertEqual(self.mails, [])
        lasts(1200)
        self.assertEqual(len(self.taken("NOT_SETTLED", "RECOVERY_RUNNING", "call the coordinator of this project")), 1)
        self.assertFalse([m for m in self.mails if "deploy" in m.text])

    def test_a_service_that_is_away(self):
        """R37-NEM-1: one mail, about that service. The observer looks every second, the coordinator every five."""
        w = self.begin(due_in=5 * DAY)
        told.nobody_answers(self)
        for n in range(1300):
            self.now += 1
            if n % 5 == 0:
                self.look.look()
            if n == 100:
                self.assertEqual((self.look.said, w.observer.schedule.meta("state")["command"]), ("WAITS_FOR_AN_OWNER", "deploy finance again, then repair reopen"))
            if n > 800:
                self.tick()
        self.assertEqual([m.subject for m in self.mails if m.to == telling.ADDRESSES[0]], ["ZBM backup: LOCKED"])
        self.assertTrue(self.taken("finance stays shut: OWNER_DOES_NOT_ANSWER", "deploy finance again, then repair reopen"))
        self.assertGreater(schedule_state.WAY, self_open.PATIENCE + self_open.EVERY)

    def test_no_mail_sends_anybody_to_deploy_the_coordinator_while_it_reports(self):
        w = self.begin()
        for limit in (None, "inside", "over"):
            for x in self.every_mail(w, limit):
                if x["key"] != "NOT_HEARD":
                    self.assertFalse([line for line in x["lines"] if "deploy it again" in line and "legal" not in line], x)

    def test_the_advice_of_a_standing_trouble_stays(self):
        """R37-NEM-3: while another service is away its command is still the one that helps."""
        w = self.begin(due_in=0)
        w.b2 = None
        w.due()
        w.deploy("seo")
        self.look.look()
        advice = [line for x in w.observer.schedule.troubles(int(self.now)) for line in x["lines"] if line.startswith("what to do: repair end-backup")]
        self.assertTrue(advice)
        told.nobody_answers(self)
        self.now += 60
        self.assertEqual(self.look.look(), "WAITS_FOR_AN_OWNER")
        self.assertTrue(set(advice) <= {line for x in w.observer.schedule.troubles(int(self.now)) for line in x["lines"]})

    def test_inspect_shows_the_next_due(self):
        w = self.begin(due_in=3600)
        ask = lambda: w.c.catalog_status("/repair-status", {"kind": "repair_inspect"})["next_due"]  # noqa: E731
        self.assertIsNone(ask())
        self.look.look()
        self.assertEqual(ask(), telling.when(self.due()))

    def test_the_list_of_the_copies(self):
        """R36-NEM-5."""
        said = []
        schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: said.extend(lines), "k", {"word": "STORAGE_HALF", "member": "coordinator", "what": "list of the copies", "used": 15000, "limit": 24576, "since": 1})
        self.assertIn("15000 of the 24576 bytes", said[0])
        self.assertNotIn("volume", " ".join(said))


class WhatTheLogSays(Sitting):
    """For whoever reads only the log of the present deployment."""

    def lines(self, what):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            what()
        return [json.loads(x.split(" ", 1)[1]) for x in out.getvalue().splitlines() if x.startswith("ZBM_BACKUP ")]

    def seen(self, what):
        return [(x["reason"], x["event"], x.get("level")) for x in self.lines(what) if x["reason"] in ("TROUBLE", "OVER")]

    def answers(self, what):
        return [(x["primary"], x["secondary"]) for x in self.lines(what) if x["reason"] == "ALERT"]

    def test_the_first_result_after_a_start_is_said_again(self):
        """R36-CF1: whoever reads only what follows the last ARMED."""
        w = self.begin(due_in=5 * DAY)
        w.deploy("ledger")
        self.away = True
        self.assertEqual(self.answers(lambda: self.go(900))[:1], [("UNKNOWN", "UNKNOWN")])
        self.assertEqual(self.answers(lambda: self.go(3600)), [])  # nothing new
        self.start()
        self.assertIn(("UNKNOWN", "UNKNOWN"), self.answers(lambda: self.go(3600)))
        self.assertEqual(self.answers(lambda: self.go(3600)), [])

    def test_a_line_speaks_of_one_occurrence(self):
        """R36-CF2: a new level went to one address only."""
        self.begin()
        teller, mail = self.alerts.teller, {"key": "STORAGE:legal", "error": "STORAGE", "lines": ["x"], "once": False, "bad": True}
        at = datetime.fromtimestamp(self.now, timezone.utc)
        half, urgent = dict(mail, epoch="STORAGE_HALF"), dict(mail, epoch="STORAGE_URGENT")
        teller.tick([half], at)
        self.assertEqual(teller.delivery("STORAGE:legal"), "PENDING")
        self.assertEqual(self.answers(lambda: teller.tick([half], at)), [("ACCEPTED", "ACCEPTED")])
        self.assertEqual(self.answers(lambda: teller.tick([urgent], at)), [])
        self.assertEqual(teller.delivery("STORAGE:legal"), "PENDING")
        self.assertEqual(self.answers(lambda: teller.tick([urgent], at)), [("ACCEPTED", "ACCEPTED")])

    def test_a_trouble_begins_stands_after_a_restart_and_is_over(self):
        w = self.begin()
        w.deploy("ledger")
        key = "SHUT:OWNER_WAS_NOT_LEFT_IN_ORDER:ledger"
        self.assertEqual(self.seen(lambda: self.go(1800)), [("TROUBLE", key, None)])
        self.assertEqual(self.seen(self.tick), [])
        self.start()  # a new deployment of the observer: no mail is due, the log says it all the same
        mails = len(self.mails)
        self.assertEqual((self.seen(self.tick), len(self.mails)), ([("TROUBLE", key, None)], mails))
        self.assertTrue(self.operator(w))
        self.assertEqual(self.seen(lambda: self.go(60)), [("OVER", key, None)])
        self.assertEqual(self.seen(lambda: self.go(60)), [])
        self.start()
        self.assertEqual(self.seen(self.tick), [])

    def test_the_level_of_what_fills_up(self):
        o = self.begin().owners["finance"]
        limit, said = 524288 - 16384, []
        for size in (limit // 2 + 5000, limit * 9 // 10, limit + 10, 10):
            (o.source / "log.jsonl").write_bytes(b"x" * size)
            said += [x for x in self.seen(lambda: self.go(3700)) if x[1] == "STORAGE:finance"]
        self.assertEqual(said, [("TROUBLE", "STORAGE:finance", "HALF"), ("TROUBLE", "STORAGE:finance", "URGENT"), ("TROUBLE", "STORAGE:finance", "FULL"), ("OVER", "STORAGE:finance", None)])

    def test_the_volumes_of_the_coordinator_and_of_the_observer(self):
        """R34-NEM-4: nobody measured them."""
        real = backup_room.own
        for who in ("coordinator", "observer"):
            for used, word in ((49, None), (50, "HALF"), (80, "URGENT"), (101, "FULL")):
                with self.subTest(who, used=used):
                    w = self.begin()
                    folder = w.c.root if who == "coordinator" else w.observer.path.parent
                    with patch("condition.own" if who == "coordinator" else "backup_room.own", lambda root, folder=folder, used=used: {"records": [used, 100]} if root == folder else real(root)):
                        said = self.seen(lambda: self.go(1200))
                    self.assertEqual(said, [("TROUBLE", "STORAGE:" + who, word)] if word else [])
                    self.assertEqual(len(self.taken("STORAGE", "the own volume of the %s is %d %% full" % (who, used), "call the coordinator of this project")), 1 if word else 0)
                    self.assertTrue(w.all_open())

    def test_what_cannot_be_measured_or_asked_is_told(self):
        """R42-BLA-1, the same cause: no answer for a day and a half is no good answer."""
        hour = 3600
        real, broken = backup_room.own, OSError(5, "x")
        for who, where in (("coordinator", "condition.own"), ("observer", "backup_room.own")):
            w = self.begin()
            folder = w.c.root if who == "coordinator" else w.observer.path.parent

            def own(root, folder=folder):
                if root == folder:
                    raise broken
                return real(root)
            c, w.observer.schedule.own = condition.Condition(w.c), {}
            now = self.now
            with self.subTest(who), patch(where, own):
                for hours, told in ((0, False), (35, False), (38, True)):
                    if who == "coordinator":
                        c.measure(now + hours * hour)
                        found = [n["member"] for n in c.notices({}, now + hours * hour) if n["word"] == "STORAGE_NOT_MEASURED"]
                    else:
                        with patch("observer_control.time.time", lambda hours=hours: now + hours * hour):
                            w.observer.tick()
                        found = [n["member"] for n in w.observer.schedule.own.values()]
                    self.assertEqual(found, [who] if told else [])
            if who == "observer":
                with self.subTest("an observer that is deployed every day"), patch(where, own):  # it counts on, from its volume
                    for hours, told in ((41, True), (74, True)):
                        w.observer.close()
                        with patch("observer_control.time.time", lambda hours=hours: now + hours * hour):
                            w.watch(now + 7200)
                            w.observer.tick()
                        self.assertEqual([n["member"] for n in w.observer.schedule.own.values()], ["observer"] if told else [])
                with patch("observer_control.time.time", lambda: now + 75 * hour):
                    w.observer.tick()
                w.observer.close()
                with patch("observer_control.time.time", lambda: now + 80 * hour):  # measured five hours ago
                    w.watch(now + 7200)
                    with patch(where, own):
                        w.observer.tick()
                self.assertEqual(w.observer.schedule.own, {})
                with patch("observer_control.time.time", lambda: now + 82 * hour):
                    w.observer.tick()
                self.assertEqual(w.observer.schedule.own, {})
        w = self.begin()
        c, real = condition.Condition(w.c), w.c.clients["legal"]
        w.c.clients["legal"] = NS(call=lambda p, b: {**real.call(p, b), "again": {"word": condition.UNSURE, "approve": None, "events": 0}})
        for hours in range(0, 38):
            c.measure(self.now + hours * hour)
            self.assertEqual([n["member"] for n in c.notices({}, self.now + hours * hour) if n["word"] == "NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN"], ["legal"] if hours >= 36 else [], hours)
        w.c.clients["legal"] = real
        c.measure(self.now + 39 * hour)
        self.assertEqual([n["word"] for n in c.notices({}, self.now + 39 * hour)], [])

    def test_a_coordinator_that_is_started_anew_each_day(self):
        """The checker's suspicion: the day and a half was counted in memory only."""
        hour, w = 3600, self.begin()
        real, w.c.clients["seo"] = w.c.clients["legal"], NS(call=lambda p, b: (_ for _ in ()).throw(Refused("no")))
        w.c.clients["legal"] = NS(call=lambda p, b: {**real.call(p, b), "again": {"word": condition.UNSURE, "approve": None, "events": 0}})
        told = []
        for hours in range(0, 48, 6):
            c = condition.Condition(w.c)  # a new program on the same volume
            c.measure(self.now + hours * hour)
            told.append({(n["word"], n["member"]) for n in c.notices({}, self.now + hours * hour)})
        self.assertEqual(told, [set()] * 6 + [{("STORAGE_NOT_MEASURED", "seo"), ("NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN", "legal")}] * 2)
        (w.c.root / condition.MEASURED).write_bytes(b"{")
        c = condition.Condition(w.c)
        c.measure(self.now + 48 * hour)
        self.assertEqual([n for n in c.notices({}, self.now + 48 * hour) if n["member"] == "seo"], [])

    def test_the_last_line_after_a_refused_backup(self):
        """All five are open and well before and after it."""
        w = self.begin(due_in=60)
        self.look.look()
        self.now += 60
        real = w.c.clients["seo"]
        w.c.clients["seo"] = NS(call=lambda p, b: (_ for _ in ()).throw(Refused("control outcome unavailable")))
        refused = [x["reason"] for x in self.lines(w.due) if x["who"] == "coordinator"]
        self.assertTrue(refused[-1].startswith("BACKUP_REFUSED_"), refused)
        w.c.clients["seo"] = real
        self.assertEqual([(x["reason"], x["open"]) for x in self.lines(lambda: [self.look.look() for _ in range(3)]) if x["who"] == "coordinator"], [("FOUND_OPEN", True)])


class TheCopyInB2(unittest.TestCase):
    """R35-NEM-2. The real restic of the image, against folders instead of the bucket: how many commands, and that nothing gets through that got caught before."""

    @classmethod
    def setUpClass(cls):
        where = Path(b2.__file__).parent.parent / "vendor/restic"
        if not where.is_file():
            text = "THE COPY TO B2 WAS NOT TESTED: the pinned restic is not at %s" % where
            print("\n" + "*" * 80 + "\n" + text + "\n" + "*" * 80, file=sys.stderr, flush=True)
            if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
                raise AssertionError(text)
            raise unittest.SkipTest(text)

    def setUp(self):
        self.d = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/dev/shm" if Path("/dev/shm").is_dir() else None))).resolve()
        base = str(self.d) + "/bucket/sets/"
        for module, name, value in ((b2, "BINARY", Path(b2.__file__).parent.parent / "vendor/restic"), (b2, "BASE", base), (b2, "operational_command", lambda *a: None),
                                    *((x, "CATBASE", base.replace("/sets/", "/catalog/")) for x in (b2_catalog, distributed_transfer, member_restore, remote_restore))):
            self.enterContext(patch.object(module, name, value))
        self.given = []
        for module in (b2, member_restore):
            def fixed(argv, real=bounded_process.run_fixed, **kw):
                self.given.append(argv[argv.index("-r") + 2])
                return real(argv, **kw)
            self.enterContext(patch.object(module, "run_fixed", fixed))
        self.run_, self.password = "cold-" + "a" * 32, "p" * 40

    def seal(self, member, files):
        root = self.d / member
        stage = root / "in"
        for name, raw in files.items():
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            (stage / name).write_bytes(raw)
        manifest = {"member": member, "set_id": self.run_, "files": {n: {"bytes": len(r), "sha256": hashlib.sha256(r).hexdigest()} for n, r in files.items()}}
        (stage / "manifest.json").write_bytes(b2.canonical(manifest))
        env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "RESTIC_PASSWORD": self.password}

        def restic(*a):
            return subprocess.run([str(b2.BINARY), "--no-cache", "-r", str(root / "sealed"), *a], env=env, cwd=stage, capture_output=True, check=True).stdout
        restic("init")
        snapshot = json.loads(restic("backup", "--json", ".").splitlines()[-1])["snapshot_id"]
        shutil.rmtree(stage)
        return {"member": member, "set_id": self.run_, "snapshot": snapshot, "manifest": manifest, "repository_files": b2.local_inventory(root / "sealed")}

    def adapter(self, seal):
        return distributed_transfer.Transfer(self.d / seal["member"], self.password, seal, {"key_id": "k", "key": "s"})

    def taken(self):
        out = list(self.given)
        self.given.clear()
        return out

    def test_the_whole_way_with_as_many_files_as_a_store_may_have(self):
        many = {"dir/f%02d.json" % i: os.urandom(3000 + i) for i in range(31)}
        files = {"ledger": {"ledger.jsonl": b"x" * 70000, "ledger.jsonl.head": b"{}"}, "finance": {"a": b""}, "legal": many, "compliance": {"a b".replace(" ", "_"): b"1"}, "seo": {"deep/er/log": b"2"}}
        seals = {m: self.seal(m, f) for m, f in files.items()}
        uploads = {}
        for m in b2.MEMBERS:
            uploads[m] = self.adapter(seals[m]).upload()
            self.assertEqual(self.taken(), ["init", "copy", "snapshots", "check", "ls", "dump"])
        root = self.d / "catalog-here"
        root.mkdir()
        c = b2_catalog.Catalog(root, seals, uploads, key_id="k", key="s", password=self.password)
        locator = c.publish()
        given = self.taken()
        self.assertEqual((len(given), given.count("dump")), (b2.CATALOG, 6))  # one for each store and one for the list, whatever they hold
        self.assertEqual(c.recover(), locator)
        self.assertEqual(len(self.taken()), 18)
        self.assertEqual(self.adapter(seals["legal"]).verify_remote(uploads["legal"]), uploads["legal"])
        self.assertEqual(len(self.taken()), b2.VERIFY)
        proof = {"catalog": c.catalog, "locator": locator, "catalog_snapshot": locator["snapshot"], "catalog_sha256": locator["catalog_sha256"]}
        volume = self.d / "fresh"
        for x in ("legal", "control"):
            (volume / x).mkdir(parents=True, mode=0o700)
        os.chmod(volume, 0o700)
        with patch.object(member_restore, "VOLUME", volume), patch.object(member_restore, "_privileged", lambda: None), patch.object(member_restore.os, "fchown", lambda *a: None):
            member_restore.restore_member("legal", self.password, {"key_id": "k", "application_key": "s"}, locator)
        self.assertEqual(({str(p.relative_to(volume / "legal")): p.read_bytes() for p in (volume / "legal").rglob("*") if p.is_file()}, len(self.taken())), (many, 6))
        self.assertTrue(self.adapter(seals["legal"]).cleanup(uploads["legal"], proof)["deleted"])
        self.assertEqual(len(self.taken()), b2.CLEANUP)
        # what is in the bucket is not what was sealed: another manifest, one file less, one more, one byte changed
        for change in ({"seo": {"deep/er/log": b"3"}}, {"seo": {}}, {"seo": {"deep/er/log": b"2", "more": b"1"}}):
            wrong = json.loads(json.dumps(seals["seo"]))
            wrong["manifest"]["files"] = {n: {"bytes": len(r), "sha256": hashlib.sha256(r).hexdigest()} for n, r in change["seo"].items()} or {"other": {"bytes": 0, "sha256": hashlib.sha256(b"").hexdigest()}}
            a = b2.Adapter(self.d / "seo", wrong, key_id="k", key="s", password=self.password)
            a.budget = b2.Budget.start(seconds=60, commands=3)
            with self.assertRaises(b2.Refused):
                a.verify(uploads["seo"]["snapshot"])
        pack = max((p for p in (self.d / "bucket/sets" / self.run_ / "legal/data").rglob("*") if p.is_file()), key=lambda p: p.stat().st_size)
        raw = bytearray(pack.read_bytes())
        raw[len(raw) // 2] ^= 1
        os.chmod(pack, 0o600)
        pack.write_bytes(raw)
        with self.assertRaises((b2.Refused, bounded_process.TransferRefused)):
            self.adapter(seals["legal"]).verify_remote(uploads["legal"])

    def test_what_a_tar_may_hold(self):
        def tar(*entries):
            out = io.BytesIO()
            with tarfile.open(fileobj=out, mode="w") as t:
                for name, kind, raw in entries:
                    i = tarfile.TarInfo(name)
                    i.type, i.size, i.linkname = kind, len(raw), "x" if kind == tarfile.SYMTYPE else ""
                    t.addfile(i, io.BytesIO(raw))
            return out.getvalue()
        good = tar(("d", tarfile.DIRTYPE, b""), ("d/a", tarfile.REGTYPE, b"1"), ("n" * 200, tarfile.REGTYPE, b"2"))
        self.assertEqual(b2.contents(good), {"d/a": b"1", "n" * 200: b"2"})
        for bad in (tar(("a", tarfile.SYMTYPE, b"")), tar(("a", tarfile.REGTYPE, b"1"), ("a", tarfile.REGTYPE, b"1")), tar(("a", tarfile.FIFOTYPE, b"")), good[:700], b"no tar", b"", tar(*(("f%d" % i, tarfile.REGTYPE, b"") for i in range(129)))):
            with self.assertRaises(b2.Refused):
                b2.contents(bad)

    def test_the_time_it_may_take(self):
        """Measured: 5 to 12 s for a command and 0.4 s for each file at half a second per answer, five clients in Legal. At least twice that is allowed everywhere, and the coordinator waits longer than the owner."""
        slow = {"init": 6, "copy": 9, "snapshots": 7, "check": 9, "ls": 8, "dump": 12}
        for commands in (("init", "copy", "snapshots", "check", "ls", "dump"), ("check", "ls", "dump"), ("check", "ls", "dump") * 2):
            self.assertGreater(b2.allowed(len(commands), 31, 2 << 20), 2 * (sum(slow[c] for c in commands) + .4 * 31))
        self.assertGreater(b2.allowed(3, 5, 8 << 20), b2.allowed(3, 5, 0) + 200)

    def test_every_work_ends_before_anybody_calls_it_hanging(self):
        """R36-NEM-1, 2. For each of them: the limits of all its steps, as the programs have them, are inside what the look says to the observer; also with the largest stores that a policy allows."""
        import capacity_policy
        import coordinator
        import coordinator_rearm
        import recovery_controller
        import recovery_operator
        import repair_cli
        raw = capacity_policy.parse(json.dumps({"version": 1, "sources": dict.fromkeys(MEMBERS, 32 * 1048576 // 5)}))
        large = {m: {"manifest": {"files": dict.fromkeys(range(32))}, "repository_files": {"x": {"bytes": capacity_policy.derive_member(raw, m)["repository"]}}} for m in MEMBERS}
        for seals in (told.FULL, large):
            transfers = sum(b2.of(n, s) + 30 for s in seals.values() for n in (b2.UPLOAD, b2.VERIFY, b2.CLEANUP))
            catalog = sum(b2.of(b2.VERIFY, s) for s in seals.values()) + b2.allowed(5, 1, 0)
            shut = 5 * (50 + 50 + 110 + 50 + 50 + 50)
            retry = 5 * 30 + sum(b2.of(9, s) for s in seals.values()) + 2 * catalog + transfers
            c = NS(front=NS(opened=True), normal_active=False, repair_worker=None, scheduled_worker=NS(is_alive=lambda: True))
            seen = {}
            for phase, needs in (("OPEN", 480 + 60), ("CLOSING", shut), ("SEALING", shut), ("PUBLISHING", shut), ("OPEN_SEALED", transfers + catalog + 250), ("UPLOADING", transfers + catalog + 250), ("RETIRED", transfers + catalog + 250)):
                c.doc = {"phase": phase, "seals": seals}
                word, seconds = under_way.work(c)
                seen[word] = seconds
                self.assertGreaterEqual(seconds, needs + 600, phase)
                self.assertLessEqual(seconds, schedule_state.LONGEST)
            c.scheduled_worker = None
            for name, needs in (("reopening", 480 + 30 * 55), ("repair", retry), ("end-backup", 60), ("x", shut)):
                c.repair_worker = NS(is_alive=lambda: True, name=name)
                word, seconds = under_way.work(c)
                seen[word] = seconds
                self.assertGreaterEqual(seconds, needs + 500, name)
                self.assertLessEqual(seconds, schedule_state.LONGEST)
            self.assertEqual(set(seen), {"BACKUP_WAITS", "BACKUP_HAS_ALL_SHUT", "BACKUP_COPIES", "REOPENING", "REPAIR_OF_A_COPY", "END_BACKUP", "BUSY"})
            self.assertLess(seen["BACKUP_WAITS"] + seen["BACKUP_HAS_ALL_SHUT"] + seen["BACKUP_COPIES"], 20 * 3600)  # hanging is told on the same day
        self.assertGreater(recovery_operator.WHOLE, 900 + sum(member_restore.seconds(m) + recovery_controller.ENDING for m in MEMBERS))
        for command, n in (("retry-upload", 9), ("finish-cleanup", b2.CLEANUP)):  # R36-NEM-4
            self.assertGreater(under_way.repair_step(command, large["ledger"]), b2.of(n, large["ledger"]))
        self.assertTrue(coordinator.step is under_way.step and coordinator_rearm.STAGE is under_way.STAGE)
        self.assertEqual((repair_cli.until({"under_way": {"seconds": 5000}}, 100, 900), repair_cli.until({"under_way": None}, 100, 900)), (5100, 900))

    def test_its_time_is_measured_and_told(self):
        for used, word in ((49, None), (50, "HALF"), (85, "URGENT")):
            row = {**{"bytes": [1, 100]}, backup_room.COPY: [used, 100]}
            n = backup_room.level("legal", row)
            self.assertEqual(n and n["word"], word and "STORAGE_" + word)
            if n:
                told_ = []
                schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: told_.append((key, *lines)), "k", dict(n, since=1))
                self.assertEqual(told_[0][:2], ("STORAGE:legal", "what: the copy to B2 of legal took %d of the 100 seconds that it may take." % used))


class ADiskThatSaysNo(Sitting):
    def test_a_file_that_is_only_information_never_stops_the_report(self):
        """R33-BLA-3: input/output error at one file; what is shut is told all the same."""
        for name in ("last-refusal.json", "self-open.json", "last-good.json"):
            with self.subTest(name):
                w = self.begin()
                self.now += 7200
                with patch.object(w.c, "cycle", side_effect=Refused("backup headroom")):
                    w.due()
                self.look.look()
                w.deploy("ledger")
                true = metadata_retirement.read

                def read(path, *more):
                    if Path(path).name == name:
                        raise OSError(errno.EIO, "disk")
                    return true(path, *more)
                self.mails.clear()
                patches = [patch.object(m, "read", read) for m in (metadata_retirement, self_open, last_good, scheduled_trigger) if hasattr(m, "read")]
                for p in patches:
                    p.start()
                try:
                    self.go(3600)
                finally:
                    for p in patches:
                        p.stop()
                self.assertEqual(len(self.taken("LOCKED", "ledger stays shut")), 1)

    def test_a_file_that_is_replaced_while_all_are_read(self):
        """A running Compliance replaces its files. Listed, then gone: the list is made anew, three times at most."""
        w = self.begin()
        o = w.owners["compliance"]
        gone = o.source / "gone"
        real, seen = cold_capture.entries, []

        def entries(source):
            seen.append(1)
            return [*real(source), *([gone] if len(seen) <= self.times else [])]
        with patch.object(cold_capture, "entries", entries):
            self.times = 2
            self.assertEqual(set(cold_capture.stored(o.source)), {str(p.relative_to(o.source)) for p in real(o.source)})
            seen.clear()
            self.times = 3
            with self.assertRaises(FileNotFoundError):
                cold_capture.stored(o.source)
            self.assertEqual(len(seen), 3)


for one in (TheWholeLedger, ItsOwnTimetable, ItsTimetableIsSilent, WhoIsSilent, ASlowBackup, WhatTheLogSays, ADiskThatSaysNo):
    for name in [n for n in dir(told.Sitting) if n.startswith("test_")]:
        setattr(one, name, None)
del one, name

if __name__ == "__main__":
    unittest.main()
