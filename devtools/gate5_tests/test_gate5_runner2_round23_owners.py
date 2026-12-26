"""Round 23, N12: whose stop is it. A directory can stand for two runs: the one whose place it stands at (the key store's anchor of the path) and the one whose very directory it is. A stop
seen or typed there is held for both, by one function; every other word (a marker, a latch, a record) counts for its own run only; and the screen names the runs.
Real commands, real files, synthetic data; a run's word is judged after every directory is back at its own place and the key store answers again."""
import ast
import collections
import contextlib
import io
import itertools
import json
import os
import random
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import runner2_support as rs  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round18_stop as r18  # noqa: E402
import test_gate5_runner2_round20_ends as ends  # noqa: E402
import test_gate5_runner2_round22_proof as r22p  # noqa: E402

refused = r18.refused
EVERY, PART = True, "NOT_FOR_EVERY_RUN"


class Killed(BaseException):
    """The process is gone: nothing after it runs."""


class Two(r18.Base):
    """Runs A and B, made once; `again` puts the same directories (the same inodes), files and key-store items back."""

    B_HAS = ("baseline",)  # the steps run B has behind it

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(sr, "open_blockers", lambda n: []))
        self.enterContext(patch.object(sr, "retry_wait", lambda s: False))
        self.new_run(*self.B_HAS)
        if not self.B_HAS:
            self.assertIsNone(refused(self.call, "init"))
        self.b, self.b_plan = self.run, self.plan
        self.new_run("baseline")
        self.a, self.a_plan = self.run, self.plan
        self.ids = {x: json.loads((d / "manifest.json").read_text())["run_id"] for x, d in (("A", self.a), ("B", self.b))}
        self.dirs = {"A": os.stat(self.a).st_ino, "B": os.stat(self.b).st_ino}
        self.saved = {d: {f.name: f.read_bytes() for f in d.iterdir()} for d in (self.a, self.b)}
        self.items = {k: dict(v) for k, v in vars(self.ks).items() if type(v) is dict}
        self.home, self.registry = {"A": self.a, "B": self.b}, self.root / "registry-kept"
        if (self.root / sr.REGISTRY_NAME).exists():
            shutil.copytree(self.root / sr.REGISTRY_NAME, self.registry)
        self.free, self.aside, self.other = self.root / "free", self.root / "aside", self.root / "2027" / "run"
        self.other.parent.mkdir(mode=0o700)

    def where(self, x):
        """Where the directory of run x stands now."""
        return next(d for d in (self.a, self.b, self.free, self.aside, self.other, self.root / "third") if d.exists() and os.stat(d).st_ino == self.dirs[x])

    def put_home(self):
        a, b = self.root / "keep-a", self.root / "keep-b"
        self.where("A").rename(a)
        self.where("B").rename(b)
        for d in (self.a, self.b, self.free, self.aside, self.other, self.root / "third"):
            shutil.rmtree(d, ignore_errors=True)
        a.rename(self.a)
        b.rename(self.b)

    def again(self):
        self.put_home()
        for d, files in self.saved.items():
            for f in d.iterdir():
                f.unlink()
            for n, data in files.items():
                (d / n).write_bytes(data)
        shutil.rmtree(self.root / ".gate5-stops", ignore_errors=True)
        for k, v in self.items.items():
            getattr(self.ks, k).clear()
            getattr(self.ks, k).update(v)
        for k in [k for k, v in vars(self.ks).items() if type(v) is dict and k not in self.items]:
            getattr(self.ks, k).clear()
        shutil.rmtree(self.root / sr.REGISTRY_NAME, ignore_errors=True)
        if self.registry.exists():
            shutil.copytree(self.registry, self.root / sr.REGISTRY_NAME)

    def swap(self):
        self.a.rename(self.root / "third")
        self.b.rename(self.a)
        (self.root / "third").rename(self.b)

    # ---- the key store, silent for some runs
    @contextlib.contextmanager
    def silent(self, runs):
        """Every item of these runs, and the anchor of their places, gives no answer; what is written is refused too."""
        ids, places = {self.ids[x] for x in runs}, {sr.dir_id(self.home[x]) for x in runs}

        def quiet(real):
            def call(key, *a):
                if key in ids | places:
                    raise sr.Refused("KEYSTORE_READ_FAILED")
                return real(key, *a)
            return call
        names = ("get_dir", "get_key", "get_head", "get_stop", "set_stop", "set_head")
        with contextlib.ExitStack() as stack:
            for n in names:
                stack.enter_context(patch.object(self.ks, n, quiet(getattr(self.ks, n))))
            yield

    # ---- the looks; each gives (what the screen says of stop, the whole text)
    def look(self, how, d):
        if how == "sitting 1":  # what an admission run asks of the directory it knows as sitting 1
            return "refused", refused_text(lambda: sr.sitting1_held(str(d), None).__enter__())
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch.object(sr, "confirm", lambda phrase: self.typed.append(phrase)):
            self.typed = []
            plan = self.a_plan if d != self.a or self.where("A") == self.a else self.b_plan
            argv = {"status": ["status"], "stop": ["stop"], "begin": ["begin", "decisions", "--plan", str(plan)], "close": ["close", "baseline", "--result", "FAIL", "--plan", str(plan)]}[how]
            try:
                rc = sr.main([argv[0], *argv[1:2], "--run", str(d), *argv[2:]] if len(argv) > 1 else [*argv, "--run", str(d)])
            except sr.Refused as e:
                return "refused", str(e) + json.dumps(list(getattr(e, "more", ())))
        text = out.getvalue()
        if how == "status":
            return json.loads(text)["stopped"], text
        # round 26: 3 also says that the records cannot be written; whom the stop holds stands in the last line
        return ({0: EVERY, 3: EVERY if json.loads(text.splitlines()[-1])["run"] == "STOPPED" else PART}[rc] if how == "stop" else None), text

    def named(self, text):
        """The runs a screen says are held, by something that stays."""
        got = set()
        for line in [text, *text.splitlines(), text[text.find("["):]]:
            with contextlib.suppress(ValueError):
                said = json.loads(line)
                for x in [x for x in (said if type(said) is list else [said]) if type(x) is dict]:
                    got |= {r for r, layers in x.get("stop_held_for", {}).items() if set(layers) - {"STOP_FILE"}}
        return {x for x, i in self.ids.items() if i[:8] in got}

    def ended(self, x):
        self.run = self.home[x]
        with contextlib.redirect_stdout(io.StringIO()):
            return sr.status(self.home[x])["stopped"]

    def nothing_left(self):
        for d in (self.a, self.b, self.free, self.aside, self.other):
            with contextlib.suppress(FileNotFoundError, NotADirectoryError):
                (d / "STOP").unlink()


