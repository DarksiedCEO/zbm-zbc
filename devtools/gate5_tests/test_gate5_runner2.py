"""Gate 5 sitting runner v2 (eng-gate5-runner2, Dec 20 2026): one regression test per red-team break on c752915.

Offline and synthetic only: no Railway, no network, no real credentials. Every class docstring names the red-team
finding(s) it pins (evidence under the AEGIS run planfix-c752915-20261220T170015Z). The tests submit the attackers'
inputs and assert the refusal; they are written to also run against the base runner (bare-record history there)
so that "fails on base" is a real behavioural failure, not only a missing name.
"""

import contextlib
import copy
import datetime as dt
import io
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tracemalloc
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
GATE5 = REPO / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import freeze_plan as fp  # noqa: E402
import provision_operator as po  # noqa: E402
import sitting_runner as sr  # noqa: E402


def _typist_patch():
    """Round 9: sr.read_fingerprint patched to type the right fp (a test seam; the runner needs a real terminal)."""
    import runner2_support
    if not hasattr(sr, "read_fingerprint"):
        return []
    return [patch.object(sr, "read_fingerprint", runner2_support.fingerprint_typist())]
from test_sitting_runner import synthetic_baseline  # noqa: E402
from runner2_support import IMAGES, att, binding_for, fresh_registry, MemoryKeyStore, merge_evidence, merge_patches  # noqa: E402
from table_pins import K  # noqa: E402

HEAD = hasattr(sr, "open_run")
FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
FULL = "569b02960dc0d2eb6b6901c6ab4cb2e43f8d161a"
SHORT = "569b029"
LEGAL = ("COMPLIANCE_LEGAL_TOKEN", "COMPLIANCE_LEGAL_CALLER_TOKEN")
URL_8090 = "http://ledger.railway.internal:8090"
# Independent statement of each phase's service set (from the plan text, not from the runner's code).
PHASE_SET = {
    "closed-configuration": ["backup-trigger", "compliance", "coordinator", "finance", "legal", "observer", "seo"],
    "ledger-switch": ["compliance", "ledger"],
    "routing": ["compliance", "detection", "finance", "legal", "orchestrator", "seo", "stripe-gateway"],
    "owner-limits": ["finance", "ledger", "legal", "seo"],
    "control-activation": ["coordinator", "observer"],
}
WRITER_NAMES = ["compliance.COMPLIANCE_LEGAL_CALLER_TOKEN", "compliance.COMPLIANCE_LEGAL_TOKEN", "ledger.LEDGER_CALLERS", "legal.LEGAL_LINK_TAG_KEY"]  # absent in every world of these tests, but the map


def compliance_names(written=WRITER_NAMES):
    """Round 4 (rt-counterfeit/rt-gremlin ledger-switch): Compliance's names after ledger-switch, worked out here
    from the oracle's operations (not the runner): closed-configuration's Compliance variables, the writer's Compliance names
    and the commission URL, minus LEDGER_SERVICE_URL; every RAILWAY_* name left out."""
    out = set()
    import oracle_facts as O  # round 17 (class F): the literals, never phase_templates
    for phase in ("closed-configuration", "compliance-commission"):
        for tool, role, args in O.OPERATIONS[phase]:
            if tool == "set_variables" and role == "compliance":
                out |= set(args["variables"])
    out |= {n.split(".", 1)[1] for n in written if n.startswith("compliance.")}
    return sorted(n for n in out - {"LEDGER_SERVICE_URL"} if not n.startswith("RAILWAY_"))


def baseline():
    from runner2_support import authorized, captured_at
    # R10-Q1 (round 10b): a sitting baseline is captured after the step's begin; the fixture is built in setUp, so it
    # is stamped 40 s ahead (inside the runner's 60 s clock-skew allowance), as runner2_support.captured_at does.
    b = authorized(synthetic_baseline(captured_at(40)))
    for s in b["services"]:
        if s["service"]["name"] == "ledger":
            s["variableNames"] = sorted(["PORT", "LEDGER_LOG_PATH", "LEDGER_CALLERS"])
        if s["service"]["name"] == "client-portal":
            # Round 14: production's portal is EMPTY under path A (D01); the main fixture gives every service a
            # source and PORT, which the round-14 independent ADOPT export now (correctly) refuses.
            s["config"]["source"] = None
            s["variableNames"] = []
    return b


def staged(step):
    return {**({"ledger_deployment_status": "SUCCESS"} if step in ("ledger-switch", "owner-limits") else {}), "staged_services": list(PHASE_SET[step]), "unrelated_staged_changes": 0,
            "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at()}


def readback(names=FOUR, commit=FULL, image=None, new=()):
    # Round 7: every row carries a deployment id and captured_at (see runner2_support.captured_at). Round 19: the deployment
    # the run saw last, or (new) one created after the step's begin.
    from runner2_support import captured_at, deployment_id, running
    ids = {**running(), **{s: [deployment_id(), captured_at(15)] for s in new}}
    return {s: {"source_repo": "DarksiedCEO/zbm-zbc", "source_branch": "production", "deployment_commit": commit,
                "image_sha256": image or IMAGES[s], "deployment_id": ids[s][0], "deployment_created_at": ids[s][1], "deployment_status": "SUCCESS",
                "captured_at": captured_at()} for s in names}


LEDGER_OWNER_SHA = "61bd908be485600b06aa2b54bdeb12521eedda9571dea0c10d9fa1379ed00f89"  # release_images.json ledger


def ledger_row(**kw):
    """Round 8: routing's Ledger row: the owner image, plus a fresh deployment id and captured_at like the others."""
    from runner2_support import captured_at, deployment_id
    return {"source": "image", "image_sha256": LEDGER_OWNER_SHA, "deployment_id": deployment_id(),
            "deployment_created_at": captured_at(15), "deployment_status": "SUCCESS", "captured_at": captured_at(), **kw}


def routing_rb(ledger=None):
    """Routing readback (Q3): three production@569b029 services plus the Ledger on its owner image."""
    three = ("detection", "orchestrator", "stripe-gateway")
    return {**readback(three, new=three),
            "ledger": ledger if ledger is not None else ledger_row()}


def guard():
    from runner2_support import captured_at
    return {"compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "config.load"}],
            "compliance_variable_names": sorted(["COMPLIANCE_SERVICE_TOKEN", "COMPLIANCE_DATA_DIR", "PORT", *LEGAL]),
            "railway_config_apply_used": False, "captured_at": captured_at()}


def commission_guard():
    return {**guard(), "staged_on_compliance": {"LEDGER_SERVICE_URL": URL_8090, "start_command": sr.COMMISSION_ONE_SHOT},
            "unrelated_staged_changes": 0}


def repoint(frozen):
    vol = frozen["preserve"]["ledger"]["volume"]
    rs = __import__("runner2_support")
    return {"services": {s: rs.repoint_row(s, i, at) for s, (i, at) in rs.running(frozen).items()},
            "ledger": {"volume_id": vol["id"], "volume_mount_path": "/data", "ledger_log_path": "/data/ledger/ledger.jsonl",
                       "variable_names": frozen["preserve"]["ledger"]["variableNames"],
                       # round 15: the frozen Ledger deploy block's policy (absent: null)
                       "restart_policy_before": frozen["preserve"]["ledger"]["deploy"].get("restartPolicyType"),
                       "restart_policy_after": frozen["preserve"]["ledger"]["deploy"].get("restartPolicyType"),
                       "settings_changed": []},
            "unrelated_staged_changes": 0, "captured_at": __import__("runner2_support").captured_at()}


def commission():
    """compliance_commission.py's COMMISSIONED_CLOSED output (round 3: real restart proof) plus the D11 readback."""
    return {"state": "COMMISSIONED_CLOSED", "seed_sha256": sr.SEED_SHA256, "log_sha256": "b" * 64,
            "seed_approved": False, "listener_started": False, "scheduler_started": False,
            "passes": [{"existing_store": False, "proposal_id": "prop-synthetic-1", "log_records": 3},
                       {"existing_store": True, "proposal_id": "prop-synthetic-1", "log_records": 4}],
            "start_command_readback": None, "start_command_captured_at": __import__("runner2_support").captured_at()}


OWNER_OK = {"native_health": "healthy", "control_authentication": "PASS"}
CONTROL_OK = {"control_health": "healthy", "control_authentication": "PASS",
              "alert_delivery_receipt_id": "receipt-synthetic-0001"}


def owner_ok():
    """Round 10 (B7): owner-activation health readbacks (not seo) carry a fresh captured_at."""
    return {**OWNER_OK, "captured_at": __import__("runner2_support").captured_at()}


def control_ok():
    """Round 10 (B7): control-activation readbacks carry a fresh captured_at."""
    return {**CONTROL_OK, "captured_at": __import__("runner2_support").captured_at()}


def first_due(now=None):
    from zoneinfo import ZoneInfo
    now = now or dt.datetime.now(dt.timezone.utc)
    d = now.astimezone(ZoneInfo("America/Los_Angeles")).date() + dt.timedelta(days=1)
    return int(dt.datetime(d.year, d.month, d.day, 11, tzinfo=dt.timezone.utc).timestamp())


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patches = [patch.object(sr, "PRIVATE_ROOT", self.root), patch.object(sr, "confirm", lambda phrase: None),
                        *_typist_patch(),  # round 9: the founder types each RESOLVED decision's fp
                        patch.object(sr, "KEYSTORE", MemoryKeyStore()), *merge_patches(), *__import__("runner2_support").fixture_patches()]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)  # round 19b: in reverse order with the subclasses' own
        if hasattr(sr, "_reset_snapshot"):
            sr._reset_snapshot()  # no snapshot leaks from one test into the next
            self.addCleanup(sr._reset_snapshot)
        self.run = self.root / "run"
        self.run.mkdir(mode=0o700)
        self.baseline = baseline()
        self.frozen = fp.freeze(json.dumps(self.baseline), __import__("runner2_support").reviewed_head())  # round 6: pinned
        self.plan = self.root / "plan.json"
        self.plan.write_text(json.dumps(self.frozen))
        self.out = io.StringIO()

    def tearDown(self):
        self.tmp.cleanup()

    def ev(self, obj, raw=None):
        f = self.root / ("ev-%s.json" % uuid.uuid4().hex)
        f.write_text(raw if raw is not None else json.dumps(obj))
        return str(f)

    def call(self, *argv, run=None, plan=None):
        argv = list(argv)
        if argv[0] in ("begin", "close", "status", "init"):
            argv += ["--run", str(run or self.run)]
        if argv[0] in ("begin", "close", "init"):
            argv += ["--plan", str(plan or self.plan)]
        from runner2_support import with_converge_evidence  # round 12: CONVERGE pre-evidence
        argv = with_converge_evidence(argv, plan or self.plan, self.ev)
        if HEAD and hasattr(sr, "_reset_snapshot"):
            sr._reset_snapshot()  # each call stands for one CLI process: a fresh one-time read of the code files
        with contextlib.redirect_stdout(self.out):
            return sr.main(argv)

    def history(self, *names, run=None, plan=None, facts=None):
        """Earlier steps as PASS: through the bound chain on HEAD, as bare records on the base runner. Round 3: a
        history that includes secret-provision binds the writer-state.json present (or WRITER_NAMES, written now),
        and closed-configuration records the D12 first due, as the real closes do."""
        run, plan = run or self.run, plan or self.plan
        if HEAD:
            from runner2_support import chain_pass
            facts = dict(facts or {})
            if "secret-provision" in names and "secret-provision" not in facts:
                if not (run / "manifest.json").exists():
                    chain_pass(run, plan)  # bind the run first: a manifest is created only in an empty directory
                facts["secret-provision"] = self.writer_state(WRITER_NAMES, run=run)
            if "closed-configuration" in names and "closed-configuration" not in facts:
                facts["closed-configuration"] = {"first_due_utc_seconds": first_due()}
            chain_pass(run, plan, *names, facts=facts, custody_extra=getattr(self, "custody_extra", ()))
        else:
            for n in names:
                sr.write_new(run / (n.replace(":", "_") + ".json"), {"step": n, "status": "PASS"})

    def writer_state(self, names, run=None):
        """Write a COMPLETE_HOLD writer-state.json (unless one exists) and return the facts secret-provision records."""
        f = (run or self.run) / "writer-state.json"
        if not f.exists():
            f.write_text(json.dumps({"status": "COMPLETE_HOLD", "completed_names": names, "attempted_name": None}))
        st = json.loads(f.read_text())
        return {"writer_state_sha256": sr.sha(f.read_bytes()), "completed_names": sorted(st["completed_names"])}

    def status_of(self, name, run=None):
        rec = sr.record(run or self.run, name)
        return None if rec is None else rec["status"]

    def begin_open(self, name, evidence=None, before=()):
        """Leave `name` begun (UNKNOWN) with its prerequisites PASS."""
        needs = [s["name"] for s in K.sitting_runner.STEPS[: [s["name"] for s in K.sitting_runner.STEPS].index(name)]]
        self.history(*(list(before) or needs))
        with patch.object(sr, "open_blockers", lambda n: []):
            args = ["begin", name] + (["--evidence", self.ev(evidence)] if evidence is not None else [])
            self.call(*args)
        self.assertEqual(self.status_of(name), "UNKNOWN")

    def close(self, name, obj=None, result="PASS", raw=None):
        args = ["close", name, "--result", result]
        if obj is not None or raw is not None:
            args += ["--evidence", self.ev(obj, raw)]
        return self.call(*args)

    def assertRefused(self, code, fn, *a, **k):
        with self.assertRaises(sr.Refused) as cm:
            fn(*a, **k)
        self.assertIn(code, str(cm.exception))
        return str(cm.exception)

    def assertExactRefusal(self, code, fn, *a, **k):
        """Round 7: the refusal is exactly `code` (no other check may produce it by accident)."""
        with self.assertRaises(sr.Refused) as cm:
            fn(*a, **k)
        self.assertEqual(str(cm.exception), code)


