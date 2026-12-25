"""Gate 5 sitting runner, round 14 (eng-gate5-runner2, Dec 22 2026): ONE full comparison model on exports built
independently of the runner (runner2_support.independent_export), tighter export values, the closed-configuration
close (converged_values captured after the begin; the read-only readback helper; staged services >= the recorded
converge roles; the frozen plan's delete operations), the writer's entry rules and budget, D01. Brief
gate5-runner2-round14.md; red team #14 = runner14-d6c0b61-20261222T144204Z (rt-mutagen M42/M39 high; M37, M06, M12, M13,
M16, M17 review).

Offline and synthetic only. Claims about these tests on d6c0b618: r14/round14-tests-on-d6c0b618.log.
"""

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
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[1]
sys.path.insert(0, str(REPO / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import writer_binding as wb  # noqa: E402
import runner2_support as rs  # noqa: E402
from runner2_support import (begin_facts, begun_at, captured_at, chain_pass, closed_configuration_close,  # noqa: E402
                             converged_values, independent_export, live_shape_export, plan_values, reviewed_head)
from table_pins import K  # noqa: E402

def refused(fn, *a, **k):
    import converged_values_readback as cvr
    try:
        fn(*a, **k)
    except (sr.Refused, fp.Refused, wb.Refused, cvr.Refused) as e:
        return str(e)
    return None
svc = r13.svc
NOW = lambda: dt.datetime.now(dt.timezone.utc)  # noqa: E731


def model_of(export, kind="sitting"):
    return fp.check_baseline(export, kind)


# =========================================================================== 1. compare(): both directions, every field
class CompareBothDirections(r13.LiveBase):
    """rt-mutagen M42 (volume region dropped from compare) and M39 (branch dropped from the expected repo source), and
    every other compared field: an independently built honest export is ACCEPTED (empty diff) and a production that
    differs in that one field is REFUSED with its label. The exports come from runner2_support.independent_export, which
    never calls expected_after."""

    def expected(self, step):
        return sr.expected_after(step, self.frozen, {"production-branch-repoint": {}})

    def test_honest_adopt_and_converge_exports_are_accepted(self):
        self.assertEqual(sr.compare(model_of(independent_export(self.frozen)), self.expected("new-resources")), [])
        conv = independent_export(self.frozen, converged=True)
        self.assertEqual(sr.compare(model_of(conv), self.expected("closed-configuration")), [])
        # the honest post-repoint source is repo + branch production (M39: a dropped branch refuses the honest one)
        self.assertEqual(svc(conv, "ledger")["config"]["source"], {"repo": "DarksiedCEO/zbm-zbc", "branch": "production"})

    def test_every_service_field_refuses_when_production_differs(self):
        cases = [
            ("ledger:source", lambda e: svc(e, "ledger")["config"]["source"].update(branch="main")),
            ("detection:source", lambda e: svc(e, "detection")["config"]["source"].update(repo="other/repo")),
            ("legal:deploy:drainingSeconds", lambda e: svc(e, "legal")["config"]["deploy"].update(drainingSeconds=30)),
            ("seo:names-missing:PORT", lambda e: svc(e, "seo")["variableNames"].remove("PORT")),
            ("seo:names-extra:EXTRA_NAME", lambda e: svc(e, "seo")["variableNames"].append("EXTRA_NAME")),
            ("legal:domains", lambda e: svc(e, "legal")["domains"].update(customDomains=["legal.example.com"])),
            ("legal:tcp", lambda e: svc(e, "legal").update(
                tcpProxies=[{"domain": "x.proxy.rlwy.net", "proxyPort": 1234, "applicationPort": 8420}])),
            # Round 16: the live-shape baseline does not report service state (null): reported on one side only.
            ("orchestrator:state-reported", lambda e: svc(e, "orchestrator")["service"].update(state="REMOVED")),
            ("legal:build", lambda e: svc(e, "legal")["config"]["build"].update(builder="NIXPACKS")),
            ("ledger:build", lambda e: svc(e, "ledger")["config"].update(build={"builder": "DOCKERFILE"})),
        ]
        for want, mutate in cases:
            with self.subTest(want):
                e = independent_export(self.frozen)
                mutate(e)
                self.assertIn(want, sr.compare(model_of(e), self.expected("new-resources")))
        # Round 17: the portal's deployment refuses in the export check itself (EMPTY, D01), and in the comparison too.
        e = independent_export(self.frozen)
        m = model_of(e)
        m["services"]["client-portal"]["latestDeployment"] = {"id": str(uuid.uuid4()), "at": "2026-12-22T10:00:00Z", "status": "SUCCESS"}
        for step in ("baseline", "new-resources", "closed-configuration"):
            self.assertIn("client-portal:latestDeployment", sr.compare(m, self.expected(step)))
        svc(e, "client-portal")["latestDeployment"] = m["services"]["client-portal"]["latestDeployment"]
        self.assertEqual(refused(model_of, e), "BASELINE_PORTAL_NOT_EMPTY")

    def test_every_volume_and_environment_field_refuses(self):
        """compare() on the model directly (check_baseline already refuses a non-plan size/region/path: VOLUME_FACTS;
        compare must still report each field: M42)."""
        base = model_of(independent_export(self.frozen))
        nullable = {"name": "renamed", "state": "deleting"}
        for field, value in (("region", "us-east4"), ("sizeMB", 10000), ("mountPath", "/elsewhere"),
                             ("id", str(uuid.uuid4())), ("serviceId", str(uuid.uuid4())), *nullable.items()):
            with self.subTest(field):
                m = copy.deepcopy(base)
                m["volumes"]["compliance"][field] = value
                # Round 16: name and state are null (not reported) in the live shape: one side only = -reported
                want = "volume:compliance:" + field + ("-reported" if field in nullable else "")
                self.assertEqual(sr.compare(m, self.expected("new-resources")), [want])
        for field, value in nullable.items():  # both sides reported: a different value is a plain difference
            with self.subTest("both-" + field):
                m, e = copy.deepcopy(base), self.expected("new-resources")
                e["volumes"]["compliance"][field] = "x"
                m["volumes"]["compliance"][field] = value
                self.assertEqual(sr.compare(m, e), ["volume:compliance:" + field])
        for field, value in (("region", "us-east4"), ("buckets", [["b", "bucket"]]), ("sharedVariableNames", ["X"]),
                             ("workspaceName", "other"), ("isEphemeral", True)):
            with self.subTest(field):
                m = copy.deepcopy(base)
                m["env"][field] = value
                self.assertEqual(sr.compare(m, self.expected("new-resources")), ["environment:" + field + "-reported"])
                e = self.expected("new-resources")
                e["env"][field] = {"region": "us-west2", "buckets": [], "sharedVariableNames": [],
                                   "workspaceName": "w", "isEphemeral": False}[field]
                self.assertEqual(sr.compare(m, e), ["environment:" + field])

    def test_flow_volume_state_and_shared_variable_refuse_adopt(self):
        for mutate, want in ((lambda e: e["environment"]["volumes"][0].update(state="deleting"), "volume:"),
                             (lambda e: e["environment"].update(sharedVariableNames=["NEW_SHARED"]),
                              "environment:sharedVariableNames"),
                             (lambda e: svc(e, "ledger")["service"].update(state="REMOVED"), "ledger:state")):
            with self.subTest(want):
                self.fresh_run()
                begun_at(self.run, self.plan, "new-resources")
                e = independent_export(self.frozen)
                mutate(e)
                msg = refused(sr.verify, "adopt", e, self.run, self.frozen)
                self.assertTrue(msg.startswith("ADOPT_INCOMPLETE:") and want in msg, msg)

    def test_portal_with_a_deployment_is_not_empty(self):
        begun_at(self.run, self.plan, "new-resources")
        e = independent_export(self.frozen)
        svc(e, "client-portal")["latestDeployment"] = {"id": str(uuid.uuid4()), "at": "2026-12-22T10:00:00Z", "status": "SUCCESS"}
        self.assertEqual(refused(sr.verify, "adopt", e, self.run, self.frozen), "ADOPT_PORTAL_NOT_EMPTY")

    def test_pass_text_is_exact(self):
        begun_at(self.run, self.plan, "new-resources")
        note = sr.verify("adopt", independent_export(self.frozen), self.run, self.frozen)
        self.assertNotIn("field by field", note)
        # Round 16: generated from comparison(): what was compared and what was not, with counts and reasons.
        self.assertIn("compared: service.source (12), service.build (12), service.deploy (12)", note)
        self.assertIn("service.latestDeployment (11: changes with every deploy", note)
        self.assertIn("service.state (12: not reported by the export (null on both sides))", note)
        self.assertIn("environment.workspaceName (1: not reported by the export (null on both sides))", note)
        self.assertIn("service.latestDeployment (1)", note)  # client-portal: compared (null)


class BackupSchedules(r13.LiveBase):
    """Round 16 (REDESIGN A item 3): the connector never shows backup schedules (r14 facts file), so they are not in
    any export or the model: a mount carrying the key refuses, and no PASS note claims schedules were compared."""

    def test_a_mount_with_schedules_refuses(self):
        b = copy.deepcopy(self.baseline)
        for m in svc(b, "legal")["config"]["volumeMounts"].values():
            m["backupSchedules"] = ["DAILY"]
        self.assertEqual(refused(fp.check_baseline, b), "BASELINE_VALUE:volumeMounts")

    def test_no_note_claims_schedules_compared(self):
        begun_at(self.run, self.plan, "new-resources")
        note = sr.verify("adopt", independent_export(self.frozen), self.run, self.frozen)
        self.assertNotIn("schedules compared", note)
        self.assertNotIn("backupSchedules", note)


class BaselineAllFields(r13.LiveBase):
    def test_baseline_step_compares_every_kept_field(self):
        """Round 16: the live-shape baseline reports no shared variable names (null): an export that reports them is
        refused as reported on one side only; with both reported, a different list refuses as a difference."""
        self.begin_open("baseline")
        drift = copy.deepcopy(self.baseline)
        drift["captured_at"] = captured_at(20)
        drift["environment"]["sharedVariableNames"] = ["NEW_SHARED"]
        self.assertEqual(refused(self.close, "baseline", drift),
                         "BASELINE_DRIFT_FIELDS:environment:sharedVariableNames-reported")
        b = copy.deepcopy(self.baseline)
        b["environment"]["sharedVariableNames"] = []
        frozen = fp.freeze(json.dumps(b), reviewed_head())
        m = model_of(dict(b, environment=dict(b["environment"], sharedVariableNames=["NEW_SHARED"])))
        self.assertIn("environment:sharedVariableNames", sr.compare(m, sr.expected_after("baseline", frozen, {})))


# =========================================================================== 1b. schema: exact values
class ExportValues(unittest.TestCase):
    """rt-gremlin malformed-input-accepted:439 and :404, rt-inquisitor claim-falsified:1132, rt-mutagen M12, M13, M16,
    M17; rt-puppeteer duplicate names."""

    def setUp(self):
        self.b, _ = live_shape_export("sitting")

    def code(self, mutate):
        b = copy.deepcopy(self.b)
        mutate(b)
        return refused(fp.check_baseline, b)

    def test_latest_deployment(self):
        # Round 16: null is the one spelling of "no deployment"; {} and every other non-object value refuse, and the
        # key itself is required (absent refuses with the field named).
        for bad in (False, 0, "", [], {}):
            with self.subTest(bad=bad):
                self.assertEqual(self.code(lambda b: svc(b, "legal").update(latestDeployment=bad)),
                                 "BASELINE_VALUE:latestDeployment")
        self.assertIsNone(self.code(lambda b: svc(b, "legal").update(latestDeployment=None)))
        self.assertEqual(self.code(lambda b: svc(b, "legal").pop("latestDeployment")),
                         "BASELINE_FIELD_MISSING:service.latestDeployment")
        ok_at = svc(self.b, "legal")["latestDeployment"]["at"]
        cases = {"M16 id": {"id": "not-a-uuid", "at": ok_at, "status": "SUCCESS"},
                 "M17 at not real": {"id": str(uuid.uuid4()), "at": "2026-13-45T99:99:99Z", "status": "SUCCESS"},
                 "at too early": {"id": str(uuid.uuid4()), "at": "0001-01-01T00:00:00Z", "status": "SUCCESS"},
                 "at after capture": {"id": str(uuid.uuid4()), "at": "2099-01-01T00:00:00Z", "status": "SUCCESS"}}
        for name, ld in cases.items():
            with self.subTest(name):
                self.assertEqual(self.code(lambda b: svc(b, "legal").update(latestDeployment=ld)),
                                 "BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:legal" if name == "at after capture" else "BASELINE_VALUE:latestDeployment")

    def test_captured_at_must_be_a_real_instant(self):
        self.assertEqual(self.code(lambda b: b.update(captured_at="2026-02-30T10:00:00Z")), "CAPTURED_AT_NOT_CANONICAL")

    def test_cron(self):
        for bad in ("99 99 99 99 99", "- - - - -", "0 11 * *", "0 11 * * * *", "*/0 * * * *", "5-1 * * * *", "0 24 * * *"):
            with self.subTest(bad=bad):
                self.assertEqual(self.code(lambda b: svc(b, "backup-trigger")["config"]["deploy"].update(
                    cronSchedule=bad)), "BASELINE_VALUE:deploy")
        for good in ("0 11 * * *", "*/15 0-23 1,15 * 1-5"):
            with self.subTest(good=good):
                self.assertIsNone(self.code(lambda b: svc(b, "backup-trigger")["config"]["deploy"].update(
                    cronSchedule=good)))

    def test_one_port_spelling(self):
        for bad in ("orchestrator.up.railway.app:00080", "orchestrator.up.railway.app:0",
                    "orchestrator.up.railway.app:65536"):
            with self.subTest(bad=bad):
                self.assertEqual(self.code(lambda b: svc(b, "orchestrator")["domains"].update(serviceDomains=[bad])),
                                 "BASELINE_VALUE:domains")
        self.assertIsNone(self.code(lambda b: svc(b, "orchestrator")["domains"].update(
            serviceDomains=["orchestrator.up.railway.app:80"])))

    def test_duplicate_names_and_paths(self):
        self.assertEqual(self.code(lambda b: svc(b, "finance")["variableNames"].append("PORT")),
                         "BASELINE_VARIABLE_NAME_DUPLICATE")
        self.assertEqual(self.code(lambda b: b["environment"].update(sharedVariableNames=["A", "A"])),
                         "BASELINE_VARIABLE_NAME_DUPLICATE")
        self.assertEqual(self.code(lambda b: svc(b, "legal")["config"]["deploy"].update(healthcheckPath="/../../x")),
                         "BASELINE_VALUE:deploy")

    def test_healthcheck_timeout_range(self):
        for bad in (0, -1, 3601, float("inf")):
            with self.subTest(bad=bad):
                self.assertEqual(self.code(lambda b: svc(b, "legal")["config"]["deploy"].update(healthcheckTimeout=bad)),
                                 "BASELINE_VALUE:deploy")
        self.assertIsNone(self.code(lambda b: svc(b, "legal")["config"]["deploy"].update(healthcheckTimeout=120)))

    def test_null_is_absent_for_every_deploy_key(self):
        """Round 16 (one spelling): inside the deploy block an unset key is omitted; a null refuses for every key."""
        for k in K.freeze_plan.DEPLOY_FIELDS:
            with self.subTest(k):
                self.assertTrue(self.code(lambda b: svc(b, "legal")["config"]["deploy"].update({k: None}))
                                .startswith("BASELINE_VALUE:"))

    def test_wrong_typed_values_are_named_never_a_crash(self):
        for k, v in (("startCommand", ["a"]), ("restartPolicyType", {"a": 1}), ("requiredMountPath", ["/data"]),
                     ("sleepApplication", "yes"), ("healthcheckTimeout", True), ("preDeployCommand", ["a", "b"])):
            with self.subTest(k):
                self.assertTrue(self.code(lambda b: svc(b, "legal")["config"]["deploy"].update({k: v}))
                                .startswith("BASELINE_VALUE:"))

    def test_deploy_fields_are_the_derivation(self):
        staged = set()
        for ph in fp.phase_templates.templates()["phases"]:
            for o in ph.get("operations", []):
                if o["tool"] == "update_service":
                    staged |= set(o["arguments"])
        staged -= {"projectId", "environmentId", "serviceId", "staged"}
        staged = (staged - {"limits"}) | {"limitOverride"}  # Railway reports the plan's limits as limitOverride
        schema = json.loads((REPO / "deploy/platform_probe/input-contract/environment.schema.json").read_text())

        def find(o):
            if isinstance(o, dict):
                if isinstance(o.get("properties"), dict) and "deploy" in o["properties"]:
                    return o["properties"]["deploy"]
                for v in o.values():
                    r = find(v)
                    if r:
                        return r
            if isinstance(o, list):
                for v in o:
                    r = find(v)
                    if r:
                        return r
        obj = next(x for x in find(schema)["anyOf"] if x.get("type") == "object")
        documented = set(obj["properties"]) - set(fp.DEPLOY_EXCLUDED)
        self.assertEqual(set(fp.DEPLOY_FIELDS), staged | documented | set(K.freeze_plan.DEPLOY_OBSERVED))
        self.assertEqual(set(fp.DEPLOY_OBSERVED), {"useLegacyStacker", "runtime"})
        self.assertEqual(set(fp.DEPLOY_CHECKS), set(K.freeze_plan.DEPLOY_FIELDS))
        self.assertNotIn("registryCredentials", K.freeze_plan.DEPLOY_FIELDS)

    def test_admission_freezes_with_the_portal_as_the_plan_stages_it(self):
        """rt-nemesis unowned-surface:phase_templates.py:164 (high): the post-sitting export with client-portal's
        deploy exactly as the plan's portal update_service sets it (healthcheckTimeout 120 included) freezes."""
        post, _ = live_shape_export("admission")
        op = next(o for ph in fp.phase_templates.templates()["phases"] if ph["name"] == "portal"
                  for o in ph["operations"] if o["tool"] == "update_service")["arguments"]
        dep = {k: v for k, v in op.items() if k not in ("projectId", "environmentId", "serviceId", "staged", "limits")}
        dep["limitOverride"] = {"containers": {"cpu": op["limits"]["vCPUs"],
                                               "memoryBytes": int(round(op["limits"]["memoryGB"] * 10 ** 9))}}
        self.assertEqual(dep["healthcheckTimeout"], 120)
        p = svc(post, "client-portal")
        p["config"]["deploy"] = {**(p["config"].get("deploy") or {}), **dep}
        self.assertEqual(fp.freeze(json.dumps(post), kind="admission", sitting1=rs.own_sitting1(json.dumps(post)))["kind"], "admission")


# =========================================================================== mutagen review items
class MutagenRT14Review(r13.LiveBase):
    def test_M37_a_baseline_cron_schedule_must_be_cleared_by_converge(self):
        b, _ = live_shape_export("sitting", captured=captured_at(40))
        svc(b, "backup-trigger")["config"]["deploy"]["cronSchedule"] = "0 11 * * *"
        frozen = fp.freeze(json.dumps(b), reviewed_head())
        exp = sr.expected_after("closed-configuration", frozen, {"production-branch-repoint": {}})
        self.assertNotIn("cronSchedule", exp["services"]["backup-trigger"]["deploy"])
        honest = independent_export(frozen, converged=True)
        self.assertNotIn("cronSchedule", svc(honest, "backup-trigger")["config"]["deploy"])
        self.assertEqual(sr.compare(model_of(honest), exp), [])
        stale = copy.deepcopy(honest)
        svc(stale, "backup-trigger")["config"]["deploy"]["cronSchedule"] = "0 11 * * *"
        self.assertEqual(sr.compare(model_of(stale), exp), ["backup-trigger:deploy:cronSchedule"])

    def test_M06_a_role_held_only_by_its_direct_copies_is_not_missing(self):
        c = sr.credential_plan
        names = {s["service"]["name"]: list(s["variableNames"]) for s in independent_export(self.frozen)["services"]}
        role = ("legal", "LEGAL_SERVICE_TOKEN")
        names["legal"] = [n for n in names["legal"] if n != role[1]]
        for s, n in c.DIRECT[role]:
            if n not in names[s]:
                names[s].append(n)
        self.assertNotIn("missing:legal.LEGAL_SERVICE_TOKEN", c.names_precheck(names))


# =========================================================================== 2. closed-configuration close
class ClosedConfiguration(r13.LiveBase):
    def test_frozen_plan_deletes_the_retired_name(self):
        cc = next(p for p in self.frozen["phases"] if p["name"] == "closed-configuration")
        dels = [o["arguments"] for o in cc["operations"] if o["tool"] == "delete_variables"]
        self.assertEqual([(a["serviceId"], a["names"]) for a in dels],
                         [(self.frozen["target"]["services"]["finance"], ["FINANCE_DATA_DIR"])])
        self.assertTrue(all(a["staged"] and a["skipDeploys"] for a in dels))

    def test_begin_records_the_converge_roles_and_close_needs_them_staged(self):
        names = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
        self.history(*names[:names.index("closed-configuration")])
        self.out.truncate(0)
        self.assertEqual(self.call("begin", "closed-configuration"), 0)
        rec = sr.chain_record(sr.open_run(self.run, self.plan)[0].chain, "closed-configuration", "UNKNOWN")
        self.assertEqual(rec["facts"]["converge_roles"], ["finance"])
        self.assertEqual(set(rec["facts"]), {"converge_roles", "ids"})
        printed = self.out.getvalue()
        self.assertIn("converged_values", printed)
        self.assertIn("Every difference must be one the frozen plan's own", printed)  # round 17: the step text
        due = T.first_due()
        ev = closed_configuration_close(self.frozen, due, independent_export(self.frozen, True, __import__("runner2_support").after_record()))
        for staged, want in ((["finance"], None), (["finance", "observer"], None),
                             (["observer"], "CONVERGE_STAGED_MISSING:finance"),
                             (["finance", "ledger"], "STAGED_SERVICES_NOT_FROZEN_PHASE")):
            with self.subTest(staged=staged):
                got = refused(sr.verify, "staged", dict(ev, staged_services=staged), self.run, self.frozen,
                              step="closed-configuration")
                self.assertEqual(got, want)

    def test_converged_values_must_be_captured_after_the_begin(self):
        ev = self.converge_ready()
        run = sr.open_run(self.run, self.plan)[0]
        at = dt.datetime.fromisoformat(sr.chain_record(run.chain, "closed-configuration", "UNKNOWN")["at"])
        due = T.first_due()
        fmt = lambda t: t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")  # noqa: E731
        for when, want in ((at - dt.timedelta(seconds=5), "CONVERGED_VALUES_NOT_FRESH"),
                           (at + dt.timedelta(seconds=30), "CONVERGED_VALUES_NOT_AFTER_BEGIN")):
            with self.subTest(want):
                self.assertEqual(refused(self.close_cc, ev, converged_values(due, fmt(when)), due), want)
        old_form = plan_values(due)  # round 13's shape: no captured_at
        self.assertEqual(refused(self.close_cc, ev, old_form, due), "CONVERGE_VALUES_SCHEMA")
        self.assertIn("equal in every compared field", self.close_cc(ev, converged_values(due, ev["captured_at"]), due))


class ReadbackHelper(r13.LiveBase):
    """deploy/gate5/converged_values_readback.py: the plan's non-secret names only, a fake `railway` on PATH."""

    def setUp(self):
        super().setUp()
        import converged_values_readback as cvr
        self.cvr = cvr
        self.conv = independent_export(self.frozen, converged=True)
        t = self.frozen["target"]
        due = T.first_due()
        self.values = plan_values(due)
        self.data = {}
        for s in self.conv["services"]:
            n = s["service"]["name"]
            d = {"RAILWAY_SERVICE_ID": t["services"][n], "RAILWAY_PROJECT_ID": t["project_id"],
                 "RAILWAY_ENVIRONMENT_ID": t["environment_id"], "RAILWAY_SERVICE_NAME": n,  # round 15: names too
                 "RAILWAY_PROJECT_NAME": "zbm-zbc", "RAILWAY_ENVIRONMENT_NAME": "production"}
            d.update({v: self.values.get(n, {}).get(v, "SECRET-" + v) for v in s["variableNames"]})
            self.data[n] = d

    def test_reads_only_the_plan_names(self):
        out = self.cvr.readback(self.frozen, lambda r: copy.deepcopy(self.data[r]))
        self.assertEqual(out["roles"], {r: v for r, v in self.values.items() if v})
        self.assertNotIn("SECRET-", json.dumps(out))

    def test_refusals(self):
        d = copy.deepcopy(self.data)
        del d["finance"]["FIN_DATA_DIR"]
        self.assertEqual(refused(self.cvr.readback, self.frozen, lambda r: d[r]), "VALUE_MISSING:finance.FIN_DATA_DIR")
        d = copy.deepcopy(self.data)
        d["legal"]["RAILWAY_SERVICE_ID"] = str(uuid.uuid4())
        self.assertEqual(refused(self.cvr.readback, self.frozen, lambda r: d[r]), "NOT_THE_PLAN_SERVICE:legal")
        bad = copy.deepcopy(self.frozen)
        cc = next(p for p in bad["phases"] if p["name"] == "closed-configuration")
        next(o for o in cc["operations"] if o["tool"] == "set_variables")["arguments"]["variables"]["FIN_SERVICE_TOKEN"] = "x"
        self.assertEqual(refused(self.cvr.plan_names, bad), "CREDENTIAL_NAME_IN_PLAN")

    def test_end_to_end_with_a_fake_railway_cli(self):
        bindir = self.root / "bin"
        bindir.mkdir()
        datafile = self.root / "fake-data.json"
        datafile.write_text(json.dumps({self.frozen["target"]["services"][n]: d for n, d in self.data.items()}))
        fake = bindir / "railway"
        fake.write_text("#!" + sys.executable + "\nimport json,sys\na=sys.argv[1:]\n"
                        "if a==['--version']: print('railway 5.71.0'); raise SystemExit(0)\n"
                        "assert a[:2]==['variable','list'] and a[-1]=='--json'\n"
                        "d=json.load(open(%r))\nprint(json.dumps(d[a[a.index('--service')+1]]))\n" % str(datafile))
        fake.chmod(0o755)
        plan = self.root / "plan.json"
        env = {"PATH": str(bindir) + ":/usr/bin:/bin", "HOME": str(self.root)}
        (self.root / ".codex/private").mkdir(parents=True, mode=0o700, exist_ok=True)
        r = subprocess.run([sys.executable, "-I", "-B", str(REPO / "deploy/gate5/converged_values_readback.py"),
                            "--plan", str(plan), "--out", str(Path(str(self.root)) / ".codex/private/cv.json")],
                           capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("SECRET-", r.stdout + r.stderr)
        for v in ("/data/finance", "0"):
            self.assertNotIn(v + "\n", r.stdout)
        written = Path(self.root) / ".codex/private/cv.json"
        self.assertEqual(stat.S_IMODE(written.stat().st_mode), 0o600)
        self.assertEqual(json.loads(written.read_text())["roles"], {k: v for k, v in self.values.items() if v})
        r2 = subprocess.run([sys.executable, "-I", "-B", str(REPO / "deploy/gate5/converged_values_readback.py"),
                             "--plan", str(plan), "--out", str(self.root / "not-private.json")],
                            capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual((r2.returncode, r2.stderr.strip().splitlines()[-1]), (2, "STOP: OUT_MUST_BE_PRIVATE"))
        self.assertIn("must be written below ~/.codex/private", r2.stderr)  # round 25


# =========================================================================== 3. the writer's entries and budget
class WriterEntries(r13.RealWriterWalk):
    """rt-gremlin validation-inconsistent:provision_operator.py:197, rt-inquisitor claim-falsified:1088/1089: every
    hidden entry is fully checked at the prompt and asked again; the writer lists every prompt first."""

    def test_a_wrong_format_sealed_value_is_asked_again(self):
        role = ("legal", "LEGAL_SERVICE_TOKEN")
        self.sealed = [role]
        right = hashlib.sha256(("r13-" + ".".join(role)).encode()).hexdigest()
        with patch.object(sr.provision_operator.sys, "stderr", io.StringIO()):
            self.assertIsNone(self.walk_to_writer(typed=dict(r13.TYPED, **{"legal.LEGAL_SERVICE_TOKEN": [right[:63], right]})))
        self.assertEqual(self.prod.asked.count("legal.LEGAL_SERVICE_TOKEN"), 2)
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_a_wrong_format_sealed_value_without_a_copy_is_asked_again(self):
        """A Sealed value with no readable copy (legal LEGAL_LINK_TAG_KEY; its only copy would be on client-portal,
        which is EMPTY, D01; round 15: the portal itself holds nothing): only its own rules can be checked at the
        prompt; a wrong one is asked again (before round 14 it reached plan() and refused)."""
        role = ("legal", "LEGAL_LINK_TAG_KEY")
        self.sealed = [role]
        good = hashlib.sha256(b"r14-link-tag").hexdigest()
        with patch.object(sr.provision_operator.sys, "stderr", io.StringIO()):
            self.assertIsNone(self.walk_to_writer(add=[role], typed=dict(r13.TYPED, **{"legal.LEGAL_LINK_TAG_KEY":
                                                                           [good.upper(), good]})))
        self.assertEqual(self.prod.asked.count("legal.LEGAL_LINK_TAG_KEY"), 2)
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_a_sealed_value_must_match_its_readable_copy(self):
        role = ("legal", "LEGAL_SERVICE_TOKEN")
        self.sealed = [role]
        right = hashlib.sha256(("r13-" + ".".join(role)).encode()).hexdigest()
        wrong = hashlib.sha256(b"another").hexdigest()
        with patch.object(sr.provision_operator.sys, "stderr", io.StringIO()):
            self.assertIsNone(self.walk_to_writer(typed=dict(r13.TYPED, **{"legal.LEGAL_SERVICE_TOKEN": [wrong, right]})))
        self.assertEqual(self.prod.asked.count("legal.LEGAL_SERVICE_TOKEN"), 2)

    def test_the_same_value_pasted_twice_is_asked_again(self):
        key = "coordinator.BACKUP_B2_KEY_ID (new)"
        app = "coordinator.BACKUP_B2_APPLICATION_KEY (new)"
        typed = dict(r13.TYPED, **{key: [r13.TYPED[app], r13.TYPED[key]]})
        with patch.object(sr.provision_operator.sys, "stderr", io.StringIO()):
            self.assertIsNone(self.walk_to_writer(typed=typed))
        # B2_APPLICATION_KEY is asked first (sorted); the key id pasted with the same value is asked again
        self.assertEqual(self.prod.asked.count(key), 2)
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_check_entry_formats(self):
        c = sr.credential_plan
        for slot, bad in ((("finance", "FIN_CALLER_TOKENS"), "{not json"),
                          (("finance", "FIN_CALLER_TOKENS"), json.dumps({"x": "short"})),
                          (c.LEDGER_MAP, json.dumps({"a" * 64: {"caller": "nobody", "departments": [], "scope": "w"}})),
                          (("legal", "LEGAL_SERVICE_TOKEN"), "A" * 64),
                          (("coordinator", "BACKUP_RESTIC_PASSWORD"), "x" * 31)):
            with self.subTest(slot=slot):
                with self.assertRaises(c.Refused):
                    c.check_entry(slot, bad)

    def test_the_cli_path_lists_every_prompt_first_and_execute_is_silent(self):
        inv = self.inventory()
        binding = wb.build(self.baseline, independent_export(self.frozen), inv)
        prod = r13.FakeProduction(inv, binding, dict(r13.TYPED, **{"legal.LEGAL_SERVICE_TOKEN": hashlib.sha256(
            b"r13-legal.LEGAL_SERVICE_TOKEN").hexdigest()}))
        prod.data["legal"]["LEGAL_SERVICE_TOKEN"] = None
        said = []
        sr.provision_operator.execute(binding, str(self.root / "s1"), prod.read, prod.write, prod.prompt, prod.generate,
                                      say=said.append)
        self.assertEqual(said, ["writer_will_ask_for (complete): legal.LEGAL_SERVICE_TOKEN, "
                                + ", ".join(sorted(r13.OPERATOR, key=lambda x: tuple(x.split("."))))
                                .replace("coordinator.BACKUP_B2_APPLICATION_KEY", "coordinator.BACKUP_B2_APPLICATION_KEY (new)")
                                .replace("coordinator.BACKUP_B2_KEY_ID", "coordinator.BACKUP_B2_KEY_ID (new)")
                                .replace("coordinator.BACKUP_RESTIC_PASSWORD", "coordinator.BACKUP_RESTIC_PASSWORD (new)")
                                .replace("observer.BACKUP_RESEND_API_KEY", "observer.BACKUP_RESEND_API_KEY (new)")])
        self.assertLess(prod.asked.index("legal.LEGAL_SERVICE_TOKEN"), len(prod.asked))

    def test_begin_prints_the_budget(self):
        self.assertIsNone(self.walk_to_writer(typed=r13.TYPED))
        b = self.shown()["writer_budget"]
        self.assertEqual(b, {**sr.writer_budget(), "inventory_export_max_age_seconds_at_ready":
                             1800 + sr.writer_budget()["timeout_seconds"]})  # round 17
        self.assertEqual(b["max_cli_calls"], 1 + 3 * 12 + 3 * b["max_writes"])  # R14-Q2
        self.assertIn("confirmed held at production-branch-repoint", self.shown()["writer_will_ask_for_note"])

    def test_repeat_prompt_has_no_internal_suffix(self):
        po = sr.provision_operator
        seen = []
        with patch.object(po.sys.stdin, "isatty", return_value=True), \
                patch.object(po.getpass, "getpass", lambda t: (seen.append(t), "v" * 40)[1]):
            po.hidden("coordinator.BACKUP_RESTIC_PASSWORD" + po.NEW_ENTRY)
        self.assertEqual(seen, ["coordinator.BACKUP_RESTIC_PASSWORD NEW value from the password manager (hidden): ",
                                "coordinator.BACKUP_RESTIC_PASSWORD NEW value from the password manager repeat (hidden): "])


# =========================================================================== live Railway shape (2026-12-22 08:40 PT)
class LiveRailwayShape(r13.LiveBase):
    """The coordinator's read-only Railway check (r14/live-railway-readonly-20261222b.md, sha256 6bcef350...): every
    deploy key production reports is accepted with an exact type, pinned at freeze and compared; config.build is stripped
    from the export (checklist) and refuses if left in; the empty client-portal's platform settings are not settings."""

    def test_every_live_deploy_key_freezes_and_is_pinned(self):
        legal = self.frozen["preserve"]["legal"]["deploy"]
        for k in ("healthcheckTimeout", "useLegacyStacker", "ipv6EgressEnabled", "runtime", "multiRegionConfig"):
            self.assertIn(k, legal)
        coord = self.frozen["preserve"]["coordinator"]["deploy"]
        self.assertEqual((coord["cpu"], coord["memoryBytes"]), (1, 512000000))  # from limitOverride.containers
        self.begin_open("baseline")
        drift = copy.deepcopy(self.baseline)
        drift["captured_at"] = captured_at(20)
        svc(drift, "legal")["config"]["deploy"]["runtime"] = "V3"
        self.assertEqual(refused(self.close, "baseline", drift), "BASELINE_DEPLOY_DRIFT:legal")

    def test_build_is_stripped_and_cpu_has_one_spelling(self):
        """Round 16: build blocks are kept as reported (documented keys, typed); an unknown build key refuses."""
        b = copy.deepcopy(self.baseline)
        svc(b, "legal")["config"]["build"] = {"builder": "DOCKERFILE", "dockerfilePath": "Dockerfile"}
        self.assertTrue(fp.check_baseline(b))
        svc(b, "legal")["config"]["build"]["nixpacksPlan"] = {"phases": {}}
        self.assertEqual(refused(fp.check_baseline, b), "BASELINE_UNKNOWN_KEY")
        b = copy.deepcopy(self.baseline)
        svc(b, "coordinator")["config"]["deploy"]["cpu"] = 1  # the flat spelling is not Railway's
        self.assertEqual(refused(fp.check_baseline, b), "BASELINE_UNKNOWN_KEY")
        for bad in ({"us-west2": {"numReplicas": 0}}, {"us-west2": {}}, {}, {"US": {"numReplicas": 1}},
                    {"us-west2": {"numReplicas": 1, "x": 1}}):
            with self.subTest(bad=bad):
                b = copy.deepcopy(self.baseline)
                svc(b, "legal")["config"]["deploy"]["multiRegionConfig"] = bad
                self.assertEqual(refused(fp.check_baseline, b), "BASELINE_VALUE:deploy")
        b = copy.deepcopy(self.baseline)
        svc(b, "legal")["config"]["deploy"]["runtime"] = "v2 "
        self.assertEqual(refused(fp.check_baseline, b), "BASELINE_VALUE:deploy")

    def test_the_real_empty_portal_is_adopted(self):
        """The real client-portal carries useLegacyStacker, ipv6EgressEnabled, runtime, multiRegionConfig: ADOPT
        accepts it (before round 14's fix this was ADOPT_PORTAL_NOT_EMPTY: a dead end at new-resources)."""
        self.assertEqual(set(svc(self.baseline, "client-portal")["config"]["deploy"]), set(K.freeze_plan.PLATFORM_DEPLOY_KEYS))
        begun_at(self.run, self.plan, "new-resources")
        self.assertIn("equal in every compared field", sr.verify("adopt", independent_export(self.frozen), self.run,
                                                                 self.frozen))
        for k, v, want in (("healthcheckTimeout", 120, "ADOPT_PORTAL_NOT_EMPTY"),
                           ("runtime", "V3", "ADOPT_PORTAL_NOT_EMPTY")):  # round 15: platform keys pinned to defaults
            with self.subTest(k):
                e = independent_export(self.frozen)
                svc(e, "client-portal")["config"]["deploy"][k] = v
                self.assertEqual(refused(sr.verify, "adopt", e, self.run, self.frozen), want)


# =========================================================================== admission: six-hour rule
class AdmissionSixHours(r13.r11.Admission):
    """Andre 2026-12-22 08:36 PT ("Then yes, it is."); rt-revenant admission_stale_reads (runner #12): the admission
    step refuses at begin and close when the admission run's baseline PASS or capacity PASS is more than 6 h old."""

    def shifted(self, hours):
        real = sr.dt.datetime

        class Clock(real):
            @classmethod
            def now(cls, tz=None):
                return real.now(tz) + dt.timedelta(hours=hours)
        return patch.object(sr.dt, "datetime", Clock)

    def ready(self):
        self.bound(upto="admission")
        return sr.open_run(self.d, self.adm_plan)[0]

    def test_fresh_reads_pass(self):
        self.ready()
        self.assertEqual(self.adm(self.d, self.adm_plan, "begin", "admission"), 0)

    def test_stale_baseline_or_capacity_refuses_at_begin(self):
        run = self.ready()
        with self.shifted(6.5):
            self.assertEqual(refused(sr.six_hour_rule, run, "admission"), K.sitting_runner.ADMISSION_BASELINE_STALE)
            msg = refused(self.adm, self.d, self.adm_plan, "begin", "admission")
        self.assertEqual(msg, K.sitting_runner.ADMISSION_BASELINE_STALE)
        self.assertIsNone(sr.record(self.d, "admission"))

    def test_capacity_rule_is_its_own(self):
        run = self.ready()
        base = sr.chain_record(run.chain, "baseline", "PASS")
        cap = sr.chain_record(run.chain, "capacity", "PASS")
        real_record = sr.chain_record

        def aged(chain, name, status):
            r = real_record(chain, name, status)
            if r is cap:
                return dict(r, at=(dt.datetime.fromisoformat(r["at"]) - dt.timedelta(hours=7)).isoformat())
            return r
        with patch.object(sr, "chain_record", aged):
            self.assertEqual(refused(sr.six_hour_rule, run, "admission"), K.sitting_runner.ADMISSION_CAPACITY_STALE)
        del base

    def test_stale_at_close_after_a_slow_confirmation(self):
        self.ready()
        self.assertEqual(self.adm(self.d, self.adm_plan, "begin", "admission"), 0)
        real_confirm = sr.confirm
        shift = []

        def slow(phrase):
            if phrase.startswith("CLOSE admission"):
                shift.append(self.shifted(6.5))
                shift[0].start()
            return real_confirm(phrase)
        try:
            with patch.object(sr, "confirm", slow):
                msg = refused(self.adm, self.d, self.adm_plan, "close", "admission", "--result", "PASS",
                              "--evidence", self.ev(__import__("runner2_support").att("admission", self.d)))
        finally:
            for p in shift:
                p.stop()
        self.assertEqual(msg, K.sitting_runner.ADMISSION_BASELINE_STALE)
        self.assertEqual(sr.record(self.d, "admission")["status"], "UNKNOWN")


# =========================================================================== 4. D01
class D01(unittest.TestCase):
    def test_d01_text_and_fp(self):
        rows = fp.check_decision_ids(fp.check_decisions(fp.parse_decisions(
            (REPO / "deploy/gate5/open_decisions.json").read_bytes())))
        d01 = next(r for r in rows if r["id"] == "D01-portal-before-writer")
        self.assertEqual(d01["resolution"], "client-portal already exists; it must stay EMPTY (no source, variables, "
                                            "domain or settings), confirmed at new-resources.")
        self.assertEqual(d01["decided_by"], "Andre, 2026-11-07; updated Andre 2026-12-22")
        self.assertEqual((d01["status"], d01["blocks"]), ("RESOLVED", ["new-resources", "secret-provision"]))
        self.assertEqual(sr.decision_fp(d01), "b50b1a14")

    def test_d07_text_and_fp(self):
        """Andre 2026-12-22 08:37 PT: D07's resolution states what the runner checks (repoint_check, ledger_unchanged,
        production_readback, readback_row_id, new_deployments, secret_commit_check, routing)."""
        rows = fp.check_decision_ids(fp.check_decisions(fp.parse_decisions(
            (REPO / "deploy/gate5/open_decisions.json").read_bytes())))
        d07 = next(r for r in rows if r["id"] == "D07-repo-sourced-services")
        self.assertTrue(d07["decided_by"].endswith("; text corrected Andre 2026-12-22"))
        self.assertNotIn("not deployment ID", d07["resolution"])
        for claim in ("an id recorded earlier in the run for another service refuses",
                      "must show a deployment id not recorded at any earlier step", "at most 30 minutes old"):
            self.assertIn(claim, d07["resolution"])
        self.assertEqual(sr.CAPTURE_WINDOW, dt.timedelta(minutes=30))
        self.assertEqual(sr.decision_fp(d07), "f391adba")  # round 15: clause rewritten (was 1ce4f2e5)



# =========================================================================== round 15: RT15 Mutagen M11, M23
class MutagenRT15(unittest.TestCase):
    """Red team #15 rt-mutagen survivors in modules its harness runs (round 15 brief item 16)."""

    def test_M11_a_source_only_difference_must_be_staged(self):
        # Round 17: every role with a difference (a missing name included) must be staged; roles come from the diffs.
        self.assertEqual(sr.converge_roles(["finance:source", "seo:deploy:x", "observer:names-extra:X_DATA_DIR",
                                            "legal:names-missing:A", "seo:source"]), ["finance", "legal", "observer", "seo"])

    def test_M23_a_ready_line_over_32_bytes_refuses(self):
        r, w = os.pipe()
        gr, gw = os.pipe()
        os.write(w, b"R" * 40)
        os.close(w)
        p = subprocess.Popen(["sleep", "0.6"])
        try:
            with sr.signals_blocked():  # as inside begin: the mask is restored afterwards (no leak into other tests)
                self.assertEqual(refused(sr._wait_ready, p, 10, None, r, gw, lambda n: True), "WRITER_READY_INVALID")
        finally:
            p.wait()
            for fd in (r, gr, gw):
                os.close(fd)

    def test_M34_M35_ledger_and_caller_map_entries(self):
        """M34/M35 targeted round-14 check_entry lines that round 15 replaced by credential_plan.rules (the ONE
        rulebook); the same behaviours are pinned here."""
        import credential_plan as cp
        two = json.dumps({"a" * 64: {"caller": "finance-py", "departments": ["revenue_recovery", "compliance"],
                                     "scope": "admin"}})
        self.assertRaises(cp.Refused, cp.check_entry, cp.LEDGER_MAP, two)
        self.assertRaises(cp.Refused, cp.check_entry, ("finance", "FIN_CALLER_TOKENS"), "b" * 64)


if __name__ == "__main__":
    unittest.main()