# where A's own directory stands (or a copy of it): (how it gets there, the place that is looked at, the owners there)
def places(t):
    def vacated():
        t.b.rename(t.aside)
        t.a.rename(t.b)

    def copy_at_b():
        t.b.rename(t.aside)
        shutil.copytree(t.a, t.b)
    return {"its own place": (lambda: None, t.a, "A"), "a free name": (lambda: t.a.rename(t.free), t.free, "A"), "another parent": (lambda: t.a.rename(t.other), t.other, "A"),
            "B's place, swapped": (t.swap, t.b, "AB"), "B's place, B away": (vacated, t.b, "AB"),
            "a copy at a free name": (lambda: shutil.copytree(t.a, t.free), t.free, ""), "a copy at B's place": (copy_at_b, t.b, "B")}


class Matrix(Two):
    ONLY = ()

    def prepare(self, word):
        """The word that is there before the look: for A only, in A's own files or items. (The STOP file and the typed stop are given at the place.)"""
        i = self.ids["A"]
        if word == "a latch":
            self.ks.set_stop(i)
        elif word in ("a FAIL record", "a FAIL head", "a crash"):
            self.run, self.plan = self.a, self.a_plan
            real = os.link
            if word == "a crash":
                def link(src, dst, **k):
                    if str(dst).startswith("rec-"):
                        raise Killed
                    return real(src, dst, **k)
                with patch.object(os, "link", link), patch.object(sr, "halt", side_effect=Killed), patch.object(sr, "_drop", lambda *a: None), contextlib.suppress(Killed), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.call("begin", "decisions")
            else:
                rs.chain_begin(self.run, self.plan, "decisions")
                self.assertIsNone(refused(self.call, "close", "decisions", "--result", "FAIL"))
                self.ks.stops.clear()
                if word == "a FAIL head":  # the key store's word alone
                    for f in [f for f in self.a.glob("rec-*.json") if json.loads(f.read_text())["status"] in ("STOP", "FAIL")]:
                        f.unlink()
            shutil.rmtree(self.root / ".gate5-stops", ignore_errors=True)
            (self.a / "STOP").unlink(missing_ok=True)

    def test_every_word_at_every_place_by_every_look(self):
        n, wrong = 0, []
        for (what, (move, place, owners)), word, how, quiet in itertools.product(
                places(self).items(), ("the STOP file", "typed", "a FAIL record", "a FAIL head", "a latch", "a crash", "nothing"), ("status", "begin", "close", "stop", "sitting 1"), ("", "A", "B")):
            if (word == "typed") != (how == "stop") and (word == "typed" or word == "nothing"):
                continue  # a typed stop is the look `stop`
            if self.ONLY and what not in self.ONLY:
                continue
            if what == "its own place" and word == "nothing" and how != "status":
                continue  # an ordinary command of an ordinary run
            self.again()
            self.prepare(word)
            move()
            if word == "the STOP file":
                (place / "STOP").touch()
            with self.silent(quiet):
                said, text = self.look(how, place)
            self.nothing_left()
            latched = {x for x, i in self.ids.items() if self.ks.get_stop(i) == "STOP"}
            self.put_home()
            got = {x: self.ended(x) is True for x in "AB"}
            n += 1
            case = (what, word, how, "silent: " + quiet)
            by_word = set(owners) if word in ("the STOP file", "typed") or how == "stop" else set()
            own = {"A"} if word in ("a FAIL record", "a FAIL head", "a latch", "a crash") else set()
            # 1. nobody is ended that this was not meant for
            if any(got[x] for x in set("AB") - by_word - own):
                wrong.append((*case, "ended: ", got))
            # 2. what a screen calls held is held; "stopped" without a word more: every owner is
            if not all(got[x] for x in self.named(text)):
                wrong.append((*case, "named and not held", self.named(text), got))
            if said is EVERY and not all(got[x] for x in owners):
                wrong.append((*case, "called stopped", got))
            # 3. with a key store that answers, every owner is held by any look, and before anybody looks at its own place
            if not quiet and not (all(got[x] for x in by_word | own) and by_word | (own & set(owners)) <= latched):
                wrong.append((*case, "lost", got, latched))
            if quiet and not by_word - set(quiet) <= latched:  # nor does the silence for one run keep the other from its latch
                wrong.append((*case, "lost", got))
            # 4. whoever is not held although it was meant: the screen says so
            if said is not None and said != "refused" and not all(got[x] for x in by_word) and not any(w in text for w in ("could_not_be_asked", "not_stopped")):
                wrong.append((*case, "not said", got, text[-300:]))
        self.assertEqual(wrong, [])
        self.assertEqual(n, (len(self.ONLY) or 7) * 3 * (5 * 5 + 1 + 4) - (0 if self.ONLY else 9))

    def test_a_link_leads_to_the_place(self):
        """A link is refused by every command but `stop`, which stops the run it leads to."""
        self.free.symlink_to(self.a)
        self.assertEqual(self.look("status", self.free)[0], "refused")
        self.assertEqual((self.ended("A"), self.ended("B")), (False, False))
        self.assertIs(self.look("stop", self.free)[0], EVERY)
        self.assertEqual((self.ended("A"), self.ended("B")), (True, False))
        self.free.unlink()

    def test_the_question_and_the_screens_name_the_runs(self):
        a, b = self.ids["A"][:8], self.ids["B"][:8]
        self.swap()
        said, text = self.look("stop", self.b)
        self.assertEqual((said, self.typed), (EVERY, ["STOP %s %s" % (a, b)]))
        self.assertIn("the phrase stops BOTH of these runs", text)
        self.assertIn("If only one of them is to stop: do not answer, and contact the coordinator", text)
        first, last = [json.loads(x) for x in text.splitlines()]
        self.assertEqual(set(first["the_runs_it_stops"]), {a, b})
        self.assertEqual((last["run"], last["stop_held_for"]), ("STOPPED", {a: ["MARKER", "KEY_STORE"], b: ["MARKER", "KEY_STORE"]}))
        self.again()
        self.ks.set_stop(self.ids["B"])  # B is stopped, A is not: a look at A's directory at B's place
        self.swap()
        said, text = self.look("status", self.b)
        st = json.loads(text)
        self.assertEqual((said, st["stop_held_for"], st["not_stopped"]["runs"]), (PART, {b: ["MARKER", "KEY_STORE"]}, [a]))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sr.main(["status", "--run", str(self.b)]), 2)  # the exit status of a stopped run
        self.assertFalse({"run", "open_step"} & set(st))
        self.swap()
        self.assertEqual((self.ended("A"), self.ended("B")), (False, True))


