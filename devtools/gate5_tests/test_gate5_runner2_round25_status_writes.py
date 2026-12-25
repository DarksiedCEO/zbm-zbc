"""Gate 5 sitting runner, round 25 (GATE5-2E): `status` of a healthy run says no word of damage while something else reads or writes the run.

test_status_never_invalid_mid_write (round 4) failed twice under load with INVALID:RECORD_UNREADABLE. Here nothing is left to luck: Points stops the command at every call it
makes to the disk, to the lock and to the key store, and does there what another reader or writer could do. Two settings:
  - threads of one process (what the round 4 test runs): the other one gives its lock back at that very call;
  - processes (what an operator runs): `status` in a process of its own at every point of a writer, and a writer at every point of a `status`.
A run that IS damaged gets the same answer at every one of these points as in quiet."""

import contextlib
import fcntl
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import get_ident
from unittest.mock import patch

import test_gate5_runner2_round4 as r4
from test_gate5_runner2_round4 import sr

CALLS = {"open": os.open, "read": os.read, "write": os.write, "close": os.close, "fstat": os.fstat, "stat": os.stat, "lstat": os.lstat, "link": os.link, "unlink": os.unlink, "listdir": os.listdir, "fsync": os.fsync, "mkdir": os.mkdir}
ITEMS = ("get_key", "get_head", "get_dir", "get_stop", "get_registry", "create_key", "set_head", "create_dir", "set_stop", "set_registry")
CHANGES_NOTHING = {"read", "fstat", "stat", "lstat", "listdir", "fsync", "get_key", "get_head", "get_dir", "get_stop", "get_registry"}  # for another process
HEALTHY = ({"VALID", "BUSY"}, {"VALID", "BUSY"}, {"NOT_SET", "NOT_READ"}, {False})


def answer(st):
    return st["chain"], st.get("registry", "BUSY"), st["stop_latch"], st["stopped"]


def healthy(st):
    return all(a in ok for a, ok in zip(answer(st), HEALTHY, strict=True))


class Points:
    """act(n, name) before the n-th call of this thread to the disk, the lock or the key store. What act calls itself is no point."""

    def __init__(self, ks, act):
        self.ks, self.act, self.thread, self.n, self.inner = ks, act, get_ident(), 0, False

    def step(self, name, real):
        def call(*a, **k):
            if self.inner or get_ident() != self.thread:
                return real(*a, **k)
            n, self.n = self.n, self.n + 1
            self.quietly(self.act, n, name)
            return real(*a, **k)
        return call

    def quietly(self, f, *a):
        self.inner = True
        try:
            f(*a)
        finally:
            self.inner = False

    @contextlib.contextmanager
    def on(self):
        with contextlib.ExitStack() as s:
            s.enter_context(patch.multiple(os, **{n: self.step(n, f) for n, f in CALLS.items()}))
            s.enter_context(patch.object(fcntl, "flock", self.step("flock", fcntl.flock)))
            s.enter_context(patch.multiple(self.ks, **{n: self.step(n, getattr(self.ks, n)) for n in ITEMS}))
            yield self


@contextlib.contextmanager
def another_process():
    """What a process of its own has of the runner's memory: no lock of ours, no deadline of ours. It does not wait for a lock (we hold it and stand still)."""
    with patch.dict(sr._HELD_DIRS, clear=True), patch.dict(sr._BOUND, clear=True), patch.object(sr, "_DEADLINE", [None]), \
            patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0), patch.object(sr, "WRITER_LOCK_WAIT_SECONDS", 0), patch.object(sr, "REGISTRY_LOCK_WAIT_SECONDS", 0):
        yield


def in_a_fork(f):
    """f() in a process of its own, which sees disk, locks and key store exactly as they are now."""
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            with another_process():
                out = json.dumps(f())
        except BaseException as e:  # noqa: BLE001
            out = json.dumps(repr(e))
        os.write(w, out.encode())
        os._exit(0)
    os.close(w)
    with open(r, "rb") as got:
        data = got.read()
    os.waitpid(pid, 0)
    return json.loads(data)


