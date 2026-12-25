"""Gate 5 sitting runner, round 10 (eng-gate5-runner2, Dec 21 2026): the two-sitting split and the red team #10 fixes.

Brief /home/claude/briefs/gate5-runner2-round10.md (Andre approved 2026-12-21 20:28 PT, "I approve all of the
recommendations") plus the coordinator's rt-inquisitor additions. Red team #10: AEGIS run
runner10-3fa06c7-20261222T041437Z. Threat model as in round 6.

Claims, worded exactly: the tests in this file fail or error on 3fa06c7a (the input is accepted there, the function,
command option or run kind does not exist there, or the outcome differs), EXCEPT the tests whose names start with
`test_positive_control_`: those pass on 3fa06c7a too and only pin behaviour that must keep working (no regression
proof), AND EXCEPT the class MutagenRT10: its tests pin behaviour 3fa06c7a already had (they pass there); their claim
is only that each fails with its named rt-mutagen #10 mutant applied to the head
(/home/claude/notes/gate5-runner2/r10/mutants-r10.log). The per-test result on 3fa06c7a is in
/home/claude/notes/gate5-runner2/r10/round10-tests-on-3fa06c7a.log.
Offline and synthetic only: no Railway, no network, no keychain (the in-memory key store is injected); the founder's
typing is simulated through the sr.read_fingerprint seam.
"""

import copy
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path.insert(0, str(GATE5))
sys.path.insert(0, str(TESTS))
import freeze_plan as fp  # noqa: E402
import sitting_runner as sr  # noqa: E402
import test_gate5_runner2_round4 as r4  # noqa: E402
import runner2_support as rs  # noqa: E402
from runner2_support import att, captured_at, reviewed_head  # noqa: E402
from test_gate5_runner2_round3 import before  # noqa: E402
from test_gate5_runner2_round9 import Exact, live, fp_of  # noqa: E402
from table_pins import K  # noqa: E402

U = dt.timezone.utc
SITTING_STEPS = tuple(s["name"] for s in K.sitting_runner.STEPS if s["name"] != "admission")


def now_canonical():
    return dt.datetime.now(U).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def adopted_ids(b):
    """Round 12 (path A): the ids of the 5 adopted services and 3 adopted volumes, as an export shows them."""
    sids = {s["service"]["name"]: s["service"]["id"] for s in b["services"]}
    vids = {v["mountedOn"]["serviceName"]: v["id"] for v in b["environment"]["volumes"]}
    return {"services": {n: sids[n] for n in K.freeze_plan.NEW}, "volumes": {n: vids[n] for n in K.freeze_plan.NEW_VOLUMES}}


def post_sitting_baseline(pre, new_ids):
    """Production as a fresh export shows it after sitting 1 (synthetic). Round 12 (path A): `pre` already holds all
    12 services and 7 volumes; the adopted roles carry the ids in new_ids (so a test can give them other ids), and the
    admin roles run the plan's start command (B3: the plan's own /volume mounts and admin_launcher commands)."""
    b = copy.deepcopy(pre)
    b["captured_at"] = now_canonical()
    expect = fp.plan_expect()
    old = adopted_ids(pre)
    for s in b["services"]:
        n = s["service"]["name"]
        if n in new_ids["services"]:
            s["service"]["id"] = new_ids["services"][n]
        if n in expect["start_command"]:
            s["config"]["deploy"] = {**(s["config"].get("deploy") or {}), "startCommand": expect["start_command"][n]}
        if n in new_ids["volumes"]:
            vid = new_ids["volumes"][n]
            s["config"]["volumeMounts"] = {vid: {"mountPath": expect["mount"][n]}}
            s["volumes"] = [{"id": vid, "mountPath": expect["mount"][n]}]
    sid = {s["service"]["name"]: s["service"]["id"] for s in b["services"]}
    for v in b["environment"]["volumes"]:
        n = v["mountedOn"]["serviceName"]
        v["mountedOn"]["serviceId"] = sid[n]
        if n in new_ids["volumes"]:
            v["id"] = new_ids["volumes"][n]
    for e in b["environment"].get("services", []):
        e["id"] = sid[e["name"]]
    assert set(old["services"]) == set(new_ids["services"])
    return b


