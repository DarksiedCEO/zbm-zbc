"""Round 19, class B (brief gate5-runner2-round19.md): one answer to "is this run stopped?" over every source, durable before the
answer leaves. A table of every way a run can be stopped x every command x what is gone afterwards; every refusal of the run's
own state has a row. Synthetic data only."""
import ast
import contextlib
import fcntl
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round18_rehearsal as r18r  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
from table_pins import K  # noqa: E402

refused = r13.refused
BEFORE = ("baseline", "decisions", "production-branch-repoint")
TREE = ast.parse((GATE5 / "sitting_runner.py").read_text())
HEX = "%064x" % 7


class Table(r18.Base):
    """The run has `merge` open. how -> (make it, undo what can be undone)."""

    def setUp(self):
        super().setUp()
        self.enterContext(rs.parsed_once())

    def last(self):
        return sorted(self.run.glob("rec-*.json"))[-1]

    def head(self):
        return self.ks.get_head(self.rid)

    def ways(self):
        saved = {}

        prepared = self.run / (".new-" + "a" * 32)  # round 22 (R22-Q1): what a crash between the head and the link leaves

        def intent():
            saved["head"] = self.head()
            prepared.write_text("the record that did not land")
            self.ks.set_head(self.rid, "%d:%s:PASS" % (len(list(self.run.glob("rec-*.json"))) + 1, sr.sha(prepared.read_bytes())))

        def unanchored():
            run = sr.open_run(self.run, self.plan)[0]
            saved["head"] = self.head()
            run.append("merge", "STOP", note="x")
            saved["file"] = self.last()
            self.ks.set_head(self.rid, saved["head"])

        def swap(path, data):
            saved["bytes"] = path.read_bytes()
            path.write_bytes(data)

        def back(path):
            if "bytes" in saved:
                path.write_bytes(saved["bytes"])

        def gone(path):
            saved["bytes"] = path.read_bytes()
            path.unlink()

        def anchor():
            saved["dir"] = dict(self.ks.dirs)
            self.ks.dirs[sr.dir_id(self.run)] = self.rid + ":" + HEX + ":" + saved["dir"][sr.dir_id(self.run)].split(":")[2]

        def head_back():
            self.ks.set_head(self.rid, saved["head"])
            prepared.unlink(missing_ok=True)

        def chained():
            sr.open_run(self.run, self.plan)[0].append("merge", "STOP", note="x")
        first, manifest = self.run / "rec-0001.json", self.run / "manifest.json"
        def anchor_gone():
            saved["dir"] = dict(self.ks.dirs)
            del self.ks.dirs[sr.dir_id(self.run)]
        return {
            "STOP file": (self.stop_file.touch, self.stop_file.unlink),
            "marker": (lambda: sr.stop_sighted(self.run, "x", decided="STOP_COMMAND"), lambda: None),
            "latch": (lambda: self.ks.set_stop(self.rid), lambda: self.ks.stops.pop(self.rid)),
            "chained STOP": (chained, lambda: None),
            "INTENT_WITHOUT_RECORD": (intent, head_back),
            "UNANCHORED_RECORD": (unanchored, lambda: saved["file"].unlink()),
            "a record that cannot be read": (lambda: swap(self.last(), b"{"), lambda: back(self.last())),
            "a record changed": (lambda: swap(self.last(), self.last().read_bytes().replace(b"UNKNOWN", b"PASS")), lambda: back(self.last())),
            "a record gone": (lambda: gone(first), lambda: back(first)),
            "a manifest that cannot be read": (lambda: swap(manifest, b"{"), lambda: back(manifest)),
            "a manifest changed": (lambda: swap(manifest, manifest.read_bytes().replace(b'"kind":"sitting"', b'"kind":"sitting" ')), lambda: back(manifest)),
            "a manifest gone": (lambda: gone(manifest), lambda: back(manifest)),
            "the directory's anchor": (anchor, lambda: self.ks.dirs.update(saved["dir"])),
            "the directory's anchor gone": (anchor_gone, lambda: self.ks.dirs.update(saved["dir"])),
        }

    # round 22 (REDESIGN): files and items that are not what the runner wrote say nothing about the run
    DAMAGE = {"a record that cannot be read": "RECORD_MALFORMED", "a record changed": "RECORD_HMAC_INVALID", "a record gone": "CHAIN_GAP",
              "a manifest that cannot be read": "MANIFEST_MALFORMED", "a manifest changed": "RUN_DIR_ANCHOR_MISMATCH", "a manifest gone": "MANIFEST_MISSING",
              "the directory's anchor": "RUN_DIR_ANCHOR_MISMATCH", "the directory's anchor gone": "KEYSTORE_ITEM_MISSING"}

    def commands(self):
        ev = self.ev(rs.att("merge")) if "merge" in O_ATTESTED else None
        return {
            "status": lambda: self.status(),
            "status, locked": self.locked_status,
            "begin": lambda: self.call("begin", "secret-provision"),
            "begin, wrong plan": lambda: self.call("begin", "secret-provision", plan=self.other_plan),
            "close PASS": lambda: self.close("merge", ev),
            "close FAIL": lambda: self.call("close", "merge", "--result", "FAIL"),
            "init": lambda: self.call("init"),
            "stop": lambda: sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]),
            "stop mistyped": self.mistyped,
        }

    def mistyped(self):
        with patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")):
            sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)])

    def locked_status(self):
        fd = os.open(self.run, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.0):
                self.status()
        finally:
            os.close(fd)

    # a status that cannot take the lock does not read the chain (another command is writing it) and says BUSY
    NOT_SEEN_LOCKED = {"INTENT_WITHOUT_RECORD", "UNANCHORED_RECORD", "chained STOP"}

    def prepare(self):
        self.new_run(*BEFORE, begun="merge")
        self.rid = json.loads((self.run / "manifest.json").read_text())["run_id"]

    def assertStopped(self, note):
        rc, st = self.status()
        self.assertEqual((rc, st["stopped"]), (2, True), note)
        self.assertIsNotNone(refused(self.call, "begin", "secret-provision"), note)
        with contextlib.suppress(sr.Refused):
            self.close("merge", self.ev(rs.att("merge")))
        rc, st = self.status()
        self.assertEqual((rc, st["stopped"]), (2, True), note)
        self.assertNotIn({"step": "merge", "status": "PASS"}, st["steps"], note)

    def test_every_way_with_every_command(self):
        self.prepare()
        other = self.root / "other-plan.json"
        other.write_bytes(self.plan.read_bytes() + b" ")
        self.other_plan, n = other, 0
        for how in sorted(set(self.ways()) - set(self.DAMAGE)):
            for command in self.commands():
                if command == "status, locked" and how in self.NOT_SEEN_LOCKED:
                    continue
                for after in ("undone", "renamed"):
                    self.prepare()
                    make, undo = self.ways()[how]
                    make()
                    refused(self.commands()[command])
                    note = (how, command, after)
                    with contextlib.suppress(FileNotFoundError):
                        undo()
                    if after == "renamed":
                        away = self.run.with_name(self.run.name + "-x")
                        self.run.rename(away)
                        with patch.object(self, "run", away):
                            rc, st = self.status()
                            self.assertEqual(rc, 2, note)  # round 22 (L5): at another path nothing says which run this is: UNKNOWN, unless the STOP file is in it
                            self.assertIn(st["stopped"], (True, "UNKNOWN"), note)
                        away.rename(self.run)
                    with contextlib.suppress(FileNotFoundError):
                        self.stop_file.unlink()
                    self.assertStopped(note)
                    n += 1
        self.assertEqual(n, 102)

    def test_damage_is_no_stop(self):
        """Round 22 (K5, K8, K10), on the lost-run list (without an exact copy): every damage with every command: refused by name while it lasts, UNKNOWN, no trace; as it was before, the run goes on. Only the
        typed `stop` stops it, and that holds afterwards."""
        self.prepare()
        other = self.root / "other-plan.json"
        other.write_bytes(self.plan.read_bytes() + b" ")
        self.other_plan = other
        for how, code in self.DAMAGE.items():
            for command in self.commands():
                note = (how, command)
                self.prepare()
                marks = {p.name for p in (self.root / sr.STOP_MARKERS).glob("*")}  # of the runs before this one
                make, undo = self.ways()[how]
                make()
                got = refused(self.commands()[command])
                if command not in ("status", "status, locked", "begin, wrong plan", "stop", "stop mistyped"):
                    self.assertEqual(got, code, note)
                rc, st = self.status()
                self.assertEqual((rc, st["stopped"], st["chain"]), (2, True if command == "stop" else "UNKNOWN", "INVALID:" + code), note)
                self.assertIn("repair", st, note)  # round 23 (N8): also when an item of the key store is gone
                undo()
                rc, st = self.status()
                if command == "stop":
                    self.assertStopped(note)
                else:
                    self.assertEqual((rc, st["stopped"], st["stop_held_by"], st["chain"]), (0, False, [], "VALID"), note)
                    self.assertEqual({p.name for p in (self.root / sr.STOP_MARKERS).glob("*")}, marks, note)

    def test_what_is_no_stop(self):
        """A key store that does not answer, a foreign file and a renamed directory: refused, UNKNOWN, and good again after."""
        for how in ("key store", "foreign file", "a temporary file of nobody", "renamed"):
            self.prepare()
            with contextlib.ExitStack() as x:
                if how == "key store":
                    x.enter_context(patch.object(type(self.ks), "get_key", side_effect=sr.Refused("KEYSTORE_READ_FAILED")))
                    x.enter_context(patch.object(type(self.ks), "get_stop", side_effect=sr.Refused("KEYSTORE_READ_FAILED")))
                elif how == "foreign file":
                    (self.run / ".DS_Store").touch()
                    x.callback((self.run / ".DS_Store").unlink)
                elif how.startswith("a temporary"):  # round 22 (L11): a name proves nothing
                    left = self.run / (".tmp-" + "a" * 32)
                    left.write_text("{")
                    x.callback(left.unlink)
                else:
                    here, away = self.run, self.run.with_name(self.run.name + "-x")
                    self.run.rename(away)
                    self.run = away
                    x.callback(setattr, self, "run", here)
                    x.callback(away.rename, here)
                rc, st = self.status()
                self.assertEqual((rc, st["stopped"], st["stop_held_by"]), (2, "UNKNOWN", []), how)
                self.assertEqual(st["stop_latch"], {"key store": "UNREADABLE:KEYSTORE_READ_FAILED", "renamed": "NOT_SET"}.get(how, "NOT_SET"))
                self.assertIsNotNone(refused(self.call, "begin", "secret-provision"))
                self.assertIsNotNone(refused(self.mistyped))
            rc, st = self.status()
            self.assertEqual((rc, st["stopped"]), (0, False), how)

    def test_both_markers_must_be_written(self):
        """One of the two on disk is not enough to say "durable": a rename, or the manifest's loss, could still lose the stop."""
        self.prepare()
        real, by_path, by_id = os.open, rs.stop_marker(self.root, self.run).name, rs.stop_marker(self.root, self.run, by_id=True).name
        for bad in (by_path, by_id):
            def refusing(path, *a, bad=bad, **k):
                if os.path.basename(os.fspath(path)) == bad:
                    raise OSError(28, "x")
                return real(path, *a, **k)
            with rs.disk(open=refusing):
                self.assertFalse(sr.stop_sighted(self.run, "x", decided="STOP_COMMAND", who=sr.Owners(self.rid, self.rid)).durable, bad)
        self.assertTrue(sr.stop_sighted(self.run, "x", decided="STOP_COMMAND", who=sr.Owners(self.rid, self.rid)).durable)

    def test_busy_reads_the_latch(self):
        self.prepare()
        with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.0), sr.RunLock(self.run):
            self.assertEqual((self.status()[0], self.status()[1]["stop_latch"]), (3, "NOT_SET"))
            with patch.object(type(self.ks), "get_stop", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
                rc, st = self.status()
                self.assertEqual((rc, st["stopped"], st["stop_latch"]), (2, "UNKNOWN", "UNREADABLE:KEYSTORE_READ_FAILED"))
            self.ks.set_stop(self.rid)
            rc, st = self.status()
            self.assertEqual((rc, st["chain"], st["stopped"], st["stop_held_by"]), (2, "BUSY", True, ["MARKER", "KEY_STORE"]))

    def test_busy_looks_again_after_the_wait(self):
        self.prepare()
        real = sr.RunLock.__enter__

        def waited(lock):
            self.stop_file.touch()
            return real(lock)
        with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.0), sr.RunLock(self.run), patch.object(sr.RunLock, "__enter__", waited), \
                patch.object(sr, "latch_read", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
            self.assertEqual(self.status()[1]["stopped"], True)


O_ATTESTED = {"merge"}


SHOWS = {"stop_without_the_records": 1, "said_it": 1, "show_facts": 1, "said": 1, "say": 1, "confirm_decisions": 2, "_run_writer.on_ready": 1, "_close_locked": 1, "nothing_by_hand": 2, "repair_onetime": 1, "show_doubts": 2, "show_export_words": 3}


class EveryState(unittest.TestCase):
    def test_every_refusal_of_the_state_is_a_refusal_only(self):
        """The codes load_manifest and load_chain can refuse, walked from the source: none writes a stop, and each says what to do unless it is no
        answer (round 22)."""
        class Walk(r18r.Codes):
            ROOTS = ("_load_manifest", "_load_chain")
            METHODS = False  # neither calls a method of Run: chain.append there is the list's
        walk, got = Walk(TREE), set()
        for f in walk.reached():
            calls = [n for g in walk.reached() for n in ast.walk(walk.functions[g]) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == f]
            prefixes = {a.value for c in calls for a in c.args if isinstance(a, ast.Constant) and a.value in ("MANIFEST", "RECORD")} or {""}
            for n in ast.walk(walk.functions[f]):
                if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("need", "Refused", "refused_with"):
                    for a in n.args[1:2] if n.func.id == "need" else n.args[:1]:
                        for c in walk.text(a):
                            got |= {p + c[1:] if c.startswith("*_") else c for p in prefixes}
        self.assertGreater(len(got), 30)
        with patch.object(sr, "stop_sighted", side_effect=AssertionError("a stop")), patch.object(sr, "_mark_stop", side_effect=AssertionError("a marker")):
            for code in sorted(c for c in got if "*" not in c):
                with self.assertRaises(sr.Refused) as c:
                    sr.state_read(lambda: sr.need(False, code), "rec-0001.json")  # noqa: B023
                self.assertEqual(str(c.exception), code)
                silent = code.split(":")[0] in ("KEYSTORE_READ_FAILED", "MANIFEST_UNREADABLE", "RECORD_UNREADABLE", "RUN_STATE_UNREADABLE", "KEYSTORE_UNAVAILABLE")
                more = getattr(c.exception, "more", ())
                self.assertEqual([m.get("file") or m["could_not_be_read"] for m in more], [] if silent and not code.endswith("_UNREADABLE") else ["rec-0001.json"], code)  # round 23 (N8): one that cannot be read is named too
                self.assertEqual(any("could_not_be_read" in m for m in more), code.endswith("_UNREADABLE"), code)
            self.assertEqual(refused(sr.state_read, lambda: os.open("/nowhere/at/all", os.O_RDONLY)), "RUN_STATE_UNREADABLE:FileNotFoundError")

    def test_only_these_ask_a_computed_source(self):
        """Who reads the chain's stopped state or the latch; each reports to stop_sighted or acts on a run that did."""
        def pick(n):
            if isinstance(n, ast.Attribute) and n.attr in ("stop_recorded", "stopped", "tail", "get_stop", "latched"):
                return n.attr
            return None
        got = {}
        for (what, where), n in r18.uses(TREE, pick).items():
            got.setdefault(what, set()).add(where)
        self.assertEqual(got["get_stop"], {"latch_read"})
        self.assertEqual(got["stopped"], {"_load_chain", "load_chain", "Run.stopped", "status", "stop_seen"})
        self.assertEqual(got["latched"], {"Run.__init__", "Run.ask_the_latch", "Run.stopped", "_open_run", "latch_stop", "stop_complete", "stop_seen", "Command.__exit__", "_stop", "open_run", "_key_store_first"})
        self.assertEqual(got["tail"], {"load_chain", "Chain.__init__", "Chain.stopped", "Run._commit", "_open_run", "clear_leftovers", "status", "_stop"})
        self.assertEqual(got["stop_recorded"], {"Chain.__init__", "Chain.stopped", "Run._write", "Run._commit", "halt", "stop_complete", "_stop"})

    def test_what_is_printed_and_where(self):
        """A go-ahead or a PASS is printed by the frame after its last look (said); anything earlier through say, which looks
        first. The others: main (status: its last act is a look), the decision rows, and the writer's record, each right after a
        look; and the line of `stop` before its first key-store call."""
        got = r18.uses(TREE, lambda n: "print" if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print" else None)
        self.assertEqual({w: n for (_, w), n in got.items()}, {
            "Run._may_ask": 1,  # round 22 (K12): before a record, that macOS may ask for the password: no go-ahead
            "show": 1, "stop": 1, "main": 2, "": 4})  # round 20: show() is the one print of a command; stop's line comes before it
        shows = r18.uses(TREE, lambda n: "show" if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "show" else None)
        self.assertEqual({w: n for (_, w), n in shows.items()}, SHOWS)


class LastLook(r18.Base):
    def test_no_go_ahead_and_no_pass_after_a_stop(self):
        """A STOP file that lands at the frame's own last look: nothing that says "go on" is printed."""
        for name, (prepare, act) in self.commands().items():
            if "mistyped" in name or name == "init":
                continue
            prepare()
            real = sr.Command.__exit__
            self.assertIn({"begin": "perform actions", "first begin": "perform actions", "close PASS": '"status": "PASS"'}.get(name, ""), self.said(act))  # control
            prepare()

            def leaving(frame, *a, real=real):
                self.stop_file.touch()
                return real(frame, *a)
            got = []
            with patch.object(sr.Command, "__exit__", leaving):
                out = self.said(lambda: got.append(act()))
            got = got[0]
            self.assertIsNotNone(got, name) if name not in ("close FAIL", "stop") else None
            for word in ('"PASS"', "perform actions", "INITIALISED"):
                self.assertNotIn(word, out.replace('"pass_will_record"', ""), name)
            self.assertStaysStopped(name)
            if name == "close PASS":
                self.assertEqual(self.status_of("backup-proof"), "FAIL")

    def said(self, act):
        """All that a command printed (the fixture keeps what goes through its own call in self.out)."""
        start, out = len(self.out.getvalue()), io.StringIO()
        with contextlib.redirect_stdout(out):
            act()
        return self.out.getvalue()[start:] + out.getvalue()

    def test_nothing_is_printed_after_a_stop_seen_before_it(self):
        self.new_run(*BEFORE)
        self.assertIn('"actions"', self.said(lambda: refused(self.call, "begin", "merge")))  # control
        self.new_run(*BEFORE)
        real = sr.stop_seen

        def seen(run, name, where, *a, **k):
            if where == "STOP_SEEN_BEFORE_PRINT":
                self.stop_file.touch()
            return real(run, name, where, *a, **k)
        got = []
        with patch.object(sr, "stop_seen", seen):
            self.assertEqual(self.said(lambda: got.append(refused(self.call, "begin", "merge"))), "")
        self.assertEqual(got, ["RUN_STOPPED"])

    def test_a_pass_that_cannot_be_printed_is_said_to_be_committed(self):
        prepare, act = self.commands()["close PASS"]
        prepare()
        with patch.object(sr, "print", side_effect=lambda t, **k: (_ for _ in ()).throw(BrokenPipeError(32, "x")) if '"status": "PASS"' in t else None, create=True):
            self.assertEqual(act(), "PASS_COMMITTED_THEN_CANNOT_PRINT:BrokenPipeError")
        self.assertEqual(self.status_of("backup-proof"), "PASS")


class StopCommand(r18.Base):
    def test_one_registry_load_and_a_line_first(self):
        self.new_run(*BEFORE, begun="merge")
        self.stop_file.touch()
        order, loads, real = [], [], sr.registry_state
        ks = type(self.ks)
        with contextlib.ExitStack() as x:
            for name in ("get_key", "get_head", "get_dir", "get_stop", "get_registry", "get_onetime", "set_stop", "set_head"):
                f = getattr(ks, name)
                x.enter_context(patch.object(ks, name, lambda s, *a, f=f: order.append("key store") or f(s, *a)))
            x.enter_context(patch.object(sr, "registry_state", lambda k: loads.append(1) or real(k)))
            x.enter_context(patch.object(sr, "print", lambda *a, **k: order.append("line") if k.get("file") is sys.stderr else None, create=True))
            self.assertEqual(sr.main(["stop", "--run", str(self.run), "--plan", str(self.plan)]), 0)
        self.assertEqual((order[0], order.count("line"), len(loads)), ("line", 1, 1))
        self.assertLess(order.count("key store"), 20)

    def test_one_deadline_for_the_whole_command(self):
        """A key store that answers slowly: load, halt and the repair of a lost evidence claim together stay inside the total;
        typing is not counted; and no call is made outside a deadline."""
        names = [s["name"] for s in K.sitting_runner.STEPS]
        self.new_run(*names[:names.index("backup-proof")], begun="backup-proof")
        self.assertEqual(self.close("backup-proof", rs.att("backup-proof")), 0)
        rs.fresh_registry(self.ks, self.root)  # its claim is gone: `stop` writes it again
        self.stop_file.touch()
        clock, left, unbounded = [1000.0], [], []

        def confirm_typed(prompt):
            clock[0] += 10_000  # the operator reads
            return prompt.split('"')[1]
        ks = type(self.ks)
        with contextlib.ExitStack() as x:
            x.enter_context(patch.object(sr.time, "monotonic", lambda: clock[0]))
            x.enter_context(patch.object(sr.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s)))
            for name in ("get_key", "get_head", "get_dir", "get_stop", "get_registry", "get_onetime", "set_stop", "set_head", "set_registry"):
                f = getattr(ks, name)

                def slow(s, *a, f=f):
                    unbounded.append(sr._DEADLINE[0] is None)
                    rest = (sr._DEADLINE[0] or clock[0] + 99) - clock[0]
                    left.append(rest)
                    sr.need(rest > 0, "KEYSTORE_READ_FAILED")
                    clock[0] += min(4.0, rest)
                    return f(s, *a)
                x.enter_context(patch.object(ks, name, slow))
            x.enter_context(patch.object(sr.sys.stdin, "isatty", lambda: True, create=True))
            x.enter_context(patch.object(sr, "confirm", T.REAL_CONFIRM if hasattr(T, "REAL_CONFIRM") else CONFIRM))
            x.enter_context(patch("builtins.input", confirm_typed))
            began = clock[0]
            refused(sr.main, ["stop", "--run", str(self.run), "--plan", str(self.plan)])
        self.assertGreater(len(left), 10)
        self.assertEqual(sum(unbounded), 0)
        self.assertLessEqual((clock[0] - began) % 10_000, 61.0)
        self.assertLessEqual(max(left), 60.0)
        self.assertTrue(rs.stop_marker(self.root, self.run).exists())


CONFIRM = sr.confirm


class SittingOne(r11.Admission):
    """Every way sitting 1 can stop holding: the admission run is stopped too, durably, by every command that reads it."""

    def stops_with_it(self, how, act):
        self.bound(upto="capacity")
        target = self.run / {"STOP": "STOP", "leftover": ".new-" + "a" * 32}[how]
        target.write_bytes(b"{")
        if how == "leftover":  # a write that a crash cut off between the head and the link
            rid = json.loads((self.run / "manifest.json").read_text())["run_id"]
            self.ks.set_head(rid, "%d:%s:PASS" % (len(list(self.run.glob("rec-*.json"))) + 1, sr.sha(b"{")))
        if act == "status":
            self.assertEqual(self.call("status", run=self.d), 2)
        else:
            self.assertIsNotNone(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"))
            self.assertEqual(self.state().get("baseline"), "PASS")
            self.assertTrue(sr.load_chain(self.d, *sr.load_manifest(self.d)).stop_recorded)
        target.unlink()
        (self.d / "STOP").unlink(missing_ok=True)
        self.assertTrue(rs.stop_marker(self.root, self.d).exists())
        self.assertEqual((sr.status(self.d)["stopped"], sr.status(self.run)["stopped"]), (True, True))
        self.assertIsNotNone(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"))

    def test_a_stop_of_sitting_1_is_seen_before_its_lock_and_the_key_store(self):
        """rt-inquisitor p5: with sitting 1 busy, or the key store down, its STOP file is still seen, kept and named."""
        ks = type(self.ks)
        for how in ("busy", "busy, lands during the wait", "key store down"):
            for act in ("begin", "status"):
                rs.restart(self)
                self.bound(upto="capacity")
                stop, real = self.run / "STOP", sr.RunLock.__enter__

                def waited(lock):
                    if Path(lock.d) == self.run.resolve():  # noqa: B023
                        stop.touch()  # noqa: B023
                    return real(lock)  # noqa: B023
                with contextlib.ExitStack() as x:
                    x.enter_context(patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.0))
                    if how == "key store down":
                        own = json.loads((self.d / "manifest.json").read_text())["run_id"]
                        get = ks.get_key
                        x.enter_context(patch.object(ks, "get_key", lambda s, i, own=own, get=get: get(s, i) if i == own else sr.need(False, "KEYSTORE_READ_FAILED")))
                    else:
                        x.enter_context(sr.RunLock(self.run))
                    stop.touch() if "lands" not in how else x.enter_context(patch.object(sr.RunLock, "__enter__", waited))
                    if act == "status":
                        self.assertEqual(sr.status(self.d)["sitting1"], "BINDING_BROKEN:SITTING1_STOPPED", how)
                    else:
                        self.assertEqual(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"), "SITTING1_STOPPED", how)
                stop.unlink()
                for d in (self.run, self.d):
                    self.assertTrue(rs.stop_marker(self.root, d).exists(), (how, act))
                    self.assertEqual(sr.status(d)["stopped"], True, (how, act))

    def test_a_damaged_sitting_1_does_not(self):
        """Round 22: refused while it lasts, and nothing of it is left in either run."""
        self.bound(upto="capacity")
        for name in ("manifest.json", "rec-0003.json"):
            f = self.run / name
            data = f.read_bytes()
            f.write_bytes(b"{")
            self.assertRegex(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"), "^SITTING1_.*_MALFORMED$")
            st = sr.status(self.d)
            self.assertEqual((st["stopped"], st["sitting1"].split(":")[0]), ("UNKNOWN", "UNREADABLE"))
            f.write_bytes(data)
            self.assertEqual([(sr.status(d)["stopped"], rs.stop_marker(self.root, d).exists()) for d in (self.d, self.run)], [(False, False)] * 2)
        self.assertIsNone(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"))

    def test_a_locked_or_unanswered_sitting_1_does_not(self):
        self.bound(upto="capacity")
        with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.0), sr.RunLock(self.run):
            self.assertEqual(refused(self.adm, self.d, self.adm_plan, "begin", "capacity"), "SITTING1_LOCKED")
        with patch.object(sr, "sitting1_held", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
            st = sr.status(self.d)
        self.assertEqual((st["stopped"], st["sitting1"]), ("UNKNOWN", "UNREADABLE:KEYSTORE_READ_FAILED"))
        self.assertEqual(sr.status(self.d)["stopped"], False)


for _how in ("STOP", "leftover"):
    for _act in ("status", "begin"):
        setattr(SittingOne, "test_the_admission_run_stops_with_it_%s_%s" % (_how, _act),
                lambda self, how=_how, act=_act: self.stops_with_it(how, act))


if __name__ == "__main__":
    unittest.main()
