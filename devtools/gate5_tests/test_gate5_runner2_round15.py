"""Gate 5 sitting runner, round 15 (eng-gate5-runner2, Dec 22 2026): regression tests for red team #15
(runner15-657a254-20261222T171717Z), each from a real entry point (begin/close/verify through the runner, the writer's
preflight/execute_latched, writer_binding.py and converged_values_readback.py as programs), plus the coordinator's
13:26 PT list-and-confirm (custody) item and the FALCON rule meta-test.

Offline and synthetic only.
"""

import ast
import copy
import datetime as dt
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
sys.path.insert(0, str(REPO / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import credential_plan as cp  # noqa: E402
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import runner2_support as rs  # noqa: E402
import writer_binding as wb  # noqa: E402
from runner2_support import (begun_at, captured_at, chain_pass, independent_export, inventory_export,  # noqa: E402
                             reviewed_head)

svc = r13.svc
U = dt.timezone.utc
po = sr.provision_operator


def refused(fn, *a, **k):
    import converged_values_readback as cvr
    import writer_binding as wb
    try:
        fn(*a, **k)
    except (sr.Refused, fp.Refused, wb.Refused, cvr.Refused, cp.Refused, po.Refused) as e:
        return str(e)
    return None


def model_of(export):
    return fp.check_baseline(export, "sitting")


# =========================================================================== 1. latestDeployment reported (high)
class LatestDeploymentReported(r13.LiveBase):
    """rt-counterfeit vacuous-success-condition:2417 (high): an export that leaves latestDeployment off every service
    was accepted and the PASS note said 'client-portal has no deployment'. The live-shape baseline reports it on the
    7 deployed services and not on the portal."""

    def adopt(self, export):
        return sr.verify("adopt", export, self.run, self.frozen)

    def test_reported_by_the_baseline_but_not_by_the_export_refuses(self):
        begun_at(self.run, self.plan, "new-resources")
        e = independent_export(self.frozen)
        for s in e["services"]:
            s.pop("latestDeployment", None)
        msg = refused(self.adopt, e)
        self.assertTrue(msg.startswith("ADOPT_INCOMPLETE:"), msg)
        self.assertIn("legal:latestDeployment-reported", msg)

    def test_reported_by_the_export_but_not_by_the_baseline_refuses(self):
        begun_at(self.run, self.plan, "new-resources")
        e = independent_export(self.frozen)
        svc(e, "client-portal")["latestDeployment"] = None  # reported: no deployment; the baseline did not report it
        self.assertEqual(refused(self.adopt, e), "ADOPT_INCOMPLETE:client-portal:latestDeployment-reported")

    def test_unreported_portal_note_says_not_checked(self):
        begun_at(self.run, self.plan, "new-resources")
        note = self.adopt(independent_export(self.frozen))
        self.assertIn("client-portal latest deployment not reported by the export; not checked", note)
        self.assertNotIn("client-portal has no deployment", note)

    def test_reported_portal_is_compared_and_the_note_says_so(self):
        b = copy.deepcopy(self.baseline)
        svc(b, "client-portal")["latestDeployment"] = {}  # reported: no deployment
        self.frozen = fp.freeze(json.dumps(b), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))
        begun_at(self.run, self.plan, "new-resources")
        note = self.adopt(independent_export(self.frozen))
        self.assertIn("client-portal has no deployment (reported and compared)", note)
        deployed = independent_export(self.frozen)
        svc(deployed, "client-portal")["latestDeployment"] = {"id": str(uuid.uuid4()), "at": captured_at(-5)}
        self.assertEqual(refused(self.adopt, deployed), "ADOPT_PORTAL_NOT_EMPTY")
        gone = independent_export(self.frozen)
        svc(gone, "client-portal").pop("latestDeployment")
        self.assertEqual(refused(self.adopt, gone), "ADOPT_INCOMPLETE:client-portal:latestDeployment-reported")

    def test_the_model_keeps_whether_it_is_reported(self):
        e = independent_export(self.frozen)
        m = model_of(e)
        self.assertTrue(m["services"]["legal"]["latestDeploymentReported"])
        self.assertFalse(m["services"]["client-portal"]["latestDeploymentReported"])
        self.assertIs(self.frozen["preserve"]["client-portal"]["latestDeploymentReported"], False)
        self.assertIs(self.frozen["preserve"]["legal"]["latestDeploymentReported"], True)
        svc(e, "legal")["latestDeployment"] = None
        self.assertTrue(model_of(e)["services"]["legal"]["latestDeploymentReported"])  # null: reported, none


# =========================================================================== 2. secret-provision inventory converged
class InventoryConverged(r13.RealWriterWalk):
    """rt-revenant stale-state-accepted:2366: production drifted after the closed-configuration PASS (a retired name
    back, an older image, another restart policy) and the writer still wrote 47 values."""

    def fresh_run(self):
        self.run = self.root / ("run-" + uuid.uuid4().hex[:8])
        self.run.mkdir(mode=0o700)

    def drifted(self, mutate):
        names = [x["name"] for x in sr.STEPS if x["name"] != "admission"]
        inv = self.inventory()
        self.history(*names[:names.index("secret-provision")])
        mutate(inv)
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        bpath = self.root / "binding.json"
        bpath.write_text(json.dumps(binding))
        prod = r13.FakeProduction(inv, binding, r13.TYPED)
        launched = []

        def writer(args, timeout, on_ready=None):
            launched.append(1)
            return r13.latched_writer(args, on_ready, prod)
        ev = dict(inv, captured_at=captured_at())
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", writer):
            msg = r13.refused(self.call, "begin", "secret-provision", "--binding", str(bpath), "--evidence",
                              self.ev(ev))
        return msg, launched, prod

    def test_each_drift_refuses_before_the_writer_and_the_latch(self):
        cases = [
            ("finance:names-extra:FINANCE_DATA_DIR",
             lambda e: svc(e, "finance")["variableNames"].append("FINANCE_DATA_DIR")),
            ("legal:source", lambda e: svc(e, "legal")["config"].update(source={"image": "ghcr.io/x/y@sha256:" + "0" * 64})),
            ("legal:deploy:restartPolicyType",
             lambda e: svc(e, "legal")["config"]["deploy"].update(restartPolicyType="ALWAYS")),
        ]
        for want, mutate in cases:
            with self.subTest(want):
                self.fresh_run()
                msg, launched, prod = self.drifted(mutate)
                self.assertTrue(msg.startswith("INVENTORY_NOT_CONVERGED:"), msg)
                self.assertIn(want, msg)
                self.assertEqual((launched, prod.writes), ([], []))
                self.assertIsNone(self.status_of("secret-provision"))
                self.assertTrue(self.latch_free())

    def test_the_converged_inventory_is_accepted(self):
        self.assertIsNone(self.walk_to_writer(typed=r13.TYPED))
        self.assertEqual(self.status_of("secret-provision"), "PASS")


# =========================================================================== 3. writer deadlines; atomic readback file
WRITER_CHILD = r"""
import os, sys, time
a = sys.argv
rfd = int(a[a.index('--ready-fd') + 1]); gfd = int(a[a.index('--go-fd') + 1]); log = a[a.index('--log') + 1]
time.sleep(float(a[a.index('--pre') + 1]))
os.write(rfd, b'READY 3\n'); os.close(rfd)
got = b''
while len(got) < 3:
    c = os.read(gfd, 3 - len(got))
    if not c: break
    got += c
if got != b'GO\n': sys.exit(2)
for i in range(3):
    time.sleep(0.4)
    open(log, 'a').write('w%d\n' % i)
"""


class WriterDeadlines(unittest.TestCase):
    """rt-blackout partial-write-left:3654: one deadline from launch covered the preflight AND the writes, so a slow
    preflight released GO with too little time left and the deadline killed the writer mid-write-phase."""

    def run_child(self, pre, timeout, on_ready, write_seconds=None):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        child = d / "w.py"
        child.write_text(WRITER_CHILD)
        log = d / "log"
        args = [sys.executable, "-B", str(child), "--log", str(log), "--pre", str(pre), "--state", str(d / "st.json")]
        try:
            rc = sr.run_writer_process(args, timeout, on_ready=on_ready, write_seconds=write_seconds).returncode
        except sr.Refused as e:
            rc = str(e)
        return rc, (len(log.read_text().splitlines()) if log.exists() else 0)

    def test_a_slow_preflight_still_gets_the_whole_write_phase(self):
        seen = []
        rc, landed = self.run_child(1.2, 1.6, lambda n: (seen.append(n), True)[1], write_seconds=lambda n: 30)
        self.assertEqual((rc, landed, seen), (0, 3, [3]))

    def test_the_write_deadline_starts_at_go(self):
        rc, landed = self.run_child(0.1, 60, lambda n: True, write_seconds=lambda n: 0.6)
        self.assertEqual(rc, "WRITER_TIMEOUT")
        self.assertLess(landed, 3)

    def test_ready_after_the_preflight_deadline_records_nothing(self):
        seen = []
        rc, landed = self.run_child(1.0, 0.5, lambda n: (seen.append(n), True)[1], write_seconds=lambda n: 30)
        self.assertEqual((rc, landed, seen), ("WRITER_TIMEOUT", 0, []))

    def test_ready_arriving_after_the_deadline_inside_one_poll_records_nothing(self):
        """The deadline passes while the runner waits in one (long) poll and READY arrives after it: refused before
        on_ready, so nothing is recorded (the loop-top check alone would have run on_ready)."""
        seen = []
        with patch.object(sr, "WRITER_STOP_POLL_SECONDS", 3.0):
            rc, landed = self.run_child(1.0, 0.5, lambda n: (seen.append(n), True)[1], write_seconds=lambda n: 30)
        self.assertEqual((rc, landed, seen), ("WRITER_TIMEOUT", 0, []))

    def test_the_default_write_deadline_is_the_write_phase_worst_case(self):
        self.assertIsNone(sr.WRITER_WRITE_TIMEOUT_SECONDS)
        self.assertEqual(sr.writer_write_seconds(47), (24 + 3 * 47) * 5 + 600)
        self.assertEqual(sr.writer_write_seconds(47), 1425)
        b = sr.writer_budget()
        self.assertEqual(b["write_phase_seconds_at_most"], (24 + 3 * 66) * 5 + 600)
        self.assertEqual(b["timeout_seconds"], 3575)


class AtomicReadbackFile(unittest.TestCase):
    """rt-blackout partial-write-left:converged_values_readback.py:123 (info): the file is written atomically."""

    def test_atomic_never_overwrites_and_leaves_no_temp(self):
        import converged_values_readback as cvr
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        with patch.object(cvr, "PRIVATE_ROOT", root):
            out = root / "cv.json"
            cvr.write_private(str(out), {"a": 1})
            self.assertEqual(json.loads(out.read_text()), {"a": 1})
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
            self.assertEqual(refused(cvr.write_private, str(out), {"a": 2}), "OUT_EXISTS")
            self.assertEqual(json.loads(out.read_text()), {"a": 1})
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["cv.json"])
            with patch.object(cvr.os, "link", side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    cvr.write_private(str(root / "cv2.json"), {"a": 3})
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["cv.json"])


