"""Round 22, item B (REDESIGN; K5, K8, K10, K17, K18, K29, K33): damage is no verdict. What the key store and the file names say of a stop or a crash is asked
before any file is judged by its contents, and everything of a run goes through its own directory. Synthetic data only."""
import collections
import contextlib
import errno
import io
import itertools
import json
import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import lost_runs as L  # noqa: E402
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402
import test_gate5_runner2_round21_dirs as dirs  # noqa: E402
from table_pins import K  # noqa: E402

refused, STEPS = r18.refused, landed.STEPS
BACK = "RUN_DIR_NOT_BOUND_TO_MANIFEST:PUT_THE_ORIGINAL_DIRECTORY_BACK_A_COPY_CANNOT_GO_ON"
HEX, LEFT = "a" * 64, ".new-" + "0" * 32


class WhoseDirectory(dirs.Swapped):
    """Rule 17: the directory's anchor in the key store says whose it is; its manifest may be missing, cut or empty."""

    def no_manifest(self):
        self.current_backup()
        (self.run / "manifest.json").unlink()

    def one_record(self):
        self.empty()
        shutil.copy(self.aside / "rec-0001.json", self.run)

    def cut_manifest(self):
        self.current_backup()
        f = self.run / "manifest.json"
        f.write_bytes(f.read_bytes()[:40])

    def empty_manifest(self):
        self.empty()
        (self.run / "manifest.json").touch()

    WAYS = {"a backup without its manifest": no_manifest, "one record only": one_record, "a manifest that is cut": cut_manifest, "an empty manifest": empty_manifest}

    def test_every_way_with_every_command_and_then_the_original(self):
        super().test_every_way_with_every_command_and_then_the_original(24)


for _n in [n for n in dir(dirs.Swapped) if n.startswith("test_") and n not in vars(WhoseDirectory)]:
    setattr(WhoseDirectory, _n, None)
del _n


