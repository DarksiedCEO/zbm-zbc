"""Gate 5 sitting runner, round 13 (eng-gate5-runner2, Dec 22 2026): CONVERGE/ADOPT as a full comparison,
secret-provision without a dead end (names precheck before the latch; option A: the writer asks for the four
backup/alert values; D-c: detection's ledger caller preserved, never created; hidden entries asked again up to 3
times), real export shape, review items. Brief gate5-runner2-round13.md; red team #13 = runner13-ff14299-20261222T124452Z.

Claims, worded exactly. On ff142996, 41 of the 42 tests here fail or error and the positive control
(test_positive_control_real_values_pass) passes. 40 of the 41 error with freeze_plan.Refused BASELINE_UNKNOWN_KEY in
setUp or before their own check (ff142996 cannot freeze production's real export shape), so on ff142996 they do not
reach the check they are about; that each check is pinned is shown by the mutants (r13/mutants-r13-final.log), not by
ff142996. Per-test results: /home/claude/notes/gate5-runner2/r13/round13-tests-on-ff142996.log. Offline and synthetic
only (ids fresh; production's real shape from the corrected read-only pull; the writer is provision_operator.execute
itself, with fake read/write/prompt/generate transports).
"""

import copy
import datetime as dt
import hashlib
import io
import json
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
sys.path.insert(0, str(REPO / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import oracle_facts as O  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round10 as r10  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import writer_binding as wb  # noqa: E402
from runner2_support import (shown, begin_facts, begun_at, captured_at, chain_pass, closed_configuration_close, converged_values, inventory_export,  # noqa
                             live_shape_export, plan_export, reviewed_head)
from table_pins import K  # noqa: E402

U = dt.timezone.utc


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
    except (sr.Refused, fp.Refused, wb.Refused) as e:
        return str(e)
    return None


def svc(export, name):
    return next(s for s in export["services"] if s["service"]["name"] == name)


class LiveBase(r11.Admission):
    """A sitting run frozen from production's real shape (live_shape_export('sitting'))."""

    def setUp(self):
        super().setUp()
        self.baseline, _ = live_shape_export("sitting", captured=captured_at(40))
        self.frozen = fp.freeze(json.dumps(self.baseline), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))

    def adopt_ready(self):
        begun_at(self.run, self.plan, "new-resources")
        return plan_export(self.frozen)

    def fresh_run(self):
        self.run = self.root / ("run-" + uuid.uuid4().hex[:8])
        self.run.mkdir(mode=0o700)

    def converge_ready(self):
        """closed-configuration begun (its begin record about 61 s in the past, so a converged export stamped now is
        more than CAPTURE_SKEW after it)."""
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        past = dt.datetime.now(U) - dt.timedelta(seconds=61)
        real = sr.dt.datetime

        class Clock(real):
            @classmethod
            def now(cls, tz=None):
                return past
        with patch.object(sr.dt, "datetime", Clock):
            chain_pass(self.run, self.plan, *names[:names.index("closed-configuration")])
            run = sr.open_run(self.run, self.plan)[0]
            run.append("closed-configuration", "UNKNOWN", evidence_sha=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                       facts=begin_facts("closed-configuration", self.frozen, run))
        return plan_export(self.frozen, converged=True)

    def close_cc(self, converged, values=None, due=None):
        due = due or T.first_due()
        ev = closed_configuration_close(self.frozen, due, converged)
        if values is not None:
            ev["converged_values"] = values
        return sr.verify("staged", ev, self.run, self.frozen, step="closed-configuration")


# =========================================================================== 1. CONVERGE / ADOPT full comparison
class ConvergeFullComparison(LiveBase):
    """rt-gremlin validation-inconsistent:2239, rt-counterfeit fail-open-check:1991, rt-blackout partial-write-left:2052,
    rt-puppeteer, rt-revenant stale-state-accepted:1993/2609/2235; RT13 mutants M31, M32, M35, M36."""

    def test_converged_happy_path(self):
        ev = self.converge_ready()
        self.assertIn("equal in every compared field", self.close_cc(ev))

    def mutate_and_expect(self, mutate, want_prefix):
        self.fresh_run()
        ev = self.converge_ready()
        mutate(ev)
        msg = refused(self.close_cc, ev)
        self.assertIsNotNone(msg)
        self.assertTrue(msg.startswith("CONVERGE_INCOMPLETE:") and shown(want_prefix) in msg, msg)

    def test_every_field_class_refuses(self):
        cases = [
            ("finance:names-missing:FIN_STRIPE_SECRET_KEY",
             lambda e: svc(e, "finance")["variableNames"].remove("FIN_STRIPE_SECRET_KEY")),
            ("observer:names-missing:BACKUP_ALERTS_ENABLED",
             lambda e: svc(e, "observer")["variableNames"].remove("BACKUP_ALERTS_ENABLED")),
            ("compliance:names-extra:LEDGER_SERVICE_URL",
             lambda e: svc(e, "compliance")["variableNames"].append("LEDGER_SERVICE_URL")),
            ("finance:names-extra:LEFTOVER_EXTRA_NAME",
             lambda e: svc(e, "finance")["variableNames"].append("LEFTOVER_EXTRA_NAME")),
            ("finance:names-extra:FINANCE_DATA_DIR",
             lambda e: svc(e, "finance")["variableNames"].append("FINANCE_DATA_DIR")),
            ("observer:deploy:restartPolicyType",
             lambda e: svc(e, "observer")["config"]["deploy"].update(restartPolicyType="ALWAYS")),
            ("coordinator:deploy:memoryBytes",
             lambda e: svc(e, "coordinator")["config"]["deploy"].update(limitOverride={"containers": {"cpu": 1, "memoryBytes": 16000000000}})),
            ("coordinator:deploy:cpu", lambda e: svc(e, "coordinator")["config"]["deploy"].update(
                limitOverride={"containers": {"cpu": 8, "memoryBytes": 512000000}})),
            ("backup-trigger:deploy:cronSchedule",
             lambda e: svc(e, "backup-trigger")["config"]["deploy"].update(cronSchedule="0 11 * * *")),
            ("legal:deploy:requiredMountPath",
             lambda e: svc(e, "legal")["config"]["deploy"].update(requiredMountPath="/volume")),
            ("orchestrator:deploy:healthcheckPath",
             lambda e: svc(e, "orchestrator")["config"]["deploy"].update(healthcheckPath="/other")),
            ("observer:deploy:startCommand", lambda e: svc(e, "observer")["config"]["deploy"].pop("startCommand")),
            ("detection:source", lambda e: svc(e, "detection")["config"].update(
                source={"repo": "DarksiedCEO/zbm-zbc", "branch": "some-feature"})),
            ("ledger:source", lambda e: svc(e, "ledger")["config"].update(
                source={"repo": "DarksiedCEO/zbm-zbc", "branch": "main"})),
            ("seo:source", lambda e: svc(e, "seo")["config"].update(
                source={"image": "ghcr.io/example/seo@sha256:" + "e" * 64})),
            ("legal:domains", lambda e: svc(e, "legal")["domains"].update(serviceDomains=["legal.example.com"])),
            ("legal:tcp", lambda e: svc(e, "legal").update(
                tcpProxies=[{"domain": "x.proxy.rlwy.net", "proxyPort": 1234, "applicationPort": 8420}])),
            ("orchestrator:names-extra:NEW_NAME",
             lambda e: svc(e, "orchestrator")["variableNames"].append("NEW_NAME")),
        ]
        portal = [lambda e: svc(e, "client-portal")["config"].update(
                      source={"image": "ghcr.io/example/portal@sha256:" + "f" * 64}),
                  lambda e: svc(e, "client-portal")["variableNames"].append("PORT"),
                  lambda e: svc(e, "client-portal")["config"]["deploy"].update(limitOverride={"containers": {"cpu": 8}})]
        for mutate in portal:  # round 17: EMPTY (D01) is one rule on every export, checked before the comparison
            with self.subTest("portal"):
                self.fresh_run()
                ev = self.converge_ready()
                mutate(ev)
                self.assertEqual(refused(self.close_cc, ev), "CONVERGED_PORTAL_NOT_EMPTY")
        for want, mutate in cases:
            with self.subTest(want):
                self.mutate_and_expect(mutate, want)

    def test_values_must_be_the_plan_values(self):
        ev = self.converge_ready()
        due = T.first_due()
        good = converged_values(due, captured=ev["captured_at"])
        self.assertIn("equal in every compared field", self.close_cc(ev, good, due))
        bad = copy.deepcopy(good)
        bad["roles"]["finance"]["FIN_DATA_DIR"] = "/data/other"
        self.assertEqual(refused(self.close_cc, ev, bad, due), "CONVERGE_VALUE:finance:FIN_DATA_DIR")
        bad = copy.deepcopy(good)
        bad["roles"]["observer"]["BACKUP_FIRST_DUE_UTC_SECONDS"] = "1795000000"  # the Nov 22 value survived
        self.assertEqual(refused(self.close_cc, ev, bad, due), "CONVERGE_FIRST_DUE_NOT_READ_BACK")
        bad = copy.deepcopy(good)
        bad["roles"]["coordinator"]["BACKUP_RESTIC_PASSWORD"] = "x"
        self.assertEqual(refused(self.close_cc, ev, bad, due), "CONVERGE_VALUES_SCHEMA:coordinator")
        bad = copy.deepcopy(good)
        del bad["roles"]["seo"]
        self.assertEqual(refused(self.close_cc, ev, bad, due), "CONVERGE_VALUES_SCHEMA")

    def test_values_target_names_are_not_credentials(self):
        secrets = {n for _, n in K.credential_plan.REQUIRED | set(K.credential_plan.URLS)}
        self.assertFalse({n for tt in sr.converge_target().values() for n in tt["set"]} & secrets)

    def test_converged_export_must_be_after_the_commit(self):
        ev = self.converge_ready()
        run = sr.open_run(self.run, self.plan)[0]
        begun = sr.chain_record(run.chain, "closed-configuration", "UNKNOWN")
        # the same identity as the begin export: refused
        with patch.object(sr, "evidence_identity", lambda o: begun["evidence_sha256"]):
            self.assertEqual(refused(self.close_cc, ev), "CONVERGED_SAME_AS_BEGIN")
        # captured right after the begin record (inside the skew): refused
        at = dt.datetime.fromisoformat(begun["at"]) + dt.timedelta(seconds=30)
        early = __import__("runner2_support").recaptured(ev, at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        self.assertEqual(refused(self.close_cc, early), "CONVERGED_NOT_AFTER_BEGIN")
        old = __import__("runner2_support").recaptured(ev, (dt.datetime.fromisoformat(begun["at"]) - dt.timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        self.assertEqual(refused(self.close_cc, old), "CONVERGED_NOT_FRESH")

    def test_volume_id_mismatch_refuses(self):
        ev = self.converge_ready()
        v = next(x for x in ev["environment"]["volumes"] if x["mountedOn"]["serviceName"] == "observer")
        new = str(uuid.uuid4())
        o = svc(ev, "observer")
        o["config"]["volumeMounts"] = {new: {"mountPath": "/volume"}}
        o["volumes"] = [{"id": new, "mountPath": "/volume"}]
        v["id"] = new
        self.assertEqual(refused(self.close_cc, ev), "CONVERGED_NOT_PLAN_TARGET")

    def test_begin_prints_a_readable_table(self):
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        chain_pass(self.run, self.plan, *names[:names.index("closed-configuration")])
        pre = dict(self.baseline, captured_at=captured_at(20))
        for s in pre["services"]:  # the 4 repo services as the recorded repoint left them
            if s["service"]["name"] in sr.pt.REPO_SOURCED:
                s["config"]["source"] = {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"}
        self.out.truncate(0)
        self.out.seek(0)
        self.assertEqual(self.call("begin", "closed-configuration", "--evidence", self.ev(pre)), 0)
        text = self.out.getvalue()
        import re
        self.assertRegex(text, r"(?m)^service +\| field +\| current +\| target$")
        self.assertRegex(text, r"(?m)^finance +\| variable FINANCE_DATA_DIR +\| present +\| DELETE$")

    def test_stale_first_at_close(self):
        ev = self.converge_ready()
        svc(ev, "finance")["variableNames"].append("FINANCE_DATA_DIR")  # not converged
        run = sr.open_run(self.run, self.plan)[0]
        b = sr.chain_record(run.chain, "baseline", "PASS")
        later = dt.datetime.fromisoformat(b["at"]) + dt.timedelta(hours=6, minutes=10)
        real = sr.dt.datetime

        class Clock(real):
            @classmethod
            def now(cls, tz=None):
                return later
        with patch.object(sr.dt, "datetime", Clock):
            msg = refused(self.call, "close", "closed-configuration", "--result", "PASS", "--evidence",
                          self.ev(closed_configuration_close(self.frozen, T.first_due(later), ev)))
        self.assertEqual(msg, K.sitting_runner.BASELINE_STALE)


class AdoptFullComparison(LiveBase):
    """rt-gremlin malformed-input-accepted:2218, rt-revenant stale-state-accepted:1993; mutants M29, M31, M37, M38."""

    def test_adopt_happy_path(self):
        ev = self.adopt_ready()
        self.assertIn("equal in every compared field", sr.verify("adopt", ev, self.run, self.frozen))

    def test_portal_not_empty_refuses_for_every_field(self):
        cases = {"source": lambda p: p["config"].update(source={"image": "ghcr.io/x/p@sha256:" + "a" * 64}),
                 "variables": lambda p: p.update(variableNames=["PORT"]),
                 "domains": lambda p: p["domains"].update(serviceDomains=["p.up.railway.app"]),
                 "tcp": lambda p: p.update(tcpProxies=[{"domain": "a.proxy.rlwy.net", "proxyPort": 1,
                                                        "applicationPort": 2}]),
                 "deploy": lambda p: p["config"].update(deploy={"limitOverride": {"containers": {"cpu": 8}},
                                                                "startCommand": "python3 x"})}
        for name, mutate in cases.items():
            with self.subTest(name):
                self.fresh_run()
                ev = self.adopt_ready()
                mutate(svc(ev, "client-portal"))
                self.assertEqual(refused(sr.verify, "adopt", ev, self.run, self.frozen), "ADOPT_PORTAL_NOT_EMPTY")
        ev = plan_export(self.frozen)
        vid = str(uuid.uuid4())
        p = svc(ev, "client-portal")
        p["config"]["volumeMounts"] = {vid: {"mountPath": "/data"}}
        p["volumes"] = [{"id": vid, "mountPath": "/data"}]
        self.assertIsNotNone(refused(sr.verify, "adopt", ev, self.run, self.frozen))  # a mount: never adopted

    def test_pre_repoint_export_refuses(self):
        ev = self.adopt_ready()
        pre = plan_export(self.frozen, repointed=False)
        self.assertTrue(refused(sr.verify, "adopt", pre, self.run, self.frozen).startswith("ADOPT_INCOMPLETE:"))
        self.assertIn("equal in every compared field", sr.verify("adopt", ev, self.run, self.frozen))

    def test_adopt_freshness_and_volume_ids(self):
        ev = self.adopt_ready()
        run = sr.open_run(self.run, self.plan)[0]
        begun = sr.chain_record(run.chain, "new-resources", "UNKNOWN")
        old = dict(ev, captured_at=(dt.datetime.fromisoformat(begun["at"]) - dt.timedelta(minutes=5)).strftime(
            "%Y-%m-%dT%H:%M:%S.%fZ"))
        self.assertEqual(refused(sr.verify, "adopt", old, self.run, self.frozen), "ADOPT_NOT_FRESH")
        bad = copy.deepcopy(ev)
        v = next(x for x in bad["environment"]["volumes"] if x["mountedOn"]["serviceName"] == "ledger")
        new = str(uuid.uuid4())
        led = svc(bad, "ledger")
        led["config"]["volumeMounts"] = {new: {"mountPath": "/data"}}
        led["volumes"] = [{"id": new, "mountPath": "/data"}]
        v["id"] = new
        self.assertEqual(refused(sr.verify, "adopt", bad, self.run, self.frozen), "ADOPT_NOT_PLAN_TARGET")

    def test_converge_begin_freshness(self):
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        chain_pass(self.run, self.plan, *names[:names.index("closed-configuration")])
        run = sr.open_run(self.run, self.plan)[0]
        last = dt.datetime.fromisoformat(run.chain[-1]["at"])
        old = plan_export(self.frozen, captured=(last - dt.timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        self.assertEqual(refused(sr.verify, "converge", old, self.run, self.frozen), "CONVERGE_NOT_FRESH")


def swap_volume(export, owner, new):
    """Give `owner`'s volume a new id in every view of the export (consistent, so only an id comparison sees it)."""
    v = next(x for x in export["environment"]["volumes"] if x["mountedOn"]["serviceName"] == owner)
    o = svc(export, owner)
    path = v["mountedOn"]["mountPath"]
    o["config"]["volumeMounts"] = {new: {"mountPath": path}}
    o["volumes"] = [{"id": new, "mountPath": path}]
    v["id"] = new


class ConvergeTargetSettings(LiveBase):
    """Mutation-test round 13 survivors RL-M32 (converge_plan's settings diff always empty) and R13-cc-settings
    (expected_after ignores the plan's closed-configuration settings): production's live settings already equal the
    target, so a baseline whose settings differ is needed to see either."""

    def setUp(self):
        super().setUp()
        b, _ = live_shape_export("sitting", captured=captured_at(40))
        svc(b, "observer")["config"]["deploy"].update(restartPolicyType="ON_FAILURE", drainingSeconds=10)
        self.baseline = b
        self.frozen = fp.freeze(json.dumps(b), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))

    def test_expected_state_carries_the_plan_settings(self):
        exp = sr.expected_after("closed-configuration", self.frozen, {"production-branch-repoint": {}})["services"]
        self.assertEqual(exp["observer"]["deploy"]["restartPolicyType"], "NEVER")
        self.assertEqual(exp["observer"]["deploy"]["drainingSeconds"], 45)
        self.assertEqual(exp["observer"]["deploy"]["startCommand"],
                         "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py observer")
        self.assertNotIn("startCommand", exp["compliance"]["deploy"])
        self.assertNotIn("cronSchedule", exp["backup-trigger"]["deploy"])
        # ADOPT (before closed-configuration) keeps the baseline's settings
        adopt = sr.expected_after("new-resources", self.frozen, {"production-branch-repoint": {}})["services"]
        self.assertEqual(adopt["observer"]["deploy"]["restartPolicyType"], "ON_FAILURE")

    def test_unconverged_setting_refuses_the_close(self):
        ev = self.converge_ready()
        svc(ev, "observer")["config"]["deploy"].update(restartPolicyType="ON_FAILURE", drainingSeconds=10)
        self.assertEqual(refused(self.close_cc, ev),
                         "CONVERGE_INCOMPLETE:observer:deploy:drainingSeconds;observer:deploy:restartPolicyType")

    def test_begin_table_lists_the_differing_settings(self):
        names = [x["name"] for x in K.sitting_runner.STEPS]
        self.history(*names[:names.index("closed-configuration")])
        run = sr.open_run(self.run, self.plan)[0]
        got = sr.converge_begin(plan_export(self.frozen), self.frozen, run, dt.datetime.now(dt.timezone.utc))
        self.assertEqual([x for x in got[0] if x.startswith(("observer:", "legal:"))],
                         ["observer:deploy:drainingSeconds", "observer:deploy:restartPolicyType"])
        self.assertRegex(sr.converge_table(*got, self.frozen),
                         r'(?m)^observer +\| deploy\.restartPolicyType +\| "ON_FAILURE" +\| "NEVER"$')


class WriterBindingInventory(LiveBase):
    """Mutation-test round 13 survivors R13-wb-inventory (inventory read by export_model only, not check_baseline) and
    R13-wb-ids (the inventory's volume ids not compared with the baseline's)."""

    def test_inventory_values_are_checked(self):
        inv = copy.deepcopy(self.baseline)
        svc(inv, "coordinator")["config"]["deploy"]["limitOverride"] = {"containers": {"cpu": 99}}
        self.assertEqual(refused(wb.build, self.baseline, plan_export(self.frozen), inv),
                         "INVENTORY_BASELINE_VALUE:deploy")

    def test_inventory_volume_ids_must_be_the_baselines(self):
        inv = copy.deepcopy(self.baseline)
        swap_volume(inv, "ledger", str(uuid.uuid4()))
        self.assertEqual(refused(wb.build, self.baseline, plan_export(self.frozen), inv), "ID_MISMATCH")


# =========================================================================== deploy value checks (M04-M07)
class DeployValues(unittest.TestCase):
    """RT13 mutants M04 (requiredMountPath), M05 (draining/overlap bound), M06 (cpu finite), M07 (memoryBytes)."""

    def setUp(self):
        self.b, _ = live_shape_export("sitting")

    def refuses(self, mutate, code="BASELINE_VALUE:deploy"):
        b = copy.deepcopy(self.b)
        mutate(svc(b, "coordinator")["config"]["deploy"])
        self.assertEqual(refused(fp.check_baseline, b), code)

    def test_every_deploy_value_rule(self):
        self.refuses(lambda d: d.update(requiredMountPath="/srv"))
        self.refuses(lambda d: d.update(drainingSeconds=3601))
        self.refuses(lambda d: d.update(overlapSeconds=36000))
        lim = lambda **c: (lambda d: d.update(limitOverride={"containers": c}))  # noqa: E731 (round 14: real shape)
        self.refuses(lim(cpu=float("inf")))
        self.refuses(lim(cpu=0))
        self.refuses(lim(memoryBytes=0))
        self.refuses(lim(memoryBytes=2 ** 41))
        self.refuses(lambda d: d.update(limitOverride={"containers": {}}))
        self.refuses(lambda d: d.update(limitOverride={"containers": {"gpu": 1}}))
        self.refuses(lambda d: d.update(cronSchedule="every day"))
        self.refuses(lambda d: d.update(healthcheckPath="health"))

    def test_positive_control_real_values_pass(self):
        """Positive control (holds on ff142996 too): the real coordinator settings are accepted."""
        b = copy.deepcopy(self.b)
        for s in b["services"]:
            s["latestDeployment"] = None  # round 16: null, the one spelling of "no deployment" (absent refuses)
            s["domains"] = {"serviceDomains": [h.split(":")[0] for h in s["domains"]["serviceDomains"]],
                            "customDomains": []}
        self.assertTrue(fp.check_baseline(b))


# =========================================================================== 3. schema and review items
class RealShapeAndReview(LiveBase):

    def test_raw_live_export_freezes_with_latest_deployment_and_ports(self):
        b, _ = live_shape_export("sitting")
        self.assertTrue(any("latestDeployment" in s for s in b["services"]))
        self.assertTrue(any(":" in h for s in b["services"] for h in s["domains"]["serviceDomains"]))
        self.assertEqual(fp.freeze(json.dumps(b), reviewed_head())["kind"], "sitting")
        bad = copy.deepcopy(b)
        svc(bad, "legal")["latestDeployment"] = {"id": "x", "at": "y", "status": "SUCCESS"}
        self.assertEqual(refused(fp.freeze, json.dumps(bad), reviewed_head()), "BASELINE_VALUE:latestDeployment")
        bad = copy.deepcopy(b)
        svc(bad, "orchestrator")["domains"]["serviceDomains"] = ["orchestrator.up.railway.app:99999"]
        self.assertEqual(refused(fp.freeze, json.dumps(bad), reviewed_head()), "BASELINE_VALUE:domains")

    def test_null_start_command_on_an_owner_is_absent(self):
        """Round 16 (one spelling): inside the deploy block an unset key is omitted; a null refuses (it was accepted
        as absent in rounds 13-15)."""
        for svc_name, key in (("legal", "startCommand"), ("ledger", "restartPolicyType")):
            with self.subTest(key):
                b, _ = live_shape_export("sitting")
                svc(b, svc_name)["config"]["deploy"][key] = None
                self.assertTrue(refused(fp.freeze, json.dumps(b), reviewed_head()).startswith("BASELINE_VALUE:"))
        b, _ = live_shape_export("sitting")
        self.assertNotIn("startCommand", svc(b, "legal")["config"]["deploy"])
        self.assertEqual(fp.freeze(json.dumps(b), reviewed_head())["kind"], "sitting")

    def test_sitting_admin_start_command_absent_or_plan(self):
        for cmd in ("sleep 999999", "python -I -B /opt/zbm-maintenance/admin_launcher.py observer"):
            with self.subTest(cmd):
                b, _ = live_shape_export("sitting")
                svc(b, "coordinator")["config"]["deploy"]["startCommand"] = cmd
                self.assertEqual(refused(fp.freeze, json.dumps(b), reviewed_head()),
                                 "START_COMMAND_NOT_PLAN:coordinator")
        b, _ = live_shape_export("sitting")
        del svc(b, "coordinator")["config"]["deploy"]["startCommand"]
        self.assertEqual(fp.freeze(json.dumps(b), reviewed_head())["kind"], "sitting")

    def test_frozen_plan_has_no_create_operation(self):
        ops = [o for p in self.frozen["phases"] for o in p.get("operations", [])]
        self.assertFalse([o for o in ops if o["tool"] in ("create_service", "create_volume")])
        adopt = next(p for p in self.frozen["phases"] if p["name"] == "new-resources-adopt")
        self.assertEqual(adopt["operations"], [])

    def test_untouched_deploy_settings_are_pinned(self):
        self.assertEqual(self.frozen["preserve"]["orchestrator"]["deploy"],
                         {"healthcheckPath": "/health", "healthcheckTimeout": 120, "drainingSeconds": 15})
        self.begin_open("baseline")
        drift = copy.deepcopy(self.baseline)
        drift["captured_at"] = captured_at(20)
        svc(drift, "orchestrator")["config"]["deploy"]["startCommand"] = "python3 other"
        self.assertEqual(refused(self.close, "baseline", drift), "BASELINE_DEPLOY_DRIFT:orchestrator")

    def test_unhashable_mount_path_is_named(self):
        b, _ = live_shape_export("sitting")
        svc(b, "legal")["volumes"][0]["mountPath"] = ["/data"]
        self.assertEqual(refused(fp.check_baseline, b), "BASELINE_VALUE:volumes")
        b, _ = live_shape_export("sitting")
        led = svc(b, "ledger")
        vid = next(iter(led["config"]["volumeMounts"]))
        led["config"]["volumeMounts"][vid]["mountPath"] = ["/data"]
        self.assertEqual(refused(fp.check_baseline, b), "BASELINE_VALUE:volumeMounts")

    def test_writer_binding_reads_inventory_through_the_model_and_accepts_the_adopt_export(self):
        original = self.baseline
        adopt = plan_export(self.frozen)  # the new-resources evidence itself
        inventory = copy.deepcopy(original)
        self.assertEqual(len(wb.build(original, adopt, inventory)["services"]), 12)
        bad = copy.deepcopy(inventory)
        bad["environment"]["services"] = bad["environment"]["services"][:-1]
        self.assertEqual(refused(wb.build, original, adopt, bad), "INVENTORY_BASELINE_INCONSISTENT:ENVIRONMENT_SERVICES")
        swapped = copy.deepcopy(adopt)
        a = next(v for v in swapped["environment"]["volumes"] if v["mountedOn"]["serviceName"] == "coordinator")
        self.assertTrue(a)
        ids = {"services": {n: s["service"]["id"] for n, s in ((x["service"]["name"], x) for x in original["services"])
                            if n in fp.NEW},
               "volumes": {}}
        self.assertEqual(refused(wb.build, original, ids, inventory), "NEW_IDS_NOT_ADOPTED")


# =========================================================================== 2. secret-provision: no dead end
OPERATOR = ["coordinator.BACKUP_B2_APPLICATION_KEY", "coordinator.BACKUP_B2_KEY_ID", "coordinator.BACKUP_RESTIC_PASSWORD",
            "observer.BACKUP_RESEND_API_KEY"]
DETECTION = ("detection", "DETECTION_LEDGER_TOKEN")
# what production's real names give the precheck after option A (the four) and D-c (detection's ledger caller is
# preserved when present, never created): nothing
LIVE_PRECHECK = []
# operator-entered values typed at the hidden prompts (synthetic; format as token() demands)
TYPED = {"coordinator.BACKUP_RESTIC_PASSWORD (new)": "R" * 40, "coordinator.BACKUP_B2_KEY_ID (new)": "k" * 25,
         "coordinator.BACKUP_B2_APPLICATION_KEY (new)": "A" * 31, "observer.BACKUP_RESEND_API_KEY (new)": "re_" + "x" * 33}


def latched_writer(args, on_ready, prod):
    """R14-Q1: provision_operator.execute_latched itself (its real READY/GO pipe protocol) in a thread, with the fake
    transports; this thread plays the runner's side: it reads READY, calls on_ready (the runner records UNKNOWN and
    takes the latch) and answers GO. Returns the writer's exit code (0, or 2 on a refusal)."""
    import os
    import threading
    state = args[args.index("--state") + 1]
    b = json.loads(Path(args[args.index("--binding") + 1]).read_text())
    ready_r, ready_w = os.pipe()
    go_r, go_w = os.pipe()
    out = {}

    def run():
        try:
            sr.provision_operator.execute_latched(b, state, prod.read, prod.write, prod.prompt, prod.generate,
                                                  ready_fd=ready_w, go_fd=go_r)
            out["rc"] = 0
        except BaseException:  # noqa: BLE001 - the writer's refusal (or a test assertion) is an exit code here
            out["rc"] = 2
            for fd in (ready_w, go_r):
                try:
                    os.close(fd)
                except OSError:
                    pass
    t = threading.Thread(target=run)
    t.start()
    line = b""
    while not line.endswith(b"\n"):
        chunk = os.read(ready_r, 32)
        if not chunk:
            break
        line += chunk
    os.close(ready_r)
    try:
        if line.startswith(b"READY ") and on_ready is not None:
            on_ready(int(line.split()[1]))
            os.write(go_w, b"GO\n")
    finally:
        os.close(go_w)
        t.join()
    return type("R", (), {"returncode": out["rc"]})()


class FakeProduction:
    """Production's variables for the real writer: the names of an export, with synthetic values (one value per
    credential role, its direct copies equal; caller maps and LEDGER_CALLERS built from the present roles; the
    plan's non-secret values for the rest). prompt() serves `typed` and records each label."""

    def __init__(self, export, binding, typed=None):
        c = sr.credential_plan
        role_of = {}
        for role in c.ROLES:
            role_of[role] = role
            for dest in c.DIRECT.get(role, ()):
                role_of[dest] = role
        value = lambda role: hashlib.sha256(("r13-" + ".".join(role)).encode()).hexdigest()
        plain = converged_values(T.first_due())
        self.data = {}
        for s in export["services"]:
            n = s["service"]["name"]
            row = binding["services"][n]
            d = {"RAILWAY_PROJECT_ID": binding["project_id"], "RAILWAY_ENVIRONMENT_ID": binding["environment_id"],
                 "RAILWAY_PROJECT_NAME": binding["project_name"],
                 "RAILWAY_ENVIRONMENT_NAME": binding["environment_name"], "RAILWAY_SERVICE_ID": row["id"],
                 "RAILWAY_SERVICE_NAME": n}
            for v in s["variableNames"]:
                d[v] = value(role_of[(n, v)]) if (n, v) in role_of else plain.get(n, {}).get(v, "plain")
            if n == "backup-trigger" and "BACKUP_LAUNCH_ENABLED" in d:
                d["BACKUP_LAUNCH_ENABLED"] = "0"
            self.data[n] = d
        present = {(n, v) for n, d in self.data.items() for v in d}
        for mk, bindings in c.CALLERS.items():
            if mk in present:
                self.data[mk[0]][mk[1]] = json.dumps({k: value(src) for k, src in bindings.items() if src in present})
        # round 16 (REDESIGN B): the grants are the LITERAL oracle's (railway.md "## Secrets"), not c.grant()
        ledger = {hashlib.sha256(value(r).encode()).hexdigest(): dict(O.LEDGER_GRANTS[".".join(r)])
                  for r in c.LEDGER if r in present}
        self.data[c.LEDGER_MAP[0]][c.LEDGER_MAP[1]] = json.dumps(ledger)
        self.writes, self.n, self.asked, self.typed = [], 0, [], dict(typed or {})

    def read(self, s):
        return copy.deepcopy(self.data[s])

    def write(self, s, n, v):
        self.writes.append((s, n))
        self.data[s][n] = v

    def prompt(self, label):
        """typed[label] is a value, or a list of values given one per ask (the last one repeats)."""
        self.asked.append(label)
        if label not in self.typed:
            raise AssertionError("unexpected hidden prompt " + label)
        v = self.typed[label]
        if type(v) is list:
            return v.pop(0) if len(v) > 1 else v[0]
        return v

    def generate(self):
        self.n += 1
        return hashlib.sha256(("gen-%d" % self.n).encode()).hexdigest()


class RealWriterWalk(T.Base):
    """rt-nemesis unowned-surface:3202 (high), rt-nemesis/rt-counterfeit out-of-class:1864, and the round-13 decision
    (option A, coordinator after Andre's 05:39 PT "Fix all issues with the absolute best fix"): secret-provision on
    production's real names, with provision_operator.execute itself (fake transports), never a stub."""

    def setUp(self):
        super().setUp()
        self.baseline, _ = live_shape_export("sitting", captured=captured_at(40))
        self.baseline0 = copy.deepcopy(self.baseline)
        self.frozen = fp.freeze(json.dumps(self.baseline), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))

    inventory_drop = ()
    sealed = ()

    def inventory(self, add=()):
        """The converged production's names (truthful today: none of the four operator values, no detection ledger
        token), plus `add`, minus self.inventory_drop. Round 15 (brief item 2: secret-provision's inventory must
        equal the converged state): production that differs in names differed already at the baseline, so `add` and
        inventory_drop are applied to the baseline and the plan is frozen again (before any history is recorded)."""
        key = (tuple(map(tuple, add)), tuple(map(tuple, self.inventory_drop)))
        self.custody_extra = [".".join(x) for x in add]  # round 16: literal names this test adds to production
        if key != ((), ()) and getattr(self, "_names_key", ((), ())) != key:
            b = copy.deepcopy(self.baseline0)
            for s, n in add:
                svc(b, s)["variableNames"] = sorted(set(svc(b, s)["variableNames"]) | {n})
            for s, n in self.inventory_drop:
                svc(b, s)["variableNames"] = [x for x in svc(b, s)["variableNames"] if x != n]
            self.baseline = b
            self.frozen = fp.freeze(json.dumps(b), reviewed_head())
            self.plan.write_text(json.dumps(self.frozen))
            self._names_key = key
        return plan_export(self.frozen, converged=True)

    def walk_to_writer(self, add=(), typed=None):
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        inv = self.inventory(add)  # round 15: before the history (it may freeze the plan again)
        self.history(*names[:names.index("secret-provision")])
        binding = wb.build(self.baseline, plan_export(self.frozen), inv)
        bpath = self.root / "binding.json"
        bpath.write_text(json.dumps(binding))
        self.prod = FakeProduction(inv, binding, typed)
        for sv, n in self.sealed:  # a Sealed value: the name is listed, the value cannot be read
            self.prod.data[sv][n] = None

        def real_writer(args, timeout, on_ready=None):
            return latched_writer(args, on_ready, self.prod)
        ev = self.ev(inventory_export(self.frozen, binding))
        with patch.object(sr, "open_blockers", lambda n: []), patch.object(sr, "run_writer_process", real_writer):
            return refused(self.call, "begin", "secret-provision", "--binding", str(bpath), "--evidence", ev)

    def shown(self):
        text = self.out.getvalue()
        start = text.index('{\n "step": "secret-provision"')
        return json.JSONDecoder().raw_decode(text[start:])[0]

    def latch_free(self):
        run = sr.open_run(self.run, self.plan)[0]
        return sr.KEYSTORE.get_onetime(sr.onetime_id(run, "secret-provision")) is None

    def test_a_names_level_gap_refuses_at_begin_with_nothing_consumed(self):
        """A role the writer cannot fill (legal's service token, no slot anywhere): WRITER_PRECHECK before the UNKNOWN
        record and the one-time latch; the writer never runs."""
        c = sr.credential_plan
        gone = [x for x in c.slots(("legal", "LEGAL_SERVICE_TOKEN"))]
        self.inventory_drop = gone
        self.assertEqual(self.walk_to_writer(typed=TYPED), "WRITER_PRECHECK:missing:legal.LEGAL_SERVICE_TOKEN")
        self.assertIsNone(self.status_of("secret-provision"))
        self.assertTrue(self.latch_free())
        self.assertEqual((self.prod.writes, self.prod.asked), ([], []))

    def test_truthful_live_names_pass(self):
        """Today's production (Dec 22 names after CONVERGE): the precheck passes; the real writer asks for exactly the
        four (hidden, labelled NEW), creates them with their direct copies, leaves detection's ledger caller alone
        (absent, not created: D-c), and the step PASSes; no typed value is in the state file, the run directory or
        the output."""
        self.assertIsNone(self.walk_to_writer(typed=TYPED))
        self.assertNotIn(DETECTION, self.prod.writes)
        ledger = json.loads(self.prod.data["ledger"]["LEDGER_CALLERS"])
        self.assertNotIn("detection-py", [g["caller"] for g in ledger.values()])
        # Round 15: begin lists EVERY value the writer could ask for: the four new ones, marked (new), and every
        # existing credential it may be unable to read; the writer's prompts are within that list.
        listed = self.shown()["writer_will_ask_for"]
        self.assertEqual([x for x in listed if x.endswith(" (new)")], [o + " (new)" for o in OPERATOR])
        self.assertLessEqual(set(self.prod.asked), set(listed))
        self.assertEqual(sorted(self.prod.asked), sorted(TYPED))
        self.assertEqual(self.status_of("secret-provision"), "PASS")
        state = json.loads((self.run / "writer-state.json").read_text())
        self.assertEqual(state["status"], "COMPLETE_HOLD")
        written = set(state["completed_names"])
        for name in ("BACKUP_RESTIC_PASSWORD", "BACKUP_B2_KEY_ID", "BACKUP_B2_APPLICATION_KEY"):
            self.assertLessEqual({s + "." + name for s in ("coordinator",) + K.credential_plan.OWNERS}, written)
        self.assertIn("observer.BACKUP_RESEND_API_KEY", written)
        self.assertEqual(self.prod.data["observer"]["BACKUP_RESEND_API_KEY"], TYPED["observer.BACKUP_RESEND_API_KEY (new)"])
        self.assertEqual(sorted(self.prod.writes), sorted(tuple(x.split(".", 1)) for x in written))
        blobs = [f.read_bytes() for f in self.run.rglob("*") if f.is_file()] + [self.out.getvalue().encode()]
        for v in TYPED.values():
            self.assertFalse(any(v.encode() in b for b in blobs), "a typed value leaked")

    def test_orphan_detection_grant_refuses_in_the_writer(self):
        """D-c's values-level guard: a detection-py grant in LEDGER_CALLERS while detection has no token (a half-done
        Revenue Recovery onboarding) is refused by plan() in the writer, before any write (names cannot show it)."""
        inv = self.inventory()
        binding = wb.build(self.baseline, plan_export(self.frozen), inv)
        prod = FakeProduction(inv, binding, TYPED)
        led = json.loads(prod.data["ledger"]["LEDGER_CALLERS"])
        led["d" * 64] = sr.credential_plan.grant("detection-py", "rr_store")
        prod.data["ledger"]["LEDGER_CALLERS"] = json.dumps(led)
        state = self.root / "w-state.json"
        with self.assertRaises(sr.provision_operator.Refused):
            sr.provision_operator.execute(binding, str(state), prod.read, prod.write, prod.prompt, prod.generate)
        self.assertEqual(json.loads(state.read_text())["status"], "REFUSED_NO_WRITES")
        self.assertEqual(prod.writes, [])

    def test_detection_token_present_is_preserved(self):
        """detection's token present (Revenue Recovery onboarded): preserved, its grant kept, nothing written for it."""
        self.assertIsNone(self.walk_to_writer(add=[DETECTION], typed=TYPED))
        self.assertEqual(self.status_of("secret-provision"), "PASS")
        self.assertNotIn(DETECTION, self.prod.writes)
        ledger = json.loads(self.prod.data["ledger"]["LEDGER_CALLERS"])
        self.assertIn("detection-py", [g["caller"] for g in ledger.values()])

    def test_all_five_present_no_prompt(self):
        add = [DETECTION] + [tuple(x.split(".")) for x in OPERATOR]
        self.assertIsNone(self.walk_to_writer(add=add))
        self.assertEqual([x for x in self.shown()["writer_will_ask_for"] if x.endswith(" (new)")], [])  # round 15
        self.assertEqual(self.prod.asked, [])
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_owner_copy_present_is_adopted_not_asked(self):
        """An owner already holding a copy of a backup value: the writer adopts it (as plan() always did), no prompt."""
        typed = {k: v for k, v in TYPED.items() if not k.startswith("coordinator.BACKUP_RESTIC_PASSWORD")}
        self.assertIsNone(self.walk_to_writer(add=[DETECTION, ("ledger", "BACKUP_RESTIC_PASSWORD")], typed=typed))
        self.assertNotIn("coordinator.BACKUP_RESTIC_PASSWORD (new)", self.shown()["writer_will_ask_for"])
        self.assertNotIn("coordinator.BACKUP_RESTIC_PASSWORD", self.shown()["writer_will_ask_for"])
        self.assertEqual(sorted(self.prod.asked), sorted(typed))
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_wrong_format_refuses_with_no_writes(self):
        cases = {"coordinator.BACKUP_RESTIC_PASSWORD (new)": "R" * 31,
                 "observer.BACKUP_RESEND_API_KEY (new)": "re_" + "x" * 28,
                 "coordinator.BACKUP_B2_KEY_ID (new)": "has space",
                 "coordinator.BACKUP_B2_APPLICATION_KEY (new)": ""}
        for label, bad in cases.items():
            with self.subTest(label):
                __import__("runner2_support").restart(self)
                msg = self.walk_to_writer(add=[DETECTION], typed=dict(TYPED, **{label: bad}))
                # R14-Q1: three wrong entries end the writer in its preflight: nothing begun, no writer state, the
                # one-time latch free, no write; the step can be begun again.
                self.assertEqual(msg, "WRITER_PREFLIGHT_NOTHING_BEGUN:2")
                self.assertIsNone(self.status_of("secret-provision"))
                self.assertFalse((self.run / "writer-state.json").exists())
                self.assertTrue(self.latch_free())
                self.assertEqual(self.prod.writes, [])

    def test_a_mistyped_entry_is_asked_again_not_a_dead_end(self):
        """Option A without a dead end: a wrong-format entry (or two hidden entries that differ) is asked again, up to
        3 tries, before anything is written; the notice names the variable, never the value; a 3rd failure refuses."""
        import contextlib
        label = "coordinator.BACKUP_RESTIC_PASSWORD (new)"
        bad = "S" * 31
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(self.walk_to_writer(typed=dict(TYPED, **{label: [bad, TYPED[label]]})))
        self.assertEqual(self.status_of("secret-provision"), "PASS")
        self.assertEqual(self.prod.asked.count(label), 2)
        self.assertIn("coordinator.BACKUP_RESTIC_PASSWORD: the two entries differ, the format is wrong, or the value "
                      "conflicts with another known value; enter it again (try 2 of 3).", err.getvalue())
        self.assertNotIn(bad, err.getvalue() + self.out.getvalue())
        self.assertEqual(self.prod.data["coordinator"]["BACKUP_RESTIC_PASSWORD"], TYPED[label])

    def test_a_sealed_existing_value_is_asked_again_too(self):
        """The same retry for an existing Sealed value (round 13): an empty entry is asked again; the right value then
        completes the step (before, one bad entry ended the step FAIL after the latch)."""
        role = ("legal", "LEGAL_SERVICE_TOKEN")
        self.sealed = [role]
        right = hashlib.sha256(("r13-" + ".".join(role)).encode()).hexdigest()
        with patch.object(sr.provision_operator.sys, "stderr", io.StringIO()):
            self.assertIsNone(self.walk_to_writer(typed=dict(TYPED, **{"legal.LEGAL_SERVICE_TOKEN": ["", right]})))
        self.assertEqual(self.prod.asked.count("legal.LEGAL_SERVICE_TOKEN"), 2)
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_hidden_mismatch_is_asked_again(self):
        po = sr.provision_operator
        entries = iter(["a" * 40, "b" * 40, "c" * 40, "c" * 40])
        with patch.object(po.sys.stdin, "isatty", return_value=True), \
                patch.object(po.getpass, "getpass", lambda t: next(entries)), \
                patch.object(po.sys, "stderr", io.StringIO()):
            v = po.entry_value(po.hidden, "coordinator.BACKUP_RESTIC_PASSWORD" + po.NEW_ENTRY,
                               ("coordinator", "BACKUP_RESTIC_PASSWORD"))
        self.assertEqual(v, "c" * 40)

    def test_precheck_refuses_every_other_absence(self):
        """Only the four are excused: a non-generated role with no slot, a forbidden name, a trigger extra, a missing
        caller map all still refuse at begin, latch free."""
        c = sr.credential_plan
        names = {s["service"]["name"]: list(s["variableNames"]) for s in self.inventory()["services"]}
        self.assertEqual(c.names_precheck(names), LIVE_PRECHECK)
        cases = []
        n = copy.deepcopy(names)
        for s, v in c.slots(("legal", "LEGAL_SERVICE_TOKEN")):
            if v in n[s]:
                n[s].remove(v)
        cases.append((n, "missing:legal.LEGAL_SERVICE_TOKEN"))
        n = copy.deepcopy(names)
        n["observer"].append("BACKUP_RESTIC_PASSWORD")
        cases.append((n, "forbidden:observer.BACKUP_RESTIC_PASSWORD"))
        n = copy.deepcopy(names)
        n["backup-trigger"].append("BACKUP_RESEND_API_KEY")
        cases.append((n, "forbidden:backup-trigger.BACKUP_RESEND_API_KEY"))
        n = copy.deepcopy(names)
        n["ledger"].remove("LEDGER_CALLERS")
        cases.append((n, "map-missing:ledger.LEDGER_CALLERS"))
        for n, want in cases:
            with self.subTest(want):
                self.assertIn(want, c.names_precheck(n))
        self.assertEqual(c.operator_entry(names), [tuple(x.split(".")) for x in OPERATOR])

    def test_precheck_is_also_the_writers_own_refusal(self):
        """The writer refuses the same names by itself (defence in depth): REFUSED_NO_WRITES, no prompt."""
        self.inventory_drop = list(sr.credential_plan.slots(("legal", "LEGAL_SERVICE_TOKEN")))
        inv = self.inventory()
        binding = wb.build(self.baseline, plan_export(self.frozen), inv)
        prod = FakeProduction(inv, binding, TYPED)
        state = self.root / "w-state.json"
        with self.assertRaises(sr.provision_operator.Refused):
            sr.provision_operator.execute(binding, str(state), prod.read, prod.write, prod.prompt, prod.generate)
        self.assertEqual(json.loads(state.read_text())["status"], "REFUSED_NO_WRITES")
        self.assertEqual((prod.writes, prod.asked), ([], []))

    def test_hidden_prompt_text_for_a_new_value(self):
        po = sr.provision_operator
        seen = []
        with patch.object(po.sys.stdin, "isatty", return_value=True), \
                patch.object(po.getpass, "getpass", lambda t: (seen.append(t), "v" * 40)[1]):
            self.assertEqual(po.hidden("coordinator.BACKUP_RESTIC_PASSWORD" + po.NEW_ENTRY), "v" * 40)
            po.hidden("client-portal.PORTAL_EVIDENCE_KEY")
        self.assertEqual(seen[0], "coordinator.BACKUP_RESTIC_PASSWORD NEW value from the password manager (hidden): ")
        self.assertEqual(seen[2], "client-portal.PORTAL_EVIDENCE_KEY existing value (hidden): ")


class RealWriterWholeSitting(T.WholeSittingWiring):
    """Brief item 2: the whole sitting 1 on production's truthful names, with provision_operator.execute itself at
    secret-provision (fake read/write/prompt/generate transports; the four typed at the hidden prompts), walked
    through main() to SITTING1_COMPLETE: secret-commit stages exactly the written names, ledger-switch reads
    Compliance's names with the writer's."""

    def setUp(self):
        super().setUp()
        self.baseline, _ = live_shape_export("sitting", captured=captured_at(40))
        self.frozen = fp.freeze(json.dumps(self.baseline), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))
        self.inv = plan_export(self.frozen, converged=True)
        self.prod = None

    def binding_obj(self):
        return wb.build(self.baseline, plan_export(self.frozen), self.inv)

    def writer_seam(self):
        def real_writer(args, timeout, on_ready=None):
            b = json.loads(Path(args[args.index("--binding") + 1]).read_text())
            self.prod = FakeProduction(self.inv, b, TYPED)
            return latched_writer(args, on_ready, self.prod)
        return real_writer

    def written_names(self):
        return sorted(json.loads((self.run / "writer-state.json").read_text())["completed_names"])

    def test_full_run(self):
        super().test_full_run()
        self.assertEqual(sorted(self.prod.asked), sorted(TYPED))
        self.assertEqual(sorted(self.written_names()), sorted(O.REHEARSED_WRITES))  # round 18: what the rehearsal foresees
        self.assertIn("coordinator.BACKUP_RESTIC_PASSWORD", self.written_names())
        self.assertNotIn("detection.DETECTION_LEDGER_TOKEN", self.written_names())


if __name__ == "__main__":
    unittest.main()
