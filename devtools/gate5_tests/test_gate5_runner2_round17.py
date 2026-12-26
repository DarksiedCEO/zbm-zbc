"""Round 17 (brief gate5-runner2-round17.md): red team 17's classes A to E and the small items. Each class has one shared
mechanism in the runner; the tests here fail when a new site, step, kind or value goes around it. Entry points are the real
ones (main / begin / close / status) unless a rule is about one function. Synthetic data only."""
import ast
import contextlib
import copy
import datetime as dt
import json
import os
import re
import subprocess
import sys
import types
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
import oracle_facts as O  # noqa: E402
import runner2_support as rs  # noqa: E402
import test_gate5_runner2 as T  # noqa: E402
import test_gate5_runner2_round13 as r13  # noqa: E402
import test_gate5_runner2_round14q1 as r14q1  # noqa: E402
from table_pins import K  # noqa: E402

U = dt.timezone.utc
SITTING = [x["name"] for x in K.sitting_runner.STEPS if x["name"] != "admission"]
RUNNER = ast.parse((REPO / "deploy/gate5/sitting_runner.py").read_text())
refused, svc = r13.refused, r13.svc


def before(name):
    return SITTING[:SITTING.index(name)]


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def functions(tree):
    """{qualified function name: node}, methods as Class.method."""
    out = {}
    for n in tree.body:
        if isinstance(n, ast.FunctionDef):
            out[n.name] = n
        elif isinstance(n, ast.ClassDef):
            out.update({n.name + "." + m.name: m for m in n.body if isinstance(m, ast.FunctionDef)})
    return out


def callers(*names):
    """The runner's functions that use any of `names` as a name or an attribute."""
    return {f for f, node in functions(RUNNER).items() for n in ast.walk(node)
            if (isinstance(n, ast.Name) and n.id in names) or (isinstance(n, ast.Attribute) and n.attr in names)}


NOBLOCK = lambda: patch.object(sr, "open_blockers", lambda n: [])  # noqa: E731


# =========================================================================== class A: the closed-configuration begin
class ConvergeBegin(r13.LiveBase):
    def begin(self, mutate=lambda e: None, confirm=None):
        self.history(*before("closed-configuration"))
        e = rs.independent_export(self.frozen, captured=rs.captured_at(20))
        mutate(e)
        with NOBLOCK(), patch.object(sr, "confirm", confirm or (lambda p: None)):
            return refused(self.call, "begin", "closed-configuration", "--evidence", self.ev(e))

    def test_drift_in_every_compared_field_refuses_before_anything_is_begun(self):
        """One change per compared field, on a service the phase does not touch, on one it does, and on a volume."""
        dep = {"id": str(uuid.uuid4()), "at": "2026-12-22T10:00:00Z", "status": "SUCCESS"}
        cases = {
            "service.source": lambda e: svc(e, "orchestrator")["config"].update(source={"repo": "a/b", "branch": "main"}),
            "service.build": lambda e: svc(e, "legal")["config"]["build"].update(builder="NIXPACKS"),
            "service.deploy": lambda e: svc(e, "ledger")["config"]["deploy"].update(drainingSeconds=16),
            "service.variableNames": lambda e: svc(e, "legal")["variableNames"].append("LEGAL_NEW_SIGNING_KEY"),
            "service.domains": lambda e: svc(e, "finance")["domains"].update(serviceDomains=["x.example.com"]),
            "service.tcpProxies": lambda e: svc(e, "seo").update(
                tcpProxies=[{"domain": "x.proxy.rlwy.net", "proxyPort": 1, "applicationPort": 1}]),
            "service.state": lambda e: svc(e, "seo")["service"].update(state="REMOVED"),
            "service.latestDeployment": lambda e: svc(e, "client-portal").update(latestDeployment=dep),
            "volume.name": lambda e: e["environment"]["volumes"][0].update(name="other"),
            "volume.state": lambda e: e["environment"]["volumes"][0].update(state="DETACHED"),
            "environment.region": lambda e: e["environment"].update(region="us-east4"),
            "environment.buckets": lambda e: e["environment"].update(buckets=[]),
            "environment.sharedVariableNames": lambda e: e["environment"].update(sharedVariableNames=["A"]),
            "environment.workspaceName": lambda e: e["environment"]["project"].update(workspaceName="W"),
            "environment.isEphemeral": lambda e: e["environment"]["environment"].update(isEphemeral=False)}
        # The rest refuse in the export check itself, by a name of their own (the ids and the plan's volume facts).
        elsewhere = {"service.mounts", "volume.id", "volume.serviceId", "volume.mountPath", "volume.sizeMB", "volume.region"}
        self.assertEqual(set(cases) | elsewhere, {s + "." + f for s, f, _, _ in K.sitting_runner.FIELD_SPECS})
        for field, mutate in cases.items():
            with self.subTest(field):
                self.fresh_run()
                msg = self.begin(mutate)
                want = "CONVERGE_PORTAL_NOT_EMPTY" if field == "service.latestDeployment" else "CONVERGE_BEGIN_DRIFT:"
                self.assertTrue((msg or "").startswith(want), msg)
                self.assertIsNone(self.status_of("closed-configuration"))

    def test_an_added_credential_is_never_shown_as_a_delete(self):
        msg = self.begin(lambda e: svc(e, "legal")["variableNames"].append("LEGAL_NEW_SIGNING_KEY"))
        self.assertEqual(msg, "CONVERGE_BEGIN_DRIFT:legal:names-extra:\"LEGAL_NEW_SIGNING_KEY\":NOT_OUR_WORDS")
        self.assertNotIn("LEGAL_NEW_SIGNING_KEY", self.out.getvalue())

    def test_drift_that_appears_at_the_confirmation_refuses(self):
        real, seen = sr.compare, []

        def confirm(phrase):
            seen.append(phrase)
            p = patch.object(sr, "compare", lambda m, e: real(m, e) + ["legal:build"])
            p.start()
            self.addCleanup(p.stop)
        self.assertEqual(self.begin(confirm=confirm), "CONVERGE_BEGIN_DRIFT:legal:build")
        self.assertEqual(len(seen), 1)
        self.assertIsNone(self.status_of("closed-configuration"))

    def test_the_allowed_differences_are_exactly_the_frozen_operations(self):
        """Every operation of the oracle gives its labels; with one operation gone from the plan, its difference is
        drift (so the set really comes from the frozen operations, one by one)."""
        want = {}
        for tool, role, args in [*O.OPERATIONS["closed-configuration"], O.FROZEN_DELETE]:
            if tool == "connect_service_source":
                want[role + ":source"] = tool
            for k in args.get("variables", ()):
                want[role + ":names-missing:" + k] = tool
            for k in args.get("names", ()):
                want[role + ":names-extra:" + k] = tool
            if tool == "update_service":
                for k in args:
                    for x in (("cpu", "memoryBytes") if k == "limits" else (k,)):
                        want[role + ":deploy:" + x] = tool
        self.assertEqual(sr.phase_effects(self.frozen, "closed-configuration"), want)
        b = copy.deepcopy(self.baseline)  # a production where every operation has something to do
        for role in O.CONVERGE_PHASE_ROLES:
            svc(b, role)["config"]["source"] = {"image": "x/y"}
            svc(b, role)["config"]["deploy"] = {}
            svc(b, role)["variableNames"] = [n for n in svc(b, role)["variableNames"]
                                             if role + ":names-missing:" + n not in want]
        svc(b, "backup-trigger")["config"]["deploy"] = {"cronSchedule": "0 1 * * *"}
        self.frozen = fp.freeze(json.dumps(b), rs.reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))
        self.history(*before("closed-configuration"))
        run, now = sr.open_run(self.run, self.plan)[0], dt.datetime.now(U)
        export = rs.independent_export(self.frozen)
        diffs, model, expected = sr.converge_begin(export, self.frozen, run, now)
        self.assertEqual(set(diffs), set(want))
        self.assertEqual(sr.converge_roles(diffs), O.CONVERGE_PHASE_ROLES)
        table = sr.converge_table(diffs, model, expected, self.frozen).split("\n")
        staged = [r for r in table if "variables (stage all)" in r]
        self.assertEqual((len(table), len(staged)), (1 + len(diffs) + 7, 7))  # one row per difference, none by hand
        self.assertEqual([r for r in table if r.rstrip().endswith("DELETE")],
                         [r for r in table if "FINANCE_DATA_DIR" in r and "present" in r])
        for i, op in enumerate(next(p for p in self.frozen["phases"] if p["name"] == "closed-configuration")["operations"]):
            less = copy.deepcopy(self.frozen)
            del next(p for p in less["phases"] if p["name"] == "closed-configuration")["operations"][i]
            with self.subTest(i=i, tool=op["tool"]):
                self.assertTrue(refused(sr.converge_begin, export, less, run, now).startswith("CONVERGE_BEGIN_DRIFT:"))

    def test_an_unknown_operation_refuses(self):
        for change, code in ((lambda o: o.update(tool="new_tool"), "PLAN_OPERATION_UNKNOWN"),
                             (lambda o: o["arguments"].update(serviceId="x"), "PLAN_OPERATION_TARGET")):
            less = copy.deepcopy(self.frozen)
            change(next(p for p in less["phases"] if p["name"] == "closed-configuration")["operations"][0])
            self.assertEqual(refused(sr.phase_effects, less, "closed-configuration"), code)
        self.assertEqual(refused(sr.phase_effects, {**self.frozen, "phases": []}, "closed-configuration"), "PLAN_PHASE")

    def test_a_plan_that_cannot_converge_refuses_at_the_baseline(self):
        b = copy.deepcopy(self.baseline)
        svc(b, "compliance")["config"]["deploy"]["startCommand"] = "python -m app"  # no frozen operation clears it
        self.frozen = fp.freeze(json.dumps(b), rs.reviewed_head())
        self.plan.write_text(json.dumps(self.frozen))
        self.begin_open("baseline")
        self.assertEqual(refused(self.close, "baseline", {**b, "captured_at": rs.captured_at()}),
                         "PLAN_DOES_NOT_CONVERGE:compliance:deploy:startCommand")


