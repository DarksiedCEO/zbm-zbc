"""Rounds 26 and 27, rt-revenant REV-1 (twice): in no state of the run directory, the keychain and the record of used evidence does the program order anything of the three to be put back, and in none but the
declared limit does a one-time step get its GO a second time. The screens are read as they are printed. Synthetic data only."""
import ast
import contextlib
import io
import itertools
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parents[1] / "deploy/gate5"), str(TESTS)]
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22_proof as proof  # noqa: E402

# an order to put back; "put nothing back" and "never put" are none
ORDER = re.compile(r"(?<!never )\b[Pp]ut\b(?! nothing\b)[^.;]{0,90}?\bback\b|\b[Rr]estore\b|(?:exact|original|newer|the) (?:exact )?(?:file|directory|manifest|registry|keychain) back\b|PUT_[A-Z_]*BACK")
# what may be put back: a setting on Railway or GitHub, never one of the three
SETTINGS = ("put the source branch back", "Put the path back to the one ledger-switch will set", "put it back as", "put the recorded URL names back to their pre-sitting references", "Put the limits back to the old side of the staged diff", "put source, settings and variables of the touched services back to the old side",
            "Then put everything back to the old side of the kept staged diff", "put the same things back and compare", "ntil you put them back", "First put back whatever made the crash", "NO_DECISION_CAN_ALLOW_THIS_CHANGE_PUT_IT_BACK")


def screen_of(e):
    return " ".join([str(e), *[json.dumps(x) for x in sr.credential_plan.screen(str(e), getattr(e, "more", ()), getattr(e, "stands", None))]])


class Restores(proof.Once):
    def files_of(self, d):
        return {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()} if d.is_dir() else None

    def three(self):
        return self.files_of(self.run), self.items(), self.files_of(sr.registry_dir())

    def lay(self, state):
        """The three as they are to be; None: the directory is not there. The run directory stays the same directory (its inode is its anchor); when it is away it stands outside the private root."""
        away = Path(self.away.name) / "run"
        if away.exists():
            away.rename(self.run)
        for d, files in ((self.run, state[0]), (sr.registry_dir(), state[2])):
            if d.is_dir():
                for p in d.iterdir():
                    p.unlink()
            elif files is not None:
                d.mkdir(mode=0o700)
            for name, data in (files or {}).items():
                (d / name).write_bytes(data)
                os.chmod(d / name, 0o600)
        if state[0] is None:
            self.run.rename(away)
        if state[2] is None and sr.registry_dir().is_dir():
            shutil.rmtree(sr.registry_dir())
        self.put_items(state[1])

    def said(self, act):
        try:
            act()
        except (sr.Refused, SystemExit) as e:
            return screen_of(e)
        return ""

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
        return self.go > before, " ".join(map(screen_of, kept))

    def states(self, step):
        """[{name: contents}] for the run directory, the keychain and the record of used evidence: from before the begin, of now, and each kind of loss."""
        self.ready(step)  # clears what was here before
        self.away = tempfile.TemporaryDirectory()
        self.addCleanup(self.away.cleanup)
        if not self.three()[2]:
            sr.claim_evidence(sr.sha(b"earlier evidence"), "11111111-1111-4111-8111-111111111111", "baseline", self.ks)
        self.go, old = 0, self.three()
        self.act(step, self.files)
        self.assertEqual(self.go, 1)
        new = self.three()
        self.assertGreater(len(new[2]), len(old[2]))
        newest, last = max(new[2], key=lambda n: json.loads(new[2][n])["n"]), max(n for n in new[0] if n.startswith("rec-"))
        oldest = min(old[2], key=lambda n: json.loads(old[2][n])["n"])

        def without(d, n):
            return {k: v for k, v in d.items() if k != n}
        return [{"old": old[0], "new": new[0], "away": None, "no manifest": without(new[0], "manifest.json"), "last record gone": without(new[0], last), "last record cut": {**new[0], last: new[0][last][:40]},
                 "first record gone": without(new[0], "rec-0001.json")},
                {"old": old[1], "new": new[1], "reset": {}},
                {"old": old[2], "new": new[2], "gone": None, "emptied": {}, "short": without(new[2], newest), "torn": {**new[2], newest: b"{"}, "older": without(old[2], oldest),
                 "strange": {**new[2], ".DS_Store": b"x"}}]

    def test_no_order_in_any_state(self):
        for step in self.ONE_TIME:
            copies = self.states(step)
            names = proof.rs.recorded_writer_names(self.run)
            for state in itertools.product(*copies):
                here = [copies[i][x] for i, x in enumerate(state)]
                self.lay(here)
                with patch.object(proof.rs, "recorded_writer_names", lambda d, names=names: names):  # the files are the same good ones in every state
                    go, begin = self.told(self.files)
                with self.subTest(step=step, state=state):
                    # the declared limit: all three from before the begin, and nothing below the private root remembers the step
                    self.assertEqual(go, here == [c["old"] for c in copies], begin)
                    if go:
                        continue
                    self.assertTrue(begin)
                    out = io.StringIO()
                    with patch.object(sr, "confirm", side_effect=sr.Refused("NOT_APPROVED")), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                        stop = self.said(lambda: sr.main(["stop", "--run", str(self.run)]))
                        close = self.said(lambda step=step: self.call("close", step, "--result", "FAIL"))
                    screens = {"begin": begin, "close": close, "stop": stop + out.getvalue()}
                    if state[0] != "away":
                        screens["status"] = json.dumps(sr.status(self.run))
                    for which, text in screens.items():
                        self.assertIsNone(ORDER.search(text), (which, text))
            self.lay([c["new"] for c in copies])

    def test_a_new_run_beside_it(self):
        """R26-REV-2: the first run was given its GO and its record stands; the keychain and the record of used evidence are from before. A new run for the same step: refused, and the first one is named."""
        for step in self.ONE_TIME:
            old = self.states(step)
            first, its_id = self.run, json.loads((self.run / "manifest.json").read_text())["run_id"]
            for what in ("record", "prepared bytes", "damaged record", "no manifest", "unread", "unread record", "another production", "deeper"):
                self.lay([old[0]["new"], old[1]["old"], old[2]["old"]])
                last, stands = max(first.glob("rec-*.json")), first
                if what == "prepared bytes":
                    last.rename(first / (".new-" + "0" * 32))
                elif what == "damaged record":
                    last.write_bytes(b"{")
                elif what == "no manifest":
                    (first / "manifest.json").unlink()
                elif what == "another production":
                    m = json.loads((first / "manifest.json").read_text())
                    m["target"]["project_id"] = "22222222-2222-4222-8222-222222222222"
                    (first / "manifest.json").write_text(json.dumps(m))
                elif what == "deeper":
                    (self.root / "kept").mkdir(mode=0o700, exist_ok=True)
                    stands = first.rename(self.root / "kept/deep")
                self.run = self.root / ("run-%s-%s" % (step, what.replace(" ", "-")))
                self.run.mkdir(mode=0o700)
                self.go = 0
                try:
                    self.history(*proof.STEPS[:proof.STEPS.index(step)])
                    files, real, reads = self.argv(step), sr.names_in, sr.bounded_read

                    def bounded_read(p, limit, code, reads=reads, hidden=what == "unread record", last=last):
                        if hidden and Path(p) == last:
                            raise sr.Refused(code + "_UNREADABLE")
                        return reads(p, limit, code)

                    def names_in(d, real=real, hidden=what == "unread", first=first):
                        if hidden and Path(d) == first:
                            raise PermissionError(13, "x")
                        return real(d)
                    with patch.object(sr, "names_in", names_in), patch.object(sr, "bounded_read", bounded_read):
                        go, screen = self.told(files)
                finally:
                    shutil.rmtree(self.run)
                    self.run = first
                    if stands != first:
                        stands.rename(first)
                with self.subTest(step=step, what=what):
                    self.assertEqual(go, what == "another production", screen)
                    if go:
                        continue
                    unknown = what in ("damaged record", "unread", "unread record")
                    self.assertIn("ONE_TIME_STEP_NOT_KNOWN_FROM_ANOTHER_DIRECTORY" if unknown else "ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY", screen)
                    self.assertIn(str(stands), screen)
                    self.assertIn("it recorded nothing", screen)
                    if not unknown:
                        self.assertIn(its_id[:8], screen)
                        self.assertIn("look on Railway", screen)

    def test_the_older_keychain_is_named(self):
        """The reporter's state of round 25: the run directory and the keychain from before the begin, the record of used evidence of today. The step and Railway first; status too."""
        for step in self.ONE_TIME:
            old = self.states(step)
            self.lay([old[0]["old"], old[1]["old"], old[2]["new"]])
            go, screen = self.told(self.files)
            self.assertFalse(go)
            for text in (screen, json.dumps(sr.status(self.run))):
                self.assertIn(step + " was begun once", text)
                self.assertIn("look on Railway, before anything else", text)
                self.assertIn("put nothing back and take nothing away", text)