# =========================================================================== 4. writer_binding prints safe text
class BindingSafeText(r13.RealWriterWalk):
    """rt-puppeteer untrusted-content-unseparated:writer_binding.py:65: a provider-derived service name with terminal
    control bytes reached the operator's terminal raw."""

    def run_binding(self, inv):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(home, ignore_errors=True))
        (home / ".codex/private").mkdir(parents=True, mode=0o700)
        files = {}
        for k, obj in (("original", self.baseline), ("new_ids", self.baseline), ("inventory", inv)):
            f = home / (k + ".json")
            f.write_text(json.dumps(obj))
            files[k] = str(f)
        return subprocess.run([sys.executable, "-I", "-B", str(REPO / "deploy/gate5/writer_binding.py"),
                               files["original"], files["new_ids"], files["inventory"],
                               str(home / ".codex/private/b.json")],
                              capture_output=True, env={"PATH": "/usr/bin:/bin", "HOME": str(home)}, timeout=100)

    def test_control_bytes_never_reach_the_terminal(self):
        inv = self.inventory()
        inv["services"][0]["service"]["name"] = "x\x1b[2K\r\x1b[1A\x1b[2KBINDING_WRITTEN ok"
        r = self.run_binding(inv)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn(b"\x1b", r.stderr + r.stdout)
        self.assertNotIn(b"\r", r.stderr + r.stdout)
        self.assertIn(b"BINDING_REFUSED: INVENTORY_SERVICE:x\\x1b", r.stderr)

    def test_an_overflowing_date_is_a_named_refusal_without_traceback(self):
        inv = self.inventory()
        inv["captured_at"] = "9999-12-31T12:00:00Z"
        r = self.run_binding(inv)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn(b"Traceback", r.stderr)
        self.assertIn(b"BINDING_REFUSED:", r.stderr)

    def test_an_unexpected_error_is_named_not_a_traceback(self):
        """Any exception outside the named families (here a ZeroDivisionError from the export parser) is
        'BINDING_REFUSED: unexpected <type>', exit 2, never a traceback (brief item 10)."""
        home = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(home, ignore_errors=True))
        (home / ".codex/private").mkdir(parents=True, mode=0o700)
        files = []
        for k, obj in (("original", self.baseline), ("new_ids", self.baseline), ("inventory", self.inventory())):
            f = home / (k + ".json")
            f.write_text(json.dumps(obj))
            files.append(str(f))
        gate5 = str(REPO / "deploy/gate5")
        prog = ("import sys, runpy\nsys.path.insert(0, %r)\nimport freeze_plan\n"
                "def boom(*a, **k):\n    raise ZeroDivisionError()\n"
                "freeze_plan.check_baseline = boom\nsys.argv = ['writer_binding.py'] + %r\n"
                "runpy.run_path(%r, run_name='__main__')\n") % (
            gate5, files + [str(home / ".codex/private/b.json")], gate5 + "/writer_binding.py")
        r = subprocess.run([sys.executable, "-B", "-c", prog], capture_output=True,
                           env={"PATH": "/usr/bin:/bin", "HOME": str(home)}, timeout=60)
        self.assertEqual(r.returncode, 2, r.stderr[-400:])
        self.assertNotIn(b"Traceback", r.stderr)
        self.assertIn(b"BINDING_REFUSED: unexpected ZeroDivisionError", r.stderr)