# =========================================================================== class B: what a PASS note claims
class Notes(r13.LiveBase):
    def test_exports_are_compared_and_described_in_one_place(self):
        """A new caller of the comparison (or of its note) fails here until it goes through the shared path."""
        self.assertEqual(callers("compare_note"), {"export_note"})
        self.assertEqual(callers("export_note"), {"proven_export", "end_state_check", "commission_export_check", "_baseline_check", "_verify_kind"})
        self.assertEqual(callers("comparison"), {"compare", "compare_note"})
        self.assertEqual(callers("compare"), {"proven_export", "end_state_check", "commission_export_check", "changes_since", "_baseline_check", "converge_begin", "plan_converges"})
        self.assertEqual(callers("export_for"), {"proven_export", "end_state_check", "commission_export_check", "converge_begin", "close_export_check"})
        self.assertEqual(callers("proven_export"), {"_verify_kind"})

    def test_every_kind_has_a_row_and_every_note_ends_with_its_source(self):
        kinds = {s[k] for s in K.sitting_runner.STEPS for k in ("evidence", "pre", "pre_export")} - {None} | {"close_export"}  # round 30: the second file of a close
        self.assertEqual(set(sr.EVIDENCE_KINDS), kinds)
        for row in K.sitting_runner.EVIDENCE_KINDS.values():
            self.assertTrue(row.source.startswith("source: "))
            self.assertIn(row.when, ("step", "last", "none"))
            self.assertEqual(row.when == "none", row.fields == ())
        with patch.object(sr, "_verify_kind", lambda *a: ("n", None)), patch.object(sr, "capture_gate", lambda *a: None), \
                patch.object(sr, "shown_ids", lambda *a: []):
            for k in kinds:
                self.assertEqual(sr.verify_facts(k, {}, self.run, self.frozen, step="x", ctx=object())[0],
                                 "n; " + K.sitting_runner.EVIDENCE_KINDS[k].source)
        self.assertEqual(refused(sr.verify, "new-kind", {}, self.run, self.frozen), "UNKNOWN_EVIDENCE_KIND")

    def test_the_baseline_note_is_generated(self):
        self.begin_open("baseline")
        e = {**self.baseline, "captured_at": rs.captured_at(), "limitations": ["Schedules are not shown", "Read by hand"]}
        for n in O.CONVERGE_PHASE_ROLES:  # latest deployments moved: not compared, and said so
            if svc(e, n)["latestDeployment"]:
                svc(e, n)["latestDeployment"].update(id=str(uuid.uuid4()), at=e["captured_at"])
        printed = []
        with patch.object(sr, "confirm", lambda p: printed.append(self.out.getvalue())):
            self.assertEqual(self.close("baseline", e), 0)
        note = sr.open_run(self.run, self.plan)[0].chain[-1]["note"]
        self.assertIn("service.latestDeployment (11: changes with every deploy", note)
        for f in ("service.state (12", "volume.name (7", "volume.state (7", "environment.region (1", "environment.buckets (1",
                  "environment.sharedVariableNames (1", "environment.workspaceName (1", "environment.isEphemeral (1"):
            self.assertIn(f, note.partition(". not compared: ")[2])
        self.assertIn('limitation: "Schedules are not shown" | limitation: "Read by hand" (2 limitations)', note)
        self.assertIn("Read by hand", printed[-1])  # on the screen before the typed confirmation

    def test_the_begin_note_names_the_differences(self):
        self.history(*before("closed-configuration"))
        with NOBLOCK():
            self.assertEqual(self.call("begin", "closed-configuration"), 0)
        note = sr.open_run(self.run, self.plan)[0].chain[-1]["note"]
        self.assertIn("1 differences (finance:names-extra:\"FINANCE_DATA_DIR\":NOT_OUR_WORDS). compared: ", note)
        self.assertNotIn("equal in every", note)


