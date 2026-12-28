"""Round 5, design A: "fine" means that the next backup could be booked now. Every other state is ended by itself or told within twenty minutes, and it stays told."""
import itertools
import json
import os
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import could_book
import coordinator_rearm as rearm
import given_up
import self_open
import test_a_person_is_told as told
import test_every_shut_state as walk
from owner_wire import MEMBERS, Refused, canonical
from scheduled_trigger import refusal

DAY, OTHER = told.DAY, "cold-" + "7" * 32


def backup_room_headroom():
    from incident_archive import CONTROL_HEADROOM
    return CONTROL_HEADROOM


def advance(run, phase, new):
    from metadata_retirement import sha
    boots = dict.fromkeys(MEMBERS, "1" * 32)
    a = {"schema": 1, "old": {"phase": "RETIRED", "run": OTHER if new == run else run, "boots": boots}, "new": {"phase": "OPEN", "run": new, "boots": boots}, "completion": {}, "notification": {}, "catalog_context": {}, "catalog_inventory": {}}
    return canonical({**a, "identity": sha(canonical(a)), "phase": phase})


class EveryState(told.Sitting):
    def test_fine_or_told(self):
        files = {
            "advance.json": {"none": lambda r: None, "done": lambda r: advance(r, "DONE", r), "only the word is missing": lambda r: advance(r, "PENDING", r), "of this run": lambda r: advance(r, "PENDING", OTHER), "unreadable": lambda r: b"{"},
            "idle-rearm.json": {"none": lambda r: None, "done": lambda r: canonical({"phase": "DONE", "number": 0, "by": "PERSON", "observer": {"current": None}}), "broke off": lambda r: canonical({"phase": "UNKNOWN", "number": 5, "floor": 0, "by": "PERSON", "broke": {"member": "seo", "reason": "X"}}), "unreadable": lambda r: b"["},
            "repair-archives/cold-%s/repaired-retirement.json" % ("8" * 32): {"none": lambda r: None, "done": lambda r: canonical({"phase": "DONE", "new": {"run": r}}), "of another run": lambda r: canonical({"phase": "RETIRED", "new": {"run": OTHER}}), "of this run": lambda r: canonical({"phase": "ACKNOWLEDGED", "new": {"run": r}})}}
        states = [(p, a, i, x) for p in (*given_up.PHASES, "OPEN, booked", "OPEN, failed", "OPEN, not ended") for a, i, x in itertools.product(*files.values())]
        seen, w = {}, self.begin(due_in=30 * DAY)
        first = {p: p.read_bytes() for p in w.c.root.rglob("*.json")}
        for n, (phase, *kinds) in enumerate(states):
            if phase != "OPEN" and n % 4:  # the files matter where the run is open; elsewhere the phase alone decides, and a part shows it
                continue
            with self.subTest(phase=phase, files=kinds):
                w.end()
                for p in list(w.c.root.rglob("*")):
                    if p.is_file() and p.name != "coordinator.lock":
                        p.unlink()
                for p, raw in first.items():
                    p.write_bytes(raw)
                w.observer.close()
                __import__("shutil").rmtree(w.base / "observer")
                __import__("shutil").rmtree(w.base / "outbox", ignore_errors=True)
                w.watch(self.now + 3600)
                w.c = None
                w.coordinate()
                w.c.front.open()
                self.start()
                self.mails.clear()
                run = w.c.doc["run"]
                more = {"OPEN, booked": {"schedule": {"due": self.now, "trigger_id": "scheduled-%d" % self.now, "run": run}}, "OPEN, failed": {"trigger_failure": {"stage": "capture"}},
                        "OPEN, not ended": {"receipts": {**w.c.doc["receipts"], run + ":seo:close:1": {"phase": "PENDING", "body": {"action": "close"}}}}}.get(phase, {"phase": phase})
                w.c.save({**w.c.doc, **more})
                for (name, kindred), kind in zip(files.items(), kinds):
                    raw = kindred[kind](run)
                    if raw is not None:
                        (w.c.root / name).parent.mkdir(parents=True, exist_ok=True)
                        (w.c.root / name).write_bytes(raw)
                self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
                self.go(1200)
                fine = self.look.said == "FINE"
                seen[fine] = seen.get(fine, 0) + 1
                if fine:
                    self.assertEqual(self.mails, [])
                    w.b2 = {}
                    self.now += 3600
                    self.assertEqual((w.due(), w.c.doc["phase"], len(w.b2)), ("ACCEPTED", "OPEN", 5), w.c.last_word)
                    first = {p: p.read_bytes() for p in w.c.root.rglob("*.json") if p.name in ("run.json", "advance.json", "last-good.json")}
                else:
                    word = self.look.said.removeprefix("NO_BACKUP_CAN_BEGIN_")
                    self.assertNotEqual(word, self.look.said)  # all five are open: nothing is said about shut
                    self.assertTrue(self.taken("NO_BACKUP_POSSIBLE", word, "The business is open"), (word, [m.subject for m in self.mails]))
                    self.assertTrue(w.all_open())
        self.assertGreater(min(seen.values()), 20)

    def test_the_time_is_not_begun_anew_by_another_word(self):
        """Only a look that finds all well ends it."""
        w = self.begin(due_in=30 * DAY)
        words = itertools.cycle([("ONE_THING", "seo"), ("ANOTHER_THING", "legal")])
        with patch.object(self_open, "could_book", lambda *a: next(words)):
            self.go(1200)
        self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE")), 1)
        self.mails.clear()
        with patch.object(self_open, "could_book", lambda *a: ("ONE_THING", None)):
            self.go(600)
            busy = patch.object(w.c, "normal_active", True)
            busy.start()
            self.go(300)
            busy.stop()
            self.go(300)
        self.go(300)
        self.mails.clear()
        with patch.object(self_open, "could_book", lambda *a: ("ONE_THING", None)):
            self.go(600)
            self.assertEqual(self.mails, [])  # it was well in between
            self.go(900)
        self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE", "ONE_THING, at the coordinator")), 1)

    def test_the_booking_asks_the_same_function(self):
        w = self.begin(due_in=0)
        with patch("scheduled_trigger.could_book", lambda *a: ("SOME_WORD", "legal")):
            self.assertEqual((w.due(), w.c.doc.get("schedule")), ("no backup can begin now", None))
        self.go(1200)
        self.assertEqual(len(self.taken("MISSING_TRIGGER", "None was begun.", "why: SOME_WORD, at legal, before it began")), 1)  # and not: backup-trigger did not come

    def test_every_word_of_the_run_and_of_the_observer(self):
        """One thing wrong at a time, everything else as in a run that may be booked."""
        w = self.begin()
        good, c = w.c.doc, NS(root=w.c.root, doc=None)
        receipt = {"x": {"phase": "PENDING", "body": {"action": "start"}}}
        for change, word in (({}, None), ({"phase": "RETIRED"}, "THE_LAST_STEP_OF_THE_LAST_BACKUP_IS_NOT_DONE"), ({"phase": "INITIALIZING"}, "THE_RUN_IS_NOT_OPEN"), ({"schedule": {"due": 1}}, "A_BOOKING_HAS_NOT_ENDED"),
                             ({"trigger_failure": {"stage": "x"}}, "A_BOOKING_HAS_NOT_ENDED"), ({"ended": {"run": good["run"]}}, "AN_OPERATION_HAS_NOT_ENDED"), ({"receipts": receipt}, "AN_OPERATION_HAS_NOT_ENDED")):
            with self.subTest(change):
                c.doc = {**good, **change}
                self.assertEqual(could_book.document(c), word)
        view = w.c.observer.call("/status", {"kind": "monitor_status"})
        self.assertIsNone(could_book.observer(view))
        for change, word in (({"monitoring": {**view["monitoring"], "state": "X"}}, "THE_OBSERVER_IS_NOT_ARMED"), ({"monitoring": {**view["monitoring"], "expected_due": None}}, "THE_OBSERVER_IS_NOT_ARMED"),
                             *(({"current": {"phase": p}}, "THE_OBSERVER_WAITS_FOR_ANOTHER_BACKUP") for p in ("BOUND", "DISPATCHED", "FAILED")), *(({"current": {"phase": p}}, None) for p in ("COMPLETE", "GIVEN_UP", "REPAIRED_COMPLETE"))):
            with self.subTest(change):
                self.assertEqual(could_book.observer({**view, **change}), word)

    def test_what_a_service_says(self):
        w = self.begin()
        states = {m: w.owners[m].view() for m in MEMBERS}
        self.assertIsNone(could_book.services(w.c, states))
        for change, word in (({"in_doubt": True}, "THE_SERVICE_IS_IN_DOUBT"), ({"fenced": True}, "THE_SERVICE_IS_IN_DOUBT"), ({"boot": "9" * 32}, "THE_SERVICE_IS_NOT_OPEN"), ({"phase": "CLOSED"}, "THE_SERVICE_IS_NOT_OPEN"), ({"child_pid": None}, "THE_SERVICE_IS_NOT_OPEN"),
                             ({"run": OTHER}, "THE_SERVICE_HAS_NOT_ENDED_ITS_LAST_BACKUP"), ({"last_success": {"run": OTHER}}, "THE_SERVICE_HAS_NOT_ENDED_ITS_LAST_BACKUP"), ({"operations": {"x": {"phase": "PENDING"}}}, "THE_SERVICE_HAS_NOT_ENDED_ITS_LAST_BACKUP")):
            self.assertEqual(could_book.services(w.c, {**states, "legal": {**states["legal"], **change}}), (word, "legal"))
        w.c.front.close()
        self.assertEqual(could_book.services(w.c, states), ("THE_ENTRANCE_IS_SHUT", None))


