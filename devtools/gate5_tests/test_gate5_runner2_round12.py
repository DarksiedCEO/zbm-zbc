"""Gate 5 sitting runner, round 12 (eng-gate5-runner2, Dec 22 2026): the true fix (brief gate5-runner2-round12.md, B)
and the parts of path A that need no main-test change. Red team #12: runner12-cf1fe13-20261222T081516Z.

Claims, worded exactly: the tests in this file fail or error on cf1fe132, EXCEPT the tests whose names start with
`test_positive_control_` (they pass there too) AND EXCEPT the class MutagenRT12: its tests pin behaviour cf1fe132 already
had; their claim is only that each fails with its named rt-mutagen #12 mutant applied to the head, EXCEPT
test_M26_one_new_volume_id_differs (round 13 correction, rt-mutagen #13: M26 is equivalent under path A, the sitting-1
volume clause refuses first; the test pins the refusal, not the mutant). Per-test results:
/home/claude/notes/gate5-runner2/r12/round12-tests-on-cf1fe132.log and mutants-r12.log.
Offline and synthetic only (fixtures in the real shape of production, ids fresh; see runner2_support.live_shape_export).
"""

import copy
import datetime as dt
import json
import shlex
import shutil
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
import phase_templates as pt  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round10 as r10  # noqa: E402
import test_gate5_runner2_round11 as r11  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import runner2_support as rs  # noqa: E402
from runner2_support import att, captured_at, chain_pass, live_shape_export, reviewed_head  # noqa: E402
from table_pins import K  # noqa: E402

U = dt.timezone.utc


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
    except (sr.Refused, fp.Refused) as e:
        return str(e)
    return None


# =========================================================================== B1. one export model
class OneExportModel(r11.Admission):
    """rt-gremlin validation-inconsistent:freeze_plan.py:313: environment.services and the per-service mounts were
    never compared with services[] and environment.volumes."""

    def variants(self):
        out = []
        b = copy.deepcopy(self.baseline)
        b["environment"]["services"] = [{"id": s["service"]["id"], "name": s["service"]["name"]}
                                        for s in b["services"]] + [{"id": str(uuid.uuid4()), "name": "rogue-service"}]
        out.append(("13th service in environment.services", b, "BASELINE_INCONSISTENT:ENVIRONMENT_SERVICES"))
        b = copy.deepcopy(self.baseline)
        b["environment"]["services"] = [{"id": str(uuid.uuid4()) if s["service"]["name"] == "detection"
                                         else s["service"]["id"], "name": s["service"]["name"]} for s in b["services"]]
        out.append(("other detection id in environment.services", b, "BASELINE_INCONSISTENT:ENVIRONMENT_SERVICES"))
        b = copy.deepcopy(self.baseline)
        led = next(s for s in b["services"] if s["service"]["name"] == "ledger")
        ghost = str(uuid.uuid4())
        led["config"]["volumeMounts"] = {ghost: {"mountPath": "/data"}}
        led["volumes"] = [{"id": ghost, "mountPath": "/data"}]
        out.append(("ledger mounts a volume environment.volumes does not have", b,
                    "BASELINE_INCONSISTENT:VOLUME_MOUNTS:ledger"))
        b = copy.deepcopy(self.baseline)
        led = next(s for s in b["services"] if s["service"]["name"] == "ledger")
        led["volumes"] = []
        out.append(("ledger's volumes list disagrees with its volumeMounts", b,
                    "BASELINE_INCONSISTENT:VOLUME_MOUNTS:ledger"))
        return out

    def test_freeze_refuses_a_self_contradicting_export(self):
        for name, b, code in self.variants():
            with self.subTest(name):
                self.assertEqual(refused(fp.freeze, json.dumps(b), "ab" * 20), code)

    def test_runner_baseline_close_refuses_it(self):
        self.begin_open("baseline")
        for name, b, code in self.variants():
            with self.subTest(name):
                ev = dict(b, captured_at=r10.now_canonical())
                self.assertEqual(refused(self.close, "baseline", ev), code)
        self.assertEqual(self.status_of("baseline"), "UNKNOWN")

    def test_empty_or_missing_environment_services_refuses(self):
        """R12-Q3 (Andre approved 2026-12-22 04:32 PT): the list is required and must equal services[]."""
        b = copy.deepcopy(self.baseline)
        b["environment"]["services"] = []
        self.assertEqual(refused(fp.freeze, json.dumps(b), "ab" * 20), "BASELINE_INCONSISTENT:ENVIRONMENT_SERVICES")
        del b["environment"]["services"]  # round 16: the missing field is named
        self.assertEqual(refused(fp.freeze, json.dumps(b), "ab" * 20), "BASELINE_FIELD_MISSING:environment.services")

    def test_positive_control_consistent_environment_services_is_accepted(self):
        """Positive control (holds on cf1fe132 too): a non-empty environment.services that agrees is fine."""
        b = copy.deepcopy(self.baseline)
        b["environment"]["services"] = [{"id": s["service"]["id"], "name": s["service"]["name"]}
                                        for s in b["services"]]
        self.assertEqual(fp.freeze(json.dumps(b), "ab" * 20)["kind"], "sitting")


