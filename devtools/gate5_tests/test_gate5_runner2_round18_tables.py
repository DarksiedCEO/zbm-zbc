"""Round 18, class D (brief gate5-runner2-round18.md): no test takes its answer from the code it checks.
1. Every module-level constant of the sitting's code is pinned as a literal (oracle_tables.py); an unpinned one fails.
2. Every single entry of every table is deleted once, in memory; the pin test must notice each (no survivor).
3. A check of the tests themselves: no value of the code under test may be an expected value, a loop's domain or a count, unless
   the place is on a short list with its reason."""
import ast
import collections
import importlib
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import oracle_excluded as X  # noqa: E402
import oracle_facts as O  # noqa: E402
import oracle_tables  # noqa: E402
import table_pins as P  # noqa: E402

# The runner builds its own copies of these from the bytes it hashed; the copies are what runs, so they are what is compared.
MODULES = {"sitting_runner": sr, "freeze_plan": sr.freeze_plan, "credential_plan": sr.credential_plan, "phase_templates": sr.pt,
           "provision_operator": sr.provision_operator, "capacity_report": sr.capacity_report,
           "converged_values_readback": importlib.import_module("converged_values_readback"),
           "writer_binding": importlib.import_module("writer_binding")}
TREES = {m: ast.parse((GATE5 / (m + ".py")).read_text()) for m in MODULES}
READERS = {m: P.Reader(t) for m, t in TREES.items()}


def pin_holds(module, name, value):
    """THE pin test, for one constant: its literal form, types included, equals the oracle's."""
    try:
        got = READERS[module].plain(value)
    except TypeError:
        return False
    return repr(got) == repr(oracle_tables.TABLES[module][name])


class Pinned(unittest.TestCase):
    def test_every_constant_is_its_literal(self):
        for module, table in oracle_tables.TABLES.items():
            for name in table:
                with self.subTest(module + "." + name):
                    self.assertTrue(pin_holds(module, name, getattr(MODULES[module], name)))

    def test_every_module_level_name_is_pinned_or_excluded_with_a_reason(self):
        known = {m + "." + n for m, t in oracle_tables.TABLES.items() for n in t} | set(X.EXCLUDED)
        bound = {m + "." + n for m, t in TREES.items() for n in P.bound_names(t) if hasattr(MODULES[m], n) or m + "." + n in X.EXCLUDED}
        self.assertEqual(bound - known, set(), "pin the new constant in oracle_tables.py")
        self.assertEqual(known - bound, set())
        self.assertEqual(set(X.EXCLUDED) & {m + "." + n for m, t in oracle_tables.TABLES.items() for n in t}, set())
        self.assertTrue(all(X.EXCLUDED.values()))

    def test_every_gate5_file_is_covered_or_named(self):
        self.assertEqual({f.name for f in GATE5.glob("*.py")}, {m + ".py" for m in MODULES} | set(X.NOT_IN_A_SITTING))

    def test_the_oracle_holds_literals_only(self):
        for f in ("oracle_tables.py", "oracle_excluded.py"):
            for n in ast.parse((TESTS / f).read_text()).body[1:]:
                self.assertIsInstance(n, ast.Assign)
                ast.literal_eval(n.value)

    def test_the_hand_written_facts_agree(self):
        """Where oracle_facts.py (written by hand from the sources) names the same thing, the two literals agree."""
        K = P.K
        self.assertEqual({k: K.sitting_runner.__dict__[k] for k in O.RUNNER_CONSTANTS if hasattr(K.sitting_runner, k)},
                         {k: v for k, v in O.RUNNER_CONSTANTS.items() if hasattr(K.sitting_runner, k)})
        self.assertEqual(sorted(K.sitting_runner.SEO_KILLED), O.SEO_KILLED)
        self.assertEqual(K.sitting_runner.GUARD_KEYS, set(O.GUARD_KEYS))
        self.assertEqual({k: K.phase_templates.__dict__[n] for k, n in (("repo", "REPO"), ("branch", "PRODUCTION_BRANCH"))},
                         {k: O.PRODUCTION_BRANCH_FACTS[k] for k in ("repo", "branch")})