class AfterTheLastPublication(told.Sitting):
    """R34-SPL-1, BLA-1: all five are checked and published. A silence or a write that fails is no reason any more to shut them."""

    def silent(self, w, who, once):
        """From the moment that `who` is published, it gives no answer: once, or until it is told otherwise."""
        real, self.away, lost = w.c.clients[who].call, True, []

        def call(path, body):
            if self.away and w.owners[who].front.opened and path in ("/rearm", "/rearm-status", "/status") and self.running and not (once and lost) and (rearm.before(w.c) or {}).get("phase") == "VERIFIED":
                lost.append(path)
                raise Refused("control outcome unavailable")
            return real(path, body)
        w.c.clients[who] = NS(call=call)
        return lost

    def test_a_silence(self):
        for who in MEMBERS:
            for once in (True, False):
                with self.subTest(who, once=once):
                    w = self.begin()
                    w.deploy("seo", "ledger")
                    lost, self.running = self.silent(w, who, once), True
                    quick = patch("coordinator_rearm.time", NS(time=time.time, monotonic=lambda: time.monotonic() * 50, sleep=lambda s: time.sleep(s / 50)))
                    with quick:
                        said = w.reopen()
                    self.running = False
                    self.assertTrue(lost)
                    self.assertTrue(w.all_open())
                    self.assertEqual(said, "OPENED" if once else rearm.SILENCE)
                    if not once:
                        self.assertEqual((w.c.about, rearm.before(w.c)["phase"]), (who, "VERIFIED"))
                    self.assertEqual(self.look.look(), "FINE")
                    self.assertEqual((rearm.before(w.c)["phase"], w.c.doc["number"]), ("DONE", rearm.before(w.c)["number"]))
                    self.assertTrue(w.coordinate())  # and a restart finds all open

    def test_an_order_that_never_arrived_is_given_again(self):
        """Every first order of every stage is lost on its way to the service."""
        w = self.begin()
        w.deploy("seo")
        lost = set()
        for m in MEMBERS:
            def call(path, body, m=m, real=w.c.clients[m].call):
                if path == "/rearm" and (m, body["action"]) not in lost:
                    lost.add((m, body["action"]))
                    raise Refused("control outcome unavailable")
                return real(path, body)
            w.c.clients[m] = NS(call=call)
        with patch("coordinator_rearm.time", NS(time=time.time, monotonic=lambda: time.monotonic() * 50, sleep=lambda s: time.sleep(s / 50))):
            self.assertEqual((w.reopen(), w.all_open()), ("OPENED", True))
        self.assertEqual(len(lost), 30)

    def test_only_what_was_written_and_what_is_open_ends_it(self):
        w = self.begin()
        self.assertEqual(w.reopen(), "OPENED")
        last = rearm.before(w.c)
        for phase, number, over in (("DONE", 0, True), ("VERIFIED", 0, True), ("VERIFIED", 1, False), ("LOCKED", 0, False), ("UNKNOWN", 0, False)):
            self.assertEqual(rearm.ended(w.c, {**last, "phase": phase, "number": last["number"] + number}), over, (phase, number))
        states = {m: o.view() for m, o in w.owners.items()}
        for change in ({"phase": "VERIFIED_CLOSED"}, {"in_doubt": True}, {"boot": "9" * 32}, None):
            rearm.save(w.c.root / "idle-rearm.json", {**last, "phase": "VERIFIED"})
            rearm.finish(w.c, {m: v for m, v in {**states, "legal": {**states["legal"], **(change or {})}}.items() if change is not None or m != "legal"})
            self.assertEqual(rearm.before(w.c)["phase"], "VERIFIED", change)
        rearm.finish(w.c, states)
        self.assertEqual(rearm.before(w.c)["phase"], "DONE")

    def test_the_line_of_a_silence_does_not_say_shut(self):
        w = self.begin()
        real = rearm.call

        def call(c, m, action, v):
            out = real(c, m, action, v)
            if (m, action) == ("finance", "publish"):
                raise rearm.Silence("x")
            return out
        with patch.object(rearm, "call", call):
            w.c.normal_active = False
            rearm.begin(w.c, "PERSON")
            w.c.repair_worker.join()
        self.assertEqual((w.c.last_word, w.c.why_shut, w.all_open()), ("ALL_ARE_OPENED_BUT_ONE_HAS_NOT_SAID_SO_YET", {"reason": "ALL_ARE_OPENED_BUT_ONE_HAS_NOT_SAID_SO_YET", "member": "finance"}, True))

    def test_a_person_hears_that_it_is_open(self):
        """The command waits for the look that writes the last word."""
        w = self.begin()
        w.deploy("seo")
        with patch.object(rearm, "call", lambda c, m, action, v, real=rearm.call: (_ for _ in ()).throw(rearm.Silence("x")) if real(c, m, action, v) and (m, action) == ("finance", "publish") else real(c, m, action, v)):
            stop = threading.Event()

            def looks():
                while not stop.wait(.05):
                    self.look.look()
            t = threading.Thread(target=looks)
            t.start()
            said = self.command(w)
            stop.set()
            t.join()
        self.assertEqual((said, w.all_open()), ("OPENED", True))

    def test_the_last_word_cannot_be_written(self):
        w = self.begin()
        real = rearm.save

        def save(path, v):
            if v.get("phase") == "DONE" and self.broken:
                raise OSError(28, "full")
            return real(path, v)
        self.broken = True
        with patch.object(rearm, "save", save):
            self.assertEqual((w.reopen(), w.all_open(), rearm.before(w.c)["phase"]), ("OPENED", True, "VERIFIED"))
            self.assertEqual((self.look.look()[:20], w.all_open()), ("NO_BACKUP_CAN_BEGIN_", True))
            self.assertTrue(w.coordinate())
            self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
            self.broken = False
            self.assertEqual((self.look.look(), rearm.before(w.c)["phase"]), ("FINE", "DONE"))

    def test_a_refused_one_whose_file_cannot_be_put_back(self):
        """R35-REV-1: the look writes it again, and as long as it cannot, that is said; a restart after it finds all open."""
        for first in (True, False):
            with self.subTest(first=first):
                w = self.begin()
                if not first:
                    self.assertEqual(w.reopen(), "OPENED")
                before, real, broken = rearm.before(w.c), rearm.save, [True]

                def save(path, v):
                    if broken and v.get("phase") != "PREPARED":
                        raise OSError(5, "disk")
                    return real(path, v)

                def sync(folder, true=rearm.sync):
                    if broken:
                        raise OSError(5, "disk")
                    return true(folder)
                seo = w.c.clients["seo"].call

                def call(path, body):
                    if path == "/rearm-check":
                        raise Refused("owner active")
                    return seo(path, body)
                w.c.clients["seo"] = NS(call=call)
                with patch.object(rearm, "save", save), patch.object(rearm, "sync", sync):
                    self.assertEqual((w.reopen(), w.all_open()), ("owner active", True))
                    self.assertEqual(self.look.look()[:20], "NO_BACKUP_CAN_BEGIN_")
                    broken.clear()
                    self.assertEqual(self.look.look(), "FINE")
                self.assertEqual(rearm.before(w.c), before)
                self.assertTrue(w.coordinate())

    def test_a_clear_no_shuts_and_every_fence_is_named_at_once(self):
        w = self.begin()
        w.owners["legal"].breaks = "publish"
        self.assertNotIn(w.reopen(), ("OPENED", rearm.SILENCE))
        self.assertEqual(sum(o.front.opened for o in w.owners.values()), 0)
        self.look.look()
        self.tick()
        self.assertEqual(len(self.taken("LOCKED", "deploy ledger and finance and legal and compliance and seo again, then repair reopen")), 1)
        w.owners["legal"].breaks = None
        self.assertEqual((w.reopen(), w.c.about), ("owner fenced; deploy it again first", ",".join(MEMBERS)))
        w.deploy()
        self.assertEqual((w.reopen(), w.all_open()), ("OPENED", True))

    def test_the_order_of_the_writes(self):
        """The coordinator dies after every write of a reopening: if one of the five was open by then, run.json was new."""
        import signal
        open_ones = []
        for n in range(1, 60):
            w = self.begin()
            pid = os.fork()
            if pid == 0:
                seen, real = [], os.replace

                def replace(a, b, *more, **kw):
                    out = real(a, b, *more, **kw)
                    if "coordinator" in str(b):
                        seen.append(1)
                        if len(seen) == n:
                            opened = sum(o.phase == "OPEN" for o in w.owners.values()) and rearm.before(w.c)["phase"] in ("VERIFIED", "DONE")
                            (w.base / "opened").write_text(str(int(bool(opened))))
                            os.kill(os.getpid(), signal.SIGKILL)
                    return out
                os.replace = replace
                try:
                    w.reopen()
                finally:
                    os._exit(0)
            if not os.WIFSIGNALED(os.waitpid(pid, 0)[1]):
                break
            if (w.base / "opened").read_text() == "1":  # one was open: then run.json was new, and only the last word was missing or not even that
                run = json.loads((w.c.root / "run.json").read_text())
                self.assertEqual(run["number"], json.loads((w.c.root / "idle-rearm.json").read_text())["number"], n)
                open_ones.append(n)
            walk.everything_restarts(w)
            self.assertTrue(self.operator(w), n)
            self.assertTrue(w.all_open(), n)
        self.assertGreater(n, 5)
        self.assertTrue(open_ones)


