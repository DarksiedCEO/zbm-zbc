"""Red team 31: what has to outlive everything (the exact locator of the last good backup), and what must not stay in the way after the last write, a lost answer or an ended repair."""
import errno
import json
import os
import shutil
import signal
import unittest
import warnings
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import given_up
import last_good
import schedule_advance
import self_open
import test_a_person_is_told as told
import test_every_shut_state as walk
from owner_wire import MEMBERS, Refused, canonical


class Days(walk.Everything):
    def begin(self, good=True):
        w = super().begin()
        w.b2 = {}
        if good:
            self.assertEqual(self.day(w), "OPEN")
        return w

    def day(self, w):
        """The next due comes; the phase of the run after it."""
        with w.observer.store() as s:
            due = s.monitoring()["expected_due"]
        with self.on(due):
            said = w.due()
        return w.c.doc["phase"] if said == "ACCEPTED" else said

    def locator(self, w):
        good = w.c.doc["last_success"]
        v = last_good.load(w.c.root)
        self.assertEqual({k: v[k] for k in good}, good)
        self.assertEqual((v["locator"]["set_id"], v["locator"]["snapshot"]), (good["run"], good["catalog_snapshot"]))
        self.assertTrue(v["locator"]["members_sha256"] and v["locator"]["seals_sha256"])
        return v


for name in [n for n in dir(walk.Everything) if n.startswith("test_")]:
    setattr(Days, name, None)


class TheLocator(Days):
    def test_twelve_bad_days_of_either_kind(self):
        """R31-NEM-3: it stood in advance.json only, and nine files later it was gone."""
        for how in ("a failed upload, ended as the paper says", "refused before anything is shut"):
            w = self.begin()
            first = self.locator(w)
            for _ in range(12):
                if how.startswith("a failed"):
                    w.b2 = None
                    self.assertEqual(self.day(w), "FAILED")
                    self.assertTrue(self.operator(w))
                else:
                    with patch.object(w.c, "cycle", side_effect=Refused("backup headroom")):
                        self.assertEqual(self.day(w), "OPEN")
            walk.everything_restarts(w)
            self.assertTrue(self.operator(w))
            self.assertEqual((self.locator(w), len(list((w.c.root / "given-up").iterdir()))), (first, 8))
            w.b2 = {}
            self.assertEqual(self.day(w), "OPEN")
            self.assertNotEqual(self.locator(w), first)  # only a newer good one replaces it

    def test_a_volume_from_before_this_file(self):
        for moved in (False, True):
            w = self.begin()
            before = self.locator(w)
            if moved:
                w.deploy("seo")
                self.assertTrue(self.operator(w))
                self.assertFalse((w.c.root / "advance.json").exists())
            (w.c.root / last_good.NAME).unlink()
            self.assertTrue(w.coordinate())
            self.assertEqual(self.locator(w), before)

    def test_if_nothing_holds_it_that_is_said(self):
        w = self.begin()
        for n in (last_good.NAME, "advance.json"):
            (w.c.root / n).unlink()
        w.coordinate()
        look = self_open.SelfOpen(w.c)
        self.assertEqual((look.look(), look.standing.told["word"], w.all_open()), ("FINE", "GOOD_LOCATOR_NOT_KNOWN", True))
        self.assertEqual(self.day(w), "OPEN")
        look.look()
        self.assertEqual(look.standing.told["word"], "FINE")

    def test_an_older_or_unfinished_one_replaces_nothing(self):
        w = self.begin()
        now = self.locator(w)
        doc = {"run": "cold-" + "9" * 32, "phase": "COMPLETE", "schedule": {"due": now["due"] - 86400}, "catalog_proof": {**{k: now[k] for k in ("locator", "catalog_sha256", "catalog_snapshot")}}}
        last_good.keep(w.c.root, doc)
        last_good.keep(w.c.root, {**doc, "phase": "FAILED", "schedule": {"due": now["due"] + 86400}})
        self.assertEqual(self.locator(w), now)

    def test_a_copy_that_is_proved_but_not_counted_keeps_its_place_in_the_record(self):
        w = self.begin()
        good = self.locator(w)
        w.owners["seo"].breaks = "cleanup"
        self.assertEqual(self.day(w), "FAILED")
        w.owners["seo"].breaks = None
        self.assertEqual(self.command(w, "end-backup", w.c.doc["run"]), "DONE")
        record = given_up.records(w.c.root)[-1]
        self.assertEqual((record["complete"], record["in_doubt"], record["locator"]["set_id"], self.locator(w)), (False, ["seo:cleanup"], record["run"], good))

    def test_only_what_is_in_doubt_is_called_so(self):
        """R31-NEM-5: a complete copy had seventeen steps in doubt, because an owner that is done forgets them."""
        w = self.begin(good=False)
        w.owners["seo"].breaks = "retire"
        self.day(w)
        w.owners["seo"].breaks = None
        lost = next(v for v in w.c.doc["receipts"].values() if (v["body"].get("member"), v["body"]["action"]) == ("ledger", "retire"))
        self.assertEqual(lost["phase"], "DONE")
        lost["phase"] = "PENDING"  # its answer never came, but the Ledger names this run as its last good one
        self.assertEqual(self.command(w, "end-backup", w.c.doc["run"]), "DONE")
        record = given_up.records(w.c.root)[-1]
        self.assertEqual((record["complete"], record["in_doubt"]), (True, ["seo:retire"]))
        self.assertTrue(self.operator(w))
        self.locator(w)