class Question(Two):
    def held_by_another(self):
        return sr.RunLock(self.a)

    def test_what_stop_says_before_the_typed_word(self):
        """N32: the line above the question: the run it is about, or, when nobody can say which one it is, the directory; and why no record can be written."""
        def asked(phrase):
            before.append(out.getvalue())
            raise sr.Refused("NOT_APPROVED")
        for what, faults, want, why in (
                ("another command holds it", self.held_by_another, {"run_id": self.ids["A"]}, "RUN_LOCKED"),
                ("no answer", lambda: self.silent("A"), {"run_directory": str(self.a)}, "KEYSTORE_READ_FAILED"),
                ("two runs", contextlib.nullcontext, {"the_runs_it_stops": {self.ids["A"][:8]: "the run whose directory this is", self.ids["B"][:8]: "the run whose place this is: its own "
                                                                            "directory is elsewhere"}}, "RUN_DIR_NOT_BOUND_TO_MANIFEST:THIS_IS_NOT_THE_RUNS_OWN_DIRECTORY_CALL_THE_COORDINATOR")):
            self.again()
            if what == "two runs":
                self.swap()
            out, before = io.StringIO(), []
            with faults(), patch.object(sr, "confirm", asked), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(refused(sr.main, ["stop", "--run", str(self.b if what == "two runs" else self.a)]), "NOT_APPROVED", what)
            line = next(x for x in map(json.loads, before[0].splitlines()) if "why_no_record_can_be_written" in x)
            self.assertEqual({k: v for k, v in line.items() if k not in ("why_no_record_can_be_written", "what_it_means")}, want, what)
            self.assertEqual((line["why_no_record_can_be_written"], len(before)), (why, 1), what)


