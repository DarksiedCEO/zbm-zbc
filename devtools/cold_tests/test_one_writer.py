"""Red team 31, Blackout 2 and 5, as classes: one function writes every control file (leftover.publish), and what a writer keeps in memory is what is on the disk, whatever fails."""
import ast
import contextlib
import copy
import errno
import hashlib
import io
import json
import os
import re
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import coordinator
import coordinator_rearm as rearm
import five_owners
import given_up
import incident_archive
import leftover
import owner
import owner_state
import owner_wire
import repair_cli
import self_open
import test_a_person_is_told as told
import test_every_shut_state as walk
import under_way
from five_owners import TOKEN
from test_a_person_is_told import DAY
from owner_wire import LOST, MEMBERS, Client, NoAnswer, Refused, canonical, decode

COLD = Path(leftover.__file__).parent
# Who else may replace or create a file, and why. Everything else is a control file and goes through publish().
OTHERS = {
    "leftover.py": "publish itself, the folder of the leftovers, the mark",
    "could_book.py": "the trial whether anything can be written at all; it is removed at once and never read",
    "child_log.py": "the text of an application: losing it is allowed, stopping for it is not",
    "gate3_guardrails.py": "the repository server that restic writes the sealed copy to",
    "gate3_restic.py": "the plain copy that is sealed, into a new empty folder, and thrown away",
    "member_restore.py": "a restore into a fresh volume: every file once, into an empty folder",
    "remote_restore.py": "a restore into a fresh volume: every file once, into an empty folder",
    "recovery_service.py": "moves the files of a try that broke off into a folder of their own",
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
        with self.on(due):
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

    def test_too_often_is_judged_on_what_is_true_under_the_lock(self):
        w = self.begin()
        w.deploy("seo", clean=True)
        look = self_open.SelfOpen(w.c)
        look.look()
        look.path.write_bytes(owner_wire.canonical({"schema": 2, "opened": [int(time.time())] * 3, "shut": None, "counted": 0, "days": []}))
        real = self_open.observer_binding

        def a_person_is_faster(c, by):
            self.assertEqual(w.reopen(), "OPENED")
            return real(c, by)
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
        self.assertEqual((v["number"], v["last"]["number"], len(seen)), (v["number"], v["number"], 1))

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


def to(port, key=TOKEN, seconds=3):
    """The real client; the port of a test may lie above those that it takes."""
    c = Client("ledger", "127.0.0.1", 27002, key, seconds)
    c.port = port
    return c


class WhatIsANo(unittest.TestCase):
    """R35-SPL-1. Only the authenticated refusal of the other side is a no. Every other end of a call is one kind, with its cause for the log."""

    def other_side(self, behave, key=TOKEN):
        """A real port: behave(connection) writes whatever it likes after the order was read."""
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(4)
        self.addCleanup(s.close)

        def serve():
            with contextlib.suppress(OSError):
                c, _ = s.accept()
                with c:
                    head = b""
                    while not head.endswith(b"\r\n\r\n{}"):
                        head += c.recv(4096)
                    nonce = re.search(rb"X-Nonce: (\w+)", head)[1].decode()
                    behave(c, nonce)
        threading.Thread(target=serve, daemon=True).start()
        return s.getsockname()[1]

    @staticmethod
    def answer(c, nonce, value, status=200, key=TOKEN, cut=None, length=None, slowly=0, raw=None):
        out = canonical(value) if raw is None else raw
        c.sendall(b"HTTP/1.1 %d X\r\nContent-Length: %d\r\nX-MAC: %s\r\n\r\n" % (status, len(out) if length is None else length, owner_wire.mac(key, "response:/status", nonce, out).encode()))
        c.sendall(out[:5])
        time.sleep(slowly)
        c.sendall(out[5:cut])

    def test_every_end_of_a_call(self):
        a = self.answer
        good = {"phase": "OPEN", "and": "more"}
        ends = {
            "a good one": (lambda c, n: a(c, n, good), None, None),
            "a no": (lambda c, n: a(c, n, {"error": "owner active"}, 409), "owner active", None),
            "late": (lambda c, n: a(c, n, good, slowly=.7), LOST, ("response deadline", "TimeoutError")),
            "never": (lambda c, n: time.sleep(.7), LOST, ("TimeoutError",)),
            "short": (lambda c, n: a(c, n, good, cut=9), LOST, ("short response",)),
            "closed": (lambda c, n: None, LOST, ("RemoteDisconnected", "ConnectionResetError")),
            "no length": (lambda c, n: c.sendall(b"HTTP/1.1 200 X\r\n\r\n"), LOST, ("response framing",)),
            "too large": (lambda c, n: a(c, n, good, length=owner_wire.MAX_RESPONSE + 1), LOST, ("response size",)),
            "another key": (lambda c, n: a(c, n, good, key="d" * 64), LOST, ("response authentication",)),
            "a no with another key": (lambda c, n: a(c, n, {"error": "owner active"}, 409, key="d" * 64), LOST, ("response authentication",)),
            "no JSON": (lambda c, n: a(c, n, None, raw=b"{nonsense"), LOST, ("invalid JSON",)),
            "a list": (lambda c, n: a(c, n, None, raw=b"[1,2,3]"), LOST, ("response schema",)),
            "no HTTP": (lambda c, n: c.sendall(b"what?\r\n"), LOST, ("BadStatusLine",)),
            "it does not know": (lambda c, n: a(c, n, {"error": "OSError", "unsure": True}, 409), LOST, ("there: OSError",)),
        }
        for name, (behave, text, causes) in ends.items():
            with self.subTest(name):
                client = to(self.other_side(behave), seconds=.4)
                if text is None:
                    self.assertEqual(client.call("/status", {}), good)
                    continue
                with self.assertRaises(Refused) as e:
                    client.call("/status", {})
                self.assertEqual((str(e.exception), isinstance(e.exception, NoAnswer)), (text, causes is not None))
                if causes:
                    self.assertIn(e.exception.cause, causes)
        nobody = socket.socket()
        nobody.bind(("127.0.0.1", 0))
        port = nobody.getsockname()[1]
        nobody.close()
        with self.assertRaises(NoAnswer) as e:
            to(port).call("/status", {})
        self.assertEqual(e.exception.cause, "ConnectionRefusedError")
        for path, body in (("/other", {}), ("/status", {"x": "y" * 5000})):  # never sent: a plain refusal
            with self.assertRaises(Refused) as e:
                to(port).call(path, body)
            self.assertNotIsInstance(e.exception, NoAnswer)

    def test_what_the_other_side_says_itself(self):
        """The real server: what is a clear no there, and what it does not know."""
        def dispatch(path, body):
            if body["do"] == "refuse":
                raise Refused("owner active")
            if body["do"] == "break":
                raise OSError(5, "disk")
            if body["do"] == "ask":
                raise NoAnswer("response deadline")
            return {"text": "x" * 40000} if body["do"] == "much" else {"well": True}
        server = owner_wire.Server(("127.0.0.1", 0), TOKEN, dispatch)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        client = to(server.server_port)
        self.assertEqual(client.call("/status", {"do": "it"}), {"well": True})
        for do, cause in (("refuse", None), ("break", "there: OSError"), ("ask", "there: control outcome unavailable"), ("much", "there: response envelope")):
            with self.subTest(do), self.assertRaises(Refused) as e:
                client.call("/status", {"do": do})
            self.assertEqual(getattr(e.exception, "cause", None), cause)
        for wrong in ("d" * 64,):
            with self.assertRaises(NoAnswer) as e:
                to(server.server_port, wrong).call("/status", {"do": "it"})
            self.assertEqual(e.exception.cause, "response authentication")
        for body, wait, said in ((b"{", True, b"request deadline"), (b"{", False, b"short request")):  # the order did not arrive whole
            with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as c:
                c.sendall(b"POST /status HTTP/1.1\r\nContent-Length: 9\r\nX-Nonce: %s\r\nX-MAC: x\r\n\r\n%s" % (b"a" * 32, body))
                if not wait:
                    c.shutdown(socket.SHUT_WR)
                got = b""
                while part := c.recv(4096):
                    got += part
            if b"timed out" not in got:
                self.assertIn(b'"unsure":true', got, got)
                self.assertTrue(said in got or b"TimeoutError" in got, got)


KINDS = {"no answer": lambda: NoAnswer("response deadline"), "it broke there": lambda: NoAnswer("there: OSError"), "a no": lambda: Refused("owner active"), "a text nobody knows": lambda: Refused("something new")}


class EveryCaller(told.Sitting):
    """The kind of an answer x who asked -> what happens. An order is repeated only as the very same one."""

    def fails(self, client, wanted, kind, times=1):
        """The first answers to these calls are of that kind; the order did arrive in half of the cases."""
        real, given = client.call, []

        def call(path, body):
            if wanted(path, body) and len(given) < times:
                given.append((path, canonical(body)))
                if len(given) % 2 == self.arrives:
                    with contextlib.suppress(Refused):
                        real(path, body)
                raise KINDS[kind]()
            return real(path, body)
        client.call = call
        return given

    def test_a_reopening(self):
        """Each stage, each kind. Without a clear no all five open; with one before the publications nobody is fenced, and the word is that of the service."""
        quick = NS(time=time.time, monotonic=lambda: time.monotonic() * 50, sleep=lambda s: time.sleep(s / 50))
        for stage in ("close", "lock", "bind", "start", "verify", "publish"):
            for kind in KINDS:
                for self.arrives in (0, 1):
                    with self.subTest(stage, kind=kind, arrives=self.arrives):
                        w = self.begin()
                        w.deploy("legal")
                        legal = w.c.clients["legal"]
                        given = self.fails(legal, lambda p, b: p == "/rearm" and b["action"] == stage, kind)
                        with patch("coordinator_rearm.time", quick):
                            said = w.reopen()
                        self.assertEqual(len(given), 1)
                        if kind in ("no answer", "it broke there"):
                            self.assertEqual((said, w.all_open()), ("OPENED", True))
                            continue
                        self.assertFalse(w.all_open())
                        self.look.look()
                        self.assertEqual([m for m, o in w.owners.items() if o.fenced], list(MEMBERS) if stage == "publish" else [])
                        if kind == "a no":
                            self.assertNotIn("UNCLASSIFIED", w.c.last_word + str(rearm.before(w.c)["broke"]))

    def test_a_reopening_in_which_one_service_never_answers_an_order(self):
        """Every order is lost on its way back: it goes on by the state. Repeated orders are the very same."""
        quick = NS(time=time.time, monotonic=lambda: time.monotonic() * 50, sleep=lambda s: time.sleep(s / 50))
        self.arrives = 1
        w = self.begin()
        w.deploy("legal")
        given = self.fails(w.c.clients["legal"], lambda p, b: p == "/rearm", "no answer", 10 ** 6)
        with patch("coordinator_rearm.time", quick):
            self.assertEqual((w.reopen(), w.all_open()), ("OPENED", True))
        orders = [json.loads(b) for _, b in given]
        self.assertEqual({o["action"] for o in orders}, {"close", "lock", "bind", "start", "verify", "publish"})
        self.assertEqual(len({o["identity"] for o in orders}), 1)

    def test_a_backup(self):
        """Every order and every question to one service, each kind once. It is whole, or it is told; never five shut without a word that names the cause."""
        self.arrives = 1
        for kind in ("no answer", "it broke there"):
            for action in ("close", "stop", "seal", "restart", "verify", "publish", "upload", "verify_remote", "cleanup", "retire", "metadata-retire", None, "capacity"):
                with self.subTest(action, kind=kind):
                    w = self.begin(due_in=0)
                    self.fails(w.c.clients["finance"], lambda p, b: p == "/status" and not b.get("inspect") and w.c.doc["phase"] != "OPEN" if action is None else b.get("inspect") == action or p == "/submit" and b.get("action") == action, kind)
                    self.assertEqual(w.due(), "ACCEPTED")
                    self.now += 60
                    self.look.look()
                    self.assertEqual((self.look.look(), w.all_open(), bool(w.c.doc["last_success"])), ("FINE", True, True))

    def test_a_person(self):
        """What a person types: an answer that is lost is asked for, a no is printed as it is, and nothing is begun twice."""
        for arrives in (0, 1):
            self.arrives = arrives
            for word in ("reopen", "end-backup"):
                for kind in KINDS:
                    with self.subTest(word, kind=kind, arrives=arrives):
                        w = self.begin(due_in=0)
                        if word == "end-backup":
                            w.b2 = None
                            w.due()
                        client = NS(call=lambda path, body: five_owners.wire(w.c.catalog_status, path, body))
                        given = self.fails(client, lambda p, b: p == "/repair", kind)
                        out, before = io.StringIO(), rearm.number(w.c)
                        try:
                            with contextlib.redirect_stdout(out):
                                said = repair_cli.operator_command(client, word, *([w.c.doc["run"]] if word == "end-backup" else []))
                        except Refused as exc:
                            said = exc
                        self.assertEqual(len(given), 1)
                        if kind in ("a no", "a text nobody knows"):
                            self.assertEqual(str(said), str(KINDS[kind]()))
                        elif arrives:
                            self.assertIsInstance(said, dict)
                            self.assertTrue(w.all_open())
                        else:  # it never came: said so, nothing begun, and the same command works
                            self.assertIsInstance(said, Refused)
                            self.assertEqual(rearm.number(w.c), before)

    def test_every_question_of_a_person_is_asked_again(self):
        for word, path in (("reopen", "/repair-status"), ("inspect", "/repair-status"), ("end-backup", "/repair-status")):
            for kind in ("no answer", "it broke there"):
                self.arrives = 0
                w = self.begin(due_in=0)
                if word == "end-backup":
                    w.b2 = None
                    w.due()
                client = NS(call=lambda p, b: five_owners.wire(w.c.catalog_status, p, b))
                given = self.fails(client, lambda p, b: p == path, kind, 3)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertIsInstance(repair_cli.operator_command(client, word, *([w.c.doc["run"]] if word == "end-backup" else [])), dict)
                self.assertEqual(len(given), 3)

    def test_again(self):
        for kind, times, good in (("no answer", 3, True), ("it broke there", 3, True), ("a no", 1, False), ("no answer", 10 ** 6, False)):
            left, clock = [times], [0.0]

            def ask():
                if left[0]:
                    left[0] -= 1
                    raise KINDS[kind]()
                return "yes"
            with patch.object(owner_wire, "time", NS(monotonic=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))):
                if good:
                    self.assertEqual(owner_wire.again(ask), "yes")
                else:
                    with self.assertRaises(Refused) as e:
                        owner_wire.again(ask)
                    self.assertEqual((str(e.exception), clock[0] > 29), (str(KINDS[kind]()), kind == "no answer"))

    def test_the_cause_is_in_the_log(self):
        """A wrong key must not look like a service that is only away."""
        w = self.begin()
        w.c.clients["finance"] = NS(call=lambda p, b: (_ for _ in ()).throw(NoAnswer("response authentication")))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.look.look()
        line = json.loads(out.getvalue().splitlines()[-1].split(" ", 1)[1])
        self.assertEqual((line["reason"], line["member"], line["cause"]), ("WAITS_FOR_AN_OWNER", "finance", "response authentication"))

    def test_a_due_beside_a_reopening_leaves_its_name_alone(self):
        """R35-SPL-3."""
        w = self.begin(due_in=0)
        w.c.normal_active, w.c.about = True, "legal"
        self.assertEqual((w.due(), w.c.about), ("coordinator busy", "legal"))