class TheLastWrite(Days):
    def test_only_the_coordinator_is_cut_off(self):
        """R31-NEM-4 and R31-REV-1: between run.json and the word DONE. The owners go on, so nobody is needed."""
        for back in (0, 1):
            w = self.begin(good=False)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                pid = os.fork()
            if pid == 0:
                real, seen = os.replace, []

                def replace(a, b, *more, **kw):
                    if str(b).endswith("advance.json"):
                        seen.append(1)
                        if len(seen) == 2:
                            os.kill(os.getpid(), signal.SIGKILL)
                    return real(a, b, *more, **kw)
                os.replace = replace
                try:
                    self.day(w)
                finally:
                    os._exit(9)
            self.assertTrue(os.WIFSIGNALED(os.waitpid(pid, 0)[1]))
            self.assertEqual(json.loads((w.c.root / "advance.json").read_text())["phase"], "PENDING")
            if back:
                walk.everything_restarts(w)
                self.assertTrue(self.operator(w))
            else:  # cut off just before that write began. The owners of this process know nothing of the child: their files are read again, as if they had lived on
                (w.c.root / "advance.json.tmp").unlink()
                for m in MEMBERS:
                    o = w.owners[m]
                    o.journal.doc = json.loads(o.journal.path.read_bytes())
                self.assertTrue(w.coordinate())
            self.assertEqual([self.day(w) for _ in range(3)], ["OPEN"] * 3)
            self.assertTrue(w.coordinate())

    def fails(self, name, *which):
        """These publications of this file find no room; the program lives on."""
        real, seen = os.replace, []

        def replace(a, b, *more, **kw):
            if str(b).endswith("coordinator/" + name):
                seen.append(1)
                if len(seen) in which:
                    raise OSError(errno.ENOSPC, "No space left on device")
            return real(a, b, *more, **kw)
        return patch("os.replace", replace)

    def phase(self, w):
        return json.loads((w.c.root / "advance.json").read_text())["phase"]

    def test_it_fails_and_the_program_lives_on(self):
        for restarts in (False, True):
            with self.subTest(a_service_restarts_too=restarts):
                w = self.begin()
                with self.fails("advance.json", 2):  # once: made good at once
                    self.assertEqual((self.day(w), self.phase(w)), ("OPEN", "DONE"))
                with self.fails("advance.json", 2, 3):  # again when it is made good
                    self.day(w)
                self.assertEqual((self.phase(w), w.c.doc["phase"], w.c.doc["receipts"]), ("PENDING", "OPEN", {}))
                if restarts:  # one word was missing, no more: it is written, and what is shut is told
                    w.deploy("seo")
                    look = self_open.SelfOpen(w.c)
                    self.assertEqual((look.look(), look.look(), self.phase(w)), ("BOOKING_TAKEN_BACK", "STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER", "DONE"))
                    self.assertTrue(self.operator(w))
                else:
                    self.assertEqual((self_open.SelfOpen(w.c).look(), self.phase(w)), ("BOOKING_TAKEN_BACK", "DONE"))
                self.assertTrue(w.all_open())
                self.assertEqual([self.day(w) for _ in range(2)], ["OPEN"] * 2)

    def test_a_next_run_that_was_never_published_is_not_called_done(self):
        w = self.begin()
        with patch.object(schedule_advance, "remove_exact", side_effect=Refused("cut off")):  # advance.json says PENDING, run.json is still the old one
            self.day(w)
        self.assertEqual((self.phase(w), w.c.doc["phase"]), ("PENDING", "RETIRED"))
        schedule_advance.settle(w.c)
        self.assertEqual(self.phase(w), "PENDING")

    def test_the_last_write_of_a_repaired_backup(self):
        w = self.begin()
        folder = w.c.root / "repair-archives" / ("cold-" + "8" * 32)
        folder.mkdir(parents=True)
        (folder / "repaired-retirement.json").write_bytes(canonical({"phase": "ACKNOWLEDGED", "new": {"run": w.c.doc["run"]}}))
        self.assertTrue(w.coordinate())
        self.assertEqual((json.loads((folder / "repaired-retirement.json").read_text())["phase"], self.day(w)), ("DONE", "OPEN"))

    def test_one_that_is_not_published_is_not_called_done(self):
        w = self.begin()
        folder = w.c.root / "repair-archives" / ("cold-" + "8" * 32)
        folder.mkdir(parents=True)
        (folder / "repaired-retirement.json").write_bytes(canonical({"phase": "ACKNOWLEDGED", "new": {"run": "cold-" + "7" * 32}}))
        w.coordinate()
        self.assertEqual(json.loads((folder / "repaired-retirement.json").read_text())["phase"], "ACKNOWLEDGED")