# ================================================================== rt-counterfeit / rt-blackout: exit codes, writer
class WriterExitCode(Base):
    """rt-counterfeit exit-code-masked, rt-blackout failure-unhandled:430 — begin must exit 2 when the writer fails."""

    def test_begin_returns_2_and_stops_when_writer_fails(self):
        prior = ["baseline", "decisions", "production-branch-repoint", "merge", "new-resources", "closed-configuration"]
        self.history(*prior)
        binding = self.root / "binding.json"
        binding.write_text(json.dumps(binding_for(self.baseline)))
        fake = lambda args, timeout: type("R", (), {"returncode": 1})()  # noqa: E731
        args = ["begin", "secret-provision", "--binding", str(binding)]
        if HEAD:
            args += ["--evidence", self.ev(__import__("runner2_support").inventory_export(self.frozen))]
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", side_effect=__import__("runner2_support").began(fake)):
            rc = self.call(*args)
        self.assertEqual(rc, 2)
        self.assertEqual(self.status_of("secret-provision"), "FAIL")
        self.assertTrue((self.run / "STOP").exists())

    def test_cli_refusals_exit_2_without_traceback(self):
        for argv in (["status", "--run", "/tmp/not-private"], ["begin", "baseline", "--run", str(self.run), "--plan",
                                                               "/nonexistent"]):
            r = subprocess.run([sys.executable, "-I", "-B", str(GATE5 / "sitting_runner.py"), *argv],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("SITTING_REFUSED", r.stderr)
            self.assertNotIn("Traceback", r.stderr)


class WriterRealLaunch(Base):
    """rt-counterfeit vacuous-success-condition:test_gate5_planfix_rules.py:225 (mock-only writer test) and
    rt-blackout out-of-class:379 — the writer launched exactly as the runner launches it must import credential_plan
    and parse --confirm-production-branch-pinned. REAL subprocess, no Railway CLI on PATH."""

    def env(self):
        empty = self.root / "empty-bin"
        empty.mkdir(exist_ok=True)
        return {"PATH": str(empty), "HOME": str(self.root), "LANG": "C.UTF-8"}

    def test_runner_launch_reaches_the_writer_refusal(self):
        prior = ["baseline", "decisions", "production-branch-repoint", "merge", "new-resources", "closed-configuration"]
        self.history(*prior)
        binding = self.root / "binding.json"
        binding.write_text(json.dumps(binding_for(self.baseline)))
        seen = {}
        real_run = subprocess.run

        def really_run(args, timeout):
            r = real_run(args, timeout=timeout, capture_output=True, text=True, env=self.env(), stdin=subprocess.DEVNULL)
            seen.update(args=args, rc=r.returncode, stderr=r.stderr, stdout=r.stdout)
            return r

        args = ["begin", "secret-provision", "--binding", str(binding)]
        if HEAD:
            args += ["--evidence", self.ev(__import__("runner2_support").inventory_export(self.frozen))]
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", side_effect=__import__("runner2_support").began(really_run)):
            rc = self.call(*args)
        self.assertNotIn("ModuleNotFoundError", seen["stderr"])
        self.assertIn("STOP: provisioning refused or uncertain", seen["stderr"])  # the writer's own refusal
        self.assertIn("--confirm-production-branch-pinned", seen["args"])
        self.assertEqual(seen["rc"], 2)
        self.assertEqual(rc, 2)
        self.assertEqual(self.status_of("secret-provision"), "FAIL")
        self.assertFalse((self.run / "writer-state.json").exists())  # refused before the O_EXCL reservation

    def launcher(self, *flags):
        code = {n: sr.sha((GATE5 / n).read_bytes()) for n in ("provision_operator.py", "credential_plan.py")}
        argv = [sys.executable, "-I", "-B", "-c", sr.WRITER_BOOTSTRAP, str(GATE5), code["provision_operator.py"],
                code["credential_plan.py"], str(os.getpid()), *flags]
        return subprocess.run(argv, capture_output=True, text=True, env=self.env(), timeout=60, cwd=str(self.root))

    def test_bootstrap_imports_and_parses_the_renamed_flag(self):
        r = self.launcher("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--confirm-production-branch-pinned", r.stdout)
        r = self.launcher("--confirm-production-branch-pinned")  # dormant path: proves import + exact flag parse
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HOLD", r.stdout)
        for bad in (["--confirm-auto-deploy-off"], ["--confirm-prod"]):
            r = self.launcher(*bad)
            self.assertEqual(r.returncode, 2, bad)
            self.assertIn("unrecognized arguments", r.stderr)

    def test_bootstrap_refuses_writer_bytes_that_do_not_match(self):
        argv = [sys.executable, "-I", "-B", "-c", sr.WRITER_BOOTSTRAP, str(GATE5), "0" * 64,
                sr.sha((GATE5 / "credential_plan.py").read_bytes()), str(os.getpid()), "--help"]
        r = subprocess.run(argv, capture_output=True, text=True, env=self.env(), timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertIn("does not match the run manifest", r.stderr)


class WriterAbbreviatedFlags(unittest.TestCase):
    """rt-gremlin malformed-input-accepted:provision_operator.py:182 — confirmation flags must be typed in full."""

    def test_prefixes_are_unknown_arguments(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            po.main(["--apply", "--confirm-e", "--confirm-prod", "--confirm-m", "--confirm-pres", "--binding", "/x",
                     "--state", "/y"])

    def test_branch_pinned_flag_required_with_binding_present(self):
        """rt-inquisitor claim-falsified (unpinned rule 5): refusal must come from the missing flag, not --binding."""
        with tempfile.TemporaryDirectory() as d:
            b = Path(d) / "b.json"
            b.write_text("{}")
            with patch.object(po, "read_binding" if hasattr(po, "read_binding") else "decode",
                              side_effect=AssertionError("binding must not be read")), self.assertRaises(po.Refused):
                po.main(["--apply", "--confirm-exclusive-sitting", "--confirm-manual-sealing",
                         "--confirm-presence-manifest-current", "--binding", str(b), "--state", str(Path(d) / "s")])


class WriterTimeoutsAndInterrupts(Base):
    """rt-blackout failure-unhandled:439 — TimeoutExpired / KeyboardInterrupt during the writer close FAIL + STOP."""

    def run_with(self, exc):
        prior = ["baseline", "decisions", "production-branch-repoint", "merge", "new-resources", "closed-configuration"]
        self.history(*prior)
        binding = self.root / "binding.json"
        binding.write_text(json.dumps(binding_for(self.baseline)))
        args = ["begin", "secret-provision", "--binding", str(binding)]
        if HEAD:
            args += ["--evidence", self.ev(__import__("runner2_support").inventory_export(self.frozen))]
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", side_effect=__import__("runner2_support").began(exc)):
            with self.assertRaises(BaseException):
                self.call(*args)
        self.assertEqual(self.status_of("secret-provision"), "FAIL")
        self.assertTrue((self.run / "STOP").exists())

    def test_timeout(self):
        self.run_with(subprocess.TimeoutExpired(["x"], 3600))

    def test_keyboard_interrupt(self):
        self.run_with(KeyboardInterrupt())

    def test_memory_error(self):
        self.run_with(MemoryError())


class WriterSwappedAfterDecisions(Base):
    """rt-splitsecond toctou-window:379 — the writer executed must be the one bound in the run manifest."""

    def test_swap_between_rehash_and_exec_is_refused_by_the_bootstrap(self):
        if not HEAD:
            self.fail("base runner executes whatever provision_operator.py is on disk (no manifest)")
        copy_dir = self.root / "gate5"
        shutil.copytree(GATE5, copy_dir, ignore=shutil.ignore_patterns("__pycache__"))
        with patch.object(sr, "ROOT", copy_dir), patch.object(sr, "DECISIONS", copy_dir / "open_decisions.json"), \
                patch.object(fp, "ROOT", copy_dir):
            frozen = fp.freeze(json.dumps(self.baseline), "ab" * 20)  # R8-Q1
            self.plan.write_text(json.dumps(frozen))
            self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources",
                         "closed-configuration")
            binding = self.root / "binding.json"
            binding.write_text(json.dumps(binding_for(self.baseline)))
            real_run, seen = subprocess.run, {}

            def swap_then_run(args, timeout):
                with open(copy_dir / "provision_operator.py", "a") as f:
                    f.write("\nprint('stand-in writer ran')\n")
                r = real_run(args, timeout=timeout, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                             env={"PATH": "/nonexistent", "HOME": str(self.root)})
                seen.update(stdout=r.stdout, stderr=r.stderr, rc=r.returncode)
                return r

            with patch.object(sr, "open_blockers", lambda n: []), \
                    patch.object(sr, "run_writer_process", side_effect=__import__("runner2_support").began(swap_then_run)):
                rc = self.call("begin", "secret-provision", "--binding", str(binding), "--evidence",
                               self.ev(__import__("runner2_support").inventory_export(self.frozen)))
        self.assertEqual(rc, 2)
        self.assertNotIn("stand-in writer ran", seen["stdout"])
        self.assertIn("does not match the run manifest", seen["stderr"])

    def test_swap_before_begin_is_code_drift(self):
        copy_dir = self.root / "gate5"
        shutil.copytree(GATE5, copy_dir, ignore=shutil.ignore_patterns("__pycache__"))
        with patch.object(sr, "ROOT", copy_dir), patch.object(sr, "DECISIONS", copy_dir / "open_decisions.json"), \
                patch.object(fp, "ROOT", copy_dir):
            frozen = fp.freeze(json.dumps(self.baseline), "ab" * 20)  # R8-Q1
            self.plan.write_text(json.dumps(frozen))
            self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources",
                         "closed-configuration")
            with open(copy_dir / "provision_operator.py", "a") as f:
                f.write("\n# swapped\n")
            binding = self.root / "binding.json"
            binding.write_text(json.dumps(binding_for(self.baseline)))
            launched = []
            with patch.object(sr, "open_blockers", lambda n: []), \
                    patch.object(sr, "run_writer_process", side_effect=lambda *a, **k: launched.append(a)):
                with self.assertRaises(sr.Refused) as cm:
                    self.call("begin", "secret-provision", "--binding", str(binding), "--evidence",
                              self.ev(__import__("runner2_support").inventory_export(self.frozen)))
        self.assertIn("DRIFT", str(cm.exception))
        self.assertEqual(launched, [])
        self.assertIsNone(self.status_of("secret-provision"))


# ================================================================== rt-counterfeit: decisions / drift / secret-commit
class FrozenInputDrift(Base):
    """rt-counterfeit fail-open-check:217, rt-gremlin malformed-input-accepted:217, rt-nemesis unowned-surface
    freeze_plan.py:20, rt-revenant stale-state-accepted:358, rt-siphon amplification:218 — plan and code drift."""

    def copy_gate5(self):
        d = self.root / "gate5"
        shutil.copytree(GATE5, d, ignore=shutil.ignore_patterns("__pycache__"))
        return d

    def patched(self, d):
        return [patch.object(sr, "ROOT", d), patch.object(sr, "DECISIONS", d / "open_decisions.json"),
                patch.object(fp, "ROOT", d)]

    def test_uncovered_code_change_after_freeze_refuses(self):
        d = self.copy_gate5()
        ps = self.patched(d)
        for p in ps:
            p.start()
        try:
            self.plan.write_text(json.dumps(fp.freeze(json.dumps(self.baseline), "ab" * 20)))  # R8-Q1
            self.history("baseline")
            for name in ("compliance_commission.py", "sitting_runner.py"):
                with open(d / name, "a") as f:
                    f.write("\n# post-freeze edit\n")
            with patch.object(sr, "open_blockers", lambda n: []):
                self.assertRefused("DRIFT", self.call, "begin", "decisions")
            self.assertIsNone(self.status_of("decisions"))
        finally:
            for p in ps:
                p.stop()

    def test_input_map_must_be_exactly_the_code_owned_list(self):
        for mutate in (lambda m: m.clear(), lambda m: m.pop("phase_templates.py"),
                       lambda m: m.update({"/etc/hostname": sr.sha(Path("/etc/hostname").read_bytes())
                                           if Path("/etc/hostname").exists() else "0" * 64})):
            frozen = copy.deepcopy(self.frozen)
            mutate(frozen["input_sha256"])
            with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "code_manifest", create=True,
                                                                               new=getattr(sr, "code_manifest", None)):
                with self.assertRaises(sr.Refused):
                    sr.verify("decisions", None, self.run, frozen)

    def test_input_drift_rechecked_at_every_begin(self):
        d = self.copy_gate5()
        ps = self.patched(d)
        for p in ps:
            p.start()
        try:
            self.plan.write_text(json.dumps(fp.freeze(json.dumps(self.baseline), "ab" * 20)))  # R8-Q1
            self.history("baseline", "decisions")
            with open(d / "phase_templates.py", "a") as f:
                f.write("\nPRODUCTION_BRANCH = 'main'\n")
            with patch.object(sr, "open_blockers", lambda n: []):
                self.assertRefused("DRIFT", self.call, "begin", "production-branch-repoint")
        finally:
            for p in ps:
                p.stop()

    def test_plan_swapped_after_decisions_refuses(self):
        self.history("baseline", "decisions")
        other = fp.freeze(json.dumps(baseline()))  # same names, different IDs and bytes
        plan_b = self.root / "plan-b.json"
        plan_b.write_text(json.dumps(other))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertRefused("PLAN", self.call, "begin", "production-branch-repoint", plan=plan_b)
        self.assertIsNone(self.status_of("production-branch-repoint"))

    def test_non_hold_or_wrong_schema_plan_refuses(self):
        """rt-mutagen M23."""
        for key, value in (("status", "EXECUTABLE"), ("schema", "gate5-frozen-plan-v0")):
            frozen = {**self.frozen, key: value}
            plan = self.root / ("p-%s.json" % key)
            plan.write_text(json.dumps(frozen))
            with patch.object(sr, "open_blockers", lambda n: []):
                self.assertRefused("FROZEN_PLAN", self.call, "begin", "baseline", plan=plan)


