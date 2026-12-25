"""Round 22, Q-b (approved by Andre 2026-12-24 13:51 PT, exactly this scope): a guard file of a wrong shape, or damaged text, is refused plainly with what is wrong, nothing is
begun, and the corrected file passes. A fatal fact that can be read in it ends the run whatever else is wrong, and so do bytes that are no text. By the real begin of both steps.
Synthetic data only."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round19_files as r19f  # noqa: E402

WRONG = "GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN"
USED, PAST, NO_TEXT = "RAILWAY_CONFIG_APPLY_USED", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD", "EVIDENCE_NOT_UTF8"
OTHERS = {"secret-commit": "THIS_IS_THE_GUARD_OF_compliance-commission:NOTHING_BEGUN_GIVE_THE_GUARD_OF_THIS_STEP",
          "compliance-commission": "THIS_IS_THE_GUARD_OF_secret-commit:NOTHING_BEGUN_GIVE_THE_GUARD_OF_THIS_STEP"}
CRASHED = {"deployment_status": "CRASHED", "stopped_at": "config.load"}


def put(key, value):
    return lambda g: {**g, key: value}


def rows(change):
    return lambda g: {**g, "compliance_deployments": [change(x) for x in g["compliance_deployments"]]}


SHAPES = {  # what is wrong: (the change of the guard, what the refusal names)
    "another key": (put("note", "x"), '"note":NOT_OUR_WORDS'),
    "no captured_at": (lambda g: {k: v for k, v in g.items() if k != "captured_at"}, "captured_at"),
    "no names": (lambda g: {k: v for k, v in g.items() if k != "compliance_variable_names"}, "compliance_variable_names"),
    "names in one text": (put("compliance_variable_names", "PORT"), "compliance_variable_names"),
    "a name twice": (lambda g: {**g, "compliance_variable_names": g["compliance_variable_names"] * 2}, "each once"),
    "a name with its value": (lambda g: {**g, "compliance_variable_names": [*g["compliance_variable_names"], "PORT=1"]}, "names only"),
    "a time that is none": (put("captured_at", "2026-02-30T00:00:00Z"), "captured_at"),
    "a time in words": (put("captured_at", "just now"), "captured_at"),
    "a row as Railway shows it": (rows(lambda x: {**x, "id": "a", "createdAt": "b"}), '"createdAt":NOT_OUR_WORDS'),
    "a row more that is empty": (lambda g: {**g, "compliance_deployments": [*g["compliance_deployments"], {}]}, "row 2 of compliance_deployments"),
    "a row more that is a word": (lambda g: {**g, "compliance_deployments": [*g["compliance_deployments"], "CRASHED"]}, "row 2 of compliance_deployments"),
    "in an object of its own": (lambda g: {"guard": g}, '"guard":NOT_OUR_WORDS'),
    "in a list": (lambda g: [g], "Correct it"),
    "a key in capitals": (lambda g: {("Captured-At" if k == "captured_at" else k): v for k, v in g.items()}, '"Captured-At":NOT_OUR_WORDS'),
}
ONLY_WITHOUT_A_FACT = {  # these take away or change what would state the fact
    "false in quotes": (put("railway_config_apply_used", "false"), "without quotes"), "null": (put("railway_config_apply_used", None), "railway_config_apply_used"),
    "zero": (put("railway_config_apply_used", 0), "railway_config_apply_used"), "a list": (put("railway_config_apply_used", [False]), "railway_config_apply_used"),
    "no apply": (lambda g: {k: v for k, v in g.items() if k != "railway_config_apply_used"}, "railway_config_apply_used"),
    "deployments in one text": (put("compliance_deployments", "none"), "compliance_deployments"), "no deployments": (lambda g: {k: v for k, v in g.items() if k != "compliance_deployments"}, "compliance_deployments"),
    "a row without a place": (put("compliance_deployments", [{"deployment_status": "CRASHED"}]), "row 1"), "a status that is a number": (put("compliance_deployments", [{**CRASHED, "deployment_status": 7}]), "row 1"),
    "a status that is a list": (put("compliance_deployments", [{**CRASHED, "deployment_status": ["CRASHED"]}]), "row 1"), "a place that is null": (put("compliance_deployments", [{**CRASHED, "stopped_at": None}]), "row 1"),
    "starting, with an id": (put("compliance_deployments", [{"deployment_status": "BUILDING", "stopped_at": "", "id": "a"}]), "row 1")}
DAMAGE = {  # the text of the guard, damaged
    "a comma too many": lambda t: t.replace(", ", ",, ", 1), "a comma at the end": lambda t: t[:-1] + ",}", "the last bracket gone": lambda t: t[:-1],
    "a quote in front": lambda t: '"' + t, "words in front": lambda t: "I read this: " + t, "words behind": lambda t: t + " that is all", "a comment": lambda t: "// guard\n" + t, "NaN": lambda t: t[:-1] + ', "x": NaN}',
    "a key twice": lambda t: t[:-1] + ', "x": 1, "x": 2}', "a Python print": lambda t: repr(json.loads(t)), "an apostrophe before it": lambda t: "that's it\n" + t}
FACTS = {  # what the file states: (the change of the guard, the code)
    "used": (put("railway_config_apply_used", True), USED), "used, in quotes": (put("railway_config_apply_used", "true"), USED), "used, as a number": (put("railway_config_apply_used", 1), USED),
    "running": (put("compliance_deployments", [CRASHED, {"deployment_status": "SUCCESS", "stopped_at": "config.load"}]), PAST),
    "past config.load": (put("compliance_deployments", [{"deployment_status": "CRASHED", "stopped_at": "listener"}]), PAST),
    "a word nobody knows": (put("compliance_deployments", [{"deployment_status": "NEW_WORD", "stopped_at": "config.load"}]), PAST),
    "stopped, not at config.load": (put("compliance_deployments", [{"deployment_status": "CRASHED", "stopped_at": ""}]), PAST)}
IN_A_ROW = "stopped, not at config.load"  # two values of one row: read where the rows can be read, that is in JSON


class Shape(r19f.Files):
    def give(self, step, text):
        """The begin with that file. (the code, the lines for the operator)."""
        f = Path(self.ev({}))
        f.write_bytes(text if type(text) is bytes else text.encode())
        heard = []

        def with_lines(code, more, real=sr.refused_with):
            heard.append(json.dumps(more))
            return real(code, more)
        with patch.object(sr, "refused_with", with_lines), contextlib.redirect_stderr(io.StringIO()):
            got = self.begin_step(step, str(f), self.ev(self.export))
        return got, " ".join(heard)

    def test_every_wrong_shape_and_the_right_file_after_it(self):
        for step in self.STEPS:
            self.at(step)
            for what, (change, names) in {**SHAPES, **ONLY_WITHOUT_A_FACT}.items():
                got, lines = self.give(step, json.dumps(change(self.guard)))
                self.assertEqual(got, "EVIDENCE_NOT_AN_OBJECT" if what == "in a list" else WRONG, (step, what))
                self.assertIn(names, lines.replace('\\\\"', '"').replace('\\"', '"'), (step, what))
                self.assertOpen(step, True, (step, what))
            for what, damage in DAMAGE.items():
                got, lines = self.give(step, damage(json.dumps(self.guard)))
                self.assertTrue(got.startswith("EVIDENCE_"), (step, what, got))
                self.assertIn("Correct it", lines, (step, what))
                self.assertOpen(step, True, (step, what))
            self.assertIsNone(self.give(step, json.dumps(self.guard))[0])  # the same run, after all of them
            self.assertEqual(self.status_of(step), "UNKNOWN")

    @rs.types_the_phrase()
    def test_the_guard_of_the_other_step(self):
        for step in self.STEPS:
            self.at(step)
            extra = {"staged_on_compliance": {}, "unrelated_staged_changes": 0}
            other = {**self.guard, **extra} if step == "secret-commit" else {k: v for k, v in self.guard.items() if k not in extra}
            self.assertEqual(self.give(step, json.dumps(other))[0], OTHERS[step])
            self.assertOpen(step, True, step)
            self.assertIsNone(self.give(step, json.dumps(self.guard))[0])
            for change, code in FACTS.values():
                self.at(step)
                self.assertEqual(self.give(step, json.dumps(change({**self.guard, **extra} if step == "secret-commit" else {k: v for k, v in self.guard.items() if k not in extra})))[0], code)
                self.assertOpen(step, False, step)

    def test_every_fact_in_every_wrong_shape(self):
        n = 0
        for step in self.STEPS:
            self.at(step)
            for fact, (state, code) in FACTS.items():
                for what, change in {"as it is": lambda g: g, **{w: c for w, (c, _) in SHAPES.items()}}.items():
                    text = json.dumps(change(state(self.guard)))
                    self.assertEqual(sr.guard_fatal_scan(text.encode()), code, (fact, what))
                    n += 1
                for what, damage in DAMAGE.items():
                    text = damage(json.dumps(state(self.guard)))
                    want = None if fact == IN_A_ROW and what not in ("NaN", "a key twice") else code
                    self.assertEqual(sr.guard_fatal_scan(text.encode()), want, (fact, what))
                    n += 1
        self.assertEqual(n, 2 * 7 * (15 + 11))

    @rs.types_the_phrase()
    def test_through_the_real_begin(self):
        """Each shape and each damage once with a fact, the facts in turn: the run ends."""
        for step in self.STEPS:
            facts = [f for f in FACTS if f != IN_A_ROW]
            for n, (what, change) in enumerate({**{w: (lambda g, c=c: json.dumps(c(g))) for w, (c, _) in SHAPES.items()}, **{w: (lambda g, d=d: d(json.dumps(g))) for w, d in DAMAGE.items()}}.items()):
                state, code = FACTS[facts[n % len(facts)]]
                self.at(step)
                self.assertEqual(self.give(step, change(state(self.guard)))[0], code, (step, what))
                self.assertOpen(step, False, (step, what))

    @rs.types_the_phrase()
    def test_a_readback_of_other_services_is_no_guard(self):
        """Round 23, N1: the operator's own readback of the four services (they run: SUCCESS) in the place of the guard says nothing about Compliance."""
        quote = lambda sign: lambda t: "Here's the readback:\n\n" + "\n".join(sign + x for x in t.split("\n")) + "\n\nThat's all.\n"  # noqa: E731
        forms = {**{w: lambda t, d=d: d(" ".join(t.split())) for w, d in DAMAGE.items()}, "words around it": lambda t: "Here's what I read: " + t + " That's all", **{"behind " + s: quote(s) for s in ("> ", "+ ", "| ")}}
        guard = json.dumps(FACTS["running"][0](T.guard()), indent=2)
        for step in self.STEPS:
            self.at(step)
            other = json.dumps({**rs.images_before(self.frozen), "captured_at": rs.captured_at()}, indent=2, sort_keys=True)
            self.assertIn('"deployment_status": "SUCCESS"', other)
            self.assertEqual(self.give(step, other)[0], r19f.NO_GUARD)
            self.assertOpen(step, True, step)
            for what, form in forms.items():
                self.assertNotEqual(form(other), other)
                got, lines = self.give(step, form(other))
                self.assertTrue(got.startswith("EVIDENCE_"), (step, what, got))
                self.assertIn("The guard belongs behind --evidence", lines, (step, what))
                self.assertOpen(step, True, (step, what))
                # the control: the same form of a guard that says SUCCESS of Compliance
                self.assertEqual(sr.guard_fatal_scan(form(guard).encode()), PAST, what)
                self.assertNotIn("belongs behind --evidence", self.give(step, form(json.dumps(self.guard, indent=2)))[1], (step, what))
            self.assertIsNone(self.give(step, json.dumps(self.guard))[0])
            for what in ("a comma too many", "words around it", "behind > "):
                self.at(step)
                self.assertEqual(self.give(step, forms[what](guard))[0], PAST, (step, what))
                self.assertOpen(step, False, (step, what))

    def test_which_key_makes_it_compliance(self):
        status = '"deployment_status": "SUCCESS"'
        for before, want in (('"compliance_deployments": [', PAST), ("'Compliance-Deployments': [", PAST), ('"compliance\\u005fdeployments": [', PAST), ('"a": "compliance_deployments", "b": [', None),
                             ('"a": "\\"compliance_deployments\\": 1", "b": [', None), ('"services": [', None), ('compliance_deployments: [', None)):
            for end in ("}]}", ",,}]}"):
                if "'" not in before and before[0] == '"' or end[0] == ",":
                    self.assertEqual(sr.guard_fatal_scan(("{" + before + "{" + status + end).encode()), want, (before, end))
        for text, want in (('{"a": 1 word "stopped_at": "listener", x', PAST), ("{'a': 1 word 'stopped_at': 'listener', x", PAST), ('{"a": 1 word "stopped_at": "config.load", x', None)):  # only the pairs show it
            self.assertEqual(sr.guard_fatal_scan(text.encode()), want, text)
        for fact, want in (('"stopped_at": "listener"', PAST), ('"railway_config_apply_used": true', USED)):  # these two are the guard's own: facts alone
            for end in ("}", ",,}"):
                self.assertEqual(sr.guard_fatal_scan(("{" + fact + end).encode()), want)

    def test_no_text_at_all(self):
        for step in self.STEPS:
            self.at(step)
            self.assertEqual(self.give(step, b"\xff\xfe\xfd" + b"\x80" * 20)[0], NO_TEXT)
            self.assertOpen(step, True, step)