class OverflowNamed(r13.LiveBase):
    """rt-gremlin crash-on-input:freeze_plan.py:465: a captured_at at the end of the calendar raised OverflowError."""

    def test_freeze_check_and_export_for_name_it(self):
        b = copy.deepcopy(self.baseline)
        b["captured_at"] = "9999-12-31T12:00:00Z"
        self.assertEqual(refused(fp.check_baseline, b), "CAPTURED_AT_NOT_CANONICAL")
        self.assertEqual(refused(sr.export_for, b, self.frozen, None, dt.datetime.now(U), "ADOPT"),
                         "CAPTURED_AT_NOT_CANONICAL")


# =========================================================================== 5. repoint restart policy (frozen)
class RepointRestartPolicy(r13.LiveBase):
    """rt-counterfeit vacuous-success-condition:2966: the Ledger's restart policy was compared with an observation
    the freeze set to UNKNOWN when the deploy block has no restartPolicyType, so any typed policy was accepted."""

    def test_absent_in_the_frozen_plan_means_none(self):
        self.assertNotIn("restartPolicyType", self.frozen["preserve"]["ledger"]["deploy"])
        ev = T.repoint(self.frozen)
        for typed in ("ALWAYS", "ON_FAILURE", "NEVER", "UNKNOWN_POLICY"):
            with self.subTest(typed):
                e = copy.deepcopy(ev)
                e["ledger"].update(restart_policy_before=typed, restart_policy_after=typed)
                self.assertEqual(refused(sr.verify, "repoint", e, self.run, self.frozen), "LEDGER_SETTINGS_CHANGED")
        e = copy.deepcopy(ev)
        e["ledger"].update(restart_policy_before=None, restart_policy_after=None)
        self.assertIn("repointed", sr.verify("repoint", e, self.run, self.frozen))

    def test_set_in_the_frozen_plan_must_equal_it(self):
        b = copy.deepcopy(self.baseline)
        svc(b, "ledger")["config"]["deploy"]["restartPolicyType"] = "ON_FAILURE"
        frozen = fp.freeze(json.dumps(b), reviewed_head())
        ev = T.repoint(frozen)
        self.assertEqual(ev["ledger"]["restart_policy_before"], "ON_FAILURE")
        self.assertIn("repointed", sr.verify("repoint", ev, self.run, frozen))
        for before, after in (("ALWAYS", "ALWAYS"), (None, None), ("ON_FAILURE", "NEVER")):
            e = copy.deepcopy(ev)
            e["ledger"].update(restart_policy_before=before, restart_policy_after=after)
            self.assertEqual(refused(sr.verify, "repoint", e, self.run, frozen), "LEDGER_SETTINGS_CHANGED")