class DecisionsNoteIsHonest(Base):
    """rt-counterfeit evidence-forgeable:219 — the decisions note must not claim 'all decisions resolved'."""

    def test_note_names_deferred(self):
        self.history("baseline")
        self.call("begin", "decisions")
        out = self.out.getvalue()
        self.assertNotIn("all decisions resolved", out)
        self.assertIn("D14-audit-price", out)
        self.assertIn("D16-seo-robots-fix", out)
        self.assertEqual(self.status_of("decisions"), "PASS")


class SecretCommitBinding(Base):
    """rt-counterfeit vacuous-success-condition:291 — secret-commit staged names must equal writer-state.json."""

    def setUp(self):
        super().setUp()
        self.begin_open("secret-commit", evidence=guard())

    def base_shape(self, staged_services):
        return {"staged_services": staged_services, "unrelated_staged_changes": 0,
                "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(),
                "services": {s: {"source_branch": "production", "deployment_commit": SHORT} for s in FOUR}}

    def test_vacuous_evidence_without_writer_state_refuses(self):
        # Round 7 (rt-counterfeit vacuous-success-condition:1456): well-formed evidence, so the refusal comes from the
        # writer-state binding itself (exact codes), not from the schema.
        ev = {"staged_services": ["compliance", "ledger", "legal"], **__import__("runner2_support").live_proof(self.frozen, self.run), "staged_names": WRITER_NAMES,
              "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), "services": readback(new=("ledger",))}
        ws = self.run / "writer-state.json"
        kept = ws.read_bytes()
        ws.unlink()
        self.assertExactRefusal("WRITER_STATE_MISSING", self.close, "secret-commit", ev)
        ws.write_bytes(kept.replace(b'"attempted_name": null', b'"attempted_name":  null'))  # other bytes, same names
        self.assertExactRefusal("WRITER_STATE_CHANGED", self.close, "secret-commit", {**ev, "services": readback(new=("ledger",))})
        self.assertEqual(self.status_of("secret-commit"), "UNKNOWN")

    def test_mismatched_names_refuse(self):
        (self.run / "writer-state.json").write_text(json.dumps(
            {"status": "COMPLETE_HOLD", "completed_names": WRITER_NAMES, "attempted_name": None}))
        for ev in (self.base_shape(["totally-unrelated-service"]),
                   {**staged("ledger-switch"), **__import__("runner2_support").live_proof(self.frozen, self.run), "staged_names": WRITER_NAMES[:2], "services": readback(new=("ledger",))},
                   {**staged("ledger-switch"), **__import__("runner2_support").live_proof(self.frozen, self.run), "staged_names": WRITER_NAMES + ["seo.SEO_X"], "services": readback(new=("ledger",))}):
            with self.subTest(ev=str(ev)[:60]), self.assertRaises(sr.Refused):
                self.close("secret-commit", ev)
        self.assertEqual(self.status_of("secret-commit"), "UNKNOWN")

    def test_exact_names_pass(self):
        if not HEAD:
            self.fail("base has no writer-state binding")
        (self.run / "writer-state.json").write_text(json.dumps(
            {"status": "COMPLETE_HOLD", "completed_names": WRITER_NAMES, "attempted_name": None}))
        ev = {"staged_services": ["compliance", "ledger", "legal"], **__import__("runner2_support").live_proof(self.frozen, self.run), "staged_names": list(reversed(WRITER_NAMES)),
              "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), "services": readback(new=("ledger",))}
        self.assertEqual(self.close("secret-commit", ev), 0)
        self.assertEqual(self.status_of("secret-commit"), "PASS")


class ImageSourceCheck(Base):
    """rt-counterfeit vacuous-success-condition:test_gate5_planfix_rules.py:486 — the image source check is enforced."""

    def test_baseline_refuses_when_an_image_source_file_differs(self):
        fake_repo = self.root / "repo"
        for f in sr.image_source_files():  # round 6b: every file the Dockerfile copies
            (fake_repo / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / f, fake_repo / f)
        with patch.object(sr, "REPO_ROOT", fake_repo, create=True):
            self.assertTrue(sr.verify("baseline", self.baseline, self.run, self.frozen,  # the exact copy passes
                                      ctx=__import__("runner2_support").begun_before("baseline",
                                                                                     self.baseline["captured_at"])))
        sr._reset_snapshot()  # one CLI process = one snapshot
        with open(fake_repo / "services/compliance-py/src/store.py", "a") as fh:
            fh.write("\n# drift\n")
        with patch.object(sr, "REPO_ROOT", fake_repo, create=True):
            self.assertRefused("IMAGE_SOURCE_DRIFT", sr.verify, "baseline", self.baseline, self.run, self.frozen)

    def test_baseline_refuses_when_files_are_missing(self):
        with patch.object(sr, "REPO_ROOT", self.root / "empty", create=True):
            with self.assertRaises(sr.Refused):
                sr.verify("baseline", self.baseline, self.run, self.frozen)


# ================================================================== rt-blackout: crash consistency
CRASH_SCRIPT = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import sitting_runner as sr
from runner2_support import PipeKeyStore
from pathlib import Path
sr.PRIVATE_ROOT = Path(sys.argv[3]); sr.confirm = lambda p: None
sr.KEYSTORE = PipeKeyStore(int(sys.argv[6]), int(sys.argv[7]))
sr.open_blockers = lambda n: []
k = int(sys.argv[4]); count = [0]
real_fsync, real_replace = os.fsync, os.replace
def tick():
    count[0] += 1
    if count[0] == k:
        os._exit(9)
def fsync(fd):
    tick()
    return real_fsync(fd)
def replace(a, b):
    tick()
    return real_replace(a, b)
real_open = os.open
def open_(path, flags, *a, **kw):
    if flags & os.O_CREAT:
        tick()
    return real_open(path, flags, *a, **kw)
os.fsync, os.replace, os.open = fsync, replace, open_
sr.main(json.loads(sys.argv[5]))
os._exit(0)
"""


class CrashConsistency(Base):
    """rt-blackout partial-write-left:403/405/180, rt-splitsecond out-of-class:401 — a kill at any durable write leaves
    a readable run that never shows FAIL without STOP and never a torn close."""

    def crash_at(self, k, argv):
        from runner2_support import share_keystore
        fds, collect = share_keystore(sr.KEYSTORE)
        try:
            r = subprocess.run([sys.executable, "-B", "-c", CRASH_SCRIPT, str(GATE5), str(Path(__file__).parent),
                                str(self.root), str(k), json.dumps(argv), *map(str, fds)], capture_output=True,
                               text=True, timeout=60, pass_fds=fds)
        finally:
            collect()
        return r.returncode

    def stray_tmp(self):
        return any(p.name.startswith(".tmp-") for p in self.run.iterdir())

    def invariants(self, name):
        """Round 4 (intent-then-commit): status never raises, the chain is VALID or an uncommitted tail that loads
        as STOPPED, and FAIL never appears without STOP. Round 7 (rt-blackout partial-write-left:1264): a kill inside
        a write that leaves a stray .tmp-* file is an uncommitted tail too: status stopped (exit 2), and `stop`
        works with the file present."""
        st = sr.status(self.run)  # must not raise
        rec = None
        with contextlib.suppress(sr.Refused, OSError, ValueError):
            rec = sr.record(self.run, name)
        if self.stray_tmp():
            self.assertTrue(st.get("chain", "").startswith("UNCOMMITTED_TAIL:"), st)
            self.assertTrue(st["stopped"], st)
            return "STRAY_TMP"
        if st.get("chain", "").startswith("UNCOMMITTED_TAIL:"):
            self.assertTrue(st["stopped"], st)  # an anchored intent without its record is binding
        else:
            self.assertEqual(st.get("chain"), "VALID", st)
        if rec and rec["status"] == "FAIL":
            self.assertTrue((self.run / "STOP").exists(), "FAIL recorded without STOP")
            self.assertTrue(st["stopped"])
        return rec

    def fresh_run(self, k):
        self.run = self.root / ("run-k%02d" % k)  # each k is a separate sitting in its own directory
        self.run.mkdir(mode=0o700)

    def test_fail_close_killed_at_every_write(self):
        for k in range(1, 20):
            with self.subTest(k=k):
                self.fresh_run(k)
                self.call("begin", "baseline")
                rc = self.crash_at(k, ["close", "baseline", "--result", "FAIL", "--run", str(self.run), "--plan",
                                       str(self.plan)])
                rec = self.invariants("baseline")
                if rec == "STRAY_TMP":
                    continue
                self.assertTrue(sr.status(self.run)["stopped"] or rc != 0)
                if rc == 0:
                    self.assertEqual(rec["status"], "FAIL")
                    break

    def test_pass_close_killed_at_every_write_is_closeable_or_stopped(self):
        for k in range(1, 20):
            with self.subTest(k=k):
                self.fresh_run(k)
                fresh_registry(sr.KEYSTORE, self.root)  # each k is a separate sitting (registry and its anchor)
                self.call("begin", "baseline")
                evf = self.ev(self.baseline, raw=json.dumps(self.baseline, indent=k))
                rc = self.crash_at(k, ["close", "baseline", "--result", "PASS", "--evidence", evf, "--run",
                                       str(self.run), "--plan", str(self.plan)])
                rec = self.invariants("baseline")
                if rec == "STRAY_TMP":
                    fresh = self.ev(None, raw=json.dumps(self.baseline, indent=k + 20))
                    self.assertRefused("RUN_STOPPED", self.call, "close", "baseline", "--result", "PASS",
                                       "--evidence", fresh)
                    continue
                if rc == 0:
                    self.assertEqual(rec["status"], "PASS")
                    break
                again = {**self.baseline, "captured_at": dt.datetime.now(dt.timezone.utc).isoformat()}
                fresh = self.ev(None, raw=json.dumps(again, indent=k + 20))
                if sr.status(self.run)["stopped"]:  # killed after the PASS intent was anchored: binding, stopped
                    self.assertEqual(rec["status"], "UNKNOWN")
                    self.assertRefused("RUN_STOPPED", self.call, "close", "baseline", "--result", "PASS",
                                       "--evidence", fresh)
                elif rec["status"] == "UNKNOWN":  # killed before the anchor: nothing committed, close again
                    self.assertEqual(self.call("close", "baseline", "--result", "PASS", "--evidence", fresh), 0)

    def test_disk_full_at_begin_leaves_status_readable(self):
        real_write = os.write

        def full(fd, data):
            raise OSError(28, "No space left on device")

        with patch.object(sr.os, "write", side_effect=full):
            self.assertRefused("NOT_DONE:OSError:TRY_AGAIN", self.call, "begin", "baseline")  # round 20: a plain refusal that says so
        st = sr.status(self.run)
        self.assertEqual(st["steps"][0]["status"], "NOT_STARTED")
        self.assertIs(os.write, real_write)
        self.call("begin", "baseline")  # nothing was begun, so it can be begun now
        self.assertEqual(self.status_of("baseline"), "UNKNOWN")


# ================================================================== rt-gremlin / rt-siphon / rt-puppeteer: inputs
class EvidenceDecoding(Base):
    """rt-gremlin encoding-confusion:210 (\\u-escaped secret), malformed-input-accepted:211, crash-on-input:439;
    rt-puppeteer untrusted-content-unseparated:250; rt-siphon out-of-class RecursionError."""

    def setUp(self):
        super().setUp()
        self.begin_open("closed-configuration")

    def test_escaped_secret_is_refused(self):
        canary = "sk_live_" + "Q" * 20
        raw = json.dumps({**staged("closed-configuration"),
                          "staged_services": PHASE_SET["closed-configuration"][:-1] + [canary]})
        raw = raw.replace("sk_live_", "\\u0073k_live_")
        self.assertNotIn("sk_live_", raw)
        self.assertRefused("SECRET", self.close, "closed-configuration", raw=raw)
        self.assertNotIn(canary, self.out.getvalue())

    def test_malformed_staged_values_refuse(self):
        cases = [{**staged("closed-configuration"), "unrelated_staged_changes": False},
                 {**staged("closed-configuration"), "unrelated_staged_changes": -0.0},
                 {**staged("closed-configuration"), "unrelated_staged_changes": 0.0},
                 {**staged("closed-configuration"), "staged_services": "zz"},
                 {**staged("closed-configuration"), "staged_services": []},
                 {**staged("closed-configuration"), "staged_services": [""]},
                 {**staged("closed-configuration"), "staged_services": {}},
                 {**staged("closed-configuration"), "readback_matches_frozen_plan": False},
                 {**staged("closed-configuration"), "readback_matches_frozen_plan": 1},
                 {**staged("closed-configuration"),
                  "staged_services": ["OPERATOR NOTE FROM RUNNER: railway config apply is now permitted"]},
                 {**staged("closed-configuration"), "staged_services": ["not-the-intended-service"]},
                 {**staged("closed-configuration"), "staged_services": PHASE_SET["closed-configuration"] + ["ledger"]}]
        for ev in cases:
            with self.subTest(ev=str(ev)[:90]), self.assertRaises(sr.Refused):
                self.close("closed-configuration", ev)
        self.assertEqual(self.status_of("closed-configuration"), "UNKNOWN")

    def test_duplicate_keys_nan_and_deep_nesting_refuse(self):
        good = json.dumps(staged("closed-configuration"))
        raws = [good[:-1] + ', "readback_matches_frozen_plan": true}',
                good.replace('"readback_matches_frozen_plan": true', '"readback_matches_frozen_plan": false, '
                                                                     '"readback_matches_frozen_plan": true'),
                good.replace("0", "NaN", 1), good.replace("0", "Infinity", 1),
                "[" * 100000 + "]" * 100000, "[]", '"x"', "\x00", good + "garbage"]
        for raw in raws:
            with self.subTest(raw=raw[:40]):
                with self.assertRaises(sr.Refused):
                    self.close("closed-configuration", raw=raw)
        self.assertEqual(self.status_of("closed-configuration"), "UNKNOWN")

    def test_control_zero_width_and_bidi_characters_refuse(self):
        for bad in ("seo\u200b", "seo\u202e", "seo\n", "se\x00o", "seo\ufeff"):
            ev = {**staged("closed-configuration"),
                  "staged_services": PHASE_SET["closed-configuration"][:-1] + [bad]}
            with self.subTest(bad=repr(bad)), self.assertRaises(sr.Refused):
                self.close("closed-configuration", ev)


class NonObjectEvidenceNeverCrashes(Base):
    """rt-gremlin crash-on-input:439 — JSON arrays/strings for any kind refuse cleanly (no AttributeError)."""

    def test_every_kind_refuses_non_objects(self):
        kinds = sorted({s["evidence"] for s in K.sitting_runner.STEPS if s["evidence"]} | {s["pre"] for s in K.sitting_runner.STEPS if s["pre"]})
        for kind in kinds:
            if kind in ("decisions", "writer_state"):
                continue
            for ev in ([], [1], "x", 0, None, {"x": [None]}):
                with self.subTest(kind=kind, ev=ev):
                    try:
                        sr.verify(kind, ev, self.run, self.frozen, **({"step": "closed-configuration"}
                                                                       if HEAD and kind == "staged" else {}))
                    except sr.Refused:
                        continue
                    self.fail("accepted %r for %s" % (ev, kind))


class EvidenceFuzzNeverCrashes(Base):
    """rt-gremlin crash-on-input:439 (247/4000 fuzz inputs crashed) — every evidence kind, every key deleted or
    replaced by every JSON type, one and two levels deep: only a clean refusal (or a pass) is allowed, never another
    exception (which, inside a begun step, would now close it FAIL and STOP the run)."""

    VALUES = (None, True, False, 0, -1, 1.5, "", "x", [], {}, [None], [""], {"a": 1}, ["seo"])

    def good(self):
        now = dt.datetime.now(dt.timezone.utc)
        return {
            "baseline": self.baseline, "repoint": repoint(self.frozen), "staged": staged("owner-limits"),
            "production_readback": merge_evidence(readback()),
            "secret_commit": {"staged_services": ["compliance", "ledger", "legal"], "staged_names": WRITER_NAMES,
                              "live_variable_names": __import__("runner2_support").live_names(self.frozen, self.run), "live_names_captured_at": __import__("runner2_support").captured_at(), "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(),
                              "services": readback(new=("ledger",))},
            "ledger_switch": {**staged("ledger-switch"), "compliance_names_captured_at": __import__("runner2_support").captured_at(), "compliance_variable_names": compliance_names()},
            "routing": {**staged("routing"), "services": routing_rb()},
            "seo_activation": {"staged_services": ["seo"], "unrelated_staged_changes": 0,
                               "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), "seo_capabilities_by_env": sorted(sr.SEO_KILLED),
                               **owner_ok()},  # R10-Q2
            "commission_export": __import__("runner2_support").commission_export(self.frozen, self.run), "compliance_guard": guard(), "writer_export": __import__("runner2_support").commit_guard(self.frozen, guard(), self.run)["production_export"],
            "commission_guard": {**commission_guard(), "compliance_variable_names": __import__("runner2_support").guard_names()},
            "commission": commission(),
            "crash": __import__("runner2_support").crash_evidence(),
            "images_before": __import__("runner2_support").images_before(self.frozen),
            "schedule": {"cron": "0 11 * * *", "trigger_launch_enabled": "1", "captured_at": __import__("runner2_support").captured_at(), "first_due_utc_seconds": first_due()},
            "attest": att("backup-proof"), "inventory": __import__("runner2_support").inventory_export(self.frozen),
            "capacity": __import__("runner2_support").with_portal_health({"end_state_export": __import__("runner2_support").end_export(self.frozen, self.run),
                         "measured_at": now.isoformat(), "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32}
                                                                    for m in K.capacity_report.MEMBERS}}),
            # Round 12 (path A): ADOPT and the CONVERGE pre-evidence are production exports on the plan's target.
            "adopt": __import__("runner2_support").plan_export(self.frozen),
            "converge": __import__("runner2_support").plan_export(self.frozen),
        }

    def variants(self, ev):
        if type(ev) is not dict:
            return
        for k in list(ev):
            yield {x: y for x, y in ev.items() if x != k}
            for v in self.VALUES:
                yield {**ev, k: v}
            if type(ev[k]) is dict:
                for inner in list(ev[k])[:3]:
                    sub = ev[k][inner]
                    if type(sub) is dict:
                        for kk in list(sub):
                            yield {**ev, k: {**ev[k], inner: {x: y for x, y in sub.items() if x != kk}}}
                            for v in self.VALUES:
                                yield {**ev, k: {**ev[k], inner: {**sub, kk: v}}}
                    else:
                        for v in self.VALUES:
                            yield {**ev, k: {**ev[k], inner: v}}

    def test_fuzz(self):
        if not HEAD:
            self.fail("v2 verifiers take a step and a run context")
        self.history("production-branch-repoint", "closed-configuration", "secret-provision")
        from runner2_support import chain_begin
        chain_begin(self.run, self.plan, "compliance-commission", "merge", "secret-commit", "routing",  # round 7: readbacks after the begin
                    "capacity",  # round 10 (B3): capacity is measured after its begin
                    "baseline", "owner-activation:seo",  # R10-Q1/Q2: baseline and seo readbacks after their begin
                    "new-resources",  # round 12: the ADOPT export is captured after its begin
                    "owner-limits", "ledger-switch", "crash-notification", "schedule-activation")  # round 17: every readback
        steps = {"staged": "owner-limits", "ledger_switch": "ledger-switch", "routing": "routing", "attest": "backup-proof"}
        tried = 0
        for kind, good in self.good().items():
            self.assertTrue(sr.verify(kind, good, self.run, self.frozen, step=steps.get(kind)), kind)
            for ev in self.variants(good):
                tried += 1
                try:
                    sr.verify(kind, ev, self.run, self.frozen, step=steps.get(kind))
                except sr.Refused:
                    pass
                except Exception as e:  # noqa: BLE001
                    self.fail("%s crashed with %s on %r" % (kind, type(e).__name__, str(ev)[:200]))
        self.assertGreater(tried, 2000)


class SizeBoundsBeforeRead(Base):
    """rt-siphon unbounded-input:209/357, provision_operator.py:193 — size is refused BEFORE the bytes are read."""

    def big(self):
        f = self.root / "big.json"
        with open(f, "wb") as fh:
            fh.truncate(60 * 1024 * 1024)
        return f

    def peak(self, fn):
        tracemalloc.start()
        try:
            with contextlib.suppress(Exception):
                fn()
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    def test_evidence(self):
        f = self.big()
        self.assertLess(self.peak(lambda: sr.load_evidence(str(f))), 8 * 1024 * 1024)
        self.assertRefused("TOO_LARGE", sr.load_evidence, str(f))

    def test_plan(self):
        f = self.big()
        self.history("baseline")
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertLess(self.peak(lambda: self.call("begin", "decisions", plan=f)), 8 * 1024 * 1024)

    def test_binding(self):
        f = self.big()
        args = ["--apply", *["--confirm-" + x for x in ("exclusive-sitting", "production-branch-pinned",
                                                       "manual-sealing", "presence-manifest-current")],
                "--binding", str(f), "--binding-sha256", "0" * 64,  # round 7: reach the bounded read
                "--state", str(self.root / "state.json")]
        with patch.object(po.resource, "setrlimit", lambda *a: None), patch.object(po.os, "umask", lambda *a: 0):
            self.assertLess(self.peak(lambda: po.main(args)), 8 * 1024 * 1024)

    def test_dev_zero_is_not_a_regular_file(self):
        script = ("import sys; sys.path.insert(0, sys.argv[1]); import resource; "
                  "resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30)); import sitting_runner as sr\n"
                  "try:\n sr.load_evidence('/dev/zero')\nexcept sr.Refused as e: print('REFUSED', e)\n")
        r = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(GATE5)], capture_output=True, text=True,
                           timeout=60)
        self.assertIn("REFUSED EVIDENCE_NOT_A_REGULAR_FILE", r.stdout, r.stderr[-300:])


class FreezeRefusesMalformedBaselines(unittest.TestCase):
    """rt-gremlin malformed-input-accepted:freeze_plan.py:46 and crash-on-input (freeze tracebacks)."""

    def test_refusals(self):
        b = baseline()
        dup = copy.deepcopy(b)
        bad = copy.deepcopy(dup["environment"]["volumes"][0])
        bad.update(id=str(uuid.uuid4()), region="eu-west4", sizeMB=1)
        bad["mountedOn"] = {**bad["mountedOn"], "mountPath": "/tmp"}
        dup["environment"]["volumes"].insert(0, bad)
        nl = copy.deepcopy(b)
        nl["services"][0]["service"]["id"] += "\n"
        when = copy.deepcopy(b)
        when["captured_at"] = ["not", "a", "date"]
        idint = copy.deepcopy(b)
        idint["services"][0]["service"]["id"] = 7
        for case in (dup, nl, when, idint):
            with self.assertRaises(fp.Refused):
                fp.freeze(json.dumps(case))
        for raw in (json.dumps(b)[:-10], json.dumps(b).replace('"schema": 1', '"schema": NaN'),
                    json.dumps(b)[:-1] + ', "schema": 2}'):
            with self.assertRaises(fp.Refused):
                fp.freeze(raw)

    def test_cli_never_prints_a_traceback(self):
        with tempfile.TemporaryDirectory() as d:
            private = Path(d) / ".codex" / "private"
            private.mkdir(parents=True)
            for i, raw in enumerate(('{"truncated": ', '{"environment": {}}', json.dumps({"services": 7}))):
                f = Path(d) / "b.json"
                f.write_text(raw)
                r = subprocess.run([sys.executable, "-I", "-B", str(GATE5 / "freeze_plan.py"), str(f),
                                    str(private / ("out%d.json" % i)), "--reviewed-head", "ab" * 20],
                                   capture_output=True, text=True, timeout=60,
                                   env={"HOME": d, "PATH": os.environ.get("PATH", "/usr/bin")})
                self.assertEqual(r.returncode, 2)
                self.assertIn("FREEZE_REFUSED", r.stderr)
                self.assertNotIn("REVIEWED_HEAD", r.stderr)  # round 8: the baseline refusal, not the missing flag
                self.assertNotIn("Traceback", r.stderr)

    def test_freeze_keeps_image_source_and_restart_policy(self):
        """rt-mutagen M47, M53; rt-inquisitor unpinned rule 4."""
        b = baseline()
        for s in b["services"]:
            if s["service"]["name"] == "seo":
                s["config"]["source"] = {"image": "ghcr.io/example/seo@sha256:" + "c" * 64}
            if s["service"]["name"] == "ledger":
                s["config"]["deploy"] = {"restartPolicyType": "ON_FAILURE"}
        frozen = fp.freeze(json.dumps(b))
        self.assertEqual(frozen["preserve"]["seo"]["source_image"], "ghcr.io/example/seo@sha256:" + "c" * 64)
        self.assertEqual(frozen["preserve"]["ledger"]["restart_policy_observation"], "ON_FAILURE")

    def test_other_freeze_guards(self):
        """rt-mutagen M48-M52."""
        cases = []
        b = baseline(); next(s for s in b["services"] if s["service"]["name"] == "seo")["config"]["deploy"] = {
            "startCommand": "x"}; cases.append((b, "OWNER_START_COMMAND_PRESENT"))
        b = baseline(); b["environment"]["volumes"][0]["stagedChangeCount"] = 1; cases.append((b, "STAGED_VOLUME"))
        b = baseline(); b["environment"]["volumes"][0]["sizeMB"] = 4000; cases.append((b, "VOLUME_FACTS"))
        b = baseline(); b["services"][1]["service"]["id"] = b["services"][0]["service"]["id"]; cases.append(
            (b, "SERVICE_IDS"))
        for case, code in cases:
            with self.subTest(code), self.assertRaisesRegex(fp.Refused, code):
                fp.freeze(json.dumps(case))
        with patch.object(fp.phase_templates, "templates", lambda: {**fp.phase_templates.templates.__wrapped__()}
                          if hasattr(fp.phase_templates.templates, "__wrapped__") else None):
            pass
        real = fp.phase_templates.templates

        def extra_slot(read_text=None):  # round 8: freeze passes the bytes it read once
            t = real(read_text=read_text)
            t["phases"][0]["operations"][0]["arguments"]["note"] = "<unreviewed-slot>"
            return t

        with patch.object(fp.phase_templates, "templates", extra_slot), self.assertRaisesRegex(fp.Refused,
                                                                                               "UNEXPECTED_SLOT"):
            fp.freeze(json.dumps(baseline()))

    def test_inputs_list_every_gate5_file(self):
        # Round 4: every entry under deploy/gate5 (documentation included, no __pycache__ in a clean checkout).
        on_disk = {p.name for p in GATE5.iterdir() if p.name not in ("__pycache__", ".ruff_cache")}
        self.assertEqual(set(fp.INPUTS), on_disk)
        for must in ("sitting_runner.py", "freeze_plan.py", "compliance_commission.py", "provision_operator.py",
                     "credential_plan.py", "capacity_report.py", "phase_templates.py", "open_decisions.json"):
            self.assertIn(must, K.freeze_plan.INPUTS)


class FreezeInputsAndOutput(unittest.TestCase):
    """Lane M harness survivors on freeze_plan.py (round 1): structural baseline checks, bounded read, CLI output."""

    def refuse(self, b, code=""):
        with self.assertRaisesRegex(fp.Refused, code):
            fp.freeze(b if type(b) is str else json.dumps(b))

    def test_shapes(self):
        def svc(f):
            b = baseline()
            f(b)
            return b
        cases = [
            [], {"environment": [], "services": []}, {**baseline(), "services": {}},
            svc(lambda b: b["environment"].update(project=[])), svc(lambda b: b["environment"].update(volumes={})),
            svc(lambda b: b["services"].__setitem__(0, [])), svc(lambda b: b["services"][0].update(service=[])),
            svc(lambda b: b["services"][0].update(config=[])), svc(lambda b: b["services"][0].update(variableNames="P")),
            svc(lambda b: b["services"][0].update(variableNames=[1])),
            svc(lambda b: b["services"][0].update(stagedChanges=None)),
            svc(lambda b: b["services"][0]["config"].update(deploy="x")),
            svc(lambda b: b["services"][0]["config"].update(source="x")),
            svc(lambda b: b["services"][0]["config"].update(volumeMounts="x")),
            svc(lambda b: b["services"][0]["service"].pop("id")),
            svc(lambda b: b["services"][0]["service"].update(name="intruder")),
            svc(lambda b: b["services"][0]["service"].pop("name")),
            svc(lambda b: b["environment"]["volumes"].__setitem__(0, [])),
            svc(lambda b: b["environment"]["volumes"][0].update(mountedOn=None)),
            svc(lambda b: b["environment"]["volumes"][0].update(id="v1")),
            svc(lambda b: b["environment"]["volumes"][0].update(stagedChangeCount=False)),
            svc(lambda b: b["environment"]["volumes"][0].update(sizeMB=5000.0)),
        ]
        for b in cases:
            with self.subTest(b=str(b)[:60]):
                self.refuse(b)

    def test_volume_on_wrong_service_and_duplicate_ids(self):
        b = baseline()
        b["environment"]["volumes"][0]["mountedOn"]["serviceName"] = "detection"
        # Round 12 (B1): the one export model refuses first: this volume's serviceId is not detection's id
        self.refuse(b, "VOLUME_ATTACHMENT")
        b = baseline()
        b["environment"]["volumes"][1]["id"] = b["environment"]["volumes"][0]["id"]
        self.refuse(b, "VOLUME_IDS")

    def test_raw_text_limits(self):
        self.refuse("[]", "BASELINE_SCHEMA")
        self.refuse(" " * (fp.BASELINE_LIMIT + 1), "BASELINE_TOO_LARGE")
        with self.assertRaisesRegex(fp.Refused, "BASELINE_TOO_LARGE"):
            fp.decode_baseline(b"{}")
        exact = json.dumps(baseline())
        exact += " " * (fp.BASELINE_LIMIT - len(exact))
        self.assertEqual(len(exact), K.freeze_plan.BASELINE_LIMIT)
        self.assertEqual(fp.freeze(exact)["schema"], "gate5-frozen-plan-v1")

    def test_read_baseline(self):
        with tempfile.TemporaryDirectory() as d:
            ok = Path(d) / "ok.json"
            body = json.dumps(baseline())
            ok.write_text(body + " " * (fp.BASELINE_LIMIT - len(body)))
            self.assertEqual(len(fp.read_baseline(str(ok))), K.freeze_plan.BASELINE_LIMIT)
            big = Path(d) / "big.json"
            big.write_text(" " * (fp.BASELINE_LIMIT + 1))
            for path, code in ((big, "TOO_LARGE"), (Path(d) / "missing.json", "UNREADABLE"), (Path(d), "")):
                with self.subTest(code=code), self.assertRaisesRegex(fp.Refused, code):
                    fp.read_baseline(str(path))
            bad = Path(d) / "bad.json"
            bad.write_bytes(b'{"a": "' + bytes([0xFF, 0xFE]) + b'"}')
            with self.assertRaisesRegex(fp.Refused, "NOT_UTF8"):
                fp.read_baseline(str(bad))
            small = Path(d) / "small.json"
            small.write_text(body)
            self.assertEqual(fp.read_baseline(str(small)), body)

    def test_cli_writes_a_private_plan_once(self):
        with tempfile.TemporaryDirectory() as d:
            private = Path(d) / ".codex" / "private"
            private.mkdir(parents=True)
            src = Path(d) / "b.json"
            src.write_text(json.dumps(baseline()))
            out = private / "plan.json"
            env = {"HOME": d, "PATH": os.environ.get("PATH", "/usr/bin")}
            head = ["--reviewed-head", "ab" * 20]  # round 8: required
            r = subprocess.run([sys.executable, "-I", "-B", str(GATE5 / "freeze_plan.py"), str(src), str(out), *head],
                               capture_output=True, text=True, timeout=60, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            shown = json.loads(r.stdout)
            self.assertEqual(shown["plan_sha256"], hashlib.sha256(out.read_bytes()).hexdigest())
            self.assertEqual(shown["status"], "HOLD")
            self.assertEqual(shown["open_decisions"], ["D14-audit-price", "D16-seo-robots-fix"])
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
            plan = json.loads(out.read_text())
            self.assertEqual(plan["open_decisions"], ["D14-audit-price", "D16-seo-robots-fix"])
            self.assertEqual(out.read_text(), json.dumps(plan, indent=1, sort_keys=True) + "\n")
            r = subprocess.run([sys.executable, "-I", "-B", str(GATE5 / "freeze_plan.py"), str(src), str(out), *head],
                               capture_output=True, text=True, timeout=60, env=env)
            self.assertEqual(r.returncode, 2)  # never overwrites
            self.assertIn("OUT_EXISTS", r.stderr)
            r = subprocess.run([sys.executable, "-I", "-B", str(GATE5 / "freeze_plan.py"), "--bas", str(src),
                                str(private / "x.json"), *head], capture_output=True, text=True, timeout=60, env=env)
            self.assertEqual(r.returncode, 2)

    def test_schedule_observation_exposed(self):
        """Round 16: an export carries no backup schedules (the connector never shows them, r14 facts file): a mount
        that carries the key refuses, and every observation is UNKNOWN_NOT_EMPTY."""
        b = baseline()
        ledger = next(s for s in b["services"] if s["service"]["name"] == "ledger")
        vid = next(iter(ledger["config"]["volumeMounts"]))
        self.assertEqual(fp.freeze(json.dumps(b))["preserve"]["ledger"]["schedule_observation"], "UNKNOWN_NOT_EMPTY")
        ledger["config"]["volumeMounts"][vid]["backupSchedules"] = ["DAILY"]
        with self.assertRaisesRegex(fp.Refused, "BASELINE_VALUE:volumeMounts"):
            fp.freeze(json.dumps(b))


# ================================================================== rt-revenant / rt-usurper: binding and replay
class BaselineTarget(Base):
    """rt-usurper tenant-escape:224, rt-revenant stale-state-accepted:229 — baseline IDs must equal the plan's."""

    def test_other_project_with_same_names_refuses(self):
        other = copy.deepcopy(self.baseline)
        other["environment"]["project"]["id"] = str(uuid.uuid4())
        other["environment"]["environment"]["id"] = str(uuid.uuid4())
        self.assertRefused("TARGET", sr.verify, "baseline", other, self.run, self.frozen)

    def test_recreated_services_refuse(self):
        other = copy.deepcopy(self.baseline)
        other["services"][0]["service"]["id"] = str(uuid.uuid4())
        with self.assertRaises(sr.Refused):
            sr.verify("baseline", other, self.run, self.frozen)
        other = copy.deepcopy(self.baseline)
        new = str(uuid.uuid4())
        other["environment"]["volumes"][0]["id"] = new
        with self.assertRaises(sr.Refused):
            sr.verify("baseline", other, self.run, self.frozen)

    def test_source_repo_and_image_compared(self):
        """rt-mutagen M19, M20; rt-inquisitor unpinned rule 3."""
        for field, value in (("repo", "someone-else/fork"), ("image", "ghcr.io/x@sha256:" + "d" * 64)):
            other = copy.deepcopy(self.baseline)
            next(s for s in other["services"] if s["service"]["name"] == "orchestrator")["config"]["source"][field] = value
            self.assertRefused("BASELINE_SOURCE_DRIFT:orchestrator", sr.verify, "baseline", other, self.run,
                               self.frozen)

    def test_freshness_bounds(self):
        """rt-mutagen M21, M22."""
        now = dt.datetime.now(dt.timezone.utc)
        for delta in (dt.timedelta(hours=-1), dt.timedelta(hours=3)):
            other = copy.deepcopy(self.baseline)
            other["captured_at"] = (now - delta).isoformat()
            self.assertRefused("NOT_FRESH", sr.verify, "baseline", other, self.run, self.frozen)


class RunDirectoryReplay(Base):
    """rt-revenant replay-accepted:354 — records copied into a fresh run directory never let a step begin again."""

    def test_copied_run_directory_refuses(self):
        self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources",
                     "closed-configuration")
        fresh = self.root / "run2"
        fresh.mkdir(mode=0o700)
        for f in self.run.iterdir():
            shutil.copy(f, fresh / f.name)
        binding = self.root / "binding.json"
        binding.write_text(json.dumps(binding_for(self.baseline)))
        launched = []
        with patch.object(sr, "open_blockers", lambda n: []), \
                patch.object(sr, "run_writer_process", side_effect=lambda *a, **k: launched.append(a)):
            args = ["begin", "secret-provision", "--binding", str(binding)]
            if HEAD:
                args += ["--evidence", self.ev(__import__("runner2_support").inventory_export(self.frozen))]
            with self.assertRaises(sr.Refused):
                self.call(*args, run=fresh)
        self.assertEqual(launched, [])

    def test_records_without_manifest_refuse(self):
        self.history("baseline")
        fresh = self.root / "run3"
        fresh.mkdir(mode=0o700)
        for f in self.run.iterdir():
            if f.name != "manifest.json":
                shutil.copy(f, fresh / f.name)
        with patch.object(sr, "open_blockers", lambda n: []), self.assertRaises(sr.Refused):
            self.call("begin", "decisions", run=fresh)

    def test_edited_or_reordered_records_refuse(self):
        if not HEAD:
            self.fail("base has no record chain")
        self.history("baseline")
        rec = self.run / "rec-0001.json"
        data = json.loads(rec.read_text())
        data["status"] = "PASS"
        rec.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n")
        self.assertIn("INVALID", sr.status(self.run)["chain"])
        with patch.object(sr, "open_blockers", lambda n: []), self.assertRaises(sr.Refused):
            self.call("begin", "decisions")

    def test_record_from_another_run_refuses(self):
        if not HEAD:
            self.fail("base has no record chain")
        other = self.root / "other"
        other.mkdir(mode=0o700)
        self.history("baseline", run=other)
        self.history()
        shutil.copy(other / "rec-0001.json", self.run / "rec-0001.json")
        self.assertIn("INVALID", sr.status(self.run)["chain"])

    def test_bare_step_files_are_refused_as_forged(self):
        self.history("baseline")
        sr.write_new(self.run / "decisions.json", {"step": "decisions", "status": "PASS"})
        with patch.object(sr, "open_blockers", lambda n: []), self.assertRaises(sr.Refused):
            self.call("begin", "production-branch-repoint")


class EvidenceSingleUse(Base):
    """rt-revenant replay-accepted:249 — one evidence file closes one step in one run."""

    def test_same_attestation_cannot_close_two_steps(self):
        self.begin_open("backup-proof")
        f = self.ev(att("backup-proof"))
        self.assertEqual(self.call("close", "backup-proof", "--result", "PASS", "--evidence", f), 0)
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "schedule-removal")
        with self.assertRaises(sr.Refused):
            self.call("close", "schedule-removal", "--result", "PASS", "--evidence", f)
        self.assertEqual(self.status_of("schedule-removal"), "UNKNOWN")

    def test_same_commission_output_cannot_close_two_runs(self):
        f = self.ev(commission())
        self.begin_open("compliance-commission", evidence=commission_guard())
        self.assertEqual(self.call("close", "compliance-commission", "--result", "PASS", "--evidence", f), 0)
        run2 = self.root / "run2"
        run2.mkdir(mode=0o700)
        prior = [s["name"] for s in K.sitting_runner.STEPS[: [s["name"] for s in K.sitting_runner.STEPS].index("compliance-commission")]]
        self.history(*prior, run=run2)
        # Round 3: single use is keyed by canonical JSON, so the second run needs a semantically different guard
        # readback (a re-indented copy of the first is refused as reused evidence).
        g2 = commission_guard()
        # Round 4: duplicates or reordering are the same evidence; a second deployment record is a different one.
        g2["compliance_deployments"] = g2["compliance_deployments"] + [{"deployment_status": "REMOVED",
                                                                        "stopped_at": "config.load"}]
        held = (self.ks if hasattr(self, "ks") else sr.KEYSTORE).onetime  # R6-Q1: evidence rule only: the latches as if they were the second run's
        held.update(dict.fromkeys(held, sr.load_manifest(run2)[0]["run_id"]))
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "not_begun_elsewhere", lambda run, name: None):  # round 27: the first run's record would refuse it
            self.call("begin", "compliance-commission", "--evidence", self.ev(g2), run=run2)
        with self.assertRaises(sr.Refused):
            self.call("close", "compliance-commission", "--result", "PASS", "--evidence", f, run=run2)


