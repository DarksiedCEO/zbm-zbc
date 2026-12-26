"""Round 22, the follow-up of item B (L1-L18): a durable stop needs proof bound to this very run; a file that is missing ends nothing (R22-Q1, Andre 2026-12-24
08:54 PT); a one-time step gets its go-ahead once, whatever is put back or taken away. The repros of the early attackers are cases here. Synthetic data only."""
import ast
import collections
import contextlib
import copy
import datetime as dt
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
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_ends as ends  # noqa: E402
import test_gate5_runner2_round20_landed as landed  # noqa: E402
import test_gate5_runner2_round22_state as state  # noqa: E402

refused, STEPS = r18.refused, landed.STEPS
LOST, GONE = "ONE_TIME_LATCH_LOST:", "ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE:"

# Every call that writes a stop down (a marker, the latch), and its proof. a: a person said it, for the run the anchor of this path names. b: the key store says it of that run.
# c: a file this run's key or its head proves. d: this very process did or read it, for a run it loaded and verified. look: it writes only when a marker or a STOP file is there (a).
PROOF = {
    ("stop_sighted", "_key_store_first"): ["b: the head is a STOP or FAIL", "c: own_end, unlanded", "look"], ("stop_sighted", "sitting1_is_stopped"): ["look, for every owner"], ("stop_sighted", "latch_read"): ["b: the latch"],
    ("stop_sighted", "load_chain"): ["c: every record by its HMAC, the head"], ("stop_sighted", "status.look"): ["look; found: what the callers above proved"],
    ("stop_sighted", "stop_without_the_records"): ["a: the typed stop"], ("stop_sighted", "Run.sighted"): ["its callers, below"],
    ("stop_sighted", "sitting1_seen_stopped"): ["look"], ("stop_sighted", "_sitting1_read"): ["look"], ("stop_sighted", "stop_seen_unbound"): ["look"],
    ("stop_sighted", "Command.__enter__"): ["look", "look", "look"], ("stop_sighted", "Command.__exit__"): ["look"], ("stop_sighted", "sitting1_goes_on"): ["look"],
    ("stop_sighted", "StopWatch.look"): ["look"], ("stop_sighted", "left_the_question"): ["look, for proven owners only"],
    ("sighted", "Run.stopped"): ["look"], ("sighted", "Run.append"): ["look"], ("sighted", "Run._commit"): ["look"], ("sighted", "stop_seen"): ["look"],
    ("sighted", "_stop"): ["look", "a: the typed stop"], ("sighted", "_close_locked"): ["a: the typed FAIL"], ("sighted", "halt"): ["its callers, below"],
    ("set_stop", "latches"): ["what stop_sighted held it for"], ("set_stop", "latch_stop"): ["halt"], ("_mark_stop", "stop_sighted"): ["the one place"],
    ("halt", "Run.append"): ["a: STOP seen"], ("halt", "Run._commit"): ["a: STOP seen", "d: the link reported an error after it was made"], ("halt", "stop_seen"): ["a, b or c: seen"],
    ("halt", "sitting1_bound.__enter__"): ["a, b or c of sitting 1, which this run's manifest binds"], ("halt", "sitting1_goes_on"): ["a or b of sitting 1, which this run's manifest binds"],
    ("halt", "end_or_leave"): ["d: a signal, a record announced and not in place, a writer released and not finished"], ("halt", "guard_doubt"): ["a: the typed phrase, about the guard it read"],
    ("halt", "_stop"): ["a: the typed stop"], ("halt", "_run_writer"): ["a: STOP seen", "d: the writer it started wrote a state without GO"],
    ("halt", "_close_locked"): ["a: the typed FAIL; d: the writer it released did not finish"]}


class WhoWritesAStop(unittest.TestCase):
    maxDiff = None

    def test_every_call_has_its_proof(self):
        got = collections.Counter()
        for n, where in ends.nodes():
            if isinstance(n, ast.Call):
                f = getattr(n.func, "id", getattr(n.func, "attr", ""))
                if f in ("stop_sighted", "sighted", "set_stop", "_mark_stop", "halt"):
                    got[f, where] += 1
        self.assertEqual({k: v for k, v in got.items() if k[1] != "MacKeychain.set_stop"}, {k: len(v) for k, v in PROOF.items()})

    def test_who_the_owners_are_comes_from_one_function(self):
        """Round 23 (N12): `who` is what owners() answered, a loaded run at its own place, or the run an admission run's verified manifest binds; `of` picks one of them."""
        who, made = set(), set()
        for n, where in ends.nodes():
            name = getattr(n.func, "id", "") if isinstance(n, ast.Call) else ""
            who |= {(where, ast.unparse(k.value)) for k in n.keywords if k.arg == "who"} if name == "stop_sighted" else set()
            if name in ("Owners", "owners", "own_run"):
                made.add((where, name))
        self.assertEqual(who, {("_key_store_first", "who"), ("latch_read", "who"), ("Run.sighted", "self.own_place()"), ("status.look", "here[0]"),
                               ("sitting1_is_stopped", "who"), ("sitting1_goes_on", "who"), ("stop_without_the_records", "who"),
                               ("left_the_question", "who")})  # round 25: what stop_without_the_records got from owners()
        self.assertEqual(made, {("", "Owners"), ("owners", "Owners"), ("owners", "own_run"), ("Run.own_place", "Owners"), ("sitting1_goes_on", "Owners"), ("directories_of", "owners"), ("doubts_of_sitting1", "owners"), ("sitting1_is_stopped", "Owners"),
                                ("sitting1_is_stopped", "owners"), ("_key_store_first", "owners"), ("status", "owners"), ("stop_without_the_records", "owners")})


