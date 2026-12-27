"""Round 18, class D (brief gate5-runner2-round18.md): no test takes its answer from the code it checks.
1. Every module-level constant of the sitting's code is pinned as a literal (oracle_tables.py); an unpinned one fails.
2. Every single entry of every table is deleted once, in memory; the pin test must notice each (no survivor).
3. A check of the tests themselves: no value of the code under test may be an expected value, a loop's domain or a count, unless
   the place is on a short list with its reason."""
import ast
import collections
import datetime as dt
import importlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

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


# What runner2_support.py changes for the tests, by hand: in one process with it (the command of ci.yml) the module does not hold what its file says. These three are read from the file; every other name is asked of the module itself, so
# a further change of the support shows here.
CHANGED_FOR_TESTS = {"sitting_runner": ("IMAGE_SOURCE_COUNT", "IMAGE_SOURCE_DIGEST", "TRIGGER_HAS_ENDED")}


def value_of(module, name):
    """The constant as the program has it when no test has touched it."""
    if name not in CHANGED_FOR_TESTS.get(module, ()):
        return getattr(MODULES[module], name)
    [written] = [n.value for n in TREES[module].body if isinstance(n, ast.Assign) and any(isinstance(x, ast.Name) and x.id == name for t in n.targets for x in ast.walk(t))]
    if isinstance(written, ast.Call) and ast.unparse(written.func) == "dt.timedelta" and not written.args:
        return dt.timedelta(**{k.arg: ast.literal_eval(k.value) for k in written.keywords})
    return ast.literal_eval(written)