class Erase(r18.Base):
    """Rule 27: whatever a run has of a stop, a FAIL or a crash, no damage to its files and items, nor putting some of them back, lets it go on."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(sr, "open_blockers", lambda n: []))
        self.enterContext(rs.parsed_once())
        self.enterContext(patch.object(sr, "retry_wait", lambda s: True))

    def open_step(self):
        self.new_run("baseline", begun="decisions")
        self.rid = json.loads((self.run / "manifest.json").read_text())["run_id"]

    def halted(self, cause):
        run = sr.open_run(self.run, self.plan)[0]
        sr.halt(run, "decisions", cause)

    def not_anchored(self):
        with patch.object(self.ks, "set_head", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")), patch.object(self.ks, "set_stop", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
            assert "STOP_NOT_ANCHORED" in refused(self.halted, "OPERATOR_FAIL")

    def crashed_after(self):
        """The head names a record whose prepared bytes were left behind (R22-Q1)."""
        (self.run / LEFT).write_bytes(b"the record that did not land")
        self.ks.set_head(self.rid, "4:%s:PASS" % sr.sha(b"the record that did not land"))

    STATES = {
        "a STOP file nobody looked at": lambda self: self.stop_file.touch(), "a STOP file that was seen": lambda self: (self.stop_file.touch(), self.status()),
        "stop": lambda self: self.halted("STOP_COMMAND"), "FAIL typed": lambda self: self.halted("OPERATOR_FAIL"), "a signal": lambda self: self.halted("SIGNAL"),
        "a fatal fact": lambda self: self.halted("RAILWAY_CONFIG_APPLY_USED"), "STOP_NOT_ANCHORED": not_anchored,
        "crash after the head": crashed_after}
    PAIRS = ("FAIL typed", "STOP_NOT_ANCHORED", "crash after the head")  # and the one-time step, below
    # The whole trace is one entry of the directory and no command has looked: whoever removes it by hand erases it (as before this round).
    EXCEPTIONS = {("a STOP file nobody looked at", "STOP")}

    def places(self):
        """name -> (read, write, delete) of every file and key-store item of the run."""
        out = {}

        def file(p):
            return (p.read_bytes, lambda b: p.write_bytes(b), p.unlink)

        def item(d, k):
            return (lambda: d[k], lambda v: d.__setitem__(k, v), lambda: d.pop(k))
        for p in sorted(self.run.iterdir()):
            out[p.name] = file(p)
        for i, p in enumerate((rs.stop_marker(self.root, self.run), self.root.resolve() / ".gate5-stops" / ("run-" + self.rid))):
            if p.exists():
                out["marker %d" % i] = file(p)
        out["the directory's anchor"] = item(self.ks.dirs, sr.dir_id(self.run))
        if self.rid in getattr(self.ks, "stops", {}):
            out["the latch"] = item(self.ks.stops, self.rid)
        return out

    def spoil(self, how, name, places):
        read, write, delete = places[name]
        if how == "gone":
            delete()
        elif how == "cut":
            data = read()
            write(data[:len(data) // 2])
        else:  # an older one: the record before it
            write((self.run / ("rec-%04d.json" % (int(name[4:8]) - 1))).read_bytes())

    def goes_on(self):
        """Whether any command that would go on with the run does."""
        did = [refused(self.call, "close", "decisions", "--result", "PASS"), refused(self.call, "begin", "decisions"), refused(self.call, "begin", "production-branch-repoint")]
        return [i for i, got in enumerate(did) if got is None]

    def ways(self, names, pairs):
        singles = [((h, n),) for n in names for h in ("gone", "cut", "older") if h != "older" or n > "rec-0001.json" and n.startswith("rec-")]
        yield from singles
        if pairs:
            for a, b in itertools.combinations(names, 2):
                for ha, hb in (("gone", "gone"), ("gone", "cut"), ("cut", "gone")):
                    yield (ha, a), (hb, b)

    def sweep(self, make, goes_on, pairs):
        """Every way of `ways`, with a look at the run before the damage, after it, or never; then one after the other put back. Returns the ways that went on."""
        again, bad, n = rs.once_made(self, make), set(), 0
        again()
        names = list(self.places())
        for way in self.ways(names, pairs):
            for look in ("never", "after", "before") if len(way) == 1 else ("never", "after"):
                again()
                if look == "before":
                    self.status()
                places = self.places()
                saved = {name: places[name][0]() for _, name in way}
                for how, name in way:
                    self.spoil(how, name, places)
                if look == "after":
                    self.status()
                went = goes_on()
                for name in saved:
                    if went:
                        break
                    places[name][1](saved[name])
                    went = goes_on()
                if went:
                    bad.add((*[x for x in way], look))
                n += 1
        return bad, n

    def test_no_damage_erases_a_stop_or_a_crash(self):
        total = 0
        for state, make in self.STATES.items():
            with self.subTest(state=state):
                def prepare(make=make):
                    self.open_step()
                    make(self)
                bad, n = self.sweep(prepare, self.goes_on, state in self.PAIRS)
                self.assertEqual(bad, {(("gone", name), look) for s, name in self.EXCEPTIONS if s == state for look in ("never", "after")})
                total += n
        self.assertGreater(total, 1100)

    def test_the_control_a_run_that_is_not_stopped_goes_on_when_all_is_back(self):
        """The same sweep on a run nothing has happened to: it goes on in the end, each time, and never while something is missing."""
        again = rs.once_made(self, self.open_step)
        again()
        for way in self.ways([n for n in self.places() if n != "rec-0003.json"], True):
            again()
            places = self.places()
            saved = {name: places[name][0]() for _, name in way}
            for how, name in way:
                self.spoil(how, name, places)
            self.assertEqual(self.goes_on(), [], way)
            self.assertEqual(self.status()[1]["stopped"], "UNKNOWN", way)
            for name, data in saved.items():
                places[name][1](data)
            self.assertIsNone(refused(self.call, "close", "decisions", "--result", "PASS"), way)

    def test_the_last_record_gone(self):
        """R22-Q1 (Andre 2026-12-24 08:54 PT): without the leftover of a crashed write it is a missing file: refused until the exact file is back. With it: a crash (R4-Q6 a)."""
        for left in (None, "of another write", "of this record"):
            self.open_step()
            last = self.run / "rec-0003.json"
            data = last.read_bytes()
            last.unlink()
            if left:
                (self.run / LEFT).write_bytes(data if left == "of this record" else data + b" ")
            crash = left == "of this record"
            st = self.status()[1]
            self.assertEqual((st["stopped"], st["chain"]), (True, "UNCOMMITTED_TAIL:INTENT_WITHOUT_RECORD") if crash else ("UNKNOWN", "INVALID:RECORD_MISSING"), left)
            self.assertEqual(rs.stop_marker(self.root, self.run).exists(), crash)
            if crash:  # a command that is refused leaves the proof where it is, until a STOP record has taken its place
                sr.open_run(self.run, self.plan)
                self.assertTrue((self.run / LEFT).exists())
            self.assertEqual(self.goes_on(), [])
            self.assertEqual((self.run / LEFT).exists(), False if crash else bool(left))
            last.write_bytes(data[:-1])
            self.assertEqual(self.goes_on(), [])
            last.write_bytes(data)  # the exact bytes
            self.assertIs(self.status()[1]["stopped"], crash)
            self.assertEqual(refused(self.call, "close", "decisions", "--result", "PASS") is None, not crash)

    def test_the_last_two_records_gone_are_no_crash(self):
        """No crash leaves that: damage, and with the files back the run goes on."""
        self.open_step()
        last = [self.run / "rec-0002.json", self.run / "rec-0003.json"]
        data = [p.read_bytes() for p in last]
        for p in last:
            p.unlink()
        self.assertEqual((self.status()[1]["chain"], self.status()[1]["stopped"]), ("INVALID:RECORD_MISSING", "UNKNOWN"))
        for p, b in zip(last, data):
            p.write_bytes(b)
        self.assertIsNone(refused(self.call, "close", "decisions", "--result", "PASS"))

    def test_damage_hides_no_trace_in_another_file(self):
        """Rule 20: the traces that are files only, with the manifest or a record damaged at the same time: one look marks the run."""
        for state in ("crash after the head", "STOP_NOT_ANCHORED"):
            for other in ("manifest.json", "rec-0001.json", "rec-0002.json"):
                self.open_step()
                self.STATES[state](self)
                for p in (self.stop_file, *(self.root / ".gate5-stops").glob("*")):
                    p.unlink(missing_ok=True)
                (self.run / other).write_bytes(b"{")
                st = self.status()[1]
                self.assertIs(st["stopped"], True, (state, other))
                self.assertIn("CHAIN", st["stop_held_by"])
                self.assertTrue(rs.stop_marker(self.root, self.run).exists())

    def test_the_key_store_alone_says_stopped(self):
        """Rule 18: the latch alone, and the head of a FAIL alone, with nothing readable in the directory."""
        for keep in ("latch", "head"):
            self.open_step()
            self.halted("OPERATOR_FAIL")
            for p in (self.stop_file, *(self.root / ".gate5-stops").glob("*"), *self.run.glob("rec-*.json")):
                p.unlink(missing_ok=True)
            (self.run / "manifest.json").write_bytes(b"")
            if keep == "latch":
                self.ks.set_head(self.rid, "3:%s:UNKNOWN" % HEX)
            else:
                self.ks.stops.clear()
            self.assertIs(self.status()[1]["stopped"], True, keep)
            self.assertTrue(rs.stop_marker(self.root, self.run).exists(), keep)


class OneTime(landed.Landed):
    """Rules 26 and 27 for a one-time step that is begun: no damage and no putting back starts it again, in this run or another one."""
    test_every_operator_step = test_decisions = None
    ways, spoil, places, sweep, status = Erase.ways, Erase.spoil, Erase.places, Erase.sweep, r18.Base.status

    def ready(self):
        self.fresh_run()
        self.history(*STEPS[:STEPS.index("secret-provision")])
        self.files = self.argv("secret-provision")
        with patch.object(sr, "run_writer_process", self.writer), self.fault("no answer to a look for STOP", True):
            refused(self.call, *self.files)  # the record and the latch are there, the writer got no GO
        self.assertEqual(self.status_of("secret-provision"), "UNKNOWN")
        self.rid = json.loads((self.run / "manifest.json").read_text())["run_id"]
        self.places_all, self.places = self.places, lambda: {n: p for n, p in self.places_all().items() if not n.startswith("rec-") or n[4:8] in ("0001", "%04d" % (int(self.last) - 1), self.last)}
        self.last = sorted(self.run.glob("rec-*.json"))[-1].name[4:8]

    def test_it_never_starts_again(self):
        started = []

        def goes_on():
            with patch.object(sr, "run_writer_process", lambda *a, **k: started.append(1)):
                return [] if refused(self.call, *self.files) is not None and not started else [1]

        def make():
            if hasattr(self, "places_all"):
                self.places = self.places_all
            self.ready()
        with rs.parsed_once():
            bad, n = self.sweep(make, goes_on, True)
        self.assertEqual((bad, started), (set(), []))
        self.assertGreater(n, 60)
        run = sr.types.SimpleNamespace(m={**sr.load_manifest(self.run)[0], "run_id": str(uuid.uuid4())}, ks=self.ks)
        self.assertEqual(refused(sr.onetime_free, run, "secret-provision"), "ONE_TIME_STEP_ALREADY_STARTED")  # another run of the project


class StopAlwaysWorks(r18.Base):
    """Rule 23 (K10, K33)."""

    def spoiled(self):
        d, reg = self.run, self.root / sr.REGISTRY_NAME
        return {"the manifest cut": lambda: (d / "manifest.json").write_bytes(b"{"), "the manifest gone": lambda: (d / "manifest.json").unlink(),
                "a record cut": lambda: (d / "rec-0002.json").write_bytes(b"{"), "a record gone": lambda: (d / "rec-0002.json").unlink(),
                "the directory's anchor gone": lambda: self.ks.dirs.pop(sr.dir_id(d)), "the key gone": lambda: self.ks.keys.clear(), "the head gone": lambda: self.ks.heads.clear(),
                "the registry gone": lambda: shutil.rmtree(reg), "a foreign file": lambda: (d / ".DS_Store").touch(), "the plan gone": self.plan.unlink}

    def test_in_every_state(self):
        for how in self.spoiled():
            with self.subTest(how=how):
                rs.restart(self)
                self.new_run("baseline", "decisions", "production-branch-repoint", begun="merge")
                by_id = rs.stop_marker(self.root, self.run, by_id=True)
                self.spoiled()[how]()
                typed, out = [], io.StringIO()
                with patch.object(sr, "confirm", typed.append), contextlib.redirect_stdout(out):
                    rc = sr.main(["stop", "--run", str(self.run)])
                self.assertEqual(rc, 0 if how in ("the registry gone", "the plan gone") else 3)  # round 26 (BLACKOUT-3): 0 only when the records stand too
                self.assertEqual([t.split()[0] for t in typed], ["STOP"])
                self.assertIn('"run": "STOPPED"', out.getvalue())
                st = self.status()[1]
                self.assertIs(st["stopped"], True)
                self.assertTrue(rs.stop_marker(self.root, self.run).exists() and by_id.exists() and self.stop_file.exists())

    goes_on = Erase.goes_on

    def typed_stop(self, d=None):
        typed, out = [], io.StringIO()
        with patch.object(sr, "confirm", typed.append), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = sr.main(["stop", "--run", str(d or self.run)])
        return rc, typed, json.loads(out.getvalue().splitlines()[-1])

    def test_the_key_store_does_not_answer(self):
        """L4: nothing says which run it is: the stop is of the path (its marker and the STOP file); the latch follows at the next look."""
        self.new_run("baseline")
        by_id = rs.stop_marker(self.root, self.run, by_id=True)
        with patch.object(self.ks, "get_dir", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
            rc, typed, said = self.typed_stop()
        self.assertEqual((rc, typed, said["held_by"]), (3, ["STOP " + rs.stop_marker(self.root, self.run).name[:8]], ["MARKER_OF_THIS_PATH", "STOP_FILE"]))
        self.assertEqual((self.stop_file.exists(), by_id.exists(), getattr(self.ks, "stops", {})), (True, False, {}))
        self.assertIs(self.status()[1]["stopped"], True)
        self.assertEqual((by_id.exists(), len(self.ks.stops)), (True, 1))
        self.new_run("baseline")
        (self.run / "manifest.json").unlink()  # nor does the directory
        with patch.object(self.ks, "get_dir", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
            self.assertEqual(self.typed_stop()[0], 3)  # round 23 (C4, N11): give it again
        self.assertIs(self.status()[1]["stopped"], True)

    def test_another_command_holds_the_run(self):
        """L4: exit status 3, the STOP is beside the running command; `stop` again writes the records (0). A mistyped phrase: nothing."""
        self.new_run("baseline", begun="decisions")
        with sr.RunLock(self.run):
            with patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(refused(sr.main, ["stop", "--run", str(self.run)]), "NOT_APPROVED")
            self.assertFalse(self.stop_file.exists() or rs.stop_marker(self.root, self.run).exists())
            rc, typed, said = self.typed_stop()
            self.assertEqual((rc, said["run"], said["held_by"]), (3, "STOPPING", ["MARKER", "KEY_STORE", "STOP_FILE"]))
            with patch.object(sr, "confirm", side_effect=sr.Interrupted(2)), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(refused(sr.main, ["stop", "--run", str(self.run)]), "THE_EARLIER_STOP_HOLDS:INTERRUPTED")  # round 25 (R24-S1): the stop typed above holds this proven run
        self.assertIs(self.status()[1]["stopped"], True)
        self.assertEqual(self.typed_stop()[0], 0)
        self.assertEqual((self.status_of("decisions"), self.goes_on()), ("FAIL", []))

    def test_the_running_command_halts(self):
        """`stop` typed in a second terminal while a close waits at its question."""
        prepare, act = self.commands()["close PASS"]
        prepare()
        got = []

        def confirm(phrase):
            got.append(self.typed_stop()[0])
        with patch.object(sr, "confirm", confirm):
            self.assertIsNotNone(act())
        self.assertEqual(got, [3])
        st = self.status()[1]
        self.assertEqual((st["stopped"], st["chain"], self.status_of("backup-proof")), (True, "VALID", "FAIL"))

    def test_the_directory_is_away(self):
        """L4: the latch and the markers from the key store's anchor; back again the run is stopped. A path no run was ever bound to refuses."""
        self.new_run("baseline", begun="decisions")
        by_id, aside = rs.stop_marker(self.root, self.run, by_id=True), self.root / "aside"
        self.run.rename(aside)
        rc, typed, said = self.typed_stop()
        self.assertEqual((rc, typed, said["held_by"]), (3, ["STOP " + by_id.name[4:12]], ["MARKER", "KEY_STORE"]))
        self.assertFalse(self.run.exists())
        aside.rename(self.run)
        self.assertIs(self.status()[1]["stopped"], True)
        self.assertEqual(self.goes_on(), [])
        with self.assertRaises(sr.Refused):
            self.typed_stop(self.root / "never")
        self.assertFalse(rs.stop_marker(self.root, self.root / "never").exists())

    def test_what_cannot_be_read(self):
        """L8, L13: a file that is a link to its own bytes, a cut key item: the typed stop needs none of them."""
        for how in ("manifest.json", "rec-0001.json", "the key"):
            self.new_run("baseline", begun="decisions")
            with contextlib.ExitStack() as x:
                if how == "the key":
                    x.enter_context(patch.object(self.ks, "get_key", side_effect=sr.Refused("KEYSTORE_KEY_INVALID")))
                else:
                    f = self.run / how
                    f.rename(self.root / "kept")
                    f.symlink_to(self.root / "kept")
                rc, typed, said = self.typed_stop()
                self.assertEqual((rc, said["held_by"]), (3, ["MARKER", "KEY_STORE", "STOP_FILE"]), how)
                self.assertIs(self.status()[1]["stopped"], True, how)
            (self.root / "kept").unlink(missing_ok=True)

    def test_the_plan_that_is_gone(self):
        """Every other command names the copy the run keeps, and with it the run goes on."""
        self.new_run()
        self.assertIsNone(refused(self.call, "init"))
        copy = self.run / "plan.json"
        self.assertEqual(copy.read_bytes(), self.plan.read_bytes())
        self.plan.unlink()
        with self.assertRaises(sr.Refused) as c:
            self.call("begin", "baseline")
        self.assertEqual((str(c.exception), c.exception.more[0]["a_copy_of_the_plan_of_this_run"]), ("PLAN_UNREADABLE", str(copy)))
        self.assertIsNone(refused(self.call, "begin", "baseline", plan=copy))

    def test_the_copy_is_the_plan_of_this_run(self):
        self.new_run("baseline")
        other = self.root / "other.json"
        other.write_bytes(self.plan.read_bytes() + b" ")
        (self.run / "plan.json").unlink(missing_ok=True)
        self.assertRegex(sr.keep_plan(self.run, other, sr.sha(self.plan.read_bytes())), "^NOT_WRITTEN:PLAN_CHANGED:")
        self.assertFalse((self.run / "plan.json").exists())

    def test_a_copy_that_cannot_be_kept(self):
        self.new_run()
        real, n = os.link, []

        def link(a, b):
            if str(b).endswith("plan.json"):
                n.append(1)
                raise OSError(errno.ENOSPC, "x")
            return real(a, b)
        with rs.disk(link=link):
            self.assertIsNone(refused(self.call, "init"))
        self.assertEqual(n, [1])
        self.assertIn("NOT_WRITTEN:OSError:KEEP_A_COPY_OF_THE_PLAN_YOURSELF", self.out.getvalue())
        self.assertEqual(self.status()[0], 0)


