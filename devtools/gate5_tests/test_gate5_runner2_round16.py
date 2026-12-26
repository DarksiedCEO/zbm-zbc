"""Gate 5 sitting runner, round 16 (eng-gate5-runner2, Dec 22 2026): REDESIGN A (every export field explicit; the
comparison, the PASS note and the checklist's comparison rules generated from one table; build blocks compared in
full; reporting checked on every export), REDESIGN B (the literal oracle, enforced by import isolation), and the RT16
small items. Red team #16 = runner16-e361f29-20261222T231830Z. Every expected value below comes from oracle_facts
(literals) or is a literal in the test itself.

Offline and synthetic only.
"""

import ast
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
import uuid
import datetime as dt
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
sys.path.insert(0, str(REPO / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import oracle_facts as O  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import runner2_support as rs  # noqa: E402
from runner2_support import begun_at, captured_at, independent_export, live_shape_export, reviewed_head  # noqa: E402
from table_pins import K  # noqa: E402

svc = r13.svc
U = dt.timezone.utc
CODE_MODULES = ("sitting_runner", "freeze_plan", "credential_plan", "provision_operator", "writer_binding",
                "phase_templates", "converged_values_readback", "capacity_report", "compliance_commission")


def refused(fn, *a, **k):
    import converged_values_readback as cvr
    try:
        fn(*a, **k)
    except (sr.Refused, fp.Refused, cvr.Refused) as e:
        return str(e)
    return None


def model_of(export):
    return fp.check_baseline(export, "sitting")


# =========================================================================== REDESIGN B: the oracle is isolated
class OracleIsolation(unittest.TestCase):
    """Round 16 brief item B2: expected values come from oracle_facts, which imports nothing from deploy/gate5. This
    replaces round 15's AST call scan (rt-counterfeit/rt-inquisitor/rt-mutagen: blind to aliases, getattr, function
    variables, test_* helpers and constants)."""

    ORACLE = TESTS / "oracle_facts.py"

    def test_a_fresh_interpreter_importing_the_oracle_loads_no_gate5_module(self):
        prog = ("import sys; sys.path.insert(0, %r); sys.path.insert(0, %r); import oracle_facts; "
                "print(sorted(m for m in sys.modules if m in %r or m.startswith('runner2_support') "
                "or m.startswith('test_')))") % (str(TESTS), str(REPO / "deploy/gate5"), CODE_MODULES)
        r = subprocess.run([sys.executable, "-I", "-B", "-c", prog], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "[]")

    def test_the_oracle_is_literals_only(self):
        tree = ast.parse(self.ORACLE.read_text())
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom, ast.Call,
                                                                       ast.Lambda, ast.FunctionDef, ast.ClassDef))])
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        self.assertFalse(names & {"__import__", "importlib", "exec", "eval", "open", "compile", "getattr", "globals"})
        body = tree.body[1:] if isinstance(tree.body[0], ast.Expr) else tree.body  # the docstring
        for stmt in body:
            with self.subTest(line=stmt.lineno):
                self.assertIsInstance(stmt, ast.Assign)
                ast.literal_eval(stmt.value)  # raises if anything is not a literal

    def test_the_static_check_sees_every_import_form(self):
        for src in ("import sitting_runner\n", "from freeze_plan import x\n", "X = __import__('credential_plan')\n",
                    "import importlib\n", "X = [1]\nY = len(X)\n"):
            with self.subTest(src):
                tree = ast.parse(src)
                self.assertTrue([n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom, ast.Call))])

    def test_runner_answers_equal_the_oracle(self):
        """The runner's own answers are pinned to the literal oracle (no expected value computed by the code)."""
        for step, checks in O.NAMED_CHECKS.items():
            with self.subTest(step):
                self.assertEqual(list(sr.attest_checks(step)), checks)
        self.assertEqual(sorted(sr.expected_staged("closed-configuration")), O.CONVERGE_PHASE_ROLES)
        rows = fp.check_decision_ids(fp.check_decisions(fp.parse_decisions(
            (REPO / "deploy/gate5/open_decisions.json").read_bytes())))
        fps = {r["id"][:3]: sr.decision_fp(r) for r in rows}
        self.assertEqual((fps["D01"], fps["D07"]), (O.D01_FP, O.D07_FP))
        self.assertEqual(sr.comparison_rules_text(), O.COMPARISON_RULES)
        self.assertEqual({".".join(r): sr.credential_plan.grant(*g) for r, g in K.credential_plan.LEDGER.items()},
                         O.LEDGER_GRANTS)

    def test_helpers_never_ask_the_runner_for_an_expectation(self):
        """The helpers answer from the oracle even when the runner's own answer is unavailable."""
        def boom(*a, **k):
            raise AssertionError("a helper asked the code under test for an expected value")
        with patch.object(sr, "attest_checks", boom), patch.object(sr, "expected_staged", boom), \
                patch.object(sr, "custody_list", boom), patch.object(sr.credential_plan, "names_precheck", boom):
            self.assertEqual(rs.named_checks("portal"), O.NAMED_CHECKS["portal"])
            self.assertEqual(rs.phase_roles(None, "closed-configuration"), O.CONVERGE_PHASE_ROLES)
            self.assertEqual(sorted(rs.precheck_names()), sorted(O.PRECHECK_NAMES))

    def test_helpers_take_expectations_from_the_oracle(self):
        self.assertEqual(rs.named_checks("merge"), O.NAMED_CHECKS["merge"])
        self.assertEqual({s: sorted(n) for s, n in rs.precheck_names().items()}, O.PRECHECK_NAMES)
        self.assertNotIn("CUSTODY_ALL", vars(rs))
        self.assertEqual(rs.CUSTODY_BY_SHAPE["live-shape-fixture"], O.CUSTODY_LIVE_EXISTING + O.CUSTODY_LIVE_NEW)