# =========================================================================== B2/B3. plan-derived expectations, real shape
class PlanDerivedAndRealShape(r11.Admission):
    """rt-nemesis business-logic-abuse:freeze_plan.py:324: no honest export of production after sitting 1 could be
    frozen into an admission plan (/volume mounts, /opt/venv admin start commands)."""

    def test_expectations_come_from_the_topology_plan(self):
        topo = json.loads((REPO / "deploy/gate5/topology_plan.json").read_text())
        e = fp.plan_expect(topo)
        self.assertEqual(e["mount"], {r: row["contract"]["mount"] for r, row in topo["roles"].items()
                                      if row["contract"]["mount"]})
        self.assertEqual((e["mount"]["coordinator"], e["mount"]["observer"], e["mount"]["legal"]),
                         ("/volume", "/volume", "/data"))
        self.assertEqual(e["start_command"]["observer"],
                         "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py observer")
        closed = next(p for p in pt.templates()["phases"] if p["name"] == "closed-configuration")
        staged = {o["arguments"]["serviceId"]: o["arguments"]["startCommand"] for o in closed["operations"]
                  if o["tool"] == "update_service" and "startCommand" in o["arguments"]}
        self.assertEqual(staged, {"<service-id:%s>" % r: c for r, c in e["start_command"].items()})

    def test_live_shape_admission_export_freezes_unedited(self):
        export, ids = live_shape_export("admission")
        plan = fp.freeze(json.dumps(export), kind="admission", sitting1=rs.own_sitting1(json.dumps(export)))
        self.assertEqual(plan["target"]["volumes"], ids["volumes"])
        self.assertEqual(plan["target"]["services"], ids["services"])

    def test_admission_admin_start_command_must_be_the_plan(self):
        export, _ = live_shape_export("admission")
        obs = next(s for s in export["services"] if s["service"]["name"] == "observer")
        obs["config"]["deploy"]["startCommand"] = "python3 observer"
        self.assertEqual(refused(fp.freeze, json.dumps(export), kind="admission"), "START_COMMAND_NOT_PLAN:observer")
        del obs["config"]["deploy"]["startCommand"]
        self.assertEqual(refused(fp.freeze, json.dumps(export), kind="admission"), "START_COMMAND_NOT_PLAN:observer")
        export, _ = live_shape_export("admission")
        legal = next(s for s in export["services"] if s["service"]["name"] == "legal")
        legal["config"]["deploy"]["startCommand"] = fp.plan_expect()["start_command"]["observer"]
        self.assertEqual(refused(fp.freeze, json.dumps(export), kind="admission"), "START_COMMAND_NOT_PLAN:legal")

    def test_admission_mount_path_must_be_the_plan(self):
        export, ids = live_shape_export("admission")
        for v in export["environment"]["volumes"]:
            if v["mountedOn"]["serviceName"] == "coordinator":
                v["mountedOn"]["mountPath"] = "/data"
        coord = next(s for s in export["services"] if s["service"]["name"] == "coordinator")
        coord["config"]["volumeMounts"] = {ids["volumes"]["coordinator"]: {"mountPath": "/data"}}
        coord["volumes"] = [{"id": ids["volumes"]["coordinator"], "mountPath": "/data"}]
        self.assertEqual(refused(fp.freeze, json.dumps(export), kind="admission"), "VOLUME_FACTS:coordinator")

    def test_templates_stage_fin_data_dir_not_the_inert_finance_data_dir(self):
        closed = next(p for p in pt.templates()["phases"] if p["name"] == "closed-configuration")
        fin = [o["arguments"]["variables"] for o in closed["operations"]
               if o["tool"] == "set_variables" and o["arguments"]["serviceId"] == "<service-id:finance>"]
        self.assertEqual(len(fin), 1)
        self.assertEqual(fin[0].get("FIN_DATA_DIR"), "/data/finance")
        self.assertNotIn("FINANCE_DATA_DIR", fin[0])


