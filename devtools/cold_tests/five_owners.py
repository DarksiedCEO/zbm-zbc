"""Five owners and their coordinator in one process, with the real modules on real files: coordinator, rearm on both sides, control files, note.
The observer is the real one, without its port and its mails.
Stand-ins: the network, the gates, the application and the look at the process space. A new Owner on the same folder is a new deployment of that service."""
import contextlib
import copy
import fcntl
import io
import os
import secrets
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import application_watch
import b2_adapter
import b2_catalog
import cold_capture
import coordinator
import coordinator_rearm as rearm
import distributed_transfer
import left_in_order as note
import log_reconcile
import money_hold
import money_line
import original_repair
import owner
import owner_rearm
import owner_state
import owner_wire
import restore_again
from dependency_relay import Authority
from observer_control import Control
from owner_wire import MEMBERS, Refused, canonical

TOKEN, RUN = "c" * 64, "cold-" + "a" * 32


def digest(value):
    return b2_adapter.digest(value)


def publish_catalog(catalog):
    """RemoteCatalog.publish without restic: the same files in the same order."""
    here = {"set_id": catalog.run, "catalog_sha256": digest(catalog.catalog)}
    (catalog.root / "catalog.lock").touch()
    catalog.save("catalog-intent.json", {"phase": "PENDING", **here})
    catalog.save("catalog-state.json", {"phase": "PENDING", **here})
    locator = catalog.locator(digest(here))
    catalog.save("catalog-locator.json", locator)
    catalog.save("catalog-state.json", {"phase": "PUBLISHED", "set_id": catalog.run, "locator_sha256": digest(locator)})
    return locator


def wire(dispatch, path, body):
    """owner_wire without the network: its paths, its sizes, and an error that arrives as a text."""
    assert path in owner_wire.PATHS and len(canonical(body)) <= owner_wire.MAX_REQUEST, path
    try:
        out = canonical(dispatch(path, owner_wire.decode(canonical(body))))
    except owner_wire.NoAnswer as exc:
        raise owner_wire.NoAnswer("there: " + str(exc)) from None
    except Refused as exc:
        raise Refused(str(exc)[:100]) from None
    except Exception as exc:
        raise owner_wire.NoAnswer("there: " + type(exc).__name__) from None
    assert len(out) <= owner_wire.MAX_RESPONSE, path
    return owner_wire.decode(out)


class Token(str):
    """It knows its world: whoever is given it as a key finds the coordinator and the observer there."""


def client(member, host, port, key, seconds=3):
    """owner_wire.Client for an owner: the two that it asks."""
    return NS(call=lambda path, body: wire(key.world.c.catalog_status if member == "coordinator" else key.world.observer.dispatch, path, body))


class Front:
    door = None  # the real gate before Finance, where a walk has one (test_every_day_of_a_business.opens)
    passed = property(lambda self: self.door.passed if self.door else 0)

    def since(self, mark):
        return self.door is None or self.door.since(mark)

    """The gate without its five listeners: only whether it is open."""

    def __init__(self, *a, **kw):
        self.opened = False

    def open(self):
        self.opened = True

    def close(self, *a):
        self.opened = False

    stop = close