class Values(unittest.TestCase):
    def test_what_a_value_states(self):
        for key, value, want in (("railway_config_apply_used", True, USED), ("railway_config_apply_used", 2, USED), ("railway_config_apply_used", " Yes ", USED), ("railway_config_apply_used", False, None),
                                 ("railway_config_apply_used", 0, None), ("railway_config_apply_used", "no", None), ("Railway-Config-Apply-Used", True, USED), ("stopped_at", "x", PAST), ("stopped_at", None, None),
                                 ("deployment_status", "", None), ("deployment_status", "crashed", None), ("deployment_status", "ran", PAST), ("deploymentStatus", "SUCCESS", PAST), ("captured_at", "SUCCESS", None),
                                 ("railway_config_apply_used", [True], USED), ("deployment_status", ["CRASHED", "SUCCESS"], PAST), ("deployment_status", ["CRASHED"], None), ("stopped_at", [["listener"]], None)):
            self.assertEqual(sr.guard_fact(key, value), want, (key, value))

    def test_text_that_ends_inside_a_value(self):
        for text, want in (('"deployment_status": "SUCC', PAST), ('"deployment_status": "CRASH', None), ('"deployment_status": "BUILDIN', None), ('"deployment_status": "', None), ('"deployment_status": ', None),
                           ('"stopped_at": "lis', PAST), ('"stopped_at": "config.lo', None), ('"railway_config_apply_used": tru', USED), ('"railway_config_apply_used": fal', None),
                           ('"railway_config_apply_used": truly', None), ('"railway_config_apply_used": 1.', None), ('"railway_config_apply_used": 1', USED), ('"deployment_status": "SUCC\n', None), ('"deployment_status": ["SUCCESS"', PAST), ('"deployment_status": ["CRASHED"', None)):
            self.assertEqual(sr.guard_fatal_scan(('{"compliance_deployments": [{' + text).encode()), want, text)


for _n in [n for n in dir(Shape) if n.startswith("test") and n not in vars(Shape)]:
    setattr(Shape, _n, None)
del _n


if __name__ == "__main__":
    unittest.main()