class UnderAnotherName(r18.Base):
    """rt-labyrinth r_stop (round 19): the run's own directory, renamed, with a STOP file in it: what `status` and `stop` say is held there holds the run."""

    def looked_at(self, make, act):
        """A look at the run's directory (or a copy of it) elsewhere, with a STOP file; then everything as it was. (what it said, what the run says)."""
        self.new_run("baseline")
        away = self.root / "away"
        shutil.rmtree(away, ignore_errors=True)
        make(self.run, away)
        (away / "STOP").touch()
        said = act(away)
        (away / "STOP").unlink()
        if not self.run.exists():
            away.rename(self.run)
        return said, sr.status(self.run)["stopped"], refused(self.call, "begin", "decisions") if act is not self.typed_stop else None

    @staticmethod
    def renamed(run, away):
        run.rename(away)

    @staticmethod
    def what_status_says(d):
        st = sr.status(d)
        UnderAnotherName.advice = st.get("this_path_only", "")
        return st["stopped"], st["chain"], st["stop_held_by"]

    @staticmethod
    def typed_stop(d):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), patch.object(sr, "confirm", lambda phrase: None):
            try:
                return sr.stop(d)
            except sr.Refused as e:
                return str(e)

    def marks(self):
        d = self.root / ".gate5-stops"
        return sorted(p.name for p in d.iterdir()) if d.exists() else []

    def rid(self):
        return json.loads((self.run / "manifest.json").read_text())["run_id"]

    def test_the_same_directory(self):
        """(a): held by the key store, whoever removes the file."""
        said, stopped, begin = self.looked_at(self.renamed, self.what_status_says)
        self.assertEqual(said, (True, "INVALID:RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR", ["STOP_FILE", "MARKER", "KEY_STORE"]))
        self.assertEqual((stopped, begin, self.ks.get_stop(self.rid())), (True, "RUN_STOPPED", "STOP"))
        said, stopped, _ = self.looked_at(self.renamed, self.typed_stop)
        self.assertEqual((said, stopped, self.ks.get_stop(self.rid())), ("STOPPING", True, "STOP"))  # round 26: it holds; its records cannot be written there

    def test_with_a_record_that_ends_it(self):
        """(a): a run ended by its operator, its latch and its markers gone: the look under another name finds the records' word and keeps it."""
        self.new_run("baseline", begun="decisions")
        self.assertIsNone(refused(self.call, "close", "decisions", "--result", "FAIL"))
        rid = self.rid()
        shutil.rmtree(self.root / ".gate5-stops")
        for kept in vars(self.ks).values():  # the latch, wherever this key store keeps it
            if type(kept) is dict and kept.get(rid) == "STOP":
                del kept[rid]
        self.assertIsNone(self.ks.get_stop(rid))
        (self.run / "STOP").unlink(missing_ok=True)
        away = self.root / "ended"
        self.run.rename(away)
        said = self.what_status_says(away)
        self.assertEqual((said[0], self.ks.get_stop(rid)), (True, "STOP"))
        away.rename(self.run)
        self.assertIs(sr.status(self.run)["stopped"], True)

    def test_the_file_still_there_when_it_comes_back(self):
        """(e): nobody looked while it was away."""
        self.new_run("baseline")
        self.run.rename(self.root / "elsewhere")
        (self.root / "elsewhere/STOP").touch()
        (self.root / "elsewhere").rename(self.run)
        self.assertEqual(refused(self.call, "begin", "decisions"), "RUN_STOPPED")
        self.stop_file.unlink()
        self.assertEqual(refused(self.call, "begin", "decisions"), "RUN_STOPPED")

    def test_a_move_alone_ends_nothing(self):
        """(b)."""
        self.new_run("baseline")
        away = self.root / "moved"
        self.run.rename(away)
        self.assertEqual(self.what_status_says(away), ("UNKNOWN", "INVALID:RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR", []))
        self.assertIsNotNone(refused(self.call, "begin", "decisions", run=away))
        self.assertIsNotNone(refused(self.call, "close", "baseline", "--result", "FAIL", run=away))
        away.rename(self.run)
        self.assertEqual((self.marks(), self.ks.get_stop(self.rid()), sr.status(self.run)["stopped"]), ([], None, False))
        self.assertIsNone(refused(self.call, "begin", "decisions"))

    def test_a_copy_stops_nothing_but_itself(self):
        """(c): another inode, at another path, and at the run's own path."""
        for act in (self.what_status_says, self.typed_stop):
            said, stopped, _ = self.looked_at(shutil.copytree, act)
            self.assertEqual(said if type(said) is str else said[0], "NOT_FOR_EVERY_RUN" if act == self.what_status_says else "THIS_IS_A_COPY_OF_A_RUN_DIRECTORY:NO_RUN_WAS_STOPPED")  # round 23 (N28)
            self.assertIs(stopped, False)
            self.assertNotIn("run-" + self.rid(), self.marks())
        self.new_run("baseline", begun="decisions")
        self.assertIsNone(refused(self.call, "close", "decisions", "--result", "FAIL"))
        ended = self.run
        self.new_run("baseline")
        other = self.root / "aside"
        self.run.rename(other)
        shutil.copytree(ended, self.run, ignore=shutil.ignore_patterns("STOP"))  # an ended run's files at the path of this one (a STOP file there is an order for this path, L2)
        self.what_status_says(self.run)
        shutil.rmtree(self.run)
        other.rename(self.run)
        self.assertIs(sr.status(self.run)["stopped"], False)

    def test_two_directories_swapped(self):
        """(c): one of them ended; a look at both; swapped back."""
        self.new_run("baseline")
        goes_on = self.run
        self.new_run("baseline", begun="decisions")
        self.assertIsNone(refused(self.call, "close", "decisions", "--result", "FAIL"))
        ended, third = self.run, self.root / "third"

        def swap():
            goes_on.rename(third)
            ended.rename(goes_on)
            third.rename(ended)
        (ended / "STOP").unlink(missing_ok=True)
        swap()
        for d in (goes_on, ended):
            self.what_status_says(d)
        swap()
        self.assertEqual((sr.status(goes_on)["stopped"], sr.status(ended)["stopped"]), (False, True))

    def test_no_answer_claims_nothing(self):
        """(d): what the screen says is held is what holds afterwards."""
        def silent(*a):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        for what, held, after in (("get_dir", ["STOP_FILE", "MARKER_OF_THIS_PATH"], False), ("get_key", ["STOP_FILE", "MARKER_OF_THIS_PATH"], False)):
            def look(d, what=what):
                with patch.object(self.ks, what, silent):
                    return self.what_status_says(d)
            said, stopped, _ = self.looked_at(self.renamed, look)
            self.assertEqual((said[0], said[2], stopped), ("NOT_FOR_EVERY_RUN", held, after), what)  # round 23 (C4): whose directory this is could not be asked
            self.assertIn("this stop holds for this path only. Leave the STOP file where it is", self.advice)
            self.new_run("baseline")  # in place the path's marker is enough
            self.stop_file.touch()
            self.assertEqual(look(self.run)[2], held if what == "get_dir" else ["STOP_FILE", "MARKER", "KEY_STORE"])
            self.stop_file.unlink()
            self.assertIs(sr.status(self.run)["stopped"], True)
        self.new_run()  # before init
        self.stop_file.touch()
        self.assertEqual(self.what_status_says(self.run)[::2], (True, ["STOP_FILE", "MARKER_OF_THIS_PATH"]))
        self.assertIn("this path only", self.advice)
        self.new_run("baseline")
        self.stop_file.touch()
        self.assertEqual((self.what_status_says(self.run)[2], self.advice), (["STOP_FILE", "MARKER", "KEY_STORE"], ""))

    def test_without_the_key_or_the_anchor_nothing_is_proven(self):
        """The manifest of nobody, of a run the key store does not know, and one whose own path is anchored to another directory."""
        def forged(run, away):
            run.rename(away)
            m = json.loads((away / "manifest.json").read_text())
            (away / "manifest.json").write_text(json.dumps({**m, "hmac": "0" * 64}))
        self.new_run("baseline")
        run_id = json.loads((self.run / "manifest.json").read_text())["run_id"]
        forged(self.run, self.root / "away")
        (self.root / "away/STOP").touch()
        self.what_status_says(self.root / "away")
        self.assertFalse((self.root / ".gate5-stops" / ("run-" + run_id)).exists())
        self.new_run("baseline")
        run_id = json.loads((self.run / "manifest.json").read_text())["run_id"]
        key = sr.dir_id(self.run)
        self.ks.dirs[key] = self.ks.dirs[key].rsplit(":", 1)[0] + ":1"
        shutil.rmtree(self.root / "away")
        self.run.rename(self.root / "away")
        (self.root / "away/STOP").touch()
        self.what_status_says(self.root / "away")
        self.assertFalse((self.root / ".gate5-stops" / ("run-" + run_id)).exists())


