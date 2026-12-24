"""Round 21, item F (rt-blackout, rt-siphon, rt-splitsecond J30, rt-counterfeit J28, rt-mutagen J32-J34): one look that gets no answer never
ends a run, and nothing is taken for this run's own without reading whose it is. Synthetic data only."""
import collections
import contextlib
import errno
import fcntl
import io
import json
import multiprocessing
import os
import shutil
import signal
import stat
import sys
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round18_rehearsal as r18r  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402

LOOK_AGAIN, SYNC_AGAIN = sr.Run.LOOK_AGAIN_SECONDS, sr.Run.SYNC_RETRY_SECONDS  # the real ones: the fixtures do not wait
refused = r18.refused
STEPS = landed.STEPS
STORE = ("get_head", "get_stop", "get_registry", "get_key", "get_dir", "get_onetime", "set_head", "set_stop", "set_registry", "create_onetime")


class OneFault(landed.Landed):
    """One failure at every call to the disk and the key store, one after the other, from the moment the begin record of a one-time step has
    landed to its PASS (Blackout's method). The writer is a stand-in that does what it announced."""
    test_every_operator_step = test_decisions = None

    @contextlib.contextmanager
    def one(self, at):
        """The at-th call after the record fails (None: none does). Yields {"n": calls seen, "where": what failed}."""
        seen, armed = {"n": 0, "where": None}, []
        real = {"open": os.open, "link": os.link, "lstat": os.lstat, "stat": os.stat, "fsync": os.fsync, "unlink": os.unlink, "listdir": os.listdir, "mkdir": os.mkdir}

        def mine(p):
            return isinstance(p, int) or str(self.root) in os.fspath(p)

        def due(what):
            if not armed:
                return False
            seen["n"] += 1
            if seen["n"] == at:
                seen["where"] = what
                return True
            return False

        def named(n, p):
            p = "" if isinstance(p, int) else os.path.basename(os.fspath(p))
            return n + " " + ("rec" if p.startswith("rec-") else p if p in ("STOP", "writer-state.json", "manifest.json") else "")

        def disk(n):
            def call(p, *a, **k):
                if mine(p) and due(named(n, a[0] if n == "link" else p)):
                    raise OSError(errno.EIO, "x")
                data = Path(p).read_bytes() if n == "link" and not armed else b""
                out = real[n](p, *a, **k)
                if b'"status":"UNKNOWN"' in data:
                    armed.append(1)
                return out
            return call

        def store(n):
            f = getattr(self.ks, n)

            def call(*a):
                if due(n):
                    raise sr.Refused("KEYSTORE_READ_FAILED" if n.startswith("get") else "KEYSTORE_WRITE_FAILED")
                return f(*a)
            return patch.object(self.ks, n, call)

        def show(*a, **k):
            if due("print"):
                raise BrokenPipeError(errno.EPIPE, "x")
        with contextlib.ExitStack() as x:
            for n in STORE:
                x.enter_context(store(n))
            x.enter_context(patch.multiple(sr.os, **{n: disk(n) for n in real}))
            x.enter_context(patch.object(sr, "print", show, create=True))
            x.enter_context(patch.object(sr, "STOP_LOOK_PATIENCE_SECONDS", 600))  # a busy machine must not decide
            yield seen

    def begin(self, step, at):
        if self.made[0] != step:
            self.made = step, rs.once_made(self, lambda: (self.fresh_run(), self.history(*STEPS[:STEPS.index(step)])))
        self.made[1]()
        argv = self.argv(step)
        with patch.object(sr, "run_writer_process", self.writer), self.one(at) as seen:
            refused(self.call, *argv)
        return seen

    def finish(self, step):
        """What becomes of the step without a further fault: its state, after the close by hand if it is open."""
        st = sr.status(self.run)
        if st["stopped"]:
            return "ended"
        if self.status_of(step) == "UNKNOWN" and step == "secret-provision":
            refused(self.call, "close", step, "--result", "PASS")
        return self.status_of(step) or "not begun"

    def test_secret_provision(self):
        total = self.begin("secret-provision", None)["n"]
        ends = collections.Counter()
        for at in range(1, total + 1):
            where = self.begin("secret-provision", at)["where"]
            self.assertIsNotNone(where, at)
            got = self.finish("secret-provision")
            if got != "PASS":
                ends[where, got] += 1
        self.assertGreater(total, 45)
        self.assertEqual(dict(ends), {("link rec", "ended"): 1})  # between the head of the PASS and its file: on the lost-run list

    def test_compliance_commission(self):
        total = self.begin("compliance-commission", None)["n"]
        for at in range(1, total + 1):
            self.begin("compliance-commission", at)
            self.assertEqual(self.finish("compliance-commission"), "UNKNOWN", at)
        self.assertGreater(total, 5)


