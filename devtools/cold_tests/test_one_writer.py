"""Red team 31, Blackout 2 and 5, as classes: one function writes every control file (leftover.publish), and what a writer keeps in memory is what is on the disk, whatever fails."""
import ast
import errno
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import given_up
import incident_archive
import leftover
import owner
import owner_state
import owner_wire
import repair_cli
import self_open
import test_every_shut_state as walk
from five_owners import TOKEN
from owner_wire import MEMBERS, Refused, decode

COLD = Path(leftover.__file__).parent
# Who else may replace or create a file, and why. Everything else is a control file and goes through publish().
OTHERS = {
    "leftover.py": "publish itself, the folder of the leftovers, the mark",
    "child_log.py": "the text of an application: losing it is allowed, stopping for it is not",
    "gate3_guardrails.py": "the repository server that restic writes the sealed copy to",
    "gate3_restic.py": "the plain copy that is sealed, into a new empty folder, and thrown away",
    "member_restore.py": "a restore into a fresh volume: every file once, into an empty folder",
    "remote_restore.py": "a restore into a fresh volume: every file once, into an empty folder",
    "repaired_retirement.py": "moves a whole folder of records into the archive of its backup",
}


class EveryWriter(unittest.TestCase):
    def test_there_is_only_one(self):
        found = set()
        for path in COLD.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, ast.Call) or not isinstance(node.func, (ast.Attribute, ast.Name)):
                    continue
                name, text = getattr(node.func, "attr", getattr(node.func, "id", "")), ast.unparse(node)
                writes = name in ("write_text", "write_bytes", "rename") or name == "replace" and text.startswith("os.") or name == "open" and (
                    "O_CREAT" in text and not re.search(r"lock|_path\b", text) or re.search(r"""open\(['"][wax]|, ['"][wax]b?\+?['"]""", text) and "lock" not in text)
                if writes:
                    found.add((path.name, text[:120]))
        strange = sorted(f for f in found if f[0] not in OTHERS and "catalog-stage" not in f[1] and "canonical(self.catalog)" not in f[1])
        self.assertEqual(strange, [])
        self.assertEqual({f for f, _ in found} & set(OTHERS), set(OTHERS))  # no entry without a reason any more

    def test_no_program_stumbles_over_a_leftover_of_its_own(self):
        """Nobody asks for a .tmp of a control file any more, except where it means that a copy to B2 was begun."""
        asks = {p.name for p in COLD.glob("*.py") if re.search(r"tmp['\"]?\)?\)?\.(exists|is_symlink)|\.tmp'\)", p.read_text())}
        self.assertLessEqual(asks, {"b2_catalog.py", "b2_adapter.py", "distributed_transfer.py", "catalog_resolution.py", "typed_cleanup_repair.py", "typed_upload_repair.py", "coordinator.py", "owner_state.py", "gate3_guardrails.py", "leftover.py", "incident_archive.py"})


class ALostAnswer(unittest.TestCase):
    def ask(self, answer):
        sent, body = [], {"command": "retry-upload", "run": "cold-" + "1" * 32, "incident_sha256": "2" * 64}

        def call(path, b):
            if path == "/repair":
                sent.append(b)
                raise Refused(answer)
            return {"run": body["run"], "incident_sha256": body["incident_sha256"], "repair": {"request": body, "phase": "RESOLVED"} if sent else None}
        try:
            return repair_cli.operator_command(NS(call=call), "retry-upload")["repair"]["phase"], sent == [body]
        except Refused as exc:
            return str(exc), sent == [body]

    def test_is_asked_for_and_never_sent_twice(self):
        self.assertEqual(self.ask("control outcome unavailable"), ("RESOLVED", True))
        self.assertEqual(self.ask("coordinator busy"), ("coordinator busy", True))  # a refusal is no lost answer


class World(walk.Everything):
    def setUp(self):
        super().setUp()
        quick = NS(time=time.time, monotonic=lambda: time.monotonic() * 50, sleep=lambda s: time.sleep(s / 50))
        for module in ("coordinator", "coordinator_rearm"):  # an answer that never comes is waited for in quick time
            self.enterContext(patch(module + ".time", quick))

    def begin(self):
        w = super().begin()
        w.b2 = {}
        return w

    def day(self, w):
        with w.observer.store() as s:
            due = s.monitoring()["expected_due"]
        with patch("scheduled_trigger.time", NS(time=lambda: due + 1)):
            said = w.due()
        return w.c.doc["phase"] if said == "ACCEPTED" else said

    def same(self, w):
        for o in w.owners.values():
            self.assertEqual(decode(o.journal.path.read_bytes()), o.journal.doc)
        self.assertEqual(decode(w.c.path.read_bytes()), w.c.doc)