class NeverBegun(Matrix):
    """The same where run B is initialised and nothing of it was begun."""
    B_HAS, ONLY = (), ("B's place, swapped", "B's place, B away", "a copy at B's place")
    test_a_link_leads_to_the_place = test_the_question_and_the_screens_name_the_runs = None


class NothingTakesIt(Two):
    def test_the_file_alone_holds_nobody_away_from_home(self):
        """Neither the disk nor the key store takes the stop: at the place of another run the STOP file is a word for two that only one directory carries."""
        self.swap()
        (self.b / "STOP").touch()
        with patch.object(sr, "_mark_stop", lambda *a: False), patch.object(self.ks, "set_stop", side_effect=sr.Refused("KEYSTORE_WRITE_FAILED")):
            said, text = self.look("status", self.b)
        st = json.loads(text)
        self.assertEqual((said, set(st["not_stopped"]["runs"]), self.named(text)), (PART, {i[:8] for i in self.ids.values()}, set()))
        self.assertIn("NOTHING_DURABLE_TREAT_RUN_AS_STOPPED", st["stop_held_by"])


class Kills(Two):
    """C1: the process is killed before and after every write that holds a stop for two runs."""

    @contextlib.contextmanager
    def killed_at(self, n, after):
        count = [0]

        def dying(real):
            def call(*a, **k):
                if count[0] > n:
                    raise Killed
                count[0] += 1
                if count[0] > n and not after:
                    raise Killed
                got = real(*a, **k)
                if count[0] > n:
                    raise Killed
                return got
            return call
        with patch.object(sr, "write_new", dying(sr.write_new)), patch.object(sr, "fsync_dir", dying(sr.fsync_dir)), patch.object(self.ks, "set_stop", dying(self.ks.set_stop)):
            yield count

    def test_no_owner_is_lost(self):
        points = {}
        for how, word in (("status", "file"), ("begin", "file"), ("stop", "typed")):
            for first in ("the place", "home"):
                n = 0
                while True:
                    ended = None
                    for after in (False, True):
                        self.again()
                        self.swap()
                        if word == "file":
                            (self.b / "STOP").touch()
                        out = io.StringIO()
                        with self.killed_at(n, after) as count:
                            try:
                                with contextlib.redirect_stdout(out):
                                    _, said = self.look(how, self.b)
                            except Killed:
                                said = None
                        if said is not None:
                            ended = n
                            break
                        self.assertNotIn("stop_held", out.getvalue())
                        note = (how, word, first, n, after)
                        if first == "the place":
                            self.look("status", self.b)
                        written = {p.name for p in (self.root / ".gate5-stops").glob("*")}
                        self.swap()
                        got = {x: self.ended(x) for x in "AB"}
                        if written:
                            self.assertEqual(got, {"A": True, "B": True}, (note, written))
                        else:  # nothing was written and nothing was said: a STOP file still counts where it is
                            self.assertEqual(got, {"A": word == "file", "B": False}, note)
                    if ended is not None:
                        break
                    n += 1
                points[how, word, first] = n
        self.assertEqual({k: v > 6 for k, v in points.items()}, dict.fromkeys(points, True), points)


    def test_one_latch_that_gives_no_answer(self):
        """The directory's own run is proven and its latch does not answer: the run of the place gets its latch all the same, by a command that only refuses."""
        self.swap()
        (self.b / "STOP").touch()
        real = self.ks.get_stop

        def one(run_id):
            sr.need(run_id != self.ids["A"], "KEYSTORE_READ_FAILED")
            return real(run_id)
        with patch.object(self.ks, "get_stop", one):
            self.look("begin", self.b)
        self.assertEqual((real(self.ids["A"]), real(self.ids["B"])), (None, "STOP"))
        (self.b / "STOP").unlink()
        self.swap()
        self.assertEqual((self.ended("A"), self.ended("B")), (True, True))  # A by its marker

    def test_a_typed_stop_goes_home_with_a_run_that_could_not_be_asked(self):
        self.swap()
        with self.silent("A"):
            said, text = self.look("stop", self.b)
        self.assertEqual((said, "could_not_be_asked" in text, (self.b / "STOP").exists()), (PART, True, True))
        self.swap()
        self.assertEqual((self.ended("A"), self.ended("B")), (True, True))

    def test_the_one_file_for_two_that_cannot_be_looked_at(self):
        """Killed right after it was written: nothing else holds the typed stop. While the disk gives no list of the markers, nobody is called not stopped."""
        self.swap()
        with self.killed_at(1, True), contextlib.suppress(Killed), contextlib.redirect_stdout(io.StringIO()):
            self.look("stop", self.b)
        self.assertEqual([p.name.count("+") for p in (self.root / ".gate5-stops").iterdir()], [2])
        self.swap()
        real = os.listdir

        def no_list(p=".", *a):
            if ".gate5-stops" in str(p):
                raise OSError(5, "x")
            return real(p, *a)
        for x in "AB":
            with patch.object(sr.os, "listdir", no_list):
                self.assertEqual(self.ended(x), "UNKNOWN", x)
        self.assertEqual((self.ended("A"), self.ended("B")), (True, True))


