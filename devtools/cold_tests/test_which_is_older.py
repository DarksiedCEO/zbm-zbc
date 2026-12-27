"""Round 5, design B: one number that only grows says which of the six volumes is older. And a reopening of all five in its order, cut off anywhere."""
import itertools
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import coordinator_rearm as rearm
import could_book
import idle_rearm
import test_every_shut_state as walk
from owner_wire import MEMBERS, Refused

DAY = 86400


def said(doc, last, numbers, by="PERSON"):
    try:
        return idle_rearm.floor({"number": doc}, last, dict(zip(MEMBERS, numbers)), by)
    except Refused as exc:
        return {idle_rearm.OLDER: "OLDER", idle_rearm.FIT: "FIT", idle_rearm.COORDINATOR: "COORDINATOR"}[str(exc)], getattr(exc, "member", None)


class TheRule(unittest.TestCase):
    def test_the_table(self):
        broke = {"phase": "UNKNOWN", "floor": 5, "number": 9}
        for doc, last, numbers, person, itself in (
                (5, None, [5] * 5, 5, 5), (0, None, [0] * 5, 0, 0),
                (5, None, [5, 5, 4, 5, 5], ("OLDER", "legal"), None), (5, None, [1, 2, 3, 4, 4], ("OLDER", ",".join(MEMBERS)), None), (5, None, [4, 5, 5, 5, 9], ("OLDER", "ledger"), None),
                (5, None, [9] * 5, 9, ("COORDINATOR", None)), (5, None, [5, 9, 9, 9, 9], ("FIT", None), None), (5, None, [8, 9, 9, 9, 9], ("FIT", None), None),
                (5, broke, [5, 9, 5, 9, 5], 5, 5), (5, broke, [9] * 5, 5, 5), (5, broke, [7, 9, 5, 5, 5], 5, 5), (5, broke, [4, 9, 9, 9, 9], ("OLDER", "ledger"), None),
                (5, broke, [12] * 5, 12, ("COORDINATOR", None)),  # an older coordinator that itself holds an attempt that broke off
                (5, broke, [9, 12, 12, 12, 12], ("FIT", None), None),
                (9, {**broke, "phase": "UNKNOWN"}, [9] * 5, 9, 9), (9, broke, [5, 9, 9, 9, 9], ("OLDER", "ledger"), None),  # run.json has it already, only the word DONE is missing
                (9, {**broke, "phase": "DONE"}, [9] * 5, 9, 9),
                (0, None, [0, 0, 0, 0, 1_798_000_000], ("FIT", None), None), (0, None, [1_798_000_000] * 5, 1_798_000_000, ("COORDINATOR", None))):  # after a recovery all six say 0
            self.assertEqual((said(doc, last, numbers), said(doc, last, numbers, "ITSELF")), (person, person if itself is None else itself), (doc, last, numbers))

    def test_no_clock_makes_it_stand_still_or_fall(self):
        doc = {"schema": 1, "phase": "OPEN", "run": walk.RUN, "boots": dict.fromkeys(MEMBERS, "1" * 32), "receipts": {}, "seals": {}, "barrier": None, "number": 0}
        last, seen, now = None, [], 1_800_000_000
        for clock in (now, now + 60, now - DAY, 0, now + 365 * DAY, now + 120, now + 180, now + 366 * DAY):
            v = idle_rearm.intent(doc, last, {m: {"boot": "2" * 32, "number": doc["number"]} for m in MEMBERS}, "PERSON", clock)
            seen.append(v["number"])
            doc, last = {**doc, "number": v["number"]}, {**v, "phase": "DONE"}
        self.assertEqual(seen, sorted(set(seen)))
        self.assertEqual((seen[0], seen[1], seen[2], seen[4], seen[5]), (now, now + 60, now + 61, now + 365 * DAY, now + 365 * DAY + 1))

    def test_no_number_comes_twice_after_all_six_were_put_back(self):
        doc = {"schema": 1, "phase": "OPEN", "run": walk.RUN, "boots": dict.fromkeys(MEMBERS, "1" * 32), "receipts": {}, "seals": {}, "barrier": None, "number": 100}
        states = {m: {"boot": "2" * 32, "number": 100} for m in MEMBERS}
        self.assertLess(idle_rearm.intent(doc, None, states, "PERSON", 5000)["number"], idle_rearm.intent(doc, None, states, "PERSON", 5001)["number"])

    def test_a_strange_number_is_no_number(self):
        for x in ("5", -1, None, True, 2 ** 61, 1.5):
            with self.assertRaises(Refused):
                idle_rearm.of({"number": x})