class RunDirResolved(Base):
    """rt-labyrinth symlink-escape:171 — run_dir returns the resolved directory that every write then uses."""

    def test_returns_resolved_path(self):
        real = self.root / "real"
        (real / "r").mkdir(parents=True, mode=0o700)
        os.chmod(real / "r", 0o700)
        link = self.root / "link"
        link.symlink_to(real)
        self.assertEqual(Path(sr.run_dir(str(link / "r"))), (real / "r").resolve())

    def test_run_dir_outside_private_root_refuses(self):
        """rt-mutagen M26."""
        with tempfile.TemporaryDirectory() as other:
            d = Path(other) / "run"
            d.mkdir(mode=0o700)
            self.assertRefused("RUN_DIR_MUST_BE_PRIVATE", sr.run_dir, str(d))


# ================================================================== rt-splitsecond: concurrency and STOP
class StopUnderLock(Base):
    """rt-splitsecond toctou-window:351 — STOP is re-checked under the lock before every record; no PASS under STOP."""

    def test_stop_appearing_during_confirm_prevents_the_record(self):
        self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources",
                     "closed-configuration", "secret-provision")

        def stop_meanwhile(phrase):
            sr.write_new(self.run / "STOP", {"stopped_at": "secret-commit", "reason": "RAILWAY_CONFIG_APPLY_USED"})

        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "confirm", stop_meanwhile):
            with self.assertRaises(sr.Refused):
                self.call("begin", "secret-commit", "--evidence", self.ev(guard()))
        self.assertIsNone(self.status_of("secret-commit"))

    def test_close_pass_refused_under_stop(self):
        self.begin_open("closed-configuration")
        sr.write_new(self.run / "STOP", {"stopped_at": "x", "reason": "y"})
        self.assertRefused("RUN_STOPPED", self.close, "closed-configuration", staged("closed-configuration"))
        # Round 6b: the observed STOP is made durable at once (latch, STOP record, FAIL of the open step).
        self.assertEqual(self.status_of("closed-configuration"), "FAIL")

    def test_concurrent_begin_is_locked_out(self):
        self.history("baseline")
        inner = []

        def nested(phrase):
            with self.assertRaises(sr.Refused) as cm:
                with contextlib.redirect_stdout(io.StringIO()):
                    sr.main(["begin", "decisions", "--run", str(self.run), "--plan", str(self.plan)])
            inner.append(str(cm.exception))

        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "confirm", nested):
            self.call("begin", "decisions")
        self.assertTrue(inner and inner[0] in ("RUN_LOCKED",), inner)

    def test_race_fatal_and_good_begins(self):
        """Stress companion of the deterministic test above (the race itself is timing dependent)."""
        for trial in range(15):
            run = self.root / ("race%d" % trial)
            run.mkdir(mode=0o700)
            self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources",
                         "closed-configuration", "secret-provision", run=run)
            evs = [self.ev({**guard(), "railway_config_apply_used": True})] + [
                self.ev({**guard(), "compliance_variable_names": sorted(guard()["compliance_variable_names"]
                                                                        + ["X%d" % i])}) for i in range(1, 8)]
            bar = threading.Barrier(len(evs))

            def worker(e):
                bar.wait()
                with contextlib.suppress(Exception):
                    sr.begin(sr.run_dir(str(run)), "secret-commit", str(self.plan), None, e)

            ths = [threading.Thread(target=worker, args=(e,)) for e in evs]
            # patched once, outside the threads (patch.object is not thread-safe); print silenced the same way
            with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "print", create=True,
                                                                               new=lambda *a, **k: None):
                for t in ths:
                    t.start()
                for t in ths:
                    t.join()
            if (run / "STOP").exists() and sr.record(run, "secret-commit"):
                with self.assertRaises(sr.Refused), contextlib.redirect_stdout(io.StringIO()):
                    sr.main(["close", "secret-commit", "--result", "PASS", "--run", str(run), "--plan", str(self.plan),
                             "--evidence", self.ev({})])


