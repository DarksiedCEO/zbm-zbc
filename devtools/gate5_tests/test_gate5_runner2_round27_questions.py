"""Round 27, item 9 (rt-inquisitor INQ-1): every typed question of the program, each answered "no": the last lines never ask for the phrase and end at the coordinator. The question whether something was deployed by hand is one
of its own, and any answer but its yes is a finding that stays on the screens. A whole sitting by the runner's own commands (honest_operator). Synthetic data only."""
import ast
import contextlib
import io
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import credential_plan as cp  # noqa: E402
import honest_operator as h  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round22b_operator as operator  # noqa: E402
from table_pins import K  # noqa: E402

CONFIRM = sr.confirm  # the real one: the fixtures replace it
STEPS = [s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission"]
BY_HAND = "NOTHING WAS DONE BY HAND"
FINDING = "HAND_DEPLOYMENT:NOT_RULED_OUT:CALL_THE_COORDINATOR"
WITH_A_COMMIT = {"production-branch-repoint", "ledger-switch", "owner-limits", "crash-notification", "schedule-activation", "closed-configuration", "secret-commit", "compliance-commission", "routing", "owner-activation:ledger", "owner-activation:legal", "owner-activation:compliance", "owner-activation:finance",
                 "owner-activation:seo", "control-activation", "portal"}
# Every place that asks a person: function -> how many questions, and where its "no" is followed.
QUESTIONS = {("_begin", "nothing_by_hand"): 1, ("export_first", "guard_doubt"): 1, ("_begin", "confirm"): 1, ("_begin", "confirm_custody"): 1, ("_begin", "confirm_decisions"): 1, ("_close_locked", "confirm"): 1, ("_close_locked", "confirm_decisions"): 1, ("_close_locked", "confirm_replaced"): 1,
             ("_close_locked", "nothing_by_hand"): 1, ("nothing_by_hand", "confirm"): 1, ("confirm_custody", "confirm"): 1, ("confirm_replaced", "confirm"): 1, ("confirm_replaced", "ask"): 1, ("confirm", "ask"): 1,
             ("confirm_decisions", "read_fingerprint"): 1, ("read_fingerprint", "input"): 1, ("ask", "input"): 1, ("guard_doubt", "ask"): 1, ("guard_first", "guard_doubt"): 1, ("_stop", "confirm"): 1,
             ("stop_without_the_records", "confirm"): 1}


class NoIsFollowed:
    """What stands behind a declined question."""

    def ends_well(self, code, more, phrases, where):
        text = json.dumps(cp.screen(code, more, None))
        for p in phrases:
            self.assertNotIn(p.rsplit(" ", 1)[0], text, where)
        self.assertNotRegex(text, r"(?i)\btype\b|exactly as", where)
        self.assertRegex(text, r"(?i)(contact|call) the coordinator", where)


class Sitting(NoIsFollowed, operator.Sitting):
    def test_every_question_of_a_sitting(self):
        self.begin_a_sitting()
        asked, seen, said = [], {}, []
        answers = ["no", "I do not know", "", "yes", "No, seo was redeployed"]

        def ask(prompt):
            found = re.search('Type exactly "([^"]+)"', prompt)
            if found is None:
                return self.looks_it_up(prompt)
            phrase = found.group(1)
            word = BY_HAND if phrase.startswith(BY_HAND) else phrase.split(" ")[0]
            asked.append(phrase)
            if word in seen.setdefault(self.now, []):
                return phrase
            seen[self.now].append(word)
            said.append(word)
            return answers[len(said) % len(answers)]

        def through(send):
            for _ in range(8):
                del asked[:]
                n = len(said)
                no = send()
                if no is None:
                    return
                self.assertEqual(len(said), n + 1, (self.now, no))  # nothing else refuses
                self.ends_well(no, self.told, asked, (self.now, no))
                self.assertEqual(no == FINDING, said[-1] == BY_HAND, self.now)
                if self.now != ("baseline", "init"):
                    self.assertIs(self.state()[1], False, self.now)
            self.fail(self.now)
        by_hand = []
        with patch.object(sr, "confirm", CONFIRM), patch.object(sr, "ask", ask):
            self.assertIsNone(self.command("init"))
            for step in STEPS:
                self.now = (step, "begin")
                through(lambda step=step: self.begin(step, self.files(step)))
                if by_hand:  # what was found stands before the orders of every later begin
                    self.assertLess(self.screen.index("HAND_DEPLOYMENT"), self.screen.index('"actions"'), step)
                if step in h.CLOSED_BY_BEGIN:
                    continue
                self.now = (step, "close")
                through(lambda step=step: self.close(step, self.close_file(step)))
                if BY_HAND in seen[self.now]:
                    by_hand.append(step)
                self.assertEqual("HAND_DEPLOYMENT" in self.screen, bool(by_hand), step)
        self.assertEqual(set(by_hand), WITH_A_COMMIT | {"capacity"})
        for step in STEPS:
            self.assertIn("BEGIN", seen[step, "begin"])
            if step not in h.CLOSED_BY_BEGIN:
                self.assertIn("CLOSE", seen[step, "close"])
        self.assertIn("HELD", seen["production-branch-repoint", "begin"])
        doubts = sr.status(self.run)["guard_doubts"]
        self.assertEqual([(x["kind"], x["step"], x["facts"]) for x in doubts], [("HAND_DEPLOYMENT", s, []) for s in STEPS if s in by_hand])
        self.assertIn("SITTING1_COMPLETE", self.screen)

    def test_a_fail_and_a_stop_that_are_declined(self):
        self.begin_a_sitting()
        self.assertIsNone(self.command("init"))
        self.assertIsNone(self.begin("baseline", self.files("baseline")))
        for send in (lambda: self.close("baseline", None, "FAIL"), lambda: self.command_stop()):
            asked = []
            with patch.object(sr, "confirm", CONFIRM), patch.object(sr, "ask", lambda p, asked=asked: asked.append(re.search('"([^"]+)"', p).group(1)) or "no"):
                no = send()
            self.assertEqual(no, "NOT_APPROVED")
            self.ends_well(no, self.told, asked, asked)
            self.assertIs(self.state()[1], False)

    def test_a_stop_that_only_the_key_store_took_behind_every_question(self):
        """Item 37: whichever question waits, the refusal says that the run is stopped, and nothing that sends him back to the same command."""
        for word, step, action in (("BEGIN", "merge", "begin"), ("CLOSE", "merge", "close"), ("HELD", "production-branch-repoint", "begin"), (BY_HAND, "closed-configuration", "close")):
            self.begin_a_sitting()
            self.assertIsNone(self.command("init"))
            for name in STEPS[:STEPS.index(step) + 1]:
                act = [("begin", lambda name=name: self.begin(name, self.files(name)))] + ([] if name in h.CLOSED_BY_BEGIN else [("close", lambda name=name: self.close(name, self.close_file(name)))])
                for what, send in act:
                    if (name, what) != (step, action):
                        if name != step or action == "close":
                            self.assertIsNone(send(), name)
                        continue

                    def ask(prompt):
                        phrase = re.search('"([^"]+)"', prompt).group(1)
                        if not phrase.startswith(word):
                            return phrase
                        self.ks.set_stop(json.loads((self.run / "manifest.json").read_text())["run_id"])
                        return "no"
                    with patch.object(sr, "confirm", CONFIRM), patch.object(sr, "ask", ask):
                        self.assertEqual(send(), "RUN_STOPPED_DURING_COMMAND", (word, step))
                    self.assertNotIn("shows it once more", json.dumps(cp.screen("RUN_STOPPED_DURING_COMMAND", self.told, None)))
                    self.assertIs(self.state()[1], True)
            h.rs.restart(self)

    def command_stop(self):
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                sr.main(["stop", "--run", str(self.run)])
            except sr.Refused as e:
                self.told = e.more
                return str(e)


class OneQuestion(NoIsFollowed, unittest.TestCase):
    def test_there_is_no_other_question(self):
        got = {}

        def walk(node, where):
            for c in ast.iter_child_nodes(node):
                name = getattr(c.func, "id", "") if isinstance(c, ast.Call) else ""
                if name in {n for _, n in QUESTIONS} and where and where[-1] != "items_gone":  # its `ask` is a look into the key store
                    got[where[-1], name] = got.get((where[-1], name), 0) + 1
                walk(c, (*where, c.name) if isinstance(c, ast.FunctionDef) else where)
        walk(ast.parse((GATE5 / "sitting_runner.py").read_text()), ())
        self.assertEqual(got, QUESTIONS)

    def refused(self, answer, act, *a):
        def ask(prompt):
            if isinstance(answer, Exception):
                raise answer
            return answer
        with patch.object(sr, "ask", ask), patch.object(sr, "say", lambda *a: None), sr.signals_blocked(), self.assertRaises(sr.Refused) as no:
            act(*a)
        return no.exception

    def test_each_answer_that_is_not_the_phrase(self):
        for phrase in ("BEGIN routing 0a1b2c3d", "CLOSE routing PASS 0a1b2c3d", "CLOSE routing FAIL 0a1b2c3d", BY_HAND + " 0a1b2c3d"):
            for answer, mistyped in (("no", False), ("", False), (phrase.lower(), True), (phrase + " ", True), ("  " + phrase, True), (phrase[:-1], False), (sr.Refused("NOT_APPROVED"), False)):
                e = self.refused(answer, CONFIRM, phrase)
                self.assertEqual((str(e), e.mistyped), ("NOT_APPROVED", mistyped), (phrase, answer))
                self.ends_well(str(e), e.more, [phrase], phrase)
                if not phrase.startswith(BY_HAND):
                    self.assertEqual("mistyped" in json.dumps(e.more), mistyped)
            self.assertEqual(str(self.refused(sr.Refused("TERMINAL_REQUIRED"), CONFIRM, phrase)), "TERMINAL_REQUIRED")

    def test_a_replaced_deployment_and_a_decision(self):
        run = types.SimpleNamespace(d=Path("/nowhere"), head_code=lambda: "0a1b2c3d")
        images = {"ledger": "sha256:" + "ab" * 32}
        for by in ("typed", "typed: the last 12 characters of its digest, looked up on Railway"):
            e = self.refused("no", sr.confirm_replaced, run, images, {"ledger": {"deployment_id": "x", "confirmed_by": by, "differs": []}})
            self.assertEqual(str(e), "REPLACEMENT_NOT_CONFIRMED:ledger")
            self.ends_well(str(e), e.more, ["REPLACE ledger 0a1b2c3d"], by)
        rows = sr.decisions()
        with contextlib.redirect_stdout(io.StringIO()), patch.object(sr, "read_fingerprint", lambda *a: "no"), sr.signals_blocked(), self.assertRaises(sr.Refused) as no:
            sr.confirm_decisions(rows)
        self.ends_well(str(no.exception), no.exception.more, [], "decisions")

    def test_mistyped_is_no_finding(self):
        """The right words in small letters: no record, and the same question comes again."""
        run = types.SimpleNamespace(chain=[], head_code=lambda: "0a1b2c3d")
        with contextlib.redirect_stdout(io.StringIO()), patch.object(sr, "write_doubt", side_effect=AssertionError):
            self.assertEqual(str(self.refused(BY_HAND.lower() + " 0a1b2c3d", sr.nothing_by_hand, run, "routing", "ab")), "NOT_APPROVED")
            for near in ("SOMETHING WAS DONE BY HAND 0a1b2c3d", "NOTHING WAS DONE BY HANS 0a1b2c3d", "NOT NOTHING WAS DONE BY HAND 0a1b2c3d"):
                with self.assertRaises(AssertionError):  # a finding: it would be written
                    self.refused(near, sr.nothing_by_hand, run, "routing", "ab")

    def test_a_finding_that_cannot_be_written(self):
        run = types.SimpleNamespace(chain=[], head_code=lambda: "0a1b2c3d")
        with contextlib.redirect_stdout(io.StringIO()), patch.object(sr, "write_doubt", side_effect=OSError(28, "x")):
            e = self.refused("no", sr.nothing_by_hand, run, "routing", "ab")
        self.assertEqual(str(e), FINDING)
        self.assertIn("could_not_be_recorded", json.dumps(e.more))
        self.ends_well(str(e), e.more, [BY_HAND + " x"], "")


for _n in [n for n in dir(operator.Sitting) if n.startswith("test") and n not in vars(Sitting)]:
    setattr(Sitting, _n, None)

if __name__ == "__main__":
    unittest.main()