class Two(r11.Admission):
    """Sitting 1 complete and an admission run, by the real commands (rt-labyrinth r1, r3)."""

    def world(self):
        rs.restart(self)
        self.run = self.root / "sitting1"
        self.run.mkdir(mode=0o700)
        ids = self.complete_sitting1()
        plan, _ = self.admission_plan(ids)
        adm = self.root / "admission"
        adm.mkdir(mode=0o700)
        self.init_adm(plan, adm, self.run)
        return self.run, adm, plan

    def stopped(self, d):
        return sr.status(d)["stopped"]

    def marks(self):
        d = self.root / ".gate5-stops"
        return sorted(p.name for p in d.iterdir()) if d.exists() else []

    def test_files_of_another_run_stop_nobody(self):
        """L5: sitting 1's files copied over those of the admission run, one look, put right again. Also when sitting 1 is stopped: only sitting 1 is."""
        for one_is_stopped in (False, True):
            one, adm, plan = self.world()
            own = {f.name: f.read_bytes() for f in adm.iterdir()}
            if one_is_stopped:
                (one / "STOP").touch()
                self.assertIs(self.stopped(one), True)
                (one / "STOP").unlink()
            before = self.marks()
            for f in one.iterdir():
                shutil.copy2(f, adm)
            self.assertEqual(self.stopped(adm), "UNKNOWN")
            self.assertIsNotNone(refused(self.adm, adm, plan, "begin", "baseline"))
            self.assertEqual(self.marks(), before)
            for f in adm.iterdir():
                f.unlink() if f.name not in own else f.write_bytes(own[f.name])
            self.assertEqual((sr.load_chain(adm, *sr.load_manifest(adm)).stopped, self.stopped(one)), (False, one_is_stopped))

    def test_stop_names_the_run_it_stops(self):
        """L6: the admission run's manifest replaced by sitting 1's; `stop` for the admission run."""
        one, adm, plan = self.world()
        ids = {d: json.loads((d / "manifest.json").read_text())["run_id"] for d in (one, adm)}
        shutil.copy2(one / "manifest.json", adm)
        typed = []
        with patch.object(sr, "confirm", typed.append), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sr.main(["stop", "--run", str(adm)]), 3)
        self.assertEqual(typed, ["STOP " + ids[adm][:8]])
        self.assertNotIn(ids[one], out.getvalue())
        self.assertEqual((self.stopped(one), self.stopped(adm)), (False, True))