class SwapAtAnyCall(r18.Base):
    """Rule 24 (K29, rt-splitsecond t1): the directory is moved away and something else put in its place, at every call of a command to the disk or the key store."""

    @contextlib.contextmanager
    def swapping(self, at, fill):
        seen, aside = [0], self.root / "aside"

        def due():
            seen[0] += 1
            if seen[0] == at:
                self.run.rename(aside)
                if fill != "nothing":
                    self.run.mkdir(mode=0o700)
                    if fill == "a copy":
                        shutil.copytree(aside, self.run, dirs_exist_ok=True)

        def before(f):
            return lambda *a, **k: (due(), f(*a, **k))[1]
        # not rs.disk: the calls go to the system as the runner makes them, by name and descriptor
        with contextlib.ExitStack() as x:
            x.enter_context(patch.multiple(sr.os, open=before(os.open), link=before(os.link), lstat=before(os.lstat), unlink=before(os.unlink), listdir=before(os.listdir),
                                           stat=before(os.stat)))
            for n in ("get_key", "get_head", "get_dir", "get_stop", "get_registry", "set_head", "set_registry"):
                x.enter_context(patch.object(self.ks, n, before(getattr(self.ks, n))))
            yield seen
        if aside.exists():
            if self.run.exists():
                shutil.rmtree(self.run)
            aside.rename(self.run)

    def test_no_record_goes_elsewhere(self):
        ends = collections.Counter()
        for name in ("begin", "close PASS"):
            prepare, act = self.commands()[name]
            step = {"begin": "merge", "close PASS": "backup-proof"}[name]
            again = rs.once_made(self, prepare)
            again()
            with self.swapping(None, "nothing") as seen:
                self.assertIsNone(act())
            total = seen[0]
            self.assertGreater(total, 40)
            for fill in ("a copy", "an empty one", "nothing"):
                for at in range(1, total + 1, 2 if fill == "a copy" else 7):
                    again()
                    was = self.status_of(step)
                    with self.swapping(at, fill):
                        got = act()
                    st = self.status()[1]
                    self.assertEqual((st["chain"], st["stopped"]), ("VALID", False), (name, fill, at, got))
                    now = self.status_of(step)
                    ends[name, "done" if now != was else "refused"] += 1
                    if now == was:  # nothing happened: the same command again does it
                        self.assertIsNotNone(got)
                        self.assertIsNone(act(), (name, fill, at, got))
        self.assertGreater(min(ends.values()), 5)
        self.assertEqual(len(ends), 4)

    def test_at_the_question_it_refuses(self):
        """The directory is replaced while the typed question waits: no PASS, nothing recorded anywhere; with the original back the same close passes."""
        prepare, act = self.commands()["close PASS"]
        prepare()
        n, aside = len(list(self.run.glob("rec-*.json"))), self.root / "aside"

        def confirm(phrase):
            self.run.rename(aside)
            shutil.copytree(aside, self.run)
        with patch.object(sr, "confirm", confirm):
            self.assertEqual(act(), BACK)
        self.assertEqual([len(list(d.glob("rec-*.json"))) for d in (self.run, aside)], [n, n])
        shutil.rmtree(self.run)
        aside.rename(self.run)
        self.assertIsNone(act())

    def test_everything_of_a_locked_run_is_its_own(self):
        """Each way the runner reaches an entry, with another directory at the path."""
        self.new_run("baseline")
        first, aside = self.run / "rec-0001.json", self.root / "aside"
        data = first.read_bytes()
        with sr.RunLock(self.run):
            self.run.rename(aside)
            self.run.mkdir(mode=0o700)
            first.write_bytes(b"other")
            self.assertEqual(sr.bounded_read(first, 10 ** 6, "RECORD"), data)
            self.assertIn("rec-0002.json", sr.entries(self.run)[0])
            self.assertEqual((sr.exists(self.run / "rec-0002.json"), sr.is_kind(self.run / "rec-0002.json", sr.stat.S_ISREG)), (True, True))
            tmp = sr._tmp_with(self.run, b"x")
            sr.link(tmp, self.run / "y")
            self.assertEqual((sr.same_file(tmp, self.run / "y"), (aside / "y").read_bytes(), (self.run / "y").exists()), (True, b"x", False))
            sr._drop(tmp)
            sr.write_new(self.run / "STOP", {})
            self.assertEqual(((aside / tmp.name).exists(), (aside / "STOP").exists(), (self.run / "STOP").exists()), (False, True, False))
            synced = []
            with patch.object(sr.os, "fsync", lambda fd: synced.append(os.fstat(fd).st_ino)):
                sr.fsync_dir(self.run)
            self.assertEqual(synced, [aside.stat().st_ino])
        self.assertEqual(sr._HELD_DIRS, {})

    def test_a_python_without_it_begins_nothing(self):
        self.new_run()
        keys = dict(self.ks.keys)
        with patch.object(sr, "DIR_FD_WORKS", False):
            self.assertEqual(refused(self.call, "init"), "THIS_PYTHON_CANNOT_WORK_INSIDE_AN_OPEN_DIRECTORY")
        self.assertEqual((list(self.run.iterdir()), self.ks.keys), ([], keys))
        self.assertIs(sr.DIR_FD_WORKS, True)