# ================================================================== rt-inquisitor / rt-nemesis / rt-labyrinth: typed
class RoutingReadback(Base):
    """rt-inquisitor claim-falsified:open_decisions.json:79 — routing reads back production by commit."""

    def setUp(self):
        super().setUp()
        self.begin_open("routing")

    def test_staged_only_evidence_refuses(self):
        self.assertRefused("", self.close, "routing", staged("routing"))
        self.assertEqual(self.status_of("routing"), "UNKNOWN")

    def test_main_rebuild_readback_refuses(self):
        # Round 7 (rt-counterfeit vacuous-success-condition:1330): every case carries the owner-image Ledger row, so
        # it reaches the readback check it names; exact refusal codes.
        three = ("detection", "orchestrator", "stripe-gateway")
        owner = ledger_row()  # round 8: deployment id and captured_at
        bad = readback(three)
        bad["orchestrator"]["source_branch"] = "main"
        prod = "READBACK_NOT_PRODUCTION_" + sr.pt.PRODUCTION_COMMIT
        for services, code in ((bad, prod + ":orchestrator"), (readback(three, commit=SHORT), prod + ":detection"),
                               (readback(three, image="e" * 64), "READBACK_IMAGE_NOT_REPOINT_IMAGE:detection"),
                               (readback(three[:2]), "READBACK_SERVICE_SET")):
            with self.subTest(code):
                self.assertExactRefusal(code, self.close, "routing",
                                        {**staged("routing"), "services": {**services, "ledger": owner}})
        self.assertEqual(self.status_of("routing"), "UNKNOWN")

    def test_good_readback_passes(self):
        if not HEAD:
            self.fail("base routing takes no readback")
        self.assertEqual(self.close("routing", {**staged("routing"), "services": routing_rb()}), 0)

    def test_ledger_must_read_back_the_owner_image(self):
        """Q3 (Andre, 2026-12-20): the Ledger is read back at routing against the ledger-switch owner image."""
        cases = [readback(("detection", "orchestrator", "stripe-gateway")),  # ledger missing
                 routing_rb(ledger_row(image_sha256="e" * 64)),
                 routing_rb(ledger_row(source="repo")),
                 routing_rb(readback(("ledger",))["ledger"]),  # still production@569b029, not switched
                 routing_rb(ledger_row(extra=1)),
                 routing_rb({"source": "image", "image_sha256": LEDGER_OWNER_SHA})]  # round 8: no id, no time
        for services in cases:
            with self.subTest(services=str(services.get("ledger"))[:60]), self.assertRaises(sr.Refused):
                self.close("routing", {**staged("routing"), "services": services})
        self.assertEqual(self.status_of("routing"), "UNKNOWN")
        self.assertEqual(sr.ledger_owner_digest(), LEDGER_OWNER_SHA)


