"""Every role that runs in production has a walk here from its beginning to its end, with the real programs, their real locks and threads, and the real wire
over loopback: the normal role (first start, a backup, a reopening) and the recovery (from its order to OPEN, a stop in the middle, a second order, a backup after it).
A new role gets its walk here before it is used. Imitated coordinators hid that a recovery locked itself at its last step (R36-SPL-1).

Stand-ins: names lead to loopback ports; the applications, the gates and restic as in five_owners.py; the data of a restore, Stripe and what is read from the applications."""
import contextlib
import hashlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import b2_catalog
import coordinator
import coordinator_rearm
import five_owners as five
import original_repair
import owner_rearm
import owner_wire
import recovery_controller
import recovery_event
import recovery_owner
import recovery_service
import repair_cli
import self_open
from b2_catalog import CATBASE
from cold_capture import source_inventory
from five_owners import TOKEN
from observer_control import Control
from owner_wire import MEMBERS, Client, NoAnswer, Refused, canonical

OLD = "cold-" + "a" * 32
AGAIN = owner_wire.again
QUICK = NS(time=time.time, monotonic=lambda: time.monotonic() * 20, sleep=lambda s: time.sleep(s / 20))
SCOPE = {**{k: k + "_test" for k in ("account", "invoice", "client", "session", "payment_intent", "acceptance", "tenant", "audit")}, "mode": "TEST", "account": "acct_test"}
EVENT = canonical({"id": "evt_one", "type": "charge.refunded", "livemode": False, "created": 100, "api_version": "2026-09-30.endive", "data": {"object": {"id": "ch_test", "payment_intent": "pi_test"}}})
EVENTS = {"evt_one": {"type": "charge.refunded", "object_id": "ch_test", "created": 100, "object_sha256": hashlib.sha256(canonical(json.loads(EVENT)["data"]["object"])).hexdigest()}}
LOCATOR = {"schema": "b2-catalog-locator-v1", "set_id": OLD, "repository": CATBASE + OLD, **{k: "b" * 64 for k in ("snapshot", "catalog_sha256", "members_sha256", "seals_sha256")}}
ORDER = {"kind": "recover", "selection": {"locator": LOCATOR, "cutoff_utc": "2026-12-01T00:00:00Z"}, "scope": SCOPE}


def again(ask, seconds=30):
    """owner_wire.again by the quick clock."""
    end = QUICK.monotonic() + seconds
    while True:
        try:
            return ask()
        except Refused as exc:
            if not owner_wire.lost(exc) or QUICK.monotonic() > end:
                raise
        QUICK.sleep(.5)


