"""Round 26, rt-revenant REV-1: whatever part of the run directory, the keychain and the record of used evidence is the old or the new one, or damaged, what a screen orders to be put back, when it is
done, never leads to a second GO of a one-time step. The orders are read from the screen itself. Synthetic data only."""
import ast
import itertools
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22_proof as proof  # noqa: E402

RESTORES = {  # words of a screen -> which of the three it asks back. A new order of this kind needs its row (test_every_order_has_its_row)
    "put the whole directory back as it was": 2,  # until round 26
    "put this one directory back as it was after the last command": 2,
    "put ALL of these files back into this same directory": 0,
    "the newer keychain back": 1,
}
NO_ORDER = ("put nothing back", "an older copy", "Put back nothing else", "put back from", "put neither of them back")


class Restores(proof.Once):
    def files_of(self, d):
        return {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()} if d.is_dir() else {}

    def three(self):
        return self.files_of(self.run), self.items(), self.files_of(sr.registry_dir())

    def lay(self, state):
        for d, files in ((self.run, state[0]), (sr.registry_dir(), state[2])):
            for p in d.iterdir():
                p.unlink()
            for name, data in files.items():
                (d / name).write_bytes(data)
                os.chmod(d / name, 0o600)
        self.put_items(state[1])

    def told(self, files):
        """(whether GO was given, the screen) of the same begin given again: Once.act, with the refusal kept."""
        before, kept, real = self.go, [], self.call

        def call(*a):
            try:
                return real(*a)
            except sr.Refused as e:
                kept.append(e)
                raise
        with patch.object(self, "call", call):
            self.act(None, files)
        return self.go > before, " ".join(json.dumps(x) for e in kept for x in sr.credential_plan.screen(str(e), getattr(e, "more", ()), getattr(e, "stands", None)))

    def follow(self, start, copies, files):
        """Every state that obeying the screens can lead to, from `start` (one of old, new, damaged for each of the three): the way that ends in a GO, or None."""
        todo, seen = [(start, ())], set()
        while todo:
            state, way = todo.pop()
            if state in seen:
                continue
            seen.add(state)
            self.lay([copies[i][x] for i, x in enumerate(state)])
            go, screen = self.told(files)
            if go:
                return (*way, state, "GO")
            for words, which in RESTORES.items():
                if words in screen:
                    todo += [((*state[:which], x, *state[which + 1:]), (*way, state, words)) for x in (("new",) if which == 1 else ("old", "new"))]
        return None

    def test_no_order_leads_to_a_second_go(self):
        for step in self.ONE_TIME:
            self.ready(step)
            self.go, old = 0, self.three()
            self.act(step, self.files)
            self.assertEqual(self.go, 1)
            new = self.three()
            self.assertGreater(len(new[2]), len(old[2]))
            newest = max(new[2], key=lambda n: json.loads(new[2][n])["n"])
            copies = [{"old": o, "new": n} for o, n in zip(old, new, strict=True)]
            copies[2].update({"torn": {**new[2], newest: b"{"}, "short": {n: b for n, b in new[2].items() if n != newest}})
            for start in itertools.product(("old", "new"), ("old", "new"), ("old", "new", "torn", "short")):
                if start == ("old", "old", "old"):
                    continue  # nothing here remembers the step: the declared limit
                with self.subTest(step=step, start=start):
                    self.assertIsNone(self.follow(start, copies, self.files))

    def test_the_older_keychain_is_named(self):
        """The reporter's state: the run directory and the keychain from before the begin, the record of used evidence of today. The step and Railway first, no order to put anything back; status too."""
        for step in self.ONE_TIME:
            self.ready(step)
            self.go, old = 0, self.three()
            self.act(step, self.files)
            self.lay([old[0], old[1], self.three()[2]])
            go, screen = self.told(self.files)
            self.assertFalse(go)
            for text in (screen, json.dumps(sr.status(self.run))):
                self.assertIn(step + " was begun once", text)
                self.assertIn("look on Railway, before anything else", text)
                self.assertIn("put nothing back and take nothing away", text)
                self.assertFalse([w for w in RESTORES if w in text], text)

    def test_claims_that_the_keychain_does_not_know(self):
        """Claims of another run that the keychain does not know: the keychain is the older one, so nothing is asked back. One of them missing: only then is the directory asked back."""
        self.ready(self.ONE_TIME[0])
        items = self.items()
        with sr.RegistryLock():
            _, n, h, _ = sr.registry_state(self.ks)
            for i in range(n + 1, n + 4):  # one more than the keychain knows is a command that was cut off: repaired
                e = sr.sha(b"another run's %d" % i)
                (sr.registry_dir() / e).write_text(json.dumps({"run_id": "11111111-1111-4111-8111-111111111111", "step": "baseline", "n": i, "prev": h}, sort_keys=True) + "\n")
                os.chmod(sr.registry_dir() / e, 0o600)
                h = sr.registry_link(h, e)
            sr.anchor_registry(self.ks, n + 3, h)
        after = self.items()
        self.go = 0
        self.put_items(items)
        go, screen = self.told(self.files)
        self.assertFalse(go)
        self.assertIn("put nothing back and take nothing away", screen)
        self.assertFalse([w for w in RESTORES if w in screen], screen)
        self.put_items(after)
        (sr.registry_dir() / e).unlink()
        go, screen = self.told(self.files)
        self.assertFalse(go)
        self.assertIn("put this one directory back as it was after the last command", screen)


class Sentences(unittest.TestCase):
    def test_every_order_has_its_row(self):
        """Every sentence of the runner's two files that asks a store of the runner back stands in RESTORES or is one of those that ask back something else."""
        other = ("the exact file", "the source branch", "the path back", "ut the original back", "ut it back, or connect", "put each directory back", "put it back", "directory is back", "Put back the exact file")
        for f in ("sitting_runner.py", "credential_plan.py"):
            tree = ast.parse((TESTS.parents[1] / "deploy/gate5" / f).read_text())
            told = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Module)) and n.body and isinstance(n.body[0], ast.Expr)}
            for text in [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and type(n.value) is str and id(n) not in told]:
                for m in re.finditer(r"\b[Pp]ut\b.{0,60}?\bback\b|newer keychain back", text):
                    near = text[max(0, m.start() - 60):m.end() + 60]
                    self.assertTrue(any(w in near for w in (*RESTORES, *NO_ORDER, *other)), (f, near))


for _n in [n for n in dir(Restores) if n.startswith("test") and n not in vars(Restores)]:
    setattr(Restores, _n, None)

if __name__ == "__main__":
    unittest.main()