# =========================================================================== class C: when evidence was captured
class CaptureTimes(T.Base):
    def setUp(self):
        super().setUp()
        self.history("production-branch-repoint", "closed-configuration", "secret-provision")
        steps = {sr.STEP_OF_KIND[k] or "owner-limits" for k, r in K.sitting_runner.EVIDENCE_KINDS.items() if r.when == "step"}
        rs.chain_begin(self.run, self.plan, *sorted(steps - {"production-branch-repoint"}))
        self.good = T.EvidenceFuzzNeverCrashes.good(self)

    def paths(self, ev, path):
        """The (container, key) of each instant at a table path ('?': only where the example has it)."""
        if path.startswith("?"):
            return self.paths(ev, path[1:]) if path[1:].partition(".")[0] in ev else []
        head, _, rest = path.partition(".")
        if head == "*":
            return [x for row in ev.values() for x in self.paths(row, rest)]
        return self.paths(ev[head], rest) if rest else [(ev, head)]

    def test_every_instant_of_every_kind_is_checked(self):
        """For each kind and each instant its row names: missing, not an instant, and one captured before the step's begin
        (or the run's last record) refuse. A kind without a good example here fails."""
        self.assertEqual(set(self.good) | {"decisions", "writer_state"}, set(K.sitting_runner.EVIDENCE_KINDS))
        chain, n = sr.open_run(self.run, self.plan)[0].chain, 0
        for kind, row in K.sitting_runner.EVIDENCE_KINDS.items():
            for path in row.fields:
                for i in range(len(self.paths(self.good[kind], path))):
                    step = {"staged": "owner-limits", "close_export": "owner-limits"}.get(kind) or sr.STEP_OF_KIND[kind]
                    after = chain[-1]["at"] if row.when == "last" else sr.chain_record(chain, step, "UNKNOWN")["at"]
                    old = stamp(dt.datetime.fromisoformat(after) - dt.timedelta(milliseconds=1))
                    for bad in (None, "yesterday", old):
                        ev = copy.deepcopy(self.good[kind])
                        o, k = self.paths(ev, path)[i]
                        o[k] = bad
                        n += 1
                        with self.subTest(kind=kind, path=path, i=i, bad=bad):
                            msg = refused(sr.verify, kind, ev, self.run, self.frozen, step=step)
                            self.assertIsNotNone(msg)
                            if bad == old:
                                self.assertRegex(msg, "_NOT_FRESH$|^CRASH_AFTER_THE_READBACK:|^DEPLOYMENT_CREATED_AFTER_READBACK:"
                                                 "|^BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:")  # crash: before crashed_at
        self.assertGreater(n, 60)

    def test_a_readback_kind_without_a_capture_rule_is_a_listed_exception(self):
        self.assertEqual({k for k, r in K.sitting_runner.EVIDENCE_KINDS.items() if r.when == "none"},
                         {"decisions", "writer_state", "attest"})

    def test_the_gate_reads_only_what_the_table_says(self):
        """A kind whose verifier forgot the time is still refused by the gate."""
        with patch.object(sr, "_verify_kind", lambda *a: ("n", None)), patch.object(sr, "shown_ids", lambda *a: []):
            for kind, row in K.sitting_runner.EVIDENCE_KINDS.items():
                if row.when != "none":
                    with self.subTest(kind):
                        self.assertTrue(refused(sr.verify, kind, {}, self.run, self.frozen, step=sr.STEP_OF_KIND[kind]
                                                or "owner-limits").endswith("_CAPTURED_AT_INVALID"))

    def test_an_old_crash_or_another_service_refuses(self):
        begun = dt.datetime.fromisoformat(sr.chain_record(sr.open_run(self.run, self.plan)[0].chain, "crash-notification",
                                                          "UNKNOWN")["at"])
        ok = rs.crash_evidence()
        note, facts = sr.verify_facts("crash", ok, self.run, self.frozen)
        self.assertEqual(facts, {"crash_deployment_id": ok["deployment_id"], "ids": {"deployment": {
            "backup-trigger": [ok["deployment_id"], ok["deployment_created_at"]]}}})
        self.assertIn("operator's statement", note)
        for change, code in (({"service": "observer"}, "CRASH_TARGET_NOT_APPROVED"),
                             ({"deployment_status": "FAILED"}, "CRASH_EMAIL_NOT_PROVEN"),
                             ({"matching_email_received": 1}, "CRASH_EMAIL_NOT_PROVEN"),
                             ({"deployment_id": "x"}, "CRASH_DEPLOYMENT_ID"), ({"deployment_id": None}, "CRASH_DEPLOYMENT_ID"),
                             ({"crashed_at": None}, "CRASH_SCHEMA"), ({"crashed_at": "x"}, "CRASH_SCHEMA"),
                             ({"captured_at": None}, "CRASH_SCHEMA"), ({"extra": 1}, "CRASH_SCHEMA"),
                             ({"crashed_at": stamp(begun - dt.timedelta(seconds=1))}, "DEPLOYMENT_CREATED_AFTER_READBACK:backup-trigger"),
                             ({"deployment_created_at": stamp(begun - dt.timedelta(seconds=1))}, "DEPLOYMENT_NOT_AFTER_BEGIN:backup-trigger"),
                             ({"crashed_at": rs.captured_at(30)}, "CRASH_AFTER_THE_READBACK:WAIT_AND_READ_THE_SAME_CRASH_AGAIN")):
            with self.subTest(change):
                self.assertEqual(refused(sr.verify, "crash", {**ok, **change}, self.run, self.frozen), code)
        run = sr.open_run(self.run, self.plan)[0]
        run.append("routing", "PASS", facts={"readback_deployments": {"ledger": ok["deployment_id"]}})
        self.assertEqual(refused(sr.verify, "crash", ok, self.run, self.frozen), "CRASH_DEPLOYMENT_ALREADY_RECORDED")