class EveryEntryCounts(unittest.TestCase):
    """Deletion mutants (the coordinator's round-17 mutants never deleted a table entry)."""

    def test_no_deleted_entry_goes_unnoticed(self):
        deleted, survivors, per = 0, [], collections.Counter()
        for module, table in oracle_tables.TABLES.items():
            for name, pinned in table.items():
                value = getattr(MODULES[module], name)
                for path, kind, i in P.parts(pinned):
                    deleted += 1
                    per[module + "." + name] += 1
                    if pin_holds(module, name, P.deleted(value, path, kind, i)):
                        survivors.append((module, name, path, i))
        self.assertEqual(survivors, [])
        self.assertGreaterEqual(deleted, DELETIONS)
        for name in ("sitting_runner.EVIDENCE_KINDS", "sitting_runner.FIELD_SPECS", "sitting_runner.STEPS", "sitting_runner.SIX_HOUR_STEPS",
                     "sitting_runner.GUARD_KEYS", "sitting_runner.STAGED_EXTRA", "freeze_plan.BUILD_CHECKS", "freeze_plan.DEPLOY_CHECKS",
                     "freeze_plan.SERVICE_KEYS", "credential_plan.REQUIRED"):
            self.assertGreater(per[name], 0, name)

    def test_the_mutator_deletes(self):
        """Each deletion really is one: exactly one entry less, the original untouched."""
        value = {"a": (1, 2), "b": frozenset({"x", "y"})}
        pinned = P.Reader(ast.parse("")).plain(value)
        got = [P.deleted(value, *p) for p in P.parts(pinned)]
        self.assertEqual(got, [{"b": frozenset({"x", "y"})}, {"a": (2,), "b": frozenset({"x", "y"})}, {"a": (1,), "b": frozenset({"x", "y"})},
                               {"a": (1, 2)}, {"a": (1, 2), "b": frozenset({"y"})}, {"a": (1, 2), "b": frozenset({"x"})}])
        self.assertEqual(value, {"a": (1, 2), "b": frozenset({"x", "y"})})


DELETIONS = 2333  # entries deleted, one at a time (round 18)