for name in [n for n in dir(walk.Everything) if n.startswith("test_")]:
    setattr(World, name, None)


class ASyncThatFails(World):
    """The file is published, the look at its folder fails: at every write of a backup and of a reopening, for an owner and for the coordinator."""

    def breaks(self, work, n, who):
        real, seen, hit = os.replace, [], []

        def replace(a, b, *more, **kw):
            real(a, b, *more, **kw)
            if who in str(b) and leftover.FOLDER not in str(b) and "given-up" not in str(b):
                seen.append(str(b))
                if len(seen) == n:
                    hit.append(Path(b).parent)

        def sync(folder, real=leftover.sync):
            if hit and Path(folder) == hit[0]:
                hit[0] = None
                raise OSError(errno.EMFILE, "Too many open files")
            return real(folder)
        with patch.object(os, "replace", replace), patch.object(leftover, "sync", sync):
            work()
        return bool(hit)

    def test_leaves_memory_and_disk_the_same_and_one_way_out(self):
        for who in ("/legal/control/", "/coordinator/"):
            for what in ("backup", "reopening"):
                for n in range(1, 400, 1 if who.startswith("/legal") else 5):
                    w = self.begin()
                    if what == "reopening":
                        w.deploy("seo")
                    if not self.breaks((lambda w=w: self.day(w)) if what == "backup" else w.reopen, n, who):
                        break
                    self.same(w)
                    self.assertTrue(self.operator(w), (who, what, n))
                    self.same(w)
                    if w.c.repair_worker:
                        w.c.repair_worker.join()
                    self.assertEqual(self.day(w), "OPEN", (who, what, n))
                self.assertGreater(n, 5)

    def test_a_moment_without_a_descriptor_is_nothing(self):
        n = []

        def opens(path, flags, *more, real=os.open, **kw):
            n.append(1)
            if len(n) < 3:
                raise OSError(errno.EMFILE, "Too many open files")
            return real(path, flags, *more, **kw)
        with tempfile.TemporaryDirectory() as d, patch.object(os, "open", opens):
            leftover.sync(d)
        self.assertEqual(len(n), 3)


class AWriteThatFails(World):
    def test_of_any_small_file_and_the_next_days_are_good(self):
        """completion.json.tmp or notification.json.tmp stayed, and no later backup ended well until somebody deployed the coordinator again."""
        for name in ("completion.json.tmp", "notification.json.tmp", "advance.json.tmp", "last-good.json.tmp", "run.tmp"):
            with self.subTest(name):
                w, hit = self.begin(), []

                def fsync(fd, name=name, hit=hit):
                    if not hit and os.readlink("/proc/self/fd/%d" % fd).endswith("/" + name):
                        hit.append(1)
                        raise OSError(errno.ENOSPC, "No space left on device")
                with patch.object(os, "fsync", fsync):
                    self.day(w)
                self.assertEqual(hit, [1])
                self.assertTrue(self.operator(w))
                self.assertEqual([self.day(w) for _ in range(3)], ["OPEN"] * 3)

    def test_a_slot_of_the_incident_archive(self):
        with tempfile.TemporaryDirectory() as d:
            a = incident_archive.Archive(d)
            (a.root / "slot-0.json.tmp").write_text("{")
            a.append({"identity": "x", "phase": "RESOLVED", "evidence": {}})
            self.assertEqual((len(a.scan()), (Path(d) / "leftovers/1-slot-0.json.tmp").read_text()), (1, "{"))

    def test_a_volume_without_a_free_place_for_a_new_file(self):
        def full(*a, **kw):
            raise OSError(errno.ENOSPC, "No space left on device")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "owner-state.tmp").write_text("{")
            with patch.object(Path, "mkdir", lambda self, *a, **kw: None if self.exists() else full()):
                j = owner_state.Journal(root / "owner-state.json", "seo", "1" * 32)
            j.close()
            self.assertEqual((j.leftovers, (root / "owner-state.tmp").exists(), (root / "leftovers").exists()), (1, False, False))
            tmp = root / "run.tmp"
            tmp.write_text("{")
            with patch.object(os, "open", full), patch.object(leftover, "sync", lambda d: None):
                leftover.mark(root, [tmp])
            self.assertEqual((leftover.marked(root), tmp.exists()), (True, False))