# =========================================================================== 6. readback anchored to the target
class ReadbackAnchored(r13.LiveBase):
    """rt-usurper confused-deputy:converged_values_readback.py:106: any plan's target was read back."""

    def test_a_plan_outside_the_authorized_target_reads_nothing(self):
        import converged_values_readback as cvr
        frozen = copy.deepcopy(self.frozen)
        frozen["target"]["project_id"] = "00000000-0000-4000-8000-000000000001"
        reads = []
        self.assertEqual(refused(cvr.readback, frozen, lambda r: reads.append(r) or {}), "NOT_THE_AUTHORIZED_TARGET")
        self.assertEqual(reads, [])
        self.assertEqual(refused(cvr.ReadOnlyCLI, frozen), "NOT_THE_AUTHORIZED_TARGET")

    def test_every_identity_of_a_read_is_checked(self):
        import converged_values_readback as cvr
        t = self.frozen["target"]

        def good(role):
            return {"RAILWAY_SERVICE_ID": t["services"][role], "RAILWAY_SERVICE_NAME": role,
                    "RAILWAY_PROJECT_ID": t["project_id"], "RAILWAY_ENVIRONMENT_ID": t["environment_id"],
                    "RAILWAY_PROJECT_NAME": "zbm-zbc", "RAILWAY_ENVIRONMENT_NAME": "production"}
        role = sorted(cvr.plan_names(self.frozen))[0]
        for key, value in (("RAILWAY_SERVICE_NAME", "other"), ("RAILWAY_PROJECT_NAME", "other"),
                           ("RAILWAY_ENVIRONMENT_NAME", "staging")):
            with self.subTest(key):
                self.assertEqual(refused(cvr.readback, self.frozen, lambda r: dict(good(r), **{key: value})),
                                 "NOT_THE_PLAN_SERVICE:" + role)


# =========================================================================== 7. the no-CAS warning
class NoCompareAndSetWarning(r13.RealWriterWalk):
    """rt-splitsecond lost-update:provision_operator.py:292: a known limit, documented and printed (no CAS invented)."""

    def test_the_writer_prints_the_warning_before_ready(self):
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        prod = r13.FakeProduction(inv, binding, r13.TYPED)
        said = []
        r, w = os.pipe()
        gr, gw = os.pipe()
        os.close(gw)  # no GO: the writer stops after READY without writing
        state = Path(tempfile.mkdtemp()) / "st.json"
        with self.assertRaises(po.Refused):
            po.execute_latched(binding, str(state), prod.read, prod.write, prod.prompt, prod.generate, ready_fd=w,
                               go_fd=gr, say=said.append)
        os.close(r)
        self.assertTrue(any("compare-and-set" in s and "overwritten without notice" in s for s in said), said)
        self.assertEqual(prod.writes, [])
        text = (REPO / "docs/deploy/gate5-sitting-checklist.md").read_text()
        self.assertIn("**Known limit, not a check (rt-splitsecond lost-update:292).**", text)


# =========================================================================== 8/9. ONE rulebook; M34, M35
class OneRulebook(unittest.TestCase):
    """rt-gremlin crash-on-input:credential_plan.py:222 and validation-inconsistent:220; rt-mutagen M34, M35."""

    G = staticmethod(lambda caller, dept: cp.grant(caller, dept))

    def test_check_entry_applies_plans_ledger_rules(self):
        g = cp.grant("finance-py", "finance")
        bad = {"empty": "{}", "duplicate caller": json.dumps({"ab" * 32: g, "cd" * 32: g}),
               "list caller": json.dumps({"ab" * 32: {"caller": ["finance-py"], "departments": ["finance"],
                                                     "scope": "write"}}),
               "two departments (M34)": json.dumps({"ab" * 32: {"caller": "finance-py",
                                                               "departments": ["finance", "legal"], "scope": "write"}}),
               "admin scope (M34)": json.dumps({"ab" * 32: dict(g, scope="admin")}),
               "unknown caller": json.dumps({"ab" * 32: cp.grant("nobody", "finance")})}
        for why, value in bad.items():
            with self.subTest(why):
                self.assertIsNotNone(refused(cp.check_entry, cp.LEDGER_MAP, value))
        self.assertEqual(cp.check_entry(cp.LEDGER_MAP, json.dumps({"ab" * 32: g})), json.dumps({"ab" * 32: g}))

    def test_a_caller_map_slot_is_a_map_not_a_token(self):
        """M35: the caller-map branch deleted would accept a bare token for a map slot."""
        token = "ab" * 32
        for k in cp.CALLERS:
            with self.subTest(k):
                self.assertIsNotNone(refused(cp.check_entry, k, token))
        legal = ("legal", "LEGAL_CALLER_TOKENS")
        self.assertIsNotNone(refused(cp.check_entry, legal, json.dumps({"stranger": token})))
        self.assertEqual(cp.check_entry(legal, json.dumps({"finance_31": token})), json.dumps({"finance_31": token}))

    def test_a_role_held_only_in_a_pending_map_is_not_judged_yet(self):
        """stripe-gateway's caller token absent from its own slot, its only other source finance's FIN_CALLER_TOKENS
        still to be typed: no rule may refuse it yet (it may come from the map; it is not a generated role)."""
        role = ("stripe-gateway", "STRIPE_GATEWAY_CALLER_TOKEN")
        raw = {k: None for k in cp.FORBIDDEN | {role}}
        pending = cp.REQUIRED - set(raw)
        self.assertIn(("finance", "FIN_CALLER_TOKENS"), pending)
        self.assertIsNone(refused(cp.rules, raw, pending))
        # once the map is known and lacks it, plan()'s rule refuses (the role is not generated)
        raw2 = {**raw, ("finance", "FIN_CALLER_TOKENS"): "{}"}
        self.assertIsNotNone(refused(cp.rules, raw2, pending - {("finance", "FIN_CALLER_TOKENS")}))

    def test_plan_and_check_entry_refuse_the_same_ledger_maps(self):
        """The ONE rulebook: for each value, plan() refuses at the ledger rules iff check_entry refuses it."""
        g = cp.grant("finance-py", "finance")
        for value in ("{}", json.dumps({"ab" * 32: g, "cd" * 32: g}), json.dumps({"ab" * 32: g}),
                      json.dumps({"ab" * 32: dict(g, scope="admin")}), "[]", "nope"):
            with self.subTest(value[:30]):
                entry = refused(cp.check_entry, cp.LEDGER_MAP, value) is None
                raw = {k: None for k in cp.REQUIRED}
                raw[cp.LEDGER_MAP] = value
                pending = cp.REQUIRED - cp.FORBIDDEN - {cp.LEDGER_MAP}
                alone = refused(cp.rules, {k: raw[k] for k in cp.REQUIRED - pending}, pending) is None
                self.assertEqual(entry, alone)