class TestsDoNotAskTheCode(unittest.TestCase):
    CODE = {"sr", "fp", "cvr", "wb", "po", "cp", "pt", *MODULES}
    EXPECTING = {"assertEqual", "assertNotEqual", "assertCountEqual", "assertGreater", "assertGreaterEqual", "assertLess",
                 "assertLessEqual", "assertAlmostEqual", "assertIs", "assertIsNot"}  # the second argument is the expectation
    HOLDING = {"assertIn", "assertNotIn"}  # the first argument is
    # function -> why it may. Nothing else may.
    ALLOWED = {**{n: why for why, names in {
        "two answers of the code are compared with each other (that comparison is the test)": """
            test_681_facts_are_covered_by_the_record_hmac test_identity_treats_integral_floats_as_integers
            test_run_dir_key_folds_case_and_normalisation test_M82_identity_normalises_values
            test_different_instants_are_different_evidence test_identity_normalises_timestamps_by_value
            test_fingerprint_covers_the_whole_row test_a_credential_in_any_string_refuses_on_both_sides""",
        "the evidence identity has no literal (it names whatever the test built); its own rules are tested apart": """
            test_every_fault_of_the_export_is_a_plain_refusal test_declared_places_only""",
        "searches or prepares what the code wrote or listed; the expectation is a literal": """
            phases stop_record markers test_stop_between_decisions_unknown_and_its_pass_inside_begin
            test_stop_works_whatever_the_registry_state test_expectations_come_from_the_topology_plan
            test_templates_stage_fin_data_dir_not_the_inert_finance_data_dir
            test_values_target_names_are_not_credentials test_admission_freezes_with_the_portal_as_the_plan_stages_it
            test_d07_resolution_rewritten test_the_plans_own_commands_are_not_secrets
            test_deploy_fields_are_the_derivation typed""",
        "a random run id, printed and stored: the two must be the same": """
            test_begin_admission_prints_the_run_id""",
        "the printed budget repeats the computed one; the numbers are pinned in test_writer_timeout_is_the_computed_budget": """
            test_begin_prints_the_budget""",
        "the length of the subject, compared with a literal": """
            test_read_baseline test_positive_control_live_file_parses
            test_writer_binding_reads_inventory_through_the_model_and_accepts_the_adopt_export
            test_image_source_check_is_a_sitting_start_check""",
        "the row holds the function under test or its input, not an answer": """
            test_input_map_must_be_exactly_the_code_owned_list test_plan_and_evidence_size_limits_are_exact
            test_chain_head_must_name_the_last_record test_an_unexpected_error_does_not_skip_it test_the_tries_of_the_latch_and_of_an_anchor
            test_every_rule_mutant_is_noticed_by_a_row test_rows_and_every_rule_mutant
            test_blockers_and_hash_come_from_one_read""",
        "copies the image's source files for the fixture; their number and digest are pinned": """
            setUp test_baseline_refuses_when_an_image_source_file_differs""",
    }.items() for n in names.split()}}

    @classmethod
    def root(cls, n):
        while isinstance(n, (ast.Attribute, ast.Subscript, ast.Call)):
            n = n.func if isinstance(n, ast.Call) else n.value
        return getattr(n, "id", "")

    def asked(self, e):
        return any(isinstance(n, ast.Attribute) and self.root(n) in self.CODE for n in ast.walk(e))

    def places(self, tree):
        """(enclosing function, line, what) of every expected value, loop domain, count and alias that asks the code."""
        spans = [(n.lineno, n.end_lineno, n.name) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
        within = lambda line: ([n for a, b, n in spans if a <= line <= b] or ["<module>"])[-1]  # noqa: E731
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and self.root(n.func) == "self" and n.args:
                expected = n.args[1:2] if n.func.attr in self.EXPECTING else n.args[:1] if n.func.attr in self.HOLDING else []
                if any(self.asked(a) for a in expected):
                    yield within(n.lineno), n.lineno, "expected value"
            elif isinstance(n, (ast.For, ast.comprehension)) and self.asked(n.iter):
                yield within(n.iter.lineno), n.iter.lineno, "loop domain"
            elif isinstance(n, ast.Call) and getattr(n.func, "id", "") == "len" and self.asked(n.args[0]):
                yield within(n.lineno), n.lineno, "count"
            elif isinstance(n, ast.Assign) and self.constant(n.value):
                yield within(n.lineno), n.lineno, "alias of a constant"

    def constant(self, e):
        """A constant of the code, or an entry of one, given another name."""
        while isinstance(e, ast.Subscript):
            e = e.value
        return isinstance(e, ast.Attribute) and e.attr.isupper() and self.root(e) in self.CODE

    def test_only_the_listed_places_do(self):
        found = {}
        for f in [*sorted(TESTS.glob("test_gate5*.py")), TESTS / "export_rows.py", TESTS / "runner2_support.py"]:
            for name, line, what in self.places(ast.parse(f.read_text())):
                found.setdefault(name, []).append("%s:%d %s" % (f.name, line, what))
        self.assertEqual({n: w for n, w in found.items() if n not in self.ALLOWED}, {})
        self.assertEqual(set(self.ALLOWED) - set(found), set(), "no longer needed")

    def test_the_check_sees_each_form(self):
        for text in ("self.assertEqual(x, sr.STEPS)", "self.assertEqual(x, sr.verify(1))", "self.assertIn(sr.X, y)",
                     "for k in sr.EVIDENCE_KINDS: pass", "[k for k in sr.EVIDENCE_KINDS[a].fields]", "len(sr.STEPS)",
                     "row = sr.EVIDENCE_KINDS[k]", "self.assertEqual(n, len(fp.NEW))", "self.assertGreater(n, sr.pt.X)"):
            self.assertEqual(len(list(self.places(ast.parse(text)))) > 0, True, text)
        for text in ("self.assertEqual(sr.STEPS, 1)", "self.assertIn('x', sr.status(d))", "for k in ('a', 'b'): sr.verify(k)",
                     "x = sr.verify(1)"):
            self.assertEqual(list(self.places(ast.parse(text))), [], text)


if __name__ == "__main__":
    unittest.main()
