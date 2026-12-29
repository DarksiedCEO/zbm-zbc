"""`repair end-backup <run>`: it writes down what a broken backup left, and nothing is opened by forgetting it. And what happens when a reopening itself breaks."""
import errno
import fcntl
import os
import signal
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import given_up
import owner_rearm
import self_open
import test_every_shut_state as walk
from five_owners import RUN
from owner_wire import MEMBERS, Refused


class Person(walk.Everything):
    """The helpers of the other file; its tests are not run again here."""

    def failed(self, stage="upload"):
        w = self.begin()
        walk.a_backup_fails_at(stage)(w)
        return w

    def dies(self, work, n, only=""):
        """work in a process of its own that is killed at its n-th publication of a control file."""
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
                work()
            finally:
                os._exit(0)
        return os.WIFSIGNALED(os.waitpid(pid, 0)[1])


for name in [n for n in dir(walk.Everything) if n.startswith("test_")]:
    setattr(Person, name, None)


class TheEnd(Person):
    def test_a_copy_that_was_begun_comes_first_and_is_never_forgotten(self):
        for stage, member, doubt in (("seal", "finance", None), ("restart", "legal", []), ("upload", "finance", ["finance:upload"]), ("cleanup", "seo", ["seo:cleanup"])):
            with self.subTest(stage):
                w = self.begin()
                walk.a_backup_fails_at(stage, member)(w)
                run = w.c.doc["run"]
                if stage == "seal":
                    self.assertEqual(self.command(w, "end-backup", run), "DONE")
                    self.assertIn("finance:seal", given_up.records(w.c.root)[0]["in_doubt"])
                    continue
                self.assertEqual((self.command(w), self.printed), ("a copy was begun; repair end-backup comes first", [{"comes_first": "repair end-backup " + run}]))
                self.assertEqual((self.command(w, "end-backup", "cold-" + "9" * 32), given_up.records(w.c.root), w.c.doc.get("ended")), ("this is not the run of the coordinator", [], None))
                self.assertEqual((self.command(w, "end-backup"), given_up.records(w.c.root), w.c.doc.get("ended")), ("DONE", [], None))  # without the number it only shows
                self.assertEqual((self.command(w, "end-backup", run), self.printed[0]["writes_down"]["in_doubt"]), ("DONE", doubt))
                self.assertEqual((given_up.records(w.c.root)[0]["in_doubt"], given_up.records(w.c.root)[0]["run"]), (doubt, run))
                self.assertTrue(self.operator(w))
                self.assertEqual(given_up.records(w.c.root)[0]["in_doubt"], doubt)  # kept for good
                self.assertNotIn("last_success", w.c.doc)  # and not counted as good
                self.healthy(w, stage)

    def asked(self, w, **body):
        """The submit, and what the status says when that work is over."""
        w.c.catalog_status("/repair", {"command": "end-backup", "run": w.c.doc["run"], "shown": None, **body})
        if w.c.repair_worker:
            w.c.repair_worker.join(60)
        return w.c.catalog_status("/repair-status", {"command": "end-backup"})

    def test_the_next_command_is_taken_at_once(self):
        """The coordinator's rerun of round 6: DONE was said while the thread that did it still stood, and the reopen after it heard "coordinator busy"."""
        real = threading.Thread

        class Slow(real):
            def run(self):
                super().run()
                time.sleep(.4)
        for commands in (("end-backup", "reopen", "reopen"), ("end-backup", "end-backup", "reopen")):
            w = self.failed()
            run = w.c.doc["run"]
            with patch.object(threading, "Thread", Slow):
                for word in commands:
                    self.assertIn(self.command(w, word, *([run] if word == "end-backup" else [])), ("DONE", "OPENED"), commands)
                    if word == "end-backup":
                        self.assertFalse(w.c.repair_worker.is_alive())
            self.assertTrue(w.all_open())

    def test_what_a_backup_and_its_way_back_write_fits_into_what_was_kept_for_it(self):
        """R35-NEM-1, BLA-1: the room that could_book asks for beside the needs of a reopening."""
        for stage in ("seal", "upload", "cleanup", "retire"):
            with self.subTest(stage):
                w = self.begin()
                count = lambda: (len(list(w.c.root.rglob("*"))), sum(p.stat().st_size for p in w.c.root.rglob("*") if p.is_file()))  # noqa: E731
                before = count()
                walk.a_backup_fails_at(stage)(w)
                self.assertTrue(self.operator(w))
                after = count()
                self.assertTrue(after[0] - before[0] <= 16 and after[1] - before[1] < 200_000, (before, after))

    def test_a_worker_that_does_not_end_is_busy(self):
        w = self.failed()
        stop = threading.Event()
        w.c.repair_worker = threading.Thread(target=stop.wait)
        w.c.repair_worker.start()
        for path, body in (("/repair", {"command": "reopen", "after": 0}), ("/repair", {"command": "end-backup", "run": w.c.doc["run"], "shown": None}), ("/repair", {"command": "retry-upload", "run": w.c.doc["run"], "incident_sha256": "0" * 64}), ("/repair", {"command": "finish-repaired-run"})):
            began = time.monotonic()
            with self.assertRaisesRegex(Refused, "busy|active"):
                w.c.catalog_status(path, body)
            self.assertTrue(1.5 < time.monotonic() - began < 2.8, body)  # below the 3 s in which the caller wants its answer
        stop.set()
        w.c.repair_worker.join()

    def test_an_owner_takes_the_next_step_while_the_thread_of_the_last_one_ends(self):
        """After the shutting such a refusal would have left all five shut."""
        import owner
        w_root = Path(self.enterContext(tempfile.TemporaryDirectory()))  # a control folder without a restore
        for phase, taken in (("DONE", True), ("PENDING", False)):
            with self.subTest(phase):
                asked = []
                t = threading.Thread(target=time.sleep, args=(.4,))
                t.start()
                o = NS(mutex=threading.RLock(), member="seo", boot="b", leaving=False, fenced=False, worker=t, repairs=NS(worker=None, resolved=dict), view=lambda op=None: {}, visible_operations=dict, token="c" * 64, root=w_root,
                       journal=NS(recovered=False, doc={"operations": {"x": {"phase": phase}}}, begin=lambda *a, **k: asked.append(a) and False))
                body = {"member": "seo", "boot": "b", "run": RUN, "action": "stop", "operation": RUN + ":seo:stop:1"}
                if taken:
                    with patch.object(owner, "Client", lambda *a: NS(call=lambda p, b: {"waits": b == {"kind": "order-permit", "order": body}})):
                        self.assertEqual(owner.Owner.dispatch(o, "/submit", body), {})
                else:
                    with self.assertRaisesRegex(Refused, "operation active"):
                        owner.Owner.dispatch(o, "/submit", body)
                self.assertEqual(len(asked), int(taken))
                t.join()

    def test_the_day_counts_as_not_backed_up(self):
        w = self.failed()
        self.command(w, "end-backup", w.c.doc["run"])
        with w.observer.store() as s:
            self.assertEqual((s.current()["phase"], [x["error"] for x in s.troubles(int(time.time()))]), ("GIVEN_UP", ["BACKUP_FAILED"]))

    def test_while_something_may_still_be_going_on(self):
        w = self.failed()
        run = w.c.doc["run"]
        for m in MEMBERS:
            real = w.c.clients[m]
            w.c.clients[m] = NS(call=lambda p, b, real=real: {**real.call(p, b), "busy": True})
            self.assertEqual(self.command(w, "end-backup", run), "OWNER_ACTIVE")
            w.c.clients[m] = NS(call=lambda p, b, real=real: (_ for _ in ()).throw(Refused("control outcome unavailable")))
            self.assertEqual(self.command(w, "end-backup", run), "CONTROL_OUTCOME_UNAVAILABLE")
            w.c.clients[m] = real
        for busy in ({"normal_active": True}, {"scheduled_worker": NS(is_alive=lambda: True)}, {"repair_worker": NS(is_alive=lambda: True)}):
            with patch.multiple(w.c, create=True, **busy):
                self.assertEqual(self.command(w, "end-backup", run), "coordinator busy")
        self.assertEqual((given_up.records(w.c.root), w.c.doc.get("ended")), ([], None))

    def test_killed_at_any_write_the_same_command_finishes_it(self):
        for n in range(1, 20):
            w = self.failed()
            run = w.c.doc["run"]
            if not self.dies(lambda w=w, run=run: self.command(w, "end-backup", run), n):
                break
            w.coordinate()
            self.assertEqual((self.command(w, "end-backup", run), len(given_up.records(w.c.root)), w.c.doc["ended"]["run"]), ("DONE", 1, run))
            self.assertTrue(self.operator(w))
        self.assertGreater(n, 2)

    def test_twice_and_after_it_no_other_command_for_that_run(self):
        w = self.failed()
        run = w.c.doc["run"]
        first = self.asked(w)
        self.assertEqual((first["ended"], first["error"], given_up.records(w.c.root)), (None, None, []))  # shown, nothing written
        self.assertEqual(self.asked(w, shown="0" * 64)["error"], {"reason": "WHAT_WAS_SHOWN_HAS_CHANGED", "member": None})
        with self.assertRaisesRegex(Refused, "fixed end-backup command"):
            self.asked(w, run="cold-" + "9" * 32)
        self.assertEqual((given_up.records(w.c.root), w.c.doc.get("ended")), ([], None))
        digest = given_up.digest(first["shown"])
        done = self.asked(w, shown=digest)
        self.assertEqual((done["ended"]["run"], self.asked(w, shown=digest)["ended"]), (run, done["ended"]))
        self.assertEqual(self.command(w, "end-backup", run), "DONE")
        with self.assertRaisesRegex(Refused, "this backup was ended"):
            w.c.command("finance", "upload")
        self.assertEqual(self.command(w, "retry-upload"), "this backup was ended")
        self.assertEqual((len(given_up.records(w.c.root)), sum(o.front.opened for o in w.owners.values())), (1, 5))

    def test_what_an_owner_has_no_word_of_is_in_doubt(self):
        w = self.failed()
        j = w.owners["ledger"].journal
        j.doc = {**j.doc, "operations": {k: v for k, v in j.doc["operations"].items() if v["action"] != "upload"}}
        op = w.c.doc["run"] + ":ledger:upload:1"
        self.assertEqual(self.asked(w)["shown"]["in_doubt"], ["finance:upload"])  # the coordinator has its receipt
        w.c.doc["receipts"][op] = {"phase": "PENDING", "body": w.c.doc["receipts"][op]["body"]}
        self.command(w, "end-backup", w.c.doc["run"])
        self.assertEqual(given_up.records(w.c.root)[0]["in_doubt"], ["finance:upload", "ledger:upload"])

    def test_there_is_nothing_to_end(self):
        w = self.begin()
        self.assertEqual(self.command(w, "end-backup", RUN), "no copy was begun")
        walk.a_backup_fails_at("close")(w)
        self.assertEqual(self.command(w, "end-backup", w.c.doc["run"]), "no copy was begun")

    def test_the_last_good_backup_is_not_touched(self):
        w = self.begin()
        self.healthy(w, "a whole backup first")
        good = w.c.doc["last_success"]
        with w.observer.store() as s:
            due = s.monitoring()["expected_due"]
        w.b2 = None
        with self.on(due):
            w.due()
        w.deploy("seo")
        self.assertTrue(self.operator(w))
        self.assertEqual({str(d["last_success"]) for d in (w.c.doc, *(o.journal.doc for o in w.owners.values()))}, {str(good)})

    def test_a_store_in_doubt_is_not_cured(self):
        w = self.failed()
        w.deploy("legal")
        (w.owners["legal"].source / "legal.lock").unlink()
        before = [o.front.opened for o in w.owners.values()]
        self.assertEqual(self.command(w, "end-backup", w.c.doc["run"]), "DONE")
        self.assertEqual((self.command(w), w.c.why_shut["member"]), ("ORIGINAL_STORE_MISSING_RESTORE_REQUIRED", "legal"))
        self.assertEqual([o.front.opened for o in w.owners.values()], before)

    def test_the_records_are_bounded_and_doubt_stays_longest(self):
        w = self.failed()
        old = [{"run": "cold-%032x" % i, "in_doubt": [] if i % 2 else ["seo:upload"]} for i in range(given_up.KEPT)]
        given_up.save(w.c.root / given_up.NAME, old)
        self.command(w, "end-backup", w.c.doc["run"])
        self.assertEqual([v["run"] for v in given_up.records(w.c.root)], [v["run"] for v in old if v is not old[1]] + [w.c.doc["run"]])