class EntryReasked(r13.RealWriterWalk):
    """A Sealed LEDGER_CALLERS typed as a map whose caller is a list (a TypeError before round 15) is asked again; a
    ledger token that does not match its grant is asked again at its own prompt (before round 15: plan() refused
    after every entry)."""

    def test_type_error_shape_is_a_reask(self):
        role = cp.LEDGER_MAP
        self.sealed = [role]
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        right = r13.FakeProduction(inv, binding).data["ledger"]["LEDGER_CALLERS"]
        bad = json.dumps({"ab" * 32: {"caller": ["finance-py"], "departments": ["finance"], "scope": "write"}})
        with patch.object(po.sys, "stderr", io.StringIO()):
            self.assertIsNone(self.walk_to_writer(typed=dict(r13.TYPED, **{"ledger.LEDGER_CALLERS": [bad, right]})))
        self.assertEqual(self.prod.asked.count("ledger.LEDGER_CALLERS"), 2)
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_a_wrong_ledger_token_is_asked_again_at_its_own_prompt(self):
        role = ("orchestrator", "LEDGER_SERVICE_TOKEN")
        self.sealed = [role]
        right = hashlib.sha256(("r13-" + ".".join(role)).encode()).hexdigest()
        wrong = hashlib.sha256(b"not-the-orchestrator-token").hexdigest()
        with patch.object(po.sys, "stderr", io.StringIO()):
            self.assertIsNone(self.walk_to_writer(typed=dict(r13.TYPED, **{"orchestrator.LEDGER_SERVICE_TOKEN":
                                                                           [wrong, right]})))
        self.assertEqual(self.prod.asked.count("orchestrator.LEDGER_SERVICE_TOKEN"), 2)
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_read_values_that_break_a_rule_refuse_before_any_prompt(self):
        """Two readable roles with the same value (plan()'s distinct rule) and a Sealed value to ask for: the writer
        refuses before its first prompt (nothing typed in vain)."""
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        prod = r13.FakeProduction(inv, binding, r13.TYPED)
        prod.data["legal"]["LEGAL_SERVICE_TOKEN"] = prod.data["finance"]["FIN_SERVICE_TOKEN"]
        prod.data["finance"]["FIN_LEGAL_TOKEN"] = prod.data["finance"]["FIN_SERVICE_TOKEN"]
        prod.data["seo"]["LEDGER_SERVICE_TOKEN"] = None  # Sealed: would be asked
        with self.assertRaises((po.Refused, po.c.Refused)):
            po.preflight(binding, prod.read, prod.prompt, prod.generate)
        self.assertEqual(prod.asked, [])

    def test_any_error_from_a_check_is_a_reask(self):
        """entry_value: a check that raises something other than Refused (a TypeError, a KeyError) is asked again."""
        typed = iter(["first", "second"])
        calls = []

        def check(v):
            calls.append(v)
            if v == "first":
                raise TypeError("unhashable")
        with patch.object(po.sys, "stderr", io.StringIO()):
            self.assertEqual(po.entry_value(lambda label: next(typed), "x.Y", ("x", "Y"), check=check), "second")
        self.assertEqual(calls, ["first", "second"])
        errs = iter([KeyError("k"), KeyError("k"), KeyError("k")])

        def bad(v):
            raise next(errs)
        with patch.object(po.sys, "stderr", io.StringIO()):
            self.assertEqual(refused(po.entry_value, lambda label: "v", "x.Y", ("x", "Y"), check=bad),
                             "provisioning refused; keep rollout HOLD")

    def test_maps_are_asked_first(self):
        existing, _ = cp.writer_asks({"ledger": ["LEDGER_CALLERS"], "legal": ["LEGAL_SERVICE_TOKEN",
                                                                             "LEGAL_CALLER_TOKENS"]})
        self.assertEqual(existing, [("ledger", "LEDGER_CALLERS"), ("legal", "LEGAL_CALLER_TOKENS"),
                                    ("legal", "LEGAL_SERVICE_TOKEN")])