# =========================================================================== A + B3. the walk-through on the real shape
class WalkThroughLiveShape(T.WholeSittingWiring):
    """Round 12 (path A; R12-Q1/Q2 approved): sitting 1 frozen from production as it really is (the live-shape export:
    12 services, 7 volumes, the 4 repo services on main, compliance with no command, coordinator/observer at /volume),
    walked through main() to SITTING1_COMPLETE (new-resources ADOPTS, closed-configuration CONVERGES); then the
    admission plan frozen from the post-sitting export WITHOUT editing it, and an admission run through main()."""

    def setUp(self):
        super().setUp()
        self.baseline, _ = live_shape_export("sitting", captured=captured_at(40))
        self.frozen = fp.freeze(json.dumps(self.baseline), reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))

    def test_full_run(self):
        self.assertEqual(self.frozen["remaining_slots"], ["<Railway-returned-portal-domain>",
                                                          "<approved-first-due-unix-seconds>",
                                                          "<approved-public-portal-digest>"])
        super().test_full_run()  # sitting 1: every step PASS, SITTING1_COMPLETE
        facts = dict(sr.chain_facts(sr.open_run(self.run, self.plan)[0].chain, "new-resources"))
        self.assertEqual(set(facts.pop("ids")), {"deployment"})  # round 19
        t = self.frozen["target"]
        self.assertEqual(facts, {"services": {n: t["services"][n] for n in K.freeze_plan.NEW},
                                 "volumes": {n: t["volumes"][n] for n in K.freeze_plan.NEW_VOLUMES}})
        # production after sitting 1, exported: same ids, same shape; frozen as it comes
        post = rs.end_export(self.frozen, self.run)  # round 19: what the plan leaves, by the oracle's literals
        raw = json.dumps(post)
        adm_plan = self.root / "admission-plan.json"
        adm_plan.write_text(json.dumps(fp.freeze(raw, kind="admission", sitting1=rs.sitting1_of(self.run))))
        d = self.root / "adm"
        d.mkdir(mode=0o700)
        self.assertEqual(self.call("init", "--sitting1", str(self.run), run=d, plan=adm_plan), 0)
        cap = {"measured_at": r10.now_canonical(),
               "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}}
        with patch.object(sr, "open_blockers", lambda n: []):  # D14/D16 resolved by then (simulated)
            self.assertEqual(self.call("begin", "baseline", run=d, plan=adm_plan), 0)
            self.assertEqual(self.call("close", "baseline", "--result", "PASS", "--evidence",
                                       self.ev(dict(post, captured_at=captured_at())), run=d, plan=adm_plan), 0)
            self.assertEqual(self.call("begin", "decisions", run=d, plan=adm_plan), 0)
            self.assertEqual(self.call("begin", "capacity", run=d, plan=adm_plan), 0)
            cap["measured_at"] = r10.now_canonical()
            self.assertEqual(self.call("close", "capacity", "--result", "PASS", "--evidence", self.ev(cap), run=d,
                                       plan=adm_plan), 0)
            self.assertEqual(self.call("begin", "admission", run=d, plan=adm_plan), 0)
            self.assertEqual(self.call("close", "admission", "--result", "PASS", "--evidence",
                                       self.ev(att("admission", d)), run=d, plan=adm_plan), 0)
        self.assertEqual(sr.status(d)["run"], "ADMISSION_RUN_COMPLETE")

    def test_live_production_now_freezes_as_a_sitting_plan(self):
        export, ids = live_shape_export("sitting")
        plan = fp.freeze(json.dumps(export), reviewed_head())
        self.assertEqual(plan["target"], {"project_id": export["environment"]["project"]["id"],
                                          "environment_id": export["environment"]["environment"]["id"], **ids})

    def test_converge_plan_on_live_production(self):
        """The diff CONVERGE prints for the live shape: finance's inert FINANCE_DATA_DIR is deleted, FIN_DATA_DIR is
        staged; every closed-configuration role gets every target variable again; the admin start commands already
        match; compliance needs no start command."""
        export, _ = live_shape_export("sitting")
        model = fp.check_baseline(export, "sitting")
        frozen = fp.freeze(json.dumps(export), reviewed_head())
        effects = sr.phase_effects(frozen, "closed-configuration")
        self.assertEqual([x for x in effects if ":names-extra:" in x], ["finance:names-extra:FINANCE_DATA_DIR"])
        self.assertEqual(effects["finance:names-missing:FIN_DATA_DIR"], "set_variables")
        self.assertNotIn("compliance:deploy:startCommand", effects)
        self.assertEqual({x.split(":")[0] for x in effects}, {"legal", "compliance", "finance", "seo", "coordinator",
                                                              "observer", "backup-trigger"})
        left = sr.compare(model, sr.expected_after("closed-configuration", frozen, {"production-branch-repoint": None}))
        self.assertEqual(left, ["finance:names-extra:FINANCE_DATA_DIR"])  # round 13: the full comparison


# =========================================================================== B5. smaller
class Smaller(r11.Admission):

    def test_status_no_run_line_while_sitting1_busy(self):
        self.bound(upto="admission")
        self.adm(self.d, self.adm_plan, "begin", "admission")
        self.adm(self.d, self.adm_plan, "close", "admission", "--result", "PASS", "--evidence",
                 self.ev(att("admission", self.d)))
        self.assertEqual(sr.status(self.d)["run"], "ADMISSION_RUN_COMPLETE")
        with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.1), sr.RunLock(self.run):
            st = sr.status(self.d)
        self.assertEqual(st["sitting1"], "BUSY")
        self.assertNotIn("run", st)

    def test_status_no_run_line_while_registry_busy(self):
        self.history(*r10.SITTING_STEPS, facts={"new-resources": r10.new_ids()})
        self.assertEqual(sr.status(self.run)["run"], "SITTING1_COMPLETE")
        with patch.object(sr, "registry_check", side_effect=sr.Refused("EVIDENCE_REGISTRY_BUSY")):
            st = sr.status(self.run)
        self.assertEqual(st["registry"], "BUSY")
        self.assertNotIn("run", st)

    def test_sitting1_locked_at_decisions_pass_leaves_it_open_and_retryable(self):
        self.bound(upto="decisions")
        held = []
        real = sr.verify_facts

        def verify_facts(kind, *a, **k):
            if kind == "decisions" and not held:  # after the UNKNOWN record: sitting 1 now held by another command
                lock = sr.RunLock(self.run)
                lock.__enter__()
                held.append(lock)
            return real(kind, *a, **k)
        with patch.object(sr, "verify_facts", verify_facts), patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.1):
            self.assertExact("SITTING1_LOCKED:decisions_LEFT_OPEN:RETRY_WITH_CLOSE_PASS", self.adm, self.d,
                             self.adm_plan, "begin", "decisions")
        held[0].__exit__()
        self.assertEqual(self.state()["decisions"], "UNKNOWN")
        self.assertFalse(sr.status(self.d)["stopped"])
        self.assertEqual(self.adm(self.d, self.adm_plan, "close", "decisions", "--result", "PASS"), 0)
        self.assertEqual(self.state()["decisions"], "PASS")

    def test_baseline_stale_refusal_carries_the_advice(self):
        self.assertEqual(sr.BASELINE_STALE, "BASELINE_STALE:STOP_AND_CONTACT_THE_COORDINATOR_NO_FRESH_RUN_RECOVERY")
        old = (dt.datetime.now(U) - dt.timedelta(hours=7)).isoformat()
        run = chain_pass(self.run, self.plan, "baseline")
        run.chain[-1]["at"] = old  # the PASS read as 7 h old (in memory only)
        self.assertExact(sr.BASELINE_STALE, sr.baseline_fresh, run)