class ARefusal(Person):
    """Everything that can be asked is asked before one of the five is shut."""

    def refused(self, w, word, member="seo"):
        before = [o.front.opened for o in w.owners.values()]
        self.assertEqual((self.command(w), w.c.why_shut["member"], [o.front.opened for o in w.owners.values()], w.c.front.opened, before.count(True)), (word, member, before, True, 4))

    def test_shuts_nobody_and_is_as_if_it_had_not_been(self):
        w = self.begin()
        w.deploy("seo", clean=True)

        def strange():
            raise Refused("another process in its container; end the open ssh session or deploy it again")
        with patch.object(owner_rearm, "require_fresh_namespace", strange):
            self.refused(w, "ANOTHER_PROCESS_IN_ITS_CONTAINER_END_THE_OPEN_SSH_SESSION_OR_DEPLOY_IT_AGAIN")
        self.assertFalse((w.c.root / "idle-rearm.json").exists())
        self.assertEqual(w.reopen("ITSELF"), "OPENED")
        record = (w.c.root / "idle-rearm.json").read_bytes()
        w.deploy("seo", clean=True)
        with patch.object(owner_rearm, "require_fresh_namespace", strange):
            self.refused(w, "ANOTHER_PROCESS_IN_ITS_CONTAINER_END_THE_OPEN_SSH_SESSION_OR_DEPLOY_IT_AGAIN")
        self.assertEqual((w.c.root / "idle-rearm.json").read_bytes(), record)
        self.assertEqual(w.reopen("ITSELF"), "OPENED")

    def test_while_somebody_else_holds_the_store(self):
        w = self.begin()
        w.deploy("seo")
        with (w.owners["seo"].source / "seo.lock").open("r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.refused(w, "ORIGINAL_PROCESS_GROUP_REMAINS")
        self.assertEqual(self.command(w), "OPENED")

    def test_a_due_while_only_the_gate_is_shut_is_not_booked(self):
        w = self.begin()
        w.c.front.close()
        self.assertEqual((w.due(), w.c.doc.get("schedule")), ("no backup can begin now", None))


class AReopeningThatBreaks(Person):
    def test_the_mail_names_the_service_and_one_command_opens_after_the_cause_is_gone(self):
        w = self.begin()
        w.deploy("legal")
        for _ in range(4):  # the cause is still there
            w.owners["legal"].breaks = "start"
            w.reopen()
            w.deploy("legal")
        self.assertEqual(sum(o.front.opened for o in w.owners.values()), 0)  # declared: all five are shut until the cause is repaired
        self_open.SelfOpen(w.c).look()
        with w.observer.store() as s:
            self.assertIn("SHUT:DEPLOYED_AGAIN_SINCE_THE_LAST_REOPENING_BROKE_OFF:legal", [x["key"] for x in s.troubles(int(time.time()))])
        self.assertEqual(self.command(w), "OPENED")
        self.assertTrue(w.all_open())

    def test_the_coordinator_ends_in_the_middle_and_the_owners_live(self):
        """An ordinary deployment of the coordinator cuts the reopening off at any call: SIGTERM, or one write that finds the volume full."""
        for full in (False, True):
            for n in range(1, 200):
                w = self.begin()
                w.deploy("seo")
                calls, over = [], []
                for m, client in list(w.c.clients.items()):
                    def call(p, b, real=client.call, calls=calls, over=over, n=n):
                        calls.append(1)
                        if not full and (over or len(calls) == n):
                            over.append(1)
                            raise SystemExit
                        return real(p, b)
                    w.c.clients[m] = NS(call=call)
                real_open = os.open

                def opens(path, flags, *more, calls=calls, over=over, n=n, w=w, **kw):
                    if str(path).endswith(".tmp") and str(path).startswith(str(w.c.root)):
                        if over and not full:
                            raise SystemExit
                        over.append(1)
                        if full and len(over) == n:
                            raise OSError(errno.ENOSPC, "full")
                    return real_open(path, flags, *more, **kw)
                if not full:
                    over.clear()
                with patch.object(os, "open", opens if full else real_open):
                    try:
                        w.reopen()
                        ended = "OPENED" if w.all_open() else "refused"
                    except (SystemExit, OSError):
                        ended = "cut"
                if ended == "OPENED" and (len(over) < n if full else not over):
                    break
                w.coordinate()
                for m, o in w.owners.items():
                    if o.worker:
                        o.worker.join()
                self.assertTrue(self.operator(w), (full, n))
                self.assertTrue(w.all_open(), (full, n))
            self.assertGreater(n, 5 if full else 60)

    def test_the_observer_was_lost_after_a_finished_backup(self):
        """R30-BLACKOUT-5: a person opens; and by itself again after the next backup."""
        w = self.begin()
        self.healthy(w, "a whole backup first")
        walk.the_observer_forgets(w)
        w.deploy("seo")
        self.assertTrue(self.operator(w))
        w.b2 = {}
        self.assertEqual((w.due(), w.c.doc["phase"]), ("ACCEPTED", "OPEN"))
        w.deploy("seo", clean=True)
        self.assertEqual(w.reopen("ITSELF"), "OPENED")

    def test_two_people_at_once(self):
        w = self.begin()
        w.deploy("seo")
        client = NS(call=lambda path, body: w.c.catalog_status(path, body))
        seen = client.call("/repair-status", {"command": "reopen"})
        client.call("/repair", {"command": "reopen", "after": seen["number"]})
        with self.assertRaises(Refused):
            client.call("/repair", {"command": "reopen", "after": seen["number"]})
        w.c.repair_worker.join()
        self.assertTrue(w.all_open())


if __name__ == "__main__":
    unittest.main()