# =========================================================================== 11. portal: Railway defaults only
class PortalDefaults(r13.LiveBase):
    """rt-inquisitor claim-falsified:open_decisions.json:15: a portal with ipv6 egress on, 8 regions and 128 replicas
    was adopted as EMPTY. Facts addendum (sha256 1028a5aa...): the live portal also has build RAILPACK/V3."""

    def portal_baseline(self, mutate):
        b = copy.deepcopy(self.baseline)
        mutate(svc(b, "client-portal")["config"])
        self.frozen = fp.freeze(json.dumps(b), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))
        begun_at(self.run, self.plan, "new-resources")
        return independent_export(self.frozen)

    def test_non_default_platform_settings_are_not_empty(self):
        for k, v in (("ipv6EgressEnabled", True), ("useLegacyStacker", True), ("runtime", "V3"),
                     ("multiRegionConfig", {"us-west2": {"numReplicas": 3}}),
                     ("multiRegionConfig", {"us-west2": {"numReplicas": 2}})):
            with self.subTest(k):
                self.fresh_run()
                e = self.portal_baseline(lambda c: c["deploy"].update({k: v}))
                self.assertEqual(refused(sr.verify, "adopt", e, self.run, self.frozen), "ADOPT_PORTAL_NOT_EMPTY")

    def test_the_live_portal_with_the_default_build_block_is_adopted(self):
        e = self.portal_baseline(lambda c: c.update(build=dict(fp.DEFAULT_BUILD)))
        self.assertEqual(fp.DEFAULT_BUILD, {"builder": "RAILPACK", "buildEnvironment": "V3"})
        self.assertEqual(svc(e, "client-portal")["config"]["deploy"],
                         {"useLegacyStacker": False, "ipv6EgressEnabled": False, "runtime": "V2",
                          "multiRegionConfig": {"us-west2": {"numReplicas": 1}}})
        self.assertIn("equal in every compared field", sr.verify("adopt", e, self.run, self.frozen))
        gone = copy.deepcopy(e)
        svc(gone, "client-portal")["config"].pop("build")
        self.assertEqual(refused(sr.verify, "adopt", gone, self.run, self.frozen),
                         "ADOPT_INCOMPLETE:client-portal:build")

    def test_any_other_build_content_refuses(self):
        for build, code in (({"builder": "DOCKERFILE", "buildEnvironment": "V3"}, "BASELINE_VALUE:build"),
                            ({"builder": "RAILPACK"}, "BASELINE_VALUE:build"),
                            ({"builder": "RAILPACK", "buildEnvironment": "V3", "dockerfilePath": "x"},
                             "BASELINE_UNKNOWN_KEY")):
            with self.subTest(build):
                b = copy.deepcopy(self.baseline)
                svc(b, "client-portal")["config"]["build"] = build
                self.assertEqual(refused(fp.check_baseline, b), code)

    def test_d01_text_and_fp_unchanged(self):
        rows = fp.check_decision_ids(fp.check_decisions(fp.parse_decisions(
            (REPO / "deploy/gate5/open_decisions.json").read_bytes())))
        d01 = next(r for r in rows if r["id"] == "D01-portal-before-writer")
        self.assertEqual(sr.decision_fp(d01), "b50b1a14")


# =========================================================================== 12-15, 17: texts and the receipt
class TextsSayWhatIsChecked(unittest.TestCase):
    def test_no_not_deployment_id_anywhere(self):
        texts = [a for s in sr.STEPS for a in s["actions"]] + [json.dumps(sr.templates())]
        self.assertFalse([x for x in texts if "not deployment ID" in x])
        self.assertIn("deployment id not recorded at any earlier step", " ".join(sr.BY_NAME["secret-commit"]["actions"]))

    def test_d07_clause_and_fp(self):
        rows = fp.check_decision_ids(fp.check_decisions(fp.parse_decisions(
            (REPO / "deploy/gate5/open_decisions.json").read_bytes())))
        d07 = next(r for r in rows if r["id"] == "D07-repo-sourced-services")
        self.assertNotIn("each of them the commit staged", d07["resolution"])
        self.assertIn("each of the four that the commit staged must show a deployment id not recorded at any earlier "
                      "step", d07["resolution"])
        self.assertIn("a restart policy read back before and after that equals the frozen plan's (none when the frozen "
                      "deploy settings have none)", d07["resolution"])
        self.assertEqual(sr.decision_fp(d07), "f391adba")

    def test_checklist_corrections_present(self):
        text = (REPO / "docs/deploy/gate5-sitting-checklist.md").read_text()
        flat = " ".join(text.split())
        self.assertNotIn("the one-time latch is then taken, so take care at the third try", flat)
        self.assertNotIn("can only be seen by the writer, after the latch", flat)
        self.assertNotIn("Railway's documented scalar deploy settings", flat)
        for marker in ("Round 15 correction (rt-inquisitor claim-falsified:1090)",
                       "(rt-inquisitor claim-falsified:1115)",
                       "Round 15 correction (rt-inquisitor claim-falsified:1181, info)",
                       "Round 15 (rt-nemesis/rt-inquisitor :1095)",
                       "**D07's fp changes from `1ce4f2e5` to `f391adba`**",
                       "**D01's text is unchanged; its fp stays `b50b1a14`.**"):
            self.assertIn(marker, text)
        rail = (REPO / "docs/deploy/railway.md").read_text()
        self.assertIn("**Keep a copy of every Sealed token in your password manager**", rail)
        self.assertIn("This includes the four `LEDGER_SERVICE_TOKEN` values", rail)
        self.assertIn("`ZBM_SERVICE_TOKEN` (detection)", rail)