class OracleOnProductionShape(r13.LiveBase):
    def test_custody_and_converge_roles_on_production_shape(self):
        self.assertEqual(sr.custody_list(sr.frozen_names(self.frozen)), (O.CUSTODY_LIVE_EXISTING, O.CUSTODY_LIVE_NEW))
        self.assertEqual(len(O.CUSTODY_LIVE_EXISTING) + len(O.CUSTODY_LIVE_NEW), 24)
        self.assertEqual(rs.independent_converge_roles(self.frozen), O.CONVERGE_ROLES_LIVE)

    def test_begin_records_the_oracle_roles(self):
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        self.history(*names[:names.index("closed-configuration")])
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(self.call("begin", "closed-configuration"), 0)
        run = sr.open_run(self.run, self.plan)[0]
        self.assertEqual(sr.chain_record(run.chain, "closed-configuration", "UNKNOWN")["facts"]["converge_roles"],
                         O.CONVERGE_ROLES_LIVE)


# =========================================================================== REDESIGN A: explicit fields
class ExplicitFields(r13.LiveBase):
    """Round 16 brief item A1: every field the model keeps is a required key; a missing one is named."""

    def test_each_missing_field_is_named(self):
        cases = [
            ("service.latestDeployment", lambda b: svc(b, "legal").pop("latestDeployment")),
            ("service.volumes", lambda b: svc(b, "legal").pop("volumes")),
            ("service.service.state", lambda b: svc(b, "legal")["service"].pop("state")),
            ("service.config.build", lambda b: svc(b, "legal")["config"].pop("build")),
            ("service.config.source", lambda b: svc(b, "client-portal")["config"].pop("source")),
            ("volume.name", lambda b: b["environment"]["volumes"][0].pop("name")),
            ("volume.state", lambda b: b["environment"]["volumes"][0].pop("state")),
            ("environment.region", lambda b: b["environment"].pop("region")),
            ("environment.buckets", lambda b: b["environment"].pop("buckets")),
            ("environment.sharedVariableNames", lambda b: b["environment"].pop("sharedVariableNames")),
            ("environment.project.workspaceName", lambda b: b["environment"]["project"].pop("workspaceName")),
            ("environment.environment.isEphemeral", lambda b: b["environment"]["environment"].pop("isEphemeral")),
        ]
        for path, mutate in cases:
            with self.subTest(path):
                b = copy.deepcopy(self.baseline)
                mutate(b)
                self.assertEqual(refused(fp.check_baseline, b), "BASELINE_FIELD_MISSING:" + path)

    def test_null_is_the_one_spelling_and_blocks_omit_unset_keys(self):
        for mutate, code in ((lambda b: svc(b, "legal").update(latestDeployment={}), "BASELINE_VALUE:latestDeployment"),
                             (lambda b: svc(b, "legal")["config"]["deploy"].update(drainingSeconds=None),
                              "BASELINE_VALUE:deploy"),
                             (lambda b: svc(b, "legal")["config"]["build"].update(dockerfilePath=None),
                              "BASELINE_VALUE:build"),
                             (lambda b: svc(b, "ledger")["config"]["source"].update(image=None),
                              "BASELINE_VALUE:source"),
                             (lambda b: b["environment"]["environment"].update(isEphemeral=True), "BASELINE_EPHEMERAL")):
            with self.subTest(code):
                b = copy.deepcopy(self.baseline)
                mutate(b)
                self.assertEqual(refused(fp.check_baseline, b), code)

    def test_build_blocks_are_kept_compared_and_typed(self):
        e = independent_export(self.frozen)
        self.assertEqual(model_of(e)["services"]["legal"]["build"]["builder"], "DOCKERFILE")
        for k, v in (("builder", "MAGIC"), ("buildEnvironment", "V9"), ("dockerfilePath", "../x"),
                     ("watchPatterns", "not-a-list"), ("railpackVersion", "latest")):
            with self.subTest(k):
                b = copy.deepcopy(self.baseline)
                svc(b, "legal")["config"]["build"][k] = v
                self.assertEqual(refused(fp.check_baseline, b), "BASELINE_VALUE:build")
        begun_at(self.run, self.plan, "new-resources")
        changed = independent_export(self.frozen)
        svc(changed, "legal")["config"]["build"]["watchPatterns"] = ["services/**"]
        self.assertEqual(refused(sr.verify, "adopt", changed, self.run, self.frozen), "ADOPT_INCOMPLETE:legal:build")