class ExportsUsedOnce(r13.LiveBase):
    def test_a_nested_export_is_claimed_and_cannot_be_used_again(self):
        """rt-revenant p3: the converged export of the closed-configuration close, reused as the writer's inventory."""
        with NOBLOCK():
            self.history(*before("closed-configuration"))
            self.assertEqual(self.call("begin", "closed-configuration"), 0)
            ev = rs.closed_configuration_close(self.frozen, T.first_due())
            self.assertEqual(self.close("closed-configuration", ev), 0)
        rec = sr.open_run(self.run, self.plan)[0].chain[-1]
        identity = sr.evidence_identity(ev["converged_export"])
        self.assertEqual(rec["facts"]["evidence_parts"], [identity])
        self.assertTrue((self.root / sr.REGISTRY_NAME / identity).exists())
        with NOBLOCK():
            self.assertEqual(refused(self.call, "begin", "secret-provision", "--evidence", self.ev(ev["converged_export"])),
                             "INVENTORY_NOT_AFTER_LAST_RECORD")
            asked = []
            with patch.object(sr, "verify_pre", lambda *a: "ok"), patch.object(sr, "confirm", asked.append):
                self.assertEqual(refused(self.call, "begin", "secret-provision", "--evidence",
                                         self.ev(ev["converged_export"])), "EVIDENCE_ALREADY_USED")
        self.assertEqual(asked, [])  # before anything is typed
        # and nested in another object
        run = sr.open_run(self.run, self.plan)[0]
        self.assertEqual(refused(run.append, "secret-provision", "UNKNOWN",
                                 facts=sr.with_parts(None, sr.nested_exports("staged", ev)),
                                 evidence_sha="1" * 64), "EVIDENCE_ALREADY_USED")

    def test_used_in_this_run_and_used_by_another_run_are_both_refused(self):
        """Either source alone refuses: the chain (its marker lost) and the registry (another run's claim)."""
        run = types.SimpleNamespace(chain=[{"evidence_sha256": "a" * 64, "facts": {"evidence_parts": ["b" * 64]}},
                                           {"evidence_sha256": None, "facts": None}], ks=sr.KEYSTORE,
                                    m={"run_id": "mine"})
        with patch.object(sr, "evidence_claims", lambda ks: {"c" * 64: {"run_id": "other", "step": "merge"}}):
            for i, code in (("a", "EVIDENCE_ALREADY_USED"), ("b", "EVIDENCE_ALREADY_USED"), ("c", "EVIDENCE_ALREADY_USED"),
                            ("d", None)):
                self.assertEqual(refused(sr.evidence_unused, run, ["e" * 64, i * 64], "merge"), code, i)

    def test_an_inventory_taken_up_to_60_s_before_the_last_record_cannot_pass(self):
        self.history(*before("secret-provision"))
        run = sr.open_run(self.run, self.plan)[0]
        at = dt.datetime.fromisoformat(run.chain[-1]["at"])
        for ahead, code in ((1, "INVENTORY_NOT_AFTER_LAST_RECORD"), (60, "INVENTORY_NOT_AFTER_LAST_RECORD"), (60.001, None)):
            e = rs.independent_export(self.frozen, converged=True, captured=stamp(at + dt.timedelta(seconds=ahead)))
            with self.subTest(ahead):
                self.assertEqual(refused(sr.verify, "inventory", e, self.run, self.frozen, ctx=run,
                                         now=at + dt.timedelta(seconds=61)), code)


class InventoryAge(r14q1.LatchAfterPreflight):
    """The inventory at READY: the whole printed budget is allowed, nothing more, and drift is caught at secret-commit."""

    def ready_after(self, seconds):
        real = sr.dt.datetime
        offset = [0]

        class Clock(real):
            @classmethod
            def now(cls, tz=None):
                return real.now(tz) + dt.timedelta(seconds=offset[0])

        def writer(args, timeout, on_ready=None):
            offset[0] = seconds
            on_ready(1)
            (self.run / "writer-state.json").write_text(json.dumps(
                {"status": "COMPLETE_HOLD", "completed_names": ["ledger.LEDGER_CALLERS"], "attempted_name": None}))
            return types.SimpleNamespace(returncode=0)
        shim = types.SimpleNamespace(**{k: getattr(dt, k) for k in dir(dt) if not k.startswith("__")})
        shim.datetime = Clock
        # Round 28: this clock is the host's, and 87 minutes on; in the last hour before midnight in Los Angeles that is inside the reserve before a one-time step, rightly refused. The reserve has its own tests (round28_time.Reserve).
        with patch.object(sr, "dt", shim), patch.object(sr, "reserve_ahead", lambda run: None):
            return self.begin_with(writer)

    def test_the_whole_budget_is_allowed(self):
        self.assertEqual(sr.inventory_max_age_at_ready(), dt.timedelta(seconds=1800 + 3575))
        self.assertIsNone(self.ready_after(1800 + 3575 - 120))
        self.assertEqual(self.status_of("secret-provision"), "PASS")

    def test_more_than_the_budget_begins_nothing(self):
        self.assertEqual(self.ready_after(1800 + 3575 + 120), "INVENTORY_EXPIRED_AT_READY")
        self.assertIsNone(self.status_of("secret-provision"))
        self.assertTrue(self.latch_free())