class Looks(landed.Landed):
    test_every_operator_step = test_decisions = None

    def provision(self, *patches):
        self.fresh_run()
        self.history(*STEPS[:STEPS.index("secret-provision")])
        argv = self.argv("secret-provision")
        with contextlib.ExitStack() as x:
            x.enter_context(patch.object(sr, "run_writer_process", self.writer))
            for p in patches:
                x.enter_context(p)
            return refused(self.call, *argv)

    def syncs(self, fails):
        """fsync_dir of the run directory fails `fails` times once its begin record is there."""
        real, left = sr.fsync_dir, [fails]

        def fsync_dir(p):
            if Path(p) == self.run and left[0] and self.status_of("secret-provision") == "UNKNOWN":
                left[0] -= 1
                raise OSError(errno.EIO, "x")
            return real(p)
        return patch.object(sr, "fsync_dir", fsync_dir)

    def test_the_sync_of_the_begin_record(self):
        for fails in (1, 3):
            self.assertIsNone(self.provision(self.syncs(fails)))
            self.assertEqual(self.status_of("secret-provision"), "PASS")
        self.assertEqual(self.provision(self.syncs(4)), "STEP_IS_BEGUN_THEN_OSError")  # the rest: on the lost-run list
        self.assertEqual((sr.status(self.run)["stopped"], (self.run / "writer-state.json").exists()), (False, False))

    def test_a_finished_writer_and_a_look_at_its_file(self):
        """No answer leaves the step open, whichever call gives none; the same close passes afterwards."""
        real = sr.exists

        def exists(p):
            if Path(p).name == "writer-state.json" and self.status_of("secret-provision") == "UNKNOWN":
                raise OSError(errno.EIO, "x")
            return real(p)
        got = self.provision(patch.object(sr, "exists", exists))
        self.assertEqual((got, sr.status(self.run)["stopped"]), ("STEP_IS_BEGUN_THEN_WRITER_STATE_UNREADABLE", False))
        self.assertIsNone(refused(self.call, "close", "secret-provision", "--result", "PASS"))

    def test_the_writer_did_what_it_announced(self):
        """rt-counterfeit planned_writes."""
        names = T.WRITER_NAMES
        for said, done, status, note in ((24, names[:1], "FAIL", "WRITER_NOT_COMPLETE:1_OF_24_WRITES"), (3, names, "FAIL", "WRITER_NOT_COMPLETE:4_OF_3_WRITES"),
                                         (4, [*names[:3], "ledger.NOBODY_KNOWS"], "FAIL", "WRITER_NAME_NOT_IN_THE_CREDENTIAL_PLAN:ledger.NOBODY_KNOWS"),
                                         (4, names, "PASS", None), (0, [], "FAIL", "WRITER_STATE_NO_NAMES")):
            def writer(args, timeout, on_ready=None, said=said, done=done):
                on_ready(said)
                (self.run / "writer-state.json").write_text(json.dumps({"status": "COMPLETE_HOLD", "completed_names": done, "attempted_name": None}))
                return types.SimpleNamespace(returncode=0)
            with self.subTest(said=said, done=len(done)):
                self.provision(patch.object(sr, "run_writer_process", writer))
                self.assertEqual(self.status_of("secret-provision"), status)
                if note:
                    m, sha = sr.load_manifest(self.run)
                    self.assertIn(note, json.dumps(sr._load_chain(self.run, m, sha)[-1]))

    def test_a_close_by_hand_asks_the_same(self):
        """The begin record is without the announced number, or another number than the file's one name."""
        for planned, code in ((None, "WRITER_PLANNED_WRITES_NOT_RECORDED"), (2, "WRITER_NOT_COMPLETE:1_OF_2_WRITES"), (1, None)):
            self.fresh_run()
            self.history(*STEPS[:STEPS.index("secret-provision")])
            with patch.object(rs, "begin_facts", lambda *a, planned=planned: planned and {"planned_writes": planned}):
                rs.chain_begin(self.run, self.plan, "secret-provision")
            (self.run / "writer-state.json").write_text(json.dumps({"status": "COMPLETE_HOLD", "completed_names": T.WRITER_NAMES[:1], "attempted_name": None}))
            with self.subTest(planned=planned):
                got = refused(self.call, "close", "secret-provision", "--result", "PASS")
                self.assertEqual((got or "").split("secret-provision:")[-1], code or "")
                self.assertEqual(self.status_of("secret-provision"), "PASS" if code is None else "UNKNOWN")

    def test_no_kind_without_an_answer(self):
        (self.root / "link").symlink_to(self.root)
        for name, test, want in (("link", stat.S_ISLNK, True), ("link", stat.S_ISDIR, False), ("nothing", stat.S_ISDIR, False), ("link/x/y", stat.S_ISREG, False)):
            self.assertIs(sr.is_kind(self.root / name, test), want)
        for code in (errno.EIO, errno.EACCES, errno.ELOOP):
            with patch.object(sr.os, "lstat", side_effect=OSError(code, "x")), self.assertRaises(OSError):
                sr.is_kind(self.root, stat.S_ISDIR)

    def test_the_latch_of_a_stop_has_one_value(self):
        """rt-blackout p3_security: an empty or cut answer is no answer: no stop, and nothing goes on."""
        for value, code, stopped in ((None, None, False), ("", "KEYSTORE_READ_FAILED", "UNKNOWN"), ("STO", "KEYSTORE_READ_FAILED", "UNKNOWN"), ("STOP", "RUN_STOPPED", True)):
            self.fresh_run()
            self.history("baseline")
            with patch.object(self.ks, "get_stop", lambda r, value=value: value):
                self.assertEqual(sr.status(self.run)["stopped"], stopped)
                self.assertEqual(refused(self.call, "begin", "merge"), code or "PREVIOUS_STEP_NOT_PASS")
            self.assertEqual(sr.status(self.run)["stopped"], value == "STOP")

    def test_the_keychain_holds_no_empty_item(self):
        chain = sr.MacKeychain()
        for out, code in ((b"", "KEYSTORE_READ_FAILED"), (b"\n", "KEYSTORE_READ_FAILED"), (b"cut", None)):
            with patch.object(sr, "run_tool", lambda *a, out=out, **k: (0, out)):
                self.assertEqual(refused(chain.get_stop, str(uuid.uuid4())), code)
        with patch.object(sr, "run_tool", lambda *a, **k: (0, b"cut")):
            self.assertEqual(refused(chain.get_onetime, "0" * 64), "KEYSTORE_READ_FAILED")

    def test_a_signal_is_not_forgotten_for_an_error(self):
        """J31: a TERM that waits when the close ends with an OSError ends the run like one that waits at a refusal."""
        for error in (OSError(5, "x"), sr.Refused("X"), ValueError("x")):
            self.fresh_run()
            self.history("baseline")
            rs.chain_begin(self.run, self.plan, "decisions")

            def verify(*a, error=error, **k):
                os.kill(os.getpid(), signal.SIGTERM)
                raise error
            with patch.object(sr, "_close_locked", verify):
                self.assertEqual(refused(self.call, "close", "decisions", "--result", "PASS"), "STEP_FAILED_STOPPED:decisions:Interrupted")
            self.assertIs(sr.status(self.run)["stopped"], True)


