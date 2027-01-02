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
import re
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
import advice
import after_recovery
import b2_adapter
import b2_catalog
import coordinator
import coordinator_rearm
import could_book
import five_owners as five
import left_in_order
import log_reconcile
import member_restore
import money_hold
import money_line
import original_repair
import owner
import owner_rearm
import owner_wire
import observer_control
import recovery_books
import recovery_controller
import last_good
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
SCOPE = {"account": "acct_test", "mode": "TEST", "accepted": "none"}
DIGEST = "d" * 64
def a_copy():
    """What B2 holds of the five: the files, the manifests, the catalog and its locator."""
    files = {m: {"store": b"", original_repair.LOCK[m]: b""} for m in MEMBERS}
    files["finance"]["fin_log.jsonl"] = b'{"data":{}}\n' * 9000
    line = hashlib.sha256(b'{"data":{}}').hexdigest()  # as the real Finance does it, the Ledger has vouched for its last line: without that no reopening goes on (item 55)
    files["ledger"]["ledger.jsonl"] = canonical({"department": "finance", "event_type": "local_log_appended", "event_id": f"fin-log-{line[:16]}-9000-{line[:40]}"}) + b"\n"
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
        for module in (recovery_controller,):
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

    def told(self):
        """How the observer has heard that it stands. Its database is used by its own threads at the same time: under its lock, as they do."""
        with self.observer.lock:
            return self.observer.schedule.meta("state")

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
                        state = self.told()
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
                    self.assertEqual((bool(c.doc["last_success"]), self.gates(c), self.told()["trouble"]), (True, [True] * 6, None))
                else:
                    self.assertLess(took, 2400 + 300 + 100)
                    self.assertGreater(took, 2300)
                    self.assertFalse(c.front.opened)

    def test_the_last_word_of_an_opening_cannot_be_written(self):
        """R37-BLA-5, at the coordinator itself: all six are open, nobody is shut for it, and the look writes it, in the file and in the log."""
        for times in (1, 3):
            with self.subTest(times):
                self.doCleanups()
                self.setUp()
                c = self.w.c = coordinator.Coordinator(self.base / "coordinator", TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
                self.addCleanup(os.close, c.owner_fd)
                self.paths(c)
                self.serve("coordinator", c.catalog_status)
                real, broken = c.update, [times]

                def update(real=real, broken=broken, **fields):
                    if fields == {"phase": "OPEN"} and broken[0]:
                        broken[0] -= 1
                        raise OSError(28, "No space left on device")
                    real(**fields)
                c.update = update
                self.assertTrue(c.begin(False))
                self.assertEqual((c.doc["phase"], self.gates(c)), ("PUBLISHING", [True] * 6))
                look = self_open.SelfOpen(c)
                for _ in range(times - 1):
                    self.assertIn("NO_BACKUP_CAN_BEGIN", look.look())
                    self.assertEqual(self.gates(c), [True] * 6)
                self.assertEqual((look.look(), c.doc["phase"]), ("FINE", "OPEN"))
                last = json.loads(sys.stdout.getvalue().splitlines()[-1].removeprefix("ZBM_BACKUP "))
                self.assertEqual((last["reason"], last["phase"], last["open"]), ("FOUND_OPEN", "OPEN", True))
                self.a_day(c)

    def setUp_again(self):
        how = self.how
        self.setUp()
        self.how = how


class Killed(BaseException):
    """The process has ended: no program catches that as a refusal."""


def disagree(accept=DIGEST):
    """Books and Stripe disagree, as recovery_controller.judged says it after the second look."""
    exc = recovery_books.Refused("books and Stripe disagree")
    exc.report, exc.accept = REPORT, accept
    return recovery_controller.contradicts(exc)


REPORT = {"account": SCOPE["account"], "mode": "TEST", "books_until": "2026-12-01T00:00:00Z", "stripe_lines": 0, "stripe_balance_cents": 0, "booked_balance_cents": 0, **{k: [] for k in ("missing", "states", "on_its_way", "by_hand", "disagree")},
          "pages": [{"why": "PAID_INVOICE_UNKNOWN", "invoice": "fin-inv-" + "7" * 26, "lost": True, "client": "client-lost", "cents": 120000, "made": "2026-11-30 10:00 UTC", "page": "cs_test_lost", "payment": "pi_lost", "page_ends": None, "do": "it is held"}]}  # the step money-names has something to send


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
        self.restored, self.asked = [], []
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
        self.compare = lambda *a: (NS(), dict(REPORT))
        for thing, name, value in ((member_restore, "_privileged", lambda: None), (member_restore, "run_fixed", self.bucket), (b2_adapter, "verify_binary", lambda: None), (member_restore.os, "fchown", lambda *a: None),
                                   (member_restore, "Path", lambda p: self.base / self.restoring if p == "/data" else Path(p)), (restore_again.os, "chown", lambda *a: None),
                                   (remote_restore, "readable", lambda *a: self.catalog()), (recovery_controller, "account", asked("Stripe", lambda *a: None)), (recovery_controller, "judged", asked("the money", lambda *a: self.compare(*a))),
                                   (recovery_controller, "business", asked("the business", lambda *a: {"acceptances": 0, "audits": 0, "to_look_at": []}))):
            self.enterContext(patch.object(thing, name, value))
        self.enterContext(patch("provider_recovery.transport_from_key", lambda *a: None))
        self.cfg = {"token": TOKEN, "password": "p" * 40, "credentials": {"key_id": "k" * 25, "key": "s" * 31}, "stripe_key": "_".join(("sk", "test", "x"))}
        make = recovery_service.construct_coordinator

        def construct(root, cfg):
            c = self.w.c = make(root, cfg)
            self.paths(c)
            return c
        self.enterContext(patch.object(recovery_service, "construct_coordinator", construct))
        self.s = None
        s = self.deployed()
        self.addCleanup(lambda: self.s and self.ends(self.s))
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

    def held(self):
        """Finance's own door waits for Andre before anything new costs or pays money."""
        return (self.base / "finance/control" / money_hold.NAME).exists()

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
        self.gone(self.owners[m])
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
        self.assertEqual((self.gates(s.co), self.held()), ([True] * 6, True))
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
                    self.assertTrue(self.held())  # no restart, no backup and no command but the yes ends it
                    self.assertEqual([n["word"] for n in after_recovery.notices(c)], ["NEW_MONEY_IS_HELD", "A_PAYMENT_HAS_NO_INVOICE"])

    def test_killed_after_a_recovery(self):
        """Without a clean stop a person opens, as ever."""
        s = self.opened()
        self.restarted(["legal"], "1", clean=False)
        look = self_open.SelfOpen(s.co)
        self.assertEqual({look.look() for _ in range(3)}, {"STAYS_SHUT_OWNER_WAS_NOT_LEFT_IN_ORDER"})
        repair_cli.operator_reopen(self.client)
        self.soon(lambda: look.look() == "FINE")
        self.a_day(s.co)
        self.assertTrue(self.held())

    def test_a_stop_at_each_part(self):
        """Stopped before the line: nobody is open, no volume says that it is over, and the same trigger begins again from the start. After it: it is over, and a person gives reopen."""
        for at in ("recovery-restore", "start", "money-hold", "recovery-bootstrap-retire", "publish"):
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
        """The same trigger: from the start to its good end, new money is held in the store that counts, and the next backup is complete."""
        self.order()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual((s.state, s.why, s.tries), ("OPEN", None, tries))
        self.assertEqual((self.gates(s.co), self.held()), ([True] * 6, True))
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
            self.assertIn("repair reopen", self.told()["command"])
            repair_cli.operator_reopen(self.client)
        self.soon(lambda: look.look() == "FINE")
        self.assertEqual((self.gates(c), self.held()), ([True] * 6, True))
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
            self.assertEqual((s.status()["state"], self.gates(s.co), self.held()), ("OPEN", [True] * 6, True))
            self.a_day(s.co)
            return "over"
        if s.state == "OPEN":  # its last write, and nobody needed it any more
            self.assertTrue(self.held())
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

    def test_a_missing_key_never_shuts_what_was_recovered(self):
        """R42-BLA-2: the key taken away first, or the start command first; and back again, in both orders. The program itself, with its own environment, on the volume of a recovery that is over."""
        import admin_entrypoint
        self.opened()
        root = self.base / "recover"
        (root / after_recovery.YES).write_bytes(canonical({"yes_to": "a" * 64, "at": int(time.time())}))
        sources = {m: 2097152 if m in ("ledger", "compliance") else 524288 for m in owner_wire.MEMBERS}
        env = {"BACKUP_CAPACITY_POLICY": json.dumps({"version": 1, "sources": sources}), "BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": TOKEN, "BACKUP_RESTIC_PASSWORD": "p", "BACKUP_B2_KEY_ID": "k", "BACKUP_B2_APPLICATION_KEY": "a"}
        good = "_".join(("rk", "test", "x"))
        over = recovery_service.over

        def start(role, key, uid=0, over=lambda _: over(root)):
            """-> what is told every day after this start, or why there is none."""
            stands = []

            class Co:
                def __init__(self, *_, **__):
                    stands.append(self)

                @property
                def front(self):
                    raise Refused("enough")  # it goes on as every coordinator
            with patch("capacity_policy.initialize"), patch.object(admin_entrypoint, "volume", lambda: self.base), patch.object(admin_entrypoint.os, "getuid", lambda: uid), patch.object(admin_entrypoint.signal, "signal"), \
                    patch.object(recovery_service, "over", over), patch.object(recovery_service, "begun", lambda _: False), patch.object(recovery_service, "run", lambda c: "recovers"), patch.object(coordinator, "Coordinator", Co):
                try:
                    return admin_entrypoint.main({**env, **({"BACKUP_RECOVERY_STRIPE_KEY": key} if key is not None else {})}, [role])
                except Refused:
                    return [n["word"] for n in after_recovery.notices(NS(root=root, stripe_key=stands[0].stripe_key))]
                except admin_entrypoint.Refused as exc:
                    return str(exc)
        nobody, needs = ["NOBODY_COMPARES_BOOKS_AND_STRIPE", "A_PAYMENT_HAS_NO_INVOICE"], "fixed distinct recovery inputs required"
        for steps in ((("recover", good), ("recover", None), ("coordinator", None), ("recover", None), ("recover", good)), (("recover", good), ("coordinator", good), ("coordinator", None), ("coordinator", good), ("recover", good))):
            self.assertEqual([start(*x) for x in steps], [["A_PAYMENT_HAS_NO_INVOICE"] if x == ("recover", good) else nobody for x in steps])
        self.assertEqual([start("recover", bad) for bad in ("", "typed wrong", "a")], [nobody] * 3)
        # a recovery that is not over needs it, and whoever is not root is told so as ever
        self.assertEqual([start("recover", key, over=lambda _: False) for key in (None, "", "a", good)], [needs] * 3 + ["recovers"])
        self.assertEqual(start("recover", None, uid=10001), needs)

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

    def test_an_outage_at_each_part(self):
        """R36 Blackout: nobody hears anybody for 10, 40 or 90 s, from each kind of message on. A recovery that nothing contradicts goes on."""
        s = self.role()
        self.order()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual(s.state, "OPEN")
        parts = sorted({p for p in self.sent if p[0] in ("finance", "coordinator") and p[1:] != ("/submit", "recover", None)}, key=str)
        self.assertGreater(len(parts), 12)
        for part in parts:
            for seconds in (10, 40, 90) if part[2] in ("money-hold", "recovery-mode") else (90,):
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
                    self.assertEqual((s.state, self.held(), self.away), ("OPEN", True, None))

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
        """R37-CF1. The money and the business are looked at, each in its place, and a contradiction opens nothing and locks."""
        s = self.role()
        parts = []
        real = Client.call

        def call(client, path, body):
            if path == "/submit" and body.get("action") in ("start", "verify", "recovery-mode", "money-hold", "recovery-bootstrap-retire", "publish"):
                self.asked.append(body["action"])
            return real(client, path, body)
        with patch.object(Client, "call", call):
            self.goes_well(s, 1)
        for what in self.asked:
            if not parts or parts[-1] != what:
                parts.append(what)
        self.assertEqual(parts[:10], ["Stripe", "start", "verify", "recovery-mode", "the money", "the business", "verify", "money-hold", "recovery-bootstrap-retire", "publish"])
        for what, no in (("the money", recovery_controller.contradicts(Refused("booked twice"))),):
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

    def unseen(self):
        """The record as a program leaves it that is killed after the comparison and before it has written what it found."""
        path = self.base / "recover/recovery-tries.json"
        path.write_bytes(canonical({**json.loads(path.read_bytes()), "refused": [], "found": None, "why": None, "locked": False}))

    def refused(self, s):
        """The trigger as a person gives it. -> its output and its answer."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(recovery_operator.time, "sleep", lambda n, true=time.sleep: true(n / 20)):
            import admin_entrypoint
            with self.assertRaises(Refused):
                given = {**ORDER, "selection": last_good.entry(recovery_operator.made(ORDER["selection"]["cutoff_utc"]), LOCATOR), "older": LOCATOR["set_id"]}  # as it stands in the mail, and named, for it may be old by now
                admin_entrypoint.main({"BACKUP_LAUNCH_ENABLED": "1", "BACKUP_COORD_TOKEN": TOKEN, "BACKUP_RECOVERY_REQUEST": json.dumps(given)}, ["recover-trigger"])
        self.soon(lambda: not s.worker.is_alive())
        self.assertEqual([x for x in out.getvalue().splitlines() if x.startswith("This is the backup of 2026-12-01 00:00 UTC, ")][1:2], [x for x in out.getvalue().splitlines() if x.startswith("This is")][:1])  # the trigger says it, and so does the role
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
            real = recovery_controller.account
            recovery_controller.account = lambda *a: (_ for _ in ()).throw(recovery_books.Refused("the account of the request is not that of the Stripe key"))
            return lambda: setattr(recovery_controller, "account", real)
        for spoil, word, member in ((old, "PROGRAMS_OF_DIFFERENT_VERSIONS", "seo"), (used, "THIS_VOLUME_HOLDS_A_STORE_OF_NO_RESTORE", "legal"), (away, "CONTROL_OUTCOME_UNAVAILABLE", "finance"), (bucket, "CATALOG_BINDING", None), (stripe, "THE_ACCOUNT_OF_THE_REQUEST_IS_NOT_THAT_OF_THE_STRIPE_KEY", None)):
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
                self.assertIn("then give the same recover-trigger again, or a corrected one for the same copy. tries so far 0", stands["command"])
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
        contradiction = recovery_controller.contradicts(Refused("booked twice"))
        for how, word, state in ((Refused("publication x/y"), "PUBLICATION_X_Y", "WAIT"), (OSError(5, "/a/secret/path"), "OSERROR", "WAIT"), ("its time is over", "THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", "WAIT"), ("deployed", "THE_ROLE_WAS_STOPPED_IN_THE_MIDDLE", "WAIT"), (contradiction, "BOOKED_TWICE", "LOCKED")):
            with self.subTest(str(how)):
                self.doCleanups()
                self.setUp()
                s = self.role()
                money = self.compare

                def checks(*a, how=how, s=s):
                    if isinstance(how, Exception):
                        raise how
                    s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=s.turn) if how == "its time is over" else s.fail()
                    return money()
                self.compare = checks
                lines = self.refused(s)
                command = "nothing was opened. " + advice.OTHER_COPY + ". see the runbook, fresh-volume recovery" if state == "LOCKED" else "nothing was opened. put right what is named, then give the same recover-trigger again, or a corrected one for the same copy. tries so far 1"
                self.assertEqual([(x["state"], x["why"]["word"], x["tries"], x["command"]) for x in lines if "request_sha256" in x], [(state, word, 1, command)])
                said = [x for x in lines if x.get("reason") == "RECOVERY_%s_%s" % (state, word)]
                self.assertEqual([(x["tries"], x["command"]) for x in said], [(1, command)])
                self.assertNotIn("secret", str(lines))
                standing.Standing(Client("observer", "observer.railway.internal", 27003, TOKEN)).say(s.stands(), 1)  # at once, not after some time of waiting
                troubles = [x for x in self.observer.schedule.troubles(int(time.time())) if x["key"].startswith("SHUT:RECOVERY_" + state)]
                self.assertEqual([[line for line in x["lines"] if line.startswith("what to do")] for x in troubles], [["what to do: " + command]])
                s = self.deployed()
                self.assertEqual((s.state, s.stands()["word"], s.tries), (state, "RECOVERY_%s_%s" % (state, word), 1))
                self.unseen()
                s = self.deployed()
                self.assertEqual(s.stands()["word"], "RECOVERY_WAIT_THE_PROGRAM_ENDED_IN_THE_MIDDLE")
                self.compare = money if state == "WAIT" else checks
                if state == "WAIT":
                    self.goes_well(s, 2)
                else:  # it is compared again and says the same; then that request stays refused
                    self.assertEqual(self.gives(s)[0], (state, word, None))
                    s = self.deployed()
                    self.assertEqual((self.order()["state"], s.worker, s.tries), ("LOCKED", None, 2))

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
        money = self.compare
        self.compare = lambda *a: go.wait(60) and money()
        self.order()
        self.soon(lambda: "the money" in self.asked or s.co is not None and len(s.co.doc["receipts"]) == 10)
        old = s.worker
        time.sleep(.3)
        s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=s.turn)
        self.assertEqual(s.state, "WAIT")
        self.compare = money
        self.assertEqual(self.order()["state"], "CHECKS")
        time.sleep(.3)
        self.assertEqual((s.state, s.tries, old.is_alive(), s.worker is old), ("CHECKS", 1, True, False))
        go.set()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual((s.state, s.why, s.tries, self.held(), self.gates(s.co)), ("OPEN", None, 2, True, [True] * 6))
        self.a_day(s.co)

    def test_fifty_triggers_at_the_same_moment(self):
        """One try begins. Everybody hears how it stands, or nothing at all in the crowd, and never a no."""
        s, go, heard = self.role(), threading.Barrier(50), []

        def one():
            go.wait()
            try:
                heard.append(again(lambda: self.client.call("/submit", ORDER))["state"])  # no answer: it is given again, as the trigger does
            except Refused as exc:
                heard.append(str(exc))
        racers = [threading.Thread(target=one) for _ in range(50)]
        for t in racers:
            t.start()
        for t in racers:
            t.join()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"), 100)
        self.assertEqual((s.state, s.why, s.tries, self.held(), self.gates(s.co)), ("OPEN", None, 1, True, [True] * 6))
        self.assertEqual((len(heard), set(heard) - {"CHECKS", "RUNNING", "OPEN", owner_wire.LOST}, sorted(self.restored)), (50, set(), sorted(MEMBERS)))
        self.a_day(s.co)

    def gives(self, s, **scope):
        """A trigger with these fields, and what a person hears. -> (state, word, member) of the answer, and the refusal."""
        request = {**ORDER, "scope": {**SCOPE, **scope}}
        with patch.object(recovery_operator.time, "sleep", lambda n, true=time.sleep: true(n / 50)):
            try:
                out = recovery_operator.wait_result(self.client, request)
                return (out["state"], None, None), None
            except Refused as exc:
                self.soon(lambda: not s.worker or not s.worker.is_alive())
                v = exc.status
                return (v["state"], (v["why"] or {}).get("word"), (v["why"] or {}).get("member")), str(exc)

    def test_a_typing_error_is_corrected(self):
        """R38-BLA-4. Until the line a corrected request for the same copy begins from the start, also after the role was deployed again."""
        for deployed in (False, True):
            with self.subTest(deployed=deployed):
                self.doCleanups()
                self.setUp()
                s, word = self.role(), "THE_ACCOUNT_OF_THE_REQUEST_IS_NOT_THAT_OF_THE_STRIPE_KEY"

                def account(port, scope, *a):
                    if scope["account"] != SCOPE["account"]:
                        raise recovery_books.Refused("the account of the request is not that of the Stripe key")
                with patch.object(recovery_controller, "account", account):
                    self.assertEqual(self.gives(s, account="acct_typo")[0], ("WAIT", word, None))
                    self.assertEqual((self.restored, s.tries), ([], 0))  # known before anything was restored
                    s = self.deployed() if deployed else s
                    self.goes_well(s, 1)
                    self.assertEqual(self.gives(s, account="acct_typo")[1], "immutable recovery selection")

    def test_a_list_that_waits_in_a_recovery(self):
        """Item 31. There the volume WAS put back, so the mail asks another question first; then the list is named, and the same trigger opens."""
        s, real, named = self.role(), Restored.start, []

        def start(o, initial=False):
            if o.member == "legal" and not named:
                raise Refused(log_reconcile.WAITS)
            return real(o, initial)
        with patch.object(Restored, "start", start):
            said = self.gives(s)[0]
            self.assertEqual((said[0], s.stands()["command"]), ("WAIT", advice.IN_RECOVERY % {"who": "legal"}))
            self.assertRegex(s.stands()["command"], "^[A-Za-z0-9 ,._-]{1,200}$")
            named.append("a" * 16)  # its variable
            self.waits("legal")
            self.assertEqual(self.gives(s)[0][0], "OPEN")

    def test_the_look_sends_the_list_again(self):
        """Item 37. Finance comes back on a volume without the record at its door: the next look says again what is lost. It counts as one that nobody can read, until a person heals it."""
        s = self.role()
        self.assertEqual(self.gives(s)[0][0], "OPEN")
        control = self.owners["finance"].root
        door = self.owners["finance"].line
        good = door.says()
        self.assertEqual((good["count"], good["good"]), (1, True))
        look = self_open.SelfOpen(s.co)
        look.look()
        for name in money_line.NAMES:
            (control / name).unlink()
        for _ in range(3):
            self.assertEqual(look.look(), "FINE")
        self.assertEqual((door.says()["shut"], door.says()["good"], door.says()["turn"] >= good["turn"]), (good["shut"], False, True))
        with patch.object(after_recovery, "somebody_asked") as asked:  # and it hears who was told that we contact him (item 40)
            look.look()
        self.assertEqual(asked.call_args.args, (s.co, door.says()))

    def test_a_copy_that_proves_nothing_and_six_new_volumes(self):
        """The mail LOCKED to its end: another copy, and six new empty volumes."""
        s = self.role()
        with patch.object(recovery_controller, "judged", side_effect=recovery_controller.contradicts(recovery_books.Refused("the chain of the log of Finance is broken"))):
            self.assertEqual(self.gives(s)[0][0], "LOCKED")
        self.assertEqual(s.status()["command"], advice.LOCKED)
        self.ends(s)
        shutil.rmtree(self.base / "recover")
        s = self.role()
        self.assertEqual(self.gives(s)[0][0], "OPEN")

    def test_a_held_invoice_is_known_before_anything_opens(self):
        """Item 37. The list is at Finance's door while all are still shut; a disaster right after it finds it there."""
        s, seen, real = self.role(), [], five.coordinator.Coordinator.publish

        def publish(c):
            seen.append((self.gates(c), self.owners["finance"].line.says()))
            return real(c)
        with patch.object(five.coordinator.Coordinator, "publish", publish):
            self.assertEqual(self.gives(s)[0][0], "OPEN")
        self.assertEqual([(g, n["count"]) for g, n in seen], [([False] * 6, 1)])

    def test_books_and_stripe_disagree(self):
        """ADR 0062, rule 3. LOCKED, and the command names the digest of exactly what was found. Only a request with this digest opens; what another try says or does not say changes nothing of it (R40-SPL-1)."""
        s = self.role()

        def compare(*a):
            """accepted is the sixth thing that judged is given."""
            if a[5] != DIGEST:
                raise disagree()
            return NS(), {**REPORT, "disagree": [{"why": "NOT_AT_STRIPE"}]}
        self.compare = compare
        for _ in range(2):
            self.assertEqual(self.gives(s)[0], ("LOCKED", "BOOKS_AND_STRIPE_DISAGREE", None))
            self.assertTrue(s.status()["command"].endswith("give recover-trigger with accepted " + DIGEST))
            report = recovery_operator.ask(self.client, ["report"])
            self.assertEqual((report["report"]["accepted"], report["held"], report["next"]), (DIGEST, False, advice.ACCEPT + DIGEST))
            s = self.deployed()
        with self.assertRaisesRegex(Refused, "contradicts the evidence"):  # R39-CF-3: no check reads this field
            self.client.call("/submit", {**ORDER, "selection": {**ORDER["selection"], "cutoff_utc": "2026-12-01T00:00:01Z"}})
        with self.assertRaisesRegex(Refused, "another copy"):
            self.client.call("/submit", {**ORDER, "selection": {**ORDER["selection"], "locator": {**LOCATOR, "snapshot": "9" * 64}}, "scope": {**SCOPE, "accepted": DIGEST}})
        self.assertEqual(self.gives(s, accepted="e" * 64)[0], ("LOCKED", "BOOKS_AND_STRIPE_DISAGREE", None))  # another one
        self.assertEqual(s.tries, 2)
        for how in ("breaks off before it compares", "ends unseen"):
            with self.subTest(how):
                self.says_no["the money"] = OSError()
                self.assertEqual(self.gives(s, accepted=DIGEST)[0][:2], ("WAIT", "OSERROR"))
                if how == "ends unseen":
                    path = self.base / "recover/recovery-tries.json"
                    path.write_bytes(canonical({**json.loads(path.read_bytes()), "why": None}))
                s = self.deployed()
                self.assertIn(DIGEST, s.status()["command"])  # what an earlier one has found still stands
                self.assertEqual(self.gives(s)[1], "this request contradicts the evidence; only a corrected one may be given")
        self.says_no.clear()
        self.assertEqual(self.gives(s, accepted=DIGEST)[0][0], "OPEN")
        self.assertEqual((s.found_out, self.held()), (None, True))
        self.a_day(s.co)

    def test_every_write_of_a_contradiction(self):
        """R39-REV-1. There is one record and one write. It fails, or the program ends before it or after it: the same request finds the same again, or stays refused."""
        for how in ("fails", "ends before", "ends after"):
            with self.subTest(how):
                self.doCleanups()
                self.setUp()
                s, real, on = self.role(), recovery_service.publish, [True]
                self.says_no["the money"] = disagree()

                def writes(path, raw, **k):
                    if on[0] and path.name == "recovery-tries.json" and json.loads(raw)["locked"]:
                        if how == "ends after":
                            real(path, raw, **k)
                        raise OSError(28, "No space") if how == "fails" else Killed
                    return real(path, raw, **k)
                with patch.object(recovery_service, "publish", writes), patch.object(threading, "excepthook", lambda a: None):
                    self.order()
                    self.soon(lambda s=s: not s.worker.is_alive())
                    if how == "fails":
                        v = s.status()
                        self.assertEqual((v["state"], v["why"]["word"]), ("LOCKED", "BOOKS_AND_STRIPE_DISAGREE"))
                        self.assertIn("cannot be written", v["command"])
                        self.ends(s)
                        self.s = None
                        s = self.deployed()  # and the volume never took it
                on[0] = False
                if how != "fails":
                    s = self.deployed()
                self.assertEqual(s.state, "LOCKED" if how == "ends after" else "WAIT")
                tries = s.tries + (how != "ends after")
                for _ in range(2):
                    self.assertEqual((self.gives(s)[0], s.tries), (("LOCKED", "BOOKS_AND_STRIPE_DISAGREE", None), tries))

    def test_a_disk_that_takes_it_later(self):
        s, real, full = self.role(), recovery_service.publish, [True]
        self.says_no["the money"] = disagree()

        def writes(path, raw, **k):
            if full[0] and path.name == "recovery-tries.json" and json.loads(raw)["locked"]:
                raise OSError(28, "No space")
            return real(path, raw, **k)
        with patch.object(recovery_service, "publish", writes):
            self.gives(s)
            full[0] = False
            self.assertNotIn("cannot be written", s.status()["command"])
        s = self.deployed()
        self.assertEqual((s.state, s.why["word"]), ("LOCKED", "BOOKS_AND_STRIPE_DISAGREE"))

    def test_what_is_found_out_after_its_time(self):
        """R39-SPL-1. The limit fires, or the role is stopped, while the comparison still works; what it finds counts for the request that stands."""
        for then in ("nothing", "by its own timer", "the same request", "with the digest"):
            with self.subTest(then):
                self.doCleanups()
                self.setUp()
                s, at, go = self.role(), threading.Event(), threading.Event()

                def compares(*a, at=at, go=go):
                    at.set()
                    go.wait(20)
                    raise disagree()
                self.compare = compares
                with patch.object(recovery_service, "WHOLE", 1.5 if then == "by its own timer" else recovery_service.WHOLE):
                    self.order()
                    at.wait(60)
                    if then == "by its own timer":
                        self.soon(lambda s=s: s.state == "WAIT", 15)
                    else:
                        s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=s.turn)
                self.assertEqual((s.state, s.why["word"]), ("WAIT", "THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT"))
                if then in ("the same request", "with the digest"):
                    self.client.call("/submit", {**ORDER, "scope": {**SCOPE, "accepted": DIGEST}} if then == "with the digest" else ORDER)
                    self.compare = lambda *a: (NS(), dict(REPORT))
                go.set()
                self.soon(lambda s=s: not s.worker.is_alive())
                if then == "with the digest":  # that is judged by itself
                    self.assertEqual((s.state, len(s.refused)), ("OPEN", 1))
                    continue
                self.assertEqual((s.state, s.why["word"], s.tries), ("LOCKED", "BOOKS_AND_STRIPE_DISAGREE", 1))
                s = self.deployed()
                self.assertEqual(s.state, "LOCKED")

    def test_no_state_without_somebody_who_works(self):
        """R38-BLA-1, as a class: each line of what a try does in the role fails once, wherever that is. Then it says WAIT, REOPEN or OPEN with a word, and a person gets on."""
        code = {f.__code__ for f in (recovery_service.Service.work, recovery_service.Service.begin, recovery_service.Service.aside, recovery_service.Service.record, recovery_service.Service.remember, recovery_service.Service.ended, recovery_service.Service.line, recovery_service.Service.fail, recovery_service.Service.let_go, recovery_service.Service.checks,
                                     recovery_service.Service.command_value, recovery_service.construct_coordinator, recovery_controller.execute, recovery_controller.keep_report, recovery_controller.restore_group)}

        def run(at, second):
            """A try in which that line fails. second: a try that comes after a broken one (it has more to do)."""
            self.doCleanups()
            self.setUp()
            s, seen = self.role(), []
            if second:
                self.says_no["the money"] = OSError()
                self.order()
                self.soon(lambda: not s.worker.is_alive())
                self.says_no.clear()

            def trace(frame, event, arg):
                if frame.f_code not in code:
                    return None
                if event == "line" and self.tracing:
                    here = (frame.f_code.co_name, frame.f_lineno)
                    if here not in seen:
                        seen.append(here)
                    if here == at:
                        self.tracing = False
                        raise OSError(28, "No space left on device")
                return trace
            self.tracing = True
            with patch.object(threading, "excepthook", lambda a: None):
                threading.settrace(trace)
                try:
                    self.order()
                finally:
                    threading.settrace(None)
                self.soon(lambda: not s.worker.is_alive())
            self.tracing = False
            return s, seen
        done = set()
        for second in (False, True):
            _, lines = run(None, second)
            self.assertGreater(len(lines), 70)
            for at in [x for x in lines if x not in done]:
                done.add(at)
                with self.subTest(at, second=second):
                    s, _ = run(at, second)
                    v = s.status()
                    self.assertIn(v["state"], ("WAIT", "REOPEN", "OPEN"))
                    self.assertTrue(v["state"] == "OPEN" or v["why"]["word"], v)
                    if v["state"] == "WAIT":
                        self.assertFalse(any(o.front.opened for o in self.owners.values()))
                        for _ in range(100):  # on a slow computer the restore of the broken try still works: the word says so, and a person waits as it says
                            self.order()
                            self.soon(lambda s=s: not s.worker.is_alive())
                            if (s.why or {}).get("word") != "THE_RESTORE_BEFORE_IS_STILL_AT_WORK_GIVE_IT_A_MINUTE":
                                break
                            time.sleep(.1)
                    if s.status()["state"] == "REOPEN":
                        repair_cli.operator_reopen(self.client)
                    self.assertEqual((s.status()["state"], self.gates(s.co), self.held()), ("OPEN", [True] * 6, True))

    def test_the_volume_of_another_coordinator(self):
        """R38-CF-3. The role recover on the volume of a business that was open: LOCKED, no trigger begins anything, and not one file of it is moved."""
        root = self.base / "recover"
        s = self.role()
        self.ends(s)
        self.s = None
        doc = {"schema": 1, "run": OLD, "phase": "OPEN", "boots": {}, "receipts": {}, "barrier": None, "seals": {}}
        for name, value in (("run.json", doc), ("run.json", {**doc, "phase": "INITIALIZING", "last_success": {"run": OLD}}), ("recovery-service-result.json", {"state": "PROVED"})):
            with self.subTest(name, value=value):
                (root / name).write_bytes(canonical(value))
                s = self.deployed()
                self.assertEqual((s.state, s.why["word"]), ("LOCKED", "THE_VOLUME_OF_ANOTHER_COORDINATOR"))
                self.assertEqual(self.gives(s)[1], "recovery restart unresolved")
                self.assertEqual((s.worker, (root / name).read_bytes(), (root / "try-before").exists()), (None, canonical(value), False))
                (root / name).unlink()

    def test_a_result_that_does_not_fit(self):
        """R38-CF-3. over() refuses it: that is no broken try. Neither the same request nor a corrected one begins anything over it."""
        s = self.opened()
        self.ends(s)
        path = self.base / "recover/recovery-service-result.json"
        path.write_bytes(canonical({**json.loads(path.read_bytes()), "maintenance_run": OLD}))
        self.assertFalse(recovery_service.over(self.base / "recover"))
        self.s = None
        s = self.deployed()
        self.assertEqual((s.state, self.gives(s)[0][0]), ("LOCKED", "LOCKED"))
        self.assertEqual(self.gives(s, account="acct_another")[1], "immutable recovery selection")
        self.assertEqual((s.worker, s.tries), (None, 1))

    def test_the_entrance_asks_once_more(self):
        """R38-CF-3. The last word before the entrance opens: only after the line, and not when the program is to end."""
        s = self.role()
        real, seen = recovery_service.Service.line, []

        def line(service, result):
            co = service.co
            for leaving, proved in ((False, False), (True, False), (True, True)):
                service.leaving, before = leaving, service.proved
                service.proved = proved
                with self.assertRaisesRegex(Refused, "publication stopped"):
                    co.front.open()
                service.leaving, service.proved = False, before
                seen.append(co.front.opened)
            real(service, result)
        with patch.object(recovery_service.Service, "line", line):
            self.goes_well(s, 1)
        self.assertEqual(seen, [False] * 3)

    def test_the_program_is_to_end_before_anything_is_begun(self):
        """R38-CF-3. The platform ends it while it asks: nothing is written. While its coordinator is made: that one gives no order."""
        for at in ("checks", "construct"):
            with self.subTest(at):
                self.doCleanups()
                self.setUp()
                s, make = self.role(), recovery_service.construct_coordinator

                def checks(service, real=recovery_service.Service.checks):
                    real(service)
                    service.leaving = True
                    service.fail()

                def construct(root, cfg, make=make, s=s):
                    c = make(root, cfg)
                    s.fail()
                    return c
                self.sent.clear()
                with patch.object(*((recovery_service.Service, "checks", checks) if at == "checks" else (recovery_service, "construct_coordinator", construct))):
                    self.order()
                    self.soon(lambda s=s: not s.worker.is_alive())
                files = {p.name for p in (self.base / "recover").iterdir()}
                self.assertEqual((s.status()["state"], self.restored), ("WAIT", []))
                self.assertEqual(files & {"recovery-selection.json", "recovery-tries.json", "run.json"}, set() if at == "checks" else {"recovery-selection.json", "recovery-tries.json", "run.json"})
                self.assertEqual([x for x in self.sent if x[0] in MEMBERS and x[1] == "/submit"], [])

    def test_the_timer_of_an_older_try(self):
        """R38-CF-3. It comes late, while the next try works: that one goes on."""
        s = self.role()
        self.says_no["the money"] = OSError()
        self.order()
        self.soon(lambda: not s.worker.is_alive())
        self.says_no.clear()
        old, real, seen = s.turn, self.compare, []

        def late(*a):
            s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=old)
            seen.append(s.state)
            return real(*a)
        self.compare = late
        self.goes_well(s, 2)
        self.assertEqual(seen, ["RUNNING"])

    def test_a_restore_that_still_works(self):
        """R38-CF-3. A service whose restore goes on refuses another try, and says so; the same try only hears how far it is."""
        self.role()
        boot, go = self.boots["legal"], threading.Event()
        boot.restore = lambda *a: go.wait(30) and {}
        body = {"action": "recovery-restore", "member": "legal", "locator": LOCATOR}
        order = {**body, "boot": boot.boot, "operation": "restore-" + hashlib.sha256(canonical({"member": "legal", "locator": LOCATOR})).hexdigest()}
        self.assertEqual(boot.dispatch("/submit", {**order, "try": "1" * 32})["state"], "PENDING")
        worker = boot.worker
        for path, asked in (("/submit", {**order, "try": "2" * 32}), ("/status", {**body, "boot": "discover"})):
            with self.assertRaisesRegex(Refused, "still at work"):
                boot.dispatch(path, asked)
        self.assertEqual((boot.dispatch("/submit", {**order, "try": "1" * 32})["state"], boot.worker is worker, boot.turns), ("PENDING", True, ["1" * 32]))
        go.set()
        worker.join()

    def test_who_is_answered_while_it_works(self):
        """An order-permit only while a try runs, and none of the ordinary commands before the recovery is over."""
        s, seen = self.role(), []
        permit = {"kind": "order-permit", "order": {}}

        def ask():
            for path, body in (("/status", permit), ("/repair-status", {"command": "reopen"}), ("/repair", {"command": "reopen", "after": 0}), ("/submit", {"kind": "scheduled_backup", "due": 1})):
                try:
                    s.dispatch(path, body)
                    seen.append("answered")
                except Refused as exc:
                    seen.append(str(exc))
        ask()
        real = self.compare
        self.compare = lambda *a: (ask(), real(*a))[1]
        self.order()
        self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        no = "fixed recovery control"
        self.assertEqual(seen, [no] * 4 + ["nobody waits for this order"] + [no] * 3)

    def test_an_order_that_is_under_way_when_the_try_ends(self):
        """The service asks for leave a moment after the end of the try, while the worker of the role still waits for its answer: it gets none, and begins nothing."""
        s, real, seen = self.role(), coordinator.Coordinator.send, []

        def send(c, m, body):
            if body["action"] == "verify" and m == "legal" and not seen:
                s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=s.turn)
                try:
                    seen.append(s.dispatch("/status", {"kind": "order-permit", "order": dict(c.waits_for)}))
                except Refused as exc:
                    seen.append(str(exc))
            return real(c, m, body)
        with patch.object(coordinator.Coordinator, "send", send):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((seen, s.state), (["fixed recovery control"], "WAIT"))
        self.assertNotIn("verify", [v["action"] for v in self.owners["legal"].journal.doc["operations"].values()])
        self.goes_well(s, 2)

    def test_proved_for_the_rest_of_its_life(self):
        """Once proved, a service never asks for a recovery again: after backups, ordinary deployments of both kinds, a kill, reopenings, a backup that failed and was ended.
        The witness (last_recovery) is in every version of its control file from the line on."""
        s = self.opened()
        c, now, seen, real = s.co, int(time.time()), [], five.owner_state.Journal.persist

        def persist(j, value):
            real(j, value)
            root = j.path.parent
            seen.append((restore_again.unproved(root, value), type(value.get("last_recovery")) is dict, {p.name for p in root.iterdir()} >= {"member-restore-intent.json", "member-restore-complete.json"}))
        copies = 0
        with patch.object(five.owner_state.Journal, "persist", persist):
            for day, (variable, clean) in enumerate((("1", True), ("0", True), ("1", False), ("0", False))):
                self.restarted(MEMBERS, variable, clean)
                look = self_open.SelfOpen(c, now=lambda day=day: now + 86400 * (day + 1))
                if not clean:
                    repair_cli.operator_reopen(self.client)
                self.soon(lambda look=look: look.look() == "FINE")
                copies += 5
                self.a_day(c, copies)
                self.shift += 86400
            due = self.client.call("/status", {"kind": "scheduled_backup"})["observer"]["monitoring"]["expected_due"]
            b2, self.w.b2 = self.w.b2, None  # B2 does not answer: the backup fails with copies begun
            self.client.call("/submit", {"kind": "scheduled_backup", "due": due})
            self.soon(lambda: not c.scheduled_worker.is_alive())
            self.w.b2 = b2
            self.assertEqual(repair_cli.operator_command(self.client, "end-backup", c.doc["run"]) is not None, True)
            repair_cli.operator_reopen(self.client)
            look = self_open.SelfOpen(c, now=lambda: now + 86400 * 6)
            self.soon(lambda: look.look() == "FINE")
            self.shift += 86400
            self.a_day(c, copies + 5)
        self.assertGreater(len(seen), 150)
        self.assertEqual(set(map(str, seen)), {str((None, True, True))})
        for m, o in self.owners.items():
            self.assertFalse(o.view()["unproved"])
            with self.assertRaisesRegex(Refused, "was opened"):  # and nobody ever empties it
                restore_again.look(self.base / m, m, LOCATOR)

    def test_no_thread_for_the_try(self):
        s, real = self.role(), threading.Thread.start
        with patch.object(threading.Thread, "start", lambda t: (_ for _ in ()).throw(RuntimeError("can't start new thread")) if t.name == "fixed-recovery-run" else real(t)):
            self.assertEqual(self.gives(s)[1], "no try could begin; give the trigger again")
        self.assertEqual((s.state, s.identity), ("WAIT", None))
        with patch.object(recovery_service.Service, "record", lambda s, **k: (_ for _ in ()).throw(OSError(28, "No space"))):  # R38-BLA-1: and what broke is said
            self.assertEqual(self.gives(s)[0], ("WAIT", "OSERROR", None))
        self.goes_well(s, 2)

    def test_what_cannot_be_read_is_no_contradiction(self):
        """R38-BLA-2. At the start of the role on a volume whose recovery is over, and on one whose try broke off."""
        real = os.open
        for over in (True, False):
            self.doCleanups()
            self.setUp()
            s = self.role()
            if not over:
                self.says_no["the money"] = OSError()
            self.order()
            self.soon(lambda s=s: not s.worker.is_alive())
            self.ends(s)
            root = self.base / "recover"
            for name in ("recovery-selection.json", "recovery-service-result.json", "recovery-bootstrap.json") if over else ("recovery-selection.json", "recovery-tries.json"):
                for times in (1, 99):
                    with self.subTest(name, over=over, times=times):
                        left = [times]

                        def fails(path, *a, left=left, name=name, **k):
                            if str(path).endswith("recover/" + name) and left[0]:
                                left[0] -= 1
                                raise OSError(5, "Input/output error")
                            return real(path, *a, **k)

                        def starts(over=over):
                            if over:
                                return recovery_service.over(root)
                            t = recovery_service.Service(root, self.cfg)
                            os.close(t.fd)
                            return t.state
                        with patch.object(os, "open", fails):
                            if times == 1:
                                self.assertEqual(starts(), True if over else "WAIT")
                                continue
                            with self.assertRaisesRegex(Refused, "cannot be read; deploy it again"):
                                starts()
            self.s = None

    def test_a_second_disaster(self):
        """R38-NEM-2. The five have new empty volumes, the role has its old one: no recovery begins there, and the trigger, the mail and the log say what is missing."""
        word = "THIS_SERVICE_WAITS_FOR_A_RESTORE_ON_AN_EMPTY_VOLUME"
        for restarted in (False, True):
            with self.subTest(restarted=restarted):
                self.doCleanups()
                self.setUp()
                s = self.opened()
                c = s.co
                self.a_day(c)
                for m in MEMBERS:
                    self.gone(self.owners[m])
                    shutil.rmtree(self.base / m)
                    for name in (m, "control", "backup"):
                        (self.base / m / name).mkdir(mode=0o700, parents=True)
                    self.waits(m)
                if restarted:
                    c = self.its_place(s, c, "recover")
                look = self_open.SelfOpen(c)
                self.assertEqual(look.look(), "STAYS_SHUT_" + word)
                state = self.told()
                self.assertEqual((state["trouble"]["word"], state["trouble"]["member"], state["trouble"]["command"]), (word, ",".join(MEMBERS), self_open.HELPS[word]))
                for scope in ({}, {"account": "acct_another"}):
                    answer, no = self.gives(NS(worker=None), **scope)
                    self.assertEqual((answer, no), (("NO_RECOVERY_HERE", word, ",".join(MEMBERS)), "no recovery can begin here"))
                self.assertEqual(self.restored, list(MEMBERS))  # of the first one
                with self.assertRaises(Refused) as why:
                    repair_cli.operator_reopen(self.client)
                self.assertIn(word, str(why.exception))
                shutil.rmtree(self.base / "recover")  # as it says
                self.w.b2.clear()
                if s.fd is not None:
                    self.ends(s)
                self.s = None
                self.shift += 86400
                self.goes_well(self.deployed(), 1)

    def an_open_business(self):
        """An ordinary coordinator and its five, open, with a backup and something that was booked after it."""
        for m in MEMBERS:
            self.gone(self.owners[m])
            shutil.rmtree(self.base / m)
            for name in (m, "control", "backup"):
                (self.base / m / name).mkdir(mode=0o700, parents=True)
            self.owners[m] = self.deploy(m)
        c = self.w.c = coordinator.Coordinator(self.base / "coordinator", TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        self.assertTrue(c.begin(False))
        self.a_day(c)
        (self.owners["finance"].source / "booked").write_bytes(b"after the backup")
        return c

    def test_a_running_business_in_the_wrong_mode(self):
        """R39-NEM-1. One variable is wrong, and nothing is lost: no word and no mail orders a recovery, and the way out that is named is the way out."""
        c = self.an_open_business()
        left_in_order.leave(self.owners["finance"], 5)
        self.waits("finance")
        now = [int(time.time())]
        look = self_open.SelfOpen(c, now=lambda: now[0])
        word = "THIS_SERVICE_HOLDS_ITS_OWN_STORE_AND_IS_STARTED_IN_THE_WRONG_MODE"
        self.assertEqual((look.look(), c.restores), ("STAYS_SHUT_" + word, {}))
        with self.assertRaisesRegex(Refused, "WRONG_MODE"):
            repair_cli.operator_reopen(self.client)
        self.assertEqual(self.client.call("/submit", ORDER)["why"]["word"], "THIS_IS_AN_ORDINARY_COORDINATOR")
        told = str(self.told()) + str([x["lines"] for x in self.observer.schedule.troubles(now[0] + 5)])
        self.assertIn("set the variable BACKUP_RECOVERY_MODE of finance to 0", told)
        self.assertNotIn("recovery is needed", told)
        with self.assertRaisesRegex(Refused, "a store of no restore"):
            self.boots["finance"].dispatch("/status", {"action": "recovery-restore", "member": "finance", "boot": "discover", "locator": LOCATOR})
        self.owners["finance"] = self.deploy("finance")  # what the word says

        def fine():
            now[0] += 6
            return look.look() == "FINE"
        self.soon(fine)
        self.assertEqual((self.gates(c), (self.owners["finance"].source / "booked").read_bytes()), ([True] * 6, b"after the backup"))

    def test_the_role_recover_on_a_running_business(self):
        """R39-NEM-3. The word speaks of no request, and the way out that it names is one."""
        c = self.an_open_business()
        root = self.base / "coordinator"
        fcntl.flock(c.owner_fd, fcntl.LOCK_UN)
        before = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
        self.cfg = {"token": TOKEN, "password": "p" * 40, "credentials": {"key_id": "k" * 25, "key": "s" * 31}, "stripe_key": "x"}
        s = recovery_service.Service(root, self.cfg)
        v = s.stands()
        s.close()
        self.assertEqual((s.state, v["word"]), ("LOCKED", "RECOVERY_LOCKED_THE_VOLUME_OF_ANOTHER_COORDINATOR"))
        self.assertIn("give this service the start command of the coordinator back", v["command"])
        self.assertEqual({n: (root / n).read_bytes() for n in before}, before)
        self.assertFalse(recovery_service.begun(root))  # so the ordinary coordinator starts there
        c = self.w.c = coordinator.Coordinator(root, TOKEN, "p" * 40, recover=True, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        c.begin(True)
        look = self_open.SelfOpen(c)
        self.soon(lambda: look.look() == "FINE")

    def test_which_restore_is_not_proved(self):
        """R39-CF-2, 1. Each mark by itself says that a restore was here, and a note that is torn, strange or incomplete proves nothing."""
        self.opened()
        control = self.owners["legal"].root
        journal, copy_ = json.loads((control / "owner-state.json").read_bytes()), restore_again.copy_of(json.loads((control / restore_again.INTENT).read_bytes()))
        without = {k: v for k, v in journal.items() if k != "last_recovery"}
        intent, complete = ((control / n).read_bytes() for n in (restore_again.INTENT, restore_again.COMPLETE))
        for what, files, j, wanted in (
            ("an original store", {}, without, None), ("it is proved", {restore_again.INTENT: intent, restore_again.COMPLETE: complete}, journal, None), ("it is not", {restore_again.INTENT: intent, restore_again.COMPLETE: complete}, without, copy_),
            ("the note is torn", {restore_again.INTENT: intent[:40], restore_again.COMPLETE: complete}, without, {}), ("the note has something more", {restore_again.INTENT: canonical({**json.loads(intent), "x": 1}), restore_again.COMPLETE: complete}, without, {}),
            ("it was cut off", {restore_again.INTENT: intent}, without, {}), *((n + " alone", {n: b"{}"}, without, {}) for n in (restore_again.COMPLETE, restore_again.OWNER, restore_again.AWAY)),
            ("proved, and it is being put away", {restore_again.INTENT: intent, restore_again.COMPLETE: complete, restore_again.AWAY: b"{}"}, journal, {}),
        ):
            with self.subTest(what), tempfile.TemporaryDirectory() as root:
                for n, raw in files.items():
                    (Path(root) / n).write_bytes(raw)
                self.assertEqual(restore_again.unproved(root, j), wanted)

    def test_an_empty_volume_is_named_before_one_that_is_not_proved(self):
        """The first needs a decision about volumes, the second only the role recover."""
        def says(text):
            def call(path, body):
                raise Refused(text)
            return NS(call=call)
        c = NS(clients={m: says(restore_again.EMPTY if m == "legal" else restore_again.UNPROVED) for m in MEMBERS}, doc={}, observer=None, root=self.base)
        look = self_open.SelfOpen.__new__(self_open.SelfOpen)
        look.c = c
        self.assertEqual((look.judge(), look.about), ("STAYS_SHUT_THIS_SERVICE_WAITS_FOR_A_RESTORE_ON_AN_EMPTY_VOLUME", ",".join(MEMBERS)))

    def test_every_advice_reaches_the_observer(self):
        """It takes a command of 200 plain characters and nothing else: one that is longer, or has another sign in it, would never come as a mail."""
        s = self.role()
        s.unwritten = False
        plain = re.compile("[A-Za-z0-9 ,._-]{1,200}")
        said = [v % {"who": ",".join(MEMBERS)} for v in (*self_open.HELPS.values(), self_open.EARLIER)]
        for state in ("WAIT", "LOCKED"):
            for why in ({"word": "X", "member": ",".join(MEMBERS)}, {"word": "THERE_IS_ANOTHER_INVOICE_A_LIMIT_OF_THIS_RECOVERY", "member": None}, {"word": recovery_service.OTHERS, "member": None}, {"word": "X", "member": None, "events": ["payment_intent.succeeded evt_" + "1" * 30] * 3}):
                s.state, s.why, s.tries = state, why, 99
                said.append(s.stands()["command"])
        with patch.object(s, "unwritten", True), patch.object(s, "remember", lambda: None):
            said.append(s.stands()["command"])
        for command in said:
            with self.subTest(command):
                self.assertTrue(plain.fullmatch(command), len(command))
        s.state, s.why, s.tries = "WAIT", None, 0

    def test_every_kind_of_volume_in_both_modes(self):
        """The word of a service that waits for a restore is what lies on its volume, and mode 0 is offered only where an ordinary service finds its store."""
        s = self.opened()
        proved = self.base / "legal"
        self.ends(s)
        self.s = None
        for o in self.owners.values():
            self.gone(o)
        control = {p.name: p.read_bytes() for p in (proved / "control").iterdir() if p.is_file() and p.stat().st_size}
        journal = json.loads(control["owner-state.json"])
        old = canonical({k: v for k, v in journal.items() if k != "last_recovery"})
        new = canonical({"schema": 1, "member": "legal", "boot": "0" * 32, "run": None, "operations": {}})
        marks = {n: raw for n, raw in control.items() if n.startswith("member-restore-")}
        store = {"store": b"x", "legal.lock": b""}
        for what, files, says, again_ in (
            ("empty", {}, restore_again.EMPTY, "FRESH"), ("a new one that an ordinary service has met", {"control/owner-state.json": new, "control/owner-state.lock": b""}, restore_again.EMPTY, "FRESH"),
            ("its own store", {"legal/" + n: v for n, v in store.items()} | {"control/owner-state.json": old}, restore_again.HOLDS, restore_again.FOREIGN), ("its own store and no control file", {"legal/store": b"x"}, restore_again.HOLDS, restore_again.FOREIGN),
            ("its own store is gone, its backups are not", {"backup/x": b"x"}, restore_again.HOLDS, restore_again.FOREIGN), ("a control file with a run and no store", {"control/owner-state.json": old}, restore_again.HOLDS, restore_again.FOREIGN),
            ("a restore that was cut off", {"control/" + restore_again.INTENT: marks[restore_again.INTENT], "legal/part": b"x"}, restore_again.UNPROVED, "AGAIN"),
            ("a restore that nobody has proved", {"legal/" + n: v for n, v in store.items()} | {"control/" + n: v for n, v in {**marks, "owner-state.json": old}.items()}, restore_again.UNPROVED, None),
            ("a restore that is proved and was being put away", {"legal/store": b"x"} | {"control/" + n: v for n, v in {**marks, "owner-state.json": control["owner-state.json"], restore_again.AWAY: b"{}"}.items()}, restore_again.UNPROVED, None),
            ("a control file that nobody can read", {"control/owner-state.json": b"{", "legal/store": b""}, restore_again.HOLDS, restore_again.FOREIGN), ("one that nobody can read, and no store", {"control/owner-state.json": b"{"}, restore_again.UNCLEAR, restore_again.UNCLEAR),
            ("the volume of another service", {"seo/store": b"x"}, restore_again.UNCLEAR, None),
        ):
            with self.subTest(what), tempfile.TemporaryDirectory() as root:
                root = Path(root).resolve()
                for n in ("legal", "control", "backup"):
                    (root / n).mkdir()
                for n, raw in files.items():
                    (root / n).parent.mkdir(exist_ok=True)
                    (root / n).write_bytes(raw)
                boot = recovery_owner_boot.RestoreBoot(self.boots["legal"].cfg, root=root, restore=None, construct=None, prerequisites=None, front=None)
                with self.assertRaises(Refused) as no:
                    boot.dispatch("/status", {"member": "legal", "boot": "discover"})
                self.assertEqual(str(no.exception), says)
                self.assertEqual({str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}, files)
                try:
                    found = restore_again.look(root, "legal", LOCATOR)
                except Refused as exc:
                    found = str(exc)
                if again_ is not None:
                    self.assertEqual(found, again_)

    def test_the_volume_from_before_the_end_is_put_back_later(self):
        """R39-REV-3. It is rightly shut, and the advice does not go round in a circle."""
        s = self.opened()
        c = s.co
        o = self.owners["legal"]
        path = o.root / "owner-state.json"
        left_in_order.leave(o, 5)
        self.gone(o)
        path.write_bytes(canonical({k: v for k, v in json.loads(path.read_bytes()).items() if k in ("schema", "member", "boot", "run")} | {"operations": {}}))
        for mode in ("0", "1"):
            with self.subTest(mode):
                self.owners["legal"] = self.deploy("legal") if mode == "0" else self.owners["legal"]
                if mode == "1":
                    self.waits("legal")
                look = self_open.SelfOpen(c)
                self.soon(lambda look=look: "NOT_PROVED" in look.look())
                self.assertIn("The recovery is over and", self.told()["trouble"]["command"])
                self.assertNotIn("recover-trigger", self.told()["trouble"]["command"])
                self.assertFalse(self.owners["legal"].front.opened)
                self.assertIn(coordinator.ordinary(c)["why"]["word"], ("THIS_IS_AN_ORDINARY_COORDINATOR", self_open.NOT_PROVED))  # never that this volume is empty

    def test_an_outage_of_the_same_day_is_no_silence_of_the_next_work(self):
        """R38-NEM-3."""
        s = self.opened()
        c = s.co
        c.silences.total = 5000
        look, words = self_open.SelfOpen(c), set()
        done = threading.Event()
        threading.Thread(target=lambda: (repair_cli.operator_reopen(self.client), done.set()), daemon=True).start()
        while not done.is_set():
            look.look()
            words.add(((self.told() or {}).get("trouble") or {}).get("word"))
        self.assertEqual(words, {None})

    def test_the_timer_comes_after_the_good_end(self):
        """R37-SPL-1."""
        s = self.opened()
        s.fail("THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT", running=True)
        self.assertEqual((s.state, s.stopped, self.gates(s.co)), ("OPEN", False, [True] * 6))

    def test_the_refusals_of_a_recovery_are_fixed_texts(self):
        """They are told as they are: none of them may carry a value. The advice in them stands in advice.py."""
        def of_constants(n):
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
                return of_constants(n.left) and of_constants(n.right)
            if isinstance(n, ast.Constant):
                return True
            name = n.attr if isinstance(n, ast.Attribute) and ast.unparse(n.value) == "advice" else getattr(n, "id", "")
            return type(vars(advice).get(name)) is str
        for name in ("recovery_controller", "recovery_bootstrap", "recovery_service", "recovery_books", "after_recovery", "recovery_owner", "recovery_owner_boot", "provider_recovery", "remote_restore", "packaged_restore", "restore_transport", "bounded_process", "restore_again", "member_restore"):
            for node in ast.walk(ast.parse((_runtime_path.RUNTIME / (name + ".py")).read_text())):
                if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")).endswith("Refused") and node.args:
                    fixed = of_constants(node.args[0]) or ast.unparse(node.args[0]) in ("first", "code", "NAMED[key]") or type({**vars(restore_again), **vars(importlib.import_module(name))}.get(ast.unparse(node.args[0]).removeprefix("restore_again."))) is str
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
                    self.assertIn(advice, self.told()["command"])
                    for m in MEMBERS:
                        vars(self.owners[m]).pop("dispatch")
                        recovery_owner.install(self.owners[m])
                        self.restarted([m], "1")
                else:
                    self.restarted(MEMBERS, "1")
                    other(MEMBERS, owner_wire.TALK + 1)
                    look = self_open.SelfOpen(c)
                    self.assertEqual({look.look() for _ in range(3)}, {"WAITS_PROGRAMS_OF_DIFFERENT_VERSIONS"})
                    self.assertIn("deploy coordinator again", self.told()["command"])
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