for _n in [n for n in dir(r14q1.LatchAfterPreflight) if n.startswith("test_")]:  # inherited helpers only, not its tests
    if _n not in vars(InventoryAge):
        setattr(InventoryAge, _n, None)


class SecretCommitExport(r13.LiveBase):
    WRITTEN = ["client-portal.PORTAL_EVIDENCE_KEY", "compliance.COMPLIANCE_LEGAL_CALLER_TOKEN", "compliance.COMPLIANCE_LEGAL_TOKEN", "ledger.LEDGER_CALLERS", "legal.LEGAL_LINK_TAG_KEY"]

    def setUp(self):
        super().setUp()
        self.written_history()

    def written_history(self):
        self.history(*before("secret-commit"), facts={"secret-provision": {"completed_names": self.WRITTEN,
                                                                             "writer_state_sha256": "0" * 64}})

    def begin(self, staged=False, change=lambda e: None, drop=False):
        g = rs.commit_guard(self.frozen, T.guard(), self.run, staged)
        change(g["production_export"])
        if drop:
            del g["production_export"]
        f = self.ev(g)
        with NOBLOCK():
            if drop:  # the guard alone, no second file
                return refused(sr.main, ["begin", "secret-commit", "--run", str(self.run), "--plan", str(self.plan),
                                         "--evidence", f])
            return refused(sr.main, rs.with_converge_evidence(
                ["begin", "secret-commit", "--run", str(self.run), "--plan", str(self.plan), "--evidence", f],
                self.plan, self.ev))

    def test_both_forms_of_the_written_names_are_accepted(self):
        for staged, says in ((False, "staged in the export: nothing"), (True, "staged in the export: 5 names")):
            with self.subTest(staged=staged):
                self.assertIsNone(self.begin(staged))
                rec = sr.open_run(self.run, self.plan)[0].chain[-1]
                self.assertIn(says, rec["note"])
                self.assertEqual(rec["facts"]["staged_writer_names"], self.WRITTEN if staged else [])
                self.assertEqual(len(rec["facts"]["evidence_parts"]), 1)
                if not staged:
                    self.fresh_run()
                    self.written_history()

    def test_drift_or_a_foreign_staged_change_refuses_and_leaves_the_run_open(self):
        def stage(name, *values):
            def f(e):
                svc(e, name)["stagedChanges"], svc(e, name)["staged"] = list(values), False
            return f
        for change, code in (
                (lambda e: svc(e, "seo")["config"]["deploy"].update(drainingSeconds=1), "SECRET_COMMIT_DRIFT:seo:deploy:drainingSeconds"),
                (lambda e: svc(e, "legal")["variableNames"].remove("LEGAL_LINK_TAG_KEY"),
                 "SECRET_COMMIT_DRIFT:legal:names-missing:LEGAL_LINK_TAG_KEY"),
                (lambda e: svc(e, "legal")["variableNames"].append("OTHER"), "SECRET_COMMIT_DRIFT:legal:names-extra:\"OTHER\":NOT_OUR_WORDS"),
                (lambda e: svc(e, "client-portal")["variableNames"].append("PORT"), "SECRET_COMMIT_EXPORT_PORTAL_NOT_EMPTY"),
                (stage("legal", "OTHER"), "STAGED_CHANGES_PRESENT"), (stage("seo", "LEGAL_LINK_TAG_KEY"), "STAGED_CHANGES_PRESENT"),
                (stage("legal", {"x": 1}), "BASELINE_VALUE:stagedChanges"),
                (stage("legal", "LEGAL_LINK_TAG_KEY", "LEGAL_LINK_TAG_KEY"), "BASELINE_VALUE:stagedChanges"),
                (lambda e: e["environment"].update(staged=True), "BASELINE_STAGED"),
                (lambda e: e.update(services=None), "BASELINE_SCHEMA")):
            with self.subTest(code):
                self.assertEqual(self.begin(change=change), code)
                self.assertIsNone(self.status_of("secret-commit"))
                self.assertFalse(sr.status(self.run)["stopped"])
        self.assertEqual(self.begin(drop=True), "SECRET_COMMIT_EXPORT_REQUIRED")
        self.assertFalse(sr.status(self.run)["stopped"])

    @rs.types_the_phrase()
    def test_the_guards_fatal_rules_are_unchanged(self):
        g = {**rs.commit_guard(self.frozen, T.guard(), self.run), "railway_config_apply_used": True}
        with NOBLOCK():
            self.assertEqual(refused(self.call, "begin", "secret-commit", "--evidence", self.ev(g)), "RAILWAY_CONFIG_APPLY_USED")
        self.assertTrue(sr.status(self.run)["stopped"])