class Pinned(unittest.TestCase):
    def test_with_what_the_support_changes(self):
        import runner2_support as rs
        self.assertEqual((value_of("sitting_runner", "IMAGE_SOURCE_COUNT"), value_of("sitting_runner", "IMAGE_SOURCE_DIGEST")), rs.REAL_IMAGE_PIN)
        self.assertEqual(value_of("sitting_runner", "TRIGGER_HAS_ENDED"), rs.TRIGGER_HAS_ENDED)
        self.assertEqual(sr.TRIGGER_HAS_ENDED, dt.timedelta(0))
        self.test_every_constant_is_its_literal()  # also now
        with patch.object(sr, "CAPTURE_WINDOW", dt.timedelta(minutes=31)):
            self.assertFalse(pin_holds("sitting_runner", "CAPTURE_WINDOW", value_of("sitting_runner", "CAPTURE_WINDOW")))

    def test_every_constant_is_its_literal(self):
        for module, table in oracle_tables.TABLES.items():
            for name in table:
                with self.subTest(module + "." + name):
                    self.assertTrue(pin_holds(module, name, value_of(module, name)))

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
                value = value_of(module, name)
                for path, kind, i in P.parts(pinned):
                    deleted += 1
                    per[module + "." + name] += 1
                    if pin_holds(module, name, P.deleted(value, path, kind, i)):
                        survivors.append((module, name, path, i))
        self.assertEqual(survivors, [])
        self.assertGreaterEqual(deleted, DELETIONS)
        for name in ("sitting_runner.EVIDENCE_KINDS", "sitting_runner.FIELD_SPECS", "sitting_runner.STEPS", "sitting_runner.CLOCK_RULES",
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
            test_every_refusal_the_programs_have_a_sentence_for test_every_step_that_changes_a_service_has_a_row test_capacity_report_reads_what_the_runner_reads test_what_was_read_in_a_log_makes_no_other_export
            test_681_facts_are_covered_by_the_record_hmac test_identity_treats_integral_floats_as_integers
            test_run_dir_key_folds_case_and_normalisation test_M82_identity_normalises_values
            test_different_instants_are_different_evidence test_identity_normalises_timestamps_by_value
            test_fingerprint_covers_the_whole_row test_andre_sees_it_and_his_fingerprint_covers_it test_a_credential_in_any_string_refuses_on_both_sides""",
        "what the run itself recorded or printed is read back: that is the answer under test, no table of the code (round 26)": """
            test_the_next_begin_shows_the_doubt_and_its_words test_however_many_doubts_the_orders_stay_with_the_question test_a_doubt_from_a_clock_that_was_ahead
            test_each_answer_that_is_not_the_phrase test_through_the_real_begin test_an_admission_run test_their_number_is_bounded_and_a_fact_is_still_kept test_any_other_place_is_unknown_beside_every_word
            test_a_file_that_is_no_clean_text test_a_secret_is_never_shown_or_kept asks_what_matters_first test_a_fact_in_a_file_of_another_form_is_not_judged_and_not_lost
            test_a_damaged_file_is_refused_whatever_it_says screen_of states test_no_order_in_any_state test_what_counts_as_an_order test_every_pair test_every_open_step test_an_old_baseline_before_the_repoint test_the_keys_of_capacity test_they_name_each_other""",
        "the evidence identity has no literal (it names whatever the test built); its own rules are tested apart": """
            test_the_file_is_read_once one_unjudged test_a_guard_older_than_a_doubt test_every_fault_of_the_export_is_a_plain_refusal test_declared_places_only
            test_an_order_without_meaning_is_no_difference""",
        "searches or prepares what the code wrote or listed; the expectation is a literal": """
            test_the_way_out_of_a_shut_business begin_with close_export facts_of rest test_the_rollback_of_routing_is_deployed test_it_promises_what_is_true said test_what_the_writer_staged_is_never_discarded
            test_a_deploy_that_was_pressed_too_early_is_looked_for_first test_the_time_a_refused_trigger_needs test_the_time_of_a_deployment_that_only_the_export_shows_is_no_commit
            test_an_export_before_it_would_have_ended test_a_log_that_was_read_before_a_refused_trigger_has_ended test_the_form_of_a_row test_a_reason_that_is_no_text test_every_line_that_can_be_written_has_a_known_set_of_keys test_a_sitting_by_night test_the_observer test_whose_lines_they_are test_every_subject_is_in_the_checklist test_the_last_line test_a_no_names_what_no_step_explains_and_only_then
            test_a_finding_rules_the_screen_only_while_the_run_goes_on opened_by test_what_only_the_freeze_has_seen_is_not_explained
            beside_records lay refusal times test_a_deployment_of_before_the_commit test_one_look_without_an_answer test_the_older_keychain_is_named
            phases stop_record markers test_stop_between_decisions_unknown_and_its_pass_inside_begin
            test_stop_works_whatever_the_registry_state test_expectations_come_from_the_topology_plan
            test_templates_stage_fin_data_dir_not_the_inert_finance_data_dir
            test_values_target_names_are_not_credentials test_admission_freezes_with_the_portal_as_the_plan_stages_it
            test_d07_resolution_rewritten test_the_plans_own_commands_are_not_secrets
            test_deploy_fields_are_the_derivation typed test_a_check_that_is_removed_is_noticed test_damage_is_no_stop whole test_before_anything_is_written ready""",
        "the subject is that several modules hold the same function: they are compared with each other": """
            test_every_module_has_the_same_one""",
        "a random run id, printed and stored: the two must be the same": """
            test_begin_admission_prints_the_run_id""",
        "the printed budget repeats the computed one; the numbers are pinned in test_writer_timeout_is_the_computed_budget": """
            test_begin_prints_the_budget""",
        "the length of the subject, compared with a literal": """
            test_read_baseline test_positive_control_live_file_parses
            test_writer_binding_reads_inventory_through_the_model_and_accepts_the_adopt_export
            test_image_source_check_is_a_sitting_start_check test_production test_what_is_cut_is_said_and_the_end_stays""",
        "the row holds the function under test or its input, not an answer": """
            test_input_map_must_be_exactly_the_code_owned_list test_plan_and_evidence_size_limits_are_exact
            test_chain_head_must_name_the_last_record test_an_unexpected_error_does_not_skip_it test_the_tries_of_the_latch_and_of_an_anchor
            test_every_rule_mutant_is_noticed_by_a_row test_a_signal_is_not_forgotten_for_an_error test_rows_and_every_rule_mutant
            test_blockers_and_hash_come_from_one_read""",
        "copies the image's source files for the fixture; their number and digest are pinned": """
            setUp test_baseline_refuses_when_an_image_source_file_differs""",
        # round 19: found once the check followed assignments, helpers and self attributes
        "before and after: the value was taken before the act, and the test is that the act did not change it": """
            assert_fail_stop_and_quiet test_runner_sigkill_the_writer_dies_with_it test_a_moved_head_at_ready_records_nothing
            test_the_writer_refuses_exactly_what_the_reader_refuses test_head_behind_a_pass_record_refuses_and_is_never_reanchored
            test_two_failures""",
        "the value is an input the test made or handed over (a path, an id, a key, a head), looked for in what comes out": """
            test_good_passes_and_prints_no_ids test_returns_resolved_path test_full_run test_binding_new_ids_must_be_the_recorded_ones
            test_keychain_key_never_in_argv test_phrases_carry_the_chain_head_code test_every_identity_of_a_read_is_checked
            test_check_entry_applies_plans_ledger_rules test_the_real_close_passes_and_records_the_digest
            test_phases_and_pins_from_the_same_bytes test_every_row_printed_and_each_resolved_row_typed
            test_a_wrong_time_of_a_deployment_the_run_had_not_seen test_every_value_is_listed_and_confirmed_one_by_one
            test_a_failed_deployment_typed_as_running test_two_rows_swapped_after_a_redeploy_of_both test_whoever_reads_its_own_id_is_the_only_one
            test_the_way_out_is_a_redeploy_and_a_new_export test_a_second_start_writes_nothing
            test_a_copy_stops_nothing_but_itself test_a_random_walk""",
        "two sides are counted or ordered against each other, or against this module's own computation; the literals are beside it": """
            test_screen_is_framed_exact_and_within_100_columns test_the_cli_path_lists_every_prompt_first_and_execute_is_silent
            test_a_change_on_an_unwritten_service_is_caught_at_the_end test_plan_and_check_entry_refuse_the_same_ledger_maps
            test_recorded_roles_equal_the_independent_ones test_the_allowed_differences_are_exactly_the_frozen_operations
            test_the_clock_and_the_order_of_the_records test_writer_timeout_is_the_computed_budget
            test_the_roles_are_those_whose_start_command_the_phase_stages test_the_ledgers_rollback_names_every_variable_the_step_sets test_a_rollback_puts_back_first_and_deploys_then
            test_the_ledgers_way_back_is_railways_rollback_first test_the_button_is_ordered_nowhere_else
            test_every_order_that_says_redeploy_is_known test_the_steps_that_change_more_than_variables_deploy_the_staged_change""",
        "round 23: what each process said is compared with what stands on the disk afterwards; the literals are beside it": """
            test_all_at_once test_two_runs_with_the_same_evidence""",
        "the evidence identity (as above), held in a variable": """
            test_a_nested_export_is_claimed_and_cannot_be_used_again""",
        "both expected codes are literals; what the check follows is the command that is run": """
            test_an_object_or_an_odd_flag_never_reads_as_present
            test_an_ordinary_wrong_file_ends_nothing""",
        "round 20: walks what an honest run recorded or was shown (the subject, not an answer)": """
            test_what_stop_says_about_the_claims evidence_of_every_record_is_taken test_a_claim_without_a_record_harms_nobody test_the_rehearsal_applies_the_limit_of_every_record
            own test_an_honest_sitting_satisfies_it_and_its_text_says_so test_each_digest_is_shown_with_its_service_at_both_ends test_the_ids_of_the_claim_are_not_known test_the_keys_of_the_later_steps
            commission_export with_converge_evidence test_the_end_state_asks_for_a_deployment_after_the_last_commit test_the_real_close test_every_operator_step""",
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
        yield from self.derived(tree)

    def derived(self, tree):
        """Round 19 (rt-counterfeit meta_check_blind): an expected value that came from the code through a local variable, a helper
        function or method of the file, or an attribute of self (setUp): (function, line, what)."""
        functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)] + [tree]
        helpers, attrs = set(), set()
        on_self = lambda n: isinstance(n, ast.Attribute) and getattr(n.value, "id", "") == "self"  # noqa: E731

        def from_code(e, names):
            return any((isinstance(n, ast.Attribute) and self.root(n) in self.CODE) or (isinstance(n, ast.Name) and n.id in names)
                       or (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in helpers)
                       or (on_self(n) and (n.attr in attrs or "self." + n.attr in helpers)) for n in ast.walk(e))

        def local(fn):
            names, before = set(), -1
            while len(names) + len(attrs) != before:
                before = len(names) + len(attrs)
                for n in ast.walk(fn):
                    value = getattr(n, "value", None)
                    if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.NamedExpr)) and value is not None and from_code(value, names):
                        for x in ast.walk(ast.Tuple(n.targets if isinstance(n, ast.Assign) else [n.target], ast.Store())):
                            if isinstance(x, ast.Name):
                                names.add(x.id)
                            elif on_self(x) and isinstance(x.ctx, ast.Store):
                                attrs.add(x.attr)
            return names
        before = -1
        while len(helpers) + len(attrs) != before:
            before = len(helpers) + len(attrs)
            for fn in functions[:-1]:
                names = local(fn)
                if any(isinstance(n, ast.Return) and n.value is not None and from_code(n.value, names) for n in ast.walk(fn)):
                    helpers |= {fn.name, "self." + fn.name}
        for fn in functions:
            names = local(fn)
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and self.root(n.func) == "self" and n.args:
                    expected = n.args[1:2] if n.func.attr in self.EXPECTING else n.args[:1] if n.func.attr in self.HOLDING else []
                    if any(from_code(a, names) and not self.asked(a) for a in expected) and fn is not tree:
                        yield fn.name, n.lineno, "expected value, through an assignment or a helper"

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
        # round 19: through a local, a chain of locals, a helper, a method, setUp, a walrus, an unpacking
        for text in ("def t(self):\n want = sr.f()\n self.assertEqual(x, want)", "def t(self):\n a = sr.f()\n b = a[1]\n self.assertEqual(x, {'k': b})",
                     "def h():\n return sr.f()\ndef t(self):\n self.assertEqual(x, h())", "def h(self):\n return sr.f()\ndef t(self):\n self.assertIn(self.h(), x)",
                     "def setUp(self):\n self.w = sr.f()\ndef t(self):\n self.assertEqual(x, self.w)", "def t(self):\n self.assertEqual((y := sr.f()) and x, y)",
                     "def t(self):\n a, b = sr.f(), 1\n self.assertEqual(x, b)", "def h():\n w = sr.f()\n return w\ndef t(self):\n v = h()\n self.assertEqual(x, v)"):
            self.assertEqual(len(list(self.places(ast.parse(text)))) > 0, True, text)
        for text in ("def t(self):\n got = sr.f()\n self.assertEqual(got, 1)", "def t(self):\n want = 5\n self.assertEqual(sr.f(), want)",
                     "def h():\n return 5\ndef t(self):\n self.assertEqual(sr.f(), h())", "self.assertEqual(sr.STEPS, 1)", "self.assertIn('x', sr.status(d))", "for k in ('a', 'b'): sr.verify(k)",
                     "x = sr.verify(1)"):
            self.assertEqual(list(self.places(ast.parse(text))), [], text)


if __name__ == "__main__":
    unittest.main()