class SlowOrEarly(World):
    def test_end_backup_with_owners_that_take_their_time(self):
        """Real servers and clients: each owner answers after 0.7 s, and every answer has to come within 3 s."""
        w = self.begin()
        walk.a_backup_fails_at("restart", "seo")(w)
        w.deploy("seo")
        servers = []

        def serve(dispatch, slow):
            def answer(path, body):
                time.sleep(0.7 if slow and path == "/status" else 0)
                return dispatch(path, body)
            s = owner_wire.Server(("127.0.0.1", 21000 + os.getpid() % 5000 + len(servers)), TOKEN, answer)
            threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
            servers.append(s)
            self.addCleanup(lambda: (s.shutdown(), s.server_close()))
            return s.server_address[1]
        for m in MEMBERS:
            w.c.clients[m] = owner_wire.Client(m, "127.0.0.1", serve(w.owners[m].call, True), TOKEN)
        client = owner_wire.Client("coordinator", "127.0.0.1", serve(w.c.catalog_status, False), TOKEN)
        with patch.object(given_up, "time", time), patch.object(repair_cli, "time", time):
            self.assertTrue(repair_cli.operator_command(client, "end-backup")["nothing_was_done"])
            self.assertIsNone(w.c.doc.get("ended"))
            self.assertEqual(repair_cli.operator_command(client, "end-backup", w.c.doc["run"])["ended"]["run"], w.c.doc["run"])
            self.assertEqual(repair_cli.operator_command(client, "reopen")["phase"], "DONE")

    def test_a_command_before_the_first_look(self):
        w = self.begin()
        w.deploy("seo")
        c = w.c
        c.normal_active = True  # a person's reopen came in just after the control port opened
        done = []
        t = threading.Thread(target=lambda: done.append(c.begin(True)))
        t.start()
        time.sleep(0.5)
        self.assertEqual(done, [])
        c.normal_active = False
        t.join(5)
        self.assertEqual(done, [False])  # it looked, and it stays up

    def test_rearm_idle_asks_whether_a_backup_runs(self):
        w = self.begin()
        with patch.object(w.c, "scheduled_worker", NS(is_alive=lambda: True), create=True), self.assertRaisesRegex(Refused, "coordinator busy"):
            w.c.catalog_status("/repair", {"command": "rearm-idle"})

    def test_too_often_is_judged_on_what_is_true_under_the_lock(self):
        w = self.begin()
        w.deploy("seo", clean=True)
        look = self_open.SelfOpen(w.c)
        look.look()
        look.path.write_bytes(owner_wire.canonical({"schema": 2, "opened": [int(time.time())] * 3, "shut": None, "counted": 0, "days": []}))
        real = self_open.observer_binding

        def a_person_is_faster(c):
            self.assertEqual(w.reopen(), "OPENED")
            return real(c)
        with patch.object(self_open, "observer_binding", a_person_is_faster):
            self.assertEqual((look.look(), w.all_open()), ("SETTLES", True))

    def test_a_status_while_the_record_is_written(self):
        w = self.begin()
        w.deploy("seo")
        self.assertEqual(w.reopen(), "OPENED")
        seen = []

        def one_look(c, real=__import__("coordinator_rearm").before):
            seen.append(1)
            return real(c) if len(seen) == 1 else None
        with patch("coordinator_rearm.before", one_look):
            v = w.c.catalog_status("/repair-status", {"command": "reopen"})
        self.assertEqual((v["number"], v["last"]["number"], len(seen)), (1, 1, 1))

    def test_the_readiness_line_may_come_a_moment_later(self):
        o = object.__new__(owner.Owner)
        o.child, o.child_nonce, o.epoch, o.member = NS(pid=7, poll=lambda: None), "e" * 32, "owner-1", "compliance"
        line = 'PYTHON_NATIVE_READY {"epoch":"owner-1","instance":"%s","integrity_ok":true,"ledger_valid":true,"member":"compliance","pid":7}\n' % ("e" * 32)
        at = time.monotonic() + 0.3
        o.log = NS(proof=lambda: line if time.monotonic() > at else "")
        self.assertTrue(o.current_readiness()["integrity_ok"])
        o.child.poll = lambda: 1
        o.log = NS(proof=lambda: "")
        with self.assertRaises((Refused, ValueError)):
            o.current_readiness()

    def test_what_cannot_be_looked_at_is_not_called_missing(self):
        w = self.begin()
        w.deploy("seo")
        real = os.open

        def opens(path, flags, *more, **kw):
            if str(path).endswith("seo.lock"):
                raise OSError(errno.EMFILE, "Too many open files")
            return real(path, flags, *more, **kw)
        with patch.object(os, "open", opens):
            self.assertEqual((self.command(w), sum(o.front.opened for o in w.owners.values())), ("THE_STORE_COULD_NOT_BE_LOOKED_AT_TRY_AGAIN", 4))
        self.assertEqual(self.command(w), "OPENED")


if __name__ == "__main__":
    unittest.main()
