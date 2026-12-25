"""Rule tests for the Gate 5 plan fixes drafted 2026-12-11 (DRAFT, for Andre's approval).

Offline and synthetic only: no Railway, no network, no real IDs or credentials.
Every class pins one fix; each fails on main 87e98a5 (no production-branch step, no
commission guard, no LEDGER_SERVICE_URL staging, auto-deploy wording, main-sourced IaC).
"""

import contextlib
import copy
import io
import json
import re
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "deploy/gate5"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import freeze_plan as fp  # noqa: E402
import phase_templates as pt  # noqa: E402
import provision_operator as po  # noqa: E402
import sitting_runner as sr  # noqa: E402


def _typist_patch():
    """Round 9: sr.read_fingerprint patched to type the right fp (a test seam; the runner needs a real terminal)."""
    import runner2_support
    if not hasattr(sr, "read_fingerprint"):
        return []
    return [patch.object(sr, "read_fingerprint", runner2_support.fingerprint_typist())]
from test_sitting_runner import synthetic_baseline  # noqa: E402
import runner2_support as rs  # noqa: E402
from runner2_support import IMAGES, chain_pass  # noqa: E402
from table_pins import K  # noqa: E402

FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
COMMIT = "569b029"
URL_8090 = "http://ledger.railway.internal:8090"
LEGAL_TOKENS = ("COMPLIANCE_LEGAL_TOKEN", "COMPLIANCE_LEGAL_CALLER_TOKEN")


def phases():
    return {p["name"]: p for p in pt.templates()["phases"]}


def ops_on(phase, role):
    return [o for o in phase.get("operations", []) if o["arguments"].get("serviceId") == f"<service-id:{role}>"]


def baseline_with_ledger_log_path():
    from runner2_support import authorized
    b = authorized(synthetic_baseline())  # R4-Q1: the writer's target is the run's target
    for s in b["services"]:
        if s["service"]["name"] == "ledger":
            s["variableNames"] = sorted(["PORT", "LEDGER_LOG_PATH", "LEDGER_CALLERS"])
    return b


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        from runner2_support import MemoryKeyStore, merge_patches
        self.patches = [patch.object(sr, "PRIVATE_ROOT", root), patch.object(sr, "confirm", lambda phrase: None),
                        *_typist_patch(),  # round 9: the founder types each RESOLVED decision's fp
                        patch.object(sr, "KEYSTORE", MemoryKeyStore()), *merge_patches()]
        for p in self.patches:
            p.start()
        self.run = root / "run"
        self.run.mkdir(mode=0o700)
        self.baseline = baseline_with_ledger_log_path()
        self.frozen = fp.freeze(json.dumps(self.baseline), __import__("runner2_support").reviewed_head())  # round 6: pinned
        self.plan = root / "plan.json"
        self.plan.write_text(json.dumps(self.frozen))
        self.out = io.StringIO()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def evidence(self, obj):
        f = Path(self.tmp.name) / ("ev-%s.json" % uuid.uuid4().hex[:8])
        f.write_text(json.dumps(obj))
        return str(f)

    def call(self, *argv):
        with contextlib.redirect_stdout(self.out):
            return sr.main(list(argv))

    def pass_steps(self, *names):
        # eng-gate5-runner2: earlier steps are now recorded through the runner's bound hash chain; a bare
        # <step>.json file is refused as forged state (red team rt-revenant, Dec 20).
        chain_pass(self.run, self.plan, *names, facts={"secret-provision": {
            "completed_names": ["compliance.COMPLIANCE_LEGAL_CALLER_TOKEN", "compliance.COMPLIANCE_LEGAL_TOKEN",
                                "compliance.COMPLIANCE_SERVICE_TOKEN"], "writer_state_sha256": "0" * 64}})  # round 17


# ---------------------------------------------------------------- 1. BLOCKER: commissioning Ledger URL
def good_guard():
    from runner2_support import captured_at
    return {
        "compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "config.load"}],
        "compliance_variable_names": sorted(["COMPLIANCE_SERVICE_TOKEN", "COMPLIANCE_DATA_DIR", "PORT", *LEGAL_TOKENS]),
        "railway_config_apply_used": False,
        "captured_at": captured_at(),  # round 7: guard pre-checks are point-in-time readbacks (freshness)
    }