class Sentences(unittest.TestCase):
    def test_no_text_of_the_program_orders_it(self):
        """Every string of the runner's files and every line of the checklist, whatever state prints it."""
        for name in ("sitting_runner", "credential_plan", "freeze_plan", "writer_binding", "provision_operator", "capacity_report", "converged_values_readback"):
            tree = ast.parse((TESTS.parents[1] / "deploy/gate5" / (name + ".py")).read_text())
            told = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.ClassDef | ast.Module) and n.body and isinstance(n.body[0], ast.Expr)}
            for text in [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and type(n.value) is str and id(n) not in told]:
                for m in ORDER.finditer(text):
                    near = text[max(0, m.start() - 60):m.end() + 60]
                    self.assertTrue(any(w in near for w in SETTINGS) or "approved" in near or "B2" in near, (name, near))  # the test restore of the B2 backup is a step of the sitting
        text = " ".join((TESTS.parents[1] / "docs/deploy/gate5-sitting-checklist.md").read_text().split())
        for m in ORDER.finditer(text):
            if m.group(0).lower() != "restore":
                near = text[max(0, m.start() - 80):m.end() + 80]
                self.assertTrue(any(w in near for w in ("from a backup after secret-provision", "are BOTH put back", *SETTINGS)), near)

    def test_what_counts_as_an_order(self):
        for text in ("put this one directory back as it was", "Put the exact file back into it", "put it back, or connect its disk", "the newer keychain back, then", "the directory back at its place", "the manifest back)", "PUT_THE_ORIGINAL_DIRECTORY_BACK", "restore the keychain"):
            self.assertIsNotNone(ORDER.search(text), text)
        for text in (sr.NOTHING_BACK, "never put one back"):
            self.assertIsNone(ORDER.search(text), text)


for _n in [n for n in dir(Restores) if n.startswith("test") and n not in vars(Restores)]:
    setattr(Restores, _n, None)

if __name__ == "__main__":
    unittest.main()
