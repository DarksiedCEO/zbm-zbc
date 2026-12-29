"""Option B, part 2 of the repaired images: the note of an owner that stopped in good order, and the reopening that may be repeated. No note means doubt, and doubt stays shut."""
import contextlib
import copy
import io
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import coordinator_rearm as rearm
import idle_rearm
import left_in_order as note
import original_repair
import owner
import owner_rearm
import owner_wire
import repair_cli
from application_watch import Nobody
from child_log import ChildLog
from dependency_relay import Authority
from owner_wire import MEMBERS, Refused

RUN, BOOT, NEXT = "cold-" + "a" * 32, "1" * 32, "2" * 32
SUCCESS = {"run": "cold-" + "d" * 32, "catalog_sha256": "e" * 64, "catalog_snapshot": "f" * 64}
SOURCE = "5" * 64


def opened(run=RUN, **changed):
    ops = {a: {"run": run, "action": a, "phase": "DONE"} for a in ("start", "verify", "publish")}
    return {"schema": 1, "member": "seo", "boot": BOOT, "run": run, "operations": {**ops, **changed}}


class Folder(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.d = Path(base.name)
        said = contextlib.redirect_stdout(io.StringIO())
        said.__enter__()
        self.addCleanup(said.__exit__, None, None, None)

    def owner(self, doc=None, recovered=False, **more):
        o = NS(root=self.d, member="seo", boot=BOOT, token="c" * 64, mutex=threading.RLock(), worker=None, repairs=NS(worker=None, records={}), scheduler_control=None, fenced=False, phase="OPEN", child=NS(pid=7),
               guard=None, relay=Authority("c" * 64, "seo", BOOT, lambda: True, None), relay_mode="NORMAL", stopped_inventory={"x": 1}, application=Nobody(), headers=lambda: {}, pause=lambda: None, took={}, said=[], why="", source=self.d / "seo", layout=NS(backup=self.d / "backup"))
        o.journal = NS(doc=doc or {**opened(), "number": 3}, recovered=recovered, path=self.d / "owner-state.json", temp=self.d / "owner-state.tmp")
        o.journal.persist = lambda new: o.journal.path.write_bytes(owner_wire.canonical(new))
        o.journal.persist(o.journal.doc)
        o.front = NS(opened=True, close=lambda *a: setattr(o.front, "opened", False))
        o.view = lambda: None
        o.guard_identity = lambda: None
        o.tell = lambda: o.said.append(o.why)

        def stop(seconds=40):
            o.child, o.phase, o.relay_mode = None, "STOPPED_LOCKED", "CLOSED"
        o.stop = stop
        o.left_in_order = lambda: note.found(o)
        for k, v in more.items():
            setattr(o, k, v)
        return o


class TheNote(Folder):
    def path(self):
        return self.d / note.NAME

    def test_written_last_and_found_by_the_next_supervisor(self):
        o = self.owner()
        note.leave(o, 5)
        self.assertEqual((o.front.opened, o.said, json.loads(self.path().read_text())["source_sha256"]), (False, ["LEFT_IN_ORDER"], note.digest({"x": 1})))
        self.assertEqual(note.found(self.owner(recovered=True)), note.digest({"x": 1}))
        self.assertIsNone(note.found(self.owner(recovered=False)))
        note.used(o)
        self.assertFalse(self.path().exists())
        note.used(o)

    def test_nothing_is_begun_any_more_while_it_stops(self):
        o = self.owner()
        real, heard = o.stop, []

        def stop(seconds):
            for path in ("/submit", "/rearm", "/repair"):
                with self.assertRaisesRegex(Refused, "owner is leaving"):
                    owner.Owner.dispatch(o, path, {"member": "seo"})
                heard.append(path)
            real()
        o.stop, o.leaving = stop, False
        note.leave(o, 5)
        self.assertEqual(len(heard), 3)

    def test_no_note_in_any_doubt(self):
        def fences(o):
            o.view = lambda: setattr(o, "fenced", True)

        def late_doubt(o):
            real = o.stop
            o.stop = lambda s=40: (real(), setattr(o.relay, "unknown", True))

        def unclean(o):
            def stop(seconds=40):
                raise Refused("Python nonclean exit")
            o.stop = stop

        def guard(o):
            def look():
                raise Refused("guard replaced")
            o.guard_identity = look
        cases = {"fenced": lambda o: setattr(o, "fenced", True), "an earlier run": lambda o: setattr(o.journal, "recovered", True), "no child": lambda o: setattr(o, "child", None), "found while looking": fences,
                 "a call in doubt at the end": late_doubt, "a call that does not end": lambda o: setattr(o.relay, "active", 1), "a write without an answer": lambda o: setattr(o.relay, "outgoing", 1), "a stop that is not clean": unclean, "the lock of another": guard,
                 "work under way": lambda o: setattr(o, "worker", NS(is_alive=lambda: True)), "a repair under way": lambda o: setattr(o.repairs, "worker", NS(is_alive=lambda: True)),
                 **{p: (lambda o, p=p: setattr(o, "phase", p)) for p in ("CLOSED", "VERIFIED_CLOSED", "SEALED_LOCKED", "UNKNOWN", "OPEN_REPAIRED")}}
        for name, change in cases.items():
            with self.subTest(name):
                o = self.owner()
                change(o)
                with self.assertRaises(Refused):
                    note.leave(o, 0.2)
                self.assertFalse(self.path().exists())

    def test_what_is_under_way_leaves_no_note(self):
        pending = opened(verify={"run": RUN, "action": "verify", "phase": "PENDING"})
        for doc in (pending, opened(close={"run": RUN, "action": "close", "phase": "DONE"}), opened(seal={"run": RUN, "action": "seal", "phase": "DONE"}), opened(x={"run": "cold-" + "9" * 32, "action": "start", "phase": "DONE"}),
                    {**opened(), "operations": {}}, {**opened(), "run": None}):
            self.assertFalse(note.idle(doc), doc)
            with self.assertRaises(Refused):
                note.leave(self.owner(doc), 0.2)
        self.assertTrue(note.idle({**opened(), "run": None, "operations": {}, "last_success": SUCCESS}))

    def test_a_note_about_anything_else_is_none(self):
        o = self.owner()
        note.leave(o, 5)
        good = json.loads(self.path().read_text())
        for change in ({"member": "legal"}, {"boot": NEXT}, {"journal_sha256": "0" * 64}, {"schema": "x"}, {"more": 1}):
            self.path().write_text(json.dumps({**good, **change}))
            self.assertIsNone(note.found(self.owner(recovered=True)), change)
        self.path().write_text("{")
        self.assertIsNone(note.found(self.owner(recovered=True)))
        self.path().unlink()
        self.path().symlink_to(self.d / "elsewhere")
        self.assertIsNone(note.found(self.owner(recovered=True)))
        self.path().unlink()
        self.path().write_text(json.dumps(good))
        self.assertIsNone(note.found(self.owner(opened(publish={"run": RUN, "action": "publish", "phase": "PENDING"}), recovered=True)))


class AnOwnerInARearm(Folder):
    def permit(self, by="ITSELF", **more):
        return {"schema": "reopen-v2", "by": by, "floor": 3, "number": 7, "identity": "7" * 64, "phase": "LOCKED", "run": RUN, "known_successes": [None], "ended": False, "next_run": "cold-" + "6" * 32, "boots": {**dict.fromkeys(MEMBERS, BOOT), "seo": NEXT}, "last_success": None, **more}

    def test_itself_needs_the_note_a_person_does_not(self):
        def ask(o, by):
            body = {"member": "seo", "boot": o.boot, "identity": "7" * 64, "action": "close"}
            with patch.object(owner_rearm, "permission", lambda o, i: self.permit(by)), patch.object(owner_rearm, "effect", lambda *a: {}), patch.object(owner_rearm, "require_fresh_namespace", lambda: None):
                try:
                    owner_rearm.dispatch(o, "/rearm", body)
                    o.worker.join(5)
                    return owner_rearm.load(o)["actions"]["close"]["phase"]
                except Refused as e:
                    return str(e)
        self.assertEqual(ask(self.owner(recovered=True, boot=NEXT, child=None, phase="RECOVERY_REQUIRED"), "ITSELF"), "owner was not left in order")
        self.assertEqual(ask(self.owner(recovered=True, boot=NEXT, child=None, phase="RECOVERY_REQUIRED"), "PERSON"), "DONE")
        (self.d / "idle-rearm.json").unlink()
        note.leave(self.owner(), 5)
        self.assertEqual(ask(self.owner(recovered=True, boot=NEXT, child=None, phase="RECOVERY_REQUIRED"), "ITSELF"), "DONE")
        (self.d / "idle-rearm.json").unlink()
        for change in ({"fenced": True}, {"relay": NS(unknown=True, active=0)}):
            for by in ("ITSELF", "PERSON"):
                self.assertEqual(ask(self.owner(boot=NEXT, **change), by), "rearm first stage refusal")
        self.assertEqual(ask(self.owner(boot=NEXT, phase="CLOSED"), "ITSELF"), "owner was not left in order")

    def test_the_rearm_of_last_time_is_written_over_only_if_it_ended_or_by_a_person(self):
        done = {a: {"phase": "DONE"} for a in owner_rearm.ACTIONS}
        for boot, actions, by, taken in ((BOOT, done, "ITSELF", True), (NEXT, {"close": {"phase": "DONE"}}, "ITSELF", True), (BOOT, {"close": {"phase": "DONE"}}, "ITSELF", False), (BOOT, {"close": {"phase": "DONE"}}, "PERSON", True)):
            with self.subTest(boot=boot, by=by, taken=taken):
                (self.d / "idle-rearm.json").write_bytes(owner_wire.canonical({"identity": "0" * 64, "boot": boot, "actions": actions}))
                o = self.owner()
                with patch.object(owner_rearm, "permission", lambda o, i, by=by: self.permit(by, boots=dict.fromkeys(MEMBERS, BOOT))), patch.object(owner_rearm, "effect", lambda *a: {}):
                    body = {"member": "seo", "boot": BOOT, "identity": "7" * 64, "action": "close"}
                    if not taken:
                        with self.assertRaises(Refused):
                            owner_rearm.dispatch(o, "/rearm", body)
                        continue
                    owner_rearm.dispatch(o, "/rearm", body)
                    o.worker.join(5)
                    self.assertEqual(owner_rearm.load(o)["identity"], "7" * 64)
                    with self.assertRaises(Refused):  # and never a later stage first
                        owner_rearm.dispatch(self.owner(), "/rearm", {**body, "identity": "8" * 64, "action": "start"})

    def test_a_thread_that_has_not_quite_ended_is_waited_for(self):
        o = self.owner()
        body = {"member": "seo", "boot": BOOT, "identity": "7" * 64, "action": "close"}
        (self.d / "idle-rearm.json").write_bytes(owner_wire.canonical({"identity": "7" * 64, "boot": BOOT, "actions": {"close": {"phase": "DONE"}}}))
        permit = {**self.permit(), "boots": dict.fromkeys(MEMBERS, BOOT)}
        for phase, refused in (("DONE", False), ("PENDING", True)):
            (self.d / "idle-rearm.json").write_bytes(owner_wire.canonical({"identity": "7" * 64, "boot": BOOT, "actions": {"close": {"phase": phase}}}))
            ends = threading.Event()
            o.worker = threading.Thread(target=ends.wait, args=(0.3,))
            o.worker.start()
            with patch.object(owner_rearm, "permission", lambda o, i: permit), self.assertRaisesRegex(Refused, "owner active") if refused else contextlib.nullcontext():
                owner_rearm.dispatch(o, "/rearm", body)
            ends.set()
            o.worker.join()

    def test_a_strange_process_beside_the_supervisor(self):
        """An earlier application could still run in this container: only the supervisor's own processes may be there."""
        def strange():
            raise Refused("strange process")
        body = {"member": "seo", "boot": NEXT, "identity": "7" * 64, "action": "close"}
        with patch.object(owner_rearm, "permission", lambda o, i: self.permit("PERSON")), patch.object(owner_rearm, "require_fresh_namespace", strange), self.assertRaisesRegex(Refused, "strange process"):
            owner_rearm.dispatch(self.owner(recovered=True, boot=NEXT, child=None, phase="RECOVERY_REQUIRED"), "/rearm", body)

    def test_a_store_that_is_not_as_it_was_left(self):
        note.leave(self.owner(), 5)
        o = self.owner(recovered=True, boot=NEXT, child=None)
        for by, sha, good in (("ITSELF", "0" * 64, False), ("ITSELF", note.digest({"x": 1}), True), ("PERSON", "0" * 64, True)):
            with patch.object(original_repair, "quiesce", lambda o, sha=sha: {"source_sha256": sha}), patch.object(owner_rearm, "require_quiescent", lambda: None):
                with contextlib.nullcontext() if good else self.assertRaisesRegex(Refused, "store is not as it was left"):
                    owner_rearm.effect(o, "lock", self.permit(by), {})

    def test_the_new_control_file_knows_no_old_receipt(self):
        o = self.owner(recovered=True, boot=NEXT, relay_mode="CLOSED")
        o.repair_source = {}
        o.relay.bind = lambda boots: setattr(o.relay, "boots", boots)
        p = self.permit(locks={m: {} for m in MEMBERS})
        (self.d / "idle-rearm.json").write_bytes(owner_wire.canonical({"actions": {"lock": {"result": {}}}}))
        with patch("cold_capture.source_inventory", lambda *a: {}), patch.object(owner_rearm, "require_quiescent", lambda: None):
            o.relay.outgoing = 1
            with self.assertRaisesRegex(Refused, "relay not quiescent"):
                owner_rearm.effect(o, "bind", p, {})
            o.relay.outgoing = 0
            owner_rearm.effect(o, "bind", p, {})
        self.assertEqual((o.journal.doc["run"], o.journal.doc["operations"], o.journal.doc["boot"], o.journal.recovered), (None, {}, NEXT, False))
        self.assertEqual(json.loads((self.d / "journal-before-rearm.json").read_text()), {**opened(), "number": 3})

    def test_a_call_for_another_owner_ends_first(self):
        o = self.owner(scheduler_control=None)
        o.relay.active = 1
        threading.Timer(0.2, lambda: setattr(o.relay, "active", 0)).start()
        with patch.object(owner_rearm, "require_quiescent", lambda: None):
            owner_rearm.effect(o, "close", self.permit(), {})
            self.assertEqual((o.phase, o.front.opened), ("CLOSED", False))
            o.relay.unknown = True
            with self.assertRaisesRegex(Refused, "dependency outcome unresolved"):
                owner_rearm.effect(o, "close", self.permit(), {})


class TheStop(Folder):
    """Owner.stop itself, with a real process: before a copy, before a note, in a rearm."""

    def stop(self, seconds, during):
        (self.d / "seo").mkdir(exist_ok=True)
        (self.d / "seo/seo.lock").touch()
        o = object.__new__(owner.Owner)
        o._phase, o.member, o.boot, o.mutex, o.source, o.guard, o.scheduler_control, o.relay_mode, o.child_nonce, o.epoch = "CLOSED", "seo", BOOT, threading.RLock(), self.d / "seo", None, None, "DRAIN", "", ""
        o.journal, o.relay = NS(recovered=False), Authority("c" * 64, "seo", BOOT, lambda: True, None)
        o.log = ChildLog(self.d / "child-1.log")
        self.addCleanup(o.log.close)
        o.log.started()
        o.child = subprocess.Popen([sys.executable, "-c", "import signal,sys;signal.signal(15,lambda *a:sys.exit(143));print(1,flush=True);signal.pause()"], stdout=subprocess.PIPE, start_new_session=True)
        self.addCleanup(o.child.stdout.close)
        o.child.stdout.readline()
        during(o)
        with patch.object(owner, "python_receipt", lambda *a: {}), patch.object(owner, "stored", lambda *a: {}):
            try:
                o.stop(seconds)
            except Refused as exc:
                return str(exc), o.phase, o.relay_mode
            finally:
                o.release_guard()
        return "stopped", o.phase, o.relay_mode

    def test_a_write_that_the_application_gave_up_on_ends_first(self):
        shut = ("dependency outcome unresolved", "CLOSED", "CLOSED")

        def ends(field, value, doubt=False):
            def during(o):
                setattr(o.relay, field, value)
                threading.Timer(0.5, lambda: (setattr(o.relay, "unknown", doubt), setattr(o.relay, field, 0))).start()
            return during
        for name, seconds, during, wanted in (("nothing open", 5, lambda o: None, ("stopped", "STOPPED_LOCKED", "CLOSED")), ("a write ends well", 5, ends("outgoing", 1), ("stopped", "STOPPED_LOCKED", "CLOSED")),
                                              ("a write ends in doubt", 5, ends("outgoing", 1, True), shut), ("a write does not end", 1, lambda o: setattr(o.relay, "outgoing", 1), shut),
                                              ("an asked call does not end", 1, lambda o: setattr(o.relay, "active", 1), shut), ("doubt before", 5, lambda o: setattr(o.relay, "unknown", True), shut)):
            with self.subTest(name):
                self.assertEqual(self.stop(seconds, during), wanted)


class WhoMayBeTaken(unittest.TestCase):
    def take(self, doc, by, ended=False, known=(None,)):
        """The owner's own question about its own file; this chain of attempts began at 3 and is at 7 now."""
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "owner-state.json"
            path.write_bytes(owner_wire.canonical(doc))
            try:
                idle_rearm.current_journal(NS(member="seo", journal=NS(doc=doc, path=path)), {"by": by, "floor": 3, "number": 7, "known_successes": list(known), "ended": ended})
                return True
            except Refused:
                return False

    def test_control_files(self):
        mine = {**opened(), "number": 3}
        pending = {**opened(publish={"run": RUN, "action": "publish", "phase": "PENDING"}), "number": 3}
        sealed = {**opened(seal={"run": RUN, "action": "seal", "phase": "DONE"}), "number": 3}
        for doc, itself, person in ((mine, True, True), ({**mine, "run": None, "operations": {}}, True, True), (pending, False, True), (sealed, False, False), ({**mine, "boot": NEXT}, True, True),
                                    ({**mine, "member": "legal"}, False, False), ({**mine, "last_success": SUCCESS}, False, False), ({**mine, "last_recovery": {"proof": {"run": NEXT, "next_run": "x"}}}, True, True), ({**mine, "last_recovery": {"proof": {"run": NEXT, "next_run": RUN}}}, False, True),
                                    ({**mine, "operations": {"p": {"run": RUN, "action": "publish", "phase": "DONE"}}, "last_recovery": {"proof": {"run": NEXT, "next_run": RUN}}}, True, True), ({**mine, "operations": {"p": {"run": RUN, "action": "publish", "phase": "DONE"}}}, False, True), ({**mine, "last_recovery": {"proof": {"run": RUN}}}, False, False),
                                    ({**mine, "retired_resolution_sha256": {"x": 1}}, False, True), ({**mine, "number": 6}, True, True), ({**mine, "number": 2}, False, False), ({**mine, "number": 7}, False, False), (opened(), False, False), ({**mine, "number": "3"}, False, False)):
            self.assertEqual((self.take(doc, "ITSELF"), self.take(doc, "PERSON")), (itself, person), doc)
        self.assertTrue(self.take({**mine, "last_success": SUCCESS}, "ITSELF", known=(None, SUCCESS)))
        self.assertEqual((self.take(sealed, "PERSON", ended=True), self.take(sealed, "ITSELF", ended=True)), (True, False))  # the backup was ended by a person

    def run_doc(self, **more):
        receipts = {"%s:seo:%s:1" % (RUN, a): {"phase": "DONE", "body": {"action": a}} for a in ("start", "verify", "publish")}
        return {"schema": 1, "phase": "OPEN", "run": RUN, "boots": dict.fromkeys(MEMBERS, BOOT), "receipts": receipts, "seals": {}, "barrier": None, **more}

    def intent(self, doc, boots, by, now):
        return idle_rearm.intent(doc, None, {m: {"boot": b} for m, b in boots.items()}, by, now)

    def test_runs(self):
        new = {**dict.fromkeys(MEMBERS, BOOT), "seo": NEXT}
        used, unused = self.intent(self.run_doc(), new, "ITSELF", 1), self.intent(self.run_doc(receipts={}), new, "ITSELF", 1)
        self.assertNotEqual(used["next_run"], RUN)
        self.assertRegex(used["next_run"], "^cold-[0-9a-f]{32}$")
        self.assertEqual(unused["next_run"], RUN)
        self.assertNotEqual(used["identity"], self.intent(self.run_doc(), new, "ITSELF", 2)["identity"])
        broken = self.run_doc(phase="PUBLISHING")
        broken["receipts"][RUN + ":seo:publish:1"]["phase"] = "PENDING"
        self.intent(broken, new, "PERSON", 1)
        self.intent(self.run_doc(), self.run_doc()["boots"], "PERSON", 1)
        sealed = self.run_doc()
        sealed["receipts"][RUN + ":seo:seal:1"] = {"phase": "DONE", "body": {"action": "seal"}}
        for doc, boots, by in ((broken, new, "ITSELF"), (self.run_doc(phase="PUBLISHING"), new, "ITSELF"), (self.run_doc(), self.run_doc()["boots"], "ITSELF"), *((x, new, "ITSELF") for x in (
                sealed, self.run_doc(phase="CLOSING"), self.run_doc(phase="FAILED"), self.run_doc(seals={"seo": 1}), self.run_doc(barrier={}), self.run_doc(schedule={"due": 1}), self.run_doc(trigger_failure={}), self.run_doc(alert={}),
                self.run_doc(repair_rpc={})))):
            with self.assertRaises(Refused):
                self.intent(doc, boots, by, 1)
            if doc["seals"] or doc is sealed:
                with self.assertRaisesRegex(Refused, "repair end-backup comes first"):
                    self.intent(doc, boots, "PERSON", 1)
                doc = {**doc, "ended": {"run": RUN}}
            self.assertNotEqual(self.intent(doc, boots, "PERSON", 1)["next_run"], RUN) if doc != self.run_doc() else None  # a person gives that run up
        for phase in ("INITIALIZING", "RECOVERY_RECONCILED_CLOSED", "RECOVERY_RETIRING_CLOSED", "FINISHED_CLOSED"):
            with self.assertRaises(Refused):
                self.intent(self.run_doc(phase=phase), new, "PERSON", 1)
        with self.assertRaises(Refused):  # everything of the recovery is proved, and none is opened: a person opens
            self.intent(self.run_doc(phase="RECOVERY_READY_TO_PUBLISH"), new, "ITSELF", 1)
        self.intent(self.run_doc(phase="RECOVERY_READY_TO_PUBLISH"), new, "PERSON", 1)


class TheCoordinator(Folder):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(rearm, "time", NS(time=lambda: 0, monotonic=time.monotonic, sleep=time.sleep)))  # plain numbers: one more each time

    def make(self, doc=None, **states):
        c = NS(silences=NS(begin=lambda: None), last_word=None, last_about=None, root=self.d, front=NS(opened=True), counts={"x": 1}, said=[], control_lock=threading.RLock(), normal_active=False, repair_worker=None)
        c.front.open, c.front.close = lambda: setattr(c.front, "opened", True), lambda: setattr(c.front, "opened", False)
        c.doc = doc or WhoMayBeTaken().run_doc()
        c.update = lambda **kw: c.doc.update(kw)
        c.save, c.catalog, c.completion = lambda doc: setattr(c, "doc", doc), NS(proof=1), NS(published=1)
        c.tell = lambda reason, member=None, **more: (setattr(c, "last_word", reason), setattr(c, "last_about", member), c.said.append(reason))
        c.observer = NS(call=lambda *a: {"monitoring": {"state": "ARMED", "expected_due": 200}, "current": None})
        c.states = {m: {"tip": [0, ""], "anchors": {}, "talk": owner_wire.TALK, "member": m, "boot": BOOT, "run": RUN, "last_success": c.doc.get("last_success"), "phase": "OPEN", "in_doubt": False, "left_in_order": False, "fenced": False, "child_pid": 7} for m in MEMBERS}
        c.states["seo"].update(boot=NEXT, phase="RECOVERY_REQUIRED", left_in_order=True, child_pid=None)
        for m, change in states.items():
            c.states[m].update(change)
        c.fenced = []

        def client(m):
            def call(path, body):
                if path == "/rearm-check":
                    return {"member": m, "boot": body["boot"], "ready": True}
                if path == "/rearm-close":
                    c.fenced.append(m)
                    return {}
                return dict(c.states[m])
            return NS(call=call)
        c.clients = {m: client(m) for m in MEMBERS}
        return c

    def stage(self, c, fails=None):
        def call(c_, m, action, v):
            if action == "bind":
                c.states[m]["run"] = None  # as the real one: it has a new run in front of it
            if (m, action) == fails:
                raise Refused("owner rearm unknown; restore required")
            if action == "bind":
                c.states[m]["number"] = v["number"]
            if action == "publish":
                c.states[m].update(phase="OPEN", child_pid=8)
            return {"m": m}
        return patch.object(rearm, "call", call)

    def test_it_can_be_repeated_and_each_time_the_run_is_new(self):
        c = self.make()
        runs = [RUN]
        for n, by in ((1, "ITSELF"), (2, "PERSON"), (3, "ITSELF")):
            with self.stage(c):
                self.assertEqual(rearm.run(c, by)["phase"], "DONE")
            self.assertEqual((rearm.number(c), c.front.opened, c.counts, c.doc["boots"]["seo"]), (n, True, {}, NEXT if n % 2 else BOOT))
            runs.append(c.doc["run"])
            c.doc["receipts"] = {c.doc["run"] + ":seo:verify:1": {"phase": "DONE", "body": {"action": "verify"}}}
            c.states["seo"].update(boot=BOOT if n % 2 else NEXT, phase="RECOVERY_REQUIRED", left_in_order=True)
            for m in MEMBERS:
                c.states[m]["run"] = None
        self.assertEqual(len(set(runs)), 4)
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), ["idle-rearm.json", "run-before-rearm.json"])

    def test_who_opens_what(self):
        for change, itself, person in (({}, True, True), ({"seo": {"left_in_order": False}}, False, True), ({"seo": {"in_doubt": True}}, False, False), ({"ledger": {"in_doubt": True}}, False, False),
                                       ({"ledger": {"phase": "CLOSED"}}, False, True), ({"ledger": {"phase": "SEALED_LOCKED"}}, False, True), ({"ledger": {"phase": "OPEN_REPAIRED"}}, False, True), ({"ledger": {"child_pid": None}}, False, True),
                                       ({"ledger": {"run": "cold-" + "9" * 32}}, False, False), ({"ledger": {"last_success": SUCCESS}}, False, False), ({"ledger": {"member": "seo"}}, False, False)):
            for by, want in (("ITSELF", itself), ("PERSON", person)):
                with self.subTest(change, by=by):
                    (self.d / "idle-rearm.json").unlink(missing_ok=True)
                    c = self.make(**change)
                    with self.stage(c):
                        try:
                            rearm.run(c, by)
                            got = True
                        except Refused:
                            got = False
                            self.assertFalse((self.d / "idle-rearm.json").exists(), "nothing was begun")
                    self.assertEqual(got, want)

    def test_the_observer_first(self):
        """Not armed: nobody opens. A backup that it still waits for: a person gives that up, and it is told so; nobody else does."""
        for phase, itself, person in (("DISPATCHED", "observer next due not established", "OPENED"), ("GIVEN_UP", "OPENED", "OPENED"), ("UNARMED", "observer next due not established", "observer next due not established")):
            for by, want in (("ITSELF", itself), ("PERSON", person)):
                (self.d / "idle-rearm.json").unlink(missing_ok=True)
                c, told = self.make(), []
                seen = {"monitoring": {"state": "UNARMED" if phase == "UNARMED" else "ARMED", "expected_due": 1}, "current": None if phase == "UNARMED" else {"phase": phase, "due": 1, "run": RUN}}

                def call(path, body, seen=seen, told=told):
                    if path == "/submit":
                        told.append(body)
                        seen["current"]["phase"] = "GIVEN_UP"
                    return copy.deepcopy(seen)
                c.observer = NS(call=call)
                with self.stage(c):
                    try:
                        rearm.run(c, by)
                        got = "OPENED"
                    except Refused as exc:
                        got = str(exc)
                self.assertEqual((got, told), (want, [{"action": "given-up", "due": 1, "run": RUN}] if (phase, by) == ("DISPATCHED", "PERSON") else []))

    def test_a_reopening_that_breaks_needs_a_person(self):
        for fails, fenced in ((("legal", "lock"), []), (("legal", "start"), []), (("legal", "publish"), list(MEMBERS))):
            with self.subTest(fails):
                (self.d / "idle-rearm.json").unlink(missing_ok=True)
                c = self.make()
                with self.stage(c, fails), self.assertRaises(Refused):
                    rearm.run(c, "ITSELF")
                self.assertEqual((c.front.opened, rearm.load(c)["phase"], c.fenced, c.doc["run"] == RUN), (False, "UNKNOWN", fenced, not fenced))  # run.json is written before the first publication
                with self.stage(c), self.assertRaises(Refused):
                    rearm.run(c, "ITSELF")
                with self.stage(c):
                    v = rearm.run(c, "PERSON")
                self.assertEqual((v["phase"], v["number"], c.front.opened), ("DONE", 2, True))

    def test_a_command_names_the_one_it_saw(self):
        c = self.make()
        with self.stage(c):
            self.assertEqual(rearm.control_reopen(c, "/repair-status", {"command": "reopen"}), {"under_way": None, "number": 0, "active": False, "end_backup_first": None, "why": None, "older": None, "last": None})
            rearm.control_reopen(c, "/repair", {"command": "reopen", "after": 0})
            c.repair_worker.join(5)
            self.assertEqual((c.said, c.normal_active, rearm.control_reopen(c, "/repair-status", {"command": "reopen"})["last"]["phase"]), (["REOPEN_BY_PERSON", "OPENED"], False, "DONE"))
            for body in ({"command": "reopen", "after": 0}, {"command": "reopen", "after": True}, {"command": "reopen"}):
                with self.assertRaises(Refused):
                    rearm.control_reopen(c, "/repair", body)
            c.normal_active = True
            with self.assertRaisesRegex(Refused, "coordinator busy"):
                rearm.control_reopen(c, "/repair", {"command": "reopen", "after": 1})

    def test_a_no_of_an_owner_is_told_and_a_lost_answer_is_asked_again(self):
        c, n = self.make(), []
        v = {"by": "PERSON", "identity": "7" * 64, "boots": dict.fromkeys(MEMBERS, BOOT)}
        c.clients["seo"] = NS(call=lambda path, body: (_ for _ in ()).throw(Refused("store is not as it was left")))
        with self.assertRaisesRegex(Refused, "store is not as it was left"):
            rearm.call(c, "seo", "close", v)

        def lame(path, body):
            n.append(path)
            if len(n) < 4:
                raise Refused("control outcome unavailable")
            return {"identity": "7" * 64, "boot": BOOT, "actions": {"close": {"phase": "DONE", "result": 5}}}
        c.clients["seo"] = NS(call=lame)
        self.assertEqual((rearm.call(c, "seo", "close", v), n.count("/rearm")), (5, 1))