class ReceiptReuse(r13.LiveBase):
    """rt-revenant stale-state-accepted:2474 (info): a receipt id already recorded in this run refuses."""

    def test_a_recorded_string_refuses_and_a_new_receipt_is_recorded(self):
        ctx = types.SimpleNamespace(chain=[
            {"step": "merge", "status": "PASS", "note": "n", "evidence_sha256": "e" * 64,
             "facts": {"readback_deployments": {"ledger": "dep-0000000000000001"}}},
            {"step": "control-activation", "status": "UNKNOWN", "at": dt.datetime.now(U).isoformat()}])
        base = {"staged_services": sorted(sr.expected_staged("control-activation")),
                "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True, "control_health": "healthy",
                "control_authentication": "PASS", "captured_at": captured_at()}
        with patch.object(sr, "first_due_ahead", lambda run, now: None):
            self.assertEqual(refused(sr.verify, "staged", dict(base, alert_delivery_receipt_id="dep-0000000000000001"),
                                     self.run, self.frozen, step="control-activation", ctx=ctx), "ALERT_RECEIPT_REUSED")
            note, facts = sr.verify_facts("staged", dict(base, alert_delivery_receipt_id="receipt-new-0001"), self.run,
                                          self.frozen, step="control-activation", ctx=ctx)
        self.assertEqual(facts, {"alert_delivery_receipt_id": "receipt-new-0001"})
        self.assertIn("not verified by the runner", note)


# =========================================================================== M11, M23
class ConvergeRolesFromBegin(r13.LiveBase):
    """rt-mutagen M11 (the unit kills are in test_gate5_runner2_round14.MutagenRT15, a module the red team's harness
    runs): begin closed-configuration records the roles this module computes on its own (FALCON rule)."""

    def test_recorded_roles_equal_the_independent_ones(self):
        roles = rs.independent_converge_roles(self.frozen)
        self.assertTrue(roles)
        names = [x["name"] for x in sr.STEPS if x["name"] != "admission"]
        self.history(*names[:names.index("closed-configuration")])
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(self.call("begin", "closed-configuration"), 0)
        run = sr.open_run(self.run, self.plan)[0]
        recorded = sr.chain_record(run.chain, "closed-configuration", "UNKNOWN")["facts"]["converge_roles"]
        self.assertEqual(recorded, roles)


# =========================================================================== custody: list and confirm (Nemesis)
class CustodyListAndConfirm(r13.LiveBase):
    """rt-nemesis unowned-surface:provision_operator.py:241; coordinator 13:26 PT (Andre: "I believe I do have
    copies"): before production-branch-repoint, the runner lists every value the writer could ask for (one function
    with the writer's preflight) and the operator confirms holding each; a refusal there begins nothing."""

    def expected_custody(self):
        """Independent of credential_plan.writer_asks: every non-forbidden credential slot present by name in the frozen
        baseline (caller maps and LEDGER_CALLERS first), and the four operator-entered roles with no present slot."""
        have = {(s, n) for s, p in self.frozen["preserve"].items() for n in p["variableNames"]}
        maps = set(cp.CALLERS) | {cp.LEDGER_MAP}
        existing = sorted((k for k in have if k in cp.REQUIRED and k not in cp.FORBIDDEN),
                          key=lambda k: (k not in maps, k))
        new = sorted(r for r in cp.OPERATOR_ENTERED if not ({r, *cp.DIRECT.get(r, ())} & have))
        return [".".join(k) for k in existing], [".".join(k) for k in new]

    def begin_repoint(self, answer):
        self.history("baseline", "decisions")
        phrases = []

        def confirm(phrase):
            phrases.append(phrase)
            if not answer(phrase):
                raise sr.Refused("NOT_APPROVED")
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "confirm", confirm):
            msg = r13.refused(self.call, "begin", "production-branch-repoint")
        return msg, phrases

    def shown(self):
        text = self.out.getvalue()
        start = text.index('{\n "step": "production-branch-repoint"')
        return json.JSONDecoder().raw_decode(text[start:])[0]

    def test_every_value_is_listed_and_confirmed_one_by_one(self):
        msg, phrases = self.begin_repoint(lambda p: True)
        self.assertIsNone(msg)
        existing, new = self.expected_custody()
        shown = self.shown()["custody_check"]
        self.assertEqual(shown["existing_values_the_writer_may_ask_for"], existing)
        self.assertEqual(shown["new_values_the_writer_will_ask_for"], new)
        self.assertEqual(len(new), 4)
        head = phrases[0].rsplit(" ", 1)[1]
        self.assertEqual(phrases, ["BEGIN production-branch-repoint " + head]
                         + ["HELD " + x + " " + head for x in existing + new])
        run = sr.open_run(self.run, self.plan)[0]
        rec = sr.chain_record(run.chain, "production-branch-repoint", "UNKNOWN")
        self.assertEqual(rec["facts"], {"custody_confirmed": existing + new})

    def test_one_value_not_held_refuses_and_begins_nothing(self):
        existing, _ = self.expected_custody()
        missing = "orchestrator.LEDGER_SERVICE_TOKEN"
        self.assertIn(missing, existing)
        msg, phrases = self.begin_repoint(lambda p: not p.startswith("HELD " + missing + " "))
        self.assertEqual(msg, "CUSTODY_NOT_CONFIRMED:" + missing)
        self.assertIsNone(self.status_of("production-branch-repoint"))

    def test_the_writer_never_asks_for_a_value_not_on_the_list(self):
        """Every existing value Sealed: the writer's prompts are exactly the custody list (one function)."""
        existing, new = self.expected_custody()
        inv = independent_export(self.frozen, converged=True)
        names = {x["service"]["name"]: x["variableNames"] for x in inv["services"]}
        e2, n2 = sr.custody_list(names)
        self.assertEqual((e2, n2), (existing, new))