class Readiness(r13.LiveBase):
    """Checks moved ahead of production-branch-repoint: each refuses there, before anything is typed, with nothing begun."""

    def begin(self):
        asked = []
        with patch.object(sr, "confirm", asked.append), rs.before_the_merge():
            return refused(self.call, "begin", "production-branch-repoint"), asked

    def test_each_certain_later_refusal_is_made_before_the_repoint(self):
        self.history("baseline", "decisions")
        ks, target = sr.KEYSTORE, self.frozen["target"]
        run = sr.open_run(self.run, self.plan)[0]
        auth = dict(K.provision_operator.AUTHORIZED_TARGET)
        cases = [
            (patch.object(sr.provision_operator, "AUTHORIZED_TARGET", {**auth, "project_id": "x"}),
             "secret-provision:WRITER_TARGET_NOT_RUN_TARGET"),
            (patch.object(sr.provision_operator, "AUTHORIZED_TARGET", {**auth, "environment_id": "x"}),
             "secret-provision:WRITER_TARGET_NOT_RUN_TARGET"),
            (patch.object(sr.credential_plan, "names_precheck", lambda names: ["missing:legal.X"]),
             "secret-provision:WRITER_PRECHECK:missing:legal.X"),
            (patch.object(ks, "get_onetime", lambda i: "r" if i == sr.onetime_id(run, "secret-provision") else None),
             "secret-provision:ONE_TIME_STEP_ALREADY_STARTED"),
            (patch.object(ks, "get_onetime", lambda i: "r" if i == sr.onetime_id(run, "compliance-commission") else None),
             "compliance-commission:ONE_TIME_STEP_ALREADY_STARTED"),
            (patch.object(sr, "open_blockers", lambda n: ["D99"] if n == "routing" else []), "routing:OPEN_DECISIONS:D99"),
            (patch.object(sr, "LA_TZ", None), "closed-configuration:TZDATA_UNAVAILABLE"),
            (patch.object(sr, "MAIN_REF", "refs/heads/none"), "merge:MERGE_COMMIT_UNVERIFIABLE"),
            (patch.object(sr, "GIT_REPO", self.root), "merge:MERGE_COMMIT_UNVERIFIABLE")]
        self.assertEqual(target["project_id"], auth["project_id"])
        for p, code in cases:
            with self.subTest(code), p:
                self.assertEqual(self.begin(), ("NOT_READY:" + code, []))
                self.assertIsNone(self.status_of("production-branch-repoint"))
        msg, asked = self.begin()
        self.assertIsNone(msg)
        self.assertEqual(len(asked), 25)

    def test_the_names_are_those_the_phase_leaves(self):
        seen = []
        with patch.object(sr.credential_plan, "names_precheck", lambda names: seen.append(names) or []):
            self.history("baseline", "decisions")
            self.begin()
        self.assertIn("FIN_DATA_DIR", seen[0]["finance"])
        self.assertNotIn("FINANCE_DATA_DIR", seen[0]["finance"])

    def test_checked_again_after_the_confirmations(self):
        self.history("baseline", "decisions")
        real, n = sr.repoint_readiness, []
        with patch.object(sr, "repoint_readiness", lambda *a: n.append(real(*a))):
            self.assertIsNone(self.begin()[0])
        self.assertEqual(len(n), 2)