class TheEndOfTheShutPart(told.Sitting):
    """The same for a backup: after the shutting no question is asked only for a moment, and what fails after the last opening shuts nobody."""

    def test_a_write_that_fails_after_all_are_open(self):
        for once in (True, False):
            with self.subTest(once=once):
                w = self.begin(due_in=0)
                real = w.c.save

                def save(value, w=w, real=real, once=once):
                    if w.c.front.opened and w.c.doc["phase"] == "PUBLISHING" and (value["phase"] == "OPEN" or not once):
                        raise OSError(5, "disk")
                    return real(value)
                w.c.save = save
                self.assertEqual(w.due(), "ACCEPTED")
                if once:  # the next write says it too, and the backup goes on
                    self.assertEqual((w.all_open(), w.c.doc["phase"], bool(w.c.doc["last_success"])), (True, "OPEN", True))
                    continue
                self.assertEqual((w.all_open(), w.c.doc["phase"]), (True, "PUBLISHING"))
                w.c.save = real
                self.assertEqual(self.look.look(), "NO_BACKUP_CAN_BEGIN_A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS")
                self.assertTrue(self.operator(w))

    def test_a_service_is_silent_for_twenty_seconds_at_every_step(self):
        """The coordinator's clock runs fifty times as fast here: what is silent for 0.4 s is silent for twenty."""
        for phase in ("CLOSING", "ALL_STOPPED_LOCKED", "SEALING", "ALL_SEALED", "ALL_SEALED, and all are checked"):
            with self.subTest(phase):
                w = self.begin(due_in=0)
                real, since = w.c.clients["finance"].call, []

                def call(path, body):
                    checked = all(o.phase == "VERIFIED_CLOSED" for o in w.owners.values()) and all(v["phase"] == "DONE" for v in w.c.doc["receipts"].values())
                    if path == "/status" and w.c.doc["phase"] == phase.split(",")[0] and (checked or "," not in phase):
                        since or since.append(time.monotonic())
                        if time.monotonic() - since[0] < .4:
                            raise Refused("control outcome unavailable")
                    return real(path, body)
                w.c.clients["finance"] = NS(call=call)
                self.assertEqual(w.due(), "ACCEPTED")
                self.assertTrue(since and w.all_open() and w.c.doc["last_success"])

    def test_a_reopening_that_ends_while_the_look_still_asks(self):
        """R34-SPL-4: old answers are not measured against the new run.json."""
        w = self.begin()
        w.deploy("seo")
        self.look.look()
        self.mails.clear()
        real, once, begun = w.c.clients["seo"].call, [], []

        def call(path, body):
            out = real(path, body)
            if path == "/status" and not begun:
                begun.append(1)
                once.append(self.command(w))
            return out
        w.c.clients["seo"] = NS(call=call)
        self.assertEqual((self.look.look(), once), ("SETTLES", ["OPENED"]))
        self.assertEqual(self.look.look(), "FINE")
        self.tick()
        self.assertEqual(self.taken("LOCKED"), [])