class Places(Two):
    def test_an_old_marker_of_a_free_path(self):
        """C2: the three orders. A marker of a path is a word about that place: about the run that is anchored there, and about a start there; not about whose directory is put there."""
        marker = lambda d: (self.root / ".gate5-stops" / sr.dir_id(d))  # noqa: E731
        # 1. made while the key store was silent and a run is anchored there: it holds that run
        (self.a / "STOP").touch()
        with self.silent("A"):
            self.assertEqual(self.look("status", self.a)[0], PART)
        (self.a / "STOP").unlink()
        self.assertTrue(marker(self.a).exists())
        self.assertIs(self.ended("A"), True)
        # 2. made at a free path; then a new start there: refused before anything is spent, with the words that help
        self.again()
        self.free.mkdir(mode=0o700)
        (self.free / "STOP").touch()
        self.look("status", self.free)
        (self.free / "STOP").unlink()
        self.assertTrue(marker(self.free).exists())
        before = {k: dict(v) for k, v in vars(self.ks).items() if type(v) is dict}
        for act in (("init",), ("begin", "baseline")):
            self.assertEqual(self.started(act), "RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY")
        self.assertEqual(({k: dict(v) for k, v in vars(self.ks).items() if type(v) is dict}, list(self.free.iterdir())), (before, []))
        self.free.rmdir()
        # 3. the same marker; then the directory of a run that is anchored elsewhere stands there for a while: not meant
        self.a.rename(self.free)
        said, text = self.look("status", self.free)
        self.assertEqual((said, json.loads(text)["not_stopped"]["runs"]), (PART, [self.ids["A"][:8]]))
        self.free.rename(self.a)
        self.assertIs(self.ended("A"), False)

    def started(self, act):
        self.run, self.plan = self.free, self.a_plan
        return refused(self.call, *act)

    def test_the_directory_after_each_kind_of_move(self):
        """C3: place, own, copy_of, and who is ended by a STOP file and one look there, after everything is back. (Until round 22: the same place each time; own only where no run was anchored;
        ended by it: nobody, A, A, B, A, A. So nothing got weaker; the two new ones are A at B's place and B at A's.)"""
        def restored():  # from a backup: the same files, another inode, at its own place
            self.a.rename(self.aside)
            shutil.copytree(self.aside, self.a)

        def restored_elsewhere():
            shutil.copytree(self.a, self.free)

        def there_and_back():
            self.a.rename(self.free)
            self.free.rename(self.a)

        def gone():
            self.a.rename(self.aside)  # (kept aside to be able to judge it afterwards)

        def taken():  # A's home holds B's directory
            self.a.rename(self.aside)
            self.b.rename(self.a)
        got = {}
        for what, move, at in (("copy", restored_elsewhere, self.free), ("restore", restored, self.a), ("away and back", there_and_back, self.a), ("swap", self.swap, self.b),
                               ("home gone", gone, self.a), ("home taken by B", taken, self.a)):
            self.again()
            move()
            who = sr.owners(at, self.ks)
            name = {None: None, **{i: x for x, i in self.ids.items()}}
            row = (name[who.place], name[who.own], name[who.copy_of], who.unproven)
            if what != "home gone":
                (at / "STOP").touch()
                self.look("status", at)
            else:
                self.look("stop", at)
            self.nothing_left()
            self.put_home()
            got[what] = (*row, "".join(x for x in "AB" if self.ended(x) is True))
        self.assertEqual(got, {"copy": (None, None, "A", (), ""), "restore": ("A", None, "A", (), "A"), "away and back": ("A", "A", None, (), "A"), "swap": ("B", "A", None, (), "AB"),
                               "home gone": ("A", None, None, (), "A"), "home taken by B": ("A", "B", None, (), "AB")})