class TheEndOfAWholeBackup(told.Sitting):
    """R34-SPL-3, BLA-3: the copy is proved. Its last steps are asked again until they are done; nobody has to end it."""

    def test_a_silence_or_a_write_that_fails_right_after_it_is_retired(self):
        for fault in ("silence", "write"):
            with self.subTest(fault):
                w = self.begin(due_in=60)
                self.now += 60
                publish, away, real = w.c.completion.publish, [True], w.c.clients["seo"].call
                if fault == "silence":
                    w.c.completion.publish = lambda *a: (_ for _ in ()).throw(Refused("control outcome unavailable")) if away else publish(*a)
                else:
                    import scheduled_completion
                    write = scheduled_completion.publish
                    self.enterContext(patch.object(scheduled_completion, "publish", lambda *a, **k: (_ for _ in ()).throw(OSError(5, "disk")) if away else write(*a, **k)))
                self.assertEqual(w.due(), "ACCEPTED")
                self.assertEqual(w.c.doc["phase"], "RETIRED")
                self.look.look()
                away.clear()
                self.now += 60
                self.look.look()
                self.look.look()
                with w.observer.store() as s:
                    self.assertEqual((s.current()["phase"], self.look.said, w.c.doc["phase"]), ("COMPLETE", "FINE", "OPEN"))
                self.assertTrue(real and w.c.doc["last_success"])

    def test_its_due_gets_another_date_meanwhile(self):
        """Made under a clock three days ahead; one service is away for longer than the observer waits before it puts the date right."""
        w = self.begin(due_in=60)
        right = self.now
        self.now += 3 * 86400
        self.now = self.due()
        real, away = w.c.clients["seo"].call, [True]

        def call(path, body):
            if away and body.get("action") == "metadata-retire":
                raise Refused("control outcome unavailable")
            return real(path, body)
        w.c.clients["seo"].call = call
        self.assertEqual(w.due(), "ACCEPTED")
        self.now = right + 300
        self.go(3600)
        away.clear()
        self.go(1800)
        self.assertEqual((self.look.said, w.c.doc["phase"]), ("FINE", "OPEN"))