class SixVolumes(walk.Everything):
    def putback(self, w, copies):
        """These folders come back; everything is deployed again, as after such a repair."""
        w.end()
        for o in w.owners.values():
            o.journal.close()
            o.release_guard()
            o.journal.close = lambda: None
        for name, copy in copies.items():
            here = w.base / name / "control" if name in MEMBERS else w.base / name
            shutil.rmtree(here)
            shutil.copytree(copy, here)
        w.c = None
        w.deploy()
        w.coordinate()

    def save(self, w, to, *names):
        out = {}
        for name in names or (*MEMBERS, "coordinator"):
            out[name] = Path(to) / name
            shutil.copytree(w.owners[name].root if name in MEMBERS else w.c.root, out[name])
        return out

    def test_every_number_of_services_from_any_moment_before(self):
        """R33-REV-3 and 4: one to five of them, each of another moment. Refused, named, and what was open stays open; the newer ones back: open."""
        with tempfile.TemporaryDirectory() as d:
            w = self.begin()
            old = {}
            for i, m in enumerate(MEMBERS):
                w.deploy("seo")
                self.assertTrue(self.operator(w))
                old.update(self.save(w, Path(d) / str(i), m))
            w.deploy("seo")
            self.assertTrue(self.operator(w))
            new = self.save(w, Path(d) / "new")
            for n in range(1, 6):
                for who in list(itertools.combinations(MEMBERS, n))[:4]:
                    with self.subTest(who):
                        self.putback(w, {**new, **{m: old[m] for m in who}})
                        self.assertEqual((self.command(w), w.c.why_shut["member"]), ("THE_VOLUME_IS_NOT_OF_THE_LAST_REOPENING_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST", ",".join(m for m in MEMBERS if m in who)))
            self.putback(w, new)
            self.assertTrue(self.operator(w))
            self.healthy(w, "the newer ones")

    def test_all_six_of_one_moment(self):
        with tempfile.TemporaryDirectory() as d:
            w = self.begin()
            w.deploy("seo")
            self.assertTrue(self.operator(w))
            old = self.save(w, Path(d) / "old")
            for _ in range(2):
                w.deploy("seo")
                self.assertTrue(self.operator(w))
            self.putback(w, old)
            self.assertTrue(self.operator(w))
            self.healthy(w, "all six")

    def test_an_older_coordinator_whose_reopening_is_cut_off_anywhere(self):
        """R33-REV-1: after any answer of any owner the coordinator is gone, twice in a row; then one command opens."""
        for older in (True, False):
            for cut in range(1, 60):
                with self.subTest(older=older, cut=cut), tempfile.TemporaryDirectory() as d:
                    w = self.begin()
                    w.deploy("seo")
                    self.assertTrue(self.operator(w))
                    old = self.save(w, d, "coordinator")
                    if older:
                        w.deploy("seo")
                        self.assertTrue(self.operator(w))
                        self.putback(w, old)
                    ended = []
                    for again in (cut, max(1, cut // 2)):
                        w.deploy("seo")
                        ended.append(self.cut_off(w, again))
                        w.coordinate()
                    self.assertTrue(self.operator(w), (older, cut))
                    self.assertTrue(w.all_open())
                    self.assertEqual({o.journal.doc["number"] for o in w.owners.values()}, {w.c.doc["number"]})
                if ended[0]:
                    break
            self.assertGreater(cut, 25)

    def cut_off(self, w, n):
        """The coordinator dies after n effects of owners; True: it was through before."""
        class Gone(BaseException):
            pass
        done, real = [], dict(w.c.clients)

        def client(m):
            def call(path, body):
                if len(done) >= n:
                    raise Gone
                out = real[m].call(path, body)
                if path == "/rearm":
                    done.append(m)
                return out
            return NS(call=call)
        w.c.clients = {m: client(m) for m in MEMBERS}
        try:
            rearm.run(w.c, "PERSON")
            return True
        except Gone:
            for o in w.owners.values():  # the owners live on and end what they were told; a process that has ended writes nothing any more
                if o.worker:
                    o.worker.join(10)
            return False

    def test_the_order_of_a_reopening(self):
        """Locked before anything is bound, all proved before one is published; the entrance is shut meanwhile."""
        w = self.begin()
        w.deploy("seo")
        seen, real = [], rearm.call

        def call(c, m, action, v):
            self.assertFalse(c.front.opened)
            disk = rearm.load(c)
            if action == "bind":
                self.assertEqual(set(disk["locks"]), set(MEMBERS))
            if action == "publish":
                self.assertEqual(set(disk["verified"]), set(MEMBERS))
            seen.append((m, action))
            return real(c, m, action, v)
        with patch.object(rearm, "call", call):
            self.assertEqual(w.reopen(), "OPENED")
        self.assertEqual([m for m, a in seen if a == "lock"], ["seo", "finance", "compliance", "legal", "ledger"])
        self.assertEqual([m for m, a in seen if a == "start"][0], "ledger")

    def test_an_owner_older_than_the_beginning_of_a_broken_chain(self):
        """The coordinator came back at 1, all five stood at 5, and a reopening by a person (6) broke off. Then one volume of 3 comes: newer than the coordinator's file, older than the five were."""
        last = {"phase": "UNKNOWN", "floor": 5, "number": 6}
        for number, fits in ((5, True), (6, True), (3, False), (1, False), (7, False)):
            with self.subTest(number=number):
                numbers = {**{m: 5 for m in MEMBERS}, "seo": number}
                if fits:
                    self.assertEqual(idle_rearm.floor({"number": 1}, last, numbers, "PERSON"), 5)
                else:
                    with self.assertRaises(Refused) as e:
                        idle_rearm.floor({"number": 1}, last, numbers, "PERSON")
                    self.assertEqual(str(e.exception), idle_rearm.OLDER if number < 5 else idle_rearm.FIT)

    def test_a_coordinator_of_before_a_reopening_for_which_nobody_was_deployed(self):
        """R34-REV-1: the boots still fit, only the numbers do not. It is not taken for well, and a person's reopen opens."""
        w = self.begin()
        old = {p: p.read_bytes() for p in w.c.root.rglob("*") if p.is_file() and p.name != "coordinator.lock"}
        self.assertEqual(w.reopen(), "OPENED")
        w.end()
        for p in [p for p in w.c.root.rglob("*") if p.is_file() and p.name != "coordinator.lock"]:
            p.unlink()
        for p, raw in old.items():
            p.write_bytes(raw)
        w.c = None
        word = "THE_VOLUME_OF_THE_COORDINATOR_IS_OLDER_THAN_THE_SERVICES_REPAIR_REOPEN"
        self.assertEqual((w.coordinate(), w.c.last_word), (False, "STAYS_SHUT_" + word))
        w.c.front.open()
        states = {m: o.view() for m, o in w.owners.items()}
        with w.observer.store() as s:
            view = {"monitoring": s.monitoring(), "current": s.current()}
        self.assertEqual(could_book.could_book(w.c, states, view), (word, None))
        self.assertEqual((w.due() == "ACCEPTED", w.all_open()), (False, True))
        self.assertEqual((self.command(w), w.all_open()), ("OPENED", True))
        self.assertIsNone(could_book.could_book(w.c, {m: o.view() for m, o in w.owners.items()}, view))

    def test_the_old_commands_are_gone(self):
        w = self.begin()
        for word in ("rearm-idle", "resume-originals", "resume-sealed", "finish-advance"):
            self.assertEqual(self.command(w, word), "fixed command required")
            with self.assertRaises(Refused):
                w.c.catalog_status("/repair", {"command": word})
        self.assertTrue(w.all_open())


for name in [n for n in dir(walk.Everything) if n.startswith("test_")]:
    setattr(SixVolumes, name, None)
del name

if __name__ == "__main__":
    unittest.main()