class Walk(unittest.TestCase):
    def setUp(self):
        self.base, self.ports, self.lost, self.how, self.sent, self.away = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(), {}, set(), None, [], None
        true, call, guard = socket.getaddrinfo, Client.call, threading.Lock()

        def names(host, port, *a, **k):
            if isinstance(host, str) and host.endswith(".railway.internal"):
                if host.split(".")[0] not in self.ports:
                    raise socket.gaierror("no such name")
                return true("127.0.0.1", self.ports[host.split(".")[0]], *a, **k)
            return true(host, port, *a, **k)

        def lossy(client, path, body):
            """how: None, or every different message is lost once, on its way there or on its way back."""
            part = (client.member, path, body.get("action") or body.get("kind"), body.get("phase"))
            self.sent.append(part)
            if self.away and (self.away[2] or part == self.away[0]):  # from this part on nobody hears anybody, for so many seconds of the programs
                self.away[2] = self.away[2] or QUICK.monotonic() + self.away[1]
                if QUICK.monotonic() < self.away[2]:
                    raise NoAnswer("TimeoutError")
                self.away = None
            key = client.member.encode() + path.encode() + canonical(body)
            with guard:
                first = self.how is not None and key not in self.lost
                self.lost.add(key)
            if not first:
                return call(client, path, body)
            if self.how == "the answer":
                with contextlib.suppress(Refused):
                    call(client, path, body)
            raise NoAnswer("TimeoutError")
        for thing, name, value in ((socket, "getaddrinfo", names), (Client, "call", lossy), (os, "fsync", lambda fd: None), (coordinator, "Front", five.Front), (coordinator, "time", QUICK), (coordinator_rearm, "time", QUICK), (repair_cli, "time", QUICK),
                                   (b2_catalog.Catalog, "publish", five.publish_catalog), *((m, "require_quiescent", lambda: None) for m in (original_repair, owner_rearm)), *((m, "require_fresh_namespace", lambda: None) for m in (original_repair, owner_rearm))):
            self.enterContext(patch.object(thing, name, value))
        # what is asked again waits by the clock of the programs; the answers themselves have their true time
        for module in [m for m in sys.modules.values() if m is not owner_wire]:
            for name in ("again", "asked_again"):
                if getattr(module, name, None) is AGAIN:
                    self.enterContext(patch.object(module, name, again))
        for module in (recovery_controller, recovery_event):
            self.enterContext(patch.object(module, "time", QUICK))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.living = {}
        self.w = NS(base=self.base, c=None, b2={})
        self.owners = {m: self.deploy(m) for m in MEMBERS}
        self.observer = Control(self.base / "observer/monitor.sqlite", TOKEN, first_due=int(time.time()) - 5, cadence=86400, grace=900)
        self.addCleanup(self.observer.close)
        self.serve("observer", self.observer.dispatch)
        self.client = Client("coordinator", "coordinator.railway.internal", 27002, TOKEN, 8)

    def serve(self, who, dispatch):
        s = owner_wire.Server(("127.0.0.1", 0), TOKEN, dispatch)
        self.ports[who] = s.server_address[1]
        threading.Thread(target=s.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(lambda: (s.shutdown(), s.server_close()))

    def deploy(self, m):
        o = five.Owner(self.w, m)
        self.living[id(o)] = o
        o.env["FIN_STRIPE_LIVE"] = "0"
        o.layout.backup.mkdir(exist_ok=True)
        o.token = TOKEN
        recovery_owner.install(o)
        self.serve(m, lambda path, body: o.dispatch(path, body))
        self.addCleanup(self.gone, o)
        return o

    def gone(self, o):
        """Its process has ended."""
        if self.living.pop(id(o), None):
            o.journal.close()
            o.release_guard()

    def paths(self, c):
        (self.base / "catalogs").mkdir(exist_ok=True)
        c.catalog.paths = lambda run: (self.base / "catalogs" / run, c.root / ("catalog-" + run + ".json"))

    def soon(self, what, seconds=60):
        end = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), end, "it does not come to an end")
            time.sleep(.02)

    def a_day(self, c):
        """The daily trigger over the wire, and the backup until its end."""
        due = again(lambda: self.client.call("/status", {"kind": "scheduled_backup"}))["observer"]["monitoring"]["expected_due"]
        answer = again(lambda: self.client.call("/submit", {"kind": "scheduled_backup", "due": due}))
        self.assertTrue(answer["accepted"] or answer.get("active") or answer["completed"], answer)
        self.soon(lambda: not c.scheduled_worker.is_alive())
        now = iter(range(int(time.time()), 2 ** 40, 31))
        look = self_open.SelfOpen(c, now=lambda: next(now))
        self.soon(lambda: look.look() == "FINE")
        self.assertEqual((len(self.w.b2), bool(c.doc["last_success"]), self.gates(c)), (5, True, [True] * 6))
        self.assertEqual(self.observer.schedule.current()["phase"], "COMPLETE")

    def gates(self, c):
        return [c.front.opened, *(o.front.opened for o in self.owners.values())]