class HeadWrite(landed.Landed):
    """rt-siphon landed: a key store that hangs costs one total, in the clock of the test."""
    test_every_operator_step = test_decisions = None

    def store(self, hangs, lands_after=None):
        """run_tool's stand-in: each call named in `hangs` takes its whole time limit and gives no answer."""
        clock, calls, ks, real = [1000.0], [], self.ks, {n: getattr(self.ks, n) for n in STORE}

        def call(n):
            def f(*a):
                limit = 30.0 if sr._DEADLINE[0] is None else min(30.0, sr._DEADLINE[0] - clock[0])
                calls.append((n, limit))
                sr.need(limit > 0, "KEYSTORE_READ_FAILED")
                if lands_after is not None and len([c for c in calls if c[0] == "get_head"]) == lands_after:
                    real["set_head"](*self.late)
                if n in hangs:
                    clock[0] += limit
                    if n == "set_head":
                        self.late = a
                    raise sr.Refused("KEYSTORE_WRITE_FAILED")
                return real[n](*a)
            return f

        def wait(delay):
            if sr._DEADLINE[0] is not None and clock[0] + delay >= sr._DEADLINE[0]:
                return False
            clock[0] += delay
            return True
        fake = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda s: None, time=time.time)
        return clock, calls, (patch.multiple(ks, **{n: call(n) for n in ("get_head", "set_head")}), patch.object(sr, "retry_wait", wait), patch.object(sr, "time", fake))

    def anchor(self, *patches, status="UNKNOWN"):
        run = sr.open_run(self.run, self.plan)[0]
        with contextlib.ExitStack() as x:
            x.enter_context(patch.object(sr.Run, "LOOK_AGAIN_SECONDS", LOOK_AGAIN))
            for p in patches:
                x.enter_context(p)
            return refused(run._anchor, 99, "0" * 64, status)

    def test_one_total(self):
        for hangs, seconds in ((("set_head",), 23.5), (("set_head", "get_head"), 30.0), ((), 0.0)):
            self.fresh_run()
            self.history("baseline")
            clock, calls, patches = self.store(hangs)
            self.assertEqual(self.anchor(*patches), "KEYSTORE_WRITE_FAILED" if hangs else None)
            self.assertAlmostEqual(clock[0] - 1000, seconds, places=1)
            self.assertEqual(calls[0], ("set_head", 20.0))

    def test_a_write_that_lands_late_is_seen(self):
        """rt-blackout p5: the read-back first shows the old head; the write lands before the last look."""
        for lands, want in ((1, None), (3, None), (4, None), (None, "KEYSTORE_WRITE_FAILED")):
            self.fresh_run()
            self.history("baseline")
            _, _, patches = self.store(("set_head",), lands)
            self.assertEqual(self.anchor(*patches), want)

    def test_the_text_says_the_same(self):
        self.assertEqual((sr.Run.HEAD_SECONDS, sr.Run.HEAD_WRITE_SECONDS), (30.0, 20.0))
        self.assertEqual((LOOK_AGAIN, SYNC_AGAIN), ((0.5, 1.0, 2.0), (0.5, 1.0, 2.0)))
        text = (TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md").read_text()
        self.assertIn("within 30 seconds", text[text.index("**How a run can still be lost**"):][:2500])


class OneTimeLatch(landed.Landed):
    """rt-splitsecond J30: another run takes the latch between any two calls of this one."""
    test_every_operator_step = test_decisions = None

    def test_whoever_reads_its_own_id_is_the_only_one(self):
        other = str(uuid.uuid4())
        for step in ("secret-provision", "compliance-commission"):
            self.fresh_run()
            self.history(*STEPS[:STEPS.index(step)])
            lid = sr.onetime_id(sr.open_run(self.run, self.plan)[0], step)
            made = rs.once_made(self, lambda: None)
            made()
            seen = 0
            for at in range(1, 12):
                made()
                n, real = [0], {k: getattr(self.ks, k) for k in ("get_onetime", "create_onetime")}

                def call(k, n=n, real=real, at=at):
                    def f(i, *a):
                        if i == lid:
                            n[0] += 1
                            if n[0] == at and lid not in getattr(self.ks, "onetime", {}):
                                real["create_onetime"](lid, other)
                        return real[k](i, *a)
                    return f
                with patch.multiple(self.ks, get_onetime=call("get_onetime"), create_onetime=call("create_onetime")), patch.object(sr, "run_writer_process", self.writer):
                    got = refused(self.call, *self.argv(step))
                holder = self.ks.get_onetime(lid)
                begun = self.status_of(step) is not None
                self.assertEqual(begun, holder != other, (step, at, got))
                if holder == other:
                    seen += 1
                    self.assertIn(got, ("ONE_TIME_STEP_ALREADY_STARTED", "KEYSTORE_WRITE_FAILED", "WRITER_PREFLIGHT_NOTHING_BEGUN"), at)
                    self.assertIs(sr.status(self.run)["stopped"], False)
            self.assertGreaterEqual(seen, 3)

    def test_the_repair_of_a_lost_latch_reads_whose_it_is(self):
        other = str(uuid.uuid4())
        self.fresh_run()
        self.history(*STEPS[:STEPS.index("compliance-commission")])
        rs.chain_begin(self.run, self.plan, "compliance-commission")
        lid = sr.onetime_id(types.SimpleNamespace(m=sr.load_manifest(self.run)[0]), "compliance-commission")
        self.ks.onetime.pop(lid, None)
        real = self.ks.create_onetime

        def create(i, v):
            if i == lid:
                self.ks.onetime[lid] = other  # taken between the look and the create
                return
            real(i, v)
        with patch.object(self.ks, "create_onetime", create):
            self.assertEqual(refused(self.call, "close", "compliance-commission", "--result", "PASS"), "ONE_TIME_LATCH_HELD_BY_ANOTHER_RUN:compliance-commission")


class Shared(r18.Base):
    """What several runs share is written under its lock (J32, J33)."""

    def held(self):
        """Whether somebody holds the registry's lock now."""
        fd = os.open(sr.registry_dir(), os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True
        finally:
            os.close(fd)

    def test_every_write_of_the_anchor_and_every_claim_is_made_under_the_lock(self):
        writes = []
        real, link = self.ks.set_registry, os.link

        def set_registry(*a):
            writes.append(("anchor", self.held()))
            return real(*a)

        def linked(a, b, **k):
            if sr.REGISTRY_NAME in str(b):
                writes.append(("claim", self.held()))
            return link(a, b, **k)
        prepare, act = self.commands()["close PASS"]
        prepare()
        with patch.object(self.ks, "set_registry", set_registry), patch.object(sr.os, "link", linked):
            self.assertIsNone(act())
        self.assertEqual(writes, [("claim", True), ("anchor", True)])

    def test_status_without_the_lock_writes_nothing(self):
        """There is no registry when status looks, so there is no lock; the first claim of another run appears while it reads: a marker without
        its anchor. Only a holder of the lock closes that gap."""
        self.new_run("baseline")
        shutil.rmtree(sr.registry_dir(), ignore_errors=True)
        self.ks.registry.clear()
        real, calls = self.ks.get_registry, []

        def get_registry(i):
            got = real(i)
            if not calls:
                calls.append(1)
                with patch.object(sr, "anchor_registry", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")), contextlib.suppress(sr.Refused):
                    sr.claim_evidence("a" * 64, str(uuid.uuid4()), "baseline", self.ks)
                calls.append("marker")
            return got
        locked = []

        def set_registry(*a):
            locked.append(self.held())
        with patch.object(self.ks, "get_registry", get_registry), patch.object(self.ks, "set_registry", set_registry):
            sr.registry_check(self.ks, create=False)
        self.assertIn("marker", calls)
        self.assertNotIn(False, locked)


class TwoProcesses(r18.Base):
    """J32: two real runs close at the same time with evidence of their own. The first holds the registry's lock from its check to its record."""

    def test_the_second_waits_or_refuses_and_the_registry_stays_whole(self):
        self.ks = rs.FileKeyStore(self.root / "ks")
        self.enterContext(patch.object(sr, "KEYSTORE", self.ks))
        self.enterContext(patch.object(sr, "open_blockers", lambda n: []))
        self.enterContext(patch.object(sr, "ONE_TIME_STEPS", ()))
        self.enterContext(patch.object(sr, "REGISTRY_LOCK_WAIT_SECONDS", 0.2))
        prior = STEPS[:STEPS.index("backup-proof")]
        runs = []
        with patch.object(rs, "own_latches", lambda *a: None):
            for history, step in ((prior, "backup-proof"), ([*prior, "backup-proof"], "schedule-removal")):
                self.new_run(*history, begun=step)
                runs.append((self.run, step, self.ev(rs.att(step))))
        context = multiprocessing.get_context("fork")
        inside, over, answers = context.Event(), context.Event(), context.SimpleQueue()

        def close(i, before=lambda: None):
            run, step, ev = runs[i]
            before()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                answers.put((i, refused(self.call, "close", step, "--result", "PASS", "--evidence", ev, run=run)))

        def first():
            real = self.ks.set_head

            def set_head(r, h):
                if h.endswith(":PASS"):
                    inside.set()
                    over.wait(60)
                real(r, h)
            self.ks.set_head = set_head
            close(0)

        def second():
            close(1, lambda: inside.wait(60))
            over.set()
        ps = [context.Process(target=f) for f in (first, second)]
        for p in ps:
            p.start()
        got = dict(answers.get() for _ in ps)
        for p in ps:
            p.join()
        self.assertEqual(got, {0: None, 1: "EVIDENCE_REGISTRY_BUSY"})
        run, step, ev = runs[1]
        self.assertIsNone(refused(self.call, "close", step, "--result", "PASS", "--evidence", ev, run=run))
        with sr.RegistryLock():
            markers, total, _, anchored = sr.registry_state(self.ks, heal=False)
        self.assertEqual((total, anchored, sorted(m["n"] for m in markers.values())), (2, 2, [1, 2]))


class RehearsedSizes(r18r.Rehearsed):
    """J34: the rehearsal judges the bytes of every record, a begin's note included."""
    BEGINS = (("production-branch-repoint", "images_before"), ("closed-configuration", "converge"), ("secret-provision", "inventory"),
              ("secret-commit", "compliance_guard"), ("secret-commit", "writer_export"), ("compliance-commission", "commission_guard"),
              ("compliance-commission", "commission_export"))

    def test_a_note_of_a_begin_that_cannot_be_written(self):
        real = sr.verify_facts
        with rs.before_the_merge():
            frozen = r18r.frozen_with()
        self.assertEqual([(s["name"], k) for s in r18.K.sitting_runner.STEPS for k in (s["pre"], s["pre_export"]) if k], list(self.BEGINS))
        for step, kind in self.BEGINS:
            def long(k, *a, at=(step, kind), **kw):
                note, facts = real(k, *a, **kw)
                return ("n" * sr.RECORD_LIMIT if (kw.get("step"), k) == at else note), facts
            with self.subTest(step=step, kind=kind), rs.before_the_merge(), patch.object(sr, "verify_facts", long):
                self.assertEqual(refused(sr.rehearse, frozen, git=sr.PlannedMerge(rs.reviewed_head())), "NOT_READY:" + step + ":RECORD_TOO_LARGE")


for _n in [n for n in dir(RehearsedSizes) if n.startswith("test") and n not in vars(RehearsedSizes)]:
    setattr(RehearsedSizes, _n, None)
del _n


if __name__ == "__main__":
    unittest.main()
