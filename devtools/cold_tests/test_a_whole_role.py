"""Every role that runs in production has a walk here from its beginning to its end, with the real programs, their real locks and threads, and the real wire
over loopback: the normal role (first start, a backup, a reopening) and the recovery (from its order to OPEN, a stop in the middle, a second order, a backup after it).
A new role gets its walk here before it is used. Imitated coordinators hid that a recovery locked itself at its last step (R36-SPL-1).

Stand-ins: names lead to loopback ports; the applications, the gates and restic as in five_owners.py; the data of a restore, Stripe and what is read from the applications."""
import ast
import contextlib
import fcntl
import hashlib
import http.client
import importlib
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path
import b2_adapter
import b2_catalog
import coordinator
import coordinator_rearm
import could_book
import five_owners as five
import left_in_order
import member_restore
import original_repair
import owner
import owner_rearm
import owner_wire
import observer_control
import recovery_controller
import recovery_event
import recovery_gateway
import recovery_operator
import recovery_owner
import recovery_owner_boot
import recovery_service
import remote_restore
import repair_cli
import restore_again
import scheduled_trigger
import self_open
import standing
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
def a_copy():
    """What B2 holds of the five: the files, the manifests, the catalog and its locator."""
    files = {m: {"store": b"", original_repair.LOCK[m]: b""} for m in MEMBERS}
    files["finance"]["fin_log.jsonl"] = b'{"data":{}}\n' * 9000
    manifests = {m: {"member": m, "set_id": OLD, "files": {n: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()} for n, raw in files[m].items()}} for m in MEMBERS}
    members = {m: {"schema": "b2-restic-member-v1", "set_id": OLD, "member": m, "repository": b2_adapter.BASE + OLD + "/" + m, "source_snapshot": "1" * 64, "snapshot": "2" * 64, "manifest_sha256": b2_adapter.digest(manifests[m]), "seal_sha256": "3" * 64,
                   "verification": "full-read-data-and-exact-file-dumps"} for m in MEMBERS}
    cat = {"schema": "b2-restic-catalog-v1", "set_id": OLD, "members": members, "seals_sha256": "4" * 64}
    return files, manifests, cat, {"schema": "b2-catalog-locator-v1", "set_id": OLD, "repository": CATBASE + OLD, "snapshot": "5" * 64, "catalog_sha256": b2_adapter.digest(cat), "members_sha256": b2_adapter.digest(members), "seals_sha256": "4" * 64}