class Proof(r18.Base):
    """Only this run's own files and items say something about it."""
    places, spoil, goes_on = state.Erase.places, state.Erase.spoil, state.Erase.goes_on

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(sr, "open_blockers", lambda n: []))
        self.enterContext(patch.object(sr, "retry_wait", lambda s: True))

    def fresh(self, begun="decisions"):
        self.new_run("baseline", begun=begun)
        self.rid = json.loads((self.run / "manifest.json").read_text())["run_id"]

    def assertNothingHappened(self, note):
        self.assertFalse(rs.stop_marker(self.root, self.run).exists(), note)
        self.assertEqual((self.status()[1]["stopped"], self.status()[0]), (False, 0), note)
        self.assertIsNone(refused(self.call, "close", "decisions", "--result", "PASS"), note)

    def test_a_record_past_the_head_that_is_not_this_runs(self):
        """L7: another run's record, an empty file, a link, one past the head. Round 28: nobody is told to move or delete it (it may be all that is left of a step); where the coordinator proved it foreign and it is gone, the run goes on."""
        self.new_run("baseline", "decisions", "production-branch-repoint")
        other = (self.run / "rec-0004.json").read_bytes()
        for what in ("another run's", "empty", "a link"):
            self.fresh()
            f = self.run / "rec-0004.json"
            f.symlink_to("nowhere") if what == "a link" else f.write_bytes(other if what.startswith("another") else b"")
            st = self.status()[1]
            self.assertEqual(st["stopped"], "UNKNOWN", what)
            self.assertIn("do not delete it" if what == "a link" else "take nothing away", json.dumps(st.get("repair", "do not delete it, take nothing away")))
            f.unlink()
            self.assertNothingHappened(what)

    def test_a_key_store_that_is_older(self):
        """L10: the head one or two writes behind its files, each status the last record can have: refused, no file is to be removed, and with the newest head it goes on."""
        for begun, back in (("decisions", 1), ("decisions", 2), (None, 1)):
            self.fresh(begun)
            now, recs = self.ks.heads[self.rid], sorted(self.run.glob("rec-*.json"))
            data = recs[-1 - back].read_bytes() if len(recs) > back else None
            self.ks.heads[self.rid] = "%d:%s:%s" % (len(recs) - back, sr.sha(data), json.loads(data)["status"])
            st = self.status()[1]
            self.assertEqual(st["stopped"], "UNKNOWN")
            said = json.dumps(st["repair"])
            behind = ", ".join(f.name for f in recs[-back:])
            for words in ("keep all of them", "names record %d as the last one" % (len(recs) - back), "does not know yet: %s\"" % behind, "ut nothing back and take nothing away", "`stop`"):
                self.assertIn(words, said)
            for words in ("remove", "delete", "Move"):
                self.assertNotIn(words, said)
            self.assertEqual(self.goes_on(), [])
            self.ks.heads[self.rid] = now
            self.assertFalse(rs.stop_marker(self.root, self.run).exists())
            self.assertEqual(self.status()[1]["stopped"], False)
        for ending in ("STOP", "FAIL"):  # the control: a STOP or FAIL of this run past the head is one
            self.fresh()
            self.halted(ending)
            shutil.rmtree(self.root / ".gate5-stops")
            self.stop_file.unlink()
            self.ks.stops.clear()
            data = (self.run / "rec-0003.json").read_bytes()
            self.ks.heads[self.rid] = "3:%s:UNKNOWN" % sr.sha(data)
            self.assertIs(self.status()[1]["stopped"], True, ending)
            self.assertTrue(rs.stop_marker(self.root, self.run).exists())

    def halted(self, ending):
        sr.halt(sr.open_run(self.run, self.plan)[0], "decisions", "OPERATOR_FAIL")
        if ending == "STOP":
            sorted(self.run.glob("rec-*.json"))[-1].unlink()

    def test_the_leftover_of_init(self):
        """L11: init killed between the link of the manifest and the removal of its second name; later the manifest is lost, looked at, and put back."""
        self.new_run()
        with patch.object(sr, "_drop", side_effect=SystemExit(9)), contextlib.suppress(SystemExit):
            self.call("init")
        left = list(self.run.glob(".tmp-*"))
        self.assertEqual(len(left), 1)
        self.assertEqual(self.status()[1]["stopped"], False)
        m = self.run / "manifest.json"
        data = m.read_bytes()
        m.unlink()
        self.assertIsNot(self.status()[1]["stopped"], True)
        m.write_bytes(data)
        self.assertIsNone(refused(self.call, "begin", "baseline"))
        self.assertEqual(list(self.run.glob(".tmp-*")), [])

    def test_the_writers_leftover_says_nothing(self):
        self.fresh()
        left = self.run / (".tmp-writer-" + "0" * 16)
        left.write_text("{")
        self.assertNothingHappened("the writer's")
        self.assertTrue(left.exists())  # it may be the file of a writer that still runs

    def test_a_look_marks_what_a_record_proves(self):
        """L12: STOP typed while neither the key store nor the disk takes a stop: only the STOP record holds it. Then an item of the run is gone and one look is taken."""
        for item in ("dirs", "a cut anchor", "heads", None):
            self.fresh()
            with patch.object(self.ks, "set_head", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")), patch.object(self.ks, "set_stop", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")), \
                    patch.object(sr, "_mark_stop", lambda *a: False), patch.object(sr, "write_stop", lambda *a: False):
                self.assertIn("STOP_NOT_ANCHORED", refused(sr.halt, sr.open_run(self.run, self.plan)[0], "decisions", "OPERATOR_FAIL"))
            rec = sorted(self.run.glob("rec-*.json"))[-1]
            if item:
                items, key = self.ks.heads if item == "heads" else self.ks.dirs, self.rid if item == "heads" else sr.dir_id(self.run)
                kept = items.pop(key)
                if item == "a cut anchor":
                    items[key] = kept[:20]
            self.assertIs(self.status()[1]["stopped"], True, item)
            rec.unlink()
            if item:
                items[key] = kept
            self.assertIs(self.status()[1]["stopped"], True, item)
            self.assertEqual(self.goes_on(), [])

    def test_one_look_reaches_the_key_store(self):
        """L1: a stop held by the STOP file alone, with the manifest gone, cut or whole, and one status. Then the directory and the markers go back together to before it."""
        for how in ("gone", "cut", None):
            self.fresh()
            saved = {f.name: f.read_bytes() for f in self.run.iterdir()}
            self.stop_file.touch()
            if how:
                self.spoil(how, "manifest.json", self.places())
            self.assertIs(self.status()[1]["stopped"], True)
            self.assertEqual(self.ks.stops.get(self.rid), "STOP")
            shutil.rmtree(self.root / ".gate5-stops")
            for f in self.run.iterdir():
                f.unlink()
            for n, b in saved.items():
                (self.run / n).write_bytes(b)
            self.assertIs(self.status()[1]["stopped"], True, how)
            self.assertEqual(self.goes_on(), [])

    def test_every_damaged_file_is_named_at_once(self):
        """L3 (rt-splitsecond p2, rt-labyrinth r2): whatever is missing or damaged; put back one after the other with a look after each, the run goes on in the end."""
        for gone, cut in ((("rec-0003.json", "rec-0002.json"), ()), (("rec-0001.json", "rec-0003.json"), ()), (("manifest.json",), ("rec-0002.json",)), (("rec-0003.json",), ("rec-0001.json",))):
            self.fresh()
            data = {n: (self.run / n).read_bytes() for n in (*gone, *cut)}
            for n in gone:
                (self.run / n).unlink()
            for n in cut:
                (self.run / n).write_bytes(data[n][:9])
            with self.assertRaises(sr.Refused) as c:
                self.call("close", "decisions", "--result", "PASS")
            self.assertEqual({x["file"]: x["it_is"] for x in c.exception.more if "file" in x}, {**dict.fromkeys(gone, "missing"), **dict.fromkeys(cut, "not what the runner wrote")})
            self.assertIn("put nothing back and take nothing away", c.exception.more[-1]["how"])  # round 27: no order; the exact bytes are still taken
            for n, b in data.items():
                self.assertEqual(self.status()[1]["stopped"], "UNKNOWN")
                (self.run / n).write_bytes(b)
            self.assertNothingHappened((gone, cut))

    def test_stop_at_the_path_and_in_the_directory(self):
        """L2: a copy stands at the path of a locked run: the operator's STOP counts in the run's own directory and at the path."""
        for where in ("path", "own"):
            self.fresh()
            aside = self.root / "aside"
            with sr.RunLock(self.run):
                self.run.rename(aside)
                shutil.copytree(aside, self.run)
                self.assertIsNone(sr.stop_sighted(self.run, "x"))
                (self.stop_file if where == "path" else aside / "STOP").touch()
                self.assertEqual(sr.stop_sighted(self.run, "x").layers, ("STOP_FILE", "MARKER"))
            shutil.rmtree(self.run)
            aside.rename(self.run)
            self.assertIs(self.status()[1]["stopped"], True, where)

    def test_a_close_with_the_stop_at_the_path(self):
        """L2, by the real close (p1): the STOP lands on the copy at the question, or right after the head: no PASS stands."""
        for when in ("at the question", "after the head"):
            prepare, act = self.commands()["close PASS"]
            prepare()
            aside, real, hit = self.root / "aside", self.ks.set_head, []

            def land(hit=hit, aside=aside):
                if not hit:
                    self.run.rename(aside)
                    shutil.copytree(aside, self.run)
                    self.stop_file.touch()
                    hit.append(1)

            def set_head(*a, when=when, real=real, land=land):
                real(*a)
                if when == "after the head":
                    land()
            with patch.object(self.ks, "set_head", set_head), patch.object(sr, "confirm", lambda p, when=when, land=land: land() if when == "at the question" else None):
                self.assertIsNotNone(act())
            self.assertEqual(hit, [1])
            shutil.rmtree(self.run)
            aside.rename(self.run)
            self.assertIs(self.status()[1]["stopped"], True, when)
            self.assertNotEqual(self.status_of("backup-proof"), "PASS")

    def test_a_listing_is_whole_whoever_else_reads(self):
        """L16: the read position of the lock's descriptor is moved between two listings, as another thread's listing does."""
        self.fresh()
        want = sorted(p.name for p in self.run.iterdir())
        with sr.RunLock(self.run):
            fd = sr.held(self.run)
            os.lseek(fd, 0, os.SEEK_END)
            with os.scandir(fd) as it:
                next(it, None)
                self.assertEqual(sorted(sr.names_in(self.run)), want)
            os.listdir(fd)
            self.assertEqual(sorted(sr.names_in(self.run)), want)
            opened, listed = [], []
            real = os.open
            with patch.object(sr.os, "open", lambda *a, **k: (opened.append(real(*a, **k)), opened[-1])[1]), patch.object(sr.os, "listdir", lambda p: listed.append(p) or want):
                sr.names_in(self.run)
            self.assertTrue(len(listed) == len(opened) == 1 and listed[0] == opened[0] and listed[0] != fd)

    def test_status_without_an_answer_of_the_disk(self):
        """L15 (p3): one EIO at each look of status at the run directory: an answer, never an exception; and UNKNOWN or right. Round 23 (N31): what could not be read is UNKNOWN, never false;
        and a run whose stop only the key store holds is never called not stopped."""
        self.fresh()
        unread = 0
        for latched, (call, real) in itertools.product((False, True), (("listdir", os.listdir), ("stat", os.stat), ("lstat", os.lstat), ("open", os.open))):
            if latched:
                self.ks.set_stop(self.rid)
            at = 0
            while True:
                at += 1
                n = [0]
                if latched:
                    shutil.rmtree(self.root / ".gate5-stops", ignore_errors=True)

                def once(*a, n=n, at=at, real=real, **k):
                    frame = sys._getframe(1).f_code.co_filename
                    if frame.endswith("sitting_runner.py"):
                        n[0] += 1
                        if n[0] == at:
                            raise OSError(errno.EIO, "x")
                    return real(*a, **k)
                with patch.object(sr.os, call, once):
                    try:
                        st = self.status()[1]
                    except sr.Refused as e:  # the directory itself could not be looked at: before there is a run to speak of
                        self.assertRegex(str(e), "^RUN_DIR_UNREADABLE")
                        continue
                if n[0] < at:
                    break
                unread += st["chain"].startswith("INVALID:RUN_DIR_UNREADABLE")
                self.assertIn(st["stopped"], (True, "UNKNOWN") if latched else (False, "UNKNOWN") if st["chain"] == "VALID" else ("UNKNOWN",), (call, at, st["chain"]))
            self.assertGreater(at, 1, call)
            if not latched and call == "open":
                self.assertNothingHappened("status")
                self.fresh()
        self.assertGreater(unread, 1)

    def test_a_manifest_that_no_key_proves(self):
        """The anchor's item is gone, and the manifest here names this very directory but another run: its HMAC is not that run's. Nothing of the other run is marked."""
        self.fresh()
        other = self.rid
        self.fresh()
        m = json.loads((self.run / "manifest.json").read_text())
        (self.run / "manifest.json").write_text(json.dumps({**m, "run_id": other}))
        self.ks.dirs.pop(sr.dir_id(self.run))
        self.stop_file.touch()
        self.status()
        self.assertFalse((self.root / ".gate5-stops" / ("run-" + other)).exists())
        self.assertNotIn(other, getattr(self.ks, "stops", {}))

    def test_the_registry_that_was_moved_away(self):
        """L9 (r5): no empty one is made in its place, so moving it back puts it where it was; and no advice deletes what is in it."""
        self.fresh()
        reg, aside = self.root / sr.REGISTRY_NAME, self.root / "aside"
        sr.claim_evidence("%064x" % 9, "earlier-run", "baseline", self.ks)
        reg.rename(aside)
        self.assertEqual(refused(self.call, "close", "decisions", "--result", "PASS"), "EVIDENCE_REGISTRY_MISSING")
        self.assertFalse(reg.exists())
        shutil.move(str(aside), str(reg))
        self.assertNothingHappened("moved back")
        (reg / "aside").mkdir()
        with self.assertRaises(sr.Refused) as c:
            sr.registry_guard(lambda: sr.registry_check(self.ks))
        self.assertEqual(str(c.exception), "EVIDENCE_REGISTRY_ENTRY:CHANGE_NOTHING_THERE_CALL_THE_COORDINATOR")
        self.assertIn("put nothing back and take nothing away", c.exception.more[0]["how"])

    def test_no_run_in_the_runners_own_directories(self):
        for name in (".gate5-stops", ".GATE5-stops", ".gate5-evidence-used", ".gate5-evidence-used/x"):
            self.assertEqual(refused(sr.run_dir, str(self.root / name)), "RUN_DIR_IS_THE_RUNNERS_OWN")

    def test_the_path_in_another_letter_case(self):
        """As a file system that ignores case shows it: the same directory, not a copy."""
        self.fresh()
        m = sr.load_manifest(self.run)[0]
        with sr.RunLock(self.run):
            self.assertIsNone(refused(sr.bound_here, self.run, {**m, "run_dir": m["run_dir"].upper()}))
            self.assertIsNotNone(refused(sr.bound_here, self.run, {**m, "run_dir": m["run_dir"] + "x"}))

    def test_the_name_is_on_disk_before_the_head(self):
        """R22-Q1: the prepared bytes and their name are synced, then the head is written."""
        self.fresh()
        log, real, real_link = [], self.ks.set_head, os.link
        with patch.object(self.ks, "set_head", lambda *a: (log.append("head"), real(*a))), patch.object(sr, "fsync_dir", lambda p: log.append("sync " + Path(p).name)), \
                patch.object(sr, "_tmp_with", lambda d, data, prefix=".tmp-", f=sr._tmp_with: (log.append("bytes" + prefix), f(d, data, prefix))[1]), \
                rs.disk(link=lambda a, b, **k: (log.append("link " + Path(b).name), real_link(a, b))[1]):
            self.assertIsNone(refused(self.call, "close", "decisions", "--result", "PASS"))
        self.assertEqual([x for x in log if x != "sync " + sr.REGISTRY_NAME][:5], ["bytes.new-", "sync " + self.run.name, "head", "link rec-0004.json", "sync " + self.run.name])
        self.fresh()
        with patch.object(sr, "fsync_dir", side_effect=OSError(errno.EIO, "x")):
            self.assertIsNotNone(refused(self.call, "close", "decisions", "--result", "PASS"))
        self.assertNothingHappened("a failed sync before the head")

    def test_any_number_of_files_and_everything_rolled_back(self):
        """The coordinator's erase.py, small: any subset damaged; the directory and the markers put back together to the state before the stop, looked at in between or not."""
        rng, bad, n = __import__("random").Random(22), [], 0
        for seed in range(60):
            self.fresh()
            before = {f.name: f.read_bytes() for f in self.run.iterdir()}
            state.Erase.STATES[rng.choice(["a STOP file that was seen", "FAIL typed", "STOP_NOT_ANCHORED", "crash after the head"])](self)
            places = self.places()
            hit = rng.sample([p for p in places if not p.startswith(("the ", "marker"))], k=rng.randint(0, len(before)))
            for name in hit:
                self.spoil(rng.choice(["gone", "cut"]), name, places)
            looked = rng.random() < 0.7
            if looked:
                self.status()
            for f in self.run.iterdir():
                f.unlink()
            for name, data in before.items():
                (self.run / name).write_bytes(data)
            if looked:
                shutil.rmtree(self.root / ".gate5-stops", ignore_errors=True)
            if self.goes_on():
                bad.append((seed, hit, looked))
            n += 1
        self.assertEqual(bad, [])

    crashed_after, not_anchored = state.Erase.crashed_after, state.Erase.not_anchored

    def test_the_limit(self):
        """The literal limit in the checklist: a stop the key store never took, that nobody looked at afterwards, with the directory AND the markers put back together."""
        self.fresh()
        before = {f.name: f.read_bytes() for f in self.run.iterdir()}
        state.Erase.not_anchored(self)
        shutil.rmtree(self.root / ".gate5-stops")
        for f in self.run.iterdir():
            f.unlink()
        for name, data in before.items():
            (self.run / name).write_bytes(data)
        self.assertEqual(self.status()[1]["stopped"], False)


