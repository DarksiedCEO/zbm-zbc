"""Red team 30, what R30-REV-1, REV-2, NEM-1 and NEM-2 have in common: shut, nothing in doubt, and no command helps.

Everything that shuts the business happens here, one after the other and in every pair. Then the operator does what the text says and nothing else:
`repair reopen`; if an owner says that it is in doubt, that owner is deployed again first. All five have to be open, and the next backup has to begin."""
import contextlib
import io
import json
import os
import shutil
import signal
import time
import unittest
import warnings
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import child_log
import leftover
import given_up
import repair_cli
import self_open
from five_owners import RUN, InAWorld, wire
from owner_wire import MEMBERS, Refused, canonical

SUCCESS = {"run": "cold-" + "d" * 32, "catalog_sha256": "e" * 64, "catalog_snapshot": "f" * 64}


def killed(w):
    w.deploy("ledger")


def cleanly_stopped(w):
    with contextlib.suppress(Refused):  # an owner that is not open leaves no note
        w.deploy("seo", clean=True)
    w.deploy("seo")


def coordinator_restarts(w):
    w.coordinate()


def everything_restarts(w):
    w.deploy()
    w.coordinate()


def the_due_comes(w):
    w.due()


def a_day_goes_by(w):
    with w.observer.store() as s:
        s.observe(int(time.time()) + 100_000)
        s.observe(int(time.time()) + 100_000)


def a_backup_breaks(w):
    """At a stop that is not clean: a long log, a write without an answer, a crash."""
    w.owners["finance"].breaks = "stop"
    w.due()
    w.owners["finance"].breaks = None


def a_backup_fails_at(action, member="finance"):
    """Somebody breaks at this step; the ones before have done theirs."""
    def happens(w):
        w.b2 = {}
        w.owners[member].breaks = action
        w.due()
        w.owners[member].breaks = None
    happens.__name__ = "a_backup_fails_at_" + action
    return happens


def b2_does_not_answer(w):
    w.b2 = None
    w.due()


def the_observer_forgets(w):
    """Its volume is lost: a new one, armed for a due that has passed."""
    w.observer.close()
    shutil.rmtree(w.base / "observer")
    w.watch(int(time.time()) - 5)
    w.coordinate()


def a_reopening_breaks(w):
    w.owners["legal"].breaks = "start"
    w.reopen()
    w.owners["legal"].breaks = None


def a_reopening_breaks_late(w):
    w.owners["seo"].breaks = "publish"
    w.reopen()
    w.owners["seo"].breaks = None


def writes_were_cut_off(w):
    for path in ("seo/control/idle-rearm.json.tmp", "ledger/control/owner-state.tmp", "coordinator/idle-rearm.json.tmp", "coordinator/run.tmp", "coordinator/self-open.json.tmp", "coordinator/advance.json.tmp"):
        (w.base / path).write_text('{"half')
    everything_restarts(w)


def the_folders_fill(w):
    for m in MEMBERS:
        for i in range(1, 260):
            (w.owners[m].root / ("child-%d.log" % i)).write_text("x")
        for i in range(6):
            run = w.owners[m].layout.backup / ("cold-%032x" % i)
            (run / "sealed").mkdir(parents=True, exist_ok=True)


def it_opened_by_itself_too_often(w):
    look = self_open.SelfOpen(w.c)
    w.c.root.joinpath("self-open.json").write_text("nonsense")
    look.record()


def an_old_resume_was_left(w):
    """What `resume-originals` left behind before it became the same as `reopen`."""
    w.c.update(phase="RECOVERY_REQUIRED", original_recovery={"phase": "UNRESOLVED"})
    w.c.front.close()


HAPPENINGS = (killed, cleanly_stopped, coordinator_restarts, everything_restarts, the_due_comes, a_day_goes_by, a_backup_breaks, a_reopening_breaks, a_reopening_breaks_late, writes_were_cut_off, the_folders_fill,
              it_opened_by_itself_too_often, an_old_resume_was_left, b2_does_not_answer, the_observer_forgets, *(a_backup_fails_at(x) for x in ("close", "seal", "restart", "upload", "verify_remote", "cleanup", "retire")))