# =========================================================================== REDESIGN A: generated note and rules
class GeneratedNoteAndRules(r13.LiveBase):
    """Round 16 brief items A3/A4 (rt-inquisitor claim-falsified:sitting_runner.py:2209): the PASS note lists exactly
    what comparison() compared and did not; the checklist's rules are the generated text."""

    def test_unreported_environment_fields_are_never_claimed_compared(self):
        begun_at(self.run, self.plan, "new-resources")
        note = sr.verify("adopt", independent_export(self.frozen), self.run, self.frozen)
        compared, _, not_compared = note.partition(". not compared: ")
        for field in ("environment.workspaceName", "environment.isEphemeral", "environment.region",
                      "environment.buckets", "environment.sharedVariableNames", "service.state", "volume.name",
                      "volume.state"):
            with self.subTest(field):
                self.assertNotIn(field + " (", compared)
                self.assertIn(field + " (", not_compared)
        self.assertIn("service.build (12)", compared)

    def test_reported_fields_are_compared_and_listed(self):
        b = copy.deepcopy(self.baseline)
        b["environment"]["project"]["workspaceName"] = "Damon's Projects"
        b["environment"]["environment"]["isEphemeral"] = False
        self.frozen = fp.freeze(json.dumps(b), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))
        begun_at(self.run, self.plan, "new-resources")
        note = sr.verify("adopt", independent_export(self.frozen), self.run, self.frozen)
        self.assertIn("environment.workspaceName (1)", note.partition(". not compared: ")[0])
        self.fresh_run()
        begun_at(self.run, self.plan, "new-resources")
        dropped = independent_export(self.frozen)
        dropped["environment"]["project"]["workspaceName"] = None
        self.assertEqual(refused(sr.verify, "adopt", dropped, self.run, self.frozen),
                         "ADOPT_INCOMPLETE:environment:workspaceName-reported")

    def test_checklist_rules_are_the_generated_text(self):
        text = (REPO / "docs/deploy/gate5-sitting-checklist.md").read_text()
        block = text.split("<!-- comparison-rules:begin -->\n", 1)[1].split("\n<!-- comparison-rules:end -->", 1)[0]
        self.assertEqual(block.split("\n"), ["- " + x for x in O.COMPARISON_RULES])
        self.assertEqual(sr.comparison_rules_text(), O.COMPARISON_RULES)

    def test_no_hand_written_compared_list_remains(self):
        acts = " ".join(a for s in K.sitting_runner.STEPS for a in s["actions"])
        self.assertNotIn("compared with the plan in:", acts)
        self.assertNotIn("backup schedules where the export reports them", acts)
        text = (REPO / "docs/deploy/gate5-sitting-checklist.md").read_text()
        self.assertNotIn("Two things are NOT compared, and each PASS note says so", text)
        self.assertNotIn("So the things NOT compared are three:", text)
        self.assertNotIn("- Unset keys are omitted, never null.", text)