class ThePerson(unittest.TestCase):
    def client(self, answers, submit=None):
        calls = []

        def call(path, body):
            calls.append((path, copy.deepcopy(body)))
            if path == "/repair":
                if submit:
                    raise Refused(submit)
                return {}
            x = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(x, Exception):
                raise x
            return x
        return NS(call=call), calls

    def state(self, number, phase, active=False):
        return {"number": number, "active": active, "end_backup_first": None, "why": None, "last": {"number": number, "phase": phase}}

    def test_one_submit_whatever_is_lost(self):
        for lost in (None, "control outcome unavailable"):
            c, calls = self.client([self.state(4, "DONE"), Refused("control outcome unavailable"), self.state(4, "DONE", True), self.state(5, "LOCKED", True), self.state(5, "DONE")], lost)
            with patch.object(repair_cli.time, "sleep"):
                self.assertEqual(repair_cli.operator_command(c, "reopen"), {"number": 5, "phase": "DONE"})
            self.assertEqual([x for x in calls if x[0] == "/repair"], [("/repair", {"command": "reopen", "after": 4})])

    def test_an_old_success_is_never_taken_for_this_one(self):
        for answers, submit in (([self.state(4, "DONE")], None), ([self.state(4, "DONE"), self.state(5, "UNKNOWN")], None), ([self.state(4, "DONE"), self.state(4, "DONE")], None), ([self.state(4, "DONE")], "coordinator busy")):
            c, _ = self.client(answers, submit)
            with patch.object(repair_cli.time, "sleep"), self.assertRaises(Refused):
                repair_cli.operator_command(c, "reopen")


if __name__ == "__main__":
    unittest.main()