class Sitting1(r22p.Two):
    """C4: the screens of an admission run that say something of sitting 1's stop."""

    def text(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            return refused_text(sr.main, [*argv]) or out.getvalue()

    def test_what_they_say(self):
        """A STOP file at sitting 1's place, whatever stands there, looked at by the admission run. Sitting 1 is stopped by it; the screen says so without a word more only if every run it is
        meant for is held. Judged after everything is back."""
        def silent(*a):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        for what, how in itertools.product(("its own directory", "another run's directory", "a copy"), ("status", "begin", "look", "look, no answer")):
            one, adm, plan = self.world()
            aside, other = self.root / "aside", self.root / "other"
            if what == "another run's directory":
                self.run = other
                self.run.mkdir(mode=0o700)
                self.history("baseline")
            if what != "its own directory":
                one.rename(aside)
                other.rename(one) if other.exists() else shutil.copytree(aside, one)
            (one / "STOP").touch()
            quiet = how == "look, no answer"
            with contextlib.ExitStack() as stack:
                for n in ("get_dir", "get_key", "get_stop", "set_stop") if quiet else ():
                    stack.enter_context(patch.object(self.ks, n, silent))
                text = {"status": lambda: self.text("status", "--run", str(adm)), "begin": lambda: self.text("begin", "baseline", "--run", str(adm), "--plan", str(plan))}.get(  # noqa: B023
                    how, lambda: refused_text(sr.sitting1_seen_stopped, one))()  # noqa: B023
            self.assertIn("SITTING1_STOPPED", text, (what, how))
            self.assertEqual("SITTING1_STOPPED:NOT_FOR_EVERY_RUN" in text, quiet, (what, how, text[:400]))
            self.assertEqual("could_not_be_asked" in text, quiet, (what, how))
            (one / "STOP").unlink()
            if what != "its own directory":
                one.rename(other)
                aside.rename(one)
            self.assertIs(self.stopped(one), True, (what, how))
            if what == "another run's directory":
                self.assertIs(self.stopped(other) is True, not quiet, how)


class Said(unittest.TestCase):
    maxDiff = None
    # every text of the runner that says that something is stopped: function -> (the texts, why it says no more than it holds)
    SAYS = {
        "": ({"NOTHING_DURABLE_TREAT_RUN_AS_STOPPED", "SITTING1_STOPPED", "STOPPED", "STOP_FILE_UNREADABLE:NOT_KNOWN_WHETHER_STOPPED_TRY_AGAIN", "the sitting-1 run of an admission run is stopped"},
             "names and rows; the first and the fourth say that it is not known"),
        **{f: (texts, "a loaded run: its own directory at its own place, one owner") for f, texts in {
            "Command.__exit__": {"RUN_STOPPED_DURING_COMMAND", "RUN_STOPPED"}, "Run._commit": {"RUN_STOPPED", "RECORD_LINK_ERROR_RUN_STOPPED:"}, "Run.append": {"RUN_STOPPED_DURING_RECORD"},
            "_run_writer": {"WRITER_STATE_WITHOUT_LATCH_RUN_STOPPED"}, "_run_writer.on_ready": {"STEP_FAILED_STOPPED:", ":RUN_STOPPED_BEFORE_GO"}, "_stop": {"STOPPED"},
            "end_or_leave": {"STEP_FAILED_STOPPED:"}, "halt": {"STEP_FAILED_STOPPED:"}, "launch_guard": {"RUN_STOPPED_BEFORE_WRITER"}, "stop_seen": {"RUN_STOPPED"},
            "_sitting1_read": {"SITTING1_STOPPED"}}.items()},
        **{f: ({"SITTING1_STOPPED"}, "the admission run ends; what the screen says of sitting 1 is sitting1_is_stopped") for f in ("sitting1_goes_on", "sitting1_bound.__enter__", "sitting1_stops")},
        "sitting1_is_stopped": ({"SITTING1_STOPPED"}, "with NOT_FOR_EVERY_RUN and the lines of whose_stop unless every owner is held: Sitting1"),
        "stop_seen_unbound": ({"RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY"}, "no run is there yet: it is said of the path"),
        "stop": ({"INTERRUPTED_NOTHING_STOPPED"}, "nothing"), "main": ({"not needed: a run is stopped whatever became of its plan"}, "help"),
        "stop_without_the_records": ({"INTERRUPTED_NOTHING_STOPPED", "NO_RUN_IS_PROVEN_TO_BE_STOPPED", "STOPPED", "THIS_IS_A_COPY_OF_A_RUN_DIRECTORY:NO_RUN_WAS_STOPPED"},
                                     "STOPPED only if every owner is held: Matrix"),
        "reservation_says": ({"is stopped", "it is reserved for this run and not begun. Whether this run "}, "what `status` found of this run, or that it is not known"),
        "whose_stop": ({"nobody can say yet whether the run whose directory this is, "}, "that it is not known")}

    def test_no_other_text_says_stopped(self):
        got = {}
        for n, where in ends.nodes():
            if isinstance(n, ast.Constant) and type(n.value) is str and "\n" not in n.value and any(w in n.value for w in ("STOPPED", "is stopped", "are stopped", "was stopped")):
                got.setdefault(where, set()).add(n.value[:60])
        self.assertEqual(got, {f: texts for f, (texts, _) in self.SAYS.items()})

    def test_who_reads_stopped(self):
        """Only `is False` and `is not False`: every other word counts as stopped. No other program of the sitting reads the answer."""
        got = collections.Counter()
        for n, where in ends.nodes():
            if isinstance(n, ast.Compare) and ast.unparse(n.left).endswith("['stopped']"):
                got[where, ast.unparse(n)] += 1
        self.assertEqual(got, {("status", "out['stopped'] is False"): 4, ("status", "out['stopped'] is not False"): 1, ("main", "st['stopped'] is not False"): 1})
        uses = [ast.unparse(n) for n, where in ends.nodes() if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load) and ast.unparse(n.slice) == "'stopped'"]
        self.assertEqual(len(uses), 10, uses)  # round 28: can_begin_here too, and the sentence beside it; round 27: three hand it on whole: what_now and reservation_says (which ask `is False` and `is True`), and STANDS
        for f in (*sorted((TESTS.parents[1] / "deploy/gate5").glob("*.py")), *sorted((TESTS.parents[1] / "devtools").glob("*.py"))):
            if f.name != "sitting_runner.py":
                self.assertNotIn("stopped']", f.read_text().replace('"', "'"), f.name)