class HeartbeatLogFault(unittest.TestCase):
    """rt-counterfeit health-check-hollow:railway.md:992 and finance-py service.py:1091 (review): compliance and finance
    answer /health 200 with log_write_fault true; the heartbeat kept pinging."""

    FAKE = r"""#!/bin/sh
for a in "$@"; do url="$a"; done
case "$url" in
  *legal.railway.internal*) printf %s '{"status":"ok","link_tags":{"status":"ok"}}';;
  *compliance.railway.internal*) printf %s "$COMPLIANCE_BODY";;
  *finance.railway.internal*) printf %s "$FINANCE_BODY";;
  *) echo "$url" >> "$PINGS";;
esac
"""

    def pings(self, compliance, finance):
        text = (REPO / "docs/deploy/railway.md").read_text().split("**E. ", 1)[1].split("**F. ", 1)[0]
        cmd = next(ln.strip() for ln in text.splitlines() if ln.strip().startswith("sh -c '") and "HEARTBEAT_URL" in ln)
        d = Path(tempfile.mkdtemp())
        try:
            (d / "curl").write_text(self.FAKE)
            (d / "curl").chmod(0o755)
            env = {"PATH": f"{d}:/usr/bin:/bin", "PINGS": str(d / "p"), "HEARTBEAT_URL": "https://hb.example/a",
                   "HEARTBEAT_CONFIG_URL": "https://hb.example/c",
                   "COMPLIANCE_BODY": json.dumps(compliance, separators=(",", ":")),
                   "FINANCE_BODY": json.dumps(finance, separators=(",", ":"))}
            subprocess.run(shlex.split(cmd), env=env, capture_output=True, timeout=30)
            return sorted((d / "p").read_text().split()) if (d / "p").exists() else []
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_log_write_fault_stops_both_pings(self):
        ok_c = {"status": "ok", "service": "compliance-py", "log_write_fault": False}
        ok_f = {"status": "ok", "service": "finance-py", "compliance_holds_open": 0, "log_write_fault": False}
        self.assertEqual(self.pings({**ok_c, "log_write_fault": True}, ok_f), [])
        self.assertEqual(self.pings(ok_c, {**ok_f, "log_write_fault": True}), [])

    def test_positive_control_no_fault_pings_both(self):
        """Positive control (holds on cf1fe132 too)."""
        ok_c = {"status": "ok", "service": "compliance-py", "log_write_fault": False}
        ok_f = {"status": "ok", "service": "finance-py", "compliance_holds_open": 0, "log_write_fault": False}
        self.assertEqual(self.pings(ok_c, ok_f), ["https://hb.example/a", "https://hb.example/c"])