# =========================================================================== class D: a STOP that was seen stays a stop
class StopIsDurable(T.Base):
    def inject(self, prepare, act):
        """Run act once counting every need() of the runner, then once per count with a STOP file created exactly there
        and deleted when the command ends. Returns the points where the run was not stopped afterwards."""
        real = sr.need
        hits = [0]

        def counting(ok, code):
            hits[0] += 1
            return real(ok, code)
        prepare()
        with patch.object(sr, "need", counting):
            self.assertIsNone(act())
        total, live = hits[0], []
        self.assertGreater(total, 100)
        points = sorted(set(range(1, total + 1, max(1, total // 70))) | set(range(total - 12, total + 1)))
        for k in points:
            prepare()
            n = [0]

            def stopping(ok, code, n=n, k=k):
                n[0] += 1
                if n[0] == k:
                    (self.run / "STOP").touch()
                return real(ok, code)
            with patch.object(sr, "need", stopping):
                msg = act()
            if n[0] < k:
                continue
            with contextlib.suppress(FileNotFoundError):
                os.unlink(self.run / "STOP")
            st = sr.status(self.run)
            later = refused(self.call, "begin", "capacity")
            if not st["stopped"] or later is None or "STOP" not in later and "stopped" not in later.lower():
                live.append((k, msg, later))
        return live, len(points)

    def new_run(self):
        self.run = self.root / ("run-" + uuid.uuid4().hex[:8])
        self.run.mkdir(mode=0o700)

    def test_a_stop_at_any_point_of_begin(self):
        def prepare():
            self.new_run()
            self.history("baseline", "decisions", "production-branch-repoint")
        live, n = self.inject(prepare, lambda: refused(self.call, "begin", "merge"))
        self.assertEqual(live, [])
        self.assertGreater(n, 50)

    def test_a_stop_at_any_point_of_close(self):
        def prepare():
            self.new_run()
            self.history(*before("backup-proof"))
            rs.chain_begin(self.run, self.plan, "backup-proof")
        self.assertEqual(self.inject(prepare, lambda: refused(self.close, "backup-proof", rs.att("backup-proof")))[0], [])

    def test_a_stop_during_a_wrong_or_interrupted_confirmation(self):
        def wrong(phrase):
            (self.run / "STOP").touch()
            raise sr.Refused("NOT_APPROVED")

        def ctrl_c(phrase):
            (self.run / "STOP").touch()
            raise sr.Interrupted(2)
        for confirm in (wrong, ctrl_c):
            for step, act in (("merge", lambda: refused(self.call, "begin", "merge")),
                              ("backup-proof", lambda: refused(self.close, "backup-proof", rs.att("backup-proof")))):
                with self.subTest(step=step, confirm=confirm.__name__):
                    self.new_run()
                    self.history(*before(step))
                    if step == "backup-proof":
                        rs.chain_begin(self.run, self.plan, step)
                    with patch.object(sr, "confirm", confirm):
                        self.assertIsNotNone(act())
                    os.unlink(self.run / "STOP")
                    self.assertTrue(sr.status(self.run)["stopped"])
                    self.assertIn("RUN_STOPPED", refused(self.call, "begin", step) or "")

    def test_a_stop_seen_before_the_record_leaves_no_record_of_the_step(self):
        """The STOP lands during the typed confirmation: the step is not begun at all (never UNKNOWN then FAIL), and a
        close leaves no PASS behind."""
        self.history("baseline", "decisions", "production-branch-repoint")
        with patch.object(sr, "confirm", lambda p: (self.run / "STOP").touch()):
            self.assertEqual(refused(self.call, "begin", "merge"), "RUN_STOPPED")
        self.assertIsNone(self.status_of("merge"))
        run = sr.load_chain(self.run, *sr.load_manifest(self.run))
        self.assertEqual([r["status"] for r in run][-1], "STOP")
        live = []  # and nothing live is even anchored: the refusal comes before the record is written
        self.new_run()
        self.history("baseline", "decisions", "production-branch-repoint")
        real = sr.Run._write
        with patch.object(sr, "confirm", lambda p: (self.run / "STOP").touch()), \
                patch.object(sr.Run, "_write", lambda r, n, status, *a: live.append(status) or real(r, n, status, *a)):
            self.assertEqual(refused(self.call, "begin", "merge"), "RUN_STOPPED")
        self.assertEqual(live, ["STOP"])

    def test_a_stop_in_an_unused_directory_refuses_before_anything_is_asked(self):
        (self.run / "STOP").touch()
        asked = []
        with patch.object(sr, "confirm", asked.append):
            self.assertEqual(refused(self.call, "begin", "baseline"), "RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY")
        self.assertEqual(asked, [])

    def test_a_stop_before_the_run_exists(self):
        """init and the first begin: the directory can never be used again, also when the file is gone."""
        for act in (lambda: self.call("init"), lambda: self.call("begin", "baseline")):
            self.new_run()
            (self.run / "STOP").touch()
            self.assertEqual(refused(act), "RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY")
            os.unlink(self.run / "STOP")
            for again in (lambda: self.call("init"), lambda: self.call("begin", "baseline")):
                self.assertEqual(refused(again), "RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY")
        self.new_run()
        with patch.object(sr, "confirm", lambda p: (self.run / "STOP").touch()):
            self.assertEqual(refused(self.call, "begin", "baseline"), "RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY")
        os.unlink(self.run / "STOP")
        self.assertEqual(refused(self.call, "begin", "baseline"), "RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY")

    def test_a_stop_during_the_writers_preflight(self):
        self.history(*before("secret-provision"))
        run = sr.open_run(self.run, self.plan)[0]

        def watch(args, timeout, on_ready=None):
            (self.run / "STOP").touch()
            try:
                with sr.signals_blocked():
                    return sr._wait_ready(None, 5, self.run, 0, 0, on_ready)
            finally:
                os.unlink(self.run / "STOP")
        with patch.object(sr, "run_writer_process", watch), patch.object(sr, "WRITER_SETTLE_SECONDS", 0):
            self.assertEqual(refused(sr._run_writer, run, self.frozen, "secret-provision", "b", "0" * 64, None, None),
                             "STOP_DURING_WRITER")
        self.assertTrue(sr.status(self.run)["stopped"])
        self.assertIsNone(self.status_of("secret-provision"))
        with patch.object(sr, "run_writer_process", side_effect=AssertionError("launched")):
            self.assertIn("RUN_STOPPED", refused(self.call, "begin", "secret-provision", "--evidence", self.ev({})))

    def test_status_makes_what_it_sees_durable_and_never_hides_an_unreadable_latch(self):
        self.history("baseline")
        self.assertEqual(sr.status(self.run)["stop_latch"], "NOT_SET")
        cmd = ["status", "--run", str(self.run)]
        with contextlib.redirect_stdout(self.out):
            self.assertEqual(sr.main(cmd), 0)

        def down(*a):
            raise sr.Refused("KEYSTORE_READ_FAILED")
        with patch.object(sr.KEYSTORE, "get_stop", down), contextlib.redirect_stdout(self.out):
            self.assertEqual(sr.status(self.run)["stop_latch"], "UNREADABLE:KEYSTORE_READ_FAILED")
            self.assertEqual(sr.main(cmd), 2)
        (self.run / "STOP").touch()
        with patch.object(sr.KEYSTORE, "set_stop", down), contextlib.redirect_stdout(self.out):
            st = sr.status(self.run)
            self.assertEqual((st["stopped"], st["stop_latch"]), (True, "UNREADABLE:KEYSTORE_READ_FAILED"))
        self.assertEqual(sr.status(self.run)["stop_latch"], "SET")
        os.unlink(self.run / "STOP")
        self.assertTrue(sr.status(self.run)["stopped"])
        with contextlib.redirect_stdout(self.out):
            self.assertEqual(sr.main(cmd), 2)
        self.assertEqual(refused(self.call, "begin", "decisions"), "RUN_STOPPED")  # and this one writes the STOP record
        self.assertEqual(sr.load_chain(self.run, *sr.load_manifest(self.run))[-1]["status"], "STOP")


class LinkErrorAfterSuccess(T.Base):
    """rt-blackout partial-write-left:1454: link() reports an error although the record is there."""

    def failing_link(self, at):
        real, n = os.link, [0]

        def link(a, b, *x, **k):
            real(a, b, *x, **k)
            if "/rec-" in str(b):
                n[0] += 1
                if n[0] == at:
                    raise OSError(5, "input/output error")
        return rs.disk(link=link)

    def check(self, step, status):
        self.assertEqual(self.status_of(step), status)
        st = sr.status(self.run)
        self.assertEqual((st["stopped"], st["chain"]), (True, "VALID"))

    def test_the_run_ends_stopped_with_a_valid_chain(self):
        self.history("baseline", "decisions", "production-branch-repoint")
        with self.failing_link(1):  # the UNKNOWN record of begin
            self.assertIn("STOPPED", refused(self.call, "begin", "merge"))
        self.check("merge", "FAIL")

    def test_a_pass_is_revoked(self):
        self.history(*before("backup-proof"))
        rs.chain_begin(self.run, self.plan, "backup-proof")
        with self.failing_link(1):
            self.assertEqual(refused(self.close, "backup-proof", rs.att("backup-proof")), "RECORD_LINK_ERROR_RUN_STOPPED:OSError")
        self.check("backup-proof", "FAIL")

    def test_the_stop_record_itself(self):
        self.history("baseline", "decisions", "production-branch-repoint")
        rs.chain_begin(self.run, self.plan, "merge")
        with self.failing_link(1):
            self.assertEqual(self.call("close", "merge", "--result", "FAIL"), 2)
        self.check("merge", "FAIL")

    def test_a_link_that_did_not_happen_is_not_a_record(self):
        self.history("baseline", "decisions", "production-branch-repoint")
        with patch.object(sr.os, "link", side_effect=OSError(28, "no space")):
            self.assertIsNotNone(refused(self.call, "begin", "merge"))
        self.assertFalse((self.run / "rec-0007.json").exists())


# =========================================================================== class E: an error is never an answer
class GitAnswers(unittest.TestCase):
    def setUp(self):
        for p in rs.merge_patches():
            p.start()
            self.addCleanup(p.stop)
        _, self.base, self.reviewed, self.squash, self.other = rs.merge_fixture()

    def test_every_git_call_refuses_every_exit_that_is_not_an_answer(self):
        real, calls = sr._git, []
        with patch.object(sr, "_git", lambda *a: calls.append(a) or real(*a)):
            self.assertIn("merge commit is on main", sr.merge_commit_check(self.squash, self.reviewed))
        self.assertGreater(len(calls), 12)
        for i, args in enumerate(calls):
            question = "--is-ancestor" in args or args[0] == "config"
            for code in (128, 129, -9, 2, 255) + (() if question else (1,)):
                n = [0]

                def failing(*a, n=n, i=i, code=code):
                    n[0] += 1
                    return (code, "") if n[0] == i + 1 else real(*a)
                with self.subTest(args=args[0], i=i, code=code), patch.object(sr, "_git", failing):
                    self.assertEqual(refused(sr.merge_commit_check, self.squash, self.reviewed), "MERGE_COMMIT_UNVERIFIABLE")

    def test_an_empty_or_garbled_answer_refuses(self):
        real = sr._git
        full = (self.squash, self.base)
        for first, outs in (("--is-shallow-repository", ("", "x", "true")), ("--verify", ("", "x", "a" * 39)),
                            ("merge-base", ("", "x")), ("ls-tree", ("x\0", "100644 blob\tf\0", "100644 blob a \0")),
                            ("--parents", ("", self.squash, "%s x" % self.squash, "%s %s" % (self.other, full[1])))):
            for out in outs:
                hit = lambda a: first in a and "--is-ancestor" not in a  # noqa: E731, B023
                with self.subTest(first=first, out=out), \
                        patch.object(sr, "_git", lambda *a: (0, out + "\n") if hit(a) else real(*a)):  # noqa: B023
                    self.assertEqual(refused(sr.merge_commit_check, self.squash, self.reviewed), "MERGE_COMMIT_UNVERIFIABLE")

    def test_exit_codes_of_the_two_readers(self):
        for code, yes, out in ((0, True, "x"), (1, False, None), (128, None, None), (-15, None, None)):
            with patch.object(sr, "_git", lambda *a, c=code: (c, "x\n")):
                got = None
                with contextlib.suppress(sr.Refused):
                    got = sr.git_yes("q")
                self.assertIs(got, yes)
                self.assertEqual(refused(sr.git_out, "q"), None if out else "MERGE_COMMIT_UNVERIFIABLE")
        with patch.object(sr.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 30)):
            self.assertEqual(refused(sr.git_yes, "q"), "MERGE_COMMIT_UNVERIFIABLE")

    def test_exit_statuses_are_read_in_these_places_only(self):
        self.assertEqual(callers("returncode"), {"run_tool", "_run_writer"})
        self.assertEqual(callers("_git"), {"git_out", "git_yes"})
        self.assertEqual(callers("git_yes"), {"is_ancestor", "git_answers"})

    def test_a_shallow_checkout_or_an_empty_lane_is_no_answer(self):
        real = sr._git
        with patch.object(sr, "_git", lambda *a: (0, "true\n") if a[-1] == "--is-shallow-repository" else real(*a)):
            self.assertEqual(refused(sr.git_answers, self.reviewed), "MERGE_COMMIT_UNVERIFIABLE")
        self.assertEqual(refused(sr.git_answers, self.base), "MERGE_LANE_EMPTY")
        self.assertEqual(refused(sr.git_answers, "0" * 40), "MERGE_COMMIT_UNVERIFIABLE")


class BroadHandlers(unittest.TestCase):
    """Every handler of the runner that catches more than a named error, and what it does. A new one fails here."""
    MODULE_LEVEL = 2
    EXPECTED = {
        "load_evidence_full": 1, "_tmp_with": 1, "interruptible.__enter__": 1, "sitting1_held.__enter__": 1,
        "guard_in_form": 1, "verify_pre": 1, "_begin": 1, "Command.__enter__": 1, "run_writer_process": 1, "_close": 1, "verify_close": 1, "rehearse": 1}

    def test_the_list(self):
        got = {}
        fns = functions(RUNNER)
        inside = {id(n) for f in fns.values() for n in ast.walk(f)}
        broad = lambda h: h.type is None or getattr(h.type, "id", "") in ("Exception", "BaseException")  # noqa: E731
        for name, node in fns.items():
            c = sum(isinstance(n, ast.ExceptHandler) and broad(n) for n in ast.walk(node))
            if c:
                got[name] = c
        module = sum(isinstance(n, ast.ExceptHandler) and broad(n) and id(n) not in inside for n in ast.walk(RUNNER)) - 1
        self.assertEqual((got, module), (self.EXPECTED, self.MODULE_LEVEL))  # -1: the __main__ handler (no traceback, exit 2)

    def test_none_of_them_passes_silently(self):
        for n in ast.walk(RUNNER):
            if isinstance(n, ast.ExceptHandler) and getattr(n.type, "id", "") in ("Exception", "BaseException"):
                self.assertFalse(all(isinstance(x, (ast.Pass, ast.Continue)) for x in n.body), n.lineno)


class Checklist(unittest.TestCase):
    def test_no_dead_dry_run_command(self):
        text = (REPO / "docs/deploy/gate5-sitting-checklist.md").read_text()
        self.assertNotIn("node deploy/gate5/apply_plan.mjs", text)
        for key in ("captured_at", "crashed_at", "compliance_names_captured_at", "production_export", "CONVERGE_BEGIN_DRIFT",
                    "NOT_READY:", "INVENTORY_EXPIRED_AT_READY", "stop_latch", "BASELINE_PORTAL_NOT_EMPTY"):
            self.assertIn(key, text)


if __name__ == "__main__":
    unittest.main()