def _halted(self, cause):
    sr.halt(sr.open_run(self.run, self.plan)[0], "decisions", cause)


class Dead(BaseException):
    pass


class Once(landed.Landed):
    """The one-time steps: killed at every call between the latch and GO, and then given again; and with the key store and the record put back or taken away."""
    test_every_operator_step = test_decisions = None
    ONE_TIME = ("secret-provision", "compliance-commission")
    status = r18.Base.status

    def setUp(self):
        """Round 23 (N29): the clock is the test's own, and it is put back with the files of ready() (once). By the host's clock those grew old while the cases ran, and a begin refused for
        that, not for its case."""
        super().setUp()
        self.clock = rs.own_clock(self)

    def once(self, step):
        """ready(step), then everything as it was then, the clock too."""
        made, put_back = [], rs.once_made(self, lambda: self.ready(step))

        def again():
            put_back()
            made.append(self.clock[0])
            self.clock[0] = made[0]
        return again

    def test_the_clock_is_the_tests_own(self):
        a = sr.dt.datetime.now(dt.timezone.utc)
        sum(range(10 ** 6))  # the host's time
        sr.time.sleep(0.05)
        self.assertEqual(sr.dt.datetime.now(dt.timezone.utc) - a, dt.timedelta(milliseconds=51))
        again = self.once("secret-provision")
        again()
        self.go, made = 0, self.clock[0]
        self.act("secret-provision", self.files)
        self.assertGreater(self.clock[0], made)
        again()
        self.assertEqual(self.clock[0], made)

    def items(self):
        return {k: copy.deepcopy(v) for k, v in vars(self.ks).items() if type(v) is dict}

    def put_items(self, items, only=None):
        for k, v in vars(self.ks).items():
            if type(v) is dict and only in (None, k):
                v.clear()
                v.update(copy.deepcopy(items.get(k, {})))

    @contextlib.contextmanager
    def dying(self, at):
        """The process dies right before its at-th call that writes; nothing is written after it."""
        n, dead = [0], []

        def point(f):
            def g(*a, **k):
                n[0] += 1
                if n[0] == at or dead:
                    dead.append(1)
                    raise Dead
                return f(*a, **k)
            return g
        with contextlib.ExitStack() as x:
            x.enter_context(patch.multiple(sr.os, link=point(os.link), unlink=point(os.unlink), fsync=point(os.fsync)))
            for name in ("set_head", "set_registry", "create_onetime", "set_stop"):
                x.enter_context(patch.object(self.ks, name, point(getattr(self.ks, name))))
            yield dead

    def act(self, step, files):
        """The begin; one more in self.go when the writer got its GO, or the screen its go-ahead. A runner that is killed ends nothing: no halt."""
        def writer(args, timeout, on_ready=None):
            if on_ready(3):
                self.go += 1
            raise Dead
        try:
            with patch.object(sr, "run_writer_process", writer), patch.object(sr, "halt", side_effect=Dead), contextlib.redirect_stdout(io.StringIO()):
                got = refused(self.call, *files)
            self.go += got is None
        except Dead:
            got = "dead"
        return got

    def ready(self, step):
        self.fresh_run()
        self.history(*STEPS[:STEPS.index(step)])
        self.files = self.argv(step)
        self.before = self.items()

    def begun_record(self, step):
        return [f for f in self.run.glob("rec-*.json") if json.loads(f.read_text())["step"] == step]

    def test_killed_at_every_call(self):
        for step in self.ONE_TIME:
            again, at, seen = self.once(step), 0, collections.Counter()
            while True:
                at += 1

                def killed(at=at, step=step, again=again):
                    again()
                    self.go = 0
                    with self.dying(at) as dead:
                        self.got = self.act(step, self.files)
                    self.died = bool(dead)
                killed()
                if not self.died:
                    break
                given, there = self.go, bool(self.begun_record(step))
                moved = self.ks.heads != self.before["heads"]
                self.assertLessEqual(given, there)
                # the same begin again: it goes on exactly where the head did not move yet (then there is no record, and no GO was given)
                self.act(step, self.files)
                self.assertEqual(self.go - given, not moved, (step, at))
                seen["again" if not moved else "crash" if not there else "begun"] += 1
                for only in ("heads", None):  # the last write of the key store lost, or all of it put back; the record deleted by hand
                    killed()
                    self.put_items(self.before, only)
                    for f in self.begun_record(step):
                        f.unlink()
                    got = self.act(step, self.files)
                    self.assertLessEqual(self.go, 1, (step, at, only))
                    if given:
                        self.assertRegex(got, "^(%s|%s|EVIDENCE_REGISTRY_)" % (LOST, GONE), (step, at, only))
            self.assertGreater(min(seen[k] for k in ("again", "crash", "begun")), 0, seen)

    def test_after_go_whatever_is_put_back(self):
        """L17, L18, on the lost-run list: GO given; then what is missing says it: the latch (LOST), or the record (GONE). Railway first; nothing is to be deleted or put back."""
        for step in self.ONE_TIME:
            again = self.once(step)
            for only, code in (("heads", GONE), ("onetime", LOST)):
                again()
                self.go = 0
                self.act(step, self.files)
                self.assertEqual(self.go, 1)
                self.put_items(self.before, "heads")
                self.put_items(self.before, only)
                st = self.status()[1]
                self.assertEqual(st["stopped"], "UNKNOWN")
                for f in self.begun_record(step):
                    f.unlink()
                st = self.status()[1]
                self.assertEqual((st["stopped"], st["registry"]), ("UNKNOWN", "BROKEN:" + code + step))
                self.assertEqual(list(st["repair"][0]), ["first", "what_it_means", "how"])
                self.assertTrue(st["repair"][0]["first"].startswith("look on Railway, before anything else"))
                for words in ("delete", "remove"):
                    self.assertNotIn(words, json.dumps(st["repair"]).replace("was removed", ""))
                self.assertEqual((self.act(step, self.files), self.go), (code + step, 1))
                if code == LOST:  # nor a new run of the project
                    self.run = self.root / ("run-" + uuid.uuid4().hex[:6])
                    self.run.mkdir(mode=0o700)
                    self.assertEqual(refused(self.call, "init"), code + step)
                    self.assertEqual(list(self.run.iterdir()), [])

    def test_prepared_bytes_that_cannot_be_removed(self):
        """L18: while they are there a deleted record would read as "cut off before it": so there is no GO before they are gone."""
        for step in self.ONE_TIME:
            for tries, given in ((2, 1), (99, 0)):
                self.ready(step)
                self.go, real, n = 0, os.unlink, [0]

                def unlink(p, *a, n=n, tries=tries, real=real, **k):
                    if ".new-" in os.fspath(p):
                        n[0] += 1
                        if n[0] <= tries:
                            raise OSError(errno.EIO, "x")
                    return real(p, *a, **k)
                with patch.object(sr.os, "unlink", unlink), patch.object(sr, "retry_wait", lambda s: True):
                    got = self.act(step, self.files)
                self.assertEqual((self.go, "PREPARED_BYTES_LEFT_NO_GO" in str(got)), (given, not given), got)
                self.put_items(self.before)
                for f in self.begun_record(step):
                    f.unlink()
                self.act(step, self.files)
                self.assertLessEqual(self.go, 1)

    def test_a_claim_that_could_not_be_finished(self):
        """The key store refuses in the middle of the claim: no record, no GO; the claim is on the disk. The same begin goes on."""
        for step in self.ONE_TIME:
            self.ready(step)
            self.go = 0
            with patch.object(self.ks, "set_registry", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
                self.assertEqual(self.act(step, self.files), "KEYSTORE_WRITE_FAILED")
            self.assertEqual((self.begun_record(step), self.go), ([], 0))
            self.act(step, self.files)
            self.assertEqual(self.go, 1)

    def test_a_claim_of_another_run(self):
        """Rule of L17: any run's claim for a one-time step without a latch."""
        for step in self.ONE_TIME:
            self.ready(step)
            sr.claim_evidence("%064x" % 5, "another-run", step, self.ks)
            self.assertEqual(refused(self.call, *self.files), LOST + step)


state_halted = _halted
Proof.not_anchored = lambda self: _not_anchored(self)


def _not_anchored(self):
    with patch.object(self.ks, "set_head", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")), patch.object(self.ks, "set_stop", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
        assert "STOP_NOT_ANCHORED" in refused(_halted, self, "OPERATOR_FAIL")


for _n in [n for n in dir(r11.Admission) if n.startswith("test_")]:
    setattr(Two, _n, None)

if __name__ == "__main__":
    unittest.main()