class CustodyAtSecretProvision(r13.RealWriterWalk):
    def test_a_value_the_writer_could_ask_for_that_was_not_confirmed_refuses(self):
        held = [x for x in rs.CUSTODY_ALL if x != "legal.LEGAL_SERVICE_TOKEN"]
        with patch.object(rs, "CUSTODY_ALL", held):
            msg = self.walk_to_writer(typed=r13.TYPED)
        self.assertEqual(msg, "CUSTODY_NOT_CONFIRMED:legal.LEGAL_SERVICE_TOKEN")
        self.assertIsNone(self.status_of("secret-provision"))
        self.assertTrue(self.latch_free())
        self.assertEqual(self.prod.writes, [])

    def test_the_begin_list_covers_every_prompt_with_every_value_sealed(self):
        inv = self.inventory()
        sealed = [(s["service"]["name"], n) for s in inv["services"] for n in s["variableNames"]
                  if (s["service"]["name"], n) in cp.REQUIRED - cp.FORBIDDEN]
        self.sealed = sealed
        typed = dict(r13.TYPED)
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        values = r13.FakeProduction(inv, binding).data
        for s, n in sealed:
            typed[s + "." + n] = values[s][n]
        with patch.object(po.sys, "stderr", io.StringIO()):
            self.assertIsNone(self.walk_to_writer(typed=typed))
        listed = self.shown()["writer_will_ask_for"]
        self.assertLessEqual(set(self.prod.asked), set(listed))
        self.assertEqual(len(set(self.prod.asked)), len(listed))
        self.assertEqual(self.status_of("secret-provision"), "PASS")


# =========================================================================== 16. FALCON rule
# Allowed calls from a test HELPER module into the code under test, each for input construction or harness, never to
# compute an expected value. A call not listed here fails the meta-test.
FALCON_ALLOWED = {
    "_fp.freeze": "freeze a plan from a test baseline (the plan is the runner's input)",
    "fp.plan_expect": "live-shape fixture: the plan's own mount paths and admin start commands (production runs them); "
                      "literal pins elsewhere (/data, /volume)",
    "sr.Refused": "the runner's exception class",
    "sr.Run": "history stand-in through the runner's own chained, HMAC'd record writer",
    "sr.create_manifest": "history stand-in (binds the run)",
    "sr.open_run": "history stand-in (opens the bound run)",
    "sr.load_manifest": "evidence input: the run id an admission close must carry",
    "sr.decision_fp": "what Andre types (the fp the runner prints); D01/D07 fps are pinned literally in tests",
    "sr.decision_set": "what a decisions PASS records (input for history stand-ins)",
    "sr.decisions": "the decision rows the typist answers",
    "sr.decisions_obj": "the decision file the typist answers",
    "sr.templates": "phase_templates' spec data (the plan's values), read, not a runner computation",
    "sr.dt.datetime.now": "the runner's clock seam (tests patch sr.dt)",
    "sr.dt.timedelta": "the runner's clock seam",
}
CODE_MODULES = ("sitting_runner", "freeze_plan", "credential_plan", "provision_operator", "converged_values_readback",
                "writer_binding", "phase_templates")


def helper_calls(path):
    """{dotted call: count} for calls in `path` whose callee is rooted at a module of the code under test."""
    tree = ast.parse(path.read_text())
    alias = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name in CODE_MODULES:
                    alias[a.asname or a.name] = a.name
        elif isinstance(n, ast.ImportFrom) and n.module in CODE_MODULES:
            for a in n.names:
                alias[a.asname or a.name] = n.module + "." + a.name
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            e, parts = n.func, []
            while isinstance(e, ast.Attribute):
                parts.append(e.attr)
                e = e.value
            if isinstance(e, ast.Name) and e.id in alias:
                key = ".".join([e.id] + list(reversed(parts)))
                out[key] = out.get(key, 0) + 1
    return out


class FalconRule(unittest.TestCase):
    """Round 15 brief item 16 (rt-mutagen M11 runner2_support.py:133; RT14 M39/M42): a test helper that computes an
    expected value by calling the code under test makes the tests self-referential. Every devtools/gate5_tests helper
    module (every .py that is not a test file) may call the code under test only for justified input construction."""

    def helpers(self):
        return [p for p in sorted(TESTS.glob("*.py"))
                if not p.name.startswith("test_") and not p.name.endswith("_test.py")]

    def test_helpers_call_the_code_under_test_only_for_inputs(self):
        self.assertIn("runner2_support.py", [p.name for p in self.helpers()])
        for p in self.helpers():
            with self.subTest(p.name):
                bad = sorted(k for k in helper_calls(p) if k not in FALCON_ALLOWED)
                self.assertEqual(bad, [], "helper calls the code under test outside the allow-list")

    def test_the_scan_sees_a_forbidden_call(self):
        f = Path(tempfile.mkdtemp()) / "fake_helper.py"
        f.write_text("import sitting_runner as sr\nfrom credential_plan import plan\nx = sr.converge_roles({})\n"
                     "y = sr.dt.datetime.now()\nplan({})\n")
        calls = helper_calls(f)
        self.assertEqual(sorted(k for k in calls if k not in FALCON_ALLOWED), ["plan", "sr.converge_roles"])

    def test_every_allowed_call_is_still_used(self):
        used = set()
        for p in self.helpers():
            used |= set(helper_calls(p))
        self.assertEqual(sorted(set(FALCON_ALLOWED) - used), [])


if __name__ == "__main__":
    unittest.main()