def good_commission_guard():
    from runner2_support import SHORT_GUARD_NAMES, guard_names
    return {
        **good_guard(),
        "compliance_variable_names": sorted({*guard_names(), *SHORT_GUARD_NAMES[1:3]}),  # round 19: the whole list
        "staged_on_compliance": {"LEDGER_SERVICE_URL": URL_8090, "start_command": sr.COMMISSION_ONE_SHOT},
        "unrelated_staged_changes": 0,
    }


class CommissionLedgerUrl(Base):
    def test_commission_phase_stages_the_exact_url_the_script_requires(self):
        src = (REPO / "deploy/gate5/compliance_commission.py").read_text()
        required = re.search(r"url != '(http://[^']+)'", src).group(1)
        self.assertEqual(required, URL_8090)
        ops = ops_on(phases()["compliance-commission"], "compliance")
        sets = [o for o in ops if o["tool"] == "set_variables"]
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0]["arguments"]["variables"], {"LEDGER_SERVICE_URL": required})
        self.assertIs(sets[0]["arguments"]["skipDeploys"], True)
        self.assertIs(sets[0]["arguments"]["staged"], True)

    def test_ledger_switch_drops_it_and_nothing_else_sets_it(self):
        ph = phases()
        drops = [o for o in ops_on(ph["ledger-switch"], "compliance") if o["tool"] == "delete_variables"]
        self.assertEqual([o["arguments"]["names"] for o in drops], [["LEDGER_SERVICE_URL"]])
        for name, p in ph.items():
            if name == "compliance-commission":
                continue
            for o in ops_on(p, "compliance"):
                if o["tool"] == "set_variables":
                    self.assertNotIn("LEDGER_SERVICE_URL", o["arguments"]["variables"], name)

    def test_one_shot_matches_compliance_readme(self):
        readme = (REPO / "deploy/gate5/compliance_README.md").read_text()
        block = re.search(r"```sh\n(/usr/local/bin/zbm-entrypoint.*?)```", readme, re.S).group(1)
        self.assertEqual(" ".join(block.replace("\\\n", " ").split()), K.sitting_runner.COMMISSION_ONE_SHOT)

    def test_commissioning_refuses_unless_staged(self):
        self.pass_steps("production-branch-repoint", "secret-provision", "secret-commit")
        self.assertEqual(sr.BY_NAME["compliance-commission"]["pre"], "commission_guard")
        bad = []
        e = good_commission_guard()
        del e["staged_on_compliance"]["LEDGER_SERVICE_URL"]
        bad.append((e, "COMMISSION_LEDGER_URL_NOT_STAGED"))
        e = good_commission_guard()
        e["staged_on_compliance"]["LEDGER_SERVICE_URL"] = "http://ledger.railway.internal:27001"
        bad.append((e, "COMMISSION_LEDGER_URL_NOT_STAGED"))
        e = good_commission_guard()
        e["staged_on_compliance"]["start_command"] = sr.COMMISSION_ONE_SHOT + " --dry"
        bad.append((e, "COMMISSION_START_COMMAND_NOT_STAGED"))
        # Round 22 (Q-b): a type failure in guard evidence is a plain refusal (GUARD_EVIDENCE_MALFORMED); see
        # test_gate5_runner2_round6.GuardEvidenceStrict for unrelated_staged_changes=False.
        e = good_commission_guard()
        e["unrelated_staged_changes"] = 1
        bad.append((e, "COMMISSION_STAGED_MISMATCH"))
        with patch.object(sr, "open_blockers", lambda name: []):
            with self.assertRaisesRegex(sr.Refused, "PRE_EVIDENCE_REQUIRED"):
                self.call("begin", "compliance-commission", "--run", str(self.run), "--plan", str(self.plan))
            for ev, code in bad:
                with self.subTest(code), self.assertRaisesRegex(sr.Refused, code):
                    self.call(
                        "begin",
                        "compliance-commission",
                        "--run",
                        str(self.run),
                        "--plan",
                        str(self.plan),
                        "--evidence",
                        self.evidence(ev),
                    )
                self.assertIsNone(
                    sr.record(self.run, "compliance-commission")
                )  # nothing begun: commissioning untouched
                self.assertFalse((self.run / "STOP").exists())
            self.call(
                "begin",
                "compliance-commission",
                "--run",
                str(self.run),
                "--plan",
                str(self.plan),
                "--production-export",
                self.evidence(__import__("runner2_support").commission_export(self.frozen, self.run)),  # round 21
                "--evidence",
                self.evidence({**good_commission_guard(), "compliance_variable_names": __import__("runner2_support").guard_names(self.run, json.loads(self.plan.read_text()))}),
            )
        self.assertEqual(sr.record(self.run, "compliance-commission")["status"], "UNKNOWN")