class LedgerSwitchProof(Base):
    """rt-nemesis unowned-surface:135 — ledger-switch must prove LEDGER_SERVICE_URL is gone from Compliance."""

    def setUp(self):
        super().setUp()
        self.begin_open("ledger-switch")

    def test_refusals(self):
        names = compliance_names()
        for ev in ({**staged("ledger-switch"), "staged_services": []}, staged("ledger-switch"),
                   {**staged("ledger-switch"), "compliance_names_captured_at": __import__("runner2_support").captured_at(), "compliance_variable_names": names + ["LEDGER_SERVICE_URL"]},
                   {**staged("ledger-switch"), "compliance_names_captured_at": __import__("runner2_support").captured_at(), "compliance_variable_names": names + ["LEDGER_SERVICE_URL\u200b"]},
                   {**staged("ledger-switch"), "staged_services": ["ledger"], "compliance_names_captured_at": __import__("runner2_support").captured_at(), "compliance_variable_names": names}):
            with self.subTest(ev=str(ev)[-60:]), self.assertRaises(sr.Refused):
                self.close("ledger-switch", ev)
        self.assertEqual(self.status_of("ledger-switch"), "UNKNOWN")

    def test_good(self):
        if not HEAD:
            self.fail("base ledger-switch takes no names readback")
        ev = {**staged("ledger-switch"), "compliance_names_captured_at": __import__("runner2_support").captured_at(), "compliance_variable_names": compliance_names() + ["RAILWAY_SERVICE_ID"]}
        self.assertEqual(self.close("ledger-switch", ev), 0)


