"""Round 23, N12: whose stop is it. A directory can stand for two runs: the one whose place it stands at (the key store's anchor of the path) and the one whose very directory it is. A stop
seen or typed there is held for both, by one function; every other word (a marker, a latch, a record) counts for its own run only; and the screen names the runs.
Real commands, real files, synthetic data; a run's word is judged after every directory is back at its own place and the key store answers again."""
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

refused = r18.refused
EVERY, PART = True, "NOT_FOR_EVERY_RUN"


class Killed(BaseException):
    """The process is gone: nothing after it runs."""


class Two(r18.Base):
    """Runs A and B, made once; `again` puts the same directories (the same inodes), files and key-store items back."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(sr, "open_blockers", lambda n: []))
        self.enterContext(patch.object(sr, "retry_wait", lambda s: False))
        self.new_run("baseline")
        self.b, self.b_plan = self.run, self.plan
        self.new_run("baseline")
        self.a, self.a_plan = self.run, self.plan
        self.ids = {x: json.loads((d / "manifest.json").read_text())["run_id"] for x, d in (("A", self.a), ("B", self.b))}
        self.dirs = {"A": os.stat(self.a).st_ino, "B": os.stat(self.b).st_ino}
        self.saved = {d: {f.name: f.read_bytes() for f in d.iterdir()} for d in (self.a, self.b)}
        self.items = {k: dict(v) for k, v in vars(self.ks).items() if type(v) is dict}
        self.home = {"A": self.a, "B": self.b}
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
        shutil.rmtree(self.root / sr.STOP_MARKERS, ignore_errors=True)
        for k, v in self.items.items():
            getattr(self.ks, k).clear()
            getattr(self.ks, k).update(v)
        for k in [k for k, v in vars(self.ks).items() if type(v) is dict and k not in self.items]:
            getattr(self.ks, k).clear()
        shutil.rmtree(self.root / sr.REGISTRY_NAME, ignore_errors=True)  # as after new_run: none is there yet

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
        return ({0: EVERY, 3: PART}[rc] if how == "stop" else None), text

    def named(self, text):
        """The runs a screen says are held, by something that stays."""
        got = set()
        for line in [text, *text.splitlines()]:
            with contextlib.suppress(ValueError):
                x = json.loads(line)
                if type(x) is dict:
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
    def prepare(self, word):
        """The word that is there before the look: for A only, in A's own files or items. (The STOP file and the typed stop are given at the place.)"""
        i = self.ids["A"]
        if word == "a latch":
            self.ks.set_stop(i)
        elif word in ("a FAIL record", "a crash"):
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
            shutil.rmtree(self.root / sr.STOP_MARKERS, ignore_errors=True)
            (self.a / "STOP").unlink(missing_ok=True)

    def test_every_word_at_every_place_by_every_look(self):
        n, wrong = 0, []
        for (what, (move, place, owners)), word, how, quiet in itertools.product(
                places(self).items(), ("the STOP file", "typed", "a FAIL record", "a latch", "a crash", "nothing"), ("status", "begin", "close", "stop"), ("", "A", "B")):
            if (word == "typed") != (how == "stop") and (word == "typed" or word == "nothing"):
                continue  # a typed stop is the look `stop`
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
            self.put_home()
            got = {x: self.ended(x) is True for x in "AB"}
            n += 1
            case = (what, word, how, "silent: " + quiet)
            by_word = set(owners) if word in ("the STOP file", "typed") or how == "stop" else set()
            own = {"A"} if word in ("a FAIL record", "a latch", "a crash") else set()
            # 1. nobody is ended that this was not meant for
            if any(got[x] for x in set("AB") - by_word - own):
                wrong.append((*case, "ended: ", got))
            # 2. what a screen calls held is held; "stopped" without a word more: every owner is
            if not all(got[x] for x in self.named(text)):
                wrong.append((*case, "named and not held", self.named(text), got))
            if said is EVERY and not all(got[x] for x in owners):
                wrong.append((*case, "called stopped", got))
            # 3. with a key store that answers, every owner is held by any look
            if not quiet and not all(got[x] for x in by_word | own):
                wrong.append((*case, "lost", got))
            # 4. whoever is not held although it was meant: the screen says so
            if said is not None and said != "refused" and not all(got[x] for x in by_word) and not any(w in text for w in ("could_not_be_asked", "not_stopped")):
                wrong.append((*case, "not said", got, text[-300:]))
        self.assertEqual(wrong, [])
        self.assertEqual(n, 7 * 3 * (4 * 4 + 1 + 3) - 6)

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
        self.assertIn("BOTH of these runs are stopped by this", text)
        self.assertIn("put each directory back at its own place", text)
        first, last = [json.loads(x) for x in text.splitlines()]
        self.assertEqual(set(first["the_runs_it_stops"]), {a, b})
        self.assertEqual((last["run"], last["stop_held_for"]), ("STOPPED", {a: ["MARKER", "KEY_STORE"], b: ["MARKER", "KEY_STORE"]}))
        self.again()
        self.ks.set_stop(self.ids["B"])  # B is stopped, A is not: a look at A's directory at B's place
        self.swap()
        said, text = self.look("status", self.b)
        st = json.loads(text)
        self.assertEqual((said, st["stop_held_for"], st["not_stopped"]["runs"]), (PART, {b: ["MARKER", "KEY_STORE"]}, [a]))
        self.swap()
        self.assertEqual((self.ended("A"), self.ended("B")), (False, True))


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
                        written = {p.name for p in (self.root / sr.STOP_MARKERS).glob("*")}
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


class Places(Two):
    def test_an_old_marker_of_a_free_path(self):
        """C2: the three orders. A marker of a path is a word about that place: about the run that is anchored there, and about a start there; not about whose directory is put there."""
        marker = lambda d: (self.root / sr.STOP_MARKERS / sr.dir_id(d))  # noqa: E731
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
        """C3: place, own, copy_of, and who is ended by a STOP file and one look there, after everything is back."""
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