# ---------------------------------------------------------------- 2. D07 / production branch
class ProductionBranchPlan(Base):
    def test_d07_resolution_rewritten(self):
        d07 = next(d for d in json.loads(sr.DECISIONS.read_text())["decisions"] if d["id"].startswith("D07"))
        self.assertEqual(d07["status"], "RESOLVED")
        self.assertNotIn("With auto-deploy off, the merge deploys nothing", d07["resolution"])
        for word in ("production", COMMIT, "readback", "before the merge", *FOUR):
            self.assertIn(word, d07["resolution"])
        self.assertIn("production-branch-repoint", d07["blocks"])

    def test_repoint_step_sits_between_decisions_and_merge(self):
        names = [s["name"] for s in K.sitting_runner.STEPS]
        self.assertEqual(names[names.index("decisions") + 1], "production-branch-repoint")
        self.assertEqual(sr.BY_NAME["production-branch-repoint"]["needs"], ("decisions",))
        self.assertEqual(sr.BY_NAME["merge"]["needs"], ("production-branch-repoint",))
        self.assertEqual(sr.BY_NAME["production-branch-repoint"]["evidence"], "repoint")
        self.assertEqual(sr.BY_NAME["merge"]["evidence"], "production_readback")
        self.assertEqual(sr.BY_NAME["secret-commit"]["evidence"], "secret_commit")

    def test_no_auto_deploy_off_assumption_left(self):
        text = json.dumps([s["actions"] + (s["rollback"],) for s in K.sitting_runner.STEPS]) + json.dumps(pt.templates())
        for stale in (
            "auto-deploy OFF",
            "auto-deploy confirmed off",
            "auto-deploy must read back off",
            "must not auto-deploy",
        ):
            self.assertNotIn(stale, text)
        self.assertIn("569b029", json.dumps(K.sitting_runner.BY_NAME["secret-commit"]["actions"]))
        self.assertIn("569b029", json.dumps(K.sitting_runner.BY_NAME["routing"]["actions"]))
        self.assertNotIn("auto-deploy", (REPO / "deploy/gate5/provision_operator_README.md").read_text())

    def test_writer_flag_renamed(self):
        self.pass_steps(
            "baseline", "decisions", "production-branch-repoint", "merge", "new-resources", "closed-configuration"
        )
        binding = Path(self.tmp.name) / "binding.json"
        from runner2_support import binding_for
        binding.write_text(json.dumps(binding_for(self.baseline)))  # R4-Q1: a valid binding for the run
        seen = []

        def fake(args, timeout):
            seen.append(args)
            return type("R", (), {"returncode": 2})()

        with patch.object(sr, "open_blockers", lambda name: []), patch.object(sr, "run_writer_process", side_effect=__import__("runner2_support").began(fake)):
            # eng-gate5-runner2: the D04 zero-staged precondition is now checked evidence, not action text.
            self.call(
                "begin", "secret-provision", "--run", str(self.run), "--plan", str(self.plan), "--binding", str(binding),
                "--evidence", self.evidence(__import__("runner2_support").inventory_export(self.frozen)),
            )
        self.assertIn("--confirm-production-branch-pinned", seen[0])
        self.assertNotIn("--confirm-auto-deploy-off", seen[0])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            po.main(["--apply", "--confirm-auto-deploy-off"])
        with self.assertRaises(po.Refused):  # all four flags still required
            po.main(
                [
                    "--apply",
                    "--confirm-exclusive-sitting",
                    "--confirm-manual-sealing",
                    "--confirm-presence-manifest-current",
                ]
            )

    def test_freeze_records_source_branch_and_runner_compares_it(self):
        for name, p in self.frozen["preserve"].items():
            # Round 15: the authorized baseline's client-portal is EMPTY (D01, path A): no source at all.
            self.assertEqual(p["source_branch"], None if name == "client-portal" else "main", name)
            self.assertNotIn("auto_deploy_observation", p)
        # A re-freeze after the repoint must record what Railway reports, not a default.
        moved = copy.deepcopy(self.baseline)
        for s in moved["services"]:
            if s["service"]["name"] in FOUR:
                s["config"]["source"] = {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"}
        refrozen = fp.freeze(json.dumps(moved))["preserve"]
        self.assertEqual({n: p["source_branch"] for n, p in refrozen.items()},
                         {n: ("production" if n in FOUR else None if n == "client-portal" else "main")
                          for n in K.freeze_plan.KIND_SERVICES["sitting"]})  # round 12
        self.assertEqual(refrozen["ledger"]["source_repo"], "DarksiedCEO/zbm-zbc")
        self.assertEqual(

            self.frozen["production_branch"],
            {"branch": "production", "commit": COMMIT, "repo": "DarksiedCEO/zbm-zbc", "services": list(FOUR)},
        )
        drift = copy.deepcopy(self.baseline)
        next(s for s in drift["services"] if s["service"]["name"] == "orchestrator")["config"]["source"]["branch"] = (
            "production"
        )
        with self.assertRaisesRegex(sr.Refused, "BASELINE_SOURCE_DRIFT:orchestrator"):
            sr.verify("baseline", drift, self.run, self.frozen)
        from runner2_support import begun_before  # R10-Q1: captured after the baseline step's begin
        self.assertTrue(sr.verify("baseline", self.baseline, self.run, self.frozen,
                                  ctx=begun_before("baseline", self.baseline["captured_at"])))

    def test_repoint_phase_operations(self):
        ph = pt.templates()["phases"]
        self.assertEqual(ph[0]["name"], "production-branch-repoint")
        ops = ph[0]["operations"]
        self.assertEqual(sorted(o["arguments"]["serviceId"] for o in ops), [f"<service-id:{r}>" for r in FOUR])
        for o in ops:
            self.assertEqual(o["tool"], "connect_service_source")
            self.assertEqual(
                {k: o["arguments"][k] for k in ("repo", "branch", "staged")},
                {"repo": "DarksiedCEO/zbm-zbc", "branch": "production", "staged": True},
            )
            self.assertNotIn("image", o["arguments"])
        # Ledger settings stay untouched by the repoint: source only.
        self.assertFalse([o for o in ops if o["tool"] != "connect_service_source"])


def good_repoint(frozen):
    vol = frozen["preserve"]["ledger"]["volume"]
    return {
        "services": {
            s: __import__("runner2_support").repoint_row(s, i, at)
            for s, (i, at) in __import__("runner2_support").running(frozen).items()
        },
        "ledger": {
            "volume_id": vol["id"],
            "volume_mount_path": "/data",
            "ledger_log_path": "/data/ledger/ledger.jsonl",
            "variable_names": frozen["preserve"]["ledger"]["variableNames"],
            # Round 15: the frozen Ledger deploy block's policy (absent: null), read from the plan data.
            "restart_policy_before": frozen["preserve"]["ledger"]["deploy"].get("restartPolicyType"),
            "restart_policy_after": frozen["preserve"]["ledger"]["deploy"].get("restartPolicyType"),
            "settings_changed": [],
        },
        "unrelated_staged_changes": 0,
        "captured_at": __import__("runner2_support").captured_at(),
    }


class RepointEvidence(Base):
    def test_good_passes_and_prints_no_ids(self):
        from runner2_support import chain_begin
        self.pass_steps("baseline", "decisions")
        chain_begin(self.run, self.plan, "production-branch-repoint")  # round 17: captured after the begin
        note = sr.verify("repoint", good_repoint(self.frozen), self.run, self.frozen)
        self.assertIn("production", note)
        self.assertNotIn(self.frozen["preserve"]["ledger"]["volume"]["id"], note)

    def test_every_rule_refuses(self):
        def mut(f):
            e = good_repoint(self.frozen)
            f(e)
            return e

        self.pass_steps("baseline", "decisions")
        __import__("runner2_support").chain_begin(self.run, self.plan, "production-branch-repoint")
        cases = [
            (lambda e: e["services"]["ledger"].update(deployment_commit="a1b2c3d"), "REPOINT_COMMIT:ledger"),
            (lambda e: e["services"]["detection"].update(branch_head_commit="a1b2c3d"), "REPOINT_COMMIT:detection"),
            (lambda e: e["services"]["orchestrator"].update(source_branch="main"), "REPOINT_SOURCE:orchestrator"),
            (
                lambda e: e["services"]["stripe-gateway"].update(image_sha256="b" * 64),
                "REPOINT_IMAGE_CHANGED:stripe-gateway",
            ),
            (lambda e: e["services"].pop("ledger"), "REPOINT_SERVICE_SET"),
            (lambda e: e["services"].update(legal=e["services"]["ledger"]), "REPOINT_SERVICE_SET"),
            (lambda e: e["ledger"].update(ledger_log_path="/tmp/ledger.jsonl"), "LEDGER_LOG_PATH_NOT_ON_VOLUME"),
            (lambda e: e["ledger"].update(ledger_log_path="/data/../tmp/x"), "LEDGER_LOG_PATH_NOT_ON_VOLUME"),
            (lambda e: e["ledger"].update(volume_mount_path="/mnt"), "LEDGER_VOLUME_CHANGED"),
            (lambda e: e["ledger"].update(volume_id=str(uuid.uuid4())), "LEDGER_VOLUME_CHANGED"),
            (lambda e: e["ledger"].update(variable_names=["PORT"]), "LEDGER_VARIABLES_CHANGED"),
            (lambda e: e["ledger"].update(restart_policy_after="NEVER"), "LEDGER_SETTINGS_CHANGED"),
            (lambda e: e["ledger"].update(settings_changed=["drainingSeconds"]), "LEDGER_SETTINGS_CHANGED"),
            (lambda e: e.update(unrelated_staged_changes=False), "REPOINT_SCHEMA"),
            (lambda e: e.update(unrelated_staged_changes=1), "REPOINT_STAGED_MISMATCH"),
        ]
        for f, code in cases:
            with self.subTest(code), self.assertRaisesRegex(sr.Refused, code):
                sr.verify("repoint", mut(f), self.run, self.frozen)

    def test_ledger_variables_must_include_log_path(self):
        b = synthetic_baseline()  # ledger without LEDGER_LOG_PATH
        frozen = fp.freeze(json.dumps(b))
        self.pass_steps("baseline", "decisions")
        __import__("runner2_support").chain_begin(self.run, self.plan, "production-branch-repoint")
        with self.assertRaisesRegex(sr.Refused, "LEDGER_LOG_PATH_ABSENT"):
            sr.verify("repoint", good_repoint(frozen), self.run, frozen)

    def test_readbacks_by_commit_after_merge_and_secret_commit(self):
        # eng-gate5-runner2 (brief item 7): readbacks now carry repo, the full 40-hex commit and the image digest
        # recorded at the repoint; merge needs an attestation PASS; secret-commit names must equal writer-state.json.
        self.pass_steps("production-branch-repoint")
        full = K.sitting_runner.PRODUCTION_COMMIT_FULL
        from runner2_support import captured_at, chain_begin, deployment_id, running
        chain_begin(self.run, self.plan, "merge", "secret-commit")  # round 7: readbacks are captured after begin

        def rows(new=()):
            ids = {**running(self.frozen), **{s: [deployment_id(), captured_at(15)] for s in new}}
            return {s: {"source_repo": "DarksiedCEO/zbm-zbc", "source_branch": "production", "deployment_commit": full,
                        "image_sha256": IMAGES[s], "deployment_id": ids[s][0], "deployment_created_at": ids[s][1],
                        "captured_at": captured_at()} for s in FOUR}
        svc = rows()
        from runner2_support import merge_evidence
        rb = merge_evidence(svc)
        self.assertTrue(sr.verify("production_readback", rb, self.run, self.frozen))
        ws = self.run / "writer-state.json"
        ws.write_text(json.dumps(
            {"status": "COMPLETE_HOLD", "completed_names": ["compliance.COMPLIANCE_LEGAL_TOKEN", "ledger.LEDGER_CALLERS"],
             "attempted_name": None}))
        # Round 3: secret-commit compares with the names and file digest the secret-provision PASS recorded.
        chain_pass(self.run, self.plan, "secret-provision", facts={"secret-provision": {
            "writer_state_sha256": sr.sha(ws.read_bytes()),
            "completed_names": ["compliance.COMPLIANCE_LEGAL_TOKEN", "ledger.LEDGER_CALLERS"]}})
        staged = {
            "staged_services": ["compliance", "ledger"],
            "staged_names": ["compliance.COMPLIANCE_LEGAL_TOKEN", "ledger.LEDGER_CALLERS"],
            "unrelated_staged_changes": 0,
        "captured_at": __import__("runner2_support").captured_at(),
            "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(),
            "live_variable_names": __import__("runner2_support").live_names(self.frozen, self.run),
        }
        staged["live_names_captured_at"] = captured_at()
        svc = rows(new=("ledger",))  # round 19: the commit staged the Ledger
        self.assertTrue(sr.verify("secret_commit", {**staged, "services": svc}, self.run, self.frozen))
        bad = copy.deepcopy(svc)
        bad["ledger"]["deployment_commit"] = COMMIT  # the short form is no longer enough after the repoint
        for kind, ev in (("production_readback", {**rb, "services": bad}), ("secret_commit", {**staged, "services": bad}),
                         ("secret_commit", staged)):
            with self.subTest(kind), self.assertRaises(sr.Refused):
                sr.verify(kind, ev, self.run, self.frozen)


# ---------------------------------------------------------------- 3. Compliance safety guards
class ComplianceGuards(Base):
    def begin_secret_commit(self, ev):
        with patch.object(sr, "open_blockers", lambda name: []):
            from runner2_support import with_converge_evidence  # round 17: a good guard gets its production_export
            return self.call(*with_converge_evidence(
                ["begin", "secret-commit", "--run", str(self.run), "--plan", str(self.plan), "--evidence",
                 self.evidence(ev)], self.plan, self.evidence))

    def test_secret_commit_has_guard(self):
        self.assertEqual(sr.BY_NAME["secret-commit"]["pre"], "compliance_guard")
        self.pass_steps("production-branch-repoint", "secret-provision")
        self.begin_secret_commit(good_guard())
        self.assertEqual(sr.record(self.run, "secret-commit")["status"], "UNKNOWN")

    def test_zero_deployments_is_fine(self):
        self.pass_steps("production-branch-repoint", "secret-provision")
        rs = __import__("runner2_support")
        both = rs.commit_guard(self.frozen, {**good_guard(), "compliance_deployments": [], "compliance_variable_names": rs.guard_names(self.run, self.frozen)}, self.run)
        next(s for s in both["production_export"]["services"] if s["service"]["name"] == "compliance")["latestDeployment"] = None  # round 21: both files say so
        self.begin_secret_commit(both)
        self.assertEqual(sr.record(self.run, "secret-commit")["status"], "UNKNOWN")

    def test_refusals_that_leave_run_open(self):
        self.pass_steps("secret-provision")
        cases = [
            (
                {
                    **good_guard(),
                    "compliance_variable_names": good_guard()["compliance_variable_names"] + ["COMPLIANCE_LEGAL_URL"],
                },
                "COMPLIANCE_LEGAL_URL_PRESENT",
            ),
            (
                {**good_guard(), "compliance_variable_names": ["COMPLIANCE_LEGAL_TOKEN"]},
                "COMPLIANCE_LEGAL_TOKENS_ABSENT",
            ),
        ]
        for ev, code in cases:
            with self.subTest(code), self.assertRaisesRegex(sr.Refused, code):
                self.begin_secret_commit(ev)
            self.assertIsNone(sr.record(self.run, "secret-commit"))
            self.assertFalse((self.run / "STOP").exists())

    @rs.types_the_phrase()
    def test_fatal_findings_write_stop(self):
        cases = [
            (
                {
                    **good_guard(),
                    "compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "store.open"}],
                },
                "COMPLIANCE_STARTED_PAST_CONFIG_LOAD",
            ),
            (
                {
                    **good_guard(),
                    "compliance_deployments": [{"deployment_status": "SUCCESS", "stopped_at": "config.load"}],
                },
                "COMPLIANCE_STARTED_PAST_CONFIG_LOAD",
            ),
            ({**good_guard(), "railway_config_apply_used": True}, "RAILWAY_CONFIG_APPLY_USED"),
            # Round 22 (Q-b, Andre 2026-12-24): fatal in a file of a wrong shape too; the wrong shape alone is a plain refusal (test_gate5_runner2_round22_shape).
            ({**good_guard(), "railway_config_apply_used": "true"}, "RAILWAY_CONFIG_APPLY_USED"),
            ({**good_guard(), "extra": 1, "railway_config_apply_used": True}, "RAILWAY_CONFIG_APPLY_USED"),
        ]
        for i, (ev, code) in enumerate(cases):
            with self.subTest(code):
                # Round 4: a wiped, re-used run directory refuses RUN_DIR_MISSING; each case is its own directory.
                self.run = self.run.parent / ("run-fatal-%d" % i)
                self.run.mkdir(mode=0o700)
                self.pass_steps("secret-provision")
                with self.assertRaisesRegex(sr.Refused, code):
                    self.begin_secret_commit(ev)
                self.assertTrue((self.run / "STOP").exists())
                with (
                    patch.object(sr, "open_blockers", lambda name: []),
                    self.assertRaisesRegex(sr.Refused, "RUN_STOPPED"),
                ):
                    self.call(
                        "begin",
                        "secret-commit",
                        "--run",
                        str(self.run),
                        "--plan",
                        str(self.plan),
                        "--evidence",
                        self.evidence(good_guard()),
                    )

    def test_commission_guard_includes_the_compliance_guard(self):
        self.pass_steps("secret-commit")
        ev = {**good_commission_guard(), "compliance_variable_names": ["COMPLIANCE_LEGAL_URL", *LEGAL_TOKENS]}
        with (
            patch.object(sr, "open_blockers", lambda name: []),
            self.assertRaisesRegex(sr.Refused, "COMPLIANCE_LEGAL_URL_PRESENT"),
        ):
            self.call(
                "begin",
                "compliance-commission",
                "--run",
                str(self.run),
                "--plan",
                str(self.plan),
                "--evidence",
                self.evidence(ev),
            )

    def test_every_begin_warns_against_config_apply(self):
        with patch.object(sr, "open_blockers", lambda name: []):
            self.call("begin", "baseline", "--run", str(self.run), "--plan", str(self.plan))
        shown = json.loads(self.out.getvalue().split('\n{"step"')[0])
        self.assertIn("railway config apply", shown["forbidden_during_sitting"])
        self.assertIn("railway config apply", json.dumps(K.sitting_runner.BY_NAME["baseline"]["actions"]))

    def test_image_source_check_is_a_sitting_start_check(self):
        text = json.dumps(sr.BY_NAME["baseline"]["actions"])
        for f in K.sitting_runner.IMAGE_SOURCE_FILES:
            self.assertIn(f, text)
        # Round 6b: every file the Compliance Dockerfile copies (126 at f5fa44b6), the commission script included.
        for f in ("services/compliance-py/Dockerfile", "deploy/docker/zbm-entrypoint.sh",
                  "deploy/gate5/compliance_commission.py"):
            self.assertIn(f, K.sitting_runner.IMAGE_SOURCE_FILES)
        self.assertIn("services/compliance-py/src", K.sitting_runner.IMAGE_SOURCE_DIRS)
        self.assertEqual(len(sr.image_source_files()), 126)


# ---------------------------------------------------------------- 4. IaC and docs
class IacAndDocs(unittest.TestCase):
    def blocks(self):
        text = (REPO / ".railway/railway.ts").read_text()
        out = {}
        for m in re.finditer(r'service\("([a-z-]+)",\s*\{', text):
            depth, i = 1, m.end()
            while depth:
                depth += {"{": 1, "}": -1}.get(text[i], 0)
                i += 1
            out[m.group(1)] = text[m.end() : i - 1]
        return text, out

    def test_repo_sourced_services_point_at_production(self):
        text, blocks = self.blocks()
        self.assertIn('const PRODUCTION_BRANCH = "production"', text)
        for name, body in blocks.items():
            with self.subTest(name):
                if name in FOUR:
                    self.assertIn("source: productionSource()", body)
                    self.assertNotIn("source: source()", body)
                else:
                    self.assertNotIn("productionSource", body)

    def test_runbook_documents_production_branch_and_forbids_apply(self):
        doc = (REPO / "docs/deploy/railway.md").read_text()
        self.assertIn("`production` branch", doc)
        self.assertIn("569b029", doc)
        self.assertRegex(doc, r"[Nn]ever run `railway config apply` during a Gate 5 sitting")


if __name__ == "__main__":
    unittest.main()
