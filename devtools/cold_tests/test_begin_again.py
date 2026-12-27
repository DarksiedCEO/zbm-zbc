"""Option B, part 1 of the repaired images: what a supervisor may do by itself after a restart, and what stays shut. In doubt it stays shut."""
import contextlib
import http.client
import io
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import coordinator
import owner
import owner_wire
import start_over
import supervisor_log
from cold_front import Front
from cold_front import Server as FrontServer
from coordinator import Coordinator
from intake_gateway import server
from observer_control import Control
from owner_state import Journal
from owner_wire import MEMBERS, Refused

RUN, OTHER = "cold-" + "a" * 32, "cold-" + "b" * 32
BOOT, NEXT = "1" * 32, "2" * 32
TOKEN = "c" * 64


def operation(action, phase="DONE", run=RUN):
    return {"run": run, "action": action, "phase": phase}


def quiet(f, *a, **k):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = f(*a, **k)
    return result, [json.loads(x.removeprefix("ZBM_BACKUP ")) for x in out.getvalue().splitlines()]


class Folder(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.d = Path(base.name)


class TheOwnersControlFile(Folder):
    def journal(self, doc=None, boot=NEXT, keep=True):
        if doc is not None:
            (self.d / "owner-state.json").write_bytes(owner_wire.canonical(doc))
        j = Journal(self.d / "owner-state.json", "seo", boot)
        self.addCleanup(j.close) if keep else None
        return j

    def doc(self, **more):
        return {"schema": 1, "member": "seo", "boot": BOOT, "run": None, "operations": {}, **more}

    def test_one_that_never_got_a_run_belongs_to_the_next_boot(self):
        j = self.journal(self.doc())
        self.assertEqual((j.recovered, j.doc["boot"], json.loads(j.path.read_text())["boot"]), (False, NEXT, NEXT))

    def test_everything_else_is_an_earlier_run(self):
        proof = {"run": RUN, "catalog_sha256": "d" * 64, "catalog_snapshot": "e" * 64}
        for more in ({"run": RUN}, {"operations": {"x": operation("start")}}, {"last_success": proof}, {"last_retirement": {}}, {"last_recovery": {}}, {"number": 5}, {"schema": 2}, {"unknown": 1}):
            with self.subTest(more):
                j = self.journal(self.doc(**more), keep=False)
                self.assertEqual((j.recovered, j.doc["boot"]), (True, BOOT))
                j.close()
                os.unlink(self.d / "owner-state.json")

    def test_an_interrupted_write_was_never_published(self):
        """Until red team 30 (R30-REV-2) this was refused, for ever and with no command that ended it. The published file counts; the leftover is kept."""
        (self.d / "owner-state.tmp").write_text("{half")
        j = self.journal(self.doc(run=RUN))
        self.assertEqual((j.recovered, j.leftovers, j.doc["boot"], (self.d / "leftovers/1-owner-state.tmp").read_text(), (self.d / "owner-state.tmp").exists()), (True, 1, BOOT, "{half", False))

    def test_start_over_only_if_nothing_was_ever_opened(self):
        good = {"a": operation("start"), "b": operation("verify", "PENDING")}
        j = self.journal(self.doc(run=RUN, operations=good))
        j.start_over(NEXT)
        self.assertEqual((j.recovered, j.doc), (False, self.doc(boot=NEXT)))
        self.assertEqual(json.loads((self.d / "owner-state-before.json").read_text())["operations"], good)
        for bad in ("publish", "close", "stop", "seal", "restart", "upload", "cleanup", "retire"):
            j.doc = self.doc(run=RUN, operations={**good, "c": operation(bad)})
            with self.assertRaises(Refused):
                j.start_over(NEXT)
        j.doc = self.doc(run=RUN, operations=good, last_success={})
        with self.assertRaises(Refused):
            j.start_over(NEXT)


class AnOwner(Folder):
    """The real methods of Owner without its sockets."""

    def owner(self, **more):
        o = owner.Owner.__new__(owner.Owner)
        o.root = self.d
        o.source, o.member, o.child, o._phase, o.boot, o.relay_mode, o.token = self.d, "seo", None, "CLOSED", BOOT, "CLOSED", TOKEN
        o.mutex, o.worker, o.guard, o.scheduler_control = threading.RLock(), None, None, None
        o.relay, o.repairs = NS(unknown=False, active=0, counts={}, boots={}), NS(worker=None)
        o.journal = NS(doc={"schema": 1, "member": "seo", "boot": BOOT, "run": RUN, "operations": {"x": operation("start")}}, recovered=False, start_over=lambda boot: setattr(o.journal, "doc", {"run": None, "operations": {}}))
        o.front = NS(opened=False, close=lambda: None, cv=threading.Condition())
        for k, v in more.items():
            setattr(o, k, v)
        return o

    def test_a_status_while_a_restart_gives_the_guard_back(self):
        """The order that left all five shut: the question was asked, then the restart closed the guard, then the look."""
        (self.d / "seo.lock").touch()
        o = self.owner(_phase="SEALED_LOCKED", guard=os.open(self.d / "seo.lock", os.O_RDWR))
        look, back = o.guard_identity, threading.Thread(target=o.release_guard)

        def in_between():
            back.start()
            back.join(0.3)
            self.assertTrue(back.is_alive(), "the restart waits for the status")
            return look()
        o.guard_identity = in_between
        with o.mutex:  # dispatch() holds it
            self.assertEqual(o.view()["phase"], "SEALED_LOCKED")
        back.join(5)
        self.assertIsNone(o.guard)
        del o.guard_identity
        self.assertEqual(o.view()["phase"], "SEALED_LOCKED")

    def test_nobody_gives_a_guard_back_in_another_way(self):
        """release_guard, and the end of the whole program (cleanup), where nobody asks any more."""
        found = {f.name: f.read_text().count("os.close(o.guard)") + f.read_text().count("os.close(self.guard)") for f in Path(owner.__file__).parent.glob("*.py")}
        self.assertEqual({k: v for k, v in found.items() if v}, {"owner.py": 1})

    def test_a_status_while_a_stop_forgets_the_child(self):
        o = self.owner(_phase="OPEN")

        class Child:
            pid = 7

            def poll(self):
                o.child = None
        o.child = Child()
        self.assertEqual(o.view()["child_pid"], 7)

    def begin_again(self, o, permit=None):
        body = {"member": "seo", "boot": BOOT, "run": RUN, "action": "start-over"}
        client = NS(call=lambda path, b: permit or {k: b[k] for k in ("member", "boot", "run")})
        with patch.object(start_over, "Client", lambda *a: client):
            try:
                _, lines = quiet(lambda: (start_over.owner(o, body), o.worker and o.worker.join(5)))
                return lines
            except Refused as e:
                return str(e)

    def test_an_owner_begins_again_after_a_clean_stop(self):
        stopped = []
        o = self.owner(_phase="READY_CLOSED", child=NS(pid=7, poll=lambda: None))
        o.stop_for_good = lambda: (stopped.append(1), setattr(o, "child", None))
        lines = self.begin_again(o)
        self.assertEqual((stopped, o.phase, o.fenced, o.journal.doc["run"], o.relay.boots, lines[-1]["reason"]), ([1], "CLOSED", False, None, None, "START_OVER"))

    def test_an_owner_does_not_begin_again_in_doubt(self):
        opened = {"schema": 1, "member": "seo", "boot": BOOT, "run": RUN, "operations": {"x": operation("publish")}}
        for change, said in (({"_fenced": True}, "owner fenced; deploy it again first"), ({"relay": NS(unknown=True, active=0, counts={}, boots={})}, "owner fenced; deploy it again first"),
                             ({"front": NS(opened=True)}, "a run that was opened is not begun again"), ({"_phase": "OPEN"}, "a run that was opened is not begun again"),
                             ({"_phase": "SEALED_LOCKED"}, "a run that was opened is not begun again"), ({"journal": NS(doc=opened, recovered=True)}, "a run that was opened is not begun again")):
            with self.subTest(change):
                self.assertEqual(self.begin_again(self.owner(**change)), said)
        self.assertEqual(self.begin_again(self.owner(), permit={"member": "seo", "boot": NEXT, "run": RUN}), "start over permission binding")
        ended = self.owner(_phase="READY_CLOSED", child=NS(pid=7, poll=lambda: 1))
        self.assertEqual(self.begin_again(ended), "owner fenced; deploy it again first")

    def test_a_stop_that_is_not_clean_fences(self):
        o = self.owner(_phase="READY_CLOSED", child=NS(pid=7, poll=lambda: None))

        def stop():
            raise Refused("Python nonclean exit")
        o.stop_for_good = stop
        lines = self.begin_again(o)
        self.assertEqual((o.phase, o.fenced, o.journal.doc["run"], lines[-1]["reason"]), ("UNKNOWN", True, RUN, "PYTHON_NONCLEAN_EXIT"))


class ACoordinator(Folder):
    def coordinator(self, doc, owners=None):
        c = Coordinator.__new__(Coordinator)
        c.root, c.path, c.doc = self.d, self.d / "run.json", doc
        c.control_lock, c.normal_active, c.repair_worker, c.starting_over, c.about = threading.RLock(), False, None, False, None
        c.counts = c.counted()
        c.front = NS(opened=False)
        c.front.open, c.front.close = lambda: setattr(c.front, "opened", True), lambda: setattr(c.front, "opened", False)
        c.asked = []

        def client(m):
            def call(path, body):
                c.asked.append((m, path))
                v = owners[m]
                if isinstance(v, Exception):
                    raise v
                return dict(v)
            return NS(call=call)
        c.clients = {m: client(m) for m in MEMBERS}
        return c

    def idle(self, **more):
        receipts = {"%s:%s:%s:1" % (RUN, m, a): {"phase": "DONE", "body": {"action": a}} for m in MEMBERS for a in ("start", "verify", "publish")}
        return {"schema": 1, "run": RUN, "phase": "OPEN", "boots": dict.fromkeys(MEMBERS, BOOT), "receipts": receipts, "barrier": None, "seals": {}, **more}

    def five(self, **more):
        return {m: {"member": m, "boot": BOOT, "phase": "OPEN", "fenced": False, "child_pid": 7, "run": RUN, "operations": {"x": operation("publish")}, **more.get(m, {})} for m in MEMBERS}

    def begin(self, c):
        with patch.object(coordinator.time, "monotonic", iter(range(0, 10**6, 40)).__next__), patch.object(coordinator.time, "sleep", lambda s: None):
            return quiet(c.begin, True)

    def test_a_restart_that_finds_all_as_it_left_it_opens_its_own_gate_only(self):
        for doc in (self.idle(), self.idle(receipts={}, last_success={"run": OTHER}, number=5, schedule=None)):
            c = self.coordinator(doc, {m: {**v, "last_success": doc.get("last_success"), "number": doc.get("number", 0)} for m, v in self.five().items()})
            ok, lines = self.begin(c)
            self.assertEqual((ok, c.front.opened, lines[-1]["reason"], lines[-1]["open"]), (True, True, "FOUND_OPEN", True))
            self.assertEqual({path for _, path in c.asked}, {"/status"})

    def test_every_other_state_stays_shut_and_says_why(self):
        pending = self.idle()
        pending["receipts"][RUN + ":seo:verify:2"] = {"phase": "PENDING"}
        docs = [(self.idle(phase=p), "PHASE_" + p) for p in ("PUBLISHING", "CLOSING", "ALL_STOPPED_LOCKED", "SEALING", "ALL_SEALED", "OPEN_SEALED", "UPLOADING", "FAILED", "COMPLETE", "RETIRED", "FINISHED_CLOSED")]
        docs += [(self.idle(**x), "RUN_NOT_IDLE") for x in ({"schedule": {"due": 1}}, {"barrier": {}}, {"seals": {"seo": 1}}, {"trigger_failure": {}}, {"alert": {}}, {"repair_rpc": {}}, {"boots": {}})]
        docs += [(pending, "OPERATION_NOT_DONE")]
        for doc, word in docs:
            with self.subTest(word):
                c = self.coordinator(doc, self.five())
                ok, lines = self.begin(c)
                self.assertEqual((ok, c.front.opened, lines[-1]["reason"], c.asked), (False, False, "STAYS_SHUT_" + word, []))

    def test_an_owner_that_is_not_as_recorded_keeps_it_shut(self):
        for one, word in (({"boot": NEXT}, "OWNER_BOOT_CHANGED"), ({"fenced": True}, "OWNER_UNCERTAIN"), ({"phase": "VERIFIED_CLOSED"}, "NOT_OPEN_AND_IDLE"), ({"child_pid": None}, "NOT_OPEN_AND_IDLE"), ({"run": OTHER}, "NOT_OPEN_AND_IDLE"),
                          ({"operations": {"x": operation("close", "PENDING")}}, "NOT_OPEN_AND_IDLE"), ({"member": "ledger"}, "OWNER_UNCERTAIN"), ({"last_success": {"run": RUN}}, "KNOWS_ANOTHER_LAST_BACKUP")):
            with self.subTest(one):
                c = self.coordinator(self.idle(), self.five(seo=one))
                ok, lines = self.begin(c)
                self.assertEqual((ok, c.front.opened, lines[-1]["reason"]), (False, False, "STAYS_SHUT_OWNER_SEO_" + word))
        c = self.coordinator(self.idle(), {**self.five(), "seo": Refused("control outcome unavailable")})
        ok, lines = self.begin(c)
        self.assertEqual((ok, c.front.opened, lines[-1]["reason"]), (False, False, "STAYS_SHUT_OWNER_SEO_CONTROL_OUTCOME_UNAVAILABLE"))

    def test_a_rearm_that_did_not_end_keeps_it_shut(self):
        (self.d / "idle-rearm.json").write_text('{"phase":"UNKNOWN"}')
        c = self.coordinator(self.idle(), self.five())
        self.assertEqual(self.begin(c)[1][-1]["reason"], "STAYS_SHUT_REARM_NOT_DONE")

    def test_the_counters_come_from_the_record(self):
        doc = self.idle()
        doc["receipts"][RUN + ":seo:verify:2"] = {"phase": "DONE"}
        doc["receipts"][OTHER + ":seo:close:2"] = {"phase": "DONE"}
        c = self.coordinator(doc)
        self.assertEqual((c.counts["seo", "verify"], c.counts["ledger", "verify"], c.counts.get(("seo", "close"))), (2, 1, None))

    def test_a_real_coordinator_takes_them_over(self):
        doc = self.idle()
        (self.d / "control").mkdir()
        (self.d / "control/run.json").write_bytes(owner_wire.canonical(doc))
        c = Coordinator(self.d / "control", TOKEN, "p" * 32, recover=True, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.addCleanup(c.front.stop)
        self.assertEqual((c.counts["seo", "publish"], c.front.opened), (1, False))

    def test_one_question_without_an_answer_does_not_end_a_run(self):
        five, n = self.five(), []
        c = self.coordinator(self.idle(), five)
        real = c.clients["seo"].call

        def lame(path, body):
            n.append(1)
            if len(n) < 3:
                raise Refused("control outcome unavailable")
            return real(path, body)
        c.clients["seo"].call = lame
        self.assertEqual((c.status("seo")["phase"], len(n)), ("OPEN", 3))
        five["seo"] = {**five["seo"], "fenced": True}
        n.clear()
        with self.assertRaises(Refused):
            c.status("seo")
        self.assertEqual(len(n), 3)  # what an answer says is not asked twice

    def test_a_first_start_that_opened_nothing_begins_again(self):
        doc = {"schema": 1, "run": RUN, "phase": "INITIALIZING", "boots": dict.fromkeys(MEMBERS, BOOT), "barrier": None, "seals": {}, "receipts": {RUN + ":seo:start:1": {"phase": "DONE", "body": {"action": "start"}}}}
        state = {m: {"member": m, "boot": BOOT, "phase": "READY_CLOSED", "fenced": False, "child_pid": 7, "run": RUN, "operations": {}} for m in MEMBERS}
        state["ledger"].update(phase="CLOSED", run=None, child_pid=None)
        c = self.coordinator(doc, state)
        order = []

        def client(m):
            def call(path, body):
                if path == "/submit":
                    order.append(m)
                    self.assertEqual(start_over.permit(c, {"kind": "start-over-permit", **{k: body[k] for k in ("member", "boot", "run")}}), {"member": m, "boot": BOOT, "run": RUN})
                    state[m].update(phase="CLOSED", run=None, child_pid=None)
                return dict(state[m])
            return NS(call=call)
        c.clients = {m: client(m) for m in MEMBERS}
        with patch.object(Coordinator, "start", lambda self: self.front.open()):
            ok, lines = quiet(c.begin, True)
        self.assertEqual((ok, order, [x["reason"] for x in lines]), (True, ["seo", "finance", "compliance", "legal"], ["START_OVER", "FIRST_START", "OPENED"]))
        self.assertNotEqual(c.doc["run"], RUN)
        self.assertEqual((c.counts, json.loads((self.d / "run-before.json").read_text())), ({}, doc))
        with self.assertRaises(Refused):
            start_over.permit(c, {"kind": "start-over-permit", "member": "seo", "boot": BOOT, "run": c.doc["run"]})

    def test_a_first_start_with_a_fenced_owner_waits_for_its_deployment(self):
        doc = {"schema": 1, "run": RUN, "phase": "INITIALIZING", "boots": {}, "barrier": None, "seals": {}, "receipts": {}}
        c = self.coordinator(doc, self.five())
        c.clients["seo"] = NS(call=lambda path, body: (_ for _ in ()).throw(Refused("owner fenced; deploy it again first")) if path == "/submit" else {"member": "seo", "boot": BOOT, "phase": "UNKNOWN", "fenced": True, "child_pid": 7, "run": RUN})
        with self.assertRaises(Refused) as no, contextlib.redirect_stdout(io.StringIO()):
            c.begin(True)
        self.assertEqual((supervisor_log.word(no.exception), no.exception.member, c.doc["run"], c.front.opened), ("OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST", "seo", RUN, False))

    def test_what_is_no_failed_first_start(self):
        good = {"schema": 1, "run": RUN, "phase": "INITIALIZING", "boots": {}, "barrier": None, "seals": {}, "receipts": {}}
        self.assertTrue(start_over.first_start_failed(good))
        for more in ({"phase": "PUBLISHING"}, {"phase": "OPEN"}, {"barrier": {}}, {"seals": {"x": 1}}, {"last_success": {}}, {"receipts": {"x": {"body": {"action": "publish"}}}}, {"receipts": {"x": {}}}):
            self.assertFalse(start_over.first_start_failed({**good, **more}), more)


class WhatTheyAnswer(unittest.TestCase):
    def get(self, port, path, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.request(method, path)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def test_a_closed_owner_says_that_it_lives_and_serves_nothing(self):
        front = Front({"seo": 1}, alive=b'{"supervisor":"alive","open":false}')
        self.addCleanup(front.stop)
        port = front.ports["seo"]
        self.assertEqual(self.get(port, "/health"), (200, b'{"supervisor":"alive","open":false}'))
        for method, path in (("GET", "/"), ("GET", "/health/"), ("GET", "/health?x=1"), ("POST", "/health"), ("GET", "/seo/v1/status")):
            self.assertEqual(self.get(port, path, method)[0], 503, path)
        front.open()
        self.assertEqual(self.get(port, "/health")[0], 503)  # open: only the application answers, and there is none
        plain = Front({"seo": 1})
        self.addCleanup(plain.stop)
        self.assertEqual(self.get(plain.ports["seo"], "/health")[0], 503)

    def test_the_coordinator_says_whether_its_gate_is_open(self):
        front = Front({"seo": 1})
        with patch("intake_gateway.Server", lambda address, handler: FrontServer(("127.0.0.1", 0), handler)):
            s = server(front)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(front.stop)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        for opened in (False, True):
            front.opened = opened
            code, body = self.get(s.server_port, "/health")
            self.assertEqual((code, json.loads(body)), (200, {"supervisor": "alive", "business_readiness": "separate", "open": opened}))


class TheLog(unittest.TestCase):
    def test_a_text_that_is_not_on_the_list_is_never_told(self):
        self.assertEqual(supervisor_log.word(Refused("owner fenced")), "OWNER_FENCED")
        self.assertEqual(supervisor_log.word(Refused("the value " + "x" * 20)), "UNCLASSIFIED_REFUSAL")
        self.assertEqual(supervisor_log.word(KeyError("LEDGER_SERVICE_TOKEN")), "UNEXPECTED")
        _, lines = quiet(supervisor_log.refused, "owner", ValueError("/data/secret"), member="seo")
        self.assertEqual(lines, [{"who": "owner", "member": "seo", "phase": "REFUSED", "reason": "UNEXPECTED"}])

    def test_every_word_is_a_text_that_the_programs_have(self):
        d = Path(owner.__file__).parent
        source = "".join(f.read_text() for f in [*d.glob("*.py"), d.parent / "cold_config.py", d.parent / "backup_config.py", d.parent / "launcher.py"] if f.name != "supervisor_log.py")
        listed = Path(supervisor_log.__file__).read_text().split("for t in (", 1)[1].split("))\ndef word", 1)[0]
        for text in __import__("ast").literal_eval("(" + "\n".join(x for x in listed.splitlines() if not x.strip().startswith("#")) + ")"):
            self.assertIn(text, source)


class ATestAlert(Folder):
    def control(self):
        c = Control(self.d / "monitor.sqlite", TOKEN, first_due=int(time.time()) + 7200, cadence=86400, grace=900)
        self.addCleanup(c.close)
        return c

    def test_a_number_sends_once_for_ever(self):
        from cold_alerts import Alerts
        from resend_receipts import ResendTransportProfile
        sent = []

        def send(request, now):
            sent.append(json.loads(request.body))
            return {"outcome": "accepted", "provider_message_id": "id-%d" % len(sent)}
        c = self.control()
        alerts = Alerts(c, self.d / "outbox", ResendTransportProfile("zbm-backup-alert", "1", "ZBM <alerts@zbestmedia.com>"), send)
        now = datetime.now(timezone.utc)
        self.assertEqual(c.dispatch("/status", {"kind": "test_alert", "number": 1})["delivery"], "NOT_ASKED")
        for _ in range(3):
            c.dispatch("/submit", {"action": "test-alert", "number": 1})
            for _ in range(3):
                with patch("observer_control.time", NS(time=now.timestamp)):
                    quiet(alerts.tick, now)
        self.assertEqual([(x["to"], x["subject"]) for x in sent], [(["andre@zbestmedia.com"], "ZBM backup: TEST"), (["hello@zbestmedia.com"], "ZBM backup: TEST")])
        self.assertIn("Nothing is wrong", sent[0]["text"])
        self.assertEqual(c.dispatch("/status", {"kind": "test_alert", "number": 1}), {"number": 1, "delivery": "ACCEPTED", "provider_message_ids": ["id-1", "id-2"]})
        self.assertEqual(c.dispatch("/status", {"kind": "monitor_status"})["monitoring"]["state"], "ARMED")

    def test_only_a_small_number_and_only_eight_of_them(self):
        c = self.control()
        for bad in (0, 10000, "1", True, None, 1.0):
            with self.assertRaises(Refused):
                c.dispatch("/submit", {"action": "test-alert", "number": bad})
        for n in range(1, 9):
            c.dispatch("/submit", {"action": "test-alert", "number": n})
        with self.assertRaises(Refused):
            c.dispatch("/submit", {"action": "test-alert", "number": 9})
        self.assertEqual(c.dispatch("/submit", {"action": "test-alert", "number": 8})["delivery"], "PENDING")
        c.dispatch("/submit", {"action": "archive-full", "member": "seo", "identity": "0" * 64})  # a real one still has room


class TheNames(unittest.TestCase):
    def test_the_onboarding_name_is_dropped_on_its_own_owner_only(self):
        import sys
        sys.path.insert(0, str(Path(owner.__file__).parents[1]))
        import backup_config as b
        config = b.Config(enabled=True, coordination_token=TOKEN)
        for member, name in b.HELD_ONLY.items():
            self.assertEqual(b.child_environment(member, {name: "d" * 64, "PATH": "/bin"}, config), {"PATH": "/bin"})
            with self.assertRaises(b.Refused):
                b.child_environment(member, {name: TOKEN}, config)
            with self.assertRaises(b.Refused):
                b.child_environment(member, {name + "S": "d" * 64}, config)
        with self.assertRaises(b.Refused):
            b.child_environment("seo", {"SEO_ONBOARDING_CALLER_TOKEN": "d" * 64}, config)


if __name__ == "__main__":
    unittest.main()
