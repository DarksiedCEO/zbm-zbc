"""Round 5, design A: "fine" means that the next backup could be booked now. Every other state is ended by itself or told within twenty minutes, and it stays told."""
import itertools
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import could_book
import given_up
import self_open
import test_a_person_is_told as told
from owner_wire import MEMBERS, Refused, canonical

DAY, OTHER = told.DAY, "cold-" + "7" * 32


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

    def test_what_a_service_says(self):
        w = self.begin()
        states = {m: w.owners[m].view() for m in MEMBERS}
        self.assertIsNone(could_book.services(w.c, states))
        for change, word in (({"in_doubt": True}, "THE_SERVICE_IS_IN_DOUBT"), ({"fenced": True}, "THE_SERVICE_IS_IN_DOUBT"), ({"boot": "9" * 32}, "THE_SERVICE_IS_NOT_OPEN"), ({"phase": "CLOSED"}, "THE_SERVICE_IS_NOT_OPEN"), ({"child_pid": None}, "THE_SERVICE_IS_NOT_OPEN"),
                             ({"run": OTHER}, "THE_SERVICE_HAS_NOT_ENDED_ITS_LAST_BACKUP"), ({"last_success": {"run": OTHER}}, "THE_SERVICE_HAS_NOT_ENDED_ITS_LAST_BACKUP"), ({"operations": {"x": {"phase": "PENDING"}}}, "THE_SERVICE_HAS_NOT_ENDED_ITS_LAST_BACKUP")):
            self.assertEqual(could_book.services(w.c, {**states, "legal": {**states["legal"], **change}}), (word, "legal"))
        w.c.front.close()
        self.assertEqual(could_book.services(w.c, states), ("THE_ENTRANCE_IS_SHUT", None))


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