class AVolumeThatWasPutBack(Days):
    def old(self, reopenings):
        w = self.begin()
        shutil.copytree(w.c.root, w.base / "copy")
        for _ in range(reopenings):
            w.deploy("seo")
            self.assertTrue(self.operator(w))
        w.end()
        shutil.rmtree(w.c.root)
        shutil.copytree(w.base / "copy", w.c.root)
        w.c = None
        w.deploy()
        w.coordinate()
        return w

    def test_to_before_any_number_of_reopenings(self):
        """R31-REV-4."""
        for n in (1, 2, 5):
            w = self.old(n)
            self.assertTrue(self.operator(w), n)
            self.healthy(w, n)

    def test_not_if_the_owners_do_not_agree_or_a_backup_was_finished_since(self):
        w = self.old(2)
        j = w.owners["legal"].journal
        j.persist({**j.doc, "number": j.doc["number"] + 1})
        self.assertEqual(self.command(w), "THE_VOLUMES_DO_NOT_FIT_TOGETHER_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST")
        w = self.begin()
        shutil.copytree(w.c.root, w.base / "copy")
        self.assertEqual(self.day(w), "OPEN")
        w.end()
        shutil.rmtree(w.c.root)
        shutil.copytree(w.base / "copy", w.c.root)
        w.c = None
        w.deploy()
        w.coordinate()
        self.assertEqual(self.command(w), "THE_VOLUMES_DO_NOT_FIT_TOGETHER_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST")


class ABookingThatBeganNothing(Days):
    def lose(self, w, action, answer_only, times=1):
        real, n = w.c.observer.call, []

        def call(path, body):
            if path == "/submit" and body.get("action") in action and len(n) < times:
                n.append(1)
                if answer_only:
                    real(path, body)
                raise Refused("control outcome unavailable")
            return real(path, body)
        w.c.observer = NS(member="observer", call=call)

    def test_a_lost_request_or_answer_is_taken_back(self):
        """R31-REV-5."""
        for action, answer_only, times in ((("started",), False, 1), (("started",), True, 1), (("started", "failed", "given-up"), False, 3), (("started", "failed", "given-up"), True, 3)):
            with self.subTest(action, answer_only=answer_only):
                w = self.begin()
                self.lose(w, action, answer_only, times)
                self.day(w)
                look = self_open.SelfOpen(w.c)
                looks = [look.look() for _ in range(4)]
                self.assertEqual((looks[-1], w.all_open(), w.c.doc.get("schedule")), ("FINE", True, None))
                self.assertTrue(w.coordinate())
                self.assertEqual(self.day(w), "OPEN")

    def test_a_restart_right_after_the_booking(self):
        w = self.begin()
        w.c.bind_schedule(5)
        self.assertFalse(w.coordinate())
        look = self_open.SelfOpen(w.c)
        self.assertEqual(([look.look() for _ in range(3)], w.all_open()), (["BOOKING_TAKEN_BACK", "FOUND_OPEN", "FINE"], True))
        self.assertEqual(self.day(w), "OPEN")


class AnEndedRepair(Days):
    def test_does_not_stop_a_later_opening_by_itself(self):
        """R31-REV-6."""
        w = self.begin()
        w.b2 = None
        self.day(w)
        run = w.c.doc["run"]
        record = NS(check=lambda: None, read=lambda: {"identity": {"run": run}, "repair": {"phase": "UNRESOLVED"}})
        w.owners["legal"].repairs.records["x"] = record
        self.assertTrue(self.operator(w))
        w.deploy("seo", clean=True)
        self.assertEqual(w.reopen("ITSELF"), "OPENED")
        w.owners["legal"].repairs.records["x"] = NS(check=lambda: None, read=lambda: {"identity": {"run": w.owners["legal"].journal.doc["run"]}, "repair": {"phase": "UNRESOLVED"}})
        w.deploy("seo", clean=True)
        self.assertEqual(w.reopen("ITSELF"), "unresolved repair remains")


if __name__ == "__main__":
    unittest.main()