class WhatNobodyCouldBook(told.Sitting):
    def test_a_due_that_is_too_far_ahead(self):
        """R34-NEM-1: also an observer that knows of no backup never has a due further ahead than two days."""
        w = self.begin()
        for wrong in (2 * told.DAY + 60, 100_000_000):
            w.observer.close()
            __import__("shutil").rmtree(w.base / "observer")
            with self.assertRaisesRegex(Refused, "^the first due is too far ahead$"):
                w.watch(self.now + wrong)
        w.watch(self.now + 2 * told.DAY - 60)
        self.start()
        self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
        self.assertEqual(self.look.look(), "FINE")
        self.now -= 3600  # the same from an old volume, or a clock that went back: it is told
        self.go(1200)
        self.assertEqual(self.look.said, "NO_BACKUP_CAN_BEGIN_THE_DUE_IS_TOO_FAR_AHEAD")
        self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE", "THE_DUE_IS_TOO_FAR_AHEAD", "BACKUP_FIRST_DUE_UTC_SECONDS")), 1)
        self.assertEqual(w.c.catalog_status("/status", {"kind": "scheduled_backup"})["blocked"], "THE_DUE_IS_TOO_FAR_AHEAD")

    def test_an_observer_that_is_armed_for_another_due_says_so(self):
        w = self.begin()
        first = w.observer.schedule.configuration()["first_due"]
        w.observer.close()
        with self.assertRaisesRegex(Refused, "^the observer is armed for another first due$"):
            w.watch(first + 3600)
        w.watch(first)

    def test_no_room_for_the_way_back(self):
        """R35-NEM-1: a trial write fits, a backup and the reopening after it do not. Asked by the look, by the booking, and just before the five are shut."""
        import backup_room
        real, few = backup_room.own, {"free space": [backup_room_headroom(), backup_room_headroom() + (4 << 20) - 1], "free files": [1024, 10 ** 6], "records": [0, 1], "record files": [0, 256]}
        for row, value in (("free space", few["free space"]), ("free files", [1024, 1000]), ("records", [(7 << 20) + 1, 8 << 20]), ("record files", [225, 256])):
            with self.subTest(row):
                w = self.begin(due_in=1500)
                small = [True]
                with patch.object(backup_room, "own", lambda root: {**real(root), **({row: value} if small and root == w.c.root else {})}):
                    self.go(1200)
                    self.assertEqual((self.look.said, w.all_open()), ("NO_BACKUP_CAN_BEGIN_" + could_book.NO_ROOM, True))
                    self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE", could_book.NO_ROOM, "contact the coordinator of this project first")), 1)
                    self.now += 400
                    self.assertEqual((w.due(), w.c.doc.get("schedule")), ("no backup can begin now", None))
                    small.clear()
                    asks = []
                    capacity = w.c.clients["seo"].call

                    def call(path, body):
                        if body.get("inspect") == "capacity":  # it fills up between the booking and the shutting
                            small.append(True)
                            asks.append(sum(o.front.opened for o in w.owners.values()))
                        return capacity(path, body)
                    w.c.clients["seo"] = NS(call=call)
                    self.assertEqual(w.due(), "ACCEPTED")
                    self.assertEqual((asks, w.all_open(), w.c.doc["phase"], refusal(w.c)["word"]), ([5], True, "OPEN", could_book.NO_ROOM))

    def test_the_coordinator_cannot_write(self):
        """R34-BLA-2: every booking would be refused, so the look does not say FINE, and the refusal says why."""
        w = self.begin(due_in=1500)
        real, self.full = os.open, True

        def full(path, flags, *more, **kw):
            if self.full and flags & os.O_CREAT and str(path).startswith(str(w.c.root)):
                raise OSError(28, "No space left on device")
            return real(path, flags, *more, **kw)
        with patch.object(os, "open", full):
            self.go(1200)
            self.assertEqual((self.look.said, w.all_open()), ("NO_BACKUP_CAN_BEGIN_THE_COORDINATOR_CANNOT_WRITE", True))
            self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE", "THE_COORDINATOR_CANNOT_WRITE", "The volume of the coordinator is full or broken")), 1)
            self.now += 400
            self.assertEqual(w.due(), "no backup can begin now")
            self.assertEqual(refusal(w.c)["word"], "THE_COORDINATOR_CANNOT_WRITE")
            w.c.wrote = time.monotonic()  # it was well a moment ago: then the booking itself finds it
            w.due()
            self.assertEqual((refusal(w.c)["word"], w.c.last_word), ("THE_COORDINATOR_CANNOT_WRITE", "BACKUP_REFUSED_THE_COORDINATOR_CANNOT_WRITE"))
            self.assertEqual(self.look.look(), "NO_BACKUP_CAN_BEGIN_THE_COORDINATOR_CANNOT_WRITE")
            self.full = False
            self.assertEqual(self.look.look(), "FINE")
            self.assertEqual(w.due(), "ACCEPTED")
        self.assertEqual([p for p in w.c.root.rglob("room-to-write")], [])


