"""Round 18, class C, E and F (brief gate5-runner2-round18.md): evidence is read in one order only: raw bytes, strict parse,
the closed schema of the ORIGINAL, and only then a transform, an identity or a claim. The production export of secret-commit
is its own file. Entry points are the real commands. Synthetic data only."""
import ast
import contextlib
import copy
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import sitting_runner as sr  # noqa: E402
import export_rows as X  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
from table_pins import K  # noqa: E402

refused, svc = r13.refused, r13.svc
STEPS = [s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission"]


def before(name):
    return STEPS[:STEPS.index(name)]


class Base(r13.LiveBase):
    WRITTEN = ["client-portal.PORTAL_EVIDENCE_KEY", "compliance.COMPLIANCE_LEGAL_CALLER_TOKEN", "compliance.COMPLIANCE_LEGAL_TOKEN", "ledger.LEDGER_CALLERS", "legal.LEGAL_LINK_TAG_KEY"]

    def setUp(self):
        super().setUp()
        self.ready()

    def ready(self):
        if not (self.run / "manifest.json").exists():
            rs.chain_pass(self.run, self.plan)
        facts = self.writer_state(self.WRITTEN)
        self.history(*before("secret-commit"), facts={"secret-provision": facts})

    def files(self, staged=False, guard=None, change=lambda e: None):
        """The two files of begin secret-commit: (guard, export)."""
        guard = guard or T.guard()
        if guard["compliance_variable_names"] == rs.SHORT_GUARD_NAMES:
            guard = {**guard, "compliance_variable_names": rs.guard_names(self.run, self.frozen)}  # round 21: as the export beside it has them
        g = rs.commit_guard(self.frozen, guard, self.run, staged)
        e = g.pop("production_export")
        change(e)
        return g, e

    def text(self, s):
        return self.ev(None, raw=s)

    def begin(self, guard, export=None):
        """The real command line; guard and export are file paths."""
        argv = ["begin", "secret-commit", "--run", str(self.run), "--plan", str(self.plan), "--evidence", guard]
        with contextlib.redirect_stdout(self.out):
            return refused(sr.main, argv + (["--production-export", export] if export else []))

    def close_evidence(self, **kw):
        return {"staged_services": sorted({n.split(".")[0] for n in self.WRITTEN}), "staged_names": list(self.WRITTEN),
                "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": rs.captured_at(),
                "services": T.readback(new=("ledger",)), "live_variable_names": rs.live_names(self.frozen, self.run),
                "live_names_captured_at": rs.captured_at(), **kw}


class ExportIsItsOwnFile(Base):
    def test_every_fault_of_the_export_is_a_plain_refusal(self):
        """A typing or copy fault in the export never ends the run: the corrected file begins the step."""
        j = json.dumps
        faults = {
            "double comma": lambda e: j(e).replace('"stagedChanges": []', '"stagedChanges": [],,', 1),
            "key twice": lambda e: j(e).replace('"tcpProxies": []', '"tcpProxies": [], "tcpProxies": []', 1),
            "zero-width space": lambda e: j({**e, "limitations": ["a\u200bb"]}),
            "NaN": lambda e: j(e).replace('"sizeMB": 5000', '"sizeMB": NaN', 1),
            "cut off": lambda e: j(e)[:-40], "empty": lambda e: "", "a list": lambda e: "[]", "not UTF-8": lambda e: None,
            "guard keys in it": lambda e: j({**e, **T.guard()}), "a fatal fact in it": lambda e: j({**e, "railway_config_apply_used": True}),
            "a secret": lambda e: j({**e, "limitations": ["Bearer abcdef12"]}), "drift": lambda e: j({**e, "services": e["services"][1:]})}
        for name, fault in faults.items():
            with self.subTest(name):
                g, e = self.files()
                raw = fault(e)
                p = self.text(raw or "")
                if raw is None:
                    Path(p).write_bytes(b"\xff\xfe{}")
                self.assertIsNotNone(self.begin(self.ev(g), p))
                self.assertFalse(sr.status(self.run)["stopped"])
                self.assertIsNone(self.status_of("secret-commit"))
        g, e = self.files()
        self.assertIsNone(self.begin(self.ev(g), self.ev(e)))
        rec = sr.open_run(self.run, self.plan)[0].chain[-1]
        self.assertEqual((rec["evidence_sha256"], rec["facts"]["evidence_parts"]),
                         (sr.evidence_identity(g), [sr.evidence_identity(e)]))

    @rs.types_the_phrase()
    def test_the_guard_keeps_its_fatal_rule(self):
        g, e = self.files()
        for bad, ends in (({**g, "railway_config_apply_used": True}, True), ({**g, "railway_config_apply_used": True, "extra": 1}, False), ({**g, "extra": 1}, False), ({**g, "captured_at": "x"}, False)):
            with self.subTest(bad=bad):  # round 22 (Q-b): a wrong shape alone is refused
                self.fresh_run()
                self.ready()
                self.assertIsNotNone(self.begin(self.ev(bad), self.ev(e)))
                self.assertEqual(sr.status(self.run)["stopped"], ends)

    @rs.types_the_phrase()
    def test_one_file_with_both(self):
        """It has guard keys and not the guard's shape, or is damaged: refused, whatever it says (round 26)."""
        g, e = self.files()
        both = json.dumps({**g, "production_export": e})
        for raw, code in ((both, "GUARD_EVIDENCE_MALFORMED:NOTHING_BEGUN_CORRECT_THE_FILE_AND_GIVE_IT_AGAIN"), (both.replace(": 5000", ": NaN", 1), "EVIDENCE_NON_FINITE_NUMBER"),
                          (both.replace('"railway_config_apply_used": false', '"railway_config_apply_used": true,,'), "EVIDENCE_MALFORMED")):
            self.assertEqual(self.begin(self.text(raw)), code)
            self.assertIs(sr.status(self.run)["stopped"], False)
            self.fresh_run()
            self.ready()

    def test_only_secret_commit_takes_one(self):
        self.assertEqual([s["name"] for s in K.sitting_runner.STEPS if s["pre_export"]], ["secret-commit", "compliance-commission"])
        g, e = self.files()
        self.assertEqual(self.begin(self.ev(g)), "SECRET_COMMIT_EXPORT_REQUIRED")
        self.fresh_run()
        self.history("baseline", "decisions", "production-branch-repoint")
        self.assertEqual(refused(self.call, "begin", "merge", "--production-export", self.ev(e)), "STEP_TAKES_NO_PRODUCTION_EXPORT")

    def test_the_export_is_single_use_and_checked_again_after_the_confirmation(self):
        g, e = self.files()
        with patch.object(sr, "evidence_claims", lambda ks: {sr.evidence_identity(e): {"run_id": "other", "step": "secret-commit"}}):
            self.assertEqual(self.begin(self.ev(g), self.ev(e)), "EVIDENCE_ALREADY_USED")
        real, n = sr.verify_facts, []

        def count(kind, *a, **k):
            n.append(kind)
            return real(kind, *a, **k)
        with patch.object(sr, "verify_facts", count):
            self.assertIsNone(self.begin(self.ev(g), self.ev(e)))
        self.assertEqual(n.count("writer_export"), 2)

    def test_other_facts_at_the_second_check_begin_nothing(self):
        g, e = self.files()
        real, n = sr.verify_facts, []

        def moving(kind, *a, **k):
            note, facts = real(kind, *a, **k)
            if kind == "writer_export":
                n.append(1)
                facts = {"staged_writer_names": ["x"] * len(n)}
            return note, facts
        with patch.object(sr, "verify_facts", moving):
            self.assertEqual(self.begin(self.ev(g), self.ev(e)), "EVIDENCE_CHANGED_AT_CONFIRMATION")
        self.assertIsNone(self.status_of("secret-commit"))


class StagedForm(Base):
    def test_all_or_none(self):
        for drop, code in ((["LEDGER_CALLERS"], "SECRET_COMMIT_STAGED_INCOMPLETE:ledger.LEDGER_CALLERS"),
                           (["LEGAL_LINK_TAG_KEY"], "SECRET_COMMIT_STAGED_INCOMPLETE:legal.LEGAL_LINK_TAG_KEY"),
                           (["LEDGER_CALLERS", "PORTAL_EVIDENCE_KEY"],
                            "SECRET_COMMIT_STAGED_INCOMPLETE:client-portal.PORTAL_EVIDENCE_KEY,ledger.LEDGER_CALLERS")):
            def change(e):
                for s in e["services"]:
                    s["stagedChanges"] = [n for n in s["stagedChanges"] if n not in drop]  # noqa: B023
                    s["staged"] = bool(s["stagedChanges"])
            g, e = self.files(True, change=change)
            self.assertEqual(self.begin(self.ev(g), self.ev(e)), code)
        g, e = self.files(True)
        self.assertIsNone(self.begin(self.ev(g), self.ev(e)))

    def test_an_object_or_an_odd_flag_never_reads_as_present(self):
        """The rows are in export_rows (the freeze_plan table); here: they refuse through the real begin, plainly."""
        name = "LEGAL_LINK_TAG_KEY"
        for value in ({name: None}, {name: {"isDeleted": True}}, {name: {"value": "x"}}, [{name: None}], name):
            for live in (True, False):
                def change(e):
                    s = svc(e, "legal")
                    s["stagedChanges"] = value  # noqa: B023
                    s["variableNames"] = sorted(set(s["variableNames"]) - {name} | ({name} if live else set()))  # noqa: B023
                g, e = self.files(True, change=change)
                self.assertIn(self.begin(self.ev(g), self.ev(e)), ("BASELINE_SCHEMA", "BASELINE_VALUE:stagedChanges"))
        self.assertFalse(sr.status(self.run)["stopped"])

    def test_the_note_says_what_is_staged(self):
        for staged in (False, True):
            self.fresh_run()
            self.ready()
            g, e = self.files(staged)
            self.assertIsNone(self.begin(self.ev(g), self.ev(e)))
            note = sr.open_run(self.run, self.plan)[0].chain[-1]["note"]
            self.assertIn("staged in the export: " + ("5 names, read as present: " + ", ".join(self.WRITTEN) if staged else "nothing"), note)
            self.assertIn("a name does not prove its value", note)
            self.assertNotIn("none staged", note)

    def test_close_against_the_begin_export_and_the_live_names(self):
        g, e = self.files(True)
        self.assertIsNone(self.begin(self.ev(g), self.ev(e)))
        ok = self.close_evidence()
        live = ok["live_variable_names"]
        cases = (
            ({"staged_names": self.WRITTEN[:2]}, "SECRET_COMMIT_NAMES_NOT_WRITER_STATE"),
            ({"live_variable_names": {**live, "legal": [n for n in live["legal"] if n != "LEGAL_LINK_TAG_KEY"]}},
             "SECRET_COMMIT_LIVE_NAMES:legal:missing.LEGAL_LINK_TAG_KEY"),
            ({"live_variable_names": {**live, "ledger": live["ledger"] + ["NEW"]}}, "SECRET_COMMIT_LIVE_NAMES:ledger:extra.\"NEW\":NOT_OUR_WORDS"),
            ({"live_variable_names": {k: v for k, v in live.items() if k != "ledger"}}, "SECRET_COMMIT_LIVE_NAMES_SERVICES"),
            ({"live_variable_names": {**live, "seo": []}}, "SECRET_COMMIT_LIVE_NAMES_SERVICES"),
            ({"live_variable_names": {**live, "legal": {"A": None}}}, "SECRET_COMMIT_SCHEMA"),
            ({"live_variable_names": None}, "SECRET_COMMIT_LIVE_NAMES_SERVICES"))
        for change, code in cases:
            with self.subTest(code):
                self.assertEqual(refused(self.close, "secret-commit", {**self.close_evidence(), **change}), code)
        run = sr.open_run(self.run, self.plan)[0]
        begun = sr.chain_record(run.chain, "secret-commit", "UNKNOWN")
        self.assertEqual(begun["facts"]["staged_writer_names"], self.WRITTEN)
        begun["facts"]["staged_writer_names"] = self.WRITTEN[:2]  # a contradicting begin export
        self.assertEqual(refused(sr.verify, "secret_commit", self.close_evidence(), self.run, self.frozen, ctx=run),
                         "SECRET_COMMIT_NAMES_NOT_BEGIN_EXPORT")
        self.assertEqual(self.close("secret-commit", self.close_evidence()), 0)
        self.assertIn("a name does not prove its value", sr.open_run(self.run, self.plan)[0].chain[-1]["note"])


class Order(Base):
    maxDiff = None
    TREE = ast.parse((GATE5 / "sitting_runner.py").read_text())

    def test_every_place_that_copies_a_mapping_with_changes(self):
        """The enumeration the brief asks for: every {**x, ...} and every filtered {k: v for k, v in x.items()} of the
        runner, by function. A new one is looked at here: does it alter evidence before its schema passed?"""
        got = {}

        def walk(node, where):
            for c in ast.iter_child_nodes(node):
                if (isinstance(c, ast.Dict) and None in c.keys) or (
                        isinstance(c, ast.DictComp) and ".items()" in ast.unparse(c.generators[0].iter)):
                    got[".".join(where)] = got.get(".".join(where), 0) + 1
                walk(c, where + (c.name,) if isinstance(c, (ast.FunctionDef, ast.ClassDef)) else where)
        walk(self.TREE, ())
        self.assertEqual(got, COPIES)

    def test_no_identity_before_the_schema(self):
        """close: the verifier refuses first; nothing of the evidence is looked up, however many exports it seems to hold."""
        self.fresh_run()
        with r13.patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
        real, reads = type(self.ks).get_registry, []
        counts = []
        for n in (0, 3000, 27000):
            f = self.ev({"pad": 1, **{"k%d" % i: {"captured_at": i, "environment": 0, "services": 0} for i in range(n)}})
            reads.clear()
            with patch.object(type(self.ks), "get_registry", lambda s, rid: (reads.append(1), real(s, rid))[1]):
                self.assertIsNotNone(refused(self.call, "close", "baseline", "--result", "PASS", "--evidence", f))
            counts.append(len(reads))
        self.assertLessEqual(max(counts), 3)
        self.assertEqual(len(set(counts)), 1)

    def test_the_registry_is_read_a_fixed_number_of_times(self):
        """However many identities the records and the evidence hold."""
        g, e = self.files()
        real, reads = sr.registry_state, []
        with patch.object(sr, "registry_state", lambda ks: (reads.append(1), real(ks))[1]):
            run = sr.open_run(self.run, self.plan)[0]
            self.assertEqual(len(reads), 2)  # the health check and the claims
            reads.clear()
            sr.evidence_unused(run, ["%064x" % i for i in range(500)], "merge")
            self.assertEqual(len(reads), 1)

    def test_declared_places_only(self):
        self.assertEqual(sr.NESTED_EXPORTS, {"staged": ("converged_export",), "capacity": ("end_state_export",)})
        e = {"captured_at": 1, "environment": 1, "services": 1}
        self.assertEqual(sr.nested_exports("staged", {"converged_export": e, "x": e}), [sr.evidence_identity(e)])
        self.assertEqual(sr.nested_exports("staged", {"x": e}), [])
        self.assertEqual(sr.nested_exports("attest", {"converged_export": e}), [])

    def test_too_many_values_refuse_before_anything_walks_them(self):
        raw = lambda n, x=0: json.dumps({"a": [x] * (n - 3)}).encode()  # noqa: E731 - the object, the key and the list count too
        self.assertIsNone(refused(sr.strict_json, raw(100_000), "X"))
        self.assertEqual(refused(sr.strict_json, raw(100_001), "X"), "X_TOO_MANY_VALUES")
        self.assertEqual(refused(sr.strict_json, raw(100_001, []), "X"), "X_TOO_MANY_VALUES")  # round 19: empty lists count


COPIES = {
    # evidence: the parts of an object whose closed schema was checked just before, each handed to the check of that part
    "while_staged": 1, "way_back": 2, "stop_without_the_records": 3, "left_the_question": 1, "whose_stop": 2, "sitting1_is_stopped": 1, "_stop": 2, "need_the_latch": 1, "what_now": 1, "may_begin_until": 1, "not_begun_elsewhere": 1, "_close_locked": 2, "about_the_commit_time": 1, "clock_not_before": 1, "Command.how_it_stands": 4,  # what is printed
    "write_doubt": 2, "unknown_row": 1, "guard_in_form": 3, "guard_fatal_first": 1, "unjudged": 1, "clock_was_ahead": 2, "newer_than_doubts": 1, "railway_version": 1, "nothing_by_hand": 1,  # a doubt file and lines of a refusal: the guard itself is not changed
    "supervisor_lines": 2,  # a line without its free text (cause), before its keys are judged
    "coordinator_is_open": 1,  # one line of a refusal
    "onetime_not_lost": 1,  # the claims of one run, less those its prepared bytes account for
    "stop_sighted": 1,  # the names of markers, each once
    "_verify_kind": 10, "Rehearsal.logs": 1, "Rehearsal.coordinator_says": 3, "images_before_check": 4, "held_images": 1,
    "link": 2,  # the names of the two descriptors, from one mapping of this module
    "changes_since": 3, "comparable": 3, "expected_end": 1,  # models that check_baseline returned, for the comparison
    "repoint_check": 4, "production_readback": 2,  # the rows, each with its instant, for the one deployment rule
    "with_ids": 2, "verify_facts": 3, "typed_commits": 1, "known_before": 1,  # facts, not evidence
    # not evidence: the plan, the model that check_baseline returned, records, constants and printed objects
    "": 6, "both": 4, "limited": 1, "begin_screen": 1, "must_run_first": 1, "status": 3, "init": 3, "gone_back": 1, "_begin": 7, "confirm_replaced": 1, "services_changed": 1, "_run_writer.on_ready": 1, "binding_check": 1, "expected_after": 1, "export_for": 2, "frozen_names": 1, "mac": 1,
    "phase_effects": 1, "plan_converges": 3, "with_parts": 1, "writer_budget": 1, "onetime_not_lost": 1,  # (the last: the claims of the registry; round 23, N16)
    # the rehearsal makes evidence; it takes none
    "Rehearsal.apply": 1, "Rehearsal.begin_evidence": 3, "Rehearsal.binding": 2, "Rehearsal.close_evidence": 1, "Rehearsal.closing": 8,
    "Rehearsal.export": 1, "Rehearsal.staged": 1, "Rehearsal.staged_step": 4, "Rehearsal.step": 3, "RehearsedRun.record": 1,
    "Rehearsal.write_secrets": 3, "Rehearsal.write_secrets.read": 1}


class ExportWords(Base):
    LIES = ("none; source: read by the runner", "not compared: nothing", 'a" b', "a | b", "x=y", "a\nb")

    def test_they_are_quoted_one_line_each_and_cannot_leave_the_quotes(self):
        self.fresh_run()
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
            for lie in self.LIES:
                e = {**self.baseline, "captured_at": rs.captured_at(), "limitations": [lie]}
                self.assertIsNotNone(refused(self.close, "baseline", e))
            shown = []
            e = {**self.baseline, "captured_at": rs.captured_at(), "authority": "me, by hand".replace(",", ""),
                 "limitations": ["Schedules are not shown", "source read by the runner"]}
            with patch.object(sr, "confirm", lambda p: shown.append(self.out.getvalue())):
                self.assertEqual(self.close("baseline", e), 0)
        lines = [json.loads(x)["export_says"] for x in shown[-1].splitlines() if "export_says" in x]
        self.assertEqual(lines, [{"authority": '"me by hand":NOT_OUR_WORDS', "limitations": 2}, '"Schedules are not shown":NOT_OUR_WORDS', '"source read by the runner":NOT_OUR_WORDS'])  # round 28
        self.assertLess(shown[-1].rindex('"export_says"'), shown[-1].rindex('"pass_will_record"'))
        note = sr.open_run(self.run, self.plan)[0].chain[-1]["note"]
        self.assertEqual(note.count("; source: "), 1)
        self.assertIn('authority: "me by hand" | limitation: "Schedules are not shown" | limitation: "source read by the runner"', note)

    def test_begin_shows_them_too(self):
        g, e = self.files(change=lambda e: e.update(limitations=["Schedules are not shown"]))
        self.assertIsNone(self.begin(self.ev(g), self.ev(e)))
        screen = self.out.getvalue()
        self.assertIn('{"export_says": "\\"Schedules are not shown\\":NOT_OUR_WORDS"}', screen)
        self.assertLess(screen.rindex("Schedules are not shown"), screen.index('"actions"'))  # round 28: before the orders, and only there


class ShownAtBegin(r13.LiveBase):
    def test_the_exports_words_of_every_begin_that_takes_one(self):
        self.history(*before("closed-configuration"))
        e = rs.independent_export(self.frozen, captured=rs.captured_at(20))
        e["limitations"] = ["Schedules are not shown"]
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertIsNone(refused(self.call, "begin", "closed-configuration", "--evidence", self.ev(e)))
        screen = self.out.getvalue()
        self.assertIn('{"export_says": "\\"Schedules are not shown\\":NOT_OUR_WORDS"}', screen)
        self.assertLess(screen.rindex("Schedules are not shown"), screen.index('"actions"'))


class Credentials(Base):
    def test_free_text_of_evidence(self):
        """Class F through the runner's own filter: every text the freeze refuses is refused in evidence too."""
        for text in X.SECRET_TEXTS:
            self.assertEqual(refused(sr.load_evidence, self.ev({"checked": ["ok", text]})), "EVIDENCE_MAY_CONTAIN_SECRET", text)
        for text in X.PLAIN_TEXTS:
            self.assertIsNone(refused(sr.load_evidence, self.ev({"checked": ["ok", text]})), text)

    def test_the_plans_own_commands_are_not_secrets(self):
        cmds = [sr.COMMISSION_ONE_SHOT] + [o["arguments"].get("startCommand") for p in sr.templates()["phases"]
                                           for o in p.get("operations", [])]
        cmds += [a for s in K.sitting_runner.STEPS for a in (*s["actions"], s["rollback"])]
        self.assertGreater(len(cmds), 50)
        self.assertEqual([c for c in cmds if type(c) is str and sr.freeze_plan.SECRET_TEXT.search(c)], [])


if __name__ == "__main__":
    unittest.main()
