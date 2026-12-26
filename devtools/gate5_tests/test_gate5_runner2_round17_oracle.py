"""Round 17 class F (rt-counterfeit/rt-inquisitor: the suite was green on three wrong production values): every value the
plan writes to production is a literal of oracle_facts, and the proof is mechanical: change ANY one leaf of the plan's
production part and the pin fails."""
import ast
import copy
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
sys.path.insert(0, str(REPO / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import oracle_facts as O  # noqa: E402
import runner2_support as rs  # noqa: E402

SLOT = re.compile(r"<service-id:([a-z-]+)>")


def literal(op, slot=True):
    """An oracle row [tool, role, args] as the complete operation phase_templates must produce."""
    tool, role, args = op
    a = {**O.OPERATION_COMMON, **args}
    if role is not None:
        a["serviceId"] = "<service-id:%s>" % role
    if tool in O.SKIP_DEPLOYS:
        a["skipDeploys"] = True
    if tool in O.UNSTAGED:
        del a["staged"]
    out = {"tool": tool, "arguments": a}
    if tool == "create_service":
        out["result_slot"] = "<service-id:%s>" % args["name"]
    if tool == "create_volume":
        out["result_slot"] = "<volume-id:%s>" % role
    return out


def pinned(templates):
    """Whether the production part of a phase_templates result is exactly the oracle's (json, so 1 is not true)."""
    want = [{"name": "secret-custody", "manifest": O.SECRET_MANIFEST} if n == "secret-custody"
            else {"name": n, "operations": [literal(o) for o in O.OPERATIONS[n]]} for n in PHASES]
    got = [{k: v for k, v in p.items() if k != "gate"} for p in templates.get("phases", [])]
    text = lambda o: json.dumps(o, sort_keys=True)  # noqa: E731
    return text(got) == text(want) and text(templates.get("production_branch")) == text(O.PRODUCTION_BRANCH_FACTS)


PHASES = ["production-branch-repoint", "new-empty-resources", "closed-configuration", "secret-custody", "secret-commit",
          "compliance-commission", "ledger-switch", "routing", "owner-limits", "owner-activation", "control-activation",
          "schedule-activation", "backup-proof", "portal"]


def leaves(o, path=()):
    if type(o) is dict:
        for k, v in o.items():
            yield path + (k,), "key"
            yield from leaves(v, path + (k,))
    elif type(o) is list:
        for i, v in enumerate(o):
            yield path + (i,), "item"
            yield from leaves(v, path + (i,))
    else:
        yield path, "value"


def other(v):
    if v is None:
        return "x"
    if type(v) is bool:
        return not v
    if type(v) in (int, float):
        return v + 1
    return v + "x"


class EveryProductionValueIsPinned(unittest.TestCase):
    def test_the_plan_is_the_oracle(self):
        self.assertTrue(pinned(fp.phase_templates.templates()))
        self.assertTrue(pinned(sr.templates()))

    def test_changing_any_single_leaf_of_the_production_operations_is_noticed(self):
        real = fp.phase_templates.templates()
        part = {"phases": [{k: v for k, v in p.items() if k != "gate"} for p in real["phases"]],
                "production_branch": real["production_branch"]}
        unpinned, n = [], 0
        for path, what in list(leaves(part)):
            t = copy.deepcopy(part)
            o = t
            for k in path[:-1]:
                o = o[k]
            n += 1
            if what == "value":
                o[path[-1]] = other(o[path[-1]])
            else:  # a key or a list item removed
                del o[path[-1]]
            if pinned(t):
                unpinned.append((path, what))
        self.assertGreater(n, 900)
        self.assertEqual(unpinned, [])

    def test_the_frozen_plan_writes_exactly_the_oracle(self):
        """On production's shape: the same operations with the real ids, the adopt phase empty, plus the one delete."""
        export, ids = rs.live_shape_export("sitting")
        frozen = fp.freeze(json.dumps(export), "ab" * 20)
        self.assertEqual([p["name"] for p in frozen["phases"]],
                         ["new-resources-adopt" if n == "new-empty-resources" else n for n in PHASES])
        fill = {"<production-project-id>": export["environment"]["project"]["id"],
                "<production-environment-id>": export["environment"]["environment"]["id"],
                **{"<service-id:%s>" % n: i for n, i in ids["services"].items()}}
        for p in frozen["phases"]:
            with self.subTest(p["name"]):
                if p["name"] == "secret-custody":
                    self.assertEqual(p["manifest"], O.SECRET_MANIFEST)
                    continue
                rows = [] if p["name"] == "new-resources-adopt" else list(O.OPERATIONS[p["name"]])
                if p["name"] == "closed-configuration":
                    rows.append(O.FROZEN_DELETE)
                want = json.dumps([literal(r) for r in rows], sort_keys=True)
                for k, v in fill.items():
                    want = want.replace(k, v)
                self.assertEqual(json.dumps(p["operations"], sort_keys=True), want)
        self.assertEqual({k: v for k, v in frozen["production_branch"].items()}, O.PRODUCTION_BRANCH_FACTS)

    def test_the_runner_constants(self):
        for name, value in O.RUNNER_CONSTANTS.items():
            with self.subTest(name):
                self.assertEqual(getattr(sr, name), value)
        self.assertEqual(sorted(sr.SEO_KILLED), O.SEO_KILLED)
        self.assertEqual(sr.pt.COMMISSION_LEDGER_URL,
                         O.OPERATIONS["compliance-commission"][0][2]["variables"]["LEDGER_SERVICE_URL"])
        image = O.OPERATIONS["ledger-switch"][0][2]["image"]
        self.assertEqual(sr.ledger_owner_digest(), image.rsplit(":", 1)[1])

    def test_the_runners_target_is_the_oracle(self):
        """converge_target (what the close compares with) equals the literals, in the form an export shows them."""
        want = {}
        for tool, role, args in O.OPERATIONS["closed-configuration"]:
            t = want.setdefault(role, {"settings": {"startCommand": None}})
            if tool == "connect_service_source":
                t["image"] = args["image"]
            elif tool == "set_variables":
                t["values"], t["set"] = args["variables"], set(args["variables"])
            else:
                t["settings"].update({k: v for k, v in args.items() if k != "limits"})
                if role in O.CONVERGED_LIMITS:
                    t["settings"].update(zip(("cpu", "memoryBytes"), O.CONVERGED_LIMITS[role]))
        self.assertEqual(sr.converge_target(), want)


class NoTestAsksTheCode(unittest.TestCase):
    """The helpers that build expected production values never call the code that writes them."""
    ASKING = {"templates", "converge_target", "expected_after", "phase_effects", "expected_staged", "attest_checks"}

    # Every other use in the suite, by function: here the function IS the subject under test (its answer is compared with
    # literals or with an independently built export). A new use fails until it is added here with its reason.
    SUBJECT = {
        "test_every_step_that_changes_a_service_has_a_row": "the phases of the plan against a table written by hand",
        "test_the_roles_are_those_whose_start_command_the_phase_stages": "compared with literals (runner2_support.ADMIN_COMMANDS)",
        "test_the_ledgers_rollback_names_every_variable_the_step_sets": "the plan's names, looked for in a text of the runner",
        "test_the_steps_that_change_more_than_variables_deploy_the_staged_change": "which phases change more than variables; the expectation is a literal",
        "phases": "planfix: literal assertions about gates and operations", "test_repoint_phase_operations": "literals",
        "test_no_auto_deploy_off_assumption_left": "text scan", "test_no_not_deployment_id_anywhere": "text scan",
        "test_other_freeze_guards": "a mutated plan must refuse", "test_owner_image_must_be_a_digest_pinned_reference":
        "a mutated plan must refuse", "test_expectations_come_from_the_topology_plan": "compared with literals and topology",
        "test_templates_stage_fin_data_dir_not_the_inert_finance_data_dir": "literals",
        "test_converge_plan_on_live_production": "literals", "test_values_target_names_are_not_credentials": "a set is empty",
        "test_expected_state_carries_the_plan_settings": "literals", "expected": "compared with independent_export",
        "test_baseline_step_compares_every_kept_field": "literal labels", "test_deploy_fields_are_the_derivation": "schema",
        "test_admission_freezes_with_the_portal_as_the_plan_stages_it": "the plan's own portal settings must be accepted",
        "test_M37_a_baseline_cron_schedule_must_be_cleared_by_converge": "compared with independent_export",
        "test_runner_answers_equal_the_oracle": "compared with the oracle", "test_the_plan_is_the_oracle": "the pin",
        "test_changing_any_single_leaf_of_the_production_operations_is_noticed": "the proof",
        "test_the_runners_target_is_the_oracle": "the pin",
        "test_the_allowed_differences_are_exactly_the_frozen_operations": "compared with the oracle",
        "test_an_unknown_operation_refuses": "a mutated plan must refuse",
        "test_the_state_after_the_writer_needs_its_record": "literal refusals",
        "test_an_order_without_meaning_is_no_difference": "round 19: literal labels",
        "templates_with": "round 18: a mutated plan must refuse in the rehearsal",
        "test_each_pair_of_things_in_one_step": "round 21: the state an honest binding is made from; the refusals are literals",
        "test_the_plans_own_commands_are_not_secrets": "round 18: no command of the plan is refused as a credential"}

    def test_every_other_use_is_a_listed_subject(self):
        found = {}
        for f in sorted(TESTS.glob("test_gate5*.py")):
            for fn in ast.walk(ast.parse(f.read_text())):
                if isinstance(fn, ast.FunctionDef):
                    if {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)} & self.ASKING:
                        found[fn.name] = f.name
        self.assertEqual({n: f for n, f in found.items() if n not in self.SUBJECT}, {})
        self.assertEqual(set(self.SUBJECT) - set(found), set())

    def test_support_module_never_calls_them(self):
        tree = ast.parse((TESTS / "runner2_support.py").read_text())
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {
            n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
            n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and type(n.value) is str and n.value in self.ASKING}
        self.assertEqual(used & self.ASKING, set())

    def test_plan_values_survive_a_wrong_plan(self):
        """RT17's repro in small: three wrong values in the plan do not move the helper's expectation."""
        good = rs.plan_values(1)
        with patch.object(sr, "templates", side_effect=AssertionError("asked")), \
                patch.object(sr.pt, "templates", side_effect=AssertionError("asked")):
            self.assertEqual(rs.plan_values(1), good)
        self.assertEqual((good["legal"]["LEGAL_DATA_DIR"], good["seo"]["PORT"], good["observer"]["BACKUP_ALERT_FROM"],
                          good["observer"]["BACKUP_FIRST_DUE_UTC_SECONDS"]),
                         ("/data/legal", "27001", "andre@zbestmedia.com", "1"))


if __name__ == "__main__":
    unittest.main()