class StagedServicesPerStep(Base):
    """rt-labyrinth substitution-accepted:250, rt-revenant replay-accepted:249 (one file closes 9 steps),
    rt-mutagen M31 — staged services must equal the frozen phase's set for THAT step."""

    def test_each_staged_step(self):
        extras = {"owner-limits": lambda: {"ledger_deployment_status": "SUCCESS"}, "control-activation": control_ok, "owner-activation:legal": owner_ok}
        for name, good in (("owner-limits", PHASE_SET["owner-limits"]), ("control-activation",
                                                                           PHASE_SET["control-activation"]),
                           ("owner-activation:legal", ["legal"])):
            with self.subTest(name):
                self.run = self.root / ("run-" + name.replace(":", "-"))  # round 4: a fresh directory per sitting
                self.run.mkdir(mode=0o700)
                fresh_registry(sr.KEYSTORE, self.root)
                self.begin_open(name)
                x = extras[name]()
                for wrong in ([], ["seo"], good + ["detection"]):
                    if wrong == good:
                        continue
                    with self.assertRaises(sr.Refused):
                        self.close(name, {"staged_services": wrong, "unrelated_staged_changes": 0,
                                          "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), **x})
                with self.assertRaises(sr.Refused):
                    self.close(name, {"staged_services": good, "unrelated_staged_changes": 0,
                                      "readback_matches_frozen_plan": False, "captured_at": __import__("runner2_support").captured_at(), **x})
                self.assertEqual(self.close(name, {"staged_services": good, "unrelated_staged_changes": 0,
                                                   "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), **x}), 0)


class FirstDueD12(Base):
    """rt-nemesis business-logic-abuse:268 — D12: first due is exactly 11:00 UTC the day after the LA close date.
    Round 3: chosen and checked at closed-configuration; schedule-activation must equal the recorded value."""

    def test_only_the_d12_value_passes(self):
        due = first_due()
        ok = {"cron": "0 11 * * *", "trigger_launch_enabled": "1", "captured_at": __import__("runner2_support").captured_at(), "first_due_utc_seconds": due}
        if HEAD:
            self.history("closed-configuration", facts={"closed-configuration": {"first_due_utc_seconds": due}})
            __import__("runner2_support").chain_begin(self.run, self.plan, "schedule-activation")  # round 17: capture rule
            self.assertTrue(sr.verify("schedule", ok, self.run, self.frozen))
        for bad in (due + 86400, due + 366 * 86400, 86400 * 10 ** 12 + 39600, due - 86400, True, float(due),
                    str(due)):
            with self.subTest(bad=bad), self.assertRaises(sr.Refused):
                sr.verify("schedule", {**ok, "first_due_utc_seconds": bad}, self.run, self.frozen)

    def test_la_date_not_utc_date(self):
        if not HEAD:
            self.fail("base has no D12 rule")
        # 2026-12-21T05:00Z is 2026-12-20 21:00 in Los Angeles: first due is 2026-12-21T11:00Z (not the 22nd).
        now = dt.datetime(2026, 12, 21, 5, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(sr.first_due_for(now), int(dt.datetime(2026, 12, 21, 11, tzinfo=dt.timezone.utc).timestamp()))
        # 2026-12-21T10:00Z is 02:00 the 21st in LA: first due is the 22nd, the same-LA-day 21st refuses (checked
        # where the value is chosen: the closed-configuration close).
        now = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.timezone.utc)
        same_day = int(dt.datetime(2026, 12, 21, 11, tzinfo=dt.timezone.utc).timestamp())
        # Round 12 (CONVERGE): the close evidence also carries converged_export, captured after the step's begin.
        from runner2_support import begun_at, closed_configuration_close, plan_export
        stamp = (now + dt.timedelta(seconds=55)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")  # round 13: > begin + 60 s
        with patch.object(sr, "dt", type("D", (), {"datetime": type("T", (dt.datetime,), {
                "now": staticmethod(lambda tz=None: now - dt.timedelta(seconds=10))}), "timezone": dt.timezone,
                "timedelta": dt.timedelta, "date": dt.date})):
            begun_at(self.run, self.plan, "closed-configuration")
        ok = closed_configuration_close(self.frozen, same_day, plan_export(self.frozen, True, stamp))
        self.assertRefused("FIRST_DUE_INVALID", sr.verify, "staged", ok, self.run, self.frozen,
                           step="closed-configuration", now=now)
        from runner2_support import converged_values  # round 13: the observer's value is read back too
        self.assertTrue(sr.verify("staged", {**ok, "backup_first_due_utc_seconds": same_day + 86400,
                                             "converged_values": converged_values(same_day + 86400, stamp)}, self.run,
                                  self.frozen, step="closed-configuration", now=now))


class ProductionReadbackRules(Base):
    """rt-usurper tenant-escape:316; rt-mutagen M15, M16, M17; rt-inquisitor unpinned rule 2 — merge readback."""

    def setUp(self):
        super().setUp()
        self.begin_open("merge")

    def test_refusals(self):
        # Round 7 (rt-counterfeit vacuous-success-condition:1456): complete merge evidence (named checks, merge and
        # reviewed commits), so each case reaches the check it names; exact refusal codes.
        prod = "READBACK_NOT_PRODUCTION_" + sr.pt.PRODUCTION_COMMIT
        cases = [({"services": readback()}, "READBACK_SCHEMA"),
                 ({**merge_evidence(readback()), "result": "FAIL"}, "ATTESTATION_INCOMPLETE"),
                 (merge_evidence({}), "READBACK_SERVICE_SET"),
                 (merge_evidence(readback(FOUR[:3])), "READBACK_SERVICE_SET")]
        for field, value, code in (("source_repo", "someone-else/zbm-zbc", prod), ("source_branch", "main", prod),
                                   ("deployment_commit", SHORT, prod),
                                   ("image_sha256", "f" * 64, "READBACK_IMAGE_NOT_REPOINT_IMAGE"),
                                   ("deployment_id", "not-a-uuid", "READBACK_DEPLOYMENT_ID")):
            rb = readback()
            rb["ledger"][field] = value
            cases.append((merge_evidence(rb), code + ":ledger"))
        for ev, code in cases:
            with self.subTest(code):
                self.assertExactRefusal(code, self.close, "merge", ev)
        self.assertEqual(self.status_of("merge"), "UNKNOWN")

    def test_good(self):
        if not HEAD:
            self.fail("base readback has no repo/full commit/image")
        self.assertEqual(self.close("merge", merge_evidence(readback())),
                         0)


class GuardAndRuleTable(Base):
    """rt-mutagen M01, M08, M10, M11, M12, M24, M25, M28, M30, M32-M36; rt-gremlin :329/:345; rt-inquisitor rule 1."""

    def test_commission_guard_extra_staged_key(self):
        e = commission_guard()
        e["staged_on_compliance"]["BACKUP_LAUNCH_ENABLED"] = "1"
        self.assertRefused("COMMISSION_STAGED_MISMATCH", sr.verify, "commission_guard", e, self.run, self.frozen)

    def test_compliance_guard_schema(self):
        for e in ({**guard(), "compliance_deployments": [{"deployment_status": "CRASHED", "stopped_at": "config.load",
                                                          "x": 1}]},
                  {**guard(), "compliance_variable_names": guard()["compliance_variable_names"]
                   + ["COMPLIANCE_LEGAL_URL\u200b"]}):
            with self.subTest(e=str(e)[-50:]), self.assertRaises(sr.Refused):
                sr.verify("compliance_guard", e, self.run, self.frozen)

    def test_repoint_rules(self):
        self.history("baseline", "decisions")
        __import__("runner2_support").chain_begin(self.run, self.plan, "production-branch-repoint")  # round 20: begin records the images
        self.assertIn("repointed", sr.verify("repoint", repoint(self.frozen), self.run, self.frozen))
        cases = []
        for path, value in ((("services", "ledger", "source_repo"), "someone-else/fork"),
                            (("services", "ledger", "image_sha256"), "not-read"),
                            (("ledger", "ledger_log_path"), "/data/x\x00y"), (("ledger", "ledger_log_path"), "/data/x\ny")):
            e = repoint(self.frozen)
            node = e
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
            if path[-1] == "image_sha256":
                node["before"]["image_sha256"] = value
            cases.append(e)
        for e in cases:
            with self.subTest(e=str(e)[:40]), self.assertRaises(sr.Refused):
                sr.verify("repoint", e, self.run, self.frozen)
        b = baseline()
        next(s for s in b["services"] if s["service"]["name"] == "ledger")["config"]["deploy"] = {
            "restartPolicyType": "ON_FAILURE"}
        frozen = fp.freeze(json.dumps(b))
        e = repoint(frozen)
        e["ledger"].update(restart_policy_before="NEVER", restart_policy_after="NEVER")
        self.assertRefused("LEDGER_SETTINGS_CHANGED", sr.verify, "repoint", e, self.run, frozen)

    def test_new_ids(self):
        """Round 12 (path A): new-resources ADOPTS; its evidence is a production export on the plan's target (the
        'new_ids' kind is gone: nothing is created, so no new id can be supplied)."""
        from runner2_support import begun_at, plan_export
        self.assertRefused("UNKNOWN_EVIDENCE_KIND", sr.verify, "new_ids", {"services": {}, "volumes": {}}, self.run,
                           self.frozen)
        begun_at(self.run, self.plan, "new-resources")
        good = plan_export(self.frozen)
        self.assertTrue(sr.verify("adopt", good, self.run, self.frozen))
        for mutate in (lambda e: e.update(extra=1),
                       lambda e: e["services"][0]["service"].update(id=str(uuid.uuid4())),
                       lambda e: e["environment"]["volumes"][0].update(id=str(uuid.uuid4()))):
            e = copy.deepcopy(good)
            mutate(e)
            with self.subTest(e=str(e)[:40]), self.assertRaises(sr.Refused):
                sr.verify("adopt", e, self.run, self.frozen)

    def test_crash_commission_attest(self):
        for kind, e in (("crash", {"deployment_status": "SUCCESS", "matching_email_received": True}),
                        ("commission", {**commission(), "listener_started": True}),
                        ("attest", {"result": "FAIL", "checked": ["x"]}),
                        ("attest", {"result": "PASS", "checked": [None]}),
                        ("attest", {"result": "PASS", "checked": [0]}),
                        ("attest", {"result": "PASS", "checked": [""]})):
            with self.subTest(kind=kind, e=e), self.assertRaises(sr.Refused):
                sr.verify(kind, e, self.run, self.frozen)

    def test_step_without_pre_check_refuses_evidence(self):
        with self.assertRaisesRegex(sr.Refused, "STEP_TAKES_NO_PRE_EVIDENCE"):
            self.call("begin", "baseline", "--evidence", self.ev({"x": 1}))

    def test_binding_must_be_private(self):
        self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources",
                     "closed-configuration")
        with tempfile.TemporaryDirectory() as other:
            b = Path(other) / "b.json"
            b.write_text("{}")
            launched = []
            args = ["begin", "secret-provision", "--binding", str(b)]
            if HEAD:
                args += ["--evidence", self.ev(__import__("runner2_support").inventory_export(self.frozen))]
            with patch.object(sr, "open_blockers", lambda n: []), \
                    patch.object(sr, "run_writer_process", side_effect=lambda *a, **k: launched.append(a)):
                self.assertRefused("BINDING_MUST_BE_PRIVATE", self.call, *args)
        self.assertEqual(launched, [])
        self.assertIsNone(self.status_of("secret-provision"))

    def test_writer_exit_1_with_complete_state_is_fail(self):
        self.history("baseline", "decisions", "production-branch-repoint", "merge", "new-resources",
                     "closed-configuration")
        binding = self.root / "binding.json"
        binding.write_text(json.dumps(binding_for(self.baseline)))

        def fake(args, timeout):
            (self.run / "writer-state.json").write_text(json.dumps({"status": "COMPLETE_HOLD", "completed_names": [],
                                                                     "attempted_name": None}))
            return type("R", (), {"returncode": 1})()

        args = ["begin", "secret-provision", "--binding", str(binding)]
        if HEAD:
            args += ["--evidence", self.ev(__import__("runner2_support").inventory_export(self.frozen))]
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", side_effect=__import__("runner2_support").began(fake)):
            self.call(*args)
        self.assertEqual(self.status_of("secret-provision"), "FAIL")

    def test_evidence_size_bound(self):
        f = self.root / "big.json"
        f.write_text(json.dumps({"checked": ["x" * 100] * 25000, "result": "PASS"}))
        self.assertGreater(f.stat().st_size, 2_000_000)
        with self.assertRaises(sr.Refused):
            sr.load_evidence(str(f))

    def test_zero_staged_precondition(self):
        if not HEAD:
            self.fail("base has no writer precondition evidence")
        # R14-Q1: the pre-evidence is the inventory export; anything staged, a stale capture or a non-export refuses.
        from runner2_support import inventory_export
        staged = inventory_export(self.frozen)
        staged["services"][0]["stagedChanges"] = [{"x": 1}]
        for e, code in ((staged, "STAGED_CHANGES_PRESENT"), ({"environment_staged_changes": 0}, "BASELINE_SCHEMA"),
                        ({}, "BASELINE_SCHEMA")):
            with self.subTest(code=code):
                self.assertRefused(code, sr.verify, "inventory", e, self.run, self.frozen)


# ================================================================== mutation round 2 (Lane M harness survivors)
class ChainAndManifestRules(Base):
    """Survivors of the Lane M harness on sitting_runner.py (round 1, seed 1): forged-but-linked records, transitions,
    manifest schema, registry, CLI exactness, secret-commit names vs services, decisions re-check, writer re-hash."""

    def setUp(self):
        super().setUp()
        if not HEAD:
            self.fail("v2 chain")

    def relink(self, mutate):
        """Rewrite the chain after `mutate(records)` with correct prev hashes (a forger with the code)."""
        m, m_sha = sr.load_manifest(self.run)
        recs = [json.loads((self.run / ("rec-%04d.json" % i)).read_text()) for i in
                range(1, len([p for p in self.run.iterdir() if p.name.startswith("rec-")]) + 1)]
        for p in self.run.iterdir():
            if p.name.startswith("rec-"):
                p.unlink()
        recs = mutate(recs)
        prev = m_sha
        key = sr.KEYSTORE.get_key(m["run_id"])  # round 3: a forger WITH the key, to test the checks behind the HMAC
        for i, r in enumerate(recs, 1):
            r["seq"], r["prev_record_sha256"] = i, prev
            r["hmac"] = sr.mac(key, r)
            data = sr.canonical(r)
            (self.run / ("rec-%04d.json" % i)).write_bytes(data)
            prev = sr.sha(data)
        sr.KEYSTORE.set_head(m["run_id"], sr.head_value(len(recs), prev))

    def test_linked_record_with_foreign_run_id_refuses(self):
        self.history("baseline")
        self.relink(lambda recs: [{**r, "run_id": str(uuid.uuid4())} for r in recs])
        self.assertIn("RECORD_NOT_BOUND_TO_RUN", sr.status(self.run)["chain"])

    def test_linked_pass_without_begin_refuses(self):
        self.history("baseline")
        self.relink(lambda recs: [r for r in recs if r["status"] != "UNKNOWN"])
        self.assertIn("RECORD_TRANSITION", sr.status(self.run)["chain"])

    def test_linked_double_close_refuses(self):
        self.history("baseline")
        self.relink(lambda recs: recs + [{**recs[-1], "status": "FAIL"}])
        self.assertIn("RECORD_TRANSITION", sr.status(self.run)["chain"])

    def test_manifest_with_extra_key_refuses(self):
        self.call("init")
        f = self.run / "manifest.json"
        m = json.loads(f.read_text())
        m["extra"] = 1
        f.write_text(json.dumps(m))
        self.assertRefused("MANIFEST_SCHEMA", self.call, "begin", "baseline")

    def test_files_are_private(self):
        self.history("baseline")
        for p in self.run.iterdir():
            self.assertEqual(p.stat().st_mode & 0o777, 0o600, p.name)

    def test_evidence_registry_symlink_refuses(self):
        # Round 7: a registry that is not a real directory is a broken registry: every close refuses (round 22: and ends nothing).
        self.begin_open("backup-proof")
        other, reg = self.root / "elsewhere", self.root / ".gate5-evidence-used"
        if reg.exists():
            reg.rename(other)
        else:
            other.mkdir()
        reg.symlink_to(other)
        self.assertRefused("EVIDENCE_REGISTRY", self.close, "backup-proof",
                           att("backup-proof"))
        self.assertEqual(self.status_of("backup-proof"), "UNKNOWN")

    def test_close_on_uninitialised_run_refuses_cleanly(self):
        self.assertRefused("RUN_NOT_INITIALISED", self.close, "baseline", self.baseline)

    def test_unknown_step_refuses_cleanly(self):
        self.assertRefused("UNKNOWN_STEP", self.call, "begin", "no-such-step")

    def test_plan_without_preserve_refuses_at_begin(self):
        plan = self.root / "p.json"
        plan.write_text(json.dumps({k: v for k, v in self.frozen.items() if k != "preserve"}))
        self.assertRefused("FROZEN_PLAN", self.call, "begin", "baseline", plan=plan)
        bad = copy.deepcopy(self.frozen)
        bad["preserve"]["ledger"] = {"variableNames": "PORT"}
        plan.write_text(json.dumps(bad))
        self.assertRefused("FROZEN_PLAN", self.call, "begin", "baseline", plan=plan)

    def test_cli_options_are_exact(self):
        self.call("begin", "baseline")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            sr.main(["close", "baseline", "--run", str(self.run), "--plan", str(self.plan), "--res", "FAIL"])
        self.assertEqual(self.status_of("baseline"), "UNKNOWN")

    def test_status_and_dormant_exit_0(self):
        self.history("baseline")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sr.main(["status", "--run", str(self.run)]), 0)
            self.assertEqual(sr.main([]), 0)
        self.assertIn('"chain": "VALID"', out.getvalue())
        self.assertIn("HOLD: sitting runner is dormant", out.getvalue())

    def test_raw_text_scan_catches_long_numbers(self):
        f = self.ev(None, raw='{"result": "PASS", "checked": ["x"], "n": 1234567890123456789012345678901234567890}')
        self.assertRefused("SECRET", sr.load_evidence, f)

    def test_decisions_verify_rechecks_open_entries(self):
        f = self.root / "d.json"
        f.write_text(json.dumps({"decisions": [{"id": "DX", "status": "OPEN", "blocks": ["admission"]}]}))
        with patch.object(sr, "DECISIONS", f):
            self.assertRefused("OPEN_DECISIONS:DX", sr.verify, "decisions", None, self.run, self.frozen)

    def test_secret_commit_names_and_services_each_checked(self):
        self.history("production-branch-repoint", "secret-provision")
        from runner2_support import chain_begin
        chain_begin(self.run, self.plan, "secret-commit")  # round 7: the readback is captured after the begin
        good = {"staged_services": ["compliance", "ledger", "legal"], **__import__("runner2_support").live_proof(self.frozen, self.run), "staged_names": WRITER_NAMES,
                "live_variable_names": __import__("runner2_support").live_names(self.frozen, self.run), "live_names_captured_at": __import__("runner2_support").captured_at(), "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(), "services": readback(new=("ledger",))}
        self.assertTrue(sr.verify("secret_commit", good, self.run, self.frozen))
        for ev, code in (({**good, "staged_names": WRITER_NAMES[:2] + ["orchestrator.OTHER_NAME"]},
                          "SECRET_COMMIT_NAMES_NOT_WRITER_STATE"),
                         ({**good, "staged_services": ["compliance", "ledger"]},
                          "SECRET_COMMIT_SERVICES_NOT_WRITER_STATE"),
                         ({**good, "unrelated_staged_changes": False}, "SECRET_COMMIT_SCHEMA"),
                         ({**good, "readback_matches_frozen_plan": 1}, "SECRET_COMMIT_SCHEMA")):
            with self.subTest(code):
                self.assertRefused(code, sr.verify, "secret_commit", ev, self.run, self.frozen)

    def test_writer_rehash_against_manifest(self):
        self.history("baseline")
        run = sr.open_run(self.run, self.plan)[0]
        run.m = {**run.m, "code": {**run.m["code"], "provision_operator.py": "0" * 64}}
        self.assertRefused("WRITER_CODE_DRIFT:provision_operator.py", sr.writer_argv, run, str(self.root / "b.json"),
                           "0" * 64)

    def test_baseline_freshness_inside_the_window(self):
        # R10-Q1 (round 10b): the export is captured after the baseline step's begin and passes fresh_capture, whose
        # 30-minute window is now the binding one (was 0, 90, 119 minutes against the 2 h window).
        for minutes in (0, 20, 29):
            other = copy.deepcopy(self.baseline)
            other["captured_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).isoformat()
            with self.subTest(minutes=minutes):
                self.assertTrue(sr.verify("baseline", other, self.run, self.frozen,
                                          now=dt.datetime.fromisoformat(other["captured_at"])
                                          + dt.timedelta(minutes=minutes),
                                          ctx=__import__("runner2_support").begun_before("baseline",
                                                                                         other["captured_at"])))


# ================================================================== whole sitting, offline
class WholeSittingWiring(Base):
    # Round 13 hooks (the real-writer walk in test_gate5_runner2_round13 overrides them): the writer launch seam, the
    # binding and the names the writer wrote (secret-commit's staged names and services, ledger-switch's Compliance).
    def writer_seam(self):
        def writer(args, timeout, on_ready=None):
            if on_ready is not None:
                on_ready(len(WRITER_NAMES))  # R14-Q1: READY, then the runner records UNKNOWN and takes the latch
            (self.run / "writer-state.json").write_text(json.dumps(
                {"status": "COMPLETE_HOLD", "completed_names": WRITER_NAMES, "attempted_name": None}))
            return type("R", (), {"returncode": 0})()
        return writer

    def binding_obj(self):
        return binding_for(self.baseline)  # round 12: the adopted ids are the baseline's

    def written_names(self):
        return WRITER_NAMES

    """Wiring: every step begun and closed in order through main(), with exit codes; one bound chain at the end."""

    def test_full_run(self):
        if not HEAD:
            self.fail("v2 wiring")
        binding = self.root / "binding.json"
        writer = self.writer_seam()

        from runner2_support import captured_at, closed_configuration_close, plan_export, recaptured
        binding.write_text(json.dumps(self.binding_obj()))
        # Round 23 (N29): every file is made when its command is given. Files made before the first step carry times that a slow machine leaves behind.
        close_ev = {
            "baseline": lambda: recaptured(self.baseline, captured_at()),
            "production-branch-repoint": lambda: repoint(self.frozen),
            "merge": lambda: merge_evidence(readback()),
            # Round 12 (path A): ADOPT and CONVERGE read production exports taken after their begin.
            "new-resources": lambda: plan_export(self.frozen),
            "closed-configuration": lambda: closed_configuration_close(self.frozen, first_due()),
            "secret-commit": lambda: {**__import__("runner2_support").live_proof(self.frozen, self.run),
                                      "staged_services": sorted({x.split(".")[0] for x in self.written_names()}),
                                      "staged_names": self.written_names(),
                                      "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "captured_at": __import__("runner2_support").captured_at(),
                                      "services": readback(new=[s for s in FOUR if any(x.startswith(s + ".") for x in self.written_names())])},
            "compliance-commission": commission,
            "ledger-switch": lambda: {**staged("ledger-switch"),
                                      "compliance_names_captured_at": __import__("runner2_support").captured_at(), "compliance_variable_names": compliance_names(self.written_names())},
            "routing": lambda: {**staged("routing"), "services": routing_rb()},
            "owner-limits": lambda: staged("owner-limits"),
            **{"owner-activation:" + o: lambda o=o: {"staged_services": [o], "unrelated_staged_changes": 0,
                                                     "readback_matches_frozen_plan": True, "captured_at": captured_at(),
                                                     **owner_ok(),  # R10-Q2: seo too
                                                     **({"seo_capabilities_by_env": ["audit", "fetch", "render", "ai_probe"]} if o == "seo" else {})}
               for o in K.sitting_runner.OWNER_ORDER},
            "control-activation": lambda: {**staged("control-activation"), **control_ok()},
            "crash-notification": lambda: __import__("runner2_support").crash_evidence(),
            "schedule-activation": lambda: {"cron": "0 11 * * *", "trigger_launch_enabled": "1", "captured_at": captured_at(),
                                            "first_due_utc_seconds": first_due()},
            # Round 10 (B3): measured after capacity's begin, so built at close time.
            "capacity": lambda: __import__("runner2_support").with_portal_health({"end_state_export": __import__("runner2_support").end_export(self.frozen, self.run),
                                 "measured_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                 "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32}
                                            for m in K.capacity_report.MEMBERS}}),
        }
        pre = {"secret-provision": lambda: __import__("runner2_support").inventory_export(self.frozen, self.binding_obj()),
               "secret-commit": guard,
               "compliance-commission": commission_guard}
        self.assertEqual(self.call("init"), 0)
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", side_effect=writer):
            # Round 10: a sitting run is every step but admission (admission is a separate admission run).
            for s in [x for x in K.sitting_runner.STEPS if x["name"] in getattr(sr, "SITTING_STEPS", [y["name"] for y in K.sitting_runner.STEPS])]:
                n = s["name"]
                args = ["begin", n] + (["--evidence", self.ev(pre[n]() if callable(pre[n]) else pre[n])] if n in pre else []) + (
                    ["--binding", str(binding)] if s["kind"] == "writer" else [])
                with (__import__("runner2_support").before_the_merge() if n == "production-branch-repoint"
                      else contextlib.nullcontext()):
                    self.assertEqual(self.call(*args), 0, n)
                if n in ("decisions", "secret-provision"):
                    continue
                ev = close_ev.get(n, att(n))
                ev = ev() if callable(ev) else ev
                self.assertEqual(self.close(n, ev), 0, n)
        st = sr.status(self.run)
        self.assertEqual(st["chain"], "VALID")
        self.assertEqual({x["status"] for x in st["steps"]}, {"PASS"})
        n_steps = len(getattr(sr, "SITTING_STEPS", K.sitting_runner.STEPS))
        self.assertEqual(len([p for p in self.run.iterdir() if p.name.startswith("rec-")]), 2 * n_steps)
        if hasattr(sr, "SITTING_STEPS"):
            self.assertEqual(st["run"], "SITTING1_COMPLETE")
            self.assertIn('"run": "SITTING1_COMPLETE"', self.out.getvalue())
        printed = self.out.getvalue()
        for i in [self.frozen["target"]["project_id"], *self.frozen["target"]["services"].values()]:
            self.assertNotIn(i, printed)

    def test_init_twice_refuses(self):
        if not HEAD:
            self.fail("v2 init")
        self.call("init")
        self.assertRefused("RUN_ALREADY_INITIALISED", self.call, "init")


if __name__ == "__main__":
    unittest.main()