class Owner:
    def __init__(self, world, member):
        self.world, self.member, self.boot, self.token = world, member, secrets.token_hex(16), Token(TOKEN)
        self.token.world = world
        self.root, self.source = world.base / member / "control", world.base / member / "store"
        if (world.base / member / member).is_dir():
            self.source = world.base / member / member  # a volume as a restore finds and leaves it
        self.source.mkdir(parents=True, exist_ok=True)
        self.layout = NS(backup=world.base / member / "backup", control=self.root)
        (self.source / "store").touch()
        (self.source / original_repair.LOCK[member]).touch()
        self.mutex, self.worker, self.repairs, self.scheduler_control = threading.RLock(), None, NS(worker=None, records={}, resolved=dict), None
        self.fenced, self.why, self.leaving, self.child, self.guard, self.breaks = False, "", False, None, None, None
        self.journal = owner_state.Journal(self.root / "owner-state.json", member, self.boot)
        self.phase = "RECOVERY_REQUIRED" if self.journal.recovered else "CLOSED"
        self.env, self.application = {"SEO_CALLER_TOKENS": '{"dashboard":"d"}', **{p + "_SERVICE_TOKEN": "t" for p in owner.PREFIX.values()}}, application_watch.Watch(self)
        self.reconcile = ""  # its variable
        self.relay, self.relay_mode = Authority(TOKEN, member, self.boot, lambda: True, None), "CLOSED"
        self.front = Front()
        self.line = money_line.Line(self.root, self.source / "fin_log.jsonl", lambda: self.env["FIN_SERVICE_TOKEN"], self.front)

    def tell(self):
        pass

    def left_in_order(self):
        return note.found(self)

    guard_identity = owner.Owner.guard_identity
    release_guard = owner.Owner.release_guard
    headers = owner.Owner.headers
    pause = owner.Owner.pause
    audits = owner.Owner.audits
    ask_coordinator = owner.Owner.ask_coordinator

    def ledger_answers(self, seconds):
        return True
    took = {}

    def req(self, path, headers=None, timeout=3):
        """The application's own port. says: what it answers, or None if it hangs."""
        if self.says is None:
            raise TimeoutError
        return self.says if self.says != "well" else (200, {"valid": True, "status": "ok", "fatal": [], "epoch": "e", "head_sha256": "0" * 64, "voidable": {"lines": [], "event_ids": []}, "audits_running": 0})

    def view(self, operation=None):
        d = self.journal.doc
        return {"talk": owner_wire.TALK, "log_end": log_reconcile.log_end(self), "new_money_held": self.member == "finance" and money_hold.waits(self.root), "held_invoices": self.line.says() if self.member == "finance" else None, "unproved": restore_again.unproved(self.root, d) is not None, "member": self.member, "boot": self.boot, "phase": self.phase, "run": d["run"], "child_pid": 7 if self.child else None, "fenced": self.fenced or self.journal.recovered, "in_doubt": self.fenced, "number": d.get("number", 0), "busy": False,
                "left_in_order": self.left_in_order() is not None, "names_a_list": log_reconcile.names(self), "application": self.application.says(), "last_success": d.get("last_success"), "failure": getattr(self, "failure", None), "operations": copy.deepcopy(owner.Owner.visible_operations(self))}

    def start(self, initial=False):
        note.used(self)
        self.says = "well"  # whatever it was, this one is new
        if self.breaks == "start":
            raise Refused("native child not ready")
        self.child, self.phase = NS(pid=7, poll=lambda: None), "READY_CLOSED"
        return {}

    def effect(self, action, run):
        if action == self.breaks:
            raise Refused("native child not ready")
        if action == "start":
            return self.start()
        if action == "verify":
            self.phase = "VERIFIED_CLOSED"
        elif action == "publish":
            self.phase, self.front.opened, self.relay_mode = "OPEN", True, "NORMAL"
        elif action == "close":
            self.phase, self.front.opened, self.relay_mode = "CLOSED", False, "DRAIN"
        elif action == "stop":
            self.stop()
        elif action == "seal":
            cold_capture.source_inventory(self.source, self.member)
            copy_ = self.layout.backup / run / "sealed"
            copy_.mkdir(parents=True)
            (copy_ / "data").write_text("x")
            (copy_.parent / "stage").mkdir()
            self.phase = "SEALED_LOCKED"
            files = {"store": {"bytes": 1, "sha256": "1" * 64}}
            self.sealed = {"member": self.member, "set_id": run, "snapshot": digest([run, self.member]), "manifest": {"member": self.member, "set_id": run, "files": files}, "repository_files": files}
            return self.sealed
        elif action == "restart":
            self.release_guard()
            return self.start()
        else:
            return self.transfer(action, run)
        return {}

    def transfer(self, action, run):
        """distributed_transfer without restic: the same files, the same receipts. world.b2 is what the bucket holds, or None if it does not answer."""
        root, w = self.layout.backup / run, self.world
        if w.b2 is None:
            raise Refused("TRANSFER_UNCERTAIN")
        if action == "upload":
            for name, text in (("transfer.lock", b""), ("transfer.json", canonical({"phase": "VERIFIED", "set_id": run, "member": self.member}))):
                (root / name).write_bytes(text)
            s = self.sealed
            self.uploaded = w.b2[run, self.member] = {"schema": "b2-restic-member-v1", "set_id": run, "member": self.member, "repository": b2_adapter.BASE + run + "/" + self.member, "source_snapshot": s["snapshot"], "snapshot": digest(s),
                                                      "manifest_sha256": digest(s["manifest"]), "seal_sha256": digest(s), "verification": "full-read-data-and-exact-file-dumps"}
        if action in ("upload", "verify_remote"):
            return self.uploaded
        proof = w.c.catalog_status("/status", {"kind": "complete_catalog", "run": run})
        summary = {k: proof[k] for k in ("catalog_sha256", "catalog_snapshot")}
        if action == "retire":
            return {"run": run, **summary}

        def cleanup(uploaded, proof):
            distributed_transfer.require_proof(proof, self.sealed, uploaded)
            (root / "cleanup-intent.json").write_text("{}")
            shutil.rmtree(root / "sealed")
            shutil.rmtree(root / "stage")
            result = {"schema": "b2-cleanup-v1", "deleted": True, "run": run, "member": self.member, "locator_sha256": digest(proof["locator"]), **summary}
            (root / "cleanup-result.json").write_bytes(canonical({"phase": "DONE", "receipt": result}))
            return result
        with patch.object(owner, "Client", lambda *a: NS(call=w.c.catalog_status)):
            return owner.Owner.cleaned(self, NS(cleanup=cleanup), self.uploaded, run)  # the real one: it keeps the place of the backup (item 101)

    lost = owner.Owner.lost
    visible_operations = owner.Owner.visible_operations
    dispatch = owner.Owner.dispatch
    way_back = owner.Owner.way_back

    def submit(self, body):
        """The real dispatch with its real thread, only that the thread's end is waited for."""
        out = self.dispatch("/submit", body)
        if self.worker is not None:
            self.worker.join()
        return out

    def cleanup(self):
        """The end of a supervisor whose application has ended."""
        self.front.stop()
        self.release_guard()
        self.journal.close()
        self.journal.fd = None

    def stop(self, seconds=40):
        self.child = None
        self.guard = os.open(self.source / original_repair.LOCK[self.member], os.O_RDWR)
        fcntl.flock(self.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.phase, self.relay_mode, self.stopped_inventory = "STOPPED_LOCKED", "CLOSED", cold_capture.stored(self.source)

    def call(self, path, body):
        if path == "/submit":
            return self.submit(body)
        with self.mutex:
            if path == "/status" and body.get("inspect"):
                self.layout.backup.mkdir(exist_ok=True)
                return owner.Owner.dispatch(self, path, body)
            if path == "/status":
                return self.view()
            if path == "/relay-bind":
                return self.dispatch(path, body)
            if path == "/rearm-close":
                self.fenced, self.front.opened = True, False
                return {}
            return copy.deepcopy(owner_rearm.dispatch(self, path, body))


class World:
    """All five open since a first start."""

    def __init__(self, base, first_due=None):
        first_due = first_due or int(time.time()) + 7200
        self.base, self.owners, self.b2 = Path(base), {}, None
        ops = {m: {RUN + ":" + m + ":" + a + ":1": {"run": RUN, "action": a, "phase": "DONE"} for a in ("start", "verify", "publish")} for m in MEMBERS}
        for m in MEMBERS:
            o = self.owners[m] = Owner(self, m)
            o.journal.doc = dict(o.journal.doc, run=RUN, operations=ops[m])
            o.journal.persist(o.journal.doc)
            o.start()
            o.effect("publish", RUN)
        root = self.base / "coordinator"
        root.mkdir()
        (self.base / "coordinator-backup").mkdir()
        self.watch(first_due)
        boots = {m: o.boot for m, o in self.owners.items()}
        for o in self.owners.values():
            o.relay.bind(boots)
        (root / "run.json").write_bytes(canonical({"schema": 1, "run": RUN, "phase": "OPEN", "boots": boots, "barrier": None, "seals": {},
                                                   "receipts": {k: {"phase": "DONE", "body": {"action": v["action"]}} for m in MEMBERS for k, v in ops[m].items()}}))
        self.c = None
        self.coordinate()

    def watch(self, first_due):
        """The observer is deployed: a new one, if its volume is empty."""
        self.observer = Control(self.base / "observer/monitor.sqlite", TOKEN, first_due=first_due, cadence=86400, grace=900)

    def coordinate(self):
        """The coordinator is deployed again; whether it opens by itself."""
        self.end()
        c = self.c = coordinator.Coordinator(self.base / "coordinator", TOKEN, "p" * 40, recover=True, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        c.clients = {m: NS(call=lambda p, b, m=m: wire(self.owners[m].call, p, b)) for m in MEMBERS}
        c.catalog.paths = lambda run: (self.base / "coordinator-backup" / run, c.root / ("catalog-" + run + ".json"))
        self.observer.completion = NS(call=lambda p, b: self.c.catalog_status(p, b))
        c.observer = NS(member="observer", call=lambda p, b: wire(self.observer.dispatch, p, b))
        return c.begin(True)

    def end(self):
        if self.c is not None:
            os.close(self.c.owner_fd)

    def deploy(self, *names, clean=False):
        for m in names or MEMBERS:
            if clean:
                note.leave(self.owners[m], 5)
            self.owners[m].journal.close()
            self.owners[m].release_guard()  # its process has ended
            self.owners[m] = Owner(self, m)

    def reopen(self, by="PERSON"):
        try:
            rearm.run(self.c, by)
            return "OPENED"
        except (Refused, OSError) as exc:
            return str(exc)

    def all_open(self):
        return self.c.front.opened and all(o.front.opened and not o.fenced and not o.journal.recovered for o in self.owners.values())

    def due(self):
        """The daily trigger comes; what it hears, and the backup is waited for."""
        try:
            due = self.c.observer.call("/status", {"kind": "monitor_status"})["monitoring"]["expected_due"]
            answer = self.c.catalog_status("/submit", {"kind": "scheduled_backup", "due": due})
        except (Refused, OSError) as exc:
            return str(exc)
        if answer["accepted"]:
            self.c.scheduled_worker.join()
        return "ACCEPTED" if answer["accepted"] else "NOT_ACCEPTED"

    def files(self, name):
        return sorted(str(p.relative_to(self.base)) for p in self.base.rglob(name))


class InAWorld(unittest.TestCase):
    def setUp(self):
        for thing, name, value in ((os, "fsync", lambda fd: None), (owner, "Client", client), (coordinator, "Front", Front), (b2_catalog.Catalog, "publish", publish_catalog), (original_repair, "require_quiescent", lambda: None), (original_repair, "require_fresh_namespace", lambda: None), (owner_rearm, "require_quiescent", lambda: None), (rearm, "time", NS(time=time.time, monotonic=time.monotonic, sleep=lambda s: time.sleep(s / 50))), (owner_rearm, "require_fresh_namespace", lambda: None),
                                   (owner_rearm, "permission", lambda o, i: rearm.permit(o.world.c, {"kind": "idle-rearm-permit", "member": o.member, "boot": o.boot, "identity": i}))):
            self.enterContext(patch.object(thing, name, value))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.shift, clock = 0, NS(time=lambda: time.time() + self.shift, monotonic=time.monotonic, sleep=time.sleep)
        for module in ("observer_control", "scheduled_trigger", "could_book"):
            self.enterContext(patch(module + ".time", clock))

    def on(self, due):
        """It is that due now, for the trigger and the observer, and the days go on from there."""
        self.shift = max(self.shift, due + 1 - time.time())  # never back
        return contextlib.nullcontext()

    def world(self, **more):
        w = World(self.enterContext(tempfile.TemporaryDirectory()), **more)
        self.addCleanup(lambda: (w.end(), w.observer.close(), [o.journal.close() for o in w.owners.values()]))
        self.assertTrue(w.c.front.opened)
        return w
