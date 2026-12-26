"""Round 19, class C (brief gate5-runner2-round19.md): guard and export files are told apart by what they are, never by a word in
them. All 9 pairs of (guard, export, damaged) on the two-file step, the same three on the one-file step, the spellings of
rt-gremlin guard_exempt on both; and (addendum) the test helper completes no malformed case. Synthetic data only."""
import io
import contextlib
import datetime as dt
import itertools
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
import oracle_facts as O  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round18_evidence as r18  # noqa: E402

refused = r13.refused
NO_GUARD = "THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_GUARD_WITH_--evidence"
IS_GUARD = "THE_EXPORT_FILE_IS_GUARD_EVIDENCE:NOTHING_BEGUN_GIVE_THE_EXPORT_WITH_--production-export"
HALTS = ("RAILWAY_CONFIG_APPLY_USED", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD")


class Files(r18.Base):
    STEPS = ("secret-commit", "compliance-commission")

    def at(self, step):
        self.fresh_run()
        if step == "secret-commit":
            self.ready()
            self.guard, self.export = self.files()
        else:
            self.history(*r18.before(step))
            self.guard = {**T.commission_guard(), "compliance_variable_names": rs.guard_names(self.run, self.frozen)}
            self.export = rs.commission_export(self.frozen, self.run)

    def begin_step(self, step, evidence, export=None):
        argv = ["begin", step, "--run", str(self.run), "--plan", str(self.plan), "--evidence", evidence]
        with contextlib.redirect_stdout(io.StringIO()), patch.object(sr, "open_blockers", lambda n: []):
            return refused(sr.main, argv + (["--production-export", export] if export else []))

    def assertOpen(self, step, open_, note):
        st = sr.status(self.run)
        self.assertEqual((st["stopped"], self.status_of(step)), (not open_, None), note)

    def test_all_nine_pairs(self):
        """(what is in the guard slot, what is in the export slot) -> the refusal, and whether the run goes on. damaged: a guard
        cut off (its keys can be read)."""
        want = {("guard", "export"): (None, True), ("guard", "guard"): (IS_GUARD, True), ("guard", "damaged"): ("EVIDENCE_MALFORMED", True),
                ("export", "guard"): (NO_GUARD, True), ("export", "export"): (NO_GUARD, True), ("export", "damaged"): (NO_GUARD, True),
                ("damaged", "guard"): ("EVIDENCE_MALFORMED", True), ("damaged", "export"): ("EVIDENCE_MALFORMED", True),
                ("damaged", "damaged"): ("EVIDENCE_MALFORMED", True)}
        self.assertEqual(set(want), set(itertools.product(("guard", "export", "damaged"), repeat=2)))
        for (a, b), (code, open_) in want.items():
            self.at("secret-commit")
            file = {"guard": self.ev(self.guard), "export": self.ev(self.export), "damaged": self.text(json.dumps(self.guard)[:-3])}
            self.assertEqual(self.begin_step("secret-commit", file[a], file[b]), code, (a, b))
            if code is None:
                self.assertEqual(self.status_of("secret-commit"), "UNKNOWN")
                continue
            self.assertOpen("secret-commit", open_, (a, b))
            if open_:  # and the right files then begin the step
                again = self.ev({**self.guard, "captured_at": rs.captured_at(0)}) if a == "damaged" else file["guard"]  # round 28: after a file that left a record the guard is read again
                self.assertIsNone(self.begin_step("secret-commit", again, file["export"]), (a, b))

    def test_the_one_file_step(self):
        for what, code, open_ in (("export", NO_GUARD, True), ("damaged", "EVIDENCE_MALFORMED", True), ("guard", None, True)):
            self.at("compliance-commission")
            file = {"guard": self.ev(self.guard), "export": self.ev(self.export), "damaged": self.text(json.dumps(self.guard)[:-3])}
            self.assertEqual(self.begin_step("compliance-commission", file[what], file["export"]), code, what)
            if code is not None:
                self.assertOpen("compliance-commission", open_, what)

    @rs.types_the_phrase()
    def test_the_fatal_rule_of_a_well_formed_guard(self):
        """Also with a guard in both slots: the fatal fact comes first."""
        for step in self.STEPS:
            for second in ("export", "guard"):
                self.at(step)
                bad = self.ev({**self.guard, "railway_config_apply_used": True})
                other = {"export": self.ev(self.export), "guard": bad}[second]
                self.assertEqual(self.begin_step(step, bad, other), "RAILWAY_CONFIG_APPLY_USED")
                self.assertOpen(step, False, step)

    def spellings(self, facts):
        """The three forms of rt-gremlin guard_exempt; each also holds the word production_export."""
        both = {**facts, "production_export": {"x": 1}}
        escaped = json.dumps(both).replace("railway_config", "railway\\u005fconfig").replace("deployment_status", "deployment\\u005fstatus")
        return {"python repr": repr(both), "escaped keys, double comma": escaped.replace("}", ",,}", 1),
                "letter case, NaN": json.dumps({**both, "n": float("nan")}).replace("railway_config_apply_used", "Railway_Config_Apply_Used")}

    @rs.types_the_phrase()
    def test_no_word_exempts_a_file(self):
        for step in self.STEPS:
            self.at(step)
            for name in self.spellings(self.guard):
                for fatal in (True, False):  # round 26: refused in any of these forms, whatever it says
                    self.at(step)
                    text = self.spellings({**self.guard, "railway_config_apply_used": fatal})[name]
                    got = self.begin_step(step, self.text(text), self.ev(self.export))
                    self.assertTrue(got.startswith("EVIDENCE_"), (step, name, got))
                    self.assertOpen(step, True, (step, name))

    @rs.types_the_phrase()
    def test_an_ordinary_wrong_file_ends_nothing(self):
        """Any other JSON, or text that names no guard key: plain, and then the right file begins the step. Round 26: the same
        content plus one word of a guard is refused as well, and leaves a record."""
        for step in self.STEPS:
            self.at(step)
            wrong = {"readback": json.dumps(self.close_evidence()), "attestation": json.dumps(rs.att("merge")), "empty object": "{}",
                     "binding": json.dumps({"schema": 1, "services": {"a": ["railway config apply used?"]}}),
                     "names a guard key in a value": json.dumps({"note": "compliance_deployments"}),
                     "an export with a field too many": json.dumps({**self.export, "x": 1}),
                     "twice a key": '{"note": 1, "note": 2}', "cut off": '{"note": "cut off', "a list": "[1]", "empty": ""}
            for name, text in wrong.items():
                got = self.begin_step(step, self.text(text), self.ev(self.export))
                self.assertIsNotNone(got, name)
                self.assertNotIn(got, HALTS, name)
                self.assertOpen(step, True, (step, name))
            self.assertIsNone(self.begin_step(step, self.ev(self.guard), self.ev(self.export)))
            for name in ("readback", "empty object", "twice a key", "cut off"):
                self.at(step)
                text = wrong[name].replace("{", '{"Stopped_At": "past config.load", ', 1)
                got = self.begin_step(step, self.text(text.replace(", }", "}")), self.ev(self.export))
                self.assertTrue(got.startswith(("EVIDENCE_", "GUARD_EVIDENCE_MALFORMED")), (name, got))
                self.assertOpen(step, True, (step, name))
                self.assertEqual([x["kind"] for x in sr.status(self.run)["guard_doubts"]], ["UNJUDGED"], name)

    def test_a_file_cut_off_in_the_middle(self):
        """An export or a readback cut short in the guard slot (a full disk, a broken copy): it names captured_at, which every
        evidence has, and no key of the guard's own: plain, at every length. (So is a guard cut short: the next test.)"""
        for step in self.STEPS:
            self.at(step)
            for what, text in (("export", json.dumps(self.export)), ("readback", json.dumps(self.close_evidence()))):
                self.assertTrue("captured_at" in text or "unrelated_staged_changes" in text)
                for k in (1, 2, 3, 4):
                    cut = text[:len(text) * k // 4 - 1]
                    got = self.begin_step(step, self.text(cut), self.ev(self.export))
                    self.assertEqual((got, sr.status(self.run)["stopped"]), ("EVIDENCE_MALFORMED", False), (step, what, k))
            self.assertIsNone(self.begin_step(step, self.ev(self.guard), self.ev(self.export)))

    def test_a_guard_cut_off_in_the_middle(self):
        for step in self.STEPS:
            for own in ("railway_config_apply_used", "compliance_deployments", "compliance_variable_names"):
                self.at(step)
                got = self.begin_step(step, self.text(json.dumps({"captured_at": self.guard["captured_at"], own: self.guard[own]})[:-1]),
                                      self.ev(self.export))
                self.assertEqual(got, "EVIDENCE_MALFORMED", own)
                self.assertOpen(step, True, (step, own))  # round 22 (Q-b)

    @rs.types_the_phrase()
    def test_bytes_that_are_no_text_state_nothing(self):
        for step in self.STEPS:
            self.at(step)
            p = self.text("")
            Path(p).write_bytes(b"\xff\xfe\x00{}")
            self.assertEqual(self.begin_step(step, p, self.ev(self.export)), "EVIDENCE_NOT_UTF8")
            self.assertOpen(step, True, step)

    def test_what_names_a_guard_key(self):
        marks = ("compliance_deployments", "compliance_variable_names", "railway_config_apply_used", "stopped_at", "staged_on_compliance")
        for k in marks:
            for spelled in (k, k.upper(), k.title(), k.replace("_", "-"), k.replace("_", "")):
                for obj in ({spelled: 1}, {"a": [{"b": {spelled: None}}]}, [[{spelled: {}}]]):
                    self.assertTrue(sr.names_guard_key(obj), obj)
        for obj in ({}, {"captured_at": 1, "unrelated_staged_changes": 0, "deployment_status": "SUCCESS"}, {"a": list(marks)}, {"not_stopped_at_all": 1}, 7, None):
            self.assertFalse(sr.names_guard_key(obj), obj)
        self.at("secret-commit")
        self.assertFalse(sr.names_guard_key(self.export))


class NothingCompletesACloseEvidence(r18.Base):
    def test_secret_commit_without_a_key_refuses_through_the_real_command(self):
        """The real close, no test helper between: each key left out refuses, the two proofs of round 18 and 19 among them."""
        g, e = self.files()
        self.assertIsNone(self.begin(self.ev(g), self.ev(e)))
        begun = dt.datetime.fromisoformat(sr.chain_record(sr.open_run(self.run, self.plan)[0].chain, "secret-commit", "UNKNOWN")["at"])
        good = {**self.close_evidence(), "committed_at": (begun + dt.timedelta(microseconds=1)).isoformat()}  # round 21

        export = rs.close_export(self.frozen, self.run, "secret-commit", good)

        def close(ev, *second):
            with contextlib.redirect_stdout(io.StringIO()):
                return refused(sr.main, ["close", "secret-commit", "--run", str(self.run), "--plan", str(self.plan), "--result", "PASS", "--evidence", self.ev(ev), *second])
        for k in ("live_names_captured_at", "live_variable_names", "captured_at", "staged_names", "services", "staged_services"):
            self.assertEqual(close({a: b for a, b in good.items() if a != k}), "SECRET_COMMIT_SCHEMA", k)
        self.assertEqual(close(good), "CLOSE_EXPORT_REQUIRED")  # round 30
        self.assertIsNone(close(good, "--production-export", self.ev(export)))

    def test_the_helper_leaves_every_close_as_it_is(self):
        for step in ("secret-commit", "compliance-commission", "routing", "capacity"):
            for ev in (self.close_evidence(), {"staged_names": []}, {}):
                argv = ["close", step, "--result", "PASS", "--evidence", self.ev(ev), "--run", str(self.run)]
                self.assertEqual(rs.with_converge_evidence(list(argv), str(self.plan), self.ev), argv)


class TheHelper(unittest.TestCase):
    """Addendum (rt-mutagen runner2_support.py:882): with_converge_evidence completes only what is well formed."""

    def given(self, step, obj, *more):
        """argv after the helper; the evidence object it then names, and whether an export was added."""
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            def write(o, n=[0]):  # noqa: B006
                n[0] += 1
                p = Path(t) / ("w%d.json" % n[0])
                p.write_text(o if type(o) is str else json.dumps(o))
                return str(p)
            first = write(obj)
            argv = ["begin", step, "--evidence", first, "--run", t, *more]
            with patch.object(rs, "commit_guard", lambda frozen, g, run: {**g, "production_export": {"made": "here"}}):
                got = rs.with_converge_evidence(list(argv), write({}), write)
            return got == argv, json.loads(Path(got[got.index("--evidence") + 1]).read_text()) if type(obj) is dict else None, got

    def test_a_malformed_guard_stays_as_the_test_wrote_it(self):
        good = {k: 1 for k in O.GUARD_KEYS}
        for bad in ({k: v for k, v in good.items() if k != "captured_at"}, {**good, "extra": 1}, {}, {"production_export": {}},
                    {**good, "extra": 1, "production_export": {}}, {"captured_at": 1, "production_export": {}},
                    "{", "[]", json.dumps(good)[:-1], json.dumps(good)[:-1] + ',"captured_at": 1}'):
            self.assertTrue(self.given("secret-commit", bad)[0], bad)
        for k in good:
            self.assertTrue(self.given("secret-commit", {x: 1 for x in good if x != k})[0], k)
            self.assertTrue(self.given("secret-commit", {**{x: 1 for x in good if x != k}, "production_export": {}})[0], k)

    def test_a_test_that_names_its_export_keeps_it(self):
        good = {k: 1 for k in O.GUARD_KEYS}
        for g in (good, {**good, "production_export": {}}):
            self.assertTrue(self.given("secret-commit", g, "--production-export", "x")[0])

    def test_what_it_completes(self):
        good = {k: 1 for k in O.GUARD_KEYS}
        same, g, argv = self.given("secret-commit", good)
        self.assertEqual((same, g, "--production-export" in argv), (False, good, True))
        same, g, argv = self.given("secret-commit", {**good, "production_export": {"mine": 1}})
        self.assertEqual((same, g, "--production-export" in argv), (False, good, True))

    def test_the_commission_guard(self):
        with patch.object(rs, "guard_names", lambda run, frozen: ["ALL"]):
            for names, done in ((rs.SHORT_GUARD_NAMES, True), (rs.SHORT_GUARD_NAMES[1:], False), ([], False), (None, False)):
                same, g, _ = self.given("compliance-commission", {"compliance_variable_names": names})
                self.assertEqual((same, g["compliance_variable_names"]), (not done, ["ALL"] if done else names))


if __name__ == "__main__":
    unittest.main()