class Everything(InAWorld):
    def setUp(self):
        super().setUp()
        for module in (repair_cli, given_up):
            self.enterContext(patch.object(module, "time", NS(time=time.time, monotonic=time.monotonic, sleep=lambda s: time.sleep(s / 50))))

    def begin(self):
        """Its next backup is due since a moment."""
        return self.world(first_due=int(time.time()) - 5)

    def command(self, w, word="reopen", *more):
        """One command as a person gives it: OPENED, DONE or the reason, and what it printed. A command that refuses never leaves fewer services open than before."""
        before, out = [o.front.opened for o in w.owners.values()] + [w.c.front.opened], io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                v = repair_cli.operator_command(NS(call=lambda path, body: wire(w.c.catalog_status, path, body)), word, *more)
            said = "OPENED" if v.get("phase") == "DONE" else "DONE"
        except Refused as exc:
            said = str(exc)
            self.assertEqual([o.front.opened for o in w.owners.values()] + [w.c.front.opened], before, word)
        self.printed = [json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{")]
        return said

    def operator(self, w, word="reopen"):
        """The text: give `reopen`. It refuses and names another command: give that one, exactly as it was printed. An owner says in_doubt: deploy it again. Then `reopen` once more."""
        for _ in range(4):
            for o in w.owners.values():  # a new deployment of the image removes old logs (Owner.__init__)
                child_log.prune(o.root)
            if self.command(w, word) == "OPENED":
                return True
            if self.printed:
                _, name, run = self.printed[0]["comes_first"].split()
                self.assertEqual((name, run, self.command(w, name, run)), ("end-backup", w.c.doc["run"], "DONE"))
                continue
            w.deploy(*[m for m, o in w.owners.items() if o.fenced] or MEMBERS)
        return False

    def healthy(self, w, what):
        """Open, idle, a restart finds it open, a clean restart is healed without a person, and the next backup begins and shuts nothing."""
        self.assertTrue(w.all_open(), what)
        self.assertTrue(w.coordinate(), what)
        w.deploy("compliance", clean=True)
        w.c.root.joinpath("self-open.json").unlink(missing_ok=True)
        look = self_open.SelfOpen(w.c)
        self.assertEqual((look.look(), look.look()), ("SETTLES", "REOPENS"), what)
        w.c.repair_worker.join()
        self.assertEqual((look.look(), w.all_open()), ("FINE", True), what)
        with w.observer.store() as s:
            due = s.monitoring()["expected_due"]
        w.b2 = {}
        with self.on(due):
            self.assertEqual(w.due(), "ACCEPTED", what)
        good = w.c.doc["last_success"]
        self.assertEqual((w.c.doc["phase"], w.all_open(), w.c.doc.get("schedule"), {run for run, _ in w.b2}), ("OPEN", True, None, {good["run"]}), what)  # the whole backup, and only of its own run
        with w.observer.store() as s:
            self.assertEqual((s.current()["phase"], s.current()["run"], s.monitoring()["expected_due"]), ("COMPLETE", good["run"], due + 86400), what)
        for o in w.owners.values():
            self.assertLessEqual(len(list(o.layout.backup.iterdir())), 1, what)
            self.assertEqual(o.journal.doc["last_success"], good)

    def test_one_by_one(self):
        for one in HAPPENINGS:
            with self.subTest(one.__name__):
                w = self.begin()
                one(w)
                self.assertTrue(self.operator(w))
                self.healthy(w, one.__name__)

    def test_in_pairs(self):
        for i, one in enumerate(HAPPENINGS):
            for j, two in enumerate(HAPPENINGS):
                with self.subTest(one.__name__ + ", then " + two.__name__):
                    w = self.begin()
                    one(w)
                    two(w)
                    self.assertTrue(self.operator(w))
                    self.assertTrue(w.all_open())
                    if (i + j) % 3 == 0:  # the whole look, with a backup to its end, costs three times the rest
                        self.healthy(w, one.__name__ + ", then " + two.__name__)

    def test_a_kill_at_every_write_of_a_backup(self):
        """All six die at the same moment, at every write of any control file from the booking to the next free run."""
        phases = set()
        for n in range(1, 400):
            w = self.begin()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                pid = os.fork()
            if pid == 0:
                seen, real = [], os.replace

                def replace(a, b, *more, **kw):
                    seen.append(1)
                    if len(seen) == n:
                        os.kill(os.getpid(), signal.SIGKILL)
                    return real(a, b, *more, **kw)
                os.replace = replace
                try:
                    w.b2 = {}
                    w.due()
                finally:
                    os._exit(0)
            if not os.WIFSIGNALED(os.waitpid(pid, 0)[1]):
                break
            everything_restarts(w)
            phases.add(w.c.doc["phase"])
            self.assertEqual((w.all_open(), self_open.SelfOpen(w.c).look()[:11]), (False, "STAYS_SHUT_"))
            self.assertTrue(self.operator(w), n)
            self.healthy(w, n)
        self.assertGreater(n, 200)
        self.assertEqual(phases, {"OPEN", "CLOSING", "ALL_STOPPED_LOCKED", "SEALING", "ALL_SEALED", "PUBLISHING", "OPEN_SEALED", "UPLOADING", "REMOTE_VERIFIED", "CLEANING", "COMPLETE", "RETIRING", "RETIRED"})

    def test_a_backup_that_was_complete_counts(self):
        """The phases that need B2 are written by hand here: some owners know of the finished backup, some not yet."""
        proof = {k: SUCCESS[k] for k in ("catalog_sha256", "catalog_snapshot")}
        here = {**proof, "locator": {"set_id": RUN}}
        for phase in ("REMOTE_VERIFIED", "CLEANING", "COMPLETE", "RETIRING", "RETIRED"):
            with self.subTest(phase):
                w = self.begin()
                mine, late = {"run": RUN, **proof}, phase in ("RETIRING", "RETIRED")
                for m in MEMBERS if phase == "RETIRED" else ("ledger", "seo") if late else ():
                    j = w.owners[m].journal
                    j.doc = {**j.doc, "run": None, "operations": {}, "last_success": mine}
                    j.persist(j.doc)
                for name in ("completion.json", "advance.json", "catalog-" + RUN + ".json"):
                    (w.c.root / name).write_text("{}")
                w.c.update(phase=phase, catalog_proof=here, seals={}, schedule={"due": 1})
                everything_restarts(w)
                self.assertTrue(self.operator(w))
                known = {canonical(d.get("last_success")) for d in (w.c.doc, *(o.journal.doc for o in w.owners.values()))}
                self.assertEqual(known, {canonical(mine if phase in ("COMPLETE", "RETIRING", "RETIRED") else None)})
                self.assertEqual(sorted(p.name.split("-", 1)[1] for p in (w.c.root / "given-up").iterdir()), sorted(["advance.json", "completion.json"] + ([] if phase in ("COMPLETE", "RETIRING", "RETIRED") else ["catalog-" + RUN + ".json"])))

    def test_the_old_resume_commands_are_the_same_one(self):
        for word in ("resume-originals", "resume-sealed"):
            w = self.begin()
            a_backup_breaks(w)
            self.assertTrue(self.operator(w, word))
            self.healthy(w, word)

    def test_while_a_backup_runs_nobody_reopens(self):
        w = self.begin()
        with patch.object(w.c, "scheduled_worker", NS(is_alive=lambda: True), create=True):
            self.assertEqual(self.command(w), "coordinator busy")


class TheDue(Everything):
    def test_nothing_is_booked_unless_all_five_are_open(self):
        for happened in (killed, cleanly_stopped, a_reopening_breaks, a_reopening_breaks_late, writes_were_cut_off):
            w = self.begin()
            happened(w)
            self.assertNotEqual(w.due(), "ACCEPTED")
            self.assertEqual((w.c.doc.get("schedule"), w.c.observer.call("/status", {"kind": "monitor_status"})["current"], (w.c.root / "notifications").exists()), (None, None, False), happened.__name__)

    def test_a_refusal_before_anything_is_closed_is_taken_back(self):
        w = self.begin()
        with patch.object(w.c, "cycle", side_effect=Refused("backup headroom")):
            self.assertEqual(w.due(), "ACCEPTED")
        self.assertEqual((w.all_open(), set(w.c.doc) & {"schedule", "trigger_failure"}, self_open.SelfOpen(w.c).look()), (True, set(), "FINE"))
        with w.observer.store() as s:
            self.assertEqual((s.current()["phase"], [x["error"] for x in s.troubles(int(time.time()))]), ("GIVEN_UP", ["BACKUP_FAILED"]))
        self.healthy(w, "taken back")

    def test_the_clean_restart_a_second_before(self):
        """R30-S1."""
        w = self.begin()
        cleanly_stopped(w)
        w.deploy("seo")
        w.due()
        self.assertTrue(self.operator(w))


for name in ("test_one_by_one", "test_in_pairs", "test_a_kill_at_every_write_of_a_backup", "test_a_backup_that_was_complete_counts", "test_the_old_resume_commands_are_the_same_one", "test_while_a_backup_runs_nobody_reopens"):
    setattr(TheDue, name, None)
assert leftover.KEPT

if __name__ == "__main__":
    unittest.main()