class BeforeGo(landed.Landed):
    test_every_operator_step = test_decisions = None

    def test_before_go(self):
        """The writer writes its state by path: no GO while the path names another directory."""
        self.history(*STEPS[:STEPS.index("secret-provision")])
        argv, go = self.argv("secret-provision"), []

        def writer(args, timeout, on_ready=None):
            real = sr.stop_seen

            def seen(run, name, where, *a, **k):
                if where == "STOP_SEEN_BEFORE_GO":
                    self.run.rename(self.root / "aside")
                    self.run.mkdir(mode=0o700)
                return real(run, name, where, *a, **k)
            with patch.object(sr, "stop_seen", seen):
                go.append(on_ready(1))
        with patch.object(sr, "run_writer_process", writer):
            self.assertIn(BACK, refused(self.call, *argv))
        self.assertEqual(go, [])

    def test_a_state_file_written_elsewhere(self):
        """The directory is replaced while the writer runs: that the run's own has no state file is no answer; the step stays open."""
        self.history(*STEPS[:STEPS.index("secret-provision")])
        aside = self.root / "aside"

        def writer(args, timeout, on_ready=None):
            on_ready(len(landed.T.WRITER_NAMES))
            self.run.rename(aside)
            self.run.mkdir(mode=0o700)
            return self.writer(args, timeout, lambda n: None)  # by path, as the real one does
        with patch.object(sr, "run_writer_process", writer):
            refused(self.call, *self.argv("secret-provision"))
        found = self.run / "writer-state.json"
        data = found.read_bytes()
        shutil.rmtree(self.run)
        aside.rename(self.run)
        self.assertEqual((self.status_of("secret-provision"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))
        found.write_bytes(data)
        self.assertIsNone(refused(self.call, "close", "secret-provision", "--result", "PASS"))

    def test_a_close_by_hand_asks_the_same(self):
        self.history(*STEPS[:STEPS.index("secret-provision")])
        rs.chain_begin(self.run, self.plan, "secret-provision")
        real, aside = sr.exists, self.root / "aside"

        def exists(p):
            if str(p).endswith("writer-state.json") and not aside.exists():
                self.run.rename(aside)
                self.run.mkdir(mode=0o700)
            return real(p)
        with patch.object(sr, "exists", exists):
            self.assertEqual(refused(self.call, "close", "secret-provision", "--result", "PASS"), "WRITER_STATE_UNREADABLE")
        shutil.rmtree(self.run)
        aside.rename(self.run)
        self.assertEqual((self.status_of("secret-provision"), sr.status(self.run)["stopped"]), ("UNKNOWN", False))


class NewRunAfterAReset(r18.Base):
    """Rule 25 (K18)."""

    def test_before_anything_is_written(self):
        for claimed, way in (("merge", True), ("secret-provision", False), ("compliance-commission", False), (None, False)):
            with self.subTest(claimed=claimed):
                rs.restart(self)
                reg = self.root / sr.REGISTRY_NAME
                for i, step in enumerate(("baseline", "decisions", claimed or "merge")):
                    sr.claim_evidence("%064x" % (i + 7), "another-run", step, self.ks)
                if claimed is None:
                    (reg / ("%064x" % 7)).write_text("{")
                for items in (self.ks.keys, self.ks.heads, self.ks.dirs, self.ks.registry):
                    items.clear()  # the keychain was reset
                before = {f.name: f.read_bytes() for f in reg.iterdir()}
                self.new_run_dir()
                for argv in (("init",), ("begin", "baseline")):
                    with self.assertRaises(sr.Refused) as c:
                        self.call(*argv)
                    self.assertRegex(str(c.exception), "^EVIDENCE_(REGISTRY_UNANCHORED|MARKER_MALFORMED):NOTHING_WAS_WRITTEN$")
                    said = c.exception.more[0]
                    self.assertEqual("put this directory away" in said["how"], way)
                    self.assertEqual("do not remove anything. Contact the coordinator" in said["how"], not way)
                    self.assertEqual(said["directory"], str(reg.resolve()))
                self.assertEqual((list(self.run.iterdir()), self.ks.keys, self.ks.dirs, {f.name: f.read_bytes() for f in reg.iterdir()}), ([], {}, {}, before))
                self.assertIsNot(self.status()[1]["stopped"], True)
                if way:
                    reg.rename(self.root / "put-away")
                    self.assertIsNone(refused(self.call, "init"))
                    self.assertIsNone(refused(self.call, "begin", "baseline"))

    def new_run_dir(self):
        self.run = self.root / ("run-" + uuid.uuid4().hex[:8])
        self.run.mkdir(mode=0o700)

    def test_a_registry_that_is_gone_or_older_offers_no_way(self):
        sr.claim_evidence("%064x" % 7, "another-run", "baseline", self.ks)
        shutil.rmtree(self.root / sr.REGISTRY_NAME)
        self.new_run_dir()
        with self.assertRaises(sr.Refused) as c:
            self.call("init")
        self.assertEqual(str(c.exception), "EVIDENCE_REGISTRY_MISSING:NOTHING_WAS_WRITTEN")
        self.assertIn("do not remove anything", c.exception.more[0]["how"])


class LostRows(unittest.TestCase):
    """Rule 43."""

    def test_the_rows_and_the_causes_name_each_other(self):
        self.assertEqual(set(L.CAUSES) | set(L.ASKED_FOR), set(K.sitting_runner.ENDS))
        self.assertEqual(sorted({n for rows in L.CAUSES.values() for n in rows} | set(L.NO_CAUSE)), list(range(1, len(L.LOST_RUNS) + 1)))
        self.assertEqual({n for rows in L.CAUSES.values() for n in rows} & set(L.NO_CAUSE), set())

    def test_every_row_names_a_test_that_exists(self):
        for what, test in L.LOST_RUNS:
            module, cls, name = test.rsplit(".", 2)
            self.assertTrue(callable(getattr(getattr(__import__(module), cls), name, None)), what)


if __name__ == "__main__":
    unittest.main()