def new_ids():
    """Fresh ids for the adopted roles: NOT the ones the sitting plan pins (a foreign or recreated set)."""
    return {"services": {n: str(uuid.uuid4()) for n in K.freeze_plan.NEW},
            "volumes": {n: str(uuid.uuid4()) for n in K.freeze_plan.NEW_VOLUMES}}


# =========================================================================== A. two-sitting split
class TwoSittings(Exact, r4.Base):
    """Round 10 A (and rt-nemesis business-logic-abuse:1692, admission unreachable while D14/D16 block it)."""

    def complete_sitting1(self, ids=None, upto=None):
        ids = ids or adopted_ids(self.baseline)  # round 12: new-resources records the ADOPTED (plan-pinned) ids
        names = SITTING_STEPS if upto is None else before(upto)
        self.history(*names, facts={"new-resources": ids})
        return ids

    def admission_plan(self, ids, mutate=None):
        b = post_sitting_baseline(self.baseline, ids)
        if mutate:
            mutate(b)
        plan = self.root / ("adm-plan-%s.json" % uuid.uuid4().hex[:8])
        plan.write_text(json.dumps(fp.freeze(json.dumps(b), kind="admission",
                                             sitting1=rs.sitting1_of(self.run))))
        return plan, b

    def adm_dir(self):
        d = self.root / ("adm-%s" % uuid.uuid4().hex[:8])
        d.mkdir(mode=0o700)
        return d

    def init_adm(self, plan, d, sitting1=None):
        argv = ["init"] + (["--sitting1", str(sitting1)] if sitting1 is not None else [])
        return self.call(*argv, run=d, plan=plan)

    def adm(self, d, plan, *argv):
        return self.call(*argv, run=d, plan=plan)

    def test_sitting_run_ends_at_sitting1_complete_and_refuses_admission(self):
        self.complete_sitting1()
        st = sr.status(self.run)
        self.assertEqual(st["run"], "SITTING1_COMPLETE")
        self.assertEqual([x["step"] for x in st["steps"]], list(SITTING_STEPS))
        with patch.object(sr, "open_blockers", lambda n: []):  # not a decisions refusal: no such step in this run
            self.assertExact("ADMISSION_NOT_IN_SITTING1:USE_AN_ADMISSION_RUN", self.call, "begin", "admission")

    def test_admission_run_end_to_end(self):
        ids = self.complete_sitting1()
        plan, b = self.admission_plan(ids)
        d = self.adm_dir()
        self.assertEqual(self.init_adm(plan, d, self.run), 0)
        # D14/D16 resolved by the admission run (simulated: nothing blocks any step).
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(self.adm(d, plan, "begin", "baseline"), 0)
            # the export the plan was frozen from (ids, names, sources), captured again after begin
            self.assertEqual(self.adm(d, plan, "close", "baseline", "--result", "PASS", "--evidence",
                                      self.ev(dict(b, captured_at=now_canonical()))), 0)
            self.assertEqual(self.adm(d, plan, "begin", "decisions"), 0)
            rec = sr.chain_record(sr.load_chain(d, *sr.load_manifest(d)), "decisions", "PASS")
            self.assertEqual(rec["facts"]["founder_typed_fp"], {r["id"]: fp_of(r) for r in live()["decisions"]})
            self.assertEqual(self.adm(d, plan, "begin", "capacity"), 0)
            cap = {"measured_at": now_canonical(),
                   "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}}
            self.assertEqual(self.adm(d, plan, "close", "capacity", "--result", "PASS", "--evidence", self.ev(cap)), 0)
            self.assertEqual(self.adm(d, plan, "begin", "admission"), 0)
            self.assertEqual(self.adm(d, plan, "close", "admission", "--result", "PASS", "--evidence",
                                      self.ev(att("admission", d))), 0)
        st = sr.status(d)
        self.assertEqual((st["kind"], st["run"], st["chain"]), ("admission", "ADMISSION_RUN_COMPLETE", "VALID"))
        self.assertEqual([x["step"] for x in st["steps"]], ["baseline", "decisions", "capacity", "admission"])

    def test_admission_decisions_refuse_while_a_row_blocks_admission(self):
        ids = self.complete_sitting1()
        plan, b = self.admission_plan(ids)
        d = self.adm_dir()
        self.init_adm(plan, d, self.run)
        from runner2_support import chain_pass
        chain_pass(d, plan, "baseline")
        self.assertExact("ADMISSION_BLOCKED_BY_DECISIONS:D14-audit-price,D16-seo-robots-fix", self.adm, d, plan,
                         "begin", "decisions")
        self.assertIsNone(sr.chain_state(sr.load_chain(d, *sr.load_manifest(d))).get("decisions"))

    def test_init_binding_rules(self):
        ids = adopted_ids(self.baseline)  # round 12: the plan-pinned ids
        plan, _ = self.admission_plan(ids)
        self.complete_sitting1(ids, upto="capacity")  # sitting 1 not complete: capacity not PASS
        self.assertExact("SITTING1_NOT_COMPLETE", self.init_adm, plan, self.adm_dir(), self.run)
        self.assertExact("ADMISSION_RUN_INIT_REQUIRED", self.init_adm, plan, self.adm_dir())
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertExact("ADMISSION_RUN_INIT_REQUIRED", self.adm, self.adm_dir(), plan, "begin", "baseline")
        self.assertExact("SITTING1_ONLY_FOR_ADMISSION_RUN", self.init_adm, self.plan, self.adm_dir(), self.run)

    def test_init_refuses_stopped_or_foreign_sitting1(self):
        ids = self.complete_sitting1()
        plan, _ = self.admission_plan(ids)
        other, _ = self.admission_plan(new_ids())  # the same project, other new-service ids
        self.assertExact("SITTING1_TARGET_MISMATCH", self.init_adm, other, self.adm_dir(), self.run)
        d = self.adm_dir()
        self.assertEqual(self.init_adm(plan, d, self.run), 0)
        self.assertExact("SITTING1_NOT_A_SITTING_RUN", self.init_adm, plan, self.adm_dir(), d)
        (self.run / "STOP").write_text("{}")
        self.assertExact("SITTING1_STOPPED", self.init_adm, plan, self.adm_dir(), self.run)
        with patch.object(sr, "open_blockers", lambda n: []):  # and the bound admission run refuses from now on
            self.assertExact("SITTING1_STOPPED", self.adm, d, plan, "begin", "baseline")

    def test_init_refuses_a_latched_sitting1(self):
        ids = self.complete_sitting1()
        plan, _ = self.admission_plan(ids)
        self.ks.set_stop(sr.load_manifest(self.run)[0]["run_id"])
        self.assertExact("SITTING1_STOPPED", self.init_adm, plan, self.adm_dir(), self.run)

    def test_admission_baseline_must_be_captured_after_begin(self):
        ids = self.complete_sitting1()
        plan, b = self.admission_plan(ids)
        d = self.adm_dir()
        self.init_adm(plan, d, self.run)
        early = dict(b, captured_at=(dt.datetime.now(U) - dt.timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.adm(d, plan, "begin", "baseline")
            self.assertExact("BASELINE_NOT_FRESH", self.adm, d, plan, "close", "baseline", "--result", "PASS",
                             "--evidence", self.ev(early))

    def test_freeze_kinds(self):
        ids = new_ids()
        post = post_sitting_baseline(self.baseline, ids)
        self.assertExact("REVIEWED_HEAD_NOT_FOR_ADMISSION", fp.freeze, json.dumps(post), reviewed_head(),
                         kind="admission")
        # Round 12 (path A): both kinds are the 12-service production; an admission export must show each admin role
        # running the plan's start command, a sitting export may still lack it (closed-configuration converges it).
        self.assertExact("START_COMMAND_NOT_PLAN:backup-trigger", fp.freeze, json.dumps(self.baseline),
                         kind="admission")
        self.assertEqual(fp.freeze(json.dumps(post), reviewed_head())["kind"], "sitting")
        self.assertExact("SITTING1_REQUIRED", fp.freeze, json.dumps(post), kind="admission")  # round 19
        frozen = fp.freeze(json.dumps(post), kind="admission", sitting1=rs.own_sitting1(json.dumps(post)))
        self.assertEqual((frozen["kind"], frozen["reviewed_head_commit"]), ("admission", None))
        self.assertEqual(set(frozen["target"]["services"]), set(K.freeze_plan.EXISTING) | set(K.freeze_plan.NEW))

    def test_positive_control_freeze_of_the_sitting_plan(self):
        """Positive control (holds on 3fa06c7a too): the sitting plan is still frozen from the pre-sitting export."""
        self.assertEqual(fp.freeze(json.dumps(self.baseline), reviewed_head())["status"], "HOLD")


# =========================================================================== B1. every row typed
class EveryRowTyped(Exact, r4.Base):
    """rt-counterfeit vacuous-success-condition:1859: with no RESOLVED row nothing was typed."""

    def use_decisions(self, obj):
        f = self.root / "open_decisions.json"
        f.write_text(json.dumps(obj))
        p = patch.object(sr, "DECISIONS", f)
        p.start()
        self.addCleanup(p.stop)
        sr._reset_snapshot()

    def test_all_deferred_file_still_needs_every_fp(self):
        d = live()
        for r in d["decisions"]:
            if r["status"] == "RESOLVED":
                r["status"], r["blocks"] = "DEFERRED", ["admission"]
        self.history("baseline")
        self.use_decisions(d)
        with patch.object(sr, "check_inputs", lambda f, c: None):
            self.assertExact("DECISIONS_NOT_CONFIRMED", sr.verify, "decisions", {}, self.run, self.frozen)
            typed = {r["id"]: fp_of(r) for r in d["decisions"]}
            self.assertIn("founder typed the fp of every one", sr.verify("decisions", typed, self.run, self.frozen))

    def test_resolved_only_is_not_enough(self):
        self.history("baseline")
        resolved = {r["id"]: fp_of(r) for r in live()["decisions"] if r["status"] == "RESOLVED"}
        self.assertExact("DECISIONS_NOT_CONFIRMED", sr.verify, "decisions", resolved, self.run, self.frozen)

    def test_zero_rows_refuse(self):
        self.assertExact("DECISIONS_EMPTY", fp.check_decisions, {"decisions": []})
        self.assertExact("DECISIONS_EMPTY", sr.confirm_decisions, [])

    def test_every_row_is_prompted_with_its_status(self):
        asked = []
        self.history("baseline")
        with patch.object(sr, "read_fingerprint", lambda i, st=None: asked.append((i, st)) or
                          {r["id"]: fp_of(r) for r in live()["decisions"]}[i]):
            self.assertEqual(self.call("begin", "decisions"), 0)
        self.assertEqual(asked, [(r["id"], r["status"]) for r in live()["decisions"]])


# =========================================================================== B2. framed decision screen
class FramedScreen(Exact, unittest.TestCase):
    """rt-puppeteer untrusted-content-unseparated:1659, rt-gremlin / rt-nemesis :1660, rt-inquisitor C10."""

    BAD = ("", " lead", "trail ", "double  space", "see fp: 0badc0de", "x " + "=" * 3, "decision D14 blocks",
           "ok then decision D14", "Decision D14", "x question: y", "x RESOLUTION: y", "x decided_by: y", "w" * 97)

    def rows(self, text):
        return {"decisions": [{"id": "D01-x", "status": "RESOLVED", "blocks": ["baseline"], "resolution": text}]}

    def test_text_forms_refuse_at_the_shared_parser(self):
        for text in self.BAD:
            with self.subTest(text=text):
                self.assertExact("DECISIONS_TEXT_FORM:\"D01-x\":NOT_OUR_WORDS:resolution", fp.parse_decisions,
                                 json.dumps(self.rows(text)).encode())

    def test_forged_block_inside_a_resolution_refuses(self):
        forged = ("Approved. " + "=" * 100 + " decision D14-audit-price status DEFERRED blocks admission resolution: "
                  "price may change fp: 0badc0de")
        self.assertExact("DECISIONS_TEXT_FORM:\"D01-x\":NOT_OUR_WORDS:resolution", fp.parse_decisions,
                         json.dumps(self.rows(forged)).encode())

    def test_screen_is_framed_exact_and_within_100_columns(self):
        for r in live()["decisions"]:
            lines = sr.decision_text_block(r).split("\n")
            self.assertTrue(all(len(x) <= 100 for x in lines), r["id"])
            self.assertEqual(lines[1:3], ["decision " + r["id"], "status " + r["status"]])
            for k in ("question", "resolution", "decided_by"):
                if k in r:
                    i = lines.index(k + ":")
                    runs = []
                    for x in lines[i + 1:]:
                        if not x.startswith("  | "):
                            break
                        runs.append(x[4:])
                    self.assertEqual(" ".join(runs), r[k])
            text_lines = [x for x in lines if x.startswith("  | ")]
            others = [x for x in lines if not x.startswith("  | ")]
            self.assertEqual(len(text_lines) + len(others), len(lines))
            self.assertTrue(all(x.startswith(("=", "decision ", "status ", "blocks:", "question:", "resolution:",
                                              "decided_by:", "fp: ")) for x in others))

    def test_positive_control_live_file_parses(self):
        """Positive control (holds on 3fa06c7a too): the live decisions file passes the shared parser."""
        self.assertEqual(len(fp.check_decisions(fp.parse_decisions((GATE5 / "open_decisions.json").read_bytes()))),
                         16)


# =========================================================================== B3/B7. freshness after begin
class FreshAfterBegin(Exact, r4.Base):
    """rt-revenant stale-state-accepted:1889 (capacity) and :1932 (owner/control health)."""

    def test_capacity_measured_before_begin_refuses(self):
        early = (dt.datetime.now(U) - dt.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        ev = {"measured_at": early,
              "stores": {m: {"source_bytes": 1, "source_files": 1, "available_bytes": 2 ** 32} for m in K.capacity_report.MEMBERS}}
        self.history(*before("capacity"), facts=rs.WRITER_FACTS)
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "capacity")
            ev["end_state_export"] = rs.end_export(self.frozen, self.run)
            ev = rs.with_portal_health(ev)
            self.assertExact("CAPACITY_NOT_FRESH", self.close, "capacity", ev)
            self.assertEqual(self.close("capacity", {**ev, "measured_at": now_canonical()}), 0)

    def test_owner_health_needs_a_fresh_capture(self):
        self.history(*before("owner-activation:ledger"))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "owner-activation:ledger")
        bare = {"staged_services": ["ledger"], "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True,
                "native_health": "healthy", "control_authentication": "PASS"}
        self.assertExact("STAGED_SCHEMA", self.close, "owner-activation:ledger", bare)
        early = (dt.datetime.now(U) - dt.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        self.assertExact("HEALTH_NOT_FRESH", self.close, "owner-activation:ledger", {**bare, "captured_at": early})
        self.assertEqual(self.close("owner-activation:ledger", {**bare, "captured_at": captured_at()}), 0)

    def test_control_health_needs_a_fresh_capture(self):
        ctx = types.SimpleNamespace(m=None, chain=[{"step": "control-activation", "status": "UNKNOWN", "facts": None,
                                                    "at": dt.datetime.now(U).isoformat()}])
        ev = {"staged_services": ["coordinator", "observer"], "unrelated_staged_changes": 0,
              "readback_matches_frozen_plan": True, "control_health": "healthy", "control_authentication": "PASS",
              "alert_delivery_receipt_id": "receipt-synthetic-0001",
              "captured_at": (dt.datetime.now(U) - dt.timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")}
        with patch.object(sr, "first_due_ahead", lambda run, now: None):
            self.assertExact("HEALTH_NOT_FRESH", sr.verify, "staged", ev, self.run, self.frozen,
                             step="control-activation", ctx=ctx)


# =========================================================================== rt-inquisitor C6: guard key names
class GuardKeyNamesHalt(Exact, r4.Base):
    """rt-inquisitor guard_single_quoted (C6): Python-repr guard evidence with a fatal fact was a plain refusal."""

    def at_secret_commit(self):
        self.history(*before("secret-commit"))

    def begin_raw(self, text):
        with patch.object(sr, "open_blockers", lambda n: []):
            return self.call("begin", "secret-commit", "--evidence", self.ev(None, raw=text))

    @rs.types_the_phrase()
    def test_single_quoted_fatal_fact_halts(self):
        self.at_secret_commit()
        text = str({"compliance_deployments": [{"deployment_status": "RUNNING", "stopped_at": "listener"}],
                    "compliance_variable_names": ["COMPLIANCE_LEGAL_TOKEN"], "railway_config_apply_used": True,
                    "captured_at": captured_at()})
        self.assertExact("RAILWAY_CONFIG_APPLY_USED", self.begin_raw, text)
        self.assertTrue(self.stopped())

    def test_any_quoting_or_case_of_a_key_is_seen(self):
        """Round 22 (Q-b): a key alone ends nothing; what is stated behind it does."""
        for text in ("{'Railway-Config-Apply-Used': no", "{'STOPPED_AT': 'config.load'", '"Compliance Deployments" : CRASHED',
                     '"captured_at" 2026-12-21, "stopped\\u0041t":'):
            with self.subTest(text):
                self.assertEqual(sr._guard_fatal_text(text), (None, True))
        for text, code in (("{'Railway-Config-Apply-Used': True", "RAILWAY_CONFIG_APPLY_USED"), ("{'STOPPED_AT': 'listener'", "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"),
                           ('"Compliance deployments": ["deployment status" : "RUNNING"', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD"), ('"captured_at" 2026-12-21, "stopped\\u0041t": "api"', "COMPLIANCE_STARTED_PAST_CONFIG_LOAD")):
            with self.subTest(text):
                self.assertEqual(sr.guard_fatal_scan(text.encode()), code)
        # round 20: a KEY is a quoted name with a colon after it. A name in a value or in running text is no key: refused, not ended
        for text in ("Railway-Config-Apply-Used: no", "deployment status = CRASHED", '{"note": "stopped_at and deployment_status were read"',
                     '["railway_config_apply_used", 1'):
            with self.subTest(text):
                self.assertIsNone(sr.guard_fatal_scan(text.encode()))
        # round 19: every export and readback has these two; one cut short in the guard slot must not end the run
        for text in ("captured_at 2026-12-21", "unrelated_staged_changes: 0"):
            self.assertIsNone(sr.guard_fatal_scan(text.encode()), text)

    def test_positive_control_text_naming_no_guard_key_leaves_the_run_open(self):
        """Positive control (holds on 3fa06c7a too): unparsable text that names no guard key is a plain refusal."""
        self.at_secret_commit()
        self.assertExact("EVIDENCE_MALFORMED", self.begin_raw, '{"note": "cut off')
        self.assertFalse(self.stopped())


# =========================================================================== B5. freeze CLI refusal escaped
class FreezeRefusalEscaped(unittest.TestCase):
    """rt-gremlin malformed-input-accepted:547: a decision id with a carriage return reached the terminal raw."""

    def test_refusal_text_is_escaped(self):
        import tempfile
        from test_sitting_runner import synthetic_baseline
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            g = t / "gate5"
            shutil.copytree(GATE5, g, ignore=shutil.ignore_patterns("__pycache__"))
            d = json.loads((g / "open_decisions.json").read_text())
            d["decisions"][0]["id"] = 'D01-x\r{"status": "HOLD"}'
            (g / "open_decisions.json").write_text(json.dumps(d))
            (t / "home" / ".codex" / "private").mkdir(parents=True)
            base = t / "b.json"
            base.write_text(json.dumps(synthetic_baseline()))
            r = subprocess.run([sys.executable, "-I", "-B", "-P", str(g / "freeze_plan.py"), str(base),
                                str(t / "home" / ".codex" / "private" / "plan.json"), "--reviewed-head", "ab" * 20],
                               capture_output=True, env={**os.environ, "HOME": str(t / "home")}, timeout=120)
        self.assertEqual(r.returncode, 2)
        self.assertIn(b'FREEZE_REFUSED: DECISIONS_ID:"D01-x<U+000D>', r.stderr)
        self.assertNotIn(b"\r", r.stderr)


# =========================================================================== rt-mutagen #10 survivors
class MutagenRT10(Exact, r4.Base):
    """rt-mutagen (runner10) survivors M24 (high), M23, M36, M02, M11, M17, M40, M09, M16, M13, M26, M28: each test
    names the mutant it kills (checked by applying the mutant to the head: notes r10/mutants-r10.log)."""

    def run_obj(self):
        return sr.open_run(self.run, self.plan)[0]

    def stop_record(self):
        return [r for r in sr.load_chain(self.run, *sr.load_manifest(self.run)) if r["status"] == "STOP"][-1]

    def baseline_pass(self):
        """baseline begun and closed PASS through main() (its evidence claimed in the registry)."""
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(self.call("begin", "baseline"), 0)
            self.assertEqual(self.close("baseline", self.baseline), 0)
        self.assertEqual(self.status_of("baseline"), "PASS")

    def stop_cmd(self):
        return self.try_call("stop", "--run", str(self.run), "--plan", str(self.plan))

    def failing(self, status):
        """Run.append whose record writes of `status` fail (a full disk for those records only)."""
        real = sr.Run.append

        def append(run, name, st, *a, **k):
            if st == status:
                raise OSError(28, "No space left on device")
            return real(run, name, st, *a, **k)
        return patch.object(sr.Run, "append", append)

    def test_m24_halt_names_the_pass_it_revokes_and_stop_fails_it(self):
        """M24: the real halt(revoke=True) after a committed, claimed PASS, its FAIL write failing; `stop` later
        finds the revoke only through the STOP record's facts.revoke."""
        self.baseline_pass()
        with self.failing("FAIL"):
            self.assertRaises(sr.Refused, sr.halt, self.run_obj(), "baseline", "STOP_SEEN", "STOP_FILE_DURING_RECORD", revoke=True)
        self.assertEqual(self.stop_record()["facts"], {"revoke": ["baseline"]})
        self.assertEqual(self.status_of("baseline"), "PASS")
        self.assertEqual(self.stop_cmd(), 0)
        self.assertEqual(self.status_of("baseline"), "FAIL")

    def unclaimed_pass_without_stop_record(self):
        """A PASS committed whose evidence was never claimed (round 20: only an older runner, which claimed after the commit, left
        one), and a stop whose STOP and FAIL records could not be written (latch and STOP file only)."""
        with patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(self.call("begin", "baseline"), 0)
        with patch.object(sr, "claim_held", lambda *a: None), patch.object(sr, "open_blockers", lambda n: []):
            self.assertEqual(self.close("baseline", self.baseline), 0)
        run = sr.open_run
        with self.failing("STOP"), patch.object(sr, "repair_claims", lambda *a, **k: None):
            self.assertRaises(sr.Refused, sr.halt, run(self.run, self.plan)[0], "baseline", "STOP_COMMAND")
        self.assertEqual(self.status_of("baseline"), "PASS")
        self.assertTrue(self.stopped())

    def test_m23_stop_writes_its_revoke_steps_into_the_stop_record(self):
        """M23: `stop` finds the unclaimed PASS (registry path) and halt must name it in the STOP record it writes."""
        self.unclaimed_pass_without_stop_record()
        self.assertEqual(self.stop_cmd(), 0)
        self.assertEqual(self.stop_record()["facts"], {"revoke": ["baseline"]})
        self.assertEqual(self.status_of("baseline"), "FAIL")

    def test_m36_stop_with_the_registry_unreadable_revokes_the_last_pass_with_evidence(self):
        """M36: the same state, the registry unreadable during `stop`: the last PASS-with-evidence is revoked."""
        self.unclaimed_pass_without_stop_record()
        with patch.object(sr, "registry_claims", side_effect=sr.Refused("KEYSTORE_READ_FAILED")):
            self.assertEqual(self.stop_cmd(), 0)
        self.assertEqual(self.status_of("baseline"), "FAIL")

    def test_m02_a_fail_at_the_seq_of_a_lost_intent_refuses(self):
        from runner2_support import chain_begin, chain_pass
        chain_pass(self.run, self.plan)  # the manifest only
        run = chain_begin(self.run, self.plan, "baseline")
        run.append("baseline", "STOP")
        run.append("baseline", "FAIL")
        m, m_sha = sr.load_manifest(self.run)
        self.ks.set_head(m["run_id"], sr.head_value(3, "f" * 64, "PASS"))
        self.assertExact("CHAIN_HEAD_MISMATCH", sr.load_chain, self.run, m, m_sha)

    def test_m11_m17_fp_must_match_exactly(self):
        rows = live()["decisions"]
        right = fp_of(rows[0])
        upper = right.upper() if right.upper() != right else right + " "
        for typed in (right[:7], right[:4], "", upper, right + "0"):
            with self.subTest(typed=typed), patch.object(sr, "read_fingerprint", lambda i, st=None: typed), \
                    sr.signals_trapped():  # as inside begin: the typing window restores the blocked mask on exit
                self.assertExact("NOT_APPROVED", sr.confirm_decisions, rows[:1])
        self.history("baseline")
        wrong = {r["id"]: "0" * 8 for r in rows}
        self.assertExact("DECISIONS_NOT_CONFIRMED", sr.verify, "decisions", wrong, self.run, self.frozen)

    def test_m40_duplicate_blocks_refuse(self):
        rows = {"decisions": [{"id": "D01-x", "status": "RESOLVED", "blocks": ["baseline", "baseline"]}]}
        self.assertExact("DECISIONS_BLOCKS_NOT_A_STEP:\"D01-x\":NOT_OUR_WORDS", fp.check_decisions, rows)

    def test_m09_m16_ids_checked_before_the_screen_and_at_verify(self):
        rows = [{"id": "DX", "status": "RESOLVED", "blocks": ["baseline"]}]
        out = __import__("io").StringIO()
        with __import__("contextlib").redirect_stdout(out):
            self.assertExact("DECISIONS_ID:\"DX\":NOT_OUR_WORDS", sr.confirm_decisions, rows)
        self.assertEqual(out.getvalue(), "")
        f = self.root / "open_decisions.json"
        self.history("baseline")
        f.write_text(json.dumps({"decisions": rows}))
        with patch.object(sr, "DECISIONS", f), patch.object(sr, "check_inputs", lambda fr, c: None):
            sr._reset_snapshot()
            self.assertExact("DECISIONS_ID:\"DX\":NOT_OUR_WORDS", sr.verify, "decisions", {"DX": fp_of(rows[0])}, self.run,
                             self.frozen)

    def test_m13_decisions_pin_checks_the_plan_input_hash(self):
        self.history("baseline", "decisions")
        frozen = copy.deepcopy(self.frozen)
        frozen["input_sha256"]["open_decisions.json"] = "0" * 64
        self.assertExact("DECISIONS_CHANGED", sr.decisions_pinned, self.run_obj(), frozen)

    def test_m26_m28_guard_text_decodes_byte_order_marks(self):
        import codecs
        text = '{"railway_config_apply_used": true}'
        for data in (codecs.BOM_UTF16_LE + text.encode("utf-16-le"), codecs.BOM_UTF16_BE + text.encode("utf-16-be"),
                     codecs.BOM_UTF32_LE + text.encode("utf-32-le"), codecs.BOM_UTF32_BE + text.encode("utf-32-be"),
                     codecs.BOM_UTF8 + text.encode()):
            with self.subTest(data=data[:4]):
                self.assertEqual(sr.guard_text(data), text)


# =========================================================================== round 10b: R10-Q1, R10-Q2 applied
class Round10b(Exact, r4.Base):
    """R10-Q1 (baseline captured after begin, sitting run; rt-revenant stale-state-accepted:2217) and R10-Q2
    (owner-activation:seo health captured after begin). Both fail on 3fa06c7a and on 5b9c6703 (round 10)."""

    def test_sitting_baseline_captured_before_begin_refuses(self):
        early = dict(self.baseline, captured_at=(dt.datetime.now(U) - dt.timedelta(minutes=5))
                     .strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "baseline")
            self.assertExact("BASELINE_NOT_FRESH", self.close, "baseline", early)
            self.assertEqual(self.close("baseline", dict(self.baseline, captured_at=now_canonical())), 0)

    def test_seo_health_needs_a_fresh_capture(self):
        self.history(*before("owner-activation:seo"))
        with patch.object(sr, "open_blockers", lambda n: []):
            self.call("begin", "owner-activation:seo")
        bare = {"staged_services": ["seo"], "unrelated_staged_changes": 0, "readback_matches_frozen_plan": True,
                "seo_capabilities_by_env": sorted(sr.SEO_KILLED), "native_health": "healthy",
                "control_authentication": "PASS"}
        self.assertExact("STAGED_SCHEMA", self.close, "owner-activation:seo", bare)
        early = (dt.datetime.now(U) - dt.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        self.assertExact("HEALTH_NOT_FRESH", self.close, "owner-activation:seo", {**bare, "captured_at": early})
        self.assertEqual(self.close("owner-activation:seo", {**bare, "captured_at": captured_at()}), 0)


if __name__ == "__main__":
    unittest.main()