QUICK = NS(time=time.time, monotonic=lambda: time.monotonic() * 20, sleep=lambda s: time.sleep(s / 20))
STEPS = ("close", "stop", "seal", "restart", "verify", "publish", "upload", "verify_remote", "cleanup", "retire")


class AnOrderThatIsLost(told.Sitting):
    """Round 7, 12. One lost packet at night never leaves the business shut: the very same order is given again, and the owner takes it once."""

    def loses(self, w, how, *actions, member="finance"):
        """The first order for each of these steps meets that fate. -> every order that was sent, and what was done."""
        o, real, sent, done, first = w.owners[member], w.c.clients[member].call, [], [], {}
        effect = o.effect
        o.effect = lambda action, run: (done.append(action), effect(action, run))[1]
        self.late = []

        def deliver(body):
            try:
                return real("/submit", body)
            except Refused as exc:
                return str(exc)

        def call(path, body):
            action = body.get("action")
            if path != "/submit" or action not in actions:
                return real(path, body)
            sent.append(canonical(body))
            if action not in first:
                first[action] = body
                if how == "the answer":
                    real(path, body)
                raise NoAnswer("TimeoutError")
            if how == "late" and sent.count(canonical(body)) == 2:
                out = real(path, body)
                self.late.append(deliver(first[action]))
                return out
            if how == "both at once" and sent.count(canonical(body)) == 2:
                both = [threading.Thread(target=lambda: self.late.append(deliver(body))) for _ in range(2)]
                [t.start() for t in both]
                [t.join() for t in both]
                raise NoAnswer("TimeoutError")
            return real(path, body)
        w.c.clients[member].call = call
        self.first = first
        return sent, done

    def test_every_step_of_a_backup(self):
        for how in ("before it came", "the answer", "late", "both at once"):
            for actions, member in (*(((a,), "finance") for a in STEPS), *((STEPS, m) for m in MEMBERS)):
                with self.subTest(how, actions=actions, member=member), patch.object(coordinator, "time", QUICK):
                    w = self.begin(due_in=0)
                    sent, done = self.loses(w, how, *actions, member=member)
                    self.assertEqual(w.due(), "ACCEPTED")
                    self.assertEqual((self.look.look(), w.all_open(), bool(w.c.doc["last_success"])), ("FINE", True, True))
                    self.assertEqual(sorted(done), sorted(STEPS))
                    self.assertEqual(len(set(sent)), len(actions))
                    self.assertEqual(len(sent), len(actions) * (1 if how == "the answer" else 2))
                    if how in ("late", "both at once"):
                        self.assertEqual({type(x) for x in self.late}, {dict})  # it knows the order, and says how far it is
                    for body in self.first.values():  # and once more when the run is over
                        with self.assertRaises(Refused):
                            w.owners[member].call("/submit", dict(body, operation=body["operation"][:-1] + "2"))
                        with contextlib.suppress(Refused):  # or it says that it is done
                            w.owners[member].call("/submit", body)
                    self.assertEqual(sorted(done), sorted(STEPS))
                    self.now += 60
                    self.look.look()
                    self.assertEqual(self.look.look(), "FINE")

    def test_the_first_start(self):
        for how in ("before it came", "the answer", "late", "both at once"):
            with self.subTest(how), patch.object(coordinator, "time", QUICK), patch.object(owner_wire, "time", QUICK):
                w = self.begin()
                for o in w.owners.values():
                    o.journal.close()
                w.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
                w.owners = {m: five_owners.Owner(w, m) for m in five_owners.MEMBERS}
                w.end()
                w.c = c = coordinator.Coordinator(w.base / "coordinator", TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
                c.clients = {m: NS(call=lambda p, b, m=m: five_owners.wire(w.owners[m].call, p, b)) for m in five_owners.MEMBERS}
                sent, done = self.loses(w, how, "start", "verify", "publish")
                real, binds = c.clients["legal"].call, []

                def call(path, body):
                    if path == "/relay-bind":
                        binds.append(1)
                        if len(binds) < 3:
                            if len(binds) == 2:
                                real(path, body)
                            raise NoAnswer("TimeoutError")
                    return real(path, body)
                c.clients["legal"].call = call
                c.start()
                self.assertEqual((w.all_open(), done, len(set(sent)), len(binds)), (True, ["start", "verify", "publish"], 3, 3))

    def test_a_step_that_began_late_has_its_whole_time(self):
        """Three orders are lost, and then the stop takes 45 of its 50 s."""
        w = self.begin(due_in=0)
        o, real, given = w.owners["finance"], w.c.clients["finance"].call, []
        effect = o.effect
        o.submit = lambda body: o.dispatch("/submit", body)
        o.effect = lambda action, run: (QUICK.sleep(45) if action == "stop" else None, effect(action, run))[1]

        def call(path, body):
            if path == "/submit" and body["action"] == "stop":
                given.append(1)
                if len(given) < 4:
                    raise NoAnswer("TimeoutError")
            return real(path, body)
        w.c.clients["finance"].call = call
        with patch.object(coordinator, "time", QUICK):
            w.due()
        self.assertEqual((len(given), w.all_open(), bool(w.c.doc["last_success"])), (4, True, True))

    def shut(self, action="restart"):
        """No order for this step ever comes: the step ends after five minutes, as with every silence, and what the business is left in."""
        w = self.begin(due_in=0)
        real = w.c.clients["finance"].call

        def call(path, body):
            if path == "/submit" and body["action"] == action:
                self.lost = body
                raise NoAnswer("TimeoutError")
            return real(path, body)
        w.c.clients["finance"].call = call
        with patch.object(coordinator, "time", QUICK):
            began = QUICK.monotonic()
            w.due()
            self.assertTrue(300 < QUICK.monotonic() - began < 360)
        w.c.clients["finance"].call = real
        return w

    def test_a_late_order_of_a_step_that_was_given_up_begins_nothing(self):
        w = self.shut()
        self.assertIn("OPERATION_COMPLETION_UNKNOWN", w.c.last_word)
        o, run = w.owners["finance"], w.c.doc["run"]

        def nothing():
            before = copy.deepcopy(o.journal.doc)
            with self.assertRaises(Refused):
                o.call("/submit", self.lost)
            self.assertEqual(o.journal.doc, before)
        nothing()
        self.assertEqual(self.command(w, "end-backup", run), "DONE")
        nothing()
        self.assertEqual(self.command(w), "OPENED")
        nothing()
        self.assertTrue(w.all_open())

    def test_a_no_ends_the_step_at_once_with_its_word(self):
        for said, word, times in (("owner is leaving", "OWNER_IS_LEAVING", 1), ("operation pending or exhausted", "OPERATION_PENDING_OR_EXHAUSTED", 1), (owner_wire.ACTIVE, None, 2)):
            for action in ("stop", "verify", "upload"):
                with self.subTest(said, action=action), patch.object(coordinator, "time", QUICK):
                    w = self.begin(due_in=0)
                    real, given = w.c.clients["finance"].call, []

                    def call(path, body):
                        if path == "/submit" and body["action"] == action:
                            given.append(canonical(body))
                            if len(given) == 1:
                                raise Refused(said)
                        return real(path, body)
                    w.c.clients["finance"].call = call
                    began = QUICK.monotonic()
                    w.due()
                    self.assertEqual((len(given), len(set(given))), (times, 1))
                    if word:
                        self.assertIn(word, w.c.last_word)
                        self.assertLess(QUICK.monotonic() - began, 45)
                    self.assertEqual(w.all_open(), word is None or action == "upload")

    def test_the_coordinator_gives_leave_only_for_what_it_waits_for(self):
        w = self.begin()
        body = {"member": "seo", "boot": "b", "run": five_owners.RUN, "action": "stop", "operation": five_owners.RUN + ":seo:stop:1"}
        ask = lambda order: w.c.catalog_status("/status", {"kind": "order-permit", "order": order})  # noqa: E731
        for waits, order in ((None, body), (None, None), (body, dict(body, action="seal")), (body, dict(body, boot="c"))):
            w.c.waits_for = waits
            if order is not None:
                with self.assertRaisesRegex(Refused, "nobody waits"):
                    ask(order)
        self.assertEqual(ask(dict(body)), {"waits": True})
        w.c.waits_for = None

    def test_the_question_of_the_owner_is_lost(self):
        """It asks the coordinator whether the order counts: without an answer nothing is begun, and the order comes again."""
        w = self.begin(due_in=0)
        real, lost = w.c.catalog_status, []

        def ask(path, body):
            if body.get("kind") == "order-permit" and body["order"]["action"] not in lost:
                lost.append(body["order"]["action"])
                raise NoAnswer("TimeoutError")
            return real(path, body)
        w.c.catalog_status = ask
        with patch.object(coordinator, "time", QUICK):
            w.due()
        self.assertEqual((sorted(lost), w.all_open(), bool(w.c.doc["last_success"])), (sorted(STEPS), True, True))

    def test_what_is_told_to_the_observer(self):
        """A lost "started" cost the backup of that day."""
        for action in ("started", "complete"):
            for arrives in (True, False):
                with self.subTest(action, arrives=arrives):
                    w = self.begin(due_in=0)
                    self.arrives = int(not arrives)
                    self.fails(w.c.observer, lambda p, b: b.get("action") == action, "no answer")
                    self.assertEqual((w.due(), w.c.doc["phase"], bool(w.c.doc["last_success"])), ("ACCEPTED", "OPEN", True))
                    self.assertEqual(w.observer.schedule.current()["phase"], "COMPLETE")

    fails = EveryCaller.fails


class InTheMiddleOfARelease(told.Sitting):
    """Round 8, 1. Six programs are deployed one after the other. As long as two of them talk differently, nobody is shut for a backup or a reopening."""

    def old_service(self, w, m, talk=None):
        """The program of that service is another one: it answers in its own way, and takes no question that a newer one brings."""
        real = w.owners[m].call

        def call(path, body):
            if path == "/rearm-check":
                raise Refused("rearm context")
            out = dict(real(path, dict(body, talk=owner_wire.TALK) if body.get("inspect") == "capacity" else body))
            out.pop("talk", None)
            return out if talk is None else dict(out, talk=talk)
        w.owners[m].call = call

    def old_coordinator(self, w, talk=None):
        """It looks at no number, and says none or its own."""
        for name, blind in (("could_book.others", lambda s: []), ("coordinator_rearm.others", lambda s: []), ("self_open.others", lambda s: []), ("coordinator.same", lambda v: None)):
            self.enterContext(patch(name, blind))
        for client in w.c.clients.values():
            def call(path, body, real=client.call):
                body = {k: v for k, v in body.items() if k != "talk"}
                return real(path, body if talk is None else dict(body, talk=talk))
            client.call = call

    def test_a_new_coordinator_and_old_services(self):
        for talk in (None, owner_wire.TALK - 1, owner_wire.TALK + 1, "1", True):
            for names in (("legal",), MEMBERS):
                with self.subTest(talk, names=names):
                    w = self.begin(due_in=0)
                    for m in names:
                        self.old_service(w, m, talk)
                    self.assertTrue(w.coordinate())  # its own deployment shuts nobody
                    self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
                    self.assertEqual((w.due(), w.all_open(), w.c.doc.get("schedule")), ("no backup can begin now", True, None))
                    self.assertEqual(self.look.look(), "NO_BACKUP_CAN_BEGIN_PROGRAMS_OF_DIFFERENT_VERSIONS")
                    self.assertEqual(self.look.about, ",".join(m for m in MEMBERS if m in names))
                    self.assertEqual((w.reopen(), w.all_open()), (owner_wire.DIFFERENT, True))
                    self.assertEqual(self.command(w), "PROGRAMS_OF_DIFFERENT_VERSIONS")
                    self.assertTrue(w.all_open())

    def test_a_service_that_is_another_one_since_the_booking(self):
        """The look before the shutting asks it once more, on both sides."""
        w = self.begin(due_in=0)
        real, seen = w.c.clients["seo"].call, []

        def call(path, body):
            out = real(path, body)
            if body.get("inspect") == "capacity":
                seen.append(body["talk"])
                out.pop("talk")
            return out
        w.c.clients["seo"].call = call
        self.assertEqual((w.due(), w.all_open(), seen), ("ACCEPTED", True, [owner_wire.TALK]))
        self.assertEqual((w.c.last_word, w.c.last_about), ("BACKUP_REFUSED_PROGRAMS_OF_DIFFERENT_VERSIONS", "seo"))

    def test_an_old_coordinator_and_new_services(self):
        for talk in (None, owner_wire.TALK - 1, owner_wire.TALK + 1):
            with self.subTest(talk):
                w = self.begin(due_in=0)
                self.old_coordinator(w, talk)
                self.assertEqual((w.due(), w.all_open(), w.c.doc["phase"]), ("ACCEPTED", True, "OPEN"))
                self.assertEqual(w.c.last_word, "BACKUP_REFUSED_PROGRAMS_OF_DIFFERENT_VERSIONS")
                self.assertEqual((w.reopen(), w.all_open()), (owner_wire.DIFFERENT, True))
                w.deploy("legal", clean=True)  # and by itself: the other four stay open
                for _ in range(3):
                    self.look.look()
                    if w.c.repair_worker:
                        w.c.repair_worker.join()
                self.assertEqual([m for m, o in w.owners.items() if not o.front.opened], ["legal"])

    def test_a_whole_release(self):
        """The coordinator first, then one service after the other; a due comes in between. Told after 15 minutes, and the last deployment ends it with one reopening."""
        w = self.begin(due_in=1800)
        for m in MEMBERS:
            self.old_service(w, m, owner_wire.TALK - 1)
        self.assertTrue(w.coordinate())
        self.look = self_open.SelfOpen(w.c, now=lambda: self.now)
        self.go(600)
        self.assertEqual(self.mails, [])
        self.go(900)
        self.assertEqual(len(self.taken("NO_BACKUP_POSSIBLE", "PROGRAMS_OF_DIFFERENT_VERSIONS", "deploy ledger and finance and legal and compliance and seo again, of the same commit")), 1)
        for n, m in enumerate(MEMBERS):
            w.deploy(m, clean=True)  # Owner is new: it talks as the coordinator does
            if n < 4:
                self.assertEqual({self.look.look() for _ in range(3)}, {"WAITS_PROGRAMS_OF_DIFFERENT_VERSIONS"})
                self.assertEqual([o.front.opened for o in w.owners.values()], [k > n for k in range(5)])
                if n == 2:
                    self.go(1200, trigger=True)
                    self.assertEqual(len(w.b2), 0)
                    self.assertEqual(len(self.taken("NOT_SETTLED", "PROGRAMS_OF_DIFFERENT_VERSIONS", "deploy compliance and seo again, of the same commit")), 1)
        said = []
        for _ in range(4):
            said.append(self.look.look())
            if w.c.repair_worker:
                w.c.repair_worker.join()
        self.assertEqual((said.count("REOPENS"), self.look.look(), w.all_open()), (1, "FINE", True))
        self.assertFalse(self.taken("LOCKED"))
        self.go(DAY, trigger=True)
        self.assertEqual((len(w.b2), w.all_open()), (5, True))

    def test_a_service_in_doubt_is_told_at_once_all_the_same(self):
        w = self.begin()
        self.old_service(w, "legal")
        w.deploy("seo")
        w.owners["seo"].fenced = True
        self.assertEqual((self.look.look(), self.look.doubt()), ("STAYS_SHUT_OWNER_FENCED_DEPLOY_IT_AGAIN_FIRST", ["seo"]))

    def test_the_older_side_is_the_one_to_deploy(self):
        w = self.begin()
        self.old_service(w, "legal", owner_wire.TALK + 1)
        self.look.look()
        self.assertIn("deploy coordinator and ledger and finance and compliance and seo again", w.observer.schedule.meta("state")["command"])

    def test_a_first_start_and_a_recovery_begin_nothing(self):
        c = coordinator.Coordinator.__new__(coordinator.Coordinator)
        c.doc, c.about, given = {"boots": {}}, None, []
        c.status = lambda m, **k: {"phase": "CLOSED", "run": None, "child_pid": None, "boot": "b"}
        c.update = lambda **k: given.append(k)
        with self.assertRaisesRegex(Refused, owner_wire.DIFFERENT):
            c.discover()
        import recovery_controller
        import test_recovery_boot
        locator = test_recovery_boot.Tests().fixture()[2]
        value = {"schema": "fixed-b2-data-restore-v1", "password": "p", "credentials": {}, "selection": {"locator": locator, "cutoff_utc": "2026-11-03T00:00:00Z"}}
        old = NS(call=lambda path, body: given.append(1) if path == "/submit" else {"member": body["member"], "boot": "a" * 32, "phase": "RESTORE_WAIT"})
        with self.assertRaisesRegex(Refused, owner_wire.DIFFERENT):
            recovery_controller.restore_group(value, TOKEN, client_factory=lambda m: old)
        self.assertEqual(given, [])


class BeforeAnybodyIsShut(told.Sitting):
    """Round 8, 7 and 8: what is waited for before a backup ends in time whoever is silent, and the way back to the coordinator is tried."""

    def waits(self, w, spoil):
        """A due whose last look before the shutting is spoiled that way. -> how long it was waited, by the clock of the programs."""
        asked = []
        for m in MEMBERS:
            def call(path, body, m=m, real=w.c.clients[m].call):
                if body.get("inspect") != "capacity":
                    return real(path, body)
                asked.append(m)
                spoil(m, len(asked))
                return real(path, body)
            w.c.clients[m].call = call
        with patch.object(coordinator, "time", QUICK):
            began = QUICK.monotonic()
            self.assertEqual(w.due(), "ACCEPTED")
            return QUICK.monotonic() - began

    def test_each_of_the_five_is_silent(self):
        """R36-BLA-2: a good answer of another one set the minute back, for hours."""
        for who in MEMBERS:
            with self.subTest(who):
                w = self.begin(due_in=0)

                def spoil(m, n, who=who):
                    if m == who:
                        raise NoAnswer("TimeoutError")
                self.assertTrue(55 < self.waits(w, spoil) < 100)
                self.assertEqual((w.all_open(), w.c.last_word, w.c.last_about, w.c.doc["phase"]), (True, "BACKUP_REFUSED_CONTROL_OUTCOME_UNAVAILABLE", who, "OPEN"))

    def test_all_of_it_has_one_end(self):
        """Each time somebody else: nobody is shut for a backup that is later than all the waiting together."""
        w = self.begin(due_in=0)

        rounds = [sum(1 + k % 5 for k in range(i + 1)) for i in range(400)]  # the first, then the second, ... of the five

        def spoil(m, n):
            if n in rounds:
                raise NoAnswer("TimeoutError") if n % 2 else Refused("its own scheduled work is under way; try again in a few minutes")
            QUICK.sleep(5)
        self.assertLess(self.waits(w, spoil), under_way.APPLICATION + under_way.ANSWER + 60)
        self.assertEqual((w.all_open(), w.b2, w.c.doc["phase"]), (True, {}, "OPEN"))

    def test_one_after_the_other_each_has_its_minute(self):
        w = self.begin(due_in=0)
        away = {"ledger": 40, "finance": 40, "seo": 40}

        def spoil(m, n):
            if away.get(m, 0) > 0:
                away[m] -= 2
                raise NoAnswer("TimeoutError")
        self.assertGreater(self.waits(w, spoil), 100)
        self.assertEqual((w.all_open(), len(w.b2)), (True, 5))

    def test_the_way_back_to_the_coordinator(self):
        for lasts, good in ((3, True), (10 ** 6, False)):
            with self.subTest(good=good):
                w = self.begin(due_in=0)
                real, lost = w.c.catalog_status, []

                def ask(path, body):
                    if body.get("kind") == "way-back" and len(lost) < lasts:
                        lost.append(1)
                        raise NoAnswer("TimeoutError")
                    return real(path, body)
                w.c.catalog_status = ask
                with patch.object(coordinator, "time", QUICK):
                    w.due()
                self.assertEqual((w.all_open(), bool(w.b2), bool(lost)), (True, good, True))
                if not good:
                    self.assertEqual((w.c.last_word, w.c.last_about), ("BACKUP_REFUSED_THE_SERVICE_DOES_NOT_REACH_THE_COORDINATOR", "ledger"))
                    self.go(1800)
                    self.assertEqual(len(self.taken("THE_SERVICE_DOES_NOT_REACH_THE_COORDINATOR, at ledger")), 1)


class ARecoveryLosesAnAnswer(unittest.TestCase):
    """It is locked after a failure and needs five new volumes: no single lost packet may do that."""

    def lossy(self, call, seen):
        """Each order and each question is lost once before it comes, and once on its way back."""
        def lose(path, body):
            key = path.encode() + canonical(body)
            seen[key] = seen.get(key, 0) + 1
            if seen[key] == 1:
                raise NoAnswer("TimeoutError")
            out = call(path, body)
            if seen[key] == 2:
                raise NoAnswer("TimeoutError")
            return out
        return NS(call=lose)

    def setUp(self):
        self.enterContext(patch.object(owner_wire, "time", QUICK))

    def test_the_profile_and_a_reading(self):
        import recovery_controller
        import test_recovery_owner
        t = test_recovery_owner.Tests()
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "fin_log.jsonl").write_bytes(b"x" * 30000)
            _, real = t.make(d)
            client, profile = self.lossy(real.call, {}), dict(t.profile())
            profile["inventory"] = dict(profile["inventory"], events={"evt_%d" % i: {"n": i} for i in range(200)})
            recovery_controller.bind(client, "finance", "b", profile)
            with self.assertRaisesRegex(Refused, "already bound"):
                real.call("/submit", {"action": "recovery-bind", "member": "finance", "boot": "b", "phase": "begin", "bytes": 10, "sha256": "a" * 64})
            co = NS(clients={"finance": client}, doc={"boots": {"finance": "b"}})
            self.assertEqual(recovery_controller.observation(co, "finance", "finance-log", 0), b"x" * 30000)

    def test_a_late_beginning_takes_nothing_away(self):
        import base64
        import test_recovery_owner
        t = test_recovery_owner.Tests()
        with tempfile.TemporaryDirectory() as d:
            _, real = t.make(d)
            raw, base = canonical(t.profile()), {"action": "recovery-bind", "member": "finance", "boot": "b"}
            begin = {**base, "phase": "begin", "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            parts = [{**base, "phase": "chunk", "offset": n, "chunk": base64.b64encode(raw[n:n + 100]).decode()} for n in range(0, len(raw), 100)]
            for body in (begin, parts[0], begin, *parts, parts[0], begin):
                self.assertEqual(real.call("/submit", body), {"state": "RECEIVING"})
            with self.assertRaises(Refused):  # another one
                real.call("/submit", {**begin, "sha256": "a" * 64})
            self.assertEqual(real.call("/submit", {**base, "phase": "commit"}), {"state": "BOUND"})

    def test_a_signed_event_is_handed_on_once(self):
        import recovery_event
        import test_recovery_event
        t = test_recovery_event.Tests()
        _, v = t.setup_owner()
        done = []
        v.native = lambda raw, signature, eid: done.append(raw) or {"event_id": eid}
        client = self.lossy(lambda path, body: v.apply(body), {})
        self.assertEqual(recovery_event.submit_signed(client, t.binding, t.raw, "t=1,v1=" + "c" * 64)["state"], "DONE")
        self.assertEqual(done, [t.raw])
        v.pending = {"event_id": "evt_two", "deadline": time.monotonic() + 30}
        with self.assertRaises(Refused):  # a late part of the first one
            v.apply(dict(t.binding, action="recovery-event", phase="commit"))
        self.assertEqual(v.pending["event_id"], "evt_two")

    def test_an_outage_in_the_middle_of_the_restore(self):
        import recovery_controller
        import test_recovery_boot
        locator = test_recovery_boot.Tests().fixture()[2]
        value = {"schema": "fixed-b2-data-restore-v1", "password": "p", "credentials": {}, "selection": {"locator": locator, "cutoff_utc": "2026-11-03T00:00:00Z"}}
        for seconds in (10, 40, 90):
            for at in range(1, 5):
                with self.subTest(seconds, at=at), patch.object(recovery_controller, "time", QUICK):
                    seen, away, begun = [], [None], []

                    def call(m, path, body):
                        seen.append(1)
                        if len(seen) == at and away[0] is None:
                            away[0] = QUICK.monotonic() + seconds
                        if away[0] and QUICK.monotonic() < away[0]:
                            raise NoAnswer("TimeoutError")
                        if body["boot"] == "discover":
                            return {"talk": owner_wire.TALK, "member": m, "boot": "a" * 32, "phase": "RESTORE_WAIT"}
                        if path == "/submit" and m not in begun:
                            begun.append(m)
                        return {"state": "DONE", "operation": body["operation"], "receipt": {"schema": "member-restore-v1", "member": m, "set_id": locator["set_id"], "catalog_snapshot": locator["snapshot"], "catalog_sha256": locator["catalog_sha256"], "manifest_sha256": "b" * 64, "application_start": "NOT_PERFORMED"}}
                    result = recovery_controller.restore_group(value, TOKEN, client_factory=lambda m: NS(call=lambda path, body: call(m, path, body)))
                    self.assertEqual((set(result["data"]["members"]), sorted(begun)), (set(MEMBERS), sorted(MEMBERS)))

    def test_a_restore_is_begun_once(self):
        import recovery_owner_boot
        boot = recovery_owner_boot.RestoreBoot.__new__(recovery_owner_boot.RestoreBoot)
        done, stop = [], threading.Event()
        locator = {"x": 1}
        operation = "restore-" + hashlib.sha256(canonical({"member": "seo", "locator": locator})).hexdigest()
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("seo", "control"):
            (root / name).mkdir()
        boot.__dict__.update(lock=threading.RLock(), member="seo", root=root, boot="b", owner=None, record=None, turns=[], worker=None, cfg={"backup_password": "p", "transport_credentials": {"key_id": "k", "key": "s"}}, restore=lambda *a: done.append(a) or stop.wait() or {})
        with patch("packaged_restore.selection"):
            client, body = self.lossy(boot.dispatch, {}), {"action": "recovery-restore", "member": "seo", "boot": "b", "operation": operation, "try": "7" * 32, "locator": locator}
            self.assertEqual(owner_wire.again(lambda: client.call("/submit", body))["state"], "PENDING")
            other = {"x": 2}
            with self.assertRaisesRegex(Refused, "still at work"):
                boot.dispatch("/submit", dict(body, **{"try": "8" * 32}, locator=other, operation="restore-" + hashlib.sha256(canonical({"member": "seo", "locator": other})).hexdigest()))
        stop.set()
        boot.worker.join()
        self.assertEqual(len(done), 1)

    def test_the_owner_that_was_recovered_gives_its_first_run_away_once(self):
        """The real dispatch: the second order finds that it is done."""
        import recovery_bootstrap
        import test_recovery_bootstrap
        t = test_recovery_bootstrap.Bootstrap()
        with tempfile.TemporaryDirectory() as d:
            j = t.journal(Path(d) / "owner.json")
            self.addCleanup(j.close)
            proof = t.permit(j)
            o = NS(mutex=threading.RLock(), member="ledger", boot="boot", leaving=False, fenced=False, phase="VERIFIED_CLOSED", front=NS(opened=False), child=NS(poll=lambda: None), worker=None, repairs=NS(worker=None), journal=j, token=TOKEN)
            body = {"action": "recovery-bootstrap-retire", "member": "ledger", "boot": "boot", "run": test_recovery_bootstrap.OLD, "proof_sha256": recovery_bootstrap.digest(proof)}
            with patch.object(owner, "Client", lambda *a: NS(call=lambda p, b: proof)):
                client = self.lossy(lambda path, body: owner.Owner.dispatch(o, path, body), {})
                self.assertEqual(owner_wire.again(lambda: client.call("/submit", body))["state"], "RECOVERY_BOOTSTRAP_RETAINED")
            self.assertEqual(j.doc["last_recovery"]["proof"], proof)

    def test_an_owner_may_ask_while_a_recovery_runs(self):
        import recovery_service
        s = recovery_service.Service.__new__(recovery_service.Service)
        s.lock, s.worker, s.state, s.co = threading.RLock(), NS(is_alive=lambda: True), "RUNNING", NS(catalog_status=lambda path, body: {"waits": True})
        self.assertEqual(s.dispatch("/status", {"kind": "order-permit", "order": {}}), {"waits": True})
        s.state = "LOCKED"
        with self.assertRaises(Refused):
            s.dispatch("/status", {"kind": "order-permit", "order": {}})


if __name__ == "__main__":
    unittest.main()