class TheNormalRole(Walk):
    def test_first_start_backup_and_reopening(self):
        for self.how in (None, "the order", "the answer"):
            with self.subTest(lost=self.how):
                if self.how:
                    self.doCleanups()
                    self.setUp_again()
                c = self.w.c = coordinator.Coordinator(self.base / "coordinator", TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
                self.paths(c)
                self.serve("coordinator", c.catalog_status)
                self.assertTrue(c.begin(False))
                self.assertEqual(self.gates(c), [True] * 6)
                self.a_day(c)
                self.gone(self.owners["seo"])
                self.owners["seo"] = self.deploy("seo")  # killed: a person opens
                for _ in range(4):  # a refusal has shut nobody, and the person gives the same command again
                    with contextlib.suppress(Refused):
                        repair_cli.operator_reopen(self.client)
                        break
                    self.assertTrue(self.how and c.front.opened)
                look = self_open.SelfOpen(c)
                self.soon(lambda: look.look() == "FINE")
                self.assertEqual(self.gates(c), [True] * 6)
                os.close(c.owner_fd)

    def setUp_again(self):
        how = self.how
        self.setUp()
        self.how = how


class TheRecovery(Walk):
    def role(self, **wrong):
        """The role recover on an empty volume, and five services whose stores were just restored."""
        members = {m: self.digest(m) for m in MEMBERS}
        members.update(wrong)
        data = {"state": "DATA_RESTORED_CLOSED", "business_admission": "NOT_OPENED", "selected_catalog": {"set_id": OLD}, "data": {"members": members}}
        (self.owners["finance"].source / "fin_log.jsonl").write_bytes(b"{}\n" * 9000)
        members["finance"] = members["finance"] if "finance" in wrong else self.digest("finance")
        real, self.events = recovery_controller.observation, []
        provider = NS(inventory=lambda: {"account": SCOPE["account"], "mode": "TEST", "events": EVENTS}, reconcile=lambda *a: {"reconciled": True})
        for thing, name, value in ((recovery_controller, "restore_group", lambda v, t: data), (recovery_controller, "provider_scope", lambda *a: provider), (recovery_controller, "observation", lambda co, m, key, sample: real(co, m, key, sample) if key == "finance-log" else [] if key == "ledger" else {}), (recovery_event.RecoveryEvents, "native", lambda o, raw, signature, eid: self.events.append(eid) or {"event_id": eid}),
                                   (recovery_controller, "business_checks", lambda *a: {}), (recovery_service.Service, "deliveries", lambda s, inventory: iter([(EVENT, "t=1,v1=" + "c" * 64)]))):
            self.enterContext(patch.object(thing, name, value))
        self.enterContext(patch("provider_recovery.transport_from_key", lambda *a: None))
        cfg = {"token": TOKEN, "password": "p" * 40, "credentials": {"key_id": "k" * 25, "key": "s" * 31}, "stripe_key": "_".join(("sk", "test", "x")), "gateway_auth": {}}
        s = recovery_service.Service(self.base / "recover", cfg)
        make = recovery_service.construct_coordinator

        def construct(root, cfg):
            c = self.w.c = make(root, cfg)
            self.paths(c)
            self.addCleanup(os.close, c.owner_fd)
            return c
        self.enterContext(patch.object(recovery_service, "construct_coordinator", construct))
        self.serve("coordinator", s.dispatch)
        self.addCleanup(os.close, s.fd)
        return s

    def digest(self, m):
        return {"manifest_sha256": hashlib.sha256(canonical({"member": m, "set_id": OLD, "files": source_inventory(self.owners[m].source, m)})).hexdigest()}

    def order(self):
        with contextlib.suppress(NoAnswer):
            return self.client.call("/submit", ORDER)
        return again(lambda: self.client.call("/submit", ORDER))  # the same order: it has begun, or it begins now

    def recovers(self, how):
        s = self.role()
        self.how = how
        self.assertEqual(self.order()["state"], "RUNNING")
        self.soon(lambda: s.state != "RUNNING", 100)
        self.assertEqual((s.state, self.gates(s.co), self.events), ("OPEN", [True] * 6, ["evt_one"]))
        self.assertEqual(json.loads((self.base / "recover/recovery-service-result.json").read_text())["maintenance_run"], s.co.doc["run"])
        self.assertNotEqual(s.co.doc["run"], OLD)
        self.assertEqual(self.order()["state"], "OPEN")  # once more: it says how it stands and begins nothing
        self.a_day(s.co)
        self.assertEqual(s.state, "OPEN")

    def test_from_the_order_to_open_and_the_first_backup(self):
        self.recovers(None)

    def test_every_order_is_lost_once(self):
        self.recovers("the order")

    def test_every_answer_is_lost_once(self):
        self.recovers("the answer")

    def test_an_outage_at_each_part(self):
        """R36 Blackout: nobody hears anybody for 10, 40 or 90 s, from each kind of message on. A recovery that nothing contradicts goes on."""
        s = self.role()
        self.order()
        self.soon(lambda: s.state != "RUNNING")
        self.assertEqual(s.state, "OPEN")
        parts = sorted({p for p in self.sent if p[0] in ("finance", "coordinator") and p[1:] != ("/submit", "recover", None)}, key=str)
        self.assertGreater(len(parts), 14)
        for part in parts:
            for seconds in (10, 40, 90) if part[2] in ("recovery-bind", "recovery-event") else (90,):
                with self.subTest(part, seconds=seconds):
                    self.doCleanups()
                    self.setUp()
                    s = self.role()
                    self.away = [part, seconds, None]
                    self.order()
                    self.soon(lambda s=s: s.state != "RUNNING")
                    self.assertEqual((s.state, self.events, self.away), ("OPEN", ["evt_one"], None))

    def test_stopped_in_the_middle(self):
        """At every publication, at the entrance, and long before: it is locked at once, the entrance stays shut, and no second order begins anything."""
        for at in ("start", "publish", "after the last publication", "the entrance"):
            with self.subTest(at):
                self.doCleanups()
                self.setUp()
                s, seen = self.role(), []
                real = coordinator.Coordinator.send

                def send(c, m, body, at=at, real=real, seen=seen, s=s):
                    if body["action"] == at and m == "legal" and not seen:
                        seen.append(1)
                        s.fail()  # its time is over, or the platform ends it
                    no = real(c, m, body)
                    if at == "after the last publication" and body["action"] == "publish" and m == MEMBERS[-1] and not seen:
                        seen.append(1)
                        s.fail()
                        seen.append(enters := [])
                        s.co.front.close = lambda: None  # what would close it again is not what is looked at
                        true = type(s.co.front).open
                        self.enterContext(patch.object(type(s.co.front), "open", lambda front, true=true: enters.append(front is s.co.front) or true(front)))
                    return no
                with patch.object(coordinator.Coordinator, "send", send), patch.object(recovery_service.controller, "retain_locked", lambda *a, **k: seen.append("told")):
                    if at == "the entrance":
                        five_open = five.Front.open

                        def opens(front, five_open=five_open, s=s):
                            if s.co is not None and front is s.co.front:
                                threading.Thread(target=s.fail).start()
                                time.sleep(.2)
                            five_open(front)
                        with patch.object(five.Front, "open", opens):
                            self.order()
                            self.soon(lambda s=s: not s.worker.is_alive())
                    else:
                        self.order()
                        self.soon(lambda s=s: not s.worker.is_alive())
                    self.soon(lambda s=s: s.state == "LOCKED")
                    self.soon(lambda s=s: not s.co.front.opened)
                self.assertIn("told", seen)
                self.assertFalse([x for x in seen if type(x) is list and True in x])
                self.assertEqual((self.order()["state"], s.worker.is_alive(), s.co.front.opened), ("LOCKED", False, False))
                self.assertFalse((self.base / "recover/recovery-service-result.json").exists())

    def test_what_was_restored_is_not_what_is_mounted(self):
        s = self.role(legal={"manifest_sha256": "0" * 64})
        self.order()
        self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((s.state, self.gates(s.co)), ("LOCKED", [False] * 6))
        self.assertEqual([o.journal.doc["operations"] for o in self.owners.values()], [{}] * 5)  # nobody was started


if __name__ == "__main__":
    unittest.main()