class TheLastLine(told.Sitting):
    def test_it_says_how_it_stands_whoever_wrote_before(self):
        """R34-CF1. Every line that somebody else can write in between, against every state; and no line twice."""
        others = ("OPENED", "FOUND_OPEN", "REOPEN_BY_PERSON", "REOPEN_BY_ITSELF", "STAYS_SHUT_X", "BACKUP_REFUSED_X", "BACKUP_ENDED_COMPLETE", "BOOKING_TAKEN_BACK", "HAND_OVER_FINISHED", "FIRST_START", "NO_BACKUP_CAN_BEGIN_X", rearm.SILENCE)
        w, told_ = self.begin(), []
        real = w.c.tell
        w.c.tell = lambda reason, *a, **k: (told_.append(reason), real(reason, *a, **k))
        for state in ("FINE", "NO_BACKUP_CAN_BEGIN_OWNER_CAPACITY_POLICY_MISMATCH", "NO_BACKUP_CAN_BEGIN_X", "STAYS_SHUT_TOO_OFTEN", "WAITS_FOR_AN_OWNER"):
            for other in others:
                with self.subTest(state=state, other=other), patch.object(self_open.SelfOpen, "judge", lambda s: state):
                    self.look.look()
                    w.c.tell(other)
                    told_.clear()
                    for _ in range(3):
                        self.look.look()
                    good = ("FOUND_OPEN", "OPENED") if state == "FINE" else (state,)
                    self.assertIn(w.c.last_word, good)
                    self.assertEqual(len(told_), 0 if other in good else 1)


    def test_it_names_all_of_them_and_is_written_anew_when_they_change(self):
        """R35-CF2."""
        w = self.begin()
        lines = []
        real = w.c.tell
        w.c.tell = lambda reason, member=None, **k: (lines.append((reason, member)), real(reason, member, **k))
        w.owners["legal"].breaks = "publish"
        w.reopen()
        w.owners["legal"].breaks = None
        lines.clear()
        self.look.look()
        self.look.look()
        self.assertEqual([m for _, m in lines], [",".join(MEMBERS)])
        w.deploy("ledger", "seo")
        self.look.look()
        self.assertEqual(lines[-1][1], "finance,legal,compliance")
        w.deploy("finance", "legal", "compliance")
        self.assertEqual((w.reopen(), self.look.look()), ("OPENED", "FINE"))
        self.assertEqual(lines[-1], ("FOUND_OPEN", None))