class ConvergeBeginReporting(r13.LiveBase):
    """Round 16 brief item A5 (rt-inquisitor claim-falsified:checklist:1331): the closed-configuration BEGIN export
    is checked for reporting too."""

    def setUp(self):
        super().setUp()
        b = copy.deepcopy(self.baseline)
        b["environment"]["project"]["workspaceName"] = "Damon's Projects"
        for v in b["environment"]["volumes"]:
            v["state"] = "READY"
        self.baseline = b
        self.frozen = fp.freeze(json.dumps(b), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))

    def begin_with(self, mutate):
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        self.history(*names[:names.index("closed-configuration")])
        e = independent_export(self.frozen, captured=captured_at(20))
        mutate(e)
        with patch.object(sr, "open_blockers", lambda n: []):
            return r13.refused(self.call, "begin", "closed-configuration", "--evidence", self.ev(e))

    def test_dropped_reported_fields_refuse_before_the_table(self):
        msg = self.begin_with(lambda e: [v.update(state=None) for v in e["environment"]["volumes"]])
        self.assertTrue(msg.startswith("CONVERGE_BEGIN_DRIFT:volume:"), msg)
        self.assertIsNone(self.status_of("closed-configuration"))

    def test_an_honest_begin_export_is_accepted(self):
        self.assertIsNone(self.begin_with(lambda e: None))
        self.assertEqual(self.status_of("closed-configuration"), "UNKNOWN")


# =========================================================================== small items
class ReadbackHelperBounds(unittest.TestCase):
    """rt-siphon unbounded-input:170 and amplification:94, rt-puppeteer untrusted-content-unseparated:186."""

    def test_plan_read_is_bounded(self):
        import converged_values_readback as cvr
        d = Path(tempfile.mkdtemp())
        big = d / "plan.json"
        big.write_bytes(b" " * (cvr.PLAN_LIMIT + 10))
        reads = []
        real = cvr.os.read
        with patch.object(cvr.os, "read", lambda fd, n: (reads.append(n), real(fd, n))[1]):
            self.assertEqual(refused(cvr.read_plan, str(big)), "PLAN")
        self.assertEqual(reads, [])  # fstat refused before any byte was read
        small = d / "ok.json"
        small.write_bytes(b"{}")
        self.assertEqual(cvr.read_plan(str(small)), b"{}")

    def test_target_must_be_exactly_the_twelve_services(self):
        import converged_values_readback as cvr
        auth = K.provision_operator.AUTHORIZED_TARGET
        services = {"svc-%d" % i: str(uuid.uuid4()) for i in range(1000)}
        frozen = {"schema": "gate5-frozen-plan-v1", "kind": "sitting",
                  "target": {"project_id": auth["project_id"], "environment_id": auth["environment_id"],
                             "services": services},
                  "phases": [{"name": "closed-configuration", "operations": []}]}
        reads = []
        self.assertEqual(refused(cvr.readback, frozen, lambda r: reads.append(r) or {}), "PLAN")
        self.assertEqual(reads, [])

    def test_refusals_are_printed_safely(self):
        prog = ("import sys, runpy; sys.argv = ['x', '--plan', %r, '--out', '/nowhere/x']\n"
                "runpy.run_path(%r, run_name='__main__')\n")
        d = Path(tempfile.mkdtemp())
        plan = d / "p.json"
        plan.write_text(json.dumps({"schema": "gate5-frozen-plan-v1", "kind": "sitting",
                                    "target": {"project_id": "x\x1b[2Kevil", "environment_id": "e", "services": {}},
                                    "phases": []}))
        r = subprocess.run([sys.executable, "-B", "-c", prog % (str(plan), str(REPO / "deploy/gate5/converged_values_readback.py"))],
                           capture_output=True, timeout=60, env={"PATH": "/usr/bin:/bin", "HOME": str(d)})
        self.assertEqual(r.returncode, 2)
        self.assertNotIn(b"\x1b", r.stderr)
        import converged_values_readback as cvr
        self.assertEqual(cvr.safe_text("VALUE_MISSING:legal.\x1b[2K"), "VALUE_MISSING:legal.\\x1b[2K")
        src = (REPO / "deploy/gate5/converged_values_readback.py").read_text()
        self.assertIn("print('STOP: ' + safe_text(e), file=sys.stderr)", src)