def refused_text(fn, *a):
    try:
        fn(*a)
    except sr.Refused as e:
        return str(e) + json.dumps(list(getattr(e, "more", ())))
    return ""


class Walk(Two):
    def test_a_random_walk(self):
        """Renames, copies, STOP files, stops and looks over four places, the key store silent now and then. A stop that a screen called held is held for the run it named; no run ends
        without a stop in its directory or at its place."""
        spots = (self.a, self.b, self.free, self.aside)
        seen = {"held": 0, "ended": 0, "open": 0}
        for seed in range(40):
            rnd = random.Random(seed)
            self.again()
            named, meant, story = set(), set(), []
            for _ in range(14):
                full, empty = [d for d in spots if d.exists()], [d for d in spots if not d.exists()]
                act = rnd.choice(("move", "move", "copy", "file", "unfile", "status", "status", "begin", "stop"))
                d = rnd.choice(full)
                quiet = rnd.choice(("", "", "", "A", "B", "AB"))
                story.append((act, d.name, quiet))
                if act == "move" and empty:
                    d.rename(rnd.choice(empty))
                elif act == "copy" and empty and len(full) < 4:
                    shutil.copytree(d, rnd.choice(empty))
                elif act == "file":
                    (d / "STOP").touch()
                elif act == "unfile":
                    (d / "STOP").unlink(missing_ok=True)
                elif act in ("status", "begin", "stop"):
                    if act == "begin" and d in (self.a, self.b) and os.stat(d).st_ino == self.dirs["A" if d == self.a else "B"]:
                        continue  # a real begin at home goes on
                    with self.silent(quiet):
                        said, text = self.look(act, d)
                    named |= self.named(text)
                    if act == "stop" and said in (EVERY, PART):
                        meant |= {x for x in "AB" if self.where(x) == d or self.home[x] == d}
                meant |= {x for x in "AB" if (self.where(x) / "STOP").exists() or (self.home[x] / "STOP").exists()}
            self.put_home()
            (self.a / "STOP").unlink(missing_ok=True)
            (self.b / "STOP").unlink(missing_ok=True)
            got = {x for x in "AB" if self.ended(x) is True}
            self.assertLessEqual(named, got, (seed, story))
            self.assertLessEqual(got, meant, (seed, story))
            for k, v in (("held", named), ("ended", got), ("open", set("AB") - got)):
                seen[k] += len(v)
        self.assertGreater(min(seen.values()), 8, seen)


if __name__ == "__main__":
    unittest.main()