class ALateWord(told.Sitting):
    def test_a_given_up_that_comes_late_ends_no_second_backup(self):
        """R33-SPL-2: while the observer still waits for a backup nothing is booked, and a due that was given up is booked by nobody again."""
        w = self.begin(due_in=0)
        self.now += 1
        real, late, due, run = w.c.observer.call, [], self.due(), w.c.doc["run"]
        real("/submit", {"action": "started", "due": due, "run": run})  # late: its booking had been taken back

        def call(path, body):
            if body.get("action") == "given-up" and not late:
                late.append(body)
                raise Refused("control outcome unavailable")
            return real(path, body)
        w.c.observer.call = call
        self.look.look()
        self.assertEqual((w.due(), w.c.doc.get("schedule")), ("no backup can begin now", None))
        real("/submit", late[0])
        self.go(2 * DAY, trigger=True)
        self.assertEqual((len(w.b2), w.observer.schedule.current()["phase"]), (10, "COMPLETE"))
        with self.assertRaises(Refused):  # and once more, much later
            real("/submit", late[0])
        self.assertEqual(w.observer.schedule.current()["phase"], "COMPLETE")

    def test_the_last_step_of_a_good_backup_is_asked_again(self):
        """R33-SPL-1: each owner in turn does it, and its answer is lost; with and without a restart of the coordinator."""
        for m in MEMBERS:
            for restart in (False, True):
                with self.subTest(m, restart=restart):
                    w = self.begin(due_in=-5)
                    real, lost = w.c.clients[m].call, []

                    def call(path, body):
                        out = real(path, body)
                        if body.get("action") == "metadata-retire" and not lost:
                            lost.append(1)
                            raise Refused("control outcome unavailable")
                        return out
                    w.c.clients[m] = NS(call=call)
                    w.due()
                    self.assertEqual((w.c.doc["phase"], w.all_open()), ("RETIRED", True))
                    if restart:
                        w.coordinate()
                        self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
                    said = [self.look.look() for _ in range(3)]
                    self.assertEqual((said[-1], w.all_open()), ("FINE", True), said)
                    self.go(2 * DAY, trigger=True)
                    self.assertEqual((len(w.b2), self.taken("BACKUP_FAILED")), (15, []))


for cls in (EveryState, ALateWord):
    for base in cls.__mro__[1:]:
        for name in vars(base):
            if name.startswith("test_") and name not in vars(cls):
                setattr(cls, name, None)
del cls, base, name

if __name__ == "__main__":
    unittest.main()