class ReceiptValuesOnly(r13.LiveBase):
    """rt-gremlin encoding-confusion:2526: ALERT_RECEIPT_REUSED compares with recorded VALUES only (never a facts key),
    case-insensitively."""

    def verify(self, rid):
        ctx = types.SimpleNamespace(m=None, chain=[
            {"step": "merge", "status": "PASS", "note": "n", "evidence_sha256": "e" * 64,
             "facts": {"readback_deployments": {"ledger": "Dep-AbCdEf-0001"}, "planned_writes": 3}},
            {"step": "control-activation", "status": "UNKNOWN", "facts": None, "at": dt.datetime.now(U).isoformat()}])
        ev = {"staged_services": ["coordinator", "observer"], "unrelated_staged_changes": 0,
              "readback_matches_frozen_plan": True, "through_the_coordinator": 200, "seo_capabilities_by_env": sorted(sr.SEO_KILLED), "supervisor_logs": __import__("runner2_support").activation_logs(receipt=rid),
              "captured_at": captured_at(), "alert_delivery_receipt_id": rid}
        with patch.object(sr, "first_due_ahead", lambda run, now: None):
            return refused(sr.verify, "staged", ev, self.run, self.frozen, step="control-activation", ctx=ctx)

    def test_case_variant_of_a_recorded_value_refuses_and_a_key_does_not(self):
        self.assertEqual(self.verify("dep-abcdef-0001"), "ALERT_RECEIPT_REUSED")
        self.assertEqual(self.verify("DEP-ABCDEF-0001"), "ALERT_RECEIPT_REUSED")
        self.assertIsNone(self.verify("readback_deployments"))
        self.assertIsNone(self.verify("planned_writes"))


class ChecklistDeadlineNote(unittest.TestCase):
    def test_final_reread_deadline_is_said_plainly(self):
        text = " ".join((REPO / "docs/deploy/gate5-sitting-checklist.md").read_text().split())
        self.assertIn("If the write-phase deadline fires during the final full re-read, after every write has landed, "
                      "the step still ends FAIL + STOP", text)


class RowTablesOfRound17(unittest.TestCase):
    """The literal row tables of round 17 class H (every export guard, every readback-helper guard, every source of a
    recorded string), run here too: they are about this file's code (rt-mutagen RT17: 18 survivors on round-16 lines)."""

    def test_rows(self):
        import test_gate5_runner2_round17_guards as G
        G.ExportGuards.test_every_row_has_its_literal_outcome(self)
        G.ReadbackHelperGuards.test_every_row_has_its_literal_outcome(self)
        G.RecordedStrings.test_every_source_of_a_recorded_string(self)


if __name__ == "__main__":
    unittest.main()