class Base(r4.Base):
    def setUp(self):
        super().setUp()
        self.history("baseline", "decisions")
        self.assertEqual(answer(sr.status(self.run)), ("VALID", "VALID", "NOT_SET", False))


class ThreadsOfOneProcess(Base):
    def at_every_point(self, shared, reuse):
        """status, once for every point: another thread holds the lock of this run too, and gives it back at that point. reuse: the number of its descriptor is given to
        another directory at once, as the kernel does."""
        other = ThreadPoolExecutor(1)
        self.addCleanup(other.shutdown)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir(exist_ok=True)
        at, said = 0, {}
        while True:
            lock, state, decoy = sr.RunLock(self.run, shared=shared), {"held": False}, []

            def enter(lock=lock, state=state):
                other.submit(lock.__enter__).result()
                state["held"] = True

            def leave(lock=lock, state=state, decoy=decoy):
                if state["held"]:
                    state["held"] = False
                    fd = lock.fd
                    other.submit(lock.__exit__).result()
                    if reuse:
                        got = os.open(elsewhere, os.O_RDONLY)
                        decoy.append(got if got == fd else os.dup2(got, fd))
                        if got != fd:
                            os.close(got)

            def act(n, name, at=at, leave=leave):
                if n == at:
                    leave()

            def locked(ours, at=at, enter=enter, state=state, real=sr.RunLock.__enter__):
                out = real(ours)
                if shared and get_ident() == p.thread and p.n <= at and not state["held"]:  # the newest lock is the other one's
                    p.quietly(enter)
                return out

            if not shared:
                enter()
            p = Points(self.ks, act)
            try:
                with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0), patch.object(sr.RunLock, "__enter__", locked), p.on():
                    said[at] = sr.status(self.run)
            finally:
                leave()
                for fd in decoy:
                    os.close(fd)
            at += 1
            if at >= p.n:
                return said

    def test_no_word_of_damage_at_any_point(self):
        for shared in (True, False):
            for reuse in (False, True):
                with self.subTest(other="a reader" if shared else "a writer", number_used_again=reuse):
                    said = self.at_every_point(shared, reuse)
                    self.assertGreater(len(said), 20)
                    self.assertEqual({n: answer(st) for n, st in said.items() if not healthy(st)}, {})

    def test_a_damaged_run_is_called_so_at_every_point(self):
        rec = self.run / "rec-0002.json"
        whole = rec.read_bytes()

        def link():
            rec.rename(self.root / "aside")
            rec.symlink_to(self.root / "aside")
        for how, code in ((lambda: rec.write_bytes(whole[:-9]), "RECORD_MALFORMED"), (lambda: rec.write_bytes(whole.replace(b"PASS", b"FAIL")), "RECORD_HMAC_INVALID"),
                          (rec.unlink, "CHAIN_GAP"), (link, "RECORD_UNREADABLE")):
            with self.subTest(code):
                how()
                try:
                    damaged = ("INVALID:" + code, "VALID", "NOT_SET", "UNKNOWN")
                    self.assertEqual(answer(sr.status(self.run)), damaged)
                    self.assertEqual({answer(st) for reuse in (False, True) for st in self.at_every_point(True, reuse).values()}, {damaged})
                finally:
                    rec.unlink(missing_ok=True)
                    rec.write_bytes(whole)
        self.assertEqual(sr.status(self.run)["chain"], "VALID")

    def test_the_lock_of_another_thread_is_not_ours(self):
        with ThreadPoolExecutor(1) as other:
            theirs, ours = sr.RunLock(self.run, shared=True), sr.RunLock(self.run, shared=True)
            other.submit(theirs.__enter__).result()
            self.assertIs(sr.held(self.run) == self.run, True)
            with ours:
                self.assertIs(sr.held(self.run) == ours.fd, True)
                self.assertIs(other.submit(sr.held, self.run).result() == theirs.fd, True)
                other.submit(theirs.__exit__).result()
                self.assertIs(sr.held(self.run) == ours.fd, True)
        self.assertEqual(sr._HELD_DIRS, {})