FILES, MANIFESTS, CATALOG, LOCATOR = a_copy()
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
        self.living, self.shift, self.boots = {}, 0, {}
        clock = NS(time=lambda: time.time() + self.shift, monotonic=time.monotonic, sleep=time.sleep)
        for module in (observer_control, could_book, scheduled_trigger):
            self.enterContext(patch.object(module, "time", clock))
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

    owner_of_a_store = five.Owner

    def deploy(self, m):
        o = self.made(m)
        self.serve(m, lambda path, body: o.dispatch(path, body))
        return o

    def made(self, m):
        o = self.owner_of_a_store(self.w, m)
        self.living[id(o)] = o
        o.env["FIN_STRIPE_LIVE"] = "0"
        o.layout.backup.mkdir(exist_ok=True)
        o.token = TOKEN
        recovery_owner.install(o)
        self.addCleanup(self.gone, o)
        return o

    def gone(self, o):
        """Its process has ended."""
        if self.living.pop(id(o), None):
            getattr(o, "end", lambda: None)()
            o.release_guard()
            if o.journal.fd is not None:
                o.journal.close()

    def paths(self, c):
        (self.base / "catalogs").mkdir(exist_ok=True)
        c.catalog.paths = lambda run: (self.base / "catalogs" / run, c.root / ("catalog-" + run + ".json"))

    def soon(self, what, seconds=60):
        end = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), end, "it does not come to an end")
            time.sleep(.02)

    def a_day(self, c, copies=5):
        """The daily trigger over the wire, and the backup until its end."""
        due = again(lambda: self.client.call("/status", {"kind": "scheduled_backup"}))["observer"]["monitoring"]["expected_due"]
        answer = again(lambda: self.client.call("/submit", {"kind": "scheduled_backup", "due": due}))
        self.assertTrue(answer["accepted"] or answer.get("active") or answer["completed"], answer)
        self.soon(lambda: not c.scheduled_worker.is_alive())
        now = iter(range(int(time.time()) + self.shift, 2 ** 40, 31))
        look = self_open.SelfOpen(c, now=lambda: next(now))
        self.soon(lambda: look.look() == "FINE")
        self.assertEqual((len(self.w.b2), bool(c.doc["last_success"]), self.gates(c)), (copies, True, [True] * 6))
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

    def test_silences_that_add_up_while_all_are_shut(self):
        """R37-BLA-6 and condition E. Each step of a backup finds a silence of 280 s. A person hears of it once they are 900 s together, and who is waited for. It goes on by itself, and
        ends well if they end; the only end is the limit that the backup has already."""
        for steps, told, ended in ((2, False, True), (6, True, True), (30, True, False)):
            with self.subTest(steps):
                self.doCleanups()
                self.setUp()
                fast = NS(time=time.time, monotonic=lambda: time.monotonic() * 100, sleep=lambda s: time.sleep(s / 100))
                c = self.w.c = coordinator.Coordinator(self.base / "coordinator", TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
                self.addCleanup(os.close, c.owner_fd)
                self.paths(c)
                self.serve("coordinator", c.catalog_status)
                self.assertTrue(c.begin(False))
                silent, seen, real = [None, 0], set(), Client.call

                def call(client, path, body, silent=silent, seen=seen, real=real, steps=steps):
                    if client.member in MEMBERS and not c.front.opened:
                        if path == "/submit" and body["operation"] not in seen and len(seen) < steps:
                            seen.add(body["operation"])
                            silent[:] = [client.member, fast.monotonic() + 280]
                        if client.member == silent[0] and fast.monotonic() < silent[1]:
                            raise NoAnswer("TimeoutError")
                    return real(client, path, body)
                with patch.object(Client, "call", call), patch.object(coordinator, "time", fast):
                    due = self.client.call("/status", {"kind": "scheduled_backup"})["observer"]["monitoring"]["expected_due"]
                    began = fast.monotonic()
                    self.assertTrue(self.client.call("/submit", {"kind": "scheduled_backup", "due": due})["accepted"])
                    look, words = self_open.SelfOpen(c), set()
                    while c.scheduled_worker.is_alive():
                        look.look()
                        state = self.observer.schedule.meta("state")
                        if state["trouble"] and state["trouble"]["word"].startswith("NO_ANSWER"):
                            words.add((state["trouble"]["word"], state["trouble"]["member"], state["trouble"]["command"]))
                        time.sleep(.01)
                    took = fast.monotonic() - began
                self.assertEqual({w for w, _, _ in words}, {"NO_ANSWER_FOR_15_MINUTES_WHILE_BACKUP_HAS_ALL_SHUT"} if told else set())
                self.assertEqual({x for _, _, x in words}, {self_open.HEARD} if told else set())
                if told:
                    self.assertTrue({m for _, m, _ in words} - {None})  # who is waited for
                    self.assertIn("NO_ANSWER_FOR_15_MINUTES_WHILE_BACKUP_HAS_ALL_SHUT", sys.stdout.getvalue())
                if ended:
                    self.soon(lambda look=look: look.look() == "FINE")
                    self.assertEqual((bool(c.doc["last_success"]), self.gates(c), self.observer.schedule.meta("state")["trouble"]), (True, [True] * 6, None))
                else:
                    self.assertLess(took, 2400 + 300 + 100)
                    self.assertGreater(took, 2300)
                    self.assertFalse(c.front.opened)

    def test_the_last_word_of_an_opening_cannot_be_written(self):
        """R37-BLA-5, at the coordinator itself: all six are open, nobody is shut for it, and the look writes it."""
        c = self.w.c = coordinator.Coordinator(self.base / "coordinator", TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        real, broken = c.update, [3]

        def update(**fields):
            if fields == {"phase": "OPEN"} and broken[0]:
                broken[0] -= 1
                raise OSError(28, "No space left on device")
            real(**fields)
        c.update = update
        self.assertTrue(c.begin(False))
        self.assertEqual((c.doc["phase"], self.gates(c)), ("PUBLISHING", [True] * 6))
        look = self_open.SelfOpen(c)
        for _ in range(2):
            self.assertIn("NO_BACKUP_CAN_BEGIN", look.look())
            self.assertEqual(self.gates(c), [True] * 6)
        self.assertEqual((look.look(), c.doc["phase"]), ("FINE", "OPEN"))
        self.a_day(c)

    def setUp_again(self):
        how = self.how
        self.setUp()
        self.how = how


class Killed(BaseException):
    """The process has ended: no program catches that as a refusal."""


class Restored(five.Owner):
    """Its application is a real process, so that its end can be proved."""

    def start(self, initial=False):
        out = super().start(initial)
        self.child = subprocess.Popen(["sleep", "900"], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out

    def end(self):
        child = self.child
        if child is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()

    def stop(self, seconds=40):
        self.end()
        super().stop(seconds)


class TheRecovery(Walk):
    owner_of_a_store = Restored

    def role(self):
        """The role recover and five services, each on its own empty volume. All programs are the real ones, also the restore; its answers of B2 are made here."""
        real, self.events, self.restored, self.asked, self.answers = recovery_controller.observation, [], [], [], []
        for m in MEMBERS:
            self.gone(self.owners[m])
            shutil.rmtree(self.base / m)
            for name in (m, "control", "backup"):
                (self.base / m / name).mkdir(mode=0o700, parents=True)
            self.waits(m)
        self.says_no = {}

        def asked(what, value):
            def ask(*a, **k):
                self.asked.append(what)
                if what in self.says_no:
                    raise self.says_no[what]
                return value(*a, **k)
            return ask
        self.provider = NS(inventory=asked("the events at Stripe", lambda: {"account": SCOPE["account"], "mode": "TEST", "events": EVENTS}), reconcile=asked("the money", lambda *a: {"reconciled": True}))
        for thing, name, value in ((member_restore, "_privileged", lambda: None), (member_restore, "run_fixed", self.bucket), (b2_adapter, "verify_binary", lambda: None), (member_restore.os, "fchown", lambda *a: None),
                                   (member_restore, "Path", lambda p: self.base / self.restoring if p == "/data" else Path(p)), (restore_again.os, "chown", lambda *a: None),
                                   (remote_restore, "readable", lambda *a: self.catalog()), (recovery_controller, "provider_scope", lambda *a: self.provider), (recovery_controller, "observation", lambda co, m, key, sample: real(co, m, key, sample) if key == "finance-log" else [] if key == "ledger" else {}),
                                   (recovery_event.RecoveryEvents, "native", lambda events, raw, signature, eid: self.books(events, eid)), (recovery_controller, "business_checks", asked("the business", lambda *a: {}))):
            self.enterContext(patch.object(thing, name, value))
        self.enterContext(patch("provider_recovery.transport_from_key", lambda *a: None))
        self.cfg = {"token": TOKEN, "password": "p" * 40, "credentials": {"key_id": "k" * 25, "key": "s" * 31}, "stripe_key": "_".join(("sk", "test", "x")), "gateway_auth": {"service_token": "service", "caller_token": "caller"}}
        make = recovery_service.construct_coordinator

        def construct(root, cfg):
            c = self.w.c = make(root, cfg)
            self.paths(c)
            return c
        self.enterContext(patch.object(recovery_service, "construct_coordinator", construct))
        self.s = None
        s = self.deployed()
        over = threading.Event()
        stripe = threading.Thread(target=self.stripe, args=(over,), daemon=True)
        stripe.start()
        self.addCleanup(lambda: (over.set(), stripe.join()))
        self.addCleanup(lambda: self.ends(self.s))
        return s

    def ends(self, s):
        """The process of the role has ended: whatever it still does reaches nobody and nothing."""
        s.fail()
        if s.worker is not None:
            s.worker.join()
        if s.fd is not None:
            os.close(s.fd)
            s.fd = None
        if s.co is not None:
            os.close(s.co.owner_fd)
            s.co = None

    def deployed(self):
        """The role is deployed: the first time, or again on the same volume."""
        if self.s is not None:
            self.ends(self.s)
        s = self.s = recovery_service.Service(self.base / "recover", self.cfg)
        self.serve("coordinator", s.dispatch)
        return s

    def stripe(self, over):
        """Stripe sends its event again and again, each time with a new signature, until it hears 200. That may only come from the ordinary entrance."""
        at = 100
        gateway = recovery_gateway.server(NS(inbox=NS(accept=lambda e: self.s.inbox.accept(e)), gateway_auth=self.cfg["gateway_auth"], is_open=lambda: False), ("127.0.0.1", 0))
        thread = threading.Thread(target=gateway.serve_forever, args=(.02,), daemon=True)
        thread.start()
        while not over.wait(.05):
            at += 1
            c = http.client.HTTPConnection("127.0.0.1", gateway.server_port, timeout=5)
            with contextlib.suppress(OSError):
                c.request("POST", "/fin/v1/stripe/events", canonical({"request_id": "stripe-%d" % at, "payload": EVENT.decode(), "signature": "t=%d,v1=%s" % (at, "c" * 64)}), {"Authorization": "Bearer service", "X-FIN-Caller-Token": "caller"})
                self.answers.append(c.getresponse().status)
            c.close()
        gateway.shutdown()
        gateway.server_close()
        thread.join()

    def books(self, events, eid):
        """Finance takes the event into its own log."""
        self.events.append(eid)
        with (events.o.source / "fin_log.jsonl").open("ab") as f:
            f.write(canonical({"data": {"ops": [["put", {"coll": "stripe_events", "id": eid, "rec": {"event_id": eid, "type": EVENTS[eid]["type"], "object_id": EVENTS[eid]["object_id"], "status": "posted"}}]]}}) + b"\n")
        return {"event_id": eid}

    def booked(self):
        return (self.owners["finance"].source / "fin_log.jsonl").read_bytes().count(b'"coll":"stripe_events"')

    def bucket(self, argv, **kw):
        repo, args = argv[argv.index("-r") + 1], argv[argv.index("-r") + 2:]
        catalog = "/catalog/" in repo
        m = repo.rsplit("/", 1)[1]
        if args[0] == "check":
            return b""
        if args[0] == "ls":
            return b"\n".join(canonical({"type": "file", "path": n}) for n in (["/catalog.json"] if catalog else ["/manifest.json", *("/" + n for n in FILES[m])]))
        if catalog:
            return canonical(CATALOG)
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as t:
            for name, raw in {"manifest.json": canonical(MANIFESTS[m]), **FILES[m]}.items():
                info = tarfile.TarInfo(name)
                info.size = len(raw)
                t.addfile(info, io.BytesIO(raw))
        return out.getvalue()

    def catalog(self):
        """The one look at B2 before anything is begun."""

    def waits(self, m):
        """A service with BACKUP_RECOVERY_MODE=1 is deployed on its volume, as launcher.py decides."""
        if m in self.boots and self.boots[m].owner is not None:
            self.gone(self.boots[m].owner)
        if recovery_owner_boot.over(self.base / m, m):
            self.owners[m] = self.deploy(m)
            return

        def restore(member, password, credentials, locator):
            self.restored.append(member)
            self.restoring = member
            return member_restore.restore_member(member, password, credentials, locator, volume_root="/data")

        def construct(cfg):
            self.owners[m] = self.made(m)
            return self.owners[m]
        cfg = {"member": m, "app_env": {}, "coord_token": TOKEN, "backup_password": "p" * 40, "runtime_inputs": {}, "transport_credentials": {"key_id": "k" * 25, "key": "s" * 31}}
        boot = self.boots[m] = recovery_owner_boot.RestoreBoot(cfg, root=self.base / m, restore=restore, construct=construct, prerequisites=lambda cfg: None, front=five.Front())
        self.serve(m, lambda path, body: boot.dispatch(path, body))
        self.addCleanup(lambda: boot.worker and boot.worker.join())

    def order(self):
        with contextlib.suppress(NoAnswer):
            return self.client.call("/submit", ORDER)
        return again(lambda: self.client.call("/submit", ORDER))  # the same order: it has begun, or it begins now

    def recovers(self, how):
        s = self.role()
        self.how = how
        self.assertIn(self.order()["state"], ("CHECKS", "RUNNING"))
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"), 100)
        self.assertEqual((s.state, s.why), ("OPEN", None))
        self.assertEqual((self.gates(s.co), self.events, self.booked()), ([True] * 6, ["evt_one"], 1))
        self.assertEqual(set(self.answers), {503})  # Stripe hears no yes before the opening
        self.assertEqual(json.loads((self.base / "recover/recovery-service-result.json").read_text())["maintenance_run"], s.co.doc["run"])
        self.assertNotEqual(s.co.doc["run"], OLD)
        self.assertEqual(self.order()["state"], "OPEN")  # once more: it says how it stands and begins nothing
        self.a_day(s.co)
        self.assertEqual(s.state, "OPEN")

    def test_from_the_order_to_open_and_the_first_backup(self):
        self.recovers(None)

    def opened(self):
        """A recovery that has ended well, and what a real restore leaves on each volume."""
        s = self.role()
        self.order()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"), 100)
        self.assertEqual(s.state, "OPEN")
        return s

    def restarted(self, names, variable, clean=True):
        """As launcher.py decides: which program starts on that volume."""
        for m in names:
            o = self.owners[m]
            if clean:
                left_in_order.leave(o, 5)
            self.gone(o)
        for m in names:
            self.assertTrue(recovery_owner_boot.over(self.base / m, m))
            ordinary = variable == "0" or recovery_owner_boot.over(self.base / m, m)
            self.assertTrue(ordinary)
            self.owners[m] = self.deploy(m)

    def its_place(self, s, c, role):
        """The program at the place of the coordinator ends in good order, and one with this role starts on its volume, as admin_entrypoint decides."""
        told = []
        with patch.object(recovery_service.controller, "retain_locked", lambda *a, **k: told.append(a)):
            if s is not None:
                s.close()
        self.assertEqual(told, [])  # nothing is locked, and nobody is told so
        fcntl.flock(c.owner_fd, fcntl.LOCK_UN)
        self.assertTrue(role == "coordinator" or recovery_service.over(self.base / "recover"))
        c = self.w.c = coordinator.Coordinator(self.base / "recover", TOKEN, "p" * 40, recover=True, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        c.begin(True)
        return c

    def test_life_after_a_recovery(self):
        """R37-NEM-1, 2. Any of the six restarts, or all, before the first backup and after it, whatever the variables say: all open by themselves, and the next backups are complete."""
        everybody = ("the place", *MEMBERS)
        for who in (("finance",), MEMBERS, ("the place",), everybody):
            for variable in ("1", "0"):
                with self.subTest(who, variable=variable):
                    self.doCleanups()
                    self.setUp()
                    s = self.opened()
                    c, now = s.co, int(time.time())
                    for day in (1, 2):
                        self.restarted([m for m in MEMBERS if m in who], variable)
                        if "the place" in who:
                            c, s = self.its_place(s, c, "recover" if variable == "1" else "coordinator"), None
                        look = self_open.SelfOpen(c, now=lambda day=day, now=now: now + 86400 * day)
                        self.soon(lambda look=look: look.look() == "FINE")
                        self.assertEqual(self.gates(c), [True] * 6)
                        self.a_day(c, 5 * day)
                        self.shift += 86400
                    self.assertFalse((self.base / "recover/recovery-locked.json").exists())

    def test_killed_after_a_recovery(self):
        """Without a clean stop a person opens, as ever."""
        s = self.opened()
        self.restarted(["legal"], "1", clean=False)
        look = self_open.SelfOpen(s.co)
        self.assertEqual({look.look() for _ in range(3)}, {"STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER"})
        repair_cli.operator_reopen(self.client)
        self.soon(lambda: look.look() == "FINE")
        self.a_day(s.co)

    def test_a_stop_at_each_part(self):
        """Stopped before the line: nobody is open, no volume says that it is over, and the same trigger begins again from the start. After it: it is over, and a person gives reopen."""
        for at in ("recovery-restore", "start", "recovery-event", "recovery-bootstrap-retire", "publish"):
            with self.subTest(at):
                self.doCleanups()
                self.setUp()
                s, real, seen = self.role(), Client.call, []

                def call(client, path, body, at=at, real=real, seen=seen, s=s):
                    if path == "/submit" and body.get("action") == at and client.member in ("legal", "finance") and not seen:
                        seen.append(1)
                        with patch.object(threading.Thread, "join", lambda *a: None):  # it is this very worker that is stopped
                            s.close()
                    return real(client, path, body)
                with patch.object(Client, "call", call):
                    self.order()
                    self.soon(lambda s=s: not s.worker.is_alive())
                over = at == "publish"
                self.assertEqual((seen, recovery_service.over(self.base / "recover")), ([1], over))
                self.assertFalse((self.base / "recover/recovery-locked.json").exists())
                if over:
                    self.opens_the_rest()
                    continue
                self.assertEqual([recovery_owner_boot.over(self.base / m, m) or o.front.opened for m, o in self.owners.items()], [False] * 5)
                s = self.deployed()
                self.assertEqual((s.state, s.why["word"], s.tries), ("WAIT", "THE_ROLE_WAS_STOPPED_IN_THE_MIDDLE", 1))
                self.goes_well(s, 2)

    def goes_well(self, s, tries):
        """The same trigger: from the start to its good end, the event is booked once in the store that counts, and the next backup is complete."""
        self.order()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual((s.state, s.why, s.tries), ("OPEN", None, tries))
        self.assertEqual((self.gates(s.co), self.booked()), ([True] * 6, 1))
        self.assertNotIn(200, self.answers)
        self.a_day(s.co)

    def opens_the_rest(self):
        """The line is passed: whoever is deployed on that volume is an ordinary coordinator, and a person gives the ordinary command."""
        self.ends(self.s)
        c = self.w.c = coordinator.Coordinator(self.base / "recover", TOKEN, "p" * 40, recover=True, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        c.begin(True)
        look = self_open.SelfOpen(c)
        for _ in range(3):
            said = look.look()
        if said != "FINE":  # it was cut off after the last word
            self.assertIn("repair reopen", self.observer.schedule.meta("state")["command"])
            repair_cli.operator_reopen(self.client)
        self.soon(lambda: look.look() == "FINE")
        self.assertEqual((self.gates(c), self.booked()), ([True] * 6, 1))
        self.a_day(c)

    def broken(self, at, moment, who):
        """The program of who ends at this very moment of a try: before or after its write number `at`, or at its first message of the kind `at`. From then on that program does nothing."""
        self.doCleanups()
        self.setUp()
        s = self.role()
        self.dead, seen = set(), []
        mine = lambda path: next((m for m in ("recover", *MEMBERS) if str(path).startswith(str(self.base / m) + "/")), None)  # noqa: E731
        replace, call, remove = os.replace, Client.call, restore_again.remove

        def stop(m, what):
            """-> whether it ends now."""
            if m in self.dead and self.killing:
                raise Killed
            if m != who or not self.killing:
                return False
            seen.append(what)
            if at in (len(seen) - 1, what):
                self.dead.add(m)
                return True
            return False

        def writes(a, b):
            ends = stop(mine(b), Path(b).name) if moment != "message" else False
            if ends and moment == "before":
                raise Killed
            replace(a, b)
            if ends:
                raise Killed

        def asks(client, path, body):
            if threading.current_thread() is s.worker or who != "recover" and getattr(threading.current_thread(), "name", "") == "native-owner-operation":
                m = "recover" if threading.current_thread() is s.worker else who
                if moment == "message":
                    if stop(m, (client.member, path, body.get("action") or body.get("kind"), body.get("phase"))):
                        raise Killed
                elif m in self.dead and self.killing:
                    raise Killed
            if client.member in self.dead and self.killing:
                raise NoAnswer("ConnectionRefusedError")
            return call(client, path, body)

        def removes(path):
            if moment != "message" and stop(mine(path), "remove " + Path(path).name):
                raise Killed
            remove(path)
        self.killing = True
        with patch.object(os, "replace", writes), patch.object(Client, "call", asks), patch.object(restore_again, "remove", removes), patch.object(threading, "excepthook", lambda a: None):
            self.order()
            self.soon(lambda: who in self.dead or not s.worker.is_alive())
            if who != "recover" and self.dead:  # the platform starts it again at once; the role gives this try up by itself
                worker = self.boots[who].worker
                if worker is not None:
                    worker.join()
                o = self.boots[who].owner
                if o is not None and o.worker is not None:
                    o.worker.join()
                self.dead.clear()
                self.killing = False
                self.waits(who)
            self.soon(lambda: not s.worker.is_alive() or who != "recover" and s.state not in ("CHECKS", "RUNNING"))
        self.killing = False
        return s, seen

    def goes_on(self, s, who):
        """Its program is deployed again, and a person does what the state says."""
        if who == "recover":
            if recovery_service.over(self.base / "recover"):
                for m, o in self.owners.items():
                    self.assertTrue(o.front.opened or o.phase == "VERIFIED_CLOSED" or o.journal.doc["operations"], m)
                self.opens_the_rest()
                return "over"
            s = self.deployed()
        self.soon(lambda: not s.worker or not s.worker.is_alive())
        if s.state == "REOPEN":
            look = self_open.SelfOpen(s.co)
            for _ in range(3):
                look.look()
            repair_cli.operator_reopen(self.client)
            self.soon(lambda: look.look() == "FINE")
            self.assertEqual((s.status()["state"], self.gates(s.co), self.booked()), ("OPEN", [True] * 6, 1))
            self.a_day(s.co)
            return "over"
        if s.state == "OPEN":  # its last write, and nobody needed it any more
            self.assertEqual(self.booked(), 1)
            return "open"
        self.assertEqual([o.front.opened for o in self.owners.values()], [False] * 5)
        self.goes_well(s, s.tries + 1)
        return "again"

    def every(self, moment, who):
        s, seen = self.broken(-1, moment, who)
        self.assertEqual(s.state, "OPEN")
        ends, done = {}, {}
        for at, what in enumerate(seen):
            if moment == "message" and what in done:  # the first of each kind
                continue
            done[what] = at
            with self.subTest(at, what=what):
                s, now = self.broken(what if moment == "message" else at, moment, who)
                self.assertEqual(now[-1] if moment == "message" else now[at], what)
                ends.setdefault(self.goes_on(s, who), []).append(what)
        return ends

    def test_the_role_ends_at_every_write(self):
        """Condition B: the line is recovery-service-result.json. Before it: from the start. After it: only forward."""
        for moment in ("before", "after"):
            ends = self.every(moment, "recover")
            self.assertGreater(len(ends["again"]), 20)
            self.assertGreater(len(ends["over"]), 5)
            self.assertEqual("recovery-service-result.json" in ends["over"], moment == "after")
            self.assertEqual("recovery-service-result.json" in ends["again"], moment == "before")

    def test_the_role_ends_at_every_kind_of_message(self):
        ends = self.every("message", "recover")
        self.assertGreater(len(ends["again"]), 12)
        self.assertIn(("ledger", "/submit", "publish", None), ends["over"])

    def test_a_service_ends_at_every_write(self):
        for who in ("legal", "finance"):
            for moment in ("before", "after"):
                ends = self.every(moment, who)
                self.assertGreater(len(ends["again"]), 6)
                self.assertLessEqual({"member-restore-intent.json", "member-restore-complete.json", "member-restore-owner.json"}, set(ends["again"]))  # each whole or not at all
                self.assertGreater(len(ends["over"]), 0)

    def test_the_programs_decide_by_the_volume(self):
        """admin_entrypoint and launcher themselves: over goes on as ordinary, everything else as before."""
        import admin_entrypoint
        self.enterContext(patch.object(sys, "path", [str(_runtime_path.RUNTIME.parent), *sys.path]))
        import launcher
        s = self.opened()
        root = self.base / "recover"
        self.assertTrue(recovery_service.over(root))
        for name, change in (("recovery-service-result.json", {"request_sha256": "0" * 64}), ("recovery-service-result.json", {"maintenance_run": OLD}), ("recovery-service-result.json", {"state": "LOCKED"}), ("recovery-selection.json", {"scope": {**SCOPE, "invoice": "another"}})):
            before = (root / name).read_bytes()
            (root / name).write_bytes(canonical({**json.loads(before), **change}))
            self.assertFalse(recovery_service.over(root), (name, change))
            (root / name).write_bytes(before)
        for name in ("recovery-service-result.json", "recovery-selection.json", "recovery-bootstrap.json", "run.json"):
            (root / name).rename(root / "x")
            self.assertFalse(recovery_service.over(root), name)
            (root / "x").rename(root / name)
        c = {"role": "recover", "token": TOKEN, "password": "p", "credentials": {}}
        for over in (True, False):
            began = []
            with patch.object(admin_entrypoint, "configuration", lambda env, argv: c), patch("capacity_policy.initialize"), patch.object(admin_entrypoint, "volume", lambda: self.base), patch.object(admin_entrypoint.os, "getuid", lambda: 0), patch.object(admin_entrypoint.signal, "signal"), \
                    patch.object(recovery_service, "over", lambda root, over=over: over), patch.object(recovery_service, "run", lambda c, began=began: began.append("recovery") or 0), patch.object(coordinator, "Coordinator", lambda *a, began=began, **k: began.append("ordinary") or (_ for _ in ()).throw(Refused("enough"))):
                with contextlib.suppress(Refused):
                    admin_entrypoint.main({}, ["recover"])
            self.assertEqual(began, ["ordinary" if over else "recovery"])
            began = []
            with patch.object(launcher, "config", lambda env, argv: {"recovery": True, "member": "legal", "app_env": {}}), patch("capacity_policy.initialize"), patch.object(launcher.os, "getuid", lambda: 0), patch.object(launcher, "prerequisites", lambda cfg, began=began: began.append("ordinary") or (_ for _ in ()).throw(Refused("enough"))), \
                    patch.object(recovery_owner_boot, "over", lambda root, member, over=over: over), patch.object(recovery_owner_boot, "run", lambda cfg, began=began: began.append("recovery") or 0):
                with contextlib.suppress(Refused):
                    launcher.main()
            self.assertEqual(began, ["ordinary" if over else "recovery"])

    def test_every_order_is_lost_once(self):
        self.recovers("the order")

    def test_every_answer_is_lost_once(self):
        self.recovers("the answer")

    def test_the_last_word_of_a_recovery_cannot_be_written(self):
        """R37-BLA-5: it is over, it stays open, and its volume says so already."""
        s = self.role()
        real = coordinator.Coordinator.update
        with patch.object(coordinator.Coordinator, "update", lambda c, **f: (_ for _ in ()).throw(OSError(28, "No space")) if f == {"phase": "OPEN"} else real(c, **f)):
            self.order()
            self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
            self.assertEqual((s.state, self.gates(s.co), s.co.doc["phase"], recovery_service.over(self.base / "recover")), ("OPEN", [True] * 6, "PUBLISHING", True))
        look = self_open.SelfOpen(s.co)
        self.assertEqual((look.look(), s.co.doc["phase"]), ("FINE", "OPEN"))
        self.a_day(s.co)

    def test_only_the_way_back_is_broken(self):
        """R37-BLA-4: 200 s long a service answers questions, but cannot ask the coordinator, so it takes no order."""
        s = self.role()
        real, until = Client.call, []

        def call(client, path, body):
            if client.member == "coordinator" and body.get("kind") == "order-permit" and body["order"]["member"] == "legal":
                until.append(QUICK.monotonic() + 200) if not until else None
                if QUICK.monotonic() < until[0]:
                    raise NoAnswer("TimeoutError")
            return real(client, path, body)
        with patch.object(Client, "call", call):
            self.goes_well(s, 1)

    def test_every_event_has_its_own_time(self):
        """R37-BLA-3: three events, each 200 s after the one before."""
        inbox, taken = recovery_gateway.Inbox(), []
        clock = [0]
        s = NS(co=None, inbox=inbox)
        inbox.install = lambda inventory, missing: None
        inbox.done = lambda eid: None

        def take(deadline):
            clock[0] += 200
            if clock[0] > deadline:
                raise Refused("signed recovery delivery deadline")
            taken.append(clock[0])
            return "evt_%d" % len(taken), b"", ""
        inbox.take = take
        events = {"evt_%d" % n: EVENTS["evt_one"] for n in (1, 2, 3)}
        with patch.object(recovery_controller, "observation", lambda *a: b"{}\n"[:0]), patch.object(recovery_service, "time", NS(monotonic=lambda: clock[0])):
            self.assertEqual(len(list(recovery_service.Service.deliveries(s, {"events": events}))), 3)

    def test_an_outage_at_each_part(self):
        """R36 Blackout: nobody hears anybody for 10, 40 or 90 s, from each kind of message on. A recovery that nothing contradicts goes on."""
        s = self.role()
        self.order()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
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
                    self.soon(lambda s=s: s.state not in ("CHECKS", "RUNNING"))
                    if s.state == "WAIT":  # it was still asking: nothing was begun, and the same order is given again
                        self.assertEqual((part[1:3], self.restored), (("/status", "recovery-restore"), []))
                        self.away = None
                        self.order()
                        self.soon(lambda s=s: s.state not in ("CHECKS", "RUNNING"))
                    self.assertEqual((s.state, self.events, self.away), ("OPEN", ["evt_one"], None))

    def test_the_line_and_the_entrance(self):
        """R37-CF2. No gate opens before all five have said that they are checked, and before the result is written; the entrance opens as the last, after all five have said that they are open."""
        s, real, told = self.role(), five.Front.open, []

        def opens(front):
            who = "the entrance" if s.co is not None and front is s.co.front else next(m for m, o in self.owners.items() if o.front is front)
            told.append((who, recovery_service.over(self.base / "recover"), {m: o.phase for m, o in self.owners.items()}))
            real(front)
        effect = five.Owner.effect

        def publishes(o, action, run):
            if action != "publish":
                return effect(o, action, run)
            opens(o.front)
            return effect(o, action, run)
        with patch.object(five.Front, "open", opens), patch.object(five.Owner, "effect", publishes):
            self.order()
            self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual([x[0] for x in told], [*MEMBERS, "the entrance"])
        self.assertEqual({x[1] for x in told}, {True})
        self.assertEqual(told[0][2], dict.fromkeys(MEMBERS, "VERIFIED_CLOSED"))
        self.assertEqual(told[-1][2], dict.fromkeys(MEMBERS, "OPEN"))

    def test_one_of_the_five_is_not_ready_any_more(self):
        """R37-CF2. Its check was good, and then something happened to it: nobody is opened."""
        s, real = self.role(), recovery_service.Service.line

        def line(service, result):
            real(service, result)
            self.owners["seo"].phase = "READY_CLOSED"
        with patch.object(recovery_service.Service, "line", line):
            self.order()
            self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual((s.state, self.gates(s.co), s.status()["command"]), ("REOPEN", [False] * 6, "repair reopen"))
        repair_cli.operator_reopen(self.client)
        self.assertEqual((s.status()["state"], self.gates(s.co)), ("OPEN", [True] * 6))
        self.a_day(s.co)

    def test_each_check_is_asked_and_its_no_locks(self):
        """R37-CF1. The money and the business are looked at, each in its place, and a no of one of them opens nothing and is a contradiction."""
        s = self.role()
        parts = []
        real = Client.call

        def call(client, path, body):
            if path == "/submit" and body.get("action") in ("start", "verify", "recovery-event", "recovery-bootstrap-retire", "publish") and (body["action"] != "recovery-event" or body["phase"] == "commit"):
                self.asked.append(body["action"])
            return real(client, path, body)
        with patch.object(Client, "call", call):
            self.goes_well(s, 1)
        for what in self.asked:
            if not parts or parts[-1] != what:
                parts.append(what)
        self.assertEqual(parts[:10], ["the events at Stripe", "start", "verify", "the events at Stripe", "recovery-event", "the money", "the business", "verify", "recovery-bootstrap-retire", "publish"])
        for what, no in (("the money", recovery_controller.contradicts(Refused("fee binding"))), ("the business", Refused("report binding"))):
            with self.subTest(what):
                self.doCleanups()
                self.setUp()
                s = self.role()
                self.says_no[what] = no
                self.order()
                self.soon(lambda s=s: not s.worker.is_alive())
                self.assertEqual((s.state, s.why, [o.front.opened for o in self.owners.values()]), ("LOCKED", {"word": str(no).upper().replace(" ", "_"), "member": None}, [False] * 5))
                self.assertNotIn("publish", {v["action"] for o in self.owners.values() for v in o.journal.doc["operations"].values()})
                self.assertEqual((self.order()["state"], s.worker.is_alive()), ("LOCKED", False))
                self.assertTrue((self.base / "recover/recovery-locked.json").exists())
                self.says_no.clear()  # and a new deployment of the role does not begin it again either
                s = self.deployed()
                self.assertEqual((s.state, self.order()["state"], s.worker), ("LOCKED", "LOCKED", None))

    def test_a_no_that_proves_nothing_does_not_lock(self):
        for what in ("the money", "the business"):
            with self.subTest(what):
                self.doCleanups()
                self.setUp()
                s = self.role()
                self.says_no[what] = OSError(5, "/a/secret/path")
                self.order()
                self.soon(lambda s=s: not s.worker.is_alive())
                self.assertEqual((s.state, s.why["word"]), ("WAIT", "OSERROR"))
                self.says_no.clear()
                self.goes_well(s, 2)

    def test_what_was_restored_is_not_what_is_mounted(self):
        s, real = self.role(), self.boots["legal"].construct

        def construct(cfg):
            (self.base / "legal/legal/store").write_bytes(b"another")
            return real(cfg)
        self.boots["legal"].construct = construct
        self.order()
        self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((s.state, [o.front.opened for o in self.owners.values()]), ("LOCKED", [False] * 5))
        self.assertEqual([o.journal.doc["operations"] for o in self.owners.values()], [{}] * 5)  # nobody was started
        self.assertEqual(s.status()["why"], {"word": "RESTORED_SOURCE_MOUNT_MISMATCH", "member": "legal"})

    def test_what_b2_gives_is_not_what_the_catalog_says(self):
        """The service compares, and its mark goes with its answer."""
        s = self.role()
        with patch.dict(FILES["legal"], {"store": b"x"}):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((s.state, s.why), ("LOCKED", {"word": "CONTENT_MISMATCH", "member": "legal"}))

    def test_the_ledger_says_that_it_is_broken(self):
        """The service marks what its application proves, and the mark goes with its status."""
        for certain, state in ((True, "LOCKED"), (False, "WAIT")):
            with self.subTest(certain):
                self.doCleanups()
                self.setUp()
                s, effect = self.role(), five.Owner.effect

                def verify(o, action, run, certain=certain, effect=effect):
                    if o.member == "ledger" and action == "verify":
                        exc = Refused("actual integrity refusal")
                        raise recovery_controller.contradicts(exc) if certain else exc
                    return effect(o, action, run)
                with patch.object(five.Owner, "effect", verify):
                    self.order()
                    self.soon(lambda s=s: not s.worker.is_alive())
                self.assertEqual((s.state, s.why), (state, {"word": "ACTUAL_INTEGRITY_REFUSAL", "member": "ledger"}))

    def refused(self, s):
        """The trigger as a person gives it. -> its output and its answer."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch("admin_entrypoint.configuration", lambda env, argv: {"role": "recover-trigger", "token": TOKEN, "request": ORDER}), patch.object(recovery_operator.time, "sleep", lambda n, true=time.sleep: true(n / 20)):
            import admin_entrypoint
            with self.assertRaises(Refused):
                admin_entrypoint.main({}, ["recover-trigger"])
        self.soon(lambda: not s.worker.is_alive())
        return [json.loads(x.removeprefix("ZBM_BACKUP ")) for x in out.getvalue().splitlines() if x.startswith(("{", "ZBM_BACKUP {"))]

    def test_a_no_before_anything_was_begun(self):
        """R37-REV-2: each thing that can be known beforehand. Nothing is written, the reason is in the log, the mail and the answer, and the same order works afterwards."""
        def old(s):
            boot, real = self.boots["seo"], self.boots["seo"].dispatch
            boot.dispatch = lambda path, body: {k: v for k, v in real(path, body).items() if k != "talk"}
            return lambda: setattr(boot, "dispatch", real)

        def used(s):
            (self.base / "legal/legal/legal.jsonl").write_bytes(b"the original")
            return lambda: (self.assertEqual((self.base / "legal/legal/legal.jsonl").read_bytes(), b"the original"), (self.base / "legal/legal/legal.jsonl").unlink())

        def away(s):
            port = self.ports.pop("finance")
            return lambda: self.ports.__setitem__("finance", port)

        def bucket(s):
            self.catalog = lambda: (_ for _ in ()).throw(b2_catalog.b.Refused("CATALOG_BINDING"))
            return lambda: setattr(self, "catalog", lambda: None)

        def stripe(s):
            real = recovery_controller.provider_scope
            recovery_controller.provider_scope = lambda *a: (_ for _ in ()).throw(Refused("provider lifetime binding"))
            return lambda: setattr(recovery_controller, "provider_scope", real)
        for spoil, word, member in ((old, "PROGRAMS_OF_DIFFERENT_VERSIONS", "seo"), (used, "THIS_VOLUME_HOLDS_A_STORE_OF_NO_RESTORE", "legal"), (away, "CONTROL_OUTCOME_UNAVAILABLE", "finance"), (bucket, "CATALOG_BINDING", None), (stripe, "PROVIDER_LIFETIME_BINDING", None)):
            with self.subTest(word):
                self.doCleanups()
                self.setUp()
                s = self.role()
                mend = spoil(s)
                lines = self.refused(s)
                self.assertEqual([x["why"] for x in lines if "request_sha256" in x], [{"word": word, "member": member}])
                self.assertIn(("RECOVERY_WAIT_" + word, member), [(x["reason"], x["member"]) for x in lines if "reason" in x])
                self.assertEqual((s.state, self.restored, [p.name for p in (self.base / "recover").iterdir() if p.suffix == ".json"]), ("WAIT", [], []))
                stands = s.stands()
                self.assertEqual((stands["word"], stands["member"]), ("RECOVERY_WAIT_" + word, member))
                self.assertIn("then give the same recover-trigger again. tries so far 0", stands["command"])
                s.close()  # and the role may be deployed again: it waits
                self.assertEqual((s.state, [p.name for p in (self.base / "recover").iterdir() if p.suffix == ".json"], self.observer.schedule.meta("notes")), ("WAIT", [], None))
                s = self.deployed()
                self.assertEqual((s.state, s.why), ("WAIT", None))
                mend()
                self.order()
                self.soon(lambda s=s: s.state not in ("CHECKS", "RUNNING"))
                self.assertEqual((s.state, sorted(self.restored)), ("OPEN", sorted(MEMBERS)))

    def test_every_end_says_why(self):
        """What broke, that nothing was opened, that the same trigger may be given again, and how many tries there were: in the answer, the log and the mail (condition F)."""
        contradiction = recovery_controller.contradicts(Refused("report binding"))
        for how, word, state in ((Refused("publication x/y"), "PUBLICATION_X_Y", "WAIT"), (OSError(5, "/a/secret/path"), "OSERROR", "WAIT"), ("its time is over", "THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", "WAIT"), ("deployed", "THE_ROLE_WAS_STOPPED_IN_THE_MIDDLE", "WAIT"), (contradiction, "REPORT_BINDING", "LOCKED")):
            with self.subTest(str(how)):
                self.doCleanups()
                self.setUp()
                s = self.role()
                money = self.provider.reconcile

                def checks(*a, how=how, s=s):
                    if isinstance(how, Exception):
                        raise how
                    s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=s.turn) if how == "its time is over" else s.fail()
                    return {}
                self.provider.reconcile = checks
                lines = self.refused(s)
                command = "see the runbook, recovery" if state == "LOCKED" else "nothing was opened. put right what is named, then give the same recover-trigger again. tries so far 1"
                self.assertEqual([(x["state"], x["why"]["word"], x["tries"], x["command"]) for x in lines if "request_sha256" in x], [(state, word, 1, command)])
                said = [x for x in lines if x.get("reason") == "RECOVERY_%s_%s" % (state, word)]
                self.assertEqual([(x["tries"], x["command"]) for x in said], [(1, command)])
                self.assertNotIn("secret", str(lines))
                standing.Standing(Client("observer", "observer.railway.internal", 27003, TOKEN)).say(s.stands(), 1)  # at once, not after some time of waiting
                troubles = [x for x in self.observer.schedule.troubles(int(time.time())) if x["key"].startswith("SHUT:RECOVERY_" + state)]
                self.assertEqual([[line for line in x["lines"] if line.startswith("what to do")] for x in troubles], [["what to do: " + command]])
                s = self.deployed()
                self.assertEqual((s.state, s.stands()["word"], s.tries), (state, "RECOVERY_%s_%s" % (state, word), 1))
                (self.base / "recover/recovery-why.json").unlink()  # killed before it could write anything
                s = self.deployed()
                self.assertEqual(s.stands()["word"], "RECOVERY_WAIT_THE_PROGRAM_ENDED_IN_THE_MIDDLE")
                self.provider.reconcile = money if state == "WAIT" else checks
                if state == "WAIT":
                    self.goes_well(s, 2)
                else:  # the contradiction is found again
                    self.order()
                    self.soon(lambda s=s: not s.worker.is_alive())
                    self.assertEqual((s.state, s.why["word"], s.tries), ("LOCKED", word, 2))

    def test_its_time_is_over_or_it_is_stopped_at_the_line(self):
        """A moment before the line: nothing was opened, and it may be tried again. A moment after it, while the five are opened: they go on being opened."""
        s, real = self.role(), recovery_service.Service.line

        def line(service, result):
            service.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=service.turn)
            real(service, result)
        with patch.object(recovery_service.Service, "line", line):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((s.state, s.why["word"], recovery_service.over(self.base / "recover")), ("WAIT", "THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", False))
        self.assertEqual([o.front.opened for o in self.owners.values()], [False] * 5)

        def line(service, result):
            real(service, result)
            service.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=service.turn)
        with patch.object(recovery_service.Service, "line", line):
            self.goes_well(s, 2)

    def test_the_trigger_comes_again_while_the_last_try_still_ends(self):
        """Its time was over, but one of its questions still waits. The next try waits for its end, and the old one does nothing any more."""
        s, go = self.role(), threading.Event()
        money = self.provider.reconcile
        self.provider.reconcile = lambda *a: go.wait(60) and {}
        self.order()
        self.soon(lambda: "the money" in self.asked or s.co is not None and len(s.co.doc["receipts"]) == 10)
        old = s.worker
        self.soon(lambda: self.booked() == 1)
        time.sleep(.3)
        s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=s.turn)
        self.assertEqual(s.state, "WAIT")
        self.provider.reconcile = money
        self.assertEqual(self.order()["state"], "CHECKS")
        time.sleep(.3)
        self.assertEqual((s.state, s.tries, old.is_alive(), s.worker is old), ("CHECKS", 1, True, False))
        go.set()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual((s.state, s.why, s.tries, self.booked(), self.gates(s.co)), ("OPEN", None, 2, 1, [True] * 6))
        self.a_day(s.co)

    def test_another_selection_is_refused_after_a_try(self):
        s = self.role()
        self.says_no["the money"] = OSError()
        self.order()
        self.soon(lambda: not s.worker.is_alive())
        for deployed in (False, True):
            s = self.deployed() if deployed else s
            with self.assertRaisesRegex(Refused, "immutable recovery selection"):
                self.client.call("/submit", {**ORDER, "scope": {**SCOPE, "invoice": "another"}})
            self.assertEqual((s.state, s.tries), ("WAIT", 1))

    def test_the_timer_comes_after_the_good_end(self):
        """R37-SPL-1."""
        s = self.opened()
        s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=True)
        self.assertEqual((s.state, s.stopped, self.gates(s.co)), ("OPEN", False, [True] * 6))

    def test_the_refusals_of_a_recovery_are_fixed_texts(self):
        """They are told as they are: none of them may carry a value."""
        for name in ("recovery_controller", "recovery_bootstrap", "recovery_event", "recovery_service", "recovery_money", "recovery_owner", "recovery_owner_boot", "provider_recovery", "remote_restore", "packaged_restore", "restore_transport", "bounded_process", "restore_again", "member_restore"):
            for node in ast.walk(ast.parse((_runtime_path.RUNTIME / (name + ".py")).read_text())):
                if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")).endswith("Refused") and node.args:
                    fixed = isinstance(node.args[0], ast.Constant) or ast.unparse(node.args[0]) in ("first", "code") or type({**vars(restore_again), **vars(importlib.import_module(name))}.get(ast.unparse(node.args[0]).removeprefix("restore_again."))) is str
                    self.assertTrue(fixed, (name, ast.unparse(node)))

    def test_a_release_after_a_recovery(self):
        """R37-REV-1: the talk is raised. The coordinator first, as the runbook says, or the services first: the mail names what is older, and what it says may be done."""
        def other(names, talk):
            for m in names:
                o = self.owners[m]
                real = o.dispatch

                def dispatch(path, body, real=real, talk=talk):
                    if body.get("inspect") == "capacity" or path == "/rearm-check":
                        raise Refused(owner_wire.DIFFERENT)
                    out = dict(real(path, body))
                    return {**out, "talk": talk} if "talk" in out else out
                o.dispatch = dispatch
        for first in ("the place", "the services"):
            with self.subTest(first):
                self.doCleanups()
                self.setUp()
                s = self.opened()
                c = s.co
                if first == "the place":
                    other(MEMBERS, owner_wire.TALK - 1)
                    c = self.its_place(s, c, "recover")
                    look = self_open.SelfOpen(c)
                    self.assertEqual((look.look(), self.gates(c)), ("NO_BACKUP_CAN_BEGIN_PROGRAMS_OF_DIFFERENT_VERSIONS", [True] * 6))
                    advice = "deploy ledger and finance and legal and compliance and seo again"
                    self.assertIn(advice, self.observer.schedule.meta("state")["command"])
                    for m in MEMBERS:
                        vars(self.owners[m]).pop("dispatch")
                        recovery_owner.install(self.owners[m])
                        self.restarted([m], "1")
                else:
                    self.restarted(MEMBERS, "1")
                    other(MEMBERS, owner_wire.TALK + 1)
                    look = self_open.SelfOpen(c)
                    self.assertEqual({look.look() for _ in range(3)}, {"WAITS_PROGRAMS_OF_DIFFERENT_VERSIONS"})
                    self.assertIn("deploy coordinator again", self.observer.schedule.meta("state")["command"])
                    for m in MEMBERS:
                        vars(self.owners[m]).pop("dispatch")
                        recovery_owner.install(self.owners[m])
                    c = self.its_place(s, c, "recover")  # what the mail says
                    look = self_open.SelfOpen(c)
                self.soon(lambda look=look: look.look() == "FINE")
                self.assertEqual(self.gates(c), [True] * 6)
                self.a_day(c)


if __name__ == "__main__":
    unittest.main()