# =========================================================================== B4. rt-mutagen #12 survivors
class MutagenRT12(r11.Admission):
    """Each test pins behaviour cf1fe132 already had; it fails with the named rt-mutagen #12 mutant."""

    def test_M21_stop_marker_on_sitting1_is_stopped(self):
        ids = self.complete_sitting1()
        plan, _ = self.admission_plan(ids)
        self.assertTrue(sr.stop_sighted(self.run, "double fault", decided="STOP_COMMAND").durable)
        self.assertExact("SITTING1_STOPPED", self.init_adm, plan, self.adm_dir(), self.run)

    def test_M26_one_new_volume_id_differs(self):
        """Pins SITTING1_TARGET_MISMATCH for a differing new-volume id. It does NOT kill M26 (round 13 correction):
        under path A the new ids are sitting 1's own, so the clause M26 deletes is decided first by the sitting-1
        volume clause (rt-mutagen #13 equiv_m24_26.py: 0 differences over 20000 inputs; the clause stays as defence
        for inputs off that invariant)."""
        ids = self.complete_sitting1()
        other = copy.deepcopy(ids)
        other["volumes"]["observer"] = str(uuid.uuid4())
        plan, _ = self.admission_plan(other)
        self.assertExact("SITTING1_TARGET_MISMATCH", self.init_adm, plan, self.adm_dir(), self.run)

    def test_M09_changed_binding_at_the_record_refuses(self):
        self.bound(upto="baseline")
        changed = []
        real = sr._sitting1_read

        def read(d1, target):
            b = real(d1, target)
            return (dict(b[0], head_seq=b[0]["head_seq"] + 1), *b[1:]) if changed else b

        def confirm(phrase):
            changed.append(phrase)
        with patch.object(sr, "_sitting1_read", read), patch.object(sr, "confirm", confirm):
            self.assertExact("SITTING1_CHANGED", self.adm, self.d, self.adm_plan, "begin", "baseline")
        self.assertNotIn("baseline", self.state())

    def test_M18_uncommitted_tail_on_sitting1_is_stopped(self):
        ids = self.complete_sitting1()
        plan, _ = self.admission_plan(ids)
        left = sr._tmp_with(self.run, b"{}", ".new-")  # a write that crashed between the head and the link
        rid = json.loads((self.run / "manifest.json").read_text())["run_id"]
        sr.KEYSTORE.set_head(rid, sr.head_value(len(list(self.run.glob("rec-*.json"))) + 1, sr.sha(left.read_bytes()), "PASS"))
        self.assertExact("SITTING1_STOPPED", self.init_adm, plan, self.adm_dir(), self.run)

    def test_M19_stop_record_without_latch_or_file_is_stopped(self):
        ids = self.complete_sitting1()
        plan, _ = self.admission_plan(ids)
        run = sr.open_run(self.run, self.plan)[0]
        run.append("capacity", "STOP", note="synthetic")  # chained STOP, no latch, no STOP file, no marker
        self.assertExact("SITTING1_STOPPED", self.init_adm, plan, self.adm_dir(), self.run)

    def test_M17_tampered_sitting1_manifest_names_sitting1(self):
        ids = self.complete_sitting1()
        plan, _ = self.admission_plan(ids)
        f = self.run / "manifest.json"
        m = json.loads(f.read_text())
        m["created_at"] = m["created_at"].replace("20", "19", 1)
        f.write_text(json.dumps(m))
        self.assertExact("SITTING1_MANIFEST_HMAC_INVALID", self.init_adm, plan, self.adm_dir(), self.run)

    def confirms(self):
        seen = []
        return seen, patch.object(sr, "confirm", lambda phrase: seen.append(phrase))

    def test_M27_M28_begin_refuses_before_the_confirmation(self):
        self.bound(upto="baseline")
        (self.run / "STOP").write_text("{}")
        seen, p = self.confirms()
        with p:
            self.assertExact("SITTING1_STOPPED", self.adm, self.d, self.adm_plan, "begin", "baseline")
        self.assertEqual(seen, [])

    def test_M27_M29_close_refuses_before_the_confirmation(self):
        self.bound(upto="baseline")
        self.adm(self.d, self.adm_plan, "begin", "baseline")
        (self.run / "STOP").write_text("{}")
        seen, p = self.confirms()
        with p:
            self.assertExact("SITTING1_STOPPED", self.adm, self.d, self.adm_plan, "close", "baseline", "--result",
                             "PASS", "--evidence", self.ev(dict(self.post, captured_at=r10.now_canonical())))
        self.assertEqual(seen, [])

    def test_M11_sitting1_is_read_under_a_shared_lock(self):
        self.bound(upto="baseline")
        with patch.object(sr, "STATUS_LOCK_WAIT_SECONDS", 0.1), sr.RunLock(self.run, shared=True):
            self.assertEqual(self.adm(self.d, self.adm_plan, "begin", "baseline"), 0)


if __name__ == "__main__":
    unittest.main()