class ProcessesOfTheirOwn(Base):
    def status_at_every_point_of(self, writer, *runs, states=HEALTHY):
        """{point: answer} of every point of the writer that differs for another process, where status of one of the runs is not in these states."""
        said, names = {}, [""]

        def look(at, name):
            names.append(name)
            if names[-2] in CHANGES_NOTHING:  # it would see what it saw at the point before
                return
            for run in runs or (self.run,):
                got = in_a_fork(lambda run=run: answer(sr.status(run)))
                if type(got) is str or not all(a in ok for a, ok in zip(got, states, strict=True)):
                    said["%d:%s:%s" % (at, name, run.name)] = got
        with Points(self.ks, look).on():
            writer()
        self.assertGreater(len(names), 20)
        return said

    def record(self, name, status):
        with sr.RunLock(self.run):
            m, m_sha = sr.load_manifest(self.run)
            sr.Run(self.run, m, m_sha, sr.load_chain(self.run, m, m_sha)).append(name, status)

    def test_status_at_every_point_of_a_record(self):
        for status in ("UNKNOWN", "PASS"):
            with self.subTest(status):
                self.assertEqual(self.status_at_every_point_of(lambda status=status: self.record("new-resources", status)), {})
        self.assertEqual(len(self.records()), 6)

    def test_status_at_every_point_of_an_init(self):
        fresh = self.root / "fresh"
        fresh.mkdir(mode=0o700)
        self.assertEqual(self.status_at_every_point_of(lambda: self.call("init", run=fresh), fresh), {})
        self.assertEqual(sr.status(fresh)["chain"], "VALID")

    def test_status_at_every_point_of_a_stop(self):
        """It may say stopped at any of them, and never that something is damaged."""
        stop = lambda: self.call("stop", "--run", str(self.run), "--plan", str(self.plan))  # noqa: E731
        self.assertEqual(self.status_at_every_point_of(stop, states=(*HEALTHY[:2], {"NOT_SET", "SET"}, {True, False})), {})
        self.assertIs(sr.status(self.run)["stopped"], True)

    def test_status_while_a_close_claims_evidence(self):
        """The registry is shared: the close of one run writes it while status of that run or of another one reads it."""
        fresh = self.root / "fresh"
        fresh.mkdir(mode=0o700)
        self.call("init", run=fresh)
        self.call("begin", "baseline", run=fresh)
        self.assertEqual(self.status_at_every_point_of(lambda: self.close("baseline", self.baseline, run=fresh), self.run, fresh), {})
        self.assertEqual(self.status_of("baseline", run=fresh), "PASS")

    def test_a_writer_at_every_point_of_status(self):
        """A record at every point where the lock lets it through; everywhere else it is refused, and status never sees half of one."""
        steps = [(n, s) for n in r4.ORDER[2:] if n not in ("secret-provision", "compliance-commission") for s in ("UNKNOWN", "PASS")]
        done, refused, at, last = [], [], 0, 1
        while at < last:
            def act(n, name, at=at):
                if n != at:
                    return
                with another_process():
                    try:
                        self.record(*steps[len(done)])
                        done.append(at)
                    except sr.Refused as e:
                        refused.append(str(e))
            with Points(self.ks, act).on() as p:
                st = sr.status(self.run)
            self.assertTrue(healthy(st), (at, answer(st)))
            at, last = at + 1, p.n
        self.assertGreater(last, 20)
        self.assertEqual((set(refused), len(done) > 0), ({"RUN_LOCKED"}, True))


if __name__ == "__main__":
    unittest.main()
